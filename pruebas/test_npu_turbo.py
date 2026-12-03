"""Pruebas unitarias del rechazo de cachés NPU obsoletas."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import openvino as ov

from motor.npu_turbo import FORMATO_CACHE_NPU, MotorNpuTurbo


class _CoreQueNoDebeImportar:
    def __init__(self):
        self.importaciones = 0

    def import_model(self, *args, **kwargs):
        self.importaciones += 1
        raise AssertionError("Una caché obsoleta no debe importarse")


class _CoreConCacheValida:
    def __init__(self):
        self.importaciones = 0

    def import_model(self, *args, **kwargs):
        self.importaciones += 1
        return _ModeloCompiladoFalso()


class _CoreConBlobInvalido:
    def __init__(self):
        self.importaciones = 0

    def import_model(self, *args, **kwargs):
        self.importaciones += 1
        raise RuntimeError("blob de prueba inválido")


class _ModeloCompiladoFalso:
    def create_infer_request(self):
        return object()


class CacheNpuTest(unittest.TestCase):
    def test_compara_sha_y_solo_reutiliza_la_cache_del_mismo_modelo(self):
        with tempfile.TemporaryDirectory(prefix="tal-cache-npu-") as tmp:
            root = Path(tmp)
            base = root / "Tal.gguf"
            cache = root / "cache"
            cache.mkdir()

            contenido_original = b"base original"
            contenido_nuevo = b"base cambiado"
            self.assertEqual(len(contenido_original), len(contenido_nuevo))
            base.write_bytes(contenido_original)
            stat_original = base.stat()
            fecha_ns = stat_original.st_mtime_ns

            blobs = {
                "pref32": "pref.blob",
                "dec32": "dec.blob",
                "batch32x64": "batch.blob",
            }
            for nombre in blobs.values():
                (cache / nombre).write_bytes(b"blob-de-prueba")

            meta = {
                "version_formato": FORMATO_CACHE_NPU,
                "ov_version": ov.__version__,
                "tal_size": len(contenido_original),
                "tal_mtime_ns": fecha_ns,
                "sha256": hashlib.sha256(contenido_original).hexdigest(),
                "parametros": 1,
                "banco": [],
                "blobs": blobs,
            }
            (cache / "tal_npu_v3_meta.json").write_text(json.dumps(meta), encoding="utf-8")

            base.write_bytes(contenido_nuevo)
            os.utime(base, ns=(stat_original.st_atime_ns, fecha_ns))
            self.assertEqual(base.stat().st_size, meta["tal_size"])
            self.assertEqual(base.stat().st_mtime_ns, meta["tal_mtime_ns"])

            motor = MotorNpuTurbo.__new__(MotorNpuTurbo)
            motor.tal_path = base
            motor.cache_dir = cache
            motor.core = _CoreQueNoDebeImportar()
            motor._cfg_lat = {}
            motor._req_pref = None
            motor._req_dec = None
            motor._req_batch = None
            motor._blob_batch_path = None
            motor.parametros = 0
            motor.sha256_tal = ""
            motor.banco = []
            motor.cargo_desde_blob = False

            self.assertFalse(motor._intentar_carga_rapida_blobs())
            self.assertEqual(motor.core.importaciones, 0)
            self.assertFalse(motor.cargo_desde_blob)

            # Restaurar el GGUF original prueba que la ruta válida sí importa sus blobs.
            base.write_bytes(contenido_original)
            os.utime(base, ns=(stat_original.st_atime_ns, fecha_ns))
            core_valido = _CoreConCacheValida()
            motor.core = core_valido
            self.assertTrue(motor._intentar_carga_rapida_blobs())
            self.assertEqual(core_valido.importaciones, 2)
            self.assertTrue(motor.cargo_desde_blob)
            self.assertEqual(motor.sha256_tal, meta["sha256"])

            # Un blob batch vacío se rechaza antes de intentar importar otros blobs.
            (cache / blobs["batch32x64"]).write_bytes(b"")
            motor.core = _CoreQueNoDebeImportar()
            motor.cargo_desde_blob = False
            self.assertFalse(motor._intentar_carga_rapida_blobs())
            self.assertEqual(motor.core.importaciones, 0)

            # Un blob con contenido ilegible también hace fallar la carga rápida.
            (cache / blobs["batch32x64"]).write_bytes(b"blob-de-prueba")
            (cache / blobs["pref32"]).write_bytes(b"blob-corrupto")
            core_danado = _CoreConBlobInvalido()
            motor.core = core_danado
            self.assertFalse(motor._intentar_carga_rapida_blobs())
            self.assertEqual(core_danado.importaciones, 1)
            self.assertFalse(motor.cargo_desde_blob)


if __name__ == "__main__":
    unittest.main()
