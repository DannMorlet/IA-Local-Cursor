"""Nube bajo demanda: «@fable …», «@astra …» o «@gemini …» mandan ESE turno a un modelo de frontera por API.

Solo sale de la PC lo que la persona manda con @: el texto de la plática reciente (sin recuerdos, RAG, archivos ni
imágenes). Las claves viven cifradas con DPAPI en datos\\configuracion\\nube-<alias>.dpapi y las guarda la persona
con herramientas\\nube\\guardar-clave.ps1 (o desde Gemini Studio para Gemini); Matick nunca las muestra.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from . import gemini_studio
from .conectores import _dpapi
from .provider import NoRedirect

PROVEEDORES: dict[str, dict[str, Any]] = {
    "fable": {"nombre": "Fable 5.2", "tipo": "anthropic", "modelo": "claude-fable-5-2",
              "url": "https://api.anthropic.com/v1/messages", "max_tokens": 2000},
    "astra": {"nombre": "GPT Astra 6", "tipo": "openai", "modelo": "gpt-astra-6",
              "url": "https://api.openai.com/v1/chat/completions", "max_tokens": 2000},
    "gemini": {"nombre": "Gemini 3.5 Flash-Lite", "tipo": "gemini_interactions", "modelo": "gemini-3.5-flash-lite",
               "url": gemini_studio.API_BASE + "/interactions", "max_tokens": 8192},
    "gemini-hydrogen": {"nombre": "Gemini 4 Hydrogen", "tipo": "gemini_interactions", "modelo": "gemini-4-hydrogen",
                        "url": gemini_studio.API_BASE + "/interactions", "max_tokens": 8192, "clave_alias": "gemini"},
    "gemini-argon": {"nombre": "Gemini 4 Argon", "tipo": "gemini_interactions", "modelo": "gemini-4-argon",
                     "url": gemini_studio.API_BASE + "/interactions", "max_tokens": 8192, "clave_alias": "gemini"},
    "gemini-carbon": {"nombre": "Gemini 4 Carbon", "tipo": "gemini_interactions", "modelo": "gemini-4-carbon",
                      "url": gemini_studio.API_BASE + "/interactions", "max_tokens": 8192, "clave_alias": "gemini"},
}
_ALIAS = {
    "fable": "fable",
    "claude": "fable",
    "astra": "astra",
    "gpt": "astra",
    "gemini": "gemini",
    "gemini-hydrogen": "gemini-hydrogen",
    "gemini-argon": "gemini-argon",
    "gemini-carbon": "gemini-carbon",
    "gemini-pro": "gemini-carbon",
}
_PEDIDO = re.compile(
    r"^\s*@(fable|claude|astra|gpt|gemini(?:-(?:hydrogen|argon|carbon|pro))?)\b[:,]?\s*([\s\S]*)$",
    re.IGNORECASE,
)
_TURNOS, _MAX_TEXTO = 12, 8000
_SISTEMA = (
    "Eres un asistente integrado dentro de Matick Studio LM v2.0 (PC de Morlet, a quien llamas «Mi Lord»). "
    "Responde SIEMPRE en español de México, claro y directo. Matick SÍ genera canciones MP3/WAV reales en local "
    "(Música Studio IA: ACE-Step 1.5 + Qwen3-TTS + Demucs + Memoria Musical), modelos 3D (Blender 5.3 + FreeCAD 1.1.4 + Memoria 3D) "
    "y PDFs ilustrados (Memoria Editorial PDF). Nunca afirmes que Matick no puede crear música, voces IA, 3D o PDFs ni recomiendes Suno/Udio."
)


def detectar(texto: str) -> tuple[str, str] | None:
    """(alias, petición) si el mensaje empieza con @fable / @astra; None si no."""
    m = _PEDIDO.match(texto or "")
    return (_ALIAS[m.group(1).lower()], m.group(2).strip()) if m else None


def _config(root: Path, alias: str) -> dict[str, Any]:
    conf = dict(PROVEEDORES[alias])
    try:
        extra = json.loads((root / "datos" / "configuracion" / "nube.json").read_text(encoding="utf-8")).get(alias)
        if isinstance(extra, dict):
            conf.update({k: v for k, v in extra.items() if k in ("modelo", "max_tokens") and v})
    except (OSError, ValueError, AttributeError):
        pass
    return conf


def _clave(root: Path, alias: str) -> str:
    clave_alias = str(PROVEEDORES.get(alias, {}).get("clave_alias") or alias)
    if clave_alias == "gemini":
        clave_g, _ = gemini_studio.leer_clave(root)
        return clave_g
    try:
        return _dpapi((root / "datos" / "configuracion" / ("nube-%s.dpapi" % clave_alias)).read_bytes(), False).decode("utf-8").strip()
    except (OSError, ValueError):
        return ""


def _texto(contenido: Any) -> str:
    if isinstance(contenido, list):
        contenido = " ".join(str(p.get("text", "")) for p in contenido if isinstance(p, dict) and p.get("type") == "text")
    return str(contenido or "").strip()[:_MAX_TEXTO]


def _platica(messages: list[dict[str, Any]], peticion: str) -> list[dict[str, str]]:
    """Últimos turnos en texto, alternando persona/asistente y terminando en la petición."""
    turnos = [{"role": m["role"], "content": _texto(m.get("content"))} for m in messages[:-1]
              if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    turnos = [t for t in turnos if t["content"]][-_TURNOS:] + [{"role": "user", "content": peticion[:_MAX_TEXTO * 4]}]
    salida: list[dict[str, str]] = []
    for t in turnos:
        if salida and salida[-1]["role"] == t["role"]:
            salida[-1]["content"] += "\n\n" + t["content"]
        elif salida or t["role"] == "user":
            salida.append(dict(t))
    return salida


def _post(url: str, cabeceras: dict[str, str], cuerpo: dict[str, Any]) -> dict[str, Any]:
    req = Request(url, data=json.dumps(cuerpo).encode("utf-8"), method="POST",
                  headers={"Content-Type": "application/json", "User-Agent": "matick-studio-lm", **cabeceras})
    with build_opener(NoRedirect).open(req, timeout=180) as r:
        return json.loads(r.read().decode("utf-8"))


def responder(root: Path, alias: str, messages: list[dict[str, Any]], peticion: str) -> dict[str, Any]:
    conf = _config(root, alias)
    nombre = conf["nombre"]

    def fin(texto: str) -> dict[str, Any]:
        return {"content": texto, "model": nombre, "herramientas_usadas": ["nube_" + alias]}

    if not peticion:
        return fin("Escribe tu pregunta después de **@%s**. Solo ese mensaje (y la plática reciente) sale a la nube." % alias)
    clave = _clave(root, alias)
    clave_alias = str(conf.get("clave_alias") or alias)
    if not clave:
        extra_gemini = "\n\nTambién puedes pegarla cifrada desde la pestaña **✦ Gemini Studio** en la barra izquierda." if clave_alias == "gemini" else ""
        return fin("Todavía no hay clave de API para **%s**. Guárdala tú (yo nunca la veo) ejecutando en PowerShell:\n\n"
                   "`& \"%s\" %s`\n\nSe cifra con Windows y queda solo en esta PC.%s"
                   % (nombre, root / "herramientas" / "nube" / "guardar-clave.ps1", clave_alias, extra_gemini))
    platica = _platica(messages, peticion)
    try:
        if conf["tipo"] == "gemini_interactions":
            historial_txt = ""
            if len(platica) > 1:
                lineas_h = [
                    ("%s: %s" % ("Usuario" if t["role"] == "user" else "Asistente", t["content"]))
                    for t in platica[:-1]
                ]
                historial_txt = "Contexto reciente de la conversación:\n" + "\n\n".join(lineas_h) + "\n\nNueva pregunta del usuario:\n"
            entrada_g = historial_txt + platica[-1]["content"]
            modelo_usado = conf["modelo"]
            modelos_intento = [modelo_usado] + [m for m in gemini_studio.FALLBACK_GRATIS if m != modelo_usado]
            r = None
            for i_m, mod_g in enumerate(modelos_intento):
                try:
                    r = _post(
                        conf["url"],
                        {"x-goog-api-key": clave, "Api-Revision": gemini_studio.API_REVISION},
                        {
                            "model": mod_g,
                            "input": entrada_g,
                            "system_instruction": _SISTEMA,
                            "generation_config": {"max_output_tokens": int(conf["max_tokens"])},
                        },
                    )
                    modelo_usado = mod_g
                    break
                except HTTPError as exc_g:
                    if exc_g.code in (429, 503) and i_m < len(modelos_intento) - 1:
                        continue
                    raise
            conf = {**conf, "modelo": modelo_usado}
            extraido = gemini_studio.extraer_pasos(r or {})
            texto = extraido["texto"]
            uso = extraido["usage"]
            ent = uso.get("input_tokens") if uso.get("input_tokens") or uso.get("output_tokens") else None
            sal = uso.get("output_tokens") if ent is not None else None
        elif conf["tipo"] == "anthropic":
            r = _post(conf["url"], {"x-api-key": clave, "anthropic-version": "2023-06-01"},
                      {"model": conf["modelo"], "max_tokens": int(conf["max_tokens"]), "system": _SISTEMA, "messages": platica})
            texto = "".join(b.get("text", "") for b in r.get("content", []) if isinstance(b, dict) and b.get("type") == "text")
            uso = r.get("usage") or {}
            ent, sal = uso.get("input_tokens"), uso.get("output_tokens")
            if r.get("stop_reason") == "max_tokens":
                texto += "\n\n*(Se cortó por el límite de %s tokens de salida; súbelo en `datos\\configuracion\\nube.json`.)*" % conf["max_tokens"]
        else:
            r = _post(conf["url"], {"Authorization": "Bearer " + clave},
                      {"model": conf["modelo"], "max_completion_tokens": int(conf["max_tokens"]),
                       "messages": [{"role": "system", "content": _SISTEMA}] + platica})
            texto = str(((r.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            uso = r.get("usage") or {}
            ent, sal = uso.get("prompt_tokens"), uso.get("completion_tokens")
    except HTTPError as exc:
        try:
            detalle = json.loads(exc.read().decode("utf-8", "replace")).get("error", {})
            detalle = str(detalle.get("message") if isinstance(detalle, dict) else detalle)[:300]
        except (ValueError, OSError, AttributeError):
            detalle = ""
        causa = {401: "la clave no es válida o fue revocada", 403: "la clave no tiene permiso para este modelo",
                 404: "el modelo «%s» no existe con ese nombre; corrígelo en `datos\\configuracion\\nube.json`" % conf["modelo"],
                 429: "se alcanzó el límite de uso o no hay saldo"}.get(exc.code, "el servicio respondió con error")
        return fin("**%s** no respondió (HTTP %d): %s.%s" % (nombre, exc.code, causa, (" Detalle: " + detalle) if detalle else ""))
    except (URLError, OSError, ValueError) as exc:
        return fin("No pude conectar con **%s**: %s" % (nombre, str(exc)[:200]))
    if not texto.strip():
        return fin("**%s** respondió vacío." % nombre)
    pie = "\n\n— *%s por API (%s)%s*" % (nombre, conf["modelo"],
                                         " · %s entrada · %s salida tokens" % (ent, sal) if ent is not None else "")
    return fin(texto.strip() + pie)
