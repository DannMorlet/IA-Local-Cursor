"""Controles locales para el chat neuronal de Tal."""
import re
from collections import Counter


def entrada(texto):
    # Normalizar sólo saludos breves: el código y los nombres conservan su ortografía.
    t = texto.strip().casefold().strip("¿?¡! .")
    if re.fullmatch(r"ho+la+|hola+ tal", t):
        return "hola"
    if t in {"estas bien", "estás bien", "todo bien", "cómo estás", "como estas"}:
        return "estás bien"
    return texto.strip()


def en_bucle(texto):
    palabras = re.findall(r"\w+", texto.casefold())
    grupos = Counter(zip(palabras, palabras[1:], palabras[2:]))
    return ("\ufffd" in texto or max(grupos.values(), default=0) >= 3
            or bool(re.search(r"(\S)\1{7,}", texto)))


def regular(texto):
    if en_bucle(texto):
        return "Mi respuesta se atoró. ¿Puedes reformular la pregunta?"
    return texto
