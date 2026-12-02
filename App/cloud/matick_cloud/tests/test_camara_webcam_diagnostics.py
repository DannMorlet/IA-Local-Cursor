import sys
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from matick_cloud import camara_webcam


class CamaraWebcamDiagnosticsTest(unittest.TestCase):
    def test_reports_the_directshow_cause_instead_of_only_ffmpeg_summary(self):
        stderr = (
            b"[dshow @ 000001] Could not run graph (Device is busy)\n"
            b"[out#0/image2 @ 000002] Nothing was written into output file because the input stream received no packets.\n"
        )
        detail = camara_webcam._detalle_error_captura(stderr)

        self.assertIn("Device is busy", detail)
        self.assertNotIn("Nothing was written", detail)

    def test_uses_a_safe_fallback_when_ffmpeg_has_no_diagnostic(self):
        self.assertEqual(camara_webcam._detalle_error_captura(b""), "sin detalle")

    def test_captures_a_still_with_opencv_when_directshow_ffmpeg_returns_no_frame(self):
        device = {"nombre": "Web Camera", "orden": 1, "alt_name": ""}
        jpeg = b"\xff\xd8opencv-frame\xff\xd9"
        vivo = SimpleNamespace(
            ultimo_cuadro=lambda **_kwargs: None,
            iniciar_fondo=lambda _datos: False,
        )
        with (
            mock.patch.object(camara_webcam, "VIVO", vivo),
            mock.patch.object(camara_webcam, "estado", return_value=""),
            mock.patch.object(camara_webcam, "_resumen_base", return_value=({"ancho": 1280}, [device], device)),
            mock.patch.object(
                camara_webcam.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=-22, stdout=b"", stderr=b"Error during demuxing: I/O error"),
            ),
            mock.patch.object(camara_webcam, "_capturar_con_opencv", return_value=jpeg, create=True) as capture,
        ):
            result = camara_webcam.cuadro_jpeg(Path("."), ligera=True, espera=3)

        self.assertEqual(result, jpeg)
        self.assertEqual(capture.call_args.args[1], device)
        self.assertEqual(capture.call_args.args[2], 640)

    def test_opencv_stream_command_keeps_the_selected_directshow_device_order(self):
        device = {"nombre": "Web Camera", "orden": 2}

        command = camara_webcam._comando_opencv_worker(device, ancho=960, fps=10, stream=True)

        self.assertIn("--device-index", command)
        self.assertEqual(command[command.index("--device-index") + 1], "2")
        self.assertEqual(command[command.index("--width") + 1], "960")
        self.assertIn("--stream", command)


if __name__ == "__main__":
    unittest.main()
