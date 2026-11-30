"""Coordinador exclusivo de IAs para videojuegos en Matick Studio LM.

Garantiza estrictamente **1 sola IA activa a la vez por sesión** entre:
  - `clasico`: Matick Clásico (Game 300 Hz / jugador + UI-TARS opcional)
  - `nitrogen`: NitroGen · Foundation Agent para Action Games (RTX 5060 + vgamepad)
  - `sb3`: Stable-Baselines3 (PPO / DQN en RTX 5060)
  - `rllib`: Ray RLlib (PPO / DQN en PyTorch GPU)

Si el usuario cambia de IA o inicia una nueva sesión, cualquier motor o worker
previo se detiene primero (libera VRAM, proceso y mando virtual ViGEmBus) antes
de iniciar el nuevo.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any
import uuid

from . import game_api


RAIZ = Path(__file__).resolve().parents[3]
PYTHON_GPU = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
WORKER_SCRIPT = Path(__file__).resolve().with_name("juegos_ia_worker.py")
NITROGEN_REPO = RAIZ / "Motores de Inferencia" / "juegos-ia" / "NitroGen"
NITROGEN_CKPT = RAIZ / "Motores de Inferencia" / "juegos-ia" / "checkpoints" / "ng.pt"
RL_RAIZ = RAIZ / "Datasets" / "juegos-jugados"
JUGAR_CTL_CLASICO = RAIZ / "MCP" / "servers" / "capacidades-matick" / "juegos" / "datos" / "jugar-control.json"
JUGAR_EST_CLASICO = RAIZ / "MCP" / "servers" / "capacidades-matick" / "juegos" / "datos" / "jugar-estado.json"

# «lenguaje» (2026-11-23): juega tu modelo de Matick con sus herramientas; ningún otro modelo se carga.
MOTORES_VALIDOS = ("lenguaje", "clasico", "nitrogen", "sb3", "rllib")
MODOS_VALIDOS = ("jugar", "entrenar", "probar")

CATALOGO_MOTORES: dict[str, dict[str, str]] = {
    "lenguaje": {
        "id": "lenguaje",
        "nombre": "Matick IA · lenguaje + herramientas",
        "subtitulo": "Juega tu modelo de Matick con sus herramientas (jugador base + visión del propio modelo)",
        "tipo": "Modelo de lenguaje",
    },
    "clasico": {
        "id": "clasico",
        "nombre": "Matick Clásico",
        "subtitulo": "300 Hz DXGI + jugador adaptativo + UI-TARS opcional",
        "tipo": "Clásico",
    },
    "nitrogen": {
        "id": "nitrogen",
        "nombre": "NitroGen · Action Games",
        "subtitulo": "Modelo visual → mando Xbox 360 en milisegundos (RTX 5060)",
        "tipo": "Foundation Agent",
    },
    "sb3": {
        "id": "sb3",
        "nombre": "Stable-Baselines3",
        "subtitulo": "Entrena tu propio bot PPO o DQN en minutos en GPU",
        "tipo": "Reinforcement Learning",
    },
    "rllib": {
        "id": "rllib",
        "nombre": "Ray RLlib",
        "subtitulo": "Políticas PPO / DQN escalables en PyTorch GPU",
        "tipo": "Reinforcement Learning",
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "motor_elegido": "clasico",
    "algoritmo": "PPO",
    "entorno": "CartPole-v1",
    "juego": "",
    "ventana": "",
    "timesteps": 4000,
    "iteraciones": 3,
    "num_inference_timesteps": 16,
    "hz": 30,
    "checkpoint": "",
    "inputs_habilitados": False,
    # Al jugar solo queda cargado 1 modelo (la IA elegida); el resto se libera y se recarga al terminar.
    "un_solo_modelo": True,
}

EN_LINEA = (
    "pubg", "fortnite", "valorant", "apex legends", "counter-strike", "rainbow six",
    "call of duty", "overwatch", "destiny", "escape from tarkov", "fall guys",
    "dead by daylight", "league of legends", "rocket league", "warzone", "battlefield",
)
MMO_Y_LINEA = (
    "conquer", "conquista online", "conquista", "mu online", "ragnarok",
    "world of warcraft", "wow classic", "lineage", "tibia", "maplestory", "runescape",
    "albion", "black desert", "lost ark", "new world", "final fantasy xiv",
    "guild wars", "perfect world", "metin2", "silkroad", "gunbound", "flyff", "aion",
    "archeage", "tera", "diablo iv", "path of exile", "roblox", "minecraft online",
    "gta online", "fifa online", "free fire", "genshin",
)
ANTICHEAT = ("easyanticheat", "beclient", "battleye", "vanguard", "equ8", "xigncode", "gameguard")

_LOCK = threading.RLock()
_PROC: subprocess.Popen[str] | None = None


def _paths(data_root: Path) -> tuple[Path, Path, Path, Path, Path]:
    root = Path(data_root).resolve()
    return (
        root / "configuracion" / "juego-ia-sesion.json",
        root / "temporales" / "juego-ia-estado.json",
        root / "temporales" / "juego-ia-control.json",
        root / "temporales" / "juego-ia-job.json",
        root / "registros" / "juego-ia-worker.log",
    )


def _leer_json(ruta: Path) -> dict[str, Any]:
    for intento in range(3):
        try:
            data = json.loads(ruta.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            if intento < 2:
                time.sleep(0.015)
    return {}


def _escribir_json(ruta: Path, datos: dict[str, Any]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    contenido = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    tmp = ruta.with_suffix(ruta.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(contenido, encoding="utf-8")
    try:
        for intento in range(10):
            try:
                os.replace(tmp, ruta)
                return
            except PermissionError:
                if intento < 9:
                    time.sleep(0.03)
        for intento in range(4):
            try:
                ruta.write_text(contenido, encoding="utf-8")
                return
            except PermissionError:
                if intento < 3:
                    time.sleep(0.04)
                else:
                    raise
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _pid_vivo(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return int(code.value) == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _terminar_pid(pid: int) -> None:
    if not _pid_vivo(pid):
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
            capture_output=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def leer_config(data_root: Path) -> dict[str, Any]:
    cfg_path, *_ = _paths(data_root)
    raw = _leer_json(cfg_path)
    merged = dict(DEFAULT_CONFIG)
    merged.update(raw)
    if merged.get("motor_elegido") not in MOTORES_VALIDOS:
        merged["motor_elegido"] = "clasico"
    if str(merged.get("algoritmo") or "").upper() not in {"PPO", "DQN"}:
        merged["algoritmo"] = "PPO"
    else:
        merged["algoritmo"] = str(merged["algoritmo"]).upper()
    merged["timesteps"] = max(500, min(2_000_000, int(merged.get("timesteps") or 4000)))
    merged["iteraciones"] = max(1, min(2000, int(merged.get("iteraciones") or 3)))
    merged["num_inference_timesteps"] = max(4, min(32, int(merged.get("num_inference_timesteps") or 16)))
    merged["hz"] = max(10, min(60, int(merged.get("hz") or 30)))
    merged["inputs_habilitados"] = bool(merged.get("inputs_habilitados", False))
    merged["un_solo_modelo"] = merged.get("un_solo_modelo") is not False
    return merged


def guardar_config(data_root: Path, patch: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        cfg_path, *_ = _paths(data_root)
        actual = leer_config(data_root)
        for key in (
            "motor_elegido", "algoritmo", "entorno", "juego", "ventana",
            "timesteps", "iteraciones", "num_inference_timesteps", "hz",
            "checkpoint", "inputs_habilitados", "un_solo_modelo",
        ):
            if key in patch and patch[key] is not None:
                actual[key] = patch[key]
        if actual.get("motor_elegido") not in MOTORES_VALIDOS:
            raise ValueError("Motor inválido; elige entre lenguaje, clasico, nitrogen, sb3 o rllib.")
        actual["un_solo_modelo"] = actual.get("un_solo_modelo") is not False
        actual["algoritmo"] = str(actual.get("algoritmo") or "PPO").upper()
        if actual["algoritmo"] not in {"PPO", "DQN"}:
            raise ValueError("Algoritmo inválido; usa PPO o DQN.")
        actual["timesteps"] = max(500, min(2_000_000, int(actual.get("timesteps") or 4000)))
        actual["iteraciones"] = max(1, min(2000, int(actual.get("iteraciones") or 3)))
        actual["num_inference_timesteps"] = max(4, min(32, int(actual.get("num_inference_timesteps") or 16)))
        actual["hz"] = max(10, min(60, int(actual.get("hz") or 30)))
        actual["inputs_habilitados"] = bool(actual.get("inputs_habilitados", False))
        actual["juego"] = str(actual.get("juego") or "").strip()[:120]
        actual["ventana"] = str(actual.get("ventana") or "").strip()[:120]
        actual["entorno"] = str(actual.get("entorno") or "CartPole-v1").strip()[:120] or "CartPole-v1"
        actual["checkpoint"] = str(actual.get("checkpoint") or "").strip()[:500]
        _escribir_json(cfg_path, actual)
        return actual


def _worker_activo(data_root: Path) -> tuple[bool, dict[str, Any]]:
    _, est_path, _, _, _ = _paths(data_root)
    est = _leer_json(est_path)
    if not est:
        return False, {}
    pid = int(est.get("pid") or 0)
    vivo_proc = _pid_vivo(pid) if pid else False
    en_ejecucion = vivo_proc or (_PROC is not None and _PROC.poll() is None)
    fresco = (time.time() - float(est.get("hora") or 0)) < (180 if en_ejecucion else 25)
    activo = bool(est.get("activo")) and en_ejecucion and fresco
    if est.get("activo") and not activo and not vivo_proc and (_PROC is None or _PROC.poll() is not None):
        # Evita TOCTOU: el worker pudo haber publicado "completado"/"error" justo antes de morir.
        est_actual = _leer_json(est_path)
        if est_actual and est_actual.get("session_id") == est.get("session_id") and not est_actual.get("activo"):
            return False, est_actual
        est["activo"] = False
        if est.get("estado") in {"iniciando", "activo", "pausa_foco"}:
            est["estado"] = "detenido"
            est["ultimo_mensaje"] = est.get("ultimo_mensaje") or "Worker terminado."
        _escribir_json(est_path, est)
    return activo, est


def _clasico_activo() -> tuple[bool, str]:
    snap = game_api.snapshot()
    if snap.get("enabled"):
        return True, "game_300hz"
    est = _leer_json(JUGAR_EST_CLASICO)
    vivo = bool(est.get("activo")) and (time.time() - float(est.get("hora") or 0) < 25)
    pid = int(est.get("pid") or 0)
    if vivo and (not pid or _pid_vivo(pid)):
        return True, "jugador_clasico"
    return False, ""


def motor_activo_ahora(data_root: Path) -> dict[str, Any]:
    """Informa qué única IA está ejecutándose ahora mismo en la PC."""
    with _LOCK:
        w_activo, w_est = _worker_activo(data_root)
        if w_activo:
            return {
                "activo": True,
                "motor": w_est.get("motor") or "",
                "origen": "worker",
                "estado": w_est.get("estado") or "activo",
                "telemetry": w_est,
            }
        c_activo, c_origen = _clasico_activo()
        if c_activo:
            return {
                "activo": True,
                "motor": "clasico",
                "origen": c_origen,
                "estado": "activo",
                "telemetry": game_api.snapshot() if c_origen == "game_300hz" else _leer_json(JUGAR_EST_CLASICO),
            }
        return {
            "activo": False,
            "motor": "",
            "origen": "",
            "estado": "inactivo",
            "telemetry": w_est,
        }


def detener_workers_ia(data_root: Path, esperar: bool = True, motivo: str = "Detenido por cambio exclusivo de IA.") -> bool:
    """Detiene únicamente cualquier worker GPU de juegos IA (NitroGen / SB3 / RLlib)."""
    global _PROC
    with _LOCK:
        _, est_path, ctl_path, _, _ = _paths(data_root)
        est = _leer_json(est_path)
        pid = int(est.get("pid") or 0)
        estaba_corriendo = bool(est.get("activo")) or (pid and _pid_vivo(pid)) or (_PROC is not None and _PROC.poll() is None)
        _escribir_json(ctl_path, {"detener": True, "session_id": str(est.get("session_id") or ""), "motivo": motivo, "hora": time.time()})

        if esperar:
            limite = time.monotonic() + 6.0
            while time.monotonic() < limite:
                proc_vivo = _PROC is not None and _PROC.poll() is None
                pid_alive = _pid_vivo(pid)
                if not proc_vivo and not pid_alive:
                    break
                time.sleep(0.12)
            if pid and _pid_vivo(pid):
                _terminar_pid(pid)
            if _PROC is not None and _PROC.poll() is None:
                try:
                    _PROC.kill()
                except Exception:
                    pass
                _PROC = None
        if est.get("activo"):
            est["activo"] = False
            est["estado"] = "detenido"
            est["ultimo_mensaje"] = motivo
            est["hora"] = time.time()
            _escribir_json(est_path, est)
        return bool(estaba_corriendo)


def _soltar_mando_udp() -> None:
    try:
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.25)
            s.sendto(b'["reset"]', ("127.0.0.1", 47872))
            s.sendto(b'["update"]', ("127.0.0.1", 47872))
    except OSError:
        pass


def detener_todo(data_root: Path, esperar: bool = True, motivo: str = "Sesión de videojuegos detenida.") -> dict[str, Any]:
    """Detiene absolutamente toda IA de juegos (Matick Clásico, NitroGen, SB3 y RLlib)."""
    with _LOCK:
        detenidos: list[str] = []
        if game_api.snapshot().get("enabled"):
            game_api.stop()
            detenidos.append("clasico_300hz")

        est_c = _leer_json(JUGAR_EST_CLASICO)
        if est_c.get("activo") and (time.time() - float(est_c.get("hora") or 0) < 25):
            ctl = _leer_json(JUGAR_CTL_CLASICO)
            ctl["detener"] = True
            _escribir_json(JUGAR_CTL_CLASICO, ctl)
            detenidos.append("clasico_jugador")
            if esperar:
                limite = time.monotonic() + 5.0
                while time.monotonic() < limite:
                    now_c = _leer_json(JUGAR_EST_CLASICO)
                    if not now_c.get("activo"):
                        break
                    time.sleep(0.15)

        if detener_workers_ia(data_root, esperar=esperar, motivo=motivo):
            detenidos.append("worker_ia")
        _soltar_mando_udp()

        return {"detenido": True, "detenidos": detenidos}


def seleccionar_motor(data_root: Path, motor: str, config_extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Elige la IA de la sesión (solo 1 a la vez). Si había otra corriendo, la detiene antes."""
    motor_norm = str(motor or "").lower().strip()
    if motor_norm not in MOTORES_VALIDOS:
        raise ValueError("Elige un motor válido: lenguaje, clasico, nitrogen, sb3 o rllib.")
    with _LOCK:
        antes = motor_activo_ahora(data_root)
        detenido_previo = ""
        if antes["activo"] and antes["motor"] != motor_norm:
            detener_todo(data_root, esperar=True, motivo=f"Cambio exclusivo de IA a {motor_norm}.")
            detenido_previo = str(antes["motor"])
        patch = dict(config_extra or {})
        patch["motor_elegido"] = motor_norm
        cfg = guardar_config(data_root, patch)
        return {
            "ok": True,
            "motor_elegido": cfg["motor_elegido"],
            "detenido_previo": detenido_previo,
            "config": cfg,
            "estado": estado(data_root),
        }


def validar_objetivo_seguro(juego: str, ventana: str, modo: str, entorno: str) -> None:
    if modo == "probar" or (modo == "entrenar" and entorno != "ventana_juego"):
        return
    texto = f"{juego} {ventana}".lower()
    for blocked in EN_LINEA + MMO_Y_LINEA + ANTICHEAT:
        if blocked in texto:
            raise PermissionError(
                f"«{juego or ventana}» es un juego en línea / MMO o usa anti-cheat ({blocked}). "
                "Por seguridad de tu cuenta está bloqueado."
            )
    if juego or ventana:
        # También valida si hay un anti-cheat ejecutándose actualmente
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi")
        pids = (wintypes.DWORD * 4096)()
        needed = wintypes.DWORD()
        if psapi.EnumProcesses(ctypes.byref(pids), ctypes.sizeof(pids), ctypes.byref(needed)):
            count = min(len(pids), needed.value // ctypes.sizeof(wintypes.DWORD))
            for pid in pids[:count]:
                if not pid:
                    continue
                handle = kernel32.OpenProcess(0x1000, False, pid)
                if not handle:
                    continue
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    sz = wintypes.DWORD(1024)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(sz)):
                        lower = buf.value.lower()
                        for marker in ANTICHEAT:
                            if marker in lower:
                                raise PermissionError(f"Proceso anti-cheat activo detectado ({Path(buf.value).name}).")
                finally:
                    kernel32.CloseHandle(handle)


def iniciar_sesion(
    data_root: Path,
    motor: str | None = None,
    modo: str = "probar",
    opciones: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inicia exactamente 1 IA de videojuegos tras detener cualquier sesión previa."""
    global _PROC
    opts = dict(opciones or {})
    modo_norm = str(modo or "probar").lower().strip()
    if modo_norm not in MODOS_VALIDOS:
        raise ValueError("Modo inválido; usa jugar, entrenar o probar.")

    with _LOCK:
        cfg_actual = leer_config(data_root)
        motor_norm = str(motor or cfg_actual.get("motor_elegido") or "clasico").lower().strip()
        if motor_norm not in MOTORES_VALIDOS:
            raise ValueError("Elige un motor válido: lenguaje, clasico, nitrogen, sb3 o rllib.")

        entorno = str(opts.get("entorno") if opts.get("entorno") is not None else cfg_actual.get("entorno") or "CartPole-v1")
        juego = str(opts.get("juego") if opts.get("juego") is not None else cfg_actual.get("juego") or "")
        ventana = str(opts.get("ventana") if opts.get("ventana") is not None else cfg_actual.get("ventana") or "")
        validar_objetivo_seguro(juego, ventana, modo_norm, entorno)
        if juego and modo_norm == "jugar":
            # Universal Steam: si el juego esta instalado, deja listo su
            # perfil de controles antes de arrancar (nunca bloquea el inicio).
            preparar_perfil_steam(juego)

        # Guarda la elección y parámetros solo después de pasar validación anti-cheat / seguridad
        opts["motor_elegido"] = motor_norm
        cfg = guardar_config(data_root, opts)

        if motor_norm == "lenguaje":
            # Tu modelo de lenguaje juega con sus herramientas: no hay worker ni otro modelo que cargar.
            detener_todo(data_root, esperar=True, motivo="Modo Matick IA (lenguaje + herramientas).")
            return {"ok": True, "motor": "lenguaje", "modo": modo_norm,
                    "mensaje": "Listo: solo queda tu modelo de lenguaje. Pídele a Matick (Trabajo, Discord o WhatsApp): «juega "
                               + (juego or ventana or "<tu juego>") + "».",
                    "estado": estado(data_root)}

        if motor_norm == "nitrogen" and not NITROGEN_CKPT.is_file():
            raise FileNotFoundError(f"Falta el checkpoint oficial de NitroGen en {NITROGEN_CKPT}.")
        if not PYTHON_GPU.is_file():
            raise FileNotFoundError(f"No se encontró el runtime GPU en {PYTHON_GPU}.")

        entorno = str(cfg.get("entorno") or "CartPole-v1")
        juego = str(cfg.get("juego") or "")
        ventana = str(cfg.get("ventana") or "")

        # Exclusividad estricta: solo 1 a la vez
        detener_todo(data_root, esperar=True, motivo=f"Iniciando {motor_norm} ({modo_norm}) de forma exclusiva.")

        if motor_norm == "clasico":
            if modo_norm == "probar":
                snap, code = game_api.start("benchmark_dry_run", inputs_habilitados=False, juego=juego or "Benchmark")
            else:
                snap, code = game_api.start(
                    str(opts.get("modo_clasico") or "exploracion"),
                    inputs_habilitados=bool(cfg.get("inputs_habilitados", False)),
                    juego=juego or ventana or "Juego local",
                    duracion_s=opts.get("duracion_s"),
                )
            return {"ok": code in {200, 202}, "motor": "clasico", "status_code": code, "resultado": snap, "estado": estado(data_root)}

        _, est_path, ctl_path, job_path, log_path = _paths(data_root)
        session_id = uuid.uuid4().hex[:12]
        partida_norm = "nueva" if str(opts.get("partida") or "").lower().startswith("nuev") else "continuar"
        if partida_norm == "nueva" and juego and modo_norm == "jugar":
            try:
                from . import estratega_juego
                estratega_juego.respaldar_saves_juego(juego)
            except Exception:
                pass
        job = {
            "session_id": session_id,
            "motor": motor_norm,
            "modo": modo_norm,
            "partida": partida_norm,
            "meta": str(opts.get("meta") or "")[:300],
            # Con «un solo modelo» el worker NO levanta su propio llama-server de visión (estratega VLM).
            "usar_vlm": bool(opts.get("usar_vlm", True)) and not cfg.get("un_solo_modelo", True),
            "algoritmo": cfg["algoritmo"],
            "entorno": entorno,
            "juego": juego,
            "ventana": ventana,
            "timesteps": cfg["timesteps"],
            "iteraciones": cfg["iteraciones"],
            "num_inference_timesteps": cfg["num_inference_timesteps"],
            "hz": cfg["hz"],
            "checkpoint": cfg["checkpoint"],
            "exes": [str(x) for x in (opts.get("exes") or []) if str(x).strip()],
            "entrada": str(opts.get("entrada") or cfg.get("entrada") or "auto"),
            "inputs_habilitados": bool(cfg["inputs_habilitados"]) if modo_norm != "probar" else False,
            "duracion_s": float(opts.get("duracion_s") or (2700 if modo_norm == "jugar" else 180)),
            "pasos_eval": int(opts.get("pasos_eval") or 200),
            "estado_file": str(est_path),
            "control_file": str(ctl_path),
        }
        _escribir_json(ctl_path, {"detener": False, "session_id": session_id, "hora": time.time()})
        _escribir_json(job_path, job)
        estado_inicial = {
            "session_id": session_id,
            "pid": 0,
            "activo": True,
            "estado": "iniciando",
            "motor": motor_norm,
            "modo": modo_norm,
            "algoritmo": cfg["algoritmo"],
            "juego": juego,
            "entorno": entorno,
            "pasos": 0,
            "fps_reales": 0.0,
            "latencia_ms": 0.0,
            "vram_mib": 0.0,
            "inputs_habilitados": bool(job["inputs_habilitados"]),
            "ultimo_mensaje": f"Lanzando {motor_norm} en RTX 5060…",
            "error": "",
            "hora": time.time(),
        }
        _escribir_json(est_path, estado_inicial)

        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
        # Sin CREATE_NO_WINDOW combinado con DETACHED_PROCESS: usamos CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        # más registro inmediato de PID para evitar condiciones de carrera mientras carga PyTorch.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        try:
            _PROC = subprocess.Popen(
                [str(PYTHON_GPU), "-X", "utf8", str(WORKER_SCRIPT), "--config-file", str(job_path)],
                cwd=str(RAIZ),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                env=child_env,
                creationflags=flags,
            )
            est_actual = _leer_json(est_path)
            if not est_actual or est_actual.get("session_id") != session_id or (int(est_actual.get("pid") or 0) == 0 and est_actual.get("estado") == "iniciando"):
                estado_inicial["pid"] = int(_PROC.pid)
                estado_inicial["hora"] = time.time()
                _escribir_json(est_path, estado_inicial)
        finally:
            log_fh.close()

        # Espera breve para confirmar arranque y capturar el PID real del worker hijo (venv stub -> python real)
        for _ in range(18):
            if _PROC.poll() is not None:
                break
            est_live = _leer_json(est_path)
            if int(est_live.get("pid") or 0) not in {0, int(_PROC.pid)} or est_live.get("estado") in {"activo", "completado", "error"}:
                break
            time.sleep(0.15)
        w_activo, w_est = _worker_activo(data_root)
        pid_real = int(w_est.get("pid") or 0) or int(_PROC.pid)
        return {
            "ok": _PROC.poll() in {None, 0},
            "motor": motor_norm,
            "modo": modo_norm,
            "session_id": session_id,
            "pid": pid_real,
            "activo": w_activo or (_PROC.poll() is None),
            "worker": w_est,
            "estado": estado(data_root),
        }


def listar_checkpoints(limit: int = 30) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not RL_RAIZ.exists():
        return items
    for meta_file in RL_RAIZ.rglob("*.meta.json"):
        meta = _leer_json(meta_file)
        if meta.get("motor") in {"sb3", "rllib"} and meta.get("checkpoint"):
            if Path(str(meta["checkpoint"])).exists():
                items.append(meta)
    items.sort(key=lambda x: str(x.get("fecha") or ""), reverse=True)
    return items[:limit]


def listar_ventanas_abiertas() -> list[dict[str, str]]:
    """Lista ventanas visibles no-Matick para elegir objetivo en un clic."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ventanas: list[dict[str, str]] = []
    seen: set[str] = set()

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        titulo = buf.value.strip()
        if not titulo or "matick studio" in titulo.lower() or titulo in {"Program Manager", "Default IME"}:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = ""
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                pbuf = ctypes.create_unicode_buffer(512)
                psz = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, pbuf, ctypes.byref(psz)):
                    exe = Path(pbuf.value).name
            finally:
                kernel32.CloseHandle(handle)
        clave = f"{exe}|{titulo}"
        if clave not in seen:
            seen.add(clave)
            ventanas.append({"titulo": titulo[:90], "exe": exe})
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return ventanas[:25]


def _paquetes_gpu_disponibles() -> dict[str, bool]:
    site_pkg = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Lib" / "site-packages"
    return {
        "nitrogen": NITROGEN_REPO.is_dir() and NITROGEN_CKPT.is_file(),
        "sb3": (site_pkg / "stable_baselines3").is_dir(),
        "rllib": (site_pkg / "ray" / "rllib").is_dir(),
        "vgamepad": (site_pkg / "vgamepad").is_dir(),
        "dxcam": (site_pkg / "dxcam").is_dir(),
    }


_STEAM_CACHE: dict[str, Any] = {"t": 0.0, "datos": {}}


def catalogo_steam(forzar: bool = False) -> dict[str, Any]:
    """Juegos de Steam instalados y si Matick puede jugarlos (offline)."""
    ahora = time.time()
    if not forzar and _STEAM_CACHE["datos"] and (ahora - float(_STEAM_CACHE["t"])) < 30:
        return dict(_STEAM_CACHE["datos"])
    try:
        from . import steam_universal

        datos = steam_universal.catalogo()
    except Exception as exc:  # noqa: BLE001 - el catalogo nunca tumba el estado
        datos = {"total": 0, "jugables": 0, "bloqueados": 0, "juegos": [],
                 "error": f"{type(exc).__name__}: {str(exc)[:180]}"}
    _STEAM_CACHE.update(t=ahora, datos=datos)
    return dict(datos)


def preparar_perfil_steam(juego: str) -> dict[str, Any]:
    """Crea el ajustes.json del juego de Steam si falta (sin pisar los tuyos)."""
    try:
        from . import steam_universal

        return steam_universal.asegurar_perfil(juego, datasets_root=RL_RAIZ)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"}


def estado(data_root: Path) -> dict[str, Any]:
    """Snapshot completo para UI, Game 300 Hz, Trabajo y MCP."""
    cfg = leer_config(data_root)
    activo_info = motor_activo_ahora(data_root)
    pkgs = _paquetes_gpu_disponibles()
    motores: list[dict[str, Any]] = []
    for mid in MOTORES_VALIDOS:
        meta = dict(CATALOGO_MOTORES[mid])
        listo = True if mid in ("clasico", "lenguaje") else bool(pkgs.get(mid))
        meta["instalado"] = listo
        meta["elegido"] = cfg["motor_elegido"] == mid
        meta["activo"] = bool(activo_info["activo"] and activo_info["motor"] == mid)
        meta["requiere_vgamepad"] = mid not in ("clasico", "lenguaje")
        motores.append(meta)

    return {
        "exclusivo": True,
        "regla": "Solo 1 IA de videojuegos activa a la vez por sesión, y solo su modelo cargado mientras juegas.",
        "motor_elegido": cfg["motor_elegido"],
        "motor_activo": activo_info["motor"],
        "activo": activo_info["activo"],
        "estado": activo_info["estado"],
        "origen": activo_info["origen"],
        "config": cfg,
        "motores": motores,
        "disponibilidad": {
            "python_gpu": PYTHON_GPU.is_file(),
            "nitrogen_repo": NITROGEN_REPO.is_dir(),
            "nitrogen_checkpoint": NITROGEN_CKPT.is_file(),
            "nitrogen_mb": round(NITROGEN_CKPT.stat().st_size / (1024 * 1024), 1) if NITROGEN_CKPT.is_file() else 0.0,
            **pkgs,
        },
        "telemetry": activo_info["telemetry"],
        "checkpoints": listar_checkpoints(),
        "ventanas": listar_ventanas_abiertas(),
        "steam": catalogo_steam(),
    }
