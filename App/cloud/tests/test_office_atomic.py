import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from matick_cloud import office_docs


class OfficeAtomicPublicationTests(unittest.TestCase):
    def test_falla_worker_y_no_deja_documento_final_ni_parcial(self):
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "informe.docx"

            def worker(_spec, salida):
                Path(salida).write_bytes(b"zip parcial")
                raise RuntimeError("worker interrumpido")

            with patch.object(office_docs, "_correr_worker", side_effect=worker):
                with self.assertRaisesRegex(RuntimeError, "interrumpido"):
                    office_docs._construir_y_publicar({}, "docx", destino)

            self.assertFalse(destino.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_publica_docx_solo_despues_de_validar_paquete_office(self):
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "informe.docx"

            def worker(_spec, salida):
                with zipfile.ZipFile(salida, "w") as archivo:
                    archivo.writestr("[Content_Types].xml", "<Types/>")
                    archivo.writestr("word/document.xml", "<document/>")
                return {"ok": True}

            with patch.object(office_docs, "_correr_worker", side_effect=worker):
                resultado = office_docs._construir_y_publicar({}, "docx", destino)

            self.assertEqual(resultado, {"ok": True})
            with zipfile.ZipFile(destino) as archivo:
                self.assertIsNone(archivo.testzip())
            self.assertEqual(list(Path(tmp).iterdir()), [destino])

    def test_no_publica_paquete_zip_corrupto_aunque_worker_diga_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "presentacion.pptx"

            def worker(_spec, salida):
                Path(salida).write_bytes(b"no es pptx")
                return {"ok": True}

            with patch.object(office_docs, "_correr_worker", side_effect=worker):
                with self.assertRaisesRegex(ValueError, "archivo de Office no es válido"):
                    office_docs._construir_y_publicar({}, "pptx", destino)

            self.assertFalse(destino.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
