from pathlib import Path

for f in ("npu_turbo.py", "cpu_nvme.py"):
    p = Path(r"C:\IA\Matick\motor") / f
    lineas = p.read_text(encoding="utf-8").split("\n")
    funcion = ""
    for i, ln in enumerate(lineas):
        if ln.lstrip().startswith("def "):
            funcion = ln.strip()
        if "locals().get('temperatura_actual', 0.0)" in ln:
            reemplazo = "temperatura_actual" if funcion.startswith("def generar") else "0.0"
            lineas[i] = ln.replace("locals().get('temperatura_actual', 0.0)", reemplazo)
    p.write_text("\n".join(lineas), encoding="utf-8")
    print(f, "limpio")
