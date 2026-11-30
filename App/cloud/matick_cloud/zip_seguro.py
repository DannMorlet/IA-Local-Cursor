"""Extracción acotada de ZIP de motores descargados."""
from __future__ import annotations

import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

MAX_ENTRIES = 100_000
MAX_UNCOMPRESSED_BYTES = 16 * 1024**3
MIN_FREE_SPACE_MARGIN = 128 * 1024**2
_DISPOSITIVOS_WINDOWS = {"CON", "PRN", "AUX", "NUL"} | {
    "%s%d" % (prefijo, numero)
    for prefijo in ("COM", "LPT")
    for numero in range(1, 10)
}


def _partes_seguras(nombre: str) -> tuple[str, ...]:
    if not nombre or "\x00" in nombre:
        raise ValueError("El ZIP contiene un nombre de archivo inválido.")
    windows = PureWindowsPath(nombre)
    normalizado = nombre.replace("\\", "/")
    posix = PurePosixPath(normalizado)
    partes = posix.parts
    if windows.drive or windows.root or posix.is_absolute() or not partes:
        raise ValueError("El ZIP contiene una ruta absoluta; se canceló la instalación.")
    if any(
        parte in {"", ".", ".."}
        or ":" in parte
        or parte.endswith((" ", "."))
        or parte.split(".", 1)[0].upper() in _DISPOSITIVOS_WINDOWS
        for parte in partes
    ):
        raise ValueError("El ZIP contiene una ruta que sale de la carpeta de instalación.")
    return partes


def extraer_zip_seguro(archivo: zipfile.ZipFile, destino: str | Path) -> list[Path]:
    """Extrae entradas normales y rechaza traversal, ADS, duplicados y enlaces simbólicos."""
    raiz = Path(destino).resolve()
    entradas: list[tuple[zipfile.ZipInfo, tuple[str, ...], bool]] = []
    nombres: set[str] = set()

    lista = archivo.infolist()
    if len(lista) > MAX_ENTRIES:
        raise ValueError("El ZIP tiene demasiadas entradas; se canceló la instalación.")
    total = 0
    for info in lista:
        if info.file_size < 0:
            raise ValueError("El ZIP declara un tamaño de archivo inválido.")
        total += info.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("El ZIP supera el límite de tamaño descomprimido permitido.")
        partes = _partes_seguras(info.filename)
        modo = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(modo):
            raise ValueError("El ZIP contiene un enlace simbólico; se canceló la instalación.")
        es_directorio = info.is_dir() or stat.S_ISDIR(modo)
        clave = "/".join(partes).casefold()
        if clave in nombres:
            raise ValueError("El ZIP contiene nombres duplicados o ambiguos.")
        nombres.add(clave)

        ruta = raiz.joinpath(*partes)
        try:
            ruta.resolve().relative_to(raiz)
        except (OSError, ValueError) as exc:
            raise ValueError("El ZIP contiene una ruta fuera de la carpeta de instalación.") from exc

        cursor = raiz
        for parte in partes:
            cursor = cursor / parte
            if cursor.is_symlink() or getattr(cursor, "is_junction", lambda: False)():
                raise ValueError("La carpeta de instalación contiene un enlace de ruta; se canceló.")
        entradas.append((info, partes, es_directorio))

    raiz.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(raiz.anchor or raiz).free < total + MIN_FREE_SPACE_MARGIN:
        raise ValueError("No hay espacio libre suficiente para instalar este motor con seguridad.")
    raiz.mkdir(parents=True, exist_ok=True)
    escritos: list[Path] = []
    for info, partes, es_directorio in entradas:
        ruta = raiz.joinpath(*partes)
        if es_directorio:
            ruta.mkdir(parents=True, exist_ok=True)
            continue
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with archivo.open(info) as origen, ruta.open("wb") as salida:
            shutil.copyfileobj(origen, salida, length=1 << 20)
        escritos.append(ruta)
    return escritos
