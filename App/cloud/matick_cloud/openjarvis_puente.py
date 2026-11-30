"""Puente entre Matick y OpenJarvis (tools\\openjarvis).

Enciende y apaga OpenJarvis en segundo plano (su API en 127.0.0.1:8795 y su
llama-server en 127.0.0.1:8796) y le pasa los mensajes del chat de Matick.
Nada sale de la PC: todo es local.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PUERTO_API = 8795
PUERTO_MOTOR = 8796
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _carpeta(raiz: Path) -> Path:
    return raiz / "tools" / "openjarvis"


def _pwsh(raiz: Path) -> Path:
    return raiz / "runtime" / "powershell" / "pwsh.exe"


def instalado(raiz: Path) -> bool:
    c = _carpeta(raiz)
    return (c / "Abrir-OpenJarvis.ps1").is_file() and (c / "repo" / ".venv" / "Scripts" / "jarvis.exe").is_file() and _pwsh(raiz).is_file()


def _vivo(url: str) -> bool:
    try:
        with urlopen(url, timeout=1.5) as r:
            return r.status == 200
    except (URLError, OSError, ValueError):
        return False


def _entorno() -> dict:
    # Sin las variables de Python de Matick, para que el .venv de OpenJarvis use su propio Python.
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}


def modelos(raiz: Path) -> list[dict]:
    """GGUF de chat dentro de modelos\\ (sin mmproj ni embeddings), del más chico al más grande."""
    salida = []
    base = raiz / "modelos"
    if not base.is_dir():
        return salida
    for p in base.rglob("*.gguf"):
        n = p.name.lower()
        if "mmproj" in n or n.startswith("embedding"):  # «…+EmbeddingGemma…» (E2B v3) sí es de chat
            continue
        try:
            mb = p.stat().st_size // 1048576
        except OSError:
            continue
        vision = any(p.parent.glob("*mmproj*.gguf"))  # «mmproj-…» o «…-mmproj.gguf» (Gemma 4 E4B de Google)
        salida.append({"ruta": str(p), "nombre": p.stem, "mb": int(mb), "vision": vision})
    salida.sort(key=lambda m: m["mb"])
    return salida[:60]


def _modelo_actual(carpeta: Path) -> str:
    try:
        return (carpeta / "home" / "modelo-actual.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _motor_ve() -> bool:
    """True si el llama-server de OpenJarvis tiene cargado un mmproj (puede ver imágenes)."""
    try:
        with urlopen("http://127.0.0.1:%d/props" % PUERTO_MOTOR, timeout=2) as r:
            props = json.loads(r.read().decode("utf-8"))
    except (URLError, OSError, ValueError):
        return False
    return bool((props.get("modalities") or {}).get("vision"))


def estado(raiz: Path) -> dict:
    c = _carpeta(raiz)
    motor = _vivo("http://127.0.0.1:%d/health" % PUERTO_MOTOR)
    return {
        "instalado": instalado(raiz),
        "api": _vivo("http://127.0.0.1:%d/health" % PUERTO_API),
        "motor": motor,
        "vision": motor and _motor_ve(),
        "modelo": _modelo_actual(c),
        "modelos": modelos(raiz),
    }


def encender(raiz: Path, modelo: str = "", gpu: bool = False) -> dict:
    if not instalado(raiz):
        raise FileNotFoundError("No encontré OpenJarvis instalado en tools\\openjarvis.")
    c = _carpeta(raiz)
    args = [str(_pwsh(raiz)), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(c / "Abrir-OpenJarvis.ps1"), "-Modo", "serve"]
    if modelo:
        ruta = Path(modelo).resolve()
        if ruta.suffix.lower() != ".gguf" or not ruta.is_file() or not ruta.is_relative_to((raiz / "modelos").resolve()):
            raise ValueError("El modelo debe ser un .gguf dentro de la carpeta modelos de Matick.")
        args += ["-Modelo", str(ruta)]
    apagar(raiz)  # arranque limpio, por si estaba otro modelo cargado
    if gpu:
        args.append("-GPU")
    log = open(c / "home" / "serve-matick.log", "w", encoding="utf-8", errors="replace")
    subprocess.Popen(args, cwd=str(c), env=_entorno(), stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, creationflags=_SIN_VENTANA, close_fds=True)
    return {"estado": "encendiendo", "aviso": "Encendiendo OpenJarvis… el modelo tarda unos segundos en cargar."}


def apagar(raiz: Path) -> dict:
    c = _carpeta(raiz)
    if instalado(raiz):
        subprocess.run([str(_pwsh(raiz)), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(c / "Abrir-OpenJarvis.ps1"), "-Modo", "detener"],
                       cwd=str(c), env=_entorno(), capture_output=True, timeout=30, creationflags=_SIN_VENTANA)
    return {"estado": "apagado", "aviso": "OpenJarvis apagado; su memoria quedó libre."}


_PREFIJOS_IMAGEN = ("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")


def _imagenes(m: dict) -> list[str]:
    salida = []
    for img in (m.get("imagenes") or [])[:6]:
        if isinstance(img, str) and img.startswith(_PREFIJOS_IMAGEN) and len(img) <= 12 * 1024 * 1024:
            salida.append(img)
    return salida


def chat(mensajes: list) -> dict:
    """Texto solo → API de OpenJarvis (8795, su agente).
    Con imágenes → directo al llama-server de OpenJarvis (8796, con su mmproj), porque la API de
    OpenJarvis solo acepta texto (``content: str``)."""
    limpios, hay_imagenes = [], False
    for m in mensajes[-40:]:
        if isinstance(m, dict) and m.get("role") in {"user", "assistant", "system"} and isinstance(m.get("content"), str):
            item = {"role": m["role"], "content": m["content"][:20000]}
            imgs = _imagenes(m) if m["role"] == "user" else []
            if imgs:
                hay_imagenes = True
                item["imagenes"] = imgs
            limpios.append(item)
    if not limpios or limpios[-1]["role"] != "user":
        raise ValueError("Falta el mensaje del usuario.")
    if not any(m.get("role") == "system" for m in limpios):
        limpios.insert(0, {
            "role": "system",
            "content": (
                "Eres OpenJarvis integrado en Matick Studio LM v2.0. Responde siempre en español de México (trata a Morlet como «Mi Lord»). "
                "Matick Studio LM incluye Matick Code v2.0 (`C:\\IA\\Matick Studio LM\\Matick Code.exe`, alias `matick-code`, en español mexicano) "
                "con 8 lenguajes portables (Python 3.15, Node 26, TypeScript, C# .NET 8, Java 21, SQL, PowerShell 7.7.0, CMD), "
                "sesiones SQLite, modo Plan, puntos de control `/deshacer`, subagentes, habilidades y MCP."
            ),
        })
    if hay_imagenes:
        if not _vivo("http://127.0.0.1:%d/health" % PUERTO_MOTOR):
            raise ConnectionError("OpenJarvis no está encendido.")
        if not _motor_ve():
            raise ValueError("El modelo cargado no ve imágenes. Apaga y enciende uno con visión (por ejemplo, Matick Gemma 4 E2B v4).")
        salida = []
        for m in limpios:
            imgs = m.pop("imagenes", [])
            if imgs:
                partes = [{"type": "image_url", "image_url": {"url": u}} for u in imgs]
                partes.append({"type": "text", "text": m["content"] or "Describe la imagen."})
                m = {"role": m["role"], "content": partes}
            salida.append(m)
        cuerpo = json.dumps({"model": "matick-local", "messages": salida}).encode("utf-8")
        url, via = "http://127.0.0.1:%d/v1/chat/completions" % PUERTO_MOTOR, "motor"
    else:
        cuerpo = json.dumps({"model": "matick-local", "messages": limpios}).encode("utf-8")
        url, via = "http://127.0.0.1:%d/v1/chat/completions" % PUERTO_API, "openjarvis"
    req = Request(url, data=cuerpo, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(req, timeout=600) as r:
            data = json.loads(r.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError("OpenJarvis respondió con error %s." % exc.code) from exc
    except (URLError, OSError) as exc:
        raise ConnectionError("OpenJarvis no está encendido.") from exc
    texto = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return {"texto": texto, "modelo": data.get("model", ""), "via": via}
