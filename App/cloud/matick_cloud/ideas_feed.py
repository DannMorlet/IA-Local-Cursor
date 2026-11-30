"""Novedades públicas para el panel de Feeds; resúmenes amplios e imágenes sin ejecutar código de terceros."""
from __future__ import annotations

import base64
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from io import BytesIO
import ipaddress
import json
from pathlib import Path
import re
import socket
import threading
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET

try:
    from PIL import Image
except ImportError:
    Image = None

FUENTES = (
    ("Google AI", "https://blog.google/technology/ai/rss/"),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
    ("Android Developers", "https://android-developers.googleblog.com/feeds/posts/default"),
    ("GitHub Blog", "https://github.blog/feed/"),
    ("llama.cpp", "https://github.com/ggml-org/llama.cpp/releases.atom"),
    ("Ollama", "https://github.com/ollama/ollama/releases.atom"),
    ("scrcpy", "https://github.com/Genymobile/scrcpy/releases.atom"),
    ("Blender Dev Blog", "https://code.blender.org/feed/"),
    ("FreeCAD", "https://github.com/FreeCAD/FreeCAD/releases.atom"),
)

_UA_FEED = "MatickStudioLM-Ideas/1.2"
_UA_WEB = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_RUTA_CACHE = Path(__file__).resolve().parents[3] / "datos" / "estado" / "ideas_cache.json"
_CACHE_VER = 10
_CACHE_TTL_MEM = 180  # noticias nuevas cada 3 minutos (pedido de Morlet)
_CACHE_TTL_DISCO = 86400 * 3
_MAX_TEMAS_EXTRA = 4
_TEMAS_PROYECTO = (
    "Matick Studio LM inteligencia artificial local",
    "Morlet Reloj Android asistente IA",
    "Blender FreeCAD modelado 3D",
    "transmisión PC teléfono baja latencia",
)
_TIPOS_IMG = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"})
_MAX_IMG_BYTES = 12_000_000
_IMG_RECHAZO = re.compile(
    r"\.(?:svg|ico)(?:$|\?)|/(?:favicon|avatar|pixel|tracker|beacon|spinner|emoji)|cdn-avatars\.huggingface\.co|"
    r"avatar_|-200x200\.|(?:1x1|blank|spacer|badge|s=30|s=32|s=40|s=48|w=24|w=32)\b|avatars\.githubusercontent\.com/u/\d+",
    re.I,
)
_TEXTO_BOILERPLATE = re.compile(
    r"^(?:search models|sign in|subscribe|newsletter|follow|share|read more|skip to|menu|home|blog|changelog|"
    r"docs|customer stories|pricing|enterprise|huggingchat|website:\s*https?://|attestations:\s*https?://|"
    r"assets\b|sha256:|table of contents|copy link)|cookie policy|privacy policy|all rights reserved|terms of service",
    re.I,
)
_SENTENCE_SPLIT = re.compile(r"(?<!Dr)(?<!Dra)(?<!Sr)(?<!Sra)(?<!Prof)(?<!Inc)(?<!Ltd)(?<!vs)(?<!etc)(?<!\b[A-Z])(?<=[.!?])\s+")

_lock = threading.Lock()
_lock_disco = threading.Lock()
_lock_img = threading.Lock()
_cache = None
_cache_time = 0.0
_cache_key: tuple[str, ...] = ()
_refreshing = False
_img_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()


def _icono(titulo: str, fuente: str) -> str:
    texto = (titulo + " " + fuente).lower()
    reglas = (
        ("android", "📱"), ("security", "🔒"), ("seguridad", "🔒"),
        ("video", "🎬"), ("image", "🖼️"), ("vision", "👁️"),
        ("code", "💻"), ("developer", "💻"), ("model", "🧠"),
        ("llama", "🦙"), ("hugging", "🤗"), ("google", "✨"), ("gemini", "✨"), ("github", "🐙"),
    )
    return next((icono for palabra, icono in reglas if palabra in texto), "🌐")


def _limpiar_html(value: str) -> str:
    txt = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", value or "", flags=re.I | re.S)
    txt = re.sub(r"</(?:p|div|li|br|h[1-6]|tr)>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]*>", " ", txt)
    return re.sub(r"[ \t\r\f\v]+", " ", unescape(txt)).strip()


def _texto(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", unescape(value or ""))).strip()


def _fecha(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        else:
            dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError):
        return ""


def _fecha_relativa(value: str, ahora: datetime | None = None) -> str:
    """Convierte etiquetas de YouTube en español o inglés a una fecha UTC aproximada."""
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    match = re.search(r"(\d+)\s*(second|minute|hour|day|week|month|year|segundo|minuto|hora|día|dia|semana|mes|año|ano)", raw)
    if not match:
        return _fecha(value)
    cantidad = int(match.group(1))
    unidad = match.group(2).replace("í", "i").replace("ñ", "n")
    segundos = {
        "second": 1, "segundo": 1, "minute": 60, "minuto": 60, "hour": 3600, "hora": 3600,
        "day": 86400, "dia": 86400, "week": 604800, "semana": 604800,
        "month": 2592000, "mes": 2592000, "year": 31536000, "ano": 31536000,
    }[unidad]
    base = ahora or datetime.now(timezone.utc)
    return (base - timedelta(seconds=cantidad * segundos)).isoformat()


def _canonicalizar_url(url: str) -> str:
    """Quita fragmentos y parámetros de seguimiento para deduplicar el mismo artículo."""
    try:
        u = urlsplit((url or "").strip())
        if u.scheme.lower() != "https" or not u.hostname:
            return ""
        query = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid"}]
        netloc = u.hostname.lower() + (f":{u.port}" if u.port and u.port != 443 else "")
        return u._replace(scheme="https", netloc=netloc, query=urlencode(query), fragment="").geturl().rstrip("/")
    except (TypeError, ValueError):
        return ""


def _categorias(titulo: str, resumen: str = "") -> list[str]:
    texto = f"{titulo} {resumen}".casefold()
    reglas = (
        ("Matick y asistentes", ("matick", "morlet", "asistente", "agent", "agente")),
        ("IA local y modelos", ("llama", "gemma", "gguf", "ollama", "modelo", "inference", "inferencia", "hugging face", "llm")),
        ("Android y móvil", ("android", "mobile", "móvil", "scrcpy", "phone", "teléfono")),
        ("3D y creación", ("blender", "freecad", "3d", "modelado", "cad")),
        ("Vídeo y baja latencia", ("video", "vídeo", "stream", "latency", "latencia", "codec", "av1", "hevc", "nvenc")),
        ("Programación", ("github", "code", "código", "developer", "release", "api", "sdk")),
        ("Juegos", ("game", "juego", "gaming", "steam", "emulator", "emulador")),
    )
    return [nombre for nombre, palabras in reglas if any(p in texto for p in palabras)] or ["Novedades"]


def _normalizar_temas_extra(temas: list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    salida: list[str] = []
    vistos: set[str] = set()
    for bruto in temas or []:
        tema = re.sub(r"[\x00-\x1f\x7f]+", " ", str(bruto)).strip()[:80]
        clave = tema.casefold()
        if len(tema) < 2 or clave in vistos:
            continue
        vistos.add(clave)
        salida.append(tema)
        if len(salida) >= _MAX_TEMAS_EXTRA:
            break
    return tuple(salida)


def url_publica_segura(url: str) -> bool:
    """Acepta solo URLs https:// hacia hosts públicos (previene SSRF a red local o loopback)."""
    try:
        u = urlsplit((url or "").strip())
    except ValueError:
        return False
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        return False
    if u.port not in (None, 443):
        return False
    host = u.hostname.strip().lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not url_publica_segura(newurl):
            raise HTTPError(newurl, code, "Redirección no permitida", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = build_opener(_SafeRedirectHandler())


def _leer_url(url: str, max_bytes: int = 420_000, timeout: float = 5.0, headers: dict[str, str] | None = None) -> tuple[bytes, str]:
    if not url_publica_segura(url):
        raise ValueError("URL no permitida")
    hdrs = {"User-Agent": _UA_WEB}
    if headers:
        hdrs.update(headers)
    req = Request(url, headers=hdrs)
    with _OPENER.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        if not url_publica_segura(final_url):
            raise ValueError("Destino no permitido")
        ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
    return raw, ctype


def _detectar_mime_img(raw: bytes, declarado: str) -> str:
    if declarado in _TIPOS_IMG:
        return declarado
    if len(raw) >= 12:
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if raw[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if raw[:6] in (b"GIF87a", b"GIF89a"):
            return "image/gif"
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return "image/webp"
        if raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis"):
            return "image/avif"
    return ""


def imagen_segura(url: str) -> tuple[bytes, str]:
    """Descarga y almacena temporalmente en memoria una imagen pública HTTPS para servirla bajo 'self'."""
    limpia = (url or "").strip()
    if len(limpia) > 1200 or not url_publica_segura(limpia):
        raise ValueError("URL de imagen no válida.")
    with _lock_img:
        if limpia in _img_cache:
            _img_cache.move_to_end(limpia)
            return _img_cache[limpia]
    req = Request(limpia, headers={"User-Agent": _UA_WEB, "Accept": "image/avif,image/webp,image/png,image/jpeg,image/gif,*/*;q=0.8"})
    with _OPENER.open(req, timeout=9.0) as resp:
        if not url_publica_segura(resp.geturl()):
            raise ValueError("Destino de imagen no permitido.")
        ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype and ctype not in _TIPOS_IMG and ctype not in {"application/octet-stream", "binary/octet-stream"}:
            raise ValueError("Tipo de contenido no es imagen admitida.")
        data = resp.read(_MAX_IMG_BYTES + 1)
    if not data or len(data) > _MAX_IMG_BYTES:
        raise ValueError("Imagen vacía o demasiado grande.")
    mime = _detectar_mime_img(data, ctype)
    if mime not in _TIPOS_IMG:
        raise ValueError("El archivo descargado no tiene firma de imagen válida.")
    with _lock_img:
        _img_cache[limpia] = (data, mime)
        _img_cache.move_to_end(limpia)
        while len(_img_cache) > 64:
            _img_cache.popitem(last=False)
    return data, mime


def _clave_img(url: str) -> str:
    """Normaliza variantes del mismo gráfico (tamaños width-/max- o sufijos hash de Strapi/CMS)."""
    ruta = url.split("?", 1)[0].lower()
    ruta = re.sub(r"\.(?:max|width|w)-\d+x?\d*(?:\.format-\w+)?(?=\.\w+$)", "", ruta)
    ruta = re.sub(r"_\d+x\d+(?:\.\w+)?$", "", ruta)
    ruta = re.sub(r"_\d{3,4}x\d*(?=\.)", "", ruta)
    ruta = re.sub(r"_[a-z0-9]{6,10}(?=\.\w+$)", "", ruta)
    ruta = re.sub(r"\.(?:png|jpe?g|webp|gif|avif)$", "", ruta)
    return ruta


def _filtrar_imagenes(candidatas: list[str], base_url: str, maximo: int = 2) -> list[str]:
    vistas: set[str] = set()
    salida: list[str] = []
    for raw in candidatas:
        u = urljoin(base_url, unescape((raw or "").strip()))
        if not u.startswith("https://") or len(u) > 900 or _IMG_RECHAZO.search(u):
            continue
        if not url_publica_segura(u):
            continue
        clave = _clave_img(u)
        if clave in vistas:
            continue
        vistas.add(clave)
        salida.append(u)
        if len(salida) >= maximo:
            break
    return salida


def _imagenes_en_html(html: str, base_url: str, maximo: int = 2) -> list[str]:
    meta_imgs: list[str] = []
    body_imgs: list[str] = []
    for tag in re.findall(r"<meta\b[^>]*>", html, re.I):
        prop_m = re.search(r"""(?:property|name)\s*=\s*["'](og:image|og:image:secure_url|twitter:image|twitter:image:src)["']""", tag, re.I)
        if not prop_m:
            continue
        cont_m = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.I)
        if cont_m:
            meta_imgs.append(cont_m.group(1))
    bloque = html
    art = re.search(r"<(?:article|main)\b[^>]*>(.*?)</(?:article|main)>", html, re.I | re.S)
    if art:
        bloque = art.group(1)
    for src in re.findall(r"""<img\b[^>]+?(?:src|data-src)\s*=\s*["']([^"']+)["']""", bloque, re.I):
        body_imgs.append(src)
    for gimg in re.findall(r"https://storage\.googleapis\.com/gweb-uniblog-publish-prod/images/[^\"'\s>]+", bloque):
        if "max-600x600" not in gimg:
            body_imgs.append(gimg)
    return _filtrar_imagenes(meta_imgs + body_imgs, base_url, maximo=maximo)


def _extraer_texto_articulo(html: str, fuente: str) -> str:
    if fuente == "llama.cpp":
        return ""
    bloques: list[str] = []
    descs = re.findall(r"""<meta\b[^>]+?(?:property|name)\s*=\s*["'](?:og:description|description)["'][^>]+?content\s*=\s*["']([^"']+)["']""", html, re.I)
    if not descs:
        descs = re.findall(r"""<meta\b[^>]+?content\s*=\s*["']([^"']+)["'][^>]+?(?:property|name)\s*=\s*["'](?:og:description|description)["']""", html, re.I)
    meta_desc = _texto(descs[0]) if descs else ""

    art = re.search(r"<(?:article|main)\b[^>]*>(.*?)</(?:article|main)>", html, re.I | re.S)
    alcance = art.group(1) if art else html
    for raw_p in re.findall(r"<p\b[^>]*>(.*?)</p>", alcance, re.I | re.S):
        p = _texto(raw_p)
        if len(p) >= 55 and not _TEXTO_BOILERPLATE.search(p):
            bloques.append(p)
        if len(" ".join(bloques)) >= 560:
            break

    if meta_desc and not _TEXTO_BOILERPLATE.search(meta_desc) and not (bloques and meta_desc[:45].lower() in bloques[0].lower()):
        if not bloques or len(meta_desc) > len(bloques[0]):
            bloques.insert(0, meta_desc)
    return "\n\n".join(bloques)


def _dividir_dos_parrafos(texto: str, minimo: int = 340, maximo: int = 480) -> str:
    """Ajusta un resumen en 2 párrafos legibles de ~360-460 caracteres sin cortar palabras ni abreviaturas."""
    limpio = re.sub(r"\s+", " ", (texto or "").replace("\n", " ")).strip()
    if not limpio:
        return ""
    partes_orig = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n{2,}", (texto or "").strip()) if p.strip()]
    oraciones = [o.strip() for o in _SENTENCE_SPLIT.split(limpio) if o.strip()]

    if len(oraciones) <= 1:
        if len(limpio) <= maximo:
            return "\n\n".join(partes_orig[:2]) if len(partes_orig) >= 2 and len("\n\n".join(partes_orig[:2])) <= maximo else limpio
        corte = limpio[:maximo].rfind(" ")
        return (limpio[:corte] if corte > 220 else limpio[:maximo]).rstrip(" ,;:") + "…"

    elegidas: list[str] = []
    total = 0
    for o in oraciones:
        siguiente = total + (1 if elegidas else 0) + len(o)
        if elegidas and siguiente > maximo and total >= minimo:
            break
        if len(elegidas) >= 1 and siguiente > maximo + 40:
            if total < 240:
                falta = maximo - total - 2
                if falta > 65:
                    corte = o[:falta].rfind(" ")
                    elegidas.append((o[:corte] if corte > 45 else o[:falta]).rstrip(" ,;:") + "…")
            break
        elegidas.append(o)
        total = siguiente
        if total >= minimo and len(elegidas) >= 2:
            break

    if len(elegidas) == 1:
        texto_solo = elegidas[0]
        if len(texto_solo) > maximo:
            corte = texto_solo[:maximo].rfind(" ")
            return (texto_solo[:corte] if corte > 220 else texto_solo[:maximo]).rstrip(" ,;:") + "…"
        return texto_solo
    if len(elegidas) == 2:
        return f"{elegidas[0]}\n\n{elegidas[1]}"
    mitad = max(1, len(elegidas) // 2)
    return f"{' '.join(elegidas[:mitad])}\n\n{' '.join(elegidas[mitad:])}"


def _traducir_es(texto: str) -> str:
    """Traduce al español conservando saltos de párrafo; si falla la red devuelve el texto original."""
    limpio = (texto or "").strip()
    if not limpio:
        return ""
    if re.search(r"[áéíóúñ¿¡]", limpio, re.I) and not re.search(r"\b(the|with|and|for|that|from|using|introducing|meet|new)\b", limpio.lower()):
        return limpio
    try:
        q = quote(limpio[:1200])
        u = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=es&dt=t&q={q}"
        raw, _ = _leer_url(u, max_bytes=120_000, timeout=4.5)
        data = json.loads(raw.decode("utf-8"))
        trad = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])
        return trad.strip() or limpio
    except Exception:
        return limpio


def _cargar_cache_disco() -> dict[str, dict]:
    with _lock_disco:
        try:
            if not _RUTA_CACHE.is_file():
                return {}
            data = json.loads(_RUTA_CACHE.read_text("utf-8"))
            if data.get("version") != _CACHE_VER or not isinstance(data.get("items"), dict):
                return {}
            ahora = time.time()
            return {
                k: v for k, v in data["items"].items()
                if isinstance(v, dict) and 0 <= ahora - float(v.get("ts", 0)) < _CACHE_TTL_DISCO
            }
        except Exception:
            return {}


def _guardar_cache_disco(items: dict[str, dict]) -> None:
    with _lock_disco:
        try:
            _RUTA_CACHE.parent.mkdir(parents=True, exist_ok=True)
            recortado = dict(sorted(items.items(), key=lambda kv: float(kv[1].get("ts", 0)), reverse=True)[:80])
            temporal = _RUTA_CACHE.with_suffix(_RUTA_CACHE.suffix + ".tmp")
            temporal.write_text(json.dumps({"version": _CACHE_VER, "items": recortado}, ensure_ascii=False, indent=2), "utf-8")
            temporal.replace(_RUTA_CACHE)
        except Exception:
            pass


def _fuente(fuente: tuple[str, str]) -> list[dict]:
    nombre, url = fuente
    raw, _ = _leer_url(url, max_bytes=1_800_000, timeout=8.0, headers={
        "User-Agent": _UA_FEED,
        "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml",
    })
    if b"<!DOCTYPE" in raw[:1024].upper():
        raise ValueError("XML no admitido")
    root = ET.fromstring(raw)
    ns_atom = "{http://www.w3.org/2005/Atom}"
    ns_media = "{http://search.yahoo.com/mrss/}"
    ns_content = "{http://purl.org/rss/1.0/modules/content/}"
    items = root.findall(".//item") or root.findall(ns_atom + "entry")
    entries = []
    for item in items[:12]:
        title = _texto(item.findtext("title") or item.findtext(ns_atom + "title") or "")[:220]
        link = (item.findtext("link") or item.findtext("guid") or "").strip()
        atom_link = item.find(ns_atom + "link")
        if atom_link is not None:
            link = (atom_link.get("href") or "").strip()
        link = _canonicalizar_url(link)
        if not title or not link or not url_publica_segura(link):
            continue

        bruto_html = (
            item.findtext(ns_content + "encoded")
            or item.findtext(ns_atom + "content")
            or item.findtext("description")
            or item.findtext(ns_atom + "summary")
            or ""
        )
        imgs_xml: list[str] = []
        for mtag in item.findall(ns_media + "content") + item.findall(ns_media + "thumbnail") + item.findall("enclosure"):
            uimg = (mtag.get("url") or "").strip()
            if uimg and "max-600x600" not in uimg:
                imgs_xml.append(uimg)
        for src in re.findall(r"""<img\b[^>]+src=["']([^"']+)["']""", bruto_html, re.I):
            imgs_xml.append(src)

        if nombre == "llama.cpp":
            lineas = [l.strip() for l in _limpiar_html(bruto_html).splitlines() if l.strip()]
            cambios = [
                re.sub(r"\s*(?:Website:|Attestations:|https?://llama\.app|Atestaciones:).*", "", l, flags=re.I).strip()
                for l in lineas
                if len(l) > 8 and not _TEXTO_BOILERPLATE.search(l)
                and not re.search(r"\.(tar\.gz|zip|dmg|AppImage|sha256)\b|^(?:macOS|iOS|Linux|Android|Windows|Ubuntu|FreeBSD|openEuler|DISABLED|SHA256)\b|^https?://github\.com/ggml-org/llama\.cpp/(?:assets|attestations)", l, re.I)
            ]
            summary = " ".join(c for c in cambios if len(c) > 6)[:400]
        else:
            parrafos_xml = [_texto(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", bruto_html, re.I | re.S)]
            parrafos_xml = [p for p in parrafos_xml if len(p) >= 45 and not _TEXTO_BOILERPLATE.search(p)]
            summary = "\n\n".join(parrafos_xml[:3]) if parrafos_xml else _texto(bruto_html)[:950]

        date = _fecha(item.findtext("pubDate") or item.findtext(ns_atom + "published") or item.findtext(ns_atom + "updated") or "")
        entries.append({
            "titulo": title,
            "titulo_original": title,
            "fuente": nombre,
            "url": link,
            "fecha": date,
            "extracto": summary,
            "imagenes": _filtrar_imagenes(imgs_xml, link, maximo=2),
            "icono": _icono(title, nombre),
            "categorias": _categorias(title, summary),
        })
    return entries


def _miniatura_webp_b64(url: str) -> tuple[str, int]:
    """Convierte una imagen pública a miniatura WebP ligera (<= 480x260) y devuelve (data_uri, huella_8x8)."""
    if Image is None:
        return "", 0
    try:
        raw, _ = imagen_segura(url)
        with Image.open(BytesIO(raw)) as im:
            im.seek(0)
            if im.mode in ("RGBA", "LA", "P"):
                fondo = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                fondo.paste(rgba, mask=rgba.split()[-1])
                img_rgb = fondo
            else:
                img_rgb = im.convert("RGB")
            mini = img_rgb.convert("L").resize((8, 8))
            pix = list(mini.getdata())
            prom = sum(pix) / len(pix)
            huella = sum((1 << i) for i, v in enumerate(pix) if v >= prom)
            img_rgb.thumbnail((480, 260))
            buf = BytesIO()
            img_rgb.save(buf, format="WEBP", quality=78, method=4)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/webp;base64,{b64}", huella
    except Exception:
        return "", 0


def _enriquecer_entrada(entry: dict, cache_disco: dict[str, dict]) -> dict:
    url = entry["url"]
    en_disco = cache_disco.get(url)
    cache_item = (en_disco or {}).get("item") if en_disco else None
    if en_disco and en_disco.get("extracto") and len(en_disco["extracto"]) >= 240 and "imagenes_b64" in en_disco:
        cache_item = en_disco
    if isinstance(cache_item, dict) and cache_item.get("extracto") and len(cache_item["extracto"]) >= 240 and "imagenes_b64" in cache_item:
        res = dict(entry)
        res["titulo"] = cache_item.get("titulo") or entry["titulo"]
        res["extracto"] = cache_item["extracto"]
        res["imagenes"] = list(cache_item.get("imagenes") or entry.get("imagenes") or [])
        res["imagenes_b64"] = list(cache_item.get("imagenes_b64") or [])
        res["categorias"] = list(cache_item.get("categorias") or _categorias(res["titulo"], res["extracto"]))
        res["imagen"] = res["imagenes"][0] if res["imagenes"] else ""
        return res

    imgs = list(entry.get("imagenes") or [])
    texto_base = (entry.get("extracto") or "").strip()

    necesita_html = ((len(texto_base) < 360 and entry["fuente"] != "llama.cpp") or len(imgs) < (1 if entry["fuente"] == "llama.cpp" else 2))         and not entry.get("video")  # YouTube ya trae su miniatura y su canal
    if necesita_html:
        try:
            raw_html, ctype = _leer_url(url, max_bytes=450_000, timeout=5.0)
            if "html" in ctype or not ctype:
                html = raw_html.decode("utf-8", "ignore")
                imgs_html = _imagenes_en_html(html, url, maximo=1 if entry["fuente"] == "llama.cpp" else 4)
                imgs = _filtrar_imagenes(imgs + imgs_html, url, maximo=1 if entry["fuente"] == "llama.cpp" else 4)
                texto_art = _extraer_texto_articulo(html, entry["fuente"])
                if len(texto_art) > len(texto_base):
                    texto_base = texto_art
        except Exception:
            pass

    if entry["fuente"] == "llama.cpp":
        nota = texto_base or entry["titulo"]
        texto_base = (
            f"Actualización técnica {entry['titulo']} de llama.cpp: {nota}.\n\n"
            f"Compilación oficial lista para inferencia local de modelos GGUF en Windows, Linux y macOS con soporte CUDA, Vulkan, Metal y CPU."
        )

    resumen_bruto = _dividir_dos_parrafos(texto_base, minimo=340, maximo=480)
    parrafos = [p for p in resumen_bruto.split("\n\n") if p.strip()]
    titulo_es, resumen_es = entry["titulo"], ""
    if parrafos:
        texto_para_traducir = "\n\n".join([entry["titulo"]] + parrafos[:2])
        traducido = _traducir_es(texto_para_traducir)
        secciones = [p.strip() for p in traducido.split("\n\n") if p.strip()]
        if len(secciones) >= 2:
            titulo_es = secciones[0]
            resumen_es = _dividir_dos_parrafos("\n\n".join(secciones[1:]), minimo=340, maximo=480)
        else:
            titulo_es = _traducir_es(entry["titulo"])
            resumen_es = _dividir_dos_parrafos(_traducir_es(resumen_bruto), minimo=340, maximo=480)
    else:
        titulo_es = _traducir_es(entry["titulo"])
    if not resumen_es:
        resumen_es = f"Publicación reciente de {entry['fuente']}: {titulo_es}."

    imagenes_b64: list[str] = []
    imgs_unicas: list[str] = []
    huellas_vistas: list[int] = []
    for u in imgs[:3]:
        b64, huella = _miniatura_webp_b64(u)
        if not b64:
            continue
        if any((h ^ huella).bit_count() <= 3 for h in huellas_vistas):
            continue
        huellas_vistas.append(huella)
        imagenes_b64.append(b64)
        imgs_unicas.append(u)
        if len(imagenes_b64) >= 2:
            break
    salida = dict(entry)
    salida["titulo"] = titulo_es or entry["titulo"]
    salida["extracto"] = resumen_es
    salida["imagenes"] = (imgs_unicas or imgs)[:2]
    salida["imagenes_b64"] = imagenes_b64
    salida["imagen"] = salida["imagenes"][0] if salida["imagenes"] else ""
    salida["categorias"] = list(entry.get("categorias") or _categorias(salida["titulo"], resumen_es))
    return salida


# ---------------- Tus gustos: Google Noticias y YouTube por tema ----------------
_GUSTOS = Path(__file__).resolve().parents[3] / "datos" / "configuracion" / "gustos-feeds.json"
_GUSTOS_INICIALES = [
    "inteligencia artificial local modelos", "emulador Nintendo Switch Android", "PUBG Mobile",
    "Minecraft", "Zelda", "POCO F6 HyperOS", "Pokémon", "motos Kawasaki",
]


def gustos() -> list[str]:
    """Temas que Morlet quiere ver. Se editan en datos\\configuracion\\gustos-feeds.json (lista «temas»)."""
    try:
        temas = json.loads(_GUSTOS.read_text(encoding="utf-8")).get("temas") or []
        temas = [str(t).strip()[:80] for t in temas if str(t).strip()]
        if temas:
            return list(dict.fromkeys(temas[:8] + list(_TEMAS_PROYECTO)))
    except (OSError, ValueError):
        pass
    _GUSTOS.parent.mkdir(parents=True, exist_ok=True)
    _GUSTOS.write_text(json.dumps({"_nota": "Escribe aquí los temas que te gustan; los Feeds buscan cada uno en Google Noticias y YouTube.",
                                   "temas": _GUSTOS_INICIALES}, ensure_ascii=False, indent=1), encoding="utf-8")
    return list(dict.fromkeys(_GUSTOS_INICIALES[:8] + list(_TEMAS_PROYECTO)))


def _google(tema: str) -> list[dict]:
    """Google Noticias (búsqueda pública en español de México) para un tema."""
    url = "https://news.google.com/rss/search?q=%s&hl=es-419&gl=MX&ceid=MX:es-419" % quote(tema + " when:7d")
    entradas = _fuente(("Google · " + tema, url))
    for e in entradas:
        e["icono"] = "🔎"
        e["titulo"] = re.sub(r"\s+-\s+[^-]{2,60}$", "", e["titulo"])  # Google agrega « - Medio» al final
    return entradas[:4]


def _youtube(tema: str) -> list[dict]:
    """Videos recientes de YouTube para un tema (página pública de búsqueda, ordenada por fecha de subida)."""
    raw, _ = _leer_url("https://www.youtube.com/results?search_query=%s&sp=CAI%%253D" % quote(tema), max_bytes=2_500_000,
                       timeout=8.0, headers={"User-Agent": _UA_WEB, "Accept-Language": "es-MX,es;q=0.9"})
    html = raw.decode("utf-8", "replace")
    entradas = []
    for bloque in html.split('"videoRenderer":{')[1:12]:
        vid = re.match(r'"videoId":"([\w-]{11})"', bloque)
        titulo = re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', bloque)
        if not vid or not titulo:
            continue
        canal = re.search(r'"longBylineText":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', bloque)
        cuando = re.search(r'"publishedTimeText":\{"simpleText":"([^"]*)"', bloque)
        vistas = re.search(r'"viewCountText":\{"simpleText":"([^"]*)"', bloque)
        dec = lambda s: json.loads('"%s"' % s) if s else ""  # noqa: E731
        entradas.append({
            "titulo": dec(titulo.group(1))[:220], "titulo_original": dec(titulo.group(1))[:220],
            "fuente": "YouTube · " + tema, "url": "https://www.youtube.com/watch?v=" + vid.group(1),
            "fecha": _fecha_relativa(cuando.group(1) if cuando else "") or datetime.now(timezone.utc).isoformat(),
            "extracto": " · ".join(x for x in (dec(canal.group(1)) if canal else "", cuando.group(1) if cuando else "",
                                               vistas.group(1) if vistas else "") if x),
            "imagenes": ["https://i.ytimg.com/vi/%s/hqdefault.jpg" % vid.group(1)], "icono": "▶️", "video": True,
            "categorias": _categorias(dec(titulo.group(1)), tema),
        })
        if len(entradas) >= 3:
            break
    return entradas


def _equilibrar_entradas(por_fuente: list[tuple[str, list[dict]]], limite: int = 20) -> list[dict]:
    """Mezcla todas las fuentes ordenadas por fecha sin permitir que builds continuos tapen las noticias."""
    grupos: list[list[dict]] = []
    for nombre, lista in por_fuente:
        tope = 2 if nombre == "llama.cpp" or nombre.startswith(("Google · ", "YouTube · ")) else 5  # cada gusto cabe
        sub = sorted(lista, key=lambda e: e.get("fecha") or "", reverse=True)[:tope]
        if sub:
            grupos.append(sub)
    # Ronda 1: lo más reciente de cada fuente arriba (Google AI, Hugging Face, Android, GitHub, llama.cpp);
    # después el resto por fecha descendente.
    primeros: list[dict] = []
    resto: list[dict] = []
    for g in grupos:
        primeros.append(g[0])
        resto.extend(g[1:])
    primeros.sort(key=lambda e: (1 if e["fuente"] != "llama.cpp" else 0, e.get("fecha") or ""), reverse=True)
    resto.sort(key=lambda e: e.get("fecha") or "", reverse=True)
    resultado: list[dict] = []
    vistos: set[str] = set()
    for entrada in primeros + resto:
        clave = _canonicalizar_url(entrada.get("url", "")) or entrada.get("url", "")
        if not clave or clave in vistos:
            continue
        vistos.add(clave)
        entrada["url"] = clave
        entrada.setdefault("categorias", _categorias(entrada.get("titulo", ""), entrada.get("extracto", "")))
        resultado.append(entrada)
        if len(resultado) >= limite:
            break
    return resultado


def consultar(force: bool = False) -> dict:
    return consultar_con_temas(force=force)


def _entradas_disponibles_cache(cache_disco: dict[str, dict]) -> list[dict]:
    ordenadas = sorted(cache_disco.items(), key=lambda kv: float(kv[1].get("ts", 0)), reverse=True)
    entradas: list[dict] = []
    vistas: set[str] = set()
    for url, registro in ordenadas:
        item = registro.get("item") if isinstance(registro, dict) else None
        if not isinstance(item, dict):
            continue
        clave = _canonicalizar_url(url)
        if not clave or clave in vistas:
            continue
        vistas.add(clave)
        copia = dict(item)
        copia["url"] = clave
        entradas.append(copia)
        if len(entradas) >= 40:
            break
    return entradas


def _copiar_resultado(result: dict, **extras) -> dict:
    copia = dict(result)
    copia["entradas"] = [dict(item) for item in result.get("entradas", [])]
    copia.update(extras)
    return copia


def _consultar_red(temas: tuple[str, ...], cache_disco: dict[str, dict]) -> dict:
    por_fuente: list[tuple[str, list[dict]]] = []
    errores: list[str] = []
    tareas: dict = {}
    pool = ThreadPoolExecutor(max_workers=20, thread_name_prefix="matick-ideas")
    try:
        for fuente in FUENTES:
            tareas[pool.submit(_fuente, fuente)] = fuente[0]
        for tema in temas:
            tareas[pool.submit(_google, tema)] = "Google · " + tema
            tareas[pool.submit(_youtube, tema)] = "YouTube · " + tema
        terminadas, pendientes = wait(tareas, timeout=12.0)
        for futuro in terminadas:
            nombre = tareas[futuro]
            try:
                por_fuente.append((nombre, futuro.result()))
            except Exception:
                errores.append(nombre)
        for futuro in pendientes:
            errores.append(tareas[futuro])
            futuro.cancel()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    base = _equilibrar_entradas(por_fuente, limite=40)
    enriquecidas: list[dict] = []
    if base:
        pool_enriquecer = ThreadPoolExecutor(max_workers=min(16, len(base)), thread_name_prefix="matick-ideas-texto")
        try:
            mapa = {pool_enriquecer.submit(_enriquecer_entrada, entrada, cache_disco): entrada for entrada in base}
            terminadas, pendientes = wait(mapa, timeout=10.0)
            resultados = {mapa[futuro]["url"]: futuro for futuro in terminadas}
            for entrada in base:
                futuro = resultados.get(entrada["url"])
                try:
                    enriquecidas.append(futuro.result() if futuro else entrada)
                except Exception:
                    enriquecidas.append(entrada)
            for futuro in pendientes:
                futuro.cancel()
        finally:
            pool_enriquecer.shutdown(wait=False, cancel_futures=True)

    if enriquecidas:
        ahora_ts = time.time()
        for item in enriquecidas:
            cache_disco[item["url"]] = {"ts": ahora_ts, "item": item}
        _guardar_cache_disco(cache_disco)

    entradas = enriquecidas or _entradas_disponibles_cache(cache_disco)
    return {
        "entradas": entradas,
        "errores": list(dict.fromkeys(errores)),
        "consultado": datetime.now(timezone.utc).isoformat(),
        "fuentes_ok": len(por_fuente),
        "fuentes_total": len(FUENTES) + len(temas) * 2,
        "desde_cache": not bool(enriquecidas) and bool(entradas),
        "actualizando": False,
        "temas": list(temas),
    }


def _actualizar_cache(temas: tuple[str, ...], clave: tuple[str, ...], cache_disco: dict[str, dict]) -> dict:
    global _cache, _cache_time, _cache_key, _refreshing
    try:
        result = _consultar_red(temas, cache_disco)
        if result.get("entradas"):
            with _lock:
                _cache = result
                _cache_time = time.monotonic()
                _cache_key = clave
        return result
    finally:
        with _lock:
            _refreshing = False


def consultar_con_temas(force: bool = False, temas_extra: list[str] | tuple[str, ...] | None = None) -> dict:
    """Entrega caché al instante y la renueva en segundo plano; una actualización forzada espera el resultado."""
    global _cache, _cache_time, _cache_key, _refreshing
    temas_usuario = gustos()[:8]
    extras = _normalizar_temas_extra(temas_extra)
    temas = tuple(dict.fromkeys(temas_usuario + list(_TEMAS_PROYECTO) + list(extras)))
    clave = tuple(t.casefold() for t in temas)
    ahora = time.monotonic()
    cache_disco = _cargar_cache_disco()

    with _lock:
        misma_clave = _cache is not None and _cache_key == clave
        if misma_clave and not force and ahora - _cache_time < _CACHE_TTL_MEM:
            return _copiar_resultado(_cache)
        if _refreshing:
            if misma_clave:
                return _copiar_resultado(_cache, actualizando=True, desde_cache=True)
            antiguas = _entradas_disponibles_cache(cache_disco)
            return {"entradas": antiguas, "errores": [], "consultado": "", "desde_cache": bool(antiguas),
                    "actualizando": True, "fuentes_ok": 0, "fuentes_total": len(FUENTES) + len(temas) * 2,
                    "temas": list(temas)}

        antiguas = _cache.get("entradas", []) if misma_clave else _entradas_disponibles_cache(cache_disco)
        if antiguas and not force:
            _refreshing = True
            hilo = threading.Thread(target=_actualizar_cache, args=(temas, clave, cache_disco),
                                    name="matick-ideas-actualizar", daemon=True)
            hilo.start()
            respuesta = _copiar_resultado(_cache, actualizando=True, desde_cache=True) if misma_clave else {
                "entradas": [dict(item) for item in antiguas], "errores": [], "consultado": "",
                "desde_cache": True, "actualizando": True, "fuentes_ok": 0,
                "fuentes_total": len(FUENTES) + len(temas) * 2, "temas": list(temas),
            }
            return respuesta
        _refreshing = True

    try:
        return _actualizar_cache(temas, clave, cache_disco)
    except Exception as exc:
        with _lock:
            _refreshing = False
        return {"entradas": [dict(item) for item in antiguas], "errores": [str(exc)[:180]],
                "consultado": datetime.now(timezone.utc).isoformat(), "desde_cache": bool(antiguas),
                "actualizando": False, "fuentes_ok": 0,
                "fuentes_total": len(FUENTES) + len(temas) * 2, "temas": list(temas)}
