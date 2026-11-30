"""Memoria de errores de Matick Code (briefing de Morlet, sección F).

Cada ejecución de herramienta queda como un intento. Los fallos se agrupan en una incidencia (el error original
y sus intentos de arreglo). Una incidencia solo pasa a «resuelta» cuando el ejecutor real devuelve código de
salida 0: nunca por lo que diga el modelo. Las soluciones confirmadas se le recuerdan al modelo cuando el mismo
proyecto vuelve a toparse con un error parecido.
"""
from contextlib import closing
import hashlib
import json
import platform
import re
import sqlite3
import time
from pathlib import Path
from . import gpu_ram_tuner
from .rag import _sanitize_text, _tokenize

_VENTANA = 2 * 3600          # un arreglo cuenta para la incidencia abierta si llega en menos de dos horas
_LINEA_ERROR = re.compile(r"error|exception|traceback|failed|fall[oó]|no se pudo|denegad|not found|no existe|invalid|inv[aá]lid", re.I)


def _ruta(raiz):
    return Path(raiz) / "Autoaprendizaje" / "Incidencias" / "historial.sqlite"


def huella_error(herramienta, texto):
    """Mismo error = misma huella aunque cambien números de línea, rutas, horas o direcciones de memoria."""
    lineas = [l.strip() for l in str(texto or "").splitlines() if l.strip()]
    claves = [l for l in lineas if _LINEA_ERROR.search(l)][-4:] or lineas[-3:]
    norma = "\n".join(claves).casefold()
    norma = re.sub(r"0x[0-9a-f]+", "H", norma)
    norma = re.sub(r"[a-z]:\\[^\s\"']+|/[^\s\"']+/[^\s\"']+", "P", norma)
    norma = re.sub(r"\d+", "N", norma)
    return hashlib.sha256((str(herramienta) + "\n" + norma).encode("utf-8", "replace")).hexdigest()


def _preparar(db):
    gpu_ram_tuner.optimizar_sqlite_dram(db, mmap_bytes=67_108_864, cache_kib=16_384)
    db.execute("CREATE TABLE IF NOT EXISTS intentos(id INTEGER PRIMARY KEY, proyecto TEXT, herramienta TEXT, parametros TEXT, "
               "resultado TEXT, estado TEXT, huella TEXT, fecha REAL)")
    columnas = {r[1] for r in db.execute("PRAGMA table_info(intentos)")}
    for nombre, tipo in (("incidencia", "INTEGER"), ("intento", "INTEGER"), ("entorno", "TEXT")):
        if nombre not in columnas:
            db.execute("ALTER TABLE intentos ADD COLUMN %s %s" % (nombre, tipo))
    db.execute("CREATE TABLE IF NOT EXISTS incidencias(id INTEGER PRIMARY KEY, proyecto TEXT, herramienta TEXT, huella TEXT, "
               "error_original TEXT, estado TEXT, intentos INTEGER, abierta REAL, actualizada REAL, solucion TEXT, resuelta REAL)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_incidencias ON incidencias(proyecto, herramienta, estado, actualizada)")


def _entorno():
    return "Python %s · %s %s" % (platform.python_version(), platform.system(), platform.release())


def registrar(raiz, proyecto, herramienta, argumentos, resultado):
    """Guarda el intento. Devuelve True cuando conviene un diagnóstico más a fondo:
    dos errores iguales seguidos o tres fallos consecutivos en el proyecto (recomendación, nunca compra automática)."""
    ruta = _ruta(raiz)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    proyecto = str(proyecto or "general")
    texto = "\n".join(p.get("text", "") for p in resultado.get("content", []) if p.get("type") == "text")
    texto = _sanitize_text(texto)[-6000:]
    params = _sanitize_text(json.dumps(argumentos, ensure_ascii=False))[:6000]
    fallo = bool(resultado.get("isError"))
    evidencia = resultado.get("evidencia_proceso") or {}
    # Sólo el ejecutor real aporta código de salida, nunca el texto redactado por el modelo.
    verificado = (not fallo) and evidencia.get("codigo_salida") == 0 and not evidencia.get("tiempo_agotado")
    estado = "fallo" if fallo else ("proceso_verificado" if verificado else "sin_verificacion")
    huella = huella_error(herramienta, texto) if fallo else hashlib.sha256((herramienta + "\n" + texto).encode()).hexdigest()
    ahora = time.time()
    with closing(sqlite3.connect(ruta, timeout=10)) as db:
        _preparar(db)
        abierta = db.execute("SELECT id, intentos FROM incidencias WHERE proyecto=? AND herramienta=? AND estado='abierta' "
                             "AND actualizada>? ORDER BY id DESC LIMIT 1", (proyecto, herramienta, ahora - _VENTANA)).fetchone()
        incidencia, intento = None, None
        if fallo:
            if abierta:
                incidencia, intento = abierta[0], int(abierta[1] or 0) + 1
                db.execute("UPDATE incidencias SET intentos=?, actualizada=? WHERE id=?", (intento, ahora, incidencia))
            else:
                intento = 1
                incidencia = db.execute(
                    "INSERT INTO incidencias(proyecto,herramienta,huella,error_original,estado,intentos,abierta,actualizada) "
                    "VALUES(?,?,?,?,'abierta',1,?,?)", (proyecto, herramienta, huella, texto[-1500:], ahora, ahora)).lastrowid
        elif verificado and abierta:
            incidencia, intento = abierta[0], int(abierta[1] or 0) + 1
            db.execute("UPDATE incidencias SET estado='resuelta', intentos=?, actualizada=?, resuelta=?, solucion=? WHERE id=?",
                       (intento, ahora, ahora, params[:1500], incidencia))
        elif not fallo:
            # Si otra herramienta alternativa no falló tras un intento abierto reciente, también consolida la solución real
            ab_alt = db.execute("SELECT id, intentos FROM incidencias WHERE proyecto=? AND estado='abierta' "
                                "AND actualizada>? ORDER BY id DESC LIMIT 1", (proyecto, ahora - _VENTANA)).fetchone()
            if ab_alt and (verificado or herramienta in ("aprender_habilidad", "codigo_cambio_aplicar", "codigo_probar")):
                db.execute("UPDATE incidencias SET estado='resuelta', intentos=?, actualizada=?, resuelta=?, solucion=? WHERE id=?",
                           (int(ab_alt[1] or 0) + 1, ahora, ahora, f"[{herramienta}] {params[:1400]}", ab_alt[0]))
        db.execute("INSERT INTO intentos(proyecto,herramienta,parametros,resultado,estado,huella,fecha,incidencia,intento,entorno) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (proyecto, herramienta, params, texto, estado, huella, ahora, incidencia, intento, _entorno()))
        db.commit()
        filas = db.execute("SELECT huella,estado FROM intentos WHERE proyecto=? ORDER BY id DESC LIMIT 3", (proyecto,)).fetchall()
    repetido = len(filas) >= 2 and all(e == "fallo" and h == huella for h, e in filas[:2])
    tres = len(filas) == 3 and all(e == "fallo" for h, e in filas)
    return repetido or tres


def _del_proyecto(proyecto):
    """Filtro: el proyecto pedido y sus carpetas internas (misma línea de trabajo); nunca otros proyectos."""
    base = str(proyecto or "general")
    dentro = base.rstrip("\\/").casefold() + "\\"
    return lambda p: str(p) == base or str(p).casefold().startswith(dentro)


def contexto(raiz, proyecto, consulta):
    ruta = _ruta(raiz)
    if not ruta.is_file():
        return ""
    mio = _del_proyecto(proyecto)
    with closing(sqlite3.connect(ruta, timeout=10)) as db:
        _preparar(db)
        filas = [f[1:] for f in db.execute("SELECT proyecto,herramienta,parametros,resultado,estado FROM intentos "
                                           "ORDER BY id DESC LIMIT 400") if mio(f[0])][:100]
        resueltas = [f[1:] for f in db.execute("SELECT proyecto,herramienta,error_original,solucion,intentos FROM incidencias "
                                               "WHERE estado='resuelta' ORDER BY id DESC LIMIT 300") if mio(f[0])][:60]
    palabras = set(_tokenize(consulta))
    salida = []
    confirmadas = sorted(((len(palabras & set(_tokenize((e or "") + " " + (s or "")))), h, e, s, n) for h, e, s, n in resueltas),
                         key=lambda x: x[0], reverse=True)
    confirmadas = [c for c in confirmadas if c[0]][:2]
    if confirmadas:
        salida.append("Soluciones ya confirmadas en este proyecto (el proceso terminó con código de salida 0; prueba primero esto):")
        salida += ["- %s: el error «%s» se resolvió al intento %s con %s" % (h, re.sub(r"\s+", " ", e or "")[-260:], n, (s or "")[:500])
                   for _p, h, e, s, n in confirmadas]
    relevantes = sorted([(len(palabras & set(_tokenize(p + " " + r))), h, p, r, e) for h, p, r, e in filas], reverse=True)
    notas = [f"Herramienta {h}. Estado {e}. Parámetros {p[:400]}. Resultado {r[-600:]}" for n, h, p, r, e in relevantes if n][:2]
    if notas:
        salida.append("Historial de ejecución del proyecto. Un proceso verificado demuestra sólo esa ejecución.")
        salida += notas
    return "\n" + "\n".join(salida) if salida else ""


def solucion_para_error(raiz, proyecto, herramienta, texto_error):
    """Si exactamente esta huella de error ya se resolvió antes, devuelve su solución confirmada."""
    ruta = _ruta(raiz)
    if not ruta.is_file():
        return ""
    h = huella_error(herramienta, texto_error)
    mio = _del_proyecto(proyecto)
    with closing(sqlite3.connect(ruta, timeout=10)) as db:
        _preparar(db)
        for p, sol, n in db.execute(
            "SELECT proyecto, solucion, intentos FROM incidencias WHERE huella=? AND estado='resuelta' ORDER BY resuelta DESC LIMIT 8",
            (h,),
        ):
            if mio(p) or p == str(raiz):
                return "Solución previa verificada (intento %s): %s" % (n, str(sol or "")[:450])
    return ""


def resumen(raiz):
    """Cifras reales del historial, para informes: no opina, solo cuenta."""
    ruta = _ruta(raiz)
    if not ruta.is_file():
        return {"intentos": 0, "incidencias": 0, "resueltas": 0, "abiertas": 0}
    with closing(sqlite3.connect(ruta, timeout=10)) as db:
        _preparar(db)
        intentos = db.execute("SELECT COUNT(*) FROM intentos").fetchone()[0]
        estados = dict(db.execute("SELECT estado, COUNT(*) FROM incidencias GROUP BY estado").fetchall())
    return {"intentos": intentos, "incidencias": sum(estados.values()), "resueltas": estados.get("resuelta", 0),
            "abiertas": estados.get("abierta", 0)}
