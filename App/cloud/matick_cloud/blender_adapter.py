"""Adaptador limitado de modelado 3D; Blender permanece como instalación externa."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import unicodedata


PRIMITIVES = {"cube", "sphere", "ico_sphere", "cylinder", "cone", "plane", "torus", "monkey"}
_ACTION = re.compile(r"\b(haz|hazme|crea|creame|crear|modela|modelame|modelar|modelado|disena|construye|genera|generame|arma|escultura|esculpe|dibuja)\b", re.I)
_DOMAIN = re.compile(r"\b(blender|modelo\s+3d|escena\s+3d|objeto\s+3d|personaje\s+3d)\b", re.I)


def is_blender_request(text: str) -> bool:
    if not isinstance(text, str):
        return False
    normalized = unicodedata.normalize("NFKD", text.casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    action = bool(_ACTION.search(normalized))
    domain = bool(_DOMAIN.search(normalized))
    explicit_model = bool(re.search(r"\bmodela(?:r|me)?\b", normalized))
    return explicit_model or (action and domain)


def find_blender() -> Path | None:
    """Busca Blender por PATH y claves de desinstalación; solo lee ubicaciones instaladas."""
    raiz = Path(__file__).resolve().parents[3]
    portable = raiz / "tools" / "diseno-3d" / "blender-5.3.0-windows-x64" / "blender.exe"
    if portable.is_file():
        return portable.resolve()
    for local in (raiz / "tools" / "blender", raiz / "Blender"):
        if local.is_dir():
            for exe in sorted(local.rglob("blender.exe")):
                return exe.resolve()
    candidate = shutil.which("blender.exe") or shutil.which("blender")
    if candidate and Path(candidate).is_file():
        return Path(candidate).resolve()
    paths: list[Path] = []
    if os.name == "nt":
        try:
            import winreg
            keys = (
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            )
            for hive, subkey in keys:
                try:
                    with winreg.OpenKey(hive, subkey) as root:
                        count = winreg.QueryInfoKey(root)[0]
                        for index in range(count):
                            try:
                                child_name = winreg.EnumKey(root, index)
                                with winreg.OpenKey(root, child_name) as child:
                                    display, _ = winreg.QueryValueEx(child, "DisplayName")
                                    if not isinstance(display, str) or not display.casefold().startswith("blender"):
                                        continue
                                    try:
                                        install, _ = winreg.QueryValueEx(child, "InstallLocation")
                                        if isinstance(install, str) and install:
                                            paths.append(Path(install) / "blender.exe")
                                    except OSError:
                                        pass
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(variable)
            if base:
                paths.extend((Path(base) / "Blender Foundation" / "Blender" / "blender.exe",
                              Path(base) / "Steam" / "steamapps" / "common" / "Blender" / "blender.exe"))
    for path in paths:
        try:
            if path.is_file():
                return path.resolve()
        except OSError:
            continue
    return None


def parse_scene_spec(text: str) -> dict:
    """Valida solo una lista de primitivas; nunca ejecuta código generado por el modelo."""
    if not isinstance(text, str) or len(text) > 50000:
        raise ValueError("La descripción de Blender está vacía o excede el límite.")
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("El modelo no devolvió una escena JSON válida para Blender.") from exc
    if not isinstance(value, dict) or not isinstance(value.get("objects"), list):
        raise ValueError("La escena JSON debe incluir una lista objects.")
    title = value.get("title", "Modelo Matick")
    if not isinstance(title, str):
        raise ValueError("El título de la escena debe ser texto.")
    objects = value["objects"]
    if not 1 <= len(objects) <= 64:
        raise ValueError("La escena necesita entre 1 y 64 piezas.")
    validated = []
    for index, item in enumerate(objects):
        if not isinstance(item, dict):
            raise ValueError(f"La pieza {index + 1} no es un objeto JSON.")
        primitive = item.get("primitive")
        if primitive not in PRIMITIVES:
            raise ValueError(f"Primitiva no permitida en la pieza {index + 1}.")
        name = item.get("name", f"Pieza {index + 1}")
        color = item.get("color", "#C7D8FF")
        if not isinstance(name, str) or not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            raise ValueError(f"Nombre o color inválido en la pieza {index + 1}.")
        def vector(key, default, low, high, positive=False):
            raw_vector = item.get(key, default)
            if not isinstance(raw_vector, (list, tuple)) or len(raw_vector) != 3:
                raise ValueError(f"{key} debe tener tres números.")
            output = []
            for component in raw_vector:
                if isinstance(component, bool) or not isinstance(component, (int, float)):
                    raise ValueError(f"{key} debe contener números finitos.")
                number = float(component)
                if not (low <= number <= high) or (positive and number <= 0):
                    raise ValueError(f"{key} está fuera del rango permitido.")
                output.append(number)
            return output
        validated.append({
            "name": name[:60], "primitive": primitive,
            "location": vector("location", [0, 0, index * 0.1], -20, 20),
            "scale": vector("scale", [1, 1, 1], 0.01, 20, positive=True),
            "rotation": vector("rotation", [0, 0, 0], -6.284, 6.284),
            "color": color.upper(),
        })
    clean_title = re.sub(r"[^\w -]", "", title, flags=re.UNICODE).strip()[:80] or "Modelo Matick"
    return {"title": clean_title, "objects": validated}


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")[:50] or "modelo-matick"


class BlenderModeler:
    def __init__(self, project_root: Path, executable: Path | None = None):
        self.root = project_root.resolve()
        self.executable = executable.resolve() if executable else find_blender()
        self.builder = (self.root / "App" / "cloud" / "matick_cloud" / "blender_scene_builder.py").resolve()
        if not self.builder.is_relative_to(self.root):
            raise ValueError("El constructor de escenas debe permanecer dentro de Matick.")

    @property
    def available(self) -> bool:
        return bool(self.executable and self.executable.is_file() and self.builder.is_file())

    def create(self, raw_scene: str) -> dict[str, str]:
        if not self.available:
            raise RuntimeError("No encontré Blender instalado. Matick no descarga ni copia Blender.")
        spec = parse_scene_spec(raw_scene)
        base = (self.root / "Descargas +" / "Modelos 3D" / "Blender").resolve()
        if not base.is_relative_to(self.root):
            raise ValueError("Los proyectos Blender deben guardarse dentro de Matick.")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = base / f"{_slug(spec['title'])}-{stamp}"
        folder.mkdir(parents=True, exist_ok=False)
        scene_json = folder / "escena.json"
        output = folder / (_slug(spec["title"]) + ".blend")
        preview = folder / "vista-previa.png"
        scene_json.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

        temp_root = (self.root / "datos" / "temporales" / "blender").resolve()
        config_root = (self.root / "datos" / "configuracion" / "blender").resolve()
        for path in (temp_root, config_root):
            path.mkdir(parents=True, exist_ok=True)
            if not path.is_relative_to(self.root):
                raise ValueError("Los temporales de Blender deben permanecer dentro de Matick.")
        child_env = os.environ.copy()
        child_env.update({"TMP": str(temp_root), "TEMP": str(temp_root), "TMPDIR": str(temp_root),
                          "BLENDER_USER_CONFIG": str(config_root / "config"),
                          "BLENDER_USER_SCRIPTS": str(config_root / "scripts"),
                          "BLENDER_USER_DATAFILES": str(config_root / "datafiles"),
                          "BLENDER_USER_EXTENSIONS": str(config_root / "extensions")})
        command = [str(self.executable), "--background", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "--python", str(self.builder), "--",
                   str(scene_json), str(output)]
        try:
            result = subprocess.run(command, cwd=str(folder), env=child_env, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=180,
                                    check=False, shell=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Blender excedió 180 segundos al construir la escena.") from exc
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr + "\n" + result.stdout)[-1600:].strip()
            raise RuntimeError("Blender no pudo guardar la escena: " + (detail or "error sin detalle"))
        return {"title": spec["title"], "project": folder.relative_to(self.root).as_posix(),
                "blend": output.relative_to(self.root).as_posix(),
                "preview": preview.relative_to(self.root).as_posix() if preview.is_file() else "",
                "blender": str(self.executable)}
