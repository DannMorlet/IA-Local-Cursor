"""La bitácora de Tal registra actividad, no contenido privado de lecciones."""
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from motor.bitacora import registrar_lecciones
from motor.lecciones import Lecciones, _clave


class BitacoraPrivacidadTest(unittest.TestCase):
    def test_registra_estado_sin_publicar_pregunta_ni_respuesta(self):
        with tempfile.TemporaryDirectory(prefix="tal-bitacora-privacidad-") as tmp:
            raiz = Path(tmp)
            modelo = raiz / "Tal.gguf"
            modelo.write_bytes(b"modelo sintetico")
            huella = hashlib.sha256(modelo.read_bytes()).hexdigest()
            lecciones = Lecciones(modelo, raiz / "datos", huella)
            lecciones._con().close()

            pregunta_privada = "MARCADOR_PRIVADO_PREGUNTA_72C8"
            respuesta_privada = "MARCADOR_PRIVADO_RESPUESTA_91AF"
            prompt = f"Pregunta: {pregunta_privada}\nTal: "
            with closing(lecciones._con()) as con, con:
                con.execute(
                    "INSERT INTO lecciones VALUES(?,?,?,?,?,?)",
                    (huella, _clave(pregunta_privada), pregunta_privada, respuesta_privada, prompt, b"adapter sintetico"),
                )
                con.execute("INSERT INTO actividad_lecciones(momento,tipo) VALUES(?,?)", ("2026-12-03 12:00:00", "alta"))
                con.execute("INSERT INTO actividad_lecciones(momento,tipo) VALUES(?,?)", ("2026-12-03 12:00:01", "restauracion_respaldo"))

            diario = raiz / "BITACORA.md"
            registrar_lecciones(lecciones.db, diario)
            texto = diario.read_text(encoding="utf-8")
            self.assertNotIn(pregunta_privada, texto)
            self.assertNotIn(respuesta_privada, texto)
            self.assertIn("aprendió una lección nueva", texto)
            self.assertIn("restauró lecciones desde una copia de seguridad", texto)
            self.assertIn("No se copiaron preguntas ni respuestas al registro.", texto)

            registrar_lecciones(lecciones.db, diario)
            self.assertEqual(diario.read_text(encoding="utf-8"), texto)


if __name__ == "__main__":
    unittest.main()
