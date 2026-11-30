"""Constructor experto de escenas de Matick. Corre DENTRO de Blender (segundo plano) y solo lee una especificación JSON
ya validada por blender_matick.py: nunca ejecuta código escrito por el modelo.

Uso: blender --background --factory-startup --python blender_worker.py -- escena.json salida.blend
Salida (última línea de stdout): {"ok": true, "piezas": n, "objetos": n, "dimensiones": [x, y, z], "avisos": [...], ...}

Lo que hace por su cuenta, como lo haría un modelador con oficio:
- 3D: mallas limpias con su origen en la base, biseles, sombreado suave por ángulo, materiales PBR (con veta/relieve
  procedural), objetos compuestos (árbol, casa, coche…), torno, extrusión, booleanas, repeticiones, luz de tres puntos,
  suelo, cámara encuadrada sola, render EEVEE y exportación GLB.
- 2D: formas planas con colores exactos (emisión), bordes, capas, texto editable, cámara ortográfica al lienzo.
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
AVISOS: list[str] = []
_MATS: dict[tuple, bpy.types.Material] = {}
REDONDAS = {"esfera", "icoesfera", "cilindro", "cono", "toro", "capsula", "tubo", "torno", "mono"}


def aviso(t: str) -> None:
    if len(AVISOS) < 20:
        AVISOS.append(t[:200])


def rgb(hexa: str) -> tuple[float, float, float]:
    """#RRGGBB (sRGB) -> lineal, que es lo que esperan los nodos."""
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return tuple(lin(int(hexa[i:i + 2], 16) / 255) for i in (1, 3, 5))


def _in(node, nombres, valor) -> bool:
    for n in nombres:
        s = node.inputs.get(n)
        if s is not None:
            try:
                s.default_value = valor
                return True
            except Exception:  # noqa: BLE001
                continue
    return False


# ----------------------------------------------------------------------------- materiales
def _con_nodos(datos) -> None:
    """Activa los nodos donde todavía hace falta pedirlo (en Blender reciente ya vienen activos)."""
    try:
        if getattr(datos, "node_tree", None) is None:
            datos.use_nodes = True
    except Exception:  # noqa: BLE001
        pass


PBR = {  # m = metálico, r = rugosidad, trans = transmisión, emis = fuerza de emisión, coat = barniz, sss = subsuperficie
    "mate": dict(r=0.85), "plastico": dict(r=0.32, coat=0.25), "metal": dict(m=1.0, r=0.28), "cromo": dict(m=1.0, r=0.04),
    "oro": dict(m=1.0, r=0.18), "vidrio": dict(r=0.02, trans=1.0, ior=1.45), "agua": dict(r=0.02, trans=0.95, ior=1.33),
    "madera": dict(r=0.55, veta=(14.0, 0.5)), "piedra": dict(r=0.9, veta=(6.0, 0.9)), "tela": dict(r=0.95, sheen=0.6, veta=(60.0, 0.25)),
    "goma": dict(r=0.9), "ceramica": dict(r=0.12, coat=0.7), "piel": dict(r=0.5, sss=0.2),
    "pelaje": dict(r=0.46, sheen=0.14, coat=0.04, sss=0.04, veta=(55.0, 0.18)),
    "hoja": dict(r=0.55, sss=0.08, veta=(9.0, 0.35)),
    "emisivo": dict(r=0.5, emis=4.0), "neon": dict(r=0.5, emis=14.0),
}


def material_3d(hexa: str, tipo: str, arcilla: bool = False):
    tipo = "mate" if arcilla and tipo not in ("emisivo", "neon", "vidrio") else tipo
    clave = ("3d", hexa, tipo)
    if clave in _MATS:
        return _MATS[clave]
    p = PBR.get(tipo, PBR["mate"])
    mat = bpy.data.materials.new("%s %s" % (tipo.capitalize(), hexa))
    _con_nodos(mat)
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:  # árbol de nodos vacío: se arma el mínimo (Principled -> salida)
        try:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            salida = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
            nt.links.new(bsdf.outputs[0], salida.inputs[0])
        except Exception as exc:  # noqa: BLE001
            aviso("material sin nodos: %s" % exc)
    color = rgb(hexa) + (1.0,)
    mat.diffuse_color = color
    if bsdf is not None:
        _in(bsdf, ["Base Color"], color)
        _in(bsdf, ["Metallic"], p.get("m", 0.0))
        _in(bsdf, ["Roughness"], p.get("r", 0.5))
        if p.get("trans"):
            _in(bsdf, ["Transmission Weight", "Transmission"], p["trans"])
            _in(bsdf, ["IOR"], p.get("ior", 1.45))
            for attr, val in (("use_raytrace_refraction", True), ("use_screen_refraction", True)):
                try:
                    setattr(mat, attr, val)
                except Exception:  # noqa: BLE001
                    pass
        if p.get("coat"):
            _in(bsdf, ["Coat Weight", "Clearcoat"], p["coat"])
        if p.get("sss"):
            _in(bsdf, ["Subsurface Weight", "Subsurface"], p["sss"])
        if p.get("sheen"):
            _in(bsdf, ["Sheen Weight", "Sheen"], p["sheen"])
        if p.get("emis"):
            _in(bsdf, ["Emission Color", "Emission"], color)
            _in(bsdf, ["Emission Strength"], p["emis"])
        if p.get("veta"):  # variación de color + relieve procedural: madera, piedra, tela, hojas
            try:
                escala, fuerza = p["veta"]
                coord = nt.nodes.new("ShaderNodeTexCoord")
                ruido = nt.nodes.new("ShaderNodeTexNoise")
                ruido.inputs["Scale"].default_value = escala
                ruido.inputs["Detail"].default_value = 6.0
                if tipo == "madera":  # veta alargada
                    mapa = nt.nodes.new("ShaderNodeMapping")
                    mapa.inputs["Scale"].default_value = (1.0, 1.0, 9.0)
                    nt.links.new(coord.outputs["Object"], mapa.inputs["Vector"])
                    nt.links.new(mapa.outputs["Vector"], ruido.inputs["Vector"])
                else:
                    nt.links.new(coord.outputs["Object"], ruido.inputs["Vector"])
                rampa = nt.nodes.new("ShaderNodeValToRGB")
                oscuro = tuple(c * (1.0 - 0.45 * fuerza) for c in color[:3]) + (1.0,)
                claro = tuple(min(1.0, c * (1.0 + 0.35 * fuerza) + 0.02 * fuerza) for c in color[:3]) + (1.0,)
                rampa.color_ramp.elements[0].position, rampa.color_ramp.elements[0].color = 0.3, oscuro
                rampa.color_ramp.elements[1].position, rampa.color_ramp.elements[1].color = 0.7, claro
                nt.links.new(ruido.outputs[0], rampa.inputs[0])
                nt.links.new(rampa.outputs[0], bsdf.inputs["Base Color"])
                relieve = nt.nodes.new("ShaderNodeBump")
                relieve.inputs["Strength"].default_value = 0.12 * fuerza
                nt.links.new(ruido.outputs[0], relieve.inputs["Height"])
                nt.links.new(relieve.outputs[0], bsdf.inputs["Normal"])
            except Exception as exc:  # noqa: BLE001
                aviso("material %s sin textura procedural: %s" % (tipo, exc))
    _MATS[clave] = mat
    return mat


def material_2d(hexa: str, opacidad: float = 1.0):
    """Color plano exacto: emisión pura, sin sombras ni brillos."""
    clave = ("2d", hexa, round(opacidad, 2))
    if clave in _MATS:
        return _MATS[clave]
    mat = bpy.data.materials.new("Plano %s" % hexa)
    _con_nodos(mat)
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    salida = nt.nodes.new("ShaderNodeOutputMaterial")
    emision = nt.nodes.new("ShaderNodeEmission")
    emision.inputs[0].default_value = rgb(hexa) + (1.0,)
    emision.inputs[1].default_value = 1.0
    mat.diffuse_color = rgb(hexa) + (opacidad,)
    if opacidad < 0.999:
        transp = nt.nodes.new("ShaderNodeBsdfTransparent")
        mezcla = nt.nodes.new("ShaderNodeMixShader")
        mezcla.inputs[0].default_value = opacidad
        nt.links.new(transp.outputs[0], mezcla.inputs[1])
        nt.links.new(emision.outputs[0], mezcla.inputs[2])
        nt.links.new(mezcla.outputs[0], salida.inputs[0])
        for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND")):
            try:
                setattr(mat, attr, val)
            except Exception:  # noqa: BLE001
                pass
    else:
        nt.links.new(emision.outputs[0], salida.inputs[0])
    _MATS[clave] = mat
    return mat


# ----------------------------------------------------------------------------- contornos 2D (caja unidad, centro en 0)
def contorno(forma: str, p: dict, w: float = 1.0, h: float = 1.0) -> list[tuple[float, float]]:
    n = 72
    if forma in ("circulo", "elipse"):
        return [(0.5 * math.cos(2 * math.pi * i / n), 0.5 * math.sin(2 * math.pi * i / n)) for i in range(n)]
    if forma == "rectangulo":
        radio = float(p.get("radio") or 0.0)
        if radio <= 0:
            return [(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]
        rx, ry = min(0.5, radio / max(w, 1e-6)), min(0.5, radio / max(h, 1e-6))
        pts = []
        for cx, cy, a0 in ((0.5 - rx, 0.5 - ry, 0), (-0.5 + rx, 0.5 - ry, 90), (-0.5 + rx, -0.5 + ry, 180), (0.5 - rx, -0.5 + ry, 270)):
            for i in range(9):
                a = math.radians(a0 + 90 * i / 8)
                pts.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
        return pts
    if forma == "triangulo":
        return [(-0.5, -0.5), (0.5, -0.5), (0.0, 0.5)]
    if forma == "poligono":
        k = max(3, min(24, int(p.get("lados") or 6)))
        return [(0.5 * math.cos(math.pi / 2 + 2 * math.pi * i / k), 0.5 * math.sin(math.pi / 2 + 2 * math.pi * i / k)) for i in range(k)]
    if forma == "estrella":
        k = max(3, min(24, int(p.get("puntas") or 5)))
        dentro = max(0.1, min(0.95, float(p.get("interior") or 0.42)))
        pts = []
        for i in range(2 * k):
            r = 0.5 if i % 2 == 0 else 0.5 * dentro
            a = math.pi / 2 + math.pi * i / k
            pts.append((r * math.cos(a), r * math.sin(a)))
        return pts
    if forma == "corazon":
        crudo = []
        for i in range(n):
            t = 2 * math.pi * i / n
            crudo.append((16 * math.sin(t) ** 3, 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)))
        return _a_caja(crudo)
    if forma == "gota":
        crudo = [(math.sin(t) * math.sin(t / 2) ** 1.5, -math.cos(t)) for t in (2 * math.pi * i / n for i in range(n))]
        return _a_caja(crudo)
    if forma == "luna":  # creciente: arco exterior de 60° a 300° y arco interior que vuelve por dentro
        fuera = [(0.5 * math.cos(a), 0.5 * math.sin(a)) for a in (math.radians(60 + 240 * i / 40) for i in range(41))]
        dentro_ = [(0.3 + 0.436 * math.cos(a), 0.436 * math.sin(a)) for a in (math.radians(263.4 - 166.8 * i / 30) for i in range(31))]
        return _a_caja(fuera + dentro_[1:-1])
    if forma == "forma":
        pts = [(float(a), float(b)) for a, b in (p.get("puntos") or [])]
        return _a_caja(pts) if len(pts) >= 3 else [(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]
    return [(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]


def _a_caja(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    xs, ys = [a for a, _ in pts], [b for _, b in pts]
    w, h = (max(xs) - min(xs)) or 1.0, (max(ys) - min(ys)) or 1.0
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    return [((a - cx) / w, (b - cy) / h) for a, b in pts]


# ----------------------------------------------------------------------------- mallas 3D
def _malla(nombre: str, bm) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(nombre)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(nombre, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def _encajar(bm, tam, centro: bool) -> None:
    """Estira la malla para que mida exactamente tam; el origen queda en el centro de la base (o en el centro)."""
    if not bm.verts:
        return
    mn = Vector((min(v.co.x for v in bm.verts), min(v.co.y for v in bm.verts), min(v.co.z for v in bm.verts)))
    mx = Vector((max(v.co.x for v in bm.verts), max(v.co.y for v in bm.verts), max(v.co.z for v in bm.verts)))
    dim = mx - mn
    esc = Vector(tuple(tam[i] / dim[i] if dim[i] > 1e-9 else 1.0 for i in range(3)))
    ancla = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, (mn.z + mx.z) / 2 if centro else mn.z))
    for v in bm.verts:
        d = v.co - ancla
        v.co = Vector((d.x * esc.x, d.y * esc.y, d.z * esc.z))


def _extruir(bm, pts, alto: float = 1.0) -> None:
    verts = [bm.verts.new((x, y, 0.0)) for x, y in pts]
    cara = bm.faces.new(verts)
    res = bmesh.ops.extrude_face_region(bm, geom=[cara])
    bmesh.ops.translate(bm, verts=[g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)], vec=(0, 0, alto))


def crear_malla(nombre: str, forma: str, tam, p: dict, seg: int, centro: bool) -> bpy.types.Object | None:
    bm = bmesh.new()
    encajar = True
    if forma == "cubo":
        bmesh.ops.create_cube(bm, size=1.0)
    elif forma == "esfera":
        bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=max(6, seg // 2), radius=0.5)
    elif forma == "icoesfera":
        bmesh.ops.create_icosphere(bm, subdivisions=max(1, min(4, int(p.get("detalle") or 2))), radius=0.5)
    elif forma in ("cilindro", "cono", "prisma", "piramide", "tubo"):
        lados = seg
        r2 = 0.5
        giro = Matrix.Identity(4)
        if forma == "prisma":
            lados = max(3, min(24, int(p.get("lados") or 6)))
        elif forma == "piramide":
            lados, r2, giro = 4, 0.0, Matrix.Rotation(math.pi / 4, 4, "Z")
        elif forma == "cono":
            r2 = 0.5 * max(0.0, min(1.5, float(p.get("punta") or 0.0)))
        bmesh.ops.create_cone(bm, cap_ends=forma != "tubo", cap_tris=False, segments=lados, radius1=0.5, radius2=r2, depth=1.0, matrix=giro)
    elif forma == "toro":
        mayor, menor = 0.375, 0.125
        n1, n2 = seg, max(8, seg // 3)
        anillos = [[bm.verts.new(((mayor + menor * math.cos(2 * math.pi * j / n2)) * math.cos(2 * math.pi * i / n1),
                                  (mayor + menor * math.cos(2 * math.pi * j / n2)) * math.sin(2 * math.pi * i / n1),
                                  menor * math.sin(2 * math.pi * j / n2))) for j in range(n2)] for i in range(n1)]
        for i in range(n1):
            for j in range(n2):
                bm.faces.new((anillos[i][j], anillos[(i + 1) % n1][j], anillos[(i + 1) % n1][(j + 1) % n2], anillos[i][(j + 1) % n2]))
    elif forma == "plano":
        bm.faces.new([bm.verts.new(c) for c in ((-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0))])
    elif forma == "capsula":
        r = max(1e-4, min(tam[0], tam[1]) / 2)
        bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=max(8, seg // 2), radius=r)
        extra = max(0.0, tam[2] - 2 * r)
        for v in bm.verts:
            if v.co.z > 1e-6:
                v.co.z += extra
    elif forma == "cuna":  # rampa que sube hacia +Y
        v = [bm.verts.new(c) for c in ((-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0), (-0.5, 0.5, 1), (0.5, 0.5, 1))]
        for idx in ((0, 3, 2, 1), (2, 3, 4, 5), (0, 1, 5, 4), (1, 2, 5), (0, 4, 3)):
            bm.faces.new([v[i] for i in idx])
    elif forma == "tejado":  # dos aguas, cumbrera a lo largo de X
        v = [bm.verts.new(c) for c in ((-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0), (-0.5, 0, 1), (0.5, 0, 1))]
        for idx in ((0, 3, 2, 1), (0, 1, 5, 4), (2, 3, 4, 5), (1, 2, 5), (0, 4, 3)):
            bm.faces.new([v[i] for i in idx])
    elif forma == "torno":  # perfil [radio, altura] girado alrededor de Z: vasos, botellas, jarrones, columnas
        perfil = [(max(0.0, float(a)), float(b)) for a, b in (p.get("perfil") or [])]
        if len(perfil) < 2:
            perfil = [(0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)]
        verts = [bm.verts.new((r, 0.0, z)) for r, z in perfil]
        aristas = [bm.edges.new((verts[i], verts[i + 1])) for i in range(len(verts) - 1)]
        bmesh.ops.spin(bm, geom=verts + aristas, cent=(0, 0, 0), axis=(0, 0, 1), angle=2 * math.pi, steps=seg, use_duplicate=False)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5)
    elif forma in ("extruir", "estrella", "corazon", "gota", "luna"):
        pts = contorno("forma" if forma == "extruir" else forma, p)
        _extruir(bm, pts)
    elif forma == "mono":
        bmesh.ops.create_monkey(bm)
    elif forma == "texto":
        bm.free()
        return _texto_3d(nombre, tam, p, centro)
    else:
        bm.free()
        aviso("forma desconocida: %s" % forma)
        return None
    ruido = float(p.get("ruido") or 0.0)
    if ruido > 0:  # rocas, terrenos, formas orgánicas: desplaza cada vértice a lo largo de su dirección
        rnd = random.Random(int(p.get("semilla") or 7))
        for v in bm.verts:
            v.co *= 1.0 + rnd.uniform(-ruido, ruido)
    if forma == "capsula":
        _encajar(bm, (tam[0], tam[1], max(tam[2], min(tam[0], tam[1]))), centro)
    elif encajar:
        _encajar(bm, tam, centro)
    return _malla(nombre, bm)


def _texto_3d(nombre: str, tam, p: dict, centro: bool) -> bpy.types.Object | None:
    cu = bpy.data.curves.new(nombre + " curva", "FONT")
    cu.body = str(p.get("texto") or nombre)[:80]
    cu.align_x = "CENTER"
    cu.extrude = 0.1
    cu.bevel_depth = 0.008
    _fuente(cu)
    tmp = bpy.data.objects.new(nombre + " tmp", cu)
    bpy.context.scene.collection.objects.link(tmp)
    bpy.context.view_layer.update()
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bpy.data.objects.remove(tmp)
    bpy.data.curves.remove(cu)
    bm = bmesh.new()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    bmesh.ops.rotate(bm, verts=bm.verts[:], cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2, 3, "X"))  # de pie, mirando al frente
    xs = [v.co.x for v in bm.verts] or [0, 1]
    zs = [v.co.z for v in bm.verts] or [0, 1]
    alto = (max(zs) - min(zs)) or 1.0
    ancho = (max(xs) - min(xs)) * tam[2] / alto
    _encajar(bm, (ancho, tam[1], tam[2]), centro)
    return _malla(nombre, bm)


def _fuente(cu) -> None:
    for ruta in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        try:
            if Path(ruta).is_file():
                cu.font = bpy.data.fonts.load(ruta, check_existing=True)
                return
        except Exception:  # noqa: BLE001
            continue


def acabado(ob, forma: str, pieza: dict, estilo: str, tam) -> None:
    """Sombreado y bisel: lo que separa un modelo «de primitivas» de uno con oficio."""
    me = ob.data
    medidas = [float(t) for t in tam if float(t) > 1e-6] or [1.0]
    lowpoly = estilo == "lowpoly"
    suave = pieza.get("suave")
    if suave is None:
        suave = forma in REDONDAS and not lowpoly
    if suave:
        for pol in me.polygons:
            pol.use_smooth = True
        try:
            me.set_sharp_from_angle(angle=math.radians(40))  # tapas y cantos vivos siguen nítidos
        except Exception:  # noqa: BLE001
            pass
    bisel = pieza.get("bisel")
    if bisel is None:
        sin_bisel = lowpoly or forma in REDONDAS or forma in ("plano", "texto", "icoesfera")
        bisel = 0.0 if sin_bisel else 0.035 * min(medidas)
        if estilo == "cartoon":
            bisel *= 2.2
    if bisel and bisel > 1e-5:
        mod = ob.modifiers.new("Bisel", "BEVEL")
        mod.width = float(bisel)
        mod.segments = 3 if not lowpoly else 1
        mod.limit_method = "ANGLE"
        mod.angle_limit = math.radians(35)
        for pol in me.polygons:
            pol.use_smooth = True
        try:
            me.set_sharp_from_angle(angle=math.radians(35))
        except Exception:  # noqa: BLE001
            pass
    if forma == "tubo":
        mod = ob.modifiers.new("Grosor", "SOLIDIFY")
        mod.thickness = float(pieza.get("grosor") or 0.08 * min(float(tam[0]), float(tam[1])))
        mod.offset = -1.0
    if pieza.get("subdividir"):
        mod = ob.modifiers.new("Subdivisión", "SUBSURF")
        mod.levels = mod.render_levels = max(1, min(5, int(pieza["subdividir"])))
        for pol in me.polygons:
            pol.use_smooth = True


# ----------------------------------------------------------------------------- objetos compuestos (medidas en metros a tamaño base)
def _s(forma, pos, tam, color, material="mate", **extra):
    d = {"forma": forma, "pos": list(pos), "tam": list(tam), "color": color, "material": material}
    d.update(extra)
    return d


def compuesto(nombre: str, c1: str, c2: str, p: dict) -> tuple[tuple[float, float, float], list[dict]] | None:
    """Devuelve (tamaño base, sub-piezas). Las sub-piezas usan pos = centro de su base (o su centro si centro=True)."""
    M, V, G, N, B = "#7A5230", "#3E8E41", "#8A8F98", "#1B1B1F", "#F4F4F2"
    if nombre == "arbol":
        return (2.2, 2.2, 3.4), [_s("cilindro", (0, 0, 0), (0.36, 0.36, 1.6), c2 or M, "madera"),
                                 _s("icoesfera", (0, 0, 1.2), (2.0, 2.0, 1.9), c1 or V, "hoja", ruido=0.06),
                                 _s("icoesfera", (-0.45, 0.25, 1.75), (1.35, 1.35, 1.3), c1 or V, "hoja", ruido=0.06, semilla=3),
                                 _s("icoesfera", (0.45, -0.2, 2.0), (1.25, 1.25, 1.35), c1 or V, "hoja", ruido=0.06, semilla=5)]
    if nombre == "pino":
        return (1.8, 1.8, 3.6), [_s("cilindro", (0, 0, 0), (0.28, 0.28, 0.9), c2 or M, "madera"),
                                 _s("cono", (0, 0, 0.7), (1.8, 1.8, 1.4), c1 or "#2F6B3A", "hoja"),
                                 _s("cono", (0, 0, 1.55), (1.4, 1.4, 1.2), c1 or "#2F6B3A", "hoja"),
                                 _s("cono", (0, 0, 2.3), (1.0, 1.0, 1.3), c1 or "#2F6B3A", "hoja")]
    if nombre == "arbusto":
        return (1.6, 1.3, 0.9), [_s("icoesfera", (0, 0, 0), (1.0, 1.0, 0.9), c1 or V, "hoja", ruido=0.07),
                                 _s("icoesfera", (-0.45, 0.1, 0), (0.75, 0.8, 0.7), c1 or V, "hoja", ruido=0.07, semilla=2),
                                 _s("icoesfera", (0.45, -0.05, 0), (0.75, 0.8, 0.65), c1 or V, "hoja", ruido=0.07, semilla=4)]
    if nombre == "roca":
        return (1.2, 1.0, 0.8), [_s("icoesfera", (0, 0, 0), (1.2, 1.0, 0.8), c1 or G, "piedra", ruido=0.16, detalle=2, suave=False, semilla=int(p.get("semilla") or 11))]
    if nombre == "nube":
        return (3.0, 1.4, 1.2), [_s("esfera", (x, y, z), t, c1 or B, "mate") for x, y, z, t in (
            (0, 0, 0.1, (1.5, 1.2, 1.1)), (-0.9, 0, 0, (1.1, 1.0, 0.8)), (0.9, 0, 0, (1.2, 1.0, 0.85)), (-0.35, 0.1, 0.45, (1.0, 0.9, 0.75)), (0.4, -0.05, 0.4, (0.9, 0.9, 0.7)))]
    if nombre == "montana":
        return (8.0, 8.0, 5.0), [_s("cono", (0, 0, 0), (8, 8, 5), c1 or "#6E7480", "piedra", ruido=0.05, suave=False, segmentos=9),
                                 _s("cono", (0, 0, 3.4), (2.75, 2.75, 1.72), c2 or B, "mate", suave=False, segmentos=9)]
    if nombre == "casa":
        pared, techo = c1 or "#E8D8B8", c2 or "#B5483A"
        return (5.0, 4.4, 4.2), [_s("cubo", (0, 0, 0), (4.6, 4.0, 2.6), pared, "mate"),
                                 _s("tejado", (0, 0, 2.6), (5.0, 4.4, 1.6), techo, "ceramica"),
                                 _s("cubo", (0, -2.02, 0), (0.9, 0.08, 1.9), M, "madera"),
                                 _s("esfera", (0.3, -2.08, 0.9), (0.09, 0.09, 0.09), "#D8B24A", "oro"),
                                 _s("cubo", (-1.45, -2.02, 1.0), (0.95, 0.07, 0.95), "#BFE3FF", "vidrio"),
                                 _s("cubo", (1.45, -2.02, 1.0), (0.95, 0.07, 0.95), "#BFE3FF", "vidrio"),
                                 _s("cubo", (1.3, 0.9, 3.0), (0.5, 0.5, 1.2), "#9C5A46", "piedra")]
    if nombre == "edificio":
        sub = [_s("cubo", (0, 0, 0), (6, 6, 14), c1 or "#7C8AA0", "mate", bisel=0.05)]
        for piso in range(6):
            for k in range(3):
                sub.append(_s("cubo", (-1.8 + 1.8 * k, -3.02, 1.4 + 2.0 * piso), (1.1, 0.06, 1.2), c2 or "#FFE9A6", "emisivo" if (piso + k) % 3 else "vidrio"))
        return (6, 6, 14), sub
    if nombre == "mesa":
        sub = [_s("cubo", (0, 0, 0.7), (1.6, 0.9, 0.06), c1 or "#9A6B3F", "madera")]
        sub += [_s("cubo", (sx * 0.72, sy * 0.38, 0), (0.07, 0.07, 0.7), c2 or c1 or "#7A5230", "madera") for sx in (-1, 1) for sy in (-1, 1)]
        return (1.6, 0.9, 0.76), sub
    if nombre == "silla":
        col = c1 or "#9A6B3F"
        sub = [_s("cubo", (0, 0, 0.44), (0.46, 0.46, 0.05), col, "madera"), _s("cubo", (0, 0.205, 0.49), (0.46, 0.05, 0.5), col, "madera")]
        sub += [_s("cubo", (sx * 0.2, sy * 0.2, 0), (0.05, 0.05, 0.44), c2 or col, "madera") for sx in (-1, 1) for sy in (-1, 1)]
        return (0.46, 0.46, 0.99), sub
    if nombre == "lampara":
        return (0.45, 0.45, 1.6), [_s("cilindro", (0, 0, 0), (0.34, 0.34, 0.04), c2 or "#2B2B30", "metal"),
                                   _s("cilindro", (0, 0, 0.04), (0.035, 0.035, 1.2), c2 or "#2B2B30", "metal"),
                                   _s("cono", (0, 0, 1.2), (0.45, 0.45, 0.4), c1 or "#FFE2A8", "emisivo", punta=0.55)]
    if nombre == "farola":
        return (0.5, 0.5, 4.0), [_s("cilindro", (0, 0, 0), (0.3, 0.3, 0.25), "#2B2B30", "metal"),
                                 _s("cilindro", (0, 0, 0.25), (0.1, 0.1, 3.3), "#2B2B30", "metal"),
                                 _s("esfera", (0, 0, 3.5), (0.5, 0.5, 0.5), c1 or "#FFF1C4", "neon")]
    if nombre == "coche":
        col = c1 or "#D0342C"
        sub = [_s("cubo", (0, 0, 0.3), (4.2, 1.8, 0.62), col, "plastico", bisel=0.14),
               _s("cubo", (-0.25, 0, 0.9), (2.1, 1.6, 0.56), c2 or "#1F2A36", "vidrio", bisel=0.16)]
        for sx in (-1.3, 1.35):
            for sy in (-0.88, 0.88):
                sub.append(_s("cilindro", (sx, sy, 0.34), (0.68, 0.68, 0.26), N, "goma", rot=[90, 0, 0], centro=True))
                sub.append(_s("cilindro", (sx, sy * 1.02, 0.34), (0.36, 0.36, 0.27), "#C9CED6", "cromo", rot=[90, 0, 0], centro=True))
        sub += [_s("esfera", (2.08, sy, 0.62), (0.14, 0.32, 0.2), "#FFF6D0", "neon", centro=True) for sy in (-0.6, 0.6)]
        sub += [_s("cubo", (-2.09, sy, 0.66), (0.06, 0.34, 0.14), "#FF2A2A", "emisivo", centro=True) for sy in (-0.6, 0.6)]
        return (4.2, 1.9, 1.46), sub
    if nombre == "cohete":
        col = c1 or B
        sub = [_s("cilindro", (0, 0, 0.6), (1.0, 1.0, 2.4), col, "plastico"),
               _s("torno", (0, 0, 3.0), (1.0, 1.0, 1.3), c2 or "#D0342C", "plastico", perfil=[[0.5, 0], [0.46, 0.3], [0.33, 0.65], [0.15, 0.92], [0, 1]]),
               _s("esfera", (0, -0.47, 2.2), (0.42, 0.16, 0.42), "#8FD3FF", "vidrio", centro=True),
               _s("cono", (0, 0, 0.25), (0.7, 0.7, 0.4), "#3A3A40", "metal", punta=1.4),
               _s("cono", (0, 0, 0.25), (0.5, 0.5, 0.25), "#FF9A2E", "neon", rot=[180, 0, 0])]  # llama: punta hacia abajo
        for k in range(3):
            a = math.radians(90 + 120 * k)
            sub.append(_s("cuna", (0.62 * math.cos(a), 0.62 * math.sin(a), 0.45), (0.1, 0.55, 0.95), c2 or "#D0342C", "plastico", rot=[0, 0, math.degrees(a) - 90 + 180]))
        return (1.7, 1.7, 4.3), sub
    if nombre == "muneco_nieve":
        return (1.1, 1.1, 2.1), [_s("esfera", (0, 0, 0), (1.1, 1.1, 1.0), B), _s("esfera", (0, 0, 0.82), (0.8, 0.8, 0.72), B),
                                 _s("esfera", (0, 0, 1.4), (0.56, 0.56, 0.52), B),
                                 _s("cono", (0, -0.36, 1.66), (0.09, 0.09, 0.28), "#F08A24", "mate", rot=[90, 0, 0], centro=True),
                                 _s("esfera", (-0.1, -0.24, 1.76), (0.06, 0.06, 0.06), N, centro=True), _s("esfera", (0.1, -0.24, 1.76), (0.06, 0.06, 0.06), N, centro=True),
                                 _s("esfera", (0, -0.39, 1.25), (0.07, 0.07, 0.07), N, centro=True), _s("esfera", (0, -0.4, 1.05), (0.07, 0.07, 0.07), N, centro=True),
                                 _s("cilindro", (0, 0, 1.86), (0.62, 0.62, 0.04), c1 or N), _s("cilindro", (0, 0, 1.9), (0.4, 0.4, 0.3), c1 or N),
                                 _s("toro", (0, 0, 1.34), (0.62, 0.62, 0.14), c2 or "#D0342C", "tela")]
    if nombre == "personaje":
        piel, ropa = c2 or "#F2C6A0", c1 or "#3B82F6"
        return (0.9, 0.5, 1.75), [_s("capsula", (-0.12, 0, 0), (0.17, 0.17, 0.85), "#2B3445", "tela"), _s("capsula", (0.12, 0, 0), (0.17, 0.17, 0.85), "#2B3445", "tela"),
                                  _s("capsula", (0, 0, 0.75), (0.46, 0.28, 0.66), ropa, "tela"),
                                  _s("capsula", (-0.31, 0, 0.72), (0.13, 0.13, 0.62), ropa, "tela", rot=[0, -8, 0]),
                                  _s("capsula", (0.31, 0, 0.72), (0.13, 0.13, 0.62), ropa, "tela", rot=[0, 8, 0]),
                                  _s("esfera", (0, 0, 1.4), (0.34, 0.34, 0.36), piel, "piel"),
                                  _s("esfera", (0, 0.02, 1.52), (0.36, 0.36, 0.26), "#3A2A20", "mate"),
                                  _s("esfera", (-0.07, -0.155, 1.6), (0.04, 0.03, 0.05), N, centro=True), _s("esfera", (0.07, -0.155, 1.6), (0.04, 0.03, 0.05), N, centro=True)]
    if nombre == "robot":
        col, det = c1 or "#B8C2CC", c2 or "#35D6FF"
        return (1.1, 0.6, 1.8), [_s("cubo", (-0.18, 0, 0), (0.2, 0.24, 0.6), col, "metal"), _s("cubo", (0.18, 0, 0), (0.2, 0.24, 0.6), col, "metal"),
                                 _s("cubo", (0, 0, 0.6), (0.7, 0.42, 0.7), col, "metal", bisel=0.05),
                                 _s("cubo", (0, -0.215, 0.95), (0.36, 0.02, 0.2), det, "neon", centro=True),
                                 _s("cubo", (-0.47, 0, 0.62), (0.16, 0.2, 0.62), col, "metal"), _s("cubo", (0.47, 0, 0.62), (0.16, 0.2, 0.62), col, "metal"),
                                 _s("cilindro", (0, 0, 1.3), (0.14, 0.14, 0.08), "#3A3A40", "metal"),
                                 _s("cubo", (0, 0, 1.38), (0.5, 0.4, 0.36), col, "metal", bisel=0.06),
                                 _s("esfera", (-0.11, -0.2, 1.58), (0.1, 0.05, 0.1), det, "neon", centro=True), _s("esfera", (0.11, -0.2, 1.58), (0.1, 0.05, 0.1), det, "neon", centro=True),
                                 _s("cilindro", (0, 0, 1.74), (0.02, 0.02, 0.14), "#3A3A40", "metal"), _s("esfera", (0, 0, 1.86), (0.06, 0.06, 0.06), "#FF4040", "neon")]
    if nombre == "flor":
        sub = [_s("cilindro", (0, 0, 0), (0.03, 0.03, 0.5), c2 or V, "hoja"), _s("esfera", (0, 0, 0.5), (0.12, 0.12, 0.08), "#F5C93A", "mate", centro=True)]
        for k in range(7):
            a = 2 * math.pi * k / 7
            sub.append(_s("esfera", (0.13 * math.cos(a), 0.13 * math.sin(a), 0.5), (0.17, 0.1, 0.035), c1 or "#F06AA8", "mate", rot=[0, 0, math.degrees(a)], centro=True))
        return (0.42, 0.42, 0.55), sub
    if nombre == "seta":
        return (0.5, 0.5, 0.5), [_s("torno", (0, 0, 0), (0.2, 0.2, 0.32), c2 or "#F3EAD8", "mate", perfil=[[0, 0], [0.5, 0], [0.42, 0.3], [0.36, 1], [0, 1]]),
                                 _s("torno", (0, 0, 0.26), (0.5, 0.5, 0.24), c1 or "#D0342C", "ceramica", perfil=[[0, 0], [0.5, 0], [0.5, 0.12], [0.4, 0.55], [0.2, 0.9], [0, 1]])]
    if nombre == "taza":
        return (0.115, 0.09, 0.095), [_s("torno", (0, 0, 0), (0.09, 0.09, 0.095), c1 or B, "ceramica",
                                         perfil=[[0, 0], [0.42, 0], [0.5, 0.08], [0.5, 1], [0.44, 1], [0.44, 0.12], [0, 0.1]]),
                                      _s("toro", (0.055, 0, 0.048), (0.06, 0.012, 0.06), c1 or B, "ceramica", rot=[90, 0, 0], centro=True)]
    if nombre == "botella":
        return (0.08, 0.08, 0.3), [_s("torno", (0, 0, 0), (0.08, 0.08, 0.3), c1 or "#3FA36B", "vidrio",
                                      perfil=[[0, 0], [0.48, 0], [0.5, 0.03], [0.5, 0.58], [0.36, 0.7], [0.17, 0.78], [0.17, 0.96], [0.2, 0.97], [0.2, 1], [0, 1]])]
    if nombre == "jarron":
        return (0.3, 0.3, 0.5), [_s("torno", (0, 0, 0), (0.3, 0.3, 0.5), c1 or "#3D6FB6", "ceramica",
                                    perfil=[[0, 0], [0.3, 0], [0.42, 0.12], [0.5, 0.35], [0.4, 0.6], [0.2, 0.78], [0.2, 0.9], [0.3, 1], [0.24, 1], [0.15, 0.9], [0.15, 0.78]])]
    if nombre == "copa":
        return (0.09, 0.09, 0.2), [_s("torno", (0, 0, 0), (0.09, 0.09, 0.2), c1 or "#E8F4FF", "vidrio",
                                      perfil=[[0, 0], [0.42, 0], [0.42, 0.02], [0.06, 0.06], [0.05, 0.5], [0.3, 0.6], [0.5, 0.82], [0.47, 1], [0.44, 1], [0.44, 0.82], [0.26, 0.64], [0, 0.56]])]
    if nombre == "barril":
        return (0.6, 0.6, 0.9), [_s("torno", (0, 0, 0), (0.6, 0.6, 0.9), c1 or "#8A5A2B", "madera",
                                    perfil=[[0, 0], [0.4, 0], [0.47, 0.25], [0.5, 0.5], [0.47, 0.75], [0.4, 1], [0, 1]]),
                                 _s("tubo", (0, 0, 0.18), (0.585, 0.585, 0.05), c2 or "#4A4A50", "metal", grosor=0.012),
                                 _s("tubo", (0, 0, 0.67), (0.585, 0.585, 0.05), c2 or "#4A4A50", "metal", grosor=0.012)]
    if nombre == "valla":
        sub = [_s("cubo", (0, 0, 0.3), (2.0, 0.04, 0.09), c1 or "#C9A46B", "madera"), _s("cubo", (0, 0, 0.7), (2.0, 0.04, 0.09), c1 or "#C9A46B", "madera")]
        sub += [_s("cubo", (-0.9 + 0.3 * k, -0.03, 0), (0.12, 0.03, 1.0), c1 or "#C9A46B", "madera") for k in range(7)]
        return (2.0, 0.1, 1.0), sub
    return None


COMPUESTOS = {"arbol", "pino", "arbusto", "roca", "nube", "montana", "casa", "edificio", "mesa", "silla", "lampara", "farola", "coche", "cohete",
              "muneco_nieve", "personaje", "robot", "flor", "seta", "taza", "botella", "jarron", "copa", "barril", "valla"}


# ----------------------------------------------------------------------------- construir piezas 3D
def _rot(grados) -> tuple[float, float, float]:
    return tuple(math.radians(float(g)) for g in grados)


def pieza_3d(pieza: dict, estilo: str, seg: int, padre=None, registro: dict | None = None) -> list:
    forma = pieza["forma"]
    nombre = str(pieza.get("nombre") or forma.capitalize())[:60]
    pos, tam, rot = pieza.get("pos", [0, 0, 0]), pieza.get("tam", [1, 1, 1]), pieza.get("rot", [0, 0, 0])
    arcilla = estilo == "arcilla"
    creados = []
    if forma in COMPUESTOS:
        base, sub = compuesto(forma, pieza.get("color_dado") and pieza.get("color") or "", pieza.get("color2") or "", pieza)
        raiz = bpy.data.objects.new(nombre, None)
        raiz.empty_display_size = 0.25 * max(tam)
        bpy.context.scene.collection.objects.link(raiz)
        raiz.location, raiz.rotation_euler = pos, _rot(rot)
        if padre is not None:
            raiz.parent = padre
        f = [tam[i] / base[i] for i in range(3)]
        for i, s in enumerate(sub):
            s = dict(s)
            s["nombre"] = "%s · %s %d" % (nombre, s["forma"], i + 1)
            s["pos"] = [s["pos"][k] * f[k] for k in range(3)]
            s["tam"] = [max(1e-4, s["tam"][k] * f[k]) for k in range(3)]
            if "segmentos" in s:
                creados += pieza_3d(s, estilo, int(s["segmentos"]), raiz)
            else:
                creados += pieza_3d(s, estilo, seg, raiz)
        creados.append(raiz)
        if registro is not None:
            registro[nombre.casefold()] = raiz
        return creados
    ob = crear_malla(nombre, forma, tam, pieza, seg, bool(pieza.get("centro")))
    if ob is None:
        return creados
    ob.location, ob.rotation_euler = pos, _rot(rot)
    if padre is not None:
        ob.parent = padre
    ob.data.materials.append(material_3d(pieza.get("color", "#C7D0DC"), pieza.get("material", "mate"), arcilla))
    acabado(ob, forma, pieza, estilo, tam)
    if registro is not None:
        registro[nombre.casefold()] = ob
    creados.append(ob)
    return creados


def variantes(pieza: dict) -> list[dict]:
    """Expande repetir / circular / espejo en copias con su posición y giro."""
    salida = [pieza]
    rep = pieza.get("repetir")
    if isinstance(rep, dict) and rep.get("n", 1) > 1:
        paso = rep.get("paso", [1, 0, 0])
        salida = []
        for i in range(int(rep["n"])):
            c = dict(pieza)
            c["pos"] = [pieza["pos"][k] + paso[k] * i for k in range(3)]
            c["nombre"] = "%s %d" % (pieza.get("nombre", pieza["forma"]), i + 1)
            salida.append(c)
    cir = pieza.get("circular")
    if isinstance(cir, dict) and cir.get("n", 1) > 1:
        base = salida
        salida = []
        n, radio = int(cir["n"]), float(cir.get("radio", 1.0))
        for b in base:
            for i in range(n):
                a = 2 * math.pi * i / n
                c = dict(b)
                c["pos"] = [b["pos"][0] + radio * math.cos(a), b["pos"][1] + radio * math.sin(a), b["pos"][2]]
                c["rot"] = [b["rot"][0], b["rot"][1], b["rot"][2] + math.degrees(a)]
                c["nombre"] = "%s %d" % (b.get("nombre", b["forma"]), i + 1)
                salida.append(c)
    if pieza.get("espejo") in ("x", "y"):
        k = 0 if pieza["espejo"] == "x" else 1
        extra = []
        for b in salida:
            if abs(b["pos"][k]) > 1e-6:
                c = dict(b)
                c["pos"] = list(b["pos"])
                c["pos"][k] = -c["pos"][k]
                c["rot"] = [b["rot"][0], b["rot"][1], -b["rot"][2]]
                c["nombre"] = "%s (espejo)" % b.get("nombre", b["forma"])
                extra.append(c)
        salida += extra
    return salida[:64]


def caja_escena(objetos, categorias: set | None = None) -> tuple[Vector, Vector]:
    """Caja envolvente. Lo que va bajo tierra (categoría «cimentacion») no cuenta si hay otras piezas, para que el suelo,
    la cámara y las luces se coloquen al nivel del terreno. `categorias` limita la caja a esas categorías."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    mn, mx = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    hay = False
    objetos = list(objetos)
    if categorias:
        filtrados = [o for o in objetos if str(o.get("categoria", "")) in categorias]
        if filtrados:
            objetos = filtrados
    elif any(o.get("categoria") == "cimentacion" for o in objetos) and any(
            o.get("categoria") not in (None, "cimentacion") for o in objetos):
        objetos = [o for o in objetos if o.get("categoria") != "cimentacion"]
    for ob in objetos:
        if ob.type not in ("MESH", "CURVE", "FONT") or ob.hide_render:
            continue
        ev = ob.evaluated_get(dg)
        for esquina in ev.bound_box:
            w = ev.matrix_world @ Vector(esquina)
            mn = Vector((min(mn.x, w.x), min(mn.y, w.y), min(mn.z, w.z)))
            mx = Vector((max(mx.x, w.x), max(mx.y, w.y), max(mx.z, w.z)))
            hay = True
    return (mn, mx) if hay else (Vector((-1, -1, 0)), Vector((1, 1, 2)))


def _mirar(ob, objetivo: Vector) -> None:
    ob.rotation_euler = (objetivo - ob.location).to_track_quat("-Z", "Y").to_euler()


def _luz(nombre, tipo, pos, objetivo, energia, color=(1, 1, 1), tam=1.0):
    datos = bpy.data.lights.new(nombre, tipo)
    datos.energy, datos.color = energia, color
    if tipo == "AREA":
        datos.shape, datos.size = "DISK", tam
    if tipo == "SUN":
        datos.angle = math.radians(3)
    ob = bpy.data.objects.new(nombre, datos)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = pos
    _mirar(ob, objetivo)
    return ob


AMBIENTES = {  # mundo (color, fuerza), suelo, sol (energía, color, elevación°, azimut°) o None = luces de estudio
    "estudio": dict(mundo=("#D9DDE3", 0.85), suelo="#D9DDE3", sol=None),
    "arquitectura": dict(mundo=("#7BA4D4", 0.92), suelo="#323842", sol=(3.6, (1.0, 0.93, 0.80), 34, 42)),
    "cinematografico": dict(mundo=("#1C2430", 0.82), suelo="#171C24", sol=None),
    "selva": dict(mundo=("#1E2E2A", 0.88), suelo="#242E26", sol=None),
    "exterior": dict(mundo=("#8FBDF2", 1.0), suelo="#6FA657", sol=(4.0, (1.0, 0.96, 0.9), 48, 40)),
    "atardecer": dict(mundo=("#F2A56B", 0.55), suelo="#7A6A55", sol=(3.2, (1.0, 0.62, 0.36), 14, 60)),
    "noche": dict(mundo=("#0A0F24", 1.0), suelo="#20242E", sol=(0.5, (0.6, 0.72, 1.0), 40, -50)),
    "oscuro": dict(mundo=("#0B0C10", 1.0), suelo="#15161B", sol=None),
}


def _mundo(hexa: str, fuerza: float) -> None:
    esc = bpy.context.scene
    if esc.world is None:
        esc.world = bpy.data.worlds.new("Mundo")
    w = esc.world
    try:
        _con_nodos(w)
        fondo = next((n for n in w.node_tree.nodes if n.type == "BACKGROUND"), None)
        if fondo is None:
            fondo = w.node_tree.nodes.new("ShaderNodeBackground")
            sal = next((n for n in w.node_tree.nodes if n.type == "OUTPUT_WORLD"), None) or w.node_tree.nodes.new("ShaderNodeOutputWorld")
            w.node_tree.links.new(fondo.outputs[0], sal.inputs[0])
        if fondo is not None:
            fondo.inputs[0].default_value = rgb(hexa) + (1.0,)
            fondo.inputs[1].default_value = fuerza
    except Exception:  # noqa: BLE001
        w.color = rgb(hexa)


def _motor(samples: int = 48) -> None:
    esc = bpy.context.scene
    for motor in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            esc.render.engine = motor
            break
        except Exception:  # noqa: BLE001
            continue
    for attr, val in (("taa_render_samples", samples), ("use_raytracing", True), ("use_shadows", True), ("use_gtao", True)):
        try:
            setattr(esc.eevee, attr, val)
        except Exception:  # noqa: BLE001
            pass


def _es_vivo(ob) -> bool:
    if ob is None:
        return False
    try:
        return ob.name in bpy.data.objects
    except ReferenceError:
        return False


def _convertir_curvas_a_malla(objetos) -> list:
    """Convierte CURVE/FONT visibles del modelo a MESH para que el GLB y bounding box sean exactos."""
    dg = None
    actualizados = []
    for ob in list(objetos):
        if not _es_vivo(ob) or ob.hide_render:
            continue
        if ob.type in ("CURVE", "FONT"):
            try:
                if dg is None:
                    bpy.context.view_layer.update()
                    dg = bpy.context.evaluated_depsgraph_get()
                me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
                mats = list(getattr(ob.data, "materials", []) or [])
                nuevo = bpy.data.objects.new(ob.name, me)
                nuevo.matrix_world = ob.matrix_world.copy()
                for col in list(ob.users_collection):
                    col.objects.link(nuevo)
                if not list(nuevo.users_collection):
                    bpy.context.scene.collection.objects.link(nuevo)
                for m in mats:
                    me.materials.append(m)
                bpy.data.objects.remove(ob, do_unlink=True)
                actualizados.append(nuevo)
                continue
            except Exception as exc:  # noqa: BLE001
                aviso("no pude convertir %s a malla: %s" % (ob.name, exc))
        actualizados.append(ob)
    return actualizados


def _estadisticas_geometria(objetos) -> tuple[int, int, int]:
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    n_obj, n_verts, n_caras = 0, 0, 0
    for ob in objetos:
        if not _es_vivo(ob) or ob.hide_render or ob.type != "MESH":
            continue
        n_obj += 1
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        if me is not None:
            n_verts += len(me.vertices)
            n_caras += len(me.polygons)
            ev.to_mesh_clear()
    return n_obj, n_verts, n_caras


def _exportar_glb_limpio(objetos, ruta_glb: Path, n_caras: int = 0) -> tuple[bool, str]:
    """Exporta las mallas visibles del modelo a GLB.

    Si la geometría supera 260,000 polígonos (hasta 2,000,000), genera:
      - `<stem>-alta.glb` con la malla 100% completa comprimida con Draco (Blender/Unreal/Unity/Three.js), y
      - `<stem>.glb` optimizado sin Draco (~160k polígonos) para que el visor WebGL del chat gire fluido sin congelarse.
    """
    try:
        bpy.ops.object.select_all(action="DESELECT")
    except Exception:  # noqa: BLE001
        for o in bpy.data.objects:
            o.select_set(False)
    seleccionables = [o for o in objetos if _es_vivo(o) and not o.hide_render and o.type in ("MESH", "EMPTY")]
    mallas_sel = [o for o in seleccionables if o.type == "MESH"]
    if not mallas_sel:
        return False, ""

    glb_alta_nom = ""
    es_alta_densidad = int(n_caras or 0) > 260_000
    if es_alta_densidad:
        # 1) Exportar GLB 100% completo (hasta 2M polígonos) con Draco (~10-12x más ligero en disco)
        for o in seleccionables:
            o.select_set(True)
        bpy.context.view_layer.objects.active = mallas_sel[0]
        ruta_alta = ruta_glb.with_name(ruta_glb.stem + "-alta.glb")
        try:
            bpy.ops.export_scene.gltf(
                filepath=str(ruta_alta),
                export_format="GLB",
                use_selection=True,
                export_apply=True,
                export_normals=True,
                export_materials="EXPORT",
                export_cameras=False,
                export_lights=False,
                export_draco_mesh_compression_enable=True,
                export_draco_mesh_compression_level=6,
            )
            if ruta_alta.is_file() and ruta_alta.stat().st_size > 128:
                glb_alta_nom = ruta_alta.name
        except Exception as exc:  # noqa: BLE001
            aviso("GLB alta densidad con Draco omitido: %s" % str(exc)[:120])

        # 2) Exportar GLB liviano sin Draco para el visor WebGL integrado en el chat usando clones desechables
        ratio_web = max(0.06, min(0.80, 165_000.0 / float(max(1, n_caras))))
        clones = []
        mallas_tmp = []
        try:
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            for o in mallas_sel:
                ev = o.evaluated_get(dg)
                me_copia = bpy.data.meshes.new_from_object(ev)
                if me_copia is None or len(me_copia.polygons) == 0:
                    continue
                mallas_tmp.append(me_copia)
                cl = bpy.data.objects.new(o.name[:52] + "_web", me_copia)
                cl.matrix_world = o.matrix_world.copy()
                bpy.context.scene.collection.objects.link(cl)
                if len(me_copia.polygons) > 1200:
                    mod_d = cl.modifiers.new("DecimateWeb", "DECIMATE")
                    mod_d.ratio = ratio_web
                clones.append(cl)
            for o in bpy.data.objects:
                o.select_set(False)
            for cl in clones:
                cl.select_set(True)
            if clones:
                bpy.context.view_layer.objects.active = clones[0]
                bpy.ops.export_scene.gltf(
                    filepath=str(ruta_glb),
                    export_format="GLB",
                    use_selection=True,
                    export_apply=True,
                    export_normals=True,
                    export_materials="EXPORT",
                    export_cameras=False,
                    export_lights=False,
                )
            ok_web = ruta_glb.is_file() and ruta_glb.stat().st_size > 128
            return ok_web, glb_alta_nom
        except Exception as exc:  # noqa: BLE001
            aviso("sin exportación GLB visor web: %s" % str(exc)[:140])
            return False, glb_alta_nom
        finally:
            for cl in clones:
                try:
                    bpy.data.objects.remove(cl, do_unlink=True)
                except Exception:  # noqa: BLE001
                    pass
            for me_t in mallas_tmp:
                try:
                    if me_t.users == 0:
                        bpy.data.meshes.remove(me_t)
                except Exception:  # noqa: BLE001
                    pass

    for o in seleccionables:
        o.select_set(True)
    bpy.context.view_layer.objects.active = mallas_sel[0]
    try:
        bpy.ops.export_scene.gltf(
            filepath=str(ruta_glb),
            export_format="GLB",
            use_selection=True,
            export_apply=True,
            export_normals=True,
            export_materials="EXPORT",
            export_cameras=False,
            export_lights=False,
        )
        return (ruta_glb.is_file() and ruta_glb.stat().st_size > 128), ""
    except Exception as exc:  # noqa: BLE001
        aviso("sin exportación GLB: %s" % str(exc)[:140])
        return False, ""


def _colocar_camara(cam, cam_datos, centro: Vector, radio: float, azimut_deg: float, elev_deg: float, res_x: int, res_y: int) -> None:
    esc = bpy.context.scene
    esc.render.resolution_x, esc.render.resolution_y = res_x, res_y
    elev, azim = math.radians(float(elev_deg)), math.radians(float(azimut_deg))
    direccion = Vector((math.cos(elev) * math.cos(azim), math.cos(elev) * math.sin(azim), math.sin(elev)))
    fov = min(cam_datos.angle_x, cam_datos.angle_y) if cam_datos.angle_y else cam_datos.angle
    fov_v = 2 * math.atan(math.tan(cam_datos.angle / 2) * res_y / res_x)
    distancia = radio / math.sin(min(fov, fov_v) / 2) * 1.12
    cam.location = centro + direccion * distancia
    _mirar(cam, centro)
    cam_datos.clip_start, cam_datos.clip_end = max(0.005, distancia / 600), distancia * 24 + 200
    _ajustar_encuadre(cam, centro, _LLENAR[0])


_CAJA_MODELO: list = []
_LLENAR = [0.88]   # fracción del cuadro que ocupa la caja del modelo (los renders de arquitectura la suben)


def _ajustar_encuadre(cam, centro: Vector, llenar: float = 0.88) -> None:
    """Acerca o aleja la cámara hasta que la caja del modelo ocupe ~88 % del cuadro (sus esquinas nunca se salen) (antes quedaba diminuto)."""
    if len(_CAJA_MODELO) != 2:
        return
    try:
        from bpy_extras.object_utils import world_to_camera_view
    except ImportError:
        return
    esc = bpy.context.scene
    mn, mx = _CAJA_MODELO
    esquinas = [Vector((x, y, z)) for x in (mn.x, mx.x) for y in (mn.y, mx.y) for z in (mn.z, mx.z)]
    for _ in range(4):
        bpy.context.view_layer.update()
        pts = [world_to_camera_view(esc, cam, e) for e in esquinas]
        if any(p.z <= 0 for p in pts):
            return
        extension = max(max(abs(p.x - 0.5), abs(p.y - 0.5)) for p in pts) * 2
        if extension <= 1e-4 or abs(extension - llenar) < 0.02:
            return
        cam.location = centro + (cam.location - centro) * (extension / llenar)


def _luminancia_modelo(objetos) -> float:
    """Luminancia media (lineal, 0-1) de los colores base de los materiales del modelo."""
    valores = []
    for ob in objetos:
        if not _es_vivo(ob) or ob.type != "MESH" or ob.hide_render:
            continue
        for m in getattr(ob.data, "materials", []) or []:
            if m is None:
                continue
            c = list(m.diffuse_color)[:3]
            try:
                bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m.node_tree else None
                if bsdf is not None:
                    c = list(bsdf.inputs["Base Color"].default_value)[:3]
            except Exception:  # noqa: BLE001
                pass
            valores.append(0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])
    return sum(valores) / len(valores) if valores else 0.5


def _verificar_render(ruta_png: Path, objetos, carpeta: Path) -> dict:
    """Comprueba con píxeles que la vista previa NO está en blanco y que el modelo está centrado.

    1) En el PNG final: fracción de píxeles distintos del fondo (esquinas) y fracción de píxeles no blancos.
    2) Render rápido de máscara (fondo transparente, sin suelo): cobertura y centro del modelo en el encuadre.
    """
    import numpy as np
    res: dict = {"ok": False}
    if not ruta_png.is_file():
        res["error"] = "no existe %s" % ruta_png.name
        return res
    img = bpy.data.images.load(str(ruta_png), check_existing=False)
    try:
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
    finally:
        bpy.data.images.remove(img)
    px = px.reshape(h, w, 4)[:, :, :3]
    esquinas = np.concatenate([px[:8, :8].reshape(-1, 3), px[:8, -8:].reshape(-1, 3), px[-8:, :8].reshape(-1, 3), px[-8:, -8:].reshape(-1, 3)])
    fondo = np.median(esquinas, axis=0)
    distinto = float((np.abs(px - fondo).max(axis=2) > 0.08).mean())
    no_blanco = float((px.min(axis=2) < 0.92).mean())
    res.update(ancho=w, alto=h, fondo_rgb=[round(float(v), 3) for v in fondo],
               pixeles_distintos_del_fondo=round(distinto, 4), pixeles_no_blancos=round(no_blanco, 4))

    esc = bpy.context.scene
    suelo = bpy.data.objects.get("Suelo")
    previo = (esc.render.film_transparent, esc.render.resolution_x, esc.render.resolution_y, esc.render.filepath,
              suelo.hide_render if suelo else None)
    mascara = carpeta / "_mascara-verificacion.png"
    try:
        esc.render.film_transparent = True
        esc.render.resolution_x, esc.render.resolution_y = 320, 240
        if suelo:
            suelo.hide_render = True
        esc.render.filepath = str(mascara)
        _motor(8)
        bpy.ops.render.render(write_still=True)
        imm = bpy.data.images.load(str(mascara), check_existing=False)
        try:
            mw, mh = imm.size
            mp = np.empty(mw * mh * 4, dtype=np.float32)
            imm.pixels.foreach_get(mp)
        finally:
            bpy.data.images.remove(imm)
        alfa = mp.reshape(mh, mw, 4)[:, :, 3] > 0.5
        cobertura = float(alfa.mean())
        if alfa.any():
            ys, xs = np.nonzero(alfa)
            cx, cy = float(xs.mean() / mw), float(ys.mean() / mh)
            toca_borde = bool(alfa[0].any() or alfa[-1].any() or alfa[:, 0].any() or alfa[:, -1].any())
        else:
            cx = cy = -1.0
            toca_borde = False
        res.update(cobertura_modelo=round(cobertura, 4), centro_modelo=[round(cx, 3), round(cy, 3)], modelo_toca_borde=toca_borde)
    finally:
        esc.render.film_transparent, esc.render.resolution_x, esc.render.resolution_y, esc.render.filepath = previo[:4]
        if suelo is not None:
            suelo.hide_render = previo[4]
        _motor(48)
        try:
            mascara.unlink()
        except OSError:
            pass
    problemas = []
    if distinto < 0.03 or no_blanco < 0.03:
        problemas.append("la vista previa está casi en blanco (%.1f %% distinto del fondo)" % (distinto * 100))
    if res.get("cobertura_modelo", 0) < 0.03:
        problemas.append("el modelo ocupa muy poco del encuadre (%.1f %%)" % (res.get("cobertura_modelo", 0) * 100))
    if not (0.25 <= cx <= 0.75 and 0.2 <= cy <= 0.8):
        problemas.append("el modelo no está centrado (centro %.2f, %.2f)" % (cx, cy))
    res["ok"] = not problemas
    if problemas:
        res["error"] = "; ".join(problemas)
    return res


def mascara_figura(rgb, tol: float = 0.045):
    """Separa la figura del fondo aunque el fondo sea degradado: rellena desde los bordes pasando entre píxeles vecinos
    parecidos (diferencia < tol). Lo que no alcanza el relleno es la figura. rgb: array (h, w, 3) en 0–1."""
    import numpy as np
    h, w, _ = rgb.shape
    fondo = np.zeros((h, w), dtype=bool)
    fondo[0, :] = fondo[-1, :] = True
    fondo[:, 0] = fondo[:, -1] = True
    # pasos permitidos entre vecinos (abajo/arriba/derecha/izquierda)
    dv = np.abs(rgb[1:] - rgb[:-1]).max(axis=2) < tol
    dh = np.abs(rgb[:, 1:] - rgb[:, :-1]).max(axis=2) < tol
    for _ in range(4 * (h + w)):
        nuevo = fondo.copy()
        nuevo[1:] |= fondo[:-1] & dv
        nuevo[:-1] |= fondo[1:] & dv
        nuevo[:, 1:] |= fondo[:, :-1] & dh
        nuevo[:, :-1] |= fondo[:, 1:] & dh
        if (nuevo == fondo).all():
            break
        fondo = nuevo
    return ~fondo


def _mascara_normalizada(alfa, ancho: int = 48, alto: int = 96):
    """Recorta una máscara booleana a su caja y la lleva a una rejilla fija (para comparar siluetas)."""
    import numpy as np
    ys, xs = np.nonzero(alfa)
    if len(xs) == 0:
        return None, 0.0
    sub = alfa[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = sub.shape
    fy = (np.arange(alto) * h / alto).astype(int)
    fx = (np.arange(ancho) * w / ancho).astype(int)
    return sub[fy][:, fx], h / max(1, w)


def _perfiles_16_mask(grid) -> "np.ndarray":
    import numpy as np
    sh, sw = grid.shape
    out = np.zeros(16, dtype=np.float32)
    for i in range(16):
        ra = int(i * sh / 16)
        rb = max(ra + 1, int((i + 1) * sh / 16))
        col_on = np.any(grid[ra:rb, :], axis=0)
        xs = np.nonzero(col_on)[0]
        out[i] = float(xs[-1] - xs[0] + 1) / max(1, sw) if len(xs) > 0 else 0.0
    return out


def _comparar_silueta(ruta_ref: Path, carpeta: Path, cam_info: tuple | None) -> dict:
    """Compara el modelo contra la imagen de referencia probando ángulos cercanos, perfiles y color,
    y genera ``comparacion-referencia.png`` (Foto | Modelo 3D | Mapa de coincidencia)."""
    import numpy as np
    res: dict = {}
    img = bpy.data.images.load(str(ruta_ref), check_existing=False)
    try:
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
    finally:
        bpy.data.images.remove(img)
    px = px.reshape(h, w, 4)
    # En Blender image.pixels viene bottom-up: volteamos Y para tener coordenadas visuales reales top-down
    px = np.flipud(px)
    rgb_ref_full, alfa_ref = px[:, :, :3], px[:, :, 3]
    paso = max(1, max(w, h) // 260)
    rgb_ref, alfa_ref = rgb_ref_full[::paso, ::paso], alfa_ref[::paso, ::paso]
    if float(alfa_ref.min()) < 0.5:
        mask_ref = alfa_ref > 0.5
    else:
        mask_ref = mascara_figura(rgb_ref)
    if not cam_info:
        return {"error": "sin cámara"}
    a, prop_ref = _mascara_normalizada(mask_ref, 64, 96)
    if a is None:
        return {"error": "no encontré la figura en la referencia"}
    prof_ref = _perfiles_16_mask(a)

    centro, radio, cam, cam_datos, giro, elev = cam_info
    esc = bpy.context.scene
    suelo = bpy.data.objects.get("Suelo")
    base_obs = [o for o in bpy.data.objects if o.type == "MESH" and "base" in o.name.lower() and o.name != "Suelo"]
    previo = (esc.render.film_transparent, esc.render.filepath, suelo.hide_render if suelo else None, [o.hide_render for o in base_obs])
    ruta_m = carpeta / "_silueta-frente.png"

    candidatos_azim: list[float] = []
    for az in (float(giro), -90.0, -72.0, -108.0, -52.0):
        if all(abs(az - ya) >= 8.0 for ya in candidatos_azim):
            candidatos_azim.append(az)

    mejor_pack: tuple[float, float, float, float, float, np.ndarray, np.ndarray] | None = None
    try:
        esc.render.film_transparent = True
        if suelo:
            suelo.hide_render = True
        for o in base_obs:
            o.hide_render = True
        _motor(8)
        for az_cand in candidatos_azim:
            _colocar_camara(cam, cam_datos, centro, radio, az_cand, 6.0, 224, 224)
            esc.render.filepath = str(ruta_m)
            bpy.ops.render.render(write_still=True)
            im = bpy.data.images.load(str(ruta_m), check_existing=False)
            try:
                mw, mh = im.size
                mp = np.empty(mw * mh * 4, dtype=np.float32)
                im.pixels.foreach_get(mp)
            finally:
                bpy.data.images.remove(im)
            mp_img = np.flipud(mp.reshape(mh, mw, 4))
            mask_mod = mp_img[:, :, 3] > 0.5
            b, prop_mod = _mascara_normalizada(mask_mod, 64, 96)
            if b is None:
                continue
            inter, union = float((a & b).sum()), float((a | b).sum())
            iou = inter / union if union else 0.0
            prof_mod = _perfiles_16_mask(b)
            parecido_perf = float(max(0.0, 1.0 - float(np.mean(np.abs(prof_mod - prof_ref)))))
            score_sil = 0.62 * iou + 0.38 * parecido_perf
            if mejor_pack is None or score_sil > mejor_pack[0]:
                mejor_pack = (score_sil, az_cand, iou, parecido_perf, prop_mod, b, mp_img)
    finally:
        esc.render.film_transparent, esc.render.filepath = previo[0], previo[1]
        if suelo is not None:
            suelo.hide_render = previo[2]
        for o, v in zip(base_obs, previo[3]):
            o.hide_render = v
        _colocar_camara(cam, cam_datos, centro, radio, giro, elev, 1280, 960)
        _motor(48)
        try:
            ruta_m.unlink()
        except OSError:
            pass

    if mejor_pack is None:
        return {"error": "no encontré la figura en el render"}

    _, mejor_azim, iou, parecido_perf, b, mp_img = (
        mejor_pack[0], mejor_pack[1], mejor_pack[2], mejor_pack[3], mejor_pack[5], mejor_pack[6]
    )
    prop_mod = mejor_pack[4]

    # Similitud cromática entre referencia y render dentro de sus máscaras
    col_ref = rgb_ref[mask_ref].mean(axis=0) if np.any(mask_ref) else np.array([0.5, 0.5, 0.5])
    mask_mp = mp_img[:, :, 3] > 0.5
    col_mod = mp_img[:, :, :3][mask_mp].mean(axis=0) if np.any(mask_mp) else np.array([0.5, 0.5, 0.5])
    dif_col = float(np.linalg.norm(col_ref - col_mod) / math.sqrt(3.0))
    parecido_color = max(0.0, 1.0 - dif_col)
    puntaje_fidelidad = round(0.50 * iou + 0.30 * parecido_perf + 0.20 * parecido_color, 3)

    # Generar tablero comparativo visual de 3 paneles: Foto | Render 3D | Mapa de coincidencia
    comparacion_nombre = ""
    try:
        from PIL import Image, ImageDraw
        pan_w, pan_h = 300, 300
        tablero = Image.new("RGB", (960, 340), (26, 31, 40))

        def _recorte_panel(rgb_arr, m_arr) -> Image.Image:
            ys, xs = np.nonzero(m_arr)
            if len(xs) > 10 and len(ys) > 10:
                sub_rgb = rgb_arr[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
                sub_m = m_arr[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
            else:
                sub_rgb, sub_m = rgb_arr, m_arr
            fondo_p = np.where(sub_m[:, :, None], (np.clip(sub_rgb, 0, 1) * 255).astype(np.uint8), np.array([38, 45, 56], dtype=np.uint8))
            im_p = Image.fromarray(fondo_p, mode="RGB")
            im_p.thumbnail((pan_w - 24, pan_h - 24), Image.Resampling.LANCZOS)
            lienzo_p = Image.new("RGB", (pan_w, pan_h), (38, 45, 56))
            lienzo_p.paste(im_p, ((pan_w - im_p.width) // 2, (pan_h - im_p.height) // 2))
            return lienzo_p

        p1 = _recorte_panel(rgb_ref, mask_ref)
        p2 = _recorte_panel(mp_img[:, :, :3], mask_mp)
        # Mapa IoU: verde = coincide (a&b), ámbar = falta en modelo (a&~b), azul = sobra en modelo (~a&b)
        mapa = np.full((96, 64, 3), (38, 45, 56), dtype=np.uint8)
        mapa[a & b] = (62, 207, 142)
        mapa[a & ~b] = (245, 166, 35)
        mapa[~a & b] = (75, 168, 255)
        im_map = Image.fromarray(mapa, mode="RGB").resize((180, 270), Image.Resampling.NEAREST)
        p3 = Image.new("RGB", (pan_w, pan_h), (38, 45, 56))
        p3.paste(im_map, ((pan_w - im_map.width) // 2, (pan_h - im_map.height) // 2))

        tablero.paste(p1, (15, 28))
        tablero.paste(p2, (330, 28))
        tablero.paste(p3, (645, 28))
        draw = ImageDraw.Draw(tablero)
        draw.text((20, 6), "1. Tu foto de referencia", fill=(230, 236, 244))
        draw.text((335, 6), f"2. Modelo 3D ({mejor_azim:.0f}°)", fill=(230, 236, 244))
        draw.text((650, 6), f"3. Coincidencia {puntaje_fidelidad * 100:.0f}% (IoU {iou * 100:.0f}%)", fill=(120, 230, 175))
        comparacion_path = carpeta / "comparacion-referencia.png"
        tablero.save(comparacion_path, "PNG")
        if comparacion_path.is_file():
            comparacion_nombre = "comparacion-referencia.png"
    except Exception:  # noqa: BLE001
        comparacion_nombre = ""

    res.update(
        parecido=round(iou, 3),
        parecido_perfiles=round(parecido_perf, 3),
        parecido_color=round(parecido_color, 3),
        puntaje_fidelidad=puntaje_fidelidad,
        mejor_angulo=round(mejor_azim, 1),
        proporcion_referencia=round(prop_ref, 2),
        proporcion_modelo=round(prop_mod, 2),
    )
    if comparacion_nombre:
        res["comparacion_png"] = comparacion_nombre

    notas = []
    if prop_mod < prop_ref * 0.8:
        notas.append("el modelo es más ancho/bajo que la referencia")
    elif prop_mod > prop_ref * 1.25:
        notas.append("el modelo es más alto/delgado que la referencia")
    if iou < 0.45:
        notas.append("la silueta de frente se parece poco a la referencia")
    res["nota"] = "; ".join(notas) or "la silueta general coincide con la referencia"
    return res


def _exportar_stl(objetos, ruta_stl: Path) -> bool:
    """STL binario para impresión 3D: solo mallas del modelo, modificadores aplicados, en MILÍMETROS (m × 1000)."""
    vivos = [o for o in objetos if _es_vivo(o) and not o.hide_render and o.type == "MESH"]
    if not vivos:
        return False
    for o in bpy.data.objects:
        o.select_set(False)
    for o in vivos:
        o.select_set(True)
    bpy.context.view_layer.objects.active = vivos[0]
    bpy.ops.wm.stl_export(filepath=str(ruta_stl), export_selected_objects=True, apply_modifiers=True,
                          global_scale=1000.0, ascii_format=False)
    return ruta_stl.is_file() and ruta_stl.stat().st_size > 84


def _reabrir(ruta: Path, tipo: str) -> dict:
    """Reabre GLB o STL en una escena vacía de Blender y cuenta lo que trae."""
    bpy.ops.wm.read_homefile(use_empty=True)
    if tipo == "glb":
        bpy.ops.import_scene.gltf(filepath=str(ruta))
    else:
        bpy.ops.wm.stl_import(filepath=str(ruta))
    mallas = [o for o in bpy.data.objects if o.type == "MESH"]
    verts = sum(len(o.data.vertices) for o in mallas)
    caras = sum(len(o.data.polygons) for o in mallas)
    mn, mx = caja_escena(mallas) if mallas else (Vector((0, 0, 0)), Vector((0, 0, 0)))
    dim = mx - mn
    return {"ok": bool(mallas) and verts >= 8, "mallas": len(mallas), "vertices": verts, "caras": caras,
            "dimensiones": [round(d, 4) for d in dim], "tamano_kb": round(ruta.stat().st_size / 1024, 1)}


def _montar_estudio_y_camara(todos, ambiente: str = "estudio", suelo_activo: bool = True,
                             color_suelo: str | None = None, cam_giro: float = -50.0,
                             cam_elevacion: float = 22.0, lente_mm: float = 50.0) -> tuple[Vector, Vector, float, Any, Any]:
    esc = bpy.context.scene
    mn, mx = caja_escena(todos)
    _CAJA_MODELO[:] = [mn.copy(), mx.copy()]
    centro, dim = (mn + mx) / 2, mx - mn
    radio = max(0.04, dim.length / 2)
    amb_nombre = str(ambiente or "estudio").strip().lower()
    amb = dict(AMBIENTES.get(amb_nombre, AMBIENTES["estudio"]))
    lum_media = _luminancia_modelo(todos)
    modelo_oscuro = lum_media < 0.08
    if amb_nombre == "estudio" and lum_media > 0.35:
        # 2026-11-24: un modelo claro (rosa pastel, blanco, crema) sobre el fondo gris claro se veía «en blanco».
        amb.update(mundo=("#2B3445", 1.0), suelo="#3A4558")
        color_suelo = None
    elif amb_nombre == "estudio" and modelo_oscuro:
        # Un sujeto negro (p. ej. pantera negra) sobre blanco se siluetea plano: atmósfera pizarra-azulada de cine.
        amb.update(mundo=("#202938", 0.90), suelo="#1B222E")
        color_suelo = None
    _mundo(*amb["mundo"])
    if suelo_activo:
        lado = max(60.0, radio * 40)
        bm = bmesh.new()
        bm.faces.new([bm.verts.new(c) for c in ((-lado, -lado, 0), (lado, -lado, 0), (lado, lado, 0), (-lado, lado, 0))])
        suelo = _malla("Suelo", bm)
        suelo.location = (centro.x, centro.y, mn.z - 0.0005)
        suelo.data.materials.append(material_3d(color_suelo or amb["suelo"], "mate"))
    if amb["sol"]:
        energia, color, elev, azim = amb["sol"]
        e, a = math.radians(elev), math.radians(azim)
        direccion = Vector((math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)))
        _luz("Sol", "SUN", centro + direccion * radio * 6, centro, energia, color)
        _luz("Relleno", "AREA", centro + Vector((-radio * 2.5, -radio * 2.5, radio * 1.5)), centro, 6.0 * (radio * 3.8) ** 2, (0.8, 0.88, 1.0), radio * 3)
    elif modelo_oscuro or amb_nombre in ("cinematografico", "selva"):
        # Iluminación cinematográfica calibrada (no quema colores oscuros; recorta músculos con doble contraluz)
        d = radio * 3.0
        color_rim = (0.76, 0.90, 1.0) if amb_nombre != "selva" else (0.82, 1.0, 0.86)
        _luz("Luz principal", "AREA", centro + Vector((-radio * 1.9, -radio * 2.2, radio * 2.0)), centro, 18 * d * d, (1.0, 0.95, 0.88), radio * 2.2)
        _luz("Luz de relleno", "AREA", centro + Vector((radio * 2.5, -radio * 1.7, radio * 0.9)), centro, 6.5 * d * d, (0.76, 0.86, 1.0), radio * 2.8)
        _luz("Contraluz principal", "AREA", centro + Vector((radio * 1.4, radio * 2.6, radio * 2.1)), centro, 32 * d * d, color_rim, radio * 1.4)
        _luz("Contraluz lateral", "AREA", centro + Vector((-radio * 2.3, radio * 1.8, radio * 1.4)), centro, 20 * d * d, (1.0, 0.88, 0.72), radio * 1.3)
    else:
        d = radio * 3.2
        fuerza = 1.0 if amb_nombre != "oscuro" else 0.78
        _luz("Luz principal", "AREA", centro + Vector((-radio * 1.6, -radio * 2.2, radio * 2.4)), centro, 55 * d * d * fuerza, (1.0, 0.97, 0.93), radio * 1.8)
        _luz("Luz de relleno", "AREA", centro + Vector((radio * 2.6, -radio * 1.3, radio * 0.9)), centro, 16 * d * d * fuerza, (0.86, 0.92, 1.0), radio * 2.6)
        _luz("Contraluz", "AREA", centro + Vector((radio * 0.8, radio * 2.8, radio * 2.2)), centro, 42 * d * d * fuerza, (1.0, 1.0, 1.0), radio * 1.4)
    cam_datos = bpy.data.cameras.new("Cámara")
    cam_datos.lens = float(lente_mm or 50.0)
    cam_datos.dof.use_dof = False
    cam = bpy.data.objects.new("Cámara", cam_datos)
    esc.collection.objects.link(cam)
    esc.camera = cam
    _colocar_camara(cam, cam_datos, centro, radio, cam_giro, cam_elevacion, 1280, 960)
    _motor(48)
    try:
        esc.view_settings.view_transform = "AgX"
        esc.view_settings.look = "AgX - Medium Contrast" if modelo_oscuro else "AgX - Medium High Contrast"
    except Exception:  # noqa: BLE001
        pass
    return centro, dim, radio, cam, cam_datos


def escena_3d(spec: dict, ruta_glb: Path | None = None) -> dict:
    estilo = spec.get("estilo", "realista")
    seg = 12 if estilo == "lowpoly" else 48
    registro: dict = {}
    todos = []
    for pieza in spec["piezas"]:
        for v in variantes(pieza):
            todos += pieza_3d(v, estilo, int(v.get("segmentos") or seg), None, registro)
    for pieza in spec["piezas"]:
        destino = registro.get(str(pieza.get("restar_de") or "").casefold())
        cortador = registro.get(str(pieza.get("nombre") or "").casefold())
        if pieza.get("restar_de") and destino is not None and cortador is not None and destino.type == "MESH" and cortador.type == "MESH":
            mod = destino.modifiers.new("Hueco · " + cortador.name, "BOOLEAN")
            mod.operation, mod.object = "DIFFERENCE", cortador
            try:
                mod.solver = "EXACT"
            except Exception:  # noqa: BLE001
                pass
            cortador.hide_render = True
            cortador.display_type = "WIRE"
            cortador.hide_viewport = False
        elif pieza.get("restar_de"):
            aviso("no pude restar «%s» de «%s»" % (pieza.get("nombre"), pieza.get("restar_de")))
    todos = _convertir_curvas_a_malla(todos)
    n_obj, n_verts, n_caras = _estadisticas_geometria(todos)
    glb_ok, glb_alta = _exportar_glb_limpio(todos, ruta_glb, n_caras=n_caras) if ruta_glb is not None else (False, "")
    centro, dim, radio, cam, cam_datos = _montar_estudio_y_camara(
        todos,
        ambiente=spec.get("ambiente", "estudio"),
        suelo_activo=spec.get("suelo", True),
        color_suelo=spec.get("color_suelo"),
        cam_giro=float(spec.get("camara_giro", -55)),
        cam_elevacion=float(spec.get("camara_elevacion", 22)),
    )
    return {
        "dimensiones": [round(d, 3) for d in dim],
        "objetos": n_obj,
        "vertices": n_verts,
        "caras": n_caras,
        "poligonos": n_caras,
        "glb": glb_ok,
        "glb_alta": glb_alta,
        "_cam": (centro, radio, cam, cam_datos, float(spec.get("camara_giro", -55)), float(spec.get("camara_elevacion", 22))),
        "_objetos": todos,
    }


def escena_script(ruta_script: Path, ruta_glb: Path, opciones: dict) -> dict:
    """Ejecuta un script 3D validado en sandbox con Matick3DKit, exporta GLB limpio y monta estudio."""
    import colorsys
    import numpy as np
    import matick_3d_kit

    codigo_crudo = ruta_script.read_text(encoding="utf-8")
    codigo, notas_norm = matick_3d_kit.normalizar_script_bpy(codigo_crudo)
    for n_av in notas_norm:
        aviso(n_av)
    matick_3d_kit.validar_script_bpy(codigo)
    kit = matick_3d_kit.Matick3DKit()
    mu_tol = matick_3d_kit.mathutils_tolerante()
    ns = {
        "__builtins__": matick_3d_kit.builtins_seguros(),
        "bpy": bpy,
        "bmesh": bmesh,
        "mathutils": mu_tol,
        "Vector": mu_tol.Vector,
        "Matrix": mu_tol.Matrix,
        "Euler": mu_tol.Euler,
        "math": math,
        "random": random,
        "colorsys": colorsys,
        "np": np,
        "kit": kit,
    }
    exec(compile(codigo, str(ruta_script), "exec"), ns, ns)  # noqa: S102 - validado por AST estricto
    fn = ns.get("construir") or ns.get("build")
    if callable(fn):
        fn(kit)
    for a_kit in kit.avisos[:12]:
        aviso(a_kit)

    todos = list(kit.objetos)
    for ob in bpy.context.scene.objects:
        if ob not in todos and ob.type in ("MESH", "CURVE", "FONT") and not ob.hide_render:
            todos.append(ob)
    todos = _convertir_curvas_a_malla(todos)
    n_obj, n_verts, n_caras = _estadisticas_geometria(todos)
    if n_obj < 1 or n_verts < 8:
        raise ValueError("El script no generó geometría 3D válida (%d objetos, %d vértices)." % (n_obj, n_verts))
    mn, mx = caja_escena(todos)
    dim = mx - mn
    if max(dim) <= 1e-4:
        raise ValueError("La geometría generada tiene dimensiones nulas o degeneradas.")

    # Densificación inteligente bajo demanda hasta 2,000,000 polígonos cuando el pedido o el script lo requiere
    objetivo_pol = max(0, min(2_000_000, int(opciones.get("objetivo_poligonos") or ns.get("OBJETIVO_POLIGONOS") or 0)))
    detalle_rel = float(opciones.get("detalle_relieve") or ns.get("DETALLE_RELIEVE") or 0.0)
    if objetivo_pol > 0 and n_caras < int(objetivo_pol * 0.78):
        kit.densificar_escena(
            objetivo_poligonos=objetivo_pol,
            objetos=todos,
            detalle_relieve=detalle_rel,
            proteger_duros=True,
        )
        n_obj, n_verts, n_caras = _estadisticas_geometria(todos)

    glb_ok, glb_alta = _exportar_glb_limpio(todos, ruta_glb, n_caras=n_caras)
    ambiente = str(opciones.get("ambiente") or ns.get("AMBIENTE") or "estudio").strip().lower()
    arquitectura = bool(getattr(kit, "es_arquitectura", False))
    cuadrupedo = (not arquitectura) and bool(getattr(kit, "es_cuadrupedo", False))
    figura = (not arquitectura and not cuadrupedo) and (bool(getattr(kit, "es_figura", False)) or (dim[2] > 1.6 * max(dim[0], dim[1])))
    if arquitectura:
        giro_def, elev_def, lente_def = (-48, 16, 36.0)
    elif cuadrupedo:
        giro_def, elev_def, lente_def = (-56, 12, 68.0)
    elif figura:
        giro_def, elev_def, lente_def = (-74, 8, 58.0)
    else:
        giro_def, elev_def, lente_def = (-50, 22, 50.0)
    cam_giro = float(opciones.get("camara_giro", ns.get("CAMARA_GIRO", giro_def)))
    cam_elev = float(opciones.get("camara_elevacion", ns.get("CAMARA_ELEVACION", elev_def)))
    lente_mm = float(opciones.get("lente_mm", ns.get("CAMARA_LENTE", lente_def)))
    centro, dim, radio, cam, cam_datos = _montar_estudio_y_camara(
        todos, ambiente=ambiente, suelo_activo=True, cam_giro=cam_giro, cam_elevacion=cam_elev, lente_mm=lente_mm
    )
    titulo_script = str(ns.get("TITULO") or opciones.get("titulo") or "").strip()[:80]
    return {
        "titulo": titulo_script,
        "ambiente": ambiente,
        "dimensiones": [round(d, 3) for d in dim],
        "objetos": n_obj,
        "vertices": n_verts,
        "caras": n_caras,
        "poligonos": n_caras,
        "glb": glb_ok,
        "glb_alta": glb_alta,
        "herramientas_nuevas": kit.herramientas_nuevas,
        "_cam": (centro, radio, cam, cam_datos, cam_giro, cam_elev),
        "_objetos": todos,
        "_edificio": bool(getattr(kit, "es_edificio", False)),
    }


# ---- Vistas de edificio (2026-11-29): normal (sólida), render (EEVEE) y BIM (corte por categorías)
COLORES_BIM = {
    "cimentacion": "#8C7B6B", "estructura": "#9AA3AD", "muros": "#E9D8A6", "fachada": "#D8CFC0", "carpinteria": "#5DADE2",
    "techo": "#7FB77E", "escalera": "#B07CC6", "exterior": "#62B6CB", "iluminacion": "#F7DC6F", "terreno": "#9CCB86",
}
_OCULTAR_EN_CORTE = {"techo", "terreno", "exterior", "iluminacion"}
_CORTAR_LADO_CAMARA = {"muros", "fachada", "carpinteria"}


def _activar_gpu_cycles() -> str:
    """Cycles en la GPU (OptiX o CUDA de la RTX). Devuelve el tipo usado o "CPU"."""
    esc = bpy.context.scene
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for tipo in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = tipo
                prefs.get_devices()
                gpus = [d for d in prefs.devices if d.type == tipo]
                if gpus:
                    for d in prefs.devices:
                        d.use = d.type == tipo
                    esc.cycles.device = "GPU"
                    return tipo
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    esc.cycles.device = "CPU"
    return "CPU"


def _render_lujo_noche(ruta: Path, cam_info: tuple, muestras: int = 160) -> bool:
    """Render arquitectónico de lujo al anochecer (estilo fotografía de residencia): Cycles en GPU, cielo azul profundo,
    luz de luna suave, interiores y LED encendidos con luz cálida, cámara baja a la altura de una persona y denoise."""
    esc = bpy.context.scene
    centro, radio, cam, cam_datos, giro, elev = cam_info
    prev = {"motor": esc.render.engine, "res": (esc.render.resolution_x, esc.render.resolution_y), "lente": cam_datos.lens,
            "vista": (esc.view_settings.view_transform, esc.view_settings.look, esc.view_settings.exposure)}
    luces_prev = {l.name: (l.energy, tuple(l.color)) for l in bpy.data.lights}
    emis_prev: list[tuple] = []
    fondo_prev = None
    luces_temp: list = []
    try:
        esc.render.engine = "CYCLES"
        dispositivo = _activar_gpu_cycles()
        esc.cycles.samples = muestras if dispositivo != "CPU" else 48
        esc.cycles.use_adaptive_sampling = True
        esc.cycles.use_denoising = True
        try:
            esc.cycles.denoiser = "OPENIMAGEDENOISE"
        except Exception:  # noqa: BLE001
            pass
        esc.cycles.max_bounces = 8
        # Cielo de hora azul
        if esc.world is not None and esc.world.node_tree is not None:
            fondo = next((nd for nd in esc.world.node_tree.nodes if nd.type == "BACKGROUND"), None)
            if fondo is not None:
                fondo_prev = (tuple(fondo.inputs[0].default_value), fondo.inputs[1].default_value)
                fondo.inputs[0].default_value = (0.03, 0.062, 0.15, 1.0)
                fondo.inputs[1].default_value = 1.0
        for l in bpy.data.lights:            # el sol del día pasa a ser luz de luna fría y tenue
            l.energy = l.energy * (0.05 if l.type == "SUN" else 0.25)
            l.color = (0.62, 0.72, 1.0)
        for m in bpy.data.materials:         # interiores, LED, alberca y arbotantes más intensos de noche
            if m.node_tree is None:
                continue
            for nd in m.node_tree.nodes:
                if nd.type == "BSDF_PRINCIPLED":
                    s_in = nd.inputs.get("Emission Strength")
                    if s_in is not None and float(s_in.default_value) > 0.05:
                        emis_prev.append((s_in, float(s_in.default_value)))
                        s_in.default_value = float(s_in.default_value) * 3.2
        cam_datos.lens = 26.0
        # Encuadre sobre la CASA (muros, fachada, estructura, techo), no sobre todo el terreno
        caja_prev = list(_CAJA_MODELO)
        modelo = [o for o in bpy.data.objects if o.type == "MESH" and o.get("categoria")]
        cmn, cmx = caja_escena(modelo, {"muros", "fachada", "estructura", "techo", "carpinteria"})
        _CAJA_MODELO[:] = [cmn, cmx]
        centro_c, radio_c = (cmn + cmx) / 2, max(0.5, (cmx - cmn).length / 2)
        _LLENAR[0] = 0.98
        _colocar_camara(cam, cam_datos, centro_c, radio_c, giro + 14.0, 6.0, 1600, 1200)
        centro, radio = centro_c, radio_c
        # Luces cálidas de fotografía arquitectónica: bañado de fachada desde el piso + relleno suave de frente
        if len(_CAJA_MODELO) == 2:
            mn, mx = _CAJA_MODELO
            hacia = (cam.location - centro)
            hacia.z = 0
            hacia = hacia.normalized() if hacia.length > 1e-6 else Vector((0, -1, 0))
            lateral = Vector((-hacia.y, hacia.x, 0))
            ancho = max(mx.x - mn.x, mx.y - mn.y)
            for i in range(5):
                t = (i - 2) / 2.0
                pos = centro + hacia * (radio * 0.35) + lateral * (t * ancho * 0.32)
                pos.z = mn.z + 0.4
                luz = _luz("Lujo_bañado_%d" % i, "AREA", pos, Vector((pos.x, pos.y, mx.z)) - hacia * (radio * 0.25),
                           28.0 * radio, (1.0, 0.72, 0.45), radio * 0.12)
                luces_temp.append(luz)
            relleno = _luz("Lujo_relleno", "AREA", centro + hacia * radio * 1.6 + Vector((0, 0, radio * 0.5)), centro,
                           14.0 * radio * radio, (1.0, 0.86, 0.7), radio * 0.9)
            luces_temp.append(relleno)
        try:
            esc.view_settings.view_transform = "AgX"
            esc.view_settings.look = "AgX - Medium High Contrast"
            esc.view_settings.exposure = 0.35
        except Exception:  # noqa: BLE001
            pass
        esc.render.filepath = str(ruta)
        bpy.ops.render.render(write_still=True)
        aviso("render nocturno Cycles (%s, %d muestras)" % (dispositivo, esc.cycles.samples))
        return ruta.is_file()
    finally:
        _LLENAR[0] = 0.88
        if "caja_prev" in locals() and caja_prev:
            _CAJA_MODELO[:] = caja_prev
        centro, radio = cam_info[0], cam_info[1]
        for luz in luces_temp:
            datos_l = luz.data
            bpy.data.objects.remove(luz, do_unlink=True)
            bpy.data.lights.remove(datos_l)
        for s_in, v in emis_prev:
            s_in.default_value = v
        for l in bpy.data.lights:
            if l.name in luces_prev:
                l.energy, l.color = luces_prev[l.name][0], luces_prev[l.name][1]
        if fondo_prev is not None:
            fondo = next((nd for nd in esc.world.node_tree.nodes if nd.type == "BACKGROUND"), None)
            if fondo is not None:
                fondo.inputs[0].default_value, fondo.inputs[1].default_value = fondo_prev
        try:
            esc.view_settings.view_transform, esc.view_settings.look, esc.view_settings.exposure = prev["vista"]
        except Exception:  # noqa: BLE001
            pass
        cam_datos.lens = prev["lente"]
        esc.render.engine = prev["motor"]
        _colocar_camara(cam, cam_datos, centro, radio, giro, elev, *prev["res"])
        _motor(48)


def _vistas_edificio(salida: Path, cam_info: tuple | None, objetos) -> list[str]:
    """vista-normal.png (sólido como el visor), vista-render.png (la foto EEVEE) y vista-bim.png (corte de colores)."""
    import shutil
    esc = bpy.context.scene
    hechas: list[str] = []
    previa = salida.with_name("vista-previa.png")
    if not cam_info:
        if previa.is_file():
            shutil.copy2(previa, salida.with_name("vista-render.png"))
            hechas.append("vista-render.png")
        return hechas
    try:
        if _render_lujo_noche(salida.with_name("vista-render.png"), cam_info):
            hechas.append("vista-render.png")
    except Exception as exc:  # noqa: BLE001
        aviso("render nocturno de lujo omitido: %s" % str(exc)[:160])
    if "vista-render.png" not in hechas and previa.is_file():
        shutil.copy2(previa, salida.with_name("vista-render.png"))
        hechas.append("vista-render.png")
    centro, radio, cam, cam_datos, giro, elev = cam_info
    _colocar_camara(cam, cam_datos, centro, radio, giro, elev, 1280, 960)
    vivos = [o for o in objetos if _es_vivo(o) and o.type == "MESH"]
    previo_vis = {o.name: o.hide_render for o in bpy.data.objects}
    previo_color = {o.name: tuple(o.color) for o in vivos}
    motor_prev = esc.render.engine
    mundo_prev = tuple(esc.world.color) if esc.world is not None else None
    vista_prev = (esc.view_settings.view_transform, esc.view_settings.look)
    try:
        esc.render.engine = "BLENDER_WORKBENCH"
        try:  # colores planos fieles y fondo blanco real (AgX los oscurece)
            esc.view_settings.view_transform = "Standard"
            esc.view_settings.look = "None"
        except Exception:  # noqa: BLE001
            pass
        esc.render.film_transparent = False
        sh = esc.display.shading
        sh.light = "STUDIO"
        sh.show_cavity = True
        sh.cavity_type = "BOTH"
        sh.show_object_outline = True
        sh.show_shadows = True
        sh.shadow_intensity = 0.35
        sh.background_type = "VIEWPORT"
        # 1) Normal: materiales tal cual, fondo gris claro
        sh.color_type = "MATERIAL"
        sh.background_color = (0.86, 0.87, 0.89)
        if esc.world is not None:          # Workbench pinta el fondo con el color del mundo
            esc.world.color = (0.72, 0.74, 0.77)
        esc.render.filepath = str(salida.with_name("vista-normal.png"))
        bpy.ops.render.render(write_still=True)
        hechas.append("vista-normal.png")
        # 2) BIM: colores por categoría, fondo blanco, sin techo/terreno y sin los muros del lado de la cámara
        sh.color_type = "OBJECT"
        sh.background_color = (1.0, 1.0, 1.0)
        if esc.world is not None:
            esc.world.color = (1.0, 1.0, 1.0)
        # Cámara más alta para mirar dentro de los niveles cortados
        _LLENAR[0] = 1.0
        _colocar_camara(cam, cam_datos, centro, radio, giro, max(elev, 34.0), 1280, 960)
        _LLENAR[0] = 0.88
        losas = [o for o in vivos if "losa" in o.name.lower()]
        z_top = max(((o.matrix_world @ Vector(c)).z for o in losas for c in o.bound_box), default=None)
        hacia_cam = (cam.location - centro).normalized()
        suelo = bpy.data.objects.get("Suelo")
        if suelo is not None:
            suelo.hide_render = True
        for o in vivos:
            cat = str(o.get("categoria", "") or "")
            if not cat:
                continue
            if cat == "instalaciones":
                mats = [m for m in getattr(o.data, "materials", []) if m is not None]
                o.color = tuple(mats[0].diffuse_color) if mats else (0.2, 0.5, 0.9, 1.0)
            else:
                o.color = rgb(COLORES_BIM.get(cat, "#CCCCCC")) + (1.0,)
            centro_o = o.matrix_world @ (sum((Vector(c) for c in o.bound_box), Vector()) / 8.0)
            if cat in _OCULTAR_EN_CORTE:
                o.hide_render = True
            elif z_top is not None and "losa" in o.name.lower() and centro_o.z > z_top - 0.6:
                o.hide_render = True          # losa de azotea: se quita para ver los niveles
            elif cat in _CORTAR_LADO_CAMARA and (centro_o - centro).dot(hacia_cam) > 0.05 * radio:
                o.hide_render = True
        esc.render.filepath = str(salida.with_name("vista-bim.png"))
        bpy.ops.render.render(write_still=True)
        hechas.append("vista-bim.png")
    except Exception as exc:  # noqa: BLE001
        aviso("vistas de edificio incompletas: %s" % str(exc)[:160])
    finally:
        for o in bpy.data.objects:
            if o.name in previo_vis:
                o.hide_render = previo_vis[o.name]
            if o.name in previo_color:
                o.color = previo_color[o.name]
        try:
            esc.render.engine = motor_prev
        except Exception:  # noqa: BLE001
            pass
        if mundo_prev is not None and esc.world is not None:
            esc.world.color = mundo_prev
        try:
            esc.view_settings.view_transform, esc.view_settings.look = vista_prev
        except Exception:  # noqa: BLE001
            pass
        _colocar_camara(cam, cam_datos, centro, radio, giro, elev, 1280, 960)
        _motor(48)
        esc.render.filepath = str(salida.with_name("vista-previa.png"))
    return hechas


def _material_escultura_neural(ob, acabado: str = "metal_escultura"):
    """Aplica shader PBR con colores de vértice proyectados + Ambient Occlusion en grietas + brillo metálico sutil."""
    mat = bpy.data.materials.new("Matick_Neural_PBR")
    _con_nodos(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs[0], out.inputs[0])

    def _set_bsdf(nombre_in: str, valor: float) -> None:
        if nombre_in in bsdf.inputs:
            bsdf.inputs[nombre_in].default_value = valor

    acab = str(acabado or "metal_escultura").strip().lower()
    if acab == "metal_escultura":
        _set_bsdf("Metallic", 0.22)
        _set_bsdf("Roughness", 0.48)
        _set_bsdf("Coat Weight", 0.0)
    elif acab == "arcilla":
        _set_bsdf("Metallic", 0.0)
        _set_bsdf("Roughness", 0.62)
        _set_bsdf("Coat Weight", 0.0)
    else:
        _set_bsdf("Metallic", 0.10)
        _set_bsdf("Roughness", 0.50)

    # Micro-grano táctil de resina/metal cepillado en Normal (evita aspecto de plástico líquido)
    try:
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 180.0
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.62
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.032
        bump.inputs["Distance"].default_value = 0.002
        nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        if "Normal" in bsdf.inputs:
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    except Exception:  # noqa: BLE001
        pass

    # Detectar atributo de color de vértices exportado por trimesh/glTF (normalmente COLOR_0 o Color)
    attr_color = None
    if ob.type == "MESH" and ob.data is not None:
        ca = getattr(ob.data, "color_attributes", None)
        if ca and len(ca) > 0:
            attr_color = ca[0].name
        elif getattr(ob.data, "vertex_colors", None) and len(ob.data.vertex_colors) > 0:
            attr_color = ob.data.vertex_colors[0].name

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 16
    ao.inputs["Distance"].default_value = 0.030

    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    mix_ao.inputs["Factor"].default_value = 0.78

    if attr_color and acab != "arcilla":
        vcol = nt.nodes.new("ShaderNodeVertexColor")
        vcol.layer_name = attr_color
        nt.links.new(vcol.outputs["Color"], ao.inputs["Color"])
        nt.links.new(vcol.outputs["Color"], mix_ao.inputs["A"])
        nt.links.new(ao.outputs["Color"], mix_ao.inputs["B"])
        nt.links.new(mix_ao.outputs["Result"], bsdf.inputs["Base Color"])
    else:
        ao.inputs["Color"].default_value = (0.58, 0.60, 0.64, 1.0)
        mix_ao.inputs["A"].default_value = (0.58, 0.60, 0.64, 1.0)
        nt.links.new(ao.outputs["Color"], mix_ao.inputs["B"])
        nt.links.new(mix_ao.outputs["Result"], bsdf.inputs["Base Color"])

    if ob.type == "MESH" and ob.data is not None:
        ob.data.materials.clear()
        ob.data.materials.append(mat)
    return mat


def escena_malla_neural(ruta_malla: Path, ruta_glb: Path, opciones: dict) -> dict:
    """Importa una malla esculpida del motor neural (Hunyuan3D-2mini), la escala a medida real,
    aplica shader PBR con colores proyectados + AO, exporta GLB limpio y monta el estudio."""
    antes = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(ruta_malla))
    nuevos = [ob for ob in bpy.data.objects if ob not in antes]
    mallas = [ob for ob in nuevos if ob.type == "MESH" and ob.data is not None and len(ob.data.vertices) >= 8]
    for ob in nuevos:
        if ob.type != "MESH":
            bpy.data.objects.remove(ob, do_unlink=True)
    if not mallas:
        raise ValueError("La malla neural importada no contiene geometría válida.")

    # Aplicar transformaciones de importación glTF y centrar en X/Y con base en Z=0
    bpy.context.view_layer.update()
    for ob in mallas:
        ob.select_set(True)
    bpy.context.view_layer.objects.active = mallas[0]
    if len(mallas) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    ob.name = "Escultura_Neural_Matick"

    # Aplicar escala/rotación heredada del glTF
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    # Rotación opcional de orientación (Hunyuan3D glTF entra mirando +Y o +Z según versión; default 180° en Z hacia -Y)
    rot_z_deg = float(opciones.get("rotacion_z_grados", 180.0))
    if abs(rot_z_deg) > 1e-3:
        ob.rotation_euler[2] = math.radians(rot_z_deg)
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    mn, mx = caja_escena([ob])
    dim = mx - mn
    lado_max = max(float(dim.x), float(dim.y), float(dim.z), 1e-4)
    alto_actual = max(float(dim.z), 1e-4)
    altura_m = float(opciones.get("altura_m") or 0.24)
    escala = (altura_m / alto_actual) if opciones.get("altura_m") else (0.24 / lado_max)
    ob.scale = (escala, escala, escala)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    mn, mx = caja_escena([ob])
    cx = 0.5 * (mn.x + mx.x)
    cy = 0.5 * (mn.y + mx.y)
    ob.location = (-cx, -cy, -mn.z)
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

    # Sombreado suave preservando aristas duras (Edge Split 38° para placas, filos y armas nítidas)
    if ob.data is not None and len(ob.data.polygons) > 0:
        ob.data.polygons.foreach_set("use_smooth", [True] * len(ob.data.polygons))
    try:
        mod_es = ob.modifiers.new("FilosDuros", "EDGE_SPLIT")
        mod_es.use_edge_angle = True
        mod_es.split_angle = math.radians(38.0)
        mod_es.use_edge_sharp = False
    except Exception:  # noqa: BLE001
        pass
    _material_escultura_neural(ob, acabado=str(opciones.get("acabado") or "metal_escultura"))

    todos = [ob]
    n_obj, n_verts, n_caras = _estadisticas_geometria(todos)
    objetivo_pol_n = max(0, min(2_000_000, int(opciones.get("objetivo_poligonos") or 0)))
    if objetivo_pol_n > 0 and not opciones.get("solo_referencia_pasada1") and n_caras < int(objetivo_pol_n * 0.72):
        lv_sub = 0
        est_p = max(1, n_caras)
        while lv_sub < 4 and (est_p * 4) <= int(min(2_000_000, objetivo_pol_n) * 1.04):
            lv_sub += 1
            est_p *= 4
        if lv_sub > 0:
            mod_s = ob.modifiers.new("SubsurfAltaRes", "SUBSURF")
            mod_s.levels = lv_sub
            mod_s.render_levels = lv_sub
            n_obj, n_verts, n_caras = _estadisticas_geometria(todos)
    glb_ok, glb_alta = _exportar_glb_limpio(todos, ruta_glb, n_caras=n_caras)
    ambiente = str(opciones.get("ambiente") or "cinematografico").strip().lower()
    mn, mx = caja_escena(todos)
    dim = mx - mn
    giro_def = -80.0
    elev_def = 12.0
    cam_giro = float(opciones.get("camara_giro", giro_def))
    cam_elev = float(opciones.get("camara_elevacion", elev_def))
    lente_mm = float(opciones.get("lente_mm", 62.0))
    centro, dim_f, radio, cam, cam_datos = _montar_estudio_y_camara(
        todos, ambiente=ambiente, suelo_activo=True, cam_giro=cam_giro, cam_elevacion=cam_elev, lente_mm=lente_mm
    )
    return {
        "titulo": str(opciones.get("titulo") or "Escultura 3D Neural")[:80],
        "ambiente": ambiente,
        "dimensiones": [round(d, 3) for d in dim_f],
        "objetos": n_obj,
        "vertices": n_verts,
        "caras": n_caras,
        "poligonos": n_caras,
        "glb": glb_ok,
        "glb_alta": glb_alta,
        "herramientas_nuevas": [],
        "_cam": (centro, radio, cam, cam_datos, cam_giro, cam_elev),
        "_objetos": todos,
    }


# ----------------------------------------------------------------------------- 2D
def escena_2d(spec: dict) -> dict:
    esc = bpy.context.scene
    ancho, alto = spec.get("lienzo", [100, 100])
    transparente = bool(spec.get("transparente"))
    n = 0
    if not transparente:
        bm = bmesh.new()
        bm.faces.new([bm.verts.new(c) for c in ((-ancho / 2, -alto / 2, 0), (ancho / 2, -alto / 2, 0), (ancho / 2, alto / 2, 0), (-ancho / 2, alto / 2, 0))])
        fondo = _malla("Fondo", bm)
        fondo.location.z = -1.0
        fondo.data.materials.append(material_2d(spec.get("fondo", "#FFFFFF")))
    capa = 0.0
    for pieza in spec["piezas"]:
        capa += 0.02
        forma = pieza["forma"]
        nombre = str(pieza.get("nombre") or forma.capitalize())[:60]
        x, y = pieza.get("pos", [0, 0])[:2]
        w, h = pieza.get("tam", [10, 10])[:2]
        giro = math.radians(float(pieza.get("rot", 0)))
        color, opacidad = pieza.get("color", "#333333"), float(pieza.get("opacidad", 1.0))
        borde = pieza.get("borde") if isinstance(pieza.get("borde"), dict) else None
        if forma in ("linea", "trazo"):
            pts = [(float(a), float(b)) for a, b in (pieza.get("puntos") or [])]
            if len(pts) < 2:
                continue
            cu = bpy.data.curves.new(nombre, "CURVE")
            cu.dimensions = "3D"
            cu.bevel_depth = max(0.05, float(pieza.get("grosor", 1.0)) / 2)
            cu.bevel_resolution = 6
            cu.use_fill_caps = True
            if pieza.get("suave"):
                sp = cu.splines.new("BEZIER")
                sp.bezier_points.add(len(pts) - 1)
                for bp, (a, b) in zip(sp.bezier_points, pts):
                    bp.co = (a, b, 0)
                    bp.handle_left_type = bp.handle_right_type = "AUTO"
                cu.resolution_u = 24
            else:
                sp = cu.splines.new("POLY")
                sp.points.add(len(pts) - 1)
                for pt, (a, b) in zip(sp.points, pts):
                    pt.co = (a, b, 0, 1)
            sp.use_cyclic_u = bool(pieza.get("cerrado"))
            ob = bpy.data.objects.new(nombre, cu)
            esc.collection.objects.link(ob)
            ob.location.z = capa
            ob.scale.z = 0.01  # tubo aplastado: desde arriba se ve como un trazo con puntas redondas
            cu.materials.append(material_2d(color, opacidad))
            n += 1
            continue
        if forma == "texto":
            cu = bpy.data.curves.new(nombre, "FONT")
            cu.body = str(pieza.get("texto") or nombre)[:120]
            cu.align_x, cu.align_y = "CENTER", "CENTER"
            cu.size = max(0.5, float(h))
            _fuente(cu)
            ob = bpy.data.objects.new(nombre, cu)
            esc.collection.objects.link(ob)
            ob.location, ob.rotation_euler.z = (x, y, capa), giro
            cu.materials.append(material_2d(color, opacidad))
            n += 1
            continue
        if forma == "anillo":
            grosor = max(0.02, min(0.49, float(pieza.get("grosor", w * 0.15)) / max(w, 1e-6)))
            bm = bmesh.new()
            k = 72
            fuera = [bm.verts.new((0.5 * math.cos(2 * math.pi * i / k), 0.5 * math.sin(2 * math.pi * i / k), 0)) for i in range(k)]
            dentro_ = [bm.verts.new(((0.5 - grosor) * math.cos(2 * math.pi * i / k), (0.5 - grosor) * math.sin(2 * math.pi * i / k), 0)) for i in range(k)]
            for i in range(k):
                bm.faces.new((fuera[i], fuera[(i + 1) % k], dentro_[(i + 1) % k], dentro_[i]))
            capas = [(bm, color, 0.0, 1.0, 1.0)]
        else:
            pts = contorno(forma, pieza, w, h)
            capas = []
            if borde:
                g = float(borde.get("grosor", 1.0))
                bmb = bmesh.new()
                bmb.faces.new([bmb.verts.new((a, b, 0)) for a, b in pts])
                capas.append((bmb, borde.get("color", "#000000"), -0.008, (w + 2 * g) / max(w, 1e-6), (h + 2 * g) / max(h, 1e-6)))
            bm = bmesh.new()
            bm.faces.new([bm.verts.new((a, b, 0)) for a, b in pts])
            capas.append((bm, color, 0.0, 1.0, 1.0))
        for bm_, col, dz, fx, fy in capas:
            ob = _malla(nombre if dz == 0 else nombre + " · borde", bm_)
            ob.scale = (w * fx, h * fy, 1.0)
            ob.location, ob.rotation_euler.z = (x, y, capa + dz), giro
            ob.data.materials.append(material_2d(col, opacidad))
            n += 1
    cam_datos = bpy.data.cameras.new("Cámara 2D")
    cam_datos.type = "ORTHO"
    cam_datos.ortho_scale = max(ancho, alto)
    cam = bpy.data.objects.new("Cámara 2D", cam_datos)
    esc.collection.objects.link(cam)
    cam.location = (0, 0, 50)
    esc.camera = cam
    lado = 1600
    esc.render.resolution_x = lado if ancho >= alto else max(64, round(lado * ancho / alto))
    esc.render.resolution_y = lado if alto >= ancho else max(64, round(lado * alto / ancho))
    esc.render.film_transparent = transparente
    _mundo(spec.get("fondo", "#FFFFFF"), 1.0)
    _motor()
    try:
        esc.view_settings.view_transform = "Standard"  # los colores salen tal cual se pidieron
        esc.view_settings.look = "None"
    except Exception:  # noqa: BLE001
        pass
    return {"dimensiones": [ancho, alto, 0], "objetos": n}


# ----------------------------------------------------------------------------- principal
def _render_multi_angulo(esc, salida: Path, cam_info: tuple, prefijo: str = "vista-") -> list[str]:
    hero_name = f"{prefijo}previa.png" if prefijo == "vista-" else f"{prefijo}vista.png"
    vistas = [hero_name] if salida.with_name(hero_name).is_file() else []
    if not cam_info:
        return vistas
    centro, radio, cam, cam_datos, giro_hero, elev_hero = cam_info
    angulos = (
        (f"{prefijo}frontal.png", -90.0, 12.0),
        (f"{prefijo}lateral.png", 0.0, 14.0),
        (f"{prefijo}trasera.png", 135.0, 24.0),
    )
    _motor(24)
    for nombre, azim, elev in angulos:
        try:
            _colocar_camara(cam, cam_datos, centro, radio, azim, elev, 768, 576)
            esc.render.filepath = str(salida.with_name(nombre))
            bpy.ops.render.render(write_still=True)
            if salida.with_name(nombre).is_file():
                vistas.append(nombre)
        except Exception as exc:  # noqa: BLE001
            aviso("vista %s omitida: %s" % (nombre, str(exc)[:100]))
    _colocar_camara(cam, cam_datos, centro, radio, giro_hero, elev_hero, 1280, 960)
    _motor(48)
    return vistas


def _armar_hoja_referencia_pasada1(carpeta: Path, vistas: list[str], ruta_foto: Path | None = None) -> str:
    """Crea un mosaico 2x2 (Foto/Concepto + 3 vistas de Pasada 1) 100 % nativo con bpy+numpy para guiar Pasada 2."""
    try:
        import numpy as np
        paneles: list[tuple[str, Path]] = []
        if ruta_foto is not None and ruta_foto.is_file():
            paneles.append(("1. Referencia / Concepto", ruta_foto))
        etiquetas = {
            "pasada1-vista.png": "2. Pasada 1 (3/4)",
            "pasada1-frontal.png": "3. Pasada 1 (Frontal)",
            "pasada1-lateral.png": "4. Pasada 1 (Lateral)",
            "pasada1-trasera.png": "4. Pasada 1 (Trasera)",
        }
        for v in vistas:
            pv = carpeta / v
            if pv.is_file():
                paneles.append((etiquetas.get(v, v), pv))
        paneles = paneles[:4]
        if not paneles:
            return ""
        pw, ph = 512, 384
        destino = carpeta / "pasada1-hoja-referencia.png"
        try:
            from PIL import Image, ImageDraw
            lienzo = Image.new("RGB", (pw * 2, ph * 2), (24, 29, 38))
            draw = ImageDraw.Draw(lienzo)
            posiciones = ((0, 0), (pw, 0), (0, ph), (pw, ph))
            for (titulo_p, ruta_p), (ox, oy) in zip(paneles, posiciones):
                with Image.open(ruta_p) as im:
                    im = im.convert("RGB")
                    im.thumbnail((pw - 16, ph - 34), Image.Resampling.LANCZOS)
                    px = ox + (pw - im.width) // 2
                    py = oy + 26 + (ph - 34 - im.height) // 2
                    lienzo.paste(im, (px, py))
                draw.rectangle((ox + 6, oy + 4, ox + pw - 6, oy + 24), fill=(35, 43, 56))
                draw.text((ox + 14, oy + 8), titulo_p, fill=(230, 238, 248))
            lienzo.save(destino, "PNG")
            return destino.name if destino.is_file() else ""
        except ImportError:
            pass

        lienzo_np = np.empty((ph * 2, pw * 2, 4), dtype=np.float32)
        lienzo_np[:, :, :] = (24.0 / 255.0, 29.0 / 255.0, 38.0 / 255.0, 1.0)
        lienzo_np[ph - 2:ph + 2, :, :3] = (0.28, 0.34, 0.44)
        lienzo_np[:, pw - 2:pw + 2, :3] = (0.28, 0.34, 0.44)
        posiciones_bu = ((0, ph), (pw, ph), (0, 0), (pw, 0))
        for (_titulo_p, ruta_p), (ox, oy) in zip(paneles, posiciones_bu):
            im_b = bpy.data.images.load(str(ruta_p), check_existing=False)
            try:
                w0, h0 = int(im_b.size[0]), int(im_b.size[1])
                if w0 <= 0 or h0 <= 0:
                    continue
                escala = min((pw - 16) / w0, (ph - 16) / h0)
                nw = max(4, min(pw - 16, int(round(w0 * escala))))
                nh = max(4, min(ph - 16, int(round(h0 * escala))))
                im_b.scale(nw, nh)
                buf = np.empty(nw * nh * 4, dtype=np.float32)
                im_b.pixels.foreach_get(buf)
                arr = buf.reshape(nh, nw, 4)
                a = arr[:, :, 3:4]
                fondo_rgb = np.array([[[24.0 / 255.0, 29.0 / 255.0, 38.0 / 255.0]]], dtype=np.float32)
                rgb = np.clip(arr[:, :, :3] * a + fondo_rgb * (1.0 - a), 0.0, 1.0)
                px = ox + (pw - nw) // 2
                py = oy + (ph - nh) // 2
                lienzo_np[py:py + nh, px:px + nw, :3] = rgb
                lienzo_np[py:py + nh, px:px + nw, 3] = 1.0
            finally:
                bpy.data.images.remove(im_b)
        out_im = bpy.data.images.new("MatickHojaRefP1", width=pw * 2, height=ph * 2, alpha=False)
        try:
            try:
                out_im.colorspace_settings.name = "sRGB"
            except Exception:
                pass
            out_im.pixels.foreach_set(lienzo_np.ravel())
            out_im.filepath_raw = str(destino)
            out_im.file_format = "PNG"
            out_im.save()
        finally:
            bpy.data.images.remove(out_im)
        return destino.name if destino.is_file() else ""
    except Exception as exc:  # noqa: BLE001
        aviso("hoja referencia pasada 1 omitida: %s" % str(exc)[:100])
        return ""

def _armar_mosaico_4vistas(carpeta: Path, vistas: list[str], destino_nombre: str = "auditoria-4vistas.png") -> str:
    """Arma un mosaico 2x2 nativo (bpy+numpy) de las 4 vistas del modelo construido para crítica visual 360°."""
    try:
        import numpy as np
        orden_v = ["vista-previa.png", "vista-frontal.png", "vista-lateral.png", "vista-trasera.png"]
        rutas = [carpeta / v for v in orden_v if (carpeta / v).is_file()]
        if not rutas:
            rutas = [carpeta / v for v in vistas if (carpeta / v).is_file()][:4]
        if len(rutas) < 2:
            return ""
        pw, ph = 512, 384
        destino = carpeta / destino_nombre
        lienzo_np = np.empty((ph * 2, pw * 2, 4), dtype=np.float32)
        lienzo_np[:, :, :] = (24.0 / 255.0, 29.0 / 255.0, 38.0 / 255.0, 1.0)
        lienzo_np[ph - 2:ph + 2, :, :3] = (0.28, 0.34, 0.44)
        lienzo_np[:, pw - 2:pw + 2, :3] = (0.28, 0.34, 0.44)
        posiciones_bu = ((0, ph), (pw, ph), (0, 0), (pw, 0))
        for ruta_p, (ox, oy) in zip(rutas[:4], posiciones_bu):
            im_b = bpy.data.images.load(str(ruta_p), check_existing=False)
            try:
                w0, h0 = int(im_b.size[0]), int(im_b.size[1])
                if w0 <= 0 or h0 <= 0:
                    continue
                escala = min((pw - 12) / w0, (ph - 12) / h0)
                nw = max(4, min(pw - 12, int(round(w0 * escala))))
                nh = max(4, min(ph - 12, int(round(h0 * escala))))
                im_b.scale(nw, nh)
                buf = np.empty(nw * nh * 4, dtype=np.float32)
                im_b.pixels.foreach_get(buf)
                arr = buf.reshape(nh, nw, 4)
                a = arr[:, :, 3:4]
                fondo_rgb = np.array([[[24.0 / 255.0, 29.0 / 255.0, 38.0 / 255.0]]], dtype=np.float32)
                rgb = np.clip(arr[:, :, :3] * a + fondo_rgb * (1.0 - a), 0.0, 1.0)
                px = ox + (pw - nw) // 2
                py = oy + (ph - nh) // 2
                lienzo_np[py:py + nh, px:px + nw, :3] = rgb
                lienzo_np[py:py + nh, px:px + nw, 3] = 1.0
            finally:
                bpy.data.images.remove(im_b)
        out_im = bpy.data.images.new("MatickAuditoria4V", width=pw * 2, height=ph * 2, alpha=False)
        try:
            try:
                out_im.colorspace_settings.name = "sRGB"
            except Exception:
                pass
            out_im.pixels.foreach_set(lienzo_np.ravel())
            out_im.filepath_raw = str(destino)
            out_im.file_format = "PNG"
            out_im.save()
        finally:
            bpy.data.images.remove(out_im)
        return destino.name if destino.is_file() else ""
    except Exception:  # noqa: BLE001
        return ""


def escena_cad_freecad(ruta_manifiesto: Path, ruta_glb: Path, opciones: dict) -> dict:
    """Importa piezas STL/OBJ generadas por FreeCAD 1.1.4, aplica PBR CAD + Edge Split, exporta GLB y monta estudio."""
    datos = json.loads(ruta_manifiesto.read_text(encoding="utf-8"))
    carpeta_m = ruta_manifiesto.parent
    piezas = datos.get("piezas") or []
    todos = []
    for idx, pz in enumerate(piezas):
        archivo = str(pz.get("stl") or "").strip()
        if not archivo:
            continue
        ruta_pz = (carpeta_m / archivo).resolve()
        if not ruta_pz.is_file() or not ruta_pz.is_relative_to(ROOT):
            continue
        antes = set(bpy.data.objects)
        bpy.ops.wm.stl_import(filepath=str(ruta_pz), global_scale=0.001)  # mm -> metros reales en Blender
        nuevos = [o for o in bpy.data.objects if o not in antes and o.type == "MESH"]
        if not nuevos:
            continue
        ob = nuevos[0]
        if len(nuevos) > 1:
            bpy.ops.object.select_all(action="DESELECT")
            for o in nuevos:
                o.select_set(True)
            bpy.context.view_layer.objects.active = nuevos[0]
            bpy.ops.object.join()
            ob = bpy.context.view_layer.objects.active
        ob.name = str(pz.get("nombre") or f"PiezaCAD_{idx + 1}")[:60]
        if ob.data is not None and len(ob.data.polygons) > 0:
            ob.data.polygons.foreach_set("use_smooth", [True] * len(ob.data.polygons))
            try:
                mod_es = ob.modifiers.new("AristasCAD", "EDGE_SPLIT")
                mod_es.use_edge_angle = True
                mod_es.split_angle = math.radians(34.0)
                mod_es.use_edge_sharp = False
            except Exception:  # noqa: BLE001
                pass
        color_hex = str(pz.get("color") or "#8C9AA8")
        tipo_mat = str(pz.get("material") or "metal")
        ob.data.materials.clear()
        ob.data.materials.append(material_3d(color_hex, tipo_mat))
        todos.append(ob)

    if not todos:
        raise ValueError("No se importó ninguna pieza CAD válida desde FreeCAD.")

    # Centrar el conjunto en X/Y y apoyar base en Z=0 sin alterar proporciones
    mn, mx = caja_escena(todos)
    cx = 0.5 * (mn.x + mx.x)
    cy = 0.5 * (mn.y + mx.y)
    for ob in todos:
        ob.location.x -= cx
        ob.location.y -= cy
        ob.location.z -= mn.z
    bpy.context.view_layer.update()

    n_obj, n_verts, n_caras = _estadisticas_geometria(todos)
    glb_ok, glb_alta = _exportar_glb_limpio(todos, ruta_glb, n_caras=n_caras)
    ambiente = str(opciones.get("ambiente") or "estudio").strip().lower()
    centro, dim, radio, cam, cam_datos = _montar_estudio_y_camara(
        todos, ambiente=ambiente, suelo_activo=True, cam_giro=-52.0, cam_elevacion=24.0, lente_mm=50.0
    )
    return {
        "titulo": str(opciones.get("titulo") or datos.get("titulo") or "Modelo CAD FreeCAD")[:80],
        "ambiente": ambiente,
        "dimensiones": [round(d, 4) for d in dim],
        "objetos": n_obj,
        "vertices": n_verts,
        "caras": n_caras,
        "poligonos": n_caras,
        "glb": glb_ok,
        "glb_alta": glb_alta,
        "herramientas_nuevas": [],
        "_cam": (centro, radio, cam, cam_datos, -52.0, 24.0),
        "_objetos": todos,
    }


def _resumen_calidad_escena(objetos) -> dict:
    """Métricas de calidad de diseño 3D real (multiparte y materiales diferenciados)."""
    mallas = [o for o in objetos if _es_vivo(o) and o.type == "MESH" and not o.hide_render]
    mats = set()
    for o in mallas:
        for m in getattr(o.data, "materials", []) or []:
            if m is not None:
                mats.add(m.name)
    return {"objetos_malla": len(mallas), "materiales_distintos": len(mats)}


def main() -> None:
    t0 = time.time()
    args = sys.argv[sys.argv.index("--") + 1:]
    es_script = len(args) >= 3 and args[0] == "--script"
    es_malla = len(args) >= 3 and args[0] == "--malla"
    es_cad = len(args) >= 3 and args[0] == "--importar-cad"
    if es_script or es_malla or es_cad:
        origen = Path(args[1]).resolve()
        salida = Path(args[2]).resolve()
        opciones = json.loads(Path(args[3]).resolve().read_text(encoding="utf-8")) if len(args) >= 4 else {}
    else:
        origen, salida = Path(args[0]).resolve(), Path(args[1]).resolve()
        opciones = {}
    if not origen.is_relative_to(ROOT) or not salida.is_relative_to(ROOT):
        raise ValueError("La escena y el archivo Blender deben permanecer dentro de Matick.")
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    esc = bpy.context.scene
    esc.unit_settings.system = "METRIC"
    try:  # sin copias «.blend1» al guardar dos veces
        bpy.context.preferences.filepaths.save_version = 0
    except Exception:  # noqa: BLE001
        pass
    salida.parent.mkdir(parents=True, exist_ok=True)
    ruta_glb = salida.with_suffix(".glb")
    solo_ref_p1 = bool(es_malla and opciones.get("solo_referencia_pasada1"))

    if es_cad:
        modo = "3d"
        info = escena_cad_freecad(origen, ruta_glb, opciones)
        motor_usado = "freecad-parametrico"
        piezas_count = int(info.get("objetos") or 0)
    elif es_malla:
        modo = "3d"
        info = escena_malla_neural(origen, ruta_glb, opciones)
        motor_usado = "neural-hunyuan3d"
        piezas_count = int(info.get("objetos") or 1)
    elif es_script:
        modo = "3d"
        info = escena_script(origen, ruta_glb, opciones)
        motor_usado = "script"
        piezas_count = int(info.get("objetos") or 0)
    else:
        spec = json.loads(origen.read_text(encoding="utf-8"))
        modo = spec.get("modo", "3d")
        info = escena_2d(spec) if modo == "2d" else escena_3d(spec, ruta_glb=ruta_glb)
        motor_usado = "json"
        piezas_count = len(spec.get("piezas") or [])

    cam_info = info.pop("_cam", None)
    objetos_modelo = [o for o in (info.pop("_objetos", None) or []) if _es_vivo(o)]
    info["calidad_diseno"] = _resumen_calidad_escena(objetos_modelo)
    esc.render.resolution_percentage = 100
    esc.render.image_settings.file_format = "PNG"
    esc.render.image_settings.color_mode = "RGBA"
    prefijo_v = "pasada1-" if solo_ref_p1 else "vista-"
    hero_png = salida.with_name("pasada1-vista.png" if solo_ref_p1 else "vista-previa.png")
    esc.render.filepath = str(hero_png)
    if not solo_ref_p1 and not es_cad:
        bpy.ops.wm.save_as_mainfile(filepath=str(salida))
    render_ok = True
    try:
        bpy.ops.render.render(write_still=True)
    except Exception as exc:  # noqa: BLE001
        render_ok = False
        aviso("no se pudo generar la vista previa: %s" % exc)

    vistas = _render_multi_angulo(esc, salida, cam_info, prefijo=prefijo_v) if (modo != "2d" and render_ok) else (
        [hero_png.name] if hero_png.is_file() else []
    )
    if info.pop("_edificio", False) and render_ok and not solo_ref_p1:
        extra_v = _vistas_edificio(salida, cam_info, objetos_modelo)
        vistas = vistas + [v for v in extra_v if v not in vistas]
        info["vistas_edificio"] = extra_v
    glb = bool(info.get("glb")) and ruta_glb.is_file()

    if solo_ref_p1:
        foto_p1: Path | None = None
        for cand_f in (opciones.get("foto_referencia_p1"), opciones.get("imagen_concepto"), "concepto-ia.png", "entrada-limpia.png"):
            if cand_f:
                pf = Path(str(cand_f)) if Path(str(cand_f)).is_absolute() else (salida.parent / str(cand_f))
                if pf.is_file():
                    foto_p1 = pf
                    break
        hoja = _armar_hoja_referencia_pasada1(salida.parent, vistas, foto_p1)
        info.update({
            "ok": True,
            "modo": "3d",
            "motor": motor_usado,
            "piezas": piezas_count,
            "vistas": vistas,
            "hoja_referencia": hoja,
            "avisos": AVISOS,
            "render": render_ok,
            "glb": glb,
            "segundos": round(time.time() - t0, 1),
            "blender": bpy.app.version_string,
        })
        print("MATICK_RESULTADO " + json.dumps(info, ensure_ascii=False, default=str))
        return

    # ---- Verificación obligatoria (2026-11-24): ningún modelo 3D es «terminado» sin render no-blanco verificado por
    # píxeles + GLB y STL exportados y reabiertos. Si algo falla, el resultado es FALLIDO con el error exacto.
    verificacion: dict = {}
    fallas: list[str] = []
    if modo == "3d":
        try:
            verificacion["render"] = _verificar_render(hero_png, objetos_modelo, salida.parent)
        except Exception as exc:  # noqa: BLE001
            verificacion["render"] = {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
        if not verificacion["render"].get("ok"):
            fallas.append("render: " + str(verificacion["render"].get("error")))
        ref_nombre = str(opciones.get("referencia") or "").strip()
        if ref_nombre:
            ruta_ref = (salida.parent / ref_nombre).resolve()
            if ruta_ref.is_file() and ruta_ref.is_relative_to(salida.parent.resolve()):
                try:
                    info["silueta"] = _comparar_silueta(ruta_ref, salida.parent, cam_info)
                except Exception as exc:  # noqa: BLE001 - es una guía; nunca tumba el modelo
                    info["silueta"] = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:160])}
        ruta_stl = Path(str(opciones.get("stl_existente"))) if (es_cad and opciones.get("stl_existente")) else salida.with_suffix(".stl")
        if es_cad:
            stl_ok = ruta_stl.is_file() and ruta_stl.stat().st_size > 84
        else:
            try:
                stl_ok = _exportar_stl(objetos_modelo, ruta_stl)
            except Exception as exc:  # noqa: BLE001
                stl_ok = False
                fallas.append("STL: %s: %s" % (type(exc).__name__, str(exc)[:200]))
            bpy.ops.wm.save_as_mainfile(filepath=str(salida))  # deja el .blend con la cámara hero y el estudio
        chequeos_r = [("glb", ruta_glb, glb), ("stl", ruta_stl, stl_ok)]
        glb_alta_nom = str(info.get("glb_alta") or "").strip()
        if glb_alta_nom:
            ruta_glb_alta = salida.parent / glb_alta_nom
            if ruta_glb_alta.is_file():
                chequeos_r.append(("glb_alta", ruta_glb_alta, True))
        for tipo_r, ruta_r, exportado in chequeos_r:
            if not exportado:
                verificacion[tipo_r] = {"ok": False, "error": "no se exportó"}
                fallas.append("%s: no se exportó" % tipo_r.upper())
                continue
            try:
                verificacion[tipo_r] = _reabrir(ruta_r, "glb" if tipo_r.startswith("glb") else tipo_r)
            except Exception as exc:  # noqa: BLE001
                verificacion[tipo_r] = {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
            if not verificacion[tipo_r].get("ok"):
                fallas.append("%s no se pudo reabrir: %s" % (tipo_r.upper(), verificacion[tipo_r].get("error") or "sin mallas"))
        info["stl"] = bool(stl_ok) and ruta_stl.is_file()
    info["verificacion"] = verificacion
    if fallas:
        info.update({"ok": False, "error": "FALLIDO en la verificación: " + " | ".join(fallas)[:600],
                     "vistas": vistas, "avisos": AVISOS, "segundos": round(time.time() - t0, 1)})
        print("MATICK_RESULTADO " + json.dumps(info, ensure_ascii=False, default=str))
        sys.exit(1)
    hoja_aud = _armar_mosaico_4vistas(salida.parent, vistas) if modo == "3d" else ""
    info.update({
        "ok": True,
        "modo": modo,
        "motor": motor_usado,
        "piezas": piezas_count,
        "vistas": vistas,
        "mosaico_auditoria": hoja_aud,
        "avisos": AVISOS,
        "render": render_ok,
        "glb": glb,
        "segundos": round(time.time() - t0, 1),
        "blender": bpy.app.version_string,
    })
    print("MATICK_RESULTADO " + json.dumps(info, ensure_ascii=False, default=str))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        print("MATICK_RESULTADO " + json.dumps({
            "ok": False,
            "error": "%s: %s" % (type(exc).__name__, str(exc)[:400]),
            "traceback": tb[-1200:],
        }, ensure_ascii=False))
        sys.exit(1)
