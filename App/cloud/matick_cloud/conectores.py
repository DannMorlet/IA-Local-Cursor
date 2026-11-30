"""Conectores reales de Matick: GitHub, Spotify, Google Drive y YouTube con la cuenta de la persona.

- Cada conector se autoriza en el navegador predeterminado con la cuenta propia de la persona (OAuth 2 con PKCE;
  GitHub con código de dispositivo o un token personal). Matick nunca ve ni guarda contraseñas.
- Los datos de la app de desarrollador (client id / secret) y los tokens se guardan cifrados con DPAPI de Windows
  (solo tu usuario de Windows en esta PC puede descifrarlos) en datos\\configuracion\\conectores.
- Las herramientas de un conector solo se le ofrecen al modelo cuando está conectado y encendido.
- Todo usa la biblioteca estándar de Python (urllib); no se instala nada.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import html
import json
import os
import secrets
import subprocess
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any

def _abrir_en_edge(url: str) -> None:
    """Usa el perfil habitual de Edge sin acceder a sus cookies ni contraseñas."""
    ejecutable = shutil.which("msedge")
    if not ejecutable and os.name == "nt":
        for variable in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            raiz = os.environ.get(variable)
            candidato = Path(raiz) / "Microsoft" / "Edge" / "Application" / "msedge.exe" if raiz else None
            if candidato and candidato.is_file():
                ejecutable = str(candidato)
                break
    if ejecutable:
        subprocess.Popen([ejecutable, url], close_fds=True)
    else:
        os.startfile(url)  # Navegador predeterminado si Edge no está instalado.


# ----------------------------------------------------------------------------------------------- catálogo
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"

CATALOGO: dict[str, dict[str, Any]] = {
    "github": {
        "nombre": "GitHub", "icono": "github", "app": "github", "tipo": "dispositivo",
        "descripcion": "Tus repositorios, archivos, búsquedas e issues de GitHub.",
        "scopes": "repo read:user",
        "guia": [
            "Abre github.com/settings/developers → «OAuth Apps» → «New OAuth App».",
            "Nombre: Matick Studio LM. Homepage y Callback URL: escribe la dirección de abajo.",
            "Después de crearla, marca «Enable Device Flow» y guarda.",
            "Copia el «Client ID» aquí y presiona Conectar. Matick te mostrará un código para escribir en GitHub.",
            "Otra opción: pega un token personal (github.com/settings/tokens) en «Token personal».",
        ],
    },
    "spotify": {
        "nombre": "Spotify", "icono": "spotify", "app": "spotify", "tipo": "oauth",
        "descripcion": "Busca y pone canciones, controla la reproducción y lee tus playlists con tu cuenta.",
        "auth_url": "https://accounts.spotify.com/authorize", "token_url": "https://accounts.spotify.com/api/token",
        "scopes": "user-read-playback-state user-modify-playback-state user-read-currently-playing "
                  "playlist-read-private playlist-read-collaborative user-library-read",
        "guia": [
            "Abre developer.spotify.com/dashboard → «Create app».",
            "En «Redirect URIs» pega EXACTO la dirección de abajo y marca «Web API».",
            "Copia el «Client ID» aquí (no hace falta el secreto) y presiona Conectar.",
            "Para poner canciones y controlar la música, Spotify exige cuenta Premium y la app de Spotify abierta.",
        ],
    },
    "google_drive": {
        "nombre": "Google Drive", "icono": "drive", "app": "google", "tipo": "oauth",
        "descripcion": "Busca, lee, descarga y sube archivos de tu Google Drive.",
        "auth_url": GOOGLE_AUTH, "token_url": GOOGLE_TOKEN,
        "scopes": "https://www.googleapis.com/auth/drive.readonly https://www.googleapis.com/auth/drive.file",
        "guia": [
            "Abre console.cloud.google.com → crea un proyecto → «APIs y servicios» → habilita «Google Drive API» "
            "(y «YouTube Data API v3» si también quieres YouTube).",
            "«Pantalla de consentimiento de OAuth»: tipo Externo y agrega tu correo en «Usuarios de prueba».",
            "«Credenciales» → «Crear credenciales» → «ID de cliente de OAuth» → tipo «App de escritorio».",
            "Copia el ID de cliente y el secreto aquí (sirven para Drive y YouTube) y presiona Conectar.",
            "Mientras la app de Google esté «En prueba», Google pide volver a conectar cada 7 días.",
        ],
    },
    "youtube": {
        "nombre": "YouTube", "icono": "youtube", "app": "google", "tipo": "oauth",
        "descripcion": "Busca videos y lee tus listas, suscripciones y videos que te gustaron.",
        "auth_url": GOOGLE_AUTH, "token_url": GOOGLE_TOKEN,
        "scopes": "https://www.googleapis.com/auth/youtube.readonly",
        "guia": [
            "Usa el mismo ID de cliente de Google que Drive (tipo «App de escritorio»).",
            "En console.cloud.google.com habilita «YouTube Data API v3» en ese proyecto.",
            "Copia el ID de cliente y el secreto aquí y presiona Conectar.",
            "Poner un video sin cuenta sigue funcionando con «reproducir_youtube».",
        ],
    },
}
APPS = {"github": ("client_id",), "spotify": ("client_id",), "google": ("client_id", "client_secret")}


# ----------------------------------------------------------------------------------------------- DPAPI
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(datos: bytes, cifrar: bool) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(datos, len(datos))
    entrada = _Blob(len(datos), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    salida = _Blob()
    fn = crypt32.CryptProtectData if cifrar else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(entrada), None, None, None, None, 0x1, ctypes.byref(salida)):  # 0x1 = sin interfaz
        raise OSError("Windows no pudo %s los datos del conector." % ("cifrar" if cifrar else "descifrar"))
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        kernel32.LocalFree(salida.pbData)


# ----------------------------------------------------------------------------------------------- HTTP
class ErrorConector(Exception):
    pass


def _http(metodo: str, url: str, *, token: str = "", datos: Any = None, form: dict | None = None,
          cabeceras: dict | None = None, crudo: bool = False, limite: int = 8_000_000, espera: float = 25) -> Any:
    h = {"User-Agent": "MatickStudioLM/1", "Accept": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    cuerpo = None
    if form is not None:
        cuerpo = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif isinstance(datos, (bytes, bytearray)):
        cuerpo = bytes(datos)
    elif datos is not None:
        cuerpo = json.dumps(datos).encode()
        h["Content-Type"] = "application/json"
    h.update(cabeceras or {})
    req = urllib.request.Request(url, data=cuerpo, method=metodo, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=espera) as r:  # noqa: S310 - solo URLs https fijas del catálogo
            contenido = r.read(limite + 1)
    except urllib.error.HTTPError as exc:
        texto = exc.read(4000).decode("utf-8", "replace")
        try:
            j = json.loads(texto)
            err = j.get("error")
            msg = (err.get("message") if isinstance(err, dict) else None) or j.get("error_description") or j.get("message") or err or texto
        except ValueError:
            msg = texto
        raise ErrorConector("%s (HTTP %s)" % (str(msg)[:300], exc.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ErrorConector("Sin conexión con el servicio: %s" % str(getattr(exc, "reason", exc))[:200]) from None
    if crudo:
        return contenido[:limite]
    if not contenido.strip():
        return {}
    try:
        return json.loads(contenido.decode("utf-8"))
    except ValueError:
        return {"texto": contenido.decode("utf-8", "replace")[:4000]}


# ----------------------------------------------------------------------------------------------- estado
class Conectores:
    def __init__(self, raiz_datos: Path, abrir_url=None) -> None:
        self.dir = (raiz_datos / "configuracion" / "conectores").resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.descargas = (raiz_datos / "documentos" / "drive").resolve()
        self._lock = threading.RLock()
        self._pendientes: dict[str, dict[str, Any]] = {}   # state OAuth → datos
        self._dispositivo: dict[str, Any] = {}             # flujo de dispositivo de GitHub en curso
        self._abrir = abrir_url or _abrir_en_edge

    # ---------- archivos
    def _leer(self, nombre: str) -> dict[str, Any]:
        ruta = self.dir / (nombre + ".bin")
        try:
            return json.loads(_dpapi(ruta.read_bytes(), False).decode("utf-8"))
        except (OSError, ValueError):
            return {}

    def _escribir(self, nombre: str, valor: dict[str, Any] | None) -> None:
        ruta = self.dir / (nombre + ".bin")
        if valor is None:
            ruta.unlink(missing_ok=True)
            return
        tmp = ruta.with_suffix(".tmp")
        tmp.write_bytes(_dpapi(json.dumps(valor).encode("utf-8"), True))
        os.replace(tmp, ruta)

    def _ajustes(self) -> dict[str, Any]:
        try:
            return json.loads((self.dir / "ajustes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _guardar_ajustes(self, valor: dict[str, Any]) -> None:
        (self.dir / "ajustes.json").write_text(json.dumps(valor, ensure_ascii=False, indent=1), encoding="utf-8")

    def encendido(self, cid: str) -> bool:
        return self._ajustes().get("apagados", {}).get(cid) is not True

    # ---------- estado para la interfaz (sin secretos)
    def estado(self, puerto: int) -> dict[str, Any]:
        lista = []
        for cid, c in CATALOGO.items():
            app = self._leer("app-" + c["app"])
            tok = self._leer("token-" + cid)
            lista.append({
                "id": cid, "nombre": c["nombre"], "icono": c["icono"], "descripcion": c["descripcion"], "tipo": c["tipo"],
                "app": c["app"], "campos": list(APPS[c["app"]]), "configurado": all(app.get(k) for k in APPS[c["app"]]),
                "client_id": (app.get("client_id") or "")[:6] + "…" if app.get("client_id") else "",
                "conectado": bool(tok.get("access_token")), "cuenta": tok.get("cuenta", ""), "desde": tok.get("desde", ""),
                "encendido": self.encendido(cid), "guia": c["guia"], "redirect": self.redirect(puerto),
                "herramientas": [t["function"]["name"] for t in HERRAMIENTAS.get(cid, [])],
                "dispositivo": ({k: self._dispositivo[k] for k in ("user_code", "verification_uri", "error", "expira")}
                                if cid == "github" and self._dispositivo else None),
            })
        return {"conectores": lista, "redirect": self.redirect(puerto)}

    @staticmethod
    def redirect(puerto: int) -> str:
        return "http://127.0.0.1:%d/app/conectores/callback" % puerto

    # ---------- acciones de la interfaz
    def guardar_app(self, app: str, valores: dict[str, Any]) -> None:
        if app not in APPS:
            raise ValueError("App desconocida.")
        actual = self._leer("app-" + app)
        for campo in APPS[app]:
            v = str(valores.get(campo) or "").strip()
            if v:
                if len(v) > 300 or any(ch.isspace() for ch in v):
                    raise ValueError("El valor de %s no parece válido." % campo)
                actual[campo] = v
        self._escribir("app-" + app, actual)

    def fijar_encendido(self, cid: str, valor: bool) -> None:
        aj = self._ajustes()
        aj.setdefault("apagados", {})[cid] = not valor
        self._guardar_ajustes(aj)

    def desconectar(self, cid: str) -> None:
        self._escribir("token-" + cid, None)
        if cid == "github":
            self._dispositivo = {}

    def conectar(self, cid: str, puerto: int) -> dict[str, Any]:
        c = CATALOGO.get(cid)
        if not c:
            raise ValueError("Conector desconocido.")
        app = self._leer("app-" + c["app"])
        faltan = [k for k in APPS[c["app"]] if not app.get(k)]
        if faltan:
            raise ValueError("Primero guarda %s de tu app de %s." % (" y ".join(faltan), c["nombre"]))
        if c["tipo"] == "dispositivo":
            return self._github_dispositivo(app["client_id"])
        verificador = secrets.token_urlsafe(64)
        reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
        estado = secrets.token_urlsafe(24)
        redirect = self.redirect(puerto)
        params = {"client_id": app["client_id"], "response_type": "code", "redirect_uri": redirect, "scope": c["scopes"],
                  "state": estado, "code_challenge_method": "S256", "code_challenge": reto}
        if c["app"] == "google":
            params.update(access_type="offline", prompt="consent", include_granted_scopes="true")
        with self._lock:
            ahora = time.time()
            self._pendientes = {k: v for k, v in self._pendientes.items() if ahora - v["t"] < 900}
            self._pendientes[estado] = {"id": cid, "verificador": verificador, "redirect": redirect, "t": ahora}
        url = c["auth_url"] + "?" + urllib.parse.urlencode(params)
        try:
            self._abrir(url)
            abierto = True
        except OSError:
            abierto = False
        return {"url": url, "abierto": abierto}

    def callback(self, query: str) -> tuple[bool, str]:
        q = urllib.parse.parse_qs(query)
        estado = (q.get("state") or [""])[0]
        with self._lock:
            pend = self._pendientes.pop(estado, None)
        if not pend:
            return False, "Este enlace de autorización ya no es válido. Vuelve a presionar Conectar en Matick."
        c = CATALOGO[pend["id"]]
        if q.get("error"):
            return False, "%s no dio permiso: %s" % (c["nombre"], q["error"][0][:120])
        codigo = (q.get("code") or [""])[0]
        if not codigo:
            return False, "La respuesta no traía código de autorización."
        app = self._leer("app-" + c["app"])
        form = {"grant_type": "authorization_code", "code": codigo, "redirect_uri": pend["redirect"],
                "client_id": app.get("client_id", ""), "code_verifier": pend["verificador"]}
        if app.get("client_secret"):
            form["client_secret"] = app["client_secret"]
        try:
            tok = _http("POST", c["token_url"], form=form)
            self._guardar_token(pend["id"], tok, {})
            cuenta = self._cuenta(pend["id"])
        except ErrorConector as exc:
            return False, "No pude terminar la conexión con %s: %s" % (c["nombre"], exc)
        return True, "%s quedó conectado%s. Ya puedes cerrar esta pestaña y volver a Matick." % (
            c["nombre"], (" como " + cuenta) if cuenta else "")

    def _guardar_token(self, cid: str, tok: dict[str, Any], previo: dict[str, Any]) -> dict[str, Any]:
        if not tok.get("access_token"):
            raise ErrorConector(str(tok.get("error_description") or tok.get("error") or "El servicio no devolvió token."))
        nuevo = dict(previo)
        nuevo.update(access_token=tok["access_token"], scope=tok.get("scope", previo.get("scope", "")))
        if tok.get("refresh_token"):
            nuevo["refresh_token"] = tok["refresh_token"]
        nuevo["expira"] = time.time() + float(tok.get("expires_in") or 0) - 60 if tok.get("expires_in") else 0
        nuevo.setdefault("desde", time.strftime("%Y-%m-%d %H:%M"))
        self._escribir("token-" + cid, nuevo)
        return nuevo

    def _cuenta(self, cid: str) -> str:
        try:
            if cid == "github":
                nombre = _http("GET", "https://api.github.com/user", token=self.token(cid)).get("login", "")
            elif cid == "spotify":
                me = _http("GET", "https://api.spotify.com/v1/me", token=self.token(cid))
                nombre = me.get("display_name") or me.get("id", "")
                if me.get("product"):
                    nombre += " · " + str(me["product"]).capitalize()
            elif cid == "google_drive":
                nombre = _http("GET", "https://www.googleapis.com/drive/v3/about?fields=user", token=self.token(cid)).get("user", {}).get("emailAddress", "")
            else:
                ch = _http("GET", "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", token=self.token(cid))
                nombre = ((ch.get("items") or [{}])[0].get("snippet") or {}).get("title", "")
        except ErrorConector:
            nombre = ""
        if nombre:
            tok = self._leer("token-" + cid)
            tok["cuenta"] = nombre
            self._escribir("token-" + cid, tok)
        return nombre

    def token(self, cid: str) -> str:
        with self._lock:
            tok = self._leer("token-" + cid)
            if not tok.get("access_token"):
                raise ErrorConector("%s no está conectado. Conéctalo en Panel de Matick → Conectores." % CATALOGO[cid]["nombre"])
            if tok.get("expira") and time.time() > tok["expira"]:
                if not tok.get("refresh_token"):
                    raise ErrorConector("La sesión de %s venció; vuelve a conectarlo." % CATALOGO[cid]["nombre"])
                c = CATALOGO[cid]
                app = self._leer("app-" + c["app"])
                form = {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": app.get("client_id", "")}
                if app.get("client_secret"):
                    form["client_secret"] = app["client_secret"]
                try:
                    tok = self._guardar_token(cid, _http("POST", c["token_url"], form=form), tok)
                except ErrorConector as exc:
                    raise ErrorConector("No pude renovar la sesión de %s (%s); vuelve a conectarlo." % (c["nombre"], exc)) from None
            return tok["access_token"]

    def probar(self, cid: str) -> str:
        self.token(cid)
        cuenta = self._cuenta(cid)
        if not cuenta:
            raise ErrorConector("El servicio no respondió con los datos de tu cuenta.")
        return cuenta

    # ---------- GitHub
    def guardar_token_github(self, token: str) -> str:
        token = (token or "").strip()
        if not token or len(token) > 300 or any(ch.isspace() for ch in token):
            raise ValueError("Pega un token personal de GitHub válido.")
        try:
            login = _http("GET", "https://api.github.com/user", token=token).get("login", "")
        except ErrorConector as exc:
            if "401" in str(exc):
                raise ErrorConector("GitHub rechazó ese token: revisa que esté completo y no haya vencido.") from None
            raise
        self._escribir("token-github", {"access_token": token, "cuenta": login, "desde": time.strftime("%Y-%m-%d %H:%M"), "expira": 0})
        return login

    def _github_dispositivo(self, client_id: str) -> dict[str, Any]:
        try:
            r = _http("POST", "https://github.com/login/device/code", form={"client_id": client_id, "scope": CATALOGO["github"]["scopes"]})
        except ErrorConector as exc:
            if "404" in str(exc):
                raise ErrorConector("GitHub no reconoce ese Client ID. Revisa que lo copiaste completo de tu OAuth App.") from None
            raise
        if not r.get("device_code"):
            raise ErrorConector(str(r.get("error_description") or r.get("error") or "GitHub no dio código. ¿Activaste «Enable Device Flow»?"))
        info = {"user_code": r["user_code"], "verification_uri": r.get("verification_uri", "https://github.com/login/device"),
                "expira": time.time() + int(r.get("expires_in", 900)), "error": "", "id": uuid.uuid4().hex}
        self._dispositivo = info
        threading.Thread(target=self._github_esperar, args=(client_id, r["device_code"], int(r.get("interval", 5)), info["id"]),
                         daemon=True, name="github-dispositivo").start()
        try:
            self._abrir(info["verification_uri"])
        except OSError:
            pass
        return {"user_code": info["user_code"], "verification_uri": info["verification_uri"]}

    def _github_esperar(self, client_id: str, device_code: str, intervalo: int, ident: str) -> None:
        while self._dispositivo.get("id") == ident and time.time() < self._dispositivo.get("expira", 0):
            time.sleep(max(5, intervalo))
            try:
                r = _http("POST", "https://github.com/login/oauth/access_token",
                          form={"client_id": client_id, "device_code": device_code,
                                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
            except ErrorConector as exc:
                self._dispositivo["error"] = str(exc)
                continue
            if r.get("access_token"):
                self._guardar_token("github", r, {})
                self._cuenta("github")
                self._dispositivo = {}
                return
            err = r.get("error")
            if err == "slow_down":
                intervalo += 5
            elif err not in (None, "authorization_pending"):
                self._dispositivo["error"] = str(r.get("error_description") or err)
                return
        if self._dispositivo.get("id") == ident:
            self._dispositivo["error"] = "El código venció; presiona Conectar otra vez."

    # ---------- herramientas para el modelo
    def herramientas(self) -> list[dict]:
        salida = []
        for cid, lista in HERRAMIENTAS.items():
            if self.encendido(cid) and self._leer("token-" + cid).get("access_token"):
                salida.extend(lista)
        return salida

    def llamar(self, nombre: str, a: dict[str, Any]) -> dict[str, Any]:
        cid = DUENO.get(nombre)
        try:
            if not cid:
                raise ErrorConector("Herramienta de conector desconocida.")
            if not self.encendido(cid):
                raise ErrorConector("El conector %s está apagado en el Panel de Matick." % CATALOGO[cid]["nombre"])
            texto = getattr(self, "_h_" + nombre)(self.token(cid), a)
            return {"content": [{"type": "text", "text": texto[:24000]}], "isError": False}
        except (ErrorConector, ValueError, OSError) as exc:
            return {"content": [{"type": "text", "text": "No se pudo: %s" % str(exc)[:400]}], "isError": True}

    # ===== GitHub
    @staticmethod
    def _repo(a: dict) -> str:
        repo = str(a.get("repo") or "").strip().strip("/")
        if repo.startswith("https://github.com/"):
            repo = repo[len("https://github.com/"):]
        partes = repo.split("/")
        if len(partes) < 2 or not all(partes[:2]):
            raise ValueError("Escribe el repositorio como dueño/nombre.")
        return urllib.parse.quote(partes[0]) + "/" + urllib.parse.quote(partes[1])

    def _h_github_listar_repos(self, t: str, a: dict) -> str:
        n = max(1, min(100, int(a.get("limite") or 30)))
        repos = _http("GET", "https://api.github.com/user/repos?sort=updated&per_page=%d" % n, token=t)
        return "\n".join("%s%s · ★%s · %s · %s" % (r["full_name"], " (privado)" if r.get("private") else "", r.get("stargazers_count", 0),
                                                  (r.get("description") or "")[:90], r.get("updated_at", "")[:10]) for r in repos) or "Sin repositorios."

    def _h_github_buscar(self, t: str, a: dict) -> str:
        consulta = str(a.get("consulta") or "").strip()
        if not consulta:
            raise ValueError("Escribe qué buscar.")
        tipo = {"codigo": "code", "issues": "issues"}.get(str(a.get("tipo") or ""), "repositories")
        r = _http("GET", "https://api.github.com/search/%s?per_page=15&q=%s" % (tipo, urllib.parse.quote(consulta)), token=t)
        items = r.get("items") or []
        if tipo == "code":
            filas = ["%s · %s · %s" % (i["repository"]["full_name"], i["path"], i.get("html_url", "")) for i in items]
        elif tipo == "issues":
            filas = ["#%s %s [%s] · %s" % (i["number"], i["title"], i["state"], i["html_url"]) for i in items]
        else:
            filas = ["%s · ★%s · %s" % (i["full_name"], i.get("stargazers_count", 0), (i.get("description") or "")[:100]) for i in items]
        return ("%d resultados en total.\n" % r.get("total_count", 0)) + ("\n".join(filas) or "Sin resultados.")

    def _h_github_leer_archivo(self, t: str, a: dict) -> str:
        ruta = urllib.parse.quote(str(a.get("ruta") or "").strip("/"))
        url = "https://api.github.com/repos/%s/contents/%s" % (self._repo(a), ruta)
        if a.get("rama"):
            url += "?ref=" + urllib.parse.quote(str(a["rama"]))
        r = _http("GET", url, token=t)
        if isinstance(r, list):
            return "Es una carpeta:\n" + "\n".join(("📁 " if i["type"] == "dir" else "📄 ") + i["path"] for i in r)
        if r.get("encoding") == "base64":
            return base64.b64decode(r.get("content", "")).decode("utf-8", "replace")
        return "El archivo es demasiado grande o no es texto: " + str(r.get("html_url", ""))

    def _h_github_listar_issues(self, t: str, a: dict) -> str:
        estado = a.get("estado") if a.get("estado") in ("open", "closed", "all") else "open"
        r = _http("GET", "https://api.github.com/repos/%s/issues?per_page=30&state=%s" % (self._repo(a), estado), token=t)
        return "\n".join("#%s %s%s [%s] · %s" % (i["number"], "(PR) " if i.get("pull_request") else "", i["title"], i["state"],
                                               i.get("user", {}).get("login", "")) for i in r) or "Sin issues."

    def _h_github_crear_issue(self, t: str, a: dict) -> str:
        titulo = str(a.get("titulo") or "").strip()
        if not titulo:
            raise ValueError("Falta el título.")
        r = _http("POST", "https://api.github.com/repos/%s/issues" % self._repo(a), token=t,
                  datos={"title": titulo[:250], "body": str(a.get("cuerpo") or "")[:20000]})
        return "Issue creado: #%s %s" % (r.get("number"), r.get("html_url"))

    # ===== Spotify
    def _h_spotify_cuenta_buscar(self, t: str, a: dict) -> str:
        tipo = a.get("tipo") if a.get("tipo") in ("track", "artist", "album", "playlist") else "track"
        r = _http("GET", "https://api.spotify.com/v1/search?limit=10&type=%s&q=%s" % (tipo, urllib.parse.quote(str(a.get("consulta") or ""))), token=t)
        items = [i for i in (r.get(tipo + "s") or {}).get("items", []) if i]
        filas = []
        for i in items:
            extra = ", ".join(x["name"] for x in i.get("artists", [])) or (i.get("owner") or {}).get("display_name", "")
            filas.append("%s%s · %s" % (i["name"], (" — " + extra) if extra else "", i["uri"]))
        return "\n".join(filas) or "Sin resultados."

    def _dispositivo_spotify(self, t: str) -> str:
        devs = _http("GET", "https://api.spotify.com/v1/me/player/devices", token=t).get("devices", [])
        if not devs:
            raise ErrorConector("No hay ningún Spotify abierto con tu cuenta. Abre la app de Spotify (PC o teléfono) y vuelve a intentarlo.")
        activo = next((d for d in devs if d.get("is_active")), None)
        return (activo or next((d for d in devs if d.get("type") == "Computer"), devs[0]))["id"]

    def _h_spotify_cuenta_reproducir(self, t: str, a: dict) -> str:
        uri = str(a.get("uri") or "").strip()
        nombre = uri
        if not uri.startswith("spotify:"):
            consulta = str(a.get("consulta") or uri).strip()
            if not consulta:
                raise ValueError("Escribe qué poner.")
            r = _http("GET", "https://api.spotify.com/v1/search?limit=1&type=track&q=" + urllib.parse.quote(consulta), token=t)
            items = (r.get("tracks") or {}).get("items") or []
            if not items:
                return "No encontré «%s» en Spotify." % consulta
            uri = items[0]["uri"]
            nombre = "%s — %s" % (items[0]["name"], ", ".join(x["name"] for x in items[0]["artists"]))
        dev = self._dispositivo_spotify(t)
        cuerpo = {"uris": [uri]} if uri.startswith("spotify:track:") else {"context_uri": uri}
        _http("PUT", "https://api.spotify.com/v1/me/player/play?device_id=" + dev, token=t, datos=cuerpo)
        time.sleep(1.2)
        return "Sonando en Spotify: %s\n%s" % (nombre, self._h_spotify_cuenta_estado(t, {}))

    def _h_spotify_cuenta_estado(self, t: str, a: dict) -> str:
        r = _http("GET", "https://api.spotify.com/v1/me/player", token=t)
        if not r or not r.get("item"):
            return "Spotify no está reproduciendo nada ahora."
        i = r["item"]
        return "%s %s — %s · en %s · volumen %s%%" % ("▶" if r.get("is_playing") else "⏸", i["name"],
                                                    ", ".join(x["name"] for x in i.get("artists", [])),
                                                    (r.get("device") or {}).get("name", "?"), (r.get("device") or {}).get("volume_percent", "?"))

    def _h_spotify_cuenta_control(self, t: str, a: dict) -> str:
        acc = str(a.get("accion") or "")
        base = "https://api.spotify.com/v1/me/player"
        if acc == "pausa":
            _http("PUT", base + "/pause", token=t)
        elif acc == "reanudar":
            _http("PUT", base + "/play", token=t)
        elif acc == "siguiente":
            _http("POST", base + "/next", token=t)
        elif acc == "anterior":
            _http("POST", base + "/previous", token=t)
        elif acc == "volumen":
            _http("PUT", base + "/volume?volume_percent=%d" % max(0, min(100, int(a.get("valor") or 50))), token=t)
        else:
            raise ValueError("accion debe ser pausa, reanudar, siguiente, anterior o volumen.")
        time.sleep(0.8)
        return "Hecho (%s). %s" % (acc, self._h_spotify_cuenta_estado(t, {}))

    def _h_spotify_cuenta_playlists(self, t: str, a: dict) -> str:
        r = _http("GET", "https://api.spotify.com/v1/me/playlists?limit=50", token=t)
        return "\n".join("%s · %s canciones · %s" % (p["name"], (p.get("tracks") or {}).get("total", "?"), p["uri"])
                         for p in r.get("items", []) if p) or "Sin playlists."

    # ===== Google Drive
    def _h_drive_buscar(self, t: str, a: dict) -> str:
        consulta = str(a.get("consulta") or "").replace("\\", "").replace("'", "\\'")
        q = "trashed=false and (name contains '%s' or fullText contains '%s')" % (consulta, consulta)
        r = _http("GET", "https://www.googleapis.com/drive/v3/files?pageSize=%d&fields=files(id,name,mimeType,modifiedTime,size,webViewLink)&q=%s"
                  % (max(1, min(50, int(a.get("limite") or 20))), urllib.parse.quote(q)), token=t)
        return self._filas_drive(r.get("files", []))

    def _h_drive_listar(self, t: str, a: dict) -> str:
        carpeta = str(a.get("carpeta_id") or "root").replace("'", "")
        q = "'%s' in parents and trashed=false" % carpeta
        r = _http("GET", "https://www.googleapis.com/drive/v3/files?pageSize=100&orderBy=folder,name&fields=files(id,name,mimeType,modifiedTime,size,webViewLink)&q="
                  + urllib.parse.quote(q), token=t)
        return self._filas_drive(r.get("files", []))

    @staticmethod
    def _filas_drive(files: list) -> str:
        return "\n".join("%s %s · id=%s · %s%s" % ("📁" if f["mimeType"].endswith("folder") else "📄", f["name"], f["id"],
                                                  f.get("modifiedTime", "")[:10], (" · %d KB" % (int(f["size"]) // 1024)) if f.get("size") else "")
                         for f in files) or "Sin archivos."

    _EXPORTAR = {"application/vnd.google-apps.document": ("text/plain", ".txt", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
                 "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
                 "application/vnd.google-apps.presentation": ("text/plain", ".txt", "application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx")}

    def _meta(self, t: str, fid: str) -> dict:
        fid = urllib.parse.quote(str(fid or "").strip())
        if not fid:
            raise ValueError("Falta archivo_id (sale de drive_buscar o drive_listar).")
        return _http("GET", "https://www.googleapis.com/drive/v3/files/%s?fields=id,name,mimeType,size" % fid, token=t)

    def _h_drive_leer(self, t: str, a: dict) -> str:
        m = self._meta(t, a.get("archivo_id"))
        maximo = max(1000, min(60000, int(a.get("max_caracteres") or 20000)))
        if m["mimeType"] in self._EXPORTAR:
            datos = _http("GET", "https://www.googleapis.com/drive/v3/files/%s/export?mimeType=%s" % (m["id"], urllib.parse.quote(self._EXPORTAR[m["mimeType"]][0])),
                          token=t, crudo=True, limite=4_000_000)
        elif m["mimeType"].startswith("text/") or m["mimeType"] in ("application/json", "application/xml", "application/javascript"):
            datos = _http("GET", "https://www.googleapis.com/drive/v3/files/%s?alt=media" % m["id"], token=t, crudo=True, limite=4_000_000)
        else:
            return "«%s» es %s; no es texto. Usa drive_descargar para guardarlo y abrirlo." % (m["name"], m["mimeType"])
        texto = datos.decode("utf-8", "replace")
        return "«%s»\n\n%s%s" % (m["name"], texto[:maximo], "\n…(recortado)" if len(texto) > maximo else "")

    def _h_drive_descargar(self, t: str, a: dict) -> str:
        m = self._meta(t, a.get("archivo_id"))
        nombre = "".join(ch for ch in m["name"] if ch not in '<>:"/\\|?*').strip() or m["id"]
        if m["mimeType"] in self._EXPORTAR:
            _, _, mime, ext = self._EXPORTAR[m["mimeType"]]
            url = "https://www.googleapis.com/drive/v3/files/%s/export?mimeType=%s" % (m["id"], urllib.parse.quote(mime))
            nombre += ext
        elif m["mimeType"].startswith("application/vnd.google-apps"):
            return "«%s» es un tipo de Google que no se puede descargar." % m["name"]
        else:
            url = "https://www.googleapis.com/drive/v3/files/%s?alt=media" % m["id"]
        datos = _http("GET", url, token=t, crudo=True, limite=300_000_000, espera=120)
        self.descargas.mkdir(parents=True, exist_ok=True)
        destino = self.descargas / nombre
        n = 2
        while destino.exists():
            destino = self.descargas / ("%s (%d)%s" % (Path(nombre).stem, n, Path(nombre).suffix))
            n += 1
        destino.write_bytes(datos)
        return "Descargado: %s (%d KB)" % (destino, len(datos) // 1024)

    def _h_drive_subir(self, t: str, a: dict) -> str:
        ruta = Path(str(a.get("ruta") or "")).expanduser()
        if not ruta.is_file():
            raise ValueError("No existe el archivo %s." % ruta)
        if ruta.stat().st_size > 50_000_000:
            raise ValueError("El archivo pasa de 50 MB.")
        meta = {"name": ruta.name}
        if a.get("carpeta_id"):
            meta["parents"] = [str(a["carpeta_id"])]
        frontera = "matick" + secrets.token_hex(8)
        cuerpo = ("--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n%s\r\n--%s\r\nContent-Type: application/octet-stream\r\n\r\n"
                  % (frontera, json.dumps(meta), frontera)).encode() + ruta.read_bytes() + ("\r\n--%s--" % frontera).encode()
        r = _http("POST", "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,webViewLink", token=t,
                  datos=cuerpo, cabeceras={"Content-Type": "multipart/related; boundary=" + frontera}, espera=180)
        return "Subido a Drive: %s · %s" % (r.get("name"), r.get("webViewLink", r.get("id")))

    # ===== YouTube
    def _h_youtube_buscar(self, t: str, a: dict) -> str:
        r = _http("GET", "https://www.googleapis.com/youtube/v3/search?part=snippet&type=video&maxResults=%d&q=%s"
                  % (max(1, min(25, int(a.get("limite") or 10))), urllib.parse.quote(str(a.get("consulta") or ""))), token=t)
        return "\n".join("%s · %s · https://www.youtube.com/watch?v=%s" % (html.unescape(i["snippet"]["title"]), i["snippet"]["channelTitle"], i["id"]["videoId"])
                         for i in r.get("items", []) if i.get("id", {}).get("videoId")) or "Sin resultados."

    def _h_youtube_listar_mis_listas(self, t: str, a: dict) -> str:
        r = _http("GET", "https://www.googleapis.com/youtube/v3/playlists?part=snippet,contentDetails&mine=true&maxResults=50", token=t)
        filas = ["%s · %s videos · id=%s" % (p["snippet"]["title"], p["contentDetails"]["itemCount"], p["id"]) for p in r.get("items", [])]
        return "\n".join(filas) or "No tienes listas propias (los «Me gusta» se ven con youtube_listar_videos_lista y lista_id=LL)."

    def _h_youtube_listar_videos_lista(self, t: str, a: dict) -> str:
        lista = str(a.get("lista_id") or "").strip()
        if not lista:
            raise ValueError("Falta lista_id.")
        r = _http("GET", "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet&maxResults=50&playlistId=" + urllib.parse.quote(lista), token=t)
        return "\n".join("%s · https://www.youtube.com/watch?v=%s" % (html.unescape(i["snippet"]["title"]), i["snippet"]["resourceId"].get("videoId", ""))
                         for i in r.get("items", [])) or "La lista está vacía."

    def _h_youtube_listar_suscripciones(self, t: str, a: dict) -> str:
        r = _http("GET", "https://www.googleapis.com/youtube/v3/subscriptions?part=snippet&mine=true&maxResults=50&order=alphabetical", token=t)
        return "\n".join("%s · https://www.youtube.com/channel/%s" % (s["snippet"]["title"], s["snippet"]["resourceId"]["channelId"])
                         for s in r.get("items", [])) or "Sin suscripciones."


# ----------------------------------------------------------------------------------------------- herramientas
def _t(nombre: str, descripcion: str, props: dict, req: list[str]) -> dict:
    return {"type": "function", "function": {"name": nombre, "description": descripcion,
                                              "parameters": {"type": "object", "properties": props, "required": req}}}


_S = {"type": "string"}
_I = {"type": "integer"}
HERRAMIENTAS: dict[str, list[dict]] = {
    "github": [
        _t("github_listar_repos", "Lista los repositorios de GitHub de la persona (conector GitHub), los más recientes primero.", {"limite": _I}, []),
        _t("github_buscar", "Busca en GitHub repositorios, código o issues.", {"consulta": _S, "tipo": {"type": "string", "enum": ["repositorios", "codigo", "issues"]}}, ["consulta"]),
        _t("github_leer_archivo", "Lee un archivo (o lista una carpeta) de un repositorio de GitHub.", {"repo": {"type": "string", "description": "dueño/nombre"}, "ruta": _S, "rama": _S}, ["repo"]),
        _t("github_listar_issues", "Lista issues y pull requests de un repositorio.", {"repo": _S, "estado": {"type": "string", "enum": ["open", "closed", "all"]}}, ["repo"]),
        _t("github_crear_issue", "Crea un issue en un repositorio de GitHub. Solo si la persona lo pidió.", {"repo": _S, "titulo": _S, "cuerpo": _S}, ["repo", "titulo"]),
    ],
    "spotify": [
        _t("spotify_cuenta_buscar", "Busca en Spotify con la cuenta de la persona (canciones, artistas, álbumes o playlists) y da su URI.",
           {"consulta": _S, "tipo": {"type": "string", "enum": ["track", "artist", "album", "playlist"]}}, ["consulta"]),
        _t("spotify_cuenta_reproducir", "Pone una canción, álbum o playlist en el Spotify de la persona por su cuenta (Premium). "
           "Da 'consulta' (nombre) o 'uri' (spotify:...).", {"consulta": _S, "uri": _S}, []),
        _t("spotify_cuenta_estado", "Dice qué suena ahora en el Spotify de la persona.", {}, []),
        _t("spotify_cuenta_control", "Controla el Spotify de la persona: pausa, reanudar, siguiente, anterior o volumen (valor 0-100).",
           {"accion": {"type": "string", "enum": ["pausa", "reanudar", "siguiente", "anterior", "volumen"]}, "valor": _I}, ["accion"]),
        _t("spotify_cuenta_playlists", "Lista las playlists de la persona en Spotify con su URI.", {}, []),
    ],
    "google_drive": [
        _t("drive_buscar", "Busca archivos en el Google Drive de la persona por nombre o contenido.", {"consulta": _S, "limite": _I}, ["consulta"]),
        _t("drive_listar", "Lista una carpeta de Google Drive (por defecto la raíz «Mi unidad»).", {"carpeta_id": _S}, []),
        _t("drive_leer", "Lee el texto de un archivo de Google Drive (Docs, Sheets como CSV, Slides, texto).", {"archivo_id": _S, "max_caracteres": _I}, ["archivo_id"]),
        _t("drive_descargar", "Descarga un archivo de Google Drive a la PC (Docs→DOCX, Sheets→XLSX, Slides→PPTX).", {"archivo_id": _S}, ["archivo_id"]),
        _t("drive_subir", "Sube un archivo de la PC a Google Drive. Solo si la persona lo pidió.", {"ruta": _S, "carpeta_id": _S}, ["ruta"]),
    ],
    "youtube": [
        _t("youtube_buscar", "Busca videos en YouTube con la cuenta de la persona y da sus enlaces.", {"consulta": _S, "limite": _I}, ["consulta"]),
        _t("youtube_listar_mis_listas", "Lista las playlists de YouTube de la persona.", {}, []),
        _t("youtube_listar_videos_lista", "Lista los videos de una playlist de YouTube (lista_id=LL para «Me gusta»).", {"lista_id": _S}, ["lista_id"]),
        _t("youtube_listar_suscripciones", "Lista los canales a los que está suscrita la persona en YouTube.", {}, []),
    ],
}
DUENO = {t["function"]["name"]: cid for cid, lista in HERRAMIENTAS.items() for t in lista}
NOMBRES = set(DUENO)


def pagina_callback(ok: bool, mensaje: str) -> str:
    color = "#2e7d32" if ok else "#c62828"
    return ("<!doctype html><html lang='es-MX'><head><meta charset='utf-8'><title>Matick · Conectores</title>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'></head>"
            "<body style='font-family:Segoe UI,sans-serif;background:#111;color:#eee;display:grid;place-items:center;min-height:90vh;margin:0'>"
            "<div style='max-width:520px;padding:28px;border-radius:16px;background:#1c1c1c;border:1px solid #333;text-align:center'>"
            "<h1 style='font-size:22px;color:%s'>%s</h1><p style='font-size:16px;line-height:1.5'>%s</p></div></body></html>"
            % (color, "Conectado" if ok else "No se pudo conectar", html.escape(mensaje)))
