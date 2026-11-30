"""Worker headless para FreeCAD 1.1.4 que modela todos los assets BRep 3D de un videojuego de Matick.

Ejecución típica (vía freecadcmd.exe):
  freecadcmd.exe juego_freecad_worker.py <ruta_gdd.json> <dir_salida_modelos> [solo_assets_csv]

Por cada asset genera 3 artefactos reales en <dir_salida_modelos>:
  - <id>.glb    -> Malla PBR binaria glTF 2.0 lista para Three.js (Y-up en metros, minY=0)
  - <id>.FCStd  -> Documento CAD paramétrico nativo editable en FreeCAD 1.1.4
  - <id>.step   -> Sólido industrial ISO 10303-21 STEP

Además imprime una línea `FREECAD_RESULTADO_JSON={...}` en stdout.
"""
from __future__ import annotations

import json
import math
import os
import struct
import sys
from pathlib import Path

_DIR_THIS = Path(__file__).resolve().parent
if str(_DIR_THIS) not in sys.path:
    sys.path.insert(0, str(_DIR_THIS))

import FreeCAD
import MeshPart
import Part


def _vec(x: float, y: float, z: float) -> FreeCAD.Vector:
    return FreeCAD.Vector(float(x), float(y), float(z))


def _hex_a_rgba(color: str | tuple | list | None, fallback=(0.75, 0.78, 0.82, 1.0)) -> tuple[float, float, float, float]:
    if isinstance(color, (tuple, list)) and len(color) >= 3:
        vals = [float(c) for c in color[:4]]
        if len(vals) == 3:
            vals.append(1.0)
        return (vals[0], vals[1], vals[2], vals[3])
    s = str(color or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            r = int(s[0:2], 16) / 255.0
            g = int(s[2:4], 16) / 255.0
            b = int(s[4:6], 16) / 255.0
            return (r, g, b, 1.0)
        except ValueError:
            pass
    return fallback


def _srgb_a_lineal(c: float) -> float:
    c = max(0.0, min(1.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgba_lineal(rgba: tuple[float, float, float, float]) -> list[float]:
    return [
        round(_srgb_a_lineal(rgba[0]), 5),
        round(_srgb_a_lineal(rgba[1]), 5),
        round(_srgb_a_lineal(rgba[2]), 5),
        round(float(rgba[3]), 4),
    ]


def _box_centrado(w: float, d: float, h: float, cx: float = 0.0, cy: float = 0.0, z_base: float = 0.0) -> Part.Shape:
    return Part.makeBox(float(w), float(d), float(h), _vec(cx - w / 2.0, cy - d / 2.0, z_base))


def _fillet_seguro(shape: Part.Shape, radio: float) -> Part.Shape:
    try:
        edges = list(getattr(shape, "Edges", []) or [])
        if not edges or radio <= 0.0:
            return shape
        out = shape.makeFillet(float(radio), edges)
        if out and not out.isNull():
            return out
    except Exception:
        pass
    return shape


def _chamfer_seguro(shape: Part.Shape, dist: float) -> Part.Shape:
    try:
        edges = list(getattr(shape, "Edges", []) or [])
        if not edges or dist <= 0.0:
            return shape
        out = shape.makeChamfer(float(dist), edges)
        if out and not out.isNull():
            return out
    except Exception:
        pass
    return shape


def _rotar_shape(shape: Part.Shape, centro: tuple[float, float, float], eje: tuple[float, float, float], ang_deg: float) -> Part.Shape:
    s = shape.copy()
    s.rotate(_vec(*centro), _vec(*eje), float(ang_deg))
    return s


def _fusiones(shapes: list[Part.Shape]) -> Part.Shape:
    valid = [s for s in shapes if s is not None and not s.isNull()]
    if not valid:
        return Part.makeBox(10, 10, 10)
    base = valid[0]
    for s in valid[1:]:
        try:
            base = base.fuse(s)
        except Exception:
            try:
                base = Part.makeCompound([base, s])
            except Exception:
                pass
    return base


class EnsamblajeCAD:
    """Agrupa piezas BRep con su acabado PBR y las exporta a .FCStd, .step y .glb."""

    def __init__(self, nombre: str) -> None:
        self.nombre = nombre
        self.piezas: list[dict] = []

    def agregar(
        self,
        etiqueta: str,
        shape: Part.Shape,
        color,
        metallic: float = 0.25,
        roughness: float = 0.48,
        emissive: tuple[float, float, float] | None = None,
    ) -> None:
        if shape is None or shape.isNull():
            return
        self.piezas.append({
            "etiqueta": etiqueta,
            "shape": shape,
            "rgba": _hex_a_rgba(color),
            "metallic": max(0.0, min(1.0, float(metallic))),
            "roughness": max(0.04, min(1.0, float(roughness))),
            "emissive": [round(float(x), 4) for x in emissive[:3]] if emissive else None,
        })

    def exportar(self, carpeta_out: Path, asset_id: str) -> dict:
        carpeta_out.mkdir(parents=True, exist_ok=True)
        doc = FreeCAD.newDocument(asset_id)
        objs_step = []

        min_x = float("inf")
        max_x = float("-inf")
        min_y = float("inf")
        max_y = float("-inf")
        min_z = float("inf")
        max_z = float("-inf")

        for idx, p in enumerate(self.piezas):
            bb = p["shape"].BoundBox
            min_x = min(min_x, bb.XMin)
            max_x = max(max_x, bb.XMax)
            min_y = min(min_y, bb.YMin)
            max_y = max(max_y, bb.YMax)
            min_z = min(min_z, bb.ZMin)
            max_z = max(max_z, bb.ZMax)
            obj = doc.addObject("Part::Feature", f"{asset_id}_{idx:02d}_{p['etiqueta'][:18]}")
            obj.Label = p["etiqueta"]
            obj.Shape = p["shape"]
            objs_step.append(obj)

        doc.recompute()
        fcstd_path = carpeta_out / f"{asset_id}.FCStd"
        step_path = carpeta_out / f"{asset_id}.step"
        glb_path = carpeta_out / f"{asset_id}.glb"

        doc.saveAs(str(fcstd_path))
        Part.export(objs_step, str(step_path))

        cx = 0.5 * (min_x + max_x) if math.isfinite(min_x) else 0.0
        cy = 0.5 * (min_y + max_y) if math.isfinite(min_y) else 0.0
        base_z = min_z if math.isfinite(min_z) else 0.0

        total_verts = 0
        total_tris = 0
        bin_buf = bytearray()
        materials = []
        nodes = []
        meshes = []
        buffer_views = []
        accessors = []

        def _append_bytes(raw: bytes) -> tuple[int, int]:
            while len(bin_buf) % 4 != 0:
                bin_buf.append(0)
            off = len(bin_buf)
            bin_buf.extend(raw)
            return off, len(raw)

        for idx, p in enumerate(self.piezas):
            shp = p["shape"]
            bb = shp.BoundBox
            diag = max(20.0, math.sqrt((bb.XLength ** 2) + (bb.YLength ** 2) + (bb.ZLength ** 2)))
            lin_defl = max(1.8, min(14.0, diag / 70.0))
            m = MeshPart.meshFromShape(
                Shape=shp,
                LinearDeflection=lin_defl,
                AngularDeflection=0.35,
                Relative=False,
            )
            pts, tris = m.Topology
            if not pts or not tris:
                continue

            # Expandir por triángulo con normales por cara para nitidez CAD BRep sin artefactos
            # Transformación FreeCAD Z-up (mm) -> glTF Y-up (m): (x - cx)*0.001, (z - base_z)*0.001, -(y - cy)*0.001
            pos_list = []
            norm_list = []
            idx_list = []
            p_min = [float("inf"), float("inf"), float("inf")]
            p_max = [float("-inf"), float("-inf"), float("-inf")]

            def _to_gltf(v) -> tuple[float, float, float]:
                return (
                    (float(v[0]) - cx) * 0.001,
                    (float(v[2]) - base_z) * 0.001,
                    -(float(v[1]) - cy) * 0.001,
                )

            v_cursor = 0
            for tri in tris:
                i0, i1, i2 = int(tri[0]), int(tri[1]), int(tri[2])
                a = _to_gltf(pts[i0])
                b = _to_gltf(pts[i1])
                c = _to_gltf(pts[i2])
                ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                nx = uy * vz - uz * vy
                ny = uz * vx - ux * vz
                nz = ux * vy - uy * vx
                nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nlen < 1e-12:
                    continue
                nx /= nlen
                ny /= nlen
                nz /= nlen
                for pt in (a, b, c):
                    pos_list.extend(pt)
                    norm_list.extend((nx, ny, nz))
                    idx_list.append(v_cursor)
                    v_cursor += 1
                    for k in range(3):
                        if pt[k] < p_min[k]:
                            p_min[k] = pt[k]
                        if pt[k] > p_max[k]:
                            p_max[k] = pt[k]

            if v_cursor == 0:
                continue

            total_verts += v_cursor
            total_tris += v_cursor // 3

            raw_pos = struct.pack("<" + "f" * len(pos_list), *pos_list)
            raw_norm = struct.pack("<" + "f" * len(norm_list), *norm_list)
            raw_idx = struct.pack("<" + "I" * len(idx_list), *idx_list)

            off_p, len_p = _append_bytes(raw_pos)
            bv_pos = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": off_p, "byteLength": len_p, "target": 34962})
            acc_pos = len(accessors)
            accessors.append({
                "bufferView": bv_pos,
                "componentType": 5126,
                "count": v_cursor,
                "type": "VEC3",
                "min": [round(v, 6) for v in p_min],
                "max": [round(v, 6) for v in p_max],
            })

            off_n, len_n = _append_bytes(raw_norm)
            bv_norm = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": off_n, "byteLength": len_n, "target": 34962})
            acc_norm = len(accessors)
            accessors.append({
                "bufferView": bv_norm,
                "componentType": 5126,
                "count": v_cursor,
                "type": "VEC3",
            })

            off_i, len_i = _append_bytes(raw_idx)
            bv_idx = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": off_i, "byteLength": len_i, "target": 34963})
            acc_idx = len(accessors)
            accessors.append({
                "bufferView": bv_idx,
                "componentType": 5125,
                "count": len(idx_list),
                "type": "SCALAR",
            })

            mat_idx = len(materials)
            mat_def = {
                "name": p["etiqueta"],
                "pbrMetallicRoughness": {
                    "baseColorFactor": _rgba_lineal(p["rgba"]),
                    "metallicFactor": round(min(0.45, p["metallic"]), 3),
                    "roughnessFactor": round(max(0.28, p["roughness"]), 3),
                },
                "doubleSided": True,
            }
            if p["emissive"]:
                mat_def["emissiveFactor"] = p["emissive"]
            materials.append(mat_def)

            mesh_idx = len(meshes)
            meshes.append({
                "name": p["etiqueta"],
                "primitives": [{
                    "attributes": {"POSITION": acc_pos, "NORMAL": acc_norm},
                    "indices": acc_idx,
                    "material": mat_idx,
                }],
            })
            nodes.append({"name": p["etiqueta"], "mesh": mesh_idx})

        if not nodes:
            raise RuntimeError(f"Asset {asset_id} no generó triángulos válidos en FreeCAD.")

        while len(bin_buf) % 4 != 0:
            bin_buf.append(0)

        root_node_idx = len(nodes)
        nodes.append({"name": self.nombre, "children": list(range(len(nodes)))})

        gltf_json = {
            "asset": {"version": "2.0", "generator": "Matick Studio LM · FreeCAD 1.1.4 CAD-to-GLB"},
            "scene": 0,
            "scenes": [{"name": self.nombre, "nodes": [root_node_idx]}],
            "nodes": nodes,
            "meshes": meshes,
            "materials": materials,
            "accessors": accessors,
            "bufferViews": buffer_views,
            "buffers": [{"byteLength": len(bin_buf)}],
        }
        json_bytes = json.dumps(gltf_json, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        while len(json_bytes) % 4 != 0:
            json_bytes += b" "

        total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
        header = struct.pack("<III", 0x46546C67, 2, total_len)
        chunk_json = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
        chunk_bin = struct.pack("<II", len(bin_buf), 0x004E4942) + bytes(bin_buf)
        glb_path.write_bytes(header + chunk_json + chunk_bin)

        FreeCAD.closeDocument(doc.Name)
        return {
            "id": asset_id,
            "ok": True,
            "glb": str(glb_path),
            "fcstd": str(fcstd_path),
            "step": str(step_path),
            "vertices": total_verts,
            "triangulos": total_tris,
            "piezas": len(nodes) - 1,
        }


# ------------------------------------------------------------------ Constructores BRep CAD de Videojuegos (mm)

def _construir_protagonista(pal: dict, genero: str) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("ProtagonistaCAD")
    c_prim = pal.get("primario", "#4f6d90")
    if c_prim in ("#3a4d63", "#1e2833"):
        c_prim = "#4f6d90"
    c_acc = pal.get("acento", "#5be0c8")
    c_armor = "#3e4959" if genero in {"horror", "battle_royale", "scifi"} else "#6b543e"

    # Botas y piernas articuladas (altura total ~ 1780 mm)
    for lado, sx in (("Izq", -135.0), ("Der", 135.0)):
        bota = _fillet_seguro(_box_centrado(130, 230, 140, sx, 25, 0), 14)
        ens.agregar(f"Bota{lado}", bota, "#2c3340", metallic=0.18, roughness=0.52)
        canilla = Part.makeCylinder(64, 410, _vec(sx, 0, 130))
        muslo = Part.makeCylinder(78, 390, _vec(sx, 0, 530))
        rodilla = Part.makeSphere(72, _vec(sx, 0, 540))
        ens.agregar(f"Pierna{lado}", _fusiones([canilla, muslo]), c_armor, metallic=0.15, roughness=0.55)
        ens.agregar(f"Rodillera{lado}", rodilla, "#58687d", metallic=0.25, roughness=0.38)

    # Cinturón táctico y torso blindado con bisel CAD
    pelvis = _chamfer_seguro(_box_centrado(380, 240, 180, 0, 0, 880), 18)
    ens.agregar("Cinturon", pelvis, "#4c4234", metallic=0.2, roughness=0.48)

    torso = _chamfer_seguro(_box_centrado(460, 270, 480, 0, 0, 1040), 22)
    placa_pecho = _chamfer_seguro(_box_centrado(360, 75, 290, 0, 145, 1180), 14)
    ens.agregar("TorsoBlindado", _fusiones([torso, placa_pecho]), c_prim, metallic=0.22, roughness=0.40)

    # Mochila táctica / módulo reactor dorsal
    mochila = _fillet_seguro(_box_centrado(300, 145, 360, 0, -185, 1100), 18)
    ens.agregar("MochilaCAD", mochila, "#556378", metallic=0.2, roughness=0.45)
    nucleo_esp = Part.makeCylinder(46, 40, _vec(0, -245, 1290), _vec(0, -1, 0))
    ens.agregar("NucleoDorsal", nucleo_esp, c_acc, metallic=0.15, roughness=0.28, emissive=(0.15, 0.72, 0.8))

    # Hombros y brazos
    for lado, sx in (("Izq", -310.0), ("Der", 310.0)):
        hombrera = Part.makeSphere(88, _vec(sx, 0, 1450))
        brazo = Part.makeCylinder(54, 480, _vec(sx, 0, 960))
        guante = _fillet_seguro(_box_centrado(105, 115, 130, sx, 0, 870), 12)
        ens.agregar(f"Hombro{lado}", hombrera, "#61738c", metallic=0.25, roughness=0.35)
        ens.agregar(f"Brazo{lado}", brazo, c_prim, metallic=0.18, roughness=0.48)
        ens.agregar(f"Guante{lado}", guante, "#313a47", metallic=0.15, roughness=0.58)

    # Casco paramétrico con visor táctico emisivo
    cuello = Part.makeCylinder(65, 100, _vec(0, 0, 1490))
    casco = _fillet_seguro(_box_centrado(240, 265, 250, 0, 0, 1560), 34)
    visor = _fillet_seguro(_box_centrado(195, 65, 76, 0, 118, 1650), 10)
    ens.agregar("CascoCAD", _fusiones([cuello, casco]), "#455469", metallic=0.25, roughness=0.35)
    ens.agregar("VisorEmisivo", visor, c_acc, metallic=0.1, roughness=0.25, emissive=(0.18, 0.78, 0.9))
    return ens


def _construir_enemigo(pal: dict, genero: str) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("EnemigoCAD")
    c_hostil = "#4f2728" if genero != "skyrim" else "#3e4652"
    c_glow = pal.get("peligro", "#ff3b4e")

    # Piernas mecánicas pesadas
    for lado, sx in (("Izq", -160.0), ("Der", 160.0)):
        pie = _chamfer_seguro(_box_centrado(165, 255, 130, sx, 25, 0), 14)
        pata = Part.makeCylinder(74, 780, _vec(sx, 0, 120))
        ens.agregar(f"Pata{lado}", _fusiones([pie, pata]), "#22262e", metallic=0.65, roughness=0.42)

    torso = _chamfer_seguro(_box_centrado(540, 320, 560, 0, 0, 880), 28)
    coraza = _chamfer_seguro(_box_centrado(420, 110, 320, 0, 155, 1060), 16)
    ens.agregar("ChasisHostil", _fusiones([torso, coraza]), c_hostil, metallic=0.68, roughness=0.38)

    # Núcleo pectoral peligroso + cabeza angular
    nucleo = Part.makeSphere(85, _vec(0, 185, 1180))
    ens.agregar("NucleoHostil", nucleo, c_glow, metallic=0.25, roughness=0.2, emissive=(0.9, 0.12, 0.16))

    cabeza = _chamfer_seguro(_box_centrado(250, 270, 250, 0, 10, 1460), 26)
    visor = _box_centrado(190, 55, 58, 0, 135, 1565)
    ens.agregar("CabezaHostil", cabeza, "#1b1e24", metallic=0.8, roughness=0.3)
    ens.agregar("OjosHostil", visor, c_glow, metallic=0.2, roughness=0.12, emissive=(0.95, 0.15, 0.15))

    for lado, sx in (("Izq", -360.0), ("Der", 360.0)):
        hom = _chamfer_seguro(_box_centrado(180, 210, 190, sx, 0, 1290), 20)
        brazo = Part.makeCylinder(64, 520, _vec(sx, 20, 790))
        ens.agregar(f"BrazoHostil{lado}", _fusiones([hom, brazo]), "#2d323b", metallic=0.72, roughness=0.35)
    return ens


def _construir_npc(pal: dict, genero: str) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("NpcCAD")
    c_tunica = "#2f4e5c" if genero in {"battle_royale", "scifi"} else "#5b402a"
    c_oro = pal.get("acento", "#e5b857")

    # Túnica/falda cónica CAD + torso elegante + capa trasera
    falda = Part.makeCone(290, 180, 860, _vec(0, 0, 0))
    torso = _fillet_seguro(_box_centrado(390, 230, 520, 0, 0, 840), 22)
    ens.agregar("CuerpoNPC", _fusiones([falda, torso]), c_tunica, metallic=0.2, roughness=0.68)

    hombreras = _chamfer_seguro(_box_centrado(500, 240, 105, 0, -10, 1310), 18)
    medallon = Part.makeCylinder(58, 42, _vec(0, 118, 1230), _vec(0, 1, 0))
    ens.agregar("AdornoNPC", _fusiones([hombreras, medallon]), c_oro, metallic=0.88, roughness=0.24)

    cabeza = Part.makeSphere(122, _vec(0, 0, 1525))
    diadema = Part.makeTorus(126, 22, _vec(0, 0, 1580))
    ens.agregar("CabezaNPC", cabeza, "#d8b498", metallic=0.05, roughness=0.58)
    ens.agregar("CoronaNPC", diadema, c_oro, metallic=0.92, roughness=0.22, emissive=(0.45, 0.32, 0.08))
    return ens


def _construir_monumento(pal: dict, genero: str) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("MonumentoCAD")
    c_piedra = "#28303b"
    c_oro = pal.get("acento", "#5be0c8")

    # Base hexagonal escalonada + anillos rúnicos/tecnológicos
    b1 = Part.makeCylinder(2400, 320, _vec(0, 0, 0))
    b2 = Part.makeCylinder(1850, 280, _vec(0, 0, 320))
    b3 = Part.makeCylinder(1250, 220, _vec(0, 0, 600))
    ens.agregar("BasamentoCAD", _fusiones([b1, b2, b3]), c_piedra, metallic=0.35, roughness=0.62)

    # 4 pilares inclinados hacia el portal superior
    pilares = []
    for k in range(4):
        ang = k * 90.0 + 45.0
        px = math.cos(math.radians(ang)) * 1350.0
        py = math.sin(math.radians(ang)) * 1350.0
        pil = _chamfer_seguro(_box_centrado(340, 340, 3400, px, py, 600), 28)
        pilares.append(pil)
    dintel = Part.makeCylinder(1650, 280, _vec(0, 0, 3950))
    ens.agregar("ColumnataCAD", _fusiones(pilares + [dintel]), "#3d4a5d", metallic=0.72, roughness=0.34)

    anillo = _rotar_shape(Part.makeTorus(1100, 145, _vec(0, 0, 2600)), (0, 0, 2600), (1, 0, 0), 90.0)
    orbe = Part.makeSphere(460, _vec(0, 0, 2600))
    ens.agregar("AnilloPortal", anillo, c_oro, metallic=0.88, roughness=0.2, emissive=(0.15, 0.65, 0.85))
    ens.agregar("NucleoPortal", orbe, "#7af5ff", metallic=0.15, roughness=0.1, emissive=(0.25, 0.85, 0.95))
    return ens


def _construir_reliquia(pal: dict) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("ReliquiaCAD")
    c_oro = pal.get("acento", "#e6b84e")
    pedestal = Part.makeCylinder(240, 120, _vec(0, 0, 0))
    aro1 = _rotar_shape(Part.makeTorus(260, 36, _vec(0, 0, 420)), (0, 0, 420), (1, 0, 0), 90.0)
    aro2 = _rotar_shape(Part.makeTorus(200, 28, _vec(0, 0, 420)), (0, 0, 420), (0, 1, 0), 65.0)
    cristal = Part.makeCone(140, 2, 340, _vec(0, 0, 420))
    cristal2 = _rotar_shape(Part.makeCone(140, 2, 260, _vec(0, 0, 420)), (0, 0, 420), (1, 0, 0), 180.0)
    ens.agregar("MonturaReliquia", _fusiones([pedestal, aro1, aro2]), c_oro, metallic=0.92, roughness=0.2)
    ens.agregar("CristalReliquia", _fusiones([cristal, cristal2]), "#4be8ff", metallic=0.2, roughness=0.12, emissive=(0.2, 0.8, 0.95))
    return ens


def _construir_arma_principal(pal: dict, genero: str) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("ArmaCAD")
    # Orientación longitudinal sobre eje Y (+Y apunta al frente en coordenadas glTF después de -Z/+Y)
    cuerpo = _chamfer_seguro(_box_centrado(62, 380, 96, 0, 40, 120), 6)
    guardamano = _chamfer_seguro(_box_centrado(54, 290, 74, 0, 360, 134), 5)
    canon = Part.makeCylinder(13, 360, _vec(0, 380, 172), _vec(0, 1, 0))
    freno = Part.makeCylinder(20, 62, _vec(0, 725, 172), _vec(0, 1, 0))
    culata = _chamfer_seguro(_box_centrado(48, 250, 118, 0, -245, 95), 7)
    emp = _rotar_shape(_box_centrado(42, 62, 138, 0, -55, 0), (0, -55, 115), (1, 0, 0), -18.0)
    carg = _rotar_shape(_box_centrado(38, 86, 215, 0, 125, -40), (0, 125, 110), (1, 0, 0), 14.0)
    mira_base = _box_centrado(46, 98, 42, 0, 45, 216)
    lente = Part.makeCylinder(18, 52, _vec(0, 20, 245), _vec(0, 1, 0))

    ens.agregar("CajonArma", _fusiones([cuerpo, guardamano, culata, emp]), "#262b33", metallic=0.82, roughness=0.34)
    ens.agregar("CanonYCargador", _fusiones([canon, freno, carg]), "#16191f", metallic=0.92, roughness=0.22)
    ens.agregar("OpticaHolo", mira_base, "#353c48", metallic=0.75, roughness=0.3)
    ens.agregar("LenteHolo", lente, "#35e6ff", metallic=0.15, roughness=0.1, emissive=(0.15, 0.72, 0.9))
    return ens


def _construir_vehiculo(pal: dict) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("VehiculoCaballoCAD")
    c_chasis = "#365f82"
    c_neon = "#4ce5ff"

    # Chasis estilo montura mecánica / moto espectral CAD (Z-up, mirando hacia +Y)
    lomo = _fillet_seguro(_box_centrado(540, 1680, 480, 0, 0, 880), 45)
    pecho = _chamfer_seguro(_box_centrado(500, 440, 560, 0, 760, 920), 40)
    cuello = _rotar_shape(_box_centrado(240, 320, 620, 0, 880, 1250), (0, 880, 1250), (1, 0, 0), -26.0)
    cabeza = _chamfer_seguro(_box_centrado(230, 470, 240, 0, 1080, 1640), 28)
    ens.agregar("ChasisMontura", _fusiones([lomo, pecho, cuello, cabeza]), c_chasis, metallic=0.22, roughness=0.38)

    silla = _fillet_seguro(_box_centrado(420, 520, 110, 0, -80, 1330), 22)
    ens.agregar("SillaMontura", silla, "#8a6234", metallic=0.18, roughness=0.52)

    # 4 patas robóticas CAD + cascos/propulsores luminosos
    patas = []
    cascos = []
    for px in (-200.0, 200.0):
        for py in (-620.0, 620.0):
            patas.append(Part.makeCylinder(72, 900, _vec(px, py, 60)))
            cascos.append(Part.makeCylinder(98, 120, _vec(px, py, 0)))
    ens.agregar("Extremidades", _fusiones(patas), "#4a6c8a", metallic=0.25, roughness=0.40)

    crin = _box_centrado(75, 420, 240, 0, 820, 1520)
    visor_c = _box_centrado(250, 90, 65, 0, 1260, 1710)
    ens.agregar("EnergiaEspectral", _fusiones(cascos + [crin, visor_c]), c_neon, metallic=0.15, roughness=0.28, emissive=(0.2, 0.82, 0.98))
    return ens


def _construir_caja_botin(pal: dict) -> EnsamblajeCAD:
    ens = EnsamblajeCAD("CajaBotinCAD")
    cuerpo = _chamfer_seguro(_box_centrado(980, 680, 540, 0, 0, 0), 22)
    tapa = _chamfer_seguro(_box_centrado(1040, 740, 115, 0, 0, 520), 18)
    ens.agregar("CajaMilitar", _fusiones([cuerpo, tapa]), "#47694b", metallic=0.18, roughness=0.48)

    broche1 = _box_centrado(110, 65, 165, -260, 355, 430)
    broche2 = _box_centrado(110, 65, 165, 260, 355, 430)
    banda = _box_centrado(960, 85, 65, 0, 345, 290)
    ens.agregar("HerrajesDorados", _fusiones([broche1, broche2, banda]), "#e2b245", metallic=0.92, roughness=0.24, emissive=(0.25, 0.18, 0.04))
    return ens


def generar_assets_juego_freecad(gdd: dict, dir_salida: Path, solo_assets: set[str] | None = None) -> dict:
    genero = str(gdd.get("genero") or "battle_royale").lower()
    pal = gdd.get("paleta") or {}

    constructores = {
        "protagonista": lambda: _construir_protagonista(pal, genero),
        "enemigo": lambda: _construir_enemigo(pal, genero),
        "monumento": lambda: _construir_monumento(pal, genero),
        "npc": lambda: _construir_npc(pal, genero),
        "arma_reliquia": lambda: _construir_reliquia(pal),
    }
    if genero == "battle_royale":
        constructores["arma_principal"] = lambda: _construir_arma_principal(pal, genero)
        constructores["vehiculo"] = lambda: _construir_vehiculo(pal)
        constructores["caja_botin"] = lambda: _construir_caja_botin(pal)

    modelos = {}
    for asset_id, builder in constructores.items():
        if solo_assets is not None and asset_id not in solo_assets:
            continue
        ens = builder()
        modelos[asset_id] = ens.exportar(dir_salida, asset_id)

    return {"ok": True, "motor": "freecad_1.1.4", "modelos": modelos}


def _resolver_args(argv: list[str]) -> tuple[Path, Path, set[str] | None]:
    env_gdd = os.environ.get("MATICK_FC_GDD", "").strip()
    env_out = os.environ.get("MATICK_FC_OUT", "").strip()
    env_assets = os.environ.get("MATICK_FC_ASSETS", "").strip()
    if env_gdd and env_out:
        solo_env = {x.strip() for x in env_assets.split(",") if x.strip()} or None
        return Path(env_gdd), Path(env_out), solo_env

    limpios = [a for a in argv[1:] if not str(a).lower().endswith("juego_freecad_worker.py") and a != "--"]
    json_path = None
    out_dir = None
    solo = None
    for a in limpios:
        p = Path(a)
        if json_path is None and (a.lower().endswith((".json", ".fcmanifest")) or p.is_file()):
            json_path = p
        elif out_dir is None:
            out_dir = p
        elif solo is None:
            solo = {x.strip() for x in a.split(",") if x.strip()}
    if json_path is None or out_dir is None:
        raise ValueError(f"Uso: juego_freecad_worker.py <gdd.fcmanifest> <dir_salida> [assets_csv]. Recibido: {argv}")
    return json_path, out_dir, solo


def main() -> int:
    try:
        json_path, out_dir, solo = _resolver_args(sys.argv)
        gdd = json.loads(json_path.read_text(encoding="utf-8"))
        res = generar_assets_juego_freecad(gdd, out_dir, solo_assets=solo)
        print("FREECAD_RESULTADO_JSON=" + json.dumps(res, ensure_ascii=False))
        return 0
    except Exception as exc:
        print("FREECAD_RESULTADO_JSON=" + json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__" or os.environ.get("MATICK_FC_GDD"):
    _rc = main()
    if __name__ == "__main__":
        raise SystemExit(_rc)
    if _rc != 0:
        raise RuntimeError(f"juego_freecad_worker finalizó con código {_rc}")
