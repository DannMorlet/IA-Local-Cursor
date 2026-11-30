"""Worker persistente de detección de rostros con YuNet (ONNX Runtime + NumPy).

Se ejecuta en el entorno con `onnxruntime` y `numpy` (`Mascotas\\mini-matick\\voz\\venv`).
Protocolo binario por tubería:
- Entrada (stdin.buffer): `<HH` (ancho, alto) + `ancho * alto * 3` bytes RGB24. (`ancho == 0` o EOF termina.)
- Salida (stdout.buffer): una línea JSON con lista de rostros ordenados por confianza/tamaño.
"""
from __future__ import annotations

import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort

MODELO = Path(__file__).resolve().parent / "modelos" / "face_detection_yunet_2023mar.onnx"
IN_W = 640
IN_H = 640
STRIDES = (8, 16, 32)
SCORE_MIN = 0.42
NMS_IOU = 0.35


def _leer_exacto(buf, n: int) -> bytes:
    trozos = []
    restante = n
    while restante > 0:
        b = buf.read(restante)
        if not b:
            return b""
        trozos.append(b)
        restante -= len(b)
    return b"".join(trozos)


def _nms(cajas: np.ndarray, scores: np.ndarray, iou_umbral: float) -> list[int]:
    if len(cajas) == 0:
        return []
    x1, y1, x2, y2 = cajas[:, 0], cajas[:, 1], cajas[:, 2], cajas[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    orden = scores.argsort()[::-1]
    elegidos = []
    while orden.size > 0:
        i = int(orden[0])
        elegidos.append(i)
        if orden.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[orden[1:]])
        yy1 = np.maximum(y1[i], y1[orden[1:]])
        xx2 = np.minimum(x2[i], x2[orden[1:]])
        yy2 = np.minimum(y2[i], y2[orden[1:]])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[orden[1:]] - inter + 1e-6
        iou = inter / union
        orden = orden[1:][iou <= iou_umbral]
    return elegidos


def _preparar_mallas() -> dict[int, tuple[np.ndarray, np.ndarray]]:
    mallas = {}
    for s in STRIDES:
        cols, rows = IN_W // s, IN_H // s
        gx, gy = np.meshgrid(np.arange(cols, dtype=np.float32), np.arange(rows, dtype=np.float32))
        mallas[s] = (gx.reshape(-1), gy.reshape(-1))
    return mallas


def _decodificar(
    salidas: list[np.ndarray],
    mallas: dict[int, tuple[np.ndarray, np.ndarray]],
    img_w: int,
    img_h: int,
    escala: float,
) -> list[dict[str, float]]:
    cajas_all = []
    scores_all = []
    anclas_all = []
    geos_all = []

    for i, s in enumerate(STRIDES):
        cls = np.clip(salidas[i][0, :, 0], 0.0, 1.0)
        obj = np.clip(salidas[i + 3][0, :, 0], 0.0, 1.0)
        score = np.sqrt(cls * obj)
        mask = score >= SCORE_MIN
        if not np.any(mask):
            continue

        gx, gy = mallas[s]
        gx_m = gx[mask]
        gy_m = gy[mask]
        bb = salidas[i + 6][0, mask, :]
        kp = salidas[i + 9][0, mask, :]
        sc = score[mask]

        cx = (gx_m + bb[:, 0]) * s
        cy = (gy_m + bb[:, 1]) * s
        bw = np.exp(np.clip(bb[:, 2], -8.0, 8.0)) * s
        bh = np.exp(np.clip(bb[:, 3], -8.0, 8.0)) * s

        # Descarta detecciones en la franja negra de padding
        w_in = img_w * escala
        h_in = img_h * escala
        en_cuadro = (cx >= 0.0) & (cx <= w_in) & (cy >= 0.0) & (cy <= h_in) & (bw >= 10.0) & (bh >= 10.0)
        if not np.any(en_cuadro):
            continue

        cx, cy, bw, bh, kp, sc = cx[en_cuadro], cy[en_cuadro], bw[en_cuadro], bh[en_cuadro], kp[en_cuadro], sc[en_cuadro]
        gx_e, gy_e = gx_m[en_cuadro], gy_m[en_cuadro]

        x1 = cx - bw * 0.5
        y1 = cy - bh * 0.5
        x2 = cx + bw * 0.5
        y2 = cy + bh * 0.5

        # Landmarks: 0=ojo der, 1=ojo izq, 2=nariz, 3=comisura der boca, 4=comisura izq boca
        re_x = (gx_e + kp[:, 0]) * s
        re_y = (gy_e + kp[:, 1]) * s
        le_x = (gx_e + kp[:, 2]) * s
        le_y = (gy_e + kp[:, 3]) * s
        nt_x = (gx_e + kp[:, 4]) * s
        nt_y = (gy_e + kp[:, 5]) * s
        mr_x = (gx_e + kp[:, 6]) * s
        mr_y = (gy_e + kp[:, 7]) * s
        ml_x = (gx_e + kp[:, 8]) * s
        ml_y = (gy_e + kp[:, 9]) * s

        ojos_x = 0.5 * (re_x + le_x)
        ojos_y = 0.5 * (re_y + le_y)
        ax = 0.5 * ojos_x + 0.5 * nt_x
        ay = 0.55 * ojos_y + 0.45 * nt_y
        # Respaldo si algún landmark quedó fuera de la caja
        val = (ax >= x1) & (ax <= x2) & (ay >= y1) & (ay <= y2)
        ax = np.where(val, ax, cx)
        ay = np.where(val, ay, y1 + 0.42 * bh)

        dist_ojos = np.maximum(4.0, np.hypot(le_x - re_x, le_y - re_y))
        dist_boca = np.hypot(ml_x - mr_x, ml_y - mr_y)
        boca_cy = 0.5 * (mr_y + ml_y)
        boca_ancho = dist_boca / dist_ojos
        boca_sobre_nariz = (boca_cy - nt_y) / dist_ojos
        nariz_caida = (nt_y - ojos_y) / dist_ojos
        asimetria = np.abs(mr_y - ml_y) / dist_ojos
        roll_rad = np.arctan2(le_y - re_y, le_x - re_x)

        cajas_all.append(np.stack([x1, y1, x2, y2], axis=1))
        scores_all.append(sc)
        anclas_all.append(np.stack([ax, ay, bw, bh], axis=1))
        geos_all.append(np.stack([boca_ancho, boca_sobre_nariz, nariz_caida, asimetria, roll_rad], axis=1))

    if not cajas_all:
        return []

    cajas = np.concatenate(cajas_all, axis=0)
    scores = np.concatenate(scores_all, axis=0)
    anclas = np.concatenate(anclas_all, axis=0)
    geos = np.concatenate(geos_all, axis=0)
    elegidos = _nms(cajas, scores, NMS_IOU)

    salida = []
    w_in = img_w * escala
    h_in = img_h * escala
    for idx in elegidos:
        ax, ay, bw, bh = anclas[idx]
        x1, y1, x2, y2 = cajas[idx]
        boca_an, boca_nar, nar_cai, asim, roll_r = geos[idx]
        w_frac = float(bw / max(1.0, w_in))
        h_frac = float(bh / max(1.0, h_in))
        tam_ref = max(h_frac, w_frac * 1.15)
        dist_m = max(0.45, min(7.0, 0.21 / max(0.03, tam_ref)))
        salida.append({
            "cx": round(float(ax / max(1.0, w_in) - 0.5), 4),
            "cy": round(float(ay / max(1.0, h_in) - 0.5), 4),
            "w": round(w_frac, 4),
            "h": round(h_frac, 4),
            "score": round(float(scores[idx]), 3),
            "dist_m": round(dist_m, 2),
            "bbox": [
                round(max(0.0, float(x1 / max(1.0, w_in))), 4),
                round(max(0.0, float(y1 / max(1.0, h_in))), 4),
                round(min(1.0, float(x2 / max(1.0, w_in))), 4),
                round(min(1.0, float(y2 / max(1.0, h_in))), 4),
            ],
            "geo": {
                "boca_ancho": round(float(boca_an), 4),
                "boca_nariz": round(float(boca_nar), 4),
                "nariz_caida": round(float(nar_cai), 4),
                "asimetria": round(float(asim), 4),
                "roll_deg": round(float(math.degrees(roll_r)), 2),
                "aspecto": round(float(bh / max(1.0, bw)), 3),
            },
        })
    return salida


def main() -> int:
    ruta_modelo = Path(sys.argv[1]) if len(sys.argv) > 1 else MODELO
    if not ruta_modelo.is_file():
        sys.stderr.write("Falta modelo YuNet: %s\n" % ruta_modelo)
        return 2

    opts = ort.SessionOptions()
    p_hilos = int(os.environ.get("MATICK_CPU_PCORES") or os.environ.get("OMP_NUM_THREADS") or min(6, max(1, (os.cpu_count() or 6) // 2)))
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.intra_op_num_threads = max(1, p_hilos)
    opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = True
    opts.enable_mem_pattern = True
    try:
        opts.add_session_config_entry("session.intra_op.allow_spinning", "1")
    except Exception:  # noqa: BLE001
        pass
    sess = ort.InferenceSession(str(ruta_modelo), sess_options=opts, providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    out_names = [o.name for o in sess.get_outputs()]
    mallas = _preparar_mallas()
    lienzo = np.zeros((1, 3, IN_H, IN_W), dtype=np.float32)

    stdin_b = sys.stdin.buffer
    stdout_b = sys.stdout.buffer
    stdout_b.write(b'{"listo":true}\n')
    stdout_b.flush()

    while True:
        hdr = _leer_exacto(stdin_b, 4)
        if len(hdr) < 4:
            break
        w, h = struct.unpack("<HH", hdr)
        if w == 0 or h == 0:
            break
        raw = _leer_exacto(stdin_b, w * h * 3)
        if len(raw) < w * h * 3:
            break

        rgb = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 3))
        escala = 1.0
        if w > IN_W or h > IN_H:
            paso = max((w + IN_W - 1) // IN_W, (h + IN_H - 1) // IN_H)
            rgb = rgb[::paso, ::paso, :]
            escala = 1.0 / paso
        hh, ww, _ = rgb.shape
        lienzo.fill(0.0)
        # YuNet espera canales BGR en [0, 255] float32
        lienzo[0, 0, :hh, :ww] = rgb[:, :, 2]
        lienzo[0, 1, :hh, :ww] = rgb[:, :, 1]
        lienzo[0, 2, :hh, :ww] = rgb[:, :, 0]

        salidas = sess.run(out_names, {in_name: lienzo})
        rostros = _decodificar(salidas, mallas, w, h, escala)
        stdout_b.write((json.dumps({"rostros": rostros}) + "\n").encode("utf-8"))
        stdout_b.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
