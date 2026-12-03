"""Publica en Markdown las lecciones confirmadas desde el último trabajo en Tal."""
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3


def registrar_hito(base: Path, diario: Path, identificador: str, mensaje: str) -> None:
    """Comparte el bloqueo de escritura con el taller y evita duplicados tras un cierre."""
    with closing(sqlite3.connect(base, timeout=15)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TABLE IF NOT EXISTS hitos_tal (id TEXT PRIMARY KEY)")
        clave = str(diario.resolve()) + "#" + identificador
        if con.execute("SELECT 1 FROM hitos_tal WHERE id=?", (clave,)).fetchone():
            return
        marca = f"<!-- trabajo-tal:{identificador} -->"
        historia = diario.read_text(encoding="utf-8-sig") if diario.exists() else ""
        if marca not in historia:
            with diario.open("a", encoding="utf-8") as f:
                if f.tell() == 0:
                    f.write("# Bitácora de Tal\n")
                fecha = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z")
                f.write(f"\n- **{fecha}** · {mensaje} {marca}\n")
                f.flush()
                os.fsync(f.fileno())
        con.execute("INSERT INTO hitos_tal VALUES (?)", (clave,))


def registrar_lecciones(base: Path, diario: Path) -> None:
    if not base.exists():
        return
    with closing(sqlite3.connect(base, timeout=15)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TABLE IF NOT EXISTS bitacora_publicada (ruta TEXT PRIMARY KEY, ultimo INTEGER NOT NULL)")
        ruta = str(diario.resolve())
        ultimo = con.execute("SELECT ultimo FROM bitacora_publicada WHERE ruta=?", (ruta,)).fetchone()
        eventos = con.execute("SELECT id,momento,tipo FROM actividad_lecciones WHERE id>? ORDER BY id",
                              (ultimo[0] if ultimo else 0,)).fetchall()
        if not eventos:
            return
        historia = diario.read_text(encoding="utf-8-sig") if diario.exists() else "# Bitácora de Tal\n"
        with diario.open("a", encoding="utf-8") as f:
            if f.tell() == 0:
                f.write(historia)
            indice = 0
            while indice < len(eventos):
                numero, momento, tipo = eventos[indice]
                if tipo == "lote":
                    fin = indice + 1
                    while fin < len(eventos) and eventos[fin][2] == "lote":
                        fin += 1
                    ultimo = eventos[fin - 1][0]
                    marca = f"<!-- leccion-lote:{numero}-{ultimo} -->"
                    if marca not in historia:
                        f.write(
                            f"\n- **{momento} UTC** · Tal guardó {fin - indice} lecciones confirmadas "
                            f"desde un archivo de ejemplos. No se copiaron preguntas ni respuestas. {marca}\n"
                        )
                    indice = fin
                    continue
                marca = f"<!-- leccion:{momento}:{numero} -->"
                if marca not in historia:
                    if tipo == "correccion":
                        accion = "corrigió una lección"
                        detalle = "Generó la respuesta completa antes de guardar el ajuste."
                    elif tipo == "restauracion_respaldo":
                        accion = "restauró lecciones desde una copia de seguridad"
                        detalle = "No se copiaron preguntas ni respuestas al registro."
                    else:
                        accion = "aprendió una lección nueva"
                        detalle = "Generó la respuesta completa antes de guardar el ajuste."
                    f.write(f"\n- **{momento} UTC** · Tal {accion}. {detalle} {marca}\n")
                indice += 1
            f.flush()
            os.fsync(f.fileno())
        con.execute("INSERT OR REPLACE INTO bitacora_publicada VALUES (?,?)", (ruta, eventos[-1][0]))
