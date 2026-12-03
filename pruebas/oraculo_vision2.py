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
def foto(w, h, semilla, fmt="JPEG"):
    rng = np.random.default_rng(semilla)
    base = np.linspace(0, 255, w)[None, :, None] * rng.random(3)[None, None, :] + np.linspace(0, 255, h)[:, None, None] * rng.random(3)[None, None, :]
    arr = np.clip(base * 0.5 + rng.normal(0, 25, (h, w, 3)), 0, 255).astype(np.uint8)
    im = Image.fromarray(arr)
    d = ImageDraw.Draw(im); d.ellipse((w // 4, h // 4, 3 * w // 4, 3 * h // 4), outline=(255, 255, 0), width=max(2, w // 60))
    if fmt == "PNG":
        im = im.convert("RGBA"); im.putalpha(180)
    b = io.BytesIO(); im.save(b, fmt); return base64.b64encode(b.getvalue()).decode()
imgs = {"grande_4000x3000": foto(4000, 3000, 1), "chica_120x90": foto(120, 90, 2), "rara_333x1001": foto(333, 1001, 3), "png_alfa_800x600": foto(800, 600, 4, "PNG"), "icono_matick": base64.b64encode(open(r"C:\IA\Matick\web\matick-icon.png", "rb").read()).decode()}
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
finally:
    p.terminate(); p.wait(10)
np.savez("oraculo_vision2.npz", **res, **{"img_" + k: np.frombuffer(base64.b64decode(v), dtype=np.uint8) for k, v in imgs.items()})
ks = list(res)
for i in ks:
    print(f"{i:18s}", " ".join(f"{float(res[i] @ res[j]):.3f}" for j in ks))
