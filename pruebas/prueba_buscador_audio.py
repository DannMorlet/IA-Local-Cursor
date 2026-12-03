import sys, time, shutil, sqlite3, numpy as np
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from motor.buscador_embedding import IndiceSemanticoPC
idx_dir = Path(r"C:\IA\Matick\pruebas\indice_prueba")
shutil.rmtree(idx_dir, ignore_errors=True)
ind = IndiceSemanticoPC(indice_dir=idx_dir)
t0 = time.perf_counter(); r = ind.indexar_carpetas([Path(r"C:\IA\Matick\pruebas\pc_prueba")])
print("INDEXAR", r.get("archivos_indexados"), "archivos", r.get("errores"), f"{(time.perf_counter()-t0)*1000:.0f} ms")
con = sqlite3.connect(ind.db_path)
print("fragmentos de audio:", [(Path(a).name, s) for a, s in con.execute("SELECT a.ruta, f.subtipo FROM fragmentos f JOIN archivos a ON a.id=f.archivo_id WHERE a.tipo='audio'")])
for q in ["sonido de alarma", "tono puro continuo", "ruido blanco de estática", "fanfarria de celebración", "una manzana roja", "receta de mole"]:
    res = ind.buscar(q, limite=3)
    print(f"{q!r:30} ->", [(Path(h['ruta']).name, round(h['similitud'], 3)) for h in res["resultados"]])
