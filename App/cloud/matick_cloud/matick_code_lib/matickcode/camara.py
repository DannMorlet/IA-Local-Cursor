"""Acceso seguro de Matick Code a la cámara de seguridad local (telemetría 3D, capturas y API loopback).

Nunca lee ni expone `camara-steren.json`, contraseñas ni tokens de sesión.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def raiz_matick() -> Path:
    env_home = os.environ.get("MATICK_CODE_HOME", "").strip()
    if env_home and Path(env_home).is_dir():
        return Path(env_home).resolve()
    return Path(__file__).resolve().parents[4]


def datos_camara() -> Path:
    return raiz_matick() / "datos" / "camara"


def _leer_json(ruta: Path, defecto: Any) -> Any:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def posicion() -> dict[str, Any]:
    """Devuelve coordenadas 3D/esféricas (x, y, z, altitud, latitud, acimut) y calibración PTZ."""
    dc = datos_camara()
    pos = _leer_json(dc / "posicion.json", {})
    cal = _leer_json(dc / "calibracion.json", {})
    if not isinstance(pos, dict):
        pos = {}
    if not isinstance(cal, dict):
        cal = {}
    return {
        "x": pos.get("x", 0.0),
        "y": pos.get("y", 0.0),
        "z": pos.get("z", 0.0),
        "altitud": pos.get("altitud", 0.0),
        "altitud_deg": pos.get("altitud_deg", 0.0),
        "latitud": pos.get("latitud", 0.0),
        "acimut": pos.get("acimut", 0.0),
        "distancia_m": pos.get("distancia_m", 2.5),
        "vel_pan_deg_s": cal.get("vel_pan_deg_s", pos.get("vel_pan_deg_s", 72.0)),
        "vel_tilt_deg_s": cal.get("vel_tilt_deg_s", pos.get("vel_tilt_deg_s", 45.0)),
        "latencia_s": cal.get("latencia_s", pos.get("latencia_s", 0.52)),
        "posiciones_recordadas": pos.get("posiciones_recordadas", 0),
        "anclas": pos.get("anclas", {}),
        "ultimas_posiciones": pos.get("ultimas_posiciones", [])[-8:],
    }


def recuerdos(limite: int = 15) -> list[dict[str, Any]]:
    """Lista los últimos recuerdos visuales sin exponer vectores crudos."""
    mem = _leer_json(datos_camara() / "memoria-camara.json", [])
    if not isinstance(mem, list):
        return []
    out = []
    for m in mem[-max(1, min(50, int(limite))):]:
        if isinstance(m, dict):
            out.append({k: v for k, v in m.items() if k != "vec"})
    return out


def ultima_captura() -> Path | None:
    p = datos_camara() / "ultima_vista.jpg"
    return p if p.is_file() else None


def capturar_estado_imagen(jpg_bytes: bytes) -> Path:
    """Guarda `ultima_vista.jpg` rotando la anterior a `previa_vista.jpg`."""
    dc = datos_camara()
    dc.mkdir(parents=True, exist_ok=True)
    ult = dc / "ultima_vista.jpg"
    prev = dc / "previa_vista.jpg"
    if ult.is_file():
        try:
            prev.write_bytes(ult.read_bytes())
        except OSError:
            pass
    tmp = dc / "ultima_vista.tmp"
    tmp.write_bytes(jpg_bytes)
    tmp.replace(ult)
    return ult


def analizar_captura(ruta: str | Path | None = None) -> dict[str, Any]:
    """Analiza brillo, contraste, porcentaje oscuro, zona superior vs inferior y cambio contra previa_vista."""
    from PIL import Image, ImageChops, ImageStat

    p = Path(ruta) if ruta else ultima_captura()
    if p is None or not p.is_file():
        raise FileNotFoundError("No hay captura reciente en datos/camara/ultima_vista.jpg")
    im = Image.open(p).convert("L")
    w, h = im.size
    st = ImageStat.Stat(im)
    hist = im.histogram()
    total_px = max(1, w * h)
    oscuras = sum(hist[:40]) / total_px * 100.0
    st_sup = ImageStat.Stat(im.crop((0, 0, w, max(1, h // 2))))
    st_inf = ImageStat.Stat(im.crop((0, h // 2, w, h)))
    info: dict[str, Any] = {
        "archivo": str(p),
        "ancho": w,
        "alto": h,
        "brillo_medio": round(st.mean[0], 2),
        "contraste_std": round(st.stddev[0], 2),
        "oscuridad_pct": round(oscuras, 1),
        "brillo_superior": round(st_sup.mean[0], 2),
        "brillo_inferior": round(st_inf.mean[0], 2),
    }
    prev = datos_camara() / "previa_vista.jpg"
    if prev.is_file() and Path(p).resolve() == (datos_camara() / "ultima_vista.jpg").resolve():
        try:
            p_im = Image.open(prev).convert("L").resize((w, h), Image.Resampling.BILINEAR)
            dif = ImageChops.difference(im, p_im)
            info["cambio_medio_vs_previa"] = round(ImageStat.Stat(dif).mean[0], 2)
        except OSError:
            pass
    return info


def puerto_local() -> int:
    try:
        return int((raiz_matick() / "datos" / "estado" / "cloud-port.txt").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 8787


def ejecutar_camara(accion: str = "estado", **kwargs: Any) -> dict[str, Any]:
    """Invoca POST /v1/camara en localhost (estado, mover, probar, seguir_movimiento, seguirme, barrido_360, ir_posicion, parar)."""
    base = f"http://127.0.0.1:{puerto_local()}"
    with urllib.request.urlopen(base + "/app/session.json", timeout=4) as r:
        tok = json.loads(r.read().decode("utf-8")).get("token", "")
    if not tok:
        raise RuntimeError("No se obtuvo sesión local de Matick en localhost.")
    cuerpo = {"accion": str(accion), **kwargs}
    req = urllib.request.Request(
        base + "/v1/camara",
        data=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_txt = exc.read().decode("utf-8", "replace")[:250]
        raise RuntimeError(f"Error HTTP {exc.code}: {err_txt}") from None
    foto = res.pop("foto", None)
    if isinstance(foto, str) and "base64," in foto:
        try:
            raw = base64.b64decode(foto.split("base64,", 1)[1])
            ruta = capturar_estado_imagen(raw)
            res["captura_guardada"] = str(ruta)
            res["bytes"] = len(raw)
        except (ValueError, OSError):
            pass
    return res
