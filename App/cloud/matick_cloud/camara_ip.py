"""Cámara de seguridad Wi-Fi (Steren CCTV-213, ONVIF/RTSP) para que Mini Clare vea lo que graba.

- Configuración en datos\\configuracion\\camara-steren.json. La contraseña la escribe Morlet ahí a mano
  (campo "contrasena"); Matick nunca la registra, ni la manda al chat, ni sale de esta PC.
- Toma UN cuadro del video con tools\\ffmpeg\\bin\\ffmpeg.exe (RTSP por TCP) y lo regresa como JPEG.
- Solo direcciones de la red local: nunca se conecta a internet.
"""
from __future__ import annotations

import ipaddress
import json
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import quote

RAIZ = Path(__file__).resolve().parents[3]
FFMPEG = RAIZ / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"

PREDETERMINADA: dict[str, Any] = {
    "_nota": "Escribe la contraseña de la cámara SOLO en la línea de abajo que dice contrasena, entre las dos comillas vacías.",
    "contrasena": "",
    "usuario": "admin",
    "nombre": "Cámara de vigilancia (Steren)",
    "ip": "192.168.76.172",
    "puerto_rtsp": 554,
    "ruta_principal": "/V_ENC_000",
    "ruta_ligera": "/V_ENC_001",
}

# Pedidos explícitos para la Cámara de vigilancia (Steren / cuarto / seguridad / PTZ).
PIDE_EXPLICITA = re.compile(
    r"\b(?:camara\s+de\s+(?:seguridad|vigilancia)|(?:la\s+)?camara\s+steren|camara\s+ip"
    r"|camara\s+(?:del|de\s+mi|de\s+la)\s+(?:cuarto|recamara|casa|sala|puerta|entrada)"
    r"|(?:chequeo|revision|ronda|vigilancia)\s+nocturn[oa]|vigil[ae]\s+mientras\s+duermo"
    r"|punto\s+ciego(?:\s+de\s+la\s+camara)?|barrido\s*360|mapa\s*(?:3d|360))\b"
)

# Pedidos en el chat que quieren ver la cámara (de vigilancia o general si no hay webcam).
PIDE = re.compile(
    r"\b(?:camara de seguridad|camara de vigilancia|camara steren|camara ip|camara (?:del|de mi|de la) (?:cuarto|recamara|casa)"
    r"|(?:chequeo|revision|ronda|vigilancia) nocturn[oa]|vigil[ae] mientras duermo|punto ciego de la camara"
    # «qué ves/vez/hay/pasa … en la cámara» (con faltas comunes: vez, bes)
    r"|(?:ves|vez|bes|ve|veo|se ve|hay|sale|muestra|pasa|aparece|graba|esta grabando)\b[^.?!]{0,25}?\b(?:la|mi|tu|esa|en) camara"
    # «mira / checa / abre / usa la cámara»
    r"|(?:mira|mirar|revisa|revisar|checa|checar|chequea|ver|abre|abrir|muestra|muestrame|ensename|usa|usar|accede)\b"
    r"[^.?!]{0,20}?\b(?:la|mi|tu|esa) camara)\b"
    r"(?! (?:del?|de mi) (?:celular|cel|telefono|movil|pc|compu|laptop))")


# «muéstrame la cámara en vivo», «abre la transmisión de la cámara», «pon la cámara en vivo»
VER_VIVO = re.compile(r"\bcamara\b[^.?!]{0,40}?\b(?:en vivo|en directo|en tiempo real|transmision|stream)\b|"
                      r"\b(?:en vivo|transmision|video en vivo)\b[^.?!]{0,30}?\bcamara\b")


def archivo(datos: Path) -> Path:
    return Path(datos) / "configuracion" / "camara-steren.json"


def leer(datos: Path) -> dict[str, Any]:
    """Lee la configuración; si no existe, la crea con la contraseña vacía para que Morlet la llene."""
    ruta = archivo(datos)
    if not ruta.exists():
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps(PREDETERMINADA, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        conf = json.loads(ruta.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise OSError("El archivo camara-steren.json quedó mal escrito (revisa comillas y comas).") from exc
    return {**PREDETERMINADA, **(conf if isinstance(conf, dict) else {})}


def _url(conf: dict[str, Any], ligera: bool) -> str:
    ip = str(conf.get("ip", "")).strip()
    if not ipaddress.ip_address(ip).is_private:  # nunca a internet
        raise ValueError("La IP de la cámara no es de la red local")
    ruta = str(conf.get("ruta_ligera" if ligera else "ruta_principal") or "/")
    cred = "%s:%s@" % (quote(str(conf.get("usuario", "")), safe=""), quote(str(conf.get("contrasena", "")), safe=""))
    return "rtsp://%s%s:%d%s" % (cred, ip, int(conf.get("puerto_rtsp") or 554), ruta)


# ── Interruptor general (botón «Cámara de vigilancia» de la barra lateral) ──
# Apagada: Matick NO puede ver, mover, seguir, mapear ni escuchar la cámara de vigilancia, por ningún camino.
DESACTIVADA = ("La Cámara de vigilancia (Steren) está DESACTIVADA en Matick (botón «Cámara de vigilancia» de la barra lateral): "
               "no puedo verla, moverla, seguir, mapear ni escuchar por ella hasta que Morlet la active.")


def _archivo_permiso(datos: Path) -> Path:
    return Path(datos) / "configuracion" / "camara-permiso.json"


def activa(datos: Path) -> bool:
    try:
        return bool(json.loads(_archivo_permiso(datos).read_text(encoding="utf-8")).get("activa", True))
    except (OSError, ValueError, AttributeError):
        return True   # sin archivo: como estaba antes de existir el botón


def poner_activa(datos: Path, valor: bool) -> None:
    ruta = _archivo_permiso(datos)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps({"activa": bool(valor)}), encoding="utf-8")
    tmp.replace(ruta)
    if not valor:
        VIVO.detener()


# ── Configuración → Cámara ──
OPCIONES = {"microfono_live": True, "minutos_seguimiento": 15, "filas_mapa": 3, "invertir_horizontal": False,
            "invertir_vertical": False, "puerto_onvif": 10000, "prediccion_movimiento": True,
            "priorizar_rostros": True, "altura_camara_m": 1.8}


def ajustes_publicos(datos: Path) -> dict[str, Any]:
    """Todo lo que la página de ajustes necesita, SIN la contraseña."""
    from . import camara_espacio
    try:
        conf = {**OPCIONES, **leer(datos)}
        error = ""
    except OSError as exc:
        conf, error = {**PREDETERMINADA, **OPCIONES}, str(exc)
    mem = Path(datos) / "camara" / "memoria-camara.json"
    try:
        recuerdos = len(json.loads(mem.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        recuerdos = 0
    mapas = len(list((Path(datos) / "camara" / "mapas").glob("*/resumen.json")))
    esp = camara_espacio.espacio(datos, altura_camara_m=float(conf.get("altura_camara_m") or 1.8))
    publico = {k: v for k, v in conf.items() if k not in ("contrasena", "_nota")}
    publico.update({"activa": activa(datos), "tiene_contrasena": bool(str(conf.get("contrasena", "")).strip()),
                    "ffmpeg": FFMPEG.exists(), "recuerdos": recuerdos, "mapas": mapas,
                    "espacio": esp.snapshot(), "error": error})
    return publico


def guardar_ajustes(datos: Path, nuevos: dict[str, Any]) -> None:
    """Guarda solo los campos conocidos y validados. La contraseña solo cambia si se escribe una nueva."""
    try:
        conf = leer(datos)
    except OSError:
        conf = dict(PREDETERMINADA)
    if "activa" in nuevos:
        poner_activa(datos, nuevos.get("activa") is True)
    if "ip" in nuevos:
        ip = str(nuevos["ip"]).strip()
        if not ipaddress.ip_address(ip).is_private:
            raise ValueError("La IP debe ser de tu red local (por ejemplo 192.168.x.x).")
        conf["ip"] = ip
    for campo in ("usuario", "ruta_principal", "ruta_ligera", "nombre"):
        if campo in nuevos:
            valor = str(nuevos[campo]).strip()[:120]
            if campo.startswith("ruta") and not valor.startswith("/"):
                valor = "/" + valor
            conf[campo] = valor
    if str(nuevos.get("contrasena", "")).strip():
        conf["contrasena"] = str(nuevos["contrasena"])[:120]
    for campo, (minimo, maximo) in {"puerto_rtsp": (1, 65535), "puerto_onvif": (1, 65535),
                                    "minutos_seguimiento": (1, 120), "filas_mapa": (1, 4)}.items():
        if campo in nuevos:
            conf[campo] = max(minimo, min(maximo, int(nuevos[campo])))
    for campo in ("microfono_live", "invertir_horizontal", "invertir_vertical", "prediccion_movimiento", "priorizar_rostros"):
        if campo in nuevos:
            conf[campo] = nuevos[campo] is True
    if "altura_camara_m" in nuevos:
        from . import camara_espacio
        alt = max(0.2, min(10.0, round(float(nuevos["altura_camara_m"]), 2)))
        conf["altura_camara_m"] = alt
        camara_espacio.espacio(datos, altura_camara_m=alt).guardar()
    ruta = archivo(datos)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)


def borrar(datos: Path, que: str) -> str:
    """Borra la memoria visual o los mapas 360° (se mueven a la papelera interna de Matick, no se pierden de golpe)."""
    import shutil
    import time as _t
    base = Path(datos) / "camara"
    papelera = base / "papelera" / _t.strftime("%Y%m%d-%H%M%S")
    objetivo = base / ("memoria-camara.json" if que == "memoria" else "mapas")
    if not objetivo.exists():
        return "No había nada que borrar."
    papelera.mkdir(parents=True, exist_ok=True)
    shutil.move(str(objetivo), str(papelera / objetivo.name))
    return ("Borré la memoria visual de la cámara." if que == "memoria" else "Borré los mapas 360°.") + \
        " (Quedó una copia en datos\\camara\\papelera por si la necesitas.)"


def estado(datos: Path) -> str:
    """Por qué no se puede ver (texto para Mini Clare) o "" si todo está listo."""
    if not activa(datos):
        return DESACTIVADA
    conf = leer(datos)
    if not FFMPEG.exists():
        return "Falta ffmpeg en tools\\ffmpeg\\bin\\ffmpeg.exe (se necesita para leer el video de la cámara de vigilancia)."
    if not str(conf.get("contrasena", "")).strip():
        return ("Falta la contraseña de la Cámara de vigilancia (Steren): Morlet debe escribirla en "
                "datos\\configuracion\\camara-steren.json (campo \"contrasena\").")
    return ""


def cuadro_jpeg(datos: Path, ligera: bool = False, ancho: int = 1280, espera: float = 15.0) -> bytes:
    """Un cuadro actual de la cámara en JPEG. Reutiliza el cuadro vivo RTSP si está activo y es ligero."""
    falta = estado(datos)
    if falta:
        raise OSError(falta)
    if ligera:
        vivo = VIVO.ultimo_cuadro(max_edad=1.2)
        if vivo:
            return vivo
    conf = leer(datos)
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-timeout", "8000000",
           "-i", _url(conf, ligera), "-frames:v", "1", "-vf", "scale='min(%d,iw)':-2" % ancho,
           "-q:v", "4", "-f", "image2", "-c:v", "mjpeg", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=espera, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise OSError("La cámara no mandó video a tiempo (¿apagada o sin Wi-Fi?).") from None  # sin la URL con contraseña
    if r.returncode != 0 or not r.stdout.startswith(b"\xff\xd8"):
        error = r.stderr.decode("utf-8", "replace")
        error = error.replace(str(conf.get("contrasena", "")), "***") if conf.get("contrasena") else error
        if "401" in error or "Unauthorized" in error:
            raise OSError("La cámara rechazó el usuario o la contraseña de camara-steren.json.")
        raise OSError("No pude leer el video de la cámara: " + (error.strip().splitlines() or ["sin detalle"])[-1][:200])
    return r.stdout


# ───────────────────────── Video en vivo (poco retraso) ─────────────────────────
import threading as _threading
import time as _time


class VideoEnVivo:
    """Un solo ffmpeg para todos los que miran: RTSP local → JPEG (MJPEG) con banderas de bajo retraso.

    Se apaga solo cuando nadie lo mira por 10 s. Solo se sirve en 127.0.0.1 (ventana de Matick)."""

    def __init__(self) -> None:
        self._lock = _threading.Lock()
        self._nuevo = _threading.Condition(self._lock)
        self._cuadro = b""
        self._cuadro_ts = 0.0
        self._num = 0
        self._visto = 0.0
        self._hilo: _threading.Thread | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self.error = ""

    def ultimo_cuadro(self, max_edad: float = 1.2) -> bytes | None:
        with self._lock:
            if self._cuadro and (_time.time() - self._cuadro_ts) <= max_edad:
                return self._cuadro
        return None

    def detener(self) -> None:
        self._visto = 0.0
        with self._nuevo:
            proc = self._proc
            self._proc = None
            self._cuadro = b""
            self._cuadro_ts = 0.0
            self._nuevo.notify_all()
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _bucle(self, datos: Path) -> None:
        conf = leer(datos)
        cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-fflags", "nobuffer",
               "-flags", "low_delay", "-timeout", "8000000",  # (probesize/analyzeduration bajos rompen el H.265 de esta cámara)
               "-i", _url(conf, False), "-an", "-vf", "scale='min(1280,iw)':-2", "-q:v", "5", "-f", "mjpeg", "pipe:1"]
        while _time.time() - self._visto < 10 and activa(datos):
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            with self._lock:
                self._proc = proc
            buf = b""
            try:
                while _time.time() - self._visto < 10 and activa(datos):
                    trozo = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(65536)
                    if not trozo:
                        break
                    buf += trozo
                    while True:
                        ini = buf.find(b"\xff\xd8")
                        fin = buf.find(b"\xff\xd9", ini + 2) if ini >= 0 else -1
                        if ini < 0 or fin < 0:
                            break
                        with self._nuevo:
                            self._cuadro = buf[ini:fin + 2]
                            self._cuadro_ts = _time.time()
                            self._num += 1
                            self.error = ""
                            self._nuevo.notify_all()
                        buf = buf[fin + 2:]
                    if len(buf) > 4_000_000:
                        buf = b""
            finally:
                with self._lock:
                    if self._proc is proc:
                        self._proc = None
                if proc.poll() is None:
                    proc.kill()
                err = (proc.stderr.read() or b"").decode("utf-8", "replace") if proc.stderr else ""
                clave = str(conf.get("contrasena", ""))
                self.error = (err.replace(clave, "***") if clave else err).strip()[-200:]
            if _time.time() - self._visto < 10 and activa(datos):
                _time.sleep(1)

    def cuadros(self, datos: Path):
        """Generador de JPEG nuevos para un cliente (se corta si la cámara no manda nada en 15 s)."""
        falta = estado(datos)
        if falta:
            raise OSError(falta)
        self._visto = _time.time()
        with self._lock:
            if not (self._hilo and self._hilo.is_alive()):
                self._hilo = _threading.Thread(target=self._bucle, args=(Path(datos),), name="camara-vivo", daemon=True)
                self._hilo.start()
            visto = self._num - 1 if self._cuadro else self._num  # con cuadro: lo manda ya; sin cuadro: espera el primero
        while True:
            if not activa(datos):
                return   # la apagaron con el botón: se corta el video
            with self._nuevo:
                if not self._nuevo.wait_for(lambda: self._num != visto, timeout=15):
                    return
                visto, cuadro = self._num, self._cuadro
            self._visto = _time.time()
            yield cuadro


VIVO = VideoEnVivo()
