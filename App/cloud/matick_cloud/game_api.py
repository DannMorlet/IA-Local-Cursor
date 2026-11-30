"""Coordinación no bloqueante del motor de juego y su telemetría."""
from __future__ import annotations

import importlib
import importlib.util
import json
import math
import secrets
import struct
import threading
import time
from numbers import Real
from typing import Any

MODES = frozenset({"combate", "exploracion", "pausa", "benchmark_dry_run"})
METRIC_FIELDS = (
    "fps_reales",
    "t_captura_ms",
    "t_roi_ms",
    "t_inferencia_ms",
    "t_input_ms",
    "total_ms",
    "vram_mb",
)
_TICKET_TTL_S = 30.0
_PACKAGE = __package__ or "matick_cloud"


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(f"{_PACKAGE}.{name}") is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _metric(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"Telemetría inválida: {name} debe ser numérico.")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"Telemetría inválida: {name} debe ser finito y no negativo.")
    return number


class GameManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tickets: dict[str, float] = {}
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._mode_event = threading.Event()
        self._deadline_monotonic: float | None = None
        self._engine: Any = None
        self._cortex: Any = None
        self._state: dict[str, Any] = {
            "enabled": False,
            "estado": "apagado",
            "modo_actual": "pausa",
            "juego": "",
            "duracion_s": None,
            "inputs_habilitados": False,
            "motor_disponible": _module_available("vision_300hz_engine"),
            "cortex_disponible": _module_available("game_cortex_npu"),
            "error": None,
            "avisos": [],
            "cortex": {},
            "fps_reales": 0.0,
            "t_captura_ms": 0.0,
            "t_roi_ms": 0.0,
            "t_inferencia_ms": 0.0,
            "t_input_ms": 0.0,
            "total_ms": 0.0,
            "vram_mb": 0.0,
            "updated_at": time.time(),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state, objetivo_fps=300, objetivo_total_ms=1000 / 300)

    def start(
        self,
        modo_actual: str,
        inputs_habilitados: bool,
        juego: str = "",
        duracion_s: int | None = None,
    ) -> tuple[dict[str, Any], int]:
        if not isinstance(modo_actual, str) or modo_actual not in MODES:
            raise ValueError("modo_actual debe ser combate, exploracion, pausa o benchmark_dry_run.")
        if not isinstance(inputs_habilitados, bool):
            raise ValueError("inputs_habilitados debe ser booleano.")
        if not isinstance(juego, str) or len(juego) > 120:
            raise ValueError("juego debe ser texto de hasta 120 caracteres.")
        if duracion_s is not None and (
            isinstance(duracion_s, bool) or not isinstance(duracion_s, int) or not 1 <= duracion_s <= 86400
        ):
            raise ValueError("duracion_s debe ser un entero entre 1 y 86400.")
        if modo_actual == "benchmark_dry_run" and inputs_habilitados:
            raise ValueError("benchmark_dry_run no permite habilitar inputs.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                if self._state["enabled"]:
                    return dict(self._state), 200
                return dict(self._state), 409
            self._stop_event = threading.Event()
            self._mode_event = threading.Event()
            self._deadline_monotonic = time.monotonic() + duracion_s if duracion_s is not None else None
            self._engine = None
            self._cortex = None
            self._state.update(
                enabled=True,
                estado="iniciando",
                modo_actual=modo_actual,
                juego=juego.strip(),
                duracion_s=duracion_s,
                inputs_habilitados=inputs_habilitados,
                error=None,
                avisos=[],
                updated_at=time.time(),
            )
            self._thread = threading.Thread(target=self._run, name="MatickGameEngine", daemon=True)
            self._thread.start()
            return dict(self._state), 202

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._thread and self._thread.is_alive():
                self._state.update(enabled=False, estado="deteniendo", duracion_s=None, inputs_habilitados=False, updated_at=time.time())
                self._stop_event.set()
            else:
                estado = "error" if self._state["error"] else "apagado"
                self._state.update(enabled=False, estado=estado, duracion_s=None, inputs_habilitados=False, updated_at=time.time())
            return dict(self._state)

    def set_profile(self, modo_actual: str) -> dict[str, Any]:
        if not isinstance(modo_actual, str) or modo_actual not in MODES:
            raise ValueError("modo_actual debe ser combate, exploracion, pausa o benchmark_dry_run.")
        with self._lock:
            self._state["modo_actual"] = modo_actual
            if modo_actual == "benchmark_dry_run":
                self._state["inputs_habilitados"] = False
            self._state["updated_at"] = time.time()
            self._mode_event.set()
            return dict(self._state)

    def issue_ticket(self) -> tuple[str, int]:
        now = time.monotonic()
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            self._tickets = {key: expiry for key, expiry in self._tickets.items() if expiry > now}
            if len(self._tickets) >= 256:
                raise RuntimeError("Hay demasiados tickets WebSocket pendientes.")
            self._tickets[ticket] = now + _TICKET_TTL_S
        return ticket, int(_TICKET_TTL_S)

    def consume_ticket(self, ticket: str) -> bool:
        now = time.monotonic()
        with self._lock:
            expiry = self._tickets.pop(ticket, None)
            return expiry is not None and expiry > now

    def _mode_and_inputs(self) -> tuple[str, bool]:
        with self._lock:
            return self._state["modo_actual"], self._state["inputs_habilitados"]

    def _publish_error(self, message: str) -> None:
        with self._lock:
            self._state.update(
                enabled=False,
                estado="error",
                duracion_s=None,
                inputs_habilitados=False,
                error=message[:300],
                updated_at=time.time(),
            )

    def _run(self) -> None:
        engine = None
        cortex = None
        failure: str | None = None
        try:
            module = importlib.import_module(".vision_300hz_engine", _PACKAGE)
            engine_type = getattr(module, "Vision300HzEngine")
            modo, inputs = self._mode_and_inputs()
            perfil = modo if modo in {"combate", "exploracion"} else "combate"
            estado_motor = "combate" if modo == "benchmark_dry_run" else modo
            engine = engine_type(
                target_fps=300,
                dry_run=not inputs,
                profile=perfil,
                ipc=True,
            )
            if modo in {"combate", "exploracion"}:
                engine.set_profile(modo)
            engine.set_state(estado_motor)
            with self._lock:
                self._engine = engine
            engine.start()

            try:
                cortex_module = importlib.import_module(".game_cortex_npu", _PACKAGE)
                cortex_type = getattr(cortex_module, "GameCortexNPU")
                cortex = cortex_type(intervalo_s=1.5, shm_prefix="matick_300hz")
                with self._lock:
                    self._cortex = cortex
                cortex.start()
            except Exception as exc:
                with self._lock:
                    self._state["avisos"] = [f"Cortex no disponible: {type(exc).__name__}: {str(exc)[:200]}"]

            with self._lock:
                if self._state["enabled"]:
                    self._state.update(estado="activo", updated_at=time.time())
            applied_mode: str | None = None
            last_cortex_snapshot = 0.0
            while not self._stop_event.is_set():
                if self._deadline_monotonic is not None and time.monotonic() >= self._deadline_monotonic:
                    with self._lock:
                        self._state.update(enabled=False, estado="deteniendo", inputs_habilitados=False, updated_at=time.time())
                    self._stop_event.set()
                    break
                modo, _ = self._mode_and_inputs()
                if modo != applied_mode or self._mode_event.is_set():
                    if modo in {"combate", "exploracion"}:
                        engine.set_profile(modo)
                    engine.set_state("combate" if modo == "benchmark_dry_run" else modo)
                    applied_mode = modo
                    self._mode_event.clear()
                telemetry = engine.telemetry
                if not isinstance(telemetry, dict):
                    raise ValueError("Vision300HzEngine.telemetry debe ser un diccionario.")
                values = {name: _metric(telemetry.get(name), name) for name in METRIC_FIELDS}
                reported_mode = telemetry.get("modo_actual", modo)
                if reported_mode not in MODES:
                    raise ValueError("Telemetría inválida: modo_actual no reconocido.")
                with self._lock:
                    self._state.update(values, modo_actual=reported_mode, updated_at=time.time())
                now = time.monotonic()
                if cortex is not None and now - last_cortex_snapshot >= 1.0:
                    try:
                        cortex_state = cortex.estado()
                        if not isinstance(cortex_state, dict):
                            raise ValueError("GameCortexNPU.estado() debe devolver un diccionario.")
                        json.dumps(cortex_state, ensure_ascii=False, allow_nan=False)
                    except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
                        with self._lock:
                            self._state["avisos"] = [f"Telemetría Cortex inválida: {type(exc).__name__}: {str(exc)[:180]}"]
                    else:
                        with self._lock:
                            self._state.update(cortex=cortex_state, updated_at=time.time())
                    last_cortex_snapshot = now
                self._stop_event.wait(0.1)
        except Exception as exc:
            failure = f"{type(exc).__name__}: {str(exc)[:240]}"
            self._publish_error(failure)
        finally:
            cleanup_errors: list[str] = []
            for worker in (cortex, engine):
                if worker is not None:
                    try:
                        worker.stop()
                    except Exception as exc:
                        cleanup_errors.append(f"{type(exc).__name__}: {str(exc)[:180]}")
            with self._lock:
                self._engine = None
                self._cortex = None
                if failure is None:
                    self._state.update(
                        enabled=False,
                        estado="error" if cleanup_errors else "apagado",
                        duracion_s=None,
                        inputs_habilitados=False,
                        error="; ".join(cleanup_errors) if cleanup_errors else None,
                        updated_at=time.time(),
                    )


_MANAGER = GameManager()


def snapshot() -> dict[str, Any]:
    return _MANAGER.snapshot()


def start(
    modo_actual: str,
    inputs_habilitados: bool = False,
    juego: str = "",
    duracion_s: int | None = None,
) -> tuple[dict[str, Any], int]:
    return _MANAGER.start(modo_actual, inputs_habilitados, juego, duracion_s)


def stop() -> dict[str, Any]:
    return _MANAGER.stop()


def set_profile(modo_actual: str) -> dict[str, Any]:
    return _MANAGER.set_profile(modo_actual)


def issue_ticket() -> tuple[str, int]:
    return _MANAGER.issue_ticket()


def consume_ticket(ticket: str) -> bool:
    return _MANAGER.consume_ticket(ticket)


def websocket_text_frame(payload: bytes) -> bytes:
    size = len(payload)
    if size < 126:
        header = bytes((0x81, size))
    elif size <= 0xFFFF:
        header = bytes((0x81, 126)) + struct.pack("!H", size)
    else:
        header = bytes((0x81, 127)) + struct.pack("!Q", size)
    return header + payload


def websocket_snapshot_frame() -> bytes:
    payload = json.dumps(snapshot(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return websocket_text_frame(payload)
