"""Limpieza de habla natural para notas de voz (Morlet Reloj, Mini Clare).

Whisper escribe lo que oye, con trabas incluidas. Aquí se deja lo que la persona *quiso* decir:
- quita muletillas de relleno («eh», «em», «mmm», «este…»),
- une tartamudeos («pa- para» → «para») y palabras o pares repetidos («que que», «a las a las»),
- aplica autocorrecciones habladas («a las cinco, perdón, a las seis» → «a las seis»),
- arregla comas sueltas, mayúscula inicial y punto final.

Es determinista y tarda microsegundos: no depende de que haya un modelo cargado.
Respeta la repetición enfática típica de México («no, no, no», «sí sí», «muy muy»).
"""
from __future__ import annotations

import re

# Palabras cuya repetición suele ser enfática y no una traba.
_ENFATICAS = {"no", "sí", "si", "ya", "muy", "bien", "ja", "je", "jaja", "eso", "órale", "ándale", "va"}

_RELLENO = re.compile(
    r"(?:(?<=^)|(?<=[\s,.;¿¡]))(?:e+h+|e+m+|eh?m+|m{2,}h*|mh?m+|u+m+|u+h+)(?:[.…]+|,)?(?=\s|$|[,.;?!])",
    re.I,
)
# «este» solo cuando claramente es muletilla: seguido de puntos suspensivos o repetido.
_ESTE = re.compile(
    r"\beste(?:\s*(?:\.{2,}|…))+\s*|\beste,\s+(?=este\b)"
    r"|(?:^|(?<=\by)|(?<=\bpues)|(?<=\bo sea)|(?<=,)|(?<=\.))\s*\beste,\s+",
    re.I,
)
_TARTAMUDEO = re.compile(r"\b(\w{1,5})-\s+(\1\w*)", re.I)
_PAR_REPETIDO = re.compile(r"\b(\w+\s+\w+)(?:[\s,]+\1\b)+", re.I)
_PALABRA_REPETIDA = re.compile(r"\b(\w+)(?:[\s,]+\1\b)+", re.I)
_MARCADOR = re.compile(
    r"(?:,|\.{2,}|…)\s*(?:no,?\s+(?:perd[oó]n|mejor|espera|más bien)|perd[oó]n|digo|mejor dicho|corrijo|más bien|"
    r"bueno,?\s+no|o sea,?\s+no)\s*[,.…]*\s+",
    re.I,
)
_PALABRA = re.compile(r"\w+", re.U)


def _repetida(m: re.Match[str]) -> str:
    unidad = m.group(1)
    if unidad.lower() in _ENFATICAS:
        return m.group(0)
    return unidad


def _autocorregir(texto: str) -> str:
    """«X Y Z, perdón, Y W» → «X Y W»: se borra desde donde empieza lo corregido hasta el marcador."""
    for _ in range(6):  # puede haber varias correcciones en una nota
        m = _MARCADOR.search(texto)
        if not m:
            break
        antes, despues = texto[: m.start()], texto[m.end():]
        primera = _PALABRA.search(despues)
        if not primera or not antes.strip():
            texto = antes + (" " if antes and despues else "") + despues
            continue
        clave = primera.group(0).lower()
        # Solo mira dentro de la misma frase y en las últimas 8 palabras.
        inicio_frase = max(antes.rfind("."), antes.rfind("?"), antes.rfind("!"), antes.rfind(";"))
        tramo_ini = inicio_frase + 1
        palabras = list(_PALABRA.finditer(antes, tramo_ini))[-8:]
        corte = None
        for p in reversed(palabras):
            if p.group(0).lower() == clave:
                corte = p.start()
                break
        if corte is None and palabras:
            # «a las cinco, perdón, seis»: cambia solo la última palabra (números, horas, nombres sueltos).
            n_desp = len(_PALABRA.findall(despues.split(",")[0].split(".")[0]))
            if n_desp <= 2:
                corte = palabras[-1].start()
        if corte is None:
            texto = antes.rstrip() + " " + despues
        else:
            texto = antes[:corte].rstrip() + (" " if antes[:corte].strip() else "") + despues
    return texto


def _puntuacion(texto: str) -> str:
    t = re.sub(r"\s+", " ", texto).strip()
    t = re.sub(r"\s+([,.;:?!…])", r"\1", t)
    t = re.sub(r"([,;])(?:\s*[,;])+", r"\1", t)
    t = re.sub(r"([¿¡])\s+", r"\1", t)
    t = re.sub(r"^[\s,.;:…]+", "", t)
    t = re.sub(r",\s*([.?!])", r"\1", t)
    t = re.sub(r"\.{4,}", "…", t)
    t = re.sub(r"(?<=[.?!])(?=\w)", " ", t)
    if not t:
        return ""
    # Mayúscula al inicio y tras cada punto.
    t = re.sub(r"(^|[.?!]\s+|^[¿¡])(\w)", lambda m: m.group(1) + m.group(2).upper(), t)
    if t[-1] not in ".?!…":
        t += "."
    return t


def pulir(texto: str) -> str:
    """Devuelve la nota como la persona quiso decirla. Si queda vacía, regresa el original limpio."""
    original = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not original:
        return ""
    t = original
    t = _ESTE.sub(" ", t)
    t = _RELLENO.sub(" ", t)
    t = re.sub(r",\s*,", ",", t)  # «reporte, em, del» → «reporte, del»
    t = _TARTAMUDEO.sub(r"\2", t)
    for _ in range(3):
        nuevo = _PAR_REPETIDO.sub(_repetida, t)
        nuevo = _PALABRA_REPETIDA.sub(_repetida, nuevo)
        if nuevo == t:
            break
        t = nuevo
    t = _autocorregir(t)
    t = _puntuacion(t)
    if len(_PALABRA.findall(t)) < max(1, len(_PALABRA.findall(original)) // 4):
        return _puntuacion(original)  # algo salió demasiado agresivo: mejor no perder lo dicho
    return t or _puntuacion(original)


PROMPT_NOTA_VOZ = (
    "Nota de voz en español de México, dicha con naturalidad a Mini Clare. "
    "Nombres: Morlet, Matick Studio LM, Mini Clare, Morlet Reloj, Muse, POCO F6, WhatsApp."
)
