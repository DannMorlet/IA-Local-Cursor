"""Consulta e instala el componente portable CUDA Runtime de NVIDIA."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urljoin, urlsplit

REDIST_INDEX = "https://developer.download.nvidia.com/compute/cuda/redist/"
REDIST_HOST = "developer.download.nvidia.com"
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_PACKAGE_BYTES = 32 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_FILES = 500
TIMEOUT = 20


def _cuda_root() -> Path:
    return Path(__file__).resolve().parents[3] / "CUDA"


def _safe_url(url: str, limit: int) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != REDIST_HOST or parsed.username or parsed.password:
        raise ValueError("NVIDIA devolvió una dirección de descarga fuera del dominio oficial permitido.")
    request = urllib.request.Request(url, headers={"Accept": "application/json, application/zip, text/html", "User-Agent": "MatickStudioLM-CUDA-Updater"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        final = urlsplit(response.geturl())
        if final.scheme != "https" or final.hostname != REDIST_HOST:
            raise ValueError("La descarga salió del dominio oficial de NVIDIA.")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("El archivo oficial excede el tamaño permitido para esta actualización.")
    return data


def _latest_manifest() -> tuple[dict[str, Any], dict[str, Any]]:
    index = _safe_url(REDIST_INDEX, MAX_MANIFEST_BYTES).decode("utf-8", errors="replace")
    versions = sorted({tuple(map(int, match)) for match in re.findall(r"redistrib_(\d+)\.(\d+)\.(\d+)\.json", index)})
    if not versions:
        raise ValueError("El índice oficial de CUDA no publicó versiones reconocibles.")
    label = ".".join(map(str, versions[-1]))
    manifest_url = urljoin(REDIST_INDEX, f"redistrib_{label}.json")
    manifest = json.loads(_safe_url(manifest_url, MAX_MANIFEST_BYTES).decode("utf-8"))
    if manifest.get("release_label") != label:
        raise ValueError("La etiqueta de versión del manifiesto CUDA no coincide.")
    component = manifest.get("cuda_cudart")
    package = component.get("windows-x86_64") if isinstance(component, dict) else None
    if not isinstance(package, dict):
        raise ValueError("El manifiesto oficial no incluye CUDA Runtime para Windows x64.")
    relative = package.get("relative_path")
    digest = package.get("sha256")
    try:
        size = int(package.get("size", 0))
    except (ValueError, TypeError):
        size = 0
    if (not isinstance(relative, str) or "\\" in relative or PurePosixPath(relative).is_absolute()
            or any(part in {"", ".", ".."} for part in PurePosixPath(relative).parts)
            or not relative.startswith("cuda_cudart/windows-x86_64/")
            or not re.fullmatch(r"[0-9a-fA-F]{64}", str(digest))
            or not 0 < size <= MAX_PACKAGE_BYTES):
        raise ValueError("El paquete CUDA del manifiesto no pasó las validaciones de seguridad.")
    result = {
        "toolkit_release": label,
        "runtime_version": str(component.get("version", "")),
        "license": str(component.get("license", "CUDA Toolkit")),
        "license_path": str(component.get("license_path", "")),
        "relative_path": relative,
        "sha256": str(digest).lower(),
        "size": size,
        "url": urljoin(REDIST_INDEX, relative),
    }
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", result["runtime_version"]):
        raise ValueError("La versión del componente CUDA Runtime no es válida.")
    return manifest, result


def _installed_info() -> dict[str, Any]:
    root = _cuda_root()
    marker = root / "actual.json"
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        runtime_version = str(data.get("runtime_version", ""))
        toolkit_release = str(data.get("toolkit_release", ""))
        if re.fullmatch(r"\d+(?:\.\d+){1,3}", runtime_version) and re.fullmatch(r"\d+\.\d+\.\d+", toolkit_release):
            return {"runtime_version": runtime_version, "toolkit_release": toolkit_release, "metadata": "CUDA/actual.json"}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    readme = root / "LEEME.txt"
    try:
        text = readme.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    match = re.search(r"CUDA Runtime\s+(\d+(?:\.\d+){2})\s*\([^\r\n]*?CUDA\s+(\d+\.\d+\.\d+)", text, re.IGNORECASE)
    dll = root / "bin" / "x64" / "cudart64_13.dll"
    if match and dll.is_file():
        return {"runtime_version": match.group(1), "toolkit_release": match.group(2), "metadata": "CUDA/LEEME.txt + cudart64_13.dll"}
    return {"runtime_version": None, "toolkit_release": None, "metadata": None}


def _version_tuple(value: str | None) -> tuple[int, ...]:
    if not value or not re.fullmatch(r"\d+(?:\.\d+){1,3}", value):
        return ()
    return tuple(int(part) for part in value.split("."))


def cuda_status(check_online: bool = False) -> dict[str, Any]:
    installed = _installed_info()
    result: dict[str, Any] = {"id": "cuda", "name": "CUDA Runtime", "installed": installed["runtime_version"],
                              "installed_toolkit": installed["toolkit_release"], "metadata": installed["metadata"],
                              "available": None, "available_toolkit": None, "installable": False,
                              "detail": "Runtime portable de NVIDIA; no modifica el driver ni instala CUDA en Windows."}
    if not check_online:
        return result
    try:
        _manifest, latest = _latest_manifest()
        result.update({"available": latest["runtime_version"], "available_toolkit": latest["toolkit_release"],
                       "license": latest["license"], "release_url": REDIST_INDEX + "redistrib_" + latest["toolkit_release"] + ".json",
                       "update_sha256": latest["sha256"], "update_size": latest["size"]})
        current = _version_tuple(installed["runtime_version"])
        candidate = _version_tuple(latest["runtime_version"])
        result["installable"] = bool(candidate and (not current or candidate > current))
        result["update_status"] = "available" if result["installable"] else "current"
        if not current:
            result["detail"] = "NVIDIA publicó el componente oficial. No se pudo identificar con certeza el runtime local; la instalación conservará una copia previa."
        elif not result["installable"]:
            result["detail"] = "El runtime local ya coincide con la versión oficial más reciente."
        else:
            result["detail"] = "Hay una versión nueva; el paquete se verifica con SHA-256 antes de reemplazar archivos solo dentro de CUDA."
    except (OSError, ValueError, TypeError, json.JSONDecodeError, urllib.error.URLError, TimeoutError) as exc:
        result.update({"update_status": "offline", "check_error": f"No se pudo validar el catálogo oficial de NVIDIA: {str(exc)[:220]}"})
    return result


def _package_files(archive_path: Path, extract_root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    unpacked = 0
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        if not 0 < len(members) <= MAX_FILES:
            raise ValueError("El paquete CUDA tiene una cantidad inesperada de archivos.")
        dll_member = next((item for item in members if item.filename.replace("\\", "/").lower().endswith("bin/x64/cudart64_13.dll")), None)
        if dll_member is None:
            raise ValueError("El paquete NVIDIA no contiene el runtime CUDA x64 esperado.")
        dll_parts = PurePosixPath(dll_member.filename.replace("\\", "/")).parts
        prefix = dll_parts[:-3]
        for item in members:
            name = item.filename.replace("\\", "/")
            path = PurePosixPath(name)
            if item.is_dir():
                continue
            if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
                raise ValueError("El archivo CUDA contiene una ruta interna no permitida.")
            if item.external_attr >> 16 & 0o170000 == 0o120000:
                raise ValueError("El paquete CUDA contiene un enlace simbólico no permitido.")
            rel_parts = path.parts[len(prefix):] if tuple(path.parts[:len(prefix)]) == tuple(prefix) else ()
            if not rel_parts:
                # El paquete oficial puede guardar la licencia en la raíz del componente.
                if path.name.lower() not in {"license.txt", "eula.txt"}:
                    continue
                rel_parts = (path.name,)
            rel = PurePosixPath(*rel_parts)
            if rel.parts[0].lower() not in {"bin", "include", "lib", "license.txt", "eula.txt"}:
                continue
            unpacked += item.file_size
            if unpacked > MAX_EXPANDED_BYTES:
                raise ValueError("El contenido expandido de CUDA excede el límite permitido.")
            target = extract_root.joinpath(*rel.parts)
            if not target.resolve().is_relative_to(extract_root.resolve()):
                raise ValueError("Un archivo CUDA intenta salir de la carpeta temporal.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            files[rel.as_posix()] = target
    if not any(name.lower() == "bin/x64/cudart64_13.dll" for name in files):
        raise ValueError("El ZIP no coincide con la estructura portátil de CUDA Runtime.")
    return files


def install_latest_cuda(requested_release: str, requested_sha256: str) -> dict[str, Any]:
    if os.name != "nt":
        raise RuntimeError("La actualización portable de CUDA está disponible solo para Windows x64.")
    if not re.fullmatch(r"\d+\.\d+\.\d+", requested_release) or not re.fullmatch(r"[0-9a-fA-F]{64}", requested_sha256):
        raise ValueError("La versión solicitada no es válida.")
    _manifest, latest = _latest_manifest()
    if latest["toolkit_release"] != requested_release or latest["sha256"] != requested_sha256.lower():
        raise ValueError("El catálogo CUDA cambió. Vuelve a buscar actualizaciones antes de instalar.")
    status = cuda_status(check_online=False)
    if _version_tuple(latest["runtime_version"]) <= _version_tuple(status.get("installed")):
        raise ValueError("CUDA Runtime ya está en esa versión o en una más reciente.")

    root = _cuda_root().resolve()
    staging = root / "instalacion-temporal" / ("cuda-" + requested_release)
    archive_path = staging / "cuda_cudart.zip.part"
    extract_root = staging / "extraido"
    if staging.exists():
        shutil.rmtree(staging)
    extract_root.mkdir(parents=True)
    digest = hashlib.sha256()
    received = 0
    try:
        request = urllib.request.Request(latest["url"], headers={"Accept": "application/zip", "User-Agent": "MatickStudioLM-CUDA-Updater"})
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response, archive_path.open("wb") as output:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.hostname != REDIST_HOST:
                raise ValueError("La descarga salió del dominio oficial de NVIDIA.")
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                received += len(block)
                if received > latest["size"] or received > MAX_PACKAGE_BYTES:
                    raise ValueError("El paquete CUDA superó el tamaño publicado por NVIDIA.")
                digest.update(block)
                output.write(block)
        if received != latest["size"] or digest.hexdigest() != latest["sha256"]:
            raise ValueError("El paquete no coincide con el tamaño y SHA-256 del manifiesto oficial de NVIDIA.")
        files = _package_files(archive_path, extract_root)
        old = _installed_info()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = root / "versiones" / f"respaldo-{old.get('toolkit_release') or 'sin-version'}-{stamp}"
        backup.mkdir(parents=True, exist_ok=False)
        existing_marker = root / "actual.json"
        if existing_marker.is_file():
            shutil.copy2(existing_marker, backup / "actual.json")
        changed: list[tuple[Path, Path | None]] = []
        try:
            for relative, source in files.items():
                destination = (root / PurePosixPath(relative)).resolve()
                if not destination.is_relative_to(root):
                    raise ValueError("La ruta de instalación CUDA salió de la carpeta permitida.")
                saved = None
                if destination.is_file():
                    saved = backup / PurePosixPath(relative)
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destination, saved)
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_name(destination.name + ".matick-update")
                shutil.copy2(source, temporary)
                os.replace(temporary, destination)
                changed.append((destination, saved))
            marker = {
                "toolkit_release": latest["toolkit_release"],
                "runtime_version": latest["runtime_version"],
                "source": latest["url"],
                "manifest_sha256": latest["sha256"],
                "archive_size": latest["size"],
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "backup": str(backup.relative_to(root)),
            }
            marker_tmp = root / "actual.json.matick-update"
            marker_tmp.write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(marker_tmp, existing_marker)
        except Exception:
            for destination, saved in reversed(changed):
                if saved and saved.is_file():
                    shutil.copy2(saved, destination)
                elif destination.is_file():
                    destination.unlink()
            raise
        return {"installed": True, "runtime_version": latest["runtime_version"], "toolkit_release": latest["toolkit_release"],
                "files_updated": len(files), "backup": str(backup.relative_to(root)),
                "message": f"CUDA Runtime {latest['runtime_version']} se verificó e instaló dentro de la carpeta CUDA de Matick."}
    except Exception:
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
