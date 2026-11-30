"""Pruebas unitarias para la Memoria Evolutiva 3D (Blender + FreeCAD) y PDF de Matick Studio LM."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import blender_matick, enlace_movil, freecad_matick, matick_3d_kit, memoria_creativa, pdf_matick, server


class MemoriaCreativaTests(unittest.TestCase):
    def test_pedidos_abiertos_3d_y_freecad(self) -> None:
        self.assertTrue(memoria_creativa.es_pedido_3d_abierto("hazme un modelo 3d"))
        self.assertTrue(memoria_creativa.es_pedido_3d_abierto("sorpréndeme en 3D"))
        self.assertTrue(memoria_creativa.es_pedido_3d_abierto("crea algo bonito en blender"))
        self.assertTrue(memoria_creativa.es_pedido_3d_abierto("hazme una pieza en freecad"))
        self.assertFalse(memoria_creativa.es_pedido_3d_abierto("modela una casa moderna de dos pisos en blender"))
        self.assertFalse(memoria_creativa.es_pedido_3d_abierto("hazme una caja de 50x40x20 mm en freecad"))

        self.assertTrue(blender_matick.detectar("sorpréndeme en 3D"))
        self.assertTrue(blender_matick.detectar("hazme un modelo 3d"))
        self.assertTrue(blender_matick.detectar("¿Puedes hacerme un modelo 3D?"))
        self.assertTrue(freecad_matick.detectar("sorpréndeme en FreeCAD"))
        self.assertTrue(freecad_matick.detectar("¿Me puedes hacer una pieza en FreeCAD?"))

    def test_evolucion_y_contexto_3d_blender_y_freecad(self) -> None:
        mem = memoria_creativa._memoria_3d_vacia()
        score_bl = memoria_creativa.calcular_score_3d(
            {"verificado": True, "objetos": 36, "poligonos": 5200, "glb": "a.glb",
             "calidad_diseno": {"objetos_malla": 36, "materiales_distintos": 7},
             "silueta": {"puntaje_fidelidad": 0.85}},
            motor="blender",
        )
        self.assertGreaterEqual(score_bl, 85)

        memoria_creativa._registrar_en_mem_3d(
            mem,
            motor="blender",
            pedido="Casa moderna minimalista de lujo con cristal y madera",
            titulo="Villa Minimalista Cristal",
            score=score_bl,
            piezas=36,
            materiales_n=7,
            poligonos=5200,
            metodos=["mat", "caja", "prisma_trapecio", "grupo"],
            errores_evitar=["NameError: name 'vidrio' is not defined"],
            queja_usuario="haz los balcones de cristal mas limpios y sin columnas flotantes",
        )
        memoria_creativa._registrar_en_mem_3d(
            mem,
            motor="freecad",
            pedido="Soporte paramétrico en FreeCAD con chaflán",
            titulo="Soporte Smartphone CAD",
            score=90,
            piezas=8,
            metodos=["caja", "agujero", "achaflanar"],
            errores_evitar=["Fillet radius larger than edge thickness"],
        )

        ctx_bl = memoria_creativa.contexto_evolutivo_3d("casa moderna con alberca", motor="blender", memoria=mem)
        self.assertIn("Estándar mínimo alcanzado", ctx_bl)
        self.assertIn("vidrio", ctx_bl)
        self.assertIn("balcones de cristal", ctx_bl)

        ctx_fc = memoria_creativa.contexto_evolutivo_3d("soporte en freecad", motor="freecad", memoria=mem)
        self.assertIn("FREECAD", ctx_fc)
        self.assertIn("Fillet radius larger than edge thickness", ctx_fc)

        idea_bl = memoria_creativa.elegir_idea_3d_desde_memoria(motor="blender", memoria=mem)
        self.assertTrue(idea_bl["uso_memoria"])
        self.assertGreater(len(idea_bl["prompt"]), 60)
        self.assertNotEqual(idea_bl["titulo"], "Villa Minimalista Cristal")

        idea_fc = memoria_creativa.elegir_idea_3d_desde_memoria(motor="freecad", memoria=mem)
        self.assertEqual(idea_fc["motor"], "freecad")
        self.assertIn("FreeCAD", idea_fc["prompt"])

        # Verificar que resumen_aprendizaje_3d ya integra la Memoria Evolutiva 3D
        res_kit = matick_3d_kit.resumen_aprendizaje_3d("casa moderna")
        self.assertIn("MEMORIA EVOLUTIVA 3D", res_kit)

    def test_pdf_abierto_sin_tema_y_calibracion_evolutiva(self) -> None:
        # Antes pdf_matick.detectar("hazme un pdf") devolvía tema="hazme un"
        ped = pdf_matick.detectar("hazme un pdf")
        self.assertIsNotNone(ped)
        self.assertTrue(ped.get("uso_memoria"))
        self.assertNotEqual(ped["tema"].lower(), "hazme un")
        self.assertGreater(len(ped["tema"]), 18)

        ped_sorp = pdf_matick.detectar("sorpréndeme con un pdf de 6 páginas")
        self.assertIsNotNone(ped_sorp)
        self.assertTrue(ped_sorp.get("uso_memoria"))
        self.assertEqual(ped_sorp["paginas"], 6)

        ped_cort = pdf_matick.detectar("¿Puedes hacerme un PDF?")
        self.assertIsNotNone(ped_cort)
        self.assertTrue(ped_cort.get("uso_memoria"))
        self.assertGreater(len(ped_cort["tema"]), 18)

        ped_esp = pdf_matick.detectar("hazme un pdf de 4 páginas sobre motores de 4 tiempos")
        self.assertIsNotNone(ped_esp)
        self.assertFalse(bool(ped_esp.get("uso_memoria")))
        self.assertIn("motores", ped_esp["tema"].lower())

        # Calibración tipográfica y aprendizaje editorial
        mem_pdf = memoria_creativa._memoria_pdf_vacia()
        score_p = memoria_creativa.calcular_score_pdf(
            {"paginas": 5, "imagenes": True},
            {"paginas": 5, "fuentes_web": 4, "secciones_revisadas": 5, "ajustes_autocritica": 1, "pedidas": 4, "imagenes": 4},
            auditoria_final={"flojas": [], "ocupacion_ultima": 0.72},
            avisos_pdf=[],
        )
        self.assertGreaterEqual(score_p, 90)
        memoria_creativa._registrar_en_mem_pdf(
            mem_pdf,
            titulo="Guía de IA Local 2026",
            texto="IA local gpu npu comparativa tecnica",
            paginas_pedidas=5,
            paginas_reales=5,
            con_imagenes=True,
            score=score_p,
            perfil="corto_img",
            preset_layout=(0.92, 10.6, 5.4, 0.72),
            lecciones=["Cierra siempre tablas Markdown balanceadas."],
        )
        preset = memoria_creativa.preset_maquetacion_pdf({"paginas": 5, "imagenes": True}, memoria=mem_pdf)
        self.assertEqual(preset, (0.92, 10.6, 5.4, 0.72))

        ctx_pdf = memoria_creativa.contexto_evolutivo_pdf({"uso_memoria": True}, memoria=mem_pdf)
        self.assertIn("MEMORIA EDITORIAL EVOLUTIVA", ctx_pdf)
        self.assertIn("tablas Markdown", ctx_pdf)

    def test_rutas_remotas_memoria_3d_y_pdf(self) -> None:
        for ruta in ("/v1/diseno-3d/memoria", "/v1/pdf/memoria"):
            self.assertIn(ruta, server.MATICK_RELOJ_RUTAS)
            self.assertIn(ruta, enlace_movil.RUTAS_GET)
            self.assertIn(ruta, enlace_movil.RUTAS_POST)


if __name__ == "__main__":
    unittest.main()
