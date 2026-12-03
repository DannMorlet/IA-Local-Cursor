"""La admisión del entrenamiento explica cuándo faltan ejemplos aprobados."""
import tempfile
import unittest
from pathlib import Path

from motor.entrenamiento_continuo import _pares_aprobados


class DatosEntrenamientoTest(unittest.TestCase):
    def test_conjunto_vacio_se_rechaza_antes_de_reservar_un_trabajo(self):
        with tempfile.TemporaryDirectory(prefix="tal-datos-vacios-") as tmp:
            datos = Path(tmp)
            with self.assertRaisesRegex(ValueError, "No hay suficientes ejemplos aprobados"):
                _pares_aprobados({"tal.corpus_jsonl": "[]"}, "a" * 64, datos)
            self.assertEqual(list(datos.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
