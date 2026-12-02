"""Captura local de cuadros JPEG para camara_webcam.py; no escribe imagenes a disco."""
from __future__ import annotations

import argparse
import sys
import time


def _abrir(cv2, indice: int):
    """Usa DirectShow primero y Media Foundation si DirectShow no abre el dispositivo."""
    cap = cv2.VideoCapture(indice, cv2.CAP_DSHOW)
    if cap.isOpened():
        return cap
    cap.release()
    backend_msmf = getattr(cv2, "CAP_MSMF", None)
    if backend_msmf is not None:
        cap = cv2.VideoCapture(indice, backend_msmf)
        if cap.isOpened():
            return cap
        cap.release()
    return None


def _jpeg(cv2, frame, ancho: int) -> bytes | None:
    if frame is None or getattr(frame, "size", 0) == 0:
        return None
    alto, ancho_actual = frame.shape[:2]
    if ancho_actual > ancho:
        nuevo_alto = max(2, round(alto * (ancho / ancho_actual)))
        frame = cv2.resize(frame, (ancho, nuevo_alto), interpolation=cv2.INTER_AREA)
    ok, imagen = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
    return imagen.tobytes() if ok else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device-index", type=int, default=0)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--fps", type=int, default=10)
    parser.add_argument("--stream", action="store_true")
    args = parser.parse_args()

    try:
        import cv2
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write("No se pudo cargar OpenCV: %s\n" % str(exc)[:180])
        return 2

    cap = _abrir(cv2, max(0, args.device_index))
    if cap is None:
        sys.stderr.write("OpenCV no pudo abrir el dispositivo DirectShow seleccionado.\n")
        return 3
    try:
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:  # noqa: BLE001
            pass
        intervalo = 1.0 / max(1, min(30, args.fps))
        limite_sin_cuadro = time.monotonic() + 8.0
        while True:
            ok, frame = cap.read()
            if not ok:
                if time.monotonic() >= limite_sin_cuadro:
                    sys.stderr.write("OpenCV abrió la cámara pero no recibió cuadros.\n")
                    return 4
                continue
            limite_sin_cuadro = time.monotonic() + 8.0
            jpeg = _jpeg(cv2, frame, max(320, min(1920, args.width)))
            if jpeg is None:
                sys.stderr.write("OpenCV recibió un cuadro vacío de la cámara.\n")
                return 5
            try:
                sys.stdout.buffer.write(jpeg)
                sys.stdout.buffer.flush()
            except (BrokenPipeError, OSError):
                return 0
            if not args.stream:
                return 0
            time.sleep(intervalo)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write("Error de captura OpenCV: %s\n" % str(exc)[:180])
        return 6
    finally:
        cap.release()


if __name__ == "__main__":
    raise SystemExit(main())
