import io
import hashlib
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from matick_cloud.zip_seguro import extraer_zip_seguro
from matick_cloud import motores, motores_audio


class MotoresZipSafetyTests(unittest.TestCase):
    def _zip(self, entries):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, data in entries:
                archive.writestr(name, data)
        buffer.seek(0)
        return zipfile.ZipFile(buffer)

    def test_rechaza_ruta_posix_que_sale_de_la_carpeta(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            outside = Path(tmp) / "escape.txt"
            with self._zip([("../escape.txt", "no")]) as archive:
                with self.assertRaises(ValueError):
                    extraer_zip_seguro(archive, root)
            self.assertFalse(outside.exists())

    def test_rechaza_traversal_con_barras_invertidas_de_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            with self._zip([(r"..\..\escape.dll", "no")]) as archive:
                with self.assertRaises(ValueError):
                    extraer_zip_seguro(archive, root)

    def test_rechaza_ruta_absoluta_de_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            with self._zip([(r"C:\Windows\escape.dll", "no")]) as archive:
                with self.assertRaises(ValueError):
                    extraer_zip_seguro(archive, root)

    def test_rechaza_nombres_de_dispositivo_reservados_en_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            with self._zip([("NUL.txt", "no")]) as archive:
                with self.assertRaises(ValueError):
                    extraer_zip_seguro(archive, root)
            self.assertFalse(root.exists())

    def test_rechaza_expansion_mayor_al_limite_configurado(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            with self._zip([("motor.bin", "1234")]) as archive:
                with patch("matick_cloud.zip_seguro.MAX_UNCOMPRESSED_BYTES", 3):
                    with self.assertRaises(ValueError):
                        extraer_zip_seguro(archive, root)
            self.assertFalse(root.exists())

    def test_no_inicia_extraccion_si_el_disco_no_tiene_espacio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            with self._zip([("motor.bin", "contenido")]) as archive:
                disk = type("Disk", (), {"free": 1})()
                with patch("matick_cloud.zip_seguro.shutil.disk_usage", return_value=disk):
                    with self.assertRaises(ValueError):
                        extraer_zip_seguro(archive, root)
            self.assertFalse(root.exists())

    def test_llama_existente_solo_cuenta_como_instalado_si_responde(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "llama-server.exe"
            (Path(tmp) / "cudart64_13.dll").write_bytes(b"dll")
            exe.write_bytes(b"exe")
            with patch.object(motores, "_build_de", return_value=""):
                self.assertEqual(motores.version_instalada_llama(exe), "")
            with patch.object(motores, "_build_de", return_value="b612720"):
                self.assertEqual(motores.version_instalada_llama(exe), "b612720")

    def test_llama_incompleto_no_se_publica_y_conserva_versiones_previas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / motores.CARPETA / "llama.cpp"
            anterior = base / "b120-cuda13.5"
            anterior.mkdir(parents=True)
            (anterior / "marca.txt").write_text("funcional", encoding="utf-8")
            tag = "b123"
            principal = io.BytesIO()
            with zipfile.ZipFile(principal, "w") as z:
                z.writestr("llama-server.exe", b"exe")
            corrupto = b"esto no es un zip"
            asset1 = {"name": "principal.zip", "size": len(principal.getvalue()),
                      "digest": "sha256:" + hashlib.sha256(principal.getvalue()).hexdigest(),
                      "browser_download_url": "https://invalid/principal.zip"}
            asset2 = {"name": "cuda.zip", "size": len(corrupto),
                      "digest": "sha256:" + hashlib.sha256(corrupto).hexdigest(),
                      "browser_download_url": "https://invalid/cuda.zip"}
            info = {"tag": tag, "_principal": asset1, "_cudart": asset2}

            class Response(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    self.close()

            with patch.object(motores, "ultima_version", return_value=info), \
                 patch.object(motores.urllib.request, "urlopen", side_effect=[
                     Response(principal.getvalue()), Response(corrupto)
                 ]), \
                 patch.object(motores, "_build_de", return_value="b123"), \
                 patch.object(motores, "usar"), \
                 patch.object(motores, "limpiar_anteriores", return_value=[]):
                with self.assertRaises(zipfile.BadZipFile):
                    motores._instalar_llama(root, tag, "13.5")

            self.assertFalse((base / "b123-cuda13.5").exists())
            self.assertEqual((anterior / "marca.txt").read_text(encoding="utf-8"), "funcional")
            self.assertEqual(list(base.iterdir()), [anterior])

    def test_llama_valido_se_publica_solo_despues_de_validar_los_dos_paquetes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def zip_bytes(name, data):
                contenido = io.BytesIO()
                with zipfile.ZipFile(contenido, "w") as z:
                    z.writestr(name, data)
                return contenido.getvalue()

            paquetes = [zip_bytes("llama-server.exe", b"exe"), zip_bytes("cudart64_13.dll", b"cuda")]
            assets = []
            for indice, datos in enumerate(paquetes):
                assets.append({"name": "paquete-%d.zip" % indice, "size": len(datos),
                               "digest": "sha256:" + hashlib.sha256(datos).hexdigest(),
                               "browser_download_url": "https://invalid/paquete-%d.zip" % indice})
            info = {"tag": "b123", "_principal": assets[0], "_cudart": assets[1]}

            class Response(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    self.close()

            with patch.object(motores, "ultima_version", return_value=info), \
                 patch.object(motores.urllib.request, "urlopen", side_effect=[Response(x) for x in paquetes]), \
                 patch.object(motores, "_build_de", return_value="b123"), \
                 patch.object(motores, "usar"), \
                 patch.object(motores, "limpiar_anteriores", return_value=[]):
                resultado = motores._instalar_llama(root, "b123", "13.5")

            destino = root / motores.CARPETA / "llama.cpp" / "b123-cuda13.5"
            self.assertEqual(resultado["status"], "instalado")
            self.assertEqual((destino / "llama-server.exe").read_bytes(), b"exe")
            self.assertEqual((destino / "cudart64_13.dll").read_bytes(), b"cuda")
            self.assertEqual(list(destino.parent.iterdir()), [destino])

    def test_rechaza_enlaces_simbolicos_del_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            buffer = io.BytesIO()
            info = zipfile.ZipInfo("link.dll")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(info, "../escape.dll")
            buffer.seek(0)
            with zipfile.ZipFile(buffer) as archive:
                with self.assertRaises(ValueError):
                    extraer_zip_seguro(archive, root)

    def test_extrae_archivos_normales_dentro_de_la_carpeta(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "instalacion"
            with self._zip([("bin/llama-server.exe", b"motor")]) as archive:
                extraer_zip_seguro(archive, root)
            self.assertEqual((root / "bin" / "llama-server.exe").read_bytes(), b"motor")

    def test_evitar_dos_instalaciones_del_mismo_motor_en_paralelo(self):
        lock = motores_audio._INSTALL_LOCKS["whisper.cpp"]
        with lock, patch.object(motores_audio, "catalogo") as catalogo:
            with self.assertRaises(RuntimeError):
                motores_audio.instalar(Path("."), "whisper.cpp")
        catalogo.assert_not_called()


if __name__ == "__main__":
    unittest.main()
