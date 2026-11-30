from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import pdf_matick


class PdfMatickTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pedido = {
            "paginas": 3,
            "tema": "Ecosistemas de agua",
            "texto": "Haz un PDF sobre ecosistemas de agua",
            "referencias": "",
            "preferencias": "",
        }

    def test_detector_accepts_two_thousand_page_books(self) -> None:
        pedido = pdf_matick.detectar("Crea un PDF de 2000 páginas sobre la historia de México")

        self.assertIsNotNone(pedido)
        self.assertEqual(pedido["paginas"], 2000)

    def test_retrieved_temporary_context_is_added_to_page_prompt(self) -> None:
        class FakePdf:
            pages_count = 1

            def output(self, path: str) -> None:
                Path(path).write_bytes(b"test pdf")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            prompt = []
            documento = {"titulo": "Historia", "secciones": [{"titulo": "Introducción"}]}
            with (
                patch.object(pdf_matick, "CARPETA", root / "pdfs"),
                patch.object(pdf_matick, "VISTAS", root / "vistas"),
                patch.object(pdf_matick, "_indice", return_value=documento),
                patch.object(pdf_matick, "investigar", return_value={
                    "urls": {}, "solicitud": "",
                    "privado": False, "web": False, "ficcion": False,
                }),
                patch.object(pdf_matick, "_pedir", side_effect=lambda _s, _m, _p, texto, _a=None: prompt.append(texto) or
                             ("Este texto de prueba explica el contexto con suficiente detalle. " * 12)),
                patch.object(pdf_matick, "_armar_pdf", return_value=FakePdf()),
                patch.object(pdf_matick, "_auditar_pdf_archivo",
                             return_value={"flojas": [], "ocupacion_ultima": 1.0}),
                patch.object(pdf_matick, "renderizar_paginas", return_value=[]),
                patch.object(pdf_matick.recursos, "prioridad", return_value=False),
            ):
                pdf_matick._generar(
                    None, "modelo", {}, self.pedido, recuperar_contexto=lambda _q: "Hito recuperado del RAG.",
                )

        # Ahora antes de las páginas hay una consulta de plan de fuentes; el contexto va en el prompt de página.
        con_contexto = [p for p in prompt if "CONTEXTO RECUPERADO DEL RAG TEMPORAL" in p]
        self.assertTrue(con_contexto, "ningún prompt recibió el contexto recuperado")
        self.assertIn("Hito recuperado del RAG.", con_contexto[0])

    def test_indice_sanitizes_and_limits_visual_map(self) -> None:
        respuesta = {
            "titulo": "Ecosistemas de agua",
            "mapa": {
                "centro": "  Ecosistemas   acuáticos ",
                "nodos": [
                    {"titulo": "Hábitats", "relacion": "Dónde vive cada especie"},
                    {"titulo": "Hábitats", "relacion": "Duplicado"},
                    {"titulo": "Especies", "relacion": "Seres vivos"},
                    {"titulo": "Equilibrio", "relacion": "Relaciones naturales"},
                    {"titulo": "Conservación", "relacion": "Protección del entorno"},
                    {"titulo": "Extra", "relacion": "No debe agregarse"},
                ],
            },
            "secciones": [{"titulo": "Introducción"}, {"titulo": "Conclusión"}],
        }
        with patch.object(pdf_matick, "_pedir", return_value=json.dumps(respuesta)):
            documento = pdf_matick._indice(None, "local", {}, self.pedido)

        self.assertEqual(documento["mapa"]["centro"], "Ecosistemas acuáticos")
        self.assertEqual(
            [nodo["titulo"] for nodo in documento["mapa"]["nodos"]],
            ["Hábitats", "Especies", "Equilibrio", "Conservación"],
        )

    def test_indice_falls_back_to_section_titles_for_incomplete_map(self) -> None:
        respuesta = {
            "mapa": {"centro": "Ecosistemas", "nodos": [{"titulo": "Hábitats", "relacion": "Entornos"}]},
            "secciones": [{"titulo": "Introducción"}, {"titulo": "Cadenas alimentarias"}],
        }
        with patch.object(pdf_matick, "_pedir", return_value=json.dumps(respuesta)):
            documento = pdf_matick._indice(None, "local", {}, self.pedido)

        self.assertEqual(
            [nodo["titulo"] for nodo in documento["mapa"]["nodos"]],
            ["Introducción", "Cadenas alimentarias"],
        )

    def test_cover_pdf_includes_center_and_connected_ideas(self) -> None:
        try:
            import pypdfium2
        except ImportError:
            self.skipTest("La comprobación visual requiere pypdfium2, opcional en el runtime portable.")

        documento = {
            "titulo": "Ecosistemas de agua",
            "subtitulo": "Relaciones que sostienen la vida",
            "tema": "biología",
            "mapa": {
                "centro": "Ecosistemas acuáticos",
                "nodos": [
                    {"titulo": "Hábitats", "relacion": "Espacios naturales"},
                    {"titulo": "Especies", "relacion": "Seres vivos"},
                    {"titulo": "Equilibrio", "relacion": "Relaciones entre especies"},
                    {"titulo": "Conservación", "relacion": "Protección del entorno"},
                ],
            },
        }
        secciones = [{
            "titulo": "Introducción",
            "texto": "Los ecosistemas acuáticos reúnen organismos y condiciones ambientales que interactúan. "
                     "El agua dulce y salada crea hábitats diferentes, y su conservación mantiene el equilibrio.",
        }]

        pdf = pdf_matick._armar_pdf(documento, secciones, 1.0)
        with pypdfium2.PdfDocument(bytes(pdf.output())) as generado:
            portada = generado[0]
            texto = " ".join(portada.get_textpage().get_text_range().split())
            imagen = portada.render(scale=1).to_pil()

        self.assertGreater(imagen.width, 0)
        self.assertIn("CONCEPTO CENTRAL", texto)
        self.assertIn("Ecosistemas acuáticos", texto)
        self.assertIn("Hábitats", texto)
        self.assertIn("Conservación", texto)


if __name__ == "__main__":
    unittest.main()
