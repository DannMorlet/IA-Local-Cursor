# -*- coding: utf-8 -*-
"""Cerebelo 300 Hz: captura DXGI -> ROI CUDA -> inferencia -> control.

Cadena completa del contrato v1 (CONTRATO_300HZ_SPEC.md):

    bettercam (video_mode, 300 fps) -> ROI 320x320 en origen
    -> tensor CUDA FP16 (pinned + stream dedicado)
    -> TensorRT (.engine) | YOLO PyTorch CUDA FP16 | none
    -> vgamepad + SendInput (dry_run=True por defecto)
    -> telemetria por etapa + shm (estado/telemetria/frame)

Reglas duras:
  * ``dry_run=True``: nunca se envia input real; solo se construye la
    estructura INPUT y se mide su costo.
  * Ningun backend es dependencia dura: ``torch``, ``bettercam``,
    ``vgamepad``, ``tensorrt``, ``pynvml`` van con bandera ``_HAS_*``.
  * Sin red: si no hay pesos locales en ``C:/IA/Matick Studio LM/modelos``
    ni en el cwd del venv, se degrada a ``none`` sin esperar descargas.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import io
import json
import logging
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

__all__ = ["Vision300HzEngine", "main"]

LOG = logging.getLogger("matick.vision300")
LOG.addHandler(logging.NullHandler())

# ---------------------------------------------------------------------------
# Dependencias opcionales (el modulo debe importar sin torch, p.ej. en el
# Python 3.12.10 de la app de escritorio).
# ---------------------------------------------------------------------------
try:  # pragma: no cover - depende del venv
    import torch
    _HAS_TORCH = True
except Exception:  # noqa: BLE001
    torch = None  # type: ignore[assignment]
    _HAS_TORCH = False

try:  # pragma: no cover
    import bettercam
    _HAS_BETTERCAM = True
except Exception:  # noqa: BLE001
    bettercam = None  # type: ignore[assignment]
    _HAS_BETTERCAM = False

try:  # pragma: no cover
    import vgamepad as _vg
    _HAS_VGAMEPAD = True
except Exception:  # noqa: BLE001
    _vg = None  # type: ignore[assignment]
    _HAS_VGAMEPAD = False

try:  # pragma: no cover
    import psutil
    _HAS_PSUTIL = True
except Exception:  # noqa: BLE001
    psutil = None  # type: ignore[assignment]
    _HAS_PSUTIL = False

try:  # pragma: no cover
    import pynvml  # nvidia-ml-py (jamas py3nvml)
    _HAS_PYNVML = True
except Exception:  # noqa: BLE001
    pynvml = None  # type: ignore[assignment]
    _HAS_PYNVML = False

try:  # pragma: no cover
    import cv2
    _HAS_CV2 = True
except Exception:  # noqa: BLE001
    cv2 = None  # type: ignore[assignment]
    _HAS_CV2 = False

try:  # pragma: no cover
    import tensorrt as _trt
    _HAS_TRT = True
except Exception:  # noqa: BLE001
    _trt = None  # type: ignore[assignment]
    _HAS_TRT = False

try:  # pragma: no cover
    import pycuda.driver as _cuda_driver
    _HAS_PYCUDA = True
except Exception:  # noqa: BLE001
    _cuda_driver = None  # type: ignore[assignment]
    _HAS_PYCUDA = False

try:  # pragma: no cover
    from multiprocessing import shared_memory as _shm_mod
    _HAS_SHM = True
except Exception:  # noqa: BLE001
    _shm_mod = None  # type: ignore[assignment]
    _HAS_SHM = False

_F = torch.nn.functional if _HAS_TORCH else None

# ---------------------------------------------------------------------------
# Contrato IPC (duplicado literal; la Corteza no importa este modulo).
# ---------------------------------------------------------------------------
SHM_ESTADO = "matick_300hz_estado"       # np.int32[4]
SHM_TELEMETRIA = "matick_300hz_telemetria"  # np.float64[16]
SHM_FRAME = "matick_300hz_frame"         # uint8[640*360*3] + int32[8]
SHM_ESTADO_N = 4
SHM_TELEM_N = 16
SHM_FRAME_W = 640
SHM_FRAME_H = 360
SHM_FRAME_C = 3
SHM_FRAME_HDR = 8
SHM_FRAME_BYTES = SHM_FRAME_HDR * 4 + SHM_FRAME_W * SHM_FRAME_H * SHM_FRAME_C

# ---------------------------------------------------------------------------
# Constantes del motor
# ---------------------------------------------------------------------------
ESTADOS = {"pausa": 0, "exploracion": 1, "combate": 2}
_NOMBRE_POR_CODIGO = {v: k for k, v in ESTADOS.items()}
PERFILES = ("combate", "exploracion", "pausa")
PRESUPUESTO_MS = 1000.0 / 300.0          # 3.33 ms por cuadro
PAUSA_S = 0.1                            # 10 Hz cuando estado == pausa
ROI_DEFECTO = 320
PAD_LETTERBOX = 114.0 / 255.0

CLAVES_TELEMETRIA = (
    "t_captura_ms", "t_roi_ms", "t_inferencia_ms", "t_input_ms", "total_ms",
    "fps_reales", "frames", "dropped", "estado", "perfil", "backend_captura",
    "backend_inferencia", "vram_mb", "ram_mb", "ts", "dry_run",
)

DIR_MODELOS = Path(r"C:\IA\Matick Studio LM\modelos")
DIR_PAQUETE = Path(__file__).resolve().parent
_PESOS_PREFERIDOS = ("yolo11n.pt", "yolov8n.pt", "yolo11s.pt", "yolov8s.pt")

# ---------------------------------------------------------------------------
# SendInput (ctypes): estructura INPUT completa, teclado + mouse relativo.
# ---------------------------------------------------------------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_SCANCODE = 0x0008

VK = {
    "w": 0x57, "a": 0x41, "s": 0x53, "d": 0x44, "e": 0x45, "f": 0x46,
    "r": 0x52, "q": 0x51, "space": 0x20, "shift": 0x10, "ctrl": 0x11,
    "tab": 0x09, "esc": 0x1B, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
}

_HAS_SENDINPUT = False
_user32 = None
INPUT = None
try:  # pragma: no cover - solo Windows
    from ctypes import wintypes as _w

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", _w.WORD), ("wScan", _w.WORD), ("dwFlags", _w.DWORD),
            ("time", _w.DWORD), ("dwExtraInfo", ctypes.c_size_t),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", _w.LONG), ("dy", _w.LONG), ("mouseData", _w.DWORD),
            ("dwFlags", _w.DWORD), ("time", _w.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", _w.DWORD), ("wParamL", _w.WORD), ("wParamH", _w.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):  # type: ignore[no-redef]
        _anonymous_ = ("u",)
        _fields_ = [("type", _w.DWORD), ("u", _INPUTUNION)]

    if ctypes.sizeof(INPUT) not in (28, 40):  # x86 / x64
        raise RuntimeError(f"INPUT inesperado: {ctypes.sizeof(INPUT)} bytes")

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (
        ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int,
    )
    _user32.SendInput.restype = ctypes.c_uint
    _HAS_SENDINPUT = True
except Exception:  # noqa: BLE001
    _HAS_SENDINPUT = False


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def _sin_stdout():
    """Silencia prints internos de bettercam (FPS de cierre, avisos de singleton)."""
    with contextlib.redirect_stdout(io.StringIO()):
        yield


def _ahora_ms() -> int:
    return int(time.time() * 1000)


def _percentil(valores: Sequence[float], q: float) -> float:
    """Percentil por rango mas cercano; sin dependencias."""
    if not valores:
        return 0.0
    v = sorted(float(x) for x in valores)
    k = int(round((q / 100.0) * (len(v) - 1)))
    return v[max(0, min(len(v) - 1, k))]


def _redimensionar(frame: "np.ndarray", ancho: int, alto: int) -> "np.ndarray":
    """Resize numpy con cv2 si esta; si no, vecino mas cercano por indices."""
    if _HAS_CV2:
        return cv2.resize(frame, (int(ancho), int(alto)), interpolation=cv2.INTER_AREA)
    h, w = frame.shape[:2]
    iy = (np.arange(alto) * h // max(1, alto)).clip(0, h - 1)
    ix = (np.arange(ancho) * w // max(1, ancho)).clip(0, w - 1)
    return frame[iy][:, ix]


def _roi_centrada(ancho: int, alto: int, lado: int) -> tuple[int, int, int, int]:
    lado = int(max(16, min(lado, ancho, alto)))
    x0 = max(0, (ancho - lado) // 2)
    y0 = max(0, (alto - lado) // 2)
    return (x0, y0, x0 + lado, y0 + lado)


def _telemetria_vacia() -> dict:
    t = {k: 0.0 for k in CLAVES_TELEMETRIA}
    t.update({
        "frames": 0.0, "dropped": 0.0, "estado": "combate", "perfil": "combate",
        "backend_captura": "null", "backend_inferencia": "none",
        "ts": 0.0, "dry_run": True,
    })
    return t


# ---------------------------------------------------------------------------
# Captura: bettercam video_mode -> grab() -> patron sintetico
# ---------------------------------------------------------------------------
class _Captura:
    """Hilo DXGI. Publica el ultimo frame; el consumidor nunca se bloquea.

    Modos (en orden de intento):
      ``bettercam_video``: ``camera.start(region=..., target_fps=..., video_mode=True)``
      ``bettercam_grab`` : ``camera.grab(region)`` dentro del hilo
      ``null``           : patron sintetico (el benchmark nunca muere)
    """

    def __init__(self, *, monitor_index: int = 0, roi_size: int = ROI_DEFECTO,
                 target_fps: int = 300) -> None:
        self._monitor = int(monitor_index)
        self._lado = int(roi_size)
        self._fps = int(max(30, target_fps))
        self._cam = None
        self._region: Optional[tuple[int, int, int, int]] = None
        self.modo = "null"
        self._hilo: Optional[threading.Thread] = None
        self._parar = threading.Event()
        self._cond = threading.Condition()
        self._frame: Optional[np.ndarray] = None
        self._seq = 0
        self._consumido = 0
        self.t_grab_ms = 0.0
        self.producidos = 0
        self.errores = 0
        self._base: Optional[np.ndarray] = None
        self._nulo = np.zeros((self._lado, self._lado, 3), dtype=np.uint8)

    # -- arranque ---------------------------------------------------------
    def iniciar(self) -> None:
        self._abrir()
        self._hilo = threading.Thread(target=self._run, name="vision300-captura",
                                      daemon=True)
        self._hilo.start()

    def _abrir(self) -> None:
        if not _HAS_BETTERCAM:
            LOG.warning("bettercam no disponible: captura sintetica")
            return
        try:
            with _sin_stdout():
                cam = bettercam.create(output_idx=self._monitor, region=None)
                w, h = int(cam.width), int(cam.height)
                region = self._region or _roi_centrada(w, h, self._lado)
                cam.start(region=region, target_fps=self._fps, video_mode=True)
            self._cam = cam
            self._region = region
            self.modo = "bettercam_video"
            LOG.info("captura DXGI video_mode %dx%d region=%s @%d fps",
                     w, h, region, self._fps)
            return
        except Exception as exc:  # noqa: BLE001
            LOG.warning("start(video_mode) fallo: %s", exc)
        try:
            with _sin_stdout():
                cam = bettercam.create(output_idx=self._monitor, region=None)
                w, h = int(cam.width), int(cam.height)
                region = self._region or _roi_centrada(w, h, self._lado)
            self._cam = cam
            self._region = region
            self.modo = "bettercam_grab"
            LOG.info("captura DXGI en modo grab() region=%s", region)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("bettercam.create fallo (%s): captura sintetica", exc)
            self.modo = "null"

    # -- hilo -------------------------------------------------------------
    def _publicar(self, frame: np.ndarray) -> None:
        with self._cond:
            self._frame = frame
            self._seq += 1
            self.producidos += 1
            self._cond.notify_all()

    def _run(self) -> None:
        if self.modo == "null":
            self._run_sintetico()
        elif self.modo == "bettercam_grab":
            self._run_grab()
        else:
            self._run_video()

    def _run_video(self) -> None:
        while not self._parar.is_set():
            try:
                t0 = time.perf_counter()
                frame = self._cam.get_latest_frame()
                self.t_grab_ms = (time.perf_counter() - t0) * 1000.0
            except Exception as exc:  # noqa: BLE001
                LOG.warning("get_latest_frame fallo (%s): paso a grab()", exc)
                self.modo = "bettercam_grab"
                self._run_grab()
                return
            if frame is None:
                self.errores += 1
                continue
            self._publicar(frame)

    def _run_grab(self) -> None:
        while not self._parar.is_set():
            try:
                t0 = time.perf_counter()
                frame = self._cam.grab(self._region)
                self.t_grab_ms = (time.perf_counter() - t0) * 1000.0
            except Exception as exc:  # noqa: BLE001
                LOG.error("grab() fallo (%s): captura sintetica", exc)
                self.modo = "null"
                self._run_sintetico()
                return
            if frame is None:
                self.errores += 1
                time.sleep(0.0005)
                continue
            self._publicar(frame)

    def _run_sintetico(self) -> None:
        lado = self._lado
        yy, xx = np.mgrid[0:lado, 0:lado]
        base = np.empty((lado, lado, 3), dtype=np.uint8)
        base[..., 0] = (xx * 255 // max(1, lado - 1)).astype(np.uint8)
        base[..., 1] = (yy * 255 // max(1, lado - 1)).astype(np.uint8)
        base[..., 2] = 96
        self._base = base
        periodo = 1.0 / float(self._fps)
        i = 0
        while not self._parar.is_set():
            t0 = time.perf_counter()
            f = base.copy()
            x0 = (i * 7) % max(1, lado - 24)
            f[:, x0:x0 + 24, :] = 255
            y0 = (i * 3) % max(1, lado - 3)
            f[y0:y0 + 3, :, :] = 255
            self.t_grab_ms = (time.perf_counter() - t0) * 1000.0
            self._publicar(f)
            resto = periodo - (time.perf_counter() - t0)
            if resto > 0:
                time.sleep(resto)
            i += 1

    # -- consumo ----------------------------------------------------------
    def leer(self, timeout: float = 0.05) -> Optional[np.ndarray]:
        """Devuelve el frame mas reciente (drop-old). None si no hay nuevo."""
        with self._cond:
            if self._seq == self._consumido:
                self._cond.wait(timeout)
            if self._seq == self._consumido:
                return None
            self._consumido = self._seq
            return self._frame

    def detener(self) -> None:
        self._parar.set()
        with self._cond:
            self._cond.notify_all()
        if self._hilo is not None and self._hilo.is_alive():
            self._hilo.join(timeout=3.0)
        self._hilo = None
        cam, self._cam = self._cam, None
        if cam is not None:
            try:
                with _sin_stdout():
                    cam.stop()
                    cam.release()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("cierre bettercam: %s", exc)
            del cam
        self._frame = None


# ---------------------------------------------------------------------------
# Backends de inferencia
# ---------------------------------------------------------------------------
class _BackendNulo:
    nombre = "none"
    cargado = True

    def cargar(self) -> None:
        return None

    def inferir(self, entrada: Any) -> list[dict]:
        return []

    def cerrar(self) -> None:
        return None


class _BackendTorchFP16:
    """YOLO Ultralytics en CUDA FP16, con warmup y forward directo."""

    nombre = "torch_fp16"

    def __init__(self, pesos: Path, device: str, roi: int, notas: list[str]) -> None:
        self._pesos = pesos
        self._device = device
        self._roi = roi
        self._notas = notas
        self.cargado = False
        self._yolo = None
        self._modelo = None
        self._usar_predict = False
        self._conf_min = 0.25

    def cargar(self) -> None:
        from ultralytics import YOLO  # import local: arranque rapido del modulo

        t0 = time.perf_counter()
        yolo = YOLO(str(self._pesos))
        yolo.to(self._device)
        try:
            # sin cudnn.benchmark: el autotune de sm_120 cuesta ~8 s de arranque
            yolo.model.half()
        except Exception:  # noqa: BLE001
            LOG.warning("half() no aplicado; se mantiene fp32")
        yolo.model.eval()
        self._yolo = yolo
        self._modelo = yolo.model
        x = torch.zeros(1, 3, self._roi, self._roi, dtype=torch.float16,
                        device=self._device)
        with torch.inference_mode():
            for _ in range(2):
                try:
                    self._modelo(x)
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("forward directo fallo (%s): uso predict()", exc)
                    self._usar_predict = True
                    break
        torch.cuda.synchronize()
        self.cargado = True
        self._notas.append(
            f"pesos={self._pesos.name} carga={(time.perf_counter() - t0) * 1000:.0f} ms"
        )

    def inferir(self, x: Any) -> list[dict]:
        if not self.cargado or x is None:
            return []
        if self._usar_predict:
            arr = (x.mul(255.0).clamp_(0, 255).to(torch.uint8)
                   .permute(0, 2, 3, 1)[0].contiguous().cpu().numpy())
            res = self._yolo.predict(arr, imgsz=self._roi, conf=self._conf_min,
                                     verbose=False, device=self._device)
            dets: list[dict] = []
            for r in res:
                if getattr(r, "boxes", None) is None:
                    continue
                for fila in r.boxes.data.detach().float().cpu()[:64].tolist():
                    x1, y1, x2, y2, conf, cls = fila[:6]
                    dets.append({"cx": (x1 + x2) * 0.5, "cy": (y1 + y2) * 0.5,
                                 "w": x2 - x1, "h": y2 - y1,
                                 "conf": float(conf), "cls": int(cls)})
            return dets
        with torch.inference_mode():
            salida = self._modelo(x)
        preds = salida[0] if isinstance(salida, (list, tuple)) else salida
        if preds.dim() == 3:
            preds = preds[0]
        p = preds if preds.shape[0] < preds.shape[1] else preds.transpose(0, 1)
        cajas, puntos = p[:4], p[4:]
        if puntos.numel() == 0:
            return []
        conf, cls = puntos.max(dim=0)
        keep = conf > self._conf_min
        if not bool(keep.any()):
            return []
        conf_k = conf[keep]
        idx = conf_k.argsort(descending=True)[:64]
        b = cajas[:, keep][:, idx].float().cpu().tolist()
        c = conf_k[idx].float().cpu().tolist()
        k = cls[keep][idx].int().cpu().tolist()
        return [{"cx": float(b[i][0]), "cy": float(b[i][1]),
                 "w": float(b[i][2]), "h": float(b[i][3]),
                 "conf": float(c[i]), "cls": int(k[i])} for i in range(len(c))]

    def cerrar(self) -> None:
        self._modelo = None
        self._yolo = None
        self.cargado = False


class _BackendTensorRT:
    """.engine TensorRT con buffers pre-asignados y ejecucion en stream.

    No medido en este equipo (tensorrt/pycuda no instalados): se valida solo
    por sintaxis; cualquier fallo de carga degrada a torch_fp16.
    """

    nombre = "tensorrt"

    def __init__(self, motor_path: Path, roi: int, device: str, notas: list[str]) -> None:
        self._path = motor_path
        self._roi = roi
        self._device = device
        self._notas = notas
        self.cargado = False
        self._engine = None
        self._ctx = None
        self._entradas: list[dict] = []
        self._salidas: list[dict] = []
        self._stream = None
        self._usa_tensor_api = False

    def cargar(self) -> None:
        if not (_HAS_TRT and _HAS_PYCUDA):
            raise RuntimeError("tensorrt o pycuda ausentes")
        _cuda_driver.init()
        logger = _trt.Logger(_trt.Logger.WARNING)
        with open(self._path, "rb") as fh:
            runtime = _trt.Runtime(logger)
            self._engine = runtime.deserialize_cuda_engine(fh.read())
        if self._engine is None:
            raise RuntimeError(f"engine ilegible: {self._path}")
        self._ctx = self._engine.create_execution_context()
        self._stream = _cuda_driver.Stream()
        self._usa_tensor_api = hasattr(self._ctx, "execute_async_v3")
        if self._usa_tensor_api:
            for i in range(self._engine.num_io_tensors):
                nombre = self._engine.get_tensor_name(i)
                forma = tuple(self._engine.get_tensor_shape(nombre))
                dtype = _trt.nptype(self._engine.get_tensor_dtype(nombre))
                buffer = _cuda_driver.mem_alloc(int(np.prod(forma)) * np.dtype(dtype).itemsize)
                item = {"nombre": nombre, "forma": forma, "dtype": dtype,
                        "buffer": buffer,
                        "host": np.empty(forma, dtype=dtype)}
                if self._engine.get_tensor_mode(nombre) == _trt.TensorIOMode.INPUT:
                    self._entradas.append(item)
                else:
                    self._salidas.append(item)
        else:  # pragma: no cover - TensorRT < 10
            for i in range(self._engine.num_bindings):
                nombre = self._engine.get_binding_name(i)
                forma = tuple(self._engine.get_binding_shape(i))
                dtype = _trt.nptype(self._engine.get_binding_dtype(i))
                buffer = _cuda_driver.mem_alloc(int(np.prod(forma)) * np.dtype(dtype).itemsize)
                item = {"nombre": nombre, "forma": forma, "dtype": dtype,
                        "buffer": buffer,
                        "host": np.empty(forma, dtype=dtype)}
                (self._entradas if self._engine.binding_is_input(i) else self._salidas).append(item)
        if len(self._entradas) != 1 or not self._salidas:
            raise RuntimeError("engine con bindings inesperados")
        self.cargado = True
        self._notas.append(f"engine={self._path.name} tensor_api={self._usa_tensor_api}")

    def inferir(self, x: Any) -> list[dict]:
        if not self.cargado:
            return []
        e = self._entradas[0]
        try:
            datos = x.to(torch.float32).contiguous()
            if tuple(datos.shape) != tuple(e["forma"]):
                datos = torch.nn.functional.interpolate(
                    datos, size=tuple(e["forma"][2:]), mode="bilinear",
                    align_corners=False)
            torch.cuda.current_stream().synchronize()
            _cuda_driver.memcpy_dtod(e["buffer"], datos.data_ptr(), datos.nbytes)
            handles = [t["buffer"] for t in self._entradas + self._salidas]
            if self._usa_tensor_api:
                for t in self._entradas + self._salidas:
                    self._ctx.set_tensor_address(t["nombre"], int(t["buffer"]))
                self._ctx.execute_async_v3(
                    stream_handle=int(torch.cuda.current_stream().cuda_stream))
            else:  # pragma: no cover
                self._ctx.execute_async_v2(
                    bindings=[int(h) for h in handles],
                    stream_handle=self._stream.handle)
            torch.cuda.current_stream().synchronize()
            for t in self._salidas:
                _cuda_driver.memcpy_dtoh(t["host"].ctypes.data, t["buffer"])
        except Exception as exc:  # noqa: BLE001
            LOG.warning("TRT inferencia fallo: %s", exc)
            return []
        dets: list[dict] = []
        crudo = np.asarray(self._salidas[0]["host"]).reshape(-1)
        if crudo.size < 6:
            return dets
        # Layout YOLO TRT: [x1,y1,x2,y2,conf,cls,...] por deteccion.
        for i in range(0, crudo.size - 5, 6):
            x1, y1, x2, y2, conf, cls = crudo[i:i + 6]
            if conf < 0.25:
                continue
            dets.append({"cx": float((x1 + x2) * 0.5), "cy": float((y1 + y2) * 0.5),
                         "w": float(x2 - x1), "h": float(y2 - y1),
                         "conf": float(conf), "cls": int(cls)})
        return dets[:64]

    def cerrar(self) -> None:
        self._engine = None
        self._ctx = None
        self.cargado = False


def _buscar_pesos(model_path: Optional[str], notas: list[str]) -> Optional[Path]:
    """Busca pesos YOLO locales. NUNCA descarga: si no hay, devuelve None."""
    candidatos: list[Path] = []
    if model_path:
        p = Path(model_path)
        if p.is_file():
            candidatos.append(p)
        else:
            notas.append(f"model_path inexistente: {p}")
    for base in (DIR_MODELOS, DIR_PAQUETE / "modelos", Path.cwd(), Path(sys.prefix)):
        if not base.is_dir():
            continue
        for nombre in _PESOS_PREFERIDOS:
            p = base / nombre
            if p.is_file():
                candidatos.append(p)
        try:
            for p in sorted(base.glob("*yolo*.pt")):
                if p.is_file():
                    candidatos.append(p)
            for p in sorted(base.glob("*/[yY][oO][lL][oO]*.pt")):
                if p.is_file():
                    candidatos.append(p)
        except OSError:
            continue
    vistos: set[str] = set()
    for p in candidatos:
        key = str(p).lower()
        if key in vistos:
            continue
        vistos.add(key)
        return p.resolve()
    return None


def _buscar_engine(engine_path: Optional[str], notas: list[str]) -> Optional[Path]:
    if engine_path:
        p = Path(engine_path)
        if p.is_file():
            return p
        notas.append(f"engine_path inexistente: {p}")
    for base in (DIR_MODELOS, DIR_PAQUETE / "modelos"):
        if not base.is_dir():
            continue
        try:
            for p in sorted(base.glob("*.engine")):
                if p.is_file():
                    return p.resolve()
        except OSError:
            continue
    return None


def _crear_backend(*, engine_path: Optional[str], model_path: Optional[str],
                   device: str, roi: int, notas: list[str]) -> Any:
    """Orden del contrato: tensorrt -> torch_fp16 -> none, con degradacion."""
    if not _HAS_TORCH or not torch.cuda.is_available():
        notas.append("sin CUDA/torch: backend none")
        return _BackendNulo()
    motor = _buscar_engine(engine_path, notas)
    if motor is not None:
        if _HAS_TRT and _HAS_PYCUDA:
            try:
                b = _BackendTensorRT(motor, roi, device, notas)
                b.cargar()
                return b
            except Exception as exc:  # noqa: BLE001
                notas.append(f"TRT fallo ({exc}); degrada a torch_fp16")
        else:
            notas.append("no hay tensorrt/pycuda; se ignora .engine")
    pesos = _buscar_pesos(model_path, notas)
    if pesos is None:
        notas.append("sin pesos YOLO locales: backend none (sin descargas)")
        return _BackendNulo()
    try:
        b = _BackendTorchFP16(pesos, device, roi, notas)
        b.cargar()
        return b
    except Exception as exc:  # noqa: BLE001
        notas.append(f"YOLO fallo ({exc}): backend none")
        return _BackendNulo()


# ---------------------------------------------------------------------------
# Salida: vgamepad + SendInput
# ---------------------------------------------------------------------------
class _ControlSalida:
    """Construye INPUT (ctypes) y, solo sin dry_run, lo envia de verdad."""

    def __init__(self, *, dry_run: bool = True) -> None:
        self._dry_run = bool(dry_run)
        self._pad = None
        self._lock = threading.Lock()
        self.enviados = 0
        self.errores = 0
        self._mascara_botones = {}

    def _gamepad(self):
        if self._pad is None and _HAS_VGAMEPAD:
            self._pad = _vg.VX360Gamepad()
            for nombre in ("A", "B", "X", "Y", "LEFT_SHOULDER", "RIGHT_SHOULDER",
                           "LEFT_THUMB", "RIGHT_THUMB", "START", "BACK"):
                attr = getattr(_vg.XUSB_BUTTON, f"XUSB_GAMEPAD_{nombre}", None)
                if attr is not None:
                    self._mascara_botones[nombre] = attr
        return self._pad

    def _construir(self, acciones: dict) -> tuple[Any, int]:
        if not _HAS_SENDINPUT or INPUT is None:
            return None, 0
        dx, dy = (int(v) for v in acciones.get("mouse", (0, 0)))
        eventos = acciones.get("eventos") or ()
        n = (1 if (dx or dy) else 0) + len(eventos)
        if n <= 0:
            return None, 0
        arr = (INPUT * n)()
        i = 0
        if dx or dy:
            arr[i].type = INPUT_MOUSE
            arr[i].mi.dx = max(-32767, min(32767, dx))
            arr[i].mi.dy = max(-32767, min(32767, dy))
            arr[i].mi.dwFlags = MOUSEEVENTF_MOVE
            i += 1
        for ev in eventos:
            if ev[0] == "vk":
                arr[i].type = INPUT_KEYBOARD
                arr[i].ki.wVk = int(ev[1]) & 0xFFFF
                arr[i].ki.dwFlags = 0 if ev[2] else KEYEVENTF_KEYUP
            else:
                arr[i].type = INPUT_MOUSE
                arr[i].mi.dwFlags = int(ev[1])
            i += 1
        return arr, n

    def _aplicar_pad(self, pad: Optional[dict]) -> None:
        if not pad or not _HAS_VGAMEPAD:
            return
        gp = self._gamepad()
        if gp is None:
            return
        gp.reset()
        lx, ly = pad.get("izq", (0.0, 0.0))
        rx, ry = pad.get("der", (0.0, 0.0))
        gp.left_joystick(int(max(-32768, min(32767, lx * 32767))),
                         int(max(-32768, min(32767, ly * 32767))))
        gp.right_joystick(int(max(-32768, min(32767, rx * 32767))),
                          int(max(-32768, min(32767, ry * 32767))))
        lt, rt = pad.get("gatillos", (0.0, 0.0))
        gp.left_trigger(int(max(0, min(255, lt * 255))))
        gp.right_trigger(int(max(0, min(255, rt * 255))))
        for nombre in pad.get("botones", ()):
            mask = self._mascara_botones.get(str(nombre).upper())
            if mask is not None:
                gp.press_button(button=mask)
        gp.update()

    def _aplicar(self, acciones: dict) -> float:
        """Devuelve ms de construccion (+ envio si no es dry_run)."""
        t0 = time.perf_counter_ns()
        arr, n = self._construir(acciones)
        if not self._dry_run and n:
            try:
                with self._lock:
                    enviados = _user32.SendInput(n, arr, ctypes.sizeof(INPUT))
                if int(enviados) != n:
                    self.errores += 1
                self.enviados += n
            except Exception as exc:  # noqa: BLE001
                LOG.warning("SendInput: %s", exc)
                self.errores += 1
            self._aplicar_pad(acciones.get("pad"))
        return (time.perf_counter_ns() - t0) / 1e6

    def cerrar(self) -> None:
        pad, self._pad = self._pad, None
        if pad is not None:
            try:
                pad.reset()
                pad.update()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# SHM tolerante
# ---------------------------------------------------------------------------
class _ShmIPC:
    """Crea/abre los tres segmentos; si algo falla, se desactiva solo ese trozo."""

    def __init__(self) -> None:
        self.estado = None
        self.telemetria = None
        self.frame_hdr = None
        self.frame_datos = None
        self._segmentos: list[Any] = []
        self.seq_telemetria = 0
        self.seq_frame = 0
        self.estado_local_desde = 0.0
        if not _HAS_SHM:
            LOG.warning("shared_memory no disponible: IPC desactivado")
            return
        self.estado = self._abrir(SHM_ESTADO, SHM_ESTADO_N * 4, np.int32, SHM_ESTADO_N)
        self.telemetria = self._abrir(SHM_TELEMETRIA, SHM_TELEM_N * 8, np.float64,
                                      SHM_TELEM_N)
        metadatos = self._abrir(SHM_FRAME, SHM_FRAME_BYTES, np.uint8, SHM_FRAME_BYTES)
        if metadatos is not None:
            self.frame_hdr = metadatos[:SHM_FRAME_HDR * 4].view(np.int32)
            self.frame_datos = metadatos[SHM_FRAME_HDR * 4:]

    def _abrir(self, nombre: str, tam: int, dtype, count: int):
        try:
            try:
                seg = _shm_mod.SharedMemory(name=nombre, create=True, size=tam)
                self.estado_local_desde = time.time()
            except FileExistsError:
                seg = _shm_mod.SharedMemory(name=nombre, create=False)
            self._segmentos.append(seg)
            return np.frombuffer(seg.buf, dtype=dtype, count=count)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("shm %s no disponible: %s", nombre, exc)
            return None

    def escribir_telemetria(self, valores: Sequence[float]) -> None:
        if self.telemetria is None:
            return
        try:
            self.seq_telemetria += 1
            datos = list(valores)[:SHM_TELEM_N]
            datos += [0.0] * (SHM_TELEM_N - len(datos))
            self.telemetria[:] = np.asarray(datos, dtype=np.float64)
        except Exception:  # noqa: BLE001
            self.telemetria = None

    def escribir_estado(self, codigo: int) -> None:
        if self.estado is None:
            return
        try:
            self.estado[0] = int(codigo)
            self.estado[1] = int(self.estado[1]) + 1
            self.estado[3] = int(time.time() * 1000) & 0x7FFFFFFF
        except Exception:  # noqa: BLE001
            self.estado = None

    def leer_estado(self) -> Optional[str]:
        """Solo se confia en SHM si seq>0 (alguien escribio de verdad)."""
        if self.estado is None:
            return None
        try:
            codigo = int(self.estado[0])
            seq = int(self.estado[1])
        except Exception:  # noqa: BLE001
            return None
        if seq <= 0:
            return None
        return _NOMBRE_POR_CODIGO.get(codigo)

    def escribir_frame(self, imagen: "np.ndarray", estado_codigo: int) -> None:
        if self.frame_datos is None or self.frame_hdr is None:
            return
        try:
            self.seq_frame += 1
            self.frame_hdr[0] = int(imagen.shape[1])
            self.frame_hdr[1] = int(imagen.shape[0])
            self.frame_hdr[2] = int(imagen.shape[2]) if imagen.ndim == 3 else 1
            self.frame_hdr[3] = int(self.seq_frame)
            self.frame_hdr[4] = int(estado_codigo)
            self.frame_hdr[5] = 0
            self.frame_hdr[6] = 0
            self.frame_hdr[7] = 0
            self.frame_datos[:imagen.size] = imagen.reshape(-1)
        except Exception:  # noqa: BLE001
            self.frame_datos = None
            self.frame_hdr = None

    def cerrar(self) -> None:
        # soltar vistas numpy antes de cerrar: si no, BufferError en el mmap
        self.estado = None
        self.telemetria = None
        self.frame_hdr = None
        self.frame_datos = None
        for seg in self._segmentos:
            try:
                seg.close()
            except Exception:  # noqa: BLE001
                pass
        self._segmentos = []


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------
class Vision300HzEngine:
    """Bucle vision-accion a 300 Hz (presupuesto 3.33 ms) con telemetria.

    Threads: ``vision300-captura`` (DXGI) y ``vision300-bucle`` (roi+inferencia+input).
    """

    def __init__(self, *, target_fps: int = 300, roi_size: int = ROI_DEFECTO,
                 monitor_index: int = 0, dry_run: bool = True,
                 engine_path: Optional[str] = None, model_path: Optional[str] = None,
                 device: str = "cuda", ipc: bool = True,
                 telemetry_hz: float = 4.0, profile: str = "combate") -> None:
        self.target_fps = int(max(30, target_fps))
        self.roi_size = int(max(64, roi_size))
        self.monitor_index = int(monitor_index)
        self.engine_path = engine_path
        self.model_path = model_path
        self.device = str(device)
        self.ipc = bool(ipc)
        self.telemetry_hz = float(max(0.5, telemetry_hz))
        self._dry_run_forzado = bool(dry_run)
        self._perfil = profile if profile in PERFILES else "combate"
        self._estado = self._perfil if self._perfil in ESTADOS else "combate"
        self._lock = threading.RLock()
        self._notas: list[str] = []
        self._captura: Optional[_Captura] = None
        self._control = _ControlSalida(dry_run=bool(dry_run))
        self._backend: Any = None
        self._shm: Optional[_ShmIPC] = None
        self._stream = None
        self._pin: Optional[Any] = None
        self._gpu_u8: Optional[Any] = None
        self._ev_in = None
        self._ev_out = None
        self._ev_inf0 = None
        self._ev_inf1 = None
        self._muestras: deque[float] = deque(maxlen=900)
        self._base_producidos = 0
        self._telemetria = _telemetria_vacia()
        self._telemetria["perfil"] = self._perfil
        self._telemetria["estado"] = self._estado
        self._telemetria["dry_run"] = bool(dry_run)
        self._frames = 0
        self._dropped = 0
        self._ultimo_frame: Optional[np.ndarray] = None
        self._t_ventana = time.perf_counter()
        self._n_ventana = 0
        self._t_publicado = 0.0
        self._t_frame_shm = 0.0
        self._fps_ventana = 0.0
        self._psutil_proc = None
        self._p95 = 0.0
        self._p99 = 0.0
        # Seguidor de objetivo (combate): posicion suavizada + velocidad para
        # predecir en vez de saltar al centro de cada deteccion suelta.
        self._trk_x: float | None = None
        self._trk_y: float | None = None
        self._trk_vx = 0.0
        self._trk_vy = 0.0
        self._trk_t = 0.0
        self._trk_centrado = 0
        self._trk_disparando = False
        self._corriendo = False
        self._hilo_bucle: Optional[threading.Thread] = None
        self._parar = threading.Event()
        self._iniciado = False
        self._cerrado = False

    # -- propiedades ------------------------------------------------------
    @property
    def telemetry(self) -> dict:
        with self._lock:
            return dict(self._telemetria)

    @property
    def dry_run(self) -> bool:
        return self._dry_run_forzado

    @property
    def estado(self) -> str:
        return self._estado

    @property
    def perfil(self) -> str:
        return self._perfil

    # -- ciclo de vida ----------------------------------------------------
    def _asegurar(self) -> None:
        with self._lock:
            if self._iniciado:
                return
            self._iniciado = True
            self._control = _ControlSalida(dry_run=self._dry_run_forzado)
            if self._dry_run_forzado and _HAS_VGAMEPAD:
                LOG.info("dry_run: vgamepad no se instancia")
            self._captura = _Captura(monitor_index=self.monitor_index,
                                     roi_size=self.roi_size,
                                     target_fps=self.target_fps)
            self._captura.iniciar()
            self._backend = _crear_backend(
                engine_path=self.engine_path, model_path=self.model_path,
                device=self.device, roi=self.roi_size, notas=self._notas)
            if _HAS_TORCH and torch.cuda.is_available():
                if not self.device.startswith("cuda"):
                    self.device = "cuda"
                with torch.cuda.device(self.device):
                    self._stream = torch.cuda.Stream()
                    self._ev_in = torch.cuda.Event(enable_timing=True)
                    self._ev_out = torch.cuda.Event(enable_timing=True)
                    self._ev_inf0 = torch.cuda.Event(enable_timing=True)
                    self._ev_inf1 = torch.cuda.Event(enable_timing=True)
            if self.ipc:
                self._shm = _ShmIPC()
            self._actualizar_backends()
            LOG.info("motor listo: captura=%s inferencia=%s dry_run=%s",
                     self._backend_captura(), self._backend.nombre, self._dry_run_forzado)
            for nota in self._notas:
                LOG.info("nota: %s", nota)

    def _actualizar_backends(self) -> None:
        cap = self._captura.modo if self._captura else "null"
        inf = getattr(self._backend, "nombre", "none")
        with self._lock:
            self._telemetria["backend_captura"] = cap
            self._telemetria["backend_inferencia"] = inf

    def _backend_captura(self) -> str:
        return self._captura.modo if self._captura else "null"

    def _calentar(self, pasos: int = 3) -> None:
        """Pasos descartables: paga allocator/CUDA/cudnn antes de medir.

        El primer ``_paso`` real cuesta ~1 s (contexto CUDA + primer kernel en
        el stream); medirlo contaminaria los p95/p99.
        """
        for _ in range(max(1, pasos)):
            try:
                self._paso()
            except Exception as exc:  # noqa: BLE001
                LOG.debug("warmup fallo: %s", exc)
        if _HAS_TORCH and torch.cuda.is_available():
            try:
                torch.cuda.synchronize()
            except Exception:  # noqa: BLE001
                pass
        self._frames = 0
        self._dropped = 0
        self._base_producidos = int(self._captura.producidos) if self._captura else 0
        self._muestras.clear()
        self._t_ventana = time.perf_counter()
        self._n_ventana = 0
        self._fps_ventana = 0.0
        self._t_publicado = 0.0
        self._t_frame_shm = 0.0

    def start(self) -> None:
        if self._corriendo:
            return
        self._asegurar()
        self._cerrado = False
        self._parar.clear()
        self._frames = 0
        self._dropped = 0
        self._base_producidos = int(self._captura.producidos) if self._captura else 0
        self._corriendo = True
        self._hilo_bucle = threading.Thread(target=self._bucle,
                                            name="vision300-bucle", daemon=True)
        self._hilo_bucle.start()

    def stop(self) -> None:
        """Idempotente: hilos, bettercam, tensores, shm y cache CUDA."""
        if self._cerrado:
            return
        self._cerrado = True
        self._corriendo = False
        self._parar.set()
        hilo, self._hilo_bucle = self._hilo_bucle, None
        if hilo is not None and hilo.is_alive():
            hilo.join(timeout=5.0)
        if self._captura is not None:
            try:
                self._captura.detener()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("detener captura: %s", exc)
            self._captura = None
        if self._backend is not None:
            try:
                self._backend.cerrar()
            except Exception:  # noqa: BLE001
                pass
            self._backend = None
        self._control.cerrar()
        if self._shm is not None:
            self._shm.cerrar()
            self._shm = None
        self._pin = None
        self._gpu_u8 = None
        self._stream = None
        self._ev_in = self._ev_out = self._ev_inf0 = self._ev_inf1 = None
        self._iniciado = False
        if _HAS_TORCH and torch.cuda.is_available():
            try:
                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass

    def set_state(self, estado: str) -> None:
        if estado not in ESTADOS:
            LOG.warning("estado invalido: %s", estado)
            return
        self._estado = estado
        with self._lock:
            self._telemetria["estado"] = estado
        if self._shm is None and self.ipc and _HAS_SHM:
            self._shm = _ShmIPC()
        if self._shm is not None:
            self._shm.escribir_estado(ESTADOS[estado])

    def set_profile(self, perfil: str) -> None:
        if perfil not in PERFILES:
            LOG.warning("perfil invalido: %s", perfil)
            return
        self._perfil = perfil
        with self._lock:
            self._telemetria["perfil"] = perfil
        if perfil == "pausa":
            self.set_state("pausa")
        elif self._estado == "pausa":
            self.set_state("combate")

    def __enter__(self) -> "Vision300HzEngine":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- lectura de estado ------------------------------------------------
    def _leer_estado(self) -> str:
        if self._shm is not None:
            remoto = self._shm.leer_estado()
            if remoto is not None and remoto != self._estado:
                self._estado = remoto
                with self._lock:
                    self._telemetria["estado"] = remoto
        return self._estado

    # -- etapa 1-2: ROI -> tensor CUDA FP16 -------------------------------
    def _roi_a_tensor(self, frame: "np.ndarray") -> tuple[Any, float]:
        """Crop ROI (si no vino ya recortado) + preprocesado GPU. Devuelve (tensor, ms)."""
        lado = self.roi_size
        alto, ancho = frame.shape[:2]
        if alto != lado or ancho != lado:
            frame = _redimensionar(frame, lado, lado)
        if not (_HAS_TORCH and torch.cuda.is_available() and self._stream is not None):
            return self._preprocesar_numpy(frame), 0.0
        with torch.cuda.device(self.device):
            with torch.cuda.stream(self._stream):
                self._ev_in.record(self._stream)
                if self._pin is None or tuple(self._pin.shape) != tuple(frame.shape):
                    # staging pinned propio: bettercam entrega numpy paginado
                    self._pin = torch.empty(tuple(frame.shape), dtype=torch.uint8,
                                            pin_memory=True)
                    self._gpu_u8 = torch.empty(tuple(frame.shape), dtype=torch.uint8,
                                               device=self.device)
                self._pin.copy_(torch.from_numpy(frame))
                self._gpu_u8.copy_(self._pin, non_blocking=True)
                x = self._preprocesar_gpu(self._gpu_u8)
                self._ev_out.record(self._stream)
            self._ev_out.synchronize()
            ms = float(self._ev_in.elapsed_time(self._ev_out))
        return x, ms

    def _preprocesar_gpu(self, gpu_u8: Any) -> Any:
        """HWC uint8 -> CHW FP16 [0,1] 320x320 letterbox, todo en GPU."""
        lado = self.roi_size
        x = gpu_u8.permute(2, 0, 1).unsqueeze(0).to(torch.float16).div_(255.0)
        alto, ancho = int(gpu_u8.shape[0]), int(gpu_u8.shape[1])
        if (ancho, alto) != (lado, lado):
            escala = min(lado / float(ancho), lado / float(alto))
            nw = max(1, int(round(ancho * escala)))
            nh = max(1, int(round(alto * escala)))
            x = _F.interpolate(x, size=(nh, nw), mode="bilinear",
                               align_corners=False, antialias=False)
            if (nw, nh) != (lado, lado):
                izq = (lado - nw) // 2
                arr = (lado - nh) // 2
                x = _F.pad(x, (izq, lado - nw - izq, arr, lado - nh - arr),
                           value=PAD_LETTERBOX)
        return x.contiguous()

    def _preprocesar_numpy(self, frame: "np.ndarray") -> "np.ndarray":
        """Ruta sin torch: HWC uint8 -> CHW float32 [0,1]."""
        return np.ascontiguousarray(frame.transpose(2, 0, 1)[None]).astype(np.float32) / 255.0

    # -- etapa 3: inferencia ---------------------------------------------
    def _inferir(self, entrada: Any) -> tuple[list[dict], float]:
        backend = self._backend
        if backend is None or backend.nombre == "none":
            return [], 0.0
        if not (_HAS_TORCH and torch.cuda.is_available() and self._stream is not None):
            return backend.inferir(entrada), 0.0
        with torch.cuda.device(self.device):
            with torch.cuda.stream(self._stream):
                self._ev_inf0.record(self._stream)
                detecciones = backend.inferir(entrada)
                self._ev_inf1.record(self._stream)
            self._ev_inf1.synchronize()
            ms = float(self._ev_inf0.elapsed_time(self._ev_inf1))
        return detecciones, ms

    # -- etapa 4: decision + input ---------------------------------------
    def _decidir(self, estado: str, detecciones: list[dict]) -> dict:
        import math

        if estado == "pausa":
            self._trk_x = self._trk_y = None
            self._trk_centrado = 0
            self._trk_disparando = False
            return {}
        if estado == "exploracion":
            # Barrido humano: avanza y escanea en vaiven (antes era un circulo
            # perfecto que se atoraba igual en cualquier pared).
            ahora = time.perf_counter()
            fase = (ahora * 0.55) % 6.2831853
            tramo = int(ahora // 2.5) % 4
            strafe = (0.0, 0.45, 0.0, -0.45)[tramo]
            soltar = [("mouse", MOUSEEVENTF_LEFTUP)] if self._trk_disparando else []
            self._trk_disparando = False
            return {"mouse": (0, 0), "eventos": soltar,
                    "pad": {"izq": (strafe, 0.82),
                            "der": (0.55 * math.sin(fase), 0.08 * math.sin(fase * 2.3)),
                            "gatillos": (0.0, 0.0), "botones": ()}}
        if not detecciones:
            # Sin deteccion: se conserva el rastro 120 ms (prediccion) y luego
            # se suelta todo en vez de disparar a ciegas.
            if self._trk_x is not None and (time.perf_counter() - self._trk_t) < 0.12:
                lado = float(self.roi_size)
                pred_x = self._trk_x + self._trk_vx * 0.05
                pred_y = self._trk_y + self._trk_vy * 0.05  # type: ignore[operator]
                error_x = (pred_x - lado * 0.5) / (lado * 0.5)
                error_y = (pred_y - lado * 0.45) / (lado * 0.5)
                dx = int(max(-40.0, min(40.0, error_x * 26.0)))
                dy = int(max(-40.0, min(40.0, error_y * 26.0)))
                return {"mouse": (dx, dy), "eventos": [],
                        "pad": {"izq": (0.0, 0.0),
                                "der": (max(-1.0, min(1.0, error_x)),
                                        max(-1.0, min(1.0, error_y))),
                                "gatillos": (0.0, 0.0), "botones": ()}}
            soltar = [("mouse", MOUSEEVENTF_LEFTUP)] if self._trk_disparando else []
            self._trk_x = self._trk_y = None
            self._trk_centrado = 0
            self._trk_disparando = False
            return {"mouse": (0, 0), "eventos": soltar, "pad": {"izq": (0.0, 0.0),
                                                            "der": (0.0, 0.0),
                                                            "gatillos": (0.0, 0.0),
                                                            "botones": ()}}
        lado = float(self.roi_size)
        # Continuidad primero: la deteccion mas confiable *cerca* del rastro
        # gana sobre un salto lejano con un poco mas de confianza.
        if self._trk_x is not None:
            def _puntaje(d: dict) -> float:
                dist = math.hypot(float(d["cx"]) - self._trk_x,  # type: ignore[operator]
                                  float(d["cy"]) - self._trk_y) / max(1.0, lado)  # type: ignore[operator]
                return float(d["conf"]) - 0.45 * dist
            mejor = max(detecciones, key=_puntaje)
        else:
            mejor = max(detecciones, key=lambda d: d["conf"])
        mx, my = float(mejor["cx"]), float(mejor["cy"])
        ahora = time.perf_counter()
        if self._trk_x is None or self._trk_y is None:
            self._trk_x, self._trk_y = mx, my
            self._trk_vx = self._trk_vy = 0.0
        else:
            dt = max(0.001, min(0.25, ahora - self._trk_t))
            vx = (mx - self._trk_x) / dt
            vy = (my - self._trk_y) / dt
            self._trk_vx = 0.65 * self._trk_vx + 0.35 * vx
            self._trk_vy = 0.65 * self._trk_vy + 0.35 * vy
            self._trk_x = 0.55 * mx + 0.45 * self._trk_x
            self._trk_y = 0.55 * my + 0.45 * self._trk_y
        self._trk_t = ahora
        # Adelanto de ~50 ms: se apunta a donde *va* el blanco, no donde estaba.
        pred_x = self._trk_x + self._trk_vx * 0.05
        pred_y = self._trk_y + self._trk_vy * 0.05
        error_x = (pred_x - lado * 0.5) / (lado * 0.5)
        error_y = (pred_y - lado * 0.45) / (lado * 0.5)
        # Ganancia PD: proporcional al error + freno por velocidad del blanco.
        gx = error_x * 26.0 + (self._trk_vx / max(1.0, lado)) * 6.0
        gy = error_y * 26.0 + (self._trk_vy / max(1.0, lado)) * 6.0
        dx = int(max(-48.0, min(48.0, gx)))
        dy = int(max(-48.0, min(48.0, gy)))
        centrado = abs(error_x) < 0.10 and abs(error_y) < 0.15
        # Disciplina de fuego estilo PUBG: nada de mantener el gatillo pegado;
        # solo dispara tras 3 tics centrado y con confianza decente.
        self._trk_centrado = self._trk_centrado + 1 if centrado else 0
        disparar = self._trk_centrado >= 3 and float(mejor["conf"]) >= 0.40
        if disparar and not self._trk_disparando:
            eventos = [("mouse", MOUSEEVENTF_LEFTDOWN)]
        elif not disparar and self._trk_disparando:
            eventos = [("mouse", MOUSEEVENTF_LEFTUP)]
        else:
            eventos = []
        self._trk_disparando = disparar
        return {"mouse": (dx, dy), "eventos": eventos,
                "pad": {"izq": (0.0, 0.0), "der": (max(-1.0, min(1.0, error_x)),
                                                  max(-1.0, min(1.0, error_y))),
                        "gatillos": (0.0, 1.0 if disparar else 0.0),
                        "botones": ("RIGHT_THUMB",) if disparar else ()}}

    # -- etapa 5: un paso completo ---------------------------------------
    def _paso(self) -> dict:
        t_ini = time.perf_counter_ns()
        estado = self._leer_estado()
        if estado == "pausa":
            if self._trk_disparando:
                # Nunca dejar el clic pegado al pausar.
                self._control._aplicar({"mouse": (0, 0),
                                        "eventos": [("mouse", MOUSEEVENTF_LEFTUP)]})
                self._trk_disparando = False
            self._trk_x = self._trk_y = None
            self._trk_centrado = 0
            time.sleep(PAUSA_S)
            total = (time.perf_counter_ns() - t_ini) / 1e6
            return {"t_captura_ms": 0.0, "t_roi_ms": 0.0, "t_inferencia_ms": 0.0,
                    "t_input_ms": 0.0, "total_ms": total}
        t_cap0 = time.perf_counter_ns()
        frame = self._captura.leer(timeout=0.05) if self._captura else None
        t_captura = (time.perf_counter_ns() - t_cap0) / 1e6
        if frame is None:
            time.sleep(0.0005)
            return {"t_captura_ms": 0.0, "t_roi_ms": 0.0, "t_inferencia_ms": 0.0,
                    "t_input_ms": 0.0,
                    "total_ms": (time.perf_counter_ns() - t_ini) / 1e6}
        entrada, t_roi = self._roi_a_tensor(frame)
        detecciones, t_inf = self._inferir(entrada)
        acciones = self._decidir(estado, detecciones)
        t_input = self._control._aplicar(acciones)
        self._ultimo_frame = frame
        total = (time.perf_counter_ns() - t_ini) / 1e6
        return {"t_captura_ms": t_captura, "t_roi_ms": t_roi,
                "t_inferencia_ms": t_inf, "t_input_ms": t_input, "total_ms": total,
                "detecciones": len(detecciones)}

    # -- telemetria -------------------------------------------------------
    def _vram_mb(self) -> float:
        if _HAS_TORCH and torch.cuda.is_available():
            try:
                return float(torch.cuda.memory_allocated() / (1024 ** 2))
            except Exception:  # noqa: BLE001
                pass
        if _HAS_PYNVML:
            try:
                pynvml.nvmlInit()
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                info = pynvml.nvmlDeviceGetMemoryInfo(handle)
                return float(info.used / (1024 ** 2))
            except Exception:  # noqa: BLE001
                pass
        return 0.0

    def _ram_mb(self) -> float:
        if _HAS_PSUTIL:
            try:
                if self._psutil_proc is None:
                    self._psutil_proc = psutil.Process()
                return float(self._psutil_proc.memory_info().rss / (1024 ** 2))
            except Exception:  # noqa: BLE001
                pass
        return 0.0

    def _registrar(self, muestra: dict) -> None:
        """Actualiza telemetria. Lo caro (vram/ram/percentiles) va a 4 Hz."""
        self._frames += 1
        total = float(muestra.get("total_ms", 0.0))
        ahora = time.perf_counter()
        self._n_ventana += 1
        dt = ahora - self._t_ventana
        if dt >= 0.5:
            self._fps_ventana = self._n_ventana / dt
            self._t_ventana = ahora
            self._n_ventana = 0
        if self._captura is not None:
            perdidos = (int(self._captura.producidos) - self._base_producidos
                        - self._frames)
            if perdidos > self._dropped:
                self._dropped = perdidos
        publicar = (ahora - self._t_publicado) >= (1.0 / self.telemetry_hz)
        publicar_frame = (ahora - self._t_frame_shm) >= 0.5
        instantanea = None
        with self._lock:
            self._muestras.append(total)
            tel = self._telemetria
            tel.update({
                "t_captura_ms": float(muestra.get("t_captura_ms", 0.0)),
                "t_roi_ms": float(muestra.get("t_roi_ms", 0.0)),
                "t_inferencia_ms": float(muestra.get("t_inferencia_ms", 0.0)),
                "t_input_ms": float(muestra.get("t_input_ms", 0.0)),
                "total_ms": total,
                "fps_reales": round(float(self._fps_ventana), 2),
                "frames": float(self._frames),
                "dropped": float(self._dropped),
                "estado": self._estado,
                "perfil": self._perfil,
                "backend_captura": self._backend_captura(),
                "backend_inferencia": getattr(self._backend, "nombre", "none"),
                "ts": time.time(),
                "dry_run": self._dry_run_forzado,
            })
            if publicar:
                self._t_publicado = ahora
                self._p95 = _percentil(self._muestras, 95)
                self._p99 = _percentil(self._muestras, 99)
                tel["vram_mb"] = self._vram_mb()
                tel["ram_mb"] = self._ram_mb()
                instantanea = dict(tel)
        if instantanea is not None:
            self._publicar_telemetria(instantanea)
        if publicar_frame:
            self._t_frame_shm = ahora
            self._publicar_frame()

    def _publicar_telemetria(self, tel: dict) -> None:
        if self._shm is None:
            return
        self._shm.escribir_telemetria([
            tel["t_captura_ms"], tel["t_roi_ms"], tel["t_inferencia_ms"],
            tel["t_input_ms"], tel["total_ms"], tel["fps_reales"],
            tel["vram_mb"], tel["ram_mb"], tel["frames"], tel["dropped"],
            float(ESTADOS.get(self._estado, 0)), float(self._frames), 0.0, 0.0, 0.0, 0.0,
        ])

    def _publicar_frame(self) -> None:
        if self._shm is None or self._ultimo_frame is None:
            return
        try:
            imagen = _redimensionar(self._ultimo_frame, SHM_FRAME_W, SHM_FRAME_H)
            if imagen.ndim == 2:
                imagen = np.repeat(imagen[..., None], 3, axis=2)
            self._shm.escribir_frame(np.ascontiguousarray(imagen[..., :3]),
                                     ESTADOS.get(self._estado, 0))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("frame shm: %s", exc)

    # -- bucle ------------------------------------------------------------
    def _bucle(self) -> None:
        # El primer kernel CUDA en un hilo nuevo cuesta ~1 s: se paga aqui.
        self._calentar(2)
        # 1 ms de intervalo de conmutacion: el hilo de captura retiene el GIL
        # y sin esto el bucle pierde ~40% de sus despertares.
        switch_previo = sys.getswitchinterval()
        sys.setswitchinterval(0.001)
        try:
            self._bucle_interno()
        finally:
            sys.setswitchinterval(switch_previo)
        self._publicar_frame()

    def _bucle_interno(self) -> None:
        presupuesto_s = 1.0 / float(self.target_fps)
        siguiente = time.perf_counter()
        while not self._parar.is_set():
            try:
                muestra = self._paso()
            except Exception as exc:  # noqa: BLE001
                LOG.exception("paso fallido: %s", exc)
                time.sleep(0.001)
                continue
            if muestra is not None:
                self._registrar(muestra)
            siguiente += presupuesto_s
            atraso = time.perf_counter() - siguiente
            if atraso > presupuesto_s * 3:
                siguiente = time.perf_counter()  # no acumular deriva si se atrasa
            elif atraso < 0:
                time.sleep(-atraso if -atraso < 0.003 else 0.002)

    # -- benchmark --------------------------------------------------------
    def benchmark(self, duration_s: float = 5.0) -> dict:
        """Corre el pipeline completo en dry-run y devuelve metricas + p50/p95/p99.

        Durante el benchmark se fuerza estado ``combate`` para medir la ruta
        completa; ``set_state`` no se altera de forma permanente.
        """
        duracion = max(0.2, float(duration_s))
        previo = self._estado
        previo_perfil = self._perfil
        previo_dry = self._dry_run_forzado
        self._dry_run_forzado = True
        self._control = _ControlSalida(dry_run=True)
        self._estado = "combate"
        muestras: dict[str, list[float]] = {k: [] for k in (
            "t_captura_ms", "t_roi_ms", "t_inferencia_ms", "t_input_ms", "total_ms")}
        presupuesto_s = 1.0 / float(self.target_fps)
        resultado: dict = {}
        arranque: dict = {}
        t_inicio = time.perf_counter()
        try:
            self._asegurar()
            self._estado = "combate"
            self._actualizar_backends()
            if not self._corriendo:
                self._calentar()
            arranque = self._resumen_arranque()
            self._frames = 0
            self._dropped = 0
            self._base_producidos = (int(self._captura.producidos)
                                     if self._captura else 0)
            t_inicio = time.perf_counter()  # tras la carga: mide solo el bucle
            t_fin = t_inicio + duracion
            siguiente = time.perf_counter()
            while time.perf_counter() < t_fin:
                muestra = self._paso()
                if muestra is None:
                    continue
                for clave in muestras:
                    muestras[clave].append(float(muestra.get(clave, 0.0)))
                self._registrar(muestra)
                siguiente += presupuesto_s
                atraso = time.perf_counter() - siguiente
                if atraso < 0:
                    time.sleep(min(-atraso, 0.002))
                elif atraso > presupuesto_s * 3:
                    siguiente = time.perf_counter()
            transcurrido = max(1e-9, time.perf_counter() - t_inicio)
            totales = muestras["total_ms"]
            tel = self.telemetry
            tel.update({
                "t_captura_ms": round(_media(muestras["t_captura_ms"]), 4),
                "t_roi_ms": round(_media(muestras["t_roi_ms"]), 4),
                "t_inferencia_ms": round(_media(muestras["t_inferencia_ms"]), 4),
                "t_input_ms": round(_media(muestras["t_input_ms"]), 4),
                "total_ms": round(_media(totales), 4),
                "fps_reales": round(len(totales) / transcurrido, 2),
                "frames": float(self._frames),
                "dropped": float(self._dropped),
                "estado": self._estado,
                "perfil": self._perfil,
                "backend_captura": tel.get("backend_captura", "null"),
                "backend_inferencia": tel.get("backend_inferencia", "none"),
                "vram_mb": round(self._vram_mb(), 2),
                "ram_mb": round(self._ram_mb(), 2),
                "ts": time.time(),
                "dry_run": True,
                "p50": round(_percentil(totales, 50), 4),
                "p95": round(_percentil(totales, 95), 4),
                "p99": round(_percentil(totales, 99), 4),
            })
            resultado = {k: tel[k] for k in CLAVES_TELEMETRIA}
            resultado.update({"p50": tel["p50"], "p95": tel["p95"], "p99": tel["p99"],
                              "arranque": arranque})
            with self._lock:
                self._telemetria.update({k: tel[k] for k in CLAVES_TELEMETRIA})
        finally:
            self._estado = previo
            self._perfil = previo_perfil
            self._dry_run_forzado = previo_dry
            self._control = _ControlSalida(dry_run=previo_dry)
            if not self._corriendo and self._captura is not None:
                self._captura.detener()
                self._captura = None
        return resultado

    def _resumen_arranque(self) -> dict:
        cap = self._backend_captura()
        inf = getattr(self._backend, "nombre", "none")
        real = cap != "null" and inf != "none"
        notas = list(self._notas)
        if inf == "none":
            notas.append("inferencia degradada a none: solo captura+preprocesado")
        if cap == "null":
            notas.append("captura sintetica: mejorcam no disponible")
        return {
            "modo": "real" if real else "degradado",
            "backend_captura": cap,
            "backend_inferencia": inf,
            "gpu": (torch.cuda.get_device_name(0)
                    if _HAS_TORCH and torch.cuda.is_available() else None),
            "dry_run": True,
            "notas": notas,
        }


def _media(valores: Sequence[float]) -> float:
    return float(sum(valores) / len(valores)) if valores else 0.0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _configurar_logging(verbose: bool = False) -> None:
    nivel = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=nivel, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    LOG.setLevel(nivel)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m matick_cloud.vision_300hz_engine",
        description="Cerebelo 300 Hz: captura DXGI + inferencia CUDA + control (dry-run).")
    parser.add_argument("--benchmark", action="store_true",
                        help="mide el pipeline en dry-run y devuelve JSON/metricas")
    parser.add_argument("--seconds", type=float, default=3.0,
                        help="duracion del benchmark o de la corrida")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
    parser.add_argument("--no-dry-run", dest="dry_run", action="store_false",
                        help="HABILITA input real (vgamepad/SendInput)")
    parser.add_argument("--json", action="store_true", help="salida JSON pura")
    parser.add_argument("--profile", default="combate", choices=list(PERFILES))
    parser.add_argument("--fps", type=int, default=300)
    parser.add_argument("--roi", type=int, default=ROI_DEFECTO)
    parser.add_argument("--monitor", type=int, default=0)
    parser.add_argument("--engine", default=None, help="ruta a .engine TensorRT")
    parser.add_argument("--model", default=None, help="ruta a pesos YOLO .pt")
    parser.add_argument("--no-ipc", dest="ipc", action="store_false",
                        help="desactiva shm (matick_300hz_*)")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    _configurar_logging(args.verbose)
    motor = Vision300HzEngine(
        target_fps=args.fps, roi_size=args.roi, monitor_index=args.monitor,
        dry_run=args.dry_run, engine_path=args.engine, model_path=args.model,
        ipc=args.ipc, profile=args.profile)

    if args.benchmark:
        try:
            resultado = motor.benchmark(args.seconds)
        finally:
            motor.stop()
        if args.json:
            print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str))
        else:
            print("== Cerebelo 300 Hz (benchmark dry-run) ==")
            for clave in CLAVES_TELEMETRIA:
                print(f"{clave:>18}: {resultado.get(clave)}")
            print(f"{'p50/p95/p99':>18}: {resultado['p50']} / "
                  f"{resultado['p95']} / {resultado['p99']} ms")
            print(f"{'arranque':>18}: {resultado['arranque']['modo']}")
        return 0

    codigo = 0
    try:
        motor.start()
        t_fin = time.perf_counter() + max(0.1, args.seconds)
        while time.perf_counter() < t_fin:
            time.sleep(0.1)
    except KeyboardInterrupt:
        codigo = 130
    finally:
        motor.stop()
    if args.json:
        print(json.dumps(motor.telemetry, ensure_ascii=False, indent=2, default=str))
    return codigo


if __name__ == "__main__":
    sys.exit(main())
