import struct
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from matick_cloud.enlace_movil import _pcm16le


class EnlaceAudioTest(unittest.TestCase):
    def test_convierte_pcm_estereo_s16le_y_recorta_saturacion(self):
        muestras = [[-2.0, 0.0], [1.0, 0.5]]
        self.assertEqual(struct.unpack("<4h", _pcm16le(muestras)), (-32767, 0, 32767, 16383))

    def test_duplica_mono_para_salida_estereo(self):
        self.assertEqual(struct.unpack("<4h", _pcm16le([0.25, -0.25])), (8191, 8191, -8191, -8191))


if __name__ == "__main__":
    unittest.main()
