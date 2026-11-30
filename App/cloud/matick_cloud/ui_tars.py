"""UI-TARS 1.5 · 7B dentro de Escritorio Local: un modelo de visión entrenado para manejar escritorios.

Ciclo: captura (pantalla_ver) → UI-TARS responde «Thought: … Action: click(…)» → Matick ejecuta la acción con las mismas
manos de Escritorio Local (raton_clic, teclado_escribir, teclado_tecla, raton_rueda, raton_arrastrar, con espacio="imagen")
→ nueva captura … hasta finished(), call_user(), el tope de pasos, la tecla Esc (archivo PARAR) o la palanca apagada.

Corre en su propio llama-server (GGUF Q4_K_M + mmproj de «Motores de Inferencia\\ui-tars»). Ocupa ~6 GB, así que, si
`liberar_gpu` está activo, saca el modelo de chat de la tarjeta mientras trabaja y lo vuelve a cargar al terminar.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import envivo
from .local_engine import llama_child_environment

RAIZ = Path(__file__).resolve().parents[3]
CARPETA = RAIZ / "Motores de Inferencia" / "ui-tars"
GGUF = CARPETA / "UI-TARS-1.5-7B.Q4_K_M.gguf"
MMPROJ = CARPETA / "UI-TARS-1.5-7B.mmproj-f16.gguf"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOMBRE = "UI-TARS 1.5 · 7B"
RESUMEN = ("Ve tu pantalla y la maneja como una persona: decide dónde hacer clic, qué escribir y qué teclas usar, paso a "
           "paso, hasta terminar. Es la mano experta de Escritorio Local para tareas de varios clics en apps.")

PREDETERMINADA: dict[str, Any] = {
    "activo": True,
    "liberar_gpu": True,     # saca el modelo de chat de la GPU mientras UI-TARS trabaja (8 GB no alcanzan para ambos)
    "max_pasos": 15,
    "max_lado": 1288,        # lado mayor de la captura que ve UI-TARS (múltiplo de 28; más grande = más preciso y lento)
    "monitor": 1,
    "coordenadas": "auto",   # auto | absolutas | mil (0-1000)
}

PROMPT = """You are a GUI agent. You are given a task and your action history, with screenshots. You need to perform the next action to complete the task.

## Output Format
```
Thought: ...
Action: ...
```

## Action Space
click(start_box='<|box_start|>(x1,y1)<|box_end|>')
left_double(start_box='<|box_start|>(x1,y1)<|box_end|>')
right_single(start_box='<|box_start|>(x1,y1)<|box_end|>')
drag(start_box='<|box_start|>(x1,y1)<|box_end|>', end_box='<|box_start|>(x3,y3)<|box_end|>')
hotkey(key='')
type(content='') #If you want to submit your input, use "\\n" at the end of `content`.
scroll(start_box='<|box_start|>(x1,y1)<|box_end|>', direction='down or up or right or left')
wait() #Sleep for 5s and take a screenshot to check for any changes.
finished(content='xxx') # Use escape characters \\', \\", and \\n in content part to ensure we can parse the content in normal python string format.
call_user() # Submit the task and call the user when the task is unsolvable, or when you need the user's help.

## Note
- Use Spanish in `Thought` part.
- Write a small plan and finally summarize your next action (with its target element) in one sentence in `Thought` part.
- Never buy, pay, delete files, send messages or emails, or accept terms without the user: use call_user() instead.
- The computer runs Windows 11.

## User Instruction
"""


def _archivo_config() -> Path:
    return RAIZ / "datos" / "configuracion" / "ui-tars.json"


def leer_config() -> dict[str, Any]:
    conf = dict(PREDETERMINADA)
    try:
        g = json.loads(_archivo_config().read_text(encoding="utf-8"))
        if isinstance(g, dict):
            conf.update({k: g[k] for k in PREDETERMINADA if k in g})
    except (OSError, ValueError):
        pass
    return conf


def guardar_config(cambios: dict[str, Any]) -> dict[str, Any]:
    conf = leer_config()
    for k, v in (cambios or {}).items():
        if k not in PREDETERMINADA:
            continue
        if k == "max_pasos":
            v = max(1, min(40, int(v)))
        elif k == "max_lado":
            v = max(812, min(1932, int(v) // 28 * 28))
        elif k == "monitor":
            v = max(1, min(8, int(v)))
        elif k == "coordenadas":
            if v not in ("auto", "absolutas", "mil"):
                raise ValueError("coordenadas debe ser auto, absolutas o mil")
        else:
            v = v is True
        conf[k] = v
    ruta = _archivo_config()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)
    return conf


def instalado() -> bool:
    return GGUF.is_file() and MMPROJ.is_file()


ESTADO: dict[str, Any] = {"trabajando": False, "tarea": "", "paso": 0, "ultimo": None, "ultima_accion": "",
                          "tareas": 0, "error": "", "servidor": False, "t": 0.0}
_LOCK = threading.Lock()


def estado() -> dict[str, Any]:
    e = dict(ESTADO)
    e.update(instalado=instalado(), nombre=NOMBRE, resumen=RESUMEN, config=leer_config(),
             carpeta=str(CARPETA.relative_to(RAIZ)),
             tamano_gb=round(((GGUF.stat().st_size if GGUF.is_file() else 0) + (MMPROJ.stat().st_size if MMPROJ.is_file() else 0)) / 2**30, 1))
    return e


# ----------------------------------------------------------------------------------------- servidor propio
class _Servidor:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.key = ""
        self.ctx_size = 12288

    def iniciar(self, ejecutable: Path, ctx_size: int = 12288) -> None:
        if self.proc and self.proc.poll() is None:
            if self.ctx_size == ctx_size:
                return
            self.detener()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.key = secrets.token_urlsafe(24)
        self.ctx_size = int(ctx_size)
        log = RAIZ / "datos" / "registros" / "ui-tars-server.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [str(ejecutable), "--host", "127.0.0.1", "--port", str(self.port), "--model", str(GGUF),
               "--mmproj", str(MMPROJ), "--alias", "ui-tars", "--api-key", self.key, "--ctx-size", str(self.ctx_size),
               "--batch-size", "2048", "--ubatch-size", "1024",
               "--gpu-layers", "auto", "--fit", "on", "--fit-target", "320", "--no-webui", "--parallel", "1", "--flash-attn", "on",
               "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
               # Qwen2.5-VL (base de UI-TARS) ubica mal con menos de 1024 tokens de imagen (aviso de llama.cpp); con el
               # rango fijo, llama.cpp no vuelve a escalar la captura y las coordenadas corresponden a la imagen enviada.
               "--image-min-tokens", "1024", "--image-max-tokens", "2600"]
        with open(log, "ab") as salida:
            self.proc = subprocess.Popen(cmd, stdout=salida, stderr=subprocess.STDOUT, env=llama_child_environment(ejecutable),
                                         creationflags=_SIN_VENTANA, cwd=str(Path(ejecutable).parent))
        limite = time.time() + 240
        while time.time() < limite:
            if self.proc.poll() is not None:
                raise RuntimeError("llama-server de UI-TARS se cerró al cargar (revisa datos\\registros\\ui-tars-server.log)")
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/health" % self.port, timeout=2) as r:
                    if r.status == 200:
                        ESTADO["servidor"] = True
                        return
            except OSError:
                pass
            time.sleep(1)
        self.detener()
        raise RuntimeError("UI-TARS tardó más de 4 minutos en cargar")

    def detener(self) -> None:
        proc, self.proc = self.proc, None
        ESTADO["servidor"] = False
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    def preguntar(self, texto: str, imagen_b64: str) -> str:
        cuerpo = {"model": "ui-tars", "temperature": 0.0, "max_tokens": 400,
                  "messages": [{"role": "user", "content": [
                      {"type": "text", "text": texto},
                      {"type": "image_url", "image_url": {"url": "data:image/png;base64," + imagen_b64}}]}]}
        req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % self.port, data=json.dumps(cuerpo).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key})
        with urllib.request.urlopen(req, timeout=180) as r:
            datos = json.loads(r.read())
        return str(datos["choices"][0]["message"].get("content") or "")


SERVIDOR = _Servidor()


# ----------------------------------------------------------------------------------------- acciones
_ACCION = re.compile(r"Action:\s*(.+)", re.S)
_PUNTO = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*(?:,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*)?\)")
_TECLAS = {"arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "escape": "esc",
           "return": "enter", "control": "ctrl", "cmd": "win", "command": "win", "meta": "win", "super": "win",
           "pageup": "pageup", "pagedown": "pagedown", "space": "space", "backspace": "backspace", "delete": "delete"}


def interpretar(salida: str) -> tuple[str, str, dict[str, Any]]:
    """(pensamiento, nombre_accion, argumentos crudos) a partir de la respuesta de UI-TARS."""
    pens = re.search(r"Thought:\s*(.*?)(?:\n\s*Action:|$)", salida, re.S)
    m = _ACCION.search(salida)
    if not m:
        raise ValueError("UI-TARS no devolvió una acción: %s" % salida[:200])
    accion = m.group(1).strip()  # sin cortar en líneas: type(content='…') puede traer saltos de línea reales
    nombre = re.match(r"([a-z_]+)\s*\(", accion)
    if not nombre:
        raise ValueError("Acción ilegible: %s" % accion[:200])
    args: dict[str, Any] = {}
    for clave in ("start_box", "end_box", "key", "content", "direction"):
        mm = re.search(clave + r"\s*=\s*'((?:[^'\\]|\\.)*)'", accion) or re.search(clave + r'\s*=\s*"((?:[^"\\]|\\.)*)"', accion)
        if mm:
            valor = mm.group(1)
            if clave == "content":
                valor = valor.replace("\\n", "\n").replace("\\'", "'").replace('\\"', '"')
            args[clave] = valor
    return (pens.group(1).strip() if pens else ""), nombre.group(1), args


def _punto(caja: str, ancho_env: int, alto_env: int, ancho_img: int, alto_img: int, modo: str) -> tuple[float, float]:
    """Coordenadas de UI-TARS → píxeles de la captura de pantalla_ver (espacio «imagen» de Escritorio Local)."""
    m = _PUNTO.search(caja or "")
    if not m:
        raise ValueError("sin coordenadas en %r" % caja)
    x, y = float(m.group(1)), float(m.group(2))
    if m.group(3) is not None:  # caja (x1,y1,x2,y2): su centro
        x, y = (x + float(m.group(3))) / 2, (y + float(m.group(4))) / 2
    if modo == "mil":  # «auto» = absolutas: UI-TARS 1.5 da píxeles de la imagen que vio
        return x / 1000 * ancho_img, y / 1000 * alto_img
    return x * ancho_img / ancho_env, y * alto_img / alto_env  # absolutas en la imagen que vio UI-TARS


def _imagen_para_modelo(png_b64: str, max_lado: int) -> tuple[str, int, int, int, int]:
    """Redimensiona la captura a múltiplos de 28 (como Qwen2.5-VL), para que sus coordenadas se puedan convertir exacto."""
    from PIL import Image
    img = Image.open(io.BytesIO(base64.b64decode(png_b64))).convert("RGB")
    w, h = img.size
    escala = min(1.0, max_lado / max(w, h))
    nw, nh = max(28, round(w * escala / 28) * 28), max(28, round(h * escala / 28) * 28)
    if (nw, nh) != (w, h):
        img = img.resize((nw, nh))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    return base64.b64encode(buf.getvalue()).decode("ascii"), nw, nh, w, h


def _bloques_captura(captura: Any) -> list[Any]:
    """El MCP puede devolver {"content": [...]} o la lista de bloques directa."""
    if isinstance(captura, dict):
        return captura.get("content") or []
    return captura if isinstance(captura, list) else []


def _png_captura(captura: Any) -> str | None:
    return next((b.get("data") for b in _bloques_captura(captura)
                 if isinstance(b, dict) and b.get("type") == "image" and isinstance(b.get("data"), str)), None)


def _texto_captura(captura: Any) -> str:
    textos = [str(b.get("text")) for b in _bloques_captura(captura) if isinstance(b, dict) and b.get("text")]
    return (" ".join(textos) or repr(captura))[:300]


def _omniparser_listo() -> bool:
    """¿Se afinan los clics con OmniParser V2? Si sí, lo carga ya (falla → UI-TARS sigue solo)."""
    try:
        from . import omniparser_matick as om
        conf = om.leer_config()
        if not (om.instalado() and conf["activo"] and conf["afinar_uitars"]):
            return False
        with om.MOTOR.lock:
            if om.MOTOR.proc is None or om.MOTOR.proc.poll() is not None:
                envivo.registrar("aviso", "OmniParser V2: cargando para afinar los clics de UI-TARS…")
                om.MOTOR._arrancar()
        return True
    except Exception as exc:  # noqa: BLE001
        envivo.registrar("aviso", "OmniParser V2 no cargó (%s); UI-TARS hace clic sin ajuste." % str(exc)[:150])
        return False


def _afinar(png: str, fx: float, fy: float, intencion: str) -> tuple[float, float, str]:
    try:
        from . import modelo_decision, omniparser_matick as om

        def decidir(state: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any] | None:
            r = modelo_decision.MOTOR.decidir(state, questions, workflow="ui_grounding", espera=2)
            return (r or {}).get("answers", {}).get("q")

        return om.afinar(png, fx, fy, intencion, decidir)
    except Exception as exc:  # noqa: BLE001
        return fx, fy, "No pude afinar con OmniParser (%s); dejé el punto de UI-TARS." % str(exc)[:120]


def tarea(server: Any, instruccion: str, llamar: Callable[[str, dict[str, Any]], Any],
          puede_seguir: Callable[[], str | None], avisar_control: Callable[[str, dict[str, Any]], None] | None = None,
          simular: bool = False) -> str:
    """Ejecuta una tarea de escritorio con UI-TARS. `llamar(nombre, args)` usa las herramientas MCP de Escritorio Local;
    `puede_seguir()` devuelve el motivo para parar (palanca apagada, Esc) o None.
    `simular=True`: mira la pantalla una vez y dice qué haría, sin tocar el ratón ni el teclado."""
    conf = leer_config()
    if not instalado():
        return "UI-TARS no está instalado en «Motores de Inferencia\\ui-tars» (faltan el GGUF o el mmproj)."
    if not conf["activo"]:
        return "UI-TARS está apagado en Configuración → Modelos."
    if not _LOCK.acquire(blocking=False):
        return "UI-TARS ya está haciendo otra tarea; espera a que termine."
    recargar: tuple[str, dict[str, Any]] | None = None
    pasos: list[str] = []
    ESTADO.update(trabajando=True, tarea=instruccion[:300], paso=0, error="", t=time.time(), ultima_accion="")
    try:
        motivo = puede_seguir()
        if motivo:
            return motivo
        # Primero comprobar que se ve la pantalla: si no, no tiene caso sacar el modelo de chat ni cargar UI-TARS.
        prueba = llamar("pantalla_ver", {"monitor": int(conf["monitor"]), "max_lado": 1600})
        if not _png_captura(prueba):
            return "UI-TARS no empezó: la captura de pantalla no devolvió imagen. Respuesta de pantalla_ver: %s" % _texto_captura(prueba)
        local = server.local
        if conf["liberar_gpu"] and getattr(local, "_model", None):
            recargar = (local._model, dict(getattr(local, "_load_params", None) or {}))
            envivo.registrar("aviso", "UI-TARS: saco un momento el modelo de chat de la tarjeta de video para tener espacio.")
            try:
                local.unload(local._model)
            except Exception as exc:  # noqa: BLE001
                recargar = None
                envivo.registrar("aviso", "UI-TARS: no pude sacar el modelo de chat (%s); cargo UI-TARS con lo que quepa." % str(exc)[:150])
        afinar = _omniparser_listo()  # OmniParser se carga ANTES que UI-TARS: así --fit de UI-TARS cuenta su VRAM
        envivo.registrar("aviso", "UI-TARS 1.5 · 7B: cargando el modelo de escritorio…")
        t0 = time.time()
        SERVIDOR.iniciar(Path(local.executable))
        envivo.registrar("aviso", "UI-TARS listo en %.0f s. Tarea: %s" % (time.time() - t0, instruccion[:200]))
        historial: list[str] = []
        for n in range(1, int(conf["max_pasos"]) + 1):
            motivo = puede_seguir()
            if motivo:
                pasos.append("Me detuve: " + motivo)
                break
            ESTADO["paso"] = n
            captura = llamar("pantalla_ver", {"monitor": int(conf["monitor"]), "max_lado": 1600})
            png = _png_captura(captura)
            if not png:
                pasos.append("No pude ver la pantalla. Respuesta de pantalla_ver: %s" % _texto_captura(captura))
                break
            img_b64, nw, nh, w, h = _imagen_para_modelo(png, int(conf["max_lado"]))
            texto = PROMPT + instruccion + ("\n\n## Action History\n" + "\n".join(historial[-8:]) if historial else "")
            t = time.time()
            salida = SERVIDOR.preguntar(texto, img_b64)
            pens, accion, args = interpretar(salida)
            linea = "Paso %d (%.1f s): %s → %s" % (n, time.time() - t, pens[:160], salida.split("Action:")[-1].strip()[:160])
            ESTADO["ultima_accion"] = linea
            envivo.registrar("herramienta", "UI-TARS · " + linea)
            historial.append("Step %d: %s Action: %s" % (n, pens[:200], salida.split("Action:")[-1].strip()[:200]))
            if simular:
                if accion in ("click", "left_double", "right_single", "scroll", "drag") and args.get("start_box"):
                    x, y = _punto(args["start_box"], nw, nh, w, h, conf["coordenadas"])
                    linea += " · en la captura (%d×%d) sería x=%d, y=%d" % (w, h, round(x), round(y))
                    if afinar and accion != "drag":
                        ax, ay, expl = _afinar(png, x / w, y / h, pens)
                        linea += " · %s → x=%d, y=%d" % (expl, round(ax * w), round(ay * h))
                pasos.append("Simulación (no se movió nada): " + linea)
                break
            if accion == "finished":
                pasos.append("Terminé: " + args.get("content", "").strip())
                break
            if accion == "call_user":
                pasos.append("Necesito tu ayuda para seguir: " + (pens or "UI-TARS pidió a la persona continuar."))
                break
            if accion == "wait":
                time.sleep(3)
                continue
            modo = conf["coordenadas"]
            if accion in ("click", "left_double", "right_single"):
                x, y = _punto(args.get("start_box", ""), nw, nh, w, h, modo)
                if afinar:  # OmniParser lleva el clic al centro del botón real (+ Modelo de Decisión si hay varios)
                    ax, ay, expl = _afinar(png, x / w, y / h, pens)
                    x, y = ax * w, ay * h
                    envivo.registrar("herramienta", "OmniParser V2 · " + expl)
                datos = {"x": round(x), "y": round(y), "espacio": "imagen",
                         "clics": 2 if accion == "left_double" else 1, "boton": "der" if accion == "right_single" else "izq"}
                if avisar_control:
                    avisar_control("raton_clic", datos)
                llamar("raton_clic", datos)
            elif accion == "drag":
                x1, y1 = _punto(args.get("start_box", ""), nw, nh, w, h, modo)
                x2, y2 = _punto(args.get("end_box", ""), nw, nh, w, h, modo)
                llamar("raton_arrastrar", {"x1": round(x1), "y1": round(y1), "x2": round(x2), "y2": round(y2), "espacio": "imagen"})
            elif accion == "hotkey":
                teclas = [_TECLAS.get(k.lower(), k.lower()) for k in re.split(r"[\s+]+", args.get("key", "").strip()) if k]
                if teclas:
                    llamar("teclado_tecla", {"tecla": "+".join(teclas)})
            elif accion == "type":
                contenido = args.get("content", "")
                enviar = contenido.endswith("\n")
                if contenido.rstrip("\n"):
                    llamar("teclado_escribir", {"texto": contenido.rstrip("\n")})
                if enviar:
                    llamar("teclado_tecla", {"tecla": "enter"})
            elif accion == "scroll":
                direccion = args.get("direction", "down").lower()
                datos = {"cantidad": 5 if direccion in ("up", "right") else -5, "horizontal": direccion in ("left", "right")}
                if args.get("start_box"):
                    x, y = _punto(args["start_box"], nw, nh, w, h, modo)
                    datos.update(x=round(x), y=round(y), espacio="imagen")
                llamar("raton_rueda", datos)
            else:
                pasos.append("UI-TARS pidió una acción que no conozco: %s" % accion)
                break
            time.sleep(0.8)  # que la pantalla se asiente antes de la siguiente captura
        else:
            pasos.append("Llegué al tope de %d pasos sin terminar." % conf["max_pasos"])
        ESTADO["tareas"] += 1
        return ("UI-TARS hizo %d paso(s). %s\nÚltimos pasos:\n%s" % (
            ESTADO["paso"], pasos[-1] if pasos else "", "\n".join(historial[-5:])))
    except Exception as exc:  # noqa: BLE001 - se dice tal cual; Matick sigue
        ESTADO["error"] = str(exc)[:300]
        return "UI-TARS falló: %s" % str(exc)[:300]
    finally:
        SERVIDOR.detener()
        if recargar:
            try:
                envivo.registrar("aviso", "UI-TARS terminó; vuelvo a cargar el modelo de chat…")
                server.local.load(recargar[0], recargar[1])
            except Exception as exc:  # noqa: BLE001
                envivo.registrar("error", "No pude volver a cargar el modelo de chat: %s" % str(exc)[:200])
        ESTADO.update(trabajando=False, ultimo=time.time())
        _LOCK.release()


_OJOS_STATE: dict[str, Any] = {"activo": False, "recargar": None, "juego": ""}


def ojos_juego_path() -> Path:
    return RAIZ / "datos" / "temporales" / "ojos-juego.json"


def _limpiar_ojos_json() -> None:
    try:
        ojos_juego_path().unlink()
    except OSError:
        pass


def iniciar_ojos_juego(server: Any, juego: str = "") -> bool:
    """Enciende UI-TARS 1.5 · 7B ligero (ctx 3072) como ojos en tiempo real del jugador de videojuegos."""
    conf = leer_config()
    if not instalado() or not conf.get("activo"):
        return False
    if not _LOCK.acquire(timeout=5):
        return False
    try:
        if _OJOS_STATE["activo"] and SERVIDOR.proc and SERVIDOR.proc.poll() is None:
            _OJOS_STATE["juego"] = juego
            return True
        local = getattr(server, "local", None)
        if not local or not getattr(local, "executable", None):
            return False
        recargar = None
        if conf.get("liberar_gpu") and getattr(local, "_model", None):
            recargar = (local._model, dict(getattr(local, "_load_params", None) or {}))
            envivo.registrar("aviso", "UI-TARS 1.5 · 7B: libero un momento el modelo de chat para ver el juego con máxima precisión.")
            try:
                local.unload(local._model)
            except Exception:  # noqa: BLE001
                recargar = None
        envivo.registrar("aviso", "UI-TARS 1.5 · 7B: cargando ojos rápidos para «%s»…" % (juego or "el juego"))
        t0 = time.time()
        SERVIDOR.iniciar(Path(local.executable), ctx_size=3072)
        p = ojos_juego_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "base": "http://127.0.0.1:%d/v1" % SERVIDOR.port,
            "key": SERVIDOR.key,
            "modelo": "ui-tars",
            "tipo": "uitars",
            "juego": juego,
            "t": time.time(),
        }, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        _OJOS_STATE.update(activo=True, recargar=recargar, juego=juego)
        ESTADO.update(trabajando=True, tarea="Ojos en vivo: " + (juego or "videojuego"), t=time.time())
        envivo.registrar("aviso", "UI-TARS 1.5 · 7B listo para jugar «%s» en %.1f s." % (juego or "el juego", time.time() - t0))
        return True
    except Exception as exc:  # noqa: BLE001 - el jugador sigue con el resto de motores si falla UI-TARS
        _limpiar_ojos_json()
        ESTADO["error"] = str(exc)[:250]
        envivo.registrar("aviso", "UI-TARS no pudo iniciar ojos de juego (%s); el jugador usará respaldo local." % str(exc)[:140])
        return False
    finally:
        _LOCK.release()


def detener_ojos_juego(server: Any) -> None:
    """Apaga UI-TARS al terminar el juego y recarga el modelo de chat previo si se liberó GPU."""
    with _LOCK:
        _limpiar_ojos_json()
        era_activo = _OJOS_STATE.get("activo")
        recargar = _OJOS_STATE.get("recargar")
        _OJOS_STATE.update(activo=False, recargar=None, juego="")
        if era_activo:
            SERVIDOR.detener()
            ESTADO.update(trabajando=False, ultimo=time.time())
        local = getattr(server, "local", None)
        if era_activo and recargar and local is not None:
            try:
                envivo.registrar("aviso", "Partida terminada; recargando modelo de chat en la tarjeta de video…")
                local.load(recargar[0], recargar[1])
            except Exception as exc:  # noqa: BLE001
                envivo.registrar("aviso", "No pude recargar el modelo de chat tras UI-TARS: %s" % str(exc)[:150])


HERRAMIENTA = {"type": "function", "function": {
    "name": "escritorio_uitars",
    "description": ("UI-TARS 1.5 · 7B: modelo experto en manejar Windows. Le das una tarea de escritorio en una frase "
                    "(p. ej. «abre el Bloc de notas y escribe hola», «en Spotify busca Luis Miguel y dale play») y él solo "
                    "mira la pantalla, hace los clics, escribe y usa teclas hasta terminar; te devuelve qué hizo. Úsalo para "
                    "tareas de varios pasos dentro de apps. Tarda: carga ~30-60 s y cada paso unos segundos."),
    "parameters": {"type": "object", "properties": {
        "tarea": {"type": "string", "description": "Qué debe lograr en la pantalla, concreto y completo, en español o inglés."}},
        "required": ["tarea"]}}}
