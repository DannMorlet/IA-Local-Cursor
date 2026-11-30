"""Capacidades rescatadas dentro de Matick: jugar videojuegos (Sudeki y otros) y Spotify de verdad.

Viven en MCP\\servers\\capacidades-matick\\{juegos, spotify} y corren como servidores MCP stdio con el Python de
runtime\\aprendizaje-local (numpy, PyTorch con CUDA, mss, vgamepad, uiautomation). Este cliente los arranca al primer
uso, los mantiene vivos y los reinicia si se caen. Solo se ofrecen las herramientas útiles para cada petición.
"""
from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
BASE = RAIZ / "MCP" / "servers" / "capacidades-matick"
PYTHON = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Herramientas que se ofrecen al modelo (las demás siguen disponibles para los atajos internos).
OFRECIDAS = {
    "juegos": ("juego_abrir", "juego_iniciar_partida", "juego_jugar", "juego_jugar_estado", "juego_jugar_parar",
               "juego_ia_elegir", "juego_ia_estado", "juego_ia_jugar", "juego_ia_entrenar", "juego_ia_parar",
               "juego_contexto", "juego_notas",
               "juego_guia", "juego_copiloto_conquista", "mando_virtual", "juego_accion", "juego_controles", "juego_preparar"),
    "spotify": ("spotify_reproducir", "spotify_estado", "spotify_cola", "spotify_playlists", "spotify_reproducir_playlist"),
}
NOMBRES = {n for lista in OFRECIDAS.values() for n in lista}


class _Servidor:
    def __init__(self, nombre: str) -> None:
        self.nombre = nombre
        self.script = BASE / nombre / "server.py"
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.pendientes: dict[int, queue.Queue] = {}
        self.siguiente = 0
        self.herramientas: list[dict[str, Any]] = []

    def _lector(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for linea in iter(proc.stdout.readline, b""):
            try:
                msg = json.loads(linea.decode("utf-8", "replace"))
            except ValueError:
                continue
            q = self.pendientes.pop(msg.get("id"), None) if isinstance(msg, dict) else None
            if q is not None:
                q.put(msg)

    def _arrancar(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        if not PYTHON.is_file() or not self.script.is_file():
            raise RuntimeError("Falta %s o %s dentro de Matick." % (PYTHON.relative_to(RAIZ), self.script.relative_to(RAIZ)))
        self.proc = subprocess.Popen([str(PYTHON), "-X", "utf8", str(self.script)], cwd=str(self.script.parent),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=_SIN_VENTANA)
        threading.Thread(target=self._lector, args=(self.proc,), daemon=True).start()
        self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                 "clientInfo": {"name": "matick-studio-lm", "version": "1"}}, 30, arrancar=False)
        self._enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.herramientas = self._rpc("tools/list", {}, 30, arrancar=False).get("tools", [])

    def _enviar(self, msg: dict) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _rpc(self, metodo: str, params: dict, espera: float, arrancar: bool = True) -> dict:
        if arrancar:
            self._arrancar()
        self.siguiente += 1
        ident = self.siguiente
        q: queue.Queue = queue.Queue()
        self.pendientes[ident] = q
        self._enviar({"jsonrpc": "2.0", "id": ident, "method": metodo, "params": params})
        try:
            msg = q.get(timeout=espera)
        except queue.Empty:
            self.pendientes.pop(ident, None)
            raise RuntimeError("«%s» no respondió en %d s." % (self.nombre, espera)) from None
        if msg.get("error"):
            raise RuntimeError(str(msg["error"].get("message") or msg["error"])[:400])
        return msg.get("result") or {}

    def lista(self) -> list[dict[str, Any]]:
        with self.lock:
            self._arrancar()
            return list(self.herramientas)

    def llamar(self, herramienta: str, args: dict[str, Any], espera: float = 240) -> dict[str, Any]:
        with self.lock:
            try:
                return self._rpc("tools/call", {"name": herramienta, "arguments": args or {}}, espera)
            except (OSError, ValueError):  # tubería rota: reinicia una vez
                self.proc = None
                return self._rpc("tools/call", {"name": herramienta, "arguments": args or {}}, espera)


_SERVIDORES = {n: _Servidor(n) for n in OFRECIDAS}


def servidor_de(nombre: str) -> str | None:
    return next((s for s, lista in OFRECIDAS.items() if nombre in lista), None)


def herramientas_openai(grupos: tuple[str, ...]) -> list[dict[str, Any]]:
    """Esquemas (formato OpenAI) de las herramientas ofrecidas de esos grupos."""
    salida = []
    for g in grupos:
        try:
            for t in _SERVIDORES[g].lista():
                if t.get("name") in OFRECIDAS[g]:
                    salida.append({"type": "function", "function": {
                        "name": t["name"], "description": str(t.get("description", ""))[:900],
                        "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}}})
        except Exception:  # noqa: BLE001 - si un módulo no arranca, Matick sigue con lo demás
            continue
    return salida


def llamar(nombre: str, args: dict[str, Any], espera: float = 240) -> dict[str, Any]:
    grupo = servidor_de(nombre)
    if grupo is None:
        return {"content": [{"type": "text", "text": "Herramienta desconocida: %s" % nombre}], "isError": True}
    try:
        r = _SERVIDORES[grupo].llamar(nombre, args if isinstance(args, dict) else {}, espera)
        return {"content": r.get("content") or [{"type": "text", "text": "(sin respuesta)"}], "isError": bool(r.get("isError"))}
    except Exception as exc:  # noqa: BLE001 - el modelo recibe un error legible
        return {"content": [{"type": "text", "text": "No se pudo (%s): %s" % (nombre, str(exc)[:300])}], "isError": True}


def calentar() -> None:
    """Arranca los módulos en segundo plano para que la primera petición no espere."""
    def _ir() -> None:
        for s in _SERVIDORES.values():
            try:
                s.lista()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.2)
    threading.Thread(target=_ir, daemon=True).start()
