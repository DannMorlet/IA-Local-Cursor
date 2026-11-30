"""Puente unificado de Escritorio Local (UI-TARS 1.5 · 7B + ShowUI-2B + OmniParser V2) para videojuegos.

Coordina los tres modelos visuales instalados en Matick con control estricto de VRAM (RTX 5060 8 GB):
  - OmniParser V2: detección veloz de botones, iconos y textos numerados en pantalla.
    Cuando VRAM libre >= 1500 MiB usa Florence-2 + YOLO + OCR; si convive con NitroGen + Chat LLM,
    degrada automáticamente a YOLO + OCR ligero (~200 MiB VRAM, ~0.25 s) sin provocar OOM.
  - ShowUI-2B: ubicación visual por descripción natural («Jugar», «Nueva partida», «Sí», cofre, icono)
    afinada al centro exacto del elemento con OmniParser V2.
  - UI-TARS 1.5 · 7B: agente GUI experto multi-paso para launchers, menús rebeldes o bloqueos persistentes,
    respetando la palanca Escritorio Local y liberando VRAM temporalmente si es necesario.
"""
from __future__ import annotations

import base64
import io
import json
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
_VISION_LOCK = threading.Lock()
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_EVITAR_DEFECTO = ("borrar", "eliminar", "delete", "erase", "uninstall", "desinstalar", "salir", "exit", "quit", "creditos")


def _norm(s: Any) -> str:
    txt = "".join(c for c in unicodedata.normalize("NFD", str(s or "").casefold()) if unicodedata.category(c) != "Mn")
    return " ".join(txt.split())


def vram_libre_mib() -> int:
    """Devuelve VRAM libre en MiB vía nvidia-smi (0 si no disponible)."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5, creationflags=_SIN_VENTANA, check=False,
        )
        if r.returncode == 0:
            line = (r.stdout or "").strip().splitlines()[0].strip()
            return int(float(line))
    except Exception:
        pass
    return 0


def _elegir_hit_elementos(elementos: list[dict[str, Any]], objetivos: list[str], evitar: list[str]) -> dict[str, Any] | None:
    if not elementos or not objetivos:
        return None
    evitar_n = [_norm(x) for x in evitar if _norm(x)]
    objetivos_n = [_norm(x) for x in objetivos if _norm(x)]
    mejor: tuple[int, dict[str, Any]] | None = None
    for idx_obj, obj in enumerate(objetivos_n):
        for el in elementos:
            tx = _norm(el.get("texto") or "")
            if not tx or any(bad in tx for bad in evitar_n):
                continue
            exact = tx == obj
            contiene = len(obj) >= 2 and (obj in tx or (len(tx) >= 3 and tx in obj))
            if not (exact or contiene):
                continue
            puntaje = (1000 - idx_obj * 20) + (250 if exact else 0) + (80 if el.get("interactivo") else 0)
            if mejor is None or puntaje > mejor[0]:
                c = el.get("centro") or [0.5, 0.5]
                mejor = (puntaje, {
                    "id": el.get("id"),
                    "tipo": el.get("tipo"),
                    "texto": el.get("texto") or obj,
                    "fx": round(float(c[0]), 4),
                    "fy": round(float(c[1]), 4),
                    "interactivo": bool(el.get("interactivo")),
                    "fuente": "omniparser",
                })
    return mejor[1] if mejor else None


def _capturar_b64_desde_server(server: Any, monitor: int = 1) -> str:
    try:
        res = server.equipo.llamar("pantalla_ver", {"monitor": int(monitor or 1), "max_lado": 1400})
        for b in res.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "image" and isinstance(b.get("data"), str):
                return b["data"]
    except Exception:
        pass
    try:
        from PIL import ImageGrab
        im = ImageGrab.grab(all_screens=False)
        if im is not None:
            im.thumbnail((1400, 1400))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        pass
    return ""


def analizar_elementos(
    png_b64: str,
    *,
    objetivos: list[str] | None = None,
    evitar: list[str] | None = None,
    describir: bool | None = None,
) -> dict[str, Any]:
    from . import omniparser_matick as om

    conf = om.leer_config()
    if not (om.instalado() and conf.get("activo", True)):
        return {"ok": False, "error": "OmniParser V2 no está activo o instalado.", "elementos": []}

    vram_libre = vram_libre_mib()
    if describir is None:
        describir_real = bool(conf.get("describir_iconos", True)) and (vram_libre == 0 or vram_libre >= 1500)
    else:
        describir_real = bool(describir)
    disp_auto = "cpu" if (0 < vram_libre < 550) else None

    with _VISION_LOCK:
        res = om.MOTOR.analizar(png_b64, describir=describir_real, dispositivo=disp_auto)

    elementos = om._numerar(res.get("elementos") or [])
    max_el = int(conf.get("max_elementos") or 80)
    evitar_lista = list(evitar) if evitar is not None else list(_EVITAR_DEFECTO)
    hit = _elegir_hit_elementos(elementos, list(objetivos or []), evitar_lista)
    return {
        "ok": True,
        "fuente": "omniparser",
        "describir_iconos": describir_real,
        "vram_libre_mib": vram_libre,
        "ms": int(res.get("ms") or 0),
        "total": len(elementos),
        "elementos": elementos[:max_el],
        "hit": hit,
    }


def ubicar_elemento(
    server: Any,
    png_b64: str,
    descripcion: str,
    *,
    afinar: bool = True,
) -> dict[str, Any]:
    from . import showui_matick as sh

    conf = sh.leer_config()
    if not (sh.instalado() and conf.get("activo", True)):
        return {"ok": False, "error": "ShowUI-2B no está activo o instalado."}
    desc = str(descripcion or "").strip()[:300]
    if not desc:
        return {"ok": False, "error": "Falta la descripción del elemento a ubicar."}
    local = getattr(server, "local", None)
    if not local or not getattr(local, "executable", None):
        return {"ok": False, "error": "No hay ejecutable llama-server local disponible para ShowUI-2B."}

    with _VISION_LOCK:
        recargar = None
        vram_libre = vram_libre_mib()
        necesita_liberar = bool(getattr(local, "_model", None)) and (conf.get("liberar_gpu") or (0 < vram_libre < 3200))
        if necesita_liberar:
            recargar = (local._model, dict(getattr(local, "_load_params", None) or {}))
            try:
                local.unload(local._model)
            except Exception:
                recargar = None
        try:
            t0 = time.perf_counter()
            sh.SERVIDOR.iniciar(Path(local.executable))
            img_b64, nw, nh, w, h = sh._imagen_para_modelo(png_b64, int(conf.get("max_lado") or 1344))
            partes = [
                {"type": "text", "text": sh.GROUNDING_SYSTEM},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + img_b64}},
                {"type": "text", "text": desc},
            ]
            salida = sh.SERVIDOR.preguntar_partes(partes, max_tokens=64)
            fx, fy = sh.interpretar_punto(salida, nw, nh)
            expl = ""
            afinado_activo = bool(afinar and conf.get("afinar_omniparser", True))
            if afinado_activo:
                fx, fy, expl = sh._afinar_si_activo(png_b64, fx, fy, desc, conf)
            ms = round((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "fuente": "showui-2b" + ("+omniparser" if afinado_activo and expl else ""),
                "fx": round(float(fx), 4),
                "fy": round(float(fy), 4),
                "x": round(fx * w),
                "y": round(fy * h),
                "ancho": w,
                "alto": h,
                "ms": ms,
                "nota": expl,
            }
        except Exception as exc:
            return {"ok": False, "error": f"ShowUI-2B no pudo ubicar «{desc[:60]}»: {str(exc)[:220]}"}
        finally:
            try:
                sh.SERVIDOR.detener()
            except Exception:
                pass
            if recargar:
                try:
                    local.load(recargar[0], recargar[1])
                except Exception:
                    pass


def ejecutar_uitars(server: Any, instruccion: str) -> dict[str, Any]:
    from . import ui_tars as ut

    conf = ut.leer_config()
    if not (ut.instalado() and conf.get("activo", True)):
        return {"ok": False, "error": "UI-TARS 1.5 · 7B no está activo o instalado."}
    tarea = str(instruccion or "").strip()[:500]
    if not tarea:
        return {"ok": False, "error": "Falta la instrucción para UI-TARS."}

    from . import server as sv

    if not sv._escritorio_activo():
        return {"ok": False, "error": "Escritorio Local está apagado."}

    def llamar(nombre: str, args: dict[str, Any]) -> Any:
        return server.equipo.llamar(nombre, args)

    def puede_seguir() -> str | None:
        if not sv._escritorio_activo():
            return "Escritorio Local se apagó."
        if sv._archivo_parar().exists():
            return "Se activó parada de emergencia (Esc)."
        return None

    with _VISION_LOCK:
        texto = ut.tarea(server, tarea, llamar, puede_seguir, simular=False)
    ok = not any(w in texto.lower() for w in ("falló", "no está activo", "no está instalado", "no empezó"))
    return {"ok": ok, "fuente": "ui-tars-1.5-7b", "resultado": texto}


def resolver_peticion(server: Any, data: dict[str, Any]) -> dict[str, Any]:
    """Punto de entrada de POST /v1/juegos/vision-ui."""
    from . import omniparser_matick as om
    from . import showui_matick as sh
    from . import ui_tars as ut

    modo = str(data.get("modo") or "estado").strip().lower()
    if modo == "estado":
        return {
            "ok": True,
            "vram_libre_mib": vram_libre_mib(),
            "omniparser": om.estado(),
            "showui": sh.estado(),
            "uitars": ut.estado(),
        }

    png_b64 = str(data.get("imagen_b64") or "").strip()
    if not png_b64 and modo in {"elementos", "ubicar", "auto_boton"}:
        png_b64 = _capturar_b64_desde_server(server, int(data.get("monitor") or 1))
        if not png_b64:
            return {"ok": False, "error": "No se pudo capturar la pantalla ni se envió imagen_b64."}

    objetivos = [str(x) for x in (data.get("objetivos") or []) if str(x).strip()]
    evitar = [str(x) for x in (data.get("evitar") or _EVITAR_DEFECTO) if str(x).strip()]

    if modo == "elementos":
        return analizar_elementos(png_b64, objetivos=objetivos, evitar=evitar, describir=data.get("describir"))

    if modo == "ubicar":
        desc = str(data.get("descripcion") or (objetivos[0] if objetivos else "")).strip()
        return ubicar_elemento(server, png_b64, desc, afinar=bool(data.get("afinar", True)))

    if modo == "auto_boton":
        res_omni = analizar_elementos(png_b64, objetivos=objetivos, evitar=evitar, describir=data.get("describir"))
        if res_omni.get("ok") and res_omni.get("hit"):
            return {
                "ok": True,
                "fuente": "omniparser",
                "hit": res_omni["hit"],
                "elementos": res_omni.get("elementos", [])[:25],
                "ms": res_omni.get("ms", 0),
            }
        desc = str(data.get("descripcion") or (objetivos[0] if objetivos else "")).strip()
        if desc and sh.instalado() and sh.leer_config().get("activo", True):
            res_sh = ubicar_elemento(server, png_b64, desc, afinar=True)
            if res_sh.get("ok"):
                return {
                    "ok": True,
                    "fuente": res_sh["fuente"],
                    "hit": {
                        "texto": desc,
                        "fx": res_sh["fx"],
                        "fy": res_sh["fy"],
                        "fuente": res_sh["fuente"],
                    },
                    "elementos": res_omni.get("elementos", [])[:25] if isinstance(res_omni, dict) else [],
                    "ms": res_sh.get("ms", 0),
                }
        return {
            "ok": bool(res_omni.get("ok")),
            "fuente": "omniparser" if res_omni.get("ok") else "ninguno",
            "hit": None,
            "elementos": res_omni.get("elementos", [])[:25] if isinstance(res_omni, dict) else [],
            "error": res_omni.get("error", ""),
        }

    if modo == "uitars":
        tarea_txt = str(data.get("tarea") or data.get("descripcion") or "").strip()
        return ejecutar_uitars(server, tarea_txt)

    raise ValueError("modo inválido: usa estado, elementos, ubicar, auto_boton o uitars")


# ------------------------------------------------------------------ Cliente HTTP local reutilizable
def _token_local_matick() -> str:
    for p in (
        RAIZ / "datos" / "temporales" / "api-token.txt",
        RAIZ / "datos" / "configuracion" / "api-local.json",
    ):
        try:
            if not p.is_file():
                continue
            txt = p.read_text(encoding="utf-8", errors="replace").strip()
            if p.suffix == ".json":
                tok = str(json.loads(txt).get("token") or "").strip()
                if tok:
                    return tok
            elif len(txt) >= 16:
                return txt
        except (OSError, ValueError):
            continue
    return ""


def _puerto_matick() -> int:
    try:
        p = RAIZ / "datos" / "estado" / "cloud-port.txt"
        if p.is_file():
            return int(p.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pass
    return 8787


def pedir_vision_ui(
    modo: str,
    *,
    img_rgb: Any = None,
    imagen_b64: str = "",
    objetivos: list[str] | None = None,
    evitar: list[str] | None = None,
    descripcion: str = "",
    tarea: str = "",
    describir: bool | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Cliente local sin dependencias circulares para llamar a /v1/juegos/vision-ui desde cualquier módulo o worker."""
    if not imagen_b64 and img_rgb is not None:
        try:
            im = img_rgb.convert("RGB")
            im.thumbnail((1400, 1400))
            buf = io.BytesIO()
            im.save(buf, format="PNG", optimize=False)
            imagen_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            imagen_b64 = ""
    payload: dict[str, Any] = {"modo": modo}
    if imagen_b64:
        payload["imagen_b64"] = imagen_b64
    if objetivos:
        payload["objetivos"] = list(objetivos)
    if evitar:
        payload["evitar"] = list(evitar)
    if descripcion:
        payload["descripcion"] = descripcion
    if tarea:
        payload["tarea"] = tarea
    if describir is not None:
        payload["describir"] = bool(describir)

    tok = _token_local_matick()
    headers = {"Content-Type": "application/json"}
    if tok:
        headers["Authorization"] = "Bearer " + tok
    port = _puerto_matick()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/juegos/vision-ui",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8", errors="replace"))
            return res if isinstance(res, dict) else {"ok": False, "error": "Respuesta inválida"}
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        return {"ok": False, "error": str(exc)[:180]}
