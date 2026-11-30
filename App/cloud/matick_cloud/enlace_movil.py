"""Enlace con Morlet Reloj (Android) por la red de casa, sin escribir IP ni claves.

Cómo funciona:
1. Descubrir: el teléfono manda por UDP (puerto 8789) «MORLET-RELOJ?1» a la red. Matick responde con su nombre,
   su IP y el puerto del enlace. Solo responde a direcciones privadas (192.168.x, 10.x, 172.16–31.x).
2. Emparejar: el teléfono pide permiso (POST /enlace/solicitar). Mini Clare muestra en la PC
   «Morlet Reloj quiere conectarse» con Permitir / Rechazar. Al permitir, el teléfono recibe una clave propia
   (Matick guarda solo su huella SHA-256) y desde entonces se conecta solo.
3. Usar: con esa clave, el teléfono usa unas pocas rutas de Matick (chat, Trabajo, En vivo, modelos, Mini Clare).
   El enlace las reenvía al servidor de Matick en 127.0.0.1:8787 con la identidad «matick-reloj», que no puede
   usar rutas de administración.

El enlace escucha solo en las IP privadas de esta PC (nunca en 0.0.0.0 para HTTP) y no toca el firewall:
la primera vez Windows puede preguntar si permite Python en redes privadas.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import struct
import subprocess
import socket
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from .rag_calidad import es_respuesta_fallida, limpiar_texto

PUERTO_ENLACE = 8788
PUERTO_DESCUBRIR = 8789
PREGUNTA = b"MORLET-RELOJ?1"
SOLICITUD_SEGUNDOS = 120
MAX_CUERPO = 32 * 1024 * 1024
MAX_ADJUNTO_BYTES = 60 * 1024 * 1024
LIMITE_VIDEO_BYTES_S = 3_000_000  # 3 MB/s decimales; no incluye cabeceras TCP/IP ni cifrado


def _pcm16le(muestras: Any) -> bytes:
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        audio = np.asarray(muestras, dtype=np.float32)
        if audio.ndim == 1:
            audio = audio[:, None]
        if audio.shape[1] == 1:
            audio = np.repeat(audio, 2, axis=1)
        elif audio.shape[1] > 2:
            audio = audio[:, :2]
        return (np.clip(np.nan_to_num(audio), -1.0, 1.0) * 32767).astype("<i2", copy=False).tobytes()

    datos = muestras.tolist() if hasattr(muestras, "tolist") else muestras
    if not isinstance(datos, (list, tuple)):
        datos = [datos]
    if datos and not isinstance(datos[0], (list, tuple)):
        datos = [[valor] for valor in datos]
    salida = []
    for fila in datos:
        canales = list(fila[:2]) if isinstance(fila, (list, tuple)) else [fila]
        if not canales:
            canales = [0.0]
        if len(canales) == 1:
            canales *= 2
        for valor in canales:
            muestra = float(valor)
            if math.isnan(muestra):
                muestra = 0.0
            else:
                muestra = max(-1.0, min(1.0, muestra))
            salida.append(int(muestra * 32767))
    return struct.pack("<" + "h" * len(salida), *salida)


RUTAS_GET = frozenset({
    "/v1/status", "/v1/models", "/v1/en-vivo", "/v1/capabilities", "/v1/escritorio",
    "/v1/hermes", "/v1/gemini", "/v1/gemini/investigacion", "/v1/gemini/archivo",
    "/v1/openjarvis", "/v1/graffiti", "/v1/reversa", "/v1/agentes",
    "/v1/musica", "/v1/musica/sesion", "/v1/musica/trabajo", "/v1/musica/archivo", "/v1/musica/memoria",
    "/v1/diseno-3d/memoria", "/v1/pdf/memoria",
})
RUTAS_POST = frozenset({
    "/v1/chat", "/v1/chat/completions", "/v1/adjuntos", "/v1/mascota/decir", "/v1/mascota/pedir",
    "/v1/tal/chat", "/v1/objetivo",
    "/v1/hermes/chat", "/v1/gemini/chat", "/v1/gemini/imagen", "/v1/gemini/investigacion",
    "/v1/openjarvis/chat", "/v1/graffiti/query", "/v1/models/load",
    "/v1/musica/subir", "/v1/musica/sesion", "/v1/musica/chat", "/v1/musica/stems",
    "/v1/musica/voz", "/v1/musica/voz/borrar", "/v1/musica/mezclar", "/v1/musica/vram/liberar", "/v1/musica/memoria",
    "/v1/diseno-3d/memoria", "/v1/pdf/memoria",
})


class PresupuestoVideo:
    """Descarta cuadros cuando el ancho de banda se agota; no acumula latencia esperando."""

    def __init__(self, limite: int = LIMITE_VIDEO_BYTES_S, reloj: Callable[[], float] = time.monotonic):
        self.limite = limite
        self.reloj = reloj
        self.disponible = float(limite)
        self.ultimo = reloj()

    def permitir(self, cantidad: int) -> bool:
        ahora = self.reloj()
        self.disponible = min(float(self.limite), self.disponible + max(0.0, ahora - self.ultimo) * self.limite)
        self.ultimo = ahora
        if cantidad > self.disponible:
            return False
        self.disponible -= cantidad
        return True


def _tomar_cuadro_mas_reciente(pendientes: list[Any]) -> bytes | None:
    """Descarta cuadros anteriores cuando una compresión posterior ya terminó."""
    indice = next((i for i in range(len(pendientes) - 1, -1, -1) if pendientes[i].done()), None)
    if indice is None:
        return None
    anteriores = pendientes[:indice]
    elegido = pendientes[indice]
    del pendientes[:indice + 1]
    for futuro in anteriores:
        futuro.cancel()
    return elegido.result()


def _privada(ip: str) -> bool:
    try:
        d = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if d.version != 4 or d.is_loopback or d.is_link_local:
        return False
    # Red de casa (192.168/10/172.16) o Tailscale (100.64.0.0/10) para conectarse con datos móviles
    return d.is_private or d in ipaddress.ip_network("100.64.0.0/10")


def ips_lan() -> list[str]:
    """IPv4 privadas de esta PC (la de la ruta principal primero)."""
    vistas: list[str] = []
    try:  # no envía nada: solo pregunta a Windows qué interfaz usaría
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            vistas.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            vistas.append(info[4][0])
    except OSError:
        pass
    salida: list[str] = []
    for ip in vistas:
        if _privada(ip) and ip not in salida:
            salida.append(ip)
    return salida


def _huella(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Enlace:
    def __init__(self, datos: Path, token_interno: str, puerto_matick: int,
                 avisar: Callable[[str, list[str]], None], registrar: Callable[[str, str], None]):
        self.archivo = Path(datos) / "configuracion" / "enlace-movil.json"
        self.token_interno = token_interno
        self.puerto_matick = puerto_matick
        self.avisar = avisar
        self.registrar = registrar
        self._candado = threading.Lock()
        self._pendiente: dict[str, Any] | None = None
        self._servidores: list[ThreadingHTTPServer] = []
        self._udp: socket.socket | None = None
        self.ips: list[str] = []
        self.error = ""
        self._aviso_pantalla = 0.0
        self.tunel_url = ""
        self.tunel_error = ""
        self._aviso_control = 0.0
        # Salud del Galaxy Fit 3 (vía Samsung Health → Health Connect en el teléfono). Solo en memoria.
        self._salud: dict[str, Any] | None = None
        self._salud_t = 0.0
        self._salud_pedida = 0.0
        self._salud_nueva = threading.Event()
        # Escritorio remoto: quién está viendo la pantalla ahora (solo en memoria)
        self._sesiones: dict[str, dict[str, Any]] = {}
        self._control_t = 0.0
        self._control_quien = ""
        self._modo_original: tuple[int, int, int] | None = None
        self._pantalla_cambiada_t = 0.0
        self._mando_proc: Any = None
        self._candado_mando = threading.Lock()

    # ---------------- escritorio remoto ----------------
    def remoto(self) -> dict[str, bool]:
        r = self._leer().get("remoto")
        r = r if isinstance(r, dict) else {}
        return {"ver": r.get("ver", True) is not False, "controlar": r.get("controlar", True) is not False}

    def ajustar_remoto(self, ver: Any = None, controlar: Any = None) -> dict[str, Any]:
        with self._candado:
            datos = self._leer()
            r = datos.get("remoto") if isinstance(datos.get("remoto"), dict) else {}
            if isinstance(ver, bool):
                r["ver"] = ver
            if isinstance(controlar, bool):
                r["controlar"] = controlar
            datos["remoto"] = r
            self._guardar(datos)
        if ver is False:
            self.cortar(None)
        self.registrar("aviso", "Escritorio remoto: ver pantalla %s · control %s." % (
            "permitido" if self.remoto()["ver"] else "bloqueado", "permitido" if self.remoto()["controlar"] else "bloqueado"))
        return self.estado()

    # ---------------- pantalla completa (cambia la resolución/Hz de la PC mientras juegas) ----------------
    def pantalla_completa(self, datos: dict[str, Any]) -> dict[str, Any]:
        if datos.get("activar") is False:
            return {"restaurado": self.restaurar_pantalla()}
        try:
            ancho = max(640, min(7680, int(datos.get("ancho", 2712))))
            alto = max(360, min(4320, int(datos.get("alto", 1220))))
            hz = max(30, min(500, int(datos.get("hz", 120))))
        except (TypeError, ValueError):
            raise ValueError("Resolución inválida.")
        actual = _modo_actual()
        if self._modo_original is None:
            self._modo_original = actual
        elegido, exacto = _mejor_modo(ancho, alto, hz)
        _poner_modo(*elegido)
        self._pantalla_cambiada_t = time.time()
        texto = "%dx%d a %d Hz" % elegido
        self.registrar("aviso", "Morlet Reloj: pantalla completa — la PC pasó a %s%s." % (
            texto, "" if exacto else " (tu monitor no acepta %dx%d a %d Hz; es lo más cercano)" % (ancho, alto, hz)))
        return {"aplicado": {"ancho": elegido[0], "alto": elegido[1], "hz": elegido[2]}, "exacto": exacto,
                "pedido": {"ancho": ancho, "alto": alto, "hz": hz}, "texto": texto,
                "aviso": "" if exacto else "Tu monitor no acepta %dx%d a %d Hz; puse %s. El teléfono la llena con «Llenar pantalla»." % (ancho, alto, hz, texto)}

    def restaurar_pantalla(self, espera: float = 0.0) -> bool:
        """Regresa la PC a su resolución original (al salir del visor o si nadie la ve en [espera] s)."""
        original = self._modo_original
        if original is None:
            return False

        def hacer() -> None:
            if espera and (self._sesiones or self._modo_original is None):
                return
            try:
                _poner_modo(*original)
                self.registrar("aviso", "Morlet Reloj: la PC regresó a %dx%d a %d Hz." % original)
            except OSError as exc:
                self.registrar("error", "No pude regresar la resolución: %s" % exc)
            self._modo_original = None

        if espera:
            threading.Timer(espera, hacer).start()
        else:
            hacer()
        return True

    # ---------------- mando virtual (Xbox 360 con ViGEmBus) ----------------
    def mando(self, estado: dict[str, Any]) -> None:
        import subprocess
        with self._candado_mando:
            p = self._mando_proc
            if p is None or p.poll() is not None:
                raiz = Path(__file__).resolve().parents[3]
                python = raiz / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
                if not python.exists():
                    raise OSError("Falta el runtime con vgamepad (runtime\\aprendizaje-local).")
                p = subprocess.Popen([str(python), "-u", str(Path(__file__).with_name("mando_virtual.py"))],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                primera = json.loads(p.stdout.readline() or "{}")
                if not primera.get("listo"):
                    raise OSError(primera.get("error") or "No arrancó el mando virtual.")
                self._mando_proc = p
                self.registrar("aviso", "Morlet Reloj: conecté un mando virtual de Xbox en esta PC para jugar desde el teléfono.")
            limpio = {k: estado.get(k, 0) for k in ("b", "lx", "ly", "rx", "ry", "lt", "rt")}
            try:
                p.stdin.write(json.dumps(limpio) + "\n")
                p.stdin.flush()
            except OSError:
                self._mando_proc = None
                raise OSError("Se cerró el mando virtual; vuelve a intentarlo.")

    def cortar(self, sesion: str | None) -> dict[str, Any]:
        for sid, ses in list(self._sesiones.items()):
            if sesion in (None, sid):
                ses["cortar"].set()
        return self.estado()

    def _sesiones_publicas(self) -> list[dict[str, Any]]:
        return [{"id": sid, "nombre": s["nombre"], "ip": s["ip"], "lado": s["lado"], "fps": s["fps"],
                 "captura": s.get("captura", ""), "segundos": int(time.time() - s["desde"])} for sid, s in self._sesiones.items()]

    # ---------------- salud ----------------
    def guardar_salud(self, datos: dict[str, Any]) -> None:
        limpio = {k: v for k, v in datos.items() if isinstance(k, str) and len(k) < 40
                  and isinstance(v, (int, float, str, bool, type(None), dict, list))}
        if len(json.dumps(limpio)) > 20000:
            raise ValueError("Datos de salud demasiado grandes.")
        self._salud = limpio
        self._salud_t = time.time()
        self._salud_pedida = 0.0
        self._salud_nueva.set()

    def pedido_salud(self) -> bool:
        return self._salud_pedida > 0 and time.time() - self._salud_pedida < 60

    def pedir_salud(self, espera: float = 12.0) -> tuple[dict[str, Any] | None, float]:
        """Pide datos frescos al teléfono y espera hasta [espera] s. Devuelve (datos, segundos desde que llegaron)."""
        if not self.dispositivos():
            return None, 0.0
        if time.time() - self._salud_t > 45:
            self._salud_nueva.clear()
            self._salud_pedida = time.time()
            self._salud_nueva.wait(espera)
        if self._salud is None:
            return None, 0.0
        return self._salud, time.time() - self._salud_t

    # ---------------- dispositivos guardados ----------------
    def _leer(self) -> dict[str, Any]:
        try:
            datos = json.loads(self.archivo.read_text(encoding="utf-8"))
            return datos if isinstance(datos, dict) else {}
        except (OSError, ValueError):
            return {}

    def _guardar(self, datos: dict[str, Any]) -> None:
        self.archivo.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.archivo.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.archivo)

    def dispositivos(self) -> list[dict[str, Any]]:
        return [d for d in self._leer().get("dispositivos", []) if isinstance(d, dict)]

    def _dispositivo_de(self, token: str) -> dict[str, Any] | None:
        huella = _huella(token)
        for d in self.dispositivos():
            if hmac.compare_digest(str(d.get("huella", "")), huella):
                return d
        return None

    def _marcar_uso(self, dispositivo_id: str, ip: str) -> None:
        with self._candado:
            datos = self._leer()
            for d in datos.get("dispositivos", []):
                if d.get("id") == dispositivo_id:
                    ahora = time.time()
                    if ahora - float(d.get("ultimo_t") or 0) < 30 and d.get("ip") == ip:
                        return  # no escribir el archivo en cada petición
                    d["ultimo"] = datetime.now(timezone.utc).isoformat()
                    d["ultimo_t"] = ahora
                    d["ip"] = ip
            self._guardar(datos)

    # ---------------- emparejar ----------------
    def solicitar(self, nombre: str, dispositivo: str, ip: str) -> dict[str, Any]:
        nombre = " ".join(str(nombre or "Teléfono").split())[:40] or "Teléfono"
        dispositivo = str(dispositivo or "")[:64]
        with self._candado:
            p = self._pendiente
            if p and time.time() - p["t"] < SOLICITUD_SEGUNDOS and p["estado"] == "pendiente":
                if p["dispositivo"] != dispositivo:
                    raise PermissionError("Ya hay otra solicitud esperando respuesta en la PC.")
                return {"id": p["id"], "estado": "pendiente"}
            self._pendiente = {"id": secrets.token_urlsafe(12), "nombre": nombre, "dispositivo": dispositivo,
                               "ip": ip, "estado": "pendiente", "t": time.time()}
            pid = self._pendiente["id"]
        texto = "Morlet Reloj (%s, %s) quiere conectarse a Matick. ¿Le doy permiso?" % (nombre, ip)
        self.registrar("aviso", texto)
        try:
            self.avisar(texto, ["Permitir Morlet Reloj", "Rechazar"])
        except Exception as exc:  # noqa: BLE001 - sin Mini Clare queda el aviso del Panel
            self.registrar("aviso", "No pude mostrar el aviso en Mini Clare: %s" % str(exc)[:160])
        return {"id": pid, "estado": "pendiente"}

    def responder(self, permitir: bool, pid: str | None = None) -> dict[str, Any]:
        with self._candado:
            p = self._pendiente
            if not p or p["estado"] != "pendiente" or (pid and p["id"] != pid) or time.time() - p["t"] >= SOLICITUD_SEGUNDOS:
                raise LookupError("No hay una solicitud de Morlet Reloj esperando.")
            p["estado"] = "aprobado" if permitir else "rechazado"
        self.registrar("aviso", "Morlet Reloj (%s): %s." % (p["nombre"], "permitido" if permitir else "rechazado"))
        return self.estado()

    def consultar(self, pid: str) -> dict[str, Any]:
        with self._candado:
            p = self._pendiente
            if not p or p["id"] != pid:
                return {"estado": "desconocida"}
            if p["estado"] == "pendiente" and time.time() - p["t"] >= SOLICITUD_SEGUNDOS:
                self._pendiente = None
                return {"estado": "caducada"}
            if p["estado"] == "rechazado":
                self._pendiente = None
                return {"estado": "rechazado"}
            if p["estado"] != "aprobado":
                return {"estado": "pendiente"}
            token = "morlet-" + secrets.token_hex(24)
            datos = self._leer()
            lista = [d for d in datos.get("dispositivos", []) if isinstance(d, dict) and d.get("dispositivo") != p["dispositivo"]]
            lista.append({"id": secrets.token_hex(6), "nombre": p["nombre"], "dispositivo": p["dispositivo"],
                          "huella": _huella(token), "creado": datetime.now(timezone.utc).isoformat(), "ip": p["ip"]})
            datos["dispositivos"] = lista[-8:]
            self._guardar(datos)
            self._pendiente = None
            return {"estado": "aprobado", "token": token}

    def olvidar(self, dispositivo_id: str) -> dict[str, Any]:
        with self._candado:
            datos = self._leer()
            antes = len(datos.get("dispositivos", []))
            datos["dispositivos"] = [d for d in datos.get("dispositivos", []) if d.get("id") != dispositivo_id]
            if len(datos["dispositivos"]) == antes:
                raise LookupError("Ese teléfono ya no estaba conectado.")
            self._guardar(datos)
        self.registrar("aviso", "Se desconectó un teléfono de Morlet Reloj; su clave dejó de funcionar.")
        return self.estado()

    def estado(self) -> dict[str, Any]:
        with self._candado:
            p = self._pendiente
            pendiente = None
            if p and p["estado"] == "pendiente" and time.time() - p["t"] < SOLICITUD_SEGUNDOS:
                pendiente = {"id": p["id"], "nombre": p["nombre"], "ip": p["ip"],
                             "segundos": int(SOLICITUD_SEGUNDOS - (time.time() - p["t"]))}
        return {"escuchando": bool(self._servidores), "ips": self.ips, "puerto": PUERTO_ENLACE, "error": self.error,
                "pendiente": pendiente,
                "tunel": {"url": self.tunel_url, "error": self.tunel_error},
                "remoto": {**self.remoto(), "viendo": self._sesiones_publicas(),
                           "control_hace": int(time.time() - self._control_t) if self._control_t else None,
                           "control_quien": self._control_quien},
                "dispositivos": [{"id": d.get("id"), "nombre": d.get("nombre"), "ip": d.get("ip"),
                                  "creado": d.get("creado"), "ultimo": d.get("ultimo")} for d in self.dispositivos()]}

    # ---------------- reenviar a Matick ----------------
    def reenviar(self, metodo: str, ruta: str, cuerpo: bytes | None, cabeceras: dict[str, str]):
        destino = "http://127.0.0.1:%d%s" % (self.puerto_matick, ruta)
        h = {"Authorization": "Bearer " + self.token_interno}
        for k in ("Content-Type", "Accept", "Range", "X-Nombre", "X-File-Name", "X-Matick-Client"):
            if cabeceras.get(k):
                h[k] = cabeceras[k]
        return urlopen(Request(destino, data=cuerpo, headers=h, method=metodo), timeout=900)

    # ---------------- arrancar ----------------
    def iniciar(self) -> None:
        """Abre el enlace en cada IP privada de la PC y deja un vigía que lo mantiene abierto.

        Si Matick se reinicia rápido, el Matick anterior todavía puede tener el puerto unos segundos: se reintenta
        en lugar de quedarse sin enlace (eso dejaba al teléfono con «No encontré Matick»). El vigía también abre
        el enlace en IPs nuevas (Wi-Fi que se reconecta, Tailscale) cada 20 s.
        """
        self._activo = True
        self._abrir_faltantes(aviso=True)
        if self._udp is None:
            self._abrir_udp()
        if not getattr(self, "_vigia_vivo", False):
            self._vigia_vivo = True
            threading.Thread(target=self._vigia, daemon=True, name="enlace-movil-vigia").start()
            threading.Thread(target=self._tunel, daemon=True, name="enlace-movil-tunel").start()

    def _tunel(self) -> None:
        """Túnel gratis de Cloudflare para usar Morlet Reloj con datos móviles (se reabre solo si se cae)."""
        try:
            from . import tunel_cloudflare as tc
        except ImportError:
            import tunel_cloudflare as tc  # type: ignore[no-redef]
        datos = self.archivo.parent.parent
        anuncio = ""
        while True:
            if getattr(self, "_activo", False) and self._servidores and self._leer().get("tunel", True) is not False:
                try:
                    info = tc.asegurar(datos, "http://%s:%d" % (self._servidores[0].server_address[0], PUERTO_ENLACE))
                    self.tunel_url, self.tunel_error = info["url"], ""
                    if info["url"] != anuncio:
                        anuncio = info["url"]
                        self.registrar("aviso", "Morlet Reloj fuera de casa (datos móviles): %s" % info["url"])
                except OSError as exc:
                    self.tunel_error = str(exc)[:200]
            time.sleep(60)

    def _abrir_faltantes(self, aviso: bool = False) -> None:
        self.ips = ips_lan()
        if not self.ips:
            self.error = "Esta PC no tiene una red privada (Wi-Fi o cable) activa."
            if aviso:
                self.registrar("aviso", "Morlet Reloj: " + self.error)
            return
        manejador = type("ManejadorEnlace", (_Manejador,), {"enlace": self})
        abiertas = {srv.server_address[0] for srv in self._servidores}
        nuevas, errores = [], []
        for ip in self.ips:
            if ip in abiertas:
                continue
            for intento in range(8):
                try:
                    srv = ThreadingHTTPServer((ip, PUERTO_ENLACE), manejador)
                    break
                except OSError as exc:
                    srv = None
                    if intento == 7 or getattr(exc, "winerror", None) not in (10048, 10013) and exc.errno not in (98, 48):
                        errores.append("%s (%s)" % (ip, exc))
                        break
                    time.sleep(1.5)  # el Matick anterior todavía suelta el puerto
            if srv is None:
                continue
            srv.daemon_threads = True
            self._servidores.append(srv)
            nuevas.append(ip)
            threading.Thread(target=srv.serve_forever, daemon=True, name="enlace-movil-%s" % ip).start()
        self.error = ("No pude abrir el enlace en " + ", ".join(errores) + ".") if errores and not self._servidores else ""
        if nuevas:
            self.registrar("aviso", "Morlet Reloj puede conectarse en %s:%d." % (", ".join(nuevas), PUERTO_ENLACE))
        elif errores and aviso:
            self.registrar("error", "Morlet Reloj: " + self.error)

    def _abrir_udp(self) -> None:
        ultimo: Exception | None = None
        for _ in range(8):
            u = None
            try:
                u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                u.bind(("0.0.0.0", PUERTO_DESCUBRIR))
                self._udp = u
                threading.Thread(target=self._descubrir, daemon=True, name="enlace-movil-descubrir").start()
                return
            except OSError as exc:
                if u is not None:
                    u.close()
                ultimo = exc
                time.sleep(1.5)
        self.error = (self.error + " " if self.error else "") + "Descubrimiento automático no disponible (%s)." % ultimo

    def _vigia(self) -> None:
        while True:
            time.sleep(20)
            if not getattr(self, "_activo", False):
                continue
            try:
                self._abrir_faltantes()
                if self._udp is None:
                    self._abrir_udp()
            except Exception as exc:  # noqa: BLE001 - el vigía nunca debe morir
                self.error = "Vigía del enlace: %s" % str(exc)[:160]

    def _descubrir(self) -> None:
        nombre = socket.gethostname()[:40]
        while self._udp is not None:
            try:
                datos, (ip, puerto) = self._udp.recvfrom(256)
            except OSError:
                return
            if datos.strip() != PREGUNTA or not _privada(ip):
                continue
            # Responde con la IP de esta PC que está en la misma red que el teléfono.
            propia = next((x for x in self.ips if x.rsplit(".", 1)[0] == ip.rsplit(".", 1)[0]), self.ips[0] if self.ips else "")
            respuesta = json.dumps({
                "matick": True, "nombre": nombre, "ip": propia, "puerto": PUERTO_ENLACE,
                "v": 2, "version_matick": "2.0", "marca": "Morlet · Matick Studio LM v2.0",
            }).encode("utf-8")
            try:
                self._udp.sendto(respuesta, (ip, puerto))
            except OSError:
                pass

    def detener(self) -> None:
        self._activo = False
        for srv in self._servidores:
            srv.shutdown()
            srv.server_close()
        self._servidores = []
        if self._udp is not None:
            u, self._udp = self._udp, None
            u.close()


class _Manejador(BaseHTTPRequestHandler):
    enlace: Enlace
    protocol_version = "HTTP/1.1"
    server_version = "MatickEnlace/1"

    def log_message(self, *args: Any) -> None:  # sin ruido en la consola de Matick
        return

    def _json(self, estado: int, datos: dict[str, Any]) -> None:
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(estado)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _cliente_ok(self) -> bool:
        if not _privada(self.client_address[0]):
            self._json(HTTPStatus.FORBIDDEN, {"error": "Solo dispositivos de la red de casa."})
            return False
        return True

    def _cuerpo(self) -> bytes | None:
        try:
            largo = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            largo = -1
        if largo < 0 or largo > MAX_CUERPO:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Mensaje demasiado grande (máx. 32 MB)."})
            return None
        return self.rfile.read(largo) if largo else b""

    def _dispositivo(self) -> dict[str, Any] | None:
        auth = self.headers.get("Authorization", "")
        d = self.enlace._dispositivo_de(auth[7:]) if auth.startswith("Bearer ") and len(auth) < 200 else None
        if not d:
            time.sleep(0.4)  # frena los intentos a ciegas
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "Este teléfono no está emparejado con Matick.", "emparejar": True})
            return None
        self.enlace._marcar_uso(str(d.get("id")), self.client_address[0])
        return d

    def do_GET(self) -> None:
        if not self._cliente_ok():
            return
        ruta = urlsplit(self.path)
        if ruta.path == "/enlace/novedades":
            if self._dispositivo():
                from . import ideas_feed
                self._json(HTTPStatus.OK, ideas_feed.consultar())
            return
        if ruta.path == "/enlace/hola":
            self._json(HTTPStatus.OK, {
                "matick": True, "nombre": socket.gethostname()[:40],
                "v": 2, "version_matick": "2.0", "marca": "Morlet · Matick Studio LM v2.0",
            })
            return
        if ruta.path == "/enlace/v2/estado":
            if self._dispositivo():
                self._v2_estado()
            return
        if ruta.path == "/enlace/modelo-e2b":
            if self._dispositivo():
                self._modelo_e2b((parse_qs(ruta.query).get("archivo") or ["modelo"])[0])
            return
        if ruta.path == "/enlace/estado":
            pid = (parse_qs(ruta.query).get("id") or [""])[0][:40]
            self._json(HTTPStatus.OK, self.enlace.consultar(pid))
            return
        if ruta.path in ("/enlace/pantalla", "/enlace/transmision"):
            d = self._dispositivo()
            if not d:
                return
            if not self.enlace.remoto()["ver"]:
                self._json(HTTPStatus.FORBIDDEN, {"error": "Ver la pantalla está bloqueado en el Panel de Matick (tarjeta Morlet Reloj)."})
                return
            if ruta.path == "/enlace/pantalla":
                self._pantalla(parse_qs(ruta.query))
            else:
                self._transmision(parse_qs(ruta.query), d)
            return
        if ruta.path == "/enlace/audio":
            if not self._dispositivo():
                return
            if not self.enlace.remoto()["ver"]:
                self._json(HTTPStatus.FORBIDDEN, {"error": "El audio remoto está bloqueado en el Panel de Matick."})
                return
            self._audio_pc()
            return
        if ruta.path == "/enlace/tunel":
            if self._dispositivo():
                self._json(HTTPStatus.OK, {"url": self.enlace.tunel_url})
            return
        if ruta.path == "/enlace/salud/pedido":
            if self._dispositivo():
                self._json(HTTPStatus.OK, {"pedido": self.enlace.pedido_salud()})
            return
        if ruta.path == "/enlace/portapapeles":
            if self._dispositivo():
                from . import portapapeles_pc
                try:
                    desde = int((parse_qs(ruta.query).get("desde") or ["0"])[0])
                except ValueError:
                    desde = 0
                self._json(HTTPStatus.OK, portapapeles_pc.ultimo(desde))
            return
        if ruta.path.startswith("/enlace/camara/"):
            if self._dispositivo():
                self._camara_get(ruta.path, parse_qs(ruta.query))
            return
        if ruta.path == "/enlace/archivo":
            if self._dispositivo():
                self._archivo((parse_qs(ruta.query).get("ruta") or [""])[0])
            return
        if ruta.path == "/enlace/archivo/thumb":
            if self._dispositivo():
                q = parse_qs(ruta.query)
                self._archivo_thumb((q.get("ruta") or [""])[0], (q.get("lado") or ["480"])[0])
            return
        if ruta.path in ("/enlace/musica", "/enlace/musica.css", "/enlace/musica.js"):
            # Interfaz web móvil de Música Studio para Morlet Reloj (autenticada por token en JS/WebView)
            mapa_web = {
                "/enlace/musica": ("musica-movil.html", "text/html; charset=utf-8"),
                "/enlace/musica.css": ("musica.css", "text/css; charset=utf-8"),
                "/enlace/musica.js": ("musica.js", "text/javascript; charset=utf-8"),
            }
            fname, mime = mapa_web[ruta.path]
            arch = Path(__file__).parent / "web" / fname
            if not arch.is_file():
                self._json(HTTPStatus.NOT_FOUND, {"error": "Vista Música Studio no encontrada."})
                return
            payload_m = arch.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload_m)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload_m)
            return
        if ruta.path not in RUTAS_GET:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Ruta no disponible para Morlet Reloj."})
            return
        if self._dispositivo():
            self._pasar("GET", None)

    def _subir(self) -> None:
        """Recibe un archivo del celular (cabecera X-Nombre) y lo guarda en «Descargas +\\Del celular»."""
        from urllib.parse import unquote
        from . import portapapeles_pc
        try:
            largo = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            largo = -1
        if largo <= 0 or largo > portapapeles_pc.MAX_BYTES:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Archivo vacío o de más de 200 MB."})
            return
        partes, restante = [], largo
        while restante > 0:
            trozo = self.rfile.read(min(restante, 1 << 20))
            if not trozo:
                break
            partes.append(trozo)
            restante -= len(trozo)
        if restante:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "El archivo llegó incompleto."})
            return
        nombre = unquote(self.headers.get("X-Nombre", "archivo"))[:150]
        destino = portapapeles_pc.guardar_del_celular(nombre, b"".join(partes))
        self.enlace.registrar("aviso", "📱 Morlet Reloj envió esto: «%s» (Descargas + › Del celular)" % destino.name[:80])
        self._json(HTTPStatus.OK, {"ruta": str(destino), "nombre": destino.name,
                                   "tipo": "imagen" if destino.suffix.lower() in portapapeles_pc.IMAGENES else "archivo"})

    def _v2_estado(self) -> None:
        """Resumen unificado de Matick Studio LM v2.0 para Morlet Reloj v2.0."""
        from . import __version__ as matick_ver
        from . import camara_movil
        raiz = Path(__file__).resolve().parents[3]
        raiz_datos = raiz / "datos"

        def _pedir_json(ruta_v1: str) -> dict[str, Any]:
            try:
                with self.enlace.reenviar("GET", ruta_v1, None, {"Accept": "application/json"}) as resp:
                    if 200 <= resp.status < 300:
                        d = json.loads(resp.read().decode("utf-8", "replace"))
                        return d if isinstance(d, dict) else {}
            except Exception:  # noqa: BLE001
                pass
            return {}

        vivo = _pedir_json("/v1/en-vivo?desde=999999999")
        escritorio = _pedir_json("/v1/escritorio")
        hermes = _pedir_json("/v1/hermes")
        gemini = _pedir_json("/v1/gemini")
        openjarvis = _pedir_json("/v1/openjarvis")
        graffiti = _pedir_json("/v1/graffiti")
        reversa = _pedir_json("/v1/reversa")
        musica = _pedir_json("/v1/musica")
        cam = camara_movil.estado(raiz_datos)

        carp_e2b = raiz / "modelos" / "Modelos IA" / "Matick Gemma 4 E2B + Mexicano v4"
        gguf_e2b = carp_e2b / "Matick-Gemma-4-E2B-Mexicano-v4-Q4_K_M.gguf"
        mm_e2b = carp_e2b / "mmproj-Matick-Gemma-4-E2B-Mexicano-v4-Vision-BF16.gguf"

        self._json(HTTPStatus.OK, {
            "version": matick_ver,
            "marca": "Morlet · Matick Studio LM v" + matick_ver,
            "modelo": vivo.get("modelo") or {},
            "embeddings": vivo.get("embeddings") or {},
            "decision": vivo.get("decision") or {},
            "escritorio": {
                "activo": bool(escritorio.get("activo")),
                "aislado": bool(escritorio.get("aislado")),
            },
            "camaras": {
                "principal": cam.get("principal") or {},
                "vigilancia": cam.get("vigilancia") or {},
                "pensando": cam.get("pensando") or "",
            },
            "hermes": {
                "instalado": bool(hermes.get("instalado")),
                "version": str(hermes.get("version") or ""),
                "proveedor": str((hermes.get("config") or {}).get("proveedor") or "matick"),
            },
            "gemini": {
                "disponible": bool(gemini.get("clave_configurada") or gemini.get("listo")),
                "modelos_chat": [m.get("id") for m in (gemini.get("modelos_chat") or []) if isinstance(m, dict)][:6],
            },
            "openjarvis": {
                "encendido": bool(openjarvis.get("encendido") or openjarvis.get("api_ok")),
                "modelo": str(openjarvis.get("modelo_actual") or ""),
                "vision": bool(openjarvis.get("vision")),
            },
            "graffiti": {
                "instalado": bool(graffiti.get("installed")),
                "mapa_listo": bool(graffiti.get("map_ready")),
            },
            "reversa": {
                "disponible": True,
                "analisis_total": len(reversa.get("historial") or []) if isinstance(reversa.get("historial"), list) else 0,
            },
            "musica": {
                "disponible": bool(musica.get("runtime_listo")),
                "acestep_listo": bool(musica.get("acestep_listo")),
                "qwen_tts_listo": bool(musica.get("qwen_tts_listo")),
                "demucs_listo": bool(musica.get("demucs_listo")),
                "canciones_total": len(musica.get("canciones") or []) if isinstance(musica.get("canciones"), list) else 0,
                "voces_total": len(musica.get("voces") or []) if isinstance(musica.get("voces"), list) else 0,
            },
            "modelo_local_e2b": {
                "disponible": gguf_e2b.is_file(),
                "nombre": gguf_e2b.name,
                "bytes": gguf_e2b.stat().st_size if gguf_e2b.is_file() else 0,
                "mmproj_disponible": mm_e2b.is_file(),
                "mmproj_nombre": mm_e2b.name,
                "mmproj_bytes": mm_e2b.stat().st_size if mm_e2b.is_file() else 0,
            },
        })

    def _modelo_e2b(self, cual: str) -> None:
        """Envía por LAN (con soporte Range) Matick-Gemma-4-E2B-Mexicano-v4 o su mmproj a Morlet Reloj."""
        raiz = Path(__file__).resolve().parents[3]
        carp = raiz / "modelos" / "Modelos IA" / "Matick Gemma 4 E2B + Mexicano v4"
        archivo = (carp / "mmproj-Matick-Gemma-4-E2B-Mexicano-v4-Vision-BF16.gguf") if cual == "mmproj" else (
            carp / "Matick-Gemma-4-E2B-Mexicano-v4-Q4_K_M.gguf"
        )
        if not archivo.is_file():
            self._json(HTTPStatus.NOT_FOUND, {"error": "No encontré el archivo local de Matick Gemma 4 E2B en la PC."})
            return
        total = archivo.stat().st_size
        inicio = 0
        fin = total - 1
        rango = self.headers.get("Range", "")
        parcial = False
        m_r = re.match(r"bytes=(\d+)-(\d*)", rango.strip())
        if m_r:
            inicio = min(total - 1, max(0, int(m_r.group(1))))
            if m_r.group(2):
                fin = min(total - 1, max(inicio, int(m_r.group(2))))
            parcial = True
        largo = fin - inicio + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT if parcial else HTTPStatus.OK)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(largo))
        if parcial:
            self.send_header("Content-Range", f"bytes {inicio}-{fin}/{total}")
        self.send_header("Content-Disposition", f'attachment; filename="{archivo.name}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with archivo.open("rb") as f:
            f.seek(inicio)
            restante = largo
            while restante > 0:
                trozo = f.read(min(262144, restante))
                if not trozo:
                    break
                self.wfile.write(trozo)
                restante -= len(trozo)

    def _camara_get(self, ruta: str, query: dict[str, list[str]] | None = None) -> None:
        """Cámaras para el teléfono: principal (Webcam USB) y vigilancia (Steren)."""
        from . import camara_movil
        raiz_datos = Path(__file__).resolve().parents[3] / "datos"
        tipo_cam = ((query or {}).get("camara") or ["vigilancia"])[0].strip().lower()
        try:
            if ruta == "/enlace/camara/estado":
                self._json(HTTPStatus.OK, camara_movil.estado(raiz_datos))
            elif ruta == "/enlace/camara/cuadro":
                jpg = (camara_movil.cuadro_principal(raiz_datos) if tipo_cam in ("principal", "webcam")
                       else camara_movil.VIVO.cuadro(raiz_datos))
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
            elif ruta == "/enlace/camara/audio":
                fuente = camara_movil.audio(raiz_datos)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    for trozo in fuente:
                        self.wfile.write(trozo)
                        self.wfile.flush()
                except OSError:
                    pass  # el teléfono dejó de escuchar
                finally:
                    fuente.close()
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Ruta de cámara desconocida."})
        except (OSError, ValueError) as exc:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)[:240]})

    def _resolver_archivo_descargas(self, pedido: str) -> tuple[Path, Path | None]:
        """Resuelve de forma segura una ruta o enlace interno de Matick dentro de «Descargas +»."""
        from urllib.parse import unquote
        from .pdf_matick import CARPETA
        base = CARPETA.parent.resolve()
        limpio = unquote(str(pedido or "").strip())[:600]
        if not limpio:
            return base, None
        cand: Path | None = None
        if limpio.startswith("/app/blender/"):
            rel = limpio[len("/app/blender/"):].strip("/")
            if rel and not rel.startswith(("abrir/", "carpeta/")):
                cand = base / "Modelos 3D" / "Blender" / rel
        elif limpio.startswith("/app/freecad/"):
            rel = limpio[len("/app/freecad/"):].strip("/")
            if rel and not rel.startswith(("abrir/", "carpeta/")):
                cand = base / "Modelos 3D" / "FreeCAD" / rel
        elif limpio.startswith("/app/pdf/ver/"):
            rel = limpio[len("/app/pdf/ver/"):].strip("/")
            if rel:
                cand = base / "Documentos" / rel
        else:
            p_raw = Path(limpio)
            cand = p_raw if p_raw.is_absolute() else (base / limpio.lstrip("/\\"))
        if cand is None:
            return base, None
        try:
            archivo = cand.resolve()
            musica_base = (base.parent / "datos" / "musica").resolve()
            if (archivo.is_relative_to(base) or archivo.is_relative_to(musica_base)) and archivo.is_file():
                return base, archivo
        except (OSError, ValueError):
            pass
        return base, None

    def _archivo_thumb(self, pedido: str, lado_raw: str) -> None:
        """Entrega una miniatura JPEG rápida de imágenes y vistas previas 3D dentro de «Descargas +»."""
        _, archivo = self._resolver_archivo_descargas(pedido)
        if archivo is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Miniatura no disponible para esta ruta."})
            return
        try:
            lado = max(120, min(960, int(lado_raw)))
        except ValueError:
            lado = 480
        ext = archivo.suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}:
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Solo se generan miniaturas de imágenes."})
            return
        try:
            from PIL import Image
            import io
            with Image.open(archivo) as img:
                im = img.convert("RGB")
                im.thumbnail((lado, lado), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=82, optimize=True)
                datos = buf.getvalue()
        except Exception as exc:  # noqa: BLE001
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "No pude generar la miniatura: " + str(exc)[:160]})
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "private, max-age=300")
        self.end_headers()
        self.wfile.write(datos)

    def _archivo(self, pedido: str) -> None:
        """Entrega al teléfono un archivo que Matick creó en «Descargas +» (PDF, 3D, imagen, video, office). Sin ruta: los 20 más nuevos."""
        base, archivo = self._resolver_archivo_descargas(pedido)
        if not pedido:
            lista = sorted((p for p in base.rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
            self._json(HTTPStatus.OK, {"archivos": [{"ruta": str(p), "nombre": p.name, "bytes": p.stat().st_size,
                                                    "fecha": int(p.stat().st_mtime)} for p in lista]})
            return
        if archivo is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Solo se entregan archivos que Matick creó en «Descargas +»."})
            return
        largo = archivo.stat().st_size
        if largo > 200 * 1024 * 1024:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "El archivo pesa más de 200 MB."})
            return
        tipo = {
            ".pdf": "application/pdf",
            ".txt": "text/plain; charset=utf-8",
            ".md": "text/plain; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".mp4": "video/mp4",
            ".mov": "video/quicktime",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".glb": "model/gltf-binary",
            ".gltf": "model/gltf+json",
            ".stl": "model/stl",
            ".obj": "text/plain; charset=utf-8",
            ".3mf": "model/3mf",
            ".fbx": "application/octet-stream",
            ".blend": "application/octet-stream",
            ".step": "application/step",
            ".stp": "application/step",
            ".fcstd": "application/octet-stream",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".csv": "text/csv; charset=utf-8",
            ".html": "text/html; charset=utf-8",
            ".py": "text/plain; charset=utf-8",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".zip": "application/zip",
        }.get(archivo.suffix.lower(), "application/octet-stream")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(largo))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with archivo.open("rb") as f:
            while trozo := f.read(65536):
                self.wfile.write(trozo)
        self.enlace.registrar("aviso", "Morlet Reloj descargó «%s»." % archivo.name[:80])

    def _guardar_rag_movil(self, datos: dict[str, Any]) -> dict[str, Any]:
        """Sincronización unidireccional Morlet Reloj → Matick Studio LM (PC y modo Trabajo).

        Guarda notas, recordatorios, hallazgos de búsqueda de medios y resúmenes de chat del celular
        en RAGs/colecciones/morlet_reloj/documentos/morlet_reloj_sync.md. Nunca copia RAGs de la PC al celular
        y filtra secretos o datos de salud sensibles.
        """
        from .rag import _sanitize_text
        raiz = Path(__file__).resolve().parents[3]
        carpeta = raiz / "RAGs" / "colecciones" / "morlet_reloj" / "documentos"
        carpeta.mkdir(parents=True, exist_ok=True)
        leeme = carpeta.parent / "LEEME.md"
        if not leeme.exists():
            leeme.write_text(
                "# Morlet Reloj · RAG sincronizado del celular\n\n"
                "Conocimiento sincronizado unidireccionalmente desde Morlet Reloj (POCO F6) hacia Matick Studio LM.\n"
                "Disponible en Matick PC y en el modo Trabajo remoto; nunca se copia de vuelta al Chat local del celular.\n",
                encoding="utf-8",
            )

        dispositivo = _sanitize_text(str(datos.get("dispositivo") or "POCO F6").strip()[:60])
        fecha_iso = time.strftime("%Y-%m-%d %H:%M:%S")
        notas = datos.get("notas") if isinstance(datos.get("notas"), list) else []
        recordatorios = datos.get("recordatorios") if isinstance(datos.get("recordatorios"), list) else []
        hallazgos = datos.get("hallazgos_medios") if isinstance(datos.get("hallazgos_medios"), list) else []
        chat = datos.get("conversacion") if isinstance(datos.get("conversacion"), list) else []

        filtro_sensible = re.compile(
            r"(?i)\b(contrase[ñn]a|password|api[_ -]?key|token|bearer|cvv|nip|pin\b|pulso|frecuencia cardiaca|spo2|oxigeno en sangre)\b"
        )

        def _limpio(txt: Any, maximo: int = 600) -> str:
            s = _sanitize_text(str(txt or "").strip())
            if not s or filtro_sensible.search(s):
                return ""
            return s[:maximo]

        secciones = [
            f"# RAG sincronizado desde Morlet Reloj ({dispositivo})",
            "",
            f"- **Última sincronización:** {fecha_iso}",
            "- **Dirección:** Unidireccional (Morlet Reloj → Matick Studio LM PC y modo Trabajo remoto).",
            "",
        ]

        n_notas = 0
        if notas:
            secciones.append("## Notas guardadas en el teléfono")
            for item in notas[:60]:
                if isinstance(item, dict):
                    t = _limpio(item.get("texto"), 400)
                    f = _limpio(item.get("fecha"), 40)
                else:
                    t, f = _limpio(item, 400), ""
                if t:
                    secciones.append(f"- {f + ' · ' if f else ''}{t}")
                    n_notas += 1
            secciones.append("")

        n_recs = 0
        if recordatorios:
            secciones.append("## Recordatorios locales del teléfono")
            for item in recordatorios[:40]:
                if isinstance(item, dict):
                    t = _limpio(item.get("texto"), 300)
                    f = _limpio(item.get("fecha"), 40)
                    if t:
                        secciones.append(f"- [{f or 'pendiente'}] {t}")
                        n_recs += 1
            secciones.append("")

        n_hall = 0
        if hallazgos:
            secciones.append("## Hallazgos de fotos, videos y audio en el teléfono")
            for item in hallazgos[:40]:
                if isinstance(item, dict):
                    q = _limpio(item.get("consulta"), 180)
                    r = _limpio(item.get("resultado"), 600)
                    f = _limpio(item.get("fecha"), 40)
                    if r and es_respuesta_fallida(r):
                        continue          # «no puedo / no tengo acceso» no es un hallazgo: enseñaría a Matick que no puede
                    if q or r:
                        secciones.append(f"### {q or 'Búsqueda en galería'} ({f or fecha_iso})")
                        secciones.append(r)
                        secciones.append("")
                        n_hall += 1

        n_chat = 0
        if chat:
            secciones.append("## Memoria reciente del Chat local de Morlet Reloj")
            for item in chat[-30:]:
                if isinstance(item, dict):
                    rol = "Morlet" if str(item.get("role")) == "user" else "Mini Clare (local)"
                    txt = _limpio(item.get("content"), 500)
                    if txt and not (rol != "Morlet" and es_respuesta_fallida(txt)):
                        secciones.append(f"- **{rol}:** {txt}")
                        n_chat += 1
            secciones.append("")

        cuerpo = limpiar_texto("\n".join(secciones)[:22000])
        destino = carpeta / "morlet_reloj_sync.md"
        temporal = destino.with_suffix(".tmp")
        temporal.write_text(cuerpo, encoding="utf-8")
        os.replace(temporal, destino)
        self.enlace.registrar(
            "aviso",
            f"🔄 RAG de Morlet Reloj sincronizado → Matick PC ({n_notas} notas, {n_recs} recordatorios, {n_hall} hallazgos, {n_chat} turnos).",
        )
        return {
            "ok": True,
            "archivo": str(destino.relative_to(raiz).as_posix()),
            "notas": n_notas,
            "recordatorios": n_recs,
            "hallazgos": n_hall,
            "chat": n_chat,
        }

    def do_POST(self) -> None:
        if not self._cliente_ok():
            return
        ruta = urlsplit(self.path).path
        if ruta == "/enlace/subir":  # archivo del celular (compartir / portapapeles): hasta 200 MB, se lee aparte
            if self._dispositivo():
                self._subir()
            return
        if ruta in ("/v1/adjuntos", "/v1/musica/subir"):  # adjuntos (60 MB) o stems/audio para Música Studio (120 MB)
            if self._dispositivo():
                limite_sub = 120 * 1024 * 1024 if ruta == "/v1/musica/subir" else MAX_ADJUNTO_BYTES
                try:
                    largo_adj = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    largo_adj = -1
                if largo_adj <= 0 or largo_adj > limite_sub:
                    self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": f"Archivo vacío o mayor a {limite_sub // (1024 * 1024)} MB."})
                    return
                partes_adj, restante_adj = [], largo_adj
                while restante_adj > 0:
                    trozo_adj = self.rfile.read(min(restante_adj, 1 << 20))
                    if not trozo_adj:
                        break
                    partes_adj.append(trozo_adj)
                    restante_adj -= len(trozo_adj)
                if restante_adj:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": "El archivo llegó incompleto."})
                    return
                self._pasar("POST", b"".join(partes_adj))
            return
        cuerpo = self._cuerpo()
        if cuerpo is None:
            return
        if ruta == "/enlace/portapapeles":
            if self._dispositivo():
                from . import portapapeles_pc
                try:
                    datos = json.loads(cuerpo or b"{}")
                    datos = datos if isinstance(datos, dict) else {}
                    hecho = portapapeles_pc.poner_en_pc(datos)
                    muestra = (str(datos.get("texto") or "").strip().replace("\n", " ")[:90] if hecho == "texto"
                               else Path(str(datos.get("ruta") or "")).name)
                    aviso = "📱 Morlet Reloj envió esto: «%s»" % muestra  # se ve en En vivo y en el globo de Mini Clare
                    self.enlace.registrar("aviso", aviso)
                    try:
                        self.enlace.avisar(aviso + " (ya está en tu portapapeles)", [])
                    except Exception:  # noqa: BLE001 - el globo es opcional
                        pass
                    self._json(HTTPStatus.OK, {"hecho": hecho})
                except (ValueError, OSError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:240]})
            return
        if ruta == "/enlace/solicitar":
            try:
                datos = json.loads(cuerpo or b"{}")
                r = self.enlace.solicitar(datos.get("nombre", ""), datos.get("dispositivo", ""), self.client_address[0])
                self._json(HTTPStatus.OK, r)
            except PermissionError as exc:
                self._json(HTTPStatus.TOO_MANY_REQUESTS, {"error": str(exc)})
            except (ValueError, AttributeError):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Solicitud inválida."})
            return
        if ruta == "/enlace/camara/mover":
            if self._dispositivo():
                from . import camara_movil
                try:
                    datos = json.loads(cuerpo or b"{}")
                    raiz_datos = Path(__file__).resolve().parents[3] / "datos"
                    self._json(HTTPStatus.OK, {"hecho": camara_movil.mover(raiz_datos, str(datos.get("direccion", "")),
                                                                            str(datos.get("cantidad", "poco")))})
                except (ValueError, OSError, AttributeError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:240]})
            return
        if ruta == "/enlace/voz":
            if self._dispositivo():
                t0 = time.time()
                try:
                    texto_voz = transcribir_nota(cuerpo)
                    _avisar_audio(texto_voz, True, (time.time() - t0) * 1000)
                    self._json(HTTPStatus.OK, {"texto": texto_voz})
                except (ValueError, OSError, RuntimeError) as exc:
                    _avisar_audio(str(exc)[:240], False, (time.time() - t0) * 1000)
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:240]})
            return
        if ruta in ("/enlace/pantalla-completa", "/enlace/mando"):
            if not self._dispositivo():
                return
            if not self.enlace.remoto()["controlar"]:
                self._json(HTTPStatus.FORBIDDEN, {"error": "El control está bloqueado en el Panel de Matick (tarjeta Morlet Reloj)."})
                return
            try:
                datos = json.loads(cuerpo or b"{}")
                if not isinstance(datos, dict):
                    raise ValueError
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON inválido."})
                return
            try:
                if ruta == "/enlace/mando":
                    self.enlace.mando(datos)
                    self._json(HTTPStatus.OK, {"ok": True})
                else:
                    self._json(HTTPStatus.OK, self.enlace.pantalla_completa(datos))
            except (ValueError, OSError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:240]})
            return
        if ruta == "/enlace/rag-movil":
            if not self._dispositivo():
                return
            try:
                datos = json.loads(cuerpo or b"{}")
                if not isinstance(datos, dict):
                    raise ValueError
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON inválido para RAG móvil."})
                return
            try:
                resumen = self._guardar_rag_movil(datos)
                self._json(HTTPStatus.OK, resumen)
            except (ValueError, OSError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:240]})
            return
        if ruta in ("/enlace/control", "/enlace/salud"):
            if not self._dispositivo():
                return
            try:
                datos = json.loads(cuerpo or b"{}")
                if not isinstance(datos, dict):
                    raise ValueError
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON inválido."})
                return
            if ruta == "/enlace/salud":
                try:
                    self.enlace.guardar_salud(datos)
                except ValueError as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._json(HTTPStatus.OK, {"ok": True})
                return
            if not self.enlace.remoto()["controlar"]:
                self._json(HTTPStatus.FORBIDDEN, {"error": "El control táctil está bloqueado en el Panel de Matick (tarjeta Morlet Reloj)."})
                return
            try:
                control_pc(datos)
            except (ValueError, OSError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:200]})
                return
            ahora = time.time()
            self.enlace._control_t = ahora
            self.enlace._control_quien = str((self.enlace._dispositivo_de(self.headers.get("Authorization", "")[7:]) or {}).get("nombre", "Teléfono"))
            if ahora - self.enlace._aviso_control > 120:
                self.enlace._aviso_control = ahora
                self.enlace.registrar("aviso", "Morlet Reloj está controlando el mouse y el teclado de esta PC desde el teléfono.")
            self._json(HTTPStatus.OK, {"ok": True})
            return
        if ruta not in RUTAS_POST:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Ruta no disponible para Morlet Reloj."})
            return
        if self._dispositivo():
            self._pasar("POST", cuerpo)

    def _pantalla(self, q: dict[str, list[str]]) -> None:
        """Modo Live del teléfono: un cuadro JPEG del monitor principal (o el pedido), reducido para la red."""
        try:
            lado = max(320, min(1600, int((q.get("lado") or ["1024"])[0])))
        except ValueError:
            lado = 1024
        try:
            from PIL import ImageGrab  # Pillow ya viene en el runtime de Matick
            import io
            img = ImageGrab.grab(all_screens=False).convert("RGB")
            img.thumbnail((lado, lado))
            salida = io.BytesIO()
            img.save(salida, "JPEG", quality=72, optimize=True)
            datos = salida.getvalue()
        except Exception as exc:  # noqa: BLE001
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "No pude capturar la pantalla: %s" % str(exc)[:160]})
            return
        ahora = time.time()
        if ahora - self.enlace._aviso_pantalla > 90:
            self.enlace._aviso_pantalla = ahora
            self.enlace.registrar("aviso", "Morlet Reloj está viendo tu pantalla en el modo Live del teléfono.")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(datos)

    def _transmision(self, q: dict[str, list[str]], dispositivo: dict[str, Any]) -> None:
        """Ver la PC desde el teléfono (estilo Steam Link): cuadros JPEG seguidos (MJPEG) hasta que el teléfono corta.

        Captura con DXGI (hasta la frecuencia del monitor; GDI si no se puede), comprime en 3 hilos y manda solo
        cuadros nuevos (más uno cada segundo para que el teléfono sepa que sigue vivo). ancho×alto es la caja máxima
        (se conserva la proporción de la PC); lado es el formato anterior (caja cuadrada).
        """
        def num(clave: str, defecto: int, bajo: int, alto: int) -> int:
            try:
                return max(bajo, min(alto, int((q.get(clave) or [str(defecto)])[0])))
            except ValueError:
                return defecto
        lado = num("lado", 1280, 320, 3840)
        caja = (num("ancho", lado, 320, 3840), num("alto", lado, 180, 3840))
        fps, calidad = num("fps", 30, 2, 120), num("calidad", 60, 25, 92)
        limite_mbps = num("mbps", 0, 0, 500)
        try:
            from PIL import Image, ImageDraw, ImageGrab
            import io
            from concurrent.futures import ThreadPoolExecutor
        except ImportError:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Falta Pillow en el runtime de Matick."})
            return
        captura = None
        try:
            from captura_dxgi import CapturaDXGI
        except ImportError:
            CapturaDXGI = None  # noqa: N806
        try:
            captura = CapturaDXGI(0) if CapturaDXGI else None
        except Exception as exc:  # noqa: BLE001 - sin DXGI se usa GDI (más lento)
            self.enlace.registrar("aviso", "Captura rápida DXGI no disponible (%s); uso la normal." % str(exc)[:120])
        sid = secrets.token_hex(4)
        cortar = threading.Event()
        self.enlace._sesiones[sid] = {"nombre": str(dispositivo.get("nombre") or "Teléfono"), "ip": self.client_address[0],
                                      "lado": "%dx%d" % caja, "fps": fps, "desde": time.time(), "cortar": cortar,
                                      "captura": "DXGI" if captura else "GDI"}
        self.enlace.registrar("aviso", "Morlet Reloj empezó a ver esta PC (%dx%d, %d FPS, captura %s)."
                              % (caja[0], caja[1], fps, "DXGI" if captura else "GDI"))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=cuadro")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def comprimir(img: Any) -> bytes:
            if isinstance(img, tuple):  # cuadro crudo de DXGI: se convierte aquí, en el hilo de compresión
                ancho_real, alto_real = img[2], img[3]
                escala = min(caja[0] / ancho_real, caja[1] / alto_real, 1.0)
                img = CapturaDXGI.imagen(None, img, (max(1, int(ancho_real * escala)), max(1, int(alto_real * escala))))
            else:
                ancho_real, alto_real = img.size
                escala = min(caja[0] / ancho_real, caja[1] / alto_real, 1.0)
                if escala < 1.0:
                    img = img.resize((max(1, int(ancho_real * escala)), max(1, int(alto_real * escala))), Image.BILINEAR, reducing_gap=2.0)
            cx, cy = _cursor()
            if cx is not None:
                x, y, r = cx * img.size[0] / ancho_real, cy * img.size[1] / alto_real, max(4, img.size[0] // 220)
                ImageDraw.Draw(img).ellipse((x - r, y - r, x + r, y + r), fill=(255, 196, 36), outline=(0, 0, 0))
            salida = io.BytesIO()
            img.save(salida, "JPEG", quality=calidad)
            return salida.getvalue()

        pausa = 1.0 / fps
        ultimo_img = None
        ultimo_envio = 0.0
        pendientes: list[Any] = []
        presupuesto = PresupuestoVideo(limite_mbps * 125_000) if limite_mbps else None
        try:
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix="link-jpeg") as hilos:
                while not cortar.is_set() and self.enlace.remoto()["ver"]:
                    t0 = time.perf_counter()
                    img = None
                    if captura is not None:
                        try:
                            img = captura.cuadro_crudo(max(1, int(pausa * 1000)))
                        except OSError:
                            captura = None
                    else:
                        img = ImageGrab.grab(all_screens=False).convert("RGB")
                    if img is not None:
                        ultimo_img = img
                    elif ultimo_img is not None and time.time() - ultimo_envio > 1.0:
                        img = ultimo_img  # la pantalla no cambió: un cuadro por segundo para mantener viva la conexión
                    if img is not None:
                        pendientes.append(hilos.submit(comprimir, img))
                    # se mandan en orden; si hay atraso se descartan los viejos (mejor latencia que cola)
                    while len(pendientes) > 4:
                        pendientes.pop(0).cancel()
                    datos = _tomar_cuadro_mas_reciente(pendientes)
                    if datos is not None and (not presupuesto or presupuesto.permitir(len(datos) + 100)):
                        cabecera = b"--cuadro\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(datos)
                        self.wfile.write(cabecera + datos + b"\r\n")
                        self.wfile.flush()
                        ultimo_envio = time.time()
                    espera = pausa - (time.perf_counter() - t0)
                    if espera > 0.001:
                        time.sleep(espera)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.enlace._sesiones.pop(sid, None)
            if captura is not None:
                captura.cerrar()
            if not self.enlace._sesiones:
                self.enlace.restaurar_pantalla(espera=10.0)
        self.enlace.registrar("aviso", "Morlet Reloj dejó de ver esta PC." + (" (cortado desde el Panel)" if cortar.is_set() else ""))

    def _audio_pc(self) -> None:
        """Envía PCM estéreo del loopback de Windows; nunca usa el micrófono."""
        grabador = None

        def cerrar_grabador() -> None:
            if grabador is not None:
                try:
                    grabador.__exit__(None, None, None)
                except Exception as exc:
                    self.enlace.registrar("aviso", "No pude cerrar la captura de audio de Windows: %s" % str(exc)[:120])

        try:
            import soundcard as sc
            salida = sc.default_speaker()
            if salida is None:
                raise RuntimeError("Windows no tiene una salida de audio predeterminada.")
            loopback = sc.get_microphone(id=str(salida.name), include_loopback=True)
            grabador = loopback.recorder(samplerate=48000, channels=2)
            grabador.__enter__()
            primer_bloque = _pcm16le(grabador.record(numframes=960))
        except ImportError:
            cerrar_grabador()
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "Falta soundcard para capturar el audio de salida de Windows. Instala App/cloud/requirements-audio.txt en el runtime de Matick."
            })
            return
        except Exception as exc:
            cerrar_grabador()
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {
                "error": "No pude abrir el loopback WASAPI de Windows: " + str(exc)[:180]
            })
            return

        self.close_connection = True
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream; format=s16le; rate=48000; channels=2")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(primer_bloque)
            self.wfile.flush()
            while True:
                self.wfile.write(_pcm16le(grabador.record(numframes=960)))
                self.wfile.flush()
        except OSError:
            pass
        finally:
            cerrar_grabador()

    def _pasar(self, metodo: str, cuerpo: bytes | None) -> None:
        cab = {
            "Content-Type": self.headers.get("Content-Type", ""),
            "Accept": self.headers.get("Accept", ""),
            "Range": self.headers.get("Range", ""),
            "X-Nombre": self.headers.get("X-Nombre", ""),
            "X-File-Name": self.headers.get("X-File-Name", ""),
            "X-Matick-Client": self.headers.get("X-Matick-Client", ""),
        }
        try:
            r = self.enlace.reenviar(metodo, self.path, cuerpo, cab)
            estado, tipo = r.status, r.headers.get("Content-Type", "application/json")
        except HTTPError as exc:
            r, estado, tipo = exc, exc.code, exc.headers.get("Content-Type", "application/json")
        except (URLError, OSError) as exc:
            self._json(HTTPStatus.BAD_GATEWAY, {"error": "Matick no respondió en esta PC: %s" % str(exc)[:200]})
            return
        with r:
            self.send_response(estado)
            self.send_header("Content-Type", tipo)
            for h_name in ("Accept-Ranges", "Content-Range", "Content-Length", "Content-Disposition"):
                h_val = r.headers.get(h_name)
                if h_val:
                    self.send_header(h_name, h_val)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while True:  # en trozos: el chat en vivo (SSE) y audio streaming llegan sin esperar todo
                trozo = r.read1(16384) if hasattr(r, "read1") else r.read(16384)
                if not trozo:
                    break
                self.wfile.write(trozo)
                self.wfile.flush()


# ---------------- notas de voz de Morlet Reloj ----------------
_VOZ_LOCK = threading.Lock()


def _avisar_audio(texto: str, ok: bool, ms: float) -> None:
    """Deja constancia en «Mascota / API» de que la siguiente petición de Morlet Reloj llegó por voz."""
    try:
        from . import envivo
        envivo.audio_externo("Matick Reloj", texto, ok, ms)
    except Exception:  # noqa: BLE001 - nunca rompe la nota de voz
        pass


def transcribir_nota(audio: bytes) -> str:
    """Nota de voz (WAV u otro formato) → texto local con faster-whisper (CUDA/CPU) y respaldo whisper.cpp."""
    if not audio or len(audio) < 400:
        raise ValueError("La nota de voz llegó vacía.")
    try:
        from . import audio_local, habla_natural
        with _VOZ_LOCK:
            # beam 5 + prompt es-MX: más fiel con habla natural; en GPU tarda apenas un poco más.
            res = audio_local.transcribir_bytes(audio, mime="audio/wav", nombre="nota-reloj.wav", idioma="es",
                                                timeout=90.0, prompt=habla_natural.PROMPT_NOTA_VOZ, beam=5)
        texto = habla_natural.pulir(str(res.get("texto") or ""))
        if texto:
            return texto
        raise ValueError("No se entendió nada en la nota de voz. Habla un poco más cerca del micrófono.")
    except ValueError:
        raise
    except Exception:
        pass
    if len(audio) < 2000 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise ValueError("La nota de voz llegó vacía o no es WAV.")
    raiz = Path(__file__).resolve().parents[3]
    base = raiz / "Motores de Inferencia" / "whisper.cpp"
    clis = sorted(base.glob("*/Release/whisper-cli.exe"), key=lambda p: p.parent.parent.name, reverse=True)
    modelos = sorted(base.glob("ggml-*.bin"), key=lambda p: p.stat().st_size, reverse=True)
    if not clis or not modelos:
        raise RuntimeError("No hay motor de transcripción disponible (revisa faster-whisper o whisper.cpp).")
    carpeta = raiz / "datos" / "temporales" / "notas-voz"
    carpeta.mkdir(parents=True, exist_ok=True)
    archivo = carpeta / ("nota-%d-%s.wav" % (int(time.time() * 1000), secrets.token_hex(3)))
    archivo.write_bytes(audio)
    try:
        with _VOZ_LOCK:  # una a la vez: whisper usa todos los núcleos
            r = subprocess.run([str(clis[0]), "-m", str(modelos[0]), "-l", "es", "-nt", "-np",
                                "--prompt", "Plática en español de México con Mini Clare, Matick y Morlet.", "-f", str(archivo)],
                               capture_output=True, timeout=80, cwd=str(clis[0].parent),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("La transcripción tardó demasiado.") from exc
    finally:
        try:
            archivo.unlink()
        except OSError:
            pass
    texto = " ".join(r.stdout.decode("utf-8", "replace").split()).strip()
    texto = re.sub(r"\[(?:BLANK_AUDIO|M[ÚU]SICA|MUSIC|silencio)\]|\((?:m[úu]sica|silencio)\)", "", texto, flags=re.I).strip()
    try:
        from . import habla_natural
        texto = habla_natural.pulir(texto)
    except Exception:
        pass
    if not texto:
        raise ValueError("No se entendió nada en la nota de voz. Habla un poco más cerca del micrófono.")
    return texto


# ---------------- control del mouse y teclado (solo Windows) ----------------
def _cursor() -> tuple[float | None, float | None]:
    """Posición del cursor en píxeles físicos del monitor principal (para dibujarlo en la transmisión)."""
    try:
        import ctypes
        from ctypes import wintypes
        p = wintypes.POINT()
        if not ctypes.windll.user32.GetPhysicalCursorPos(ctypes.byref(p)):
            return None, None
        return float(p.x), float(p.y)
    except (AttributeError, OSError):
        return None, None


_TECLAS = {"enter": 0x0D, "borrar": 0x08, "esc": 0x1B, "tab": 0x09, "espacio": 0x20, "izquierda": 0x25, "arriba": 0x26,
           "derecha": 0x27, "abajo": 0x28, "inicio": 0x24, "fin": 0x23, "suprimir": 0x2E, "win": 0x5B,
           "repag": 0x21, "avpag": 0x22, "f5": 0x74, "f11": 0x7A}


def control_pc(datos: dict[str, Any]) -> None:
    """Acciones del «control táctil»: x, y van de 0 a 1 sobre el monitor principal (independiente del DPI)."""
    import ctypes
    from ctypes import wintypes
    if os.name != "nt":
        raise OSError("El control remoto solo funciona en Windows.")
    user32 = ctypes.windll.user32

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def enviar(*entradas: INPUT) -> None:
        arr = (INPUT * len(entradas))(*entradas)
        user32.SendInput(len(entradas), arr, ctypes.sizeof(INPUT))

    def raton(flags: int, x: int = 0, y: int = 0, data: int = 0) -> INPUT:
        i = INPUT(type=0)
        i.u.mi = MOUSEINPUT(x, y, data & 0xFFFFFFFF, flags, 0, 0)
        return i

    def tecla(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        i = INPUT(type=1)
        i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

    accion = str(datos.get("accion", ""))
    MOVE, ABS, LDOWN, LUP, RDOWN, RUP, WHEEL = 0x0001, 0x8000, 0x0002, 0x0004, 0x0008, 0x0010, 0x0800
    if accion in ("mover", "clic", "doble", "derecho", "bajar", "subir"):
        try:
            x = min(1.0, max(0.0, float(datos.get("x", 0.5))))
            y = min(1.0, max(0.0, float(datos.get("y", 0.5))))
        except (TypeError, ValueError):
            raise ValueError("Coordenadas inválidas.")
        ax, ay = int(x * 65535), int(y * 65535)
        enviar(raton(MOVE | ABS, ax, ay))
        if accion == "clic":
            enviar(raton(LDOWN), raton(LUP))
        elif accion == "doble":
            enviar(raton(LDOWN), raton(LUP), raton(LDOWN), raton(LUP))
        elif accion == "derecho":
            enviar(raton(RDOWN), raton(RUP))
        elif accion == "bajar":
            enviar(raton(LDOWN))
        elif accion == "subir":
            enviar(raton(LUP))
    elif accion == "rueda":
        try:
            pasos = max(-20, min(20, int(datos.get("pasos", 0))))
        except (TypeError, ValueError):
            raise ValueError("Pasos inválidos.")
        enviar(raton(WHEEL, data=pasos * 120))
    elif accion == "texto":
        texto = str(datos.get("texto", ""))[:500]
        UNICODE, UP = 0x0004, 0x0002
        for ch in texto:
            if ch == "\n":
                enviar(tecla(0x0D), tecla(0x0D, flags=UP))
                continue
            codigo = ord(ch)
            if codigo > 0xFFFF:
                continue  # emojis fuera del plano básico: se omiten
            enviar(tecla(0, codigo, UNICODE), tecla(0, codigo, UNICODE | UP))
    elif accion == "tecla":
        vk = _TECLAS.get(str(datos.get("tecla", "")))
        if vk is None:
            raise ValueError("Tecla no permitida.")
        enviar(tecla(vk), tecla(vk, flags=0x0002))
    else:
        raise ValueError("Acción de control desconocida.")


# ---------------- modos de pantalla de Windows ----------------
def _devmode():
    import ctypes
    from ctypes import wintypes

    class DEVMODEW(ctypes.Structure):
        _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
                    ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                    ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG), ("dmDisplayOrientation", wintypes.DWORD),
                    ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                    ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                    ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                    ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
                    ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
                    ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
                    ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]
    d = DEVMODEW()
    d.dmSize = ctypes.sizeof(DEVMODEW)
    return d


def _modo_actual() -> tuple[int, int, int]:
    import ctypes
    d = _devmode()
    ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(d))
    return int(d.dmPelsWidth), int(d.dmPelsHeight), int(d.dmDisplayFrequency)


def _modos() -> set[tuple[int, int, int]]:
    import ctypes
    d = _devmode()
    salida, i = set(), 0
    while ctypes.windll.user32.EnumDisplaySettingsW(None, i, ctypes.byref(d)):
        salida.add((int(d.dmPelsWidth), int(d.dmPelsHeight), int(d.dmDisplayFrequency)))
        i += 1
    return salida


def _mejor_modo(ancho: int, alto: int, hz: int) -> tuple[tuple[int, int, int], bool]:
    """El modo exacto si el monitor lo acepta; si no, el más grande con proporción parecida y la frecuencia más cercana."""
    modos = _modos()
    if (ancho, alto, hz) in modos:
        return (ancho, alto, hz), True
    if not modos:
        raise OSError("Windows no reportó modos de pantalla.")
    prop = ancho / alto
    mejor_hz = min({m[2] for m in modos}, key=lambda f: (abs(f - hz), -f))
    candidatos = [m for m in modos if m[2] == mejor_hz]
    elegido = max(candidatos, key=lambda m: (-round(abs(m[0] / m[1] - prop), 1), m[0] * m[1]))
    return elegido, False


def _poner_modo(ancho: int, alto: int, hz: int) -> None:
    import ctypes
    d = _devmode()
    d.dmPelsWidth, d.dmPelsHeight, d.dmDisplayFrequency = ancho, alto, hz
    d.dmFields = 0x00080000 | 0x00100000 | 0x00400000  # DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    r = ctypes.windll.user32.ChangeDisplaySettingsExW(None, ctypes.byref(d), None, 0x4, None)  # CDS_FULLSCREEN: temporal
    if r != 0:
        raise OSError("Windows no aceptó %dx%d a %d Hz (código %d)." % (ancho, alto, hz, r))
