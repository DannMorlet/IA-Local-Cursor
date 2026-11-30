"""Registro en vivo (en español, sin resumir) de lo que Matick está haciendo. En memoria; solo lo que viene de la
mascota, Morlet Reloj o la API se guarda también en datos\\memoria\\externos.jsonl (vista «Mascota / API»).

Cada evento tiene una versión `v`: los eventos en curso (por ejemplo el razonamiento del modelo que se va escribiendo)
se actualizan en su lugar y el cliente pide solo lo que cambió desde la última versión que vio.
"""
from __future__ import annotations

from contextlib import contextmanager
import threading
import time
import uuid
from collections import deque

_MAX_EVENTOS = 300
_MAX_TEXTO = 4000
_MAX_TEXTO_STREAM = 24000

# ── Vista «Mascota / API»: lo que NO viene de Chat ni Trabajo (Mini Clare, Morlet Reloj, API, ChatGPT, Alexa…)
# se guarda también en disco (datos\memoria\externos.jsonl) para verlo aunque Matick se reinicie.
import json as _json
from pathlib import Path as _Path

_EXTERNOS = _Path(__file__).resolve().parents[3] / "datos" / "memoria" / "externos.jsonl"
_TIPOS_EXTERNOS = {"inicio_solicitud", "peticion", "herramienta", "aviso", "error", "respuesta", "fin_solicitud",
                   "audio", "audio_error"}
_lock_ext = threading.Lock()
_ultimo_t_ext = 0.0
_OYENTES_EXT: list = []   # p. ej. sesiones_api: cada evento externo se guarda también como sesión de chat


def al_externo(fn) -> None:
    """Registra una función que recibe cada evento externo (dict con t, origen, sid, tipo, texto)."""
    if callable(fn) and fn not in _OYENTES_EXT:
        _OYENTES_EXT.append(fn)


def es_externo(origen: str) -> bool:
    o = (origen or "").strip()
    return bool(o) and o not in ("Matick", "Matick (app)") and not o.startswith("Matick (app) · EGM")


def _guardar_externo(tipo: str, texto: str, meta: dict | None) -> None:
    global _ultimo_t_ext
    meta = meta or {}
    origen = meta.get("origen") or origen_actual()
    if tipo not in _TIPOS_EXTERNOS or not es_externo(origen):
        return
    try:
        with _lock_ext:
            ahora = round(time.time(), 4)
            if ahora <= _ultimo_t_ext:
                ahora = round(_ultimo_t_ext + 0.0001, 4)
            _ultimo_t_ext = ahora
            fila = {"t": ahora, "origen": origen, "sid": meta.get("solicitud_id", ""), "tipo": tipo,
                    "texto": str(texto or "")[:_MAX_TEXTO_STREAM]}
            _EXTERNOS.parent.mkdir(parents=True, exist_ok=True)
            if _EXTERNOS.exists() and _EXTERNOS.stat().st_size > 8_000_000:   # rota: guarda el anterior una vez
                _EXTERNOS.replace(_EXTERNOS.with_suffix(".anterior.jsonl"))
            with _EXTERNOS.open("a", encoding="utf-8") as f:
                f.write(_json.dumps(fila, ensure_ascii=False) + "\n")
    except OSError:
        pass   # nunca rompe la respuesta por no poder escribir
    else:
        for fn in list(_OYENTES_EXT):
            try:
                fn(fila)
            except Exception:  # noqa: BLE001 - un oyente nunca rompe la respuesta
                pass


def audio_externo(origen: str, texto: str, ok: bool = True, ms: float = 0.0) -> None:
    """Nota de voz que llegó de fuera (p. ej. Morlet Reloj): la vista «Mascota / API» la une con la petición que sigue."""
    fila = ("%.0f ms · " % ms if ms else "") + str(texto or "")
    _guardar_externo("audio" if ok else "audio_error", fila, {"origen": origen})


def externos(desde: float = 0.0, limite: int = 400) -> list[dict]:
    """Últimos eventos de la mascota, Morlet Reloj y las apps por API (más nuevos al final)."""
    try:
        with _lock_ext:
            lineas = _EXTERNOS.read_text(encoding="utf-8").splitlines()[-4000:]
    except OSError:
        return []
    salida = []
    for linea in lineas:
        try:
            fila = _json.loads(linea)
        except ValueError:
            continue
        if fila.get("t", 0) > desde:
            salida.append(fila)
    return salida[-limite:]


_lock = threading.Lock()
_eventos: deque = deque(maxlen=_MAX_EVENTOS)
_seq = 0
_ver = 0
# Oyente por hilo: una petición de la API en modo «stream» recibe cada token y cada acción en el momento.
_hilo = threading.local()


def escuchar(funcion, origen: str = "", solicitud_id: str = "") -> None:
    """funcion(clase, datos): clase = 'delta' (tokens) o 'evento' (actividad). origen = quién pidió (app, API…)."""
    _hilo.oyente = funcion
    _hilo.origen = origen
    _hilo.solicitud_id = solicitud_id if len(solicitud_id) == 32 and all(c in "0123456789abcdef" for c in solicitud_id) else uuid.uuid4().hex[:12]
    _hilo.respuesta_ev = None


def capturar_contexto() -> dict:
    """Copia el canal de actividad actual para una tarea hija que publica avances en vivo."""
    return {nombre: getattr(_hilo, nombre, None) for nombre in ("oyente", "origen", "solicitud_id", "respuesta_ev", "silencio")}


@contextmanager
def usar_contexto(contexto: dict):
    nombres = ("oyente", "origen", "solicitud_id", "respuesta_ev", "silencio")
    previo = {nombre: getattr(_hilo, nombre, None) for nombre in nombres}
    try:
        for nombre in nombres:
            setattr(_hilo, nombre, contexto.get(nombre))
        yield
    finally:
        for nombre in nombres:
            setattr(_hilo, nombre, previo[nombre])


def dejar_de_escuchar() -> None:
    _hilo.oyente = None
    _hilo.origen = ""
    _hilo.solicitud_id = ""
    _hilo.respuesta_ev = None


def silencio(activo: bool) -> None:
    """Trabajo interno (p. ej. el traductor de ECC): lo que haga este hilo no aparece en «En vivo»."""
    _hilo.silencio = bool(activo)


def _callado() -> bool:
    return bool(getattr(_hilo, "silencio", False))


def origen_actual() -> str:
    return getattr(_hilo, "origen", "") or ""


def emitir(clase: str, datos: dict) -> None:
    """Manda al oyente de este hilo (si hay uno). Nunca rompe la inferencia si el cliente se desconectó."""
    if _callado():
        return
    oyente = getattr(_hilo, "oyente", None)
    if oyente is None:
        return
    try:
        oyente(clase, datos)
    except Exception:  # noqa: BLE001 - un cliente que cerró la conexión no detiene a Matick
        _hilo.oyente = None


def marcar_respuesta_en_vivo(evento_id: int | None) -> None:
    if _callado():
        return
    _hilo.respuesta_ev = evento_id


def _recorta(texto: str, tope: int) -> str:
    texto = str(texto or "")
    if len(texto) > tope:
        return texto[:tope] + "… (texto muy largo: aquí se muestra el inicio)"
    return texto


def registrar(tipo: str, texto: str, meta: dict | None = None) -> int:
    """tipo: peticion | modelo | razonamiento | herramienta | resultado | respuesta | aviso | error."""
    if _callado():
        return 0
    global _seq, _ver
    meta = dict(meta) if meta else {}
    origen = origen_actual()
    if origen and "origen" not in meta:
        meta["origen"] = origen
    solicitud_id = getattr(_hilo, "solicitud_id", "")
    if solicitud_id:
        meta.setdefault("solicitud_id", solicitud_id)
    with _lock:
        _seq += 1
        _ver += 1
        _eventos.append({"id": _seq, "v": _ver, "t": time.time(), "tipo": tipo,
                         "texto": _recorta(texto, _MAX_TEXTO), "meta": meta or None})
        ident = _seq
    if tipo not in ("razonamiento",):  # el razonamiento llega token por token como «delta»
        emitir("evento", {"id": ident, "tipo": tipo, "texto": _recorta(texto, _MAX_TEXTO), "meta": meta or None})
    if tipo != "respuesta" or str(texto).startswith("Respuesta final: "):   # las respuestas en vivo se guardan al final
        _guardar_externo(tipo, str(texto).removeprefix("Respuesta final: "), meta)
    return ident


def respuesta_final(texto: str, meta: dict | None = None) -> int:
    """Cierra la respuesta: si ya se escribió en vivo token por token, la deja en su lugar (sin duplicarla)."""
    ev = getattr(_hilo, "respuesta_ev", None)
    limpio = str(texto or "").strip()
    if ev is not None:
        with _lock:
            previo = next((e for e in reversed(_eventos) if e["id"] == ev), None)
        if previo is not None and limpio and previo["texto"].strip() == limpio[:_MAX_TEXTO_STREAM].strip():
            nueva = dict(previo.get("meta") or {})
            nueva.update(meta or {})
            nueva["fin"] = True
            actualizar(ev, None, nueva)
            emitir("evento", {"id": ev, "tipo": "respuesta", "texto": limpio, "meta": nueva, "final": True})
            _guardar_externo("respuesta", limpio, nueva)
            return ev
    return registrar("respuesta", "Respuesta final: " + limpio, meta)


def abrir(tipo: str, texto: str = "", meta: dict | None = None) -> int:
    """Abre un evento que se irá actualizando (streaming)."""
    if _callado():
        return 0
    return registrar(tipo, texto, meta)


def actualizar(evento_id: int, texto: str | None = None, meta: dict | None = None) -> None:
    if _callado():
        return
    global _ver
    with _lock:
        for e in reversed(_eventos):
            if e["id"] == evento_id:
                if texto is not None:
                    e["texto"] = _recorta(texto, _MAX_TEXTO_STREAM)
                if meta is not None:
                    e["meta"] = {**(e.get("meta") or {}), **dict(meta)}
                _ver += 1
                e["v"] = _ver
                return


def leer(desde: int = 0, limite: int = 120) -> dict:
    with _lock:
        nuevos = [dict(e) for e in _eventos if e["v"] > desde]
        nuevos.sort(key=lambda e: e["id"])
        return {"eventos": nuevos[-limite:], "ultimo": _ver}
