"""Adaptador local de las herramientas MCP de Higgsfield para Trabajo de Matick.

Matick conserva las credenciales cifradas con DPAPI y llama únicamente a la API oficial
con API key. El modelo local decide cuándo usar las herramientas; Higgsfield genera el
contenido de forma remota y puede cobrar créditos.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .conectores import _dpapi

API_BASE = "https://platform.higgsfield.ai"
MAX_RESPONSE_BYTES = 1_000_000
_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
_DIMENSIONS = re.compile(r"^([0-9]{3,4})x([0-9]{3,4})$")
_TOOLS: list[dict[str, Any]] = [
    {
        "name": "higgsfield_generate_image",
        "description": (
            "Genera una imagen en Higgsfield a partir de texto. Envía el prompt al servicio remoto "
            "y puede consumir créditos; úsala solo cuando la persona pida crear una imagen."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Descripción visual detallada."},
                "quality": {"type": "string", "enum": ["720p", "1080p"], "default": "1080p"},
                "batch_size": {"type": "integer", "enum": [1, 4], "default": 1},
                "dimensions": {"type": "string", "description": "Ancho x alto, por ejemplo 2048x1152."},
                "style_id": {"type": "string"},
                "character_id": {"type": "string"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "higgsfield_generate_video",
        "description": (
            "Anima una imagen HTTPS pública con un movimiento de Higgsfield. Es un trabajo remoto "
            "que puede consumir créditos; llama solo si la persona pidió generar el video."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_url": {"type": "string", "description": "URL HTTPS pública de la imagen."},
                "motion_id": {"type": "string", "description": "ID de movimiento de Higgsfield."},
                "prompt": {"type": "string", "description": "Descripción del movimiento."},
                "quality": {"type": "string", "enum": ["lite", "turbo", "standard"], "default": "standard"},
            },
            "required": ["image_url", "motion_id"],
        },
    },
    {
        "name": "higgsfield_generate_talking_head",
        "description": (
            "Crea un video de persona hablando con una imagen HTTPS y un audio HTTPS públicos. "
            "Envía esos recursos a Higgsfield y puede consumir créditos; úsala solo si la persona lo pidió."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_url": {"type": "string"},
                "audio_url": {"type": "string"},
                "prompt": {"type": "string"},
                "quality": {"type": "string", "enum": ["high", "mid"], "default": "high"},
                "duration": {"type": "integer", "enum": [5, 10, 15], "default": 5},
                "seed": {"type": "integer", "minimum": 1, "maximum": 1000000, "default": 42},
            },
            "required": ["image_url", "audio_url", "prompt"],
        },
    },
    {
        "name": "higgsfield_upscale_media",
        "description": (
            "Mejora una imagen HTTPS pública con Higgsfield. Puede consumir créditos; úsala solo "
            "si la persona solicitó mejorar esta imagen."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "media_url": {"type": "string"},
                "model": {"type": "string", "enum": ["soul-pro", "nano-banana-pro"], "default": "soul-pro"},
            },
            "required": ["media_url"],
        },
    },
    {
        "name": "higgsfield_get_generation_status",
        "description": "Consulta el estado y los resultados de una generación de Higgsfield por su ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_set_id": {"type": "string"}},
            "required": ["job_set_id"],
        },
    },
    {
        "name": "higgsfield_get_usage_stats",
        "description": "Consulta el saldo y uso de créditos de la cuenta Higgsfield, sin generar contenido.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "higgsfield_list_styles",
        "description": "Consulta los estilos disponibles para imágenes en Higgsfield.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "higgsfield_list_motions",
        "description": "Consulta los movimientos disponibles para videos en Higgsfield.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]
_TOOLS_BY_NAME = {tool["name"]: tool for tool in _TOOLS}


class HiggsfieldError(RuntimeError):
    """Error legible al guardar credenciales o llamar a la API de Higgsfield."""


class HiggsfieldMcp:
    """Herramientas MCP de Higgsfield adaptadas al ciclo OpenAI-compatible de Matick."""

    def __init__(self, data_root: Path):
        self.data_root = data_root.resolve()
        self.credentials_path = self.data_root / "configuracion" / "higgsfield.dpapi"

    def list_tools(self) -> list[dict[str, Any]]:
        return [dict(tool) for tool in _TOOLS]

    def estado(self) -> dict[str, Any]:
        if not self.credentials_path.is_file():
            return {"configurada": False, "cuenta": ""}
        try:
            credentials = self._credentials()
        except HiggsfieldError:
            return {"configurada": False, "cuenta": "", "error": "No se pudieron descifrar las credenciales guardadas."}
        key = credentials["api_key"]
        return {"configurada": True, "cuenta": "••••" + key[-4:]}

    def guardar(self, api_key: Any, secret: Any) -> dict[str, Any]:
        if not isinstance(api_key, str) or not isinstance(secret, str):
            raise ValueError("Se requieren la API key y el secret de Higgsfield.")
        api_key, secret = api_key.strip(), secret.strip()
        if not (8 <= len(api_key) <= 512 and 8 <= len(secret) <= 512):
            raise ValueError("La API key y el secret deben tener entre 8 y 512 caracteres.")
        if any(ord(char) < 32 or ord(char) == 127 for char in api_key + secret):
            raise ValueError("Las credenciales contienen caracteres no válidos.")
        encrypted = _dpapi(
            json.dumps({"api_key": api_key, "secret": secret}, separators=(",", ":")).encode("utf-8"),
            cifrar=True,
        )
        self.credentials_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix="higgsfield-", suffix=".tmp",
                                               dir=self.credentials_path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, self.credentials_path)
        except Exception:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
        return self.estado()

    def eliminar(self) -> dict[str, bool]:
        self.credentials_path.unlink(missing_ok=True)
        return {"eliminada": True}

    def verificar(self) -> dict[str, Any]:
        self._request("GET", "/v1/billing/credits")
        return {"verificada": True, "mensaje": "Higgsfield aceptó las credenciales; no se inició ninguna generación."}

    def _credentials(self) -> dict[str, str]:
        try:
            raw = _dpapi(self.credentials_path.read_bytes(), cifrar=False)
            value = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise HiggsfieldError("No se pudieron leer las credenciales cifradas de Higgsfield.") from exc
        if (not isinstance(value, dict) or not isinstance(value.get("api_key"), str)
                or not isinstance(value.get("secret"), str)
                or not value["api_key"] or not value["secret"]):
            raise HiggsfieldError("Las credenciales cifradas de Higgsfield no tienen un formato válido.")
        return value

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        credentials = self._credentials()
        headers = {
            "Authorization": "Key %s:%s" % (credentials["api_key"], credentials["secret"]),
            "Accept": "application/json",
            "User-Agent": "MatickStudioLM/1",
        }
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(API_BASE + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=90) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            messages = {
                401: "Higgsfield rechazó la API key o el secret. Revísalos en la configuración.",
                402: "La cuenta Higgsfield no tiene créditos suficientes.",
                403: "Higgsfield no autorizó esta operación para la cuenta.",
                429: "Higgsfield limitó las solicitudes; inténtalo más tarde.",
            }
            raise HiggsfieldError(messages.get(exc.code, "Higgsfield respondió con HTTP %d." % exc.code)) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise HiggsfieldError("No se pudo conectar con Higgsfield: %s" %
                                  str(getattr(exc, "reason", exc))[:180]) from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise HiggsfieldError("La respuesta de Higgsfield excede el límite permitido.")
        try:
            return json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except (UnicodeError, ValueError) as exc:
            raise HiggsfieldError("Higgsfield devolvió una respuesta JSON inválida.") from exc

    @staticmethod
    def _https_url(value: Any, field: str) -> str:
        if not isinstance(value, str) or len(value) > 2048 or not value.startswith("https://"):
            raise ValueError("%s debe ser una URL HTTPS pública." % field)
        return value

    @staticmethod
    def _text_result(value: Any, *, is_error: bool = False) -> dict[str, Any]:
        text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        return {"content": [{"type": "text", "text": text[:100_000]}], "isError": is_error}

    def _call(self, name: str, arguments: dict[str, Any]) -> Any:
        if name == "higgsfield_generate_image":
            prompt = arguments.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 5000:
                raise ValueError("El prompt debe contener entre 1 y 5 000 caracteres.")
            quality = arguments.get("quality", "1080p")
            batch_size = arguments.get("batch_size", 1)
            dimensions = arguments.get("dimensions", "2048x1152")
            if quality not in ("720p", "1080p") or type(batch_size) is not int or batch_size not in (1, 4):
                raise ValueError("Calidad o tamaño de lote no válidos.")
            match = _DIMENSIONS.fullmatch(dimensions) if isinstance(dimensions, str) else None
            if not match or any(not 512 <= int(part) <= 4096 for part in match.groups()):
                raise ValueError("Las dimensiones deben ser ancho x alto entre 512 y 4096.")
            params: dict[str, Any] = {
                "prompt": prompt.strip(),
                "quality": quality,
                "batch_size": batch_size,
                "width_and_height": dimensions,
                "enhance_prompt": False,
            }
            for source, target in (("style_id", "style_id"), ("character_id", "custom_reference_id")):
                value = arguments.get(source)
                if value:
                    if not isinstance(value, str) or len(value) > 160:
                        raise ValueError(source + " no es válido.")
                    params[target] = value
            return self._request("POST", "/v1/text2image/soul", {"params": params})

        if name == "higgsfield_generate_video":
            image_url = self._https_url(arguments.get("image_url"), "image_url")
            motion_id = arguments.get("motion_id")
            if not isinstance(motion_id, str) or not motion_id.strip() or len(motion_id) > 160:
                raise ValueError("motion_id es obligatorio.")
            quality = arguments.get("quality", "standard")
            model = {"lite": "dop-lite", "turbo": "dop-turbo", "standard": "dop-preview"}.get(quality)
            if model is None:
                raise ValueError("quality debe ser lite, turbo o standard.")
            prompt = arguments.get("prompt", "")
            if not isinstance(prompt, str) or len(prompt) > 5000:
                raise ValueError("El prompt no puede superar 5 000 caracteres.")
            return self._request("POST", "/v1/image2video/dop", {"params": {
                "model": model,
                "prompt": prompt or "Cinematic video with natural motion",
                "input_images": [{"type": "image_url", "image_url": image_url}],
                "motions": [{"id": motion_id.strip(), "strength": 0.5}],
            }})

        if name == "higgsfield_generate_talking_head":
            image_url = self._https_url(arguments.get("image_url"), "image_url")
            audio_url = self._https_url(arguments.get("audio_url"), "audio_url")
            prompt = arguments.get("prompt")
            quality = arguments.get("quality", "high")
            duration = arguments.get("duration", 5)
            seed = arguments.get("seed", 42)
            if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 5000:
                raise ValueError("El prompt debe contener entre 1 y 5 000 caracteres.")
            if quality not in ("high", "mid") or type(duration) is not int or duration not in (5, 10, 15):
                raise ValueError("Calidad o duración no válidas.")
            if type(seed) is not int or not 1 <= seed <= 1_000_000:
                raise ValueError("seed debe estar entre 1 y 1 000 000.")
            return self._request("POST", "/v1/speak/higgsfield", {"params": {
                "input_image": {"type": "image_url", "image_url": image_url},
                "input_audio": {"type": "audio_url", "audio_url": audio_url},
                "prompt": prompt.strip(),
                "quality": quality,
                "duration": duration,
                "enhance_prompt": False,
                "seed": seed,
            }})

        if name == "higgsfield_upscale_media":
            media_url = self._https_url(arguments.get("media_url"), "media_url")
            model = arguments.get("model", "soul-pro")
            if model not in ("soul-pro", "nano-banana-pro"):
                raise ValueError("El modelo de mejora no es válido.")
            return self._request("POST", "/v1/upscale", {"params": {
                "input_image": {"type": "image_url", "image_url": media_url},
                "model": model,
            }})

        if name == "higgsfield_get_generation_status":
            job_id = arguments.get("job_set_id")
            if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
                raise ValueError("job_set_id no es válido.")
            return self._request("GET", "/v1/job-sets/" + quote(job_id, safe=""))

        if name == "higgsfield_get_usage_stats":
            return self._request("GET", "/v1/billing/credits")
        if name == "higgsfield_list_styles":
            return self._request("GET", "/v1/text2image/soul-styles")
        if name == "higgsfield_list_motions":
            return self._request("GET", "/v1/motions")
        raise ValueError("Herramienta Higgsfield desconocida.")

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in _TOOLS_BY_NAME:
            return self._text_result("Herramienta Higgsfield desconocida.", is_error=True)
        if not isinstance(arguments, dict):
            return self._text_result("Los argumentos deben ser un objeto JSON.", is_error=True)
        if not self.credentials_path.is_file():
            return self._text_result(
                "Configura HF_API_KEY y HF_SECRET en Herramientas → Higgsfield antes de generar.", is_error=True,
            )
        try:
            return self._text_result(self._call(name, arguments))
        except (HiggsfieldError, ValueError) as exc:
            return self._text_result(str(exc), is_error=True)
