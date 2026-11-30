"""Operaciones simples sobre el directorio de trabajo actual de Matick Code.
No es una caja de seguridad: los programas conservan los permisos de su usuario.
"""
from pathlib import Path

def proyecto():
    return Path.cwd().resolve()

def ruta_proyecto(nombre):
    base = proyecto()
    ruta = (base / nombre).resolve()
    if not ruta.is_relative_to(base):
        raise ValueError("La ruta debe permanecer dentro del proyecto actual")
    return ruta

def leer_texto(nombre):
    return ruta_proyecto(nombre).read_text(encoding="utf-8")

def escribir_texto(nombre, texto):
    ruta = ruta_proyecto(nombre)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(str(texto), encoding="utf-8")
    return ruta
