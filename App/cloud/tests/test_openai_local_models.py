from http import HTTPStatus
import io
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from matick_cloud import server
from matick_cloud.embedding_engine import LocalEmbeddingEngine


class OpenAILocalModelTests(unittest.TestCase):
    def _post(self, path, body, server_instance, actor="api-local"):
        encoded = json.dumps(body).encode("utf-8")
        handler = SimpleNamespace(
            path=path,
            headers={"Content-Length": str(len(encoded))},
            rfile=io.BytesIO(encoded),
            _actor=Mock(return_value=actor),
            _respond=Mock(),
            server=server_instance,
        )
        handler._openai_embeddings = lambda data: server.MatickHandler._openai_embeddings(handler, data)
        handler._openai_decide = lambda data: server.MatickHandler._openai_decide(handler, data)
        server.MatickHandler._do_post(handler)
        return handler._respond.call_args.args

    def test_startup_preloads_auto_embeddings_on_npu_and_keeps_them_loaded(self):
        embeddings = Mock()
        embeddings.available = True
        embeddings.leer_config.return_value = {"dispositivo": "auto"}
        embeddings.dispositivos_disponibles.return_value = {"npu": True, "cpu": True}
        embeddings.guardar_config.return_value = {"cargando": True, "error": ""}
        app = SimpleNamespace(embeddings=embeddings)

        server._precalentar_embeddings_inicio(app)

        embeddings.guardar_config.assert_called_once_with({"dispositivo": "npu"})
        self.assertEqual(embeddings.idle_timeout, 0)

    def test_startup_uses_cpu_embeddings_when_no_npu_is_available(self):
        embeddings = Mock()
        embeddings.available = True
        embeddings.leer_config.return_value = {"dispositivo": "auto"}
        embeddings.dispositivos_disponibles.return_value = {"npu": False, "cpu": True}
        embeddings.guardar_config.return_value = {"cargando": True, "error": ""}
        app = SimpleNamespace(embeddings=embeddings)

        server._precalentar_embeddings_inicio(app)

        embeddings.guardar_config.assert_called_once_with({"dispositivo": "cpu"})
        self.assertEqual(embeddings.idle_timeout, 0)

    def test_zero_embedding_idle_timeout_keeps_the_engine_loaded(self):
        closed = Mock()
        closed.wait.side_effect = [False, True]
        app = SimpleNamespace(
            _closed=closed,
            _lock=threading.Lock(),
            idle_timeout=0,
            cargado=True,
            _last_used=1,
            _stop=Mock(),
        )

        LocalEmbeddingEngine._reap_idle(app)

        app._stop.assert_not_called()

    @patch.object(server, "_esf_parametros_carga", return_value={"context_length": 4096})
    def test_startup_autoload_prefers_the_default_model_to_the_previous_selection(self, _params):
        preferred_id = "local/preferred"
        local = Mock()
        local.models.return_value = [{
            "key": preferred_id, "preferred": True, "chat_supported": True, "size_bytes": 2048,
        }]
        local.load.return_value = {"params_efectivos": {"context_length": 8192}}
        state = Mock()
        state.get.return_value = {"model": "local/previous"}
        app = SimpleNamespace(use_local=True, local=local, model_state=state)

        server._autocargar_ultimo(app)

        local.load.assert_called_once_with(preferred_id, {"context_length": 4096})
        state.set.assert_called_once_with({
            "model": preferred_id,
            "load": {"context_length": 8192},
        })

    def test_requested_local_chat_model_is_loaded_and_saved_as_active(self):
        model_id = "local/0123456789abcdefabcd"
        local = Mock()
        local.models.return_value = [{"key": model_id, "chat_supported": True}]
        local._ready.return_value = False
        local.load.return_value = {
            "status": "loaded",
            "params_efectivos": {"context_length": 4096},
        }
        state = Mock()
        state.get.return_value = {"model": "local/old"}
        state.get_for_model.return_value = {"load": {"context_length": 8192}}

        selected = server._cargar_modelo_openai_local(local, state, model_id)

        self.assertTrue(selected)
        local.load.assert_called_once_with(model_id, {"context_length": 8192})
        state.set.assert_called_once_with({
            "model": model_id,
            "load": {"context_length": 4096},
        })

    def test_rejects_non_chat_models(self):
        local = Mock()
        local.models.return_value = [{"key": "local/embed", "chat_supported": False}]

        with self.assertRaisesRegex(ValueError, "catálogo local de chat"):
            server._cargar_modelo_openai_local(local, Mock(), "local/embed")

        local.load.assert_not_called()

    def test_keeps_an_already_loaded_requested_model(self):
        model_id = "local/0123456789abcdefabcd"
        local = Mock()
        local.models.return_value = [{"key": model_id, "chat_supported": True}]
        local._ready.return_value = True
        state = Mock()
        state.get.return_value = {"model": model_id}

        self.assertTrue(server._cargar_modelo_openai_local(local, state, model_id))

        local.load.assert_not_called()
        state.set.assert_not_called()

    def test_openai_chat_routes_local_model_ids_directly_to_local_engine(self):
        handler = SimpleNamespace(
            _proxy_openai_local=Mock(),
            server=SimpleNamespace(use_local=True),
        )
        data = {"model": "local/0123456789abcdefabcd", "messages": [{"role": "user", "content": "hola"}]}

        server.MatickHandler._openai_chat(handler, data, "api-local")

        handler._proxy_openai_local.assert_called_once_with(data)

    def test_api_local_auth_allows_only_the_new_embeddings_and_decision_routes(self):
        for path in ("/v1/embeddings", "/v1/decide"):
            handler = SimpleNamespace(
                path=path,
                headers={"Authorization": "Bearer local-test-token"},
                server=SimpleNamespace(tokens={"api-local": "local-test-token"}),
                _respond=Mock(),
            )
            self.assertEqual(server.MatickHandler._actor(handler), "api-local")

    def test_openai_embeddings_route_batches_texts_and_returns_768d_vectors(self):
        engine = Mock()
        engine.available = True
        engine.embed_texts.side_effect = lambda batch: [[float(len(text))] * 768 for text in batch]
        with patch.object(server.envivo, "registrar"), patch.object(server.envivo, "escuchar"), \
                patch.object(server.envivo, "dejar_de_escuchar"), patch.object(server.envivo, "respuesta_final"):
            status, payload = self._post("/v1/embeddings", {
                "model": "matick-embeddinggemma-2",
                "input": [str(i) for i in range(7)],
            }, SimpleNamespace(embeddings=engine))

        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["object"], "list")
        self.assertEqual(payload["model"], "matick-embeddinggemma-2")
        self.assertEqual([row["index"] for row in payload["data"]], list(range(7)))
        self.assertEqual([len(call.args[0]) for call in engine.embed_texts.call_args_list], [6, 1])
        self.assertTrue(all(len(row["embedding"]) == 768 for row in payload["data"]))

    def test_openai_embeddings_rejects_unsupported_dimensions(self):
        handler = SimpleNamespace(server=SimpleNamespace(embeddings=Mock()))

        with self.assertRaisesRegex(ValueError, "exactamente 768"):
            server.MatickHandler._openai_embeddings(handler, {
                "model": "matick-embeddinggemma-2",
                "input": "hola",
                "dimensions": 384,
            })

    def test_custom_decision_route_returns_only_a_valid_model_choice(self):
        model_id = "gpu/embeddinggemma-2-ft-typed-decision"
        motor = SimpleNamespace(
            estado={"cargado": True, "modelo_id": model_id},
            decidir=Mock(return_value={"answers": {"decision": {"label": "yes", "confidence": 0.92}}}),
            iniciar=Mock(),
        )
        with patch.object(server.modelo_decision, "modelo_activo", return_value={"id": model_id}), \
                patch.object(server.modelo_decision, "MOTOR", motor), \
                patch.object(server.envivo, "registrar"), patch.object(server.envivo, "escuchar"), \
                patch.object(server.envivo, "dejar_de_escuchar"), patch.object(server.envivo, "respuesta_final"):
            status, payload = self._post("/v1/decide", {
                "model": model_id,
                "prompt": "Choose the best option.",
                "choices": ["yes", "no"],
                "context": {"request": "do it"},
            }, SimpleNamespace())

        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload, {"decision": "yes", "confidence": 0.92})
        motor.decidir.assert_called_once()
        self.assertEqual(motor.decidir.call_args.args[0], {"request": "do it"})
        self.assertEqual(
            motor.decidir.call_args.args[1]["decision"]["criteria"],
            {"yes": "yes", "no": "no"},
        )

    def test_custom_decision_starts_a_cold_model_and_reports_not_ready(self):
        model_id = "gpu/embeddinggemma-2-ft-typed-decision"
        motor = SimpleNamespace(estado={"cargado": False, "cargando": False, "error": ""}, iniciar=Mock(), decidir=Mock())
        with patch.object(server.modelo_decision, "modelo_activo", return_value={"id": model_id}), \
                patch.object(server.modelo_decision, "MOTOR", motor):
            status, payload = server.MatickHandler._openai_decide(SimpleNamespace(), {
                "model": model_id,
                "prompt": "Choose one.",
                "choices": ["yes", "no"],
            })

        self.assertEqual(status, HTTPStatus.SERVICE_UNAVAILABLE)
        self.assertIn("no está cargado", payload["error"]["message"])
        motor.iniciar.assert_called_once_with()
        motor.decidir.assert_not_called()

    def test_custom_decision_refuses_a_model_other_than_the_selected_one(self):
        motor = SimpleNamespace(estado={"cargado": True, "modelo_id": "gpu/other-model"}, decidir=Mock())
        with patch.object(server.modelo_decision, "modelo_activo", return_value={"id": "gpu/other-model"}), \
                patch.object(server.modelo_decision, "MOTOR", motor):
            status, payload = server.MatickHandler._openai_decide(SimpleNamespace(), {
                "model": "gpu/embeddinggemma-2-ft-typed-decision",
                "prompt": "Choose one.",
                "choices": ["yes", "no"],
            })

        self.assertEqual(status, HTTPStatus.CONFLICT)
        self.assertIn("no coincide", payload["error"]["message"])
        motor.decidir.assert_not_called()

    def test_custom_decision_rejects_a_choice_not_in_the_request(self):
        model_id = "gpu/embeddinggemma-2-ft-typed-decision"
        motor = SimpleNamespace(
            estado={"cargado": True, "modelo_id": model_id},
            decidir=Mock(return_value={"answers": {"decision": {"label": "maybe", "confidence": 0.8}}}),
            iniciar=Mock(),
        )
        with patch.object(server.modelo_decision, "modelo_activo", return_value={"id": model_id}), \
                patch.object(server.modelo_decision, "MOTOR", motor):
            status, payload = server.MatickHandler._openai_decide(SimpleNamespace(), {
                "model": model_id,
                "prompt": "Choose one.",
                "choices": ["yes", "no"],
            })

        self.assertEqual(status, HTTPStatus.BAD_GATEWAY)
        self.assertIn("decisión inválida", payload["error"]["message"])

    def test_origen_peticion_detecta_deepseek_harness_y_forzar_openai(self):
        from matick_cloud import api_externa

        self.assertEqual(
            api_externa.origen_peticion(
                "api-local",
                {"User-Agent": "openai-node/4.0"},
                data={"messages": [{"role": "system", "content": "You are running inside DeepSeek Harness."}]},
                forzar_api_openai=True,
            ),
            "API externa · DeepSeek Harness",
        )
        self.assertEqual(
            api_externa.origen_peticion("api-local", {"X-Matick-Client": "MiApp"}, forzar_api_openai=True),
            "API externa · MiApp",
        )
        self.assertEqual(
            api_externa.origen_peticion("windows-dx12", {}, forzar_api_openai=True),
            "Matick (app) · API OpenAI",
        )

    def test_ultimo_mensaje_openai_soporta_texto_multimodal_y_herramientas(self):
        from matick_cloud import api_externa

        self.assertEqual(
            api_externa.ultimo_mensaje_openai([
                {"role": "system", "content": "sys"},
                {"role": "user", "content": [
                    {"type": "text", "text": "Qué ves aquí"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
                ]},
            ]),
            "Qué ves aquí [+1 imagen]",
        )
        self.assertIn(
            "[Continuación tras herramienta «read_file»]",
            api_externa.ultimo_mensaje_openai([
                {"role": "user", "content": "Revisa el archivo"},
                {"role": "tool", "name": "read_file", "content": "contenido"},
            ]),
        )

    def test_acumulador_sse_openai_rearma_chunks_partidos_y_tool_calls(self):
        from matick_cloud import api_externa

        acum = api_externa.AcumuladorSSEOpenAI()
        stream_completo = (
            b'data: {"choices":[{"delta":{"reasoning_content":"pienso "}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"Hola "}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"Mi Lord"}}]}\n\n'
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"leer_","arguments":"{\\"ruta\\":"}}]}}]}\n\n'
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"archivo","arguments":"\\"a.txt\\"}"}}]}}]}\n\n'
            b'data: {"choices":[],"usage":{"prompt_tokens":120,"completion_tokens":25}}\n\n'
            b'data: [DONE]\n\n'
        )
        # Partir en fragmentos arbitrarios para probar reconstrucción por líneas
        for i in range(0, len(stream_completo), 19):
            acum.alimentar(stream_completo[i:i + 19])
        res = acum.resumen()
        self.assertEqual(res["content"], "Hola Mi Lord")
        self.assertEqual(res["reasoning"], "pienso")
        self.assertEqual(res["tool_calls"], [{"name": "leer_archivo", "arguments": '{"ruta":"a.txt"}'}])
        self.assertEqual(res["usage"], {"prompt_tokens": 120, "completion_tokens": 25})

    def test_proxy_openai_local_stream_y_json_se_registran_en_externos(self):
        import io
        import json
        import tempfile
        from pathlib import Path
        from matick_cloud import envivo

        class _FakeResp:
            def __init__(self, chunks, ctype="text/event-stream; charset=utf-8", status=200):
                self._chunks = list(chunks)
                self.headers = {"Content-Type": ctype}
                self.status = status

            def read1(self, _n=4096):
                return self._chunks.pop(0) if self._chunks else b""

            def read(self):
                return b"".join(self._chunks)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            ext_file = Path(tmp) / "externos.jsonl"
            with patch.object(envivo, "_EXTERNOS", ext_file), patch.object(envivo, "_ultimo_t_ext", 0.0):
                # 1) Stream SSE (caso DeepSeek Harness)
                wfile_stream = io.BytesIO()
                local = Mock()
                local._port = 18080
                local._key = "k"
                local._model = "local/177853b4bee84bcb7943"
                local._load_params = {"context_length": 32768}
                local._ready.return_value = True
                local.models.return_value = [{
                    "key": "local/177853b4bee84bcb7943",
                    "name": "Matick-Gemma-4-E2B-Mexicano-v5-Tal-Q5_K_M",
                    "chat_supported": True,
                }]
                state = Mock()
                state.get.return_value = {"model": "local/177853b4bee84bcb7943"}
                handler = SimpleNamespace(
                    _openai_actor="api-local",
                    headers={"User-Agent": "dsh-desktop/1.0"},
                    server=SimpleNamespace(use_local=True, local=local, model_state=state),
                    send_response=Mock(),
                    send_header=Mock(),
                    end_headers=Mock(),
                    _respond=Mock(),
                    wfile=wfile_stream,
                    close_connection=False,
                )
                sse_chunks = [
                    b'data: {"choices":[{"delta":{"content":"Va, Mi Lord, "}}]}\n\n',
                    b'data: {"choices":[{"delta":{"content":"todo al cien."}}]}\n\n',
                    b'data: {"choices":[],"usage":{"prompt_tokens":50,"completion_tokens":10}}\n\n',
                    b'data: [DONE]\n\n',
                ]
                with patch.object(server, "urlopen", return_value=_FakeResp(sse_chunks)):
                    server.MatickHandler._proxy_openai_local(handler, {
                        "model": "local/177853b4bee84bcb7943",
                        "stream": True,
                        "messages": [{"role": "user", "content": "Holaaaa"}],
                    })
                self.assertEqual(wfile_stream.getvalue(), b"".join(sse_chunks))

                # 2) Non-stream JSON con tool_call
                wfile_json = io.BytesIO()
                handler.wfile = wfile_json
                payload_json = json.dumps({
                    "choices": [{"message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"function": {"name": "buscar", "arguments": "{\"q\":\"x\"}"}}],
                    }}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 8},
                }).encode("utf-8")
                with patch.object(server, "urlopen", return_value=_FakeResp([payload_json], "application/json")):
                    server.MatickHandler._proxy_openai_local(handler, {
                        "model": "local/177853b4bee84bcb7943",
                        "stream": False,
                        "messages": [{"role": "user", "content": "Busca x"}],
                    })

                eventos = envivo.externos(0.0)
                self.assertTrue(eventos)
                self.assertTrue(all(e["origen"] == "API externa · DeepSeek Harness" for e in eventos))
                # Timestamps estrictamente crecientes (evita pérdida en polling ?desde=)
                ts = [e["t"] for e in eventos]
                self.assertEqual(ts, sorted(ts))
                self.assertEqual(len(ts), len(set(ts)))
                textos_pet = [e["texto"] for e in eventos if e["tipo"] == "peticion"]
                textos_res = [e["texto"] for e in eventos if e["tipo"] == "respuesta"]
                textos_tool = [e["texto"] for e in eventos if e["tipo"] == "herramienta"]
                self.assertTrue(any("Holaaaa" in t for t in textos_pet))
                self.assertTrue(any("Va, Mi Lord, todo al cien." in t for t in textos_res))
                self.assertTrue(any("buscar" in t for t in textos_tool))
                self.assertTrue(any("Solicitó ejecutar herramienta(s): buscar" in t for t in textos_res))


if __name__ == "__main__":
    unittest.main()
