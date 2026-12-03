import sys, time, shutil
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from motor.buscador_embedding import IndiceSemanticoPC
idx_dir = Path(r"C:\IA\Matick\pruebas\indice_prueba")
shutil.rmtree(idx_dir, ignore_errors=True)
ind = IndiceSemanticoPC(indice_dir=idx_dir)
t0 = time.perf_counter(); r = ind.indexar_carpetas([Path(r"C:\IA\Matick\pruebas\pc_prueba")])
print("INDEXAR", r.get("archivos_indexados"), "archivos", r.get("errores"), f"{(time.perf_counter()-t0)*1000:.0f} ms")
for q in ["un día soleado en el campo con cielo azul", "una manzana roja", "tablero de ajedrez", "factura con el total a pagar", "receta de mole"]:
    t1 = time.perf_counter(); res = ind.buscar(q, limite=3)
    hits = res.get("resultados") if isinstance(res, dict) else res
    print(f"[{(time.perf_counter()-t1)*1000:.0f} ms] {q!r} ->", [(Path(h.get('ruta','')).name, round(float(h.get('similitud', h.get('puntuacion', 0))), 3)) for h in (hits or [])])
res = ind.buscar("", imagen_ruta=r"C:\IA\Matick\pruebas\pc_prueba\Fotos\img002.jpg", limite=2)
hits = res.get("resultados") if isinstance(res, dict) else res
print("buscar por imagen img002 ->", [Path(h.get('ruta','')).name for h in (hits or [])])
