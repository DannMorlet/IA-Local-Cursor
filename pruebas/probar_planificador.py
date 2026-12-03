import json, re, sys, torch
sys.path.insert(0, r"C:\IA\Matick")
sys.stdout.reconfigure(encoding="utf-8")
from motor.gguf import cargar_tensores_gguf
from motor.red import BOS, EOS, TalGPU
from motor.matematicas import enmascarar_para_tal, desenmascarar_consulta, parece_matematica, resolver
base = r"C:\IA\ENTRENAR MODELOS\Tal IA\tal_v4_final"
umbral = json.load(open(base + r"\Tal_compilador.json", encoding="utf-8"))["umbral_confianza_mate"]
_, w = cargar_tensores_gguf(base + r"\Tal.gguf")
m = TalGPU.desde_state_dict({k: v.float() for k, v in w.items()}).eval()
def plan(msg):
    tm, mapa = enmascarar_para_tal(msg)
    with torch.inference_mode():
        lg, h = m(torch.tensor([[BOS, *f"Intencion: {tm}\nPlan: ".encode()]]))
        out, pmin = [], 1.0
        for _ in range(200):
            pr = torch.softmax(lg[0, -1], -1); t = int(pr.argmax())
            if t in (BOS, EOS): break
            pmin = min(pmin, float(pr[t])); out.append(t)
            lg, h = m(torch.tensor([[t]]), h)
    g = bytes(out).decode("utf-8", "replace")
    try: d = json.loads(g)
    except Exception: d = {}
    q = desenmascarar_consulta(str(d.get("q") or ""), mapa) if d.get("m") == "mate" else None
    return d.get("m"), q, pmin
charla = ["nos vemos a las 8", "quiero dormir 10 horas jaja", "mi cumpleaños es el 15", "Pues quieor platicar", "sii", "en un gatito :3",
          "tengo 2 gatos y 3 perros", "me compre 4 playeras", "son las 3 de la tarde", "llegue en 40 minutos", "el partido quedo 2 a 1",
          "tengo 25 años", "mi cel es un poco f6", "hola tal", "cuentame un chiste", "estoy pensando en...", "Amm jugamos a adivina que estoy pensando?"]
mate = ["si compro 4 tacos de 18 pesos cuanto pago", "tenia 500 pesos y gaste 185 cuanto me queda", "reparto 120 tacos entre 6 amigos",
        "cuantos minutos hay en 7 horas", "area de un circulo de radio 3", "cuanto vale x si 3x - 7 = 11", "derivada de x al cuadrado",
        "cuanot es 23 x 4", "promedio de 7, 8 y 10"]
for grupo, lista in (("PLÁTICA", charla), ("MATE", mate)):
    print("==", grupo, f"(umbral {umbral})")
    for msg in lista:
        mod, q, p = plan(msg)
        regex = parece_matematica(msg)
        pasa = mod == "mate" and q and p >= umbral and not regex
        print(f"  {'USARÍA' if pasa else '  -   '} regex={str(regex):5} m={mod!s:8} p={p:.3f} q={q!r:28} | {msg}")
