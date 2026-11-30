"""Telemetría local y ligera de Matick Studio LM (nunca sale de esta PC).

- Matick Studio LM.exe escribe datos/telemetria/matick-AAAA-MM-DD.jsonl (muestras de CPU/RAM del árbol
  de procesos, fallos de procesos hijos, cierres inesperados, huérfanos cerrados).
- Este módulo escribe datos/telemetria/python-AAAA-MM-DD.jsonl (excepciones no controladas en hilos,
  respuestas 5xx del servidor, operaciones lentas) y resume ambos archivos para Configuración → Rendimiento.

Sin hilos propios ni sondeos: solo escribe cuando pasa algo, con un candado y append de una línea.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_RAIZ = Path(__file__).resolve().parents[3]
_DIR = _RAIZ / "datos" / "telemetria"
_CONFIG = _RAIZ / "datos" / "configuracion" / "rendimiento.json"
_CANDADO = threading.Lock()
_MAX_BYTES = 25 * 1024 * 1024
_ultimos_5xx: dict[str, float] = {}


# ───────────────────────────── Configuración de rendimiento ─────────────────────────────

def nucleos_totales() -> int:
    return os.cpu_count() or 1


def nucleos_disponibles() -> int:
    """Núcleos que este proceso puede usar de verdad (respeta el límite que aplica Matick Studio LM.exe)."""
    contar = getattr(os, "process_cpu_count", None)
    try:
        return max(1, int(contar() if contar else len(os.sched_getaffinity(0))))  # type: ignore[attr-defined]
    except (AttributeError, OSError, TypeError, ValueError):
        return nucleos_totales()


def leer_config() -> dict[str, Any]:
    base = {"nucleos": 0, "telemetria": True, "intervalo_s": 60}
    try:
        datos = json.loads(_CONFIG.read_text(encoding="utf-8"))
        if isinstance(datos, dict):
            base.update({k: datos[k] for k in base if k in datos})
    except (OSError, ValueError):
        pass
    return base


def guardar_config(cambios: dict[str, Any]) -> dict[str, Any]:
    actual = leer_config()
    total = nucleos_totales()
    if "nucleos" in cambios:
        n = int(cambios["nucleos"])
        actual["nucleos"] = 0 if n <= 0 or n >= total else max(1, n)
    if "telemetria" in cambios:
        actual["telemetria"] = bool(cambios["telemetria"])
    if "intervalo_s" in cambios:
        actual["intervalo_s"] = max(15, min(600, int(cambios["intervalo_s"])))
    _CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = _CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(actual, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, _CONFIG)  # Matick Studio LM.exe lo detecta y aplica el límite en vivo a todo el árbol
    registrar("config_rendimiento", **actual)
    return actual


def flags_independiente() -> int:
    """Bandera para procesos que deben seguir vivos al cerrar Matick (actualizador, túnel)."""
    if os.name == "nt" and os.environ.get("MATICK_JOB_BREAKAWAY") == "1":
        return 0x01000000  # CREATE_BREAKAWAY_FROM_JOB
    return 0


def popen_independiente(args: Any, **kwargs: Any) -> subprocess.Popen:
    """Popen que sale del árbol de Matick si se puede; si Windows lo niega, arranca normal."""
    extra = flags_independiente()
    flags = int(kwargs.pop("creationflags", 0) or 0)
    if extra:
        try:
            return subprocess.Popen(args, creationflags=flags | extra, **kwargs)
        except OSError:
            pass
    return subprocess.Popen(args, creationflags=flags, **kwargs)


# ───────────────────────────── Registro ─────────────────────────────

def registrar(tipo: str, **datos: Any) -> None:
    """Agrega un evento. Nunca lanza excepciones."""
    try:
        linea = {"t": datetime.now().astimezone().isoformat(timespec="milliseconds"), "tipo": tipo, "origen": "python"}
        linea.update(datos)
        texto = json.dumps(linea, ensure_ascii=False, default=str) + "\n"
        ruta = _DIR / ("python-" + datetime.now().strftime("%Y-%m-%d") + ".jsonl")
        with _CANDADO:
            _DIR.mkdir(parents=True, exist_ok=True)
            try:
                if ruta.stat().st_size > _MAX_BYTES:
                    return
            except OSError:
                pass
            with open(ruta, "a", encoding="utf-8") as f:
                f.write(texto)
    except Exception:  # noqa: BLE001 - la telemetría no debe romper nada
        pass


def registrar_excepcion(tipo: str, exc: BaseException, **datos: Any) -> None:
    pila = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    registrar(tipo, error=f"{type(exc).__name__}: {exc}"[:500], pila=pila[-4000:], **datos)


def registrar_5xx(ruta: str, estado: int, error: str = "") -> None:
    # Máximo un registro por ruta cada 30 s para no inflar el archivo si algo falla en bucle.
    import time
    ahora = time.monotonic()
    clave = f"{ruta}|{estado}"
    if ahora - _ultimos_5xx.get(clave, 0.0) < 30:
        return
    _ultimos_5xx[clave] = ahora
    registrar("http_5xx", ruta=ruta, estado=estado, error=str(error)[:500])


def instalar() -> None:
    """Captura excepciones no controladas del proceso principal y de cualquier hilo."""
    previo = sys.excepthook

    def gancho(tipo, valor, tb):
        if not issubclass(tipo, KeyboardInterrupt):
            registrar("excepcion_no_controlada", hilo="principal",
                      error=f"{tipo.__name__}: {valor}"[:500],
                      pila="".join(traceback.format_exception(tipo, valor, tb))[-4000:])
        previo(tipo, valor, tb)

    def gancho_hilo(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit and args.exc_value is not None:
            registrar_excepcion("excepcion_hilo", args.exc_value, hilo=getattr(args.thread, "name", "?"))
        threading.__excepthook__(args)

    sys.excepthook = gancho
    threading.excepthook = gancho_hilo
    registrar("backend_inicio", pid=os.getpid(), python=sys.version.split()[0],
              nucleos_disponibles=nucleos_disponibles(), nucleos_totales=nucleos_totales())


# ───────────────────────────── Resumen ─────────────────────────────

_FALLOS = {"proceso_fallo", "proceso_salida_error", "excepcion_no_controlada", "excepcion_hilo",
           "tarea_con_error", "http_5xx"}


def resumen(dias: int = 7, max_eventos: int = 25) -> dict[str, Any]:
    desde = datetime.now() - timedelta(days=max(1, dias))
    cpu: list[float] = []
    ram: list[int] = []
    ram_por_proceso: dict[str, list[int]] = defaultdict(list)
    fallos: list[dict[str, Any]] = []
    por_tipo: Counter[str] = Counter()
    por_proceso: Counter[str] = Counter()
    sesiones = cierres_inesperados = huerfanos = 0
    if _DIR.is_dir():
        for ruta in sorted(_DIR.glob("*.jsonl")):
            try:
                fecha = datetime.strptime(ruta.stem.split("-", 1)[1], "%Y-%m-%d")
            except (IndexError, ValueError):
                continue
            if fecha < desde.replace(hour=0, minute=0, second=0, microsecond=0):
                continue
            try:
                with open(ruta, encoding="utf-8", errors="replace") as f:
                    for linea in f:
                        try:
                            ev = json.loads(linea)
                        except ValueError:
                            continue
                        tipo = ev.get("tipo", "")
                        if tipo == "muestra":
                            cpu.append(float(ev.get("cpu_pct", 0)))
                            ram.append(int(ev.get("ram_mb", 0)))
                            for nombre, mb in (ev.get("top") or {}).items():
                                ram_por_proceso[nombre].append(int(mb))
                        elif tipo == "sesion_inicio":
                            sesiones += 1
                            if ev.get("cierre_inesperado_anterior"):
                                cierres_inesperados += 1
                                por_tipo["cierre_inesperado"] += 1
                                fallos.append({"t": ev.get("t"), "tipo": "cierre_inesperado",
                                               "detalle": "La sesión anterior de Matick no cerró limpio."})
                        elif tipo == "huerfano_cerrado":
                            huerfanos += 1
                        elif tipo in _FALLOS:
                            por_tipo[tipo] += 1
                            proceso = ev.get("proceso") or ev.get("ruta") or ev.get("hilo") or ev.get("origen") or ""
                            por_proceso[str(proceso)] += 1
                            detalle = ev.get("error") or " · ".join(
                                str(x) for x in (ev.get("proceso"), ev.get("codigo"), ev.get("codigo_texto")) if x)
                            fallos.append({"t": ev.get("t"), "tipo": tipo, "proceso": proceso, "detalle": str(detalle)[:300]})
            except OSError:
                continue
    fallos.sort(key=lambda e: str(e.get("t")), reverse=True)

    def prom(v: list) -> float:
        return round(sum(v) / len(v), 1) if v else 0.0

    return {
        "dias": dias,
        "carpeta": str(_DIR),
        "sesiones": sesiones,
        "cierres_inesperados": cierres_inesperados,
        "huerfanos_cerrados": huerfanos,
        "muestras": len(cpu),
        "cpu_promedio": prom(cpu),
        "cpu_max": round(max(cpu), 1) if cpu else 0.0,
        "ram_promedio_mb": int(prom(ram)),
        "ram_max_mb": max(ram) if ram else 0,
        "ram_por_proceso": sorted(({"proceso": k, "promedio_mb": int(prom(v)), "max_mb": max(v)}
                                   for k, v in ram_por_proceso.items()), key=lambda x: -x["promedio_mb"])[:8],
        "fallos_total": sum(por_tipo.values()),
        "fallos_por_tipo": dict(por_tipo.most_common()),
        "fallos_por_proceso": dict(por_proceso.most_common(8)),
        "fallos_recientes": fallos[:max_eventos],
    }


def estado() -> dict[str, Any]:
    return {
        "config": leer_config(),
        "nucleos_totales": nucleos_totales(),
        "nucleos_disponibles": nucleos_disponibles(),
        "arbol_procesos": os.environ.get("MATICK_JOB_BREAKAWAY") == "1",
        "resumen": resumen(),
    }
