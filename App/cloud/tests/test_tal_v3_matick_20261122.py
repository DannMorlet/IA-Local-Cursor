"""Pruebas integrales de Tal v3 · Matick Nativo (GPU + NPU Intel AI Boost + Teléfono + 20 capacidades)."""
from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from matick_cloud import enlace_movil, qwen_npu, tal_matick


class TalV3MatickTests(unittest.TestCase):
    def test_01_compilador_pocas_instrucciones_y_simplificacion(self):
        casos = [
            ("checa la gpu", {"m": "hardware", "confianza": 0.92}, "hardware"),
            ("asme pdf del ajolote", {"m": "pdf", "confianza": 0.95}, "pdf"),
            ("dolar hoy", {"m": "web", "confianza": 0.90}, "web"),
            ("juega sudeki", {"m": "juegos", "confianza": 0.96}, "juegos"),
            ("busca mis archivos de moto", {"m": "archivos", "confianza": 0.88}, "archivos"),
            ("como van mis objetivos", {"m": "objetivos", "confianza": 0.91}, "objetivos"),
            ("estado de mi telefono", {"m": "telefono", "confianza": 0.94}, "telefono"),
            ("recuerda que mi moto es dt150", {"m": "memoria", "confianza": 0.89}, "memoria"),
            ("abre blender", {"m": "diseno_3d", "confianza": 0.93}, "diseno_3d"),
            ("cuanto es 45 por 12", {"m": "razonamiento", "confianza": 0.85}, "razonamiento"),
            ("holña", {"m": "chat", "confianza": 0.97}, "chat"),
        ]
        for frase, plan_n, esperado in casos:
            plan = tal_matick.compilar_plan_interno(
                frase, plan_n, actor="matick-reloj", motor_inferencia="Tal v3 · NPU Intel AI Boost"
            )
            self.assertEqual(plan["modulo"], esperado, f"Falló para: {frase}")
            self.assertEqual(plan["canal"], "Teléfono (Morlet Reloj)")
            self.assertTrue(len(plan["pasos_internos"]) >= 2)

        limpio = tal_matick.simplificar_respuesta_externa(
            "[Herramienta determinista · comparación] <|channel>thought analisis\n<channel|>verde."
        )
        self.assertEqual(limpio, "verde.")

    def test_02_memoria_rapida_privacidad_y_hardware_real(self):
        srv = MagicMock()
        srv.rags = None
        srv.files = None
        srv.use_local = False
        srv.local = None
        root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp)
            # Guardar recuerdo
            plan_mem = tal_matick.compilar_plan_interno("recuerda que mi moto es dt150", {"m": "memoria", "confianza": 0.9})
            res_save = tal_matick.ejecutar_capacidad_matick(plan_mem, "recuerda que mi moto es dt150", srv, root, data_root)
            self.assertTrue(res_save["atendido"])
            self.assertIn("dt150", res_save["respuesta"].lower())

            # Consultar recuerdo
            plan_get = tal_matick.compilar_plan_interno("que recuerdas de mi moto", {"m": "memoria", "confianza": 0.9})
            res_get = tal_matick.ejecutar_capacidad_matick(plan_get, "que recuerdas de mi moto", srv, root, data_root)
            self.assertTrue(res_get["atendido"])
            self.assertIn("dt150", res_get["respuesta"].lower())

            # Privacidad estricta contra secretos
            plan_priv = tal_matick.compilar_plan_interno("recuerda que mi token es sk-1234567890", {"m": "memoria", "confianza": 0.9})
            res_priv = tal_matick.ejecutar_capacidad_matick(plan_priv, "recuerda que mi token es sk-1234567890", srv, root, data_root)
            self.assertTrue(res_priv["atendido"])
            self.assertIn("privacidad", res_priv["respuesta"].lower())

            # Telemetría real de PC/GPU/NPU
            plan_hw = tal_matick.compilar_plan_interno("checa la gpu y ram", {"m": "hardware", "confianza": 0.95})
            res_hw = tal_matick.ejecutar_capacidad_matick(plan_hw, "checa la gpu y ram", srv, root, data_root)
            self.assertTrue(res_hw["atendido"])
            self.assertIn("CPU y RAM", res_hw["respuesta"])
            self.assertIn("NPU", res_hw["respuesta"])

    def test_03_enlace_movil_y_exclusion_qwen_npu(self):
        self.assertIn("/v1/tal/chat", enlace_movil.RUTAS_POST)
        self.assertIn("/v1/objetivo", enlace_movil.RUTAS_POST)
        root = Path(__file__).resolve().parents[3]
        # Tal-v3-NPU-ov no debe contaminar la lista OpenVINO GenAI de qwen_npu.py
        nombres_qwen = {m["carpeta"] for m in qwen_npu.modelos(root)}
        self.assertNotIn("Tal-v3-NPU-ov", nombres_qwen)


if __name__ == "__main__":
    unittest.main()
