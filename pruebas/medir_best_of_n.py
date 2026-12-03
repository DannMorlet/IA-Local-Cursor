"""Mide Best-of-N del compilador mate contra la línea base voraz (plan maestro, ítems 0110, 0111 y 0199).

Uso:
    ..\\Matick-Local\\runtime\\python.exe pruebas\\medir_best_of_n.py [--n 32] [--limite 0]
    ..\\Matick-Local\\runtime\\python.exe pruebas\\medir_best_of_n.py --rejugar   # solo re-evalúa decidir()

Escribe el detalle por problema en `pruebas/resultados/best_of_n_v4.json`. `--rejugar` usa ese
archivo y no vuelve a generar, para probar reglas de `motor.votacion.decidir` en segundos.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

VAL = ROOT / "pruebas" / "referencia" / "mate_val_v4.jsonl"
SALIDA = ROOT / "pruebas" / "resultados" / "best_of_n_v4.json"


def ruta_modelo() -> Path:
    cfg = json.loads((ROOT / "matick.local.json").read_text(encoding="utf-8"))
    return (ROOT / cfg["modelDir"] / "Tal.gguf").resolve()


def pass_at_k(n: int, c: int, k: int) -> float:
    """Estimador insesgado: probabilidad de que al menos una de k muestras sea correcta."""
    return 1.0 if n - c < k else 1.0 - comb(n - c, k) / comb(n, k)


def generar(args: argparse.Namespace) -> list[dict]:
    import torch

    from motor.gguf import cargar_tensores_gguf
    from motor.matematicas import _AYUDA, _intentar, enmascarar_para_tal, resolver
    from motor.muestreo_lotes import muestrear_planes_mate
    from motor.red import TalGPU
    from motor.votacion import agrupar, consulta_representante, nucleo_resultado

    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    gguf = ruta_modelo()
    _, state = cargar_tensores_gguf(gguf, validar_arquitectura=True)
    modelo = TalGPU.desde_state_dict(state, dev).eval()
    print(f"Modelo {gguf} en {dev}")

    cache: dict[str, str | None] = {}

    def resolver_q(q: str) -> str | None:
        if q not in cache:
            r = _intentar(lambda: resolver(q, fuerte=True), args.segundos_sympy)
            t = (r or {}).get("texto")
            cache[q] = None if not t or t == _AYUDA else t
        return cache[q]

    datos = [json.loads(l) for l in VAL.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.limite:
        datos = datos[: args.limite]
    filas, t0, t_gen = [], time.perf_counter(), 0.0
    for i, d in enumerate(datos):
        oro_q = json.loads(d["plan"])["q"]
        oro_txt = resolver_q(oro_q)
        tm, mapa = enmascarar_para_tal(d["intencion"])
        tg = time.perf_counter()
        m = muestrear_planes_mate(modelo, tm, n=args.n, semilla=i)
        if dev.type == "cuda":
            torch.cuda.synchronize()
        t_gen += time.perf_counter() - tg
        v = agrupar(m.candidatos, mapa, resolver_q, m.logp_cabecera)
        oro_clave = nucleo_resultado(oro_txt) if oro_txt else None
        filas.append({
            "intencion": d["intencion"],
            "oro_q": oro_q,
            "oro_clave": oro_clave,
            "logp_cabecera": v.logp_cabecera,
            "n_total": v.n_total,
            "n_invalidos": v.n_invalidos,
            "grupos": [
                {"clave": g.clave, "votos": g.votos, "logp_max": g.logp_max,
                 "incluye_voraz": g.incluye_voraz, "q": consulta_representante(g)}
                for g in v.grupos
            ],
        })
        if (i + 1) % 25 == 0:
            print(f"  {i + 1}/{len(datos)} · {time.perf_counter() - t0:.0f}s")
    print(f"Generación: {t_gen:.1f}s en GPU para {len(datos)}×{args.n} muestras "
          f"({len(datos) * args.n / max(t_gen, 1e-9):.0f} consultas/s)")
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(json.dumps({"n": args.n, "modelo": str(gguf), "filas": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
    return filas


def informe(filas: list[dict], n: int) -> None:
    from motor.votacion import Grupo, Votacion, decidir

    validas = [f for f in filas if f["oro_clave"]]
    print(f"\nProblemas: {len(filas)} · con respuesta de referencia calculable: {len(validas)}")

    def correcto(f: dict, g: dict | Grupo | None) -> bool:
        clave = g["clave"] if isinstance(g, dict) else (g.clave if g else None)
        return clave is not None and clave == f["oro_clave"]

    voraz = sum(correcto(f, next((g for g in f["grupos"] if g["incluye_voraz"]), None)) for f in validas)
    mayoria = sum(correcto(f, f["grupos"][0] if f["grupos"] else None) for f in validas)
    print(f"Voraz (rama T=0)          : {voraz}/{len(validas)}")
    print(f"Mayoría simple de {n:<3}     : {mayoria}/{len(validas)}")
    for k in (1, 4, 8, 16, 32):
        if k <= n:
            c = [next((g["votos"] for g in f["grupos"] if correcto(f, g)), 0) for f in validas]
            p = sum(pass_at_k(n, ci, k) for ci in c) / len(validas)
            print(f"pass@{k:<3} (cobertura)     : {p * 100:5.1f} %")

    try:
        aciertos = respondidas = 0
        for f in validas:
            v = Votacion(
                grupos=[Grupo(clave=g["clave"], consultas=[g["q"]] * g["votos"], votos=g["votos"],
                              logp_max=g["logp_max"], incluye_voraz=g["incluye_voraz"]) for g in f["grupos"]],
                n_total=f["n_total"], n_invalidos=f["n_invalidos"], logp_cabecera=f["logp_cabecera"],
            )
            g = decidir(v)
            if g is not None:
                respondidas += 1
                aciertos += correcto(f, g)
        prec = aciertos / max(respondidas, 1)
        print(f"decidir(): responde {respondidas}/{len(validas)} "
              f"(cobertura {respondidas / len(validas) * 100:.1f} %) · precisión {prec * 100:.1f} % · aciertos {aciertos}")
    except NotImplementedError:
        print("decidir(): todavía sin implementar (TODO(human) en motor/votacion.py)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=32)
    ap.add_argument("--limite", type=int, default=0, help="0 = los 361 problemas")
    ap.add_argument("--segundos-sympy", type=float, default=8.0)
    ap.add_argument("--rejugar", action="store_true")
    args = ap.parse_args()
    if args.rejugar:
        datos = json.loads(SALIDA.read_text(encoding="utf-8"))
        informe(datos["filas"], datos["n"])
    else:
        informe(generar(args), args.n)


if __name__ == "__main__":
    main()
