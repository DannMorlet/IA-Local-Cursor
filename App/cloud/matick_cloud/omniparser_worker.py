"""Proceso aparte de OmniParser V2 (Microsoft): convierte una captura de pantalla en una lista de elementos con coordenadas.

Corre con el venv propio de «Motores de Inferencia\\omniparser» (torch + ultralytics + easyocr + Florence-2).
Protocolo por stdin/stdout, una línea JSON por petición:
  entrada: {"id": 1, "png": "<base64>", "describir": true}
  salida:  {"id": 1, "ok": true, "elementos": [{"tipo", "texto", "interactivo", "caja": [x1,y1,x2,y2] en 0..1}], "ms": 2900}
La primera línea es {"listo": true, ...} o {"listo": false, "error": "..."}.
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import time


# YOLO y OmniParser imprimen avisos en stdout: el protocolo usa su propio canal y todo lo demás va a stderr.
_PROTOCOLO = sys.stdout
sys.stdout = sys.stderr


def _salida(obj: dict) -> None:
    _PROTOCOLO.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _PROTOCOLO.flush()


def main() -> None:
    repo = sys.argv[1]
    dispositivo = sys.argv[2] if len(sys.argv) > 2 else "cuda"
    try:
        os.chdir(repo)
        sys.path.insert(0, repo)
        t0 = time.perf_counter()
        import torch
        try:
            p_hilos = int(os.environ.get("MATICK_CPU_PCORES") or os.environ.get("OMP_NUM_THREADS") or "6")
            torch.set_num_threads(max(1, p_hilos))
            torch.set_num_interop_threads(2)
        except Exception:  # noqa: BLE001
            pass
        try:
            torch.backends.mkldnn.enabled = True
        except Exception:  # noqa: BLE001
            pass
        from PIL import Image
        from util import utils as U  # noqa: N812 - nombre del repo de OmniParser
        if dispositivo == "cuda" and not torch.cuda.is_available():
            dispositivo = "cpu"
        yolo = U.get_yolo_model(model_path=os.path.join(repo, "weights", "icon_detect", "model.pt"))
        caption = U.get_caption_model_processor(model_name="florence2",
                                                model_name_or_path=os.path.join(repo, "weights", "icon_caption_florence"),
                                                device=dispositivo)
        _salida({"listo": True, "dispositivo": dispositivo, "carga_s": round(time.perf_counter() - t0, 1)})
    except Exception as exc:  # noqa: BLE001
        _salida({"listo": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:300])})
        return
    for linea in sys.stdin:
        linea = linea.strip()
        if not linea:
            continue
        try:
            pedido = json.loads(linea)
        except ValueError:
            continue
        if pedido.get("salir"):
            break
        t = time.perf_counter()
        try:
            img = Image.open(io.BytesIO(base64.b64decode(pedido["png"]))).convert("RGB")
            (textos, cajas), _ = U.check_ocr_box(img, display_img=False, output_bb_format="xyxy",
                                                 easyocr_args={"text_threshold": 0.8}, use_paddleocr=False)
            describir = pedido.get("describir", True) is not False
            _, _, elementos = U.get_som_labeled_img(
                img, yolo, BOX_TRESHOLD=0.05, output_coord_in_ratio=True, ocr_bbox=cajas, ocr_text=textos,
                caption_model_processor=caption if describir else None, use_local_semantics=describir,
                iou_threshold=0.7, scale_img=False, batch_size=64)
            salida = []
            for e in elementos:
                caja = [round(float(v), 4) for v in (e.get("bbox") or [])[:4]]
                if len(caja) != 4:
                    continue
                salida.append({"tipo": "texto" if e.get("type") == "text" else "icono",
                               "texto": str(e.get("content") or "").strip()[:120],
                               "interactivo": bool(e.get("interactivity")), "caja": caja})
            _salida({"id": pedido.get("id"), "ok": True, "elementos": salida, "ancho": img.width, "alto": img.height,
                     "ms": round((time.perf_counter() - t) * 1000)})
        except Exception as exc:  # noqa: BLE001
            _salida({"id": pedido.get("id"), "ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:300])})


if __name__ == "__main__":
    main()
