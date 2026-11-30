"""Modelo conversacional en la NPU (Intel AI Boost) con OpenVINO GenAI.

Cualquier carpeta de npu/modelos con un openvino_model.xml se puede elegir desde el botón NPU (clic secundario).
Al cargar se mide la velocidad real: si el modelo tarda segundos por token, Matick lo dice en vez de quedarse esperando.
"""
import atexit
import json
import os
import subprocess
import threading
from pathlib import Path

from . import gpu_ram_tuner

_lock = threading.RLock()
_proceso = None
_estado = "descargado"
_detalle = ""
_origen = "manual"
_carpeta = ""          # carpeta del modelo cargado (o en carga)
_tokens_s = 0.0        # velocidad medida en la prueba de carga
_turno = threading.Lock()
_PREDETERMINADO = "Qwen3-1.7B-int8-ov"
_LENTO = 0.5           # por debajo de esto una respuesta corta ya tarda minutos


def _nombre(carpeta):
    n = str(carpeta or _PREDETERMINADO)
    for sufijo in ("-ov", "_ov"):
        if n.lower().endswith(sufijo):
            n = n[:-len(sufijo)]
    return n.replace("-int8", " INT8").replace("-int4", " INT4").replace("-cw", " CW").replace("_", " ")


def modelos(raiz):
    """Modelos OpenVINO GenAI (conversacionales) disponibles en npu/modelos (excluye modelos de Decisión)."""
    base = Path(raiz) / "npu" / "modelos"
    lista = []
    if base.is_dir():
        for d in sorted(base.iterdir()):
            if not d.is_dir() or not (d / "openvino_model.xml").is_file():
                continue
            if (
                (d / "decision_config.json").is_file()
                or (d / "rl_agent_config.json").is_file()
                or (d / "eg2_npu_config.json").is_file()
                or (d / "tal_npu_config.json").is_file()
            ):
                continue
            peso = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
            lista.append({"carpeta": d.name, "nombre": _nombre(d.name), "gb": round(peso / 1073741824, 2)})
    return lista


def _elegido(raiz, nuevo=None):
    """Modelo conversacional elegido; vacío si la NPU está dedicada solo a Decisión."""
    ruta = Path(raiz) / "datos" / "configuracion" / "npu-modelo.json"
    disponibles = {m["carpeta"] for m in modelos(raiz)}
    if not disponibles:
        return ""
    if nuevo is not None:
        if nuevo not in disponibles:
            raise ValueError("Ese modelo no está en npu\\modelos.")
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps({"carpeta": nuevo}), encoding="utf-8")
        return nuevo
    try:
        guardado = json.loads(ruta.read_text(encoding="utf-8")).get("carpeta")
    except (OSError, ValueError, AttributeError):
        guardado = None
    if guardado in disponibles:
        return guardado
    return _PREDETERMINADO if _PREDETERMINADO in disponibles else sorted(disponibles)[0]


def detener():
    global _proceso, _estado, _tokens_s
    with _lock:
        if _proceso and _proceso.poll() is None:
            _proceso.terminate()
        _proceso = None
        _estado = "descargado"
        _tokens_s = 0.0

atexit.register(detener)


def _confirmar(proceso):
    global _estado, _detalle, _tokens_s
    try:
        for linea in proceso.stdout:
            try:
                dato = json.loads(linea)
            except ValueError:
                continue
            if isinstance(dato, dict) and ("ok" in dato or "error" in dato):
                break
        else:
            dato = {"error": "El motor terminó antes de confirmar la inferencia."}
        with _lock:
            if proceso is _proceso:
                if dato.get("ok"):
                    _tokens_s = float(dato.get("tokens_s") or 0.0)
                    _estado = "cargado"
                    _detalle = "Inferencia de prueba completada en Intel AI Boost: %.2f tokens/s." % _tokens_s
                    if 0 < _tokens_s < _LENTO:
                        _detalle += " Es demasiado lento para conversar; elige otro modelo con clic secundario."
                else:
                    _estado = "error"
                    error = str(dato.get("error") or "")
                    _detalle = ("Este modelo no se pudo compilar para la NPU (formato no compatible)." if "Compilation failed" in error
                                else error.strip().splitlines()[-1][:300] if error.strip() else "No se pudo cargar.")
    except OSError as exc:
        with _lock:
            if proceso is _proceso:
                _estado, _detalle = "error", str(exc)


def gestionar(raiz, accion, origen="manual", modelo=None):
    global _proceso, _estado, _detalle, _origen, _carpeta
    raiz = Path(raiz)
    with _lock:
        if not modelos(raiz):
            detener()
            return {
                "origen": _origen,
                "estado": "sin_modelos",
                "modelo": "Solo Modelos de Decisión en NPU",
                "carpeta": "",
                "detalle": "La NPU está dedicada a Modelos de Decisión (clic secundario en Decisión para elegir).",
                "tokens_s": 0.0,
                "lento": False,
                "modelos": [],
            }
        if accion == "elegir":
            _elegido(raiz, str(modelo or ""))
            accion = "cargar"
            if _proceso is not None and _carpeta != modelo:
                detener()
        if accion == "descargar":
            detener()
            _detalle = ""
        elif accion == "cargar" and (_proceso is None or _proceso.poll() is not None):
            try:
                _origen = origen
                _carpeta = _elegido(raiz)
                modelo_dir = raiz / "npu" / "modelos" / _carpeta
                gpu_ram_tuner.precalentar_archivo_dram(modelo_dir / "openvino_model.bin", async_bg=True)
                env = gpu_ram_tuner.configurar_cache_dram_nvme(raiz, dict(os.environ))
                _proceso = subprocess.Popen([str(raiz/"NPU drivers/venv/Scripts/python.exe"), "-I",
                    str(Path(__file__).with_name("qwen_npu_worker.py")), str(modelo_dir)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    encoding="utf8", errors="replace", env=env, creationflags=subprocess.CREATE_NO_WINDOW)
                _estado, _detalle = "cargando", "Compilando %s en la NPU y midiendo su velocidad." % _nombre(_carpeta)
                threading.Thread(target=_confirmar, args=(_proceso,), daemon=True).start()
            except (OSError, ValueError) as exc:
                _estado, _detalle = "error", str(exc)
        if _estado == "cargado" and _proceso.poll() is not None:
            _estado, _detalle = "error", "El motor de la NPU se cerró."
        activo = _carpeta if _proceso is not None else _elegido(raiz)
        return {"origen": _origen, "estado": _estado, "modelo": _nombre(activo), "carpeta": activo, "detalle": _detalle,
                "tokens_s": _tokens_s, "lento": bool(_estado == "cargado" and 0 < _tokens_s < _LENTO), "modelos": modelos(raiz)}


def conversar(raiz, mensajes, memoria):
    import time
    with _turno:
        limite = time.monotonic() + 180
        while gestionar(raiz, "estado")["estado"] == "cargando" and time.monotonic() < limite:
            time.sleep(.15)
        with _lock:
            proceso = _proceso
            ficha = gestionar(raiz, "estado")
            if ficha["estado"] != "cargado":
                raise ValueError(_detalle or "El modelo de la NPU no está disponible.")
            velocidad = _tokens_s
        if 0 < velocidad < _LENTO:
            # Medido, no supuesto: a esta velocidad una respuesta corta tarda varios minutos.
            raise ValueError("%s genera %.2f tokens por segundo en esta NPU: una respuesta de 60 tokens tardaría unos %d minutos. "
                             "No lo uso para conversar. Elige otro modelo con clic secundario en el botón NPU o apágalo para "
                             "usar la GPU." % (ficha["modelo"], velocidad, round(60 / velocidad / 60)))
        tope = max(24, min(200, int(velocidad * 150))) if velocidad else 120   # lo que cabe en ~150 s
        peticion = {"mensajes": mensajes, "memoria": memoria[:4000], "max_tokens": tope}
        temporizador = threading.Timer(180, proceso.kill)
        temporizador.start()
        try:
            proceso.stdin.write(json.dumps(peticion) + "\n")
            proceso.stdin.flush()
            for linea in proceso.stdout:
                try:
                    dato = json.loads(linea)
                except ValueError:
                    continue
                if "texto" in dato:
                    return dato["texto"]
                if "error" in dato:
                    raise ValueError(dato["error"])
            raise ValueError("El motor NPU se cerró durante la respuesta.")
        finally:
            temporizador.cancel()
