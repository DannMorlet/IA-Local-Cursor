import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from matick_cloud import tal_libros


class TalLibrosTest(unittest.TestCase):
    def test_pregunta_general_sobre_abraham_busca_los_cuatro_libros_y_aliases(self):
        with tempfile.TemporaryDirectory() as temporal:
            carpeta = Path(temporal)
            textos = {
                "BIBLIA REINA VALERA 1960": "Abraham y Abram aparecen en Génesis.",
                "El Libro de Mormón": "El Dios de Abraham hizo convenio con él.",
                "El-Coran-Espanol (optimizado)": "Ibrahim recibió el mensaje.",
                "TORAH-DE YHWH HEBREO-ESPAÑOL": "Avraham salió de su tierra.",
            }
            for obra, texto in textos.items():
                (carpeta / f"{obra}.txt").write_text(texto, encoding="utf-8")
            tal_libros.indexar(carpeta)

            resultado = tal_libros.consultar(carpeta, "¿Quién es Abraham?")

            # La respuesta es un texto entendible (sin encabezados de obra): debe traer el pasaje de cada una.
            for texto in textos.values():
                self.assertIn(texto, resultado)
            self.assertIn("Ibrahim", resultado)
            self.assertIn("Avraham", resultado)

    def test_pregunta_que_nombra_una_obra_no_consulta_las_demas(self):
        with tempfile.TemporaryDirectory() as temporal:
            carpeta = Path(temporal)
            marcas = {
                "BIBLIA REINA VALERA 1960": "Abraham aparece en el pasaje bíblico.",
                "El Libro de Mormón": "Abraham aparece en el pasaje mormón.",
                "El-Coran-Espanol (optimizado)": "Abraham aparece en el pasaje coránico.",
                "TORAH-DE YHWH HEBREO-ESPAÑOL": "Abraham aparece en el pasaje de la Torá.",
            }
            for obra in tal_libros.OBRAS:
                (carpeta / f"{obra}.txt").write_text(marcas[obra], encoding="utf-8")
            tal_libros.indexar(carpeta)

            resultado = tal_libros.consultar(carpeta, "¿Quién es Abraham según la Biblia?")

            self.assertIn(marcas["BIBLIA REINA VALERA 1960"], resultado)
            for obra, marca in marcas.items():
                if obra != "BIBLIA REINA VALERA 1960":
                    self.assertNotIn(marca, resultado)


if __name__ == "__main__":
    unittest.main()
