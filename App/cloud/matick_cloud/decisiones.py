"""Matick Decisions API — implementación local y compatible con Google Gemini Decisions API (gemini-decision-1).

Evalúa hasta 1,000 preguntas cerradas independientes contra una misma entrada en una sola pasada,
con 0 tokens de salida (output_tokens = 0) y probabilidades calibradas:
  1. «noul» (o «si_no»): condición binaria Sí/No → probability (0.01–0.99), decision (bool), label ("yes"|"no").
  2. «choice» (o «eleccion»): elección entre 2 a 255 opciones → top_choice, confidence, probabilities por opción.
  3. «score» (o «rubrica»): calificación en rúbrica ordenada (2 a 255 niveles) → expected_score, top_level, probabilities.

Motor local por defecto: Embedding Gemma 2 (vectores de 768 dimensiones en lotes + softmax calibrado con temperatura),
con señal léxico-morfológica combinada para distinguir matices y negaciones.
"""
from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

MAX_PREGUNTAS = 1000
MAX_OPCIONES = 255
TEMPERATURA = 0.075
_STOP = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al", "en", "con", "por", "para",
    "que", "se", "su", "sus", "es", "son", "fue", "como", "mas", "pero", "este", "esta", "estos", "estas",
    "ese", "esa", "cual", "quien", "donde", "cuando", "sobre", "entre", "the", "and", "for", "with", "this",
}
_NEGACIONES = re.compile(r"\b(?:no|nunca|jamas|sin|ningun[oa]?|tampoco|falso|ausente|not|never|without|none)\b")


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _tokens_aprox(texto: str) -> int:
    return max(1, (len(texto or "") + 3) // 4)


def _clamp(v: float, lo: float = 0.01, hi: float = 0.99) -> float:
    return round(max(lo, min(hi, v)), 4)


def _raices(texto: str) -> set[str]:
    """Extrae raíces morfológicas (español/inglés) para que «rota/roto» o «reemplazo/reemplazos» coincidan."""
    palabras = [w for w in re.findall(r"[a-z0-9]{3,}", _norm(texto)) if w not in _STOP]
    out: set[str] = set()
    for w in palabras:
        out.add(w)
        base = re.sub(r"(?:ciones|siones|miento|mientos|mente|idades|idad|ando|iendo|ados|adas|idos|idas|es|os|as|o|a|s)$", "", w)
        if len(base) >= 3:
            out.add(base)
        if len(w) >= 5:
            out.add(w[:5])
    return out


def _afinidad_lexica(entrada: str, candidato: str) -> float:
    r_e = _raices(entrada)
    r_c = _raices(candidato)
    if not r_e or not r_c:
        return 0.0
    coincidencias = len(r_e & r_c)
    return coincidencias / max(1.0, min(len(r_c), 8) ** 0.75)


def _softmax(valores: list[float], temp: float = TEMPERATURA) -> list[float]:
    if not valores:
        return []
    t = max(1e-4, temp)
    m = max(valores)
    exps = [math.exp((v - m) / t) for v in valores]
    total = sum(exps) or 1.0
    crudos = [e / total for e in exps]
    n = len(crudos)
    piso = min(0.01, 0.25 / max(1, n))
    escala = 1.0 - piso * n
    ajustados = [round(piso + c * escala, 4) for c in crudos]
    dif = round(1.0 - sum(ajustados), 4)
    if ajustados and dif:
        idx_max = max(range(n), key=lambda i: ajustados[i])
        ajustados[idx_max] = round(ajustados[idx_max] + dif, 4)
    return ajustados


def _extraer_texto_entrada(entrada: Any) -> str:
    if isinstance(entrada, str):
        p = Path(entrada) if len(entrada) < 260 and ("\n" not in entrada) else None
        if p and p.is_file() and p.stat().st_size <= 4_000_000:
            try:
                return p.read_text("utf-8", errors="ignore")[:120000]
            except OSError:
                pass
        return entrada[:120000]
    if isinstance(entrada, dict):
        return str(entrada.get("text") or entrada.get("texto") or entrada.get("content") or json.dumps(entrada, ensure_ascii=False))[:120000]
    if isinstance(entrada, list):
        return "\n".join(_extraer_texto_entrada(x) for x in entrada)[:120000]
    return str(entrada or "")[:120000]


def _normalizar_criterios(crit: Any) -> list[tuple[str, str]]:
    """Convierte criteria/opciones (dict o list) en [(clave, descripción)]."""
    if isinstance(crit, dict):
        salida = [(str(k).strip(), str(v).strip()) for k, v in crit.items() if str(k).strip()]
    elif isinstance(crit, list):
        salida = []
        for idx, item in enumerate(crit):
            if isinstance(item, dict):
                k = str(item.get("id") or item.get("name") or item.get("key") or item.get("label") or (idx + 1)).strip()
                v = str(item.get("description") or item.get("instructions") or item.get("text") or k).strip()
                salida.append((k, v))
            elif str(item).strip():
                s = str(item).strip()
                salida.append((s, s))
    else:
        salida = []
    if not 2 <= len(salida) <= MAX_OPCIONES:
        raise ValueError(
            f"Cada pregunta choice/score requiere entre 2 y {MAX_OPCIONES} criterios (recibidos: {len(salida)}). "
            "Para Sí/No usa type='noul'; para choice o score agrega al menos dos criterios con nombre y descripción."
        )
    return salida


def evaluar(server: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Evalúa un lote de preguntas cerradas estilo Gemini Decisions API."""
    t0 = time.perf_counter()
    if not isinstance(payload, dict):
        raise ValueError("El cuerpo de la petición debe ser un objeto JSON.")

    entrada_cruda = payload.get("input") if "input" in payload else payload.get("entrada")
    texto_entrada = _extraer_texto_entrada(entrada_cruda)
    if not texto_entrada.strip():
        raise ValueError("Falta «input» (o «entrada») con el texto o contenido a evaluar.")

    preguntas_raw = payload.get("questions") if "questions" in payload else payload.get("preguntas")
    if isinstance(preguntas_raw, list):
        preguntas: dict[str, Any] = {}
        for idx, q in enumerate(preguntas_raw):
            if isinstance(q, dict):
                qid = str(q.get("id") or q.get("name") or f"q_{idx + 1}")
                preguntas[qid] = q
    elif isinstance(preguntas_raw, dict):
        preguntas = dict(preguntas_raw)
    else:
        raise ValueError("Falta «questions» (o «preguntas») con las preguntas cerradas a evaluar.")

    if not 1 <= len(preguntas) <= MAX_PREGUNTAS:
        raise ValueError(f"Se permiten entre 1 y {MAX_PREGUNTAS} preguntas por llamada.")

    textos_a_vectorizar: list[str] = ["task: classification | query: " + texto_entrada[:2000]]
    # (qid, tipo, etiquetas, idxs, textos_criterio, pesos)
    mapa_indices: list[tuple[str, str, list[str], list[int], list[str], list[float]]] = []

    for qid, spec in preguntas.items():
        if isinstance(spec, str):
            spec = {"type": "noul", "instructions": spec}
        if not isinstance(spec, dict):
            raise ValueError(f"La pregunta «{qid}» debe ser un objeto o cadena.")
        tipo_raw = str(spec.get("type") or spec.get("tipo") or "noul").strip().lower()
        instr = str(spec.get("instructions") or spec.get("instrucciones") or spec.get("question") or spec.get("pregunta") or qid).strip()

        if tipo_raw in {"noul", "yes_no", "si_no", "boolean", "bool"}:
            tipo = "noul"
            idx_afirm = len(textos_a_vectorizar)
            textos_a_vectorizar.append(f"title: condition | text: {instr}")
            mapa_indices.append((qid, tipo, ["yes", "no"], [idx_afirm], [instr], []))
        elif tipo_raw in {"choice", "eleccion", "multiple_choice", "select"}:
            tipo = "choice"
            pares = _normalizar_criterios(spec.get("criteria") or spec.get("criterios") or spec.get("options") or spec.get("opciones"))
            etiquetas, idxs, crits = [], [], []
            for k, desc in pares:
                idxs.append(len(textos_a_vectorizar))
                texto_op = f"{k}: {desc}" if desc != k else k
                textos_a_vectorizar.append(f"title: {k} | text: {texto_op}")
                etiquetas.append(k)
                crits.append(texto_op)
            mapa_indices.append((qid, tipo, etiquetas, idxs, crits, []))
        elif tipo_raw in {"score", "rubrica", "rubric", "rating"}:
            tipo = "score"
            pares = _normalizar_criterios(spec.get("criteria") or spec.get("criterios") or spec.get("levels") or spec.get("niveles"))
            etiquetas, idxs, crits, pesos = [], [], [], []
            for pos, (k, desc) in enumerate(pares):
                idxs.append(len(textos_a_vectorizar))
                texto_op = desc if desc != k else f"nivel {k}"
                textos_a_vectorizar.append(f"title: nivel {k} | text: {texto_op}")
                etiquetas.append(k)
                crits.append(texto_op)
                try:
                    pesos.append(float(k))
                except ValueError:
                    pesos.append(float(pos + 1))
            mapa_indices.append((qid, tipo, etiquetas, idxs, crits, pesos))
        else:
            raise ValueError(f"Tipo de decisión no soportado en «{qid}»: {tipo_raw}. Usa noul, choice o score.")

    vectores: list[list[float]] | None = None
    motor_usado = "matick-decision-1 (EmbeddingGemma-2)"
    if server is not None:
        try:
            from . import gemma_funciones
            vectores = gemma_funciones._embed(server, textos_a_vectorizar, max_chars=1800)
        except Exception:  # noqa: BLE001
            vectores = None

    if vectores is None:
        motor_usado = "matick-decision-1 (local)"

    def puntaje_combinado(idx_vec: int, texto_crit: str) -> float:
        lex = _afinidad_lexica(texto_entrada, texto_crit)
        if vectores is not None:
            a, b = vectores[0], vectores[idx_vec]
            emb_sim = sum(x * y for x, y in zip(a, b))
            return emb_sim * 0.72 + lex * 0.28
        return lex

    hay_negacion_entrada = bool(_NEGACIONES.search(_norm(texto_entrada)))
    resultados: dict[str, Any] = {}

    for qid, tipo, etiquetas, idxs, crits, pesos in mapa_indices:
        if tipo == "noul":
            afinidad = puntaje_combinado(idxs[0], crits[0])
            umbral = 0.34 if vectores is not None else 0.18
            hay_neg_pregunta = bool(_NEGACIONES.search(_norm(crits[0])))
            z = (afinidad - umbral) * 9.5
            if hay_negacion_entrada != hay_neg_pregunta and afinidad > umbral * 0.8:
                z = -abs(z) - 0.8
            p_yes = _clamp(1.0 / (1.0 + math.exp(-max(-8.0, min(8.0, z)))))
            p_no = round(1.0 - p_yes, 4)
            gana_yes = p_yes >= 0.5
            resultados[qid] = {
                "type": "noul",
                "decision": gana_yes,
                "label": "yes" if gana_yes else "no",
                "probability": p_yes,
                "confidence": round(max(p_yes, p_no), 4),
                "probabilities": {"yes": p_yes, "no": p_no},
            }
        elif tipo == "choice":
            puntajes = [puntaje_combinado(idxs[i], crits[i]) for i in range(len(etiquetas))]
            probs = _softmax(puntajes)
            mapa_p = {et: probs[i] for i, et in enumerate(etiquetas)}
            mejor_i = max(range(len(etiquetas)), key=lambda i: probs[i])
            resultados[qid] = {
                "type": "choice",
                "top_choice": etiquetas[mejor_i],
                "confidence": probs[mejor_i],
                "probabilities": mapa_p,
            }
        else:  # score
            puntajes = [puntaje_combinado(idxs[i], crits[i]) for i in range(len(etiquetas))]
            probs = _softmax(puntajes)
            mapa_p = {et: probs[i] for i, et in enumerate(etiquetas)}
            mejor_i = max(range(len(etiquetas)), key=lambda i: probs[i])
            esperado = round(sum(probs[i] * pesos[i] for i in range(len(etiquetas))), 4)
            resultados[qid] = {
                "type": "score",
                "expected_score": esperado,
                "min_score": min(pesos),
                "max_score": max(pesos),
                "top_level": etiquetas[mejor_i],
                "confidence": probs[mejor_i],
                "probabilities": mapa_p,
            }

    ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "model": motor_usado,
        "decisions": resultados,
        "usage": {
            "input_tokens": _tokens_aprox(texto_entrada),
            "output_tokens": 0,
            "questions_evaluated": len(resultados),
        },
        "ms": ms,
    }


def resumen_legible(res: dict[str, Any]) -> str:
    """Convierte la respuesta de evaluar() en texto claro para el chat o el ciclo de Trabajo."""
    lineas = [
        "**Matick Decisions API** · `%s` · %d pregunta(s) en %.1f ms · `output_tokens: 0`"
        % (res.get("model", "matick-decision-1"), res.get("usage", {}).get("questions_evaluated", 0), res.get("ms", 0.0))
    ]
    for qid, d in (res.get("decisions") or {}).items():
        t = d.get("type")
        if t == "noul":
            marca = "✅ SÍ" if d.get("decision") else "❌ NO"
            lineas.append(f"- **{qid}** (`noul`): {marca} — probabilidad Sí `{d['probability']:.2f}` (confianza `{d['confidence']:.2f}`)")
        elif t == "choice":
            top = d.get("top_choice")
            conf = d.get("confidence", 0.0)
            desglose = ", ".join(f"{k}: {v:.2f}" for k, v in list((d.get("probabilities") or {}).items())[:6])
            lineas.append(f"- **{qid}** (`choice`): **{top}** (confianza `{conf:.2f}`) · [{desglose}]")
        elif t == "score":
            lineas.append(
                f"- **{qid}** (`score`): puntaje esperado **{d['expected_score']:.2f}** "
                f"(rango {d['min_score']:g}–{d['max_score']:g}, nivel más probable: `{d['top_level']}` con `{d['confidence']:.2f}`)"
            )
    return "\n".join(lineas)
