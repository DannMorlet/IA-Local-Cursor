"""ShowUI-2B dentro de Escritorio Local: modelo ligero (2B, Qwen2-VL) especializado en ubicación visual y navegación GUI.

Dos modos reales sobre el mismo servidor llama.cpp (GGUF + mmproj en «Motores de Inferencia\\showui-2b»):
1. `showui_ubicar` (UI Grounding): le das una descripción natural («botón Configuración», «campo de búsqueda») y devuelve
   la coordenada relativa [x, y] en 0..1; opcionalmente afina con OmniParser V2 y hace clic/escribe al instante.
2. `escritorio_showui` (UI Navigation): agente ligero paso a paso (CLICK, INPUT, SELECT, HOVER, ENTER, SCROLL, ANSWER)
   alternativo y mucho más liviano que UI-TARS 1.5 · 7B (~3 GB vs ~6 GB VRAM).

Respeta siempre la palanca Escritorio Local, la tecla Esc (archivo PARAR) y Apps bloqueadas.
"""
from __future__ import annotations

import ast
import base64
import io
import json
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
CARPETA = RAIZ / "Motores de Inferencia" / "showui-2b"
MMPROJ = CARPETA / "ShowUI-2B.mmproj-f16.gguf"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOMBRE = "ShowUI-2B"
RESUMEN = ("Modelo ligero (2B) entrenado para ubicar botones, iconos y campos en tu pantalla por descripción natural "
           "([x, y] en 0..1) y navegar apps rápido usando la mitad de VRAM que UI-TARS 7B.")

PREDETERMINADA: dict[str, Any] = {
    "activo": True,
    "liberar_gpu": False,       # 2B (~3 GB VRAM): intenta convivir; actívalo si usas un chat grande y falta VRAM
    "afinar_omniparser": True,  # centra el clic con OmniParser V2 si está activo
    "max_pasos": 12,
    "max_lado": 1344,           # resolución recomendada por showlab/ShowUI-2B (múltiplo de 28)
    "monitor": 1,
}

# Prompts oficiales de showlab/ShowUI-2B
GROUNDING_SYSTEM = (
    "Based on the screenshot of the page, I give a text description and you give its corresponding location. "
    "The coordinate represents a clickable location [x, y] for an element, which is a relative coordinate "
    "on the screenshot, scaled from 0 to 1."
)

NAV_SYSTEM = (
    "You are an assistant trained to navigate the desktop screen.\n"
    "Given a task instruction, a screen observation, and an action history sequence,\n"
    "output the next action and wait for the next observation.\n"
    "Here is the action space:\n"
    "1. `CLICK`: Click on an element, value is not applicable and the position [x,y] is required.\n"
    "2. `INPUT`: Type a string into an element, value is a string to type and the position [x,y] is required.\n"
    "3. `SELECT`: Select a value for an element, value is not applicable and the position [x,y] is required.\n"
    "4. `HOVER`: Hover on an element, value is not applicable and the position [x,y] is required.\n"
    "5. `ANSWER`: Finish and answer the user when done or if user help is needed, value is the answer and position is None.\n"
    "6. `ENTER`: Press Enter, value and position are None.\n"
    "7. `SCROLL`: Scroll the screen, value is direction ('up' or 'down') and position is None.\n"
    "8. `SELECT_TEXT`: Drag/select text, value is None and position [[x1,y1], [x2,y2]].\n"
    "9. `COPY`: Copy text, value is text and position is None.\n\n"
    "Format the action as a dictionary with the following keys:\n"
    "{'action': 'ACTION_TYPE', 'value': 'element', 'position': [x,y]}\n"
    "If value or position is not applicable, set it as `None`.\n"
    "Position represents the relative coordinates on the screenshot and should be scaled to a range of 0-1.\n"
    "Never buy, pay, delete files or send messages without the user: return ANSWER asking the user instead."
)


def _archivo_config() -> Path:
    return RAIZ / "datos" / "configuracion" / "showui-2b.json"


def _buscar_gguf() -> Path | None:
    for nombre in ("ShowUI-2B.Q8_0.gguf", "ShowUI-2B.Q6_K.gguf", "ShowUI-2B.Q4_K_M.gguf", "showui-2b-q4_k_m.gguf"):
        p = CARPETA / nombre
        if p.is_file():
            return p
    if CARPETA.is_dir():
        for p in sorted(CARPETA.glob("*.gguf")):
            if "mmproj" not in p.name.lower() and p.is_file():
                return p
    return None


def _buscar_mmproj() -> Path | None:
    if MMPROJ.is_file():
        return MMPROJ
    if CARPETA.is_dir():
        for p in sorted(CARPETA.glob("*mmproj*.gguf")):
            if p.is_file():
                return p
    return None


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
            v = max(1, min(30, int(v)))
        elif k == "max_lado":
            v = max(784, min(1680, int(v) // 28 * 28))
        elif k == "monitor":
            v = max(1, min(8, int(v)))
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
    return _buscar_gguf() is not None and _buscar_mmproj() is not None


ESTADO: dict[str, Any] = {
    "trabajando": False, "tarea": "", "paso": 0, "ultimo": None, "ultima_accion": "",
    "tareas": 0, "ubicaciones": 0, "ms_ultimo": 0, "error": "", "servidor": False, "t": 0.0,
}
_LOCK = threading.Lock()


def estado() -> dict[str, Any]:
    gguf = _buscar_gguf()
    mmproj = _buscar_mmproj()
    tam = ((gguf.stat().st_size if gguf else 0) + (mmproj.stat().st_size if mmproj else 0)) / 2**30
    e = dict(ESTADO)
    e.update(
        instalado=bool(gguf and mmproj),
        nombre=NOMBRE,
        resumen=RESUMEN,
        config=leer_config(),
        carpeta=str(CARPETA.relative_to(RAIZ)),
        archivo=gguf.name if gguf else "",
        tamano_gb=round(tam, 1),
    )
    return e


# ----------------------------------------------------------------------------------------- servidor propio
class _Servidor:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.key = ""
        self.ctx_size = 6144

    def iniciar(self, ejecutable: Path, ctx_size: int = 6144) -> None:
        gguf = _buscar_gguf()
        mmproj = _buscar_mmproj()
        if not gguf or not mmproj:
            raise RuntimeError("ShowUI-2B no está instalado en «Motores de Inferencia\\showui-2b» (faltan GGUF o mmproj).")
        if self.proc and self.proc.poll() is None:
            if self.ctx_size == ctx_size:
                return
            self.detener()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.key = secrets.token_urlsafe(24)
        self.ctx_size = int(ctx_size)
        log = RAIZ / "datos" / "registros" / "showui-2b-server.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(ejecutable), "--host", "127.0.0.1", "--port", str(self.port),
            "--model", str(gguf), "--mmproj", str(mmproj), "--alias", "showui-2b",
            "--api-key", self.key, "--ctx-size", str(self.ctx_size),
            "--batch-size", "2048", "--ubatch-size", "1024",
            "--gpu-layers", "auto", "--fit", "on", "--fit-target", "256",
            "--no-webui", "--parallel", "1", "--flash-attn", "on",
            "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
            "--image-min-tokens", "256", "--image-max-tokens", "1344",
        ]
        with open(log, "ab") as salida:
            self.proc = subprocess.Popen(
                cmd, stdout=salida, stderr=subprocess.STDOUT,
                env=llama_child_environment(ejecutable),
                creationflags=_SIN_VENTANA, cwd=str(Path(ejecutable).parent),
            )
        limite = time.time() + 180
        while time.time() < limite:
            if self.proc.poll() is not None:
                raise RuntimeError("llama-server de ShowUI-2B se cerró al cargar (revisa datos\\registros\\showui-2b-server.log)")
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/health" % self.port, timeout=2) as r:
                    if r.status == 200:
                        ESTADO["servidor"] = True
                        return
            except OSError:
                pass
            time.sleep(0.5)
        self.detener()
        raise RuntimeError("ShowUI-2B tardó demasiado en cargar.")

    def detener(self) -> None:
        proc, self.proc = self.proc, None
        ESTADO["servidor"] = False
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()

    def preguntar_partes(self, partes: list[dict[str, Any]], max_tokens: int = 160) -> str:
        cuerpo = {
            "model": "showui-2b",
            "temperature": 0.0,
            "max_tokens": int(max_tokens),
            "messages": [{"role": "user", "content": partes}],
        }
        req = urllib.request.Request(
            "http://127.0.0.1:%d/v1/chat/completions" % self.port,
            data=json.dumps(cuerpo).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
        )
        with urllib.request.urlopen(req, timeout=120) as r:
            datos = json.loads(r.read())
        return str(datos["choices"][0]["message"].get("content") or "").strip()


SERVIDOR = _Servidor()


# ----------------------------------------------------------------------------------------- helpers de imagen y parseo
def _imagen_para_modelo(png_b64: str, max_lado: int) -> tuple[str, int, int, int, int]:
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
    if isinstance(captura, dict):
        return captura.get("content") or []
    return captura if isinstance(captura, list) else []


def _png_captura(captura: Any) -> str | None:
    return next((b.get("data") for b in _bloques_captura(captura)
                 if isinstance(b, dict) and b.get("type") == "image" and isinstance(b.get("data"), str)), None)


def _texto_captura(captura: Any) -> str:
    textos = [str(b.get("text")) for b in _bloques_captura(captura) if isinstance(b, dict) and b.get("text")]
    return (" ".join(textos) or repr(captura))[:300]


def _normalizar_par(x: float, y: float, nw: int = 1, nh: int = 1) -> tuple[float, float]:
    """Normaliza a [0..1] aceptando salida nativa [0..1], [0..1000] o píxeles."""
    if x > 1.0 or y > 1.0:
        if x <= 1000.0 and y <= 1000.0 and max(nw, nh) > 1000:
            x, y = x / 1000.0, y / 1000.0
        elif max(nw, nh) > 1:
            x, y = x / max(1, nw), y / max(1, nh)
        else:
            x, y = x / 1000.0, y / 1000.0
    return max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y)))


_NUM_PAR = re.compile(r"[\[\(]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\]\)]")


def interpretar_punto(salida: str, nw: int = 1, nh: int = 1) -> tuple[float, float]:
    """Extrae coordenada relativa [x, y] en 0..1 de la respuesta de ShowUI-2B."""
    texto = (salida or "").strip()
    try:
        val = ast.literal_eval(texto)
        if isinstance(val, (list, tuple)) and len(val) >= 2 and all(isinstance(v, (int, float)) for v in val[:2]):
            return _normalizar_par(float(val[0]), float(val[1]), nw, nh)
    except Exception:  # noqa: BLE001
        pass
    m = _NUM_PAR.search(texto)
    if m:
        return _normalizar_par(float(m.group(1)), float(m.group(2)), nw, nh)
    raise ValueError("ShowUI-2B no devolvió coordenadas legibles: %s" % texto[:180])


def interpretar_accion(salida: str) -> dict[str, Any]:
    """Parsea el diccionario {'action': ..., 'value': ..., 'position': ...} de ShowUI-2B Navigation."""
    texto = (salida or "").strip()
    m = re.search(r"\{[^{}]*['\"]action['\"][^{}]*\}", texto, re.S)
    candidato = m.group(0) if m else texto
    try:
        obj = ast.literal_eval(candidato)
        if isinstance(obj, dict) and obj.get("action"):
            return {
                "action": str(obj.get("action") or "").strip().upper(),
                "value": obj.get("value"),
                "position": obj.get("position"),
            }
    except Exception:  # noqa: BLE001
        pass
    # Fallback regex tolerante
    ma = re.search(r"['\"]action['\"]\s*:\s*['\"]([A-Za-z_]+)['\"]", candidato)
    if not ma:
        raise ValueError("ShowUI-2B no devolvió una acción válida: %s" % texto[:180])
    mv = re.search(r"['\"]value['\"]\s*:\s*(?:None|'([^']*)'|\"([^\"]*)\")", candidato)
    val = (mv.group(1) if mv.group(1) is not None else mv.group(2)) if mv else None
    mp = re.search(r"['\"]position['\"]\s*:\s*(\[[^\]]*(?:\[[^\]]*\][^\]]*)?\])", candidato)
    pos = None
    if mp:
        try:
            pos = ast.literal_eval(mp.group(1))
        except Exception:  # noqa: BLE001
            pos = None
    return {"action": ma.group(1).upper(), "value": val, "position": pos}


def _afinar_si_activo(png: str, fx: float, fy: float, intencion: str, conf: dict[str, Any]) -> tuple[float, float, str]:
    if not conf.get("afinar_omniparser"):
        return fx, fy, ""
    try:
        from . import modelo_decision, omniparser_matick as om
        oconf = om.leer_config()
        if not (om.instalado() and oconf.get("activo") and om.MOTOR.estado.get("cargado")):
            return fx, fy, ""

        def decidir(state: dict[str, Any], questions: dict[str, Any]) -> dict[str, Any] | None:
            r = modelo_decision.MOTOR.decidir(state, questions, workflow="ui_grounding", espera=2)
            return (r or {}).get("answers", {}).get("q")

        return om.afinar(png, fx, fy, intencion, decidir)
    except Exception:  # noqa: BLE001
        return fx, fy, ""


def _sacar_chat_si_necesario(server: Any, conf: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    local = getattr(server, "local", None)
    if not (conf.get("liberar_gpu") and local and getattr(local, "_model", None)):
        return None
    recargar = (local._model, dict(getattr(local, "_load_params", None) or {}))
    envivo.registrar("aviso", "ShowUI-2B: libero un momento el modelo de chat de la GPU.")
    try:
        local.unload(local._model)
        return recargar
    except Exception as exc:  # noqa: BLE001
        envivo.registrar("aviso", "ShowUI-2B: no pude liberar el modelo de chat (%s); cargo con lo que quepa." % str(exc)[:140])
        return None


# ----------------------------------------------------------------------------------------- funciones principales
def ubicar_y_actuar(
    server: Any,
    args: dict[str, Any],
    llamar: Callable[[str, dict[str, Any]], Any],
    puede_seguir: Callable[[], str | None],
    avisar_control: Callable[[str, dict[str, Any]], None] | None = None,
) -> str:
    """Ubica un elemento visual en pantalla por descripción con ShowUI-2B y ejecuta clic/escritura si se pidió."""
    conf = leer_config()
    if not instalado():
        return "ShowUI-2B no está instalado en «Motores de Inferencia\\showui-2b» (faltan el GGUF o el mmproj)."
    if not conf["activo"]:
        return "ShowUI-2B está apagado en Configuración → Modelos."
    desc = str(args.get("descripcion") or args.get("elemento") or args.get("texto") or "").strip()[:300]
    if not desc:
        return "showui_ubicar necesita «descripcion»: qué botón, icono o campo buscar en pantalla."
    accion = str(args.get("accion") or "clic").strip().lower()
    if accion not in {"clic", "doble", "derecho", "mover", "solo_ubicar"}:
        accion = "clic"
    if not _LOCK.acquire(blocking=False):
        return "ShowUI-2B ya está ocupado en otra acción; espera un momento."
    recargar = None
    ESTADO.update(trabajando=True, tarea="Ubicar: " + desc[:160], paso=1, error="", t=time.time())
    try:
        motivo = puede_seguir()
        if motivo:
            return motivo
        captura = llamar("pantalla_ver", {"monitor": int(conf["monitor"]), "max_lado": 1600})
        png = _png_captura(captura)
        if not png:
            return "ShowUI-2B no empezó: la captura de pantalla no devolvió imagen (%s)." % _texto_captura(captura)
        recargar = _sacar_chat_si_necesario(server, conf)
        t0 = time.time()
        SERVIDOR.iniciar(Path(server.local.executable))
        img_b64, nw, nh, w, h = _imagen_para_modelo(png, int(conf["max_lado"]))
        partes = [
            {"type": "text", "text": GROUNDING_SYSTEM},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + img_b64}},
            {"type": "text", "text": desc},
        ]
        salida = SERVIDOR.preguntar_partes(partes, max_tokens=64)
        ms = round((time.time() - t0) * 1000)
        fx, fy = interpretar_punto(salida, nw, nh)
        fx2, fy2, expl = _afinar_si_activo(png, fx, fy, desc, conf)
        x, y = round(fx2 * w), round(fy2 * h)
        ESTADO.update(ubicaciones=ESTADO["ubicaciones"] + 1, ms_ultimo=ms,
                      ultima_accion="«%s» → (%.2f, %.2f) / (%d, %d)" % (desc[:80], fx2, fy2, x, y))
        envivo.registrar("herramienta", "ShowUI-2B ubicó «%s» en (%d, %d) en %.1f s." % (desc[:80], x, y, ms / 1000))
        if accion == "solo_ubicar":
            extra = (" · " + expl) if expl else ""
            return "ShowUI-2B ubicó «%s» en [%.3f, %.3f] (píxeles x=%d, y=%d sobre %d×%d%s)." % (desc, fx2, fy2, x, y, w, h, extra)
        motivo = puede_seguir()
        if motivo:
            return motivo
        if accion == "mover":
            llamar("raton_mover", {"x": x, "y": y, "espacio": "imagen"})
            hecho = "Moví el cursor a «%s» (%d, %d)." % (desc, x, y)
        else:
            datos = {
                "x": x, "y": y, "espacio": "imagen",
                "clics": 2 if accion == "doble" else 1,
                "boton": "der" if accion == "derecho" else "izq",
            }
            if avisar_control:
                avisar_control("raton_clic", datos)
            llamar("raton_clic", datos)
            etq = {"doble": "doble clic", "derecho": "clic derecho"}.get(accion, "clic")
            hecho = "ShowUI-2B hizo %s en «%s» (%d, %d)." % (etq, desc, x, y)
        escribir = str(args.get("escribir") or "")
        if escribir:
            time.sleep(0.25)
            llamar("teclado_escribir", {"texto": escribir})
            hecho += " Escribí «%s»." % escribir[:80]
        if args.get("enter") is True:
            llamar("teclado_tecla", {"tecla": "enter"})
            hecho += " Presioné Enter."
        return hecho
    except Exception as exc:  # noqa: BLE001
        ESTADO["error"] = str(exc)[:300]
        return "ShowUI-2B falló: %s" % str(exc)[:300]
    finally:
        SERVIDOR.detener()
        if recargar:
            try:
                server.local.load(recargar[0], recargar[1])
            except Exception as exc:  # noqa: BLE001
                envivo.registrar("error", "No pude recargar el modelo de chat tras ShowUI-2B: %s" % str(exc)[:180])
        ESTADO.update(trabajando=False, ultimo=time.time())
        _LOCK.release()


def tarea(
    server: Any,
    instruccion: str,
    llamar: Callable[[str, dict[str, Any]], Any],
    puede_seguir: Callable[[], str | None],
    avisar_control: Callable[[str, dict[str, Any]], None] | None = None,
    simular: bool = False,
) -> str:
    """Ejecuta una tarea multi-paso ligera en el escritorio usando ShowUI-2B."""
    conf = leer_config()
    if not instalado():
        return "ShowUI-2B no está instalado en «Motores de Inferencia\\showui-2b» (faltan el GGUF o el mmproj)."
    if not conf["activo"]:
        return "ShowUI-2B está apagado en Configuración → Modelos."
    if not _LOCK.acquire(blocking=False):
        return "ShowUI-2B ya está haciendo otra tarea; espera a que termine."
    recargar = None
    pasos: list[str] = []
    ESTADO.update(trabajando=True, tarea=instruccion[:300], paso=0, error="", t=time.time(), ultima_accion="")
    try:
        motivo = puede_seguir()
        if motivo:
            return motivo
        prueba = llamar("pantalla_ver", {"monitor": int(conf["monitor"]), "max_lado": 1600})
        if not _png_captura(prueba):
            return "ShowUI-2B no empezó: la captura no devolvió imagen (%s)." % _texto_captura(prueba)
        recargar = _sacar_chat_si_necesario(server, conf)
        envivo.registrar("aviso", "ShowUI-2B: cargando modelo ligero de escritorio…")
        t0 = time.time()
        SERVIDOR.iniciar(Path(server.local.executable))
        envivo.registrar("aviso", "ShowUI-2B listo en %.1f s. Tarea: %s" % (time.time() - t0, instruccion[:180]))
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
                pasos.append("No pude ver la pantalla (%s)." % _texto_captura(captura))
                break
            img_b64, nw, nh, w, h = _imagen_para_modelo(png, int(conf["max_lado"]))
            partes: list[dict[str, Any]] = [
                {"type": "text", "text": NAV_SYSTEM},
                {"type": "text", "text": "Task: " + instruccion},
            ]
            if historial:
                partes.append({"type": "text", "text": "Past actions:\n" + "\n".join(historial[-6:])})
            partes.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + img_b64}})
            t = time.time()
            salida = SERVIDOR.preguntar_partes(partes, max_tokens=160)
            ms = round((time.time() - t) * 1000)
            act = interpretar_accion(salida)
            tipo = act["action"]
            val = act["value"]
            pos = act["position"]
            linea = "Paso %d (%.1f s): %s %s" % (n, ms / 1000, tipo, str(pos or val or "")[:120])
            ESTADO.update(ultima_accion=linea, ms_ultimo=ms)
            envivo.registrar("herramienta", "ShowUI-2B · " + linea)
            historial.append(salida[:220])
            if simular:
                if isinstance(pos, (list, tuple)) and len(pos) >= 2 and isinstance(pos[0], (int, float)):
                    fx, fy = _normalizar_par(float(pos[0]), float(pos[1]), nw, nh)
                    linea += " · en captura (%d×%d) sería x=%d, y=%d" % (w, h, round(fx * w), round(fy * h))
                pasos.append("Simulación (no se movió nada): " + linea)
                break
            if tipo in ("ANSWER", "STOP", "FINISH", "DONE"):
                pasos.append("Terminé: " + str(val or "Tarea completada."))
                break
            if tipo in ("CLICK", "SELECT", "TAP", "HOVER", "INPUT"):
                if not (isinstance(pos, (list, tuple)) and len(pos) >= 2 and isinstance(pos[0], (int, float))):
                    pasos.append("ShowUI-2B pidió %s sin coordenadas válidas." % tipo)
                    break
                fx, fy = _normalizar_par(float(pos[0]), float(pos[1]), nw, nh)
                fx, fy, _ = _afinar_si_activo(png, fx, fy, instruccion, conf)
                x, y = round(fx * w), round(fy * h)
                if tipo == "HOVER":
                    llamar("raton_mover", {"x": x, "y": y, "espacio": "imagen"})
                else:
                    datos = {"x": x, "y": y, "espacio": "imagen", "clics": 1, "boton": "izq"}
                    if avisar_control:
                        avisar_control("raton_clic", datos)
                    llamar("raton_clic", datos)
                if tipo == "INPUT" and val:
                    time.sleep(0.2)
                    llamar("teclado_escribir", {"texto": str(val)})
            elif tipo == "ENTER":
                llamar("teclado_tecla", {"tecla": "enter"})
            elif tipo == "SCROLL":
                d = str(val or "down").lower()
                llamar("raton_rueda", {"cantidad": 5 if d in ("up", "right") else -5, "horizontal": d in ("left", "right")})
            elif tipo == "SELECT_TEXT" and isinstance(pos, (list, tuple)) and len(pos) == 2 and isinstance(pos[0], (list, tuple)):
                fx1, fy1 = _normalizar_par(float(pos[0][0]), float(pos[0][1]), nw, nh)
                fx2, fy2 = _normalizar_par(float(pos[1][0]), float(pos[1][1]), nw, nh)
                llamar("raton_arrastrar", {"x1": round(fx1 * w), "y1": round(fy1 * h), "x2": round(fx2 * w), "y2": round(fy2 * h), "espacio": "imagen"})
            elif tipo == "COPY":
                llamar("teclado_tecla", {"tecla": "ctrl+c"})
            else:
                pasos.append("ShowUI-2B pidió una acción no reconocida: %s" % tipo)
                break
            time.sleep(0.6)
        else:
            pasos.append("Llegué al tope de %d pasos sin terminar." % conf["max_pasos"])
        ESTADO["tareas"] += 1
        return "ShowUI-2B hizo %d paso(s). %s\nÚltimos pasos:\n%s" % (
            ESTADO["paso"], pasos[-1] if pasos else "", "\n".join(historial[-5:]))
    except Exception as exc:  # noqa: BLE001
        ESTADO["error"] = str(exc)[:300]
        return "ShowUI-2B falló: %s" % str(exc)[:300]
    finally:
        SERVIDOR.detener()
        if recargar:
            try:
                server.local.load(recargar[0], recargar[1])
            except Exception as exc:  # noqa: BLE001
                envivo.registrar("error", "No pude recargar el modelo de chat tras ShowUI-2B: %s" % str(exc)[:180])
        ESTADO.update(trabajando=False, ultimo=time.time())
        _LOCK.release()


UBICAR_TOOL = {
    "type": "function",
    "function": {
        "name": "showui_ubicar",
        "description": (
            "ShowUI-2B (modelo visual ligero de 2B): ubica un botón, icono, enlace o campo en la pantalla por su "
            "descripción natural (p. ej. «botón Configuración», «campo de búsqueda», «icono de reproducir») y hace "
            "clic o escribe ahí al instante. Más rápido y liviano que UI-TARS 7B para acciones puntuales."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "descripcion": {"type": "string", "description": "Descripción visual o texto del botón/campo a ubicar."},
                "accion": {"type": "string", "enum": ["clic", "doble", "derecho", "mover", "solo_ubicar"]},
                "escribir": {"type": "string", "description": "Opcional: texto a escribir tras hacer clic."},
                "enter": {"type": "boolean", "description": "Opcional: presionar Enter después de escribir."},
            },
            "required": ["descripcion"],
        },
    },
}

TAREA_TOOL = {
    "type": "function",
    "function": {
        "name": "escritorio_showui",
        "description": (
            "ShowUI-2B: agente visual ligero (2B) para completar tareas rápidas de varios clics en pantalla "
            "usando menos VRAM que UI-TARS 7B. Respeta Escritorio Local, Esc y Apps bloqueadas."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tarea": {"type": "string", "description": "Qué debe lograr en la pantalla, concreto y claro."},
            },
            "required": ["tarea"],
        },
    },
}

NOMBRES_TOOLS = {"showui_ubicar", "escritorio_showui"}
