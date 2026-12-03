import sys, time, shutil
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from motor.buscador_embedding import IndiceSemanticoPC
idx_dir = Path(r"C:\IA\Matick\pruebas") / "indice_prueba"
shutil.rmtree(idx_dir, ignore_errors=True)
ind = IndiceSemanticoPC(indice_dir=idx_dir)
t0 = time.perf_counter()
r = ind.indexar_carpetas([Path(r"C:\IA\Matick\pruebas") / "pc_prueba"])
print("INDEXAR", {k: r[k] for k in r if k in ("ok","archivos_indexados","fragmentos","nuevos","errores","ms","tiempo_ms")}, f"{(time.perf_counter()-t0)*1000:.0f} ms")
for q in ["cuánto pagué de electricidad", "algoritmo para ordenar una lista en python", "comida mexicana con chocolate", "vacaciones en Monte Albán"]:
    t1 = time.perf_counter()
    res = ind.buscar(q, limite=2)
    hits = res.get("resultados") if isinstance(res, dict) else res
    print(f"[{(time.perf_counter()-t1)*1000:.0f} ms] {q!r} ->", [(Path(h.get("ruta","")).name, round(float(h.get("similitud", h.get("puntuacion", 0))),3)) for h in (hits or [])])
print(ind.motor.disponible()["motor"])
