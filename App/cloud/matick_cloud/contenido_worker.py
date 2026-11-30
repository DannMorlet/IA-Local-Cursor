"""Proceso aparte (prioridad baja) que lee el texto de documentos y código y llena el índice de contenido.

Se ejecuta como `python -m matick_cloud.contenido_worker <raíz de Matick>`. Va en otro proceso porque extraer texto de PDF/DOCX
consume CPU de Python y así no frena al servidor ni al chat; usa varios procesos de trabajo y cede el paso mientras el modelo responde.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from pathlib import Path

from . import gpu_ram_tuner
from .lector import ATTR_NUBE, DOC_EXT, LIMITE_DEFECTO, LIMITE_EXT, PROTEGIDO, TEXTO_EXT, extraer

TEXTO_MAX = 3 << 20
DOC_MAX = 25 << 20
BYTES_MAX = 6 << 30


def bajar_prioridad() -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
        except Exception:  # noqa: BLE001
            pass


def leer(item: tuple) -> tuple:
    _id, ruta, ext, tam, mtime = item
    try:
        if PROTEGIDO.search(ruta) or (os.stat(ruta).st_file_attributes & ATTR_NUBE):
            return _id, mtime, tam, ""
        return _id, mtime, tam, extraer(ruta, ext, tam, LIMITE_EXT.get(ext, LIMITE_DEFECTO))
    except Exception:  # noqa: BLE001 - ilegible: se anota para no reintentarlo
        return _id, mtime, tam, ""


def _pausado(carpeta: Path) -> bool:
    try:
        return time.time() < float((carpeta / "pausa-contenido.txt").read_text())
    except (OSError, ValueError):
        return False


def _sin_servidor(carpeta: Path) -> bool:
    """True si el servidor de Matick lleva más de 60 s sin dar señales (se cerró): este proceso debe terminar."""
    try:
        return time.time() - float((carpeta / "latido.txt").read_text()) > 60
    except (OSError, ValueError):
        return False


def _filas_pendientes(con: sqlite3.Connection, exts: list[str]) -> list[tuple]:
    marks = ",".join("?" * len(exts))
    filas = con.execute(
        "SELECT a.id,a.ruta,a.ext,a.tam,a.mtime FROM archivos a LEFT JOIN contenido_meta m ON m.id=a.id "
        "WHERE a.es_dir=0 AND a.prio>=0 AND a.ext IN (%s) AND a.tam BETWEEN 1 AND ? "
        "AND (m.id IS NULL OR m.mtime!=a.mtime OR m.tam!=a.tam) "
        "ORDER BY a.prio DESC, a.mtime DESC LIMIT 800000" % marks,
        exts + [DOC_MAX],
    ).fetchall()
    return [f for f in filas if f[3] <= (DOC_MAX if f[2] in DOC_EXT else TEXTO_MAX)]


def _volcar_lote(con: sqlite3.Connection, lote_texto: list[tuple],
                  lote_meta: list[tuple], hechos: int) -> None:
    if lote_meta:
        con.executemany("DELETE FROM contenido WHERE rowid=?", [(row[0],) for row in lote_meta])
        if lote_texto:
            con.executemany("INSERT OR REPLACE INTO contenido(rowid, texto) VALUES(?,?)", lote_texto)
        con.executemany("INSERT OR REPLACE INTO contenido_meta(id,mtime,tam) VALUES(?,?,?)", lote_meta)
    con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('contenido_hechos', ?)", (str(hechos),))
    con.commit()


def main(raiz: str) -> int:
    bajar_prioridad()
    carpeta = Path(raiz) / "datos" / "indice-archivos"
    con = sqlite3.connect(carpeta / "archivos.db", timeout=60)
    gpu_ram_tuner.optimizar_sqlite_dram(con, mmap_bytes=536_870_912, cache_kib=65_536)
    exts = sorted(TEXTO_EXT | DOC_EXT)
    filas = _filas_pendientes(con, exts)
    con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('contenido_pendiente', ?)", (str(len(filas)),))
    con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('contenido_hechos', '0')")
    con.commit()
    trabajadores = max(2, min(6, (os.cpu_count() or 6) // 2))
    pool = ProcessPoolExecutor(max_workers=trabajadores, initializer=bajar_prioridad)
    pendientes: set = set()
    lote_texto: list[tuple] = []
    lote_meta: list[tuple] = []
    leidos = hechos = 0
    it = iter(filas)
    agotado = False

    def volcar() -> None:
        _volcar_lote(con, lote_texto, lote_meta, hechos)
        lote_texto.clear()
        lote_meta.clear()

    try:
        while True:
            if (carpeta / "parar-contenido.txt").exists() or _sin_servidor(carpeta):
                break
            while _pausado(carpeta):
                time.sleep(1.0)
            while not agotado and len(pendientes) < trabajadores * 24 and leidos < BYTES_MAX:
                try:
                    item = next(it)
                except StopIteration:
                    agotado = True
                    break
                pendientes.add(pool.submit(leer, item))
                leidos += item[3]
            if not pendientes:
                break
            listos, pendientes = wait(pendientes, timeout=1.0, return_when=FIRST_COMPLETED)
            for f in listos:
                _id, mtime, tam, texto = f.result()
                lote_meta.append((_id, mtime, tam))
                if texto.strip():
                    lote_texto.append((_id, texto))
                hechos += 1
            if len(lote_meta) >= 600:
                volcar()
        volcar()
        if not (carpeta / "parar-contenido.txt").exists():
            con.execute("DELETE FROM contenido_meta WHERE id NOT IN (SELECT id FROM archivos)")
            con.execute("DELETE FROM contenido WHERE rowid NOT IN (SELECT id FROM contenido_meta)")
            con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('contenido_pendiente', '0')")
            con.commit()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
