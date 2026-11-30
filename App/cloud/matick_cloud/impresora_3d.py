"""Gestor de impresión 3D y catálogo unificado para el HUD J.A.R.V.I.S. Mark 59.

Reúne modelos 3D reales de Blender, FreeCAD e Impresión 3D; calcula dimensiones y
tiempo estimado de impresión; conecta con OctoPrint, Moonraker/Klipper o modo
simulador local; y protege la red bloqueando destinos públicos (solo LAN/local).
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


_LOCK = threading.Lock()
_SIM_JOB: dict[str, Any] = {
    "activo": False,
    "pausado": False,
    "modelo": "",
    "archivo": "",
    "inicio_ts": 0.0,
    "duracion_sim_s": 120.0,
    "tiempo_estimado_min": 240,
    "nozzle_temp": 25.0,
    "bed_temp": 24.0,
    "progreso": 0.0,
    "estado": "Lista (Simulación Mark 59)",
}

_EXTS_3D = {".stl", ".glb", ".3mf", ".obj", ".gcode", ".step"}


def _config_path(datos_root: Path) -> Path:
    return Path(datos_root) / "configuracion" / "impresora-3d.json"


def _carpeta_impresion(raiz: Path) -> Path:
    p = Path(raiz) / "Descargas +" / "Impresion 3D"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _es_host_local_seguro(url: str) -> bool:
    """Impide SSRF: solo permite loopback, IPs privadas LAN y hostnames .local."""
    u = (url or "").strip()
    if not u:
        return True
    parsed = urlsplit(u)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def leer_config(datos_root: Path, *, ocultar_secreto: bool = True) -> dict[str, Any]:
    defaults = {
        "driver": "simulador",
        "nombre": "Impresora 3D Mark 59 (Simulador)",
        "url": "",
        "api_key": "",
        "camara_modo": "simulador",  # simulador | impresora | steren | url
        "camara_url": "",
        "slicer_auto": True,
    }
    try:
        raw = json.loads(_config_path(datos_root).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            defaults.update({k: raw[k] for k in defaults if k in raw})
    except (OSError, ValueError, TypeError):
        pass
    if ocultar_secreto:
        tiene_key = bool(str(defaults.pop("api_key", "") or "").strip())
        defaults["tiene_api_key"] = tiene_key
    return defaults


def guardar_config(datos_root: Path, patch: dict[str, Any]) -> dict[str, Any]:
    actual = leer_config(datos_root, ocultar_secreto=False)
    driver = str(patch.get("driver", actual["driver"]) or "simulador").strip().lower()
    if driver not in ("simulador", "octoprint", "moonraker", "prusalink", "custom_http"):
        raise ValueError("Driver de impresora no admitido.")
    url = str(patch.get("url", actual["url"]) or "").strip().rstrip("/")
    if url and not _es_host_local_seguro(url):
        raise ValueError("Por seguridad, la URL de la impresora debe ser una IP privada de tu LAN o .local.")
    cam_url = str(patch.get("camara_url", actual["camara_url"]) or "").strip()
    if cam_url and not _es_host_local_seguro(cam_url):
        raise ValueError("Por seguridad, la URL de la cámara debe ser una IP privada de tu LAN o .local.")
    cam_modo = str(patch.get("camara_modo", actual["camara_modo"]) or "simulador").strip().lower()
    if cam_modo not in ("simulador", "impresora", "steren", "url"):
        cam_modo = "simulador"

    actual["driver"] = driver
    actual["nombre"] = str(patch.get("nombre", actual["nombre"]) or "Impresora 3D")[:80]
    actual["url"] = url
    actual["camara_modo"] = cam_modo
    actual["camara_url"] = cam_url
    actual["slicer_auto"] = bool(patch.get("slicer_auto", actual["slicer_auto"]))
    if isinstance(patch.get("api_key"), str) and patch["api_key"].strip():
        actual["api_key"] = patch["api_key"].strip()
    elif patch.get("limpiar_api_key") is True:
        actual["api_key"] = ""

    p = _config_path(datos_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(actual, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return leer_config(datos_root, ocultar_secreto=True)


def detectar_slicer() -> dict[str, Any]:
    """Busca OrcaSlicer, PrusaSlicer o Bambu Studio instalados localmente en Windows."""
    candidatos = [
        ("OrcaSlicer", Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OrcaSlicer" / "orca-slicer.exe"),
        ("PrusaSlicer", Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Prusa3D" / "PrusaSlicer" / "prusa-slicer-console.exe"),
        ("BambuStudio", Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Bambu Studio" / "bambu-studio.exe"),
    ]
    for nombre, exe in candidatos:
        if exe.is_file():
            return {"disponible": True, "nombre": nombre, "ruta": str(exe)}
    return {"disponible": False, "nombre": "", "ruta": ""}


def estimar_impresion_3d(path: Path) -> dict[str, Any]:
    """Estima triángulos, dimensiones aproximadas y tiempo de impresión en minutos."""
    p = Path(path)
    sz_mb = round(p.stat().st_size / (1024 * 1024), 2) if p.is_file() else 0.0
    ext = p.suffix.lower()
    tris = 0
    mins = max(18, int(round(25 + sz_mb * 18)))

    if ext == ".gcode" and p.is_file():
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")[:8192]
            m_t = re.search(r";TIME:(\d+)", head)
            if m_t:
                mins = max(1, int(round(int(m_t.group(1)) / 60.0)))
        except OSError:
            pass
    elif ext == ".stl" and p.is_file() and p.stat().st_size >= 84:
        try:
            with p.open("rb") as fh:
                hdr = fh.read(84)
            if not hdr[:5].lower().startswith(b"solid"):
                tris = struct.unpack("<I", hdr[80:84])[0]
                mins = max(20, min(960, int(round(35 + (tris / 5000.0) * 14))))
            else:
                mins = max(25, min(600, int(round(30 + sz_mb * 22))))
        except (OSError, struct.error):
            pass
    elif ext == ".glb":
        mins = max(30, min(720, int(round(45 + sz_mb * 26))))

    horas = mins // 60
    rem = mins % 60
    texto = f"{horas} h {rem} min" if horas else f"{rem} min"
    filamento_g = max(8, int(round(mins * 0.42)))
    return {
        "tiempo_estimado_min": mins,
        "tiempo_texto": texto,
        "filamento_g": filamento_g,
        "triangulos": tris,
        "tamano_mb": sz_mb,
    }


def _url_proyecto_archivo(origen: str, carpeta: str, archivo: str) -> str:
    if origen == "blender":
        return f"/app/blender/{carpeta}/{archivo}"
    if origen == "freecad":
        return f"/app/freecad/{carpeta}/{archivo}"
    return f"/app/impresion3d/{archivo}"


def listar_modelos_imprimibles(raiz: Path, limite: int = 48) -> list[dict[str, Any]]:
    """Lista proyectos 3D reales de Blender, FreeCAD e Impresión 3D listos para el HUD."""
    raiz = Path(raiz).resolve()
    imp_dir = _carpeta_impresion(raiz)
    salida: list[dict[str, Any]] = []

    for origen, sub in (("blender", raiz / "Descargas +" / "Modelos 3D" / "Blender"),
                        ("freecad", raiz / "Descargas +" / "Modelos 3D" / "FreeCAD")):
        if not sub.is_dir():
            continue
        for carp in sorted(sub.iterdir(), key=lambda d: d.stat().st_mtime, reverse=True):
            if not carp.is_dir():
                continue
            archivos = {f.name: f for f in carp.iterdir() if f.is_file()}
            glbs = [f for n, f in archivos.items() if n.lower().endswith(".glb") and not n.lower().endswith("-alta.glb")]
            stls = [f for n, f in archivos.items() if n.lower().endswith(".stl")]
            gcodes = [f for n, f in archivos.items() if n.lower().endswith(".gcode")]
            if not (glbs or stls or gcodes):
                continue
            ref = stls[0] if stls else (gcodes[0] if gcodes else glbs[0])
            est = estimar_impresion_3d(ref)
            preview = next((n for n in ("vista-previa.png", "vista-frontal.png") if n in archivos), None)
            principal = glbs[0] if glbs else (stls[0] if stls else gcodes[0])
            salida.append({
                "id": f"{origen}/{carp.name}",
                "nombre": carp.name.replace("-", " ").strip()[:64],
                "carpeta": carp.name,
                "origen": origen,
                "formato": principal.suffix.lstrip(".").upper(),
                "archivo_principal_url": _url_proyecto_archivo(origen, carp.name, principal.name),
                "archivo_principal_ruta": str(principal),
                "glb_url": _url_proyecto_archivo(origen, carp.name, glbs[0].name) if glbs else "",
                "stl_url": _url_proyecto_archivo(origen, carp.name, stls[0].name) if stls else "",
                "stl_ruta": str(stls[0]) if stls else "",
                "gcode_url": _url_proyecto_archivo(origen, carp.name, gcodes[0].name) if gcodes else "",
                "preview_url": _url_proyecto_archivo(origen, carp.name, preview) if preview else "",
                "fecha": time.strftime("%Y-%m-%d %H:%M", time.localtime(carp.stat().st_mtime)),
                "mtime": carp.stat().st_mtime,
                **est,
            })
            if len(salida) >= limite:
                break

    for f in sorted(imp_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not f.is_file() or f.suffix.lower() not in _EXTS_3D:
            continue
        est = estimar_impresion_3d(f)
        url = f"/app/impresion3d/{f.name}"
        salida.append({
            "id": f"impresion3d/{f.name}",
            "nombre": f.stem.replace("-", " ").replace("_", " ").strip()[:64],
            "carpeta": "",
            "origen": "impresion3d",
            "formato": f.suffix.lstrip(".").upper(),
            "archivo_principal_url": url,
            "archivo_principal_ruta": str(f),
            "glb_url": url if f.suffix.lower() == ".glb" else "",
            "stl_url": url if f.suffix.lower() == ".stl" else "",
            "stl_ruta": str(f) if f.suffix.lower() == ".stl" else "",
            "gcode_url": url if f.suffix.lower() == ".gcode" else "",
            "preview_url": "",
            "fecha": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
            "mtime": f.stat().st_mtime,
            **est,
        })

    salida.sort(key=lambda item: float(item.get("mtime") or 0.0), reverse=True)
    return salida[:limite]


def _http_json(url: str, headers: dict[str, str] | None = None, method: str = "GET", body: dict | None = None, timeout: float = 5.0) -> dict[str, Any]:
    if not _es_host_local_seguro(url):
        raise ValueError("Host bloqueado por política LAN de Matick.")
    hdr = {"Accept": "application/json", **(headers or {})}
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        hdr["Content-Type"] = "application/json"
    req = Request(url, data=raw, headers=hdr, method=method)
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))


def _http_upload(url: str, file_path: Path, field_name: str = "file", extra_fields: dict[str, str] | None = None, headers: dict[str, str] | None = None, timeout: float = 60.0) -> dict[str, Any]:
    if not _es_host_local_seguro(url):
        raise ValueError("Host bloqueado por política LAN de Matick.")
    boundary = "----MatickMark59_" + uuid.uuid4().hex
    parts: list[bytes] = []
    for k, v in (extra_fields or {}).items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field_name}\"; filename=\"{file_path.name}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
    )
    parts.append(file_path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    payload = b"".join(parts)
    hdr = {"Content-Type": f"multipart/form-data; boundary={boundary}", **(headers or {})}
    req = Request(url, data=payload, headers=hdr, method="POST")
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read(1024 * 1024).decode("utf-8", errors="replace")
        try:
            return json.loads(raw) if raw.strip() else {"ok": True}
        except ValueError:
            return {"ok": True, "raw": raw[:300]}


def estado_impresora(raiz: Path, datos_root: Path) -> dict[str, Any]:
    """Devuelve telemetría en vivo de la impresora (simulador o OctoPrint/Moonraker)."""
    cfg = leer_config(datos_root, ocultar_secreto=False)
    driver = cfg["driver"]
    public_cfg = leer_config(datos_root, ocultar_secreto=True)
    slicer = detectar_slicer()

    if driver == "simulador" or not cfg["url"]:
        with _LOCK:
            job = dict(_SIM_JOB)
            if job["activo"] and not job["pausado"] and job["inicio_ts"] > 0:
                elapsed = max(0.0, time.time() - job["inicio_ts"])
                pct = min(100.0, round((elapsed / max(10.0, job["duracion_sim_s"])) * 100.0, 1))
                job["progreso"] = pct
                job["nozzle_temp"] = 210.0 if pct < 100.0 else 45.0
                job["bed_temp"] = 60.0 if pct < 100.0 else 32.0
                if pct >= 100.0:
                    job["activo"] = False
                    job["estado"] = "Impresión completada (Mark 59)"
                else:
                    job["estado"] = f"Imprimiendo {job['modelo']} ({pct}%)"
                _SIM_JOB.update(job)
        return {
            "conectada": True,
            "modo": "simulador",
            "config": public_cfg,
            "slicer": slicer,
            **job,
        }

    url = cfg["url"]
    headers = {}
    if cfg["api_key"]:
        headers["X-Api-Key"] = cfg["api_key"]
    try:
        if driver == "octoprint":
            pr = _http_json(url + "/api/printer", headers=headers)
            jb = _http_json(url + "/api/job", headers=headers)
            temps = pr.get("temperature") or {}
            prog = jb.get("progress") or {}
            pct = round(float(prog.get("completion") or 0.0), 1)
            return {
                "conectada": True,
                "modo": "octoprint",
                "config": public_cfg,
                "slicer": slicer,
                "activo": str(jb.get("state") or "").lower() in ("printing", "paused"),
                "pausado": str(jb.get("state") or "").lower() == "paused",
                "estado": str(jb.get("state") or "Lista"),
                "modelo": str(((jb.get("job") or {}).get("file") or {}).get("name") or ""),
                "progreso": pct,
                "nozzle_temp": float((temps.get("tool0") or {}).get("actual") or 0.0),
                "bed_temp": float((temps.get("bed") or {}).get("actual") or 0.0),
                "tiempo_estimado_min": max(0, int((prog.get("printTimeLeft") or 0) // 60)),
            }
        if driver == "moonraker":
            q = _http_json(url + "/printer/objects/query?heater_bed&extruder&print_stats&display_status", headers=headers)
            st = ((q.get("result") or {}).get("status") or {})
            ps = st.get("print_stats") or {}
            ds = st.get("display_status") or {}
            ext = st.get("extruder") or {}
            bed = st.get("heater_bed") or {}
            estado_ps = str(ps.get("state") or "standby")
            return {
                "conectada": True,
                "modo": "moonraker",
                "config": public_cfg,
                "slicer": slicer,
                "activo": estado_ps in ("printing", "paused"),
                "pausado": estado_ps == "paused",
                "estado": estado_ps.capitalize(),
                "modelo": str(ps.get("filename") or ""),
                "progreso": round(float(ds.get("progress") or 0.0) * 100.0, 1),
                "nozzle_temp": round(float(ext.get("temperature") or 0.0), 1),
                "bed_temp": round(float(bed.get("temperature") or 0.0), 1),
                "tiempo_estimado_min": 0,
            }
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "conectada": False,
            "modo": driver,
            "config": public_cfg,
            "slicer": slicer,
            "activo": False,
            "pausado": False,
            "estado": f"Sin conexión: {str(exc)[:100]}",
            "progreso": 0.0,
            "nozzle_temp": 0.0,
            "bed_temp": 0.0,
            "tiempo_estimado_min": 0,
        }
    return {"conectada": False, "modo": driver, "config": public_cfg, "slicer": slicer, "estado": "Pendiente"}


def iniciar_impresion(raiz: Path, datos_root: Path, modelo_id: str) -> dict[str, Any]:
    """Prepara el archivo imprimible (.gcode/.stl/.3mf/.glb) y dispara la orden de impresión."""
    modelos = listar_modelos_imprimibles(raiz, limite=80)
    elegido = next((m for m in modelos if m["id"] == modelo_id), None)
    if not elegido:
        raise ValueError("No encontré ese modelo 3D en tu biblioteca local.")

    ruta_str = elegido.get("gcode_url") and (Path(elegido["archivo_principal_ruta"]).parent / Path(elegido["gcode_url"]).name)
    if elegido.get("stl_ruta") and Path(elegido["stl_ruta"]).is_file():
        archivo = Path(elegido["stl_ruta"])
    else:
        archivo = Path(elegido["archivo_principal_ruta"])
    if isinstance(ruta_str, Path) and ruta_str.is_file():
        archivo = ruta_str

    if not archivo.is_file():
        raise FileNotFoundError("El archivo 3D seleccionado ya no está en disco.")

    cola_dir = _carpeta_impresion(raiz) / "Cola"
    cola_dir.mkdir(parents=True, exist_ok=True)
    destino = cola_dir / archivo.name
    if archivo.resolve() != destino.resolve():
        shutil.copy2(archivo, destino)

    cfg = leer_config(datos_root, ocultar_secreto=False)
    driver = cfg["driver"]
    tiempo_min = int(elegido.get("tiempo_estimado_min") or 120)

    if driver == "simulador" or not cfg["url"]:
        with _LOCK:
            _SIM_JOB.update({
                "activo": True,
                "pausado": False,
                "modelo": elegido["nombre"],
                "archivo": destino.name,
                "inicio_ts": time.time(),
                "duracion_sim_s": 120.0,
                "tiempo_estimado_min": tiempo_min,
                "nozzle_temp": 210.0,
                "bed_temp": 60.0,
                "progreso": 1.0,
                "estado": f"Imprimiendo {elegido['nombre']} (Simulación Mark 59)",
            })
        return {
            "ok": True,
            "modo": "simulador",
            "archivo": str(destino),
            "tiempo_texto": elegido.get("tiempo_texto") or f"{tiempo_min} min",
            "mensaje": f"Impresión iniciada en Simulador Mark 59: {elegido['nombre']} (estimado {elegido.get('tiempo_texto')}).",
        }

    headers = {"X-Api-Key": cfg["api_key"]} if cfg["api_key"] else {}
    if driver == "octoprint":
        _http_upload(
            cfg["url"] + "/api/files/local",
            destino,
            field_name="file",
            extra_fields={"select": "true", "print": "true"},
            headers=headers,
        )
        return {
            "ok": True,
            "modo": "octoprint",
            "archivo": destino.name,
            "tiempo_texto": elegido.get("tiempo_texto"),
            "mensaje": f"Enviado a OctoPrint e iniciando impresión: {destino.name}.",
        }
    if driver == "moonraker":
        _http_upload(
            cfg["url"] + "/server/files/upload",
            destino,
            field_name="file",
            extra_fields={"print": "true"},
            headers=headers,
        )
        return {
            "ok": True,
            "modo": "moonraker",
            "archivo": destino.name,
            "tiempo_texto": elegido.get("tiempo_texto"),
            "mensaje": f"Enviado a Moonraker/Klipper: {destino.name}.",
        }
    raise ValueError(f"El driver «{driver}» requiere guardar el archivo manualmente desde {destino}.")


def controlar_impresora(datos_root: Path, accion: str) -> dict[str, Any]:
    """Pausa, reanuda o cancela la impresión activa."""
    act = (accion or "").strip().lower()
    cfg = leer_config(datos_root, ocultar_secreto=False)
    driver = cfg["driver"]
    if driver == "simulador" or not cfg["url"]:
        with _LOCK:
            if act == "pausar":
                _SIM_JOB["pausado"] = True
                _SIM_JOB["estado"] = "Pausada (Simulación Mark 59)"
            elif act == "reanudar":
                _SIM_JOB["pausado"] = False
                _SIM_JOB["estado"] = f"Imprimiendo {_SIM_JOB['modelo']}"
            elif act == "cancelar":
                _SIM_JOB["activo"] = False
                _SIM_JOB["pausado"] = False
                _SIM_JOB["progreso"] = 0.0
                _SIM_JOB["estado"] = "Cancelada · Lista"
        return {"ok": True, "estado": _SIM_JOB["estado"]}

    headers = {"X-Api-Key": cfg["api_key"]} if cfg["api_key"] else {}
    if driver == "octoprint":
        cmd_map = {"pausar": ("pause", "pause"), "reanudar": ("pause", "resume"), "cancelar": ("cancel", None)}
        if act not in cmd_map:
            raise ValueError("Acción no válida")
        cmd, sub = cmd_map[act]
        body = {"command": cmd, **({"action": sub} if sub else {})}
        _http_json(cfg["url"] + "/api/job", headers=headers, method="POST", body=body)
        return {"ok": True, "estado": act}
    if driver == "moonraker":
        ep_map = {"pausar": "/printer/print/pause", "reanudar": "/printer/print/resume", "cancelar": "/printer/print/cancel"}
        if act not in ep_map:
            raise ValueError("Acción no válida")
        _http_json(cfg["url"] + ep_map[act], headers=headers, method="POST", body={})
        return {"ok": True, "estado": act}
    raise ValueError("Driver no soporta control remoto.")
