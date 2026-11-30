"""Segundo cursor animado propio de Matick Studio LM (Cursor IA Pikachu).

Muestra un cursor flotante independiente del puntero predeterminado de Windows cada vez que
una IA dentro de Matick mueve el ratón, hace clic/arrastre/rueda o entra en «Escritorio Local».
Carga automáticamente los cursores (.ani/.cur) desde ``cursores/personalizados`` (por defecto
``Normal_Pikachu.ani``), anima sus cuadros con transparencia alfa real por píxel, no roba foco,
es transparente a los clics, queda excluido de las capturas de pantalla (WDA_EXCLUDEFROMCAPTURE)
y se desvanece suavemente cuando pasan más de 5 segundos sin uso.

Sin dependencias externas: solo biblioteca estándar + Win32 (ctypes).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import select
import socket
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Configuración y rutas
# ---------------------------------------------------------------------------
IDLE_SECONDS = 5.0
FADE_IN_SECONDS = 0.14
FADE_OUT_SECONDS = 0.75
CLICK_FX_SECONDS = 0.30
AUTOSHUTDOWN_ORPHAN_SECONDS = 900.0  # 15 min si no tiene parent_pid
HOT_RELOAD_CHECK_SECONDS = 2.5

_STATE_FILE_REL = Path("datos") / "temporales" / "cursor-ia-overlay.json"
_CURSOR_DIR_REL = Path("cursores") / "personalizados"
_MUTEX_NAME = "Local\\MatickStudioLM_CursorIAOverlay_v1"

_CLIENT_LOCK = threading.Lock()
_CACHED_ENDPOINT: tuple[int, int, float] | None = None  # (pid, port, checked_at)
_LAST_SPAWN_TRY = 0.0
_UDP_SOCK: socket.socket | None = None


def detectar_raiz(inicio: Path | None = None) -> Path:
    """Encuentra la raíz portable de Matick Studio LM."""
    env_root = os.environ.get("MATICK_ROOT", "").strip()
    if env_root:
        p = Path(env_root)
        if p.is_dir():
            return p.resolve()
    base = (inicio or Path(__file__).resolve()).resolve()
    for cand in (base, *base.parents):
        if (cand / "App" / "cloud" / "matick_cloud").is_dir() or (cand / "cursores" / "personalizados").is_dir():
            return cand
    return Path(r"C:\IA\Matick Studio LM")


def _state_path(root: Path | None = None) -> Path:
    return detectar_raiz(root) / _STATE_FILE_REL


def _cursor_dir(root: Path | None = None) -> Path:
    return detectar_raiz(root) / _CURSOR_DIR_REL


def buscar_cursor_personalizado(root: Path | None = None) -> Path | None:
    """Elige el cursor .ani/.cur desde ``cursores/personalizados`` (prioridad Normal_Pikachu.ani)."""
    carpeta = _cursor_dir(root)
    if not carpeta.is_dir():
        return None
    preferidos = (
        carpeta / "Normal_Pikachu.ani",
        carpeta / "Normal_Pikachu_48.ani",
    )
    for pref in preferidos:
        if pref.is_file():
            return pref
    candidatos = [
        p for p in carpeta.iterdir()
        if p.is_file() and p.suffix.lower() in (".ani", ".cur")
    ]
    if not candidatos:
        return None
    # Primero .ani más reciente, luego .cur más reciente
    candidatos.sort(key=lambda p: (0 if p.suffix.lower() == ".ani" else 1, -p.stat().st_mtime))
    return candidatos[0]


def _pid_vivo(pid: int) -> bool:
    if os.name != "nt" or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        k32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        SYNCHRONIZE = 0x00100000
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
        if not h:
            return False
        try:
            WAIT_TIMEOUT = 0x00000102
            res = k32.WaitForSingleObject(h, 0)
            return res == WAIT_TIMEOUT
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def _leer_endpoint(root: Path | None = None) -> tuple[int, int] | None:
    sp = _state_path(root)
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
        pid = int(data.get("pid") or 0)
        port = int(data.get("port") or 0)
        if pid > 0 and 1 <= port <= 65535 and _pid_vivo(pid):
            return pid, port
    except (OSError, ValueError, TypeError):
        pass
    return None


def _python_ejecutable(root: Path) -> Path:
    for cand in (
        root / "runtime" / "python" / "3.15.2" / "pythonw.exe",
        root / "runtime" / "python" / "3.15.2" / "python.exe",
    ):
        if cand.is_file():
            return cand
    exe = Path(sys.executable)
    pw = exe.with_name("pythonw.exe")
    return pw if pw.is_file() else exe


def iniciar_servicio(
    parent_pid: int | None = None,
    root: Path | None = None,
    *,
    esperar_seg: float = 0.0,
    idle_seconds: float | None = None,
    allow_capture: bool = False,
) -> bool:
    """Asegura que el demonio overlay del segundo cursor esté corriendo en segundo plano."""
    global _CACHED_ENDPOINT, _LAST_SPAWN_TRY
    if os.name != "nt" or os.environ.get("MATICK_CURSOR_OVERLAY", "1").strip() == "0":
        return False
    raiz = detectar_raiz(root)
    with _CLIENT_LOCK:
        ep = _leer_endpoint(raiz)
        if ep is not None:
            _CACHED_ENDPOINT = (ep[0], ep[1], time.monotonic())
            return True
        ahora = time.monotonic()
        if esperar_seg <= 0 and (ahora - _LAST_SPAWN_TRY) < 1.5:
            return False
        _LAST_SPAWN_TRY = ahora
        py = _python_ejecutable(raiz)
        script = Path(__file__).resolve()
        cmd = [str(py), "-X", "utf8", str(script), "--daemon", "--root", str(raiz)]
        if parent_pid and parent_pid > 0:
            cmd.extend(["--parent-pid", str(int(parent_pid))])
        if idle_seconds is not None:
            cmd.extend(["--idle", str(float(idle_seconds))])
        if allow_capture:
            cmd.append("--allow-capture")
        env = dict(os.environ)
        env["MATICK_ROOT"] = str(raiz)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        try:
            subprocess.Popen(
                cmd,
                cwd=str(raiz),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
        except OSError:
            return False

    if esperar_seg > 0:
        limite = time.monotonic() + esperar_seg
        while time.monotonic() < limite:
            ep = _leer_endpoint(raiz)
            if ep is not None:
                with _CLIENT_LOCK:
                    _CACHED_ENDPOINT = (ep[0], ep[1], time.monotonic())
                return True
            time.sleep(0.03)
        return False
    return True


def _get_udp_sock() -> socket.socket:
    global _UDP_SOCK
    if _UDP_SOCK is None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        _UDP_SOCK = s
    return _UDP_SOCK


def _enviar_evento(payload: dict[str, Any], *, root: Path | None = None, auto_iniciar: bool = True) -> bool:
    """Envía un datagrama UDP (<0.1 ms, no bloqueante) al overlay del cursor IA."""
    global _CACHED_ENDPOINT
    if os.name != "nt" or os.environ.get("MATICK_CURSOR_OVERLAY", "1").strip() == "0":
        return False
    raiz = detectar_raiz(root)
    ahora = time.monotonic()
    port = 0
    with _CLIENT_LOCK:
        if _CACHED_ENDPOINT is not None:
            pid, p_cached, checked_at = _CACHED_ENDPOINT
            if (ahora - checked_at) < 2.0 or _pid_vivo(pid):
                port = p_cached
                _CACHED_ENDPOINT = (pid, p_cached, ahora)
            else:
                _CACHED_ENDPOINT = None
        if port == 0:
            ep = _leer_endpoint(raiz)
            if ep is not None:
                _CACHED_ENDPOINT = (ep[0], ep[1], ahora)
                port = ep[1]

    if port == 0:
        if not auto_iniciar:
            return False
        # Arranque breve para no perder el primer movimiento/clic
        if not iniciar_servicio(root=raiz, esperar_seg=0.45):
            return False
        ep = _leer_endpoint(raiz)
        if ep is None:
            return False
        with _CLIENT_LOCK:
            _CACHED_ENDPOINT = (ep[0], ep[1], time.monotonic())
        port = ep[1]

    try:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        _get_udp_sock().sendto(raw, ("127.0.0.1", port))
        return True
    except OSError:
        with _CLIENT_LOCK:
            _CACHED_ENDPOINT = None
        return False


def notificar_movimiento(
    x: int | float,
    y: int | float,
    *,
    origen: str = "",
    instante: bool = False,
    root: Path | None = None,
) -> bool:
    return _enviar_evento(
        {"op": "move", "x": int(round(x)), "y": int(round(y)), "instant": bool(instante), "src": str(origen)[:48]},
        root=root,
    )


def notificar_clic(
    x: int | float,
    y: int | float,
    *,
    boton: str = "left",
    doble: bool = False,
    origen: str = "",
    root: Path | None = None,
) -> bool:
    return _enviar_evento(
        {
            "op": "click",
            "x": int(round(x)),
            "y": int(round(y)),
            "btn": str(boton or "left")[:16],
            "dbl": bool(doble),
            "src": str(origen)[:48],
        },
        root=root,
    )


def notificar_arrastre(
    x1: int | float,
    y1: int | float,
    x2: int | float,
    y2: int | float,
    *,
    boton: str = "left",
    origen: str = "",
    root: Path | None = None,
) -> bool:
    return _enviar_evento(
        {
            "op": "drag",
            "x1": int(round(x1)),
            "y1": int(round(y1)),
            "x2": int(round(x2)),
            "y2": int(round(y2)),
            "btn": str(boton or "left")[:16],
            "src": str(origen)[:48],
        },
        root=root,
    )


def notificar_rueda(
    x: int | float,
    y: int | float,
    *,
    delta: int = 0,
    origen: str = "",
    root: Path | None = None,
) -> bool:
    return _enviar_evento(
        {"op": "wheel", "x": int(round(x)), "y": int(round(y)), "delta": int(delta), "src": str(origen)[:48]},
        root=root,
    )


def notificar_escritorio_local(
    *,
    activo: bool = True,
    monitor: int | None = None,
    origen: str = "",
    root: Path | None = None,
) -> bool:
    if not activo:
        return ocultar(inmediato=False, root=root)
    payload: dict[str, Any] = {"op": "desktop", "src": str(origen)[:48]}
    if isinstance(monitor, int) and monitor >= 0:
        payload["mon"] = monitor
    return _enviar_evento(payload, root=root)


def ocultar(*, inmediato: bool = False, root: Path | None = None) -> bool:
    return _enviar_evento({"op": "hide", "instant": bool(inmediato)}, root=root, auto_iniciar=False)


def cerrar_servicio(root: Path | None = None) -> None:
    global _CACHED_ENDPOINT
    _enviar_evento({"op": "shutdown"}, root=root, auto_iniciar=False)
    with _CLIENT_LOCK:
        _CACHED_ENDPOINT = None


def estado_servicio(root: Path | None = None) -> dict[str, Any]:
    raiz = detectar_raiz(root)
    ep = _leer_endpoint(raiz)
    cur = buscar_cursor_personalizado(raiz)
    return {
        "activo": ep is not None,
        "pid": ep[0] if ep else None,
        "port": ep[1] if ep else None,
        "cursor_archivo": str(cur) if cur else None,
        "carpeta": str(_cursor_dir(raiz)),
        "desvanecer_segundos": IDLE_SECONDS,
    }


# ---------------------------------------------------------------------------
# Decodificador puro de .ani / .cur -> frames BGRA premultiplicados
# ---------------------------------------------------------------------------
class _FrameCursor:
    __slots__ = ("w", "h", "hx", "hy", "premul_bgra")

    def __init__(self, w: int, h: int, hx: int, hy: int, premul_bgra: bytearray):
        self.w = w
        self.h = h
        self.hx = hx
        self.hy = hy
        self.premul_bgra = premul_bgra


def _scale_premul_bgra(src: bytearray, sw: int, sh: int, dw: int, dh: int) -> bytearray:
    """Escalado bilineal suave en BGRA premultiplicado."""
    if sw == dw and sh == dh:
        return bytearray(src)
    dst = bytearray(dw * dh * 4)
    xr = (sw - 1) / max(1, dw - 1) if dw > 1 else 0.0
    yr = (sh - 1) / max(1, dh - 1) if dh > 1 else 0.0
    for y in range(dh):
        sy = y * yr
        y0 = int(sy)
        y1 = min(sh - 1, y0 + 1)
        fy = sy - y0
        iy = 1.0 - fy
        row0 = y0 * sw * 4
        row1 = y1 * sw * 4
        drow = y * dw * 4
        for x in range(dw):
            sx = x * xr
            x0 = int(sx)
            x1 = min(sw - 1, x0 + 1)
            fx = sx - x0
            ix = 1.0 - fx
            w00, w10, w01, w11 = ix * iy, fx * iy, ix * fy, fx * fy
            i00 = row0 + x0 * 4
            i10 = row0 + x1 * 4
            i01 = row1 + x0 * 4
            i11 = row1 + x1 * 4
            di = drow + x * 4
            for c in range(4):
                v = src[i00 + c] * w00 + src[i10 + c] * w10 + src[i01 + c] * w01 + src[i11 + c] * w11
                iv = int(v + 0.5)
                dst[di + c] = 255 if iv > 255 else (0 if iv < 0 else iv)
    return dst


def _decode_cur_blob(blob: bytes, target_size: int = 48) -> _FrameCursor | None:
    if len(blob) < 22:
        return None
    _res, typ, count = struct.unpack_from("<HHH", blob, 0)
    if typ not in (1, 2) or count <= 0:
        return None
    entries: list[tuple[int, int, int, int, int, int]] = []
    for i in range(count):
        off_dir = 6 + i * 16
        if off_dir + 16 > len(blob):
            break
        w, h, _cc, _rsv, hx, hy, sz, off = struct.unpack_from("<BBBBHHII", blob, off_dir)
        w = 256 if w == 0 else w
        h = 256 if h == 0 else h
        if typ == 1:
            hx, hy = 0, 0
        if off + 40 <= len(blob):
            entries.append((w, h, hx, hy, sz, off))
    if not entries:
        return None

    # Elegir la resolución más cercana al tamaño deseado (prefiriendo 32bpp y >= target_size)
    def score(e: tuple[int, int, int, int, int, int]) -> tuple[int, int, int]:
        w, h, _hx, _hy, _sz, off = e
        bpp = struct.unpack_from("<H", blob, off + 14)[0] if off + 16 <= len(blob) else 0
        is_png = blob[off:off + 4] == b"\x89PNG"
        return (1 if is_png else 0, 0 if bpp == 32 else 1, abs(w - target_size) + (0 if w >= target_size else 10))

    entries.sort(key=score)
    w, h, hx, hy, _sz, off = entries[0]
    if blob[off:off + 4] == b"\x89PNG":
        # Fallback con PIL si algún cursor personalizado del usuario viniera en PNG incrustado
        try:
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(blob[off:])).convert("RGBA")
            w, h = im.size
            raw = im.tobytes()
            premul = bytearray(w * h * 4)
            for i in range(w * h):
                r, g, b, a = raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2], raw[i * 4 + 3]
                premul[i * 4] = (b * a + 127) // 255
                premul[i * 4 + 1] = (g * a + 127) // 255
                premul[i * 4 + 2] = (r * a + 127) // 255
                premul[i * 4 + 3] = a
            if w != target_size or h != target_size:
                premul = _scale_premul_bgra(premul, w, h, target_size, target_size)
                hx = int(round(hx * target_size / max(1, w)))
                hy = int(round(hy * target_size / max(1, h)))
                w, h = target_size, target_size
            return _FrameCursor(w, h, hx, hy, premul)
        except Exception:
            return None

    bih_sz, bw, bh, _planes, bpp, comp, _img_sz, _xp, _yp, clr_used, _clr_imp = struct.unpack_from("<IiiHHIIiiII", blob, off)
    if comp != 0 or bw <= 0 or bh == 0:
        return None
    real_w = bw
    real_h = abs(bh) // 2 if abs(bh) >= h * 2 else abs(bh)
    top_down = bh < 0
    pal_cnt = clr_used if clr_used else ((1 << bpp) if bpp <= 8 else 0)
    pal_off = off + bih_sz
    pal = []
    if pal_cnt:
        for i in range(pal_cnt):
            b, g, r, _ = struct.unpack_from("<BBBB", blob, pal_off + i * 4)
            pal.append((b, g, r))
    xor_off = pal_off + pal_cnt * 4
    xor_stride = ((real_w * bpp + 31) // 32) * 4
    and_off = xor_off + xor_stride * real_h
    and_stride = ((real_w + 31) // 32) * 4

    premul = bytearray(real_w * real_h * 4)
    has_alpha = False
    if bpp == 32:
        for y in range(real_h):
            src_y = y if top_down else (real_h - 1 - y)
            srow = xor_off + src_y * xor_stride
            for x in range(real_w):
                if blob[srow + x * 4 + 3] != 0:
                    has_alpha = True
                    break
            if has_alpha:
                break

    for y in range(real_h):
        src_y = y if top_down else (real_h - 1 - y)
        srow = xor_off + src_y * xor_stride
        arow = and_off + src_y * and_stride
        drow = y * real_w * 4
        for x in range(real_w):
            and_bit = 0
            if arow + (x // 8) < len(blob):
                and_bit = (blob[arow + (x // 8)] >> (7 - (x % 8))) & 1
            if bpp == 32:
                b = blob[srow + x * 4]
                g = blob[srow + x * 4 + 1]
                r = blob[srow + x * 4 + 2]
                a = blob[srow + x * 4 + 3] if has_alpha else (0 if and_bit else 255)
            elif bpp == 24:
                b = blob[srow + x * 3]
                g = blob[srow + x * 3 + 1]
                r = blob[srow + x * 3 + 2]
                a = 0 if and_bit else 255
            elif bpp == 8:
                idx = blob[srow + x]
                b, g, r = pal[idx] if idx < len(pal) else (0, 0, 0)
                a = 0 if and_bit else 255
            elif bpp == 4:
                byte_v = blob[srow + (x // 2)]
                idx = (byte_v >> 4) if (x % 2 == 0) else (byte_v & 0x0F)
                b, g, r = pal[idx] if idx < len(pal) else (0, 0, 0)
                a = 0 if and_bit else 255
            elif bpp == 1:
                idx = (blob[srow + (x // 8)] >> (7 - (x % 8))) & 1
                b, g, r = pal[idx] if idx < len(pal) else (0, 0, 0)
                a = 0 if and_bit else 255
            else:
                continue
            di = drow + x * 4
            if a == 0:
                premul[di] = premul[di + 1] = premul[di + 2] = premul[di + 3] = 0
            elif a == 255:
                premul[di], premul[di + 1], premul[di + 2], premul[di + 3] = b, g, r, 255
            else:
                premul[di] = (b * a + 127) // 255
                premul[di + 1] = (g * a + 127) // 255
                premul[di + 2] = (r * a + 127) // 255
                premul[di + 3] = a

    if real_w != target_size or real_h != target_size:
        premul = _scale_premul_bgra(premul, real_w, real_h, target_size, target_size)
        hx = int(round(hx * target_size / max(1, real_w)))
        hy = int(round(hy * target_size / max(1, real_h)))
        real_w, real_h = target_size, target_size
    return _FrameCursor(real_w, real_h, hx, hy, premul)


def _fallback_cursor_frame(size: int = 48) -> _FrameCursor:
    """Cursor dorado Pikachu de respaldo en memoria si faltara el .ani."""
    buf = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            # Flecha diagonal sencilla dorada con borde oscuro
            if x + y < int(size * 0.85) and abs(x - y) < max(2, int((x + y) * 0.28)):
                di = (y * size + x) * 4
                edge = abs(x - y) >= max(1, int((x + y) * 0.28) - 2)
                b, g, r, a = (15, 25, 45, 255) if edge else (20, 220, 255, 255)
                buf[di], buf[di + 1], buf[di + 2], buf[di + 3] = b, g, r, a
    return _FrameCursor(size, size, 0, 0, buf)


def cargar_animacion_cursor(ruta: Path | None, target_size: int = 48) -> tuple[list[_FrameCursor], list[int], list[float]]:
    """Devuelve (frames, secuencia, duraciones_seg)."""
    if ruta is None or not ruta.is_file():
        return [_fallback_cursor_frame(target_size)], [0], [0.1]
    data = ruta.read_bytes()
    if ruta.suffix.lower() == ".cur" or data[:4] != b"RIFF":
        f = _decode_cur_blob(data, target_size)
        if f is None:
            return [_fallback_cursor_frame(target_size)], [0], [0.1]
        return [f], [0], [0.1]

    if len(data) < 12 or data[8:12] != b"ACON":
        return [_fallback_cursor_frame(target_size)], [0], [0.1]

    disp_rate = 6
    rates: list[int] | None = None
    seq: list[int] | None = None
    blobs: list[bytes] = []

    def walk(buf: bytes, start: int, end: int) -> None:
        nonlocal disp_rate, rates, seq
        p = start
        while p + 8 <= end:
            cid, csz = struct.unpack_from("<4sI", buf, p)
            cd = buf[p + 8:p + 8 + csz]
            if cid == b"LIST" and len(cd) >= 4:
                walk(cd, 4, len(cd))
            elif cid == b"anih" and len(cd) >= 36:
                vals = struct.unpack_from("<9I", cd, 0)
                disp_rate = max(1, vals[7])
            elif cid == b"rate" and csz >= 4:
                rates = list(struct.unpack(f"<{csz // 4}I", cd[: (csz // 4) * 4]))
            elif cid == b"seq " and csz >= 4:
                seq = list(struct.unpack(f"<{csz // 4}I", cd[: (csz // 4) * 4]))
            elif cid == b"icon":
                blobs.append(cd)
            p += 8 + csz + (csz % 2)

    walk(data, 12, len(data))
    frames = [f for b in blobs if (f := _decode_cur_blob(b, target_size)) is not None]
    if not frames:
        return [_fallback_cursor_frame(target_size)], [0], [0.1]
    if not seq:
        seq = list(range(len(frames)))
    else:
        seq = [i % len(frames) for i in seq]
    if rates and len(rates) >= len(seq):
        durs = [max(1, r) / 60.0 for r in rates[: len(seq)]]
    else:
        durs = [disp_rate / 60.0] * len(seq)
    return frames, seq, durs


# ---------------------------------------------------------------------------
# Demonio Win32: Ventana en capas con alfa por píxel (UpdateLayeredWindow)
# ---------------------------------------------------------------------------
if os.name == "nt":
    _WNDPROCTYPE = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROCTYPE),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class _SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    class _BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_byte),
            ("BlendFlags", ctypes.c_byte),
            ("SourceConstantAlpha", ctypes.c_ubyte),
            ("AlphaFormat", ctypes.c_byte),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]


def _dibujar_onda_clic(
    buf: bytearray,
    canvas: int,
    cx: int,
    cy: int,
    progreso: float,
    color_bgr: tuple[int, int, int],
    doble: bool = False,
) -> None:
    """Superpone un anillo eléctrico suave (BGRA premultiplicado) alrededor de la punta."""
    progreso = max(0.0, min(1.0, progreso))
    anillos = [(progreso, 1.0)]
    if doble and progreso > 0.22:
        anillos.append((min(1.0, (progreso - 0.22) / 0.78), 0.85))
    cb, cg, cr = color_bgr
    for p, mult in anillos:
        radio = 4.0 + 24.0 * (1.0 - (1.0 - p) ** 2.2)
        grosor = 2.6 - 1.1 * p
        intensidad = (1.0 - p) ** 1.35 * 0.88 * mult
        if intensidad <= 0.02:
            continue
        rmin = max(0, int(radio - grosor - 2))
        rmax = min(canvas, int(radio + grosor + 2))
        y0 = max(0, cy - rmax)
        y1 = min(canvas - 1, cy + rmax)
        x0 = max(0, cx - rmax)
        x1 = min(canvas - 1, cx + rmax)
        for y in range(y0, y1 + 1):
            dy = y - cy
            dy2 = dy * dy
            row = y * canvas * 4
            for x in range(x0, x1 + 1):
                dx = x - cx
                d = math.sqrt(dx * dx + dy2)
                if d < rmin or d > rmax:
                    continue
                dist_ring = abs(d - radio)
                if dist_ring > grosor + 1.0:
                    continue
                a_f = max(0.0, 1.0 - dist_ring / (grosor + 1.0)) * intensidad
                sa = int(a_f * 255.0 + 0.5)
                if sa <= 0:
                    continue
                # Source-over premultiplicado: out = src + dst * (1 - sa)
                di = row + x * 4
                inv = 255 - sa
                sb = (cb * sa + 127) // 255
                sg = (cg * sa + 127) // 255
                sr = (cr * sa + 127) // 255
                buf[di] = min(255, sb + (buf[di] * inv + 127) // 255)
                buf[di + 1] = min(255, sg + (buf[di + 1] * inv + 127) // 255)
                buf[di + 2] = min(255, sr + (buf[di + 2] * inv + 127) // 255)
                buf[di + 3] = min(255, sa + (buf[di + 3] * inv + 127) // 255)


class _OverlayDaemon:
    def __init__(self, root: Path, parent_pid: int | None, idle_seconds: float, allow_capture: bool):
        self.root = root
        self.parent_pid = parent_pid
        self.idle_seconds = max(0.5, float(idle_seconds))
        self.allow_capture = allow_capture
        self.state_file = _state_path(root)
        self.parar_file = root / "MCP" / "servers" / "cursor-mcp" / "cursor-mcp" / "PARAR"

        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.g = ctypes.WinDLL("gdi32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._setup_winapi()

        # DPI-aware para coordenadas exactas
        try:
            self.u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                self.u.SetProcessDPIAware()
            except Exception:
                pass

        dpi = 96
        try:
            dpi = int(self.u.GetDpiForSystem())
        except Exception:
            pass
        self.cursor_size = 64 if dpi >= 144 else 48
        self.anchor = 32
        self.canvas = self.cursor_size + self.anchor * 2  # 112 (48px) o 128 (64px)

        self.cursor_path: Path | None = None
        self.cursor_mtime: float = 0.0
        self.frames: list[_FrameCursor] = []
        self.seq: list[int] = [0]
        self.durs: list[float] = [0.1]
        self.base_buffers: list[bytearray] = []
        self._cargar_cursor(forzar=True)

        # Estado visual independiente del mouse de Windows
        self.visible = False
        self.active = False
        self.opacity = 0.0
        self.cur_x = 0.0
        self.cur_y = 0.0
        self.start_x = 0.0
        self.start_y = 0.0
        self.target_x = 0.0
        self.target_y = 0.0
        self.move_start_t = 0.0
        self.move_dur = 0.0
        self.has_pos = False
        self.last_activity = 0.0
        self.last_any_udp = time.monotonic()
        self.force_hide_t: float | None = None
        self.parar_seen = False

        # Animación del .ani y ondas de clic
        self.step_idx = 0
        self.next_step_t = time.monotonic() + self.durs[0]
        self.click_fx_t = 0.0
        self.click_fx_color = (60, 225, 255)  # BGR dorado Pikachu
        self.click_fx_dbl = False

        self.hwnd: int = 0
        self.mem_dc: int = 0
        self.hbmp: int = 0
        self.old_bmp: int = 0
        self.dib_bits = ctypes.c_void_p()
        self._wndproc_ref = _WNDPROCTYPE(self._wndproc)
        self._last_uploaded_key: tuple[int, bool] | None = None
        self._last_pos_alpha: tuple[int, int, int] | None = None
        self._last_render_t: float = time.monotonic()

    def _setup_winapi(self) -> None:
        u, g, k = self.u, self.g, self.k
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u.RegisterClassExW.restype = wintypes.ATOM
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        u.PeekMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(_SIZE),
            wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
            ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
        ]
        u.UpdateLayeredWindow.restype = wintypes.BOOL
        u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.SetWindowDisplayAffinity.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        g.CreateDIBSection.restype = wintypes.HBITMAP
        g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        g.SelectObject.restype = wintypes.HGDIOBJ
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        k.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]

    def _wndproc(self, hwnd, msg, wparam, lparam):
        return self.u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _cargar_cursor(self, forzar: bool = False) -> None:
        cand = buscar_cursor_personalizado(self.root)
        mtime = 0.0
        if cand is not None:
            try:
                mtime = cand.stat().st_mtime
            except OSError:
                cand = None
        if not forzar and cand == self.cursor_path and mtime == self.cursor_mtime:
            return
        self.cursor_path = cand
        self.cursor_mtime = mtime
        self.frames, self.seq, self.durs = cargar_animacion_cursor(cand, self.cursor_size)
        self.step_idx = 0
        self.next_step_t = time.monotonic() + self.durs[0]
        # Pre-componer cada frame en el lienzo CANVAS x CANVAS con el hotspot en (anchor, anchor)
        self.base_buffers = []
        c = self.canvas
        for f in self.frames:
            buf = bytearray(c * c * 4)
            ox = self.anchor - f.hx
            oy = self.anchor - f.hy
            for y in range(f.h):
                dy = oy + y
                if not (0 <= dy < c):
                    continue
                srow = y * f.w * 4
                drow = dy * c * 4
                for x in range(f.w):
                    dx = ox + x
                    if 0 <= dx < c:
                        si = srow + x * 4
                        di = drow + dx * 4
                        buf[di:di + 4] = f.premul_bgra[si:si + 4]
            self.base_buffers.append(buf)
        self._last_uploaded_key = None

    def _crear_ventana(self) -> None:
        hinst = self.k.GetModuleHandleW(None)
        cls_name = f"MatickCursorIAOverlay_{os.getpid()}"
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        self.u.RegisterClassExW(ctypes.byref(wc))

        WS_POPUP = 0x80000000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_LAYERED = 0x00080000
        WS_EX_NOACTIVATE = 0x08000000
        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE

        self.hwnd = self.u.CreateWindowExW(
            ex_style, cls_name, "Matick Cursor IA", WS_POPUP,
            0, 0, self.canvas, self.canvas,
            None, None, hinst, None,
        )
        if not self.hwnd:
            raise OSError(f"CreateWindowExW fallo ({ctypes.get_last_error()})")

        if not self.allow_capture:
            try:
                self.u.SetWindowDisplayAffinity(self.hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
            except Exception:
                pass

        # DIB section top-down 32-bit BGRA persistente para UpdateLayeredWindow
        scr_dc = self.u.GetDC(None)
        self.mem_dc = self.g.CreateCompatibleDC(scr_dc)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = self.canvas
        bmi.biHeight = -self.canvas  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        self.hbmp = self.g.CreateDIBSection(self.mem_dc, ctypes.byref(bmi), 0, ctypes.byref(self.dib_bits), None, 0)
        self.old_bmp = self.g.SelectObject(self.mem_dc, self.hbmp)
        self.u.ReleaseDC(None, scr_dc)

    def _posicion_inicial_escritorio(self) -> tuple[int, int]:
        """Elige una posición visible cerca de la zona activa pero sin encimarse al cursor de Windows."""
        vl = self.u.GetSystemMetrics(76)
        vt = self.u.GetSystemMetrics(77)
        vw = max(640, self.u.GetSystemMetrics(78))
        vh = max(480, self.u.GetSystemMetrics(79))
        pt = wintypes.POINT()
        if self.u.GetCursorPos(ctypes.byref(pt)):
            x = int(pt.x) + 88
            y = int(pt.y) + 56
            if x > vl + vw - 96:
                x = int(pt.x) - 104
            if y > vt + vh - 96:
                y = int(pt.y) - 80
            return max(vl + 12, min(vl + vw - 64, x)), max(vt + 12, min(vt + vh - 64, y))
        return vl + vw // 2, vt + vh // 2

    def _mover_a(self, x: float, y: float, now: float, instant: bool = False) -> None:
        if not self.has_pos or instant:
            self.cur_x = self.start_x = self.target_x = float(x)
            self.cur_y = self.start_y = self.target_y = float(y)
            self.move_dur = 0.0
            self.has_pos = True
            return
        dist = math.hypot(x - self.cur_x, y - self.cur_y)
        if dist < 4.0:
            self.cur_x = self.start_x = self.target_x = float(x)
            self.cur_y = self.start_y = self.target_y = float(y)
            self.move_dur = 0.0
            return
        self.start_x, self.start_y = self.cur_x, self.cur_y
        self.target_x, self.target_y = float(x), float(y)
        self.move_start_t = now
        self.move_dur = min(0.14, max(0.045, dist / 2600.0))

    def _despertar(self, now: float) -> None:
        self.last_activity = now
        self.force_hide_t = None
        self.active = True
        if not self.visible:
            self.visible = True
            self.opacity = max(self.opacity, 0.05)
            # SWP_NOACTIVATE=0x10 | SWP_NOMOVE=0x02 | SWP_NOSIZE=0x01 | SWP_SHOWWINDOW=0x40
            self.u.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0053)

    def _procesar_mensaje(self, msg: dict[str, Any], now: float) -> bool:
        op = str(msg.get("op") or "")
        self.last_any_udp = now
        if op == "shutdown":
            return False
        if op == "hide":
            if msg.get("instant"):
                self.opacity = 0.0
                self.active = False
                if self.visible:
                    self.u.ShowWindow(self.hwnd, 0)
                    self.visible = False
            else:
                self.force_hide_t = now
            return True
        if op == "desktop":
            if not self.has_pos or not self.visible:
                if not self.has_pos:
                    ix, iy = self._posicion_inicial_escritorio()
                    self._mover_a(ix, iy, now, instant=True)
            self._despertar(now)
            return True
        if op == "move":
            x, y = float(msg.get("x", self.cur_x)), float(msg.get("y", self.cur_y))
            self._mover_a(x, y, now, instant=bool(msg.get("instant")))
            self._despertar(now)
            return True
        if op == "click":
            x, y = float(msg.get("x", self.cur_x)), float(msg.get("y", self.cur_y))
            self._mover_a(x, y, now, instant=False)
            btn = str(msg.get("btn") or "left").lower()
            if btn in ("right", "der", "derecho", "derecha"):
                self.click_fx_color = (50, 48, 255)   # BGR rojo mejilla Pikachu
            elif btn in ("middle", "medio"):
                self.click_fx_color = (30, 175, 255)  # BGR ámbar eléctrico
            else:
                self.click_fx_color = (70, 232, 255)  # BGR amarillo eléctrico Pikachu
            self.click_fx_dbl = bool(msg.get("dbl"))
            self.click_fx_t = now
            self._despertar(now)
            return True
        if op == "drag":
            x1, y1 = float(msg.get("x1", self.cur_x)), float(msg.get("y1", self.cur_y))
            x2, y2 = float(msg.get("x2", x1)), float(msg.get("y2", y1))
            self._mover_a(x1, y1, now, instant=not self.has_pos)
            self._mover_a(x2, y2, now, instant=False)
            self.click_fx_color = (70, 232, 255)
            self.click_fx_dbl = False
            self.click_fx_t = now
            self._despertar(now)
            return True
        if op == "wheel":
            x, y = float(msg.get("x", self.cur_x)), float(msg.get("y", self.cur_y))
            self._mover_a(x, y, now, instant=False)
            self.click_fx_color = (45, 200, 255)
            self.click_fx_dbl = False
            self.click_fx_t = now
            self._despertar(now)
            return True
        return True

    def _renderizar(self, now: float) -> None:
        if not self.visible:
            return
        dt = max(0.001, min(0.08, now - self._last_render_t))
        self._last_render_t = now

        # 1) Avanzar interpolación de movimiento suave
        if self.move_dur > 0.0:
            t = (now - self.move_start_t) / self.move_dur
            if t >= 1.0:
                self.cur_x, self.cur_y = self.target_x, self.target_y
                self.move_dur = 0.0
            else:
                e = t * t * (3.0 - 2.0 * t)
                self.cur_x = self.start_x + (self.target_x - self.start_x) * e
                self.cur_y = self.start_y + (self.target_y - self.start_y) * e

        # 2) Avanzar animación de frames del .ani
        if len(self.seq) > 1 and now >= self.next_step_t:
            self.step_idx = (self.step_idx + 1) % len(self.seq)
            self.next_step_t = now + self.durs[self.step_idx]

        # 3) Calcular opacidad (fade-in rápido, visible 5.0 s, luego fade-out suave)
        if self.force_hide_t is not None:
            fade_elapsed = now - self.force_hide_t
            if fade_elapsed >= FADE_OUT_SECONDS:
                self.opacity = 0.0
            else:
                u = 1.0 - (fade_elapsed / FADE_OUT_SECONDS)
                self.opacity = min(self.opacity, u * u * (3.0 - 2.0 * u))
        else:
            idle = now - self.last_activity
            if idle <= self.idle_seconds:
                if self.opacity < 1.0:
                    self.opacity = min(1.0, self.opacity + (dt / FADE_IN_SECONDS))
            else:
                fade_elapsed = idle - self.idle_seconds
                if fade_elapsed >= FADE_OUT_SECONDS:
                    self.opacity = 0.0
                else:
                    u = 1.0 - (fade_elapsed / FADE_OUT_SECONDS)
                    self.opacity = u * u * (3.0 - 2.0 * u)

        alpha_byte = int(round(max(0.0, min(1.0, self.opacity)) * 255.0))
        if alpha_byte <= 0:
            self.u.ShowWindow(self.hwnd, 0)
            self.visible = False
            self.active = False
            self._last_pos_alpha = None
            return

        # 4) Subir pixels al DIB (cuando cambia frame o hay onda de clic activa)
        fidx = self.seq[self.step_idx]
        fx_elapsed = now - self.click_fx_t
        has_fx = 0.0 <= fx_elapsed < CLICK_FX_SECONDS
        key = (fidx, has_fx)
        frame_changed = has_fx or (self._last_uploaded_key != key)
        if has_fx:
            buf = bytearray(self.base_buffers[fidx])
            _dibujar_onda_clic(
                buf, self.canvas, self.anchor, self.anchor,
                fx_elapsed / CLICK_FX_SECONDS, self.click_fx_color, doble=self.click_fx_dbl,
            )
            ctypes.memmove(self.dib_bits.value, (ctypes.c_ubyte * len(buf)).from_buffer(buf), len(buf))
            self._last_uploaded_key = None
        elif frame_changed:
            base = self.base_buffers[fidx]
            ctypes.memmove(self.dib_bits.value, (ctypes.c_ubyte * len(base)).from_buffer(base), len(base))
            self._last_uploaded_key = key

        dst_x = int(round(self.cur_x)) - self.anchor
        dst_y = int(round(self.cur_y)) - self.anchor
        pos_alpha = (dst_x, dst_y, alpha_byte)
        if not frame_changed and self._last_pos_alpha == pos_alpha:
            return
        self._last_pos_alpha = pos_alpha

        dst = wintypes.POINT(dst_x, dst_y)
        src = wintypes.POINT(0, 0)
        sz = _SIZE(self.canvas, self.canvas)
        blend = _BLENDFUNCTION(0, 0, alpha_byte, 1)  # AC_SRC_OVER=0, AC_SRC_ALPHA=1
        scr_dc = self.u.GetDC(None)
        try:
            self.u.UpdateLayeredWindow(
                self.hwnd, scr_dc, ctypes.byref(dst), ctypes.byref(sz),
                self.mem_dc, ctypes.byref(src), 0, ctypes.byref(blend), 2,  # ULW_ALPHA=2
            )
        finally:
            self.u.ReleaseDC(None, scr_dc)

    def _drenar_mensajes_win32(self) -> None:
        msg = wintypes.MSG()
        while self.u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            self.u.TranslateMessage(ctypes.byref(msg))
            self.u.DispatchMessageW(ctypes.byref(msg))

    def _escribir_estado(self, port: int) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        datos = {
            "pid": os.getpid(),
            "port": port,
            "started_at": time.time(),
            "cursor": str(self.cursor_path) if self.cursor_path else "",
            "idle_seconds": self.idle_seconds,
        }
        tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def _limpiar_estado(self) -> None:
        try:
            if self.state_file.is_file():
                d = json.loads(self.state_file.read_text(encoding="utf-8"))
                if int(d.get("pid") or 0) == os.getpid():
                    self.state_file.unlink(missing_ok=True)
        except Exception:
            pass

    def run(self) -> None:
        # Mutex único: evita duplicar ventanas si 2 procesos llaman al mismo tiempo
        hmutex = self.k.CreateMutexW(None, False, _MUTEX_NAME)
        ERROR_ALREADY_EXISTS = 183
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            if hmutex:
                self.k.CloseHandle(hmutex)
            return

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.setblocking(False)
        port = sock.getsockname()[1]

        try:
            self._crear_ventana()
            self._escribir_estado(port)
            last_check = time.monotonic()
            last_topmost = time.monotonic()
            running = True
            while running:
                timeout = 0.015 if self.visible else 0.25
                rlist, _, _ = select.select([sock], [], [], timeout)
                now = time.monotonic()
                if rlist:
                    while True:
                        try:
                            raw, _addr = sock.recvfrom(4096)
                        except BlockingIOError:
                            break
                        except OSError:
                            break
                        try:
                            msg = json.loads(raw.decode("utf-8", errors="replace"))
                            if isinstance(msg, dict) and not self._procesar_mensaje(msg, now):
                                running = False
                                break
                        except ValueError:
                            continue

                if not running:
                    break

                self._drenar_mensajes_win32()

                if self.visible:
                    self._renderizar(now)
                    if (now - last_topmost) > 0.9:
                        last_topmost = now
                        self.u.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0013)  # NOACTIVATE|NOMOVE|NOSIZE

                if (now - last_check) >= HOT_RELOAD_CHECK_SECONDS:
                    last_check = now
                    if self.parent_pid and not _pid_vivo(self.parent_pid):
                        break
                    if not self.parent_pid and (now - self.last_any_udp) > AUTOSHUTDOWN_ORPHAN_SECONDS:
                        break
                    # Si el usuario presionó Esc (creó PARAR), desvanecer suavemente
                    parar_now = self.parar_file.exists()
                    if parar_now and not self.parar_seen and self.visible and self.force_hide_t is None:
                        self.force_hide_t = now
                    self.parar_seen = parar_now
                    self._cargar_cursor(forzar=False)
        finally:
            self._limpiar_estado()
            sock.close()
            if self.mem_dc and self.old_bmp:
                self.g.SelectObject(self.mem_dc, self.old_bmp)
            if self.hbmp:
                self.g.DeleteObject(self.hbmp)
            if self.mem_dc:
                self.g.DeleteDC(self.mem_dc)
            if self.hwnd:
                self.u.DestroyWindow(self.hwnd)
            if hmutex:
                self.k.CloseHandle(hmutex)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Servicio de cursor animado propio de Matick Studio LM.")
    parser.add_argument("--daemon", action="store_true", help="Ejecuta el proceso overlay en segundo plano.")
    parser.add_argument("--root", type=str, default="", help="Raíz portable de Matick Studio LM.")
    parser.add_argument("--parent-pid", type=int, default=0, help="PID padre para cerrar limpio al salir.")
    parser.add_argument("--idle", type=float, default=float(os.environ.get("MATICK_CURSOR_IDLE_S", IDLE_SECONDS)), help="Segundos sin uso antes de desvanecerse.")
    parser.add_argument("--allow-capture", action="store_true", help="Solo diagnóstico: permite capturar el overlay en screenshots.")
    args = parser.parse_args(argv)
    if args.daemon:
        if os.name != "nt":
            return
        raiz = detectar_raiz(Path(args.root) if args.root else None)
        daemon = _OverlayDaemon(
            raiz,
            parent_pid=args.parent_pid if args.parent_pid > 0 else None,
            idle_seconds=args.idle,
            allow_capture=args.allow_capture,
        )
        daemon.run()


if __name__ == "__main__":
    main()
