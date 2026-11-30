from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import adjuntos, freecad_matick


class CadInventorTests(unittest.TestCase):
    def test_ipt_is_classified_and_old_upload_metadata_is_refreshed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            attachment = root / "datos" / "adjuntos" / "2026-11-19" / "0123456789abcdef"
            attachment.mkdir(parents=True)
            source = attachment / "modelo.ipt"
            source.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 24)
            (attachment / "adjunto.json").write_text(json.dumps({
                "id": "0123456789abcdef",
                "nombre": source.name,
                "ruta": str(source),
                "tamano": source.stat().st_size,
                "tipo": "binario",
            }), encoding="utf-8")

            info = adjuntos.obtener(root, "0123456789abcdef")

        self.assertEqual(adjuntos.tipo_de(Path("pieza.ipt")), "cad_inventor")
        self.assertEqual(info["tipo"], "cad_inventor")

    def test_uninspected_ipt_does_not_claim_dimensions(self) -> None:
        result = adjuntos.interpretar({
            "id": "0123456789abcdef",
            "ruta": r"C:\privado\pieza.ipt",
            "nombre": "pieza.ipt",
            "tipo": "cad_inventor",
            "tamano": 20,
        }, con_vision=False)

        self.assertIn("no se extrajeron dimensiones", result["texto"])
        self.assertNotIn("mm (X", result["texto"])

    def test_imported_geometry_includes_evidence_and_explicit_limits(self) -> None:
        result = adjuntos.interpretar({
            "id": "0123456789abcdef",
            "ruta": r"C:\privado\pieza.ipt",
            "nombre": "pieza.ipt",
            "tipo": "cad_inventor",
            "tamano": 20,
        }, con_vision=False, cad_result={
            "bbox_mm": {"x": 140.0, "y": 140.0, "z": 45.0},
            "objects_with_shape": 1,
            "solids": 0,
            "faces": 6,
            "all_shapes_valid": True,
            "fcstd": r"C:\proyectos\pieza.FCStd",
            "step": r"C:\proyectos\pieza.step",
        })

        self.assertIn("140.00 × 140.00 × 45.00 mm", result["texto"])
        self.assertIn("pieza.FCStd", result["texto"])
        self.assertIn("no identifica automáticamente puertos", result["texto"])

    def test_import_rejects_source_outside_private_attachment_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "workspace"
            outside = Path(temp) / "outside.ipt"
            outside.write_bytes(b"not imported")

            with self.assertRaisesRegex(ValueError, "datos\\\\adjuntos"):
                freecad_matick.inspeccionar_ipt(root, [{
                    "id": "outside",
                    "nombre": outside.name,
                    "ruta": str(outside),
                }])


if __name__ == "__main__":
    unittest.main()
