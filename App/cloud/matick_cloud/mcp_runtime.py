"""Puente MCP local para las tareas Work de Matick."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


class McpRuntimeError(RuntimeError):
    """El servidor MCP local no pudo responder de forma válida."""


class CursorMcpRuntime:
    """Inicia bajo demanda el MCP empaquetado de control de Matick."""

    def __init__(self, project_root: Path):
        self.root = project_root.resolve()
        self.config_path = self.root / "MCP" / "config" / "mcp.json"
        self.security_config_path = self.root / "datos" / "configuracion" / "seguridad.json"
        self.runtime_config_path = self.root / "datos" / "configuracion" / "mcp-seguridad-runtime.json"
        self.name = "cursor-mcp"
        self._process: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._next_id = 0
        self._responses: queue.Queue[str | None] | None = None
        self.request_timeout = 30.0
        self.tool_timeout = 180.0

    def _write_runtime_security_config(self) -> Path:
        """Copia solo la configuración MCP activa y aplica el modo elegido en Matick."""
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            settings = json.loads(self.security_config_path.read_text(encoding="utf-8"))
            server = config["mcpServers"][self.name]
            mode = settings.get("approval_mode", "automatic")
            sandbox = settings.get("sandbox_level", "low")
        except FileNotFoundError:
            try:
                config = json.loads(self.config_path.read_text(encoding="utf-8"))
                server = config["mcpServers"][self.name]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise McpRuntimeError("No se pudo leer la configuración MCP local de Matick.") from exc
            mode, sandbox = "automatic", "low"
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise McpRuntimeError("No se pudo preparar la política MCP local de Matick.") from exc
        if server.get("disabled") is True:
            raise McpRuntimeError("El MCP de herramientas de Matick está desactivado.")
        # 'full' no activa el modo MCP 'total', que puede escapar de las raíces permitidas.
        mapped = {"ask": "manual", "smart": "ia", "automatic": "automatico", "full": "automatico"}.get(mode)
        if mapped is None or sandbox not in {"low", "high"}:
            raise McpRuntimeError("El modo de seguridad guardado en Matick no es válido.")
        if sandbox == "high":
            mapped = "manual"
        server["modo"] = mapped
        server["total_confirmado"] = ""
        server["matick_solo_lectura"] = sandbox == "high"
        # El MCP «Cursor» lee «modo» en la RAÍZ de su config (permissions.py). Antes solo iba dentro de
        # mcpServers, así que siempre quedaba en «manual» y pedía una ventana de aprobación por cada clic.
        # Se parte de su propio config.json (raíces, teclas peligrosas, tiempos) y se aplica el modo de Matick.
        try:
            propio = json.loads((self.root / "MCP" / "servers" / "cursor-mcp" / "cursor-mcp" / "config.json")
                                .read_text(encoding="utf-8-sig"))
            if not isinstance(propio, dict):
                propio = {}
        except (OSError, ValueError):
            propio = {}
        for clave, valor in propio.items():
            if clave not in config:
                config[clave] = valor
        config["modo"] = mapped
        config["total_confirmado"] = ""
        config["matick_solo_lectura"] = sandbox == "high"
        self.runtime_config_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.runtime_config_path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(temporary, self.runtime_config_path)
        except OSError as exc:
            raise McpRuntimeError("No se pudo guardar la política MCP dentro de datos de Matick.") from exc
        return self.runtime_config_path

    def is_configured(self) -> bool:
        """Comprueba archivos locales sin iniciar el proceso MCP."""
        try:
            server = self._server_config()
            command = str(server.get("command", "")).replace("${MATICK_ROOT}", str(self.root))
            args = [str(value).replace("${MATICK_ROOT}", str(self.root)) for value in server.get("args", [])]
            executable = self._inside_root(command, "command")
            return executable.is_file() and any(arg.replace("/", "\\").endswith("cursor-mcp\\cursor-mcp\\server.py")
                                                and Path(arg).is_file() for arg in args)
        except (McpRuntimeError, OSError, ValueError):
            return False

    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _server_config(self) -> dict[str, Any]:
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            server = config["mcpServers"][self.name]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise McpRuntimeError("No se pudo leer la configuración MCP interna de Matick.") from exc
        if server.get("disabled") is True:
            raise McpRuntimeError("El MCP de herramientas de Matick está desactivado.")
        return server

    def _inside_root(self, value: str, field: str) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.root / path
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise McpRuntimeError("Matick bloqueó una ruta MCP fuera de su carpeta: " + field)
        return resolved

    def _start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        server = self._server_config()
        runtime_config = self._write_runtime_security_config()
        command = str(server.get("command", "")).replace("${MATICK_ROOT}", str(self.root))
        args = [str(value).replace("${MATICK_ROOT}", str(self.root)) for value in server.get("args", [])]
        cwd = str(server.get("cwd", "")).replace("${MATICK_ROOT}", str(self.root))
        executable = self._inside_root(command, "command")
        script_args = [str(self._inside_root(arg, "args")) if Path(arg).is_absolute() else arg for arg in args]
        working = self._inside_root(cwd, "cwd")
        if not executable.is_file() or not working.is_dir():
            raise McpRuntimeError("Falta el runtime o el servidor MCP incluido en Matick.")
        if any(arg.casefold().endswith("server.py") and not Path(arg).is_file() for arg in script_args):
            raise McpRuntimeError("No se encontró el archivo del servidor MCP de Matick.")
        env = {key: value for key, value in os.environ.items()
               if key.upper() in {
                   "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
                   "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
                   "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
                   "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
               }}
        env["MATICK_ROOT"] = str(self.root)
        env["CURSOR_MCP_CONFIG"] = str(runtime_config)
        temp_root = (self.root / "datos" / "temporales" / "mcp").resolve()
        if not temp_root.is_relative_to(self.root):
            raise McpRuntimeError("La carpeta temporal MCP debe permanecer dentro de Matick.")
        temp_root.mkdir(parents=True, exist_ok=True)
        for key in ("TEMP", "TMP", "TMPDIR"):
            env[key] = str(temp_root)
        for key, value in (server.get("env") or {}).items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise McpRuntimeError("La configuración MCP contiene una variable inválida.")
            if any(marker in key.upper() for marker in ("UNSLOTH", "LMSTUDIO", "LM_STUDIO")):
                raise McpRuntimeError("Matick bloqueó una variable de integración externa en su MCP.")
            expanded = value.replace("${MATICK_ROOT}", str(self.root))
            if Path(expanded).is_absolute():
                expanded = str(self._inside_root(expanded, "env." + key))
            env[key] = expanded
        self._process = subprocess.Popen(
            [str(executable), *script_args], cwd=str(working), env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._start_reader(self._process)
        try:
            self._request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                          "clientInfo": {"name": "Matick Studio LM", "version": "local"}})
            self._notify("notifications/initialized", {})
        except Exception:
            self.close()
            raise

    def _start_reader(self, process: subprocess.Popen) -> None:
        """Lee stdout en segundo plano para poder limitar la espera también en Windows."""
        responses: queue.Queue[str | None] = queue.Queue()
        self._responses = responses

        def read_output() -> None:
            try:
                if process.stdout is not None:
                    for line in process.stdout:
                        responses.put(line)
            except (OSError, ValueError):
                pass
            finally:
                responses.put(None)

        threading.Thread(target=read_output, name="MatickMCPReader", daemon=True).start()

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.poll() is not None or process.stdin is None:
            raise McpRuntimeError("El servidor MCP de Matick se cerró.")
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False) + "\n")
        process.stdin.flush()

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        process = self._process
        if process is None or process.poll() is not None or process.stdin is None or process.stdout is None:
            raise McpRuntimeError("El servidor MCP de Matick no está activo.")
        self._next_id += 1
        request_id = self._next_id
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}, ensure_ascii=False) + "\n")
        process.stdin.flush()
        responses = self._responses
        if responses is None:
            raise McpRuntimeError("El canal de respuesta MCP no está disponible.")
        timeout = self.tool_timeout if method == "tools/call" else self.request_timeout
        deadline = time.monotonic() + timeout
        while True:
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise queue.Empty
                line = responses.get(timeout=remaining)
            except queue.Empty:
                self.close()
                raise McpRuntimeError("El servidor MCP agotó el tiempo de espera. Se cerró la conexión; "
                                      "el resultado de la acción podría ser desconocido.") from None
            if line is None:
                raise McpRuntimeError("El servidor MCP cerró el canal antes de responder.")
            try:
                response = json.loads(line)
            except ValueError:
                continue
            if not isinstance(response, dict) or response.get("id") != request_id:
                continue
            if "error" in response:
                raise McpRuntimeError(str(response["error"].get("message", "Error MCP"))[:1000])
            result = response.get("result")
            if not isinstance(result, dict):
                raise McpRuntimeError("La respuesta MCP no contiene un resultado válido.")
            return result

    def list_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            self._start()
            self._write_runtime_security_config()
            result = self._request("tools/list", {})
            rows = result.get("tools")
            if not isinstance(rows, list):
                raise McpRuntimeError("MCP no devolvió un catálogo de herramientas válido.")
            return [row for row in rows if isinstance(row, dict) and isinstance(row.get("name"), str)
                    and isinstance(row.get("inputSchema"), dict)]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(name, str) or not name or not isinstance(arguments, dict):
            raise McpRuntimeError("La llamada MCP tiene nombre o argumentos inválidos.")
        if len(json.dumps(arguments, ensure_ascii=False)) > 24000:
            raise McpRuntimeError("Los argumentos MCP superan el límite de Matick.")
        with self._lock:
            self._start()
            self._write_runtime_security_config()
            return self._request("tools/call", {"name": name, "arguments": arguments})

    def close(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._responses = None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            if process is not None:
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
