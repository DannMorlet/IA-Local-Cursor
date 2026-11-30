"""OmniParser V2 en Escritorio Local: «lee» la pantalla como una lista numerada de botones y textos con su lugar exacto.

- Herramientas para el modelo de chat: `pantalla_elementos` (lista numerada) y `clic_elemento` (clic por número, sin
  calcular coordenadas): un modelo chico (Gemma E2B) atina mucho mejor así que estimando píxeles.
- Ajuste fino de UI-TARS (`afinar`): cuando UI-TARS propone un clic, se mueve al centro del elemento real que lo contiene o
  está más cerca; si hay varios candidatos, el Modelo de Decisión elige el que coincide con lo que UI-TARS quería.
Corre en su propio proceso (`omniparser_worker.py`) con el venv de «Motores de Inferencia\\omniparser».
"""
from __future__ import annotations

import base64
import json
import math
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import envivo, gpu_ram_tuner

RAIZ = Path(__file__).resolve().parents[3]
CARPETA = RAIZ / "Motores de Inferencia" / "omniparser"
REPO = CARPETA / "OmniParser-master"
PYTHON = CARPETA / "venv" / "Scripts" / "python.exe"
WORKER = Path(__file__).with_name("omniparser_worker.py")
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOMBRE = "OmniParser V2"
RESUMEN = ("Lee tu pantalla y la convierte en una lista numerada de botones, iconos y textos con su lugar exacto. Así "
           "Matick hace clic «en el #12» sin adivinar píxeles y afina los clics de UI-TARS al botón real.")

PREDETERMINADA: dict[str, Any] = {
    "activo": True,
    "describir_iconos": True,   # Florence-2 describe los iconos sin texto (más lento, más útil)
    "afinar_uitars": True,      # ajusta cada clic de UI-TARS al elemento real
    "dispositivo": "cuda",
    "max_elementos": 80,        # cuántos elementos lista para el modelo de chat
}


def _archivo_config() -> Path:
    return RAIZ / "datos" / "configuracion" / "omniparser.json"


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
        if k == "dispositivo":
            if v not in ("cuda", "cpu"):
                raise ValueError("dispositivo debe ser cuda o cpu")
        elif k == "max_elementos":
            v = max(20, min(200, int(v)))
        else:
            v = v is True
        conf[k] = v
    ruta = _archivo_config()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)
    if "dispositivo" in (cambios or {}) or not conf["activo"]:
        MOTOR.detener()
    return conf


def instalado() -> bool:
    return PYTHON.is_file() and (REPO / "weights" / "icon_detect" / "model.pt").is_file() and WORKER.is_file()


class _Motor:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self._id = 0
        self.estado: dict[str, Any] = {"cargado": False, "cargando": False, "error": "", "dispositivo": "", "carga_s": 0.0,
                                       "analisis": 0, "ms_ultimo": 0, "elementos_ultimo": 0, "ultimo": 0.0, "ajustes_uitars": 0}

    def _arrancar(self, dispositivo_forzado: str | None = None) -> None:
        self.estado.update(cargando=True, error="")
        env = gpu_ram_tuner.configurar_cache_dram_nvme(
            RAIZ,
            dict(os.environ, HF_HOME=str(CARPETA / "hf-cache"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                 EASYOCR_MODULE_PATH=str(CARPETA / "easyocr-models"), PYTHONIOENCODING="utf-8", YOLO_VERBOSE="False"),
        )
        log = RAIZ / "datos" / "registros" / "omniparser.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        disp = dispositivo_forzado if dispositivo_forzado in ("cuda", "cpu") else leer_config()["dispositivo"]
        try:
            with open(log, "ab") as err:
                proc = subprocess.Popen([str(PYTHON), "-X", "utf8", str(WORKER), str(REPO), disp],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8",
                                        bufsize=1, env=env, creationflags=_SIN_VENTANA, cwd=str(REPO))
            primera = json.loads(proc.stdout.readline() or "{}")
            if not primera.get("listo"):
                proc.kill()
                raise RuntimeError(primera.get("error") or "OmniParser se cerró al cargar (revisa datos\\registros\\omniparser.log)")
            self.proc = proc
            self.estado.update(cargado=True, dispositivo=primera.get("dispositivo", ""), carga_s=primera.get("carga_s", 0.0))
            envivo.registrar("aviso", "OmniParser V2 listo (%.0f s, %s)." % (primera.get("carga_s", 0.0),
                                                                            "GPU" if primera.get("dispositivo") == "cuda" else "CPU"))
        except Exception as exc:  # noqa: BLE001
            self.proc = None
            self.estado.update(cargado=False, error=str(exc)[:300])
            raise
        finally:
            self.estado["cargando"] = False

    def detener(self) -> None:
        with self.lock:
            proc, self.proc = self.proc, None
        self.estado.update(cargado=False)
        if proc and proc.poll() is None:
            try:
                proc.stdin.write('{"salir": true}\n')
                proc.stdin.flush()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                proc.kill()

    def analizar(self, png_b64: str, describir: bool = True, dispositivo: str | None = None) -> dict[str, Any]:
        for intento in range(2):
            disp_req = "cpu" if intento > 0 else (dispositivo if dispositivo in ("cuda", "cpu") else None)
            with self.lock:
                if disp_req and self.proc is not None and self.proc.poll() is None and self.estado.get("dispositivo") and self.estado.get("dispositivo") != disp_req:
                    p_old, self.proc = self.proc, None
                    try:
                        p_old.kill()
                    except OSError:
                        pass
                    self.estado.update(cargado=False)
                if self.proc is None or self.proc.poll() is not None:
                    envivo.registrar("aviso", "OmniParser V2: cargando sus modelos (la primera vez tarda ~30 s)…")
                    try:
                        self._arrancar(disp_req)
                    except Exception:
                        if intento == 0 and disp_req != "cpu":
                            continue
                        raise
                self._id += 1
                self.proc.stdin.write(json.dumps({"id": self._id, "png": png_b64, "describir": describir}) + "\n")
                self.proc.stdin.flush()
                res = json.loads(self.proc.stdout.readline() or "{}")
            if not res.get("ok"):
                err_txt = str(res.get("error") or "OmniParser no respondió")
                if intento == 0 and ("out of memory" in err_txt.lower() or "cuda" in err_txt.lower()):
                    self.detener()
                    continue
                raise RuntimeError(err_txt)
            self.estado.update(analisis=self.estado["analisis"] + 1, ms_ultimo=res.get("ms", 0),
                               elementos_ultimo=len(res.get("elementos") or []), ultimo=time.time())
            return res
        raise RuntimeError("OmniParser no respondió")


MOTOR = _Motor()
_ULTIMO: dict[str, Any] = {"elementos": [], "t": 0.0}


def estado() -> dict[str, Any]:
    e = dict(MOTOR.estado)
    e.update(instalado=instalado(), nombre=NOMBRE, resumen=RESUMEN, config=leer_config(), carpeta=str(CARPETA.relative_to(RAIZ)))
    return e


def _png_de(captura: Any) -> str | None:
    """Imagen de la captura; el MCP puede devolver {"content": [...]} o la lista de bloques directa."""
    bloques = captura.get("content") if isinstance(captura, dict) else captura
    return next((b.get("data") for b in (bloques if isinstance(bloques, list) else [])
                 if isinstance(b, dict) and b.get("type") == "image" and isinstance(b.get("data"), str)), None)


def _numerar(elementos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Primero lo que se puede pulsar; dentro, de arriba abajo y de izquierda a derecha. Números desde 1."""
    orden = sorted(elementos, key=lambda e: (not e["interactivo"], round(e["caja"][1], 2), e["caja"][0]))
    for i, e in enumerate(orden, 1):
        x1, y1, x2, y2 = e["caja"]
        e["id"] = i
        e["centro"] = [(x1 + x2) / 2, (y1 + y2) / 2]
    return orden


# ------------------------------------------------------------------------------- herramientas del modelo de chat
ELEMENTOS_TOOL = {"type": "function", "function": {
    "name": "pantalla_elementos",
    "description": ("OmniParser V2: mira la pantalla y devuelve una lista NUMERADA de botones, iconos, campos y textos "
                    "visibles con su posición. Úsalo antes de hacer clic: luego llama clic_elemento con el número. "
                    "Más preciso que adivinar coordenadas en pantalla_ver. Tarda ~3 s."),
    "parameters": {"type": "object", "properties": {
        "buscar": {"type": "string", "description": "Opcional: palabras para filtrar (p. ej. «guardar», «buscar»)."},
        "solo_interactivos": {"type": "boolean", "description": "true = solo lo que se puede pulsar."}}}}}

CLIC_TOOL = {"type": "function", "function": {
    "name": "clic_elemento",
    "description": ("Hace clic en un elemento por su número de la última lista de pantalla_elementos (OmniParser). "
                    "accion: clic, doble o derecho. Con «escribir», hace clic y escribe ese texto (p. ej. en un campo)."),
    "parameters": {"type": "object", "properties": {
        "id": {"type": "integer", "description": "Número del elemento en la lista."},
        "accion": {"type": "string", "enum": ["clic", "doble", "derecho"]},
        "escribir": {"type": "string", "description": "Opcional: texto a escribir después del clic."},
        "enter": {"type": "boolean", "description": "Opcional: presionar Enter después de escribir."}},
        "required": ["id"]}}}

NOMBRES_TOOLS = {"pantalla_elementos", "clic_elemento"}


def herramienta_elementos(args: dict[str, Any], llamar: Callable[[str, dict[str, Any]], Any], monitor: int = 1) -> str:
    conf = leer_config()
    png = _png_de(llamar("pantalla_ver", {"monitor": monitor, "max_lado": 1600}))
    if not png:
        return "No pude ver la pantalla para analizarla."
    res = MOTOR.analizar(png, bool(conf["describir_iconos"]))
    elementos = _numerar(res.get("elementos") or [])
    _ULTIMO.update(elementos=elementos, t=time.time(), monitor=monitor)
    lista = elementos
    if args.get("solo_interactivos") is True:
        lista = [e for e in lista if e["interactivo"]]
    buscar = str(args.get("buscar") or "").strip().lower()
    if buscar:
        palabras = [p for p in buscar.split() if len(p) > 1]
        lista = [e for e in lista if any(p in e["texto"].lower() for p in palabras)] or lista
    lista = lista[: int(conf["max_elementos"])]
    envivo.registrar("herramienta", "OmniParser V2: %d elementos en %.1f s (%d listados)." % (len(elementos), res.get("ms", 0) / 1000, len(lista)))
    filas = ["#%d %s%s «%s» en (%.0f %%, %.0f %%)" % (e["id"], "botón/icono" if e["tipo"] == "icono" else "texto",
                                                   " pulsable" if e["interactivo"] else "", e["texto"] or "sin texto",
                                                   e["centro"][0] * 100, e["centro"][1] * 100) for e in lista]
    return ("Elementos en pantalla (OmniParser V2, %d en total; posición en %% del ancho y alto). Para pulsar uno usa "
            "clic_elemento con su número:\n%s" % (len(elementos), "\n".join(filas)))


def herramienta_clic(args: dict[str, Any], llamar: Callable[[str, dict[str, Any]], Any]) -> str:
    elementos = _ULTIMO.get("elementos") or []
    if not elementos or time.time() - _ULTIMO.get("t", 0) > 600:
        return "Primero llama pantalla_elementos: no hay una lista reciente de elementos."
    try:
        num = int(args.get("id"))
    except (TypeError, ValueError):
        return "clic_elemento necesita «id» (el número de la lista)."
    e = next((x for x in elementos if x["id"] == num), None)
    if e is None:
        return "No existe el elemento #%d en la última lista (hay %d)." % (num, len(elementos))
    captura = llamar("pantalla_ver", {"monitor": _ULTIMO.get("monitor", 1), "max_lado": 1600})  # misma geometría de imagen
    from PIL import Image
    import io
    png = _png_de(captura)
    w, h = Image.open(io.BytesIO(base64.b64decode(png))).size if png else (1600, 900)
    x, y = round(e["centro"][0] * w), round(e["centro"][1] * h)
    accion = str(args.get("accion") or "clic")
    llamar("raton_clic", {"x": x, "y": y, "espacio": "imagen", "clics": 2 if accion == "doble" else 1,
                          "boton": "der" if accion == "derecho" else "izq"})
    hecho = "Hice %s en #%d «%s»." % ({"doble": "doble clic", "derecho": "clic derecho"}.get(accion, "clic"), num, e["texto"] or "elemento")
    texto = str(args.get("escribir") or "")
    if texto:
        time.sleep(0.25)
        llamar("teclado_escribir", {"texto": texto})
        hecho += " Escribí «%s»." % texto[:80]
    if args.get("enter") is True:
        llamar("teclado_tecla", {"tecla": "enter"})
        hecho += " Presioné Enter."
    envivo.registrar("herramienta", "OmniParser V2 · " + hecho)
    return hecho + " La pantalla cambió: vuelve a llamar pantalla_elementos antes del siguiente clic."


# ------------------------------------------------------------------------------- ajuste fino de UI-TARS
# Lo que UI-TARS dice en español frente a lo que Florence-2 nombra en inglés.
_SINONIMOS = {"inicio": {"windows", "start"}, "buscar": {"search", "buscar"}, "busqueda": {"search", "buscar"},
              "configuracion": {"settings"}, "ajustes": {"settings"}, "papelera": {"recycle", "bin"},
              "explorador": {"explorer", "file", "folder"}, "carpeta": {"folder", "explorer"}, "cerrar": {"close"},
              "guardar": {"save"}, "abrir": {"open"}, "correo": {"mail", "outlook"}, "navegador": {"browser", "chrome", "edge"},
              "calculadora": {"calculator"}, "bloc": {"notepad"}, "notas": {"notepad", "notes"}, "musica": {"music", "spotify"}}
_VACIAS = {"boton", "button", "icon", "icono", "barra", "tareas", "hago", "clic", "click", "desde", "para", "voy", "hacer",
           "abro", "abrir", "el", "la", "los", "las", "del", "en", "de", "su", "the", "microsoft", "app"}


def _palabras(texto: str) -> set[str]:
    import re
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFKD", str(texto or "").casefold()) if not unicodedata.combining(c))
    base = {p for p in re.findall(r"[a-z0-9]{3,}", t) if p not in _VACIAS}
    for p in list(base):
        base |= _SINONIMOS.get(p, set())
    return base


def afinar(png_b64: str, fx: float, fy: float, intencion: str,
           decidir: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any] | None] | None = None) -> tuple[float, float, str]:
    """(fx, fy) en 0..1 → punto ajustado al elemento real. Devuelve (fx, fy, explicación)."""
    conf = leer_config()
    res = MOTOR.analizar(png_b64, bool(conf["describir_iconos"]))
    elementos = _numerar(res.get("elementos") or [])
    _ULTIMO.update(elementos=elementos, t=time.time())

    def distancia(e: dict[str, Any]) -> float:
        x1, y1, x2, y2 = e["caja"]
        dx = max(x1 - fx, 0, fx - x2)
        dy = max(y1 - fy, 0, fy - y2)
        return math.hypot(dx * 16, dy * 9)  # en unidades proporcionales a una pantalla 16:9

    cerca = sorted((e for e in elementos if distancia(e) < 0.6), key=distancia)[:6]  # ≈ 4 % del ancho
    if not cerca:
        return fx, fy, "OmniParser no vio ningún elemento cerca; dejé el punto de UI-TARS."
    elegido = cerca[0]
    motivo = "el más cercano"
    if len(cerca) > 1 and intencion.strip():
        # Puntaje = coincidencia de nombre (lo que UI-TARS dijo que quería vs. la etiqueta de OmniParser)
        #          + probabilidad del Modelo de Decisión − distancia. Medido 2026-11-16: el modelo solo dudaba 50/50
        #          entre Inicio y Buscar y confundía Excel con Edge; el nombre lo resuelve y el modelo desempata.
        palabras = _palabras(intencion)
        probs: dict[str, float] = {}
        if decidir:
            opciones = {"e%d" % e["id"]: "%s %s" % ("button/icon" if e["tipo"] == "icono" else "text", e["texto"] or "unlabeled")
                        for e in cerca}
            r = decidir({"agent intention": intencion[:400]},
                        {"q": {"type": "choice", "instructions": "Which screen element does the agent want to click?", "criteria": opciones}})
            probs = {k: float(v) for k, v in ((r or {}).get("probabilities") or {}).items()}
        puntajes = []
        for e in cerca:
            lex = len(palabras & _palabras(e["texto"]))
            puntajes.append((0.6 * lex + probs.get("e%d" % e["id"], 0.0) - 0.3 * distancia(e), lex, e))
        _, lex, elegido = max(puntajes, key=lambda p: p[0])
        # Florence-2 a veces nombra distinto el mismo icono («Microsoft 365» en vez de Excel): sin nombre que coincida y
        # con el modelo dudando (< 40 %), manda el lugar donde UI-TARS apuntó.
        if not lex and probs.get("e%d" % elegido["id"], 0.0) < 0.4:
            elegido = cerca[0]
            probs = {}
        motivo = ("su nombre coincide con lo que UI-TARS buscaba" if lex else
                  "elegido por el Modelo de Decisión (%d %%)" % round(probs.get("e%d" % elegido["id"], 0) * 100) if probs else
                  "el más cercano")
    MOTOR.estado["ajustes_uitars"] += 1
    nx, ny = elegido["centro"]
    return nx, ny, "Ajusté el clic al centro de «%s» (%s; se movió %.0f %% del ancho)." % (
        elegido["texto"] or "elemento", motivo, abs(nx - fx) * 100)
