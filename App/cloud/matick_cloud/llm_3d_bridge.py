"""Puente unificado multi-API para diseño 3D (Blender 5.3 y FreeCAD 1.1.4).

Permite que el pipeline de 2 pasadas (Pasada 1 referencia → Pasada 2 diseño real multiparte)
funcione de forma transparente con TODOS los motores/APIs configurados en Matick Studio LM:
  - local          : llama.cpp local (`server.local`) con recarga automática tras liberar VRAM
  - gemini         : Google Gemini API (`gemini_studio`: Gemini 4 Hydrogen/Argon/Carbon, 3.8/3.5/3.1, Gemma 4)
  - nube_anthropic : Anthropic Claude / `@fable` / `@claude` (`nube.py`) con visión multimodal
  - nube_openai    : OpenAI GPT / `@astra` / `@gpt` (`nube.py`) con visión multimodal
  - freellmapi     : gateway OpenAI-compatible local (`server.freellmapi`)
  - provider       : proveedor OpenAI-compatible externo (`server.provider`)

Privacidad: nunca se envían memorias privadas, RAG ni datos personales a APIs externas;
solo viaja el pedido 3D actual, la imagen que Morlet dio explícitamente para ese modelo
y la hoja de referencia generada en la Pasada 1 de ese mismo turno.
"""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError

from . import gemini_studio, nube

RAIZ = Path(__file__).resolve().parents[3]
_RX_MODELO_PEQUENO = re.compile(r"(?:^|[-_/])(?:0\.[56]|1(?:\.[57])?|2|e2|3|4)b\b", re.I)


def es_modelo_pequeno_id(model: str | None) -> bool:
    m = str(model or "").strip().lower()
    if not m:
        return True
    return bool(_RX_MODELO_PEQUENO.search(m))


def _info_modelo_local(server: Any, model_key: str) -> dict[str, Any]:
    """Busca metadatos reales (`name`, `size_gb`, `vision`) del modelo local cuando su key es un hash opaco."""
    if server is None or not hasattr(server, "local") or not model_key:
        return {}
    try:
        items = server.local.models()
    except Exception:  # noqa: BLE001
        return {}
    mk = str(model_key).strip()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        if mk in (str(it.get("key") or ""), str(it.get("id") or "")):
            return dict(it)
    return {}


def nombre_modelo_local(server: Any, model_key: str) -> str:
    """Devuelve nombre legible + key para inspección de capacidad real."""
    info = _info_modelo_local(server, model_key)
    nom = str(info.get("name") or "").strip()
    return f"{nom} {model_key}".strip() if nom else str(model_key or "")


def resolver_backend(
    server: Any = None,
    model: str = "",
    params: dict[str, Any] | None = None,
    *,
    root: Path | None = None,
    gemini_cfg: dict[str, Any] | None = None,
    nube_alias: str = "",
    external_turn: bool = False,
    use_provider: bool = False,
    backend: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construye un descriptor uniforme de backend LLM para Blender y FreeCAD."""
    if isinstance(backend, dict) and backend.get("tipo"):
        copia = dict(backend)
        copia.setdefault("root", Path(root or RAIZ))
        copia.setdefault("server", server)
        copia.setdefault("params", dict(params or {}))
        return copia

    raiz = Path(root or RAIZ)
    p = dict(params or {})
    alias = str(nube_alias or "").strip().lower()
    alias = nube._ALIAS.get(alias, alias) if hasattr(nube, "_ALIAS") else alias

    if alias in ("fable", "astra") or alias.startswith("gemini"):
        conf = nube._config(raiz, alias)
        tipo_n = conf.get("tipo")
        if tipo_n == "gemini_interactions":
            return {
                "tipo": "gemini",
                "server": server,
                "root": raiz,
                "model": str(conf.get("modelo") or "gemini-3.5-flash-lite"),
                "params": p,
                "gemini_cfg": {"model": str(conf.get("modelo") or "gemini-3.5-flash-lite"), "thinking_level": "low", "google_search": False},
                "alias_nube": alias,
                "etiqueta": f"{conf.get('nombre', 'Gemini')} (API)",
            }
        if tipo_n == "anthropic":
            return {
                "tipo": "nube_anthropic",
                "server": server,
                "root": raiz,
                "model": str(conf.get("modelo") or "claude-fable-5-2"),
                "params": p,
                "alias_nube": alias,
                "etiqueta": f"{conf.get('nombre', 'Claude')} (API)",
            }
        return {
            "tipo": "nube_openai",
            "server": server,
            "root": raiz,
            "model": str(conf.get("modelo") or "gpt-astra-6"),
            "params": p,
            "alias_nube": alias,
            "etiqueta": f"{conf.get('nombre', 'OpenAI')} (API)",
        }

    if isinstance(gemini_cfg, dict) and gemini_cfg.get("model"):
        gm = str(gemini_cfg.get("model") or "gemini-4-hydrogen").strip()
        return {
            "tipo": "gemini",
            "server": server,
            "root": raiz,
            "model": gm,
            "params": p,
            "gemini_cfg": {
                "model": gm,
                "thinking_level": str(gemini_cfg.get("thinking_level") or "low"),
                "google_search": False,
            },
            "etiqueta": f"Gemini API ({gm})",
        }

    if model and model in getattr(gemini_studio, "_IDS_CHAT", set()):
        return {
            "tipo": "gemini",
            "server": server,
            "root": raiz,
            "model": model,
            "params": p,
            "gemini_cfg": {"model": model, "thinking_level": "low", "google_search": False},
            "etiqueta": f"Gemini API ({model})",
        }

    if external_turn and server is not None and getattr(server, "freellmapi", None) is not None:
        m_free = str(model or server.freellmapi.settings().get("model") or "auto")
        return {
            "tipo": "freellmapi",
            "server": server,
            "root": raiz,
            "model": m_free,
            "params": p,
            "etiqueta": f"FreeLLMAPI ({m_free})",
        }

    if use_provider and server is not None and getattr(server, "provider", None) is not None and server.provider.configured:
        m_prov = str(model or server.provider.model or "provider")
        return {
            "tipo": "provider",
            "server": server,
            "root": raiz,
            "model": m_prov,
            "params": p,
            "etiqueta": f"API OpenAI-compatible ({m_prov})",
        }

    # Respaldo inteligente: si no hay modelo local cargado pero sí hay una API activa y configurada
    modelo_local = str(model or "").strip()
    if server is not None and getattr(server, "local", None) is not None:
        if not modelo_local and getattr(server.local, "_model", None):
            modelo_local = str(server.local._model)
    info_loc = _info_modelo_local(server, modelo_local)
    nombre_legible = str(info_loc.get("name") or "").strip()
    etiqueta_loc = (
        f"Local ({nombre_legible[:36]})" if nombre_legible
        else (f"Local ({modelo_local.split('/')[-1][:36]})" if modelo_local else "Local")
    )
    return {
        "tipo": "local",
        "server": server,
        "root": raiz,
        "model": modelo_local,
        "model_name": nombre_legible or modelo_local,
        "size_gb": float(info_loc.get("size_gb") or 0.0),
        "params": p,
        "etiqueta": etiqueta_loc,
    }


def es_modelo_fuerte(backend: dict[str, Any] | None) -> bool:
    """Devuelve True para cualquier API externa/nube o modelo local mediano/grande (>4B)."""
    if not isinstance(backend, dict):
        return False
    tipo = str(backend.get("tipo") or "local")
    if tipo in ("gemini", "nube_anthropic", "nube_openai", "freellmapi", "provider"):
        return True
    size_gb = float(backend.get("size_gb") or 0.0)
    if 0.0 < size_gb <= 3.2:
        return False
    ref = str(backend.get("model_name") or "") or nombre_modelo_local(
        backend.get("server"), str(backend.get("model") or "")
    )
    return not es_modelo_pequeno_id(ref)


def soporta_vision(backend: dict[str, Any] | None) -> bool:
    """Indica si el backend puede recibir imágenes (foto de referencia y hoja de Pasada 1)."""
    if not isinstance(backend, dict):
        return False
    tipo = str(backend.get("tipo") or "local")
    if tipo in ("nube_anthropic", "nube_openai"):
        return True
    if tipo == "gemini":
        return True
    if tipo in ("freellmapi", "provider"):
        return False
    server = backend.get("server")
    model = str(backend.get("model") or "")
    if server is None or not hasattr(server, "local") or not model:
        return False
    try:
        item = next((i for i in server.local.models() if i.get("key") == model), None)
        return bool(item and item.get("vision"))
    except Exception:  # noqa: BLE001
        return False


def imagen_a_data_url(ruta: Path, max_lado: int = 960, calidad: int = 86) -> str | None:
    """Convierte una imagen local a data URL compacta (JPEG/PNG) para enviarla a APIs con visión."""
    try:
        p = Path(ruta)
        if not p.is_file() or p.stat().st_size > 25 * 1024 * 1024:
            return None
        from PIL import Image, ImageOps

        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                fondo = Image.new("RGB", im.size, (32, 38, 48))
                rgba = im.convert("RGBA")
                fondo.paste(rgba, mask=rgba.split()[-1])
                im = fondo
            else:
                im = im.convert("RGB")
            if max(im.size) > max_lado:
                im.thumbnail((max_lado, max_lado), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=calidad, optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
    except Exception:  # noqa: BLE001
        return None


def _extraer_texto_puro(contenido: Any) -> str:
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        partes = [str(p.get("text") or "") for p in contenido if isinstance(p, dict) and p.get("type") == "text"]
        return "\n".join(x for x in partes if x.strip())
    return str(contenido or "")


def _sanear_mensajes_solo_texto(mensajes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    salida: list[dict[str, Any]] = []
    for m in mensajes:
        if not isinstance(m, dict):
            continue
        rol = str(m.get("role") or "user")
        txt = _extraer_texto_puro(m.get("content")).strip()
        salida.append({"role": rol, "content": txt or "Continúa."})
    return salida


def _adjuntar_imagenes_ultimo_usuario(mensajes: list[dict[str, Any]], rutas: list[Path]) -> list[dict[str, Any]]:
    urls: list[str] = []
    vistas: set[str] = set()
    for r in rutas or []:
        try:
            clave = str(Path(r).resolve())
        except OSError:
            clave = str(r)
        if clave in vistas:
            continue
        vistas.add(clave)
        du = imagen_a_data_url(Path(r))
        if du:
            urls.append(du)
        if len(urls) >= 4:
            break
    if not urls:
        return mensajes
    copia = [dict(m) for m in mensajes]
    for i in range(len(copia) - 1, -1, -1):
        if copia[i].get("role") != "user":
            continue
        c = copia[i].get("content")
        if isinstance(c, list):
            partes = list(c)
            urls_ya = {
                str((x.get("image_url") or {}).get("url") if isinstance(x.get("image_url"), dict) else (x.get("image_url") or ""))
                for x in partes if isinstance(x, dict) and x.get("type") == "image_url"
            }
            nuevas = [u for u in urls if u not in urls_ya]
            existentes = len(urls_ya)
            for u in nuevas[:max(0, 5 - existentes)]:
                partes.append({"type": "image_url", "image_url": {"url": u}})
            copia[i]["content"] = partes
        else:
            partes = [{"type": "text", "text": str(c or "")}]
            for u in urls:
                partes.append({"type": "image_url", "image_url": {"url": u}})
            copia[i]["content"] = partes
        break
    return copia


def _mensajes_a_anthropic(mensajes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convierte mensajes OpenAI (incluyendo image_url base64) al formato Messages API de Anthropic."""
    salida: list[dict[str, Any]] = []
    rx_du = re.compile(r"^data:(image/(?:png|jpeg|jpg|webp|gif));base64,([A-Za-z0-9+/=\s]+)$", re.I)
    for m in mensajes:
        rol = str(m.get("role") or "user")
        if rol not in ("user", "assistant"):
            continue
        c = m.get("content")
        bloques: list[dict[str, Any]] = []
        if isinstance(c, str):
            if c.strip():
                bloques.append({"type": "text", "text": c})
        elif isinstance(c, list):
            for p in c:
                if not isinstance(p, dict):
                    continue
                if p.get("type") == "text" and str(p.get("text") or "").strip():
                    bloques.append({"type": "text", "text": str(p["text"])})
                elif p.get("type") == "image_url":
                    img_obj = p.get("image_url")
                    url = img_obj.get("url") if isinstance(img_obj, dict) else str(img_obj or "")
                    mt = rx_du.match(url.strip())
                    if mt:
                        mime = "image/jpeg" if mt.group(1).lower() == "image/jpg" else mt.group(1).lower()
                        bloques.append({
                            "type": "image",
                            "source": {"type": "base64", "media_type": mime, "data": re.sub(r"\s+", "", mt.group(2))},
                        })
        if not bloques:
            continue
        if salida and salida[-1]["role"] == rol:
            salida[-1]["content"].extend(bloques)
        else:
            salida.append({"role": rol, "content": bloques})
    while salida and salida[0]["role"] != "user":
        salida.pop(0)
    return salida or [{"role": "user", "content": [{"type": "text", "text": "Diseña el modelo 3D."}]}]


def _chatear_gemini(
    backend: dict[str, Any],
    mensajes: list[dict[str, Any]],
    system_prompt: str,
    max_tokens: int,
    temperature: float,
) -> str:
    raiz = Path(backend.get("root") or RAIZ)
    gcfg = backend.get("gemini_cfg") or {}
    modelo = str(gcfg.get("model") or backend.get("model") or "gemini-4-hydrogen")
    nivel = str(gcfg.get("thinking_level") or "low")
    try:
        res = gemini_studio.chat_con_herramientas(
            raiz,
            mensajes,
            model=modelo,
            thinking_level=nivel,
            google_search=False,
            system_prompt=system_prompt,
            max_output_tokens=max(1024, min(int(max_tokens), 16384)),
            temperature=temperature,
            auto_fallback=True,
        )
        txt = str(res.get("content") or "").strip()
        if txt:
            return txt
    except gemini_studio.GeminiStudioError as exc:
        if exc.status_code not in (429, 503, 504):
            raise RuntimeError(str(exc)) from exc
    # Respaldo con la API clásica generateContent (también soporta imágenes inline)
    clave, _ = gemini_studio.leer_clave(raiz)
    if not clave:
        raise RuntimeError("Falta configurar tu clave de Gemini API en Gemini Studio.")
    bloques_ult: list[dict[str, Any]] = []
    for m in mensajes[:-1]:
        t_m = _extraer_texto_puro(m.get("content")).strip()
        if t_m:
            pref = "Usuario: " if m.get("role") == "user" else "Asistente: "
            bloques_ult.append({"type": "text", "text": pref + t_m[:12000]})
    ult = mensajes[-1].get("content") if mensajes else ""
    bloques_ult.extend(gemini_studio._contenido_a_bloques_gemini(ult, permitir_imagenes=True))
    ultimo_err: Exception | None = None
    for mod_c in dict.fromkeys((modelo,) + gemini_studio.RESPALDO_CLASICO):
        try:
            r_c = gemini_studio._chat_clasico(clave, mod_c, bloques_ult, system_prompt, None, timeout=180)
            txt_c = str(r_c.get("texto") or "").strip()
            if txt_c:
                return txt_c
        except Exception as exc_c:  # noqa: BLE001
            ultimo_err = exc_c
    raise RuntimeError("Gemini API no devolvió respuesta para diseño 3D: %s" % str(ultimo_err or "vacío")[:260])


def _chatear_anthropic(
    backend: dict[str, Any],
    mensajes: list[dict[str, Any]],
    system_prompt: str,
    max_tokens: int,
    temperature: float,
) -> str:
    raiz = Path(backend.get("root") or RAIZ)
    alias = str(backend.get("alias_nube") or "fable")
    conf = nube._config(raiz, alias)
    clave = nube._clave(raiz, alias)
    if not clave:
        raise RuntimeError(f"Falta clave de API para {conf.get('nombre', alias)} (guárdala con herramientas\\nube\\guardar-clave.ps1).")
    cuerpo = {
        "model": conf["modelo"],
        "max_tokens": max(int(conf.get("max_tokens") or 2000), min(int(max_tokens), 8192)),
        "temperature": float(temperature),
        "system": system_prompt[:24000],
        "messages": _mensajes_a_anthropic(mensajes),
    }
    try:
        r = nube._post(conf["url"], {"x-api-key": clave, "anthropic-version": "2023-06-01"}, cuerpo)
    except HTTPError as exc:
        try:
            det = exc.read().decode("utf-8", "replace")[:300]
        except OSError:
            det = ""
        raise RuntimeError(f"{conf['nombre']} respondió HTTP {exc.code}: {det}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise RuntimeError(f"Error al conectar con {conf['nombre']}: {str(exc)[:220]}") from exc
    return "".join(b.get("text", "") for b in r.get("content", []) if isinstance(b, dict) and b.get("type") == "text").strip()


def _chatear_openai_nube(
    backend: dict[str, Any],
    mensajes: list[dict[str, Any]],
    system_prompt: str,
    max_tokens: int,
    temperature: float,
) -> str:
    raiz = Path(backend.get("root") or RAIZ)
    alias = str(backend.get("alias_nube") or "astra")
    conf = nube._config(raiz, alias)
    clave = nube._clave(raiz, alias)
    if not clave:
        raise RuntimeError(f"Falta clave de API para {conf.get('nombre', alias)} (guárdala con herramientas\\nube\\guardar-clave.ps1).")
    msgs_send = [{"role": "system", "content": system_prompt[:24000]}] + list(mensajes)
    tok_lim = max(int(conf.get("max_tokens") or 2000), min(int(max_tokens), 8192))
    cuerpo: dict[str, Any] = {
        "model": conf["modelo"],
        "max_completion_tokens": tok_lim,
        "messages": msgs_send,
    }
    try:
        r = nube._post(conf["url"], {"Authorization": "Bearer " + clave}, cuerpo)
    except HTTPError as exc:
        if exc.code == 400:
            # Reintento con max_tokens clásico (por si el modelo configurado en nube.json es legado)
            cuerpo.pop("max_completion_tokens", None)
            cuerpo["max_tokens"] = tok_lim
            cuerpo["temperature"] = float(temperature)
            try:
                r = nube._post(conf["url"], {"Authorization": "Bearer " + clave}, cuerpo)
            except HTTPError as exc2:
                det2 = ""
                try:
                    det2 = exc2.read().decode("utf-8", "replace")[:300]
                except OSError:
                    pass
                raise RuntimeError(f"{conf['nombre']} respondió HTTP {exc2.code}: {det2}") from exc2
        else:
            det = ""
            try:
                det = exc.read().decode("utf-8", "replace")[:300]
            except OSError:
                pass
            raise RuntimeError(f"{conf['nombre']} respondió HTTP {exc.code}: {det}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise RuntimeError(f"Error al conectar con {conf['nombre']}: {str(exc)[:220]}") from exc
    return str(((r.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


def chatear(
    backend: dict[str, Any],
    mensajes: list[dict[str, Any]],
    *,
    system_prompt: str = "",
    max_tokens: int = 8192,
    temperature: float = 0.25,
    reasoning: str = "off",
    imagenes_extra: list[Path] | None = None,
) -> str:
    """Envía un turno de diseño 3D (código o JSON) al backend activo (local o cualquier API)."""
    tipo = str(backend.get("tipo") or "local")
    ver_imgs = soporta_vision(backend)
    if ver_imgs:
        msgs = _adjuntar_imagenes_ultimo_usuario(mensajes, imagenes_extra or [])
    else:
        msgs = _sanear_mensajes_solo_texto(mensajes)

    if tipo == "gemini":
        return _chatear_gemini(backend, msgs, system_prompt, max_tokens, temperature)
    if tipo == "nube_anthropic":
        return _chatear_anthropic(backend, msgs, system_prompt, max_tokens, temperature)
    if tipo == "nube_openai":
        return _chatear_openai_nube(backend, msgs, system_prompt, max_tokens, temperature)

    server = backend.get("server")
    p = dict(backend.get("params") or {})
    p["max_output_tokens"] = int(max_tokens)
    p["temperature"] = float(temperature)

    if tipo == "freellmapi":
        if server is None or getattr(server, "freellmapi", None) is None:
            raise RuntimeError("FreeLLMAPI no está disponible en este servidor.")
        r = server.freellmapi.respond(
            msgs,
            p,
            model=str(backend.get("model") or "") or None,
            system_prompt=system_prompt,
        )
        return str(r.get("content") or "").strip()

    if tipo == "provider":
        if server is None or getattr(server, "provider", None) is None or not server.provider.configured:
            raise RuntimeError("El proveedor OpenAI-compatible externo no está configurado.")
        r = server.provider.respond(msgs, p, timeout=180, system_prompt=system_prompt)
        return str(r.get("content") or "").strip()

    # Backend local (llama.cpp)
    if server is None or not hasattr(server, "local"):
        raise RuntimeError("No hay motor local disponible para generar el script 3D.")
    model = str(backend.get("model") or getattr(server.local, "_model", None) or "")
    if not model:
        raise RuntimeError("No hay un modelo local cargado para generar el diseño 3D.")
    p["reasoning"] = reasoning
    r = server.local.chat(model, msgs, p, system_prompt=system_prompt, system_context="")
    return str(r.get("content") or "").strip()


# ----------------------------------------------------------------------------- gestión segura de VRAM entre Pasada 1 y Pasada 2
def vram_libre_mib() -> int:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            timeout=3,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return int(out.strip().splitlines()[0].strip())
    except Exception:  # noqa: BLE001
        return 0


def liberar_vram_para_pasada1(
    backend: dict[str, Any] | None,
    avisar: Callable[[str], None],
    minimo_mib: int = 5200,
) -> tuple[str, dict[str, Any]] | None:
    """Descarga temporalmente llama-server si ocupa VRAM antes de Hunyuan3D y guarda sus parámetros para recargarlo."""
    server = (backend or {}).get("server")
    if server is None or not hasattr(server, "local"):
        return None
    libre = vram_libre_mib()
    if libre >= minimo_mib:
        return None
    inst = getattr(server.local, "_model", None)
    if not inst:
        return None
    load_params = dict(getattr(server.local, "_load_params", None) or {})
    try:
        avisar("liberando VRAM temporalmente (%d MiB libres) para Pasada 1 en RTX 5060" % libre)
        server.local.unload(inst)
        time.sleep(0.8)
        return (str(inst), load_params)
    except Exception:  # noqa: BLE001
        return None


def restaurar_local_tras_pasada1(
    backend: dict[str, Any] | None,
    guardado: tuple[str, dict[str, Any]] | None,
    avisar: Callable[[str], None],
    *,
    solo_si_local: bool = True,
) -> None:
    """Recarga llama-server si fue descargado en Pasada 1 y hace falta para Pasada 2."""
    if not guardado or not isinstance(backend, dict):
        return
    if solo_si_local and str(backend.get("tipo") or "local") != "local":
        return
    server = backend.get("server")
    if server is None or not hasattr(server, "local"):
        return
    inst, load_params = guardado
    if getattr(server.local, "_model", None) == inst:
        return
    try:
        avisar("recargando modelo local para diseñar la Pasada 2")
        server.local.load(inst, load_params)
    except Exception as exc:  # noqa: BLE001
        avisar("no pude recargar el modelo local automáticamente: %s" % str(exc)[:140])
