"""Consulta puntual de ubicación de Windows; la última lectura vive solo en memoria."""
from __future__ import annotations

import base64
import json
import math
import os
import subprocess
import threading
import time

_lock = threading.Lock()
_ultima: dict | None = None
_MAX_EDAD = 600
_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Device
$watcher = New-Object System.Device.Location.GeoCoordinateWatcher
try {
  $watcher.Start()
  $limite = [DateTime]::UtcNow.AddSeconds(10)
  while ($watcher.Position.Location.IsUnknown -and [DateTime]::UtcNow -lt $limite -and $watcher.Permission -ne [System.Device.Location.GeoPositionPermission]::Denied) { Start-Sleep -Milliseconds 200 }
  $ok = -not $watcher.Position.Location.IsUnknown
  $p = $watcher.Position
  $c = $p.Location
  if (-not $ok -or $c.IsUnknown) {
    @{ ok=$false; estado=[string]$watcher.Status; permiso=[string]$watcher.Permission } | ConvertTo-Json -Compress
  } else {
    @{ ok=$true; latitud=$c.Latitude; longitud=$c.Longitude; precision_m=$c.HorizontalAccuracy;
       fecha=$p.Timestamp.ToUnixTimeMilliseconds() } | ConvertTo-Json -Compress
  }
} finally { $watcher.Stop() }
'''


def obtener() -> dict:
    if os.name != "nt":
        raise RuntimeError("La ubicación de Windows solo está disponible en Windows.")
    comando = base64.b64encode(_SCRIPT.encode("utf-16le")).decode("ascii")
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", comando],
                           capture_output=True, timeout=16, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode:
            raise RuntimeError("Windows no pudo consultar el servicio de ubicación.")
        dato = json.loads(p.stdout.decode("utf-8-sig"))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Windows tardó demasiado en obtener una ubicación. Inténtalo otra vez.") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError("No se pudo leer la ubicación proporcionada por Windows.") from exc
    if not dato.get("ok"):
        if dato.get("permiso") == "Denied":
            raise RuntimeError("Windows denegó el acceso. Revisa Privacidad y seguridad → Ubicación.")
        raise RuntimeError("Windows no tiene una ubicación disponible. Revisa los servicios de ubicación.")
    lat, lon = dato.get("latitud"), dato.get("longitud")
    if type(lat) not in (int, float) or type(lon) not in (int, float) or not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise RuntimeError("Windows devolvió coordenadas inválidas.")
    precision = dato.get("precision_m")
    if type(precision) not in (int, float) or not math.isfinite(precision) or precision < 0:
        precision = None
    fecha = dato.get("fecha")
    if type(fecha) is not int or fecha <= 0:
        fecha = int(time.time() * 1000)
    lectura = {"latitud": lat, "longitud": lon, "precision_m": precision, "fecha": fecha,
               "fuente": "Ubicación de Windows"}
    global _ultima
    with _lock:
        _ultima = {**lectura, "_consultada": time.monotonic()}
    return lectura


def reciente() -> dict | None:
    with _lock:
        if _ultima and time.monotonic() - _ultima["_consultada"] <= _MAX_EDAD:
            return {k: v for k, v in _ultima.items() if k != "_consultada"}
    return None


def borrar() -> None:
    global _ultima
    with _lock:
        _ultima = None
