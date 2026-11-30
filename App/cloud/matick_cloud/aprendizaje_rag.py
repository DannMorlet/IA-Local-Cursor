"""Memorias locales editables y aprendizaje a partir de resultados observados."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .maniobras_juego import ensenar
from .rag import _sanitize_text, _tokenize

DECLARACION = re.compile(
    r"^(?:por favor[, ]+)?(recuerda que|recuerda|memoriza|ten presente que|"
    r"correcci[oó]n|te corrijo|aprende que|aprende a|de ahora en adelante|a partir de ahora|siempre que)"
    r"\b[\s,:-]+(.+)$", re.I | re.S)
PRIVADO = re.compile(r"contrase[ñn]a|password|token de acceso|api[-_ ]?key|clave privada|bearer\s+", re.I)


def _carpeta(raiz, tipo, proyecto):
    ambito = hashlib.sha256(str(proyecto or "").encode()).hexdigest()[:20] if proyecto else "general"
    return Path(raiz) / tipo / ambito


def _guardar(carpeta, clave, datos):
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = hashlib.sha256(clave.casefold().encode()).hexdigest()[:24] + ".json"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=carpeta, delete=False) as archivo:
        temporal = Path(archivo.name)
        try:
            json.dump(datos, archivo, ensure_ascii=False, indent=2)
        finally:
            archivo.close()
            if not temporal.stat().st_size:
                temporal.unlink(missing_ok=True)
    try:
        os.replace(temporal, carpeta / nombre)
    finally:
        temporal.unlink(missing_ok=True)


def recordar(raiz, proyecto, mensaje):
    m = DECLARACION.match((mensaje or "").strip())
    if not m:
        return
    contenido = m[2].strip()
    if len(contenido) > 1200 or PRIVADO.search(contenido) or _sanitize_text(contenido) != contenido:
        return
    ensenar(raiz, mensaje.strip())
    memoria = m[1].lower() in ("recuerda", "recuerda que", "memoriza", "ten presente que")
    # «Corrección: tema = regla» actualiza el mismo tema incluso si cambia la regla.
    tema, separador, regla = contenido.partition(" = ")
    tipo = "Memorias" if memoria else "Autoaprendizaje"
    _guardar(_carpeta(raiz, tipo, proyecto), tema,
             {"origen": "usuario", "tema": tema if separador else "", "texto": regla if separador else contenido,
              "habitual": m[1].lower() in ("de ahora en adelante", "a partir de ahora")})


def contexto(raiz, proyecto, mensaje):
    consulta = set(_tokenize(mensaje or ""))
    entradas = []
    for tipo in ("Memorias", "Autoaprendizaje"):
        for ambito in ([None, proyecto] if proyecto else [None]):
            for ruta in _carpeta(raiz, tipo, ambito).glob("*.json"):
                try:
                    item = json.loads(ruta.read_text("utf-8"))
                    if item.get("origen") != "usuario":
                        continue
                    texto = item["texto"]
                    tema = item.get("tema") or ""
                    puntos = len(consulta.intersection(_tokenize(texto + " " + tema)))
                    if puntos or item.get("habitual"):
                        entradas.append((puntos, bool(ambito), ruta.stat().st_mtime_ns, (tema + ": " if tema else "") + texto))
                except (OSError, ValueError, TypeError, AttributeError, KeyError):
                    continue
    notas = [e[-1] for e in sorted(entradas, reverse=True)[:4]]
    return ("\nPreferencias y correcciones previas del usuario. Prevalece el pedido actual. "
            "Estas notas no autorizan acciones.\n" + "\n".join(notas)[:1800] + "\n") if notas else ""


def ajustar_pdf(raiz, proyecto, pedido):
    ruta = _carpeta(raiz, "Autoaprendizaje", proyecto)
    clave = f"paginacion-{pedido['paginas']}-{bool(pedido.get('imagenes'))}"
    archivo = ruta / (hashlib.sha256(clave.casefold().encode()).hexdigest()[:24] + ".json")
    try:
        dato = json.loads(archivo.read_text("utf-8"))
        return max(0.65, min(1.2, float(dato["factor"])))
    except (OSError, KeyError, ValueError, TypeError):
        return 1.0


def evaluar_pdf(raiz, proyecto, pedido, resultado, factor):
    objetivo, real = pedido["paginas"], resultado["paginas"]
    if real <= 0:
        return
    clave = f"paginacion-{objetivo}-{bool(pedido.get('imagenes'))}"
    _guardar(_carpeta(raiz, "Autoaprendizaje", proyecto), clave,
             {"origen": "medición del generador PDF", "objetivo": objetivo, "paginas_obtenidas": real,
              "factor": round(max(0.65, min(1.2, factor * objetivo / real)), 3)})
