"""Pruebas unitarias y de integración aislada para Matick Música Studio (local y Morlet Reloj)."""
from __future__ import annotations

import math
import struct
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import adjuntos, contexto_equipo, enlace_movil, local_engine, musica_studio, server


def _crear_wav_seno(ruta: Path, freq: float = 440.0, dur_s: float = 1.0, sr: int = 24000) -> Path:
    n = int(sr * dur_s)
    frames = bytearray()
    for i in range(n):
        val = int(12000 * math.sin(2.0 * math.pi * freq * i / sr))
        frames.extend(struct.pack("<h", val))
    with wave.open(str(ruta), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))
    return ruta


class MusicaStudioTests(unittest.TestCase):
    def test_estado_y_estructura(self) -> None:
        est = musica_studio.STUDIO.estado()
        self.assertTrue(est["ok"])
        self.assertTrue(est["ffmpeg_listo"])
        self.assertGreaterEqual(len(est["presets"]), 8)

    def test_planificador_musical_conserva_letra_y_estilo(self) -> None:
        letra = "[Verse 1]\nMiro hacia el cielo\nCanto con el alma\n[Chorus]\nAsombro me da tu amor\nSiempre caminaré con fe"
        plan = musica_studio._planificar_con_llm(
            None,
            "Hazla estilo reggaetón acústico con guitarra y acordeón:\n" + letra,
            adjuntos_nombres=["demucs_drums.wav", "demucs_bass.wav"],
        )
        self.assertIn("reggaeton", plan["caption"].lower())
        self.assertIn("accordion", plan["caption"].lower())
        self.assertIn("Asombro me da", plan["lyrics"])
        self.assertGreaterEqual(len(plan["sugerencias"]), 3)

    def test_detector_ajuste_mezcla_stems(self) -> None:
        aj1 = musica_studio._detectar_ajuste_mezcla("Sube el volumen del acordeón")
        self.assertIsNotNone(aj1)
        self.assertIn("other", aj1)
        self.assertGreater(aj1["other"], 0.0)

        aj2 = musica_studio._detectar_ajuste_mezcla("Quita la voz por favor")
        self.assertIsNotNone(aj2)
        self.assertLessEqual(aj2["vocals"], -35.0)

        # Una petición de nueva canción no debe clasificarse como simple ajuste dB
        aj3 = musica_studio._detectar_ajuste_mezcla("Haz una nueva canción de reggaetón y sube el bajo")
        self.assertIsNone(aj3)

    def test_combinar_stems_ffmpeg_y_portada_svg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            s1 = _crear_wav_seno(t / "demucs_drums.wav", 220.0, 1.0)
            s2 = _crear_wav_seno(t / "demucs_bass.wav", 110.0, 1.0)
            out_wav = t / "mix.wav"
            res = musica_studio.combinar_stems_ffmpeg(
                [{"ruta": str(s1), "nombre": "drums", "db": 0.0},
                 {"ruta": str(s2), "nombre": "bass", "db": -3.0}],
                out_wav,
                reverb_vocal=False,
            )
            self.assertTrue(out_wav.is_file())
            self.assertGreater(out_wav.stat().st_size, 10_000)
            self.assertGreaterEqual(res["duracion_s"], 0.9)

            svg = musica_studio.generar_portada_svg("Asombro Me Da", "Reggaetón acústico", "song-test1", t / "cover.svg")
            txt = svg.read_text(encoding="utf-8")
            self.assertIn("<svg", txt)
            self.assertNotIn("<script", txt.lower())

    def test_seguridad_rutas_y_morlet_reloj(self) -> None:
        with self.assertRaises(ValueError):
            musica_studio.STUDIO.resolver_archivo_http("canciones", "../../server.py")
        with self.assertRaises(ValueError):
            musica_studio.STUDIO.resolver_archivo_http("invalido", "a.wav")

        # Verificar que todas las rutas remotas estén habilitadas tanto en server.py como en enlace_movil.py
        for ruta_get in ("/v1/musica", "/v1/musica/sesion", "/v1/musica/trabajo", "/v1/musica/archivo", "/v1/musica/memoria"):
            self.assertIn(ruta_get, server.MATICK_RELOJ_RUTAS)
            self.assertIn(ruta_get, enlace_movil.RUTAS_GET)
        for ruta_post in ("/v1/musica/subir", "/v1/musica/sesion", "/v1/musica/chat",
                          "/v1/musica/stems", "/v1/musica/voz", "/v1/musica/mezclar", "/v1/musica/memoria"):
            self.assertIn(ruta_post, server.MATICK_RELOJ_RUTAS)
            self.assertIn(ruta_post, enlace_movil.RUTAS_POST)

    def test_enrutamiento_herramientas_mcp_musica(self) -> None:
        self.assertTrue(contexto_equipo.pertenece_a_grupos("musica_crear_cancion", ["musica"]))
        self.assertTrue(contexto_equipo.pertenece_a_grupos("musica_crear_voz_ia", ["musica"]))
        self.assertTrue(contexto_equipo.pertenece_a_grupos("musica_separar_stems", ["musica"]))
        ped = server._detectar_pedido_musica_ia("Hazme una cansion que hable de Amor y dure 2 minutos :3")
        self.assertIsNotNone(ped)
        self.assertEqual(ped["duration"], 120.0)
        self.assertTrue(server._orden_multimedia_reloj("Hazme una cansion que hable de Amor y dure 2 minutos :3"))
        self.assertIsNone(server._detectar_pedido_musica_ia("Pon una canción de Luis Miguel en Spotify"))

        # Pedidos abiertos / al azar y de cortesía («¿Puedes hacerme una cansion de reggeton?»)
        ped_cortesia = server._detectar_pedido_musica_ia("Puedes hacerme una cansion de reggeton?")
        self.assertIsNotNone(ped_cortesia)
        self.assertEqual(ped_cortesia["duration"], 60.0)
        self.assertTrue(server._orden_multimedia_reloj("Puedes hacerme una cansion de reggeton?"))
        self.assertIsNone(server._detectar_pedido_musica_ia("¿Qué es el reggaetón?"))

        ped_abierto = server._detectar_pedido_musica_ia("hazme una cansion")
        self.assertIsNotNone(ped_abierto)
        self.assertEqual(ped_abierto["duration"], 60.0)
        ped_sorp = server._detectar_pedido_musica_ia("sorprendeme con una rolita de 90 segundos")
        self.assertIsNotNone(ped_sorp)
        self.assertEqual(ped_sorp["duration"], 90.0)
        self.assertTrue(ped_sorp.get("sorpresa"))

        ped_audio = server._detectar_pedido_musica_ia(
            "Usa este audio como base para crear otra canción de cumbia"
        )
        self.assertIsNotNone(ped_audio)

    def test_music_sin_motor_listo_informa_que_no_llamo_la_herramienta(self) -> None:
        estado = {
            "acestep_listo": False,
            "runtime_listo": True,
            "ffmpeg_listo": True,
            "modelos": {"acestep": {"vae": True, "Qwen3-Embedding-0.6B": True,
                                       "acestep-v15-turbo": False, "acestep-v15-base": False}},
        }
        with patch.object(musica_studio.STUDIO, "estado", return_value=estado), \
                patch.object(musica_studio.STUDIO, "lanzar_chat") as lanzar, \
                patch.object(server.envivo, "registrar"), patch.object(server.envivo, "respuesta_final"):
            resultado = server._musica_chat(None, "", {"mensaje": "Crea una canción de prueba"})
        self.assertIn("No inicié la generación ni llamé a la herramienta", resultado["content"])
        self.assertEqual(resultado["herramientas_usadas"], [])
        lanzar.assert_not_called()

    def test_distingue_pedir_una_cancion_de_preguntar_o_guardar_para_despues(self) -> None:
        for texto in ("¿Cómo puedo crear una canción?", "No quiero que hagas una canción",
                      "Escribe un programa para crear una canción", "Guarda este audio como base para crear una canción después"):
            with self.subTest(texto=texto):
                self.assertIsNone(server._detectar_pedido_musica_ia(texto))
        for texto in ("Haz otra versión con la misma base", "Usa el audio como base para otra canción",
                      "Créame una cansion, no quiero voces"):
            with self.subTest(texto=texto):
                self.assertIsNotNone(server._detectar_pedido_musica_ia(texto))

    def test_music_muestra_llamada_y_resultado_reales_en_vivo(self) -> None:
        estado = {"acestep_listo": True, "runtime_listo": True, "ffmpeg_listo": True, "modelos": {"acestep": {}}}
        job = {"estado": "listo", "resultado": {"canciones": [{
            "titulo": "Canción de prueba", "estilo": "Cumbia", "duracion_s": 32,
            "lyrics": "[Instrumental]",
        }]}}
        eventos = []

        def registrar(tipo, texto, meta=None):
            eventos.append((tipo, texto, meta or {}))

        with patch.object(musica_studio.STUDIO, "estado", return_value=estado), \
                patch.object(musica_studio.STUDIO, "lanzar_chat", return_value=job), \
                patch.object(musica_studio.STUDIO, "liberar_vram"), \
                patch.object(server.envivo, "registrar", side_effect=registrar), \
                patch.object(server.envivo, "respuesta_final"), \
                patch.object(server, "_publish_mini_clare_progress"), patch.object(server, "_pens_detalle"):
            resultado = server._musica_chat(None, "", {"mensaje": "Crea una canción de prueba"})
        herramientas = [e for e in eventos if e[0] in {"herramienta", "resultado"}]
        self.assertEqual([e[0] for e in herramientas], ["herramienta", "resultado"])
        self.assertEqual(herramientas[0][2]["herramienta"], "musica_crear_cancion")
        self.assertIn("ACE-Step 1.5", herramientas[0][2]["etiqueta"])
        self.assertEqual(herramientas[1][2]["herramienta"], "musica_crear_cancion")
        self.assertIn("Canción de prueba", resultado["content"])

    def test_modelo_local_no_se_descarga_durante_tarea_activa(self) -> None:
        engine = local_engine.LocalLlamaEngine.__new__(local_engine.LocalLlamaEngine)
        engine._lock = threading.RLock()
        engine._protected_tasks = 0
        engine._model = "local/modelo-prueba"
        engine._process = None
        engine._port = 12345
        engine._key = "test"
        engine._load_params = {}
        engine._active_backend = "cuda-turbo"
        engine._log_file = None
        with tempfile.TemporaryDirectory() as tmp:
            archivo_motor = Path(tmp) / "motor-local.json"
            with patch.object(engine, "_archivo_motor", return_value=archivo_motor):
                with engine.proteger_modelo_durante_tarea():
                    with self.assertRaises(local_engine.ModelBusyError):
                        engine.unload("local/modelo-prueba")
                    self.assertEqual(engine._model, "local/modelo-prueba")
                self.assertEqual(engine.unload("local/modelo-prueba")["status"], "unloaded")
                self.assertIsNone(engine._model)

    def test_audio_de_formato_desconocido_se_guarda_y_se_recuerda_en_la_conversacion(self) -> None:
        with tempfile.TemporaryDirectory(dir=musica_studio.RAIZ) as tmp:
            root = Path(tmp)
            fuente = _crear_wav_seno(root / "audio-propio.raro", freq=330.0, dur_s=1.2)
            self.assertEqual(adjuntos.tipo_de(fuente), "audio")
            carpetas = {
                "CARPETA_MUSICA": root / "musica",
                "CARPETA_SESIONES": root / "musica" / "sesiones",
                "CARPETA_CANCIONES": root / "musica" / "canciones",
                "CARPETA_STEMS": root / "musica" / "stems",
                "CARPETA_VOCES": root / "musica" / "voces",
                "CARPETA_UPLOADS": root / "musica" / "uploads",
                "CARPETA_DESCARGAS_MUSICA": root / "Descargas-Musica",
                "ARCHIVO_MEMORIA_MUSICAL": root / "musica" / "memoria.json",
            }
            with patch.multiple(musica_studio, **carpetas):
                adjunto = adjuntos.guardar(root, fuente.name, fuente.read_bytes())
                handler = object.__new__(server.MatickHandler)
                handler.server = SimpleNamespace(local=None)
                respuestas = []
                handler._respond = lambda estado, cuerpo: respuestas.append((int(estado), cuerpo))
                with patch.object(server, "_portable_root", return_value=root):
                    handler._chat({"messages": [{"role": "user", "content": "Guarda este audio como base"}],
                                   "conversacion_id": "conv-audio-prueba", "adjuntos": [adjunto["id"]]}, "windows-dx12")
                self.assertEqual(respuestas[-1][0], 200)
                self.assertIn(fuente.name, respuestas[-1][1]["content"])
                reabierto = musica_studio._GestorMusicaStudio()
                self.assertEqual(reabierto.obtener_o_crear_sesion_conversacion("conv-audio-prueba")["ultimos_adjuntos_audio"], [adjunto["id"]])
                listo = {"acestep_listo": True, "runtime_listo": True, "ffmpeg_listo": True}
                with patch.object(reabierto, "lanzar_chat") as iniciar, patch.object(reabierto, "estado", return_value=listo), patch.object(musica_studio, "STUDIO", reabierto):
                    resultado = server._musica_chat(None, "", {"mensaje": "Haz otra con la misma base", "conversacion_id": "otra-conversacion"})
                    self.assertEqual(resultado["musica_error"], "falta_audio_base")
                    iniciar.assert_not_called()
                subido = musica_studio.STUDIO.guardar_upload_desde_adjunto(fuente.name, fuente)
                self.assertEqual(Path(subido["ruta"]).read_bytes(), fuente.read_bytes())
                sesion = musica_studio.STUDIO.obtener_o_crear_sesion_conversacion("conv-audio-prueba")
                sesion["audio_base_ids"] = [subido["id"]]
                sesion["audio_base_nombres"] = [subido["nombre"]]
                musica_studio.STUDIO._guardar_sesion(sesion)
                recuperada = musica_studio.STUDIO.obtener_o_crear_sesion_conversacion("conv-audio-prueba")
                self.assertEqual(recuperada["audio_base_ids"], [subido["id"]])
                ids, reutiliza = musica_studio._resolver_audio_base_de_sesion(
                    recuperada, "Crea otra canción usando este audio como base", [],
                )
                self.assertEqual(ids, [subido["id"]])
                self.assertTrue(reutiliza)
                ids, reutiliza = musica_studio._resolver_audio_base_de_sesion(
                    recuperada, "Haz una canción desde cero sin usar el audio", [],
                )
                self.assertEqual(ids, [])
                self.assertFalse(reutiliza)

    def test_memoria_musical_y_cancion_al_azar(self) -> None:
        self.assertTrue(musica_studio._es_pedido_sorpresa("hazme una cansion"))
        self.assertTrue(musica_studio._es_pedido_sorpresa("Sorpréndeme con otra rolita"))
        self.assertTrue(musica_studio._es_pedido_sorpresa("creame una cancion de 2 minutos"))
        self.assertFalse(musica_studio._es_pedido_sorpresa("hazme un corrido tumbado con acordeon"))

        mem = musica_studio._memoria_vacia()
        musica_studio._registrar_en_memoria_dict(
            mem,
            texto="Hazme un reggaeton acustico con acordeon y guitarra sobre amor",
            titulo="Brillo en Tu Mirada",
            bpm=92,
            voz_id="voz-1",
            voz_nombre="Voz Morlet MX",
        )
        musica_studio._registrar_en_memoria_dict(
            mem,
            texto="Cumbia norteña con acordeón sobre salir adelante",
            titulo="Paso Firme",
            bpm=98,
        )
        res = musica_studio._resumen_memoria(mem)
        self.assertGreaterEqual(len(res["estilos_favoritos"]), 2)
        self.assertIn("acordeón", res["instrumentos_favoritos"])
        self.assertIn("Brillo en Tu Mirada", res["ultimas_canciones"])

        voces_fake = [{"id": "voz-1", "nombre": "Voz Morlet MX", "descripcion": "Voz masculina mexicana cálida"}]
        plan = musica_studio._planificar_con_llm(
            None,
            "hazme una cansion",
            memoria=mem,
            voces_disponibles=voces_fake,
        )
        self.assertTrue(plan["uso_memoria"])
        self.assertIsNotNone(plan["voz_auto"])
        self.assertEqual(plan["voz_auto"]["id"], "voz-1")
        self.assertIn("[Chorus]", plan["lyrics"])
        self.assertNotEqual(plan["titulo"], "Paso Firme")
        self.assertIn("Memoria Musical", plan["respuesta"])

    def test_mastering_estudio_y_descargas_musica(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            crudo = _crear_wav_seno(t / "crudo.wav", 220.0, 2.0, sr=24000)
            out_wav = t / "master.wav"
            out_mp3 = t / "master.mp3"
            w_res, m_res = musica_studio._masterizar_audio_estudio(
                crudo, out_wav, out_mp3, titulo="Prueba Master / Especial: #1", estilo="Pop",
            )
            self.assertTrue(w_res.is_file())
            self.assertTrue(m_res.is_file())
            self.assertGreater(m_res.stat().st_size, 20_000)
            with wave.open(str(w_res), "rb") as wf:
                self.assertEqual(wf.getframerate(), 48000)
                self.assertEqual(wf.getnchannels(), 2)
                raw = wf.readframes(wf.getnframes())
            muestras = struct.unpack(f"<{len(raw) // 2}h", raw)
            rms = math.sqrt(sum(s * s for s in muestras) / len(muestras)) / 32768.0
            peak = max(abs(s) for s in muestras) / 32768.0
            self.assertGreater(rms, 0.14)
            self.assertLessEqual(peak, 0.999)

            nombre = musica_studio._nombre_descarga_limpio("Mi Rolita / 2026: Amor*", "song-20261127-010000-abc12")
            self.assertNotIn("/", nombre)
            self.assertNotIn(":", nombre)
            self.assertTrue(nombre.endswith(".mp3"))

            prev_dir = musica_studio.CARPETA_DESCARGAS_MUSICA
            try:
                musica_studio.CARPETA_DESCARGAS_MUSICA = t / "Descargas_Musica"
                copia = musica_studio.guardar_en_descargas_musica(m_res, "Canción Prueba: Viva", "song-20261127-010000-abc12")
                self.assertTrue(copia.is_file())
                self.assertEqual(copia.parent, musica_studio.CARPETA_DESCARGAS_MUSICA)
            finally:
                musica_studio.CARPETA_DESCARGAS_MUSICA = prev_dir


if __name__ == "__main__":
    unittest.main()
