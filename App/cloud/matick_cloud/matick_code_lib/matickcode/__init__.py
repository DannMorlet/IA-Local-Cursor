"""Utilidades locales de Matick Code para proyectos Python y control de cámara."""
from . import camara
from .proyecto import proyecto, ruta_proyecto, leer_texto, escribir_texto
__all__ = ["proyecto", "ruta_proyecto", "leer_texto", "escribir_texto", "camara"]
