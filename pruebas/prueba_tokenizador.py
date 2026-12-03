import sys, time
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.buki_embedding import leer_metadatos_gguf, TokenizadorGemma4, MODELO_DEFAULT
t0=time.perf_counter(); meta = leer_metadatos_gguf(MODELO_DEFAULT); tk = TokenizadorGemma4(meta); print(f"tokenizador listo en {time.perf_counter()-t0:.2f}s")
ref = r"C:\IA\Matick\pruebas\referencia"
inp = open(ref + r"\ggml-vocab-gemma-4.gguf.inp", encoding="utf-8").read().split("\n__ggml_vocab_test__\n")
out = open(ref + r"\ggml-vocab-gemma-4.gguf.out", encoding="utf-8").read().split("\n")
ok = 0
for i, (texto, esperado) in enumerate(zip(inp, out)):
    got = tk.codificar(texto, especiales=False, parsear_especiales=False)
    exp = [int(v) for v in esperado.split()]
    if got == exp: ok += 1
    else: print("FALLA", i, repr(texto[:60]), "\n  esperado", exp[:20], "\n  obtenido", got[:20])
print(f"{ok}/{min(len(inp),len(out))} casos exactos")
