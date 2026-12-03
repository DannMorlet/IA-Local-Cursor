"""Sólo pruebas: compara contra llama-server de Matick Studio LM (lectura, no es dependencia de Matick)."""
import sys, json, subprocess, time, urllib.request, base64, io, wave, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.buki_embedding import BukiAudioGemma4
SRV = r"C:\IA\Matick Studio LM\Motores de Inferencia\llama.cpp\b12633-cuda13.5\llama-server.exe"
MOD = r"C:\IA\Matick\Embedding Gemma 2\embeddinggemma-2-Q8_0.gguf"
MMP = r"C:\IA\Matick\Embedding Gemma 2\mmproj-embeddinggemma-2-Q8_0.gguf"
def wav16(x):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()
fuentes = {}
for n in ["tada.wav", "chimes.wav", "Alarm01.wav", "Windows Notify System Generic.wav"]:
    try: fuentes[n] = wav16(BukiAudioGemma4.leer_audio(open(r"C:\Windows\Media\\" + n, "rb").read()))
    except Exception as e: print("omitido", n, e)
t = np.arange(16000 * 5) / 16000
fuentes["tono_440_5s"] = wav16(0.3 * np.sin(2 * np.pi * 440 * t))
fuentes["ruido_2s"] = wav16(np.random.default_rng(0).normal(0, 0.1, 32000))
fuentes["barrido_8s"] = wav16(0.3 * np.sin(2 * np.pi * (200 + 300 * np.arange(128000) / 16000) * np.arange(128000) / 16000))
p = subprocess.Popen([SRV, "-m", MOD, "--mmproj", MMP, "--embeddings", "--pooling", "mean", "-ngl", "99", "-c", "8192", "-b", "2048", "-ub", "2048",
                      "--port", "18779", "--host", "127.0.0.1", "--no-webui"], stdout=subprocess.DEVNULL, stderr=open("oraculo_audio_log.txt", "w"), creationflags=0x08000000)
def post(payload):
    r = urllib.request.Request("http://127.0.0.1:18779/embedding", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    d = json.loads(urllib.request.urlopen(r, timeout=120).read())
    raw = d[0]["embedding"] if isinstance(d, list) else d["data"][0]["embedding"]
    v = np.asarray(raw[0] if isinstance(raw[0], list) else raw, dtype=np.float64)
    return v / np.linalg.norm(v)
res = {}
try:
    for _ in range(300):
        try:
            if urllib.request.urlopen("http://127.0.0.1:18779/health", timeout=1).status == 200: break
        except Exception: time.sleep(0.2)
    for k, b in fuentes.items():
        b64 = base64.b64encode(b).decode()
        res[k] = post({"input": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": b64, "format": "wav"}}]}]})
        res[k + "+ctx"] = post({"input": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": b64, "format": "wav"}}, {"type": "text", "text": "Audio de prueba"}]}]})
finally:
    p.terminate(); p.wait(10)
np.savez("oraculo_audio.npz", **res, **{"wav_" + k: np.frombuffer(v, dtype=np.uint8) for k, v in fuentes.items()})
print("referencias:", len(res))
