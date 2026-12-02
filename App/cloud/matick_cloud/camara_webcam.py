"""Cámara Web (Principal) conectada a la PC por DirectShow/USB.

Detecta automáticamente cámaras web físicas conectadas a Windows mediante
OpenCV/DirectShow (con FFmpeg como respaldo, priorizando cámaras USB físicas como
`Web Camera` por encima de cámaras virtuales como `POCO F6 (Windows Virtual Camera)`).

- Configuración guardada en `datos\\configuracion\\camara-webcam.json`.
- Permiso independiente en `datos\\configuracion\\webcam-permiso.json`
  (controlado desde el botón «Cámara Web (Principal)» de la barra lateral).
- Todo el procesamiento permanece en 127.0.0.1; nunca sale a internet ni se
  guardan fotos privadas fuera de las capturas explícitas de diagnóstico.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
FFMPEG = RAIZ / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
OPENCV_PYTHON = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
OPENCV_WORKER = Path(__file__).with_name("camara_opencv_worker.py")

# Indicadores conocidos de cámaras virtuales de software (se dejan como respaldo secundario).
_PATRON_VIRTUAL = re.compile(
    r"(?:vcamdevapi|virtual\s*cam|poco\s*f6|obs\s*virtual|droidcam|iriun|epoccam|manycam|snap\s*camera|ndi\s*video)",
    re.IGNORECASE,
)

# Pedidos explícitos dirigidos a la Cámara Web (Principal).
PIDE_EXPLICITA = re.compile(
    r"\b(?:camara\s*web|webcam|camara\s+principal|camara\s+frontal"
    r"|camara\s+(?:de|del)\s+(?:la\s+)?(?:pc|compu|computadora|escritorio|monitor|laptop|maquina))\b"
)

# Pedidos generales de cámara que también aplican a la principal si no piden vigilancia/cuarto/PTZ.
PIDE = re.compile(
    r"\b(?:camara\s*web|webcam|camara\s+principal|camara\s+frontal"
    r"|(?:ves|vez|bes|ve|veo|se\s+ve|hay|sale|muestra|pasa|aparece|esta\s+grabando)\b[^.?!]{0,25}?\b(?:la|mi|tu|esa|en)\s+camara"
    r"|(?:mira|mirar|revisa|revisar|checa|checar|chequea|ver|abre|abrir|muestra|muestrame|ensename|usa|usar|accede|enciende|activa)\b"
    r"[^.?!]{0,20}?\b(?:la|mi|tu|esa)\s+camara"
    r"|(?:mirame|checame|como\s+me\s+veo|que\s+tengo\s+(?:en|frente)))\b"
    r"(?!\s*(?:del?|de\s+mi)\s+(?:celular|cel|telefono|movil|cuarto|recamara|casa|sala|seguridad|vigilancia|steren))"
)

VER_VIVO = re.compile(
    r"\b(?:camara(?:\s*web|\s+principal)?|webcam)\b[^.?!]{0,40}?\b(?:en\s+vivo|en\s+directo|en\s+tiempo\s+real|transmision|stream|abrir|abre|ver)\b"
    r"|\b(?:en\s+vivo|transmision|video\s+en\s+vivo)\b[^.?!]{0,30}?\b(?:camara(?:\s*web|\s+principal)?|webcam)\b"
)

DESACTIVADA = (
    "La Cámara Web (Principal) está DESACTIVADA en Matick (botón «Cámara Web (Principal)» de la barra lateral): "
    "actívala para que pueda ver por ella."
)

PREDETERMINADA: dict[str, Any] = {
    "dispositivo": "",
    "auto_detectar": True,
    "ancho": 1280,
}

_CACHE_LOCK = threading.Lock()
_CACHE_DISP: list[dict[str, Any]] = []
_CACHE_TS = 0.0
_CAPTURA_LOCK = threading.Lock()

_LINEA_DISP = re.compile(r'"([^"]+)"\s+\((video|audio|none)\)\s*$')
_LINEA_ALT = re.compile(r'Alternative\s+name\s+"([^"]+)"', re.IGNORECASE)


def _archivo_conf(datos: Path) -> Path:
    return Path(datos) / "configuracion" / "camara-webcam.json"


def _archivo_permiso(datos: Path) -> Path:
    return Path(datos) / "configuracion" / "webcam-permiso.json"


def activa(datos: Path) -> bool:
    """Devuelve True si el interruptor de la Cámara Web (Principal) está encendido."""
    try:
        return bool(json.loads(_archivo_permiso(datos).read_text(encoding="utf-8")).get("activa", True))
    except (OSError, ValueError, AttributeError):
        return True


def poner_activa(datos: Path, valor: bool) -> None:
    ruta = _archivo_permiso(datos)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps({"activa": bool(valor)}), encoding="utf-8")
    tmp.replace(ruta)
    if not valor:
        VIVO.detener()


def leer(datos: Path) -> dict[str, Any]:
    ruta = _archivo_conf(datos)
    if not ruta.exists():
        return dict(PREDETERMINADA)
    try:
        conf = json.loads(ruta.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return dict(PREDETERMINADA)
    if not isinstance(conf, dict):
        return dict(PREDETERMINADA)
    return {**PREDETERMINADA, **conf}


def _es_fisica(nombre: str, alt_name: str) -> bool:
    if _PATRON_VIRTUAL.search(nombre) or _PATRON_VIRTUAL.search(alt_name):
        return False
    alt_low = alt_name.lower()
    if "\\\\?\\usb#" in alt_low or "\\\\?\\pci#" in alt_low or "\\\\?\\acpi#" in alt_low:
        return True
    if "swd\\" in alt_low:
        return False
    return True


def parsear_dispositivos_dshow(salida: str) -> list[dict[str, Any]]:
    """Extrae cámaras de video DirectShow ordenadas: primero USB físicas, luego virtuales."""
    encontrados: list[dict[str, Any]] = []
    ultimo: dict[str, Any] | None = None
    for linea in (salida or "").splitlines():
        m_disp = _LINEA_DISP.search(linea.strip())
        if m_disp:
            nombre, kind = m_disp.group(1), m_disp.group(2)
            if kind == "video":
                ultimo = {
                    "nombre": nombre,
                    "alt_name": "",
                    "orden": len(encontrados),
                }
                encontrados.append(ultimo)
            else:
                ultimo = None
            continue
        if ultimo is not None:
            m_alt = _LINEA_ALT.search(linea)
            if m_alt:
                ultimo["alt_name"] = m_alt.group(1)
                ultimo = None
    for item in encontrados:
        fisica = _es_fisica(item["nombre"], item["alt_name"])
        item["fisica"] = fisica
        item["tipo"] = "usb" if fisica else "virtual"
    encontrados.sort(
        key=lambda d: (
            not d["fisica"],
            0 if "web camera" in d["nombre"].lower() else 1,
            d["orden"],
        )
    )
    for idx, item in enumerate(encontrados):
        item["principal_sugerida"] = idx == 0
    return encontrados


def detectar_dispositivos(forzar: bool = False) -> list[dict[str, Any]]:
    """Lista las cámaras DirectShow conectadas a Windows (caché breve de 4 s)."""
    global _CACHE_DISP, _CACHE_TS
    ahora = time.time()
    with _CACHE_LOCK:
        if not forzar and (ahora - _CACHE_TS) < 4.0 and _CACHE_TS > 0.0:
            return [dict(x) for x in _CACHE_DISP]
    if not FFMPEG.exists():
        return []
    cmd = [str(FFMPEG), "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            timeout=6.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        salida = ((r.stderr or b"") + b"\n" + (r.stdout or b"")).decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        salida = ""
    lista = parsear_dispositivos_dshow(salida)
    with _CACHE_LOCK:
        _CACHE_DISP = [dict(x) for x in lista]
        _CACHE_TS = time.time()
    return lista


def resolver_dispositivo(datos: Path, forzar: bool = False) -> dict[str, Any] | None:
    """Devuelve la cámara web principal elegida o autodetectada (prioriza física USB)."""
    lista = detectar_dispositivos(forzar=forzar)
    if not lista:
        return None
    conf = leer(datos)
    elegida = str(conf.get("dispositivo", "")).strip()
    if elegida:
        for item in lista:
            if item["nombre"] == elegida or (item["alt_name"] and item["alt_name"] == elegida):
                # Si auto_detectar está activo y la guardada era virtual pero ahora hay USB física, prioriza USB.
                if conf.get("auto_detectar", True) and not item["fisica"] and any(d["fisica"] for d in lista):
                    break
                return {**item, "origen_seleccion": "configurada"}
    principal = lista[0]
    return {**principal, "origen_seleccion": "auto"}


def disponible(datos: Path | None = None, forzar: bool = False) -> bool:
    """Indica si existe al menos una cámara web conectada (física primero)."""
    if datos is not None:
        return resolver_dispositivo(datos, forzar=forzar) is not None
    return bool(detectar_dispositivos(forzar=forzar))


def _etiqueta_entrada_ffmpeg(disp: dict[str, Any], lista: list[dict[str, Any]]) -> str:
    """Usa el nombre legible salvo duplicados; si hay nombres repetidos usa alt_name DirectShow."""
    iguales = sum(1 for x in lista if x["nombre"] == disp["nombre"])
    if iguales > 1 and disp.get("alt_name"):
        return "video=" + disp["alt_name"]
    return "video=" + disp["nombre"]


def _opencv_disponible() -> bool:
    """El worker usa el entorno local que ya trae OpenCV y no carga Torch en el servidor."""
    return OPENCV_PYTHON.is_file() and OPENCV_WORKER.is_file()


def _comando_opencv_worker(
    disp: dict[str, Any], ancho: int, fps: int = 10, stream: bool = False
) -> list[str]:
    """Construye la captura OpenCV con el índice DirectShow original del dispositivo elegido."""
    cmd = [
        str(OPENCV_PYTHON),
        str(OPENCV_WORKER),
        "--device-index",
        str(max(0, int(disp.get("orden", 0)))),
        "--width",
        str(max(320, min(1920, int(ancho)))),
        "--fps",
        str(max(1, min(30, int(fps)))),
    ]
    if stream:
        cmd.append("--stream")
    return cmd


def _capturar_con_opencv(datos: Path, disp: dict[str, Any], ancho: int, espera: float) -> bytes:
    """Captura un JPEG sin guardar el cuadro en disco; usa el OpenCV ya instalado en Matick."""
    if not _opencv_disponible():
        raise OSError("No está disponible el entorno local de OpenCV para la cámara web.")
    try:
        r = subprocess.run(
            _comando_opencv_worker(disp, ancho=ancho),
            capture_output=True,
            timeout=max(1.0, float(espera)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise OSError("OpenCV no recibió un cuadro de la cámara web a tiempo.") from None
    except OSError as exc:
        raise OSError("No pude iniciar la captura OpenCV: %s" % str(exc)[:180]) from None
    if r.returncode != 0 or not r.stdout.startswith(b"\xff\xd8") or not r.stdout.endswith(b"\xff\xd9"):
        detalle = _detalle_error_captura(r.stderr)
        raise OSError("OpenCV no pudo capturar la cámara web: %s" % detalle)
    return r.stdout


def _detalle_error_captura(stderr: bytes | str | None) -> str:
    """Prioriza el error de entrada de DirectShow sobre el resumen genérico de FFmpeg."""
    if isinstance(stderr, bytes):
        salida = stderr.decode("utf-8", "replace")
    else:
        salida = str(stderr or "")
    lineas = [linea.strip() for linea in salida.splitlines() if linea.strip()]
    if not lineas:
        return "sin detalle"
    causa = [
        linea for linea in lineas
        if re.search(
            r"\b(error|failed|could not|unable|permission|access denied|device[^\n]{0,80}(?:busy|in use|unavailable)|"
            r"no such|not found|timed out|input/output)\b",
            linea,
            re.IGNORECASE,
        )
    ]
    candidatas = causa[-3:] if causa else lineas[-1:]
    return " · ".join(linea[-180:] for linea in candidatas)[-400:]


def estado(datos: Path, forzar: bool = False) -> str:
    """Devuelve "" si la Cámara Web (Principal) está lista, o la razón en español."""
    if not activa(datos):
        return DESACTIVADA
    if not FFMPEG.exists():
        return "Falta ffmpeg en tools\\ffmpeg\\bin\\ffmpeg.exe (se necesita para leer la cámara web)."
    if resolver_dispositivo(datos, forzar=forzar) is None:
        return (
            "No detecté ninguna cámara web conectada en Windows. Conecta tu cámara USB o haz clic en "
            "«Detectar cámaras» en Configuración → Cámara."
        )
    return ""


def _resumen_base(datos: Path, forzar: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
    conf = leer(datos)
    lista = detectar_dispositivos(forzar=forzar)
    disp = None
    elegida = str(conf.get("dispositivo", "")).strip()
    if elegida:
        for item in lista:
            if item["nombre"] == elegida or (item["alt_name"] and item["alt_name"] == elegida):
                if conf.get("auto_detectar", True) and not item["fisica"] and any(d["fisica"] for d in lista):
                    break
                disp = {**item, "origen_seleccion": "configurada"}
                break
    if disp is None and lista:
        disp = {**lista[0], "origen_seleccion": "auto"}
    return conf, lista, disp


def resumen_estado(datos: Path, forzar: bool = False) -> dict[str, Any]:
    conf, lista, disp = _resumen_base(datos, forzar=forzar)
    tiene_cuadro = VIVO.ultimo_cuadro(max_edad=3.0) is not None
    return {
        "nombre_visible": "Cámara Web (Principal)",
        "activa": activa(datos),
        "detectada": disp is not None,
        "dispositivo": disp["nombre"] if disp else "",
        "tipo": disp["tipo"] if disp else "",
        "fisica": bool(disp and disp.get("fisica")),
        "origen_seleccion": disp.get("origen_seleccion", "") if disp else "",
        "auto_detectar": bool(conf.get("auto_detectar", True)),
        "dispositivos_count": len(lista),
        "vivo_activo": VIVO.en_uso(),
        "error_vivo": _detalle_error_captura(VIVO.error.encode("utf-8", "replace")) if VIVO.error else "",
        "en_vivo": bool(VIVO.en_uso() and tiene_cuadro),
    }


def ajustes_publicos(datos: Path, forzar: bool = False) -> dict[str, Any]:
    conf, lista, disp = _resumen_base(datos, forzar=forzar)
    return {
        "nombre_visible": "Cámara Web (Principal)",
        "activa": activa(datos),
        "ffmpeg": FFMPEG.exists(),
        "detectada": disp is not None,
        "fisica_detectada": any(d["fisica"] for d in lista),
        "seleccionada": disp["nombre"] if disp else "",
        "dispositivo_guardado": str(conf.get("dispositivo", "")),
        "auto_detectar": bool(conf.get("auto_detectar", True)),
        "ancho": int(conf.get("ancho") or 1280),
        "dispositivos": lista,
        "origen_seleccion": disp.get("origen_seleccion", "") if disp else "",
    }


def guardar_ajustes(datos: Path, nuevos: dict[str, Any]) -> None:
    conf = leer(datos)
    if "activa" in nuevos:
        poner_activa(datos, nuevos.get("activa") is True)
    if "auto_detectar" in nuevos:
        conf["auto_detectar"] = nuevos["auto_detectar"] is True
    if "dispositivo" in nuevos:
        conf["dispositivo"] = str(nuevos["dispositivo"]).strip()[:180]
    if "ancho" in nuevos:
        try:
            conf["ancho"] = max(320, min(1920, int(nuevos["ancho"])))
        except (TypeError, ValueError):
            pass
    ruta = _archivo_conf(datos)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)


def cuadro_jpeg(datos: Path, ligera: bool = False, ancho: int = 1280, espera: float = 10.0) -> bytes:
    """Devuelve en 0 ms el cuadro actual del stream continuo en vivo, o captura uno arrancando el flujo continuo."""
    falta = estado(datos)
    if falta:
        raise OSError(falta)
    # 1) Si el flujo continuo en tiempo real ya tiene un cuadro fresco (< 1.5 s), lo regresa al instante.
    vivo = VIVO.ultimo_cuadro(max_edad=1.5)
    if vivo:
        return vivo
    # 2) Arranca el flujo continuo persistente mientras esté prendida y espera el primer cuadro vivo.
    if VIVO.iniciar_fondo(datos):
        vivo_wait = VIVO.esperar_cuadro(timeout=min(4.5, float(espera)))
        if vivo_wait:
            return vivo_wait
    conf, lista, disp = _resumen_base(datos, forzar=False)
    if disp is None:
        raise OSError("No hay ninguna cámara web conectada.")
    ancho_ef = min(int(conf.get("ancho") or 1280), 640 if ligera else int(ancho))
    entrada = _etiqueta_entrada_ffmpeg(disp, lista)
    cmd = [
        str(FFMPEG),
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "dshow",
        "-rtbufsize",
        "50M",
        "-i",
        entrada,
        "-frames:v",
        "1",
        "-vf",
        "scale='min(%d,iw)':-2" % ancho_ef,
        "-q:v",
        "4",
        "-f",
        "image2",
        "-c:v",
        "mjpeg",
        "pipe:1",
    ]
    with _CAPTURA_LOCK:
        vivo2 = VIVO.ultimo_cuadro(max_edad=1.5)
        if vivo2:
            return vivo2
        try:
            r = subprocess.run(
                cmd,
                capture_output=True,
                timeout=espera,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise OSError("La cámara web (%s) no respondió a tiempo." % disp["nombre"]) from None
    if r.returncode != 0 or not r.stdout.startswith(b"\xff\xd8"):
        detalle = _detalle_error_captura(r.stderr)
        try:
            return _capturar_con_opencv(datos, disp, ancho_ef, espera)
        except OSError as exc:
            raise OSError(
                "No pude capturar imagen de la cámara web (%s): %s. Respaldo OpenCV: %s"
                % (disp["nombre"], detalle, str(exc)[:180])
            ) from None
    return r.stdout


class VideoWebcamEnVivo:
    """Flujo MJPEG continuo en tiempo real mientras la Cámara Web (Principal) esté encendida."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._nuevo = threading.Condition(self._lock)
        self._cuadro = b""
        self._cuadro_ts = 0.0
        self._num = 0
        self._visto = 0.0
        self._hilo: threading.Thread | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._persistente = threading.Event()
        self._stop = threading.Event()
        self.error = ""
        self.dispositivo_activo = ""

    def en_uso(self) -> bool:
        return bool(
            self._hilo
            and self._hilo.is_alive()
            and not self._stop.is_set()
            and (self._persistente.is_set() or (time.time() - self._visto) < 10.0)
        )

    def ultimo_cuadro(self, max_edad: float = 2.0) -> bytes | None:
        with self._lock:
            if self._cuadro and (time.time() - self._cuadro_ts) <= max_edad:
                return self._cuadro
        return None

    def esperar_cuadro(self, timeout: float = 3.0) -> bytes | None:
        """Espera brevemente a que llegue al menos un frame reciente del flujo vivo."""
        limite = time.time() + max(0.2, timeout)
        with self._nuevo:
            while not self._cuadro or (time.time() - self._cuadro_ts) > 2.0:
                rest = limite - time.time()
                if rest <= 0 or self._stop.is_set():
                    return None
                self._nuevo.wait(timeout=rest)
            return self._cuadro

    def _debe_seguir(self, datos: Path) -> bool:
        if self._stop.is_set() or not activa(datos):
            return False
        return self._persistente.is_set() or (time.time() - self._visto) < 10.0

    def _bucle(self, datos: Path) -> None:
        backend = "opencv" if _opencv_disponible() else "ffmpeg"
        while self._debe_seguir(datos):
            conf, lista, disp = _resumen_base(datos, forzar=True)
            if disp is None:
                self.error = "No encontré ninguna cámara web conectada."
                self.dispositivo_activo = ""
                if not self._persistente.is_set():
                    break
                time.sleep(2.0)
                continue
            self.dispositivo_activo = disp["nombre"]
            ancho = min(int(conf.get("ancho") or 1280), 960)
            entrada = _etiqueta_entrada_ffmpeg(disp, lista)
            if backend == "opencv":
                cmd = _comando_opencv_worker(disp, ancho=ancho, fps=10, stream=True)
            else:
                cmd = [
                    str(FFMPEG),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "dshow",
                    "-rtbufsize",
                    "50M",
                    "-fflags",
                    "nobuffer",
                    "-flags",
                    "low_delay",
                    "-i",
                    entrada,
                    "-an",
                    "-vf",
                    "fps=10,scale='min(%d,iw)':-2" % ancho,
                    "-q:v",
                    "5",
                    "-f",
                    "mjpeg",
                    "pipe:1",
                ]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            with self._lock:
                self._proc = proc
                numero_inicio = self._num
            buf = b""
            try:
                while self._debe_seguir(datos):
                    trozo = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(65536)
                    if not trozo:
                        break
                    buf += trozo
                    while True:
                        ini = buf.find(b"\xff\xd8")
                        fin = buf.find(b"\xff\xd9", ini + 2) if ini >= 0 else -1
                        if ini < 0 or fin < 0:
                            break
                        with self._nuevo:
                            self._cuadro = buf[ini:fin + 2]
                            self._cuadro_ts = time.time()
                            self._num += 1
                            self.error = ""
                            self._nuevo.notify_all()
                        buf = buf[fin + 2:]
                    if len(buf) > 4_000_000:
                        buf = b""
            finally:
                with self._lock:
                    if self._proc is proc:
                        self._proc = None
                if proc.poll() is None:
                    proc.kill()
                try:
                    err = (proc.stderr.read() or b"").decode("utf-8", "replace") if proc.stderr else ""
                except Exception:  # noqa: BLE001
                    err = ""
                if err.strip():
                    self.error = _detalle_error_captura(err)
            with self._lock:
                recibio_cuadro = self._num > numero_inicio
            if not recibio_cuadro:
                if backend == "opencv":
                    backend = "ffmpeg"
                elif _opencv_disponible():
                    backend = "opencv"
            if self._debe_seguir(datos):
                time.sleep(1.2)
        self.dispositivo_activo = ""

    def iniciar_fondo(self, datos: Path) -> bool:
        """Arranca el streaming continuo en tiempo real si la cámara web está activa y conectada."""
        if estado(datos):
            return False
        self._stop.clear()
        self._persistente.set()
        self._visto = time.time()
        with self._lock:
            if not (self._hilo and self._hilo.is_alive()):
                self._hilo = threading.Thread(
                    target=self._bucle, args=(Path(datos),), name="webcam-vivo", daemon=True
                )
                self._hilo.start()
        return True

    def detener(self) -> None:
        """Detiene inmediatamente la captura en tiempo real y limpia los cuadros en RAM."""
        self._stop.set()
        self._persistente.clear()
        self._visto = 0.0
        with self._nuevo:
            proc = self._proc
            self._proc = None
            self._cuadro = b""
            self._cuadro_ts = 0.0
            self.dispositivo_activo = ""
            self._nuevo.notify_all()
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def cuadros(self, datos: Path):
        """Generador MJPEG para /app/camara/vivo?tipo=webcam."""
        falta = estado(datos, forzar=True)
        if falta:
            raise OSError(falta)
        self._stop.clear()
        self._persistente.set()
        self._visto = time.time()
        with self._lock:
            if not (self._hilo and self._hilo.is_alive()):
                self._hilo = threading.Thread(
                    target=self._bucle, args=(Path(datos),), name="webcam-vivo", daemon=True
                )
                self._hilo.start()
            visto = self._num - 1 if self._cuadro else self._num
        while True:
            if not activa(datos) or self._stop.is_set():
                return
            with self._nuevo:
                if not self._nuevo.wait_for(lambda: self._num != visto or self._stop.is_set(), timeout=15.0):
                    return
                if self._stop.is_set():
                    return
                visto, cuadro = self._num, self._cuadro
            self._visto = time.time()
            yield cuadro


VIVO = VideoWebcamEnVivo()
