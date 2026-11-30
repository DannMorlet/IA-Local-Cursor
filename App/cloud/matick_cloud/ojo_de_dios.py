"""Matick usa Ojo de Dios (God's Eye View, de Bilawal Sidhu, licencia MIT) para cámaras públicas y vuelos en vivo.

Ojo de Dios vive en C:\\IA\\Ojo de Dios y no se modifica: Matick solo lo enciende en segundo plano si está apagado
y le pregunta por su servidor local (http://localhost:4173/mcp), el mismo que usan Claude y Codex.

- Cámaras: herramienta find_cctv_cameras de Ojo de Dios; el enlace de imagen es /api/cctv/frame/<id>.
- Vuelos: aircraft_in_area / find_aircraft / get_aircraft_info (OpenSky Network, adsb.lol y adsbdb).
- El buscador de lugares de Ojo de Dios viene apagado (NOMINATIM), así que la zona se ubica con Photon, el mismo
  servicio público que usa su página, y Open-Meteo como respaldo. Solo se envía el nombre del lugar.
- «Aquí cerca» usa la ubicación de Windows redondeada a 2 decimales (~1 km); nunca sale a servicios de fuera.

Todo es de solo lectura. Lo que se responde sale de datos reales; si algo no está disponible, se dice.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from . import ciudad_mx, envivo

RAIZ_MATICK = Path(__file__).resolve().parents[3]
RAIZ_OJO = Path(r"C:\IA\Ojo de Dios")  # misma ruta fija que usa el botón Ojo de Dios
BASE = "http://localhost:4173"
_AGENTE = "Mozilla/5.0 (compatible; asistente-local)"  # sin datos de la persona ni del proyecto
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_lock_arranque = threading.Lock()
contexto = threading.local()  # contexto.ubicacion = True solo cuando pregunta la persona en esta PC
_cache_lugares: dict[str, dict[str, Any]] = {}
_RUMBOS = ("norte", "noreste", "este", "sureste", "sur", "suroeste", "oeste", "noroeste")
_AEROLINEAS = {
    "AMX": "Aeroméxico", "SLI": "Aeroméxico Connect", "VOI": "Volaris", "VIV": "Viva", "MXA": "Mexicana", "TAO": "Aeromar",
    "ESF": "Estafeta", "MAA": "Mas Air", "AAL": "American Airlines", "UAL": "United", "DAL": "Delta", "SWA": "Southwest",
    "JBU": "JetBlue", "ASA": "Alaska Airlines", "NKS": "Spirit", "FFT": "Frontier", "ACA": "Air Canada", "WJA": "WestJet",
    "FDX": "FedEx", "UPS": "UPS", "GTI": "Atlas Air", "IBE": "Iberia", "AEA": "Air Europa", "AFR": "Air France", "KLM": "KLM",
    "DLH": "Lufthansa", "BAW": "British Airways", "THY": "Turkish Airlines", "UAE": "Emirates", "CMP": "Copa Airlines",
    "AVA": "Avianca", "LAN": "LATAM", "TAM": "LATAM Brasil", "ARG": "Aerolíneas Argentinas", "ANA": "ANA", "JAL": "Japan Airlines",
    "CCA": "Air China", "CSN": "China Southern", "CLX": "Cargolux", "QTR": "Qatar Airways", "ETD": "Etihad",
}
# Código de dos letras que la gente dice («AM 669») → designador que transmite el avión («AMX669»).
_IATA = {"AM": "AMX", "5D": "SLI", "Y4": "VOI", "VB": "VIV", "XN": "MXA", "AA": "AAL", "UA": "UAL", "DL": "DAL", "WN": "SWA",
         "B6": "JBU", "AS": "ASA", "NK": "NKS", "F9": "FFT", "AC": "ACA", "WS": "WJA", "IB": "IBE", "UX": "AEA", "AF": "AFR",
         "KL": "KLM", "LH": "DLH", "BA": "BAW", "TK": "THY", "EK": "UAE", "CM": "CMP", "AV": "AVA", "LA": "LAN", "NH": "ANA",
         "JL": "JAL", "QR": "QTR", "FX": "FDX", "5X": "UPS"}


# Lo que el modelo debe saber cuando le preguntan por Ojo de Dios sin pedir todavía una cámara o un vuelo.
NOTA = ("\nSobre Ojo de Dios (dato real de esta copia de Matick): es God's Eye View, un mapa 3D del mundo con datos públicos en vivo, "
        "instalado en C:\\IA\\Ojo de Dios; el botón del ojo en la barra lateral abre el mapa completo. Matick lo usa solo: "
        "si la persona escribe «mándame el link de una cámara en <zona>» responde con el enlace a la imagen en vivo de cámaras "
        "públicas de esa zona, y con «vuelos aquí cerca», «vuelos cerca de <zona>» o «dónde va el vuelo AMX669» dice cuál avión es, "
        "dónde está, cómo se mueve y hacia dónde va. Con «sigue al vuelo AMX669» (o «sigue al primero») lo rastrea cada minuto y "
        "avisa cuando desciende o aterriza; «cómo va el rastreo» y «deja de seguir al vuelo» lo consultan y lo sueltan. "
        "Solo usa datos públicos: no rastrea personas, celulares ni cámaras privadas. Además da el panel de la ciudad (clima, calidad del aire, Ecobici y sismos de la CDMX) con «cómo está la ciudad». Funciona en Chat y en Trabajo. Límites: su catálogo de cámaras no trae ninguna "
        "de México (cubre EUA, Canadá, Reino Unido, países nórdicos, Cataluña, Japón, Taiwán, Hong Kong y Australia) y los enlaces "
        "de Ojo de Dios solo abren en esta PC. No inventes cámaras ni vuelos: pide a la persona que lo escriba así.\n")


class OjoError(RuntimeError):
    """Algo real impidió responder; el texto ya está listo para mostrarse en el chat."""


# ------------------------------------------------------------------ utilidades
def _norm(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", (texto or "").casefold())
    return "".join(c for c in texto if not unicodedata.combining(c))


def _http(url: str, cuerpo: dict | None = None, espera: float = 20, leer: int | None = None,
          acepta: str = "application/json, text/event-stream") -> tuple[int, str, bytes]:
    datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
    cab = {"User-Agent": _AGENTE, "Accept": acepta}
    if datos is not None:
        cab["Content-Type"] = "application/json"
    with urlopen(Request(url, data=datos, headers=cab), timeout=espera) as r:  # noqa: S310 - URLs fijas de este módulo
        return r.status, r.headers.get("Content-Type", ""), r.read(leer) if leer else r.read()


def _km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    r = math.radians
    h = math.sin(r(b_lat - a_lat) / 2) ** 2 + math.cos(r(a_lat)) * math.cos(r(b_lat)) * math.sin(r(b_lon - a_lon) / 2) ** 2
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


def _rumbo_entre(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    r = math.radians
    y = math.sin(r(b_lon - a_lon)) * math.cos(r(b_lat))
    x = math.cos(r(a_lat)) * math.sin(r(b_lat)) - math.sin(r(a_lat)) * math.cos(r(b_lat)) * math.cos(r(b_lon - a_lon))
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _cardinal(grados: float) -> str:
    return _RUMBOS[int(((grados % 360) + 22.5) // 45) % 8]


def _miles(n: float) -> str:
    return f"{n:,.0f}"


def _hora_local(iso: str | None) -> str:
    try:
        t = time.strptime(str(iso)[:19], "%Y-%m-%dT%H:%M:%S")
        import calendar
        return time.strftime("%H:%M", time.localtime(calendar.timegm(t)))
    except (ValueError, TypeError):
        return ""


def _limpio(texto: Any, tope: int = 90) -> str:
    return re.sub(r"[\s\[\]*`]+", " ", str(texto or "")).strip()[:tope]


# ------------------------------------------------------------------ encender y consultar Ojo de Dios
def instalado() -> bool:
    return (RAIZ_OJO / "node_modules" / "vite" / "bin" / "vite.js").is_file()


def _vivo(espera: float = 2.5) -> bool:
    try:
        # Vite solo entrega la página si se pide HTML; con otro Accept contesta 404.
        _estado, _tipo, cuerpo = _http(BASE + "/", espera=espera, leer=8000, acepta="text/html")
        return b"god" in cuerpo.lower()
    except (OSError, ValueError):
        return False


def _node() -> str | None:
    propio = RAIZ_MATICK / "runtime" / "node" / "node.exe"
    return str(propio) if propio.is_file() else shutil.which("node")


def asegurar(avisar: Callable[[str], None] | None = None) -> bool:
    """Deja Ojo de Dios respondiendo en el puerto 4173. Devuelve True si hubo que encenderlo."""
    if _vivo():
        return False
    with _lock_arranque:
        if _vivo():
            return False
        if not instalado():
            raise OjoError("No encontré Ojo de Dios instalado en C:\\IA\\Ojo de Dios (falta node_modules\\vite). "
                           "Ábrelo una vez con su acceso directo o reinstálalo.")
        node = _node()
        if not node:
            raise OjoError("No encontré Node.js para encender Ojo de Dios (ni en runtime\\node de Matick ni en el PATH).")
        if avisar:
            avisar("Enciendo Ojo de Dios en segundo plano…")
        registro = RAIZ_MATICK / "datos" / "registros" / "ojo-de-dios.log"
        try:
            registro.parent.mkdir(parents=True, exist_ok=True)
            with open(registro, "ab") as salida:
                subprocess.Popen([node, str(RAIZ_OJO / "node_modules" / "vite" / "bin" / "vite.js"), "--strictPort"],
                                 cwd=str(RAIZ_OJO), stdin=subprocess.DEVNULL, stdout=salida, stderr=salida,
                                 creationflags=_SIN_VENTANA | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except OSError as exc:
            raise OjoError("No pude encender Ojo de Dios: %s" % str(exc)[:200]) from exc
        limite = time.monotonic() + 60
        while time.monotonic() < limite:
            time.sleep(1)
            if _vivo():
                envivo.registrar("aviso", "Ojo de Dios encendido en segundo plano (puerto 4173).")
                return True
        raise OjoError("Encendí Ojo de Dios pero no respondió en 60 s en el puerto 4173. Revisa datos\\registros\\ojo-de-dios.log "
                       "(si otro programa ocupa el puerto 4173, ciérralo).")


def _mcp(herramienta: str, argumentos: dict[str, Any], espera: float = 60) -> dict[str, Any]:
    """Llama una herramienta del servidor MCP local de Ojo de Dios y devuelve sus datos."""
    try:
        _estado, _tipo, cuerpo = _http(BASE + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                         "params": {"name": herramienta, "arguments": argumentos}}, espera)
        r = json.loads(cuerpo.decode("utf-8"))
    except HTTPError as exc:
        raise OjoError("Ojo de Dios rechazó la consulta %s (HTTP %d)." % (herramienta, exc.code)) from exc
    except (URLError, OSError, ValueError) as exc:
        raise OjoError("Ojo de Dios no contestó la consulta %s: %s" % (herramienta, str(exc)[:160])) from exc
    res = r.get("result") or {}
    if r.get("error") or res.get("isError"):
        detalle = (r.get("error") or {}).get("message") or " ".join(
            c.get("text", "") for c in res.get("content") or [] if isinstance(c, dict))
        raise OjoError("Ojo de Dios no pudo responder %s: %s" % (herramienta, _limpio(detalle, 200) or "sin detalle"))
    datos = res.get("structuredContent")
    return datos if isinstance(datos, dict) else {}


def _enlace_vista(lat: float, lon: float, altitud_m: float, capas: list[str], seguir: str = "") -> str:
    args: dict[str, Any] = {"camera": {"lat": lat, "lon": lon, "altitude_m": altitud_m}, "layers": capas}
    if seguir:
        args["follow"] = {"kind": "aircraft", "id": seguir}
    try:
        url = str(_mcp("show_in_gods_eye_view", args, 15).get("url") or "")
    except OjoError:
        return ""
    return url if url.startswith(BASE) and not re.search(r"[\s()]", url) else ""


# ------------------------------------------------------------------ dónde: lugar por nombre o «aquí»
def _radio_por_tipo(p: dict[str, Any]) -> float:
    return {"house": 1.5, "street": 1.5, "locality": 3, "district": 5, "city": 12, "county": 30, "state": 150,
            "country": 600}.get(str(p.get("type")), 6)


def _photon(zona: str) -> dict[str, Any] | None:
    """Photon: el buscador público que usa la propia página de Ojo de Dios. Entiende colonias, calles y ciudades."""
    _e, _t, cuerpo = _http("https://photon.komoot.io/api/?" + urlencode({"q": zona, "limit": 8}), espera=12)
    rasgos = [f for f in json.loads(cuerpo.decode("utf-8")).get("features") or [] if isinstance(f, dict)]
    # Primero lugares (no tiendas ni estaciones). Un nombre suelto y ambiguo («Polanco», «Condesa») se toma primero en
    # México; con ciudad o país escritos («Polanco, Cantabria») manda lo que escribió la persona.
    ambiguo = "," not in zona
    rasgos.sort(key=lambda f: ((f.get("properties") or {}).get("osm_key") not in ("place", "boundary"),
                               ambiguo and (f.get("properties") or {}).get("countrycode") != "MX"))
    if not rasgos:
        return None
    p = rasgos[0].get("properties") or {}
    lon, lat = rasgos[0]["geometry"]["coordinates"][:2]
    radio = _radio_por_tipo(p)
    ext = p.get("extent")
    if isinstance(ext, list) and len(ext) == 4:
        radio = max(1.0, _km(ext[3], ext[0], ext[1], ext[2]) / 2)
    vistos: list[str] = []
    for x in (p.get("name"), p.get("city") or p.get("county"), p.get("state"), p.get("country")):
        if x and str(x) not in vistos:
            vistos.append(str(x))
    return {"lat": float(lat), "lon": float(lon), "etiqueta": _limpio(", ".join(vistos) or zona, 110), "radio_km": radio}


def _open_meteo(zona: str) -> dict[str, Any] | None:
    """Open-Meteo: ciudades y pueblos, con nombres en español («Londres») y ordenados por tamaño."""
    _e, _t, cuerpo = _http("https://geocoding-api.open-meteo.com/v1/search?" +
                           urlencode({"name": zona, "count": 1, "language": "es"}), espera=12)
    filas = json.loads(cuerpo.decode("utf-8")).get("results") or []
    if not filas:
        return None
    f = filas[0]
    gente = f.get("population") if isinstance(f.get("population"), (int, float)) else 0
    return {"lat": float(f["latitude"]), "lon": float(f["longitude"]), "nombre": str(f.get("name") or ""), "poblacion": gente,
            "radio_km": 25 if gente >= 5_000_000 else 18 if gente >= 1_000_000 else 12,
            "etiqueta": _limpio(", ".join(str(x) for x in (f.get("name"), f.get("admin1"), f.get("country")) if x), 110)}


def _lugar(zona: str) -> dict[str, Any]:
    zona = re.sub(r"\s+", " ", str(zona or "")).strip(" .,;:¿?¡!\"'«»")[:120]
    if not zona:
        raise OjoError("Dime la ciudad o zona (por ejemplo «cámaras en Austin, Texas» o «vuelos cerca de Monterrey»).")
    m = re.fullmatch(r"\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;]\s*(-?\d{1,3}(?:\.\d+)?)\s*", zona)
    if m and abs(float(m.group(1))) <= 90 and abs(float(m.group(2))) <= 180:
        return {"lat": float(m.group(1)), "lon": float(m.group(2)), "etiqueta": "%s, %s" % (m.group(1), m.group(2)), "radio_km": 5}
    clave = _norm(zona)
    if clave in _cache_lugares:
        return _cache_lugares[clave]
    centro = re.fullmatch(r"(?:el\s+)?centro(?:\s+hist[oó]rico)?\s+de(?:l)?\s+(.+)", zona, re.I)
    buscado = re.sub(r"^(?:el|la|los|las)\s+", "", centro.group(1) if centro else zona, flags=re.I)
    hallado = None
    fallos: list[str] = []
    ciudad = None
    if "," not in buscado:  # un nombre solo: si es una ciudad grande con ese nombre exacto, es la que la gente quiere decir
        try:
            ciudad = _open_meteo(buscado)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            fallos.append(str(exc)[:80])
        if ciudad and ciudad["poblacion"] >= 100_000 and _norm(ciudad["nombre"]) == _norm(buscado):
            hallado = ciudad
    if hallado is None:
        try:
            hallado = _photon(buscado)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            fallos.append(str(exc)[:80])
    if hallado is None and ciudad is None and "," in buscado:
        try:
            ciudad = _open_meteo(buscado.split(",")[0].strip())
        except (OSError, ValueError, KeyError, TypeError) as exc:
            fallos.append(str(exc)[:80])
    hallado = hallado or ciudad
    if hallado is None:
        if len(fallos) >= 2:
            raise OjoError("No pude ubicar «%s»: los buscadores de lugares no respondieron (%s). Revisa tu conexión a internet."
                           % (zona, fallos[0]))
        raise OjoError("No encontré ningún lugar llamado «%s». Prueba con ciudad y estado o país (por ejemplo «Polanco, Ciudad de México»)." % zona)
    hallado = {k: v for k, v in hallado.items() if k in ("lat", "lon", "etiqueta", "radio_km")}
    if centro:
        hallado["radio_km"] = min(float(hallado["radio_km"]), 4.0)
    _cache_lugares[clave] = hallado
    return hallado


def _aqui(permitir: bool) -> dict[str, Any]:
    if not permitir:
        raise OjoError("Desde aquí no puedo usar la ubicación de la PC. Dime la ciudad o zona (por ejemplo «vuelos cerca de Monterrey»).")
    from . import ubicacion
    try:
        pos = ubicacion.reciente() or ubicacion.obtener()
    except RuntimeError as exc:
        raise OjoError("No pude saber dónde estás: %s Dime una ciudad o zona (por ejemplo «vuelos cerca de Monterrey») "
                       "o usa el botón Ubicación." % exc) from exc
    return {"lat": round(pos["latitud"], 2), "lon": round(pos["longitud"], 2), "etiqueta": "tu ubicación", "radio_km": 0, "aqui": True}


def _ref(centro: dict[str, Any], prep: str) -> str:
    """«de ti» / «a ti» cuando es la ubicación de la persona; «del centro de X» / «al centro de X» para un lugar."""
    if centro.get("aqui"):
        return prep + " ti"
    return "%sl centro de %s" % (prep, str(centro["etiqueta"]).split(",")[0].strip())


def _centro(zona: str, permitir_ubicacion: bool) -> dict[str, Any]:
    z = _norm(zona).strip(" .,;:?!")
    if not z or re.fullmatch(r"(aqui|aca|por aqui|aqui cerca|cerca|cerca de mi|mi (casa|zona|ubicacion|ciudad|colonia|posicion)|"
                             r"donde estoy|sobre mi|encima de mi|arriba de mi|mi|yo|alrededor)", z):
        return _aqui(permitir_ubicacion)
    return _lugar(zona)


# ------------------------------------------------------------------ cámaras
def _imagen_responde(url: str) -> bool:
    try:
        estado, tipo, _c = _http(url, espera=12, leer=64, acepta="image/*")
        return estado == 200 and tipo.lower().startswith("image/")
    except (OSError, ValueError):
        return False


def camaras(zona: str = "", limite: int = 5, permitir_ubicacion: bool = True,
            avisar: Callable[[str], None] | None = None) -> str:
    centro = _centro(zona, permitir_ubicacion)
    encendido = asegurar(avisar)
    limite = max(1, min(int(limite or 5), 10))
    radio0 = round(max(3.0, min(float(centro.get("radio_km") or 0) or 10.0, 60.0)), 1)
    if avisar:
        avisar("Busco cámaras públicas en %s con Ojo de Dios…" % centro["etiqueta"])
    datos: dict[str, Any] = {}
    radio = radio0
    for radio in (radio0, 150.0, 600.0, 2000.0):
        datos = _mcp("find_cctv_cameras", {"area": {"lat": centro["lat"], "lon": centro["lon"], "radius_km": radio},
                                           "limit": limite}, 120)  # la primera vez Ojo de Dios carga su catálogo (~20 s)
        if datos.get("total"):
            break
    filas = [f for f in datos.get("rows") or [] if isinstance(f, dict)]
    if not filas:
        return ("Ojo de Dios no tiene cámaras públicas en %s ni a 2,000 km a la redonda. Su catálogo cubre sobre todo Estados Unidos "
                "(Texas, California, Washington, Delaware), Canadá, Reino Unido, países nórdicos, Cataluña, Japón, Taiwán, "
                "Hong Kong y Australia; de México no trae ninguna." % centro["etiqueta"])

    def preparar(f: dict[str, Any]) -> dict[str, Any]:
        imagen = "%s/api/cctv/frame/%s" % (BASE, quote(str(f.get("id", "")), safe=""))
        return {**f, "imagen": imagen, "responde": _imagen_responde(imagen),
                "vista": _enlace_vista(f["lat"], f["lon"], 700, ["cctv"])}

    with ThreadPoolExecutor(max_workers=5) as grupo:
        filas = list(grupo.map(preparar, filas))
    total = int(datos.get("total") or len(filas))
    if radio > radio0:
        lineas = ["**Cámaras públicas cerca de %s** — Ojo de Dios no tiene ninguna dentro de la zona (%s km). "
                  "Las más cercanas de su catálogo están a %s km:" % (centro["etiqueta"], _miles(radio0),
                                                                      _miles(filas[0].get("distance_km") or 0))]
    else:
        lineas = ["**Cámaras públicas en %s** — Ojo de Dios tiene %s en un radio de %s km; estas son las %d más cercanas al centro:"
                  % (centro["etiqueta"], _miles(total), _miles(radio), len(filas)) if total > len(filas) else
                  "**Cámaras públicas en %s** — Ojo de Dios tiene %d en un radio de %s km:" % (centro["etiqueta"], total, _miles(radio))]
    for n, f in enumerate(filas, 1):
        dist = float(f.get("distance_km") or 0)
        donde = "a %s km al %s" % (("%.1f" % dist) if dist < 100 else _miles(dist),
                                   _cardinal(_rumbo_entre(centro["lat"], centro["lon"], f["lat"], f["lon"]))) if dist >= 0.05 else "en el centro"
        apunta = (" · apunta al %s (%d°)" % (_cardinal(f["heading_deg"]), round(f["heading_deg"]))
                  if isinstance(f.get("heading_deg"), (int, float)) else "")
        tipo = " · video" if str(f.get("feed_type")) not in ("image", "", "None") else ""
        lineas.append("\n%d. **%s** — %s · %s%s%s" % (n, _limpio(f.get("name")) or "Cámara %s" % _limpio(f.get("id"), 30),
                                                    " · ".join(x for x in (_limpio(f.get("city"), 50), _limpio(f.get("provider"), 60)) if x) or "sin datos del operador",
                                                    donde, apunta, tipo))
        enlaces = ["[Ver imagen en vivo](%s)" % f["imagen"] if f["responde"] else "imagen sin respuesta ahora: %s" % f["imagen"]]
        if f["vista"]:
            enlaces.append("[Abrir en Ojo de Dios](%s)" % f["vista"])
        lineas.append("   " + " · ".join(enlaces))
        if n == 1 and f["responde"]:  # la foto en vivo de la primera cámara se ve dentro del chat (la sirve Matick en /app/ojo/camara)
            lineas.append("\n![Cámara %s](/app/ojo/camara/%s/%d.png)" % (
                _limpio(f.get("name"), 60), quote(str(f.get("id", "")), safe="").replace("~", "%7E"), int(time.time())))
    contexto.abrir = next((f["vista"] for f in filas if f["vista"]), "")  # el mapa se abre solo, enfocado en la primera cámara
    mapa = str((datos.get("view") or {}).get("url") or "")
    cierre = []
    if mapa.startswith(BASE) and not re.search(r"[\s()]", mapa):
        cierre.append("[Ver todas en el mapa de Ojo de Dios](%s)" % mapa)
    if datos.get("complete") is False and radio <= radio0:
        cierre.append("El catálogo local carga solo una parte de las cámaras de esta zona.")
    cierre.append("Los enlaces abren en esta PC mientras Ojo de Dios siga encendido%s."
                  % (" (lo encendí en segundo plano)" if encendido else ""))
    lineas.append("\n" + " ".join(cierre))
    return "\n".join(lineas)


# ------------------------------------------------------------------ vuelos
def _aerolinea(indicativo: str) -> str:
    m = re.fullmatch(r"([A-Z]{3})\d[0-9A-Z]{0,3}", str(indicativo or "").strip().upper())
    return _AEROLINEAS.get(m.group(1), "") if m else ""


def _sobre(lat: float, lon: float) -> str:
    """Nombre del lugar bajo el avión (solo se envía la posición del avión, nunca la de la persona)."""
    try:
        _e, _t, cuerpo = _http("https://photon.komoot.io/reverse?" + urlencode({"lat": "%.4f" % lat, "lon": "%.4f" % lon}), espera=8)
        p = (json.loads(cuerpo.decode("utf-8")).get("features") or [{}])[0].get("properties") or {}
    except (OSError, ValueError, IndexError, AttributeError):
        return ""
    partes: list[str] = []
    for x in (p.get("locality") or p.get("district") or (p.get("name") if p.get("type") not in ("house", "street") else None),
              p.get("city") or p.get("county"), p.get("state")):
        if x and str(x) not in partes:
            partes.append(str(x))
    return _limpio(", ".join(partes), 100)


def _ficha(f: dict[str, Any]) -> dict[str, Any]:
    """Tipo de avión y ruta (adsbdb, vía Ojo de Dios). Puede no haber datos: entonces se omite."""
    args: dict[str, Any] = {}
    if re.fullmatch(r"[0-9a-fA-F]{6}", str(f.get("id") or "")):
        args["icao24"] = f["id"]
    if re.fullmatch(r"[A-Za-z0-9]{2,8}", str(f.get("callsign") or "").strip()):
        args["callsign"] = str(f["callsign"]).strip()
    if not args:
        return {}
    try:
        return _mcp("get_aircraft_info", args, 15)
    except OjoError:
        return {}


def _aeropuerto(a: Any) -> str:
    if not isinstance(a, dict):
        return ""
    nombre, codigo = _limpio(a.get("name"), 60), _limpio(a.get("code"), 8)
    return "%s (%s)" % (nombre, codigo) if nombre and codigo else nombre or codigo


def _linea_vuelo(n: int, f: dict[str, Any], centro: dict[str, Any] | None) -> list[str]:
    ficha = f.get("_ficha") or {}
    avion, ruta = ficha.get("aircraft") or {}, ficha.get("route") or {}
    indicativo = _limpio(f.get("callsign"), 12) or "sin indicativo (ICAO %s)" % f.get("id")
    datos = [x for x in (_limpio(ruta.get("airline"), 50) or _aerolinea(f.get("callsign")) or _limpio(f.get("operator"), 50),
                         _limpio(avion.get("type_name") or avion.get("type_code") or f.get("type_code"), 50),
                         _limpio(avion.get("registration") or f.get("registration"), 14)) if x]
    lineas = ["\n%d. **%s**%s" % (n, indicativo, (" · " + " · ".join(datos)) if datos else "")]
    lat, lon = float(f["lat"]), float(f["lon"])
    sobre = f.get("_sobre") or ""
    donde = "Está sobre %s (%.4f, %.4f)" % (sobre, lat, lon) if sobre else "Está en %.4f, %.4f" % (lat, lon)
    if centro:
        dist = _km(centro["lat"], centro["lon"], lat, lon)
        donde += ", a %.1f km al %s %s" % (dist, _cardinal(_rumbo_entre(centro["lat"], centro["lon"], lat, lon)), _ref(centro, "de"))
    lineas.append("   - Dónde: %s." % donde)
    vel, rumbo, alt, vert = f.get("speed_mps"), f.get("course_deg"), f.get("altitude_m"), f.get("vertical_rate_mps")
    if f.get("on_ground"):
        mov = "En tierra" + (", rodando a %d km/h hacia el %s" % (round(vel * 3.6), _cardinal(rumbo))
                             if isinstance(vel, (int, float)) and vel > 1.5 and isinstance(rumbo, (int, float)) else ", detenido")
    else:
        partes = []
        if isinstance(rumbo, (int, float)):
            partes.append("va hacia el %s (rumbo %d°)" % (_cardinal(rumbo), round(rumbo)))
        if isinstance(vel, (int, float)):
            partes.append("a %s km/h (%d nudos)" % (_miles(vel * 3.6), round(vel * 1.94384)))
        if isinstance(alt, (int, float)):
            partes.append("a %s m de altitud (%s pies)" % (_miles(alt), _miles(alt * 3.28084)))
        if isinstance(vert, (int, float)):
            partes.append("subiendo %.1f m/s" % vert if vert > 1 else "descendiendo %.1f m/s" % -vert if vert < -1 else "nivelado")
        mov = ", ".join(partes) or "sin datos de movimiento"
        mov = mov[0].upper() + mov[1:]
        if centro and isinstance(rumbo, (int, float)) and _km(centro["lat"], centro["lon"], lat, lon) > 1:
            dif = abs((_rumbo_entre(lat, lon, centro["lat"], centro["lon"]) - rumbo + 180) % 360 - 180)
            mov += ("; se acerca %s" % _ref(centro, "a") if dif < 50 else "; se aleja %s" % _ref(centro, "de") if dif > 130
                    else "; pasa de lado respecto %s" % _ref(centro, "a"))
    lineas.append("   - Movimiento: %s." % mov)
    origen, destino = _aeropuerto(ruta.get("origin")), _aeropuerto(ruta.get("destination"))
    if origen or destino:
        lineas.append("   - Ruta registrada para ese indicativo: %s → %s." % (origen or "?", destino or "?"))
    enlaces = []
    if f.get("_vista"):
        enlaces.append("[Seguir en Ojo de Dios](%s)" % f["_vista"])
    if re.fullmatch(r"[0-9a-fA-F]{6}", str(f.get("id") or "")):
        enlaces.append("[Mapa público](https://globe.adsb.lol/?icao=%s)" % str(f["id"]).lower())
    if enlaces:
        lineas.append("   - " + " · ".join(enlaces))
    return lineas


def _enriquecer(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def uno(f: dict[str, Any]) -> dict[str, Any]:
        f = dict(f)
        f["_ficha"] = _ficha(f)
        f["_sobre"] = _sobre(float(f["lat"]), float(f["lon"]))
        f["_vista"] = _enlace_vista(float(f["lat"]), float(f["lon"]), 20000, ["flights"],
                                    f["id"] if re.fullmatch(r"[0-9a-fA-F]{6}", str(f.get("id") or "")) else "")
        return f
    if not filas:
        return []
    with ThreadPoolExecutor(max_workers=6) as grupo:
        return list(grupo.map(uno, filas))


def _pie_fuente(datos: dict[str, Any]) -> str:
    hora = _hora_local(datos.get("observed_at"))
    texto = "Fuente: %s vía Ojo de Dios%s." % (_limpio(datos.get("source"), 40) or "red ADS-B", (", lectura de las %s" % hora) if hora else "")
    if datos.get("freshness") == "stale":
        texto += " Los datos pueden venir atrasados."
    if re.search(r"regional", str(datos.get("coverage") or ""), re.I):
        texto += " Cobertura regional de respaldo."
    texto += " La ruta sale de un registro público por indicativo y puede no coincidir con el vuelo de hoy."
    return texto


def _no_transmite(candidatos: list[str]) -> str:
    return ("Ningún avión transmite el indicativo %s en este momento según Ojo de Dios. Puede estar en tierra con el "
            "transpondedor apagado, fuera de cobertura o volar con otro indicativo." % " / ".join(dict.fromkeys(candidatos)))


def _buscar_indicativo(vuelo: str) -> tuple[str, list[dict[str, Any]], dict[str, Any], list[str]]:
    """Busca un avión por indicativo o número de vuelo: (indicativo usado, filas, respuesta completa, lo que se probó)."""
    crudo = re.sub(r"[\s-]+", "", str(vuelo or "")).upper()
    if not re.fullmatch(r"[A-Z0-9]{2,8}", crudo):
        raise OjoError("«%s» no parece un número de vuelo. Escríbelo como AMX669 o AM 669." % vuelo)
    candidatos = [crudo]
    m = re.fullmatch(r"([A-Z0-9]{2})(\d{1,4}[A-Z]?)", crudo)
    if m and m.group(1) in _IATA:
        candidatos.insert(0, _IATA[m.group(1)] + m.group(2))
    datos: dict[str, Any] = {}
    usado = crudo
    for usado in candidatos:
        datos = _mcp("find_aircraft", {"callsign": usado}, 60)
        if datos.get("rows"):
            break
    filas = [f for f in datos.get("rows") or [] if isinstance(f, dict) and isinstance(f.get("lat"), (int, float))]
    return usado, filas, datos, candidatos


def _vuelo_por_indicativo(vuelo: str, permitir_ubicacion: bool) -> str:
    usado, filas, datos, candidatos = _buscar_indicativo(vuelo)
    if not filas:
        return _no_transmite(candidatos)
    centro = None
    if permitir_ubicacion:
        try:
            from . import ubicacion
            pos = ubicacion.reciente()  # solo si ya hay una lectura reciente: no se pide una nueva para esto
            if pos:
                centro = {"lat": round(pos["latitud"], 2), "lon": round(pos["longitud"], 2), "etiqueta": "tu ubicación", "aqui": True}
        except (ImportError, RuntimeError, KeyError):
            centro = None
    feeds = [x for x in datos.get("feeds") or [] if isinstance(x, dict)]
    fuente = next((x for x in feeds if x.get("feed") == "civil"), feeds[0] if feeds else {})
    # La búsqueda mundial puede venir de una foto atrasada: se vuelve a leer la zona donde se vio el avión.
    elegidos = []
    for f in filas[:3]:
        try:
            zona = _mcp("aircraft_in_area", {"area": {"lat": f["lat"], "lon": f["lon"], "radius_km": 250}, "limit": 200}, 40)
            nuevo = next((x for x in zona.get("rows") or [] if isinstance(x, dict) and x.get("id") == f.get("id")
                          and isinstance(x.get("lat"), (int, float))), None)
            if nuevo and str(zona.get("observed_at") or "") >= str(fuente.get("observed_at") or ""):
                f, fuente = {k: v for k, v in nuevo.items() if k != "distance_km"}, zona
        except OjoError:
            pass
        elegidos.append(f)
    lineas = ["**Vuelo %s** — lo encontré en vivo con Ojo de Dios:" % usado]
    elegidos = _enriquecer(elegidos)
    _recordar_listado(elegidos)
    contexto.abrir = next((f["_vista"] for f in elegidos if f.get("_vista")), "")  # el mapa se abre siguiendo al avión
    for n, f in enumerate(elegidos, 1):
        lineas += _linea_vuelo(n, f, centro)
    lineas.append("\n" + _pie_fuente(fuente))
    return "\n".join(lineas)


def vuelos(zona: str = "", radio_km: float | None = None, limite: int = 6, vuelo: str = "", permitir_ubicacion: bool = True,
           avisar: Callable[[str], None] | None = None) -> str:
    if str(vuelo or "").strip():
        encendido = asegurar(avisar)
        return _vuelo_por_indicativo(vuelo, permitir_ubicacion) + (" Encendí Ojo de Dios en segundo plano." if encendido else "")
    centro = _centro(zona, permitir_ubicacion)
    encendido = asegurar(avisar)
    limite = max(1, min(int(limite or 6), 10))
    try:
        radio0 = float(radio_km) if radio_km else 0.0
    except (TypeError, ValueError):
        radio0 = 0.0
    radio0 = round(min(max(radio0 or max(40.0, min(float(centro.get("radio_km") or 0) * 1.5, 150.0)), 5.0), 500.0))
    if avisar:
        avisar("Busco vuelos cerca de %s con Ojo de Dios…" % centro["etiqueta"])
    datos: dict[str, Any] = {}
    radio = radio0
    for radio in dict.fromkeys((radio0, max(radio0, 120), max(radio0, 300))):
        datos = _mcp("aircraft_in_area", {"area": {"lat": centro["lat"], "lon": centro["lon"], "radius_km": radio}, "limit": 80}, 60)
        if datos.get("total"):
            break
    filas = [f for f in datos.get("rows") or [] if isinstance(f, dict) and isinstance(f.get("lat"), (int, float))
             and isinstance(f.get("lon"), (int, float))]
    if not filas:
        return ("Ojo de Dios no ve ningún avión con transpondedor a %s km de %s en este momento. %s"
                % (_miles(radio), centro["etiqueta"], _pie_fuente(datos)))
    aire = [f for f in filas if not f.get("on_ground")]
    tierra = [f for f in filas if f.get("on_ground")]
    elegidos = _enriquecer(aire[:limite] if aire else tierra[:min(limite, 3)])
    ref = "tu ubicación (redondeada a ~1 km)" if centro.get("aqui") else centro["etiqueta"]
    cab = "**Vuelos cerca de %s** — %d en el aire y %d en tierra en un radio de %s km." % (ref, len(aire), len(tierra), _miles(radio))
    if radio > radio0:
        cab += " No había ninguno a %s km, así que amplié la búsqueda." % _miles(radio0)
    if int(datos.get("total") or 0) > len(filas):
        cab += " (Ojo de Dios reporta %d en total.)" % int(datos["total"])
    cab += " Del más cercano al más lejano:" if aire else " Ninguno va volando; estos están en tierra:"
    _recordar_listado(elegidos)
    contexto.abrir = str((datos.get("view") or {}).get("url") or "")  # el mapa se abre solo con los vuelos de la zona
    lineas = [cab]
    for n, f in enumerate(elegidos, 1):
        lineas += _linea_vuelo(n, f, centro)
    if aire and len(aire) > len(elegidos):
        lineas.append("\n… y %d más en el aire dentro del radio." % (len(aire) - len(elegidos)))
    cierre = [_pie_fuente(datos)]
    mapa = str((datos.get("view") or {}).get("url") or "")
    if mapa.startswith(BASE) and not re.search(r"[\s()]", mapa):
        cierre.append("[Ver el mapa de vuelos en Ojo de Dios](%s)" % mapa)
    cierre.append("Las posiciones cambian cada pocos segundos; los enlaces de Ojo de Dios abren en esta PC%s."
                  % (" (lo encendí en segundo plano)" if encendido else ""))
    cierre.append("Para que no lo pierda de vista, escribe «sigue al primero» o «sigue al vuelo %s»."
                  % (_limpio(elegidos[0].get("callsign"), 12) or "AMX669"))
    lineas.append("\n" + " ".join(cierre))
    return "\n".join(lineas)


# ------------------------------------------------------------------ imagen de cámara para el chat
def imagen_camara(camara_id: str) -> tuple[bytes, str]:
    """Foto actual de una cámara pública, tomada del Ojo de Dios local. Solo acepta ids simples y solo devuelve imágenes."""
    if not re.fullmatch(r"[A-Za-z0-9._~ %:+=,@-]{1,200}", camara_id or ""):
        raise OjoError("Identificador de cámara no válido.")
    if not _vivo():
        raise OjoError("Ojo de Dios está apagado.")
    try:
        estado, tipo, cuerpo = _http("%s/api/cctv/frame/%s" % (BASE, quote(camara_id, safe="")), espera=20,
                                     leer=6_000_001, acepta="image/*")
    except (OSError, ValueError) as exc:
        raise OjoError("La cámara no respondió: %s" % str(exc)[:120]) from exc
    tipo = tipo.split(";")[0].strip().lower()
    if estado != 200 or tipo not in ("image/jpeg", "image/png", "image/webp", "image/gif") or not 0 < len(cuerpo) <= 6_000_000:
        raise OjoError("La cámara no devolvió una imagen.")
    return cuerpo, tipo


# ------------------------------------------------------------------ rastreo continuo de un vuelo
RASTREO_CADA_S = 60          # cada cuánto se vuelve a leer la posición
RASTREO_AVISO_S = 300        # cada cuánto se avisa aunque no pase nada
RASTREO_MAX_S = 4 * 3600     # un rastreo no dura más de 4 horas
RASTREO_MAX = 3              # vuelos seguidos a la vez
_rastreos: dict[str, dict[str, Any]] = {}
_terminados: list[str] = []
_lock_rastreo = threading.Lock()
_ultimo_listado: list[dict[str, Any]] = []
_listado_hora = 0.0  # «sigue al primero» solo vale durante 30 min después del listado
_notificador: Callable[[str], None] | None = None
_ORDINALES = {"primero": 0, "primer": 0, "1": 0, "segundo": 1, "2": 1, "tercero": 2, "tercer": 2, "3": 2, "cuarto": 3, "4": 3,
              "quinto": 4, "5": 4, "sexto": 5, "6": 5}


def fijar_notificador(funcion: Callable[[str], None] | None) -> None:
    """El servidor indica cómo avisarle a la persona (globo de Mini Clare)."""
    global _notificador
    _notificador = funcion


def _recordar_listado(filas: list[dict[str, Any]]) -> None:
    """Guarda los últimos vuelos mostrados para entender «sigue al primero» o «síguelo»."""
    global _ultimo_listado, _listado_hora
    _listado_hora = time.time()
    _ultimo_listado = [{k: f.get(k) for k in ("id", "callsign", "lat", "lon", "_ficha")} for f in filas
                       if re.fullmatch(r"[0-9a-fA-F]{6}", str(f.get("id") or ""))][:10]


def _decir(texto: str) -> None:
    envivo.registrar("aviso", "Ojo de Dios · rastreo: " + texto)
    if _notificador:
        try:
            _notificador(texto)
        except Exception:  # noqa: BLE001 - un globo que falla no detiene el rastreo
            pass


def _leer_avion(ident: str, lat: float, lon: float, indicativo: str = "") -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Posición actual de un avión por su código ICAO: primero la zona donde se vio, luego la búsqueda mundial."""
    try:
        zona = _mcp("aircraft_in_area", {"area": {"lat": lat, "lon": lon, "radius_km": 350}, "limit": 200}, 40)
        fila = next((x for x in zona.get("rows") or [] if isinstance(x, dict) and x.get("id") == ident
                     and isinstance(x.get("lat"), (int, float)) and isinstance(x.get("lon"), (int, float))), None)
        if fila:
            return {k: v for k, v in fila.items() if k != "distance_km"}, zona
    except OjoError:
        pass
    try:
        mundo = _mcp("find_aircraft", {"icao24": ident}, 40)
        fila = next((x for x in mundo.get("rows") or [] if isinstance(x, dict) and isinstance(x.get("lat"), (int, float))), None)
        feeds = [x for x in mundo.get("feeds") or [] if isinstance(x, dict)]
        return fila, (feeds[0] if feeds else {})
    except OjoError:
        return None, {}


def _falta(fila: dict[str, Any], destino: dict[str, Any] | None) -> str:
    """Distancia y tiempo al aeropuerto de la ruta registrada, si se conoce."""
    if not destino or not isinstance(destino.get("lat"), (int, float)) or not isinstance(destino.get("lon"), (int, float)):
        return ""
    km = _km(float(fila["lat"]), float(fila["lon"]), float(destino["lat"]), float(destino["lon"]))
    nombre = _limpio(destino.get("code") or destino.get("name"), 40)
    vel = fila.get("speed_mps")
    if km < 8:
        return "ya está sobre %s" % nombre
    if isinstance(vel, (int, float)) and vel > 40 and not fila.get("on_ground"):
        return "faltan unos %s km para %s (~%d min a esta velocidad, si ese es su destino)" % (_miles(km), nombre, round(km / vel / 60))
    return "está a %s km de %s" % (_miles(km), nombre)


def _resumen(e: dict[str, Any], con_lugar: bool = True) -> str:
    f = e["ultimo"]
    partes = [e["nombre"]]
    lugar = _sobre(float(f["lat"]), float(f["lon"])) if con_lugar else ""
    partes.append("sobre %s" % lugar if lugar else "en %.3f, %.3f" % (f["lat"], f["lon"]))
    if f.get("on_ground"):
        partes.append("en tierra")
    else:
        if isinstance(f.get("course_deg"), (int, float)):
            partes.append("va al %s" % _cardinal(f["course_deg"]))
        if isinstance(f.get("speed_mps"), (int, float)):
            partes.append("%s km/h" % _miles(f["speed_mps"] * 3.6))
        if isinstance(f.get("altitude_m"), (int, float)):
            partes.append("%s m" % _miles(f["altitude_m"]))
        v = f.get("vertical_rate_mps")
        if isinstance(v, (int, float)) and abs(v) > 1:
            partes.append("subiendo" if v > 0 else "bajando")
    falta = _falta(f, e.get("destino"))
    return ", ".join(partes) + ((". " + falta[0].upper() + falta[1:]) if falta else "") + "."


def _terminar(e: dict[str, Any], motivo: str) -> None:
    with _lock_rastreo:
        _rastreos.pop(e["id"], None)
        _terminados.insert(0, "%s — %s (%s)" % (e["nombre"], motivo, time.strftime("%H:%M")))
        del _terminados[5:]
    _decir(motivo if motivo.startswith(e["nombre"]) else "%s: %s" % (e["nombre"], motivo))


def _ciclo_rastreo(e: dict[str, Any]) -> None:
    perdidas, bajadas, ultimo_aviso = 0, 0, time.monotonic()
    while not e["parar"].wait(RASTREO_CADA_S):
        if time.monotonic() - e["inicio_mono"] > RASTREO_MAX_S:
            return _terminar(e, "dejé de seguirlo: llegué al máximo de 4 horas")
        if not _vivo():
            perdidas += 1
            if perdidas >= 4:
                return _terminar(e, "dejé de seguirlo porque Ojo de Dios se apagó")
            continue
        previo = e["ultimo"]
        fila, _fuente = _leer_avion(e["id"], float(previo["lat"]), float(previo["lon"]), e.get("callsign") or "")
        e["lecturas"] += 1
        if not fila:
            perdidas += 1
            if perdidas >= 4:
                return _terminar(e, "perdí su señal hace %d min; lo último fue %s" % (
                    round(perdidas * RASTREO_CADA_S / 60), _resumen(e, False)))
            continue
        perdidas = 0
        e["recorrido_km"] += _km(float(previo["lat"]), float(previo["lon"]), float(fila["lat"]), float(fila["lon"]))
        e["ultimo"], e["hora"] = fila, time.time()
        if fila.get("on_ground") and not previo.get("on_ground"):
            lugar = _sobre(float(fila["lat"]), float(fila["lon"]))
            return _terminar(e, "%s aterrizó%s. Lo seguí %d min y %s km." % (
                e["nombre"], (" en " + lugar) if lugar else "", round((time.monotonic() - e["inicio_mono"]) / 60), _miles(e["recorrido_km"])))
        v, alt, alt0 = fila.get("vertical_rate_mps"), fila.get("altitude_m"), previo.get("altitude_m")
        bajando = isinstance(v, (int, float)) and v < -2.5 and isinstance(alt, (int, float)) and isinstance(alt0, (int, float)) and alt < alt0
        bajadas = bajadas + 1 if bajando else 0
        if bajadas == 2 and e["fase"] != "descenso":
            e["fase"] = "descenso"
            ultimo_aviso = time.monotonic()
            _decir("%s empezó a descender. %s" % (e["nombre"], _resumen(e)))
        elif isinstance(v, (int, float)) and v > 2.5 and e["fase"] == "descenso":
            e["fase"] = "vuelo"
        if time.monotonic() - ultimo_aviso >= RASTREO_AVISO_S:
            ultimo_aviso = time.monotonic()
            _decir(_resumen(e))


def rastrear(vuelo: str = "", cual: str = "", avisar: Callable[[str], None] | None = None) -> str:
    """Empieza a seguir un vuelo: por indicativo, o uno del último listado («el primero», «el segundo»…)."""
    encendido = asegurar(avisar)
    ficha: dict[str, Any] = {}
    if str(vuelo or "").strip():
        _usado, filas, _datos, candidatos = _buscar_indicativo(vuelo)
        if not filas:
            return _no_transmite(candidatos) + " No puedo seguir un avión que no está transmitiendo."
        base = filas[0]
    else:
        if not _ultimo_listado or time.time() - _listado_hora > 1800:
            raise OjoError("Dime qué vuelo sigo (por ejemplo «sigue al vuelo AMX669»), o pide primero «vuelos aquí cerca» "
                           "y luego «sigue al primero».")
        indice = _ORDINALES.get(_norm(cual).strip(), 0)
        if indice >= len(_ultimo_listado):
            raise OjoError("El último listado solo tiene %d vuelos." % len(_ultimo_listado))
        base = _ultimo_listado[indice]
        ficha = base.get("_ficha") or {}
    ident = str(base.get("id") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{6}", ident):
        raise OjoError("Ese avión no transmite un código ICAO con el que pueda seguirlo.")
    fila, fuente = _leer_avion(ident, float(base["lat"]), float(base["lon"]), str(base.get("callsign") or ""))
    if not fila:
        return "Ese avión ya no aparece en Ojo de Dios, así que no puedo seguirlo ahora."
    with _lock_rastreo:
        if ident in _rastreos:
            ya = _rastreos[ident]
            contexto.abrir = ya.get("vista", "")
            return "Ya estoy siguiendo a %s desde las %s. %s" % (ya["nombre"], time.strftime("%H:%M", time.localtime(ya["inicio"])), _resumen(ya))
        if len(_rastreos) >= RASTREO_MAX:
            return ("Ya sigo %d vuelos a la vez (%s), que es el máximo. Di «deja de seguir al vuelo …» para soltar uno."
                    % (RASTREO_MAX, ", ".join(r["nombre"] for r in _rastreos.values())))
    fila = _enriquecer([fila])[0]
    ficha = fila.get("_ficha") or ficha
    fila["_ficha"] = ficha
    indicativo = _limpio(fila.get("callsign"), 12)
    e = {"id": ident, "callsign": indicativo, "nombre": indicativo or "ICAO %s" % ident, "inicio": time.time(),
         "inicio_mono": time.monotonic(), "hora": time.time(), "ultimo": fila, "recorrido_km": 0.0, "lecturas": 1,
         "fase": "descenso" if isinstance(fila.get("vertical_rate_mps"), (int, float)) and fila["vertical_rate_mps"] < -2.5 else "vuelo",
         "destino": (ficha.get("route") or {}).get("destination"), "vista": fila.get("_vista") or "", "parar": threading.Event()}
    with _lock_rastreo:
        _rastreos[ident] = e
    threading.Thread(target=_ciclo_rastreo, args=(e,), name="ojo-rastreo-" + ident, daemon=True).start()
    contexto.abrir = e["vista"]
    lineas = ["**Rastreo activado: %s** — no lo pierdo de vista." % e["nombre"]]
    lineas += _linea_vuelo(1, fila, None)
    falta = _falta(fila, e["destino"])
    if falta:
        lineas.append("   - Para llegar: %s." % falta)
    lineas.append("\nLeo su posición cada minuto. Mini Clare te avisa cada 5 minutos y en cuanto empiece a descender, aterrice o "
                  "pierda su señal. Pregunta «cómo va el rastreo» cuando quieras, o di «deja de seguir al vuelo». "
                  "El rastreo dura mientras Matick siga abierto (máximo 4 horas). " + _pie_fuente(fuente)
                  + (" Encendí Ojo de Dios en segundo plano." if encendido else ""))
    return "\n".join(lineas)


def estado_rastreo() -> str:
    with _lock_rastreo:
        activos = list(_rastreos.values())
        terminados = list(_terminados)
    if not activos:
        return ("No estoy siguiendo ningún vuelo ahora." + ((" Lo último: " + "; ".join(terminados[:3]) + ".") if terminados else
                                                           " Di «sigue al vuelo AMX669» o pide «vuelos aquí cerca» y luego «sigue al primero»."))
    lineas = ["**Rastreo en curso** — %d vuelo%s:" % (len(activos), "" if len(activos) == 1 else "s")]
    for n, e in enumerate(activos, 1):
        if _vivo():  # lectura fresca para contestar con lo de este momento
            fila, _f = _leer_avion(e["id"], float(e["ultimo"]["lat"]), float(e["ultimo"]["lon"]), e.get("callsign") or "")
            if fila:
                e["recorrido_km"] += _km(float(e["ultimo"]["lat"]), float(e["ultimo"]["lon"]), float(fila["lat"]), float(fila["lon"]))
                e["ultimo"], e["hora"] = fila, time.time()
        lineas.append("\n%d. %s" % (n, _resumen(e)))
        lineas.append("   - Lo sigo desde las %s (%d min, %d lecturas, %s km recorridos); última lectura hace %d s."
                      % (time.strftime("%H:%M", time.localtime(e["inicio"])), round((time.time() - e["inicio"]) / 60), e["lecturas"],
                         _miles(e["recorrido_km"]), round(time.time() - e["hora"])))
        enlaces = (["[Seguir en Ojo de Dios](%s)" % e["vista"]] if e["vista"] else []) + [
            "[Mapa público](https://globe.adsb.lol/?icao=%s)" % e["id"]]
        lineas.append("   - " + " · ".join(enlaces))
    contexto.abrir = activos[0].get("vista", "")
    if terminados:
        lineas.append("\nTerminados: " + "; ".join(terminados[:3]) + ".")
    return "\n".join(lineas)


def detener_rastreo(vuelo: str = "") -> str:
    clave = re.sub(r"[\s-]+", "", str(vuelo or "")).upper()
    alterno = (_IATA.get(clave[:2], "") + clave[2:]) if clave else ""
    with _lock_rastreo:
        elegidos = [e for e in _rastreos.values() if not clave or (e.get("callsign") or "").upper() in (clave, alterno)
                    or e["id"].upper() == clave]
        for e in elegidos:
            e["parar"].set()
            _rastreos.pop(e["id"], None)
            _terminados.insert(0, "%s — lo solté a petición tuya (%s)" % (e["nombre"], time.strftime("%H:%M")))
        del _terminados[5:]
    if not elegidos:
        return "No estaba siguiendo %s." % ("el vuelo %s" % clave if clave else "ningún vuelo")
    return "Listo, dejé de seguir %s." % ", ".join(
        "%s (%d min, %s km)" % (e["nombre"], round((time.time() - e["inicio"]) / 60), _miles(e["recorrido_km"])) for e in elegidos)


# ------------------------------------------------------------------ entender la petición escrita en el chat
_RX_VUELO = re.compile(r"\b(vuelos?|avion|aviones|aeronaves?|avionetas?|helicopteros?)\b")
_RX_VUELO_NO = re.compile(r"\b(reserv\w+|compr\w+|bolet\w+|precios?|barat\w+|cuest\w+|cotiz\w+|maletas?|equipaje|check ?in|itinerario|"
                          r"modo avion|pase de abordar|millas|papel|dibuj\w+|blender|freecad|modela\w*|3d|videojuego|juego|simulador|"
                          r"pelicula|cancion|imagen|foto\w*|excel|pdf|codigo|programa\w*)\b")
_RX_VUELO_CTX = re.compile(r"\b(cerca|cercan[oa]s?|aqui|aca|encima|sobre|arriba|pasando|pasa|pasan|paso|volando|vuela|vuelan|"
                           r"sobrevol\w+|cielo|alrededor|zona|ojo de dios|ahorita|ahora|en vivo|se oye|se escucha|escucho|oigo|"
                           r"hacia donde|a donde|adonde|donde va|donde esta|donde anda|por donde|rastre\w+|sigue|seguir|localiza\w*|"
                           r"ubica\w*|cual es|cuales|que avion|que vuelo|hay)\b")
_RX_CAM = re.compile(r"\b(camaras?|cctv)\b")
_RX_CAM_NO = re.compile(r"\b(blender|freecad|render\w*|escena|celular|telefono|laptop|mi camara|camara de mi|camara web|webcam|foto\w*|"
                        r"selfie|grab\w+|videollamada|zoom|obs|lentes?|compr\w+|precios?|fria|frigorific\w+|diputados|senadores|comercio|"
                        r"lenta|unity|unreal|videojuego|juego|3d|instal\w+|configur\w+|codigo|programa\w*|pantalla|captura)\b")
_RX_CAM_CTX = re.compile(r"\b(link|links|liga|ligas|enlaces?|url|en vivo|trafico|transito|viales?|cctv|vigilancia|publicas?|ojo de dios|"
                         r"calles?|avenida|carretera|autopista|ciudad|zona|cerca|aqui|manda\w*|pasa\w*|dame|muestra\w*|ensena\w*|busca\w*|"
                         r"abre\w*|ver|hay)\b")
_RELLENO = re.compile(r"^\s*(?:(?:de\s+|del\s+|en\s+)?(?:tr[aá]fico|tr[aá]nsito|vigilancia|seguridad|videovigilancia|p[uú]blicas?|vivo|"
                      r"viales?|cctv|comerciales?|militares?|carga)|que\s+(?:hay|est[aá]n?|pasan?|vuelan?|andan?|van?|se\s+ven?)|"
                      r"volando|pasando|ahorita|ahora(?:\s+mismo)?|hay|est[aá]n?|van?|anda[n]?|que)\b", re.I)
_PREP_FUERTE = re.compile(r"\b(?:en la zona de|por la zona de|en el [aá]rea de|por el rumbo de|cerca del?|alrededor del?|sobre|encima del?|"
                          r"arriba del?|en|por)\s+(.+)$", re.I)
_PREP_DEBIL = re.compile(r"\b(?:del?)\s+(.+)$", re.I)
_COLA = re.compile(r"(?:[?!.;\n].*$)|(?:,?\s+(?:por favor|porfa|porfis|ahorita|ahora mismo|ahora|en vivo|en este momento|"
                   r"(?:en|con|usando|desde)\s+(?:el\s+)?ojo de dios|y\s+(?:dime|manda\w*|pasa\w*|dame|como|hacia|a donde|cual\w*)\b.*)\s*$)", re.I | re.S)


def _zona_en(texto: str, clave: re.Pattern[str]) -> str:
    """Zona escrita en la petición («cámaras de tráfico en Austin, Texas» → «Austin, Texas»). Vacío = aquí."""
    plano = _norm(texto)
    if len(plano) != len(texto):  # el plegado cambió el largo: se trabaja sobre el texto sin acentos
        texto = plano
    m = clave.search(plano)
    despues = texto[m.end():] if m else texto
    previo = None
    while previo != despues:
        previo = despues
        despues = _RELLENO.sub("", despues, count=1)
    for trozo in (despues, texto[:m.start()] if m else ""):
        for patron in (_PREP_FUERTE, _PREP_DEBIL):
            z = patron.search(trozo)
            if not z:
                continue
            zona = z.group(1)
            anterior = None
            while anterior != zona:
                anterior = zona
                zona = _COLA.sub("", zona).strip(" ,.:¿?¡!\"'«»")
                zona = re.sub(r"\s+(?:hay|existen?|tienen?|tienes|se ven?|pasan?|vuelan?|andan?|que|cu[aá]les|cu[aá]nt[oa]s|"
                              r"alg[uú]n\w*|un[oa]s?|l[oa]s?|el)$", "", zona, flags=re.I)
            zona = re.sub(r"^(?:la zona de|el [aá]rea de|el rumbo de)\s+", "", zona, flags=re.I)
            n = _norm(zona)
            if not n or re.fullmatch(r"(mi|mi .*|aqui.*|aca.*|vivo|el cielo|la zona|esta zona|ojo de dios|el ojo de dios|este momento|"
                                     r"el aire|tierra|donde estoy)", n):
                break
            if 2 <= len(zona) <= 90:
                return zona
    return ""


def detectar(texto: str) -> dict[str, Any] | None:
    """¿La persona pide cámaras o vuelos de Ojo de Dios? Devuelve qué y dónde, o None si es otra cosa."""
    if not isinstance(texto, str) or not 6 <= len(texto) <= 400:
        return None
    n = _norm(texto)
    pedido_ciudad = ciudad_mx.detectar(texto)
    if pedido_ciudad:
        return pedido_ciudad
    ojo = "ojo de dios" in n
    indicativo = r"([A-Za-z]{2,3}|[A-Za-z]\d|\d[A-Za-z])[\s-]?(\d{1,4}[A-Za-z]?)\b"
    # Rastreo continuo: soltar, preguntar cómo va, o empezar a seguir un vuelo.
    if re.search(r"\b(deja de (seguir|rastrear|vigilar)\w*|ya no (lo )?(sigas|rastrees|vigiles)|(deten|para|cancela|termina|quita|apaga) (el |ese |este )?"
                 r"(rastreo|seguimiento))\b", n) and (_rastreos or _terminados or _RX_VUELO.search(n) or "rastreo" in n):
        m = re.search(indicativo, texto[re.search(r"seguir\w*|rastre\w+|vigil\w+|sigas|seguimiento", n).end():]) if len(n) == len(texto) else None
        return {"tipo": "rastreo", "accion": "detener", "vuelo": (m.group(1) + m.group(2)).upper() if m else ""}
    if re.search(r"\b(rastreo|seguimiento)\b", n) and re.search(r"\b(como va|como van|donde va|que paso|estado|sigue activo|sigues|novedades|"
                                                                r"que sabes|reporte|informe)\b", n) and not _RX_VUELO_NO.search(n) and (
            _rastreos or _terminados or _RX_VUELO.search(n)):
        return {"tipo": "rastreo", "accion": "estado", "vuelo": ""}
    seguir = re.search(r"\b(siguelo|sigue|seguir|sigas|rastrea\w*|vigila\w*|monitorea\w*|no pierdas de vista)\b", n)
    if seguir and not _RX_VUELO_NO.search(n) and not _RX_CAM.search(n):
        resto = texto[seguir.end():] if len(n) == len(texto) else n[seguir.end():]
        m = re.match(r"\s*(?:a\s+|al\s+|el\s+|ese\s+|este\s+)*(?:vuelo\s+|avi[oó]n\s+)?(?:n[uú]mero\s+)?" + indicativo, resto, re.I)
        if m and not re.fullmatch(r"(?:al|el|ese|este|los|las|un|una|con|por|que|mas)", m.group(1), re.I):
            return {"tipo": "rastreo", "accion": "iniciar", "vuelo": (m.group(1) + m.group(2)).upper(), "cual": ""}
        cual = re.search(r"\b(primero|primer|segundo|tercero|tercer|cuarto|quinto|sexto)\b", n[seguir.end():])
        if seguir.group(1) == "siguelo" or cual or re.search(r"\b(ese|este|el)\s+(vuelo|avion)\b|\bmas cercano\b", n[seguir.end():]):
            if (_ultimo_listado and time.time() - _listado_hora <= 1800) or _RX_VUELO.search(n):
                return {"tipo": "rastreo", "accion": "iniciar", "vuelo": "", "cual": cual.group(1) if cual else ""}
    if _RX_CAM.search(n) and not _RX_CAM_NO.search(n) and (ojo or _RX_CAM_CTX.search(n)) and not _RX_VUELO.search(n):
        return {"tipo": "camaras", "zona": _zona_en(texto, _RX_CAM)}
    if _RX_VUELO.search(n) and not _RX_VUELO_NO.search(n):
        m = re.search(r"\bvuelo\s+(?:n[uú]mero\s+|de\s+\w+\s+)?([A-Za-z]{2,3}|[A-Za-z]\d|\d[A-Za-z])[\s-]?(\d{1,4}[A-Za-z]?)\b", texto, re.I)
        if m:
            return {"tipo": "vuelos", "zona": "", "vuelo": (m.group(1) + m.group(2)).upper()}
        if ojo or _RX_VUELO_CTX.search(n):
            return {"tipo": "vuelos", "zona": _zona_en(texto, _RX_VUELO), "vuelo": ""}
    return None


def responder(pedido: dict[str, Any], permitir_ubicacion: bool, avisar: Callable[[str], None] | None = None) -> tuple[str, str]:
    """Atajo del chat: (texto para mostrar, nombre de la herramienta usada). Los fallos reales se explican, no se inventan."""
    de_camaras = pedido.get("tipo") == "camaras"
    contexto.abrir = ""
    if pedido.get("tipo") == "ciudad":
        try:
            return ciudad_mx.ciudad(pedido.get("zona", ""), pedido.get("partes", ""), permitir_ubicacion), "ojo_de_dios_ciudad"
        except Exception as exc:  # noqa: BLE001
            return "No pude armar el panel de la ciudad: %s" % str(exc)[:200], "ojo_de_dios_ciudad"
    if pedido.get("tipo") == "rastreo":
        try:
            accion = pedido.get("accion")
            texto = (detener_rastreo(pedido.get("vuelo", "")) if accion == "detener" else estado_rastreo() if accion == "estado"
                     else rastrear(pedido.get("vuelo", ""), pedido.get("cual", ""), avisar))
            return texto, "ojo_de_dios_rastreo"
        except OjoError as exc:
            return str(exc), "ojo_de_dios_rastreo"
    herramienta = "ojo_de_dios_" + ("camaras" if de_camaras else "vuelos")
    try:
        if de_camaras:
            return camaras(pedido.get("zona", ""), 5, permitir_ubicacion, avisar), herramienta
        return vuelos(pedido.get("zona", ""), None, 6, pedido.get("vuelo", ""), permitir_ubicacion, avisar), herramienta
    except OjoError as exc:
        return str(exc), herramienta


# ------------------------------------------------------------------ herramientas para Trabajo
def _t(nombre: str, desc: str, props: dict, req: list[str]) -> dict:
    return {"type": "function", "function": {"name": nombre, "description": desc,
                                              "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS = [
    _t("ojo_de_dios_camaras",
       "Ojo de Dios: busca cámaras públicas de tráfico y de ciudad en la zona que diga la persona y devuelve el ENLACE a la imagen "
       "en vivo de cada una y el enlace para abrirla en el mapa de Ojo de Dios. Úsala con «mándame el link de la cámara de…», "
       "«qué cámaras hay en…», «enséñame una cámara cerca de…». Copia los enlaces tal cual en tu respuesta.",
       {"zona": {"type": "string", "description": "Colonia, ciudad, estado o país («Austin, Texas»), o «aquí» para la ubicación de la PC."},
        "limite": {"type": "integer", "description": "Cuántas cámaras (1 a 10, por defecto 5)."}}, ["zona"]),
    _t("ojo_de_dios_vuelos",
       "Ojo de Dios: aviones EN VIVO cerca de una zona o de la ubicación de la PC. De cada vuelo dice cuál es (indicativo, aerolínea, "
       "tipo), dónde está (lugar, coordenadas, distancia y dirección), cómo se mueve (velocidad, altitud, si sube o baja) y hacia "
       "dónde va (rumbo y ruta si se conoce), con enlace para seguirlo. Úsala con «qué avión va pasando», «vuelos aquí cerca», "
       "«vuelos sobre…», o con el número de un vuelo («dónde va el AMX669»). No inventes datos: responde solo con lo que devuelva.",
       {"zona": {"type": "string", "description": "Ciudad o zona; «aquí» (o vacío) para la ubicación de la PC."},
        "radio_km": {"type": "number", "description": "Radio de búsqueda en km (por defecto 40 a 50)."},
        "vuelo": {"type": "string", "description": "Indicativo o número de vuelo, p. ej. AMX669 o AM 669 (opcional)."},
        "limite": {"type": "integer", "description": "Cuántos vuelos detallar (1 a 10, por defecto 6)."}}, []),
    _t("ojo_de_dios_rastreo",
       "Ojo de Dios: rastreo continuo de un vuelo. «iniciar» lo sigue leyendo su posición cada minuto y avisa por Mini Clare cuando "
       "desciende, aterriza o se pierde; «estado» dice por dónde va ahora y cuánto falta; «detener» lo suelta. Úsala con «sigue al "
       "vuelo AMX669», «no pierdas de vista ese avión», «cómo va el rastreo», «deja de seguirlo».",
       {"accion": {"type": "string", "enum": ["iniciar", "estado", "detener"]},
        "vuelo": {"type": "string", "description": "Indicativo o número de vuelo (AMX669). Vacío = el primero del último listado."}},
       ["accion"]),
    _t("ojo_de_dios_ciudad",
       "Panel de la ciudad con datos abiertos: clima, calidad del aire, Ecobici (bicis y lugares libres cercanos) y sismos recientes. "
       "Por defecto la Ciudad de México; acepta otra zona. Úsala con «cómo está la ciudad», «calidad del aire», «hay ecobicis cerca», "
       "«hubo algún temblor». Responde solo con lo que devuelva.",
       {"zona": {"type": "string", "description": "Zona o «aquí»; vacío = CDMX."},
        "partes": {"type": "string", "description": "Opcional: clima, aire, ecobici, sismos (separadas por coma). Vacío = todas."}}, []),
]
NOMBRES = {t["function"]["name"] for t in TOOLS}


def llamar(nombre: str, a: dict[str, Any]) -> dict[str, Any]:
    """Para el ciclo de Trabajo: misma forma de resultado que las demás herramientas."""
    permitir_ubicacion = bool(getattr(contexto, "ubicacion", False))
    def avisar(t: str) -> None:
        envivo.registrar("aviso", "Ojo de Dios: " + t)
    try:
        if nombre == "ojo_de_dios_camaras":
            texto = camaras(str(a.get("zona") or ""), a.get("limite") or 5, permitir_ubicacion, avisar)
        elif nombre == "ojo_de_dios_vuelos":
            texto = vuelos(str(a.get("zona") or ""), a.get("radio_km"), a.get("limite") or 6, str(a.get("vuelo") or ""),
                           permitir_ubicacion, avisar)
        elif nombre == "ojo_de_dios_ciudad":
            texto = ciudad_mx.ciudad(str(a.get("zona") or ""), str(a.get("partes") or ""), permitir_ubicacion)
        elif nombre == "ojo_de_dios_rastreo":
            accion = str(a.get("accion") or "estado").lower()
            texto = (detener_rastreo(str(a.get("vuelo") or "")) if accion == "detener" else estado_rastreo() if accion == "estado"
                     else rastrear(str(a.get("vuelo") or ""), "", avisar))
        else:
            raise OjoError("Herramienta de Ojo de Dios desconocida.")
        return {"content": [{"type": "text", "text": texto}], "isError": False}
    except OjoError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    except Exception as exc:  # noqa: BLE001 - el modelo debe recibir un error legible
        return {"content": [{"type": "text", "text": "Ojo de Dios falló: %s" % str(exc)[:300]}], "isError": True}
