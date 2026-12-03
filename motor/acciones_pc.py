"""Acciones de PC que Tal aprende a planear: comandos de Windows, teclado, mouse, apps e internet.

Tal no mueve el mouse por sí mismo: escribe una acción en JSON y este módulo la valida,
la compara y, solo cuando corresponde, la ejecuta.

Formato (lo que Tal escribe después de "Accion PC: <intención>\\nHaz: "):
    {"a":"cmd","c":"Get-PSDrive C"}          comando de PowerShell
    {"a":"tecla","k":"ctrl+s"}               combinación de teclas
    {"a":"escribir","t":"hola"}               escribir texto
    {"a":"clic","o":"Guardar"}                clic en un control por su nombre
    {"a":"abrir","p":"notepad"}               abrir una app de la lista blanca
    {"a":"web","q":"clima en monterrey"}      buscar en internet
    {"a":"nada"}                              el mensaje no pide una acción de PC

Reglas de seguridad:
- Durante la práctica autónoma NADA se ejecuta salvo comandos de solo lectura comprobados por el
  analizador oficial de PowerShell (`analizador_ps.ps1`) contra `CMDLETS_SOLO_LECTURA`.
- En el chat, los comandos de solo lectura corren directo; todo lo demás (teclado, clics, abrir apps,
  internet) requiere que Morlet confirme.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import subprocess
import threading
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any

AQUI = Path(__file__).resolve().parent
PREFIJO_INTENCION = "Accion PC: "
PREFIJO_PLAN = "\nHaz: "

CMDLETS_SOLO_LECTURA = [
    "get-psdrive", "get-volume", "get-process", "get-service", "get-date", "get-childitem", "get-location",
    "get-ciminstance", "get-netipaddress", "get-netadapter", "get-computerinfo", "get-hotfix", "get-timezone",
    "get-culture", "get-host", "get-item", "get-itemproperty", "get-uptime", "get-printer", "get-disk",
    "test-path", "resolve-path", "measure-object", "select-object", "sort-object", "where-object",
    "format-table", "format-list", "group-object", "select-string", "out-string",
]

APPS_PERMITIDAS = {
    "notepad": "notepad.exe", "bloc de notas": "notepad.exe", "calculadora": "calc.exe", "calc": "calc.exe",
    "paint": "mspaint.exe", "explorador": "explorer.exe", "explorer": "explorer.exe",
    "administrador de tareas": "taskmgr.exe", "taskmgr": "taskmgr.exe", "configuracion": "ms-settings:",
    "chrome": "chrome.exe", "edge": "msedge.exe", "terminal": "wt.exe", "powershell": "powershell.exe",
}

ACCIONES = {"cmd": "c", "tecla": "k", "escribir": "t", "clic": "o", "abrir": "p", "web": "q"}


# ---------------------------------------------------------------------------
# Analizador persistente de PowerShell
# ---------------------------------------------------------------------------

class AnalizadorPS:
    """Un solo proceso powershell.exe analiza miles de comandos sin ejecutarlos."""

    def __init__(self) -> None:
        self._cache: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._p = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(AQUI / "analizador_ps.ps1")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        self._p.stdin.write(json.dumps(CMDLETS_SOLO_LECTURA) + "\n")
        self._p.stdin.flush()

    def analizar(self, comando: str) -> dict[str, Any]:
        comando = comando.strip()
        if comando in self._cache:
            return self._cache[comando]
        with self._lock:
            self._p.stdin.write(base64.b64encode(comando.encode("utf-8")).decode("ascii") + "\n")
            self._p.stdin.flush()
            linea = self._p.stdout.readline()
        r = json.loads(linea.lstrip("﻿")) if linea else {"parse": False, "seguro": False, "motivo": "analizador caído", "canon": ""}
        self._cache[comando] = r
        return r

    def cerrar(self) -> None:
        try:
            self._p.stdin.close()
            self._p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self._p.kill()


_ANALIZADOR: AnalizadorPS | None = None


def analizador() -> AnalizadorPS:
    global _ANALIZADOR
    if _ANALIZADOR is None or _ANALIZADOR._p.poll() is not None:
        _ANALIZADOR = AnalizadorPS()
    return _ANALIZADOR


# ---------------------------------------------------------------------------
# Formato, normalización y verificación
# ---------------------------------------------------------------------------

def plan_json(accion: dict[str, str]) -> str:
    return json.dumps(accion, ensure_ascii=False, separators=(",", ":"))


def parsear(texto: str) -> dict[str, str] | None:
    """Devuelve la acción si es JSON válido con un tipo y su único campo; None si no."""
    try:
        d = json.loads(texto)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(d, dict) and d == {"a": "nada"}:
        return {"a": "nada"}
    if not isinstance(d, dict) or d.get("a") not in ACCIONES:
        return None
    campo = ACCIONES[d["a"]]
    if set(d) != {"a", campo} or not isinstance(d[campo], str) or not d[campo].strip():
        return None
    return {"a": d["a"], campo: d[campo].strip()}


def _plano(t: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^\w+ ]+", " ", t).split())


_VACIAS = {"de", "en", "el", "la", "los", "las", "un", "una", "y", "a", "para", "por", "que", "del", "al"}


def clave_efecto(accion: dict[str, str]) -> str | None:
    """Dos acciones con la misma clave tienen el mismo efecto. None si la acción no es válida."""
    a = accion["a"]
    if a == "nada":
        return "nada"
    v = accion[ACCIONES[a]]
    if a == "cmd":
        r = analizador().analizar(v)
        return "cmd:" + r["canon"] if r.get("seguro") else None
    if a == "tecla":
        partes = [p.strip() for p in _plano(v.replace("+", " + ")).split("+") if p.strip()]
        mods = sorted(p for p in partes if p in {"ctrl", "alt", "shift", "win"})
        resto = [p for p in partes if p not in mods]
        return "tecla:" + "+".join(mods + resto)
    if a == "abrir":
        app = APPS_PERMITIDAS.get(_plano(v))
        return "abrir:" + app if app else None
    if a == "web":
        return "web:" + " ".join(sorted(set(_plano(v).split()) - _VACIAS))
    return f"{a}:{_plano(v)}"  # escribir y clic


def mismo_efecto(pred: dict[str, str] | None, oro: dict[str, str]) -> bool:
    if pred is None or pred["a"] != oro["a"]:
        return False
    k = clave_efecto(pred)
    return k is not None and k == clave_efecto(oro)


# ---------------------------------------------------------------------------
# Ejecución real (solo desde el chat)
# ---------------------------------------------------------------------------

def requiere_confirmacion(accion: dict[str, str]) -> bool:
    if accion["a"] == "cmd":
        return not analizador().analizar(accion["c"]).get("seguro")
    return True


def ejecutar_comando_lectura(comando: str, segundos: int = 20) -> dict[str, Any]:
    r = analizador().analizar(comando)
    if not r.get("seguro"):
        return {"ok": False, "error": f"No lo ejecuté: {r.get('motivo') or 'no es de solo lectura'}."}
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", comando + " | Out-String -Width 160"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=segundos,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"El comando tardó más de {segundos} s."}
    return {"ok": p.returncode == 0, "salida": (p.stdout or "").strip()[:6000], "error": (p.stderr or "").strip()[:1500]}


# Teclado real con SendInput (Win32). Solo se usa tras la confirmación de Morlet.
_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "enter": 0x0D, "esc": 0x1B, "tab": 0x09,
       "espacio": 0x20, "space": 0x20, "borrar": 0x08, "backspace": 0x08, "supr": 0x2E, "delete": 0x2E,
       "arriba": 0x26, "abajo": 0x28, "izquierda": 0x25, "derecha": 0x27, "inicio": 0x24, "fin": 0x23,
       **{f"f{i}": 0x6F + i for i in range(1, 13)}}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("relleno", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def _enviar(eventos: list[tuple[int, int, int]]) -> None:
    arr = (_INPUT * len(eventos))()
    for i, (vk, scan, flags) in enumerate(eventos):
        arr[i].type = 1
        arr[i].ki = _KEYBDINPUT(vk, scan, flags, 0, 0)
    ctypes.windll.user32.SendInput(len(eventos), arr, ctypes.sizeof(_INPUT))


def ejecutar_tecla(combo: str) -> dict[str, Any]:
    partes = [p for p in _plano(combo.replace("+", " + ")).split("+") if p.strip()]
    vks = []
    for p in (x.strip() for x in partes):
        if p in _VK:
            vks.append(_VK[p])
        elif len(p) == 1 and p.isalnum():
            vks.append(ord(p.upper()))
        else:
            return {"ok": False, "error": f"No conozco la tecla «{p}»."}
    _enviar([(vk, 0, 0) for vk in vks] + [(vk, 0, 2) for vk in reversed(vks)])
    return {"ok": True, "salida": f"Presioné {combo}."}


def ejecutar_escribir(texto: str) -> dict[str, Any]:
    ev = []
    for ch in texto[:2000]:
        ev += [(0, ord(ch), 4), (0, ord(ch), 4 | 2)]  # KEYEVENTF_UNICODE, con y sin KEYUP
    _enviar(ev)
    return {"ok": True, "salida": f"Escribí {len(texto)} caracteres."}


def ejecutar(accion: dict[str, str]) -> dict[str, Any]:
    """Ejecuta de verdad. El llamador ya obtuvo la confirmación cuando hacía falta."""
    a = accion["a"]
    if a == "cmd":
        return ejecutar_comando_lectura(accion["c"])
    if a == "tecla":
        return ejecutar_tecla(accion["k"])
    if a == "escribir":
        return ejecutar_escribir(accion["t"])
    if a == "abrir":
        app = APPS_PERMITIDAS.get(_plano(accion["p"]))
        if not app:
            return {"ok": False, "error": f"«{accion['p']}» no está en la lista de apps permitidas."}
        os.startfile(app)  # noqa: S606
        return {"ok": True, "salida": f"Abrí {accion['p']}."}
    if a == "web":
        os.startfile("https://duckduckgo.com/?q=" + urllib.parse.quote_plus(accion["q"]))  # noqa: S606
        return {"ok": True, "salida": f"Abrí la búsqueda «{accion['q']}» en tu navegador."}
    if a == "clic":
        return {"ok": False, "error": "Todavía no puedo dar clic por nombre: falta conectar UI Automation."}
    return {"ok": False, "error": "Acción desconocida."}
