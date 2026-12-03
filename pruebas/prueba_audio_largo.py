import sys, time, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.buki_embedding import BukiEmbeddingGemma2
ref = np.load(r"C:\IA\Matick\pruebas\oraculo_audio_largo.npz")
m = BukiEmbeddingGemma2(); m.cargar()
print("marcas:", m.tokenizador.codificar("<|audio>", especiales=False), m.tokenizador.codificar("<audio|>", especiales=False))
for k in [k[4:] for k in ref.files if k.startswith("wav_")]:
    wav = ref["wav_" + k].tobytes()
    m.embed_audio(wav)
    t0 = time.perf_counter(); v = m.embed_audio(wav).astype(np.float64); dt = (time.perf_counter() - t0) * 1000
    vc = m.embed_audio(wav, "Audio de prueba").astype(np.float64)
    n_tok = sum(s.shape[0] for s in m.audio.codificar(wav)) + 4
    print(f"{k:36s} tokens={n_tok:4d}  coseno={float(v @ ref[k]):.5f}  ctx={float(vc @ ref[k + '+ctx']):.5f}  {dt:.0f} ms")
