"""Retiro reversible de lecciones y linaje opaco de trabajos futuros."""
import hashlib
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from motor.entrenamiento_continuo import _pares_aprobados
from motor.lecciones import Lecciones, _clave


class RetiroLeccionesTest(unittest.TestCase):
    def test_excluye_de_trabajos_futuros_y_reporta_versiones_anteriores(self):
        with tempfile.TemporaryDirectory(prefix="tal-retiro-lecciones-") as tmp:
            root = Path(tmp)
            modelo = root / "Tal.gguf"
            modelo.write_bytes(b"modelo de prueba")
            sha = hashlib.sha256(modelo.read_bytes()).hexdigest()
            datos = root / "datos"
            lib = Lecciones(modelo, datos, sha)
            pregunta, respuesta = "¿Marcador privado de retiro?", "Respuesta privada de retiro."
            with closing(lib._con()) as con, con:
                con.execute("INSERT INTO lecciones VALUES(?,?,?,?,?,?)",
                            (sha, _clave(pregunta), pregunta, respuesta, f"Pregunta: {pregunta}\nTal: ", b"adapter"))
            lesson = lib.listar()[0]
            lesson_id = lesson["id"]
            corpus = [{"pregunta": f"Pregunta de corpus {i}", "respuesta": f"Respuesta {i}"} for i in range(4)]
            meta = {"tal.corpus_jsonl": json.dumps(corpus)}
            pares_antes, resumen_antes = _pares_aprobados(meta, sha, datos)
            self.assertEqual(resumen_antes["lecciones_aprobadas"], 1)
            self.assertEqual(resumen_antes["lecciones_ids"], [lesson_id])
            self.assertIn((pregunta, respuesta), pares_antes)

            jobs = datos / "entrenamiento_continuo" / "jobs"
            actual_id, legacy_id, unreadable_id, invalid_id = "a" * 32, "b" * 32, "c" * 32, "d" * 32
            for job_id in (actual_id, legacy_id, unreadable_id, invalid_id):
                (jobs / job_id).mkdir(parents=True)
            (jobs / actual_id / "manifest.json").write_text(json.dumps({
                "id": actual_id, "dataset_sha256": "d" * 64, "lecciones_aprobadas": 1,
                "lecciones_ids": [lesson_id],
            }), encoding="utf-8")
            (jobs / legacy_id / "manifest.json").write_text(json.dumps({
                "id": legacy_id, "dataset_sha256": "e" * 64, "lecciones_aprobadas": 2,
            }), encoding="utf-8")
            (jobs / unreadable_id / "manifest.json").write_text("{ manifiesto cortado", encoding="utf-8")
            (jobs / invalid_id / "manifest.json").write_text(json.dumps(["formato", "inválido"]), encoding="utf-8")

            retiro = lib.cambiar_estado_futuro_entrenamiento(lesson_id, True)
            self.assertTrue(retiro["retirada"])
            self.assertEqual([x["id"] for x in retiro["versiones_anteriores"]], [actual_id])
            self.assertEqual([x["id"] for x in retiro["versiones_anteriores_sin_detalle_por_leccion"]], [legacy_id])
            self.assertEqual({x["id"] for x in retiro["manifiestos_no_legibles"]}, {unreadable_id, invalid_id})
            pares_despues, resumen_despues = _pares_aprobados(meta, sha, datos)
            self.assertNotIn((pregunta, respuesta), pares_despues)
            self.assertEqual(len(pares_despues), 4)
            self.assertEqual(resumen_despues["lecciones_ids"], [])
            self.assertEqual(lib.listar()[0]["retirada"], True)

            # La respuesta guardada sigue disponible; el retiro controla solo el aprendizaje futuro.
            lib._cargar = lambda: None
            lib._deserializar = lambda _: "adapter"
            lib._generar = lambda *args, **kwargs: (respuesta, True)
            self.assertEqual(lib.responder(pregunta), respuesta)

            reactivacion = lib.cambiar_estado_futuro_entrenamiento(lesson_id, False)
            self.assertFalse(reactivacion["retirada"])
            pares_reactivados, resumen_reactivado = _pares_aprobados(meta, sha, datos)
            self.assertIn((pregunta, respuesta), pares_reactivados)
            self.assertEqual(resumen_reactivado["lecciones_ids"], [lesson_id])
            self.assertFalse(lib.listar()[0]["retirada"])

    def test_ensenar_de_nuevo_reactiva_la_leccion_sin_cambiar_su_id(self):
        with tempfile.TemporaryDirectory(prefix="tal-retiro-reactiva-") as tmp:
            root = Path(tmp)
            modelo = root / "Tal.gguf"
            modelo.write_bytes(b"modelo de prueba")
            sha = hashlib.sha256(modelo.read_bytes()).hexdigest()
            lib = Lecciones(modelo, root / "datos", sha)
            pregunta, anterior, nueva = "¿Pregunta repetida?", "Respuesta anterior.", "Respuesta corregida."
            with closing(lib._con()) as con, con:
                con.execute("INSERT INTO lecciones VALUES(?,?,?,?,?,?)",
                            (sha, _clave(pregunta), pregunta, anterior, f"Pregunta: {pregunta}\nTal: ", b"adapter"))
            lesson_id = lib.listar()[0]["id"]
            lib.cambiar_estado_futuro_entrenamiento(lesson_id, True)
            lib._cargar = lambda: None
            lib._deserializar = lambda _: "adapter"
            lib._ajustar = lambda *_: "adapter-nuevo"
            lib._serializar = lambda _: b"adapter-nuevo"
            salidas = iter([(anterior, True), (nueva, True)])
            lib._generar = lambda *args, **kwargs: next(salidas)
            resultado = lib.entrenar(pregunta, nueva)
            self.assertEqual(resultado["generada"], nueva)
            actual = lib.listar()[0]
            self.assertEqual(actual["id"], lesson_id)
            self.assertFalse(actual["retirada"])
            self.assertEqual(actual["respuesta"], nueva)


if __name__ == "__main__":
    unittest.main()
