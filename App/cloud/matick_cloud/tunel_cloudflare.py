"""Túnel gratis de Cloudflare (trycloudflare.com) para usar Morlet Reloj con datos móviles, desde cualquier lugar.

- Usa tools\\cloudflared\\cloudflared.exe (programa oficial firmado por Cloudflare, Inc.). Sin cuenta, sin límite de tiempo.
- Solo apunta al enlace de Morlet Reloj (puerto 8788), nunca al servidor completo de Matick: ahí todo pide la clave
  del teléfono y emparejar un teléfono nuevo sigue necesitando «Permitir» en la PC.
- La dirección cambia cada vez que el túnel se reinicia; se guarda en datos\\configuracion\\tunel-morlet-reloj.json y el
  teléfono la aprende cuando está en casa (GET /enlace/tunel), así fuera de casa la usa sola.
- cloudflared queda como proceso aparte: si Matick se reinicia, se reutiliza el mismo túnel (misma dirección).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
EXE = RAIZ / "tools" / "cloudflared" / "cloudflared.exe"
_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _archivo(datos: Path) -> Path:
    return Path(datos) / "configuracion" / "tunel-morlet-reloj.json"


def leer(datos: Path) -> dict[str, Any]:
    try:
        return json.loads(_archivo(datos).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _vivo(pid: int) -> bool:
    if not pid:
        return False
    try:
        # tasklist responde en la página de códigos de la consola (cp850 en Windows en español), no en UTF-8:
        # se lee en bytes para que una «Ó» no tumbe el hilo del túnel.
        salida = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True,
                                timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout or b""
        return b"cloudflared" in salida.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def asegurar(datos: Path, destino: str, espera: float = 40.0) -> dict[str, Any]:
    """Devuelve {"url", "pid", "destino"}: reutiliza el túnel vivo o abre uno nuevo. Lanza OSError si no se puede."""
    if not EXE.exists():
        raise OSError("Falta tools\\cloudflared\\cloudflared.exe")
    actual = leer(datos)
    if actual.get("url") and actual.get("destino") == destino and _vivo(int(actual.get("pid") or 0)):
        return actual
    if actual.get("pid") and _vivo(int(actual["pid"])):
        cerrar(datos)  # apuntaba a otra IP (cambió la Wi-Fi): se abre de nuevo
    registro = Path(datos) / "registros" / "cloudflared.log"
    registro.parent.mkdir(parents=True, exist_ok=True)
    try:
        registro.unlink()
    except OSError:
        pass
    banderas = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with open(registro, "ab") as salida:
        # Sale del árbol de procesos de Matick: debe sobrevivir a un reinicio para conservar la misma dirección.
        from .telemetria import popen_independiente
        proc = popen_independiente([str(EXE), "tunnel", "--no-autoupdate", "--url", destino, "--logfile", str(registro)],
                                   stdout=subprocess.DEVNULL, stderr=salida, stdin=subprocess.DEVNULL,
                                   creationflags=banderas, close_fds=True)
    limite = time.time() + espera
    url = ""
    while time.time() < limite and not url:
        time.sleep(1)
        if proc.poll() is not None:
            break
        try:
            m = _URL.search(registro.read_text(encoding="utf-8", errors="replace"))
            url = m.group(0) if m else ""
        except OSError:
            pass
    if not url:
        try:
            proc.kill()
        except OSError:
            pass
        raise OSError("Cloudflare no dio una dirección (¿sin internet?). Revisa datos\\registros\\cloudflared.log")
    info = {"url": url, "pid": proc.pid, "destino": destino, "desde": time.strftime("%Y-%m-%d %H:%M:%S")}
    _archivo(datos).parent.mkdir(parents=True, exist_ok=True)
    _archivo(datos).write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return info


def cerrar(datos: Path) -> None:
    pid = int(leer(datos).get("pid") or 0)
    if pid and _vivo(pid):
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        _archivo(datos).unlink()
    except OSError:
        pass


if __name__ == "__main__":  # abrirlo a mano: python tunel_cloudflare.py http://192.168.x.x:8788
    import sys
    print(json.dumps(asegurar(RAIZ / "datos", sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"), ensure_ascii=False))
