"""Cliente ligero de detección de rostros en tiempo real (YuNet ONNX vía worker persistente).

Permite que el seguimiento de cámara centre caras/rostros (ojos y nariz) a ~15 Hz sin bloquear el hilo
principal ni instalar librerías pesadas dentro de Python 3.15.
"""
from __future__ import annotations

import atexit
import json
import os
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image

from . import gpu_ram_tuner
from .camara_ip import RAIZ

PY_ORT = RAIZ / "Mascotas" / "mini-matick" / "voz" / "venv" / "Scripts" / "python.exe"
WORKER = Path(__file__).with_name("rostros_worker.py")
MODELO = Path(__file__).with_name("modelos") / "face_detection_yunet_2023mar.onnx"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_POOL_LOCK = threading.Lock()
_POOL_PROC: subprocess.Popen | None = None
_POOL_FALLOS = 0
_POOL_BLOQUEADO_HASTA = 0.0


def _cerrar_pool() -> None:
    global _POOL_PROC
    with _POOL_LOCK:
        proc = _POOL_PROC
        _POOL_PROC = None
    if proc is not None and proc.poll() is None:
        try:
            if proc.stdin:
                proc.stdin.write(struct.pack("<HH", 0, 0))
                proc.stdin.flush()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()


atexit.register(_cerrar_pool)


def disponible() -> bool:
    return PY_ORT.is_file() and WORKER.is_file() and MODELO.is_file()


def precalentar() -> bool:
    """Arranca en segundo plano el worker YuNet compartido para eliminar el retardo inicial."""
    det = DetectorRostros()
    with _POOL_LOCK:
        return det._asegurar_worker() is not None


def elegir_rostro(
    rostros: list[dict[str, Any]],
    pred_norm: tuple[float, float] | None = None,
) -> dict[str, Any] | None:
    """Elige el rostro principal (cercano al rastreo predicho o el más grande y nítido)."""
    if not rostros:
        return None
    if len(rostros) == 1:
        return rostros[0]
    if pred_norm is not None:
        px, py = pred_norm
        return max(
            rostros,
            key=lambda r: float(r["score"]) + 0.5 * float(r["h"]) - 1.3 * ((float(r["cx"]) - px) ** 2 + (float(r["cy"]) - py) ** 2) ** 0.5,
        )
    return max(rostros, key=lambda r: float(r["score"]) * (0.35 + 4.0 * float(r["h"])))


class DetectorRostros:
    """Envía cuadros RGB al worker YuNet persistente compartido y devuelve el rostro principal."""

    def _asegurar_worker(self) -> subprocess.Popen | None:
        global _POOL_PROC, _POOL_FALLOS, _POOL_BLOQUEADO_HASTA
        if not disponible():
            return None
        if _POOL_PROC is not None and _POOL_PROC.poll() is None:
            return _POOL_PROC
        if time.monotonic() < _POOL_BLOQUEADO_HASTA:
            return None
        try:
            proc = subprocess.Popen(
                [str(PY_ORT), "-u", str(WORKER), str(MODELO)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=gpu_ram_tuner.configurar_cache_dram_nvme(RAIZ, dict(os.environ)),
                creationflags=_SIN_VENTANA,
            )
            saludo = proc.stdout.readline() if proc.stdout else b""
            if not saludo or b'"listo"' not in saludo:
                proc.kill()
                _POOL_FALLOS += 1
                _POOL_BLOQUEADO_HASTA = time.monotonic() + min(10.0, 1.5 * _POOL_FALLOS)
                return None
            _POOL_PROC = proc
            _POOL_FALLOS = 0
            return proc
        except OSError:
            _POOL_FALLOS += 1
            _POOL_BLOQUEADO_HASTA = time.monotonic() + 5.0
            return None

    def detectar(
        self,
        rgb_img: Image.Image,
        pred_norm: tuple[float, float] | None = None,
        min_score: float = 0.55,
    ) -> dict[str, Any] | None:
        """Detecta rostros en una imagen PIL RGB (idealmente 640x360). Devuelve el rostro elegido o None."""
        img = rgb_img if rgb_img.mode == "RGB" else rgb_img.convert("RGB")
        w, h = img.size
        if w > 640 or h > 640:
            img = img.resize((640, int(round(h * 640 / max(1, w)))), Image.Resampling.BILINEAR)
            w, h = img.size
        raw = img.tobytes()
        with _POOL_LOCK:
            proc = self._asegurar_worker()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(struct.pack("<HH", w, h) + raw)
                proc.stdin.flush()
                linea = proc.stdout.readline()
                if not linea:
                    raise OSError("Worker cerró stdout")
                data = json.loads(linea.decode("utf-8"))
                rostros = [r for r in (data.get("rostros") or []) if float(r.get("score", 0.0)) >= min_score]
                return elegir_rostro(rostros, pred_norm=pred_norm)
            except (OSError, ValueError):
                _cerrar_pool()
                return None

    def cerrar(self, forzar: bool = False) -> None:
        """Mantiene caliente el worker compartido entre sesiones salvo que se indique `forzar=True`."""
        if forzar:
            _cerrar_pool()
