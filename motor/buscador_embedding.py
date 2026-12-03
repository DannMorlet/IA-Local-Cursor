#!/usr/bin/env python3
r"""Buscador Semántico Multimodal para toda la PC con EmbeddingGemma 2 (`C:\IA\Matick\Embedding Gemma 2`).

Usa los GGUF locales de Morlet sin descargar nada:
  - `C:\IA\Matick\Embedding Gemma 2\embeddinggemma-2-Q8_0.gguf` (768-dim, arquitectura `gemma-embedding2`)
  - `C:\IA\Matick\Embedding Gemma 2\mmproj-embeddinggemma-2-Q8_0.gguf` (visión `gemma4v` + audio `gemma4a`)
  - Motor propio Buki.cpp (`motor/buki_embedding.py`, RTX 5060, sin llama.cpp ni procesos externos)

Indexa y busca súper rápido en toda la computadora:
  - Fotos (píxeles reales vía `gemma4v` + contexto EXIF seguro sin GPS + nombre/carpeta)
  - Videos (fotogramas clave con marca de tiempo vía `gemma4v` + pista de audio vía `gemma4a` + metadatos)
  - PDFs (texto extraído + metadatos + páginas escaneadas JPEG vía `gemma4v`)
  - Documentos Office (`.docx`, `.xlsx`, `.pptx`), texto, código, Markdown, JSON y audio (`.wav`, `.mp3`, etc.)

Almacena vectores FP16 en `C:\IA\Matick\datos\indice_gemma2\vectores_fp16.bin` (mapeo `mmap` zero-copy en NVMe
BIWIN X570H PRO + multiplicación en RTX 5060 Tensor Cores) junto con SQLite WAL + FTS5 híbrido.
"""
from __future__ import annotations

import argparse
import atexit
import base64
import concurrent.futures
import io
import json
import mmap
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import wave
import zlib
from pathlib import Path
from typing import Any

import numpy as np

try:
    import torch
except Exception:
    torch = None  # type: ignore[assignment]

try:
    from PIL import ExifTags, Image, ImageStat
except Exception:
    ExifTags = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    ImageStat = None  # type: ignore[assignment]

ROOT_MATICK = Path(__file__).resolve().parents[1]
EMBEDDING_DIR = Path(os.environ.get("MATICK_EMBEDDING_DIR", str(ROOT_MATICK / "Embedding Gemma 2"))).resolve()
MODELO_GGUF_DEFAULT = EMBEDDING_DIR / "embeddinggemma-2-Q8_0.gguf"
MMPROJ_GGUF_DEFAULT = EMBEDDING_DIR / "mmproj-embeddinggemma-2-Q8_0.gguf"
INDICE_DIR_DEFAULT = Path(os.environ.get("MATICK_DATA_DIR", str(ROOT_MATICK / "datos"))).resolve() / "indice_gemma2"
DIM_EMBEDDING = 768

EXT_FOTOS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
EXT_VIDEOS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv"}
EXT_AUDIOS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac"}
EXT_PDF = {".pdf"}
EXT_OFFICE = {".docx", ".xlsx", ".pptx"}
EXT_TEXTO_CODIGO = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".cs", ".cpp", ".c", ".h", ".hpp",
    ".cu", ".comp", ".java", ".kt", ".go", ".rs", ".html", ".css", ".json", ".yaml", ".yml",
    ".toml", ".xml", ".csv", ".sql", ".ps1", ".bat", ".cmd", ".sh", ".ini", ".cfg", ".log",
}
TODAS_EXT = EXT_FOTOS | EXT_VIDEOS | EXT_AUDIOS | EXT_PDF | EXT_OFFICE | EXT_TEXTO_CODIGO

# Privacidad y ruido del sistema: nunca indexar datos de salud, credenciales ni basura de SO/caches
_DIRS_EXCLUIDOS = {
    "windows", "programdata", "$recycle.bin", "system volume information", "recovery",
    "node_modules", ".git", "__pycache__", ".venv", "venv", "site-packages", ".cache",
    "backups", "cache_buki", "indice_gemma2", "webview2", "msocache", "perflogs",
    "datos_salud", "health_connect", "salud_privada",
}
_PATRONES_PRIVADOS = (
    ".env", "id_rsa", "id_ed25519", "secrets", "credentials", "cookies", "login data",
    "health", "salud", "biometr", "glucosa", "frecuencia_cardiaca", "presion_arterial",
)
_EXT_SECRETOS = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".jks"}


def clasificar_tipo_archivo(ruta: Path) -> str:
    ext = ruta.suffix.lower()
    if ext in EXT_FOTOS:
        return "foto"
    if ext in EXT_VIDEOS:
        return "video"
    if ext in EXT_PDF:
        return "pdf"
    if ext in EXT_OFFICE:
        return "documento"
    if ext in EXT_AUDIOS:
        return "audio"
    if ext in EXT_TEXTO_CODIGO:
        return "codigo" if ext not in {".txt", ".md", ".csv", ".log"} else "documento"
    return "otro"


def es_ruta_excluida(ruta: Path) -> bool:
    partes = [p.lower() for p in ruta.parts]
    for p in partes:
        if p in _DIRS_EXCLUIDOS:
            return True
    nombre = ruta.name.lower()
    if ruta.suffix.lower() in _EXT_SECRETOS:
        return True
    if any(pat in nombre for pat in _PATRONES_PRIVADOS):
        return True
    if "appdata" in partes and ("temp" in partes or "cache" in partes or "code cache" in partes):
        return True
    return False


_PALABRAS_VACIAS = frozenset(
    "el la los las un una unos unas de del al en con por para sin sobre entre que como mas pero sus "
    "este esta estos estas ese esa eso aqui alli muy hay son fue ser donde cuando quien cual cuales "
    "mis tus nos les uno dos todo toda todos todas otra otro the and for with from this that are was "
    "you your have has busca buscar encuentra archivo archivos foto fotos imagen imagenes donde dame".split()
)


_SESGO_MODALIDAD = {"audio_onda": 0.067, "video_audio": 0.067}


def localizar_ffmpeg() -> Path | None:
    """ffmpeg sólo como respaldo de PyAV (que ya trae sus propias librerías FFmpeg dentro de Matick)."""
    cand = ROOT_MATICK / "runtime" / "bin" / "ffmpeg.exe"
    if cand.is_file():
        return cand
    import shutil
    w = shutil.which("ffmpeg")
    return Path(w) if w else None


# ---------------------------------------------------------------------------
# Extractores locales (Fotos, Videos, PDFs, Office, Audio, Texto/Código)
# ---------------------------------------------------------------------------

def _imagen_a_jpeg_b64(img: "Image.Image", max_lado: int = 512, calidad: int = 86) -> str:
    rgb = img.convert("RGB")
    w, h = rgb.size
    if max(w, h) > max_lado:
        escala = max_lado / float(max(w, h))
        rgb = rgb.resize((max(16, int(w * escala)), max(16, int(h * escala))), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=calidad)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def extraer_foto(ruta: Path) -> dict[str, Any]:
    """Extrae vista visual (JPEG base64) + contexto seguro de la foto (sin coordenadas GPS)."""
    if Image is None:
        return {"contexto": f"Foto {ruta.name} en {ruta.parent.name}", "imagenes_b64": []}
    with Image.open(ruta) as im:
        w, h = im.size
        orient = "horizontal" if w > h else ("vertical" if h > w else "cuadrada")
        exif_partes: list[str] = []
        try:
            exif = im.getexif()
            if exif and ExifTags is not None:
                etiquetas = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
                # Nunca leer ni exponer GPSInfo por privacidad de Morlet
                for campo in ("DateTimeOriginal", "DateTime", "Make", "Model", "ImageDescription"):
                    val = etiquetas.get(campo)
                    if val:
                        exif_partes.append(f"{campo}: {str(val).strip()[:60]}")
        except Exception:
            pass
        rgb_small = im.convert("RGB")
        try:
            med = ImageStat.Stat(rgb_small).mean[:3]
            r, g, b = med
            if max(med) < 55:
                tono = "oscura/nocturna"
            elif min(med) > 205:
                tono = "muy clara/blanca"
            elif r > g + 25 and r > b + 25:
                tono = "tonos cálidos/rojos"
            elif b > r + 20 and b > g + 15:
                tono = "tonos fríos/azules"
            elif g > r + 15 and g > b + 15:
                tono = "tonos verdes/naturaleza"
            else:
                tono = "colores equilibrados"
        except Exception:
            tono = ""
        b64 = _imagen_a_jpeg_b64(rgb_small, max_lado=448)

    contexto = (
        f"Foto: {ruta.name} | Carpeta: {ruta.parent.name} | {w}x{h} ({orient})"
        + (f" | {tono}" if tono else "")
        + (f" | {' ; '.join(exif_partes)}" if exif_partes else "")
    )
    return {"contexto": contexto, "imagenes_b64": [b64], "width": w, "height": h}


def _extraer_audio_wav_b64(ruta: Path, max_seg: float = 8.0) -> str | None:
    """Extrae hasta `max_seg` segundos de audio mono 16 kHz WAV (base64) usando PyAV o ffmpeg."""
    try:
        import av  # type: ignore
        with av.open(str(ruta)) as cont:
            if not cont.streams.audio:
                return None
            stream = cont.streams.audio[0]
            resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
            chunks: list[bytes] = []
            muestras = 0
            limite = int(16000 * max_seg)
            for frame in cont.decode(stream):
                for rf in resampler.resample(frame):
                    arr = rf.to_ndarray()
                    raw = arr.tobytes()
                    chunks.append(raw)
                    muestras += arr.size
                    if muestras >= limite:
                        break
                if muestras >= limite:
                    break
            if not chunks:
                return None
            pcm = b"".join(chunks)[: limite * 2]
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        pass

    ff = localizar_ffmpeg()
    if ff is not None:
        try:
            proc = subprocess.run(
                [
                    str(ff), "-v", "error", "-i", str(ruta),
                    "-vn", "-t", str(max_seg), "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1",
                ],
                capture_output=True, timeout=12, check=False,
            )
            if proc.returncode == 0 and len(proc.stdout) > 44:
                return base64.b64encode(proc.stdout).decode("ascii")
        except Exception:
            pass
    return None


def extraer_video(ruta: Path, max_frames: int = 3) -> dict[str, Any]:
    """Extrae fotogramas clave con marca de tiempo, pista de audio y metadatos de video."""
    escenas: list[dict[str, Any]] = []
    dur_s = 0.0
    fps = 0.0
    w, h = 0, 0

    try:
        import cv2  # type: ignore
        cap = cv2.VideoCapture(str(ruta))
        if cap.isOpened():
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            dur_s = (total_f / fps) if (fps > 0.1 and total_f > 0) else 0.0

            fracciones = [0.15, 0.50, 0.82][:max_frames] if total_f >= 10 else [0.0]
            for frac in fracciones:
                idx = min(max(0, int(total_f * frac)), max(0, total_f - 1))
                if idx > 0:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = cap.read()
                if ok and frame is not None and Image is not None:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    im = Image.fromarray(rgb)
                    ts_s = (idx / fps) if fps > 0.1 else 0.0
                    mm, ss = divmod(int(ts_s), 60)
                    escenas.append({
                        "timestamp": f"{mm:02d}:{ss:02d}",
                        "b64": _imagen_a_jpeg_b64(im, max_lado=448),
                    })
            cap.release()
    except Exception:
        pass

    audio_b64 = _extraer_audio_wav_b64(ruta, max_seg=6.0)
    mm_t, ss_t = divmod(int(dur_s), 60)
    contexto = (
        f"Video: {ruta.name} | Carpeta: {ruta.parent.name} | "
        f"Duración: {mm_t:02d}:{ss_t:02d} | {w}x{h} @ {fps:.1f} fps | {len(escenas)} escenas"
        + (" | con audio" if audio_b64 else "")
    )
    return {"contexto": contexto, "escenas": escenas, "audio_b64": audio_b64, "duracion_s": round(dur_s, 1)}


def extraer_pdf(ruta: Path) -> dict[str, Any]:
    """Extrae texto, metadatos e imágenes JPEG embebidas de PDFs (soporta PDFs con texto y escaneados)."""
    # 1. Intentar pypdf o PyMuPDF si existieran en el entorno
    for mod in ("fitz", "pypdf"):
        try:
            if mod == "fitz":
                import fitz  # type: ignore
                doc = fitz.open(str(ruta))
                txts = [doc[i].get_text("text") for i in range(min(len(doc), 25))]
                doc.close()
                texto = "\n".join(txts).strip()
                if len(texto) > 30:
                    return {"texto": texto[:40000], "imagenes_b64": [], "metodo": "pymupdf"}
            else:
                import pypdf  # type: ignore
                rd = pypdf.PdfReader(str(ruta))
                txts = [(p.extract_text() or "") for p in rd.pages[:25]]
                texto = "\n".join(txts).strip()
                if len(texto) > 30:
                    return {"texto": texto[:40000], "imagenes_b64": [], "metodo": "pypdf"}
        except Exception:
            pass

    # 2. Extractor nativo en Python puro (FlateDecode + BT/ET Tj/TJ + metadatos + JPEG escaneados)
    raw = ruta.read_bytes()[:12_000_000]  # Tope seguro 12 MB en lectura rápida
    partes_txt: list[str] = []
    imgs_b64: list[str] = []

    # Metadatos /Title /Author /Subject
    for campo in (b"Title", b"Subject", b"Keywords", b"Author"):
        m = re.search(rb"/" + campo + rb"\s*\(([^)]{1,240})\)", raw)
        if m:
            s = m.group(1).decode("latin-1", "ignore").strip()
            if s:
                partes_txt.append(f"{campo.decode()}: {s}")

    def _decodificar_literal_pdf(b: bytes) -> str:
        out = bytearray()
        i, n = 0, len(b)
        while i < n:
            if b[i] == 92 and i + 1 < n:  # backslash
                c = b[i + 1]
                mapa = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, 40: 40, 41: 41, 92: 92}
                if c in mapa:
                    out.append(mapa[c])
                    i += 2
                elif 48 <= c <= 55:  # octal
                    oct_s = b[i + 1 : i + 4]
                    digs = re.match(rb"[0-7]{1,3}", oct_s)
                    if digs:
                        out.append(int(digs.group(0), 8) & 0xFF)
                        i += 1 + len(digs.group(0))
                    else:
                        i += 2
                else:
                    out.append(c)
                    i += 2
            else:
                out.append(b[i])
                i += 1
        if out.startswith(b"\xfe\xff"):
            return out[2:].decode("utf-16-be", "ignore")
        try:
            return out.decode("utf-8")
        except UnicodeDecodeError:
            return out.decode("latin-1", "ignore")

    def _extraer_texto_flujo(flujo: bytes) -> str:
        res: list[str] = []
        for bt in re.finditer(rb"BT\b(.*?)\bET", flujo, re.S):
            blk = bt.group(1)
            for m_lit in re.finditer(rb"\(((?:\\.|[^\\)])*)\)\s*(?:Tj|'|\"|\])", blk):
                t = _decodificar_literal_pdf(m_lit.group(1)).strip()
                if t:
                    res.append(t)
            for m_arr in re.finditer(rb"\[(.*?)\]\s*TJ", blk, re.S):
                sub = []
                for m_s in re.finditer(rb"\(((?:\\.|[^\\)])*)\)", m_arr.group(1)):
                    sub.append(_decodificar_literal_pdf(m_s.group(1)))
                joined = "".join(sub).strip()
                if joined:
                    res.append(joined)
        return " ".join(res)

    for m_st in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        datos = m_st.group(1)
        # Detectar JPEG embebido (PDF escaneado)
        if datos.startswith(b"\xff\xd8\xff") and len(imgs_b64) < 2 and Image is not None:
            try:
                with Image.open(io.BytesIO(datos)) as im:
                    if min(im.size) >= 80:
                        imgs_b64.append(_imagen_a_jpeg_b64(im, max_lado=448))
            except Exception:
                pass
            continue
        flujo = datos
        try:
            flujo = zlib.decompress(datos)
        except Exception:
            pass
        if b"BT" in flujo and b"ET" in flujo:
            t = _extraer_texto_flujo(flujo)
            if t:
                partes_txt.append(t)
        if sum(len(x) for x in partes_txt) > 30000:
            break

    texto = re.sub(r"\s+", " ", "\n".join(partes_txt)).strip()[:32000]
    return {"texto": texto, "imagenes_b64": imgs_b64, "metodo": "extractor_nativo_pdf"}


def extraer_office_o_texto(ruta: Path) -> str:
    ext = ruta.suffix.lower()
    if ext == ".docx":
        try:
            import docx  # type: ignore
            d = docx.Document(str(ruta))
            return "\n".join(p.text for p in d.paragraphs if p.text.strip())[:32000]
        except Exception:
            pass
    elif ext == ".xlsx":
        try:
            import openpyxl  # type: ignore
            wb = openpyxl.load_workbook(str(ruta), read_only=True, data_only=True)
            lineas: list[str] = []
            for hoja in wb.sheetnames[:6]:
                ws = wb[hoja]
                lineas.append(f"[Hoja: {hoja}]")
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= 120:
                        break
                    vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if vals:
                        lineas.append(" | ".join(vals[:12]))
            wb.close()
            return "\n".join(lineas)[:32000]
        except Exception:
            pass
    elif ext == ".pptx":
        try:
            import pptx  # type: ignore
            prs = pptx.Presentation(str(ruta))
            lineas = []
            for i, slide in enumerate(prs.slides[:40], 1):
                txts = [sh.text.strip() for sh in slide.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
                if txts:
                    lineas.append(f"[Diapositiva {i}] " + " ".join(txts))
            return "\n".join(lineas)[:32000]
        except Exception:
            pass
    try:
        crudo = ruta.read_bytes()[:65536]
        try:
            return crudo.decode("utf-8")
        except UnicodeDecodeError:
            return crudo.decode("latin-1", errors="ignore")
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Motor EmbeddingGemma 2 sobre Buki.cpp (RTX 5060, dentro de Matick)
# ---------------------------------------------------------------------------

class MotorEmbeddingGemma2:
    """EmbeddingGemma 2 ejecutado por Buki.cpp dentro de Matick (RTX 5060, sin llama.cpp ni procesos externos).

    Texto, visión (`gemma4v`) y audio (`gemma4a`) corren en Buki, validados contra la referencia:
    tokens idénticos y coseno ≥ 0.9997 en texto, ≥ 0.998 en imágenes de 120x90 a 4000x3000 y
    ≥ 0.998 en audio de 2 s a 65 s.
    """

    def __init__(
        self,
        modelo_gguf: Path = MODELO_GGUF_DEFAULT,
        mmproj_gguf: Path = MMPROJ_GGUF_DEFAULT,
        **_ignorados: Any,
    ) -> None:
        self.modelo_gguf = Path(modelo_gguf)
        self.mmproj_gguf = Path(mmproj_gguf)
        self._lock = threading.Lock()
        self._buki: Any = None
        self.arranque_ms: float = 0.0

    def disponible(self) -> dict[str, Any]:
        return {
            "modelo_existe": self.modelo_gguf.is_file(),
            "modelo_ruta": str(self.modelo_gguf),
            "modelo_mb": round(self.modelo_gguf.stat().st_size / 1048576.0, 2) if self.modelo_gguf.is_file() else 0.0,
            "mmproj_existe": self.mmproj_gguf.is_file(),
            "mmproj_ruta": str(self.mmproj_gguf),
            "motor": "Buki.cpp (PyTorch CUDA · RTX 5060)",
            "activo": bool(self._buki is not None and self._buki.cargado),
            "dim": DIM_EMBEDDING,
            "modalidades": ["texto", "código", "pdfs (texto + páginas escaneadas)", "office",
                            "fotos (píxeles gemma4v)", "videos (fotogramas gemma4v + pista de audio gemma4a)",
                            "audio (onda gemma4a)"],
            **({"buki": self._buki.estado()} if self._buki is not None else {}),
        }

    def asegurar_activo(self) -> None:
        with self._lock:
            if self._buki is not None and self._buki.cargado:
                return
            if not self.modelo_gguf.is_file():
                raise FileNotFoundError(f"No existe el modelo EmbeddingGemma 2: {self.modelo_gguf}")
            from motor.buki_embedding import BukiEmbeddingGemma2

            t0 = time.perf_counter()
            buki = BukiEmbeddingGemma2(self.modelo_gguf)
            buki.cargar()
            self._buki = buki
            self.arranque_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    def detener(self) -> None:
        """Libera la VRAM de EmbeddingGemma 2."""
        with self._lock:
            self._buki = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def embed_texto(self, texto: str) -> np.ndarray:
        self.asegurar_activo()
        limpio = texto.strip()[:2400] or "documento vacío"
        return self._buki.embed_texto(limpio)

    def embed_imagen(self, img_b64: str, contexto: str = "") -> np.ndarray:
        """Píxeles reales vía gemma4v en Buki: BOS <|image> [imagen] <image|> contexto EOS."""
        self.asegurar_activo()
        try:
            datos = base64.b64decode(img_b64)
            return self._buki.embed_imagen(datos, contexto.strip()[:300])
        except Exception:
            # Imagen corrupta o ilegible: al menos indexar su contexto textual
            return self.embed_texto(contexto.strip()[:300] or "imagen")

    def embed_audio(self, wav_b64: str, contexto: str = "") -> np.ndarray:
        """Onda real vía gemma4a en Buki: BOS <|audio> [audio] <audio|> contexto EOS."""
        self.asegurar_activo()
        try:
            return self._buki.embed_audio(base64.b64decode(wav_b64), contexto.strip()[:250])
        except Exception:
            # Audio ilegible: al menos indexar su contexto textual
            return self.embed_texto(contexto.strip()[:250] or "audio")


# ---------------------------------------------------------------------------
# Índice Semántico Multimodal en NVMe (`mmap` FP16 + RTX 5060 + SQLite FTS5)
# ---------------------------------------------------------------------------

class IndiceSemanticoPC:
    """Índice vectorial multimodal súper rápido para buscar en toda la PC."""

    def __init__(
        self,
        indice_dir: Path = INDICE_DIR_DEFAULT,
        motor: MotorEmbeddingGemma2 | None = None,
    ) -> None:
        self.indice_dir = Path(indice_dir)
        self.indice_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.indice_dir / "catalogo.sqlite3"
        self.vec_path = self.indice_dir / "vectores_fp16.bin"
        self.motor = motor or MotorEmbeddingGemma2()
        self._db_lock = threading.Lock()
        self._init_db()

    def _conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=30)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        return con

    def _init_db(self) -> None:
        with self._conectar() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS archivos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ruta TEXT UNIQUE NOT NULL,
                    nombre TEXT NOT NULL,
                    carpeta TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    tamano INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    indexado_en REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fragmentos (
                    vec_id INTEGER PRIMARY KEY,
                    archivo_id INTEGER NOT NULL,
                    subtipo TEXT NOT NULL,
                    etiqueta TEXT NOT NULL,
                    contexto TEXT NOT NULL,
                    activo INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (archivo_id) REFERENCES archivos(id)
                );
                CREATE INDEX IF NOT EXISTS idx_frag_arch ON fragmentos(archivo_id);
                CREATE INDEX IF NOT EXISTS idx_arch_tipo ON archivos(tipo);
                CREATE VIRTUAL TABLE IF NOT EXISTS fts_docs USING fts5(
                    ruta, nombre, tipo, contexto, tokenize='unicode61 remove_diacritics 2'
                );
                """
            )
        if not self.vec_path.exists():
            self.vec_path.write_bytes(b"")

    def _append_vectores(self, vectores: list[np.ndarray]) -> list[int]:
        if not vectores:
            return []
        mat = np.stack([v.astype(np.float16) for v in vectores], axis=0)
        bytes_por_vec = DIM_EMBEDDING * 2
        with self.vec_path.open("ab") as f:
            pos = f.tell()
            base_id = pos // bytes_por_vec
            f.write(mat.tobytes())
        return list(range(base_id, base_id + len(vectores)))

    def _indexar_uno(self, ruta: Path) -> list[tuple[str, str, str, np.ndarray]]:
        """Devuelve lista de (subtipo, etiqueta, contexto_texto, vector_768) para un archivo."""
        tipo = clasificar_tipo_archivo(ruta)
        salida: list[tuple[str, str, str, np.ndarray]] = []

        if tipo == "foto":
            info = extraer_foto(ruta)
            ctx = info["contexto"]
            if info["imagenes_b64"]:
                vec = self.motor.embed_imagen(info["imagenes_b64"][0], ctx)
            else:
                vec = self.motor.embed_texto(ctx)
            salida.append(("foto_visual", "imagen completa", ctx, vec))

        elif tipo == "video":
            info = extraer_video(ruta, max_frames=3)
            ctx_base = info["contexto"]
            for esc in info["escenas"]:
                et = f"escena {esc['timestamp']}"
                ctx_esc = f"{ctx_base} | Marca de tiempo: {esc['timestamp']}"
                vec = self.motor.embed_imagen(esc["b64"], ctx_esc)
                salida.append(("video_escena", et, ctx_esc, vec))
            if info["audio_b64"]:
                vec_a = self.motor.embed_audio(info["audio_b64"], ctx_base)
                salida.append(("video_audio", "pista de audio", ctx_base, vec_a))
            if not salida:
                salida.append(("video_meta", "metadatos", ctx_base, self.motor.embed_texto(ctx_base)))

        elif tipo == "pdf":
            info = extraer_pdf(ruta)
            texto = info["texto"]
            if texto:
                paso = 1400
                for idx in range(0, min(len(texto), 7000), paso):
                    trozo = texto[idx : idx + 1600].strip()
                    if not trozo:
                        continue
                    et = f"bloque {idx // paso + 1}"
                    ctx = f"PDF: {ruta.name} ({ruta.parent.name}) | {trozo}"
                    salida.append(("pdf_texto", et, ctx[:1800], self.motor.embed_texto(ctx)))
            for i_im, b64 in enumerate(info["imagenes_b64"][:2], 1):
                ctx_im = f"PDF escaneado: {ruta.name} | página/imagen {i_im}"
                salida.append(("pdf_imagen", f"imagen {i_im}", ctx_im, self.motor.embed_imagen(b64, ctx_im)))
            if not salida:
                ctx = f"PDF: {ruta.name} | Carpeta: {ruta.parent.name}"
                salida.append(("pdf_meta", "metadatos", ctx, self.motor.embed_texto(ctx)))

        elif tipo == "audio":
            ctx = f"Audio: {ruta.name} | Carpeta: {ruta.parent.name}"
            wav_b64 = _extraer_audio_wav_b64(ruta, max_seg=8.0)
            if wav_b64:
                salida.append(("audio_onda", "audio", ctx, self.motor.embed_audio(wav_b64, ctx)))
            else:
                salida.append(("audio_meta", "metadatos", ctx, self.motor.embed_texto(ctx)))

        else:
            texto = extraer_office_o_texto(ruta).strip()
            if texto:
                paso = 1100
                for idx in range(0, min(len(texto), 5500), paso):
                    trozo = texto[idx : idx + 1250].strip()
                    if not trozo:
                        continue
                    et = f"fragmento {idx // paso + 1}"
                    ctx = f"{tipo.upper()}: {ruta.name} ({ruta.parent.name}) | {trozo}"
                    salida.append((f"{tipo}_texto", et, ctx[:1400], self.motor.embed_texto(ctx)))
            else:
                ctx = f"Archivo: {ruta.name} | Carpeta: {ruta.parent.name}"
                salida.append((f"{tipo}_meta", "nombre", ctx, self.motor.embed_texto(ctx)))

        return salida

    def indexar_carpetas(
        self,
        carpetas: list[Path | str],
        max_archivos: int = 500,
        max_tamano_mb: float = 250.0,
        hilos: int = 3,
    ) -> dict[str, Any]:
        """Indexa de forma incremental archivos (fotos, videos, PDFs, código, docs, audio) en EmbeddingGemma 2."""
        t0 = time.perf_counter()
        self.motor.asegurar_activo()

        # Cargar registro actual (mtime/size) para saltar archivos sin cambios en milisegundos
        existentes: dict[str, tuple[int, int, int]] = {}
        with self._conectar() as con:
            for aid, r, sz, mt in con.execute("SELECT id, ruta, tamano, mtime_ns FROM archivos"):
                existentes[r] = (int(aid), int(sz), int(mt))

        pendientes: list[Path] = []
        saltados = 0
        max_bytes = int(max_tamano_mb * 1048576)

        for carpeta_raw in carpetas:
            base = Path(carpeta_raw)
            if not base.exists():
                continue
            if base.is_file():
                candidatos = [base]
            else:
                candidatos = []
                for dirpath, dirnames, filenames in os.walk(base):
                    dp = Path(dirpath)
                    dirnames[:] = [d for d in dirnames if not es_ruta_excluida(dp / d)]
                    for fn in filenames:
                        p = dp / fn
                        if p.suffix.lower() not in TODAS_EXT or es_ruta_excluida(p):
                            continue
                        candidatos.append(p)
                        if len(candidatos) + len(pendientes) >= max_archivos * 3:
                            break
                    if len(candidatos) + len(pendientes) >= max_archivos * 3:
                        break

            for p in candidatos:
                if len(pendientes) >= max_archivos:
                    break
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= 0 or st.st_size > max_bytes:
                    continue
                clave = str(p.resolve())
                prev = existentes.get(clave)
                if prev is not None and prev[1] == st.st_size and prev[2] == st.st_mtime_ns:
                    saltados += 1
                    continue
                pendientes.append(p.resolve())

        indexados = 0
        errores: list[str] = []
        vectores_nuevos = 0

        def _procesar(p: Path) -> tuple[Path, os.stat_result | None, list[tuple[str, str, str, np.ndarray]], str | None]:
            try:
                st = p.stat()
                items = self._indexar_uno(p)
                return p, st, items, None
            except Exception as exc:
                return p, None, [], f"{p.name}: {exc}"

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(int(hilos), 4))) as ex:
            for p, st, items, err in ex.map(_procesar, pendientes):
                if err is not None or st is None:
                    if err:
                        errores.append(err)
                    continue
                if not items:
                    continue
                clave = str(p)
                tipo = clasificar_tipo_archivo(p)
                with self._db_lock:
                    vec_ids = self._append_vectores([it[3] for it in items])
                    with self._conectar() as con:
                        prev = existentes.get(clave)
                        if prev is not None:
                            con.execute("UPDATE fragmentos SET activo=0 WHERE archivo_id=?", (prev[0],))
                            con.execute("DELETE FROM fts_docs WHERE ruta=?", (clave,))
                            con.execute(
                                "UPDATE archivos SET tamano=?, mtime_ns=?, indexado_en=?, tipo=? WHERE id=?",
                                (st.st_size, st.st_mtime_ns, time.time(), tipo, prev[0]),
                            )
                            arch_id = prev[0]
                        else:
                            cur = con.execute(
                                "INSERT INTO archivos(ruta, nombre, carpeta, tipo, tamano, mtime_ns, indexado_en) VALUES(?,?,?,?,?,?,?)",
                                (clave, p.name, str(p.parent), tipo, st.st_size, st.st_mtime_ns, time.time()),
                            )
                            arch_id = int(cur.lastrowid)
                            existentes[clave] = (arch_id, st.st_size, st.st_mtime_ns)

                        resumen_fts = " ".join(it[2][:500] for it in items[:3])
                        con.execute(
                            "INSERT INTO fts_docs(ruta, nombre, tipo, contexto) VALUES(?,?,?,?)",
                            (clave, p.name, tipo, resumen_fts),
                        )
                        for vid, (subtipo, etiqueta, ctx, _) in zip(vec_ids, items):
                            con.execute(
                                "INSERT INTO fragmentos(vec_id, archivo_id, subtipo, etiqueta, contexto, activo) VALUES(?,?,?,?,?,1)",
                                (vid, arch_id, subtipo, etiqueta, ctx[:2000]),
                            )
                    indexados += 1
                    vectores_nuevos += len(vec_ids)

        dt = max(1e-6, time.perf_counter() - t0)
        return {
            "ok": True,
            "carpetas": [str(c) for c in carpetas],
            "archivos_indexados": indexados,
            "archivos_sin_cambios": saltados,
            "vectores_nuevos": vectores_nuevos,
            "errores": errores[:10],
            "tiempo_ms": round(dt * 1000.0, 2),
            "estado_indice": self.estadisticas(),
        }

    def buscar(
        self,
        consulta: str = "",
        imagen_ruta: Path | str | None = None,
        tipo: str = "todos",
        carpeta: str | None = None,
        limite: int = 10,
    ) -> dict[str, Any]:
        """Búsqueda semántica + léxica instantánea (NVMe `mmap` FP16 + RTX 5060 Tensor Cores)."""
        t0 = time.perf_counter()
        if not consulta.strip() and not imagen_ruta:
            return {"ok": False, "error": "Indica una consulta de texto o una imagen de referencia.", "resultados": []}

        t_emb0 = time.perf_counter()
        if imagen_ruta:
            p_im = Path(imagen_ruta)
            if not p_im.is_file():
                return {"ok": False, "error": f"No existe la imagen de referencia: {p_im}", "resultados": []}
            info_im = extraer_foto(p_im)
            q_vec = self.motor.embed_imagen(info_im["imagenes_b64"][0], consulta) if info_im["imagenes_b64"] else self.motor.embed_texto(consulta or p_im.name)
        else:
            q_vec = self.motor.embed_texto(consulta)
        emb_ms = round((time.perf_counter() - t_emb0) * 1000.0, 2)

        t_scan0 = time.perf_counter()
        tam_vec = self.vec_path.stat().st_size if self.vec_path.is_file() else 0
        n_vecs = tam_vec // (DIM_EMBEDDING * 2)
        if n_vecs == 0:
            return {
                "ok": True,
                "consulta": consulta,
                "resultados": [],
                "embed_ms": emb_ms,
                "busqueda_ms": 0.0,
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "aviso": "El índice de EmbeddingGemma 2 aún está vacío. Indexa carpetas primero.",
            }

        # Mapear vectores FP16 zero-copy desde NVMe BIWIN X570H PRO y calcular similitud en GPU RTX 5060
        with self.vec_path.open("rb") as f:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                mat_np = np.frombuffer(mm, dtype=np.float16, count=n_vecs * DIM_EMBEDDING).reshape(n_vecs, DIM_EMBEDDING)
                try:
                    if torch is not None and torch.cuda.is_available() and n_vecs >= 64:
                        with torch.inference_mode():
                            mat_t = torch.from_numpy(mat_np.copy()).to(device="cuda", dtype=torch.float16, non_blocking=True)
                            q_t = torch.from_numpy(q_vec).to(device="cuda", dtype=torch.float16)
                            sims = (mat_t @ q_t).float().cpu().numpy()
                    else:
                        sims = mat_np.astype(np.float32) @ q_vec
                finally:
                    del mat_np

        # Bonus léxico FTS5 (para coincidencias exactas de nombre de archivo, carpeta o palabra clave)
        fts_boost: dict[str, float] = {}
        if consulta.strip():
            # Sólo palabras con contenido: las vacías ("el", "en", "con"...) aparecen en casi todo documento
            # de texto y le daban +0.18 a cualquier .txt frente a fotos con mejor similitud semántica.
            tokens = [t for t in re.findall(r"[A-Za-zÁÉÍÓÚáéíóúÑñ0-9_]{3,}", consulta)
                      if t.lower() not in _PALABRAS_VACIAS][:8]
            if tokens:
                q_fts = " OR ".join(f'"{t}"*' for t in tokens)
                try:
                    with self._conectar() as con:
                        for rank_i, (r_fts,) in enumerate(
                            con.execute("SELECT ruta FROM fts_docs WHERE fts_docs MATCH ? LIMIT 40", (q_fts,))
                        ):
                            # desempate léxico: las diferencias semánticas reales son de 0.05–0.1, así que un
                            # bono de 0.18 por coincidir "tono" con "tonos" imponía resultados peores
                            fts_boost[r_fts] = max(0.02, 0.06 - rank_i * 0.002)
                except sqlite3.OperationalError:
                    pass

        # Pre-seleccionar los mejores candidatos vectoriales
        top_cand = min(n_vecs, max(limite * 12, 120))
        if top_cand < n_vecs:
            idxs = np.argpartition(sims, -top_cand)[-top_cand:]
            idxs = idxs[np.argsort(sims[idxs])[::-1]]
        else:
            idxs = np.argsort(sims)[::-1]

        tipo_filtro = (tipo or "todos").strip().lower()
        carpeta_norm = str(Path(carpeta).resolve()).lower() if carpeta else ""

        placeholders = ",".join("?" for _ in idxs)
        mejores_por_ruta: dict[str, dict[str, Any]] = {}
        with self._conectar() as con:
            sql = f"""
                SELECT f.vec_id, a.ruta, a.nombre, a.carpeta, a.tipo, a.tamano, f.subtipo, f.etiqueta, f.contexto
                FROM fragmentos f
                JOIN archivos a ON a.id = f.archivo_id
                WHERE f.activo = 1 AND f.vec_id IN ({placeholders})
            """
            for vec_id, ruta_s, nombre, carp, tp, tam, subtipo, etiqueta, ctx in con.execute(sql, [int(i) for i in idxs]):
                if tipo_filtro != "todos" and tp != tipo_filtro:
                    continue
                if carpeta_norm and not ruta_s.lower().startswith(carpeta_norm):
                    continue
                sim_sem = float(sims[int(vec_id)])
                # Calibración por modalidad: los vectores de audio de EmbeddingGemma 2 se parecen ~0.067 más a
                # cualquier consulta de texto que los documentos (medido: 20 consultas x 40 sonidos de Windows).
                # Sólo aplica a consultas de texto; con imagen de referencia se compara en crudo.
                sesgo = _SESGO_MODALIDAD.get(subtipo, 0.0) if not imagen_ruta else 0.0
                score = sim_sem - sesgo + fts_boost.get(ruta_s, 0.0)
                prev = mejores_por_ruta.get(ruta_s)
                if prev is None or score > prev["score"]:
                    mejores_por_ruta[ruta_s] = {
                        "ruta": ruta_s,
                        "nombre": nombre,
                        "carpeta": carp,
                        "tipo": tp,
                        "tamano_kb": round(tam / 1024.0, 1),
                        "subtipo": subtipo,
                        "etiqueta": etiqueta,
                        "similitud": round(sim_sem, 4),
                        "score": round(score, 4),
                        "contexto": ctx[:360],
                    }

        ordenados = sorted(mejores_por_ruta.values(), key=lambda x: x["score"], reverse=True)[: int(limite)]
        scan_ms = round((time.perf_counter() - t_scan0) * 1000.0, 2)
        return {
            "ok": True,
            "consulta": consulta,
            "imagen_referencia": str(imagen_ruta) if imagen_ruta else None,
            "tipo": tipo_filtro,
            "vectores_evaluados": n_vecs,
            "embed_ms": emb_ms,
            "busqueda_ms": scan_ms,
            "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "resultados": ordenados,
        }

    def estadisticas(self) -> dict[str, Any]:
        por_tipo: dict[str, int] = {}
        total_archivos = 0
        total_frags = 0
        with self._conectar() as con:
            for tp, cnt in con.execute("SELECT tipo, COUNT(*) FROM archivos GROUP BY tipo"):
                por_tipo[str(tp)] = int(cnt)
                total_archivos += int(cnt)
            row = con.execute("SELECT COUNT(*) FROM fragmentos WHERE activo=1").fetchone()
            total_frags = int(row[0]) if row else 0
        vec_mb = round((self.vec_path.stat().st_size if self.vec_path.is_file() else 0) / 1048576.0, 2)
        return {
            "indice_dir": str(self.indice_dir),
            "total_archivos": total_archivos,
            "total_fragmentos_vectores": total_frags,
            "vectores_fp16_mb": vec_mb,
            "por_tipo": por_tipo,
            "motor": self.motor.disponible(),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Buscador Semántico Multimodal EmbeddingGemma 2 para Matick.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("indexar", help="Indexar una o más carpetas de la PC.")
    p_idx.add_argument("carpetas", nargs="+")
    p_idx.add_argument("--max", type=int, default=400)

    p_bus = sub.add_parser("buscar", help="Buscar fotos, videos, PDFs, código y documentos.")
    p_bus.add_argument("consulta")
    p_bus.add_argument("--tipo", default="todos")
    p_bus.add_argument("--carpeta", default=None)
    p_bus.add_argument("--limite", type=int, default=10)
    p_bus.add_argument("--imagen", default=None)

    sub.add_parser("estado", help="Ver estado del motor EmbeddingGemma 2 y del índice.")

    args = parser.parse_args()
    indice = IndiceSemanticoPC()
    try:
        if args.cmd == "estado":
            print(json.dumps(indice.estadisticas(), indent=2, ensure_ascii=False))
        elif args.cmd == "indexar":
            print(json.dumps(indice.indexar_carpetas(args.carpetas, max_archivos=args.max), indent=2, ensure_ascii=False))
        elif args.cmd == "buscar":
            print(
                json.dumps(
                    indice.buscar(args.consulta, imagen_ruta=args.imagen, tipo=args.tipo, carpeta=args.carpeta, limite=args.limite),
                    indent=2,
                    ensure_ascii=False,
                )
            )
    finally:
        indice.motor.detener()


if __name__ == "__main__":
    main()
