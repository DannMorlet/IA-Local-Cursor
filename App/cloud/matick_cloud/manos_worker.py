"""Worker persistente de seguimiento de manos (21 puntos MediaPipe ONNX en CPU, 0 VRAM).

Lee frames RGB crudos por stdin con encabezado `<HH` (ancho, alto) y responde una
línea JSON por stdout con las manos detectadas (hasta 2), sus 21 puntos normalizados
(x, y, z), handedness y confianza. Si ancho == 0 y alto == 0, termina limpio.
"""
from __future__ import annotations

import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

import cv2 as cv
import numpy as np


class DetectorManosONNX:
    """Ejecuta Palm Detection + HandPose ONNX usando OpenCV DNN en CPU (0 VRAM)."""

    def __init__(self, palm_path: Path, hand_path: Path, anchors_path: Path) -> None:
        self.palm_net = cv.dnn.readNet(str(palm_path))
        self.palm_net.setPreferableBackend(cv.dnn.DNN_BACKEND_OPENCV)
        self.palm_net.setPreferableTarget(cv.dnn.DNN_TARGET_CPU)

        self.hand_net = cv.dnn.readNet(str(hand_path))
        self.hand_net.setPreferableBackend(cv.dnn.DNN_BACKEND_OPENCV)
        self.hand_net.setPreferableTarget(cv.dnn.DNN_TARGET_CPU)

        self.anchors = np.load(str(anchors_path)).astype(np.float32)
        self.palm_size = np.array([192, 192], dtype=np.int32)
        self.hand_size = np.array([224, 224], dtype=np.int32)
        self.palm_out_names = self.palm_net.getUnconnectedOutLayersNames()
        self.hand_out_names = self.hand_net.getUnconnectedOutLayersNames()

    def _detectar_palmas(self, rgb: np.ndarray, score_thr: float = 0.50, nms_thr: float = 0.30) -> np.ndarray:
        h, w = rgb.shape[:2]
        ratio = min(self.palm_size[0] / max(1, h), self.palm_size[1] / max(1, w))
        pad_bias = np.array([0.0, 0.0], dtype=np.float32)
        img = rgb
        if h != self.palm_size[0] or w != self.palm_size[1]:
            rw = max(1, int(w * ratio))
            rh = max(1, int(h * ratio))
            img = cv.resize(rgb, (rw, rh))
            pad_h = int(self.palm_size[0] - rh)
            pad_w = int(self.palm_size[1] - rw)
            left = pad_w // 2
            top = pad_h // 2
            pad_bias[0] = left
            pad_bias[1] = top
            img = cv.copyMakeBorder(img, top, pad_h - top, left, pad_w - left, cv.BORDER_CONSTANT, value=(0, 0, 0))
            pad_bias = (pad_bias / ratio).astype(np.int32)
        blob = (img.astype(np.float32) / 255.0)[np.newaxis, :, :, :]
        self.palm_net.setInput(blob)
        out = self.palm_net.forward(self.palm_out_names)

        score_raw = np.clip(out[1][0, :, 0].astype(np.float64), -30.0, 30.0)
        scores = 1.0 / (1.0 + np.exp(-score_raw))
        box_delta = out[0][0, :, 0:4]
        lm_delta = out[0][0, :, 4:]
        scale = float(max(w, h))

        cxy = box_delta[:, :2] / self.palm_size
        wh = box_delta[:, 2:] / self.palm_size
        xy1 = (cxy - wh / 2.0 + self.anchors) * scale
        xy2 = (cxy + wh / 2.0 + self.anchors) * scale
        boxes = np.concatenate([xy1, xy2], axis=1)
        boxes -= np.array([pad_bias[0], pad_bias[1], pad_bias[0], pad_bias[1]], dtype=np.float32)

        keep = cv.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), score_thr, nms_thr, top_k=4)
        if len(keep) == 0:
            return np.empty((0, 19), dtype=np.float32)
        keep_idx = np.array(keep).reshape(-1)
        sel_scores = scores[keep_idx]
        sel_boxes = boxes[keep_idx]
        sel_lms = (lm_delta[keep_idx].reshape(-1, 7, 2) / self.palm_size) + self.anchors[keep_idx][:, np.newaxis, :]
        sel_lms = sel_lms * scale - pad_bias[np.newaxis, np.newaxis, :]
        return np.c_[sel_boxes.reshape(-1, 4), sel_lms.reshape(-1, 14), sel_scores.reshape(-1, 1)]

    @staticmethod
    def _crop_and_pad(image: np.ndarray, palm_bbox: np.ndarray, for_rotation: bool = False):
        wh_box = palm_bbox[1] - palm_bbox[0]
        shift = np.array([0.0, 0.0] if for_rotation else [0.0, -0.4], dtype=np.float32) * wh_box
        palm_bbox = palm_bbox + shift
        center = np.sum(palm_bbox, axis=0) / 2.0
        wh_box = palm_bbox[1] - palm_bbox[0]
        enlarge = 4.0 if for_rotation else 3.0
        half = wh_box * enlarge / 2.0
        box = np.array([center - half, center + half], dtype=np.int32)
        box[:, 0] = np.clip(box[:, 0], 0, image.shape[1])
        box[:, 1] = np.clip(box[:, 1], 0, image.shape[0])
        crop = image[box[0][1]:box[1][1], box[0][0]:box[1][0], :]
        if crop.size == 0:
            return None, box, np.array([0, 0], dtype=np.int32)
        side = int(np.linalg.norm(crop.shape[:2]) if for_rotation else max(crop.shape[:2]))
        side = max(16, side)
        pad_h = max(0, side - crop.shape[0])
        pad_w = max(0, side - crop.shape[1])
        left = pad_w // 2
        top = pad_h // 2
        crop = cv.copyMakeBorder(crop, top, pad_h - top, left, pad_w - left, cv.BORDER_CONSTANT, value=(0, 0, 0))
        bias = box[0] - np.array([left, top], dtype=np.int32)
        return crop, box, bias

    def _estimar_mano(self, rgb: np.ndarray, palm: np.ndarray, conf_thr: float = 0.55) -> dict[str, Any] | None:
        h_img, w_img = rgb.shape[:2]
        palm_bbox = palm[0:4].reshape(2, 2).copy()
        cropped, palm_bbox, bias = self._crop_and_pad(rgb, palm_bbox, for_rotation=True)
        if cropped is None:
            return None
        palm_bbox = palm_bbox.astype(np.float32) - bias
        palm_lms = palm[4:18].reshape(7, 2).copy() - bias
        p1 = palm_lms[0]
        p2 = palm_lms[2]
        radians = math.pi / 2.0 - math.atan2(-(p2[1] - p1[1]), p2[0] - p1[0])
        radians = radians - 2.0 * math.pi * math.floor((radians + math.pi) / (2.0 * math.pi))
        angle = math.degrees(radians)
        center_pb = np.sum(palm_bbox, axis=0) / 2.0
        rot_mat = cv.getRotationMatrix2D((float(center_pb[0]), float(center_pb[1])), angle, 1.0)
        rot_img = cv.warpAffine(cropped, rot_mat, (cropped.shape[1], cropped.shape[0]))
        hom = np.c_[palm_lms, np.ones(palm_lms.shape[0])]
        rot_lms = np.array([np.dot(hom, rot_mat[0]), np.dot(hom, rot_mat[1])]).T
        rot_pb = np.array([np.amin(rot_lms, axis=0), np.amax(rot_lms, axis=0)], dtype=np.float32)
        hand_crop, rot_pb, _ = self._crop_and_pad(rot_img, rot_pb, for_rotation=False)
        if hand_crop is None:
            return None
        inp = cv.resize(hand_crop, (int(self.hand_size[0]), int(self.hand_size[1])), interpolation=cv.INTER_AREA).astype(np.float32) / 255.0
        self.hand_net.setInput(inp[np.newaxis, :, :, :])
        blob = self.hand_net.forward(self.hand_out_names)
        landmarks, conf_arr, handed_arr, _world = blob
        conf = float(conf_arr[0][0])
        if conf < conf_thr:
            return None

        lms = landmarks[0].reshape(-1, 3).copy()
        wh_rot = rot_pb[1] - rot_pb[0]
        sf = float(max(wh_rot / self.hand_size))
        lms[:, :2] = (lms[:, :2] - self.hand_size / 2.0) * sf
        lms[:, 2] = lms[:, 2] * sf

        coord_rot = cv.getRotationMatrix2D((0.0, 0.0), angle, 1.0)
        rot_pts = np.dot(lms[:, :2], coord_rot[:, :2])
        rot_comp = np.array([[rot_mat[0][0], rot_mat[1][0]], [rot_mat[0][1], rot_mat[1][1]]])
        trans_comp = np.array([rot_mat[0][2], rot_mat[1][2]])
        inv_trans = np.array([-np.dot(rot_comp[0], trans_comp), -np.dot(rot_comp[1], trans_comp)])
        inv_mat = np.c_[rot_comp, inv_trans]
        c_pt = np.append(np.sum(rot_pb, axis=0) / 2.0, 1.0)
        orig_c = np.array([np.dot(c_pt, inv_mat[0]), np.dot(c_pt, inv_mat[1])])
        xy = rot_pts + orig_c + bias

        pts_norm = []
        for idx in range(21):
            nx = float(max(0.0, min(1.0, xy[idx, 0] / max(1, w_img))))
            ny = float(max(0.0, min(1.0, xy[idx, 1] / max(1, h_img))))
            nz = float(round(lms[idx, 2] / max(1, w_img), 5))
            pts_norm.append([round(nx, 4), round(ny, 4), nz])

        xs = [p[0] for p in pts_norm]
        ys = [p[1] for p in pts_norm]
        handed_val = float(handed_arr[0][0])
        return {
            "score": round(conf, 3),
            "lado": "derecha" if handed_val >= 0.5 else "izquierda",
            "bbox": [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)],
            "puntos": pts_norm,
        }

    def detectar(self, rgb: np.ndarray) -> list[dict[str, Any]]:
        palmas = self._detectar_palmas(rgb)
        if len(palmas) == 0:
            return []
        manos: list[dict[str, Any]] = []
        for palm in palmas[:2]:
            m = self._estimar_mano(rgb, palm)
            if m is not None:
                manos.append(m)
        return manos


def _main() -> int:
    if len(sys.argv) < 4:
        sys.stderr.write("Uso: manos_worker.py <palm.onnx> <handpose.onnx> <anchors.npy>\n")
        return 2
    palm_p, hand_p, anc_p = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    detector = DetectorManosONNX(palm_p, hand_p, anc_p)
    sys.stdout.write(json.dumps({"listo": True}) + "\n")
    sys.stdout.flush()

    stdin_buf = sys.stdin.buffer
    while True:
        hdr = stdin_buf.read(4)
        if not hdr or len(hdr) < 4:
            break
        w, h = struct.unpack("<HH", hdr)
        if w == 0 and h == 0:
            break
        need = int(w) * int(h) * 3
        raw = bytearray()
        while len(raw) < need:
            chunk = stdin_buf.read(need - len(raw))
            if not chunk:
                break
            raw.extend(chunk)
        if len(raw) < need:
            break
        rgb = np.frombuffer(bytes(raw), dtype=np.uint8).reshape((h, w, 3))
        manos = detector.detectar(rgb)
        sys.stdout.write(json.dumps({"manos": manos}, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
