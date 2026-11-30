"""Audio local real para Matick Studio LM: transcripción local (faster-whisper CUDA/CPU + FFmpeg)
y captura nativa de micrófono en Windows vía WinMM (winmm.dll, sin dependencias externas).

Sirve tanto para:
- Notas de audio grabadas desde la interfaz web (funciona incluso dentro de CefSharp sin popup de permisos).
- Adjuntos de audio (.wav, .mp3, .ogg, .m4a, .webm, .flac, .opus).
- Modo Live manos libres (VAD por energía RMS + silencio automático + transcripción en caliente).
- Notas de voz entrantes desde Morlet Reloj (enlace_movil.py).
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import io
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any

from . import web_investigacion

SAMPLE_RATE = 16000
CHANNELS = 1
BITS_PER_SAMPLE = 16
BLOCK_ALIGN = CHANNELS * (BITS_PER_SAMPLE // 8)
CHUNK_MS = 80
CHUNK_FRAMES = SAMPLE_RATE * CHUNK_MS // 1000
CHUNK_BYTES = CHUNK_FRAMES * BLOCK_ALIGN

_MARCA_TIEMPO = re.compile(r"^\[\d+:\d{2}\]\s*")
_RUIDO_WHISPER = re.compile(
    r"(?i)^(?:\[?(?:blank_audio|silencio|m[úu]sica|aplausos|risas|inaudible)\]?|"
    r"\((?:m[úu]sica|silencio|aplausos|risas|suspiro)\)|"
    r"subt[ií]tulos\s+(?:realizados\s+)?por.*|amara\.org|gracias\s+por\s+ver\.?|suscr[ií]bete\.?)$"
)
_EXT_POR_MIME = {
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
    "video/webm": ".webm",
}
_NO_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _proyecto_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _rutas_motor() -> dict[str, Path]:
    root = _proyecto_root()
    return {
        "root": root,
        "python_whisper": root / "runtime" / "web-investigar" / "python" / "python.exe",
        "worker": Path(__file__).with_name("web_rapido_worker.py"),
        "whisper_dir": root / "modelos" / "whisper" / "faster-whisper-large-v3-turbo",
        "ffmpeg": root / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe",
    }


def limpiar_transcripcion(texto: str) -> str:
    """Quita marcas [0:00] y muletillas de silencio de Whisper para dejar texto natural."""
    lineas: list[str] = []
    for raw in str(texto or "").splitlines():
        t = _MARCA_TIEMPO.sub("", raw.strip()).strip()
        if not t or _RUIDO_WHISPER.match(t):
            continue
        lineas.append(t)
    salida = re.sub(r"\s+", " ", " ".join(lineas)).strip()
    return "" if _RUIDO_WHISPER.match(salida) else salida


def _transcribir_subproceso_directo(ruta: Path, idioma: str | None = "es", timeout: float = 90.0) -> dict[str, Any]:
    """Respaldo directo sin el worker residente: ejecuta faster-whisper en runtime/web-investigar."""
    m = _rutas_motor()
    if not m["python_whisper"].is_file() or not m["worker"].is_file():
        raise RuntimeError("No se encontró el runtime local de Whisper en runtime/web-investigar.")
    codigo = (
        "import json, sys; "
        "sys.path.insert(0, sys.argv[1]); "
        "import web_rapido_worker as w; "
        "r = w._transcribir(sys.argv[2], sys.argv[3] or None); "
        "print(json.dumps(r, ensure_ascii=False))"
    )
    proc = subprocess.run(
        [str(m["python_whisper"]), "-I", "-X", "utf8", "-c", codigo,
         str(m["worker"].parent), str(ruta), str(idioma or "")],
        cwd=str(m["root"]),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        creationflags=_NO_VENTANA,
    )
    out = proc.stdout.decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not out:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError("Whisper local falló: " + (err or out or f"código {proc.returncode}")[:300])
    for linea in reversed(out.splitlines()):
        linea = linea.strip()
        if linea.startswith("{") and linea.endswith("}"):
            data = json.loads(linea)
            if isinstance(data, dict):
                return data
    raise RuntimeError("Respuesta inesperada de Whisper local.")


def transcribir_archivo(
    ruta: Path | str,
    *,
    idioma: str | None = "es",
    con_marcas: bool = False,
    timeout: float = 90.0,
    prompt: str = "",
    beam: int = 1,
) -> dict[str, Any]:
    """Transcribe un archivo de audio local (cualquier formato soportado por FFmpeg) con Whisper local."""
    p = Path(ruta).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Archivo de audio no encontrado: {p}")
    t0 = time.perf_counter()
    res = web_investigacion.llamar_rapido(
        "transcribir_audio",
        timeout=timeout,
        ruta=str(p),
        idioma=idioma or "es",
        con_marcas=bool(con_marcas),
        prompt=prompt or "",
        beam=int(beam or 1),
    )
    if not isinstance(res, dict) or not res.get("ok"):
        raw = _transcribir_subproceso_directo(p, idioma=idioma, timeout=timeout)
        texto_bruto = str(raw.get("texto") or "")
        texto = texto_bruto.strip() if con_marcas else limpiar_transcripcion(texto_bruto)
        return {
            "ok": True,
            "texto": texto,
            "texto_con_marcas": texto_bruto.strip(),
            "idioma": str(raw.get("idioma") or idioma or "es"),
            "motor": str(raw.get("motor") or "faster-whisper large-v3-turbo"),
            "ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    texto_bruto = str(res.get("texto_con_marcas") or res.get("texto") or "")
    texto = texto_bruto.strip() if con_marcas else limpiar_transcripcion(str(res.get("texto") or texto_bruto))
    return {
        "ok": True,
        "texto": texto,
        "texto_con_marcas": texto_bruto.strip(),
        "idioma": str(res.get("idioma") or idioma or "es"),
        "motor": str(res.get("motor") or "faster-whisper large-v3-turbo"),
        "ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def transcribir_bytes(
    datos: bytes,
    *,
    mime: str = "audio/wav",
    nombre: str = "",
    idioma: str | None = "es",
    con_marcas: bool = False,
    timeout: float = 90.0,
    prompt: str = "",
    beam: int = 1,
) -> dict[str, Any]:
    """Guarda temporalmente los bytes de audio, los transcribe localmente y limpia el archivo temporal."""
    if not datos:
        raise ValueError("El audio está vacío.")
    if len(datos) > 25 * 1024 * 1024:
        raise ValueError("El audio supera el límite de 25 MB.")
    mime_limpio = str(mime or "").split(";")[0].strip().lower()
    ext = Path(nombre).suffix.lower() if nombre else ""
    if not ext or len(ext) > 6 or not re.fullmatch(r"\.[a-z0-9]+", ext):
        ext = _EXT_POR_MIME.get(mime_limpio, ".wav")
    tmp_dir = _proyecto_root() / "data" / "estado" / "audio-tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"aud-{uuid.uuid4().hex[:12]}{ext}"
    try:
        tmp_path.write_bytes(datos)
        return transcribir_archivo(tmp_path, idioma=idioma, con_marcas=con_marcas, timeout=timeout,
                                   prompt=prompt, beam=beam)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


# ------------------------------------------------------------------ Captura nativa Windows (WinMM waveIn)
_WINMM_OK = os.name == "nt"
_WAVE_MAPPER = 0xFFFFFFFF
_WAVE_FORMAT_PCM = 1
_WHDR_DONE = 0x00000001


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


class _WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


def _winmm():
    if not _WINMM_OK:
        return None
    dll = ctypes.windll.winmm
    dll.waveInGetNumDevs.restype = wintypes.UINT
    dll.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(_WAVEINCAPSW), wintypes.UINT]
    dll.waveInGetDevCapsW.restype = wintypes.UINT
    dll.waveInOpen.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.UINT,
        ctypes.POINTER(_WAVEFORMATEX),
        ctypes.c_size_t,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    dll.waveInOpen.restype = wintypes.UINT
    dll.waveInPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
    dll.waveInPrepareHeader.restype = wintypes.UINT
    dll.waveInUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
    dll.waveInUnprepareHeader.restype = wintypes.UINT
    dll.waveInAddBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
    dll.waveInAddBuffer.restype = wintypes.UINT
    dll.waveInStart.argtypes = [ctypes.c_void_p]
    dll.waveInStart.restype = wintypes.UINT
    dll.waveInStop.argtypes = [ctypes.c_void_p]
    dll.waveInStop.restype = wintypes.UINT
    dll.waveInReset.argtypes = [ctypes.c_void_p]
    dll.waveInReset.restype = wintypes.UINT
    dll.waveInClose.argtypes = [ctypes.c_void_p]
    dll.waveInClose.restype = wintypes.UINT
    return dll


def listar_microfonos() -> list[dict[str, Any]]:
    """Lista los micrófonos reales detectados por Windows WinMM."""
    dll = _winmm()
    if dll is None:
        return []
    salida: list[dict[str, Any]] = []
    try:
        total = int(dll.waveInGetNumDevs())
    except OSError:
        return []
    for idx in range(total):
        caps = _WAVEINCAPSW()
        if dll.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
            nombre = str(caps.szPname or f"Micrófono {idx}").strip()
            salida.append({"id": idx, "nombre": nombre, "canales": int(caps.wChannels or 1)})
    return salida


def _pcm_a_wav(pcm: bytes, rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _calcular_rms(pcm: bytes) -> float:
    """RMS normalizado (0.0 a 1.0) de muestras PCM 16-bit signed little-endian."""
    n = len(pcm) // 2
    if n <= 0:
        return 0.0
    # Muestreo rápido cada 4 muestras para consumo mínimo de CPU
    step = 8
    acc = 0.0
    count = 0
    for i in range(0, len(pcm) - 1, step):
        val = int.from_bytes(pcm[i:i + 2], "little", signed=True)
        acc += val * val
        count += 1
    if count <= 0:
        return 0.0
    return min(1.0, math.sqrt(acc / count) / 32768.0)


class GestorAudioLocal:
    """Gestiona captura de micrófono Windows para notas de voz y Modo Live manos libres."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._detener = threading.Event()
        self._modo: str = "inactivo"  # inactivo | nota | live
        self._pausado: bool = False
        self._forzar_envio: bool = False
        self._dispositivo: int | None = None
        self._idioma: str = "es"
        self._inicio_ts: float = 0.0
        self._nivel: float = 0.0
        self._pcm_nota = bytearray()
        self._error: str = ""
        # Estado de Modo Live
        self._live_fase: str = "inactivo"  # inactivo | escuchando | hablando | transcribiendo | pausado | error
        self._live_turnos: list[dict[str, Any]] = []
        self._live_seq: int = 0
        self._live_pcm = bytearray()
        self._live_pre: list[bytes] = []
        self._live_voz_activa: bool = False
        self._live_silencio_s: float = 0.0
        self._live_voz_s: float = 0.0
        self._live_ruido_base: float = 0.008
        self._live_transcribiendo: bool = False

    def estado_general(self) -> dict[str, Any]:
        m = _rutas_motor()
        mics = listar_microfonos()
        return {
            "stt_disponible": m["whisper_dir"].is_dir() and m["python_whisper"].is_file() and m["ffmpeg"].is_file(),
            "stt_motor": "faster-whisper-large-v3-turbo",
            "ffmpeg_disponible": m["ffmpeg"].is_file(),
            "captura_windows": bool(_WINMM_OK and len(mics) > 0),
            "microfonos": mics,
            **self.estado_grabacion(),
        }

    def estado_grabacion(self) -> dict[str, Any]:
        with self._lock:
            dur = max(0.0, time.time() - self._inicio_ts) if self._modo != "inactivo" else 0.0
            return {
                "modo": self._modo,
                "grabando": self._modo == "nota",
                "live_activo": self._modo == "live",
                "live_fase": self._live_fase,
                "pausado": self._pausado,
                "dispositivo": self._dispositivo,
                "nivel": round(self._nivel, 4),
                "duracion_s": round(dur, 2),
                "bytes_nota": len(self._pcm_nota),
                "live_seq": self._live_seq,
                "error": self._error,
            }

    def leer_turnos_live(self, desde_seq: int = 0) -> dict[str, Any]:
        with self._lock:
            nuevos = [t for t in self._live_turnos if int(t.get("seq", 0)) > desde_seq]
            return {
                **self._estado_sin_lock(),
                "turnos": nuevos,
            }

    def _estado_sin_lock(self) -> dict[str, Any]:
        dur = max(0.0, time.time() - self._inicio_ts) if self._modo != "inactivo" else 0.0
        return {
            "modo": self._modo,
            "grabando": self._modo == "nota",
            "live_activo": self._modo == "live",
            "live_fase": self._live_fase,
            "pausado": self._pausado,
            "dispositivo": self._dispositivo,
            "nivel": round(self._nivel, 4),
            "duracion_s": round(dur, 2),
            "bytes_nota": len(self._pcm_nota),
            "live_seq": self._live_seq,
            "error": self._error,
        }

    def _parar_hilo(self) -> None:
        self._detener.set()
        h = self._hilo
        if h is not None and h.is_alive() and h is not threading.current_thread():
            h.join(timeout=2.5)
        with self._lock:
            self._hilo = None
            self._modo = "inactivo"
            self._pausado = False
            self._nivel = 0.0
            self._live_fase = "inactivo"

    def iniciar_nota(self, dispositivo: int | None = None, idioma: str = "es") -> dict[str, Any]:
        if not listar_microfonos():
            raise RuntimeError("No se detectó ningún micrófono en Windows.")
        self._parar_hilo()
        with self._lock:
            self._detener.clear()
            self._modo = "nota"
            self._pausado = False
            self._dispositivo = dispositivo
            self._idioma = idioma or "es"
            self._inicio_ts = time.time()
            self._nivel = 0.0
            self._pcm_nota = bytearray()
            self._error = ""
            self._hilo = threading.Thread(target=self._bucle_captura, name="matick-mic-nota", daemon=True)
            self._hilo.start()
            return self._estado_sin_lock()

    def cancelar_nota(self) -> dict[str, Any]:
        self._parar_hilo()
        with self._lock:
            self._pcm_nota = bytearray()
            self._error = ""
            return self._estado_sin_lock()

    def detener_nota(self) -> tuple[bytes, float, str]:
        """Detiene la grabación de nota de voz y devuelve (wav_bytes, duracion_s, idioma)."""
        with self._lock:
            dur = max(0.0, time.time() - self._inicio_ts) if self._modo == "nota" else 0.0
            idioma = self._idioma
        self._parar_hilo()
        with self._lock:
            pcm = bytes(self._pcm_nota)
            self._pcm_nota = bytearray()
        if len(pcm) < SAMPLE_RATE // 5 * 2:
            raise ValueError("La grabación fue demasiado corta. Habla un poco más antes de detener.")
        return _pcm_a_wav(pcm), round(dur, 2), idioma

    def iniciar_live(self, dispositivo: int | None = None, idioma: str = "es") -> dict[str, Any]:
        if not listar_microfonos():
            raise RuntimeError("No se detectó ningún micrófono en Windows.")
        self._parar_hilo()
        with self._lock:
            self._detener.clear()
            self._modo = "live"
            self._pausado = False
            self._forzar_envio = False
            self._dispositivo = dispositivo
            self._idioma = idioma or "es"
            self._inicio_ts = time.time()
            self._nivel = 0.0
            self._error = ""
            self._live_fase = "escuchando"
            self._live_pcm = bytearray()
            self._live_pre = []
            self._live_voz_activa = False
            self._live_silencio_s = 0.0
            self._live_voz_s = 0.0
            self._live_ruido_base = 0.008
            self._live_transcribiendo = False
            self._hilo = threading.Thread(target=self._bucle_captura, name="matick-mic-live", daemon=True)
            self._hilo.start()
            return self._estado_sin_lock()

    def pausar_live(self, pausado: bool) -> dict[str, Any]:
        with self._lock:
            if self._modo == "live":
                self._pausado = bool(pausado)
                if self._pausado:
                    self._live_pcm = bytearray()
                    self._live_pre = []
                    self._live_voz_activa = False
                    self._live_silencio_s = 0.0
                    self._live_voz_s = 0.0
                    if not self._live_transcribiendo:
                        self._live_fase = "pausado"
                else:
                    if not self._live_transcribiendo:
                        self._live_fase = "escuchando"
            return self._estado_sin_lock()

    def enviar_ya_live(self) -> dict[str, Any]:
        with self._lock:
            if self._modo == "live":
                self._forzar_envio = True
            return self._estado_sin_lock()

    def detener_live(self) -> dict[str, Any]:
        self._parar_hilo()
        with self._lock:
            self._live_pcm = bytearray()
            self._live_pre = []
            self._live_voz_activa = False
            self._live_fase = "inactivo"
            return self._estado_sin_lock()

    def _lanzar_transcripcion_live(self, pcm: bytes, idioma: str) -> None:
        def _trabajo() -> None:
            try:
                wav_bytes = _pcm_a_wav(pcm)
                res = transcribir_bytes(wav_bytes, mime="audio/wav", nombre="live-turno.wav", idioma=idioma)
                texto = str(res.get("texto") or "").strip()
                with self._lock:
                    if texto:
                        self._live_seq += 1
                        self._live_turnos.append({
                            "seq": self._live_seq,
                            "texto": texto,
                            "idioma": res.get("idioma", idioma),
                            "motor": res.get("motor", "whisper"),
                            "ms": res.get("ms", 0),
                            "ts": round(time.time(), 3),
                        })
                        if len(self._live_turnos) > 30:
                            self._live_turnos = self._live_turnos[-30:]
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._error = str(exc)[:220]
            finally:
                with self._lock:
                    self._live_transcribiendo = False
                    if self._modo == "live":
                        self._live_fase = "pausado" if self._pausado else "escuchando"

        threading.Thread(target=_trabajo, name="matick-live-stt", daemon=True).start()

    def _bucle_captura(self) -> None:
        dll = _winmm()
        if dll is None:
            with self._lock:
                self._error = "Captura WinMM no disponible en este sistema."
                self._modo = "inactivo"
                self._live_fase = "error"
            return
        fmt = _WAVEFORMATEX(
            wFormatTag=_WAVE_FORMAT_PCM,
            nChannels=CHANNELS,
            nSamplesPerSec=SAMPLE_RATE,
            nAvgBytesPerSec=SAMPLE_RATE * BLOCK_ALIGN,
            nBlockAlign=BLOCK_ALIGN,
            wBitsPerSample=BITS_PER_SAMPLE,
            cbSize=0,
        )
        hwave = ctypes.c_void_p()
        with self._lock:
            dev_id = _WAVE_MAPPER if self._dispositivo is None else int(self._dispositivo)
        err = dll.waveInOpen(ctypes.byref(hwave), dev_id, ctypes.byref(fmt), 0, 0, 0)
        if err != 0 and dev_id != _WAVE_MAPPER:
            err = dll.waveInOpen(ctypes.byref(hwave), _WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
        if err != 0:
            with self._lock:
                self._error = f"No se pudo abrir el micrófono de Windows (WinMM error {err}). Revisa que no esté bloqueado en Privacidad de Windows."
                self._modo = "inactivo"
                self._live_fase = "error"
            return

        num_bufs = 6
        raw_bufs = [ctypes.create_string_buffer(CHUNK_BYTES) for _ in range(num_bufs)]
        hdrs = []
        try:
            for b in raw_bufs:
                h = _WAVEHDR()
                h.lpData = ctypes.addressof(b)
                h.dwBufferLength = CHUNK_BYTES
                if dll.waveInPrepareHeader(hwave, ctypes.byref(h), ctypes.sizeof(h)) == 0:
                    dll.waveInAddBuffer(hwave, ctypes.byref(h), ctypes.sizeof(h))
                    hdrs.append((h, b))
            if dll.waveInStart(hwave) != 0:
                raise RuntimeError("No se pudo iniciar la captura de micrófono.")

            chunk_s = CHUNK_MS / 1000.0
            while not self._detener.is_set():
                recibio = False
                for h, b in hdrs:
                    if not (h.dwFlags & _WHDR_DONE):
                        continue
                    recibio = True
                    nbytes = int(h.dwBytesRecorded)
                    if nbytes > 0:
                        chunk = b.raw[:nbytes]
                        rms = _calcular_rms(chunk)
                        self._procesar_chunk(chunk, rms, chunk_s)
                    h.dwBytesRecorded = 0
                    h.dwFlags &= ~_WHDR_DONE
                    if not self._detener.is_set():
                        dll.waveInAddBuffer(hwave, ctypes.byref(h), ctypes.sizeof(h))
                if not recibio:
                    time.sleep(0.015)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = str(exc)[:240]
                self._live_fase = "error"
        finally:
            try:
                dll.waveInStop(hwave)
            except Exception:
                pass
            try:
                dll.waveInReset(hwave)
            except Exception:
                pass
            for h, _ in hdrs:
                try:
                    dll.waveInUnprepareHeader(hwave, ctypes.byref(h), ctypes.sizeof(h))
                except Exception:
                    pass
            try:
                dll.waveInClose(hwave)
            except Exception:
                pass

    def _procesar_chunk(self, chunk: bytes, rms: float, chunk_s: float) -> None:
        a_transcribir: tuple[bytes, str] | None = None
        with self._lock:
            self._nivel = rms
            if self._modo == "nota":
                # Tope seguro: 5 minutos (9.6 MB PCM)
                if len(self._pcm_nota) < SAMPLE_RATE * 2 * 300:
                    self._pcm_nota.extend(chunk)
                return
            if self._modo != "live":
                return
            if self._pausado or self._live_transcribiendo:
                return

            # Adaptación suave del piso de ruido cuando no hay voz
            if not self._live_voz_activa:
                self._live_ruido_base = self._live_ruido_base * 0.94 + min(rms, 0.05) * 0.06
            umbral = max(0.016, min(0.075, self._live_ruido_base * 2.4 + 0.008))

            self._live_pre.append(chunk)
            if len(self._live_pre) > 5:
                self._live_pre.pop(0)

            es_voz = rms >= umbral
            if es_voz:
                if not self._live_voz_activa:
                    self._live_voz_activa = True
                    self._live_pcm = bytearray()
                    for prev in self._live_pre:
                        self._live_pcm.extend(prev)
                    self._live_silencio_s = 0.0
                    self._live_voz_s = chunk_s
                    self._live_fase = "hablando"
                else:
                    self._live_pcm.extend(chunk)
                    self._live_silencio_s = 0.0
                    self._live_voz_s += chunk_s
            elif self._live_voz_activa:
                self._live_pcm.extend(chunk)
                self._live_silencio_s += chunk_s

            debe_cortar = False
            if self._forzar_envio:
                self._forzar_envio = False
                if len(self._live_pcm) >= SAMPLE_RATE // 4 * 2:
                    debe_cortar = True
            elif self._live_voz_activa:
                if self._live_silencio_s >= 1.05 and self._live_voz_s >= 0.28:
                    debe_cortar = True
                elif len(self._live_pcm) >= SAMPLE_RATE * 2 * 30:  # tope 30 s por turno Live
                    debe_cortar = True

            if debe_cortar:
                pcm = bytes(self._live_pcm)
                self._live_pcm = bytearray()
                self._live_pre = []
                self._live_voz_activa = False
                self._live_silencio_s = 0.0
                self._live_voz_s = 0.0
                self._live_transcribiendo = True
                self._live_fase = "transcribiendo"
                a_transcribir = (pcm, self._idioma)
            elif not self._live_voz_activa:
                self._live_fase = "escuchando"

        if a_transcribir is not None:
            self._lanzar_transcripcion_live(a_transcribir[0], a_transcribir[1])


GESTOR_AUDIO = GestorAudioLocal()


def decodificar_audio_b64(cadena: str) -> tuple[bytes, str]:
    """Acepta base64 puro o data URL (data:audio/webm;base64,...)."""
    texto = str(cadena or "").strip()
    mime = "audio/wav"
    if texto.startswith("data:") and "," in texto:
        cab, texto = texto.split(",", 1)
        m = re.match(r"data:([^;,]+)", cab, re.I)
        if m:
            mime = m.group(1).strip().lower()
    raw = base64.b64decode(texto, validate=False)
    return raw, mime
