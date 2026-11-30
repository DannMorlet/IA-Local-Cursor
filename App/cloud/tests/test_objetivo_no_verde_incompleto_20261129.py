"""Regresiones para que Objetivos no se marquen cumplidos con pasos pendientes."""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
CLOUD_ROOT = (
    TEST_DIR.parent
    if (TEST_DIR.parent / "matick_cloud").is_dir()
    else TEST_DIR.parent / "App" / "cloud"
)
sys.path.insert(0, str(CLOUD_ROOT))
from matick_cloud import server


class ObjetivoNoVerdeIncompleto(unittest.TestCase):
    def setUp(self):
        self.plan_previo = [dict(p) for p in server._PLAN_ACTUAL]
        server._PLAN_ACTUAL[:] = []
        with server._OBJETIVO_CANCEL_LOCK:
            self.eventos_previos = dict(server._OBJETIVO_CANCEL_EVENTOS)
            server._OBJETIVO_CANCEL_EVENTOS.clear()

    def tearDown(self):
        server._PLAN_ACTUAL[:] = self.plan_previo
        with server._OBJETIVO_CANCEL_LOCK:
            server._OBJETIVO_CANCEL_EVENTOS.clear()
            server._OBJETIVO_CANCEL_EVENTOS.update(self.eventos_previos)

    def objetivo(self):
        return {
            "id": "audit-objetivo",
            "objetivo": "Completar los cuatro pasos solicitados",
            "estado": "trabajando",
            "ciclo": 0,
            "avance": [],
            "hitos_rag": [],
            "mensajes_contexto": [],
            "tokens_total": 0,
            "tokens_desde_compactar": 0,
            "usadas_total": [],
            "sin_herramientas": 0,
            "perfil_objetivo": "corto",
            "continuo": False,
            "notificar_mascota": False,
            "inicio_ts": time.time(),
            "max_ciclos": 8,
        }

    def registrar(self, obj, pasos):
        resultado = {
            "content": "Revisé el archivo. ESTADO: CUMPLIDO — comprobación realizada.",
            "herramientas_usadas": ["leer_archivo"],
            "plan_tareas": pasos,
        }
        with (
            patch.object(server, "_objetivo_guardar"),
            patch.object(server, "_bitacora_agregar"),
            patch.object(server, "_objetivo_rag_limpiar"),
            patch.object(server, "_objetivo_notificar_mascota"),
            patch.object(server, "_objetivo_publicar_en_conversacion"),
            patch.object(server.muse_bridge, "publicar_aviso"),
            patch.object(server.envivo, "registrar"),
        ):
            return server._objetivo_registrar_ciclo(None, obj, resultado)

    def test_tres_de_cuatro_pasos_no_pone_el_objetivo_en_verde(self):
        pasos = [
            {"texto": "Paso uno", "estado": "hecho"},
            {"texto": "Paso dos", "estado": "hecho"},
            {"texto": "Paso tres", "estado": "hecho"},
            {"texto": "Paso cuatro", "estado": "pendiente"},
        ]
        obj = self.objetivo()

        resultado = self.registrar(obj, pasos)

        self.assertEqual(resultado, "SIGUE")
        self.assertEqual(obj["estado"], "trabajando")
        self.assertTrue(obj["por_verificar"])
        self.assertTrue(any("plan sigue en 3/4 pasos" in x for x in obj["avance"]))

    def test_plan_completo_con_comprobacion_real_si_puede_cumplir(self):
        pasos = [
            {"texto": "Paso uno", "estado": "hecho"},
            {"texto": "Paso dos", "estado": "hecho"},
        ]
        obj = self.objetivo()

        resultado = self.registrar(obj, pasos)

        self.assertEqual(resultado, "CUMPLIDO")
        self.assertEqual(obj["estado"], "cumplido")

    def test_motor_local_anexa_el_plan_del_turno_al_resultado(self):
        pasos = [
            {"texto": "Paso uno", "estado": "hecho"},
            {"texto": "Paso dos", "estado": "pendiente"},
        ]
        server._PLAN_ACTUAL[:] = pasos
        obj = {
            "mensajes_contexto": [], "params": {}, "perfil_objetivo": "corto",
            "system_prompt": "", "conversacion_id": "conv-objetivo", "id": "objetivo-1",
        }
        respuesta = {"content": "ESTADO: SIGUE", "herramientas_usadas": ["leer_archivo"]}
        with (
            patch.object(server, "_objetivo_system_prompt", return_value="sistema"),
            patch.object(server, "_objetivo_contexto", return_value="contexto"),
            patch.object(server, "_objetivo_params_rapidos", return_value={}),
            patch.object(server, "_run_work_turn", return_value=respuesta),
        ):
            resultado = server._objetivo_ejecutar_ciclo_motor(object(), obj, "sigue", "local", "local/model")

        self.assertEqual(resultado["plan_tareas"], pasos)

    def test_rechazar_cumplido_con_herramienta_sin_verificador_conserva_pedido_de_verificacion(self):
        obj = self.objetivo()
        resultado = {
            "content": "ESTADO: CUMPLIDO — revisé algo.",
            "herramientas_usadas": ["archivo_escribir"],
        }
        with (
            patch.object(server, "_objetivo_guardar"),
            patch.object(server, "_bitacora_agregar"),
            patch.object(server, "_objetivo_notificar_mascota"),
            patch.object(server, "_objetivo_publicar_en_conversacion"),
            patch.object(server.envivo, "registrar"),
        ):
            estado = server._objetivo_registrar_ciclo(None, obj, resultado)

        self.assertEqual(estado, "SIGUE")
        self.assertTrue(obj["por_verificar"])

    def test_detener_objetivo_se_propaga_al_ciclo_local_en_limite_seguro(self):
        obj = {
            "mensajes_contexto": [], "params": {}, "perfil_objetivo": "corto",
            "system_prompt": "", "conversacion_id": "conv-objetivo", "id": "objetivo-cancel",
        }
        respuesta = {"content": "ESTADO: SIGUE", "herramientas_usadas": []}

        def ciclo(*_args, **_kwargs):
            self.assertFalse(server._control_parado())
            server._objetivo_cancelar_en_curso("objetivo-cancel")
            self.assertTrue(server._control_parado())
            return respuesta

        with (
            patch.object(server, "_objetivo_system_prompt", return_value="sistema"),
            patch.object(server, "_objetivo_contexto", return_value="contexto"),
            patch.object(server, "_objetivo_params_rapidos", return_value={}),
            patch.object(server, "_archivo_parar", return_value=Path("__PARAR_NO_EXISTE__")),
            patch.object(server, "_run_work_turn", side_effect=ciclo),
        ):
            resultado = server._objetivo_ejecutar_ciclo_motor(object(), obj, "sigue", "local", "local/model")

        self.assertEqual(resultado, respuesta)
        self.assertNotIn("objetivo-cancel", server._OBJETIVO_CANCEL_EVENTOS)

    def test_accion_detener_senaliza_el_objetivo_activo(self):
        obj = self.objetivo()
        evento = threading.Event()
        with server._OBJETIVO_CANCEL_LOCK:
            server._OBJETIVO_CANCEL_EVENTOS[obj["id"]] = evento

        def guardar_antes_de_cancelar(_obj):
            self.assertFalse(evento.is_set())

        with (
            patch.object(server, "_objetivo_leer", return_value=obj),
            patch.object(server, "_objetivo_guardar", side_effect=guardar_antes_de_cancelar),
            patch.object(server, "_objetivo_publico", return_value={}),
            patch.object(server.envivo, "registrar"),
        ):
            server._objetivo_accion(None, "detener")

        self.assertTrue(evento.is_set())


if __name__ == "__main__":
    unittest.main()
