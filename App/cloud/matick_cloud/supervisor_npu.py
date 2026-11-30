"""Supervisor NPU aislado: inspección OpenVINO segura y sin selección automática."""
from __future__ import annotations

import json
import time
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

ETIQUETA = "(NPU)"
_DISPOSITIVOS = frozenset(("NPU",))
_CACHE = {}
_CACHE_LOCK = threading.Lock()
_BG_REFRESCO: set[str] = set()
_DISCO_TTL_S = 86400.0
_REFRESCO_TTL_S = 600.0
# El hijo solo importa OpenVINO y consulta propiedades del dispositivo NPU.
_INSPECCION = r'''import json
try:
 import openvino as ov
 core = ov.Core()
 disponibles = list(core.available_devices)
 npu = next((d for d in disponibles if d == "NPU" or d.startswith("NPU.")), None)
 if npu is None:
  print(json.dumps({"runtime": getattr(ov, "__version__", "desconocida"), "disponible": False, "motivo": "OpenVINO no enumera un dispositivo NPU."}))
 else:
  nombre = core.get_property(npu, "FULL_DEVICE_NAME")
  print(json.dumps({"runtime": getattr(ov, "__version__", "desconocida"), "disponible": True, "dispositivo": npu, "nombre": str(nombre)}))
except Exception as e:
 print(json.dumps({"disponible": False, "motivo": type(e).__name__ + ": " + str(e)}))
'''


def _aislado(raiz: str | os.PathLike[str]) -> Path:
    base = Path(raiz).expanduser().resolve()
    destino = (base / "npu").resolve()
    if not destino.is_relative_to(base):
        raise ValueError("La carpeta NPU debe permanecer dentro de la raíz indicada.")
    for nombre in ("modelos", "herramientas", "rag/documentos", "rag/indices", "rag/embeddings", "memorias", "historial", "configuracion", "pruebas", "cache", "logs", "temporales"):
        (destino / nombre).mkdir(parents=True, exist_ok=True)
    return destino


def _runtime(raiz: Path) -> dict[str, Any]:
    candidatos = [
        raiz / "NPU drivers" / "venv" / "Scripts" / "python.exe",
        raiz / "runtime" / "python" / "3.12.10" / "python.exe",
        raiz / "runtime" / "python" / "3.15.2" / "python.exe",
        Path(sys.executable),
    ]
    ejecutable = next((p for p in candidatos if p.is_file()), None)
    if ejecutable is None:
        return {"disponible": False, "motivo": "No se encontró un Python existente para inspección."}
    try:
        r = subprocess.run([str(ejecutable), "-I", "-B", "-c", _INSPECCION],
                           capture_output=True, text=True, timeout=12, check=False,
                           env={"PATH": os.environ.get("PATH", ""), "SystemRoot": os.environ.get("SystemRoot", "")})
        dato = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else None
        if not isinstance(dato, dict):
            return {"disponible": False, "motivo": "La inspección OpenVINO no devolvió un estado válido."}
        return dato
    except (OSError, subprocess.TimeoutExpired, ValueError, json.JSONDecodeError) as exc:
        return {"disponible": False, "motivo": f"Inspección OpenVINO no disponible: {type(exc).__name__}."}


def _python_mtime_ns(raiz: Path) -> int:
    py = raiz / "NPU drivers" / "venv" / "Scripts" / "python.exe"
    try:
        return int(py.stat().st_mtime_ns) if py.is_file() else 0
    except OSError:
        return 0


def _leer_disco_cache(npu: Path, py_mtime: int) -> tuple[float, dict[str, Any]] | None:
    ruta = npu / "cache" / "supervisor-estado.json"
    try:
        raw = json.loads(ruta.read_text(encoding="utf-8"))
        ts = float(raw.get("ts") or 0.0)
        if not isinstance(raw.get("estado"), dict) or time.time() - ts >= _DISCO_TTL_S:
            return None
        if int(raw.get("py_mtime", -1)) != py_mtime:
            return None
        est = dict(raw["estado"])
        est["directorios"] = [str(npu / x) for x in ("modelos", "herramientas", "rag/documentos", "rag/indices", "rag/embeddings", "memorias", "historial", "configuracion", "pruebas", "cache", "logs", "temporales")]
        return ts, est
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _guardar_disco_cache(npu: Path, py_mtime: int, resultado: dict[str, Any]) -> None:
    ruta = npu / "cache" / "supervisor-estado.json"
    try:
        tmp = ruta.with_name(ruta.name + ".tmp")
        tmp.write_text(json.dumps({"ts": time.time(), "py_mtime": py_mtime, "estado": resultado}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, ruta)
    except OSError:
        pass


def _calcular_y_guardar(base: Path, npu: Path, py_mtime: int) -> dict[str, Any]:
    runtime = _runtime(base)
    resultado = {"etiqueta": "Supervisor (NPU)", "estado": "no disponible",
                       "runtime": runtime, "modelo": "no cargado", "backend_verificado": False,
                       "dispositivo_configurado": "NPU", "directorios": [str(npu / x) for x in ("modelos", "herramientas", "rag/documentos", "rag/indices", "rag/embeddings", "memorias", "historial", "configuracion", "pruebas", "cache", "logs", "temporales")]}
    if runtime.get("disponible") and clasificar(base, "sin memoria").get("categoria") == "memoria":
        resultado.update(estado="disponible", modelo="Clasificador de incidencias (NPU)", backend_verificado=True)
    with _CACHE_LOCK:
        _CACHE[str(base)] = (time.monotonic(), resultado)
    _guardar_disco_cache(npu, py_mtime, resultado)
    return resultado


def estado(raiz: str | os.PathLike[str]) -> dict[str, Any]:
    """Prepara el espacio aislado y devuelve estado JSON sin cargar modelos."""
    base = Path(raiz).expanduser().resolve()
    npu = _aislado(base)
    clave = str(base)
    with _CACHE_LOCK:
        previo = _CACHE.get(clave)
        if previo and time.monotonic() - previo[0] < 300:
            return dict(previo[1])
    py_mtime = _python_mtime_ns(base)
    disco = _leer_disco_cache(npu, py_mtime)
    if disco is not None:
        ts_disco, resultado = disco
        with _CACHE_LOCK:
            _CACHE[clave] = (time.monotonic(), resultado)
            debe_refrescar = (time.time() - ts_disco > _REFRESCO_TTL_S) and (clave not in _BG_REFRESCO)
            if debe_refrescar:
                _BG_REFRESCO.add(clave)
        if debe_refrescar:
            def _bg() -> None:
                try:
                    _calcular_y_guardar(base, npu, py_mtime)
                finally:
                    with _CACHE_LOCK:
                        _BG_REFRESCO.discard(clave)
            threading.Thread(target=_bg, name="MatickSupervisorNpuRefresh", daemon=True).start()
        return dict(resultado)
    return dict(_calcular_y_guardar(base, npu, py_mtime))


def clasificar(raiz, texto):
    python = Path(raiz) / "NPU drivers/venv/Scripts/python.exe"
    try:
        proc = subprocess.run([str(python), "-I", str(Path(__file__).with_name("clasificar_npu.py"))],
                              input=texto[:4000].encode("utf8"), capture_output=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"categoria": "no disponible", "motivo": str(exc)[:200]}

def diagnosticar(raiz, error):
    return json.dumps(clasificar(raiz,error),ensure_ascii=False)
