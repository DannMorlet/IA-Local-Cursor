"""Herramientas de Trabajo para generar fotos y videos con Google Gemini (2026-11-22).

Usa la misma API key de Gemini Studio (`datos\\configuracion\\nube-gemini.dpapi`, cifrada con DPAPI).
- Imagen: Nano Banana (`gemini_studio.generar_imagen`), se guarda en `datos\\gemini\\imagenes`.
- Video: Gemini Omni por la Interactions API (`response_format: {"type": "video"}`), se guarda en
  `datos\\gemini\\videos`. Si Google lo deja corriendo en segundo plano, `gemini_estado_video` lo recoge.

Generar consume cuota de la cuenta de Google. En el plan gratuito Google da 0 de cuota a estos modelos
(comprobado el 2026-11-22: HTTP 429 «limit: 0»); hay que activar la facturación en Google AI Studio.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import gemini_studio as gs

MODELOS_VIDEO: list[dict[str, str]] = [
    {"id": "gemini-omni-1.2-flash", "nombre": "Gemini Omni 1.2 Flash"},
    {"id": "gemini-omni-1.1-flash", "nombre": "Gemini Omni 1.1 Flash"},
    {"id": "gemini-omni-flash-preview", "nombre": "Gemini Omni Flash (preview)"},
]
_IDS_VIDEO = {m["id"] for m in MODELOS_VIDEO}
_IDS_IMAGEN = [m["id"] for m in gs.MODELOS_IMAGEN]
_IMG_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_MAX_IMG_BYTES = 12 * 1024 * 1024
_MAX_VIDEO_BYTES = 300 * 1024 * 1024

TOOLS: list[dict[str, Any]] = [
    {
        "name": "gemini_generar_imagen",
        "description": (
            "Genera o edita una foto/imagen con Google Gemini (Nano Banana) a partir de una descripción. "
            "Envía el prompt a Google y consume cuota de la cuenta; úsala solo cuando la persona pida crear "
            "o editar una imagen. Devuelve la ruta del archivo guardado en Matick."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Descripción visual detallada de la imagen."},
                "proporcion": {"type": "string", "enum": list(gs.ASPECT_RATIOS), "default": "1:1"},
                "calidad": {"type": "string", "enum": list(gs.IMAGE_SIZES), "default": "1K"},
                "modelo": {"type": "string", "enum": _IDS_IMAGEN, "default": "gemini-nano-banana-2.1"},
                "imagen_base": {"type": "string",
                                "description": "Opcional: ruta local de una foto (png, jpg o webp) para editarla."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "gemini_generar_video",
        "description": (
            "Genera un video corto con Google Gemini Omni a partir de una descripción (y opcionalmente una foto "
            "de inicio). Envía el contenido a Google y consume cuota; úsala solo si la persona pidió un video. "
            "Si el video sigue en proceso devuelve un id para consultarlo con gemini_estado_video."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Qué pasa en el video: escena, movimiento, cámara y estilo."},
                "modelo": {"type": "string", "enum": [m["id"] for m in MODELOS_VIDEO], "default": "gemini-omni-1.2-flash"},
                "imagen_base": {"type": "string",
                                "description": "Opcional: ruta local de una foto (png, jpg o webp) para animarla."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "gemini_estado_video",
        "description": "Consulta un video de Gemini que quedó en proceso y lo guarda en Matick cuando ya está listo.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "El id que devolvió gemini_generar_video."}},
            "required": ["id"],
        },
    },
    {
        "name": "gemini_generar_musica",
        "description": (
            "Genera una canción o clip musical con Google Lyria 3.5 (Gemini Interactions API) con voces e instrumental. "
            "Consume cuota de la cuenta de Google; para generación ilimitada y gratis en local usa musica_crear_cancion."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Descripción del estilo, género, mood, instrumentos y voz."},
                "lyrics": {"type": "string", "description": "Letra opcional de la canción."},
                "modelo": {"type": "string", "enum": ["lyria-3.5", "lyria-3-clip-preview"], "default": "lyria-3.5"},
            },
            "required": ["prompt"],
        },
    },
]
NOMBRES = frozenset(t["name"] for t in TOOLS)
# (van después de TOOLS para que «Abrir en código» de Herramientas MCP salte a la definición de cada herramienta)
FACTURABLES = frozenset({"gemini_generar_imagen", "gemini_generar_video", "gemini_generar_musica"})
LECTURA = frozenset({"gemini_estado_video"})


def _explicar(exc: Exception) -> str:
    texto = str(exc)
    if "limit: 0" in texto or "Free Tier" in texto:
        return ("Tu clave de Gemini está en el plan gratuito y Google le da 0 de cuota para generar imágenes y videos. "
                "Activa la facturación en Google AI Studio (aistudio.google.com → Billing) y vuelve a intentarlo.")
    return texto[:500]


def _leer_imagen_local(ruta_txt: Any) -> dict[str, str]:
    if not isinstance(ruta_txt, str) or not ruta_txt.strip():
        raise ValueError("imagen_base debe ser la ruta de una foto.")
    ruta = Path(ruta_txt.strip().strip('"')).expanduser()
    mime = _IMG_EXT.get(ruta.suffix.lower())
    if not mime:
        raise ValueError("imagen_base debe ser .png, .jpg, .jpeg o .webp.")
    if not ruta.is_file():
        raise ValueError("No encontré la foto: %s" % ruta)
    if ruta.stat().st_size > _MAX_IMG_BYTES:
        raise ValueError("La foto pesa más de 12 MB.")
    return {"type": "image", "mime_type": mime, "data": base64.b64encode(ruta.read_bytes()).decode("ascii")}


def _buscar_videos(nodo: Any, salida: list[dict[str, str]]) -> None:
    """Busca bloques de video en la respuesta (base64 en `data` o enlace en `uri`/`url`)."""
    if isinstance(nodo, dict):
        mime = str(nodo.get("mime_type") or nodo.get("mimeType") or "")
        es_video = nodo.get("type") == "video" or mime.startswith("video/")
        if es_video:
            dato = nodo.get("data")
            enlace = nodo.get("uri") or nodo.get("url") or nodo.get("file_uri") or nodo.get("fileUri")
            if isinstance(dato, str) and len(dato) > 100:
                salida.append({"data": dato, "mime_type": mime or "video/mp4"})
                return
            if isinstance(enlace, str) and enlace.startswith("https://"):
                salida.append({"uri": enlace, "mime_type": mime or "video/mp4"})
                return
        for valor in nodo.values():
            _buscar_videos(valor, salida)
    elif isinstance(nodo, list):
        for valor in nodo:
            _buscar_videos(valor, salida)


def _descargar(uri: str, clave: str) -> bytes:
    req = Request(uri, headers={"x-goog-api-key": clave, "User-Agent": gs.USER_AGENT})
    try:
        with urlopen(req, timeout=300) as resp:
            datos = resp.read(_MAX_VIDEO_BYTES + 1)
    except HTTPError as exc:
        raise gs.GeminiStudioError("Google no dejó descargar el video (HTTP %d)." % exc.code, 502) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise gs.GeminiStudioError("No pude descargar el video: %s" % str(exc)[:200], 502) from None
    if len(datos) > _MAX_VIDEO_BYTES:
        raise gs.GeminiStudioError("El video excede 300 MB.", 502)
    return datos


class GeminiMedia:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def list_tools(self) -> list[dict[str, Any]]:
        return [dict(t) for t in TOOLS]

    def estado(self) -> dict[str, Any]:
        try:
            clave, origen = gs.leer_clave(self.root)
        except Exception:  # noqa: BLE001 - DPAPI ilegible: se trata como no configurada
            return {"configurada": False, "error": "No se pudo leer la clave de Gemini guardada."}
        return {"configurada": bool(clave), "origen": origen}

    # ------------------------------------------------------------------ imagen
    def _imagen(self, args: dict[str, Any]) -> dict[str, Any]:
        prompt = args.get("prompt")
        if not isinstance(prompt, str) or not 3 <= len(prompt.strip()) <= 12000:
            raise ValueError("El prompt debe tener entre 3 y 12 000 caracteres.")
        refs = [_leer_imagen_local(args["imagen_base"])] if args.get("imagen_base") else None
        r = gs.generar_imagen(
            self.root, prompt,
            model=str(args.get("modelo") or "gemini-nano-banana-2.1"),
            aspect_ratio=str(args.get("proporcion") or "1:1"),
            image_size=str(args.get("calidad") or "1K"),
            imagenes_ref=refs,
        )
        return {"listo": True, "modelo": r["model"], "duracion_ms": r["duracion_ms"],
                "imagenes": [{"ruta": i["ruta"], "url": i["url"], "bytes": i["bytes"]} for i in r["imagenes"]],
                "texto": r.get("texto", "")[:500]}

    # ------------------------------------------------------------------ video
    def _guardar_video(self, crudo: dict[str, Any], clave: str, modelo: str, prompt: str) -> dict[str, Any] | None:
        encontrados: list[dict[str, str]] = []
        _buscar_videos(crudo, encontrados)
        if not encontrados:
            return None
        guardados = []
        for v in encontrados:
            if "data" in v:
                try:
                    datos = base64.b64decode(v["data"])
                except (ValueError, binascii.Error) as exc:
                    raise gs.GeminiStudioError("El video recibido no se pudo decodificar.", 502) from exc
            else:
                datos = _descargar(v["uri"], clave)
            ext = ".webm" if "webm" in v["mime_type"] else ".mp4"
            info = gs._guardar_binario(self.root, "videos", "omni", datos, ext)
            info.update({"mime_type": v["mime_type"], "modelo": modelo, "prompt": prompt[:260]})
            guardados.append({"ruta": info["ruta"], "url": info["url"], "bytes": info["bytes"]})
        return {"listo": True, "modelo": modelo, "videos": guardados}

    def _video(self, args: dict[str, Any]) -> dict[str, Any]:
        prompt = args.get("prompt")
        if not isinstance(prompt, str) or not 3 <= len(prompt.strip()) <= 8000:
            raise ValueError("El prompt debe tener entre 3 y 8 000 caracteres.")
        modelo = str(args.get("modelo") or "gemini-omni-1.2-flash")
        if modelo not in _IDS_VIDEO:
            raise ValueError("Modelo de video no válido.")
        clave, _ = gs.leer_clave(self.root)
        if not clave:
            raise gs.GeminiStudioError("Falta la clave de Gemini (Gemini Studio → clave API).", 400)
        entrada: Any = prompt.strip()
        if args.get("imagen_base"):
            entrada = [{"type": "text", "text": prompt.strip()}, _leer_imagen_local(args["imagen_base"])]
        t0 = time.perf_counter()
        crudo = gs._request_json("POST", f"{gs.API_BASE}/interactions", clave,
                                 payload={"model": modelo, "input": entrada, "response_format": {"type": "video"}},
                                 timeout=600)
        res = self._guardar_video(crudo, clave, modelo, prompt)
        if res:
            res["duracion_ms"] = int((time.perf_counter() - t0) * 1000)
            return res
        ident = str(crudo.get("id") or "")
        estado = str(crudo.get("status") or crudo.get("state") or "")
        if ident and estado.lower() in ("in_progress", "queued", "running", "pending", "processing"):
            return {"listo": False, "id": ident, "estado": estado,
                    "mensaje": "Google sigue generando el video; consúltalo con gemini_estado_video en un minuto."}
        texto = gs.extraer_pasos(crudo).get("texto") if isinstance(crudo, dict) else ""
        raise gs.GeminiStudioError((texto or "Gemini no devolvió ningún video para esta solicitud.")[:400], 502)

    def _estado_video(self, args: dict[str, Any]) -> dict[str, Any]:
        ident = str(args.get("id") or "").strip()
        if not gs._SAFE_ID_RX.match(ident):
            raise ValueError("id no válido.")
        clave, _ = gs.leer_clave(self.root)
        if not clave:
            raise gs.GeminiStudioError("Falta la clave de Gemini.", 400)
        crudo = gs._request_json("GET", f"{gs.API_BASE}/interactions/{ident}", clave, timeout=120)
        res = self._guardar_video(crudo, clave, str(crudo.get("model") or ""), "")
        if res:
            return res
        return {"listo": False, "id": ident, "estado": str(crudo.get("status") or crudo.get("state") or "desconocido")}

    # ------------------------------------------------------------------ entrada MCP
    @staticmethod
    def _resultado(valor: Any, error: bool = False) -> dict[str, Any]:
        texto = valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False)
        return {"content": [{"type": "text", "text": texto[:20000]}], "isError": error}

    def call_tool(self, nombre: str, args: dict[str, Any]) -> dict[str, Any]:
        if nombre not in NOMBRES:
            return self._resultado("Herramienta de Gemini desconocida.", True)
        if not isinstance(args, dict):
            return self._resultado("Los argumentos deben ser un objeto JSON.", True)
        if not self.estado().get("configurada"):
            return self._resultado("Falta la clave de Gemini: guárdala en Gemini Studio antes de generar.", True)
        try:
            if nombre == "gemini_generar_imagen":
                return self._resultado(self._imagen(args))
            if nombre == "gemini_generar_video":
                return self._resultado(self._video(args))
            if nombre == "gemini_generar_musica":
                from pathlib import Path
                from . import musica_studio
                res_m = musica_studio._generar_con_lyria(
                    str(args.get("prompt") or ""),
                    str(args.get("lyrics") or ""),
                    modelo=str(args.get("modelo") or "lyria-3.5"),
                )
                info_m = gs._guardar_binario(self.root, "audio", "lyria", res_m["bytes"], ".mp3")
                ruta_src = Path(info_m["ruta"])
                try:
                    tmp_wav = ruta_src.with_suffix(".master.wav")
                    tmp_mp3 = ruta_src.with_suffix(".master.mp3")
                    musica_studio._masterizar_audio_estudio(
                        ruta_src, tmp_wav, tmp_mp3, titulo=str(args.get("prompt") or "Matick Lyria")[:48],
                    )
                    if tmp_mp3.is_file() and tmp_mp3.stat().st_size > 1000:
                        tmp_mp3.replace(ruta_src)
                    tmp_wav.unlink(missing_ok=True)
                except Exception:
                    pass
                dst_desc = musica_studio.guardar_en_descargas_musica(
                    ruta_src, str(args.get("prompt") or "Canción Lyria")[:48], ruta_src.stem,
                )
                return self._resultado({
                    "listo": True, "modelo": res_m["modelo"], "ruta": str(ruta_src),
                    "ruta_descargas": str(dst_desc),
                    "url": info_m["url"], "bytes": ruta_src.stat().st_size, "lyrics": res_m.get("lyrics_out", "")[:4000],
                })
            return self._resultado(self._estado_video(args))
        except (gs.GeminiStudioError, ValueError, OSError) as exc:
            return self._resultado(_explicar(exc), True)
