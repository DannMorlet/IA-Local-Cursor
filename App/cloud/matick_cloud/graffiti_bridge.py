"""Puente local y acotado al ejecutable de Graffiti."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path


class GraffitiError(RuntimeError):
    """Graffiti no pudo completar una operación local."""


class GraffitiUnavailable(GraffitiError):
    """No se encontró el ejecutable de Graffiti."""


class GraffitiBridge:
    MAX_QUERY_CHARS = 2000
    MAX_MAP_BYTES = 32 * 1024 * 1024
    MAX_RESULT_BYTES = 256 * 1024
    MAP_TICKET_TTL_S = 60
    _ENV_KEYS = {
        "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
        "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP",
    }

    def __init__(self, project_root: Path):
        self.root = project_root.resolve()
        self._lock = threading.RLock()
        self._map_tickets: dict[str, tuple[float, str]] = {}

    def _executable(self) -> Path | None:
        candidates = []
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            candidates.append(Path(local_app_data) / "Programs" / "graffiti" / "graffiti.exe")
        found = shutil.which("graffiti")
        if found:
            candidates.append(Path(found))
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved.is_file():
                return resolved
        return None

    def _environment(self, executable: Path) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if key.upper() in self._ENV_KEYS}
        env["PATH"] = os.pathsep.join(filter(None, (str(executable.parent), env.get("PATH", ""))))
        return env

    def _run(self, args: list[str], *, timeout: float, output_limit: int) -> str:
        executable = self._executable()
        if executable is None:
            raise GraffitiUnavailable("No se encontró Graffiti. Instálalo en el PATH de usuario.")
        try:
            result = subprocess.run(
                [str(executable), *args],
                cwd=str(self.root),
                env=self._environment(executable),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise GraffitiError("Graffiti agotó el tiempo de espera.") from exc
        except OSError as exc:
            raise GraffitiError("No se pudo iniciar Graffiti: " + str(exc)[:250]) from exc
        output = result.stdout or ""
        error = result.stderr or ""
        if len(output.encode("utf-8")) > output_limit or len(error.encode("utf-8")) > output_limit:
            raise GraffitiError("La salida de Graffiti superó el límite permitido.")
        if result.returncode:
            detail = (error or output).strip()
            raise GraffitiError(detail[:1000] or f"Graffiti terminó con código {result.returncode}.")
        return output

    def _map_path(self) -> Path:
        path = (self.root / ".graffiti" / "map.html").resolve()
        if not path.is_relative_to(self.root):
            raise GraffitiError("La ruta del mapa de Graffiti debe permanecer dentro del proyecto.")
        return path

    def status(self) -> dict[str, object]:
        executable = self._executable()
        map_path = self._map_path()
        map_ready = map_path.is_file()
        map_size = map_path.stat().st_size if map_ready else 0
        map_error = ""
        if map_size > self.MAX_MAP_BYTES:
            map_ready = False
            map_error = "El mapa supera el límite de tamaño del visor."
        version = None
        if executable is not None:
            version = self._run(["version"], timeout=10, output_limit=4096).strip()
        return {
            "installed": executable is not None,
            "version": version,
            "map_ready": map_ready,
            "map_size_bytes": map_size,
            "map_error": map_error,
        }

    def query(self, query: str) -> str:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Escribe una consulta para Graffiti.")
        cleaned = query.strip()
        if len(cleaned) > self.MAX_QUERY_CHARS:
            raise ValueError(f"La consulta no puede superar {self.MAX_QUERY_CHARS} caracteres.")
        with self._lock:
            return self._run(
                ["query", cleaned],
                timeout=60,
                output_limit=self.MAX_RESULT_BYTES,
            ).strip()

    def build(self) -> dict[str, object]:
        with self._lock:
            output = self._run(["."], timeout=1800, output_limit=self.MAX_RESULT_BYTES)
            map_path = self._map_path()
            if not map_path.is_file():
                raise GraffitiError("Graffiti terminó, pero no generó .graffiti\\map.html.")
            map_size = map_path.stat().st_size
            if map_size > self.MAX_MAP_BYTES:
                raise GraffitiError("El mapa supera el límite de tamaño del visor de Matick.")
            return {"output": output.strip()[:12000], "map_ready": True, "map_size_bytes": map_size}

    def map_html(self) -> str:
        with self._lock:
            path = self._map_path()
            if not path.is_file():
                raise FileNotFoundError("Aún no existe .graffiti\\map.html. Genera el mapa primero.")
            if path.stat().st_size > self.MAX_MAP_BYTES:
                raise GraffitiError("El mapa supera el límite de tamaño del visor de Matick.")
            try:
                return path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as exc:
                raise GraffitiError("No se pudo leer el mapa de Graffiti: " + str(exc)[:250]) from exc

    def issue_map_ticket(self, theme: str) -> tuple[str, int]:
        if not isinstance(theme, str) or theme not in {"light", "dark"}:
            raise ValueError("El tema del mapa debe ser light o dark.")
        now = time.monotonic()
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            self._map_tickets = {
                key: value for key, value in self._map_tickets.items() if value[0] > now
            }
            self._map_tickets[ticket] = (now + self.MAP_TICKET_TTL_S, theme)
        return ticket, self.MAP_TICKET_TTL_S

    def consume_map_ticket(self, ticket: str) -> str | None:
        if not isinstance(ticket, str) or len(ticket) != 43 or not re.fullmatch(r"[A-Za-z0-9_-]+", ticket):
            return None
        with self._lock:
            value = self._map_tickets.pop(ticket, None)
        if value is None or value[0] <= time.monotonic():
            return None
        return value[1]

    def map_document(self, theme: str) -> tuple[str, str]:
        if not isinstance(theme, str) or theme not in {"light", "dark"}:
            raise ValueError("El tema del mapa debe ser light o dark.")
        html = self.map_html()
        csp_meta = re.compile(
            r'<meta\s+http-equiv=["\']Content-Security-Policy["\'][^>]*>',
            re.IGNORECASE,
        )
        match = csp_meta.search(html)
        if match is None:
            raise GraffitiError("El mapa no declara una política de seguridad válida.")
        html = html[:match.start()] + html[match.end():]
        script_pattern = re.compile(r"(<script\b[^>]*>)(.*?)(</script\s*>)", re.IGNORECASE | re.DOTALL)
        hashes: list[str] = []
        graph_background, graph_label = (
            ("#17191c", "#eef1f5") if theme == "dark" else ("#fffef9", "#28251b")
        )

        def secure_script(script: re.Match[str]) -> str:
            code = script.group(2)
            if "application/json" not in script.group(1).lower():
                code = code.replace("#0b0f17", graph_background).replace("#e6edf3", graph_label)
            digest = base64.b64encode(hashlib.sha256(code.encode("utf-8")).digest()).decode("ascii")
            hashes.append("'sha256-" + digest + "'")
            return script.group(1) + code + script.group(3)

        if theme == "dark":
            css = """<style>
html,body{background:#17191c!important;color:#eef1f5!important}
#c{background:#17191c!important}
.panel{background:rgba(32,35,39,.96)!important;border-color:#363a40!important;box-shadow:0 10px 32px #0005}
h1{color:#eef1f5!important}.muted,h2,.cnt{color:#a4acb6!important}
h2 .acts{color:#f1c62f!important}
#search{background:#292c31!important;border-color:#444950!important;color:#eef1f5!important}
#search:focus{border-color:#f1c62f!important}
.fitbtn{background:rgba(32,35,39,.96)!important;border-color:#444950!important;color:#eef1f5!important}
.tip,#toast{background:#202327!important;border-color:#444950!important;color:#eef1f5!important}
label.row:hover{background:#292c31}
</style>"""
        else:
            css = """<style>
html,body{background:#fffef9!important;color:#28251b!important}
#c{background:#fffef9!important}
.panel{background:rgba(255,253,247,.97)!important;border-color:#e7dfc2!important;box-shadow:0 10px 32px rgba(80,63,10,.16)}
h1{color:#28251b!important}.muted,h2,.cnt{color:#776f58!important}
h2 .acts{color:#987514!important}
#search{background:#fff!important;border-color:#e4dcc3!important;color:#28251b!important}
#search:focus{border-color:#d3ad27!important}
.fitbtn{background:#ffdc56!important;border-color:#e9c641!important;color:#33290d!important}
.fitbtn:hover{border-color:#b99517!important;color:#1d1706!important}
.tip,#toast{background:#fffdf7!important;border-color:#e7dfc2!important;color:#28251b!important}
label.row:hover{background:#fff7d8}
</style>"""
        head_end = re.search(r"</head\s*>", html, re.IGNORECASE)
        if head_end is None:
            raise GraffitiError("El mapa no contiene un encabezado HTML válido.")
        html = html[:head_end.start()] + css + html[head_end.start():]
        body_end = re.search(r"</body\s*>", html, re.IGNORECASE)
        if body_end is None:
            raise GraffitiError("El mapa no contiene un cuerpo HTML válido.")
        resize_script = (
            "<script>(()=>{const fit=()=>{if(innerWidth>0&&innerHeight>0)"
            "dispatchEvent(new Event('resize'));else setTimeout(fit,50);};"
            "fit();addEventListener('load',fit,{once:true});})();</script>"
        )
        html = html[:body_end.start()] + resize_script + html[body_end.start():]
        html = script_pattern.sub(secure_script, html)
        if not hashes:
            raise GraffitiError("El mapa no contiene scripts que se puedan aislar.")
        policy = (
            "default-src 'none'; base-uri 'none'; form-action 'none'; "
            "script-src " + " ".join(hashes) + "; style-src 'unsafe-inline'; "
            "img-src data:; connect-src 'none'; worker-src blob:; frame-src 'none'; "
            "object-src 'none'; frame-ancestors 'self'"
        )
        return html, policy
