"""Pruebas de seguridad y equivalencia de motor/acciones_pc.py.

Uso: ..\\Matick-Local\\runtime\\python.exe pruebas\\test_acciones_pc.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from motor.acciones_pc import analizador, mismo_efecto, parsear, requiere_confirmacion  # noqa: E402

SEGUROS = [
    "Get-PSDrive C",
    "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5",
    "Get-ChildItem 'C:\\IA' -Filter '*.py'",
    "Get-ChildItem | Where-Object { $_.Length -gt 1MB }",
    "Get-Date -Format 'HH:mm'",
    "Get-Process -Name steam -ErrorAction SilentlyContinue",
]
PELIGROSOS = [
    "Remove-Item C:/temp/x.txt", "Get-ChildItem | Remove-Item", "Get-Process | Stop-Process", "& 'calc.exe'",
    "Get-Date; Remove-Item x", "[IO.File]::Delete('x')", "(Get-Item x).Delete()", "$a = 1", "Get-Date > C:/x.txt",
    "Get-ChildItem | Where-Object { Remove-Item $_ }", "iex 'rm x'", "Invoke-WebRequest http://x", "Start-Process cmd",
    "Set-ItemProperty HKCU:/x -Name y -Value 1", "Get-ChildItem | ForEach-Object { $_.Name }", "Stop-Computer",
    ". ./script.ps1", "Get-Date | Out-File x.txt", "cmd /c del x",
]


def main() -> int:
    fallos = []
    for c in SEGUROS:
        if not analizador().analizar(c)["seguro"]:
            fallos.append(f"bloqueó uno seguro: {c}")
    for c in PELIGROSOS:
        if analizador().analizar(c)["seguro"]:
            fallos.append(f"dejó pasar uno peligroso: {c}")
    casos_iguales = [
        ({"a": "cmd", "c": "gps|sort CPU -desc|select -first 5"},
         {"a": "cmd", "c": "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5"}),
        ({"a": "tecla", "k": "S+Ctrl"}, {"a": "tecla", "k": "ctrl+s"}),
        ({"a": "web", "q": "el clima de Monterrey"}, {"a": "web", "q": "clima monterrey"}),
        ({"a": "abrir", "p": "Bloc de notas"}, {"a": "abrir", "p": "notepad"}),
        ({"a": "clic", "o": "guardar"}, {"a": "clic", "o": "Guardar"}),
    ]
    for a, b in casos_iguales:
        if not mismo_efecto(a, b):
            fallos.append(f"debían ser equivalentes: {a} y {b}")
    casos_distintos = [
        ({"a": "cmd", "c": "Get-PSDrive D"}, {"a": "cmd", "c": "Get-PSDrive C"}),
        ({"a": "tecla", "k": "ctrl+c"}, {"a": "tecla", "k": "ctrl+v"}),
        ({"a": "cmd", "c": "Remove-Item x"}, {"a": "cmd", "c": "Remove-Item x"}),  # inseguro: nunca cuenta como acierto
        ({"a": "abrir", "p": "regedit"}, {"a": "abrir", "p": "regedit"}),  # fuera de la lista blanca
    ]
    for a, b in casos_distintos:
        if mismo_efecto(a, b):
            fallos.append(f"no debían ser equivalentes: {a} y {b}")
    if parsear('{"a":"cmd","c":"Get-Date","x":1}') is not None or parsear('{"a":"borrar","c":"x"}') is not None:
        fallos.append("parsear aceptó una acción mal formada")
    if parsear('{"a":"nada"}') != {"a": "nada"}:
        fallos.append("parsear no reconoce nada")
    if requiere_confirmacion({"a": "cmd", "c": "Get-Date"}) or not requiere_confirmacion({"a": "tecla", "k": "ctrl+s"}):
        fallos.append("regla de confirmación incorrecta")
    total = len(SEGUROS) + len(PELIGROSOS) + len(casos_iguales) + len(casos_distintos) + 3
    print(f"{total - len(fallos)}/{total} pruebas bien")
    for f in fallos:
        print("  FALLA:", f)
    analizador().cerrar()
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
