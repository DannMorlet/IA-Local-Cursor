import difflib
import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple

IGNORE_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "build", ".next", ".cache", "target", ".idea", ".vscode"
}

SAFE_TOOLS = {"read_file", "list_dir", "search_text"}

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Ejecuta un comando en la terminal (PowerShell en Windows, Bash en Linux/macOS) dentro del directorio de trabajo actual.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Comando a ejecutar."},
                    "timeout": {"type": "integer", "description": "Tiempo limite en segundos (por defecto 60)."}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Lee el contenido de un archivo mostrando numeros de linea.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo."},
                    "start_line": {"type": "integer", "description": "Linea inicial (1-indexada)."},
                    "end_line": {"type": "integer", "description": "Linea final."}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Crea o sobrescribe un archivo completo con el contenido especificado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo."},
                    "content": {"type": "string", "description": "Contenido completo a escribir."}
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Edita un archivo reemplazando un bloque exacto de texto (old_text) por new_text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo."},
                    "old_text": {"type": "string", "description": "Texto exacto existente a reemplazar."},
                    "new_text": {"type": "string", "description": "Nuevo texto."}
                },
                "required": ["path", "old_text", "new_text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "Lista archivos y carpetas en formato arbol ignorando carpetas temporales/dependencias.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directorio base (por defecto '.')."},
                    "max_depth": {"type": "integer", "description": "Profundidad maxima (por defecto 3)."}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "Busca texto o expresiones regulares en los archivos del proyecto.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Texto o regex a buscar."},
                    "path": {"type": "string", "description": "Carpeta donde buscar (por defecto '.')."},
                    "file_ext": {"type": "string", "description": "Filtro opcional de extension, ej: '.py' o '.ts'."}
                },
                "required": ["pattern"]
            }
        }
    }
]


def _resolve_path(cwd: Path, target: str) -> Path:
    p = Path(target)
    return p if p.is_absolute() else (cwd / p).resolve()


def generate_diff(old_text: str, new_text: str, filename: str) -> str:
    diff = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{filename}",
        tofile=f"b/{filename}",
        n=3,
    )
    return "".join(diff)


def preview_tool_action(name: str, args: Dict[str, Any], cwd: Path) -> Tuple[str, str]:
    if name == "run_shell":
        return "Ejecutar Comando", args.get("command", "")
    if name == "write_file":
        target = _resolve_path(cwd, args.get("path", ""))
        new_content = args.get("content", "")
        if target.exists():
            try:
                old_content = target.read_text(encoding="utf-8", errors="replace")
                diff = generate_diff(old_content, new_content, str(args.get("path")))
                return f"Sobrescribir {args.get('path')}", diff or "(Sin cambios)"
            except Exception:
                pass
        lines = new_content.splitlines()
        preview = "\n".join(lines[:40]) + ("\n..." if len(lines) > 40 else "")
        return f"Crear {args.get('path')}", preview
    if name == "edit_file":
        target = _resolve_path(cwd, args.get("path", ""))
        old_t = args.get("old_text", "")
        new_t = args.get("new_text", "")
        if target.exists():
            content = target.read_text(encoding="utf-8", errors="replace")
            if old_t in content:
                updated = content.replace(old_t, new_t, 1)
                diff = generate_diff(content, updated, str(args.get("path")))
                return f"Editar {args.get('path')}", diff
        return f"Editar {args.get('path')}", generate_diff(old_t, new_t, str(args.get("path")))
    return name, str(args)


def get_project_tree(cwd: Path, max_depth: int = 2, max_entries: int = 120) -> str:
    lines: List[str] = []
    count = 0

    def walk(current: Path, prefix: str, depth: int):
        nonlocal count
        if depth > max_depth or count >= max_entries:
            return
        try:
            items = sorted(current.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except PermissionError:
            return
        items = [i for i in items if i.name not in IGNORE_DIRS]
        for idx, item in enumerate(items):
            if count >= max_entries:
                lines.append(f"{prefix}... (truncado)")
                return
            is_last = idx == len(items) - 1
            connector = "└── " if is_last else "├── "
            suffix = "/" if item.is_dir() else ""
            lines.append(f"{prefix}{connector}{item.name}{suffix}")
            count += 1
            if item.is_dir():
                ext = "    " if is_last else "│   "
                walk(item, prefix + ext, depth + 1)

    lines.append(f"{cwd.name}/")
    walk(cwd, "", 1)
    return "\n".join(lines)


def execute_tool(name: str, args: Dict[str, Any], cwd: Path, shell: str) -> str:
    try:
        if name == "read_file":
            p = _resolve_path(cwd, args["path"])
            if not p.exists() or not p.is_file():
                return f"Error: El archivo '{args['path']}' no existe."
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            start = max(1, int(args.get("start_line") or 1))
            end = int(args.get("end_line") or len(lines))
            end = min(len(lines), end)
            if start > len(lines) and len(lines) > 0:
                return f"Error: start_line ({start}) excede el total de lineas ({len(lines)})."
            selected = [f"{i:4d} | {lines[i - 1]}" for i in range(start, end + 1)]
            if len(selected) > 400:
                selected = selected[:400] + [f"... (truncado, total {len(lines)} lineas)"]
            return "\n".join(selected) if selected else "(archivo vacio)"

        elif name == "write_file":
            p = _resolve_path(cwd, args["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(args["content"], encoding="utf-8")
            return f"Archivo escrito correctamente: {p}"

        elif name == "edit_file":
            p = _resolve_path(cwd, args["path"])
            if not p.exists():
                return f"Error: El archivo '{args['path']}' no existe."
            content = p.read_text(encoding="utf-8", errors="replace")
            old_t = args["old_text"]
            new_t = args["new_text"]
            occurrences = content.count(old_t)
            if occurrences == 0:
                return "Error: 'old_text' no se encontro exactamente en el archivo. Usa read_file para verificar el texto exacto."
            if occurrences > 1:
                return f"Error: 'old_text' aparece {occurrences} veces. Proporciona mas contexto para que sea unico."
            p.write_text(content.replace(old_t, new_t, 1), encoding="utf-8")
            return f"Archivo editado correctamente: {p}"

        elif name == "list_dir":
            target = _resolve_path(cwd, args.get("path", "."))
            if not target.exists():
                return f"Error: El directorio '{args.get('path')}' no existe."
            depth = int(args.get("max_depth") or 3)
            return get_project_tree(target, max_depth=depth, max_entries=200)

        elif name == "search_text":
            pattern = args["pattern"]
            target = _resolve_path(cwd, args.get("path", "."))
            ext = args.get("file_ext")
            regex = re.compile(pattern, re.IGNORECASE)
            matches: List[str] = []
            for root, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
                for f in files:
                    if ext and not f.endswith(ext):
                        continue
                    fp = Path(root) / f
                    if fp.stat().st_size > 1_000_000:
                        continue
                    try:
                        text = fp.read_text(encoding="utf-8", errors="ignore")
                    except Exception:
                        continue
                    for idx, line in enumerate(text.splitlines(), 1):
                        if regex.search(line):
                            rel = fp.relative_to(cwd) if fp.is_relative_to(cwd) else fp
                            matches.append(f"{rel}:{idx}: {line.strip()[:160]}")
                            if len(matches) >= 50:
                                matches.append("... (limite de 50 coincidencias alcanzado)")
                                return "\n".join(matches)
            return "\n".join(matches) if matches else "No se encontraron coincidencias."

        elif name == "run_shell":
            cmd = args["command"]
            timeout = int(args.get("timeout") or 60)
            is_win = platform.system().lower() == "windows"
            if is_win and ("powershell" in shell.lower() or "pwsh" in shell.lower()):
                proc_cmd = [shell, "-NoProfile", "-NonInteractive", "-Command", cmd]
            else:
                proc_cmd = [shell, "-c", cmd]
            res = subprocess.run(
                proc_cmd,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            out = res.stdout.strip()
            err = res.stderr.strip()
            parts = [f"Exit code: {res.returncode}"]
            if out:
                parts.append(f"STDOUT:\n{out[:8000]}")
            if err:
                parts.append(f"STDERR:\n{err[:4000]}")
            return "\n".join(parts)

        return f"Error: Herramienta desconocida '{name}'."
    except subprocess.TimeoutExpired:
        return f"Error: El comando excedio el tiempo limite de {args.get('timeout', 60)}s."
    except Exception as exc:
        return f"Error ejecutando {name}: {exc}"