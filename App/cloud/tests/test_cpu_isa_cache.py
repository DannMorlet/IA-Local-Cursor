from __future__ import annotations

import math
import random
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matick_cloud import cpu_simd, gpu_ram_tuner, local_engine, models


class CpuIsaYCacheTests(unittest.TestCase):
    def test_perfil_cpu_hardware_arrow_lake_y_caches_l1_l2_l3(self) -> None:
        perfil = gpu_ram_tuner.perfil_cpu_hardware()
        self.assertEqual(perfil["pcores"], 6)
        self.assertEqual(perfil["ecores"], 4)
        self.assertEqual(perfil["total_cores"], 10)
        self.assertEqual(perfil["l1d_pcore_kb"], 48)
        self.assertEqual(perfil["l1d_ecore_kb"], 32)
        self.assertEqual(perfil["l1i_kb"], 64)
        self.assertEqual(perfil["l2_pcore_kb"], 3072)
        self.assertEqual(perfil["l2_ecore_kb"], 4096)
        self.assertEqual(perfil["l3_kb"], 20480)
        self.assertEqual(perfil["cache_line_bytes"], 64)
        self.assertIn("AVX2", perfil["isa"])
        self.assertIn("FMA3", perfil["isa"])
        self.assertIn("AVX-VNNI", perfil["isa"])

    def test_configurar_cpu_ia_entorno_y_perfiles_llama(self) -> None:
        env: dict[str, str] = {}
        res = gpu_ram_tuner.configurar_cpu_ia_entorno(env)
        self.assertEqual(res["ONEDNN_MAX_CPU_ISA"], "AVX2_VNNI")
        self.assertEqual(res["DNNL_MAX_CPU_ISA"], "AVX2_VNNI")
        self.assertEqual(res["OMP_NUM_THREADS"], "6")
        self.assertEqual(res["OV_CPU_SCHEDULING_CORE_TYPE"], "PCORE_ONLY")
        self.assertEqual(res["OV_CPU_INFERENCE_NUM_THREADS"], "6")
        self.assertEqual(res["OV_CPU_ENABLE_CPU_PINNING"], "YES")

        t_gen, t_batch = gpu_ram_tuner._hilos_optimos(background_safe=False)
        # Primer plano: 10 núcleos (6 P + 4 E); segundo plano: solo P-cores.
        self.assertEqual((t_gen, t_batch), (10, 10))
        self.assertEqual(gpu_ram_tuner._hilos_optimos(background_safe=True), (6, 6))

        perf = gpu_ram_tuner.perfil_optimo_llama(size_bytes=4 * (1024 ** 3))
        self.assertEqual(perf["threads"], 10)
        self.assertEqual(perf["threads_batch"], 10)
        self.assertEqual(perf["cpu_mask"], "0x3ff")
        self.assertFalse(perf["cpu_strict"])
        self.assertEqual(perf["poll"], 50)
        self.assertEqual(perf["poll_batch"], 1)
        self.assertTrue(perf["repack"])

        fluido = gpu_ram_tuner.perfil_muse_glimmer_fluido()
        self.assertTrue(fluido["load"]["background_safe"])
        self.assertEqual(fluido["load"]["poll"], 20)
        self.assertIn("cpu_mask", fluido["load"])

    def test_cpu_simd_openblas_avx2_y_precision_f32_f16(self) -> None:
        info = cpu_simd.info_simd()
        self.assertTrue(info["disponible"], info)
        self.assertEqual(info["backend"], "openblas-avx2-fma3")
        self.assertEqual(info["bloque_filas_l2_l3"], 512)

        rng = random.Random(225)
        dim = 768
        q = [rng.uniform(-1.0, 1.0) for _ in range(dim)]
        vecs = [[rng.uniform(-1.0, 1.0) for _ in range(dim)] for _ in range(96)]

        # 1) dot_f32 / norm_f32
        ref0 = sum(a * b for a, b in zip(q, vecs[0]))
        self.assertAlmostEqual(cpu_simd.dot_f32(q, vecs[0]), ref0, places=5)
        self.assertAlmostEqual(cpu_simd.norm_f32(q), math.sqrt(sum(x * x for x in q)), places=5)

        # 2) batch_dot_f32 (lote ad-hoc con math.sumprod en C)
        got_f32 = cpu_simd.batch_dot_f32(q, vecs)
        self.assertEqual(len(got_f32), len(vecs))
        for i in (0, 15, 31, 64, 95):
            ref = sum(a * b for a, b in zip(q, vecs[i]))
            self.assertAlmostEqual(got_f32[i], ref, delta=1e-3)

        # 3) batch_dot_f16_blobs (lote ad-hoc con math.sumprod en C)
        packer = struct.Struct("<%de" % dim)
        blobs = [packer.pack(*v) for v in vecs]
        got_f16 = cpu_simd.batch_dot_f16_blobs(q, blobs, dim=dim)
        self.assertEqual(len(got_f16), len(blobs))
        for i in (0, 25, 50, 95):
            ref_u = sum(a * b for a, b in zip(q, packer.unpack(blobs[i])))
            self.assertAlmostEqual(got_f16[i], ref_u, delta=1e-3)

        # 4) MatrizSimd f32 preempaquetada (OpenBLAS AVX2+FMA3 >= 32)
        mat_f32 = cpu_simd.MatrizSimd(vecs, dim=dim)
        got_mat_f32 = cpu_simd.batch_dot_f32(q, mat_f32)
        self.assertEqual(len(got_mat_f32), len(vecs))
        for i in (0, 15, 31, 64, 95):
            ref = sum(a * b for a, b in zip(q, vecs[i]))
            self.assertAlmostEqual(got_mat_f32[i], ref, delta=1e-3)

        # 5) MatrizSimd.desde_f16_blobs preempaquetada (OpenBLAS AVX2+FMA3 >= 32)
        mat_f16 = cpu_simd.MatrizSimd.desde_f16_blobs(blobs, dim=dim)
        got_mat_f16 = cpu_simd.batch_dot_f32(q, mat_f16)
        self.assertEqual(len(got_mat_f16), len(blobs))
        for i in (0, 25, 50, 95):
            ref_u = sum(a * b for a, b in zip(q, packer.unpack(blobs[i])))
            self.assertAlmostEqual(got_mat_f16[i], ref_u, delta=1e-3)

    def test_models_valid_params_y_hilos_local_engine(self) -> None:
        validados = models.valid_params(
            {
                "poll": 100,
                "poll_batch": 1,
                "cpu_strict": False,
                "cpu_mask_batch": "0x3c3",
                "cpu_strict_batch": True,
                "repack": True,
            },
            models.LOAD_PARAMS,
        )
        self.assertEqual(validados["poll"], 100)
        self.assertTrue(validados["repack"])
        self.assertGreaterEqual(local_engine._hilos_generacion(), 1)
        self.assertGreaterEqual(local_engine._hilos_lote(), local_engine._hilos_generacion())


if __name__ == "__main__":
    unittest.main()
