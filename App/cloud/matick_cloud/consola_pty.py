"""Consola integrada de Matick Studio LM (pseudo-terminal real de Windows / ConPTY).

Cada sesión es un proceso real (Matick Code, PowerShell 7 o CMD) conectado a un PTY con pywinpty
(vendorizado en vendor/pywinpty/x). El panel web lee la salida con long-poll (`leer`) y manda
teclas con `escribir`; xterm.js la dibuja. Solo Matick local (127.0.0.1 con token) puede usarla.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_VENDOR = Path(__file__).resolve().parent / "vendor" / "pywinpty" / "x"
RAIZ_MATICK = Path(__file__).resolve().parents[3]  # C:\IA\Matick Studio LM

MAX_SESIONES = 8
MAX_BUFFER = 2_000_000          # caracteres de historial por sesión
ESPERA_MAX = 25.0               # segundos de long-poll
INACTIVA_MAX = 30 * 60          # sin lecturas del panel → se cierra
TERMINADA_MAX = 10 * 60         # proceso ya salió → se olvida

TIPOS = {"matick": "Matick Code", "pwsh": "PowerShell 7", "cmd": "CMD"}

_lock = threading.Lock()
_sesiones: dict[str, "Sesion"] = {}


def _winpty():
    if str(_VENDOR) not in sys.path:
        sys.path.insert(0, str(_VENDOR))
    import winpty  # noqa: PLC0415 - carga perezosa del vendor

    return winpty


def ruta_pwsh() -> str:
    """PowerShell 7 (pwsh.exe); si no está, Windows PowerShell 5.1."""
    candidatos = [shutil.which("pwsh"), shutil.which("pwsh.exe")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidatos.append(str(Path(local) / "Microsoft" / "WindowsApps" / "pwsh.exe"))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
        if base:
            candidatos.append(str(Path(base) / "PowerShell" / "7" / "pwsh.exe"))
    for c in candidatos:
        if c and Path(c).exists():
            return c
    return shutil.which("powershell.exe") or "powershell.exe"


def ruta_cmd() -> str:
    return os.environ.get("ComSpec") or shutil.which("cmd.exe") or "cmd.exe"


class Sesion:
    def __init__(self, tipo: str, proc: Any, directorio: str) -> None:
        self.id = uuid.uuid4().hex
        self.tipo = tipo
        self.proc = proc
        self.directorio = directorio
        self.texto = ""
        self.base = 0
        self.vivo = True
        self.codigo: int | None = None
        self.creada = time.time()
        self.ultimo_uso = time.time()
        self.fin = 0.0
        self.cond = threading.Condition()
        threading.Thread(target=self._leer, name="consola-" + self.id[:6], daemon=True).start()

    def _agregar(self, datos: str) -> None:
        with self.cond:
            self.texto += datos
            exceso = len(self.texto) - MAX_BUFFER
            if exceso > 0:
                self.texto = self.texto[exceso:]
                self.base += exceso
            self.cond.notify_all()

    def _leer(self) -> None:
        while True:
            try:
                datos = self.proc.read(65536)
            except EOFError:
                break
            except Exception:  # noqa: BLE001 - socket del PTY roto
                break
            if datos:
                self._agregar(datos)
            elif not self.proc.isalive():
                break
        try:
            self.codigo = self.proc.exitstatus
        except Exception:  # noqa: BLE001
            self.codigo = None
        self._agregar("\r\n\x1b[90m[Proceso terminado" + (f" · código {self.codigo}" if self.codigo is not None else "") + "]\x1b[0m\r\n")
        with self.cond:
            self.vivo = False
            self.fin = time.time()
            self.cond.notify_all()

    @property
    def total(self) -> int:
        return self.base + len(self.texto)

    def leer(self, desde: int, espera: float) -> dict[str, Any]:
        self.ultimo_uso = time.time()
        espera = max(0.0, min(float(espera), ESPERA_MAX))
        with self.cond:
            self.cond.wait_for(lambda: self.total > desde or not self.vivo, timeout=espera)
            inicio = max(int(desde), self.base)
            datos = self.texto[inicio - self.base:]
            return {"datos": datos, "pos": self.total, "vivo": self.vivo, "codigo": self.codigo,
                    "perdido": int(desde) < self.base}

    def escribir(self, datos: str) -> None:
        self.ultimo_uso = time.time()
        if not self.vivo:
            raise RuntimeError("La sesión ya terminó.")
        self.proc.write(datos)

    def tamano(self, cols: int, filas: int) -> None:
        if self.vivo:
            self.proc.setwinsize(max(2, min(int(filas), 500)), max(10, min(int(cols), 1000)))

    def cerrar(self) -> None:
        try:
            if self.proc.isalive():
                self.proc.terminate(force=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.close(force=True)
        except Exception:  # noqa: BLE001
            pass

    def info(self) -> dict[str, Any]:
        return {"id": self.id, "tipo": self.tipo, "nombre": TIPOS.get(self.tipo, self.tipo),
                "directorio": self.directorio, "vivo": self.vivo, "codigo": self.codigo}


def _limpiar() -> None:
    ahora = time.time()
    with _lock:
        for sid, s in list(_sesiones.items()):
            if (not s.vivo and ahora - s.fin > TERMINADA_MAX) or ahora - s.ultimo_uso > INACTIVA_MAX:
                s.cerrar()
                _sesiones.pop(sid, None)


def _directorio(directorio: str) -> str:
    texto = str(directorio or "").strip().strip('"')
    destino = Path(texto).expanduser() if texto else RAIZ_MATICK
    destino = destino.resolve()
    if not destino.is_dir():
        raise ValueError(f"La carpeta no existe: {destino}")
    return str(destino)


def crear(tipo: str, directorio: str = "", cols: int = 120, filas: int = 30,
          entorno_matick: dict[str, str] | None = None) -> dict[str, Any]:
    if os.name != "nt":
        raise RuntimeError("La consola integrada de Matick requiere Windows.")
    if tipo not in TIPOS:
        raise ValueError("Tipo de consola desconocido.")
    _limpiar()
    with _lock:
        if sum(1 for s in _sesiones.values() if s.vivo) >= MAX_SESIONES:
            raise RuntimeError(f"Ya hay {MAX_SESIONES} consolas abiertas; cierra alguna.")
    cwd = _directorio(directorio)
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env.pop("PYTHONHOME", None)
    if tipo == "matick":
        if not entorno_matick:
            raise RuntimeError("Falta la sesión local de Matick para iniciar Matick Code.")
        env.update(entorno_matick)
        exe_nativo = RAIZ_MATICK / "Matick Code.exe"
        argv = [str(exe_nativo)] if exe_nativo.is_file() else [sys.executable, "-X", "utf8", "-m", "matick_code"]
    elif tipo == "pwsh":
        argv = [ruta_pwsh(), "-NoLogo"]
    else:
        argv = [ruta_cmd()]
    dims = (max(2, min(int(filas or 30), 500)), max(10, min(int(cols or 120), 1000)))
    proc = _winpty().PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=dims)
    sesion = Sesion(tipo, proc, cwd)
    with _lock:
        _sesiones[sesion.id] = sesion
    return sesion.info()


def obtener(sid: str) -> Sesion:
    with _lock:
        s = _sesiones.get(str(sid or ""))
    if s is None:
        raise KeyError("La consola ya no existe (se cerró o Matick se reinició).")
    return s


def cerrar(sid: str) -> None:
    with _lock:
        s = _sesiones.pop(str(sid or ""), None)
    if s:
        s.cerrar()


def listar() -> list[dict[str, Any]]:
    _limpiar()
    with _lock:
        return [s.info() for s in _sesiones.values()]


def cerrar_todas() -> None:
    with _lock:
        todas = list(_sesiones.values())
        _sesiones.clear()
    for s in todas:
        s.cerrar()


atexit.register(cerrar_todas)


def manejar(data: dict[str, Any], entorno_matick: Any = None) -> tuple[int, dict[str, Any]]:
    """Despacha una acción del panel. Devuelve (código HTTP, cuerpo)."""
    accion = str(data.get("accion") or "")
    try:
        if accion == "crear":
            tipo = str(data.get("tipo") or "matick")
            env_m = entorno_matick(str(data.get("model") or "")) if (tipo == "matick" and callable(entorno_matick)) else None
            return 200, crear(tipo, str(data.get("directory") or ""), int(data.get("cols") or 120),
                              int(data.get("rows") or 30), env_m)
        if accion == "leer":
            return 200, obtener(data.get("id")).leer(int(data.get("pos") or 0), float(data.get("espera") or 20))
        if accion == "escribir":
            datos = str(data.get("datos") or "")
            if len(datos) > 200_000:
                return 413, {"error": "Demasiado texto de una vez."}
            obtener(data.get("id")).escribir(datos)
            return 200, {"ok": True}
        if accion == "tamano":
            obtener(data.get("id")).tamano(int(data.get("cols") or 80), int(data.get("rows") or 24))
            return 200, {"ok": True}
        if accion == "cerrar":
            cerrar(str(data.get("id") or ""))
            return 200, {"ok": True}
        if accion == "listar":
            return 200, {"sesiones": listar(), "pwsh": ruta_pwsh()}
        return 400, {"error": "Acción de consola desconocida."}
    except KeyError as exc:
        return 404, {"error": str(exc.args[0] if exc.args else exc)}
    except (ValueError, TypeError) as exc:
        return 400, {"error": str(exc)[:300]}
    except (OSError, RuntimeError, ImportError) as exc:
        return 503, {"error": str(exc)[:300]}
