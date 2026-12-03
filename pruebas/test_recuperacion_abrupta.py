"""Verifica recuperación y cancelación en un perfil temporal aislado."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import psutil


@unittest.skipUnless(os.environ.get("TAL_GGUF"), "Define TAL_GGUF para probar recuperación con Tal.gguf.")
class RecuperacionAbruptaTest(unittest.TestCase):
    def test_caida_reanuda_checkpoint_y_cancelacion_conserva_estado_distinto(self):
        gguf = Path(os.environ["TAL_GGUF"]).resolve()
        self.assertTrue(gguf.is_file(), gguf)
        sha_base = hashlib.sha256(gguf.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory(prefix="tal-recuperacion-abrupta-") as tmp:
            env = os.environ.copy()
            env["MATICK_TAL_GGUF"] = str(gguf)
            env["MATICK_DATA_DIR"] = tmp
            env["MATICK_BITACORA"] = str(Path(tmp) / "bitacora.md")
            env["MATICK_TRAIN_MAX_SAMPLES"] = "12"
            env["MATICK_CHECKPOINT_INTERVAL_S"] = "30"
            env["MATICK_VALIDATE_INTERVAL_S"] = "3600"
            module = [sys.executable, "-X", "utf8", "-m", "motor.entrenamiento_continuo"]

            def call(*args):
                result = subprocess.run(
                    [*module, *args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env=env,
                    timeout=40,
                )
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                return json.loads(result.stdout.strip().splitlines()[-1])

            def wait_status(job_id, predicate, timeout_s):
                deadline = time.monotonic() + timeout_s
                status = {}
                while time.monotonic() < deadline:
                    status = call("estado", "--id", job_id)
                    if predicate(status):
                        return status
                    time.sleep(0.25)
                self.fail(f"No llegó al estado esperado para {job_id}: {status}")

            def kill_owned(pid, job_id, action):
                proc = psutil.Process(int(pid))
                command = " ".join(proc.cmdline())
                self.assertIn(job_id, command, f"PID {pid} no pertenece al job temporal.")
                self.assertIn(action, command, f"PID {pid} no ejecuta la fase esperada.")
                proc.kill()
                proc.wait(timeout=15)

            started = call("iniciar", "--segundos", "60", "--idempotencia", "prueba-caida-abrupta-v1")
            job_crash = started["id"]
            jobs = [job_crash]
            try:
                running = wait_status(
                    job_crash,
                    lambda s: bool(s.get("checkpoint"))
                    and float(s.get("tiempo_entrenado_s", 0)) >= 30
                    and bool(s.get("worker_vivo")),
                    150,
                )
                job_dir = Path(running["directorio"])
                checkpoint_path = Path(running["checkpoint"])
                sidecar = checkpoint_path.with_suffix(checkpoint_path.suffix + ".sha256")
                checkpoint_sha = hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
                self.assertEqual(checkpoint_sha, sidecar.read_text(encoding="ascii").strip())
                import torch

                checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
                steps_saved = int(checkpoint["pasos"])
                time_saved = float(checkpoint["tiempo_entrenado_s"])
                self.assertGreater(steps_saved, 0)
                order = json.loads((job_dir.parent.parent / "orden.json").read_text(encoding="utf-8"))
                supervisor_pid = int(order["supervisor_pid"])
                worker_pid = int(running["pid"])

                # Detener primero al supervisor para que no pueda recrear al trabajador.
                kill_owned(supervisor_pid, job_crash, "ejecutar")
                kill_owned(worker_pid, job_crash, "lote")
                interrupted = wait_status(
                    job_crash,
                    lambda s: s.get("estado") == "interrumpido"
                    and not s.get("worker_vivo")
                    and not s.get("supervisor_vivo"),
                    30,
                )
                self.assertEqual(interrupted["id"], job_crash)
                self.assertEqual(Path(interrupted["checkpoint"]), checkpoint_path)
                estado_persistido = json.loads((job_dir / "estado.json").read_text(encoding="utf-8"))
                self.assertEqual(estado_persistido["estado"], "interrumpido")
                diario = Path(tmp) / "bitacora.md"
                historia = diario.read_text(encoding="utf-8")
                self.assertEqual(historia.count(f"<!-- trabajo-tal:{job_crash}-interrumpido -->"), 1)

                call("recuperar", "--id", job_crash)
                resumed = wait_status(
                    job_crash,
                    lambda s: s.get("estado") in {"ejecutando", "completado"},
                    45,
                )
                self.assertGreaterEqual(int(resumed.get("pasos", 0)), steps_saved)
                self.assertGreaterEqual(float(resumed.get("tiempo_entrenado_s", 0)), time_saved)
                completed = wait_status(
                    job_crash,
                    lambda s: s.get("estado") == "completado"
                    and not s.get("worker_vivo")
                    and not s.get("supervisor_vivo"),
                    240,
                )
                self.assertGreater(int(completed["pasos"]), steps_saved)
                self.assertGreaterEqual(float(completed["tiempo_entrenado_s"]), 60)

                cancelled_start = call(
                    "iniciar", "--segundos", "3600", "--idempotencia", "prueba-cancelacion-distinta-v1"
                )
                job_cancel = cancelled_start["id"]
                jobs.append(job_cancel)
                wait_status(job_cancel, lambda s: int(s.get("pasos", 0)) > 0, 120)
                call("cancelar", "--id", job_cancel)
                cancelled = wait_status(
                    job_cancel,
                    lambda s: s.get("estado") == "cancelado"
                    and not s.get("worker_vivo")
                    and not s.get("supervisor_vivo"),
                    60,
                )
                self.assertEqual(interrupted["estado"], "interrumpido")
                self.assertEqual(cancelled["estado"], "cancelado")
                self.assertEqual(cancelled["id"], job_cancel)
                historia = diario.read_text(encoding="utf-8")
                self.assertEqual(historia.count(f"<!-- trabajo-tal:{job_crash}-recuperar-1 -->"), 1)
                self.assertEqual(historia.count(f"<!-- trabajo-tal:{job_cancel}-cancelado -->"), 1)
                self.assertEqual(hashlib.sha256(gguf.read_bytes()).hexdigest(), sha_base)
                print(json.dumps({
                    "caida": {
                        "estado_observado": interrupted["estado"],
                        "id_reutilizado": completed["id"],
                        "checkpoint_sha256": checkpoint_sha,
                        "pasos_checkpoint": steps_saved,
                        "pasos_finales": completed["pasos"],
                        "segundos_checkpoint": time_saved,
                        "segundos_finales": completed["tiempo_entrenado_s"],
                    },
                    "cancelacion": {
                        "estado_observado": cancelled["estado"],
                        "id": job_cancel,
                    },
                    "modelo_base_sha256": sha_base,
                    "modelo_base_sin_cambios": True,
                }, ensure_ascii=False))
            finally:
                for job_id in jobs:
                    try:
                        estado = call("estado", "--id", job_id)
                        if estado.get("estado") not in {"completado", "cancelado", "error"}:
                            call("cancelar", "--id", job_id)
                            wait_status(
                                job_id,
                                lambda s: s.get("estado") in {"completado", "cancelado", "error"}
                                and not s.get("worker_vivo")
                                and not s.get("supervisor_vivo"),
                                60,
                            )
                    except Exception:
                        pass


if __name__ == "__main__":
    unittest.main()
