"""Proceso aparte para Modelos de Decisión GPU/CPU (EmbeddingGemma 2, Karpo Decision y Laya).

Corre dentro de «runtime\\aprendizaje-local\\venv» (PyTorch + CUDA 13 + Transformers + bitsandbytes)
aislado del servidor Matick para evitar bloqueos y liberar memoria limpia al cambiar de modelo.

Protocolo por stdin/stdout, una línea JSON por petición:
  entrada: {"id": 1, "workflow": "agent_routing", "state": {...}, "questions": {...}}
  salida:  {"id": 1, "ok": true, "answers": {...}, "ms": 48.2}
La primera línea emitida al terminar de cargar es {"listo": true, ...} o {"listo": false, "error": "..."}.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TQDM_DISABLE", "1")

# Algunas versiones de transformers escriben avisos en stdout: reservamos stdout solo al JSON.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")

_CANAL = sys.stdout
sys.stdout = sys.stderr


def _emitir(obj: dict[str, Any]) -> None:
    _CANAL.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _CANAL.flush()


def _resolver_dispositivo(dispositivo_req: str, torch_module: Any, modo_fast: bool | None = None) -> str:
    fast = os.environ.get("MATICK_FAST_MODE") == "1" if modo_fast is None else modo_fast
    if fast:
        if dispositivo_req not in ("auto", "cuda", "gpu"):
            raise RuntimeError("Fast solo admite GPU CUDA para el Modelo de Decisión GPU.")
        if not torch_module.cuda.is_available():
            raise RuntimeError("Fast requiere CUDA disponible para el Modelo de Decisión; no se usará la CPU.")
        return "cuda"
    if dispositivo_req in ("auto", "cuda", "gpu"):
        return "cuda" if torch_module.cuda.is_available() else "cpu"
    return "cpu"


def main() -> None:
    if len(sys.argv) < 2:
        _emitir({"listo": False, "error": "Falta la ruta del modelo."})
        return
    ruta = Path(sys.argv[1])
    dispositivo_req = sys.argv[2] if len(sys.argv) > 2 else "auto"
    cuant_req = sys.argv[3] if len(sys.argv) > 3 else "auto"

    try:
        app_cloud = Path(__file__).resolve().parents[1]
        if str(app_cloud) not in sys.path:
            sys.path.insert(0, str(app_cloud))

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
        from matick_cloud.decision_gpu_backends import cargar_modelo_decision_gpu, decidir_con_handle

        dispositivo = _resolver_dispositivo(dispositivo_req, torch)

        t0 = time.perf_counter()
        handle = cargar_modelo_decision_gpu(ruta, dispositivo=dispositivo, cuantizacion=cuant_req)

        # Warmup breve para evitar que la primera decisión pague la compilación JIT de CUDA.
        try:
            decidir_con_handle(
                handle,
                "Warmup",
                {"q": {"type": "choice", "instructions": "Pick one", "criteria": {"a": "first", "b": "second"}}},
                workflow="warmup",
            )
        except Exception:  # noqa: BLE001
            pass

        vram_mb = round(torch.cuda.memory_allocated() / 1048576) if dispositivo == "cuda" else 0
        _emitir({
            "listo": True,
            "dispositivo": dispositivo,
            "familia": handle.get("familia", "gemma"),
            "cuant_4bit": bool(handle.get("cuant_4bit")),
            "vram_mb": vram_mb,
            "carga_s": round(time.perf_counter() - t0, 1),
        })
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {str(exc)[:300]}"
        if "out of memory" in str(exc).lower() or isinstance(exc, torch.OutOfMemoryError):
            msg = (
                f"Sin VRAM libre suficiente en la GPU para {ruta.name}. "
                "Descarga el modelo LLM/otro peso o elige un Decider más ligero (0.8B, EmbeddingGemma o NPU)."
            )
        _emitir({"listo": False, "error": msg})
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
            ans = decidir_con_handle(
                handle,
                pedido.get("state", ""),
                pedido.get("questions") or {},
                workflow=str(pedido.get("workflow") or ""),
            )
            _emitir({
                "id": pedido.get("id"),
                "ok": True,
                "answers": ans,
                "ms": round((time.perf_counter() - t) * 1000, 1),
            })
        except Exception as exc:  # noqa: BLE001
            _emitir({"id": pedido.get("id"), "ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:300])})


if __name__ == "__main__":
    main()
