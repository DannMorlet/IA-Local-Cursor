"""Búsqueda, fichas técnicas y descarga de modelos GGUF desde Hugging Face.

Todo se guarda dentro de la carpeta ``modelos/descargas`` de esta copia de
Matick Studio LM. Solo se aceptan archivos ``.gguf`` de repositorios públicos
de huggingface.co; el nombre de repositorio y la ruta del archivo se validan
antes de construir cualquier URL o ruta de disco.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

HF_BASE = "https://huggingface.co"
USER_AGENT = "MatickStudioLM-Modelos/2.0"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._()+=\[\] -]{0,200}$")
MAX_JSON = 4 * 1024 * 1024
MAX_README = 96 * 1024
CHUNK = 4 * 1024 * 1024
BUFFER_NVME = 16 * 1024 * 1024
HILOS_DESCARGA = 8
MIN_PARALELO = 32 * 1024 * 1024
MARGEN_DISCO = 512 * 1024 * 1024
MAX_ACTIVAS = 3

AUTORES_VERIFICADOS = {
    "google", "Qwen", "meta-llama", "nvidia", "deepseek-ai", "LiquidAI",
    "unsloth", "bartowski", "ggml-org", "mradermacher", "MaziyarPanahi",
    "mistralai", "microsoft", "danymorlet",
}

RECOMENDADOS_EQUIPO: list[dict] = [
    {
        "repo": "unsloth/Qwen3.5-4B-GGUF",
        "titulo": "Qwen3.5 4B",
        "resumen": "Equilibrio ideal para RTX 5060 (8 GB VRAM): chat, visión multimodal, herramientas y razonamiento.",
        "familia": "qwen",
        "parametros": "4.2B",
        "arquitectura": "qwen35",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "google/gemma-4-E4B-it-qat-q4_0-gguf",
        "titulo": "Gemma 4 E4B QAT",
        "resumen": "Gemma 4 E4B optimizado con Quantization-Aware Training de Google, visión y audio.",
        "familia": "google",
        "parametros": "7.5B",
        "arquitectura": "gemma4",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/gemma-4-E4B-it-GGUF",
        "titulo": "Gemma 4 E4B",
        "resumen": "Versión multimodal eficiente de Gemma 4 con soporte de visión y uso de herramientas.",
        "familia": "google",
        "parametros": "7.5B",
        "arquitectura": "gemma4",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/Qwen3.5-9B-GGUF",
        "titulo": "Qwen3.5 9B",
        "resumen": "Mayor capacidad de código, visión y razonamiento; funciona rápido con Q4_K_M en GPU.",
        "familia": "qwen",
        "parametros": "9.0B",
        "arquitectura": "qwen35",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/gemma-4-12B-it-GGUF",
        "titulo": "Gemma 4 12B",
        "resumen": "Modelo multimodal unificado Gemma 4 12B con razonamiento y visión de alta calidad.",
        "familia": "google",
        "parametros": "11.9B",
        "arquitectura": "gemma4",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/DeepSeek-R1-0528-Qwen3-8B-GGUF",
        "titulo": "DeepSeek R1 0528 · Qwen3 8B",
        "resumen": "Destilado de razonamiento profundo y programación en formato ligero de 8B.",
        "familia": "deepseek",
        "parametros": "8.2B",
        "arquitectura": "qwen3",
        "vision": False,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "LiquidAI/LFM2-24B-A2B-GGUF",
        "titulo": "LFM2 24B A2B",
        "resumen": "Arquitectura híbrida MoE de Liquid AI con 2B activos para alta velocidad en PC.",
        "familia": "liquid",
        "parametros": "23.8B",
        "arquitectura": "lfm2moe",
        "vision": False,
        "herramientas": True,
        "razonamiento": False,
    },
    {
        "repo": "bartowski/Qwen2.5-Coder-14B-Instruct-GGUF",
        "titulo": "Qwen2.5 Coder 14B",
        "resumen": "Especializado en generación, revisión y refactorización de código.",
        "familia": "qwen",
        "parametros": "14.8B",
        "arquitectura": "qwen2",
        "vision": False,
        "herramientas": True,
        "razonamiento": False,
    },
    {
        "repo": "meta-models/Muse-Glimmer-30B-GGUF",
        "titulo": "Muse Glimmer 30B",
        "resumen": "Modelo de 30B multimodal (con soporte de borrador DFlash y visión) para carga mixta GPU+RAM.",
        "familia": "meta",
        "parametros": "27.9B",
        "arquitectura": "muse-glimmer",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/gemma-4-26B-A4B-it-GGUF",
        "titulo": "Gemma 4 26B A4B",
        "resumen": "Mixture-of-Experts de Google (26B totales, ~4B activos) multimodal para equipos con 32 GB RAM.",
        "familia": "google",
        "parametros": "25.2B",
        "arquitectura": "gemma4",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/Qwen3.5-35B-A3B-GGUF",
        "titulo": "Qwen3.5 35B A3B",
        "resumen": "MoE avanzado con solo 3B activos por token, visión, herramientas y razonamiento.",
        "familia": "qwen",
        "parametros": "34.7B",
        "arquitectura": "qwen35moe",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
    {
        "repo": "unsloth/gemma-4-31B-it-GGUF",
        "titulo": "Gemma 4 31B",
        "resumen": "Variante densa de gran escala Gemma 4 con visión y razonamiento avanzado.",
        "familia": "google",
        "parametros": "30.7B",
        "arquitectura": "gemma4",
        "vision": True,
        "herramientas": True,
        "razonamiento": True,
    },
]

_CUANT_RE = re.compile(
    r"(UD-)?(IQ\d_[A-Z0-9_]+|Q\d_K_[A-Z0-9_]+|Q\d_\d|Q\d_K|BF16|F16|F32|MXFP4[A-Z0-9_]*)",
    re.I,
)
_PARTES_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)

_CACHE_LOCK = threading.Lock()
_CACHE_RECOMENDADOS: dict | None = None
_CACHE_FICHAS: dict[str, tuple[float, dict]] = {}


class HuggingFaceError(Exception):
    """Error mostrable al usuario."""


def validar_repo(repo) -> str:
    if not isinstance(repo, str) or not REPO_RE.match(repo.strip()) or ".." in repo:
        raise ValueError("Repositorio de Hugging Face inválido; usa el formato autor/modelo.")
    return repo.strip()


def validar_archivo(archivo) -> str:
    if not isinstance(archivo, str):
        raise ValueError("Archivo GGUF inválido.")
    partes = archivo.strip().split("/")
    if not 1 <= len(partes) <= 4 or not archivo.lower().endswith(".gguf"):
        raise ValueError("Solo se pueden descargar archivos .gguf.")
    for parte in partes:
        if not SEGMENT_RE.match(parte) or parte in (".", "..") or ".." in parte:
            raise ValueError("Nombre de archivo GGUF inválido.")
    return "/".join(partes)


def _pedir(url: str, headers: dict | None = None, timeout: int = 25):
    peticion = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})})
    try:
        return urlopen(peticion, timeout=timeout)
    except HTTPError as exc:
        if exc.code == 404:
            raise HuggingFaceError("Hugging Face no encontró ese repositorio o archivo (o requiere acceso).") from exc
        if exc.code in (401, 403):
            raise HuggingFaceError("Ese modelo requiere iniciar sesión o aceptar su licencia en Hugging Face; no se puede descargar desde aquí.") from exc
        if exc.code == 429:
            raise HuggingFaceError("Hugging Face limitó las peticiones; espera un minuto y reintenta.") from exc
        raise HuggingFaceError("Hugging Face respondió con error HTTP %d." % exc.code) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise HuggingFaceError("No se pudo conectar con Hugging Face. Comprueba tu conexión a internet.") from exc


def _json(url: str, timeout: int = 25):
    with _pedir(url, timeout=timeout) as respuesta:
        crudo = respuesta.read(MAX_JSON + 1)
    if len(crudo) > MAX_JSON:
        raise HuggingFaceError("Respuesta de Hugging Face demasiado grande.")
    try:
        return json.loads(crudo)
    except ValueError as exc:
        raise HuggingFaceError("Hugging Face devolvió una respuesta inválida.") from exc


def _texto(url: str, timeout: int = 10, max_bytes: int = MAX_README) -> str:
    peticion = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/plain, text/markdown"})
    with urlopen(peticion, timeout=timeout) as respuesta:
        crudo = respuesta.read(max_bytes)
    return crudo.decode("utf-8", errors="replace")


def _humanizar_titulo(repo: str) -> str:
    nombre = repo.split("/", 1)[-1]
    nombre = re.sub(r"[-_](?:GGUF|gguf)$", "", nombre)
    nombre = nombre.replace("_", " ").replace("-", " ")
    nombre = re.sub(r"\b(\d+)\s+(\d+)\b", r"\1.\2", nombre)
    nombre = re.sub(r"\bqat\b", "QAT", nombre, flags=re.I)
    nombre = re.sub(r"\bit\b", "", nombre, flags=re.I)
    return re.sub(r"\s{2,}", " ", nombre).strip() or repo


def _formatear_parametros(total, repo: str = "") -> str | None:
    if isinstance(total, (int, float)) and total > 1_000_000:
        if total >= 1_000_000_000:
            b = total / 1_000_000_000
            return f"{b:.1f}B" if b < 100 else f"{b:.0f}B"
        m = total / 1_000_000
        return f"{m:.0f}M"
    m = re.search(r"\b(E?\d+(?:\.\d+)?[BM](?:[-_]A\d+(?:\.\d+)?[BM])?)\b", repo, re.I)
    return m.group(1).upper() if m else None


def _inferir_familia(repo: str, arquitectura: str = "") -> str:
    texto = f"{repo} {arquitectura}".lower()
    if "gemma" in texto or repo.lower().startswith("google/"):
        return "google"
    if "qwen" in texto:
        return "qwen"
    if "deepseek" in texto:
        return "deepseek"
    if "llama" in texto or "muse-glimmer" in texto or "meta-" in texto:
        return "meta"
    if "nemotron" in texto or "nvidia" in texto:
        return "nvidia"
    if "lfm" in texto or "liquid" in texto:
        return "liquid"
    if "mistral" in texto or "mixtral" in texto:
        return "mistral"
    if "matick" in texto or "morlet" in texto:
        return "matick"
    return "hf"


def _detectar_capacidades(item: dict, archivos_lista: list[dict] | None = None, readme: str = "") -> dict[str, bool]:
    tags = {str(t).lower() for t in (item.get("tags") or []) if isinstance(t, str)}
    pipeline = str(item.get("pipeline_tag") or "").lower()
    gguf = item.get("gguf") if isinstance(item.get("gguf"), dict) else {}
    tpl = str(gguf.get("chat_template") or "").lower()
    repo_low = str(item.get("id") or item.get("repo") or "").lower()

    tiene_mmproj = any(bool(a.get("proyector_vision")) for a in (archivos_lista or []))
    vision = (
        tiene_mmproj
        or pipeline in {"image-text-to-text", "image-to-text", "any-to-any", "video-text-to-text"}
        or any(k in tags for k in ("vision", "multimodal", "image-text-to-text", "any-to-any", "vlm"))
        or "<|vision" in tpl
        or "<|image" in tpl
        or "mmproj" in readme.lower()
    )
    herramientas = (
        "tool_call" in tpl
        or "<|tool>" in tpl
        or "tools" in tpl
        or "function" in tags
        or "tool-use" in tags
        or "endpoints_compatible" in tags
    )
    razonamiento = (
        "<think>" in tpl
        or "<|thought>" in tpl
        or "enable_thinking" in tpl
        or "reasoning" in tags
        or "thinking" in tags
        or any(k in repo_low for k in ("deepseek-r1", "r1-", "qwq", "qwen3", "gemma-4", "thinking", "reason"))
    )
    return {"vision": bool(vision), "herramientas": bool(herramientas), "razonamiento": bool(razonamiento)}


def _normalizar_modelo_api(item: dict, base_curada: dict | None = None) -> dict:
    repo = item.get("id") or item.get("modelId") or (base_curada or {}).get("repo") or ""
    autor = item.get("author") or (repo.split("/", 1)[0] if "/" in repo else "")
    gguf = item.get("gguf") if isinstance(item.get("gguf"), dict) else {}
    arq = str(gguf.get("architecture") or (base_curada or {}).get("arquitectura") or "").strip() or None
    ctx = gguf.get("context_length") if isinstance(gguf.get("context_length"), int) else None
    params_raw = gguf.get("total") if isinstance(gguf.get("total"), int) else None
    caps = _detectar_capacidades(item)
    if base_curada:
        caps["vision"] = caps["vision"] or bool(base_curada.get("vision"))
        caps["herramientas"] = caps["herramientas"] or bool(base_curada.get("herramientas"))
        caps["razonamiento"] = caps["razonamiento"] or bool(base_curada.get("razonamiento"))

    tarea = item.get("pipeline_tag") if isinstance(item.get("pipeline_tag"), str) else None
    parametros = _formatear_parametros(params_raw, repo) or (base_curada or {}).get("parametros")
    resumen = (base_curada or {}).get("resumen")
    if not resumen:
        piezas = ["GGUF"]
        if parametros:
            piezas.append(parametros)
        if arq:
            piezas.append(arq)
        if caps["vision"]:
            piezas.append("multimodal con visión")
        elif tarea:
            piezas.append(tarea.replace("-", " "))
        resumen = " · ".join(piezas) + " en Hugging Face."

    return {
        "repo": repo,
        "titulo": (base_curada or {}).get("titulo") or _humanizar_titulo(repo),
        "autor": autor,
        "familia": (base_curada or {}).get("familia") or _inferir_familia(repo, arq or ""),
        "verificado": autor in AUTORES_VERIFICADOS,
        "recomendado": bool(base_curada),
        "resumen": resumen,
        "descargas": item.get("downloads") if isinstance(item.get("downloads"), int) else (base_curada or {}).get("descargas"),
        "me_gusta": item.get("likes") if isinstance(item.get("likes"), int) else (base_curada or {}).get("me_gusta"),
        "tarea": tarea,
        "actualizado": item.get("lastModified") if isinstance(item.get("lastModified"), str) else None,
        "parametros": parametros,
        "parametros_brutos": params_raw,
        "arquitectura": arq,
        "contexto": ctx,
        **caps,
    }


def _recomendados_offline() -> list[dict]:
    return [
        {
            "repo": item["repo"],
            "titulo": item["titulo"],
            "autor": item["repo"].split("/", 1)[0],
            "familia": item["familia"],
            "verificado": True,
            "recomendado": True,
            "resumen": item["resumen"],
            "descargas": None,
            "me_gusta": None,
            "tarea": "image-text-to-text" if item.get("vision") else "text-generation",
            "actualizado": None,
            "parametros": item.get("parametros"),
            "parametros_brutos": None,
            "arquitectura": item.get("arquitectura"),
            "contexto": None,
            "vision": bool(item.get("vision")),
            "herramientas": bool(item.get("herramientas")),
            "razonamiento": bool(item.get("razonamiento")),
        }
        for item in RECOMENDADOS_EQUIPO
    ]


def recomendados(refrescar: bool = False) -> list[dict]:
    global _CACHE_RECOMENDADOS
    ahora = time.monotonic()
    with _CACHE_LOCK:
        if not refrescar and _CACHE_RECOMENDADOS and (ahora - _CACHE_RECOMENDADOS["ts"] < 600):
            return [dict(x) for x in _CACHE_RECOMENDADOS["datos"]]

    def _cargar_uno(base: dict) -> dict:
        try:
            url = f"{HF_BASE}/api/models/{quote(base['repo'], safe='/')}"
            data = _json(url, timeout=4)
            if isinstance(data, dict) and data.get("id"):
                return _normalizar_modelo_api(data, base)
        except Exception:
            pass
        return _normalizar_modelo_api({}, base)

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            resultado = list(pool.map(_cargar_uno, RECOMENDADOS_EQUIPO))
    except Exception:
        resultado = _recomendados_offline()

    with _CACHE_LOCK:
        _CACHE_RECOMENDADOS = {"ts": ahora, "datos": resultado}
    return [dict(x) for x in resultado]


def buscar(consulta: str = "", limite: int = 25, orden: str = "recomendado") -> list[dict]:
    consulta = (consulta or "").strip()[:100]
    limite = max(1, min(int(limite), 40))
    orden = (orden or "recomendado").strip().lower()

    if not consulta and orden == "recomendado":
        return recomendados(refrescar=False)

    sort_map = {"recientes": "lastModified", "gustos": "likes"}
    hf_sort = sort_map.get(orden, "downloads")

    if not consulta and orden in ("descargas", "recientes", "gustos"):
        # Combina los recomendados reales enriquecidos ordenados según lo elegido
        # junto con lo más popular/reciente de Hugging Face.
        base_recs = recomendados(refrescar=False)
        try:
            datos = _pedir_modelos_api("", limite=limite, hf_sort=hf_sort)
        except HuggingFaceError:
            datos = []
        vistos = set()
        combinados = []
        for item in [*base_recs, *datos]:
            repo = item.get("repo")
            if repo and repo not in vistos:
                vistos.add(repo)
                combinados.append(item)
        if orden == "descargas":
            combinados.sort(key=lambda x: x.get("descargas") or 0, reverse=True)
        elif orden == "gustos":
            combinados.sort(key=lambda x: x.get("me_gusta") or 0, reverse=True)
        elif orden == "recientes":
            combinados.sort(key=lambda x: str(x.get("actualizado") or ""), reverse=True)
        return combinados[:limite]

    curados_match = []
    q_low = consulta.casefold()
    for r in recomendados(refrescar=False):
        txt = f"{r['repo']} {r['titulo']} {r['resumen']} {r.get('arquitectura') or ''}".casefold()
        if all(tok in txt for tok in q_low.split()):
            curados_match.append(r)

    try:
        api_items = _pedir_modelos_api(consulta, limite=limite, hf_sort=hf_sort)
    except HuggingFaceError:
        if curados_match:
            return curados_match
        raise

    vistos = set()
    salida = []
    fuente = [*curados_match, *api_items] if orden == "recomendado" else [*api_items, *curados_match]
    for item in fuente:
        repo = item.get("repo")
        if repo and repo not in vistos:
            vistos.add(repo)
            salida.append(item)
    return salida[:limite]


def _pedir_modelos_api(consulta: str, limite: int, hf_sort: str) -> list[dict]:
    parametros = [
        ("filter", "gguf"),
        ("sort", hf_sort),
        ("direction", "-1"),
        ("limit", str(limite)),
        ("expand[]", "downloads"),
        ("expand[]", "likes"),
        ("expand[]", "lastModified"),
        ("expand[]", "pipeline_tag"),
        ("expand[]", "tags"),
        ("expand[]", "gguf"),
        ("expand[]", "author"),
    ]
    if consulta:
        parametros.append(("search", consulta))
    datos = _json(HF_BASE + "/api/models?" + urlencode(parametros))
    if not isinstance(datos, list):
        raise HuggingFaceError("Hugging Face devolvió una respuesta inesperada.")
    cur_map = {r["repo"]: r for r in RECOMENDADOS_EQUIPO}
    salida = []
    for item in datos:
        if not isinstance(item, dict):
            continue
        repo = item.get("id") or item.get("modelId")
        if not isinstance(repo, str) or not REPO_RE.match(repo):
            continue
        salida.append(_normalizar_modelo_api(item, cur_map.get(repo)))
    return salida


def _extraer_cuantizacion(archivo: str) -> str:
    nombre = Path(archivo).name
    if "mmproj" in nombre.casefold():
        m = _CUANT_RE.search(nombre)
        return "Visión " + ((m.group(1) or "") + m.group(2)).upper() if m else "Visión"
    m = _CUANT_RE.search(nombre)
    if m:
        return ((m.group(1) or "") + m.group(2)).upper()
    return "GGUF"


def archivos(repo: str) -> list[dict]:
    repo = validar_repo(repo)
    datos = _json("%s/api/models/%s/tree/main?recursive=true" % (HF_BASE, quote(repo, safe="/")))
    if not isinstance(datos, list):
        raise HuggingFaceError("Hugging Face devolvió una respuesta inesperada.")
    salida = []
    for item in datos:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        ruta = item.get("path")
        if not isinstance(ruta, str) or not ruta.lower().endswith(".gguf"):
            continue
        try:
            validar_archivo(ruta)
        except ValueError:
            continue
        lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else {}
        tam = lfs.get("size") if isinstance(lfs.get("size"), int) else item.get("size")
        es_mmproj = "mmproj" in Path(ruta).name.casefold()
        cuant = _extraer_cuantizacion(ruta)
        part_m = _PARTES_RE.search(ruta)
        es_recomendado = (not es_mmproj) and cuant in {"Q4_K_M", "UD-Q4_K_XL", "Q4_0", "Q5_K_M"}
        salida.append({
            "archivo": ruta,
            "tamano": tam if isinstance(tam, int) else None,
            "proyector_vision": es_mmproj,
            "cuantizacion": cuant,
            "recomendado": es_recomendado,
            "dividido": bool(part_m),
        })
    prioridad_cuant = {"Q4_K_M": 0, "UD-Q4_K_XL": 1, "Q5_K_M": 2, "Q4_0": 3, "Q8_0": 4}
    salida.sort(key=lambda f: (
        f["proyector_vision"],
        f["dividido"],
        prioridad_cuant.get(f["cuantizacion"], 9),
        f["archivo"].casefold(),
    ))
    return salida


def _limpiar_readme(raw_md: str) -> tuple[str, str]:
    texto = (raw_md or "").replace("\r\n", "\n").strip()
    if texto.startswith("---"):
        fin = texto.find("\n---", 3)
        if fin != -1:
            texto = texto[fin + 4:].lstrip()
    lineas_limpias = []
    for ln in texto.splitlines():
        s = ln.strip()
        if not s:
            lineas_limpias.append("")
            continue
        # Omite badges shields.io, enlaces solo-imagen y bloques HTML de decoración pura
        if re.fullmatch(r"(?:<[^>]+>\s*)+", s):
            continue
        if re.match(r"^\[?!\[[^\]]*\]\([^\)]+\)(?:\]\([^\)]+\))?$", s):
            continue
        if re.search(r"<(?:img|div|p|br|center|picture|source|a)\b", s, re.I):
            sin_tags = re.sub(r"<[^>]+>", " ", s).strip()
            if not sin_tags or "shields.io" in s or "badge" in s.lower():
                continue
            ln = sin_tags
        lineas_limpias.append(ln)
    limpio = re.sub(r"\n{3,}", "\n\n", "\n".join(lineas_limpias)).strip()
    resumen = ""
    for bloque in limpio.split("\n\n"):
        b = bloque.strip()
        if not b or b.startswith("#") or b.startswith("|") or b.startswith("```") or b.startswith(">") or len(b) < 28:
            continue
        b = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", b)
        b = re.sub(r"[*_`]", "", b)
        b = re.sub(r"\s+", " ", b).strip()
        if len(b) >= 28:
            resumen = (b[:220] + "…") if len(b) > 220 else b
            break
    return limpio[:24000], resumen


def ficha(repo: str, refrescar: bool = False) -> dict:
    repo = validar_repo(repo)
    ahora = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE_FICHAS.get(repo)
        if not refrescar and hit and (ahora - hit[0] < 300):
            return dict(hit[1])

    cur_map = {r["repo"]: r for r in RECOMENDADOS_EQUIPO}
    base_curada = cur_map.get(repo)

    def _get_meta():
        return _json(f"{HF_BASE}/api/models/{quote(repo, safe='/')}", timeout=10)

    def _get_files():
        return archivos(repo)

    def _get_readme():
        try:
            return _texto(f"{HF_BASE}/{quote(repo, safe='/')}/raw/main/README.md", timeout=8)
        except Exception:
            return ""

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_meta = pool.submit(_get_meta)
        f_files = pool.submit(_get_files)
        f_readme = pool.submit(_get_readme)

        meta_err = None
        meta_raw: dict = {}
        try:
            res_m = f_meta.result()
            if isinstance(res_m, dict):
                meta_raw = res_m
        except HuggingFaceError as exc:
            meta_err = exc

        files_lista: list[dict] = []
        try:
            files_lista = f_files.result()
        except HuggingFaceError as exc:
            if meta_err is not None:
                raise meta_err from exc

        readme_raw = f_readme.result()

    if meta_err is not None and not files_lista and not base_curada:
        raise meta_err

    readme_limpio, resumen_readme = _limpiar_readme(readme_raw)
    item = _normalizar_modelo_api(meta_raw, base_curada)
    caps = _detectar_capacidades(meta_raw, files_lista, readme_limpio)
    item["vision"] = item["vision"] or caps["vision"]
    item["herramientas"] = item["herramientas"] or caps["herramientas"]
    item["razonamiento"] = item["razonamiento"] or caps["razonamiento"]
    if resumen_readme and not base_curada:
        item["resumen"] = resumen_readme

    item["url_web"] = f"{HF_BASE}/{quote(repo, safe='/')}"
    item["formato"] = "GGUF"
    item["archivos"] = files_lista
    item["readme_md"] = readme_limpio

    with _CACHE_LOCK:
        _CACHE_FICHAS[repo] = (ahora, item)
    return dict(item)


class Descargas:
    """Gestor de descargas en segundo plano, reanudables y cancelables."""

    def __init__(self, carpeta_modelos: Path):
        self.modelos = Path(carpeta_modelos).resolve()
        self.base = self.modelos / "descargas"
        self._trabajos: dict[str, dict] = {}
        self._cancelar: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def _destino(self, repo: str, archivo: str) -> Path:
        destino = (self.base / repo.replace("/", "__") / Path(*archivo.split("/"))).resolve()
        if not destino.is_relative_to(self.base.resolve()):
            raise ValueError("Ruta de destino fuera de modelos/descargas.")
        return destino

    def estado(self) -> list[dict]:
        with self._lock:
            return [dict(t) for t in sorted(self._trabajos.values(), key=lambda t: t["creado"], reverse=True)]

    def iniciar(self, repo, archivo) -> dict:
        repo = validar_repo(repo)
        archivo = validar_archivo(archivo)
        destino = self._destino(repo, archivo)
        with self._lock:
            for t in self._trabajos.values():
                if t["repo"] == repo and t["archivo"] == archivo and t["estado"] in ("en_cola", "descargando"):
                    return dict(t)
            if sum(1 for t in self._trabajos.values() if t["estado"] in ("en_cola", "descargando")) >= MAX_ACTIVAS:
                raise ValueError("Ya hay %d descargas en curso; espera a que termine alguna." % MAX_ACTIVAS)
            trabajo = {
                "id": "dl_" + uuid.uuid4().hex[:12], "repo": repo, "archivo": archivo,
                "estado": "en_cola", "bytes": 0, "total": None, "velocidad": 0.0, "error": None,
                "destino": destino.relative_to(self.modelos).as_posix(), "creado": time.time(),
            }
            self._trabajos[trabajo["id"]] = trabajo
            evento = threading.Event()
            self._cancelar[trabajo["id"]] = evento
        threading.Thread(target=self._trabajar, args=(trabajo["id"], destino, evento), daemon=True,
                         name="matick-hf-" + trabajo["id"]).start()
        return dict(trabajo)

    def cancelar(self, job_id) -> bool:
        with self._lock:
            evento = self._cancelar.get(job_id)
        if evento is None:
            raise ValueError("Descarga desconocida.")
        evento.set()
        return True

    def _set(self, job_id: str, **campos) -> None:
        with self._lock:
            self._trabajos[job_id].update(campos)

    def _guardar_rangos(meta_path: Path, rangos: list[dict]) -> None:
        tmp = meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rangos, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, meta_path)

    def _probar_rangos(self, url: str) -> tuple[bool, int | None]:
        try:
            with _pedir(url, {"Accept": "application/octet-stream", "Range": "bytes=0-0"}, timeout=20) as resp:
                if resp.status == 206:
                    cr = str(resp.headers.get("Content-Range") or "")
                    m = re.search(r"/(\d+)$", cr)
                    total = int(m.group(1)) if m else None
                    return bool(total and total >= MIN_PARALELO), total
                longitud = resp.headers.get("Content-Length")
                total = int(longitud) if longitud and longitud.isdigit() else None
                accept_r = str(resp.headers.get("Accept-Ranges") or "").lower()
                return (accept_r == "bytes" and bool(total and total >= MIN_PARALELO)), total
        except HuggingFaceError:
            return False, None

    def _descargar_paralelo(
        self,
        job_id: str,
        url: str,
        parcial: Path,
        meta_path: Path,
        total: int,
        evento: threading.Event,
    ) -> bool:
        libre = shutil.disk_usage(parcial.parent).free
        if libre < total + MARGEN_DISCO:
            raise HuggingFaceError(
                "No hay espacio suficiente en el disco para este modelo (necesita %.2f GiB libres)."
                % ((total + MARGEN_DISCO) / 1073741824)
            )
        rangos: list[dict] | None = None
        if meta_path.is_file() and parcial.is_file() and parcial.stat().st_size == total:
            try:
                guardados = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(guardados, list) and guardados and sum(r["end"] - r["start"] + 1 for r in guardados) == total:
                    rangos = guardados
            except (OSError, ValueError, TypeError, KeyError):
                rangos = None
        if rangos is None:
            n_hilos = HILOS_DESCARGA if total >= 256 * 1024 * 1024 else 4
            parte = total // n_hilos
            rangos = []
            for i in range(n_hilos):
                ini = i * parte
                fin = (total - 1) if i == n_hilos - 1 else ((i + 1) * parte - 1)
                rangos.append({"start": ini, "end": fin, "done": 0})
            with parcial.open("wb") as f_pre:
                f_pre.truncate(total)
            self._guardar_rangos(meta_path, rangos)

        hecho_ini = sum(int(r.get("done") or 0) for r in rangos)
        self._set(job_id, total=total, bytes=hecho_ini)
        progreso_lock = threading.Lock()
        estado_prog = {"hecho": hecho_ini, "marca": time.monotonic(), "base": hecho_ini}

        def _bajar_rango(idx: int) -> None:
            r_info = rangos[idx]
            ini = int(r_info["start"]) + int(r_info.get("done") or 0)
            fin = int(r_info["end"])
            if ini > fin:
                return
            req_headers = {"Accept": "application/octet-stream", "Range": f"bytes={ini}-{fin}"}
            with _pedir(url, req_headers, timeout=30) as resp:
                if resp.status != 206:
                    raise HuggingFaceError("El servidor no aceptó descarga paralela por rangos.")
                with parcial.open("r+b", buffering=8 * 1024 * 1024) as fh:
                    fh.seek(ini)
                    while not evento.is_set():
                        bloque = resp.read(CHUNK)
                        if not bloque:
                            break
                        fh.write(bloque)
                        n = len(bloque)
                        with progreso_lock:
                            r_info["done"] = int(r_info.get("done") or 0) + n
                            estado_prog["hecho"] += n
                            ahora = time.monotonic()
                            dt = ahora - estado_prog["marca"]
                            if dt >= 0.25:
                                vel = (estado_prog["hecho"] - estado_prog["base"]) / dt
                                self._set(job_id, bytes=estado_prog["hecho"], velocidad=vel)
                                estado_prog["marca"] = ahora
                                estado_prog["base"] = estado_prog["hecho"]

        try:
            with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
                futuros = [pool.submit(_bajar_rango, i) for i in range(len(rangos))]
                for fut in futuros:
                    fut.result()
        finally:
            try:
                self._guardar_rangos(meta_path, rangos)
            except OSError:
                pass

        if evento.is_set():
            self._set(job_id, estado="cancelado", velocidad=0.0,
                      error="Cancelada; lo descargado se conserva para reanudar.")
            return False
        total_done = sum(int(r.get("done") or 0) for r in rangos)
        self._set(job_id, bytes=total_done)
        if total_done != total:
            raise HuggingFaceError("La descarga se cortó antes de terminar; vuelve a pulsar Descargar para reanudarla.")
        return True

    def _trabajar(self, job_id: str, destino: Path, evento: threading.Event) -> None:
        parcial = destino.with_name(destino.name + ".part")
        meta_path = destino.with_name(destino.name + ".part.ranges.json")
        try:
            with self._lock:
                trabajo = dict(self._trabajos[job_id])
            if destino.is_file():
                tam = destino.stat().st_size
                self._set(job_id, estado="completado", bytes=tam, total=tam, error="Ya estaba descargado.")
                return
            destino.parent.mkdir(parents=True, exist_ok=True)
            url = "%s/%s/resolve/main/%s?download=true" % (
                HF_BASE, quote(trabajo["repo"], safe="/"), quote(trabajo["archivo"], safe="/"))
            self._set(job_id, estado="descargando")
            # Usar descarga multi-rango paralela en NVMe si es nuevo o ya trae .ranges.json.
            if meta_path.is_file() or not parcial.is_file():
                soporta_rangos, total_p = self._probar_rangos(url)
                if soporta_rangos and total_p:
                    completo = self._descargar_paralelo(job_id, url, parcial, meta_path, total_p, evento)
                    if not completo:
                        return
                    with parcial.open("rb") as comprobar:
                        if comprobar.read(4) != b"GGUF":
                            parcial.unlink(missing_ok=True)
                            meta_path.unlink(missing_ok=True)
                            raise HuggingFaceError("El archivo descargado no es un GGUF válido y se descartó.")
                    os.replace(parcial, destino)
                    meta_path.unlink(missing_ok=True)
                    try:
                        from . import gpu_ram_tuner
                        gpu_ram_tuner.precalentar_archivo_dram(destino, async_bg=True)
                    except Exception:  # noqa: BLE001
                        pass
                    tam_fin = destino.stat().st_size
                    self._set(job_id, estado="completado", bytes=tam_fin, total=tam_fin, velocidad=0.0, error=None)
                    return

            inicio = parcial.stat().st_size if parcial.is_file() else 0
            cabeceras = {"Accept": "application/octet-stream"}
            if inicio:
                cabeceras["Range"] = "bytes=%d-" % inicio
            try:
                respuesta = _pedir(url, cabeceras, timeout=30)
            except HuggingFaceError:
                if inicio:  # parcial corrupto o rango rechazado: reiniciar
                    parcial.unlink(missing_ok=True)
                    inicio = 0
                    respuesta = _pedir(url, {"Accept": "application/octet-stream"}, timeout=30)
                else:
                    raise
            with respuesta:
                if respuesta.status == 206:
                    restante = int(respuesta.headers.get("Content-Length") or 0)
                    total = inicio + restante if restante else None
                    modo = "ab"
                else:
                    inicio = 0
                    longitud = respuesta.headers.get("Content-Length")
                    total = int(longitud) if longitud and longitud.isdigit() else None
                    modo = "wb"
                if total:
                    libre = shutil.disk_usage(destino.parent).free
                    if libre < (total - inicio) + MARGEN_DISCO:
                        raise HuggingFaceError("No hay espacio suficiente en el disco para este modelo (necesita %.2f GiB libres)."
                                               % (((total - inicio) + MARGEN_DISCO) / 1073741824))
                self._set(job_id, total=total, bytes=inicio)
                hecho = inicio
                marca, base_marca = time.monotonic(), inicio
                with parcial.open(modo, buffering=BUFFER_NVME) as salida:
                    while True:
                        if evento.is_set():
                            self._set(job_id, estado="cancelado", velocidad=0.0,
                                      error="Cancelada; lo descargado se conserva para reanudar.")
                            return
                        bloque = respuesta.read(CHUNK)
                        if not bloque:
                            break
                        salida.write(bloque)
                        hecho += len(bloque)
                        ahora = time.monotonic()
                        if ahora - marca >= 0.25:
                            self._set(job_id, bytes=hecho, velocidad=(hecho - base_marca) / (ahora - marca))
                            marca, base_marca = ahora, hecho
            if total and hecho != total:
                raise HuggingFaceError("La descarga se cortó antes de terminar; vuelve a pulsar Descargar para reanudarla.")
            with parcial.open("rb") as comprobar:
                if comprobar.read(4) != b"GGUF":
                    parcial.unlink(missing_ok=True)
                    raise HuggingFaceError("El archivo descargado no es un GGUF válido y se descartó.")
            os.replace(parcial, destino)
            meta_path.unlink(missing_ok=True)
            try:
                from . import gpu_ram_tuner
                gpu_ram_tuner.precalentar_archivo_dram(destino, async_bg=True)
            except Exception:  # noqa: BLE001
                pass
            self._set(job_id, estado="completado", bytes=hecho, total=hecho, velocidad=0.0, error=None)
        except HuggingFaceError as exc:
            self._set(job_id, estado="error", velocidad=0.0, error=str(exc))
        except (OSError, ValueError) as exc:
            self._set(job_id, estado="error", velocidad=0.0, error="No se pudo guardar el modelo: " + str(exc)[:200])
        except Exception as exc:  # noqa: BLE001 - el hilo nunca debe morir sin informar
            self._set(job_id, estado="error", velocidad=0.0, error="Error inesperado: " + str(exc)[:200])
