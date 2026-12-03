"""Evaluación sintética de respuestas generadas, independiente de la pérdida de ajuste."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLITICA_PATH = ROOT / "docs" / "UMBRAL-CANDIDATO-TAL.json"
BENCHMARK_PATH = ROOT / "motor" / "evaluacion_sintetica.json"


def sha256_archivo(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest()


def cargar_criterios() -> tuple[dict, list[dict], str, str]:
    politicas_raw = POLITICA_PATH.read_bytes()
    benchmark_raw = BENCHMARK_PATH.read_bytes()
    politica = json.loads(politicas_raw.decode("utf-8"))
    benchmark = json.loads(benchmark_raw.decode("utf-8"))
    benchmark_sha = hashlib.sha256(benchmark_raw).hexdigest()
    if str(politica.get("benchmark_sha256", "")).casefold() != benchmark_sha.casefold():
        raise ValueError("Cambió el banco de respuestas desde que se fijaron los umbrales.")
    if politica.get("benchmark_version") != benchmark.get("version"):
        raise ValueError("La versión del banco de respuestas no coincide con los umbrales.")
    if not benchmark.get("casos"):
        raise ValueError("El banco sintético de calidad no contiene casos.")
    return politica, benchmark["casos"], hashlib.sha256(politicas_raw).hexdigest(), benchmark_sha


def _palabras(texto: str) -> list[str]:
    normal = unicodedata.normalize("NFKD", str(texto).casefold())
    sin_acentos = "".join(c for c in normal if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9ñ]+", sin_acentos)


def f1_palabras(generada: str, referencia: str) -> float:
    a, b = Counter(_palabras(generada)), Counter(_palabras(referencia))
    comunes = sum((a & b).values())
    if not a and not b:
        return 1.0
    if not a or not b or comunes == 0:
        return 0.0
    precision = comunes / sum(a.values())
    recall = comunes / sum(b.values())
    return 2 * precision * recall / (precision + recall)


def _generar(modelo, pregunta: str, limite: int) -> tuple[str, bool]:
    import torch
    from motor.red import BOS, EOS, decodificar_bytes_seguros

    prefijo = ("Pregunta: " + pregunta.strip() + "\nTal: ").encode("utf-8")[:4095]
    device = next(modelo.parameters()).device
    with torch.inference_mode():
        tokens = torch.tensor([[BOS, *prefijo]], dtype=torch.long, device=device)
        salida, estado = modelo(tokens)
        bytes_salida: list[int] = []
        for _ in range(limite):
            token = int(salida[0, -1].argmax().item())
            if token in (BOS, EOS) or (len(bytes_salida) >= 12 and all(x == token for x in bytes_salida[-12:])):
                break
            bytes_salida.append(token)
            siguiente = torch.tensor([[token]], dtype=torch.long, device=device)
            salida, estado = modelo(siguiente, estado)
    try:
        return decodificar_bytes_seguros(bytes_salida, hasta_limite=limite).strip(), True
    except (UnicodeDecodeError, ValueError):
        return bytes(bytes_salida).decode("utf-8", errors="ignore").strip(), False


def _cargar_modelo(path: Path):
    import torch
    from motor.gguf import cargar_tensores_gguf
    from motor.red import TalGPU

    _, pesos = cargar_tensores_gguf(Path(path), validar_arquitectura=True)
    return TalGPU.desde_state_dict(pesos, torch.device("cpu")).eval()


def evaluar_respuestas(
    modelo_base: Path,
    candidato: Path,
    perdida_mejoro: bool,
    limite: int = 40,
    casos_usuario: list[dict] | None = None,
    holdout_sha256: str | None = None,
) -> dict:
    """Compara el banco público y un holdout del proyecto sin guardar su texto."""
    import torch

    politica, casos, politica_sha, benchmark_sha = cargar_criterios()
    casos_usuario = list(casos_usuario or [])
    for caso in casos_usuario:
        if (not isinstance(caso, dict) or not isinstance(caso.get("pregunta"), str)
                or not isinstance(caso.get("referencia"), str)
                or not caso["pregunta"].strip() or not caso["referencia"].strip()):
            raise ValueError("El holdout debe contener preguntas y respuestas no vacías.")

    hilos_previos = torch.get_num_threads()
    torch.set_num_threads(max(1, min(2, torch.get_num_threads())))
    try:
        base = _cargar_modelo(modelo_base)
        salidas_base = [_generar(base, caso["pregunta"], limite) for caso in casos]
        salidas_holdout_base = [_generar(base, caso["pregunta"], limite) for caso in casos_usuario]
        del base
        ajustado = _cargar_modelo(candidato)
        salidas_candidato = [_generar(ajustado, caso["pregunta"], limite) for caso in casos]
        salidas_holdout_candidato = [_generar(ajustado, caso["pregunta"], limite) for caso in casos_usuario]
        del ajustado
    finally:
        if torch.get_num_threads() != hilos_previos:
            torch.set_num_threads(hilos_previos)

    filas = []
    for caso, (texto_base, utf8_base), (texto_candidato, utf8_candidato) in zip(casos, salidas_base, salidas_candidato):
        filas.append({
            "pregunta": caso["pregunta"], "referencia": caso["referencia"],
            "respuesta_base": texto_base, "respuesta_candidato": texto_candidato,
            "f1_base": f1_palabras(texto_base, caso["referencia"]),
            "f1_candidato": f1_palabras(texto_candidato, caso["referencia"]),
            "base_utf8_valido": utf8_base, "candidato_utf8_valido": utf8_candidato,
        })

    def puntuaciones(salidas, referencias):
        if not referencias:
            return [], 0.0, True
        valores = [f1_palabras(texto, ref) for (texto, _valido), ref in zip(salidas, referencias)]
        no_vacias = sum(bool(texto.strip()) for texto, _valido in salidas)
        utf8_ok = all(valido for _texto, valido in salidas)
        return valores, no_vacias / len(referencias), utf8_ok

    f1_base_publico = [fila["f1_base"] for fila in filas]
    f1_candidato_publico = [fila["f1_candidato"] for fila in filas]
    refs_holdout = [caso["referencia"] for caso in casos_usuario]
    f1_base_usuario, no_vacias_base_usuario, utf8_base_usuario = puntuaciones(salidas_holdout_base, refs_holdout)
    f1_candidato_usuario, no_vacias_usuario, utf8_usuario = puntuaciones(salidas_holdout_candidato, refs_holdout)
    cantidad_total = len(casos) + len(casos_usuario)
    base_f1 = (sum(f1_base_publico) + sum(f1_base_usuario)) / cantidad_total
    candidato_f1 = (sum(f1_candidato_publico) + sum(f1_candidato_usuario)) / cantidad_total
    no_vacias = (
        sum(bool(x["respuesta_candidato"].strip()) for x in filas)
        + no_vacias_usuario * len(casos_usuario)
    ) / cantidad_total
    utf8_ok = all(x["candidato_utf8_valido"] for x in filas) and utf8_usuario
    tolerancia = float(politica["tolerancia_regresion_f1"])
    minimo_f1 = float(politica["min_candidato_f1"])
    minimo_no_vacias = float(politica["min_respuestas_no_vacias"])
    minimo_holdout = int(politica["min_preguntas_holdout_usuario"])
    f1_publico_base = sum(f1_base_publico) / len(casos)
    f1_publico_candidato = sum(f1_candidato_publico) / len(casos)
    f1_usuario_base = sum(f1_base_usuario) / len(casos_usuario) if casos_usuario else 0.0
    f1_usuario_candidato = sum(f1_candidato_usuario) / len(casos_usuario) if casos_usuario else 0.0
    sin_regresion_publica = f1_publico_candidato >= f1_publico_base - tolerancia
    sin_regresion_usuario = bool(casos_usuario) and f1_usuario_candidato >= f1_usuario_base - tolerancia
    sin_regresion = sin_regresion_publica and sin_regresion_usuario
    pasa = bool(
        perdida_mejoro and candidato_f1 >= minimo_f1
        and len(casos_usuario) >= minimo_holdout
        and sin_regresion and no_vacias >= minimo_no_vacias and utf8_ok
    )
    return {
        "schema": 1,
        "evaluado_utc": datetime.now(timezone.utc).isoformat(),
        "banco_version": politica["benchmark_version"],
        "banco_sha256": benchmark_sha,
        "criterios_sha256": politica_sha,
        "criterios_creados": politica["created"],
        "modelo_base_sha256": sha256_archivo(Path(modelo_base)),
        "candidato_sha256": sha256_archivo(Path(candidato)),
        "metrica": politica["metric"],
        "perdida_validacion_mejoro": bool(perdida_mejoro),
        "f1_base": base_f1,
        "f1_candidato": candidato_f1,
        "delta_f1": candidato_f1 - base_f1,
        "f1_banco_publico_base": f1_publico_base,
        "f1_banco_publico_candidato": f1_publico_candidato,
        "holdout_usuario": {
            "sha256": holdout_sha256,
            "preguntas": len(casos_usuario),
            "f1_base": f1_usuario_base if casos_usuario else None,
            "f1_candidato": f1_usuario_candidato if casos_usuario else None,
            "delta_f1": f1_usuario_candidato - f1_usuario_base if casos_usuario else None,
            "respuestas_no_vacias_base": no_vacias_base_usuario,
            "respuestas_no_vacias_candidato": no_vacias_usuario,
            "utf8_valido_base": utf8_base_usuario,
            "utf8_valido_candidato": utf8_usuario,
        },
        "respuestas_no_vacias": no_vacias,
        "utf8_valido": utf8_ok,
        "umbrales": {
            "f1_minimo": minimo_f1,
            "tolerancia_regresion_f1": tolerancia,
            "respuestas_no_vacias_minimo": minimo_no_vacias,
            "min_preguntas_holdout_usuario": minimo_holdout,
        },
        "sin_regresion": sin_regresion,
        "sin_regresion_banco_publico": sin_regresion_publica,
        "sin_regresion_holdout_usuario": sin_regresion_usuario,
        "aprobado": pasa,
        "filas": filas,
    }
