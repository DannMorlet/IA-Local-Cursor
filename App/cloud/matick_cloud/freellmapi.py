"""Integración local y opcional con el gateway OpenAI-compatible FreeLLMAPI."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from .models import PARAMS, valid_model_id, valid_params
from .provider import NoRedirect, OpenAICompatibleProvider, ProviderResponseError, ProviderUnavailable

DEFAULT_BASE_URL = "http://127.0.0.1:31415/v1"
_KEY_NAME = "FREELLMAPI_API_KEY"


def _read_api_key() -> tuple[str, str]:
    value = os.environ.get(_KEY_NAME, "").strip()
    if value:
        return value, "environment"
    try:
        env_file = Path.home() / ".continue" / ".env"
    except RuntimeError:  # Windows service without a user profile
        return "", ""
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return "", ""
    except OSError as exc:
        raise ProviderUnavailable("No se pudo leer la clave local de FreeLLMAPI.") from exc
    for line in lines:
        entry = line.strip()
        if entry.startswith("export "):
            entry = entry[7:].lstrip()
        name, sep, raw_value = entry.partition("=")
        if sep and name.strip() == _KEY_NAME:
            value = raw_value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            return value.strip(), "Continue"
    return "", ""


def _valid_base_url(value: str) -> str:
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError("La URL de FreeLLMAPI no es válida.")
    normalized = value.strip().rstrip("/")
    parts = urlsplit(normalized)
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment
            or parts.path not in ("", "/v1")):
        raise ValueError("La URL debe ser un endpoint OpenAI-compatible válido que termine en /v1.")
    try:
        _ = parts.port
    except ValueError as exc:
        raise ValueError("La URL de FreeLLMAPI contiene un puerto inválido.") from exc
    if parts.hostname.casefold() not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("FreeLLMAPI debe apuntar a un servicio local; no se permiten hosts remotos.")
    return normalized if normalized.endswith("/v1") else normalized + "/v1"


class FreeLLMAPI:
    """Configuración no secreta; la clave permanece en Continue o en el entorno."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._catalog: tuple[float, list[dict]] = (0.0, [])

    def _read(self) -> dict:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"active": False, "base_url": DEFAULT_BASE_URL, "model": "auto", "generation": {}}
        except (OSError, ValueError) as exc:
            raise ProviderUnavailable("No se pudo leer la configuración local de FreeLLMAPI.") from exc
        if not isinstance(value, dict):
            raise ProviderUnavailable("La configuración local de FreeLLMAPI tiene un formato inválido.")
        return {
            "active": value.get("active", False) is True,
            "base_url": _valid_base_url(value.get("base_url", DEFAULT_BASE_URL)),
            "model": valid_model_id(value.get("model", "auto")),
            "generation": valid_params(value.get("generation", {}), PARAMS),
        }

    def settings(self) -> dict:
        with self._lock:
            config = self._read()
        key, source = _read_api_key()
        return {
            "active": config["active"],
            "base_url": config["base_url"],
            "model": config["model"],
            "generation": config["generation"],
            "key_configured": bool(key),
            "key_source": source,
            "ready": bool(config["active"] and key),
        }

    def update(self, patch: dict) -> dict:
        if not isinstance(patch, dict) or set(patch) - {"active", "base_url", "model", "generation"}:
            raise ValueError("Configuración de FreeLLMAPI inválida.")
        with self._lock:
            config = self._read()
            if "active" in patch:
                if type(patch["active"]) is not bool:
                    raise ValueError("active debe ser booleano.")
                config["active"] = patch["active"]
            if "base_url" in patch:
                config["base_url"] = _valid_base_url(patch["base_url"])
            if "model" in patch:
                config["model"] = valid_model_id(patch["model"])
            if "generation" in patch:
                config["generation"] = valid_params(patch["generation"], PARAMS)
            if config["active"] and not _read_api_key()[0]:
                raise ValueError("Configura la clave de FreeLLMAPI en Continue o en FREELLMAPI_API_KEY antes de activarlo.")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(temp, self.path)
            self._catalog = (0.0, [])
        return self.settings()

    def models(self, refresh: bool = False) -> list[dict]:
        with self._lock:
            cached_at, cached = self._catalog
            if cached and not refresh and time.monotonic() - cached_at < 30:
                return [dict(row) for row in cached]
            config = self._read()
        key, _ = _read_api_key()
        if not key:
            raise ProviderUnavailable("Falta la clave local de FreeLLMAPI en Continue o FREELLMAPI_API_KEY.")
        url = config["base_url"] + "/models?" + urlencode({"available": "true"})
        request = Request(url, headers={"Accept": "application/json", "Authorization": "Bearer " + key})
        try:
            with build_opener(NoRedirect()).open(request, timeout=8) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise ProviderUnavailable("FreeLLMAPI no responde o rechazó la consulta del catálogo.") from exc
        if len(raw) > 2 * 1024 * 1024:
            raise ProviderResponseError("El catálogo de FreeLLMAPI excede el límite permitido.")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ProviderResponseError("FreeLLMAPI devolvió un catálogo inválido.") from exc
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ProviderResponseError("La respuesta de FreeLLMAPI no contiene una lista de modelos.")
        models = []
        for item in rows[:500]:
            if not isinstance(item, dict):
                continue
            if item.get("available") is False:
                continue
            model_id = item.get("id")
            try:
                valid_model_id(model_id)
            except ValueError:
                continue
            models.append({
                "key": model_id,
                "name": str(item.get("name") or model_id)[:200],
                "type": "llm",
                "domain": "Chat externo",
                "context_length": item.get("context_length") if isinstance(item.get("context_length"), int) else None,
                "chat_supported": True,
                "loaded_instances": [],
                "source": "freellmapi",
                "available": item.get("available") is not False,
            })
        with self._lock:
            self._catalog = (time.monotonic(), models)
        return [dict(row) for row in models]

    def respond(self, messages: list[dict], params: dict | None = None, model: str | None = None,
                turn_context: str | None = None, system_prompt: str | None = None) -> dict:
        with self._lock:
            config = self._read()
        key, _ = _read_api_key()
        if not config["active"] or not key:
            raise ProviderUnavailable("FreeLLMAPI no está activado o no tiene una clave configurada.")
        model_id = valid_model_id(model or config["model"])
        provider = OpenAICompatibleProvider(config["base_url"], model_id, key)
        return provider.respond(messages, params if params is not None else config["generation"],
                                system_prompt=system_prompt, turn_context=turn_context, timeout=180)
