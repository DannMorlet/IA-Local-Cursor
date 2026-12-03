"""Procesamiento de audio PCM16 y VAD para Tal v2."""

from __future__ import annotations

import io
import wave
import numpy as np


def validar_pcm16(datos: bytes) -> dict:
    """Valida encabezado WAV PCM16 mono o estéreo y duración efectiva sin aceptar archivos truncados."""
    with wave.open(io.BytesIO(datos)) as w:
        sw = w.getsampwidth()
        ch = w.getnchannels()
        fr = w.getframerate()
        nf = w.getnframes()
        if sw != 2 or ch not in (1, 2) or not 0 < nf <= fr * 10:
            raise ValueError("Usa PCM de 16 bits y hasta diez segundos.")
        crudo = w.readframes(nf)
        if len(crudo) != nf * sw * ch:
            raise ValueError("Archivo WAV truncado respecto al conteo de tramas declarado.")
        arr = np.frombuffer(crudo, dtype="<i2").reshape(-1, ch).mean(axis=1)
    return {"canales": ch, "rate": fr, "tramas": nf, "duracion_s": round(nf / fr, 4), "muestras": arr}


def detectar_segmentos_voz(muestras: np.ndarray, rate: int, pausa_max_ms: float = 250.0) -> list[tuple[float, float]]:
    """Detecta segmentos con actividad vocal fusionando pausas breves para no cortar consonantes."""
    if len(muestras) < 160:
        return []
    win = max(80, int(rate * 0.02))
    hop = max(40, win // 2)
    energias = []
    tiempos = []
    for i in range(0, len(muestras) - win + 1, hop):
        rms = float(np.sqrt(np.mean(muestras[i : i + win] ** 2)))
        energias.append(rms)
        tiempos.append(i / rate)
    if not energias or max(energias) < 60.0:
        return []
    umbral = max(50.0, max(energias) * 0.08)
    segs: list[list[float]] = []
    for t, e in zip(tiempos, energias):
        if e >= umbral:
            if not segs or (t - segs[-1][1]) * 1000.0 > pausa_max_ms:
                segs.append([round(t, 3), round(t + win / rate, 3)])
            else:
                segs[-1][1] = round(t + win / rate, 3)
    return [(a, b) for a, b in segs]


def rasgos(datos: bytes) -> np.ndarray:
    info = validar_pcm16(datos)
    x = info["muestras"]
    rate = info["rate"]
    x = np.interp(np.arange(0, len(x), rate / 8000), np.arange(len(x)), x)
    if len(x) < 256 or np.max(np.abs(x)) < 60:
        raise ValueError("Audio insuficiente.")
    frames = np.lib.stride_tricks.sliding_window_view(x, 256)[::80]
    energy = np.sqrt((frames ** 2).mean(axis=1))
    active = np.flatnonzero(energy > energy.max() * 0.07)
    frames = frames[active[0] : active[-1] + 1]
    power = np.abs(np.fft.rfft(frames * np.hanning(256)))[:, 1:].reshape(len(frames), 32, 4).mean(axis=2)
    feat = np.log1p(100 * power / max(1, power.max()))
    stretched = np.stack([np.interp(np.linspace(0, len(frames) - 1, 24), np.arange(len(frames)), v) for v in feat.T])
    return stretched.flatten().astype("float32")
