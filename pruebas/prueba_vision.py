import sys, time, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.buki_embedding import BukiEmbeddingGemma2
ref = np.load(r"C:\IA\Matick\pruebas\oraculo_vision.npz")
m = BukiEmbeddingGemma2(); m.cargar()
tk = m.tokenizador
print("tokens marca:", tk.codificar("<|image>", especiales=False), tk.codificar("<image|>", especiales=False))
for k in ("rojo_circulo", "azul_rayas", "verde_liso"):
    img = ref["img_" + k].tobytes()
    t0 = time.perf_counter()
    v = m.embed_imagen(img).astype(np.float64)
    dt = (time.perf_counter() - t0) * 1000
    vc = m.embed_imagen(img, "Foto de prueba").astype(np.float64)
    print(f"{k:14s} sin ctx coseno={float(v @ ref[k]):.5f}   con ctx coseno={float(vc @ ref[k + '+ctx']):.5f}   {dt:.0f} ms  tokens_img={m.vision.tamano_destino(640,480)}")
v = m.embed_texto("<|image><image|>Foto de prueba").astype(np.float64)
print("texto con marcas coseno=", round(float(v @ ref["txt_marcas"]), 5))
