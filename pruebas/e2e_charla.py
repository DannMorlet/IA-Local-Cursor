import json, subprocess, sys, time
sys.stdout.reconfigure(encoding="utf-8")
p = subprocess.Popen([r"C:\IA\Matick\runtime\python.exe", r"C:\IA\Matick\motor_tal_worker.py", "--dispositivo", sys.argv[1] if len(sys.argv) > 1 else "gpu"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", cwd=r"C:\IA\Matick")
print("LISTO:", json.loads(p.stdout.readline()).get("hardware_nombre"))
msgs = ["ahora cuanto es 23x232 x14 x122 x452 x342", "entonces no puedes multiplicar?", "hola", "hola", "hola", "quien eres", "quien eres", "gracias", "gracias"]
for modo in ("neuronal", "chat"):
    for msg in msgs:
        p.stdin.write(json.dumps({"cmd": "chat", "modo": modo, "mensaje": msg, "imagenes": [], "audio_wav": ""}, ensure_ascii=False) + "\n"); p.stdin.flush()
        r = json.loads(p.stdout.readline())
        print(f"[{modo}] {msg!r} -> ({r.get('fuente')}) {(r.get('respuesta') or r.get('error'))[:140]!r}")
p.stdin.write(json.dumps({"cmd": "salir"}) + "\n"); p.stdin.flush(); p.wait(timeout=30)
