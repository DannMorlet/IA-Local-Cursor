import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from matick_cloud import gpu_ram_tuner, local_engine, modelo_decision, server
from matick_cloud.decision_worker import _resolver_dispositivo
from matick_cloud.embedding_engine import EmbeddingEngineError, LocalEmbeddingEngine
from matick_cloud.models import ModelOffline


class FastAcceleratorTests(unittest.TestCase):
    @staticmethod
    def _embedding_engine(dispositivos):
        engine = LocalEmbeddingEngine.__new__(LocalEmbeddingEngine)
        engine.fast_mode = True
        engine.dispositivos_disponibles = lambda: dict(dispositivos)
        return engine

    def test_fast_embeddings_prefer_npu_then_gpu_and_reject_cpu_fallback(self):
        engine = self._embedding_engine({"npu": True, "gpu": True, "cpu": False})
        self.assertEqual(engine._resolver_dispositivo("auto"), "npu")
        engine.dispositivos_disponibles = lambda: {"npu": False, "gpu": True, "cpu": False}
        self.assertEqual(engine._resolver_dispositivo("auto"), "gpu")
        self.assertEqual(engine._resolver_dispositivo("npu"), "gpu")
        engine.dispositivos_disponibles = lambda: {"npu": False, "gpu": False, "cpu": True}
        with self.assertRaisesRegex(EmbeddingEngineError, "no se usará la CPU"):
            engine._resolver_dispositivo("auto")

    def test_fast_embeddings_reject_a_cpu_setting(self):
        engine = self._embedding_engine({"npu": False, "gpu": True, "cpu": False})
        engine.leer_config = Mock(return_value={"dispositivo": "auto"})
        with self.assertRaisesRegex(ValueError, "no permite usar la CPU"):
            engine.guardar_config({"dispositivo": "cpu"})

    def test_fast_visual_embeddings_require_gpu_instead_of_using_cpu_for_npu(self):
        engine = self._embedding_engine({"npu": True, "gpu": True, "cpu": False})
        self.assertEqual(engine._resolver_dispositivo_visual("npu"), "gpu")
        engine.dispositivos_disponibles = lambda: {"npu": True, "gpu": False, "cpu": False}
        with self.assertRaisesRegex(EmbeddingEngineError, "no se usará la CPU"):
            engine._resolver_dispositivo_visual("npu")

    @patch("matick_cloud.embedding_engine.envivo.registrar")
    @patch("matick_cloud.embedding_engine.build_opener")
    def test_fast_embedding_retries_failed_npu_on_gpu_only(self, opener, _log):
        engine = self._embedding_engine({"npu": True, "gpu": True, "cpu": False})
        engine._lock = threading.RLock()
        engine._resolver_dispositivo = Mock(return_value="npu")
        engine._embed_texts_npu = Mock(side_effect=EmbeddingEngineError("NPU offline"))
        engine.idle_timeout = 0
        engine._last_error = ""
        engine._last_used = 0
        engine.stats = {"llamadas": 0, "textos": 0, "ultimo": 0}
        engine.startup_timeout = 1
        engine._port = 1234
        engine._key = "test"
        engine._start_llama = Mock()
        engine._stop_llama = Mock()
        vector = [0.25] * 768
        opener.return_value.open.return_value = io.BytesIO(
            ('{"data":[{"index":0,"embedding":' + str(vector).replace(" ", "") + "}]}").encode()
        )

        self.assertEqual(engine.embed_texts(["texto"])[0], vector)
        engine._start_llama.assert_called_once_with("gpu")
        self.assertEqual(engine.idle_timeout, 180)

        engine.dispositivos_disponibles = lambda: {"npu": False, "gpu": False, "cpu": True}
        engine._start_llama.reset_mock()
        with self.assertRaisesRegex(EmbeddingEngineError, "NPU offline"):
            engine.embed_texts(["texto"])
        engine._start_llama.assert_not_called()

    def test_fast_decision_config_isolated_and_auto_prefers_npu(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            models = [
                {"id": "gpu/model", "backend": "gpu"},
                {"id": "npu/model", "backend": "npu"},
            ]
            with patch.object(modelo_decision, "RAIZ", root), patch.dict(os.environ, {"MATICK_FAST_MODE": "1"}):
                self.assertEqual(
                    modelo_decision._archivo_config(),
                    root / "datos" / "configuracion" / "modelo-decision-fast.json",
                )
                self.assertEqual(modelo_decision.leer_config()["dispositivo"], "auto")
                with patch.object(modelo_decision, "modelos_disponibles", return_value=models):
                    self.assertEqual(modelo_decision.modelo_activo({"dispositivo": "auto"})["backend"], "npu")
                    self.assertEqual(modelo_decision.modelo_activo({"dispositivo": "npu"})["backend"], "npu")
                with patch.object(modelo_decision, "modelos_disponibles", return_value=models[:1]):
                    self.assertEqual(modelo_decision.modelo_activo({"dispositivo": "npu"})["backend"], "gpu")

            with patch.object(modelo_decision, "RAIZ", root), patch.dict(os.environ, {"MATICK_FAST_MODE": ""}):
                self.assertEqual(
                    modelo_decision._archivo_config(),
                    root / "datos" / "configuracion" / "modelo-decision.json",
                )

    def test_fast_decision_rejects_a_cpu_setting(self):
        with patch.dict(os.environ, {"MATICK_FAST_MODE": "1"}), \
                patch.object(modelo_decision, "leer_config", return_value=dict(modelo_decision.PREDETERMINADA)):
            with self.assertRaisesRegex(ValueError, "no permite usar la CPU"):
                modelo_decision.guardar_config({"dispositivo": "cpu"})

    def test_fast_decision_worker_never_uses_cpu_but_normal_mode_keeps_fallback(self):
        torch_without_cuda = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
        self.assertEqual(_resolver_dispositivo("auto", torch_without_cuda, modo_fast=False), "cpu")
        with self.assertRaisesRegex(RuntimeError, "no se usará la CPU"):
            _resolver_dispositivo("auto", torch_without_cuda, modo_fast=True)
        torch_with_cuda = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True))
        self.assertEqual(_resolver_dispositivo("auto", torch_with_cuda, modo_fast=True), "cuda")

    @patch.object(local_engine, "_cuda_device_available", return_value=True)
    def test_fast_chat_load_forces_all_layers_to_gpu_and_disables_cpu_offload(self, _cuda):
        engine = local_engine.LocalLlamaEngine.__new__(local_engine.LocalLlamaEngine)
        engine.executable = Path("llama-server.exe")
        engine._inventory = Mock(return_value={"local/model": Path("model.gguf")})
        engine._load_once = Mock(return_value={"status": "loaded"})
        with patch.dict(os.environ, {"MATICK_FAST_MODE": "1"}), \
                patch.object(gpu_ram_tuner, "tamano_modelo_y_mmproj", return_value=(1024, 0)), \
                patch.object(gpu_ram_tuner, "vram_libre_mib", return_value=(8192, 7000)), \
                patch.object(gpu_ram_tuner, "sanear_parametros_carga", return_value={
                    "context_length": 4096, "gpu_layers": 0, "fit_gpu_memory": True,
                }):
            local_engine.LocalLlamaEngine.load(engine, "local/model", {"gpu_layers": 0})
        effective = engine._load_once.call_args.args[1]
        self.assertEqual(effective["gpu_layers"], "all")
        self.assertFalse(effective["fit_gpu_memory"])
        self.assertTrue(effective["offload_kv_cache_to_gpu"])
        self.assertEqual(effective["speculative_type"], "none")
        self.assertEqual(effective["llama_args_override"], "[]")

    @patch.object(local_engine, "_cuda_device_available", return_value=False)
    def test_fast_chat_fails_explicitly_when_cuda_is_missing(self, _cuda):
        engine = local_engine.LocalLlamaEngine.__new__(local_engine.LocalLlamaEngine)
        engine.executable = Path("llama-server.exe")
        engine._inventory = Mock(return_value={"local/model": Path("model.gguf")})
        engine._load_once = Mock()
        with patch.dict(os.environ, {"MATICK_FAST_MODE": "1"}), \
                patch.object(gpu_ram_tuner, "tamano_modelo_y_mmproj", return_value=(1024, 0)), \
                patch.object(gpu_ram_tuner, "vram_libre_mib", return_value=(8192, 7000)), \
                patch.object(gpu_ram_tuner, "sanear_parametros_carga", return_value={"context_length": 4096}):
            with self.assertRaisesRegex(ModelOffline, "no se usará la CPU"):
                local_engine.LocalLlamaEngine.load(engine, "local/model", {})
        engine._load_once.assert_not_called()

    def test_fast_embedding_startup_uses_gpu_when_npu_is_unavailable(self):
        embeddings = Mock()
        embeddings.available = True
        embeddings.idle_timeout = 180
        embeddings.leer_config.return_value = {"dispositivo": "auto"}
        embeddings.dispositivos_disponibles.return_value = {"npu": False, "gpu": True, "cpu": False}
        embeddings.guardar_config.return_value = {"cargando": True, "error": ""}
        app = SimpleNamespace(embeddings=embeddings)
        with patch.dict(os.environ, {"MATICK_FAST_MODE": "1"}):
            server._precalentar_embeddings_inicio(app)
        embeddings.guardar_config.assert_called_once_with({})
        self.assertEqual(embeddings.idle_timeout, 180)

    def test_fast_embedding_startup_does_not_choose_cpu_without_accelerators(self):
        embeddings = Mock()
        embeddings.available = True
        embeddings.leer_config.return_value = {"dispositivo": "auto"}
        embeddings.dispositivos_disponibles.return_value = {"npu": False, "gpu": False, "cpu": True}
        app = SimpleNamespace(embeddings=embeddings)
        with patch.dict(os.environ, {"MATICK_FAST_MODE": "1"}):
            server._precalentar_embeddings_inicio(app)
        embeddings.guardar_config.assert_not_called()


if __name__ == "__main__":
    unittest.main()
