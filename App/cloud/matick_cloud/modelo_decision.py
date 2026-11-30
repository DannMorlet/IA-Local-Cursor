"""Modelos de Decisión de Matick (GPU RTX 5060 CUDA y NPU Intel AI Boost).

Responde preguntas cerradas sobre un estado (`choice`, `score`, `noul`) sin depender de generación lenta:
  - En NPU (npu\\modelos\\*): modelos OpenVINO ejecutándose en Intel AI Boost con 0 MB de VRAM.
  - En GPU (modelos\\decision\\*): EmbeddingGemma 2, Karpo Decision (0.8B / 2B / 4B) y Laya en CUDA.

El usuario puede alternar en vivo entre cualquier modelo GPU o NPU desde clic secundario en Decisión
o desde Configuración → Modelos.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import envivo, gpu_ram_tuner

RAIZ = Path(__file__).resolve().parents[3]
CARPETA_GPU = RAIZ / "modelos" / "decision"
CARPETA_NPU = RAIZ / "npu" / "modelos"
CARPETA_MODELO = CARPETA_GPU / "embeddinggemma-2-ft-typed-decision"
PYTHON = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
PYTHON_NPU = RAIZ / "NPU drivers" / "venv" / "Scripts" / "python.exe"
WORKER = Path(__file__).with_name("decision_worker.py")
WORKER_NPU = Path(__file__).with_name("decision_npu_worker.py")
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOMBRE = "Modelo de Decisión (GPU / NPU)"
RESUMEN = ("Decide entre opciones cerradas (`choice`, `score`, `noul`) para enrutar agentes, estrategias y herramientas "
           "locales usando tu NPU Intel AI Boost (0 VRAM) o tu GPU RTX 5060.")

_ETIQUETAS_MODELOS: dict[str, tuple[str, str]] = {
    "embeddinggemma-2-npu-ov": ("EmbeddingGemma 2 Typed Decision (NPU)", "Gemma 4 · ~75 ms en Intel AI Boost · 0 MB VRAM"),
    "laya-multilingual-npu-ov": ("Laya Multilingual (NPU)", "Español e inglés · ~208 ms en Intel AI Boost · 0 MB VRAM"),
    "laya-typed-decisions-npu-ov": ("Laya Typed Decisions (NPU)", "Inglés/herramientas · ~215 ms en Intel AI Boost · 0 MB VRAM"),
    "embeddinggemma-2-ft-typed-decision": ("EmbeddingGemma 2 Typed Decision", "Ultrarrápido (~45 ms) · ~551 MB VRAM (GPU) o 0 MB (CPU)"),
    "karpo-decision-0.8B": ("Karpo-Decision 0.8B", "Qwen3.5 0.8B · ~848 MB VRAM (4-bit) · ~80 ms"),
    "karpo-decision-2B": ("Karpo-Decision 2B", "Qwen3.5 2B · ~1.86 GB VRAM (4-bit) · ~80 ms"),
    "karpo-decision-4B": ("Karpo-Decision 4B", "Qwen3.5 4B · ~3.19 GB VRAM (4-bit NF4) · ~97 ms"),
    "laya-typed-decisions": ("Laya Typed Decisions (GPU)", "ModernBERT FP16 · ~850 MB VRAM"),
    "laya-multilingual": ("Laya Multilingual (GPU)", "mmBERT 100+ idiomas FP16 · ~650 MB VRAM"),
}

PREDETERMINADA: dict[str, Any] = {
    "activo": True,
    "modelo_id": "",            # "" = automático (gpu/<predeterminado> o npu/<primero>)
    "modo": "priorizar",        # apagado | asistir (solo si las reglas no reconocen) | priorizar (el modelo manda; las reglas suman evidencia)
    "dispositivo": "cuda",      # npu | cuda | cpu | auto
    "cuantizacion": "auto",     # auto | 4bit | bf16 (aplica a Karpo en GPU)
    "umbral": 0.30,             # seguridad mínima para usar su elección (6 opciones: el azar da 0.17)
    "en_chat": True, "en_trabajo": True, "en_api": True, "en_mascota": True,
    "precargar": True,
    "idle_timeout_s": 600,      # segundos sin uso antes de descargar el worker (0 = nunca descargar)
}

_CACHE_MAX_DECISION = 512
_CACHE_TTL_DECISION = 300.0
_CACHE_LOCK_DECISION = threading.Lock()
_DECISION_RAM_CACHE: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()
_RAG_DECISION_RAM_CACHE: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()


def _decision_cache_clear() -> None:
    with _CACHE_LOCK_DECISION:
        _DECISION_RAM_CACHE.clear()
        _RAG_DECISION_RAM_CACHE.clear()


def _decision_cache_key(prefix: str, texto: str, contexto: str, *extra: Any) -> tuple[Any, ...]:
    conf = leer_config()
    return (
        prefix,
        conf.get("modelo_id") or "",
        conf.get("modo") or "",
        conf.get("dispositivo") or "",
        id(MOTOR.__dict__.get("decidir")),
        id(type(MOTOR).__dict__.get("decidir")),
        *extra,
        texto[:1500],
        contexto[-800:],
    )


def _decision_cache_get(cache: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]],
                        key: tuple[Any, ...]) -> dict[str, Any] | None:
    ahora = time.monotonic()
    with _CACHE_LOCK_DECISION:
        item = cache.get(key)
        if not item:
            return None
        ts, val = item
        if ahora - ts > _CACHE_TTL_DECISION:
            cache.pop(key, None)
            return None
        cache.move_to_end(key)
        return dict(val)


def _decision_cache_put(cache: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]],
                        key: tuple[Any, ...], val: dict[str, Any]) -> None:
    with _CACHE_LOCK_DECISION:
        cache[key] = (time.monotonic(), dict(val))
        cache.move_to_end(key)
        while len(cache) > _CACHE_MAX_DECISION:
            cache.popitem(last=False)


def _precalentar_pesos_decision(carpeta: Path) -> None:
    if not carpeta.is_dir():
        return
    candidatos = [p for ext in ("*.bin", "*.safetensors", "*.onnx", "*.gguf") for p in carpeta.glob(ext)]
    for ruta in candidatos[:4]:
        gpu_ram_tuner.precalentar_archivo_dram(ruta, async_bg=True)

def _modo_fast() -> bool:
    return os.environ.get("MATICK_FAST_MODE") == "1"

# Especialistas del Enrutador. Descripciones en inglés: la cabeza se entrenó con esquemas en inglés
# (con instrucciones en español acertó 9/18 frente a 11/18 en inglés).
AGENTES = {
    "conversacion": "casual chat: greetings, thanks, small talk, sharing something personal",
    "razonamiento": "explain a topic in depth, analyze, compare, plan or solve a problem",
    "trabajo": ("do an action on the computer or home: open apps, play music, files, Excel/PDF documents, "
                "control or look through the security camera"),
    "codigo": "programming: write, debug, fix or test software source code",
    "multimedia": "find the user's own photos or videos by what appears in them",
    "web": "look up current information on the internet: news, weather, prices, websites",
}
NOMBRES_ES = {"conversacion": "Conversación", "razonamiento": "Razonamiento", "trabajo": "Trabajo en la PC",
              "codigo": "Programación", "multimedia": "Fotos y videos", "web": "Búsqueda web"}

RAG_DOMINIOS = {
    "matick_capacidades": "questions about Matick Studio LM features, PDF page limits, internal browser, MCP tools, skills, Mini Clare, settings",
    "open_source_mathworks": "GNU Octave software, MathWorks GitHub repositories, MATLAB .m files, Simulink, Jupyter scientific notebooks",
    "juegos": "playing video games, Conquer Online / Conquista, Sudeki, Age of Empires, Steam games, Xbox gamepad, game missions",
    "escrituras": "Bible, Book of Mormon, Quran, Torah, religious verses, prophets, theology, doctrine",
    "pc_dispositivos": "PC RTX 5060 GPU, Intel Core Ultra CPU, NPU, Steren security camera, Android phone Morlet Reloj, Blender 3D, FreeCAD",
    "codigo_desarrollo": "programming code in Python, C#, Java, TypeScript, SQL, debugging server bugs, REST APIs, Claude memory",
    "charla_general": "general everyday conversation, greetings, watching funny dog videos on YouTube, how Windows or general concepts work",
}

ESTRATEGIAS = {
    "usar_habilidad_y_memoria": "an existing saved skill, memory, or past solved incident fits the request: read and follow it first",
    "programar_y_probar": "solve, automate, compute, process files, or verify by writing and running real code in matick_code",
    "investigar_y_aprender": "topic is unfamiliar or needs fresh external facts/docs: research via web browser or files, then save new skill",
    "accion_directa_pc": "direct PC, file, document, camera, audio, or desktop action with built-in tools and real verification",
    "delegar_especialista": "multi-part or domain-specific work suited for breaking into steps or consulting a saved sub-agent",
}

OBJETIVOS = {
    "persistente": ("Substantial multi-step work with several deliverables or verification steps; "
                    "the assistant should keep working until the complete goal is verified."),
    "directa": ("A short, self-contained question or a single simple action that can be finished in one response."),
}

ESTRATEGIAS_GUIA = {
    "usar_habilidad_y_memoria": "Consulta primero las habilidades relevantes (`leer_habilidad`), recuerdos semánticos o `memoria(buscar)` antes de improvisar.",
    "programar_y_probar": "Resuélvelo con código real: usa `matick_code` para scripts/compilación en 8 lenguajes (Python, Node/TS, C#, Java, SQL, PowerShell 7.7, CMD) o `matick_code_agente` (Matick Code.exe v2.0) para ingeniería multi-archivo con modo Plan, sesiones SQLite, puntos de control /deshacer y pruebas verificables.",
    "investigar_y_aprender": "Investiga primero con `navegador` / `buscar_en_archivos` / `preguntar_a_carpeta`; cuando domines y compruebes el procedimiento, guárdalo con `aprender_habilidad`.",
    "accion_directa_pc": "Ejecuta directamente con las herramientas locales del equipo (archivos, documentos, cámara, multimedia o escritorio) y verifica el resultado real.",
    "delegar_especialista": "Divide en pasos con `plan_tareas` y apóyate en un sub-agente relevante con `delegar_subagente` (o crea uno si conviene reutilizarlo).",
}

RECUPERACIONES = {
    "cambiar_a_matick_code": "the tool command failed or lacks capability; implement and verify a clean Python or Node/C# solution using matick_code",
    "consultar_habilidad_o_memoria": "check saved skills, semantic memories, or project files for the right procedure or past working fix",
    "investigar_web_o_rutas": "search local folders/files for exact paths or search the web browser for documentation and a working method",
    "corregir_parametros": "keep the same tool but fix wrong arguments, quotes, JSON shape, language, or file path based on the error message",
    "delegar_o_aprender": "consult a specialist sub-agent or break down and save a verified workflow skill after testing an alternative",
}

RECUPERACIONES_GUIA = {
    "cambiar_a_matick_code": "Pivota a `matick_code` (script directo en Python/PowerShell/Node) o a `matick_code_agente` (Matick Code.exe v2.0 con diagnóstico, revisión y edición con checkpoints) para resolver y verificar la causa raíz sin repetir el fallo.",
    "consultar_habilidad_o_memoria": "Revisa `leer_habilidad`, `memoria(accion='buscar')` o `preguntar_a_carpeta` para ver cómo se resolvió antes o qué convención aplica.",
    "investigar_web_o_rutas": "Verifica las rutas reales con `listar_carpeta`/`buscar_archivos`, o investiga la solución con `navegador` antes de reintentar.",
    "corregir_parametros": "Lee exactamente qué parámetro falló (ruta entre comillas, lenguaje correcto, ruta válida dentro del proyecto) y corrígelo antes de reintentar.",
    "delegar_o_aprender": "Consulta a un especialista con `delegar_subagente` o arma el procedimiento por pasos y, al verificar que funciona, guárdalo con `aprender_habilidad`.",
}


def _archivo_config() -> Path:
    nombre = "modelo-decision-fast.json" if _modo_fast() else "modelo-decision.json"
    return RAIZ / "datos" / "configuracion" / nombre


def leer_config() -> dict[str, Any]:
    conf = dict(PREDETERMINADA)
    if _modo_fast():
        conf["dispositivo"] = "auto"
    try:
        guardada = json.loads(_archivo_config().read_text(encoding="utf-8"))
        if isinstance(guardada, dict):
            conf.update({k: guardada[k] for k in PREDETERMINADA if k in guardada})
    except (OSError, ValueError):
        pass
    if _modo_fast() and conf["dispositivo"] == "cpu":
        conf["dispositivo"] = "auto"
    return conf


def _peso_carpeta_gb(ruta: Path) -> float:
    total = sum(f.stat().st_size for f in ruta.iterdir() if f.is_file() and not f.name.endswith(".incomplete"))
    return round(total / float(1024 ** 3), 2)


def _gpu_carpeta_valida(d: Path) -> bool:
    if not d.is_dir():
        return False
    idx = d / "model.safetensors.index.json"
    if idx.is_file():
        try:
            wmap = json.loads(idx.read_text(encoding="utf-8")).get("weight_map") or {}
            shards = set(wmap.values())
            if not shards or any(not (d / s).is_file() or (d / s).stat().st_size < 1_000_000 for s in shards):
                return False
        except (OSError, ValueError, TypeError):
            return False
    elif not (d / "model.safetensors").is_file():
        return False
    return (d / "config.json").is_file() or (d / "decision_config.json").is_file() or (d / "rl_agent_config.json").is_file()


def _npu_carpeta_valida(d: Path) -> bool:
    if not d.is_dir() or not (d / "openvino_model.xml").is_file() or not (d / "openvino_model.bin").is_file():
        return False
    return (
        (d / "decision_config.json").is_file()
        or (d / "rl_agent_config.json").is_file()
        or (d / "eg2_npu_config.json").is_file()
    )


def _ficha_modelo(backend: str, d: Path) -> dict[str, Any]:
    clave = f"{backend}/{d.name}"
    nombre_def = d.name.replace("-npu-ov", "").replace("-", " ").title() + (" (NPU)" if backend == "npu" else "")
    nombre, detalle = _ETIQUETAS_MODELOS.get(d.name, (nombre_def, "Modelo de Decisión en " + ("NPU Intel AI Boost" if backend == "npu" else "GPU CUDA")))
    return {
        "id": clave,
        "carpeta": d.name,
        "ruta": d,
        "backend": backend,
        "dispositivo_req": "npu" if backend == "npu" else "cuda",
        "nombre": nombre,
        "detalle": detalle,
        "gb": _peso_carpeta_gb(d),
    }


def modelos_disponibles() -> list[dict[str, Any]]:
    """Lista ordenada de todos los modelos de Decisión instalados y completos (NPU + GPU)."""
    lista: list[dict[str, Any]] = []
    if CARPETA_NPU.is_dir() and PYTHON_NPU.is_file() and WORKER_NPU.is_file():
        for d in sorted(CARPETA_NPU.iterdir(), key=lambda p: p.name.lower()):
            if _npu_carpeta_valida(d):
                lista.append(_ficha_modelo("npu", d))
    if CARPETA_GPU.is_dir() and PYTHON.is_file() and WORKER.is_file():
        for d in sorted(CARPETA_GPU.iterdir(), key=lambda p: p.name.lower()):
            if _gpu_carpeta_valida(d):
                lista.append(_ficha_modelo("gpu", d))
    return lista


def modelo_activo(conf: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Resuelve la ficha del modelo elegido actualmente o un predeterminado real."""
    c = conf if conf is not None else leer_config()
    lista = modelos_disponibles()
    if not lista:
        return None
    mid = str(c.get("modelo_id") or "").strip()
    disp = str(c.get("dispositivo") or "cuda").lower()
    if _modo_fast() and disp == "cpu":
        disp = "auto"
    if mid:
        encontrado = next((m for m in lista if m["id"] == mid), None)
        if encontrado and (disp != "npu" or encontrado["backend"] == "npu"):
            return encontrado
    if disp == "npu":
        elegido = next((m for m in lista if m["backend"] == "npu"), None)
        return elegido or (next((m for m in lista if m["backend"] == "gpu"), None) if _modo_fast() else None)
    if disp == "cuda":
        elegido = next((m for m in lista if m["backend"] == "gpu"), None)
        return elegido or (next((m for m in lista if m["backend"] == "npu"), None) if _modo_fast() else None)
    if disp == "cpu":
        return next((m for m in lista if m["backend"] == "gpu"), None)
    if _modo_fast():
        return next((m for m in lista if m["backend"] == "npu"), None) or next(
            (m for m in lista if m["backend"] == "gpu"), None)
    pref = next((m for m in lista if m["id"] == "gpu/embeddinggemma-2-ft-typed-decision"), None)
    return pref or next((m for m in lista if m["backend"] == "gpu"), None) or next(
        (m for m in lista if m["backend"] == "npu"), None)


def guardar_config(cambios: dict[str, Any]) -> dict[str, Any]:
    conf = leer_config()
    reiniciar = False
    for k, v in (cambios or {}).items():
        if k not in PREDETERMINADA:
            continue
        if k == "modo" and v not in ("apagado", "asistir", "priorizar"):
            raise ValueError("modo debe ser apagado, asistir o priorizar")
        if k == "dispositivo" and v not in ("npu", "cuda", "cpu", "auto"):
            raise ValueError("dispositivo debe ser npu, cuda, cpu o auto")
        if _modo_fast() and k == "dispositivo" and v == "cpu":
            raise ValueError("Matick Studio LM Fast no permite usar la CPU para el Modelo de Decisión.")
        if k == "cuantizacion" and v not in ("auto", "4bit", "bf16"):
            raise ValueError("cuantizacion debe ser auto, 4bit o bf16")
        if k == "modelo_id":
            v = str(v or "").strip()
            if v:
                disponibles = {m["id"]: m for m in modelos_disponibles()}
                if v not in disponibles:
                    raise ValueError(f"Ese modelo de Decisión no está instalado: {v}")
                conf["dispositivo"] = disponibles[v]["dispositivo_req"]
            reiniciar = True
        if k == "umbral":
            v = min(0.95, max(0.17, float(v)))
        elif k == "idle_timeout_s":
            v = max(0, min(86400, int(v)))
        elif isinstance(PREDETERMINADA[k], bool):
            v = v is True
        if conf.get(k) != v:
            if k in ("dispositivo", "cuantizacion", "modelo_id", "activo"):
                reiniciar = True
            conf[k] = v
    if conf["dispositivo"] == "npu" and not any(
        m["backend"] == "npu" for m in modelos_disponibles()
    ):
        raise ValueError("No hay un modelo de Decisión NPU instalado; se conservó la configuración anterior.")
    if "dispositivo" in (cambios or {}) and "modelo_id" not in (cambios or {}):
        # Si cambió solo el dispositivo (p. ej. de GPU a NPU en el select), alinear modelo si no coincide.
        cur = modelo_activo(conf)
        objetivo_backend = "npu" if conf["dispositivo"] == "npu" else "gpu"
        if (cur and conf["dispositivo"] in ("npu", "cuda")
                and (cur["backend"] != objetivo_backend or conf.get("modelo_id") != cur["id"])):
            cand = next((m for m in modelos_disponibles() if m["backend"] == objetivo_backend), None)
            if cand:
                conf["modelo_id"] = cand["id"]
                reiniciar = True
    ruta = _archivo_config()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)
    _decision_cache_clear()
    if reiniciar or not conf["activo"] or conf["modo"] == "apagado":
        MOTOR.detener()
        if not conf["activo"] or conf["modo"] == "apagado":
            MOTOR.estado["ultima"] = None
    if conf["activo"] and conf["modo"] != "apagado" and (conf["precargar"] or reiniciar):
        MOTOR.iniciar()
    return conf


def seleccionar_modelo(modelo_id: str) -> dict[str, Any]:
    """Cambia de inmediato al modelo indicado (NPU o GPU) y lo precarga en segundo plano."""
    conf = guardar_config({"modelo_id": modelo_id, "activo": True})
    return estado(conf)


def instalado() -> bool:
    return bool(modelos_disponibles())


LIMITE_RESPUESTA_S = 4.0   # una decisión normal tarda ~45-200 ms; más de 4 s es que el proceso se trabó


def _leer_linea(proc: subprocess.Popen, limite: float) -> str | None:
    """readline() con límite de tiempo (en Windows las tuberías no admiten timeout). None = no contestó a tiempo."""
    caja: dict[str, Any] = {}

    def _leer() -> None:
        try:
            caja["linea"] = proc.stdout.readline()
        except (OSError, ValueError) as exc:
            caja["error"] = exc

    hilo = threading.Thread(target=_leer, name="decision-lectura", daemon=True)
    hilo.start()
    hilo.join(limite)
    if hilo.is_alive():
        return None
    if "error" in caja:
        raise caja["error"]
    return caja.get("linea", "")


class _Motor:
    """Un solo proceso activo del Modelo de Decisión (GPU CUDA o NPU OpenVINO)."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._arrancando = False
        self._gen = 0
        self._id = 0
        self._ultimo_uso = 0.0
        self._reaper_iniciado = False
        self.estado: dict[str, Any] = {
            "cargado": False, "cargando": False, "error": "", "dispositivo": "",
            "modelo_id": "", "modelo_nombre": "", "backend": "", "cuant_4bit": False,
            "vram_mb": 0, "carga_s": 0.0, "llamadas": 0, "ms_ultimo": 0.0,
            "ms_promedio": 0.0, "ultimo": 0.0, "usando": False, "ultima": None,
        }

    def _asegurar_reaper(self) -> None:
        if self._reaper_iniciado:
            return
        self._reaper_iniciado = True

        def _vigilar_inactividad() -> None:
            while True:
                time.sleep(45.0)
                if not self.estado.get("cargado") or self.estado.get("usando"):
                    continue
                try:
                    idle_s = int(leer_config().get("idle_timeout_s", 600) or 0)
                except (ValueError, TypeError):
                    idle_s = 600
                if idle_s <= 0 or self._ultimo_uso <= 0:
                    continue
                if (time.monotonic() - self._ultimo_uso) >= idle_s:
                    self.detener()
                    envivo.registrar(
                        "aviso",
                        "Modelo de Decisión descargado tras %d min sin uso (volverá solo cuando haga falta)."
                        % max(1, idle_s // 60),
                    )

        threading.Thread(target=_vigilar_inactividad, name="modelo-decision-idle", daemon=True).start()

    def iniciar(self) -> None:
        """Arranca el proceso en segundo plano (no bloquea)."""
        if self.estado["cargado"] or self._arrancando or not instalado():
            return
        self._arrancando = True
        gen = self._gen
        threading.Thread(target=self._arrancar, args=(gen,), name="modelo-decision", daemon=True).start()

    def _arrancar(self, gen: int) -> None:
        conf = leer_config()
        ficha = modelo_activo(conf)
        if not ficha:
            error = (
                "Fast requiere un modelo de Decisión disponible para GPU CUDA o NPU Intel AI Boost; no se usará la CPU."
                if _modo_fast()
                else ("No hay un modelo de Decisión NPU instalado." if conf.get("dispositivo") == "npu"
                      else "No hay modelos de Decisión instalados para el acelerador elegido.")
            )
            self.estado.update(cargando=False, error=error)
            self._arrancando = False
            return

        candidatas = [ficha]
        if _modo_fast() and ficha["backend"] == "npu":
            gpu = next((m for m in modelos_disponibles() if m["backend"] == "gpu"), None)
            if gpu:
                candidatas.append(gpu)
        errores: list[str] = []
        for ficha in candidatas:
            if gen != self._gen:
                return
            self.estado.update(
                cargando=True, error="", modelo_id=ficha["id"],
                modelo_nombre=ficha["nombre"], backend=ficha["backend"],
            )
            proc: subprocess.Popen | None = None
            try:
                _precalentar_pesos_decision(Path(ficha["ruta"]))
                if ficha["backend"] == "npu":
                    env = gpu_ram_tuner.configurar_cache_dram_nvme(
                        RAIZ,
                        dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"),
                    )
                    cmd = [str(PYTHON_NPU), "-X", "utf8", "-I", str(WORKER_NPU), str(ficha["ruta"])]
                else:
                    env = gpu_ram_tuner.configurar_cache_dram_nvme(
                        RAIZ,
                        dict(
                            os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                            PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
                            HF_HOME=str(RAIZ / "runtime" / "aprendizaje-local" / "cache" / "hf"),
                        ),
                    )
                    disp = "cuda" if _modo_fast() else (
                        conf["dispositivo"] if conf["dispositivo"] in ("cuda", "cpu", "auto") else "cuda")
                    cmd = [str(PYTHON), "-X", "utf8", str(WORKER), str(ficha["ruta"]), disp, conf.get("cuantizacion", "auto")]
                proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", bufsize=1, env=env, creationflags=_SIN_VENTANA,
                )
                primera = json.loads(proc.stdout.readline() or "{}")
                if not primera.get("listo"):
                    raise RuntimeError(primera.get("error") or "el proceso del modelo terminó sin decir por qué")
                if _modo_fast():
                    esperado = "npu" if ficha["backend"] == "npu" else "cuda"
                    if primera.get("dispositivo") != esperado:
                        raise RuntimeError("Fast exige %s para Decisión; el worker informó %s." % (
                            esperado.upper(), primera.get("dispositivo") or "sin dispositivo"))
                if gen != self._gen:
                    try:
                        proc.stdin.write('{"salir": true}\n')
                        proc.stdin.flush()
                        proc.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
                        proc.kill()
                    return
                with self._lock:
                    if gen != self._gen:
                        proc.kill()
                        return
                    self._proc = proc
                disp_real = str(primera.get("dispositivo") or ficha["backend"])
                self.estado.update(
                    cargado=True, dispositivo=disp_real,
                    cargando=False,
                    vram_mb=int(primera.get("vram_mb") or 0),
                    carga_s=float(primera.get("carga_s") or 0.0),
                    cuant_4bit=bool(primera.get("cuant_4bit")),
                    modelo_id=ficha["id"], modelo_nombre=ficha["nombre"], backend=ficha["backend"],
                )
                self._arrancando = False
                self._ultimo_uso = time.monotonic()
                self._asegurar_reaper()
                if disp_real == "npu":
                    lugar = "la NPU (Intel AI Boost, 0 MB VRAM)"
                elif disp_real == "cuda":
                    extra = " · 4-bit" if primera.get("cuant_4bit") else ""
                    lugar = f"la tarjeta de video ({primera.get('vram_mb', 0)} MB de VRAM{extra})"
                else:
                    lugar = "el procesador"
                if errores:
                    envivo.registrar("aviso", "Fast no pudo iniciar Decisión en NPU; se usará GPU CUDA.")
                envivo.registrar("aviso", "Modelo de Decisión «%s» listo en %s (%.1f s)." % (
                    ficha["nombre"], lugar, float(primera.get("carga_s") or 0.0)))
                return
            except Exception as exc:  # noqa: BLE001 - agota aceleradores disponibles sin recurrir a CPU
                errores.append("%s: %s" % (ficha["backend"].upper(), str(exc)[:220]))
                if proc and proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
        if gen == self._gen:
            self.estado.update(cargado=False, cargando=False, error=" | ".join(errores)[:300])
            self._arrancando = False

    def detener(self) -> None:
        self._gen += 1
        self._arrancando = False
        with self._lock:
            proc, self._proc = self._proc, None
        self.estado.update(cargado=False, cargando=False, dispositivo="", vram_mb=0, cuant_4bit=False)
        if proc:
            try:
                if proc.poll() is None:
                    try:
                        if proc.stdin:
                            proc.stdin.write('{"salir": true}\n')
                            proc.stdin.flush()
                        proc.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired, ValueError):
                        proc.kill()
                        proc.wait(timeout=2)
            finally:
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream:
                        try:
                            stream.close()
                        except OSError:
                            pass

    def decidir(self, state: Any, questions: dict[str, Any], workflow: str = "",
                espera: float = 5.0) -> dict[str, Any] | None:
        """Respuestas tipadas, o None si el modelo no está listo (no espera a que cargue)."""
        if not self.estado["cargado"]:
            self.iniciar()
            return None
        if not self._lock.acquire(timeout=espera):
            return None
        reiniciar = False
        self.estado["usando"] = True
        try:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                self.estado.update(cargado=False, error="el proceso del modelo se cerró")
                self._proc = None
                return None
            self._id += 1
            proc.stdin.write(json.dumps({"id": self._id, "state": state, "questions": questions, "workflow": workflow},
                                        ensure_ascii=False) + "\n")
            proc.stdin.flush()
            linea = _leer_linea(proc, LIMITE_RESPUESTA_S)
            if linea is None:
                # Se trabó: no dejamos a Matick esperando. Se cierra el proceso y se recarga en segundo plano;
                # mientras, deciden las reglas.
                self._proc = None
                try:
                    proc.kill()
                except OSError:
                    pass
                self.estado.update(cargado=False, error="no respondió en %.0f s; se recarga" % LIMITE_RESPUESTA_S)
                envivo.registrar("aviso", "Modelo de Decisión: no respondió en %.0f s; deciden las reglas mientras se recarga."
                                 % LIMITE_RESPUESTA_S)
                reiniciar = True
                return None
            res = json.loads(linea or "{}")
        except (OSError, ValueError) as exc:
            self.estado.update(error=str(exc)[:300])
            return None
        finally:
            self.estado["usando"] = False
            self._lock.release()
            if reiniciar:
                self.iniciar()
        if not res.get("ok"):
            self.estado["error"] = res.get("error", "")
            return None
        n = self.estado["llamadas"] + 1
        ms = float(res.get("ms") or 0)
        self._ultimo_uso = time.monotonic()
        self.estado.update(llamadas=n, ms_ultimo=ms, ultimo=time.time(), error="",
                           ms_promedio=round(((self.estado["ms_promedio"] * (n - 1)) + ms) / n, 1))
        return {"answers": res.get("answers") or {}, "ms": ms}


MOTOR = _Motor()


def precalentar() -> None:
    conf = leer_config()
    if conf["activo"] and conf["precargar"] and conf["modo"] != "apagado":
        MOTOR.iniciar()


_APPS_PROPIAS = {"matick-studio-lm", "windows-dx12", "matick-chat", "matick-codex"}


def canal(actor: str, trabajo: bool, mascota: bool) -> str:
    """chat | trabajo | api | mascota: de dónde llega el mensaje (para los interruptores de Configuración → Modelos)."""
    if mascota:
        return "mascota"
    if actor not in _APPS_PROPIAS:
        return "api"
    return "trabajo" if trabajo else "chat"


def activo_para(canal_msg: str) -> bool:
    conf = leer_config()
    if not conf["activo"] or conf["modo"] == "apagado" or not instalado():
        return False
    return bool(conf.get("en_" + canal_msg, False))


def enrutar(texto: str, contexto: str = "", *, evaluar_objetivo: bool = False) -> dict[str, Any] | None:
    """Probabilidad del especialista y, opcionalmente, de si Trabajo requiere Objetivo persistente."""
    texto = str(texto or "").strip()
    if not texto:
        return None
    cache_key = _decision_cache_key("route", texto, contexto, bool(evaluar_objetivo))
    cached = _decision_cache_get(_DECISION_RAM_CACHE, cache_key)
    if cached is not None:
        return cached
    estado = {"user message": texto[:1500]}
    if contexto.strip():
        estado["previous messages"] = contexto[-800:]
    preguntas = {"agente": {"type": "choice", "instructions": "Which assistant should handle this user message?",
                            "criteria": AGENTES}}
    if evaluar_objetivo:
        preguntas["objetivo"] = {
            "type": "choice",
            "instructions": "Should this work request be tracked as a persistent objective until all deliverables are complete and verified?",
            "criteria": OBJETIVOS,
        }
    res = MOTOR.decidir(estado, preguntas, workflow="agent_routing", espera=0.8)
    if not res or "agente" not in res["answers"]:
        return None
    a = res["answers"]["agente"]
    probs = {k: round(float(v), 4) for k, v in sorted(a["probabilities"].items(), key=lambda kv: -kv[1])}
    salida = {"tipo": a["label"], "confianza": round(float(a["confidence"]), 4), "probabilidades": probs,
              "ms": res["ms"], "motor": MOTOR.estado.get("modelo_nombre") or MOTOR.estado.get("modelo_id") or NOMBRE}
    decision_obj = (res.get("answers") or {}).get("objetivo")
    if evaluar_objetivo and isinstance(decision_obj, dict):
        probs_obj = {k: round(float(v), 4) for k, v in sorted(
            (decision_obj.get("probabilities") or {}).items(), key=lambda kv: -kv[1])}
        salida["objetivo"] = {
            "requerido": decision_obj.get("label") == "persistente",
            "confianza": round(float(decision_obj.get("confidence") or 0.0), 4),
            "probabilidades": probs_obj,
        }
    _decision_cache_put(_DECISION_RAM_CACHE, cache_key, salida)
    return dict(salida)


def seleccionar_rag(texto: str, contexto: str = "") -> dict[str, Any] | None:
    """Estima en ~45 ms qué dominio de conocimiento RAG aplica a la petición."""
    texto = str(texto or "").strip()
    if not texto:
        return None
    cache_key = _decision_cache_key("rag", texto, contexto)
    cached = _decision_cache_get(_RAG_DECISION_RAM_CACHE, cache_key)
    if cached is not None:
        return cached
    estado = {"user message": texto[:1500]}
    if contexto.strip():
        estado["previous messages"] = contexto[-600:]
    res = MOTOR.decidir(
        estado,
        {"rag_domain": {"type": "choice",
                        "instructions": "Which local knowledge domain should Matick search to answer this user message?",
                        "criteria": RAG_DOMINIOS}},
        workflow="rag_routing",
        espera=1.2,
    )
    if not res or "rag_domain" not in res["answers"]:
        return None
    a = res["answers"]["rag_domain"]
    probs = {k: round(float(v), 4) for k, v in sorted(a["probabilities"].items(), key=lambda kv: -kv[1])}
    salida = {"dominio": a["label"], "confianza": round(float(a["confidence"]), 4), "probabilidades": probs,
              "ms": res["ms"], "motor": MOTOR.estado.get("modelo_nombre") or MOTOR.estado.get("modelo_id") or NOMBRE}
    _decision_cache_put(_RAG_DECISION_RAM_CACHE, cache_key, salida)
    return dict(salida)


def anunciar(decision: dict[str, Any], usada: bool, motivo: str, final: str) -> None:
    """Deja la decisión en «En vivo» (la tarjeta del panel la pinta con sus barras)."""
    MOTOR.estado["ultima"] = {**decision, "usada": usada, "motivo": motivo, "final": final, "t": time.time()}
    top = ", ".join("%s %d %%" % (NOMBRES_ES.get(k, k), round(v * 100)) for k, v in list(decision["probabilidades"].items())[:3])
    envivo.registrar("aviso", "Modelo de Decisión (%.0f ms): %s. %s" % (decision["ms"], top, motivo),
                     {"decision": MOTOR.estado["ultima"]})


GUIA_SISTEMA = (
    "\n\n[Modelo de Decisión de Matick] Matick tiene un modelo local de decisiones rápidas (en GPU RTX 5060 o NPU "
    "Intel AI Boost, `choice`/`score`/`noul`). Antes de tu turno estima la intención del mensaje y lo verás como "
    "«[Modelo de Decisión] Intención estimada…» con porcentajes: tómalo como pista, no como orden. En Trabajo también "
    "puedes llamar `decidir_opciones` para elegir entre opciones cerradas, contestar sí/no o calificar en niveles con probabilidades.\n")


def contexto_sistema(decision: dict[str, Any] | None, final_nombre: str) -> str:
    """Línea para el mensaje de sistema: cómo interpretar la decisión (Chat, Trabajo, API y Mascota)."""
    if not decision:
        return ""
    top = ", ".join("%s %d %%" % (NOMBRES_ES.get(k, k), round(v * 100)) for k, v in list(decision["probabilidades"].items())[:3])
    return ("\n\n[Modelo de Decisión] Intención estimada de este mensaje: %s. Atiende: %s. Es una estimación rápida "
            "(toma el contexto real primero): úsala como pista para entender qué se pide, no como orden; si el mensaje "
            "dice otra cosa, haz caso al mensaje. No la menciones salvo que pregunten cómo decidiste.\n" % (top, final_nombre))


def _serializar_ficha(m: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": m["id"],
        "carpeta": m["carpeta"],
        "backend": m["backend"],
        "nombre": m["nombre"],
        "detalle": m["detalle"],
        "gb": m["gb"],
        "carpeta_rel": str(m["ruta"].relative_to(RAIZ)),
    }


def estado(conf_override: dict[str, Any] | None = None) -> dict[str, Any]:
    conf = conf_override if conf_override is not None else leer_config()
    e = dict(MOTOR.estado)
    todos = modelos_disponibles()
    ficha = modelo_activo(conf)
    cargado_id = e.get("modelo_id") or (ficha["id"] if ficha else "")
    ficha_mostrar = next((m for m in todos if m["id"] == cargado_id), None) or ficha
    serializados = [_serializar_ficha(m) for m in todos]
    e.update(
        instalado=bool(todos),
        modelo_id=ficha["id"] if ficha else "",
        nombre=(ficha_mostrar["nombre"] if ficha_mostrar else NOMBRE),
        resumen=(ficha_mostrar["detalle"] if ficha_mostrar else RESUMEN),
        backend=(ficha_mostrar["backend"] if ficha_mostrar else ""),
        config=conf,
        carpeta=(str(ficha_mostrar["ruta"].relative_to(RAIZ)) if ficha_mostrar else str(CARPETA_MODELO.relative_to(RAIZ))),
        modelos=serializados,
        modelos_gpu=[x for x in serializados if x["backend"] == "gpu"],
        modelos_npu=[x for x in serializados if x["backend"] == "npu"],
        usando=bool(e.get("usando")),
        hace=round(time.time() - e["ultimo"]) if e.get("ultimo") else None,
    )
    if conf.get("dispositivo") == "npu" and not any(m["backend"] == "npu" for m in todos):
        e["error"] = e.get("error") or "No hay un modelo de Decisión NPU instalado; no se usará otro acelerador."
    return e


_CACHE_DECISION: "dict[str, tuple[float, dict[str, Any]]]" = {}
_CACHE_DECISION_TTL = 600.0


def _decidir_con_respaldo(server: Any, entrada_txt: str, state: dict[str, Any],
                          qid: str, instruccion: str, criterios: dict[str, str],
                          workflow: str, espera: float = 1.2) -> dict[str, Any] | None:
    """Usa EmbeddingGemma 2 Typed Decision (~45 ms GPU) y cae a decisiones.evaluar si no está listo.
    2026-11-24: la misma pregunta con el mismo estado se responde desde caché (10 min) sin volver a la NPU/GPU."""
    import hashlib as _hl
    import time as _t
    clave = _hl.sha256(json.dumps([qid, workflow, state, sorted(criterios)], ensure_ascii=False, sort_keys=True,
                                  default=str).encode("utf-8")).hexdigest()
    hit = _CACHE_DECISION.get(clave)
    if hit and _t.time() - hit[0] < _CACHE_DECISION_TTL:
        return dict(hit[1], ms=0.0, cache=True)
    r = _decidir_sin_cache(server, entrada_txt, state, qid, instruccion, criterios, workflow, espera)
    if r:
        if len(_CACHE_DECISION) > 256:
            for k in sorted(_CACHE_DECISION, key=lambda k: _CACHE_DECISION[k][0])[:64]:
                _CACHE_DECISION.pop(k, None)
        _CACHE_DECISION[clave] = (_t.time(), dict(r))
    return r


def _decidir_sin_cache(server: Any, entrada_txt: str, state: dict[str, Any],
                       qid: str, instruccion: str, criterios: dict[str, str],
                       workflow: str, espera: float = 1.2) -> dict[str, Any] | None:
    if MOTOR.estado.get("cargado") or (activo_para("trabajo") and instalado()):
        res = MOTOR.decidir(state, {qid: {"type": "choice", "instructions": instruccion, "criteria": criterios}},
                            workflow=workflow, espera=espera)
        if res and qid in res.get("answers", {}):
            a = res["answers"][qid]
            probs = {k: round(float(v), 4) for k, v in sorted(a["probabilities"].items(), key=lambda kv: -kv[1])}
            return {"opcion": a["label"], "confianza": round(float(a["confidence"]), 4),
                    "probabilidades": probs, "ms": res["ms"],
                    "motor": MOTOR.estado.get("modelo_nombre") or MOTOR.estado.get("modelo_id") or NOMBRE}
    if server is not None:
        try:
            from . import decisiones
            ev = decisiones.evaluar(server, {
                "input": entrada_txt[:3000],
                "questions": {qid: {"type": "choice", "instructions": instruccion, "criteria": criterios}},
            })
            d = (ev.get("decisions") or {}).get(qid)
            if d:
                probs = {k: round(float(v), 4) for k, v in sorted((d.get("probabilities") or {}).items(), key=lambda kv: -kv[1])}
                return {"opcion": d.get("top_choice", ""), "confianza": round(float(d.get("confidence") or 0.0), 4),
                        "probabilidades": probs, "ms": ev.get("ms", 0.0), "motor": ev.get("model", "decisions-fallback")}
        except Exception:  # noqa: BLE001
            pass
    return None


def elegir_estrategia(texto: str, contexto: str = "", server: Any = None) -> dict[str, Any] | None:
    """Evalúa con Embedding Decision cuál es el mejor enfoque inicial para resolver el pedido."""
    texto = str(texto or "").strip()
    if not texto:
        return None
    estado = {"user request": texto[:1200]}
    if contexto.strip():
        estado["context summary"] = contexto[-300:]   # menos texto = inferencia más corta en la NPU
    r = _decidir_con_respaldo(
        server,
        (texto + "\n" + contexto)[:2400],
        estado,
        "strategy",
        "Which execution strategy should an autonomous assistant prioritize first to solve this request without failing?",
        ESTRATEGIAS,
        workflow="strategy_planning",
        espera=1.0,
    )
    if r:
        r["guia"] = ESTRATEGIAS_GUIA.get(r["opcion"], "")
    return r


def decidir_recuperacion(pedido: str, herramienta: str, error_txt: str,
                       intentos_previos: int = 1, server: Any = None) -> dict[str, Any] | None:
    """Ante un fallo técnico o negativa, elige la mejor estrategia alternativa para lograr un resultado."""
    estado = {
        "goal": str(pedido or "")[:800],
        "failed tool": str(herramienta or "")[:80],
        "error observed": str(error_txt or "")[:600],
        "previous failures": str(max(1, int(intentos_previos))),
    }
    entrada_fb = f"Goal: {estado['goal']}\nFailed tool: {estado['failed tool']}\nError: {estado['error observed']}"
    r = _decidir_con_respaldo(
        server,
        entrada_fb,
        estado,
        "recovery",
        "The tool failed or the model got stuck. Which next action best overcomes the obstacle to achieve the user goal?",
        RECUPERACIONES,
        workflow="error_recovery",
        espera=1.0,
    )
    if r:
        r["guia"] = RECUPERACIONES_GUIA.get(r["opcion"], "")
    return r


DECIDIR_TOOL = {"type": "function", "function": {
    "name": "decidir_opciones",
    "description": ("Modelo de Decisión local (~45 ms): elige entre opciones cerradas, contesta sí/no o califica en niveles, "
                    "con probabilidad por opción. Úsalo para decidir qué estrategia o herramienta te conviene más cuando no sepas "
                    "cómo empezar o al atascarte, clasificar o priorizar algo rápido. No sirve para preguntas abiertas."),
    "parameters": {"type": "object", "properties": {
        "contexto": {"type": "string", "description": "Lo que hay que juzgar (texto, datos o situación)."},
        "pregunta": {"type": "string", "description": "La pregunta cerrada, de preferencia en inglés."},
        "tipo": {"type": "string", "enum": ["choice", "noul", "score"], "description": "choice = elegir, noul = sí/no, score = niveles."},
        "opciones": {"type": "object", "description": "choice: {clave: descripción}. score: {\"0\": nivel bajo, \"1\": ...}. noul: omitir.",
                     "additionalProperties": {"type": "string"}},
    }, "required": ["contexto", "pregunta"]}}}


def llamar_herramienta(args: dict[str, Any]) -> dict[str, Any]:
    tipo = str(args.get("tipo") or ("choice" if args.get("opciones") else "noul"))
    q: dict[str, Any] = {"type": tipo if tipo in ("choice", "noul", "score") else "choice",
                         "instructions": str(args.get("pregunta") or "")[:500]}
    if q["type"] != "noul":
        ops = args.get("opciones")
        if not isinstance(ops, dict) or len(ops) < 2:
            return {"content": [{"type": "text", "text": "decidir_opciones necesita «opciones» con al menos 2 entradas para choice o score."}], "isError": True}
        q["criteria"] = {str(k): str(v)[:300] for k, v in list(ops.items())[:50]}
    res = MOTOR.decidir({"context": str(args.get("contexto") or "")[:3000]}, {"q": q}, workflow="matick_tool", espera=8)
    if res is None:
        msg = ("El Modelo de Decisión no está listo (cargando, apagado o no instalado). "
               "Estado: %s" % (MOTOR.estado.get("error") or ("cargando" if MOTOR.estado.get("cargando") else "sin cargar")))
        return {"content": [{"type": "text", "text": msg}], "isError": True}
    a = res["answers"]["q"]
    envivo.registrar("herramienta", "Modelo de Decisión: %s → %s (%d %%, %.0f ms)" % (
        q["instructions"][:80], a["label"], round(a["confidence"] * 100), res["ms"]))
    probs = ", ".join("%s: %.0f %%" % (k, v * 100) for k, v in sorted(a["probabilities"].items(), key=lambda kv: -kv[1]))
    txt = "Respuesta: %s (seguridad %.0f %%). Probabilidades: %s. Tardó %.0f ms." % (
        a["value"], a["confidence"] * 100, probs, res["ms"])
    return {"content": [{"type": "text", "text": txt}], "isError": False}
