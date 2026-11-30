"""Worker headless de FreeCAD 1.1.4 para scripts paramétricos validados por AST (`MatickFreeCADKit`).

Ejecutado por `FreeCADCmd.exe` con variables de entorno:
  - MATICK_FC_SCRIPT       : ruta al `script_freecad.py`
  - MATICK_FC_FCSTD        : ruta de salida `.FCStd`
  - MATICK_FC_STEP         : ruta de salida `.step`
  - MATICK_FC_STL          : ruta de salida `.stl` unificado (mm)
  - MATICK_FC_MANIFIESTO   : ruta JSON de piezas individuales (`.stl` por pieza + color/material) para render HD/GLB
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FreeCAD as App
import Mesh
import MeshPart
import Part

import matick_freecad_kit


def _slug_pieza(txt: str, idx: int) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(txt or "")).strip("_")[:40]
    return f"{idx:02d}_{s or 'pieza'}"


def main() -> None:
    t0 = time.time()
    ruta_script = Path(os.environ["MATICK_FC_SCRIPT"]).resolve()
    ruta_fcstd = Path(os.environ["MATICK_FC_FCSTD"]).resolve()
    ruta_step = Path(os.environ["MATICK_FC_STEP"]).resolve()
    ruta_stl = Path(os.environ["MATICK_FC_STL"]).resolve()
    ruta_manif = Path(os.environ["MATICK_FC_MANIFIESTO"]).resolve()

    for p in (ruta_script, ruta_fcstd, ruta_step, ruta_stl, ruta_manif):
        if not p.is_relative_to(ROOT):
            raise ValueError("Todos los archivos de FreeCAD deben permanecer dentro de Matick.")

    codigo = ruta_script.read_text(encoding="utf-8")
    matick_freecad_kit.validar_script_freecad(codigo)

    doc = App.newDocument("MatickCAD")
    cad = matick_freecad_kit.MatickFreeCADKit(doc)
    ns = {
        "__builtins__": matick_freecad_kit.builtins_seguros(),
        "FreeCAD": App,
        "App": App,
        "Part": Part,
        "math": math,
        "random": random,
        "cad": cad,
        "kit": cad,
    }
    exec(compile(codigo, str(ruta_script), "exec"), ns, ns)  # noqa: S102 - validado por AST estricto
    fn = ns.get("construir") or ns.get("build")
    if callable(fn):
        fn(cad)

    activas = cad.activas()
    if not activas:
        raise ValueError("El script CAD de FreeCAD no generó ninguna pieza sólida válida.")

    carpeta_piezas = ruta_manif.parent / "_piezas_cad"
    carpeta_piezas.mkdir(parents=True, exist_ok=True)

    objetos_doc = []
    manifiesto_piezas = []
    formas_validas = []
    total_solidos = 0
    total_caras = 0
    volumen_mm3 = 0.0
    todas_validas = True

    for idx, pz in enumerate(activas, 1):
        sh = pz.shape
        if sh is None or sh.isNull():
            continue
        obj = doc.addObject("Part::Feature", f"Pieza_{idx:02d}")
        obj.Label = pz.nombre
        obj.Shape = sh
        objetos_doc.append(obj)
        formas_validas.append(sh)

        n_sol = len(getattr(sh, "Solids", []) or [])
        n_car = len(getattr(sh, "Faces", []) or [])
        total_solidos += n_sol
        total_caras += n_car
        try:
            if not sh.isValid():
                todas_validas = False
        except Exception:  # noqa: BLE001
            pass
        try:
            volumen_mm3 += max(0.0, float(sh.Volume))
        except Exception:  # noqa: BLE001
            pass

        stl_rel = f"_piezas_cad/{_slug_pieza(pz.nombre, idx)}.stl"
        stl_pz = ruta_manif.parent / stl_rel
        malla_pz = MeshPart.meshFromShape(Shape=sh, LinearDeflection=0.25, AngularDeflection=0.35, Relative=False)
        malla_pz.write(str(stl_pz))
        manifiesto_piezas.append({
            "nombre": pz.nombre,
            "stl": stl_rel,
            "color": pz.color,
            "material": pz.material,
            "solidos": n_sol,
            "caras": n_car,
        })

    if not objetos_doc:
        raise ValueError("No se pudo registrar ningún sólido BRep en el documento FreeCAD.")

    doc.recompute()
    ruta_fcstd.parent.mkdir(parents=True, exist_ok=True)
    doc.saveAs(str(ruta_fcstd))
    Part.export(objetos_doc, str(ruta_step))

    compuesto = Part.makeCompound(formas_validas)
    bb = compuesto.BoundBox
    diag_mm = max(1.0, math.sqrt(float(bb.XLength) ** 2 + float(bb.YLength) ** 2 + float(bb.ZLength) ** 2))
    obj_pol = max(0, min(2_000_000, int(os.environ.get("MATICK_FC_OBJETIVO_POLIGONOS") or 0)))
    if obj_pol >= 900_000:
        lin_def, ang_def = max(0.012, min(0.08, diag_mm / 2200.0)), 0.06
    elif obj_pol >= 250_000:
        lin_def, ang_def = max(0.03, min(0.14, diag_mm / 1200.0)), 0.12
    else:
        lin_def, ang_def = 0.20, 0.30

    # Si se pidió ultra-detalle, re-teselar también piezas individuales con mayor precisión sin pasarse de 2M
    malla_total = MeshPart.meshFromShape(Shape=compuesto, LinearDeflection=lin_def, AngularDeflection=ang_def, Relative=False)
    for _aj in range(3):
        if int(getattr(malla_total, "CountFacets", 0)) <= 2_000_000:
            break
        lin_def *= 1.45
        ang_def = min(0.35, ang_def * 1.35)
        malla_total = MeshPart.meshFromShape(Shape=compuesto, LinearDeflection=lin_def, AngularDeflection=ang_def, Relative=False)
    if obj_pol >= 250_000:
        lin_pz = max(lin_def * 1.15, 0.02)
        ang_pz = max(ang_def * 1.15, 0.08)
        for item_m, sh_m in zip(manifiesto_piezas, formas_validas):
            try:
                m_pz = MeshPart.meshFromShape(Shape=sh_m, LinearDeflection=lin_pz, AngularDeflection=ang_pz, Relative=False)
                m_pz.write(str(ruta_manif.parent / item_m["stl"]))
            except Exception:  # noqa: BLE001
                pass
    malla_total.write(str(ruta_stl))
    poligonos_stl = int(getattr(malla_total, "CountFacets", 0))

    titulo = str(ns.get("TITULO") or "Diseño CAD Matick").strip()[:80]
    manifiesto = {
        "titulo": titulo,
        "piezas": manifiesto_piezas,
    }
    ruta_manif.write_text(json.dumps(manifiesto, ensure_ascii=False, indent=2), encoding="utf-8")
    App.closeDocument(doc.Name)

    if not ruta_fcstd.is_file() or not ruta_step.is_file() or not ruta_stl.is_file():
        raise RuntimeError("FreeCAD no terminó de escribir FCStd, STEP y STL.")

    resultado = {
        "ok": True,
        "titulo": titulo,
        "piezas": len(objetos_doc),
        "solidos": total_solidos,
        "caras_brep": total_caras,
        "poligonos": poligonos_stl,
        "all_shapes_valid": todas_validas,
        "volumen_cm3": round(volumen_mm3 / 1000.0, 3),
        "bbox_mm": {
            "x": round(float(bb.XLength), 2),
            "y": round(float(bb.YLength), 2),
            "z": round(float(bb.ZLength), 2),
        },
        "dimensiones_m": [
            round(float(bb.XLength) / 1000.0, 4),
            round(float(bb.YLength) / 1000.0, 4),
            round(float(bb.ZLength) / 1000.0, 4),
        ],
        "fcstd": ruta_fcstd.name,
        "step": ruta_step.name,
        "stl": ruta_stl.name,
        "avisos": cad.avisos[:12],
        "freecad_version": ".".join(str(x) for x in App.Version()[:3]),
        "segundos_cad": round(time.time() - t0, 2),
    }
    print("MATICK_FREECAD_RESULTADO " + json.dumps(resultado, ensure_ascii=True))


if __name__ == "__main__" or os.environ.get("MATICK_FC_SCRIPT"):
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        print("MATICK_FREECAD_RESULTADO " + json.dumps({
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:400]}",
            "traceback": tb[-1200:],
        }, ensure_ascii=True))
        sys.exit(1)
