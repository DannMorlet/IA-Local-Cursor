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
esperado = {"cuánto pagué de electricidad": "recibo_cfe_octubre.txt", "algoritmo para ordenar una lista en python": "ordenar.py",
            "comida mexicana con chocolate": "mole_poblano.md", "vacaciones en Monte Albán": "itinerario_oaxaca.txt",
            "un día soleado en el campo con cielo azul": "img001.jpg", "una manzana roja": "img002.jpg", "tablero de ajedrez": "img003.jpg",
            "imagen de una factura": "img004.jpg", "ruido blanco de estática": "snd3.wav", "fanfarria de celebración": "snd4.wav",
            "tono puro continuo": "snd2.wav", "sonido de alarma": "snd1.wav"}
ok = 0
for q, e in esperado.items():
    res = ind.buscar(q, limite=3)["resultados"]
    top = [Path(h["ruta"]).name for h in res]
    ok += top[0] == e
    print(f"{'OK ' if top[0] == e else ('~  ' if e in top else 'NO ')} {q!r:45} -> {top}")
print(f"{ok}/{len(esperado)} en primer lugar")
