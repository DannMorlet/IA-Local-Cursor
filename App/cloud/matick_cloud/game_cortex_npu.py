"""Corteza estrategica 300 Hz de Matick Studio LM.

Proceso ligero, aparte del Cerebelo (``vision_300hz_engine.py``), que lee un
frame reducido 640x360 + la telemetria del Cerebelo por memoria compartida y
publica el estado macro en ``matick_300hz_estado``. Nunca bloquea el bucle de
300 Hz: todos los accesos a shm son no bloqueantes y el bucle duerme de forma
adaptativa cuando el Cerebelo esta en pausa o no publica frames nuevos.

Backends, en orden de preferencia (``backend="auto"``):
  1. ``openvino``  -> NPU -> AUTO -> CPU (solo si hay openvino y un modelo de
     imagen en ``npu/modelos``); si no, degrada.
  2. ``endpoint``  -> API local de Matick Studio LM (``/v1/chat/completions``),
     con timeout duro de 1.5 s; ``requests`` si existe, ``urllib`` si no.
  3. ``heuristico`` -> siempre disponible. Diferencia temporal de
     luminancia/color sobre el frame 640x360. Funciona con numpy puro y, si
     numpy no existe, con muestreo de bytes del stdlib.

El modulo importa sin numpy, sin torch, sin openvino, sin cv2 y sin requests
(CPython 3.12 y 3.13 del ecosistema).

Uso:
    python -m matick_cloud.game_cortex_npu --seconds 5 --backend heuristico --intervalo 1.0
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import socket
import struct
import sys
import threading
import time
from collections import deque
from multiprocessing import shared_memory
from pathlib import Path
from urllib import error as _urllib_error
from urllib import request as _urllib_request

# --- Dependencias opcionales: nada de esto es obligatorio para importar -----
try:
    import numpy as np

    _HAS_NUMPY = True
except Exception:  # pragma: no cover - depende del interprete
    np = None
    _HAS_NUMPY = False

try:
    import openvino as ov

    _HAS_OPENVINO = True
except Exception:
    ov = None
    _HAS_OPENVINO = False

try:
    import cv2  # solo se usa si existe; hay reescalado propio

    _HAS_CV2 = True
except Exception:
    cv2 = None
    _HAS_CV2 = False

try:
    import requests as _requests

    _HAS_REQUESTS = True
except Exception:
    _requests = None
    _HAS_REQUESTS = False

log = logging.getLogger("matick.cortex")

__all__ = [
    "ESTADOS",
    "ESTADOS_INV",
    "SHM_ESTADO",
    "SHM_TELEMETRIA",
    "SHM_FRAME",
    "Ipc300Hz",
    "GameCortexNPU",
    "sincronizar_estado",
    "main",
]

# --- Contrato IPC congelado (duplicado literal del contrato, sin imports) ----
SHM_ESTADO = "matick_300hz_estado"          # int32[4]  = [codigo, seq, conf_x1000, ts_hz]
SHM_TELEMETRIA = "matick_300hz_telemetria"  # float64[16]
SHM_FRAME = "matick_300hz_frame"            # int32[8] cabecera + uint8[640*360*3]

ESTADOS = {"pausa": 0, "exploracion": 1, "combate": 2}
ESTADOS_INV = {0: "pausa", 1: "exploracion", 2: "combate"}

ANCHO = 640
ALTO = 360
CANALES = 3
CABECERA_ENTEROS = 8
CABECERA_BYTES = CABECERA_ENTEROS * 4
FRAME_BYTES = ANCHO * ALTO * CANALES
SHM_FRAME_BYTES = CABECERA_BYTES + FRAME_BYTES
SHM_TELEMETRIA_BYTES = 16 * 8
SHM_ESTADO_BYTES = 4 * 4

# Indices congelados de telemetria y estado.
TEL_ESTADO = 10
TEL_SEQ = 11

RUTA_MODELOS_NPU = Path(r"C:\IA\Matick Studio LM\npu\modelos")
RUTA_ENDPOINT = "/v1/chat/completions"

# Umbrales de la heuristica (score normalizado 0..1).
UMBRAL_COMBATE = 0.20
UMBRAL_EXPLORACION = 0.06
PASO_MUESTREO = 8
ALFA_BASE = 0.03          # EMA lenta: la "actividad normal" de la escena
ESTANCADO_S = 3.0         # seq congelado > 3 s => vigilancia
COOLDOWN_S = 1.0
CONFIRMACIONES = 2


def _ahora() -> float:
    """Reloj monotonico en segundos."""
    return time.monotonic()


def _limitar(valor: float, bajo: float, alto: float) -> float:
    return bajo if valor < bajo else alto if valor > alto else valor


class Ipc300Hz:
    """Las tres shm del contrato, creadas de forma perezosa y tolerante.

    Si el Cerebelo no existe, la Corteza crea los segmentos; si ya existen se
    abren en modo lectura/escritura sin bloquear nunca.
    """

    def __init__(self, prefijo: str = "matick_300hz") -> None:
        self.prefijo = prefijo
        self.nombre_estado = f"{prefijo}_estado"
        self.nombre_telemetria = f"{prefijo}_telemetria"
        self.nombre_frame = f"{prefijo}_frame"
        self._shm_estado = None
        self._shm_telemetria = None
        self._shm_frame = None
        self.creados = {"estado": False, "telemetria": False, "frame": False}
        self.errores = 0
        self.estado_publicado = -1
        self.seq_publicado = 0
        self.disponible = False

    # -- apertura -----------------------------------------------------------
    def _obtener(self, nombre: str, tamano: int) -> tuple:
        """Abre una shm; si no existe la crea. Devuelve (shm|None, creada)."""
        for _ in range(3):
            try:
                return (shared_memory.SharedMemory(name=nombre, create=False), False)
            except FileNotFoundError:
                try:
                    return (shared_memory.SharedMemory(name=nombre, create=True, size=tamano), True)
                except FileExistsError:
                    continue
                except Exception as exc:  # pragma: no cover - permisos/OS
                    log.warning("no se pudo crear la shm %s: %s", nombre, exc)
                    return (None, False)
            except Exception as exc:  # pragma: no cover - permisos/OS
                log.warning("no se pudo abrir la shm %s: %s", nombre, exc)
                return (None, False)
        return (None, False)

    def _asegurar_tamano(self, nombre: str, shm, tamano: int):
        """Si el segmento es mas chico que el contrato, se recrea (best effort)."""
        if shm is not None and shm.size >= tamano:
            return shm
        if shm is not None:
            try:
                shm.close()
                shm.unlink()
            except Exception:
                log.warning("shm %s con tamano %s < %s y no se pudo recrear", nombre, getattr(shm, "size", "?"), tamano)
                return None
        creada = None
        try:
            creada = shared_memory.SharedMemory(name=nombre, create=True, size=tamano)
            return creada
        except Exception as exc:  # pragma: no cover
            log.warning("shm %s no disponible: %s", nombre, exc)
            return None

    def abrir(self) -> bool:
        estado, creado_e = self._obtener(self.nombre_estado, SHM_ESTADO_BYTES)
        estado = self._asegurar_tamano(self.nombre_estado, estado, SHM_ESTADO_BYTES)
        telemetria, creado_t = self._obtener(self.nombre_telemetria, SHM_TELEMETRIA_BYTES)
        telemetria = self._asegurar_tamano(self.nombre_telemetria, telemetria, SHM_TELEMETRIA_BYTES)
        frame, creado_f = self._obtener(self.nombre_frame, SHM_FRAME_BYTES)
        frame = self._asegurar_tamano(self.nombre_frame, frame, SHM_FRAME_BYTES)
        self._shm_estado, self._shm_telemetria, self._shm_frame = estado, telemetria, frame
        self.creados = {
            "estado": bool(creado_e and estado is not None),
            "telemetria": bool(creado_t and telemetria is not None),
            "frame": bool(creado_f and frame is not None),
        }
        self.disponible = all(x is not None for x in (estado, telemetria, frame))
        return self.disponible

    # -- lecturas -----------------------------------------------------------
    def leer_estado(self) -> tuple[int, int, int, int]:
        if self._shm_estado is None:
            return (0, 0, 0, 0)
        try:
            return struct.unpack_from("<4i", self._shm_estado.buf, 0)
        except Exception:
            self.errores += 1
            return (0, 0, 0, 0)

    def leer_telemetria(self) -> tuple[float, ...]:
        if self._shm_telemetria is None:
            return (0.0,) * 16
        try:
            return struct.unpack_from("<16d", self._shm_telemetria.buf, 0)
        except Exception:
            self.errores += 1
            return (0.0,) * 16

    def leer_frame(self):
        """Devuelve (cabecera, datos) sin copiar, o (None, None)."""
        if self._shm_frame is None:
            return (None, None)
        try:
            mv = memoryview(self._shm_frame.buf)
            if len(mv) < SHM_FRAME_BYTES:
                return (None, None)
            cabecera = struct.unpack_from("<8i", mv, 0)
            w, h, c, seq, estado, flags = cabecera[:6]
            if (w, h, c) != (ANCHO, ALTO, CANALES):
                # Cabecera aun sin inicializar por el Cerebelo: se asume el layout.
                w, h, c = ANCHO, ALTO, CANALES
            datos = mv[CABECERA_BYTES:]
            return ((w, h, c, seq, estado, flags), datos)
        except Exception:
            self.errores += 1
            return (None, None)

    # -- escritura de estado -----------------------------------------------
    def publicar_estado(self, codigo: int, confianza: float, forzar: bool = False) -> bool:
        """Escribe SHM_ESTADO solo si cambia el codigo (o si ``forzar``)."""
        if self._shm_estado is None:
            return False
        codigo = int(codigo)
        if not forzar and codigo == self.estado_publicado:
            return False
        try:
            conf = int(_limitar(float(confianza), 0.0, 1.0) * 1000.0)
            ts_hz = int(_ahora() * 1000.0) & 0x7FFFFFFF
            self.seq_publicado = (self.seq_publicado + 1) & 0x7FFFFFFF
            struct.pack_into("<4i", self._shm_estado.buf, 0, codigo, self.seq_publicado, conf, ts_hz)
            self.estado_publicado = codigo
            return True
        except Exception:
            self.errores += 1
            return False

    def cerrar(self) -> None:
        for shm in (self._shm_estado, self._shm_telemetria, self._shm_frame):
            if shm is None:
                continue
            try:
                shm.close()
            except Exception:
                pass
        self._shm_estado = self._shm_telemetria = self._shm_frame = None
        self.disponible = False


def sincronizar_estado(ipc: Ipc300Hz, estado: str | int, confianza: float = 0.0) -> bool:
    """Escribe el estado en shm solo si cambia. Devuelve True si escribio.

    Acepta nombre ("combate") o codigo entero (2); un nombre desconocido se
    normaliza a "pausa".
    """
    if isinstance(estado, str):
        codigo = ESTADOS.get(estado.strip().lower(), ESTADOS["pausa"])
    else:
        codigo = int(estado)
        if codigo not in ESTADOS_INV:
            codigo = ESTADOS["pausa"]
    return ipc.publicar_estado(codigo, confianza)


class Heuristica:
    """Decide por diferencia temporal de luminancia/color del frame.

    Con numpy trabaja sobre una submuestra 45x80x3 (int16) y calcula:
      * dif  = media de |lum_t - lum_{t-1}|  (0..255)
      * frac = fraccion de pixeles con salto > 12
      * contraste = desviacion estandar de la luminancia
    Score = 0.55*min(dif/10,1) + 0.45*min(frac/0.05,1), comparado contra una
    linea base EMA (actividad "normal" de la escena) para que una escena con
    movimiento constante no se reporte como combate para siempre.

    Sin numpy muestrea bytes del frame cada 53 posiciones (proxy de
    luminancia); la calibracion es aproximada y se documenta como limitacion.
    """

    def __init__(self, paso: int = PASO_MUESTREO, alfa: float = ALFA_BASE) -> None:
        self.paso = max(2, int(paso))
        self.alfa = _limitar(float(alfa), 0.005, 0.5)
        self._huella = None
        self._huella_bytes: bytes | None = None
        self.base = 0.0
        self._vistas = 0
        self.ultimas: dict = {}

    # -- analisis con numpy -------------------------------------------------
    def _analizar_numpy(self, datos) -> dict:
        if isinstance(datos, np.ndarray):
            plano = datos
        else:
            plano = np.frombuffer(datos, dtype=np.uint8, count=FRAME_BYTES)
        img = plano[: FRAME_BYTES].reshape(ALTO, ANCHO, CANALES)
        muestra = img[:: self.paso, :: self.paso, :].astype(np.int16)
        lum = (
            0.114 * muestra[..., 0].astype(np.float32)
            + 0.587 * muestra[..., 1].astype(np.float32)
            + 0.299 * muestra[..., 2].astype(np.float32)
        )
        previo = self._huella
        if previo is None or getattr(previo, "shape", None) != lum.shape:
            dif, frac = 0.0, 0.0
        else:
            delta = np.abs(lum - previo)
            dif = float(delta.mean())
            frac = float((delta > 12.0).mean())
        self._huella = lum
        self._huella_bytes = None
        return {
            "dif": dif,
            "frac": frac,
            "luminancia": float(lum.mean()),
            "contraste": float(lum.std()),
        }

    # -- analisis sin numpy -------------------------------------------------
    def _analizar_puro(self, datos) -> dict:
        mv = datos if isinstance(datos, memoryview) else memoryview(datos)
        muestras = bytes(mv[:FRAME_BYTES:53])
        previo = self._huella_bytes
        suma = 0
        cambios = 0
        n = len(muestras)
        if previo is not None and len(previo) == n:
            for a, b in zip(muestras, previo):
                d = a - b if a >= b else b - a
                suma += d
                if d > 12:
                    cambios += 1
            dif = suma / n if n else 0.0
            frac = cambios / n if n else 0.0
        else:
            dif, frac = 0.0, 0.0
        self._huella_bytes = muestras
        self._huella = None
        media = (sum(muestras) / n) if n else 0.0
        return {"dif": dif, "frac": frac, "luminancia": media, "contraste": 0.0}

    def analizar(self, datos) -> dict:
        car = self._analizar_numpy(datos) if _HAS_NUMPY else self._analizar_puro(datos)
        score = 0.55 * min(car["dif"] / 10.0, 1.0) + 0.45 * min(car["frac"] / 0.05, 1.0)
        self._vistas += 1
        if self._vistas == 1:
            self.base = score
        else:
            self.base = (1.0 - self.alfa) * self.base + self.alfa * score
        car["score"] = score
        car["base"] = self.base
        self.ultimas = car
        return car

    def decidir(self, car: dict) -> tuple[str, str, float]:
        score = car.get("score", 0.0)
        base = car.get("base", 0.0)
        umbral_combate = max(UMBRAL_COMBATE, base * 1.6)
        umbral_exploracion = max(UMBRAL_EXPLORACION, base * 1.15)
        if car.get("luminancia", 255.0) < 4.0 and score < 0.02:
            return ("pausa", "pantalla_negra", 0.30)
        if score >= umbral_combate:
            conf = 0.45 + 0.55 * min(1.0, (score - umbral_combate) / max(0.05, 1.0 - umbral_combate))
            return ("combate", "movimiento_intenso", _limitar(conf, 0.0, 0.99))
        if score >= umbral_exploracion:
            conf = 0.35 + 0.45 * min(1.0, score / max(umbral_combate, 0.05))
            return ("exploracion", "movimiento_moderado", _limitar(conf, 0.0, 0.95))
        return ("pausa", "escena_estatica", _limitar(0.60 + score, 0.0, 0.90))


class GameCortexNPU:
    """Corteza estrategica: hilo propio, shm, backends y decision con histeresis."""

    def __init__(
        self,
        *,
        intervalo_s: float = 1.5,
        backend: str = "auto",
        endpoint: str = "http://127.0.0.1:8000",
        modelo: str = "matick-gemma-4-e2b",
        shm_prefix: str = "matick_300hz",
    ) -> None:
        self.intervalo_s = _limitar(float(intervalo_s), 0.5, 2.0)
        self.backend_solicitado = str(backend or "auto").strip().lower()
        self.endpoint = str(endpoint).rstrip("/")
        self.modelo = modelo
        self.ruta_endpoint = os.environ.get("MATICK_CORTEX_ENDPOINT_PATH", RUTA_ENDPOINT)
        self.modelos_npu = Path(os.environ.get("MATICK_CORTEX_MODELOS", str(RUTA_MODELOS_NPU)))
        self.modelo_ov = os.environ.get("MATICK_CORTEX_OV_MODEL", "")

        self.ipc = Ipc300Hz(shm_prefix)
        self.heuristica = Heuristica()

        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()
        self._cerrojo = threading.Lock()
        self._ciclo_lock = threading.Lock()

        self._backend_activo = "heuristico"
        self._motivo_backend = ""
        self._fallos_consecutivos = 0
        self._fallos_totales = 0
        self._ov_compilado = None
        self._ov_dispositivo = ""
        self._ov_modelo = ""
        self._ov_tipo = ""  # "imagen" | "vector" | ""
        self._ov_hw: tuple[int, int] = (0, 0)

        self._ultimo_frame = None
        self._ultima_decision = {"estado": "pausa", "motivo": "inicio", "confianza": 0.0}
        self._estado_publicado_nombre = "pausa"
        self._proxima_cambio_ts = 0.0
        self._propuesta_previa = ""
        self._confirmaciones = 0

        self._ultimo_seq = -1
        self._ultimo_seq_ts = _ahora()
        self._vigilancia = False
        self._motivo_vigilancia = ""
        self._ipc_ok = False
        self.frames_leidos = 0
        self.decisiones = 0
        self.decisiones_modelo = 0
        self.vigilancias = 0
        self.ms_acumulados = 0.0
        self._inicio_ts = _ahora()
        self.historial: deque = deque(maxlen=512)
        self.total_registradas = 0

    # -- backend: endpoint --------------------------------------------------
    def _endpoint_vivo(self, timeout: float = 0.35) -> bool:
        try:
            host_puerto = self.endpoint.split("://", 1)[-1].split("/", 1)[0]
            host, _, puerto = host_puerto.partition(":")
            with socket.create_connection((host or "127.0.0.1", int(puerto or 8000)), timeout=timeout):
                return True
        except Exception:
            return False

    def _consultar_endpoint(self, car: dict) -> tuple[str, str, float]:
        """Pregunta al modelo local; degrada con excepcion o timeout de 1.5 s."""
        prompt = (
            "Eres la corteza estrategica de un agente de videojuego. "
            "Con estos numeros del frame (0=pausa,1=exploracion,2=combate): "
            f"movimiento={car.get('dif', 0.0):.2f} fraccion={car.get('frac', 0.0):.3f} "
            f"luminancia={car.get('luminancia', 0.0):.1f} contraste={car.get('contraste', 0.0):.1f}. "
            "Responde solo una palabra: pausa, exploracion o combate."
        )
        payload = {
            "model": self.modelo,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 8,
            "stream": False,
        }
        datos = json.dumps(payload).encode("utf-8")
        cabeceras = {"Content-Type": "application/json"}
        clave = os.environ.get("MATICK_LOCAL_API_KEY") or os.environ.get("MATICK_API_KEY")
        if clave:
            cabeceras["Authorization"] = f"Bearer {clave}"
        url = f"{self.endpoint}{self.ruta_endpoint}"
        if _HAS_REQUESTS:
            resp = _requests.post(url, json=payload, headers=cabeceras, timeout=1.5)
            resp.raise_for_status()
            cuerpo = resp.json()
        else:
            peticion = _urllib_request.Request(url, data=datos, headers=cabeceras, method="POST")
            with _urllib_request.urlopen(peticion, timeout=1.5) as respuesta:
                cuerpo = json.loads(respuesta.read().decode("utf-8", "replace"))
        texto = ""
        if isinstance(cuerpo, dict):
            elecciones = cuerpo.get("choices") or []
            if elecciones:
                texto = str((elecciones[0].get("message") or {}).get("content") or "")
            texto = texto or str(cuerpo.get("estado") or cuerpo.get("respuesta") or "")
        palabra = texto.strip().lower().split()[0] if texto.strip() else ""
        palabra = "".join(ch for ch in palabra if ch.isalpha())
        if palabra in ESTADOS:
            return (palabra, "endpoint_local", 0.70)
        return ("pausa", "endpoint_sin_lectura", 0.20)

    # -- backend: openvino --------------------------------------------------
    def _candidatos_ov(self) -> list[Path]:
        rutas: list[Path] = []
        if self.modelo_ov:
            p = Path(self.modelo_ov)
            rutas.append(p if p.is_dir() else p.parent)
        if self.modelos_npu.is_dir():
            for sub in sorted(self.modelos_npu.iterdir()):
                if sub.is_dir() and (sub / "openvino_model.xml").exists():
                    rutas.append(sub)
        unicas: list[Path] = []
        for r in rutas:
            if r not in unicas and (r / "openvino_model.xml").exists():
                unicas.append(r)
        return unicas

    def _iniciar_openvino(self) -> bool:
        """Compila el primer modelo compatible en NPU -> AUTO -> CPU."""
        if not _HAS_OPENVINO:
            self._motivo_backend = "openvino_no_instalado"
            return False
        candidatos = self._candidatos_ov()
        if not candidatos:
            self._motivo_backend = "openvino_sin_modelos"
            return False
        nucleo = ov.Core()
        try:
            p_hilos = int(os.environ.get("OV_CPU_INFERENCE_NUM_THREADS") or os.environ.get("OMP_NUM_THREADS") or "6")
            nucleo.set_property("CPU", {
                "SCHEDULING_CORE_TYPE": os.environ.get("OV_CPU_SCHEDULING_CORE_TYPE", "PCORE_ONLY"),
                "INFERENCE_NUM_THREADS": max(1, p_hilos),
                "ENABLE_CPU_PINNING": os.environ.get("OV_CPU_ENABLE_CPU_PINNING", "YES"),
                "ENABLE_HYPER_THREADING": "NO",
                "PERFORMANCE_HINT": "LATENCY",
                "CPU_RUNTIME_CACHE_CAPACITY": 2048,
            })
        except Exception:  # noqa: BLE001
            pass
        for carpeta in candidatos:
            try:
                red = nucleo.read_model(str(carpeta / "openvino_model.xml"))
            except Exception as exc:
                log.warning("modelo OV ilegible %s: %s", carpeta.name, exc)
                continue
            entradas = list(red.inputs)
            if not entradas:
                continue
            forma = list(entradas[0].shape)
            rango = len([d for d in forma if d is not None and int(d) > 0])
            tipo_entrada = str(entradas[0].get_element_type())
            tipo = ""
            if rango == 4:
                tipo = "imagen"
            elif rango == 2:
                # Modelos de decision genericos: se alimenta el vector de rasgos.
                ancho_entrada = forma[-1]
                if isinstance(ancho_entrada, int) and 4 <= ancho_entrada <= 128:
                    tipo = "vector"
            if not tipo:
                log.info("modelo OV %s sin entrada de imagen/vector util", carpeta.name)
                continue
            for dispositivo in ("NPU", "AUTO", "CPU"):
                try:
                    compilado = nucleo.compile_model(red, dispositivo)
                except Exception as exc:
                    log.info("OV %s no compila en %s: %s", carpeta.name, dispositivo, exc)
                    continue
                self._ov_compilado = compilado
                self._ov_dispositivo = dispositivo
                self._ov_modelo = carpeta.name
                self._ov_tipo = tipo
                self._ov_tipo_dato = tipo_entrada
                if tipo == "imagen":
                    alto, ancho = forma[-2], forma[-1]
                    self._ov_hw = (int(ancho) if isinstance(ancho, int) else 0,
                                   int(alto) if isinstance(alto, int) else 0)
                self._motivo_backend = f"openvino_{dispositivo.lower()}_{carpeta.name}"
                log.info("OpenVINO listo: %s en %s (%s)", carpeta.name, dispositivo, tipo)
                return True
        self._motivo_backend = "openvino_sin_modelo_compatible"
        return False

    def _inferir_openvino(self, frame, car: dict) -> tuple[str, str, float]:
        compilado = self._ov_compilado
        if compilado is None:
            raise RuntimeError("modelo OV no compilado")
        if self._ov_tipo == "imagen":
            banda = list(compilado.inputs[0].shape)
            _, canales_m, alto_m, ancho_m = banda[0], banda[1], banda[2], banda[3]
            alto_m = int(alto_m) if isinstance(alto_m, int) and alto_m > 0 else ALTO
            ancho_m = int(ancho_m) if isinstance(ancho_m, int) and ancho_m > 0 else ANCHO
            if _HAS_CV2:
                img = cv2.resize(np.asarray(frame, dtype=np.uint8).reshape(ALTO, ANCHO, CANALES),
                                 (ancho_m, alto_m))
                tensor = img
            else:
                base = np.frombuffer(frame, dtype=np.uint8, count=FRAME_BYTES).reshape(ALTO, ANCHO, CANALES)
                filas = (np.arange(alto_m) * ALTO) // alto_m
                cols = (np.arange(ancho_m) * ANCHO) // ancho_m
                tensor = base[filas][:, cols]
                canales_m = int(canales_m)
                if canales_m == 1:
                    tensor = tensor.mean(axis=2, keepdims=True)
            tensor = np.transpose(tensor, (2, 0, 1))[None, ...].astype(np.float32) / 255.0
            if "f16" in str(compilado.inputs[0].get_element_type()):
                tensor = tensor.astype(np.float16)
            salida = compilado([tensor])[compilado.outputs[0]]
        else:
            # Vector de rasgos normalizado en 8 dimensiones (padded al ancho del modelo).
            ancho_entrada = int(compilado.inputs[0].shape[-1])
            vec = np.array(
                [
                    car.get("score", 0.0),
                    min(1.0, car.get("dif", 0.0) / 64.0),
                    min(1.0, car.get("frac", 0.0)),
                    min(1.0, car.get("luminancia", 0.0) / 255.0),
                    min(1.0, car.get("contraste", 0.0) / 128.0),
                    min(1.0, car.get("base", 0.0) * 4.0),
                    0.0,
                    0.0,
                ],
                dtype=np.float32,
            )
            completo = np.zeros((1, ancho_entrada), dtype=np.float32)
            n = min(ancho_entrada, vec.size)
            completo[0, :n] = vec[:n]
            salida = compilado([completo])[compilado.outputs[0]]
        plano = np.asarray(salida, dtype=np.float32).reshape(-1)
        if plano.size >= 3:
            logits = plano[:3]
            logits = logits - logits.max()
            exp = np.exp(logits)
            prob = exp / exp.sum()
            orden = int(np.argmax(prob))
            return (ESTADOS_INV[orden], f"openvino_{self._ov_dispositivo.lower()}", float(prob[orden]))
        if plano.size == 1:
            valor = float(_limitar(plano[0], 0.0, 1.0))
            if valor >= 0.66:
                return ("combate", "openvino_valor", valor)
            if valor >= 0.33:
                return ("exploracion", "openvino_valor", valor)
            return ("pausa", "openvino_valor", 1.0 - valor)
        return ("pausa", "openvino_salida_no_interpretable", 0.2)

    # -- resolucion de backend ---------------------------------------------
    def _resolver_backend(self) -> None:
        pedido = self.backend_solicitado
        if pedido == "openvino":
            if self._iniciar_openvino():
                self._backend_activo = "openvino"
                return
            log.warning("backend openvino no disponible (%s); uso heuristico", self._motivo_backend)
            self._backend_activo = "heuristico"
            return
        if pedido == "endpoint":
            if self._endpoint_vivo():
                self._backend_activo = "endpoint"
                self._motivo_backend = "endpoint_local"
                return
            self._motivo_backend = "endpoint_inalcanzable"
            log.warning("endpoint %s inalcanzable; uso heuristico", self.endpoint)
            self._backend_activo = "heuristico"
            return
        if pedido == "heuristico":
            self._backend_activo = "heuristico"
            self._motivo_backend = "heuristico"
            return
        # auto: openvino -> endpoint vivo -> heuristico
        if self._iniciar_openvino():
            self._backend_activo = "openvino"
            return
        if self._endpoint_vivo():
            self._backend_activo = "endpoint"
            self._motivo_backend = "endpoint_local"
            return
        self._backend_activo = "heuristico"
        self._motivo_backend = self._motivo_backend or "auto_heuristico"

    def _pasar_a_heuristico(self, motivo: str) -> None:
        if self._backend_activo != "heuristico":
            log.warning("degradando a heuristico: %s", motivo)
        self._backend_activo = "heuristico"
        self._motivo_backend = motivo

    # -- decision -----------------------------------------------------------
    def _aplicar_histeresis(self, estado: str, motivo: str, confianza: float) -> dict:
        """Confirma un cambio solo tras N propuestas iguales y respeta el cooldown."""
        ahora = _ahora()
        with self._cerrojo:
            if estado == self._estado_publicado_nombre:
                self._propuesta_previa = ""
                self._confirmaciones = 0
                resultado = {"estado": estado, "motivo": motivo, "confianza": round(float(confianza), 3)}
            else:
                if estado == self._propuesta_previa:
                    self._confirmaciones += 1
                else:
                    self._propuesta_previa = estado
                    self._confirmaciones = 1
                if self._confirmaciones >= CONFIRMACIONES and ahora >= self._proxima_cambio_ts:
                    self._estado_publicado_nombre = estado
                    self._proxima_cambio_ts = ahora + COOLDOWN_S
                    self._propuesta_previa = ""
                    self._confirmaciones = 0
                    resultado = {"estado": estado, "motivo": f"{motivo}+confirmado", "confianza": round(float(confianza), 3)}
                else:
                    resultado = {
                        "estado": self._estado_publicado_nombre,
                        "motivo": f"{motivo}_en_espera",
                        "confianza": round(float(confianza), 3),
                    }
            self._ultima_decision = resultado
            self.decisiones += 1
            self._registrar(resultado)
            return resultado

    def decidir(self, frame) -> dict:
        """Decide el estado macro; devuelve {"estado","motivo","confianza"}."""
        if frame is None:
            frame = self._ultimo_frame
        if frame is None:
            self.decisiones += 1
            resultado = {"estado": self._estado_publicado_nombre, "motivo": "sin_frame", "confianza": 0.0}
            self._ultima_decision = resultado
            self._registrar(resultado)
            return resultado

        self._ultimo_frame = frame
        car = self.heuristica.analizar(frame)
        estado, motivo, confianza = self.heuristica.decidir(car)

        if self._backend_activo == "openvino" and self._ov_compilado is not None:
            try:
                estado, motivo, confianza = self._inferir_openvino(frame, car)
                self._fallos_consecutivos = 0
            except Exception as exc:
                self._fallos_consecutivos += 1
                self._fallos_totales += 1
                log.warning("inferencia OV fallo (%s/%s): %s", self._fallos_consecutivos, 3, exc)
                if self._fallos_consecutivos >= 3:
                    self._pasar_a_heuristico("openvino_fallos")
        elif self._backend_activo == "endpoint":
            try:
                estado, motivo, confianza = self._consultar_endpoint(car)
                self._fallos_consecutivos = 0
            except Exception as exc:
                self._fallos_consecutivos += 1
                self._fallos_totales += 1
                log.warning("endpoint fallo (%s/%s): %s", self._fallos_consecutivos, 3, exc)
                if self._fallos_consecutivos >= 3:
                    self._pasar_a_heuristico("endpoint_fallos")
        return self._aplicar_histeresis(estado, motivo, confianza)

    def _registrar(self, decision: dict) -> None:
        """Guarda la decision con su reloj para el CLI."""
        self.historial.append((_ahora() - self._inicio_ts, dict(decision)))
        self.total_registradas += 1

    def sincronizar_estado(self, decision: dict | None = None) -> bool:
        """Publica en shm solo si el estado efectivo cambio."""
        decision = decision or self._ultima_decision
        return sincronizar_estado(self.ipc, decision.get("estado", "pausa"), decision.get("confianza", 0.0))

    # -- bucle --------------------------------------------------------------
    def _leer_cerebelo(self) -> dict:
        """Lectura no bloqueante de telemetria + frame; detecta seq estancado."""
        tel = self.ipc.leer_telemetria()
        cabecera, datos = self.ipc.leer_frame()
        estado_cerebelo = int(tel[TEL_ESTADO]) if len(tel) > TEL_ESTADO else 0
        seq_tel = int(tel[TEL_SEQ]) if len(tel) > TEL_SEQ else 0
        seq_cab = int(cabecera[3]) if cabecera else 0
        seq = max(seq_tel, seq_cab)
        ahora = _ahora()
        nuevo = seq != self._ultimo_seq
        if nuevo:
            self._ultimo_seq = seq
            self._ultimo_seq_ts = ahora
            if datos is not None:
                self.frames_leidos += 1
        return {
            "telemetria": tel,
            "cabecera": cabecera,
            "datos": datos,
            "estado_cerebelo": estado_cerebelo,
            "seq": seq,
            "edad_seq_s": ahora - self._ultimo_seq_ts,
        }

    def _ciclo(self) -> dict | None:
        lectura = self._leer_cerebelo()
        inicio = time.perf_counter()

        if not self.ipc.disponible:
            self._vigilancia = True
            self._motivo_vigilancia = "sin_shm"
            self.vigilancias += 1
            self.decisiones += 1
            decision = {
                "estado": self._estado_publicado_nombre,
                "motivo": "vigilancia_sin_shm",
                "confianza": 0.0,
            }
            self._ultima_decision = decision
            self._registrar(decision)
            return decision

        estancado = lectura["edad_seq_s"] > ESTANCADO_S
        if lectura["estado_cerebelo"] == ESTADOS["pausa"]:
            self._vigilancia = True
            self._motivo_vigilancia = "cerebelo_pausa"
        elif estancado:
            self._vigilancia = True
            self._motivo_vigilancia = "sin_frames_nuevos"
        else:
            self._vigilancia = False
            self._motivo_vigilancia = ""

        if self._vigilancia:
            # Sin modelo y sin CPU: se mantiene el ultimo estado conocido.
            self.vigilancias += 1
            self.decisiones += 1
            decision = {
                "estado": self._estado_publicado_nombre,
                "motivo": f"vigilancia_{self._motivo_vigilancia}",
                "confianza": 0.0,
            }
            self._ultima_decision = decision
            self._registrar(decision)
            return self._publicar(decision)

        decision = self.decidir(lectura["datos"])
        self.decisiones_modelo += 1
        self.ms_acumulados += (time.perf_counter() - inicio) * 1000.0
        return self._publicar(decision)

    def _publicar(self, decision: dict) -> dict:
        if self.ipc.disponible:
            self.sincronizar_estado(decision)
        return decision

    def _bucle(self) -> None:
        log.info("corteza iniciada: backend=%s intervalo=%.2fs", self._backend_activo, self.intervalo_s)
        while not self._parar.is_set():
            inicio = time.perf_counter()
            try:
                self._ciclo()
            except Exception:
                log.exception("ciclo de la corteza fallo")
            gastado = time.perf_counter() - inicio
            espera = self.intervalo_s - gastado
            if self._vigilancia:
                # Sleep adaptativo en vigilancia: no se sondea mas rapido de 3 s.
                espera = max(espera, min(3.0, self.intervalo_s * 2.0))
            if espera < 0.05:
                espera = 0.05
            self._parar.wait(espera)

    # -- API publica ---------------------------------------------------------
    def start(self) -> None:
        if self._hilo is not None and self._hilo.is_alive():
            return
        if not self.ipc.abrir():
            log.warning("shm incompleta: la corteza correra en vigilancia sin IPC")
        self._ipc_ok = bool(self.ipc.disponible)
        self._resolver_backend()
        self._parar.clear()
        self._hilo = threading.Thread(target=self._bucle, name="matick-cortex-npu", daemon=True)
        self._hilo.start()

    def stop(self) -> None:
        self._parar.set()
        hilo = self._hilo
        if hilo is not None and hilo.is_alive():
            hilo.join(timeout=3.0)
        self._hilo = None
        # Libera vistas sobre la mmap antes de cerrarla (Windows lanza BufferError).
        self._ultimo_frame = None
        self.heuristica._huella = None
        self.heuristica._huella_bytes = None
        self.ipc.cerrar()

    def ultimo_estado(self) -> str:
        return self._estado_publicado_nombre

    def estado(self) -> dict:
        media = (self.ms_acumulados / self.decisiones_modelo) if self.decisiones_modelo else 0.0
        return {
            "backend": self._backend_activo,
            "backend_solicitado": self.backend_solicitado,
            "motivo_backend": self._motivo_backend,
            "openvino_dispositivo": self._ov_dispositivo,
            "openvino_modelo": self._ov_modelo,
            "openvino_tipo": self._ov_tipo,
            "has_numpy": _HAS_NUMPY,
            "has_openvino": _HAS_OPENVINO,
            "has_requests": _HAS_REQUESTS,
            "has_cv2": _HAS_CV2,
            "decisiones": self.decisiones,
            "decisiones_modelo": self.decisiones_modelo,
            "vigilancias": self.vigilancias,
            "frames_leidos": self.frames_leidos,
            "ms_medio": round(media, 3),
            "ultimo_estado": self._estado_publicado_nombre,
            "ultima_decision": dict(self._ultima_decision),
            "vigilancia": self._vigilancia,
            "motivo_vigilancia": self._motivo_vigilancia,
            "seq": self._ultimo_seq,
            "ipc": {
                "estado": self.ipc.nombre_estado,
                "telemetria": self.ipc.nombre_telemetria,
                "frame": self.ipc.nombre_frame,
                "disponible": self._ipc_ok,
                "errores": self.ipc.errores,
            },
            "fallos_backend": self._fallos_totales,
            "uptime_s": round(_ahora() - self._inicio_ts, 2),
        }

    def __enter__(self) -> "GameCortexNPU":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="game_cortex_npu",
        description="Corteza estrategica 300 Hz (lee shm del Cerebelo, publica estado).",
    )
    parser.add_argument("--seconds", type=float, default=5.0, help="duracion de la corrida en segundos")
    parser.add_argument("--backend", default="auto", choices=["auto", "openvino", "endpoint", "heuristico"])
    parser.add_argument("--intervalo", type=float, default=1.0, help="intervalo entre decisiones (s)")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000")
    parser.add_argument("--modelo", default="matick-gemma-4-e2b")
    parser.add_argument("--shm-prefix", default="matick_300hz")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--json", action="store_true", help="resumen final en JSON")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    segundos = args.seconds if args.seconds and args.seconds > 0 else 5.0
    corteza = GameCortexNPU(
        intervalo_s=args.intervalo,
        backend=args.backend,
        endpoint=args.endpoint,
        modelo=args.modelo,
        shm_prefix=args.shm_prefix,
    )
    inicio = time.monotonic()
    conteo = {"pausa": 0, "exploracion": 0, "combate": 0}
    corrida = 0
    vistas = 0
    try:
        corteza.start()
        while True:
            transcurrido = time.monotonic() - inicio
            if transcurrido >= segundos:
                break
            time.sleep(min(corteza.intervalo_s, max(0.05, segundos - transcurrido)))
            # Una linea por decision real, sin repetir la ultima en cada vuelta.
            recientes = list(corteza.historial)
            primera = corteza.total_registradas - len(recientes)
            for indice in range(max(vistas - primera, 0), len(recientes)):
                t_decision, decision = recientes[indice]
                vistas = primera + indice + 1
                corrida += 1
                conteo[decision.get("estado", "pausa")] = conteo.get(decision.get("estado", "pausa"), 0) + 1
                if not args.json:
                    print(
                        f"{corrida:03d} t={t_decision:5.2f}s "
                        f"estado={decision['estado']:<11} motivo={decision['motivo']:<28} "
                        f"conf={decision['confianza']:.2f} backend={corteza._backend_activo:<10} "
                        f"seq={corteza._ultimo_seq:<5} shm_ok={corteza._ipc_ok}"
                    )
    except KeyboardInterrupt:
        pass
    finally:
        corteza.stop()

    resumen = corteza.estado()
    resumen.update(
        {
            "corrida_s": round(time.monotonic() - inicio, 2),
            "decisiones_impresas": corrida,
            "conteo": conteo,
        }
    )
    if args.json:
        print(json.dumps(resumen, indent=2, ensure_ascii=False))
    else:
        print(
            f"resumen: decisiones={resumen['decisiones']} backend={resumen['backend']} "
            f"ms_medio={resumen['ms_medio']:.2f} conteo={conteo} "
            f"vigilancias={resumen['vigilancias']} frames_leidos={resumen['frames_leidos']} "
            f"seq={resumen['seq']} numpy={resumen['has_numpy']} openvino={resumen['has_openvino']} "
            f"requests={resumen['has_requests']} ipc={resumen['ipc']['disponible']}"
        )
        if resumen["motivo_backend"]:
            print(f"backend_motivo: {resumen['motivo_backend']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
