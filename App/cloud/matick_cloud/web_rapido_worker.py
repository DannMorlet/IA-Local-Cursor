"""Worker rápido de investigación web/video/foto para Matick Studio LM.

Corre con el Python portable «runtime\\web-investigar\\python» (fuera del servidor, que es solo stdlib)
y deja residentes los motores pesados para que cada consulta tarde 1–3 s:

  * video  -> yt-dlp (metadatos + subtítulos sin descargar el MP4); si no hay subtítulos, baja solo el
              audio y lo transcribe con faster-whisper large-v3-turbo en CUDA (int8_float16); además
              saca 3–5 frames por cambio de escena con FFmpeg y les pasa OCR.
  * foto   -> exiftool -j (cámara/fecha/GPS) + OCR local (RapidOCR/ONNX).
  * web    -> crawl4ai (Chromium headless con JS) en asyncio, markdown filtrado por relevancia (BM25).

Todo se resuelve con rutas relativas a la carpeta del proyecto (portátil a otra PC).

Protocolo stdin/stdout, una línea JSON por petición (se atienden en paralelo):
  entrada: {"id": 1, "op": "video"|"foto"|"web"|"ping", ...}
  salida:  {"id": 1, "ok": true, ..., "ms": 1234.5}
Primera línea emitida: {"listo": true, "motores": {...}}.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
RT = ROOT / "runtime" / "web-investigar"
FFMPEG = ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE = ROOT / "tools" / "ffmpeg" / "bin" / "ffprobe.exe"
EXIFTOOL = ROOT / "tools" / "exiftool" / "exiftool.exe"
WHISPER_DIR = ROOT / "modelos" / "whisper" / "faster-whisper-large-v3-turbo"
TMP_BASE = RT / "tmp"

# Todo dentro del proyecto: cachés, navegadores y datos de crawl4ai.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(RT / "navegadores"))
os.environ.setdefault("CRAWL4_AI_BASE_DIRECTORY", str(RT / "datos"))
os.environ.setdefault("HF_HOME", str(RT / "cache" / "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TQDM_DISABLE", "1")
os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")
(RT / "datos").mkdir(parents=True, exist_ok=True)
TMP_BASE.mkdir(parents=True, exist_ok=True)

# DLLs de CUDA (cuBLAS/cuDNN) instaladas como paquetes pip dentro del Python portable.
_site = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
if _site.is_dir():
    for _bin in _site.glob("*/bin"):
        try:
            os.add_dll_directory(str(_bin))
            os.environ["PATH"] = str(_bin) + os.pathsep + os.environ.get("PATH", "")
        except OSError:
            pass

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")
_CANAL = sys.stdout
sys.stdout = sys.stderr  # stdout queda reservado al protocolo JSON
_LOCK_OUT = threading.Lock()

_NO_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_POOL_AUX = ThreadPoolExecutor(max_workers=4, thread_name_prefix="aux")


def _emitir(obj: dict[str, Any]) -> None:
    with _LOCK_OUT:
        _CANAL.write(json.dumps(obj, ensure_ascii=False) + "\n")
        _CANAL.flush()


def _log(msg: str) -> None:
    sys.stderr.write(f"[web_rapido] {msg}\n")
    sys.stderr.flush()


# ------------------------------------------------------------------ Whisper residente (perezoso)
_whisper = None
_whisper_info = ""
_whisper_lock = threading.Lock()


def _cargar_whisper():
    global _whisper, _whisper_info
    with _whisper_lock:
        if _whisper is not None:
            return _whisper
        from faster_whisper import WhisperModel

        errores = []
        p_hilos = max(1, int(os.environ.get("MATICK_CPU_PCORES") or os.environ.get("OMP_NUM_THREADS") or "6"))
        for device, ctype in (("cuda", "int8_float16"), ("cuda", "float16"), ("cpu", "int8")):
            try:
                kw = {"cpu_threads": p_hilos} if device == "cpu" else {}
                _whisper = WhisperModel(str(WHISPER_DIR), device=device, compute_type=ctype, **kw)
                _whisper_info = f"{device}/{ctype}"
                _log(f"Whisper large-v3-turbo cargado en {_whisper_info}")
                return _whisper
            except Exception as exc:  # GPU llena o sin CUDA: se degrada sin romper
                errores.append(f"{device}/{ctype}: {exc}")
        raise RuntimeError("No se pudo cargar Whisper: " + " | ".join(errores))


def _audio_16k(audio: Path | str, http_headers: dict | None = None):
    """Decodifica (archivo o URL de stream) con el FFmpeg del proyecto a PCM 16 kHz mono (evita PyAV)."""
    import numpy as np

    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error"]
    if http_headers:
        hdr = "".join(f"{k}: {v}\r\n" for k, v in http_headers.items() if k.lower() in ("user-agent", "referer", "cookie", "origin"))
        if hdr:
            cmd += ["-headers", hdr]
    p = subprocess.run(
        cmd + ["-i", str(audio), "-vn", "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=120, creationflags=_NO_VENTANA,
    )
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("FFmpeg no pudo decodificar el audio: " + p.stderr.decode("utf-8", "replace")[:300])
    return np.frombuffer(p.stdout, np.int16).astype(np.float32) / 32768.0


def _transcribir(audio: Path | str, idioma: str | None = None, http_headers: dict | None = None,
                 prompt: str | None = None, beam: int = 1) -> dict[str, Any]:
    modelo = _cargar_whisper()
    extra: dict[str, Any] = {}
    if prompt:
        # Notas de voz: el prompt orienta a español de México natural y a los nombres propios de Morlet.
        extra["initial_prompt"] = str(prompt)[:400]
        extra["vad_parameters"] = {"min_silence_duration_ms": 700, "speech_pad_ms": 300}
    segs, info = modelo.transcribe(
        _audio_16k(audio, http_headers),
        language=idioma or None,
        beam_size=max(1, min(int(beam or 1), 8)),
        vad_filter=True,
        condition_on_previous_text=False,
        **extra,
    )
    lineas = []
    for s in segs:
        t = s.text.strip()
        if t:
            lineas.append(f"[{int(s.start) // 60}:{int(s.start) % 60:02d}] {t}")
    return {"texto": "\n".join(lineas), "idioma": info.language, "motor": f"faster-whisper large-v3-turbo ({_whisper_info})"}


# ------------------------------------------------------------------ OCR residente
_ocr = None
_ocr_lock = threading.Lock()


def _ocr_imagen(ruta: Path) -> str:
    global _ocr
    with _ocr_lock:
        if _ocr is None:
            from rapidocr import RapidOCR

            _ocr = RapidOCR()
        try:
            res = _ocr(str(ruta))
        except Exception as exc:
            return f"(OCR falló: {exc})"
    txts = list(getattr(res, "txts", None) or [])
    scores = list(getattr(res, "scores", None) or [1.0] * len(txts))
    return " ".join(t for t, sc in zip(txts, scores) if t and float(sc) >= 0.6).strip()


# ------------------------------------------------------------------ yt-dlp
def _ydl_opts(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 12,
        "extractor_retries": 1,
        "ffmpeg_location": str(FFMPEG.parent),
        "cachedir": str(RT / "cache" / "yt-dlp"),
    }
    # Cookies del navegador: solo si el usuario lo activa (MATICK_YTDLP_COOKIES=chrome|edge|firefox).
    nav = os.environ.get("MATICK_YTDLP_COOKIES", "").strip().lower()
    if nav:
        opts["cookiesfrombrowser"] = (nav,)
    if extra:
        opts.update(extra)
    return opts


def _vtt_a_texto(vtt: str) -> str:
    out: list[str] = []
    ultimo = ""
    for ln in vtt.splitlines():
        s = ln.strip()
        if not s or s == "WEBVTT" or "-->" in s or s.isdigit() or s.startswith(("Kind:", "Language:", "NOTE")):
            continue
        s = re.sub(r"<[^>]+>", "", s).strip()
        if s and s != ultimo and s not in ("[Música]", "[Music]", "[Aplausos]", "[Applause]"):
            out.append(s)
            ultimo = s
    return " ".join(out)


def _json3_a_texto(raw: str) -> str:
    data = json.loads(raw)
    piezas, ultimo = [], ""
    for ev in data.get("events", []):
        linea = "".join(str(s.get("utf8") or "") for s in (ev.get("segs") or []) if isinstance(s, dict))
        linea = re.sub(r"\s+", " ", linea).strip()
        if linea and linea != ultimo:
            piezas.append(linea)
            ultimo = linea
    return " ".join(piezas)


def _elegir_subs(info: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    for fuente, sufijo in (("subtitles", "manual"), ("automatic_captions", "auto")):
        pistas = info.get(fuente) or {}
        orig = str(info.get("language") or "")
        orden = [orig] if orig else []
        orden += [l for l in pistas if l.startswith("es")] + [l for l in pistas if l.startswith("en")]
        for lang in orden:
            if lang not in pistas:
                continue
            fmts = pistas[lang] or []
            # En automáticas, «xx-orig» o el idioma original; evita traducciones automáticas si hay original.
            for pref in ("json3", "vtt", "srv1"):
                for f in fmts:
                    if f.get("ext") == pref and f.get("url"):
                        return f"{lang} ({sufijo})", f
    return "", None


def _descargar_texto(ydl, url: str) -> str:
    with ydl.urlopen(url) as r:
        return r.read(3_000_000).decode("utf-8", errors="replace")


def _frames_clave(video_url: str, carpeta: Path, max_frames: int = 4, http_headers: dict | None = None) -> list[Path]:
    """Saca frames por cambio de escena leyendo el stream directo (sin bajar el MP4 completo)."""
    if not FFMPEG.is_file():
        return []
    patron = carpeta / "frame_%02d.jpg"
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y"]
    if http_headers:
        hdr = "".join(f"{k}: {v}\r\n" for k, v in http_headers.items() if k.lower() in ("user-agent", "referer", "cookie"))
        if hdr:
            cmd += ["-headers", hdr]
    cmd += [
        "-t", "180", "-i", video_url,
        "-vf", "select='eq(n\\,0)+gt(scene\\,0.35)',scale=960:-2",
        "-fps_mode", "vfr", "-frames:v", str(max_frames), "-q:v", "4", str(patron),
    ]
    try:
        subprocess.run(cmd, timeout=25, capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_VENTANA)
    except Exception:
        return []
    return sorted(carpeta.glob("frame_*.jpg"))


def op_video(req: dict[str, Any]) -> dict[str, Any]:
    import yt_dlp

    url = str(req["url"])
    transcribir = bool(req.get("transcribir", True))
    frames = bool(req.get("frames", True))
    max_seg_audio = int(req.get("max_segundos_audio", 900))
    t0 = time.perf_counter()
    with yt_dlp.YoutubeDL(_ydl_opts()) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("_type") == "playlist" and info.get("entries"):
            info = next(e for e in info["entries"] if e)
        meta = {
            "titulo": info.get("title") or "",
            "autor": info.get("uploader") or info.get("channel") or info.get("creator") or "",
            "perfil": info.get("uploader_url") or info.get("channel_url") or "",
            "plataforma": info.get("extractor_key") or info.get("extractor") or "",
            "url": info.get("webpage_url") or url,
            "fecha": info.get("upload_date") or "",
            "duracion_s": info.get("duration") or 0,
            "vistas": info.get("view_count"),
            "likes": info.get("like_count"),
            "comentarios": info.get("comment_count"),
            "descripcion": (info.get("description") or "")[:5000],
            "etiquetas": (info.get("tags") or [])[:15],
            "capitulos": [f"{int(c.get('start_time', 0)) // 60}:{int(c.get('start_time', 0)) % 60:02d} {c.get('title', '')}" for c in (info.get("chapters") or [])][:40],
        }
        t_meta = time.perf_counter() - t0
        transcripcion, fuente_tr = "", ""
        etiqueta, pista = _elegir_subs(info)
        if pista:
            try:
                raw = _descargar_texto(ydl, pista["url"])
                transcripcion = _json3_a_texto(raw) if pista.get("ext") == "json3" else _vtt_a_texto(raw)
                fuente_tr = f"subtítulos {etiqueta}"
            except Exception as exc:
                _log(f"subtítulos fallaron: {exc}")

        t_subs = time.perf_counter() - t0 - t_meta

    tmp = Path(tempfile.mkdtemp(prefix="v_", dir=TMP_BASE))
    tiempos: dict[str, float] = {"metadatos": round(t_meta * 1000), "subtitulos": round(t_subs * 1000)}
    fmts = info.get("formats") or []

    def _frames_ocr() -> list[str]:
        t1 = time.perf_counter()
        salida: list[str] = []
        vfmts = [f for f in fmts if f.get("vcodec") not in (None, "none") and f.get("url") and (f.get("height") or 0) <= 720 and str(f.get("protocol", "")).startswith("http")]
        vfmts.sort(key=lambda f: -(f.get("height") or 0))
        src = vfmts[0] if vfmts else (info if info.get("url") else None)
        if src is not None:
            for i, fr in enumerate(_frames_clave(src["url"], tmp, int(req.get("max_frames", 4)), src.get("http_headers")), 1):
                txt = _ocr_imagen(fr)
                if txt and len(txt) >= 4:
                    salida.append(f"Frame {i}: {txt[:400]}")
        tiempos["frames_ocr"] = round((time.perf_counter() - t1) * 1000)
        return salida

    try:
        hilo_frames = _POOL_AUX.submit(_frames_ocr) if frames else None
        dur = float(meta["duracion_s"] or 0)
        if transcribir and (len(transcripcion) < 40 or req.get("forzar_whisper")) and (dur == 0 or dur <= max_seg_audio):
            t1 = time.perf_counter()
            audio = [f for f in fmts if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none") and f.get("url")]
            audio.sort(key=lambda f: (f.get("abr") or 999))  # el más ligero basta para voz
            elegido = audio[0] if audio else next((f for f in fmts if f.get("acodec") not in (None, "none") and f.get("url")), None)
            if elegido is None and info.get("url"):
                elegido = info
            if elegido is not None:
                # FFmpeg lee el stream de audio directo a PCM 16 kHz: sin archivo intermedio ni 2.ª extracción.
                tr = _transcribir(str(elegido["url"]), http_headers=elegido.get("http_headers") or info.get("http_headers"))
                transcripcion = tr["texto"]
                fuente_tr = f"{tr['motor']} · idioma {tr['idioma']}"
            tiempos["whisper"] = round((time.perf_counter() - t1) * 1000)
        ocr_frames = hilo_frames.result(timeout=40) if hilo_frames else []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {
        "ok": True,
        **meta,
        "transcripcion": transcripcion[: int(req.get("max_caracteres", 20000))],
        "fuente_transcripcion": fuente_tr,
        "texto_en_pantalla": ocr_frames,
        "tiempos_ms": tiempos,
    }


# ------------------------------------------------------------------ Foto
def op_foto(req: dict[str, Any]) -> dict[str, Any]:
    from urllib.request import Request, urlopen

    tmp = Path(tempfile.mkdtemp(prefix="f_", dir=TMP_BASE))
    try:
        if req.get("ruta"):
            ruta = Path(req["ruta"])
        else:
            url = str(req["url"])
            ext = (re.search(r"\.(jpe?g|png|webp|gif|heic|tiff?|bmp)(?:$|\?)", url, re.I) or [None, "jpg"])[1]
            ruta = tmp / f"img.{ext}"
            r = urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=12)
            ruta.write_bytes(r.read(25_000_000))
        exif: dict[str, Any] = {}
        if EXIFTOOL.is_file():
            p = subprocess.run([str(EXIFTOOL), "-j", "-n", "-G1", "-charset", "utf8", str(ruta)], capture_output=True, stdin=subprocess.DEVNULL, timeout=15, creationflags=_NO_VENTANA)
            try:
                exif = (json.loads(p.stdout.decode("utf-8", errors="replace")) or [{}])[0]
            except ValueError:
                exif = {}
        interesantes = {}
        for k, v in exif.items():
            kl = k.lower()
            if any(w in kl for w in ("make", "model", "lens", "datetimeoriginal", "createdate", "gpslatitude", "gpslongitude", "gpsaltitude", "imagesize", "software", "artist", "copyright", "description", "title", "keywords", "city", "country")):
                interesantes[k] = v
        lat = next((v for k, v in exif.items() if k.lower().endswith("gpslatitude")), None)
        lon = next((v for k, v in exif.items() if k.lower().endswith("gpslongitude")), None)
        return {
            "ok": True,
            "exif": interesantes,
            "gps": {"lat": lat, "lon": lon, "mapa": f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=16/{lat}/{lon}"} if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) else None,
            "texto_ocr": _ocr_imagen(ruta)[:6000],
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ Web con crawl4ai (loop asyncio residente)
_loop = asyncio.new_event_loop()
threading.Thread(target=_loop.run_forever, daemon=True, name="crawl4ai-loop").start()
_crawler = None
_crawler_lock = asyncio.Lock()


async def _get_crawler():
    global _crawler
    async with _crawler_lock:
        if _crawler is None:
            from crawl4ai import AsyncWebCrawler, BrowserConfig

            cfg = BrowserConfig(headless=True, verbose=False, text_mode=True, light_mode=True,
                                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
            _crawler = AsyncWebCrawler(config=cfg)
            await _crawler.start()
        return _crawler


async def _crawl(urls: list[str], consulta: str, max_chars: int) -> list[dict[str, Any]]:
    from crawl4ai import CacheMode, CrawlerRunConfig
    from crawl4ai.content_filter_strategy import BM25ContentFilter, PruningContentFilter
    from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

    filtro = BM25ContentFilter(user_query=consulta, bm25_threshold=1.0) if consulta else PruningContentFilter(threshold=0.45)
    run = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        markdown_generator=DefaultMarkdownGenerator(content_filter=filtro, options={"ignore_images": True}),
        excluded_tags=["nav", "footer", "aside", "form", "header"],
        remove_overlay_elements=True,
        page_timeout=10000,
        wait_until="domcontentloaded",
        delay_before_return_html=0.4,
        verbose=False,
    )
    crawler = await _get_crawler()
    # Enlaces de Google News: esperan a que el JS redirija al artículo real del medio.
    gnews = [u for u in urls if "news.google.com/" in u and "/articles/" in u]
    normales = [u for u in urls if u not in gnews]
    tareas = []
    if normales:
        tareas.append(crawler.arun_many(normales, config=run))
    if gnews:
        run_g = run.clone(wait_until="load", page_timeout=15000, delay_before_return_html=0.6,
                          wait_for="js:() => !location.hostname.endsWith('news.google.com')")
        tareas.append(crawler.arun_many(gnews, config=run_g))
    resultados = [r for lote in await asyncio.gather(*tareas) for r in lote]
    salida = []
    for r in resultados:
        md = getattr(r, "markdown", None)
        crudo = str(getattr(md, "raw_markdown", "") or md or "")
        fit = str(getattr(md, "fit_markdown", "") or "")
        texto = fit if len(fit) >= 300 else crudo
        meta = getattr(r, "metadata", None) or {}
        salida.append({
            "url": getattr(r, "redirected_url", None) or r.url,
            "ok": bool(r.success) and len(texto) > 80 and int(getattr(r, "status_code", 200) or 200) < 400,
            "status": getattr(r, "status_code", None),
            "titulo": meta.get("title") or meta.get("og:title") or "",
            "descripcion": meta.get("description") or meta.get("og:description") or "",
            "markdown": texto[:max_chars],
            "error": "" if r.success else str(getattr(r, "error_message", ""))[:300],
        })
    return salida


_CAPTCHA = re.compile(r"(?i)(captcha|unusual traffic|are you a robot|verify you are human|anomaly-modal|challenge-form)")


def _parsear_brave(html: str) -> list[dict[str, str]]:
    from bs4 import BeautifulSoup

    s = BeautifulSoup(html, "html.parser")
    salida: list[dict[str, str]] = []
    for b in s.select('div.snippet[data-type="web"]') or s.select("div.snippet"):
        a = next((x for x in b.select("a[href]") if str(x.get("href", "")).startswith("http") and "brave.com" not in str(x.get("href"))), None)
        if a is None:
            continue
        tit = b.select_one(".search-snippet-title, .title")
        desc = b.select_one(".generic-snippet .content, .snippet-description, .content")
        fecha = desc.select_one("span.t-secondary") if desc else None
        salida.append({
            "titulo": (tit.get_text(" ", strip=True) if tit else a.get_text(" ", strip=True))[:300],
            "url": str(a["href"]),
            "fragmento": (desc.get_text(" ", strip=True) if desc else "")[:600],
            "fecha": fecha.get_text(" ", strip=True).rstrip(" -") if fecha else "",
            "motor": "brave",
        })
    return salida


async def _serp_brave(consulta: str) -> tuple[list[dict[str, str]], str]:
    from urllib.parse import quote_plus

    from crawl4ai import CacheMode, CrawlerRunConfig

    crawler = await _get_crawler_serp()
    run = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=10000, wait_until="domcontentloaded",
                           delay_before_return_html=0.3, verbose=False)
    r = await crawler.arun("https://search.brave.com/search?source=web&q=" + quote_plus(consulta), config=run)
    html = r.html or ""
    res = _parsear_brave(html)
    aviso = "captcha" if (not res and _CAPTCHA.search(html)) else ""
    return res, aviso


_crawler_serp = None
_crawler_serp_lock = asyncio.Lock()


async def _get_crawler_serp():
    """Navegador aparte (con imágenes/CSS normales) para páginas de resultados: el de lectura va en modo texto."""
    global _crawler_serp
    async with _crawler_serp_lock:
        if _crawler_serp is None:
            from crawl4ai import AsyncWebCrawler, BrowserConfig

            _crawler_serp = AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False))
            await _crawler_serp.start()
        return _crawler_serp


def _serp_ddgs(consulta: str, region: str, maximo: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    salida = []
    for backend in ("bing", "yahoo"):
        try:
            for x in DDGS(timeout=6).text(consulta, region=region or "mx-es", max_results=maximo, backend=backend):
                salida.append({"titulo": x.get("title", ""), "url": x.get("href", ""), "fragmento": x.get("body", ""), "motor": f"ddgs-{backend}"})
        except Exception:
            continue
        if salida:
            break
    return salida


def op_buscar(req: dict[str, Any]) -> dict[str, Any]:
    """Búsqueda en motores reales: Brave en Chromium + ddgs (Bing/Yahoo con huella de navegador), en paralelo."""
    q = str(req.get("consulta") or "").strip()
    if not q:
        raise ValueError("Falta 'consulta'.")
    maximo = int(req.get("maximo", 12))
    fut_b = asyncio.run_coroutine_threadsafe(_serp_brave(q), _loop)
    fut_d = _POOL_AUX.submit(_serp_ddgs, q, str(req.get("region") or "mx-es"), maximo)
    resultados: list[dict[str, str]] = []
    avisos: dict[str, str] = {}
    try:
        brave, aviso = fut_b.result(timeout=14)
        resultados += brave
        if aviso:
            avisos["brave"] = aviso
    except Exception as exc:
        avisos["brave"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    try:
        resultados += fut_d.result(timeout=10)
    except Exception as exc:
        avisos["ddgs"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    return {"ok": bool(resultados), "resultados": resultados, "avisos": avisos}


def op_web(req: dict[str, Any]) -> dict[str, Any]:
    urls = [str(u) for u in (req.get("urls") or ([req["url"]] if req.get("url") else []))][:12]
    if not urls:
        raise ValueError("Falta 'urls'.")
    fut = asyncio.run_coroutine_threadsafe(_crawl(urls, str(req.get("consulta") or ""), int(req.get("max_caracteres", 12000))), _loop)
    return {"ok": True, "paginas": fut.result(timeout=float(req.get("timeout", 40)))}


def op_transcribir_audio(req: dict[str, Any]) -> dict[str, Any]:
    """Transcribe un archivo de audio local reutilizando faster-whisper large-v3-turbo caliente en memoria."""
    ruta = str(req.get("ruta") or "").strip()
    if not ruta:
        raise ValueError("Falta 'ruta'.")
    p = Path(ruta)
    if not p.is_file():
        raise FileNotFoundError(f"No existe el archivo de audio: {ruta}")
    idioma = str(req.get("idioma") or "es").strip() or None
    con_marcas = bool(req.get("con_marcas", False))
    res = _transcribir(p, idioma, prompt=str(req.get("prompt") or "") or None, beam=int(req.get("beam") or 1))
    texto_bruto = str(res.get("texto") or "").strip()
    if con_marcas:
        texto = texto_bruto
    else:
        limpias = [re.sub(r"^\[\d+:\d{2}\]\s*", "", ln.strip()).strip() for ln in texto_bruto.splitlines() if ln.strip()]
        texto = re.sub(r"\s+", " ", " ".join(limpias)).strip()
    return {
        "ok": True,
        "texto": texto,
        "texto_con_marcas": texto_bruto,
        "idioma": res.get("idioma") or idioma or "es",
        "motor": res.get("motor") or "faster-whisper large-v3-turbo",
    }


# ------------------------------------------------------------------ bucle principal
OPS = {
    "video": op_video,
    "foto": op_foto,
    "web": op_web,
    "buscar": op_buscar,
    "transcribir_audio": op_transcribir_audio,
    "ping": lambda r: {"ok": True, "pong": True},
}


_ultimo_uso = time.time()


def _procesar(req: dict[str, Any]) -> dict[str, Any]:
    global _ultimo_uso
    _ultimo_uso = time.time()
    t0 = time.perf_counter()
    try:
        fn = OPS.get(str(req.get("op")))
        if fn is None:
            raise ValueError(f"op desconocida: {req.get('op')}")
        res = fn(req)
    except Exception as exc:
        _log(traceback.format_exc(limit=3))
        res = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:400]}"}
    res["id"] = req.get("id")
    res["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    _ultimo_uso = time.time()
    return res


def _atender(req: dict[str, Any]) -> None:
    _emitir(_procesar(req))


def _motores() -> dict[str, bool]:
    return {
        "yt_dlp": bool(__import__("importlib.util").util.find_spec("yt_dlp")),
        "faster_whisper": WHISPER_DIR.is_dir(),
        "crawl4ai": (RT / "navegadores").is_dir(),
        "exiftool": EXIFTOOL.is_file(),
        "ffmpeg": FFMPEG.is_file(),
    }


def _precargar() -> None:
    if os.environ.get("MATICK_WEB_PRECARGAR", "1") == "1":
        threading.Thread(target=lambda: _safe(_cargar_whisper), daemon=True).start()
        threading.Thread(target=lambda: _safe(lambda: asyncio.run_coroutine_threadsafe(_get_crawler(), _loop).result(60)), daemon=True).start()
        threading.Thread(target=lambda: _safe(lambda: asyncio.run_coroutine_threadsafe(_get_crawler_serp(), _loop).result(60)), daemon=True).start()


def main_tcp(puerto: int) -> None:
    """Modo compartido: un solo worker (una sola copia de Whisper en VRAM) para el servidor y los MCP.

    Escucha solo en 127.0.0.1. Cada conexión envía una línea JSON y recibe una línea JSON.
    Se apaga solo tras MATICK_WEB_IDLE_MIN minutos sin uso (30 por defecto) para liberar la GPU.
    """
    import socketserver

    class _H(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            linea = self.rfile.readline(2_000_000).decode("utf-8", "replace").strip()
            if not linea:
                return
            try:
                req = json.loads(linea)
            except ValueError:
                return
            if req.get("op") == "salir":
                threading.Thread(target=srv.shutdown, daemon=True).start()
                res = {"ok": True, "adios": True}
            elif req.get("op") == "estado":
                res = {"ok": True, "motores": _motores(), "pid": os.getpid(), "whisper": _whisper_info or "sin cargar"}
            else:
                res = _procesar(req)
            self.wfile.write((json.dumps(res, ensure_ascii=False) + "\n").encode("utf-8"))

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = False
        daemon_threads = True

    srv = _Srv(("127.0.0.1", puerto), _H)
    _log(f"escuchando en 127.0.0.1:{puerto} (pid {os.getpid()})")
    _precargar()
    idle = float(os.environ.get("MATICK_WEB_IDLE_MIN", "30")) * 60

    def _vigilar() -> None:
        while True:
            time.sleep(30)
            if time.time() - _ultimo_uso > idle:
                _log("inactivo: me apago para liberar memoria")
                srv.shutdown()
                return

    threading.Thread(target=_vigilar, daemon=True).start()
    srv.serve_forever(poll_interval=0.5)
    srv.server_close()


def main() -> None:
    if "--tcp" in sys.argv:
        main_tcp(int(sys.argv[sys.argv.index("--tcp") + 1]))
        return
    motores = {
        "yt_dlp": bool(__import__("importlib.util").util.find_spec("yt_dlp")),
        "faster_whisper": WHISPER_DIR.is_dir(),
        "crawl4ai": (RT / "navegadores").is_dir(),
        "exiftool": EXIFTOOL.is_file(),
        "ffmpeg": FFMPEG.is_file(),
    }
    _emitir({"listo": True, "motores": motores, "pid": os.getpid()})
    if os.environ.get("MATICK_WEB_PRECARGAR", "1") == "1":
        threading.Thread(target=lambda: _safe(_cargar_whisper), daemon=True).start()
        threading.Thread(target=lambda: _safe(lambda: asyncio.run_coroutine_threadsafe(_get_crawler(), _loop).result(60)), daemon=True).start()
        threading.Thread(target=lambda: _safe(lambda: asyncio.run_coroutine_threadsafe(_get_crawler_serp(), _loop).result(60)), daemon=True).start()
    pool = ThreadPoolExecutor(max_workers=6)
    for linea in sys.stdin:
        linea = linea.strip()
        if not linea:
            continue
        try:
            req = json.loads(linea)
        except ValueError:
            continue
        if req.get("op") == "salir":
            break
        pool.submit(_atender, req)
    pool.shutdown(wait=False, cancel_futures=True)


def _safe(fn) -> None:
    try:
        fn()
    except Exception as exc:
        _log(f"precarga falló: {exc}")


if __name__ == "__main__":
    main()
