"""Preferencias y límites de seguridad aplicados por el backend de Matick."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_SECURITY_SETTINGS = {"approval_mode": "automatic", "sandbox_level": "low"}
APPROVAL_MODES = {"ask", "smart", "automatic", "full"}
SANDBOX_LEVELS = {"low", "high"}

ACTION_BY_ROUTE = {
    "/v1/models/settings": "model.settings",
    "/v1/models/retirar": "model.retirar",
    "/v1/models/load": "model.load",
    "/v1/models/unload": "model.unload",
    "/v1/models/download": "model.download",
    "/v1/tasks": "task.create",
    "/v1/tasks/status": "task.update",
    "/app/update/download": "app.update.download",
    "/app/update/install": "app.update.install",
    "/app/cuda/update": "cuda.update",
    "/app/learning-runtime/update": "learning-runtime.update",
    "/app/motores/gestionar": "motores.gestionar",
    "/app/motores/llama/install": "motores.llama.install",
    "/app/motores/llama/usar": "motores.llama.usar",
    "/app/motores/llama/cambiar": "motores.llama.cambiar",
    "/v1/rags/system-prompt": "rag.prompt.update",
    "/v1/game/ia/elegir": "game.ia.select",
    "/v1/game/ia/iniciar": "game.ia.start",
    "/v1/game/ia/detener": "game.ia.stop",
}
HIGH_RISK_ACTIONS = {
    "model.retirar", "model.load", "model.unload", "model.download", "app.update.download",
    "app.update.install", "cuda.update", "learning-runtime.update", "motores.gestionar", "motores.llama.install", "motores.llama.usar", "motores.llama.cambiar",
}


def _settings_path(data_root: Path) -> Path:
    root = data_root.resolve()
    target = (root / "configuracion" / "seguridad.json").resolve()
    if not target.is_relative_to(root):
        raise ValueError("La ruta de configuración de seguridad debe permanecer dentro de datos de Matick.")
    return target


def read_security_settings(data_root: Path) -> dict[str, str]:
    path = _settings_path(data_root)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(value, dict) and value.get("approval_mode") in APPROVAL_MODES
                and value.get("sandbox_level") in SANDBOX_LEVELS):
            return {"approval_mode": value["approval_mode"], "sandbox_level": value["sandbox_level"]}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return DEFAULT_SECURITY_SETTINGS.copy()


def save_security_settings(data_root: Path, value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("La configuración de seguridad debe ser un objeto JSON.")
    approval_mode = value.get("approval_mode")
    sandbox_level = value.get("sandbox_level")
    if approval_mode not in APPROVAL_MODES:
        raise ValueError("El modo de aprobación no es compatible.")
    if sandbox_level not in SANDBOX_LEVELS:
        raise ValueError("El nivel de aislamiento no es compatible.")
    settings = {"approval_mode": approval_mode, "sandbox_level": sandbox_level}
    path = _settings_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix="seguridad-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    return settings


def approval_required(settings: dict[str, str], action: str) -> bool:
    mode = settings.get("approval_mode", "automatic")
    return mode == "ask" or (mode == "smart" and action in HIGH_RISK_ACTIONS)


def blocked_by_isolation(settings: dict[str, str], action: str) -> bool:
    return settings.get("sandbox_level") == "high" and action in ACTION_BY_ROUTE.values()


def hook_antes_herramienta(settings: dict[str, str], name: str) -> str:
    """Gancho previo del chat: en modo estricto solo permite herramientas revisadas de lectura.

    Las herramientas desconocidas se rechazan por defecto; no se infiere seguridad por su nombre.
    Es una política de aplicación, no un aislamiento del sistema operativo.
    """
    if settings.get("sandbox_level") != "high":
        return ""
    if name in {"buscar_archivos", "leer_habilidad"}:
        return ""
    return "El modo estricto bloquea esta herramienta; solo permite búsqueda y lectura de habilidades activas en el chat."
