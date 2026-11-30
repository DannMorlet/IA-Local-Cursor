"""Pruebas integrales del modo Antigravity compacto (Qwen3.5-4B), Escritorio Local bajo demanda,
procesos lazy/caché y compatibilidad 100% entre Morlet Reloj y Matick Studio LM."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "App" / "cloud"))

from matick_cloud import api_externa, codex, contexto_equipo, enlace_movil, habilidades, local_engine, modelo_decision, provider, server  # noqa: E402


def _dummy_tool(name: str, desc: str = "Herramienta de prueba") -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }


class AntigravityCompactoTests(unittest.TestCase):
    def test_detecta_modelos_compactos_y_gemma_e2b(self) -> None:
        info_qwen4b = {"name": "Qwen3.5-4B-Q4_K_M", "size_bytes": int(2.55 * 1024**3)}
        info_big = {"name": "Qwen3.5-35B-A3B-Q4_K_M", "size_bytes": int(21.0 * 1024**3)}
        info_gemma = {"name": "Matick-Gemma-4-E2B-Mexicano-v4-Q4_K_M", "size_bytes": int(2.8 * 1024**3)}
        self.assertTrue(contexto_equipo.es_modelo_compacto("local/qwen4b", info_qwen4b))
        self.assertFalse(contexto_equipo.es_modelo_compacto("local/qwen35b", info_big))
        self.assertTrue(contexto_equipo.es_modelo_compacto("local/gemma", info_gemma))
        self.assertFalse(contexto_equipo.es_gemma_e2b("local/qwen4b", info_qwen4b))
        self.assertTrue(contexto_equipo.es_gemma_e2b("local/gemma", info_gemma))

    def test_seleccion_herramientas_compacto_tope_y_escritorio(self) -> None:
        catalogo = [
            _dummy_tool(n, "Descripción muy larga " * 15)
            for n in (
                "plan_tareas", "buscar_habilidades", "leer_habilidad", "consultar_conocimiento",
                "activar_herramientas", "buscar_archivos", "listar_carpeta", "leer_archivo",
                "matick_code", "web_buscar", "web_leer", "navegador", "memoria", "decidir_opciones",
                "blender_modelar", "freecad_modelar", "pdf_crear", "hoja_de_calculo",
                "telefono_bateria", "juego_jugar", "reproducir_spotify", "github_buscar",
                "pantalla_ver", "accion_y_ver", "ventana_listar", "ventana_activar",
                "ventana_controles", "app_abrir", "raton_clic", "teclado_escribir", "teclado_tecla",
            )
        ]
        sel = contexto_equipo.seleccionar_herramientas_turno(
            catalogo, "revisa el archivo notas.txt", ctx_cargado=32768, modelo_compacto=True,
        )
        self.assertLessEqual(len(sel), 10)
        nombres = {t["function"]["name"] for t in sel}
        self.assertIn("buscar_habilidades", nombres)
        self.assertIn("consultar_conocimiento", nombres)
        self.assertIn("activar_herramientas", nombres)
        for t in sel:
            self.assertLessEqual(len(t["function"]["description"]), 85)

        sel_esc = contexto_equipo.seleccionar_herramientas_turno(
            catalogo, "mira mi pantalla y abre calculadora", ctx_cargado=32768,
            modelo_compacto=True, escritorio_activo=True,
        )
        self.assertLessEqual(len(sel_esc), 14)
        nombres_esc = {t["function"]["name"] for t in sel_esc}
        self.assertTrue({"pantalla_ver", "accion_y_ver", "app_abrir", "raton_clic"}.issubset(nombres_esc))

    def test_parser_tool_call_qwen3_json_xml_y_gemma(self) -> None:
        txt_json = 'Voy a revisar.\n<tool_call>{"name": "leer_archivo", "arguments": {"ruta": "C:\\\\demo.txt"}}</tool_call>'
        limpio, llamadas = codex.extraer_llamadas_texto(txt_json)
        self.assertEqual(limpio, "Voy a revisar.")
        self.assertEqual(len(llamadas), 1)
        self.assertEqual(llamadas[0]["function"]["name"], "leer_archivo")
        self.assertEqual(llamadas[0]["function"]["arguments"]["ruta"], "C:\\demo.txt")

        txt_xml = (
            '<tool_call><function=activar_herramientas>'
            '<parameter=grupos>["escritorio"]</parameter>'
            '</function></tool_call>'
        )
        limpio2, llamadas2 = codex.extraer_llamadas_texto(txt_xml)
        self.assertEqual(limpio2, "")
        self.assertEqual(len(llamadas2), 1)
        self.assertEqual(llamadas2[0]["function"]["name"], "activar_herramientas")
        self.assertEqual(llamadas2[0]["function"]["arguments"]["grupos"], ["escritorio"])

        txt_gemma = '<|tool_call>call:leer_archivo{ruta:<|"|>demo.txt<|"|>}<tool_call|>'
        limpio3, llamadas3 = codex.extraer_llamadas_texto(txt_gemma)
        self.assertEqual(limpio3, "")
        self.assertEqual(llamadas3[0]["function"]["name"], "leer_archivo")

        self.assertTrue(codex.tiene_llamada_texto(txt_xml))
        self.assertEqual(server._limpiar_salida_modelo("Hola <tool_call>roto"), "Hola")

    def test_habilidades_cache_ttl_y_busqueda_bajo_demanda(self) -> None:
        hab = habilidades.Habilidades(ROOT)
        cat1 = hab.catalogo()
        self.assertGreater(cat1["total"], 10)
        t0 = time.perf_counter()
        cat2 = hab.catalogo()
        ms_cached = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(cat1["total"], cat2["total"])
        self.assertLess(ms_cached, 25.0)

        self.assertEqual(hab.para_prompt("hola cuanto es dos mas dos", limite=3, solo_coincidencias=True, puntaje_minimo=3.0), "")
        hits = hab.buscar("python", limite=5)
        self.assertGreater(len(hits), 0)

    def test_procesos_lazy_y_config_limpia(self) -> None:
        # Tal FP32 no se precarga en el arranque y tiene idle timeout activo.
        wk = server._TalWorkerFP32()
        self.assertIsNone(wk.proceso)
        self.assertEqual(wk.idle_timeout_s, 300.0)

        self.assertEqual(modelo_decision.PREDETERMINADA["idle_timeout_s"], 600)
        motor_cfg = json.loads((ROOT / "datos" / "configuracion" / "motor-llama.json").read_text(encoding="utf-8"))
        self.assertLessEqual(int(motor_cfg.get("log_verbosity", 2)), 2)

    def test_necesita_escritorio_y_activar_escritorio_bajo_demanda(self) -> None:
        self.assertTrue(server._necesita_escritorio([{"role": "user", "content": "usa el escritorio local para revisar"}]))
        self.assertTrue(server._necesita_escritorio([{"role": "user", "content": "qué ventanas hay abiertas ahorita"}]))
        self.assertTrue(server._necesita_escritorio([{"role": "user", "content": "toma captura de la pantalla"}]))
        self.assertFalse(server._necesita_escritorio([{"role": "user", "content": "busca en google una receta de tacos"}]))

        # Simula un turno compacto con Qwen3.5-4B donde el mensaje inicial NO dispara _necesita_escritorio,
        # pero la palanca Escritorio Local SÍ está encendida y el modelo llama activar_herramientas(["escritorio"]).
        capturas_chat: list[dict] = []

        class FakeLocal:
            _load_params = {"context_length": 32768}
            _lock = threading.Lock()

            def models(self):
                return [{
                    "key": "local/qwen35-4b",
                    "name": "Qwen3.5-4B-Q4_K_M",
                    "size_bytes": int(2.55 * 1024**3),
                    "chat_supported": True,
                    "loaded_instances": [{"id": "local/qwen35-4b"}],
                }]

            def chat(self, model, messages, params, *, system_prompt="", system_context="", turn_context="", tools=None, **kw):
                capturas_chat.append({
                    "params": dict(params or {}),
                    "system_context": system_context,
                    "turn_context": turn_context,
                    "tool_names": [t["function"]["name"] for t in (tools or [])],
                })
                if len(capturas_chat) == 1:
                    return {
                        "content": "",
                        "tool_calls": [{
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "activar_herramientas", "arguments": {"grupos": ["escritorio"]}},
                        }],
                    }
                return {"content": "Listo, Mi Lord, ya quedaron activas las herramientas de Escritorio Local.", "tool_calls": []}

        class FakeMcp:
            def select(self, *a, **kw):
                return [{"name": "leer_archivo", "description": "Lee un archivo", "inputSchema": {"type": "object", "properties": {}}}]

            def list_tools(self):
                return [
                    {"name": "pantalla_ver", "description": "Captura la pantalla", "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "accion_y_ver", "description": "Ejecuta acción y captura", "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "app_abrir", "description": "Abre una app", "inputSchema": {"type": "object", "properties": {}}},
                ]

        fake_srv = SimpleNamespace(
            local=FakeLocal(),
            mcp=FakeMcp(),
            herr=SimpleNamespace(desactivadas=lambda: set()),
            hab=SimpleNamespace(para_prompt=lambda *a, **kw: "", buscar=lambda *a, **kw: []),
            rags=SimpleNamespace(refresh_if_changed=lambda: None, seleccionar_colecciones=lambda q: [], search=lambda *a, **kw: [], collections=lambda: []),
            higgsfield=SimpleNamespace(estado=lambda: {"configurada": False}),
            gemini_media=SimpleNamespace(estado=lambda: {"configurada": False}),
            conectores=SimpleNamespace(herramientas=lambda: []),
            agentes=SimpleNamespace(uso=lambda *a: None),
            convs=SimpleNamespace(informe_delegado=lambda *a, **kw: ""),
            server_address=("127.0.0.1", 8787),
        )

        with patch.object(server, "_escritorio_activo", return_value=True), \
             patch.object(server, "_esfuerzo_leer", return_value={"nivel": "avanzado", "manual": "local/qwen35-4b"}), \
             patch.object(server.ui_tars, "instalado", return_value=False), \
             patch.object(server.showui_matick, "instalado", return_value=False), \
             patch.object(server.omniparser_matick, "instalado", return_value=False), \
             patch.object(server.camara_webcam, "disponible", return_value=False), \
             patch.object(server.ojo_de_dios, "instalado", return_value=False), \
             patch.object(server.modelo_decision, "activo_para", return_value=False):
            res = server._run_work_turn(
                fake_srv,
                "local/qwen35-4b",
                [{"role": "user", "content": "ayúdame a organizar mi proyecto y luego vemos lo demás"}],
                {"reasoning": "high", "max_output_tokens": -1},
                "Eres Matick.",
                "",
            )

        self.assertIn("Listo", res["content"])
        self.assertEqual(len(capturas_chat), 2)
        # 1) Reasoning compacto bajó de high → low y max_output_tokens=-1 se acotó a <= 2048
        self.assertEqual(capturas_chat[0]["params"]["reasoning"], "low")
        self.assertGreater(capturas_chat[0]["params"]["max_output_tokens"], 0)
        self.assertLessEqual(capturas_chat[0]["params"]["max_output_tokens"], 2048)
        # 2) Prompt de sistema compacto y estático (< 2500 chars, idéntico entre rondas para KV Cache)
        self.assertLess(len(capturas_chat[0]["system_context"]), 2500)
        self.assertEqual(capturas_chat[0]["system_context"], capturas_chat[1]["system_context"])
        # 3) Nombres nativos preservados (sin alias Buscar/Ejecutar)
        self.assertNotIn("Buscar", capturas_chat[0]["tool_names"])
        self.assertNotIn("Ejecutar", capturas_chat[0]["tool_names"])
        self.assertIn("matick_code", capturas_chat[0]["tool_names"])
        # 4) Tras activar_herramientas(["escritorio"]), pantalla_ver y accion_y_ver están visibles en ronda 2
        self.assertIn("pantalla_ver", capturas_chat[1]["tool_names"])
        self.assertIn("accion_y_ver", capturas_chat[1]["tool_names"])

    def test_freno_antibucle_tope_menos_uno_y_models_no_bloquea_durante_chat(self) -> None:
        # 1) Detector de bucle repetitivo en provider.py
        repetido = ("Entonces debemos verificar el precio de la ginebra más cara del mundo ahora mismo. " * 6)
        self.assertTrue(provider.OpenAICompatibleProvider._detectar_bucle(repetido))
        self.assertFalse(provider.OpenAICompatibleProvider._detectar_bucle("Respuesta normal sin bucles repetitivos."))

        # 2) local_engine.models() NO se congela mientras chat() está generando
        eng = local_engine.LocalLlamaEngine(ROOT, ROOT / "modelos", ROOT / "llama-server.exe", enabled=True)
        eng._model = "local/demo"
        eng._port = 55555
        eng._key = "k"
        eng._process = SimpleNamespace(poll=lambda: None)
        eng._inventory = lambda: {}  # type: ignore[method-assign]
        eng._ready = lambda: True  # type: ignore[method-assign]

        chat_en_curso = threading.Event()
        soltar_chat = threading.Event()

        def _fake_respond(*a, **kw):
            chat_en_curso.set()
            soltar_chat.wait(timeout=3.0)
            return {"content": "ok"}

        with patch.object(local_engine.OpenAICompatibleProvider, "respond", side_effect=_fake_respond):
            hilo = threading.Thread(target=lambda: eng.chat("local/demo", [{"role": "user", "content": "hi"}], {}))
            hilo.start()
            self.assertTrue(chat_en_curso.wait(timeout=2.0))
            t0 = time.perf_counter()
            eng.models()  # debe volver al instante sin esperar a que termine chat()
            elapsed = time.perf_counter() - t0
            soltar_chat.set()
            hilo.join(timeout=2.0)
        self.assertLess(elapsed, 0.5)


class MatickRelojCompatTests(unittest.TestCase):
    def _mock_handler(self, path: str, body: dict | None = None, *, token: str = "tok-reloj", method: str = "POST"):
        raw = json.dumps(body or {}).encode("utf-8") if body is not None else b""
        resp_box: dict = {}

        h = object.__new__(server.MatickHandler)
        h.path = path
        h.command = method
        h.headers = {
            "Authorization": "Bearer " + token,
            "Content-Length": str(len(raw)),
            "Content-Type": "application/json",
        }
        h.rfile = io.BytesIO(raw)
        h.wfile = io.BytesIO()
        h.close_connection = False

        def _respond(status, payload):
            resp_box["status"] = int(status)
            resp_box["body"] = payload

        h._respond = _respond  # type: ignore[method-assign]
        h.server = SimpleNamespace(
            tokens={"matick-studio-lm": "tok-local", "matick-reloj": "tok-reloj", "api-local": "tok-api"},
            use_local=True,
            server_address=("127.0.0.1", 8787),
            freellmapi=SimpleNamespace(settings=lambda: {"active": False}),
            graffiti=SimpleNamespace(query=lambda q: f"respuesta-grafo:{q}" if q else (_ for _ in ()).throw(ValueError("falta query"))),
            local=SimpleNamespace(
                configured=True, reason="", parciales=lambda: 0,
                models_dir=ROOT / "modelos",
                models=lambda: [{
                    "key": "local/qwen4b", "name": "Qwen3.5-4B-Q4_K_M",
                    "type": "llm", "chat_supported": True, "size_bytes": 2_700_000_000,
                    "loaded_instances": [{"id": "local/qwen4b"}],
                }],
                load=lambda m, p: {"status": "loaded", "instance_id": m},
                _lock=threading.Lock(),
                _ready=lambda: False,
            ),
            model_state=SimpleNamespace(
                get=lambda: {"model": "local/qwen4b"},
                get_for_model=lambda m: {"load": {}},
                set=lambda d: d,
            ),
        )
        return h, resp_box

    def test_actor_sin_command_y_permisos_escritorio_reloj(self) -> None:
        h, _ = self._mock_handler("/v1/escritorio", method="GET")
        delattr(h, "command")  # asegura que _actor no lance AttributeError en mocks sin .command
        self.assertEqual(h._actor(), "matick-reloj")

        # GET /v1/escritorio permitido para matick-reloj
        h_get, box_get = self._mock_handler("/v1/escritorio", method="GET")
        h_get.do_GET()
        self.assertEqual(box_get["status"], 200)
        self.assertIn("activo", box_get["body"])

        # POST /v1/escritorio prohibido (403) para matick-reloj
        h_post, box_post = self._mock_handler("/v1/escritorio", {"activo": True}, method="POST")
        h_post.do_POST()
        self.assertEqual(box_post["status"], 403)

    def test_cuatro_modulos_v2_aceptan_payload_de_matick_reloj(self) -> None:
        # 1) Graffiti: Reloj envía {"pregunta": ...}
        h1, b1 = self._mock_handler("/v1/graffiti/query", {"pregunta": "arquitectura"})
        h1.do_POST()
        self.assertEqual(b1["status"], 200)
        self.assertEqual(b1["body"]["respuesta"], "respuesta-grafo:arquitectura")
        self.assertEqual(b1["body"]["resultado"], "respuesta-grafo:arquitectura")

        # 2) OpenJarvis: Reloj envía {"mensaje": ...}
        with patch.object(server.openjarvis_puente, "chat", side_effect=lambda msgs: {"texto": "oj:" + msgs[0]["content"], "modelo": "oj"}):
            h2, b2 = self._mock_handler("/v1/openjarvis/chat", {"mensaje": "hola jarvis"})
            h2.do_POST()
        self.assertEqual(b2["status"], 200)
        self.assertEqual(b2["body"]["respuesta"], "oj:hola jarvis")

        # 3) Hermes: Reloj envía {"mensaje": ..., "nueva_sesion": true}
        with patch.object(server.hermes_puente, "ejecutar_turno", side_effect=lambda _r, prompt, _s, **kw: {"content": f"hm:{prompt}:{kw['conversacion_id']}", "model": "hermes"}):
            h3, b3 = self._mock_handler("/v1/hermes/chat", {"mensaje": "revisa repo", "nueva_sesion": True})
            h3.do_POST()
        self.assertEqual(b3["status"], 200)
        self.assertTrue(b3["body"]["respuesta"].startswith("hm:revisa repo:reloj-hermes-"))

        # 4) Gemini: Reloj envía {"mensaje": ..., "modelo": ..., "pensamiento": ...}
        recibido_g: dict = {}

        def _fake_gemini(_r, prompt, **kw):
            recibido_g["prompt"] = prompt
            recibido_g.update(kw)
            return {"texto": "gm-ok", "model": kw.get("model")}

        with patch.object(server.gemini_studio, "chat_interaccion", side_effect=_fake_gemini):
            h4, b4 = self._mock_handler("/v1/gemini/chat", {"mensaje": "explica", "modelo": "gemini-4-hydrogen", "pensamiento": "low"})
            h4.do_POST()
        self.assertEqual(b4["status"], 200)
        self.assertEqual(recibido_g["prompt"], "explica")
        self.assertEqual(recibido_g["model"], "gemini-4-hydrogen")
        self.assertEqual(recibido_g["thinking_level"], "low")
        self.assertEqual(b4["body"]["respuesta"], "gm-ok")

    def test_models_get_loaded_y_load_reloj_persiste_manual(self) -> None:
        h_get, b_get = self._mock_handler("/v1/models", method="GET")
        h_get.do_GET()
        self.assertEqual(b_get["status"], 200)
        self.assertTrue(b_get["body"]["models"][0]["loaded"])
        self.assertTrue(b_get["body"]["models"][0]["cargado"])

        fijados: list[str | None] = []
        with patch.object(server, "_modelo_manual_fijar", side_effect=lambda k: fijados.append(k)):
            h_load, b_load = self._mock_handler("/v1/models/load", {"model": "local/qwen4b"})
            h_load.do_POST()
        self.assertEqual(b_load["status"], 200)
        self.assertEqual(fijados, ["local/qwen4b"])

    def test_cargar_modelo_reloj_respeta_manual_elegido(self) -> None:
        cargados: list[str] = []
        fake_srv = SimpleNamespace(
            use_local=True,
            local=SimpleNamespace(
                _lock=threading.Lock(),
                _ready=lambda: False,
                models=lambda: [
                    {"key": "local/e2b", "name": "Gemma-E2B", "preferred": True, "chat_supported": True, "size_bytes": 2_600_000_000},
                    {"key": "local/qwen4b", "name": "Qwen3.5-4B-Q4_K_M", "preferred": False, "chat_supported": True, "size_bytes": 2_700_000_000},
                ],
                load=lambda k, p: (cargados.append(k) or {"status": "loaded", "params_efectivos": p}),
            ),
            model_state=SimpleNamespace(set=lambda d: d),
        )
        with patch.object(server, "_esfuerzo_leer", return_value={"nivel": "avanzado", "manual": "local/qwen4b"}), \
             patch.object(server, "_esf_parametros_carga", return_value={}):
            ok = server._cargar_modelo_reloj(fake_srv)
        self.assertTrue(ok)
        self.assertEqual(cargados, ["local/qwen4b"])

    def test_freecad_y_glb_alta_en_archivos_movil_y_enlace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            docs = base / "Documentos"
            docs.mkdir(parents=True)
            fc_dir = base / "Modelos 3D" / "FreeCAD" / "soporte-demo"
            fc_dir.mkdir(parents=True)
            for fname in ("vista-previa.png", "soporte-demo.glb", "soporte-demo.step", "soporte-demo.FCStd"):
                (fc_dir / fname).write_bytes(b"ok")
            bl_dir = base / "Modelos 3D" / "Blender" / "dragon-2m"
            bl_dir.mkdir(parents=True)
            for fname in ("vista-previa.png", "dragon-2m.glb", "dragon-2m-alta.glb"):
                (bl_dir / fname).write_bytes(b"ok")

            with patch.object(server.pdf_matick, "CARPETA", docs):
                items = server._construir_archivos_movil({
                    "freecad": {
                        "carpeta": "soporte-demo",
                        "titulo": "Soporte Demo",
                        "glb": "soporte-demo.glb",
                        "step": "soporte-demo.step",
                        "fcstd": "soporte-demo.FCStd",
                    },
                    "blender": {
                        "carpeta": "dragon-2m",
                        "titulo": "Dragón 2M",
                        "glb": "dragon-2m.glb",
                        "glb_alta": "dragon-2m-alta.glb",
                    },
                })
                handler_em = object.__new__(enlace_movil._Manejador)
                _, resuelto_fc = handler_em._resolver_archivo_descargas("/app/freecad/soporte-demo/soporte-demo.step")
                _, resuelto_bl = handler_em._resolver_archivo_descargas("/app/blender/dragon-2m/dragon-2m-alta.glb")

        self.assertEqual(len(items), 2)
        bl_item = next(i for i in items if i.get("carpeta") == "dragon-2m")
        fc_item = next(i for i in items if i.get("carpeta") == "soporte-demo")
        self.assertTrue(bl_item.get("glb_alta_ruta", "").endswith("dragon-2m-alta.glb"))
        self.assertEqual(fc_item.get("motor"), "freecad")
        self.assertTrue(fc_item.get("step_ruta", "").endswith("soporte-demo.step"))
        self.assertTrue(fc_item.get("fcstd_ruta", "").endswith("soporte-demo.FCStd"))
        self.assertIsNotNone(resuelto_fc)
        self.assertIsNotNone(resuelto_bl)
        self.assertIn("/v1/escritorio", enlace_movil.RUTAS_GET)

        resp_oai = api_externa.respuesta_openai({"content": "ok", "freecad": {"carpeta": "soporte-demo"}}, "local/qwen4b")
        self.assertIn("freecad", resp_oai["matick"])


if __name__ == "__main__":
    unittest.main()
