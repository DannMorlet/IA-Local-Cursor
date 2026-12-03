"""Verifica que el chat real de Tal use una lección persistida en una sesión nueva."""
import hashlib
import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from motor.lecciones import Lecciones
from motor_tal_worker import MotorTalMatick


def _motor_chat(lecciones):
    """Construye el manejador de chat sin iniciar aceleradores ni servicios externos."""
    motor = object.__new__(MotorTalMatick)
    motor.dispositivo = "cpu"
    motor.directml = None
    motor.buki = None
    motor.npu_turbo = None
    motor.cpu_nvme = None
    motor.hardware_nombre = "prueba aislada"
    motor.lecciones = lecciones
    motor.turnos = []
    motor.contexto_max_tokens = 4096
    return motor


@unittest.skipUnless(os.environ.get("TAL_GGUF"), "Define TAL_GGUF para probar el chat con el modelo real.")
class ChatLeccionGGUFTest(unittest.TestCase):
    def test_chat_carga_ajuste_persistido_en_conversacion_nueva(self):
        import torch

        ruta = Path(os.environ["TAL_GGUF"])
        self.assertTrue(ruta.is_file(), ruta)
        base_sha = hashlib.sha256(ruta.read_bytes()).hexdigest()
        hilos_anteriores = torch.get_num_threads()
        torch.set_num_threads(1)
        try:
            with tempfile.TemporaryDirectory(prefix="tal-chat-leccion-real-") as tmp:
                datos = Path(tmp)
                pregunta = "¿Cómo se llama el cuaderno de prueba?"
                respuesta = "Se llama Nopal Azul."
                biblioteca = Lecciones(ruta, datos, base_sha)
                ensenanza = biblioteca.entrenar(pregunta, respuesta)
                self.assertEqual(ensenanza["generada"], respuesta)
                self.assertTrue(ensenanza["eos"])

                leccion = biblioteca.listar()[0]
                with closing(biblioteca._con()) as con, con:
                    blob = con.execute(
                        "SELECT adaptador FROM lecciones WHERE sha=?",
                        (base_sha,),
                    ).fetchone()[0]
                ajuste_sha = hashlib.sha256(blob).hexdigest()

                primera = _motor_chat(biblioteca).atender_turno({"modo": "neuronal", "mensaje": pregunta})
                self.assertEqual(primera["respuesta"], respuesta)
                self.assertEqual(primera["fuente"], "Tal · lección entrenada en CPU")
                self.assertEqual(primera["dispositivo"], "cpu")
                self.assertEqual(primera["hardware_nombre"], "Tal personalizado")

                # Una nueva biblioteca y un nuevo manejador obligan a reabrir la fila persistida.
                recargada = Lecciones(ruta, datos, base_sha)
                generar_original = recargada._generar
                ajustes_usados = []

                def registrar_ajuste(*args, **kwargs):
                    adaptador = args[1] if len(args) > 1 else kwargs.get("a")
                    if adaptador is not None:
                        ajustes_usados.append(hashlib.sha256(recargada._serializar(adaptador)).hexdigest())
                    return generar_original(*args, **kwargs)

                with patch.object(recargada, "_generar", side_effect=registrar_ajuste):
                    nueva_conversacion = _motor_chat(recargada).atender_turno(
                        {"modo": "neuronal", "mensaje": "¿Cómo se llama el cuaderno de prueba!!!"}
                    )

                self.assertEqual(nueva_conversacion["respuesta"], respuesta)
                self.assertEqual(nueva_conversacion["fuente"], "Tal · lección entrenada en CPU")
                self.assertEqual(ajustes_usados, [ajuste_sha])
                self.assertEqual(leccion["id"], recargada.listar()[0]["id"])
                self.assertEqual(hashlib.sha256(ruta.read_bytes()).hexdigest(), base_sha)
                print(json.dumps({
                    "modelo_base_sha256": base_sha,
                    "leccion_id": leccion["id"],
                    "ajuste_sha256": ajuste_sha,
                    "ajuste_recargado_sha256": ajustes_usados[0],
                    "fuente_chat": nueva_conversacion["fuente"],
                    "respuesta_verificada": nueva_conversacion["respuesta"],
                }, ensure_ascii=False))
        finally:
            torch.set_num_threads(hilos_anteriores)


if __name__ == "__main__":
    unittest.main()
