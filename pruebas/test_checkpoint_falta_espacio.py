"""El último checkpoint válido debe sobrevivir a un error de disco lleno."""
import errno
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

from motor.entrenamiento_continuo import _guardar_checkpoint, _leer_checkpoint, _publicar


class _CabezaFalsa:
    def state_dict(self):
        return {}


class _ModeloFalso:
    salida = _CabezaFalsa()


class _OptimizadorFalso:
    def state_dict(self):
        return {}


class CheckpointFaltaEspacioTest(unittest.TestCase):
    def test_enospc_al_publicar_gguf_conserva_candidato_anterior(self):
        class ModeloFalso:
            def state_dict(self):
                return {}

        with tempfile.TemporaryDirectory(prefix="tal-gguf-disco-lleno-") as tmp:
            destino = Path(tmp) / "Tal-estudio.gguf"
            destino.write_bytes(b"candidato-anterior-valido")
            sha_anterior = hashlib.sha256(destino.read_bytes()).hexdigest()
            bytes_parciales = {}

            def escribir_parcial_y_fallar(path, _kv, _state):
                temporal = Path(path)
                with temporal.open("wb") as f:
                    bytes_parciales["escritos"] = f.write(b"x" * (3 * 1024 * 1024))
                    f.flush()
                raise OSError(errno.ENOSPC, "disco lleno")

            cabeza = {"weight": torch.tensor([1.0]), "bias": torch.tensor([0.0])}
            with patch("motor.gguf.escribir_gguf_v2", side_effect=escribir_parcial_y_fallar):
                with self.assertRaises(OSError) as error:
                    _publicar(destino, {"general.architecture": "tal"}, ModeloFalso(), cabeza)

            self.assertEqual(error.exception.errno, errno.ENOSPC)
            self.assertEqual(bytes_parciales["escritos"], 3 * 1024 * 1024)
            self.assertEqual(hashlib.sha256(destino.read_bytes()).hexdigest(), sha_anterior)
            self.assertEqual(destino.read_bytes(), b"candidato-anterior-valido")
            self.assertFalse(list(Path(tmp).glob("Tal-estudio.*.tmp.gguf")))

    def test_error_y_checkpoint_danado_recuperan_la_ultima_version_integra(self):
        job_id = "prueba-disco-lleno"
        sha_modelo = hashlib.sha256(b"modelo-base").hexdigest()
        sha_datos = hashlib.sha256(b"datos-sinteticos").hexdigest()

        with tempfile.TemporaryDirectory(prefix="tal-disco-lleno-") as tmp:
            ruta = Path(tmp) / "checkpoint.pt"
            _guardar_checkpoint(
                ruta, _ModeloFalso(), _OptimizadorFalso(), job_id,
                sha_modelo, sha_datos, 5.0, 10, 0.5, 1.0, {},
                0, 0, {"semilla": 1}, 1,
            )
            historial = ruta.with_name("checkpoint_history.jsonl")
            recibos = [json.loads(linea) for linea in historial.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(recibos), 1)
            self.assertEqual(recibos[0]["pasos"], 10)
            self.assertEqual(recibos[0]["sha256"], ruta.with_suffix(".pt.sha256").read_text(encoding="ascii").strip())
            sha_anterior = ruta.with_suffix(".pt.sha256").read_text(encoding="ascii").strip()
            self.assertEqual(_leer_checkpoint(ruta, torch, job_id, sha_modelo, sha_datos)["pasos"], 10)
            for sha_esperado_modelo, sha_esperado_datos in (
                (hashlib.sha256(b"otro-modelo").hexdigest(), sha_datos),
                (sha_modelo, hashlib.sha256(b"otro-conjunto").hexdigest()),
            ):
                with self.subTest(sha_modelo=sha_esperado_modelo, sha_datos=sha_esperado_datos):
                    with self.assertRaisesRegex(ValueError, "pertenece a otro modelo o conjunto de datos"):
                        _leer_checkpoint(ruta, torch, job_id, sha_esperado_modelo, sha_esperado_datos)

            bytes_parciales = {}

            def guardar_parcial_y_fallar(_estado, destino):
                contenido = b"x" * (3 * 1024 * 1024)
                with Path(destino).open("wb") as temporal:
                    bytes_parciales["escritos"] = temporal.write(contenido)
                    temporal.flush()
                raise OSError(errno.ENOSPC, "disco lleno")

            with patch.object(torch, "save", side_effect=guardar_parcial_y_fallar):
                with self.assertRaises(OSError) as error:
                    _guardar_checkpoint(
                        ruta, _ModeloFalso(), _OptimizadorFalso(), job_id,
                        sha_modelo, sha_datos, 10.0, 20, 0.4, 1.0, {},
                        0, 0, {"semilla": 1}, 1,
                    )

            self.assertEqual(error.exception.errno, errno.ENOSPC)
            self.assertEqual(bytes_parciales["escritos"], 3 * 1024 * 1024)
            self.assertFalse(list(Path(tmp).glob("checkpoint.pt.*.tmp")))
            self.assertEqual(ruta.with_suffix(".pt.sha256").read_text(encoding="ascii").strip(), sha_anterior)
            recibos_falla = [json.loads(linea) for linea in historial.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(recibos_falla), 1, "No se debe registrar como guardado un checkpoint que falló antes de publicarse.")
            checkpoint = _leer_checkpoint(ruta, torch, job_id, sha_modelo, sha_datos)
            self.assertEqual(checkpoint["pasos"], 10)

            # Una escritura posterior crea el respaldo anterior de forma normal.
            _guardar_checkpoint(
                ruta, _ModeloFalso(), _OptimizadorFalso(), job_id,
                sha_modelo, sha_datos, 10.0, 20, 0.4, 1.0, {},
                0, 0, {"semilla": 1}, 1,
            )
            self.assertEqual(_leer_checkpoint(ruta, torch, job_id, sha_modelo, sha_datos)["pasos"], 20)
            recibos = [json.loads(linea) for linea in historial.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([recibo["pasos"] for recibo in recibos], [10, 20])
            self.assertEqual(recibos[-1]["sha256"], ruta.with_suffix(".pt.sha256").read_text(encoding="ascii").strip())
            self.assertEqual(recibos[-2]["sha256"], ruta.with_name("checkpoint.prev.pt.sha256").read_text(encoding="ascii").strip())
            self.assertNotIn("pregunta", recibos[-1])
            self.assertNotIn("respuesta", recibos[-1])

            # Simular que la última escritura quedó corrupta tras una interrupción.
            ruta.write_bytes(b"checkpoint incompleto")
            recuperado = _leer_checkpoint(ruta, torch, job_id, sha_modelo, sha_datos)
            self.assertEqual(recuperado["pasos"], 10)
            self.assertFalse(list(Path(tmp).glob("checkpoint.pt.*.tmp")))


if __name__ == "__main__":
    unittest.main()
