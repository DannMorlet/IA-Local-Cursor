import sys, os, io, wave, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
from motor.buki_embedding import BukiAudioGemma4
d = r"C:\IA\Matick\pruebas\pc_prueba\Audio"; os.makedirs(d, exist_ok=True)
def guardar(nombre, x, sr=16000):
    with wave.open(os.path.join(d, nombre), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
guardar("snd1.wav", BukiAudioGemma4.leer_audio(open(r"C:\Windows\Media\Alarm03.wav", "rb").read()))
guardar("snd2.wav", 0.3 * np.sin(2 * np.pi * 440 * np.arange(16000 * 4) / 16000))
guardar("snd3.wav", np.random.default_rng(1).normal(0, 0.2, 16000 * 4))
guardar("snd4.wav", BukiAudioGemma4.leer_audio(open(r"C:\Windows\Media\tada.wav", "rb").read()))
print("ok")
