"""El selector automático debe avanzar hasta CPU ante fallos de aceleradores."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import motor_tal_worker as worker


class _MatematicasFalsa:
    def precalentar(self):
        return None


class FallbackDispositivoTest(unittest.TestCase):
    def test_modo_pc_continua_a_cpu_si_gpu_y_npu_fallan(self):
        with tempfile.TemporaryDirectory(prefix="tal-fallback-") as tmp:
            raiz = Path(tmp)
            gguf = raiz / "Tal.gguf"
            gguf.write_bytes(b"base sintetica de prueba")
            datos = raiz / "datos"
            intentos = []

            def cargar(self):
                intentos.append(self.dispositivo)
                if self.dispositivo != "cpu":
                    raise RuntimeError(f"{self.dispositivo} no disponible en esta prueba")
                self.hardware_nombre = "CPU de prueba"
                self.parametros = 1
                self.identidad_tal = {"sha256": "a" * 64}
                self.banco = []

            with patch.dict(os.environ, {"MATICK_TAL_GGUF": str(gguf)}):
                with patch.object(worker, "DATA_DIR", datos), \
                     patch.object(worker, "Memoria", return_value=object()), \
                     patch("motor.cliente_matematicas.ClienteMatematicas", return_value=_MatematicasFalsa()), \
                     patch("motor.lecciones.Lecciones", return_value=object()), \
                     patch.object(worker.MotorTalMatick, "_opciones_automaticas", staticmethod(lambda: iter(("gpu", "npu", "cpu")))), \
                     patch.object(worker.MotorTalMatick, "_cargar_dispositivo", cargar):
                    motor = worker.MotorTalMatick("pc")

            self.assertEqual(intentos, ["gpu", "npu", "cpu"])
            self.assertEqual(motor.dispositivo, "cpu")
            self.assertEqual(motor.hardware_nombre, "CPU de prueba")

    def test_modo_retro_usa_cpu_si_directml_falla_al_cargar(self):
        motor = worker.MotorTalMatick.__new__(worker.MotorTalMatick)
        motor.dispositivo = "retro"
        motor.tal_path = Path("Tal-sintetico.gguf")
        motor.directml = None
        motor.retro_fallback = None

        def cargar_cpu(self):
            self.hardware_nombre = "CPU de prueba"
            self.parametros = 123
            self.identidad_tal = {"sha256": "a" * 64}
            self.banco = []

        with patch("motor.compatibilidad.MotorDirectML", side_effect=RuntimeError("DmlExecutionProvider no disponible")):
            with patch.object(worker.MotorTalMatick, "_cargar_cpu", cargar_cpu):
                motor._cargar_dispositivo()

        self.assertIsNone(motor.directml)
        self.assertEqual(motor.retro_fallback, "DmlExecutionProvider no disponible")
        self.assertEqual(motor.dispositivo, "retro")
        self.assertEqual(motor.hardware_nombre, "CPU de prueba · respaldo compatible")
        self.assertEqual(motor.parametros, 123)


if __name__ == "__main__":
    unittest.main()
