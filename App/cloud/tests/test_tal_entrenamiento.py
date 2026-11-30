import base64
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from matick_cloud import tal_entrenamiento
from matick_cloud.server import _tal_chat_content, _tal_codigo_messages


class TalEntrenamientoTest(unittest.TestCase):
    def test_puede_generar_hasta_32000_preguntas_distintas(self):
        preguntas = list(tal_entrenamiento.preguntas_para(32_000))
        self.assertEqual(len(preguntas), 32_000)
        self.assertEqual(len(set(preguntas)), 32_000)
        self.assertEqual(preguntas[:len(tal_entrenamiento.PREGUNTAS)], list(tal_entrenamiento.PREGUNTAS))
        with self.assertRaises(ValueError):
            list(tal_entrenamiento.preguntas_para(32_001))

    def test_tal_acepta_imagen_png_local_y_rechaza_datos_invalidos(self):
        imagen = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
        contenido = _tal_chat_content("¿Qué aparece?", [imagen])
        self.assertEqual(contenido[0], {"type": "text", "text": "¿Qué aparece?"})
        self.assertEqual(contenido[1]["image_url"]["url"], imagen)
        with self.assertRaisesRegex(ValueError, "Solo se admiten imágenes PNG, JPEG o WebP"):
            _tal_chat_content("¿Qué aparece?", ["https://ejemplo.invalid/foto.png"])

    def test_tal_code_conserva_historial_y_adjunta_imagen_al_turno_actual(self):
        imagen = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
        historial = [
            {"role": "user", "content": "Revisa este cambio."},
            {"role": "assistant", "content": "Ya inspeccioné el archivo."},
        ]
        messages = _tal_codigo_messages("Corrije el error que se ve aqui.", historial, [imagen])
        self.assertEqual(messages[:2], historial)
        self.assertEqual(messages[-1]["content"][0]["text"], "Corrije el error que se ve aqui.")
        self.assertEqual(messages[-1]["content"][1]["image_url"]["url"], imagen)

    def test_prepara_respuestas_en_espanol_y_usa_emojis_solo_si_se_piden(self):
        saludo = tal_entrenamiento.PREGUNTAS[0]
        self.assertEqual(
            tal_entrenamiento.preparar_respuesta(saludo, "Respuesta del profesor"),
            tal_entrenamiento.RESPUESTAS_REVISADAS[saludo],
        )
        consulta_tecnica = "¿Qué diferencia hay entre CPU, GPU y NPU?"
        respuesta = tal_entrenamiento.preparar_respuesta(consulta_tecnica, "Respuesta 👋 del profesor")
        self.assertNotIn("👋", respuesta)
        self.assertIn("inferencia", respuesta)

    def test_evaluacion_ia_exige_mejora_y_puntua_la_respuesta_candidata_a_ciegas(self):
        muestras = [
            {"pregunta": f"Pregunta {i}", "base": "BASE", "candidato": "CANDIDATO"}
            for i in range(8)
        ]

        def evaluar_mejora(payload):
            candidato_es_a = "Respuesta A: CANDIDATO" in payload["pedido"]
            mejor, peor = (5, 4)
            a, b = (mejor, peor) if candidato_es_a else (peor, mejor)
            return json.dumps({
                "A": {criterio: a for criterio in tal_entrenamiento.CRITERIOS_CALIDAD},
                "B": {criterio: b for criterio in tal_entrenamiento.CRITERIOS_CALIDAD},
            })

        calidad = tal_entrenamiento.validar_mejora_calidad(muestras, evaluar_mejora)
        self.assertEqual(calidad["candidato_semantica"], 5)
        self.assertEqual(calidad["base_semantica"], 4)

        with self.assertRaisesRegex(ValueError, "no confirmó una mejora"):
            tal_entrenamiento.validar_mejora_calidad(
                muestras,
                lambda _payload: json.dumps({
                    letra: {criterio: 4 for criterio in tal_entrenamiento.CRITERIOS_CALIDAD}
                    for letra in ("A", "B")
                }),
            )

    def test_tal_interpreta_dictado_y_corrige_correo_sin_inventar_datos(self):
        dictado = "Interpreta «no me jala el botón de guardar» en una aplicación. ¿Qué revisarías antes de cambiar código?"
        respuesta = tal_entrenamiento.preparar_respuesta(dictado, "respuesta del profesor")
        self.assertIn("el botón no responde", respuesta)
        correo = "Redacta un correo con esta instrucción dictada: «dile al cliente que mañana no puedo entregar pero que el viernes queda». No agregues excusas."
        respuesta_correo = tal_entrenamiento.preparar_respuesta(correo, "respuesta del profesor")
        self.assertIn("mañana", respuesta_correo)
        self.assertIn("el viernes", respuesta_correo)
        self.assertNotIn("disculpa", respuesta_correo.lower())

    def test_entrena_en_segundo_plano_con_profesor_y_guarda_nuevo_checkpoint(self):
        with tempfile.TemporaryDirectory() as temporal:
            carpeta = Path(temporal)
            (carpeta / "tal_gpu_semilla.pt").write_bytes(b"seed")
            (carpeta / "tal_gpu_es_mx_v1.pt").write_bytes(b"spanish-base")
            (carpeta / "entrenar_destilacion.py").write_text("", encoding="utf-8")
            llamadas = []

            def fake_run(command, **kwargs):
                salida = Path(command[command.index("--salida") + 1])
                salida.write_bytes(b"new-checkpoint")
                salida.with_suffix(".json").write_text(json.dumps({
                    "dispositivo": "GPU de prueba",
                    "perdida_inicial": 5.2,
                    "perdida_final": 3.1,
                    "muestras_calidad": [
                        {"pregunta": f"Pregunta {i}", "base": "BASE", "candidato": "CANDIDATO"}
                        for i in range(8)
                    ],
                }), encoding="utf-8")
                return type("Resultado", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()

            revisadas = []
            publicadas = []

            def evaluar(payload):
                candidato_es_a = "Respuesta A: CANDIDATO" in payload["pedido"]
                mejor, peor = (5, 4)
                a, b = (mejor, peor) if candidato_es_a else (peor, mejor)
                return json.dumps({
                    "A": {criterio: a for criterio in tal_entrenamiento.CRITERIOS_CALIDAD},
                    "B": {criterio: b for criterio in tal_entrenamiento.CRITERIOS_CALIDAD},
                })

            with patch.object(tal_entrenamiento.subprocess, "run", side_effect=fake_run) as ejecutar:
                job = tal_entrenamiento.iniciar(
                    carpeta, Path(sys.executable), "local/modelo-profesor", "Modelo profesor",
                    lambda pregunta: llamadas.append(pregunta) or "Respuesta en español mexicano.",
                    cantidad=12,
                    revisar=lambda pregunta, respuesta: revisadas.append(pregunta) or "Revisada: " + respuesta,
                    evaluar_calidad=evaluar,
                    publicar=lambda candidato: publicadas.append(candidato) or "Tal quedó actualizada.",
                )
                limite = time.monotonic() + 5
                while time.monotonic() < limite:
                    job = tal_entrenamiento.estado(job["id"])
                    if job["estado"] != "ejecutando":
                        break
                    time.sleep(0.01)

            self.assertEqual(job["estado"], "completado", job)
            self.assertEqual(job["total"], 12)
            self.assertEqual(job["ejemplos"], 12)
            self.assertEqual(len(llamadas), 12)
            self.assertEqual(len(revisadas), 12)
            self.assertEqual(len(publicadas), 1)
            self.assertEqual(job["calidad"]["candidato_semantica"], 5)
            self.assertIn("Tal quedó actualizada.", job["respuesta"])
            self.assertEqual(job["informe"]["perdida_final"], 3.1)
            self.assertTrue(Path(job["modelo"]).is_file())
            command = ejecutar.call_args.args[0]
            self.assertIn(str(carpeta / "tal_gpu_es_mx_v1.pt"), command)
            self.assertIn(str(carpeta / "tal_gpu_semilla.pt"), command)
            datos = next((carpeta / "corpus_destilado").glob("*.jsonl"))
            self.assertEqual(len(datos.read_text(encoding="utf-8").splitlines()), len(llamadas))
            self.assertIn("Revisada:", datos.read_text(encoding="utf-8"))

    def test_rechaza_candidato_sin_publicarlo_si_la_evaluacion_ia_no_mejora(self):
        with tempfile.TemporaryDirectory() as temporal:
            carpeta = Path(temporal)
            (carpeta / "tal_gpu_semilla.pt").write_bytes(b"seed")
            (carpeta / "tal_gpu_es_mx_v1.pt").write_bytes(b"active-base")
            (carpeta / "entrenar_destilacion.py").write_text("", encoding="utf-8")
            candidato_path = []

            def fake_run(command, **_kwargs):
                salida = Path(command[command.index("--salida") + 1])
                candidato_path.append(salida)
                salida.write_bytes(b"candidate")
                salida.with_suffix(".json").write_text(json.dumps({
                    "dispositivo": "GPU de prueba",
                    "perdida_inicial": 5.2,
                    "perdida_final": 3.1,
                    "muestras_calidad": [
                        {"pregunta": f"Pregunta {i}", "base": "BASE", "candidato": "CANDIDATO"}
                        for i in range(8)
                    ],
                }), encoding="utf-8")
                return type("Resultado", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()

            with patch.object(tal_entrenamiento.subprocess, "run", side_effect=fake_run):
                job = tal_entrenamiento.iniciar(
                    carpeta, Path(sys.executable), "local/modelo-profesor", "Modelo profesor",
                    lambda _pregunta: "Respuesta revisada.",
                    cantidad=8,
                    revisar=lambda _pregunta, respuesta: respuesta,
                    evaluar_calidad=lambda _payload: json.dumps({
                        letra: {criterio: 4 for criterio in tal_entrenamiento.CRITERIOS_CALIDAD}
                        for letra in ("A", "B")
                    }),
                    publicar=lambda _candidato: (carpeta / "tal_gpu_es_mx_v1.pt").write_bytes(b"published"),
                )
                limite = time.monotonic() + 5
                while time.monotonic() < limite:
                    job = tal_entrenamiento.estado(job["id"])
                    if job["estado"] != "ejecutando":
                        break
                    time.sleep(0.01)

            self.assertEqual(job["estado"], "error")
            self.assertIn("no confirmó una mejora", job["error"])
            self.assertEqual((carpeta / "tal_gpu_es_mx_v1.pt").read_bytes(), b"active-base")
            self.assertFalse(candidato_path[0].exists())


if __name__ == "__main__":
    unittest.main()
