import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from matick_cloud import codex, equipo, server


class ApoyoLocalTests(unittest.TestCase):
    def test_catalogo_y_calculos(self):
        self.assertIn("calcular_exacto", equipo.EQUIPO_NAMES)
        for expresion, esperado in [("0.1 + 0.2", "3/10"), ("-(13+7)*8/3", "-160/3"), ("987654321*123456789", "121932631112635269")]:
            r = equipo.Equipo(None).llamar("calcular_exacto", {"expresion": expresion})
            self.assertFalse(r["isError"], r)
            self.assertEqual(r["content"][0]["text"], esperado)

    def test_rechaza_expresiones_no_soportadas(self):
        for valor in ("1/0", "2**10000", "1e999999999", "open(1)", "9"*513, "1+", []):
            self.assertTrue(equipo.Equipo(None).llamar("calcular_exacto", {"expresion": valor})["isError"])

    def test_chat_y_trabajo_resuelven_sin_inferencia(self):
        for modo in (False, True):
            handler = Mock()
            handler.server.herr.desactivadas.return_value = set()
            with patch.object(server.envivo, "respuesta_final"):
                server.MatickHandler._chat(handler, {"messages": [{"role":"user","content":"¿Cuánto es (197 + 3) × 21?"}], "work_mode":modo}, "local")
            estado, respuesta = handler._respond.call_args.args
            self.assertEqual((estado, respuesta.get("content"), respuesta.get("herramientas_usadas")), (200, "(197 + 3) × 21 = 4200", ["calcular_exacto"]))

    def test_argumentos_danados_no_generan_accion_vacia(self):
        for args in ('"incompleto"', '[]', 'null'):
            _, llamadas = codex.extraer_llamadas_texto('<tool_call>{"name":"prueba","arguments":' + args + '}</tool_call>')
            self.assertEqual(llamadas, [])

    def test_conserva_argumentos_serializados_validos(self):
        texto = r'<tool_call>{"name":"prueba","arguments":"{\"n\":3}"}</tool_call>'
        _, llamadas = codex.extraer_llamadas_texto(texto)
        self.assertEqual(llamadas[0]["function"]["arguments"], {"n":3})

    def test_seleccion_de_herramientas_con_catalogo_lleno(self):
        from matick_cloud import contexto_equipo
        casos = [
            ("Encuentra las referencias de parsear en este repositorio", "calidad_buscar_referencias"),
            ("Localiza la definición de procesar en el repositorio", "calidad_buscar_definiciones"),
            ("Valida la sintaxis de Python en este proyecto", "calidad_validar_python"),
            ("Calcula el porcentaje de descuento y explica el resultado", "calcular_exacto"),
        ]
        for compacto in (False, True):
            for pedido, nombre in casos:
                with self.subTest(compacto=compacto, nombre=nombre):
                    catalogo = [{"type":"function", "function":{"name":n}} for n in ("plan_tareas", "activar_herramientas", "leer_habilidad", "buscar_habilidades", "matick_code", "matick_code_agente", "codigo_probar", "codigo_archivo_leer", "codigo_cambio_aplicar", "archivo_escribir", "shell_ejecutar")] + equipo.EQUIPO_TOOLS
                    tools = contexto_equipo.seleccionar_herramientas_turno(
                        catalogo, pedido, programacion=True, modelo_compacto=compacto, ctx_cargado=8192)
                    self.assertIn(nombre, [t["function"]["name"] for t in tools])


    def test_presupuesto_de_tiempo_en_programacion(self):
        for nivel, pedido, esperado in [
            ("toda", "Corrige y prueba", None),
            ("instantanea", "Tómate el tiempo que necesites para corregirlo", None),
            ("media", "Hazlo, tarde lo que tarde", None),
            ("media", "Corrige y prueba", 480),
            ("instantanea", "Dime cuánto tarda el cálculo", 240),
        ]:
            with self.subTest(nivel=nivel, pedido=pedido):
                self.assertEqual(server._presupuesto_programacion(nivel, pedido)["segundos"], esperado)

    def test_chat_respeta_calculadora_desactivada(self):
        handler = Mock()
        handler.server.herr.desactivadas.return_value = {"calcular_exacto"}
        with patch.object(server, "_obj_config", side_effect=RuntimeError("continua al chat normal")):
            with self.assertRaisesRegex(RuntimeError, "continua al chat normal"):
                server.MatickHandler._chat(handler, {"messages":[{"role":"user","content":"Calcula 2 + 3"}]}, "local")
        handler._respond.assert_not_called()

    def test_operacion_en_palabras_entrega_resultado_aunque_modelo_calle(self):
        from matick_cloud import aritmetica
        casos = {
            "Multiplica 987654321 por 123456789.": "987654321 × 123456789 = 121932631112635269",
            "Usa calcular_exacto para multiplicar 987654321 por 123456789.": "987654321 × 123456789 = 121932631112635269",
            "Divide -9 entre 6": "-9 ÷ 6 = -3/2",
            "Multiplica 3 por 4 y explica el método": None,
        }
        for pedido, esperado in casos.items():
            self.assertEqual(aritmetica.respuesta_directa(pedido), esperado)
