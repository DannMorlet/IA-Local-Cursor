"""Accesos locales a aplicaciones portátiles de diseño."""
import os
from pathlib import Path
import subprocess

HERRAMIENTAS = {
    "blender": ("Blender", "blender-5.3.0-windows-x64/blender.exe", "5.3.0"),
    "freecad": ("FreeCAD", "FreeCAD_1.1.4-Windows-x86_64-py311/bin/FreeCAD.exe", "1.1.4"),
    "hunyuan3d": ("Motor Neural 3D (Hunyuan3D-2mini)", "hunyuan3d-venv/Scripts/python.exe", "2mini-turbo"),
}


def _entorno_limpio() -> dict[str, str]:
    """Quita variables Python del servidor Matick para no interferir con Blender/FreeCAD."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}


def estado(raiz: Path):
    base = raiz / "tools" / "diseno-3d"
    return [{"id": key, "nombre": name, "version": version, "instalado": (base / relative).is_file()}
            for key, (name, relative, version) in HERRAMIENTAS.items()]


def abrir(raiz: Path, herramienta: str):
    clave = str(herramienta or "").strip().lower() if isinstance(herramienta, str) else ""
    if not clave or clave not in HERRAMIENTAS:
        raise ValueError("Herramienta de diseño desconocida.")
    name, relative, _version = HERRAMIENTAS[clave]
    exe = raiz / "tools" / "diseno-3d" / relative
    if not exe.is_file():
        raise FileNotFoundError(name + " todavía no está disponible en la carpeta de Matick.")
    subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        env=_entorno_limpio(),
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        close_fds=True,
    )
    return {"estado": "iniciado", "aviso": "Abriendo " + name + " en su propia ventana."}
