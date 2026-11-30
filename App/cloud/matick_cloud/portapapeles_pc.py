"""Portapapeles compartido PC ↔ Morlet Reloj: texto, imágenes y archivos (videos, PDFs…). Carpetas no.

- PC → celular: un hilo mira el número de secuencia del portapapeles de Windows; cuando cambia guarda lo copiado
  (texto, imagen como PNG o el primer archivo copiado) y el teléfono lo pide con /enlace/portapapeles.
- Celular → PC: el teléfono manda texto o un archivo y aquí se pone en el portapapeles de Windows
  (texto, imagen como mapa de bits, o el archivo como si lo hubieras copiado en el Explorador).
Las copias viven en «Descargas +\\Portapapeles» y «Descargas +\\Del celular» (máx. 200 MB por archivo).
"""
from __future__ import annotations

import ctypes
import io
import shutil
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
CARPETA_PC = RAIZ / "Descargas +" / "Portapapeles"
CARPETA_CEL = RAIZ / "Descargas +" / "Del celular"
MAX_BYTES = 200 * 1024 * 1024
IMAGENES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic"}

_u32 = ctypes.windll.user32
_k32 = ctypes.windll.kernel32
_u32.GetClipboardData.restype = wintypes.HANDLE
_u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_u32.SetClipboardData.restype = wintypes.HANDLE
_k32.GlobalAlloc.restype = wintypes.HGLOBAL
_k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_k32.GlobalLock.restype = ctypes.c_void_p
_k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
CF_UNICODETEXT, CF_DIB, CF_HDROP = 13, 8, 15

_AJUSTES = RAIZ / "datos" / "configuracion" / "portapapeles.json"


def activo() -> bool:
    try:
        import json
        return bool(json.loads(_AJUSTES.read_text(encoding="utf-8")).get("activo", True))
    except (OSError, ValueError):
        return True


def poner_activo(si: bool) -> None:
    import json
    _AJUSTES.parent.mkdir(parents=True, exist_ok=True)
    _AJUSTES.write_text(json.dumps({"activo": bool(si)}), encoding="utf-8")


_lock = threading.Lock()
_ultimo: dict[str, Any] = {"id": 0}
_secuencia_propia = -1  # lo que puso el celular no se le regresa


def _abrir() -> bool:
    for _ in range(10):
        if _u32.OpenClipboard(None):
            return True
        time.sleep(0.05)
    return False


def _texto_actual() -> str:
    if not _abrir():
        return ""
    try:
        h = _u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = _k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            _k32.GlobalUnlock(h)
    finally:
        _u32.CloseClipboard()


def _poner(formato: int, datos: bytes) -> None:
    h = _k32.GlobalAlloc(0x0042, len(datos))  # GMEM_MOVEABLE | GMEM_ZEROINIT
    p = _k32.GlobalLock(h)
    ctypes.memmove(p, datos, len(datos))
    _k32.GlobalUnlock(h)
    if not _abrir():
        raise OSError("El portapapeles de Windows está ocupado.")
    try:
        _u32.EmptyClipboard()
        if not _u32.SetClipboardData(formato, h):
            raise OSError("Windows no aceptó el contenido en el portapapeles.")
    finally:
        _u32.CloseClipboard()


def _leer_pc() -> dict[str, Any] | None:
    """Lo que hay ahora en el portapapeles de Windows, o None si es algo que no se comparte (carpetas, vacío)."""
    from PIL import ImageGrab
    try:
        c = ImageGrab.grabclipboard()
    except OSError:
        c = None
    if isinstance(c, list):  # archivos copiados en el Explorador: el primero que sea archivo
        for ruta in c:
            p = Path(ruta)
            if p.is_file() and p.stat().st_size <= MAX_BYTES:
                CARPETA_PC.mkdir(parents=True, exist_ok=True)
                destino = CARPETA_PC / p.name
                if p.resolve() != destino.resolve():
                    shutil.copy2(p, destino)
                return {"tipo": "imagen" if p.suffix.lower() in IMAGENES else "archivo", "ruta": str(destino), "nombre": p.name}
        return None  # solo carpetas
    if c is not None and hasattr(c, "save"):  # imagen (captura de pantalla, «copiar imagen»)
        CARPETA_PC.mkdir(parents=True, exist_ok=True)
        nombre = "imagen-%s.png" % time.strftime("%Y%m%d-%H%M%S")
        c.save(CARPETA_PC / nombre, "PNG")
        return {"tipo": "imagen", "ruta": str(CARPETA_PC / nombre), "nombre": nombre}
    texto = _texto_actual()
    if texto.strip():
        return {"tipo": "texto", "texto": texto[:200000]}
    return None


def _vigilar() -> None:
    visto = _u32.GetClipboardSequenceNumber()
    while True:
        time.sleep(0.8)
        sec = _u32.GetClipboardSequenceNumber()
        if sec == visto:
            continue
        visto = sec
        if sec == _secuencia_propia or not activo():
            continue
        try:
            item = _leer_pc()
        except Exception:  # noqa: BLE001 - un formato raro no tumba la vigilancia
            item = None
        if item:
            with _lock:
                item["id"] = max(_ultimo["id"] + 1, int(time.time()))  # no retrocede aunque Matick se reinicie
                item["t"] = time.time()
                _ultimo.clear()
                _ultimo.update(item)


def iniciar() -> None:
    threading.Thread(target=_vigilar, daemon=True, name="portapapeles-pc").start()


def publicar_archivo(nombre: str, datos: bytes) -> dict[str, Any]:
    """Desde Matick en la PC: deja un archivo listo para que el celular lo reciba (como si lo hubieras copiado)."""
    limpio = "".join(ch for ch in Path(nombre or "archivo").name if ch not in '<>:"/\\|?*').strip() or "archivo"
    CARPETA_PC.mkdir(parents=True, exist_ok=True)
    destino = CARPETA_PC / limpio
    destino.write_bytes(datos)
    item = {"tipo": "imagen" if destino.suffix.lower() in IMAGENES else "archivo", "ruta": str(destino), "nombre": limpio}
    with _lock:
        item["id"] = max(_ultimo["id"] + 1, int(time.time()))  # no retrocede aunque Matick se reinicie
        item["t"] = time.time()
        _ultimo.clear()
        _ultimo.update(item)
    return item


def ultimo(desde: int) -> dict[str, Any]:
    with _lock:
        return dict(_ultimo) if _ultimo.get("id", 0) > desde else {"id": _ultimo.get("id", 0)}


def guardar_del_celular(nombre: str, datos: bytes) -> Path:
    limpio = "".join(ch for ch in Path(nombre or "archivo").name if ch not in '<>:"/\\|?*').strip() or "archivo"
    CARPETA_CEL.mkdir(parents=True, exist_ok=True)
    destino = CARPETA_CEL / limpio
    if destino.exists():
        destino = CARPETA_CEL / ("%s-%s%s" % (destino.stem, time.strftime("%H%M%S"), destino.suffix))
    destino.write_bytes(datos)
    return destino


def poner_en_pc(item: dict[str, Any]) -> str:
    """Pone en el portapapeles de Windows lo que copió el celular."""
    global _secuencia_propia
    if not activo():
        raise ValueError("El portapapeles compartido está apagado en Matick Studio LM.")
    tipo = item.get("tipo")
    if tipo == "texto":
        _poner(CF_UNICODETEXT, (str(item.get("texto") or "") + "\0").encode("utf-16-le"))
        hecho = "texto"
    else:
        ruta = Path(str(item.get("ruta") or ""))
        if not ruta.is_file() or not ruta.resolve().is_relative_to(CARPETA_CEL.resolve()):
            raise ValueError("Archivo del celular no encontrado.")
        if tipo == "imagen":
            from PIL import Image
            buf = io.BytesIO()
            with Image.open(ruta) as im:
                im.convert("RGB").save(buf, "BMP")
            _poner(CF_DIB, buf.getvalue()[14:])  # el DIB es el BMP sin su cabecera de archivo
            hecho = "imagen"
        else:  # video u otro archivo: como si se copiara en el Explorador (se pega con Ctrl+V)
            lista = (str(ruta) + "\0\0").encode("utf-16-le")
            cabecera = ctypes.c_uint32(20).value.to_bytes(4, "little") + bytes(8) + bytes(4) + (1).to_bytes(4, "little")
            _poner(CF_HDROP, cabecera + lista)
            hecho = "archivo"
    _secuencia_propia = _u32.GetClipboardSequenceNumber()
    return hecho
