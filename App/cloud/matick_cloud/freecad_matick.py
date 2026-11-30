"""Diseño CAD paramétrico real en FreeCAD 1.1.4 (flujo de 2 pasadas + multi-API + importación IPT).

Conserva 100 % la compatibilidad con ``validar``, ``crear`` (JSON rápido de cajas/cilindros)
e ``inspeccionar_ipt`` (InventorLoader), y añade el motor paramétrico completo:
  - Pasada 1: referencia 3D volumétrica (Hunyuan3D / SDXL-Turbo + plano de medidas en mm + hoja multi-vista)
    cuando hay foto de referencia o un pedido 3D descriptivo complejo.
  - Pasada 2: diseño CAD BRep real en FreeCAD 1.1.4 mediante ``MatickFreeCADKit`` (OpenCASCADE:
    sólidos, extrusiones, revoluciones, lofts, tubos curvos, booleanas, agujeros, redondeos,
    chaflanes, engranajes, resortes, patrones y simetría) con auto-reparación, exportación
    ``.FCStd``, ``.step`` industrial, ``.stl`` en mm y render HD + ``.glb`` interactivo en Blender.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable

from . import llm_3d_bridge, matick_freecad_kit
from .blender_adapter import find_blender

RAIZ = Path(__file__).resolve().parents[3]
PROYECTOS = RAIZ / "Descargas +" / "Modelos 3D" / "FreeCAD"
DATOS = RAIZ / "datos" / "documentos" / "freecad"
EXE = RAIZ / "tools" / "diseno-3d" / "FreeCAD_1.1.4-Windows-x86_64-py311" / "bin" / "freecadcmd.exe"
GUI_EXE = EXE.with_name("freecad.exe")
WORKER = Path(__file__).with_name("freecad_worker.FCMacro")
SCRIPT_WORKER = Path(__file__).with_name("freecad_script_worker.py")
BLENDER_WORKER = Path(__file__).with_name("blender_worker.py")
IPT_WORKER = Path(__file__).with_name("freecad_ipt_import_worker.FCMacro")
IPT_IMPORTER = RAIZ / "tools" / "diseno-3d" / "InventorLoader-e94bdf5e"
_CARPETA = re.compile(r"^[a-z0-9][a-z0-9._-]{0,120}$")


def _norm(t: Any) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _slug(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _norm(t)).strip("-")[:48] or "modelo-cad"


def _entorno_limpio() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}


# ----------------------------------------------------------------------------- detección y memoria de FreeCAD
_VERBO_FC = r"(?:haz|hazme|has|hacer|hacerme|crea|creame|crear|crearme|modela|modelame|modelar|modelarme|disena|disename|disenar|disenarme|construye|construir|genera|generame|generar|generarme|arma|armame|armar|dibuja|dibujar|pasa|pasar|pasalo|convierte|convertir|conviertelo|recrea|recrear|sorprend\w*)"
_DETECTA_FC = re.compile(
    r"(?:\bfree\s*cad\b[^\n]{0,220}?\b" + _VERBO_FC + r"\b)|"
    r"(?:\b" + _VERBO_FC + r"\b[^\n]{0,260}?\bfree\s*cad\b)|"
    r"(?:\ben\s+free\s*cad\b)|(?:\bcon\s+free\s*cad\b)|(?:\busando\s+free\s*cad\b)|"
    r"(?:\barchivo\s+(?:fcstd|step)\b)"
)
_CORRIGE_FC = re.compile(
    r"\b(cambia|cambiale|corrige|corrigelo|arregla|mejora|ajusta|modifica|agrega|agregale|anade|quita|quitale|"
    r"ponle|hazlo|hazla|mas grande|mas chico|mas grueso|mas alto|mas ancho|agujero|barreno|chaflan|redondeo|fillet|rehaz\w*)\b"
)
_OTRO_TEMA = re.compile(r"\b(pdf|excel|xlsx|word|powerpoint|pptx|spotify|cancion|musica|blender|git|hora|fecha|clima)\b")


def detectar(texto: str) -> bool:
    t = _norm(texto or "").strip()
    if not t or len(t) >= 6000:
        return False
    # Si el usuario pide CREAR un videojuego 3D completo usando FreeCAD, enruta a juegos_studio.
    try:
        from . import juegos_studio as _jg_s
        if _jg_s.detectar(texto):
            return False
    except Exception:
        pass
    return bool(_DETECTA_FC.search(t))


def _estado_ruta() -> Path:
    return DATOS / "ultimos.json"


def _leer_estado() -> dict[str, Any]:
    try:
        return json.loads(_estado_ruta().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ultimo(conversacion: str | None) -> dict[str, Any] | None:
    est = _leer_estado()
    r = est.get(str(conversacion or "_")) or (est.get("_") if not conversacion else None)
    if r and (PROYECTOS / r["carpeta"] / "script_freecad.py").is_file():
        return r
    return None


def _recordar(conversacion: str | None, info: dict[str, Any]) -> None:
    DATOS.mkdir(parents=True, exist_ok=True)
    est = _leer_estado()
    dato = {"carpeta": info["carpeta"], "titulo": info["titulo"], "version": info.get("version", 1), "t": time.time()}
    est[str(conversacion or "_")] = dato
    est["_"] = dato
    if len(est) > 300:
        for k in sorted(est, key=lambda k: est[k].get("t", 0))[:80]:
            est.pop(k, None)
    _estado_ruta().write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")


def es_correccion(texto: str, conversacion: str | None, con_imagen: bool = False) -> dict[str, Any] | None:
    previo = ultimo(conversacion)
    if not previo:
        return None
    edad_s = time.time() - float(previo.get("t") or 0)
    if edad_s > 4 * 3600:
        return None
    t = _norm(texto or "")
    if not t or len(t) > 2500 or _OTRO_TEMA.search(t):
        return None
    if detectar(t) and not re.search(r"\b(ese|este|el|la|al|mismo|misma)\s+(modelo|pieza|cad|diseno|ensamble)\b", t):
        return None
    if _CORRIGE_FC.search(t) and ("freecad" in t or "cad" in t or "step" in t or "agujero" in t or "chaflan" in t or con_imagen or edad_s <= 1200):
        return previo
    return None


# ----------------------------------------------------------------------------- compatibilidad legado (JSON cajas/cilindros)
def validar(valor):
    if not isinstance(valor, dict) or not isinstance(valor.get("piezas"), list) or not 1 <= len(valor["piezas"]) <= 20:
        raise ValueError("Indica entre 1 y 20 piezas.")
    titulo = valor.get("titulo", "Pieza Matick")
    if not isinstance(titulo, str) or len(titulo) > 100:
        raise ValueError("Título inválido.")
    piezas = []
    for pieza in valor["piezas"]:
        if not isinstance(pieza, dict) or pieza.get("forma") not in ("caja", "cilindro"):
            raise ValueError("Cada pieza debe ser caja o cilindro.")
        forma = pieza["forma"]

        def numeros(campo, longitud, minimo, maximo, defecto=None):
            lista = pieza.get(campo, defecto)
            if not isinstance(lista, list) or len(lista) != longitud:
                raise ValueError(campo + " tiene longitud incorrecta.")
            if any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) or not minimo <= n <= maximo for n in lista):
                raise ValueError(campo + " contiene valores fuera de rango.")
            return lista

        nombre = pieza.get("nombre", "Pieza")
        if not isinstance(nombre, str):
            raise ValueError("Nombre de pieza inválido.")
        piezas.append({"nombre": nombre[:60], "forma": forma,
                       "medidas": numeros("medidas", 3 if forma == "caja" else 2, 0.1, 10000),
                       "posicion": numeros("posicion", 3, -10000, 10000, [0, 0, 0])})
    return {"titulo": titulo.strip() or "Pieza Matick", "piezas": piezas}


def crear(valor, avisar=lambda _texto: None):
    spec = validar(valor)
    if not EXE.is_file() or not WORKER.is_file():
        raise FileNotFoundError("No se encontró FreeCAD portátil o su constructor.")
    slug = re.sub(r"[^a-z0-9]+", "-", spec["titulo"].casefold()).strip("-")[:40] or "pieza"
    carpeta = PROYECTOS / (slug + "-" + uuid.uuid4().hex[:8])
    carpeta.mkdir(parents=True, exist_ok=False)
    archivo, step, instruccion = carpeta / "modelo.FCStd", carpeta / "modelo.step", carpeta / "especificacion.json"
    instruccion.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    env = dict(_entorno_limpio(), MATICK_CAD_SPEC=str(instruccion), MATICK_CAD_ARCHIVO=str(archivo), MATICK_CAD_STEP=str(step))
    avisar("Construyendo geometría en FreeCAD y guardando archivos.")
    result = subprocess.run([str(EXE), str(WORKER)], cwd=str(EXE.parent), env=env, capture_output=True,
                            timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not archivo.is_file() or not step.is_file():
        raise RuntimeError("FreeCAD no produjo ambos archivos. " + result.stderr.decode("utf-8", "replace")[-400:])
    avisar("Archivos FreeCAD y STEP creados.")
    return {"titulo": spec["titulo"], "proyecto": str(archivo), "step": str(step), "piezas": len(spec["piezas"])}


# ----------------------------------------------------------------------------- Motor Paramétrico Real de 2 Pasadas (FreeCAD 1.1.4)
_SISTEMA_FREECAD = """Eres el Ingeniero Mecánico y Diseñador CAD Principal de Matick Studio LM. Construyes piezas, ensamblajes, mecanismos, vehículos, robots hard-surface, carcasas y modelos sólidos paramétricos BRep reales en FreeCAD 1.1.4 (OpenCASCADE) usando `cad` (`MatickFreeCADKit`).

Responde SOLO con un bloque ```python ... ``` completo y funcional. No pongas explicaciones fuera del bloque.

=== ESTRUCTURA OBLIGATORIA DEL SCRIPT ===
```python
import math

TITULO = "Nombre descriptivo del diseño CAD"

def construir(cad):
    # tu diseño paramétrico BRep en MILÍMETROS usando cad.*
```

=== API REAL DE `cad` (UNIDADES EN MILÍMETROS · Z=arriba · X=derecha · -Y=frente · rot=(grados X,Y,Z)) ===
- Primitivas y constructores sólidos exactos (`centro=False`: `pos[2]` es la BASE inferior; `centro=True`: `pos` es el centro):
  `cad.caja(nombre, tam=(x,y,z), pos=(0,0,0), rot=(0,0,0), centro=False, color="#8C9AA8", material="metal", chaflan=0.0, redondeo=0.0)`
  `cad.cilindro(nombre, radio=10.0, alto=20.0, pos=(0,0,0), rot=(0,0,0), hueco=0.0, angulo=360.0, centro=False, color="#8C9AA8", material="metal")` (si `hueco>0` hace tubo hueco exacto)
  `cad.cono(nombre, radio_base=10.0, radio_top=0.0, alto=20.0, pos=(0,0,0), rot=(0,0,0), centro=False, color="#8C9AA8", material="metal")`
  `cad.esfera(nombre, radio=10.0, pos=(0,0,0), color="#8C9AA8", material="metal")`
  `cad.toro(nombre, radio_mayor=20.0, radio_menor=4.0, pos=(0,0,0), rot=(0,0,0), color="#8C9AA8", material="metal")`
  `cad.prisma_trapecio(nombre, tam_base=(bx,by), tam_top=(tx,ty), alto=25.0, desplazamiento_top=(0,0), pos=(0,0,0), rot=(0,0,0), centro=False, color="#8C9AA8", material="metal", chaflan=0.0)`
  `cad.extruir(nombre, puntos_xy=[(x,y),...], alto=10.0, pos=(0,0,0), rot=(0,0,0), centro=False, color="#8C9AA8", material="metal", chaflan=0.0, redondeo=0.0)`
  `cad.revolucion(nombre, perfil_rz=[(r,z),...], angulo=360.0, pos=(0,0,0), rot=(0,0,0), color="#8C9AA8", material="metal")` (sólido de revolución 360° sobre Z)
  `cad.loft(nombre, secciones_3d=[[(x,y,z),...], ...], solido=True, reglado=False, color="#8C9AA8", material="metal")`
  `cad.tubo_curvo(nombre, puntos_3d=[(x,y,z),...], radio=4.0, hueco=0.0, color="#8C9AA8", material="metal")`
  `cad.engranaje(nombre, radio=25.0, dientes=18, grosor=8.0, agujero=6.0, pos=(0,0,0), rot=(0,0,0), color="#8C9AA8", material="acero")`
  `cad.resorte(nombre, radio=12.0, radio_alambre=2.0, paso=6.0, alto=40.0, pos=(0,0,0), color="#A0A8B2", material="acero")`
  `cad.conectar(nombre, p1, p2, radio=4.0, tam_seccion=None, color="#8C9AA8", material="metal")`
- Operaciones Booleanas y CAD reales:
  `cad.unir(nombre, [p1, p2, ...], color=None, material=None)` (fusión BRep)
  `cad.cortar(destino, cortador, eliminar_cortador=True)` (resta booleana BRep real)
  `cad.interseccion(nombre, a, b, color=None, material=None)`
  `cad.agujero(destino, pos=(x,y,z), radio=4.0, profundidad=50.0, eje="Z", avellanado=0.0)` (barreno exacto)
  `cad.redondear(pieza, radio=1.5)` / `cad.achaflanar(pieza, distancia=1.5)`
  `cad.espejo(pieza, eje="X", copiar=True)` / `cad.simetria_x([p1, p2, ...])`
  `cad.patron_circular(pieza, n=6, centro=(0,0,0), radio=0.0, eje="Z", rotar=True)`
  `cad.patron_lineal(pieza, n=4, paso=(20,0,0))`
- Materiales PBR para vista previa: `"metal"`, `"acero"`, `"aluminio"`, `"cromo"`, `"oro"`, `"cobre"`, `"bronce"`, `"pintura"`, `"plastico"`, `"goma"`, `"vidrio"`, `"madera"`, `"mate"`, `"emisivo"`, `"neon"`.

=== OFICIO CAD REAL (PASADA 2 EN FREECAD 1.1.4) ===
1. Usa SIEMPRE variables paramétricas claras en MILÍMETROS (`W`, `H`, `D`, `espesor`, `radio_barreno`, etc.) para que todas las piezas encajen físicamente sin flotar ni interferir donde no deben.
2. Si recibiste un **PLANO 3D DE PASADA 1 (en milímetros)** y/o imágenes de referencia, respeta esas medidas reales, subcomponentes y paleta de colores por zona.
3. Diseña con ingeniería real: múltiples subpiezas/cuerpos nombrados, cortes booleanos, barrenos pasantes, nervaduras/costillas, chaflanes o redondeos, simetría con `cad.simetria_x`, perfiles extruidos o de revolución. Nunca entregues 1 o 2 cajas crudas.
4. NUNCA importes `os`, `sys`, `pathlib`, `subprocess`, ni llames `saveAs`, `export`, `open`. FreeCAD guarda `.FCStd`, `.step`, `.stl` y renderiza vistas HD + `.glb` automáticamente.
5. Para cilindros acostados pasa `rot=(0, 90, 0), centro=True` (eje X) o `rot=(90, 0, 0), centro=True` (eje Y)."""


def _extraer_script_cad(texto: str) -> str | None:
    crudo = str(texto or "").strip()
    if not crudo:
        return None
    bloques = re.findall(r"```(?:python|py)?\s*\n([\s\S]*?)```", crudo, flags=re.I)
    if bloques:
        for b in bloques:
            if "def construir" in b or "def build" in b:
                return b.strip()
        return max(bloques, key=len).strip()
    m_open = re.search(r"```(?:python|py)?\s*\n([\s\S]+)$", crudo, flags=re.I)
    if m_open:
        cuerpo = re.sub(r"\n?```\s*$", "", m_open.group(1)).strip()
        if cuerpo and ("def construir" in cuerpo or "def build" in cuerpo or "cad." in cuerpo):
            return cuerpo
    if ("def construir" in crudo or "def build" in crudo or "cad." in crudo) and not crudo.lstrip().startswith("{"):
        m_ini = re.search(r"^(?:import |from |TITULO\s*=|def (?:construir|build)\b)", crudo, flags=re.M)
        return crudo[m_ini.start():].strip() if m_ini else crudo
    return None


def _titulo_desde_script(codigo: str, fallback: str) -> str:
    m = re.search(r'^\s*TITULO\s*=\s*["\']([^"\'\n]{2,80})["\']', codigo, re.M)
    if m:
        limpio = re.sub(r"[^\w .,:()-]", "", m.group(1), flags=re.UNICODE).strip()
        if limpio:
            return limpio[:80]
    limpio_fb = re.sub(r"\s+", " ", str(fallback or "Diseño CAD FreeCAD")).strip()
    return limpio_fb[:60] or "Diseño CAD FreeCAD"


def _correr_script_freecad(codigo: str, titulo: str, carpeta: Path, objetivo_poligonos: int = 0) -> dict[str, Any]:
    if not EXE.is_file() or not SCRIPT_WORKER.is_file():
        raise FileNotFoundError("No se encontró FreeCADCmd.exe o el worker paramétrico de FreeCAD.")
    matick_freecad_kit.validar_script_freecad(codigo)
    carpeta.mkdir(parents=True, exist_ok=True)
    stem = _slug(titulo)
    ruta_script = carpeta / "script_freecad.py"
    ruta_fcstd = carpeta / f"{stem}.FCStd"
    ruta_step = carpeta / f"{stem}.step"
    ruta_stl = carpeta / f"{stem}.stl"
    ruta_manif = carpeta / "piezas_cad.json"
    ruta_script.write_text(codigo.rstrip() + "\n", encoding="utf-8")

    obj_p = max(0, min(2_000_000, int(objetivo_poligonos or 0)))
    env = dict(
        _entorno_limpio(),
        MATICK_FC_SCRIPT=str(ruta_script),
        MATICK_FC_FCSTD=str(ruta_fcstd),
        MATICK_FC_STEP=str(ruta_step),
        MATICK_FC_STL=str(ruta_stl),
        MATICK_FC_MANIFIESTO=str(ruta_manif),
        MATICK_FC_TITULO=str(titulo or "Diseño CAD Matick")[:80],
        MATICK_FC_OBJETIVO_POLIGONOS=str(obj_p),
        PYTHONUTF8="1",
    )
    timeout_fc = 420 if obj_p >= 400_000 else 240
    try:
        proc = subprocess.run(
            [str(EXE), str(SCRIPT_WORKER)],
            cwd=str(EXE.parent),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_fc,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("FreeCAD tardó más de %d minutos en construir el sólido paramétrico." % max(1, timeout_fc // 60)) from None

    (carpeta / "registro-freecad.txt").write_text(
        f"=== STDOUT ===\n{proc.stdout}\n\n=== STDERR ===\n{proc.stderr}\n",
        encoding="utf-8",
    )
    linea = next((l for l in reversed((proc.stdout or "").splitlines()) if l.startswith("MATICK_FREECAD_RESULTADO ")), "")
    try:
        res = json.loads(linea[len("MATICK_FREECAD_RESULTADO "):]) if linea else {}
    except ValueError:
        res = {}
    if not res.get("ok") or not ruta_fcstd.is_file() or not ruta_step.is_file() or not ruta_stl.is_file():
        det = str(res.get("error") or "")
        tb = str(res.get("traceback") or "")
        if not det:
            det = ((proc.stderr or "") + "\n" + (proc.stdout or ""))[-900:].strip()
        elif tb:
            det = det + "\n" + tb[-500:]
        raise RuntimeError("FreeCAD no pudo construir el modelo CAD: " + (det or "sin detalle"))
    res["manifiesto"] = ruta_manif
    res["stl_path"] = ruta_stl
    return res


def _renderizar_cad_en_blender(carpeta: Path, titulo: str, ruta_manif: Path, ruta_stl: Path,
                               referencia_nombre: str = "") -> dict[str, Any]:
    """Usa Blender 5.3 para generar el GLB multiparte y 4 vistas HD verificadas del diseño FreeCAD."""
    ejecutable = find_blender()
    if not ejecutable or not BLENDER_WORKER.is_file():
        return {}
    stem = _slug(titulo)
    salida_ref = carpeta / f"{stem}.blend"
    ruta_opts = carpeta / "opciones-render.json"
    opts: dict[str, Any] = {
        "titulo": titulo,
        "ambiente": "estudio",
        "stl_existente": str(ruta_stl),
    }
    if referencia_nombre and (carpeta / referencia_nombre).is_file():
        opts["referencia"] = referencia_nombre
    ruta_opts.write_text(json.dumps(opts, ensure_ascii=False), encoding="utf-8")

    # Entorno aislado de Blender
    tmp_b = RAIZ / "datos" / "temporales" / "blender"
    cfg_b = RAIZ / "datos" / "configuracion" / "blender"
    tmp_b.mkdir(parents=True, exist_ok=True)
    cfg_b.mkdir(parents=True, exist_ok=True)
    env = _entorno_limpio()
    env.update({
        "TMP": str(tmp_b), "TEMP": str(tmp_b), "TMPDIR": str(tmp_b),
        "BLENDER_USER_CONFIG": str(cfg_b / "config"),
        "BLENDER_USER_SCRIPTS": str(cfg_b / "scripts"),
        "BLENDER_USER_DATAFILES": str(cfg_b / "datafiles"),
        "BLENDER_USER_EXTENSIONS": str(cfg_b / "extensions"),
    })
    orden = [
        str(ejecutable), "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
        "--python", str(BLENDER_WORKER), "--", "--importar-cad", str(ruta_manif), str(salida_ref), str(ruta_opts),
    ]
    proc = subprocess.run(
        orden, cwd=str(carpeta), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=240, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    linea = next((l for l in reversed((proc.stdout or "").splitlines()) if l.startswith("MATICK_RESULTADO ")), "")
    try:
        r = json.loads(linea[len("MATICK_RESULTADO "):]) if linea else {}
    except ValueError:
        r = {}
    if not r.get("ok"):
        return {"ok": False, "error": str(r.get("error") or proc.stderr[-300:])}
    return r


def _debe_pasada1_freecad(texto: str, referencia: Path | None) -> bool:
    """Usa Pasada 1 de referencia volumétrica si hay foto o es un objeto/ensamblaje complejo sin cotas puras."""
    from . import blender_matick
    if not blender_matick.neural_disponible():
        return False
    if referencia is not None:
        return True
    t = _norm(texto or "")
    # Si dio medidas exactas simples tipo "caja de 50x40x20 mm con agujero de 10 mm", no hace falta malla orgánica neural
    if re.search(r"\b\d+\s*(?:x|×)\s*\d+\b", t) and re.search(r"\b(caja|placa|soporte|brida|cubo|cilindro|arandela|buje|engranaje)\b", t):
        return False
    return bool(re.search(
        r"\b(robot|mecha|optimus|casco|armadura|vehiculo|coche|moto|avion|drone|nave|carcasa|control|mando|"
        r"figura|personaje|escultura|motor|pistola|espada|herramienta|maquina|estructura|chasis|silla|mesa|lampara)\b",
        t,
    ))


def _guardar_meta(info: dict[str, Any], carpeta: Path) -> None:
    try:
        (carpeta / "meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _generar_y_correr_cad(
    server: Any,
    model: str,
    params: dict[str, Any],
    contenido: Any,
    texto_pedido: str,
    carpeta_base: Path | None,
    version: int,
    inicio: float,
    avisar: Callable[[str], None],
    *,
    es_edicion: bool = False,
    referencia: Path | None = None,
    backend: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from . import blender_matick

    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    datos_ref: dict[str, Any] = {}
    if referencia is not None:
        avisar("estudiando tu imagen de referencia (%s)" % referencia.name)
        pista_r, datos_ref = blender_matick.pista_referencia(server, model, params, referencia, avisar, backend=bk)
        contenido = blender_matick._con_pista(contenido, pista_r)

    carpeta_trabajo = carpeta_base
    pasada1_info: dict[str, Any] | None = None
    imagenes_vision: list[Path] = [referencia] if (referencia is not None and referencia.is_file()) else []
    ref_local_nombre = ""

    # ================== PASADA 1: REFERENCIA 3D VOLUMÉTRICA (en mm) ==================
    ejec_bl = find_blender()
    if not es_edicion and ejec_bl and _debe_pasada1_freecad(texto_pedido, referencia):
        tit_p1 = re.sub(r"[^\w .,:()-]", "", str(texto_pedido or "Diseño CAD").strip(), flags=re.UNICODE)[:48] or "Diseño CAD"
        carpeta_trabajo = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(tit_p1), time.strftime("%Y%m%d-%H%M%S"))))
        try:
            pasada1_info = blender_matick.ejecutar_pasada1_referencia(
                carpeta_trabajo, ejec_bl, tit_p1, referencia, texto_pedido,
                {"titulo": tit_p1}, avisar, backend=bk,
            )
            plano_mm = blender_matick._formatear_plano_pasada1(pasada1_info.get("plano_3d") or {}, datos_ref=datos_ref, unidad="mm")
            if plano_mm:
                contenido = blender_matick._con_pista(contenido, plano_mm)
            for im_p1 in pasada1_info.get("imagenes_vision") or []:
                if isinstance(im_p1, Path) and im_p1.is_file() and im_p1 not in imagenes_vision:
                    imagenes_vision.append(im_p1)
            avisar("Pasada 1 lista → iniciando Pasada 2: diseño CAD BRep paramétrico en FreeCAD 1.1.4 (%s)" % (bk.get("etiqueta") or "LLM"))
        except Exception as exc_p1:  # noqa: BLE001
            avisar("Pasada 1 omitida (%s); diseñando CAD directamente en FreeCAD 1.1.4" % str(exc_p1)[:130])
            pasada1_info = None

    # ================== PASADA 2: DISEÑO CAD PARAMÉTRICO REAL EN FREECAD 1.1.4 ==================
    if pasada1_info:
        contenido_p2 = blender_matick._con_pista(
            contenido,
            "\n\n=== INSTRUCCIÓN DE PASADA 2 (FREECAD 1.1.4) ===\n"
            "Usa las cotas exactas en MILÍMETROS del plano de Pasada 1 (y las vistas si tienes visión) para diseñar "
            "el ensamblaje/pieza CAD sólido real en FreeCAD (`def construir(cad):`). Crea sólidos BRep reales, "
            "subpiezas limpias, agujeros/booleanas, chaflanes y simetría. Devuelve SOLO el bloque ```python ... ```."
        )
    else:
        contenido_p2 = contenido

    mensajes: list[dict[str, Any]] = [{"role": "user", "content": contenido_p2}]
    ultimo_error = "sin respuesta"
    errores_turno: list[str] = []
    temp_actual = 0.20 if es_edicion else 0.25
    ejecuciones = 0
    sys_cad = _SISTEMA_FREECAD
    try:
        from . import memoria_creativa
        sys_cad = _SISTEMA_FREECAD + "\n\n" + memoria_creativa.contexto_evolutivo_3d(texto_pedido, motor="freecad")
    except Exception:  # noqa: BLE001
        pass

    for ronda in range(4):
        if ronda == 0:
            avisar("Pasada 2: programando sólidos BRep paramétricos en FreeCAD 1.1.4 (%s)" % (bk.get("etiqueta") or "LLM"))
        else:
            avisar("Pasada 2 (FreeCAD): reparando script CAD (ronda %d: %s)" % (ronda + 1, ultimo_error[:110]))

        texto_llm = llm_3d_bridge.chatear(
            bk,
            mensajes,
            system_prompt=sys_cad,
            max_tokens=8192,
            temperature=temp_actual,
            reasoning="off",
            imagenes_extra=imagenes_vision if ronda == 0 else None,
        )
        codigo = _extraer_script_cad(texto_llm)
        if not codigo:
            ultimo_error = "No devolviste un bloque ```python ... ``` con `def construir(cad):`."
            temp_actual = 0.15
            mensajes = [
                {"role": "user", "content": contenido_p2},
                {"role": "assistant", "content": texto_llm[:4000] or "(vacío)"},
                {"role": "user", "content": ultimo_error + " Devuelve SOLO el bloque ```python ... ``` completo con `TITULO = ...` y `def construir(cad):`."},
            ]
            continue

        try:
            matick_freecad_kit.validar_script_freecad(codigo)
        except ValueError as exc:
            ultimo_error = "Validación AST/Sandbox FreeCAD: %s" % exc
            errores_turno.append(ultimo_error[:180])
            temp_actual = 0.15
            mensajes = [
                {"role": "user", "content": contenido_p2},
                {"role": "assistant", "content": "```python\n" + codigo[:10000] + "\n```"},
                {"role": "user", "content": f"Corrige este error en tu script FreeCAD ({ultimo_error}) y devuelve SOLO el bloque ```python ... ```."},
            ]
            continue

        if ejecuciones >= 3:
            break
        ejecuciones += 1
        titulo = _titulo_desde_script(codigo, texto_pedido)
        if carpeta_trabajo is None:
            carpeta_trabajo = carpeta_base or (PROYECTOS / ("%s-%s" % (_slug(titulo), time.strftime("%Y%m%d-%H%M%S"))))

        if referencia is not None and referencia.is_file() and not ref_local_nombre:
            carpeta_trabajo.mkdir(parents=True, exist_ok=True)
            dst_ref = carpeta_trabajo / ("referencia" + referencia.suffix.lower())
            if not dst_ref.is_file():
                shutil.copy2(referencia, dst_ref)
            ref_local_nombre = dst_ref.name

        avisar("construyendo sólidos BRep en FreeCAD 1.1.4 y exportando .FCStd, .step y .stl")
        try:
            obj_pol_fc = blender_matick.extraer_objetivo_poligonos(texto_pedido)
            r_fc = _correr_script_freecad(codigo, titulo, carpeta_trabajo, objetivo_poligonos=obj_pol_fc)
        except RuntimeError as exc:
            ultimo_error = str(exc)[:900]
            errores_turno.append(ultimo_error[:180])
            temp_actual = 0.15
            mensajes = [
                {"role": "user", "content": contenido_p2},
                {"role": "assistant", "content": "```python\n" + codigo[:11000] + "\n```"},
                {"role": "user", "content": (
                    f"Al ejecutar tu script en FreeCAD 1.1.4 ocurrió este error:\n{ultimo_error}\n\n"
                    "Revisa dimensiones en mm (>0.2), perfiles cerrados, radios de redondeo/chaflán menores a los espesores, "
                    "y usa los métodos exactos de `cad`. Devuelve SOLO el bloque ```python ... ``` completo y corregido."
                )},
            ]
            continue

        # Renderizar 4 vistas HD + GLB interactivo usando Blender 5.3
        avisar("renderizando 4 vistas HD y generando GLB interactivo desde los sólidos de FreeCAD")
        r_vis = _renderizar_cad_en_blender(
            carpeta_trabajo, titulo, r_fc["manifiesto"], r_fc["stl_path"], referencia_nombre=ref_local_nombre
        )
        # Limpiar mallas temporales por pieza
        try:
            shutil.rmtree(carpeta_trabajo / "_piezas_cad", ignore_errors=True)
        except OSError:
            pass

        stem = _slug(titulo)
        vistas = [v for v in (r_vis.get("vistas") or []) if (carpeta_trabajo / v).is_file()]
        if not vistas and (carpeta_trabajo / "vista-previa.png").is_file():
            vistas = ["vista-previa.png"]
        glb_name = f"{stem}.glb" if (carpeta_trabajo / f"{stem}.glb").is_file() else None
        p1_limpio = {k: v for k, v in pasada1_info.items() if k != "imagenes_vision"} if pasada1_info else None

        info: dict[str, Any] = {
            "titulo": r_fc.get("titulo") or titulo,
            "modo": "3d",
            "motor": "freecad-parametrico",
            "programa": "freecad",
            "carpeta": carpeta_trabajo.name,
            "ruta": str(carpeta_trabajo),
            "fcstd": r_fc["fcstd"],
            "step": r_fc["step"],
            "stl": r_fc["stl"],
            "glb": glb_name,
            "glb_alta": (
                str(r_vis.get("glb_alta"))
                if r_vis.get("glb_alta") and (carpeta_trabajo / str(r_vis.get("glb_alta"))).is_file()
                else None
            ),
            "vista": vistas[0] if vistas else None,
            "vistas": vistas,
            "script": "script_freecad.py",
            "piezas": int(r_fc.get("piezas") or 0),
            "objetos": int(r_fc.get("piezas") or 0),
            "solidos": int(r_fc.get("solidos") or 0),
            "caras_brep": int(r_fc.get("caras_brep") or 0),
            "poligonos": int(r_vis.get("poligonos") or r_vis.get("caras") or r_fc.get("poligonos") or 0),
            "all_shapes_valid": bool(r_fc.get("all_shapes_valid")),
            "volumen_cm3": float(r_fc.get("volumen_cm3") or 0.0),
            "bbox_mm": r_fc.get("bbox_mm") or {},
            "dimensiones": r_fc.get("dimensiones_m") or [],
            "vertices": int(r_vis.get("vertices") or 0),
            "caras": int(r_vis.get("caras") or 0),
            "verificacion": r_vis.get("verificacion") or {},
            "silueta": r_vis.get("silueta") or {},
            "verificado": bool(r_fc.get("all_shapes_valid")) and bool(r_fc.get("solidos", 0) > 0) and (
                not r_vis.get("verificacion") or all(isinstance(v, dict) and v.get("ok") for v in (r_vis.get("verificacion") or {}).values())
            ),
            "avisos": list(r_fc.get("avisos") or []) + list(r_vis.get("avisos") or []),
            "version": version,
            "segundos": round(time.time() - inicio, 1),
            "freecad_version": r_fc.get("freecad_version") or "1.1.4",
            "pipeline": "2-pasadas" if p1_limpio else "pasada-directa",
            "backend_llm": bk.get("etiqueta") or bk.get("tipo") or "local",
            "fecha": time.strftime("%Y-%m-%d %H:%M"),
        }
        if p1_limpio:
            info["pasada1"] = p1_limpio
        if datos_ref:
            info["referencia"] = datos_ref
        try:
            from . import memoria_creativa
            evo = memoria_creativa.registrar_proyecto_3d(
                "freecad",
                texto_pedido,
                info,
                codigo,
                errores_corregidos=errores_turno,
                es_correccion=es_edicion,
                queja_usuario=texto_pedido if es_edicion else "",
            )
            info["calidad_score"] = evo["score"]
            info["nivel_maestria"] = evo["resumen"]["nivel_maestria"]
        except Exception:  # noqa: BLE001
            pass
        _guardar_meta(info, carpeta_trabajo)
        return info

    raise RuntimeError("No pude completar el diseño paramétrico en FreeCAD tras reparar el script (%s)." % ultimo_error[:320])


def generar(
    server: Any,
    model: str,
    params: dict[str, Any],
    contenido: Any,
    texto: str,
    conversacion: str | None,
    avisar: Callable[[str], None] | None = None,
    imagen: str | None = None,
    historial: list[dict[str, Any]] | None = None,
    backend: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from . import blender_matick

    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    ref = blender_matick.ruta_referencia(contenido, texto, imagen, historial=historial)
    idea_mem = None
    if ref is None:
        try:
            from . import memoria_creativa
            if memoria_creativa.es_pedido_3d_abierto(texto):
                idea_mem = memoria_creativa.elegir_idea_3d_desde_memoria(motor="freecad")
                avisar("🎲 Memoria 3D CAD: elegí «%s» inspirado en tus proyectos previos" % idea_mem["titulo"])
                texto = idea_mem["prompt"]
                if isinstance(contenido, str):
                    contenido = idea_mem["prompt"]
        except Exception:  # noqa: BLE001
            idea_mem = None
    info = _generar_y_correr_cad(
        server, model, params, contenido, texto, None, 1, inicio, avisar,
        es_edicion=False, referencia=ref, backend=backend,
    )
    if idea_mem:
        info["uso_memoria"] = True
        info["inspirado_en"] = idea_mem.get("categoria_nombre") or ""
        _guardar_meta(info, PROYECTOS / info["carpeta"])
    _recordar(conversacion, info)
    return info


def corregir(
    server: Any,
    model: str,
    params: dict[str, Any],
    contenido: Any,
    previo: dict[str, Any],
    conversacion: str | None,
    avisar: Callable[[str], None] | None = None,
    imagen: str | None = None,
    historial: list[dict[str, Any]] | None = None,
    backend: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from . import blender_matick

    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    carpeta_prev = PROYECTOS / previo["carpeta"]
    version = int(previo.get("version", 1)) + 1
    base = re.sub(r"-v\d+(?:-\d{6})?$", "", previo["carpeta"])
    carpeta = PROYECTOS / ("%s-v%d" % (base, version))
    if carpeta.exists():
        carpeta = PROYECTOS / ("%s-v%d-%s" % (base, version, time.strftime("%H%M%S")))

    script_prev = (carpeta_prev / "script_freecad.py").read_text(encoding="utf-8")[:24000]
    texto_cambio = (
        " ".join(str(p.get("text") or "") for p in contenido if isinstance(p, dict) and p.get("type") == "text")
        if isinstance(contenido, list) else str(contenido or "")
    ).strip()
    ref_corr = blender_matick.ruta_referencia(contenido, texto_cambio, imagen, historial=historial) or next(
        iter(sorted(carpeta_prev.glob("referencia.*"))), None
    )
    antes = (
        "Este es el script Python ACTUAL del modelo paramétrico en FreeCAD 1.1.4:\n```python\n"
        + script_prev + "\n```\n\nLa persona pide estos cambios:\n"
    )
    despues = (
        "\n\nAplica SOLO los cambios solicitados y conserva el resto de los sólidos, cotas en mm y detalles. "
        "Devuelve el script COMPLETO actualizado dentro de un bloque ```python ... ```."
    )
    info = _generar_y_correr_cad(
        server, model, params, blender_matick._con_pista(contenido, despues, antes),
        previo.get("titulo") or "Diseño CAD FreeCAD", carpeta, version, inicio, avisar,
        es_edicion=True, referencia=ref_corr, backend=backend,
    )
    info["anterior"] = previo["carpeta"]
    _guardar_meta(info, carpeta)
    _recordar(conversacion, info)
    return info


def mensaje(info: dict[str, Any]) -> str:
    bb = info.get("bbox_mm") or {}
    medida = (
        "%.1f × %.1f × %.1f mm" % (float(bb["x"]), float(bb["y"]), float(bb["z"]))
        if all(k in bb for k in ("x", "y", "z")) else "CAD 3D"
    )
    hecho = "corregí tu diseño CAD (versión %d):" % info["version"] if info.get("version", 1) > 1 else "diseñé"
    partes_m = [
        "%d pieza%s" % (info.get("piezas") or 0, "" if info.get("piezas") == 1 else "s"),
        "%d sólido%s BRep" % (info.get("solidos") or 0, "" if info.get("solidos") == 1 else "s"),
        medida,
        "%.1f cm³" % float(info.get("volumen_cm3") or 0.0),
        "%s s" % info.get("segundos", 0),
    ]
    partes = ["Listo, %s **%s** en FreeCAD %s — %s." % (hecho, info["titulo"], info.get("freecad_version", "1.1.4"), ", ".join(partes_m))]
    if info.get("pipeline") == "2-pasadas":
        bk_txt = (" · diseñado con **%s**" % info["backend_llm"]) if info.get("backend_llm") else ""
        partes.append("🔁 **Flujo de 2 pasadas:** Pasada 1 (referencia 3D volumétrica en mm) → Pasada 2 (sólidos paramétricos BRep reales en FreeCAD)%s." % bk_txt)
    elif info.get("backend_llm"):
        partes.append("⚙️ Motor de diseño: **%s**." % info["backend_llm"])

    c = info["carpeta"]
    if info.get("vista"):
        partes.append("![Vista previa CAD de %s](/app/freecad/%s/%s)" % (info["titulo"].replace("]", ""), c, info["vista"]))
    enlaces = ["[📐 Abrir en FreeCAD](/app/freecad/abrir/%s)" % c, "[📁 Abrir la carpeta](/app/freecad/carpeta/%s)" % c]
    if info.get("fcstd"):
        enlaces.append("[⬇ .FCStd](/app/freecad/%s/%s)" % (c, info["fcstd"]))
    if info.get("step"):
        enlaces.append("[⬇ STEP industrial](/app/freecad/%s/%s)" % (c, info["step"]))
    if info.get("stl"):
        enlaces.append("[⬇ STL para imprimir (mm)](/app/freecad/%s/%s)" % (c, info["stl"]))
    if info.get("glb"):
        enlaces.append("[⬇ GLB](/app/freecad/%s/%s)" % (c, info["glb"]))
    p1 = info.get("pasada1") or {}
    if p1.get("hoja_referencia") and (PROYECTOS / c / str(p1["hoja_referencia"])).is_file():
        enlaces.append("[🧩 Ver Referencia Pasada 1](/app/freecad/%s/%s)" % (c, p1["hoja_referencia"]))
    partes.append(" · ".join(enlaces))

    estado_brep = "sólidos BRep válidos en OpenCASCADE" if info.get("all_shapes_valid") else "geometría generada (revisa alertas BRep)"
    partes.append("✅ Verificado: %s (%d caras BRep, %s)%s." % (
        estado_brep, int(info.get("caras_brep") or 0), medida,
        ", vista HD y GLB interactivo verificados" if info.get("glb") and info.get("vista") else "",
    ))
    if info.get("uso_memoria"):
        partes.append("🎲 **Memoria Evolutiva 3D:** diseño elegido al azar según tu historial y preferencias (%s)." % (info.get("inspirado_en") or "CAD"))
    if info.get("calidad_score"):
        nm = info.get("nivel_maestria") or {}
        partes.append("📈 **Aprendizaje 3D:** calidad %d/100 · Nivel %s (guardado para mejorar el próximo diseño)." % (
            int(info["calidad_score"]), str(nm.get("etiqueta") or "En progreso"),
        ))
    partes.append("Guardado en: `%s`" % info["ruta"])
    if info.get("avisos"):
        partes.append("⚠️ " + "; ".join(str(a) for a in info["avisos"][:4]))
    partes.append("Puedes rotar el modelo aquí mismo, abrirlo en FreeCAD o pedirme cambios de cotas, agujeros, chaflanes o piezas.")
    return "\n\n".join(partes)


# ----------------------------------------------------------------------------- rutas seguras, abrir y listar proyectos FreeCAD
def carpeta_valida(nombre: str) -> Path | None:
    if not _CARPETA.match(nombre or ""):
        return None
    r = (PROYECTOS / nombre).resolve()
    return r if r.is_relative_to(PROYECTOS.resolve()) and r.is_dir() else None


def archivo_valido(carpeta: str, nombre: str) -> tuple[Path, str] | None:
    base = carpeta_valida(carpeta)
    if base is None or not re.fullmatch(r"[A-Za-z0-9._-]{1,140}\.(png|glb|stl|step|stp|fcstd|json|py)", nombre or "", re.I):
        return None
    ext = Path(nombre).suffix.lower()
    if ext == ".json" and nombre not in ("meta.json", "especificacion.json", "plano-pasada1.json"):
        return None
    if ext == ".py" and nombre != "script_freecad.py":
        return None
    r = (base / nombre).resolve()
    if not r.is_relative_to(base) or not r.is_file():
        return None
    tipo = {
        ".png": "image/png",
        ".glb": "model/gltf-binary",
        ".stl": "model/stl",
        ".step": "application/step",
        ".stp": "application/step",
        ".fcstd": "application/octet-stream",
        ".json": "application/json; charset=utf-8",
        ".py": "text/plain; charset=utf-8",
    }[ext]
    return r, tipo


def abrir_en_freecad(carpeta: str) -> Path:
    base = carpeta_valida(carpeta)
    if base is None:
        raise FileNotFoundError("Proyecto de FreeCAD no encontrado")
    fcstd = next(iter(sorted(base.glob("*.FCStd"))), None) or next(iter(sorted(base.glob("*.fcstd"))), None)
    if fcstd is None or not GUI_EXE.is_file():
        raise FileNotFoundError("Falta el archivo .FCStd o la instalación portátil de FreeCAD")
    subprocess.Popen(
        [str(GUI_EXE), str(fcstd)],
        cwd=str(base),
        env=_entorno_limpio(),
        shell=False,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    return fcstd


def abrir_carpeta(carpeta: str) -> Path:
    base = carpeta_valida(carpeta)
    if base is None:
        raise FileNotFoundError("Proyecto de FreeCAD no encontrado")
    os.startfile(str(base))  # noqa: S606
    return base


def listar_proyectos(limite: int = 16) -> list[dict[str, Any]]:
    if not PROYECTOS.is_dir():
        return []
    carpetas = [d for d in PROYECTOS.iterdir() if d.is_dir() and not d.name.startswith("_") and _CARPETA.match(d.name)]
    carpetas.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    salida = []
    for d in carpetas[:max(1, min(40, int(limite)))]:
        meta: dict[str, Any] = {}
        mp = d / "meta.json"
        if mp.is_file():
            try:
                loaded = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except (OSError, ValueError):
                pass
        fcstd = meta.get("fcstd") or next((f.name for f in sorted(d.glob("*.FCStd"))), None)
        step = meta.get("step") or next((f.name for f in sorted(d.glob("*.step"))), None)
        glb = meta.get("glb") or next((f.name for f in sorted(d.glob("*.glb"))), None)
        vista = meta.get("vista") or ("vista-previa.png" if (d / "vista-previa.png").is_file() else None)
        if not fcstd and not step and not glb:
            continue
        titulo = str(meta.get("titulo") or d.name.rsplit("-", 2)[0].replace("-", " ").title())[:80]
        salida.append({
            "programa": "freecad",
            "carpeta": d.name,
            "titulo": titulo,
            "modo": "3d",
            "motor": meta.get("motor") or "freecad-parametrico",
            "fcstd": fcstd,
            "step": step,
            "stl": meta.get("stl") or next((f.name for f in sorted(d.glob("*.stl"))), None),
            "glb": glb,
            "vista": vista,
            "vistas": meta.get("vistas") or ([vista] if vista else []),
            "script": "script_freecad.py" if (d / "script_freecad.py").is_file() else None,
            "objetos": int(meta.get("objetos") or meta.get("piezas") or 0),
            "vertices": int(meta.get("vertices") or 0),
            "dimensiones": meta.get("dimensiones") or [],
            "bbox_mm": meta.get("bbox_mm") or {},
            "fecha": meta.get("fecha") or time.strftime("%Y-%m-%d %H:%M", time.localtime(d.stat().st_mtime)),
        })
    return salida


# ----------------------------------------------------------------------------- importador IPT (InventorLoader)
def inspeccionar_ipt(root, infos, avisar=lambda _texto: None):
    """Importa piezas IPT locales, exporta FCStd/STEP y devuelve medidas reales."""
    root = Path(root).resolve()
    adjuntos = (root / "datos" / "adjuntos").resolve()
    if not isinstance(infos, list) or not 1 <= len(infos) <= 10:
        raise ValueError("Indica entre 1 y 10 archivos IPT.")
    if not GUI_EXE.is_file() or not IPT_WORKER.is_file():
        raise FileNotFoundError("No se encontró FreeCAD o el trabajador de importación IPT.")
    if not (IPT_IMPORTER / "Import_IPT.py").is_file() or not (IPT_IMPORTER / "LICENSE").is_file():
        raise FileNotFoundError("No se encontró la copia local de InventorLoader.")

    entradas = []
    for index, info in enumerate(infos, 1):
        if not isinstance(info, dict):
            raise ValueError("La información del adjunto IPT no es válida.")
        ruta = Path(str(info.get("ruta") or "")).resolve()
        try:
            ruta.relative_to(adjuntos)
        except ValueError as exc:
            raise ValueError("Solo se pueden importar archivos guardados en datos\\adjuntos.") from exc
        if ruta.suffix.lower() != ".ipt" or not ruta.is_file():
            raise ValueError("El adjunto debe ser un archivo IPT existente.")
        if ruta.stat().st_size > 60 * 1024 * 1024:
            raise ValueError("Cada archivo IPT puede pesar hasta 60 MB.")
        nombre = str(info.get("nombre") or ruta.name)[:120]
        slug = re.sub(r"[^a-z0-9]+", "-", Path(nombre).stem.casefold()).strip("-")[:48] or "pieza"
        entradas.append((index, info, ruta, nombre, slug))

    proyectos = root / "Descargas +" / "Modelos 3D" / "FreeCAD"
    proyectos.mkdir(parents=True, exist_ok=True)
    salida = proyectos / ("inventor-" + uuid.uuid4().hex[:10])
    salida.mkdir(parents=False, exist_ok=False)
    temporales = root / "datos" / "temporal" / "inventor-loader"
    temporales.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="ipt-", dir=str(temporales)) as tmp:
        staging = Path(tmp)
        fuentes = staging / "fuentes"
        fuentes.mkdir()
        request_items = []
        esperados = {}
        for index, info, ruta, nombre, slug in entradas:
            fuente = fuentes / ("%02d-%s.ipt" % (index, slug))
            shutil.copy2(ruta, fuente)
            fcstd = salida / ("%02d-%s.FCStd" % (index, slug))
            step = salida / ("%02d-%s.step" % (index, slug))
            attachment_id = str(info.get("id") or "")
            request_items.append({
                "attachment_id": attachment_id,
                "name": nombre,
                "source": str(fuente),
                "fcstd": str(fcstd),
                "step": str(step),
            })
            esperados[attachment_id or str(index)] = (fcstd, step)

        request_path = staging / "request.json"
        result_path = staging / "result.json"
        log_path = salida / "importador-freecad.log"
        request_path.write_text(json.dumps({
            "importer": str(IPT_IMPORTER),
            "items": request_items,
        }, ensure_ascii=False), encoding="utf-8")
        log_path.write_text("", encoding="utf-8")
        env = dict(
            _entorno_limpio(),
            MATICK_IPT_REQUEST=str(request_path),
            MATICK_IPT_RESULT=str(result_path),
            MATICK_IPT_LOG=str(log_path),
        )
        avisar("Importando %d pieza(s) IPT de forma local con FreeCAD." % len(request_items))
        startupinfo = None
        try:
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0
            process = subprocess.Popen(
                [str(GUI_EXE), str(IPT_WORKER)],
                cwd=str(GUI_EXE.parent),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                startupinfo=startupinfo,
            )
            try:
                stdout, stderr = process.communicate(timeout=180)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                process.communicate()
                raise RuntimeError("FreeCAD tardó más de 180 segundos al importar el IPT; el proceso se detuvo.") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("FreeCAD tardó más de 180 segundos al iniciar la importación IPT.") from exc

        log_actual = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
        log_path.write_text(
            (log_actual + "\nSTDOUT\n" + (stdout or "") + "\nSTDERR\n" + (stderr or ""))[-15000:],
            encoding="utf-8",
        )
        if not result_path.is_file():
            detail = (stderr or stdout)[-1200:].strip()
            raise RuntimeError(
                "FreeCAD no devolvió el resultado de importación (código %d). Log local: %s%s"
                % (process.returncode, log_path, " · " + detail if detail else "")
            )
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError("FreeCAD devolvió un resultado IPT inválido.") from exc
        filas = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(filas, list) or len(filas) != len(request_items):
            detalle = next((str(row.get("error")) for row in filas or []
                            if isinstance(row, dict) and row.get("error")), "")
            raise RuntimeError("La importación IPT no produjo resultados completos. " + detalle[:400])

        por_id = {str(row.get("attachment_id") or ""): row for row in filas if isinstance(row, dict)}
        resultados = []
        for index, info, _ruta, nombre, _slug in entradas:
            attachment_id = str(info.get("id") or "")
            row = por_id.get(attachment_id)
            if row is None:
                row = filas[index - 1] if isinstance(filas[index - 1], dict) else {}
            row = dict(row)
            row["attachment_id"] = attachment_id
            row["name"] = nombre
            if not row.get("error"):
                fcstd, step = esperados[attachment_id or str(index)]
                bbox = row.get("bbox_mm")
                if (not fcstd.is_file() or not step.is_file()
                        or not isinstance(bbox, dict)
                        or any(isinstance(bbox.get(axis), bool)
                               or not isinstance(bbox.get(axis), (int, float))
                               or not math.isfinite(bbox[axis]) or bbox[axis] <= 0
                               for axis in ("x", "y", "z"))):
                    row["error"] = "FreeCAD no produjo archivos CAD válidos y medidas completas."
                else:
                    row["fcstd"] = str(fcstd)
                    row["step"] = str(step)
                    avisos = []
                    if not row.get("all_shapes_valid") or not row.get("solids"):
                        avisos.append("FreeCAD no confirmó una geometría sólida válida; no se puede verificar el ajuste.")
                    if process.returncode != 0:
                        avisos.append("FreeCAD terminó con código %d." % process.returncode)
                    if avisos:
                        row["warning"] = " ".join(avisos)
            resultados.append(row)

    if any(not row.get("error") for row in resultados):
        avisar("FreeCAD creó archivos FCStd y STEP para las piezas importadas correctamente.")
    return resultados
