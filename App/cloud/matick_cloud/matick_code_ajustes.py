"""Opciones de Matick Code (Configuración → Matick Code), cada una con efecto real.

Se guardan en datos\\configuracion\\matick-code.json. Este módulo además:
- mantiene la PC despierta mientras Matick trabaja o mientras Morlet Reloj está en uso (SetThreadExecutionState),
- hace parpadear el botón de Matick en la barra de tareas cuando termina y la ventana no está enfocada (FlashWindowEx),
- arma las instrucciones de «Estilo de salida» y «Resumen y próximos pasos» para el modelo,
- decide si un sitio está en «Sitios permitidos» del navegador interno.
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

DEFAULTS: dict[str, Any] = {
    # Apariencia y vista
    "tema_codigo": "oscuro",            # oscuro | claro
    "fuente_codigo": "",                # vacío = Consolas
    "tamano_codigo": 13,                # 10..22 px
    "vista_pasos": "detallada",         # detallada | compacta
    "estilo_salida": "predeterminado",  # predeterminado | explicativo | breve | aprendizaje
    # Sesiones
    "mantener_activa": True,
    "activa_con_bateria": False,
    "parpadear": True,
    "sugerencias": False,
    "resumen_pasos": False,
    # Navegador y control remoto
    "sitios_permitidos": [],
    "reloj_conectar": True,
    "reloj_inicia_conversaciones": True,
    "reloj_mantener_activa": False,
    # Flujos
    "flujos_paralelos": True,
    "permitir_acceso_completo": True,
}
_ESTILOS = ("predeterminado", "explicativo", "breve", "aprendizaje")


def _ruta(datos: Path) -> Path:
    return datos / "configuracion" / "matick-code.json"


def leer(datos: Path) -> dict[str, Any]:
    try:
        guardado = json.loads(_ruta(datos).read_text(encoding="utf-8"))
        if not isinstance(guardado, dict):
            guardado = {}
    except (OSError, ValueError):
        guardado = {}
    salida = dict(DEFAULTS)
    salida.update({k: v for k, v in guardado.items() if k in DEFAULTS})
    return salida


def _sitio(texto: str) -> str:
    t = texto.strip().lower()
    if not t:
        return ""
    host = urlsplit(t if "://" in t else "https://" + t).hostname or ""
    host = host.removeprefix("www.")
    if not host or "." not in host or len(host) > 120 or any(ch.isspace() for ch in host):
        raise ValueError("«%s» no parece un sitio (escribe algo como github.com)." % texto[:60])
    return host


def guardar(datos: Path, cambios: dict[str, Any]) -> dict[str, Any]:
    actual = leer(datos)
    for k, v in cambios.items():
        if k not in DEFAULTS:
            continue
        base = DEFAULTS[k]
        if isinstance(base, bool):
            actual[k] = bool(v)
        elif k == "tamano_codigo":
            actual[k] = max(10, min(22, int(v)))
        elif k == "tema_codigo":
            actual[k] = v if v in ("oscuro", "claro") else "oscuro"
        elif k == "vista_pasos":
            actual[k] = v if v in ("detallada", "compacta") else "detallada"
        elif k == "estilo_salida":
            actual[k] = v if v in _ESTILOS else "predeterminado"
        elif k == "fuente_codigo":
            v = str(v or "").strip()[:60]
            if any(ch in v for ch in ';{}<>"\\'):
                raise ValueError("El nombre de la fuente tiene caracteres no permitidos.")
            actual[k] = v
        elif k == "sitios_permitidos":
            lista = v if isinstance(v, list) else str(v or "").replace(",", "\n").splitlines()
            sitios = []
            for s in lista:
                h = _sitio(str(s))
                if h and h not in sitios:
                    sitios.append(h)
            actual[k] = sitios[:100]
    ruta = _ruta(datos)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(actual, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ruta)
    return actual


# ------------------------------------------------------------------ instrucciones para el modelo
_TEXTO_ESTILO = {
    "explicativo": "\n\n[Estilo de salida: Explicativo] Mientras resuelves, explica en frases cortas por qué eliges cada enfoque "
                   "y qué alternativas descartaste, para que la persona aprenda el razonamiento.",
    "breve": "\n\n[Estilo de salida: Breve] Responde lo más corto posible: solo el resultado y lo indispensable, sin introducciones.",
    "aprendizaje": "\n\n[Estilo de salida: Aprendizaje] Enseña paso a paso como tutor. Cuando haya código sencillo, deja una parte "
                   "marcada «TU TURNO» para que la persona la escriba y explícale qué debe hacer.",
}


def instruccion(datos: Path, trabajo: bool) -> str:
    a = leer(datos)
    texto = _TEXTO_ESTILO.get(a["estilo_salida"], "")
    if trabajo and a["resumen_pasos"]:
        texto += ("\n\n[Resumen y próximos pasos] Al terminar, cierra tu respuesta con dos secciones cortas: "
                  "«**Resumen**» (qué quedó hecho y qué no se pudo verificar, 2-3 frases) y «**Próximos pasos**» "
                  "(1-3 viñetas concretas). No inventes resultados.")
    return texto


def sitio_permitido(datos: Path, url: str) -> bool:
    try:
        host = (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return False
    return bool(host) and any(host == s or host.endswith("." + s) for s in leer(datos)["sitios_permitidos"])


# ------------------------------------------------------------------ PC despierta y parpadeo (Windows)
_ES_CONTINUOUS, _ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001


class _Energia(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


def con_bateria() -> bool:
    e = _Energia()
    try:
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(e)):
            return e.ACLineStatus == 0  # 0 = desconectada de la corriente
    except (AttributeError, OSError):
        pass
    return False


class Vigilante:
    """Hilo propio que pide a Windows no dormir mientras haga falta (el estado de energía es por hilo)."""

    def __init__(self, datos: Path, reloj_activo: Callable[[], bool]) -> None:
        self.datos = datos
        self.reloj_activo = reloj_activo
        self.ocupados = 0
        self.despierta = False
        self.motivo = ""
        self._lock = threading.Lock()
        self._evento = threading.Event()
        threading.Thread(target=self._ciclo, daemon=True, name="matick-despierta").start()

    def inicio(self) -> None:
        with self._lock:
            self.ocupados += 1
        self._evento.set()

    def fin(self) -> None:
        with self._lock:
            self.ocupados = max(0, self.ocupados - 1)
        self._evento.set()

    def _ciclo(self) -> None:
        k32 = ctypes.windll.kernel32
        while True:
            a = leer(self.datos)
            motivo = ""
            if a["mantener_activa"] and self.ocupados > 0:
                motivo = "Matick está trabajando"
            elif a["reloj_mantener_activa"] and a["reloj_conectar"]:
                try:
                    if self.reloj_activo():
                        motivo = "Morlet Reloj está conectado"
                except Exception:  # noqa: BLE001 - un fallo del enlace no debe tumbar el vigilante
                    pass
            if motivo and con_bateria() and not a["activa_con_bateria"]:
                motivo = ""
            if motivo:
                k32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
            elif self.despierta:
                k32.SetThreadExecutionState(_ES_CONTINUOUS)
            self.despierta, self.motivo = bool(motivo), motivo
            self._evento.wait(20)
            self._evento.clear()


class _Flash(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]


def _ventana_matick() -> int:
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    encontrada = [0]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def revisar(hwnd, _):
        if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, 4):  # 4 = GW_OWNER: solo ventanas principales
            return True
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return True
        try:
            buf = ctypes.create_unicode_buffer(600)
            n = wintypes.DWORD(600)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) and buf.value.lower().endswith("\\matick studio lm.exe"):
                if u32.GetWindowTextLengthW(hwnd) > 0:
                    encontrada[0] = hwnd
                    return False
        finally:
            k32.CloseHandle(h)
        return True

    u32.EnumWindows(revisar, 0)
    return encontrada[0]


def parpadear(datos: Path) -> str:
    """Hace parpadear Matick en la barra de tareas si la ventana no está al frente. Devuelve qué pasó."""
    if not leer(datos)["parpadear"]:
        return "apagado"
    try:
        hwnd = _ventana_matick()
        if not hwnd:
            return "sin-ventana"
        if ctypes.windll.user32.GetForegroundWindow() == hwnd:
            return "al-frente"
        f = _Flash(ctypes.sizeof(_Flash), hwnd, 0x3 | 0xC, 0, 0)  # FLASHW_ALL | FLASHW_TIMERNOFG: hasta que la enfoques
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(f))
        return "parpadeando"
    except (AttributeError, OSError):
        return "error"


def avisar_fin(datos: Path) -> None:
    threading.Thread(target=parpadear, args=(datos,), daemon=True, name="matick-parpadeo").start()


_ULTIMA_SUGERENCIA = [0.0]


def pedir_sugerencia(chat: Callable[..., dict], modelo: str, params: dict, ultimo_usuario: str, respuesta: str) -> str:
    """Una sola sugerencia corta del siguiente mensaje, con el modelo local ya cargado."""
    if time.time() - _ULTIMA_SUGERENCIA[0] < 3:
        return ""
    _ULTIMA_SUGERENCIA[0] = time.time()
    p = dict(params) if isinstance(params, dict) else {}
    p.update(max_output_tokens=40, temperature=0.4, reasoning="off")
    pedido = ("La PERSONA le escribió a Matick:\n" + ultimo_usuario[:1500] + "\n\nMATICK respondió:\n" + respuesta[:2500] +
              "\n\n¿Qué le pedirá la PERSONA a Matick a continuación? Escribe esa petición tal como la escribiría la persona, "
              "como una orden corta en español de México (máximo 12 palabras), por ejemplo «Agrega una columna de presupuesto» "
              "o «Ahora hazlo en PDF». No hables como Matick. Solo la petición, sin comillas ni explicación.")
    r = chat(modelo, [{"role": "user", "content": pedido}], p,
             system_prompt="Adivinas la siguiente petición que la persona le hará a su asistente Matick.")
    texto = str(r.get("content") or "").strip().strip('"«»').splitlines()
    texto = texto[0].strip() if texto else ""
    return texto[:120] if 3 <= len(texto) else ""
