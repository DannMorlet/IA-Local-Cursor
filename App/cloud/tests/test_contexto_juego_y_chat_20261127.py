from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import server


class IntencionJuegoYChatTests(unittest.TestCase):
    def test_solo_extrae_ordenes_con_titulo_explicito(self) -> None:
        self.assertEqual(server._extraer_pedido_juego("Juega Sudeki")["juego"].casefold(), "sudeki")
        self.assertEqual(
            server._extraer_pedido_juego("Cuando acabes el resumen, por favor juega Sudeki.")["juego"].casefold(),
            "sudeki",
        )
        self.assertEqual(
            server._extraer_pedido_juego("Termina el resumen y luego juega Sudeki")["juego"].casefold(),
            "sudeki",
        )
        self.assertIsNone(server._extraer_pedido_juego("Juega"))
        self.assertIsNone(server._extraer_pedido_juego("Juega cualquier juego"))

    def test_una_mencion_o_pregunta_no_es_orden(self) -> None:
        menciones = (
            'La frase "juega Sudeki" aparece en mi manual.',
            "No ejecutes nada si digo: Juega Sudeki.",
            "Me dice que juega Sudeki, pero todavía no sabe jugarlo.",
            "¿Sabes jugar Sudeki?",
            "Explícame cómo funciona el agente que juega Sudeki.",
            "Quiero hacer un mod para Sudeki.",
        )
        for texto in menciones:
            with self.subTest(texto=texto):
                self.assertIsNone(server._extraer_pedido_juego(texto))
                self.assertFalse(server._peticion_requiere_herramienta(texto))
        self.assertTrue(server._peticion_requiere_herramienta("Juega Sudeki"))

    def test_el_filtro_quita_arranque_y_conserva_lecturas(self) -> None:
        tools = [
            {"function": {"name": "juego_abrir"}},
            {"function": {"name": "juego_jugar"}},
            {"function": {"name": "juego_jugar_estado"}},
        ]
        filtradas = server._filtrar_herramientas_inicio_juego(
            tools, 'La frase "juega Sudeki" aparece en mi manual.'
        )
        self.assertEqual([x["function"]["name"] for x in filtradas], ["juego_jugar_estado"])
        self.assertEqual(server._filtrar_herramientas_inicio_juego(tools, "Juega Sudeki"), tools)

    def test_la_herramienta_no_puede_cambiar_el_titulo_ni_inferir_orden(self) -> None:
        args, denegada = server._validar_orden_inicio_juego(
            "juego_jugar", "Me dice que juega Sudeki, pero no sabe jugar.", {"juego": "Sudeki"}
        )
        self.assertTrue(denegada and denegada["isError"])
        self.assertEqual(args["juego"].casefold(), "sudeki")

        args, denegada = server._validar_orden_inicio_juego(
            "juego_jugar", "Juega Sudeki", {"juego": "Otro título"}
        )
        self.assertIsNone(denegada)
        self.assertEqual(args["juego"].casefold(), "sudeki")

    def test_catalogo_impide_titulos_ausentes_o_ambiguos(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            juegos_dir = Path(temporal) / "MCP" / "servers" / "capacidades-matick" / "juegos"
            juegos_dir.mkdir(parents=True)
            (juegos_dir / "catalogo.py").write_text(
                "class ST:\n"
                "    @staticmethod\n"
                "    def buscar(q, juegos):\n"
                "        q = q.casefold()\n"
                "        if q == 'testgame': return [(1.0, juegos[0])]\n"
                "        if q == 'halo': return [(0.95, juegos[1]), (0.95, juegos[2])]\n"
                "        return [(0.1, juegos[0])]\n"
                "def todos(refrescar=False):\n"
                "    return [{'name': 'TestGame'}, {'name': 'Halo CE'}, {'name': 'Halo Infinite'}]\n",
                encoding="utf-8",
            )
            with patch.object(server, "_portable_root", return_value=Path(temporal)):
                nombre, error = server._validar_juego_instalado("TestGame")
                self.assertEqual(nombre, "TestGame", str(error))
                self.assertIsNone(error)
                nombre, error = server._validar_juego_instalado("Juego inventado")
                self.assertEqual(nombre, "")
                self.assertTrue(error and error["isError"])
                nombre, error = server._validar_juego_instalado("Halo")
                self.assertEqual(nombre, "")
                self.assertTrue(error and "varios juegos" in error["content"][0]["text"])

    def test_chat_normal_apaga_razonamiento_y_limita_salida_por_defecto(self) -> None:
        params = server._parametros_chat_rapido({"reasoning": "high", "max_output_tokens": 4096}, "¿Qué es un archivo STEP?")
        self.assertEqual(params["reasoning"], "off")
        self.assertEqual(params["reasoning_format"], "none")
        self.assertEqual(params["max_output_tokens"], 512)

        detallado = server._parametros_chat_rapido({}, "Dame una explicación detallada, paso a paso")
        self.assertEqual(detallado["max_output_tokens"], 1536)
        profundo = server._parametros_chat_rapido({"reasoning": "max"}, "Piensa a fondo y compara estas opciones")
        self.assertEqual(profundo, {"reasoning": "max"})

    def test_chat_suena_natural_y_no_fuerza_menus_de_opciones(self) -> None:
        guia = server._GUIA_CHAT_NORMAL.casefold()
        self.assertIn("responde primero a lo que preguntaron", guia)
        self.assertIn("cita enlaces y no inventes fuentes", guia)
        self.assertIn("pregunta solo cuando falte un dato indispensable", guia)
        self.assertIn("no agregues una lista de opciones", guia)
        self.assertIn("no afirmes haber abierto, ejecutado, editado ni comprobado", guia)
        self.assertNotIn("opciones:", guia)

    def test_trabajo_usa_flujo_codex_en_modelos_compactos_y_generales(self) -> None:
        guia = server._GUIA_TRABAJO_CORTA.casefold()
        for frase in ("inspecciona instrucciones y estado actuales", "usa solo herramientas", "pruebas adecuadas",
                      "avances breves", "evidencia y pendientes", "pregunta solo si falta un dato indispensable"):
            with self.subTest(frase=frase):
                self.assertIn(frase, guia)
        self.assertIn(guia, server.METODO_TRABAJO.casefold())
        self.assertIn(guia, server._ANTIGRAVITY_COMPACTO_SISTEMA.casefold())

    def test_chat_busca_web_para_datos_actuales_sin_buscar_toda_conversacion(self) -> None:
        self.assertTrue(server._pide_busqueda_web_chat("¿Cuál es la última versión de Blender?"))
        self.assertTrue(server._pide_busqueda_web_chat("¿Qué noticias hay hoy de IA?"))
        self.assertFalse(server._pide_busqueda_web_chat("Explícame qué es Blender."))


if __name__ == "__main__":
    unittest.main()
