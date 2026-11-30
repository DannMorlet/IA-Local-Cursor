"""Identifica un numeral aislado en PCM mono o estéreo de 16 bits."""
import base64
import io
from pathlib import Path
import sys
import wave

import numpy as np


def rasgos(datos):
    with wave.open(io.BytesIO(datos)) as w:
        if w.getsampwidth()!=2 or w.getnchannels() not in (1,2) or not 0 < w.getnframes() <= w.getframerate()*10:
            raise ValueError("Usa PCM de 16 bits y hasta diez segundos.")
        x=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,w.getnchannels()).mean(axis=1)
        rate=w.getframerate()
    x=np.interp(np.arange(0,len(x),rate/8000),np.arange(len(x)),x)
    if len(x)<256 or np.max(np.abs(x))<60:
        raise ValueError("Audio insuficiente.")
    frames=np.lib.stride_tricks.sliding_window_view(x,256)[::80]
    energy=np.sqrt((frames**2).mean(axis=1))
    active=np.flatnonzero(energy>energy.max()*.07)
    frames=frames[active[0]:active[-1]+1]
    power=np.abs(np.fft.rfft(frames*np.hanning(256)))[:,1:].reshape(len(frames),32,4).mean(axis=2)
    feat=np.log1p(100*power/max(1,power.max()))
    stretched=np.stack([np.interp(np.linspace(0,len(frames)-1,24),np.arange(len(frames)),v) for v in feat.T])
    return stretched.flatten().astype("float32")


if __name__=="__main__":
    import torch
    sys.path.insert(0,r"C:\IA\ENTRENAR MODELOS\Tal IA")
    from exportar_tal_gguf import cargar_tensores_gguf
    try:
        _,net=cargar_tensores_gguf(Path(sys.argv[1]))
        x=torch.tensor(rasgos(base64.b64decode(sys.stdin.read().strip(),validate=True)))
        h=torch.relu(net["digitos.0.weight"]@x+net["digitos.0.bias"])
        prob=(net["digitos.2.weight"]@h+net["digitos.2.bias"]).softmax(0)
        print(str(int(prob.argmax())) if prob.max()>.90 else "No distingo el numeral.")
    except (ValueError, wave.Error, EOFError):
        print("Usa una grabación WAV PCM de un solo numeral.")
