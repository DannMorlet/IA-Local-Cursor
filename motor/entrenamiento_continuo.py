"""Entrenamiento incremental, reanudable y explícito de la cabeza de Tal."""
from __future__ import annotations

from contextlib import contextmanager
from contextlib import closing
import uuid
import argparse
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _config():
    cfg_path = Path(os.environ.get("MATICK_LOCAL_CONFIG", ROOT / "matick.local.json"))
    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig")) if cfg_path.is_file() else {}
    def resolve(env, key, default):
        value = os.environ.get(env) or cfg.get(key) or default
        p = Path(value)
        return p.resolve() if p.is_absolute() else (cfg_path.parent / p).resolve()
    models = resolve("MATICK_MODEL_DIR", "modelDir", ROOT / "modelo IA")
    data = resolve("MATICK_DATA_DIR", "dataDir", ROOT / "datos")
    gguf = Path(os.environ.get("MATICK_TAL_GGUF", models / "Tal.gguf")).resolve()
    return gguf, data / "entrenamiento_continuo"


def _sha_archivo(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for bloque in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest()


def _normalizar_pregunta(texto):
    texto = unicodedata.normalize("NFKC", str(texto)).casefold()
    return " ".join(re.sub(r"[¿¡!?.,;:]+", " ", texto).split())


def _dividir_por_pregunta(pares, fraccion_validacion=0.15):
    """Reserva preguntas normalizadas completas para evitar fuga entre train y validación."""
    grupos = {}
    for pregunta, respuesta in pares:
        clave = _normalizar_pregunta(pregunta)
        if clave:
            grupos.setdefault(clave, []).append((pregunta, respuesta))
    if len(grupos) < 4:
        raise ValueError("Se requieren cuatro preguntas distintas como mínimo para separar entrenamiento y evaluación.")
    llaves = sorted(grupos, key=lambda k: hashlib.sha256(k.encode("utf-8")).digest())
    cuenta = max(2, min(len(llaves) - 2, round(len(llaves) * fraccion_validacion)))
    valid_keys = set(llaves[:cuenta])
    train = [par for key in llaves if key not in valid_keys for par in grupos[key]]
    # Una respuesta por pregunta reservada evita que preguntas repetidas inflen el puntaje.
    valid = [grupos[key][0] for key in llaves if key in valid_keys]
    return train, valid, len(grupos)


def _dividir_validacion_calidad(pares, minimo_calidad=4):
    """Reserva grupos de preguntas aparte del conjunto usado para elegir el mejor loss."""
    grupos = {}
    for pregunta, respuesta in pares:
        clave = _normalizar_pregunta(pregunta)
        if clave:
            grupos.setdefault(clave, []).append((pregunta, respuesta))
    minimo_calidad = max(2, int(minimo_calidad))
    if len(grupos) < minimo_calidad + 2:
        return list(pares), []
    llaves = sorted(
        grupos,
        key=lambda k: hashlib.sha256(b"tal-calidad-generacion-v1\0" + k.encode("utf-8")).digest(),
    )
    cantidad = max(minimo_calidad, min(len(llaves) - 2, round(len(llaves) * 0.5)))
    calidad_keys = set(llaves[:cantidad])
    validacion_loss = [grupos[key][0] for key in llaves if key not in calidad_keys]
    evaluacion_calidad = [grupos[key][0] for key in llaves if key in calidad_keys]
    return validacion_loss, evaluacion_calidad


def _hash_pares(pares):
    h = hashlib.sha256()
    for pregunta, respuesta in sorted(pares, key=lambda x: (_normalizar_pregunta(x[0]), x[1])):
        h.update(_normalizar_pregunta(pregunta).encode("utf-8") + b"\0")
        h.update(respuesta.encode("utf-8") + b"\n")
    return h.hexdigest()


def _objetivo_cumplido(tiempo_activo, objetivo):
    """Evalúa el límite de duración con el mismo criterio usado por el worker."""
    return float(tiempo_activo) >= float(objetivo)


def _politica_ciclos(cantidad_ejemplos, segundos_objetivo, manifiesto_anterior=None):
    """Fija los bloques y declara que el tiempo activo, no un ciclo, detiene el job."""
    anterior = (manifiesto_anterior or {}).get("politica_ciclos")
    if anterior:
        try:
            max_muestras = int(anterior["muestras_por_bloque"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("El manifiesto no conserva el tamaño de bloque de este trabajo.") from exc
        if max_muestras < 8 or max_muestras > 256:
            raise ValueError("El manifiesto contiene un tamaño de bloque fuera de los límites admitidos.")
    else:
        try:
            max_muestras = int(os.environ.get("MATICK_TRAIN_MAX_SAMPLES", "64"))
        except (TypeError, ValueError) as exc:
            raise ValueError("MATICK_TRAIN_MAX_SAMPLES debe ser un entero entre 8 y 256.") from exc
        max_muestras = max(8, min(256, max_muestras))
    cantidad_ejemplos = int(cantidad_ejemplos)
    segundos_objetivo = float(segundos_objetivo)
    if cantidad_ejemplos < 1 or not math.isfinite(segundos_objetivo) or segundos_objetivo < 1:
        raise ValueError("La política de ciclos necesita ejemplos y un límite de tiempo activo válido.")
    tamanos = [min(max_muestras, cantidad_ejemplos - inicio)
               for inicio in range(0, cantidad_ejemplos, max_muestras)]
    politica = {
        "version": 1,
        "algoritmo": "bloques-aleatorios-con-reemplazo-v1",
        "muestras_por_bloque": max_muestras,
        "pasos_por_bloque": [max(32, 2 * tamano) for tamano in tamanos],
        "max_ciclos": None,
        "detener_por": "segundos_activos",
        "segundos_activos_maximos": segundos_objetivo,
    }
    if anterior and anterior != politica:
        raise ValueError("La política de ciclos de este trabajo difiere de la guardada; no se reanudó con otra configuración.")
    return politica


def _pares_aprobados(meta, sha, carpeta_datos):
    from motor.lecciones import asegurar_estado_lecciones

    corpus = json.loads(meta.get("tal.corpus_jsonl", "[]"))
    por_pregunta = {}
    cantidad_corpus = 0
    for x in corpus:
        pregunta, respuesta = x.get("pregunta"), x.get("respuesta")
        if isinstance(pregunta, str) and isinstance(respuesta, str) and pregunta.strip() and respuesta.strip():
            por_pregunta.setdefault(_normalizar_pregunta(pregunta), []).append(
                (pregunta.strip(), respuesta.strip(), "corpus", None))
            cantidad_corpus += 1
    db = Path(carpeta_datos) / "lecciones.sqlite3"
    lecciones_ids = []
    if db.is_file():
        with closing(sqlite3.connect(db, timeout=15)) as con, con:
            tabla = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lecciones'").fetchone()
            if tabla:
                asegurar_estado_lecciones(con)
                filas = con.execute(
                    """SELECT l.pregunta,l.respuesta,e.leccion_id
                       FROM lecciones l JOIN estado_leccion e ON e.sha=l.sha AND e.clave=l.clave
                       WHERE l.sha=? AND e.retirada_en IS NULL ORDER BY l.rowid""",
                    (sha,),
                )
                for pregunta, respuesta, leccion_id in filas:
                    if pregunta.strip() and respuesta.strip():
                        por_pregunta.setdefault(_normalizar_pregunta(pregunta), []).append(
                            (pregunta.strip(), respuesta.strip(), "leccion", leccion_id))

    pares, conflictos = [], 0
    for filas in por_pregunta.values():
        # Las respuestas enseñadas explícitamente por Morlet prevalecen sobre el corpus base.
        seleccion = [f for f in filas if f[2] == "leccion"] or filas
        respuestas = {" ".join(unicodedata.normalize("NFKC", f[1]).casefold().split()) for f in seleccion}
        if len(respuestas) > 1:
            conflictos += 1
            continue
        pregunta, respuesta, fuente, leccion_id = seleccion[-1]
        pares.append((pregunta, respuesta))
        if fuente == "leccion" and leccion_id:
            lecciones_ids.append(leccion_id)
    if len(pares) < 4:
        raise ValueError("No hay suficientes ejemplos aprobados y sin respuestas contradictorias para entrenar.")
    return pares, {"pares_corpus": cantidad_corpus, "lecciones_aprobadas": len(lecciones_ids),
                   "lecciones_ids": sorted(lecciones_ids),
                   "preguntas_conflictivas_omitidas": conflictos}

def _id_valido(job_id):
    return isinstance(job_id, str) and len(job_id) == 32 and all(c in "0123456789abcdef" for c in job_id)


def _job_dir(base, orden):
    relativo = orden.get("directorio_relativo")
    if not relativo:
        return base  # compatibilidad con un trabajo anterior al formato por ID
    destino = (base / relativo).resolve()
    raiz = base.resolve()
    if destino == raiz or raiz not in destino.parents:
        raise ValueError("La carpeta del trabajo debe permanecer dentro de entrenamiento_continuo.")
    return destino


def _leer_orden(base, job_id=None):
    if job_id is not None:
        if not _id_valido(job_id):
            raise ValueError("El identificador del trabajo no es válido.")
        especifica = base / "jobs" / job_id / "orden.json"
        if especifica.is_file():
            return _leer(especifica)
        actual = _leer(base / "orden.json")
        return actual if actual.get("id") == job_id and not actual.get("directorio_relativo") else {}
    return _leer(base / "orden.json")


def _guardar_orden(base, orden, actualizar_actual=False, preservar_control=False):
    with _bloqueo(base / "orden.lock"):
        trabajo = _job_dir(base, orden)
        path = trabajo / "orden.json"
        ultimo = _leer(path)
        if preservar_control and ultimo.get("id") == orden.get("id"):
            orden = {**orden, **{k: ultimo[k] for k in (
                "id", "directorio_relativo", "desea", "segundos_objetivo",
                "idempotencia_sha256", "creado",
                "supervisor_pid", "lanzamiento",
            ) if k in ultimo}}
            orden["secuencia_transicion"] = max(
                int(orden.get("secuencia_transicion", 0)), int(ultimo.get("secuencia_transicion", 0))
            )
        if trabajo != base:
            _guardar(path, orden)
        actual = _leer(base / "orden.json")
        if actualizar_actual or actual.get("id") == orden.get("id") or trabajo == base:
            _guardar(base / "orden.json", orden)


def _leer_estado(base, orden):
    trabajo = _job_dir(base, orden)
    estado = _leer(trabajo / "estado.json")
    if estado.get("id") == orden.get("id"):
        return estado
    actual = _leer(base / "estado.json")
    return actual if actual.get("id") == orden.get("id") else {}


def _guardar_estado(base, orden, estado):
    trabajo = _job_dir(base, orden)
    _guardar(trabajo / "estado.json", estado)
    actual = _leer(base / "orden.json")
    if actual.get("id") == orden.get("id") or trabajo == base:
        _guardar(base / "estado.json", estado)


def _leer(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _guardar(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    for intento in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if intento == 5:
                raise
            time.sleep(.05 * (intento + 1))


def _crear_snapshot_dataset(trabajo, job_id, modelo_base_sha256, pares, conteos):
    """Guarda una sola copia de los ejemplos usados por un trabajo."""
    trabajo = Path(trabajo)
    path = trabajo / "dataset.snapshot.json"
    if path.exists():
        raise FileExistsError("El snapshot del conjunto ya existe y no se puede reemplazar.")
    pares = [(pregunta, respuesta) for pregunta, respuesta in pares]
    if len(pares) < 4 or any(not isinstance(q, str) or not q.strip()
                             or not isinstance(r, str) or not r.strip() for q, r in pares):
        raise ValueError("El snapshot debe contener al menos cuatro ejemplos completos.")
    contenido = {
        "schema": 1,
        "job_id": job_id,
        "modelo_base_sha256": modelo_base_sha256,
        "dataset_sha256": _hash_pares(pares),
        "conteos": conteos,
        "pares": [[pregunta, respuesta] for pregunta, respuesta in pares],
    }
    _guardar(path, contenido)
    return _sha_archivo(path)


def _leer_snapshot_dataset(trabajo, job_id, modelo_base_sha256):
    """Recupera los ejemplos exactos fijados al trabajo y verifica su integridad."""
    path = Path(trabajo) / "dataset.snapshot.json"
    if not path.is_file():
        return None
    try:
        contenido = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("No se pudo leer el snapshot de datos de este trabajo.") from exc
    if not isinstance(contenido, dict):
        raise ValueError("El snapshot de datos está incompleto.")
    if (contenido.get("schema") != 1 or contenido.get("job_id") != job_id
            or contenido.get("modelo_base_sha256") != modelo_base_sha256):
        raise ValueError("El snapshot pertenece a otra versión del trabajo o del modelo base.")
    filas = contenido.get("pares")
    conteos = contenido.get("conteos")
    if not isinstance(filas, list) or not isinstance(conteos, dict):
        raise ValueError("El snapshot de datos está incompleto.")
    if any(not isinstance(fila, list) or len(fila) != 2
           or not all(isinstance(valor, str) and valor.strip() for valor in fila) for fila in filas):
        raise ValueError("El snapshot contiene ejemplos incompletos.")
    pares = [(fila[0], fila[1]) for fila in filas]
    if len(pares) < 4:
        raise ValueError("El snapshot contiene menos de cuatro ejemplos.")
    dataset_sha256 = _hash_pares(pares)
    if contenido.get("dataset_sha256") != dataset_sha256:
        raise ValueError("La huella del snapshot no coincide con sus ejemplos; no se reanudó el trabajo.")
    ids = conteos.get("lecciones_ids", [])
    if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
        raise ValueError("El registro de lecciones del snapshot está incompleto.")
    return pares, conteos, dataset_sha256, _sha_archivo(path)


def _dataset_del_trabajo(trabajo, job_id, modelo_base_sha256, carpeta_datos, meta,
                         manifiesto, crear_snapshot=False):
    snapshot = _leer_snapshot_dataset(trabajo, job_id, modelo_base_sha256)
    if snapshot:
        pares, conteos, dataset_sha, snapshot_sha = snapshot
    else:
        if manifiesto.get("dataset_snapshot_file") and not crear_snapshot:
            raise ValueError("Falta la copia de datos fijada por el manifiesto; no se evaluó otra versión.")
        pares, conteos = _pares_aprobados(meta, modelo_base_sha256, carpeta_datos)
        dataset_sha = _hash_pares(pares)
        if manifiesto.get("dataset_sha256") and manifiesto["dataset_sha256"] != dataset_sha:
            raise ValueError("El conjunto actual no coincide con el manifiesto; no se mezclaron versiones.")
        if ("lecciones_ids" in manifiesto
                and sorted(manifiesto.get("lecciones_ids") or []) != sorted(conteos.get("lecciones_ids") or [])):
            raise ValueError("Cambió la selección de lecciones desde el manifiesto; no se evaluó otra versión.")
        if crear_snapshot:
            _crear_snapshot_dataset(trabajo, job_id, modelo_base_sha256, pares, conteos)
            pares, conteos, dataset_sha, snapshot_sha = _leer_snapshot_dataset(
                trabajo, job_id, modelo_base_sha256,
            )
        else:
            snapshot_sha = None
    if manifiesto.get("dataset_sha256") and manifiesto["dataset_sha256"] != dataset_sha:
        raise ValueError("La copia de datos no coincide con el manifiesto; no se mezclaron versiones.")
    if (manifiesto.get("dataset_snapshot_sha256")
            and manifiesto["dataset_snapshot_sha256"] != snapshot_sha):
        raise ValueError("La huella del archivo de datos guardado no coincide con el manifiesto.")
    if ("lecciones_ids" in manifiesto
            and sorted(manifiesto.get("lecciones_ids") or []) != sorted(conteos.get("lecciones_ids") or [])):
        raise ValueError("Cambió la selección de lecciones desde el manifiesto; no se evaluó otra versión.")
    return pares, conteos, dataset_sha, snapshot_sha


def _pid_vivo(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259)
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def _reloj_activo():
    if os.name == "nt":
        import ctypes
        ticks = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(ticks)):
            return ticks.value / 10_000_000
    return time.monotonic()


def _memoria_disponible_bytes():
    """Devuelve memoria física libre sin añadir dependencias externas."""
    try:
        if os.name == "nt":
            import ctypes

            class _MemoriaEstado(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            estado = _MemoriaEstado()
            estado.dwLength = ctypes.sizeof(_MemoriaEstado)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(estado)):
                return int(estado.ullAvailPhys)
        if hasattr(os, "sysconf") and "SC_AVPHYS_PAGES" in os.sysconf_names:
            return int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return None


def _estimar_bytes_features(rows, hidden_size, factor_seguridad=1.5):
    """Presupuesta activaciones recortadas, objetivos y objetos de Python."""
    if hidden_size <= 0 or factor_seguridad < 1:
        raise ValueError("El tamaño oculto y el factor de seguridad deben ser positivos.")
    bytes_sin_margen = 0
    for _prompt, respuesta in rows:
        longitud = len(respuesta) if isinstance(respuesta, (bytes, bytearray)) else len(str(respuesta).encode("utf-8"))
        pasos = longitud + 1  # token EOS
        bytes_sin_margen += pasos * (int(hidden_size) * 4 + 8)  # float32 + objetivo int64
        bytes_sin_margen += 256  # referencias, lista y metadatos aproximados
    return math.ceil(bytes_sin_margen * factor_seguridad)


def _presupuesto_cache_features(memoria_disponible=None, maximo_mb=None):
    """Limita el cache a 10% de RAM libre y un máximo configurable de 384 MiB."""
    if maximo_mb is None:
        try:
            maximo_mb = int(os.environ.get("MATICK_FEATURE_CACHE_MB", "384"))
        except (TypeError, ValueError):
            maximo_mb = 384
    maximo_mb = max(0, min(4096, int(maximo_mb)))
    limite = maximo_mb * 1024 * 1024
    if memoria_disponible is None:
        memoria_disponible = _memoria_disponible_bytes()
    if memoria_disponible is None:
        return min(limite, 64 * 1024 * 1024)
    return min(limite, max(0, int(memoria_disponible * 0.10)))


@contextmanager
def _bloqueo(path, esperar=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as archivo:
        if archivo.tell() == 0:
            archivo.write(b"0")
            archivo.flush()
        archivo.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(archivo.fileno(), msvcrt.LK_LOCK if esperar else msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BlockingIOError("Otro proceso está atendiendo el entrenamiento.") from exc
            try:
                yield
            finally:
                archivo.seek(0)
                msvcrt.locking(archivo.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(archivo.fileno(), fcntl.LOCK_EX | (0 if esperar else fcntl.LOCK_NB))
            try:
                yield
            finally:
                fcntl.flock(archivo.fileno(), fcntl.LOCK_UN)


def _ocupado(path):
    try:
        with _bloqueo(path, esperar=False):
            return False
    except BlockingIOError:
        return True


def _lanzar(d, accion, job_id=None):
    orden = _leer_orden(d, job_id) if job_id else _leer(d / "orden.json")
    trabajo = _job_dir(d, orden) if orden else d
    trabajo.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    comando = [sys.executable, "-X", "utf8", "-m", "motor.entrenamiento_continuo", accion]
    if job_id:
        comando.extend(("--id", job_id))
    with (trabajo / "worker.log").open("ab") as log:
        return subprocess.Popen(
            comando,
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            close_fds=True, creationflags=flags, start_new_session=os.name != "nt",
        )


def _iniciar_supervisor(base, orden):
    for _ in range(150):
        if not _ocupado(base / "supervisor.lock"):
            proceso = _lanzar(base, "ejecutar", orden["id"])
            orden.update(supervisor_pid=proceso.pid, lanzamiento=time.time())
            _guardar_orden(base, orden, actualizar_actual=True)
            return proceso
        time.sleep(0.1)
    raise RuntimeError("El trabajo anterior todavía está cerrando. Espera unos segundos y vuelve a consultar su estado.")


def _asegurar_supervisor(base, orden):
    trabajo = _job_dir(base, orden)
    for _ in range(150):
        if _ocupado(trabajo / "worker.lock"):
            return
        if not _ocupado(base / "supervisor.lock"):
            _iniciar_supervisor(base, orden)
            return
        time.sleep(0.1)
    raise RuntimeError("No se pudo volver a conectar el entrenador. El checkpoint se conservó; consulta estado y reintenta.")


def _supervisar(job_id=None):
    _, base = _config()
    try:
        with _bloqueo(base / "supervisor.lock", esperar=False):
            fallos = 0
            while True:
                orden = _leer_orden(base, job_id)
                if not orden or orden.get("desea") != "ejecutar":
                    return
                trabajo = _job_dir(base, orden)
                job_id = orden["id"]
                informe = _leer_estado(base, orden)
                if informe.get("id") == job_id and informe.get("estado") in {"completado", "error", "cancelado"}:
                    _anotar_trabajo(base, orden, informe, informe["estado"])
                    return
                if _ocupado(base / "worker_global.lock"):
                    time.sleep(1)
                    continue
                if _ocupado(trabajo / "worker.lock"):
                    time.sleep(1)
                    continue
                hijo = _lanzar(base, "lote", job_id)
                hijo.wait()
                informe = _leer_estado(base, orden)
                orden = _leer_orden(base, job_id)
                if orden.get("desea") != "ejecutar":
                    return
                if informe.get("id") == job_id and informe.get("estado") in {"completado", "error", "cancelado"}:
                    _anotar_trabajo(base, orden, informe, informe["estado"])
                    return
                fallos += 1
                if fallos >= 3:
                    informe.update(id=job_id, estado="error", error="El entrenador se interrumpió tres veces. Se conservó el último avance guardado.")
                    _guardar_estado(base, orden, informe)
                    _anotar_trabajo(base, orden, informe, "error")
                    return
                time.sleep(fallos)
    except BlockingIOError:
        return


def _respuesta(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), flush=True)


def _anotar_trabajo(d, orden, informe, hito, secuencia=None):
    from motor.bitacora import registrar_hito
    import sqlite3
    estado = hito
    if estado == "completado":
        mensaje = (f"Entrenamiento de Tal completado. "
                   f"El último registro contiene {informe.get('pasos', 0)} pasos y "
                   f"{informe.get('tiempo_entrenado_s', 0):.1f} segundos de optimización.")
    elif estado == "error":
        mensaje = (f"El entrenamiento de Tal terminó con error. "
                   f"El último registro contiene {informe.get('pasos', 0)} pasos y "
                   f"{informe.get('tiempo_entrenado_s', 0):.1f} segundos de optimización.")
    elif estado == "alta":
        mensaje = f"Se inició un trabajo de entrenamiento de Tal durante {orden['segundos_objetivo']} segundos de optimización."
    elif estado == "reanudar":
        mensaje = "Se reanudó el trabajo de entrenamiento de Tal."
    elif estado == "recuperar":
        mensaje = (
            f"Se solicitó recuperar el trabajo de entrenamiento de Tal desde su último punto guardado "
            f"tras una interrupción ({informe.get('pasos', 0)} pasos y "
            f"{informe.get('tiempo_entrenado_s', 0):.1f} segundos activos)."
        )
    elif estado == "pausado":
        mensaje = f"Se pausó el trabajo de entrenamiento de Tal tras {informe.get('pasos', 0)} pasos."
    elif estado == "cancelado":
        mensaje = f"Se canceló el trabajo de entrenamiento de Tal tras {informe.get('pasos', 0)} pasos; el modelo base se conservó."
    elif estado == "interrumpido":
        checkpoint = _job_dir(d, orden) / "checkpoint.pt"
        detalle = (
            "Se conserva el último checkpoint para reanudar."
            if checkpoint.is_file()
            else "No hay un checkpoint confirmado; el trabajo requiere revisión antes de continuar."
        )
        mensaje = (
            f"El entrenamiento de Tal se interrumpió sin solicitud de pausa o cancelación. {detalle} "
            f"El último estado registrado contiene {informe.get('pasos', 0)} pasos y "
            f"{informe.get('tiempo_entrenado_s', 0):.1f} segundos activos."
        )
    else:
        return
    try:
        diario = Path(os.environ.get("MATICK_BITACORA") or ROOT / "BITACORA.md")
        identificador = orden["id"] + "-" + estado
        if secuencia is not None and estado in {"reanudar", "pausado", "recuperar"}:
            identificador += f"-{secuencia}"
        registrar_hito(d.parent / "lecciones.sqlite3", diario, identificador, mensaje)
    except (OSError, sqlite3.Error):
        # La siguiente consulta recupera la anotación. El entrenamiento ya está guardado.
        return


def _payload_estado(base, orden, informe):
    trabajo = _job_dir(base, orden)
    supervisor = _ocupado(base / "supervisor.lock")
    worker = _ocupado(trabajo / "worker.lock")
    estado = informe.get("estado", "iniciando")
    terminales = {"completado", "error", "cancelado"}
    if estado not in terminales:
        if orden.get("desea") == "pausar":
            if worker or supervisor:
                estado = "pausando"
            else:
                estado = "pausado"
        elif orden.get("desea") == "cancelar":
            estado = "cancelando" if worker or supervisor else "cancelado"
        elif worker:
            estado = "ejecutando"
        elif supervisor:
            estado = "iniciando"
        elif estado == "iniciando" and _pid_vivo(orden.get("supervisor_pid")) and time.time() - float(orden.get("lanzamiento", 0)) < 30:
            estado = "iniciando"
        elif orden.get("desea") == "ejecutar":
            estado = "interrumpido"
    activos = float(informe.get("tiempo_entrenado_s", 0) or 0)
    objetivo = float(orden.get("segundos_objetivo", 0) or 0)
    checkpoint = trabajo / "checkpoint.pt"
    candidato_path = trabajo / "Tal-estudio.gguf"
    candidato_existe = candidato_path.is_file()
    candidato_aprobado = bool(informe.get("candidato_aprobado", False)) and candidato_existe
    resultado = {**informe, "ok": estado != "error", "id": orden["id"], "estado": estado,
                 "segundos_objetivo": objetivo, "worker_vivo": worker, "supervisor_vivo": supervisor,
                 "pasos": int(informe.get("pasos", 0) or 0), "tiempo_entrenado_s": activos,
                 "progreso": min(1.0, activos / objetivo) if objetivo > 0 else 0.0,
                 "segundos_restantes_s": max(0.0, objetivo - activos), "directorio": str(trabajo),
                 "checkpoint": str(checkpoint) if checkpoint.is_file() else None,
                 "ultimo_guardado": checkpoint.stat().st_mtime if checkpoint.is_file() else None,
                 "candidato": str(candidato_path) if candidato_existe else None,
                 "candidato_aprobado": candidato_aprobado,
                 "modelo": str(candidato_path) if candidato_aprobado else None}
    manifiesto = _leer(trabajo / "manifest.json")
    if manifiesto:
        resultado.update(
            ejemplos_entrenamiento=int(manifiesto.get("pares_entrenamiento", 0) or 0),
            preguntas_validacion=int(manifiesto.get("preguntas_validacion", 0) or 0),
            preguntas_evaluacion_calidad=int(manifiesto.get("preguntas_evaluacion_calidad", 0) or 0),
            lecciones_aprobadas=int(manifiesto.get("lecciones_aprobadas", 0) or 0),
            pares_corpus=int(manifiesto.get("pares_corpus", 0) or 0),
            modelo_base_sha256=manifiesto.get("modelo_base_sha256"),
            dataset_sha256=manifiesto.get("dataset_sha256"),
            quality_holdout_sha256=manifiesto.get("quality_holdout_sha256"),
            quality_policy_sha256=manifiesto.get("quality_policy_sha256"),
            quality_benchmark_sha256=manifiesto.get("quality_benchmark_sha256"),
        )
    return resultado


def _otro_trabajo_activo(base, job_id):
    actual = _leer(base / "orden.json")
    if not actual or actual.get("id") == job_id:
        return False
    if _ocupado(base / "supervisor.lock") or _ocupado(base / "worker_global.lock"):
        return True
    info = _leer_estado(base, actual)
    estado = info.get("estado")
    if estado in {"completado", "error", "cancelado", "pausado"}:
        return False
    if actual.get("desea") == "pausar" and not _ocupado(_job_dir(base, actual) / "worker.lock"):
        return False
    return actual.get("desea") == "ejecutar" or estado in {"iniciando", "ejecutando", "pausando", "cancelando"}


def _anotar_transicion(base, orden, informe, estado):
    if estado not in {"reanudar", "pausado", "recuperar"}:
        _anotar_trabajo(base, orden, informe, estado)
        return
    actual = _leer_orden(base, orden["id"]) or orden
    secuencia = int(actual.get("secuencia_transicion", 0)) + 1
    _anotar_trabajo(base, actual, informe, estado, secuencia)
    actual["secuencia_transicion"] = secuencia
    _guardar_orden(base, actual, preservar_control=True)


def comando(accion, segundos=3600, idempotencia=None, job_id=None):
    gguf, base = _config()
    base.mkdir(parents=True, exist_ok=True)
    if accion == "evaluar":
        if not _id_valido(job_id):
            raise ValueError("Indica el identificador exacto del trabajo que se va a volver a evaluar.")
        from motor.evaluacion_calidad import cargar_criterios, evaluar_respuestas
        with _bloqueo(base / "control.lock"):
            orden = _leer_orden(base, job_id)
            if not orden:
                raise ValueError("No se encontró el trabajo solicitado.")
            informe = _leer_estado(base, orden)
            if informe.get("estado") != "completado":
                raise ValueError("Solo se puede repetir la evaluación de un trabajo completado.")
            if _otro_trabajo_activo(base, job_id):
                raise ValueError("Espera a que termine el otro trabajo de Tal antes de volver a evaluar.")
            trabajo = _job_dir(base, orden)
            candidato = trabajo / "Tal-estudio.gguf"
            manifest = _leer(trabajo / "manifest.json")
            if not candidato.is_file():
                raise ValueError("Este trabajo no guardó un candidato para evaluar.")
            if not manifest or _sha_archivo(gguf) != manifest.get("modelo_base_sha256"):
                raise ValueError("El modelo base ya no coincide con el manifiesto; no se compararon versiones distintas.")
            politica, _, policy_sha, benchmark_sha = cargar_criterios()
            if (policy_sha != manifest.get("quality_policy_sha256")
                    or benchmark_sha != manifest.get("quality_benchmark_sha256")):
                raise ValueError("Los criterios actuales no son los que se guardaron al iniciar este trabajo.")
            from motor.gguf import cargar_tensores_gguf
            meta, pesos_actuales = cargar_tensores_gguf(gguf, validar_arquitectura=True)
            pares_actuales, conteos_actuales, _, _ = _dataset_del_trabajo(
                trabajo, job_id, manifest["modelo_base_sha256"], base.parent, meta, manifest,
            )
            _, validacion_total, _ = _dividir_por_pregunta(pares_actuales)
            _, quality_pairs = _dividir_validacion_calidad(validacion_total)
            quality_holdout_sha = _hash_pares(quality_pairs)
            if quality_holdout_sha != manifest.get("quality_holdout_sha256"):
                raise ValueError("La partición reservada de calidad no coincide con el manifiesto.")
            casos_usuario = [{"pregunta": q, "referencia": a} for q, a in quality_pairs]
            del meta, pesos_actuales
            reporte = evaluar_respuestas(
                gguf, candidato, bool(informe.get("mejora_validacion")),
                casos_usuario=casos_usuario, holdout_sha256=quality_holdout_sha,
            )
            if reporte["criterios_sha256"] != manifest.get("quality_policy_sha256"):
                raise ValueError("Los criterios cambiaron durante la repetición; el candidato no se aprobó.")
            umbrales = reporte["umbrales"]
            motivos = []
            if not reporte["perdida_validacion_mejoro"]:
                motivos.append("La pérdida de validación no mejoró.")
            if len(casos_usuario) < umbrales["min_preguntas_holdout_usuario"]:
                motivos.append("El conjunto reservado del proyecto es demasiado pequeño para aprobar un candidato.")
            if reporte["f1_candidato"] < umbrales["f1_minimo"]:
                motivos.append("La respuesta generada no alcanzó el F1 mínimo combinado.")
            if not reporte["sin_regresion"]:
                motivos.append("La calidad cayó más que la tolerancia acordada en el banco público o el conjunto reservado.")
            if reporte["respuestas_no_vacias"] < umbrales["respuestas_no_vacias_minimo"]:
                motivos.append("Demasiadas respuestas generadas quedaron vacías.")
            if not reporte["utf8_valido"]:
                motivos.append("Algunas respuestas no terminaron en UTF-8 válido.")
            reporte["motivos"] = motivos
            reporte["aprobado"] = not motivos
            reporte.update(id=job_id, candidato_sha256=_sha_archivo(candidato), candidato_aprobado=not motivos)
            _guardar(trabajo / "quality_report.json", reporte)
            informe.update(
                candidato=str(candidato), candidato_sha256=reporte["candidato_sha256"],
                candidato_aprobado=not motivos, calidad_aprobada=not motivos,
                quality_report=str(trabajo / "quality_report.json"),
                calidad_f1_base=reporte["f1_base"], calidad_f1_candidato=reporte["f1_candidato"],
                calidad_f1_publico_base=reporte["f1_banco_publico_base"],
                calidad_f1_publico_candidato=reporte["f1_banco_publico_candidato"],
                calidad_f1_usuario_base=reporte["holdout_usuario"]["f1_base"],
                calidad_f1_usuario_candidato=reporte["holdout_usuario"]["f1_candidato"],
                calidad_error=None,
            )
            if motivos:
                informe.pop("modelo", None)
                informe.pop("modelo_sha256", None)
            else:
                informe["modelo"] = str(candidato)
                informe["modelo_sha256"] = reporte["candidato_sha256"]
            informe["actualizado"] = time.time()
            _guardar_estado(base, orden, informe)
            _respuesta(_payload_estado(base, orden, informe))
        return

    if accion == "iniciar":
        try:
            segundos = int(segundos)
        except (TypeError, ValueError) as exc:
            raise ValueError("La duración debe indicarse en segundos enteros.") from exc
        if not gguf.is_file() or segundos < 1 or segundos > 604800:
            raise ValueError("Se necesita Tal.gguf y una duración entre 1 segundo y 7 días.")
        clave = str(idempotencia or uuid.uuid4().hex).strip()
        if not clave or len(clave) > 256:
            raise ValueError("La clave de reintento debe tener entre 1 y 256 caracteres.")
        clave_hash = hashlib.sha256(clave.encode("utf-8")).hexdigest()
        idempot_path = base / "idempotencia" / f"{clave_hash}.json"
        with _bloqueo(base / "control.lock"):
            existente = _leer(idempot_path)
            if existente:
                if int(existente.get("segundos_objetivo", 0)) != segundos:
                    raise ValueError("La clave ya se usó con otra duración; usa una clave nueva para otro entrenamiento.")
                orden = _leer_orden(base, existente.get("id"))
                if not orden:
                    raise ValueError("La clave apunta a un trabajo incompleto; se conservó su registro para recuperación manual.")
                informe = _leer_estado(base, orden)
                _respuesta(_payload_estado(base, orden, informe))
                return
            actual = _leer_orden(base)
            if actual and _otro_trabajo_activo(base, None):
                raise ValueError("Tal ya tiene otro trabajo activo. Espera, pausa o cancélalo antes de iniciar otro.")
            job_id = uuid.uuid4().hex
            relativo = str(Path("jobs") / job_id)
            trabajo = base / relativo
            trabajo.mkdir(parents=True, exist_ok=False)
            orden = {"id": job_id, "formato": 2, "directorio_relativo": relativo,
                     "segundos_objetivo": segundos, "desea": "ejecutar", "idempotencia_sha256": clave_hash,
                     "secuencia_transicion": 0, "creado": time.time(), "seed": None}
            _guardar_orden(base, orden, actualizar_actual=True)
            informe = {"id": job_id, "estado": "iniciando", "pid": None, "pasos": 0,
                       "tiempo_entrenado_s": 0.0, "segundos_objetivo": segundos,
                       "actualizado": time.time()}
            _guardar_estado(base, orden, informe)
            _guardar(idempot_path, {"id": job_id, "segundos_objetivo": segundos})
            _anotar_trabajo(base, orden, informe, "alta")
            _iniciar_supervisor(base, orden)
            _respuesta(_payload_estado(base, orden, informe))
        return

    with _bloqueo(base / "control.lock"):
        orden = _leer_orden(base, job_id)
        if not orden:
            _respuesta({"ok": accion == "estado", "estado": "inactivo",
                        "mensaje": "No hay un entrenamiento de Tal con ese identificador."})
            return
        informe = _leer_estado(base, orden)
        estado_previo = informe.get("estado")
        trabajo = _job_dir(base, orden)
        worker = _ocupado(trabajo / "worker.lock")
        supervisor = _ocupado(base / "supervisor.lock")
        secuencia_evento = None

        if accion == "pausar" and estado_previo not in {"completado", "error", "cancelado"}:
            if orden.get("desea") != "pausar" and estado_previo != "pausado":
                orden["desea"] = "pausar"
                _guardar_orden(base, orden)
                if not worker and not supervisor:
                    informe.update(id=orden["id"], estado="pausado", pid=None, actualizado=time.time())
                    _guardar_estado(base, orden, informe)
                    _anotar_transicion(base, orden, informe, "pausado")
                else:
                    informe.update(id=orden["id"], estado="pausando", actualizado=time.time())
                    _guardar_estado(base, orden, informe)

        elif accion == "reanudar":
            if estado_previo in {"completado", "cancelado"}:
                raise ValueError("Este trabajo ya terminó; inicia otro para continuar entrenando.")
            if orden.get("desea") != "ejecutar" or estado_previo in {"pausado", "error", "interrumpido"}:
                if _otro_trabajo_activo(base, orden["id"]):
                    raise ValueError("Hay otro trabajo de Tal en ejecución. Paúsalo antes de reanudar este.")
                orden["desea"] = "ejecutar"
                _guardar_orden(base, orden, actualizar_actual=True)
                informe.update(id=orden["id"], estado="iniciando", pid=None, error=None, actualizado=time.time())
                _guardar_estado(base, orden, informe)
                _anotar_transicion(base, orden, informe, "reanudar")
                _asegurar_supervisor(base, orden)

        elif accion == "cancelar" and estado_previo not in {"completado", "error", "cancelado"}:
            if orden.get("desea") != "cancelar":
                orden["desea"] = "cancelar"
                _guardar_orden(base, orden)
                if worker or supervisor:
                    informe.update(id=orden["id"], estado="cancelando", actualizado=time.time())
                    _guardar_estado(base, orden, informe)
                else:
                    informe.update(id=orden["id"], estado="cancelado", pid=None, actualizado=time.time())
                    _guardar_estado(base, orden, informe)
                    _anotar_trabajo(base, orden, informe, "cancelado")

        elif accion == "recuperar":
            if orden.get("desea") == "ejecutar" and estado_previo not in {"completado", "error", "cancelado"}:
                if estado_previo == "interrumpido":
                    informe.update(
                        id=orden["id"],
                        estado="iniciando",
                        pid=None,
                        error=None,
                        actualizado=time.time(),
                    )
                    _guardar_estado(base, orden, informe)
                    _anotar_transicion(base, orden, informe, "recuperar")
                    orden = _leer_orden(base, orden["id"]) or orden
                _asegurar_supervisor(base, orden)

        if accion == "estado" and not worker and not supervisor and orden.get("desea") in {"pausar", "cancelar"}:
            estado_confirmado = "pausado" if orden["desea"] == "pausar" else "cancelado"
            if informe.get("estado") not in {estado_confirmado, "completado", "error"}:
                informe.update(id=orden["id"], estado=estado_confirmado, pid=None, actualizado=time.time())
                _guardar_estado(base, orden, informe)
                if estado_confirmado == "pausado":
                    _anotar_transicion(base, orden, informe, "pausado")
                else:
                    _anotar_trabajo(base, orden, informe, "cancelado")

        informe = _leer_estado(base, orden)
        if informe.get("estado") in {"completado", "error", "cancelado"}:
            _anotar_trabajo(base, orden, informe, informe["estado"])
        respuesta = _payload_estado(base, orden, informe)
        if accion == "estado" and respuesta.get("estado") == "interrumpido":
            # Persistir la caída observada bajo el bloqueo de control para que
            # el historial no pierda la causa antes de recuperar el mismo job.
            orden_actual = _leer_orden(base, orden["id"])
            if orden_actual:
                informe_actual = _leer_estado(base, orden_actual)
                trabajo_actual = _job_dir(base, orden_actual)
                sin_procesos = (
                    not _ocupado(base / "supervisor.lock")
                    and not _ocupado(base / "worker_global.lock")
                    and not _ocupado(trabajo_actual / "worker.lock")
                )
                if (
                    orden_actual.get("desea") == "ejecutar"
                    and informe_actual.get("estado") not in {"completado", "error", "cancelado"}
                    and sin_procesos
                ):
                    if informe_actual.get("estado") != "interrumpido":
                        informe_actual.update(
                            id=orden_actual["id"],
                            estado="interrumpido",
                            pid=None,
                            actualizado=time.time(),
                        )
                        _guardar_estado(base, orden_actual, informe_actual)
                    _anotar_trabajo(base, orden_actual, informe_actual, "interrumpido")
                    respuesta = _payload_estado(base, orden_actual, informe_actual)
        _respuesta(respuesta)





def _worker(job_id=None):
    gguf, base = _config()
    orden = _leer_orden(base, job_id)
    if not orden:
        raise ValueError("No se encontró un trabajo de entrenamiento para iniciar.")
    job_id = orden["id"]
    trabajo = _job_dir(base, orden)
    with _bloqueo(base / "worker_global.lock", esperar=False), _bloqueo(trabajo / "worker.lock", esperar=False):
        _entrenar(gguf, base, job_id)


def _entrenar(gguf, base, job_id):
    import numpy as np
    import torch
    from motor.gguf import cargar_tensores_gguf
    from motor.red import BOS, EOS, TalGPU
    orden = _leer_orden(base, job_id)
    if not orden:
        raise ValueError("No se encontró un trabajo de entrenamiento válido.")
    job_id = orden["id"]
    trabajo = _job_dir(base, orden)
    state_path, ckpt_path = trabajo / "estado.json", trabajo / "checkpoint.pt"
    threads = torch.get_num_threads()
    try:
        previo = _leer_estado(base, orden)
        informe = {**previo, "id": job_id, "estado": "iniciando", "pid": os.getpid(),
                   "pasos": int(previo.get("pasos", 0)), "tiempo_entrenado_s": float(previo.get("tiempo_entrenado_s", 0))}
        _guardar_estado(base, orden, informe)
        torch.set_num_threads(max(1, min(2, os.cpu_count() or 1)))
        meta, weights = cargar_tensores_gguf(gguf, validar_arquitectura=True)
        sha = _sha_archivo(gguf)
        if orden.get("sha_gguf") and orden["sha_gguf"] != sha:
            raise ValueError("Cambió el GGUF base desde que inició este trabajo; se conservó el checkpoint y no se mezclaron pesos.")
        manifiesto_anterior = _leer(trabajo / "manifest.json")
        pares, conteos, dataset_sha, snapshot_sha = _dataset_del_trabajo(
            trabajo, job_id, sha, base.parent, meta, manifiesto_anterior, crear_snapshot=True,
        )
        if orden.get("dataset_sha256") and orden["dataset_sha256"] != dataset_sha:
            raise ValueError("Cambió el conjunto de ejemplos desde la última escritura; el punto de recuperación no se aplicó.")
        train_pairs, valid_pairs, grupos = _dividir_por_pregunta(pares)
        valid_loss_pairs, quality_pairs = _dividir_validacion_calidad(valid_pairs)
        quality_holdout_sha = _hash_pares(quality_pairs)
        politica_ciclos = _politica_ciclos(
            len(train_pairs), orden.get("segundos_objetivo", 0), manifiesto_anterior,
        )
        seed = int(hashlib.sha256(f"{sha}:{dataset_sha}:{job_id}".encode("ascii")).hexdigest()[:8], 16)
        orden.update(sha_gguf=sha, dataset_sha256=dataset_sha, seed=seed)
        _guardar_orden(base, orden, preservar_control=True)
        from motor.evaluacion_calidad import cargar_criterios
        politica_calidad, casos_calidad, politica_sha, benchmark_sha = cargar_criterios()
        manifest = {
            "schema": 1, "id": job_id, "creado": orden.get("creado"),
            "modelo_base_sha256": sha, "dataset_sha256": dataset_sha,
            "dataset_snapshot_file": "dataset.snapshot.json",
            "dataset_snapshot_sha256": snapshot_sha,
            "politica_ciclos": politica_ciclos,
            "algoritmo_particion": "pregunta-normalizada-sha256-v1", "semilla": seed,
            "pares_entrenamiento": len(train_pairs), "preguntas_validacion": len(valid_loss_pairs),
            "preguntas_validacion_total": len(valid_pairs),
            "preguntas_evaluacion_calidad": len(quality_pairs),
            "quality_holdout_sha256": quality_holdout_sha,
            "algoritmo_holdout_calidad": "grupos-pregunta-hash-mitad-v1",
            "quality_policy_sha256": politica_sha, "quality_benchmark_sha256": benchmark_sha,
            "quality_policy_created": politica_calidad["created"],
            "quality_benchmark_cases": len(casos_calidad),
            "grupos_pregunta": grupos, **conteos,
        }
        _guardar(trabajo / "manifest.json", manifest)
        samples = [(f"Pregunta: {q}\nTal: ".encode("utf-8"), r.encode("utf-8")) for q, r in train_pairs]
        valid = [(f"Pregunta: {q}\nTal: ".encode("utf-8"), r.encode("utf-8")) for q, r in valid_loss_pairs]
        cap = politica_ciclos["muestras_por_bloque"]
        model = TalGPU.desde_state_dict(weights, torch.device("cpu")).eval()
        for p in model.recurrente.parameters():
            p.requires_grad_(False)
        for p in model.embedding.parameters():
            p.requires_grad_(False)
        base_head = {k: v.detach().clone() for k, v in model.salida.state_dict().items()}
        optimizer = torch.optim.AdamW(model.salida.parameters(), lr=5e-5, weight_decay=1e-4)
        trained, steps, chunk_idx, in_chunk = 0.0, 0, 0, 0
        batch_rng = random.Random(seed)

        def features(rows, interrumpir=None):
            out = []
            with torch.no_grad():
                for indice, (prompt, answer) in enumerate(rows, start=1):
                    target = [*answer, EOS]
                    inp = torch.tensor([[BOS, *prompt, *target[:-1]]], dtype=torch.long)
                    act, _ = model.recurrente(model.embedding(inp))
                    pos = len(prompt)
                    # La vista original retenía también toda la activación del prompt.
                    # Copiar solo la respuesta permite cachear más ejemplos con menos RAM.
                    out.append((act[0, pos:pos + len(target)].detach().clone(), torch.tensor(target, dtype=torch.long)))
                    if interrumpir and (indice % 4 == 0 or indice == len(rows)) and interrumpir():
                        return out, False
            if interrumpir:
                return out, True
            return out

        valid_f = features(valid)

        def loss_on(items, head=None):
            losses = []
            with torch.no_grad():
                for activaciones, objetivo in items:
                    logits = torch.nn.functional.linear(activaciones, head["weight"], head["bias"]) if head else model.salida(activaciones)
                    losses.append(torch.nn.functional.cross_entropy(logits, objetivo).item())
            resultado = float(np.mean(losses))
            if not math.isfinite(resultado):
                raise ValueError("La pérdida de validación no es un número finito.")
            return resultado

        baseline = loss_on(valid_f, base_head)
        best, best_head = baseline, base_head
        cp = _leer_checkpoint(ckpt_path, torch, job_id, sha, dataset_sha)
        if cp:
            model.salida.load_state_dict(cp["salida"])
            optimizer.load_state_dict(cp["optimizer"])
            trained, steps = float(cp["tiempo_entrenado_s"]), int(cp["pasos"])
            baseline, best = float(cp["loss_base"]), float(cp["mejor_validacion"])
            best_head = cp["mejor_salida"]
            chunk_idx = int(cp["chunk_idx"])
            in_chunk = int(cp["in_chunk"])
            batch_rng.setstate(cp["random_state"])
            if trained < 0 or trained > float(orden["segundos_objetivo"]) or steps < 0:
                raise ValueError("El checkpoint contiene contadores fuera de rango.")
        limit = float(orden["segundos_objetivo"])
        cantidad_chunks = (len(samples) + cap - 1) // cap
        chunk_idx %= cantidad_chunks
        chunk_rows = samples[chunk_idx * cap:(chunk_idx + 1) * cap]
        cache_estimado = _estimar_bytes_features(samples, int(model.salida.weight.shape[1]))
        cache_limite = _presupuesto_cache_features()
        preparacion_inicio = time.monotonic()
        cache_entrenamiento = None
        if cache_estimado <= cache_limite:
            cache_entrenamiento = features(samples)
            train_f = cache_entrenamiento[chunk_idx * cap:(chunk_idx + 1) * cap]
            modo_cache = "memoria"
        else:
            train_f = features(chunk_rows)
            modo_cache = "por_bloques"
        manifest.update(
            cache_caracteristicas=modo_cache,
            cache_estimado_bytes=cache_estimado,
            cache_presupuesto_bytes=cache_limite,
            preparacion_caracteristicas_s=round(time.monotonic() - preparacion_inicio, 3),
        )
        _guardar(trabajo / "manifest.json", manifest)
        # El trabajo se mide en tiempo activo de entrenamiento. La preparación
        # inicial se muestra aparte; los recálculos del modo por bloques sí cuentan.
        segmento_entrenado = trained
        segmento_inicio = _reloj_activo()

        def actualizar_tiempo_entrenado():
            nonlocal trained
            trained = segmento_entrenado + max(0.0, _reloj_activo() - segmento_inicio)

        def interrumpir_caracteristicas():
            actualizar_tiempo_entrenado()
            if _objetivo_cumplido(trained, limit):
                return True
            actual = _leer_orden(base, job_id)
            return actual.get("desea") in {"pausar", "cancelar"}

        report_wall = time.monotonic()
        try:
            checkpoint_every = min(3600.0, max(30.0, float(os.environ.get("MATICK_CHECKPOINT_INTERVAL_S", "300"))))
        except (TypeError, ValueError):
            checkpoint_every = 300.0
        try:
            validate_every = min(3600.0, max(30.0, float(os.environ.get("MATICK_VALIDATE_INTERVAL_S", "300"))))
        except (TypeError, ValueError):
            validate_every = 300.0
        checkpoint_entrenado = validate_entrenado = trained
        chunk_limit = max(32, len(chunk_rows) * 2)

        def guardar_checkpoint():
            _guardar_checkpoint(ckpt_path, model, optimizer, job_id, sha, dataset_sha,
                                trained, steps, best, baseline, best_head,
                                chunk_idx, in_chunk, batch_rng.getstate(), seed)

        while True:
            actualizar_tiempo_entrenado()
            if _objetivo_cumplido(trained, limit):
                break
            orden = _leer_orden(base, job_id)
            if orden.get("id") != job_id:
                raise ValueError("El identificador del trabajo cambió durante el entrenamiento.")
            deseo = orden.get("desea", "ejecutar")
            if deseo in {"pausar", "cancelar"}:
                actualizar_tiempo_entrenado()
                guardar_checkpoint()
                estado = "pausado" if deseo == "pausar" else "cancelado"
                informe = {"id": job_id, "estado": estado, "pid": None, "pasos": steps,
                           "tiempo_entrenado_s": trained, "segundos_objetivo": limit,
                           "loss_validacion": best, "loss_base": baseline,
                           "dataset_sha256": dataset_sha, "ultimo_guardado": time.time(),
                           "actualizado": time.time()}
                _guardar_estado(base, orden, informe)
                if estado == "pausado":
                    _anotar_transicion(base, orden, informe, "pausado")
                else:
                    _anotar_trabajo(base, orden, informe, "cancelado")
                return

            lote = [train_f[batch_rng.randrange(len(train_f))] for _ in range(4)]
            optimizer.zero_grad(set_to_none=True)
            losses = [torch.nn.functional.cross_entropy(model.salida(a), y) for a, y in lote]
            loss = torch.stack(losses).mean()
            if not torch.isfinite(loss).all():
                raise ValueError("Se detuvo el entrenamiento porque la pérdida dejó de ser finita.")
            loss.backward()
            norm = torch.nn.utils.clip_grad_norm_(model.salida.parameters(), 1.0)
            if not torch.isfinite(norm).all():
                raise ValueError("Se detuvo el entrenamiento porque el gradiente dejó de ser finito.")
            optimizer.step()
            if not all(torch.isfinite(p).all() for p in model.salida.parameters()):
                raise ValueError("Se detuvo el entrenamiento porque los pesos dejaron de ser finitos.")
            steps += 1
            in_chunk += 1
            actualizar_tiempo_entrenado()
            if in_chunk >= chunk_limit:
                chunk_idx = (chunk_idx + 1) % cantidad_chunks
                chunk_rows = samples[chunk_idx * cap:(chunk_idx + 1) * cap]
                in_chunk = 0
                if cache_entrenamiento is not None:
                    train_f = cache_entrenamiento[chunk_idx * cap:(chunk_idx + 1) * cap]
                else:
                    train_f, caracteristicas_completas = features(chunk_rows, interrumpir=interrumpir_caracteristicas)
                    if not caracteristicas_completas:
                        break
            actualizar_tiempo_entrenado()
            now = time.monotonic()
            if now - report_wall >= 1:
                informe = {"id": job_id, "estado": "ejecutando", "pid": os.getpid(), "pasos": steps,
                           "tiempo_entrenado_s": trained, "segundos_objetivo": limit,
                           "progreso": min(1.0, trained / max(limit, 1)), "loss_base": baseline,
                           "loss_validacion": best, "actualizado": time.time(),
                           "corpus_pares": len(samples), "preguntas_validacion": len(valid_f),
                           "dataset_sha256": dataset_sha}
                _guardar_estado(base, orden, informe)
                report_wall = now
            if trained - validate_entrenado >= validate_every:
                valor = loss_on(valid_f)
                if valor < best:
                    best = valor
                    best_head = {k: v.detach().clone() for k, v in model.salida.state_dict().items()}
                actualizar_tiempo_entrenado()
                validate_entrenado = trained
            if trained - checkpoint_entrenado >= checkpoint_every:
                guardar_checkpoint()
                actualizar_tiempo_entrenado()
                checkpoint_entrenado = trained

        # Atiende una orden de pausa/cancelación que llegó justo al terminar el presupuesto.
        actualizar_tiempo_entrenado()
        orden = _leer_orden(base, job_id)
        if orden.get("desea") in {"pausar", "cancelar"}:
            guardar_checkpoint()
            estado = "pausado" if orden["desea"] == "pausar" else "cancelado"
            informe = {"id": job_id, "estado": estado, "pid": None, "pasos": steps,
                       "tiempo_entrenado_s": trained, "segundos_objetivo": limit,
                       "loss_validacion": best, "loss_base": baseline,
                       "dataset_sha256": dataset_sha, "ultimo_guardado": time.time(),
                       "actualizado": time.time()}
            _guardar_estado(base, orden, informe)
            if estado == "pausado":
                _anotar_transicion(base, orden, informe, "pausado")
            else:
                _anotar_trabajo(base, orden, informe, "cancelado")
            return

        valor = loss_on(valid_f)
        if valor < best:
            best = valor
            best_head = {k: v.detach().clone() for k, v in model.salida.state_dict().items()}
        if _sha_archivo(gguf) != sha:
            raise ValueError("Tal.gguf cambió durante el trabajo; no se publicó un resultado mezclado.")
        guardar_checkpoint()
        salida = trabajo / "Tal-estudio.gguf"
        mejora_validacion = best < baseline - 1e-7
        candidato_aprobado = False
        reporte_calidad = {
            "schema": 1, "id": job_id, "aprobado": False,
            "criterios_sha256": manifest["quality_policy_sha256"],
            "criterios_creados": manifest["quality_policy_created"],
            "banco_sha256": manifest["quality_benchmark_sha256"],
            "perdida_validacion_mejoro": mejora_validacion,
            "motivos": [] if mejora_validacion else ["La pérdida de validación no mejoró; no se generó candidato."],
        }
        if mejora_validacion:
            _publicar(salida, meta, model, best_head)
            try:
                from motor.evaluacion_calidad import cargar_criterios, evaluar_respuestas
                _, _, policy_sha, benchmark_sha = cargar_criterios()
                if (policy_sha != manifest["quality_policy_sha256"]
                        or benchmark_sha != manifest["quality_benchmark_sha256"]):
                    raise ValueError("Los umbrales o el banco sintético cambiaron durante este trabajo; el candidato quedó separado.")
                casos_usuario = [{"pregunta": q, "referencia": a} for q, a in quality_pairs]
                reporte_calidad = evaluar_respuestas(
                    gguf, salida, mejora_validacion,
                    casos_usuario=casos_usuario, holdout_sha256=quality_holdout_sha,
                )
                if reporte_calidad["criterios_sha256"] != manifest["quality_policy_sha256"]:
                    reporte_calidad["aprobado"] = False
                    reporte_calidad["motivos"] = ["Los umbrales no coinciden con los que se fijaron al iniciar el trabajo."]
                else:
                    umbrales = reporte_calidad["umbrales"]
                    motivos = []
                    if not reporte_calidad["perdida_validacion_mejoro"]:
                        motivos.append("La pérdida de validación no mejoró.")
                    if len(quality_pairs) < umbrales["min_preguntas_holdout_usuario"]:
                        motivos.append("El conjunto reservado del proyecto es demasiado pequeño para aprobar un candidato.")
                    if reporte_calidad["f1_candidato"] < umbrales["f1_minimo"]:
                        motivos.append("La respuesta generada no alcanzó el F1 mínimo combinado.")
                    if not reporte_calidad["sin_regresion"]:
                        motivos.append("La calidad cayó más que la tolerancia acordada en el banco público o el conjunto reservado.")
                    if reporte_calidad["respuestas_no_vacias"] < umbrales["respuestas_no_vacias_minimo"]:
                        motivos.append("Demasiadas respuestas generadas quedaron vacías.")
                    if not reporte_calidad["utf8_valido"]:
                        motivos.append("Algunas respuestas no terminaron en UTF-8 válido.")
                    reporte_calidad["motivos"] = motivos
                    reporte_calidad["aprobado"] = not motivos
                candidato_aprobado = bool(reporte_calidad.get("aprobado"))
            except Exception as exc:
                reporte_calidad = {
                    **reporte_calidad,
                    "aprobado": False,
                    "error": str(exc)[:500],
                    "motivos": ["No se pudo completar la evaluación; el candidato quedó aislado."],
                }
            reporte_calidad.update(
                id=job_id, dataset_sha256=dataset_sha,
                loss_base=baseline, loss_validacion=best,
                candidato_sha256=_sha_archivo(salida), candidato_aprobado=candidato_aprobado,
            )
        _guardar(trabajo / "quality_report.json", reporte_calidad)
        informe = {"id": job_id, "estado": "completado", "pid": None, "pasos": steps,
                   "tiempo_entrenado_s": trained, "segundos_objetivo": limit, "progreso": 1.0,
                   "loss_validacion": best, "loss_base": baseline, "dataset_sha256": dataset_sha,
                   "preguntas_validacion": len(valid_f), "actualizado": time.time(),
                   "ultimo_guardado": time.time(), "checkpoint": str(ckpt_path),
                   "mejora_validacion": mejora_validacion,
                   "candidato_aprobado": candidato_aprobado,
                   "quality_report": str(trabajo / "quality_report.json"),
                   "calidad_f1_base": reporte_calidad.get("f1_base"),
                   "calidad_f1_candidato": reporte_calidad.get("f1_candidato"),
                   "calidad_f1_publico_base": reporte_calidad.get("f1_banco_publico_base"),
                   "calidad_f1_publico_candidato": reporte_calidad.get("f1_banco_publico_candidato"),
                   "calidad_f1_usuario_base": reporte_calidad.get("holdout_usuario", {}).get("f1_base"),
                   "calidad_f1_usuario_candidato": reporte_calidad.get("holdout_usuario", {}).get("f1_candidato"),
                   "calidad_aprobada": candidato_aprobado,
                   "calidad_error": reporte_calidad.get("error")}
        if salida.is_file() and mejora_validacion:
            informe["candidato"] = str(salida)
            informe["candidato_sha256"] = _sha_archivo(salida)
        if salida.is_file() and mejora_validacion and candidato_aprobado:
            informe["modelo"] = str(salida)
            informe["modelo_sha256"] = _sha_archivo(salida)
        _guardar_estado(base, orden, informe)
        _anotar_trabajo(base, orden, informe, "completado")
    except Exception as exc:
        orden = _leer_orden(base, job_id)
        informe = _leer_estado(base, orden) if orden else {}
        informe.update(id=job_id, estado="error", pid=None, error=str(exc), actualizado=time.time())
        if orden:
            _guardar_estado(base, orden, informe)
            _anotar_trabajo(base, orden, informe, "error")
    finally:
        if torch.get_num_threads() != threads:
            torch.set_num_threads(threads)


def _leer_checkpoint(path, torch, job_id, sha, dataset_sha):
    candidates = (path, path.with_name("checkpoint.prev.pt"))
    saw_file = False
    last_error = None
    for candidate in candidates:
        if not candidate.is_file():
            continue
        saw_file = True
        checksum = candidate.with_suffix(candidate.suffix + ".sha256")
        try:
            if not checksum.is_file():
                raise ValueError("Falta la huella del punto de recuperación.")
            if _sha_archivo(candidate) != checksum.read_text(encoding="ascii").strip():
                raise ValueError("La huella del punto de recuperación no coincide.")
            cp = torch.load(candidate, map_location="cpu", weights_only=True)
            if cp.get("schema") != 2:
                raise ValueError("El punto de recuperación usa un formato anterior y no se reanudó a ciegas.")
            if cp.get("id") != job_id or cp.get("sha_gguf") != sha or cp.get("dataset_sha256") != dataset_sha:
                raise ValueError("El punto de recuperación pertenece a otro modelo o conjunto de datos.")
            required = {"salida", "mejor_salida", "optimizer", "tiempo_entrenado_s", "pasos",
                        "mejor_validacion", "loss_base", "chunk_idx", "in_chunk", "random_state"}
            if not required.issubset(cp):
                raise ValueError("Al punto de recuperación le faltan datos para reanudar.")
            return cp
        except Exception as exc:
            last_error = exc
    if saw_file:
        raise ValueError(f"No se encontró un punto de recuperación íntegro: {last_error}")
    return None


def _guardar_checkpoint(path, model, optimizer, jid, sha, dataset_sha, trained, steps,
                        best, baseline, best_head, chunk_idx, in_chunk, random_state, seed):
    torch = __import__("torch")
    estado = {"schema": 2, "id": jid, "sha_gguf": sha, "dataset_sha256": dataset_sha,
              "salida": model.salida.state_dict(), "mejor_salida": best_head,
              "optimizer": optimizer.state_dict(), "tiempo_entrenado_s": trained,
              "pasos": steps, "mejor_validacion": best, "loss_base": baseline,
              "chunk_idx": chunk_idx, "in_chunk": in_chunk, "random_state": random_state,
              "semilla": seed, "actualizado": time.time()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    sha_tmp = tmp.with_suffix(tmp.suffix + ".sha256")
    try:
        torch.save(estado, tmp)
        with tmp.open("r+b") as f:
            os.fsync(f.fileno())
        verificado = torch.load(tmp, map_location="cpu", weights_only=True)
        if verificado.get("id") != jid or verificado.get("dataset_sha256") != dataset_sha or verificado.get("pasos") != steps:
            raise ValueError("El punto de recuperación no pasó su comprobación de lectura.")
        digest = _sha_archivo(tmp)
        sha_tmp.write_text(digest + "\n", encoding="ascii")
        with sha_tmp.open("r+b") as f:
            os.fsync(f.fileno())
        anterior = path.with_name("checkpoint.prev.pt")
        anterior_sha = anterior.with_suffix(anterior.suffix + ".sha256")
        sha_path = path.with_suffix(path.suffix + ".sha256")
        if path.is_file():
            prev_tmp = anterior.with_name(f"{anterior.name}.{os.getpid()}.tmp")
            shutil.copy2(path, prev_tmp)
            os.replace(prev_tmp, anterior)
            if sha_path.is_file():
                prev_sha_tmp = anterior_sha.with_name(f"{anterior_sha.name}.{os.getpid()}.tmp")
                shutil.copy2(sha_path, prev_sha_tmp)
                os.replace(prev_sha_tmp, anterior_sha)
        os.replace(tmp, path)
        os.replace(sha_tmp, sha_path)
        _registrar_recibo_checkpoint(path, digest, steps, trained, jid, sha, dataset_sha)
    finally:
        for residual in (tmp, sha_tmp):
            try:
                residual.unlink(missing_ok=True)
            except OSError:
                pass


def _registrar_recibo_checkpoint(path, digest, steps, trained, jid, sha, dataset_sha):
    """Deja un recibo durable por escritura sin incluir ejemplos ni respuestas."""
    path = Path(path)
    historial = path.with_name("checkpoint_history.jsonl")
    registro = {
        "utc_epoch_ns": time.time_ns(),
        "job_id": str(jid),
        "checkpoint": path.name,
        "bytes": path.stat().st_size,
        "sha256": digest,
        "modelo_base_sha256": sha,
        "dataset_sha256": dataset_sha,
        "pasos": int(steps),
        "tiempo_activo_s": float(trained),
    }
    linea = (json.dumps(registro, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    with historial.open("a+b") as archivo:
        # Si el proceso cayó a mitad de la línea anterior, separa su fragmento
        # para que el siguiente recibo siga siendo JSON independiente.
        archivo.seek(0, os.SEEK_END)
        if archivo.tell() > 0:
            archivo.seek(-1, os.SEEK_END)
            if archivo.read(1) != b"\n":
                archivo.seek(0, os.SEEK_END)
                archivo.write(b"\n")
        archivo.seek(0, os.SEEK_END)
        archivo.write(linea)
        archivo.flush()
        os.fsync(archivo.fileno())


def _publicar(path, meta, model, head):
    from motor.gguf import _pack_str, escribir_gguf_v2, inspeccionar_gguf
    state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    state["salida.weight"] = head["weight"].detach().clone()
    state["salida.bias"] = head["bias"].detach().clone()
    kv = [(_k, 8, _pack_str(_v)) for _k, _v in meta.items()]
    if "general.architecture" not in meta:
        kv.append(("general.architecture", 8, _pack_str("tal")))
    tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp.gguf")
    try:
        escribir_gguf_v2(tmp, kv, state)
        inspeccionar_gguf(tmp, validar_arquitectura=True)
        with tmp.open("r+b") as f:
            os.fsync(f.fileno())
        os.replace(tmp, path)
        inspeccionar_gguf(path, validar_arquitectura=True)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="accion", required=True)
    i = sub.add_parser("iniciar"); i.add_argument("--segundos", type=int, default=3600); i.add_argument("--idempotencia")
    for name in ("estado", "pausar", "reanudar", "recuperar", "ejecutar", "lote", "evaluar"):
        sub.add_parser(name).add_argument("--id")
    cancelar = sub.add_parser("cancelar"); cancelar.add_argument("--id")
    args = ap.parse_args()
    try:
        if args.accion == "ejecutar": _supervisar(args.id)
        elif args.accion == "lote": _worker(args.id)
        else: comando(args.accion, getattr(args, "segundos", 3600), getattr(args, "idempotencia", None), getattr(args, "id", None))
    except Exception as e:
        _respuesta({"ok": False, "estado": "error", "mensaje": str(e)})
        raise SystemExit(1)


if __name__ == "__main__":
    main()
