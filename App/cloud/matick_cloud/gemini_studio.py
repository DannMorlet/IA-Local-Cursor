"""Gemini Studio para Matick Studio LM — integración nativa con Google Gemini Interactions API.

Usa la API oficial de Google (`https://generativelanguage.googleapis.com/v1beta/interactions` con
`Api-Revision: 2026-05-20`) sin dependencias externas (solo librería estándar de Python 3.15).
Capacidades:
  - Chat frontera con Gemini 4 (Hydrogen, Argon, Carbon) + streaming SSE, pensamiento visible,
    Google Search grounding, imágenes y memoria stateful (`previous_interaction_id`).
  - Deep Research (`deep-research-preview-04-2026` / `deep-research-max-preview-04-2026`) en
    segundo plano con seguimiento de estado y guardado automático de reportes Markdown.
  - Generación y edición conversacional de imágenes con Nano Banana 2.1 (`gemini-nano-banana-2.1`).
  - Síntesis de voz expresiva y multi-hablante con Gemini 3.8 TTS (`gemini-3.8-flash-tts`).

Privacidad y seguridad:
  - La API key se cifra con Windows DPAPI en `datos\\configuracion\\nube-gemini.dpapi` (compartida
    con `@gemini` en `nube.py`) o se toma de `GEMINI_API_KEY` si ya está definida en el entorno.
  - Matick nunca expone la clave completa en logs ni respuestas HTTP.
  - Solo sale a Google lo que la persona escribe o adjunta explícitamente en Gemini Studio o con `@gemini`.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener

from .conectores import _dpapi
from .provider import NoRedirect

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
API_REVISION = "2026-05-20"
USER_AGENT = "matick-studio-lm-gemini-studio/1.0"
DEFAULT_SYSTEM_PROMPT = (
    "Eres un asistente de Gemini integrado dentro de Matick Studio LM v2.0 (en la PC de Morlet). "
    "Piensa y responde SIEMPRE en español de México natural, cercano y técnico (trata a Morlet como «Mi Lord»). "
    "Conoces y reconoces las capacidades reales de Matick Studio LM v2.0: "
    "`Matick Code.exe` v2.0 (herramienta `matick_code_agente`: agente nativo de ingeniería en consola en español mexicano con 19 herramientas, "
    "sesiones persistentes SQLite, modo Plan solo lectura, puntos de control `/deshacer`, subagentes, Git worktrees, MCP, habilidades y ejecución `--fondo`), "
    "`matick_code` (8 entornos portables: Python 3.15 + librería `matickcode`, Node 26, TypeScript, C# .NET 8, Java 21, SQL SQLite, PowerShell 7.7.0 y CMD), "
    "archivos, edición precisa, navegador interno, RAG local, PDFs hasta 2,000 págs. con Memoria Editorial PDF, Office, "
    "Blender 5.3 / FreeCAD 1.1.4 con Memoria Evolutiva 3D, Matick Música Studio IA local en RTX 5060 "
    "(ACE-Step 1.5 para canciones cantadas MP3/WAV reales, Qwen3-TTS para crear/clonar voces con IA, Demucs para stems y Memoria Musical) y cámaras. "
    "NUNCA digas que eres solo un modelo de texto que no puede crear música MP3, voces IA, 3D o PDFs ni recomiendes Suno/Udio: Matick lo hace en local y remoto. "
    "Cuando tengas herramientas activas en el turno, ÚSALAS realmente siguiendo el ciclo de ingeniería (explorar → planear → ejecutar/editar → verificar con evidencia) "
    "en lugar de dar respuestas teóricas o inventar limitaciones obsoletas."
)

MODELOS_CHAT: list[dict[str, str]] = [
    {"id": "gemini-3.5-flash-lite", "nombre": "Gemini 3.5 Flash-Lite (Gratis · rápido)", "descripcion": "Disponible en plan gratuito · 1M contexto, baja latencia"},
    {"id": "gemini-3.1-flash-lite", "nombre": "Gemini 3.1 Flash-Lite (Gratis · ligero)", "descripcion": "Disponible en plan gratuito · respuestas muy ágiles"},
    {"id": "gemini-3.8-flash", "nombre": "Gemini 3.8 Flash (Gratis · avanzado)", "descripcion": "Disponible en plan gratuito · puede tener picos de demanda"},
    {"id": "gemini-4-hydrogen", "nombre": "Gemini 4 Hydrogen (Frontera equilibrado)", "descripcion": "Multimodal y agéntico (1M contexto)"},
    {"id": "gemma-4-31b-it", "nombre": "Gemma 4 31B (Gratis · modelo abierto)", "descripcion": "Gemma 4 denso de 31B en la nube"},
    {"id": "gemini-4-argon", "nombre": "Gemini 4 Argon (Plan de pago · código)", "descripcion": "Requiere facturación en Google AI Studio"},
    {"id": "gemini-4-carbon", "nombre": "Gemini 4 Carbon (Plan de pago · máximo)", "descripcion": "Requiere facturación en Google AI Studio"},
]
FALLBACK_GRATIS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

AGENTES_INVESTIGACION: list[dict[str, str]] = [
    {"id": "deep-research-preview-04-2026", "nombre": "Deep Research", "descripcion": "Investigación autónoma rápida con citas"},
    {"id": "deep-research-max-preview-04-2026", "nombre": "Deep Research Max", "descripcion": "Máxima exhaustividad y síntesis profunda"},
]

MODELOS_IMAGEN: list[dict[str, str]] = [
    {"id": "gemini-nano-banana-2.1", "nombre": "Nano Banana 2.1", "descripcion": "Recomendado: alta fidelidad, texto limpio y edición multi-turno"},
    {"id": "gemini-3-pro-image", "nombre": "Nano Banana Pro", "descripcion": "Calidad premium con razonamiento visual avanzado"},
    {"id": "gemini-3.1-flash-lite-image", "nombre": "Nano Banana 2 Lite", "descripcion": "Generación ultra rápida y económica"},
]

MODELOS_VOZ: list[dict[str, str]] = [
    {"id": "gemini-3.8-flash-tts", "nombre": "Gemini 3.8 Flash TTS", "descripcion": "Voz expresiva con control de estilo y multi-hablante"},
    {"id": "gemini-3.8-flash-lite-tts", "nombre": "Gemini 3.8 Flash-Lite TTS", "descripcion": "Síntesis rápida y económica para alto volumen"},
]

VOCES_TTS: list[dict[str, str]] = [
    {"id": "Kore", "estilo": "Firme"},
    {"id": "Puck", "estilo": "Animada"},
    {"id": "Aoede", "estilo": "Fresca"},
    {"id": "Charon", "estilo": "Informativa"},
    {"id": "Fenrir", "estilo": "Expresiva"},
    {"id": "Leda", "estilo": "Juvenil"},
    {"id": "Orus", "estilo": "Seria"},
    {"id": "Zephyr", "estilo": "Brillante"},
    {"id": "Sulafat", "estilo": "Cálida"},
    {"id": "Achird", "estilo": "Amigable"},
    {"id": "Algieba", "estilo": "Suave"},
    {"id": "Gacrux", "estilo": "Madura"},
    {"id": "Sadachbia", "estilo": "Vivaz"},
    {"id": "Sadaltager", "estilo": "Conocedora"},
    {"id": "Vindemiatrix", "estilo": "Gentil"},
]

ASPECT_RATIOS = ("1:1", "16:9", "9:16", "4:3", "3:4")
IMAGE_SIZES = ("1K", "2K")
THINKING_LEVELS = ("low", "medium", "high")

_IDS_CHAT = {m["id"] for m in MODELOS_CHAT}
_IDS_INV = {a["id"] for a in AGENTES_INVESTIGACION}
_IDS_IMG = {m["id"] for m in MODELOS_IMAGEN}
_IDS_VOZ = {m["id"] for m in MODELOS_VOZ}
_IDS_VOCES = {v["id"] for v in VOCES_TTS}

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9_.:-]{4,180}$")
_SAFE_FILE_RX = re.compile(r"^[A-Za-z0-9._-]{4,120}$")
_DATA_URL_RX = re.compile(r"^data:(image/(?:png|jpeg|jpg|webp|gif));base64,([A-Za-z0-9+/=\s]+)$", re.I)
_DIALOGO_RX = re.compile(r"^\s*([A-Za-zÁÉÍÓÚáéíóúÑñ0-9_-]{1,24})\s*:\s*(.+?)\s*$")
_STORE_LOCK = threading.RLock()


class GeminiStudioError(RuntimeError):
    """Error legible para mostrar en la interfaz de Matick."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clave_path(root: Path) -> Path:
    return Path(root) / "datos" / "configuracion" / "nube-gemini.dpapi"


def _gemini_dir(root: Path) -> Path:
    return Path(root) / "datos" / "gemini"


def leer_clave(root: Path) -> tuple[str, str]:
    """Lee la API key desde DPAPI (preferido) o desde GEMINI_API_KEY / GOOGLE_API_KEY."""
    path = _clave_path(root)
    if path.is_file():
        try:
            clave = _dpapi(path.read_bytes(), False).decode("utf-8").strip()
            if clave:
                return clave, "dpapi"
        except (OSError, ValueError):
            pass
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (os.environ.get(var) or "").strip()
        if val:
            return val, "entorno:" + var
    return "", ""


def _enmascarar(clave: str) -> str:
    if not clave:
        return ""
    return "••••" + clave[-4:] if len(clave) >= 8 else "••••"


def guardar_clave(root: Path, api_key: Any) -> dict[str, Any]:
    if not isinstance(api_key, str):
        raise ValueError("Envía la clave de API como texto.")
    limpia = api_key.strip()
    if len(limpia) < 20 or any(ch.isspace() for ch in limpia):
        raise ValueError("La clave de Gemini API parece inválida (debe tener al menos 20 caracteres y sin espacios).")
    cifrada = _dpapi(limpia.encode("utf-8"), True)
    path = _clave_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(cifrada)
    os.replace(tmp, path)
    return estado(root)


def eliminar_clave(root: Path) -> dict[str, Any]:
    path = _clave_path(root)
    try:
        if path.is_file():
            path.unlink()
    except OSError as exc:
        raise GeminiStudioError("No pude borrar el archivo de clave cifrada: " + str(exc)[:180], 500) from exc
    return estado(root)


def _leer_lista_json(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _guardar_lista_json(path: Path, items: list[dict[str, Any]], limite: int = 40) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[:limite], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def estado(root: Path) -> dict[str, Any]:
    clave, fuente = leer_clave(root)
    base = _gemini_dir(root)
    with _STORE_LOCK:
        investigaciones = _leer_lista_json(base / "investigaciones.json")[:15]
        galeria = _leer_lista_json(base / "galeria.json")[:18]
        audios = _leer_lista_json(base / "audios.json")[:18]
    return {
        "configurada": bool(clave),
        "fuente": fuente,
        "cuenta": _enmascarar(clave),
        "archivo_clave": str(_clave_path(root)),
        "api_base": API_BASE,
        "api_revision": API_REVISION,
        "modelos_chat": MODELOS_CHAT,
        "agentes_investigacion": AGENTES_INVESTIGACION,
        "modelos_imagen": MODELOS_IMAGEN,
        "modelos_voz": MODELOS_VOZ,
        "voces_tts": VOCES_TTS,
        "aspect_ratios": list(ASPECT_RATIOS),
        "image_sizes": list(IMAGE_SIZES),
        "investigaciones": investigaciones,
        "galeria": galeria,
        "audios": audios,
    }


def _headers(clave: str, json_body: bool = True) -> dict[str, str]:
    h = {
        "x-goog-api-key": clave,
        "Api-Revision": API_REVISION,
        "User-Agent": USER_AGENT,
    }
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def _mensaje_http(code: int, body: str) -> str:
    detalle = ""
    try:
        parsed = json.loads(body)
        err = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(err, dict):
            detalle = str(err.get("message") or err.get("status") or "")[:320]
        elif isinstance(err, str):
            detalle = err[:320]
    except ValueError:
        detalle = body.strip()[:260]
    causa = {
        400: "la solicitud fue rechazada por parámetros inválidos",
        401: "la clave de Gemini API no es válida o fue revocada",
        403: "la clave no tiene permisos para este modelo o región",
        404: "el modelo o la interacción solicitada no se encontró",
        429: "se alcanzó el límite de cuota en Google AI Studio (en plan gratuito, Google Search y modelos como Argon/Carbon requieren facturación; usa Gemini 3.5 Flash-Lite sin Google Search)",
        503: "Google tiene saturados sus modelos en este momento (Matick ya reintentó y probó la API clásica); espera un minuto y vuelve a intentar",
    }.get(code, "la API de Gemini devolvió un error")
    return f"Gemini API respondió HTTP {code}: {causa}." + (f" Detalle: {detalle}" if detalle else "")


def _request_json(
    method: str,
    url: str,
    clave: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = Request(url, data=data, method=method, headers=_headers(clave, json_body=payload is not None))
    try:
        with build_opener(NoRedirect()).open(req, timeout=timeout) as resp:
            raw = resp.read()
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except OSError:
            pass
        raise GeminiStudioError(_mensaje_http(exc.code, body), exc.code if 400 <= exc.code < 600 else 502) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise GeminiStudioError(f"No pude conectar con Google Gemini API: {str(exc)[:220]}", 502) from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise GeminiStudioError("Gemini API devolvió una respuesta JSON inválida.", 502) from exc
    if not isinstance(parsed, dict):
        raise GeminiStudioError("Gemini API devolvió un formato inesperado.", 502)
    return parsed


def _texto_de_bloque(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        if isinstance(item.get("text"), str):
            return item["text"]
        content = item.get("content")
        if isinstance(content, dict) and isinstance(content.get("text"), str):
            return content["text"]
        if isinstance(content, list):
            return "".join(_texto_de_bloque(c) for c in content)
    if isinstance(item, list):
        return "".join(_texto_de_bloque(c) for c in item)
    return ""


def extraer_pasos(data: dict[str, Any]) -> dict[str, Any]:
    """Extrae texto, pensamiento, imágenes, audios, búsquedas y uso de un objeto Interaction."""
    textos: list[str] = []
    pensamientos: list[str] = []
    imagenes: list[dict[str, str]] = []
    audios: list[dict[str, str]] = []
    consultas: list[str] = []
    fuentes: list[dict[str, str]] = []
    urls_vistas: set[str] = set()
    function_calls: list[dict[str, Any]] = []
    raw_steps: list[dict[str, Any]] = []

    steps = data.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            raw_steps.append(dict(step))
            stype = str(step.get("type") or "")
            if stype == "model_output":
                for bloque in step.get("content") or []:
                    if not isinstance(bloque, dict):
                        continue
                    btype = str(bloque.get("type") or "")
                    if btype == "text" and isinstance(bloque.get("text"), str):
                        textos.append(bloque["text"])
                    elif btype == "image" and bloque.get("data"):
                        imagenes.append({
                            "data": str(bloque["data"]),
                            "mime_type": str(bloque.get("mime_type") or "image/png"),
                        })
                    elif btype == "audio" and bloque.get("data"):
                        audios.append({
                            "data": str(bloque["data"]),
                            "mime_type": str(bloque.get("mime_type") or "audio/wav"),
                        })
            elif stype == "thought":
                resumen = _texto_de_bloque(step.get("summary"))
                if resumen.strip():
                    pensamientos.append(resumen.strip())
            elif stype == "google_search_call":
                args = step.get("arguments") or {}
                for q in args.get("queries") or []:
                    q_str = str(q).strip()
                    if q_str and q_str not in consultas:
                        consultas.append(q_str)
            elif stype == "google_search_result":
                resultados = step.get("result")
                if isinstance(resultados, list):
                    for r in resultados:
                        if not isinstance(r, dict):
                            continue
                        url = str(r.get("url") or r.get("uri") or "").strip()
                        titulo = str(r.get("title") or url).strip()[:160]
                        if url and url.startswith(("http://", "https://")) and url not in urls_vistas:
                            urls_vistas.add(url)
                            fuentes.append({"titulo": titulo, "url": url})
            elif stype == "function_call":
                fname = str(step.get("name") or "").strip()
                if fname:
                    fargs = step.get("arguments")
                    if isinstance(fargs, str):
                        try:
                            parsed_args = json.loads(fargs)
                            fargs = parsed_args if isinstance(parsed_args, dict) else {}
                        except ValueError:
                            fargs = {}
                    elif not isinstance(fargs, dict):
                        fargs = {}
                    function_calls.append({
                        "id": str(step.get("id") or f"gm_fc_{len(function_calls) + 1}"),
                        "name": fname,
                        "arguments": fargs,
                    })

    # Respaldo por si algún modelo devolviera output_text o outputs legacy.
    if not textos:
        if isinstance(data.get("output_text"), str) and data["output_text"].strip():
            textos.append(data["output_text"])
        elif isinstance(data.get("outputs"), list):
            for out in data["outputs"]:
                if isinstance(out, dict):
                    if out.get("type") == "text" and isinstance(out.get("text"), str):
                        textos.append(out["text"])
                    elif out.get("type") == "image" and out.get("data"):
                        imagenes.append({"data": str(out["data"]), "mime_type": str(out.get("mime_type") or "image/png")})
                    elif out.get("type") == "audio" and out.get("data"):
                        audios.append({"data": str(out["data"]), "mime_type": str(out.get("mime_type") or "audio/wav")})
                    elif out.get("type") == "function_call" and out.get("name"):
                        fargs = out.get("arguments")
                        if isinstance(fargs, str):
                            try:
                                parsed_args = json.loads(fargs)
                                fargs = parsed_args if isinstance(parsed_args, dict) else {}
                            except ValueError:
                                fargs = {}
                        elif not isinstance(fargs, dict):
                            fargs = {}
                        function_calls.append({
                            "id": str(out.get("id") or f"gm_fc_{len(function_calls) + 1}"),
                            "name": str(out["name"]).strip(),
                            "arguments": fargs,
                        })

    uso_crudo = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    usage = {
        "input_tokens": int(uso_crudo.get("total_input_tokens") or uso_crudo.get("input_tokens") or 0),
        "output_tokens": int(uso_crudo.get("total_output_tokens") or uso_crudo.get("output_tokens") or 0),
        "thought_tokens": int(uso_crudo.get("total_thought_tokens") or uso_crudo.get("thought_tokens") or 0),
        "total_tokens": int(uso_crudo.get("total_tokens") or 0),
    }
    if not usage["total_tokens"] and (usage["input_tokens"] or usage["output_tokens"]):
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"] + usage["thought_tokens"]

    return {
        "id": str(data.get("id") or ""),
        "status": str(data.get("status") or ""),
        "texto": "".join(textos).strip(),
        "pensamiento": "\n\n".join(pensamientos).strip(),
        "imagenes": imagenes,
        "audios": audios,
        "consultas": consultas,
        "fuentes": fuentes,
        "function_calls": function_calls,
        "raw_steps": raw_steps,
        "usage": usage,
    }


def verificar_clave(root: Path, clave_temporal: str | None = None) -> dict[str, Any]:
    if clave_temporal is not None and str(clave_temporal).strip():
        clave = str(clave_temporal).strip()
    else:
        clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError("Todavía no hay una clave de Gemini API configurada.", 400)
    res = _request_json("GET", f"{API_BASE}/models?pageSize=3", clave, timeout=20)
    modelos = res.get("models") if isinstance(res.get("models"), list) else []
    return {
        "ok": True,
        "cuenta": _enmascarar(clave),
        "modelos_detectados": len(modelos),
        "mensaje": "Conexión verificada con Google Gemini API.",
    }


def _normalizar_imagenes(imagenes: Any) -> list[dict[str, str]]:
    if not isinstance(imagenes, list):
        return []
    salida: list[dict[str, str]] = []
    for item in imagenes[:6]:
        if isinstance(item, str):
            m = _DATA_URL_RX.match(item.strip())
            if not m:
                continue
            mime = m.group(1).lower()
            if mime == "image/jpg":
                mime = "image/jpeg"
            b64 = re.sub(r"\s+", "", m.group(2))
            if len(b64) > 16 * 1024 * 1024:
                raise ValueError("Una imagen adjunta excede el límite permitido (12 MB).")
            salida.append({"type": "image", "data": b64, "mime_type": mime})
        elif isinstance(item, dict) and item.get("data"):
            mime = str(item.get("mime_type") or "image/jpeg").lower()
            if mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                continue
            b64 = re.sub(r"\s+", "", str(item["data"]))
            salida.append({"type": "image", "data": b64, "mime_type": mime})
    return salida


def _ext_para_mime(mime: str, defecto: str) -> str:
    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "audio/wav": ".wav",
        "audio/mpeg": ".mp3",
        "audio/ogg": ".ogg",
    }.get(mime.lower(), defecto)


def _guardar_binario(root: Path, tipo: str, prefijo: str, datos: bytes, ext: str) -> dict[str, Any]:
    carpeta = _gemini_dir(root) / tipo
    carpeta.mkdir(parents=True, exist_ok=True)
    marca = datetime.now().strftime("%Y%m%d-%H%M%S")
    nombre = f"{prefijo}-{marca}-{secrets.token_hex(3)}{ext}"
    ruta = carpeta / nombre
    ruta.write_bytes(datos)
    return {
        "nombre": nombre,
        "ruta": str(ruta),
        "bytes": len(datos),
        "url": f"/v1/gemini/archivo?tipo={quote(tipo)}&nombre={quote(nombre)}",
    }


def _ejecutar_chat_uno(
    root: Path,
    clave: str,
    modelo: str,
    entrada: Any,
    *,
    previous_interaction_id: str,
    thinking_level: str,
    google_search: bool,
    system_instruction: str,
    stream: bool,
    on_event: Callable[[dict[str, Any]], None] | None,
    timeout: int = 240,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": modelo,
        "input": entrada,
        "system_instruction": (system_instruction or DEFAULT_SYSTEM_PROMPT)[:4000],
        "generation_config": {
            "thinking_level": thinking_level,
            "thinking_summaries": "auto",
        },
    }
    if previous_interaction_id:
        payload["previous_interaction_id"] = previous_interaction_id
    if google_search:
        payload["tools"] = [{"type": "google_search"}]

    t0 = time.perf_counter()
    if not stream:
        crudo = _request_json("POST", f"{API_BASE}/interactions", clave, payload=payload, timeout=timeout)
        res = extraer_pasos(crudo)
        res["model"] = modelo
        res["duracion_ms"] = int((time.perf_counter() - t0) * 1000)
        res["google_search"] = bool(google_search)
        return res

    payload["stream"] = True
    req = Request(
        f"{API_BASE}/interactions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={**_headers(clave, json_body=True), "Accept": "text/event-stream"},
    )
    textos: list[str] = []
    pensamientos: list[str] = []
    consultas: list[str] = []
    fuentes: list[dict[str, str]] = []
    urls_vistas: set[str] = set()
    interaccion_id = ""
    status_final = "completed"
    usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "thought_tokens": 0, "total_tokens": 0}
    imagenes_guardadas: list[dict[str, Any]] = []

    def emitir(ev: dict[str, Any]) -> None:
        if on_event is not None:
            on_event(ev)

    try:
        with build_opener(NoRedirect()).open(req, timeout=timeout) as resp:
            evento_nombre = ""
            data_buf: list[str] = []

            def procesar_evento() -> None:
                nonlocal interaccion_id, status_final, usage, evento_nombre
                if not data_buf:
                    evento_nombre = ""
                    return
                crudo_str = "\n".join(data_buf).strip()
                data_buf.clear()
                ev_hint = evento_nombre
                evento_nombre = ""
                if not crudo_str or crudo_str == "[DONE]":
                    return
                try:
                    ev = json.loads(crudo_str)
                except ValueError:
                    return
                if not isinstance(ev, dict):
                    return
                etype = str(ev.get("event_type") or ev_hint or "")
                if etype == "interaction.created":
                    inter = ev.get("interaction") or {}
                    if isinstance(inter, dict) and inter.get("id"):
                        interaccion_id = str(inter["id"])
                        emitir({"tipo": "meta", "interaction_id": interaccion_id, "model": modelo})
                elif etype == "step.start":
                    step = ev.get("step") or {}
                    if isinstance(step, dict):
                        stype = str(step.get("type") or "")
                        if stype == "google_search_call":
                            for q in (step.get("arguments") or {}).get("queries") or []:
                                q_str = str(q).strip()
                                if q_str and q_str not in consultas:
                                    consultas.append(q_str)
                                    emitir({"tipo": "busqueda", "consulta": q_str})
                        elif stype == "google_search_result":
                            res_list = step.get("result")
                            if isinstance(res_list, list):
                                for r in res_list:
                                    if not isinstance(r, dict):
                                        continue
                                    u = str(r.get("url") or r.get("uri") or "").strip()
                                    t = str(r.get("title") or u).strip()[:160]
                                    if u and u.startswith(("http://", "https://")) and u not in urls_vistas:
                                        urls_vistas.add(u)
                                        item_f = {"titulo": t, "url": u}
                                        fuentes.append(item_f)
                                        emitir({"tipo": "fuente", **item_f})
                elif etype == "step.delta":
                    delta = ev.get("delta") or {}
                    if not isinstance(delta, dict):
                        return
                    dtype = str(delta.get("type") or "")
                    if dtype == "text":
                        trozo = str(delta.get("text") or "")
                        if trozo:
                            textos.append(trozo)
                            emitir({"tipo": "delta", "texto": trozo})
                    elif dtype == "thought_summary":
                        trozo_p = _texto_de_bloque(delta.get("content") or delta.get("text") or "")
                        if trozo_p:
                            pensamientos.append(trozo_p)
                            emitir({"tipo": "pensamiento", "texto": trozo_p})
                    elif dtype == "image" and delta.get("data"):
                        try:
                            raw_img = base64.b64decode(str(delta["data"]))
                            mime_img = str(delta.get("mime_type") or "image/png")
                            guardada = _guardar_binario(root, "imagenes", "chat", raw_img, _ext_para_mime(mime_img, ".png"))
                            guardada["mime_type"] = mime_img
                            imagenes_guardadas.append(guardada)
                            emitir({"tipo": "imagen", "imagen": guardada})
                        except (ValueError, binascii.Error, OSError):
                            pass
                    elif dtype == "google_search_call":
                        for q in (delta.get("arguments") or {}).get("queries") or []:
                            q_str = str(q).strip()
                            if q_str and q_str not in consultas:
                                consultas.append(q_str)
                                emitir({"tipo": "busqueda", "consulta": q_str})
                elif etype == "interaction.completed":
                    inter = ev.get("interaction") or {}
                    if isinstance(inter, dict):
                        if inter.get("id"):
                            interaccion_id = str(inter["id"])
                        if inter.get("status"):
                            status_final = str(inter["status"])
                        u = inter.get("usage")
                        if isinstance(u, dict):
                            usage = {
                                "input_tokens": int(u.get("total_input_tokens") or u.get("input_tokens") or 0),
                                "output_tokens": int(u.get("total_output_tokens") or u.get("output_tokens") or 0),
                                "thought_tokens": int(u.get("total_thought_tokens") or u.get("thought_tokens") or 0),
                                "total_tokens": int(u.get("total_tokens") or 0),
                            }
                elif etype == "error":
                    err = ev.get("error") or {}
                    msg = str(err.get("message") if isinstance(err, dict) else err or "Error en stream de Gemini")
                    raise GeminiStudioError(msg[:320], 502)

            for raw_line in resp:
                linea = raw_line.decode("utf-8", "replace").rstrip("\r\n")
                if not linea:
                    procesar_evento()
                elif linea.startswith("event:"):
                    evento_nombre = linea[6:].strip()
                elif linea.startswith("data:"):
                    data_buf.append(linea[5:].lstrip())
            procesar_evento()
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except OSError:
            pass
        raise GeminiStudioError(_mensaje_http(exc.code, body), exc.code if 400 <= exc.code < 600 else 502) from exc
    except TimeoutError as exc:
        raise GeminiStudioError("El modelo de Gemini tardó demasiado en responder (posible saturación temporal).", 504) from exc
    except (URLError, OSError) as exc:
        if isinstance(getattr(exc, "reason", None), TimeoutError) or "timed out" in str(exc).lower():
            raise GeminiStudioError("El modelo de Gemini tardó demasiado en responder (posible saturación temporal).", 504) from exc
        raise GeminiStudioError(f"Se interrumpió la conexión con Gemini API: {str(exc)[:220]}", 502) from exc

    return {
        "id": interaccion_id,
        "status": status_final,
        "model": modelo,
        "texto": "".join(textos).strip(),
        "pensamiento": "".join(pensamientos).strip(),
        "consultas": consultas,
        "fuentes": fuentes,
        "imagenes": imagenes_guardadas,
        "usage": usage,
        "google_search": bool(google_search),
        "duracion_ms": int((time.perf_counter() - t0) * 1000),
    }


# ---------------------------------------------------------------- respaldo con la API clásica (2026-11-24)
# La API Interactions (vista previa) a veces responde 503 «high demand» en TODOS los modelos mientras la API clásica
# generateContent sí responde con el mismo modelo. Cuando eso pasa, Gemini Studio contesta por la clásica (sin memoria
# de servidor: la conversación sigue, pero ese turno no queda encadenado al anterior en Google).
RESPALDO_CLASICO: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemma-4-31b-it")


def _partes_clasicas(entrada: Any) -> list[dict[str, Any]]:
    if isinstance(entrada, str):
        return [{"text": entrada[:200000]}]
    partes: list[dict[str, Any]] = []
    for b in entrada or []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text" and b.get("text"):
            partes.append({"text": str(b["text"])[:200000]})
        elif b.get("type") == "image" and b.get("data"):
            partes.append({"inline_data": {"mime_type": str(b.get("mime_type") or "image/jpeg"), "data": str(b["data"])}})
    return partes or [{"text": "Hola"}]


def _chat_clasico(clave: str, modelo: str, entrada: Any, system_instruction: str,
                  on_event: Callable[[dict[str, Any]], None] | None, timeout: int = 90) -> dict[str, Any]:
    t0 = time.perf_counter()
    payload: dict[str, Any] = {"contents": [{"role": "user", "parts": _partes_clasicas(entrada)}]}
    if not modelo.startswith("gemma"):   # Gemma no acepta instrucción de sistema ni nivel de pensamiento
        payload["systemInstruction"] = {"parts": [{"text": (system_instruction or DEFAULT_SYSTEM_PROMPT)[:4000]}]}
        entrada_ok = payload
    else:
        prefijo = (system_instruction or DEFAULT_SYSTEM_PROMPT)[:2000] + "\n\n"
        payload["contents"][0]["parts"].insert(0, {"text": prefijo})
        entrada_ok = payload
    req = Request(f"{API_BASE}/models/{modelo}:generateContent",
                  data=json.dumps(entrada_ok, ensure_ascii=False).encode("utf-8"), method="POST",
                  headers={"Content-Type": "application/json", "x-goog-api-key": clave, "User-Agent": USER_AGENT})
    try:
        with build_opener(NoRedirect()).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except OSError:
            pass
        raise GeminiStudioError(_mensaje_http(exc.code, body), exc.code if 400 <= exc.code < 600 else 502) from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise GeminiStudioError(f"No pude conectar con Google Gemini API: {str(exc)[:220]}", 502) from exc
    textos: list[str] = []
    for cand in (data.get("candidates") or [])[:1]:
        for parte in ((cand or {}).get("content") or {}).get("parts") or []:
            if isinstance(parte, dict) and isinstance(parte.get("text"), str) and not parte.get("thought"):
                textos.append(parte["text"])
    texto = "".join(textos).strip()
    if not texto:
        raise GeminiStudioError("Gemini (API clásica) respondió sin texto.", 502)
    if on_event is not None:
        on_event({"tipo": "delta", "texto": texto})
    um = data.get("usageMetadata") or {}
    usage = {"input_tokens": int(um.get("promptTokenCount") or 0), "output_tokens": int(um.get("candidatesTokenCount") or 0),
             "thought_tokens": int(um.get("thoughtsTokenCount") or 0), "total_tokens": int(um.get("totalTokenCount") or 0)}
    return {"id": "", "status": "completed", "model": modelo, "texto": texto, "pensamiento": "", "consultas": [],
            "fuentes": [], "imagenes": [], "usage": usage, "google_search": False,
            "duracion_ms": int((time.perf_counter() - t0) * 1000)}


def chat_interaccion(
    root: Path,
    prompt: str,
    *,
    model: str = "gemini-3.5-flash-lite",
    previous_interaction_id: str = "",
    thinking_level: str = "medium",
    google_search: bool = False,
    imagenes: list[Any] | None = None,
    system_instruction: str = DEFAULT_SYSTEM_PROMPT,
    stream: bool = False,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    auto_fallback: bool = True,
) -> dict[str, Any]:
    texto_usuario = str(prompt or "").strip()
    imgs = _normalizar_imagenes(imagenes or [])
    if not texto_usuario and not imgs:
        raise ValueError("Escribe un mensaje o adjunta una imagen para Gemini.")
    clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError("Falta configurar tu clave de Gemini API en Gemini Studio.", 400)
    modelo = model if model in _IDS_CHAT else "gemini-3.5-flash-lite"
    nivel = thinking_level if thinking_level in THINKING_LEVELS else "medium"

    if imgs:
        bloques: list[dict[str, Any]] = []
        if texto_usuario:
            bloques.append({"type": "text", "text": texto_usuario[:200000]})
        bloques.extend(imgs)
        entrada: Any = bloques
    else:
        entrada = texto_usuario[:200000]

    prev_id = str(previous_interaction_id or "").strip()
    if prev_id and not _SAFE_ID_RX.match(prev_id):
        raise ValueError("previous_interaction_id inválido.")

    intentos: list[tuple[str, bool, str]] = [(modelo, bool(google_search), "")]
    if auto_fallback:
        if google_search:
            intentos.append((modelo, False, "Google Search requiere plan de pago; respondí sin búsqueda web."))
        for fb in FALLBACK_GRATIS:
            if fb != modelo:
                motivo = (
                    f"{modelo} no estuvo disponible por cuota o pico de demanda; respondí automáticamente con {fb}"
                    + (" (sin Google Search)." if google_search else ".")
                )
                intentos.append((fb, False, motivo))

    ultimo_error: GeminiStudioError | None = None
    for idx, (mod_i, search_i, aviso_i) in enumerate(intentos):
        quedan_respaldos = auto_fallback and idx < len(intentos) - 1
        timeout_i = 15 if (quedan_respaldos and mod_i not in FALLBACK_GRATIS) else 240
        for reintento in range(2 if idx == 0 else 1):   # el modelo elegido se reintenta una vez tras una pausa breve
            try:
                res = _ejecutar_chat_uno(
                    root, clave, mod_i, entrada,
                    previous_interaction_id=prev_id if mod_i == modelo else "",
                    thinking_level=nivel,
                    google_search=search_i,
                    system_instruction=system_instruction,
                    stream=stream,
                    on_event=on_event,
                    timeout=timeout_i,
                )
                if aviso_i:
                    res["aviso"] = aviso_i
                    if on_event is not None:
                        on_event({"tipo": "aviso", "texto": aviso_i})
                return res
            except GeminiStudioError as exc:
                ultimo_error = exc
                if exc.status_code not in (429, 503, 504):
                    raise
                if reintento == 0 and idx == 0 and exc.status_code == 503:
                    time.sleep(1.5)
                    continue
                break
        if not auto_fallback:
            break
    # Todos los intentos por la API Interactions estaban saturados: se responde por la API clásica generateContent.
    if auto_fallback and ultimo_error is not None and ultimo_error.status_code in (429, 503, 504):
        for mod_c in dict.fromkeys((modelo,) + RESPALDO_CLASICO):
            try:
                res = _chat_clasico(clave, mod_c, entrada, system_instruction, on_event if stream else None)
                aviso_c = ("La API nueva de Gemini está saturada; respondí con %s por la API clásica"
                           " (este turno no queda encadenado a la memoria de Google)." % mod_c)
                res["aviso"] = aviso_c
                if on_event is not None:
                    on_event({"tipo": "aviso", "texto": aviso_c})
                return res
            except GeminiStudioError as exc:
                ultimo_error = exc
                if exc.status_code not in (400, 404, 429, 503, 504):
                    break
    raise ultimo_error or GeminiStudioError("No pude obtener respuesta de Gemini API.", 502)


_SCHEMA_CLAVES_GEMINI = frozenset({
    "type", "description", "properties", "required", "items", "enum",
    "minimum", "maximum", "minItems", "maxItems", "format", "nullable",
    "anyOf", "oneOf", "default", "title",
})


def _limpiar_schema_gemini(schema: Any, *, raiz: bool = True) -> dict[str, Any]:
    """Normaliza un JSON Schema (OpenAI/MCP) al subconjunto compatible con Gemini Interactions API."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}} if raiz else {"type": "string"}
    out: dict[str, Any] = {}
    tipo = schema.get("type")
    if isinstance(tipo, list):
        no_nulos = [str(t) for t in tipo if t and str(t).lower() != "null"]
        out["type"] = no_nulos[0] if no_nulos else "string"
        if any(str(t).lower() == "null" for t in tipo):
            out["nullable"] = True
    elif isinstance(tipo, str) and tipo.strip():
        out["type"] = tipo.strip()
    elif raiz or isinstance(schema.get("properties"), dict):
        out["type"] = "object"

    for k, v in schema.items():
        if k in ("type", "properties", "items", "required", "anyOf", "oneOf") or k not in _SCHEMA_CLAVES_GEMINI:
            continue
        if k == "description" and isinstance(v, str):
            out[k] = v[:600]
        elif k == "enum" and isinstance(v, list) and v:
            out[k] = [x for x in v[:40] if isinstance(x, (str, int, float, bool))]
        elif v is not None:
            out[k] = v

    if isinstance(schema.get("properties"), dict):
        props: dict[str, Any] = {}
        for pname, pval in schema["properties"].items():
            if not isinstance(pname, str) or not pname.strip():
                continue
            props[pname] = _limpiar_schema_gemini(pval, raiz=False)
        out["properties"] = props
        if isinstance(schema.get("required"), list):
            req = [str(r) for r in schema["required"] if isinstance(r, str) and r in props]
            if req:
                out["required"] = req
    elif out.get("type") == "object":
        out["properties"] = {}

    if out.get("type") == "array":
        items = schema.get("items")
        out["items"] = _limpiar_schema_gemini(items, raiz=False) if isinstance(items, dict) else {"type": "string"}

    for union_k in ("anyOf", "oneOf"):
        if isinstance(schema.get(union_k), list) and schema[union_k]:
            out[union_k] = [_limpiar_schema_gemini(sub, raiz=False) for sub in schema[union_k][:8] if isinstance(sub, dict)]

    if raiz and out.get("type") != "object":
        out["type"] = "object"
        out.setdefault("properties", {})
    return out


def _openai_tools_a_gemini(
    tools: list[dict[str, Any]] | None,
    *,
    google_search: bool = False,
) -> list[dict[str, Any]]:
    """Convierte herramientas OpenAI/MCP de Matick al formato `tools` de Gemini Interactions API."""
    salida: list[dict[str, Any]] = []
    vistas: set[str] = set()
    for item in tools or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if item.get("type") == "function" else item
        if not isinstance(fn, dict):
            continue
        nombre = str(fn.get("name") or "").strip()
        if not nombre or nombre in vistas:
            continue
        vistas.add(nombre)
        salida.append({
            "type": "function",
            "name": nombre,
            "description": str(fn.get("description") or f"Herramienta {nombre}")[:1024],
            "parameters": _limpiar_schema_gemini(fn.get("parameters"), raiz=True),
        })
    # Google Search solo cuando no se mezclan declaraciones custom de funciones (evita HTTP 400).
    if google_search and not salida:
        salida.append({"type": "google_search"})
    return salida


def _contenido_a_bloques_gemini(content: Any, *, permitir_imagenes: bool = True) -> list[dict[str, Any]]:
    """Convierte contenido OpenAI (str o lista multimodal) en bloques de Interactions API."""
    bloques: list[dict[str, Any]] = []
    if isinstance(content, str):
        if content:
            bloques.append({"type": "text", "text": content[:200000]})
    elif isinstance(content, list):
        for parte in content:
            if isinstance(parte, str):
                if parte:
                    bloques.append({"type": "text", "text": parte[:200000]})
                continue
            if not isinstance(parte, dict):
                continue
            ptype = str(parte.get("type") or "")
            if ptype == "text" and isinstance(parte.get("text"), str) and parte["text"]:
                bloques.append({"type": "text", "text": parte["text"][:200000]})
            elif ptype == "image_url" and permitir_imagenes:
                img_obj = parte.get("image_url")
                url = img_obj.get("url") if isinstance(img_obj, dict) else (img_obj if isinstance(img_obj, str) else "")
                if isinstance(url, str):
                    norm = _normalizar_imagenes([url])
                    if norm:
                        bloques.append(norm[0])
            elif ptype == "image" and permitir_imagenes and parte.get("data"):
                norm = _normalizar_imagenes([parte])
                if norm:
                    bloques.append(norm[0])
    return bloques or [{"type": "text", "text": " "}]


def _mensajes_a_steps_gemini(
    messages: list[dict[str, Any]],
    *,
    incluir_raw_steps: bool = True,
    imagenes_en_tool_result: bool = True,
) -> list[dict[str, Any]]:
    """Convierte el historial de Matick (`user`, `assistant`, `tool`) a `steps` stateless de Interactions API."""
    steps: list[dict[str, Any]] = []
    call_names: dict[str, str] = {}
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "").strip().lower()
        if role == "system":
            continue
        if role == "user":
            steps.append({
                "type": "user_input",
                "content": _contenido_a_bloques_gemini(msg.get("content"), permitir_imagenes=True),
            })
        elif role == "assistant":
            raw_steps = msg.get("_gemini_steps")
            if incluir_raw_steps and isinstance(raw_steps, list) and raw_steps:
                for st in raw_steps:
                    if not isinstance(st, dict):
                        continue
                    steps.append(dict(st))
                    if st.get("type") == "function_call" and st.get("id") and st.get("name"):
                        call_names[str(st["id"])] = str(st["name"])
                continue
            texto_a = msg.get("content")
            if isinstance(texto_a, str) and texto_a.strip():
                steps.append({
                    "type": "model_output",
                    "content": [{"type": "text", "text": texto_a[:200000]}],
                })
            elif isinstance(texto_a, list):
                blq = _contenido_a_bloques_gemini(texto_a, permitir_imagenes=False)
                if any(b.get("text", "").strip() for b in blq):
                    steps.append({"type": "model_output", "content": blq})
            for idx_tc, tc in enumerate(msg.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                fname = str(fn.get("name") or "").strip()
                if not fname:
                    continue
                cid = str(tc.get("id") or f"gm_fc_hist_{idx_tc + 1}")
                fargs = fn.get("arguments")
                if isinstance(fargs, str):
                    try:
                        parsed = json.loads(fargs)
                        fargs = parsed if isinstance(parsed, dict) else {"raw": fargs}
                    except ValueError:
                        fargs = {"raw": fargs}
                elif not isinstance(fargs, dict):
                    fargs = {}
                call_names[cid] = fname
                steps.append({
                    "type": "function_call",
                    "id": cid,
                    "name": fname,
                    "arguments": fargs,
                })
        elif role == "tool":
            cid = str(msg.get("tool_call_id") or "")
            fname = str(msg.get("name") or call_names.get(cid) or "herramienta")
            bloques_res = _contenido_a_bloques_gemini(msg.get("content"), permitir_imagenes=True)
            imgs_extra: list[dict[str, Any]] = []
            if not imagenes_en_tool_result:
                solo_txt = [b for b in bloques_res if b.get("type") == "text"]
                imgs_extra = [b for b in bloques_res if b.get("type") == "image"]
                bloques_res = solo_txt or [{"type": "text", "text": "[Captura visual adjuntada a continuación]"}]
            steps.append({
                "type": "function_result",
                "name": fname,
                "call_id": cid,
                "result": bloques_res,
            })
            if imgs_extra:
                steps.append({
                    "type": "user_input",
                    "content": [{"type": "text", "text": f"Imagen devuelta por la herramienta `{fname}`:"}] + imgs_extra,
                })
    if not steps:
        steps.append({"type": "user_input", "content": [{"type": "text", "text": "Hola"}]})
    return steps


def chat_con_herramientas(
    root: Path,
    messages: list[dict[str, Any]],
    *,
    model: str = "gemini-4-hydrogen",
    thinking_level: str = "low",
    google_search: bool = False,
    system_prompt: str = "",
    system_context: str = "",
    turn_context: str = "",
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | None = None,
    max_output_tokens: int | None = None,
    temperature: float | None = None,
    auto_fallback: bool = True,
) -> dict[str, Any]:
    """Ejecuta un turno de Chat o Trabajo (con function calling nativo) en Gemini Interactions API."""
    clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError(
            "Todavía no hay una clave de Gemini API configurada. Abre ✦ Gemini Studio → Clave API para guardarla.",
            400,
        )
    modelo = model if model in _IDS_CHAT else "gemini-4-hydrogen"
    nivel = thinking_level if thinking_level in THINKING_LEVELS else "low"

    partes_sis = [p.strip() for p in (system_prompt, system_context, turn_context) if str(p or "").strip()]
    if tool_choice == "required" and tools:
        partes_sis.append(
            "INSTRUCCIÓN OBLIGATORIA DE ESTE PASO: debes invocar al menos una herramienta (function call) "
            "de las declaradas para comprobar o ejecutar la acción real; no respondas solo con texto."
        )
    instruccion = ("\n\n".join(partes_sis) or DEFAULT_SYSTEM_PROMPT)[:24000]

    herramientas_base = _openai_tools_a_gemini(tools, google_search=google_search)
    tiene_funciones = any(t.get("type") == "function" for t in herramientas_base)

    intentos: list[tuple[str, bool, str]] = [(modelo, bool(google_search and not tiene_funciones), "")]
    if auto_fallback:
        if google_search and not tiene_funciones:
            intentos.append((modelo, False, "Google Search requiere plan de pago; respondí sin búsqueda web."))
        for fb in FALLBACK_GRATIS:
            if fb != modelo:
                motivo = (
                    f"{modelo} no estuvo disponible por cuota o demanda; respondí automáticamente con {fb}"
                    + (" (sin Google Search)." if (google_search and not tiene_funciones) else ".")
                )
                intentos.append((fb, False, motivo))

    ultimo_error: GeminiStudioError | None = None
    for idx, (mod_i, search_i, aviso_i) in enumerate(intentos):
        quedan_respaldos = auto_fallback and idx < len(intentos) - 1
        timeout_i = 90 if (quedan_respaldos and mod_i not in FALLBACK_GRATIS) else 240
        herrs_i = herramientas_base if tiene_funciones else ([{"type": "google_search"}] if search_i else [])
        incluir_raw = (mod_i == modelo)
        gen_cfg: dict[str, Any] = {
            "thinking_level": nivel,
            "thinking_summaries": "auto",
        }
        if isinstance(max_output_tokens, int) and max_output_tokens >= 256:
            gen_cfg["max_output_tokens"] = min(max_output_tokens, 16384)
        if isinstance(temperature, (int, float)) and 0.0 <= float(temperature) <= 2.0:
            gen_cfg["temperature"] = float(temperature)

        def _enviar(usar_raw: bool, imgs_en_tool: bool) -> dict[str, Any]:
            steps_in = _mensajes_a_steps_gemini(
                messages,
                incluir_raw_steps=usar_raw,
                imagenes_en_tool_result=imgs_en_tool,
            )
            payload: dict[str, Any] = {
                "model": mod_i,
                "store": False,
                "input": steps_in,
                "system_instruction": instruccion,
                "generation_config": gen_cfg,
            }
            if herrs_i:
                payload["tools"] = herrs_i
            return _request_json("POST", f"{API_BASE}/interactions", clave, payload=payload, timeout=timeout_i)

        t0 = time.perf_counter()
        try:
            try:
                crudo = _enviar(incluir_raw, True)
            except GeminiStudioError as exc_400:
                # Reintento defensivo ante HTTP 400 por thought_signature o imagen dentro de function_result.
                if exc_400.status_code == 400 and (incluir_raw or any(m.get("role") == "tool" for m in messages)):
                    crudo = _enviar(False, False)
                else:
                    raise
            dur_ms = int((time.perf_counter() - t0) * 1000)
            res = extraer_pasos(crudo)
            usage = res.get("usage") or {}
            out_toks = int(usage.get("output_tokens") or 0)
            in_toks = int(usage.get("input_tokens") or 0)
            thought_toks = int(usage.get("thought_tokens") or 0)
            tps = round(out_toks / max(0.05, dur_ms / 1000.0), 1) if out_toks else 0.0
            tool_calls = [
                {
                    "id": fc["id"],
                    "type": "function",
                    "function": {
                        "name": fc["name"],
                        "arguments": fc["arguments"],
                    },
                }
                for fc in res.get("function_calls") or []
            ]
            salida_res: dict[str, Any] = {
                "role": "assistant",
                "content": res["texto"],
                "razonamiento": res["pensamiento"],
                "tool_calls": tool_calls,
                "_gemini_steps": res["raw_steps"],
                "model": mod_i,
                "provider": "gemini",
                "consultas": res["consultas"],
                "fuentes": res["fuentes"],
                "stats": {
                    "input_tokens": in_toks,
                    "total_output_tokens": out_toks,
                    "thought_tokens": thought_toks,
                    "tokens_per_second": tps,
                    "http_roundtrip_ms": dur_ms,
                },
            }
            if aviso_i:
                salida_res["aviso"] = aviso_i
            return salida_res
        except GeminiStudioError as exc:
            ultimo_error = exc
            if not quedan_respaldos or exc.status_code not in (429, 503, 504):
                raise
    raise ultimo_error or GeminiStudioError("No pude obtener respuesta de Gemini API.", 502)


def iniciar_investigacion(root: Path, prompt: str, agent: str = "deep-research-preview-04-2026") -> dict[str, Any]:
    tema = str(prompt or "").strip()
    if len(tema) < 5:
        raise ValueError("Describe con un poco más de detalle qué quieres investigar en Deep Research.")
    clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError("Falta configurar tu clave de Gemini API en Gemini Studio.", 400)
    agente = agent if agent in _IDS_INV else "deep-research-preview-04-2026"
    crudo = _request_json(
        "POST",
        f"{API_BASE}/interactions",
        clave,
        payload={
            "agent": agente,
            "input": tema[:60000],
            "background": True,
        },
        timeout=90,
    )
    inter_id = str(crudo.get("id") or "")
    if not inter_id:
        raise GeminiStudioError("Deep Research no devolvió un ID de interacción.", 502)
    registro = {
        "id": inter_id,
        "agent": agente,
        "prompt": tema[:400],
        "status": str(crudo.get("status") or "in_progress"),
        "creada": _ahora_iso(),
        "actualizada": _ahora_iso(),
        "reporte_url": "",
        "reporte_nombre": "",
        "resumen": "",
    }
    base = _gemini_dir(root)
    with _STORE_LOCK:
        items = [x for x in _leer_lista_json(base / "investigaciones.json") if x.get("id") != inter_id]
        items.insert(0, registro)
        _guardar_lista_json(base / "investigaciones.json", items, limite=30)
    return registro


def consultar_investigacion(root: Path, interaction_id: str) -> dict[str, Any]:
    inter_id = str(interaction_id or "").strip()
    if not _SAFE_ID_RX.match(inter_id):
        raise ValueError("ID de investigación inválido.")
    clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError("Falta configurar tu clave de Gemini API en Gemini Studio.", 400)
    crudo = _request_json("GET", f"{API_BASE}/interactions/{quote(inter_id, safe='')}", clave, timeout=90)
    extraido = extraer_pasos(crudo)
    status = extraido["status"] or str(crudo.get("status") or "in_progress")
    base = _gemini_dir(root)
    reporte_url = ""
    reporte_nombre = ""
    reporte_ruta = ""
    error_msg = ""
    if status in ("failed", "cancelled"):
        err = crudo.get("error") or crudo.get("errors")
        error_msg = str(err)[:360] if err else f"La investigación terminó con estado {status}."

    with _STORE_LOCK:
        items = _leer_lista_json(base / "investigaciones.json")
        previo = next((x for x in items if x.get("id") == inter_id), {})
        if status == "completed" and extraido["texto"]:
            if previo.get("reporte_nombre") and (base / "reportes" / str(previo["reporte_nombre"])).is_file():
                reporte_nombre = str(previo["reporte_nombre"])
                reporte_ruta = str(base / "reportes" / reporte_nombre)
                reporte_url = f"/v1/gemini/archivo?tipo=reportes&nombre={quote(reporte_nombre)}"
            else:
                cab = (
                    f"# Deep Research · {previo.get('prompt', inter_id)}\n\n"
                    f"- **Agente:** `{previo.get('agent', 'deep-research-preview-04-2026')}`\n"
                    f"- **ID:** `{inter_id}`\n"
                    f"- **Fecha:** {_ahora_iso()}\n\n---\n\n"
                )
                guardado = _guardar_binario(root, "reportes", "deep-research", (cab + extraido["texto"]).encode("utf-8"), ".md")
                reporte_nombre = guardado["nombre"]
                reporte_ruta = guardado["ruta"]
                reporte_url = guardado["url"]
        actualizado = {
            "id": inter_id,
            "agent": str(previo.get("agent") or crudo.get("agent") or "deep-research-preview-04-2026"),
            "prompt": str(previo.get("prompt") or ""),
            "status": status,
            "creada": str(previo.get("creada") or _ahora_iso()),
            "actualizada": _ahora_iso(),
            "reporte_url": reporte_url or str(previo.get("reporte_url") or ""),
            "reporte_nombre": reporte_nombre or str(previo.get("reporte_nombre") or ""),
            "resumen": (extraido["texto"][:240] + "…") if len(extraido["texto"]) > 240 else extraido["texto"],
        }
        items = [actualizado] + [x for x in items if x.get("id") != inter_id]
        _guardar_lista_json(base / "investigaciones.json", items, limite=30)

    return {
        **actualizado,
        "texto": extraido["texto"],
        "pensamiento": extraido["pensamiento"],
        "consultas": extraido["consultas"],
        "fuentes": extraido["fuentes"],
        "usage": extraido["usage"],
        "reporte_ruta": reporte_ruta,
        "error": error_msg,
    }


def generar_imagen(
    root: Path,
    prompt: str,
    *,
    model: str = "gemini-nano-banana-2.1",
    aspect_ratio: str = "1:1",
    image_size: str = "1K",
    google_search: bool = False,
    previous_interaction_id: str = "",
    imagenes_ref: list[Any] | None = None,
) -> dict[str, Any]:
    desc = str(prompt or "").strip()
    if len(desc) < 3:
        raise ValueError("Describe la imagen que quieres generar o editar.")
    clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError("Falta configurar tu clave de Gemini API en Gemini Studio.", 400)
    modelo = model if model in _IDS_IMG else "gemini-nano-banana-2.1"
    ratio = aspect_ratio if aspect_ratio in ASPECT_RATIOS else "1:1"
    tam = image_size if image_size in IMAGE_SIZES else "1K"
    refs = _normalizar_imagenes(imagenes_ref or [])

    entrada: Any = ([{"type": "text", "text": desc[:12000]}] + refs) if refs else desc[:12000]
    payload: dict[str, Any] = {
        "model": modelo,
        "input": entrada,
        "response_format": {
            "type": "image",
            "mime_type": "image/jpeg",  # 2026-11-22: la API ya solo acepta image/jpeg (con PNG respondía HTTP 400)
            "aspect_ratio": ratio,
            "image_size": tam,
        },
    }
    if google_search and modelo in ("gemini-nano-banana-2.1", "gemini-3-pro-image"):
        payload["tools"] = [{"type": "google_search"}]
    prev_id = str(previous_interaction_id or "").strip()
    if prev_id:
        if not _SAFE_ID_RX.match(prev_id):
            raise ValueError("previous_interaction_id inválido.")
        payload["previous_interaction_id"] = prev_id

    t0 = time.perf_counter()
    crudo = _request_json("POST", f"{API_BASE}/interactions", clave, payload=payload, timeout=180)
    extraido = extraer_pasos(crudo)
    if not extraido["imagenes"]:
        aviso = extraido["texto"] or "El modelo no devolvió ninguna imagen para esta solicitud."
        raise GeminiStudioError(aviso[:320], 502)

    guardadas: list[dict[str, Any]] = []
    for img in extraido["imagenes"]:
        try:
            raw = base64.b64decode(img["data"])
        except (ValueError, binascii.Error) as exc:
            raise GeminiStudioError("La imagen recibida de Gemini no se pudo decodificar.", 502) from exc
        mime = img.get("mime_type") or "image/png"
        info = _guardar_binario(root, "imagenes", "nanobanana", raw, _ext_para_mime(mime, ".png"))
        info.update({
            "mime_type": mime,
            "prompt": desc[:260],
            "model": modelo,
            "aspect_ratio": ratio,
            "image_size": tam,
            "interaction_id": extraido["id"],
            "creada": _ahora_iso(),
        })
        guardadas.append(info)

    base = _gemini_dir(root)
    with _STORE_LOCK:
        prev = _leer_lista_json(base / "galeria.json")
        _guardar_lista_json(base / "galeria.json", guardadas + prev, limite=40)

    return {
        "interaction_id": extraido["id"],
        "model": modelo,
        "texto": extraido["texto"],
        "imagenes": guardadas,
        "usage": extraido["usage"],
        "duracion_ms": int((time.perf_counter() - t0) * 1000),
    }


def generar_voz(
    root: Path,
    texto: str,
    *,
    model: str = "gemini-3.8-flash-tts",
    voz: str = "Kore",
    estilo: str = "",
    multi_hablante: bool = False,
    voz_secundaria: str = "Puck",
) -> dict[str, Any]:
    guion = str(texto or "").strip()
    if len(guion) < 2:
        raise ValueError("Escribe el texto que quieres convertir a voz.")
    clave, _ = leer_clave(root)
    if not clave:
        raise GeminiStudioError("Falta configurar tu clave de Gemini API en Gemini Studio.", 400)
    modelo = model if model in _IDS_VOZ else "gemini-3.8-flash-tts"
    voz_1 = voz if voz in _IDS_VOCES else "Kore"
    voz_2 = voz_secundaria if voz_secundaria in _IDS_VOCES else "Puck"
    estilo_limpio = str(estilo or "").strip()[:240]

    turnos_dialogo: list[tuple[str, str]] = []
    if multi_hablante:
        for linea in guion.splitlines():
            m = _DIALOGO_RX.match(linea)
            if m:
                turnos_dialogo.append((m.group(1), m.group(2)))

    hablantes_unicos: list[str] = []
    for spk, _ in turnos_dialogo:
        if spk not in hablantes_unicos:
            hablantes_unicos.append(spk)

    if multi_hablante and len(hablantes_unicos) >= 2:
        spk_a, spk_b = hablantes_unicos[0], hablantes_unicos[1]
        bloques_tts = []
        for spk, frase in turnos_dialogo[:40]:
            nombre_spk = spk if spk in (spk_a, spk_b) else spk_a
            anot: dict[str, Any] = {"type": "speech_metadata", "speaker": nombre_spk}
            if estilo_limpio:
                anot["style"] = estilo_limpio
            bloques_tts.append({"type": "text", "text": frase[:4000], "annotations": [anot]})
        speech_config: Any = {
            "speakers": [
                {"speaker": spk_a, "voice": voz_1},
                {"speaker": spk_b, "voice": voz_2},
            ]
        }
        modo_usado = f"multi ({spk_a}:{voz_1}, {spk_b}:{voz_2})"
    else:
        item_texto: dict[str, Any] = {"type": "text", "text": guion[:12000]}
        if estilo_limpio:
            item_texto["annotations"] = [{"type": "speech_metadata", "style": estilo_limpio}]
        bloques_tts = [item_texto]
        speech_config = [{"voice": voz_1}]
        modo_usado = f"voz {voz_1}"

    payload = {
        "model": modelo,
        "input": [{"type": "user_input", "content": bloques_tts}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": speech_config},
    }

    t0 = time.perf_counter()
    crudo = _request_json("POST", f"{API_BASE}/interactions", clave, payload=payload, timeout=180)
    extraido = extraer_pasos(crudo)
    if not extraido["audios"]:
        raise GeminiStudioError("Gemini TTS no devolvió audio para este texto.", 502)

    audio_b64 = extraido["audios"][-1]["data"]
    mime = extraido["audios"][-1].get("mime_type") or "audio/wav"
    try:
        raw = base64.b64decode(audio_b64)
    except (ValueError, binascii.Error) as exc:
        raise GeminiStudioError("El audio recibido de Gemini no se pudo decodificar.", 502) from exc

    info = _guardar_binario(root, "audio", "gemini-tts", raw, _ext_para_mime(mime, ".wav"))
    info.update({
        "mime_type": mime,
        "texto": guion[:240],
        "model": modelo,
        "voz": modo_usado,
        "estilo": estilo_limpio,
        "interaction_id": extraido["id"],
        "creada": _ahora_iso(),
    })

    base = _gemini_dir(root)
    with _STORE_LOCK:
        prev = _leer_lista_json(base / "audios.json")
        _guardar_lista_json(base / "audios.json", [info] + prev, limite=30)

    return {
        "interaction_id": extraido["id"],
        "model": modelo,
        "audio": info,
        "usage": extraido["usage"],
        "duracion_ms": int((time.perf_counter() - t0) * 1000),
    }


def resolver_archivo(root: Path, tipo: str, nombre: str) -> tuple[Path, str]:
    """Resuelve un archivo generado dentro de datos\\gemini\\<tipo>\\<nombre> sin salir de la carpeta."""
    if tipo not in ("imagenes", "audio", "reportes", "videos"):
        raise ValueError("Tipo de archivo inválido.")
    limpio = str(nombre or "").strip()
    if not _SAFE_FILE_RX.match(limpio) or ".." in limpio:
        raise ValueError("Nombre de archivo inválido.")
    carpeta = (_gemini_dir(root) / tipo).resolve()
    ruta = (carpeta / limpio).resolve()
    if ruta.parent != carpeta or not ruta.is_file():
        raise FileNotFoundError("Archivo no encontrado.")
    ext = ruta.suffix.lower()
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".md": "text/markdown; charset=utf-8",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
    }.get(ext, "application/octet-stream")
    return ruta, mime
