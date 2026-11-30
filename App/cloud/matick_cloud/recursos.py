"""Cortesía con la PC durante trabajos largos (libros de cientos de páginas).

- CPU: el motor de inferencia baja a prioridad «por debajo de lo normal». Sigue usando lo que esté libre, pero
  cualquier programa que la persona abra pasa primero.
- RAM: antes de cada página se mira el uso de memoria del equipo; si supera el límite se espera a que baje.
- GPU: Windows y llama.cpp no ofrecen un tope de uso de GPU por proceso; aquí no se limita.
Solo usa la API de Windows (ctypes); no instala nada.
"""
from __future__ import annotations

import ctypes
import time
from typing import Callable

_BAJA, _NORMAL = 0x00004000, 0x00000020          # BELOW_NORMAL_PRIORITY_CLASS, NORMAL_PRIORITY_CLASS
_PROCESS_SET_INFORMATION = 0x0200
LIMITE_RAM = 97


def prioridad(pid: int | None, baja: bool) -> bool:
    """Cambia la prioridad de un proceso. Devuelve si Windows aceptó el cambio."""
    if not pid:
        return False
    try:
        k = ctypes.windll.kernel32
        h = k.OpenProcess(_PROCESS_SET_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            return bool(k.SetPriorityClass(h, _BAJA if baja else _NORMAL))
        finally:
            k.CloseHandle(h)
    except (OSError, AttributeError, ValueError):
        return False


def ram_usada() -> int:
    """Porcentaje de memoria física en uso en todo el equipo (0 si no se pudo leer)."""
    class Estado(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
    try:
        e = Estado()
        e.dwLength = ctypes.sizeof(Estado)
        return int(e.dwMemoryLoad) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e)) else 0
    except (OSError, AttributeError):
        return 0


def esperar_ram(avisar: Callable[[str], None] | None = None, limite: int = LIMITE_RAM, maximo_s: float = 180.0) -> float:
    """Si la RAM del equipo pasa del límite, espera (hasta maximo_s) a que baje. Devuelve los segundos esperados."""
    inicio = time.time()
    avisado = False
    while ram_usada() > limite and time.time() - inicio < maximo_s:
        if avisar and not avisado:
            avisar("la RAM del equipo está al %d %%; espero a que baje de %d %% para seguir" % (ram_usada(), limite))
            avisado = True
        time.sleep(3)
    return time.time() - inicio


# ---- Avisos de memoria antes de llegar al límite (2026-11-24) -------------------------------------------------------
AVISO_RAM = 90          # a partir de aquí se avisa en pantalla (antes la PC se pausaba al 98 % sin aviso previo)
_ULTIMO_AVISO_RAM = [0.0]


def vigilar_ram(avisar: Callable[[str], None] | None = None, umbral: int = AVISO_RAM, cada_s: float = 300.0) -> int:
    """Avisa en «En vivo» y en Mini-Clare cuando la RAM pasa del umbral (como mucho una vez cada 5 min)."""
    uso = ram_usada()
    if uso < umbral or time.time() - _ULTIMO_AVISO_RAM[0] < cada_s:
        return uso
    _ULTIMO_AVISO_RAM[0] = time.time()
    texto = ("⚠️ RAM al %d %%: me acerco al límite (98 %%). Cierra programas que no uses o usa un modelo que quepa "
             "en la VRAM; las páginas ya escritas están guardadas en disco." % uso)
    if avisar:
        avisar(texto)
    try:
        from . import envivo
        envivo.registrar("aviso", texto)
    except Exception:  # noqa: BLE001
        pass
    try:
        from pathlib import Path
        from . import muse_bridge
        muse_bridge.publicar_aviso(Path(__file__).resolve().parents[3], "ram_alta", "RAM alta en la PC",
                                   texto, prioridad="alta")
    except Exception:  # noqa: BLE001
        pass
    return uso


def nota_modelo_no_cabe(server, model: str) -> str:
    """Si el modelo del trabajo largo pesa más que la VRAM, devuelve un aviso con alternativas que sí caben.
    No cambia el modelo: esa decisión es de Morlet (Esfuerzo)."""
    from . import agentes
    hw = agentes.hardware()
    vram = float(hw.get("vram_gb") or 8.0)
    modelos = [m for m in server.local.models() if m.get("chat_supported") is not False and m.get("type") != "embedding"]
    actual = next((m for m in modelos if model in (m.get("key"), m.get("name"), m.get("relative_path"))), None)
    if not actual:
        return ""
    gb = float(actual.get("size_bytes") or 0) / 1024 ** 3
    if gb <= vram * 0.92:
        return ""
    caben = sorted((m for m in modelos if 0 < float(m.get("size_bytes") or 0) / 1024 ** 3 <= vram * 0.85),
                   key=lambda m: -float(m.get("size_bytes") or 0))[:3]
    sugeridos = ", ".join("%s (%.1f GB)" % (m.get("name") or m.get("key"), float(m["size_bytes"]) / 1024 ** 3) for m in caben)
    return ("aviso: el modelo %s pesa %.1f GB y la GPU tiene %.0f GB; se irá a RAM y la PC puede pausarse cerca del 98 %%."
            "%s" % (actual.get("name") or model, gb, vram,
                    (" Para trabajos largos caben mejor: " + sugeridos + ".") if sugeridos else ""))
