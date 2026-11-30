from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import server
from matick_cloud.objetivos_autonomos import ObjetivosStore


class ChatIdempotenciaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = ObjetivosStore(Path(self.temp.name) / "cola.sqlite3")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_reintento_finalizado_no_se_vuelve_a_reservar(self) -> None:
        self.assertEqual(self.store.iniciar_solicitud_chat("matick-reloj", "req-1", "sha256-a"), "nueva")
        self.store.finalizar_solicitud_chat("matick-reloj", "req-1")
        reabierto = ObjetivosStore(Path(self.temp.name) / "cola.sqlite3")
        self.assertEqual(reabierto.iniciar_solicitud_chat("matick-reloj", "req-1", "sha256-a"), "finalizada")

    def test_misma_clave_con_cuerpo_distinto_se_rechaza(self) -> None:
        self.assertEqual(self.store.iniciar_solicitud_chat("matick-reloj", "req-2", "sha256-a"), "nueva")
        self.assertEqual(self.store.iniciar_solicitud_chat("matick-reloj", "req-2", "sha256-b"), "conflicto")

    def test_concurrencia_reserva_una_sola_ejecucion(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        import threading

        barrera = threading.Barrier(5)

        def reservar(_i: int) -> str:
            barrera.wait(timeout=5)
            return ObjetivosStore(Path(self.temp.name) / "cola.sqlite3").iniciar_solicitud_chat(
                "matick-reloj", "req-concurrente", "sha256-mismo",
            )

        with ThreadPoolExecutor(max_workers=5) as pool:
            estados = list(pool.map(reservar, range(5)))
        self.assertEqual(estados.count("nueva"), 1)
        self.assertEqual(estados.count("en_proceso"), 4)

    def test_endpoint_repetido_responde_409_sin_repetir_chat(self) -> None:
        class FakeHandler:
            headers = {"Accept": "application/json"}
            server = SimpleNamespace()
            llamadas = 0

            def _respond(self, status, payload):
                self.status, self.payload = status, payload

            def _chat(self, _data, _actor):
                self.llamadas += 1
                self._respond(200, {"content": "hecho"})

        handler = FakeHandler()
        pedido = {"messages": [{"role": "user", "content": "crea un pdf"}],
                  "stream": False, "work_mode": True, "solicitud_id": "req-3"}
        with patch.object(server, "_obj_store", return_value=self.store), \
                patch.object(server.envivo, "escuchar"), \
                patch.object(server.envivo, "registrar"), \
                patch.object(server.envivo, "dejar_de_escuchar"):
            server.MatickHandler._atender_chat(handler, pedido, "matick-reloj", "", "matick")
            server.MatickHandler._atender_chat(handler, pedido, "matick-reloj", "", "matick")

        self.assertEqual(handler.llamadas, 1)
        self.assertEqual(handler.status, 409)
        self.assertIn("ya", handler.payload["error"].lower())


if __name__ == "__main__":
    unittest.main()
