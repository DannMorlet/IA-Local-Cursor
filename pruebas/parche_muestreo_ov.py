"""Parche único: agrega muestreo con temperatura (entrada `ruido`) a los modelos OpenVINO de NPU y CPU."""
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")


def reemplazar(txt: str, viejo: str, nuevo: str, veces: int, nombre: str) -> str:
    n = txt.count(viejo)
    if n != veces:
        raise SystemExit(f"[{nombre}] esperaba {veces} coincidencias y hay {n}: {viejo[:70]!r}")
    return txt.replace(viejo, nuevo)


for archivo, pref in (("npu_turbo.py", "tal_npu"), ("cpu_nvme.py", "tal_cpu")):
    p = Path(r"C:\IA\Matick\motor") / archivo
    t = p.read_text(encoding="utf-8")
    if "CORTE_LOGIT" in t:
        print(archivo, "ya parchado")
        continue
    t = reemplazar(t, "def forward(self, toks, mask, h0, h1, h2, h3):", "def forward(self, toks, mask, h0, h1, h2, h3, ruido):", 1, archivo)
    t = reemplazar(
        t,
        "                nxt = torch.argmax(self.out(h3), dim=-1).to(torch.int32)\n                return nxt, h0, h1, h2, h3",
        "                lg = self.out(h3)\n"
        "                lg = torch.where(lg < lg.amax(-1, keepdim=True) - CORTE_LOGIT, lg - 1e4, lg)\n"
        "                nxt = torch.argmax(lg + ruido, dim=-1).to(torch.int32)  # ruido=0 -> exacto\n"
        "                return nxt, h0, h1, h2, h3",
        1, archivo)
    t = reemplazar(
        t,
        "            def forward(self, tok, h0, h1, h2, h3):\n                outs = []\n                cur = tok\n                for _ in range(self.pasos):",
        "            def forward(self, tok, h0, h1, h2, h3, ruido):\n                outs = []\n                cur = tok\n                for paso in range(self.pasos):",
        1, archivo)
    t = reemplazar(
        t,
        "                    cur = torch.argmax(self.out(x), dim=-1).to(torch.int32)",
        "                    lg = self.out(x)\n"
        "                    lg = torch.where(lg < lg.amax(-1, keepdim=True) - CORTE_LOGIT, lg - 1e4, lg)\n"
        "                    cur = torch.argmax(lg + ruido[paso : paso + 1], dim=-1).to(torch.int32)",
        1, archivo)
    # Entradas de conversión: prefill (1x258) y ráfaga (DECODE_K x 258)
    ej_pref = re.search(r"torch\.ones\(PREFILL_L, 1\),\n((\s+)torch\.zeros\(1, HIDDEN_SIZE\),\n){4}", t)
    if not ej_pref:
        raise SystemExit(f"[{archivo}] no encontré example_input del prefill")
    ind = ej_pref.group(2)
    t = t[: ej_pref.end()] + f"{ind}torch.zeros(1, 258),\n" + t[ej_pref.end():]
    ej_dec = re.search(r"torch\.tensor\(\[BOS\], dtype=torch\.int32\),\n((\s+)torch\.zeros\(1, HIDDEN_SIZE\),\n){4}", t)
    if not ej_dec:
        raise SystemExit(f"[{archivo}] no encontré example_input de la ráfaga")
    ind = ej_dec.group(2)
    t = t[: ej_dec.end()] + f"{ind}torch.zeros(DECODE_K, 258),\n" + t[ej_dec.end():]
    ocurr = [m for m in re.finditer(r'(\s+)\("h3", ov\.PartialShape\(\[1, HIDDEN_SIZE\]\), ov\.Type\.f32\),\n', t)]
    if len(ocurr) != 2:
        raise SystemExit(f"[{archivo}] esperaba 2 listas input con h3 y hay {len(ocurr)}")
    for m, forma in reversed(list(zip(ocurr, ["[1, 258]", "[DECODE_K, 258]"]))):
        ind = m.group(1).strip("\n")
        t = t[: m.end()] + f'{ind}("ruido", ov.PartialShape({forma}), ov.Type.f32),\n' + t[m.end():]
    # Caché v3 (la firma cambió: no cargar blobs viejos)
    t = t.replace(f"{pref}_v2", f"{pref}_v3")
    # Precalentamiento
    t = reemplazar(t, '"h0": z, "h1": z, "h2": z, "h3": z})\n        self._req_dec.infer({"tok": np.array([BOS], dtype=np.int32), "h0": z, "h1": z, "h2": z, "h3": z})',
                   '"h0": z, "h1": z, "h2": z, "h3": z, "ruido": np.zeros((1, 258), dtype=np.float32)})\n'
                   '        self._req_dec.infer({"tok": np.array([BOS], dtype=np.int32), "h0": z, "h1": z, "h2": z, "h3": z, "ruido": np.zeros((DECODE_K, 258), dtype=np.float32)})',
                   1, archivo)
    # Llamadas del prefill (generar y, en CPU, el embedding de consultas)
    t = re.sub(r'(\{"toks": [^\n]*?"h3": h3)\}', r'\1, "ruido": self._ruido((1, 258), temperatura_actual)}', t)
    t = reemplazar(t, '{"tok": np.array([cur], dtype=np.int32), "h0": h0, "h1": h1, "h2": h2, "h3": h3}',
                   '{"tok": np.array([cur], dtype=np.int32), "h0": h0, "h1": h1, "h2": h2, "h3": h3, "ruido": self._ruido((DECODE_K, 258), temperatura_actual)}',
                   1, archivo)
    # temperatura en generar(); en otras funciones la temperatura es 0 (exacto)
    t = re.sub(r"(    def generar\(\s*self,\s*pregunta: str,\s*limite: int = 220,\s*contexto_largo: str \| None = None,)",
               r"\1 temperatura: float = 0.0,", t, count=1)
    t = re.sub(r"(    def generar\(self, pregunta: str, limite: int = 220, contexto_largo: str \| None = None)\)",
               r"\1, temperatura: float = 0.0)", t, count=1)
    if "temperatura: float = 0.0" not in t:
        raise SystemExit(f"[{archivo}] no pude agregar temperatura a generar()")
    t = re.sub(r"(    def generar\([^)]*\)[^:]*:\n)(\s+)t0 = time\.perf_counter\(\)",
               r"\1\2temperatura_actual = float(temperatura)\n\2t0 = time.perf_counter()", t, count=1)
    # en cualquier otra función que use el prefill, temperatura_actual = 0
    t = t.replace("self._ruido((1, 258), temperatura_actual)", "self._ruido((1, 258), locals().get('temperatura_actual', 0.0))")
    t = t.replace("self._ruido((DECODE_K, 258), temperatura_actual)", "self._ruido((DECODE_K, 258), locals().get('temperatura_actual', 0.0))")
    # helper + import
    t = reemplazar(t, "    def _meta_path(self) -> Path:",
                   "    @staticmethod\n"
                   "    def _ruido(forma: tuple[int, int], temperatura: float) -> np.ndarray:\n"
                   "        \"\"\"T·Gumbel en el host: argmax(logits + ruido) muestrea de softmax(logits/T); T=0 -> ceros (exacto).\"\"\"\n"
                   "        if temperatura <= 0:\n"
                   "            return np.zeros(forma, dtype=np.float32)\n"
                   "        u = np.clip(np.random.random(forma), 1e-9, 1.0 - 1e-9)\n"
                   "        return (-np.log(-np.log(u)) * float(temperatura)).astype(np.float32)\n\n"
                   "    def _meta_path(self) -> Path:", 1, archivo)
    t = t.replace("import numpy as np\n", "import numpy as np\n\nfrom motor.red import CORTE_LOGIT\n", 1)
    p.write_text(t, encoding="utf-8")
    print(archivo, "parchado")
