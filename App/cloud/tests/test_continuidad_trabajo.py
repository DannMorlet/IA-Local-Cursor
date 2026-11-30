import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import agentes, contexto_equipo, reversa_studio, server


class ContinuidadTrabajoTests(unittest.TestCase):
    def tearDown(self) -> None:
        server._PLAN_ACTUAL.clear()
        server._PLAN_LLAMADAS[0] = 0

    def test_continuacion_restaura_plan_persistido_incompleto(self) -> None:
        plan = [
            {"texto": "Inspeccionar archivos", "estado": "hecho"},
            {"texto": "Implementar pantalla", "estado": "en_curso"},
        ]
        with (
            patch.object(server, "_read_desktop_pet_settings", return_value={"plan": plan}),
            patch.object(server, "_save_desktop_pet_settings") as save,
            patch.object(server.envivo, "registrar"),
        ):
            restaurado = server._preparar_plan_turno([{"role": "user", "content": "Continúa"}])

        self.assertTrue(restaurado)
        self.assertEqual(server._PLAN_ACTUAL, plan)
        save.assert_not_called()

    def test_detecta_continuaciones_naturales_sin_confundir_tarea_nueva(self) -> None:
        self.assertTrue(server._solicita_continuar_plan("Sí, continúa"))
        self.assertTrue(server._solicita_continuar_plan("Por favor, retoma"))
        self.assertFalse(server._solicita_continuar_plan("Analiza otra app y continúa"))

    def test_tarea_nueva_limpia_plan_persistido(self) -> None:
        server._PLAN_ACTUAL[:] = [{"texto": "Paso viejo", "estado": "en_curso"}]
        with (
            patch.object(server, "_read_desktop_pet_settings", return_value={"plan": server._PLAN_ACTUAL.copy()}),
            patch.object(server, "_save_desktop_pet_settings") as save,
        ):
            restaurado = server._preparar_plan_turno([{"role": "user", "content": "Analiza otra app"}])

        self.assertFalse(restaurado)
        self.assertEqual(server._PLAN_ACTUAL, [])
        save.assert_called_once_with({"plan": []})

    def test_seleccion_reversa_incluye_herramientas_reales(self) -> None:
        tools = [
            {"function": {"name": name}}
            for name in ("descompilar_app", "reconstruir_app", "reversa_estado", "web_buscar")
        ]

        self.assertTrue(all(contexto_equipo.pertenece_a_grupos(name, ["reversa"])
                            for name in ("descompilar_app", "reconstruir_app", "reversa_estado")))
        filtradas = agentes.filtrar_herramientas(tools, {"grupos": ["codigo"]})
        self.assertEqual(
            {item["function"]["name"] for item in filtradas},
            {"descompilar_app", "reconstruir_app", "reversa_estado"},
        )

    def test_herramienta_de_estado_sobrevive_al_recorte_de_contexto(self) -> None:
        tools = [
            {"type": "function", "function": {"name": f"tool_{i}", "description": "tool"}}
            for i in range(30)
        ]
        tools.append({"type": "function", "function": {"name": "reversa_estado", "description": "Estado"}})

        seleccionadas = contexto_equipo.seleccionar_herramientas_turno(
            tools, "continua", programacion=True, ctx_cargado=8192,
            extra_nombres={"reversa_estado"},
        )

        self.assertIn("reversa_estado", {t["function"]["name"] for t in seleccionadas})

    def test_resultado_de_analisis_no_vuelca_prompt_maestro(self) -> None:
        prompt = "PROMPT COMPLETO " * 2000
        resultado = {
            "id": "analisis-1",
            "resumen": "Arquitectura analizada.",
            "archivo_json": "C:\\matick\\analisis.json",
            "archivo_prompt": "C:\\matick\\PROMPT_MAESTRO.md",
            "prompt_maestro": prompt,
        }
        with patch.object(reversa_studio, "analizar_app", return_value=resultado):
            respuesta = reversa_studio.llamar(None, "descompilar_app", {"origen": "C:\\app"})

        texto = respuesta["content"][0]["text"]
        self.assertFalse(respuesta["isError"])
        self.assertIn(resultado["archivo_prompt"], texto)
        self.assertNotIn("PROMPT COMPLETO", texto)
        self.assertLess(len(texto), 3000)

    def test_estado_lee_solo_seccion_pedida_y_bloquea_rutas_externas(self) -> None:
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal) / "proyectos"
            carpeta = base / "demo"
            carpeta.mkdir(parents=True)
            (carpeta / "ESPECIFICACION_RECONSTRUCCION.md").write_text(
                "# Objetivo\nNo debe aparecer.\n\n## Pantalla de inicio\nContenido útil.\n\n## API\nOtro contenido.\n",
                encoding="utf-8",
            )
            (carpeta / "build.gradle").write_text("plugins {}", encoding="utf-8")
            with patch.object(reversa_studio, "CARPETA_RECONSTRUIDOS", base):
                respuesta = reversa_studio.llamar(
                    None, "reversa_estado", {"carpeta_destino": "demo", "secciones": ["Pantalla"]},
                )
                with self.assertRaisesRegex(ValueError, "dentro de datos"):
                    reversa_studio.inspeccionar_reconstruccion("..\\fuera")

        self.assertFalse(respuesta["isError"])
        estado = json.loads(respuesta["content"][0]["text"])
        self.assertTrue(estado["especificacion_presente"])
        self.assertEqual(estado["archivos_de_compilacion"], ["build.gradle"])
        self.assertEqual(len(estado["fragmentos_solicitados"]), 1)
        self.assertIn("Contenido útil", estado["fragmentos_solicitados"][0]["contenido"])
        self.assertNotIn("No debe aparecer", estado["fragmentos_solicitados"][0]["contenido"])


    def test_velocidad_1s_razonamiento_rapido_y_limpieza_io(self) -> None:
        import time
        from unittest.mock import MagicMock
        from matick_cloud import codex

        # 1. Traducción de razonamiento en <10 ms sin segunda inferencia LLM
        t0 = time.perf_counter()
        razon = codex.traducir_razonamiento_rapido_es(
            'Thinking Process:\n1. The user started a casual and relaxed conversation: "Holaaa".\n'
            '2. I need to respond naturally in Mexican Spanish without tools.\n'
            '3. Draft: "¡Qué onda, Mi Lord! Todo al tiro."'
        )
        ms = (time.perf_counter() - t0) * 1000
        self.assertLess(ms, 20.0)
        self.assertFalse(codex.parece_ingles(razon))
        self.assertIn("Mi Lord", razon)

        # 2. Limpieza de salida (<think>, <|tool_call>, eco de saludo alargado «Holaaa»)
        limpia = server._limpiar_salida_modelo(
            "<think>draft</think><|tool_call>foo<tool_call|>Claro, Holaaa. ¿Qué onda? Te escucho atento, pídemelo con calma.",
            "Holaaa",
        )
        self.assertNotIn("Holaaa", limpia)
        self.assertNotIn("<think>", limpia)
        self.assertIn("¡Hola, Mi Lord!", limpia)

        # 3. En Trabajo, un saludo («Holaaa») usa la vía rápida (tools=None, reasoning=off, 1 sola llamada al motor)
        fake_srv = MagicMock()
        fake_srv.local.chat.return_value = {
            "content": "Claro, Holaaa. ¿Qué onda? Te escucho atento, pídemelo con calma.",
            "razonamiento": "Thinking Process: The user started a casual conversation.",
            "tool_calls": [],
            "stats": {"input_tokens": 210, "total_output_tokens": 18},
        }
        with patch.object(server, "_read_desktop_pet_settings", return_value={"plan": []}):
            res = server._run_work_turn_ciclo(
                fake_srv,
                "matick-v5",
                [{"role": "user", "content": "Holaaa"}],
                {"reasoning": "medium"},
                "Sistema",
                "Contexto",
            )
        self.assertEqual(fake_srv.local.chat.call_count, 1)
        _, kwargs = fake_srv.local.chat.call_args
        self.assertIsNone(kwargs.get("tools"))
        self.assertNotIn("Holaaa", res["content"])
        self.assertTrue(res["proceso"])


if __name__ == "__main__":
    unittest.main()
