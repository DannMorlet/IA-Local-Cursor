"""Mover la cámara Steren (ONVIF PTZ), flujo en tiempo real y seguimiento con predicción de movimiento.

- La cámara gira por la red con ONVIF (servicio ptz_service, puerto 10000). El USB solo le da corriente.
- Usa la misma configuración y contraseña que camara_ip (datos\\configuracion\\camara-steren.json).
- Integra MemoriaEspacial + PredictorMovimiento (camara_espacio.py) para acelerar suavemente cuando un
  objetivo se mueve rápido, seguirlo sin pausas ciegas y recordar sus coordenadas 3D (x, y, z, altitud, latitud).
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import http.client
import ipaddress
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter

from . import camara_espacio as esp_mod
from . import camara_rostros as rostros_mod
from .camara_ip import FFMPEG, RAIZ, _url, estado, leer

DIRECCIONES = {"izquierda": (-1, 0), "derecha": (1, 0), "arriba": (0, 1), "abajo": (0, -1)}

# «mueve / gira / voltea la cámara a la izquierda (un poco | mucho)»
MUEVE = re.compile(
    r"\b(?:mueve|muevela|mover|moverla|gira|girala|girar|voltea|volteala|voltear|apunta|apuntala|apuntar|"
    r"mira|mirar|ve|gire|mueva|voltee|muevete|girate|baja|bajala|bajar|sube|subela|subir)\b[^.?!]{0,35}?"
    r"\b(izquierda|derecha|arriba|abajo|debajo|punto ciego)\b"
)
SEGUIR = re.compile(
    r"\b(?:activa|activar|prende|prender|enciende|encender|pon|poner|usa|usar|inicia|iniciar|empieza)\b[^.?!]{0,30}?"
    r"\b(?:seguimiento|prediccion de movimiento)\b|\b(?:sigue|seguir|sigas|siga|sigan)\b[^.?!]{0,20}?"
    r"\b(?:movimiento|mueva|mueve|persona|gente|rostro|rostros|cara|caras)\b"
)
NO_SEGUIR = re.compile(
    r"\b(?:desactiva|desactivar|apaga|apagar|quita|quitar|para|parar|deten|detener|termina|cancela|ya no)\b"
    r"[^.?!]{0,25}?\b(?:seguimiento|seguir|sigas)\b|\bdeja de seguir\b"
)
RECORDAR_POS = re.compile(
    r"\b(?:recuerda|recordar|guarda|guardar|memoriza|memorizar|marca|marcar|fija|fijar)\b[^.?!]{0,25}?"
    r"\b(?:esta posicion|posicion actual|este punto|este lugar|coordenadas?|origen|frente)\b"
    r"(?:[^.?!]{0,20}?\b(?:como|llamad[oa])\s+(.+))?"
)
IR_POS = re.compile(
    r"\b(?:ve|ir|regresa|regresar|vuelve|volver|apunta|apuntar|mira)\b[^.?!]{0,25}?"
    r"\b(?:ultima posicion|posicion recordada|al origen|al frente|a la posicion|al punto)\b(?:\s+(?:de |del |llamad[oa] )?(.+))?"
)
ESTADO_POS = re.compile(
    r"\b(?:en que|cual es|dime|muestra|ver|consulta)\b[^.?!]{0,25}?\b(?:posicion|coordenadas?|altitud|latitud|acimut)\b"
)

_DATOS_DEFAULT = RAIZ / "datos"
_GIRO = threading.Lock()


def _espacio(datos: Path | None = None, conf: dict[str, Any] | None = None) -> esp_mod.MemoriaEspacial:
    d = _DATOS_DEFAULT if datos is None else Path(datos)
    alt = float(conf["altura_camara_m"]) if (conf and "altura_camara_m" in conf) else None
    return esp_mod.espacio(d, altura_camara_m=alt)


class _ProxyPOS(dict):
    """Mantiene compatibilidad total con `mov.POS['pan']` y `mov.POS['tilt']` sincronizado con MemoriaEspacial."""

    def _m(self) -> esp_mod.MemoriaEspacial:
        return _espacio()

    def __getitem__(self, k: str) -> float:
        m = self._m()
        return m.pan if k == "pan" else (m.tilt if k == "tilt" else 0.0)

    def __setitem__(self, k: str, v: float) -> None:
        m = self._m()
        if k == "pan":
            m.sincronizar_pan_tilt(float(v), m.tilt)
        elif k == "tilt":
            m.sincronizar_pan_tilt(m.pan, float(v))

    def get(self, k: str, default: Any = None) -> Any:
        return self[k] if k in ("pan", "tilt") else default


POS: dict[str, float] = _ProxyPOS({"pan": 0.0, "tilt": 0.0})


def _guardar_pos() -> None:
    _espacio().guardar()


def _onvif_url(conf: dict[str, Any], url: str, cuerpo: str, espera: float = 6.0) -> str:
    from .camara_ip import DESACTIVADA, activa

    if not activa(_DATOS_DEFAULT) and "<Stop " not in cuerpo and "<Unsubscribe" not in cuerpo:
        raise OSError(DESACTIVADA)
    clave = str(conf.get("contrasena", ""))
    if not clave:
        raise OSError("Falta la contraseña en camara-steren.json.")
    nonce = os.urandom(16)
    creado = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(hashlib.sha1(nonce + creado.encode() + clave.encode()).digest()).decode()
    sobre = (
        '<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Header>'
        '<Security xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken>'
        '<Username>%s</Username><Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">%s</Password>'
        '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">%s</Nonce>'
        '<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">%s</Created>'
        "</UsernameToken></Security></s:Header><s:Body>%s</s:Body></s:Envelope>"
        % (conf.get("usuario", "admin"), digest, base64.b64encode(nonce).decode(), creado, cuerpo)
    )
    req = urllib.request.Request(url, sobre.encode(), {"Content-Type": "application/soap+xml; charset=utf-8"})
    ultimo_exc: Exception | None = None
    for intento in range(2):
        t0 = time.monotonic()
        try:
            espera_int = espera if intento == 0 else min(espera, 2.5)
            return urllib.request.urlopen(req, timeout=espera_int).read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 401):
                raise OSError("La cámara rechazó el usuario o la contraseña.") from exc
            raise OSError("La cámara respondió error %d al moverla." % exc.code) from exc
        except (OSError, http.client.HTTPException) as exc:
            ultimo_exc = exc
            # Solo reintenta si fue micro-corte/rechazo rápido (no si agotó todo el timeout)
            if intento == 0 and (time.monotonic() - t0) < 1.5:
                time.sleep(0.18)
                continue
            break
    raise OSError("No pude hablar con la cámara (¿apagada o sin Wi-Fi?).") from ultimo_exc


def _onvif(conf: dict[str, Any], servicio: str, cuerpo: str, espera: float = 6.0) -> str:
    ip = str(conf.get("ip", "")).strip()
    if not ipaddress.ip_address(ip).is_private:
        raise ValueError("La IP de la cámara no es de la red local")
    url = "http://%s:%d/onvif/%s" % (ip, int(conf.get("puerto_onvif") or 10000), servicio)
    return _onvif_url(conf, url, cuerpo, espera=espera)


def _enviar_continuous(conf: dict[str, Any], vx_onvif: float, vy_onvif: float, timeout_s: int = 3) -> None:
    perfil = str(conf.get("perfil_ptz") or "PROFILE_000")
    _onvif(
        conf,
        "ptz_service",
        '<ContinuousMove xmlns="http://www.onvif.org/ver20/ptz/wsdl"><ProfileToken>%s</ProfileToken>'
        '<Velocity><PanTilt xmlns="http://www.onvif.org/ver10/schema" x="%.2f" y="%.2f"/></Velocity>'
        "<Timeout>PT%dS</Timeout></ContinuousMove>" % (perfil, vx_onvif, vy_onvif, max(1, min(30, timeout_s))),
        espera=3.5,
    )


def _enviar_stop(conf: dict[str, Any]) -> None:
    perfil = str(conf.get("perfil_ptz") or "PROFILE_000")
    _onvif(
        conf,
        "ptz_service",
        '<Stop xmlns="http://www.onvif.org/ver20/ptz/wsdl"><ProfileToken>%s</ProfileToken>'
        "<PanTilt>true</PanTilt><Zoom>true</Zoom></Stop>" % perfil,
        espera=3.5,
    )


def _girar(conf: dict[str, Any], x: float, y: float, segundos: float) -> None:
    segundos = max(0.1, min(segundos, 5.0))
    hx = -1 if conf.get("invertir_horizontal") else 1
    hy = -1 if conf.get("invertir_vertical") else 1
    with _GIRO:
        _enviar_continuous(conf, x, y, timeout_s=max(2, int(segundos) + 2))
        try:
            time.sleep(segundos)
        finally:
            _enviar_stop(conf)
    _espacio(conf=conf).integrar_movimiento(x * hx, y * hy, segundos, guardar_disco=True)


def ir_a_angulos(datos: Path, conf: dict[str, Any], acimut_meta: float, latitud_meta: float) -> dict[str, Any]:
    """Gira la cámara con velocidades calibradas hasta aproximarse a `(acimut_meta, latitud_meta)` en grados."""
    m = _espacio(datos, conf)
    cal = m.cal
    hx = -1 if conf.get("invertir_horizontal") else 1
    hy = -1 if conf.get("invertir_vertical") else 1
    dp = acimut_meta - m.acimut
    dt = latitud_meta - m.latitud
    if abs(dp) > 3.0:
        spd_p = 0.75 if abs(dp) > 35.0 else 0.48
        dur_p = min(4.5, abs(dp) / max(15.0, float(cal["vel_pan_deg_s"]) * spd_p))
        _girar(conf, (spd_p if dp > 0 else -spd_p) * hx, 0.0, dur_p)
    if abs(dt) > 2.5:
        spd_t = 0.65 if abs(dt) > 20.0 else 0.45
        dur_t = min(3.5, abs(dt) / max(12.0, float(cal["vel_tilt_deg_s"]) * spd_t))
        _girar(conf, 0.0, (spd_t if dt > 0 else -spd_t) * hy, dur_t)
    return m.snapshot()


def mover(datos: Path, direccion: str, cantidad: str = "normal") -> str:
    """Gira la cámara. cantidad: poco | normal | mucho. Regresa una frase de lo que hizo."""
    dx, dy = DIRECCIONES[direccion]
    conf = leer(datos)
    seg = {"poco": 0.35, "normal": 0.8, "mucho": 2.0}.get(cantidad, 0.8)
    x = 0.6 * dx * (-1 if conf.get("invertir_horizontal") else 1)
    y = 0.6 * dy * (-1 if conf.get("invertir_vertical") else 1)
    _girar(conf, x, y, seg)
    return "Giré la cámara hacia %s (%s)." % (
        direccion, {"poco": "un poco", "mucho": "bastante"}.get(cantidad, "un tramo")
    )


def recordar_posicion_actual(datos: Path, nombre: str = "") -> str:
    conf = leer(datos)
    m = _espacio(datos, conf)
    if nombre.strip().lower() in ("origen", "frente", "cero", "0"):
        snap = m.fijar_origen(float(conf.get("altura_camara_m") or 1.8))
        return "Fijé la orientación actual como el frente (0°, 0°): x=%.2f m, y=%.2f m, z=%.2f m (altitud %.2f m, latitud %.1f°)." % (
            snap["x"], snap["y"], snap["z"], snap["altitud"], snap["latitud"]
        )
    p = m.recordar_punto(
        m.acimut, m.latitud, m.distancia_m,
        etiqueta=nombre or "ancla", nombre_ancla=nombre or "ultima_guardada",
    )
    m.guardar()
    etq = f" como «{nombre}»" if nombre else ""
    return "Guardé esta posición%s: x=%.2f m, y=%.2f m, z=%.2f m, altitud %.2f m, latitud %.1f°, acimut %.1f°." % (
        etq, p["x"], p["y"], p["z"], p["altitud"], p["latitud"], p["acimut"]
    )


def ir_a_posicion_recordada(datos: Path, nombre: str = "") -> str:
    conf = leer(datos)
    m = _espacio(datos, conf)
    cl = nombre.strip().lower()
    if cl in ("origen", "frente", "centro", "cero", "0"):
        snap = ir_a_angulos(datos, conf, 0.0, 0.0)
        return "Regresé al frente (0°, 0°): x=%.2f, y=%.2f, z=%.2f m (altitud %.2f m, latitud %.1f°)." % (
            snap["x"], snap["y"], snap["z"], snap["altitud"], snap["latitud"]
        )
    punto = m.obtener_ancla(cl) if cl else None
    if punto is None:
        ult = m.ultima_posicion()
        anc = m.obtener_ancla("ultima_guardada")
        if ult and anc:
            punto = anc if float(anc.get("t", 0)) >= float(ult.get("t", 0)) else ult
        else:
            punto = anc or ult
    if punto is None:
        return "Todavía no tengo una posición recordada con ese nombre."
    snap = ir_a_angulos(datos, conf, float(punto["acimut"]), float(punto["latitud"]))
    return "Apunté a la posición recordada (x=%.2f, y=%.2f, z=%.2f m · altitud %.2f m · latitud %.1f°)." % (
        snap["x"], snap["y"], snap["z"], snap["altitud"], snap["latitud"]
    )


def estado_posicion_texto(datos: Path) -> str:
    conf = leer(datos)
    m = _espacio(datos, conf)
    snap = m.snapshot()
    ult = m.ultima_posicion()
    extra = (
        " Último objetivo recordado: x=%.2f, y=%.2f, z=%.2f m (altitud %.2f m, latitud %.1f°)."
        % (ult["x"], ult["y"], ult["z"], ult["altitud"], ult["latitud"])
        if ult else ""
    )
    return (
        "Posición actual de la cámara: x=%.2f m, y=%.2f m, z=%.2f m · altitud=%.2f m (%.1f°) · "
        "latitud=%.1f° · acimut=%.1f° (%d posiciones recordadas).%s"
        % (
            snap["x"], snap["y"], snap["z"], snap["altitud"], snap["altitud_deg"],
            snap["latitud"], snap["acimut"], snap["posiciones_recordadas"], extra,
        )
    )


def _limpiar_nombre_pos(txt: str) -> str:
    txt = re.sub(r"\b(?:con|de|en|por) (?:la|mi|tu|esa) camara\b", "", txt)
    return re.sub(r"[?¿!¡.,]", "", txt).strip()


def orden(texto_norm: str) -> tuple[str, str, str] | None:
    """Detecta una orden para la cámara en un texto normalizado (sin acentos, minúsculas)."""
    tiene_ref = (
        "camara" in texto_norm
        or "seguimiento" in texto_norm
        or "posicion" in texto_norm
        or "punto ciego" in texto_norm
        or "debajo de la camara" in texto_norm
    )
    if not tiene_ref:
        return None
    if NO_SEGUIR.search(texto_norm):
        return ("no_seguir", "", "")
    if SEGUIR.search(texto_norm):
        return ("seguir", "", "")
    if "camara" in texto_norm or "posicion" in texto_norm:
        mr = RECORDAR_POS.search(texto_norm)
        if mr:
            nom = _limpiar_nombre_pos(mr.group(1) or "")
            return ("recordar_pos", nom, "")
        mi = IR_POS.search(texto_norm)
        if mi:
            nom = _limpiar_nombre_pos(mi.group(1) or "")
            if "origen" in texto_norm or "frente" in texto_norm:
                nom = "origen"
            return ("ir_pos", nom, "")
        if "camara" in texto_norm and ESTADO_POS.search(texto_norm):
            return ("estado_pos", "", "")
    m = MUEVE.search(texto_norm)
    if m:
        dir_raw = m.group(1)
        dir_cam = "abajo" if dir_raw in ("debajo", "punto ciego") else dir_raw
        cantidad = (
            "poco" if re.search(r"\b(poco|poquito|tantito|ligeramente)\b", texto_norm) else
            "mucho" if re.search(r"\b(mucho|bastante|todo|completo|hasta)\b", texto_norm) else "normal"
        )
        return ("mover", dir_cam, cantidad)
    return None


class LectorStream:
    """Lector continuo de RTSP sin cola acumulada (descarta el burst inicial y siempre entrega el último cuadro)."""

    def __init__(self, conf: dict[str, Any], ancho: int = 160, alto: int = 90, color: bool = False) -> None:
        self.conf = conf
        self.ancho = ancho
        self.alto = alto
        self.color = color
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._alto = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._hilo: threading.Thread | None = None
        self._cuadro: bytes = b""
        self._cuadro_t: float = 0.0
        self._seq: int = 0
        self.error = ""

    def iniciar(self) -> None:
        self._alto.clear()
        self._hilo = threading.Thread(target=self._bucle, name="camara-stream-lector", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._alto.set()
        proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        with self._cond:
            self._cond.notify_all()

    def esperar_cuadro(self, seq_previo: int, timeout: float = 1.5) -> tuple[int, Image.Image, float] | None:
        with self._cond:
            ok = self._cond.wait_for(lambda: self._alto.is_set() or self._seq != seq_previo, timeout=timeout)
            if not ok or self._alto.is_set() or not self._cuadro:
                return None
            seq, raw, t_c = self._seq, self._cuadro, self._cuadro_t
        modo = "RGB" if self.color else "L"
        return seq, Image.frombytes(modo, (self.ancho, self.alto), raw), t_c

    def ultimo(self) -> tuple[int, Image.Image, float] | None:
        with self._lock:
            if not self._cuadro:
                return None
            seq, raw, t_c = self._seq, self._cuadro, self._cuadro_t
        modo = "RGB" if self.color else "L"
        return seq, Image.frombytes(modo, (self.ancho, self.alto), raw), t_c

    def _bucle(self) -> None:
        pix = "rgb24" if self.color else "gray"
        bpp = 3 if self.color else 1
        sz = self.ancho * self.alto * bpp
        vf = f"scale={self.ancho}:{self.alto},format={pix}"
        cmd = [
            str(FFMPEG), "-hide_banner", "-loglevel", "error",
            "-rtsp_transport", "tcp", "-fflags", "nobuffer", "-flags", "low_delay",
            "-probesize", "120000", "-analyzeduration", "250000",
            "-timeout", "8000000", "-i", _url(self.conf, True),
            "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", pix, "pipe:1",
        ]
        sin_ventana = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        while not self._alto.is_set():
            proc = None
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=sin_ventana)
                self._proc = proc
                # Drena los cuadros viejos encolados del GOP inicial hasta confirmar ritmo estable en vivo
                t_prev = time.perf_counter()
                drenados = 0
                lento_seguidos = 0
                en_vivo = False
                while not self._alto.is_set():
                    buf = proc.stdout.read(sz)
                    if len(buf) < sz:
                        break
                    t_now = time.perf_counter()
                    if not en_vivo:
                        drenados += 1
                        if (t_now - t_prev) > 0.025:
                            lento_seguidos += 1
                        else:
                            lento_seguidos = 0
                        if (drenados >= 5 and lento_seguidos >= 2) or drenados >= 75:
                            en_vivo = True
                        t_prev = t_now
                        if not en_vivo:
                            continue
                    with self._cond:
                        self._cuadro = buf
                        self._cuadro_t = time.monotonic()
                        self._seq += 1
                        self.error = ""
                        self._cond.notify_all()
            except OSError as exc:
                self.error = str(exc)[:180]
            finally:
                if proc and proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                if self._proc is proc:
                    self._proc = None
            if not self._alto.is_set():
                self._alto.wait(1.0)


class ServoPTZ:
    """Despachador asíncrono de comandos ContinuousMove/Stop para no frenar el bucle de predicción."""

    def __init__(self, conf: dict[str, Any]) -> None:
        self.conf = conf
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._alto = False
        self._meta: tuple[float, float] | None = None
        self._enviado: tuple[float, float] = (0.0, 0.0)
        self._ultimo_envio_t = 0.0
        self.vx_activo = 0.0
        self.vy_activo = 0.0
        self._hx = -1 if conf.get("invertir_horizontal") else 1
        self._hy = -1 if conf.get("invertir_vertical") else 1
        self._hilo = threading.Thread(target=self._bucle, name="camara-servo-ptz", daemon=True)
        self._hilo.start()

    def comandar(self, v_pan: float, v_tilt: float) -> None:
        with self._cond:
            self._meta = (float(v_pan), float(v_tilt))
            self._cond.notify_all()

    def parar(self) -> None:
        with self._cond:
            self._alto = True
            self._meta = (0.0, 0.0)
            self._cond.notify_all()
        self._hilo.join(timeout=2.5)
        self.vx_activo = 0.0
        self.vy_activo = 0.0

    def _bucle(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(
                    lambda: self._alto or self._meta is not None or (
                        (self._enviado[0] != 0.0 or self._enviado[1] != 0.0)
                        and time.monotonic() - self._ultimo_envio_t >= 1.4
                    ),
                    timeout=0.35,
                )
                parar_fin = self._alto
                meta = self._meta
                self._meta = None

            if parar_fin:
                try:
                    with _GIRO:
                        _enviar_stop(self.conf)
                except OSError:
                    pass
                self.vx_activo = 0.0
                self.vy_activo = 0.0
                self._enviado = (0.0, 0.0)
                return

            ahora = time.monotonic()
            if meta is None:
                # Keepalive si sigue moviéndose para que no expire el timeout ONVIF
                if (self._enviado[0] != 0.0 or self._enviado[1] != 0.0) and ahora - self._ultimo_envio_t >= 1.4:
                    meta = self._enviado
                else:
                    continue

            vp, vt = meta
            es_cero = (vp == 0.0 and vt == 0.0)
            estaba_cero = (self._enviado[0] == 0.0 and self._enviado[1] == 0.0)
            invierte = (vp * self._enviado[0] < 0.0) or (vt * self._enviado[1] < 0.0)
            cambio = max(abs(vp - self._enviado[0]), abs(vt - self._enviado[1]))
            renovar = (not es_cero) and (ahora - self._ultimo_envio_t >= 1.35)
            if not (cambio >= 0.04 or invierte or (es_cero and not estaba_cero) or (not es_cero and estaba_cero) or renovar):
                continue

            try:
                with _GIRO:
                    if es_cero:
                        _enviar_stop(self.conf)
                    else:
                        _enviar_continuous(self.conf, vp * self._hx, vt * self._hy, timeout_s=3)
                self._enviado = (vp, vt)
                self.vx_activo, self.vy_activo = vp, vt
                self._ultimo_envio_t = time.monotonic()
            except OSError:
                time.sleep(0.2)


class EscuchaEventosCamera:
    """Escucha eventos hardware ONVIF (CellMotionDetector/IsMotion) en segundo plano para ganar ms."""

    def __init__(self, conf: dict[str, Any], al_detectar) -> None:
        self.conf = conf
        self._cb = al_detectar
        self._alto = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, name="camara-eventos-onvif", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._alto.set()

    def _bucle(self) -> None:
        ip = str(self.conf.get("ip", "")).strip()
        puerto = int(self.conf.get("puerto_onvif") or 10000)
        prefijo = "http://%s:%d/" % (ip, puerto)
        sub_url = ""
        while not self._alto.is_set():
            try:
                if not sub_url:
                    res = _onvif(
                        self.conf,
                        "event_service",
                        '<CreatePullPointSubscription xmlns="http://www.onvif.org/ver10/events/wsdl">'
                        "<InitialTerminationTime>PT30S</InitialTerminationTime></CreatePullPointSubscription>",
                        espera=4.0,
                    )
                    m = re.search(r"<wsa:Address>([^<]+)</wsa:Address>", res)
                    if not m or not m.group(1).startswith(prefijo):
                        self._alto.wait(4.0)
                        continue
                    sub_url = m.group(1)
                pm = _onvif_url(
                    self.conf,
                    sub_url,
                    '<PullMessages xmlns="http://www.onvif.org/ver10/events/wsdl">'
                    "<Timeout>PT1S</Timeout><MessageLimit>10</MessageLimit></PullMessages>",
                    espera=3.0,
                )
                if re.search(r'Name="IsMotion"\s+Value="true"', pm, re.I):
                    self._cb()
            except OSError:
                sub_url = ""
                self._alto.wait(2.5)
        if sub_url:
            try:
                _onvif_url(self.conf, sub_url, '<Unsubscribe xmlns="http://docs.oasis-open.org/wsn/b-2"/>', espera=2.0)
            except OSError:
                pass


class Seguimiento:
    """Seguimiento fluido de movimiento con compensación de giro, predicción Kalman y memoria 3D."""

    def __init__(self) -> None:
        self._hilo: threading.Thread | None = None
        self._alto = threading.Event()
        self._lector: LectorStream | None = None
        self.hasta = 0.0
        self.movimientos = 0
        self.aceleracion = 1.0
        self.vel_objetivo_deg_s = 0.0
        self.objetivo_actual = ""
        self.firmware_activo = False

    @property
    def activo(self) -> bool:
        return bool(self._hilo and self._hilo.is_alive())

    def iniciar(self, datos: Path, minutos: float | None = None) -> str:
        if minutos is None:
            minutos = float(leer(datos).get("minutos_seguimiento") or 15)
        falta = estado(datos)
        if falta:
            raise OSError(falta)
        self.hasta = time.time() + minutos * 60
        if self.activo:
            return "El seguimiento predictivo ya estaba activo; lo extendí a %d minutos desde ahora." % minutos
        if self._hilo:
            self._hilo.join(timeout=4)
        self._alto.clear()
        self.movimientos = 0
        self.aceleracion = 1.0
        self.vel_objetivo_deg_s = 0.0
        self._hilo = threading.Thread(target=self._bucle, args=(Path(datos),), name="camara-seguimiento", daemon=True)
        self._hilo.start()
        return "Activé el seguimiento con predicción de movimiento por %d minutos." % minutos

    def detener(self) -> str:
        estaba = self.activo
        self._alto.set()
        if self._lector:
            self._lector.detener()
        if self._hilo and self._hilo.is_alive() and threading.current_thread() is not self._hilo:
            self._hilo.join(timeout=2.5)
        if not estaba:
            return "El seguimiento de Matick no estaba activo."
        return "Apagué el seguimiento de movimiento (%d ajustes suaves)." % self.movimientos

    def resumen_estado(self) -> dict[str, Any]:
        return {
            "activo": self.activo,
            "movimientos": self.movimientos,
            "aceleracion": round(self.aceleracion, 2),
            "vel_objetivo_deg_s": round(self.vel_objetivo_deg_s, 1),
            "objetivo_actual": self.objetivo_actual if self.activo else "",
            "firmware_activo": self.firmware_activo if self.activo else False,
        }

    def _bucle(self, datos: Path) -> None:
        conf = leer(datos)
        usar_pred = conf.get("prediccion_movimiento", True) is not False
        usar_rostros = conf.get("priorizar_rostros", True) is not False and rostros_mod.disponible()
        m = _espacio(datos, conf)
        predictor = esp_mod.PredictorMovimiento(m)
        lector = LectorStream(conf, ancho=640 if usar_rostros else 224, alto=360 if usar_rostros else 126, color=usar_rostros)
        self._lector = lector
        lector.iniciar()
        servo = ServoPTZ(conf)
        detector_rostros = rostros_mod.DetectorRostros() if usar_rostros else None
        if usar_rostros:
            rostros_mod.precalentar()
        eventos_hw = EscuchaEventosCamera(conf, predictor.registrar_alerta_hw) if usar_pred else None

        seq = 0
        prev_img: Image.Image | None = None
        prev_t = time.monotonic()
        t_ultimo_rostro = 0.0
        t_ultimo_mov = time.monotonic()
        meta_reposo_abajo = True
        pend_det: tuple[float, float, float] | None = None
        cal_guardado = int(m.cal.get("muestras", 0))
        ultimo_disco = time.monotonic()

        try:
            while not self._alto.is_set() and time.time() < self.hasta:
                try:
                    item = lector.esperar_cuadro(seq, timeout=1.5)
                    if item is None:
                        servo.comandar(0.0, 0.0)
                        predictor.paso_sin_deteccion()
                        continue
                    seq, raw_img, t_curr = item
                    curr_gray = (
                        raw_img.convert("L").resize((224, 126), Image.Resampling.BILINEAR)
                        if usar_rostros else raw_img
                    ).filter(ImageFilter.BoxBlur(1))
                    dt = max(0.01, min(0.5, t_curr - prev_t))
                    prev_t = t_curr

                    vx_act, vy_act = servo.vx_activo, servo.vy_activo
                    m.integrar_movimiento(vx_act, vy_act, dt, guardar_disco=False)
                    det, pred_norm, _ = esp_mod.procesar_cuadro_optico(m, predictor, prev_img, curr_gray, vx_act, vy_act, dt)
                    prev_img = curr_gray
                    self.firmware_activo = predictor.firmware_activo

                    umbral_r = 0.44 if abs(vx_act) >= 0.65 else 0.55
                    rostro = detector_rostros.detectar(raw_img, pred_norm=pred_norm, min_score=umbral_r) if detector_rostros else None
                    if rostro is not None:
                        t_ultimo_rostro = t_curr
                        t_ultimo_mov = t_curr
                        pend_det = None
                        self.objetivo_actual = "rostro"
                        predictor.actualizar_deteccion(
                            float(rostro["cx"]), float(rostro["cy"]), t_curr,
                            confianza=1.35 * float(rostro["score"]),
                            distancia_m=float(rostro["dist_m"]),
                            etiqueta="rostro",
                        )
                    elif det is not None:
                        cx, cy, conf_det, dist_m = det
                        # Si acaba de perder el rostro momentáneamente, sigue el movimiento en la zona del rostro
                        if t_curr - t_ultimo_rostro < 1.8 and pred_norm is not None:
                            if ((cx - pred_norm[0]) ** 2 + (cy - pred_norm[1]) ** 2) ** 0.5 < 0.36:
                                t_ultimo_mov = t_curr
                                pend_det = None
                                self.objetivo_actual = "rostro"
                                predictor.actualizar_deteccion(cx, cy, t_curr, confianza=conf_det, distancia_m=dist_m, etiqueta="rostro")
                            else:
                                predictor.paso_sin_deteccion(t_curr)
                        elif predictor.activo or ((t_curr <= predictor.alerta_hw_hasta) and abs(vy_act) < 0.25):
                            t_ultimo_mov = t_curr
                            pend_det = None
                            self.objetivo_actual = "movimiento"
                            predictor.actualizar_deteccion(cx, cy, t_curr, confianza=conf_det, distancia_m=dist_m, etiqueta="movimiento")
                        else:
                            # Confirmación coherente de 2 cuadros para evitar falsos giros por ruido nocturno o patrulla pasiva
                            min_c = 0.72 if abs(vy_act) >= 0.30 else 0.40
                            if (
                                conf_det >= min_c
                                and pend_det is not None
                                and (t_curr - pend_det[2]) <= 0.35
                                and ((cx - pend_det[0]) ** 2 + (cy - pend_det[1]) ** 2) ** 0.5 < 0.26
                            ):
                                t_ultimo_mov = t_curr
                                pend_det = None
                                self.objetivo_actual = "movimiento"
                                predictor.actualizar_deteccion(cx, cy, t_curr, confianza=conf_det, distancia_m=dist_m, etiqueta="movimiento")
                            else:
                                pend_det = (cx, cy, t_curr)
                                predictor.paso_sin_deteccion(t_curr)
                    else:
                        pend_det = None
                        predictor.paso_sin_deteccion(t_curr)
                        if not predictor.activo:
                            self.objetivo_actual = ""

                    vx_cmd, vy_cmd = predictor.calcular_comando(
                        t_curr, usar_prediccion=usar_pred, modo_rostro=(self.objetivo_actual == "rostro")
                    )
                    # En reposo sin detecciones, vigila el punto ciego debajo de la cámara (-32° <-> -8°)
                    if not predictor.activo and t_curr - t_ultimo_mov >= 6.0:
                        lat_objetivo = -32.0 if meta_reposo_abajo else -8.0
                        err_lat_rep = lat_objetivo - m.latitud
                        if abs(err_lat_rep) > 5.0:
                            vy_cmd = 0.42 if err_lat_rep > 0 else -0.42
                            vx_cmd = 0.0
                        else:
                            vy_cmd = 0.0
                            if t_curr - t_ultimo_mov >= 22.0:
                                meta_reposo_abajo = not meta_reposo_abajo
                                t_ultimo_mov = t_curr - 5.0
                    servo.comandar(vx_cmd, vy_cmd)
                    self.aceleracion = predictor.aceleracion_factor
                    self.vel_objetivo_deg_s = (
                        (predictor.pan_k.vel ** 2 + predictor.tilt_k.vel ** 2) ** 0.5 if predictor.activo else 0.0
                    )
                    if vx_cmd != 0.0 or vy_cmd != 0.0:
                        self.movimientos += 1

                    if t_curr - ultimo_disco >= 2.5:
                        m.guardar()
                        if int(m.cal.get("muestras", 0)) - cal_guardado >= 25:
                            esp_mod.guardar_calibracion(datos, m.cal)
                            cal_guardado = int(m.cal.get("muestras", 0))
                        ultimo_disco = t_curr
                except Exception:  # noqa: BLE001 - un fallo puntual de cuadro o red no tumba el seguimiento
                    servo.comandar(0.0, 0.0)
                    self._alto.wait(1.0)
        finally:
            if eventos_hw:
                eventos_hw.detener()
            if detector_rostros:
                detector_rostros.cerrar()
            servo.parar()
            lector.detener()
            self._lector = None
            self.aceleracion = 1.0
            self.vel_objetivo_deg_s = 0.0
            self.objetivo_actual = ""
            self.firmware_activo = False
            m.guardar()
            esp_mod.guardar_calibracion(datos, m.cal)


SEGUIMIENTO = Seguimiento()
