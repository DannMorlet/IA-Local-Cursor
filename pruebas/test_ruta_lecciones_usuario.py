"""La biblioteca puede guardarse en una carpeta elegida del perfil del usuario."""
import hashlib
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from motor.lecciones import Lecciones, _clave


class RutaLeccionesUsuarioTest(unittest.TestCase):
    def test_guarda_y_recarga_leccion_fuera_del_proyecto(self):
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        temporal_usuario = local / "Temp"
        temporal_usuario.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="tal-lecciones-usuario-", dir=temporal_usuario) as tmp:
            raiz = Path(tmp).resolve()
            proyecto = Path(__file__).resolve().parents[1]
            self.assertNotEqual(raiz, proyecto)
            self.assertFalse(raiz.is_relative_to(proyecto))

            modelo = raiz / "Tal.gguf"
            modelo.write_bytes(b"modelo sintetico")
            huella = hashlib.sha256(modelo.read_bytes()).hexdigest()
            lecciones = Lecciones(modelo, raiz / "Datos elegidos", huella)
            pregunta, respuesta = "¿Marcador de permiso?", "Guardado en perfil de usuario."
            with closing(lecciones._con()) as con, con:
                con.execute(
                    "INSERT INTO lecciones VALUES(?,?,?,?,?,?)",
                    (huella, _clave(pregunta), pregunta, respuesta, f"Pregunta: {pregunta}\nTal: ", b"adapter sintetico"),
                )

            registrada = lecciones.listar()[0]
            self.assertEqual((registrada["pregunta"], registrada["respuesta"], registrada["retirada"]), (pregunta, respuesta, False))
            self.assertRegex(registrada["id"], r"^[0-9a-f]{32}$")
            self.assertTrue((raiz / "Datos elegidos" / "lecciones.sqlite3").is_file())


if __name__ == "__main__":
    unittest.main()
