from __future__ import annotations

import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import ANY, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import modelo_decision, server
from matick_cloud.rag import RagKnowledgeBase
from matick_cloud.objetivos_autonomos import ObjetivosStore


class ObjetivoDecisionTests(unittest.TestCase):
    def test_decision_marks_persistent_work_as_objective(self) -> None:
        respuesta = {
            "answers": {
                "agente": {"label": "trabajo", "confidence": 0.9, "probabilities": {"trabajo": 0.9}},
                "objetivo": {"label": "persistente", "confidence": 0.88,
                             "probabilities": {"persistente": 0.88, "directa": 0.12}},
            },
            "ms": 45,
        }
        with patch.object(modelo_decision.MOTOR, "decidir", return_value=respuesta) as decidir:
            resultado = modelo_decision.enrutar("Implementa y verifica varios cambios.", evaluar_objetivo=True)

        self.assertTrue(resultado["objetivo"]["requerido"])
        self.assertEqual(resultado["objetivo"]["confianza"], 0.88)
        self.assertIn("objetivo", decidir.call_args.args[1])

    def test_automatic_objective_requires_decision_confidence(self) -> None:
        persistente = {"objetivo": {"requerido": True, "confianza": 0.8}}
        directa = {"objetivo": {"requerido": False, "confianza": 0.99}}

        complejo = "Implementa, integra y documenta este sistema por fases."
        # Morlet (2026-11-23): el modo automático está apagado; solo el botón 🎯 o una orden explícita crean objetivos.
        with patch.object(server, "_OBJ_AUTOMATICO_PERMITIDO", False):
            self.assertEqual(server._objetivo_automatico("Implementa y prueba la integración.", persistente, 0.6), "")
            self.assertEqual(server._objetivo_automatico("Responde una duda corta.", directa, 0.6), "")
            self.assertEqual(server._objetivo_automatico(complejo, None, 0.6), "")
        # Si se reactivara, la decisión del modelo no basta por sí sola y la charla corta nunca es objetivo.
        with patch.object(server, "_OBJ_AUTOMATICO_PERMITIDO", True):
            self.assertEqual(server._objetivo_automatico("Responde una duda corta.", directa, 0.6), "")
            self.assertEqual(server._objetivo_automatico(complejo, None, 0.6), complejo)

    def test_pdf_progress_persists_checkpoint_and_observes_stop(self) -> None:
        obj = {"id": "objetivo-test", "estado": "trabajando", "objetivo": "Escribir libro", "hitos_rag": []}
        with (patch.object(server, "_objetivo_leer", return_value=obj),
              patch.object(server, "_objetivo_guardar") as guardar,
              patch.object(server, "_objetivo_rag_actualizar") as actualizar):
            server._objetivo_pdf_progreso(None, "objetivo-test", {
                "etapa": "redacción", "actual": 1, "total": 2000, "titulo": "Inicio",
                "resumen": "Primera página del manuscrito.",
            })
            self.assertEqual(obj["progreso"]["actual"], 1)
            self.assertIn("Primera página", obj["hitos_rag"][0])
            guardar.assert_called_once()
            actualizar.assert_called_once()

            obj["estado"] = "detenido"
            with self.assertRaises(InterruptedError):
                server._objetivo_pdf_progreso(None, "objetivo-test", {
                    "etapa": "redacción", "actual": 2, "total": 2000, "titulo": "Siguiente",
                })

    def test_pdf_objective_finishes_and_cleans_temporary_rag(self) -> None:
        obj = {"id": "objetivo-test", "estado": "trabajando", "tipo": "pdf",
               "objetivo": "Crear un libro", "pedido": {}, "progreso": {}}
        with (
            patch.object(server, "_objetivo_leer", return_value=obj),
            patch.object(server, "_objetivo_guardar") as guardar,
            patch.object(server, "_estado_modelo", return_value={"cargado": True}),
            patch.object(server, "_crear_pdf_chat", return_value={
                "pdf": {"nombre": "libro.pdf", "paginas": 2000, "titulo": "Libro"},
            }),
            patch.object(server, "_objetivo_rag_limpiar") as limpiar,
            patch.object(server, "_pens_hilo"),
            patch.object(server, "_pens_detalle"),
            patch.object(server.envivo, "registrar"),
        ):
            server._objetivo_bucle(object())

        self.assertEqual(obj["estado"], "cumplido")
        self.assertEqual(obj["archivo"], "libro.pdf")
        self.assertEqual(obj["progreso"]["total"], 2000)
        guardar.assert_called()
        limpiar.assert_called_once_with(ANY, "objetivo-test")

    def test_failed_pdf_objective_pauses_without_cleaning_checkpoint(self) -> None:
        obj = {"id": "objetivo-test", "estado": "trabajando", "tipo": "pdf",
               "objetivo": "Crear un libro", "pedido": {}, "progreso": {}}
        with (
            patch.object(server, "_objetivo_leer", return_value=obj),
            patch.object(server, "_objetivo_guardar") as guardar,
            patch.object(server, "_estado_modelo", return_value={"cargado": True}),
            patch.object(server, "_crear_pdf_chat", side_effect=RuntimeError("fallo de prueba")),
            patch.object(server, "_objetivo_rag_actualizar") as actualizar,
            patch.object(server, "_objetivo_rag_limpiar") as limpiar,
            patch.object(server, "_pens_hilo"),
            patch.object(server, "_pens_detalle"),
            patch.object(server.envivo, "registrar"),
        ):
            server._objetivo_bucle(object())

        self.assertEqual(obj["estado"], "pausado")
        self.assertIn("borrador se conserva", obj["nota"])
        guardar.assert_called()
        actualizar.assert_called_once_with(ANY, obj)
        limpiar.assert_not_called()

    def test_pdf_objective_resumes_if_stop_is_cleared_before_worker_exits(self) -> None:
        obj = {"id": "objetivo-test", "estado": "trabajando", "tipo": "pdf",
               "objetivo": "Crear un libro", "pedido": {}, "progreso": {}}
        llamadas = []

        def generar(*_args, **_kwargs):
            llamadas.append(True)
            if len(llamadas) == 1:
                obj["estado"] = "detenido"
                obj["estado"] = "trabajando"
                raise InterruptedError("cancelado durante el cambio")
            return {"pdf": {"nombre": "libro.pdf", "paginas": 20, "titulo": "Libro"}}

        with (
            patch.object(server, "_objetivo_leer", return_value=obj),
            patch.object(server, "_objetivo_guardar"),
            patch.object(server, "_estado_modelo", return_value={"cargado": True}),
            patch.object(server, "_crear_pdf_chat", side_effect=generar),
            patch.object(server, "_objetivo_rag_limpiar"),
            patch.object(server, "_pens_hilo"),
            patch.object(server, "_pens_detalle"),
            patch.object(server.envivo, "registrar"),
        ):
            server._objetivo_bucle(object())

        self.assertEqual(len(llamadas), 2)
        self.assertEqual(obj["estado"], "cumplido")


class ObjetivoAutonomoStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = ObjetivosStore(Path(self.temp.name) / "objetivos.sqlite3")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_continuous_objective_is_persistent_and_stoppable(self) -> None:
        obj = self.store.crear(
            "Investigar y entrenar TAL",
            "Usar fuentes españolas verificadas",
            tipo="entrenamiento_tal",
            continuo=True,
            metadata={"cantidad": 103},
        )
        self.assertEqual(obj["estado"], "pendiente")
        self.assertTrue(obj["continuo"])
        self.store.actualizar_estado(obj["id"], "trabajando", {"ciclo": 3})
        persisted = ObjetivosStore(Path(self.temp.name) / "objetivos.sqlite3").obtener(obj["id"])
        self.assertEqual(persisted["progreso"]["ciclo"], 3)
        self.store.detener_todos()
        persisted = ObjetivosStore(Path(self.temp.name) / "objetivos.sqlite3").obtener(obj["id"])
        self.assertEqual(persisted["estado"], "detenido")

    def test_reintento_con_la_misma_clave_no_duplica_objetivo(self) -> None:
        primero = self.store.crear("Generar reporte", request_key="matick-reloj:turno-123")
        repetido = self.store.crear("Generar reporte", request_key="matick-reloj:turno-123")
        distinto = self.store.crear("Generar reporte", request_key="matick-reloj:turno-124")

        self.assertEqual(primero["id"], repetido["id"])
        self.assertTrue(repetido.get("_reutilizado"))
        self.assertNotEqual(primero["id"], distinto["id"])
        with self.assertRaisesRegex(ValueError, "ya pertenece"):
            self.store.crear("Otro trabajo", request_key="matick-reloj:turno-123")

    def test_migra_cola_existente_antes_de_usar_claves_de_reintento(self) -> None:
        path = Path(self.temp.name) / "cola-vieja.sqlite3"
        db = sqlite3.connect(path)
        try:
            db.execute(
                "CREATE TABLE objetivos (id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL, "
                "tipo TEXT NOT NULL, estado TEXT NOT NULL, continuo INTEGER NOT NULL DEFAULT 0, "
                "prioridad INTEGER NOT NULL DEFAULT 100, metadata TEXT NOT NULL DEFAULT '{}', "
                "progreso TEXT NOT NULL DEFAULT '{}', creado TEXT NOT NULL, actualizado TEXT NOT NULL)"
            )
        finally:
            db.close()
        store = ObjetivosStore(path)
        obj = store.crear("Trabajo tras migración", request_key="matick-reloj:migracion-1")
        self.assertEqual(store.obtener(obj["id"])["titulo"], "Trabajo tras migración")

    def test_reintento_de_api_movil_no_reactiva_el_trabajo(self) -> None:
        class Repetido:
            request_key = None

            def crear(self, *args, **kwargs):
                self.request_key = kwargs.get("request_key")
                return {"_reutilizado": True, "id": "objetivo-1", "titulo": "Generar reporte",
                        "estado": "trabajando", "progreso": {"ciclo": 2}}

        store = Repetido()
        with patch.object(server, "_objetivo_leer", return_value=None), \
                patch.object(server, "_obj_config", return_value={}), \
                patch.object(server, "_obj_store", return_value=store), \
                patch.object(server, "_objetivo_publico", return_value={"estado": "trabajando"}), \
                patch.object(server, "_objetivo_activar_desde_cola") as activar:
            respuesta = server._objetivo_accion(
                object(), "crear", {"objetivo": "Generar reporte", "solicitud_id": "retry-123"},
                actor="matick-reloj",
            )

        self.assertEqual(store.request_key, "matick-reloj:retry-123")
        self.assertTrue(respuesta["solicitud_reutilizada"])
        self.assertEqual(respuesta["objetivo_reutilizado"]["id"], "objetivo-1")
        activar.assert_not_called()

    def test_clave_de_reintento_es_unica_bajo_solicitudes_concurrentes(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        barrera = threading.Barrier(6)

        def crear_reintento() -> str:
            barrera.wait(timeout=5)
            return self.store.crear("Crear una sola entrega", request_key="matick-reloj:concurrente-1")["id"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(lambda _i: crear_reintento(), range(6)))

        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(self.store.listar()), 1)


class ObjetivoRagTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        with patch.object(threading.Thread, "start", lambda _self: None):
            self.rag = RagKnowledgeBase(
                self.root,
                embedder=lambda texts: [[1.0, 0.0] for _ in texts],
                embedding_model_key="embedding-test",
            )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _vector_count(self) -> int:
        db = sqlite3.connect(self.rag._semantic_db)
        try:
            return db.execute("SELECT COUNT(*) FROM vectors WHERE model_key='embedding-test'").fetchone()[0]
        finally:
            db.close()

    def test_tal_memoria_usa_rag_y_tal_base_no_consulta_memoria(self) -> None:
        with patch.object(self.rag, "context_for_query", return_value="fuentes locales") as buscar:
            self.assertEqual(server._tal_contexto_memoria(self.rag, "consulta", "chat"), "fuentes locales")
            buscar.assert_called_once_with("consulta", limit=3)

            buscar.reset_mock()
            self.assertEqual(server._tal_contexto_memoria(self.rag, "consulta", "neuronal"), "")
            buscar.assert_not_called()

    def test_tal_memoria_consulta_vectores_de_archivos_solo_si_hay_intencion(self) -> None:
        class Indice:
            llamadas = 0

            def estado(self):
                return {"vectorizados": 1200}

            def buscar(self, consulta, limite):
                self.llamadas += 1
                self.assertions = (consulta, limite)
                return {"resultados": [{"nombre": "informe.pdf", "tipo": "documento",
                                        "ruta": "C:\\Documentos\\informe.pdf"}]}

        indice = Indice()
        with patch.object(self.rag, "context_for_query", return_value=""):
            contexto = server._tal_contexto_memoria(
                self.rag, "Busca el documento del informe", "chat", files=indice
            )
            self.assertIn("informe.pdf", contexto)
            self.assertEqual(indice.llamadas, 1)
            self.assertEqual(indice.assertions, ("Busca el documento del informe", 3))

            self.assertEqual(server._tal_contexto_memoria(
                self.rag, "¿Qué tal?", "chat", files=indice
            ), "")
            self.assertEqual(indice.llamadas, 1)

    def test_temporary_objective_rag_is_searchable_and_cleans_vectors(self) -> None:
        self.rag.guardar_rag_objetivo_temporal(
            "job-1",
            "# Objetivo\n\nCapítulo: continuidad narrativa y cronología del libro.",
        )
        resultados = self.rag.search(
            "continuidad narrativa cronología libro",
            collection_id="objetivos_temporales",
        )
        self.assertEqual(len(resultados), 1)
        self.assertTrue(resultados[0]["source"].endswith("objetivo-job-1.md"))
        self.assertGreater(self._vector_count(), 0)

        self.rag.limpiar_rag_objetivo_temporal("job-1")
        self.assertEqual(self.rag.search("continuidad narrativa cronología libro",
                                         collection_id="objetivos_temporales"), [])
        self.assertEqual(self._vector_count(), 0)

    def test_temporary_objective_rag_rejects_path_traversal_ids(self) -> None:
        with self.assertRaises(ValueError):
            self.rag.guardar_rag_objetivo_temporal("../other", "contenido")

    def test_consultar_conocimiento_sin_resultados_lista_colecciones_sin_fallar(self) -> None:
        from types import SimpleNamespace

        with (
            patch.object(self.rag, "refresh_if_changed"),
            patch.object(self.rag, "seleccionar_colecciones", return_value=["matick"]),
            patch.object(self.rag, "search", return_value=[]),
        ):
            resultado = server._ejecutar_consultar_conocimiento(
                SimpleNamespace(rags=self.rag), {"consulta": "consulta sin coincidencias", "limite": 2}
            )

        self.assertFalse(resultado["isError"])
        texto = resultado["content"][0]["text"]
        self.assertIn("No encontré fragmentos relevantes", texto)
        self.assertIn("Colecciones disponibles:", texto)
        self.assertIn("matick", texto)




class ObjetivoUniversalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.obj_json = self.root / "datos" / "objetivos" / "actual.json"
        self.obj_db = self.root / "datos" / "objetivos" / "cola.sqlite3"
        self.obj_cfg = self.root / "datos" / "objetivos" / "config.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _patch_paths(self):
        return (
            patch.object(server, "_obj_ruta", return_value=self.obj_json),
            patch.object(server, "_obj_store_ruta", return_value=self.obj_db),
            patch.object(server, "_obj_config_ruta", return_value=self.obj_cfg),
        )

    def test_api_local_and_reloj_can_access_objetivo_route(self) -> None:
        from http import HTTPStatus
        from types import SimpleNamespace
        from unittest.mock import Mock

        for role in ("api-local", "matick-reloj"):
            handler = SimpleNamespace(
                path="/v1/objetivo",
                headers={"Authorization": "Bearer tok-123"},
                server=SimpleNamespace(tokens={role: "tok-123"}),
                _respond=Mock(),
            )
            self.assertEqual(server.MatickHandler._actor(handler), role)

        p1, p2, p3 = self._patch_paths()
        with p1, p2, p3, patch.object(server, "_objetivo_arrancar") as arrancar,                 patch.object(server, "_objetivo_rag_actualizar"),                 patch.object(server.envivo, "registrar"):
            fake_srv = SimpleNamespace(local=SimpleNamespace(models=lambda: []), convs=None, rags=None)
            res = server._objetivo_accion(fake_srv, "crear", {
                "objetivo": "Revisar logs por horas hasta limpiar errores",
                "tipo": "trabajo",
                "continuo": True,
            }, actor="api-local")
            self.assertEqual(res["canal"], "api")
            self.assertTrue(res["continuo"])
            self.assertTrue(res["activo"])
            arrancar.assert_called_once()
            with self.assertRaises(PermissionError):
                server._objetivo_accion(fake_srv, "config", {"forzar_api": True}, actor="api-local")

    def test_objetivo_guarda_su_pedido_y_progreso_en_la_misma_sesion_persistente(self) -> None:
        from types import SimpleNamespace
        from matick_cloud.conversaciones import Conversaciones

        db_path = self.root / "datos" / "conversaciones.sqlite3"
        convs = Conversaciones(db_path, self.root / "datos" / "tasks.sqlite3")
        convs.guardar(
            "conv-objetivo-propio",
            "Proyecto de prueba",
            [{"role": "user", "content": "Ayúdame con este proyecto."}],
            modo="trabajo",
        )
        obj = {
            "id": "objetivo-sesion-1",
            "objetivo": "Corrige y verifica los errores del proyecto",
            "canal": "trabajo",
            "conversacion_id": "conv-objetivo-propio",
            "proyecto_id": None,
        }

        server._objetivo_publicar_en_conversacion(
            SimpleNamespace(convs=convs), obj, "Objetivo iniciado.",
            usuario_inicial=obj["objetivo"],
        )

        # Otra instancia representa a Matick después de reiniciarse.
        restaurada = Conversaciones(db_path, self.root / "datos" / "tasks.sqlite3").obtener("conv-objetivo-propio")
        self.assertIsNotNone(restaurada)
        self.assertEqual(restaurada["modo"], "trabajo")
        self.assertEqual(
            [(m["role"], m["content"]) for m in restaurada["mensajes"]],
            [
                ("user", "Ayúdame con este proyecto."),
                ("user", "Corrige y verifica los errores del proyecto"),
                ("assistant", "Objetivo iniciado."),
            ],
        )
        self.assertEqual(obj["conversacion_id"], "conv-objetivo-propio")

        convs.guardar(
            "conv-objetivo-sin-duplicado",
            "Objetivo ya escrito",
            [{"role": "user", "content": obj["objetivo"]}],
            modo="chat",
        )
        repetido = {**obj, "conversacion_id": "conv-objetivo-sin-duplicado", "canal": "chat"}
        server._objetivo_publicar_en_conversacion(
            SimpleNamespace(convs=convs), repetido, "Objetivo iniciado.",
            usuario_inicial=obj["objetivo"],
        )
        sesion_repetida = convs.obtener("conv-objetivo-sin-duplicado")
        self.assertEqual(
            [m["role"] for m in sesion_repetida["mensajes"]],
            ["user", "assistant"],
        )
        self.assertEqual(sesion_repetida["modo"], "chat")

    def test_continuo_never_gives_up_on_blocked_or_no_tools_and_forces_verification(self) -> None:
        from types import SimpleNamespace

        p1, p2, p3 = self._patch_paths()
        with p1, p2, p3,                 patch.object(server, "_objetivo_rag_actualizar"),                 patch.object(server, "_objetivo_rag_limpiar") as limpiar_rag,                 patch.object(server, "_objetivo_notificar_mascota") as avisar_pet,                 patch.object(server, "_bitacora_agregar"),                 patch.object(server.envivo, "registrar"):
            fake_srv = SimpleNamespace(rags=None, convs=None)
            obj = server._objetivo_fijar(
                fake_srv, "local/test", {}, "sys", "Compila y prueba todo el proyecto",
                datos={"continuo": True, "canal": "chat", "notificar_mascota": True},
            )
            # 1) Rechaza BLOQUEADO y fuerza a seguir
            e1 = server._objetivo_registrar_ciclo(fake_srv, obj, {
                "content": "ESTADO: BLOQUEADO — hazlo tú",
                "herramientas_usadas": [],
            })
            self.assertEqual(e1, "SIGUE")
            self.assertEqual(obj["estado"], "trabajando")
            self.assertEqual(obj["bloqueos_rechazados"], 1)

            # 2) Con perfil «completo» (umbral de 8 ciclos sin herramientas), 5 ciclos sin herramientas NO pausan en
            #    modo continuo. Desde 2026-11 los perfiles corto/equilibrado SÍ pausan antes (2/4 ciclos) a propósito,
            #    para no gastar recursos en vueltas sin acción; Hermes se desactiva aquí para no cambiar de motor.
            obj["perfil_objetivo"] = "completo"
            with patch.object(server.hermes_puente, "instalado", return_value=False):
                for _ in range(5):
                    ei = server._objetivo_registrar_ciclo(fake_srv, obj, {
                        "content": "Voy a planearlo... ESTADO: SIGUE — planear",
                        "herramientas_usadas": [],
                    })
                    self.assertEqual(ei, "SIGUE")
                    self.assertEqual(obj["estado"], "trabajando")

            # 3) CUMPLIDO con herramienta exige primero ciclo de verificación independiente
            e_pre = server._objetivo_registrar_ciclo(fake_srv, obj, {
                "content": "Ya lo compilé. ESTADO: CUMPLIDO — compiló bien",
                "herramientas_usadas": ["matick_code"],
            })
            self.assertEqual(e_pre, "SIGUE")
            self.assertTrue(obj.get("por_verificar"))
            self.assertEqual(obj["estado"], "trabajando")

            # 4) Segundo ciclo con verificación real sí completa y avisa a Mini Clare
            e_fin = server._objetivo_registrar_ciclo(fake_srv, obj, {
                "content": "Corrí pruebas y pasaron 10/10. ESTADO: CUMPLIDO — 10/10 pruebas OK",
                "herramientas_usadas": ["codigo_probar"],
            })
            self.assertEqual(e_fin, "CUMPLIDO")
            self.assertEqual(obj["estado"], "cumplido")
            limpiar_rag.assert_called_once()
            self.assertTrue(any(c.kwargs.get("hablar") is True for c in avisar_pet.call_args_list))

    def test_resolver_motor_updates_empty_model_and_supports_external_apis(self) -> None:
        from types import SimpleNamespace

        p1, p2, p3 = self._patch_paths()
        with p1, p2, p3:
            # Modelo local cargado actualiza obj["model"] que venía vacío
            fake_local = SimpleNamespace(
                models=lambda: [{"key": "local/v5", "name": "Matick v5", "loaded_instances": [{"config": {"context_length": 32768}}]}],
            )
            srv_local = SimpleNamespace(local=fake_local, freellmapi=None, provider=None)
            obj_local = {"model": "", "motor": "auto", "canal": "trabajo", "metadata": {}}
            m_ef, clave, nombre = server._objetivo_resolver_motor(srv_local, obj_local)
            self.assertEqual(m_ef, "local")
            self.assertEqual(clave, "local/v5")
            self.assertEqual(obj_local["model"], "local/v5")

            # Motor provider externo funciona sin modelo local cargado
            class FakeProvider:
                base_url = "https://api.ejemplo.test/v1"
                model = "modelo-remoto"
                def respond(self, messages, params=None, turn_context=""):
                    return {"content": "Avance remoto. ESTADO: SIGUE — siguiente paso"}

            srv_ext = SimpleNamespace(local=SimpleNamespace(models=lambda: []), freellmapi=None, provider=FakeProvider())
            # Un Objetivo de TRABAJO ya no corre con una API de solo texto (no puede tocar archivos ni verificar); uno de
            # investigación sí. Antes la prueba no indicaba el tipo y caía en «trabajo».
            obj_ext = {"id": "o1", "objetivo": "Investigar API", "tipo": "investigacion", "model": "", "motor": "provider",
                       "canal": "api", "metadata": {}, "params": {}}
            m_ef2, clave2, _ = server._objetivo_resolver_motor(srv_ext, obj_ext)
            self.assertEqual(m_ef2, "provider")
            self.assertEqual(clave2, "modelo-remoto")
            res_ext = server._objetivo_ejecutar_ciclo_motor(srv_ext, obj_ext, "Paso 1", m_ef2, clave2)
            self.assertIn("Avance remoto", res_ext["content"])
            # Una API de solo texto no ejecuta herramientas: no debe contar como tal (la regla de pausa por ciclos sin
            # herramientas depende de esto). OpenJarvis, Gemini, FreeLLMAPI y provider devuelven [] por igual.
            self.assertEqual(res_ext["herramientas_usadas"], [])
            self.assertEqual(res_ext["motor"], "provider")

    def test_bucle_continuo_recovers_from_errors_and_publishes_to_chat_and_externos(self) -> None:
        from types import SimpleNamespace
        from matick_cloud.conversaciones import Conversaciones

        p1, p2, p3 = self._patch_paths()
        convs = Conversaciones(self.root / "datos" / "convs.sqlite3", self.root / "datos" / "tasks.sqlite3")
        llamadas = {"n": 0}

        def fake_exec(_srv, _obj, _pedido, _m, _mod):
            llamadas["n"] += 1
            if llamadas["n"] == 1:
                raise RuntimeError("timeout temporal de prueba")
            if llamadas["n"] == 2:
                return {"content": "Apliqué los cambios. ESTADO: CUMPLIDO — compiló", "herramientas_usadas": ["matick_code"]}
            return {"content": "Verifiqué archivo y tests OK. ESTADO: CUMPLIDO — verificado", "herramientas_usadas": ["codigo_probar"]}

        with p1, p2, p3,                 patch.object(server, "_objetivo_resolver_motor", return_value=("local", "local/v5", "Matick v5")),                 patch.object(server, "_objetivo_ejecutar_ciclo_motor", side_effect=fake_exec),                 patch.object(server, "_objetivo_rag_actualizar"),                 patch.object(server, "_objetivo_rag_limpiar"),                 patch.object(server, "_objetivo_notificar_mascota"),                 patch.object(server, "_bitacora_agregar"),                 patch.object(server, "_pens_hilo"),                 patch.object(server, "_pens_detalle"),                 patch.object(server.time, "sleep", lambda _s: None),                 patch.object(server.envivo, "registrar"),                 patch.object(server.envivo, "respuesta_final"),                 patch.object(server.envivo, "escuchar") as escuchar_mock,                 patch.object(server.envivo, "dejar_de_escuchar"):
            fake_srv = SimpleNamespace(convs=convs, rags=None, local=SimpleNamespace(models=lambda: []))
            obj = server._objetivo_fijar(
                fake_srv, "local/v5", {}, "sys", "Arregla todo sin parar",
                datos={"continuo": True, "canal": "chat", "conversacion_id": "conv-obj-1"},
            )
            server._objetivo_bucle(fake_srv)
            final_obj = server._objetivo_leer()
            self.assertEqual(final_obj["estado"], "cumplido")
            self.assertEqual(llamadas["n"], 3)  # 1 error recuperado + 1 avance + 1 verificación real
            self.assertTrue(escuchar_mock.called)
            # Verifica que se registró el origen para Mascota / API (es_externo == True)
            origen_usado = escuchar_mock.call_args.args[1]
            self.assertTrue(server.envivo.es_externo(origen_usado))
            self.assertIn("Objetivo", origen_usado)
            # Verifica que los ciclos se publicaron en la conversación del chat
            conv_guardada = convs.obtener("conv-obj-1")
            self.assertIsNotNone(conv_guardada)
            self.assertGreaterEqual(len(conv_guardada["mensajes"]), 3)  # user + 2 ciclos assistant

    def test_openai_proxy_and_chat_commands_work_universally(self) -> None:
        from http import HTTPStatus
        from types import SimpleNamespace
        from unittest.mock import Mock

        p1, p2, p3 = self._patch_paths()
        with p1, p2, p3,                 patch.object(server, "_objetivo_rag_actualizar"),                 patch.object(server, "_objetivo_arrancar"),                 patch.object(server.envivo, "registrar"),                 patch.object(server.envivo, "respuesta_final"):
            # Comando /objetivo estado y /objetivo detener en Chat normal (work_mode=False)
            respuestas = []
            handler = SimpleNamespace(
                headers={},
                server=SimpleNamespace(
                    freellmapi=SimpleNamespace(settings=lambda: {"active": False}),
                    use_local=True,
                    files=SimpleNamespace(pausar_por=lambda _s: None),
                    visual=SimpleNamespace(pausar_por=lambda _s: None),
                    local=SimpleNamespace(models=lambda: []),
                    rags=None,
                    convs=None,
                ),
                _respond=lambda st, payload: respuestas.append((st, payload)),
            )
            server._objetivo_fijar(handler.server, "local/v5", {}, "sys", "Tarea larga en PC", datos={"canal": "chat"})
            server.MatickHandler._chat(handler, {
                "messages": [{"role": "user", "content": "/objetivo estado"}],
                "work_mode": False,
            }, "matick-studio-lm")
            self.assertEqual(respuestas[-1][0], HTTPStatus.OK)
            self.assertIn("Tarea larga en PC", respuestas[-1][1]["content"])

            server.MatickHandler._chat(handler, {
                "messages": [{"role": "user", "content": "/objetivo nota prioriza los tests"}],
                "work_mode": False,
            }, "matick-studio-lm")
            self.assertEqual(respuestas[-1][0], HTTPStatus.OK)
            self.assertIn("prioriza los tests", server._objetivo_leer()["indicaciones"][-1])

            server.MatickHandler._chat(handler, {
                "messages": [{"role": "user", "content": "/objetivo detener"}],
                "work_mode": False,
            }, "matick-studio-lm")
            self.assertEqual(respuestas[-1][0], HTTPStatus.OK)
            self.assertEqual(server._objetivo_leer()["estado"], "detenido")

            # _openai_chat con model local/ SIN tools y matick_objetivo=True enruta a _chat_entrada (herramientas de Matick)
            class _FakeOaiHandler:
                def __init__(self):
                    self.headers = {"X-Matick-Objetivo": "1"}
                    self.server = SimpleNamespace(model_state=SimpleNamespace(get=lambda: {"model": "local/v5", "generation": {}}))
                    self._proxy_openai_local = Mock()
                    self.respuestas = []
                    self._chat_entrada = Mock(side_effect=lambda pedido, actor, **kw: self._respond(HTTPStatus.OK, {"content": "ok"}))
                def _respond(self, st, payload):
                    self.respuestas.append((st, payload))
            oai_handler = _FakeOaiHandler()
            server.MatickHandler._openai_chat(oai_handler, {
                "model": "local/v5",
                "messages": [{"role": "user", "content": "Optimiza mi proyecto hasta que pase todo"}],
                "matick_objetivo": True,
            }, "api-local")
            oai_handler._proxy_openai_local.assert_not_called()
            oai_handler._chat_entrada.assert_called_once()
            pedido_enviado = oai_handler._chat_entrada.call_args.args[0]
            self.assertTrue(pedido_enviado["objetivo"])
            self.assertTrue(pedido_enviado["work_mode"])
            self.assertEqual(oai_handler.respuestas[-1][0], HTTPStatus.OK)

            # _openai_chat CON tools (como DeepSeek Harness / Cline) + X-Matick-Objetivo sigue yendo a _proxy_openai_local
            oai_tools = _FakeOaiHandler()
            server.MatickHandler._openai_chat(oai_tools, {
                "model": "local/v5",
                "messages": [{"role": "user", "content": "Arregla el repo"}],
                "tools": [{"type": "function", "function": {"name": "leer"}}],
            }, "api-local")
            oai_tools._proxy_openai_local.assert_called_once()


    def test_voz_mascota_y_titulo_objetivo_no_leen_simbolos_decorativos(self) -> None:
        from matick_cloud import api_externa, voz_neural

        prompt_con_igual = (
            "=" * 80 + "\n"
            "# ARQUITECTURA DE INTELIGENCIA SUPERIOR MASIVA (AISM-Ω)\n"
            "## SISTEMA OPERATIVO\n"
            + "=" * 80 + "\n"
            "├───────┼───────┤\n"
            "---\n"
            "___\n"
            "2 + 2 = 4\n"
            "clave=valor"
        )
        titulo = server._objetivo_titulo_visible(prompt_con_igual)
        self.assertEqual(titulo, "ARQUITECTURA DE INTELIGENCIA SUPERIOR MASIVA (AISM-Ω)")
        self.assertNotIn("=", titulo)

        hablado = voz_neural.para_voz("Terminé y verifiqué tu objetivo: " + prompt_con_igual)
        self.assertNotIn("=", hablado)
        self.assertNotIn("igual a igual a", hablado.lower())
        self.assertIn("ARQUITECTURA DE INTELIGENCIA SUPERIOR MASIVA", hablado)
        self.assertIn("2 + 2 igual a 4", hablado)

        globo, _ = api_externa.texto_para_mascota("Terminé tu objetivo: " + prompt_con_igual)
        self.assertNotIn("==", globo)
        self.assertIn("ARQUITECTURA DE INTELIGENCIA SUPERIOR MASIVA", globo)

    def test_filtro_trivial_historial_y_params_rapidos_objetivo(self) -> None:
        for trivial in ("Hola", "sii", "ok", "gracias", "buenos días", ""):
            self.assertFalse(server._es_objetivo_valido_texto(trivial), trivial)
        for valido in ("Arregla app.js", "Revisa los logs del servidor"):
            self.assertTrue(server._es_objetivo_valido_texto(valido), valido)

        hist_real = [
            {"role": "user", "content": "Revisa app.js y corrige el botón"},
            {"role": "assistant", "content": "¿Lo aplico ahora?"},
        ]
        self.assertEqual(
            server._objetivo_resolver_texto_desde_historial("sii", [*hist_real, {"role": "user", "content": "sii"}]),
            "Revisa app.js y corrige el botón",
        )
        self.assertEqual(
            server._objetivo_resolver_texto_desde_historial("dale", [*hist_real, {"role": "user", "content": "dale"}]),
            "Revisa app.js y corrige el botón",
        )
        hist_saludo = [
            {"role": "user", "content": "Hola"},
            {"role": "assistant", "content": "Saludos rápidos, ¿en qué andamos hoy?"},
            {"role": "user", "content": "sii"},
        ]
        self.assertEqual(server._objetivo_resolver_texto_desde_historial("sii", hist_saludo), "")

        p_high = server._objetivo_params_rapidos({"reasoning": "high", "max_output_tokens": 8192, "temperature": 0.9})
        self.assertEqual(p_high["reasoning"], "low")
        self.assertLessEqual(p_high["max_output_tokens"], 2048)
        self.assertLessEqual(p_high["temperature"], 0.4)
        p_off = server._objetivo_params_rapidos({"reasoning": "off", "max_output_tokens": 512, "temperature": 0.2})
        self.assertEqual(p_off["reasoning"], "off")
        self.assertEqual(p_off["max_output_tokens"], 512)

    def test_objetivo_termina_en_un_ciclo_con_lectura_o_web_y_exige_verif_en_escritura(self) -> None:
        from types import SimpleNamespace

        p1, p2, p3 = self._patch_paths()
        with p1, p2, p3, \
                patch.object(server, "_objetivo_rag_actualizar"), \
                patch.object(server, "_objetivo_rag_limpiar"), \
                patch.object(server, "_objetivo_notificar_mascota"), \
                patch.object(server, "_bitacora_agregar"), \
                patch.object(server.envivo, "registrar"):
            fake_srv = SimpleNamespace(rags=None, convs=None)
            for tool_ok in ("leer_archivo", "web_buscar"):
                obj = server._objetivo_fijar(
                    fake_srv, "local/test", {}, "sys", "Consulta rápida con " + tool_ok,
                    datos={"continuo": False, "canal": "chat", "notificar_mascota": False},
                    reemplazar=True,
                )
                est = server._objetivo_registrar_ciclo(fake_srv, obj, {
                    "content": "Listo. ESTADO: CUMPLIDO — verificado",
                    "herramientas_usadas": [tool_ok],
                })
                self.assertEqual(est, "CUMPLIDO")
                self.assertEqual(obj["estado"], "cumplido")

            obj_w = server._objetivo_fijar(
                fake_srv, "local/test", {}, "sys", "Edita código",
                datos={"continuo": False, "canal": "trabajo", "notificar_mascota": False},
                reemplazar=True,
            )
            est_w = server._objetivo_registrar_ciclo(fake_srv, obj_w, {
                "content": "Editado. ESTADO: CUMPLIDO — editado",
                "herramientas_usadas": ["matick_code"],
            })
            self.assertEqual(est_w, "SIGUE")
            self.assertTrue(obj_w.get("por_verificar"))

    def test_dram_nvme_tuner_sqlite_y_hf_descargas_paralelas(self) -> None:
        from matick_cloud import gpu_ram_tuner, hf_descargas

        self.assertGreaterEqual(hf_descargas.HILOS_DESCARGA, 4)
        self.assertGreaterEqual(hf_descargas.BUFFER_NVME, 8 * 1024 * 1024)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            env = gpu_ram_tuner.configurar_cache_dram_nvme(base, {})
            self.assertTrue(env.get("CUDA_CACHE_PATH"))
            self.assertTrue(env.get("OV_CACHE_DIR"))

            con = sqlite3.connect(base / "prueba_dram.sqlite3")
            try:
                gpu_ram_tuner.optimizar_sqlite_dram(con, mmap_bytes=67_108_864, cache_kib=16_384)
                jm = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                ts = int(con.execute("PRAGMA temp_store").fetchone()[0])
                mm = int(con.execute("PRAGMA mmap_size").fetchone()[0])
                self.assertEqual(jm, "wal")
                self.assertEqual(ts, 2)
                self.assertGreater(mm, 0)
            finally:
                con.close()

            f_pre = base / "peso_demo.bin"
            f_pre.write_bytes(b"MatickDRAM" * 2048)
            self.assertTrue(gpu_ram_tuner.precalentar_archivo_dram(f_pre, max_bytes=1024 * 1024, async_bg=False))

            bench = gpu_ram_tuner.medir_velocidad_nvme_dram(base, tamano_mb=16, hilos=4)
            self.assertIn("escritura_mb_s", bench)
            self.assertIn("lectura_mb_s", bench)
            self.assertGreater(float(bench.get("escritura_mb_s") or 0), 0)
            self.assertGreater(float(bench.get("lectura_mb_s") or 0), 0)


if __name__ == "__main__":
    unittest.main()
