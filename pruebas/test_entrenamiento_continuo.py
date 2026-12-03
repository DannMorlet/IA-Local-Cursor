"""Smoke de entrenamiento real aislado (no escribe junto al modelo base)."""
import json
import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from motor.gguf import cargar_tensores_gguf
from motor.entrenamiento_continuo import (
    _dividir_por_pregunta, _dividir_validacion_calidad, _hash_pares,
    _objetivo_cumplido, _pares_aprobados, _normalizar_pregunta,
    _estimar_bytes_features, _presupuesto_cache_features,
    _crear_snapshot_dataset, _leer_snapshot_dataset, _dataset_del_trabajo,
    _politica_ciclos,
)
from motor.evaluacion_calidad import cargar_criterios, f1_palabras


class EvaluacionCalidadTest(unittest.TestCase):
    def test_f1_normaliza_acentos_y_distingue_respuesta_vacia(self):
        self.assertEqual(f1_palabras("Ciudad de México", "ciudad de mexico"), 1.0)
        self.assertEqual(f1_palabras("No sé", "Ciudad de México"), 0.0)
        self.assertGreater(f1_palabras("La ciudad de México", "Ciudad de México"), 0.7)

    def test_umbral_fecha_version_y_huella_del_banco_coinciden(self):
        politica, casos, politica_sha, benchmark_sha = cargar_criterios()
        self.assertLess(politica["created"], "2026-12-03T23:59:59-06:00")
        self.assertEqual(politica["benchmark_sha256"].casefold(), benchmark_sha.casefold())
        self.assertEqual(politica["version"], "tal-candidate-gate-v2")
        self.assertEqual(politica["benchmark_version"], "tal-sintetico-esmx-v1")
        self.assertGreaterEqual(politica["min_preguntas_holdout_usuario"], 4)
        self.assertEqual(len(casos), 12)
        self.assertEqual(len(politica_sha), 64)


class ParticionPorPreguntaTest(unittest.TestCase):
    def test_variantes_de_una_pregunta_quedan_en_un_solo_lado_y_son_reproducibles(self):
        pares = [
            ("¿Qué onda?", "A"), (" QUÉ ONDA! ", "A"),
            ("¿Cómo te llamas?", "B"), ("CÓMO TE LLAMAS.", "B"),
            ("¿Cuál es tu nombre?", "C"), ("¿Dónde vives?", "D"),
            ("¿Qué puedes hacer?", "E"), ("¿Quién te creó?", "F"),
        ]
        train, valid, grupos = _dividir_por_pregunta(pares)
        normal_train = {_normalizar_pregunta(q) for q, _ in train}
        normal_valid = {_normalizar_pregunta(q) for q, _ in valid}
        self.assertEqual(grupos, 6)
        self.assertFalse(normal_train & normal_valid)
        self.assertEqual((train, valid), _dividir_por_pregunta(pares)[:2])
        self.assertGreaterEqual(len(valid), 2)

    def test_lecciones_confirmadas_prevalecen_y_preguntas_con_respuestas_en_conflicto_se_omiten(self):
        sha = hashlib.sha256(b"modelo").hexdigest()
        corpus = [
            {"pregunta": "¿Nombre?", "respuesta": "Nombre base"},
            {"pregunta": "¿Tienes mascota?", "respuesta": "Sí"},
            {"pregunta": "¿Tienes mascota!", "respuesta": "No"},
            {"pregunta": "¿Color?", "respuesta": "Azul"},
            {"pregunta": "¿Comida?", "respuesta": "Mole"},
            {"pregunta": "¿Ciudad?", "respuesta": "México"},
        ]
        with tempfile.TemporaryDirectory(prefix="tal-datos-") as tmp:
            db = Path(tmp) / "lecciones.sqlite3"
            with closing(sqlite3.connect(db)) as con, con:
                con.execute("CREATE TABLE lecciones (sha TEXT, clave TEXT, pregunta TEXT, respuesta TEXT, prompt TEXT, adaptador BLOB)")
                con.execute("INSERT INTO lecciones VALUES(?,?,?,?,?,?)",
                            (sha, "nombre", "¿Nombre?", "Tal", "Pregunta: ¿Nombre?\nTal: ", b""))
            pares, resumen = _pares_aprobados({"tal.corpus_jsonl": json.dumps(corpus, ensure_ascii=False)}, sha, tmp)
        self.assertIn(("¿Nombre?", "Tal"), pares)
        self.assertNotIn(("¿Tienes mascota?", "Sí"), pares)
        self.assertEqual(resumen["preguntas_conflictivas_omitidas"], 1)
        self.assertEqual(resumen["lecciones_aprobadas"], 1)

    def test_holdout_de_generacion_es_determinista_y_separa_preguntas_completas(self):
        pares = [(f"Pregunta de calidad {i}", f"Respuesta {i}") for i in range(12)]
        pares.extend([("Pregunta de calidad 0!", "Respuesta 0")])
        perdida, calidad = _dividir_validacion_calidad(pares)
        llaves_perdida = {_normalizar_pregunta(q) for q, _ in perdida}
        llaves_calidad = {_normalizar_pregunta(q) for q, _ in calidad}
        self.assertFalse(llaves_perdida & llaves_calidad)
        self.assertGreaterEqual(len(calidad), 4)
        self.assertEqual((perdida, calidad), _dividir_validacion_calidad(pares))
        self.assertEqual(_hash_pares(pares), _hash_pares(list(reversed(pares))))
        self.assertNotEqual(_hash_pares(pares), _hash_pares(pares[:-1]))


class SnapshotDatasetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tal-snapshot-")
        self.addCleanup(self.tmp.cleanup)
        self.trabajo = Path(self.tmp.name) / "jobs" / ("ab" * 16)
        self.job_id = "ab" * 16
        self.modelo_sha = hashlib.sha256(b"modelo de prueba").hexdigest()
        self.pares = [(f"Pregunta {i}", f"Respuesta {i}") for i in range(6)]
        self.conteos = {
            "pares_corpus": 6,
            "lecciones_aprobadas": 0,
            "lecciones_ids": [],
            "preguntas_conflictivas_omitidas": 0,
        }

    def test_snapshot_restaura_los_mismos_ejemplos_con_huella_y_conteo(self):
        sha_archivo = _crear_snapshot_dataset(
            self.trabajo, self.job_id, self.modelo_sha, self.pares, self.conteos,
        )
        pares, conteos, dataset_sha, sha_archivo_leido = _leer_snapshot_dataset(
            self.trabajo, self.job_id, self.modelo_sha,
        )
        self.assertEqual(pares, self.pares)
        self.assertEqual(len(pares), 6)
        self.assertEqual(conteos, self.conteos)
        self.assertEqual(dataset_sha, _hash_pares(self.pares))
        self.assertEqual(sha_archivo_leido, sha_archivo)

    def test_snapshot_existente_no_se_reemplaza_por_un_conjunto_distinto(self):
        _crear_snapshot_dataset(self.trabajo, self.job_id, self.modelo_sha, self.pares, self.conteos)
        path = self.trabajo / "dataset.snapshot.json"
        original = path.read_bytes()
        with self.assertRaises(FileExistsError):
            _crear_snapshot_dataset(
                self.trabajo, self.job_id, self.modelo_sha,
                [("Pregunta nueva", "Respuesta nueva")] * 6, self.conteos,
            )
        self.assertEqual(path.read_bytes(), original)

    def test_snapshot_con_ejemplos_alterados_se_rechaza(self):
        _crear_snapshot_dataset(self.trabajo, self.job_id, self.modelo_sha, self.pares, self.conteos)
        path = self.trabajo / "dataset.snapshot.json"
        contenido = json.loads(path.read_text(encoding="utf-8"))
        contenido["pares"][0][1] = "Respuesta alterada"
        path.write_text(json.dumps(contenido, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "huella"):
            _leer_snapshot_dataset(self.trabajo, self.job_id, self.modelo_sha)

    def test_snapshot_de_otro_job_o_modelo_base_se_rechaza(self):
        _crear_snapshot_dataset(self.trabajo, self.job_id, self.modelo_sha, self.pares, self.conteos)
        with self.assertRaisesRegex(ValueError, "otra versión"):
            _leer_snapshot_dataset(self.trabajo, "cd" * 16, self.modelo_sha)
        otro_modelo = hashlib.sha256(b"otro modelo").hexdigest()
        with self.assertRaisesRegex(ValueError, "otra versión"):
            _leer_snapshot_dataset(self.trabajo, self.job_id, otro_modelo)

    def test_job_usa_snapshot_aunque_cambie_la_biblioteca_actual(self):
        from unittest.mock import patch

        snapshot_sha = _crear_snapshot_dataset(
            self.trabajo, self.job_id, self.modelo_sha, self.pares, self.conteos,
        )
        manifiesto = {
            "dataset_sha256": _hash_pares(self.pares),
            "dataset_snapshot_file": "dataset.snapshot.json",
            "dataset_snapshot_sha256": snapshot_sha,
            "lecciones_ids": [],
        }
        with patch("motor.entrenamiento_continuo._pares_aprobados",
                   side_effect=AssertionError("No debe consultar la biblioteca al reutilizar el snapshot.")):
            pares, conteos, dataset_sha, archivo_sha = _dataset_del_trabajo(
                self.trabajo, self.job_id, self.modelo_sha, self.tmp.name, {}, manifiesto,
            )
        self.assertEqual(pares, self.pares)
        self.assertEqual(conteos, self.conteos)
        self.assertEqual(dataset_sha, manifiesto["dataset_sha256"])
        self.assertEqual(archivo_sha, snapshot_sha)


class PoliticaCiclosTest(unittest.TestCase):
    def test_manifiesto_limita_cada_bloque_y_deja_que_el_tiempo_detenga_el_job(self):
        from unittest.mock import patch

        with patch.dict(os.environ, {"MATICK_TRAIN_MAX_SAMPLES": "64"}):
            politica = _politica_ciclos(150, 24 * 60 * 60)
        self.assertEqual(politica["algoritmo"], "bloques-aleatorios-con-reemplazo-v1")
        self.assertEqual(politica["muestras_por_bloque"], 64)
        self.assertEqual(politica["pasos_por_bloque"], [128, 128, 44])
        self.assertIsNone(politica["max_ciclos"])
        self.assertEqual(politica["detener_por"], "segundos_activos")
        self.assertEqual(politica["segundos_activos_maximos"], 86400)

    def test_reanudacion_conserva_bloques_aunque_cambie_el_ajuste_del_entorno(self):
        from unittest.mock import patch

        with patch.dict(os.environ, {"MATICK_TRAIN_MAX_SAMPLES": "64"}):
            anterior = {"politica_ciclos": _politica_ciclos(150, 3600)}
        with patch.dict(os.environ, {"MATICK_TRAIN_MAX_SAMPLES": "8"}):
            recuperada = _politica_ciclos(150, 3600, anterior)
        self.assertEqual(recuperada, anterior["politica_ciclos"])

    def test_rechaza_configuracion_de_ciclos_alterada(self):
        from unittest.mock import patch

        with patch.dict(os.environ, {"MATICK_TRAIN_MAX_SAMPLES": "64"}):
            anterior = {"politica_ciclos": _politica_ciclos(150, 3600)}
        anterior["politica_ciclos"]["pasos_por_bloque"][0] += 1
        with self.assertRaisesRegex(ValueError, "difiere"):
            _politica_ciclos(150, 3600, anterior)


class PresupuestoFeaturesTest(unittest.TestCase):
    def test_estimacion_cuenta_respuesta_utf8_e_indice_de_objetivo(self):
        # "á" ocupa dos bytes UTF-8; se agrega EOS y espacio para la estructura Python.
        estimado = _estimar_bytes_features([(b"prompt", "á")], hidden_size=2)
        self.assertEqual(estimado, 456)

    def test_cache_se_adapta_a_ram_libre_y_respeta_el_tope(self):
        mib = 1024 * 1024
        self.assertEqual(_presupuesto_cache_features(8 * 1024 * mib, 384), 384 * mib)
        self.assertEqual(_presupuesto_cache_features(1024 * mib, 384), int(1024 * mib * 0.10))
        self.assertEqual(_presupuesto_cache_features(0, 384), 0)

    def test_tamano_oculto_invalido_se_rechaza(self):
        with self.assertRaises(ValueError):
            _estimar_bytes_features([(b"p", b"r")], hidden_size=0)

    def test_limite_de_24_horas_antes_en_y_despues_del_umbral(self):
        dia = 24 * 60 * 60
        self.assertFalse(_objetivo_cumplido(dia - 0.001, dia))
        self.assertTrue(_objetivo_cumplido(dia, dia))
        self.assertTrue(_objetivo_cumplido(dia + 0.001, dia))


@unittest.skipUnless(os.environ.get("TAL_GGUF"), "Define TAL_GGUF para ejecutar un trabajo real aislado.")
class EntrenamientoContinuoReal(unittest.TestCase):
    def test_mismos_datos_y_semilla_reproducen_el_mismo_lote(self):
        import inspect
        import io
        import random
        import torch
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from motor import entrenamiento_continuo as ec

        gguf = Path(os.environ["TAL_GGUF"])
        base_sha = hashlib.sha256(gguf.read_bytes()).hexdigest()
        tmp_root = gguf.parent.parent / "data" / "tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        pares = [(f"Pregunta reproducible {i}", f"Respuesta reproducible {i}") for i in range(8)]
        conteos = {
            "pares_corpus": len(pares),
            "lecciones_aprobadas": 0,
            "lecciones_ids": [],
            "preguntas_conflictivas_omitidas": 0,
        }
        train_pairs = ec._dividir_por_pregunta(pares)[0]
        ids_por_indice = [
            hashlib.sha256(f"Pregunta: {q}\nTal: {a}".encode("utf-8")).hexdigest()
            for q, a in train_pairs
        ]
        id_trabajo = "ab" * 16
        secuencias = []
        semillas = []
        aleatorio_real = random.Random

        for repeticion in range(2):
            with self.subTest(repeticion=repeticion):
                with tempfile.TemporaryDirectory(prefix="tal-orden-repro-", dir=tmp_root) as tmp:
                    tmp = Path(tmp)
                    variables = {
                        "MATICK_TAL_GGUF": str(gguf),
                        "MATICK_DATA_DIR": str(tmp),
                        "MATICK_BITACORA": str(tmp / "bitacora-prueba.md"),
                        "MATICK_TRAIN_MAX_SAMPLES": "8",
                        "MATICK_FEATURE_CACHE_MB": "0",
                    }
                    indices = []

                    class RandomConRegistro(aleatorio_real):
                        def randrange(self, *args, **kwargs):
                            indice = super().randrange(*args, **kwargs)
                            if len(indices) < 4:
                                indices.append(indice)
                            return indice

                    with patch.dict(os.environ, variables):
                        salida = io.StringIO()
                        with patch.object(ec, "_iniciar_supervisor", return_value=None), \
                             patch.object(ec.uuid, "uuid4", return_value=SimpleNamespace(hex=id_trabajo)), \
                             redirect_stdout(salida):
                            ec.comando("iniciar", 5, "orden-reproducible")
                        inicio = json.loads(salida.getvalue().strip().splitlines()[-1])
                        self.assertEqual(inicio["id"], id_trabajo)
                        _, base = ec._config()
                        orden = ec._leer_orden(base, id_trabajo)

                        perdida_real = torch.nn.functional.cross_entropy

                        def inyectar_despues_del_lote(*args, **kwargs):
                            resultado = perdida_real(*args, **kwargs)
                            llamador = inspect.currentframe().f_back.f_code.co_name
                            if llamador != "loss_on":
                                return torch.full_like(resultado, float("nan"))
                            return resultado

                        with patch.object(ec, "_pares_aprobados", new=lambda *args: (pares, conteos)), \
                             patch.object(ec.random, "Random", new=RandomConRegistro), \
                             patch.object(torch.nn.functional, "cross_entropy", new=inyectar_despues_del_lote):
                            ec._entrenar(gguf, base, id_trabajo)

                        estado = ec._leer_estado(base, orden)
                        orden_final = ec._leer_orden(base, id_trabajo)
                        self.assertEqual(estado.get("estado"), "error", estado)
                        self.assertEqual(len(indices), 4, indices)
                        self.assertEqual(hashlib.sha256(gguf.read_bytes()).hexdigest(), base_sha)
                        semillas.append(orden_final.get("seed"))
                        secuencias.append([ids_por_indice[i] for i in indices])

        self.assertEqual(semillas[0], semillas[1])
        self.assertEqual(secuencias[0], secuencias[1])

    def test_perdida_nan_interrumpe_sin_checkpoint_ni_cambio_base(self):
        import inspect
        import io
        import torch
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from motor import entrenamiento_continuo as ec

        gguf = Path(os.environ["TAL_GGUF"])
        base_sha = hashlib.sha256(gguf.read_bytes()).hexdigest()
        tmp_root = gguf.parent.parent / "data" / "tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        pares = [(f"Pregunta sintética {i}", f"Respuesta sintética {i}") for i in range(8)]
        conteos = {
            "pares_corpus": len(pares),
            "lecciones_aprobadas": 0,
            "lecciones_ids": [],
            "preguntas_conflictivas_omitidas": 0,
        }
        escenarios = (
            ("pérdida", "pérdida dejó de ser finita"),
            ("gradiente", "gradiente dejó de ser finito"),
            ("pesos", "pesos dejaron de ser finitos"),
        )

        for escenario, error_esperado in escenarios:
            with self.subTest(escenario=escenario):
                with tempfile.TemporaryDirectory(prefix=f"tal-nan-{escenario}-", dir=tmp_root) as tmp:
                    tmp = Path(tmp)
                    variables = {
                        "MATICK_TAL_GGUF": str(gguf),
                        "MATICK_DATA_DIR": str(tmp),
                        "MATICK_BITACORA": str(tmp / "bitacora-prueba.md"),
                        "MATICK_TRAIN_MAX_SAMPLES": "8",
                        "MATICK_FEATURE_CACHE_MB": "0",
                    }
                    with patch.dict(os.environ, variables):
                        salida = io.StringIO()
                        with patch.object(ec, "_iniciar_supervisor", return_value=None), redirect_stdout(salida):
                            ec.comando("iniciar", 5, f"prueba-nan-{escenario}")
                        inicio = json.loads(salida.getvalue().strip().splitlines()[-1])
                        job_id = inicio["id"]
                        _, base = ec._config()
                        orden = ec._leer_orden(base, job_id)
                        trabajo = ec._job_dir(base, orden)
                        llamadas_inyectadas = []

                        if escenario == "pérdida":
                            perdida_real = torch.nn.functional.cross_entropy

                            def inyectar_nan_en_entrenamiento(*args, **kwargs):
                                resultado = perdida_real(*args, **kwargs)
                                llamador = inspect.currentframe().f_back.f_code.co_name
                                if llamador != "loss_on" and not llamadas_inyectadas:
                                    llamadas_inyectadas.append(llamador)
                                    return torch.full_like(resultado, float("nan"))
                                return resultado

                            inyeccion = patch.object(
                                torch.nn.functional, "cross_entropy", new=inyectar_nan_en_entrenamiento
                            )
                        elif escenario == "gradiente":
                            def inyectar_nan_en_gradiente(*args, **kwargs):
                                llamadas_inyectadas.append("clip_grad_norm_")
                                return torch.tensor(float("nan"))

                            inyeccion = patch.object(
                                torch.nn.utils, "clip_grad_norm_", new=inyectar_nan_en_gradiente
                            )
                        else:
                            paso_real = torch.optim.AdamW.step

                            def aplicar_y_corromper_peso(optimizer, *args, **kwargs):
                                resultado = paso_real(optimizer, *args, **kwargs)
                                with torch.no_grad():
                                    parametro = optimizer.param_groups[0]["params"][0]
                                    parametro.view(-1)[0] = float("nan")
                                llamadas_inyectadas.append("optimizer.step")
                                return resultado

                            inyeccion = patch.object(torch.optim.AdamW, "step", new=aplicar_y_corromper_peso)

                        with patch.object(
                            ec,
                            "_pares_aprobados",
                            new=lambda *args: (pares, conteos),
                        ), inyeccion:
                            ec._entrenar(gguf, base, job_id)

                        estado = ec._leer_estado(base, orden)
                        self.assertEqual(len(llamadas_inyectadas), 1)
                        self.assertEqual(estado.get("estado"), "error", estado)
                        self.assertIn(error_esperado, estado.get("error", ""))
                        self.assertEqual(estado.get("pasos"), 0, estado)
                        self.assertFalse((trabajo / "checkpoint.pt").exists())
                        self.assertFalse((trabajo / "checkpoint.prev.pt").exists())
                        self.assertFalse((trabajo / "Tal-estudio.gguf").exists())
                        self.assertEqual(hashlib.sha256(gguf.read_bytes()).hexdigest(), base_sha)

    def test_job_corto_checkpoint_reanudable_y_modelo_mejorado(self):
        gguf = Path(os.environ["TAL_GGUF"])
        with tempfile.TemporaryDirectory(prefix="tal-continuo-") as tmp:
            env = os.environ.copy()
            env["MATICK_TAL_GGUF"] = str(gguf)
            env["MATICK_DATA_DIR"] = tmp
            env["MATICK_BITACORA"] = str(Path(tmp) / "bitacora.md")
            env["MATICK_TRAIN_MAX_SAMPLES"] = "12"
            module = [sys.executable, "-X", "utf8", "-m", "motor.entrenamiento_continuo"]
            base_sha = hashlib.sha256(gguf.read_bytes()).hexdigest()

            def raw_call(*args):
                return subprocess.run([*module, *args], capture_output=True, text=True,
                                      encoding="utf-8", env=env, timeout=120)

            def call(*args):
                p = raw_call(*args)
                self.assertEqual(p.returncode, 0, p.stderr or p.stdout)
                return json.loads(p.stdout.strip().splitlines()[-1])

            start = call("iniciar", "--segundos", "5", "--idempotencia", "prueba-integracion-tal")
            job_id = start["id"]
            completo = False
            try:
                duplicate = call("iniciar", "--segundos", "5", "--idempotencia", "prueba-integracion-tal")
                self.assertEqual(start["id"], duplicate["id"])
                self.assertTrue(str(start["directorio"]).endswith(start["id"]))
                self.assertIn(start["estado"], {"iniciando", "ejecutando", "completado"})
                deadline = time.monotonic() + 100
                status = {}
                while time.monotonic() < deadline:
                    status = call("estado", "--id", job_id)
                    if status.get("pasos", 0) > 0:
                        break
                    time.sleep(.25)
                self.assertGreater(status.get("pasos", 0), 0, status)
                otro = raw_call("iniciar", "--segundos", "5", "--idempotencia", "segundo-trabajo")
                self.assertNotEqual(otro.returncode, 0, "Se admitió una segunda corrida mientras la primera seguía activa.")
                call("pausar", "--id", job_id)
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    status = call("estado", "--id", job_id)
                    if status.get("estado") == "pausado" and not status.get("worker_vivo") and not status.get("supervisor_vivo"):
                        break
                    time.sleep(.25)
                self.assertEqual(status.get("estado"), "pausado", status)
                checkpoint_pausa = torch_load(Path(status["checkpoint"]))
                pasos_pausa = checkpoint_pausa["pasos"]
                self.assertIn("random_state", checkpoint_pausa)
                self.assertIn("chunk_idx", checkpoint_pausa)
                self.assertIn("in_chunk", checkpoint_pausa)
                tiempo_guardado_en_pausa = float(status.get("tiempo_entrenado_s", 0))
                inicio_espera_pausada = time.monotonic()
                time.sleep(1.1)
                estado_pausado = call("estado", "--id", job_id)
                espera_pausada = time.monotonic() - inicio_espera_pausada
                self.assertEqual(estado_pausado.get("estado"), "pausado", estado_pausado)
                self.assertGreaterEqual(espera_pausada, 1.0)
                self.assertAlmostEqual(
                    float(estado_pausado.get("tiempo_entrenado_s", 0)),
                    tiempo_guardado_en_pausa,
                    delta=0.05,
                    msg="El reloj de entrenamiento avanzó durante la pausa.",
                )
                call("reanudar", "--id", job_id)
                deadline = time.monotonic() + 100
                while time.monotonic() < deadline:
                    status = call("estado", "--id", job_id)
                    if status.get("estado") in {"completado", "error"}:
                        break
                    time.sleep(.5)
                self.assertEqual(status.get("estado"), "completado", status)
                self.assertGreater(status.get("pasos", 0), pasos_pausa)
                self.assertGreater(status.get("pasos", 0), 0)
                self.assertGreaterEqual(status.get("tiempo_entrenado_s", 0), 5)
                d = Path(status["directorio"])
                checkpoint = torch_load(d / "checkpoint.pt")
                self.assertEqual(checkpoint["schema"], 2)
                self.assertGreater(checkpoint["pasos"], 0)
                self.assertEqual(checkpoint["id"], status["id"])
                self.assertTrue((d / "checkpoint.pt.sha256").is_file())
                manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["id"], status["id"])
                self.assertGreaterEqual(manifest["preguntas_validacion"], 2)
                self.assertGreaterEqual(manifest["preguntas_evaluacion_calidad"], 4)
                self.assertEqual(len(manifest["quality_holdout_sha256"]), 64)
                self.assertEqual(manifest["cache_caracteristicas"], "memoria")
                self.assertGreaterEqual(manifest["cache_estimado_bytes"], 0)
                self.assertGreaterEqual(manifest["preparacion_caracteristicas_s"], 0)
                report_path = d / "quality_report.json"
                self.assertTrue(report_path.is_file())
                report = json.loads(report_path.read_text(encoding="utf-8"))
                self.assertEqual(report["criterios_sha256"], manifest["quality_policy_sha256"])
                self.assertEqual(report["banco_sha256"], manifest["quality_benchmark_sha256"])
                self.assertEqual(report["holdout_usuario"]["sha256"], manifest["quality_holdout_sha256"])
                self.assertEqual(report["holdout_usuario"]["preguntas"], manifest["preguntas_evaluacion_calidad"])
                self.assertNotIn("pregunta", report["holdout_usuario"])
                self.assertNotIn("respuesta", report["holdout_usuario"])
                self.assertEqual(report["aprobado"], status["candidato_aprobado"])
                model = d / "Tal-estudio.gguf"
                if status.get("mejora_validacion"):
                    self.assertTrue(model.is_file(), "La mejora de validación no produjo un candidato guardado.")
                    meta, state = cargar_tensores_gguf(model, validar_arquitectura=True)
                    self.assertEqual(meta.get("general.architecture"), "tal")
                    self.assertIn("salida.weight", state)
                    self.assertEqual(status.get("candidato"), str(model))
                    self.assertEqual(status.get("modelo"), str(model) if report["aprobado"] else None)
                    anterior = report["f1_candidato"]
                    reevaluado = call("evaluar", "--id", job_id)
                    self.assertEqual(reevaluado["candidato_aprobado"], report["aprobado"])
                    self.assertAlmostEqual(reevaluado["calidad_f1_candidato"], anterior, places=6)
                    repetido = json.loads((d / "quality_report.json").read_text(encoding="utf-8"))
                    self.assertEqual(repetido["candidato_sha256"], report["candidato_sha256"])
                    self.assertEqual(repetido["holdout_usuario"], report["holdout_usuario"])
                else:
                    self.assertFalse(report["aprobado"])
                    self.assertIsNone(status.get("modelo"))
                call("estado", "--id", job_id)  # leer el estado no duplica hitos
                diary = (Path(tmp) / "bitacora.md").read_text(encoding="utf-8")
                self.assertEqual(diary.count(f"<!-- trabajo-tal:{job_id}-alta -->"), 1)
                self.assertEqual(diary.count(f"<!-- trabajo-tal:{job_id}-completado -->"), 1)
                self.assertEqual(len([line for line in diary.splitlines() if f"<!-- trabajo-tal:{job_id}-reanudar-" in line]), 1)
                self.assertEqual(len([line for line in diary.splitlines() if f"<!-- trabajo-tal:{job_id}-pausado-" in line]), 1)
                self.assertEqual(hashlib.sha256(gguf.read_bytes()).hexdigest(), base_sha)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    status = call("estado", "--id", job_id)
                    if not status.get("worker_vivo") and not status.get("supervisor_vivo"):
                        break
                    time.sleep(.1)
                self.assertFalse(status.get("worker_vivo") or status.get("supervisor_vivo"), status)
                completo = True
            finally:
                if not completo:
                    try:
                        call("cancelar", "--id", job_id)
                        limite = time.monotonic() + 30
                        while time.monotonic() < limite:
                            fin = call("estado", "--id", job_id)
                            if fin.get("estado") in {"completado", "error", "cancelado"} and not fin.get("worker_vivo") and not fin.get("supervisor_vivo"):
                                break
                            time.sleep(.2)
                    except Exception:
                        pass


def torch_load(path):
    import torch
    return torch.load(path, map_location="cpu", weights_only=True)


if __name__ == "__main__":
    unittest.main()
