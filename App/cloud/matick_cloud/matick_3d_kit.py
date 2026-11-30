"""Kit de ingeniería y arte procedural 3D de Matick para Blender 5.3.0.

Incluye:
- Validador AST estricto (sandbox) para ejecutar scripts 3D generados por IA sin riesgo al sistema.
- Gestor de herramientas 3D auto-creadas y persistentes en ``Descargas +/Modelos 3D/Blender/_herramientas_3d``.
- Constructores paramétricos de alto nivel (``Matick3DKit``): materiales PBR, cilindros huecos,
  tornos, extrusiones en metros reales, tubos curvos, lofts, aletas de enfriamiento, engranajes,
  resortes helicoidales, tornillería, patrones, booleanas aplicadas y biseles compatibles con Blender 5.3.0.
"""
from __future__ import annotations

import ast
import datetime as _dt
import json
import math
import random
import re
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parents[3]
DIR_HERRAMIENTAS = RAIZ / "Descargas +" / "Modelos 3D" / "Blender" / "_herramientas_3d"
CATALOGO_HERRAMIENTAS = DIR_HERRAMIENTAS / "catalogo.json"
ARCHIVO_LECCIONES_3D = RAIZ / "datos" / "blender" / "lecciones_3d.json"
_NOMBRE_HERR = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
_MAX_SCRIPT_CHARS = 45000
MAX_POLIGONOS_SOPORTADOS = 2_000_000
UMBRAL_VISOR_WEB_POLIGONOS = 260_000

# ----------------------------------------------------------------------------- Sandbox AST estricto
IMPORTS_PERMITIDOS = {
    "bpy", "bmesh", "mathutils", "math", "random", "colorsys",
    "itertools", "functools", "collections", "statistics", "numpy", "matick_3d_kit",
}

MODULOS_BLOQUEADOS = {
    "os", "sys", "subprocess", "pathlib", "shutil", "socket", "urllib", "http",
    "ctypes", "importlib", "builtins", "io", "tempfile", "glob", "pickle",
    "marshal", "inspect", "signal", "threading", "multiprocessing", "asyncio",
    "concurrent", "pty", "fcntl", "winreg", "msvcrt", "webbrowser", "platform",
    "code", "codeop", "operator", "gc", "sysconfig",
}

FUNCIONES_BLOQUEADAS = {
    "eval", "exec", "compile", "__import__", "open", "breakpoint",
    "globals", "locals", "vars", "getattr", "setattr", "delattr",
    "memoryview", "exit", "quit",
}

ATRIBUTOS_BLOQUEADOS = {
    "__builtins__", "__subclasses__", "__globals__", "__code__", "__closure__",
    "__import__", "__loader__", "__spec__", "__mro__", "__bases__", "__dict__",
    "__class__", "__init_subclass__", "__reduce__", "__reduce_ex__", "__getattribute__",
    "__setattr__", "__delattr__", "func_globals", "func_code", "gi_frame", "cr_frame",
    "f_back", "f_globals", "f_locals", "f_builtins",
}

BPY_OPS_BLOQUEADOS = {
    ("bpy", "ops", "wm"),
    ("bpy", "ops", "script"),
    ("bpy", "ops", "preferences"),
    ("bpy", "app", "handlers"),
    ("bpy", "app", "driver_namespace"),
}


def _ruta_atributo(nodo: ast.AST) -> list[str] | None:
    partes: list[str] = []
    cur = nodo
    while isinstance(cur, ast.Attribute):
        partes.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        partes.append(cur.id)
        partes.reverse()
        return partes
    return None


def validar_script_bpy(codigo: str) -> None:
    """Valida sintaxis y seguridad AST de un script 3D antes de abrir Blender."""
    if not isinstance(codigo, str) or not codigo.strip():
        raise ValueError("El script 3D está vacío.")
    if len(codigo) > _MAX_SCRIPT_CHARS:
        raise ValueError("El script 3D excede el límite de %d caracteres." % _MAX_SCRIPT_CHARS)
    try:
        arbol = ast.parse(codigo, filename="script_modelo.py", mode="exec")
    except SyntaxError as exc:
        raise ValueError("Error de sintaxis en línea %s: %s" % (exc.lineno or "?", exc.msg)) from exc

    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                raiz = alias.name.split(".", 1)[0]
                if raiz in MODULOS_BLOQUEADOS or raiz not in IMPORTS_PERMITIDOS:
                    raise ValueError("Importación no permitida: '%s'." % alias.name)
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.level and nodo.level > 0:
                raise ValueError("No se permiten importaciones relativas.")
            mod = nodo.module or ""
            raiz = mod.split(".", 1)[0]
            if raiz in MODULOS_BLOQUEADOS or raiz not in IMPORTS_PERMITIDOS:
                raise ValueError("Importación no permitida desde: '%s'." % mod)
            for alias in nodo.names:
                if alias.name == "*":
                    raise ValueError("No se permite 'from %s import *'." % mod)
        elif isinstance(nodo, ast.Name):
            if nodo.id in FUNCIONES_BLOQUEADAS or nodo.id in ATRIBUTOS_BLOQUEADOS:
                raise ValueError("Identificador restringido: '%s'." % nodo.id)
        elif isinstance(nodo, ast.Attribute):
            if nodo.attr in ATRIBUTOS_BLOQUEADOS or (nodo.attr.startswith("__") and nodo.attr.endswith("__")):
                raise ValueError("Atributo restringido: '.%s'." % nodo.attr)
            ruta = _ruta_atributo(nodo)
            if ruta:
                if len(ruta) >= 3 and tuple(ruta[:3]) in BPY_OPS_BLOQUEADOS:
                    raise ValueError("Acceso bloqueado a '%s'." % ".".join(ruta[:3]))
                if len(ruta) >= 3 and ruta[0] == "bpy" and ruta[1] == "ops":
                    if ruta[2].startswith(("export_", "import_")):
                        raise ValueError("Operación de E/S bloqueada: 'bpy.ops.%s'." % ruta[2])
        elif isinstance(nodo, ast.Call):
            if isinstance(nodo.func, ast.Name):
                if nodo.func.id in FUNCIONES_BLOQUEADAS:
                    raise ValueError("Llamada restringida: '%s()'." % nodo.func.id)
                if nodo.func.id == "type" and len(nodo.args) >= 3:
                    raise ValueError("No se permite type() dinámico de 3 argumentos.")


_MATHUTILS_TOL_CACHE = None


def mathutils_tolerante():
    """Envuelve `mathutils` para aceptar Vector(x,y,z) / Euler(x,y,z) sin romper isinstance."""
    global _MATHUTILS_TOL_CACHE
    if _MATHUTILS_TOL_CACHE is not None:
        return _MATHUTILS_TOL_CACHE
    import types
    import mathutils as real_mu

    real_vec = real_mu.Vector
    real_eul = real_mu.Euler

    class _MetaVec(type):
        def __instancecheck__(cls, inst):
            return isinstance(inst, real_vec)

        def __subclasscheck__(cls, sub):
            return sub is cls or issubclass(sub, real_vec)

    class _VectorTolerante(metaclass=_MetaVec):
        def __new__(cls, *args):
            if not args:
                return real_vec((0.0, 0.0, 0.0))
            if len(args) == 1:
                return real_vec(args[0])
            return real_vec(tuple(float(a) for a in args[:4]))

    class _MetaEul(type):
        def __instancecheck__(cls, inst):
            return isinstance(inst, real_eul)

        def __subclasscheck__(cls, sub):
            return sub is cls or issubclass(sub, real_eul)

    class _EulerTolerante(metaclass=_MetaEul):
        def __new__(cls, *args, order: str = "XYZ"):
            if not args:
                return real_eul((0.0, 0.0, 0.0), order)
            if len(args) == 1:
                return real_eul(args[0], order)
            if len(args) == 2 and isinstance(args[1], str):
                return real_eul(args[0], args[1])
            return real_eul(tuple(float(a) for a in args[:3]), order)

    mod = types.ModuleType("mathutils")
    for attr in dir(real_mu):
        if attr.startswith("_"):
            continue
        setattr(mod, attr, getattr(real_mu, attr))
    mod.Vector = _VectorTolerante
    mod.Euler = _EulerTolerante
    _MATHUTILS_TOL_CACHE = mod
    return mod


def _import_seguro(name: str, globals=None, locals=None, fromlist=(), level: int = 0):
    if level != 0:
        raise ImportError("Importaciones relativas no permitidas.")
    raiz = str(name or "").split(".", 1)[0]
    if raiz in MODULOS_BLOQUEADOS or raiz not in IMPORTS_PERMITIDOS:
        raise ImportError("Módulo no permitido en sandbox 3D: %s" % name)
    if name == "mathutils" or (name.startswith("mathutils.") and not fromlist):
        return mathutils_tolerante()
    return __import__(name, globals, locals, fromlist, 0)


def builtins_seguros() -> dict[str, Any]:
    """Subconjunto seguro de builtins para ejecutar scripts 3D en Blender."""
    return {
        "abs": abs, "all": all, "any": any, "bin": bin, "bool": bool,
        "callable": callable, "chr": chr, "complex": complex, "dict": dict,
        "divmod": divmod, "enumerate": enumerate, "filter": filter, "float": float,
        "format": format, "frozenset": frozenset, "hasattr": hasattr, "hash": hash,
        "hex": hex, "int": int, "isinstance": isinstance, "issubclass": issubclass,
        "iter": iter, "len": len, "list": list, "map": map, "max": max, "min": min,
        "next": next, "object": object, "oct": oct, "ord": ord, "pow": pow,
        "print": print, "range": range, "repr": repr, "reversed": reversed,
        "round": round, "set": set, "slice": slice, "sorted": sorted, "str": str,
        "sum": sum, "tuple": tuple, "type": type, "zip": zip,
        "Exception": Exception, "ValueError": ValueError, "TypeError": TypeError,
        "RuntimeError": RuntimeError, "IndexError": IndexError, "KeyError": KeyError,
        "ZeroDivisionError": ZeroDivisionError, "StopIteration": StopIteration,
        "__import__": _import_seguro,
    }


# ----------------------------------------------------------------------------- Gestor de herramientas 3D
def _leer_catalogo() -> list[dict[str, Any]]:
    try:
        datos = json.loads(CATALOGO_HERRAMIENTAS.read_text(encoding="utf-8"))
        if isinstance(datos, list):
            return [d for d in datos if isinstance(d, dict) and _NOMBRE_HERR.match(str(d.get("nombre") or ""))]
    except (OSError, ValueError):
        pass
    return []


def listar_herramientas() -> list[dict[str, Any]]:
    """Lista las herramientas 3D auto-creadas por Matick que existen en disco."""
    salida = []
    for item in _leer_catalogo():
        archivo = DIR_HERRAMIENTAS / (item["nombre"] + ".py")
        if archivo.is_file():
            salida.append({
                "nombre": item["nombre"],
                "descripcion": str(item.get("descripcion") or "")[:240],
                "firma": str(item.get("firma") or f"{item['nombre']}(kit, ...)"),
                "creada_en": str(item.get("creada_en") or ""),
                "archivo": archivo.name,
            })
    return salida


def resumen_herramientas_prompt() -> str:
    """Devuelve texto corto con las herramientas disponibles para inyectar al prompt del LLM."""
    lista = listar_herramientas()
    if not lista:
        return "(Todavía no hay herramientas personalizadas guardadas; puedes crear las que necesites con kit.crear_herramienta.)"
    lineas = []
    for h in lista[:20]:
        lineas.append("- %s -> invocación: kit.herramienta(%r, ...): %s" % (h["firma"], h["nombre"], h["descripcion"]))
    return "\n".join(lineas)


def _extraer_firma(codigo: str, nombre: str) -> str:
    try:
        arbol = ast.parse(codigo)
        for nodo in arbol.body:
            if isinstance(nodo, ast.FunctionDef) and nodo.name == nombre:
                args = [a.arg for a in nodo.args.args]
                return "%s(%s)" % (nombre, ", ".join(args))
    except SyntaxError:
        pass
    return f"{nombre}(kit, ...)"


def guardar_herramienta(nombre: str, descripcion: str, codigo: str) -> dict[str, Any]:
    """Valida por AST y persiste una herramienta 3D reutilizable en ``_herramientas_3d``."""
    clave = re.sub(r"[^a-z0-9_]+", "_", str(nombre or "").strip().lower()).strip("_")
    if not _NOMBRE_HERR.match(clave):
        raise ValueError("Nombre de herramienta inválido (usa minúsculas, números y guion bajo, 2-49 chars).")
    if not isinstance(codigo, str) or len(codigo.strip()) < 15:
        raise ValueError("El código de la herramienta es demasiado corto.")
    validar_script_bpy(codigo)
    arbol = ast.parse(codigo)
    tiene_fn = any(isinstance(n, ast.FunctionDef) and n.name == clave for n in arbol.body)
    if not tiene_fn:
        raise ValueError("La herramienta '%s' debe definir 'def %s(kit, ...):'." % (clave, clave))

    DIR_HERRAMIENTAS.mkdir(parents=True, exist_ok=True)
    archivo = (DIR_HERRAMIENTAS / f"{clave}.py").resolve()
    if not archivo.is_relative_to(DIR_HERRAMIENTAS.resolve()):
        raise ValueError("Ruta de herramienta fuera de directorio permitido.")
    archivo.write_text(codigo.rstrip() + "\n", encoding="utf-8")

    firma = _extraer_firma(codigo, clave)
    desc = str(descripcion or "Herramienta procedural 3D de Matick").strip()[:240]
    ahora = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    catalogo = [x for x in _leer_catalogo() if x.get("nombre") != clave]
    entrada = {"nombre": clave, "descripcion": desc, "firma": firma, "creada_en": ahora}
    catalogo.insert(0, entrada)
    CATALOGO_HERRAMIENTAS.write_text(json.dumps(catalogo[:120], ensure_ascii=False, indent=2), encoding="utf-8")
    return entrada


# ----------------------------------------------------------------------------- Utilidades de color/vectores
_COLORES = {
    "rojo": "#D0342C", "azul": "#2F6FDE", "verde": "#3E9B4F", "amarillo": "#F5C93A",
    "naranja": "#F08A24", "morado": "#7A4BC2", "negro": "#17181C", "blanco": "#F4F4F2",
    "gris": "#8A8F98", "gris_oscuro": "#2E323B", "plata": "#C9CED6", "plateado": "#C9CED6",
    "aluminio": "#BFC6CF", "acero": "#6A717D", "hierro": "#42464D", "cromo": "#E5E9F0",
    "oro": "#E0B03C", "dorado": "#E0B03C", "cobre": "#C86F44", "bronce": "#9E7843",
    "goma": "#18191D", "hule": "#18191D", "cafe": "#7A5230", "rojo_italika": "#C81D25",
}


def _hex_a_rgb_lin(hexa: str) -> tuple[float, float, float]:
    t = str(hexa or "#B8C0CC").strip()
    t = _COLORES.get(t.lower(), t)
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", t):
        if re.fullmatch(r"#[0-9A-Fa-f]{3}", t):
            t = "#" + "".join(c * 2 for c in t[1:])
        elif re.fullmatch(r"[0-9A-Fa-f]{6}", t):
            t = "#" + t
        else:
            t = "#B8C0CC"
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return tuple(_lin(int(t[i:i + 2], 16) / 255.0) for i in (1, 3, 5))


def _vec3(v: Any, defecto: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        return (f, f, f)
    # 2026-11-24: también mathutils.Vector y cualquier secuencia (antes un Vector caía en (0,0,0) en silencio).
    if not isinstance(v, (str, bytes, dict)) and hasattr(v, "__len__") and hasattr(v, "__getitem__"):
        try:
            if len(v) >= 2:
                x = float(v[0])
                y = float(v[1])
                z = float(v[2]) if len(v) >= 3 else float(defecto[2])
                return (x, y, z)
        except (TypeError, ValueError):
            pass
    return defecto


def _vec2(v: Any, defecto: tuple[float, float] = (1.0, 1.0)) -> tuple[float, float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        return (f, f)
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        return (float(v[0]), float(v[1]))
    return defecto


_PRESETS_MAT: dict[str, dict[str, float]] = {
    "aluminio": {"m": 0.96, "r": 0.28},
    "aluminio_fundido": {"m": 0.88, "r": 0.44},
    "acero": {"m": 0.98, "r": 0.24},
    "metal": {"m": 0.95, "r": 0.28},
    "hierro": {"m": 0.90, "r": 0.52},
    "cromo": {"m": 1.00, "r": 0.06},
    "oro": {"m": 1.00, "r": 0.18},
    "cobre": {"m": 1.00, "r": 0.22},
    "bronce": {"m": 0.96, "r": 0.28},
    "pintura": {"m": 0.15, "r": 0.24, "coat": 0.65},
    "plastico": {"m": 0.0, "r": 0.34, "coat": 0.2},
    "goma": {"m": 0.0, "r": 0.88},
    "mate": {"m": 0.0, "r": 0.82},
    "ceramica": {"m": 0.0, "r": 0.12, "coat": 0.75},
    "vidrio": {"m": 0.0, "r": 0.04, "trans": 0.95, "ior": 1.48},
    "agua": {"m": 0.0, "r": 0.03, "trans": 0.95, "ior": 1.33},
    "madera": {"m": 0.0, "r": 0.58},
    "piedra": {"m": 0.0, "r": 0.88},
    "tela": {"m": 0.0, "r": 0.94, "sheen": 0.55},
    "peluche": {"m": 0.0, "r": 0.78, "sheen": 0.92, "sss": 0.12, "bump": 0.18},
    "afelpado": {"m": 0.0, "r": 0.78, "sheen": 0.92, "sss": 0.12, "bump": 0.18},
    "tela_peluda": {"m": 0.0, "r": 0.78, "sheen": 0.92, "sss": 0.12, "bump": 0.18},
    "cuero": {"m": 0.0, "r": 0.44, "coat": 0.18, "bump": 0.08},
    "cabello": {"m": 0.0, "r": 0.36, "coat": 0.25, "sheen": 0.35},
    "pelo": {"m": 0.0, "r": 0.36, "coat": 0.25, "sheen": 0.35},
    "piel": {"m": 0.0, "r": 0.50, "sss": 0.22},
    "piel_suave": {"m": 0.0, "r": 0.48, "sss": 0.22},
    "pelaje": {"m": 0.0, "r": 0.46, "sheen": 0.14, "coat": 0.04, "sss": 0.04},
    "hoja": {"m": 0.0, "r": 0.54, "sss": 0.08},
    "emisivo": {"m": 0.0, "r": 0.4, "emis": 3.5},
    "neon": {"m": 0.0, "r": 0.3, "emis": 10.0},
}


def normalizar_script_bpy(codigo: str) -> tuple[str, list[str]]:
    """Corrige errores típicos de modelos pequeños en scripts de Matick3DKit antes de ejecutarlos.

    Ejemplo real: pasar ``rot=(0, math.radians(90), 0)`` creyendo que ``kit`` usa radianes como ``bpy``
    cuando ``kit`` recibe grados (lo que dejaba piezas giradas 1.57° en vez de 90°).
    """
    if not isinstance(codigo, str) or "radians" not in codigo:
        return codigo, []
    notas: list[str] = []
    patron_rot = re.compile(r"(\brot\s*=\s*[\(\[])((?:[^()\[\]\n]|(?:math\.)?radians\s*\([^()\n]*\))+)([\)\]])")

    def _reemplazar_rot(m: re.Match[str]) -> str:
        interior = m.group(2)
        limpio = re.sub(r"\b(?:math\.)?radians\s*\(\s*([^()]+?)\s*\)", r"(\1)", interior)
        if limpio != interior and not notas:
            notas.append("convertí math.radians(...) a grados en rot= (kit ya usa grados)")
        return m.group(1) + limpio + m.group(3)

    nuevo = patron_rot.sub(_reemplazar_rot, codigo)
    return nuevo, notas


# ----------------------------------------------------------------------------- Constructor Matick3DKit (para Blender)
class Matick3DKit:
    """API de ingeniería y modelado procedural dentro de Blender 5.3.0."""

    def __init__(self) -> None:
        import bpy
        self._bpy = bpy
        self.objetos: list[Any] = []
        self._por_nombre: dict[str, Any] = {}
        self._mats: dict[str, Any] = {}
        self.herramientas_nuevas: list[dict[str, Any]] = []
        self._herr_fns: dict[str, Callable[..., Any]] = {}
        # 2026-11-24: objetos borrados por unir()/booleana() → objeto que los reemplaza (evita
        # «ReferenceError: StructRNA of type Object has been removed» si el script los vuelve a usar).
        self._reemplazos: dict[int, Any] = {}
        self.avisos: list[str] = []
        self.es_figura = False        # True si se usó humanoide(): cámara casi de frente
        self.es_cuadrupedo = False    # True si se usó cuadrupedo(): cámara telefoto 3/4 de cine
        self.es_arquitectura = False  # True si se usó casa(): cámara gran angular ArchViz 36 mm
        self.es_edificio = False      # True si se usó casa_completa(): vistas normal, render y BIM
        col = bpy.data.collections.get("Modelo_Matick")
        if col is None:
            col = bpy.data.collections.new("Modelo_Matick")
            bpy.context.scene.collection.children.link(col)
        self.coleccion = col

    def registrar(self, ob: Any) -> Any:
        if ob is None:
            return None
        if ob not in list(self.coleccion.objects):
            try:
                self.coleccion.objects.link(ob)
            except RuntimeError:
                pass
        for col in list(ob.users_collection):
            if col is not self.coleccion:
                try:
                    col.objects.unlink(ob)
                except RuntimeError:
                    pass
        if ob not in self.objetos:
            self.objetos.append(ob)
        try:
            self._por_nombre[ob.name] = ob
            self._por_nombre[ob.name.casefold()] = ob
        except Exception:  # noqa: BLE001
            pass
        return ob

    def _resolver_obj(self, ob_o_nombre: Any) -> Any:
        if ob_o_nombre is None:
            return None
        # IMPORTANTE (Blender 5.3): leer cualquier atributo de un objeto ya borrado puede REVENTAR Blender
        # (EXCEPTION_ACCESS_VIOLATION), no siempre lanza ReferenceError. Por eso las referencias borradas se
        # reconocen por su id() en self._reemplazos SIN tocarlas.
        if isinstance(ob_o_nombre, str):
            clave = ob_o_nombre.strip()
            vivo = self._bpy.data.objects.get(clave)
            if vivo is not None:
                return vivo
            ob = self._por_nombre.get(clave) or self._por_nombre.get(clave.casefold())
            if ob is None:
                return None
            if id(ob) in self._reemplazos:
                return self._reemplazos[id(ob)][1]
            return ob
        if id(ob_o_nombre) in self._reemplazos:
            nuevo = self._reemplazos[id(ob_o_nombre)][1]
            if nuevo is None:
                self.avisos.append("se usó un objeto que ya había sido borrado; se omitió esa operación")
            return nuevo
        return ob_o_nombre

    def _quitar(self, ob: Any, reemplazo: Any = None) -> None:
        """Borra un objeto del kit recordando qué lo reemplaza (para referencias que el script siga guardando).
        Se guarda también la referencia muerta para que su id() no se recicle."""
        if id(ob) in self._reemplazos:
            return
        nombre = ob.name
        self._reemplazos[id(ob)] = (ob, reemplazo)
        if reemplazo is not None:
            self._por_nombre[nombre] = reemplazo
            self._por_nombre[nombre.casefold()] = reemplazo
        else:
            self._por_nombre.pop(nombre, None)
            self._por_nombre.pop(nombre.casefold(), None)
        if ob in self.objetos:
            self.objetos.remove(ob)
        self._bpy.data.objects.remove(ob, do_unlink=True)

    def crear_herramienta(self, nombre: str, descripcion: str, codigo: str | Callable[..., Any]) -> Callable[..., Any]:
        """Registra una nueva herramienta 3D reutilizable; si es código str válido por AST, se guarda al finalizar."""
        clave = re.sub(r"[^a-z0-9_]+", "_", str(nombre or "").strip().lower()).strip("_")
        if not _NOMBRE_HERR.match(clave):
            raise ValueError("Nombre de herramienta inválido: %r" % (nombre,))
        if callable(codigo):
            self._herr_fns[clave] = codigo
            return codigo
        if not isinstance(codigo, str):
            raise TypeError("El código de herramienta debe ser texto Python o función.")
        validar_script_bpy(codigo)
        arbol = ast.parse(codigo)
        if not any(isinstance(n, ast.FunctionDef) and n.name == clave for n in arbol.body):
            raise ValueError("El código de la herramienta debe definir 'def %s(kit, ...):'." % clave)
        ns = self._namespace_herramienta()
        exec(compile(arbol, f"<herramienta:{clave}>", "exec"), ns, ns)  # noqa: S102 - código validado por AST
        fn = ns.get(clave)
        if not callable(fn):
            raise ValueError("No se encontró la función '%s' tras compilar la herramienta." % clave)
        self._herr_fns[clave] = fn
        self.herramientas_nuevas = [h for h in self.herramientas_nuevas if h["nombre"] != clave]
        self.herramientas_nuevas.append({
            "nombre": clave,
            "descripcion": str(descripcion or "Herramienta procedural 3D").strip()[:240],
            "codigo": codigo,
        })
        return fn

    def herramienta(self, _nombre_herramienta: str, /, *args, **kwargs) -> Any:
        """Invoca una herramienta guardada en ``_herramientas_3d`` o recién creada en este script."""
        clave = re.sub(r"[^a-z0-9_]+", "_", str(_nombre_herramienta or "").strip().lower()).strip("_")
        fn = self._herr_fns.get(clave)
        if fn is None:
            archivo = (DIR_HERRAMIENTAS / f"{clave}.py").resolve()
            if not archivo.is_relative_to(DIR_HERRAMIENTAS.resolve()) or not archivo.is_file():
                raise FileNotFoundError("No existe la herramienta 3D '%s'." % clave)
            codigo = archivo.read_text(encoding="utf-8")
            validar_script_bpy(codigo)
            ns = self._namespace_herramienta()
            exec(compile(codigo, str(archivo), "exec"), ns, ns)  # noqa: S102 - archivo propio validado por AST
            fn = ns.get(clave)
            if not callable(fn):
                raise ValueError("La herramienta '%s' no expone la función '%s'." % (clave, clave))
            self._herr_fns[clave] = fn
        return fn(self, *args, **kwargs)

    def _namespace_herramienta(self) -> dict[str, Any]:
        import bmesh
        import bpy
        import colorsys
        import numpy as np

        mu = mathutils_tolerante()
        return {
            "__builtins__": builtins_seguros(),
            "bpy": bpy, "bmesh": bmesh, "mathutils": mu,
            "Vector": mu.Vector, "Matrix": mu.Matrix, "Euler": mu.Euler,
            "math": math, "random": random, "colorsys": colorsys, "np": np, "kit": self,
        }

    # ------------------------------------------------------------------ Materiales PBR
    def mat(self, nombre: str, color: str = "#BFC6CF", tipo: str = "metal",
            metal: float | None = None, rugosidad: float | None = None,
            emisivo: float = 0.0, emision: float | None = None,
            barniz: float | None = None, transmision: float | None = None,
            alpha: float = 1.0, sheen: float | None = None,
            subsurface: float | None = None, bump: float | None = None):
        bpy = self._bpy
        clave = str(nombre or f"{tipo}_{color}")
        if clave in self._mats:
            return self._mats[clave]
        tipo_norm = str(tipo or "metal").strip().lower()
        p = _PRESETS_MAT.get(tipo_norm, _PRESETS_MAT["metal"])
        mat = bpy.data.materials.new(clave[:60])
        if getattr(mat, "node_tree", None) is None:
            mat.use_nodes = True
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            sal = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
            nt.links.new(bsdf.outputs[0], sal.inputs[0])

        rgb = _hex_a_rgb_lin(color)
        rgba = rgb + (max(0.0, min(1.0, float(alpha))),)
        mat.diffuse_color = rgba
        m_val = float(p.get("m", 0.0) if metal is None else metal)
        r_val = float(p.get("r", 0.35) if rugosidad is None else rugosidad)
        t_val = float(p.get("trans", 0.0) if transmision is None else transmision)
        c_val = float(p.get("coat", 0.0) if barniz is None else barniz)
        e_in = float(emision) if (emision is not None and float(emision) > 0) else float(emisivo)
        e_val = float(e_in if e_in > 0 else p.get("emis", 0.0))
        sh_val = float(p.get("sheen", 0.0) if sheen is None else sheen)
        sss_val = float(p.get("sss", 0.0) if subsurface is None else subsurface)
        bump_val = float(p.get("bump", 0.0) if bump is None else bump)

        def _set(inp_names: list[str], val: Any) -> None:
            for n in inp_names:
                s = bsdf.inputs.get(n)
                if s is not None:
                    try:
                        s.default_value = val
                        return
                    except Exception:  # noqa: BLE001
                        pass

        _set(["Base Color"], rgba)
        _set(["Metallic"], max(0.0, min(1.0, m_val)))
        _set(["Roughness"], max(0.02, min(1.0, r_val)))
        _set(["Alpha"], max(0.0, min(1.0, float(alpha))))
        if t_val > 0.0:
            _set(["Transmission Weight", "Transmission"], max(0.0, min(1.0, t_val)))
            _set(["IOR"], float(p.get("ior", 1.48)))
        if c_val > 0.0:
            _set(["Coat Weight", "Clearcoat"], max(0.0, min(1.0, c_val)))
        if sh_val > 0.0:
            _set(["Sheen Weight", "Sheen"], max(0.0, min(1.0, sh_val)))
            _set(["Sheen Tint"], rgba)
        if sss_val > 0.0:
            _set(["Subsurface Weight", "Subsurface"], max(0.0, min(1.0, sss_val)))
        if e_val > 0.0:
            _set(["Emission Color", "Emission"], rgba)
            _set(["Emission Strength"], e_val)

        # Micro-textura procedural solo en normal/rugosidad (conserva Base Color limpio en GLB)
        tipo_low = tipo_norm
        if tipo_low in ("aluminio_fundido", "hierro", "madera", "piedra", "pelaje", "peluche", "afelpado", "tela_peluda", "cuero") or bump_val > 0.0:
            try:
                coord = nt.nodes.new("ShaderNodeTexCoord")
                noise = nt.nodes.new("ShaderNodeTexNoise")
                bump_n = nt.nodes.new("ShaderNodeBump")
                if tipo_low in ("peluche", "afelpado", "tela_peluda"):
                    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
                    noise.inputs["Scale"].default_value = 140.0
                    noise.inputs["Detail"].default_value = 8.0
                    noise.inputs["Roughness"].default_value = 0.72
                    bump_n.inputs["Strength"].default_value = bump_val or 0.18
                    bump_n.inputs["Distance"].default_value = 0.003
                elif tipo_low == "cuero":
                    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
                    noise.inputs["Scale"].default_value = 90.0
                    noise.inputs["Detail"].default_value = 6.0
                    bump_n.inputs["Strength"].default_value = bump_val or 0.08
                    bump_n.inputs["Distance"].default_value = 0.002
                elif tipo_low == "pelaje":
                    mapa = nt.nodes.new("ShaderNodeMapping")
                    mapa.inputs["Scale"].default_value = (14.0, 2.4, 11.0)
                    nt.links.new(coord.outputs["Object"], mapa.inputs["Vector"])
                    nt.links.new(mapa.outputs["Vector"], noise.inputs["Vector"])
                    noise.inputs["Scale"].default_value = 72.0
                    noise.inputs["Detail"].default_value = 8.0
                    noise.inputs["Roughness"].default_value = 0.65
                    bump_n.inputs["Strength"].default_value = 0.065
                    bump_n.inputs["Distance"].default_value = 0.0018
                else:
                    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
                    noise.inputs["Scale"].default_value = 85.0 if "fundido" in tipo_low or tipo_low == "hierro" else 18.0
                    noise.inputs["Detail"].default_value = 6.0
                    bump_n.inputs["Strength"].default_value = bump_val or (0.05 if "fundido" in tipo_low else 0.1)
                    bump_n.inputs["Distance"].default_value = 0.002
                nt.links.new(noise.outputs["Fac"], bump_n.inputs["Height"])
                nt.links.new(bump_n.outputs["Normal"], bsdf.inputs["Normal"])
            except Exception:  # noqa: BLE001
                pass

        self._mats[clave] = mat
        return mat

    def _resolver_mat(self, mat: Any):
        if mat is None:
            return self.mat("default_metal", "#BFC6CF", "metal")
        if isinstance(mat, str):
            s = mat.strip()
            if s in self._mats:
                return self._mats[s]
            if s.lower() in _PRESETS_MAT:
                return self.mat(f"preset_{s.lower()}", "#BFC6CF", s.lower())
            return self.mat(f"color_{s}", s, "pintura" if s.startswith("#") else "metal")
        return mat

    # ------------------------------------------------------------------ Helpers de malla
    def _desde_bm(self, nombre: str, bm, pos=(0, 0, 0), rot=(0, 0, 0),
                  mat=None, centro: bool = False, suave: bool = True, bisel: float = 0.0):
        import bmesh
        import bpy
        from mathutils import Vector

        if not bm.verts:
            bm.free()
            raise ValueError("La malla '%s' no generó vértices." % nombre)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        if not centro:
            min_z = min(v.co.z for v in bm.verts)
            cx = (min(v.co.x for v in bm.verts) + max(v.co.x for v in bm.verts)) * 0.5
            cy = (min(v.co.y for v in bm.verts) + max(v.co.y for v in bm.verts)) * 0.5
            if abs(min_z) > 1e-7 or abs(cx) > 1e-7 or abs(cy) > 1e-7:
                bmesh.ops.translate(bm, verts=bm.verts[:], vec=Vector((-cx, -cy, -min_z)))
        else:
            cx = (min(v.co.x for v in bm.verts) + max(v.co.x for v in bm.verts)) * 0.5
            cy = (min(v.co.y for v in bm.verts) + max(v.co.y for v in bm.verts)) * 0.5
            cz = (min(v.co.z for v in bm.verts) + max(v.co.z for v in bm.verts)) * 0.5
            if abs(cx) > 1e-7 or abs(cy) > 1e-7 or abs(cz) > 1e-7:
                bmesh.ops.translate(bm, verts=bm.verts[:], vec=Vector((-cx, -cy, -cz)))

        me = bpy.data.meshes.new(str(nombre)[:60])
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(str(nombre)[:60], me)
        self.registrar(ob)
        ob.location = _vec3(pos)
        rx, ry, rz = _vec3(rot)
        ob.rotation_euler = (math.radians(rx), math.radians(ry), math.radians(rz))
        ob.data.materials.append(self._resolver_mat(mat))
        if bisel and bisel > 1e-5:
            self.biselar(ob, ancho=float(bisel), segmentos=2)
        if suave:
            self.suavizar(ob, 42)
        return ob

    def _ubicar(self, ob, pos=(0, 0, 0), rot=(0, 0, 0), mat=None, suave: bool = True, bisel: float = 0.0):
        self.registrar(ob)
        ob.location = _vec3(pos)
        rx, ry, rz = _vec3(rot)
        ob.rotation_euler = (math.radians(rx), math.radians(ry), math.radians(rz))
        if mat is not None and hasattr(ob.data, "materials"):
            ob.data.materials.clear()
            ob.data.materials.append(self._resolver_mat(mat))
        if bisel and bisel > 1e-5:
            self.biselar(ob, ancho=float(bisel), segmentos=2)
        if suave and ob.type == "MESH":
            self.suavizar(ob, 42)
        return ob

    def suavizar(self, ob, angulo: float = 42.0):
        ob = self._resolver_obj(ob)
        if ob is None or getattr(ob, "type", "") != "MESH":
            return ob
        me = ob.data
        if len(me.polygons) > 0:
            me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
            try:
                me.set_sharp_from_angle(angle=math.radians(float(angulo)))
            except Exception:  # noqa: BLE001
                pass
        return ob

    def biselar(self, ob, ancho: float = 0.002, segmentos: int = 2):
        ob = self._resolver_obj(ob)
        if ob is None or getattr(ob, "type", "") != "MESH":
            return ob
        mod = ob.modifiers.new("Bisel", "BEVEL")
        mod.width = max(1e-5, float(ancho))
        mod.segments = max(1, min(6, int(segmentos)))
        mod.limit_method = "ANGLE"
        mod.angle_limit = math.radians(32)
        return ob

    def subdividir(self, ob, niveles: int = 2, tipo: str = "CATMULL_CLARK"):
        """Agrega o ajusta Subdivision Surface (hasta nivel 6 / 2,000,000 polígonos bajo demanda) con guarda de RAM."""
        ob = self._resolver_obj(ob)
        if ob is None or getattr(ob, "type", "") != "MESH":
            return ob
        lv = max(1, min(6, int(niveles)))
        base_polys = max(1, len(getattr(ob.data, "polygons", []) or []))
        while lv > 1 and (base_polys * (4 ** lv)) > int(MAX_POLIGONOS_SOPORTADOS * 1.05):
            lv -= 1
        mod = next((m for m in ob.modifiers if m.type == "SUBSURF"), None)
        if mod is None:
            mod = ob.modifiers.new("Subsurf", "SUBSURF")
        mod.subdivision_type = "SIMPLE" if str(tipo or "").strip().upper() == "SIMPLE" else "CATMULL_CLARK"
        mod.levels = lv
        mod.render_levels = lv
        self.suavizar(ob, 65)
        return ob

    # ------------------------------------------------------------------ Primitivas exactas
    def caja(self, nombre: str, tam=(1.0, 1.0, 1.0), pos=(0, 0, 0), rot=(0, 0, 0),
             mat=None, bisel: float = 0.0, centro: bool = False):
        import bmesh
        from mathutils import Matrix
        tx, ty, tz = [max(1e-5, float(v)) for v in _vec3(tam, (1, 1, 1))]
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(tx, ty, tz), verts=bm.verts[:])
        if not centro:
            bmesh.ops.translate(bm, vec=(0, 0, tz * 0.5), verts=bm.verts[:])
        bmesh.ops.transform(bm, matrix=Matrix.Identity(4), verts=bm.verts[:])
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True, bisel=bisel)

    def cilindro(self, nombre: str, radio: float = 0.5, alto: float = 1.0,
                 pos=(0, 0, 0), rot=(0, 0, 0), mat=None, lados: int = 48,
                 radio_top: float | None = None, hueco: float = 0.0,
                 bisel: float = 0.0, centro: bool = False):
        import bmesh
        r1 = max(1e-5, float(radio))
        r2 = r1 if radio_top is None else max(0.0, float(radio_top))
        h = max(1e-5, float(alto))
        seg = max(6, min(512, int(lados)))
        bm = bmesh.new()
        ri = max(0.0, float(hueco))
        if ri > 1e-5 and ri < min(r1, max(r2, r1)) * 0.99:
            r2_eff = max(ri + 1e-5, r2)
            b_out = [bm.verts.new((r1 * math.cos(2 * math.pi * i / seg), r1 * math.sin(2 * math.pi * i / seg), 0.0)) for i in range(seg)]
            b_in = [bm.verts.new((ri * math.cos(2 * math.pi * i / seg), ri * math.sin(2 * math.pi * i / seg), 0.0)) for i in range(seg)]
            t_out = [bm.verts.new((r2_eff * math.cos(2 * math.pi * i / seg), r2_eff * math.sin(2 * math.pi * i / seg), h)) for i in range(seg)]
            t_in = [bm.verts.new((ri * math.cos(2 * math.pi * i / seg), ri * math.sin(2 * math.pi * i / seg), h)) for i in range(seg)]
            for i in range(seg):
                j = (i + 1) % seg
                bm.faces.new((b_out[i], b_out[j], t_out[j], t_out[i]))
                bm.faces.new((t_in[i], t_in[j], b_in[j], b_in[i]))
                bm.faces.new((t_out[i], t_out[j], t_in[j], t_in[i]))
                bm.faces.new((b_in[i], b_in[j], b_out[j], b_out[i]))
        else:
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r1, radius2=r2, depth=h)
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True, bisel=bisel)

    def esfera(self, nombre: str, radio: float = 0.5, pos=(0, 0, 0), rot=(0, 0, 0),
               escala=(1.0, 1.0, 1.0), mat=None, seg: int = 36,
               ruido: float = 0.0, semilla: int = 7, centro: bool = True):
        import bmesh
        r = max(1e-5, float(radio))
        s = max(8, min(512, int(seg)))
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=s, v_segments=max(6, s // 2), radius=r)
        ex, ey, ez = _vec3(escala, (1.0, 1.0, 1.0))
        if abs(ex - 1.0) > 1e-5 or abs(ey - 1.0) > 1e-5 or abs(ez - 1.0) > 1e-5:
            bmesh.ops.scale(bm, vec=(ex, ey, ez), verts=bm.verts[:])
        if ruido and ruido > 0:
            rnd = random.Random(int(semilla))
            for v in bm.verts:
                v.co *= 1.0 + rnd.uniform(-float(ruido), float(ruido))
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True)

    def capsula(self, nombre: str, radio: float = 0.05, alto: float = 0.3,
                pos=(0, 0, 0), rot=(0, 0, 0), mat=None, seg: int = 32, centro: bool = False):
        import bmesh
        r = max(1e-5, float(radio))
        h = max(2.0 * r, float(alto))
        s = max(8, min(256, int(seg)))
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=s, v_segments=max(8, s // 2), radius=r)
        extra = max(0.0, h - 2.0 * r)
        for v in bm.verts:
            if v.co.z > 1e-6:
                v.co.z += extra
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True)

    def toro(self, nombre: str, radio_mayor: float = 0.3, radio_menor: float = 0.06,
             pos=(0, 0, 0), rot=(0, 0, 0), mat=None, seg_mayor: int = 48,
             seg_menor: int = 20, centro: bool = True):
        import bmesh
        R = max(1e-4, float(radio_mayor))
        r = max(1e-5, float(radio_menor))
        n1, n2 = max(12, min(512, int(seg_mayor))), max(8, min(256, int(seg_menor)))
        bm = bmesh.new()
        anillos = [
            [bm.verts.new(((R + r * math.cos(2 * math.pi * j / n2)) * math.cos(2 * math.pi * i / n1),
                           (R + r * math.cos(2 * math.pi * j / n2)) * math.sin(2 * math.pi * i / n1),
                           r * math.sin(2 * math.pi * j / n2))) for j in range(n2)]
            for i in range(n1)
        ]
        for i in range(n1):
            for j in range(n2):
                bm.faces.new((anillos[i][j], anillos[(i + 1) % n1][j], anillos[(i + 1) % n1][(j + 1) % n2], anillos[i][(j + 1) % n2]))
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True)

    def torno(self, nombre: str, perfil_rz: list[tuple[float, float]],
              pos=(0, 0, 0), rot=(0, 0, 0), mat=None, lados: int = 48, centro: bool = False):
        """Revolución 360° en torno a Z de un perfil [[radio, z], ...] en metros reales."""
        import bmesh
        pts = [(max(0.0, float(p[0])), float(p[1])) for p in (perfil_rz or []) if len(p) >= 2]
        if len(pts) < 2:
            raise ValueError("torno('%s') necesita al menos 2 puntos [radio, z]." % nombre)
        bm = bmesh.new()
        verts = [bm.verts.new((r, 0.0, z)) for r, z in pts]
        edges = [bm.edges.new((verts[i], verts[i + 1])) for i in range(len(verts) - 1)]
        bmesh.ops.spin(bm, geom=verts + edges, cent=(0, 0, 0), axis=(0, 0, 1),
                       angle=2 * math.pi, steps=max(8, min(512, int(lados))), use_duplicate=False)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5)
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True)

    def extruir(self, nombre: str, puntos_xy: list[tuple[float, float]], alto: float = 0.05,
                pos=(0, 0, 0), rot=(0, 0, 0), mat=None, bisel: float = 0.0, centro: bool = False):
        """Extruye un contorno XY en metros reales a lo largo de Z."""
        import bmesh
        pts = [(float(p[0]), float(p[1])) for p in (puntos_xy or []) if len(p) >= 2]
        if len(pts) < 3:
            raise ValueError("extruir('%s') requiere al menos 3 puntos XY." % nombre)
        h = max(1e-5, float(alto))
        bm = bmesh.new()
        verts = [bm.verts.new((x, y, 0.0)) for x, y in pts]
        cara = bm.faces.new(verts)
        res = bmesh.ops.extrude_face_region(bm, geom=[cara])
        bmesh.ops.translate(bm, verts=[g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)], vec=(0, 0, h))
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=True, bisel=bisel)

    def tubo_curvo(self, nombre: str, puntos_3d: list[tuple[float, float, float]],
                   radio: float = 0.015, mat=None, grosor: float = 0.0,
                   resolucion: int = 16, suave: bool = True, cerrar: bool = False,
                   convertir_malla: bool = True, radio_fin: float | None = None):
        """Crea un tubo/cola/cuerno/manguera 3D continuo siguiendo puntos [x, y, z], con ahusamiento opcional."""
        import bpy
        pts = [_vec3(p) for p in (puntos_3d or []) if len(p) >= 2]
        if len(pts) < 2:
            raise ValueError("tubo_curvo('%s') necesita al menos 2 puntos 3D." % nombre)
        r0 = max(1e-4, float(radio))
        r1 = r0 if radio_fin is None else max(1e-5, float(radio_fin))
        cu = bpy.data.curves.new(str(nombre)[:56] + "_curva", "CURVE")
        cu.dimensions = "3D"
        cu.bevel_depth = r0
        cu.bevel_resolution = max(2, min(48, int(resolucion) // 2))
        cu.use_fill_caps = True
        cu.resolution_u = max(4, min(128, int(resolucion)))
        n_pts = len(pts)
        if suave and n_pts >= 3:
            sp = cu.splines.new("BEZIER")
            sp.bezier_points.add(n_pts - 1)
            for idx_p, (bp, pt) in enumerate(zip(sp.bezier_points, pts)):
                bp.co = pt
                bp.handle_left_type = bp.handle_right_type = "AUTO"
                t_p = idx_p / max(1, n_pts - 1)
                bp.radius = (1.0 - t_p) + t_p * (r1 / r0)
        else:
            sp = cu.splines.new("POLY")
            sp.points.add(n_pts - 1)
            for idx_p, (p_item, pt) in enumerate(zip(sp.points, pts)):
                p_item.co = (pt[0], pt[1], pt[2], 1.0)
                t_p = idx_p / max(1, n_pts - 1)
                p_item.radius = (1.0 - t_p) + t_p * (r1 / r0)
        sp.use_cyclic_u = bool(cerrar)
        ob = bpy.data.objects.new(str(nombre)[:60], cu)
        self.registrar(ob)
        if convertir_malla:
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
            self._quitar(ob, reemplazo=None)
            bpy.data.curves.remove(cu)
            malla_ob = bpy.data.objects.new(str(nombre)[:60], me)
            self._reemplazos[id(ob)] = (ob, malla_ob)
            self.registrar(malla_ob)
            malla_ob.data.materials.append(self._resolver_mat(mat))
            if grosor and grosor > 1e-5:
                mod = malla_ob.modifiers.new("Grosor", "SOLIDIFY")
                mod.thickness = float(grosor)
            self.suavizar(malla_ob, 45)
            return malla_ob
        cu.materials.append(self._resolver_mat(mat))
        return ob

    def loft(self, nombre: str, secciones_3d: list[list[tuple[float, float, float]]],
             mat=None, cerrar_extremos: bool = True, suave: bool = True,
             pos=(0, 0, 0), rot=(0, 0, 0), centro: bool = True):
        """Une N secciones/anillos 3D con el mismo número de puntos en una malla orgánica o carenado suave."""
        import bmesh
        if not isinstance(secciones_3d, list) or len(secciones_3d) < 2:
            raise ValueError("loft('%s') requiere al menos 2 secciones." % nombre)
        n_pts = len(secciones_3d[0])
        if n_pts < 3 or any(len(sec) != n_pts for sec in secciones_3d):
            raise ValueError("Todas las secciones de loft('%s') deben tener el mismo número de puntos (>=3)." % nombre)
        bm = bmesh.new()
        anillos = [[bm.verts.new(_vec3(p)) for p in sec] for sec in secciones_3d]
        for s in range(len(anillos) - 1):
            a0, a1 = anillos[s], anillos[s + 1]
            for i in range(n_pts):
                j = (i + 1) % n_pts
                bm.faces.new((a0[i], a0[j], a1[j], a1[i]))
        if cerrar_extremos:
            bm.faces.new(list(reversed(anillos[0])))
            bm.faces.new(anillos[-1])
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=suave)

    # ------------------------------------------------------------------ Constructores de Ingeniería
    def aletas(self, nombre: str, perfil_o_tam, cantidad: int = 10, paso_z: float = 0.011,
               grosor: float = 0.0025, pos=(0, 0, 0), rot=(0, 0, 0),
               mat=None, bisel: float = 0.0005, hueco_radio: float = 0.0):
        """Genera una pila de aletas de enfriamiento (rectangulares, poligonales o circulares) en una sola malla."""
        import bmesh
        n = max(1, min(60, int(cantidad)))
        g = max(0.0005, float(grosor))
        dz = float(paso_z)
        bm = bmesh.new()

        if isinstance(perfil_o_tam, (int, float)):
            r = max(0.005, float(perfil_o_tam))
            pts = [(r * math.cos(2 * math.pi * k / 32), r * math.sin(2 * math.pi * k / 32)) for k in range(32)]
        elif isinstance(perfil_o_tam, (list, tuple)) and len(perfil_o_tam) == 2 and isinstance(perfil_o_tam[0], (int, float)):
            hx, hy = max(0.004, float(perfil_o_tam[0])) * 0.5, max(0.004, float(perfil_o_tam[1])) * 0.5
            chamfer = min(hx, hy) * 0.16
            pts = [
                (-hx + chamfer, -hy), (hx - chamfer, -hy),
                (hx, -hy + chamfer), (hx, hy - chamfer),
                (hx - chamfer, hy), (-hx + chamfer, hy),
                (-hx, hy - chamfer), (-hx, -hy + chamfer),
            ]
        elif isinstance(perfil_o_tam, (list, tuple)) and len(perfil_o_tam) >= 3:
            pts = [(float(p[0]), float(p[1])) for p in perfil_o_tam]
        else:
            raise ValueError("perfil_o_tam inválido en aletas().")

        ri = max(0.0, float(hueco_radio))
        for k in range(n):
            z0 = k * dz
            if ri > 1e-4:
                seg = len(pts)
                b_out = [bm.verts.new((x, y, z0)) for x, y in pts]
                t_out = [bm.verts.new((x, y, z0 + g)) for x, y in pts]
                b_in = []
                t_in = []
                for x, y in pts:
                    ang = math.atan2(y, x)
                    xi, yi = ri * math.cos(ang), ri * math.sin(ang)
                    b_in.append(bm.verts.new((xi, yi, z0)))
                    t_in.append(bm.verts.new((xi, yi, z0 + g)))
                for i in range(seg):
                    j = (i + 1) % seg
                    bm.faces.new((b_out[i], b_out[j], t_out[j], t_out[i]))
                    bm.faces.new((t_in[i], t_in[j], b_in[j], b_in[i]))
                    bm.faces.new((t_out[i], t_out[j], t_in[j], t_in[i]))
                    bm.faces.new((b_in[i], b_in[j], b_out[j], b_out[i]))
            else:
                verts = [bm.verts.new((x, y, z0)) for x, y in pts]
                cara = bm.faces.new(verts)
                res = bmesh.ops.extrude_face_region(bm, geom=[cara])
                bmesh.ops.translate(bm, verts=[v for v in res["geom"] if isinstance(v, bmesh.types.BMVert)], vec=(0, 0, g))

        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=False, suave=True, bisel=bisel)

    def engranaje(self, nombre: str, radio: float = 0.05, dientes: int = 16, grosor: float = 0.012,
                  pos=(0, 0, 0), rot=(0, 0, 0), mat=None, agujero: float = 0.012):
        """Crea un piñón/engrane real con dientes trapezoidales y barreno central."""
        import bmesh
        R = max(0.008, float(radio))
        z = max(6, min(72, int(dientes)))
        h = max(0.002, float(grosor))
        altura_diente = min(R * 0.28, (2 * math.pi * R / z) * 0.55)
        r_raiz = max(0.003, R - altura_diente * 0.55)
        r_punta = R + altura_diente * 0.45
        ri = max(0.0, min(r_raiz * 0.8, float(agujero)))

        pts = []
        paso = 2 * math.pi / z
        for i in range(z):
            a0 = i * paso
            pts.append((r_raiz * math.cos(a0), r_raiz * math.sin(a0)))
            pts.append((r_raiz * math.cos(a0 + paso * 0.24), r_raiz * math.sin(a0 + paso * 0.24)))
            pts.append((r_punta * math.cos(a0 + paso * 0.34), r_punta * math.sin(a0 + paso * 0.34)))
            pts.append((r_punta * math.cos(a0 + paso * 0.62), r_punta * math.sin(a0 + paso * 0.62)))
            pts.append((r_raiz * math.cos(a0 + paso * 0.72), r_raiz * math.sin(a0 + paso * 0.72)))

        bm = bmesh.new()
        if ri > 1e-4:
            n_p = len(pts)
            b_out = [bm.verts.new((x, y, 0.0)) for x, y in pts]
            t_out = [bm.verts.new((x, y, h)) for x, y in pts]
            b_in = []
            t_in = []
            for x, y in pts:
                ang = math.atan2(y, x)
                b_in.append(bm.verts.new((ri * math.cos(ang), ri * math.sin(ang), 0.0)))
                t_in.append(bm.verts.new((ri * math.cos(ang), ri * math.sin(ang), h)))
            for i in range(n_p):
                j = (i + 1) % n_p
                bm.faces.new((b_out[i], b_out[j], t_out[j], t_out[i]))
                bm.faces.new((t_in[i], t_in[j], b_in[j], b_in[i]))
                bm.faces.new((t_out[i], t_out[j], t_in[j], t_in[i]))
                bm.faces.new((b_in[i], b_in[j], b_out[j], b_out[i]))
        else:
            cara = bm.faces.new([bm.verts.new((x, y, 0.0)) for x, y in pts])
            res = bmesh.ops.extrude_face_region(bm, geom=[cara])
            bmesh.ops.translate(bm, verts=[v for v in res["geom"] if isinstance(v, bmesh.types.BMVert)], vec=(0, 0, h))
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=False, suave=True, bisel=min(h, altura_diente) * 0.08)

    def resorte(self, nombre: str, radio: float = 0.02, radio_alambre: float = 0.0035,
                vueltas: int = 8, alto: float = 0.1, pos=(0, 0, 0), rot=(0, 0, 0), mat=None):
        """Crea un resorte helicoidal 3D real en malla."""
        R = max(0.004, float(radio))
        r = max(0.0005, float(radio_alambre))
        v = max(2, min(30, int(vueltas)))
        h = max(0.01, float(alto))
        pasos = v * 16
        pts = [
            (R * math.cos(2 * math.pi * v * i / pasos),
             R * math.sin(2 * math.pi * v * i / pasos),
             h * i / pasos)
            for i in range(pasos + 1)
        ]
        ob = self.tubo_curvo(nombre, pts, radio=r, mat=mat, resolucion=10, suave=False, convertir_malla=True)
        return self._ubicar(ob, pos=pos, rot=rot, mat=mat, suave=True)

    def tornillo(self, nombre: str, radio_cabeza: float = 0.006, alto_cabeza: float = 0.004,
                 radio_vasto: float = 0.003, largo: float = 0.014, pos=(0, 0, 0),
                 rot=(0, 0, 0), mat=None, tipo: str = "hex"):
        """Crea un perno/tornillo hexagonal o socket con arandela integrada."""
        import bmesh
        rk = max(0.001, float(radio_cabeza))
        hk = max(0.001, float(alto_cabeza))
        rv = max(0.0008, float(radio_vasto))
        lv = max(0.0, float(largo))
        bm = bmesh.new()
        lados = 6 if tipo == "hex" else 18
        if lv > 1e-4:
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=rv, radius2=rv, depth=lv)
            bmesh.ops.translate(bm, verts=bm.verts[:], vec=(0, 0, -lv * 0.5))
        res = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=lados, radius1=rk, radius2=rk, depth=hk)
        bmesh.ops.translate(bm, verts=res["verts"], vec=(0, 0, hk * 0.5))
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat or "cromo", centro=False, suave=False, bisel=hk * 0.12)

    def texto_3d(self, nombre: str, texto: str, alto: float = 0.03, grosor: float = 0.003,
                 pos=(0, 0, 0), rot=(0, 0, 0), mat=None):
        """Crea texto 3D extruido convertido a malla limpia (exportable en GLB)."""
        import bmesh
        import bpy
        from mathutils import Matrix
        cu = bpy.data.curves.new(str(nombre)[:50] + "_txt", "FONT")
        cu.body = str(texto or nombre)[:60]
        cu.align_x = "CENTER"
        cu.align_y = "CENTER"
        cu.extrude = max(0.001, float(grosor) * 0.5)
        cu.bevel_depth = min(0.002, float(grosor) * 0.12)
        for ruta in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
            try:
                if Path(ruta).is_file():
                    cu.font = bpy.data.fonts.load(ruta, check_existing=True)
                    break
            except Exception:  # noqa: BLE001
                continue
        tmp = bpy.data.objects.new(nombre + "_tmp", cu)
        bpy.context.scene.collection.objects.link(tmp)
        bpy.context.view_layer.update()
        me = bpy.data.meshes.new_from_object(tmp.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        bpy.data.objects.remove(tmp, do_unlink=True)
        bpy.data.curves.remove(cu)
        bm = bmesh.new()
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
        if not bm.verts:
            bm.free()
            return self.caja(nombre, (0.04, 0.005, 0.02), pos=pos, rot=rot, mat=mat)
        bmesh.ops.rotate(bm, verts=bm.verts[:], cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
        zs = [v.co.z for v in bm.verts]
        cur_h = max(1e-5, max(zs) - min(zs))
        escala = max(0.002, float(alto)) / cur_h
        bmesh.ops.scale(bm, vec=(escala, escala, escala), verts=bm.verts[:])
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=True, suave=True)

    def malla(self, nombre: str, vertices: list[tuple[float, float, float]],
              caras: list[tuple[int, ...]], pos=(0, 0, 0), rot=(0, 0, 0),
              mat=None, suave: bool = True, centro: bool = False):
        """Construye cualquier geometría matemática personalizada desde vértices y caras."""
        import bmesh
        if not vertices or not caras:
            raise ValueError("malla('%s') requiere vértices y caras." % nombre)
        bm = bmesh.new()
        vs = [bm.verts.new(_vec3(v)) for v in vertices]
        bm.verts.ensure_lookup_table()
        for f in caras:
            if len(f) >= 3:
                try:
                    bm.faces.new([vs[int(i)] for i in f])
                except ValueError:
                    continue
        return self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=suave)

    def conectar(self, nombre: str, p1, p2, radio: float = 0.01, tam_seccion=None, mat=None, bisel: float = 0.0):
        """Une dos puntos 3D exactos (p1 -> p2) con cilindro o viga rectangular centrada y orientada."""
        from mathutils import Vector
        v1 = Vector(_vec3(p1))
        v2 = Vector(_vec3(p2))
        vec = v2 - v1
        largo = max(1e-4, vec.length)
        mid = (v1 + v2) * 0.5
        if isinstance(tam_seccion, (list, tuple)) and len(tam_seccion) >= 2:
            ob = self.caja(nombre, tam=(float(tam_seccion[0]), float(tam_seccion[1]), largo), pos=tuple(mid), mat=mat, bisel=bisel, centro=True)
        else:
            ob = self.cilindro(nombre, radio=float(radio), alto=largo, pos=tuple(mid), mat=mat, bisel=bisel, centro=True)
        if vec.length > 1e-6:
            ob.rotation_euler = vec.to_track_quat("Z", "Y").to_euler()
        return ob

    # ------------------------------------------------------------------ Figuras humanoides (2026-11-24)
    def humanoide(self, nombre: str = "figura", altura: float = 0.30, complexion: float = 1.0,
                  pose: str = "de_pie", armadura: str = "ligera", casco: str = "cerrado",
                  color_cuerpo: str = "#2E3440", color_armadura: str = "#5B7DB1", color_detalle: str = "#E8A33D",
                  color_visor: str = "#4FC3F7", color_piel: str = "#E0AC8C", arma: str = "ninguna",
                  color_arma: str = "#3B3F46", base: bool = True, color_base: str = "#4A5568",
                  pos=(0, 0, 0)) -> dict[str, Any]:
        """Figura humanoide completa con proporciones heroicas (8 cabezas), mirando a −Y (hacia la cámara).

        pose: de_pie | guardia | apuntando · armadura: ninguna | ligera | pesada · casco: ninguno | abierto | cerrado
        arma: ninguna | rifle | pistola | espada | escudo. Cada parte queda como objeto aparte con su nombre
        («<nombre>_casco», «<nombre>_peto», …) para cambiar colores o agregar detalles después.
        Devuelve {"partes": [...], "puntos": {...}, "u": alto_de_cabeza} con las coordenadas de hombros, manos, etc.
        """
        from mathutils import Vector
        H = max(0.05, float(altura))
        u = H / 8.0                                    # alto de una cabeza
        cx = max(0.6, min(1.6, float(complexion)))
        pose = str(pose or "de_pie").strip().lower().replace(" ", "_")
        arm = str(armadura or "ligera").strip().lower()
        k = {"ninguna": 0.0, "ligera": 1.0, "pesada": 1.25}.get(arm, 1.0)
        ox, oy, oz = _vec3(pos)
        n = str(nombre or "figura").strip()[:30] or "figura"
        partes: list[str] = []

        m_cuerpo = self.mat(n + "_m_cuerpo", color_cuerpo, "goma", rugosidad=0.6)
        m_arm = self.mat(n + "_m_armadura", color_armadura, "pintura", metal=0.35, rugosidad=0.38)
        m_det = self.mat(n + "_m_detalle", color_detalle, "pintura", metal=0.5, rugosidad=0.3)
        m_visor = self.mat(n + "_m_visor", color_visor, "vidrio", metal=0.7, rugosidad=0.05, transmision=0.0)
        m_piel = self.mat(n + "_m_piel", color_piel, "piel")
        m_arma = self.mat(n + "_m_arma", color_arma, "acero", rugosidad=0.4)

        def P(x, y, z):
            return (ox + x, oy + y, oz + z)

        def pieza(ob):
            if ob is not None:
                partes.append(ob.name)
            return ob

        def hueso(nom, a, b, r, mat):
            pieza(self.conectar(f"{n}_{nom}", a, b, radio=r, mat=mat))
            pieza(self.esfera(f"{n}_{nom}_art", radio=r, pos=b, mat=mat, seg=24))

        z0 = 0.0
        if base:
            alto_b = 0.22 * u
            pieza(self.cilindro(f"{n}_base", radio=1.7 * u * cx, alto=alto_b, pos=P(0, 0, 0), mat=self.mat(n + "_m_base", color_base, "plastico"),
                                lados=64, bisel=0.03 * u))
            z0 = alto_b
        # Alturas (en cabezas desde el piso de la figura)
        z_tob, z_rod, z_cad, z_cin, z_pec, z_hom, z_cue, z_cab = (z0 + f * u for f in (0.45, 2.15, 3.95, 4.6, 5.7, 6.4, 6.8, 7.3))
        abierta = pose in ("guardia", "apuntando")

        # ---- piernas y pies
        for s in (-1, 1):
            lado = "izq" if s < 0 else "der"
            cad = P(s * 0.45 * u * cx, 0, z_cad)
            rod = P(s * (0.58 if abierta else 0.5) * u * cx, -0.12 * u, z_rod)
            tob = P(s * (0.72 if abierta else 0.52) * u * cx, 0.02 * u, z_tob)
            pieza(self.esfera(f"{n}_cadera_{lado}", radio=0.4 * u * cx, pos=cad, mat=m_cuerpo, seg=24))
            hueso(f"muslo_{lado}", cad, rod, 0.38 * u * cx, m_cuerpo)
            hueso(f"pierna_{lado}", rod, tob, 0.3 * u * cx, m_cuerpo)
            pie_tam = (0.62 * u * cx * (1 + 0.15 * k), 1.2 * u, 0.5 * u * (1 + 0.25 * k))
            pieza(self.caja(f"{n}_bota_{lado}" if k else f"{n}_pie_{lado}", tam=pie_tam, pos=(tob[0], tob[1] - 0.3 * u, z0),
                            mat=m_arm if k else m_cuerpo, bisel=0.06 * u))
            if k:
                pieza(self.conectar(f"{n}_espinillera_{lado}", Vector(rod) + Vector((0, -0.05 * u, -0.25 * u)),
                                    Vector(tob) + Vector((0, -0.04 * u, 0.35 * u)), radio=0.36 * u * cx * k, mat=m_arm, bisel=0.02 * u))
                pieza(self.esfera(f"{n}_rodillera_{lado}", radio=0.3 * u * k, pos=(rod[0], rod[1] - 0.24 * u, rod[2]),
                                  escala=(1.0, 0.75, 1.1), mat=m_det if arm == "pesada" else m_arm, seg=24))
                pieza(self.conectar(f"{n}_muslera_{lado}", Vector(cad) + Vector((0, -0.03 * u, -0.35 * u)),
                                    Vector(rod) + Vector((0, -0.03 * u, 0.4 * u)), radio=0.43 * u * cx * k, mat=m_arm, bisel=0.02 * u))

        # ---- torso
        pieza(self.esfera(f"{n}_pelvis", radio=0.7 * u, pos=P(0, 0, z_cad + 0.1 * u), escala=(1.15 * cx, 0.8, 0.75), mat=m_cuerpo))
        pieza(self.esfera(f"{n}_abdomen", radio=0.72 * u, pos=P(0, 0, z_cin + 0.3 * u), escala=(1.0 * cx, 0.75, 1.0), mat=m_cuerpo))
        pieza(self.esfera(f"{n}_pecho", radio=0.92 * u, pos=P(0, 0, z_pec), escala=(1.22 * cx, 0.82, 0.95), mat=m_cuerpo))
        pieza(self.conectar(f"{n}_cuello", P(0, 0, z_hom - 0.1 * u), P(0, 0, z_cue + 0.15 * u), radio=0.22 * u * cx, mat=m_cuerpo))
        if k:
            # Peto y espaldar redondeados (esferas escaladas un poco más grandes que el pecho, adelantadas/atrasadas)
            pieza(self.esfera(f"{n}_peto", radio=0.95 * u, pos=P(0, -0.2 * u, z_pec + 0.05 * u),
                              escala=(1.2 * cx * (0.92 + 0.08 * k), 0.62 * k, 0.9), mat=m_arm, seg=48))
            pieza(self.esfera(f"{n}_espaldar", radio=0.95 * u, pos=P(0, 0.16 * u, z_pec + 0.02 * u),
                              escala=(1.18 * cx * (0.92 + 0.08 * k), 0.62 * k, 0.88), mat=m_arm, seg=40))
            pieza(self.caja(f"{n}_cuello_armadura", tam=(0.9 * u * cx, 0.75 * u, 0.22 * u), pos=P(0, 0, z_hom - 0.05 * u),
                            mat=m_arm, bisel=0.08 * u))
            pieza(self.caja(f"{n}_abdominal", tam=(1.0 * u * cx, 0.3 * u * k, 0.62 * u), pos=P(0, -0.5 * u, z_cin - 0.05 * u),
                            mat=m_det if arm == "pesada" else m_arm, bisel=0.08 * u))
            pieza(self.toro(f"{n}_cinturon", radio_mayor=0.74 * u * cx, radio_menor=0.11 * u, pos=P(0, 0, z_cin - 0.1 * u), mat=m_det))
            pieza(self.caja(f"{n}_faldon", tam=(0.75 * u * cx, 0.18 * u, 0.65 * u), pos=P(0, -0.62 * u, z_cad - 0.45 * u),
                            mat=m_arm, bisel=0.05 * u))

        # ---- brazos según la pose (s=+1: lado derecho de la imagen = mano que dispara)
        manos: dict[str, tuple] = {}
        for s in (-1, 1):
            lado = "izq" if s < 0 else "der"
            hom = P(s * 1.0 * u * cx, 0, z_hom - 0.1 * u)
            if pose == "apuntando":
                codo = P(s * (1.05 if s > 0 else 0.85) * u * cx, (0.25 if s > 0 else -0.55) * u, z_hom - 1.15 * u)
                mun = P((0.38 if s > 0 else -0.12) * u, (-0.95 if s > 0 else -1.95) * u, z_hom - 0.95 * u)
            elif pose == "guardia":
                codo = P(s * 1.15 * u * cx, -0.25 * u, z_hom - 1.4 * u)
                mun = P(s * 0.55 * u * cx, -1.1 * u, z_hom - 1.05 * u)
            else:
                codo = P(s * 1.2 * u * cx, 0.05 * u, z_hom - 1.5 * u)
                mun = P(s * 1.28 * u * cx, -0.08 * u, z_hom - 2.95 * u)
            pieza(self.esfera(f"{n}_hombro_{lado}", radio=0.3 * u * cx, pos=hom, mat=m_cuerpo, seg=24))
            hueso(f"brazo_{lado}", hom, codo, 0.21 * u * cx, m_cuerpo)
            hueso(f"antebrazo_{lado}", codo, mun, 0.18 * u * cx, m_cuerpo)
            pieza(self.esfera(f"{n}_mano_{lado}", radio=0.21 * u * cx, pos=mun, escala=(0.9, 1.1, 1.0), mat=m_arm if k else m_piel, seg=20))
            manos[lado] = mun
            if k:
                pieza(self.esfera(f"{n}_hombrera_{lado}", radio=0.5 * u * k, pos=(hom[0] + s * 0.12 * u, hom[1], hom[2] + 0.18 * u),
                                  escala=(1.2, 1.15, 0.72), mat=m_arm, seg=32))
                pieza(self.conectar(f"{n}_guantelete_{lado}", Vector(codo) + (Vector(mun) - Vector(codo)) * 0.25,
                                    Vector(mun) - (Vector(mun) - Vector(codo)) * 0.08, radio=0.24 * u * cx * k, mat=m_arm, bisel=0.02 * u))

        # ---- cabeza y casco
        cab = P(0, -0.04 * u, z_cab)
        if casco == "cerrado":
            pieza(self.esfera(f"{n}_casco", radio=0.6 * u, pos=cab, escala=(0.92, 1.0, 1.0), mat=m_arm, seg=48))
            # El visor sobresale del frente del casco (antes quedaba escondido adentro).
            pieza(self.esfera(f"{n}_visor", radio=0.44 * u, pos=(cab[0], cab[1] - 0.5 * u, cab[2] + 0.02 * u),
                              escala=(1.02, 0.4, 0.46), mat=m_visor, seg=40))
            pieza(self.caja(f"{n}_mentonera", tam=(0.55 * u, 0.35 * u, 0.3 * u), pos=(cab[0], cab[1] - 0.38 * u, cab[2] - 0.45 * u),
                            mat=m_arm, bisel=0.08 * u, centro=True))
            pieza(self.caja(f"{n}_cresta", tam=(0.12 * u, 0.9 * u, 0.12 * u), pos=(cab[0], cab[1] + 0.05 * u, cab[2] + 0.55 * u),
                            mat=m_det, bisel=0.03 * u))
        else:
            pieza(self.esfera(f"{n}_cabeza", radio=0.5 * u, pos=cab, escala=(0.9, 1.0, 1.08), mat=m_piel, seg=48))
            for s in (-1, 1):
                pieza(self.esfera(f"{n}_ojo_{'izq' if s < 0 else 'der'}", radio=0.06 * u, pos=(cab[0] + s * 0.17 * u, cab[1] - 0.47 * u, cab[2] + 0.05 * u),
                                  mat=self.mat(n + "_m_ojo", "#1A1A2E", "plastico", rugosidad=0.1), seg=16))
            if casco == "abierto":
                pieza(self.esfera(f"{n}_casco", radio=0.6 * u, pos=(cab[0], cab[1] + 0.12 * u, cab[2] + 0.08 * u),
                                  escala=(1.0, 0.95, 0.95), mat=m_arm, seg=40))

        # ---- arma
        a = str(arma or "ninguna").strip().lower()
        der, izq = manos.get("der"), manos.get("izq")
        if a == "rifle" and der:
            z_r = der[2] + 0.12 * u
            x_r = der[0] - 0.1 * u
            pieza(self.caja(f"{n}_rifle_cuerpo", tam=(0.26 * u, 1.9 * u, 0.42 * u), pos=(x_r, der[1] - 0.55 * u, z_r), mat=m_arma, bisel=0.03 * u, centro=True))
            pieza(self.caja(f"{n}_rifle_culata", tam=(0.22 * u, 0.75 * u, 0.36 * u), pos=(x_r, der[1] + 0.7 * u, z_r - 0.05 * u), mat=m_arma, bisel=0.03 * u, centro=True))
            pieza(self.cilindro(f"{n}_rifle_canon", radio=0.07 * u, alto=0.9 * u, pos=(x_r, der[1] - 1.9 * u, z_r + 0.05 * u),
                                rot=(90, 0, 0), mat=m_arma, centro=True, lados=24))
            pieza(self.caja(f"{n}_rifle_cargador", tam=(0.16 * u, 0.25 * u, 0.45 * u), pos=(x_r, der[1] - 0.2 * u, z_r - 0.38 * u), mat=m_det, bisel=0.02 * u, centro=True))
            pieza(self.caja(f"{n}_rifle_mira", tam=(0.14 * u, 0.4 * u, 0.12 * u), pos=(x_r, der[1] - 0.6 * u, z_r + 0.27 * u), mat=m_det, bisel=0.02 * u, centro=True))
        elif a == "pistola" and der:
            pieza(self.caja(f"{n}_pistola", tam=(0.16 * u, 0.6 * u, 0.22 * u), pos=(der[0], der[1] - 0.3 * u, der[2] + 0.1 * u), mat=m_arma, bisel=0.02 * u, centro=True))
        elif a == "espada" and der:
            pieza(self.caja(f"{n}_espada_hoja", tam=(0.08 * u, 0.22 * u, 2.6 * u), pos=(der[0], der[1], der[2] + 0.1 * u), mat=self.mat(n + "_m_hoja", "#D8DEE9", "cromo"), bisel=0.01 * u))
            pieza(self.caja(f"{n}_espada_guarda", tam=(0.5 * u, 0.15 * u, 0.1 * u), pos=(der[0], der[1], der[2] + 0.05 * u), mat=m_det, bisel=0.02 * u, centro=True))
        elif a == "escudo" and izq:
            pieza(self.cilindro(f"{n}_escudo", radio=0.85 * u, alto=0.12 * u, pos=(izq[0] - 0.1 * u, izq[1] - 0.15 * u, izq[2]), rot=(90, 0, 0), mat=m_arm, centro=True, bisel=0.03 * u))
            pieza(self.esfera(f"{n}_escudo_centro", radio=0.2 * u, pos=(izq[0] - 0.1 * u, izq[1] - 0.25 * u, izq[2]), escala=(1, 0.5, 1), mat=m_det))

        self.es_figura = True
        puntos = {"cabeza": cab, "mano_der": manos.get("der"), "mano_izq": manos.get("izq"),
                  "pecho": P(0, -0.7 * u, z_pec), "cintura": P(0, 0, z_cin), "piso": P(0, 0, z0)}
        return {"partes": partes, "puntos": puntos, "u": u, "altura_total": z_cab + 0.6 * u}

    # ------------------------------------------------------------------ Anatomía orgánica y cuadrúpedos (2026-11-24)
    def _tubo_anatomico(self, nombre: str, estaciones: list[tuple], mat=None,
                        seg: int = 24, subdividir: int = 2):
        """Esculpe una malla orgánica quad-limpia en coordenadas del mundo a lo largo de una espina 3D.

        Cada estación es ``(pos_xyz, rx, ru_arriba, ru_abajo)`` (o ``(pos_xyz, rx, rz)``).
        Usa transporte paralelo (marco de Bishop) sin torsiones bruscas y cierra ambos polos con triángulos suaves
        para que Subdivision Surface Catmull-Clark produzca musculatura continua sin costuras ni pellizcos.
        """
        import bmesh
        import bpy
        from mathutils import Vector

        if len(estaciones) < 2:
            raise ValueError("_tubo_anatomico('%s') requiere al menos 2 estaciones." % nombre)
        n_s = max(8, min(48, int(seg)))
        pts: list[Vector] = []
        radios: list[tuple[float, float, float]] = []
        for est in estaciones:
            pts.append(Vector(_vec3(est[0])))
            rx = max(1e-4, float(est[1]))
            ru_p = max(1e-4, float(est[2])) if len(est) >= 3 else rx
            ru_n = max(1e-4, float(est[3])) if len(est) >= 4 else ru_p
            radios.append((rx, ru_p, ru_n))

        tangentes: list[Vector] = []
        for i in range(len(pts)):
            if i == 0:
                d = pts[1] - pts[0]
            elif i == len(pts) - 1:
                d = pts[-1] - pts[-2]
            else:
                d = pts[i + 1] - pts[i - 1]
            tangentes.append(d.normalized() if d.length > 1e-7 else Vector((0.0, 1.0, 0.0)))

        t0 = tangentes[0]
        ref_up = Vector((0.0, 0.0, 1.0)) if abs(t0.z) < 0.92 else Vector((0.0, -1.0, 0.0))
        r_vec = t0.cross(ref_up)
        if r_vec.length < 1e-6:
            r_vec = Vector((1.0, 0.0, 0.0))
        r_vec.normalize()
        u_vec = r_vec.cross(t0).normalized()
        marcos: list[tuple[Vector, Vector, Vector]] = [(t0, r_vec, u_vec)]
        for i in range(1, len(pts)):
            ti = tangentes[i]
            t_prev, r_prev, _u_prev = marcos[-1]
            eje_rot = t_prev.cross(ti)
            if eje_rot.length > 1e-6:
                ang = math.acos(max(-1.0, min(1.0, t_prev.dot(ti))))
                from mathutils import Matrix
                rot_m = Matrix.Rotation(ang, 3, eje_rot.normalized())
                ri = (rot_m @ r_prev).normalized()
            else:
                ri = r_prev.copy()
            # Evitar alabeo lateral si la espina permanece en el plano sagital YZ
            if abs(ti.x) < 0.25 and abs(ti.z) < 0.88:
                horiz = Vector((ri.x, ri.y, 0.0))
                if horiz.length > 0.2:
                    ri = ri.lerp(horiz.normalized(), 0.55).normalized()
            ri = (ri - ti * ri.dot(ti))
            ri = ri.normalized() if ri.length > 1e-6 else r_prev
            ui = ri.cross(ti).normalized()
            marcos.append((ti, ri, ui))

        bm = bmesh.new()
        anillos = []
        for c, (_ti, ri, ui), (rx, ru_p, ru_n) in zip(pts, marcos, radios):
            anillo = []
            for k in range(n_s):
                a = 2.0 * math.pi * k / n_s
                ca, sa = math.cos(a), math.sin(a)
                ru = ru_p if sa >= 0.0 else ru_n
                # Ligera plenitud anatómica superior/lateral (evita tubos cilíndricos rígidos)
                factor_x = 1.0 + 0.06 * sa
                v_pos = c + ri * (rx * factor_x * ca) + ui * (ru * sa)
                anillo.append(bm.verts.new(v_pos))
            anillos.append(anillo)

        for i in range(len(anillos) - 1):
            a0, a1 = anillos[i], anillos[i + 1]
            for k in range(n_s):
                kn = (k + 1) % n_s
                bm.faces.new((a0[k], a0[kn], a1[kn], a1[k]))

        # Polos suaves sin N-gons
        r_ini = min(radios[0]) * 0.45
        r_fin = min(radios[-1]) * 0.45
        v_polo_ini = bm.verts.new(pts[0] - marcos[0][0] * r_ini)
        v_polo_fin = bm.verts.new(pts[-1] + marcos[-1][0] * r_fin)
        for k in range(n_s):
            kn = (k + 1) % n_s
            bm.faces.new((v_polo_ini, anillos[0][kn], anillos[0][k]))
            bm.faces.new((anillos[-1][k], anillos[-1][kn], v_polo_fin))

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        me = bpy.data.meshes.new(str(nombre)[:60])
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(str(nombre)[:60], me)
        self.registrar(ob)
        ob.data.materials.append(self._resolver_mat(mat))
        if subdividir and subdividir > 0:
            self.subdividir(ob, niveles=int(subdividir))
        else:
            self.suavizar(ob, 60)
        return ob

    def cuadrupedo(self, nombre: str = "pantera", especie: str = "pantera", largo: float = 1.25,
                   pose: str = "acechando", boca: str = "auto", complexion: float = 1.0,
                   color_pelaje: str = "#0B0D12", color_ojos: str = "#F5A623",
                   color_nariz: str = "#181316", patron: str = "ninguno",
                   color_patron: str = "#06070A", escenario: str = "roca",
                   color_escenario: str = "#262B33", pos=(0, 0, 0)) -> dict[str, Any]:
        """Construye un cuadrúpedo salvaje/doméstico con anatomía muscular subdividida real (mirando a −Y).

        Soporta felinos (pantera, jaguar, leopardo, tigre, leon, puma, gato), cánidos (lobo, perro, zorro),
        osos y équidos/cérvidos (caballo, venado, toro).
        pose: acechando | caminando | rugiendo | alerta | sentado
        escenario: roca (peñasco cinematográfico bajo las zarpas) | base | ninguno
        """
        import bmesh
        import bpy
        from mathutils import Matrix, Vector

        esp = str(especie or "pantera").strip().lower()
        familia = "felino"
        if esp in ("lobo", "perro", "zorro", "coyote", "chacal"):
            familia = "canido"
        elif esp in ("oso", "pardo", "polar", "grizzly"):
            familia = "oso"
        elif esp in ("caballo", "yegua", "potro", "unicornio", "venado", "ciervo", "reno", "toro", "bisonte"):
            familia = "equido"

        L = max(0.20, float(largo))
        cx = max(0.72, min(1.45, float(complexion)))
        if esp in ("jaguar", "tigre", "leon"):
            cx *= 1.10
        elif esp in ("guepardo", "chita", "gato", "zorro", "venado"):
            cx *= 0.86
        elif familia == "oso":
            cx *= 1.32

        pose_k = str(pose or "acechando").strip().lower().replace(" ", "_")
        if pose_k not in ("acechando", "caminando", "rugiendo", "alerta", "sentado"):
            pose_k = "acechando"
        boca_k = str(boca or "auto").strip().lower()
        if boca_k == "auto":
            boca_k = "rugiendo" if pose_k == "rugiendo" else ("entreabierta" if pose_k == "acechando" else "cerrada")

        ox, oy, oz = _vec3(pos)
        n = re.sub(r"[^a-zA-Z0-9_]+", "_", str(nombre or esp).strip())[:28] or "animal"
        partes: list[str] = []

        # Negro obsidiana real (#0B0D12): oscuro de verdad pero con matiz para reflejar músculos bajo contraluz
        col_p = str(color_pelaje or "#0B0D12").strip()
        if col_p.upper() in ("#000000", "#050505", "#14161D", "#17181C"):
            col_p = "#0B0D12"
        m_pelo = self.mat(f"{n}_m_pelaje", col_p, "pelaje", rugosidad=0.46)
        m_patron = self.mat(f"{n}_m_patron", color_patron or "#06070A", "pelaje", rugosidad=0.55)
        m_nariz = self.mat(f"{n}_m_nariz", color_nariz or "#181316", "piel", rugosidad=0.24)
        m_ojo = self.mat(f"{n}_m_ojo", color_ojos or "#F5A623", "vidrio", metal=0.05, rugosidad=0.03,
                         emisivo=2.3, transmision=0.0)
        m_pupila = self.mat(f"{n}_m_pupila", "#030305", "ceramica", rugosidad=0.04)
        m_parpado = self.mat(f"{n}_m_parpado", "#07080B", "piel", rugosidad=0.22)
        m_colmillo = self.mat(f"{n}_m_colmillo", "#F2ECE1", "ceramica", rugosidad=0.16)
        m_lengua = self.mat(f"{n}_m_lengua", "#8E2F3E", "piel", rugosidad=0.34)
        m_encia = self.mat(f"{n}_m_encia", "#2E1219", "piel", rugosidad=0.38)
        m_garra = self.mat(f"{n}_m_garra", "#1C1B20", "ceramica", rugosidad=0.24)
        m_oreja_int = self.mat(f"{n}_m_oreja_int", "#1F171C", "pelaje", rugosidad=0.68)

        def reg(ob):
            if ob is not None:
                partes.append(ob.name)
            return ob

        # ---- Escenario / superficie de apoyo con altura exacta z_suelo(x, y)
        esc_modo = str(escenario or "roca").strip().lower()

        def z_suelo(px: float, py: float) -> float:
            if esc_modo == "roca":
                pendiente = -0.050 * (py / max(0.2, L)) * L
                domo = max(0.0, 1.0 - (px / (0.38 * L)) ** 2 - (py / (0.80 * L)) ** 2) * 0.025 * L
                return oz + 0.105 * L + pendiente + domo
            if esc_modo == "base":
                return oz + 0.035 * L
            return oz

        if esc_modo == "roca":
            m_roca = self.mat(f"{n}_m_roca", color_escenario or "#262B33", "piedra", rugosidad=0.90)
            m_roca2 = self.mat(f"{n}_m_roca_oscura", "#1C2027", "piedra", rugosidad=0.94)
            bm_r = bmesh.new()
            bmesh.ops.create_icosphere(bm_r, subdivisions=3, radius=1.0)
            rnd_r = random.Random(42)
            for v in bm_r.verts:
                vx, vy, vz = v.co.x, v.co.y, v.co.z
                px = vx * 0.40 * L
                py = vy * 0.80 * L
                ruido_lat = 1.0 + 0.09 * math.sin(vx * 4.7 + vy * 3.3) + rnd_r.uniform(-0.03, 0.03)
                px *= ruido_lat
                py *= ruido_lat
                if vz >= 0.0:
                    techo = z_suelo(px, py) - oz
                    pz = techo * (0.32 + 0.68 * (vz ** 0.58))
                else:
                    pz = vz * 0.02 * L
                v.co = Vector((ox + px, oy + py, max(oz, oz + pz)))
            bmesh.ops.recalc_face_normals(bm_r, faces=bm_r.faces[:])
            me_r = bpy.data.meshes.new(f"{n}_roca_principal")
            bm_r.to_mesh(me_r)
            bm_r.free()
            ob_r = bpy.data.objects.new(f"{n}_roca_principal", me_r)
            self.registrar(ob_r)
            ob_r.data.materials.append(m_roca)
            self.subdividir(ob_r, niveles=1)
            reg(ob_r)
            for idx_rs, (sx_r, sy_r, tam_r) in enumerate(((-0.30, -0.44, 0.11), (0.31, 0.36, 0.12), (-0.25, 0.50, 0.09))):
                r_sec = self.esfera(
                    f"{n}_roca_detalle_{idx_rs + 1}",
                    radio=tam_r * L,
                    pos=(ox + sx_r * L, oy + sy_r * L, oz + 0.018 * L),
                    escala=(1.35, 1.55, 0.48),
                    mat=m_roca2,
                    seg=20,
                    ruido=0.12,
                    semilla=19 + idx_rs,
                )
                self.subdividir(r_sec, niveles=1)
                reg(r_sec)
        elif esc_modo == "base":
            m_base = self.mat(f"{n}_m_base", color_escenario or "#232832", "piedra", rugosidad=0.78)
            reg(self.cilindro(f"{n}_base", radio=0.68 * L, alto=0.035 * L, pos=(ox, oy, oz),
                              mat=m_base, lados=64, bisel=0.006 * L))

        # ---- Alturas y espina dorsal según especie y pose
        h_base = {"felino": 0.53, "canido": 0.57, "oso": 0.55, "equido": 0.75}[familia] * L
        y_pecho = -0.34 * L
        y_grupa = 0.36 * L
        z_piso_frente = z_suelo(0.0, y_pecho)
        z_piso_atras = z_suelo(0.0, y_grupa)

        if pose_k == "acechando":
            z_cruz = z_piso_frente + h_base * 0.82
            z_grupa = z_piso_atras + h_base * 0.89
            cabeza_pitch = 7.0
            cabeza_yaw = -7.0
            y_cab = -0.55 * L
            z_cab = z_cruz + 0.04 * L
        elif pose_k == "rugiendo":
            z_cruz = z_piso_frente + h_base * 1.03
            z_grupa = z_piso_atras + h_base * 0.89
            cabeza_pitch = -9.0
            cabeza_yaw = -6.0
            y_cab = -0.52 * L
            z_cab = z_cruz + 0.14 * L
        elif pose_k == "sentado":
            z_cruz = z_piso_frente + h_base * 1.06
            z_grupa = z_piso_atras + h_base * 0.40
            cabeza_pitch = 2.0
            cabeza_yaw = 0.0
            y_cab = -0.44 * L
            z_cab = z_cruz + 0.19 * L
        else:
            z_cruz = z_piso_frente + h_base * 0.96
            z_grupa = z_piso_atras + h_base * 0.95
            cabeza_pitch = 3.0
            cabeza_yaw = -4.0 if pose_k == "caminando" else 0.0
            y_cab = -0.53 * L
            z_cab = z_cruz + 0.12 * L

        if familia == "equido":
            z_cab = z_cruz + 0.28 * L
            y_cab = -0.55 * L

        w_tor = 0.132 * L * cx
        x_cab = math.sin(math.radians(-cabeza_yaw)) * 0.04 * L
        estaciones_torso = [
            ((ox + x_cab * 0.92, oy + y_cab + 0.04 * L, z_cab + 0.005 * L), 0.068 * L * cx, 0.072 * L * cx, 0.064 * L * cx),
            ((ox + x_cab * 0.55, oy + y_cab + 0.11 * L, z_cab - 0.012 * L), 0.095 * L * cx, 0.104 * L * cx, 0.094 * L * cx),
            ((ox + x_cab * 0.22, oy + y_pecho - 0.08 * L, z_cruz + 0.012 * L), 0.116 * L * cx, 0.128 * L * cx, 0.122 * L * cx),
            ((ox, oy + y_pecho, z_cruz), w_tor * 1.04, 0.148 * L * cx, 0.150 * L * cx),
            ((ox, oy - 0.18 * L, z_cruz * 0.72 + z_grupa * 0.28 - 0.008 * L), w_tor * 1.06, 0.140 * L * cx, 0.152 * L * cx),
            ((ox, oy - 0.02 * L, z_cruz * 0.48 + z_grupa * 0.52 - 0.010 * L), w_tor * 0.95, 0.132 * L * cx, 0.130 * L * cx),
            ((ox, oy + 0.15 * L, z_cruz * 0.25 + z_grupa * 0.75),
             w_tor * (1.02 if familia == "oso" else 0.78),
             0.126 * L * cx,
             (0.135 if familia == "oso" else 0.090) * L * cx),
            ((ox, oy + 0.27 * L, z_grupa + 0.008 * L), w_tor * 1.00, 0.136 * L * cx, 0.124 * L * cx),
            ((ox, oy + y_grupa, z_grupa - 0.008 * L), w_tor * 0.96, 0.130 * L * cx, 0.118 * L * cx),
            ((ox, oy + y_grupa + 0.085 * L, z_grupa - 0.050 * L), 0.052 * L * cx, 0.056 * L * cx, 0.050 * L * cx),
        ]
        reg(self._tubo_anatomico(f"{n}_torso", estaciones_torso, mat=m_pelo, seg=28, subdividir=2))

        # Relieve escapular sutil integrado dentro del costado del lomo (sin sobresalir como bolas)
        for s_lado, nom_l in ((-1, "izq"), (1, "der")):
            elev_esc = 0.012 * L if (pose_k in ("acechando", "caminando") and s_lado > 0) else 0.0
            reg(self.esfera(
                f"{n}_escapula_{nom_l}",
                radio=0.092 * L * cx,
                pos=(ox + s_lado * 0.068 * L * cx, oy + y_pecho + 0.02 * L, z_cruz + 0.015 * L + elev_esc),
                rot=(10, s_lado * 18, 0),
                escala=(0.45, 1.32, 0.95),
                mat=m_pelo,
                seg=26,
            ))

        # Melena si es león
        if patron == "melena" or esp == "leon":
            m_mel = self.mat(f"{n}_m_melena", color_patron if patron == "melena" else "#5C3A1E", "pelaje", rugosidad=0.68)
            for idx_m, (ym, zm, rm, esc_m) in enumerate((
                (y_cab + 0.07 * L, z_cab + 0.01 * L, 0.175 * L * cx, (1.12, 1.05, 1.18)),
                (y_pecho - 0.06 * L, z_cruz + 0.01 * L, 0.185 * L * cx, (1.08, 1.18, 1.22)),
            )):
                reg(self.esfera(f"{n}_melena_{idx_m + 1}", radio=rm, pos=(ox, oy + ym, zm),
                                escala=esc_m, mat=m_mel, seg=28, ruido=0.08, semilla=31 + idx_m))

        # ---- Cabeza esculpida con proporción poderosa de gran felino/depredador
        cab_c = Vector((ox + x_cab, oy + y_cab, z_cab))
        rot_cab = (Matrix.Rotation(math.radians(cabeza_yaw), 3, "Z")
                   @ Matrix.Rotation(math.radians(-cabeza_pitch), 3, "X"))
        u_c = 0.130 * L * (0.94 + 0.06 * cx)

        def PC(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            v = cab_c + rot_cab @ Vector((lx * u_c, ly * u_c, lz * u_c))
            return (float(v.x), float(v.y), float(v.z))

        largo_hoc = 1.36 if familia in ("canido", "equido") else 1.0
        ancho_hoc = 0.80 if familia == "canido" else 1.0
        est_cabeza = [
            (PC(0, 0.82, 0.04), 0.66 * u_c, 0.66 * u_c, 0.58 * u_c),
            (PC(0, 0.28, 0.12), 0.94 * u_c, 0.84 * u_c, 0.72 * u_c),    # cráneo ancho
            (PC(0, -0.18, 0.08), 0.78 * u_c, 0.68 * u_c, 0.58 * u_c),
            (PC(0, -0.46, 0.03), 0.54 * u_c, 0.48 * u_c, 0.42 * u_c),   # cuenca pre-orbitaria despejada para los ojos
            (PC(0, -0.68 * largo_hoc, -0.02), 0.52 * u_c * ancho_hoc, 0.44 * u_c, 0.38 * u_c),
            (PC(0, -1.00 * largo_hoc, -0.09), 0.48 * u_c * ancho_hoc, 0.38 * u_c, 0.34 * u_c),
            (PC(0, -1.20 * largo_hoc, -0.12), 0.28 * u_c * ancho_hoc, 0.24 * u_c, 0.22 * u_c),
        ]
        reg(self._tubo_anatomico(f"{n}_cabeza", est_cabeza, mat=m_pelo, seg=28, subdividir=2))

        # Arcos cigomáticos integrados, ceño feroz en V (baja al entrecejo, sube hacia afuera) y belfos superiores
        for s_l, nom_l in ((-1, "izq"), (1, "der")):
            reg(self.esfera(
                f"{n}_pomulo_{nom_l}", radio=0.36 * u_c, pos=PC(s_l * 0.54, -0.08, -0.02),
                rot=(cabeza_pitch, 0, cabeza_yaw), escala=(0.56, 1.04, 0.60), mat=m_pelo, seg=22,
            ))
            reg(self.esfera(
                f"{n}_ceja_{nom_l}", radio=0.25 * u_c, pos=PC(s_l * 0.40, -0.46, 0.34),
                rot=(cabeza_pitch - 8, -s_l * 22, cabeza_yaw - s_l * 10),
                escala=(1.12, 1.18, 0.38), mat=m_pelo, seg=20,
            ))
            reg(self.esfera(
                f"{n}_belfo_{nom_l}", radio=0.25 * u_c * ancho_hoc,
                pos=PC(s_l * 0.25 * ancho_hoc, -0.96 * largo_hoc, -0.15),
                rot=(cabeza_pitch, 0, cabeza_yaw), escala=(0.86, 1.22, 0.58), mat=m_pelo, seg=20,
            ))

        # Trufa / nariz triangular húmeda
        reg(self.esfera(
            f"{n}_nariz", radio=0.18 * u_c,
            pos=PC(0, -1.22 * largo_hoc, -0.05),
            rot=(cabeza_pitch + 12, 0, cabeza_yaw),
            escala=(1.14, 0.68, 0.72), mat=m_nariz, seg=22,
        ))

        # Mandíbula inferior articulada
        apertura = {"cerrada": 3.0, "entreabierta": 16.5, "rugiendo": 29.0}.get(boca_k, 8.0)
        piv_m = cab_c + rot_cab @ Vector((0.0, -0.20 * u_c, -0.22 * u_c))
        rot_mand = rot_cab @ Matrix.Rotation(math.radians(apertura), 3, "X")

        def PM(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            v = piv_m + rot_mand @ Vector((lx * u_c, ly * u_c, lz * u_c))
            return (float(v.x), float(v.y), float(v.z))

        est_mand = [
            (PM(0, 0.06, 0.0), 0.46 * u_c, 0.21 * u_c, 0.24 * u_c),
            (PM(0, -0.44 * largo_hoc, -0.04), 0.36 * u_c * ancho_hoc, 0.18 * u_c, 0.22 * u_c),
            (PM(0, -0.84 * largo_hoc, -0.05), 0.27 * u_c * ancho_hoc, 0.15 * u_c, 0.18 * u_c),
            (PM(0, -0.98 * largo_hoc, -0.03), 0.17 * u_c * ancho_hoc, 0.13 * u_c, 0.14 * u_c),
        ]
        reg(self._tubo_anatomico(f"{n}_mandibula", est_mand, mat=m_pelo, seg=20, subdividir=2))

        if familia != "equido" and apertura >= 8.0:
            reg(self.esfera(
                f"{n}_lengua", radio=0.20 * u_c,
                pos=PM(0, -0.56 * largo_hoc, 0.07),
                rot=(cabeza_pitch - apertura * 0.7, 0, cabeza_yaw),
                escala=(0.70, 1.50, 0.30), mat=m_lengua, seg=20,
            ))
            reg(self.esfera(
                f"{n}_paladar", radio=0.22 * u_c,
                pos=PC(0, -0.80 * largo_hoc, -0.22),
                rot=(cabeza_pitch, 0, cabeza_yaw),
                escala=(0.80, 1.30, 0.22), mat=m_encia, seg=18,
            ))
            largo_col = 0.29 * u_c if apertura >= 20.0 else 0.23 * u_c
            for s_l, nom_l in ((-1, "izq"), (1, "der")):
                c_sup_0 = PC(s_l * 0.26 * ancho_hoc, -0.95 * largo_hoc, -0.17)
                c_sup_1 = PC(s_l * 0.25 * ancho_hoc, -1.00 * largo_hoc, -0.17 - largo_col / u_c * 0.55)
                c_sup_2 = PC(s_l * 0.23 * ancho_hoc, -0.98 * largo_hoc, -0.17 - largo_col / u_c)
                reg(self.tubo_curvo(f"{n}_colmillo_sup_{nom_l}", [c_sup_0, c_sup_1, c_sup_2],
                                    radio=0.050 * u_c, radio_fin=0.008 * u_c, mat=m_colmillo, resolucion=12))
                c_inf_0 = PM(s_l * 0.21 * ancho_hoc, -0.86 * largo_hoc, 0.05)
                c_inf_1 = PM(s_l * 0.21 * ancho_hoc, -0.89 * largo_hoc, 0.05 + largo_col / u_c * 0.72)
                reg(self.tubo_curvo(f"{n}_colmillo_inf_{nom_l}", [c_inf_0, c_inf_1],
                                    radio=0.040 * u_c, radio_fin=0.008 * u_c, mat=m_colmillo, resolucion=10))

        # Ojos binoculares de depredador (despejados en cuenca orbitaria bajo ceño en V, iris ámbar encendido + pupila vertical)
        es_herbivoro = familia == "equido"
        x_ojo = 0.62 if es_herbivoro else 0.48
        y_ojo = -0.44 if es_herbivoro else -0.50
        z_ojo = 0.21
        yaw_ojo = 28 if es_herbivoro else 14
        for s_l, nom_l in ((-1, "izq"), (1, "der")):
            pos_parp = PC(s_l * (x_ojo - 0.01), y_ojo + 0.02, z_ojo + 0.068)
            parp_ob = self.esfera(
                f"{n}_parpado_{nom_l}", radio=0.148 * u_c, pos=pos_parp,
                rot=(cabeza_pitch - 6, -s_l * 16, cabeza_yaw - s_l * yaw_ojo),
                escala=(1.04, 0.94, 0.30), mat=m_parpado, seg=22,
            )
            reg(parp_ob)
            pos_iris = PC(s_l * x_ojo, y_ojo, z_ojo)
            reg(self.esfera(
                f"{n}_ojo_{nom_l}", radio=0.146 * u_c, pos=pos_iris,
                rot=(cabeza_pitch, -s_l * 14, cabeza_yaw - s_l * yaw_ojo),
                escala=(0.96, 0.94, 0.72), mat=m_ojo, seg=24,
            ))
            pos_pup = PC(s_l * (x_ojo + 0.058), y_ojo - 0.095, z_ojo - 0.005)
            reg(self.esfera(
                f"{n}_pupila_{nom_l}", radio=0.068 * u_c, pos=pos_pup,
                rot=(cabeza_pitch, -s_l * 14, cabeza_yaw - s_l * yaw_ojo),
                escala=(0.32 if familia == "felino" else 0.75, 0.40, 0.90), mat=m_pupila, seg=18,
            ))

        # Orejas: cortas, redondeadas y abiertas a los lados en pantera/jaguar/león/oso; puntiagudas altas en gato/lobo/caballo
        es_oreja_punta = esp in ("gato", "zorro") or familia in ("canido", "equido")
        oreja_alta = 1.42 if es_oreja_punta else 0.78
        punta_r = 0.09 if es_oreja_punta else 0.25
        atras_oreja = 0.22 if pose_k == "rugiendo" else 0.05
        for s_l, nom_l in ((-1, "izq"), (1, "der")):
            est_oreja = [
                (PC(s_l * 0.60, 0.22, 0.48), 0.31 * u_c, 0.20 * u_c, 0.22 * u_c),
                (PC(s_l * 0.80, 0.28 + atras_oreja, 0.78 * oreja_alta + 0.16), 0.29 * u_c, 0.15 * u_c, 0.17 * u_c),
                (PC(s_l * 0.90, 0.32 + atras_oreja * 1.3, 0.98 * oreja_alta + 0.20), punta_r * u_c, 0.11 * u_c, 0.12 * u_c),
            ]
            reg(self._tubo_anatomico(f"{n}_oreja_{nom_l}", est_oreja, mat=m_pelo, seg=18, subdividir=2))
            reg(self.esfera(
                f"{n}_oreja_int_{nom_l}", radio=0.16 * u_c,
                pos=PC(s_l * 0.77, 0.18 + atras_oreja * 0.7, 0.78 * oreja_alta + 0.16),
                rot=(cabeza_pitch - 8, s_l * 32, cabeza_yaw - s_l * 20),
                escala=(0.76, 0.32, 0.90 * oreja_alta), mat=m_oreja_int, seg=18,
            ))

        # Bigotes sutiles oscuros
        if familia in ("felino", "canido"):
            m_bigote = self.mat(f"{n}_m_bigote", "#4A4E59", "plastico", rugosidad=0.45)
            for s_l, nom_l in ((-1, "izq"), (1, "der")):
                for idx_b, dz_b in enumerate((0.02, -0.02, -0.06)):
                    b0 = PC(s_l * 0.34 * ancho_hoc, -0.98 * largo_hoc + idx_b * 0.05, -0.19 + dz_b)
                    b1 = PC(s_l * 0.72 * ancho_hoc, -0.92 * largo_hoc + idx_b * 0.08, -0.23 + dz_b * 1.4)
                    b2 = PC(s_l * 1.02 * ancho_hoc, -0.82 * largo_hoc + idx_b * 0.11, -0.31 + dz_b * 1.8)
                    reg(self.tubo_curvo(f"{n}_bigote_{nom_l}_{idx_b + 1}", [b0, b1, b2],
                                        radio=0.005 * u_c, radio_fin=0.0015 * u_c, mat=m_bigote, resolucion=8))

        # ---- Zarpa felina compacta proyectada hacia adelante (−Y) con dedos y garras apoyados al ras de la roca
        def crear_zarpa(nom_z: str, px: float, py: float, pz_base: float, escala_z: float = 1.0, garras_fuera: bool = True):
            rz = 0.044 * L * cx * escala_z
            py_frente = py - rz * 0.35
            pz = min(pz_base, z_suelo(px - ox, py_frente - oy)) if pz_base <= z_suelo(px - ox, py - oy) + 1e-4 else pz_base
            reg(self.esfera(
                f"{n}_{nom_z}_palma", radio=rz,
                pos=(px, py_frente, pz + rz * 0.36),
                escala=(0.86, 1.22, 0.50), mat=m_pelo, seg=22,
            ))
            for idx_d, ang_d in enumerate((-21.0, -7.0, 7.0, 21.0)):
                rad_d = math.radians(ang_d)
                adel = 1.08 if idx_d in (1, 2) else 0.92
                dx = math.sin(rad_d) * rz * 0.74
                dy = -math.cos(rad_d) * rz * 0.92 * adel
                pz_d = min(pz, z_suelo(px + dx - ox, py_frente + dy - oy)) if pz_base <= z_suelo(px - ox, py - oy) + 1e-4 else pz
                reg(self.esfera(
                    f"{n}_{nom_z}_dedo_{idx_d + 1}", radio=rz * 0.34,
                    pos=(px + dx, py_frente + dy, pz_d + rz * 0.24),
                    rot=(0, 0, -ang_d), escala=(0.76, 1.38, 0.72), mat=m_pelo, seg=16,
                ))
                if familia != "equido" and garras_fuera:
                    g0 = (px + dx, py_frente + dy - rz * 0.32, pz_d + rz * 0.22)
                    g1 = (px + dx * 1.04, py_frente + dy - rz * 0.54, pz_d + rz * 0.12)
                    g2 = (px + dx * 1.06, py_frente + dy - rz * 0.66, pz_d + rz * 0.01)
                    reg(self.tubo_curvo(f"{n}_{nom_z}_garra_{idx_d + 1}", [g0, g1, g2],
                                        radio=rz * 0.085, radio_fin=rz * 0.015, mat=m_garra, resolucion=8))

        # ---- 4 extremidades fundidas desde el interior del tronco hasta las zarpas
        garras_activas = pose_k in ("acechando", "rugiendo")
        for s_l, nom_l in ((-1, "izq"), (1, "der")):
            x_del = ox + s_l * 0.100 * L * cx
            if pose_k == "acechando":
                dy_pie_d = -0.15 * L if s_l < 0 else 0.06 * L
            elif pose_k == "caminando":
                dy_pie_d = -0.11 * L if s_l < 0 else 0.09 * L
            elif pose_k == "rugiendo":
                dy_pie_d = -0.12 * L if s_l < 0 else -0.02 * L
            else:
                dy_pie_d = -0.03 * L

            y_pie_d = oy + y_pecho + dy_pie_d
            z_pie_d = z_suelo(x_del - ox, y_pie_d - oy)
            if pose_k == "rugiendo" and s_l < 0:
                z_pie_d += 0.045 * L

            raiz_hombro = (ox + s_l * 0.038 * L * cx, oy + y_pecho + 0.01 * L, z_cruz + 0.02 * L)
            hombro = (ox + s_l * 0.072 * L * cx, oy + y_pecho - 0.005 * L, z_cruz - 0.055 * L)
            codo = (x_del + s_l * 0.004 * L, oy + y_pecho + 0.075 * L, z_pie_d + (z_cruz - z_pie_d) * 0.54)
            carpo = (x_del, y_pie_d + 0.028 * L, z_pie_d + (z_cruz - z_pie_d) * 0.20)
            empeine_d = (x_del, y_pie_d - 0.006 * L, z_pie_d + 0.018 * L)

            est_del = [
                (raiz_hombro, 0.066 * L * cx, 0.105 * L * cx, 0.092 * L * cx),
                (hombro, 0.064 * L * cx, 0.102 * L * cx, 0.088 * L * cx),
                (codo, 0.048 * L * cx, 0.062 * L * cx, 0.056 * L * cx),
                (carpo, 0.035 * L * cx, 0.040 * L * cx, 0.038 * L * cx),
                (empeine_d, 0.034 * L * cx, 0.032 * L * cx, 0.028 * L * cx),
            ]
            reg(self._tubo_anatomico(f"{n}_pata_del_{nom_l}", est_del, mat=m_pelo, seg=22, subdividir=2))
            crear_zarpa(f"zarpa_del_{nom_l}", x_del, y_pie_d, z_pie_d, escala_z=1.04, garras_fuera=garras_activas)

            # Pata trasera digitígrada fundida al ras con la pelvis y el glúteo (sin bulto lateral)
            x_tra = ox + s_l * 0.094 * L * cx
            raiz_cad = (ox + s_l * 0.035 * L * cx, oy + y_grupa - 0.035 * L, z_grupa + 0.015 * L)
            if pose_k == "sentado":
                y_pie_t = oy + y_grupa - 0.14 * L
                z_pie_t = z_suelo(x_tra - ox, y_pie_t - oy)
                cadera = (ox + s_l * 0.064 * L * cx, oy + y_grupa - 0.03 * L, z_grupa - 0.025 * L)
                rodilla = (x_tra + s_l * 0.012 * L, oy + y_grupa - 0.18 * L, z_pie_t + 0.13 * L)
                corvejon = (x_tra + s_l * 0.005 * L, oy + y_grupa + 0.03 * L, z_pie_t + 0.055 * L)
            else:
                if pose_k == "acechando":
                    dy_pie_t = 0.14 * L if s_l < 0 else -0.05 * L
                elif pose_k == "caminando":
                    dy_pie_t = 0.10 * L if s_l > 0 else -0.08 * L
                else:
                    dy_pie_t = 0.05 * L
                y_pie_t = oy + y_grupa + dy_pie_t
                z_pie_t = z_suelo(x_tra - ox, y_pie_t - oy)
                cadera = (ox + s_l * 0.064 * L * cx, oy + y_grupa - 0.03 * L, z_grupa - 0.050 * L)
                rodilla = (x_tra + s_l * 0.006 * L, oy + y_grupa - 0.10 * L + dy_pie_t * 0.35,
                           z_pie_t + (z_grupa - z_pie_t) * 0.58)
                corvejon = (x_tra, y_pie_t + 0.082 * L, z_pie_t + (z_grupa - z_pie_t) * 0.32)

            empeine_t = (x_tra, y_pie_t - 0.005 * L, z_pie_t + 0.018 * L)
            est_tra = [
                (raiz_cad, 0.072 * L * cx, 0.128 * L * cx, 0.106 * L * cx),
                (cadera, 0.068 * L * cx, 0.132 * L * cx, 0.108 * L * cx),
                (rodilla, 0.052 * L * cx, 0.078 * L * cx, 0.070 * L * cx),
                (corvejon, 0.036 * L * cx, 0.046 * L * cx, 0.042 * L * cx),
                (empeine_t, 0.033 * L * cx, 0.032 * L * cx, 0.028 * L * cx),
            ]
            reg(self._tubo_anatomico(f"{n}_pata_tra_{nom_l}", est_tra, mat=m_pelo, seg=22, subdividir=2))
            crear_zarpa(f"zarpa_tra_{nom_l}", x_tra, y_pie_t, z_pie_t, escala_z=0.96, garras_fuera=garras_activas)

        # ---- Cola orgánica en curva S natural (sin gancho rígido en la punta)
        y_cola0 = oy + y_grupa + 0.04 * L
        z_cola0 = z_grupa - 0.035 * L
        z_piso_cola = z_suelo(0.0, y_grupa + 0.35 * L)
        if familia == "oso":
            pts_cola = [
                (ox, y_cola0, z_cola0),
                (ox, y_cola0 + 0.07 * L, z_cola0 - 0.05 * L),
            ]
            reg(self.tubo_curvo(f"{n}_cola", pts_cola, radio=0.040 * L * cx, radio_fin=0.022 * L * cx,
                                mat=m_pelo, resolucion=12))
        else:
            largo_c = 0.64 * L if familia == "felino" else 0.44 * L
            est_cola = [
                ((ox, y_cola0, z_cola0), 0.040 * L * cx, 0.040 * L * cx),
                ((ox + 0.02 * L, y_cola0 + 0.18 * largo_c, z_cola0 - 0.11 * L), 0.034 * L * cx, 0.034 * L * cx),
                ((ox + 0.05 * L, y_cola0 + 0.42 * largo_c, max(z_piso_cola + 0.11 * L, z_cola0 - 0.22 * L)), 0.029 * L * cx, 0.029 * L * cx),
                ((ox + 0.04 * L, y_cola0 + 0.68 * largo_c, max(z_piso_cola + 0.09 * L, z_cola0 - 0.25 * L)), 0.025 * L * cx, 0.025 * L * cx),
                ((ox + 0.01 * L, y_cola0 + 0.88 * largo_c, max(z_piso_cola + 0.12 * L, z_cola0 - 0.21 * L)), 0.021 * L * cx, 0.021 * L * cx),
                ((ox - 0.02 * L, y_cola0 + 1.02 * largo_c, max(z_piso_cola + 0.16 * L, z_cola0 - 0.17 * L)), 0.015 * L * cx, 0.015 * L * cx),
            ]
            reg(self._tubo_anatomico(f"{n}_cola", est_cola, mat=m_pelo, seg=18, subdividir=2))

        # ---- Patrones de pelaje opcionales (rayas de tigre o rosetas de jaguar/leopardo)
        if patron in ("rayas", "rosetas"):
            n_marcas = 9 if patron == "rayas" else 12
            for idx_p in range(n_marcas):
                frac = (idx_p + 0.5) / n_marcas
                py_m = oy + y_pecho + 0.05 * L + frac * (y_grupa - y_pecho - 0.08 * L)
                pz_m = z_cruz * (1.0 - frac) + z_grupa * frac + (0.02 if idx_p % 2 == 0 else -0.03) * L
                for s_l in (-1, 1):
                    px_m = ox + s_l * w_tor * (0.93 if 0.2 < frac < 0.75 else 0.88)
                    esc_p = (0.18, 0.32, 1.65) if patron == "rayas" else (0.22, 0.85, 0.75)
                    reg(self.esfera(
                        f"{n}_{patron}_{idx_p + 1}_{'i' if s_l < 0 else 'd'}",
                        radio=0.038 * L,
                        pos=(px_m, py_m, pz_m),
                        rot=(0, s_l * 12, 0),
                        escala=esc_p,
                        mat=m_patron,
                        seg=14,
                    ))

        # ---- Fusión escultórica Voxel Remesh + suavizado anatómico (une hombros, caderas, escápulas y cuello sin costuras)
        exclusiones_piel = (
            "_roca_", "_base", "_ojo_", "_pupila_", "_parpado_", "_nariz",
            "_colmillo_", "_lengua", "_paladar", "_garra_", "_bigote_", "_oreja_int_", "_melena_", "_rayas_", "_rosetas_",
        )
        mallas_piel = [
            self._resolver_obj(nom_p) for nom_p in list(partes)
            if not any(tag in nom_p for tag in exclusiones_piel)
        ]
        mallas_piel = [ob_p for ob_p in mallas_piel if ob_p is not None and getattr(ob_p, "type", "") == "MESH"]
        if len(mallas_piel) >= 2:
            cuerpo_unido = self.unir(f"{n}_cuerpo_esculpido", mallas_piel)
            if cuerpo_unido is not None:
                try:
                    mod_rem = cuerpo_unido.modifiers.new("EsculturaVoxel", "REMESH")
                    mod_rem.mode = "VOXEL"
                    mod_rem.voxel_size = max(0.0025, 0.0068 * L)
                    mod_rem.use_smooth_shade = True
                    mod_sm = cuerpo_unido.modifiers.new("SuavizadoMuscular", "CORRECTIVE_SMOOTH")
                    mod_sm.iterations = 7
                    mod_sm.factor = 0.60
                    mod_dec = cuerpo_unido.modifiers.new("OptimizacionGLB", "DECIMATE")
                    mod_dec.ratio = 0.38
                    bpy.context.view_layer.update()
                    dg_esc = bpy.context.evaluated_depsgraph_get()
                    me_esc = bpy.data.meshes.new_from_object(cuerpo_unido.evaluated_get(dg_esc))
                    if len(me_esc.vertices) >= 500:
                        vieja_me = cuerpo_unido.data
                        cuerpo_unido.modifiers.clear()
                        cuerpo_unido.data = me_esc
                        me_esc.materials.clear()
                        me_esc.materials.append(m_pelo)
                        bpy.data.meshes.remove(vieja_me)
                        self.suavizar(cuerpo_unido, 65)
                    else:
                        bpy.data.meshes.remove(me_esc)
                        cuerpo_unido.modifiers.clear()
                except Exception:  # noqa: BLE001
                    cuerpo_unido.modifiers.clear()
                partes = [p_nom for p_nom in partes if self._bpy.data.objects.get(p_nom) is not None]
                if cuerpo_unido.name not in partes:
                    partes.insert(0, cuerpo_unido.name)

        self.es_cuadrupedo = True
        return {
            "partes": partes,
            "especie": esp,
            "familia": familia,
            "largo": L,
            "puntos": {
                "cabeza": (float(cab_c.x), float(cab_c.y), float(cab_c.z)),
                "cruz": (ox, oy + y_pecho, z_cruz),
                "lomo": (ox, oy, (z_cruz + z_grupa) * 0.5),
                "grupa": (ox, oy + y_grupa, z_grupa),
                "piso": (ox, oy, z_suelo(0.0, 0.0)),
            },
        }

    # ------------------------------------------------------------------ Arquitectura residencial compleja (ArchViz)
    def casa(self, nombre: str = "residencia", estilo: str = "moderna", pisos: int = 2,
             ancho: float = 12.0, fondo: float = 9.2, alberca: bool = True,
             cochera: bool = True, balcon: bool = True, jardin: bool = True,
             chimenea: bool = True, color_muro: str = "#F2EFE9",
             color_acento: str = "#353940", color_madera: str = "#7E5132",
             color_techo: str = "#2B3038", color_luz: str = "#FFD89B",
             pos=(0, 0, 0)) -> dict[str, Any]:
        """Construye una casa/residencia 3D arquitectónica completa (mirando a −Y) con vanos reales remetidos,
        cancelería con cristal e iluminación interior cálida, voladizos o tejado a dos aguas con vigas,
        terraza/balcón con barandal de cristal, pérgola de madera, cochera, alberca y paisajismo.

        estilo: moderna | minimalista | clasica | campestre | cabana | mexicana
        pisos: 1 a 3 niveles
        """
        ox, oy, oz = _vec3(pos)
        n = re.sub(r"[^a-zA-Z0-9_]+", "_", str(nombre or "casa").strip())[:24] or "casa"
        est = str(estilo or "moderna").strip().lower()
        if est not in ("moderna", "minimalista", "clasica", "campestre", "cabana", "mexicana"):
            est = "moderna"
        es_tejado = est in ("clasica", "campestre", "cabana", "mexicana")
        n_pisos = max(1, min(3, int(pisos)))
        W = max(6.5, float(ancho))
        D = max(6.0, float(fondo))
        h_piso = 3.15
        esp_losa = 0.28
        esp_muro = 0.26
        partes: list[str] = []

        def reg(ob):
            if ob is not None:
                partes.append(ob.name)
            return ob

        # Paleta arquitectónica según estilo (respetando overrides explícitos)
        col_m = str(color_muro or "#F2EFE9").strip()
        col_ac = str(color_acento or "#353940").strip()
        col_mad = str(color_madera or "#7E5132").strip()
        col_tc = str(color_techo or ("#9E4733" if est in ("clasica", "mexicana") else "#2B3038")).strip()
        if est == "cabana" and col_m == "#F2EFE9":
            col_m = "#6E472B"
            col_ac = "#42464D"
        elif est == "mexicana" and col_m == "#F2EFE9":
            col_m = "#DFB795"
            col_ac = "#6E3B2E"

        m_muro = self.mat(f"{n}_m_muro", col_m, "madera" if est == "cabana" else "piedra", rugosidad=0.78)
        m_piedra = self.mat(f"{n}_m_piedra", col_ac, "piedra", rugosidad=0.88)
        m_concreto = self.mat(f"{n}_m_concreto", "#D8D5CE" if not es_tejado else "#E5DFD3", "piedra", rugosidad=0.72)
        m_madera = self.mat(f"{n}_m_madera", col_mad, "madera", rugosidad=0.50)
        m_madera_osc = self.mat(f"{n}_m_madera_osc", "#4A2E1B", "madera", rugosidad=0.54)
        m_marco = self.mat(f"{n}_m_marco", "#1D2026" if not es_tejado else "#3B281B", "aluminio_fundido", metal=0.65, rugosidad=0.36)
        m_techo = self.mat(f"{n}_m_techo", col_tc, "ceramica" if es_tejado else "piedra", rugosidad=0.48 if es_tejado else 0.75)
        m_vidrio = self.mat(f"{n}_m_vidrio", "#233C54", "ceramica", metal=0.45, rugosidad=0.04, barniz=1.0)
        m_barandal_v = self.mat(f"{n}_m_barandal_vidrio", "#6CA0C4", "ceramica", metal=0.28, rugosidad=0.06, barniz=1.0)
        m_agua = self.mat(f"{n}_m_agua", "#1BA8C4", "ceramica", metal=0.18, rugosidad=0.03, barniz=1.0)
        m_luz = self.mat(f"{n}_m_luz_int", color_luz or "#FFD89B", "emisivo", emisivo=2.8)
        m_led = self.mat(f"{n}_m_led", "#FFE4B5", "emisivo", emisivo=4.2)
        m_pasto = self.mat(f"{n}_m_pasto", "#48683A", "mate", rugosidad=0.92)
        m_travertino = self.mat(f"{n}_m_travertino", "#DDD6C8", "piedra", rugosidad=0.58)
        m_asfalto = self.mat(f"{n}_m_pavimento", "#464A52", "piedra", rugosidad=0.86)
        m_pool_int = self.mat(f"{n}_m_pool_int", "#145369", "ceramica", rugosidad=0.22)
        m_luz_pool = self.mat(f"{n}_m_luz_pool", "#5CE6FF", "emisivo", emisivo=2.6)
        m_hoja1 = self.mat(f"{n}_m_hoja1", "#3D6B35", "hoja", rugosidad=0.62)
        m_hoja2 = self.mat(f"{n}_m_hoja2", "#518243", "hoja", rugosidad=0.58)
        m_tronco = self.mat(f"{n}_m_tronco", "#59402C", "madera", rugosidad=0.82)
        m_cromo = self.mat(f"{n}_m_cromo", "#D5DBE3", "cromo", rugosidad=0.14)
        m_tela = self.mat(f"{n}_m_tela", "#F4F1EA", "tela", rugosidad=0.85)

        # ---- Solar / terreno, terraza, camino de lajas y jardín
        w_coch = 4.6 if cochera else 0.0
        frente_extra = 5.4 if (alberca or jardin) else 2.8
        solar_w = W + w_coch + 6.4
        solar_d = D + frente_extra + 4.2
        cx_solar = ox + w_coch * 0.38
        cy_solar = oy - frente_extra * 0.36
        h_solar = 0.18
        reg(self.caja(f"{n}_solar_bordillo", tam=(solar_w + 0.36, solar_d + 0.36, h_solar * 0.85),
                      pos=(cx_solar, cy_solar, oz), mat=m_piedra, bisel=0.03))
        reg(self.caja(f"{n}_solar_pasto", tam=(solar_w, solar_d, h_solar),
                      pos=(cx_solar, cy_solar, oz + 0.01), mat=m_pasto, bisel=0.04))
        z0 = oz + h_solar

        # Desplante elevado de la casa (plataforma de travertino con 2 escalones perimetrales al frente)
        h_plinto = 0.36
        reg(self.caja(f"{n}_plinto_base", tam=(W + 0.90, D + 0.90, h_plinto * 0.52),
                      pos=(ox, oy, z0), mat=m_travertino, bisel=0.02))
        reg(self.caja(f"{n}_plinto_sup", tam=(W + 0.40, D + 0.40, h_plinto),
                      pos=(ox, oy, z0), mat=m_travertino, bisel=0.02))
        z_pb = z0 + h_plinto

        # ---- Función constructora de fachada con vanos reales + cancelería + interior iluminado
        contador_v = [0]

        def fachada_con_vanos( eje_largo: str, coord_fija: float, ini: float, fin: float,
                               z_base: float, alto_m: float, vanos: list[tuple[float, float, float, float, str]],
                               mat_pared=m_muro, signo_frente: float = -1.0):
            """Construye un muro ortogonal con huecos reales para puertas/ventanas.
            vanos: lista de (u0, u1, vz0, vz1, tipo_vano) donde u va de ini a fin y vz es relativo a z_base.
            eje_largo == 'X': muro corre en X en Y=coord_fija; eje_largo == 'Y': corre en Y en X=coord_fija.
            """
            vanos_ord = sorted(vanos, key=lambda it: it[0])
            cursor = ini
            idx_seg = 0

            def bloque_muro(u_a: float, u_b: float, za: float, zb: float, suf: str):
                largo_u = u_b - u_a
                alto_z = zb - za
                if largo_u <= 0.015 or alto_z <= 0.015:
                    return
                um = 0.5 * (u_a + u_b)
                if eje_largo == "X":
                    reg(self.caja(f"{n}_muro_{suf}", tam=(largo_u, esp_muro, alto_z),
                                  pos=(um, coord_fija, za), mat=mat_pared, bisel=0.008))
                else:
                    reg(self.caja(f"{n}_muro_{suf}", tam=(esp_muro, largo_u, alto_z),
                                  pos=(coord_fija, um, za), mat=mat_pared, bisel=0.008))

            for u0, u1, vz0, vz1, tvano in vanos_ord:
                u0 = max(ini + 0.18, u0)
                u1 = min(fin - 0.18, u1)
                if u1 - u0 <= 0.25:
                    continue
                idx_seg += 1
                contador_v[0] += 1
                kv = contador_v[0]
                bloque_muro(cursor, u0, z_base, z_base + alto_m, f"{kv}_izq")
                if vz0 > 0.02:
                    bloque_muro(u0, u1, z_base, z_base + vz0, f"{kv}_antepecho")
                if vz1 < alto_m - 0.02:
                    bloque_muro(u0, u1, z_base + vz1, z_base + alto_m, f"{kv}_dintel")
                cursor = u1

                # Cancelería y cristal remetidos en el vano real
                um = 0.5 * (u0 + u1)
                wv = u1 - u0
                hv = vz1 - vz0
                zv = z_base + vz0
                g_marco = 0.055
                prof_marco = 0.12

                def poner_pieza_vano(nom_p: str, du: float, df: float, dz: float, wu: float, wf: float, wz: float, mp, bis: float = 0.004):
                    if eje_largo == "X":
                        reg(self.caja(nom_p, tam=(wu, wf, wz),
                                      pos=(um + du, coord_fija + signo_frente * df, zv + dz), mat=mp, bisel=bis))
                    else:
                        reg(self.caja(nom_p, tam=(wf, wu, wz),
                                      pos=(coord_fija + signo_frente * df, um + du, zv + dz), mat=mp, bisel=bis))

                # Marco exterior (4 lados)
                poner_pieza_vano(f"{n}_vmarco_inf_{kv}", 0.0, 0.02, 0.0, wv, prof_marco, g_marco, m_marco)
                poner_pieza_vano(f"{n}_vmarco_sup_{kv}", 0.0, 0.02, hv - g_marco, wv, prof_marco, g_marco, m_marco)
                poner_pieza_vano(f"{n}_vmarco_l1_{kv}", -0.5 * (wv - g_marco), 0.02, g_marco, g_marco, prof_marco, hv - 2 * g_marco, m_marco)
                poner_pieza_vano(f"{n}_vmarco_l2_{kv}", 0.5 * (wv - g_marco), 0.02, g_marco, g_marco, prof_marco, hv - 2 * g_marco, m_marco)

                if tvano == "puerta":
                    # Puerta principal pivotante de madera con fijo lateral de cristal y jaladera de acero
                    w_fijo = 0.34 if wv >= 1.45 else 0.0
                    w_hoja = wv - 2 * g_marco - w_fijo - 0.02
                    u_hoja = -0.5 * w_fijo if w_fijo > 0 else 0.0
                    poner_pieza_vano(f"{n}_puerta_hoja_{kv}", u_hoja, 0.01, g_marco, w_hoja, 0.07, hv - 2 * g_marco, m_madera, bis=0.008)
                    poner_pieza_vano(f"{n}_puerta_manija_{kv}", u_hoja + 0.36 * w_hoja, 0.075, 0.45, 0.03, 0.04, min(1.35, hv * 0.55), m_cromo, bis=0.006)
                    if w_fijo > 0:
                        u_fj = 0.5 * (wv - 2 * g_marco - w_fijo)
                        poner_pieza_vano(f"{n}_puerta_poste_{kv}", u_fj - 0.5 * w_fijo, 0.02, g_marco, 0.04, prof_marco, hv - 2 * g_marco, m_marco)
                        poner_pieza_vano(f"{n}_puerta_vid_{kv}", u_fj, 0.02, g_marco, w_fijo - 0.04, 0.025, hv - 2 * g_marco, m_vidrio, bis=0.0)
                        poner_pieza_vano(f"{n}_puerta_luz_{kv}", u_fj, -0.09, g_marco + 0.04, w_fijo - 0.06, 0.02, hv - 2 * g_marco - 0.08, m_luz, bis=0.0)
                else:
                    # Cristal arquitectónico espejo azul-pizarra + franja cálida de plafón interior iluminado + parteluces
                    poner_pieza_vano(f"{n}_vcristal_{kv}", 0.0, 0.015, g_marco, wv - 2 * g_marco, 0.024, hv - 2 * g_marco, m_vidrio, bis=0.0)
                    h_luz_sup = min(0.28, (hv - 2 * g_marco) * 0.22)
                    poner_pieza_vano(f"{n}_vluzint_{kv}", 0.0, 0.030, hv - g_marco - h_luz_sup - 0.03,
                                     wv - 2 * g_marco - 0.10, 0.016, h_luz_sup, m_luz, bis=0.0)
                    n_div = max(1, int(wv / 1.35))
                    for idiv in range(1, n_div + 1):
                        du_p = -0.5 * wv + idiv * (wv / (n_div + 1))
                        poner_pieza_vano(f"{n}_vposte_{kv}_{idiv}", du_p, 0.042, g_marco, 0.038, 0.06, hv - 2 * g_marco, m_marco)
                    if es_tejado and hv >= 1.1:
                        poner_pieza_vano(f"{n}_vtrav_{kv}", 0.0, 0.035, hv * 0.54, wv - 2 * g_marco, 0.055, 0.036, m_marco)
                        poner_pieza_vano(f"{n}_valfeizar_{kv}", 0.0, 0.08, -0.045, wv + 0.16, 0.18, 0.055, m_travertino, bis=0.008)

            bloque_muro(cursor, fin, z_base, z_base + alto_m, f"fin_{contador_v[0]}")

        # ---- Construcción piso por piso (Volumen principal + Volumen en L adelantado)
        x_izq = ox - 0.5 * W
        x_der = ox + 0.5 * W
        y_frente = oy - 0.5 * D
        y_atras = oy + 0.5 * D

        # Volumen interior oscuro para evitar ver a través de esquinas desde ángulos rasantes
        alto_total_muros = n_pisos * h_piso
        m_nucleo = self.mat(f"{n}_m_nucleo", "#2B2623", "mate", rugosidad=0.9)
        reg(self.caja(f"{n}_nucleo_sombra", tam=(W - 0.9, D - 0.9, alto_total_muros - 0.2),
                      pos=(ox, oy, z_pb + 0.05), mat=m_nucleo))

        # Zócalo de piedra en estilos clásicos/cabaña
        if es_tejado:
            reg(self.caja(f"{n}_zocalo_piedra", tam=(W + 0.10, D + 0.10, 0.58),
                          pos=(ox, oy, z_pb), mat=m_piedra, bisel=0.015))

        for ip in range(n_pisos):
            zp = z_pb + ip * (h_piso + esp_losa)
            es_pb = ip == 0
            # Desplazamiento en voladizo para nivel 2 en estilo moderno
            voladizo_y = -0.95 if (not es_tejado and ip == 1) else 0.0
            voladizo_x = 0.55 if (not es_tejado and ip == 1) else 0.0
            xi = x_izq - voladizo_x * 0.3
            xd = x_der + voladizo_x
            yf = y_frente + voladizo_y
            ya = y_atras

            # Piso interior del nivel
            reg(self.caja(f"{n}_piso_n{ip + 1}", tam=(xd - xi, ya - yf, 0.12),
                          pos=(0.5 * (xi + xd), 0.5 * (yf + ya), zp - 0.06 if ip > 0 else zp), mat=m_travertino))

            if es_pb:
                vanos_frente = [
                    (xi + 0.85, xi + 3.85, 0.25 if not es_tejado else 0.78, 2.65 if not es_tejado else 2.35, "ventana"),
                    (ox - 0.85, ox + 0.95, 0.02, 2.62, "puerta"),
                    (ox + 1.55, xd - 0.85, 0.25 if not es_tejado else 0.78, 2.65 if not es_tejado else 2.35, "ventana"),
                ]
            else:
                vanos_frente = [
                    (xi + 0.90, ox - 0.45, 0.18 if not es_tejado else 0.82, 2.58 if not es_tejado else 2.28, "ventana"),
                    (ox + 0.55, xd - 0.90, 0.18 if not es_tejado else 0.82, 2.58 if not es_tejado else 2.28, "ventana"),
                ]

            vanos_atras = [
                (xi + 1.1, ox - 0.6, 0.35 if not es_tejado else 0.85, 2.50, "ventana"),
                (ox + 0.7, xd - 1.1, 0.35 if not es_tejado else 0.85, 2.50, "ventana"),
            ]
            vanos_lat_izq = [(yf + 1.4, ya - 1.4, 0.45 if not es_tejado else 0.90, 2.50, "ventana")]
            vanos_lat_der = [(yf + 1.4, ya - 1.4, 0.35 if not es_tejado else 0.90, 2.50, "ventana")]

            mat_frente = m_piedra if (not es_tejado and es_pb) else m_muro
            fachada_con_vanos("X", yf + 0.5 * esp_muro, xi, xd, zp, h_piso, vanos_frente, mat_pared=mat_frente, signo_frente=-1.0)
            fachada_con_vanos("X", ya - 0.5 * esp_muro, xi, xd, zp, h_piso, vanos_atras, mat_pared=m_muro, signo_frente=1.0)
            fachada_con_vanos("Y", xi + 0.5 * esp_muro, yf + esp_muro, ya - esp_muro, zp, h_piso, vanos_lat_izq, mat_pared=m_muro, signo_frente=-1.0)
            fachada_con_vanos("Y", xd - 0.5 * esp_muro, yf + esp_muro, ya - esp_muro, zp, h_piso, vanos_lat_der, mat_pared=m_muro, signo_frente=1.0)

            # Lambrín arquitectónico de listones verticales de madera parota junto al acceso (PB)
            if es_pb and not es_tejado:
                x_lam_0 = ox - 1.45
                for il in range(7):
                    reg(self.caja(f"{n}_liston_acceso_{il}", tam=(0.045, 0.07, h_piso - 0.08),
                                  pos=(x_lam_0 + il * 0.085, yf - 0.035, zp + 0.04), mat=m_madera, bisel=0.005))
                    reg(self.caja(f"{n}_liston_der_{il}", tam=(0.045, 0.07, h_piso - 0.08),
                                  pos=(ox + 1.05 + il * 0.075, yf - 0.035, zp + 0.04), mat=m_madera, bisel=0.005))

            # Losa superior de cada piso
            z_losa = zp + h_piso
            saliente_losa = 0.42 if not es_tejado else 0.18
            reg(self.caja(f"{n}_losa_n{ip + 1}",
                          tam=((xd - xi) + 2 * saliente_losa, (ya - yf) + 2 * saliente_losa, esp_losa),
                          pos=(0.5 * (xi + xd), 0.5 * (yf + ya), z_losa), mat=m_concreto, bisel=0.018))
            if not es_tejado:
                # Tira LED cálida oculta bajo el voladizo frontal
                reg(self.caja(f"{n}_led_voladizo_n{ip + 1}",
                              tam=((xd - xi) * 0.86, 0.06, 0.03),
                              pos=(0.5 * (xi + xd), yf - saliente_losa * 0.65, z_losa - 0.015), mat=m_led))

        z_cumbre_muros = z_pb + n_pisos * (h_piso + esp_losa)

        # ---- Cubierta superior: Azotea arquitectónica con pretil/pérgola O Tejado a dos aguas con aleros y vigas
        if es_tejado:
            h_caballete = 2.15 + 0.06 * W
            alero_x = 0.62
            alero_y = 0.62
            w_medio = 0.5 * W + alero_x
            d_techo = D + 2 * alero_y
            # Tímpanos triangulares (gabletes frontal y trasero) con kit.extruir rotado 90° en X
            pts_timpano = [(-0.5 * W, 0.0), (0.5 * W, 0.0), (0.0, h_caballete - 0.12)]
            for idx_t, yt in enumerate((y_frente + esp_muro * 0.5, y_atras - esp_muro * 0.5)):
                reg(self.extruir(f"{n}_timpano_{idx_t + 1}", pts_timpano, alto=esp_muro,
                                 pos=(ox, yt + (esp_muro * 0.5 if idx_t == 0 else -esp_muro * 0.5), z_cumbre_muros - 0.02),
                                 rot=(90, 0, 0), mat=m_muro, bisel=0.008))
            # Dos faldones inclinados + cumbrera + vigas de madera bajo el alero
            largo_faldon = math.hypot(w_medio, h_caballete)
            ang_faldon = math.degrees(math.atan2(h_caballete, w_medio))
            for s_f, nom_f in ((-1, "izq"), (1, "der")):
                xm = ox + s_f * (0.5 * w_medio - 0.04)
                zm = z_cumbre_muros + 0.5 * h_caballete - 0.04
                reg(self.caja(f"{n}_faldon_{nom_f}", tam=(largo_faldon, d_techo, 0.18),
                              pos=(xm, oy, zm), rot=(0, s_f * ang_faldon, 0), mat=m_techo, bisel=0.015, centro=True))
            reg(self.cilindro(f"{n}_cumbrera", radio=0.14, alto=d_techo + 0.06,
                              pos=(ox, oy, z_cumbre_muros + h_caballete + 0.04), rot=(90, 0, 0),
                              mat=m_techo, lados=24, centro=True))
            # Vigas / canecillos de madera bajo los aleros
            for iv in range(7):
                yv = oy - 0.5 * D + 0.4 + iv * ((D - 0.8) / 6.0)
                reg(self.caja(f"{n}_viga_alero_{iv}", tam=(W + 2 * alero_x - 0.2, 0.11, 0.14),
                              pos=(ox, yv, z_cumbre_muros - 0.08), mat=m_madera_osc, bisel=0.008))
        else:
            # Pretil minimalista con remate oscuro en azotea + volumen de escalera/domo de luz
            xi_top = x_izq - (0.55 * 0.3 if n_pisos >= 2 else 0.0)
            xd_top = x_der + (0.55 if n_pisos >= 2 else 0.0)
            yf_top = y_frente + (-0.95 if n_pisos >= 2 else 0.0)
            w_top = xd_top - xi_top
            d_top = y_atras - yf_top
            cx_top = 0.5 * (xi_top + xd_top)
            cy_top = 0.5 * (yf_top + y_atras)
            h_pretil = 0.48
            for nom_pr, tx, ty, px, py in (
                ("frente", w_top + 0.7, 0.24, cx_top, yf_top - 0.28),
                ("atras", w_top + 0.7, 0.24, cx_top, y_atras + 0.28),
                ("izq", 0.24, d_top + 0.35, xi_top - 0.28, cy_top),
                ("der", 0.24, d_top + 0.35, xd_top + 0.28, cy_top),
            ):
                reg(self.caja(f"{n}_pretil_{nom_pr}", tam=(tx, ty, h_pretil), pos=(px, py, z_cumbre_muros), mat=m_concreto, bisel=0.012))
                reg(self.caja(f"{n}_gotero_{nom_pr}", tam=(tx + 0.04, ty + 0.04, 0.06), pos=(px, py, z_cumbre_muros + h_pretil), mat=m_marco, bisel=0.006))

        # ---- Balcón / Terraza superior con barandal de cristal templado y pérgola de parota
        if balcon:
            z_bal = z_pb + (h_piso + esp_losa) if n_pisos >= 2 else z_pb
            y_bal_c = y_frente - (1.65 if n_pisos >= 2 and not es_tejado else 1.25)
            w_bal = W * 0.52
            d_bal = 1.95
            x_bal_c = ox - W * 0.18
            if n_pisos >= 2:
                reg(self.caja(f"{n}_losa_balcon", tam=(w_bal, d_bal, 0.24),
                              pos=(x_bal_c, y_bal_c, z_bal - 0.22), mat=m_concreto, bisel=0.015))
                reg(self.caja(f"{n}_piso_balcon", tam=(w_bal - 0.16, d_bal - 0.16, 0.04),
                              pos=(x_bal_c, y_bal_c, z_bal + 0.01), mat=m_madera, bisel=0.006))
                # Barandal con postes esbeltos, zócalo inferior, travesaño intermedio y pasamanos negro mate
                h_bar = 1.02
                y_bar_f = y_bal_c - 0.5 * d_bal + 0.08
                reg(self.caja(f"{n}_barandal_vidrio_f", tam=(w_bal - 0.16, 0.022, 0.52),
                              pos=(x_bal_c, y_bar_f, z_bal + 0.18), mat=m_barandal_v))
                reg(self.caja(f"{n}_pasamanos_f", tam=(w_bal, 0.06, 0.045),
                              pos=(x_bal_c, y_bar_f, z_bal + h_bar), mat=m_marco, bisel=0.006))
                for s_b in (-1, 1):
                    xb_l = x_bal_c + s_b * (0.5 * w_bal - 0.06)
                    reg(self.caja(f"{n}_barandal_vidrio_l_{s_b + 1}", tam=(0.022, d_bal - 0.18, 0.52),
                                  pos=(xb_l, y_bal_c, z_bal + 0.18), mat=m_barandal_v))
                    reg(self.caja(f"{n}_pasamanos_l_{s_b + 1}", tam=(0.06, d_bal, 0.045),
                                  pos=(xb_l, y_bal_c, z_bal + h_bar), mat=m_marco, bisel=0.006))
                for ipost in range(5):
                    xp_b = x_bal_c - 0.5 * w_bal + 0.08 + ipost * ((w_bal - 0.16) / 4.0)
                    reg(self.caja(f"{n}_poste_bar_{ipost}", tam=(0.04, 0.04, h_bar),
                                  pos=(xp_b, y_bar_f, z_bal + 0.02), mat=m_marco))

        # ---- Pórtico de entrada con columnas/pérgola, arbotantes y camino de lajas
        w_por = 3.4
        d_por = 1.9
        y_por = y_frente - 0.5 * d_por
        h_por = h_piso + 0.04
        if es_tejado:
            reg(self.caja(f"{n}_techo_portico", tam=(w_por + 0.4, d_por + 0.3, 0.22),
                          pos=(ox, y_por, z_pb + h_por - 0.12), mat=m_techo, bisel=0.015))
            for s_col in (-1, 1):
                xc = ox + s_col * (0.5 * w_por - 0.18)
                yc = y_frente - d_por + 0.18
                reg(self.caja(f"{n}_basa_col_{s_col + 1}", tam=(0.34, 0.34, 0.28), pos=(xc, yc, z_pb), mat=m_piedra, bisel=0.01))
                reg(self.cilindro(f"{n}_col_portico_{s_col + 1}", radio=0.11, alto=h_por - 0.38, pos=(xc, yc, z_pb + 0.28), mat=m_concreto, lados=28))
        else:
            # Pérgola frontal de acero negro y vigas de madera parota apoyada sobre el descanso de entrada
            w_perg = 2.85
            d_perg = 1.45
            y_perg = y_frente - 0.5 * d_perg
            for s_col in (-1, 1):
                xc = ox + s_col * (0.5 * w_perg - 0.08)
                yc = y_frente - d_perg + 0.10
                reg(self.caja(f"{n}_col_pergola_{s_col + 1}", tam=(0.12, 0.12, h_piso + 0.12),
                              pos=(xc, yc, z0 + 0.12), mat=m_marco, bisel=0.008))
            reg(self.caja(f"{n}_trabe_pergola", tam=(w_perg + 0.25, 0.14, 0.16),
                          pos=(ox, y_frente - d_perg + 0.10, z_pb + h_piso - 0.16), mat=m_marco, bisel=0.008))
            for ivp in range(9):
                xvp = ox - 0.5 * w_perg + ivp * (w_perg / 8.0)
                reg(self.caja(f"{n}_viga_pergola_{ivp}", tam=(0.07, d_perg + 0.12, 0.14),
                              pos=(xvp, y_perg, z_pb + h_piso - 0.14), mat=m_madera, bisel=0.006))

        # Arbotantes cálidos flanqueando la puerta principal
        for s_ar in (-1, 1):
            x_ar = ox + s_ar * 1.18
            reg(self.caja(f"{n}_arbotante_cuerpo_{s_ar + 1}", tam=(0.11, 0.12, 0.34),
                          pos=(x_ar, y_frente - 0.06, z_pb + 1.68), mat=m_marco, bisel=0.01))
            reg(self.esfera(f"{n}_arbotante_luz_{s_ar + 1}", radio=0.065,
                            pos=(x_ar, y_frente - 0.08, z_pb + 1.85), escala=(0.8, 0.8, 1.4), mat=m_led, seg=16))

        # Escalinata frontal y camino de lajas flotantes de travertino
        for iesc in range(3):
            reg(self.caja(f"{n}_escalon_{iesc + 1}", tam=(2.6 + iesc * 0.22, 0.42, 0.12),
                          pos=(ox, y_frente - 0.52 - iesc * 0.38, z0 + (2 - iesc) * 0.11), mat=m_travertino, bisel=0.01))
        n_lajas = 5 if (alberca or jardin) else 3
        for ilj in range(n_lajas):
            ylj = y_frente - 1.85 - ilj * 0.82
            reg(self.caja(f"{n}_laja_camino_{ilj + 1}", tam=(1.65, 0.56, 0.055),
                          pos=(ox, ylj, z0 + 0.005), mat=m_travertino, bisel=0.01))
            if ilj % 2 == 1:
                reg(self.cilindro(f"{n}_bolardo_{ilj}", radio=0.055, alto=0.52,
                                  pos=(ox - 1.12, ylj, z0), mat=m_marco, lados=20))
                reg(self.cilindro(f"{n}_bolardo_luz_{ilj}", radio=0.052, alto=0.10,
                                  pos=(ox - 1.12, ylj, z0 + 0.40), mat=m_led, lados=20))

        # ---- Ala lateral de Cochera techada (cochera=True)
        if cochera:
            x_coch_c = x_der + 0.5 * w_coch - 0.05
            d_coch = D * 0.76
            y_coch_c = y_frente + 0.5 * d_coch + 0.35
            h_coch = h_piso * 0.94
            reg(self.caja(f"{n}_piso_cochera", tam=(w_coch + 0.3, d_coch + 2.4, 0.06),
                          pos=(x_coch_c, y_coch_c - 0.9, z0 + 0.01), mat=m_asfalto, bisel=0.01))
            reg(self.caja(f"{n}_muro_coch_der", tam=(0.28, d_coch, h_coch),
                          pos=(x_der + w_coch - 0.20, y_coch_c, z0), mat=m_piedra, bisel=0.012))
            reg(self.caja(f"{n}_muro_coch_fondo", tam=(w_coch, 0.28, h_coch),
                          pos=(x_coch_c, y_coch_c + 0.5 * d_coch - 0.14, z0), mat=m_muro, bisel=0.012))
            reg(self.caja(f"{n}_losa_cochera", tam=(w_coch + 0.55, d_coch + 0.65, 0.28),
                          pos=(x_coch_c, y_coch_c, z0 + h_coch), mat=m_concreto, bisel=0.016))
            # Portón arquitectónico ranurado de madera/aluminio + plafón cálido
            y_porton = y_coch_c - 0.5 * d_coch + 0.22
            for ipan in range(5):
                reg(self.caja(f"{n}_porton_panel_{ipan}", tam=(w_coch - 0.55, 0.08, (h_coch - 0.35) / 5.0 - 0.025),
                              pos=(x_coch_c, y_porton, z0 + 0.06 + ipan * ((h_coch - 0.35) / 5.0)),
                              mat=m_madera_osc if es_tejado else m_madera, bisel=0.008))
            reg(self.caja(f"{n}_led_cochera", tam=(w_coch - 0.9, 0.08, 0.03),
                          pos=(x_coch_c, y_porton - 0.22, z0 + h_coch - 0.02), mat=m_led))

        # ---- Chimenea esbelta de piedra volcánica
        if chimenea:
            h_chim = (z_cumbre_muros - z0) + (2.45 if es_tejado else 1.25)
            x_ch = x_izq + 0.22
            y_ch = oy + 0.18 * D
            reg(self.caja(f"{n}_chimenea_tiro", tam=(0.78, 1.05, h_chim),
                          pos=(x_ch, y_ch, z0), mat=m_piedra, bisel=0.018))
            reg(self.caja(f"{n}_chimenea_remate", tam=(0.92, 1.18, 0.10),
                          pos=(x_ch, y_ch, z0 + h_chim), mat=m_marco, bisel=0.01))

        # ---- Alberca / espejo de agua con deck de madera y camastros
        if alberca:
            w_pool = min(6.2, W * 0.54)
            d_pool = 3.1
            x_pool = ox + (2.85 if w_coch > 0 else 2.2)
            y_pool = y_frente - 2.95
            # Deck de madera junto a la alberca
            reg(self.caja(f"{n}_deck_alberca", tam=(w_pool + 2.4, d_pool + 1.5, 0.09),
                          pos=(x_pool - 0.35, y_pool, z0 + 0.01), mat=m_madera, bisel=0.012))
            # Brocal perimetral de travertino + vaso azul + agua cristalina + luz subacuática
            h_brocal = 0.20
            g_br = 0.26
            for nom_b, tb_x, tb_y, pb_x, pb_y in (
                ("f", w_pool + 2 * g_br, g_br, x_pool, y_pool - 0.5 * d_pool - 0.5 * g_br),
                ("a", w_pool + 2 * g_br, g_br, x_pool, y_pool + 0.5 * d_pool + 0.5 * g_br),
                ("i", g_br, d_pool, x_pool - 0.5 * w_pool - 0.5 * g_br, y_pool),
                ("d", g_br, d_pool, x_pool + 0.5 * w_pool + 0.5 * g_br, y_pool),
            ):
                reg(self.caja(f"{n}_pool_brocal_{nom_b}", tam=(tb_x, tb_y, h_brocal),
                              pos=(pb_x, pb_y, z0 + 0.04), mat=m_travertino, bisel=0.012))
            reg(self.caja(f"{n}_pool_fondo", tam=(w_pool, d_pool, 0.06),
                          pos=(x_pool, y_pool, z0 + 0.05), mat=m_pool_int))
            reg(self.caja(f"{n}_pool_luz", tam=(w_pool * 0.72, 0.06, 0.05),
                          pos=(x_pool, y_pool + 0.5 * d_pool - 0.06, z0 + 0.11), mat=m_luz_pool))
            reg(self.caja(f"{n}_pool_agua", tam=(w_pool - 0.02, d_pool - 0.02, 0.05),
                          pos=(x_pool, y_pool, z0 + 0.165), mat=m_agua))
            # 2 camastros de diseño junto al agua
            for icam in range(2):
                xc_m = x_pool - 0.5 * w_pool - 0.78
                yc_m = y_pool - 0.65 + icam * 1.35
                reg(self.caja(f"{n}_camastro_base_{icam + 1}", tam=(0.72, 1.85, 0.18),
                              pos=(xc_m, yc_m, z0 + 0.10), mat=m_madera_osc, bisel=0.01))
                reg(self.caja(f"{n}_camastro_colchon_{icam + 1}", tam=(0.66, 1.32, 0.08),
                              pos=(xc_m, yc_m - 0.22, z0 + 0.28), mat=m_tela, bisel=0.02))
                reg(self.caja(f"{n}_camastro_respaldo_{icam + 1}", tam=(0.66, 0.52, 0.08),
                              pos=(xc_m, yc_m + 0.62, z0 + 0.44), rot=(28, 0, 0), mat=m_tela, bisel=0.02, centro=True))

        # ---- Paisajismo orgánico (árboles esculturales multicapa y setos vivos)
        if jardin:
            def plantar_arbol(nom_a: str, ax: float, ay: float, escala_a: float = 1.0, sem: int = 7):
                ha = 3.8 * escala_a
                est_tr = [
                    ((ax, ay, z0), 0.18 * escala_a, 0.18 * escala_a),
                    ((ax + 0.05 * escala_a, ay - 0.03 * escala_a, z0 + 0.42 * ha), 0.12 * escala_a, 0.12 * escala_a),
                    ((ax - 0.04 * escala_a, ay + 0.04 * escala_a, z0 + 0.72 * ha), 0.06 * escala_a, 0.06 * escala_a),
                ]
                reg(self._tubo_anatomico(f"{n}_{nom_a}_tronco", est_tr, mat=m_tronco, seg=14, subdividir=1))
                for ic, (dx_c, dy_c, dz_c, rc, esc_c, mh) in enumerate((
                    (0.0, 0.0, 0.68 * ha, 1.15 * escala_a, (1.15, 1.10, 0.88), m_hoja1),
                    (-0.52 * escala_a, -0.25 * escala_a, 0.60 * ha, 0.82 * escala_a, (1.1, 1.0, 0.85), m_hoja2),
                    (0.48 * escala_a, 0.28 * escala_a, 0.64 * ha, 0.86 * escala_a, (1.05, 1.12, 0.82), m_hoja1),
                    (0.08 * escala_a, -0.18 * escala_a, 0.86 * ha, 0.76 * escala_a, (1.0, 1.0, 0.85), m_hoja2),
                )):
                    copa = self.esfera(f"{n}_{nom_a}_copa_{ic + 1}", radio=rc,
                                       pos=(ax + dx_c, ay + dy_c, z0 + dz_c),
                                       escala=esc_c, mat=mh, seg=20, ruido=0.10, semilla=sem + ic)
                    self.subdividir(copa, niveles=1)
                    reg(copa)

            plantar_arbol("arbol_izq", x_izq - 1.85, y_frente - 1.55, escala_a=1.08, sem=11)
            plantar_arbol("arbol_fondo_izq", x_izq - 1.65, y_atras + 1.10, escala_a=1.22, sem=23)
            plantar_arbol("arbol_der", x_der + w_coch + 1.35, y_atras - 0.6, escala_a=0.98, sem=37)

            # Setos verdes frente al plinto izquierdo
            for iseto in range(5):
                xs = x_izq + 0.75 + iseto * 0.72
                if xs < ox - 1.55:
                    arb = self.esfera(f"{n}_seto_{iseto + 1}", radio=0.42,
                                      pos=(xs, y_frente - 0.62, z0 + 0.28),
                                      escala=(1.15, 0.92, 0.74), mat=m_hoja2, seg=16, ruido=0.09, semilla=50 + iseto)
                    reg(arb)

        self.es_arquitectura = True
        return {
            "partes": partes,
            "estilo": est,
            "pisos": n_pisos,
            # Medidas internas para agregar cimentación, estructura e instalaciones (casa_completa).
            "geometria": {"centro": (ox, oy), "ancho": W, "fondo": D, "z_terreno": z0, "z_piso": z_pb,
                          "h_piso": h_piso, "esp_losa": esp_losa, "esp_muro": esp_muro, "es_tejado": es_tejado,
                          "z_azotea": z_cumbre_muros},
            "dimensiones_casa": (W + w_coch, D, z_cumbre_muros - z0),
            "puntos": {
                "entrada": (ox, y_frente, z_pb),
                "azotea": (ox, oy, z_cumbre_muros),
                "jardin": (ox, y_frente - 2.5, z0),
            },
        }

    # ------------------------------------------------------------------ Casa completa estilo BIM (2026-11-29)
    _CAT_POR_NOMBRE = (
        ("terreno", ("solar", "pasto", "bordillo", "arbol", "seto", "camino", "laja", "tronco", "copa", "jardin", "pavimento")),
        ("cimentacion", ("plinto", "zocalo", "zapata", "dado", "contratrabe", "plantilla")),
        ("instalaciones", ("hidraulica", "sanitaria", "electrica", "gas_", "tinaco", "calentador", "registro", "bajante")),
        ("estructura", ("losa", "columna", "trabe", "viga")),
        ("carpinteria", ("vid", "ventana", "puerta", "marco", "cancel", "manija", "poste", "barandal", "persiana")),
        ("techo", ("techo", "faldon", "cumbrera", "alero", "azotea", "pretil", "domo")),
        ("muros", ("muro", "pared", "fachada", "nucleo", "tabique", "dintel", "antepecho")),
        ("escalera", ("escalon", "escalera", "huella")),
        ("exterior", ("alberca", "pool", "agua", "cochera", "pergola", "portico", "balcon", "chimenea")),
        ("iluminacion", ("luz", "led", "arbotante")),
    )

    def _categoria_de(self, nombre: str) -> str:
        t = str(nombre or "").lower()
        for cat, claves in self._CAT_POR_NOMBRE:
            if any(k in t for k in claves):
                return cat
        return "fachada"

    def casa_completa(self, nombre: str = "residencia", estilo: str = "moderna", pisos: int = 2,
                      ancho: float = 12.0, fondo: float = 9.2, alberca: bool = True, cochera: bool = True,
                      balcon: bool = True, jardin: bool = True, chimenea: bool = False,
                      color_muro: str = "#F2EFE9", color_acento: str = "#353940", color_madera: str = "#7E5132",
                      color_techo: str = "#2B3038", instalaciones: bool = True, cimentacion: bool = True,
                      estructura: bool = True, pos=(0, 0, 0)) -> dict[str, Any]:
        """Casa COMPLETA como proyecto ejecutivo: la fachada/acabados de kit.casa + cimentación (zapatas aisladas,
        dados y contratrabes bajo el terreno), estructura (columnas y trabes por nivel), escalera interior, muros
        divisorios e instalaciones (hidráulica azul, sanitaria verde, eléctrica amarilla, gas naranja, tinaco).
        Cada objeto lleva ob["categoria"] para la vista BIM: terreno, cimentacion, estructura, muros, fachada,
        carpinteria, escalera, techo, instalaciones, exterior, iluminacion."""
        base = self.casa(nombre, estilo=estilo, pisos=pisos, ancho=ancho, fondo=fondo, alberca=alberca, cochera=cochera,
                         balcon=balcon, jardin=jardin, chimenea=chimenea, color_muro=color_muro, color_acento=color_acento,
                         color_madera=color_madera, color_techo=color_techo, pos=pos)
        g = base["geometria"]
        n = re.sub(r"[^a-zA-Z0-9_]+", "_", str(nombre or "casa").strip())[:24] or "casa"
        ox, oy = g["centro"]
        W, D, z0, z_pb = g["ancho"], g["fondo"], g["z_terreno"], g["z_piso"]
        hp, el, em, z_az = g["h_piso"], g["esp_losa"], g["esp_muro"], g["z_azotea"]
        n_p = int(base["pisos"])
        nuevas: list[str] = []

        def reg(ob, cat):
            if ob is not None:
                ob["categoria"] = cat
                nuevas.append(ob.name)
            return ob

        m_conc = self.mat(f"{n}_m_estructura", "#A7ACB2", "piedra", rugosidad=0.8)
        m_cim = self.mat(f"{n}_m_cimentacion", "#857B6E", "piedra", rugosidad=0.9)
        m_tab = self.mat(f"{n}_m_tabique", "#E9E4DA", "piedra", rugosidad=0.85)
        m_hid = self.mat(f"{n}_m_hidraulica", "#1E6FD9", "plastico", rugosidad=0.35)
        m_san = self.mat(f"{n}_m_sanitaria", "#2E9E5B", "plastico", rugosidad=0.4)
        m_ele = self.mat(f"{n}_m_electrica", "#F2C318", "plastico", rugosidad=0.4)
        m_gas = self.mat(f"{n}_m_gas", "#F28C28", "acero", rugosidad=0.35)
        m_tin = self.mat(f"{n}_m_tinaco", "#202226", "plastico", rugosidad=0.5)

        # Retícula estructural (ejes a ~4 m, columnas metidas en el paño interior de los muros)
        x0, x1 = ox - W / 2 + em + 0.18, ox + W / 2 - em - 0.18
        y0, y1 = oy - D / 2 + em + 0.18, oy + D / 2 - em - 0.18
        nx = max(2, int(round(W / 4.0)) + 1)
        ny = max(2, int(round(D / 4.0)) + 1)
        xs = [x0 + (x1 - x0) * i / (nx - 1) for i in range(nx)]
        ys = [y0 + (y1 - y0) * j / (ny - 1) for j in range(ny)]
        lado_col = 0.35

        if cimentacion:
            z_desplante = z0 - 1.5
            for i, x in enumerate(xs):
                for j, y in enumerate(ys):
                    reg(self.caja(f"{n}_zapata_{i}_{j}", tam=(1.4, 1.4, 0.4), pos=(x, y, z_desplante), mat=m_cim, bisel=0.02), "cimentacion")
                    reg(self.caja(f"{n}_dado_{i}_{j}", tam=(0.5, 0.5, z_pb - z_desplante - 0.4), pos=(x, y, z_desplante + 0.4), mat=m_cim), "cimentacion")
            for j, y in enumerate(ys):   # contratrabes en X
                for i in range(nx - 1):
                    reg(self.caja(f"{n}_contratrabe_x_{i}_{j}", tam=(xs[i + 1] - xs[i], 0.3, 0.6), pos=((xs[i] + xs[i + 1]) / 2, y, z0 - 0.7), mat=m_cim), "cimentacion")
            for i, x in enumerate(xs):   # contratrabes en Y
                for j in range(ny - 1):
                    reg(self.caja(f"{n}_contratrabe_y_{i}_{j}", tam=(0.3, ys[j + 1] - ys[j], 0.6), pos=(x, (ys[j] + ys[j + 1]) / 2, z0 - 0.7), mat=m_cim), "cimentacion")
            reg(self.caja(f"{n}_plantilla", tam=(W + 1.0, D + 1.0, 0.06), pos=(ox, oy, z_desplante - 0.06), mat=m_cim), "cimentacion")

        if estructura:
            for k in range(n_p):
                zk = z_pb + k * (hp + el)
                for i, x in enumerate(xs):
                    for j, y in enumerate(ys):
                        reg(self.caja(f"{n}_columna_{i}_{j}_n{k + 1}", tam=(lado_col, lado_col, hp), pos=(x, y, zk), mat=m_conc), "estructura")
                z_tr = zk + hp - 0.5
                for j, y in enumerate(ys):
                    reg(self.caja(f"{n}_trabe_x_{j}_n{k + 1}", tam=(x1 - x0, 0.3, 0.5), pos=(ox, y, z_tr), mat=m_conc), "estructura")
                for i, x in enumerate(xs):
                    reg(self.caja(f"{n}_trabe_y_{i}_n{k + 1}", tam=(0.3, y1 - y0, 0.5), pos=(x, oy, z_tr), mat=m_conc), "estructura")

        # Muros divisorios interiores (tabique con paso de puerta) por nivel
        for k in range(n_p):
            zk = z_pb + k * (hp + el)
            ym = oy + D * 0.08
            hueco = 1.0
            reg(self.caja(f"{n}_tabique_a_n{k + 1}", tam=((x1 - x0) / 2 - hueco / 2, 0.12, hp - 0.05), pos=(x0 + ((x1 - x0) / 2 - hueco / 2) / 2, ym, zk), mat=m_tab), "muros")
            reg(self.caja(f"{n}_tabique_b_n{k + 1}", tam=((x1 - x0) / 2 - hueco / 2, 0.12, hp - 0.05), pos=(x1 - ((x1 - x0) / 2 - hueco / 2) / 2, ym, zk), mat=m_tab), "muros")
            reg(self.caja(f"{n}_tabique_c_n{k + 1}", tam=(0.12, (y1 - ym), hp - 0.05), pos=(ox + 0.8, (ym + y1) / 2, zk), mat=m_tab), "muros")

        # Escalera interior de un tramo por nivel (huella 28 cm)
        if n_p > 1:
            sube = hp + el
            n_esc = max(12, int(round(sube / 0.18)))
            peralte, huella = sube / n_esc, 0.28
            xe, ye0 = x0 + 0.75, y1 - 0.2
            for k in range(n_p - 1):
                zk = z_pb + k * sube
                for s in range(n_esc):
                    reg(self.caja(f"{n}_escalon_n{k + 1}_{s}", tam=(1.0, huella, peralte * (s + 1)), pos=(xe, ye0 - huella * (s + 0.5), zk), mat=m_conc), "escalera")

        if instalaciones:
            # Hidráulica: toma desde la calle → subida al tinaco → bajada y ramales bajo cada losa
            xh, yh = x1 - 0.5, y1 - 0.45
            reg(self.conectar(f"{n}_hidraulica_toma", (xh, oy - D / 2 - 3.0, z0 - 0.4), (xh, yh, z0 - 0.4), radio=0.035, mat=m_hid), "instalaciones")
            reg(self.conectar(f"{n}_hidraulica_subida", (xh, yh, z0 - 0.4), (xh, yh, z_az + 1.6), radio=0.035, mat=m_hid), "instalaciones")
            reg(self.cilindro(f"{n}_tinaco", radio=0.6, alto=1.4, pos=(xh - 0.9, yh - 0.6, z_az + 0.3), mat=m_tin, lados=32), "instalaciones")
            reg(self.caja(f"{n}_tinaco_base", tam=(1.6, 1.6, 0.3), pos=(xh - 0.9, yh - 0.6, z_az), mat=m_conc), "instalaciones")
            for k in range(n_p):
                zr = z_pb + k * (hp + el) + hp - 0.15
                reg(self.conectar(f"{n}_hidraulica_ramal_x_n{k + 1}", (xh, yh, zr), (x0 + 0.6, yh, zr), radio=0.022, mat=m_hid), "instalaciones")
                reg(self.conectar(f"{n}_hidraulica_ramal_y_n{k + 1}", (x0 + 0.6, yh, zr), (x0 + 0.6, y0 + 0.8, zr), radio=0.022, mat=m_hid), "instalaciones")
            # Sanitaria: bajante desde la azotea → registro → albañal a la calle
            xs_, ys_ = x1 - 1.4, y1 - 0.45
            reg(self.conectar(f"{n}_sanitaria_bajante", (xs_, ys_, z_az + 0.4), (xs_, ys_, z0 - 1.1), radio=0.06, mat=m_san), "instalaciones")
            reg(self.caja(f"{n}_registro_sanitario", tam=(0.6, 0.6, 0.6), pos=(xs_, oy - D / 2 - 1.2, z0 - 1.2), mat=m_cim), "instalaciones")
            reg(self.conectar(f"{n}_sanitaria_albanal", (xs_, ys_, z0 - 1.1), (xs_, oy - D / 2 - 1.2, z0 - 0.9), radio=0.06, mat=m_san), "instalaciones")
            for k in range(n_p):
                zr = z_pb + k * (hp + el) + 0.05
                reg(self.conectar(f"{n}_sanitaria_ramal_n{k + 1}", (xs_, ys_, zr), (ox, ys_, zr - 0.08), radio=0.04, mat=m_san), "instalaciones")
            # Eléctrica: acometida → centro de carga → circuitos perimetrales bajo cada losa
            xe_, ye_ = x0 + 0.3, oy - D / 2 + 0.6
            reg(self.conectar(f"{n}_electrica_acometida", (xe_, oy - D / 2 - 2.5, z0 + 2.6), (xe_, ye_, z_pb + 1.6), radio=0.018, mat=m_ele), "instalaciones")
            reg(self.caja(f"{n}_electrica_centro_carga", tam=(0.4, 0.12, 0.55), pos=(xe_, ye_, z_pb + 1.3), mat=m_ele), "instalaciones")
            reg(self.conectar(f"{n}_electrica_vertical", (xe_, ye_, z_pb + 1.6), (xe_, ye_, z_az - 0.2), radio=0.016, mat=m_ele), "instalaciones")
            for k in range(n_p):
                ze = z_pb + k * (hp + el) + hp - 0.3
                esquinas = [(x0 + 0.3, y0 + 0.3), (x1 - 0.3, y0 + 0.3), (x1 - 0.3, y1 - 0.3), (x0 + 0.3, y1 - 0.3), (x0 + 0.3, y0 + 0.3)]
                for e in range(4):
                    a, b = esquinas[e], esquinas[e + 1]
                    reg(self.conectar(f"{n}_electrica_circuito_n{k + 1}_{e}", (a[0], a[1], ze), (b[0], b[1], ze), radio=0.014, mat=m_ele), "instalaciones")
            # Gas: tanque/medidor al fondo → cocina en planta baja
            reg(self.conectar(f"{n}_gas_linea", (x0 + 0.4, y1 + 1.2, z_pb + 0.4), (x0 + 0.4, y1 - 0.4, z_pb + 0.4), radio=0.02, mat=m_gas), "instalaciones")
            reg(self.conectar(f"{n}_gas_cocina", (x0 + 0.4, y1 - 0.4, z_pb + 0.4), (ox - 1.5, y1 - 0.4, z_pb + 0.4), radio=0.02, mat=m_gas), "instalaciones")

        # Etiqueta las piezas de la fachada original por su nombre
        for nom in base["partes"]:
            ob = self._bpy.data.objects.get(nom)
            if ob is not None and "categoria" not in ob:
                ob["categoria"] = self._categoria_de(nom)
        self.es_arquitectura = True
        self.es_edificio = True
        conteo: dict[str, int] = {}
        for nom in base["partes"] + nuevas:
            ob = self._bpy.data.objects.get(nom)
            if ob is not None:
                conteo[str(ob.get("categoria", "fachada"))] = conteo.get(str(ob.get("categoria", "fachada")), 0) + 1
        base["partes"] = base["partes"] + nuevas
        base["categorias"] = conteo
        base["reticula"] = {"ejes_x": len(xs), "ejes_y": len(ys)}
        base["area_construida_m2"] = round(W * D * n_p, 1)
        return base

    # ------------------------------------------------------------------ Patrones y operaciones
    def _copiar(self, ob, suffix: str):
        copia = ob.copy()
        if ob.data is not None:
            copia.data = ob.data.copy()
        copia.name = f"{ob.name}_{suffix}"[:60]
        self.registrar(copia)
        return copia

    def patron_circular(self, obj_o_fn, n: int = 6, centro=(0, 0, 0), radio: float = 0.0,
                        eje: str = "Z", rotar_items: bool = True) -> list[Any]:
        cantidad = max(1, min(64, int(n)))
        cx, cy, cz = _vec3(centro)
        r = float(radio)
        axis = str(eje or "Z").upper()
        base_obj = None if callable(obj_o_fn) else self._resolver_obj(obj_o_fn)
        if not callable(obj_o_fn) and base_obj is None:
            raise ValueError("No se encontró el objeto %r para patron_circular." % (obj_o_fn,))
        creados = []
        for i in range(cantidad):
            ang = 2 * math.pi * i / cantidad
            if callable(obj_o_fn):
                ob = obj_o_fn(i, math.degrees(ang))
                if ob is None:
                    continue
                self.registrar(ob)
            else:
                ob = base_obj if i == 0 else self._copiar(base_obj, str(i + 1))
            if axis == "Y":
                px, py, pz = cx + r * math.cos(ang), cy, cz + r * math.sin(ang)
                if not callable(obj_o_fn):
                    ob.location = (px, py, pz)
                    if rotar_items:
                        ob.rotation_euler[1] += ang
            elif axis == "X":
                px, py, pz = cx, cy + r * math.cos(ang), cz + r * math.sin(ang)
                if not callable(obj_o_fn):
                    ob.location = (px, py, pz)
                    if rotar_items:
                        ob.rotation_euler[0] += ang
            else:
                px, py, pz = cx + r * math.cos(ang), cy + r * math.sin(ang), cz
                if not callable(obj_o_fn):
                    ob.location = (px, py, pz)
                    if rotar_items:
                        ob.rotation_euler[2] += ang
            creados.append(ob)
        return creados

    def patron_lineal(self, obj, n: int = 4, paso=(0.05, 0, 0)) -> list[Any]:
        obj = self._resolver_obj(obj)
        if obj is None:
            raise ValueError("Objeto inválido en patron_lineal.")
        cantidad = max(1, min(64, int(n)))
        dx, dy, dz = _vec3(paso)
        base = tuple(obj.location)
        salida = [obj]
        for i in range(1, cantidad):
            c = self._copiar(obj, str(i + 1))
            c.location = (base[0] + dx * i, base[1] + dy * i, base[2] + dz * i)
            salida.append(c)
        return salida

    def espejo(self, obj, eje: str = "X", aplicar: bool = True):
        obj = self._resolver_obj(obj)
        if obj is None:
            raise ValueError("Objeto inválido en espejo.")
        c = self._copiar(obj, f"espejo_{eje}")
        ax = str(eje or "X").upper()
        loc = list(c.location)
        rot = list(c.rotation_euler)
        if ax == "Y":
            loc[1] = -loc[1]
            c.scale[1] *= -1
            rot[0] = -rot[0]
            rot[2] = -rot[2]
        elif ax == "Z":
            loc[2] = -loc[2]
            c.scale[2] *= -1
        else:
            loc[0] = -loc[0]
            c.scale[0] *= -1
            rot[1] = -rot[1]
            rot[2] = -rot[2]
        c.location = tuple(loc)
        c.rotation_euler = tuple(rot)
        if aplicar and c.type == "MESH":
            import bmesh
            bpy = self._bpy
            bpy.context.view_layer.update()
            bm = bmesh.new()
            bm.from_mesh(c.data)
            for v in bm.verts:
                if ax == "Y":
                    v.co.y = -v.co.y
                elif ax == "Z":
                    v.co.z = -v.co.z
                else:
                    v.co.x = -v.co.x
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            bm.to_mesh(c.data)
            bm.free()
            c.scale = (abs(c.scale[0]), abs(c.scale[1]), abs(c.scale[2]))
        return c

    def booleana(self, destino, cortador, operacion: str = "DIFFERENCE",
                 aplicar: bool = True, eliminar_cortador: bool = True):
        bpy = self._bpy
        destino = self._resolver_obj(destino)
        cortador = self._resolver_obj(cortador)
        if destino is None or cortador is None or destino.type != "MESH" or cortador.type != "MESH":
            return destino
        mod = destino.modifiers.new("Bool_" + cortador.name[:24], "BOOLEAN")
        mod.operation = str(operacion or "DIFFERENCE").upper()
        mod.object = cortador
        try:
            mod.solver = "EXACT"
        except Exception:  # noqa: BLE001
            pass
        if aplicar:
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            try:
                me_eval = bpy.data.meshes.new_from_object(destino.evaluated_get(dg))
                vieja = destino.data
                mats = list(vieja.materials)
                destino.modifiers.remove(mod)
                destino.data = me_eval
                for m in mats:
                    if m not in list(me_eval.materials):
                        me_eval.materials.append(m)
                bpy.data.meshes.remove(vieja)
            except Exception:  # noqa: BLE001
                pass
        if eliminar_cortador:
            self._quitar(cortador, reemplazo=None)
        else:
            cortador.hide_render = True
            cortador.display_type = "WIRE"
        return destino

    def unir(self, nombre: str, objetos: list[Any]):
        import bmesh
        import bpy
        planos: list[Any] = []
        for item in (objetos or []):
            if isinstance(item, (list, tuple)):
                planos.extend(item)
            else:
                planos.append(item)
        mallas = []
        vistos = set()
        for item in planos:
            ob = self._resolver_obj(item)
            if ob is not None and getattr(ob, "type", "") == "MESH" and ob.name not in vistos:
                vistos.add(ob.name)
                mallas.append(ob)
        if not mallas:
            return None
        if len(mallas) == 1:
            mallas[0].name = str(nombre)[:60]
            return mallas[0]
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        bm = bmesh.new()
        mats = []
        base_inv = mallas[0].matrix_world.inverted()
        for idx, ob in enumerate(mallas):
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            if me is None:
                continue
            mat_rel = base_inv @ ob.matrix_world
            offset_verts = len(bm.verts)
            # 2026-11-24: los materiales de la malla EVALUADA son copias temporales del depsgraph; guardarlos en la
            # malla nueva reventaba Blender 5.3 (EXCEPTION_ACCESS_VIOLATION) en el siguiente update. Se usa .original.
            mats_ob = [(m.original if m is not None else None) for m in me.materials]
            for m in mats_ob:
                if m is not None and m not in mats:
                    mats.append(m)
            for v in me.vertices:
                bm.verts.new(mat_rel @ v.co)
            bm.verts.ensure_lookup_table()
            for poly in me.polygons:
                try:
                    face = bm.faces.new([bm.verts[offset_verts + vi] for vi in poly.vertices])
                    if mats_ob and poly.material_index < len(mats_ob):
                        m_obj = mats_ob[poly.material_index]
                        if m_obj in mats:
                            face.material_index = mats.index(m_obj)
                except ValueError:
                    continue
            ev.to_mesh_clear()
        me_out = bpy.data.meshes.new(str(nombre)[:60])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.to_mesh(me_out)
        bm.free()
        for m in mats:
            me_out.materials.append(m)
        nuevo = bpy.data.objects.new(str(nombre)[:60], me_out)
        nuevo.matrix_world = mallas[0].matrix_world
        self.registrar(nuevo)
        for ob in mallas:
            self._quitar(ob, reemplazo=nuevo)
        for item in planos:  # referencias del script a los originales → apuntan al objeto unido
            if not isinstance(item, str) and item is not None and id(item) not in self._reemplazos:
                self._reemplazos[id(item)] = (item, nuevo)
        return nuevo

    # ------------------------------------------------------------------ Herramientas avanzadas de Pasada 2 (2026-11-25)
    def prisma_trapecio(self, nombre: str, tam_base=(0.1, 0.1), tam_top=(0.07, 0.08),
                        alto: float = 0.1, desplazamiento_top=(0.0, 0.0),
                        pos=(0, 0, 0), rot=(0, 0, 0), mat=None, bisel: float = 0.002,
                        centro: bool = False):
        """Prisma trapezoidal / placa biselada (armaduras, hombreras, pechos mecha, cabinas, carenados)."""
        import bmesh
        bx, by = max(1e-4, float(tam_base[0])) * 0.5, max(1e-4, float(tam_base[1])) * 0.5
        tx, ty = max(1e-4, float(tam_top[0])) * 0.5, max(1e-4, float(tam_top[1])) * 0.5
        dx, dy = float(desplazamiento_top[0]), float(desplazamiento_top[1])
        h = max(1e-4, float(alto))
        z0, z1 = (-h * 0.5, h * 0.5) if centro else (0.0, h)
        bm = bmesh.new()
        v0 = bm.verts.new((-bx, -by, z0))
        v1 = bm.verts.new((bx, -by, z0))
        v2 = bm.verts.new((bx, by, z0))
        v3 = bm.verts.new((-bx, by, z0))
        v4 = bm.verts.new((-tx + dx, -ty + dy, z1))
        v5 = bm.verts.new((tx + dx, -ty + dy, z1))
        v6 = bm.verts.new((tx + dx, ty + dy, z1))
        v7 = bm.verts.new((-tx + dx, ty + dy, z1))
        for cara in ((v0, v3, v2, v1), (v4, v5, v6, v7), (v0, v1, v5, v4),
                     (v1, v2, v6, v5), (v2, v3, v7, v6), (v3, v0, v4, v7)):
            bm.faces.new(cara)
        ob = self._desde_bm(nombre, bm, pos=pos, rot=rot, mat=mat, centro=centro, suave=False)
        if bisel and float(bisel) > 1e-5:
            lim = min(bx, by, tx, ty, h * 0.5) * 0.6
            self.biselar(ob, ancho=min(float(bisel), max(1e-4, lim)), segmentos=2)
        return ob

    def simetria_x(self, objetos: list[Any], sufijo: str = "_sim") -> list[Any]:
        """Duplica y espeja limpiamente un subensamblaje completo respecto al plano X=0 con normales corregidas."""
        import bmesh
        import bpy
        from mathutils import Matrix
        lista = objetos if isinstance(objetos, (list, tuple)) else [objetos]
        clones: list[Any] = []
        mat_flip = Matrix.Scale(-1.0, 4, (1.0, 0.0, 0.0))
        for item in lista:
            ob = self._resolver_obj(item)
            if ob is None or getattr(ob, "type", "") != "MESH" or ob.data is None:
                continue
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            ev = ob.evaluated_get(dg)
            me_ev = ev.to_mesh()
            if me_ev is None:
                continue
            bm = bmesh.new()
            bm.from_mesh(me_ev)
            mats_orig = [m.original for m in me_ev.materials if m is not None]
            ev.to_mesh_clear()
            m_world_flip = mat_flip @ ob.matrix_world
            bmesh.ops.transform(bm, matrix=m_world_flip, verts=bm.verts[:])
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            nom_nuevo = (ob.name + sufijo)[:60]
            if "_izq" in ob.name:
                nom_nuevo = ob.name.replace("_izq", "_der")[:60]
            elif "_der" in ob.name:
                nom_nuevo = ob.name.replace("_der", "_izq")[:60]
            me_out = bpy.data.meshes.new(nom_nuevo)
            bm.to_mesh(me_out)
            bm.free()
            for m in mats_orig:
                me_out.materials.append(m)
            nuevo = bpy.data.objects.new(nom_nuevo, me_out)
            self.registrar(nuevo)
            self.suavizar(nuevo, 40.0)
            clones.append(nuevo)
        return clones

    def grupo(self, nombre: str, objetos: list[Any]):
        """Agrupa objetos bajo un Empty nombrado para mantener el .blend limpio por subensamblajes."""
        import bpy
        vivos = [self._resolver_obj(o) for o in (objetos or [])]
        vivos = [o for o in vivos if o is not None]
        if not vivos:
            return None
        emp = bpy.data.objects.new(str(nombre)[:60], None)
        emp.empty_display_type = "PLAIN_AXES"
        emp.empty_display_size = 0.04
        bpy.context.scene.collection.objects.link(emp)
        bpy.context.view_layer.update()
        inv = emp.matrix_world.inverted()
        for ob in vivos:
            mw = ob.matrix_world.copy()
            ob.parent = emp
            ob.matrix_parent_inverse = inv
            ob.matrix_world = mw
        self.objetos.append(emp)
        self._por_nombre[emp.name.casefold()] = emp
        return emp

    def remesh_organico(self, nombre: str, objetos: list[Any], voxel_size: float = 0.004,
                        suavizado: int = 2, mat=None):
        """Fusiona un grupo de formas orgánicas en una sola malla esculpida continua sin costuras (hasta 2M polígonos)."""
        unido = self.unir(nombre, objetos)
        if unido is None:
            return None
        try:
            vs = max(0.00015, float(voxel_size))
            # Guarda de seguridad para no superar 2,000,000 polígonos en Voxel Remesh
            dims = list(getattr(unido, "dimensions", (0.2, 0.2, 0.2)))
            area_est = 2.0 * (dims[0] * dims[1] + dims[1] * dims[2] + dims[0] * dims[2])
            if area_est > 1e-6:
                vs_min_seguro = math.sqrt(area_est / float(MAX_POLIGONOS_SOPORTADOS * 0.85))
                if vs < vs_min_seguro:
                    vs = vs_min_seguro
                    self.avisos.append("remesh_organico(): ajusté voxel_size=%.5f m para respetar tope de 2M polígonos" % vs)
            mod_r = unido.modifiers.new("RemeshOrganico", "REMESH")
            mod_r.mode = "VOXEL"
            mod_r.voxel_size = vs
            mod_r.use_smooth_shade = True
            mod_s = unido.modifiers.new("SuavizadoOrganico", "CORRECTIVE_SMOOTH")
            mod_s.iterations = max(1, min(16, int(suavizado) * 3))
            mod_s.factor = 0.65
        except Exception as exc:  # noqa: BLE001
            self.avisos.append("remesh_organico(): %s" % str(exc)[:100])
        if mat is not None:
            self._aplicar_mat(unido, mat)
        return unido

    def contar_poligonos(self, objetos: list[Any] | None = None) -> tuple[int, int]:
        """Devuelve (vertices_evaluados, poligonos_evaluados) reales con modificadores aplicados."""
        import bpy
        lista = self.objetos if objetos is None else (objetos if isinstance(objetos, (list, tuple)) else [objetos])
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        n_v, n_p = 0, 0
        for item in lista:
            ob = self._resolver_obj(item)
            if ob is None or getattr(ob, "type", "") != "MESH" or ob.hide_render:
                continue
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            if me is not None:
                n_v += len(me.vertices)
                n_p += len(me.polygons)
                ev.to_mesh_clear()
        return n_v, n_p

    def desplazar_relieve(self, ob, fuerza: float = 0.0005, escala: float = 0.015,
                          tipo: str = "CLOUDS", nivel_subdiv: int = 0):
        """Aplica micro-relieve geométrico 3D real (DISPLACE procedural) imprimible sobre mallas de alta densidad."""
        import bpy
        ob = self._resolver_obj(ob)
        if ob is None or getattr(ob, "type", "") != "MESH":
            return ob
        if int(nivel_subdiv or 0) > 0:
            self.subdividir(ob, niveles=int(nivel_subdiv))
        tipo_tex = str(tipo or "CLOUDS").strip().upper()
        if tipo_tex not in ("CLOUDS", "STUCCI", "VORONOI", "MUSGRAVE", "MARBLE", "WOOD", "DISTORTED_NOISE"):
            tipo_tex = "CLOUDS"
        tex = bpy.data.textures.new(f"MatickRelieve_{ob.name[:24]}", type=tipo_tex)
        if hasattr(tex, "noise_scale"):
            tex.noise_scale = max(0.0005, float(escala))
        if hasattr(tex, "noise_depth"):
            tex.noise_depth = 3
        mod = ob.modifiers.new("MicroRelieve", "DISPLACE")
        mod.texture = tex
        mod.texture_coords = "OBJECT"
        mod.strength = max(-0.05, min(0.05, float(fuerza)))
        mod.mid_level = 0.5
        return ob

    def densificar_escena(self, objetivo_poligonos: int = MAX_POLIGONOS_SOPORTADOS,
                          objetos: list[Any] | None = None, detalle_relieve: float = 0.0,
                          escala_relieve: float = 0.015, tipo_relieve: str = "CLOUDS",
                          proteger_duros: bool = True) -> dict[str, Any]:
        """Escala la densidad de malla bajo demanda hasta `objetivo_poligonos` (máx. 2,000,000) con Subsurf selectivo.

        Distribuye niveles Catmull-Clark/Simple respetando presupuesto global de RAM y evitando desbordes ×4,
        con opción de añadir micro-relieve geométrico real (DISPLACE) para escultura/impresión 8K.
        """
        import bpy
        objetivo = max(1000, min(MAX_POLIGONOS_SOPORTADOS, int(objetivo_poligonos)))
        techo_duro = int(objetivo * 1.03)
        fuente = self.objetos if objetos is None else (objetos if isinstance(objetos, (list, tuple)) else [objetos])
        mallas: list[Any] = []
        vistos: set[str] = set()
        for item in fuente:
            ob = self._resolver_obj(item)
            if ob is not None and getattr(ob, "type", "") == "MESH" and not ob.hide_render and ob.name not in vistos:
                if ob.data is not None and len(ob.data.polygons) > 0:
                    vistos.add(ob.name)
                    mallas.append(ob)
        if not mallas:
            return {"ok": False, "poligonos_antes": 0, "poligonos_despues": 0, "objetos_densificados": 0}

        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        estados: list[dict[str, Any]] = []
        total_actual = 0
        for ob in mallas:
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            n_eval = len(me.polygons) if me is not None else len(ob.data.polygons)
            if me is not None:
                ev.to_mesh_clear()
            sub_mod = next((m for m in ob.modifiers if m.type == "SUBSURF"), None)
            tiene_bevel = any(m.type == "BEVEL" for m in ob.modifiers)
            tiene_remesh = any(m.type == "REMESH" for m in ob.modifiers)
            dims = list(getattr(ob, "dimensions", (0.01, 0.01, 0.01)))
            vol_proxy = max(1e-9, dims[0] * dims[1] + dims[1] * dims[2] + dims[0] * dims[2])
            estados.append({
                "ob": ob,
                "polys": max(1, int(n_eval)),
                "sub_mod": sub_mod,
                "niveles": int(sub_mod.render_levels) if sub_mod is not None else 0,
                "es_duro": bool(proteger_duros and tiene_bevel and sub_mod is None),
                "tiene_remesh": tiene_remesh,
                "peso": vol_proxy,
            })
            total_actual += max(1, int(n_eval))

        polys_antes = total_actual
        if total_actual >= int(objetivo * 0.94):
            return {
                "ok": True, "objetivo": objetivo, "poligonos_antes": polys_antes,
                "poligonos_despues": total_actual, "objetos_densificados": 0,
            }

        # Priorizar piezas grandes/orgánicas primero y luego rellenar sin cruzar el techo de seguridad
        estados.sort(key=lambda e: (e["tiene_remesh"], e["es_duro"], -e["peso"], -e["polys"]))
        modificados: set[str] = set()
        for _ronda in range(6):
            progreso = False
            for est in estados:
                if total_actual >= int(objetivo * 0.96):
                    break
                if est["niveles"] >= 6 or est["tiene_remesh"]:
                    continue
                delta = est["polys"] * 3  # cada nivel de Subsurf cuadruplica caras (+3×)
                if total_actual + delta > techo_duro:
                    continue
                ob = est["ob"]
                mod = est["sub_mod"]
                if mod is None:
                    mod = ob.modifiers.new("SubsurfAltaRes", "SUBSURF")
                    mod.subdivision_type = "SIMPLE" if est["es_duro"] else "CATMULL_CLARK"
                    est["sub_mod"] = mod
                est["niveles"] += 1
                mod.levels = est["niveles"]
                mod.render_levels = est["niveles"]
                est["polys"] *= 4
                total_actual += delta
                modificados.add(ob.name)
                progreso = True
            if not progreso or total_actual >= int(objetivo * 0.96):
                break

        # Si el modelo sigue por debajo del objetivo por tener pocas piezas grandes, dividir la malla más grande con Subsurf exacto
        if total_actual < int(objetivo * 0.85):
            # Permitir incluso si una pieza grande lleva al objetivo (sin rebasar 2.08M)
            for est in estados:
                if est["niveles"] >= 6 or est["tiene_remesh"]:
                    continue
                delta = est["polys"] * 3
                if total_actual + delta <= int(MAX_POLIGONOS_SOPORTADOS * 1.04):
                    ob = est["ob"]
                    mod = est["sub_mod"] or ob.modifiers.new("SubsurfAltaRes", "SUBSURF")
                    if est["sub_mod"] is None:
                        mod.subdivision_type = "SIMPLE" if est["es_duro"] else "CATMULL_CLARK"
                        est["sub_mod"] = mod
                    est["niveles"] += 1
                    mod.levels = est["niveles"]
                    mod.render_levels = est["niveles"]
                    est["polys"] *= 4
                    total_actual += delta
                    modificados.add(ob.name)
                    if total_actual >= int(objetivo * 0.92):
                        break

        if float(detalle_relieve or 0.0) > 0.0:
            for est in estados:
                if est["ob"].name in modificados and not est["es_duro"] and est["polys"] >= 12000:
                    self.desplazar_relieve(
                        est["ob"], fuerza=float(detalle_relieve),
                        escala=float(escala_relieve), tipo=str(tipo_relieve), nivel_subdiv=0,
                    )

        n_v_fin, n_p_fin = self.contar_poligonos(mallas)
        return {
            "ok": True,
            "objetivo": objetivo,
            "poligonos_antes": polys_antes,
            "poligonos_despues": n_p_fin,
            "vertices_despues": n_v_fin,
            "objetos_densificados": len(modificados),
        }

    # ------------------------------------------------------------------ Primitivas componibles orgánicas / personaje (2026-11-25)
    def tubo_perfil(self, nombre: str, puntos: list, radios: list | float = 0.03,
                    escala_xy=(1.0, 1.0), mat=None, lados: int = 24,
                    tapas: bool = True, subdiv: int = 1):
        """Malla tubular suave a lo largo de una polilínea 3D con radio variable por punto (extremidades, colas, orejas, coletas)."""
        import bmesh
        from mathutils import Vector

        pts = [Vector(_vec3(p)) for p in (puntos or [])]
        if len(pts) < 2:
            raise ValueError("tubo_perfil() requiere al menos 2 puntos.")
        n_seg = len(pts)
        lados_n = max(8, min(192, int(lados)))
        sx, sy = float(escala_xy[0]), float(escala_xy[1])
        rads: list[tuple[float, float]] = []
        if isinstance(radios, (int, float)):
            rv = max(1e-4, float(radios))
            rads = [(rv * sx, rv * sy) for _ in range(n_seg)]
        else:
            r_list = list(radios)
            for idx in range(n_seg):
                raw = r_list[min(idx, len(r_list) - 1)]
                if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                    rads.append((max(1e-4, float(raw[0]) * sx), max(1e-4, float(raw[1]) * sy)))
                else:
                    rv = max(1e-4, float(raw))
                    rads.append((rv * sx, rv * sy))

        tangentes: list[Vector] = []
        for i in range(n_seg):
            if i == 0:
                t = pts[1] - pts[0]
            elif i == n_seg - 1:
                t = pts[-1] - pts[-2]
            else:
                t = pts[i + 1] - pts[i - 1]
            if t.length < 1e-7:
                t = Vector((0.0, 0.0, 1.0))
            else:
                t.normalize()
            tangentes.append(t)

        t0 = tangentes[0]
        ref = Vector((0.0, 1.0, 0.0)) if abs(t0.y) < 0.85 else Vector((1.0, 0.0, 0.0))
        u_v = ref.cross(t0)
        if u_v.length < 1e-7:
            u_v = Vector((1.0, 0.0, 0.0))
        u_v.normalize()
        v_v = t0.cross(u_v).normalized()

        bm = bmesh.new()
        anillos: list[list[Any]] = []
        for i, p in enumerate(pts):
            t_cur = tangentes[i]
            if i > 0:
                # Transporte paralelo libre de torsión
                u_proj = u_v - t_cur * u_v.dot(t_cur)
                if u_proj.length > 1e-6:
                    u_v = u_proj.normalized()
                v_v = t_cur.cross(u_v).normalized()
            rx, ry = rads[i]
            ring = []
            for k in range(lados_n):
                ang = 2.0 * math.pi * k / lados_n
                co = p + u_v * (math.cos(ang) * rx) + v_v * (math.sin(ang) * ry)
                ring.append(bm.verts.new(co))
            anillos.append(ring)

        for i in range(n_seg - 1):
            r_a, r_b = anillos[i], anillos[i + 1]
            for k in range(lados_n):
                k2 = (k + 1) % lados_n
                bm.faces.new((r_a[k], r_a[k2], r_b[k2], r_b[k]))

        if tapas:
            c0 = bm.verts.new(pts[0] - tangentes[0] * min(rads[0][0], rads[0][1]) * 0.45)
            c1 = bm.verts.new(pts[-1] + tangentes[-1] * min(rads[-1][0], rads[-1][1]) * 0.45)
            for k in range(lados_n):
                k2 = (k + 1) % lados_n
                bm.faces.new((anillos[0][k2], anillos[0][k], c0))
                bm.faces.new((anillos[-1][k], anillos[-1][k2], c1))

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        ob = self._bpy.data.objects.new(str(nombre)[:60], self._bpy.data.meshes.new(str(nombre)[:60]))
        bm.to_mesh(ob.data)
        bm.free()
        self.registrar(ob)
        ob.location = (0.0, 0.0, 0.0)
        ob.data.materials.append(self._resolver_mat(mat))
        self.suavizar(ob, 45)
        if subdiv and int(subdiv) > 0:
            self.subdividir(ob, niveles=min(5, int(subdiv)))
        return ob

    def loft_secciones(self, nombre: str, secciones: list, mat=None, lados: int = 28,
                       cerrado_tapas: bool = True, subdiv: int = 1):
        """Une anillos elípticos a lo largo de Z: cada sección es `(z, rx, ry)` o `(x, y, z, rx, ry)`."""
        import bmesh
        from mathutils import Vector

        if not secciones or len(secciones) < 2:
            raise ValueError("loft_secciones() requiere al menos 2 secciones.")
        lados_n = max(8, min(192, int(lados)))
        pars = []
        for s in secciones:
            if len(s) >= 5:
                pars.append((float(s[0]), float(s[1]), float(s[2]), max(1e-4, float(s[3])), max(1e-4, float(s[4]))))
            elif len(s) == 4:
                pars.append((0.0, float(s[0]), float(s[1]), max(1e-4, float(s[2])), max(1e-4, float(s[3]))))
            elif len(s) == 3:
                pars.append((0.0, 0.0, float(s[0]), max(1e-4, float(s[1])), max(1e-4, float(s[2]))))
            else:
                raise ValueError("Cada sección de loft_secciones debe tener 3 o 5 números.")

        bm = bmesh.new()
        anillos: list[list[Any]] = []
        for x, y, z, rx, ry in pars:
            ring = []
            for k in range(lados_n):
                ang = 2.0 * math.pi * k / lados_n
                ring.append(bm.verts.new((x + rx * math.cos(ang), y + ry * math.sin(ang), z)))
            anillos.append(ring)

        for i in range(len(anillos) - 1):
            ra, rb = anillos[i], anillos[i + 1]
            for k in range(lados_n):
                k2 = (k + 1) % lados_n
                bm.faces.new((ra[k], ra[k2], rb[k2], rb[k]))

        if cerrado_tapas:
            p0, p1 = pars[0], pars[-1]
            dz0 = min(p0[3], p0[4]) * 0.25
            dz1 = min(p1[3], p1[4]) * 0.25
            c_bot = bm.verts.new((p0[0], p0[1], p0[2] - dz0))
            c_top = bm.verts.new((p1[0], p1[1], p1[2] + dz1))
            for k in range(lados_n):
                k2 = (k + 1) % lados_n
                bm.faces.new((anillos[0][k2], anillos[0][k], c_bot))
                bm.faces.new((anillos[-1][k], anillos[-1][k2], c_top))

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        me = self._bpy.data.meshes.new(str(nombre)[:60])
        bm.to_mesh(me)
        bm.free()
        ob = self._bpy.data.objects.new(str(nombre)[:60], me)
        self.registrar(ob)
        ob.data.materials.append(self._resolver_mat(mat))
        self.suavizar(ob, 45)
        if subdiv and int(subdiv) > 0:
            self.subdividir(ob, niveles=min(5, int(subdiv)))
        return ob

    def capucha(self, nombre: str, pos=(0, 0, 1.5), tam=(0.24, 0.25, 0.27),
                abertura: float = 0.72, grosor: float = 0.022, mat=None,
                mat_interior=None, subdiv: int = 2):
        """Capucha abierta hacia -Y con forro interior de otro material y borde acolchado para enmarcar un rostro."""
        import bmesh
        import bpy

        ox, oy, oz = _vec3(pos)
        wx, wy, wz = [max(0.03, float(v)) for v in _vec3(tam, (0.24, 0.25, 0.27))]
        rx, ry, rz = wx * 0.5, wy * 0.5, wz * 0.5
        t = max(0.005, min(min(rx, ry, rz) * 0.45, float(grosor)))
        y_corte = -ry * max(0.05, min(0.75, 1.0 - float(abertura) * 0.7))

        def _cascaron(su_nom: str, s_rx: float, s_ry: float, s_rz: float, m_use):
            bm = bmesh.new()
            bmesh.ops.create_uvsphere(bm, u_segments=28, v_segments=18, radius=1.0)
            for v in bm.verts:
                v.co.x *= s_rx
                v.co.y *= s_ry
                v.co.z *= s_rz
                # Recortar abertura frontal (-Y) por encima del mentón y algo detrás del cuello abajo
                if v.co.y < y_corte and v.co.z > -s_rz * 0.58:
                    v.co.y = y_corte
                if v.co.z < -s_rz * 0.68:
                    v.co.z = -s_rz * 0.68
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.002)
            # Abrir la ventana frontal eliminando caras pegadas al plano de abertura frontal
            caras_del = [
                f for f in bm.faces
                if all(abs(v.co.y - y_corte) < 0.004 and v.co.z > -s_rz * 0.55 for v in f.verts)
            ]
            if caras_del:
                bmesh.ops.delete(bm, geom=caras_del, context="FACES_ONLY")
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            me = bpy.data.meshes.new(su_nom[:60])
            bm.to_mesh(me)
            bm.free()
            ob = bpy.data.objects.new(su_nom[:60], me)
            self.registrar(ob)
            ob.location = (ox, oy, oz)
            ob.data.materials.append(self._resolver_mat(m_use))
            self.suavizar(ob, 50)
            if subdiv and int(subdiv) > 0:
                self.subdividir(ob, niveles=min(5, int(subdiv)))
            return ob

        ext_ob = _cascaron(nombre, rx, ry, rz, mat)
        partes = [ext_ob]
        if mat_interior is not None:
            int_ob = _cascaron(nombre + "_forro", rx - t, ry - t, rz - t, mat_interior)
            partes.append(int_ob)
        # Cordón acolchado alrededor de la abertura frontal
        borde = self.toro(
            nombre + "_borde", radio_mayor=max(rx * 0.90, rz * 0.80), radio_menor=t * 0.58,
            pos=(ox, oy + y_corte, oz + rz * 0.04), rot=(90, 0, 0),
            mat=mat, lados_mayor=32, lados_menor=12,
        )
        borde.scale = (rx / max(1e-4, rz) * 0.96, 1.0, 1.04)
        partes.append(borde)
        return {"partes": partes, "centro": (ox, oy, oz)}

    def cabeza_estilizada(self, nombre: str, pos=(0, 0, 1.52), radio: float = 0.095,
                          mat_piel="#F2C6B2", color_ojos="#5B3A29",
                          color_labios="#D97B73", cejas_color="#5A3825") -> dict[str, Any]:
        """Construye un rostro limpio estilizado mirando hacia -Y (ojos detallados, nariz, cejas y labios)."""
        cx, cy, cz = _vec3(pos)
        r = max(0.03, float(radio))
        m_p = self.mat(nombre + "_piel", mat_piel, "piel_suave") if isinstance(mat_piel, str) else mat_piel
        m_bl = self.mat(nombre + "_esclera", "#F7F8FA", "ceramica", rugosidad=0.14)
        m_ir = self.mat(nombre + "_iris", color_ojos, "pintura", rugosidad=0.12)
        m_pu = self.mat(nombre + "_pupila", "#111216", "plastico", rugosidad=0.08)
        m_br = self.mat(nombre + "_brillo_ojo", "#FFFFFF", "emisivo", emisivo=1.5)
        m_lb = self.mat(nombre + "_labios", color_labios, "piel_suave", rugosidad=0.35)
        m_cj = self.mat(nombre + "_cejas", cejas_color, "cabello")

        partes: list[Any] = []
        # Cráneo y mandíbula suave vía loft
        craneo = self.loft_secciones(
            nombre + "_craneo",
            [
                (cx, cy, cz - r * 1.05, r * 0.36, r * 0.38),
                (cx, cy - r * 0.04, cz - r * 0.72, r * 0.68, r * 0.72),
                (cx, cy - r * 0.03, cz - r * 0.30, r * 0.88, r * 0.92),
                (cx, cy, cz + r * 0.08, r * 0.95, r * 1.00),
                (cx, cy + r * 0.04, cz + r * 0.56, r * 0.92, r * 0.98),
                (cx, cy + r * 0.04, cz + r * 0.92, r * 0.66, r * 0.72),
            ],
            mat=m_p, lados=28, cerrado_tapas=True, subdiv=1,
        )
        partes.append(craneo)
        frente = cy - r * 0.92
        # Nariz delicada
        partes.append(self.esfera(
            nombre + "_nariz", radio=r * 0.14,
            pos=(cx, frente + r * 0.02, cz - r * 0.10),
            escala=(0.85, 1.35, 1.05), mat=m_p, seg=20,
        ))
        # Labios
        partes.append(self.esfera(
            nombre + "_labios", radio=r * 0.20,
            pos=(cx, frente + r * 0.08, cz - r * 0.44),
            escala=(1.38, 0.52, 0.40), mat=m_lb, seg=20,
        ))
        # Ojos gemelos + cejas (proporcionales al radio de cabeza, usando alto=)
        for lado, s in (("izq", -1), ("der", 1)):
            ex = cx + s * r * 0.36
            ez = cz + r * 0.08
            ey = frente + r * 0.12
            partes.append(self.esfera(f"{nombre}_esclera_{lado}", r * 0.20, pos=(ex, ey, ez), escala=(1.05, 0.58, 0.88), mat=m_bl, seg=20))
            partes.append(self.esfera(f"{nombre}_iris_{lado}", r * 0.13, pos=(ex, ey - r * 0.065, ez), escala=(0.96, 0.45, 0.96), mat=m_ir, seg=18))
            partes.append(self.esfera(f"{nombre}_pupila_{lado}", r * 0.072, pos=(ex, ey - r * 0.088, ez), escala=(0.90, 0.40, 0.90), mat=m_pu, seg=14))
            partes.append(self.esfera(f"{nombre}_brillo_{lado}", r * 0.032, pos=(ex + s * r * 0.038, ey - r * 0.105, ez + r * 0.042), mat=m_br, seg=10))
            partes.append(self.capsula(
                f"{nombre}_ceja_{lado}", radio=r * 0.032, alto=r * 0.30,
                pos=(ex, ey - r * 0.055, ez + r * 0.26), rot=(0, 90 - s * 8, 0), mat=m_cj, centro=True,
            ))
        return {"partes": partes, "centro": (cx, cy, cz), "frente_y": frente}

    def correa(self, nombre: str, pos=(0, 0, 0.9), rx: float = 0.13, ry: float = 0.10,
               ancho: float = 0.024, grosor: float = 0.005, rot=(0, 0, 0),
               mat="#5C3A21", hebilla: bool = True, mat_hebilla="#C8A24A",
               funda_tam=None, funda_ang_deg: float = 0.0) -> list[Any]:
        """Anillo de cinturón / muslera / collar elíptico real con hebilla metálica y cartuchera opcional."""
        import bmesh
        import bpy

        ox, oy, oz = _vec3(pos)
        rx_f = max(0.015, float(rx))
        ry_f = max(0.015, float(ry))
        g_f = max(0.002, float(grosor))
        h_f = max(0.005, float(ancho))
        m_c = self.mat(nombre + "_cuero", mat, "cuero") if isinstance(mat, str) else mat
        m_h = self.mat(nombre + "_hebilla", mat_hebilla, "bronce") if isinstance(mat_hebilla, str) else mat_hebilla

        segs = 36
        bm = bmesh.new()
        an_int_b, an_ext_b, an_int_t, an_ext_t = [], [], [], []
        for k in range(segs):
            a = 2.0 * math.pi * k / segs
            ca, sa = math.cos(a), math.sin(a)
            an_int_b.append(bm.verts.new((rx_f * ca, ry_f * sa, -h_f * 0.5)))
            an_ext_b.append(bm.verts.new(((rx_f + g_f) * ca, (ry_f + g_f) * sa, -h_f * 0.5)))
            an_int_t.append(bm.verts.new((rx_f * ca, ry_f * sa, h_f * 0.5)))
            an_ext_t.append(bm.verts.new(((rx_f + g_f) * ca, (ry_f + g_f) * sa, h_f * 0.5)))
        for k in range(segs):
            k2 = (k + 1) % segs
            bm.faces.new((an_ext_b[k], an_ext_b[k2], an_ext_t[k2], an_ext_t[k]))
            bm.faces.new((an_int_b[k2], an_int_b[k], an_int_t[k], an_int_t[k2]))
            bm.faces.new((an_int_t[k], an_ext_t[k], an_ext_t[k2], an_int_t[k2]))
            bm.faces.new((an_ext_b[k], an_int_b[k], an_int_b[k2], an_ext_b[k2]))

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        me = bpy.data.meshes.new(str(nombre)[:60])
        bm.to_mesh(me)
        bm.free()
        cint = bpy.data.objects.new(str(nombre)[:60], me)
        self.registrar(cint)
        cint.location = (ox, oy, oz)
        rx_r, ry_r, rz_r = _vec3(rot)
        cint.rotation_euler = (math.radians(rx_r), math.radians(ry_r), math.radians(rz_r))
        cint.data.materials.append(m_c)
        self.suavizar(cint, 35)
        self.biselar(cint, ancho=min(g_f, h_f) * 0.25, segmentos=2)
        partes = [cint]

        if hebilla:
            ang_h = math.radians(-90.0 + float(funda_ang_deg) * 0.2)
            hx = ox + (rx_f + g_f + 0.002) * math.cos(ang_h)
            hy = oy + (ry_f + g_f + 0.002) * math.sin(ang_h)
            partes.append(self.caja(
                nombre + "_hebilla", (h_f * 1.1, g_f * 1.6, h_f * 1.25),
                pos=(hx, hy, oz), rot=rot, mat=m_h, bisel=0.002, centro=True,
            ))
        if funda_tam is not None:
            fw, fd, fh = [max(0.01, float(v)) for v in _vec3(funda_tam, (0.04, 0.03, 0.09))]
            ang_f = math.radians(float(funda_ang_deg))
            fx = ox + (rx_f + g_f + fd * 0.45) * math.cos(ang_f)
            fy = oy + (ry_f + g_f + fd * 0.45) * math.sin(ang_f)
            partes.append(self.prisma_trapecio(
                nombre + "_funda", (fw, fd), (fw * 0.92, fd * 0.90), fh,
                pos=(fx, fy, oz - fh * 0.5), mat=m_c, bisel=0.004,
            ))
        return partes

    def mochila(self, nombre: str, pos=(0, 0.12, 1.18), tam=(0.20, 0.11, 0.24),
                mat="#6B3F22", mat_hebilla="#C8A24A", bolsillos_laterales: bool = True,
                tirantes: bool = True, pecho_prof: float = 0.18) -> list[Any]:
        """Mochila detallada con cuerpo principal, solapa curva, 2 correas frontales, hebillas, bolsillos y tirantes."""
        ox, oy, oz = _vec3(pos)
        wx, wy, wz = [max(0.04, float(v)) for v in _vec3(tam, (0.20, 0.11, 0.24))]
        m_c = self.mat(nombre + "_cuero", mat, "cuero") if isinstance(mat, str) else mat
        m_h = self.mat(nombre + "_hebilla", mat_hebilla, "bronce") if isinstance(mat_hebilla, str) else mat_hebilla
        partes: list[Any] = []

        # Cuerpo y solapa superior
        cuerpo = self.prisma_trapecio(
            nombre + "_cuerpo", (wx, wy), (wx * 0.88, wy * 0.86), wz * 0.82,
            pos=(ox, oy, oz - wz * 0.45), mat=m_c, bisel=min(wx, wy) * 0.14,
        )
        solapa = self.prisma_trapecio(
            nombre + "_solapa", (wx * 0.94, wy * 0.96), (wx * 0.80, wy * 0.78), wz * 0.26,
            pos=(ox, oy + wy * 0.04, oz + wz * 0.24), mat=m_c, bisel=min(wx, wy) * 0.12,
        )
        partes.extend([cuerpo, solapa])

        # Correas verticales + hebillas en la espalda (+Y)
        for s in (-1, 1):
            cx = ox + s * wx * 0.24
            partes.append(self.caja(
                f"{nombre}_cincho_{s+1}", (wx * 0.10, 0.012, wz * 0.56),
                pos=(cx, oy + wy * 0.48, oz - wz * 0.04), mat=m_c, bisel=0.003, centro=True,
            ))
            partes.append(self.caja(
                f"{nombre}_hebilla_{s+1}", (wx * 0.12, 0.016, wz * 0.10),
                pos=(cx, oy + wy * 0.49, oz - wz * 0.12), mat=m_h, bisel=0.002, centro=True,
            ))

        if bolsillos_laterales:
            for lado, s in (("izq", -1), ("der", 1)):
                bx = ox + s * (wx * 0.52 + wy * 0.18)
                partes.append(self.caja(
                    f"{nombre}_bolsillo_{lado}", (wy * 0.42, wy * 0.58, wz * 0.42),
                    pos=(bx, oy, oz - wz * 0.18), mat=m_c, bisel=0.006, centro=True,
                ))
                partes.append(self.caja(
                    f"{nombre}_bolsillo_tapa_{lado}", (wy * 0.44, wy * 0.60, wz * 0.10),
                    pos=(bx, oy, oz + wz * 0.05), mat=m_c, bisel=0.004, centro=True,
                ))

        if tirantes:
            dy_frente = -max(wy * 0.9, float(pecho_prof))
            w_t = max(0.0022, min(0.011, wx * 0.10))
            g_t = max(0.0012, min(0.0045, wx * 0.045))
            for lado, s in (("izq", -1), ("der", 1)):
                tx = ox + s * wx * 0.34
                partes.append(self.tubo_perfil(
                    f"{nombre}_tirante_{lado}",
                    [
                        (tx, oy - wy * 0.36, oz + wz * 0.32),
                        (ox + s * wx * 0.42, oy + dy_frente * 0.42, oz + wz * 0.49),
                        (ox + s * wx * 0.44, oy + dy_frente * 0.92, oz + wz * 0.22),
                        (ox + s * wx * 0.41, oy + dy_frente * 0.88, oz - wz * 0.20),
                        (tx * 0.96, oy - wy * 0.36, oz - wz * 0.32),
                    ],
                    radios=[(w_t, g_t), (w_t * 1.1, g_t), (w_t * 1.1, g_t), (w_t * 1.05, g_t), (w_t * 0.95, g_t)],
                    mat=m_c, lados=12, tapas=True, subdiv=0,
                ))
        return partes

    def mancha_superficie(self, nombre: str, pos=(0, 0, 1.0), rx: float = 0.03,
                          rz: float = 0.025, grosor: float = 0.006, rot=(0, 0, 0), mat="#6B3F22"):
        """Parche orgánico suave para manchas de pelaje, insignias o aplicaciones adheridas al traje."""
        return self.esfera(
            nombre, radio=1.0, pos=pos, rot=rot,
            escala=(max(0.003, float(rx)), max(0.002, float(grosor)), max(0.003, float(rz))),
            mat=mat, seg=20,
        )

    def mecha(self, nombre: str = "mecha", altura: float = 0.24,
              color_primario: str = "#C82828", color_secundario: str = "#224FA8",
              color_chasis: str = "#5A6270", color_acento: str = "#E2B22C",
              color_visor: str = "#38C8FF", estilo: str = "geometrico",
              arma: str = "canon", base: bool = False, pos=(0, 0, 0)) -> dict[str, Any]:
        """Constructor hard-surface multiparte para mechas/Transformers (55+ piezas biseladas reales, sin plastilina)."""
        H = max(0.08, float(altura))
        u = H / 8.0
        ox, oy, oz = _vec3(pos)
        n = str(nombre or "mecha").strip()[:28] or "mecha"
        bis = 0.025 * u if estilo == "lowpoly" else 0.055 * u
        m_pri = self.mat(n + "_pri", color_primario, "pintura", metal=0.45, rugosidad=0.28, barniz=0.55)
        m_sec = self.mat(n + "_sec", color_secundario, "pintura", metal=0.42, rugosidad=0.30, barniz=0.50)
        m_cha = self.mat(n + "_cha", color_chasis, "acero", metal=0.88, rugosidad=0.34)
        m_osc = self.mat(n + "_osc", "#252932", "hierro", metal=0.82, rugosidad=0.46)
        m_cro = self.mat(n + "_cro", "#DCE2EA", "cromo")
        m_ace = self.mat(n + "_ace", color_acento, "pintura", metal=0.55, rugosidad=0.26)
        m_vis = self.mat(n + "_vis", color_visor, "neon", emisivo=6.5)
        m_cab = self.mat(n + "_cab", "#68B8E8", "vidrio", metal=0.35, rugosidad=0.06, transmision=0.15)

        def P(x, y, z):
            return (ox + x, oy + y, oz + z)

        partes: list[Any] = []

        def reg(ob):
            if ob is not None:
                partes.append(ob)
            return ob

        # Pies y tobillos
        z_base = 0.0
        if base:
            reg(self.cilindro(f"{n}_pedestal", radio=2.1 * u, alto=0.22 * u, pos=P(0, 0, 0), mat=m_osc, lados=8, bisel=0.04 * u))
            z_base = 0.22 * u
        for lado, s in (("izq", -1), ("der", 1)):
            px = s * 0.78 * u
            reg(self.prisma_trapecio(f"{n}_pie_{lado}", (0.76 * u, 1.32 * u), (0.58 * u, 0.85 * u), 0.42 * u, (0, 0.14 * u),
                                     pos=P(px, -0.14 * u, z_base), mat=m_sec, bisel=bis))
            reg(self.caja(f"{n}_puntera_{lado}", (0.64 * u, 0.56 * u, 0.24 * u), pos=P(px, -0.62 * u, z_base), mat=m_sec, bisel=bis))
            reg(self.cilindro(f"{n}_tobillo_{lado}", radio=0.22 * u, alto=0.46 * u, pos=P(px, 0.0, z_base + 0.42 * u),
                              rot=(0, 90, 0), mat=m_osc, centro=True))
            # Greba / espinillera blindada + ventila lateral
            reg(self.prisma_trapecio(f"{n}_greba_{lado}", (0.86 * u, 0.96 * u), (0.98 * u, 1.06 * u), 1.75 * u, (0, -0.04 * u),
                                     pos=P(px, 0.0, z_base + 0.46 * u), mat=m_sec, bisel=bis))
            reg(self.caja(f"{n}_rodillera_{lado}", (0.56 * u, 0.28 * u, 0.54 * u), pos=P(px, -0.52 * u, z_base + 1.92 * u), mat=m_pri, bisel=bis))
            reg(self.caja(f"{n}_ventila_pierna_{lado}", (0.14 * u, 0.46 * u, 0.95 * u), pos=P(px + s * 0.48 * u, 0.04 * u, z_base + 0.85 * u), mat=m_cro, bisel=bis * 0.5))
            # Muslo + articulación de cadera
            reg(self.prisma_trapecio(f"{n}_muslo_{lado}", (0.60 * u, 0.66 * u), (0.68 * u, 0.72 * u), 1.48 * u, (0, 0),
                                     pos=P(px, 0.02 * u, z_base + 2.20 * u), mat=m_cha, bisel=bis))
            reg(self.cilindro(f"{n}_cadera_art_{lado}", radio=0.26 * u, alto=0.42 * u, pos=P(px, 0.02 * u, z_base + 3.68 * u),
                              rot=(0, 90, 0), mat=m_osc, centro=True))

        # Pelvis / cintura con placas amarillas/acento
        z_pel = z_base + 3.42 * u
        reg(self.prisma_trapecio(f"{n}_pelvis", (1.92 * u, 1.06 * u), (2.12 * u, 1.12 * u), 0.72 * u, (0, 0),
                                 pos=P(0, 0.0, z_pel), mat=m_cha, bisel=bis))
        reg(self.caja(f"{n}_hebilla", (0.52 * u, 0.22 * u, 0.56 * u), pos=P(0, -0.52 * u, z_pel + 0.08 * u), mat=m_ace, bisel=bis))
        for lado, s in (("izq", -1), ("der", 1)):
            reg(self.caja(f"{n}_faldilla_{lado}", (0.56 * u, 0.20 * u, 0.46 * u), pos=P(s * 0.62 * u, -0.50 * u, z_pel + 0.12 * u), mat=m_ace, bisel=bis))

        # Abdomen con parrilla metálica
        z_abd = z_pel + 0.70 * u
        reg(self.prisma_trapecio(f"{n}_abdomen", (1.42 * u, 0.94 * u), (1.76 * u, 1.08 * u), 0.88 * u, (0, -0.02 * u),
                                 pos=P(0, 0.02 * u, z_abd), mat=m_cha, bisel=bis))
        for k_p in range(4):
            reg(self.caja(f"{n}_parrilla_{k_p}", (0.76 * u, 0.14 * u, 0.10 * u),
                          pos=P(0, -0.52 * u, z_abd + 0.12 * u + k_p * 0.17 * u), mat=m_cro, bisel=bis * 0.4))

        # Pecho blindado + parabrisas gemelos + mochila/propulsores
        z_pec = z_abd + 0.84 * u
        reg(self.prisma_trapecio(f"{n}_torso_core", (2.18 * u, 1.32 * u), (2.56 * u, 1.46 * u), 1.48 * u, (0, -0.06 * u),
                                 pos=P(0, 0.0, z_pec), mat=m_pri, bisel=bis))
        for lado, s in (("izq", -1), ("der", 1)):
            reg(self.prisma_trapecio(f"{n}_placa_pecho_{lado}", (0.98 * u, 0.34 * u), (1.06 * u, 0.26 * u), 1.02 * u, (0, 0.04 * u),
                                     pos=P(s * 0.62 * u, -0.68 * u, z_pec + 0.28 * u), mat=m_pri, bisel=bis))
            reg(self.caja(f"{n}_ventana_pecho_{lado}", (0.72 * u, 0.12 * u, 0.56 * u),
                          pos=P(s * 0.62 * u, -0.82 * u, z_pec + 0.50 * u), mat=m_cab, bisel=bis * 0.4))
            # Escapes traseros cromados en espalda
            reg(self.cilindro(f"{n}_escape_{lado}", radio=0.12 * u, alto=1.65 * u,
                              pos=P(s * 0.92 * u, 0.72 * u, z_pec + 0.35 * u), mat=m_cro, bisel=bis * 0.4))
        reg(self.prisma_trapecio(f"{n}_mochila", (1.64 * u, 0.68 * u), (1.46 * u, 0.58 * u), 1.24 * u, (0, 0.04 * u),
                                 pos=P(0, 0.72 * u, z_pec + 0.12 * u), mat=m_osc, bisel=bis))

        # Cuello y cabeza mecha con cresta, antenas laterales, visor emisivo y placa facial
        z_cab = z_pec + 1.48 * u
        reg(self.cilindro(f"{n}_cuello", radio=0.34 * u, alto=0.32 * u, pos=P(0, 0.0, z_cab - 0.06 * u), mat=m_osc))
        reg(self.prisma_trapecio(f"{n}_casco", (0.86 * u, 0.94 * u), (0.74 * u, 0.84 * u), 0.92 * u, (0, 0),
                                 pos=P(0, -0.02 * u, z_cab + 0.18 * u), mat=m_sec, bisel=bis))
        reg(self.caja(f"{n}_cresta", (0.20 * u, 0.98 * u, 0.26 * u), pos=P(0, -0.02 * u, z_cab + 0.98 * u), mat=m_sec, bisel=bis * 0.5))
        reg(self.caja(f"{n}_visor", (0.64 * u, 0.14 * u, 0.16 * u), pos=P(0, -0.45 * u, z_cab + 0.64 * u), mat=m_vis, bisel=bis * 0.3))
        reg(self.prisma_trapecio(f"{n}_mascara", (0.54 * u, 0.22 * u), (0.42 * u, 0.18 * u), 0.36 * u, (0, 0.02 * u),
                                 pos=P(0, -0.44 * u, z_cab + 0.22 * u), mat=m_cha, bisel=bis * 0.5))
        for lado, s in (("izq", -1), ("der", 1)):
            reg(self.prisma_trapecio(f"{n}_antena_{lado}", (0.14 * u, 0.24 * u), (0.06 * u, 0.12 * u), 0.66 * u, (s * 0.04 * u, 0),
                                     pos=P(s * 0.44 * u, 0.02 * u, z_cab + 0.54 * u), mat=m_sec, bisel=bis * 0.4))

        # Hombros, brazos articulados y antebrazos con chimeneas
        z_hom = z_pec + 1.18 * u
        for lado, s in (("izq", -1), ("der", 1)):
            hx = s * 1.72 * u
            reg(self.cilindro(f"{n}_hombro_eje_{lado}", radio=0.28 * u, alto=0.56 * u, pos=P(s * 1.28 * u, 0, z_hom),
                              rot=(0, 90, 0), mat=m_osc, centro=True))
            reg(self.prisma_trapecio(f"{n}_hombrera_{lado}", (0.98 * u, 1.12 * u), (1.12 * u, 1.02 * u), 1.02 * u, (s * 0.06 * u, 0),
                                     pos=P(hx, 0.0, z_hom - 0.34 * u), mat=m_pri, bisel=bis))
            reg(self.cilindro(f"{n}_chimenea_{lado}", radio=0.10 * u, alto=1.35 * u,
                              pos=P(hx + s * 0.54 * u, 0.16 * u, z_hom - 0.10 * u), mat=m_cro, bisel=bis * 0.4))
            # Bíceps + codo + antebrazo
            reg(self.caja(f"{n}_bicep_{lado}", (0.52 * u, 0.54 * u, 0.96 * u), pos=P(hx + s * 0.06 * u, 0.0, z_hom - 1.26 * u), mat=m_cha, bisel=bis))
            reg(self.cilindro(f"{n}_codo_{lado}", radio=0.22 * u, alto=0.54 * u, pos=P(hx + s * 0.08 * u, 0.0, z_hom - 1.32 * u),
                              rot=(0, 90, 0), mat=m_osc, centro=True))
            reg(self.prisma_trapecio(f"{n}_antebrazo_{lado}", (0.72 * u, 0.80 * u), (0.64 * u, 0.72 * u), 1.34 * u, (0, -0.06 * u),
                                     pos=P(hx + s * 0.10 * u, -0.10 * u, z_hom - 2.66 * u), mat=m_pri, bisel=bis))
            reg(self.caja(f"{n}_puno_{lado}", (0.48 * u, 0.50 * u, 0.46 * u), pos=P(hx + s * 0.10 * u, -0.14 * u, z_hom - 3.12 * u), mat=m_sec, bisel=bis))

        # Arma hard-surface limpia (cañón iónico o espada energética)
        if arma == "canon":
            ax = 1.98 * u
            az = z_hom - 2.86 * u
            reg(self.caja(f"{n}_canon_cuerpo", (0.34 * u, 1.48 * u, 0.42 * u), pos=P(ax, -0.92 * u, az - 0.14 * u), mat=m_osc, bisel=bis))
            reg(self.cilindro(f"{n}_canon_tubo", radio=0.11 * u, alto=1.25 * u, pos=P(ax, -1.96 * u, az + 0.08 * u),
                              rot=(90, 0, 0), mat=m_cro, hueco=0.05 * u, centro=True))
            reg(self.caja(f"{n}_canon_mira", (0.14 * u, 0.46 * u, 0.16 * u), pos=P(ax, -1.12 * u, az + 0.28 * u), mat=m_vis, bisel=bis * 0.4))
        elif arma == "espada":
            ax = 1.88 * u
            az = z_hom - 2.95 * u
            reg(self.cilindro(f"{n}_espada_mango", radio=0.07 * u, alto=0.65 * u, pos=P(ax, -0.35 * u, az), rot=(90, 0, 0), mat=m_osc, centro=True))
            reg(self.caja(f"{n}_espada_guarda", (0.56 * u, 0.14 * u, 0.18 * u), pos=P(ax, -0.68 * u, az - 0.09 * u), mat=m_ace, bisel=bis))
            reg(self.prisma_trapecio(f"{n}_espada_hoja", (0.24 * u, 0.08 * u), (0.04 * u, 0.03 * u), 2.40 * u, (0, 0),
                                     pos=P(ax, -0.76 * u, az), rot=(90, 0, 0), mat=m_vis, bisel=bis * 0.4))

        self.es_figura = True
        return {
            "partes": [p.name for p in partes],
            "u": u,
            "altura_total": H,
            "puntos": {
                "cabeza": P(0, 0, z_cab + 0.60 * u),
                "pecho": P(0, -0.75 * u, z_pec + 0.72 * u),
                "cintura": P(0, 0, z_pel + 0.36 * u),
                "mano_izq": P(-1.82 * u, -0.14 * u, z_hom - 2.90 * u),
                "mano_der": P(1.82 * u, -0.14 * u, z_hom - 2.90 * u),
                "piso": P(0, 0, z_base),
            },
        }

    def rifle_tactico(
        self,
        nombre: str,
        pos=(0, 0, 1.15),
        rot=(0, 0, 0),
        largo: float = 0.86,
        mat_cuerpo="#1A1E26",
        mat_acento="#1898FF",
        mat_metal="#485260",
        con_mira: bool = True,
    ) -> dict[str, Any]:
        """Rifle de asalto táctico AAA (estilo ACE32/M416 con riel Picatinny, cargador curvo, mira óptica y franjas neón)."""
        ox, oy, oz = _vec3(pos)
        s = max(0.35, float(largo)) / 0.86
        m_body = self.mat(f"{nombre}_cuerpo", mat_cuerpo, "plastico", rugosidad=0.34, metal=0.25) if isinstance(mat_cuerpo, str) else mat_cuerpo
        m_met = self.mat(f"{nombre}_metal", mat_metal, "acero", rugosidad=0.26, metal=0.86) if isinstance(mat_metal, str) else mat_metal
        m_ace = self.mat(f"{nombre}_acento", mat_acento, "emisivo", emisivo=2.8) if isinstance(mat_acento, str) else mat_acento
        m_len = self.mat(f"{nombre}_lente", "#3CE0FF", "vidrio", rugosidad=0.06)

        def P(dx: float, dy: float, dz: float) -> tuple[float, float, float]:
            return (ox + dx * s, oy + dy * s, oz + dz * s)

        partes: list[Any] = []
        # Receptor superior e inferior (apunta hacia -Y)
        partes.append(self.caja(f"{nombre}_receptor", (0.056 * s, 0.34 * s, 0.088 * s), pos=P(0, 0.0, 0.0), mat=m_body, bisel=0.006 * s, centro=True))
        partes.append(self.caja(f"{nombre}_riel_sup", (0.036 * s, 0.44 * s, 0.018 * s), pos=P(0, -0.08 * s, 0.052 * s), mat=m_met, bisel=0.002 * s, centro=True))
        # Guardamanos ventilado + franjas de energía azul/neón
        partes.append(self.caja(f"{nombre}_guardamanos", (0.052 * s, 0.28 * s, 0.072 * s), pos=P(0, -0.29 * s, 0.005 * s), mat=m_body, bisel=0.006 * s, centro=True))
        for lado, sg in (("izq", -1), ("der", 1)):
            partes.append(self.caja(f"{nombre}_neon_{lado}", (0.008 * s, 0.25 * s, 0.014 * s), pos=P(sg * 0.028 * s, -0.26 * s, 0.018 * s), mat=m_ace, centro=True))
            partes.append(self.caja(f"{nombre}_acento_rec_{lado}", (0.007 * s, 0.14 * s, 0.012 * s), pos=P(sg * 0.030 * s, 0.01 * s, 0.016 * s), mat=m_ace, centro=True))
        # Cañón y supresor/bocacha
        partes.append(self.cilindro(f"{nombre}_canon", radio=0.014 * s, alto=0.22 * s, pos=P(0, -0.50 * s, 0.012 * s), rot=(90, 0, 0), mat=m_met, centro=True))
        partes.append(self.cilindro(f"{nombre}_bocacha", radio=0.020 * s, alto=0.07 * s, pos=P(0, -0.62 * s, 0.012 * s), rot=(90, 0, 0), mat=m_met, centro=True))
        # Culata táctica ajustable + cantonera
        partes.append(self.cilindro(f"{nombre}_tubo_culata", radio=0.018 * s, alto=0.22 * s, pos=P(0, 0.26 * s, 0.012 * s), rot=(90, 0, 0), mat=m_met, centro=True))
        partes.append(self.prisma_trapecio(f"{nombre}_culata", (0.044 * s, 0.14 * s), (0.048 * s, 0.10 * s), 0.12 * s, pos=P(0, 0.34 * s, -0.055 * s), mat=m_body, bisel=0.005 * s))
        # Empuñadura pistola + cargador curvo + empuñadura frontal angular
        partes.append(self.caja(f"{nombre}_grip", (0.036 * s, 0.052 * s, 0.125 * s), pos=P(0, 0.10 * s, -0.095 * s), rot=(-18, 0, 0), mat=m_body, bisel=0.005 * s, centro=True))
        partes.append(self.caja(f"{nombre}_mag_sup", (0.032 * s, 0.068 * s, 0.11 * s), pos=P(0, -0.08 * s, -0.095 * s), rot=(14, 0, 0), mat=m_met, bisel=0.004 * s, centro=True))
        partes.append(self.caja(f"{nombre}_mag_inf", (0.030 * s, 0.064 * s, 0.10 * s), pos=P(0, -0.11 * s, -0.185 * s), rot=(26, 0, 0), mat=m_body, bisel=0.004 * s, centro=True))
        partes.append(self.caja(f"{nombre}_foregrip", (0.032 * s, 0.036 * s, 0.092 * s), pos=P(0, -0.29 * s, -0.068 * s), rot=(-10, 0, 0), mat=m_body, bisel=0.004 * s, centro=True))
        if con_mira:
            partes.append(self.caja(f"{nombre}_mira_base", (0.034 * s, 0.095 * s, 0.024 * s), pos=P(0, -0.02 * s, 0.072 * s), mat=m_met, centro=True))
            partes.append(self.cilindro(f"{nombre}_mira_tubo", radio=0.025 * s, alto=0.16 * s, pos=P(0, -0.03 * s, 0.104 * s), rot=(90, 0, 0), mat=m_body, centro=True))
            partes.append(self.cilindro(f"{nombre}_mira_lente", radio=0.021 * s, alto=0.012 * s, pos=P(0, -0.11 * s, 0.104 * s), rot=(90, 0, 0), mat=m_len, centro=True))
        rx_r, ry_r, rz_r = _vec3(rot)
        if any(abs(v) > 1e-4 for v in (rx_r, ry_r, rz_r)):
            g_ob = self.grupo(f"{nombre}_grupo", partes, pos=(ox, oy, oz))
            g_ob.rotation_euler = (math.radians(rx_r), math.radians(ry_r), math.radians(rz_r))
        return {"partes": [p.name for p in partes], "largo": largo, "centro": (ox, oy, oz)}

    def montura_espectral(
        self,
        nombre: str,
        pos=(0, 0, 0),
        largo: float = 2.2,
        mat_cuerpo="#465A8A",
        mat_crin="#4CF0FF",
        mat_silla="#222634",
    ) -> dict[str, Any]:
        """Caballo/montura espectral AAA con torso loft orgánico, crin y cola luminosas, 4 patas articuladas y silla táctica."""
        ox, oy, oz = _vec3(pos)
        s = max(0.6, float(largo)) / 2.2
        m_c = self.mat(f"{nombre}_cuerpo", mat_cuerpo, "ceramica", rugosidad=0.28, metal=0.18) if isinstance(mat_cuerpo, str) else mat_cuerpo
        m_cr = self.mat(f"{nombre}_crin", mat_crin, "emisivo", emisivo=3.8) if isinstance(mat_crin, str) else mat_crin
        m_sil = self.mat(f"{nombre}_silla", mat_silla, "cuero", rugosidad=0.45) if isinstance(mat_silla, str) else mat_silla
        m_oro = self.mat(f"{nombre}_oro", "#E5B85A", "bronce", rugosidad=0.28, metal=0.85)
        m_cas = self.mat(f"{nombre}_cascos", "#1B2230", "piedra", rugosidad=0.55)

        def P(dx: float, dy: float, dz: float) -> tuple[float, float, float]:
            return (ox + dx * s, oy + dy * s, oz + dz * s)

        partes: list[Any] = []
        # Barril/torso principal + grupa + pecho con esferas esculpidas y loft suave
        partes.append(self.esfera(f"{nombre}_pecho", radio=0.34 * s, pos=P(0, -0.44 * s, 1.18 * s), escala=(0.94, 1.15, 1.05), mat=m_c, seg=24))
        partes.append(self.esfera(f"{nombre}_torso", radio=0.33 * s, pos=P(0, 0.04 * s, 1.16 * s), escala=(0.90, 1.48, 0.96), mat=m_c, seg=24))
        partes.append(self.esfera(f"{nombre}_grupa", radio=0.35 * s, pos=P(0, 0.52 * s, 1.18 * s), escala=(0.96, 1.12, 1.02), mat=m_c, seg=24))
        # Cuello erguido + cabeza estilizada + orejas + ojos brillantes
        partes.append(self.capsula(f"{nombre}_cuello", radio=0.17 * s, alto=0.66 * s, pos=P(0, -0.70 * s, 1.50 * s), rot=(-32, 0, 0), mat=m_c, centro=True))
        partes.append(self.esfera(f"{nombre}_craneo", radio=0.17 * s, pos=P(0, -0.92 * s, 1.76 * s), escala=(0.82, 1.25, 0.92), mat=m_c, seg=20))
        partes.append(self.capsula(f"{nombre}_hocico", radio=0.105 * s, alto=0.32 * s, pos=P(0, -1.12 * s, 1.66 * s), rot=(62, 0, 0), mat=m_c, centro=True))
        for lado, sg in (("izq", -1), ("der", 1)):
            partes.append(self.prisma_trapecio(f"{nombre}_oreja_{lado}", (0.04 * s, 0.05 * s), (0.012 * s, 0.018 * s), 0.16 * s, pos=P(sg * 0.08 * s, -0.84 * s, 1.88 * s), mat=m_c))
            partes.append(self.esfera(f"{nombre}_ojo_{lado}", radio=0.028 * s, pos=P(sg * 0.115 * s, -1.00 * s, 1.77 * s), mat=m_cr, seg=12))
        # Crin espectral luminosa en crestas y cola fluida brillante
        for i in range(6):
            frac = i / 5.0
            partes.append(self.esfera(
                f"{nombre}_crin_{i}",
                radio=(0.10 - frac * 0.015) * s,
                pos=P(0, (-0.82 + frac * 0.36) * s, (1.84 - frac * 0.42) * s),
                escala=(0.55, 1.45, 1.25),
                mat=m_cr,
                seg=14,
            ))
        for i in range(5):
            frac = i / 4.0
            partes.append(self.esfera(
                f"{nombre}_cola_{i}",
                radio=(0.12 - frac * 0.018) * s,
                pos=P(0, (0.86 + frac * 0.34) * s, (1.16 - frac * 0.56) * s),
                escala=(0.68, 1.25, 1.55),
                mat=m_cr,
                seg=14,
            ))
        # 4 patas con muslo, rodilla, caña y casco brillante
        patas = (("del_izq", -0.22, -0.52), ("del_der", 0.22, -0.52), ("tra_izq", -0.23, 0.54), ("tra_der", 0.23, 0.54))
        for tag, px, py in patas:
            partes.append(self.capsula(f"{nombre}_muslo_{tag}", radio=0.11 * s, alto=0.52 * s, pos=P(px * s, py * s, 0.78 * s), mat=m_c, centro=True))
            partes.append(self.esfera(f"{nombre}_rodilla_{tag}", radio=0.082 * s, pos=P(px * s, py * s, 0.52 * s), mat=m_cr, seg=14))
            partes.append(self.capsula(f"{nombre}_cana_{tag}", radio=0.068 * s, alto=0.46 * s, pos=P(px * s, py * s, 0.28 * s), mat=m_c, centro=True))
            partes.append(self.cilindro(f"{nombre}_casco_{tag}", radio=0.082 * s, alto=0.10 * s, pos=P(px * s, py * s, 0.05 * s), mat=m_cas, centro=True))
        # Silla de montar táctica, arnés pectoral y estribos dorados
        partes.append(self.caja(f"{nombre}_silla", (0.58 * s, 0.56 * s, 0.14 * s), pos=P(0, 0.04 * s, 1.47 * s), mat=m_sil, bisel=0.03 * s, centro=True))
        partes.append(self.caja(f"{nombre}_respaldo_silla", (0.48 * s, 0.12 * s, 0.16 * s), pos=P(0, 0.28 * s, 1.55 * s), mat=m_sil, bisel=0.02 * s, centro=True))
        partes.append(self.caja(f"{nombre}_arnes_pecho", (0.64 * s, 0.10 * s, 0.12 * s), pos=P(0, -0.76 * s, 1.18 * s), mat=m_oro, bisel=0.015 * s, centro=True))
        self.es_figura = True
        return {"partes": [p.name for p in partes], "largo": largo, "altura_silla": oz + 1.55 * s}

    def caja_botin_tactica(
        self,
        nombre: str,
        pos=(0, 0, 0),
        tam=(0.76, 0.48, 0.42),
        mat_caja="#4E4234",
        mat_metal="#30363E",
        mat_luz="#35E88A",
    ) -> dict[str, Any]:
        """Caja de botín militar AAA (estilo PUBG Mobile) con esquineros reforzados, tapa biselada, broches y baliza verde."""
        ox, oy, oz = _vec3(pos)
        wx, wy, wz = [max(0.15, float(v)) for v in _vec3(tam, (0.76, 0.48, 0.42))]
        m_box = self.mat(f"{nombre}_caja", mat_caja, "madera", rugosidad=0.62) if isinstance(mat_caja, str) else mat_caja
        m_met = self.mat(f"{nombre}_metal", mat_metal, "acero", rugosidad=0.35, metal=0.82) if isinstance(mat_metal, str) else mat_metal
        m_luz = self.mat(f"{nombre}_luz", mat_luz, "emisivo", emisivo=4.5) if isinstance(mat_luz, str) else mat_luz

        partes: list[Any] = []
        # Base y tapa ligeramente sobresaliente
        partes.append(self.caja(f"{nombre}_base", (wx, wy, wz * 0.78), pos=(ox, oy, oz + wz * 0.39), mat=m_box, bisel=0.015, centro=True))
        partes.append(self.caja(f"{nombre}_tapa", (wx * 1.04, wy * 1.05, wz * 0.24), pos=(ox, oy, oz + wz * 0.88), mat=m_box, bisel=0.018, centro=True))
        # Bandas metálicas de refuerzo + esquineros + broches frontales
        for sx in (-1, 1):
            partes.append(self.caja(f"{nombre}_banda_{sx}", (wx * 0.10, wy * 1.07, wz * 1.02), pos=(ox + sx * wx * 0.34, oy, oz + wz * 0.51), mat=m_met, bisel=0.008, centro=True))
            partes.append(self.caja(f"{nombre}_broche_{sx}", (wx * 0.08, 0.04, wz * 0.24), pos=(ox + sx * wx * 0.22, oy - wy * 0.53, oz + wz * 0.76), mat=m_met, bisel=0.005, centro=True))
            partes.append(self.caja(f"{nombre}_asa_{sx}", (0.04, wy * 0.36, 0.05), pos=(ox + sx * (wx * 0.52), oy, oz + wz * 0.55), mat=m_met, centro=True))
        # Baliza luminosa verde de botín (humo/señal)
        partes.append(self.caja(f"{nombre}_franja_luz", (wx * 0.42, 0.03, 0.04), pos=(ox, oy - wy * 0.53, oz + wz * 0.44), mat=m_luz, centro=True))
        partes.append(self.cilindro(f"{nombre}_baliza", radio=0.06, alto=0.06, pos=(ox, oy, oz + wz * 1.03), mat=m_luz, centro=True))
        return {"partes": [p.name for p in partes], "tam": (wx, wy, wz)}


# ----------------------------------------------------------------------------- Parámetros tolerantes (2026-11-24)
# Los modelos a veces inventan parámetros (p. ej. cilindro(..., color="#000")): antes eso tumbaba TODO el modelo con
# «TypeError: got an unexpected keyword argument». Ahora `color=`/`material=` se traducen a `mat=` y cualquier otro
# parámetro inexistente se ignora y queda anotado en kit.avisos (sale en meta.json y en el mensaje final).
import functools as _functools
import inspect as _inspect

_ALIAS_MAT = ("color", "colour", "material", "mat_color", "colores")
_ALIAS_PARAM_MAP: dict[str, tuple[str, ...]] = {
    "size": ("tam",),
    "tamano": ("tam",),
    "dimensions": ("tam",),
    "location": ("pos",),
    "posicion": ("pos",),
    "center": ("pos",),
    "rotation": ("rot",),
    "radius": ("radio",),
    "height": ("alto", "largo"),
    "altura": ("alto", "largo"),
    "largo": ("alto",),
    "segs": ("lados", "seg"),
    "segments": ("lados", "seg"),
    "segmentos": ("lados", "seg"),
    "vertices": ("lados", "seg"),
    "lados_mayor": ("seg_mayor",),
    "lados_menor": ("seg_menor",),
    "bevel": ("bisel",),
    "scale": ("escala",),
}
_METODOS_TOLERANTES = (
    "caja", "cilindro", "esfera", "capsula", "toro", "torno", "extruir", "tubo_curvo", "loft", "aletas",
    "engranaje", "resorte", "tornillo", "texto_3d", "malla", "conectar", "patron_circular", "patron_lineal",
    "espejo", "booleana", "unir", "suavizar", "biselar", "subdividir", "humanoide", "cuadrupedo", "casa", "casa_completa",
    "prisma_trapecio", "simetria_x", "grupo", "remesh_organico", "mecha",
    "tubo_perfil", "loft_secciones", "capucha", "cabeza_estilizada", "correa", "mochila", "mancha_superficie",
    "contar_poligonos", "desplazar_relieve", "densificar_escena",
    "rifle_tactico", "montura_espectral", "caja_botin_tactica",
)


def _tolerante(fn: Callable[..., Any]) -> Callable[..., Any]:
    params = _inspect.signature(fn).parameters
    validos = [p for p in params if p != "self"]

    @_functools.wraps(fn)
    def envoltura(self, *args, **kwargs):
        if "mat" in params:
            for alias in _ALIAS_MAT:
                if alias in kwargs and alias not in params:
                    valor = kwargs.pop(alias)
                    if kwargs.get("mat") is None or (isinstance(valor, str) and valor.strip().startswith("#")):
                        if kwargs.get("mat") is not None:
                            self.avisos.append("%s(): «%s=%s» reemplazó a mat= (usa solo mat=)" % (fn.__name__, alias, valor))
                        kwargs["mat"] = valor
        for alias, destinos in _ALIAS_PARAM_MAP.items():
            if alias in kwargs and alias not in params:
                for dest in destinos:
                    if dest in params and dest not in kwargs:
                        kwargs[dest] = kwargs.pop(alias)
                        break
        for k in [k for k in kwargs if k not in params]:
            kwargs.pop(k)
            self.avisos.append("%s(): ignoré el parámetro inexistente «%s» (válidos: %s)" % (fn.__name__, k, ", ".join(validos)))
        return fn(self, *args, **kwargs)

    return envoltura


for _nombre_m in _METODOS_TOLERANTES:
    setattr(Matick3DKit, _nombre_m, _tolerante(getattr(Matick3DKit, _nombre_m)))
del _nombre_m


# ----------------------------------------------------------------------------- Memoria de Aprendizaje 3D (sin reciclar modelos)
def _leer_lecciones_3d() -> list[dict[str, Any]]:
    try:
        datos = json.loads(ARCHIVO_LECCIONES_3D.read_text(encoding="utf-8"))
        if isinstance(datos, list):
            return [x for x in datos if isinstance(x, dict)]
    except (OSError, ValueError):
        pass
    return []


def guardar_leccion_3d(
    pedido: str,
    categoria: str,
    codigo: str,
    metricas: dict[str, Any] | None = None,
    errores_corregidos: list[str] | None = None,
) -> dict[str, Any]:
    """Guarda ÚNICAMENTE la técnica constructiva y los errores aprendidos (jamás código literal para copiar)."""
    metodos_usados: list[str] = []
    try:
        arbol = ast.parse(codigo or "")
        vistos_m: set[str] = set()
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute):
                if isinstance(nodo.func.value, ast.Name) and nodo.func.value.id == "kit":
                    nm = str(nodo.func.attr)
                    if nm not in vistos_m:
                        vistos_m.add(nm)
                        metodos_usados.append(nm)
    except SyntaxError:
        pass

    met = metricas or {}
    cal = met.get("calidad_diseno") or {}
    n_obj = int(cal.get("objetos_malla") or met.get("objetos") or 0)
    n_mats = int(cal.get("materiales_distintos") or 0)
    err_limpios = [
        re.sub(r"\s+", " ", str(e or "")).strip()[:160]
        for e in (errores_corregidos or []) if str(e or "").strip()
    ][:4]
    pedido_corto = re.sub(r"\s+", " ", str(pedido or "modelo 3D")).strip()[:90]
    if re.search(r"(?:desde chat local|dialogo_pc|if the task is open|eso no se parece|nada que ver)", pedido_corto, re.I):
        pedido_corto = f"Diseño 3D ({categoria or 'general'})"
    tecnica = (
        f"Categoría '{categoria}': modelado multiparte ({n_obj} piezas, {n_mats} materiales PBR) "
        f"combinando {', '.join('kit.' + m for m in metodos_usados[:10]) or 'geometría modular'}."
    )
    entrada = {
        "fecha": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "categoria": str(categoria or "general")[:40],
        "tema": pedido_corto,
        "tecnica": tecnica[:340],
        "errores_evitar": err_limpios,
        "metodos": metodos_usados[:12],
    }

    ARCHIVO_LECCIONES_3D.parent.mkdir(parents=True, exist_ok=True)
    actuales = _leer_lecciones_3d()
    # Deduplicar entradas idénticas de misma técnica y errores
    clave_nueva = (entrada["categoria"], tuple(entrada["metodos"]), tuple(entrada["errores_evitar"]))
    filtradas = [
        x for x in actuales
        if (x.get("categoria"), tuple(x.get("metodos") or []), tuple(x.get("errores_evitar") or [])) != clave_nueva
    ]
    filtradas.insert(0, entrada)
    ARCHIVO_LECCIONES_3D.write_text(json.dumps(filtradas[:50], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return entrada


def resumen_aprendizaje_3d(pedido: str = "", limite: int = 5) -> str:
    """Resume lecciones técnicas previas + Memoria Evolutiva 3D (prohibiendo reciclar o copiar modelos anteriores)."""
    bloque_evo = ""
    try:
        from . import memoria_creativa
        bloque_evo = memoria_creativa.contexto_evolutivo_3d(pedido, motor="blender")
    except Exception:  # noqa: BLE001
        bloque_evo = ""

    lecciones = _leer_lecciones_3d()
    reglas_fijas = [
        "- Nunca recicles ni imites la forma de modelos anteriores ni caigas en figuras robóticas genéricas: diseña cada modelo 100 % fiel al pedido y referencias actuales.",
        "- Usa kit.tubo_perfil, kit.loft_secciones, kit.capucha, kit.cabeza_estilizada, kit.correa, kit.mochila y kit.mancha_superficie para personajes orgánicos con rostro, cabello, ropa y accesorios 360°.",
        "- Para peluches o telas afelpadas usa mat(..., tipo='peluche'); para correas/mochilas usa tipo='cuero'; para cabello usa tipo='cabello'.",
    ]
    palabras = {w for w in re.findall(r"[a-z0-9]{4,}", (pedido or "").lower())}
    puntuadas: list[tuple[int, dict[str, Any]]] = []
    for lec in lecciones:
        txt_l = (str(lec.get("tema") or "") + " " + str(lec.get("categoria") or "")).lower()
        score = sum(2 for w in palabras if w in txt_l) + (1 if lec.get("errores_evitar") else 0)
        puntuadas.append((score, lec))
    puntuadas.sort(key=lambda it: it[0], reverse=True)

    lineas = [bloque_evo] if bloque_evo else []
    lineas.append(
        "=== MEMORIA DE OFICIO 3D APRENDIDO (aplica la TÉCNICA aprendida; PROHIBIDO repetir modelos anteriores, cada escena se diseña desde cero para el pedido actual) ==="
    )
    lineas.extend(reglas_fijas)
    errores_vistos: set[str] = set()
    for _, lec in puntuadas[:max(1, int(limite))]:
        lineas.append(f"- Técnica ({lec.get('categoria', 'general')}): {lec.get('tecnica', '')}")
        for err in lec.get("errores_evitar") or []:
            if err not in errores_vistos:
                errores_vistos.add(err)
                lineas.append(f"  · Error aprendido a NO repetir: {err}")
    return "\n".join(lineas)


def firmas_api() -> dict[str, str]:
    """Firma real de cada método público de Matick3DKit (para documentar y para el prompt)."""
    salida = {}
    for nombre in sorted(dir(Matick3DKit)):
        if nombre.startswith("_"):
            continue
        fn = getattr(Matick3DKit, nombre)
        if callable(fn):
            sig = _inspect.signature(_inspect.unwrap(fn))
            salida[nombre] = "kit.%s%s" % (nombre, str(sig).replace("(self, ", "(").replace("(self)", "()"))
    return salida
