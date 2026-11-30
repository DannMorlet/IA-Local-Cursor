"""Bot de Discord «Matick Studio LM» (2026-11-22), solo con la biblioteca estándar de Python.

- Corre dentro del servidor de Matick como un hilo; se conecta al Gateway de Discord por WebSocket (wss) y
  contesta por la API REST de Discord. No instala nada ni abre puertos.
- Habla con Matick por http://127.0.0.1 con una clave interna propia (rol «discord», nueva en cada arranque,
  solo puede usar /v1/chat). Nunca usa la clave general.
- Solo obedece a los usuarios autorizados (y, si se permite, al dueño del servidor de Discord).
- Configuración: datos/configuracion/discord-bot.json (el token del bot lo pega Morlet; aquí nunca se imprime).
  Se relee sola cada ~20 s: al pegar el token el bot se conecta sin reiniciar Matick.
- Estado (sin secretos): datos/discord/estado.json.
"""
from __future__ import annotations

import base64
import json
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import envivo

API = "https://discord.com/api/v10"
GATEWAY = ("gateway.discord.gg", 443, "/?v=10&encoding=json")
INTENTS = 1 | 512 | 4096 | 32768          # GUILDS, GUILD_MESSAGES, DIRECT_MESSAGES, MESSAGE_CONTENT
PERMISOS = 1024 | 2048 | 16384 | 32768 | 65536   # ver canales, enviar, enlaces, adjuntar archivos, leer historial
UA = "DiscordBot (https://localhost, 1.0) MatickStudioLM"
MAX_ADJUNTO = 10 * 1024 * 1024
MAX_HISTORIAL = 40
# Archivos que se adjuntan: solo los creados/modificados en ESTE pedido; uno anterior solo si se pide mandarlo.
PIDE_ENVIO = re.compile(r"\b(?:m[aá]nd|env[ií]|p[aá]s|reenv|comp[aá]rt|adj[uú]nt)\w*(?:lo|la|los|las)\b|\b(m[aá]nd|env[ií]|p[aá]s|adjunt|comparte|s[uú]b|dame|d[aá]melo|reenv)\w*\b.*\b(archivo|pdf|documento|word|excel|imagen|foto|video|audio|presentaci[oó]n|zip|lo|la|los|las)\b", re.I | re.S)


def archivos_del_pedido(archivos: list[Path], desde: float, texto_pedido: str) -> list[Path]:
    if PIDE_ENVIO.search(texto_pedido or ""):
        return archivos
    nuevos = []
    for p in archivos:
        try:
            if p.stat().st_mtime >= desde - 2:
                nuevos.append(p)
        except OSError:
            pass
    return nuevos

CONFIG_DEFECTO: dict[str, Any] = {
    "activo": True,
    "token": "",
    "nombre": "Matick Studio LM",
    "usuarios_permitidos": [],
    "permitir_dueno_servidor": True,
    "canales": ["ia"],
    "responder_dm": True,
    "responder_menciones": True,
    "modo": "chat",
}


class _Cerrado(Exception):
    def __init__(self, codigo: int) -> None:
        super().__init__("WebSocket cerrado (%d)" % codigo)
        self.codigo = codigo


class _WS:
    """Cliente WebSocket mínimo (RFC 6455) para el Gateway; un solo hilo lee y escribe."""

    def __init__(self, host: str, puerto: int, ruta: str) -> None:
        crudo = socket.create_connection((host, puerto), timeout=30)
        self.s = ssl.create_default_context().wrap_socket(crudo, server_hostname=host)
        clave = base64.b64encode(os.urandom(16)).decode("ascii")
        self.s.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nUser-Agent: %s\r\n\r\n"
                        % (ruta, host, clave, UA)).encode("ascii"))
        resp = b""
        while b"\r\n\r\n" not in resp:
            trozo = self.s.recv(4096)
            if not trozo:
                raise ConnectionError("Discord cerró la conexión durante el saludo")
            resp += trozo
            if len(resp) > 65536:
                raise ConnectionError("Saludo WebSocket inválido")
        cabeza, self.buf = resp.split(b"\r\n\r\n", 1)
        if b" 101 " not in cabeza.split(b"\r\n", 1)[0] + b" ":
            raise ConnectionError("Discord no aceptó el WebSocket: %s" % cabeza.split(b"\r\n", 1)[0][:120].decode("latin-1"))
        self.parcial = b""

    def _sacar(self) -> tuple[bool, int, bytes] | None:
        b = self.buf
        if len(b) < 2:
            return None
        n, i = b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, i = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, i = struct.unpack(">Q", b[2:10])[0], 10
        mascara = b""
        if b[1] & 0x80:
            if len(b) < i + 4:
                return None
            mascara, i = b[i:i + 4], i + 4
        if len(b) < i + n:
            return None
        datos = b[i:i + n]
        if mascara:
            datos = bytes(x ^ mascara[k % 4] for k, x in enumerate(datos))
        self.buf = b[i + n:]
        return bool(b[0] & 0x80), b[0] & 0x0F, datos

    def recibir(self, espera: float) -> str | None:
        limite = time.time() + espera
        while True:
            marco = self._sacar()
            if marco:
                fin, op, datos = marco
                if op == 8:
                    raise _Cerrado(struct.unpack(">H", datos[:2])[0] if len(datos) >= 2 else 1000)
                if op == 9:
                    self._enviar(10, datos)
                    continue
                if op == 10:
                    continue
                self.parcial += datos
                if fin:
                    m, self.parcial = self.parcial, b""
                    return m.decode("utf-8", "replace")
                continue
            resto = limite - time.time()
            if resto <= 0:
                return None
            self.s.settimeout(resto)
            try:
                trozo = self.s.recv(65536)
            except (socket.timeout, TimeoutError, ssl.SSLWantReadError):
                return None
            if not trozo:
                raise _Cerrado(1006)
            self.buf += trozo

    def _enviar(self, op: int, datos: bytes) -> None:
        n = len(datos)
        cabeza = bytes([0x80 | op])
        if n < 126:
            cabeza += bytes([0x80 | n])
        elif n < 65536:
            cabeza += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            cabeza += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mascara = os.urandom(4)
        self.s.settimeout(30)
        self.s.sendall(cabeza + mascara + bytes(x ^ mascara[k % 4] for k, x in enumerate(datos)))

    def enviar_json(self, obj: Any) -> None:
        self._enviar(1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def cerrar(self) -> None:
        try:
            self._enviar(8, struct.pack(">H", 1000))
        except OSError:
            pass
        try:
            self.s.close()
        except OSError:
            pass


class BotDiscord:
    def __init__(self, data_root: Path, puerto: int, token_matick: str,
                 buscar_archivos: Callable[[Any], list[Path]]) -> None:
        self.data_root = Path(data_root)
        self.puerto = puerto
        self.token_matick = token_matick
        self.buscar_archivos = buscar_archivos
        self.parar = threading.Event()
        self.yo = ""
        self.canales: dict[str, str] = {}
        self.duenos: set[str] = set()
        self.servidores: dict[str, str] = {}
        self.historial: dict[str, list[dict[str, str]]] = {}
        self.candados: dict[str, threading.Lock] = {}
        self.avisados: set[str] = set()
        self.renombrado = False
        self._token_bot = ""
        self._estado: dict[str, Any] = {}

    # ------------------------------------------------------------------ configuración y estado
    @property
    def ruta_config(self) -> Path:
        return self.data_root / "configuracion" / "discord-bot.json"

    def leer_config(self) -> dict[str, Any]:
        cfg = dict(CONFIG_DEFECTO)
        try:
            datos = json.loads(self.ruta_config.read_text(encoding="utf-8"))
            if isinstance(datos, dict):
                cfg.update(datos)
        except FileNotFoundError:
            self.ruta_config.parent.mkdir(parents=True, exist_ok=True)
            self.ruta_config.write_text(json.dumps(CONFIG_DEFECTO, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError):
            pass
        cfg["token"] = str(cfg.get("token") or "").strip()
        if cfg["token"].lower().startswith("bot "):
            cfg["token"] = cfg["token"][4:].strip()
        cfg["usuarios_permitidos"] = [str(x) for x in (cfg.get("usuarios_permitidos") or [])]
        cfg["canales"] = [str(x).lower().lstrip("#") for x in (cfg.get("canales") or [])]
        return cfg

    def _guardar_estado(self, **cambios: Any) -> None:
        self._estado.update(cambios)
        self._estado["actualizado"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            ruta = self.data_root / "discord" / "estado.json"
            ruta.parent.mkdir(parents=True, exist_ok=True)
            tmp = ruta.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._estado, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(ruta)
        except OSError:
            pass

    # ------------------------------------------------------------------ REST de Discord
    def _rest(self, metodo: str, ruta: str, cuerpo: Any = None, tipo: str = "application/json") -> Any:
        if isinstance(cuerpo, bytes):
            datos = cuerpo
        elif cuerpo is not None:
            datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
        else:
            datos = b"" if metodo == "POST" else None
        for _ in range(4):
            cab = {"Authorization": "Bot " + self._token_bot, "User-Agent": UA}
            if datos:
                cab["Content-Type"] = tipo
            try:
                with urlopen(Request(API + ruta, data=datos, method=metodo, headers=cab), timeout=120) as r:
                    texto = r.read()
                    return json.loads(texto) if texto else {}
            except HTTPError as exc:
                if exc.code == 429:
                    try:
                        espera = float(json.loads(exc.read() or b"{}").get("retry_after", 1))
                    except (ValueError, AttributeError):
                        espera = 1.0
                    time.sleep(min(max(espera, 0.5), 30))
                    continue
                raise
        raise RuntimeError("Discord limitó las peticiones (429) demasiadas veces")

    def _escribiendo(self, canal: str, listo: threading.Event) -> None:
        while not listo.is_set() and self.leer_config().get("activo"):
            try:
                self._rest("POST", "/channels/%s/typing" % canal)
            except (HTTPError, URLError, OSError, RuntimeError):
                pass
            listo.wait(8)

    def _enviar(self, canal: str, texto: str, responder_a: str | None = None, archivos: list[Path] | None = None) -> None:
        texto = texto.strip() or "(sin texto)"
        trozos: list[str] = []
        while texto:
            if len(texto) <= 1900:
                trozos.append(texto)
                break
            corte = texto.rfind("\n", 0, 1900)
            corte = corte if corte > 800 else 1900
            trozos.append(texto[:corte])
            texto = texto[corte:].lstrip("\n")
        archivos = list(archivos or [])
        for i, trozo in enumerate(trozos):
            carga: dict[str, Any] = {"content": trozo, "allowed_mentions": {"parse": []}}
            if i == 0 and responder_a:
                carga["message_reference"] = {"message_id": responder_a, "fail_if_not_exists": False}
            if i == len(trozos) - 1 and archivos:
                cuerpo, tipo = self._multipart(carga, archivos)
                self._rest("POST", "/channels/%s/messages" % canal, cuerpo, tipo)
            else:
                self._rest("POST", "/channels/%s/messages" % canal, carga)

    @staticmethod
    def _multipart(carga: dict[str, Any], archivos: list[Path]) -> tuple[bytes, str]:
        limite = "----matick" + uuid.uuid4().hex
        partes = [("--%s\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n"
                   % limite).encode("utf-8") + json.dumps(carga, ensure_ascii=False).encode("utf-8") + b"\r\n"]
        for i, p in enumerate(archivos):
            nombre = re.sub(r"[\"\r\n\\]", "_", p.name)
            partes.append(("--%s\r\nContent-Disposition: form-data; name=\"files[%d]\"; filename=\"%s\"\r\n"
                           "Content-Type: application/octet-stream\r\n\r\n" % (limite, i, nombre)).encode("utf-8")
                          + p.read_bytes() + b"\r\n")
        partes.append(("--%s--\r\n" % limite).encode("utf-8"))
        return b"".join(partes), "multipart/form-data; boundary=" + limite

    # ------------------------------------------------------------------ Matick
    def _preguntar_matick(self, mensajes: list[dict[str, str]], conv_id: str, cfg: dict[str, Any]) -> dict[str, Any]:
        # Seguridad (2026-11-27): Discord opera siempre en Chat normal (sin herramientas de PC, habilidades,
        # embeddings ni modelo de decisión; solo conversación rápida y búsqueda web segura de solo lectura).
        cuerpo = {"messages": mensajes, "work_mode": False, "auto_agent": False, "conversacion_id": conv_id}
        req = Request("http://127.0.0.1:%d/v1/chat" % self.puerto, data=json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"),
                      method="POST", headers={"Authorization": "Bearer " + self.token_matick,
                                              "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urlopen(req, timeout=7200) as r:
                return json.loads(r.read() or b"{}")
        except HTTPError as exc:
            try:
                err = json.loads(exc.read() or b"{}").get("error")
            except ValueError:
                err = None
            if isinstance(err, dict):
                err = err.get("message")
            return {"content": "No pude completar eso: %s" % (err or "error %d de Matick" % exc.code), "_error": True}

    # ------------------------------------------------------------------ mensajes
    def _autorizado(self, uid: str, cfg: dict[str, Any]) -> bool:
        return uid in cfg["usuarios_permitidos"] or bool(cfg.get("permitir_dueno_servidor") and uid in self.duenos)

    def _atender(self, d: dict[str, Any]) -> None:
        cfg = self.leer_config()
        if not cfg.get("activo"):  # interruptor de Configuración → API: nada sale por Discord
            return
        autor = d.get("author") or {}
        uid = str(autor.get("id") or "")
        if not uid or autor.get("bot") or uid == self.yo:
            return
        canal = str(d.get("channel_id") or "")
        es_dm = not d.get("guild_id")
        mencionado = any(str(m.get("id")) == self.yo for m in d.get("mentions") or [])
        if es_dm:
            if not cfg.get("responder_dm"):
                return
        elif not ((cfg.get("responder_menciones") and mencionado) or self.canales.get(canal, "").lower() in cfg["canales"]):
            return
        texto = re.sub(r"<@!?%s>" % re.escape(self.yo), "", str(d.get("content") or "")).strip() if self.yo else str(d.get("content") or "").strip()
        adjuntos = [a.get("url") for a in d.get("attachments") or [] if a.get("url")]
        if adjuntos:
            texto = (texto + "\n\n[Archivos adjuntos en Discord]\n" + "\n".join(adjuntos)).strip()
        if not texto:
            return
        nombre = str(autor.get("global_name") or autor.get("username") or uid)
        if not self._autorizado(uid, cfg):
            envivo.registrar("aviso", "Discord: %s (ID %s) intentó usar el bot y no está autorizado." % (nombre, uid))
            if uid not in self.avisados:
                self.avisados.add(uid)
                self._enviar(canal, "Hola %s. Solo obedezco a Morlet. Si Morlet quiere darte acceso, debe agregar tu ID `%s` "
                                    "en `usuarios_permitidos` de Matick." % (nombre, uid), d.get("id"))
            return
        if re.fullmatch(r"[!/](nuevo|reiniciar|reset|olvida)", texto, re.I):
            self.historial.pop(canal, None)
            self._enviar(canal, "Listo, Mi Lord: empecé una conversación nueva en este canal (lo anterior sigue en mi memoria).", d.get("id"))
            return
        if re.fullmatch(r"[!/](ayuda|help)", texto, re.I):
            self._enviar(canal, "Escríbeme aquí (o mencióname) y respondo en modo Chat normal rápido y seguro "
                                "(conversación y búsqueda web de solo lectura, sin ejecutar herramientas en tu PC). "
                                "`!nuevo` empieza una conversación nueva.", d.get("id"))
            return
        candado = self.candados.setdefault(canal, threading.Lock())
        with candado:
            hist = self.historial.setdefault(canal, [])
            hist.append({"role": "user", "content": texto[:20000]})
            del hist[:-MAX_HISTORIAL]
            while hist and hist[0]["role"] != "user":
                hist.pop(0)
            envivo.registrar("aviso", "Discord: mensaje de %s en %s." % (nombre, "DM" if es_dm else "#" + self.canales.get(canal, canal)))
            listo = threading.Event()
            threading.Thread(target=self._escribiendo, args=(canal, listo), daemon=True, name="MatickDiscordTyping").start()
            inicio = time.time()
            try:
                resp = self._preguntar_matick(list(hist), "discord-" + canal, cfg)
            except (URLError, OSError, ValueError) as exc:
                resp = {"content": "No pude hablar con Matick: %s" % str(exc)[:200], "_error": True}
            finally:
                listo.set()
            contenido = str(resp.get("content") or "").strip() or "(Matick no devolvió texto)"
            if not resp.get("_error"):
                hist.append({"role": "assistant", "content": contenido[:20000]})
            archivos, grandes = [], []
            try:
                for p in archivos_del_pedido(self.buscar_archivos(resp), inicio, texto):
                    (archivos if p.stat().st_size <= MAX_ADJUNTO and len(archivos) < 10 else grandes).append(p)
            except Exception:  # noqa: BLE001 - sin archivos se contesta igual
                pass
            if not self.leer_config().get("activo"):
                envivo.registrar("aviso", "Discord: respuesta lista pero los envíos están desactivados; no se mandó.")
                return
            if grandes:
                contenido +="\n\n(Estos archivos pesan más de 10 MB y se quedaron en la PC: %s)" % ", ".join("`%s`" % p for p in grandes)
            try:
                self._enviar(canal, contenido, d.get("id"), archivos)
            except HTTPError as exc:
                envivo.registrar("error", "Discord: no pude enviar la respuesta (%d)." % exc.code)
                if archivos:  # p. ej. el servidor no permite adjuntar: se manda el texto solo
                    self._enviar(canal, contenido + "\n\n(No pude adjuntar los archivos aquí; están en la PC.)", d.get("id"))

    def _atender_seguro(self, d: dict[str, Any]) -> None:
        try:
            self._atender(d)
        except Exception as exc:  # noqa: BLE001 - un mensaje con error no tumba el bot
            envivo.registrar("error", "Discord: error al atender un mensaje: " + str(exc)[:300])

    # ------------------------------------------------------------------ Gateway
    def _evento(self, tipo: str, d: Any) -> None:
        if tipo == "READY":
            usuario = d.get("user") or {}
            self.yo = str(usuario.get("id") or "")
            app_id = str((d.get("application") or {}).get("id") or self.yo)
            invitar = "https://discord.com/oauth2/authorize?client_id=%s&scope=bot&permissions=%d" % (app_id, PERMISOS)
            self._guardar_estado(estado="conectado", bot=usuario.get("username"), bot_id=self.yo, invitar=invitar)
            envivo.registrar("aviso", "Discord: bot «%s» conectado. Invitación: %s" % (usuario.get("username"), invitar))
            nombre = str(self.leer_config().get("nombre") or "").strip()
            if nombre and usuario.get("username") != nombre and not self.renombrado:
                self.renombrado = True
                threading.Thread(target=self._renombrar, args=(nombre,), daemon=True).start()
        elif tipo == "GUILD_CREATE":
            self.servidores[str(d.get("id"))] = str(d.get("name") or "")
            if d.get("owner_id"):
                self.duenos.add(str(d["owner_id"]))
            for ch in d.get("channels") or []:
                self.canales[str(ch.get("id"))] = str(ch.get("name") or "")
            self._guardar_estado(servidores=sorted(self.servidores.values()))
        elif tipo in ("CHANNEL_CREATE", "CHANNEL_UPDATE"):
            self.canales[str(d.get("id"))] = str(d.get("name") or "")
        elif tipo == "MESSAGE_CREATE":
            threading.Thread(target=self._atender_seguro, args=(d,), daemon=True, name="MatickDiscordMsg").start()

    def _renombrar(self, nombre: str) -> None:
        try:
            self._rest("PATCH", "/users/@me", {"username": nombre})
            envivo.registrar("aviso", "Discord: el bot ahora se llama «%s»." % nombre)
        except (HTTPError, URLError, OSError, RuntimeError) as exc:
            envivo.registrar("aviso", "Discord: no pude cambiar el nombre del bot (%s); cámbialo en el portal de Discord." % exc)

    def _sesion(self, token: str) -> None:
        self._token_bot = token
        ws = _WS(*GATEWAY)
        try:
            hola = json.loads(ws.recibir(30) or "{}")
            if hola.get("op") != 10:
                raise ConnectionError("Discord no mandó HELLO")
            intervalo = float(hola["d"]["heartbeat_interval"]) / 1000.0
            proximo = time.time() + intervalo * random.random()
            ws.enviar_json({"op": 2, "d": {"token": token, "intents": INTENTS,
                                           "properties": {"os": "windows", "browser": "matick", "device": "matick"}}})
            secuencia, ack, revisar = None, True, time.time() + 5
            while not self.parar.is_set():
                ahora = time.time()
                if ahora >= proximo:
                    if not ack:
                        raise _Cerrado(4900)  # conexión zombi: se reconecta
                    ws.enviar_json({"op": 1, "d": secuencia})
                    ack, proximo = False, ahora + intervalo
                if ahora >= revisar:
                    revisar = ahora + 5
                    cfg = self.leer_config()
                    if not cfg.get("activo") or cfg["token"] != token:
                        envivo.registrar("aviso", "Discord: cambió la configuración; reconectando el bot.")
                        return
                crudo = ws.recibir(max(0.2, min(1.0, proximo - time.time())))
                if crudo is None:
                    continue
                ev = json.loads(crudo)
                if ev.get("s") is not None:
                    secuencia = ev["s"]
                op = ev.get("op")
                if op == 11:
                    ack = True
                elif op == 1:
                    ws.enviar_json({"op": 1, "d": secuencia})
                elif op in (7, 9):
                    raise _Cerrado(4900)
                elif op == 0:
                    self._evento(str(ev.get("t")), ev.get("d"))
        finally:
            ws.cerrar()

    def correr(self) -> None:
        espera = 5.0
        token_malo = ""
        while not self.parar.is_set():
            cfg = self.leer_config()
            token = cfg["token"]
            if not cfg.get("activo") or len(token) < 50 or token == token_malo:
                self._guardar_estado(estado="apagado" if not cfg.get("activo") else
                                     ("token inválido: pega uno nuevo" if token and token == token_malo else "esperando el token del bot"))
                self.parar.wait(5)
                continue
            try:
                self._guardar_estado(estado="conectando")
                self._sesion(token)
                espera = 5.0
            except _Cerrado as c:
                if c.codigo == 4004:
                    token_malo = token
                    envivo.registrar("error", "Discord: el token del bot es inválido; genera uno nuevo en el portal y pégalo.")
                elif c.codigo in (4013, 4014):
                    self._guardar_estado(estado="falta activar «Message Content Intent» en el portal de Discord")
                    envivo.registrar("error", "Discord: activa «Message Content Intent» (y Server Members no es necesario) en Bot → Privileged Gateway Intents.")
                    self.parar.wait(60)
                else:
                    self.parar.wait(espera)
                    espera = min(espera * 2, 120)
            except Exception as exc:  # noqa: BLE001 - red caída, DNS, etc.: reintenta con espera creciente
                self._guardar_estado(estado="sin conexión: %s" % str(exc)[:160])
                self.parar.wait(espera)
                espera = min(espera * 2, 120)


_BOT: BotDiscord | None = None


def resumen(data_root: Path) -> dict[str, Any]:
    """Estado para el botón de Configuración → API (nunca incluye el token)."""
    bot = _BOT or BotDiscord(data_root, 0, "", lambda _r: [])
    cfg = bot.leer_config()
    try:
        est = json.loads((Path(data_root) / "discord" / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        est = {}
    return {"activo": bool(cfg.get("activo")), "tiene_token": len(cfg["token"]) >= 50,
            "estado": str(est.get("estado") or ""), "bot": str(est.get("bot") or cfg.get("nombre") or ""),
            "servidores": est.get("servidores") or [], "canales": cfg["canales"], "modo": cfg.get("modo"),
            "usuarios_permitidos": len(cfg["usuarios_permitidos"])}


def fijar_activo(data_root: Path, activo: bool) -> dict[str, Any]:
    """Prende o apaga TODO envío por Discord (el bot se desconecta en ~20 s y no contesta nada)."""
    ruta = Path(data_root) / "configuracion" / "discord-bot.json"
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        if not isinstance(datos, dict):
            datos = dict(CONFIG_DEFECTO)
    except (OSError, ValueError):
        datos = dict(CONFIG_DEFECTO)
    datos["activo"] = bool(activo)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(ruta)
    envivo.registrar("aviso", "Discord: %s." % ("envíos ACTIVADOS (el bot se conecta en unos segundos)" if activo
                                                 else "envíos DESACTIVADOS (el bot se desconecta y no contesta nada)"))
    return resumen(data_root)


def iniciar(data_root: Path, puerto: int, token_matick: str, buscar_archivos: Callable[[Any], list[Path]]) -> BotDiscord:
    """Arranca el bot en segundo plano (una sola vez). Si no hay token, espera a que Morlet lo pegue."""
    global _BOT
    if _BOT is None:
        _BOT = BotDiscord(data_root, puerto, token_matick, buscar_archivos)
        threading.Thread(target=_BOT.correr, name="MatickDiscordBot", daemon=True).start()
    return _BOT
