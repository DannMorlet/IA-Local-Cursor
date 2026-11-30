"""Cliente bajo demanda de seguimiento de manos y rostro para el HUD J.A.R.V.I.S. Mark 59.

Usa `manos_worker.py` (ONNX CPU, 0 VRAM) + `camara_rostros.DetectorRostros()` (YuNet ONNX).
Se apaga automáticamente tras 90 s sin actividad para consumir 0 RAM/CPU cuando el HUD está cerrado.
"""
from __future__ import annotations

import atexit
import io
import json
import math
import os
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image

from . import camara_rostros, camara_webcam, gpu_ram_tuner

RAIZ = Path(__file__).resolve().parents[3]
PY_MANOS = RAIZ / "tools" / "diseno-3d" / "hunyuan3d-venv" / "Scripts" / "python.exe"
WORKER = Path(__file__).with_name("manos_worker.py")
PALM_ONNX = Path(__file__).with_name("modelos") / "palm_detection_mediapipe_2023feb.onnx"
HAND_ONNX = Path(__file__).with_name("modelos") / "handpose_estimation_mediapipe_2023feb.onnx"
ANCHORS_NPY = Path(__file__).with_name("modelos") / "palm_anchors.npy"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_IDLE_TIMEOUT_S = 90.0
_LOCK = threading.Lock()
_PROC: subprocess.Popen | None = None
_LAST_USED = 0.0
_FAIL_COUNT = 0
_BLOCKED_UNTIL = 0.0
_REAPER_THREAD: threading.Thread | None = None

# Estado de histéresis y retención de gestos por sesión HUD
_STATE_LOCK = threading.Lock()
_GESTURE_STATE: dict[str, Any] = {
    "ultimo_gesto": "none",
    "racha": 0,
    "estable": "none",
    "thumbs_inicio": 0.0,
    "thumbs_disparado": False,
    "fist_disparado": False,
    "prev_wrist": None,
    "ultimo_swipe_ts": 0.0,
    "prev_pinch_xy": None,
}


def disponible() -> bool:
    return (
        PY_MANOS.is_file()
        and WORKER.is_file()
        and PALM_ONNX.is_file()
        and HAND_ONNX.is_file()
        and ANCHORS_NPY.is_file()
    )


def cerrar_worker() -> None:
    global _PROC
    with _LOCK:
        proc = _PROC
        _PROC = None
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
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass


atexit.register(cerrar_worker)


def _reap_loop() -> None:
    global _REAPER_THREAD
    while True:
        time.sleep(10.0)
        with _LOCK:
            if _PROC is None or _PROC.poll() is not None:
                _REAPER_THREAD = None
                return
            inactivo = time.monotonic() - _LAST_USED
        if inactivo >= _IDLE_TIMEOUT_S:
            cerrar_worker()
            with _LOCK:
                _REAPER_THREAD = None
            return


def _asegurar_worker() -> subprocess.Popen | None:
    global _PROC, _LAST_USED, _FAIL_COUNT, _BLOCKED_UNTIL, _REAPER_THREAD
    if not disponible():
        return None
    if _PROC is not None and _PROC.poll() is None:
        _LAST_USED = time.monotonic()
        return _PROC
    if time.monotonic() < _BLOCKED_UNTIL:
        return None
    try:
        proc = subprocess.Popen(
            [str(PY_MANOS), "-u", str(WORKER), str(PALM_ONNX), str(HAND_ONNX), str(ANCHORS_NPY)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=gpu_ram_tuner.configurar_cache_dram_nvme(RAIZ, dict(os.environ)),
            creationflags=_SIN_VENTANA,
        )
        saludo = proc.stdout.readline() if proc.stdout else b""
        if not saludo or b'"listo"' not in saludo:
            proc.kill()
            _FAIL_COUNT += 1
            _BLOCKED_UNTIL = time.monotonic() + min(10.0, 2.0 * _FAIL_COUNT)
            return None
        _PROC = proc
        _FAIL_COUNT = 0
        _LAST_USED = time.monotonic()
        if _REAPER_THREAD is None or not _REAPER_THREAD.is_alive():
            _REAPER_THREAD = threading.Thread(target=_reap_loop, daemon=True, name="MatickManosIdle")
            _REAPER_THREAD.start()
        return proc
    except OSError:
        _FAIL_COUNT += 1
        _BLOCKED_UNTIL = time.monotonic() + 5.0
        return None


def detectar_manos_imagen(rgb_img: Image.Image) -> list[dict[str, Any]]:
    """Envía una imagen PIL RGB al worker de manos y devuelve hasta 2 manos con 21 puntos."""
    img = rgb_img if rgb_img.mode == "RGB" else rgb_img.convert("RGB")
    w, h = img.size
    if w > 640 or h > 480:
        scale = min(640 / max(1, w), 480 / max(1, h))
        img = img.resize((max(32, int(w * scale)), max(32, int(h * scale))), Image.Resampling.BILINEAR)
        w, h = img.size
    raw = img.tobytes()
    with _LOCK:
        proc = _asegurar_worker()
        if proc is None or proc.stdin is None or proc.stdout is None:
            return []
        try:
            proc.stdin.write(struct.pack("<HH", w, h) + raw)
            proc.stdin.flush()
            linea = proc.stdout.readline()
            if not linea:
                raise OSError("Worker cerró stdout")
            data = json.loads(linea.decode("utf-8"))
            return list(data.get("manos") or [])
        except (OSError, ValueError):
            cerrar_worker()
            return []


def _dist2d(a: list[float], b: list[float]) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def clasificar_gesto_raw(puntos: list[list[float]]) -> dict[str, Any]:
    """Clasifica el gesto instantáneo de 21 landmarks MediaPipe (x, y normalizados)."""
    if len(puntos) < 21:
        return {"gesto": "none", "pinch_dist": 1.0, "cursor": [0.5, 0.5], "dedos": []}

    wrist = puntos[0]
    escala_palma = max(0.04, _dist2d(wrist, puntos[9]))

    # Pulgar: punta(4) lejos de la base del meñique(17) y por encima de articulación(3)
    pulgar_abierto = (_dist2d(puntos[4], puntos[17]) / escala_palma) > 1.05 and (_dist2d(puntos[4], puntos[5]) / escala_palma) > 0.45
    # Dedos índice(8/6), medio(12/10), anular(16/14), meñique(20/18) por distancia radial a muñeca
    dedos_ext = [pulgar_abierto]
    for tip_i, pip_i in ((8, 6), (12, 10), (16, 14), (20, 18)):
        d_tip = _dist2d(wrist, puntos[tip_i])
        d_pip = _dist2d(wrist, puntos[pip_i])
        dedos_ext.append(d_tip > d_pip * 1.12)

    pinch_dist = _dist2d(puntos[4], puntos[8]) / escala_palma
    cursor = [round(float(puntos[8][0]), 4), round(float(puntos[8][1]), 4)]

    idx, mid, ring, pinky = dedos_ext[1], dedos_ext[2], dedos_ext[3], dedos_ext[4]
    total_4 = int(idx) + int(mid) + int(ring) + int(pinky)

    # Pulgar arriba: pulgar extendido hacia arriba (y[4] < y[2]) y los otros 4 cerrados
    if pulgar_abierto and total_4 == 0 and (puntos[4][1] < puntos[2][1] - 0.15 * escala_palma):
        gesto = "thumbs_up"
    elif pinch_dist < 0.34 and (mid or not idx):
        gesto = "pinch"
    elif total_4 == 0 and not pulgar_abierto:
        gesto = "fist"
    elif idx and not mid and not ring and not pinky:
        gesto = "point"
    elif idx and mid and not ring and not pinky:
        gesto = "two_fingers"
    elif total_4 >= 4:
        gesto = "open_palm"
    elif total_4 >= 3:
        gesto = "open_palm"
    else:
        gesto = "point" if idx else "none"

    return {
        "gesto": gesto,
        "pinch_dist": round(pinch_dist, 3),
        "cursor": cursor,
        "dedos": dedos_ext,
    }


def actualizar_estado_gestos(manos: list[dict[str, Any]], ahora: float | None = None) -> dict[str, Any]:
    """Aplica histéresis de 2-3 cuadros, deltas de rotación/swipe y carga de 2 s para imprimir."""
    t = time.monotonic() if ahora is None else ahora
    with _STATE_LOCK:
        st = _GESTURE_STATE
        if not manos:
            st["ultimo_gesto"] = "none"
            st["racha"] = 0
            st["estable"] = "none"
            st["thumbs_inicio"] = 0.0
            st["thumbs_disparado"] = False
            st["fist_disparado"] = False
            st["prev_wrist"] = None
            st["prev_pinch_xy"] = None
            return {
                "gesto": "none",
                "cursor": [0.5, 0.5],
                "hold_progress": 0.0,
                "trigger_print": False,
                "trigger_select": False,
                "swipe": None,
                "pinch_delta": [0.0, 0.0],
            }

        mano = manos[0]
        raw = clasificar_gesto_raw(mano.get("puntos") or [])
        g_raw = raw["gesto"]

        if g_raw == st["ultimo_gesto"]:
            st["racha"] += 1
        else:
            st["ultimo_gesto"] = g_raw
            st["racha"] = 1

        umbral_racha = 2 if g_raw in ("pinch", "point", "two_fingers") else 3
        if st["racha"] >= umbral_racha:
            st["estable"] = g_raw
        estable = st["estable"]

        # Detección de swipe vertical rápido con mano abierta o apuntando
        wrist_xy = (mano.get("puntos") or [[0.5, 0.5]])[0][:2]
        swipe = None
        if st["prev_wrist"] is not None and (t - st["ultimo_swipe_ts"]) > 0.55 and estable in ("open_palm", "point"):
            dy = float(wrist_xy[1]) - float(st["prev_wrist"][1])
            if dy < -0.11:
                swipe = "swipe_up"
                st["ultimo_swipe_ts"] = t
            elif dy > 0.11:
                swipe = "swipe_down"
                st["ultimo_swipe_ts"] = t
        st["prev_wrist"] = list(wrist_xy)

        # Delta de rotación con pellizco (pinch)
        pinch_delta = [0.0, 0.0]
        cursor = raw["cursor"]
        if estable == "pinch":
            if st["prev_pinch_xy"] is not None:
                pinch_delta = [
                    round(cursor[0] - st["prev_pinch_xy"][0], 4),
                    round(cursor[1] - st["prev_pinch_xy"][1], 4),
                ]
            st["prev_pinch_xy"] = list(cursor)
        else:
            st["prev_pinch_xy"] = None

        # Selección única al cerrar puño
        trigger_select = False
        if estable == "fist":
            if not st["fist_disparado"]:
                trigger_select = True
                st["fist_disparado"] = True
        else:
            st["fist_disparado"] = False

        # Anillo de carga 2.0 s para confirmar impresión con pulgar arriba (thumbs_up)
        hold_progress = 0.0
        trigger_print = False
        if estable == "thumbs_up":
            if st["thumbs_inicio"] <= 0.0:
                st["thumbs_inicio"] = t
            elapsed = t - st["thumbs_inicio"]
            hold_progress = min(1.0, round(elapsed / 2.0, 3))
            if elapsed >= 2.0 and not st["thumbs_disparado"]:
                trigger_print = True
                st["thumbs_disparado"] = True
        else:
            st["thumbs_inicio"] = 0.0
            st["thumbs_disparado"] = False

        return {
            "gesto": estable,
            "gesto_raw": g_raw,
            "cursor": cursor,
            "pinch_dist": raw["pinch_dist"],
            "pinch_delta": pinch_delta,
            "hold_progress": hold_progress,
            "trigger_print": trigger_print,
            "trigger_select": trigger_select,
            "swipe": swipe,
        }


def track_frame(datos_root: Path) -> dict[str, Any]:
    """Captura un cuadro actual de la webcam y devuelve rostro + manos + gesto estabilizado."""
    datos_root = Path(datos_root)
    if not camara_webcam.activa(datos_root):
        return {
            "ok": False,
            "motivo": "webcam_desactivada",
            "mensaje": camara_webcam.DESACTIVADA,
            "rostro": None,
            "manos": [],
            "control": actualizar_estado_gestos([]),
        }

    jpg = camara_webcam.VIVO.ultimo_frame(max_edad_s=1.5)
    if not jpg:
        try:
            jpg = camara_webcam.capturar_frame(datos_root)
        except Exception as exc:
            return {
                "ok": False,
                "motivo": "sin_frame",
                "mensaje": str(exc)[:180],
                "rostro": None,
                "manos": [],
                "control": actualizar_estado_gestos([]),
            }

    try:
        im = Image.open(io.BytesIO(jpg)).convert("RGB")
    except OSError:
        return {
            "ok": False,
            "motivo": "frame_invalido",
            "rostro": None,
            "manos": [],
            "control": actualizar_estado_gestos([]),
        }

    rostro = None
    if camara_rostros.disponible():
        try:
            r = camara_rostros.DetectorRostros().detectar(im, min_score=0.52)
            if r and "bbox" in r:
                rostro = {"bbox": r["bbox"], "score": round(float(r.get("score", 0.0)), 3)}
        except Exception:
            rostro = None

    manos = detectar_manos_imagen(im)
    control = actualizar_estado_gestos(manos)
    return {
        "ok": True,
        "ts": round(time.time(), 3),
        "rostro": rostro,
        "manos": manos,
        "control": control,
        "worker_disponible": disponible(),
    }
