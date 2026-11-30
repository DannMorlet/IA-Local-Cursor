"""Instalación portable de paquetes oficiales de audio para Windows x64."""
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

from .zip_seguro import extraer_zip_seguro

REPOS = {"whisper.cpp": "ggml-org/whisper.cpp", "audio.cpp": "0xShug0/audio.cpp"}
_INSTALL_LOCKS = {nombre: threading.Lock() for nombre in REPOS}


def catalogo(nombre):
    url = "https://api.github.com/repos/" + REPOS[nombre] + "/releases?per_page=20"
    with urllib.request.urlopen(url, timeout=20) as respuesta:
        releases = json.load(respuesta)
    for release in releases:
        tag = release["tag_name"]
        if release["draft"] or not re.fullmatch(r"[vb][0-9.]+", tag):
            continue
        archivo = "whisper-bin-x64.zip" if nombre == "whisper.cpp" else f"audio-{tag}-bin-windows-x64-cpu-portable.zip"
        for asset in release["assets"]:
            if asset["name"] == archivo and asset.get("digest","").startswith("sha256:"):
                return tag, asset
    raise ValueError("No se encontró un paquete verificable para Windows x64.")


def carpeta(root,nombre):
    if nombre not in REPOS:
        raise ValueError("Motor de audio desconocido.")
    return root / "Motores de Inferencia" / nombre


def instalada(root,nombre):
    base = carpeta(root,nombre)
    try:
        meta=json.loads((base/"actual.json").read_text())
        if (base/meta["tag"]/meta["exe"]).is_file():
            return meta["tag"]
    except (OSError,ValueError,KeyError):
        pass
    return None


def instalar(root,nombre):
    base=carpeta(root,nombre)
    lock = _INSTALL_LOCKS[nombre]
    if not lock.acquire(blocking=False):
        raise RuntimeError("Ya hay una instalación de %s en curso." % nombre)
    try:
        return _instalar_bloqueado(base, nombre)
    finally:
        lock.release()


def _instalar_bloqueado(base, nombre):
    tag,asset=catalogo(nombre)
    if instalada(root,nombre)==tag:
        return {"version":tag}
    base.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        tmp=Path(tmp)
        zip_path=tmp/"paquete.zip"
        with urllib.request.urlopen(asset["browser_download_url"],timeout=120) as src, zip_path.open("wb") as out:
            shutil.copyfileobj(src,out)
        with zip_path.open("rb") as data:
            if hashlib.file_digest(data,"sha256").hexdigest()!=asset["digest"][7:]:
                raise ValueError("La firma SHA-256 no coincide.")
        staged=tmp/"motor"
        with zipfile.ZipFile(zip_path) as z:
            extraer_zip_seguro(z, staged)
        exes=sorted(staged.rglob("*.exe"))
        candidatos=[p for p in exes if p.name.lower() in ("whisper-cli.exe","audiocpp_cli.exe","audio-cli.exe","audio-server.exe","audio.exe")]
        if not candidatos:
            raise ValueError("Ejecutable no reconocido: "+str([p.name for p in exes]))
        exe=candidatos[0]
        prueba=subprocess.run([str(exe),"--help"],cwd=exe.parent,capture_output=True,timeout=25)
        if prueba.returncode not in (0,1) or not any(m in (prueba.stdout+prueba.stderr).lower() for m in (b"usage", b"audiocpp_cli --task")):
            raise ValueError(str((prueba.returncode,(prueba.stdout+prueba.stderr)[:350])))
        destino=base/tag
        if not destino.exists():
            staged.rename(destino)
        marca=tmp/"actual.json"
        marca.write_text(json.dumps({"tag":tag,"exe":str(exe.relative_to(staged))}))
        marca.replace(base/"actual.json")
    return {"version":tag}


