"""Panel de la ciudad (CDMX) con datos abiertos y públicos: clima, calidad del aire, Ecobici y sismos.

Fuentes (todas de solo lectura y sin llave):
- Clima y calidad del aire: Open-Meteo (modelo; no son las estaciones oficiales SIMAT/RAMA).
- Ecobici: GBFS oficial de la CDMX (gbfs.mex.lyftbikes.com).
- Sismos: USGS (últimos 7 días, magnitud 3.5 o más, hasta 500 km). No sustituye la alerta sísmica oficial (SASMEX).
No rastrea personas ni usa cámaras del C5: eso es solo para autoridades.
"""
from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ZOCALO = {"lat": 19.4326, "lon": -99.1332, "etiqueta": "Zócalo, Ciudad de México"}
_AGENTE = "Mozilla/5.0 (compatible; asistente-local)"
_GBFS = "https://gbfs.mex.lyftbikes.com/gbfs/en/"
_cache: dict[str, tuple[float, Any]] = {}


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", str(t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _json(url: str, espera: float = 15, ttl: float = 0) -> Any:
    visto = _cache.get(url)
    if visto and time.time() - visto[0] < ttl:
        return visto[1]
    with urlopen(Request(url, headers={"User-Agent": _AGENTE, "Accept": "application/json"}), timeout=espera) as r:
        datos = json.loads(r.read(4_000_000).decode("utf-8"))
    if ttl:
        _cache[url] = (time.time(), datos)
    return datos


def _km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    p = math.pi / 180
    h = (math.sin((b_lat - a_lat) * p / 2) ** 2
         + math.cos(a_lat * p) * math.cos(b_lat * p) * math.sin((b_lon - a_lon) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


_CODIGOS = {0: "despejado", 1: "casi despejado", 2: "parcialmente nublado", 3: "nublado", 45: "niebla", 48: "niebla con escarcha",
            51: "llovizna ligera", 53: "llovizna", 55: "llovizna fuerte", 61: "lluvia ligera", 63: "lluvia", 65: "lluvia fuerte",
            80: "chubascos ligeros", 81: "chubascos", 82: "chubascos fuertes", 95: "tormenta", 96: "tormenta con granizo",
            99: "tormenta con granizo fuerte"}


def _clima(c: dict[str, Any]) -> str:
    d = _json("https://api.open-meteo.com/v1/forecast?" + urlencode({
        "latitude": c["lat"], "longitude": c["lon"], "timezone": "America/Mexico_City",
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,wind_speed_10m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max", "forecast_days": 1}), ttl=300)
    a, dia = d["current"], d.get("daily", {})
    txt = "🌤️ **Clima:** %s, %.0f °C (sensación %.0f °C), humedad %s %%, viento %.0f km/h" % (
        _CODIGOS.get(a.get("weather_code"), "variable"), a["temperature_2m"], a["apparent_temperature"],
        a["relative_humidity_2m"], a["wind_speed_10m"])
    if dia.get("temperature_2m_max"):
        txt += ". Hoy: mín. %.0f °C, máx. %.0f °C, prob. de lluvia %s %%" % (
            dia["temperature_2m_min"][0], dia["temperature_2m_max"][0], dia["precipitation_probability_max"][0])
    return txt + "."


def _nivel_aqi(v: float) -> str:
    for tope, nombre in ((50, "buena"), (100, "moderada"), (150, "dañina para grupos sensibles"), (200, "dañina"),
                         (300, "muy dañina")):
        if v <= tope:
            return nombre
    return "peligrosa"


def _aire(c: dict[str, Any]) -> str:
    d = _json("https://air-quality-api.open-meteo.com/v1/air-quality?" + urlencode({
        "latitude": c["lat"], "longitude": c["lon"], "current": "us_aqi,pm2_5,pm10,ozone"}), ttl=600)
    a = d["current"]
    if a.get("us_aqi") is None:
        return "🌫️ **Calidad del aire:** sin dato en este momento."
    return ("🌫️ **Calidad del aire:** %s (índice US AQI %.0f). PM2.5 %.0f µg/m³, PM10 %.0f µg/m³, ozono %.0f µg/m³. "
            "Es una estimación de modelo; para contingencias ambientales consulta aire.cdmx.gob.mx." % (
                _nivel_aqi(a["us_aqi"]), a["us_aqi"], a["pm2_5"], a["pm10"], a["ozone"]))


def _ecobici(c: dict[str, Any]) -> str:
    info = _json(_GBFS + "station_information.json", ttl=3600)["data"]["stations"]
    est = {s["station_id"]: s for s in _json(_GBFS + "station_status.json", ttl=20)["data"]["stations"]}
    total_b = sum(s.get("num_bikes_available", 0) for s in est.values() if s.get("is_renting"))
    activas = sum(1 for s in est.values() if s.get("is_renting"))
    cerca = sorted(info, key=lambda s: _km(c["lat"], c["lon"], s["lat"], s["lon"]))
    filas = []
    for s in cerca:
        e = est.get(s["station_id"])
        if not e or not e.get("is_renting"):
            continue
        d = _km(c["lat"], c["lon"], s["lat"], s["lon"])
        filas.append("  - %s · %d bicis y %d lugares libres · a %s" % (
            str(s.get("name", "estación")).strip(), e["num_bikes_available"], e["num_docks_available"],
            ("%.0f m" % (d * 1000)) if d < 1 else ("%.1f km" % d)))
        if len(filas) == 3:
            break
    txt = "🚲 **Ecobici:** %d estaciones activas y %s bicis disponibles en toda la red." % (activas, format(total_b, ","))
    if filas:
        txt += " Las más cercanas a %s:\n%s" % (c["etiqueta"], "\n".join(filas))
    return txt


def _sismos(c: dict[str, Any]) -> str:
    desde = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    d = _json("https://earthquake.usgs.gov/fdsnws/event/1/query?" + urlencode({
        "format": "geojson", "latitude": c["lat"], "longitude": c["lon"], "maxradiuskm": 500, "minmagnitude": 3.5,
        "starttime": desde, "orderby": "time", "limit": 3}), ttl=300)
    ev = d.get("features", [])
    if not ev:
        return "🌎 **Sismos:** ninguno de magnitud 3.5 o más en 500 km durante los últimos 7 días (USGS)."
    filas = []
    for f in ev:
        p, lon_lat = f["properties"], f["geometry"]["coordinates"]
        hora = datetime.fromtimestamp(p["time"] / 1000, timezone(timedelta(hours=-6))).strftime("%d/%m %H:%M")
        filas.append("  - M %.1f · %s · %s · a %.0f km" % (p["mag"], p.get("place", "—"), hora,
                                                         _km(c["lat"], c["lon"], lon_lat[1], lon_lat[0])))
    return "🌎 **Sismos recientes (USGS, 500 km, últimos 7 días):**\n" + "\n".join(filas)


_PARTES = {"clima": _clima, "aire": _aire, "ecobici": _ecobici, "sismos": _sismos}


def ciudad(zona: str = "", partes: str = "", permitir_ubicacion: bool = False) -> str:
    """Resumen de la ciudad. zona vacía = Zócalo de la CDMX; «aquí» usa la ubicación de la PC si se permite."""
    c = dict(ZOCALO)
    z = _norm(zona).strip(" .,;:?!")
    if z and not re.fullmatch(r"(cdmx|ciudad de mexico|df|d f|mexico|la ciudad|zocalo|centro)", z):
        try:
            from . import ojo_de_dios
            c = ojo_de_dios._centro(zona, permitir_ubicacion)
        except Exception:  # noqa: BLE001 - si no se ubica la zona se usa el centro de la CDMX y se avisa
            c = dict(ZOCALO)
            c["etiqueta"] += " (no pude ubicar «%s»)" % str(zona)[:40]
    elegidas = [p for p in _PARTES if p in _norm(partes)] or list(_PARTES)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futuros = {p: pool.submit(_PARTES[p], c) for p in elegidas}
    lineas = []
    for p in elegidas:
        try:
            lineas.append(futuros[p].result())
        except Exception as exc:  # noqa: BLE001 - una fuente caída no tumba el resto
            lineas.append("⚠️ **%s:** esta fuente no respondió (%s)." % (p.capitalize(), type(exc).__name__))
    cab = "**La ciudad ahora · %s** (%s)" % (c["etiqueta"], time.strftime("%H:%M"))
    pie = ("\n\n_Datos abiertos y públicos (Open-Meteo, Ecobici GBFS, USGS). Las cámaras, placas y botones de auxilio del C5 "
           "son solo para autoridades y no se consultan._")
    return cab + "\n\n" + "\n\n".join(lineas) + pie


_RX = re.compile(r"\b(como esta (la ciudad|el clima|el aire)|panel de la ciudad|resumen de la ciudad|estado de la ciudad|"
                 r"que tal (el clima|el aire)|calidad del aire|contaminacion|ecobici\w*|bicis? (disponibles|cerca)|"
                 r"clima (en|de|hoy|ahora)|temperatura (en|de|hoy|ahora)|va a llover|(hubo|ha habido|hay) (algun )?(temblor|sismo)|"
                 r"temblores? (recientes|hoy)|sismos? (recientes|hoy))\b")


def detectar(texto: str) -> dict[str, Any] | None:
    n = _norm(texto)
    if not _RX.search(n):
        return None
    partes = [p for p, rx in (("clima", r"clima|temperatura|llover|calor|frio"), ("aire", r"aire|contaminacion"),
                              ("ecobici", r"ecobici|bici"), ("sismos", r"temblor|sismo")) if re.search(rx, n)]
    m = re.search(r"\b(?:en|de|para)\s+(?:la\s+|el\s+)?([a-z][a-z .]{2,40}?)(?:\s+(?:hoy|ahora|ya)\b|[?.!,]|$)", n)
    zona = ""
    if m and not re.fullmatch(r"(clima|aire|ecobici|temblores?|sismos?|ciudad|calidad|contaminacion)", m.group(1).strip()):
        zona = m.group(1).strip()
    if re.search(r"\b(aqui|aca|donde estoy|mi zona)\b", n):
        zona = "aquí"
    return {"tipo": "ciudad", "zona": zona, "partes": ",".join(partes)}
