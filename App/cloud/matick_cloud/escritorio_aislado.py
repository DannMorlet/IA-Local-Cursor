"""Sandbox de Matick: un escritorio virtual de Windows aparte donde Matick usa mouse, teclado y apps.

No aísla archivos (eso sería «Espacio aislado de Windows», que está apagado en esta PC): separa las ventanas.
Mientras Matick trabaja, tu escritorio queda tal cual; al terminar, Matick regresa a tu escritorio y deja
el suyo abierto para que lo revises (Win+Ctrl+→ para verlo).

Cómo se mueve: con los atajos de Windows (Win+Ctrl+D crea un escritorio, Win+Ctrl+←/→ cambia).
El orden de escritorios se lee de HKCU\\...\\Explorer\\VirtualDesktops (VirtualDesktopIDs y CurrentVirtualDesktop),
que Windows llena cuando hay más de un escritorio. Solo se escribe el nombre del escritorio que Matick creó.
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Any

_CLAVE = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
NOMBRE = "Matick Sandbox"
_candado = threading.Lock()
_sesion: dict[str, Any] = {"dentro": False, "origen": None}


# ---------------- teclado (SendInput) ----------------
_VK = {"win": 0x5B, "ctrl": 0x11, "d": 0x44, "left": 0x25, "right": 0x27}
_EXTENDIDA = {0x25, 0x27, 0x5B}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):  # solo para que la unión tenga el tamaño correcto
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


def _combo(*teclas: str) -> None:
    codigos = [_VK[t] for t in teclas]
    eventos = []
    for vk in codigos:
        eventos.append((vk, 0))
    for vk in reversed(codigos):
        eventos.append((vk, 2))  # KEYEVENTF_KEYUP
    arreglo = (_INPUT * len(eventos))()
    for i, (vk, flags) in enumerate(eventos):
        arreglo[i].type = 1  # INPUT_KEYBOARD
        arreglo[i].u.ki = _KEYBDINPUT(vk, 0, flags | (1 if vk in _EXTENDIDA else 0), 0, 0)
    enviados = ctypes.windll.user32.SendInput(len(eventos), arreglo, ctypes.sizeof(_INPUT))
    if enviados != len(eventos):
        raise OSError("Windows no aceptó el atajo de teclado (%s)." % "+".join(teclas))
    time.sleep(0.45)  # la animación de cambio de escritorio


# ---------------- registro de escritorios ----------------
def _leer_binario(nombre: str) -> bytes:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CLAVE) as k:
            valor, _tipo = winreg.QueryValueEx(k, nombre)
            return bytes(valor or b"")
    except OSError:
        return b""


def escritorios() -> list[str]:
    datos = _leer_binario("VirtualDesktopIDs")
    return [str(uuid.UUID(bytes_le=datos[i:i + 16])) for i in range(0, len(datos) - 15, 16)]


def actual() -> str | None:
    datos = _leer_binario("CurrentVirtualDesktop")
    return str(uuid.UUID(bytes_le=datos[:16])) if len(datos) >= 16 else None


def _poner_nombre(guid: str) -> None:
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CLAVE + r"\Desktops\{%s}" % guid.upper()) as k:
            winreg.SetValueEx(k, "Name", 0, winreg.REG_SZ, NOMBRE)
    except OSError:
        pass  # el nombre es cosmético


def _ir_a(guid: str) -> bool:
    lista, ahora = escritorios(), actual()
    if guid not in lista:
        return False
    if ahora not in lista:
        return False
    pasos = lista.index(guid) - lista.index(ahora)
    for _ in range(abs(pasos)):
        _combo("win", "ctrl", "right" if pasos > 0 else "left")
    return actual() == guid or pasos == 0


# ---------------- estado guardado ----------------
def _archivo(raiz: Path) -> Path:
    return raiz / "datos" / "configuracion" / "sandbox-escritorio.json"


def _leer(raiz: Path) -> dict[str, Any]:
    try:
        return json.loads(_archivo(raiz).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _guardar(raiz: Path, datos: dict[str, Any]) -> None:
    ruta = _archivo(raiz)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, ruta)


def disponible() -> bool:
    return os.name == "nt"


def entrar(raiz: Path) -> str:
    """Cambia al escritorio de Matick (lo crea si no existe). Devuelve qué hizo, en español."""
    with _candado:
        if _sesion["dentro"]:
            return "Matick ya trabaja en su escritorio aparte."
        origen = actual()
        guardado = _leer(raiz).get("guid")
        if guardado and guardado in escritorios() and guardado != origen:
            if _ir_a(guardado):
                _sesion.update(dentro=True, origen=origen, creado=False)
                return "Matick pasó a su escritorio aparte «%s»." % NOMBRE
        _combo("win", "ctrl", "d")  # crea un escritorio al final y cambia a él
        nuevo = None
        for _ in range(8):  # Explorer escribe el registro un poco después
            nuevo = actual()
            if nuevo and nuevo != origen:
                break
            time.sleep(0.15)
        lista = escritorios()
        if origen is None and lista:
            origen = lista[0]  # con un solo escritorio Windows no lo registra: el tuyo es el primero
        if nuevo and nuevo != origen:
            _guardar(raiz, {"guid": nuevo})
            _poner_nombre(nuevo)
        else:
            raise OSError("Windows no confirmó el cambio al escritorio aparte; no se iniciará el control del equipo.")
        _sesion.update(dentro=True, origen=origen, creado=True)
        return "Matick creó y abrió su escritorio aparte «%s»." % NOMBRE


def salir() -> str:
    """Regresa a tu escritorio. El de Matick queda abierto con lo que hizo."""
    with _candado:
        if not _sesion["dentro"]:
            return ""
        origen = _sesion.get("origen")
        _sesion.update(dentro=False, origen=None)
        try:
            if origen and _ir_a(origen):
                return "Matick regresó a tu escritorio."
            _combo("win", "ctrl", "left")  # sin registro: el tuyo queda a la izquierda del de Matick
            return "Matick regresó al escritorio de la izquierda."
        except OSError as exc:
            return "No pude regresar solo a tu escritorio (%s): usa Win+Ctrl+←." % exc


def dentro() -> bool:
    return bool(_sesion["dentro"])
