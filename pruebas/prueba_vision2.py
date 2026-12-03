import sys, time, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.buki_embedding import BukiEmbeddingGemma2
ref = np.load(r"C:\IA\Matick\pruebas\oraculo_vision2.npz")
m = BukiEmbeddingGemma2(); m.cargar()
for k in ("grande_4000x3000", "chica_120x90", "rara_333x1001", "png_alfa_800x600", "icono_matick"):
    img = ref["img_" + k].tobytes()
    m.embed_imagen(img)
    t0 = time.perf_counter(); v = m.embed_imagen(img).astype(np.float64); dt = (time.perf_counter() - t0) * 1000
    vc = m.embed_imagen(img, "Foto de prueba").astype(np.float64)
    from PIL import Image; import io; sz = Image.open(io.BytesIO(img)).size; tw, th = m.vision.tamano_destino(*sz)
    print(f"{k:18s} {sz} -> {tw}x{th} ({tw//48*th//48} tokens)  coseno={float(v @ ref[k]):.5f}  ctx={float(vc @ ref[k + '+ctx']):.5f}  {dt:.0f} ms")
