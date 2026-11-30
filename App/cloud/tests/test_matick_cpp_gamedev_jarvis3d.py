from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import (
    gpu_ram_tuner,
    habilidades,
    impresora_3d,
    jarvis_manos,
    local_engine,
    matick_cpp,
    models,
    motores,
)

RAIZ = Path(__file__).resolve().parents[3]
DATOS = RAIZ / "datos"


class MatickCppGamedevJarvisTests(unittest.TestCase):
    def test_01_colibri_instalado_y_motores(self) -> None:
        info = matick_cpp.localizar_colibri(RAIZ)
        self.assertTrue(info["instalado"], info)
        self.assertTrue(info["cuda"], info)
        self.assertGreaterEqual(info["total_motores"], 12)
        self.assertIn("qwen36.exe", info["motores"])
        self.assertIn("colibri.exe", info["motores"])

        est = motores.estado(RAIZ, None)
        self.assertEqual(est["engine_brand"], "Matick.cpp")
        self.assertTrue(est["colibri"]["instalado"])

    def test_02_eleccion_inteligente_backend_30b_a_744b(self) -> None:
        # Qwen3.6-35B-A3B (22.85 GB MoE) en RTX 5060 (8 GB) + 32 GB DDR5:
        # Auto -> CUDA+DDR5 (22.6 tok/s medidos + visión); Colibrì disponible manualmente
        b1, _ = matick_cpp.elegir_backend_matick(
            preferencia="auto",
            arch="qwen35moe",
            size_bytes=int(22.85 * (1024 ** 3)),
            vram_total_mib=8151,
            tiene_mmproj=True,
            es_contenedor=False,
            colibri_disponible=True,
        )
        self.assertEqual(b1, "cuda-turbo")
        b1_col, _ = matick_cpp.elegir_backend_matick(
            preferencia="colibri",
            arch="qwen35moe",
            size_bytes=int(22.85 * (1024 ** 3)),
            vram_total_mib=8151,
            tiene_mmproj=True,
            es_contenedor=False,
            colibri_disponible=True,
        )
        self.assertEqual(b1_col, "colibri")
        perf_qwen = gpu_ram_tuner.perfil_optimo_matick_cpp(
            int(22.85 * (1024 ** 3)), vram_total_mib=8151,
            architecture="qwen35moe", block_count=41,
        )
        self.assertTrue(perf_qwen.get("cpu_moe"))
        self.assertEqual(perf_qwen.get("gpu_layers"), "all")
        self.assertFalse(perf_qwen.get("fit_gpu_memory"))
        self.assertLessEqual(perf_qwen.get("threads", 99), 6)

        # GLM-5.2 744B (429 GB) -> Colibrì NVMe streaming
        b2, _ = matick_cpp.elegir_backend_matick(
            preferencia="auto",
            arch="glm-dsa",
            size_bytes=429 * (1024 ** 3),
            vram_total_mib=8151,
            tiene_mmproj=False,
            es_contenedor=False,
            colibri_disponible=True,
        )
        self.assertEqual(b2, "colibri")
        ram_744b = matick_cpp.presupuesto_ram_colibri_gb(429 * (1024 ** 3))
        self.assertLessEqual(ram_744b, 28)
        self.assertGreaterEqual(ram_744b, 4)

        # Modelo compacto Gemma 4 / Qwen3.5-4B -> CUDA/NVMe-Turbo
        b3, _ = matick_cpp.elegir_backend_matick(
            preferencia="auto",
            arch="qwen35",
            size_bytes=int(2.5 * (1024 ** 3)),
            vram_total_mib=8151,
            tiene_mmproj=True,
            es_contenedor=False,
            colibri_disponible=True,
        )
        self.assertEqual(b3, "cuda-turbo")

        # Muse Glimmer 30B (arquitectura muse-glimmer, 52 capas) -> CUDA/NVMe-Turbo + n_cpu_ffn 48 + dflash 16
        b4, _ = matick_cpp.elegir_backend_matick(
            preferencia="auto",
            arch="muse-glimmer",
            size_bytes=int(16.76 * (1024 ** 3)),
            vram_total_mib=8151,
            tiene_mmproj=True,
            es_contenedor=False,
            colibri_disponible=True,
        )
        self.assertEqual(b4, "cuda-turbo")
        perf_muse = gpu_ram_tuner.perfil_optimo_matick_cpp(
            int(16.76 * (1024 ** 3)), vram_total_mib=8151,
            architecture="muse-glimmer", block_count=52, dflash_model_id="local/dflash",
        )
        self.assertEqual(perf_muse["speculative_type"], "draft-dflash")
        self.assertEqual(perf_muse["speculative_tokens"], 16)
        self.assertEqual(perf_muse["n_cpu_ffn"], 48)
        self.assertTrue(perf_muse["repack"])

        # Detección de perfiles legados degradados en DB
        self.assertTrue(gpu_ram_tuner.es_perfil_legado_degradado(
            {"background_safe": True, "gpu_layers": "auto", "fit_gpu_memory": True,
             "draft_gpu_layers": 0, "llama_args_override": '["--no-repack"]'},
            size_bytes=int(15.61 * (1024 ** 3)), vram_total_mib=8151,
            architecture="muse-glimmer", has_dflash=True,
        ))
        self.assertFalse(gpu_ram_tuner.es_perfil_legado_degradado(
            perf_muse, size_bytes=int(15.61 * (1024 ** 3)), vram_total_mib=8151,
            architecture="muse-glimmer", has_dflash=True,
        ))
        self.assertTrue(gpu_ram_tuner.es_perfil_legado_degradado(
            {"gpu_layers": "auto", "fit_gpu_memory": True, "speculative_type": "draft-mtp", "threads": 8, "cpu_moe": True},
            size_bytes=int(21.28 * (1024 ** 3)), vram_total_mib=8151,
            architecture="qwen35moe", has_dflash=False,
        ))
        self.assertTrue(gpu_ram_tuner.es_perfil_legado_degradado(
            {"gpu_layers": "auto", "fit_gpu_memory": True, "threads": 8},
            size_bytes=int(13.43 * (1024 ** 3)), vram_total_mib=8151,
            architecture="lfm2moe", has_dflash=False,
        ))
        self.assertFalse(gpu_ram_tuner.es_perfil_legado_degradado(
            perf_qwen, size_bytes=int(21.28 * (1024 ** 3)), vram_total_mib=8151,
            architecture="qwen35moe", has_dflash=False,
        ))

    def test_03_split_gguf_y_anthropic_translation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            p1 = d / "GLM-5.2-Q4-00001-of-00003.gguf"
            p2 = d / "GLM-5.2-Q4-00002-of-00003.gguf"
            p3 = d / "GLM-5.2-Q4-00003-of-00003.gguf"
            p1.write_bytes(b"A" * 1000)
            p2.write_bytes(b"B" * 2000)
            p3.write_bytes(b"C" * 3000)
            self.assertFalse(matick_cpp.es_parte_secundaria_split(p1))
            self.assertTrue(matick_cpp.es_parte_secundaria_split(p2))
            tot, parts = matick_cpp.tamano_total_modelo(p1)
            self.assertEqual(tot, 6000)
            self.assertEqual(parts, 3)

        msgs, prm = matick_cpp.traducir_anthropic_a_openai({
            "system": "Eres experto en C.",
            "max_tokens": 512,
            "temperature": 0.4,
            "messages": [{"role": "user", "content": [{"type": "text", "text": "Hola"}]}],
        })
        self.assertEqual(msgs[0]["content"], "Hola")
        self.assertEqual(prm["max_output_tokens"], 512)
        ant = matick_cpp.traducir_openai_a_anthropic({"content": "Listo", "stats": {"input_tokens": 10, "total_output_tokens": 5}}, "matick-cpp")
        self.assertEqual(ant["content"][0]["text"], "Listo")

    def test_04_models_load_params_y_bench_nvme(self) -> None:
        v = models.valid_params({"matick_backend": "colibri", "nvme_layout_mode": "copy", "moe_cache_mib": 2048}, models.LOAD_PARAMS)
        self.assertEqual(v["matick_backend"], "colibri")
        bench = gpu_ram_tuner.medir_velocidad_nvme_directo(RAIZ, tamano_mb=64, hilos=4)
        self.assertGreater(bench["nvme_directo_mb_s"], 50.0)
        self.assertGreater(bench["dram_cache_mb_s"], 100.0)
        self.assertGreater(bench["escritura_mb_s"], 50.0)

    def test_05_gamedev_80_skills_validas_y_ruteo(self) -> None:
        hab = habilidades.Habilidades(RAIZ)
        hab.invalidar_cache()
        cat = hab.catalogo()
        gd = [f for f in cat["habilidades"] if "gamedev-agent-skills" in f["archivo"]]
        self.assertEqual(len(gd), 80, f"Se esperaban 80 skills gamedev, encontré {len(gd)}")
        invalidas = [f["nombre"] for f in gd if not f["valida"]]
        self.assertEqual(invalidas, [], f"Skills inválidas: {invalidas}")

        res_godot = hab.buscar("quiero hacer un videojuego 2d de plataformas en godot con gdscript", limite=6)
        nombres = [r["nombre"] for r in res_godot]
        self.assertIn("gamedev-router", nombres)
        self.assertTrue(any("godot" in n for n in nombres), nombres)

        res_normal = hab.buscar("resumen de factura pdf", limite=6)
        self.assertFalse(any("gamedev" in r["nombre"] for r in res_normal))

    def test_06_manos_worker_onnx_y_gestos(self) -> None:
        self.assertTrue(jarvis_manos.disponible())
        img = Image.new("RGB", (320, 240), (15, 25, 40))
        manos = jarvis_manos.detectar_manos_imagen(img)
        self.assertIsInstance(manos, list)
        jarvis_manos.cerrar_worker()

        # Mano sintética con pulgar arriba (thumbs_up) durante 2.1 s
        pts_thumb = [[0.5, 0.7, 0.0] for _ in range(21)]
        pts_thumb[0] = [0.5, 0.75, 0.0]
        pts_thumb[2] = [0.46, 0.65, 0.0]
        pts_thumb[4] = [0.45, 0.42, 0.0]  # pulgar arriba
        pts_thumb[5] = [0.52, 0.60, 0.0]
        pts_thumb[9] = [0.55, 0.60, 0.0]
        pts_thumb[17] = [0.62, 0.65, 0.0]
        for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
            pts_thumb[pip] = [0.56, 0.62, 0.0]
            pts_thumb[tip] = [0.56, 0.69, 0.0]

        raw = jarvis_manos.clasificar_gesto_raw(pts_thumb)
        self.assertEqual(raw["gesto"], "thumbs_up")

        jarvis_manos.actualizar_estado_gestos([])
        t0 = 100.0
        for step in range(4):
            c = jarvis_manos.actualizar_estado_gestos([{"puntos": pts_thumb}], ahora=t0 + step * 0.2)
        self.assertEqual(c["gesto"], "thumbs_up")
        self.assertFalse(c["trigger_print"])
        c_end = jarvis_manos.actualizar_estado_gestos([{"puntos": pts_thumb}], ahora=t0 + 2.8)
        self.assertTrue(c_end["trigger_print"])
        self.assertEqual(c_end["hold_progress"], 1.0)
        jarvis_manos.actualizar_estado_gestos([])

    def test_07_impresora_3d_catalogo_ssrf_y_simulador(self) -> None:
        modelos = impresora_3d.listar_modelos_imprimibles(RAIZ, limite=20)
        self.assertGreater(len(modelos), 0, "Debe listar los modelos 3D existentes en Descargas +")
        self.assertIn("tiempo_texto", modelos[0])

        with self.assertRaises(ValueError):
            impresora_3d.guardar_config(DATOS, {"driver": "octoprint", "url": "https://evil.example.com"})

        with tempfile.TemporaryDirectory() as tmp:
            datos_tmp = Path(tmp)
            cfg = impresora_3d.guardar_config(datos_tmp, {"driver": "simulador", "api_key": "secreto123"})
            self.assertNotIn("api_key", cfg)
            self.assertTrue(cfg["tiene_api_key"])
            res = impresora_3d.iniciar_impresion(RAIZ, datos_tmp, modelos[0]["id"])
            self.assertTrue(res["ok"])
            st = impresora_3d.estado_impresora(RAIZ, datos_tmp)
            self.assertTrue(st["activo"])
            impresora_3d.controlar_impresora(datos_tmp, "cancelar")


if __name__ == "__main__":
    unittest.main(verbosity=2)
