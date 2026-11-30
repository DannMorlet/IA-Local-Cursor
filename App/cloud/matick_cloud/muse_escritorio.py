"""Motor de Escritorio Local de ultra-baja latencia para la API de Muse en Matick Studio LM.

Diseñado para minimizar al máximo los milisegundos entre «ver pantalla -> actuar -> volver a ver»:
- Captura persistente con DXGI Desktop Duplication (GPU, ~1-3 ms) y respaldo directo GDI BitBlt
  en memoria (sin escribir en disco salvo que se pida URL pública).
- Compresión JPEG/WebP rápida en RAM (sin optimize=True) y soporte de recorte por región y
  detección de cambios por hash rápido.
- Acciones directas Win32 en proceso (SendInput / PostMessageW en segundo plano) sin sobrecarga
  de subprocesos MCP ni escrituras bloqueantes a disco.
- Soporte de lotes (`acciones: [...]`) + `capturar_despues: true` en un solo viaje HTTP.
- Notifica al instante al segundo cursor animado de Matick (`cursor_ia_overlay`) y enciende el
  borde amarillo de seguridad respetando `Escritorio Local`, `PARAR` (Esc) y `apps_bloqueadas`.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import io
import os
import queue
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

from . import cursor_ia_overlay

# ---------------------------------------------------------------------------
# Constantes Win32 para SendInput / PostMessageW / GDI BitBlt
# ---------------------------------------------------------------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_ABSOLUTE = 0x4000, 0x8000
MOUSEINPUT_MOVE_ABS = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x0004, 0x0008
WHEEL_DELTA = 120
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0201, 0x0202, 0x0203
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205
WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0207, 0x0208
WM_MOUSEWHEEL = 0x020A
MK_LBUTTON, MK_RBUTTON, MK_MBUTTON = 1, 2, 16

MAX_BATCH_ACCIONES = 30
MAX_TEXTO_ESCRIBIR = 2000
DXGI_IDLE_CLOSE_S = 30.0

_BLOQUEADAS_ATAJOS = frozenset({
    "ctrl+alt+del", "ctrl+alt+delete", "ctrl+alt+supr", "ctrl+alt+suprimir",
    "win+l", "lwin+l", "rwin+l",
})

_BOTONES_ALIAS = {
    "izq": "left", "izquierdo": "left", "izquierda": "left", "left": "left", "primary": "left",
    "der": "right", "derecho": "right", "derecha": "right", "right": "right", "secondary": "right",
    "medio": "middle", "central": "middle", "middle": "middle",
}
_BTN_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
}

_EXT_VKS = (
    {0xA3, 0xA5, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0x90}
    | set(range(0x21, 0x29))
    | set(range(0xA6, 0xB8))
)
_VK_NAMES: dict[str, int] = {
    "shift": 0x10, "mayus": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12,
    "lshift": 0xA0, "rshift": 0xA1, "lctrl": 0xA2, "rctrl": 0xA3,
    "lalt": 0xA4, "ralt": 0xA5, "altgr": 0xA5, "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "super": 0x5B,
    "backspace": 0x08, "retroceso": 0x08, "bksp": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "intro": 0x0D,
    "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "espacio": 0x20,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "end": 0x23, "fin": 0x23,
    "home": 0x24, "inicio": 0x24,
    "left": 0x25, "izquierda": 0x25, "up": 0x26, "arriba": 0x26,
    "right": 0x27, "derecha": 0x27, "down": 0x28, "abajo": 0x28,
    "printscreen": 0x2C, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E, "supr": 0x2E, "suprimir": 0x2E,
    "apps": 0x5D, "menu": 0x5D, "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "next_track": 0xB0, "prev_track": 0xB1, "play_pause": 0xB3,
}
for _i in range(1, 25):
    _VK_NAMES[f"f{_i}"] = 0x70 + _i - 1
for _i in range(10):
    _VK_NAMES[f"num{_i}"] = 0x60 + _i

if os.name == "nt":
    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
        ]


# ---------------------------------------------------------------------------
# Utilidades Win32 directas (inicializadas una sola vez)
# ---------------------------------------------------------------------------
class _WinFast:
    def __init__(self) -> None:
        self._ready = False
        self.u: Any = None
        self.g: Any = None
        self.k: Any = None

    def init(self) -> None:
        if self._ready:
            return
        if os.name != "nt":
            raise RuntimeError("Escritorio Local solo funciona en Windows.")
        u = ctypes.WinDLL("user32", use_last_error=True)
        g = ctypes.WinDLL("gdi32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
            if not u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                u.SetProcessDPIAware()
        except Exception:
            try:
                u.SetProcessDPIAware()
            except Exception:
                pass
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        u.SendInput.restype = wintypes.UINT
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        u.SetCursorPos.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        u.MapVirtualKeyW.restype = wintypes.UINT
        u.VkKeyScanW.argtypes = [wintypes.WCHAR]
        u.VkKeyScanW.restype = ctypes.c_short
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
        u.ChildWindowFromPointEx.restype = wintypes.HWND
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.WindowFromPoint.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsIconic.argtypes = [wintypes.HWND]
        u.IsIconic.restype = wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u.IsClipboardFormatAvailable.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = wintypes.HANDLE
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        g.CreateDIBSection.restype = wintypes.HBITMAP
        g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        g.SelectObject.restype = wintypes.HGDIOBJ
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        g.BitBlt.restype = wintypes.BOOL
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HGLOBAL
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalFree.argtypes = [wintypes.HGLOBAL]
        k.GlobalSize.argtypes = [wintypes.HGLOBAL]
        k.GlobalSize.restype = ctypes.c_size_t
        self.u, self.g, self.k = u, g, k
        self._ready = True

    def virtual_rect(self) -> tuple[int, int, int, int]:
        self.init()
        gm = self.u.GetSystemMetrics
        return int(gm(76)), int(gm(77)), max(1, int(gm(78))), max(1, int(gm(79)))

    def cursor_pos(self) -> tuple[int, int]:
        self.init()
        pt = wintypes.POINT()
        if not self.u.GetCursorPos(ctypes.byref(pt)):
            return 0, 0
        return int(pt.x), int(pt.y)

    def monitors(self) -> list[dict[str, Any]]:
        self.init()
        lista: list[dict[str, Any]] = []
        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def cb(hmon, _hdc, _lprect, _lparam):
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if self.u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcMonitor
                lista.append({
                    "left": int(r.left), "top": int(r.top),
                    "width": int(r.right - r.left), "height": int(r.bottom - r.top),
                    "primary": bool(mi.dwFlags & 1),
                })
            return True

        self.u.EnumDisplayMonitors(None, None, cb_type(cb), 0)
        # Principal primero, luego el resto (misma convención que BordeControl y cursor-mcp)
        lista.sort(key=lambda m: (0 if m["primary"] else 1, m["left"], m["top"]))
        for idx, m in enumerate(lista, 1):
            m["indice"] = idx
        if not lista:
            l, t, w, h = self.virtual_rect()
            lista.append({"indice": 1, "left": l, "top": t, "width": w, "height": h, "primary": True})
        return lista

    def ventana_activa(self) -> dict[str, Any]:
        self.init()
        hwnd = int(self.u.GetForegroundWindow() or 0)
        if not hwnd:
            return {"hwnd": 0, "titulo": "", "pid": 0}
        n = self.u.GetWindowTextLengthW(hwnd)
        titulo = ""
        if n > 0:
            buf = ctypes.create_unicode_buffer(min(n + 1, 256))
            self.u.GetWindowTextW(hwnd, buf, len(buf))
            titulo = buf.value.strip()
        pid = wintypes.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rc = wintypes.RECT()
        self.u.GetWindowRect(hwnd, ctypes.byref(rc))
        return {
            "hwnd": hwnd,
            "pid": int(pid.value),
            "titulo": titulo,
            "rect": [int(rc.left), int(rc.top), int(rc.right - rc.left), int(rc.bottom - rc.top)],
        }

    def listar_ventanas(self, filtro: str = "", limite: int = 30) -> list[dict[str, Any]]:
        self.init()
        fg = int(self.u.GetForegroundWindow() or 0)
        q = str(filtro or "").strip().casefold()
        res: list[dict[str, Any]] = []
        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, _lp):
            if not self.u.IsWindowVisible(hwnd):
                return True
            n = self.u.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(min(n + 1, 256))
            self.u.GetWindowTextW(hwnd, buf, len(buf))
            tit = buf.value.strip()
            if not tit or (q and q not in tit.casefold()):
                return True
            rc = wintypes.RECT()
            self.u.GetWindowRect(hwnd, ctypes.byref(rc))
            w, h = int(rc.right - rc.left), int(rc.bottom - rc.top)
            if w < 10 or h < 10:
                return True
            pid = wintypes.DWORD()
            self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            res.append({
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "titulo": tit[:160],
                "rect": [int(rc.left), int(rc.top), w, h],
                "minimizada": bool(self.u.IsIconic(hwnd)),
                "activa": int(hwnd) == fg,
            })
            return len(res) < max(1, min(100, limite))

        self.u.EnumWindows(cb_type(cb), 0)
        return res

    def gdi_bitblt_bgra(self, left: int, top: int, width: int, height: int) -> tuple[bytes, int, int, int]:
        """Captura directa por GDI BitBlt a DIBSection 32-bit (sin Pillow ImageGrab, ~6-12 ms en 1080p)."""
        self.init()
        scr_dc = self.u.GetDC(None)
        mem_dc = self.g.CreateCompatibleDC(scr_dc)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = self.g.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old = self.g.SelectObject(mem_dc, hbmp)
        try:
            ok = self.g.BitBlt(mem_dc, 0, 0, width, height, scr_dc, left, top, SRCCOPY)
            if not ok:
                err = ctypes.get_last_error()
                if err in (5, 6):
                    raise PermissionError("Windows bloqueó la captura de pantalla (pantalla bloqueada, UAC o sesión sin acceso al escritorio).")
                raise OSError(f"GDI BitBlt falló al capturar pantalla (err={err}).")
            pitch = width * 4
            raw = ctypes.string_at(bits.value, pitch * height)
            return raw, pitch, width, height
        finally:
            self.g.SelectObject(mem_dc, old)
            self.g.DeleteObject(hbmp)
            self.g.DeleteDC(mem_dc)
            self.u.ReleaseDC(None, scr_dc)

    def send_inputs(self, inputs: list[_INPUT]) -> None:
        self.init()
        n = len(inputs)
        if n <= 0:
            return
        arr = (_INPUT * n)(*inputs)
        sent = self.u.SendInput(n, arr, ctypes.sizeof(_INPUT))
        if sent != n:
            raise OSError(f"SendInput rechazado por Windows ({sent}/{n}, err={ctypes.get_last_error()}). Posible ventana elevada/UAC.")


_WIN = _WinFast()


# ---------------------------------------------------------------------------
# Motor de captura persistente DXGI + GDI BitBlt
# ---------------------------------------------------------------------------
class MotorPantallaRapida:
    """Captura de pantalla persistente DXGI (GPU) + GDI BitBlt directo en RAM con latencia mínima."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._dxgi: dict[int, Any] = {}          # monitor_idx (0-based) -> CapturaDXGI
        self._dxgi_backoff: dict[int, float] = {}  # evitar reintentar D3D11CreateDevice cada ms si falló
        self._ultimo_crudo: dict[int, tuple[bytes, int, int, int, float, str]] = {}  # datos, pitch, w, h, ts, hash
        self._ultimo_enc: tuple[tuple[Any, ...], bytes, tuple[int, int], float] | None = None
        self._ultimo_uso: float = 0.0
        self.ultima_geometria: dict[str, Any] = {}  # para traducir espacio="imagen" -> pantalla

    def _fast_hash(self, datos: bytes) -> str:
        # Muestreo uniforme de ~4 KB sobre el framebuffer (<0.05 ms) para detectar cambios al instante
        n = len(datos)
        step = max(1, n // 4096)
        return hashlib.blake2b(datos[::step], digest_size=8).hexdigest()

    def _obtener_dxgi(self, mon_zero: int, ahora: float) -> Any | None:
        cap = self._dxgi.get(mon_zero)
        if cap is not None:
            return cap
        if ahora < self._dxgi_backoff.get(mon_zero, 0.0):
            return None
        try:
            from .captura_dxgi import CapturaDXGI
            cap = CapturaDXGI(monitor=mon_zero)
            self._dxgi[mon_zero] = cap
            return cap
        except Exception:
            self._dxgi_backoff[mon_zero] = ahora + 3.0
            return None

    def cerrar(self) -> None:
        with self._lock:
            for cap in self._dxgi.values():
                try:
                    cap.cerrar()
                except Exception:
                    pass
            self._dxgi.clear()
            self._dxgi_backoff.clear()
            self._ultimo_crudo.clear()
            self._ultimo_enc = None

    def _liberar_si_ocioso(self, ahora: float) -> None:
        if self._dxgi and (ahora - self._ultimo_uso) > DXGI_IDLE_CLOSE_S:
            for cap in self._dxgi.values():
                try:
                    cap.cerrar()
                except Exception:
                    pass
            self._dxgi.clear()

    def capturar(
        self,
        *,
        monitor: int = 1,
        max_lado: int = 1280,
        calidad: int = 70,
        formato: str = "jpeg",
        region: tuple[int, int, int, int] | None = None,
        si_cambio_desde: str = "",
        forzar_refresco: bool = False,
    ) -> dict[str, Any]:
        """Captura en RAM y devuelve bytes codificados + metadatos + latencia_ms."""
        from PIL import Image

        t0 = time.perf_counter()
        _WIN.init()
        mons = _WIN.monitors()
        mon_idx = max(1, min(len(mons), int(monitor or 1)))
        mon_info = mons[mon_idx - 1]
        mon_l, mon_t, mon_w, mon_h = mon_info["left"], mon_info["top"], mon_info["width"], mon_info["height"]
        max_lado = max(256, min(2560, int(max_lado or 1280)))
        calidad = max(30, min(95, int(calidad or 70)))
        fmt = "webp" if str(formato or "").lower() == "webp" else "jpeg"

        # Recorte directo por GDI si el usuario especificó una región pequeña (ultra rápido, ~2-4 ms)
        backend = "gdi"
        crop_l, crop_t, crop_w, crop_h = mon_l, mon_t, mon_w, mon_h
        if region is not None:
            rx, ry, rw, rh = region
            crop_l = max(mon_l, min(mon_l + mon_w - 1, int(rx)))
            crop_t = max(mon_t, min(mon_t + mon_h - 1, int(ry)))
            crop_w = max(16, min(mon_l + mon_w - crop_l, int(rw)))
            crop_h = max(16, min(mon_t + mon_h - crop_t, int(rh)))

        with self._lock:
            ahora = time.monotonic()
            self._liberar_si_ocioso(ahora)
            self._ultimo_uso = ahora

            datos = b""
            pitch = 0
            fw = fh = 0
            frame_hash = ""
            if region is not None and (crop_w * crop_h) <= (mon_w * mon_h * 0.5):
                # Región pequeña: BitBlt solo del rectángulo pedido
                datos, pitch, fw, fh = _WIN.gdi_bitblt_bgra(crop_l, crop_t, crop_w, crop_h)
                frame_hash = self._fast_hash(datos)
                backend = "gdi_region"
            else:
                mon_zero = mon_idx - 1
                dxgi = self._obtener_dxgi(mon_zero, ahora)
                crudo = None
                if dxgi is not None and dxgi.ancho == mon_w and dxgi.alto == mon_h:
                    try:
                        crudo = dxgi.cuadro_crudo(espera_ms=0 if mon_zero in self._ultimo_crudo else 8)
                    except Exception:
                        try:
                            dxgi.cerrar()
                        except Exception:
                            pass
                        self._dxgi.pop(mon_zero, None)
                        self._dxgi_backoff[mon_zero] = ahora + 3.0
                        crudo = None

                if crudo is not None:
                    datos, pitch, fw, fh = crudo
                    frame_hash = self._fast_hash(datos)
                    self._ultimo_crudo[mon_zero] = (datos, pitch, fw, fh, ahora, frame_hash)
                    backend = "dxgi"
                elif not forzar_refresco and mon_zero in self._ultimo_crudo and (ahora - self._ultimo_crudo[mon_zero][4]) < 0.25:
                    datos, pitch, fw, fh, _, frame_hash = self._ultimo_crudo[mon_zero]
                    backend = "dxgi_cache"
                else:
                    datos, pitch, fw, fh = _WIN.gdi_bitblt_bgra(mon_l, mon_t, mon_w, mon_h)
                    frame_hash = self._fast_hash(datos)
                    self._ultimo_crudo[mon_zero] = (datos, pitch, fw, fh, ahora, frame_hash)
                    backend = "gdi"

        # Si el cliente preguntó si cambió y el hash coincide, respondemos al instante sin codificar imagen
        if si_cambio_desde and si_cambio_desde == frame_hash:
            lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            cx, cy = _WIN.cursor_pos()
            fg = _WIN.ventana_activa()
            return {
                "sin_cambios": True,
                "hash": frame_hash,
                "backend": backend,
                "latencia_ms": lat_ms,
                "monitor": mon_idx,
                "pantalla": [mon_w, mon_h],
                "cursor": [cx, cy],
                "ventana_activa": fg.get("titulo") or "",
            }

        # Caché de frame ya codificado en RAM: si el hash+parámetros coinciden, ~0.3 ms total
        enc_key = (frame_hash, mon_idx, crop_l, crop_t, crop_w, crop_h, max_lado, calidad, fmt)
        cached = self._ultimo_enc
        mime = "image/webp" if fmt == "webp" else "image/jpeg"
        if cached is not None and cached[0] == enc_key:
            encoded, (img_w, img_h), scale = cached[1], cached[2], cached[3]
            orig_w, orig_h = crop_w, crop_h
        else:
            # Construir imagen RGB directamente desde buffer BGRA/BGRX (sin copiar innecesariamente)
            img = Image.frombuffer("RGB", (fw, fh), datos, "raw", "BGRX", pitch, 1)
            if region is not None and backend != "gdi_region":
                rx0 = max(0, crop_l - mon_l)
                ry0 = max(0, crop_t - mon_t)
                img = img.crop((rx0, ry0, min(fw, rx0 + crop_w), min(fh, ry0 + crop_h)))

            orig_w, orig_h = img.size
            scale = 1.0
            lado_mayor = max(orig_w, orig_h)
            if lado_mayor > max_lado:
                scale = max_lado / float(lado_mayor)
                nw = max(1, int(round(orig_w * scale)))
                nh = max(1, int(round(orig_h * scale)))
                factor = min(orig_w // nw, orig_h // nh)
                if factor >= 2:
                    img = img.reduce(factor)
                if img.size != (nw, nh):
                    img = img.resize((nw, nh), Image.BILINEAR)
            img_w, img_h = img.size

            buf = io.BytesIO()
            if fmt == "webp":
                img.save(buf, format="WEBP", quality=calidad, method=0)
            else:
                img.save(buf, format="JPEG", quality=calidad, optimize=False, subsampling=2)
            encoded = buf.getvalue()
            self._ultimo_enc = (enc_key, encoded, (img_w, img_h), scale)

        # Guardar geometría exacta para que las acciones posteriores puedan usar espacio="imagen"
        self.ultima_geometria = {
            "origin": (crop_l, crop_t),
            "orig_size": (orig_w, orig_h),
            "img_size": (img_w, img_h),
            "scale": scale,
            "monitor": mon_idx,
            "ts": time.time(),
        }
        cx, cy = _WIN.cursor_pos()
        fg = _WIN.ventana_activa()
        lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "sin_cambios": False,
            "bytes": encoded,
            "mime": mime,
            "formato": fmt,
            "bytes_tamano": len(encoded),
            "hash": frame_hash,
            "backend": backend,
            "latencia_ms": lat_ms,
            "monitor": mon_idx,
            "origen_pantalla": [crop_l, crop_t],
            "pantalla": [orig_w, orig_h],
            "imagen_tamano": [img_w, img_h],
            "escala": round(scale, 6),
            "cursor": [cx, cy],
            "ventana_activa": fg.get("titulo") or "",
        }


MOTOR_PANTALLA = MotorPantallaRapida()


# ---------------------------------------------------------------------------
# Cola asíncrona de auditoría / borde de control (0 ms de I/O en hilo crítico)
# ---------------------------------------------------------------------------
class _AuditAsync:
    def __init__(self) -> None:
        self._q: queue.Queue[Callable[[], None]] = queue.Queue(maxsize=256)
        self._started = False
        self._lock = threading.Lock()
        self._last_borde_t = 0.0

    def _ensure(self) -> None:
        if self._started:
            return
        with self._lock:
            if self._started:
                return
            self._started = True

            def worker() -> None:
                while True:
                    fn = self._q.get()
                    try:
                        fn()
                    except Exception:
                        pass

            threading.Thread(target=worker, name="MuseEscritorioAudit", daemon=True).start()

    def enviar(self, fn: Callable[[], None]) -> None:
        self._ensure()
        try:
            self._q.put_nowait(fn)
        except queue.Full:
            pass

    def deberia_marcar_borde(self) -> bool:
        now = time.monotonic()
        if (now - self._last_borde_t) >= 0.45:
            self._last_borde_t = now
            return True
        return False


_AUDIT = _AuditAsync()


# ---------------------------------------------------------------------------
# Motor de acciones Win32 directo (<1-3 ms)
# ---------------------------------------------------------------------------
def _norm_abs(v: int, lo: int, size: int) -> int:
    n = -(-((v - lo) * 65536) // max(1, size))
    return max(0, min(65535, n))


def _mi(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> _INPUT:
    return _INPUT(type=INPUT_MOUSE, mi=_MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))


def _ki(vk: int, scan: int, flags: int) -> _INPUT:
    return _INPUT(type=INPUT_KEYBOARD, ki=_KEYBDINPUT(vk, scan, flags, 0, 0))


def _resolver_coords(x: Any, y: Any, espacio: str) -> tuple[int, int]:
    fx, fy = float(x), float(y)
    esp = str(espacio or "pantalla").strip().lower()
    vl, vt, vw, vh = _WIN.virtual_rect()
    if esp == "norm":
        g = MOTOR_PANTALLA.ultima_geometria
        if g and g.get("orig_size"):
            ox, oy = g["origin"]
            ow, oh = g["orig_size"]
            sx, sy = int(round(ox + fx * ow)), int(round(oy + fy * oh))
        else:
            sx, sy = int(round(vl + fx * vw)), int(round(vt + fy * vh))
    elif esp == "imagen":
        g = MOTOR_PANTALLA.ultima_geometria
        if g and g.get("scale"):
            ox, oy = g["origin"]
            s = float(g["scale"]) or 1.0
            sx, sy = int(round(ox + fx / s)), int(round(oy + fy / s))
        else:
            sx, sy = int(round(fx)), int(round(fy))
    else:
        sx, sy = int(round(fx)), int(round(fy))
    if not (vl <= sx < vl + vw and vt <= sy < vt + vh):
        raise ValueError(f"Coordenada ({sx},{sy}) fuera del escritorio virtual ({vl}..{vl + vw - 1}, {vt}..{vt + vh - 1}).")
    return sx, sy


def _mover_directo(sx: int, sy: int, dur_ms: int = 0, root: Path | None = None) -> None:
    vl, vt, vw, vh = _WIN.virtual_rect()
    cursor_ia_overlay.notificar_movimiento(sx, sy, origen="muse", instante=(dur_ms <= 0), root=root)
    if dur_ms <= 0:
        _WIN.send_inputs([_mi(MOUSEINPUT_MOVE_ABS, _norm_abs(sx, vl, vw), _norm_abs(sy, vt, vh))])
        if _WIN.cursor_pos() != (sx, sy):
            _WIN.u.SetCursorPos(sx, sy)
        return
    x0, y0 = _WIN.cursor_pos()
    steps = max(2, min(80, dur_ms // 10))
    delay = (dur_ms / 1000.0) / steps
    for i in range(1, steps + 1):
        t = i / steps
        e = t * t * (3.0 - 2.0 * t)
        px = sx if i == steps else round(x0 + (sx - x0) * e)
        py = sy if i == steps else round(y0 + (sy - y0) * e)
        cursor_ia_overlay.notificar_movimiento(px, py, origen="muse", instante=True, root=root)
        _WIN.send_inputs([_mi(MOUSEINPUT_MOVE_ABS, _norm_abs(px, vl, vw), _norm_abs(py, vt, vh))])
        time.sleep(delay)
    if _WIN.cursor_pos() != (sx, sy):
        _WIN.u.SetCursorPos(sx, sy)


def _resolver_ventana_fondo(spec: Any, sx: int, sy: int) -> int:
    if isinstance(spec, int) and spec > 0:
        return spec
    if isinstance(spec, str) and spec.strip():
        if spec.strip().isdigit():
            return int(spec.strip())
        matches = _WIN.listar_ventanas(filtro=spec.strip(), limite=1)
        if matches:
            return int(matches[0]["hwnd"])
        raise ValueError(f"No se encontró ventana visible que coincida con «{spec}».")
    hwnd = int(_WIN.u.WindowFromPoint(wintypes.POINT(sx, sy)) or 0)
    if not hwnd:
        raise ValueError("No hay ventana bajo esas coordenadas.")
    return hwnd


def _clic_segundo_plano(sx: int, sy: int, btn_key: str, doble: bool, ventana_spec: Any, root: Path | None) -> dict[str, Any]:
    """Envía clic por PostMessageW SIN mover el cursor real de Windows; mueve el cursor IA Pikachu."""
    top = _resolver_ventana_fondo(ventana_spec, sx, sy)
    h = top
    for _ in range(10):
        pt = wintypes.POINT(sx, sy)
        _WIN.u.ScreenToClient(h, ctypes.byref(pt))
        hijo = int(_WIN.u.ChildWindowFromPointEx(h, pt, 0x5) or 0)
        if not hijo or hijo == h:
            break
        h = hijo
    pt = wintypes.POINT(sx, sy)
    _WIN.u.ScreenToClient(h, ctypes.byref(pt))
    lp = ((int(pt.y) & 0xFFFF) << 16) | (int(pt.x) & 0xFFFF)
    _, _, wm_dn, wm_up, mk = _BTN_FLAGS[btn_key]
    cursor_ia_overlay.notificar_clic(sx, sy, boton=btn_key, doble=doble, origen="muse_fondo", root=root)
    if not _WIN.u.PostMessageW(h, WM_MOUSEMOVE, 0, lp):
        raise OSError("Windows rechazó el clic en segundo plano (posible ventana elevada/UAC).")
    _WIN.u.PostMessageW(h, wm_dn, mk, lp)
    _WIN.u.PostMessageW(h, wm_up, 0, lp)
    if doble:
        _WIN.u.PostMessageW(h, WM_LBUTTONDBLCLK if btn_key == "left" else wm_dn, mk, lp)
        _WIN.u.PostMessageW(h, wm_up, 0, lp)
    return {"ok": True, "segundo_plano": True, "cursor_windows_movido": False, "x": sx, "y": sy, "boton": btn_key, "doble": doble}


def _escribir_unicode_rapido(texto: str) -> int:
    if len(texto) > MAX_TEXTO_ESCRIBIR:
        raise ValueError(f"Texto demasiado largo ({len(texto)} > {MAX_TEXTO_ESCRIBIR}).")
    norm = texto.replace("\r\n", "\n")
    batch: list[_INPUT] = []
    enviados = 0

    def flush() -> None:
        if batch:
            _WIN.send_inputs(batch)
            batch.clear()

    for ch in norm:
        if ch == "\n":
            sc = int(_WIN.u.MapVirtualKeyW(0x0D, 0))
            batch.append(_ki(0x0D, sc, KEYEVENTF_SCANCODE))
            batch.append(_ki(0x0D, sc, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
        elif ch == "\t":
            sc = int(_WIN.u.MapVirtualKeyW(0x09, 0))
            batch.append(_ki(0x09, sc, KEYEVENTF_SCANCODE))
            batch.append(_ki(0x09, sc, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
        else:
            u16 = ch.encode("utf-16-le")
            for j in range(0, len(u16), 2):
                code = int.from_bytes(u16[j:j + 2], "little")
                batch.append(_ki(0, code, KEYEVENTF_UNICODE))
                batch.append(_ki(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        enviados += 1
        if len(batch) >= 120:
            flush()
    flush()
    return enviados


def _parse_vk(nombre: str) -> tuple[int, bool]:
    n = nombre.strip().lower()
    if n in _VK_NAMES:
        vk = _VK_NAMES[n]
        return vk, vk in _EXT_VKS
    if len(n) == 1:
        vks = int(_WIN.u.VkKeyScanW(n))
        if vks != -1:
            vk = vks & 0xFF
            return vk, vk in _EXT_VKS
    raise ValueError(f"Tecla no reconocida: {nombre!r}.")


def _pulsar_tecla(tecla_spec: str, repetir: int = 1) -> None:
    limpio = "+".join(p.strip().lower() for p in str(tecla_spec or "").split("+") if p.strip())
    if not limpio:
        raise ValueError("Falta «tecla».")
    if limpio in _BLOQUEADAS_ATAJOS:
        raise PermissionError(f"Atajo bloqueado por seguridad: {limpio}")
    partes = limpio.split("+")
    claves = [_parse_vk(p) for p in partes]
    rep = max(1, min(30, int(repetir or 1)))
    for _ in range(rep):
        ev: list[_INPUT] = []
        for vk, ext in claves:
            sc = int(_WIN.u.MapVirtualKeyW(vk, 0))
            fl = (KEYEVENTF_EXTENDEDKEY if ext else 0)
            ev.append(_ki(vk, sc, fl))
        for vk, ext in reversed(claves):
            sc = int(_WIN.u.MapVirtualKeyW(vk, 0))
            fl = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if ext else 0)
            ev.append(_ki(vk, sc, fl))
        _WIN.send_inputs(ev)


def _portapapeles_leer() -> str:
    _WIN.init()
    u, k = _WIN.u, _WIN.k
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        raise OSError("Portapapeles ocupado.")
    try:
        if not u.IsClipboardFormatAvailable(13):
            return ""
        h = u.GetClipboardData(13)
        if not h:
            return ""
        p = k.GlobalLock(h)
        if not p:
            return ""
        try:
            max_chars = min(k.GlobalSize(h) // 2, 20000)
            return ctypes.wstring_at(p, max_chars).split("\x00", 1)[0]
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def _portapapeles_escribir(texto: str) -> int:
    _WIN.init()
    u, k = _WIN.u, _WIN.k
    data = (str(texto) + "\x00").encode("utf-16-le")
    h = k.GlobalAlloc(0x0002, len(data))
    if not h:
        raise MemoryError("Sin memoria para portapapeles.")
    owned = True
    try:
        p = k.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k.GlobalUnlock(h)
        for _ in range(10):
            if u.OpenClipboard(None):
                break
            time.sleep(0.01)
        else:
            raise OSError("Portapapeles ocupado.")
        try:
            u.EmptyClipboard()
            if not u.SetClipboardData(13, h):
                raise OSError("Windows rechazó escribir en el portapapeles.")
            owned = False
        finally:
            u.CloseClipboard()
    finally:
        if owned:
            k.GlobalFree(h)
    return len(texto)


def ejecutar_una_accion(
    item: dict[str, Any],
    *,
    root: Path | None = None,
    verificar_bloqueo: Callable[[str, dict[str, Any]], str | None] | None = None,
) -> dict[str, Any]:
    """Ejecuta UNA acción de escritorio en proceso con latencia mínima (~0.5-3 ms)."""
    _WIN.init()
    acc = str(item.get("accion") or item.get("action") or "").strip().lower()
    if not acc:
        raise ValueError("Falta «accion» (mover, clic, doble_clic, clic_derecho, clic_medio, arrastrar, rueda, escribir, tecla, ventana_activar, ventanas, esperar, portapapeles_leer, portapapeles_escribir).")

    if verificar_bloqueo is not None:
        map_tool = {
            "mover": "raton_mover", "clic": "raton_clic", "doble_clic": "raton_clic",
            "clic_derecho": "raton_clic", "clic_medio": "raton_clic",
            "arrastrar": "raton_arrastrar", "rueda": "raton_rueda",
            "escribir": "teclado_escribir", "tecla": "teclado_tecla", "atajo": "teclado_tecla",
            "ventana_activar": "ventana_activar",
        }.get(acc, acc)
        bloq = verificar_bloqueo(map_tool, item)
        if bloq:
            raise PermissionError(f"Acción bloqueada: «{bloq}» está en Apps bloqueadas de Escritorio Local.")

    esp = str(item.get("espacio") or "pantalla")

    if acc == "mover":
        sx, sy = _resolver_coords(item.get("x"), item.get("y"), esp)
        dur = max(0, min(1500, int(item.get("duracion_ms") or 0)))
        _mover_directo(sx, sy, dur_ms=dur, root=root)
        return {"accion": acc, "ok": True, "x": sx, "y": sy}

    if acc in ("clic", "click", "doble_clic", "double_click", "clic_derecho", "right_click", "clic_medio", "middle_click"):
        btn_raw = str(item.get("boton") or item.get("button") or (
            "right" if "derech" in acc or "right" in acc else
            "middle" if "medio" in acc or "middle" in acc else "left"
        )).strip().lower()
        btn_key = _BOTONES_ALIAS.get(btn_raw)
        if not btn_key:
            raise ValueError("boton debe ser izq, der o medio.")
        doble = bool(item.get("doble") or ("doble" in acc) or ("double" in acc) or int(item.get("clics") or 1) >= 2)
        n_clics = max(1, min(3, int(item.get("clics") or (2 if doble else 1))))
        has_xy = item.get("x") is not None and item.get("y") is not None
        sx, sy = _resolver_coords(item["x"], item["y"], esp) if has_xy else _WIN.cursor_pos()

        if item.get("segundo_plano") is True:
            return {"accion": acc, **_clic_segundo_plano(sx, sy, btn_key, doble, item.get("ventana"), root)}

        vl, vt, vw, vh = _WIN.virtual_rect()
        dn, up, _, _, _ = _BTN_FLAGS[btn_key]
        cursor_ia_overlay.notificar_clic(sx, sy, boton=btn_key, doble=(n_clics >= 2), origen="muse", root=root)
        seq: list[_INPUT] = []
        if has_xy:
            seq.append(_mi(MOUSEINPUT_MOVE_ABS, _norm_abs(sx, vl, vw), _norm_abs(sy, vt, vh)))
        for _ in range(n_clics):
            seq.append(_mi(dn))
            seq.append(_mi(up))
        _WIN.send_inputs(seq)
        return {"accion": acc, "ok": True, "x": sx, "y": sy, "boton": btn_key, "clics": n_clics}

    if acc in ("arrastrar", "drag"):
        x1, y1 = _resolver_coords(item.get("x1"), item.get("y1"), esp)
        x2, y2 = _resolver_coords(item.get("x2"), item.get("y2"), esp)
        btn_key = _BOTONES_ALIAS.get(str(item.get("boton") or "left").strip().lower(), "left")
        dur = max(15, min(2000, int(item.get("duracion_ms") or 60)))
        dn, up, _, _, _ = _BTN_FLAGS[btn_key]
        cursor_ia_overlay.notificar_arrastre(x1, y1, x2, y2, boton=btn_key, origen="muse", root=root)
        _mover_directo(x1, y1, dur_ms=0, root=root)
        _WIN.send_inputs([_mi(dn)])
        try:
            _mover_directo(x2, y2, dur_ms=dur, root=root)
        finally:
            _WIN.send_inputs([_mi(up)])
        return {"accion": acc, "ok": True, "desde": [x1, y1], "hasta": [x2, y2], "boton": btn_key}

    if acc in ("rueda", "scroll"):
        cant = int(item.get("cantidad") if item.get("cantidad") is not None else (item.get("delta") or -3))
        if cant == 0 or not -100 <= cant <= 100:
            raise ValueError("cantidad debe estar entre -100 y 100 (distinto de 0).")
        horiz = bool(item.get("horizontal"))
        has_xy = item.get("x") is not None and item.get("y") is not None
        sx, sy = _resolver_coords(item["x"], item["y"], esp) if has_xy else _WIN.cursor_pos()
        cursor_ia_overlay.notificar_rueda(sx, sy, delta=cant, origen="muse", root=root)
        if item.get("segundo_plano") is True:
            top = _resolver_ventana_fondo(item.get("ventana"), sx, sy)
            delta = (WHEEL_DELTA * cant) & 0xFFFF
            lp = ((sy & 0xFFFF) << 16) | (sx & 0xFFFF)
            _WIN.u.PostMessageW(top, WM_MOUSEWHEEL, delta << 16, lp)
            return {"accion": acc, "ok": True, "segundo_plano": True, "x": sx, "y": sy, "cantidad": cant}
        if has_xy:
            _mover_directo(sx, sy, dur_ms=0, root=root)
        flag = MOUSEEVENTF_HWHEEL if horiz else MOUSEEVENTF_WHEEL
        unit = WHEEL_DELTA if cant > 0 else -WHEEL_DELTA
        _WIN.send_inputs([_mi(flag, data=unit) for _ in range(abs(cant))])
        return {"accion": acc, "ok": True, "x": sx, "y": sy, "cantidad": cant, "horizontal": horiz}

    if acc in ("escribir", "type"):
        texto = str(item.get("texto") or item.get("text") or "")
        if not texto:
            raise ValueError("Falta «texto».")
        n = _escribir_unicode_rapido(texto)
        if item.get("enter") is True:
            _pulsar_tecla("enter", 1)
        return {"accion": acc, "ok": True, "caracteres": n, "enter": item.get("enter") is True}

    if acc in ("tecla", "atajo", "key", "hotkey"):
        tecla = str(item.get("tecla") or item.get("key") or item.get("atajo") or "")
        rep = int(item.get("repetir") or 1)
        _pulsar_tecla(tecla, rep)
        return {"accion": acc, "ok": True, "tecla": tecla, "repetir": rep}

    if acc == "ventana_activar":
        hwnd = int(item.get("hwnd") or 0)
        titulo = str(item.get("titulo") or item.get("ventana") or "").strip()
        if not hwnd:
            if not titulo:
                raise ValueError("Indica «titulo» o «hwnd».")
            v = _WIN.listar_ventanas(filtro=titulo, limite=1)
            if not v:
                raise ValueError(f"No se encontró ventana «{titulo}».")
            hwnd = int(v[0]["hwnd"])
            titulo = v[0]["titulo"]
        if _WIN.u.IsIconic(hwnd):
            _WIN.u.ShowWindow(hwnd, 9)  # SW_RESTORE
        _WIN.u.SetForegroundWindow(hwnd)
        return {"accion": acc, "ok": True, "hwnd": hwnd, "titulo": titulo}

    if acc == "ventanas":
        filtro = str(item.get("filtro") or "")
        lim = int(item.get("limite") or 30)
        return {"accion": acc, "ok": True, "ventanas": _WIN.listar_ventanas(filtro=filtro, limite=lim)}

    if acc in ("esperar", "wait", "sleep"):
        raw_ms = item.get("ms") if item.get("ms") is not None else item.get("duracion_ms")
        ms = max(0, min(3000, int(50 if raw_ms is None else raw_ms)))
        if ms > 0:
            time.sleep(ms / 1000.0)
        return {"accion": acc, "ok": True, "ms": ms}

    if acc == "portapapeles_leer":
        return {"accion": acc, "ok": True, "texto": _portapapeles_leer()}

    if acc == "portapapeles_escribir":
        texto = str(item.get("texto") or "")
        n = _portapapeles_escribir(texto)
        return {"accion": acc, "ok": True, "caracteres": n}

    raise ValueError(f"Acción no soportada: {acc!r}.")


def ejecutar_peticion_escritorio(
    data: dict[str, Any],
    *,
    root: Path,
    verificar_bloqueo: Callable[[str, dict[str, Any]], str | None] | None = None,
    marcar_borde_fn: Callable[[float, str, int | None], None] | None = None,
) -> dict[str, Any]:
    """Ejecuta 1 acción o un lote `acciones: [...]` con opción `capturar_despues: true` en un solo viaje HTTP."""
    t0 = time.perf_counter()
    if not isinstance(data, dict):
        raise ValueError("Se esperaba un objeto JSON.")

    acciones = data.get("acciones")
    if isinstance(acciones, list):
        if not acciones or len(acciones) > MAX_BATCH_ACCIONES:
            raise ValueError(f"«acciones» debe tener entre 1 y {MAX_BATCH_ACCIONES} pasos.")
        pasos = [a for a in acciones if isinstance(a, dict)]
        if len(pasos) != len(acciones):
            raise ValueError("Cada elemento de «acciones» debe ser un objeto JSON.")
    else:
        pasos = [data]

    # Marcar borde amarillo en segundo plano (sin bloquear ni 1 ms la acción)
    if marcar_borde_fn is not None and _AUDIT.deberia_marcar_borde():
        primera = str(pasos[0].get("accion") or "muse_escritorio")[:40]
        _AUDIT.enviar(lambda: marcar_borde_fn(20.0, f"muse:{primera}", None))

    resultados = []
    for paso in pasos:
        resultados.append(ejecutar_una_accion(paso, root=root, verificar_bloqueo=verificar_bloqueo))

    salida: dict[str, Any] = {
        "ok": True,
        "resultados": resultados if isinstance(acciones, list) else resultados[0],
        "pasos": len(resultados),
    }

    if data.get("capturar_despues") is True:
        raw_esp = data.get("espera_ms")
        espera_ms = max(0, min(2000, int(35 if raw_esp is None else raw_esp)))
        if espera_ms > 0:
            time.sleep(espera_ms / 1000.0)
        cap = MOTOR_PANTALLA.capturar(
            monitor=int(data.get("monitor") or 1),
            max_lado=int(data.get("max_lado") or 1280),
            calidad=int(data.get("calidad") or 70),
            formato=str(data.get("formato") or "jpeg"),
            forzar_refresco=True,
        )
        raw = cap.pop("bytes", b"")
        b64 = base64.b64encode(raw).decode("ascii") if raw else ""
        cap["imagen_base64"] = b64
        if b64:
            cap["data_url"] = f"data:{cap.get('mime', 'image/jpeg')};base64,{b64}"
        salida["captura"] = cap

    salida["latencia_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    return salida


def estado_escritorio_rapido(root: Path, escritorio_estado_base: dict[str, Any]) -> dict[str, Any]:
    """Estado ultrarrápido de Escritorio Local + monitores + ventana activa + Cursor IA."""
    t0 = time.perf_counter()
    _WIN.init()
    cx, cy = _WIN.cursor_pos()
    return {
        **escritorio_estado_base,
        "monitores": _WIN.monitors(),
        "ventana_activa": _WIN.ventana_activa(),
        "cursor_windows": [cx, cy],
        "cursor_ia": cursor_ia_overlay.estado_servicio(root),
        "ultima_geometria": MOTOR_PANTALLA.ultima_geometria or None,
        "latencia_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def encolar_auditoria(fn: Callable[[], None]) -> None:
    """Ejecuta registro en bitácora / envivo en segundo plano para no añadir latencia ms."""
    _AUDIT.enviar(fn)
