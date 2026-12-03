import json, subprocess, sys, time
sys.stdout.reconfigure(encoding="utf-8")
p = subprocess.Popen([r"C:\IA\Matick\runtime\python.exe", r"C:\IA\Matick\motor_tal_worker.py", "--dispositivo", "gpu"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", cwd=r"C:\IA\Matick")
print("LISTO:", json.loads(p.stdout.readline()).get("hardware_nombre"))
for msg in ['Buscar("una manzana roja")', "cuanto es 2^10", "hola"]:
    t = time.perf_counter()
    p.stdin.write(json.dumps({"cmd": "chat", "modo": "chat", "mensaje": msg, "imagenes": [], "audio_wav": ""}, ensure_ascii=False) + "\n"); p.stdin.flush()
    r = json.loads(p.stdout.readline())
    print(f"--- {msg} ({(time.perf_counter()-t)*1000:.0f} ms, fuente={r.get('fuente')})\n{(r.get('respuesta') or r.get('error'))[:400]}")
p.stdin.write(json.dumps({"cmd": "salir"}) + "\n"); p.stdin.flush(); p.wait(timeout=30)
