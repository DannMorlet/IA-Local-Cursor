"""Opciones validadas, nombre real del teléfono e ícono de Mini Clare para el visor interactivo del teléfono (scrcpy)."""
from __future__ import annotations

import subprocess
import ipaddress
from pathlib import Path

_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_WEB_DIR = Path(__file__).resolve().parent / "web"
_TAILSCALE_IPV4 = ipaddress.ip_network("100.64.0.0/10")


def _limpio(texto: str) -> str:
    t = (texto or "").strip()
    if not t or t.lower() in {"null", "unknown", "none"} or t.startswith("error:"):
        return ""
    return " ".join(t.split())[:80]


def es_tailscale(direccion: str) -> bool:
    try:
        ip = ipaddress.ip_address((direccion or "").strip())
    except ValueError:
        return False
    return ip.version == 4 and ip in _TAILSCALE_IPV4


def objetivo_adb(direccion: str, puerto: int | str) -> str:
    """Valida un destino ADB privado o Tailscale sin permitir hosts públicos."""
    try:
        ip = ipaddress.ip_address((direccion or "").strip())
        port = int(puerto)
    except (ValueError, TypeError) as exc:
        raise ValueError("Escribe una dirección IP y un puerto ADB válido.") from exc
    tailscale = es_tailscale(str(ip))
    if not (ip.is_private or tailscale) or ip.is_loopback or ip.is_unspecified or ip.is_multicast:
        raise ValueError("Solo se permiten IP privadas o del rango Tailscale 100.64.0.0/10.")
    if not 1 <= port <= 65535:
        raise ValueError("El puerto ADB debe estar entre 1 y 65535.")
    return f"{ip.compressed}:{port}"


def elegir_dispositivo(dispositivos: list[str], transporte: str = "wifi") -> str | None:
    """Selecciona explícitamente USB o ADB inalámbrico; Wi-Fi prioriza seriales TCP."""
    if transporte not in {"auto", "usb", "wifi", "tailscale"}:
        raise ValueError("Elige USB, Wi-Fi, Tailscale o automático.")
    # «ip:puerto» o el nombre mDNS de la Depuración inalámbrica de Android 11+ («adb-XXXX._adb-tls-connect._tcp»).
    inalambrico = lambda s: ":" in s or "._adb-tls-connect." in s or "._adb._tcp" in s
    tcp = [s for s in dispositivos if inalambrico(s)]
    usb = [s for s in dispositivos if not inalambrico(s)]
    if transporte == "usb":
        return usb[0] if usb else None
    if transporte == "wifi":
        return next((s for s in tcp if not es_tailscale(s.rsplit(":", 1)[0])), None)
    if transporte == "tailscale":
        return next((s for s in tcp if es_tailscale(s.rsplit(":", 1)[0])), None)
    return tcp[0] if tcp else (usb[0] if usb else None)


def conectar_inalambricos(adb: Path) -> list[str]:
    """Busca por mDNS los teléfonos con Depuración inalámbrica YA emparejados y hace `adb connect` (2026-11-24).
    Sin esto, tras reiniciar el teléfono o la PC, ADB no volvía a conectar solo y «Ver mi teléfono» fallaba."""
    import re as _re
    import subprocess as _sp
    flags = getattr(_sp, "CREATE_NO_WINDOW", 0)
    try:
        r = _sp.run([str(adb), "mdns", "services"], capture_output=True, text=True, timeout=8, creationflags=flags)
    except (OSError, _sp.SubprocessError):
        return []
    conectados = []
    for linea in r.stdout.splitlines():
        if "_adb-tls-connect._tcp" not in linea:
            continue
        m = _re.search(r"(\d{1,3}(?:\.\d{1,3}){3}:\d{2,5})", linea)
        if not m:
            continue
        try:
            c = _sp.run([str(adb), "connect", m.group(1)], capture_output=True, text=True, timeout=10, creationflags=flags)
        except (OSError, _sp.SubprocessError):
            continue
        if "connected to" in (c.stdout + c.stderr).lower():
            conectados.append(m.group(1))
    return conectados


def nombre_dispositivo(adb: Path, serial: str = "") -> str:
    """Obtiene el nombre real o comercial del teléfono conectado (p. ej. «POCO F6» en lugar de «24069PC21G»)."""
    comandos = (
        ["shell", "settings", "get", "global", "device_name"],
        ["shell", "getprop", "ro.product.marketname"],
        ["shell", "getprop", "ro.product.vendor.marketname"],
        ["shell", "getprop", "ro.config.marketing_name"],
        ["shell", "getprop", "ro.product.model"],
    )
    for cmd in comandos:
        try:
            prefijo = ["-s", serial] if serial else []
            r = subprocess.run([str(adb), *prefijo, *cmd], capture_output=True, text=True, timeout=4, creationflags=_SIN_VENTANA)
            if r.returncode == 0:
                nombre = _limpio(r.stdout)
                if nombre:
                    return nombre
        except (OSError, subprocess.SubprocessError):
            continue
    return "Mi teléfono"


def asegurar_icono_miniclare(carpeta_scrcpy: Path) -> bool:
    """Coloca el ícono de Mini Clare en scrcpy.png (256x256 RGBA circular) para que la ventana de scrcpy lo use."""
    origen = _WEB_DIR / "mini-clare-cara.png"
    destino = carpeta_scrcpy / "scrcpy.png"
    marca = carpeta_scrcpy / ".icono-miniclare-v1"
    if not origen.is_file():
        return False
    if marca.is_file() and destino.is_file():
        return True
    try:
        from PIL import Image, ImageDraw
        with Image.open(origen) as im:
            im_rgba = im.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
        mascara = Image.new("L", (256, 256), 0)
        draw = ImageDraw.Draw(mascara)
        draw.ellipse((4, 4, 251, 251), fill=255)
        salida = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        salida.paste(im_rgba, (0, 0), mascara)
        # Aro dorado suave de Mini Clare alrededor del avatar para que resalte en barras oscuras y claras
        aro = ImageDraw.Draw(salida)
        aro.ellipse((4, 4, 251, 251), outline=(255, 206, 84, 245), width=6)
        salida.save(destino, "PNG")
        marca.write_text("ok", encoding="utf-8")
        return True
    except Exception:  # noqa: BLE001
        return False


def argumentos(codec: str = "h264", teclado: str = "sdk", portapapeles: bool = True, titulo: str = "") -> list[str]:
    if codec not in {"h264", "h265", "av1"}:
        raise ValueError("Elige H.264, HEVC o AV1.")
    if teclado not in {"sdk", "uhid"}:
        raise ValueError("Elige teclado compatible o teclado físico virtual.")
    if not isinstance(portapapeles, bool):
        raise ValueError("El ajuste de copiar y pegar debe estar activado o desactivado.")
    opciones = ["--gamepad=uhid", "--video-bit-rate=24M", "--video-codec=" + codec,
                "--keyboard=" + teclado]
    if not portapapeles:
        opciones.append("--no-clipboard-autosync")
    titulo_limpio = _limpio(titulo)
    if titulo_limpio:
        opciones.append("--window-title=" + titulo_limpio)
    return opciones
