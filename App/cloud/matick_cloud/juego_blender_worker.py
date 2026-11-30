"""Constructor multi-asset 3D AAA para videojuegos de Matick Studio LM (Blender 5.3.0 headless).

Uso:
  blender --background --factory-startup --python juego_blender_worker.py -- manifest.json salida_dir

Genera mallas 3D PBR de alto detalle en formato glTF 2.0 binario (.glb), orígenes
apoyados en Z=0 y sombreado suave, adaptadas al género (Battle Royale estilo PUBG Mobile,
Survival Horror estilo RE2, RPG Fantasía estilo Skyrim, Sci-Fi, Aventura):
  - protagonista.glb
  - enemigo.glb
  - monumento.glb
  - npc.glb
  - arma_reliquia.glb
  - arma_principal.glb   (rifle táctico ACE32 neón / espada / rifle plasma)
  - vehiculo.glb         (montura espectral ártica luminosa / buggy táctico)
  - caja_botin.glb       (caja militar de botín con broches y baliza verde)
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector


def _hex_to_rgba(hexa: str, default: str = "#888888") -> tuple[float, float, float, float]:
    h = str(hexa or default).strip()
    if not h.startswith("#") or len(h) != 7:
        h = default
    try:
        vals = [int(h[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    except ValueError:
        vals = [0.5, 0.5, 0.5]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in vals]
    return (lin[0], lin[1], lin[2], 1.0)


def _limpiar_escena() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _material(
    nombre: str,
    color_hex: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.48,
    coat: float = 0.0,
    emission_hex: str = "",
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(nombre)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs[0], out.inputs[0])
    rgba = _hex_to_rgba(color_hex)
    mat.diffuse_color = rgba
    if "Base Color" in bsdf.inputs:
        bsdf.inputs["Base Color"].default_value = rgba
    if "Metallic" in bsdf.inputs:
        bsdf.inputs["Metallic"].default_value = max(0.0, min(1.0, float(metallic)))
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = max(0.04, min(1.0, float(roughness)))
    if coat > 0.0:
        for k in ("Coat Weight", "Clearcoat"):
            if k in bsdf.inputs:
                bsdf.inputs[k].default_value = min(1.0, float(coat))
                break
    if emission_strength > 0.0:
        e_rgba = _hex_to_rgba(emission_hex or color_hex)
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = e_rgba
        elif "Emission" in bsdf.inputs:
            bsdf.inputs["Emission"].default_value = e_rgba
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = float(emission_strength)
    return mat


def _crear_obj(
    nombre: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material,
    loc: tuple[float, float, float] = (0.0, 0.0, 0.0),
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    smooth: bool = True,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(nombre)
    bm.to_mesh(mesh)
    bm.free()
    if smooth and len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.materials.append(mat)
    mesh.update()
    obj = bpy.data.objects.new(nombre, mesh)
    obj.location = Vector(loc)
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.scale = Vector(scale)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _caja(
    nombre: str,
    tam: tuple[float, float, float],
    loc: tuple[float, float, float],
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    bisel: float = 0.02,
    smooth: bool = True,
) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((tam[0], tam[1], tam[2], 1.0)))
    if bisel > 0.0 and len(bm.edges) > 0:
        min_d = min(abs(tam[0]), abs(tam[1]), abs(tam[2]))
        off = min(bisel, min_d * 0.25)
        if off > 0.002:
            try:
                bmesh.ops.bevel(bm, geom=list(bm.edges), offset=off, segments=2, affect="EDGES", clamp_overlap=True)
            except Exception:
                pass
    return _crear_obj(nombre, bm, mat, loc=loc, rot=rot, smooth=smooth)


def _esfera(
    nombre: str,
    radio: float,
    loc: tuple[float, float, float],
    mat: bpy.types.Material,
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    segs: int = 20,
) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=max(10, segs // 2), radius=radio)
    return _crear_obj(nombre, bm, mat, loc=loc, rot=rot, scale=scale, smooth=True)


def _cilindro(
    nombre: str,
    r1: float,
    r2: float,
    alto: float,
    loc: tuple[float, float, float],
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    segs: int = 18,
    smooth: bool = True,
) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r1, radius2=r2, depth=alto)
    return _crear_obj(nombre, bm, mat, loc=loc, rot=rot, smooth=smooth)


def _toro(
    nombre: str,
    radio_mayor: float,
    radio_menor: float,
    loc: tuple[float, float, float],
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    maj_segs: int = 24,
    min_segs: int = 12,
) -> bpy.types.Object:
    bm = bmesh.new()
    anillos: list[list[bmesh.types.BMVert]] = []
    for i in range(maj_segs):
        a = 2.0 * math.pi * i / maj_segs
        ca, sa = math.cos(a), math.sin(a)
        anillo = []
        for j in range(min_segs):
            b = 2.0 * math.pi * j / min_segs
            cb, sb = math.cos(b), math.sin(b)
            r = radio_mayor + radio_menor * cb
            anillo.append(bm.verts.new((r * ca, r * sa, radio_menor * sb)))
        anillos.append(anillo)
    for i in range(maj_segs):
        ni = (i + 1) % maj_segs
        for j in range(min_segs):
            nj = (j + 1) % min_segs
            try:
                bm.faces.new((anillos[i][j], anillos[ni][j], anillos[ni][nj], anillos[i][nj]))
            except ValueError:
                pass
    return _crear_obj(nombre, bm, mat, loc=loc, rot=rot, smooth=True)


def _loft_elipses(
    nombre: str,
    secciones: list[tuple[float, float, float, float, float]],
    mat: bpy.types.Material,
    lados: int = 20,
) -> bpy.types.Object:
    """Superficie orgánica continua (torso, falda, cuello/cuerpo de montura, armadura contorneada)."""
    bm = bmesh.new()
    anillos: list[list[bmesh.types.BMVert]] = []
    for cx, cy, cz, rx, ry in secciones:
        anillo = []
        for i in range(lados):
            a = 2.0 * math.pi * i / lados
            anillo.append(bm.verts.new((cx + rx * math.cos(a), cy + ry * math.sin(a), cz)))
        anillos.append(anillo)
    for k in range(len(anillos) - 1):
        a1, a2 = anillos[k], anillos[k + 1]
        for i in range(lados):
            ni = (i + 1) % lados
            try:
                bm.faces.new((a1[i], a1[ni], a2[ni], a2[i]))
            except ValueError:
                pass
    if len(anillos) >= 2:
        try:
            bm.faces.new(list(reversed(anillos[0])))
        except ValueError:
            pass
        try:
            bm.faces.new(anillos[-1])
        except ValueError:
            pass
    return _crear_obj(nombre, bm, mat, smooth=True)


def _normalizar_y_exportar(objs: list[bpy.types.Object], destino: Path) -> dict[str, Any]:
    bpy.context.view_layer.update()
    xs, ys, zs = [], [], []
    verts_total = 0
    tris_total = 0
    for o in objs:
        if o.type != "MESH":
            continue
        verts_total += len(o.data.vertices)
        for p in o.data.polygons:
            tris_total += max(1, len(p.vertices) - 2)
        for corner in o.bound_box:
            w = o.matrix_world @ Vector(corner)
            xs.append(w.x)
            ys.append(w.y)
            zs.append(w.z)
    if xs and ys and zs:
        cx = (min(xs) + max(xs)) * 0.5
        cy = (min(ys) + max(ys)) * 0.5
        min_z = min(zs)
        for o in objs:
            o.location.x -= cx
            o.location.y -= cy
            o.location.z -= min_z
        dims = [round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3), round(max(zs) - min(zs), 3)]
    else:
        dims = [0.0, 0.0, 0.0]

    for o in bpy.data.objects:
        o.select_set(o in objs)
    if objs:
        bpy.context.view_layer.objects.active = objs[0]

    destino.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(destino),
        export_format="GLB",
        use_selection=True,
        export_materials="EXPORT",
        export_yup=True,
        export_normals=True,
        export_apply=True,
    )
    return {
        "archivo": destino.name,
        "ruta": str(destino),
        "bytes": destino.stat().st_size if destino.is_file() else 0,
        "vertices": verts_total,
        "triangulos": tris_total,
        "dimensiones_m": dims,
    }


# ------------------------------------------------------------------ Subensamblajes detallados AAA

def _agregar_mochila_tactica(
    objs: list[bpy.types.Object],
    m_base: bpy.types.Material,
    m_acento: bpy.types.Material,
    m_metal: bpy.types.Material,
    m_glow: bpy.types.Material,
    z_base: float = 1.08,
) -> None:
    objs.append(_caja("MochilaCuerpo", (0.30, 0.16, 0.38), (0.0, -0.20, z_base + 0.19), m_base, bisel=0.04))
    objs.append(_caja("MochilaTapa", (0.28, 0.15, 0.10), (0.0, -0.21, z_base + 0.37), m_acento, bisel=0.03))
    objs.append(_caja("MochilaBolsilloInf", (0.24, 0.08, 0.15), (0.0, -0.29, z_base + 0.11), m_acento, bisel=0.025))
    objs.append(_caja("MochilaBolsilloSup", (0.22, 0.07, 0.12), (0.0, -0.29, z_base + 0.27), m_base, bisel=0.02))
    for sx in (-0.17, 0.17):
        objs.append(_cilindro("BolsilloLat", 0.048, 0.045, 0.16, (sx, -0.21, z_base + 0.15), m_metal, segs=12))
        objs.append(_caja("TiranteMochila", (0.048, 0.26, 0.035), (sx * 0.78, -0.05, z_base + 0.38), m_base, bisel=0.01))
        objs.append(_caja("HebillaMochila", (0.035, 0.04, 0.05), (sx * 0.55, -0.33, z_base + 0.22), m_metal, bisel=0.006))
    objs.append(_esfera("LlaveroMochila", 0.038, (0.14, -0.30, z_base + 0.06), m_glow, segs=12))


def _construir_rifle_tactico(cfg: dict[str, Any], offset: tuple[float, float, float] = (0.0, 0.0, 0.0), rot_all: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> list[bpy.types.Object]:
    """Rifle táctico ACE32/M416 con skin neón azul-negro, culata, cargador curvo y mira holográfica/6x."""
    pal = cfg.get("paleta") or {}
    c_body = "#161B24"
    c_neon = str(pal.get("brillo") or "#18A0FF")
    c_metal = "#424B58"
    m_body = _material("RifleBody", c_body, metallic=0.55, roughness=0.35, coat=0.35)
    m_metal = _material("RifleMetal", c_metal, metallic=0.88, roughness=0.26)
    m_grip = _material("RifleGrip", "#1C1F24", roughness=0.82)
    m_neon = _material("RifleNeon", c_neon, metallic=0.3, roughness=0.22, emission_hex=c_neon, emission_strength=4.8)
    m_lente = _material("RifleLente", "#5CE8FF", metallic=0.1, roughness=0.08, emission_hex="#5CE8FF", emission_strength=2.2)

    ox, oy, oz = offset
    objs: list[bpy.types.Object] = []
    # Culata ergonómica
    objs.append(_caja("Culata", (0.05, 0.22, 0.12), (ox, oy - 0.32, oz + 0.14), m_body, bisel=0.014))
    objs.append(_caja("Cantonera", (0.054, 0.035, 0.13), (ox, oy - 0.43, oz + 0.135), m_grip, bisel=0.008))
    # Receptor principal + riel Picatinny + líneas neón laterales
    objs.append(_caja("Receptor", (0.064, 0.32, 0.11), (ox, oy - 0.05, oz + 0.16), m_body, bisel=0.012))
    objs.append(_caja("RielSup", (0.038, 0.46, 0.022), (ox, oy + 0.04, oz + 0.225), m_metal, bisel=0.004))
    for sx in (-0.035, 0.035):
        objs.append(_caja("FranjaNeon", (0.008, 0.36, 0.024), (ox + sx, oy + 0.06, oz + 0.165), m_neon, bisel=0.002))
    # Guardamanos ventilado + cañón + bocacha
    objs.append(_caja("Guardamanos", (0.056, 0.28, 0.086), (ox, oy + 0.24, oz + 0.165), m_body, bisel=0.012))
    objs.append(_cilindro("Canon", 0.016, 0.015, 0.34, (ox, oy + 0.46, oz + 0.172), m_metal, rot=(math.pi / 2, 0.0, 0.0), segs=14))
    objs.append(_cilindro("Bocacha", 0.022, 0.020, 0.075, (ox, oy + 0.64, oz + 0.172), m_neon, rot=(math.pi / 2, 0.0, 0.0), segs=12))
    # Empuñadura y cargador curvo 7.62mm
    objs.append(_caja("Empunadura", (0.042, 0.068, 0.14), (ox, oy - 0.14, oz + 0.05), m_grip, rot=(0.24, 0.0, 0.0), bisel=0.01))
    objs.append(_caja("CargadorSup", (0.044, 0.075, 0.13), (ox, oy + 0.05, oz + 0.05), m_body, rot=(-0.18, 0.0, 0.0), bisel=0.008))
    objs.append(_caja("CargadorInf", (0.042, 0.072, 0.11), (ox, oy + 0.08, oz - 0.05), m_neon, rot=(-0.38, 0.0, 0.0), bisel=0.008))
    # Mira óptica holográfica / 6x
    objs.append(_caja("BaseMira", (0.044, 0.11, 0.03), (ox, oy - 0.04, oz + 0.245), m_metal, bisel=0.005))
    objs.append(_cilindro("TuboMira", 0.028, 0.032, 0.16, (ox, oy - 0.03, oz + 0.285), m_body, rot=(math.pi / 2, 0.0, 0.0), segs=16))
    objs.append(_cilindro("LenteMira", 0.024, 0.024, 0.015, (ox, oy + 0.05, oz + 0.285), m_lente, rot=(math.pi / 2, 0.0, 0.0), segs=16))
    if rot_all != (0.0, 0.0, 0.0):
        eul = Euler(rot_all, "XYZ")
        for o in objs:
            o.rotation_euler = eul
    return objs


def _construir_protagonista(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    genero = str(cfg.get("genero") or "battle_royale")
    pal = cfg.get("paleta") or {}
    estilo_p = str(cfg.get("protagonista_estilo") or "").lower()
    objs: list[bpy.types.Object] = []

    es_br = genero == "battle_royale"
    es_hoodie_amarillo = "pikachu" in estilo_p or "amarill" in estilo_p

    c_ropa = "#5B3B8C" if es_br else str(pal.get("protagonista") or ("#C8323B" if genero == "survival_horror" else "#23262E"))
    c_chaleco = "#1D222D" if es_br else str(pal.get("secundario") or "#242A34")
    c_casco = "#F2EFEA" if es_br else c_ropa
    c_acento = "#E5365C" if es_br else str(pal.get("acento") or "#D8A44A")
    c_glow = str(pal.get("brillo") or "#38D8FF")
    if es_hoodie_amarillo:
        c_ropa = "#E5BE2C"
        c_acento = "#C82D2D"

    m_ropa = _material("HeroRopa", c_ropa, metallic=0.22 if es_br else 0.12, roughness=0.44, coat=0.28 if es_br else 0.0)
    m_chaleco = _material("HeroChaleco", c_chaleco, metallic=0.28, roughness=0.52)
    m_bota = _material("HeroBota", "#181A20", metallic=0.18, roughness=0.45)
    m_piel = _material("HeroPiel", "#E2BBA0", roughness=0.52)
    m_pelo = _material("HeroPelo", "#261B1A", roughness=0.56)
    m_casco = _material("HeroCasco", c_casco, metallic=0.25, roughness=0.24, coat=0.65)
    m_acento = _material("HeroAcento", c_acento, metallic=0.65, roughness=0.26, coat=0.4)
    m_metal = _material("HeroMetal", "#A2ACB8", metallic=0.88, roughness=0.24)
    m_glow = _material("HeroGlow", c_glow, emission_hex=c_glow, emission_strength=4.2)

    # Botas tácticas con suela, espinilleras y piernas orgánicas (loft)
    for sx in (-0.125, 0.125):
        objs.append(_caja("SuelaBota", (0.135, 0.25, 0.055), (sx, 0.03, 0.028), m_bota, bisel=0.015))
        objs.append(_caja("BotaSup", (0.125, 0.21, 0.14), (sx, 0.01, 0.12), m_bota, bisel=0.028))
        objs.append(_loft_elipses(
            "Pierna",
            [
                (sx, 0.0, 0.17, 0.058, 0.062),
                (sx, -0.01, 0.38, 0.068, 0.072),
                (sx, 0.0, 0.56, 0.064, 0.068),
                (sx, 0.0, 0.88, 0.088, 0.092),
            ],
            m_chaleco if not es_br else m_bota,
            lados=18,
        ))
        objs.append(_esfera("Rodillera", 0.068, (sx, 0.052, 0.54), m_acento if es_br else m_metal, scale=(0.95, 0.65, 1.15), segs=14))

    # Cadera estilizada / falda táctica o pantalón + cinturón con cartucheras
    if es_br:
        objs.append(_loft_elipses(
            "FaldaTactica",
            [
                (0.0, 0.0, 0.66, 0.26, 0.22),
                (0.0, 0.0, 0.84, 0.21, 0.16),
                (0.0, 0.0, 1.00, 0.17, 0.13),
            ],
            m_ropa,
            lados=24,
        ))
    else:
        objs.append(_loft_elipses(
            "Cadera",
            [(0.0, 0.0, 0.86, 0.19, 0.13), (0.0, 0.0, 1.02, 0.18, 0.12)],
            m_chaleco,
            lados=20,
        ))
    objs.append(_toro("Cinturon", 0.185, 0.028, (0.0, 0.0, 1.02), m_bota))
    objs.append(_caja("Hebilla", (0.085, 0.045, 0.065), (0.0, 0.18, 1.02), m_metal, bisel=0.008))
    for sx in (-0.18, 0.18):
        objs.append(_caja("Cartuchera", (0.065, 0.09, 0.11), (sx, 0.04, 0.96), m_chaleco, bisel=0.015))

    # Torso contorneado + chaleco táctico Nivel 2 con placas y bolsillos
    objs.append(_loft_elipses(
        "Torso",
        [
            (0.0, 0.0, 1.02, 0.16, 0.115),
            (0.0, 0.01, 1.22, 0.195, 0.135),
            (0.0, 0.0, 1.44, 0.215, 0.13),
            (0.0, 0.0, 1.54, 0.12, 0.095),
        ],
        m_ropa,
        lados=22,
    ))
    if es_br or genero == "accion_scifi":
        objs.append(_caja("PlacaPecho", (0.31, 0.24, 0.34), (0.0, 0.01, 1.29), m_chaleco, bisel=0.045))
        for px in (-0.085, 0.0, 0.085):
            objs.append(_caja("BolsaMag", (0.062, 0.055, 0.11), (px, 0.145, 1.20), m_acento, bisel=0.012))

    # Hombros, brazos articulados y guantes
    for sx in (-0.255, 0.255):
        objs.append(_esfera("Hombro", 0.085, (sx, 0.0, 1.45), m_acento if es_br else m_ropa, segs=16))
        objs.append(_cilindro("BrazoSup", 0.056, 0.048, 0.30, (sx * 1.06, 0.0, 1.29), m_piel if es_br else m_ropa, rot=(0.0, 0.08 * (-1 if sx < 0 else 1), 0.0)))
        objs.append(_cilindro("Antebrazo", 0.048, 0.042, 0.28, (sx * 1.10, 0.06, 1.04), m_bota, rot=(0.28, 0.0, 0.0)))
        objs.append(_esfera("Guante", 0.046, (sx * 1.10, 0.12, 0.89), m_bota, segs=12))

    # Cuello y cabeza estilizada
    objs.append(_cilindro("Cuello", 0.052, 0.056, 0.10, (0.0, 0.0, 1.57), m_piel))
    objs.append(_esfera("Cabeza", 0.125, (0.0, 0.01, 1.71), m_piel, scale=(0.92, 0.98, 1.08), segs=20))

    if es_br:
        # Casco estilizado PUBG Mobile (blanco/rosa-rojo, gafas tácticas, orejas/insignias) + Mochila Niv. 3 + Rifle a la espalda
        objs.append(_esfera("CascoBR", 0.148, (0.0, -0.01, 1.74), m_casco, scale=(1.02, 1.08, 1.02), segs=22))
        objs.append(_caja("VisorGafas", (0.20, 0.075, 0.068), (0.0, 0.125, 1.76), m_bota, bisel=0.018))
        objs.append(_caja("LenteGafas", (0.175, 0.04, 0.046), (0.0, 0.15, 1.76), m_glow, bisel=0.01))
        for sx in (-0.11, 0.11):
            objs.append(_esfera("OrejeraCasco", 0.056, (sx * 1.25, -0.01, 1.72), m_acento, scale=(0.6, 1.0, 1.0), segs=14))
            objs.append(_cilindro("EmblemaCasco", 0.038, 0.010, 0.11, (sx * 0.82, -0.02, 1.88), m_acento, rot=(-0.15, sx * 2.2, 0.0), segs=12))
        _agregar_mochila_tactica(objs, m_chaleco, m_acento, m_metal, m_glow, z_base=1.08)
    elif genero == "rpg_fantasia":
        objs.append(_esfera("Yelmo", 0.145, (0.0, 0.0, 1.74), m_chaleco, scale=(0.96, 1.05, 1.05), segs=18))
        for sx in (-1.0, 1.0):
            objs.append(_cilindro("Cuerno", 0.036, 0.008, 0.28, (sx * 0.13, -0.02, 1.86), m_acento, rot=(-0.25, sx * 0.65, 0.0), segs=12))
            objs.append(_cilindro("HombreraPua", 0.042, 0.008, 0.20, (sx * 0.34, 0.0, 1.56), m_acento, rot=(0.0, sx * 0.45, 0.0), segs=10))
        objs.append(_caja("Capa", (0.42, 0.04, 0.90), (0.0, -0.18, 1.08), m_chaleco, rot=(0.14, 0.0, 0.0), bisel=0.015))
        objs.append(_cilindro("Carcaj", 0.065, 0.055, 0.56, (0.12, -0.19, 1.32), m_bota, rot=(0.08, -0.32, 0.0), segs=12))
    elif genero == "accion_scifi":
        objs.append(_esfera("CascoSciFi", 0.15, (0.0, 0.0, 1.73), m_casco, scale=(0.96, 1.08, 1.02), segs=20))
        objs.append(_caja("VisorNeon", (0.19, 0.08, 0.075), (0.0, 0.125, 1.73), m_glow, bisel=0.018))
        _agregar_mochila_tactica(objs, m_chaleco, m_metal, m_acento, m_glow, z_base=1.10)
    else:
        objs.append(_esfera("Pelo", 0.138, (0.0, -0.02, 1.75), m_pelo, scale=(0.98, 1.04, 1.02), segs=18))
        objs.append(_cilindro("Coleta", 0.048, 0.022, 0.24, (0.0, -0.15, 1.66), m_pelo, rot=(0.55, 0.0, 0.0), segs=12))
        _agregar_mochila_tactica(objs, m_bota if not es_hoodie_amarillo else m_ropa, m_acento, m_metal, m_glow, z_base=1.10)
        if es_hoodie_amarillo:
            m_negro = _material("PuntaNegra", "#141414", roughness=0.55)
            m_mejilla = _material("MejillaRoja", "#D42828", roughness=0.45)
            for sx in (-0.11, 0.11):
                objs.append(_cilindro("OrejaCapucha", 0.042, 0.012, 0.24, (sx, -0.14, 1.56), m_ropa, rot=(-0.45, sx * 2.2, 0.0), segs=12))
                objs.append(_esfera("MejillaCapucha", 0.028, (sx * 0.9, -0.15, 1.41), m_mejilla, segs=10))
            objs.append(_caja("ColaRayo", (0.05, 0.18, 0.26), (0.0, -0.22, 1.05), m_ropa, rot=(-0.45, 0.0, 0.0), bisel=0.01))
            objs.append(_esfera("OjoCap1", 0.018, (-0.05, -0.16, 1.44), m_negro, segs=8))
            objs.append(_esfera("OjoCap2", 0.018, (0.05, -0.16, 1.44), m_negro, segs=8))

    return objs


def _construir_enemigo(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    genero = str(cfg.get("genero") or "battle_royale")
    pal = cfg.get("paleta") or {}
    objs: list[bpy.types.Object] = []

    if genero == "battle_royale":
        # Soldado rival táctico con casco militar Niv. 2, chaleco balístico, gafas rojas y rifle
        m_unif = _material("BotUnif", "#344038", roughness=0.72)
        m_chal = _material("BotChaleco", "#23262C", metallic=0.25, roughness=0.48)
        m_casco = _material("BotCasco", "#3E4A40", metallic=0.35, roughness=0.38, coat=0.25)
        m_bota = _material("BotBota", "#19191C", roughness=0.55)
        m_piel = _material("BotPiel", "#CFA689", roughness=0.58)
        m_visor = _material("BotVisor", "#FF4242", emission_hex="#FF3838", emission_strength=4.5)
        m_metal = _material("BotMetal", "#565E68", metallic=0.85, roughness=0.3)

        for sx in (-0.13, 0.13):
            objs.append(_caja("BotaBot", (0.14, 0.25, 0.15), (sx, 0.02, 0.075), m_bota, bisel=0.02))
            objs.append(_cilindro("PiernaBot", 0.082, 0.068, 0.78, (sx, 0.0, 0.52), m_unif))
            objs.append(_esfera("RodBot", 0.068, (sx, 0.05, 0.54), m_chal, scale=(1.0, 0.65, 1.1), segs=12))
        objs.append(_loft_elipses("TorsoBot", [(0, 0, 0.92, 0.20, 0.14), (0, 0, 1.25, 0.23, 0.155), (0, 0, 1.50, 0.22, 0.14)], m_unif))
        objs.append(_caja("ChalecoBot", (0.38, 0.28, 0.40), (0.0, 0.01, 1.27), m_chal, bisel=0.045))
        for px in (-0.09, 0.0, 0.09):
            objs.append(_caja("PouchBot", (0.065, 0.055, 0.12), (px, 0.16, 1.18), m_unif, bisel=0.012))
        for sx in (-0.28, 0.28):
            objs.append(_esfera("HombroBot", 0.09, (sx, 0.0, 1.44), m_chal, segs=14))
            objs.append(_cilindro("BrazoBot", 0.064, 0.052, 0.56, (sx * 1.04, 0.12, 1.18), m_unif, rot=(0.45, 0.0, 0.0)))
        objs.append(_esfera("CabezaBot", 0.125, (0.0, 0.02, 1.69), m_piel, segs=18))
        objs.append(_esfera("CascoMil", 0.152, (0.0, 0.0, 1.74), m_casco, scale=(1.02, 1.08, 0.95), segs=20))
        objs.append(_caja("VisorBot", (0.19, 0.065, 0.055), (0.0, 0.135, 1.70), m_visor, bisel=0.012))
        objs.append(_caja("RifleBot", (0.065, 0.68, 0.11), (0.24, 0.36, 1.16), m_metal, bisel=0.012))
        return objs

    # Horror / RPG / Sci-Fi enemigos mejorados
    c_piel = "#5C6458" if genero == "survival_horror" else "#3C464E" if genero == "rpg_fantasia" else "#3A3F4B"
    c_ropa = "#222024" if genero == "survival_horror" else "#2B2420" if genero == "rpg_fantasia" else "#1E222B"
    c_ojo = str(pal.get("peligro") or ("#FF3838" if genero != "rpg_fantasia" else "#4AD8FF"))

    m_piel = _material("EnemPiel", c_piel, roughness=0.75)
    m_ropa = _material("EnemRopa", c_ropa, metallic=0.45 if genero in ("rpg_fantasia", "accion_scifi") else 0.1, roughness=0.48)
    m_metal = _material("EnemMetal", "#6A707A", metallic=0.88, roughness=0.28)
    m_ojo = _material("EnemOjo", c_ojo, emission_hex=c_ojo, emission_strength=6.5)

    for sx in (-0.17, 0.17):
        objs.append(_caja("PieEnem", (0.17, 0.28, 0.14), (sx, 0.04, 0.07), m_ropa, bisel=0.02))
        objs.append(_cilindro("PiernaEnem", 0.09, 0.075, 0.78, (sx, 0.0, 0.50), m_ropa))
    objs.append(_caja("TorsoEnem", (0.56, 0.34, 0.62), (0.0, 0.05, 1.20), m_ropa, rot=(0.18, 0.0, 0.0), bisel=0.07))
    objs.append(_esfera("Joroba", 0.22, (0.0, -0.10, 1.48), m_piel, scale=(1.2, 0.9, 0.8), segs=16))
    for sx in (-0.36, 0.36):
        objs.append(_esfera("HombroEnem", 0.13, (sx, 0.06, 1.44), m_metal if genero != "survival_horror" else m_piel, segs=14))
        objs.append(_cilindro("BrazoEnem", 0.078, 0.058, 0.66, (sx * 1.05, 0.22, 1.12), m_piel, rot=(0.65, 0.0, 0.0)))
        objs.append(_cilindro("Garra", 0.04, 0.008, 0.22, (sx * 1.06, 0.44, 0.86), m_metal, rot=(1.1, 0.0, 0.0), segs=10))
    objs.append(_esfera("CabezaEnem", 0.16, (0.0, 0.18, 1.66), m_piel, scale=(0.92, 1.05, 1.10), segs=18))
    for sx in (-0.055, 0.055):
        objs.append(_esfera("OjoEnem", 0.024, (sx, 0.32, 1.68), m_ojo, segs=10))
    if genero == "rpg_fantasia":
        for sx in (-1.0, 1.0):
            objs.append(_cilindro("CuernoDraugr", 0.04, 0.01, 0.30, (sx * 0.14, 0.16, 1.82), m_metal, rot=(0.1, sx * 0.72, 0.0), segs=10))
        objs.append(_cilindro("MangoHacha", 0.025, 0.025, 1.05, (0.44, 0.38, 1.02), m_ropa, rot=(0.7, 0.15, 0.0), segs=10))
        objs.append(_caja("HojaHacha", (0.04, 0.28, 0.34), (0.48, 0.68, 1.34), m_metal, rot=(0.7, 0.15, 0.0), bisel=0.012))
    elif genero == "accion_scifi":
        objs.append(_caja("VisorMech", (0.24, 0.08, 0.07), (0.0, 0.32, 1.67), m_ojo, bisel=0.015))
        objs.append(_cilindro("CanonHombro", 0.06, 0.05, 0.42, (-0.36, 0.16, 1.64), m_metal, rot=(math.pi / 2, 0.0, 0.0), segs=12))
    else:
        for iz in range(4):
            objs.append(_cilindro(f"Espina{iz}", 0.045, 0.008, 0.22, (0.0, -0.18, 1.15 + iz * 0.12), m_piel, rot=(-0.9, 0.0, 0.0), segs=8))
    return objs


def _construir_vehiculo(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    """Montura espectral ártica (estilo caballo luminoso de PUBG Mobile Crónicas Árticas) con silla táctica."""
    pal = cfg.get("paleta") or {}
    c_cuerpo = "#5B6FA8"
    c_crin = str(pal.get("brillo") or "#4CF2FF")
    m_cuerpo = _material("HorseBody", c_cuerpo, metallic=0.32, roughness=0.26, coat=0.6)
    m_crin = _material("HorseMane", c_crin, metallic=0.15, roughness=0.2, emission_hex=c_crin, emission_strength=4.8)
    m_silla = _material("HorseSaddle", "#1F2430", metallic=0.35, roughness=0.45)
    m_oro = _material("HorseGold", "#E6B84C", metallic=0.9, roughness=0.2)
    m_casco = _material("HorseHoof", "#26324A", metallic=0.5, roughness=0.35)

    objs: list[bpy.types.Object] = []
    # Cuerpo musculoso del caballo (elipsoide alargado en Y)
    objs.append(_esfera("TorsoCaballo", 0.56, (0.0, 0.0, 1.24), m_cuerpo, scale=(0.68, 1.62, 0.78), segs=22))
    objs.append(_esfera("PechoCaballo", 0.40, (0.0, 0.68, 1.28), m_cuerpo, scale=(0.76, 0.85, 0.90), segs=18))
    objs.append(_esfera("GrupaCaballo", 0.42, (0.0, -0.68, 1.26), m_cuerpo, scale=(0.78, 0.92, 0.86), segs=18))

    # Cuello arqueado + cabeza + orejas + crin luminosa
    objs.append(_cilindro("CuelloCaballo", 0.22, 0.14, 0.72, (0.0, 0.92, 1.66), m_cuerpo, rot=(-0.48, 0.0, 0.0), segs=16))
    objs.append(_esfera("CabezaCaballo", 0.19, (0.0, 1.18, 1.94), m_cuerpo, scale=(0.72, 1.38, 0.78), rot=(0.42, 0.0, 0.0), segs=16))
    for sx in (-0.08, 0.08):
        objs.append(_cilindro("OrejaCaballo", 0.036, 0.008, 0.18, (sx, 1.06, 2.12), m_crin, rot=(-0.2, sx * 1.2, 0.0), segs=10))
        objs.append(_esfera("OjoCaballo", 0.025, (sx * 1.5, 1.24, 1.98), m_crin, segs=10))
    # Crin espectral a lo largo del cuello
    for k in range(5):
        objs.append(_esfera(f"Crin{k}", 0.11 - k * 0.01, (0.0, 0.74 + k * 0.08, 1.64 + k * 0.10), m_crin, scale=(0.45, 1.1, 1.2), segs=12))
    # Cola espectral flotante
    for k in range(4):
        objs.append(_esfera(f"Cola{k}", 0.14 - k * 0.02, (0.0, -1.06 - k * 0.16, 1.18 - k * 0.15), m_crin, scale=(0.62, 1.25, 1.1), segs=12))

    # 4 Patas articuladas con cascos brillantes
    for sx in (-0.23, 0.23):
        for sy, tag in ((0.64, "Del"), (-0.64, "Tras")):
            objs.append(_cilindro(f"Muslo{tag}", 0.11, 0.075, 0.56, (sx, sy, 0.86), m_cuerpo, segs=14))
            objs.append(_cilindro(f"Cana{tag}", 0.068, 0.056, 0.52, (sx, sy, 0.34), m_cuerpo, segs=14))
            objs.append(_cilindro(f"Casco{tag}", 0.068, 0.074, 0.10, (sx, sy, 0.05), m_casco, segs=12))
            objs.append(_toro(f"AroLuz{tag}", 0.072, 0.015, (sx, sy, 0.12), m_crin))

    # Silla de montar y estribos dorados
    objs.append(_caja("SillaMontar", (0.56, 0.62, 0.14), (0.0, -0.02, 1.62), m_silla, bisel=0.04))
    objs.append(_caja("RespaldoSilla", (0.48, 0.14, 0.16), (0.0, -0.28, 1.72), m_oro, bisel=0.03))
    return objs


def _construir_caja_botin(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    """Caja de botín militar estilo PUBG Mobile con esquineros de acero, broches y luz verde."""
    m_mad = _material("CrateWood", "#544738", roughness=0.72)
    m_met = _material("CrateSteel", "#2C323B", metallic=0.82, roughness=0.34)
    m_oro = _material("CrateLatch", "#D8A44A", metallic=0.88, roughness=0.24)
    m_luz = _material("CrateSmoke", "#38F28C", emission_hex="#38F28C", emission_strength=6.0)

    objs: list[bpy.types.Object] = []
    objs.append(_caja("CuerpoCaja", (0.86, 0.52, 0.42), (0.0, 0.0, 0.21), m_mad, bisel=0.025))
    objs.append(_caja("TapaCaja", (0.90, 0.56, 0.09), (0.0, 0.0, 0.45), m_met, bisel=0.02))
    for sx in (-0.42, 0.42):
        objs.append(_caja("BandaMetal", (0.06, 0.55, 0.44), (sx, 0.0, 0.22), m_met, bisel=0.01))
    for sx in (-0.22, 0.22):
        objs.append(_caja("BrocheCaja", (0.07, 0.05, 0.11), (sx, 0.27, 0.40), m_oro, bisel=0.008))
    objs.append(_cilindro("BalizaVerde", 0.07, 0.05, 0.08, (0.0, 0.0, 0.52), m_luz, segs=14))
    return objs


def _construir_monumento(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    genero = str(cfg.get("genero") or "battle_royale")
    pal = cfg.get("paleta") or {}
    objs: list[bpy.types.Object] = []

    c_piedra = "#B4ACA0" if genero == "survival_horror" else "#6A737C" if genero == "rpg_fantasia" else "#354154"
    c_acento = str(pal.get("acento") or "#D8A44A")
    c_glow = str(pal.get("brillo") or "#32B8FF")
    m_piedra = _material("MonPiedra", c_piedra, roughness=0.72)
    m_marmol = _material("MonMarmol", "#C8C0B2" if genero == "survival_horror" else "#8A929B", metallic=0.16, roughness=0.34)
    m_oro = _material("MonOro", c_acento, metallic=0.88, roughness=0.22)
    m_glow = _material("MonGlow", c_glow, emission_hex=c_glow, emission_strength=5.5)

    if genero == "battle_royale":
        # Portal Dimensional Ártico (como el portal azul gigante en el video de PUBG Mobile)
        objs.append(_cilindro("BasePortal", 2.1, 1.85, 0.34, (0.0, 0.0, 0.17), m_piedra, segs=12, smooth=False))
        objs.append(_toro("ArcoPortalExt", 1.85, 0.24, (0.0, 0.0, 2.15), m_piedra, rot=(math.pi / 2, 0.0, 0.0), maj_segs=28))
        objs.append(_toro("ArcoPortalLuz", 1.56, 0.11, (0.0, 0.0, 2.15), m_glow, rot=(math.pi / 2, 0.0, 0.0), maj_segs=28))
        objs.append(_toro("AnilloInterno", 1.12, 0.055, (0.0, 0.0, 2.15), m_oro, rot=(math.pi / 2, 0.0, 0.0), maj_segs=24))
        objs.append(_esfera("NucleoPortal", 0.42, (0.0, 0.0, 2.15), m_glow, scale=(1.0, 0.25, 1.0), segs=18))
        return objs

    objs.append(_cilindro("Base1", 1.35, 1.28, 0.28, (0.0, 0.0, 0.14), m_piedra, segs=8, smooth=False))
    objs.append(_cilindro("Base2", 1.05, 0.98, 0.30, (0.0, 0.0, 0.43), m_piedra, segs=8, smooth=False))
    objs.append(_caja("Pedestal", (1.28, 1.28, 1.18), (0.0, 0.0, 1.17), m_piedra, bisel=0.05))
    objs.append(_caja("PlacaFrontal", (0.72, 0.08, 0.34), (0.0, 0.65, 1.22), m_oro, bisel=0.015))

    if genero == "survival_horror":
        objs.append(_cilindro("TunicaInf", 0.50, 0.32, 1.12, (0.0, 0.0, 2.32), m_marmol, segs=18))
        objs.append(_cilindro("TunicaSup", 0.30, 0.24, 0.56, (0.0, 0.0, 3.12), m_marmol, segs=16))
        objs.append(_esfera("CabezaEstatua", 0.17, (0.0, 0.02, 3.55), m_marmol, scale=(0.92, 1.0, 1.12), segs=16))
        objs.append(_toro("CoronaEstatua", 0.17, 0.028, (0.0, 0.02, 3.64), m_oro, rot=(0.1, 0.0, 0.0)))
        objs.append(_cilindro("BrazoAlzado", 0.075, 0.058, 0.68, (-0.32, 0.08, 3.46), m_marmol, rot=(0.1, -0.35, 0.0), segs=12))
        objs.append(_cilindro("BrazoBalanza", 0.072, 0.055, 0.62, (0.30, 0.10, 3.04), m_marmol, rot=(0.35, 0.38, 0.0), segs=12))
        objs.append(_cilindro("Asta", 0.03, 0.025, 2.35, (-0.48, 0.12, 3.35), m_oro, segs=10))
        objs.append(_esfera("OrbeAsta", 0.09, (-0.48, 0.12, 4.55), m_glow, segs=12))
        objs.append(_caja("Estandarte", (0.05, 0.52, 0.88), (-0.48, -0.15, 4.02), m_marmol, bisel=0.012))
    elif genero == "rpg_fantasia":
        objs.append(_cilindro("Obelisco", 0.48, 0.22, 2.35, (0.0, 0.0, 2.92), m_marmol, segs=6, smooth=False))
        objs.append(_toro("AnilloRuna", 0.58, 0.06, (0.0, 0.0, 3.15), m_oro, rot=(math.pi / 2, 0.0, 0.0)))
        objs.append(_esfera("CristalRuna", 0.24, (0.0, 0.0, 3.15), m_glow, scale=(0.8, 0.8, 1.3), segs=12))
        for sx in (-0.95, 0.95):
            objs.append(_cilindro("BraseroPie", 0.20, 0.14, 0.78, (sx, 0.65, 0.68), m_piedra, segs=10))
            objs.append(_cilindro("BraseroCuenco", 0.16, 0.28, 0.22, (sx, 0.65, 1.16), m_oro, segs=12))
            objs.append(_esfera("FuegoBrasero", 0.18, (sx, 0.65, 1.34), m_glow, scale=(1.0, 1.0, 1.35), segs=10))
    else:
        objs.append(_toro("Orbita1", 0.92, 0.06, (0.0, 0.0, 2.75), m_oro, rot=(0.7, 0.4, 0.0)))
        objs.append(_toro("Orbita2", 0.76, 0.05, (0.0, 0.0, 2.75), m_marmol, rot=(-0.6, 0.9, 0.0)))
        objs.append(_esfera("NucleoCentral", 0.42, (0.0, 0.0, 2.75), m_glow, segs=18))

    return objs


def _construir_npc(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    genero = str(cfg.get("genero") or "rpg_fantasia")
    pal = cfg.get("paleta") or {}
    objs: list[bpy.types.Object] = []

    if genero == "battle_royale":
        # Aliado de escuadra táctico (uniforme azul-gris + casco táctico + mochila)
        m_unif = _material("AllyUnif", "#2C4C6E", roughness=0.55)
        m_chal = _material("AllyChal", "#1C222B", metallic=0.25, roughness=0.45)
        m_casco = _material("AllyCasco", "#3278B8", metallic=0.3, roughness=0.28, coat=0.5)
        m_piel = _material("AllyPiel", "#DCBA9B", roughness=0.55)
        m_glow = _material("AllyGlow", "#4CF2C8", emission_hex="#4CF2C8", emission_strength=4.0)
        m_metal = _material("AllyMetal", "#8E9AA8", metallic=0.85, roughness=0.28)
        for sx in (-0.125, 0.125):
            objs.append(_caja("BotaAlly", (0.13, 0.24, 0.15), (sx, 0.02, 0.075), m_chal, bisel=0.02))
            objs.append(_cilindro("PiernaAlly", 0.078, 0.065, 0.76, (sx, 0.0, 0.52), m_unif))
        objs.append(_loft_elipses("TorsoAlly", [(0, 0, 0.92, 0.19, 0.13), (0, 0, 1.25, 0.21, 0.145), (0, 0, 1.50, 0.20, 0.13)], m_unif))
        objs.append(_caja("ChalecoAlly", (0.35, 0.26, 0.36), (0.0, 0.01, 1.27), m_chal, bisel=0.04))
        for sx in (-0.26, 0.26):
            objs.append(_cilindro("BrazoAlly", 0.06, 0.05, 0.56, (sx, 0.05, 1.18), m_unif, rot=(0.22, 0.0, 0.0)))
        objs.append(_esfera("CabezaAlly", 0.125, (0.0, 0.01, 1.69), m_piel, segs=18))
        objs.append(_esfera("CascoAlly", 0.148, (0.0, 0.0, 1.74), m_casco, scale=(1.02, 1.06, 0.96), segs=18))
        objs.append(_caja("VisorAlly", (0.18, 0.05, 0.05), (0.0, 0.135, 1.72), m_glow, bisel=0.01))
        _agregar_mochila_tactica(objs, m_chal, m_casco, m_metal, m_glow, z_base=1.08)
        return objs

    c_tunica = "#8E7342" if genero == "rpg_fantasia" else "#3C5C6E" if genero == "survival_horror" else "#2B6A7A"
    m_tunica = _material("NpcTunica", c_tunica, roughness=0.72)
    m_mangas = _material("NpcMangas", "#4D555E", roughness=0.68)
    m_bota = _material("NpcBota", "#2C221A", roughness=0.65)
    m_piel = _material("NpcPiel", "#D2A98A", roughness=0.55)
    m_pelo = _material("NpcPelo", "#967B42" if genero == "rpg_fantasia" else "#2E2520", roughness=0.62)
    m_acento = _material("NpcAcento", str(pal.get("acento") or "#D8A44A"), metallic=0.75, roughness=0.28)

    for sx in (-0.12, 0.12):
        objs.append(_caja("BotaNpc", (0.13, 0.23, 0.15), (sx, 0.02, 0.075), m_bota, bisel=0.02))
        objs.append(_cilindro("PiernaNpc", 0.075, 0.065, 0.72, (sx, 0.0, 0.50), m_bota))
    objs.append(_cilindro("FaldonNpc", 0.26, 0.20, 0.34, (0.0, 0.0, 0.94), m_tunica, segs=16))
    objs.append(_caja("TorsoNpc", (0.40, 0.25, 0.46), (0.0, 0.0, 1.28), m_tunica, bisel=0.055))
    objs.append(_caja("CintoNpc", (0.42, 0.27, 0.065), (0.0, 0.0, 1.05), m_bota, bisel=0.015))
    objs.append(_caja("BrocheNpc", (0.08, 0.05, 0.07), (0.0, 0.14, 1.05), m_acento, bisel=0.01))
    for sx in (-0.26, 0.26):
        objs.append(_cilindro("BrazoNpc", 0.062, 0.052, 0.56, (sx, 0.02, 1.18), m_mangas, rot=(0.12, sx * -0.2, 0.0), segs=12))
        objs.append(_esfera("ManoNpc", 0.046, (sx * 1.05, 0.06, 0.89), m_piel, segs=10))
    objs.append(_cilindro("CuelloNpc", 0.055, 0.058, 0.09, (0.0, 0.0, 1.56), m_piel))
    objs.append(_esfera("CabezaNpc", 0.125, (0.0, 0.01, 1.69), m_piel, scale=(0.92, 1.0, 1.08), segs=18))
    objs.append(_esfera("CabelloNpc", 0.132, (0.0, -0.02, 1.72), m_pelo, scale=(1.0, 1.05, 1.05), segs=18))
    objs.append(_caja("MelenaNpc", (0.22, 0.09, 0.24), (0.0, -0.10, 1.58), m_pelo, bisel=0.025))
    return objs


def _construir_reliquia(cfg: dict[str, Any]) -> list[bpy.types.Object]:
    pal = cfg.get("paleta") or {}
    c_acento = str(pal.get("acento") or "#E6B84C")
    c_glow = str(pal.get("brillo") or "#5CE1E6")
    m_oro = _material("RelOro", c_acento, metallic=0.92, roughness=0.20)
    m_glow = _material("RelGlow", c_glow, emission_hex=c_glow, emission_strength=6.0)
    m_base = _material("RelBase", "#242830", metallic=0.65, roughness=0.35)

    objs: list[bpy.types.Object] = []
    objs.append(_cilindro("BaseRel", 0.28, 0.22, 0.12, (0.0, 0.0, 0.06), m_base, segs=12))
    objs.append(_toro("AroExt", 0.30, 0.045, (0.0, 0.0, 0.48), m_oro, rot=(math.pi / 2, 0.0, 0.0)))
    objs.append(_toro("AroInt", 0.20, 0.03, (0.0, 0.0, 0.48), m_oro, rot=(math.pi / 2, 0.0, math.pi / 4)))
    objs.append(_esfera("GemaCentro", 0.13, (0.0, 0.0, 0.48), m_glow, scale=(0.75, 0.55, 1.25), segs=14))
    for ang in (0.0, math.pi / 2, math.pi, 1.5 * math.pi):
        objs.append(_cilindro("PuntaRel", 0.035, 0.006, 0.14, (math.cos(ang) * 0.36, 0.0, 0.48 + math.sin(ang) * 0.36), m_oro, rot=(0.0, -ang + math.pi / 2, 0.0), segs=8))
    return objs


BUILDERS = {
    "protagonista": _construir_protagonista,
    "enemigo": _construir_enemigo,
    "monumento": _construir_monumento,
    "npc": _construir_npc,
    "arma_reliquia": _construir_reliquia,
    "arma_principal": _construir_rifle_tactico,
    "vehiculo": _construir_vehiculo,
    "caja_botin": _construir_caja_botin,
}


def main() -> int:
    argv = sys.argv
    if "--" not in argv:
        print(json.dumps({"ok": False, "error": "Faltan argumentos tras -- (manifest.json salida_dir)"}))
        return 2
    args = argv[argv.index("--") + 1:]
    if len(args) < 2:
        print(json.dumps({"ok": False, "error": "Uso: manifest.json salida_dir"}))
        return 2

    manifest_path = Path(args[0])
    out_dir = Path(args[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    pedir = cfg.get("assets") or list(BUILDERS.keys())

    t0 = time.time()
    resultados: list[dict[str, Any]] = []
    for asset_id in pedir:
        fn = BUILDERS.get(str(asset_id))
        if fn is None:
            continue
        _limpiar_escena()
        objs = fn(cfg)
        info = _normalizar_y_exportar(objs, out_dir / f"{asset_id}.glb")
        info["id"] = str(asset_id)
        resultados.append(info)

    salida = {
        "ok": True,
        "blender_version": bpy.app.version_string,
        "tiempo_s": round(time.time() - t0, 2),
        "assets": resultados,
    }
    print(json.dumps(salida, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
