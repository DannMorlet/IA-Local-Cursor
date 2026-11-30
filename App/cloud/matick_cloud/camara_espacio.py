"""Memoria espacial 3D (x, y, z, altitud, latitud) y predicción de movimiento para la cámara Steren.

Combina tres piezas ligeras en Python + Pillow (sin numpy requerido):
1. **Espacio 3D y esférico calibrado (`EstadoEspacial`)**: mantiene la orientación angular real
   (`acimut`, `latitud`, `altitud_deg`) y la posición 3D estimada en metros (`x`, `y`, `z`, `altitud`),
   sincronizada con `pan`/`tilt` para compatibilidad con el mapa 360° y la memoria visual.
   Recuerda las últimas posiciones detectadas y anclas con nombre en `datos\\camara\\posicion.json`.
2. **Calibración adaptativa en línea (`CalibracionCamara`)**: aprende las velocidades reales de giro
   (°/s por eje) y la latencia del flujo RTSP a partir del desplazamiento óptico del fondo, y detecta
   topes mecánicos para evitar deriva al llegar al límite.
3. **Predictor de movimiento (`PredictorMovimiento`)**: filtro α-β / Kalman 2D en coordenadas angulares
   del cuarto con historial temporal (compensación de retardo RTSP), estimación de aceleración y
   controlador feedforward + PD suave para acelerar cuando un objetivo se mueve rápido y seguirlo sin saltos.
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

# Parámetros físicos iniciales medidos en la cámara Steren CCTV-213 (se afinan solos en línea).
FOV_H_DEG = 90.0
FOV_V_DEG = 55.0
VEL_PAN_DEFAULT = 72.0    # °/s a velocidad ONVIF 1.0
VEL_TILT_DEFAULT = 45.0   # °/s a velocidad ONVIF 1.0
LATENCIA_DEFAULT = 0.52   # s reales medidos entre comando ONVIF, arranque PTZ y cuadro RTSP

PAN_MIN_DEG, PAN_MAX_DEG = -175.0, 175.0
TILT_MIN_DEG, TILT_MAX_DEG = -65.0, 55.0

MAX_HISTORIAL_POS = 24
MAX_BUFFER_TIEMPO = 48


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _archivo_calibracion(datos: Path) -> Path:
    return Path(datos) / "camara" / "calibracion.json"


def _archivo_posicion(datos: Path) -> Path:
    return Path(datos) / "camara" / "posicion.json"


def cargar_calibracion(datos: Path) -> dict[str, Any]:
    base = {
        "vel_pan_deg_s": VEL_PAN_DEFAULT,
        "vel_tilt_deg_s": VEL_TILT_DEFAULT,
        "latencia_s": LATENCIA_DEFAULT,
        "latencia_muestras": 0,
        "deadzone_onvif": 0.14,
        "fov_h_deg": FOV_H_DEG,
        "fov_v_deg": FOV_V_DEG,
        "muestras": 0,
    }
    try:
        leido = json.loads(_archivo_calibracion(datos).read_text(encoding="utf-8"))
        if isinstance(leido, dict):
            base.update({k: leido[k] for k in base if k in leido and isinstance(leido[k], (int, float))})
            if "latencia_muestras" not in leido:
                base["latencia_s"] = LATENCIA_DEFAULT
    except (OSError, ValueError):
        pass
    base["vel_pan_deg_s"] = _clamp(float(base["vel_pan_deg_s"]), 25.0, 140.0)
    base["vel_tilt_deg_s"] = _clamp(float(base["vel_tilt_deg_s"]), 18.0, 100.0)
    base["latencia_s"] = _clamp(float(base["latencia_s"]), 0.12, 0.95)
    base["latencia_muestras"] = max(0, int(base.get("latencia_muestras", 0)))
    base["deadzone_onvif"] = _clamp(float(base["deadzone_onvif"]), 0.08, 0.30)
    return base


def guardar_calibracion(datos: Path, cal: dict[str, Any]) -> None:
    ruta = _archivo_calibracion(datos)
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        clean = {
            "vel_pan_deg_s": round(float(cal["vel_pan_deg_s"]), 2),
            "vel_tilt_deg_s": round(float(cal["vel_tilt_deg_s"]), 2),
            "latencia_s": round(float(cal["latencia_s"]), 3),
            "latencia_muestras": int(cal.get("latencia_muestras", 0)),
            "deadzone_onvif": round(float(cal["deadzone_onvif"]), 3),
            "fov_h_deg": round(float(cal.get("fov_h_deg", FOV_H_DEG)), 1),
            "fov_v_deg": round(float(cal.get("fov_v_deg", FOV_V_DEG)), 1),
            "muestras": int(cal.get("muestras", 0)),
        }
        tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(ruta)
    except OSError:
        pass


def esferica_a_xyz(
    acimut_deg: float,
    latitud_deg: float,
    distancia_m: float = 2.5,
    altura_camara_m: float = 1.8,
) -> dict[str, float]:
    """Convierte (acimut, latitud) de la cámara a coordenadas 3D (x, y, z) y (altitud, latitud)."""
    th = math.radians(acimut_deg)
    ph = math.radians(latitud_deg)
    ux = math.cos(ph) * math.sin(th)
    uy = math.cos(ph) * math.cos(th)
    uz = math.sin(ph)
    r = _clamp(float(distancia_m), 0.5, 12.0)
    # Si apunta hacia abajo y tocaría debajo del piso (z < 0), acota la distancia al plano del suelo.
    if uz < -0.05 and altura_camara_m + r * uz < 0.0:
        r = max(0.4, -altura_camara_m / uz)
    x = r * ux
    y = r * uy
    z = max(0.0, altura_camara_m + r * uz)
    return {
        "x": round(x, 3),
        "y": round(y, 3),
        "z": round(z, 3),
        "altitud": round(z, 3),
        "altitud_deg": round(latitud_deg, 2),
        "latitud": round(latitud_deg, 2),
        "acimut": round(acimut_deg, 2),
        "distancia_m": round(r, 2),
        "ux": round(ux, 4),
        "uy": round(uy, 4),
        "uz": round(uz, 4),
    }


def xyz_a_esferica(
    x: float,
    y: float,
    z: float,
    altura_camara_m: float = 1.8,
) -> tuple[float, float, float]:
    """Convierte un punto 3D (x, y, z) del cuarto en (acimut_deg, latitud_deg, distancia_m)."""
    horiz = math.hypot(x, y)
    dz = z - altura_camara_m
    dist = math.hypot(horiz, dz)
    acimut = math.degrees(math.atan2(x, y)) if horiz > 1e-5 else 0.0
    latitud = math.degrees(math.atan2(dz, max(horiz, 1e-5)))
    return (
        _clamp(acimut, PAN_MIN_DEG, PAN_MAX_DEG),
        _clamp(latitud, TILT_MIN_DEG, TILT_MAX_DEG),
        max(0.4, dist),
    )


def estimar_distancia_por_caja(altura_frac: float, ancho_frac: float = 0.0) -> float:
    """Estima distancia aproximada (m) a partir del tamaño aparente de un objeto en cuadro."""
    tam = max(float(altura_frac), float(ancho_frac) * 0.7)
    if tam <= 0.02:
        return 2.5
    return _clamp(0.85 / tam, 0.8, 6.0)


class MemoriaEspacial:
    """Estado espacial persistente de la cámara: orientación, coordenadas 3D y puntos recordados."""

    def __init__(self, datos: Path, altura_camara_m: float = 1.8) -> None:
        self._lock = threading.Lock()
        self.datos = Path(datos)
        self.altura_camara_m = _clamp(float(altura_camara_m), 0.2, 10.0)
        self.cal = cargar_calibracion(self.datos)
        self.pan = 0.0
        self.tilt = 0.0
        self.acimut = 0.0
        self.latitud = 0.0
        self.distancia_m = 2.5
        self.ultimas_posiciones: list[dict[str, Any]] = []
        self.anclas: dict[str, dict[str, Any]] = {}
        self.tope_pan_izq: float | None = None
        self.tope_pan_der: float | None = None
        self.tope_tilt_abajo: float | None = None
        self.tope_tilt_arriba: float | None = None
        self._ring: deque[tuple[float, float, float]] = deque(maxlen=MAX_BUFFER_TIEMPO)
        self._prev_mov = False
        self._t_arranque_pend: float | None = None
        self._cargar()

    def _cargar(self) -> None:
        try:
            raw = json.loads(_archivo_posicion(self.datos).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        self.pan = float(raw.get("pan", 0.0))
        self.tilt = float(raw.get("tilt", 0.0))
        # Si ya había acimut/latitud guardados los usa; si viene de formato viejo, convierte desde pan/tilt.
        if "acimut" in raw and "latitud" in raw:
            self.acimut = _clamp(float(raw["acimut"]), PAN_MIN_DEG, PAN_MAX_DEG)
            self.latitud = _clamp(float(raw["latitud"]), TILT_MIN_DEG, TILT_MAX_DEG)
        else:
            self.acimut = _clamp(self.pan * (self.cal["vel_pan_deg_s"] * 0.45), PAN_MIN_DEG, PAN_MAX_DEG)
            self.latitud = _clamp(self.tilt * (self.cal["vel_tilt_deg_s"] * 0.45), TILT_MIN_DEG, TILT_MAX_DEG)
        self.distancia_m = _clamp(float(raw.get("distancia_m", 2.5)), 0.5, 12.0)
        ult = raw.get("ultimas_posiciones")
        if isinstance(ult, list):
            self.ultimas_posiciones = [p for p in ult if isinstance(p, dict)][-MAX_HISTORIAL_POS:]
        anc = raw.get("anclas")
        if isinstance(anc, dict):
            self.anclas = {str(k): v for k, v in anc.items() if isinstance(v, dict)}
        self._ring.append((time.monotonic(), self.acimut, self.latitud))

    def snapshot(self, altura_camara_m: float | None = None) -> dict[str, Any]:
        with self._lock:
            alt_cam = self.altura_camara_m if altura_camara_m is None else _clamp(float(altura_camara_m), 0.2, 10.0)
            coords = esferica_a_xyz(self.acimut, self.latitud, self.distancia_m, alt_cam)
            return {
                **coords,
                "pan": round(self.pan, 3),
                "tilt": round(self.tilt, 3),
                "altura_camara_m": round(alt_cam, 2),
                "vel_pan_deg_s": round(self.cal["vel_pan_deg_s"], 1),
                "vel_tilt_deg_s": round(self.cal["vel_tilt_deg_s"], 1),
                "latencia_s": round(self.cal["latencia_s"], 3),
                "muestras_calibracion": int(self.cal.get("muestras", 0)),
                "posiciones_recordadas": len(self.ultimas_posiciones),
                "anclas": list(self.anclas.keys())[:12],
                "actualizado_t": round(time.time(), 2),
            }

    def guardar(self) -> None:
        snap = self.snapshot()
        with self._lock:
            snap["ultimas_posiciones"] = list(self.ultimas_posiciones[-MAX_HISTORIAL_POS:])
            snap["anclas"] = dict(self.anclas)
        ruta = _archivo_posicion(self.datos)
        try:
            ruta.parent.mkdir(parents=True, exist_ok=True)
            tmp = ruta.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(ruta)
        except OSError:
            pass

    def fijar_origen(self, altura_camara_m: float | None = None) -> dict[str, Any]:
        """Fija la orientación actual como el frente (0°, 0°) / (x=0, y=r, z=altura)."""
        with self._lock:
            if altura_camara_m is not None:
                self.altura_camara_m = _clamp(float(altura_camara_m), 0.2, 10.0)
            self.pan = 0.0
            self.tilt = 0.0
            self.acimut = 0.0
            self.latitud = 0.0
            self.tope_pan_izq = self.tope_pan_der = None
            self.tope_tilt_abajo = self.tope_tilt_arriba = None
            self._ring.append((time.monotonic(), 0.0, 0.0))
        self.guardar()
        return self.snapshot()

    def sincronizar_pan_tilt(self, pan: float, tilt: float) -> None:
        """Sincroniza desde el mapa 360° u operaciones externas manteniendo las cotas físicas."""
        with self._lock:
            d_pan = float(pan) - self.pan
            d_tilt = float(tilt) - self.tilt
            self.pan = _clamp(float(pan), -7.5, 7.5)
            self.tilt = _clamp(float(tilt), -2.5, 2.5)
            self.acimut = _clamp(self.acimut + d_pan * self.cal["vel_pan_deg_s"] * 0.45, PAN_MIN_DEG, PAN_MAX_DEG)
            self.latitud = _clamp(self.latitud + d_tilt * self.cal["vel_tilt_deg_s"] * 0.45, TILT_MIN_DEG, TILT_MAX_DEG)
            self._ring.append((time.monotonic(), self.acimut, self.latitud))
        self.guardar()

    def integrar_movimiento(
        self,
        v_pan: float,
        v_tilt: float,
        dt: float,
        *,
        guardar_disco: bool = False,
    ) -> tuple[float, float]:
        """Integra movimiento lógico (+pan = derecha, +tilt = arriba) en un intervalo dt."""
        if dt <= 0:
            return self.acimut, self.latitud
        with self._lock:
            vp = float(v_pan) if abs(v_pan) >= 0.05 else 0.0
            vt = float(v_tilt) if abs(v_tilt) >= 0.05 else 0.0
            ahora = time.monotonic()
            en_mov = (abs(vp) >= 0.30 or abs(vt) >= 0.30)
            if en_mov and not self._prev_mov:
                self._t_arranque_pend = ahora
            elif not en_mov:
                self._t_arranque_pend = None
            elif self._t_arranque_pend is not None and ahora - self._t_arranque_pend > 1.2:
                self._t_arranque_pend = None
            self._prev_mov = en_mov
            self.pan = _clamp(self.pan + vp * dt, -7.5, 7.5)
            self.tilt = _clamp(self.tilt + vt * dt, -2.5, 2.5)
            pan_lo = self.tope_pan_izq if self.tope_pan_izq is not None else PAN_MIN_DEG
            pan_hi = self.tope_pan_der if self.tope_pan_der is not None else PAN_MAX_DEG
            tilt_lo = self.tope_tilt_abajo if self.tope_tilt_abajo is not None else TILT_MIN_DEG
            tilt_hi = self.tope_tilt_arriba if self.tope_tilt_arriba is not None else TILT_MAX_DEG
            self.acimut = _clamp(self.acimut + vp * self.cal["vel_pan_deg_s"] * dt, pan_lo, pan_hi)
            self.latitud = _clamp(self.latitud + vt * self.cal["vel_tilt_deg_s"] * dt, tilt_lo, tilt_hi)
            self._ring.append((ahora, self.acimut, self.latitud))
            res = (self.acimut, self.latitud)
        if guardar_disco:
            self.guardar()
        return res

    def registrar_giro_autonomo(self, d_acimut_deg: float, d_latitud_deg: float) -> None:
        """Actualiza la posición 3D cuando el firmware interno de la cámara gira por su cuenta."""
        if abs(d_acimut_deg) < 0.05 and abs(d_latitud_deg) < 0.05:
            return
        with self._lock:
            pan_lo = self.tope_pan_izq if self.tope_pan_izq is not None else PAN_MIN_DEG
            pan_hi = self.tope_pan_der if self.tope_pan_der is not None else PAN_MAX_DEG
            tilt_lo = self.tope_tilt_abajo if self.tope_tilt_abajo is not None else TILT_MIN_DEG
            tilt_hi = self.tope_tilt_arriba if self.tope_tilt_arriba is not None else TILT_MAX_DEG
            self.acimut = _clamp(self.acimut + d_acimut_deg, pan_lo, pan_hi)
            self.latitud = _clamp(self.latitud + d_latitud_deg, tilt_lo, tilt_hi)
            self.pan = _clamp(self.pan + d_acimut_deg / max(10.0, float(self.cal["vel_pan_deg_s"])), -7.5, 7.5)
            self.tilt = _clamp(self.tilt + d_latitud_deg / max(10.0, float(self.cal["vel_tilt_deg_s"])), -2.5, 2.5)
            self._ring.append((time.monotonic(), self.acimut, self.latitud))

    def orientacion_en(self, t_mono: float) -> tuple[float, float]:
        """Interpola la orientación que tenía la cámara en el instante monotónico `t_mono`."""
        with self._lock:
            if not self._ring:
                return self.acimut, self.latitud
            if t_mono <= self._ring[0][0]:
                return self._ring[0][1], self._ring[0][2]
            if t_mono >= self._ring[-1][0]:
                return self._ring[-1][1], self._ring[-1][2]
            prev = self._ring[0]
            for item in self._ring:
                if item[0] >= t_mono:
                    dt = max(1e-5, item[0] - prev[0])
                    a = (t_mono - prev[0]) / dt
                    return prev[1] + a * (item[1] - prev[1]), prev[2] + a * (item[2] - prev[2])
                prev = item
            return self.acimut, self.latitud

    def aprender_de_flujo(
        self,
        v_pan: float,
        v_tilt: float,
        dt: float,
        dx_bg_px: float,
        dy_bg_px: float,
        ancho_px: int,
        alto_px: int,
    ) -> None:
        """Auto-calibra velocidades angulares reales y detecta topes mecánicos por flujo de fondo."""
        if dt < 0.03 or dt > 0.35:
            return
        with self._lock:
            # Al girar a la derecha (v_pan > 0), el fondo se recorre a la izquierda (dx_bg_px < 0).
            if abs(v_pan) >= 0.28:
                deg_med = (-dx_bg_px / max(1, ancho_px)) * float(self.cal["fov_h_deg"])
                vel_obs = deg_med / (v_pan * dt)
                if 20.0 <= vel_obs <= 145.0 and abs(dx_bg_px) >= 2.0:
                    alpha = 0.08
                    self.cal["vel_pan_deg_s"] = (1.0 - alpha) * self.cal["vel_pan_deg_s"] + alpha * vel_obs
                    self.cal["muestras"] = int(self.cal.get("muestras", 0)) + 1
            # Al subir (v_tilt > 0), el fondo baja en la imagen (dy_bg_px > 0).
            if abs(v_tilt) >= 0.28:
                deg_med_v = (dy_bg_px / max(1, alto_px)) * float(self.cal["fov_v_deg"])
                vel_obs_v = deg_med_v / (v_tilt * dt)
                if 14.0 <= vel_obs_v <= 105.0 and abs(dy_bg_px) >= 1.5:
                    alpha = 0.08
                    self.cal["vel_tilt_deg_s"] = (1.0 - alpha) * self.cal["vel_tilt_deg_s"] + alpha * vel_obs_v
                    self.cal["muestras"] = int(self.cal.get("muestras", 0)) + 1

    def registrar_respuesta_flujo(self, dx_bg_px: int, dy_bg_px: int, mad_bg: float) -> None:
        """Auto-calibra la latencia real comando->flujo cuando detecta el primer giro en la imagen."""
        with self._lock:
            t_pend = self._t_arranque_pend
            if t_pend is None:
                return
            if abs(dx_bg_px) < 2 and abs(dy_bg_px) < 2 and mad_bg < 1.8:
                return
            self._t_arranque_pend = None
            lat = time.monotonic() - t_pend
            if 0.15 <= lat <= 0.95:
                m_lat = int(self.cal.get("latencia_muestras", 0))
                alpha = 0.35 if m_lat < 4 else 0.14
                self.cal["latencia_s"] = _clamp((1.0 - alpha) * float(self.cal["latencia_s"]) + alpha * lat, 0.12, 0.95)
                self.cal["latencia_muestras"] = m_lat + 1

    def recordar_punto(
        self,
        acimut_deg: float,
        latitud_deg: float,
        distancia_m: float = 2.5,
        etiqueta: str = "objetivo",
        velocidad_deg_s: tuple[float, float] = (0.0, 0.0),
        nombre_ancla: str = "",
    ) -> dict[str, Any]:
        """Registra en memoria una posición 3D (x, y, z, altitud, latitud) para mayor precisión."""
        with self._lock:
            coords = esferica_a_xyz(acimut_deg, latitud_deg, distancia_m, self.altura_camara_m)
            punto = {
                "t": round(time.time(), 2),
                "etiqueta": etiqueta[:60],
                "x": coords["x"],
                "y": coords["y"],
                "z": coords["z"],
                "altitud": coords["altitud"],
                "altitud_deg": coords["altitud_deg"],
                "latitud": coords["latitud"],
                "acimut": coords["acimut"],
                "distancia_m": coords["distancia_m"],
                "pan": round(acimut_deg / max(1.0, self.cal["vel_pan_deg_s"] * 0.45), 3),
                "tilt": round(latitud_deg / max(1.0, self.cal["vel_tilt_deg_s"] * 0.45), 3),
                "vel_deg_s": [round(velocidad_deg_s[0], 1), round(velocidad_deg_s[1], 1)],
            }
            if nombre_ancla:
                clave = nombre_ancla.strip().lower()[:40]
                self.anclas[clave] = punto
            else:
                # Evita saturar el historial si no se movió respecto al punto anterior
                if self.ultimas_posiciones:
                    ult = self.ultimas_posiciones[-1]
                    if (
                        abs(ult.get("acimut", 0.0) - punto["acimut"]) < 4.0
                        and abs(ult.get("latitud", 0.0) - punto["latitud"]) < 3.0
                        and time.time() - float(ult.get("t", 0.0)) < 1.8
                    ):
                        self.ultimas_posiciones[-1] = punto
                        return punto
                self.ultimas_posiciones.append(punto)
                self.ultimas_posiciones = self.ultimas_posiciones[-MAX_HISTORIAL_POS:]
            return punto

    def obtener_ancla(self, nombre: str) -> dict[str, Any] | None:
        clave = nombre.strip().lower()
        with self._lock:
            if clave in self.anclas:
                return dict(self.anclas[clave])
            for k, v in self.anclas.items():
                if clave in k or k in clave:
                    return dict(v)
            return None

    def ultima_posicion(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self.ultimas_posiciones[-1]) if self.ultimas_posiciones else None


class _EjeKalman:
    """Filtro Kalman 1D con velocidad y estimación de aceleración adaptativa (en grados)."""

    def __init__(self, angulo: float = 0.0) -> None:
        self.pos = angulo
        self.vel = 0.0
        self.acc = 0.0
        self.p00 = 25.0
        self.p01 = 0.0
        self.p11 = 400.0
        self.ultima_medicion = 0.0
        self.observaciones = 0

    def predecir(self, dt: float, amortiguacion: float = 1.6) -> float:
        if dt <= 0:
            return self.pos
        # La velocidad decae suavemente si no hay nuevas detecciones para no girar sin fin
        factor = math.exp(-amortiguacion * dt)
        self.pos += self.vel * dt + 0.5 * self.acc * dt * dt
        self.vel *= factor
        self.acc *= math.exp(-3.0 * dt)
        # Propagación simplificada de covarianza P = F P F^T + Q
        p00 = self.p00 + 2.0 * dt * self.p01 + dt * dt * self.p11 + 8.0 * dt
        p01 = self.p01 + dt * self.p11
        p11 = self.p11 + 120.0 * dt
        self.p00, self.p01, self.p11 = p00, p01, min(p11, 2500.0)
        return self.pos

    def actualizar(self, z_ang: float, dt: float, ruido_r: float = 12.0) -> None:
        dt_safe = _clamp(dt, 0.03, 1.5)
        vel_prev = self.vel
        # Inicialización de velocidad en 2 puntos (cuadro 2): evita rezago al arrancar sin disparar picos por ruido.
        if self.observaciones == 1 and dt_safe <= 0.45:
            dz = z_ang - self.pos
            if abs(dz) >= 1.8:
                self.vel = _clamp(0.55 * (dz / dt_safe), -55.0, 55.0)
                self.pos = 0.20 * self.pos + 0.80 * z_ang
                self.p00 = min(self.p00, ruido_r)
                self.p11 = max(self.p11, 220.0)
                self.ultima_medicion = time.monotonic()
                self.observaciones += 1
                return
        self.predecir(dt_safe, amortiguacion=0.35)
        innov = z_ang - self.pos
        # Si hay aceleración súbita del objetivo, eleva Q para enganchar rápido sin rezago
        if abs(innov) > 9.0:
            self.p11 = min(2500.0, self.p11 + 260.0)
            self.p00 += 18.0
        s = self.p00 + ruido_r
        k0 = self.p00 / s
        k1 = self.p01 / s
        self.pos += k0 * innov
        self.vel = _clamp(self.vel + k1 * innov, -110.0, 110.0)
        self.p00 *= (1.0 - k0)
        self.p01 *= (1.0 - k0)
        self.p11 = max(12.0, self.p11 - k1 * self.p01)
        acc_inst = _clamp((self.vel - vel_prev) / dt_safe, -220.0, 220.0)
        self.acc = 0.65 * self.acc + 0.35 * acc_inst
        self.ultima_medicion = time.monotonic()
        self.observaciones += 1


class PredictorMovimiento:
    """Predictor 2D angular + controlador suave con aceleración adaptativa."""

    def __init__(self, espacio: MemoriaEspacial) -> None:
        self.espacio = espacio
        self.pan_k = _EjeKalman(espacio.acimut)
        self.tilt_k = _EjeKalman(espacio.latitud)
        self.activo = False
        self.ultimo_t = time.monotonic()
        self.vx_actual = 0.0
        self.vy_actual = 0.0
        self.ultimo_punto_3d: dict[str, Any] | None = None
        self.aceleracion_factor = 1.0
        self.ultimo_modo = ""
        self.vel_fw_pan = 0.0
        self.vel_fw_tilt = 0.0
        self.t_fw = 0.0
        self.alerta_hw_hasta = 0.0

    def reiniciar(self) -> None:
        ac, lat = self.espacio.acimut, self.espacio.latitud
        self.pan_k = _EjeKalman(ac)
        self.tilt_k = _EjeKalman(lat)
        self.activo = False
        self.ultimo_t = time.monotonic()
        self.vx_actual = 0.0
        self.vy_actual = 0.0
        self.aceleracion_factor = 1.0
        self.ultimo_modo = ""
        self.vel_fw_pan = 0.0
        self.vel_fw_tilt = 0.0
        self.t_fw = 0.0

    @property
    def firmware_activo(self) -> bool:
        return (time.monotonic() - self.t_fw) <= 0.65 and math.hypot(self.vel_fw_pan, self.vel_fw_tilt) >= 8.0

    def registrar_alerta_hw(self) -> None:
        """Registra un evento hardware ONVIF IsMotion para acelerar la reacción inicial."""
        self.alerta_hw_hasta = time.monotonic() + 1.0

    def registrar_giro_firmware(self, w_pan_fw: float, w_tilt_fw: float) -> None:
        """Aprovecha el giro automático del firmware de la cámara como pre-impulso predictivo."""
        ahora = time.monotonic()
        self.t_fw = ahora
        self.vel_fw_pan = 0.45 * self.vel_fw_pan + 0.55 * _clamp(w_pan_fw, -100.0, 100.0)
        self.vel_fw_tilt = 0.45 * self.vel_fw_tilt + 0.55 * _clamp(w_tilt_fw, -80.0, 80.0)
        if self.activo and self.pan_k.observaciones <= 2 and self.pan_k.vel * self.vel_fw_pan >= 0:
            self.pan_k.vel = 0.45 * self.pan_k.vel + 0.55 * _clamp(self.vel_fw_pan, -80.0, 80.0)
            self.pan_k.p11 = max(self.pan_k.p11, 350.0)
        if self.activo and self.tilt_k.observaciones <= 2 and self.tilt_k.vel * self.vel_fw_tilt >= 0:
            self.tilt_k.vel = 0.45 * self.tilt_k.vel + 0.55 * _clamp(self.vel_fw_tilt, -60.0, 60.0)
            self.tilt_k.p11 = max(self.tilt_k.p11, 250.0)

    def actualizar_deteccion(
        self,
        cx_norm: float,
        cy_norm: float,
        t_cuadro: float,
        *,
        confianza: float = 1.0,
        distancia_m: float = 2.5,
        etiqueta: str = "movimiento",
        guardar_en_memoria: bool = True,
    ) -> dict[str, Any]:
        """Ingresa una detección normalizada (-0.5..0.5) tomada en `t_cuadro` y actualiza el Kalman."""
        cal = self.espacio.cal
        # Orientación exacta que tenía la cámara cuando el cuadro se capturó (Smith Predictor).
        t_captura = t_cuadro - _clamp(float(cal["latencia_s"]), 0.12, 0.90)
        cam_ac, cam_lat = self.espacio.orientacion_en(t_captura)
        z_ac = _clamp(cam_ac + cx_norm * float(cal["fov_h_deg"]), PAN_MIN_DEG, PAN_MAX_DEG)
        z_lat = _clamp(cam_lat - cy_norm * float(cal["fov_v_deg"]), TILT_MIN_DEG, TILT_MAX_DEG)

        ahora = time.monotonic()
        dt = ahora - self.ultimo_t
        self.ultimo_t = ahora
        self.ultimo_modo = etiqueta
        en_alerta_hw = ahora <= self.alerta_hw_hasta
        factor_cont = 0.72 if (self.activo and self.pan_k.observaciones >= 2 and etiqueta == "rostro") else 1.0
        ruido_r = ((5.0 if en_alerta_hw else 7.5) * factor_cont) / _clamp(confianza, 0.25, 2.0)

        if not self.activo:
            self.pan_k = _EjeKalman(z_ac)
            self.tilt_k = _EjeKalman(z_lat)
            self.pan_k.ultima_medicion = ahora
            self.tilt_k.ultima_medicion = ahora
            self.pan_k.observaciones = 1
            self.tilt_k.observaciones = 1
            self.activo = True
        else:
            self.pan_k.actualizar(z_ac, dt, ruido_r=ruido_r)
            self.tilt_k.actualizar(z_lat, dt, ruido_r=ruido_r * 1.15)

        if guardar_en_memoria:
            self.ultimo_punto_3d = self.espacio.recordar_punto(
                self.pan_k.pos,
                self.tilt_k.pos,
                distancia_m=distancia_m,
                etiqueta=etiqueta,
                velocidad_deg_s=(self.pan_k.vel, self.tilt_k.vel),
            )
        return self.ultimo_punto_3d or self.espacio.snapshot()

    def paso_sin_deteccion(self, ahora: float | None = None) -> None:
        t = time.monotonic() if ahora is None else ahora
        dt = t - self.ultimo_t
        self.ultimo_t = t
        if not self.activo:
            return
        es_rostro = self.ultimo_modo == "rostro"
        self.pan_k.predecir(dt, amortiguacion=1.8 if es_rostro else 2.2)
        self.tilt_k.predecir(dt, amortiguacion=2.0 if es_rostro else 2.4)
        if t - self.pan_k.ultima_medicion > (1.6 if es_rostro else 1.3):
            self.activo = False

    def calcular_comando(
        self,
        ahora: float | None = None,
        *,
        usar_prediccion: bool = True,
        solo_horizontal: bool = False,
        modo_rostro: bool | None = None,
    ) -> tuple[float, float]:
        """Devuelve velocidades lógicas suaves (v_pan, v_tilt) en [-1.0, 1.0]."""
        t = time.monotonic() if ahora is None else ahora
        if not self.activo:
            self.vx_actual *= 0.45
            self.vy_actual *= 0.45
            if abs(self.vx_actual) < 0.08:
                self.vx_actual = 0.0
            if abs(self.vy_actual) < 0.08:
                self.vy_actual = 0.0
            self.aceleracion_factor = 1.0
            return self.vx_actual, self.vy_actual

        es_rostro = (self.ultimo_modo == "rostro") if modo_rostro is None else modo_rostro
        cal = self.espacio.cal
        cam_ac, cam_lat = self.espacio.acimut, self.espacio.latitud
        edad = max(0.0, t - self.pan_k.ultima_medicion)
        vel_mag = math.hypot(self.pan_k.vel, self.tilt_k.vel)
        extra_ahead = 0.22 if es_rostro else 0.14
        factor_vel = _clamp(vel_mag / 6.0, 0.25, 1.0)
        tau_raw = min(0.68, (0.58 * float(cal["latencia_s"]) + extra_ahead) * factor_vel)
        tau = tau_raw if (usar_prediccion and self.pan_k.observaciones >= 2) else 0.0
        # Al coastar sin detecciones recientes, reduce la extrapolación para evitar sobrepasos.
        if edad > 0.35:
            tau *= max(0.0, 1.0 - (edad - 0.35) / (1.0 if es_rostro else 0.8))

        acc_coef = 0.48 if es_rostro else 0.35
        pred_ac = self.pan_k.pos + self.pan_k.vel * tau + acc_coef * self.pan_k.acc * tau * tau
        pred_lat = self.tilt_k.pos + self.tilt_k.vel * tau + acc_coef * self.tilt_k.acc * tau * tau

        err_ac = _clamp(pred_ac - cam_ac, -60.0, 60.0)
        err_lat = _clamp(pred_lat - cam_lat, -40.0, 40.0)

        # Velocidad angular deseada = feedforward de velocidad del objetivo + ganancia proporcional adaptativa
        impulso = 1.0 + _clamp(vel_mag / (26.0 if es_rostro else 32.0), 0.0, 0.95) if usar_prediccion else 1.0
        self.aceleracion_factor = round(impulso, 2)

        ff_pan = ((1.02 if es_rostro else 0.92) * self.pan_k.vel) if usar_prediccion else 0.0
        ff_tilt = ((0.98 if es_rostro else 0.88) * self.tilt_k.vel) if usar_prediccion else 0.0
        kp_pan = (2.85 if es_rostro else 2.45) * impulso
        kp_tilt = (2.75 if es_rostro else 2.30) * min(1.55, impulso)

        w_pan = ff_pan + kp_pan * err_ac
        w_tilt = 0.0 if solo_horizontal else (ff_tilt + kp_tilt * err_lat)

        # Aprovecha el giro automático del firmware de la cámara (cooperación para ganar ms o evitar estorbar)
        fw_reciente = (t - self.t_fw) <= 0.35
        if fw_reciente:
            if err_ac * self.vel_fw_pan > 0 and abs(self.vel_fw_pan) >= 10.0:
                if abs(err_ac) > 8.0:
                    w_pan += 0.35 * self.vel_fw_pan  # refuerza el arranque para enfocar antes
                elif abs(err_ac) <= 7.0:
                    w_pan *= 0.45  # el firmware ya va cerrando el centro: acompaña suave sin frenarlo
            if not solo_horizontal and err_lat * self.vel_fw_tilt > 0 and abs(self.vel_fw_tilt) >= 8.0:
                if abs(err_lat) > 6.5:
                    w_tilt += 0.30 * self.vel_fw_tilt
                elif abs(err_lat) <= 5.5:
                    w_tilt *= 0.45

        # Histéresis / zona muerta más fina para centrar rostros en medio de la toma
        dz_ac = 1.6 if es_rostro else 3.2
        dz_lat = 1.5 if es_rostro else 3.0
        if abs(err_ac) < dz_ac and abs(self.pan_k.vel) < 4.5:
            w_pan = 0.0
        if abs(err_lat) < dz_lat and abs(self.tilt_k.vel) < 4.0:
            w_tilt = 0.0

        vx_raw = _clamp(w_pan / max(20.0, float(cal["vel_pan_deg_s"])), -1.0, 1.0)
        vy_raw = _clamp(w_tilt / max(15.0, float(cal["vel_tilt_deg_s"])), -1.0, 1.0)

        dz = float(cal["deadzone_onvif"])
        vx_tgt = (math.copysign(max(dz, abs(vx_raw)), vx_raw)) if abs(vx_raw) >= 0.06 else 0.0
        vy_tgt = (math.copysign(max(dz, abs(vy_raw)), vy_raw)) if abs(vy_raw) >= 0.07 else 0.0

        # Rampa asimétrica: arranca o invierte en 1 cuadro para enfoque ágil; frena al instante en el centro.
        if vx_tgt == 0.0:
            self.vx_actual = 0.0
        elif vx_tgt * self.vx_actual <= 0.0 or abs(vx_tgt) > abs(self.vx_actual):
            suav_x = 0.88 if es_rostro else 0.80
            self.vx_actual = self.vx_actual + suav_x * (vx_tgt - self.vx_actual)
        else:
            self.vx_actual = self.vx_actual + 0.58 * (vx_tgt - self.vx_actual)

        if vy_tgt == 0.0:
            self.vy_actual = 0.0
        elif vy_tgt * self.vy_actual <= 0.0 or abs(vy_tgt) > abs(self.vy_actual):
            suav_y = 0.82 if es_rostro else 0.74
            self.vy_actual = self.vy_actual + suav_y * (vy_tgt - self.vy_actual)
        else:
            self.vy_actual = self.vy_actual + 0.52 * (vy_tgt - self.vy_actual)
        return round(_clamp(self.vx_actual, -1.0, 1.0), 2), round(_clamp(self.vy_actual, -0.9, 0.9), 2)


# ───────────────────────── Visión rápida: alineación de fondo y objetivo ─────────────────────────

def alinear_fondo(
    prev: Image.Image,
    curr: Image.Image,
    dx_esp: float,
    dy_esp: float,
    buscando_movimiento: bool = True,
) -> tuple[int, int, float]:
    """Calcula (dx_bg, dy_bg, mad) que alinea `prev` con `curr` compensando giros de Matick o del firmware."""
    w, h = curr.size
    margen_x = max(12, w // 7)
    margen_y = max(8, h // 7)
    caja = (margen_x, margen_y, w - margen_x, h - margen_y)
    area = max(1, (caja[2] - caja[0]) * (caja[3] - caja[1]))
    curr_c = curr.crop(caja)

    hist0 = ImageChops.difference(curr_c, prev.crop(caja)).histogram()
    mad_cero = sum(i * c for i, c in enumerate(hist0)) / area
    if not buscando_movimiento:
        if mad_cero <= 4.5:
            return 0, 0, mad_cero
        # Si Matick estaba quieto pero cambió mucho el cuadro, revisa si el firmware giró solo la cámara
        mejor_fw = (0, 0, mad_cero * area)
        for dy in range(-6, 7, 3):
            for dx in range(-12, 13, 3):
                if dx == 0 and dy == 0:
                    continue
                desp = ImageChops.offset(prev, dx, dy).crop(caja)
                hist = ImageChops.difference(curr_c, desp).histogram()
                err = sum(i * c for i, c in enumerate(hist))
                if err < mejor_fw[2]:
                    mejor_fw = (dx, dy, err)
        bx, by = mejor_fw[0], mejor_fw[1]
        if bx != 0 or by != 0:
            for dy in range(by - 1, by + 2):
                for dx in range(bx - 1, bx + 2):
                    desp = ImageChops.offset(prev, dx, dy).crop(caja)
                    hist = ImageChops.difference(curr_c, desp).histogram()
                    err = sum(i * c for i, c in enumerate(hist))
                    if err < mejor_fw[2]:
                        mejor_fw = (dx, dy, err)
        mad_fw = mejor_fw[2] / area
        if (mejor_fw[0] != 0 or mejor_fw[1] != 0) and mad_fw < mad_cero * 0.70 and mad_fw < 20.0:
            return mejor_fw[0], mejor_fw[1], mad_fw
        return 0, 0, mad_cero

    cx0 = int(round(_clamp(dx_esp, -w * 0.35, w * 0.35)))
    cy0 = int(round(_clamp(dy_esp, -h * 0.30, h * 0.30)))
    mejor = (0, 0, mad_cero * area)

    # Búsqueda gruesa alrededor del desplazamiento predicho (paso 2 px)
    for dy in range(cy0 - 6, cy0 + 7, 2):
        for dx in range(cx0 - 10, cx0 + 11, 2):
            desp = ImageChops.offset(prev, dx, dy).crop(caja)
            hist = ImageChops.difference(curr_c, desp).histogram()
            err = sum(i * c for i, c in enumerate(hist))
            if err < mejor[2]:
                mejor = (dx, dy, err)

    # Refinamiento fino ±1 px
    bx, by = mejor[0], mejor[1]
    for dy in range(by - 1, by + 2):
        for dx in range(bx - 1, bx + 2):
            if dx == bx and dy == by:
                continue
            desp = ImageChops.offset(prev, dx, dy).crop(caja)
            hist = ImageChops.difference(curr_c, desp).histogram()
            err = sum(i * c for i, c in enumerate(hist))
            if err < mejor[2]:
                mejor = (dx, dy, err)

    return mejor[0], mejor[1], mejor[2] / area


def detectar_objetivo_movil(
    prev: Image.Image,
    curr: Image.Image,
    dx_bg: int,
    dy_bg: int,
    *,
    velocidad_cam: float = 0.0,
    pred_norm: tuple[float, float] | None = None,
) -> tuple[float, float, float, float] | None:
    """Detecta el bloque móvil dominante compensando giro y exposición.

    Devuelve `(cx_norm, cy_norm, fuerza, dist_estimada_m)` o `None` si no hay movimiento claro.
    """
    w, h = curr.size
    mx = max(10, abs(dx_bg) + 4)
    my = max(8, abs(dy_bg) + 4)
    if mx * 2 >= w - 16 or my * 2 >= h - 12:
        return None
    caja = (mx, my, w - mx, h - my)
    prev_al = ImageChops.offset(prev, dx_bg, dy_bg).crop(caja)
    curr_c = curr.crop(caja)

    # Compensa cambios globales de brillo / autoexposición de la cámara
    dm = int(round(ImageStat.Stat(curr_c).mean[0] - ImageStat.Stat(prev_al).mean[0]))
    if 3 <= abs(dm) <= 45:
        prev_al = prev_al.point(lambda p: 0 if p + dm < 0 else (255 if p + dm > 255 else p + dm))

    umbral = 28 + int(22 * _clamp(velocidad_cam, 0.0, 1.0))
    dif = ImageChops.difference(curr_c, prev_al).point(lambda v: 255 if v > umbral else 0)
    cambiados = dif.histogram()[255]
    area_c = (caja[2] - caja[0]) * (caja[3] - caja[1])
    if cambiados < 28 or cambiados > area_c * 0.45:
        return None

    # Grilla 16x9 en C: filtra píxeles aislados de compresión nocturna y agrupa la zona activa
    gw, gh = 16, 9
    dens = list(dif.resize((gw, gh), Image.Resampling.BOX).getdata())
    min_dens = 48 if velocidad_cam > 0.12 else 42
    activos = [(gx, gy, dens[gy * gw + gx]) for gy in range(gh) for gx in range(gw) if dens[gy * gw + gx] >= min_dens]
    if not activos or len(activos) > 72:
        return None

    # Agrupamiento por cercanía al foco predicho (o al bloque más intenso) para no saltar por ruido lejano
    if pred_norm is not None:
        pgx = (pred_norm[0] + 0.5) * gw
        pgy = (pred_norm[1] + 0.5) * gh
        semilla = min(activos, key=lambda b: (b[0] - pgx) ** 2 + (b[1] - pgy) ** 2 - b[2] * 0.02)
    else:
        semilla = max(activos, key=lambda b: b[2])

    # Expansión BFS simple a bloques conectados/vecinos (radio <= 2 celdas)
    grupo = []
    pendiente = [semilla]
    vistos = {(semilla[0], semilla[1])}
    mapa = {(b[0], b[1]): b[2] for b in activos}
    while pendiente:
        bx, by, bv = pendiente.pop()
        grupo.append((bx, by, bv))
        for nx in range(bx - 2, bx + 3):
            for ny in range(by - 2, by + 3):
                if (nx, ny) not in vistos and (nx, ny) in mapa:
                    vistos.add((nx, ny))
                    pendiente.append((nx, ny, mapa[(nx, ny)]))

    peso_total = sum(b[2] for b in grupo)
    min_peso = 175 if velocidad_cam > 0.15 else 110
    if len(grupo) < 1 or peso_total < min_peso:
        return None

    gx_mean = sum((b[0] + 0.5) * b[2] for b in grupo) / peso_total
    gy_mean = sum((b[1] + 0.5) * b[2] for b in grupo) / peso_total

    # Convierte del recorte interior (`caja`) a coordenadas normalizadas del cuadro completo [-0.5, 0.5]
    cw, ch = caja[2] - caja[0], caja[3] - caja[1]
    px_x = caja[0] + (gx_mean / gw) * cw
    px_y = caja[1] + (gy_mean / gh) * ch
    cx_norm = px_x / w - 0.5
    cy_norm = px_y / h - 0.5

    min_x, max_x = min(b[0] for b in grupo), max(b[0] for b in grupo)
    min_y, max_y = min(b[1] for b in grupo), max(b[1] for b in grupo)
    h_frac = ((max_y - min_y + 1) / gh) * (ch / h)
    w_frac = ((max_x - min_x + 1) / gw) * (cw / w)
    dist_m = estimar_distancia_por_caja(h_frac, w_frac)
    confianza = _clamp(peso_total / 350.0, 0.4, 1.8)
    return cx_norm, cy_norm, confianza, dist_m


def pred_normalizada(m: MemoriaEspacial, predictor: PredictorMovimiento) -> tuple[float, float] | None:
    """Devuelve la posición predicha actual en coordenadas normalizadas de pantalla [-0.48, 0.48]."""
    if not predictor.activo:
        return None
    return (
        _clamp((predictor.pan_k.pos - m.acimut) / float(m.cal["fov_h_deg"]), -0.48, 0.48),
        _clamp(-(predictor.tilt_k.pos - m.latitud) / float(m.cal["fov_v_deg"]), -0.48, 0.48),
    )


def procesar_cuadro_optico(
    m: MemoriaEspacial,
    predictor: PredictorMovimiento,
    prev_gray: Image.Image | None,
    curr_gray: Image.Image,
    vx_act: float,
    vy_act: float,
    dt: float,
) -> tuple[tuple[float, float, float, float] | None, tuple[float, float] | None, tuple[float, float]]:
    """Compensa giros de Matick o del firmware, auto-calibra y detecta movimiento relativo."""
    pred_norm = pred_normalizada(m, predictor)
    if prev_gray is None:
        return None, pred_norm, (0.0, 0.0)
    w, h = curr_gray.size
    moviendo_cam = abs(vx_act) >= 0.08 or abs(vy_act) >= 0.08
    dx_esp = -(vx_act * float(m.cal["vel_pan_deg_s"]) * dt / float(m.cal["fov_h_deg"])) * w
    dy_esp = (vy_act * float(m.cal["vel_tilt_deg_s"]) * dt / float(m.cal["fov_v_deg"])) * h
    dx_bg, dy_bg, mad_bg = alinear_fondo(prev_gray, curr_gray, dx_esp, dy_esp, buscando_movimiento=moviendo_cam)
    giro_fw = (0.0, 0.0)
    if moviendo_cam:
        m.registrar_respuesta_flujo(dx_bg, dy_bg, mad_bg)
    if moviendo_cam and mad_bg < 22.0:
        m.aprender_de_flujo(vx_act, vy_act, dt, dx_bg, dy_bg, w, h)
    elif not moviendo_cam and (abs(dx_bg) >= 3 or abs(dy_bg) >= 2) and dt >= 0.02:
        # Giro autónomo del firmware de la cámara: sincroniza 3D y aprovecha el vector en la predicción
        d_ac_fw = (-dx_bg / max(1, w)) * float(m.cal["fov_h_deg"])
        d_lat_fw = (dy_bg / max(1, h)) * float(m.cal["fov_v_deg"])
        m.registrar_giro_autonomo(d_ac_fw, d_lat_fw)
        giro_fw = (d_ac_fw / dt, d_lat_fw / dt)
        predictor.registrar_giro_firmware(giro_fw[0], giro_fw[1])
    det = detectar_objetivo_movil(
        prev_gray, curr_gray, dx_bg, dy_bg,
        velocidad_cam=max(abs(vx_act), abs(vy_act), min(1.0, abs(giro_fw[0]) / 70.0)),
        pred_norm=pred_norm,
    )
    return det, pred_norm, giro_fw


_INSTANCIA_LOCK = threading.Lock()
_INSTANCIAS: dict[Path, MemoriaEspacial] = {}


def espacio(datos: Path, altura_camara_m: float | None = None) -> MemoriaEspacial:
    """Devuelve la instancia única de MemoriaEspacial para la carpeta `datos`."""
    clave = Path(datos).resolve()
    with _INSTANCIA_LOCK:
        inst = _INSTANCIAS.get(clave)
        if inst is None:
            inst = MemoriaEspacial(clave, altura_camara_m=1.8 if altura_camara_m is None else altura_camara_m)
            _INSTANCIAS[clave] = inst
        elif altura_camara_m is not None:
            inst.altura_camara_m = _clamp(float(altura_camara_m), 0.2, 10.0)
        return inst
