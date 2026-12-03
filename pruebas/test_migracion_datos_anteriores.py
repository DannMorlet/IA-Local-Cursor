"""Las bibliotecas sintéticas de versiones anteriores se conservan al abrirse."""
import hashlib
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from motor.herramientas import Memoria
from motor.lecciones import Lecciones, _clave


class MigracionDatosAnterioresTest(unittest.TestCase):
    def test_biblioteca_antigua_agrega_actividad_y_conserva_todas_las_lecciones(self):
        with tempfile.TemporaryDirectory(prefix="tal-migracion-lecciones-") as tmp:
            raiz = Path(tmp)
            fixture = raiz / "perfil-version-anterior" / "lecciones.sqlite3"
            copia = raiz / "perfil-nuevo" / "lecciones.sqlite3"
            fixture.parent.mkdir(parents=True)
            copia.parent.mkdir(parents=True)
            modelo = raiz / "Tal-sintetico.gguf"
            modelo.write_bytes("modelo sintético para migración".encode("utf-8"))
            sha_actual = hashlib.sha256(modelo.read_bytes()).hexdigest()
            sha_anterior = "a" * 64
            filas = [
                (sha_actual, _clave("¿Dónde vive la prueba?"), "¿Dónde vive la prueba?", "En perfil local.", "Pregunta: ¿Dónde vive la prueba?\nTal: ", b"adaptador actual"),
                (sha_anterior, _clave("¿Qué conserva el perfil viejo?"), "¿Qué conserva el perfil viejo?", "Su otra lección.", "Pregunta: ¿Qué conserva el perfil viejo?\nTal: ", b"adaptador anterior"),
            ]
            with closing(sqlite3.connect(fixture)) as db, db:
                db.execute(
                    "CREATE TABLE lecciones (sha TEXT NOT NULL, clave TEXT NOT NULL, pregunta TEXT NOT NULL, respuesta TEXT NOT NULL, prompt TEXT NOT NULL, adaptador BLOB NOT NULL, PRIMARY KEY(sha,clave))"
                )
                db.executemany("INSERT INTO lecciones VALUES(?,?,?,?,?,?)", filas)
            shutil.copy2(fixture, copia)
            hash_fixture = hashlib.sha256(fixture.read_bytes()).hexdigest()

            biblioteca = Lecciones(modelo, copia.parent, sha_actual)
            lecciones_actuales = biblioteca.listar()
            self.assertEqual(
                [(leccion["pregunta"], leccion["respuesta"]) for leccion in lecciones_actuales],
                [(filas[0][2], filas[0][3])],
            )
            self.assertFalse(lecciones_actuales[0]["retirada"])
            with closing(sqlite3.connect(copia)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(
                    db.execute("SELECT sha,clave,pregunta,respuesta,prompt,adaptador FROM lecciones ORDER BY sha").fetchall(),
                    sorted(filas, key=lambda fila: fila[0]),
                )
                self.assertIn(
                    "actividad_lecciones",
                    {fila[0] for fila in db.execute("SELECT name FROM sqlite_master WHERE type='table'")},
                )
            self.assertEqual(hashlib.sha256(fixture.read_bytes()).hexdigest(), hash_fixture)

    def test_memoria_antigua_agrega_columnas_y_conserva_acceso_y_registros(self):
        with tempfile.TemporaryDirectory(prefix="tal-migracion-memoria-") as tmp:
            raiz = Path(tmp)
            fixture = raiz / "perfil-version-anterior" / "memoria.sqlite3"
            copia = raiz / "perfil-nuevo" / "memoria.sqlite3"
            fixture.parent.mkdir(parents=True)
            copia.parent.mkdir(parents=True)
            frase = "frase local para migración"
            sal = b"tal-migracion-01"
            with closing(sqlite3.connect(fixture)) as db, db:
                db.execute("CREATE TABLE perfil(id INTEGER PRIMARY KEY CHECK(id=1), sal BLOB, firma BLOB)")
                db.execute("CREATE TABLE recuerdos(clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
                db.execute("INSERT INTO perfil VALUES(1,?,?)", (sal, Memoria.firma(frase, sal)))
                db.execute("INSERT INTO recuerdos(clave,valor) VALUES(?,?)", ("proyecto", "dato antiguo conservado"))
            shutil.copy2(fixture, copia)
            hash_fixture = hashlib.sha256(fixture.read_bytes()).hexdigest()

            memoria = Memoria(copia)
            try:
                self.assertTrue(memoria.registrado())
                self.assertTrue(memoria.entrar(frase))
                self.assertEqual(memoria.consultar("proyecto"), "dato antiguo conservado")
                legado = memoria.consultar_con_procedencia("proyecto")
                self.assertEqual(legado["origen"], "propietario")
                self.assertEqual(legado["actualizado_utc"], "")
                memoria.guardar("nueva clave", "nuevo valor")
                self.assertEqual(memoria.consultar("nueva clave"), "nuevo valor")
                columnas = {fila[1] for fila in memoria.db.execute("PRAGMA table_info(recuerdos)")}
                self.assertTrue({"origen", "actualizado_utc"}.issubset(columnas))
                self.assertEqual(memoria.db.execute("SELECT COUNT(*) FROM recuerdos").fetchone()[0], 2)
                self.assertEqual(memoria.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            finally:
                memoria.db.close()
            self.assertEqual(hashlib.sha256(fixture.read_bytes()).hexdigest(), hash_fixture)


if __name__ == "__main__":
    unittest.main()
