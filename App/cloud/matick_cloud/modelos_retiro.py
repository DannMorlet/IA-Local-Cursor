"""Retiro reversible de archivos GGUF seleccionados por identificador del catálogo."""
from pathlib import Path
import json
import os
import re
import uuid

_SPLIT = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$", re.I)

def retirar(engine, model_id):
    with engine._lock:
        path = engine._inventory().get(model_id)
        if path is None:
            raise ValueError("El modelo ya no está en el catálogo.")
        if engine._model == model_id and engine._alive():
            raise ValueError("Descarga el modelo de memoria antes de retirarlo.")
        root = engine.models_dir.resolve()
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError("El archivo no está dentro de la carpeta de modelos.")
        match = _SPLIT.fullmatch(path.name)
        paths = [path]
        if match:
            prefix, _, total = match.groups(); count = int(total)
            if count < 1 or count > 999:
                raise ValueError("Número de partes inválido.")
            paths = [path.with_name(f"{prefix}-{i:05d}-of-{count:05d}.gguf") for i in range(1, count + 1)]
            if any(p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root) for p in paths):
                raise ValueError("Faltan partes del modelo o alguna no es segura; no se movió nada.")
            if engine._alive() and engine._model in {engine._id(p.resolve()) for p in paths}:
                raise ValueError("Descarga el modelo de memoria antes de retirarlo.")
        dest = engine.home / "datos" / "modelos-retirados" / uuid.uuid4().hex
        dest.mkdir(parents=True, exist_ok=False)
        moved = []
        try:
            for src in paths:
                target = dest / src.name
                os.replace(src, target)
                moved.append((src, target))
            (dest / "origen.json").write_text(json.dumps({"archivos": [str(p.relative_to(root)) for p in paths]}, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            for src, target in reversed(moved):
                if target.exists(): os.replace(target, src)
            raise
        for p in paths: engine._models_cache.pop(engine._id(p.resolve()), None)
        return {"archivos": len(paths), "carpeta": str(dest)}
