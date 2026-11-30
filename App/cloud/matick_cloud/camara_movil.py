"""Cámara Steren en Morlet Reloj: video en vivo, audio para escuchar y aviso de lo que Matick hace con ella.

- Video: UN ffmpeg lee el canal ligero (RTSP) y saca JPEG seguidos; el teléfono pide el más nuevo.
  Se apaga solo si nadie lo pide en 15 s.
- Audio: ffmpeg saca el micrófono de la cámara como MP3 mientras el teléfono escucha.
- Estado: lo último que Matick registró sobre la cámara (buscar, seguir, girar) en los últimos 25 s.
Solo red local; la contraseña sigue solo en datos\\configuracion\\camara-steren.json.
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Iterator

from . import camara_ip, camara_movimiento, camara_inteligente, envivo

_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Vivo:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._cuadro = b""
        self._cuadro_t = 0.0
        self._pedido_t = 0.0
        self._error = ""

    def _arrancar(self, datos: Path) -> None:
        falta = camara_ip.estado(datos)
        if falta:
            raise OSError(falta)
        conf = camara_ip.leer(datos)
        cmd = [str(camara_ip.FFMPEG), "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-timeout", "8000000",
               "-i", camara_ip._url(conf, True), "-an", "-vf", "fps=8,scale='min(960,iw)':-2", "-q:v", "6",
               "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_SIN_VENTANA)
        self._error = ""
        threading.Thread(target=self._leer, args=(self._proc,), daemon=True, name="camara-movil").start()

    def _leer(self, proc: subprocess.Popen) -> None:
        buf = b""
        try:
            while proc.poll() is None:
                trozo = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(65536)
                if not trozo:
                    break
                buf += trozo
                while True:  # un JPEG va de FFD8 a FFD9
                    ini = buf.find(b"\xff\xd8")
                    fin = buf.find(b"\xff\xd9", ini + 2) if ini >= 0 else -1
                    if ini < 0 or fin < 0:
                        buf = buf[ini:] if ini >= 0 else b""
                        break
                    with self._lock:
                        self._cuadro, self._cuadro_t = buf[ini:fin + 2], time.time()
                    buf = buf[fin + 2:]
                if time.time() - self._pedido_t > 15:  # nadie la está viendo
                    break
        finally:
            try:
                proc.kill()
            except OSError:
                pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                    if time.time() - self._cuadro_t > 5:
                        self._error = "La cámara dejó de mandar video (¿apagada o sin Wi-Fi?)."

    def cuadro(self, datos: Path) -> bytes:
        self._pedido_t = time.time()
        with self._lock:
            vivo = self._proc is not None and self._proc.poll() is None
        if not vivo:
            self._arrancar(datos)
        limite = time.time() + 12
        while time.time() < limite:
            with self._lock:
                if self._cuadro and time.time() - self._cuadro_t < 4:
                    return self._cuadro
                if self._proc is None and self._error:
                    raise OSError(self._error)
            time.sleep(0.05)
        raise OSError("La cámara no mandó video a tiempo (¿apagada o sin Wi-Fi?).")


VIVO = Vivo()


def audio(datos: Path) -> Iterator[bytes]:
    """MP3 del micrófono de la cámara mientras alguien escucha. Se corta al cerrar la conexión."""
    falta = camara_ip.estado(datos)
    if falta:
        raise OSError(falta)
    conf = camara_ip.leer(datos)
    cmd = [str(camara_ip.FFMPEG), "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-timeout", "8000000",
           "-i", camara_ip._url(conf, True), "-vn", "-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-b:a", "48k",
           "-f", "mp3", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_SIN_VENTANA)
    try:
        while True:
            trozo = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
            if not trozo:
                return
            yield trozo
    finally:
        try:
            proc.kill()
        except OSError:
            pass


def mover(datos: Path, direccion: str, cantidad: str = "poco") -> str:
    if direccion not in camara_movimiento.DIRECCIONES:
        raise ValueError("Dirección inválida.")
    hecho = camara_movimiento.mover(datos, direccion, cantidad if cantidad in ("poco", "normal", "mucho") else "poco")
    envivo.registrar("herramienta", "Cámara: " + hecho + " (desde Morlet Reloj)")
    return hecho


def cuadro_principal(datos: Path) -> bytes:
    """Cuadro JPEG en vivo de la Cámara Web (Principal) para Morlet Reloj v2.0."""
    from . import camara_webcam
    falta = camara_webcam.estado(datos)
    if falta:
        raise OSError(falta)
    camara_webcam.VIVO.iniciar_fondo(datos)
    limite = time.time() + 6.0
    while time.time() < limite:
        with camara_webcam.VIVO._nuevo:
            if camara_webcam.VIVO._cuadro and time.time() - camara_webcam.VIVO._cuadro_ts < 4.0:
                camara_webcam.VIVO._visto = time.time()
                return camara_webcam.VIVO._cuadro
        time.sleep(0.06)
    return camara_webcam.capturar(datos)


def estado(datos: Path | None = None) -> dict:
    """Estado de cámaras (Principal + Vigilancia Steren) y actividad reciente para Morlet Reloj."""
    ahora = time.time()
    texto = ""
    for e in reversed(envivo.leer(0, 120)["eventos"]):
        if ahora - e.get("t", 0) > 25:
            break
        t = str(e.get("texto") or "")
        if t.startswith("Cámara:") and "(desde Morlet Reloj)" not in t:
            texto = t[len("Cámara:"):].strip()
            break
    siguiendo = camara_movimiento.SEGUIMIENTO.activo or camara_inteligente.SEGUIR_OBJETIVO.activo
    if not texto and siguiendo:
        texto = "Matick está siguiendo el movimiento con la cámara."
    out: dict = {"pensando": texto[:200], "siguiendo": siguiendo}
    if datos is not None:
        try:
            from . import camara_webcam
            err_w = camara_webcam.estado(datos)
            out["principal"] = {
                "disponible": not bool(err_w),
                "activa": camara_webcam.activa(datos),
                "dispositivo": camara_webcam.VIVO.dispositivo_activo or "",
                "detalle": err_w or "Lista",
            }
        except Exception:  # noqa: BLE001
            out["principal"] = {"disponible": False, "activa": False, "dispositivo": "", "detalle": ""}
        try:
            err_ip = camara_ip.estado(datos)
            out["vigilancia"] = {
                "disponible": not bool(err_ip),
                "activa": camara_ip.activa(datos) if hasattr(camara_ip, "activa") else (not bool(err_ip)),
                "detalle": err_ip or "Lista",
            }
        except Exception:  # noqa: BLE001
            out["vigilancia"] = {"disponible": False, "activa": False, "detalle": ""}
    return out
