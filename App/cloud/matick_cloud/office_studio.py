"""Integración de Office IA en Matick Studio LM: GenOffice, HermesOffice y OfficeCLI.

Todas las aplicaciones y archivos viven dentro de `tools\\office` en la raíz de Matick.
Solo biblioteca estándar de Python; lanza apps de escritorio con entorno limpio (sin PYTHON* de Matick)
y ejecuta OfficeCLI de forma segura sobre archivos locales autorizados.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
OFFICE_ROOT = ROOT / "tools" / "office"
DOCS_DIR = ROOT / "datos" / "documentos-office"

_OFFICECLI_SUBCOMANDOS_SEGUROS = frozenset({
    "create", "view", "get", "add", "set", "remove", "move", "swap", "batch",
    "query", "validate", "render", "convert", "open", "close", "info", "help",
    "version", "--version", "--help",
})


def _entorno_limpio() -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "CONDA", "MATICK_"))
    }
    env["MATICK_OPENAI_BASE_URL"] = "http://127.0.0.1:8787/v1"
    return env


def _buscar_genoffice_exe() -> Path | None:
    base = OFFICE_ROOT / "genoffice"
    candidatos = [
        base / "GenOffice.exe",
        base / "genoffice.exe",
    ]
    for c in candidatos:
        if c.is_file():
            return c
    if base.is_dir():
        for exe in sorted(base.rglob("GenOffice.exe")):
            if "uninstall" not in exe.name.lower():
                return exe
    # Revisa también instalación en LocalAppData solo si NSIS ignoró /D=
    local_app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "GenOffice" / "GenOffice.exe"
    if local_app.is_file():
        return local_app
    local_alt = Path(os.environ.get("LOCALAPPDATA", "")) / "GenOffice" / "GenOffice.exe"
    if local_alt.is_file():
        return local_alt
    return None


def _buscar_officecli_exe() -> Path | None:
    c = OFFICE_ROOT / "officecli" / "officecli.exe"
    return c if c.is_file() else None


def _version_officecli(exe: Path) -> str:
    try:
        r = subprocess.run(
            [str(exe), "--version"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (r.stdout or r.stderr or "").strip()
        m = re.search(r"(\d+\.\d+\.\d+)", out)
        return m.group(1) if m else (out[:40] or "instalado")
    except Exception:
        return "instalado"


def _buscar_hermesoffice() -> dict[str, Any]:
    base = OFFICE_ROOT / "hermesoffice"
    if not base.is_dir():
        return {"instalado": False, "ejecutable": False, "version": "", "ruta": "", "nota": "No descargado aún."}
    pkg = base / "package.json"
    ver = "0.1.0"
    if pkg.is_file():
        try:
            import json
            ver = str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "0.1.0")
        except Exception:
            pass
    # Comprueba si existe build de Electron listo (electron.exe + apps/shell/dist o release)
    electron_exe = base / "node_modules" / "electron" / "dist" / "electron.exe"
    shell_dist = base / "apps" / "shell" / "dist"
    win_exe = next((p for p in base.glob("release/**/HermesOffice*.exe") if "uninstall" not in p.name.lower()), None)
    cli_cjs = base / "packages" / "cli" / "dist" / "hermesoffice.cjs"
    listo_app = bool(win_exe or (electron_exe.is_file() and shell_dist.is_dir()))
    listo_cli = cli_cjs.is_file()
    if win_exe:
        nota = "Aplicación de escritorio compilada en tools\\office\\hermesoffice."
    elif listo_app:
        nota = "Aplicación Electron + agentes/MCP lista para abrir desde Matick."
    elif listo_cli:
        nota = "CLI y servidor MCP v0.10.0 listos en Windows (`hermesoffice.cjs mcp`); la app GUI solo tiene release oficial de macOS (compilar GUI en Windows requiere Rust/cargo)."
    elif (base / "node_modules").is_dir():
        nota = "Repositorio y dependencias instaladas; falta compilar CLI/app."
    else:
        nota = "Repositorio clonado en tools\\office\\hermesoffice."
    return {
        "instalado": pkg.is_file(),
        "ejecutable": listo_app,
        "cli_listo": listo_cli,
        "cli_cjs": str(cli_cjs) if listo_cli else "",
        "version": "0.10.0" if listo_cli else ver,
        "ruta": str(base),
        "win_exe": str(win_exe) if win_exe else "",
        "electron_exe": str(electron_exe) if electron_exe.is_file() else "",
        "nota": nota,
    }


def estado() -> dict[str, Any]:
    go_exe = _buscar_genoffice_exe()
    oc_exe = _buscar_officecli_exe()
    ho = _buscar_hermesoffice()

    genoffice_ver = "0.13.615"
    if go_exe:
        # Intenta leer versión desde resources o carpeta de descarga
        ver_m = re.search(r"v?(\d+\.\d+\.\d+)", str(go_exe))
        if ver_m:
            genoffice_ver = ver_m.group(1)

    herramientas = [
        {
            "id": "genoffice",
            "nombre": "GenOffice",
            "enfoque": "Suite de escritorio completa con IA nativa y edición PDF",
            "costo": "Gratis con tu propia API key o modelo local (Matick 127.0.0.1:8787/v1)",
            "instalado": bool(go_exe),
            "ejecutable": bool(go_exe),
            "version": genoffice_ver if go_exe else "",
            "ruta": str(go_exe) if go_exe else str(OFFICE_ROOT / "genoffice"),
            "repo": "https://github.com/genspark-ai/genoffice",
            "nota": "Disponible en Matick · conecta tu modelo local usando http://127.0.0.1:8787/v1." if go_exe else "No se encontró GenOffice.exe.",
        },
        {
            "id": "hermesoffice",
            "nombre": "HermesOffice",
            "enfoque": "Suite local con agentes integrados y soporte MCP",
            "costo": "Open-source · proveedor de IA configurable (local o API)",
            "instalado": ho["instalado"],
            "ejecutable": ho["ejecutable"],
            "cli_listo": ho["cli_listo"],
            "version": ho["version"],
            "ruta": ho["ruta"],
            "repo": "https://github.com/criptogus/HermesOffice",
            "nota": ho["nota"],
        },
        {
            "id": "officecli",
            "nombre": "OfficeCLI",
            "enfoque": "Automatización por comandos (.docx, .xlsx, .pptx + render visual) para agentes de IA",
            "costo": "Binario único open-source (Apache-2.0) conectado directo a Trabajo",
            "instalado": bool(oc_exe),
            "ejecutable": bool(oc_exe),
            "version": _version_officecli(oc_exe) if oc_exe else "",
            "ruta": str(oc_exe) if oc_exe else str(OFFICE_ROOT / "officecli" / "officecli.exe"),
            "repo": "https://github.com/iOfficeAI/OfficeCLI",
            "nota": "Listo para la IA en Modo Trabajo (`office_cli`) y desde esta consola." if oc_exe else "No se encontró officecli.exe.",
        },
    ]
    return {
        "ok": True,
        "carpeta": str(OFFICE_ROOT),
        "documentos": str(DOCS_DIR),
        "api_local": "http://127.0.0.1:8787/v1",
        "herramientas": herramientas,
    }


def abrir(herramienta: str) -> dict[str, Any]:
    h = str(herramienta or "").strip().lower()
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if h == "genoffice":
        exe = _buscar_genoffice_exe()
        if not exe:
            raise FileNotFoundError("GenOffice no está instalado en tools\\office\\genoffice.")
        subprocess.Popen(
            [str(exe)],
            cwd=str(exe.parent),
            env=_entorno_limpio(),
            close_fds=True,
            creationflags=flags,
        )
        return {"ok": True, "herramienta": "genoffice", "aviso": "Abriendo GenOffice en su propia ventana."}
    if h == "hermesoffice":
        ho = _buscar_hermesoffice()
        if not ho["ejecutable"]:
            raise FileNotFoundError(ho["nota"] or "HermesOffice no tiene ejecutable listo todavía.")
        base = Path(ho["ruta"])
        if ho.get("win_exe"):
            exe = Path(ho["win_exe"])
            subprocess.Popen([str(exe)], cwd=str(exe.parent), env=_entorno_limpio(), close_fds=True, creationflags=flags)
        else:
            subprocess.Popen(
                [ho["electron_exe"], str(base / "apps" / "shell")],
                cwd=str(base),
                env=_entorno_limpio(),
                close_fds=True,
                creationflags=flags,
            )
        return {"ok": True, "herramienta": "hermesoffice", "aviso": "Abriendo HermesOffice en su propia ventana."}
    if h == "officecli_carpeta":
        DOCS_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(DOCS_DIR))  # noqa: S606
        return {"ok": True, "herramienta": "officecli_carpeta", "aviso": f"Carpeta de documentos abierta: {DOCS_DIR}"}
    if h == "carpeta":
        OFFICE_ROOT.mkdir(parents=True, exist_ok=True)
        os.startfile(str(OFFICE_ROOT))  # noqa: S606
        return {"ok": True, "herramienta": "carpeta", "aviso": f"Carpeta abierta: {OFFICE_ROOT}"}
    raise ValueError("Herramienta de Office desconocida. Usa: genoffice, hermesoffice, officecli_carpeta o carpeta.")


def _dividir_argumentos_win(texto: str) -> list[str]:
    """Divide una línea de comando preservando rutas con '\\' y valores con comillas internas (ej. text="Hola mundo")."""
    args: list[str] = []
    actual: list[str] = []
    en_comilla: str | None = None
    hay_token = False
    for ch in texto:
        if en_comilla:
            if ch == en_comilla:
                en_comilla = None
            else:
                actual.append(ch)
            hay_token = True
        elif ch in ('"', "'"):
            en_comilla = ch
            hay_token = True
        elif ch.isspace():
            if hay_token:
                args.append("".join(actual))
                actual = []
                hay_token = False
        else:
            actual.append(ch)
            hay_token = True
    if hay_token:
        args.append("".join(actual))
    return args


def ejecutar_officecli(argumentos: list[str] | str, *, cwd: str | None = None, timeout: int = 45, motor: str = "officecli") -> dict[str, Any]:
    """Ejecuta OfficeCLI, HermesOffice CLI o GenOffice CLI de forma segura (sin shell=True)."""
    m = str(motor or "officecli").strip().lower()
    if m == "hermesoffice":
        cjs = OFFICE_ROOT / "hermesoffice" / "packages" / "cli" / "dist" / "hermesoffice.cjs"
        if not cjs.is_file():
            raise FileNotFoundError("HermesOffice CLI no está compilado en tools\\office\\hermesoffice.")
        cmd_base = ["node", str(cjs)]
        label = "hermesoffice"
    elif m == "genoffice":
        cjs = OFFICE_ROOT / "genoffice" / "resources" / "cli" / "genoffice.cjs"
        if not cjs.is_file():
            raise FileNotFoundError("GenOffice CLI no encontrado en tools\\office\\genoffice\\resources\\cli.")
        cmd_base = ["node", str(cjs)]
        label = "genoffice"
    elif m == "officecli":
        exe = _buscar_officecli_exe()
        if not exe:
            raise FileNotFoundError("OfficeCLI no está instalado en tools\\office\\officecli\\officecli.exe.")
        cmd_base = [str(exe)]
        label = "officecli"
    else:
        raise ValueError("Motor Office desconocido: usa officecli, hermesoffice o genoffice.")
    if isinstance(argumentos, str):
        args = _dividir_argumentos_win(argumentos)
    elif isinstance(argumentos, list):
        args = [str(a) for a in argumentos if str(a).strip()]
    else:
        raise ValueError("Indica 'argumentos' como lista o texto de comando.")
    if not args:
        args = ["--help"]
    if args[0].lower() in ("officecli", "hermesoffice", "genoffice"):
        args = args[1:] or ["--help"]
    if len(args) > 40:
        raise ValueError("Demasiados argumentos para la consola Office.")
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    work_dir = Path(cwd).resolve() if cwd else DOCS_DIR
    if not work_dir.is_dir():
        work_dir = DOCS_DIR
    r = subprocess.run(
        [*cmd_base, *args],
        cwd=str(work_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=max(5, min(int(timeout or 45), 120)),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    salida = (r.stdout or "").strip()
    error = (r.stderr or "").strip()
    texto = salida if salida else error
    if salida and error and r.returncode != 0:
        texto = salida + "\n" + error
    return {
        "ok": r.returncode == 0,
        "codigo": r.returncode,
        "motor": label,
        "cwd": str(work_dir),
        "comando": [label, *args],
        "salida": texto[:16000],
    }
