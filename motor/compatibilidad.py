"""Backend ONNX Runtime DirectML para GPU DirectX 12 de distintos fabricantes."""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from typing import Any

import numpy as np

BOS = 256
EOS = 257


class MotorDirectML:
    """Exporta Tal una vez y lo ejecuta con DirectML; no requiere CUDA del fabricante."""

    def __init__(self, ruta_gguf: Path, directorio_datos: Path) -> None:
        try:
            import onnxruntime as ort
        except Exception as exc:
            raise RuntimeError("Falta ONNX Runtime con DirectML. Instala el perfil retrocompatible de Matick.") from exc

        proveedores = ort.get_available_providers()
        if "DmlExecutionProvider" not in proveedores:
            raise RuntimeError("Esta instalación no tiene DirectML. Se usará CPU compatible como respaldo.")

        self.ruta_gguf = Path(ruta_gguf)
        self.ruta_cache = Path(directorio_datos) / "directml"
        self.ruta_cache.mkdir(parents=True, exist_ok=True)
        self.sha256 = self._sha256(self.ruta_gguf)
        self.ruta_onnx = self.ruta_cache / f"Tal-{self.sha256[:16]}.onnx"
        self.parametros = 14_570_754
        self.hidden_size = 768
        self.num_layers = 4
        if not self.ruta_onnx.is_file():
            self._exportar_onnx()

        opciones = ort.SessionOptions()
        opciones.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opciones.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opciones.enable_mem_pattern = False
        opciones.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
        try:
            self.sesion = ort.InferenceSession(
                str(self.ruta_onnx),
                sess_options=opciones,
                providers=[("DmlExecutionProvider", {"device_id": 0}), "CPUExecutionProvider"],
            )
        except Exception as exc:
            raise RuntimeError(f"DirectML no pudo abrir el modelo de Tal: {exc}") from exc
        if "DmlExecutionProvider" not in self.sesion.get_providers():
            raise RuntimeError("DirectML no quedó activo para este modelo; se usará CPU compatible.")

        self.nombre_motor = "DirectML · GPU compatible con DirectX 12 (AMD / Intel / NVIDIA)"

    @staticmethod
    def _sha256(archivo: Path) -> str:
        digest = hashlib.sha256()
        with archivo.open("rb") as f:
            for bloque in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(bloque)
        return digest.hexdigest()

    def _exportar_onnx(self) -> None:
        try:
            import torch
            from torch import nn
            from motor.gguf import cargar_tensores_gguf
            from motor.red import BOS, TalGPU
        except Exception as exc:
            raise RuntimeError(f"Faltan PyTorch u ONNX para preparar el modelo retrocompatible: {exc}") from exc

        _, estado = cargar_tensores_gguf(self.ruta_gguf, validar_arquitectura=True)
        modelo = TalGPU.desde_state_dict(estado, torch.device("cpu")).eval()
        self.hidden_size = modelo.hidden_size
        self.num_layers = modelo.num_layers
        self.parametros = sum(int(p.numel()) for p in modelo.parameters())

        class PasoTal(nn.Module):
            def __init__(self, base: nn.Module) -> None:
                super().__init__()
                self.base = base

            def forward(self, tokens, estado_oculto):
                logits, siguiente = self.base(tokens, estado_oculto)
                return logits[:, -1, :], siguiente

        paso = PasoTal(modelo).eval()
        tokens = torch.tensor([[BOS]], dtype=torch.long)
        oculto = torch.zeros((self.num_layers, 1, self.hidden_size), dtype=torch.float32)
        temporal = self.ruta_onnx.with_name(self.ruta_onnx.stem + ".tmp.onnx")
        try:
            with torch.inference_mode():
                torch.onnx.export(
                    paso,
                    (tokens, oculto),
                    str(temporal),
                    input_names=["tokens", "estado"],
                    output_names=["logits", "estado_siguiente"],
                    opset_version=20,
                    do_constant_folding=True,
                    dynamo=False,
                )
            temporal.replace(self.ruta_onnx)
        except Exception as exc:
            try:
                temporal.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError(f"No pude convertir Tal a ONNX para GPU DirectML: {exc}") from exc

    @staticmethod
    def _elegir(logits: np.ndarray, temperatura: float) -> int:
        valores = np.asarray(logits, dtype=np.float32).reshape(-1).copy()
        if temperatura > 0:
            maximo = float(np.max(valores))
            valores[valores < maximo - 2.3] = -1.0e4
            u = np.clip(np.random.random(valores.shape), 1e-9, 1.0 - 1e-9)
            valores += (-np.log(-np.log(u)) * float(temperatura)).astype(np.float32)
        return int(np.argmax(valores))

    def generar(self, pregunta: str, limite: int = 220, temperatura: float = 0.45) -> dict[str, Any]:
        prefijo = ("Pregunta: " + pregunta.strip() + "\nTal: ").encode("utf-8")[:4095]
        entrada = [BOS, *prefijo]
        estado = np.zeros((self.num_layers, 1, self.hidden_size), dtype=np.float32)
        t0 = time.perf_counter()
        logits: np.ndarray | None = None
        for token in entrada:
            logits, estado = self.sesion.run(
                ["logits", "estado_siguiente"],
                {"tokens": np.asarray([[token]], dtype=np.int64), "estado": estado},
            )
        t_prefill = time.perf_counter()

        salida: list[int] = []
        for _ in range(max(1, int(limite))):
            assert logits is not None
            token = self._elegir(logits, temperatura)
            if token in (BOS, EOS) or (len(salida) >= 12 and all(x == token for x in salida[-12:])):
                break
            salida.append(token)
            logits, estado = self.sesion.run(
                ["logits", "estado_siguiente"],
                {"tokens": np.asarray([[token]], dtype=np.int64), "estado": estado},
            )
        t1 = time.perf_counter()
        prefill_ms = (t_prefill - t0) * 1000.0
        decode_ms = (t1 - t_prefill) * 1000.0
        return {
            "texto": bytes(salida).decode("utf-8", errors="ignore"),
            "tokens_entrada": len(entrada),
            "tokens_salida": len(salida),
            "prefill_ms": round(prefill_ms, 2),
            "decode_ms": round(decode_ms, 2),
            "decode_tok_s": round(len(salida) / max(decode_ms / 1000.0, 1e-6), 2),
            "total_ms": round((t1 - t0) * 1000.0, 2),
        }
