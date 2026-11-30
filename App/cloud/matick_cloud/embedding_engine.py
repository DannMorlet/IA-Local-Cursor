"""Motor de embeddings local y diferenciado del proceso de chat de Matick.

Soporta tres aceleradores reales seleccionables por el usuario:
  - GPU (NVIDIA RTX 5060 CUDA vía llama-server GGUF Q8_0 + mmproj)
  - NPU (Intel AI Boost vía OpenVINO IR estático, 0 MB VRAM)
  - CPU (Procesador Intel Core Ultra 5 vía llama-server --gpu-layers 0 --no-mmproj-offload, 0 MB VRAM)
"""
from __future__ import annotations

from collections import OrderedDict
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from . import envivo, gpu_ram_tuner
from .local_engine import (EMBEDDING_COMPANION_PROJECTOR_RELATIVE_PATH, EMBEDDING_COMPANION_RELATIVE_PATH,
                           _cuda_device_available, llama_child_environment)

_DISPOSITIVOS_VALIDOS = ("auto", "gpu", "npu", "cpu")
_ALIAS_DISP = {"cuda": "gpu", "intel": "npu", "ai-boost": "npu", "openvino": "npu"}
_ETIQUETAS_MOTOR = {
    "gpu": "llama.cpp GPU CUDA (GGUF Q8_0)",
    "npu": "OpenVINO NPU (Intel AI Boost)",
    "cpu": "llama.cpp CPU (GGUF Q8_0)",
}


class EmbeddingEngineError(RuntimeError):
    """El modelo de embeddings local no pudo iniciar o responder."""


class LocalEmbeddingEngine:
    """Sirve embeddings y conserva el proceso según el tiempo de inactividad configurado."""

    def __init__(self, home: Path, models_dir: Path, executable: Path,
                 enabled: bool = True, startup_timeout: int = 60,
                 idle_timeout: int = 180):
        self.home = home.resolve()
        self.models_dir = models_dir.resolve()
        self.executable = executable.resolve()
        self.model_path = (self.models_dir / EMBEDDING_COMPANION_RELATIVE_PATH).resolve()
        # Visión de Embedding Gemma 2: imágenes y cuadros de video en el MISMO espacio de 768 que el texto.
        self.projector_path = (self.models_dir / EMBEDDING_COMPANION_PROJECTOR_RELATIVE_PATH).resolve()
        self.version = 2
        self._usar_version_mas_nueva()
        self._marker = None
        if not self.model_path.is_relative_to(self.models_dir):
            raise ValueError("La ruta de Embedding Gemma debe permanecer dentro de modelos.")
        self.enabled = enabled
        self.startup_timeout = startup_timeout
        self.idle_timeout = idle_timeout
        self.fast_mode = os.environ.get("MATICK_FAST_MODE") == "1"
        config_name = "embedding-fast.json" if self.fast_mode else "embedding.json"
        self.config_path = self.home / "datos" / "configuracion" / config_name
        self.npu_python = self.home / "NPU drivers" / "venv" / "Scripts" / "python.exe"
        self.npu_worker = Path(__file__).with_name("embedding_npu_worker.py")
        self.npu_model_dir = self.home / "npu" / "modelos" / "embeddinggemma-2-npu-ov"
        self.npu_source_dir = self.models_dir / "decision" / "embeddinggemma-2-ft-typed-decision"
        self._lock = threading.RLock()
        self._process = None
        self._log_file = None
        self._port = None
        self._key = None
        self._llama_device = ""
        self._npu_proc = None
        self._npu_req_id = 0
        self._npu_info: dict[str, object] = {}
        self._active_backend = ""
        self._cargando = False
        self._usando = False
        self._last_error = ""
        self._gen = 0
        self._disp_cache: tuple[float, dict[str, bool]] | None = None
        self._disp_disk_cache_path = self.home / "datos" / "cache" / "embedding-dispositivos.json"
        self._disp_bg = False
        self._last_used = 0.0
        self._ram_vec_cache: OrderedDict[tuple[str, str], list[float]] = OrderedDict()
        self._ram_vec_cache_max = 4096
        self.stats = {"llamadas": 0, "textos": 0, "imagenes": 0, "ultimo": 0.0}   # para el panel «En vivo»
        self._closed = threading.Event()
        self._reaper = threading.Thread(target=self._reap_idle, name="MatickEmbeddingIdle", daemon=True)
        self._reaper.start()

    @classmethod
    def from_root(cls, project_root: Path, executable: Path | None = None):
        root = project_root.resolve()
        name = "llama-server.exe" if os.name == "nt" else "llama-server"
        candidates = [root / "engine" / name]
        versions = root / "CUDA" / "Matick-Inference" / "versiones"
        if versions.is_dir():
            candidates.extend(folder / "motor" / name for folder in sorted(
                (item for item in versions.iterdir() if item.is_dir()),
                key=lambda item: item.name.casefold(), reverse=True))
        binary = Path(executable).resolve() if executable else next(
            (item for item in candidates if item.is_file()), candidates[0])
        return cls(root, root / "modelos", binary)

    def _usar_version_mas_nueva(self) -> None:
        """Si en «modelos/Modelos IA» aparece «Embedding Gemma 3» (o 4…) con su GGUF y su proyector, se usa la más nueva."""
        import re
        try:
            carpetas = [c for c in (self.models_dir / "Modelos IA").iterdir() if c.is_dir()]
        except OSError:
            return
        for carpeta in carpetas:
            m = re.fullmatch(r"embedding gemma (\d+)", carpeta.name.casefold())
            if not m or int(m.group(1)) <= self.version:
                continue
            n = int(m.group(1))
            modelos = sorted(carpeta.glob("embeddinggemma-%d-*.gguf" % n))
            proyectores = sorted(carpeta.glob("mmproj-embeddinggemma-%d-*.gguf" % n))
            if modelos and proyectores:
                self.version, self.model_path, self.projector_path = n, modelos[0].resolve(), proyectores[0].resolve()

    @staticmethod
    def _normalizar_dispositivo(valor: object) -> str:
        disp = str(valor or "auto").strip().lower()
        return _ALIAS_DISP.get(disp, disp)

    def leer_config(self) -> dict[str, str]:
        conf = {"dispositivo": "auto"}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                disp = self._normalizar_dispositivo(raw.get("dispositivo"))
                if disp in _DISPOSITIVOS_VALIDOS:
                    conf["dispositivo"] = disp
        except (OSError, ValueError):
            pass
        return conf

    def _gguf_listo(self) -> bool:
        return self.executable.is_file() and self.model_path.is_file() and self._is_gguf(self.model_path)

    def _npu_listo(self) -> bool:
        if not (self.npu_python.is_file() and self.npu_worker.is_file()):
            return False
        tiene_ov = (self.npu_model_dir / "openvino_model.xml").is_file() and (self.npu_model_dir / "openvino_model.bin").is_file()
        tiene_src = (self.npu_source_dir / "model.safetensors").is_file()
        return tiene_ov or tiene_src

    def _cuda_listo(self) -> bool:
        if not self._gguf_listo():
            return False
        if os.name == "nt":
            system_root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
                   if k in os.environ}
            env["PATH"] = str(system_root / "System32")
        else:
            env = {}
        try:
            return bool(_cuda_device_available(self.executable, llama_child_environment(self.executable, env)))
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _mtime_ns_seguro(path: Path) -> int:
        try:
            return int(path.stat().st_mtime_ns) if path.is_file() else 0
        except OSError:
            return 0

    def _leer_disp_disco(self) -> tuple[float, dict[str, bool]] | None:
        try:
            raw = json.loads(self._disp_disk_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        ts = float(raw.get("ts") or 0.0)
        if time.time() - ts >= 600.0 or bool(raw.get("fast_mode")) != bool(self.fast_mode):
            return None
        if int(raw.get("npu_mtime", -1)) != self._mtime_ns_seguro(self.npu_python):
            return None
        if int(raw.get("exe_mtime", -1)) != self._mtime_ns_seguro(self.executable):
            return None
        res = raw.get("res")
        if not isinstance(res, dict) or not all(k in res for k in ("gpu", "npu", "cpu")):
            return None
        return ts, {"gpu": bool(res["gpu"]), "npu": bool(res["npu"]), "cpu": bool(res["cpu"])}

    def _guardar_disp_disco(self, res: dict[str, bool]) -> None:
        try:
            self._disp_disk_cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._disp_disk_cache_path.with_name(self._disp_disk_cache_path.name + ".tmp")
            payload = {
                "ts": time.time(),
                "fast_mode": bool(self.fast_mode),
                "npu_mtime": self._mtime_ns_seguro(self.npu_python),
                "exe_mtime": self._mtime_ns_seguro(self.executable),
                "res": dict(res),
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._disp_disk_cache_path)
        except OSError:
            pass

    def _sondear_y_guardar_dispositivos(self) -> dict[str, bool]:
        res = {
            "gpu": self._cuda_listo(),
            "npu": self.npu_disponible(),
            "cpu": self._gguf_listo() and not self.fast_mode,
        }
        self._disp_cache = (time.monotonic(), res)
        self._guardar_disp_disco(res)
        return dict(res)

    def dispositivos_disponibles(self, forzar: bool = False) -> dict[str, bool]:
        if not forzar and self._disp_cache and time.monotonic() - self._disp_cache[0] < 30.0:
            return dict(self._disp_cache[1])
        if not forzar:
            disco = self._leer_disp_disco()
            if disco is not None:
                ts_d, res = disco
                self._disp_cache = (time.monotonic(), res)
                if time.time() - ts_d > 120.0 and not self._disp_bg:
                    self._disp_bg = True
                    def _bg() -> None:
                        try:
                            self._sondear_y_guardar_dispositivos()
                        finally:
                            self._disp_bg = False
                    threading.Thread(target=_bg, name="MatickEmbDispRefresh", daemon=True).start()
                return dict(res)
        return self._sondear_y_guardar_dispositivos()

    def npu_disponible(self) -> bool:
        return self._npu_listo()

    def _resolver_dispositivo(self, preferencia: str | None = None) -> str:
        pref = self._normalizar_dispositivo(preferencia if preferencia is not None else self.leer_config()["dispositivo"])
        if self.fast_mode:
            disp = self.dispositivos_disponibles()
            if pref == "cpu":
                pref = "auto"
            if pref in ("gpu", "npu"):
                if disp.get(pref):
                    return pref
                alternativo = "gpu" if pref == "npu" else "npu"
                if disp.get(alternativo):
                    return alternativo
                raise EmbeddingEngineError("Fast requiere GPU CUDA o NPU Intel AI Boost para Embeddings; no se usará la CPU.")
            if disp.get("npu"):
                return "npu"
            if disp.get("gpu"):
                return "gpu"
            raise EmbeddingEngineError("Fast requiere GPU CUDA o NPU Intel AI Boost para Embeddings; no se usará la CPU.")
        if pref in ("gpu", "npu", "cpu"):
            return pref
        env_layers = os.getenv("MATICK_EMBEDDING_GPU_LAYERS", "").strip().lower()
        if env_layers == "0":
            return "cpu"
        disp = self.dispositivos_disponibles()
        if disp.get("gpu"):
            return "gpu"
        if disp.get("npu"):
            return "npu"
        return "cpu"

    def _resolver_dispositivo_visual(self, preferencia: str) -> str:
        if self.fast_mode:
            if self.dispositivos_disponibles().get("gpu"):
                return "gpu"
            raise EmbeddingEngineError("Fast requiere GPU CUDA para embeddings de imágenes; no se usará la CPU.")
        return "cpu" if preferencia in ("npu", "cpu") else "gpu"

    def guardar_config(self, cambios: dict[str, object], precalentar: bool = True) -> dict[str, object]:
        if not isinstance(cambios, dict):
            raise ValueError("La configuración de embeddings debe ser un objeto.")
        conf = self.leer_config()
        if "dispositivo" in cambios:
            disp = self._normalizar_dispositivo(cambios.get("dispositivo"))
            if disp not in _DISPOSITIVOS_VALIDOS:
                raise ValueError("El dispositivo debe ser auto, gpu, npu o cpu.")
            if self.fast_mode and disp == "cpu":
                raise ValueError("Matick Studio LM Fast no permite usar la CPU para Embeddings.")
            disponible = self.npu_disponible() if disp == "npu" else self.dispositivos_disponibles().get(disp, False)
            if disp != "auto" and not disponible:
                nombres = {"gpu": "GPU CUDA (RTX 5060)", "npu": "NPU (Intel AI Boost)", "cpu": "CPU"}
                raise ValueError(f"No está disponible {nombres.get(disp, disp)} para Embedding Gemma 2.")
            conf["dispositivo"] = disp

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(conf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.config_path)

        objetivo = self._resolver_dispositivo(conf["dispositivo"])
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._last_error = ""
            if self._active_backend and self._active_backend != objetivo:
                self._stop()
            elif self._process is not None and self._llama_device and self._llama_device != objetivo:
                self._stop()
        nombres_l = {"npu": "la NPU (Intel AI Boost, 0 MB VRAM)", "gpu": "la GPU (RTX 5060 CUDA)", "cpu": "el procesador (CPU, 0 MB VRAM)"}
        envivo.registrar("aviso", "Embedding Gemma 2 configurado en %s." % nombres_l.get(objetivo, objetivo))
        if precalentar and self.enabled and self.available:
            threading.Thread(target=self._precalentar, args=(gen, objetivo), name="MatickEmbeddingWarm", daemon=True).start()
        return self.estado()

    def _precalentar(self, gen: int, objetivo: str) -> None:
        with self._lock:
            if gen != self._gen or self._closed.is_set():
                return
            self._cargando = True
        try:
            if objetivo == "npu":
                self._start_npu()
            else:
                self._start_llama(objetivo)
            with self._lock:
                if gen == self._gen:
                    self._last_used = time.monotonic()
                    self._last_error = ""
        except Exception as exc:  # noqa: BLE001
            if self.fast_mode and objetivo == "npu" and self.dispositivos_disponibles().get("gpu"):
                try:
                    self._start_llama("gpu")
                    self.idle_timeout = 180
                    with self._lock:
                        if gen == self._gen:
                            self._last_used = time.monotonic()
                            self._last_error = ""
                    envivo.registrar("aviso", "Fast no pudo iniciar Embedding Gemma 2 en NPU; se usará GPU CUDA.")
                    return
                except Exception as gpu_exc:  # noqa: BLE001
                    exc = EmbeddingEngineError("Falló NPU (%s) y también GPU (%s)." % (str(exc)[:120], str(gpu_exc)[:120]))
            with self._lock:
                if gen == self._gen:
                    self._last_error = str(exc)[:260]
        finally:
            with self._lock:
                if gen == self._gen:
                    self._cargando = False

    def estado(self) -> dict[str, object]:
        conf = self.leer_config()
        disps = self.dispositivos_disponibles()
        error_dispositivo = ""
        try:
            objetivo = self._resolver_dispositivo(conf["dispositivo"])
        except EmbeddingEngineError as exc:
            objetivo = ""
            error_dispositivo = str(exc)
        cargado = self.cargado
        activo = (self._active_backend or objetivo) if cargado else objetivo
        if not activo and self.fast_mode:
            activo = "none"
        archivo_rel = str(self.npu_model_dir.relative_to(self.home)) if activo == "npu" else (
            str(self.model_path.relative_to(self.home)) if self.model_path.is_relative_to(self.home) else str(self.model_path)
        )
        return {
            "disponible": self.available,
            "cargado": cargado,
            "cargando": self._cargando,
            "usando": self._usando,
            "error": self._last_error or error_dispositivo,
            "modo_fast": self.fast_mode,
            "dispositivo_config": conf["dispositivo"],
            "dispositivo": activo,
            "backend": activo,
            "motor": _ETIQUETAS_MOTOR.get(
                activo, "Acelerador requerido (GPU/NPU)" if activo == "none" else "llama.cpp (GGUF Q8_0)"),
            "archivo": archivo_rel,
            "vram_libre_modo": activo in ("npu", "cpu"),
            "npu_nombre": str(self._npu_info.get("npu_nombre") or ("Intel(R) AI Boost" if disps.get("npu") else "")),
            "dispositivos_disponibles": disps,
            "config": conf,
        }

    @property
    def cache_key(self) -> str:
        try:
            stat = self.model_path.stat()
            return f"embeddinggemma-{self.version}:{stat.st_size}:{stat.st_mtime_ns}"
        except OSError:
            return f"embeddinggemma-{self.version}:unavailable"

    @property
    def available(self) -> bool:
        return bool(self.enabled and (self._gguf_listo() or self._npu_listo()))

    @staticmethod
    def _is_gguf(path: Path) -> bool:
        try:
            with path.open("rb") as stream:
                return stream.read(4) == b"GGUF"
        except OSError:
            return False

    def _alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _npu_alive(self) -> bool:
        return self._npu_proc is not None and self._npu_proc.poll() is None

    def _ready(self) -> bool:
        if not self._alive() or not self._port:
            return False
        try:
            opener = build_opener()
            with opener.open(f"http://127.0.0.1:{self._port}/health", timeout=2) as response:
                return response.status == 200 and json.load(response).get("status") == "ok"
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError):
            return False

    def _start_npu(self) -> None:
        if self._npu_alive():
            self._active_backend = "npu"
            return
        if not self._npu_listo():
            raise EmbeddingEngineError("No está disponible el modelo OpenVINO de Embedding Gemma 2 para la NPU.")
        self._stop_llama()
        self._stop_npu()
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        gpu_ram_tuner.configurar_cache_dram_nvme(self.home, env)
        gpu_ram_tuner.precalentar_archivo_dram(self.npu_model_dir / "openvino_model.bin", async_bg=True)
        gpu_ram_tuner.precalentar_archivo_dram(self.npu_model_dir / "embed_tokens_fp16.npy", async_bg=True)
        cmd = [str(self.npu_python), "-X", "utf8", "-I", str(self.npu_worker), str(self.npu_model_dir)]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise EmbeddingEngineError("No se pudo iniciar el proceso NPU de Embedding Gemma 2.") from exc
        primera_raw = proc.stdout.readline() if proc.stdout else ""
        try:
            primera = json.loads(primera_raw or "{}")
        except ValueError:
            primera = {}
        if not primera.get("listo"):
            try:
                proc.kill()
            except OSError:
                pass
            raise EmbeddingEngineError("Embedding Gemma 2 (NPU) no inició: " + str(primera.get("error") or "sin detalle"))
        self._npu_proc = proc
        self._npu_info = primera
        self._active_backend = "npu"
        self._last_error = ""

    def _start_llama(self, dispositivo: str = "gpu") -> None:
        if self.fast_mode and dispositivo == "cpu":
            raise EmbeddingEngineError("Matick Studio LM Fast no permite iniciar Embeddings en CPU.")
        if not self._gguf_listo():
            raise EmbeddingEngineError("No está disponible Embedding Gemma 2 GGUF dentro de Matick.")
        if dispositivo not in ("gpu", "cpu"):
            dispositivo = "gpu"
        if self._ready() and self._llama_device == dispositivo:
            self._active_backend = dispositivo
            return
        self._stop_npu()
        self._stop_llama()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        key = secrets.token_urlsafe(30)
        if self.fast_mode:
            gpu_layers = "all"
        elif dispositivo == "cpu":
            gpu_layers = "0"
        else:
            env_gl = os.getenv("MATICK_EMBEDDING_GPU_LAYERS", "all").strip().lower()
            if env_gl not in {"auto", "all"} and (not env_gl.isdecimal() or int(env_gl) > 999):
                raise EmbeddingEngineError("MATICK_EMBEDDING_GPU_LAYERS debe ser all, auto o un entero entre 0 y 999.")
            gpu_layers = "all" if env_gl in ("", "0") else env_gl
        log_root = self.home / "datos" / "registros"
        log_root.mkdir(parents=True, exist_ok=True)
        temp_root = self.home / "datos" / "temporales" / "embeddings"
        cache_root = self.home / "datos" / "cache" / "llama"
        temp_root.mkdir(parents=True, exist_ok=True)
        cache_root.mkdir(parents=True, exist_ok=True)
        log_path = log_root / "llama-embeddings.log"
        try:
            if log_path.is_file() and log_path.stat().st_size > 8 * 1024 * 1024:
                log_path.unlink()
        except OSError:
            pass
        try:
            log_start = log_path.stat().st_size if log_path.is_file() else 0
        except OSError:
            log_start = 0
        self._log_file = log_path.open("ab")
        self._log_start = log_start
        child_env = {k: os.environ[k] for k in
                     ("SYSTEMROOT", "WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
                     if k in os.environ}
        if os.name == "nt":
            system_root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
            child_env["PATH"] = str(system_root / "System32")
        if gpu_layers != "0" and not _cuda_device_available(self.executable, child_env):
            if self.fast_mode:
                raise EmbeddingEngineError("Fast requiere una GPU CUDA disponible para iniciar Embeddings; no se usará la CPU.")
            raise EmbeddingEngineError("Matick no detectó una GPU CUDA en su motor local; puedes cambiar Embedding Gemma 2 a NPU o CPU.")
        t_gen, t_batch = gpu_ram_tuner._hilos_optimos()
        threads_n = str(t_gen) if dispositivo == "cpu" else "6"
        threads_b = str(t_batch) if dispositivo == "cpu" else "6"
        gpu_ram_tuner.precalentar_archivo_dram(self.model_path, async_bg=True)
        if self.vision_disponible:
            gpu_ram_tuner.precalentar_archivo_dram(self.projector_path, async_bg=True)
        command = [
            str(self.executable), "--host", "127.0.0.1", "--port", str(port),
            "--model", str(self.model_path), "--alias", "matick-embeddinggemma-2",
            "--api-key", key, "--ctx-size", "8192", "--batch-size", "1024", "--ubatch-size", "1024",
            "--threads", threads_n, "--threads-batch", threads_b, "--parallel", "1", "--gpu-layers", gpu_layers,
            "--load-mode", "mmap", "--cache-ram", str(gpu_ram_tuner.cache_ram_llama_mib(es_embedding=True)),
            "--flash-attn", "off" if dispositivo == "cpu" else "on",
            "--fit", "off" if self.fast_mode else "on", "--fit-target", "256",
            "--embedding", "--no-webui",
        ]
        if dispositivo == "cpu":
            command += ["--device", "none", "--poll", "100", "--repack"]
        if self.vision_disponible:
            command += ["--mmproj", str(self.projector_path), "--image-max-tokens", "280", "--image-min-tokens", "64"]
            if dispositivo == "cpu":
                command += ["--no-mmproj-offload"]
        child_env.update({"TMP": str(temp_root), "TEMP": str(temp_root), "TMPDIR": str(temp_root),
                          "LLAMA_CACHE": str(cache_root), "HF_HOME": str(cache_root / "huggingface"),
                          "HF_HUB_CACHE": str(cache_root / "huggingface" / "hub"),
                          "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1"})
        child_env = llama_child_environment(self.executable, child_env)
        try:
            self._process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=self._log_file,
                stderr=subprocess.STDOUT, cwd=str(self.executable.parent),
                env=child_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self._stop_llama()
            raise EmbeddingEngineError("No se pudo iniciar el motor local de embeddings.") from exc
        self._port, self._key = port, key
        self._llama_device = dispositivo
        arranque_timeout = 180 if dispositivo == "cpu" else self.startup_timeout
        deadline = time.monotonic() + arranque_timeout
        while time.monotonic() < deadline:
            if self._ready():
                self._active_backend = dispositivo
                self._last_error = ""
                return
            if not self._alive():
                break
            time.sleep(0.25)
        tail = ""
        try:
            with log_path.open("rb") as stream:
                start = int(getattr(self, "_log_start", 0) or 0)
                try:
                    size = log_path.stat().st_size
                except OSError:
                    size = 0
                stream.seek(max(start, size - 8000))
                tail = stream.read().decode("utf-8", errors="replace")[-1200:]
        except OSError:
            pass
        self._stop_llama()
        raise EmbeddingEngineError("llama-server no pudo iniciar Embedding Gemma 2. " + tail)

    def _start(self) -> None:
        objetivo = self._resolver_dispositivo()
        if objetivo == "npu":
            self._start_npu()
        else:
            self._start_llama(objetivo)

    @property
    def vision_disponible(self) -> bool:
        return self.projector_path.is_file() and self._is_gguf(self.projector_path)

    def _media_marker(self) -> str:
        if self._marker:
            return self._marker
        req = Request(f"http://127.0.0.1:{self._port}/props", headers={"Authorization": "Bearer " + str(self._key)})
        with build_opener().open(req, timeout=10) as r:
            props = json.load(r)
        if not (props.get("modalities") or {}).get("vision"):
            raise EmbeddingEngineError("Embedding Gemma 2 se cargó sin visión.")
        self._marker = str(props.get("media_marker") or "<__media__>")
        return self._marker

    def embed_images(self, jpgs_b64: list[str]) -> list[list[float]]:
        """Imágenes (JPEG en base64) → vectores de 768 en el mismo espacio que embed_texts."""
        if not self.vision_disponible:
            raise EmbeddingEngineError("Falta el proyector de visión de Embedding Gemma 2.")
        if not isinstance(jpgs_b64, list) or not jpgs_b64 or len(jpgs_b64) > 16:
            raise ValueError("Se requieren de 1 a 16 imágenes por lote.")
        vectors = []
        with self._lock:
            pref = self._resolver_dispositivo()
            self._last_error = ""
            llama_target = self._resolver_dispositivo_visual(pref)
            self._start_llama(llama_target)
            marker = self._media_marker()
            for b64 in jpgs_b64:
                body = json.dumps({"content": {"prompt_string": marker, "multimodal_data": [b64]}}).encode("utf-8")
                request = Request(f"http://127.0.0.1:{self._port}/embeddings", data=body,
                                  headers={"Authorization": "Bearer " + str(self._key), "Content-Type": "application/json"},
                                  method="POST")
                try:
                    with build_opener().open(request, timeout=60) as response:
                        payload = json.load(response)
                except HTTPError as exc:
                    raise EmbeddingEngineError("Embedding Gemma 2 no pudo ver la imagen: " +
                                               exc.read(300).decode("utf-8", errors="replace")) from exc
                except (URLError, TimeoutError, OSError, ValueError) as exc:
                    self._stop_llama()
                    raise EmbeddingEngineError("El servicio de Embedding Gemma 2 no respondió a la imagen.") from exc
                row = payload[0] if isinstance(payload, list) else payload
                vec = row.get("embedding") if isinstance(row, dict) else None
                if isinstance(vec, list) and vec and isinstance(vec[0], list):
                    vec = vec[-1]
                if not isinstance(vec, list) or len(vec) != 768:
                    raise EmbeddingEngineError("Embedding Gemma 2 devolvió un vector de imagen inválido.")
                vectors.append([float(x) for x in vec])
            self._last_used = time.monotonic()
            self.stats["llamadas"] += 1
            self.stats["imagenes"] += len(vectors)
            self.stats["ultimo"] = time.time()
        return vectors

    def _embed_texts_npu(self, texts: list[str]) -> list[list[float]]:
        self._start_npu()
        proc = self._npu_proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            self._stop_npu()
            raise EmbeddingEngineError("El servicio NPU de Embedding Gemma 2 se cerró.")
        self._npu_req_id += 1
        try:
            proc.stdin.write(json.dumps({"id": self._npu_req_id, "texts": texts}, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            res = json.loads(proc.stdout.readline() or "{}")
        except (OSError, ValueError) as exc:
            self._stop_npu()
            raise EmbeddingEngineError("Error de comunicación con Embedding Gemma 2 en NPU.") from exc
        if not res.get("ok"):
            raise EmbeddingEngineError("Embedding Gemma 2 (NPU) falló: " + str(res.get("error") or "error desconocido"))
        vecs = res.get("embeddings") or []
        if not isinstance(vecs, list) or len(vecs) != len(texts):
            raise EmbeddingEngineError("Embedding Gemma 2 (NPU) devolvió una cantidad inválida de vectores.")
        out: list[list[float]] = []
        for vec in vecs:
            if not isinstance(vec, list) or len(vec) != 768:
                raise EmbeddingEngineError("Embedding Gemma 2 (NPU) debe devolver vectores de 768 dimensiones.")
            values = [float(v) for v in vec]
            if any(not (-1e6 < v < 1e6) for v in values):
                raise EmbeddingEngineError("Embedding Gemma 2 (NPU) devolvió valores inválidos.")
            out.append(values)
        return out

    def embed_texts(self, texts: list[str], max_items: int = 6, max_chars: int = 12000) -> list[list[float]]:
        # El RAG usa los límites por defecto (6 textos largos). El indexador de archivos manda lotes grandes de textos cortos.
        if not isinstance(texts, list) or not texts or len(texts) > max_items or max_items > 128:
            raise ValueError("Se requiere una lista de 1 a %d textos por lote para respetar el contexto local." % min(max_items, 128))
        if any(not isinstance(text, str) or not text.strip() or len(text) > max_chars for text in texts):
            raise ValueError("Cada entrada de embeddings debe ser texto de hasta %d caracteres." % max_chars)
        with self._lock:
            self._usando = True
            try:
                return self._embed_texts_locked(texts)
            finally:
                self._usando = False

    def _cache_vec_get(self, backend: str, text: str) -> list[float] | None:
        cache = getattr(self, "_ram_vec_cache", None)
        if cache is None:
            return None
        key = (backend, text)
        vec = cache.get(key)
        if vec is not None:
            cache.move_to_end(key)
        return vec

    def _cache_vec_put(self, backend: str, text: str, vec: list[float]) -> None:
        cache = getattr(self, "_ram_vec_cache", None)
        if cache is None:
            cache = OrderedDict()
            self._ram_vec_cache = cache
        max_items = int(getattr(self, "_ram_vec_cache_max", 4096) or 4096)
        key = (backend, text)
        cache[key] = vec
        cache.move_to_end(key)
        while len(cache) > max_items:
            cache.popitem(last=False)

    def _embed_texts_locked(self, texts: list[str]) -> list[list[float]]:
        objetivo = self._resolver_dispositivo()
        vectors: list[list[float]] = []
        if objetivo == "npu":
            try:
                faltantes_npu = list(dict.fromkeys(t for t in texts if self._cache_vec_get("npu", t) is None))
                if faltantes_npu:
                    nuevos_npu = self._embed_texts_npu(faltantes_npu)
                    for t_k, v_k in zip(faltantes_npu, nuevos_npu):
                        self._cache_vec_put("npu", t_k, v_k)
                vectors = [list(self._cache_vec_get("npu", t) or []) for t in texts]
                self._last_error = ""
            except EmbeddingEngineError as exc:
                if not self.fast_mode or not self.dispositivos_disponibles().get("gpu"):
                    raise
                objetivo = "gpu"
                self.idle_timeout = 180
                envivo.registrar("aviso", "Fast no pudo generar Embeddings en NPU; se probará GPU CUDA.")
                self._last_error = str(exc)[:260]
        if objetivo == "gpu" or objetivo == "cpu":
            faltantes = list(dict.fromkeys(t for t in texts if self._cache_vec_get(objetivo, t) is None))
            if faltantes:
                self._start_llama(objetivo)
                body = json.dumps({"model": "matick-embeddinggemma-2", "input": faltantes},
                                  ensure_ascii=False).encode("utf-8")
                request = Request(
                    f"http://127.0.0.1:{self._port}/v1/embeddings", data=body,
                    headers={"Authorization": "Bearer " + str(self._key),
                             "Content-Type": "application/json"}, method="POST")
                try:
                    deadline = time.monotonic() + self.startup_timeout
                    while True:
                        try:
                            with build_opener().open(request, timeout=90) as response:
                                payload = json.load(response)
                            break
                        except HTTPError as exc:
                            detail = exc.read(1200).decode("utf-8", errors="replace")
                            if exc.code == 503 and "loading model" in detail.casefold() and time.monotonic() < deadline:
                                time.sleep(0.25)
                                continue
                            raise
                except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                    self._stop_llama()
                    raise EmbeddingEngineError("El servicio local de Embedding Gemma 2 no devolvió embeddings.") from exc
                rows = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(rows, list) or len(rows) != len(faltantes):
                    raise EmbeddingEngineError("La respuesta de embeddings no coincide con las entradas.")
                rows.sort(key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0)
                dimension = None
                for t_k, row in zip(faltantes, rows):
                    vector = row.get("embedding") if isinstance(row, dict) else None
                    if not isinstance(vector, list) or not vector:
                        raise EmbeddingEngineError("Embedding Gemma 2 devolvió un vector vacío.")
                    if dimension is None:
                        dimension = len(vector)
                        if dimension != 768:
                            raise EmbeddingEngineError("Embedding Gemma 2 debe devolver vectores de 768 dimensiones.")
                    if len(vector) != dimension:
                        raise EmbeddingEngineError("Embedding Gemma 2 devolvió dimensiones inconsistentes.")
                    values = [float(value) for value in vector]
                    if any(not (-1e6 < value < 1e6) for value in values):
                        raise EmbeddingEngineError("Embedding Gemma 2 devolvió valores inválidos.")
                    self._cache_vec_put(objetivo, t_k, values)
            vectors = [list(self._cache_vec_get(objetivo, t) or []) for t in texts]
            self._last_error = ""
        self._last_used = time.monotonic()
        self.stats["llamadas"] += 1
        self.stats["textos"] += len(vectors)
        self.stats["ultimo"] = time.time()
        return vectors

    def _reap_idle(self) -> None:
        while not self._closed.wait(15):
            with self._lock:
                if (self.idle_timeout > 0 and self.cargado and self._last_used
                        and time.monotonic() - self._last_used >= self.idle_timeout):
                    self._stop()

    def _stop_llama(self) -> None:
        self._marker = None
        process = self._process
        self._process = self._port = self._key = None
        self._llama_device = ""
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=4)
        if self._log_file:
            self._log_file.close()
            self._log_file = None

    def _stop_npu(self) -> None:
        proc = self._npu_proc
        self._npu_proc = None
        self._npu_info = {}
        if proc is not None:
            try:
                if proc.poll() is None:
                    try:
                        if proc.stdin:
                            proc.stdin.write('{"salir": true}\n')
                            proc.stdin.flush()
                        proc.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired, ValueError):
                        proc.kill()
                        proc.wait(timeout=2)
            finally:
                for s in (proc.stdin, proc.stdout, proc.stderr):
                    if s:
                        try:
                            s.close()
                        except OSError:
                            pass

    def _stop(self) -> None:
        self._stop_llama()
        self._stop_npu()
        self._active_backend = ""

    @property
    def cargado(self) -> bool:
        return self._alive() or self._npu_alive()

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            self._stop()
