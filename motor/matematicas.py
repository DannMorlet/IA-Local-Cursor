#!/usr/bin/env python3
"""Motor matemático exacto de Tal (SymPy + mpmath + Matplotlib).

Entiende español mexicano ("cuánto es 53 x 233", "deriva x^2 sen x",
"integral de e^-x de 0 a infinito", "transformada de laplace de t^2",
"serie de fourier de x de -pi a pi", "grafica tan(x)") y responde siempre:
nunca lanza excepciones hacia afuera. Ante infinitos, divisiones entre cero o
indeterminaciones explica qué pasa en lugar de fallar.

Uso:
  - ``parece_matematica(texto)``: detección barata (sin importar SymPy).
  - ``resolver(texto)``: devuelve ``{"texto": str, "graficas": [dataurl]}`` o None.
  - ``python matematicas.py --servidor``: servidor JSON por líneas (stdin/stdout)
    que usa ``motor_tal_worker.py`` en un proceso aparte para poder matarlo si
    un cálculo simbólico se cuelga.
"""

from __future__ import annotations

import base64
import io
import json
import re
import sys
import threading
import unicodedata
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Detección barata (no importa SymPy)
# ---------------------------------------------------------------------------

_PALABRAS_FUERTES = re.compile(
    r"\b(deriva\w*|integr\w*|antiderivada|primitiva|limite|lim|laplace|fourier|taylor|maclaurin|"
    r"raiz|raices|radical|logaritmo|factoriza\w*|factorizacion|simplifica\w*|expande|desarrolla\w*|"
    r"ecuacion\w*|despeja\w*|resuelve|resolver|grafica\w*|graficar|plot|dibuja\w*|"
    r"sumatoria|serie|determinante|matriz|eigen\w*|valores propios|mcd|mcm|maximo comun|minimo comun|"
    r"fracciones parciales|al cuadrado|al cubo|elevado|potencia|factorial|seno|coseno|tangente|"
    r"porcentaje|por ciento|primo|binomial|combinaciones|permutaciones|inecuacion|desigualdad|"
    r"transformada|polinomio|cuadrado de|cubo de|log|ln|sen|sin|cos|tan|sqrt|exp)\b"
)
_FUNCIONES = r"(?:sqrt|cbrt|sin|sen|cos|tan|tg|cot|sec|csc|asin|acos|atan|arcsen|arcsin|arccos|arctan|sinh|senh|cosh|tanh|log|ln|log10|exp|abs|raiz|factorial|gamma|diff|integrate|limit)"
_EXPR_ARIT = re.compile(
    r"(?:[\d(√π∛|.-]|" + _FUNCIONES + r"\s*\()[\d\s+\-*/^().,×÷·xX√∛π²³⁴⁵⁶⁷⁸⁹⁰¹%!|eE=<>a-z]*"
)


# ---------------------------------------------------------------------------
# Tolerancia a faltas de ortografía y números escritos con palabras
# ---------------------------------------------------------------------------

_VOCAB_MATE = (
    "cuanto cuanta cuantos cuantas calcula calculame resultado derivada deriva derivar derivame integral integra integrar integrame "
    "antiderivada primitiva limite tiende tienda raiz raices cuadrada cubica cuarta quinta logaritmo natural seno coseno tangente "
    "factoriza factorizacion simplifica expande desarrolla resuelve resolver despeja ecuacion ecuaciones sistema grafica graficar "
    "dibuja transformada laplace inversa fourier serie series taylor maclaurin sumatoria matriz determinante multiplicado multiplica "
    "dividido divide divido elevado elevada cuadrado cubo potencia porciento porcentaje factorial infinito menos entre sobre veces "
    "segunda tercera respecto variable terminos orden alrededor desde hasta primo binomial combinaciones"
).split()
# palabras comunes que se parecen a las de mate y NO deben "corregirse"
_NO_CORREGIR = set(
    "cuando cuento cuenta cuentas cuentos tienda tiendas entra entro entre siento sientes series serio seria cubo cuba cubre limpia "
    "integro integrante derecha derecho grafico graficos raices raiz primo prima primos primas orden ordenes potente sobre sobra veces "
    "multiplica divide desde hasta menos seno cosa casa".split()
)
_NUM_PALABRAS = {
    "cero": 0, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
    "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16, "diecisiete": 17, "dieciocho": 18,
    "diecinueve": 19, "veinte": 20, "veintiuno": 21, "veintiun": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24,
    "veinticinco": 25, "veintiseis": 26, "veintisiete": 27, "veintiocho": 28, "veintinueve": 29, "treinta": 30, "cuarenta": 40,
    "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90, "cien": 100, "ciento": 100, "doscientos": 200,
    "doscientas": 200, "trescientos": 300, "trescientas": 300, "cuatrocientos": 400, "cuatrocientas": 400, "quinientos": 500,
    "quinientas": 500, "seiscientos": 600, "seiscientas": 600, "setecientos": 700, "setecientas": 700, "ochocientos": 800,
    "ochocientas": 800, "novecientos": 900, "novecientas": 900,
}
_NUM_MULT = {"mil": 1000, "millon": 10**6, "millones": 10**6, "billon": 10**12, "billones": 10**12}


def _parecida(palabra: str, opciones: list[str], corte: float) -> str | None:
    import difflib

    m = difflib.get_close_matches(palabra, opciones, n=1, cutoff=corte)
    return m[0] if m else None


def corregir_faltas(t: str) -> str:
    """'cuamnto es raiz cuadrda de 9' -> 'cuanto es raiz cuadrada de 9' (sólo palabras de mate, texto ya sin acentos)."""
    vocab = _VOCAB_MATE + list(_NUM_PALABRAS) + list(_NUM_MULT)

    def arreglar(m: re.Match) -> str:
        w = m.group(0)
        if len(w) < 4 or w in vocab or w in _NO_CORREGIR:
            return w
        return _parecida(w, vocab, 0.8 if len(w) >= 6 else 0.78) or w

    return re.sub(r"[a-zñ]+", arreglar, t)


def numeros_en_palabras(t: str) -> str:
    """'trece dividido entre doscientos cuarenta y cinco' -> '13 dividido entre 245' (también 'un millon', 'dos mil')."""
    tokens = re.split(r"(\s+)", t)
    salida: list[str] = []
    i = 0

    def es_num(k: int) -> bool:
        w = tokens[k] if k < len(tokens) else ""
        if w in ("ciento", "cien") and k >= 2 and tokens[k - 2] == "por":
            return False  # "por ciento" es porcentaje, no el número 100
        if w in _NUM_PALABRAS or w in _NUM_MULT:
            return True
        if w in ("un", "una"):  # sólo como número en "un millon", "una mil"...
            j = k + 2
            return j < len(tokens) and tokens[j] in _NUM_MULT
        return False

    while i < len(tokens):
        if not es_num(i):
            salida.append(tokens[i])
            i += 1
            continue
        total, actual, j, ult = 0, 0, i, i
        while j < len(tokens):
            w = tokens[j]
            if w.isspace():
                j += 1
                continue
            if w == "y" and j + 2 < len(tokens) and tokens[j + 2] in _NUM_PALABRAS and actual % 10 == 0 and actual % 100 >= 20:
                j += 1
                continue
            if w in ("ciento", "cien") and j >= 2 and tokens[j - 2] == "por":
                break
            if w in _NUM_PALABRAS:
                actual += _NUM_PALABRAS[w]
            elif w in ("un", "una") and es_num(j):
                actual += 1
            elif w == "mil":
                total += max(actual, 1) * 1000
                actual = 0
            elif w in _NUM_MULT:
                total = (total + max(actual, 1)) * _NUM_MULT[w]
                actual = 0
            else:
                break
            ult = j
            j += 1
        salida.append(str(total + actual))
        i = ult + 1
    return "".join(salida)


def _sin_acentos(t: str) -> str:
    t = unicodedata.normalize("NFD", t)
    return "".join(c for c in t if unicodedata.category(c) != "Mn" or c == "̃")


def _canon(t: str) -> str:
    t = _sin_acentos(t.lower())
    return t.replace("̃", "")


def parece_matematica(texto: str) -> bool:
    """Heurística rápida: ¿vale la pena mandar esto al motor matemático?"""
    if not texto or len(texto) > 4000:
        return False
    original = _canon(texto).strip()
    t = numeros_en_palabras(corregir_faltas(original))
    if not re.search(r"\d", original) and re.search(r"\d", t) and not re.search(
            r"\b(cuanto|cuanta|calcula\w*|resultado|dividido|divide|multiplicado|multiplica|elevado|raiz|cuadrado|cubo|"
            r"porciento|por ciento|factorial|suma|resta|mas|menos|por|entre|sobre|x)\b", t):
        return False  # "tengo dos gatos": números en palabras sin ninguna operación -> plática
    if t.startswith("/mate") or t.startswith("/calcular") or t.startswith("/graf"):
        return True
    if _PALABRAS_FUERTES.search(t):
        # Debe haber algo "matemático": dígito, variable suelta, operador o función.
        if re.search(r"[\d=^*/+()√π∞²³|]|\b[a-z]\b|" + _FUNCIONES + r"\b|\binfinit", t):
            return True
        return False
    # Expresión simbólica pura: sólo operadores, números, variables de 1-2 letras y funciones.
    if "[[" in t or re.search(r"(?:^|[\s(+\-*/^])-?oo\b", t):
        return True
    if re.search(r"[=+\-*/^<>!√∞π]", t):
        s = re.sub(_FUNCIONES + r"|\b(?:pi|oo|inf|infinito|sqrt|cuanto|es|son|calcula|cual|resultado|de|el|la)\b", " ", t)
        if not re.findall(r"[a-zñ]{3,}", s) and re.search(r"[\da-z]", s):
            return True
    # Expresión aritmética/algebraica directa, con a lo más unas palabras de relleno.
    if re.search(r"\d", t) and re.search(r"[+\-*/^×÷·√!%²³]|\d\s*x\s*[\d.(]|\b(?:por|entre|mas|menos|dividido|divido|divide|multiplicado|"
                                         r"multiplica|elevado|sumale|restale|veces)\b|=", t):
        # la "x" de multiplicar pegada a números ("23x232 x14 x.5") no cuenta como palabra
        restante = re.sub(r"(?<![a-zñ])x(?=\s*[\d.(])|(?<=[\d)])\s*x(?![a-zñ])", " ", t)
        restante = re.sub(r"[\d\s+\-*/^().,×÷·√∛π²³%!=<>|\[\]]|\b(x|y|z|t|e|pi|por|entre|mas|menos|sobre|de|y|a|la|el)\b", " ", restante)
        restante = re.sub(_FUNCIONES, " ", restante)
        palabras = [w for w in re.findall(r"[a-zñ]+", restante) if len(w) > 1]
        return len(palabras) <= 8
    return False


# ---------------------------------------------------------------------------
# Enmascarado para el compilador de Tal: Tal aprende la ESTRUCTURA, nunca copia números
# ---------------------------------------------------------------------------

_RE_EXPR = re.compile(r"(?<![^\s¿¡{])(?=[^\s¿?¡,;{}]*[\^*/()=])(?=[^\s¿?¡,;{}]*[A-Za-z0-9])[^\s¿?¡,;{}]+")
_RE_NUM = re.compile(r"\d*\.\d+|\d+")


def enmascarar_para_tal(texto: str) -> tuple[str, dict[str, str]]:
    """'traigo 158 y pago 20' -> ('traigo N1 y pago N2', {'N1': '158', 'N2': '20'}).

    Las fórmulas ya escritas en símbolos (e^x*sin(x), 1/(s^2+4), 3x+5=7) se vuelven E1, E2...
    """
    mapa: dict[str, str] = {}

    def expr(m: re.Match) -> str:
        s = m.group(0).rstrip(".")
        if s.lower() in ("d/dx", "d/dt", "y/o") or not re.search(r"[\^*/()=]", s):
            return m.group(0)
        k = f"E{sum(1 for x in mapa if x[0] == 'E') + 1}"
        mapa[k] = s
        return k + m.group(0)[len(s):]

    t = _RE_EXPR.sub(expr, texto)
    partes = re.split(r"(E\d+)", t)
    for i, p in enumerate(partes):
        if re.fullmatch(r"E\d+", p):
            continue

        def numero(m: re.Match) -> str:
            k = f"N{sum(1 for x in mapa if x[0] == 'N') + 1}"
            mapa[k] = m.group(0)
            return k

        partes[i] = _RE_NUM.sub(numero, p)
    return "".join(partes), mapa


def enmascarar_consulta(q: str, mapa: dict[str, str]) -> str:
    """Pasa una consulta de oro al espacio enmascarado (sólo para entrenar)."""
    for k, v in sorted(mapa.items(), key=lambda kv: -len(kv[1])):
        if k[0] == "E" and v in q:
            q = q.replace(v, k)
    # cada número del usuario se usa tantas veces como aparece en su mensaje; el resto son constantes
    disponibles: dict[str, list[str]] = {}
    for k, v in mapa.items():
        if k[0] == "N":
            disponibles.setdefault(v, []).append(k)

    def sustituir(m: re.Match) -> str:
        cola = disponibles.get(m.group(0))
        return cola.pop(0) if cola else m.group(0)

    return re.sub(r"(?<![A-Za-z_])(\d*\.\d+|\d+)", sustituir, q)


def desenmascarar_consulta(q: str, mapa: dict[str, str]) -> str | None:
    """Devuelve la consulta con los números/fórmulas originales; None si Tal inventó una etiqueta."""
    for k in re.findall(r"\b[NE]\d+\b", q):
        if k not in mapa:
            return None
    return re.sub(r"\b([NE]\d+)\b", lambda m: mapa[m.group(1)], q)


# ---------------------------------------------------------------------------
# Utilidades de tiempo: nunca dejar que SymPy congele la respuesta
# ---------------------------------------------------------------------------

RECICLAR = False  # si un hilo quedó colgado, el servidor se reinicia tras responder


class _Timeout(Exception):
    pass


def _con_tiempo(fn: Callable[[], Any], segundos: float) -> Any:
    """Ejecuta fn con límite de tiempo. Lanza _Timeout si no termina."""
    global RECICLAR
    caja: dict[str, Any] = {}

    def run() -> None:
        try:
            caja["v"] = fn()
        except BaseException as exc:  # noqa: BLE001
            caja["e"] = exc

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(segundos)
    if th.is_alive():
        RECICLAR = True
        raise _Timeout()
    if "e" in caja:
        raise caja["e"]
    return caja.get("v")


def _intentar(fn: Callable[[], Any], segundos: float, defecto: Any = None) -> Any:
    try:
        return _con_tiempo(fn, segundos)
    except BaseException:  # noqa: BLE001
        return defecto


# ---------------------------------------------------------------------------
# SymPy perezoso
# ---------------------------------------------------------------------------

_SP: Any = None


def _sp() -> Any:
    global _SP
    if _SP is None:
        import sympy

        _SP = sympy
    return _SP


def _raiz(x: Any, n: Any = 2) -> Any:
    sp = _sp()
    x = sp.sympify(x)
    n = sp.sympify(n)
    if n.is_Integer and int(n) % 2 == 1 and x.is_real and x.is_negative:
        return sp.real_root(x, n)
    if n == 2:
        return sp.sqrt(x)
    return sp.root(x, n)


def _diccionario_local() -> dict[str, Any]:
    sp = _sp()
    d: dict[str, Any] = {
        "e": sp.E, "E": sp.E, "pi": sp.pi, "i": sp.I, "I": sp.I, "oo": sp.oo, "inf": sp.oo, "infinito": sp.oo,
        "sen": sp.sin, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "tg": sp.tan, "cot": sp.cot, "ctg": sp.cot,
        "sec": sp.sec, "csc": sp.csc, "cosec": sp.csc,
        "asin": sp.asin, "arcsen": sp.asin, "arcsin": sp.asin, "asen": sp.asin,
        "acos": sp.acos, "arccos": sp.acos, "atan": sp.atan, "arctan": sp.atan, "arctg": sp.atan, "atan2": sp.atan2,
        "sinh": sp.sinh, "senh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh, "asinh": sp.asinh, "acosh": sp.acosh, "atanh": sp.atanh,
        "ln": sp.log, "log": sp.log, "log10": lambda v: sp.log(v, 10), "log2": lambda v: sp.log(v, 2),
        "exp": sp.exp, "sqrt": sp.sqrt, "raiz": _raiz, "root": _raiz, "cbrt": lambda v: _raiz(v, 3),
        "abs": sp.Abs, "Abs": sp.Abs, "factorial": sp.factorial, "gamma": sp.gamma, "binomial": sp.binomial,
        "u": sp.Heaviside, "escalon": sp.Heaviside, "heaviside": sp.Heaviside, "Heaviside": sp.Heaviside,
        "delta": sp.DiracDelta, "DiracDelta": sp.DiracDelta, "floor": sp.floor, "ceil": sp.ceiling,
        "piso": sp.floor, "techo": sp.ceiling, "signo": sp.sign, "sign": sp.sign, "erf": sp.erf,
        "mcd": sp.gcd, "gcd": sp.gcd, "mcm": sp.lcm, "lcm": sp.lcm, "Matrix": sp.Matrix, "matriz": sp.Matrix,
        "diff": sp.diff, "integrate": sp.integrate, "limit": sp.limit, "Rational": sp.Rational,
        "re": sp.re, "im": sp.im, "conjugate": sp.conjugate, "arg": sp.arg,
    }
    for nombre in ("x", "y", "z", "t", "s", "n", "k", "a", "b", "c", "w", "r", "theta", "omega", "alpha", "beta", "lam", "m", "p", "q", "h", "u0", "v"):
        d.setdefault(nombre, sp.Symbol(nombre))
    return d


_PROHIBIDO = re.compile(r"__|\bimport\b|\blambda\b|\bexec\b|\beval\b|\bopen\b|\bglobals\b|\blocals\b|\bgetattr\b|\bsetattr\b|\bcompile\b|\bos\b|\bsys\b|\bsubprocess\b|\.[A-Za-z_]")


def _parsear(expr: str, extra: dict[str, Any] | None = None) -> Any:
    """Convierte texto ya normalizado a una expresión SymPy (exacta)."""
    sp = _sp()
    from sympy.parsing.sympy_parser import (
        convert_xor,
        factorial_notation,
        implicit_multiplication_application,
        parse_expr,
        rationalize,
        split_symbols_custom,
        standard_transformations,
    )

    expr = expr.strip()
    if not expr:
        raise ValueError("vacío")
    if _PROHIBIDO.search(expr):
        raise ValueError("expresión no permitida")
    locales = _diccionario_local()
    if extra:
        locales.update(extra)

    def dividir(nombre: str) -> bool:
        return nombre.isalpha() and 2 <= len(nombre) <= 3 and nombre not in locales and nombre not in ("dx", "dt", "dy")

    trans = standard_transformations + (
        split_symbols_custom(dividir),
        implicit_multiplication_application,
        convert_xor,
        factorial_notation,
        rationalize,
    )
    glob: dict[str, Any] = {}
    exec("from sympy import *", glob)  # noqa: S102 - namespace sólo de SymPy
    glob["__builtins__"] = {"range": range, "abs": abs, "min": min, "max": max, "list": list, "tuple": tuple, "dict": dict}
    return parse_expr(expr, local_dict=locales, global_dict=glob, transformations=trans, evaluate=True)


# ---------------------------------------------------------------------------
# Normalización del español a sintaxis matemática
# ---------------------------------------------------------------------------

_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_ORDINALES = {
    "primera": 1, "segunda": 2, "tercera": 3, "cuarta": 4, "quinta": 5, "sexta": 6,
    "septima": 7, "octava": 8, "novena": 9, "decima": 10,
}
_INDICES_RAIZ = {"cuadrada": 2, "cubica": 3, "cuarta": 4, "quinta": 5, "sexta": 6, "septima": 7, "octava": 8, "novena": 9, "decima": 10}


def _tomar_atomo(t: str, i: int) -> int:
    """Devuelve el índice final del 'átomo' que empieza en i (número, (..), f(..), símbolo)."""
    n = len(t)
    while i < n and t[i] == " ":
        i += 1
    if i < n and t[i] == "-":
        i += 1
    if i < n and t[i] == "(":
        prof = 0
        j = i
        while j < n:
            if t[j] == "(":
                prof += 1
            elif t[j] == ")":
                prof -= 1
                if prof == 0:
                    return j + 1
            j += 1
        return n
    j = i
    while j < n and (t[j].isalnum() or t[j] in "._"):
        j += 1
    if j < n and t[j] == "(":
        return _tomar_atomo(t, j)
    # potencia pegada: 2^3, x**2
    if j < n and t[j] in "^":
        return _tomar_atomo(t, j + 1)
    if t[j:j + 2] == "**":
        return _tomar_atomo(t, j + 2)
    return j


def normalizar(texto: str) -> str:
    t = _canon(texto).strip()
    t = t.replace("¿", " ").replace("¡", " ")
    t = numeros_en_palabras(corregir_faltas(t))
    t = re.sub(r"[?]+\s*$", "", t)
    t = t.rstrip(". ")
    # Unicode matemático
    reemplazos = {
        "×": "*", "·": "*", "⋅": "*", "÷": "/", "−": "-", "–": "-", "—": "-", "√": " sqrt", "∛": " cbrt", "∜": " raiz4",
        "π": "pi", "∞": "oo", "∫": " integral de ", "θ": "theta", "ω": "omega", "α": "alpha", "β": "beta",
        "λ": "lam", "≤": "<=", "≥": ">=", "≠": "!=", "→": "->", "‘": "'", "’": "'", "′": "'", "″": "''", "＾": "^",
    }
    for a, b in reemplazos.items():
        t = t.replace(a, b)
    # √ / ∛ sin paréntesis: √2, √x+1 -> raiz(2,2)
    for marca, n_ in ((" sqrt", 2), (" cbrt", 3)):
        for _ in range(10):
            i = t.find(marca)
            if i < 0:
                break
            j = i + len(marca)
            if j < len(t) and t[j] == "(":
                fin = _tomar_atomo(t, j)
                t = t[:i] + f" raiz({t[j + 1:fin - 1]},{n_})" + t[fin:]
                continue
            fin = _tomar_atomo(t, j)
            arg = t[j:fin].strip() or "0"
            t = t[:i] + f" raiz({arg},{n_})" + t[fin:]
    t = t.replace(" raiz4", " raiz4 ")
    t = re.sub(r"raiz4\s*", "raiz cuarta de ", t)
    t = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+", lambda m: "**(" + m.group(0).translate(_SUPER) + ")", t)
    t = t.replace("°", "*pi/180")
    t = re.sub(r"\bgrados?\b", "*pi/180", t)
    # "infinito"
    t = re.sub(r"\bmenos infinito\b", "-oo", t)
    t = re.sub(r"\b(?:mas )?infinito\b|\binf\b|\binfinity\b", "oo", t)
    # Porcentajes
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|por ?ciento)\s*de\b", r"(\1/100)*", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|por ?ciento)", r"(\1/100)", t)
    # Raíces en palabras
    def _sub_raiz(m: re.Match) -> str:
        return m.group(0)

    patron_raiz = re.compile(
        r"\b(?:la\s+)?raiz\s+(?:(cuadrada|cubica|cuarta|quinta|sexta|septima|octava|novena|decima)|"
        r"(?:n-?esima\s+)?(?:de\s+)?(?:indice\s+)?(\d+)(?:-?esima|a)?)?\s*de\s+"
    )
    for _ in range(10):
        m = patron_raiz.search(t)
        if not m:
            break
        indice = 2
        if m.group(1):
            indice = _INDICES_RAIZ[m.group(1)]
        elif m.group(2):
            indice = int(m.group(2))
        fin = _tomar_atomo(t, m.end())
        arg = t[m.end():fin].strip() or "0"
        t = t[: m.start()] + f"raiz({arg},{indice})" + t[fin:]
    # Logaritmos en palabras
    t = re.sub(r"\blogaritmo natural de\b", "ln ", t)
    t = re.sub(r"\blog(?:aritmo)?\s*(?:en\s+)?base\s+(\w+)\s+de\s+", lambda m: f"__LOGB{m.group(1)}__ ", t)
    t = re.sub(r"\blog_\{?(\w+)\}?\s*", lambda m: f"__LOGB{m.group(1)}__ ", t)
    t = re.sub(r"\blogaritmo de\b", "log10 ", t)
    for _ in range(10):
        m = re.search(r"__LOGB(\w+)__ ", t)
        if not m:
            break
        fin = _tomar_atomo(t, m.end())
        arg = t[m.end():fin].strip() or "1"
        t = t[: m.start()] + f"log({arg},{m.group(1)})" + t[fin:]
    t = re.sub(r"\bvalor absoluto de\s+", "abs ", t)
    t = re.sub(r"\|([^|]+)\|", r"abs(\1)", t)
    # Funciones en palabras
    for a, b in (("seno hiperbolico", "sinh"), ("coseno hiperbolico", "cosh"), ("tangente hiperbolica", "tanh"),
                 ("arcoseno", "asin"), ("arcocoseno", "acos"), ("arcotangente", "atan"),
                 ("cosecante", "csc"), ("cotangente", "cot"), ("secante", "sec"), ("coseno", "cos"),
                 ("seno", "sin"), ("tangente", "tan"), ("exponencial de", "exp"), ("factorial de", "factorial")):
        t = re.sub(r"\b" + a + r"(?:\s+de)?\b", " " + b + " ", t)
    # Potencias en palabras
    t = re.sub(r"\bal cuadrado\b", "**2", t)
    t = re.sub(r"\bal cubo\b", "**3", t)
    t = re.sub(r"\b(?:elevad[oa]s?\s+)?a\s+la\s+(?:potencia\s+)?(\d+|n|[a-z])\b", r"**\1", t)
    t = re.sub(r"\belevad[oa]s?\s+(?:a|al)\s+(?:la\s+)?", "**", t)
    t = re.sub(r"\b(el\s+)?cuadrado de\s+", "__CUAD__ ", t)
    t = re.sub(r"\b(el\s+)?cubo de\s+", "__CUBO__ ", t)
    for marca, pot in (("__CUAD__ ", 2), ("__CUBO__ ", 3)):
        for _ in range(10):
            i = t.find(marca)
            if i < 0:
                break
            fin = _tomar_atomo(t, i + len(marca))
            arg = t[i + len(marca):fin].strip() or "0"
            t = t[:i] + f"({arg})**{pot}" + t[fin:]
    # Operadores en palabras
    t = re.sub(r"\bmultiplicad[oa] por\b|\bpor\b|\bveces\b", "*", t)
    t = re.sub(r"\b(?:dividid[oa]|divido|divide|partido|repartido)\s+(?:entre|por|sobre|en|para|a)\b|\bentre\b|\bsobre\b", "/", t)
    t = re.sub(r"\b(?:multiplicad[oa]|multiplica)\s+(?:x|con)\b", "*", t)
    t = re.sub(r"\bmas\b", "+", t)
    t = re.sub(r"\bmenos\b", "-", t)
    # "x" como multiplicación entre números: 53 x 233, 5252 x2324, x.232
    for _ in range(3):
        t = re.sub(r"([\d)])\s*[xX]\s*([\d.(])", r"\1*\2", t)
    t = re.sub(r"(?<![\w.])\.(\d)", r"0.\1", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


_RELLENO = re.compile(
    r"^(?:(?:oye|tal|por favor|porfa|me (?:puedes|podrias) (?:decir|calcular|ayudar a calcular)|"
    r"(?:puedes|podrias)\s+(?:calcular|decirme|resolver|hacer)|dime|calcula(?:me|r)?|"
    r"cuanto (?:es|son|da|vale|sale|seria|sería|saldria)|cuanot es|cuant[oa] es|cual es (?:el resultado de|el valor de)?|"
    r"(?:el )?resultado de|evalua|obten|encuentra|halla|que es|haz|hazme|realiza|/mate|/calcular|"
    r"ahora|y ahora|entonces|pues|bueno|a ver|y|oye|ey|okay|ok|va|sale|ahi va|otra|otra vez|ahora dime|y si|"
    r"me dices|dime rapido|rapido|porfa|por favor|una pregunta|pregunta)\s*[,:]?\s*)+"
)


def _limpiar_relleno(t: str) -> str:
    t = _RELLENO.sub("", t.strip())
    t = re.sub(r"^(?:el|la|los|las|un|una)\s+", "", t)
    return t.strip(" :,")


# ---------------------------------------------------------------------------
# Formato de salida
# ---------------------------------------------------------------------------


def _txt(expr: Any) -> str:
    sp = _sp()
    try:
        s = sp.sstr(expr)
    except Exception:  # noqa: BLE001
        s = str(expr)
    s = s.replace("**", "^").replace("*", "·").replace("sqrt", "√").replace("pi", "π").replace("oo", "∞")
    s = s.replace("I", "i") if re.search(r"\bI\b", s) else s
    s = re.sub(r"\bE\b", "e", s)
    s = s.replace("Heaviside", "u").replace("DiracDelta", "δ").replace("log(", "ln(")
    s = s.replace("exp(", "e^(").replace("omega", "ω").replace("theta", "θ").replace("alpha", "α").replace("beta", "β")
    # Abs(...) -> |...|
    for _ in range(10):
        i = s.find("Abs(")
        if i < 0:
            break
        prof, j = 0, i + 3
        while j < len(s):
            if s[j] == "(":
                prof += 1
            elif s[j] == ")":
                prof -= 1
                if prof == 0:
                    break
            j += 1
        s = s[:i] + "|" + s[i + 4:j] + "|" + s[j + 1:]
    return s


def _bonito(expr: Any) -> str | None:
    sp = _sp()
    try:
        p = sp.pretty(expr, use_unicode=True, wrap_line=False)
    except Exception:  # noqa: BLE001
        return None
    lineas = p.splitlines()
    if len(lineas) <= 1 or len(lineas) > 25 or max(len(x) for x in lineas) > 110:
        return None
    return p


def _decimal(v: Any, digitos: int = 20) -> str | None:
    sp = _sp()
    try:
        n = sp.N(v, digitos)
    except Exception:  # noqa: BLE001
        return None
    if n.has(sp.zoo, sp.nan, sp.oo, -sp.oo):
        return None
    try:
        if n.is_real or (n.is_number and sp.im(n) == 0):
            f = sp.Float(sp.re(n), digitos)
            return _float_txt(f, digitos)
        re_, im_ = sp.re(n), sp.im(n)
        return f"{_float_txt(sp.Float(re_, digitos), digitos)} {'+' if im_ >= 0 else '-'} {_float_txt(sp.Float(abs(im_), digitos), digitos)}·i"
    except Exception:  # noqa: BLE001
        return str(n)


def _float_txt(f: Any, digitos: int) -> str:
    from decimal import Decimal

    try:
        d = Decimal(str(f))
    except Exception:  # noqa: BLE001
        return str(f)
    if d == 0:
        return "0"
    exp = d.adjusted()
    if -7 <= exp <= 21:
        s = format(d, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        ent, _, dec = s.partition(".")
        neg = ent.startswith("-")
        ent = ent.lstrip("-")
        ent = f"{int(ent):,}" if ent else "0"
        return ("-" if neg else "") + ent + ("." + dec if dec else "")
    s = format(d.normalize(), "e")
    mant, _, e = s.partition("e")
    return f"{mant} × 10^{int(e)}"


def _explicar_especial(v: Any) -> str | None:
    sp = _sp()
    if v is sp.zoo or v == sp.zoo:
        return "**∞ complejo (división entre cero)**: el valor no está definido; la magnitud crece sin límite."
    if v is sp.nan or v == sp.nan:
        return "**Indeterminado**: la operación no tiene un valor único (como 0/0, ∞−∞ o 0·∞). Si viene de un límite, pídeme el límite y lo resuelvo."
    if v == sp.oo:
        return "**+∞** (crece sin límite)."
    if v == -sp.oo:
        return "**−∞** (decrece sin límite)."
    return None


def _formatear_valor(v: Any) -> str:
    sp = _sp()
    esp = _explicar_especial(v)
    if esp:
        return esp
    if isinstance(v, sp.MatrixBase):
        return "```\n" + (sp.pretty(v, use_unicode=True) or str(v)) + "\n```"
    if getattr(v, "is_Integer", False):
        s = str(v)
        if len(s) <= 60:
            return f"**{int(v):,}**"
        return f"**{_decimal(v, 25)}** ({len(s.lstrip('-'))} dígitos)\n```\n{s[:3000]}{'…' if len(s) > 3000 else ''}\n```"
    if getattr(v, "is_Rational", False):
        dec = _decimal(v, 25)
        return f"**{v.p}/{v.q}** ≈ **{dec}**"
    if getattr(v, "is_number", False) and v.is_number:
        dec = _decimal(v, 20)
        exacto = _txt(v)
        if dec and dec.replace(",", "") != exacto:
            return f"**{exacto}** ≈ **{dec}**"
        return f"**{exacto}**"
    s = f"**{_txt(v)}**"
    b = _bonito(v)
    if b:
        s += "\n```\n" + b + "\n```"
    return s


# ---------------------------------------------------------------------------
# Gráficas
# ---------------------------------------------------------------------------


def _grafica(funcs: list[tuple[Any, str]], var: Any, a: float, b: float, titulo: str = "",
             periodica: tuple[float, float] | None = None) -> str | None:
    """Grafica funciones de una variable; maneja asíntotas, infinitos y complejos."""
    try:
        import numpy as np
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        sp = _sp()
        xs = np.linspace(float(a), float(b), 2400)
        fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=110)
        colores = ["#d0623f", "#2f6fb2", "#2e8b57", "#8a4fbf", "#c08a1e"]
        ys_todos = []
        for idx, (f, etiqueta) in enumerate(funcs):
            f = sp.sympify(f)
            libres = sorted(f.free_symbols - {var}, key=str)
            if libres:
                f = f.subs({s: 1 for s in libres})
            g = sp.lambdify(var, f, modules=[{"Heaviside": lambda z, h=0.5: np.heaviside(z, 0.5)}, "numpy", "scipy"])
            xe = xs
            if periodica:
                p0, p1 = periodica
                T = p1 - p0
                xe = (xs - p0) % T + p0
            with np.errstate(all="ignore"):
                try:
                    ys = g(xe)
                except Exception:  # noqa: BLE001
                    ys = np.array([complex(sp.N(f.subs(var, float(v)))) if True else 0 for v in xe])
                ys = np.asarray(ys, dtype=complex) * np.ones_like(xs)
                real = np.where(np.abs(ys.imag) <= 1e-9 * (1 + np.abs(ys.real)), ys.real, np.nan)
                real[~np.isfinite(real)] = np.nan
            # Romper la línea en saltos (asíntotas / discontinuidades)
            finitos = real[np.isfinite(real)]
            if finitos.size:
                lo, hi = np.percentile(finitos, [3, 97])
                rango = max(hi - lo, 1e-9)
                saltos = np.abs(np.diff(real)) > 0.35 * rango * 4
                real_plot = real.copy()
                real_plot[1:][saltos] = np.nan
                ys_todos.append(finitos)
            else:
                real_plot = real
            ax.plot(xs, real_plot, color=colores[idx % len(colores)], lw=2, label=etiqueta[:60])
        if ys_todos:
            todo = np.concatenate(ys_todos)
            lo, hi = np.percentile(todo, [2, 98])
            if hi - lo < 1e-9:
                lo, hi = lo - 1, hi + 1
            pad = 0.12 * (hi - lo)
            ax.set_ylim(lo - pad, hi + pad)
        ax.axhline(0, color="#888", lw=0.8)
        ax.axvline(0, color="#888", lw=0.8) if a < 0 < b else None
        ax.grid(True, alpha=0.3)
        ax.set_xlabel(str(var))
        if titulo:
            ax.set_title(titulo[:90], fontsize=10)
        ax.legend(loc="best", fontsize=8)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        plt.close(fig)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# Extractores de piezas
# ---------------------------------------------------------------------------

_TOKEN_LIM = r"(-?\s*[\w.()+*/^\-]+?)"


def _extraer_intervalo(t: str) -> tuple[str, str | None, str | None]:
    """Quita 'de A a B' / 'desde A hasta B' / 'entre A y B' / '[A,B]' del final."""
    patrones = [
        r"\s+(?:en\s+(?:el\s+)?intervalo\s+)?\[\s*([^,\]]+)\s*,\s*([^\]]+)\]\s*$",
        r"\s+(?:en\s+(?:el\s+intervalo\s+)?)?(?:desde|de)\s+(?:[a-z]\s*=\s*)?(\S+)\s+(?:a|hasta)\s+(?:[a-z]\s*=\s*)?(\S+)\s*$",
        r"\s+entre\s+(\S+)\s+y\s+(\S+)\s*$",
        r"\s+/\s+(\S+)\s+y\s+(\S+)\s*$",  # 'entre' ya convertido a '/'
        r"\s+(?:para|con)\s+[a-z]\s+(?:de|desde)\s+(\S+)\s+(?:a|hasta)\s+(\S+)\s*$",
        r"\s+(?:para|con)\s+(\S+)\s*<=?\s*[a-z]\s*<=?\s*(\S+)\s*$",
    ]
    for p in patrones:
        m = re.search(p, t)
        if m:
            return t[: m.start()].strip(), m.group(1).strip(), m.group(2).strip()
    return t, None, None


def _var_principal(expr: Any, preferida: str | None = None) -> Any:
    sp = _sp()
    libres = sorted(getattr(expr, "free_symbols", set()), key=str)
    if preferida:
        return sp.Symbol(preferida)
    for nombre in ("x", "t", "s", "y", "z", "n"):
        for s in libres:
            if s.name == nombre:
                return s
    return libres[0] if libres else sp.Symbol("x")


def _quitar_diferencial(t: str) -> tuple[str, str | None]:
    m = re.search(r"\s*\*?\s*\bd([a-z])\s*$", t)
    if m:
        return t[: m.start()].strip(), m.group(1)
    m = re.search(r"\s*\*?\s*\bd([a-z])\b(?=\s+(?:de|desde|entre|en|\[))", t)
    if m:
        return (t[: m.start()] + t[m.end():]).strip(), m.group(1)
    return t, None


def _respecto(t: str) -> tuple[str, str | None]:
    m = re.search(r",?\s*(?:con\s+)?respecto\s+(?:a|de)\s+([a-z]\w*)", t)
    if m:
        return (t[: m.start()] + t[m.end():]).strip(), m.group(1)
    m = re.search(r",?\s*(?:en|para)\s+(?:la\s+)?variable\s+([a-z]\w*)", t)
    if m:
        return (t[: m.start()] + t[m.end():]).strip(), m.group(1)
    return t, None


def _limpiar_expr(t: str) -> str:
    t = re.sub(r"^(?:(?:de|del|a|la|el)\s+|f\s*\(\s*[a-z]\s*\)\s*=\s*|y\s*=\s*|f\s*=\s*)", "", t.strip())
    t = re.sub(r"^(?:de|del|la|el|funcion)\s+", "", t.strip())
    t = re.sub(r"^(?:f\s*\(\s*[a-z]\s*\)\s*=)\s*", "", t.strip())
    return t.strip(" ,:")


def _parsear_funcion_por_tramos(t: str) -> Any:
    """'-1 si x<0, 1 si x>=0' -> Piecewise."""
    sp = _sp()
    if " si " not in f" {t} ":
        return _parsear(t)
    partes = re.split(r";|,(?![^()]*\))|\by\b(?=\s*[-\w(]+\s+si\b)", t)
    tramos = []
    for p in partes:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"(.+?)\s+si\s+(.+)", p)
        if m:
            cond_txt = m.group(2).strip()
            cond = _parsear_condicion(cond_txt)
            tramos.append((_parsear(m.group(1)), cond))
        else:
            p2 = re.sub(r"\s+(?:en otro caso|e\.?o\.?c\.?|de lo contrario|otro caso)$", "", p)
            tramos.append((_parsear(p2), True))
    return sp.Piecewise(*tramos)


def _parsear_condicion(c: str) -> Any:
    sp = _sp()
    c = c.strip()
    m = re.match(r"(.+?)\s*(<=|<)\s*(.+?)\s*(<=|<)\s*(.+)$", c)
    if m:
        a, op1, x, op2, b = m.groups()
        izq = sp.Le(_parsear(a), _parsear(x)) if op1 == "<=" else sp.Lt(_parsear(a), _parsear(x))
        der = sp.Le(_parsear(x), _parsear(b)) if op2 == "<=" else sp.Lt(_parsear(x), _parsear(b))
        return sp.And(izq, der)
    for op, fn in (("<=", sp.Le), (">=", sp.Ge), ("<", sp.Lt), (">", sp.Gt)):
        if op in c:
            a, b = c.split(op, 1)
            return fn(_parsear(a), _parsear(b))
    return True


# ---------------------------------------------------------------------------
# Operaciones
# ---------------------------------------------------------------------------


def _verificado(ok: bool | None, como: str) -> str:
    if ok:
        return f"\n\n✓ Verificado: {como}."
    return ""


def op_derivada(t: str, graficar: bool) -> dict:
    sp = _sp()
    orden = 1
    m = re.search(r"\b(primera|segunda|tercera|cuarta|quinta|sexta|septima|octava|novena|decima)\b", t)
    if m:
        orden = _ORDINALES[m.group(1)]
    m = re.search(r"\b(\d+)\s*(?:-?(?:esima|a|va|da|ra|ta))?\s*derivada|derivada\s+(?:de\s+orden\s+)?(\d+)\b(?!\s*[+\-*/^)])", t)
    if m:
        orden = int(m.group(1) or m.group(2))
    m = re.search(r"\b(\d+)\s+veces\b", t)
    if m:
        orden = int(m.group(1))
        t = t[: m.start()] + t[m.end():]
    parcial = "parcial" in t
    t, var_txt = _respecto(t)
    m = re.match(r"^d\^?(\d*)\s*/\s*d([a-z])\^?\d*\s*(.*)$", t.strip())
    if m:
        if m.group(1):
            orden = int(m.group(1))
        var_txt = m.group(2)
        t = m.group(3)
    t = re.sub(r"\b(?:calcula\s+)?(?:la\s+)?(?:(?:primera|segunda|tercera|cuarta|quinta|sexta|septima|octava|novena|decima|\d+\s*-?\w*)\s+)?"
               r"(?:derivada|deriva|derivar|derivame|derive)s?\s*(?:parcial\s*)?(?:de\s+orden\s+\d+\s*)?(?:\d+\s+)?(?:de|del|a)?\s*", " ", t, count=1)
    t = re.sub(r"\b(?:primera|segunda|tercera|cuarta|quinta)\b|\bparcial\b|\bveces\b", " ", t)
    expr_txt = _limpiar_expr(t)
    f = _parsear(expr_txt)
    x = _var_principal(f, var_txt)
    d = sp.diff(f, x, orden)
    d_s = _intentar(lambda: sp.simplify(d), 8, d)
    if d_s is not None and len(sp.sstr(d_s)) <= len(sp.sstr(d)):
        d = d_s
    nombre = "Derivada" + (" parcial" if parcial else "") + ("" if orden == 1 else f" de orden {orden}")
    simb = ("∂" if parcial else "d") + (f"^{orden}" if orden > 1 else "")
    texto = (f"**{nombre}** respecto a **{x}**\n\n"
             f"{simb}/{('∂' if parcial else 'd')}{x}{'^' + str(orden) if orden > 1 else ''} [ {_txt(f)} ] = {_formatear_valor(d)}")
    fact = _intentar(lambda: sp.factor(d), 4, None)
    if fact is not None and fact != d and len(sp.sstr(fact)) < len(sp.sstr(d)) + 10 and not fact.is_number:
        texto += f"\n\nForma factorizada: `{_txt(fact)}`"
    graficas = []
    if graficar and len(f.free_symbols) <= 1:
        g = _grafica([(f, f"f({x})"), (d, f"f{chr(39) * min(orden, 3)}({x})")], x, -10, 10, "Función y su derivada")
        if g:
            graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def _integral_numerica(f: Any, x: Any, a: Any, b: Any) -> Any:
    import mpmath

    sp = _sp()
    g = sp.lambdify(x, f, modules="mpmath")
    mpmath.mp.dps = 30
    aa = mpmath.inf if a == sp.oo else (-mpmath.inf if a == -sp.oo else mpmath.mpf(str(sp.N(a, 35))))
    bb = mpmath.inf if b == sp.oo else (-mpmath.inf if b == -sp.oo else mpmath.mpf(str(sp.N(b, 35))))
    v1 = mpmath.quad(g, [aa, bb])
    try:
        v2 = mpmath.quad(g, [aa, bb], method="gauss-legendre")
    except Exception:  # noqa: BLE001
        v2 = v1
    return v1, v2


def op_integral(t: str, graficar: bool) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:calcula\s+)?(?:la\s+)?(?:integral(?:es)?|integra|integrar|integrame|antiderivada|primitiva)\s*(?:definida|indefinida|impropia)?\s*(?:de|del)?\s*", " ", t, count=1)
    t, var_resp = _respecto(t)
    t, a_txt, b_txt = _extraer_intervalo(t.strip())
    # Formato ∫_a^b
    m = re.match(r"^_\{?([^}^\s]+)\}?\s*\^\{?([^}\s]+)\}?\s*(.*)$", t.strip())
    if m:
        a_txt, b_txt, t = m.group(1), m.group(2), m.group(3)
    t, var_d = _quitar_diferencial(t.strip())
    expr_txt = _limpiar_expr(t)
    f = _parsear_funcion_por_tramos(expr_txt)
    x = _var_principal(f, var_d or var_resp)
    graficas: list[str] = []
    if a_txt is None:
        F = _intentar(lambda: sp.integrate(f, x), 20, None)
        if F is None or F.has(sp.Integral):
            F2 = _intentar(lambda: sp.integrate(sp.expand(f), x, risch=False), 10, None) if F is None else None
            if F2 is not None and not F2.has(sp.Integral):
                F = F2
        if F is None or F.has(sp.Integral):
            ser = _intentar(lambda: sp.integrate(sp.series(f, x, 0, 8).removeO(), x), 8, None)
            texto = (f"La integral ∫ {_txt(f)} d{x} **no tiene primitiva en funciones elementales** "
                     f"(ni en las funciones especiales que conozco).")
            if ser is not None:
                texto += f"\n\nAproximación por serie alrededor de 0: `{_txt(ser)} + …` + C"
            texto += "\n\nSi me das límites (por ejemplo «de 0 a 1») te doy el valor numérico exacto a 20 dígitos."
            return {"texto": texto, "graficas": graficas}
        Fs = _intentar(lambda: sp.simplify(F), 8, F)
        if Fs is not None and len(sp.sstr(Fs)) <= len(sp.sstr(F)):
            F = Fs
        F = _log_abs(F, x)
        ok =_intentar(lambda: sp.simplify(sp.diff(F, x) - f) == 0, 8, None)
        if not ok:
            ok = _intentar(lambda: all(abs(complex(sp.N((sp.diff(F, x) - f).subs(x, v)))) < 1e-9 for v in (sp.Rational(3, 7), sp.Rational(13, 10), sp.Rational(-5, 11)) if (sp.diff(F, x) - f).subs(x, v).is_finite), 6, None)
        bp = _bonito(F)
        texto = f"**Integral indefinida**\n\n∫ {_txt(f)} d{x} = **{_txt(F)} + C**" + (f"\n```\n{bp}  + C\n```" if bp else "") + _verificado(ok, f"al derivar el resultado se obtiene de nuevo {_txt(f)}")
        if graficar:
            g = _grafica([(f, f"f({x})"), (F, f"F({x}) (C=0)")], x, -10, 10, "Función y su primitiva")
            if g:
                graficas.append(g)
        return {"texto": texto, "graficas": graficas}

    a = _parsear(a_txt)
    b = _parsear(b_txt)
    v = _intentar(lambda: sp.integrate(f, (x, a, b)), 25, None)
    exacto_ok = v is not None and not v.has(sp.Integral)
    texto = f"**Integral definida** de {_txt(a)} a {_txt(b)}\n\n∫ {_txt(f)} d{x} = "
    if exacto_ok and (v in (sp.oo, -sp.oo) or v.has(sp.oo, -sp.oo)):
        texto += f"**{'+' if v == sp.oo else ('−' if v == -sp.oo else '')}∞**\n\nLa integral **diverge**: el área no es finita."
    elif exacto_ok and (v == sp.nan or v.has(sp.nan, sp.zoo)):
        texto += "**no converge**\n\nLa función tiene una singularidad no integrable en el intervalo (el área es infinita o no está definida)."
    elif exacto_ok:
        texto += _formatear_valor(v)
        try:
            v1, v2 = _intentar(lambda: _integral_numerica(f, x, a, b), 10, (None, None))
            if v1 is not None and abs(complex(sp.N(v)) - complex(v1)) < 1e-8 * (1 + abs(complex(v1))):
                texto += "\n\n✓ Verificado con integración numérica independiente (mpmath, 30 dígitos)."
        except Exception:  # noqa: BLE001
            pass
    else:
        res = _intentar(lambda: _integral_numerica(f, x, a, b), 20, (None, None))
        v1, v2 = res if res else (None, None)
        if v1 is None:
            texto += "**no pude evaluarla** con exactitud ni numéricamente; probablemente diverge."
        else:
            import mpmath

            if not mpmath.isfinite(v1) or abs(v1) > 1e15 or (abs(v1 - v2) > 1e-6 * (1 + abs(v1))):
                texto += "**probablemente diverge** (la aproximación numérica no se estabiliza)."
            else:
                texto += f"**≈ {_float_txt(sp.Float(str(mpmath.re(v1)), 20), 20)}**" + (
                    f" + {_float_txt(sp.Float(str(mpmath.im(v1)), 20), 20)}·i" if abs(mpmath.im(v1)) > 1e-15 else "")
                texto += "\n\n(No tiene forma cerrada elemental; valor numérico con 20 dígitos.)"
    if graficar or True:
        lo = sp.N(a) if a.is_finite else None
        hi = sp.N(b) if b.is_finite else None
        if lo is not None and hi is not None and lo.is_real and hi.is_real and len(f.free_symbols) <= 1:
            ancho = float(hi - lo) or 1.0
            g = _grafica_area(f, x, float(lo), float(hi), ancho) if graficar else None
            if g:
                graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def _log_abs(F: Any, x: Any) -> Any:
    """ln(u) -> ln|u| cuando u puede ser negativo para x real (convención de cálculo)."""
    sp = _sp()
    try:
        xr = sp.Symbol(x.name, real=True)
        cambios = {}
        for lg in F.atoms(sp.log):
            u = lg.args[0]
            if u.has(sp.I) or isinstance(u, sp.Abs) or u.has(sp.exp, sp.E):
                continue
            if u.subs(x, xr).is_positive:
                continue
            cambios[lg] = sp.log(sp.Abs(u))
        return F.xreplace(cambios) if cambios else F
    except Exception:  # noqa: BLE001
        return F


def _grafica_area(f: Any, x: Any, lo: float, hi: float, ancho: float) -> str | None:
    try:
        import numpy as np
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        sp = _sp()
        g = sp.lambdify(x, f, modules=["numpy", "scipy"])
        xs = np.linspace(lo - 0.25 * abs(ancho), hi + 0.25 * abs(ancho), 1500)
        with np.errstate(all="ignore"):
            ys = np.asarray(g(xs), dtype=complex) * np.ones_like(xs)
            ys = np.where(np.abs(ys.imag) < 1e-9, ys.real, np.nan)
            ys[~np.isfinite(ys)] = np.nan
        fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=110)
        ax.plot(xs, ys, color="#d0623f", lw=2, label=f"f({x}) = {_txt(f)[:40]}")
        msk = (xs >= min(lo, hi)) & (xs <= max(lo, hi))
        ax.fill_between(xs[msk], 0, np.nan_to_num(ys[msk]), color="#d0623f", alpha=0.25, label="área con signo")
        fin = ys[np.isfinite(ys)]
        if fin.size:
            a_, b_ = np.percentile(fin, [2, 98])
            pad = 0.15 * max(b_ - a_, 1e-6)
            ax.set_ylim(min(a_, 0) - pad, max(b_, 0) + pad)
        ax.axhline(0, color="#888", lw=0.8)
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=8)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        plt.close(fig)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return None


def op_limite(t: str, graficar: bool) -> dict:
    sp = _sp()
    direccion = None
    if re.search(r"por (?:la )?derecha|lateral derecho", t):
        direccion = "+"
    elif re.search(r"por (?:la )?izquierda|lateral izquierdo", t):
        direccion = "-"
    t = re.sub(r",?\s*(?:por (?:la )?(?:derecha|izquierda)|lateral (?:derecho|izquierdo))", "", t)
    var_txt, punto_txt = None, None
    m = re.search(r"\b(?:cuando|conforme|si|para)?\s*([a-z])\s*(?:tiende a|tiende al|->|=>|se acerca a|va a)\s*([^\s,]+)", t)
    if m:
        var_txt, punto_txt = m.group(1), m.group(2)
        t = (t[: m.start()] + " " + t[m.end():]).strip()
    m = re.match(r"^\s*(?:el\s+)?(?:limite|lim)\s*_?\{?\s*\(?([a-z])\s*->\s*([^\s,})]+)\)?\}?\s*(.*)$", t)
    if m:
        var_txt, punto_txt = m.group(1), m.group(2)
        t = m.group(3)
    t = re.sub(r"\b(?:el\s+)?(?:limite|lim)\b\s*(?:de|del)?\s*", " ", t, count=1)
    if punto_txt and punto_txt.endswith("+") and len(punto_txt) > 1:
        direccion, punto_txt = "+", punto_txt[:-1]
    elif punto_txt and punto_txt.endswith("-") and len(punto_txt) > 1 and punto_txt[:-1] not in ("",):
        direccion, punto_txt = "-", punto_txt[:-1]
    if punto_txt is None:
        punto_txt = "0"
    f = _parsear(_limpiar_expr(t))
    x = _var_principal(f, var_txt)
    a = _parsear(punto_txt)
    flecha = f"{x} → {_txt(a)}" + ("⁺" if direccion == "+" else ("⁻" if direccion == "-" else ""))
    titulo = f"**Límite** cuando {flecha}\n\nlim {_txt(f)} = "
    if direccion or a in (sp.oo, -sp.oo):
        d = direccion or ("-" if a == sp.oo else "+")
        v = _intentar(lambda: sp.limit(f, x, a, d), 20, None)
        if v is None:
            return {"texto": titulo + _limite_numerico(f, x, a, d), "graficas": []}
        texto = titulo + _formatear_limite(v)
    else:
        izq = _intentar(lambda: sp.limit(f, x, a, "-"), 15, None)
        der = _intentar(lambda: sp.limit(f, x, a, "+"), 15, None)
        if izq is None or der is None:
            texto = titulo + _limite_numerico(f, x, a, "+-")
        elif izq == der or (izq.is_finite and der.is_finite and sp.simplify(izq - der) == 0):
            texto = titulo + _formatear_limite(der)
        else:
            texto = (titulo + "**no existe** (los límites laterales son distintos)\n\n"
                     f"- Por la izquierda ({x} → {_txt(a)}⁻): {_formatear_limite(izq)}\n"
                     f"- Por la derecha ({x} → {_txt(a)}⁺): {_formatear_limite(der)}")
    graficas = []
    if graficar and len(f.free_symbols) <= 1:
        if a.is_finite:
            c = float(sp.N(a))
            g = _grafica([(f, f"f({x})")], x, c - 5, c + 5, f"Comportamiento cerca de {x} = {_txt(a)}")
        else:
            g = _grafica([(f, f"f({x})")], x, -50 if a == -sp.oo else 0.01, 50 if a == sp.oo else -0.01, "Comportamiento hacia el infinito")
        if g:
            graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def _formatear_limite(v: Any) -> str:
    sp = _sp()
    if v == sp.oo:
        return "**+∞** (crece sin límite)"
    if v == -sp.oo:
        return "**−∞** (decrece sin límite)"
    if v == sp.zoo:
        return "**∞** en magnitud (el signo depende de la dirección)"
    if isinstance(v, sp.AccumBounds):
        return f"**no existe**: la función oscila entre {_txt(v.min)} y {_txt(v.max)}"
    if v.has(sp.nan):
        return "**no existe** (indeterminado)"
    return _formatear_valor(v)


def _limite_numerico(f: Any, x: Any, a: Any, d: str) -> str:
    sp = _sp()
    try:
        vals = []
        for h in (1e-3, 1e-5, 1e-7):
            pts = []
            if a == sp.oo:
                pts = [1 / h]
            elif a == -sp.oo:
                pts = [-1 / h]
            else:
                if "+" in d:
                    pts.append(float(sp.N(a)) + h)
                if "-" in d:
                    pts.append(float(sp.N(a)) - h)
            vals.append([complex(sp.N(f.subs(x, p), 20)) for p in pts])
        ult = vals[-1]
        return f"**≈ {', '.join(_float_txt(sp.Float(v.real, 12), 12) for v in ult)}** (estimación numérica; no pude cerrarlo simbólicamente)"
    except Exception:  # noqa: BLE001
        return "**no pude determinarlo** ni simbólica ni numéricamente"


def op_laplace(t: str, graficar: bool, inversa: bool) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:la\s+)?(?:transformada\s+)?(?:inversa\s+)?(?:de\s+)?(?:la\s+)?(?:transformada\s+)?(?:inversa\s+)?(?:de\s+)?laplace\s*(?:inversa)?\s*(?:de|del)?\s*", " ", t, count=1)
    t = re.sub(r"\b(?:transformada|inversa)\b", " ", t)
    expr_txt = _limpiar_expr(re.sub(r"^\s*(?:f|F|y|g)\s*\(\s*[ts]\s*\)\s*=\s*", "", t.strip()))
    s, tt = sp.Symbol("s"), sp.Symbol("t", positive=True)
    f = _parsear_funcion_por_tramos(expr_txt)
    graficas = []
    if not inversa:
        libres = f.free_symbols
        var = next((v for v in libres if v.name == "t"), None) or next((v for v in libres if v.name == "x"), None) or (sorted(libres, key=str)[0] if libres else sp.Symbol("t"))
        if f.has(sp.DiracDelta):
            tt = sp.Symbol("t")  # con t>0 SymPy anula δ(t); el origen debe contar (ℒ{δ}=1)
        f_t = f.subs(var, tt)
        res = _intentar(lambda: sp.laplace_transform(f_t, tt, s), 25, None)
        if res is None:
            return {"texto": f"No pude obtener la transformada de Laplace de {_txt(f)} en forma cerrada (puede que no exista: la función crece más rápido que cualquier exponencial, como e^(t²)).", "graficas": []}
        F, a_conv, cond = res if isinstance(res, tuple) else (res, None, True)
        F = _intentar(lambda: sp.simplify(F), 8, F)
        if F.is_rational_function(s):
            num, den = sp.fraction(sp.cancel(sp.together(F)))
            Ff = sp.expand(num) / sp.factor(den)
            if len(sp.sstr(Ff)) < len(sp.sstr(F)):
                F = Ff
        texto = f"**Transformada de Laplace**\n\nℒ{{ {_txt(f_t)} }} = F(s) = {_formatear_valor(F)}"
        if a_conv is not None and a_conv != -sp.oo:
            texto += f"\n\nConverge para Re(s) > {_txt(a_conv)}."
        back = _intentar(lambda: sp.inverse_laplace_transform(F, s, tt), 15, None)
        if back is not None:
            dif = _intentar(lambda: sp.simplify(back.subs(sp.Heaviside(tt), 1) - f_t), 8, None)
            if dif == 0:
                texto += "\n\n✓ Verificado: la transformada inversa regresa a la función original."
        if graficar:
            g = _grafica([(f_t, f"f(t)")], tt, 0, 10, "Función en el dominio del tiempo")
            if g:
                graficas.append(g)
        return {"texto": texto, "graficas": graficas}
    libres = f.free_symbols
    var = next((v for v in libres if v.name == "s"), None) or (sorted(libres, key=str)[0] if libres else s)
    F = f.subs(var, s)
    Fp = _intentar(lambda: sp.apart(F, s), 8, None) if F.is_rational_function(s) else None
    ft = _intentar(lambda: sp.inverse_laplace_transform(Fp if Fp is not None else F, s, tt), 30, None)
    if ft is None or ft.has(sp.InverseLaplaceTransform):
        return {"texto": f"No encontré la transformada inversa de Laplace de {_txt(F)} en forma cerrada.", "graficas": []}
    ft = ft.subs(sp.Heaviside(tt), 1)
    ft = _intentar(lambda: sp.simplify(ft), 10, ft)
    texto = "**Transformada inversa de Laplace**\n\n"
    if Fp is not None and Fp != F:
        texto += f"Fracciones parciales: F(s) = `{_txt(Fp)}`\n\n"
    texto += f"ℒ⁻¹{{ {_txt(F)} }} = f(t) (para t ≥ 0) = {_formatear_valor(ft)}"
    ida = _intentar(lambda: sp.laplace_transform(ft, tt, s, noconds=True), 12, None)
    if ida is not None and _intentar(lambda: sp.simplify(ida - F) == 0, 8, False):
        texto += "\n\n✓ Verificado: al aplicar ℒ al resultado se recupera F(s)."
    if graficar or True:
        g = _grafica([(ft, "f(t)")], tt, 0, 10, "Respuesta en el tiempo") if graficar else None
        if g:
            graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def op_fourier(t: str, graficar: bool) -> dict:
    sp = _sp()
    N = 5
    m = re.search(r"\b(\d+)\s*(?:terminos|armonicos|armonicas)\b|\b(?:orden|hasta n\s*=)\s*(\d+)\b|\bn\s*=\s*(\d+)\s*$", t)
    if m:
        N = int(m.group(1) or m.group(2) or m.group(3))
        t = t[: m.start()] + t[m.end():]
    N = max(1, min(N, 60))
    t = re.sub(r",?\s*(?:con|usando|y)?\s*$", "", t)
    periodo = None
    m = re.search(r",?\s*(?:con\s+)?periodo\s+(?:t\s*=\s*)?(\S+)", t)
    if m:
        periodo = m.group(1)
        t = t[: m.start()] + t[m.end():]
    t = re.sub(r"\b(?:la\s+)?(?:calcula\s+)?(?:serie|series|desarrollo|expansion)\s+(?:trigonometrica\s+)?(?:de\s+)?fourier\s*(?:de|del|para)?\s*", " ", t, count=1)
    t, a_txt, b_txt = _extraer_intervalo(t.strip())
    t = re.sub(r",?\s*(?:en|con)\s*$", "", t.strip())
    expr_txt = _limpiar_expr(t)
    f = _parsear_funcion_por_tramos(expr_txt)
    x = _var_principal(f)
    if a_txt is not None:
        a, b = _parsear(a_txt), _parsear(b_txt)
    elif periodo is not None:
        T = _parsear(periodo)
        a, b = -T / 2, T / 2
    else:
        a, b = -sp.pi, sp.pi
    T = b - a
    L = T / 2
    w = sp.pi / L
    n = sp.Symbol("n", integer=True, positive=True)

    def integ(expr: Any) -> Any:
        r = _intentar(lambda: sp.integrate(expr, (x, a, b)), 20, None)
        if r is None or r.has(sp.Integral):
            return None
        return r

    a0 = integ(f)
    a0 = sp.simplify(a0 / L) if a0 is not None else None
    an = integ(f * sp.cos(n * w * x))
    bn = integ(f * sp.sin(n * w * x))
    an = _intentar(lambda: sp.simplify(an / L), 10, an / L) if an is not None else None
    bn = _intentar(lambda: sp.simplify(bn / L), 10, bn / L) if bn is not None else None

    def coef(k: int, trig: Any) -> Any:
        r = integ(f * trig(k * w * x))
        if r is None:
            import mpmath

            g = sp.lambdify(x, f * trig(k * w * x), "mpmath")
            return sp.Float(str(mpmath.quad(g, [float(sp.N(a)), float(sp.N(b))])), 15) / L
        return sp.nsimplify(sp.simplify(r / L)) if r.is_number else sp.simplify(r / L)

    if a0 is None:
        a0 = coef(0, sp.cos)
    suma = a0 / 2
    terminos_txt = []
    for k in range(1, N + 1):
        ak = an.subs(n, k) if an is not None and not an.has(sp.Piecewise) else coef(k, sp.cos)
        bk = bn.subs(n, k) if bn is not None and not bn.has(sp.Piecewise) else coef(k, sp.sin)
        ak, bk = sp.simplify(ak), sp.simplify(bk)
        suma += ak * sp.cos(k * w * x) + bk * sp.sin(k * w * x)
        terminos_txt.append(f"- n={k}: aₙ = {_txt(ak)}, bₙ = {_txt(bk)}")
    arg = f"n{x}" if w == 1 else f"{_txt(w)}·n{x}"
    f_desc = _txt(f) if not isinstance(f, sp.Piecewise) else "; ".join(
        f"{_txt(e)} si {_txt(c)}" if c is not sp.true else f"{_txt(e)} en otro caso" for e, c in f.args)
    texto = (f"**Serie de Fourier** de f({x}) = {f_desc} en [{_txt(a)}, {_txt(b)}] (periodo {_txt(T)})\n\n"
             f"f({x}) ~ a₀/2 + Σ [aₙ cos({arg}) + bₙ sin({arg})], n = 1, 2, 3, …\n\n"
             f"- a₀ = {_txt(a0)}\n")
    if an is not None:
        texto += f"- aₙ = {_txt(an)}\n"
    if bn is not None:
        texto += f"- bₙ = {_txt(bn)}\n"
    texto += f"\nPrimeros {N} coeficientes:\n" + "\n".join(terminos_txt)
    texto += f"\n\nSuma parcial S_{N}({x}):\n```\n{_txt(sp.expand(suma))}\n```"
    texto += "\n(En los saltos de f la serie converge al promedio de los límites laterales.)"
    graficas = []
    ai, bi = float(sp.N(a)), float(sp.N(b))
    g = _grafica_fourier(f, suma, x, ai, bi, N)
    if g:
        graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def _grafica_fourier(f: Any, suma: Any, x: Any, a: float, b: float, N: int) -> str | None:
    try:
        import numpy as np
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        sp = _sp()
        T = b - a
        xs = np.linspace(a - T, b + T, 3000)
        xe = (xs - a) % T + a
        gf = sp.lambdify(x, f, modules=["numpy", "scipy"])
        gs = sp.lambdify(x, suma, modules=["numpy", "scipy"])
        with np.errstate(all="ignore"):
            yf = np.asarray(gf(xe), dtype=float) * np.ones_like(xs)
            ys = np.asarray(gs(xs), dtype=float) * np.ones_like(xs)
        yf[~np.isfinite(yf)] = np.nan
        salto = np.abs(np.diff(yf)) > 0.2 * (np.nanmax(np.abs(yf)) + 1e-9) + 1e-9
        yf[1:][salto] = np.nan
        fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=110)
        ax.plot(xs, yf, color="#2f6fb2", lw=2, label="f (periódica)")
        ax.plot(xs, ys, color="#d0623f", lw=1.6, label=f"S_{N} (Fourier)")
        ax.axhline(0, color="#888", lw=0.8)
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=8)
        ax.set_title(f"Serie de Fourier con {N} términos", fontsize=10)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        plt.close(fig)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return None


def op_transformada_fourier(t: str, graficar: bool, inversa: bool) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:la\s+)?transformada\s+(?:inversa\s+)?de\s+fourier\s*(?:inversa)?\s*(?:de|del)?\s*", " ", t, count=1)
    f = _parsear_funcion_por_tramos(_limpiar_expr(t))
    x = _var_principal(f)
    k = sp.Symbol("omega", real=True)
    if inversa:
        r = _intentar(lambda: sp.inverse_fourier_transform(f.subs(x, k), k, sp.Symbol("t", real=True)), 25, None)
        nombre = "Transformada inversa de Fourier"
    else:
        r = _intentar(lambda: sp.fourier_transform(f, x, k), 25, None)
        nombre = "Transformada de Fourier"
    if r is None or r.has(sp.FourierTransform, sp.InverseFourierTransform):
        return {"texto": f"No pude obtener la {nombre.lower()} de {_txt(f)} en forma cerrada (puede existir sólo en sentido de distribuciones).", "graficas": []}
    r = _intentar(lambda: sp.simplify(r), 8, r)
    texto = f"**{nombre}** (convención F(ω) = ∫ f(x)·e^(−2πiωx) dx)\n\n{_formatear_valor(r)}"
    return {"texto": texto, "graficas": []}


def op_taylor(t: str, graficar: bool) -> dict:
    sp = _sp()
    orden = 6
    m = re.search(r"\b(?:orden|grado|hasta (?:el )?(?:orden|grado|termino))\s*(\d+)|\b(\d+)\s*terminos", t)
    if m:
        orden = int(m.group(1) or m.group(2))
        t = t[: m.start()] + t[m.end():]
    centro = "0"
    m = re.search(r"\b(?:alrededor de|en torno a|centrad[ao] en|en)\s+(?:[a-z]\s*=\s*)?([^\s,]+)\s*", t)
    t2 = re.sub(r"\b(?:la\s+)?(?:serie|polinomio|desarrollo)\s+de\s+(?:taylor|maclaurin)\s*(?:de|del|para)?\s*", " ", t, count=1)
    if m and "maclaurin" not in t:
        centro = m.group(1)
        t2 = re.sub(r"\b(?:alrededor de|en torno a|centrad[ao] en|en)\s+(?:[a-z]\s*=\s*)?" + re.escape(m.group(1)) + r"\s*", " ", t2)
    t2 = re.sub(r",?\s*(?:hasta|de|con)?\s*$", "", t2.strip())
    f = _parsear(_limpiar_expr(t2))
    x = _var_principal(f)
    a = _parsear(centro)
    orden = max(1, min(orden, 40))
    ser = _intentar(lambda: sp.series(f, x, a, orden + 1), 20, None)
    if ser is None:
        return {"texto": f"No pude desarrollar {_txt(f)} en serie alrededor de {x} = {_txt(a)} (puede tener una singularidad ahí).", "graficas": []}
    pol = ser.removeO()
    # Términos en orden ascendente de potencias de (x - a)
    u = sp.Symbol("u")
    pol_u = sp.expand(pol.subs(x, u + a))
    base = "x" if a == 0 else f"({_txt(x - a)})"
    terminos = []
    for k in range(0, orden + 1):
        c = sp.simplify(pol_u.coeff(u, k))
        if c == 0:
            continue
        pot = "" if k == 0 else (base if k == 1 else f"{base}^{k}")
        if k == 0:
            terminos.append(_txt(c))
        elif c == 1:
            terminos.append(pot)
        elif c == -1:
            terminos.append("-" + pot)
        else:
            cs = _txt(c)
            terminos.append((f"({cs})" if (" " in cs) else cs) + "·" + pot)
    cuerpo = " + ".join(terminos).replace("+ -", "- ") if terminos else "0"
    texto = (f"**Serie de {'Maclaurin' if a == 0 else 'Taylor'}** de {_txt(f)} alrededor de {x} = {_txt(a)} (orden {orden})\n\n"
             f"{_txt(f)} = **{cuerpo}** + O({base}^{orden + 1})")
    graficas = []
    if graficar or True:
        c = float(sp.N(a)) if a.is_finite else 0.0
        g = _grafica([(f, "f"), (pol, f"Taylor orden {orden}")], x, c - 4, c + 4, "Función vs. polinomio de Taylor") if graficar else None
        if g:
            graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def op_suma(t: str, graficar: bool) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:la\s+)?(?:sumatoria|suma|serie)\s*(?:de|del)?\s*", " ", t, count=1)
    var_txt, lo_txt, hi_txt = "n", "1", "oo"
    m = re.search(r"(?:desde|de|para)\s+([a-z])\s*=\s*(\S+)\s+(?:hasta|a)\s+(\S+)\s*$", t)
    if m:
        var_txt, lo_txt, hi_txt = m.group(1), m.group(2), m.group(3)
        t = t[: m.start()]
    f = _parsear(_limpiar_expr(t))
    k = sp.Symbol(var_txt, integer=True)
    f = f.subs(sp.Symbol(var_txt), k)
    lo, hi = _parsear(lo_txt), _parsear(hi_txt)
    v = _intentar(lambda: sp.summation(f, (k, lo, hi)), 20, None)
    texto = f"**Suma** Σ {_txt(f)} para {k} = {_txt(lo)} … {_txt(hi)}\n\n"
    if v is not None and not v.has(sp.Sum):
        if v in (sp.oo, -sp.oo) or v.has(sp.oo):
            texto += "**Diverge** (la suma crece sin límite)."
        else:
            texto += "= " + _formatear_valor(v)
    else:
        try:
            import mpmath

            g = sp.lambdify(k, f, "mpmath")
            val = mpmath.nsum(g, [float(lo), mpmath.inf if hi == sp.oo else float(hi)])
            texto += f"≈ **{_float_txt(sp.Float(str(val), 20), 20)}** (valor numérico; sin forma cerrada conocida)"
        except Exception:  # noqa: BLE001
            texto += "No pude determinar si converge."
    return {"texto": texto, "graficas": []}


def _formatear_conjunto(sol: Any, x: Any) -> str:
    sp = _sp()
    if sol == sp.S.EmptySet:
        return "**sin solución**"
    if sol == sp.S.Reals:
        return "**todos los reales** (es una identidad)"
    if sol == sp.S.Complexes:
        return "**todos los complejos** (es una identidad)"
    if isinstance(sol, sp.FiniteSet):
        return ", ".join(f"**{x} = {_txt(v)}**" + (f" ≈ {_decimal(v, 12)}" if not v.is_Rational and _decimal(v, 12) else "") for v in sol)
    if isinstance(sol, sp.Union):
        return " ó ".join(_formatear_conjunto(p, x) for p in sol.args)
    if isinstance(sol, sp.ImageSet):
        lam = sol.lamda
        nn = sp.Symbol("n")
        expr = lam.expr.subs(lam.variables[0], nn)
        return f"**{x} = {_txt(expr)}**, n ∈ ℤ"
    if isinstance(sol, sp.Interval):
        return f"**{x} ∈ {_txt(sol)}**".replace("Interval.open", "").replace("Interval", "")
    if isinstance(sol, sp.Complement) or isinstance(sol, sp.Intersection):
        return f"**{_txt(sol)}**"
    return f"**{_txt(sol)}**"


def op_resolver(t: str, graficar: bool) -> dict:
    sp = _sp()
    var_txt = None
    m = re.search(r"\b(?:para|despejando|despeja|respecto a|en terminos de)\s+([a-z])\b\s*$", t)
    if m:
        var_txt = m.group(1)
        t = t[: m.start()]
    m = re.match(r"^\s*despeja\s+(?:a\s+)?([a-z])\s+(?:de|en)\s+(.*)$", t)
    if m:
        var_txt, t = m.group(1), m.group(2)
    t = re.sub(r"\b(?:resuelve|resolver|resuelva|soluciona|despeja|encuentra|halla|calcula)\s*(?:la|el|las|los)?\s*(?:ecuacion(?:es)?|sistema(?:\s+de\s+ecuaciones)?|inecuacion|desigualdad)?\s*[:,]?\s*", " ", t, count=1)
    t = re.sub(r"\b(?:las\s+)?(?:raices|ceros|soluciones)\s+(?:de|del)\s+", " ", t)
    t = re.sub(r"^\s*(?:la|el)?\s*(?:ecuacion|sistema)\s*:?\s*", "", t.strip())
    if "=" not in t and not re.search(r"[<>]", t):
        t = t.strip() + " = 0"
    partes = []
    for trozo in re.split(r";|,(?![^()\[\]]*[)\]])", t):
        # 'y' como conjunción sólo si separa dos ecuaciones completas: "x+y=3 y x-y=1"
        piezas = re.split(r"\s+y\s+", trozo)
        actual = ""
        for pz in piezas:
            if actual and re.search(r"[=<>]", actual) and re.search(r"[=<>]", pz):
                partes.append(actual)
                actual = pz
            else:
                actual = f"{actual} y {pz}" if actual else pz
        if actual.strip():
            partes.append(actual)
    partes = [p.strip() for p in partes if p.strip()]
    ecs, desig = [], []
    for p in partes:
        p = _limpiar_expr(p)
        m = re.match(r"(.+?)\s*(<=|>=|!=|<|>|==|=)\s*(.+)$", p)
        if not m:
            continue
        lhs, op, rhs = _parsear(m.group(1)), m.group(2), _parsear(m.group(3))
        if op in ("=", "=="):
            ecs.append(sp.Eq(lhs, rhs))
        elif op == "!=":
            ecs.append(sp.Ne(lhs, rhs))
        else:
            desig.append({"<": sp.Lt, ">": sp.Gt, "<=": sp.Le, ">=": sp.Ge}[op](lhs, rhs))
    if desig and not ecs:
        libres = set().union(*[d.free_symbols for d in desig])
        x = sp.Symbol(var_txt) if var_txt else _var_principal(desig[0])
        sol = _intentar(lambda: sp.solveset(sp.And(*desig) if len(desig) > 1 else desig[0], x, sp.S.Reals), 20, None)
        if sol is None:
            sol = _intentar(lambda: sp.reduce_inequalities(desig, [x]), 15, None)
        texto = "**Desigualdad**\n\n" + " , ".join(_txt(d) for d in desig) + "\n\nSolución: " + (_formatear_conjunto(sol, x) if sol is not None else "no pude resolverla")
        return {"texto": texto, "graficas": []}
    if not ecs:
        raise ValueError("sin ecuación")
    libres = sorted(set().union(*[e.free_symbols for e in ecs]), key=str)
    graficas: list[str] = []
    if len(ecs) == 1:
        e = ecs[0]
        x = sp.Symbol(var_txt) if var_txt else _var_principal(e)
        if x not in e.free_symbols:
            ok = _intentar(lambda: sp.simplify(e.lhs - e.rhs) == 0, 5, None)
            return {"texto": "La igualdad es " + ("**verdadera**" if ok else "**falsa**") + f": {_txt(e.lhs)} {'=' if ok else '≠'} {_txt(e.rhs)}" + (f"\n\n({_txt(e.lhs)} = {_formatear_valor(sp.simplify(e.lhs))}, {_txt(e.rhs)} = {_formatear_valor(sp.simplify(e.rhs))})" if not ok else ""), "graficas": []}
        expr = e.lhs - e.rhs
        reales = _intentar(lambda: sp.solveset(e, x, sp.S.Reals), 20, None)
        complejos = _intentar(lambda: sp.solveset(e, x, sp.S.Complexes), 20, None) if len(libres) == 1 else None
        if len(libres) > 1:
            sols = _intentar(lambda: sp.solve(e, x), 20, None)
            texto = f"**Despejando {x}** en {_txt(e.lhs)} = {_txt(e.rhs)}\n\n"
            if sols:
                texto += "\n".join(f"- **{x} = {_txt(s)}**" for s in sols)
            else:
                texto += "No encontré un despeje cerrado."
            return {"texto": texto, "graficas": []}
        texto = f"**Ecuación** {_txt(e.lhs)} = {_txt(e.rhs)}\n\n"
        if isinstance(reales, sp.ConditionSet) or reales is None:
            raices = _raices_numericas(expr, x)
            texto += ("Soluciones reales (numéricas, 15 dígitos): " + ", ".join(f"**{x} ≈ {r}**" for r in raices)) if raices else "No encontré soluciones reales en [-100, 100]."
            texto += "\n\n(Es una ecuación trascendente sin solución cerrada; usé el método de Newton/secante desde muchos puntos.)"
        else:
            texto += "Soluciones reales: " + _formatear_conjunto(reales, x)
            if complejos is not None and isinstance(complejos, sp.FiniteSet) and (isinstance(reales, sp.FiniteSet) or reales == sp.S.EmptySet) and complejos != reales:
                extra = sp.FiniteSet(*[c for c in complejos if c not in reales])
                if extra:
                    texto += "\n\nSoluciones complejas: " + _formatear_conjunto(extra, x)
            if isinstance(reales, sp.FiniteSet) and reales:
                ok = all(_intentar(lambda r=r: sp.simplify(expr.subs(x, r)) == 0 or abs(complex(sp.N(expr.subs(x, r), 30))) < 1e-20, 5, False) for r in reales)
                texto += _verificado(ok, "al sustituir cada solución la ecuación se cumple")
        if graficar:
            g = _grafica([(e.lhs, _txt(e.lhs)), (e.rhs, _txt(e.rhs))], x, -10, 10, "Las soluciones son los cruces")
            if g:
                graficas.append(g)
        return {"texto": texto, "graficas": graficas}
    vars_ = [sp.Symbol(v) for v in re.findall(r"[a-z]", var_txt)] if var_txt else libres
    sols = _intentar(lambda: sp.solve(ecs, vars_, dict=True), 25, None)
    texto = "**Sistema de ecuaciones**\n\n" + "\n".join(f"- {_txt(e.lhs)} = {_txt(e.rhs)}" for e in ecs) + "\n\n"
    if sols is None:
        texto += "No pude resolverlo en el tiempo disponible."
    elif not sols:
        lin = _intentar(lambda: sp.linsolve(ecs, vars_), 10, None)
        texto += "**Sin solución** (el sistema es incompatible)." if lin in (None, sp.S.EmptySet) else f"Soluciones: {_txt(lin)}"
    else:
        for i, sdict in enumerate(sols, 1):
            texto += (f"Solución {i}: " if len(sols) > 1 else "Solución: ") + ", ".join(f"**{k} = {_txt(v)}**" for k, v in sdict.items()) + "\n"
            faltan = [v for v in vars_ if v not in sdict]
            if faltan:
                texto += f"  (infinitas soluciones: {', '.join(map(str, faltan))} libre)\n"
        ok = all(_intentar(lambda s=s: all(sp.simplify(e.lhs.subs(s) - e.rhs.subs(s)) == 0 for e in ecs), 6, False) for s in sols)
        texto += _verificado(ok, "todas las ecuaciones se cumplen con la solución")
    return {"texto": texto, "graficas": []}


def _raices_numericas(expr: Any, x: Any) -> list[str]:
    sp = _sp()
    import mpmath

    mpmath.mp.dps = 30
    g = sp.lambdify(x, expr, "mpmath")
    halladas: list[Any] = []
    for x0 in [i * 0.73 for i in range(-137, 138)]:
        try:
            r = mpmath.findroot(g, x0, tol=1e-25, maxsteps=60)
            if abs(mpmath.im(r)) > 1e-12 or abs(r) > 100:
                continue
            r = mpmath.re(r)
            if abs(g(r)) > 1e-12:
                continue
            if all(abs(r - h) > 1e-9 for h in halladas):
                halladas.append(r)
        except Exception:  # noqa: BLE001
            continue
        if len(halladas) >= 12:
            break
    halladas.sort()
    return [mpmath.nstr(r, 15) for r in halladas]


def op_edo(t: str, graficar: bool) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:resuelve|resolver|soluciona)\s*(?:la)?\s*(?:ecuacion diferencial|edo)?\s*[:,]?\s*", " ", t, count=1)
    t = re.sub(r"\b(?:la\s+)?(?:ecuacion diferencial|edo)\s*[:,]?\s*", " ", t)
    indep = "t" if re.search(r"\bt\b", t) and not re.search(r"\bx\b", t) else "x"
    xv = sp.Symbol(indep)
    y = sp.Function("y")
    segmentos = [p.strip() for p in re.split(r";|,|\bcon\b|\bsi\b|\by\s+(?=y'*\()", t) if p.strip()]
    ics: dict[Any, Any] = {}
    ics_txt: list[str] = []
    ecuacion = None
    for seg in segmentos:
        m = re.match(r"^y('*)\(\s*([^)]+)\)\s*=\s*(.+)$", seg)
        if m and not re.search(r"\b" + indep + r"\b", m.group(2)):
            orden = len(m.group(1))
            punto = _parsear(m.group(2))
            valor = _parsear(m.group(3))
            clave = y(xv).diff(xv, orden).subs(xv, punto) if orden else y(punto)
            ics[clave] = valor
            ics_txt.append(f"y{m.group(1)}({_txt(punto)}) = {_txt(valor)}")
            continue
        if "=" in seg or "'" in seg:
            ecuacion = seg
    if ecuacion is None:
        raise ValueError("sin EDO")
    # Marcadores sin dígitos ni guiones bajos (el parser los dejaría intactos)
    letras = "ABCDEFGHIJ"
    simbolos: dict[str, Any] = {"YFUNC": y(xv)}

    def reemplazar_derivadas(s: str) -> str:
        def rep_k(k: int) -> str:
            nombre = "YDER" + letras[k]
            simbolos[nombre] = sp.Derivative(y(xv), (xv, k))
            return f" {nombre} "

        sin_letra = r"(?<![A-Za-z_])"
        s = re.sub(sin_letra + r"y('+)(?:\(\s*" + indep + r"\s*\))?", lambda m: rep_k(len(m.group(1))), s)
        s = re.sub(r"\bd\^?(\d?)\s*y\s*/\s*d" + indep + r"\^?\d?", lambda m: rep_k(int(m.group(1) or 1)), s)
        s = re.sub(sin_letra + r"y\s*\(\s*" + indep + r"\s*\)", " YFUNC ", s)
        s = re.sub(sin_letra + r"y(?![A-Za-z_])", " YFUNC ", s)
        return s

    ecuacion = reemplazar_derivadas(ecuacion)
    lhs_txt, _, rhs_txt = ecuacion.partition("=")
    if not rhs_txt.strip():
        rhs_txt = "0"

    def parse_edo(s: str) -> Any:
        return _parsear(s, {k: sp.Symbol(k) for k in simbolos}).xreplace({sp.Symbol(k): v for k, v in simbolos.items()})

    eq = sp.Eq(parse_edo(lhs_txt), parse_edo(rhs_txt))
    sol = _intentar(lambda: sp.dsolve(eq, y(xv), ics=ics or None), 30, None)
    if sol is None:
        return {"texto": f"No pude resolver la ecuación diferencial {_txt(eq.lhs)} = {_txt(eq.rhs)} en forma cerrada.", "graficas": []}
    sols = sol if isinstance(sol, list) else [sol]
    def edo_txt(e: Any) -> str:
        s = _txt(e)
        for k in range(9, 0, -1):
            s = s.replace(f"Derivative(y(x), (x, {k}))".replace("x", indep), "y" + "'" * k)
            s = s.replace(f"Derivative(y({indep}), {indep})", "y'")
        return s.replace(f"y({indep})", "y")

    texto = f"**Ecuación diferencial** {edo_txt(eq.lhs)} = {edo_txt(eq.rhs)}\n\n"
    if ics:
        texto += "Condiciones: " + ", ".join(ics_txt) + "\n\n"
    for s in sols:
        texto += f"**{_txt(s.lhs)} = {_txt(s.rhs)}**\n"
    ok = _intentar(lambda: all(sp.checkodesol(eq, s)[0] for s in sols), 10, None)
    texto += _verificado(ok, "la solución satisface la ecuación (checkodesol)")
    graficas = []
    if graficar and ics and len(sols) == 1:
        g = _grafica([(sols[0].rhs, "y")], xv, 0, 10, "Solución del problema de valor inicial")
        if g:
            graficas.append(g)
    return {"texto": texto, "graficas": graficas}


def op_algebra(t: str, accion: str, graficar: bool) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:factoriza\w*|factorizacion\s+de|simplifica\w*|reduce|expande|expandir|desarrolla\w*|"
               r"descompon\w*\s+en\s+fracciones\s+parciales|fracciones\s+parciales\s+de)\s*(?:de|del|la|el)?\s*", " ", t, count=1)
    f = _parsear(_limpiar_expr(t))
    if accion == "factorizar" and f.is_Integer:
        fac = sp.factorint(f)
        partes = " × ".join(f"{p}^{e}" if e > 1 else str(p) for p, e in sorted(fac.items()))
        primo = " (es **primo**)" if sp.isprime(f) else ""
        return {"texto": f"**Factorización en primos** de {int(f):,}\n\n{int(f):,} = **{partes}**{primo}", "graficas": []}
    if accion == "factorizar":
        r = _intentar(lambda: sp.factor(f), 15, f)
        r2 = _intentar(lambda: sp.factor(f, extension=sp.I), 8, None) if r == f else None
        texto = f"**Factorización**\n\n{_txt(f)} = {_formatear_valor(r)}"
        if r == f:
            texto += "\n\n(No se puede factorizar más sobre los racionales.)"
            if r2 is not None and r2 != f:
                texto += f"\n\nSobre los complejos: `{_txt(r2)}`"
    elif accion == "expandir":
        r = sp.expand(f)
        texto = f"**Desarrollo**\n\n{_txt(f)} = {_formatear_valor(r)}"
    elif accion == "parciales":
        x = _var_principal(f)
        r = _intentar(lambda: sp.apart(sp.together(f), x), 15, f)
        texto = f"**Fracciones parciales**\n\n{_txt(f)} = {_formatear_valor(r)}"
    else:
        r = _intentar(lambda: sp.simplify(f), 15, f)
        r2 = _intentar(lambda: sp.trigsimp(r), 6, r)
        if r2 is not None and len(sp.sstr(r2)) < len(sp.sstr(r)):
            r = r2
        texto = f"**Simplificación**\n\n{_txt(f)} = {_formatear_valor(r)}"
    return {"texto": texto, "graficas": []}


def op_matriz(t: str, graficar: bool) -> dict:
    sp = _sp()
    accion = "mostrar"
    for clave, nombre in (("determinante", "det"), ("inversa", "inv"), ("transpuesta", "T"), ("traspuesta", "T"),
                          ("eigen", "eig"), ("valores propios", "eig"), ("autovalores", "eig"), ("vectores propios", "eigv"),
                          ("rango", "rank"), ("traza", "trace"), ("escalonada", "rref"), ("gauss", "rref")):
        if clave in t:
            accion = nombre
            break
    m = re.search(r"\[\s*\[.*\]\s*\]", t)
    if not m:
        raise ValueError("sin matriz")
    resto = t[: m.start()] + " M " + t[m.end():]
    M = sp.Matrix(_parsear(m.group(0)))
    otras = list(re.finditer(r"\[\s*\[.*?\]\s*\]", t))
    if len(otras) > 1 or re.search(r"[*+\-]\s*\[\[|\]\]\s*[*+\-^]", t):
        expr_txt = re.sub(r"\b(?:determinante|inversa|transpuesta|de la|de|la|calcula|matriz)\b", " ", t)
        v = _parsear(expr_txt)
        return {"texto": "**Resultado matricial**\n\n" + _formatear_valor(v), "graficas": []}
    if accion == "det":
        texto = f"**Determinante**\n\n```\n{sp.pretty(M)}\n```\ndet = {_formatear_valor(M.det())}"
    elif accion == "inv":
        d = M.det()
        if d == 0:
            texto = "La matriz es **singular** (determinante 0): **no tiene inversa**."
        else:
            texto = f"**Matriz inversa** (det = {_txt(d)})\n\n" + _formatear_valor(M.inv())
    elif accion == "T":
        texto = "**Transpuesta**\n\n" + _formatear_valor(M.T)
    elif accion in ("eig", "eigv"):
        vals = M.eigenvals()
        texto = "**Valores propios**\n\n" + "\n".join(f"- λ = {_txt(k)} (multiplicidad {v})" for k, v in vals.items())
        if accion == "eigv" or "vector" in t:
            for val, mult, vecs in M.eigenvects():
                texto += f"\n\nλ = {_txt(val)}: " + ", ".join(_txt(list(v)) for v in vecs)
    elif accion == "rank":
        texto = f"**Rango** = **{M.rank()}**"
    elif accion == "trace":
        texto = f"**Traza** = {_formatear_valor(M.trace())}"
    elif accion == "rref":
        texto = "**Forma escalonada reducida**\n\n" + _formatear_valor(M.rref()[0])
    else:
        texto = _formatear_valor(M)
    return {"texto": texto, "graficas": []}


def op_graficar(t: str) -> dict:
    sp = _sp()
    t = re.sub(r"\b(?:grafica\w*|graficar|plot(?:ea)?|dibuja\w*|traza)\s*(?:la\s+)?(?:funcion\s+)?(?:de|del)?\s*", " ", t, count=1)
    t, a_txt, b_txt = _extraer_intervalo(t.strip())
    partes = [p.strip() for p in re.split(r";|,(?![^()]*\))|\s+y\s+(?=[a-z]+\s*\(|[-\d(])", t) if p.strip()]
    funcs = []
    for p in partes:
        p = re.sub(r"^\s*(?:[fgh]\s*\(\s*[a-z]\s*\)|y)\s*=\s*", "", _limpiar_expr(p))
        funcs.append(_parsear_funcion_por_tramos(p))
    if not funcs:
        raise ValueError("sin función")
    libres = set().union(*[f.free_symbols for f in funcs])
    x = _var_principal(sp.Add(*funcs)) if libres else sp.Symbol("x")
    a = float(sp.N(_parsear(a_txt))) if a_txt else -10.0
    b = float(sp.N(_parsear(b_txt))) if b_txt else 10.0
    if a == b:
        b = a + 1
    if a > b:
        a, b = b, a
    a = max(a, -1e6)
    b = min(b, 1e6)
    g = _grafica([(f, _txt(f)) for f in funcs], x, a, b, "Gráfica")
    texto = "**Gráfica** de " + ", ".join(f"`{_txt(f)}`" for f in funcs) + f" para {x} ∈ [{_float_txt(sp.Float(a, 8), 8)}, {_float_txt(sp.Float(b, 8), 8)}]"
    info = []
    for f in funcs:
        if len(f.free_symbols) == 1:
            ceros = _intentar(lambda f=f: sp.solveset(f, x, sp.Interval(a, b)), 6, None)
            if isinstance(ceros, sp.FiniteSet) and 0 < len(ceros) <= 8:
                info.append(f"Cortes con el eje {x} de `{_txt(f)}`: " + ", ".join(_txt(c) for c in ceros))
            sing = _intentar(lambda f=f: sp.singularities(f, x, sp.Interval(a, b)), 6, None)
            if isinstance(sing, sp.FiniteSet) and 0 < len(sing) <= 8:
                info.append(f"Asíntotas/singularidades de `{_txt(f)}` en {x} = " + ", ".join(_txt(c) for c in sing))
    if info:
        texto += "\n\n" + "\n".join(f"- {i}" for i in info)
    if not g:
        texto += "\n\n(No pude dibujarla: la función no toma valores reales en ese intervalo.)"
    return {"texto": texto, "graficas": [g] if g else []}


def op_evaluar(t: str, graficar: bool) -> dict:
    sp = _sp()
    expr_txt = _limpiar_expr(t)
    m = re.match(r"^(?:es\s+)?(\d+)\s+(?:es\s+)?(?:un\s+)?(?:numero\s+)?primo$|^es\s+primo\s+(?:el\s+)?(\d+)$", expr_txt)
    if m:
        n = int(m.group(1) or m.group(2))
        if sp.isprime(n):
            return {"texto": f"**Sí**, {n:,} es primo.", "graficas": []}
        fac = sp.factorint(n)
        return {"texto": f"**No**, {n:,} no es primo: {n:,} = " + " × ".join(f"{p}^{e}" if e > 1 else str(p) for p, e in sorted(fac.items())), "graficas": []}
    m = re.match(r"^(mcd|mcm|gcd|lcm|maximo comun divisor|minimo comun multiplo)\s*(?:de)?\s*\(?(.+?)\)?$", expr_txt)
    if m:
        nums = [_parsear(v) for v in re.split(r",|\by\b|\s+", m.group(2)) if v.strip()]
        fn = sp.gcd if m.group(1) in ("mcd", "gcd", "maximo comun divisor") else sp.lcm
        from functools import reduce

        return {"texto": f"**{'MCD' if fn is sp.gcd else 'MCM'}** de {', '.join(map(str, nums))} = **{reduce(fn, nums)}**", "graficas": []}
    if re.search(r"(?<![<>!=])=(?!=)|[<>]", expr_txt):
        return op_resolver(expr_txt, graficar)
    # Nunca convertir palabras en variables: "ahora cuanto es 23*232" no es a·h·o·r·a·23·232.
    sin_func = re.sub(_FUNCIONES + r"|\b(?:pi|oo|e|i|x|y|z|t|n|log10|sqrt|cbrt|raiz|abs|factorial)\b", " ", expr_txt)
    if re.search(r"[a-zñ]{2,}", sin_func) and re.search(r"\d", expr_txt):
        cuentas = re.findall(r"[-(]?[\d.(][\d\s+\-*/^().,%!]*[\d)!%]", expr_txt)
        cuentas = [c.strip() for c in cuentas if re.search(r"\d\s*[+\-*/^%!]|\)\s*[*/^]", c)]
        if not cuentas:
            raise ValueError("palabras sin una operación clara")
        expr_txt = max(cuentas, key=len)
    v = _parsear(expr_txt)
    if isinstance(v, (sp.Eq, sp.Rel)) if hasattr(sp, "Rel") else isinstance(v, sp.Eq):
        return op_resolver(expr_txt, graficar)
    if isinstance(v, (list, tuple)):
        return {"texto": ", ".join(_formatear_valor(sp.sympify(e)) for e in v), "graficas": []}
    if isinstance(v, sp.MatrixBase):
        return {"texto": _formatear_valor(v), "graficas": []}
    if hasattr(v, "free_symbols") and v.free_symbols:
        s = _intentar(lambda: sp.simplify(v), 10, v)
        texto = f"{_txt(v)} = {_formatear_valor(s)}"
        if graficar and len(v.free_symbols) == 1:
            g = _grafica([(v, _txt(v))], next(iter(v.free_symbols)), -10, 10)
            return {"texto": texto, "graficas": [g] if g else []}
        return {"texto": texto, "graficas": []}
    v = sp.sympify(v)
    esp = _explicar_especial(v)
    entrada = _entrada_bonita(expr_txt)
    if esp:
        return {"texto": f"{entrada} → {esp}", "graficas": []}
    vs = v
    if not v.is_Rational:
        vs = _intentar(lambda: sp.nsimplify(sp.simplify(v)) if sp.simplify(v).is_Rational else sp.simplify(v), 8, v)
        if vs is None or len(sp.sstr(vs)) > len(sp.sstr(v)) + 5:
            vs = v
    texto = f"{entrada} = {_formatear_valor(vs)}"
    if getattr(vs, "is_number", False) and vs.is_number and not vs.is_real and vs.is_finite:
        texto += f"\n\nForma polar: |z| = {_txt(sp.simplify(sp.Abs(vs)))}, arg(z) = {_txt(sp.simplify(sp.arg(vs)))}"
    # Raíces: mostrar todas las raíces complejas si se pidió raíz n-ésima
    m = re.match(r"^raiz\(([^,]+),(\d+)\)$", expr_txt.replace(" ", ""))
    if m and int(m.group(2)) > 1:
        base = _parsear(m.group(1))
        nn = int(m.group(2))
        if nn <= 12 and base.is_number:
            z = sp.Symbol("z")
            todas = sp.solve(z ** nn - base, z)
            if len(todas) > 1:
                texto += "\n\nTodas las raíces " + (f"{nn}-ésimas" if nn > 3 else ("cuadradas" if nn == 2 else "cúbicas")) + " (en ℂ): " + ", ".join(f"`{_txt(r)}`" for r in todas)
    return {"texto": texto, "graficas": []}


def _entrada_bonita(expr_txt: str) -> str:
    """Muestra la operación tal como la escribió el usuario (sin reordenar)."""
    s = expr_txt.strip()
    for _ in range(5):
        s = re.sub(r"raiz\(([^(),]+|\([^()]*\)),2\)", r"√(\1)", s)
        s = re.sub(r"raiz\(([^(),]+|\([^()]*\)),3\)", r"∛(\1)", s)
        s = re.sub(r"raiz\(([^(),]+|\([^()]*\)),4\)", r"∜(\1)", s)
        s = re.sub(r"raiz\(([^(),]+|\([^()]*\)),(\d+)\)", r"raíz_\2(\1)", s)
    s = re.sub(r"\(\((\d+)/100\)\)|\((\d+)/100\)", lambda m: f"{m.group(1) or m.group(2)}%", s)
    s = s.replace("**", "^").replace("*pi/180", "°")
    solo_numeros = not re.search(r"[a-z]", re.sub(r"\b(?:pi|oo|log10|log|ln|sin|cos|tan|exp|factorial|abs)\b", "", s))
    s = s.replace("*", " × " if solo_numeros else "·")
    s = s.replace("pi", "π").replace("oo", "∞")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s*([+\-/])\s*(?=\S)", r" \1 ", s) if solo_numeros else s
    s = re.sub(r"(^|[(^ ])\s*-\s+(?=\d)", r"\1-", s)
    return s.strip()


# ---------------------------------------------------------------------------
# Enrutador principal
# ---------------------------------------------------------------------------


def _resolver_interno(texto: str) -> dict | None:
    original = texto
    t0 = _canon(texto)
    graficar = bool(re.search(r"\b(grafica\w*|graficar|plot\w*|dibuja\w*|traza|con grafica|y grafica)\b", t0))
    t = normalizar(texto)
    t = re.sub(r"^/(?:mate|calcular|graf\w*)\s*", "", t)
    t = _limpiar_relleno(t)
    # quitar "y grafica(la)" del final
    t = re.sub(r"[,;]?\s*(?:y\s+)?(?:grafica(?:la|lo|las|los)?|graficala|con (?:su )?grafica)\s*$", "", t).strip()

    if "[[" in t:
        return op_matriz(t, graficar)
    if re.search(r"\blaplace\b", t):
        inversa = bool(re.search(r"\binversa\b", t))
        return op_laplace(t, graficar, inversa)
    if re.search(r"\b(serie|series|desarrollo|expansion)\s+(?:trigonometrica\s+)?de\s+fourier\b", t):
        return op_fourier(t, True)
    if re.search(r"transformada\s+(?:inversa\s+)?de\s+fourier", t):
        return op_transformada_fourier(t, graficar, "inversa" in t)
    if re.search(r"\b(taylor|maclaurin)\b", t):
        return op_taylor(t, graficar)
    if re.search(r"\by'|\bdy\s*/\s*d[xt]|ecuacion diferencial|\bedo\b", t):
        return op_edo(t, graficar)
    if re.search(r"\b(?:limite|lim)\b", t):
        return op_limite(t, graficar)
    if re.search(r"\b(?:integral\w*|integra|integrar|integrame|antiderivada|primitiva)\b", t):
        return op_integral(t, graficar)
    if re.search(r"\b(?:deriva\w*|derive)\b|^d\^?\d*\s*/\s*d[a-z]", t):
        return op_derivada(t, graficar)
    if re.search(r"\b(?:sumatoria|suma de|serie de)\b", t) and re.search(r"\b[a-z]\s*=\s*\S+\s+(?:hasta|a)\b|\boo\b", t):
        return op_suma(t, graficar)
    if re.search(r"\bfracciones parciales\b", t):
        return op_algebra(t, "parciales", graficar)
    if re.search(r"\bfactoriza\w*|\bfactorizacion\b", t):
        return op_algebra(t, "factorizar", graficar)
    if re.search(r"\b(?:expande|expandir|desarrolla\w*)\b", t):
        return op_algebra(t, "expandir", graficar)
    if re.search(r"\b(?:simplifica\w*|reduce)\b", t):
        return op_algebra(t, "simplificar", graficar)
    if re.search(r"\b(?:resuelve|resolver|soluciona|despeja\w*|raices de|ceros de|soluciones de|ecuacion|sistema)\b", t):
        return op_resolver(t, graficar)
    if graficar:
        return op_graficar(t)
    return op_evaluar(t, graficar)


_AYUDA = (
    "No logré entender la expresión matemática. Escríbela así y te la resuelvo exacto:\n"
    "- `53 x 233`, `2^100`, `raiz cubica de -27`, `15% de 340`\n"
    "- `deriva x^3 sen(x)`, `segunda derivada de e^(2x)`\n"
    "- `integral de x e^x dx`, `integral de e^(-x^2) de -oo a oo`\n"
    "- `limite de sen(x)/x cuando x tiende a 0`\n"
    "- `resuelve x^2 - 5x + 6 = 0`, `x + y = 3; x - y = 1`\n"
    "- `transformada de laplace de t^2 e^(-t)`, `inversa de laplace de 1/(s^2+4)`\n"
    "- `serie de fourier de x de -pi a pi 6 terminos`\n"
    "- `grafica tan(x) y 1/x de -5 a 5`"
)


def resolver(texto: str, fuerte: bool | None = None) -> dict | None:
    """Resuelve una consulta matemática. Nunca lanza excepciones.

    Devuelve None si no parece matemática y no se pudo interpretar (para que
    Tal conteste normalmente), o un dict {texto, graficas}.
    """
    if fuerte is None:
        t = _canon(texto)
        fuerte = bool(_PALABRAS_FUERTES.search(t)) or t.startswith("/mate") or t.startswith("/calcular")
    try:
        r = _con_tiempo(lambda: _resolver_interno(texto), 55)
        if r and r.get("texto"):
            r["graficas"] = [g for g in r.get("graficas") or [] if g]
            return r
    except _Timeout:
        return {"texto": "Ese cálculo simbólico es demasiado pesado para hacerlo en menos de un minuto. Prueba dándome límites numéricos (te doy el valor con 20 dígitos) o simplificando la expresión.", "graficas": []}
    except Exception:  # noqa: BLE001
        pass
    if fuerte:
        return {"texto": _AYUDA, "graficas": []}
    return None


# ---------------------------------------------------------------------------
# Servidor JSON por líneas
# ---------------------------------------------------------------------------


def _servidor() -> None:
    salida = sys.stdout
    sys.stdout = sys.stderr  # cualquier print accidental no rompe el protocolo
    try:
        salida.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    _sp()
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    salida.write(json.dumps({"listo": True}) + "\n")
    salida.flush()
    for linea in sys.stdin:
        linea = linea.strip()
        if not linea:
            continue
        try:
            req = json.loads(linea)
            r = resolver(str(req.get("texto") or ""), req.get("fuerte"))
        except Exception as exc:  # noqa: BLE001
            r = {"texto": f"(motor matemático) {exc}", "graficas": []}
        payload = {"ok": True, "resultado": r, "reciclar": RECICLAR}
        salida.write(json.dumps(payload, ensure_ascii=False) + "\n")
        salida.flush()
        if RECICLAR:
            break


if __name__ == "__main__":
    if "--servidor" in sys.argv:
        _servidor()
    else:
        consulta = " ".join(a for a in sys.argv[1:])
        res = resolver(consulta)
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        print(res["texto"] if res else "(no es matemática)")
        if res and res.get("graficas"):
            print(f"[{len(res['graficas'])} gráfica(s)]")
