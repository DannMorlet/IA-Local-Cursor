from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

RAIZ_MATICK = Path(__file__).resolve().parents[3]


def matick_code_exe() -> Path | None:
    """Devuelve la ruta del ejecutable nativo Matick Code.exe si existe."""
    candidatos = [
        RAIZ_MATICK / "Matick Code.exe",
        RAIZ_MATICK / "App" / "matick_code_cli" / "dist" / "Matick Code.exe",
    ]
    for ruta in candidatos:
        if ruta.is_file():
            return ruta
    return None


def _leer_ajustes_cli() -> dict[str, str]:
    """Sincroniza tema, estilo de salida y modo de permisos de Matick Studio LM hacia Matick Code.exe."""
    extra: dict[str, str] = {}
    datos = RAIZ_MATICK / "datos"
    try:
        mc_cfg = json.loads((datos / "configuracion" / "matick-code.json").read_text(encoding="utf-8"))
        if isinstance(mc_cfg, dict):
            tema = str(mc_cfg.get("tema_codigo") or "").strip().lower()
            if tema in ("oscuro", "claro", "matick"):
                extra["MATICK_TEMA"] = "matick" if tema == "oscuro" else tema
            estilo = str(mc_cfg.get("estilo_salida") or "").strip().lower()
            if estilo in ("predeterminado", "explicativo", "breve", "aprendizaje"):
                extra["MATICK_ESTILO_SALIDA"] = estilo
    except (OSError, ValueError):
        pass
    try:
        seg = json.loads((datos / "security.json").read_text(encoding="utf-8"))
        if isinstance(seg, dict):
            mapa = {"ask": "manual", "smart": "aprobar", "automatic": "automatico", "full": "omitir"}
            modo = mapa.get(str(seg.get("approval_mode") or "").strip().lower())
            if modo:
                extra["MATICK_MODO"] = modo
    except (OSError, ValueError):
        pass
    return extra


def choose_project_directory() -> str:
    if os.name != "nt":
        raise RuntimeError("El selector de carpetas requiere Windows.")

    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("No se encontró Windows PowerShell para abrir el selector de carpetas.")

    script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$dialog.Description = 'Selecciona la carpeta del proyecto para Matick Code'; "
        "$dialog.ShowNewFolderButton = $false; "
        "$dialog.SelectedPath = [Environment]::GetFolderPath('MyDocuments'); "
        "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
        "{ [Console]::Out.WriteLine($dialog.SelectedPath) }"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    result = subprocess.run(
        [powershell, "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=creationflags,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "PowerShell terminó con error").strip()
        raise RuntimeError(detail[:300])
    selected = (result.stdout or "").strip()
    if not selected:
        return ""
    target = Path(selected).expanduser().resolve(strict=True)
    if not target.is_dir():
        raise RuntimeError("La carpeta seleccionada ya no está disponible.")
    return str(target)


def matick_code_env(api_base: str, api_key: str, model: str = "") -> dict[str, str]:
    """Variables que necesita el CLI de Matick Code (consola integrada o ventana aparte)."""
    token = str(api_key or "").strip()
    if len(token) < 16:
        raise RuntimeError("La sesión local no entregó un token válido para Matick Code.")
    package_root = Path(__file__).resolve().parent.parent / "matick_code"
    exe = matick_code_exe()
    if exe is None and not (package_root / "cli.py").is_file():
        raise FileNotFoundError("Faltan tanto Matick Code.exe como los archivos del agente Matick Code.")
    env: dict[str, str] = {
        "MATICK_ROOT": str(RAIZ_MATICK),
        "MATICK_API_BASE": str(api_base).rstrip("/"),
        "MATICK_API_KEY": token,
        "MATICK_MODEL": str(model or "").strip(),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    env.update(_leer_ajustes_cli())
    user_home = os.environ.get("USERPROFILE") or os.environ.get("HOME")
    if user_home:
        env["MATICK_CODE_HOME"] = str(Path(user_home) / ".matick-code")
    else:
        env["MATICK_CODE_HOME"] = str(RAIZ_MATICK / "datos" / "matick_code")
    existing = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(package_root.parent) + (os.pathsep + existing if existing else "")
    return env


def launch_terminal(
    directory: str,
    api_base: str,
    api_key: str,
    model: str = "",
) -> dict[str, Any]:
    if os.name != "nt":
        raise RuntimeError("La terminal integrada de Matick Code requiere Windows.")

    target = Path(directory).expanduser().resolve(strict=True)
    if not target.is_dir():
        raise ValueError("Selecciona una carpeta de proyecto existente.")

    env = os.environ.copy()
    env.update(matick_code_env(api_base, api_key, model))

    exe = matick_code_exe()
    argv = [str(exe)] if exe is not None else [sys.executable, "-X", "utf8", "-m", "matick_code"]
    creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
    process = subprocess.Popen(
        argv,
        cwd=str(target),
        env=env,
        creationflags=creationflags,
    )
    return {
        "pid": int(process.pid),
        "directory": str(target),
        "model": str(model or "").strip(),
        "binario": str(exe) if exe is not None else "python -m matick_code",
        "version": "2.0.0",
    }
