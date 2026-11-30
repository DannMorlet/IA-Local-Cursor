"""Worker GPU dedicado para ejecutar IAs de videojuegos en tu RTX 5060.

Ejecuta EXCLUSIVAMENTE un motor por proceso usando el runtime CUDA de
`runtime/aprendizaje-local/venv/Scripts/python.exe`:
  - `nitrogen`: MineDojo/NitroGen (vision -> gamepad virtual Xbox 360)
  - `sb3`: Stable-Baselines3 (PPO / DQN sobre Gymnasium o ventana de juego)
  - `rllib`: Ray RLlib (PPO / DQN distribuido en PyTorch GPU)

Seguridad obligatoria:
  - Bloquea juegos en línea / MMO / con anti-cheat conocido.
  - En juego real sobre ventana, exige foco al frente; si se pierde, suelta todo.
  - Detención de emergencia con tecla `Bloq Despl` (0x91) o `control_file`.
  - Nunca inicia ni envía inputs reales al mando si `inputs_habilitados` es False.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import logging
import os
from pathlib import Path
import signal
import sys
import time
import traceback
from typing import Any


RAIZ = Path(__file__).resolve().parents[3]
NITROGEN_REPO = RAIZ / "Motores de Inferencia" / "juegos-ia" / "NitroGen"
NITROGEN_CKPT = RAIZ / "Motores de Inferencia" / "juegos-ia" / "checkpoints" / "ng.pt"
RL_RAIZ = RAIZ / "Datasets" / "juegos-jugados"

EN_LINEA = (
    "pubg", "fortnite", "valorant", "apex legends", "counter-strike", "rainbow six",
    "call of duty", "overwatch", "destiny", "escape from tarkov", "fall guys",
    "dead by daylight", "league of legends", "rocket league", "warzone", "battlefield",
)
MMO_Y_LINEA = (
    "conquer", "conquista online", "conquista", "mu online", "ragnarok",
    "world of warcraft", "wow classic", "lineage", "tibia", "maplestory", "runescape",
    "albion", "black desert", "lost ark", "new world", "final fantasy xiv",
    "guild wars", "perfect world", "metin2", "silkroad", "gunbound", "flyff", "aion",
    "archeage", "tera", "diablo iv", "path of exile", "roblox", "minecraft online",
    "gta online", "fifa online", "free fire", "genshin",
)
ANTICHEAT = ("easyanticheat", "beclient", "battleye", "vanguard", "equ8", "xigncode", "gameguard")


def limpiar_slug(nombre: str) -> str:
    import re
    return re.sub(r'[\\/:*?"<>|\s]+', "-", str(nombre or "").strip()).strip("-.") or "general"


def leer_json(ruta: Path) -> dict[str, Any]:
    try:
        data = json.loads(ruta.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def escribir_json_atomico(ruta: Path, datos: dict[str, Any]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    contenido = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    tmp = ruta.with_suffix(ruta.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(contenido, encoding="utf-8")
    try:
        for intento in range(10):
            try:
                os.replace(tmp, ruta)
                return
            except PermissionError:
                if intento < 9:
                    time.sleep(0.03)
        # Respaldo en Windows si un lector/AV mantiene el archivo sin FILE_SHARE_DELETE
        for intento in range(4):
            try:
                ruta.write_text(contenido, encoding="utf-8")
                return
            except PermissionError:
                if intento < 3:
                    time.sleep(0.04)
                else:
                    raise
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def bloq_despl_presionado() -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x91) & 0x8000)
    except Exception:
        return False


def proceso_anticheat_activo() -> str | None:
    """Detecta si corre un servicio/proceso anti-cheat en el sistema."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi")
    pids = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(ctypes.byref(pids), ctypes.sizeof(pids), ctypes.byref(needed)):
        return None
    count = min(len(pids), needed.value // ctypes.sizeof(wintypes.DWORD))
    for pid in pids[:count]:
        if not pid:
            continue
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                lower = buf.value.lower()
                for marker in ANTICHEAT:
                    if marker in lower:
                        return buf.value
        finally:
            kernel32.CloseHandle(handle)
    return None


def verificar_seguridad_objetivo(juego: str, ventana: str) -> None:
    combinado = f"{juego} {ventana}".lower()
    for word in EN_LINEA + MMO_Y_LINEA + ANTICHEAT:
        if word in combinado:
            raise PermissionError(f"Objetivo bloqueado por juego en línea o anti-cheat conocido ({word}).")
    proc_ac = proceso_anticheat_activo()
    if proc_ac:
        raise PermissionError(f"Se detectó un proceso anti-cheat activo ({Path(proc_ac).name}); ejecución bloqueada.")


def info_ventana_frontal() -> tuple[str, str, tuple[int, int, int, int]]:
    """Devuelve (titulo, exe_name, (left, top, right, bottom)) de la ventana frontal."""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", "", (0, 0, 1280, 720)
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    titulo = buf.value or ""

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe_name = ""
    if pid.value:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                pbuf = ctypes.create_unicode_buffer(1024)
                psize = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, pbuf, ctypes.byref(psize)):
                    exe_name = Path(pbuf.value).name
            finally:
                kernel32.CloseHandle(handle)

    rect = wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        box = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    else:
        box = (0, 0, 1280, 720)
    return titulo, exe_name, box


def coincide_objetivo(
    titulo: str,
    exe_name: str,
    juego_hint: str,
    ventana_hint: str,
    exes_hint: list[str] | tuple[str, ...] | None = None,
) -> bool:
    if any(m in f"{titulo} {exe_name}".lower() for m in EN_LINEA + MMO_Y_LINEA + ANTICHEAT):
        return False
    ex_low = (exe_name or "").strip().lower()
    if exes_hint:
        for cand in exes_hint:
            c = str(cand or "").strip().lower()
            if c and (ex_low == c or ex_low.startswith(c.replace(".exe", ""))):
                return True
    hint = (ventana_hint or juego_hint or "").strip().lower()
    if not hint:
        return bool(titulo and "matick studio" not in titulo.lower())
    objetivo = f"{titulo} {exe_name}".lower()
    tokens = [t for t in hint.replace(".exe", "").replace(":", " ").replace("-", " ").split() if len(t) >= 2]
    return hint in objetivo or (bool(tokens) and all(t in objetivo for t in tokens))


def enfocar_ventana_objetivo(
    juego_hint: str,
    ventana_hint: str,
    exes_hint: list[str] | tuple[str, ...] | None = None,
) -> bool:
    """Trae al frente la ventana principal real del juego (ignorando ventanas D3DProxyWindow) para NitroGen/RL."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    candidatas: list[tuple[int, int, int, int]] = []
    hint_l = (ventana_hint or juego_hint or "").strip().lower()

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        titulo = ""
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            titulo = buf.value.strip()
        if "matick studio" in titulo.lower():
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = ""
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                pbuf = ctypes.create_unicode_buffer(512)
                psize = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, pbuf, ctypes.byref(psize)):
                    exe = Path(pbuf.value).name
            finally:
                kernel32.CloseHandle(handle)
        if coincide_objetivo(titulo, exe, juego_hint, ventana_hint, exes_hint):
            tl = titulo.lower()
            es_proxy = 1 if ("d3dproxy" in tl or "proxywindow" in tl or not titulo) else 0
            exact_hit = 0 if (hint_l and hint_l in tl) else 1
            rect = wintypes.RECT()
            area = 0
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                area = max(0, int(rect.right - rect.left)) * max(0, int(rect.bottom - rect.top))
            candidatas.append((es_proxy, exact_hit, -area, int(hwnd)))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if not candidatas:
        return False
    candidatas.sort()
    hwnd = candidatas[0][3]
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
        attached_tgt = bool(tgt_tid and tgt_tid != cur_tid and user32.AttachThreadInput(cur_tid, tgt_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


class CapturadorPantalla:
    """Captura DXGI (`dxcam`) con respaldo instantáneo `mss` para ventanas."""

    def __init__(self) -> None:
        self._dx = None
        self._mss = None
        try:
            import dxcam
            self._dx = dxcam.create(output_color="RGB")
        except Exception:
            self._dx = None
        try:
            import mss
            self._mss = mss.mss()
        except Exception:
            self._mss = None

    def capturar_rgb(self, box: tuple[int, int, int, int] | None = None):
        import numpy as np
        from PIL import Image

        width = ctypes.windll.user32.GetSystemMetrics(0) or 1920
        height = ctypes.windll.user32.GetSystemMetrics(1) or 1080
        region = None
        if box and (int(box[2]) - int(box[0])) >= 240 and (int(box[3]) - int(box[1])) >= 180:
            l = max(0, min(width - 64, int(box[0])))
            t = max(0, min(height - 64, int(box[1])))
            r = max(l + 64, min(width, int(box[2])))
            b = max(t + 64, min(height, int(box[3])))
            if (r - l) >= 240 and (b - t) >= 180:
                region = (l, t, r, b)

        if self._dx is not None:
            try:
                frame = self._dx.grab(region=region) if region else self._dx.grab()
                if frame is not None and isinstance(frame, np.ndarray) and frame.size > 0:
                    return Image.fromarray(frame)
            except Exception:
                pass

        if self._mss is not None:
            try:
                mon = (
                    {"left": region[0], "top": region[1], "width": region[2] - region[0], "height": region[3] - region[1]}
                    if region
                    else self._mss.monitors[1]
                )
                shot = self._mss.grab(mon)
                arr = np.asarray(shot)[:, :, :3][:, :, ::-1]
                return Image.fromarray(arr)
            except Exception:
                pass

        return Image.new("RGB", (256, 256), color=(18, 22, 28))

    def cerrar(self) -> None:
        if self._dx is not None:
            try:
                self._dx.release()
            except Exception:
                pass
            self._dx = None
        if self._mss is not None:
            try:
                self._mss.close()
            except Exception:
                pass
            self._mss = None


class EstadoWorker:
    """Gestiona estado en vivo, control de paro y lectura de Bloq Despl."""

    def __init__(self, estado_path: Path, control_path: Path, base: dict[str, Any]) -> None:
        self.estado_path = estado_path
        self.control_path = control_path
        self.session_id = str(base.get("session_id") or "")
        self.datos: dict[str, Any] = {
            "session_id": self.session_id,
            "pid": os.getpid(),
            "activo": True,
            "estado": "iniciando",
            "motor": base.get("motor", ""),
            "modo": base.get("modo", "probar"),
            "algoritmo": base.get("algoritmo", ""),
            "juego": base.get("juego", ""),
            "entorno": base.get("entorno", ""),
            "pasos": 0,
            "fps_reales": 0.0,
            "latencia_ms": 0.0,
            "recompensa_media": None,
            "recompensa_ultima": None,
            "vram_mib": 0.0,
            "dispositivo": "cpu",
            "inputs_habilitados": bool(base.get("inputs_habilitados", False)),
            "checkpoint": str(base.get("checkpoint") or ""),
            "ultimo_mensaje": "Iniciando worker…",
            "error": "",
            "hora": time.time(),
        }
        self._ultimo_flush = 0.0
        self.stop_reason = ""
        self.publicar(forzar=True)

    def publicar(self, forzar: bool = False, **cambios: Any) -> None:
        if cambios:
            self.datos.update(cambios)
        ahora = time.time()
        if not forzar and (ahora - self._ultimo_flush) < 0.35:
            return
        self.datos["hora"] = ahora
        self._ultimo_flush = ahora
        escribir_json_atomico(self.estado_path, self.datos)
        self._publicar_pensamientos_miniclare(ahora)

    def _publicar_pensamientos_miniclare(self, ahora: float) -> None:
        """Publica hasta 6 pensamientos simultáneos en vivo sobre la cabeza de Mini-Clare mientras juega."""
        try:
            pens_path = self.estado_path.parent / "pensamientos.json"
            activo_w = bool(self.datos.get("activo")) and self.datos.get("estado") in {"iniciando", "activo", "pausa_foco"}
            juego_nom = str(self.datos.get("juego") or "videojuego")
            fase = str(self.datos.get("fase") or "exploracion")
            accion = str(self.datos.get("accion") or "explorar_rumbo")
            entidad = str(self.datos.get("entidad") or "ninguno")
            ent_nom = str(self.datos.get("entidad_nombre") or "")
            indicacion = str(self.datos.get("indicacion_juego") or "")
            mision = str(self.datos.get("mision") or "")
            zona = str(self.datos.get("zona") or "")
            personaje = str(self.datos.get("personaje") or "")
            hp = str(self.datos.get("hp_estado") or "normal")
            pasos = int(self.datos.get("pasos") or 0)
            fps = float(self.datos.get("fps_reales") or 0.0)
            lat = float(self.datos.get("latencia_ms") or 0.0)
            razon = str(self.datos.get("vlm") or self.datos.get("razonando") or self.datos.get("ultimo_mensaje") or "jugando")[:105]

            etiqueta_ent = {
                "enemigo_hostil": "⚔️ Enemigo hostil",
                "monstruo_neutral": "🦌 Monstruo neutral (no atacar)",
                "npc_amistoso": "💬 NPC amistoso (hablar con A)",
                "objeto_interactivo": "📦 Objeto interactivo",
                "ninguno": "🧭 Escena despejada",
            }.get(entidad, "🧭 Evaluando entorno")
            if ent_nom:
                etiqueta_ent += f": {ent_nom}"

            propios: list[dict[str, Any]] = [
                {"titulo": f"🎮 Jugando {juego_nom}", "estado": razon[:110], "activo": activo_w},
                {"titulo": "🧠 Razonamiento VLM · Estratega", "estado": f"Fase: {fase} → {accion} (HP: {hp})"[:110], "activo": activo_w},
                {"titulo": "👁️ Identificación de Entidades", "estado": etiqueta_ent[:110], "activo": activo_w},
                {
                    "titulo": "📜 Indicaciones y Misión",
                    "estado": (indicacion or mision or "Leyendo subtítulos, tutoriales y objetivos en pantalla")[:110],
                    "activo": activo_w,
                },
                {
                    "titulo": "🕹️ Control Xbox + NitroGen GPU",
                    "estado": f"{pasos} acciones · {fps:.1f} FPS ({lat:.1f} ms en RTX 5060)"[:110],
                    "activo": activo_w,
                },
            ]
            if zona or personaje:
                propios.append(
                    {
                        "titulo": "🗺️ Campaña y Personaje",
                        "estado": f"Personaje: {personaje or 'activo'} · Zona: {zona or 'explorando'}"[:110],
                        "activo": activo_w,
                    }
                )

            actual = leer_json(pens_path)
            existentes = actual.get("pensamientos") if isinstance(actual.get("pensamientos"), list) else []
            prefijos_propios = ("🎮 Jugando", "Jugando ", "🧠 Razonamiento", "👁️ Identificación", "📜 Indicaciones", "🕹️ Control", "🗺️ Campaña")
            otros = [
                p for p in existentes
                if isinstance(p, dict)
                and p.get("activo")
                and not str(p.get("titulo") or "").startswith(prefijos_propios)
            ]
            combinados = (propios if activo_w else []) + otros
            escribir_json_atomico(pens_path, {"t": ahora, "pensamientos": combinados[:7]})
        except Exception:
            pass

    def debe_parar(self) -> bool:
        if self.stop_reason:
            return True
        if bloq_despl_presionado():
            self.stop_reason = "Paro de emergencia con tecla Bloq Despl."
            return True
        ctl = leer_json(self.control_path)
        ctl_sid = str(ctl.get("session_id") or "")
        if ctl.get("detener"):
            self.stop_reason = str(ctl.get("motivo") or "Detenido por solicitud del usuario.")
            return True
        if ctl_sid and self.session_id and ctl_sid != self.session_id:
            self.stop_reason = "Reemplazado por una nueva sesión exclusiva."
            return True
        return False


def _vram_actual_mib() -> float:
    try:
        import torch
        if torch.cuda.is_available():
            return round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1)
    except Exception:
        pass
    return 0.0


class _MandoVivoUDP:
    """Reutiliza el mando Xbox 360 #1 vivo en mando_vivo.py (127.0.0.1:47872) para no abrir un Control #2."""

    def __init__(self, host: str = "127.0.0.1", port: int = 47872) -> None:
        import socket
        self._addr = (host, port)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.settimeout(0.25)

    def _send(self, name: str, *args: Any) -> None:
        clean = [int(getattr(a, "value", a)) if name in {"press_button", "release_button"} else a for a in args]
        self._sock.sendto(json.dumps([name, *clean]).encode("utf-8"), self._addr)

    def left_joystick(self, x_value: int = 0, y_value: int = 0) -> None:
        self._send("left_joystick", int(x_value), int(y_value))

    def right_joystick(self, x_value: int = 0, y_value: int = 0) -> None:
        self._send("right_joystick", int(x_value), int(y_value))

    def left_trigger(self, value: int = 0) -> None:
        self._send("left_trigger", int(value))

    def right_trigger(self, value: int = 0) -> None:
        self._send("right_trigger", int(value))

    def press_button(self, button: Any) -> None:
        self._send("press_button", int(getattr(button, "value", button)))

    def release_button(self, button: Any) -> None:
        self._send("release_button", int(getattr(button, "value", button)))

    def reset(self) -> None:
        self._send("reset")

    def update(self) -> None:
        self._send("update")


def _mando_vivo_responde(host: str = "127.0.0.1", port: int = 47872) -> bool:
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.35)
            s.sendto(b'["ping"]', (host, port))
            return s.recv(64) == b"pong"
    except OSError:
        return False


def _leer_slot_mando_vivo() -> int | None:
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.3)
            s.sendto(b'["info"]', ("127.0.0.1", 47872))
            info = json.loads(s.recv(1024).decode("utf-8"))
            if info.get("slot") is not None:
                return int(info["slot"])
    except (OSError, ValueError, TypeError):
        pass
    return None


def _slots_xinput_conectados() -> set[int]:
    try:
        xi = ctypes.windll.xinput1_4
        class _GP(ctypes.Structure):
            _fields_ = [("w", ctypes.c_ushort), ("lt", ctypes.c_ubyte), ("rt", ctypes.c_ubyte),
                        ("lx", ctypes.c_short), ("ly", ctypes.c_short), ("rx", ctypes.c_short), ("ry", ctypes.c_short)]
        class _ST(ctypes.Structure):
            _fields_ = [("pkt", ctypes.c_uint32), ("gp", _GP)]
        activos = set()
        for idx in range(4):
            st = _ST()
            if xi.XInputGetState(idx, ctypes.byref(st)) == 0:
                activos.add(idx)
        return activos
    except Exception:
        return set()


def _abrir_mando_slot1() -> tuple[Any, str]:
    """Devuelve (gamepad, modo_slot) compatibilidad; usa _abrir_mando_con_slot() internamente."""
    gp, desc, _slot = _abrir_mando_con_slot()
    return gp, desc


def _abrir_mando_con_slot() -> tuple[Any, str, int | None]:
    """Devuelve (gamepad, modo_slot, slot_xinput_0a3). Reutiliza mando_vivo (#1) si está encendido."""
    if _mando_vivo_responde():
        slot = _leer_slot_mando_vivo()
        desc = f"mando_vivo (Slot {slot})" if slot is not None else "mando_vivo (Control #1 compartido)"
        return _MandoVivoUDP(), desc, slot
    antes = _slots_xinput_conectados()
    import vgamepad as vg
    pad = vg.VX360Gamepad()
    slot: int | None = None
    try:
        if hasattr(pad, "get_index"):
            val = int(pad.get_index())
            if 0 <= val <= 3:
                slot = val
    except Exception:
        slot = None
    if slot is None:
        time.sleep(0.12)
        nuevos = sorted(_slots_xinput_conectados() - antes)
        slot = nuevos[0] if nuevos else None
    desc = f"vgamepad Slot {slot}" if slot is not None else "vgamepad local"
    return pad, desc, slot


class _TecladoMousePuente:
    """Proyecta acciones continuas de NitroGen a WASD + Mouse + Enter/Espacio/E/F cuando un juego ignora XInput o Slot > 0."""

    _VK_SCAN_KEYS = {
        "W": 0x57, "A": 0x41, "S": 0x53, "D": 0x44,
        "SHIFT": 0x10, "SPACE": 0x20, "ENTER": 0x0D, "BACKSPACE": 0x08, "NUMPAD0": 0x60,
        "B": 0x42, "C": 0x43, "E": 0x45, "F": 0x46, "M": 0x4D, "Q": 0x51, "R": 0x52,
        "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
    }
    _EXTENDED = {0x25, 0x26, 0x27, 0x28}

    def __init__(self) -> None:
        self._held: set[str] = set()
        self._lmb = False
        self._rmb = False

    def _send_key(self, key: str, down: bool) -> None:
        vk = self._VK_SCAN_KEYS.get(key)
        if not vk:
            return
        u = ctypes.windll.user32
        scan = u.MapVirtualKeyW(vk, 0)
        flags = (0 if down else 0x0002) | (0x0001 if vk in self._EXTENDED else 0)
        u.keybd_event(vk, scan, flags, 0)

    def _set_key(self, key: str, pressed: bool) -> None:
        if pressed and key not in self._held:
            self._send_key(key, True)
            self._held.add(key)
        elif not pressed and key in self._held:
            self._send_key(key, False)
            self._held.discard(key)

    def _set_mouse_btn(self, left: bool, pressed: bool) -> None:
        u = ctypes.windll.user32
        if left:
            if pressed and not self._lmb:
                u.mouse_event(0x0002, 0, 0, 0, 0)
                self._lmb = True
            elif not pressed and self._lmb:
                u.mouse_event(0x0004, 0, 0, 0, 0)
                self._lmb = False
        else:
            if pressed and not self._rmb:
                u.mouse_event(0x0008, 0, 0, 0, 0)
                self._rmb = True
            elif not pressed and self._rmb:
                u.mouse_event(0x0010, 0, 0, 0, 0)
                self._rmb = False

    def aplicar(self, tokens: list[str], j_left_xy: Any, j_right_xy: Any, btn_vec: Any, box: tuple[int, int, int, int]) -> None:
        lx, ly = float(j_left_xy[0]), float(j_left_xy[1])
        rx, ry = float(j_right_xy[0]), float(j_right_xy[1])
        self._set_key("W", ly < -0.30)
        self._set_key("S", ly > 0.35)
        self._set_key("A", lx < -0.30)
        self._set_key("D", lx > 0.30)
        mag = (lx * lx + ly * ly) ** 0.5
        self._set_key("SHIFT", mag > 0.88)

        bvals = {name: float(raw_val) for name, raw_val in zip(tokens, btn_vec)}
        south_on = bvals.get("SOUTH", 0.0) > 0.5
        east_on = bvals.get("EAST", 0.0) > 0.5
        west_on = bvals.get("WEST", 0.0) > 0.5
        north_on = bvals.get("NORTH", 0.0) > 0.5
        # Sudeki / PC Action: ENTER = PrimaryAction (ataque ligero / confirmar), NUMPAD0+E = ataque fuerte, R+F = barrido/habilidad, SPACE = bloqueo/salto
        self._set_key("ENTER", south_on)
        self._set_key("C", east_on)
        self._set_key("E", west_on)
        self._set_key("NUMPAD0", west_on)
        self._set_key("F", north_on)
        self._set_key("R", north_on)
        self._set_key("UP", bvals.get("DPAD_UP", 0.0) > 0.5)
        self._set_key("DOWN", bvals.get("DPAD_DOWN", 0.0) > 0.5)
        self._set_key("LEFT", bvals.get("DPAD_LEFT", 0.0) > 0.5)
        self._set_key("RIGHT", bvals.get("DPAD_RIGHT", 0.0) > 0.5)

        lmb_on = south_on or bvals.get("RIGHT_TRIGGER", 0.0) > 0.45 or bvals.get("RIGHT_SHOULDER", 0.0) > 0.5
        rmb_on = west_on or bvals.get("LEFT_TRIGGER", 0.0) > 0.45 or bvals.get("LEFT_SHOULDER", 0.0) > 0.5
        self._set_key("SPACE", bvals.get("LEFT_TRIGGER", 0.0) > 0.45)
        self._set_mouse_btn(True, lmb_on)
        self._set_mouse_btn(False, rmb_on)

        dx = int(rx * 18) if abs(rx) > 0.14 else 0
        dy = int(-ry * 12) if abs(ry) > 0.14 else 0
        if dx or dy:
            u = ctypes.windll.user32
            u.mouse_event(0x0001, dx, dy, 0, 0)
            pt = wintypes.POINT()
            if u.GetCursorPos(ctypes.byref(pt)):
                l, t, r, b = box
                cx = max(l + 8, min(r - 8, int(pt.x)))
                cy = max(t + 8, min(b - 8, int(pt.y)))
                if cx != pt.x or cy != pt.y:
                    u.SetCursorPos(cx, cy)
                now_m = time.monotonic()
                if now_m - getattr(self, "_last_cia_t", 0.0) >= 0.033:
                    self._last_cia_t = now_m
                    _notificar_cursor_ia("move", cx, cy)

    def soltar(self) -> None:
        for key in list(self._held):
            self._send_key(key, False)
        self._held.clear()
        self._set_mouse_btn(True, False)
        self._set_mouse_btn(False, False)


def _soltar_mando(gamepad: Any, puente_km: _TecladoMousePuente | None = None) -> None:
    if puente_km is not None:
        try:
            puente_km.soltar()
        except Exception:
            pass
    if gamepad is None:
        return
    try:
        gamepad.reset()
        gamepad.update()
    except Exception:
        pass


def _aplicar_accion_nitrogen(
    gamepad: Any,
    tokens: list[str],
    j_left_xy: Any,
    j_right_xy: Any,
    btn_vec: Any,
    permitir_menu: bool = False,
) -> None:
    import vgamepad as vg

    button_map = {
        "SOUTH": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
        "EAST": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
        "WEST": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
        "NORTH": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
        "LEFT_SHOULDER": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
        "RIGHT_SHOULDER": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
        "LEFT_THUMB": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB,
        "RIGHT_THUMB": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB,
        "DPAD_UP": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
        "DPAD_DOWN": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
        "DPAD_LEFT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
        "DPAD_RIGHT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
        "START": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
        "BACK": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
        "GUIDE": vg.XUSB_BUTTON.XUSB_GAMEPAD_GUIDE,
    }
    menu_keys = {"START", "BACK", "GUIDE"}

    lx = max(-32768, min(32767, int(float(j_left_xy[0]) * 32767)))
    ly = max(-32768, min(32767, -int(float(j_left_xy[1]) * 32767) - 1))
    rx = max(-32768, min(32767, int(float(j_right_xy[0]) * 32767)))
    ry = max(-32768, min(32767, -int(float(j_right_xy[1]) * 32767) - 1))
    gamepad.left_joystick(x_value=lx, y_value=ly)
    gamepad.right_joystick(x_value=rx, y_value=ry)

    lt = 0
    rt = 0
    for name, raw_val in zip(tokens, btn_vec):
        val = float(raw_val)
        if name == "LEFT_TRIGGER":
            lt = max(0, min(255, int(val * 255)))
        elif name == "RIGHT_TRIGGER":
            rt = max(0, min(255, int(val * 255)))
        elif name in button_map:
            if name in menu_keys and not permitir_menu:
                gamepad.release_button(button=button_map[name])
                continue
            if val > 0.5:
                gamepad.press_button(button=button_map[name])
            else:
                gamepad.release_button(button=button_map[name])

    gamepad.left_trigger(value=lt)
    gamepad.right_trigger(value=rt)
    gamepad.update()


def _cargar_estratega(juego: str, cfg: dict[str, Any], estado_path: Path):
    """Inicializa CerebroEstrategaJuego si está disponible para guiar misiones, menús y tutoriales."""
    try:
        cloud_parent = str(Path(__file__).resolve().parents[1])
        if cloud_parent not in sys.path:
            sys.path.insert(0, cloud_parent)
        from matick_cloud.estratega_juego import CerebroEstrategaJuego

        data_root = estado_path.parent.parent if estado_path.parent.name == "temporales" else (RAIZ / "datos")
        est = CerebroEstrategaJuego(
            juego or "Juego",
            partida=str(cfg.get("partida") or "continuar"),
            meta=str(cfg.get("meta") or ""),
            data_root=data_root,
            usar_vlm=bool(cfg.get("usar_vlm", True)),
        )
        est.iniciar()
        return est
    except Exception:
        return None


def _notificar_cursor_ia(op: str, x: int, y: int, **kw: Any) -> None:
    try:
        cloud_parent = str(Path(__file__).resolve().parents[1])
        if cloud_parent not in sys.path:
            sys.path.insert(0, cloud_parent)
        from matick_cloud import cursor_ia_overlay
        if op == "click":
            cursor_ia_overlay.notificar_clic(x, y, boton=str(kw.get("boton") or "left"), origen="juegos_ia")
        else:
            cursor_ia_overlay.notificar_movimiento(x, y, origen="juegos_ia", instante=True)
    except Exception:
        pass


def _clic_seguro_en_ventana(box: tuple[int, int, int, int], fx: float, fy: float) -> None:
    l, t, r, b = box
    w, h = max(1, r - l), max(1, b - t)
    cx = max(l + 4, min(r - 4, int(l + float(fx) * w)))
    cy = max(t + 4, min(b - 4, int(t + float(fy) * h)))
    u = ctypes.windll.user32
    u.SetCursorPos(cx, cy)
    time.sleep(0.03)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.03)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    _notificar_cursor_ia("click", cx, cy, boton="left")


def _pulsar_boton_estrategico(
    gamepad: Any,
    puente_km: _TecladoMousePuente,
    usando_teclado_mouse: bool,
    boton: str,
    fase: str,
) -> None:
    b = str(boton or "").strip().upper()
    if not b:
        return
    # Regla dura de seguridad: jamás pulsar X en menús de guardado/carga/confirmación
    if b == "X" and fase in {"menu", "guardado"}:
        b = "A"
    if usando_teclado_mouse or gamepad is None:
        mapa_tecla = {
            "A": "ENTER", "ENTER": "ENTER", "SPACE": "SPACE", "B": "B",
            "Y": "F", "LB": "E", "RB": "E", "BACK": "M",
            "DPAD_UP": "UP", "DPAD_DOWN": "DOWN", "DPAD_LEFT": "LEFT", "DPAD_RIGHT": "RIGHT",
            "E": "E", "F": "F", "M": "M",
        }
        tk = mapa_tecla.get(b)
        if tk:
            puente_km._send_key(tk, True)
            time.sleep(0.08)
            puente_km._send_key(tk, False)
        return
    # Si además hay mando virtual en Slot > 0 (control físico ocupando Slot 0), enviar también tecla segura como respaldo
    try:
        idx_pad = int(gamepad.get_index()) if hasattr(gamepad, "get_index") else None
    except Exception:
        idx_pad = None
    if idx_pad is not None and idx_pad > 0 and b in {"A", "ENTER", "B", "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"}:
        tk_b = {"A": "ENTER", "ENTER": "ENTER", "B": "B",
                "DPAD_UP": "UP", "DPAD_DOWN": "DOWN", "DPAD_LEFT": "LEFT", "DPAD_RIGHT": "RIGHT"}.get(b)
        if tk_b:
            puente_km._send_key(tk_b, True)
            time.sleep(0.06)
            puente_km._send_key(tk_b, False)
    import vgamepad as vg
    mapa_pad = {
        "A": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
        "ENTER": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
        "SPACE": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
        "B": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
        "X": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
        "Y": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
        "LB": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
        "RB": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
        "BACK": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
        "START": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
        "DPAD_UP": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
        "DPAD_DOWN": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
        "DPAD_LEFT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
        "DPAD_RIGHT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
    }
    if b == "LT":
        gamepad.left_trigger(240)
        gamepad.update()
        time.sleep(0.35)
        gamepad.left_trigger(0)
        gamepad.update()
        return
    if b == "RT":
        gamepad.right_trigger(240)
        gamepad.update()
        time.sleep(0.25)
        gamepad.right_trigger(0)
        gamepad.update()
        return
    btn_vg = mapa_pad.get(b)
    if btn_vg is not None:
        gamepad.press_button(btn_vg)
        gamepad.update()
        time.sleep(0.10)
        gamepad.release_button(btn_vg)
        gamepad.update()


def _aplicar_directiva_en_bloque(
    jl: Any,
    jr: Any,
    btn: Any,
    tokens: list[str],
    directiva: dict[str, Any],
    paso_idx: int,
) -> tuple[list[float], list[float], list[float]]:
    """Modula las salidas de NitroGen según entidad (enemigo/NPC/neutral), rumbo, desatasco o combate que fijó el Estratega."""
    lx, ly = float(jl[0]), float(jl[1])
    rx, ry = float(jr[0]), float(jr[1])
    b_out = [float(x) for x in btn]
    accion = str(directiva.get("accion") or "explorar_rumbo")
    entidad = str(directiva.get("entidad") or "ninguno")
    rumbo_x = float(directiva.get("rumbo_x") if directiva.get("rumbo_x") is not None else 0.5)
    tgt = directiva.get("target_xy")
    if isinstance(tgt, list) and len(tgt) == 2 and abs(rumbo_x - 0.5) < 0.04:
        try:
            rumbo_x = max(0.0, min(1.0, float(tgt[0])))
        except (TypeError, ValueError):
            pass
    dx_rumbo = rumbo_x - 0.5
    hp_estado = str(directiva.get("hp_estado") or "normal")
    idx_tok = {t: i for i, t in enumerate(tokens)}
    _BOTONES_ATAQUE = ("SOUTH", "WEST", "NORTH", "RIGHT_TRIGGER", "LEFT_TRIGGER", "RIGHT_SHOULDER", "LEFT_SHOULDER")

    # Regla dura: si hay un NPC amistoso o un monstruo neutral enfrente, bloquear todos los botones de ataque de NitroGen
    if entidad in {"npc_amistoso", "monstruo_neutral"} or accion in {"hablar_npc", "evitar_neutral"}:
        for atk_tok in _BOTONES_ATAQUE:
            if atk_tok in idx_tok:
                b_out[idx_tok[atk_tok]] = 0.0
        if entidad == "monstruo_neutral" or accion == "evitar_neutral":
            # Rodear pacíficamente al monstruo neutral hacia el lado libre
            desvio = -0.68 if dx_rumbo >= 0 else 0.68
            lx = desvio
            ly = -0.78
            rx = max(-0.8, min(0.8, desvio * 0.75))
            return [lx, ly], [rx, ry], b_out
        if entidad == "npc_amistoso" or accion == "hablar_npc":
            # Acercarse al NPC amistoso sin golpearlo
            lx = max(-0.75, min(0.75, dx_rumbo * 1.15))
            ly = -0.65
            rx = max(-0.7, min(0.7, dx_rumbo * 1.1))
            return [lx, ly], [rx, ry], b_out

    if accion == "desatascar_360":
        giro = 0.85 if dx_rumbo >= 0 else -0.85
        lx = 0.55 if paso_idx % 2 == 0 else -0.55
        ly = -0.65
        rx = giro
        ry = 0.0
        if "EAST" in idx_tok and paso_idx == 0:
            b_out[idx_tok["EAST"]] = 1.0  # rodar/saltar para librar esquina
        return [lx, ly], [rx, ry], b_out

    if abs(dx_rumbo) > 0.08:
        giro_bias = max(-0.65, min(0.65, dx_rumbo * 1.45))
        rx = max(-1.0, min(1.0, 0.45 * rx + giro_bias))
        if accion in {"explorar_rumbo", "combate_melee", "interactuar"}:
            lx = max(-0.9, min(0.9, 0.55 * lx + dx_rumbo * 0.65))
            if ly > -0.35:
                ly = -0.78  # asegura avance sostenido hacia el objetivo en juegos 3D (y<0 = arriba/adelante en NitroGen)

    if accion == "combate_melee":
        if ly > -0.25:
            ly = -0.70
        if hp_estado != "normal" and "LEFT_TRIGGER" in idx_tok and paso_idx % 4 == 0:
            b_out[idx_tok["LEFT_TRIGGER"]] = 0.9
        elif "SOUTH" in idx_tok and "WEST" in idx_tok:
            ya_ataca = b_out[idx_tok["SOUTH"]] > 0.5 or b_out[idx_tok["WEST"]] > 0.5
            if not ya_ataca:
                if paso_idx % 3 in (0, 1):
                    b_out[idx_tok["SOUTH"]] = 1.0  # combo rápido A-A-X (Sudeki / acción 3D)
                else:
                    b_out[idx_tok["WEST"]] = 1.0
    elif accion == "combate_distancia":
        if isinstance(tgt, list) and len(tgt) == 2:
            rx = max(-0.8, min(0.8, (float(tgt[0]) - 0.5) * 1.8))
            ry = max(-0.6, min(0.6, (float(tgt[1]) - 0.5) * 1.4))
        if "RIGHT_TRIGGER" in idx_tok:
            b_out[idx_tok["RIGHT_TRIGGER"]] = 0.95

    return [lx, ly], [rx, ry], b_out


def ejecutar_nitrogen(cfg: dict[str, Any], estado: EstadoWorker) -> None:
    if str(NITROGEN_REPO) not in sys.path:
        sys.path.insert(0, str(NITROGEN_REPO))
    ckpt_path = Path(cfg.get("checkpoint") or NITROGEN_CKPT)
    if not ckpt_path.is_file():
        raise FileNotFoundError(f"No se encontró el peso de NitroGen en {ckpt_path}")

    import torch
    from PIL import Image
    from nitrogen.inference_session import InferenceSession, load_model
    from nitrogen.shared import BUTTON_ACTION_TOKENS

    dispositivo = f"cuda · {torch.cuda.get_device_name(0)}" if torch.cuda.is_available() else "cpu"
    estado.publicar(forzar=True, dispositivo=dispositivo, ultimo_mensaje="Cargando NitroGen en GPU…")

    t0 = time.perf_counter()
    model, tokenizer, img_proc, ckpt_config, game_mapping, action_downsample_ratio = load_model(str(ckpt_path))
    timesteps = max(4, min(32, int(cfg.get("num_inference_timesteps") or 16)))
    cfg_scale = max(1.0, min(3.0, float(cfg.get("cfg_scale") or 1.0)))
    if hasattr(model, "num_inference_timesteps"):
        model.num_inference_timesteps = timesteps
    context_length = int(cfg["context_length"]) if cfg.get("context_length") else None
    session = InferenceSession(
        model,
        str(ckpt_path),
        tokenizer,
        img_proc,
        ckpt_config,
        game_mapping,
        None,
        False,
        cfg_scale,
        action_downsample_ratio,
        context_length,
    )
    session.reset()
    carga_ms = (time.perf_counter() - t0) * 1000.0

    # Calentamiento real en RTX 5060
    dummy = Image.new("RGB", (256, 256), color=(24, 28, 36))
    session.predict(dummy)
    t_inf = time.perf_counter()
    pred = session.predict(dummy)
    chunk_ms = (time.perf_counter() - t_inf) * 1000.0
    n_horizon = max(1, len(pred.get("buttons", [])))
    por_paso_ms = round(chunk_ms / n_horizon, 2)
    vram = _vram_actual_mib()

    if cfg.get("modo") == "probar":
        estado.publicar(
            forzar=True,
            activo=False,
            estado="completado",
            pasos=n_horizon,
            fps_reales=round(1000.0 / max(por_paso_ms, 0.1), 1),
            latencia_ms=por_paso_ms,
            vram_mib=vram,
            dispositivo=dispositivo,
            ultimo_mensaje=(
                f"NitroGen listo en {dispositivo} · carga {carga_ms / 1000:.1f}s · "
                f"bloque 18 pasos en {chunk_ms:.1f} ms ({por_paso_ms} ms/acción) · VRAM {vram} MiB."
            ),
        )
        return

    inputs_habilitados = bool(cfg.get("inputs_habilitados", False))
    juego = str(cfg.get("juego") or "")
    ventana = str(cfg.get("ventana") or "")
    exes_hint = [str(x) for x in (cfg.get("exes") or []) if str(x).strip()]
    entrada_modo = str(cfg.get("entrada") or "auto").lower().strip()
    if entrada_modo not in {"auto", "mando", "teclado_mouse"}:
        entrada_modo = "auto"
    verificar_seguridad_objetivo(juego, ventana)

    gamepad = None
    mando_slot_desc = "solo observación"
    mando_slot_idx: int | None = None
    puente_km = _TecladoMousePuente()
    if inputs_habilitados:
        gamepad, mando_slot_desc, mando_slot_idx = _abrir_mando_con_slot()
        enfocar_ventana_objetivo(juego, ventana, exes_hint)

    capturador = CapturadorPantalla()
    estratega = _cargar_estratega(juego or ventana or "Juego", cfg, estado.estado_path) if inputs_habilitados else None
    pasos_totales = 0
    duracion_s = max(5.0, float(cfg.get("duracion_s") or 2700.0))
    hz = max(10.0, min(60.0, float(cfg.get("hz") or 30.0)))
    pasos_por_bloque = max(1, min(n_horizon, int(cfg.get("pasos_por_bloque") or 8)))
    permitir_menu = bool(cfg.get("permitir_menu", False))
    # Si el control virtual cayó en Slot >= 1 (control físico en Slot 0), activamos puente teclado+mouse paralelo al mando.
    usando_teclado_mouse = (entrada_modo == "teclado_mouse")
    usando_hibrido = bool(mando_slot_idx is not None and mando_slot_idx > 0 and not usando_teclado_mouse)
    if usando_hibrido:
        mando_slot_desc = f"{mando_slot_desc} + puente teclado/ratón"
    inicio = time.monotonic()

    import numpy as np
    prev_arr = None
    bloques_con_input = 0
    bloques_estancados = 0
    ultimo_discreto_t = 0.0
    ultimo_cambio_pers_t = 0.0
    _FASES_ESTRATEGICAS = {
        "menu", "dialogo", "tutorial", "habilidades",
        "guardado", "revisar_diario", "victoria", "derrota", "carga",
    }
    _ACCIONES_DISCRETAS = {
        "clic_ocr", "pulsar_boton", "continuar_dialogo", "hablar_npc", "interactuar",
        "curar_habilidad", "cambiar_personaje", "revisar_diario", "esperar",
    }

    estado.publicar(
        forzar=True,
        estado="activo",
        dispositivo=dispositivo,
        vram_mib=vram,
        latencia_ms=por_paso_ms,
        ultimo_mensaje=(
            f"NitroGen + Estratega activos ({'teclado/mouse' if usando_teclado_mouse else mando_slot_desc})."
            if inputs_habilitados else "NitroGen activo (solo observación, inputs OFF)."
        ),
    )

    try:
        while (time.monotonic() - inicio) < duracion_s and not estado.debe_parar():
            titulo, exe_name, box = info_ventana_frontal()
            if inputs_habilitados and not coincide_objetivo(titulo, exe_name, juego, ventana, exes_hint):
                if pasos_totales == 0 and enfocar_ventana_objetivo(juego, ventana, exes_hint):
                    titulo, exe_name, box = info_ventana_frontal()
                if not coincide_objetivo(titulo, exe_name, juego, ventana, exes_hint):
                    _soltar_mando(gamepad, puente_km)
                    if estratega is not None:
                        estratega.actualizar_frame(capturador.capturar_rgb(box), delta_visual=0.0, enfocado=False)
                    estado.publicar(
                        estado="pausa_foco",
                        ultimo_mensaje=f"En pausa: enfoca la ventana de «{juego or ventana or 'tu juego'}» (ahora está «{titulo or exe_name}»).",
                    )
                    time.sleep(0.25)
                    continue

            if any(m in f"{titulo} {exe_name}".lower() for m in EN_LINEA + MMO_Y_LINEA + ANTICHEAT):
                raise PermissionError(f"Juego en línea / anti-cheat detectado al frente ({titulo}). Sesión abortada.")

            raw_img = capturador.capturar_rgb(box)
            img = raw_img.resize((256, 256))
            arr_now = np.asarray(img, dtype=np.int16)
            delta_visual = float(np.mean(np.abs(arr_now - prev_arr))) if prev_arr is not None else 10.0
            prev_arr = arr_now

            if estratega is not None:
                estratega.actualizar_frame(raw_img, delta_visual=delta_visual, enfocado=True)
            directiva = estratega.directiva_actual() if estratega is not None else {
                "fase": "exploracion", "accion": "explorar_rumbo", "rumbo_x": 0.5, "mision": "", "razon": "",
            }
            fase_d = str(directiva.get("fase") or "exploracion")
            accion_d = str(directiva.get("accion") or "explorar_rumbo")

            # En menús, diálogos, tutoriales, curación, diario o interacción precisa, el Estratega controla el paso exacto.
            if inputs_habilitados and (fase_d in _FASES_ESTRATEGICAS or accion_d in _ACCIONES_DISCRETAS):
                _soltar_mando(gamepad, puente_km)
                ahora_m = time.monotonic()
                cooldown = 3.0 if accion_d == "cambiar_personaje" else (1.4 if fase_d == "cinematica" else 0.75)
                puede_pulsar = (ahora_m - ultimo_discreto_t) >= cooldown
                if accion_d == "cambiar_personaje" and (ahora_m - ultimo_cambio_pers_t) < 4.5:
                    puede_pulsar = False
                if puede_pulsar and accion_d != "esperar":
                    titulo_now, exe_now, box_now = info_ventana_frontal()
                    if coincide_objetivo(titulo_now, exe_now, juego, ventana, exes_hint):
                        if accion_d == "clic_ocr" and isinstance(directiva.get("target_xy"), list) and len(directiva["target_xy"]) == 2:
                            _clic_seguro_en_ventana(box_now, directiva["target_xy"][0], directiva["target_xy"][1])
                        else:
                            btn_d = str(directiva.get("boton") or "")
                            if not btn_d:
                                if accion_d == "curar_habilidad":
                                    btn_d = "Y"
                                elif accion_d == "cambiar_personaje":
                                    btn_d = "RB"
                                elif accion_d == "revisar_diario":
                                    btn_d = "BACK"
                                elif accion_d in {"continuar_dialogo", "hablar_npc", "interactuar"}:
                                    btn_d = "A"
                                elif fase_d == "menu":
                                    btn_d = "A"
                            if btn_d:
                                _pulsar_boton_estrategico(gamepad, puente_km, usando_teclado_mouse, btn_d, fase_d)
                        ultimo_discreto_t = ahora_m
                        if accion_d == "cambiar_personaje":
                            ultimo_cambio_pers_t = ahora_m
                        pasos_totales += 1
                mision_str = f" · Misión: {directiva['mision'][:70]}" if directiva.get("mision") else ""
                razon_str = str(directiva.get("razon") or fase_d)[:95]
                ent_d = str(directiva.get("entidad") or "ninguno")
                ent_nom_d = str(directiva.get("entidad_nombre") or "")
                ind_d = str(directiva.get("indicacion_juego") or "")
                estado.publicar(
                    estado="activo",
                    pasos=pasos_totales,
                    vram_mib=_vram_actual_mib(),
                    fase=fase_d,
                    accion=accion_d,
                    entidad=ent_d,
                    entidad_nombre=ent_nom_d,
                    indicacion_juego=ind_d,
                    mision=str(directiva.get("mision") or ""),
                    zona=str(directiva.get("zona") or ""),
                    personaje=str(directiva.get("personaje") or ""),
                    hp_estado=str(directiva.get("hp_estado") or "normal"),
                    usa_vlm=bool(directiva.get("usa_vlm")),
                    razonando=f"{razon_str} ({ent_d}{': ' + ent_nom_d if ent_nom_d else ''})",
                    vlm=razon_str,
                    ultimo_mensaje=f"Estratega ({fase_d}): {razon_str}{mision_str}.",
                )
                time.sleep(0.25)
                continue

            t_p = time.perf_counter()
            pred = session.predict(img)
            dt_chunk_ms = (time.perf_counter() - t_p) * 1000.0
            j_left = pred["j_left"]
            j_right = pred["j_right"]
            buttons = pred["buttons"]
            bloque = min(pasos_por_bloque, len(buttons))
            step_interval = 1.0 / hz

            # Detecta si el juego ignora XInput cuando NitroGen lleva bloques moviendo sticks sin cambio visual
            # (incluso en entrada_modo == "mando", si el control cayó en Slot > 0 o no responde al juego).
            mag_chunk = float(np.max(np.abs(j_left[:bloque]))) + float(np.max(np.abs(j_right[:bloque])))
            if inputs_habilitados and not usando_teclado_mouse and mag_chunk > 0.35:
                bloques_con_input += 1
                if bloques_con_input > 6:
                    if delta_visual < 1.6:
                        bloques_estancados += 1
                    else:
                        bloques_estancados = 0
                umbral_fallback = 8 if (mando_slot_idx is not None and mando_slot_idx > 0) or ("vgamepad local" in mando_slot_desc) else 18
                if bloques_estancados >= umbral_fallback:
                    if not usando_hibrido and mando_slot_idx is not None and mando_slot_idx > 0:
                        usando_hibrido = True
                    else:
                        _soltar_mando(gamepad)
                        usando_teclado_mouse = True
                    bloques_estancados = 0

            for i in range(bloque):
                if estado.debe_parar():
                    break
                if inputs_habilitados:
                    titulo_now, exe_now, box_now = info_ventana_frontal()
                    if not coincide_objetivo(titulo_now, exe_now, juego, ventana, exes_hint):
                        _soltar_mando(gamepad, puente_km)
                        break
                    jl_i, jr_i, btn_i = _aplicar_directiva_en_bloque(
                        j_left[i], j_right[i], buttons[i], BUTTON_ACTION_TOKENS, directiva, i
                    )
                    if usando_teclado_mouse:
                        puente_km.aplicar(BUTTON_ACTION_TOKENS, jl_i, jr_i, btn_i, box_now)
                    elif usando_hibrido:
                        if gamepad is not None:
                            _aplicar_accion_nitrogen(gamepad, BUTTON_ACTION_TOKENS, jl_i, jr_i, btn_i, permitir_menu)
                        puente_km.aplicar(BUTTON_ACTION_TOKENS, jl_i, jr_i, btn_i, box_now)
                    elif gamepad is not None:
                        _aplicar_accion_nitrogen(gamepad, BUTTON_ACTION_TOKENS, jl_i, jr_i, btn_i, permitir_menu)
                pasos_totales += 1
                time.sleep(step_interval)

            ms_efectivos = round(dt_chunk_ms / max(bloque, 1), 2)
            fps_reales = round(pasos_totales / max(time.monotonic() - inicio, 0.01), 1)
            modo_str = "teclado/mouse auto" if usando_teclado_mouse else (f"{mando_slot_desc}+teclado" if usando_hibrido else mando_slot_desc)
            mision_str = f" · Misión: {directiva['mision'][:60]}" if directiva.get("mision") else ""
            razon_str = f" · {directiva['razon'][:75]}" if directiva.get("razon") else ""
            ent_d = str(directiva.get("entidad") or "ninguno")
            ent_nom_d = str(directiva.get("entidad_nombre") or "")
            ind_d = str(directiva.get("indicacion_juego") or "")
            razon_clean = str(directiva.get("razon") or accion_d)[:95]
            estado.publicar(
                estado="activo",
                pasos=pasos_totales,
                latencia_ms=ms_efectivos,
                fps_reales=fps_reales,
                vram_mib=_vram_actual_mib(),
                fase=fase_d,
                accion=accion_d,
                entidad=ent_d,
                entidad_nombre=ent_nom_d,
                indicacion_juego=ind_d,
                mision=str(directiva.get("mision") or ""),
                zona=str(directiva.get("zona") or ""),
                personaje=str(directiva.get("personaje") or ""),
                hp_estado=str(directiva.get("hp_estado") or "normal"),
                usa_vlm=bool(directiva.get("usa_vlm")),
                razonando=f"{razon_clean} ({ent_d}{': ' + ent_nom_d if ent_nom_d else ''})",
                vlm=razon_clean,
                ultimo_mensaje=f"NitroGen+Estratega ({modo_str}, {pasos_totales} acc · {ms_efectivos} ms){razon_str}{mision_str}",
            )
    finally:
        if estratega is not None:
            estratega.detener()
        _soltar_mando(gamepad, puente_km)
        capturador.cerrar()


def _carpeta_checkpoints(motor: str, juego: str) -> Path:
    base_juego = limpiar_slug(juego) if str(juego or "").strip() else "_ia-sesion"
    destino = RL_RAIZ / base_juego / "rl" / motor
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def _crear_entorno_rl(
    entorno_id: str,
    cfg: dict[str, Any],
    estado: EstadoWorker,
):
    import gymnasium as gym
    import numpy as np

    if entorno_id != "ventana_juego":
        return gym.make(entorno_id), False

    juego = str(cfg.get("juego") or "")
    ventana = str(cfg.get("ventana") or "")
    verificar_seguridad_objetivo(juego, ventana)
    inputs_habilitados = bool(cfg.get("inputs_habilitados", False))

    class VentanaJuegoRLEnv(gym.Env):
        """Entorno Gymnasium sobre ventana real de juego offline + mando virtual seguro."""

        metadata = {"render_modes": []}

        def __init__(self) -> None:
            super().__init__()
            self.observation_space = gym.spaces.Box(low=0, high=255, shape=(84, 84, 1), dtype=np.uint8)
            self.action_space = gym.spaces.Discrete(9)
            self.capturador = CapturadorPantalla()
            self.gamepad = None
            if inputs_habilitados:
                self.gamepad, _ = _abrir_mando_slot1()
            self._prev_obs = None
            self._steps = 0
            self._exes_hint = [str(x) for x in (cfg.get("exes") or []) if str(x).strip()]

        def _obs_actual(self):
            import cv2
            titulo, exe_name, box = info_ventana_frontal()
            enfocado = coincide_objetivo(titulo, exe_name, juego, ventana, self._exes_hint)
            img = self.capturador.capturar_rgb(box if enfocado else None)
            gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
            resized = cv2.resize(gray, (84, 84), interpolation=cv2.INTER_AREA)
            return resized[:, :, None].astype(np.uint8), enfocado, titulo, exe_name

        def _aplicar_discreta(self, action: int) -> None:
            if not inputs_habilitados or self.gamepad is None:
                return
            import vgamepad as vg
            self.gamepad.reset()
            if action == 1:
                self.gamepad.left_joystick(0, 32767)
            elif action == 2:
                self.gamepad.left_joystick(0, -32768)
            elif action == 3:
                self.gamepad.left_joystick(-32768, 0)
            elif action == 4:
                self.gamepad.left_joystick(32767, 0)
            elif action == 5:
                self.gamepad.press_button(vg.XUSB_BUTTON.XUSB_GAMEPAD_A)
            elif action == 6:
                self.gamepad.press_button(vg.XUSB_BUTTON.XUSB_GAMEPAD_B)
            elif action == 7:
                self.gamepad.press_button(vg.XUSB_BUTTON.XUSB_GAMEPAD_X)
            elif action == 8:
                self.gamepad.press_button(vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER)
            self.gamepad.update()

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            obs, _, _, _ = self._obs_actual()
            self._prev_obs = obs
            self._steps = 0
            return obs, {}

        def step(self, action):
            obs, enfocado, titulo, exe_name = self._obs_actual()
            if any(m in f"{titulo} {exe_name}".lower() for m in EN_LINEA + MMO_Y_LINEA + ANTICHEAT):
                _soltar_mando(self.gamepad)
                raise PermissionError(f"Juego en línea/anti-cheat detectado ({titulo}).")
            if inputs_habilitados and not enfocado:
                _soltar_mando(self.gamepad)
                reward = 0.0
                time.sleep(0.1)
            else:
                self._aplicar_discreta(int(action))
                time.sleep(0.03)
                diff = float(np.mean(np.abs(obs.astype(np.float32) - self._prev_obs.astype(np.float32)))) if self._prev_obs is not None else 0.0
                reward = min(1.0, diff / 40.0)
            self._prev_obs = obs
            self._steps += 1
            if estado.debe_parar():
                _soltar_mando(self.gamepad)
            return obs, reward, False, self._steps >= 512, {"enfocado": enfocado}

        def close(self) -> None:
            _soltar_mando(self.gamepad)
            self.capturador.cerrar()

    return VentanaJuegoRLEnv(), True


def ejecutar_sb3(cfg: dict[str, Any], estado: EstadoWorker) -> None:
    import gymnasium as gym
    import numpy as np
    import torch
    from stable_baselines3 import DQN, PPO
    from stable_baselines3.common.callbacks import BaseCallback

    algo_name = str(cfg.get("algoritmo") or "PPO").upper()
    if algo_name not in {"PPO", "DQN"}:
        algo_name = "PPO"
    algo_cls = PPO if algo_name == "PPO" else DQN

    entorno_id = str(cfg.get("entorno") or "CartPole-v1").strip() or "CartPole-v1"
    juego = str(cfg.get("juego") or "")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    dispositivo = f"cuda · {torch.cuda.get_device_name(0)}" if device == "cuda" else "cpu"
    modo = str(cfg.get("modo") or "entrenar")

    env, es_ventana = _crear_entorno_rl(entorno_id, cfg, estado)
    es_imagen = isinstance(env.observation_space, gym.spaces.Box) and len(env.observation_space.shape) == 3
    policy_name = "CnnPolicy" if es_imagen else "MlpPolicy"
    ckpt_dir = _carpeta_checkpoints("sb3", juego or entorno_id)

    try:
        if modo == "entrenar":
            total_steps = max(500, min(2_000_000, int(cfg.get("timesteps") or 4000)))
            learning_rate = float(cfg.get("learning_rate") or 3e-4)
            kwargs: dict[str, Any] = {
                "learning_rate": learning_rate,
                "device": device,
                "verbose": 0,
            }
            if algo_name == "DQN":
                kwargs["buffer_size"] = 8192 if es_imagen else 20000
                kwargs["learning_starts"] = min(200, max(50, total_steps // 10))
                kwargs["batch_size"] = 64
            else:
                kwargs["n_steps"] = min(1024, max(128, total_steps // 2))
                kwargs["batch_size"] = 64

            model = algo_cls(policy_name, env, **kwargs)
            t_inicio = time.perf_counter()

            class MatickCallback(BaseCallback):
                def __init__(self) -> None:
                    super().__init__()
                    self.rewards: list[float] = []
                    self._ep_rew = 0.0

                def _on_step(self) -> bool:
                    rews = self.locals.get("rewards")
                    dones = self.locals.get("dones")
                    if rews is not None and len(rews):
                        self._ep_rew += float(rews[0])
                    if dones is not None and len(dones) and dones[0]:
                        self.rewards.append(self._ep_rew)
                        self._ep_rew = 0.0
                    pasos = int(self.num_timesteps)
                    dt = max(time.perf_counter() - t_inicio, 0.01)
                    rmedia = round(float(np.mean(self.rewards[-20:])), 2) if self.rewards else round(self._ep_rew, 2)
                    estado.publicar(
                        estado="activo",
                        algoritmo=algo_name,
                        pasos=pasos,
                        fps_reales=round(pasos / dt, 1),
                        recompensa_media=rmedia,
                        recompensa_ultima=round(self.rewards[-1], 2) if self.rewards else round(self._ep_rew, 2),
                        vram_mib=_vram_actual_mib(),
                        dispositivo=dispositivo,
                        ultimo_mensaje=f"SB3 {algo_name} entrenando en {entorno_id}: {pasos}/{total_steps} pasos (recompensa {rmedia}).",
                    )
                    return not estado.debe_parar()

            cb = MatickCallback()
            estado.publicar(
                forzar=True,
                estado="activo",
                algoritmo=algo_name,
                dispositivo=dispositivo,
                ultimo_mensaje=f"Iniciando entrenamiento Stable-Baselines3 {algo_name} ({policy_name}) en {entorno_id}…",
            )
            model.learn(total_timesteps=total_steps, callback=cb)
            nombre_base = f"sb3_{algo_name.lower()}_{limpiar_slug(entorno_id)}_{int(time.time())}"
            zip_path = ckpt_dir / f"{nombre_base}.zip"
            model.save(str(ckpt_dir / nombre_base))
            rmedia = round(float(np.mean(cb.rewards[-20:])), 2) if cb.rewards else round(cb._ep_rew, 2)
            escribir_json_atomico(
                ckpt_dir / f"{nombre_base}.meta.json",
                {
                    "motor": "sb3",
                    "algoritmo": algo_name,
                    "policy": policy_name,
                    "entorno": entorno_id,
                    "juego": juego,
                    "timesteps": int(model.num_timesteps),
                    "recompensa_media": rmedia,
                    "checkpoint": str(zip_path),
                    "fecha": time.strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
            dt = max(time.perf_counter() - t_inicio, 0.01)
            estado.publicar(
                forzar=True,
                activo=False,
                estado="detenido" if estado.stop_reason else "completado",
                algoritmo=algo_name,
                pasos=int(model.num_timesteps),
                fps_reales=round(model.num_timesteps / dt, 1),
                recompensa_media=rmedia,
                vram_mib=_vram_actual_mib(),
                dispositivo=dispositivo,
                checkpoint=str(zip_path),
                ultimo_mensaje=f"SB3 {algo_name} guardado en {zip_path.name} · {model.num_timesteps} pasos · recompensa media {rmedia}.",
            )
            return

        # Modo probar / jugar: carga el checkpoint pedido o el más reciente compatible
        ckpt_sel = str(cfg.get("checkpoint") or "").strip()
        ckpt_file = Path(ckpt_sel) if ckpt_sel else None
        if ckpt_file is None or not ckpt_file.is_file():
            candidatos = sorted(ckpt_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            ckpt_file = candidatos[0] if candidatos else None

        if ckpt_file is not None and ckpt_file.is_file():
            if "dqn" in ckpt_file.name.lower() and not cfg.get("algoritmo"):
                algo_cls = DQN
                algo_name = "DQN"
            model = algo_cls.load(str(ckpt_file), env=env, device=device)
            ckpt_usado = str(ckpt_file)
        else:
            # Si no existe checkpoint todavía y solo pidieron probar, crea y valida política mínima
            model = algo_cls(policy_name, env, device=device, verbose=0)
            ckpt_usado = "(política recién inicializada sin .zip previo)"

        obs, _ = env.reset()
        pasos_eval = max(50, int(cfg.get("pasos_eval") or (3000 if es_ventana else 400)))
        ep_rew = 0.0
        rewards: list[float] = []
        t_inicio = time.perf_counter()
        latencias: list[float] = []
        for idx in range(pasos_eval):
            if estado.debe_parar():
                break
            t_s = time.perf_counter()
            action, _ = model.predict(obs, deterministic=True)
            latencias.append((time.perf_counter() - t_s) * 1000.0)
            obs, reward, terminated, truncated, _ = env.step(action)
            ep_rew += float(reward)
            if terminated or truncated:
                rewards.append(ep_rew)
                ep_rew = 0.0
                obs, _ = env.reset()
            dt = max(time.perf_counter() - t_inicio, 0.01)
            rmedia = round(float(np.mean(rewards[-20:])), 2) if rewards else round(ep_rew, 2)
            estado.publicar(
                estado="activo",
                algoritmo=algo_name,
                pasos=idx + 1,
                fps_reales=round((idx + 1) / dt, 1),
                latencia_ms=round(float(np.mean(latencias[-50:])), 2),
                recompensa_media=rmedia,
                recompensa_ultima=round(ep_rew, 2),
                vram_mib=_vram_actual_mib(),
                dispositivo=dispositivo,
                checkpoint=ckpt_usado,
                ultimo_mensaje=f"SB3 {algo_name} ejecutando en {entorno_id} ({idx + 1} pasos).",
            )
        rmedia = round(float(np.mean(rewards[-20:])), 2) if rewards else round(ep_rew, 2)
        estado.publicar(
            forzar=True,
            activo=False,
            estado="detenido" if estado.stop_reason else "completado",
            algoritmo=algo_name,
            recompensa_media=rmedia,
            vram_mib=_vram_actual_mib(),
            dispositivo=dispositivo,
            checkpoint=ckpt_usado,
            ultimo_mensaje=f"SB3 {algo_name} finalizado · recompensa media {rmedia} ({ckpt_usado}).",
        )
    finally:
        try:
            env.close()
        except Exception:
            pass


def ejecutar_rllib(cfg: dict[str, Any], estado: EstadoWorker) -> None:
    os.environ.setdefault("RAY_ACCEL_ENV_VAR_OVERRIDE_ON_ZERO", "0")
    os.environ.setdefault("PYTHONUTF8", "1")
    import numpy as np
    import ray
    from ray import tune
    from ray.rllib.algorithms.algorithm import Algorithm
    from ray.rllib.algorithms.dqn import DQNConfig
    from ray.rllib.algorithms.ppo import PPOConfig
    import torch

    algo_name = str(cfg.get("algoritmo") or "PPO").upper()
    if algo_name not in {"PPO", "DQN"}:
        algo_name = "PPO"

    entorno_id = str(cfg.get("entorno") or "CartPole-v1").strip() or "CartPole-v1"
    juego = str(cfg.get("juego") or "")
    use_gpu = torch.cuda.is_available()
    dispositivo = f"cuda · {torch.cuda.get_device_name(0)}" if use_gpu else "cpu"
    modo = str(cfg.get("modo") or "entrenar")

    if entorno_id == "ventana_juego":
        verificar_seguridad_objetivo(juego, str(cfg.get("ventana") or ""))
        tune.register_env("matick_ventana_juego", lambda _env_cfg: _crear_entorno_rl("ventana_juego", cfg, estado)[0])
        env_reg = "matick_ventana_juego"
    else:
        env_reg = entorno_id

    estado.publicar(
        forzar=True,
        estado="activo",
        algoritmo=algo_name,
        dispositivo=dispositivo,
        ultimo_mensaje=f"Iniciando Ray RLlib {algo_name} en {dispositivo}…",
    )

    ray.init(ignore_reinit_error=True, include_dashboard=False, log_to_driver=False, logging_level=logging.ERROR)
    algo = None
    try:
        estado.publicar(
            forzar=True,
            estado="activo",
            algoritmo=algo_name,
            dispositivo=dispositivo,
            ultimo_mensaje=f"Ray inicializado · preparando {algo_name} en {dispositivo}…",
        )
        ckpt_dir_root = _carpeta_checkpoints("rllib", juego or entorno_id)
        ckpt_sel = str(cfg.get("checkpoint") or "").strip()

        if modo == "entrenar":
            iters = max(1, min(2000, int(cfg.get("iteraciones") or cfg.get("iterations") or 3)))
            if algo_name == "DQN":
                conf = (
                    DQNConfig()
                    .environment(env_reg)
                    .framework("torch")
                    .env_runners(num_env_runners=0)
                    .learners(num_gpus_per_learner=1 if use_gpu else 0)
                )
                if entorno_id == "ventana_juego":
                    conf = conf.training(replay_buffer_config={"capacity": 8192}, train_batch_size=64)
            else:
                conf = (
                    PPOConfig()
                    .environment(env_reg)
                    .framework("torch")
                    .env_runners(num_env_runners=0)
                    .learners(num_gpus_per_learner=1 if use_gpu else 0)
                )

            algo = conf.build_algo()
            estado.publicar(
                forzar=True,
                estado="activo",
                algoritmo=algo_name,
                dispositivo=dispositivo,
                ultimo_mensaje=f"RLlib {algo_name} listo · ejecutando iteración 1/{iters}…",
            )
            rmedia = None
            pasos_totales = 0
            t_inicio = time.perf_counter()

            for it in range(1, iters + 1):
                if estado.debe_parar():
                    break
                res = algo.train()
                er = res.get("env_runners", {}) if isinstance(res, dict) else {}
                rmedia_raw = er.get("episode_return_mean")
                if rmedia_raw is None:
                    rmedia_raw = res.get("episode_reward_mean")
                if isinstance(rmedia_raw, (int, float)) and not np.isnan(rmedia_raw):
                    rmedia = round(float(rmedia_raw), 2)
                pasos_totales = int(res.get("num_env_steps_sampled_lifetime") or er.get("num_env_steps_sampled_lifetime") or it * 1000)
                dt = max(time.perf_counter() - t_inicio, 0.01)
                estado.publicar(
                    forzar=True,
                    estado="activo",
                    algoritmo=algo_name,
                    pasos=pasos_totales,
                    fps_reales=round(pasos_totales / dt, 1),
                    recompensa_media=rmedia,
                    vram_mib=_vram_actual_mib(),
                    dispositivo=dispositivo,
                    ultimo_mensaje=f"RLlib {algo_name} iter {it}/{iters} · pasos {pasos_totales} · recompensa {rmedia}.",
                )

            save_dir = ckpt_dir_root / f"rllib_{algo_name.lower()}_{limpiar_slug(entorno_id)}_{int(time.time())}"
            save_dir.mkdir(parents=True, exist_ok=True)
            saved = algo.save(str(save_dir))
            ckpt_saved = str(getattr(saved, "checkpoint", None).path if hasattr(saved, "checkpoint") else saved)
            escribir_json_atomico(
                save_dir.with_suffix(".meta.json"),
                {
                    "motor": "rllib",
                    "algoritmo": algo_name,
                    "entorno": entorno_id,
                    "juego": juego,
                    "iteraciones": iters,
                    "pasos": pasos_totales,
                    "recompensa_media": rmedia,
                    "checkpoint": ckpt_saved,
                    "fecha": time.strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
            estado.publicar(
                forzar=True,
                activo=False,
                estado="detenido" if estado.stop_reason else "completado",
                algoritmo=algo_name,
                pasos=pasos_totales,
                recompensa_media=rmedia,
                vram_mib=_vram_actual_mib(),
                dispositivo=dispositivo,
                checkpoint=ckpt_saved,
                ultimo_mensaje=f"RLlib {algo_name} guardado en {save_dir.name} · recompensa media {rmedia}.",
            )
            return

        # Modo probar / jugar: restaura checkpoint guardado si existe
        ckpt_path = Path(ckpt_sel) if ckpt_sel else None
        if ckpt_path is None or not ckpt_path.exists():
            dirs = sorted([d for d in ckpt_dir_root.iterdir() if d.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
            ckpt_path = dirs[0] if dirs else None

        if ckpt_path is not None and ckpt_path.exists():
            algo = Algorithm.from_checkpoint(str(ckpt_path))
            ckpt_usado = str(ckpt_path)
        else:
            algo = (
                PPOConfig()
                .environment(env_reg)
                .framework("torch")
                .env_runners(num_env_runners=0)
                .learners(num_gpus_per_learner=1 if use_gpu else 0)
                .build_algo()
            )
            ckpt_usado = "(política RLlib inicial sin checkpoint previo)"

        module = algo.get_module()
        try:
            mod_device = next(module.parameters()).device
        except StopIteration:
            mod_device = torch.device("cpu")
        env, es_ventana = _crear_entorno_rl(entorno_id, cfg, estado)
        try:
            obs, _ = env.reset()
            pasos_eval = max(40, int(cfg.get("pasos_eval") or (2000 if es_ventana else 250)))
            ep_rew = 0.0
            rewards: list[float] = []
            t_inicio = time.perf_counter()
            for idx in range(pasos_eval):
                if estado.debe_parar():
                    break
                obs_t = torch.as_tensor(obs, dtype=torch.float32, device=mod_device).unsqueeze(0)
                with torch.inference_mode():
                    out = module.forward_inference({"obs": obs_t})
                if "actions" in out:
                    act_t = out["actions"][0]
                    action = int(act_t.item()) if act_t.numel() == 1 else act_t.cpu().numpy()
                else:
                    logits = out["action_dist_inputs"][0]
                    action = int(torch.argmax(logits).item())
                obs, reward, terminated, truncated, _ = env.step(action)
                ep_rew += float(reward)
                if terminated or truncated:
                    rewards.append(ep_rew)
                    ep_rew = 0.0
                    obs, _ = env.reset()
                dt = max(time.perf_counter() - t_inicio, 0.01)
                rmedia = round(float(np.mean(rewards[-20:])), 2) if rewards else round(ep_rew, 2)
                estado.publicar(
                    estado="activo",
                    algoritmo=algo_name,
                    pasos=idx + 1,
                    fps_reales=round((idx + 1) / dt, 1),
                    recompensa_media=rmedia,
                    recompensa_ultima=round(ep_rew, 2),
                    vram_mib=_vram_actual_mib(),
                    dispositivo=dispositivo,
                    checkpoint=ckpt_usado,
                    ultimo_mensaje=f"RLlib {algo_name} ejecutando en {entorno_id} ({idx + 1} pasos).",
                )
            rmedia = round(float(np.mean(rewards[-20:])), 2) if rewards else round(ep_rew, 2)
            estado.publicar(
                forzar=True,
                activo=False,
                estado="detenido" if estado.stop_reason else "completado",
                algoritmo=algo_name,
                recompensa_media=rmedia,
                vram_mib=_vram_actual_mib(),
                dispositivo=dispositivo,
                checkpoint=ckpt_usado,
                ultimo_mensaje=f"RLlib {algo_name} finalizado · recompensa media {rmedia}.",
            )
        finally:
            try:
                env.close()
            except Exception:
                pass
    finally:
        if algo is not None:
            try:
                algo.stop()
            except Exception:
                pass
        try:
            ray.shutdown()
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Worker exclusivo de IA para videojuegos de Matick")
    parser.add_argument("--config-file", required=True)
    args = parser.parse_args()

    cfg = leer_json(Path(args.config_file))
    estado_path = Path(cfg["estado_file"])
    control_path = Path(cfg["control_file"])
    estado = EstadoWorker(estado_path, control_path, cfg)

    def _on_signal(_sig, _frame) -> None:
        estado.stop_reason = "Señal de cierre recibida."

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _on_signal)
        except Exception:
            pass

    motor = str(cfg.get("motor") or "").lower().strip()
    try:
        if motor == "nitrogen":
            ejecutar_nitrogen(cfg, estado)
        elif motor == "sb3":
            ejecutar_sb3(cfg, estado)
        elif motor == "rllib":
            ejecutar_rllib(cfg, estado)
        else:
            raise ValueError(f"Motor desconocido para worker de videojuegos: {motor}")
        if estado.datos.get("activo"):
            estado.publicar(
                forzar=True,
                activo=False,
                estado="detenido" if estado.stop_reason else "completado",
                ultimo_mensaje=estado.stop_reason or "Sesión finalizada limpiamente.",
            )
        return 0
    except Exception as exc:
        estado.publicar(
            forzar=True,
            activo=False,
            estado="error",
            error=str(exc),
            ultimo_mensaje=f"Error en {motor}: {exc}",
        )
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
