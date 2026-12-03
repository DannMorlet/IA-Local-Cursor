import json, subprocess, sys, time
sys.stdout.reconfigure(encoding="utf-8")
disp = sys.argv[1]
t0 = time.perf_counter()
p = subprocess.Popen([r"C:\IA\Matick\runtime\python.exe", r"C:\IA\Matick\motor_tal_worker.py", "--dispositivo", disp],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", cwd=r"C:\IA\Matick")
linea = p.stdout.readline()
if not linea:
    print("FALLÓ AL CARGAR:", p.stderr.read()[-1500:]); sys.exit(1)
print(f"== {disp.upper()} listo en {time.perf_counter()-t0:.1f}s:", json.loads(linea).get("hardware_nombre"))
msgs = ["hola", "hola", "hola", "Pues quieor platicar", "sii", "Amm jugamos a adivina que estoy pensando?", "en un gatito :3", "gracias", "gracias",
        "cuamnto es raiz cuadrada de 374923", "rece dividido en 334?", "si compro 4 tacos de 18 pesos cuanto pago", "promedio de 7, 8 y 10",
        "mi cumpleaños es el 15", "nos vemos a las 8", "quien eres"]
for msg in msgs:
    p.stdin.write(json.dumps({"cmd": "chat", "modo": "chat", "mensaje": msg, "imagenes": [], "audio_wav": ""}, ensure_ascii=False) + "\n"); p.stdin.flush()
    r = json.loads(p.stdout.readline())
    print(f"  {msg!r:48} -> [{(r.get('fuente') or '')[:28]}] {(r.get('respuesta') or r.get('error') or '').replace(chr(10), ' ')[:120]}")
p.stdin.write(json.dumps({"cmd": "salir"}) + "\n"); p.stdin.flush(); p.wait(timeout=60)
