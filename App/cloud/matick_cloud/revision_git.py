"""Consultas locales de solo lectura para la revisión de un repositorio."""
from pathlib import Path
import subprocess


def consultar(data):
    raw = data.get("ruta")
    if not isinstance(raw, str) or not Path(raw).is_absolute():
        raise ValueError("Escribe la ruta completa del repositorio.")
    root = Path(raw).resolve(strict=True)
    if not (root / ".git").exists():
        raise ValueError("Selecciona la raíz de un repositorio Git.")
    actions = {"estado": ["status", "--short", "--branch"],
               "cambios": ["diff", "--no-ext-diff", "--no-textconv", "--stat"],
               "preparados": ["diff", "--cached", "--no-ext-diff", "--no-textconv", "--stat"],
               "worktrees": ["worktree", "list"], "hooks": ["rev-parse", "--git-path", "hooks"]}
    action = data.get("accion")
    if action not in actions:
        raise ValueError("Consulta desconocida.")
    run = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                          "-C", str(root), *actions[action]], capture_output=True,
                         encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode:
        raise ValueError(run.stderr.strip()[:1000])
    result = run.stdout.strip()
    if action == "hooks":
        folder = root / result
        result = "\n".join(sorted(f.name for f in folder.iterdir() if f.is_file() and not f.name.endswith(".sample"))) if folder.is_dir() else ""
    return {"texto": result[:100000]}
