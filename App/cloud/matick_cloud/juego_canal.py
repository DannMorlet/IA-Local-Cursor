"""Canal entre Morlet y el jugador de videojuegos (2026-11-23).

- ALT+M (mantener presionado): nota de voz. Al soltar se transcribe en local (Whisper) y:
    · si hay partida en curso → orden para el jugador (jugar-canal.json);
    · si no → pregunta para Mini-Clare (/v1/mascota/pedir).
- Dudas del jugador (jugar-duda.json) → globo de Mini-Clare con botones + voz.
- Respuestas de Morlet (botón de Mini-Clare, chat de Mini-Clare o modo Live) → orden para el jugador.

Solo archivos locales y el micrófono de esta PC; nada sale de la máquina.
"""
from __future__ import annotations

import ctypes
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import envivo

RAIZ = Path(__file__).resolve().parents[3]
DATOS_JUEGOS = RAIZ / "MCP" / "servers" / "capacidades-matick" / "juegos" / "datos"
CANAL = DATOS_JUEGOS / "jugar-canal.json"
DUDA = DATOS_JUEGOS / "jugar-duda.json"
EST = DATOS_JUEGOS / "jugar-estado.json"
CTL = DATOS_JUEGOS / "jugar-control.json"

_VK_ALT, _VK_M = 0x12, 0x4D
_PARAR_JUEGO = re.compile(r"\b(deja de jugar|deten(?:er)? (?:el )?juego|termina (?:el )?juego|para de jugar|sal del juego|ya no juegues)\b", re.I)
_LOCK = threading.Lock()


def _leer(ruta: Path) -> dict[str, Any]:
    try:
        d = json.loads(ruta.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _escribir(ruta: Path, datos: dict[str, Any]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    tmp.replace(ruta)


def jugando() -> bool:
    """True si el jugador de Matick (Clásico o «Matick IA · lenguaje») está en partida ahora mismo."""
    est = _leer(EST)
    return bool(est.get("activo")) and time.time() - float(est.get("hora") or 0) < 15


def estado_en_vivo() -> dict[str, Any]:
    """Snapshot legible del estado actual del jugador, su última duda y las órdenes recientes."""
    ahora = time.time()
    est = _leer(EST)
    activo = bool(est.get("activo")) and ahora - float(est.get("hora") or 0) < 15
    duda = _leer(DUDA)
    duda_vigente = duda if (duda.get("id") and ahora - float(duda.get("t") or 0) <= 120) else None
    canal = _leer(CANAL)
    ordenes = [o for o in (canal.get("ordenes") or []) if isinstance(o, dict)][-10:]
    ctl = _leer(CTL)
    return {
        "jugando": activo,
        "estado_jugador": est if est else None,
        "duda_actual": duda_vigente,
        "ultimas_ordenes": ordenes,
        "detencion_solicitada": bool(ctl.get("detener")),
        "hora": time.strftime("%H:%M:%S"),
    }


def mandar_orden(texto: str, origen: str = "voz") -> dict[str, Any]:
    """Pasa lo que dijo/escribió Morlet al jugador. «Deja de jugar» detiene la partida."""
    texto = " ".join(str(texto or "").split())[:300]
    if not texto:
        return {"ok": False, "motivo": "vacío"}
    if _PARAR_JUEGO.search(texto):
        ctl = _leer(CTL)
        ctl["detener"] = True
        _escribir(CTL, ctl)
        envivo.registrar("aviso", "🎮 Morlet pidió dejar de jugar (%s)." % origen)
        return {"ok": True, "detener": True}
    with _LOCK:
        canal = _leer(CANAL)
        ordenes = [o for o in (canal.get("ordenes") or []) if isinstance(o, dict)][-19:]
        ordenes.append({"id": uuid.uuid4().hex[:12], "texto": texto, "origen": origen, "t": time.time()})
        _escribir(CANAL, {"ordenes": ordenes})
    envivo.registrar("aviso", "🎮 Orden para el jugador (%s): «%s»" % (origen, texto[:120]))
    return {"ok": True, "texto": texto}


# ------------------------------------------------------------------ dudas → Mini-Clare
def _vigilar_dudas(guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]], parar: threading.Event) -> None:
    ultima = str(_leer(DUDA).get("id") or "")
    while not parar.wait(0.5):
        d = _leer(DUDA)
        did = str(d.get("id") or "")
        if not did or did == ultima:
            continue
        ultima = did
        if time.time() - float(d.get("t") or 0) > 60 or not jugando():
            continue
        pregunta = str(d.get("pregunta") or "Mi Lord, ¿qué hago?")[:236]
        opciones = [str(o)[:60] for o in (d.get("opciones") or []) if str(o).strip()][:4]
        try:
            guardar_mascota({"summary": pregunta, "options": opciones, "options_kind": "juego"})
            envivo.registrar("voz", pregunta + " Contéstame con ALT+M o escríbeme en Mini-Clare.", {"mascota": True})
            envivo.registrar("aviso", "🎮 Duda del jugador: " + pregunta)
        except Exception as exc:  # noqa: BLE001
            envivo.registrar("aviso", "No pude mostrar la duda en Mini-Clare: %s" % str(exc)[:150])


# ------------------------------------------------------------------ ALT+M para hablar
def _tecla(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


def _vigilar_alt_m(server: Any, guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]], parar: threading.Event) -> None:
    from . import audio_local

    grabando, t0 = False, 0.0
    while not parar.wait(0.04):
        try:
            abajo = _tecla(_VK_ALT) and _tecla(_VK_M)
            if abajo and not grabando:
                try:
                    audio_local.GESTOR_AUDIO.iniciar_nota(idioma="es")
                except Exception as exc:  # noqa: BLE001 - p. ej. el modo Live ya usa el micrófono (y ya te escucha)
                    envivo.registrar("aviso", "🎙️ ALT+M: no pude abrir el micrófono (%s)." % str(exc)[:120])
                    while _tecla(_VK_ALT) and _tecla(_VK_M) and not parar.is_set():
                        time.sleep(0.05)
                    continue
                grabando, t0 = True, time.time()
                guardar_mascota({"summary": "🎙️ Te escucho, Mi Lord… (suelta ALT+M al terminar)", "options": []})
            elif grabando and not abajo:
                grabando = False
                try:
                    wav, dur, idioma = audio_local.GESTOR_AUDIO.detener_nota()
                except Exception as exc:  # noqa: BLE001
                    envivo.registrar("aviso", "🎙️ ALT+M: no se grabó nada (%s)." % str(exc)[:120])
                    continue
                if dur < 0.4:
                    guardar_mascota({"summary": "No alcancé a oírte: mantén ALT+M mientras hablas.", "options": []})
                    continue
                threading.Thread(target=_procesar_voz, args=(server, guardar_mascota, wav, idioma), daemon=True,
                                 name="alt-m-transcribir").start()
            elif grabando and time.time() - t0 > 60:   # tope de seguridad
                grabando = False
                try:
                    audio_local.GESTOR_AUDIO.cancelar_nota()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001 - nunca tumba el servidor
            envivo.registrar("aviso", "🎙️ ALT+M: %s" % str(exc)[:150])
            grabando = False
            time.sleep(1)


def _procesar_voz(server: Any, guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]], wav: bytes, idioma: str) -> None:
    from . import audio_local

    try:
        res = audio_local.transcribir_bytes(wav, mime="audio/wav", nombre="alt-m.wav", idioma=idioma or "es")
        texto = str(res.get("texto") or "").strip()
    except Exception as exc:  # noqa: BLE001
        guardar_mascota({"summary": "No pude entender la nota de voz: %s" % str(exc)[:150], "options": []})
        return
    if not texto:
        guardar_mascota({"summary": "No entendí lo que dijiste, Mi Lord. ¿Me lo repites?", "options": []})
        return
    envivo.registrar("aviso", "🎙️ ALT+M: «%s»" % texto[:160])
    if jugando():
        r = mandar_orden(texto, "voz ALT+M")
        guardar_mascota({"summary": ("Va, dejo de jugar." if r.get("detener") else "Entendido: «%s»" % texto[:200]), "options": []})
        return
    # Sin partida: es una pregunta normal para Mini-Clare (contesta y habla ella).
    token = str((getattr(server, "tokens", {}) or {}).get("windows-dx12") or (getattr(server, "tokens", {}) or {}).get("matick-studio-lm") or "")
    if not token:
        guardar_mascota({"summary": "Te oí: «%s», pero no pude pasárselo a Mini-Clare." % texto[:180], "options": []})
        return
    try:
        from urllib.request import Request, urlopen
        puerto = int(server.server_address[1])
        req = Request("http://127.0.0.1:%d/v1/mascota/pedir" % puerto, method="POST",
                      data=json.dumps({"texto": texto}, ensure_ascii=False).encode("utf-8"),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with urlopen(req, timeout=600) as r:
            r.read()
    except Exception as exc:  # noqa: BLE001
        guardar_mascota({"summary": "Te oí: «%s», pero Mini-Clare no pudo contestar (%s)." % (texto[:120], str(exc)[:80]), "options": []})


CONTROL_PC = RAIZ / "datos" / "temporales" / "control-pc.json"
PARAR = RAIZ / "MCP" / "servers" / "cursor-mcp" / "cursor-mcp" / "PARAR"   # lo crea la tecla Esc del aviso amarillo


def _vigilar_control(parar: threading.Event) -> None:
    """Mientras una IA juega, el aviso «Matick está usando tu computadora · Esc» se mantiene encendido;
    Esc (archivo PARAR posterior al inicio de la partida) detiene la partida, sea el jugador o NitroGen/SB3/RLlib."""
    from . import juegos_ia

    inicio = 0.0
    while not parar.wait(1.0):
        try:
            jugando_ia = jugando() or juegos_ia.motor_activo_ahora(RAIZ / "datos")["activo"]
        except Exception:  # noqa: BLE001
            jugando_ia = jugando()
        if not jugando_ia:
            inicio = 0.0
            continue
        inicio = inicio or time.time()
        try:
            if PARAR.exists() and PARAR.stat().st_mtime > inicio:
                ctl = _leer(CTL)
                ctl["detener"] = True
                _escribir(CTL, ctl)
                juegos_ia.detener_todo(RAIZ / "datos", esperar=False, motivo="Morlet presionó Esc.")
                envivo.registrar("aviso", "🎮 Presionaste Esc: Matick dejó de jugar.")
                inicio = 0.0
                continue
            _escribir(CONTROL_PC, {"activo": True, "hasta": time.time() + 4, "herramienta": "juego", "monitor": None})
        except OSError:
            pass


_HILOS: list[threading.Thread] = []
_PARAR = threading.Event()


def iniciar(server: Any, guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    """Arranca los vigilantes (una sola vez por proceso)."""
    if _HILOS:
        return
    for nombre, destino, args in (("juego-dudas", _vigilar_dudas, (guardar_mascota, _PARAR)),
                                  ("alt-m-voz", _vigilar_alt_m, (server, guardar_mascota, _PARAR)),
                                  ("aviso-control-juego", _vigilar_control, (_PARAR,))):
        h = threading.Thread(target=destino, args=args, name=nombre, daemon=True)
        h.start()
        _HILOS.append(h)
