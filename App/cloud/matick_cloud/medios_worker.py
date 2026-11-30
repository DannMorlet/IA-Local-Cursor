"""Extractor de cuadros para el índice visual de Matick (corre con runtime\\vision-medios: OpenCV + Pillow).

Órdenes JSON por stdin, una por línea:  {"id": 1, "ruta": "...", "tipo": "imagen"|"video", "cuadros": 4, "lado": 640}
Respuesta por stdout:                   {"id": 1, "ok": true, "cuadros": [{"t": 12.5, "jpg": "<base64>"}], "dur": 61.2, "w": 1920, "h": 1080}
Las imágenes se normalizan a JPEG (así entran WEBP, GIF, BMP, TIFF, HEIC si Pillow lo abre) y se reducen a `lado` píxeles.
Los videos se muestrean en varios puntos (no al inicio, que suele ser negro o un logo).
"""
import base64
import io
import json
import sys

import cv2
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 120_000_000
sys.stdout.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")


def _jpg(img: Image.Image, lado: int) -> str:
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        fondo = Image.new("RGB", img.size, (255, 255, 255))
        try:
            fondo.paste(img, mask=img.convert("RGBA").split()[-1])
        except Exception:  # noqa: BLE001
            fondo = img.convert("RGB")
        img = fondo
    img = img.convert("RGB")
    img.thumbnail((lado, lado), Image.Resampling.LANCZOS)
    b = io.BytesIO()
    img.save(b, "JPEG", quality=85, optimize=True)
    return base64.b64encode(b.getvalue()).decode("ascii")


def imagen(ruta: str, lado: int) -> dict:
    with Image.open(ruta) as im:
        w, h = im.size
        if min(w, h) < 96:
            return {"ok": False, "error": "imagen muy pequeña (icono)", "w": w, "h": h}
        try:
            im.seek(0)
        except EOFError:
            pass
        return {"ok": True, "cuadros": [{"t": 0, "jpg": _jpg(im.copy(), lado)}], "dur": 0, "w": w, "h": h}


def video(ruta: str, n: int, lado: int) -> dict:
    cap = cv2.VideoCapture(ruta)
    if not cap.isOpened():
        return {"ok": False, "error": "no se pudo abrir el video"}
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 30.0
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        dur = total / fps if total > 0 else 0.0
        puntos = [0.5] if dur < 3 else [0.08 + 0.84 * i / max(1, n - 1) for i in range(n)]
        cuadros = []
        for p in puntos:
            if total > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, min(total - 1, int(total * p))))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            if frame.mean() < 6:                     # cuadro negro (fundido): uno un poco más adelante
                for _ in range(int(fps)):
                    ok, frame = cap.read()
                    if not ok or frame is None or frame.mean() >= 6:
                        break
                if frame is None:
                    continue
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            cuadros.append({"t": round(dur * p, 1), "jpg": _jpg(img, lado)})
        if not cuadros:
            return {"ok": False, "error": "el video no tiene cuadros legibles", "dur": dur}
        return {"ok": True, "cuadros": cuadros, "dur": round(dur, 1), "w": w, "h": h}
    finally:
        cap.release()


print(json.dumps({"listo": True}), flush=True)
for linea in sys.stdin:
    try:
        o = json.loads(linea)
    except ValueError:
        continue
    try:
        lado = int(o.get("lado") or 640)
        r = video(o["ruta"], int(o.get("cuadros") or 4), lado) if o.get("tipo") == "video" else imagen(o["ruta"], lado)
    except Exception as e:  # noqa: BLE001
        r = {"ok": False, "error": ("%s: %s" % (type(e).__name__, e))[:240]}
    r["id"] = o.get("id")
    sys.stdout.write(json.dumps(r) + "\n")
    sys.stdout.flush()
