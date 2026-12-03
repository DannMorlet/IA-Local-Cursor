"""Sólo pruebas: compara contra llama-server de Matick Studio LM (lectura, no es dependencia de Matick)."""
import sys, json, subprocess, time, urllib.request, base64, io, numpy as np
from PIL import Image, ImageDraw
sys.stdout.reconfigure(encoding="utf-8")
SRV = r"C:\IA\Matick Studio LM\Motores de Inferencia\llama.cpp\b12633-cuda13.5\llama-server.exe"
MOD = r"C:\IA\Matick\Embedding Gemma 2\embeddinggemma-2-Q8_0.gguf"
MMP = r"C:\IA\Matick\Embedding Gemma 2\mmproj-embeddinggemma-2-Q8_0.gguf"
def img_b64(color, forma):
    im = Image.new("RGB", (640, 480), color); d = ImageDraw.Draw(im)
    if forma == "circulo": d.ellipse((200, 120, 440, 360), fill=(255, 255, 255))
    if forma == "rayas":
        for x in range(0, 640, 40): d.rectangle((x, 0, x + 18, 480), fill=(0, 0, 0))
    b = io.BytesIO(); im.save(b, "JPEG", quality=90); return base64.b64encode(b.getvalue()).decode()
imgs = {"rojo_circulo": img_b64((200, 30, 30), "circulo"), "azul_rayas": img_b64((30, 60, 200), "rayas"), "verde_liso": img_b64((40, 160, 60), "")}
p = subprocess.Popen([SRV, "-m", MOD, "--mmproj", MMP, "--embeddings", "--pooling", "mean", "-ngl", "99", "-c", "8192", "-b", "2048", "-ub", "2048",
                      "--port", "18778", "--host", "127.0.0.1", "--no-webui"], stdout=subprocess.DEVNULL, stderr=open("oraculo_log.txt", "w"), creationflags=0x08000000)
def post(payload):
    r = urllib.request.Request("http://127.0.0.1:18778/embedding", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    d = json.loads(urllib.request.urlopen(r, timeout=120).read())
    raw = d[0]["embedding"] if isinstance(d, list) else d["data"][0]["embedding"]
    v = np.asarray(raw[0] if isinstance(raw[0], list) else raw, dtype=np.float64)
    return v / np.linalg.norm(v)
res = {}
try:
    for _ in range(300):
        try:
            if urllib.request.urlopen("http://127.0.0.1:18778/health", timeout=1).status == 200: break
        except Exception: time.sleep(0.2)
    for k, b in imgs.items():
        res[k] = post({"input": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}}]}]})
        res[k + "+ctx"] = post({"input": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}}, {"type": "text", "text": "Foto de prueba"}]}]})
    res["txt_ctx"] = post({"content": "Foto de prueba"})
    res["txt_marcas"] = post({"content": "<|image><image|>Foto de prueba"})
finally:
    p.terminate(); p.wait(10)
np.savez("oraculo_vision.npz", **res, **{"img_" + k: np.frombuffer(base64.b64decode(v), dtype=np.uint8) for k, v in imgs.items()})
ks = list(res)
for i in ks:
    print(f"{i:18s}", " ".join(f"{float(res[i] @ res[j]):.3f}" for j in ks))
