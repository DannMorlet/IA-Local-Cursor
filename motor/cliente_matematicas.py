"""Cliente del motor matemático de Tal.

Corre ``motor/matematicas.py --servidor`` en un proceso hijo (mismo Python de
Matick) para que un cálculo simbólico pesado nunca congele al worker de Tal:
si tarda demasiado se mata el proceso y se levanta otro.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

_SCRIPT = Path(__file__).resolve().parent / "matematicas.py"
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class ClienteMatematicas:
    def __init__(self, timeout_s: float = 70.0) -> None:
        self.timeout_s = timeout_s
        self._proc: subprocess.Popen | None = None
        self._lineas: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()

    # -- proceso -------------------------------------------------------------
    def _lector(self, proc: subprocess.Popen, q: queue.Queue) -> None:
        try:
            for linea in proc.stdout:  # type: ignore[union-attr]
                q.put(linea)
        finally:
            q.put(None)

    def _iniciar(self) -> None:
        self._lineas = queue.Queue()
        self._proc = subprocess.Popen(
            [sys.executable, "-u", str(_SCRIPT), "--servidor"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=_CREATE_NO_WINDOW,
            cwd=str(_SCRIPT.parent.parent),
        )
        threading.Thread(target=self._lector, args=(self._proc, self._lineas), daemon=True).start()
        listo = self._lineas.get(timeout=60)
        if not listo or "listo" not in listo:
            raise RuntimeError("el motor matemático no arrancó")

    def _matar(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:  # noqa: BLE001
                pass
        self._proc = None

    def precalentar(self) -> None:
        """Arranca el proceso en segundo plano (importa SymPy/Matplotlib)."""

        def run() -> None:
            with self._lock:
                try:
                    if self._proc is None or self._proc.poll() is not None:
                        self._iniciar()
                except Exception:  # noqa: BLE001
                    self._matar()

        threading.Thread(target=run, daemon=True).start()

    # -- API -----------------------------------------------------------------
    def resolver(self, texto: str) -> dict[str, Any] | None:
        with self._lock:
            for intento in range(2):
                try:
                    if self._proc is None or self._proc.poll() is not None:
                        self._iniciar()
                    assert self._proc is not None and self._proc.stdin is not None
                    self._proc.stdin.write(json.dumps({"texto": texto}, ensure_ascii=False) + "\n")
                    self._proc.stdin.flush()
                    linea = self._lineas.get(timeout=self.timeout_s)
                    if linea is None:
                        raise RuntimeError("el motor matemático se cerró")
                    resp = json.loads(linea)
                    if resp.get("reciclar"):
                        self._matar()
                    return resp.get("resultado")
                except queue.Empty:
                    self._matar()
                    return {
                        "texto": "Ese cálculo es demasiado pesado para hacerlo en poco más de un minuto. "
                                 "Prueba con límites numéricos (te doy el valor con 20 dígitos) o simplifica la expresión.",
                        "graficas": [],
                    }
                except Exception:  # noqa: BLE001
                    self._matar()
                    if intento == 1:
                        return None
            return None

    def cerrar(self) -> None:
        self._matar()
