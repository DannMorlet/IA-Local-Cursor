"""Calidad de lo que entra a los RAGs de Matick (2026-11-23).

Dos reglas, usadas por todo lo que escribe en RAGs/colecciones:
1. `limpiar_texto`: quita lo que estorba para entender (caracteres de control, texto mal codificado tipo «Ã©»,
   avisos de cookies, líneas repetidas seguidas, renglones vacíos de más). Nunca cambia el sentido.
2. `es_respuesta_fallida`: detecta respuestas equivocadas del modelo («no puedo», «no tengo acceso», «no ejecuté
   nada»…). Esas NO se guardan como conocimiento: enseñarían a Matick que no puede hacer cosas que sí puede.
"""
from __future__ import annotations

import re

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MOJIBAKE = re.compile(r"Ã[\x80-\xbf¡-ÿ]|â€[\x80-\x9f™œ”“˜]|Â[\xa0-\xbf]")
_COOKIES = re.compile(r"(acepta(r)? (todas las )?cookies|accept (all )?cookies|pol[ií]tica de cookies|cookie (policy|settings)|"
                      r"we use cookies|usamos cookies|utilizamos cookies|gestionar cookies|manage cookies|configuraci[oó]n de cookies)", re.I)
_FALLIDA = re.compile(
    r"(no puedo (mostrarte|abrir|acceder|ver|hacer|ayudarte con eso|controlar|leer)|no tengo acceso|no tengo (la )?(capacidad|forma|manera)|"
    r"como (un )?modelo de lenguaje|no me es posible|no soy capaz|solo puedo procesar lo que me muestras|"
    r"no ejecut[eé] ninguna herramienta|no ejecut[eé] nada|no hice nada todav[ií]a|no pude (completar|ejecutar|hacerlo)|"
    r"lo siento,? no (puedo|pude)|no encuentro .{0,40} en la informaci[oó]n proporcionada|no est[aá] en la informaci[oó]n proporcionada)",
    re.I)


def _arreglar_mojibake(texto: str) -> str:
    """«MÃ©xico» → «México» solo si el arreglo de verdad reduce el texto mal codificado."""
    if len(_MOJIBAKE.findall(texto)) < 2:
        return texto
    try:
        arreglado = texto.encode("cp1252", errors="strict").decode("utf-8", errors="strict")
    except (UnicodeEncodeError, UnicodeDecodeError):
        partes = []
        for linea in texto.splitlines(keepends=True):
            try:
                partes.append(linea.encode("cp1252").decode("utf-8") if _MOJIBAKE.search(linea) else linea)
            except (UnicodeEncodeError, UnicodeDecodeError):
                partes.append(linea)
        arreglado = "".join(partes)
    return arreglado if len(_MOJIBAKE.findall(arreglado)) < len(_MOJIBAKE.findall(texto)) else texto


def limpiar_texto(texto: str, quitar_repetidas: bool = True) -> str:
    """Limpieza que no cambia el sentido. `quitar_repetidas=False` para textos donde repetir es parte del contenido."""
    t = _CONTROL.sub("", str(texto or "")).replace("\r\n", "\n").replace("\r", "\n").replace("﻿", "")
    t = _arreglar_mojibake(t)
    lineas, previa = [], None
    for linea in t.split("\n"):
        if _COOKIES.search(linea) and len(linea) < 400:
            continue                                         # aviso de cookies de la página, no es conocimiento
        clave = linea.strip()
        if quitar_repetidas and clave and clave == previa and len(clave) > 3:
            continue                                         # la misma línea dos veces seguidas
        lineas.append(linea.rstrip())
        if clave:
            previa = clave
    return re.sub(r"\n{4,}", "\n\n\n", "\n".join(lineas)).strip() + "\n"


_BLOQUEO = re.compile(
    r"(verif(y|ying) (that )?you are (a )?human|are you a robot|just a moment|checking your browser|enable javascript and cookies|"
    r"verificaci[oó]n correcta\. esperando a que|esperando a que [\w.-]+ responda|verifica que eres humano|comprobando (tu|su) navegador|"
    r"access denied|request blocked|attention required|captcha|cf-browser-verification|"
    r"t[ií]tulo:\s*un momento|^#\s*un momento)", re.I | re.M)


def es_pagina_bloqueo(texto: str) -> bool:
    """True si lo «capturado» es una pantalla anti-bot / de espera / de bloqueo y no el contenido real de la página."""
    t = str(texto or "")
    cabeza = t[:3000]
    if not _BLOQUEO.search(cabeza):
        return False
    # Una página real puede MENCIONAR «captcha»: solo es bloqueo si casi no hay contenido después.
    cuerpo = re.sub(r"\s+", " ", t.split("---", 1)[-1])
    return len(cuerpo) < 2500 or bool(re.search(r"verif(y|ying) (that )?you are (a )?human|just a moment|t[ií]tulo:\s*un momento", cabeza, re.I))


def es_respuesta_fallida(texto: str) -> bool:
    """True si es una respuesta equivocada/negativa del modelo que no debe guardarse como conocimiento."""
    return bool(_FALLIDA.search(str(texto or "")))
