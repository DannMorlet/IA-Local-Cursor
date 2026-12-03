"""Copia y restauración no destructiva de la biblioteca local de Tal."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from motor.lecciones import Lecciones


class RespaldoLeccionesTest(unittest.TestCase):
    def _perfil(self, root: Path) -> tuple[Lecciones, str, str]:
        modelo = root / "Tal.gguf"
        modelo.write_bytes(b"modelo sintetico para respaldo")
        sha_actual = hashlib.sha256(modelo.read_bytes()).hexdigest()
        sha_anterior = hashlib.sha256(b"otro modelo anterior").hexdigest()
        return Lecciones(modelo, root / "datos", sha_actual), sha_actual, sha_anterior

    @staticmethod
    def _insertar(lecciones: Lecciones, sha: str, pregunta: str, respuesta: str, adapter: bytes) -> None:
        from motor.lecciones import _clave

        prompt = f"Pregunta: {pregunta}\nTal: "
        with closing(lecciones._con()) as con, con:
            con.execute(
                "INSERT INTO lecciones VALUES(?,?,?,?,?,?)",
                (sha, _clave(pregunta), pregunta, respuesta, prompt, adapter),
            )

    def test_exporta_verifica_y_restaura_lecciones_de_varias_huellas(self):
        with tempfile.TemporaryDirectory(prefix="tal-respaldo-lecciones-") as tmp:
            root = Path(tmp)
            lecciones, sha_actual, sha_anterior = self._perfil(root)
            self._insertar(lecciones, sha_actual, "¿Color de prueba?", "Azul sintético.", b"adapter-actual")
            self._insertar(lecciones, sha_anterior, "¿Modelo anterior?", "Respuesta anterior.", b"adapter-anterior")
            id_retirada = next(x["id"] for x in lecciones.listar() if x["pregunta"] == "¿Color de prueba?")
            lecciones.cambiar_estado_futuro_entrenamiento(id_retirada, True)
            with closing(lecciones._con()) as con, con:
                con.execute("INSERT INTO actividad_lecciones(momento,tipo) VALUES(?,?)", ("2026-12-03 00:00:00", "alta"))
                con.execute("INSERT INTO actividad_lecciones(momento,tipo) VALUES(?,?)", ("2026-12-03 00:00:01", "correccion"))

            archivo = root / "Tal-lecciones.talbackup"
            exportado = lecciones.exportar_respaldo(archivo)
            self.assertEqual(exportado["lecciones"], 2)
            self.assertEqual(exportado["lecciones_retiradas"], 1)
            self.assertEqual(exportado["sha256"], hashlib.sha256(archivo.read_bytes()).hexdigest())

            with closing(lecciones._con()) as con, con:
                con.execute("DELETE FROM lecciones")
                con.execute("DELETE FROM estado_leccion")
                con.execute("DELETE FROM actividad_lecciones")
            self.assertEqual(lecciones.listar(), [])

            restaurado = lecciones.restaurar_respaldo(archivo)
            self.assertEqual(restaurado["lecciones_agregadas"], 2)
            self.assertEqual(restaurado["eventos_agregados"], 3)
            self.assertEqual(restaurado["estados_agregados"], 2)
            self.assertEqual(restaurado["lecciones_retiradas_en_respaldo"], 1)
            self.assertTrue(restaurado["fusion_no_destructiva"])
            self.assertEqual(restaurado["sha_tal_en_respaldo"], sha_actual)
            restauradas = lecciones.listar()
            color = next(x for x in restauradas if x["pregunta"] == "¿Color de prueba?")
            self.assertEqual(color["respuesta"], "Azul sintético.")
            self.assertTrue(color["retirada"])
            self.assertEqual(color["id"], id_retirada)
            with closing(lecciones._con()) as con:
                rows = con.execute("SELECT sha,clave,adaptador FROM lecciones ORDER BY sha").fetchall()
                eventos = con.execute("SELECT momento,tipo FROM actividad_lecciones ORDER BY momento").fetchall()
            self.assertEqual(len(rows), 2)
            adapters = {sha: adapter for sha, _, adapter in rows}
            self.assertEqual(adapters[sha_anterior], b"adapter-anterior")
            self.assertEqual(adapters[sha_actual], b"adapter-actual")
            self.assertEqual(eventos[:2], [("2026-12-03 00:00:00", "alta"), ("2026-12-03 00:00:01", "correccion")])

    def test_restaurar_no_reemplaza_una_leccion_actual_con_una_antigua(self):
        with tempfile.TemporaryDirectory(prefix="tal-respaldo-conflicto-") as tmp:
            root = Path(tmp)
            lecciones, sha_actual, _ = self._perfil(root)
            self._insertar(lecciones, sha_actual, "¿Respuesta?", "Versión de respaldo.", b"adapter-viejo")
            archivo = root / "Tal.talbackup"
            lecciones.exportar_respaldo(archivo)

            with closing(lecciones._con()) as con, con:
                con.execute(
                    "UPDATE lecciones SET respuesta=?,adaptador=? WHERE sha=?",
                    ("Versión actual.", b"adapter-nuevo", sha_actual),
                )
            resultado = lecciones.restaurar_respaldo(archivo)
            self.assertEqual(resultado["lecciones_agregadas"], 0)
            actual = lecciones.listar()[0]
            self.assertEqual((actual["pregunta"], actual["respuesta"], actual["retirada"]), ("¿Respuesta?", "Versión actual.", False))

    def test_rechaza_archivo_danado_sin_modificar_la_biblioteca(self):
        with tempfile.TemporaryDirectory(prefix="tal-respaldo-danado-") as tmp:
            root = Path(tmp)
            lecciones, sha_actual, _ = self._perfil(root)
            self._insertar(lecciones, sha_actual, "¿Conservada?", "Sí.", b"adapter")
            archivo = root / "Tal.talbackup"
            lecciones.exportar_respaldo(archivo)
            archivo.write_bytes(b"archivo incompleto")

            with self.assertRaises(ValueError):
                lecciones.restaurar_respaldo(archivo)
            conservada = lecciones.listar()[0]
            self.assertEqual((conservada["pregunta"], conservada["respuesta"], conservada["retirada"]), ("¿Conservada?", "Sí.", False))


    def test_importa_respaldo_legacy_sin_estado_de_retiro(self):
        with tempfile.TemporaryDirectory(prefix="tal-respaldo-legacy-") as tmp:
            root = Path(tmp)
            lecciones, sha_actual, _ = self._perfil(root)
            db = root / "legacy.sqlite3"
            pregunta, respuesta = "¿Dato legado?", "Respuesta anterior."
            from motor.lecciones import _clave
            with closing(sqlite3.connect(db)) as con, con:
                con.execute("CREATE TABLE lecciones (sha TEXT NOT NULL, clave TEXT NOT NULL, pregunta TEXT NOT NULL, respuesta TEXT NOT NULL, prompt TEXT NOT NULL, adaptador BLOB NOT NULL, PRIMARY KEY(sha,clave))")
                con.execute("CREATE TABLE actividad_lecciones (id INTEGER PRIMARY KEY AUTOINCREMENT, momento TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, tipo TEXT NOT NULL)")
                con.execute("INSERT INTO lecciones VALUES(?,?,?,?,?,?)", (sha_actual, _clave(pregunta), pregunta, respuesta, f"Pregunta: {pregunta}\nTal: ", b"adapter-legacy"))
            resumen = Lecciones._resumir_base_respaldo(db)
            manifiesto = {"formato": "matick-tal-lecciones", "version": 1, "creado_utc": "2026-01-01T00:00:00Z",
                          "sha_tal_actual": sha_actual, "bytes_db": db.stat().st_size,
                          "sha256_db": hashlib.sha256(db.read_bytes()).hexdigest(), **resumen}
            manifiesto.pop("lecciones_retiradas")  # Campo agregado después; los respaldos viejos no lo traen.
            archivo = root / "legacy.talbackup"
            with zipfile.ZipFile(archivo, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.write(db, "lecciones.sqlite3")
                z.writestr("manifest.json", json.dumps(manifiesto))
            resultado = lecciones.restaurar_respaldo(archivo)
            self.assertEqual(resultado["lecciones_agregadas"], 1)
            registrada = lecciones.listar()[0]
            self.assertEqual((registrada["pregunta"], registrada["respuesta"], registrada["retirada"]), (pregunta, respuesta, False))


if __name__ == "__main__":
    unittest.main()
