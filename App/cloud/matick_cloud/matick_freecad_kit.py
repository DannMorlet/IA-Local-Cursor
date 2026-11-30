"""Kit paramétrico CAD BRep real de Matick para FreeCAD 1.1.4 (OpenCASCADE).

Incluye:
- Validador AST estricto (sandbox) para ejecutar scripts CAD en FreeCADCmd sin riesgo al sistema.
- Constructor `MatickFreeCADKit` en MILÍMETROS reales (Z arriba, X derecha, -Y frente):
  sólidos exactos (`caja`, `cilindro`, `cono`, `esfera`, `toro`, `prisma_trapecio`, `extruir`,
  `revolucion`, `loft`, `tubo_curvo`, `engranaje`, `resorte`, `conectar`), operaciones booleanas
  (`unir`, `cortar`, `interseccion`, `agujero`), acabados (`redondear`, `achaflanar`) y
  patrones/simetría (`espejo`, `simetria_x`, `patron_circular`, `patron_lineal`).
"""
from __future__ import annotations

import ast
import functools
import inspect
import math
import random
import re
from typing import Any

_MAX_SCRIPT_CHARS = 45000

IMPORTS_PERMITIDOS = {
    "FreeCAD", "Part", "Draft", "math", "random", "itertools",
    "functools", "collections", "statistics", "matick_freecad_kit",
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

FC_METODOS_BLOQUEADOS = {
    "open", "openDocument", "saveAs", "saveCopy", "export", "insert",
    "exportStl", "exportStep", "exportIges", "exportBrep", "read", "write",
}


def validar_script_freecad(codigo: str) -> None:
    """Valida sintaxis y seguridad AST de un script paramétrico FreeCAD antes de ejecutarlo."""
    if not isinstance(codigo, str) or not codigo.strip():
        raise ValueError("El script CAD de FreeCAD está vacío.")
    if len(codigo) > _MAX_SCRIPT_CHARS:
        raise ValueError("El script CAD excede el límite de %d caracteres." % _MAX_SCRIPT_CHARS)
    try:
        arbol = ast.parse(codigo, filename="script_freecad.py", mode="exec")
    except SyntaxError as exc:
        raise ValueError("Error de sintaxis en línea %s: %s" % (exc.lineno or "?", exc.msg)) from exc

    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                raiz = alias.name.split(".", 1)[0]
                if raiz in MODULOS_BLOQUEADOS or raiz not in IMPORTS_PERMITIDOS:
                    raise ValueError("Importación no permitida en FreeCAD sandbox: '%s'." % alias.name)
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
            if nodo.attr in FC_METODOS_BLOQUEADOS:
                raise ValueError("Operación de E/S bloqueada en script FreeCAD: '.%s'." % nodo.attr)
        elif isinstance(nodo, ast.Call):
            if isinstance(nodo.func, ast.Name):
                if nodo.func.id in FUNCIONES_BLOQUEADAS:
                    raise ValueError("Llamada restringida: '%s()'." % nodo.func.id)
                if nodo.func.id == "type" and len(nodo.args) >= 3:
                    raise ValueError("No se permite type() dinámico de 3 argumentos.")


def _import_seguro(name: str, globals=None, locals=None, fromlist=(), level: int = 0):
    if level != 0:
        raise ImportError("Importaciones relativas no permitidas.")
    raiz = str(name or "").split(".", 1)[0]
    if raiz in MODULOS_BLOQUEADOS or raiz not in IMPORTS_PERMITIDOS:
        raise ImportError("Módulo no permitido en sandbox FreeCAD: %s" % name)
    return __import__(name, globals, locals, fromlist, 0)


def builtins_seguros() -> dict[str, Any]:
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


_COLORES = {
    "rojo": "#D0342C", "azul": "#2F6FDE", "verde": "#3E9B4F", "amarillo": "#F5C93A",
    "naranja": "#F08A24", "morado": "#7A4BC2", "negro": "#1D2026", "blanco": "#F2F3F5",
    "gris": "#8A94A0", "acero": "#6C7684", "aluminio": "#BFC6CF", "cromo": "#DCE2EA",
    "oro": "#E0B03C", "dorado": "#E0B03C", "cobre": "#C86F44", "bronce": "#9E7843",
    "plastico": "#3B82F6", "goma": "#1F2228", "vidrio": "#8FD3FF", "madera": "#8A5A2B",
}


def _norm_color(c: Any) -> str:
    t = str(c or "#8C9AA8").strip()
    t = _COLORES.get(t.lower(), t)
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", t):
        return t.upper()
    if re.fullmatch(r"#[0-9A-Fa-f]{3}", t):
        return ("#" + "".join(ch * 2 for ch in t[1:])).upper()
    if re.fullmatch(r"[0-9A-Fa-f]{6}", t):
        return "#" + t.upper()
    return "#8C9AA8"


def _vec3(v: Any, defecto=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        return (f, f, f)
    if not isinstance(v, (str, bytes, dict)) and hasattr(v, "__len__") and hasattr(v, "__getitem__"):
        try:
            if len(v) >= 2:
                return (float(v[0]), float(v[1]), float(v[2]) if len(v) >= 3 else float(defecto[2]))
        except (TypeError, ValueError):
            pass
    return defecto


class PiezaCAD:
    """Envoltorio ligero de una pieza BRep en el documento de FreeCAD."""

    def __init__(self, nombre: str, shape: Any, color: str = "#8C9AA8", material: str = "metal") -> None:
        self.nombre = str(nombre)[:60]
        self.shape = shape
        self.color = _norm_color(color)
        self.material = str(material or "metal").strip().lower()
        self.activa = True

    def __repr__(self) -> str:
        return f"PiezaCAD({self.nombre!r})"


class MatickFreeCADKit:
    """Constructor paramétrico BRep real dentro de FreeCAD 1.1.4 (unidades en MILÍMETROS)."""

    def __init__(self, doc: Any) -> None:
        import FreeCAD as App
        import Part

        self._App = App
        self._Part = Part
        self.doc = doc
        self.piezas: list[PiezaCAD] = []
        self._por_nombre: dict[str, PiezaCAD] = {}
        self._reemplazos: dict[int, PiezaCAD] = {}
        self.avisos: list[str] = []

    def _nombre_unico(self, base: str) -> str:
        limpio = re.sub(r"[^A-Za-z0-9_ -]", "_", str(base or "Pieza")).strip()[:52] or "Pieza"
        cand = limpio
        i = 2
        while cand.casefold() in self._por_nombre:
            cand = f"{limpio}_{i}"
            i += 1
        return cand

    def _registrar(self, nombre: str, shape: Any, color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        nom = self._nombre_unico(nombre)
        pz = PiezaCAD(nom, shape, color=color, material=material)
        self.piezas.append(pz)
        self._por_nombre[nom.casefold()] = pz
        return pz

    def _resolver(self, ref: Any) -> PiezaCAD | None:
        if isinstance(ref, PiezaCAD):
            if ref.activa:
                return ref
            return self._reemplazos.get(id(ref))
        if isinstance(ref, str):
            p = self._por_nombre.get(ref.strip().casefold())
            if p and p.activa:
                return p
            if p:
                return self._reemplazos.get(id(p))
        return None

    def _desactivar(self, pz: PiezaCAD, reemplazo: PiezaCAD | None = None) -> None:
        pz.activa = False
        if reemplazo is not None:
            self._reemplazos[id(pz)] = reemplazo

    def _transformar(self, shape: Any, pos=(0, 0, 0), rot=(0, 0, 0)) -> Any:
        App = self._App
        px, py, pz = _vec3(pos)
        rx, ry, rz = _vec3(rot)
        sh = shape.copy()
        if any(abs(a) > 1e-6 for a in (rx, ry, rz)):
            rot_obj = App.Rotation(rz, ry, rx)  # yaw(Z), pitch(Y), roll(X) en grados
            sh = sh.transformGeometry(App.Placement(App.Vector(0, 0, 0), rot_obj).toMatrix()) if False else sh
            sh.Placement = App.Placement(App.Vector(px, py, pz), rot_obj).multiply(sh.Placement)
        elif any(abs(v) > 1e-6 for v in (px, py, pz)):
            sh.translate(App.Vector(px, py, pz))
        return sh

    def _aplicar_acabado(self, shape: Any, chaflan: float = 0.0, redondeo: float = 0.0) -> Any:
        sh = shape
        if redondeo and float(redondeo) > 1e-3 and getattr(sh, "Edges", None):
            r = float(redondeo)
            for factor in (1.0, 0.5, 0.25):
                try:
                    cand = sh.makeFillet(r * factor, sh.Edges)
                    if cand.isValid() and getattr(cand, "Volume", 0) > 0:
                        sh = cand
                        break
                except Exception:  # noqa: BLE001
                    continue
        if chaflan and float(chaflan) > 1e-3 and getattr(sh, "Edges", None):
            d = float(chaflan)
            for factor in (1.0, 0.5, 0.25):
                try:
                    cand = sh.makeChamfer(d * factor, sh.Edges)
                    if cand.isValid() and getattr(cand, "Volume", 0) > 0:
                        sh = cand
                        break
                except Exception:  # noqa: BLE001
                    continue
        return sh

    # ------------------------------------------------------------------ Primitivas y constructores BRep
    def caja(self, nombre: str, tam=(20.0, 20.0, 20.0), pos=(0, 0, 0), rot=(0, 0, 0),
             centro: bool = False, color: str = "#8C9AA8", material: str = "metal",
             chaflan: float = 0.0, redondeo: float = 0.0) -> PiezaCAD:
        App, Part = self._App, self._Part
        sx, sy, sz = (max(0.1, float(v)) for v in _vec3(tam, (20.0, 20.0, 20.0)))
        sh = Part.makeBox(sx, sy, sz, App.Vector(-sx * 0.5, -sy * 0.5, -sz * 0.5 if centro else 0.0))
        sh = self._aplicar_acabado(sh, chaflan=chaflan, redondeo=redondeo)
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def cilindro(self, nombre: str, radio: float = 10.0, alto: float = 20.0,
                 pos=(0, 0, 0), rot=(0, 0, 0), hueco: float = 0.0, angulo: float = 360.0,
                 centro: bool = False, color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        r = max(0.1, float(radio))
        h = max(0.1, float(alto))
        ang = max(1.0, min(360.0, float(angulo)))
        z0 = -h * 0.5 if centro else 0.0
        sh = Part.makeCylinder(r, h, App.Vector(0, 0, z0), App.Vector(0, 0, 1), ang)
        r_in = float(hueco or 0.0)
        if 0.05 < r_in < r - 0.05:
            cort = Part.makeCylinder(r_in, h + 1.0, App.Vector(0, 0, z0 - 0.5), App.Vector(0, 0, 1), ang)
            sh = sh.cut(cort)
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def cono(self, nombre: str, radio_base: float = 10.0, radio_top: float = 0.0, alto: float = 20.0,
             pos=(0, 0, 0), rot=(0, 0, 0), centro: bool = False, color: str = "#8C9AA8",
             material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        r1 = max(0.0, float(radio_base))
        r2 = max(0.0, float(radio_top))
        if r1 < 0.05 and r2 < 0.05:
            r1 = 5.0
        h = max(0.1, float(alto))
        z0 = -h * 0.5 if centro else 0.0
        sh = Part.makeCone(r1, r2, h, App.Vector(0, 0, z0), App.Vector(0, 0, 1))
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def esfera(self, nombre: str, radio: float = 10.0, pos=(0, 0, 0),
               color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        r = max(0.1, float(radio))
        px, py, pz = _vec3(pos)
        sh = Part.makeSphere(r, App.Vector(px, py, pz))
        return self._registrar(nombre, sh, color=color, material=material)

    def toro(self, nombre: str, radio_mayor: float = 20.0, radio_menor: float = 4.0,
             pos=(0, 0, 0), rot=(0, 0, 0), color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        Part = self._Part
        r1 = max(0.5, float(radio_mayor))
        r2 = max(0.1, min(r1 * 0.9, float(radio_menor)))
        sh = Part.makeTorus(r1, r2)
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def prisma_trapecio(self, nombre: str, tam_base=(30.0, 30.0), tam_top=(20.0, 22.0),
                        alto: float = 25.0, desplazamiento_top=(0.0, 0.0),
                        pos=(0, 0, 0), rot=(0, 0, 0), centro: bool = False,
                        color: str = "#8C9AA8", material: str = "metal", chaflan: float = 0.0) -> PiezaCAD:
        App, Part = self._App, self._Part
        bx, by = max(0.2, float(tam_base[0])) * 0.5, max(0.2, float(tam_base[1])) * 0.5
        tx, ty = max(0.2, float(tam_top[0])) * 0.5, max(0.2, float(tam_top[1])) * 0.5
        dx, dy = float(desplazamiento_top[0]), float(desplazamiento_top[1])
        h = max(0.2, float(alto))
        z0, z1 = (-h * 0.5, h * 0.5) if centro else (0.0, h)
        w0 = Part.makePolygon([
            App.Vector(-bx, -by, z0), App.Vector(bx, -by, z0),
            App.Vector(bx, by, z0), App.Vector(-bx, by, z0), App.Vector(-bx, -by, z0),
        ])
        w1 = Part.makePolygon([
            App.Vector(-tx + dx, -ty + dy, z1), App.Vector(tx + dx, -ty + dy, z1),
            App.Vector(tx + dx, ty + dy, z1), App.Vector(-tx + dx, ty + dy, z1), App.Vector(-tx + dx, -ty + dy, z1),
        ])
        sh = Part.makeLoft([w0, w1], True, True)
        sh = self._aplicar_acabado(sh, chaflan=chaflan)
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def extruir(self, nombre: str, puntos_xy: list[tuple[float, float]], alto: float = 10.0,
                pos=(0, 0, 0), rot=(0, 0, 0), centro: bool = False,
                color: str = "#8C9AA8", material: str = "metal",
                chaflan: float = 0.0, redondeo: float = 0.0) -> PiezaCAD:
        App, Part = self._App, self._Part
        pts = [(float(p[0]), float(p[1])) for p in (puntos_xy or [])]
        if len(pts) < 3:
            raise ValueError("extruir('%s') requiere al menos 3 puntos XY." % nombre)
        h = max(0.1, float(alto))
        z0 = -h * 0.5 if centro else 0.0
        vecs = [App.Vector(x, y, z0) for x, y in pts]
        if (vecs[0] - vecs[-1]).Length > 1e-5:
            vecs.append(vecs[0])
        wire = Part.makePolygon(vecs)
        face = Part.Face(wire)
        sh = face.extrude(App.Vector(0, 0, h))
        sh = self._aplicar_acabado(sh, chaflan=chaflan, redondeo=redondeo)
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def revolucion(self, nombre: str, perfil_rz: list[tuple[float, float]], angulo: float = 360.0,
                   pos=(0, 0, 0), rot=(0, 0, 0), color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        pts = [(max(0.0, float(r)), float(z)) for r, z in (perfil_rz or [])]
        if len(pts) < 2:
            raise ValueError("revolucion('%s') requiere al menos 2 puntos (radio, z)." % nombre)
        vecs = [App.Vector(r, 0.0, z) for r, z in pts]
        # Cerrar contra el eje Z si el perfil no empieza/termina en r=0 y no está cerrado
        if (vecs[0] - vecs[-1]).Length > 1e-4:
            if vecs[-1].x > 1e-4:
                vecs.append(App.Vector(0.0, 0.0, vecs[-1].z))
            if vecs[0].x > 1e-4:
                vecs.append(App.Vector(0.0, 0.0, vecs[0].z))
            vecs.append(vecs[0])
        wire = Part.makePolygon(vecs)
        face = Part.Face(wire)
        sh = face.revolve(App.Vector(0, 0, 0), App.Vector(0, 0, 1), max(1.0, min(360.0, float(angulo))))
        sh = self._transformar(sh, pos=pos, rot=rot)
        return self._registrar(nombre, sh, color=color, material=material)

    def loft(self, nombre: str, secciones_3d: list[list[tuple[float, float, float]]],
             solido: bool = True, reglado: bool = False,
             color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        wires = []
        for sec in secciones_3d or []:
            vecs = [App.Vector(*_vec3(p)) for p in sec]
            if len(vecs) < 3:
                continue
            if (vecs[0] - vecs[-1]).Length > 1e-4:
                vecs.append(vecs[0])
            wires.append(Part.makePolygon(vecs))
        if len(wires) < 2:
            raise ValueError("loft('%s') requiere al menos 2 secciones cerradas." % nombre)
        sh = Part.makeLoft(wires, bool(solido), bool(reglado))
        return self._registrar(nombre, sh, color=color, material=material)

    def tubo_curvo(self, nombre: str, puntos_3d: list[tuple[float, float, float]],
                   radio: float = 4.0, hueco: float = 0.0,
                   color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        vecs = [App.Vector(*_vec3(p)) for p in (puntos_3d or [])]
        if len(vecs) < 2:
            raise ValueError("tubo_curvo('%s') requiere al menos 2 puntos 3D." % nombre)
        r = max(0.2, float(radio))
        if len(vecs) >= 3:
            curva = Part.BSplineCurve()
            curva.interpolate(vecs)
            tray = Part.Wire([curva.toShape()])
            tang = curva.tangent(curva.FirstParameter)[0]
        else:
            tray = Part.Wire([Part.makeLine(vecs[0], vecs[1])])
            tang = (vecs[1] - vecs[0]).normalize()
        circ = Part.Wire([Part.makeCircle(r, vecs[0], tang)])
        sh = tray.makePipeShell([circ], True, True)
        r_in = float(hueco or 0.0)
        if 0.1 < r_in < r - 0.1:
            try:
                circ_in = Part.Wire([Part.makeCircle(r_in, vecs[0], tang)])
                sh_in = tray.makePipeShell([circ_in], True, True)
                sh = sh.cut(sh_in)
            except Exception:  # noqa: BLE001
                pass
        return self._registrar(nombre, sh, color=color, material=material)

    def engranaje(self, nombre: str, radio: float = 25.0, dientes: int = 18, grosor: float = 8.0,
                  agujero: float = 6.0, pos=(0, 0, 0), rot=(0, 0, 0),
                  color: str = "#8C9AA8", material: str = "acero") -> PiezaCAD:
        r_ext = max(3.0, float(radio))
        n = max(6, min(72, int(dientes)))
        h = max(0.5, float(grosor))
        r_raiz = r_ext * 0.82
        pts: list[tuple[float, float]] = []
        paso = 2.0 * math.pi / n
        for i in range(n):
            a0 = i * paso
            pts.append((r_raiz * math.cos(a0), r_raiz * math.sin(a0)))
            pts.append((r_ext * math.cos(a0 + paso * 0.18), r_ext * math.sin(a0 + paso * 0.18)))
            pts.append((r_ext * math.cos(a0 + paso * 0.44), r_ext * math.sin(a0 + paso * 0.44)))
            pts.append((r_raiz * math.cos(a0 + paso * 0.62), r_raiz * math.sin(a0 + paso * 0.62)))
        pz = self.extruir(nombre, pts, alto=h, pos=pos, rot=rot, color=color, material=material)
        r_ag = float(agujero or 0.0)
        if 0.2 < r_ag < r_raiz * 0.82:
            self.agujero(pz, pos=pos, radio=r_ag, profundidad=h + 4.0, eje="Z")
        return pz

    def resorte(self, nombre: str, radio: float = 12.0, radio_alambre: float = 2.0,
                paso: float = 6.0, alto: float = 40.0, pos=(0, 0, 0),
                color: str = "#A0A8B2", material: str = "acero") -> PiezaCAD:
        App, Part = self._App, self._Part
        r = max(1.0, float(radio))
        ra = max(0.2, min(r * 0.45, float(radio_alambre)))
        p = max(ra * 2.2, float(paso))
        h = max(p, float(alto))
        helice = Part.makeHelix(p, h, r)
        p0 = helice.Vertexes[0].Point
        e0 = helice.Edges[0]
        tang = e0.tangentAt(e0.FirstParameter)
        circ = Part.Wire([Part.makeCircle(ra, p0, tang)])
        sh = Part.Wire(helice.Edges).makePipeShell([circ], True, True)
        sh = self._transformar(sh, pos=pos)
        return self._registrar(nombre, sh, color=color, material=material)

    def conectar(self, nombre: str, p1, p2, radio: float = 4.0, tam_seccion=None,
                 color: str = "#8C9AA8", material: str = "metal") -> PiezaCAD:
        App, Part = self._App, self._Part
        v1 = App.Vector(*_vec3(p1))
        v2 = App.Vector(*_vec3(p2))
        d = v2 - v1
        largo = max(0.2, d.Length)
        mid = (v1 + v2) * 0.5
        if isinstance(tam_seccion, (list, tuple)) and len(tam_seccion) >= 2:
            sx, sy = max(0.2, float(tam_seccion[0])), max(0.2, float(tam_seccion[1]))
            sh = Part.makeBox(sx, sy, largo, App.Vector(-sx * 0.5, -sy * 0.5, -largo * 0.5))
        else:
            sh = Part.makeCylinder(max(0.2, float(radio)), largo, App.Vector(0, 0, -largo * 0.5), App.Vector(0, 0, 1))
        if d.Length > 1e-5:
            rot = App.Rotation(App.Vector(0, 0, 1), d)
            sh.Placement = App.Placement(mid, rot).multiply(sh.Placement)
        return self._registrar(nombre, sh, color=color, material=material)

    # ------------------------------------------------------------------ Booleanas, ingeniería y patrones
    def unir(self, nombre: str, objetos: list[Any], color: str | None = None, material: str | None = None) -> PiezaCAD | None:
        vivos = [self._resolver(o) for o in (objetos or [])]
        vivos = [p for p in vivos if p is not None]
        if not vivos:
            return None
        if len(vivos) == 1:
            return vivos[0]
        sh = vivos[0].shape.copy()
        for p in vivos[1:]:
            sh = sh.fuse(p.shape)
        try:
            sh = sh.removeSplitter()
        except Exception:  # noqa: BLE001
            pass
        nuevo = self._registrar(nombre, sh, color=color or vivos[0].color, material=material or vivos[0].material)
        for p in vivos:
            self._desactivar(p, reemplazo=nuevo)
        return nuevo

    def cortar(self, destino: Any, cortador: Any, eliminar_cortador: bool = True) -> PiezaCAD | None:
        dst = self._resolver(destino)
        crt = self._resolver(cortador)
        if dst is None or crt is None:
            return dst
        dst.shape = dst.shape.cut(crt.shape)
        if eliminar_cortador:
            self._desactivar(crt, reemplazo=dst)
        return dst

    def interseccion(self, nombre: str, a: Any, b: Any, color: str | None = None, material: str | None = None) -> PiezaCAD | None:
        pa, pb = self._resolver(a), self._resolver(b)
        if pa is None or pb is None:
            return None
        sh = pa.shape.common(pb.shape)
        nuevo = self._registrar(nombre, sh, color=color or pa.color, material=material or pa.material)
        self._desactivar(pa, reemplazo=nuevo)
        self._desactivar(pb, reemplazo=nuevo)
        return nuevo

    def agujero(self, destino: Any, pos=(0, 0, 0), radio: float = 4.0, profundidad: float = 50.0,
                eje: str = "Z", avellanado: float = 0.0) -> PiezaCAD | None:
        App, Part = self._App, self._Part
        dst = self._resolver(destino)
        if dst is None:
            return None
        px, py, pz = _vec3(pos)
        r = max(0.1, float(radio))
        prof = max(0.2, float(profundidad))
        e = str(eje or "Z").strip().upper()
        dir_v = App.Vector(1, 0, 0) if e == "X" else (App.Vector(0, 1, 0) if e == "Y" else App.Vector(0, 0, 1))
        base_v = App.Vector(px, py, pz) - dir_v * (prof * 0.5)
        cil = Part.makeCylinder(r, prof, base_v, dir_v)
        dst.shape = dst.shape.cut(cil)
        if avellanado and float(avellanado) > 0.1:
            av = float(avellanado)
            cono_av = Part.makeCone(r + av, r, av, App.Vector(px, py, pz) + dir_v * (prof * 0.5 - av), dir_v)
            dst.shape = dst.shape.cut(cono_av)
        return dst

    def redondear(self, obj: Any, radio: float = 1.5) -> PiezaCAD | None:
        pz = self._resolver(obj)
        if pz is None:
            return None
        pz.shape = self._aplicar_acabado(pz.shape, redondeo=float(radio))
        return pz

    def achaflanar(self, obj: Any, distancia: float = 1.5) -> PiezaCAD | None:
        pz = self._resolver(obj)
        if pz is None:
            return None
        pz.shape = self._aplicar_acabado(pz.shape, chaflan=float(distancia))
        return pz

    def espejo(self, obj: Any, eje: str = "X", copiar: bool = True) -> PiezaCAD | None:
        App = self._App
        pz = self._resolver(obj)
        if pz is None:
            return None
        e = str(eje or "X").strip().upper()
        normal = App.Vector(1, 0, 0) if e == "X" else (App.Vector(0, 1, 0) if e == "Y" else App.Vector(0, 0, 1))
        sh_m = pz.shape.mirror(App.Vector(0, 0, 0), normal)
        if copiar:
            nom = pz.nombre.replace("_izq", "_der") if "_izq" in pz.nombre else (
                pz.nombre.replace("_der", "_izq") if "_der" in pz.nombre else pz.nombre + "_sim"
            )
            return self._registrar(nom, sh_m, color=pz.color, material=pz.material)
        pz.shape = sh_m
        return pz

    def simetria_x(self, objetos: list[Any]) -> list[PiezaCAD]:
        lista = objetos if isinstance(objetos, (list, tuple)) else [objetos]
        clones = []
        for item in lista:
            cl = self.espejo(item, eje="X", copiar=True)
            if cl is not None:
                clones.append(cl)
        return clones

    def patron_circular(self, obj: Any, n: int = 6, centro=(0, 0, 0), radio: float = 0.0,
                        eje: str = "Z", rotar: bool = True) -> list[PiezaCAD]:
        App = self._App
        pz = self._resolver(obj)
        if pz is None:
            return []
        cnt = max(2, min(48, int(n)))
        cx, cy, cz = _vec3(centro)
        e = str(eje or "Z").strip().upper()
        ax = App.Vector(1, 0, 0) if e == "X" else (App.Vector(0, 1, 0) if e == "Y" else App.Vector(0, 0, 1))
        rad = float(radio or 0.0)
        salida = [pz]
        for i in range(1, cnt):
            ang = 360.0 * i / cnt
            sh = pz.shape.copy()
            if rad > 1e-4:
                a_r = math.radians(ang)
                if e == "Z":
                    sh.translate(App.Vector(rad * (math.cos(a_r) - 1.0), rad * math.sin(a_r), 0.0))
                elif e == "Y":
                    sh.translate(App.Vector(rad * (math.cos(a_r) - 1.0), 0.0, rad * math.sin(a_r)))
                else:
                    sh.translate(App.Vector(0.0, rad * (math.cos(a_r) - 1.0), rad * math.sin(a_r)))
            if rotar:
                sh.rotate(App.Vector(cx, cy, cz), ax, ang)
            salida.append(self._registrar(f"{pz.nombre}_{i + 1}", sh, color=pz.color, material=pz.material))
        return salida

    def patron_lineal(self, obj: Any, n: int = 4, paso=(20.0, 0.0, 0.0)) -> list[PiezaCAD]:
        App = self._App
        pz = self._resolver(obj)
        if pz is None:
            return []
        cnt = max(2, min(48, int(n)))
        dx, dy, dz = _vec3(paso, (20.0, 0.0, 0.0))
        salida = [pz]
        for i in range(1, cnt):
            sh = pz.shape.copy()
            sh.translate(App.Vector(dx * i, dy * i, dz * i))
            salida.append(self._registrar(f"{pz.nombre}_{i + 1}", sh, color=pz.color, material=pz.material))
        return salida

    def activas(self) -> list[PiezaCAD]:
        return [p for p in self.piezas if p.activa and p.shape is not None and not p.shape.isNull()]


# Parámetros tolerantes para absorber variaciones comunes de cualquier LLM/API
_METODOS_TOLERANTES_FC = (
    "caja", "cilindro", "cono", "esfera", "toro", "prisma_trapecio", "extruir", "revolucion",
    "loft", "tubo_curvo", "engranaje", "resorte", "conectar", "unir", "cortar", "interseccion",
    "agujero", "redondear", "achaflanar", "espejo", "simetria_x", "patron_circular", "patron_lineal",
)


def _tolerante_fc(fn):
    params = inspect.signature(fn).parameters

    @functools.wraps(fn)
    def env(self, *args, **kwargs):
        if "color" in params and "mat" in kwargs and "color" not in kwargs:
            kwargs["color"] = kwargs.pop("mat")
        if "alto" in params and "altura" in kwargs and "alto" not in kwargs:
            kwargs["alto"] = kwargs.pop("altura")
        if "tam" in params and "tamano" in kwargs and "tam" not in kwargs:
            kwargs["tam"] = kwargs.pop("tamano")
        if "pos" in params and "posicion" in kwargs and "pos" not in kwargs:
            kwargs["pos"] = kwargs.pop("posicion")
        if "rot" in params and "rotacion" in kwargs and "rot" not in kwargs:
            kwargs["rot"] = kwargs.pop("rotacion")
        if "radio_base" in params and "r1" in kwargs and "radio_base" not in kwargs:
            kwargs["radio_base"] = kwargs.pop("r1")
        if "radio_top" in params and "r2" in kwargs and "radio_top" not in kwargs:
            kwargs["radio_top"] = kwargs.pop("r2")
        for k in [k for k in kwargs if k not in params]:
            kwargs.pop(k)
            self.avisos.append(f"{fn.__name__}(): ignoré parámetro '{k}'")
        return fn(self, *args, **kwargs)

    return env


for _nm in _METODOS_TOLERANTES_FC:
    setattr(MatickFreeCADKit, _nm, _tolerante_fc(getattr(MatickFreeCADKit, _nm)))
del _nm
