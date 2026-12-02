"""Puente de búsqueda de Nube IA con respaldo de búsqueda local de Matick."""

from __future__ import annotations

import json
import os
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen as _urlopen


NUBE_BASE_DEFAULT = "https://danymorlet-matick-nube.hf.space"
MAX_BYTES = 256 * 1024


def validar_consulta(valor: Any) -> str:
    consulta = str(valor or "").strip()
    if not consulta or len(consulta) > 300:
        raise ValueError("Escribe una búsqueda de hasta 300 caracteres.")
    return consulta


def _base_segura(valor: str | None) -> str:
    base = str(valor or NUBE_BASE_DEFAULT).strip().rstrip("/")
    try:
        url = urlsplit(base)
        puerto = url.port
    except ValueError as exc:
        raise ValueError("La dirección de Nube IA no es válida.") from exc
    host = (url.hostname or "").lower()
    if (
        url.scheme.lower() != "https"
        or not host.endswith(".hf.space")
        or url.username
        or url.password
        or puerto is not None
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        raise ValueError("Nube IA debe usar una dirección HTTPS de Hugging Face Spaces.")
    return "https://" + host


def normalizar_resultados(filas: Any) -> list[dict[str, str]]:
    if not isinstance(filas, list):
        return []
    resultados: list[dict[str, str]] = []
    for fila in filas:
        if not isinstance(fila, dict):
            continue
        try:
            url = urlsplit(str(fila.get("url") or fila.get("href") or "").strip())
            _ = url.port
        except ValueError:
            continue
        if (
            url.scheme.lower() not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
        ):
            continue
        titulo = str(fila.get("titulo") or fila.get("title") or "Resultado web").strip()[:200]
        resumen = str(
            fila.get("resumen")
            or fila.get("texto")
            or fila.get("snippet")
            or fila.get("body")
            or ""
        ).strip()[:800]
        resultados.append({"titulo": titulo or "Resultado web", "resumen": resumen, "url": url.geturl()})
        if len(resultados) == 3:
            break
    return resultados


def buscar(
    consulta: Any,
    *,
    base_url: str | None = None,
    urlopen: Callable[..., Any] | None = None,
    fallback: Callable[[str], tuple[str, list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Consulta el buscador web de Nube IA; si falla, usa la búsqueda segura de Matick."""
    q = validar_consulta(consulta)
    abrir = urlopen or _urlopen
    error_nube: Exception | None = None
    try:
        base = _base_segura(base_url or os.environ.get("MATICK_NUBE_BASE"))
        endpoint = base + "/api/web/buscar?" + urlencode({"q": q})
        peticion = Request(
            endpoint,
            headers={"Accept": "application/json", "User-Agent": "MatickStudioLM/2.0"},
        )
        with abrir(peticion, timeout=8) as respuesta:
            cuerpo = respuesta.read(MAX_BYTES + 1)
        if len(cuerpo) > MAX_BYTES:
            raise ValueError("La respuesta de Nube IA superó el límite permitido.")
        datos = json.loads(cuerpo.decode("utf-8"))
        resultados = normalizar_resultados(datos.get("resultados") if isinstance(datos, dict) else None)
        if resultados:
            return {"consulta": q, "origen": "Nube IA", "resultados": resultados}
        error_nube = RuntimeError("Nube IA no encontró fuentes para esa búsqueda.")
    except Exception as exc:  # noqa: BLE001 - el respaldo local cubre errores de red y respuestas inválidas.
        error_nube = exc

    if fallback is not None:
        try:
            _texto_local, filas_locales = fallback(q)
            resultados_locales = normalizar_resultados(filas_locales)
            if resultados_locales:
                return {"consulta": q, "origen": "Matick local", "resultados": resultados_locales}
        except Exception as exc:  # noqa: BLE001 - se devuelve un mensaje breve al panel web.
            error_nube = exc

    raise RuntimeError("Nube IA no respondió y Matick no encontró resultados locales.") from error_nube
