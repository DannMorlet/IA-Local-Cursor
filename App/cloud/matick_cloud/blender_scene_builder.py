"""Construye escenas Blender desde una descripción JSON validada por Matick."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector


ROOT = Path(__file__).resolve().parents[3]
ALLOWED_PRIMITIVES = {
    "cube": bpy.ops.mesh.primitive_cube_add,
    "sphere": bpy.ops.mesh.primitive_uv_sphere_add,
    "ico_sphere": bpy.ops.mesh.primitive_ico_sphere_add,
    "cylinder": bpy.ops.mesh.primitive_cylinder_add,
    "cone": bpy.ops.mesh.primitive_cone_add,
    "plane": bpy.ops.mesh.primitive_plane_add,
    "torus": bpy.ops.mesh.primitive_torus_add,
    "monkey": bpy.ops.mesh.primitive_monkey_add,
}


def args_after_separator() -> tuple[Path, Path]:
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) != 2:
        raise ValueError("Se requieren los archivos de escena y salida.")
    source, output = (Path(item).resolve() for item in args)
    if not source.is_relative_to(ROOT) or not output.is_relative_to(ROOT):
        raise ValueError("La escena y el archivo Blender deben permanecer dentro de Matick.")
    return source, output


def material_from_hex(name: str, color: str):
    material = bpy.data.materials.new(name=name[:60])
    material.diffuse_color = tuple(int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)) + (1.0,)
    material.use_nodes = True
    principled = material.node_tree.nodes.get("Principled BSDF")
    if principled:
        principled.inputs["Base Color"].default_value = material.diffuse_color
        principled.inputs["Roughness"].default_value = 0.48
    return material


def build(source: Path, output: Path) -> None:
    spec = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or not isinstance(spec.get("objects"), list) or not spec["objects"]:
        raise ValueError("La descripción necesita al menos un objeto.")
    if len(spec["objects"]) > 64:
        raise ValueError("La escena supera el límite de 64 objetos.")

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 800
    scene.render.resolution_y = 600
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.resolution_percentage = 70
    scene.render.filepath = str(output.with_name("vista-previa.png"))
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    scene.world.color = (0.045, 0.055, 0.075)

    for index, item in enumerate(spec["objects"]):
        primitive = item["primitive"]
        ALLOWED_PRIMITIVES[primitive](location=tuple(item["location"]))
        obj = bpy.context.object
        obj.name = item["name"][:60] or f"Pieza {index + 1}"
        obj.scale = tuple(item["scale"])
        obj.rotation_euler = tuple(item["rotation"])
        obj.data.materials.append(material_from_hex(obj.name + " · material", item["color"]))
        for polygon in getattr(obj.data, "polygons", []):
            if primitive in {"sphere", "ico_sphere", "cylinder", "cone", "torus"}:
                polygon.use_smooth = True

    bpy.ops.object.camera_add(location=(8.5, -11.5, 8.0))
    camera = bpy.context.object
    camera.name = "Cámara · vista general"
    camera.rotation_euler = (Vector((0, 0, 0)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = 52
    scene.camera = camera

    bpy.ops.object.light_add(type="AREA", location=(1.5, -4.5, 8.0))
    light = bpy.context.object
    light.name = "Luz principal"
    light.data.energy = 1600
    light.data.shape = "DISK"
    light.data.size = 7

    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(output))
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    build(*args_after_separator())
