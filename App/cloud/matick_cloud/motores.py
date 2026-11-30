"""Estado real, selección y actualización de motores de inferencia y paquetes LM Studio.

Todo motor de Matick se resuelve y se instala dentro de «Motores de Inferencia» (o, cuando
el usuario lo elige explícitamente, desde un motor compatible instalado en LM Studio).
Nunca acepta rutas arbitrarias desde HTTP ni modifica el controlador NVIDIA del sistema.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from .local_engine import llama_child_environment
from . import matick_cpp
from .zip_seguro import extraer_zip_seguro

CARPETA = "Motores de Inferencia"
RELEASES_LLAMA = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()
_KEY_LOCKS: dict[str, threading.Lock] = {}
_BG_KEYS: set[str] = set()
_DISCO_CACHE_RUTA = Path(__file__).resolve().parents[3] / "datos" / "cache" / "motores-slow-cache.json"
_DISCO_CACHE: dict[str, dict[str, Any]] | None = None
_AUTO_LOCK = threading.Lock()
_AUTO_STATE: dict[str, Any] = {
    "en_curso": False,
    "ultima_revision": "",
    "estado": "pendiente",
    "mensaje": "Esperando revisión automática.",
    "cambios": [],
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CONTROL_NOISE_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _strip_ansi(texto: str) -> str:
    limpio = _ANSI_RE.sub("", texto or "")
    limpio = limpio.replace("\r\n", "\n").replace("\r", "\n")
    limpio = _CONTROL_NOISE_RE.sub("", limpio)
    lineas = [l.rstrip() for l in limpio.splitlines() if l.strip()]
    return "\n".join(lineas).strip()


def _ejecutar(cmd: list[str], timeout: float = 20, env: dict[str, str] | None = None, cwd: Path | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)
    salida = p.stdout
    if b"\x00" in salida:   # `wsl -l -v` escribe UTF-16
        texto = salida.decode("utf-16-le", errors="replace")
    else:
        texto = salida.decode("utf-8", errors="replace")
    return p.returncode, texto


def _es_clave_persistente(clave: str) -> bool:
    return clave in ("exllamav3", "wsl", "descargado") or clave.startswith("build:")


def _mtime_de_clave(clave: str) -> int:
    if not clave.startswith("build:"):
        return 0
    try:
        p = Path(clave[6:])
        return int(p.stat().st_mtime_ns) if p.is_file() else 0
    except OSError:
        return 0


def _cargar_disco_cache_unlocked() -> dict[str, dict[str, Any]]:
    global _DISCO_CACHE
    if _DISCO_CACHE is not None:
        return _DISCO_CACHE
    loaded: dict[str, dict[str, Any]] = {}
    try:
        raw = json.loads(_DISCO_CACHE_RUTA.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, dict) and "val" in v:
                    loaded[k] = v
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    _DISCO_CACHE = loaded
    return _DISCO_CACHE


def _guardar_disco_cache(clave: str, val: Any, now_wall: float) -> None:
    if not _es_clave_persistente(clave):
        return
    mtime = _mtime_de_clave(clave)
    with _CACHE_LOCK:
        disco = _cargar_disco_cache_unlocked()
        disco[clave] = {"ts": now_wall, "mtime": mtime, "val": val}
        snap = dict(disco)
    try:
        _DISCO_CACHE_RUTA.parent.mkdir(parents=True, exist_ok=True)
        tmp = _DISCO_CACHE_RUTA.with_name(_DISCO_CACHE_RUTA.name + ".tmp")
        tmp.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, _DISCO_CACHE_RUTA)
    except OSError:
        pass


def _key_lock(clave: str) -> threading.Lock:
    with _CACHE_LOCK:
        lk = _KEY_LOCKS.get(clave)
        if lk is None:
            lk = threading.Lock()
            _KEY_LOCKS[clave] = lk
        return lk


def _cacheado(clave: str, segundos: float, calcular):
    ahora = time.time()
    with _CACHE_LOCK:
        entry = _CACHE.get(clave)
        if entry and ahora - entry[0] < segundos:
            return entry[1]
        if _es_clave_persistente(clave):
            disco = _cargar_disco_cache_unlocked()
            rec = disco.get(clave)
            if rec:
                ts_d = float(rec.get("ts") or 0.0)
                mtime_ok = int(rec.get("mtime") or 0) == _mtime_de_clave(clave)
                if mtime_ok and ahora - ts_d < 900.0:
                    val_d = rec["val"]
                    _CACHE[clave] = (ahora, val_d)
                    if ahora - ts_d > 300.0 and clave not in _BG_KEYS:
                        _BG_KEYS.add(clave)
                        def _refrescar_bg() -> None:
                            try:
                                with _key_lock(clave):
                                    nuevo = calcular()
                                now_bg = time.time()
                                with _CACHE_LOCK:
                                    _CACHE[clave] = (now_bg, nuevo)
                                _guardar_disco_cache(clave, nuevo, now_bg)
                            except Exception:  # noqa: BLE001
                                pass
                            finally:
                                with _CACHE_LOCK:
                                    _BG_KEYS.discard(clave)
                        threading.Thread(target=_refrescar_bg, name="MatickMotoresCache", daemon=True).start()
                    return val_d
    with _key_lock(clave):
        ahora2 = time.time()
        with _CACHE_LOCK:
            entry2 = _CACHE.get(clave)
            if entry2 and ahora2 - entry2[0] < segundos:
                return entry2[1]
        valor = calcular()
        with _CACHE_LOCK:
            _CACHE[clave] = (ahora2, valor)
        _guardar_disco_cache(clave, valor, ahora2)
        return valor


def _version_key(ver: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", ver or "")]
    return tuple(nums) if nums else (0,)


def _lmstudio_root() -> Path:
    return Path.home() / ".lmstudio"


def _lmstudio_cli() -> Path:
    return _lmstudio_root() / "bin" / ("lms.exe" if os.name == "nt" else "lms")


def _leer_display_data(manifest_path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(manifest_path.with_name("display-data.json").read_text("utf-8-sig"))
        idiomas = dict(raw) if isinstance(raw, list) else (raw if isinstance(raw, dict) else {})
        elegido = idiomas.get("es") or idiomas.get("en") or next(iter(idiomas.values()), {})
        return elegido if isinstance(elegido, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _build_de(exe: Path) -> str:
    if not exe.is_file():
        return ""
    env = llama_child_environment(exe)
    _, out = _ejecutar([str(exe), "--version"], 20, env=env, cwd=exe.parent)
    m = re.search(r"build (\d+)", out)
    if m and int(m.group(1)) > 1:
        return "b" + m.group(1)
    # LM Studio empaqueta llama-server con versión de paquete (p. ej. 2.73.0) y build en display-data.
    disp = _leer_display_data(exe.parent / "backend-manifest.json")
    for nota in disp.get("releaseNotes") or []:
        rn = str((nota or {}).get("releaseNotes", ""))
        mb = re.search(r"release\s+(b\d{3,6})", rn, re.IGNORECASE)
        if mb:
            return mb.group(1)
    return ("b" + m.group(1)) if m else ""


def version_instalada_llama(exe: Path) -> str:
    """Devuelve una versión solo si están los archivos CUDA y el ejecutable responde."""
    exe = Path(exe)
    if not exe.is_file() or not any(exe.parent.glob("cudart*.dll")):
        return ""
    return _build_de(exe)


def _build_upstream_de_display(disp: dict[str, Any]) -> str:
    for nota in disp.get("releaseNotes") or []:
        rn = str((nota or {}).get("releaseNotes", ""))
        m = re.search(r"release\s+(b\d{3,6})", rn, re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def describir_llama(root: Path, exe: Path | None) -> dict[str, Any]:
    """Identifica con precisión el binario llama-server actualmente activo."""
    if not exe or not exe.is_file():
        return {
            "id": "",
            "tag": "",
            "version": None,
            "origen": "",
            "titulo": "No instalado",
            "detalle": "No hay binario llama-server.exe disponible.",
            "ruta": "",
        }
    res = exe.resolve()
    manifest_path = res.parent / "backend-manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text("utf-8-sig"))
            disp = _leer_display_data(manifest_path)
            nombre = str(manifest.get("name", ""))
            ver = str(manifest.get("version", ""))
            titulo = str(disp.get("displayName") or nombre)
            upstream = _build_upstream_de_display(disp)
            version_txt = f"{ver} ({upstream})" if upstream else ver
            return {
                "id": f"lms:{nombre}@{ver}",
                "tag": f"lms-{nombre}@{ver}",
                "version": version_txt,
                "build": upstream or ver,
                "origen": "lmstudio",
                "titulo": titulo,
                "detalle": f"En ejecución desde LM Studio ({nombre}@{ver})",
                "ruta": str(res),
            }
        except (OSError, ValueError, TypeError):
            pass

    source_file = res.parent.parent / "FUENTE.txt"
    fuente_ver = ""
    if source_file.is_file():
        try:
            source_text = source_file.read_text(encoding="utf-8", errors="replace")
            line = next((l for l in source_text.splitlines() if l.lower().startswith("versión:")), "")
            fuente_ver = line.partition(":")[2].strip()
        except OSError:
            pass
    build = _cacheado("build:" + str(res), 60, lambda: _build_de(res)) or fuente_ver
    folder_name = res.parent.name
    m_cuda = re.match(r"(b\d+)-cuda([\d.]+)$", folder_name, re.IGNORECASE)
    tag = (m_cuda.group(1) if m_cuda else build) or folder_name
    cuda_ver = m_cuda.group(2) if m_cuda else ""
    try:
        rel = res.relative_to(root.resolve())
        ruta_corta = str(rel)
    except ValueError:
        ruta_corta = str(res)
    detalle = f"En ejecución desde {Path(ruta_corta).parent}"
    if cuda_ver:
        detalle += f" · CUDA {cuda_ver}"
    return {
        "id": tag,
        "tag": tag,
        "version": build or fuente_ver or folder_name,
        "build": build or tag,
        "origen": "matick",
        "titulo": f"Matick.cpp {tag}" + (f" · CUDA {cuda_ver}" if cuda_ver else ""),
        "detalle": f"Matick.cpp ({Path(ruta_corta).parent})" + (f" · CUDA {cuda_ver}" if cuda_ver else ""),
        "ruta": str(res),
    }


def identificar_llama(exe: Path | None) -> str | None:
    """Devuelve una versión legible del llama-server activo o None si no existe."""
    if not exe or not exe.is_file():
        return None
    info = describir_llama(Path(__file__).resolve().parents[3], exe)
    return str(info.get("version") or info.get("tag") or "").strip() or None


def _wsl() -> dict[str, Any]:
    code, out = _ejecutar(["wsl", "-l", "-v"], 15)
    if code != 0:
        return {"instalado": False, "distros": []}
    filas = [l.strip().lstrip("*").split() for l in out.splitlines()[1:] if l.strip()]
    return {"instalado": True, "distros": [f[0] for f in filas if f and f[0].lower() != "nombre"]}


def _exllamav3(python: Path) -> bool:
    if not python.is_file():
        return False
    code, _ = _ejecutar([str(python), "-c", "import exllamav3"], 60)
    return code == 0


def _config(root: Path) -> Path:
    return root / "datos" / "configuracion" / "motor-llama.json"


def _lmstudio_settings_path() -> Path:
    return _lmstudio_root() / "settings.json"


def _leer_lmstudio_settings() -> dict[str, Any]:
    defaults = {
        "backendDownloadChannel": "stable",
        "runtimeLogVerbosityLevel": 3,
        "autoUpdateExtensionPacks": True,
        "autoDeleteExtensionPacks": True,
    }
    try:
        raw = json.loads(_lmstudio_settings_path().read_text(encoding="utf-8"))
        dev = raw.get("developer") if isinstance(raw.get("developer"), dict) else {}
        canal = str(dev.get("backendDownloadChannel") or "stable").lower()
        return {
            "backendDownloadChannel": canal if canal in ("stable", "beta") else "stable",
            "runtimeLogVerbosityLevel": max(0, min(5, int(dev.get("runtimeLogVerbosityLevel", 3)))),
            "autoUpdateExtensionPacks": bool(dev.get("autoUpdateExtensionPacks", True)),
            "autoDeleteExtensionPacks": bool(dev.get("autoDeleteExtensionPacks", True)),
        }
    except (OSError, ValueError, TypeError):
        return defaults


def _guardar_lmstudio_settings(updates: dict[str, Any]) -> bool:
    path = _lmstudio_settings_path()
    if not path.is_file():
        return False
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return False
        dev = raw.setdefault("developer", {})
        if not isinstance(dev, dict):
            return False
        changed = False
        for key in ("backendDownloadChannel", "runtimeLogVerbosityLevel",
                    "autoUpdateExtensionPacks", "autoDeleteExtensionPacks"):
            if key in updates and dev.get(key) != updates[key]:
                dev[key] = updates[key]
                changed = True
        if changed:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
        return True
    except (OSError, ValueError, TypeError):
        return False


def leer_config(root: Path) -> dict[str, Any]:
    """Lee preferencias persistentes de motores (log_verbosity, auto_actualizar, canal_lmstudio)."""
    lms_dev = _leer_lmstudio_settings()
    try:
        raw = json.loads(_config(root).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    try:
        lvl = int(raw.get("log_verbosity", lms_dev["runtimeLogVerbosityLevel"]))
    except (ValueError, TypeError):
        lvl = lms_dev["runtimeLogVerbosityLevel"]
    lvl = max(0, min(5, lvl))
    canal = str(raw.get("canal_lmstudio") or lms_dev["backendDownloadChannel"]).lower()
    if canal not in ("stable", "beta"):
        canal = "stable"
    modo_cpp = str(raw.get("matick_cpp_modo") or "auto").strip().lower()
    if modo_cpp not in ("auto", "colibri", "cuda-turbo"):
        modo_cpp = "auto"
    return {
        "id": str(raw.get("id") or raw.get("tag") or ""),
        "tag": str(raw.get("tag") or ""),
        "ruta": str(raw.get("ruta") or ""),
        "log_verbosity": lvl,
        "auto_actualizar": bool(raw.get("auto_actualizar", True)),
        "canal_lmstudio": canal,
        "matick_cpp_modo": modo_cpp,
    }


def _escribir_motor_json(root: Path, datos: dict[str, Any]) -> None:
    path = _config(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def guardar_config(root: Path, cambios: dict[str, Any]) -> dict[str, Any]:
    """Guarda preferencias de ejecución y sincroniza LM Studio si está instalado."""
    actual = leer_config(root)
    lms_updates: dict[str, Any] = {}
    if "log_verbosity" in cambios and cambios["log_verbosity"] is not None:
        lvl = int(cambios["log_verbosity"])
        if not 0 <= lvl <= 5:
            raise ValueError("El nivel de registro debe estar entre 0 y 5.")
        actual["log_verbosity"] = lvl
        lms_updates["runtimeLogVerbosityLevel"] = lvl
    if "auto_actualizar" in cambios and cambios["auto_actualizar"] is not None:
        actual["auto_actualizar"] = bool(cambios["auto_actualizar"])
    if "canal_lmstudio" in cambios and cambios["canal_lmstudio"] is not None:
        canal = str(cambios["canal_lmstudio"]).lower()
        if canal not in ("stable", "beta"):
            raise ValueError("El canal debe ser 'stable' o 'beta'.")
        actual["canal_lmstudio"] = canal
        lms_updates["backendDownloadChannel"] = canal
    if "auto_update_lmstudio" in cambios and cambios["auto_update_lmstudio"] is not None:
        lms_updates["autoUpdateExtensionPacks"] = bool(cambios["auto_update_lmstudio"])
    if "auto_delete_lmstudio" in cambios and cambios["auto_delete_lmstudio"] is not None:
        lms_updates["autoDeleteExtensionPacks"] = bool(cambios["auto_delete_lmstudio"])
    if "matick_cpp_modo" in cambios and cambios["matick_cpp_modo"] is not None:
        modo = str(cambios["matick_cpp_modo"]).strip().lower()
        if modo not in ("auto", "colibri", "cuda-turbo"):
            raise ValueError("Modo de Matick.cpp no válido: usa auto, colibri o cuda-turbo.")
        actual["matick_cpp_modo"] = modo
    _escribir_motor_json(root, actual)
    if lms_updates:
        _guardar_lmstudio_settings(lms_updates)
        _CACHE.pop("lms_estado", None)
    return actual


def _lmstudio_prefs_mapa() -> tuple[dict[str, str], dict[str, str]]:
    """Lee formatDefaults y versions de backend-preferences-v2.json en LM Studio."""
    format_defaults: dict[str, str] = {}
    versions: dict[str, str] = {}
    pref_paths = [
        _lmstudio_root() / "apps" / "bionic" / ".internal" / "backend-preferences-v2.json",
        _lmstudio_root() / ".internal" / "backend-preferences-v2.json",
    ]
    for p in pref_paths:
        if not p.is_file():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            for fmt, name in (raw.get("formatDefaults") or {}).items():
                if isinstance(fmt, str) and isinstance(name, str):
                    format_defaults[fmt.lower()] = name
            for name, ver in (raw.get("versions") or {}).items():
                if isinstance(name, str) and isinstance(ver, str):
                    versions[name] = ver
            break
        except (OSError, ValueError, TypeError):
            pass
    return format_defaults, versions


def _lms_runtime_ls() -> dict[str, set[str]]:
    """Devuelve formatos seleccionados por alias leyendo `lms runtime ls`."""
    cli = _lmstudio_cli()
    if not cli.is_file():
        return {}
    code, out = _ejecutar([str(cli), "runtime", "ls"], 15)
    if code != 0:
        return {}
    seleccionados: dict[str, set[str]] = {}
    for line in _strip_ansi(out).splitlines():
        if "@" not in line:
            continue
        parts = line.split()
        alias = parts[0].strip()
        if "@" not in alias:
            continue
        if "✓" in line or "selected" in line.lower():
            tail = line.split("✓", 1)[1] if "✓" in line else line
            fmts = {f.strip().upper() for f in re.findall(r"[A-Za-z0-9_+.-]+", tail) if f.upper() in {"GGUF", "PTE", "MLX", "SAFETENSORS"}}
            seleccionados[alias] = fmts
    return seleccionados


def _escribir_lmstudio_prefs(name: str, version: str, formatos: list[str]) -> bool:
    """Actualiza backend-preferences-v2.json cuando `lms runtime select` no responde."""
    pref_paths = [
        _lmstudio_root() / "apps" / "bionic" / ".internal" / "backend-preferences-v2.json",
        _lmstudio_root() / ".internal" / "backend-preferences-v2.json",
    ]
    escrito = False
    for p in pref_paths:
        if not p.is_file():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                continue
            fmt_def = raw.setdefault("formatDefaults", {})
            vers = raw.setdefault("versions", {})
            for fmt in formatos:
                fmt_def[fmt.lower()] = name
            vers[name] = version
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(p)
            escrito = True
        except (OSError, ValueError, TypeError):
            pass
    return escrito


def lmstudio_estado(root: Path, check: bool = False) -> dict[str, Any]:
    """Inventario completo y selección por formato de paquetes instalados en LM Studio."""
    base = _lmstudio_root() / "extensions"
    cli = _lmstudio_cli()
    dev = _leer_lmstudio_settings()
    cfg = leer_config(root)

    def _recoger() -> dict[str, Any]:
        fmt_defaults, pkg_versions = _lmstudio_prefs_mapa()
        paquetes: list[dict[str, Any]] = []
        total_motores = 0
        total_frameworks = 0
        exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"

        for tipo in ("backends", "frameworks"):
            tipo_dir = base / tipo
            if not tipo_dir.is_dir():
                continue
            for archivo in sorted(tipo_dir.glob("*/backend-manifest.json")):
                if archivo.parent.name.startswith(".") or not archivo.with_name("display-data.json").is_file():
                    continue
                try:
                    manifest = json.loads(archivo.read_text("utf-8-sig"))
                    disp = _leer_display_data(archivo)
                    name = str(manifest["name"])
                    version = str(manifest["version"])
                except (KeyError, ValueError, TypeError, OSError):
                    continue
                exe_path = archivo.with_name(exe_name)
                es_llama_engine = (
                    tipo == "backends"
                    and manifest.get("engine") == "llama.cpp"
                    and manifest.get("extension_type") == "engine"
                )
                if es_llama_engine and not exe_path.is_file():
                    continue
                if tipo == "backends":
                    total_motores += 1
                else:
                    total_frameworks += 1
                titulo = str(disp.get("displayName") or name)
                alias = f"{name}@{version}"
                formatos_raw = manifest.get("supported_model_formats") or []
                formatos = [str(f).upper() for f in formatos_raw if isinstance(f, str)]
                fmts_activos: list[str] = []
                for fmt in formatos:
                    if fmt_defaults.get(fmt.lower()) == name and pkg_versions.get(name) == version:
                        fmts_activos.append(fmt)
                seleccionado = bool(fmts_activos)
                upstream = _build_upstream_de_display(disp)
                paquetes.append({
                    "alias": alias,
                    "name": name,
                    "nombre": titulo,
                    "version": version,
                    "build_llama": upstream,
                    "tipo": tipo,
                    "tipo_es": "Motor" if tipo == "backends" else "Framework",
                    "engine": str(manifest.get("engine") or ""),
                    "formatos": formatos,
                    "seleccionado": seleccionado,
                    "en_uso_formatos": fmts_activos,
                    "compatible_matick_llama": es_llama_engine and exe_path.is_file(),
                    "descripcion": str(disp.get("description") or ""),
                })

        paquetes.sort(key=lambda item: (
            0 if item["tipo"] == "backends" else 1,
            0 if item["seleccionado"] else 1,
            item["nombre"].casefold(),
            tuple(-n for n in _version_key(item["version"])),
        ))

        # Selección de motores por formato (GGUF, PTE y cualquier otro en formatDefaults)
        formatos_orden = ["GGUF", "PTE"]
        permitidos = set(formatos_orden) | {f.upper() for f in fmt_defaults.keys()}
        orden_final = [f for f in formatos_orden if f in permitidos] + sorted(permitidos - set(formatos_orden))
        selecciones: list[dict[str, Any]] = []
        for fmt in orden_final:
            opciones = [
                {
                    "alias": p["alias"],
                    "name": p["name"],
                    "titulo": p["nombre"],
                    "version": p["version"],
                    "etiqueta": f"{p['nombre']} · {p['version']}" + (f" ({p['build_llama']})" if p["build_llama"] else ""),
                    "seleccionado": fmt in p["en_uso_formatos"] or (fmt_defaults.get(fmt.lower()) == p["name"] and pkg_versions.get(p["name"]) == p["version"]),
                }
                for p in paquetes
                if p["tipo"] == "backends" and fmt in p["formatos"] and not (fmt == "GGUF" and p["name"].startswith("xn-ptts"))
            ]
            if not opciones:
                continue
            opciones.sort(key=lambda o: (o["name"].casefold(), tuple(-n for n in _version_key(o["version"]))))
            actual_op = next((o for o in opciones if o["seleccionado"]), opciones[0])
            selecciones.append({
                "formato": fmt,
                "actual_alias": actual_op["alias"],
                "actual_nombre": actual_op["titulo"],
                "opciones": opciones,
            })

        return {
            "disponible": cli.is_file() or bool(paquetes),
            "cli_disponible": cli.is_file(),
            "canal": cfg["canal_lmstudio"],
            "auto_update": dev["autoUpdateExtensionPacks"],
            "auto_delete": dev["autoDeleteExtensionPacks"],
            "log_verbosity": cfg["log_verbosity"],
            "total_motores": total_motores,
            "total_frameworks": total_frameworks,
            "resumen_texto": f"{total_motores} motores, {total_frameworks} frameworks",
            "paquetes": paquetes,
            "selecciones": selecciones,
        }

    if check:
        _CACHE.pop("lms_estado", None)
    datos = dict(_cacheado("lms_estado", 15, _recoger))

    check_info = _CACHE.get("lms_check", (0.0, None))[1]
    if check and cli.is_file():
        canal = cfg["canal_lmstudio"]
        code, out = _ejecutar([str(cli), "runtime", "update", "--all", "--channel", canal, "--dry-run"], timeout=45)
        limpio = _strip_ansi(out)
        pendientes = [
            l.strip() for l in limpio.splitlines()
            if ("would update" in l.lower() or "->" in l or "=>" in l)
        ]
        al_dia = code == 0 and ("already up-to-date" in limpio.lower() or not pendientes)
        check_info = {
            "consultado": True,
            "ok": code == 0,
            "actualizado": al_dia,
            "canal": canal,
            "pendientes": pendientes,
            "mensaje": ("Todo actualizado en LM Studio." if al_dia else (limpio or "Error consultando LM Studio.")),
        }
        _CACHE["lms_check"] = (time.time(), check_info)
    datos["actualizacion"] = check_info or {
        "consultado": False,
        "ok": True,
        "actualizado": True,
        "canal": cfg["canal_lmstudio"],
        "pendientes": [],
        "mensaje": "Pulsa «Buscar actualizaciones» para comprobar paquetes de LM Studio.",
    }
    return datos


def paquetes_lmstudio() -> list[dict[str, Any]]:
    """Lista compatible para /app/motores.json y Configuración -> Motores."""
    est = lmstudio_estado(Path(__file__).resolve().parents[3], check=False)
    salida = []
    for p in est.get("paquetes") or []:
        salida.append({
            "alias": p["alias"],
            "nombre": p["nombre"],
            "version": p["version"],
            "tipo": p["tipo"],
            "formatos": p["formatos"],
            "seleccionado": p["seleccionado"],
        })
    return salida


def catalogo_llama(root: Path) -> list[dict[str, Any]]:
    """Descubre todos los ejecutables llama-server válidos (Matick + LM Studio)."""
    mot = root / CARPETA
    exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
    elegido = motor_elegido(root)
    elegido_ruta = str(elegido.get("ruta") or "").casefold()
    items: list[dict[str, Any]] = []
    vistos: set[str] = set()

    # 1. Motores de Inferencia\llama.cpp\b*-cuda*
    base_matick = mot / "llama.cpp"
    if base_matick.is_dir():
        carpetas = [
            c for c in base_matick.iterdir()
            if c.is_dir() and (c / exe_name).is_file() and any(c.glob("cudart*.dll"))
        ]
        carpetas.sort(key=lambda c: _version_key(c.name), reverse=True)
        for c in carpetas:
            exe = (c / exe_name).resolve()
            key = str(exe).casefold()
            if key in vistos:
                continue
            vistos.add(key)
            m = re.match(r"(b\d+)-cuda([\d.]+)$", c.name, re.IGNORECASE)
            tag = m.group(1) if m else c.name
            cuda_ver = m.group(2) if m else ""
            items.append({
                "id": tag,
                "tag": tag,
                "origen": "matick",
                "titulo": f"Matick.cpp {tag}" + (f" · CUDA {cuda_ver}" if cuda_ver else ""),
                "detalle": f"{CARPETA}\\llama.cpp\\{c.name} (CUDA/NVMe-Turbo)",
                "formato": "GGUF",
                "ruta": str(exe),
                "elegido": key == elegido_ruta,
            })

    # 2. Extensiones llama.cpp instaladas en LM Studio
    lms_backends = _lmstudio_root() / "extensions" / "backends"
    if lms_backends.is_dir():
        lms_info = lmstudio_estado(root, check=False)
        lms_items = []
        for manifest_path in lms_backends.glob("*/backend-manifest.json"):
            if manifest_path.parent.name.startswith(".") or not manifest_path.with_name("display-data.json").is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text("utf-8-sig"))
                if manifest.get("engine") != "llama.cpp" or manifest.get("extension_type") != "engine":
                    continue
                exe = manifest_path.with_name(exe_name).resolve()
                if not exe.is_file():
                    continue
                name = str(manifest["name"])
                ver = str(manifest["version"])
                disp = _leer_display_data(manifest_path)
                titulo = str(disp.get("displayName") or name)
                upstream = _build_upstream_de_display(disp)
                pkg = next((p for p in lms_info.get("paquetes") or [] if p["alias"] == f"{name}@{ver}"), None)
                sel_lms = bool(pkg and pkg.get("seleccionado"))
                cid = f"lms:{name}@{ver}"
                key = str(exe).casefold()
                if key in vistos:
                    continue
                vistos.add(key)
                lms_items.append({
                    "id": cid,
                    "tag": cid,
                    "origen": "lmstudio",
                    "titulo": f"{titulo} · {ver}" + (f" ({upstream})" if upstream else ""),
                    "detalle": f"LM Studio · {name}@{ver}" + (" · Seleccionado en LM Studio" if sel_lms else ""),
                    "formato": "GGUF",
                    "ruta": str(exe),
                    "elegido": key == elegido_ruta,
                    "_sel_lms": sel_lms,
                    "_ver": _version_key(ver),
                    "_cuda_score": 0 if "cuda13" in name else 1 if "cuda12" in name else 2 if "cuda" in name else 3 if "vulkan" in name else 4,
                })
            except (OSError, ValueError, TypeError):
                continue
        lms_items.sort(key=lambda x: (0 if x["_sel_lms"] else 1, x["_cuda_score"], tuple(-n for n in x["_ver"]), x["titulo"].casefold()))
        for x in lms_items:
            x.pop("_sel_lms", None)
            x.pop("_ver", None)
            x.pop("_cuda_score", None)
        items.extend(lms_items)
    return items


def estado(root: Path, llama_activo: Path | None) -> dict[str, Any]:
    mot = root / CARPETA
    instalados = []
    for carpeta in sorted((mot / "llama.cpp").glob("b*-cuda13.5")) if (mot / "llama.cpp").is_dir() else []:
        if (carpeta / "llama-server.exe").is_file() and any(carpeta.glob("cudart*.dll")):
            m = re.match(r"(b\d+)-cuda13\.5$", carpeta.name)
            if m:
                instalados.append(m.group(1))
    instalados.sort(key=lambda t: int(t[1:]))
    descargado = mot / "llama.cpp" / ("%s-cuda13.5" % instalados[-1] if instalados else "sin-motor") / "llama-server.exe"
    exll_python = mot / "tabbyapi-exllamav3" / "venv" / "Scripts" / "python.exe"
    omni = mot / "omniparser"
    uitars = mot / "ui-tars"
    showui = mot / "showui-2b"
    activo_info = describir_llama(root, llama_activo)
    lms = lmstudio_estado(root, check=False)
    catalogo = catalogo_llama(root)
    cfg = leer_config(root)
    colibri = matick_cpp.localizar_colibri(root)
    return {
        "carpeta": str(mot),
        "engine_brand": "Matick.cpp",
        "matick_cpp_modo": cfg.get("matick_cpp_modo", "auto"),
        "colibri": colibri,
        "llama_activo": activo_info["tag"] or "",
        "llama_activo_id": activo_info["id"] or "",
        "llama_activo_info": activo_info,
        "llama_descargado": (_cacheado("descargado", 60, lambda: _build_de(descargado))
                             if descargado.is_file() else None),
        "exllamav3": _cacheado("exllamav3", 300, lambda: _exllamav3(exll_python)),
        "exllamav3_carpeta": exll_python.is_file(),
        "wsl": _cacheado("wsl", 60, _wsl),
        "omniparser": omni.is_dir() and any(omni.iterdir()),
        "ui_tars": uitars.is_dir() and any(uitars.iterdir()),
        "showui": showui.is_dir() and any(showui.glob("*.gguf")),
        "elegido": motor_elegido(root),
        "instalados": instalados,
        "catalogo_llama": catalogo,
        "config": cfg,
        "auto": auto_estado(),
        "paquetes_lmstudio": [
            {
                "alias": p["alias"],
                "nombre": p["nombre"],
                "version": p["version"],
                "tipo": p["tipo"],
                "formatos": p["formatos"],
                "seleccionado": p["seleccionado"],
            }
            for p in lms.get("paquetes") or []
        ],
        "lmstudio": lms,
    }


def ultima_version(cuda: str = "13.5") -> dict[str, Any]:
    """Consulta el último release de llama.cpp en GitHub (solo lectura)."""
    req = urllib.request.Request(RELEASES_LLAMA + "?per_page=10", headers={"User-Agent": "Matick-Studio-LM"})
    with urllib.request.urlopen(req, timeout=20) as r:
        releases = json.loads(r.read().decode("utf-8"))
    for rel in releases:
        tag = str(rel.get("tag_name", ""))
        if rel.get("draft") or not re.fullmatch(r"b\d{3,6}", tag):
            continue
        assets = {a["name"]: a for a in rel.get("assets", [])}
        principal = assets.get("llama-%s-bin-win-cuda-%s-x64.zip" % (tag, cuda))
        cudart = assets.get("cudart-llama-bin-win-cuda-%s-x64.zip" % cuda)
        if principal and cudart:
            return {"tag": tag, "publicado": rel.get("published_at", ""),
                    "disponible_cuda": True, "cuda": cuda,
                    "_principal": principal, "_cudart": cudart}
    return {"tag": "", "publicado": "", "disponible_cuda": False, "cuda": cuda, "_principal": None, "_cudart": None}


_instalacion = threading.Lock()
_progreso = {"fase": "", "tag": ""}


def progreso_llama():
    return _progreso.copy()


def instalar_llama(root: Path, tag: str, cuda: str = "13.5") -> dict[str, Any]:
    global _progreso
    if not _instalacion.acquire(blocking=False):
        raise RuntimeError("Ya hay una instalación de llama.cpp en curso.")
    try:
        _progreso = {"fase": "Preparando", "tag": tag}
        return _instalar_llama(root, tag, cuda)
    finally:
        _progreso = {"fase": "", "tag": ""}
        _instalacion.release()


def _instalar_llama(root: Path, tag: str, cuda: str = "13.5") -> dict[str, Any]:
    """Descarga el build oficial dentro de Motores de Inferencia, verifica SHA-256 si GitHub lo publica y prueba el ejecutable."""
    if not re.fullmatch(r"b\d{3,6}", tag or ""):
        raise ValueError("Versión de llama.cpp no válida.")
    info = ultima_version(cuda)
    if info["tag"] != tag or not info["_principal"] or not info["_cudart"]:
        raise ValueError("Esa versión ya no está disponible para CUDA %s." % cuda)
    destino = root / CARPETA / "llama.cpp" / ("%s-cuda%s" % (tag, cuda))
    exe = destino / "llama-server.exe"
    version_instalada = version_instalada_llama(exe)
    if version_instalada:
        return {"status": "ya_instalado", "carpeta": str(destino), "version": version_instalada}
    global _progreso
    recibidos = 0
    tamanos = [info[k].get("size", 0) for k in ("_principal", "_cudart")]
    total = sum(tamanos) if all(tamanos) else 0
    base = destino.parent
    base.mkdir(parents=True, exist_ok=True)
    # Descarga y extracción viven en una carpeta temporal del mismo volumen. No se
    # publica la ruta elegida hasta que ambos ZIP y el ejecutable hayan pasado.
    with tempfile.TemporaryDirectory(prefix=".matick-llama-", dir=base) as temporal:
        temporal = Path(temporal)
        staged = temporal / "instalacion"
        for indice, asset in enumerate((info["_principal"], info["_cudart"])):
            zip_path = temporal / ("paquete-%d.zip" % indice)
            req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "Matick-Studio-LM"})
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=900) as r, zip_path.open("wb") as f:
                for bloque in iter(lambda: r.read(1 << 20), b""):
                    h.update(bloque)
                    f.write(bloque)
                    recibidos += len(bloque)
                    _progreso = {"fase": "Descargando", "tag": tag, "bytes": recibidos, "total": total}
            esperado = str(asset.get("digest") or "")
            if esperado.startswith("sha256:") and esperado[7:] != h.hexdigest():
                raise ValueError("El archivo descargado no coincide con el SHA-256 de GitHub; no se instaló.")
            _progreso = {"fase": "Instalando", "tag": tag}
            with zipfile.ZipFile(zip_path) as z:
                extraer_zip_seguro(z, staged)
        _progreso = {"fase": "Probando el motor", "tag": tag}
        exe_staged = staged / "llama-server.exe"
        version = version_instalada_llama(exe_staged)
        if not version:
            raise RuntimeError("El llama-server descargado no respondió; se descartó la instalación temporal.")

        anterior_incompleta = None
        if destino.exists():
            ruta_destino = str(destino.resolve()).casefold()
            if ruta_destino in _en_ejecucion():
                raise RuntimeError("La versión incompleta está en uso; no la reemplacé para no interrumpirla.")
            anterior_incompleta = temporal / "instalacion-anterior-incompleta"
            destino.rename(anterior_incompleta)
        try:
            staged.rename(destino)
        except Exception:
            if anterior_incompleta is not None and anterior_incompleta.exists() and not destino.exists():
                anterior_incompleta.rename(destino)
            raise
        if anterior_incompleta is not None:
            shutil.rmtree(anterior_incompleta, ignore_errors=True)
    _CACHE.pop("descargado", None)
    _progreso = {"fase": "Limpiando versiones anteriores", "tag": tag}
    try:
        usar(root, tag)
        borradas = limpiar_anteriores(root, destino)
    except (OSError, ValueError):
        borradas = []
    return {"status": "instalado", "carpeta": str(destino), "version": version, "borradas": borradas,
            "reinicio_necesario": True}


def _en_ejecucion() -> set[str]:
    """Carpetas de llama-server.exe que están corriendo ahora (no se pueden ni deben borrar)."""
    codigo, salida = _ejecutar(["powershell", "-NoProfile", "-Command",
                                "Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }"], timeout=15)
    return {str(Path(l.strip()).parent.resolve()).casefold() for l in salida.splitlines() if l.strip()}


def _a_papelera(carpeta: Path) -> bool:
    """Manda una carpeta a la Papelera de reciclaje de Windows (se puede recuperar)."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]
    op = SHFILEOPSTRUCTW(None, 3, str(carpeta) + "\0", None, 0x0040 | 0x0010 | 0x0004 | 0x0400, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not carpeta.exists()


def limpiar_anteriores(root: Path, nueva: Path) -> list[str]:
    """Quita de Motores de Inferencia\\llama.cpp todas las versiones salvo la nueva, la elegida y la que esté corriendo."""
    base = (root / CARPETA / "llama.cpp").resolve()
    conservar = {str(nueva.resolve()).casefold()} | _en_ejecucion()
    elegido = motor_elegido(root).get("ruta") or ""
    if elegido:
        conservar.add(str(Path(elegido).parent.resolve()).casefold())
    borradas = []
    for carpeta in sorted(p for p in base.iterdir() if p.is_dir() and re.fullmatch(r"b\d{3,6}-cuda[\d.]+", p.name)):
        if str(carpeta.resolve()).casefold() in conservar or not carpeta.resolve().is_relative_to(base):
            continue
        if _a_papelera(carpeta):
            borradas.append(carpeta.name)
    _CACHE.pop("descargado", None)
    return borradas


def motor_elegido(root: Path) -> dict[str, Any]:
    """Qué llama.cpp se usará al iniciar Matick."""
    try:
        datos = json.loads(_config(root).read_text(encoding="utf-8"))
        ruta = Path(str(datos.get("ruta", "")))
        if ruta.is_file():
            tag = str(datos.get("tag") or "")
            cid = str(datos.get("id") or tag)
            return {"id": cid, "tag": tag, "ruta": str(ruta)}
    except (OSError, ValueError, TypeError):
        pass
    return {"id": "", "tag": "", "ruta": ""}


def _resolver_motor(root: Path, identificador: str) -> dict[str, Any]:
    target = (identificador or "").strip()
    if not target:
        raise ValueError("Indica el motor llama.cpp que deseas usar.")
    for item in catalogo_llama(root):
        if item["id"] == target or item["tag"] == target:
            return item
    raise ValueError("Ese motor no está instalado o no es un ejecutable compatible.")


def usar(root: Path, tag: str) -> dict[str, Any]:
    """Guarda el motor elegido (acepta tag de Matick o id lms:... del catálogo). Conserva las demás preferencias."""
    item = _resolver_motor(root, tag)
    cfg = leer_config(root)
    cfg["id"] = item["id"]
    cfg["tag"] = item["tag"]
    cfg["ruta"] = item["ruta"]
    _escribir_motor_json(root, cfg)
    return {"status": "guardado", "id": item["id"], "tag": item["tag"], "titulo": item["titulo"], "reinicio_necesario": True}


def cambiar(root: Path, tag: str, motor_local: Any) -> dict[str, Any]:
    """Usa el llama-server elegido de inmediato sin reiniciar Matick."""
    guardado = usar(root, tag)
    item = _resolver_motor(root, tag)
    exe = Path(item["ruta"])
    motor_local.cambiar_ejecutable(exe)
    _CACHE.pop("build:" + str(exe.resolve()), None)
    return {
        "status": "cambiado",
        "id": item["id"],
        "tag": item["tag"],
        "titulo": item["titulo"],
        "ruta": str(exe.resolve()),
        "guardado": guardado["status"],
    }


def lmstudio_gestionar(root: Path, accion: str, datos: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ejecuta acciones reales sobre LM Studio CLI y su configuración."""
    datos = datos or {}
    cli = _lmstudio_cli()
    if accion == "lm-config":
        cfg = guardar_config(root, datos)
        return {"ok": True, "config": cfg, "lmstudio": lmstudio_estado(root, check=False),
                "mensaje": "Configuración guardada y sincronizada."}
    if accion == "lm-comprobar":
        if not cli.is_file():
            raise ValueError("No se encontró el CLI lms.exe de LM Studio en esta PC.")
        lms = lmstudio_estado(root, check=True)
        act = lms["actualizacion"]
        if not act["ok"]:
            raise ValueError(act["mensaje"] or "Falló la consulta a LM Studio.")
        return {"ok": True, "actualizado": act["actualizado"], "mensaje": act["mensaje"], "lmstudio": lms}
    if accion == "lm-actualizar":
        if not cli.is_file():
            raise ValueError("No se encontró el CLI lms.exe de LM Studio en esta PC.")
        canal = str(datos.get("canal") or leer_config(root)["canal_lmstudio"]).lower()
        if canal not in ("stable", "beta"):
            canal = "stable"
        code, out = _ejecutar([str(cli), "runtime", "update", "--all", "--channel", canal, "--yes"], timeout=900)
        limpio = _strip_ansi(out)
        if code != 0:
            raise ValueError(limpio[-500:] or "No se pudo actualizar LM Studio.")
        _CACHE.pop("lms_estado", None)
        _CACHE.pop("lms_check", None)
        lms = lmstudio_estado(root, check=True)
        return {"ok": True, "mensaje": (limpio[-800:] or "Paquetes de LM Studio actualizados."), "lmstudio": lms}
    if accion == "lm-seleccionar":
        alias = str(datos.get("alias") or "").strip()
        if not alias:
            raise ValueError("Indica qué motor de ejecución seleccionar.")
        actual = lmstudio_estado(root, check=False)
        instalados = {p["alias"]: p for p in actual.get("paquetes") or [] if p["tipo"] == "backends"}
        pkg = instalados.get(alias)
        if not pkg:
            raise ValueError("Ese motor no está instalado en LM Studio.")
        limpio = ""
        cli_ok = False
        if cli.is_file():
            code, out = _ejecutar([str(cli), "runtime", "select", alias], timeout=30)
            limpio = _strip_ansi(out)
            cli_ok = code == 0
        # Garantiza la preferencia también en backend-preferences-v2.json si LM Studio Desktop no está en línea.
        fmt_req = str(datos.get("formato") or "").upper()
        fmts_obj = [fmt_req] if fmt_req else list(pkg.get("formatos") or [])
        pref_ok = _escribir_lmstudio_prefs(pkg["name"], pkg["version"], fmts_obj)
        if not cli_ok and not pref_ok:
            raise ValueError(limpio[-400:] or "No se pudo seleccionar el motor en LM Studio.")
        _CACHE.pop("lms_estado", None)
        _CACHE.pop("lms_check", None)
        lms = lmstudio_estado(root, check=False)
        msg = limpio if cli_ok and limpio else f"Seleccionado {pkg['nombre']} · {pkg['version']}."
        return {"ok": True, "alias": alias, "mensaje": msg, "lmstudio": lms}
    if accion == "lm-quitar":
        if not cli.is_file():
            raise ValueError("No se encontró el CLI lms.exe de LM Studio en esta PC.")
        alias = str(datos.get("alias") or "").strip()
        if not alias:
            raise ValueError("Indica qué paquete retirar.")
        actual = lmstudio_estado(root, check=False)
        pkg = next((p for p in actual.get("paquetes") or [] if p["alias"] == alias and p["tipo"] == "backends"), None)
        if not pkg:
            raise ValueError("Solo se pueden quitar motores instalados por versión.")
        if pkg.get("seleccionado"):
            raise ValueError("Ese motor está seleccionado actualmente. Elige otro antes de quitarlo.")
        code, out = _ejecutar([str(cli), "runtime", "remove", alias, "--yes"], timeout=60)
        limpio = _strip_ansi(out)
        if code != 0:
            raise ValueError(limpio[-400:] or "No se pudo retirar el paquete.")
        _CACHE.pop("lms_estado", None)
        _CACHE.pop("lms_check", None)
        lms = lmstudio_estado(root, check=False)
        return {"ok": True, "alias": alias, "mensaje": limpio or f"Retirado {alias}.", "lmstudio": lms}
    raise ValueError("Acción de LM Studio no reconocida.")


def auto_estado() -> dict[str, Any]:
    return dict(_AUTO_STATE)


def comprobar_y_actualizar_segundo_plano(
    root: Path,
    motor_local: Any = None,
    instalar: bool = True,
    forzar: bool = False,
) -> dict[str, Any]:
    """Comprueba e instala actualizaciones seguras sin interrumpir un modelo cargado."""
    cfg = leer_config(root)
    if not cfg.get("auto_actualizar") and not forzar:
        _AUTO_STATE.update({
            "en_curso": False,
            "estado": "pausada",
            "mensaje": "Actualización automática desactivada por el usuario.",
        })
        return auto_estado()
    if os.environ.get("MATICK_SKIP_NETWORK_MOTORS") == "1":
        _AUTO_STATE.update({
            "en_curso": False,
            "ultima_revision": time.strftime("%Y-%m-%d %H:%M:%S"),
            "estado": "omitida",
            "mensaje": "Revisión en línea omitida por entorno.",
            "cambios": [],
        })
        return auto_estado()
    if not _AUTO_LOCK.acquire(blocking=False):
        return auto_estado()

    cambios: list[str] = []
    errores: list[str] = []
    try:
        _AUTO_STATE.update({"en_curso": True, "estado": "buscando", "mensaje": "Buscando actualizaciones…"})
        from . import motores_audio

        # 1. llama.cpp en GitHub
        try:
            u = ultima_version("13.5")
            latest = str(u.get("tag") or "")
            est = estado(root, getattr(motor_local, "executable", None) if motor_local else None)
            desc = str(est.get("llama_descargado") or "")
            necesita_llama = bool(latest and u.get("disponible_cuda") and (not desc or int(latest[1:]) > int(desc[1:])))
            if necesita_llama:
                if instalar:
                    res = instalar_llama(root, latest, "13.5")
                    modelo_cargado = bool(getattr(motor_local, "_model", None)) if motor_local else False
                    if motor_local and not modelo_cargado:
                        cambiar(root, latest, motor_local)
                        cambios.append(f"llama.cpp actualizado a {latest} (activo ahora)")
                    else:
                        cambios.append(f"llama.cpp descargado {latest} ({res.get('status')}; listo para la siguiente carga)")
                else:
                    cambios.append(f"llama.cpp {latest} disponible")
        except (OSError, ValueError, RuntimeError) as exc:
            errores.append(f"llama.cpp: {str(exc)[:100]}")

        # 2. whisper.cpp y audio.cpp (solo si no hay actualización ya instalada)
        for audio_nombre in ("whisper.cpp", "audio.cpp"):
            try:
                actual_v = motores_audio.instalada(root, audio_nombre)
                ultima_v, _ = motores_audio.catalogo(audio_nombre)
                if ultima_v and actual_v != ultima_v:
                    if instalar:
                        motores_audio.instalar(root, audio_nombre)
                        cambios.append(f"{audio_nombre} actualizado a {ultima_v}")
                    else:
                        cambios.append(f"{audio_nombre} {ultima_v} disponible")
            except (OSError, ValueError, RuntimeError) as exc:
                errores.append(f"{audio_nombre}: {str(exc)[:80]}")

        # 3. Paquetes LM Studio si lms.exe existe
        cli = _lmstudio_cli()
        if cli.is_file():
            try:
                lms_info = lmstudio_estado(root, check=True)
                act = lms_info["actualizacion"]
                if not act.get("actualizado") and instalar and lms_info.get("auto_update"):
                    res_lms = lmstudio_gestionar(root, "lm-actualizar", {"canal": cfg["canal_lmstudio"]})
                    cambios.append("LM Studio: " + (res_lms.get("mensaje", "actualizado").splitlines()[-1]))
                elif not act.get("actualizado"):
                    cambios.append("LM Studio: hay paquetes pendientes")
            except (OSError, ValueError, RuntimeError) as exc:
                errores.append(f"LM Studio: {str(exc)[:80]}")

        ahora = time.strftime("%Y-%m-%d %H:%M:%S")
        if cambios:
            msg = " · ".join(cambios)
            est_txt = "actualizado"
        elif errores:
            msg = "Revisión parcial: " + " · ".join(errores)
            est_txt = "aviso"
        else:
            msg = "Todos los motores están al día."
            est_txt = "al_dia"
        _AUTO_STATE.update({
            "en_curso": False,
            "ultima_revision": ahora,
            "estado": est_txt,
            "mensaje": msg,
            "cambios": cambios,
        })
        return auto_estado()
    finally:
        _AUTO_LOCK.release()
