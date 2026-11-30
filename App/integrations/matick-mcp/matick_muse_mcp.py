#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Puente MCP oficial de Matick Studio LM para Muse Meta (Meta IA CLI).

Solo usa la biblioteca estándar de Python y conecta exclusivamente con el
conector `/muse/*` local de Matick Studio LM (`http://127.0.0.1:8787`).
El token se lee internamente en memoria desde `datos/configuracion/api-muse.json`
y nunca se expone al modelo ni se guarda en la configuración de Muse CLI.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "1.0.0"
PROTOCOL = "2025-03-26"
MAX_INPUT = 262_144
MAX_OUTPUT = 262_144
MAX_UPLOAD_BYTES = 20 * 1024 * 1024

ROOT = Path(os.environ.get("MATICK_ROOT", r"C:\IA\Matick Studio LM")).resolve()
TOKEN_FILE = ROOT / "datos" / "configuracion" / "api-muse.json"

_SECRETO_RE = re.compile(
    r"matick-(?:muse-)?[0-9a-f]{24,}"
    r"|(?i:bearer)\s+[A-Za-z0-9_\-.~+/=]{16,}"
    r"|(?:sk|pk|rk|ghp|gho)[-_][A-Za-z0-9_\-]{16,}"
)


class BridgeError(Exception):
    pass


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise BridgeError("Matick devolvió una redirección no permitida.")


def _sanear(texto: Any) -> Any:
    if isinstance(texto, str):
        return _SECRETO_RE.sub("[oculto]", texto)
    if isinstance(texto, list):
        return [_sanear(x) for x in texto]
    if isinstance(texto, dict):
        out: dict[str, Any] = {}
        for k, v in texto.items():
            kl = str(k).lower()
            if any(s in kl for s in ("token", "secret", "api_key", "apikey", "password")):
                out[k] = "[oculto]"
            else:
                out[k] = _sanear(v)
        return out
    return texto


def _base_url() -> str:
    base = os.environ.get("MATICK_CLOUD_URL", "http://127.0.0.1:8787").rstrip("/")
    uri = urlsplit(base)
    if (
        uri.scheme not in ("http", "https")
        or not uri.hostname
        or uri.username
        or uri.password
        or uri.query
        or uri.fragment
        or uri.path not in ("", "/")
    ):
        raise BridgeError("MATICK_CLOUD_URL inválida.")
    if uri.scheme == "http" and uri.hostname.lower() not in ("localhost", "127.0.0.1", "::1"):
        raise BridgeError("Solo se permite HTTP hacia localhost/127.0.0.1.")
    return base


def _leer_token_muse() -> str:
    env_tok = os.environ.get("MATICK_MUSE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if not TOKEN_FILE.is_file():
        raise BridgeError(
            "No existe datos/configuracion/api-muse.json. Abre Matick Studio LM para generar la clave de Muse."
        )
    try:
        datos = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BridgeError("No se pudo leer api-muse.json.") from exc
    token = str(datos.get("token") or "").strip()
    if not token or "\r" in token or "\n" in token:
        raise BridgeError("api-muse.json no contiene un token válido.")
    return token


_RUTAS_PERMITIDAS = frozenset({
    "/muse/health",
    "/muse/v1/status",
    "/muse/v1/models",
    "/muse/v1/models/load",
    "/muse/v1/chat/completions",
    "/muse/v1/esfuerzo",
    "/muse/v1/monitor",
    "/muse/v1/en-vivo",
    "/muse/v1/pantalla",
    "/muse/v1/detener",
    "/muse/v1/sistema",
    "/muse/v1/bitacora",
    "/muse/v1/avisos",
    "/muse/v1/avisos/ack",
    "/muse/v1/objetivos",
    "/muse/v1/archivos/subir",
    "/muse/v1/archivos/recibidos",
    "/muse/v1/mascota/hablar",
    "/muse/v1/escritorio",
    "/muse/v1/escritorio/ventanas",
    "/muse/v1/escritorio/captura",
    "/muse/v1/herramientas",
    "/muse/v1/buzon",
})


def matick_call(
    path: str,
    *,
    method: str = "GET",
    query: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    public: bool = False,
    timeout: int = 30,
) -> dict[str, Any]:
    if path not in _RUTAS_PERMITIDAS:
        raise BridgeError(f"Ruta no permitida para Muse MCP: {path}")
    url = _base_url() + path
    if query:
        limpio_q = {k: str(v) for k, v in query.items() if v is not None and str(v) != ""}
        if limpio_q:
            url += "?" + urlencode(limpio_q)
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Matick-Muse-MCP/1.0",
    }
    if not public:
        headers["Authorization"] = "Bearer " + _leer_token_muse()
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = Request(url, data=data, headers=headers, method=method.upper())
    try:
        with build_opener(RejectRedirect()).open(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            blob = resp.read(MAX_OUTPUT + 1)
    except HTTPError as exc:
        detalle = ""
        try:
            detalle = exc.read(1200).decode("utf-8", "replace")
        except OSError:
            pass
        raise BridgeError(f"Matick respondió HTTP {exc.code}: {_sanear(detalle)[:400]}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise BridgeError(
            "No pude conectar con Matick Studio LM en 127.0.0.1:8787. Verifica que Matick esté abierto."
        ) from exc
    if "application/json" not in ctype.lower():
        return {"ok": True, "content_type": ctype, "bytes": len(blob)}
    if len(blob) > MAX_OUTPUT:
        raise BridgeError("La respuesta de Matick superó el límite de tamaño seguro.")
    try:
        parsed = json.loads(blob.decode("utf-8", "replace"))
    except ValueError as exc:
        raise BridgeError("Matick devolvió JSON inválido.") from exc
    return _sanear(parsed)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "matick_estado",
        "description": (
            "Consulta el estado en vivo de Matick Studio LM (salud, modelo cargado, GPU/VRAM, "
            "capacidades activas de Muse y avisos pendientes)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "incluir_monitor": {
                    "type": "boolean",
                    "description": "Si es true, incluye métricas de GPU/VRAM, tareas y estado completo.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_chat",
        "description": (
            "Envía un mensaje o tarea a Matick Studio LM vía /muse/v1/chat/completions "
            "(soporta chat, Trabajo completo, diseño 3D en 2 pasadas con Blender/FreeCAD, PDF, Excel, "
            "consulta de /resultado y conversación continua)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mensaje": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16000,
                    "description": "Texto o instrucción para Matick Studio LM.",
                },
                "modelo": {
                    "type": "string",
                    "description": "Opcional: clave o nombre del modelo en Matick (vacío usa el activo).",
                },
                "historial": {
                    "type": "array",
                    "description": "Opcional: turnos previos [{role, content}] para dar contexto.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {"type": "string", "enum": ["system", "user", "assistant"]},
                            "content": {"type": "string"},
                        },
                        "required": ["role", "content"],
                    },
                },
            },
            "required": ["mensaje"],
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_modelos",
        "description": "Lista los modelos disponibles en Matick Studio LM o carga uno específico.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cargar_modelo": {
                    "type": "string",
                    "description": "Opcional: si se indica, solicita cargar ese modelo en Matick.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_en_vivo",
        "description": "Lee eventos recientes del panel En Vivo de Matick y avisos pendientes para Muse.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desde": {"type": "integer", "minimum": 0, "description": "Cursor inicial de eventos (default 0)."},
                "limite": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Máximo de eventos."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_sistema",
        "description": "Consulta motores/IAs, herramientas MCP activas, nivel de esfuerzo o bitácora de Muse en Matick.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vista": {
                    "type": "string",
                    "enum": ["sistema", "herramientas", "esfuerzo", "bitacora", "buzon"],
                    "description": "Sección a consultar (default: sistema).",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_mascota_hablar",
        "description": "Envía un mensaje a la mascota Mini Clare en el escritorio de Morlet (texto y opcional voz).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "texto": {"type": "string", "minLength": 1, "maxLength": 1000},
                "hablar": {"type": "boolean", "description": "Si es true, lo lee en voz alta (default true)."},
            },
            "required": ["texto"],
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_objetivos",
        "description": "Lista objetivos persistentes de Matick o crea uno si el candado de objetivos está activo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["listar", "crear"], "description": "Default: listar."},
                "objetivo": {"type": "string", "description": "Descripción del objetivo si accion='crear'."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_escritorio",
        "description": "Consulta el estado del escritorio local o las ventanas abiertas en la PC (según candados de Muse).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["estado", "ventanas"], "description": "Default: estado."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_subir_archivo",
        "description": "Sube un archivo local (imagen, PDF, documento) a la bandeja de Muse en Matick Studio LM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ruta": {"type": "string", "minLength": 1, "description": "Ruta absoluta del archivo local."}
            },
            "required": ["ruta"],
            "additionalProperties": False,
        },
    },
    {
        "name": "matick_detener",
        "description": "Detiene la generación o tarea actualmente en ejecución dentro de Matick Studio LM.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise BridgeError("Los argumentos deben ser un objeto JSON.")

    if name == "matick_estado":
        salud = matick_call("/muse/health", public=True, timeout=10)
        estado = matick_call("/muse/v1/status", timeout=15)
        res: dict[str, Any] = {"health": salud, "status": estado}
        if arguments.get("incluir_monitor", True):
            try:
                res["monitor"] = matick_call("/muse/v1/monitor", timeout=15)
            except BridgeError as exc:
                res["monitor_aviso"] = str(exc)
        return res

    if name == "matick_chat":
        mensaje = str(arguments.get("mensaje") or "").strip()
        if not mensaje:
            raise BridgeError("Falta el campo 'mensaje'.")
        mensajes: list[dict[str, str]] = []
        for item in arguments.get("historial") or []:
            if isinstance(item, dict) and item.get("role") in ("system", "user", "assistant"):
                mensajes.append({"role": str(item["role"]), "content": str(item.get("content") or "")})
        mensajes.append({"role": "user", "content": mensaje})
        cuerpo: dict[str, Any] = {"messages": mensajes, "stream": False}
        modelo = str(arguments.get("modelo") or "").strip()
        if modelo:
            cuerpo["model"] = modelo
        r = matick_call("/muse/v1/chat/completions", method="POST", body=cuerpo, timeout=240)
        texto = ""
        choices = r.get("choices")
        if isinstance(choices, list) and choices:
            texto = str(((choices[0] or {}).get("message") or {}).get("content") or "")
        return {
            "respuesta": texto,
            "model": r.get("model"),
            "matick": r.get("matick"),
            "raw": r if not texto else None,
        }

    if name == "matick_modelos":
        cargar = str(arguments.get("cargar_modelo") or "").strip()
        if cargar:
            return matick_call("/muse/v1/models/load", method="POST", body={"model": cargar}, timeout=120)
        return matick_call("/muse/v1/models", timeout=20)

    if name == "matick_en_vivo":
        desde = int(arguments.get("desde") or 0)
        limite = int(arguments.get("limite") or 30)
        eventos = matick_call("/muse/v1/en-vivo", query={"desde": desde, "limite": limite}, timeout=15)
        avisos = matick_call("/muse/v1/avisos", timeout=15)
        return {"en_vivo": eventos, "avisos": avisos}

    if name == "matick_sistema":
        vista = str(arguments.get("vista") or "sistema").strip().lower()
        mapa = {
            "sistema": "/muse/v1/sistema",
            "herramientas": "/muse/v1/herramientas",
            "esfuerzo": "/muse/v1/esfuerzo",
            "bitacora": "/muse/v1/bitacora",
            "buzon": "/muse/v1/buzon",
        }
        if vista not in mapa:
            raise BridgeError(f"Vista desconocida: {vista}")
        return matick_call(mapa[vista], timeout=20)

    if name == "matick_mascota_hablar":
        texto = str(arguments.get("texto") or "").strip()
        if not texto:
            raise BridgeError("Falta el campo 'texto'.")
        return matick_call(
            "/muse/v1/mascota/hablar",
            method="POST",
            body={"texto": texto, "hablar": arguments.get("hablar", True) is not False},
            timeout=20,
        )

    if name == "matick_objetivos":
        accion = str(arguments.get("accion") or "listar").strip().lower()
        if accion == "crear":
            obj = str(arguments.get("objetivo") or "").strip()
            if not obj:
                raise BridgeError("Falta el campo 'objetivo'.")
            return matick_call(
                "/muse/v1/objetivos",
                method="POST",
                body={"accion": "crear", "objetivo": obj},
                timeout=30,
            )
        return matick_call("/muse/v1/objetivos", timeout=15)

    if name == "matick_escritorio":
        accion = str(arguments.get("accion") or "estado").strip().lower()
        ruta = "/muse/v1/escritorio/ventanas" if accion == "ventanas" else "/muse/v1/escritorio"
        return matick_call(ruta, timeout=15)

    if name == "matick_subir_archivo":
        ruta = Path(str(arguments.get("ruta") or "").strip()).expanduser().resolve()
        if not ruta.is_file():
            raise BridgeError("El archivo indicado no existe.")
        tam = ruta.stat().st_size
        if tam <= 0 or tam > MAX_UPLOAD_BYTES:
            raise BridgeError("El archivo está vacío o supera el límite de 20 MB.")
        datos_b64 = base64.b64encode(ruta.read_bytes()).decode("ascii")
        return matick_call(
            "/muse/v1/archivos/subir",
            method="POST",
            body={"nombre": ruta.name, "base64": datos_b64},
            timeout=60,
        )

    if name == "matick_detener":
        return matick_call("/muse/v1/detener", method="POST", body={}, timeout=15)

    raise BridgeError(f"Herramienta desconocida: {name}")


def dispatch(message: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"error": {"code": -32600, "message": "Solicitud JSON-RPC inválida"}}
    method = message.get("method")
    if method == "initialize":
        proto = str(((message.get("params") or {}).get("protocolVersion")) or PROTOCOL)
        return {
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "matick-studio-lm-muse", "version": VERSION},
            }
        }
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return {"error": {"code": -32602, "message": "Parámetros inválidos"}}
        try:
            payload = call_tool(str(params.get("name") or ""), params.get("arguments") or {})
            return {
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "isError": False,
                }
            }
        except BridgeError as exc:
            return {
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                }
            }
    if isinstance(method, str) and method.startswith("notifications/"):
        return None
    return {"error": {"code": -32601, "message": f"Método no implementado: {method}"}}


def serve(stdin=sys.stdin, stdout=sys.stdout) -> None:
    for raw in stdin:
        if not raw or len(raw) > MAX_INPUT:
            continue
        try:
            request = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(request, dict) or "id" not in request:
            continue
        result = dispatch(request)
        if result is None:
            continue
        result["jsonrpc"] = "2.0"
        result["id"] = request["id"]
        try:
            stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
            stdout.flush()
        except BrokenPipeError:
            break


if __name__ == "__main__":
    serve()
