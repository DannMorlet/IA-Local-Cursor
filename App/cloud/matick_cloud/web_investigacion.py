"""Motor de investigación web multi-fuente, lectura de videos y auto-guardado limpio en RAG.

Solo biblioteca estándar de Python (sin dependencias externas).
Respeta controles de acceso y límites anti-bot: extrae contenido y metadatos públicos
(YouTube player/subtítulos públicos, oEmbed, OpenGraph, JSON-LD, Google News RSS,
Wikipedia API, DuckDuckGo, Bing) y nunca intenta burlar CAPTCHAs ni muros de login.
"""
from __future__ import annotations

import base64
import hashlib
import html as _html
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, quote_plus, urlencode, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

UA_BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_BOT_CLEAN = "MatickStudioLM/2.0 (+local-research; Python-urllib)"

_ANUNCIOS_HOST = (
    "googleadservices.com",
    "doubleclick.net",
    "adservice.google.com",
    "adservice.google.com.mx",
    "googlesyndication.com",
)

_MURO_PATRONES = re.compile(
    r"(?i)("
    r"log\s*in\s*to\s*(instagram|facebook|tiktok|continue)|"
    r"inicia\s+sesi[oó]n\s+(para\s+ver|en\s+instagram|en\s+facebook|en\s+tiktok)|"
    r"create\s+an\s+account\s+or\s+log\s+in|"
    r"you\s+must\s+log\s+in\s+to\s+continue|"
    r"verify\s+you\s+are\s+human|"
    r"captcha|cloudflare\s+turnstile|access\s+denied|enable\s+javascript\s+and\s+cookies|"
    r"checking\s+your\s+browser|something\s+went\s+wrong.*try\s+reloading|"
    r"this\s+page\s+isn['’]t\s+available|content\s+isn['’]t\s+available\s+right\s+now"
    r")"
)

_PLATAFORMA_SITE = {
    "youtube": "site:youtube.com",
    "tiktok": "site:tiktok.com",
    "instagram": "site:instagram.com",
    "facebook": "site:facebook.com",
    "reddit": "site:reddit.com",
    "wikipedia": "site:wikipedia.org",
}


class _SinRedirecciones(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _proyecto_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _sanitizar_texto(texto: str) -> str:
    t = str(texto or "")
    t = re.sub(r"(?i)\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b", "[secreto omitido]", t)
    t = re.sub(r"(?i)\b(api[_ -]?key|access[_ -]?token|refresh[_ -]?token|password|contraseña|secret)\s*[:=]\s*[^\s,;]+", r"\1=[secreto omitido]", t)
    t = re.sub(r"(?i)[A-Z]:[\\/]Users[\\/][^\s\"'<>|]+", "[ruta personal omitida]", t)
    return t


def _ip_privada(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return not addr.is_global or addr.is_multicast


def validar_url(url: str, permitir_privado: bool = False) -> str:
    u = str(url or "").strip()
    if not u:
        raise ValueError("Falta la URL.")
    if "://" not in u:
        u = "https://" + u
    pu = urlparse(u)
    if pu.scheme not in ("http", "https"):
        raise ValueError("Solo se permiten URLs http o https.")
    if not pu.hostname:
        raise ValueError("La URL no tiene dominio válido.")
    if not permitir_privado:
        try:
            infos = socket.getaddrinfo(pu.hostname, pu.port or (443 if pu.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise ConnectionError(f"No se pudo resolver {pu.hostname}: {exc}") from None
        for inf in infos:
            if _ip_privada(inf[4][0]):
                raise PermissionError(f"Bloqueado por seguridad: {pu.hostname} apunta a una IP local/privada ({inf[4][0]}).")
    return u


def _http_fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    timeout: int = 14,
    max_bytes: int = 2_600_000,
    permitir_privado: bool = False,
) -> tuple[str, int, str, bytes]:
    cur = validar_url(url, permitir_privado=permitir_privado)
    if params:
        sep = "&" if "?" in cur else "?"
        cur = cur + sep + urlencode(params)
    hdr = {
        "User-Agent": UA_BROWSER,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.9,*/*;q=0.5",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    }
    if headers:
        hdr.update(headers)
    opener = build_opener(_SinRedirecciones())
    status = 0
    ct = ""
    raw = b""
    for _ in range(6):
        validar_url(cur, permitir_privado=permitir_privado)
        req = Request(cur, headers=hdr, method="GET")
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                ct = (resp.headers.get("Content-Type") or "").lower()
                chunks: list[bytes] = []
                total = 0
                while total < max_bytes:
                    piece = resp.read(65536)
                    if not piece:
                        break
                    chunks.append(piece)
                    total += len(piece)
                raw = b"".join(chunks)
                return cur, status, ct, raw
        except HTTPError as exc:
            loc = exc.headers.get("Location") if exc.headers else None
            if exc.code in (301, 302, 303, 307, 308) and loc:
                cur = urljoin(cur, loc)
                exc.close()
                continue
            code = exc.code
            exc.close()
            raise RuntimeError(f"HTTP {code} al consultar {cur}") from None
    raise RuntimeError(f"Demasiadas redirecciones al consultar {url}")


def _decodificar(raw: bytes, ct: str = "") -> str:
    m = re.search(r"charset=([\w\-]+)", ct, re.I) or re.search(rb"<meta[^>]+charset=[\"']?([\w\-]+)", raw[:4096], re.I)
    enc = (m.group(1).decode("ascii", "ignore") if isinstance(m.group(1), bytes) else m.group(1)) if m else "utf-8"
    for candidate in (enc, "utf-8", "cp1252"):
        try:
            return raw.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def detectar_plataforma(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host in ("youtube.com", "youtu.be", "music.youtube.com") or host.endswith(".youtube.com"):
        return "youtube"
    if host == "tiktok.com" or host.endswith(".tiktok.com"):
        return "tiktok"
    if host == "instagram.com" or host.endswith(".instagram.com"):
        return "instagram"
    if host in ("facebook.com", "fb.watch", "fb.com") or host.endswith(".facebook.com"):
        return "facebook"
    if host.endswith("wikipedia.org"):
        return "wikipedia"
    if host == "news.google.com" or host.endswith(".google.com") or host == "google.com":
        return "google"
    return "web"


def _es_basura_o_muro(texto: str, titulo: str = "") -> bool:
    t = (texto or "").strip()
    if len(t) < 90:
        return True
    muestra = (titulo + "\n" + t[:1500]).strip()
    if _MURO_PATRONES.search(muestra) and len(t) < 900:
        return True
    palabras = re.findall(r"[a-zA-ZáéíóúüñÁÉÍÓÚÜÑ0-9]{3,}", t)
    if len(palabras) < 16:
        return True
    return False


def _es_anuncio_o_basura_url(url: str) -> bool:
    u = str(url or "").strip().lower()
    if not u.startswith(("http://", "https://")):
        return True
    if any(m in u for m in ("duckduckgo.com/y.js", "bing.com/aclick", "/aclk?")):
        return True
    host = (urlparse(u).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in _ANUNCIOS_HOST)


# ------------------------------------------------------------------ Motor rápido local (yt-dlp · faster-whisper · crawl4ai · exiftool)
# Worker compartido en 127.0.0.1 (web_rapido_worker.py) que corre con el Python portable del proyecto
# «runtime\web-investigar\python». Si no existe o falla, todo cae al motor stdlib de abajo sin romperse.
_RAPIDO_PUERTO = int(os.environ.get("MATICK_WEB_RAPIDO_PUERTO", "47831") or 47831)
_rapido_lock = threading.Lock()
_rapido_pausa_hasta = 0.0


def _rapido_rutas() -> tuple[Path, Path, Path]:
    root = _proyecto_root()
    return root, root / "runtime" / "web-investigar" / "python" / "python.exe", Path(__file__).with_name("web_rapido_worker.py")


def rapido_disponible() -> bool:
    if os.environ.get("MATICK_WEB_RAPIDO", "1") == "0":
        return False
    _, py, w = _rapido_rutas()
    return py.is_file() and w.is_file()


def _rapido_conectar(espera: float = 0.0) -> socket.socket | None:
    limite = time.time() + espera
    while True:
        try:
            return socket.create_connection(("127.0.0.1", _RAPIDO_PUERTO), timeout=1.5)
        except OSError:
            if time.time() >= limite:
                return None
            time.sleep(0.15)


def _rapido_arrancar() -> None:
    root, py, w = _rapido_rutas()
    log = root / "runtime" / "web-investigar" / "worker.log"
    flags = 0
    for nombre in ("CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        flags |= getattr(subprocess, nombre, 0)
    with open(log, "a", encoding="utf-8") as fh:
        subprocess.Popen(
            [str(py), "-I", "-X", "utf8", str(w), "--tcp", str(_RAPIDO_PUERTO)],
            cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=fh,
            creationflags=flags, close_fds=True,
        )


def llamar_rapido(op: str, *, timeout: float = 45.0, **campos: Any) -> dict[str, Any] | None:
    """Envía una petición al worker rápido; lo arranca si no está vivo. Devuelve None si no está disponible."""
    global _rapido_pausa_hasta
    if not rapido_disponible() or time.time() < _rapido_pausa_hasta:
        return None
    sock = _rapido_conectar()
    if sock is None:
        with _rapido_lock:
            sock = _rapido_conectar()
            if sock is None:
                try:
                    _rapido_arrancar()
                except OSError:
                    _rapido_pausa_hasta = time.time() + 120
                    return None
                sock = _rapido_conectar(espera=10.0)
        if sock is None:
            _rapido_pausa_hasta = time.time() + 60
            return None
    try:
        with sock:
            sock.settimeout(timeout)
            sock.sendall((json.dumps({"op": op, **campos}, ensure_ascii=False) + "\n").encode("utf-8"))
            buf = bytearray()
            while not buf.endswith(b"\n"):
                trozo = sock.recv(262144)
                if not trozo:
                    break
                buf.extend(trozo)
        res = json.loads(buf.decode("utf-8", "replace") or "{}")
        return res if isinstance(res, dict) else None
    except (OSError, ValueError):
        return None


def _fmt_fecha_ymd(f: str) -> str:
    f = str(f or "")
    return f"{f[:4]}-{f[4:6]}-{f[6:8]}" if re.fullmatch(r"\d{8}", f) else f


def _fmt_num(n: Any) -> str:
    return f"{int(n):,}" if isinstance(n, (int, float)) and n >= 0 else ""


def leer_video_rapido(url: str, *, max_caracteres: int = 16000) -> dict[str, Any] | None:
    """Video de cualquier red (YouTube, TikTok, Instagram, Facebook, X, Vimeo, Twitch…) vía yt-dlp + Whisper CUDA."""
    res = llamar_rapido("video", url=url, timeout=150, max_caracteres=max(4000, max_caracteres))
    if not res or not res.get("ok"):
        return None
    plat = str(res.get("plataforma") or detectar_plataforma(url)).lower()
    lineas = [f"Título: {res.get('titulo') or '(sin título)'}", f"Plataforma: {res.get('plataforma') or plat}", f"URL: {res.get('url') or url}"]
    for etq, val in (
        ("Autor / Canal", res.get("autor")),
        ("Perfil", res.get("perfil")),
        ("Fecha", _fmt_fecha_ymd(res.get("fecha"))),
        ("Duración", _fmt_duracion(int(res.get("duracion_s") or 0)) if res.get("duracion_s") else ""),
        ("Vistas", _fmt_num(res.get("vistas"))),
        ("Me gusta", _fmt_num(res.get("likes"))),
        ("Comentarios", _fmt_num(res.get("comentarios"))),
        ("Etiquetas", ", ".join(res.get("etiquetas") or [])),
    ):
        if val:
            lineas.append(f"{etq}: {val}")
    partes = ["\n".join(lineas)]
    if res.get("capitulos"):
        partes.append("## Capítulos\n" + "\n".join(f"- {c}" for c in res["capitulos"]))
    desc = str(res.get("descripcion") or "").strip()
    if desc:
        partes.append("## Descripción\n" + desc[:3500])
    if res.get("texto_en_pantalla"):
        partes.append("## Texto visible en el video (OCR de frames clave)\n" + "\n".join(res["texto_en_pantalla"]))
    tr = str(res.get("transcripcion") or "").strip()
    if tr:
        presupuesto = max(2500, max_caracteres - sum(len(p) for p in partes) - 200)
        partes.append(f"## Transcripción ({res.get('fuente_transcripcion') or 'local'})\n" + tr[:presupuesto])
    else:
        partes.append("## Transcripción\nNo hubo subtítulos ni audio transcribible; se usaron metadatos y descripción.")
    contenido = "\n\n".join(partes)[:max_caracteres]
    return {
        "ok": True,
        "calidad_rag": bool(res.get("titulo") and (tr or len(desc) >= 60)),
        "plataforma": plat,
        "url": res.get("url") or url,
        "titulo": res.get("titulo") or f"Video de {plat}",
        "autor": res.get("autor") or "",
        "tiene_transcripcion": bool(tr),
        "motor": "rapido:yt-dlp" + ("+whisper" if "whisper" in str(res.get("fuente_transcripcion")) else ""),
        "contenido": contenido,
    }


def leer_foto_rapido(url: str) -> dict[str, Any] | None:
    res = llamar_rapido("foto", url=url, timeout=40)
    if not res or not res.get("ok"):
        return None
    partes = [f"Imagen: {url}"]
    if res.get("gps"):
        g = res["gps"]
        partes.append(f"## Ubicación GPS (EXIF)\nLat {g['lat']:.6f}, Lon {g['lon']:.6f} — {g['mapa']}")
    if res.get("exif"):
        partes.append("## Metadatos EXIF\n" + "\n".join(f"- {k}: {v}" for k, v in list(res["exif"].items())[:40] if str(v).strip()))
    if res.get("texto_ocr"):
        partes.append("## Texto en la imagen (OCR)\n" + res["texto_ocr"])
    contenido = "\n\n".join(partes)
    return {
        "ok": True,
        "calidad_rag": len(res.get("texto_ocr") or "") >= 120,
        "plataforma": "imagen",
        "url": url,
        "titulo": f"Imagen {urlparse(url).path.rsplit('/', 1)[-1] or url}",
        "motor": "rapido:exiftool+ocr",
        "contenido": contenido,
    }


def leer_web_rapido(urls: list[str], consulta: str = "", *, max_caracteres: int = 12000) -> list[dict[str, Any]]:
    """Páginas dinámicas (JS) con crawl4ai/Chromium; markdown filtrado por relevancia a la consulta."""
    res = llamar_rapido("web", urls=urls, consulta=consulta, max_caracteres=max_caracteres, timeout=45)
    if not res or not res.get("ok"):
        return []
    return [p for p in (res.get("paginas") or []) if isinstance(p, dict) and p.get("ok")]


_VIDEO_RUTA = re.compile(
    r"(?i)(tiktok\.com/.+/(video|photo)/|vm\.tiktok\.com/|instagram\.com/(reel|reels|p|tv)/|facebook\.com/.+/videos?/|"
    r"facebook\.com/(reel|watch|share/[rv])/?|fb\.watch/|(twitter|x)\.com/[^/]+/status/|vimeo\.com/\d|twitch\.tv/|"
    r"dailymotion\.com/video/|kick\.com/|reddit\.com/r/[^/]+/comments/|v\.redd\.it/|soundcloud\.com/[^/]+/[^/]+|"
    r"rumble\.com/v|bilibili\.com/video/)"
)
_IMAGEN_EXT = re.compile(r"(?i)\.(jpe?g|png|webp|heic|heif|tiff?|bmp|gif)$")


# ------------------------------------------------------------------ Relevancia: tokens, pasajes y ranking
_STOP = set(
    "de la el los las un una unos unas y o u a en por para con sin sobre del al que qué como cómo cual cuál es son fue "
    "ser se su sus lo le les mas más muy ya hay este esta estos estas ese esa eso the of and or to in on for with is are "
    "was be by at as an it this that from how what which who".split()
)


def _tokens(texto: str) -> list[str]:
    norm = unicodedata.normalize("NFKD", str(texto or "").casefold())
    base = "".join(c for c in norm if not unicodedata.combining(c))
    return [t for t in re.findall(r"[a-z0-9]{2,}", base) if t not in _STOP]


def _tokens_consulta(consulta: str) -> list[str]:
    q = re.sub(r"(?i)\bsite:\S+", " ", consulta or "")
    return list(dict.fromkeys(_tokens(q)))


def pasajes_relevantes(texto: str, consulta: str, max_caracteres: int = 2800) -> str:
    """Devuelve la cabecera + los pasajes que mejor responden a la consulta (BM25 ligero), en orden original.

    Antes se tomaban los primeros N caracteres de cada página; la respuesta solía estar más abajo.
    """
    texto = str(texto or "")
    q = _tokens_consulta(consulta)
    if len(texto) <= max_caracteres or not q:
        return texto[:max_caracteres]
    # Cabecera de metadatos (Título:, URL:, Autor:, ...) siempre se conserva.
    lineas = texto.splitlines()
    cab: list[str] = []
    for ln in lineas[:14]:
        if re.match(r"^(\[https?://|T[ií]tulo:|Plataforma:|URL:|Autor|Canal|Fecha:|Duraci[oó]n:|Vistas:|Resumen:|Perfil:)", ln.strip()):
            cab.append(ln)
    cuerpo = "\n".join(ln for ln in lineas if ln not in cab)
    # Bloques de ~600 caracteres respetando párrafos.
    bloques: list[str] = []
    actual = ""
    for par in re.split(r"\n\s*\n|\n(?=#)", cuerpo):
        par = par.strip()
        if not par:
            continue
        while len(par) > 900:
            corte = par.rfind(". ", 0, 700)
            corte = corte + 1 if corte > 200 else 700
            bloques.append((actual + "\n" + par[:corte]).strip() if actual else par[:corte])
            actual, par = "", par[corte:].strip()
        if len(actual) + len(par) < 600:
            actual = (actual + "\n" + par).strip()
        else:
            if actual:
                bloques.append(actual)
            actual = par
    if actual:
        bloques.append(actual)
    if not bloques:
        return texto[:max_caracteres]
    import math

    toks_b = [_tokens(b) for b in bloques]
    n = len(bloques)
    df = {t: sum(1 for tb in toks_b if t in tb) for t in q}
    avg = sum(len(tb) for tb in toks_b) / n or 1.0
    puntajes = []
    for i, tb in enumerate(toks_b):
        tf: dict[str, int] = {}
        for t in tb:
            if t in df:
                tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t, f in tf.items():
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(tb) / avg))
        s += 0.6 * len(tf) / max(1, len(q))   # premia cubrir varios términos distintos
        if re.search(r"\d", bloques[i]):
            s += 0.15                          # datos concretos (cifras, fechas, precios)
        puntajes.append((s, i))
    presupuesto = max_caracteres - sum(len(c) + 1 for c in cab) - 20
    elegidos: set[int] = set()
    usado = 0
    for s, i in sorted(puntajes, reverse=True):
        if s <= 0.05 and elegidos:
            break
        if usado + len(bloques[i]) > presupuesto:
            continue
        elegidos.add(i)
        usado += len(bloques[i]) + 6
    if not elegidos:
        return texto[:max_caracteres]
    salida, previo = [], -2
    for i in sorted(elegidos):
        if i != previo + 1 and salida:
            salida.append("[…]")
        salida.append(bloques[i])
        previo = i
    return ("\n".join(cab) + "\n\n" if cab else "") + "\n".join(salida)


# ------------------------------------------------------------------ parsers HTML / metadatos
class _MetaYTextoParser(HTMLParser):
    _SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "canvas", "object", "embed"}
    _CHROME = {"nav", "footer", "aside"}
    _BLOCK = {
        "p", "div", "br", "li", "tr", "section", "article", "header", "footer", "main",
        "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "hr", "dt", "dd",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict[str, str] = {}
        self.jsonld_raw: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._skip = 0
        self._chrome = 0
        self._in_main = 0
        self._pre = 0
        self._all_out: list[str] = []
        self._main_out: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        at = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            clave = (at.get("property") or at.get("name") or "").strip().lower()
            val = at.get("content", "").strip()
            if clave and val and clave not in self.meta:
                self.meta[clave] = val
        elif tag == "script" and "ld+json" in (at.get("type") or "").lower():
            self._in_jsonld = True
            self._jsonld_buf = []
            self._skip += 1
            return
        if tag in self._SKIP:
            self._skip += 1
            return
        if tag in self._CHROME:
            self._chrome += 1
        if tag in ("article", "main"):
            self._in_main += 1
        if tag == "pre":
            self._pre += 1
        if tag in self._BLOCK:
            self._append("\n")
        if len(tag) == 2 and tag[0] == "h" and tag[1].isdigit():
            self._append("#" * int(tag[1]) + " ")
        if tag == "li":
            self._append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._in_jsonld:
            self._in_jsonld = False
            raw = "".join(self._jsonld_buf).strip()
            if raw:
                self.jsonld_raw.append(raw)
            if self._skip:
                self._skip -= 1
            return
        if tag in self._SKIP and self._skip:
            self._skip -= 1
            return
        if tag in self._CHROME and self._chrome:
            self._chrome -= 1
        if tag in ("article", "main") and self._in_main:
            self._in_main -= 1
        if tag == "pre" and self._pre:
            self._pre -= 1
        if tag in self._BLOCK:
            self._append("\n")

    def _append(self, s: str) -> None:
        if self._skip:
            return
        if not self._chrome:
            self._all_out.append(s)
        if self._in_main and not self._chrome:
            self._main_out.append(s)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self._skip or self._chrome:
            return
        chunk = data if self._pre else re.sub(r"\s+", " ", data)
        self._all_out.append(chunk)
        if self._in_main:
            self._main_out.append(chunk)

    def _clean(self, parts: list[str]) -> str:
        t = "".join(parts)
        t = re.sub(r"[ \t]+\n", "\n", t)
        t = re.sub(r"\n[ \t]+", "\n", t)
        t = re.sub(r"\n{3,}", "\n\n", t)
        lineas_limpias: list[str] = []
        vistas: set[str] = set()
        for ln in t.splitlines():
            s = ln.strip()
            if not s:
                if lineas_limpias and lineas_limpias[-1] != "":
                    lineas_limpias.append("")
                continue
            low = s.casefold()
            if len(s) < 60 and low in vistas:
                continue
            if re.match(r"^(aceptar\s+(todas\s+las\s+)?cookies|rechazar\s+cookies|pol[ií]tica\s+de\s+cookies|ir\s+al\s+contenido)$", low):
                continue
            vistas.add(low)
            lineas_limpias.append(s)
        return "\n".join(lineas_limpias).strip()

    def texto_principal(self) -> str:
        main_t = self._clean(self._main_out)
        if len(main_t) >= 260:
            return main_t
        return self._clean(self._all_out)

    def extraer_jsonld(self) -> dict[str, str]:
        info: dict[str, str] = {}
        for raw in self.jsonld_raw[:6]:
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            nodos = obj if isinstance(obj, list) else (obj.get("@graph") if isinstance(obj, dict) and isinstance(obj.get("@graph"), list) else [obj])
            for n in nodos:
                if not isinstance(n, dict):
                    continue
                for dst, claves in (
                    ("titulo", ("headline", "name")),
                    ("descripcion", ("description",)),
                    ("fecha", ("datePublished", "uploadDate", "dateModified")),
                    ("cuerpo", ("articleBody", "transcript")),
                ):
                    if dst not in info:
                        for c in claves:
                            val = n.get(c)
                            if isinstance(val, str) and val.strip():
                                info[dst] = val.strip()
                                break
                if "autor" not in info and n.get("author"):
                    aut = n["author"]
                    if isinstance(aut, dict) and aut.get("name"):
                        info["autor"] = str(aut["name"]).strip()
                    elif isinstance(aut, list) and aut and isinstance(aut[0], dict) and aut[0].get("name"):
                        info["autor"] = str(aut[0]["name"]).strip()
                    elif isinstance(aut, str):
                        info["autor"] = aut.strip()
        return info


# ------------------------------------------------------------------ YouTube (video + subtítulos reales)
def extraer_youtube_id(url: str) -> str:
    pu = urlparse(url)
    host = (pu.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        cand = pu.path.strip("/").split("/")[0]
        return cand if re.fullmatch(r"[\w-]{11}", cand) else ""
    if "youtube.com" in host:
        qs = parse_qs(pu.query)
        if qs.get("v") and re.fullmatch(r"[\w-]{11}", qs["v"][0]):
            return qs["v"][0]
        m = re.match(r"^/(?:shorts|embed|live)/([\w-]{11})", pu.path)
        if m:
            return m.group(1)
    return ""


def _extraer_json_embebido(html_text: str, patron: str) -> dict[str, Any] | None:
    m = re.search(patron, html_text)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html_text, m.start(1))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def _fmt_duracion(seg: int) -> str:
    if seg <= 0:
        return "N/D"
    h, rem = divmod(seg, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _parsear_subtitulos_youtube(base_url: str, *, user_agent: str = UA_BROWSER) -> str:
    """Descarga una pista pública de subtítulos de YouTube (XML o json3) y devuelve texto limpio."""
    limpia_url = re.sub(r"&fmt=[^&]+", "", base_url)
    hdr = {"User-Agent": user_agent, "Accept-Language": "es-MX,es;q=0.9,en;q=0.8"}
    # 1. XML directo (compatible con pistas ANDROID/IOS de InnerTube)
    try:
        _, st, _, raw = _http_fetch(limpia_url, headers=hdr, timeout=12, max_bytes=2_000_000)
        if st == 200 and raw.strip():
            root = ElementTree.fromstring(raw)
            piezas: list[str] = []
            ultimo = ""
            for elem in root.iter():
                tag = elem.tag.rsplit("}", 1)[-1]
                if tag in ("text", "p"):
                    txt = _html.unescape("".join(elem.itertext()))
                    txt = re.sub(r"\s+", " ", txt).strip()
                    if txt and txt != ultimo and txt not in ("[Música]", "[Music]", "[Aplausos]"):
                        piezas.append(txt)
                        ultimo = txt
            texto_xml = " ".join(piezas).strip()
            if len(texto_xml) >= 40:
                return texto_xml
    except Exception:
        pass
    # 2. Respaldo JSON3
    url_json3 = limpia_url + ("&fmt=json3" if "?" in limpia_url else "?fmt=json3")
    try:
        _, st, _, raw = _http_fetch(url_json3, headers=hdr, timeout=12, max_bytes=2_000_000)
        if st == 200 and raw.strip().startswith(b"{"):
            data = json.loads(raw.decode("utf-8", errors="replace"))
            piezas = []
            ultimo = ""
            for ev in data.get("events", []):
                segs = ev.get("segs") or []
                linea = "".join(str(s.get("utf8") or "") for s in segs if isinstance(s, dict))
                linea = re.sub(r"\s+", " ", linea).strip()
                if linea and linea != ultimo and linea not in ("[Música]", "[Music]", "[Aplausos]"):
                    piezas.append(linea)
                    ultimo = linea
            texto = re.sub(r"\s+", " ", " ".join(piezas)).strip()
            if len(texto) >= 40:
                return texto
    except Exception:
        pass
    return ""


def _obtener_tracks_innertube(vid: str, api_key: str) -> tuple[list[dict[str, Any]], str]:
    """Obtiene captionTracks públicos vía InnerTube ANDROID/IOS (evita respuestas vacías de timedtext web)."""
    if not api_key:
        return [], UA_BROWSER
    clientes = (
        ("ANDROID", "20.10.38", "com.google.android.youtube/20.10.38 (Linux; U; Android 14)"),
        ("IOS", "20.10.4", "com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)"),
    )
    endpoint = f"https://www.youtube.com/youtubei/v1/player?key={quote_plus(api_key)}"
    opener = build_opener(_SinRedirecciones())
    for cname, cver, cua in clientes:
        try:
            validar_url(endpoint)
            payload = json.dumps({
                "context": {"client": {"clientName": cname, "clientVersion": cver, "hl": "es", "gl": "MX"}},
                "videoId": vid,
            }).encode("utf-8")
            req = Request(
                endpoint,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": cua},
                method="POST",
            )
            with opener.open(req, timeout=12) as resp:
                data = json.loads(resp.read(2_000_000).decode("utf-8", errors="replace"))
            tracks = ((data.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
            if tracks:
                return tracks, cua
        except Exception:
            continue
    return [], UA_BROWSER


def _elegir_pista_subtitulos(tracks: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not tracks:
        return None
    def puntaje(tr: dict[str, Any]) -> tuple[int, int]:
        lang = str(tr.get("languageCode") or "").lower()
        kind = str(tr.get("kind") or "").lower()
        manual = 1 if kind != "asr" else 0
        if lang.startswith("es"):
            return (4, manual)
        if lang.startswith("en"):
            return (3, manual)
        return (1, manual)
    validas = [t for t in tracks if isinstance(t, dict) and t.get("baseUrl")]
    if not validas:
        return None
    validas.sort(key=puntaje, reverse=True)
    return validas[0]


def leer_video_youtube(url: str, *, max_caracteres: int = 16000) -> dict[str, Any]:
    vid = extraer_youtube_id(url)
    if not vid:
        raise ValueError("URL de YouTube sin ID de video válido.")
    canon = f"https://www.youtube.com/watch?v={vid}"
    titulo = canal = descripcion = fecha = categoria = ""
    duracion = vistas = ""
    keywords: list[str] = []
    transcripcion = ""
    idioma_sub = ""
    capitulos: list[str] = []

    try:
        _, _, _, raw = _http_fetch(canon, timeout=14, max_bytes=2_600_000)
        html_text = raw.decode("utf-8", errors="replace")
        pr = _extraer_json_embebido(html_text, r"ytInitialPlayerResponse\s*=\s*(\{)")
        if pr:
            vd = pr.get("videoDetails") or {}
            titulo = str(vd.get("title") or "").strip()
            canal = str(vd.get("author") or "").strip()
            descripcion = str(vd.get("shortDescription") or "").strip()
            dur_s = int(vd.get("lengthSeconds") or 0) if str(vd.get("lengthSeconds") or "").isdigit() else 0
            duracion = _fmt_duracion(dur_s)
            vistas_raw = str(vd.get("viewCount") or "").strip()
            vistas = f"{int(vistas_raw):,}" if vistas_raw.isdigit() else vistas_raw
            keywords = [str(k).strip() for k in (vd.get("keywords") or [])[:12] if str(k).strip()]
            mf = (pr.get("microformat") or {}).get("playerMicroformatRenderer") or {}
            fecha = str(mf.get("publishDate") or mf.get("uploadDate") or "").strip()
            categoria = str(mf.get("category") or "").strip()
            # Prioriza pistas vía InnerTube ANDROID/IOS (subtítulos públicos legibles), con respaldo HTML
            api_key_m = re.search(r'"INNERTUBE_API_KEY"\s*:\s*"([^"]+)"', html_text)
            tracks_it, ua_it = _obtener_tracks_innertube(vid, api_key_m.group(1) if api_key_m else "")
            if tracks_it:
                pista = _elegir_pista_subtitulos(tracks_it)
                if pista:
                    idioma_sub = str(pista.get("languageCode") or "") + (" (auto)" if pista.get("kind") == "asr" else " (manual)")
                    transcripcion = _parsear_subtitulos_youtube(str(pista["baseUrl"]), user_agent=ua_it)
            if not transcripcion:
                tracks = (
                    ((pr.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
                )
                pista = _elegir_pista_subtitulos(tracks)
                if pista:
                    idioma_sub = str(pista.get("languageCode") or "") + (" (auto)" if pista.get("kind") == "asr" else " (manual)")
                    transcripcion = _parsear_subtitulos_youtube(str(pista["baseUrl"]))
    except Exception:
        pass

    # Respaldo oEmbed oficial público si faltó título o canal
    if not titulo or not canal:
        try:
            oe_url = f"https://www.youtube.com/oembed?url={quote_plus(canon)}&format=json"
            _, st, _, raw_oe = _http_fetch(oe_url, timeout=8, max_bytes=200_000)
            if st == 200:
                oe = json.loads(raw_oe.decode("utf-8", errors="replace"))
                titulo = titulo or str(oe.get("title") or "").strip()
                canal = canal or str(oe.get("author_name") or "").strip()
        except Exception:
            pass

    if descripcion:
        for ln in descripcion.splitlines():
            if re.match(r"^\s*(?:\d{1,2}:)?\d{1,2}:\d{2}\s+\S+", ln):
                capitulos.append(ln.strip())

    partes: list[str] = []
    meta_lineas = [
        f"Título: {titulo or '(sin título)'}",
        f"Plataforma: YouTube",
        f"URL: {canon}",
    ]
    if canal:
        meta_lineas.append(f"Canal: {canal}")
    if duracion:
        meta_lineas.append(f"Duración: {duracion}")
    if vistas:
        meta_lineas.append(f"Vistas: {vistas}")
    if fecha:
        meta_lineas.append(f"Fecha: {fecha}")
    if categoria:
        meta_lineas.append(f"Categoría: {categoria}")
    if keywords:
        meta_lineas.append("Etiquetas: " + ", ".join(keywords))
    partes.append("\n".join(meta_lineas))

    if capitulos:
        partes.append("## Capítulos detectados\n" + "\n".join(f"- {c}" for c in capitulos[:30]))
    if descripcion:
        partes.append("## Descripción del video\n" + descripcion[:3500])
    if transcripcion:
        presupuesto_tr = max(2500, max_caracteres - sum(len(p) for p in partes) - 300)
        partes.append(f"## Transcripción (subtítulos públicos {idioma_sub})\n" + transcripcion[:presupuesto_tr])
    else:
        partes.append("## Transcripción\nEste video no expuso subtítulos públicos descargables; se extrajeron título, canal, metadatos y descripción.")

    contenido = "\n\n".join(partes)
    calidad_ok = bool(titulo and (transcripcion or len(descripcion) >= 60))
    return {
        "ok": bool(titulo or transcripcion or descripcion),
        "calidad_rag": calidad_ok,
        "plataforma": "youtube",
        "url": canon,
        "titulo": titulo or f"Video de YouTube {vid}",
        "canal": canal,
        "duracion": duracion,
        "vistas": vistas,
        "fecha": fecha,
        "tiene_transcripcion": bool(transcripcion),
        "contenido": contenido[:max_caracteres],
    }


# ------------------------------------------------------------------ Redes sociales (TikTok / Instagram / Facebook)
def _leer_oembed_tiktok(url: str) -> dict[str, str]:
    try:
        _, st, _, raw = _http_fetch(f"https://www.tiktok.com/oembed?url={quote_plus(url)}", timeout=10, max_bytes=300_000)
        if st == 200:
            d = json.loads(raw.decode("utf-8", errors="replace"))
            return {
                "titulo": str(d.get("title") or "").strip(),
                "autor": str(d.get("author_name") or "").strip(),
                "autor_url": str(d.get("author_url") or "").strip(),
                "proveedor": str(d.get("provider_name") or "TikTok").strip(),
            }
    except Exception:
        pass
    return {}


def leer_red_social(url: str, plataforma: str, *, max_caracteres: int = 14000) -> dict[str, Any]:
    titulo = autor = descripcion = fecha = cuerpo = ""
    aviso_acceso = ""
    meta_extra: dict[str, str] = {}

    if plataforma == "tiktok":
        oe = _leer_oembed_tiktok(url)
        if oe:
            titulo = oe.get("titulo", "")
            autor = oe.get("autor", "")
            if oe.get("autor_url"):
                meta_extra["Perfil"] = oe["autor_url"]

    try:
        final_url, status, ct, raw = _http_fetch(url, timeout=12, max_bytes=1_800_000)
        if status < 400 and ("html" in ct or not ct):
            txt = _decodificar(raw, ct)
            p = _MetaYTextoParser()
            p.feed(txt)
            jld = p.extraer_jsonld()
            titulo = titulo or p.meta.get("og:title") or p.meta.get("twitter:title") or jld.get("titulo") or " ".join(p.title.split())
            descripcion = p.meta.get("og:description") or p.meta.get("description") or p.meta.get("twitter:description") or jld.get("descripcion") or ""
            autor = autor or jld.get("autor") or ""
            fecha = jld.get("fecha") or p.meta.get("article:published_time") or ""
            cuerpo_html = jld.get("cuerpo") or p.texto_principal()

            # TikTok rehydration JSON público si está presente sin reto
            if plataforma == "tiktok" and "__UNIVERSAL_DATA_FOR_REHYDRATION__" in txt:
                m_uni = re.search(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', txt, re.S)
                if m_uni:
                    try:
                        uni = json.loads(m_uni.group(1))
                        scope = uni.get("__DEFAULT_SCOPE__", {})
                        item = ((scope.get("webapp.video-detail") or {}).get("itemInfo") or {}).get("itemStruct") or {}
                        if isinstance(item, dict) and item:
                            descripcion = descripcion or str(item.get("desc") or "").strip()
                            if not autor and isinstance(item.get("author"), dict):
                                autor = str(item["author"].get("nickname") or item["author"].get("uniqueId") or "").strip()
                            stats = item.get("stats") or {}
                            if stats.get("playCount"):
                                meta_extra["Reproducciones"] = str(stats["playCount"])
                            if stats.get("diggCount"):
                                meta_extra["Me gusta"] = str(stats["diggCount"])
                    except Exception:
                        pass

            if _MURO_PATRONES.search((titulo + "\n" + descripcion + "\n" + cuerpo_html[:1200])):
                aviso_acceso = (
                    f"{plataforma.capitalize()} restringió el acceso público completo (pantalla de inicio de sesión o límite anti-bot). "
                    "No se burló ningún control; si necesitas ver el contenido interno completo, ábrelo en el navegador interno de Matick con tu sesión."
                )
                cuerpo = ""
            else:
                cuerpo = cuerpo_html[:4000]
            url = final_url
    except Exception as exc:
        aviso_acceso = f"No se pudo leer directamente el HTML público de {plataforma.capitalize()} ({str(exc)[:100]})."

    # Contexto web complementario (búsqueda pública sobre la publicación/enlace/autor) si hay muro o poco texto
    contexto_web = ""
    if aviso_acceso or (not descripcion and len(cuerpo) < 160):
        q_ctx = f'"{url}"' if len(url) < 110 else (f"{plataforma} {autor} {titulo}".strip() or url)
        try:
            res_ctx = buscar_web_multifuente(q_ctx, maximo=4, plataformas=["web"])
            if res_ctx.get("resultados"):
                contexto_web = "\n".join(
                    f"- {r['titulo']} ({r['dominio']}): {r['fragmento']}\n  {r['url']}"
                    for r in res_ctx["resultados"][:4]
                )
        except Exception:
            pass

    lineas = [
        f"Título: {titulo or '(sin título público)'}",
        f"Plataforma: {plataforma.capitalize()}",
        f"URL: {url}",
    ]
    if autor:
        lineas.append(f"Autor / Cuenta: {autor}")
    if fecha:
        lineas.append(f"Fecha: {fecha}")
    for k, v in meta_extra.items():
        lineas.append(f"{k}: {v}")

    secciones = ["\n".join(lineas)]
    if descripcion and not _MURO_PATRONES.search(descripcion):
        secciones.append("## Descripción / Metadatos públicos\n" + descripcion[:3000])
    if cuerpo and not _es_basura_o_muro(cuerpo, titulo):
        secciones.append("## Texto público extraído\n" + cuerpo[:5000])
    if contexto_web:
        secciones.append("## Contexto público encontrado en la web\n" + contexto_web)
    if aviso_acceso:
        secciones.append("## Aviso de acceso\n" + aviso_acceso)

    contenido = "\n\n".join(secciones)[:max_caracteres]
    texto_util = " ".join(x for x in (descripcion, cuerpo, contexto_web) if x and not _MURO_PATRONES.search(x)).strip()
    calidad_ok = len(texto_util) >= 120 and not _MURO_PATRONES.search(titulo or "")
    return {
        "ok": bool(titulo or texto_util),
        "calidad_rag": calidad_ok,
        "plataforma": plataforma,
        "url": url,
        "titulo": titulo or f"Publicación de {plataforma.capitalize()}",
        "autor": autor,
        "bloqueado_por_login": bool(aviso_acceso),
        "contenido": contenido,
    }


# ------------------------------------------------------------------ Lector inteligente universal
def leer_url_inteligente(
    url: str,
    *,
    max_caracteres: int = 15000,
    permitir_privado: bool = False,
    guardar_rag: bool = True,
    consulta: str = "",
    rag_kb=None,
) -> dict[str, Any]:
    url_val = validar_url(url, permitir_privado=permitir_privado)
    plat = detectar_plataforma(url_val)

    def _guardar(res: dict[str, Any], plataforma: str) -> dict[str, Any]:
        if guardar_rag and res.get("calidad_rag"):
            res["rag_guardado"] = guardar_en_rag_web(
                titulo=res["titulo"], url=res["url"], plataforma=plataforma,
                contenido=res["contenido"], consulta=consulta, rag_kb=rag_kb,
            )
        return res

    es_video = (plat == "youtube" and bool(extraer_youtube_id(url_val))) or bool(_VIDEO_RUTA.search(url_val))
    # Caso 0a: video de cualquier red -> motor rápido (yt-dlp + subtítulos, o Whisper CUDA si no hay).
    if es_video and not permitir_privado:
        rap = leer_video_rapido(url_val, max_caracteres=max_caracteres)
        if rap is not None and (rap.get("tiene_transcripcion") or rap.get("calidad_rag")):
            return _guardar(rap, rap["plataforma"])
    # Caso 0b: imagen directa -> EXIF (cámara/fecha/GPS) + OCR local.
    if _IMAGEN_EXT.search(urlparse(url_val).path) and not permitir_privado:
        rap = leer_foto_rapido(url_val)
        if rap is not None:
            return _guardar(rap, "imagen")

    # Caso 1: YouTube video (watch / shorts / youtu.be)
    if plat == "youtube" and extraer_youtube_id(url_val):
        res = leer_video_youtube(url_val, max_caracteres=max_caracteres)
        if guardar_rag and res.get("calidad_rag"):
            res["rag_guardado"] = guardar_en_rag_web(
                titulo=res["titulo"],
                url=res["url"],
                plataforma="youtube",
                contenido=res["contenido"],
                consulta=consulta,
                rag_kb=rag_kb,
            )
        return res

    # Caso 2: YouTube búsqueda (results?search_query=...)
    if plat == "youtube" and "youtube.com/results" in url_val.lower():
        _, st, ct, raw = _http_fetch(url_val, timeout=14, max_bytes=2_400_000, permitir_privado=permitir_privado)
        html_text = _decodificar(raw, ct)
        vids = extraer_videos_youtube_html(html_text, limite=10)
        cuerpo = formatear_videos_youtube(vids) if vids else "No se extrajeron videos de la página de resultados."
        return {
            "ok": bool(vids),
            "calidad_rag": False,
            "plataforma": "youtube",
            "url": url_val,
            "titulo": "Resultados de YouTube",
            "videos": vids,
            "contenido": f"[{url_val} | HTTP {st}]\n\n{cuerpo}"[:max_caracteres],
        }

    # Caso 3: Redes sociales (TikTok, Instagram, Facebook)
    if plat in ("tiktok", "instagram", "facebook"):
        res = leer_red_social(url_val, plat, max_caracteres=max_caracteres)
        if guardar_rag and res.get("calidad_rag"):
            res["rag_guardado"] = guardar_en_rag_web(
                titulo=res["titulo"],
                url=res["url"],
                plataforma=plat,
                contenido=res["contenido"],
                consulta=consulta,
                rag_kb=rag_kb,
            )
        return res

    # Caso 4: Página web general (Google/noticias/docs/blogs/Wikipedia/etc.)
    # Primero HTTP directo (≈0.3–1 s); si falla, es un muro o la página se arma con JavaScript,
    # se reintenta con Chromium real vía crawl4ai (sin burlar CAPTCHAs: si aparece uno, se descarta).
    pu_v = urlparse(url_val)
    envoltorio_gnews = (pu_v.hostname or "") == "news.google.com" and "/articles/" in pu_v.path and rapido_disponible()
    try:
        if envoltorio_gnews:   # el enlace de Google News redirige por JS: solo Chromium llega al artículo real
            raise RuntimeError("Enlace de Google News: se abre con Chromium para llegar al artículo.")
        res_d = _leer_web_directo(url_val, max_caracteres=max_caracteres, permitir_privado=permitir_privado, plat=plat)
        error_d = ""
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, PermissionError):
            raise
        res_d, error_d = None, str(exc)
    if (res_d is None or not res_d.get("calidad_rag")) and not permitir_privado:
        if res_d is not None and res_d.get("es_imagen"):
            rap = leer_foto_rapido(url_val)
            if rap is not None:
                return _guardar(rap, "imagen")
        paginas = leer_web_rapido([url_val], consulta, max_caracteres=max_caracteres)
        if paginas:
            pg = paginas[0]
            md = str(pg.get("markdown") or "")
            tit = str(pg.get("titulo") or "")
            if not _es_basura_o_muro(md, tit):
                cab = [f"[{pg.get('url') or url_val} | HTTP {pg.get('status') or 200} | renderizado con Chromium (crawl4ai)]"]
                if tit:
                    cab.append(f"Título: {tit}")
                if pg.get("descripcion"):
                    cab.append(f"Resumen: {str(pg['descripcion'])[:500]}")
                contenido_r = "\n".join(cab) + "\n\n" + md
                return _guardar({
                    "ok": True, "calidad_rag": True, "plataforma": plat, "url": pg.get("url") or url_val,
                    "titulo": tit or urlparse(url_val).hostname or url_val, "motor": "rapido:crawl4ai",
                    "contenido": contenido_r[:max_caracteres],
                }, plat)
    if res_d is None:
        raise RuntimeError(error_d or f"No se pudo leer {url_val}")
    res_d.pop("es_imagen", None)
    if guardar_rag and res_d.get("calidad_rag"):
        res_d["rag_guardado"] = guardar_en_rag_web(
            titulo=res_d["titulo"], url=res_d["url"], plataforma=plat,
            contenido=res_d.pop("_contenido_rag", res_d["contenido"])[:12000], consulta=consulta, rag_kb=rag_kb,
        )
    res_d.pop("_contenido_rag", None)
    return res_d


def _leer_web_directo(url_val: str, *, max_caracteres: int, permitir_privado: bool, plat: str) -> dict[str, Any]:
    final_url, status, ct, raw = _http_fetch(url_val, timeout=16, max_bytes=2_600_000, permitir_privado=permitir_privado)
    if status >= 400:
        raise RuntimeError(f"HTTP {status} al leer {final_url}")
    if not (ct.startswith("text/") or "json" in ct or "xml" in ct or "javascript" in ct or not ct):
        return {
            "ok": False,
            "calidad_rag": False,
            "es_imagen": ct.startswith("image/"),
            "plataforma": plat,
            "url": final_url,
            "titulo": "",
            "contenido": f"[{final_url} | HTTP {status} | {ct}] Contenido binario no textual ({len(raw)} bytes).",
        }
    txt = _decodificar(raw, ct)
    titulo = descripcion = autor = fecha = ""
    if "html" in ct or (not ct and "<html" in txt[:2000].lower()):
        p = _MetaYTextoParser()
        p.feed(txt)
        jld = p.extraer_jsonld()
        titulo = jld.get("titulo") or p.meta.get("og:title") or " ".join(p.title.split())
        descripcion = jld.get("descripcion") or p.meta.get("og:description") or p.meta.get("description") or ""
        autor = jld.get("autor") or p.meta.get("author") or ""
        fecha = jld.get("fecha") or p.meta.get("article:published_time") or ""
        cuerpo = jld.get("cuerpo") if len(jld.get("cuerpo") or "") >= 350 else p.texto_principal()
    else:
        cuerpo = txt

    cab = [f"[{final_url} | HTTP {status} | {ct or 'sin tipo'}]"]
    if titulo:
        cab.append(f"Título: {titulo}")
    if autor:
        cab.append(f"Autor: {autor}")
    if fecha:
        cab.append(f"Fecha: {fecha}")
    if descripcion and descripcion[:120] not in cuerpo[:400]:
        cab.append(f"Resumen: {descripcion[:500]}")
    contenido_full = "\n".join(cab) + "\n\n" + cuerpo
    calidad_ok = not _es_basura_o_muro(cuerpo, titulo)
    return {
        "ok": True,
        "calidad_rag": calidad_ok,
        "plataforma": plat,
        "url": final_url,
        "titulo": titulo or urlparse(final_url).hostname or final_url,
        "contenido": contenido_full[:max_caracteres],
        "_contenido_rag": contenido_full[:12000],
    }


# ------------------------------------------------------------------ Buscadores multi-fuente
class _DDGParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.res: list[dict[str, str]] = []
        self._mode: str | None = None
        self._buf: list[str] = []
        self._cur: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        at = dict(attrs)
        cls = at.get("class") or ""
        if tag == "a" and ("result__a" in cls or "result-link" in cls) and at.get("href"):
            href = at["href"]
            if href.startswith("//"):
                href = "https:" + href
            qs = parse_qs(urlparse(href).query)
            real = qs["uddg"][0] if "uddg" in qs else href
            self._cur = {"titulo": "", "url": real, "fragmento": "", "motor": "duckduckgo"}
            self.res.append(self._cur)
            self._mode, self._buf = "t", []
        elif ("result__snippet" in cls or "result-snippet" in cls) and tag in ("a", "td", "div", "span"):
            self._mode, self._buf = "s", []

    def handle_data(self, data: str) -> None:
        if self._mode:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._mode == "t" and tag == "a" and self._cur is not None:
            self._cur["titulo"] = " ".join("".join(self._buf).split())
            self._mode = None
        elif self._mode == "s" and tag in ("a", "td", "div", "span"):
            if self._cur is not None:
                self._cur["fragmento"] = " ".join("".join(self._buf).split())
            self._mode = None


class _BingParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.res: list[dict[str, str]] = []
        self._cur: dict[str, str] | None = None
        self._in_algo = False
        self._h2 = False
        self._mode: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        at = dict(attrs)
        if tag == "li" and "b_algo" in (at.get("class") or ""):
            self._in_algo = True
            self._cur = {"titulo": "", "url": "", "fragmento": "", "motor": "bing"}
            self.res.append(self._cur)
        elif tag == "h2":
            self._h2 = True
        elif self._in_algo and tag == "a" and self._h2 and self._mode is None and self._cur and not self._cur["url"] and (at.get("href") or "").startswith("http"):
            href = at["href"] or ""
            u = parse_qs(urlparse(href).query).get("u", [""])[0]
            if u.startswith("a1"):
                try:
                    b = u[2:]
                    href = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode("utf-8")
                except Exception:
                    pass
            self._cur["url"] = href
            self._mode, self._buf = "t", []
        elif self._in_algo and tag == "p" and self._cur and not self._cur["fragmento"] and self._mode is None:
            self._mode, self._buf = "s", []

    def handle_data(self, data: str) -> None:
        if self._mode:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2":
            self._h2 = False
        if self._mode == "t" and tag == "a" and self._cur is not None:
            self._cur["titulo"] = " ".join("".join(self._buf).split())
            self._mode = None
        elif self._mode == "s" and tag == "p" and self._cur is not None:
            self._cur["fragmento"] = " ".join("".join(self._buf).split())
            self._mode = None


def _buscar_ddg(q: str, region: str = "mx-es") -> list[dict[str, str]]:
    hdr = {"User-Agent": UA_BROWSER, "Accept-Language": "es-MX,es;q=0.9,en;q=0.8", "Referer": "https://duckduckgo.com/"}
    params = {"q": q}
    if region:
        params["kl"] = region
    for endpoint in ("https://html.duckduckgo.com/html/", "https://lite.duckduckgo.com/lite/"):
        try:
            _, st, _, raw = _http_fetch(endpoint, headers=hdr, params=params, timeout=10, max_bytes=1_500_000)
            if st != 200:
                continue
            pr = _DDGParser()
            pr.feed(raw.decode("utf-8", errors="replace"))
            if pr.res:
                return pr.res
        except Exception:
            continue
    return []


def _buscar_bing(q: str) -> list[dict[str, str]]:
    try:
        _, st, _, raw = _http_fetch("https://www.bing.com/search", params={"q": q, "setlang": "es-MX"}, timeout=10, max_bytes=1_600_000)
        if st != 200:
            return []
        pr = _BingParser()
        pr.feed(raw.decode("utf-8", errors="replace"))
        return [r for r in pr.res if r.get("url")]
    except Exception:
        return []


def _buscar_google_news_rss(q: str, limite: int = 6) -> list[dict[str, str]]:
    """Noticias e índice reciente de Google News RSS en español de México."""
    url = f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=es-419&gl=MX&ceid=MX:es-419"
    try:
        _, st, _, raw = _http_fetch(url, headers={"User-Agent": UA_BOT_CLEAN}, timeout=10, max_bytes=1_000_000)
        if st != 200:
            return []
        root = ElementTree.fromstring(raw)
        salida: list[dict[str, str]] = []
        for item in root.findall(".//item")[:limite]:
            tit = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            src = (item.findtext("source") or "").strip()
            if tit and link:
                frag = f"Fuente: {src}" + (f" · {pub}" if pub else "")
                salida.append({"titulo": tit, "url": link, "fragmento": frag.strip(" ·"), "motor": "google-news"})
        return salida
    except Exception:
        return []


def _buscar_wikipedia(q: str, limite: int = 3) -> list[dict[str, str]]:
    """Búsqueda y extracto enciclopédico rápido en Wikipedia en español."""
    salida: list[dict[str, str]] = []
    for lang in ("es", "en"):
        try:
            params = {
                "action": "query",
                "list": "search",
                "srsearch": q,
                "srlimit": str(limite),
                "format": "json",
                "utf8": "1",
            }
            _, st, _, raw = _http_fetch(f"https://{lang}.wikipedia.org/w/api.php", headers={"User-Agent": UA_BOT_CLEAN}, params=params, timeout=8, max_bytes=400_000)
            if st != 200:
                continue
            data = json.loads(raw.decode("utf-8", errors="replace"))
            for item in (data.get("query") or {}).get("search") or []:
                tit = str(item.get("title") or "").strip()
                snip = re.sub(r"<[^>]+>", "", _html.unescape(str(item.get("snippet") or ""))).strip()
                if tit:
                    url = f"https://{lang}.wikipedia.org/wiki/{quote(tit.replace(' ', '_'))}"
                    salida.append({"titulo": f"{tit} (Wikipedia {lang.upper()})", "url": url, "fragmento": snip, "motor": f"wikipedia-{lang}"})
            if salida:
                break
        except Exception:
            continue
    return salida


def _yt_txt(campo: Any) -> str:
    if not isinstance(campo, dict):
        return ""
    if campo.get("simpleText"):
        return str(campo["simpleText"]).strip()
    return "".join(str(r.get("text") or "") for r in (campo.get("runs") or []) if isinstance(r, dict)).strip()


def extraer_videos_youtube_html(html_text: str, limite: int = 8) -> list[dict[str, Any]]:
    videos: list[dict[str, Any]] = []
    vistos: set[str] = set()
    data = _extraer_json_embebido(html_text, r"(?:var\s+ytInitialData\s*=|\"ytInitialData\"\s*:)\s*(\{)")
    if data:
        pila: list[Any] = [data]
        nodos = 0
        while pila and len(videos) < limite and nodos < 8000:
            actual = pila.pop()
            nodos += 1
            if isinstance(actual, dict):
                vr = actual.get("videoRenderer")
                if isinstance(vr, dict) and vr.get("videoId"):
                    vid = str(vr["videoId"]).strip()
                    if re.fullmatch(r"[\w-]{11}", vid) and vid not in vistos:
                        vistos.add(vid)
                        dur = _yt_txt(vr.get("lengthText"))
                        vistas = _yt_txt(vr.get("viewCountText"))
                        videos.append({
                            "id": vid,
                            "url": f"https://www.youtube.com/watch?v={vid}",
                            "titulo": _yt_txt(vr.get("title")),
                            "canal": _yt_txt(vr.get("ownerText") or vr.get("longBylineText")),
                            "duracion": dur or "N/D",
                            "vistas": vistas or "N/D",
                            "fecha": _yt_txt(vr.get("publishedTimeText")),
                            "motor": "youtube",
                        })
                for val in reversed(list(actual.values())):
                    if isinstance(val, (dict, list)):
                        pila.append(val)
            elif isinstance(actual, list):
                for item in reversed(actual):
                    if isinstance(item, (dict, list)):
                        pila.append(item)
    return videos


def formatear_videos_youtube(videos: list[dict[str, Any]]) -> str:
    if not videos:
        return ""
    lineas = ["Videos encontrados en YouTube:"]
    for i, v in enumerate(videos, 1):
        meta = [p for p in (
            f"Canal: {v['canal']}" if v.get("canal") else "",
            f"Duración: {v['duracion']}" if v.get("duracion") else "",
            f"Vistas: {v['vistas']}" if v.get("vistas") else "",
            f"Fecha: {v['fecha']}" if v.get("fecha") else "",
        ) if p]
        lineas.append(f"{i}. {v.get('titulo') or '(sin título)'}" + (f" ({' | '.join(meta)})" if meta else "") + f"\n   {v['url']}")
    return "\n".join(lineas)


def _buscar_youtube_directo(q: str, limite: int = 6) -> list[dict[str, str]]:
    url = "https://www.youtube.com/results?search_query=" + quote_plus(q)
    try:
        _, st, _, raw = _http_fetch(url, timeout=12, max_bytes=2_000_000)
        if st != 200:
            return []
        vids = extraer_videos_youtube_html(raw.decode("utf-8", errors="replace"), limite=limite)
        salida: list[dict[str, str]] = []
        for v in vids:
            meta = " | ".join(p for p in (v.get("canal"), v.get("duracion"), v.get("vistas"), v.get("fecha")) if p)
            salida.append({
                "titulo": v.get("titulo") or "(video de YouTube)",
                "url": v["url"],
                "fragmento": f"[YouTube] {meta}".strip(),
                "motor": "youtube",
            })
        return salida
    except Exception:
        return []


_DOMINIOS_FIABLES = (
    "wikipedia.org", ".gob.mx", ".gov", ".edu", ".unam.mx", "who.int", "un.org", "reuters.com", "apnews.com",
    "bbc.com", "elpais.com", "eluniversal.com.mx", "milenio.com", "proceso.com.mx", "nature.com", "arxiv.org",
    "github.com", "stackoverflow.com", "learn.microsoft.com", "developer.mozilla.org", "python.org", "nvidia.com",
)
_DOMINIOS_BAJA = ("pinterest.", "quora.com", "scribd.com", "slideshare.net", "brainly.", "coursehero.com")


def _clave_url(u: str) -> str:
    pu = urlparse(u)
    host = (pu.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    return host + pu.path.rstrip("/") + ("?" + pu.query if pu.query and "youtube" in host else "")


def _filtrar_relevancia(resultados: list[dict[str, str]], consulta: str) -> list[dict[str, str]]:
    """Quita resultados sin ningún término de la consulta; si casi ninguno coincide, el motor devolvió basura."""
    q = set(_tokens_consulta(consulta))
    if len(q) < 2 or not resultados:
        return resultados
    buenos = [r for r in resultados if q & set(_tokens(f"{r.get('titulo', '')} {r.get('fragmento', '')} {r.get('url', '')}"))]
    if len(buenos) < max(1, len(resultados) // 3):
        return []
    return buenos


def _priorizar_diversidad(resultados: list[dict[str, str]], maximo: int, consulta: str = "") -> list[dict[str, str]]:
    """Deduplica, puntúa (coincidencia entre buscadores + relevancia + fiabilidad) y diversifica dominios."""
    q = _tokens_consulta(consulta)
    por_clave: dict[str, dict[str, Any]] = {}
    orden = 0
    for item in resultados:
        u = str(item.get("url") or "").strip()
        if _es_anuncio_o_basura_url(u):
            continue
        clave = _clave_url(u)
        motor = str(item.get("motor") or "web")
        if clave in por_clave:
            r = por_clave[clave]
            r["_motores"].add(motor.split("-")[0])
            if len(str(item.get("fragmento") or "")) > len(r["fragmento"]):
                r["fragmento"] = str(item.get("fragmento") or "").strip()
            continue
        dom = (urlparse(u).hostname or "").lower().removeprefix("www.")
        por_clave[clave] = {
            "titulo": str(item.get("titulo") or dom or u).strip(),
            "url": u,
            "fragmento": str(item.get("fragmento") or "").strip(),
            "dominio": dom,
            "motor": motor,
            "_motores": {motor.split("-")[0]},
            "_orden": orden,
        }
        orden += 1
    limpios: list[dict[str, Any]] = list(por_clave.values())
    temporal = bool(re.search(r"(?i)\b(hoy|ahora|actual\w*|[uú]ltim[oa]s?|reciente\w*|esta semana|today|latest|now)\b", consulta or ""))
    hoy_txt = time.strftime("%d de %B de %Y")
    for r in limpios:
        s = 1.0 * (len(r["_motores"]) - 1)                       # aparece en varios buscadores
        if temporal:
            frag = r["fragmento"][:60].lower()
            if re.search(r"hace \d+ (minutos?|horas?)|\d+ (hours?|minutes?) ago", frag) or hoy_txt.lower() in frag:
                s += 0.9
            elif re.search(r"hace (\d+|un) d[ií]as?|\d+ days? ago|yesterday|ayer", frag):
                s += 0.4
        if q:
            t_tit = set(_tokens(r["titulo"]))
            t_frag = set(_tokens(r["fragmento"]))
            s += 1.6 * sum(1 for t in q if t in t_tit) / len(q)
            s += 0.8 * sum(1 for t in q if t in t_frag) / len(q)
        if any(r["dominio"] == d.lstrip(".") or r["dominio"].endswith(d if d.startswith(".") else "." + d) for d in _DOMINIOS_FIABLES):
            s += 0.5
        if any(b in r["dominio"] for b in _DOMINIOS_BAJA):
            s -= 0.8
        s -= 0.02 * r["_orden"]                                  # respeta un poco el orden de los buscadores
        r["_score"] = s
    limpios.sort(key=lambda r: -r["_score"])
    for r in limpios:
        if len(r["_motores"]) > 1:
            r["motor"] = "+".join(sorted(r["_motores"]))
        for k in ("_motores", "_orden", "_score"):
            r.pop(k, None)
    primarios: list[dict[str, str]] = []
    secundarios: list[dict[str, str]] = []
    doms_vistos: set[str] = set()
    for r in limpios:
        if r["dominio"] and r["dominio"] not in doms_vistos:
            doms_vistos.add(r["dominio"])
            primarios.append(r)
        else:
            secundarios.append(r)
    return (primarios + secundarios)[:maximo]


def _normalizar_plataformas(plataformas: Any, consulta: str) -> list[str]:
    q_low = (consulta or "").lower()
    if isinstance(plataformas, str):
        lista = [p.strip().lower() for p in re.split(r"[,;\s]+", plataformas) if p.strip()]
    elif isinstance(plataformas, (list, tuple, set)):
        lista = [str(p).strip().lower() for p in plataformas if str(p).strip()]
    else:
        lista = []
    if not lista or "todas" in lista or "auto" in lista:
        elegidas = ["web", "google", "wikipedia"]
        if re.search(r"\b(noticia\w*|hoy|ultimo|ultima|reciente|actualidad|2025|2026)\b", q_low):
            elegidas.append("noticias")
        if re.search(r"\b(video\w*|youtube|tutorial\w*|curso|review|resena|reseña|como\s+hacer)\b", q_low):
            elegidas.append("youtube")
        if "tiktok" in q_low or "tik tok" in q_low:
            elegidas.append("tiktok")
        if "instagram" in q_low or "reel" in q_low:
            elegidas.append("instagram")
        if "facebook" in q_low or "fb" in q_low:
            elegidas.append("facebook")
        if "todas" in lista:
            for extra in ("noticias", "youtube", "tiktok", "instagram", "facebook"):
                if extra not in elegidas:
                    elegidas.append(extra)
        return elegidas
    return list(dict.fromkeys(lista))


def buscar_web_multifuente(
    consulta: str,
    *,
    maximo: int = 10,
    region: str = "mx-es",
    plataformas: list[str] | str | None = None,
    comparar: bool = False,
    guardar_rag: bool = False,
    rag_kb=None,
    lecturas_max: int = 3,
) -> dict[str, Any]:
    q = str(consulta or "").strip()
    lecturas_max = max(1, min(int(lecturas_max or 3), 12))
    if not q:
        raise ValueError("Falta 'consulta'.")
    maximo = max(1, min(int(maximo or 10), 30))
    plats = _normalizar_plataformas(plataformas, q)

    tareas: list[tuple[str, Any]] = []
    usar_rapido = rapido_disponible()
    q_corta = " ".join(_tokens_consulta(q)[:7]) or q   # para APIs que no entienden preguntas largas
    if any(p in plats for p in ("web", "google")):
        if usar_rapido:
            # Brave en Chromium real + ddgs (Bing/Yahoo con huella de navegador): DDG/Bing por urllib hoy
            # devuelven desafíos anti-bot o resultados basura a clientes automatizados.
            tareas.append(("rapido", lambda: ((llamar_rapido("buscar", consulta=q, region=region, maximo=maximo, timeout=20) or {}).get("resultados") or [])))
        else:
            tareas.append(("ddg", lambda: _buscar_ddg(q, region=region)))
            tareas.append(("bing", lambda: _buscar_bing(q)))
    if any(p in plats for p in ("noticias", "google")):
        tareas.append(("google-news", lambda: _buscar_google_news_rss(q_corta, limite=5)))
    if "wikipedia" in plats:
        tareas.append(("wikipedia", lambda: _buscar_wikipedia(q_corta, limite=3)))
    if "youtube" in plats:
        tareas.append(("youtube", lambda: _buscar_youtube_directo(q, limite=6)))
    _DOM_RED = {
        "tiktok": ("tiktok.com",),
        "instagram": ("instagram.com",),
        "facebook": ("facebook.com", "fb.watch", "fb.com"),
        "reddit": ("reddit.com",),
    }
    def _filtrar_dom(items: list[dict[str, str]], doms: tuple[str, ...]) -> list[dict[str, str]]:
        filtrados = []
        for it in items:
            h = (urlparse(it.get("url") or "").hostname or "").lower().removeprefix("www.").removeprefix("m.")
            if any(h == d or h.endswith("." + d) for d in doms):
                filtrados.append(it)
        return filtrados

    for red in ("tiktok", "instagram", "facebook", "reddit"):
        if red in plats:
            q_limpia = re.sub(r'(?i)\b(tiktok|instagram|facebook|reddit)\b', '', q).strip() or q
            q_red = f"{_PLATAFORMA_SITE[red]} {q_limpia}"
            doms_r = _DOM_RED[red]
            tareas.append((red + "-ddg", lambda qr=q_red, dr=doms_r: _filtrar_dom(_buscar_ddg(qr, region=region), dr)))
            tareas.append((red + "-bing", lambda qr=q_red, dr=doms_r: _filtrar_dom(_buscar_bing(qr), dr)))

    acumulados: list[dict[str, str]] = []
    motores_ok: list[str] = []
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(tareas)))) as pool:
        futs = {pool.submit(fn): nombre for nombre, fn in tareas}
        for fut in as_completed(futs):
            nombre = futs[fut]
            try:
                res_m = _filtrar_relevancia(fut.result() or [], q)
                if res_m:
                    motores_ok.extend(sorted({str(r.get("motor") or nombre).split("-")[0] for r in res_m}) if nombre == "rapido" else [nombre])
                    acumulados.extend(res_m)
            except Exception:
                continue
    if usar_rapido and not any(m in motores_ok for m in ("brave", "ddgs")) and any(p in plats for p in ("web", "google")):
        for nombre, fn in (("ddg", lambda: _buscar_ddg(q, region=region)), ("bing", lambda: _buscar_bing(q))):
            res_m = _filtrar_relevancia(fn(), q)
            if res_m:
                motores_ok.append(nombre)
                acumulados.extend(res_m)

    finales = _priorizar_diversidad(acumulados, maximo, consulta=q)
    lecturas: list[dict[str, Any]] = []
    if comparar and finales:
        # Lee fuentes de DOMINIOS DISTINTOS en tandas hasta juntar `lecturas_max` lecturas útiles o agotar los
        # candidatos (2026-11-22: antes leía 5 candidatos y se quedaba con 3 aunque varios fallaran o fueran muros).
        dominios_leidos: set[str] = set()
        pendientes = []
        for r in finales:
            dom = (urlparse(r.get("url") or "").hostname or "").lower().removeprefix("www.")
            if dom and dom not in dominios_leidos:
                dominios_leidos.add(dom)
                pendientes.append(r)
        while pendientes and len(lecturas) < lecturas_max:
            cupo = max(3, lecturas_max - len(lecturas) + 2)   # un poco más de lo que falta: algunas páginas fallan
            tanda, pendientes = pendientes[:cupo], pendientes[cupo:]
            with ThreadPoolExecutor(max_workers=min(6, len(tanda))) as pool:
                futs_l = {
                    pool.submit(
                        leer_url_inteligente,
                        r["url"],
                        max_caracteres=16000,   # se lee completa y luego se eligen los pasajes relevantes
                        guardar_rag=guardar_rag,
                        consulta=q,
                        rag_kb=rag_kb,
                    ): r["url"]
                    for r in tanda
                }
                for fut in as_completed(futs_l):
                    try:
                        l_res = fut.result()
                        if l_res.get("ok") and l_res.get("contenido") and not _es_basura_o_muro(l_res["contenido"], l_res.get("titulo", "")):
                            l_res["_url_origen"] = futs_l[fut]
                            lecturas.append(l_res)
                    except Exception:
                        continue
        # Orden del ranking (no el de llegada) y número de cita igual al del listado.
        idx_url = {r["url"]: i for i, r in enumerate(finales, 1)}
        for lec in lecturas:
            lec["_n"] = idx_url.get(lec.pop("_url_origen", ""), idx_url.get(lec.get("url", ""), 99))
        lecturas.sort(key=lambda l: l["_n"])
        lecturas = lecturas[:lecturas_max]

    # Formateo legible para el modelo
    if not finales:
        texto = f"Sin resultados verificables para «{q}» en {', '.join(plats)}."
    else:
        lineas = [f"Búsqueda multi-fuente para «{q}» (fuentes consultadas: {', '.join(sorted(set(motores_ok))) or 'ninguna'}):"]
        for i, r in enumerate(finales, 1):
            lineas.append(f"{i}. {r['titulo']} [{r['dominio']} · {r['motor']}]\n   {r['url']}\n   {r['fragmento']}")
        if lecturas:
            lineas.append("\n=== LECTURA PROFUNDA: PASAJES RELEVANTES DE CADA FUENTE ===")
            por_fuente = max(2200, min(4200, 16000 // max(1, len(lecturas))))
            for lec in lecturas:
                extra_rag = f" [Guardado en RAG: {lec['rag_guardado']}]" if lec.get("rag_guardado") else ""
                motor = f" · {lec['motor']}" if lec.get("motor") else ""
                cuerpo_l = pasajes_relevantes(lec["contenido"], q, por_fuente)
                lineas.append(f"\n--- [{lec['_n']}] {lec.get('titulo') or ''} ({lec.get('plataforma', 'web')}{motor}){extra_rag} ---\n{cuerpo_l}")
            lineas.append(
                "\nINSTRUCCIONES DE USO: responde con base en estas fuentes, cita cada dato con su número [n], "
                "contrasta si las fuentes discrepan, indica fechas cuando importen y di claramente si algo no aparece en ellas."
            )
        texto = "\n\n".join(lineas)

    rag_resumen = ""
    if guardar_rag and finales and not lecturas:
        cuerpo_ficha = "\n".join(f"- **{r['titulo']}** ({r['dominio']}): {r['fragmento']} — {r['url']}" for r in finales[:8])
        rag_resumen = guardar_en_rag_web(
            titulo=f"Investigación: {q}",
            url=f"search://{hashlib.sha256(q.casefold().encode('utf-8')).hexdigest()[:16]}",
            plataforma="busqueda",
            contenido=f"# Investigación web: {q}\n\n{cuerpo_ficha}",
            consulta=q,
            rag_kb=rag_kb,
        )

    return {
        "ok": bool(finales),
        "consulta": q,
        "plataformas": plats,
        "motores_ok": sorted(set(motores_ok)),
        "resultados": finales,
        "lecturas": lecturas,
        "rag_guardado": rag_resumen,
        "texto": texto,
    }


# ------------------------------------------------------------------ Auto-guardado limpio en RAG
def _slug(texto: str, max_len: int = 48) -> str:
    norm = unicodedata.normalize("NFKD", str(texto or "").casefold())
    ascii_s = "".join(c for c in norm if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", ascii_s).strip("-")
    return (s[:max_len].strip("-") or "nota")


def guardar_en_rag_web(
    *,
    titulo: str,
    url: str,
    plataforma: str,
    contenido: str,
    consulta: str = "",
    rag_kb=None,
    root: Path | None = None,
) -> str:
    """Guarda conocimiento web/video verificado (sin basura) en RAGs/colecciones/web_conocimiento/documentos."""
    texto_limpio = _sanitizar_texto(str(contenido or "").strip())
    if len(texto_limpio) < 140 or _es_basura_o_muro(texto_limpio, titulo):
        return ""
    if rag_kb is not None and hasattr(rag_kb, "guardar_conocimiento_web"):
        try:
            return str(rag_kb.guardar_conocimiento_web(
                titulo=titulo,
                url=url,
                plataforma=plataforma,
                contenido=texto_limpio,
                consulta=consulta,
            ) or "")
        except Exception:
            pass
    base_root = (root or _proyecto_root()).resolve()
    carpeta = base_root / "RAGs" / "colecciones" / "web_conocimiento" / "documentos"
    carpeta.mkdir(parents=True, exist_ok=True)
    url_norm = str(url or "").strip().split("#", 1)[0].rstrip("/")
    digest = hashlib.sha256(url_norm.casefold().encode("utf-8")).hexdigest()[:10]
    plat_slug = _slug(plataforma or "web", 16)
    tit_slug = _slug(titulo or consulta or "web", 44)
    archivo = carpeta / f"{plat_slug}-{tit_slug}-{digest}.md"
    fecha = time.strftime("%Y-%m-%d %H:%M")
    cuerpo = (
        f"# {_sanitizar_texto(titulo or 'Conocimiento web')}\n\n"
        f"- **Fuente / URL:** {url_norm}\n"
        f"- **Plataforma:** {plataforma or 'web'}\n"
        f"- **Fecha de captura:** {fecha}\n"
        + (f"- **Consulta origen:** {_sanitizar_texto(consulta)}\n" if consulta else "")
        + "\n---\n\n"
        + texto_limpio[:14000]
        + "\n"
    )
    tmp = archivo.with_suffix(".tmp")
    tmp.write_text(cuerpo, encoding="utf-8")
    os.replace(tmp, archivo)
    if rag_kb is not None and hasattr(rag_kb, "refresh_if_changed"):
        try:
            rag_kb.refresh_if_changed(collection_ids=("web_conocimiento",))
        except Exception:
            pass
    return archivo.relative_to(base_root).as_posix()


def investigar_web_y_videos(
    *,
    consulta: str = "",
    url: str = "",
    plataformas: list[str] | str | None = None,
    max_fuentes: int = 4,
    guardar_rag: bool = True,
    rag_kb=None,
) -> str:
    """Investigación profunda estilo Gemini/Google: lee URL o busca en múltiples plataformas + videos y guarda en RAG."""
    u = str(url or "").strip()
    q = str(consulta or "").strip()
    if u:
        lec = leer_url_inteligente(u, max_caracteres=16000, guardar_rag=guardar_rag, consulta=q, rag_kb=rag_kb)
        pie = f"\n\n[Guardado automáticamente en RAG local: {lec['rag_guardado']}]" if lec.get("rag_guardado") else ""
        return lec.get("contenido", "") + pie
    if not q:
        raise ValueError("Indica 'consulta' o 'url' para investigar.")
    fuentes = max(5, min(int(max_fuentes or 5), 10))   # mínimo 5 lecturas de dominios distintos (antes 3)
    res = buscar_web_multifuente(
        q,
        maximo=max(12, min(fuentes * 3, 30)),
        plataformas=plataformas or "auto",
        comparar=True,
        guardar_rag=guardar_rag,
        rag_kb=rag_kb,
        lecturas_max=fuentes,
    )
    pie = f"\n\n[Resumen guardado automáticamente en RAG local: {res['rag_guardado']}]" if res.get("rag_guardado") else ""
    return res["texto"] + pie
