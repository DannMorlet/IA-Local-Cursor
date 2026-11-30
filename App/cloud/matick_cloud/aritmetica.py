"""Aritmética racional local para el chat y el catálogo de herramientas."""
import ast
import operator
import re
from fractions import Fraction

TOOL = {"type": "function", "function": {
    "name": "calcular_exacto",
    "description": "Calcula una expresión con decimales, paréntesis, +, -, * y /. Devuelve un entero o fracción exacta.",
    "parameters": {"type": "object", "properties": {"expresion": {"type": "string"}}, "required": ["expresion"]},
}}
_OPERACIONES = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_PEDIDO = re.compile(r"¿?(?:cu[aá]nto (?:es|da)|calcula)\s+([0-9().+*/×÷ −-]{1,512})\??", re.I)


_NUMERO = r"([+-]?[0-9]+(?:\.[0-9]+)?)"
_VERBALES = [
    (re.compile(r"(?:usa calcular_exacto para )?" + verbo + " " + _NUMERO + " " + conector + " " + _NUMERO + r"[.!]?", re.I), signo)
    for verbo, conector, signo in (
        ("multiplicar?", "por", "×"), ("divid(?:e|ir)", "entre", "÷"),
        ("sumar?", "(?:y|con)", "+"),
    )
]


def calcular(expresion):
    if not isinstance(expresion, str) or len(expresion) > 512:
        raise ValueError("Se admite una expresión de hasta 512 caracteres.")
    fuente = expresion.strip().translate(str.maketrans("×÷−", "*/-"))
    if not re.fullmatch(r"[0-9().+*/ -]+", fuente):
        raise ValueError("Usa números decimales, paréntesis y operadores aritméticos.")
    try:
        raiz = ast.parse(fuente, mode="eval").body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("La expresión está incompleta o mal formada.") from exc
    if sum(1 for _ in ast.walk(raiz)) > 200:
        raise ValueError("La expresión supera el límite de operaciones.")

    def valor(nodo):
        if isinstance(nodo, ast.Constant) and type(nodo.value) in (int, float):
            return Fraction(ast.get_source_segment(fuente, nodo))
        if isinstance(nodo, ast.UnaryOp) and isinstance(nodo.op, (ast.UAdd, ast.USub)):
            numero = valor(nodo.operand)
            return -numero if isinstance(nodo.op, ast.USub) else numero
        if isinstance(nodo, ast.BinOp) and type(nodo.op) in _OPERACIONES:
            return _OPERACIONES[type(nodo.op)](valor(nodo.left), valor(nodo.right))
        raise ValueError("Operador no admitido. Usa +, -, * o /.")

    try:
        return str(valor(raiz))
    except ZeroDivisionError as exc:
        raise ValueError("No se puede dividir entre cero.") from exc


def respuesta_directa(texto):
    texto = texto.strip()
    if len(texto) > 550:
        return None
    pedido = _PEDIDO.fullmatch(texto)
    if pedido:
        expresion = pedido[1].strip()
    else:
        for patron, operador in _VERBALES:
            operacion = patron.fullmatch(texto)
            if operacion:
                expresion = f"{operacion[1]} {operador} {operacion[2]}"
                break
        else:
            return None
    try:
        return f"{expresion} = {calcular(expresion)}"
    except ValueError:
        return None
