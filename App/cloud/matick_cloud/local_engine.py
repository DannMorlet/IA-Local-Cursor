"""Motor local administrado por Matick, basado en un ejecutable llama-server de llama.cpp.

Solo modelos GGUF encontrados bajo una raíz configurada. No descarga pesos,
drivers ni ejecutables; no usa LM Studio, ni acepta rutas arbitrarias desde HTTP.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from . import gpu_ram_tuner, matick_cpp
from .models import ModelError, ModelOffline, LOAD_PARAMS, valid_params
from .gguf_metadata import inspect_gguf
from .provider import OpenAICompatibleProvider, ProviderResponseError, ProviderUnavailable, NoRedirect


class ModelBusyError(ValueError):
    """Se rechaza retirar o reemplazar un modelo que una tarea está usando."""


def proteger_modelo_local(motor):
    """Mantiene el modelo cargado durante el trabajo si el motor administra modelos locales."""
    if isinstance(motor, LocalLlamaEngine):
        return motor.proteger_modelo_durante_tarea()
    return nullcontext()


# Predeterminado desde 2026-11-20: Matick Gemma 4 E2B Mexicano v5 - Tal (Q5_K_M), con respaldo a v4 y v3.
V5_TAL_LOCAL_MODEL_RELATIVE_PATH = Path(
    "Modelos IA/Matick Gemma 4 E2B + Mexicano v5/Matick-Gemma-4-E2B-Mexicano-v5-Tal-Q5_K_M.gguf"
)
V5_TAL_VISION_PROJECTOR_RELATIVE_PATH = Path(
    "Modelos IA/Matick Gemma 4 E2B + Mexicano v5/mmproj-Matick-Gemma-4-E2B-Mexicano-v5-Tal-Vision-BF16.gguf"
)
V4_LOCAL_MODEL_RELATIVE_PATH = Path(
    "Modelos IA/Matick Gemma 4 E2B + Mexicano v4/Matick-Gemma-4-E2B-Mexicano-v4-Q4_K_M.gguf"
)
V4_VISION_PROJECTOR_RELATIVE_PATH = Path(
    "Modelos IA/Matick Gemma 4 E2B + Mexicano v4/mmproj-Matick-Gemma-4-E2B-Mexicano-v4-Vision-BF16.gguf"
)
PREFERRED_LOCAL_MODEL_RELATIVE_PATH = V5_TAL_LOCAL_MODEL_RELATIVE_PATH
PREFERRED_VISION_PROJECTOR_RELATIVE_PATH = V5_TAL_VISION_PROJECTOR_RELATIVE_PATH
V3_LOCAL_MODEL_RELATIVE_PATH = Path(
    "Modelos IA/Matick Gemma 4 E2B + Mexicano v3/Matick-Gemma-4-E2B-Mexicano-v3+EmbeddingGemma-2-Q4_K_M.gguf"
)
V3_VISION_PROJECTOR_RELATIVE_PATH = Path(
    "Modelos IA/Matick Gemma 4 E2B + Mexicano v3/mmproj-Matick-Gemma-4-E2B-Mexicano-v3+EmbeddingGemma-2-Vision-BF16.gguf"
)
EMBEDDING_COMPANION_RELATIVE_PATH = Path(
    "Modelos IA/Embedding Gemma 2/embeddinggemma-2-Q8_0.gguf"
)
EMBEDDING_COMPANION_PROJECTOR_RELATIVE_PATH = Path(
    "Modelos IA/Embedding Gemma 2/mmproj-embeddinggemma-2-Q8_0.gguf"
)
TAL_LOCAL_MODEL_RELATIVE_PATH = Path(
    "Modelos IA/Tal IA/Tal.gguf"
)
TAL_VISION_PROJECTOR_RELATIVE_PATH = Path(
    "Modelos IA/Tal IA/mmproj-Tal-Vision.gguf"
)
TAL_AUDIO_PROJECTOR_RELATIVE_PATH = Path(
    "Modelos IA/Tal IA/mmproj-Tal-Audio.gguf"
)
LOCAL_VISION_PROJECTORS = {
    V5_TAL_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(): V5_TAL_VISION_PROJECTOR_RELATIVE_PATH,
    V4_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(): V4_VISION_PROJECTOR_RELATIVE_PATH,
    V3_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(): V3_VISION_PROJECTOR_RELATIVE_PATH,
    TAL_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(): TAL_VISION_PROJECTOR_RELATIVE_PATH,
    # Conserva compatibilidad si el archivo v2 vuelve a estar en el catálogo.
    "Modelos IA/Matick-Gemma-4-v2-E2B-Q4_K_M.gguf".casefold(): Path(
        "Modelos IA/mmproj-Matick-Gemma-4-v2-E2B-F16.gguf"
    ),
}


def _lmstudio_backends_root() -> Path:
    return (Path.home() / ".lmstudio" / "extensions" / "backends").resolve()


def _es_motor_lmstudio_valido(ruta: Path) -> bool:
    """Comprueba que la ruta pertenezca a un motor llama-server instalado en LM Studio."""
    try:
        resolved = ruta.expanduser().resolve()
        root = _lmstudio_backends_root()
        exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
        if resolved.name != exe_name or not resolved.is_file() or not resolved.is_relative_to(root):
            return False
        manifest_path = resolved.parent / "backend-manifest.json"
        if not manifest_path.is_file():
            return False
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        return (manifest.get("engine") == "llama.cpp"
                and manifest.get("extension_type") == "engine")
    except (OSError, ValueError, TypeError):
        return False


def llama_child_environment(executable, base_environment=None):
    """Hace visibles primero las DLL CUDA/Vulkan incluidas junto al motor y configura caché DRAM/NVMe."""
    environment = dict(os.environ if base_environment is None else base_environment)
    project_root = Path(__file__).resolve().parents[3]
    gpu_ram_tuner.configurar_cache_dram_nvme(project_root, environment)
    if os.name == "nt":
        motor_dir = Path(executable).expanduser().resolve().parent
        version_dir = motor_dir.parent
        # runtime\vcredist: Visual C++ incluido en Matick (Windows recién instalado no lo trae).
        local_dirs = [motor_dir, version_dir / "cuda", Path(__file__).resolve().parents[3] / "runtime" / "vcredist"]
        manifest_path = motor_dir / "backend-manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                vendor_root = (motor_dir.parent / "vendor").resolve()
                for pkg in manifest.get("vendor_lib_package_names") or []:
                    if isinstance(pkg, str) and pkg and "/" not in pkg and "\\" not in pkg and ".." not in pkg:
                        cand = (vendor_root / pkg).resolve()
                        if cand.is_dir() and cand.is_relative_to(vendor_root):
                            local_dirs.append(cand)
            except (OSError, ValueError, TypeError):
                pass
        search_path = [str(path) for path in local_dirs if path.is_dir()]
        inherited_path = environment.get("PATH", "")
        if inherited_path:
            search_path.append(inherited_path)
        environment["PATH"] = os.pathsep.join(search_path)
    return environment


def _cuda_device_available(executable, base_environment=None):
    """Comprueba que el backend activo (CUDA o Vulkan si se eligió explícitamente) ve un dispositivo real."""
    resolved = Path(executable).resolve()
    pattern = r"\bCUDA\d+\s*:\s*\S"
    manifest_path = resolved.parent / "backend-manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            fw = str((manifest.get("gpu") or {}).get("framework", "")).upper()
            if fw == "VULKAN":
                pattern = r"\bVulkan\d+\s*:\s*\S"
            elif manifest.get("gpu") is None:
                return True
        except (OSError, ValueError, TypeError):
            pass
    try:
        result = subprocess.run(
            [str(resolved), "--list-devices"],
            cwd=str(resolved.parent),
            env=llama_child_environment(resolved, base_environment),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=12, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    output = result.stdout.decode("utf-8", errors="replace")
    return result.returncode == 0 and re.search(pattern, output, re.IGNORECASE) is not None


def _safe_llama_args(raw):
    """Acepta una lista acotada de ajustes, sin exponer flags de red/modelo."""
    if not raw:
        return []
    try:
        values = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("Los argumentos extra deben ser una lista JSON válida") from exc
    if not isinstance(values, list) or len(values) > 32 or any(not isinstance(item, str) for item in values):
        raise ValueError("Los argumentos extra requieren una lista de hasta 32 cadenas")
    no_value = {"--swa-full", "--no-repack", "--repack", "--op-offload", "--no-op-offload",
                "--warmup", "--no-warmup", "--cpu-moe", "--no-host"}
    value_options = {"--numa", "--fit-target", "--fit-ctx", "--moe-cache-mib", "--n-cpu-moe",
                     "--n-cpu-ffn", "--pooling", "--mtmd-batch-max-tokens", "--image-min-tokens",
                     "--image-max-tokens", "--mmproj-device", "--checkpoint-min-step", "--cache-reuse",
                     "--keep", "--log-verbosity", "--lora"}  # --lora: adaptador «espacio libre» (GGUF)
    result, seen = [], set()
    index = 0
    while index < len(values):
        flag = values[index]
        if flag in seen:
            raise ValueError("No repitas el argumento extra " + flag)
        seen.add(flag)
        if flag in no_value:
            result.append(flag)
            index += 1
            continue
        if flag not in value_options or index + 1 >= len(values):
            raise ValueError("Argumento extra no permitido o sin valor: " + flag[:80])
        value = values[index + 1]
        if not value or len(value) > 256 or any(ord(char) < 32 for char in value):
            raise ValueError("Valor no válido para " + flag)
        if flag == "--numa" and value not in {"distribute", "isolate", "numactl"}:
            raise ValueError("Tipo NUMA no admitido")
        if flag == "--pooling" and value not in {"none", "mean", "cls", "last", "rank"}:
            raise ValueError("Tipo de pooling no admitido")
        if flag in {"--fit-target"} and not all(part.strip().isdigit() for part in value.split(",")):
            raise ValueError("fit-target requiere memoria por GPU en MiB, separada por comas")
        if flag in {"--fit-ctx", "--moe-cache-mib", "--n-cpu-moe", "--n-cpu-ffn",
                    "--mtmd-batch-max-tokens", "--image-min-tokens", "--image-max-tokens",
                    "--checkpoint-min-step", "--cache-reuse", "--keep", "--log-verbosity"}:
            if not value.isdecimal() or int(value) > 1_000_000:
                raise ValueError("El valor para " + flag + " debe ser un entero acotado")
        if flag == "--lora" and not (value.casefold().endswith(".gguf") and Path(value).is_file()):
            raise ValueError("El adaptador de --lora debe ser un archivo .gguf que exista")
        if flag == "--mmproj-device" and not re.fullmatch(r"[A-Za-z0-9_,.-]{1,128}", value):
            raise ValueError("Nombre de dispositivo visual no válido")
        result.extend((flag, value))
        index += 2
    if len(result) > 64:
        raise ValueError("Demasiados argumentos extra")
    return result


class LocalLlamaEngine:
    """Controla exactamente un proceso hijo llama-server y un modelo a la vez."""

    def __init__(self, home, models_dir=None, executable=None, enabled=True, startup_timeout=90):
        self.home = Path(home).expanduser().resolve()
        self.models_dir = Path(models_dir or self.home).expanduser().resolve()
        name = "llama-server.exe" if os.name == "nt" else "llama-server"
        self.executable = Path(executable or self.home / "engine" / name).expanduser().resolve()
        self.enabled = enabled
        self.startup_timeout = startup_timeout
        self._lock = threading.RLock()
        self._infer_lock = threading.Lock()
        self._protected_tasks = 0
        self._process = None
        self._model = None
        self._port = None
        self._key = None
        self._log_file = None
        self._load_params = {}
        self._active_backend = "cuda-turbo"
        self._models_cache = {}
        self._catalogo_vram_total = 0
        self._catalogo_vram_hasta = 0.0
        self._models_cache_path = self.home / "datos" / "cache" / "gguf-metadata-cache.json"
        self._cargar_cache_modelos_disco()

    @property
    def tarea_protegida_activa(self) -> bool:
        with self._lock:
            return self._protected_tasks > 0

    @contextmanager
    def proteger_modelo_durante_tarea(self):
        """Mantiene cargado el modelo local durante un turno completo de trabajo."""
        with self._lock:
            self._protected_tasks += 1
        try:
            yield
        finally:
            with self._lock:
                self._protected_tasks = max(0, self._protected_tasks - 1)

    def _cargar_cache_modelos_disco(self) -> None:
        try:
            raw = json.loads(self._models_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for mid, val in raw.items():
            if isinstance(mid, str) and isinstance(val, list) and len(val) == 3 and isinstance(val[2], dict):
                try:
                    self._models_cache[mid] = (int(val[0]), int(val[1]), dict(val[2]))
                except (TypeError, ValueError):
                    pass

    def _guardar_cache_modelos_disco(self) -> None:
        try:
            self._models_cache_path.parent.mkdir(parents=True, exist_ok=True)
            data = {mid: [int(v[0]), int(v[1]), dict(v[2])] for mid, v in self._models_cache.items()}
            tmp = self._models_cache_path.with_name(self._models_cache_path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self._models_cache_path)
        except OSError:
            pass

    @classmethod
    def from_env(cls):
        # Toda la aplicación, el motor y los modelos se resuelven desde la raíz
        # de Matick; no se aceptan rutas heredadas del entorno de otros programas.
        project_root = Path(__file__).resolve().parents[3].resolve()
        home = project_root
        engine_name = "llama-server.exe" if os.name == "nt" else "llama-server"
        candidates = [project_root / "engine" / engine_name]
        versions = project_root / "CUDA" / "Matick-Inference" / "versiones"
        if versions.is_dir():
            candidates.extend(
                folder / "motor" / engine_name
                for folder in sorted(
                    (item for item in versions.iterdir() if item.is_dir()),
                    key=lambda item: item.name.casefold(), reverse=True
                )
            )
        # Instalación nueva: si solo existe lo bajado con el botón de Motores, se usa el más nuevo sin pedir «Usar en Matick».
        descargados = project_root / "Motores de Inferencia" / "llama.cpp"
        if descargados.is_dir():
            candidates.extend(
                folder / engine_name
                for folder in sorted((item for item in descargados.iterdir() if item.is_dir()),
                                     key=lambda item: item.name.casefold(), reverse=True)
            )
        # Motor elegido en la página Motores («Aplicar»); se aplica al iniciar o al instante. Si no existe o falla, sigue el orden de siempre.
        try:
            elegido = json.loads((project_root / "datos" / "configuracion" / "motor-llama.json").read_text(encoding="utf-8"))
            ruta_elegida = Path(str(elegido.get("ruta", ""))).resolve()
            if ruta_elegida.is_file() and (
                ruta_elegida.is_relative_to(project_root) or _es_motor_lmstudio_valido(ruta_elegida)
            ):
                candidates.insert(0, ruta_elegida)
        except (OSError, ValueError, TypeError):
            pass
        binary = next((candidate for candidate in candidates if candidate.is_file()), candidates[0])
        mode = os.getenv("MATICK_INFERENCE_BACKEND", "auto").strip().lower()
        if mode not in ("auto", "local", "external"):
            raise ValueError("MATICK_INFERENCE_BACKEND debe ser auto, local o external")
        # Mostrar si el motor local está instalado aunque falte el binario.
        enabled = mode != "external"
        models_dir = project_root / "modelos"
        return cls(home, models_dir, binary, enabled=enabled)

    @property
    def configured(self):
        return self.enabled and self.executable.is_file()

    @property
    def reason(self):
        if not self.executable.is_file():
            return "Falta el motor de IA (llama.cpp). Instálalo en Motores, reinicia Matick y después descarga un modelo aquí mismo."
        if not self.models_dir.is_dir():
            return "Falta la carpeta de modelos GGUF; configura MATICK_LOCAL_MODELS_DIR."
        return ""

    def _files(self):
        if not self.models_dir.is_dir():
            return []
        found = []
        colibri_root = (self.models_dir / "colibri").resolve()
        if colibri_root.is_dir():
            for d in sorted(colibri_root.iterdir(), key=lambda p: str(p).casefold()):
                if len(found) >= 300:
                    break
                if d.is_dir() and matick_cpp.es_contenedor_colibri(d):
                    found.append(d.resolve())
        for candidate in self.models_dir.rglob("*"):
            if len(found) >= 300:
                break
            if candidate.suffix.lower() != ".gguf" or not candidate.is_file():
                continue
            if "mmproj" in candidate.name.casefold():
                continue
            if matick_cpp.es_parte_secundaria_split(candidate):
                continue
            path = candidate.resolve()
            if path.is_relative_to(self.models_dir):
                found.append(path)
        return sorted(found, key=lambda p: str(p).casefold())

    @staticmethod
    def _id(path):
        return "local/" + hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest()[:20]

    def _inventory(self):
        return {self._id(p): p for p in self._files()}

    def _alive(self):
        return self._process is not None and self._process.poll() is None

    def _ready(self):
        if not self._alive() or not self._port or not self._model or not self._key:
            return False
        base = "http://127.0.0.1:%d" % self._port
        opener = build_opener(NoRedirect())
        try:
            # Colibrì responde /health 200 {"status":"ok"} y /v1/models
            if getattr(self, "_active_backend", "cuda-turbo") == "colibri":
                with opener.open(base + "/health", timeout=2) as response:
                    if response.status != 200 or json.load(response).get("status") != "ok":
                        return False
                req = Request(base + "/v1/models", headers={"Authorization": "Bearer " + self._key})
                with opener.open(req, timeout=2) as response:
                    catalog = json.load(response)
                return isinstance(catalog, dict) and bool(catalog.get("data"))
            with opener.open(base + "/health", timeout=2) as response:
                if response.status != 200 or json.load(response).get("status") != "ok":
                    return False
            req = Request(base + "/v1/models", headers={"Authorization": "Bearer " + self._key})
            with opener.open(req, timeout=2) as response:
                catalog = json.load(response)
            return isinstance(catalog, dict) and any(
                isinstance(row, dict) and row.get("id") == self._model
                for row in catalog.get("data", [])
            )
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError):
            return False

    def models(self):
        with self._lock:
            if self._infer_lock.locked() and self._alive() and self._model:
                loaded = self._model
            else:
                loaded = self._model if self._ready() else None
            inv = list(self._inventory().items())
            a_inspeccionar: list[tuple[str, Path, int, int]] = []
            for model_id, path in inv:
                try:
                    stat = path.stat()
                    cached = self._models_cache.get(model_id)
                    if not cached or cached[0] != stat.st_mtime_ns or cached[1] != stat.st_size:
                        a_inspeccionar.append((model_id, path, stat.st_mtime_ns, stat.st_size))
                except OSError:
                    pass
            cache_sucio = False
            if len(a_inspeccionar) >= 2:
                def _leer_meta(item):
                    mid, p, mtime_ns, sz = item
                    try:
                        return mid, mtime_ns, sz, inspect_gguf(p)
                    except (OSError, ValueError, EOFError):
                        return mid, mtime_ns, sz, {}
                with ThreadPoolExecutor(max_workers=min(8, len(a_inspeccionar))) as pool:
                    for mid, mtime_ns, sz, meta in pool.map(_leer_meta, a_inspeccionar):
                        self._models_cache[mid] = (mtime_ns, sz, meta)
                cache_sucio = True
            colibri_info = matick_cpp.localizar_colibri(self.home)
            colibri_disp = bool(colibri_info.get("instalado"))
            # Solo la recomendación del catálogo reutiliza la capacidad física.
            if time.monotonic() >= self._catalogo_vram_hasta:
                self._catalogo_vram_total, _ = gpu_ram_tuner.vram_libre_mib()
                self._catalogo_vram_hasta = time.monotonic() + 60
            vram_tot = self._catalogo_vram_total
            inventory = []
            for model_id, path in inv:
                es_cont = matick_cpp.es_contenedor_colibri(path)
                try:
                    stat = path.stat()
                    cached = self._models_cache.get(model_id)
                    if es_cont:
                        metadata = {"architecture": matick_cpp.arquitectura_de_contenedor(path), "format": "COLIBRI"}
                    else:
                        if not cached or cached[0] != stat.st_mtime_ns or cached[1] != stat.st_size:
                            self._models_cache[model_id] = (stat.st_mtime_ns, stat.st_size, inspect_gguf(path))
                            cache_sucio = True
                        metadata = dict(self._models_cache[model_id][2])
                except (OSError, ValueError, EOFError):
                    metadata = {}
                projector = None if es_cont else self._vision_projector(path)
                relative_path = path.relative_to(self.models_dir).as_posix()
                is_embedding = relative_path.casefold() == EMBEDDING_COMPANION_RELATIVE_PATH.as_posix().casefold()
                is_draft = any(tag in path.name.casefold() for tag in ("mtp", "draft", "dflash", "dspark"))
                try:
                    modificado = time.strftime("%Y-%m-%dT%H:%M", time.localtime(path.stat().st_mtime))
                except OSError:
                    modificado = None
                publicador, repositorio = self._publicador(relative_path)
                es_preferido = relative_path.casefold() in (
                    V5_TAL_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(),
                    V4_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(),
                )
                companion = self._embedding_companion() if es_preferido else None
                size_tot, split_parts = matick_cpp.tamano_total_modelo(path)
                arch_m = str(metadata.get("architecture") or "").strip().lower()
                col_compat = es_cont or (arch_m in matick_cpp.COLIBRI_ARCHS)
                rec_backend, rec_motivo = matick_cpp.elegir_backend_matick(
                    preferencia="auto",
                    arch=arch_m,
                    size_bytes=size_tot,
                    vram_total_mib=vram_tot,
                    tiene_mmproj=projector is not None,
                    es_contenedor=es_cont,
                    colibri_disponible=colibri_disp,
                )
                inventory.append({
                    "key": model_id, "name": path.name if es_cont else path.stem,
                    "type": "embedding" if is_embedding else ("draft" if is_draft else "llm"),
                    "chat_supported": not is_embedding and not is_draft,
                    "format": "COLIBRI" if es_cont else "GGUF",
                    "relative_path": relative_path,
                    "preferred": relative_path.casefold() == PREFERRED_LOCAL_MODEL_RELATIVE_PATH.as_posix().casefold(),
                    "vision": projector is not None,
                    "vision_projector": (
                        projector.relative_to(self.models_dir).as_posix()
                        if projector is not None else None
                    ),
                    "companion": companion,
                    "size_bytes": size_tot,
                    "split_parts": split_parts,
                    "modificado": modificado,
                    "publicador": publicador,
                    "repositorio": repositorio,
                    "borrador": is_draft,
                    "proyector_bytes": projector.stat().st_size if projector is not None else None,
                    "architecture": metadata.get("architecture"),
                    "domain": "Embeddings" if is_embedding else "LLM",
                    "quantization": metadata.get("quantization") or ("INT4-COLIBRI" if es_cont else None),
                    "context_length": metadata.get("context_length"),
                    "embedding_length": metadata.get("embedding_length"),
                    "block_count": metadata.get("block_count"),
                    "attention_heads": metadata.get("attention_heads"),
                    "kv_heads": metadata.get("kv_heads"),
                    "chat_template_available": True if es_cont else metadata.get("chat_template_available", False),
                    "metadata": metadata,
                    "source": "llama.cpp-local",
                    "engine_brand": "Matick.cpp",
                    "colibri_compatible": col_compat,
                    "recommended_backend": rec_backend,
                    "recommended_reason": rec_motivo,
                    "active_backend": (self._active_backend if model_id == loaded else None),
                    "loaded_instances": ([{"id": model_id, "config": dict(self._load_params)}] if model_id == loaded else []),
                })
            if cache_sucio:
                self._guardar_cache_modelos_disco()
            return inventory

    @staticmethod
    def _publicador(relative_path):
        """Quién publica el modelo según su carpeta: «bartowski» en bartowski__Repo; «Matick» en las carpetas propias."""
        partes = relative_path.split("/")
        if partes and partes[0].casefold() in ("agentes", "modelos ia"):
            return "Matick", None
        if len(partes) > 2 and "__" in partes[1]:
            publicador, repo = partes[1].split("__", 1)
            return publicador, repo
        if len(partes) > 1 and "__" in partes[0]:
            publicador, repo = partes[0].split("__", 1)
            return publicador, repo
        return "Local", (partes[1] if len(partes) > 2 else None)

    def parciales(self):
        """Descargas a medias (.part) que se pueden reanudar dentro de modelos/descargas."""
        carpeta = self.models_dir / "descargas"
        if not carpeta.is_dir():
            return 0
        try:
            return sum(1 for p in carpeta.rglob("*.part") if p.is_file())
        except OSError:
            return 0

    def _valid_gguf(self, relative_path):
        try:
            path = (self.models_dir / relative_path).resolve()
            if not path.is_relative_to(self.models_dir) or not path.is_file():
                return None
            with path.open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    return None
            return path
        except (OSError, ValueError):
            return None

    def _embedding_companion(self):
        """Devuelve la pareja de embeddings si ambos GGUF están en el catálogo local."""
        model = self._valid_gguf(EMBEDDING_COMPANION_RELATIVE_PATH)
        projector = self._valid_gguf(EMBEDDING_COMPANION_PROJECTOR_RELATIVE_PATH)
        if model is None:
            return {
                "role": "embedding",
                "available": False,
                "model_path": EMBEDDING_COMPANION_RELATIVE_PATH.as_posix(),
                "projector_path": EMBEDDING_COMPANION_PROJECTOR_RELATIVE_PATH.as_posix(),
            }
        return {
            "role": "embedding",
            "available": True,
            "model_path": model.relative_to(self.models_dir).as_posix(),
            "projector_path": (
                projector.relative_to(self.models_dir).as_posix() if projector else None
            ),
            "projector_available": projector is not None,
        }

    def _vision_projector(self, model_path):
        """Asocia el proyector validado de cada Gemma local compatible."""
        try:
            relative = Path(model_path).resolve().relative_to(self.models_dir).as_posix().casefold()
            projector_relative = LOCAL_VISION_PROJECTORS.get(relative)
            if LOCAL_VISION_PROJECTORS.get(relative) is None:
                # Respaldo: busca coincidencia sin importar subcarpeta intermedia (ej. "Matick Gemma 4 E2B + Mexicano v5/")
                nombre_archivo = Path(model_path).resolve().name.casefold()
                for k_rel, v_proj in LOCAL_VISION_PROJECTORS.items():
                    if Path(k_rel).name.casefold() == nombre_archivo:
                        cand_p = (self.models_dir / v_proj).resolve()
                        if cand_p.is_file():
                            projector_relative = v_proj
                            break
            if projector_relative is None:
                # Descargas o subcarpetas: usa el proyector mmproj que esté en la misma carpeta del modelo.
                hermanos = sorted(c for c in Path(model_path).resolve().parent.glob("*.gguf")
                                  if "mmproj" in c.name.casefold() and "audio" not in c.name.casefold())
                if not hermanos:
                    hermanos = sorted(c for c in Path(model_path).resolve().parent.glob("*.gguf")
                                      if "mmproj" in c.name.casefold())
                if not hermanos:
                    return None
                projector_relative = hermanos[0].resolve().relative_to(self.models_dir).as_posix()
            projector = (self.models_dir / projector_relative).resolve()
            if not projector.is_relative_to(self.models_dir) or not projector.is_file():
                return None
            with projector.open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    return None
            return projector
        except (OSError, ValueError):
            return None

    def load(self, model, params):
        """Carga con afinación de VRAM/RAM y reintentos más seguros; devuelve los parámetros que sí funcionaron."""
        from . import gpu_ram_tuner

        # Versiones anteriores guardaban poll_batch=100, pero llama-server solo acepta 0/1.
        if isinstance(params, dict) and "poll_batch" in params:
            try:
                params = {**params, "poll_batch": 1 if int(params["poll_batch"]) > 0 else 0}
            except (TypeError, ValueError):
                params = {**params, "poll_batch": 1}
        params = valid_params(params, LOAD_PARAMS)
        path = self._inventory().get(model)
        gguf_b, mmproj_b = gpu_ram_tuner.tamano_modelo_y_mmproj(path)
        if path is not None:
            tot_b, _ = matick_cpp.tamano_total_modelo(path)
            if tot_b > gguf_b:
                gguf_b = tot_b
        vram_tot, _ = gpu_ram_tuner.vram_libre_mib()
        afinado = valid_params(
            gpu_ram_tuner.sanear_parametros_carga(params, gguf_b, mmproj_b, vram_total_mib=vram_tot),
            LOAD_PARAMS,
        )
        # Modo global de Matick.cpp en motor-llama.json (si el modelo no especificó matick_backend)
        home_dir = getattr(self, "home", None)
        if not afinado.get("matick_backend") and home_dir:
            try:
                cfg_m = json.loads((Path(home_dir) / "datos" / "configuracion" / "motor-llama.json").read_text(encoding="utf-8"))
                modo_g = str(cfg_m.get("matick_cpp_modo") or "auto").strip().lower()
                if modo_g in ("auto", "colibri", "cuda-turbo"):
                    afinado["matick_backend"] = modo_g
            except (OSError, ValueError, TypeError):
                pass
        # Si es MoE o grande (> VRAM), aplicar perfil Matick.cpp cuando falte ajuste explícito
        # o cuando haya un perfil legado degradado guardado en model_state.
        es_legado = False
        bc_m = 0
        if path is not None and gguf_b > (vram_tot * 1024 * 1024 * 0.96):
            es_cont = matick_cpp.es_contenedor_colibri(path)
            meta_m = {} if es_cont else (self._models_cache.get(model, (0, 0, {}))[2] or {})
            arch_m = matick_cpp.arquitectura_de_contenedor(path) if es_cont else str(meta_m.get("architecture") or "")
            bc_m = int(meta_m.get("block_count") or 0)
            dflash_id = ""
            if not es_cont and path.parent.is_dir() and "dflash" not in path.name.casefold():
                dflash_cand = next((c for c in path.parent.glob("*dflash*.gguf") if c.is_file()), None)
                if dflash_cand is not None:
                    dflash_id = self._id(dflash_cand.resolve())
            es_legado = gpu_ram_tuner.es_perfil_legado_degradado(
                params, size_bytes=gguf_b, vram_total_mib=vram_tot,
                architecture=arch_m, has_dflash=bool(dflash_id),
            )
            if not afinado.get("background_safe") or es_legado:
                avanzado = gpu_ram_tuner.perfil_optimo_matick_cpp(
                    gguf_b, mmproj_b, vram_total_mib=vram_tot,
                    architecture=arch_m, block_count=bc_m, dflash_model_id=dflash_id,
                )
                if es_legado:
                    afinado.pop("fit_target_mib", None)
                    for k_adv in (
                        "cpu_moe", "moe_cache_mib", "n_cpu_moe", "n_cpu_ffn",
                        "gpu_layers", "fit_gpu_memory", "threads", "cpu_mask",
                        "threads_batch", "cpu_mask_batch", "mmproj_offload", "repack",
                        "load_mode", "mmap", "context_length", "background_safe",
                        "process_priority", "llama_args_override",
                        "speculative_type", "speculative_model", "speculative_tokens",
                        "draft_gpu_layers", "draft_cache_type_k", "draft_cache_type_v",
                    ):
                        if k_adv in avanzado:
                            afinado[k_adv] = avanzado[k_adv]
                else:
                    for k_adv in (
                        "cpu_moe", "moe_cache_mib", "n_cpu_moe", "n_cpu_ffn",
                        "gpu_layers", "fit_gpu_memory", "threads", "cpu_mask",
                        "threads_batch", "cpu_mask_batch", "mmproj_offload", "repack",
                    ):
                        if k_adv in avanzado and k_adv not in params:
                            afinado[k_adv] = avanzado[k_adv]
                    if dflash_id and "speculative_type" not in params and "speculative_type" in avanzado:
                        afinado["speculative_type"] = avanzado["speculative_type"]
                        afinado["speculative_model"] = avanzado["speculative_model"]
                        afinado["speculative_tokens"] = avanzado.get("speculative_tokens", 16)
                        afinado["draft_gpu_layers"] = avanzado.get("draft_gpu_layers", "all")
                        afinado["draft_cache_type_k"] = avanzado.get("draft_cache_type_k", "q8_0")
                        afinado["draft_cache_type_v"] = avanzado.get("draft_cache_type_v", "q8_0")
        if os.environ.get("MATICK_FAST_MODE") == "1":
            if not _cuda_device_available(self.executable):
                raise ModelOffline("Fast requiere una GPU CUDA disponible para el modelo principal; no se usará la CPU.")
            # Fast (2026-11-27): activa Flash Attention + KV cache q8_0 para conservar 16k-32k tokens en RTX 5060
            # sin colapsar a 4096 (donde Trabajo y Matick Code necesitan contexto amplio).
            ctx_pedido = max(4096, int(afinado.get("context_length") or 16384))
            escalones = [ctx_pedido, 24576, 16384, 12288, 8192, 6144, 4096]
            contextos = [c for c in escalones if c <= ctx_pedido]
            if not contextos:
                contextos = [ctx_pedido]
            kv_k = str(afinado.get("cache_type_k") or "q8_0")
            kv_v = str(afinado.get("cache_type_v") or "q8_0")
            if kv_k.lower() in ("", "f16", "auto"):
                kv_k = "q8_0"
            if kv_v.lower() in ("", "f16", "auto"):
                kv_v = "q8_0"
            ultimo = None
            for contexto in dict.fromkeys(contextos):
                for batch in (512, 256):
                    intento = dict(
                        afinado,
                        context_length=contexto,
                        gpu_layers="all",
                        fit_gpu_memory=False,
                        flash_attention=True,
                        cache_type_k=kv_k,
                        cache_type_v=kv_v,
                        offload_kv_cache_to_gpu=True,
                        mmproj_offload=True,
                        eval_batch_size=batch,
                        physical_batch_size=min(batch, 256),
                        speculative_type="none",
                        speculative_model="",
                        draft_gpu_layers=0,
                        llama_args_override="[]",
                    )
                    try:
                        resultado = self._load_once(model, intento)
                        resultado = dict(resultado, params_efectivos=intento, ajustado=intento != params)
                        return resultado
                    except ModelOffline as exc:
                        ultimo = exc
            detalle = ": " + str(ultimo)[:220] if ultimo else ""
            raise ModelOffline(
                "Fast no pudo cargar el modelo con todas sus capas en GPU. Libera VRAM o elige un GGUF más pequeño; "
                "no se usará la CPU" + detalle
            )
        intentos = [dict(afinado)]
        fluido = bool(afinado.get("background_safe"))
        if fluido:
            fit_fluido = max(1536, int(afinado.get("fit_target_mib") or gpu_ram_tuner.FIT_TARGET_MIB_FLUIDO))
            if mmproj_b > 0 and afinado.get("mmproj_offload", True):
                intentos.append(dict(afinado, mmproj_offload=False))
            if afinado.get("n_cpu_ffn") is not None and str(afinado.get("speculative_type", "none")).startswith("draft-") and str(afinado.get("draft_gpu_layers", "")) != "0":
                ffn_n = int(afinado["n_cpu_ffn"])
                techo_ffn = bc_m if bc_m > ffn_n else ffn_n + 4
                for delta in (2, 4):
                    if ffn_n + delta <= techo_ffn:
                        intentos.append(dict(afinado, n_cpu_ffn=ffn_n + delta, mmproj_offload=False, gpu_layers="all", fit_gpu_memory=False, repack=True))
            if afinado.get("speculative_type", "none").startswith("draft-") and str(afinado.get("draft_gpu_layers", "")) != "0":
                intentos.append(dict(afinado, mmproj_offload=False, draft_gpu_layers=0))
            seguro_fluido = dict(afinado, fit_gpu_memory=True, gpu_layers="auto", fit_target_mib=fit_fluido, mmproj_offload=False)
            seguro_fluido.pop("kv_unified_per_slot", None)
            intentos.append(seguro_fluido)
            intentos.append(dict(seguro_fluido, context_length=8192, cache_type_k="q8_0", cache_type_v="q8_0",
                                 eval_batch_size=1024, physical_batch_size=512))
            if str(afinado.get("speculative_type", "none")).startswith("draft-"):
                intentos.append(dict(seguro_fluido, context_length=8192, draft_gpu_layers=0,
                                     eval_batch_size=1024, physical_batch_size=512))
        else:
            if afinado.get("n_cpu_ffn") is not None and str(afinado.get("speculative_type", "none")).startswith("draft-") and str(afinado.get("draft_gpu_layers", "")) != "0":
                ffn_n = int(afinado["n_cpu_ffn"])
                techo_ffn = bc_m if bc_m > ffn_n else ffn_n + 4
                for delta in (2, 4):
                    if ffn_n + delta <= techo_ffn:
                        intentos.append(dict(afinado, n_cpu_ffn=ffn_n + delta, mmproj_offload=False, gpu_layers="all", fit_gpu_memory=False, repack=True))
            if afinado.get("cpu_moe") is True and mmproj_b > 0 and afinado.get("mmproj_offload", True):
                intentos.append(dict(afinado, mmproj_offload=False))
            seguro = dict(afinado, fit_gpu_memory=True, gpu_layers="auto")
            seguro.pop("kv_unified_per_slot", None)
            intentos.append(seguro)
            # Trabajo manda ~10k tokens (instrucciones + herramientas): intentar no bajar de 12k primero.
            ctx = int(afinado.get("context_length", 16384) or 16384)
            while ctx > 16384:
                ctx = max(16384, ctx // 2)
                intentos.append(dict(seguro, context_length=ctx, cache_type_k="q8_0", cache_type_v="q8_0", parallel=1))
            intentos.append(dict(seguro, context_length=max(12288, min(ctx, 16384)), cache_type_k="q8_0", cache_type_v="q8_0",
                                 parallel=1, eval_batch_size=1024, physical_batch_size=512))
            if mmproj_b > 0:
                intentos.append(dict(seguro, context_length=max(12288, min(ctx, 16384)), cache_type_k="q8_0", cache_type_v="q8_0",
                                     parallel=1, eval_batch_size=1024, physical_batch_size=512, mmproj_offload=False))
                intentos.append(dict(seguro, context_length=8192, cache_type_k="q8_0", cache_type_v="q8_0",
                                     parallel=1, eval_batch_size=1024, physical_batch_size=512, mmproj_offload=False))
        vistos, ultimo = [], None
        for intento in intentos:
            if intento in vistos:
                continue
            vistos.append(intento)
            try:
                resultado = self._load_once(model, intento)
                resultado = dict(resultado, params_efectivos=intento, ajustado=intento != params)
                return resultado
            except ModelOffline as exc:
                ultimo = exc
                if "CUDA" in str(exc) and "no detectó" in str(exc):
                    raise
                continue
        raise ultimo or ModelOffline("No se pudo cargar el modelo")

    def _load_once(self, model, params):
        params = valid_params(params, LOAD_PARAMS)
        if os.environ.get("MATICK_FAST_MODE") == "1":
            params.update(
                gpu_layers="all",
                fit_gpu_memory=False,
                offload_kv_cache_to_gpu=True,
                mmproj_offload=True,
                speculative_type="none",
                speculative_model="",
                draft_gpu_layers=0,
                llama_args_override="[]",
            )
        extra_args = _safe_llama_args(params.get("llama_args_override", ""))
        if not self.configured and not matick_cpp.localizar_colibri(self.home).get("instalado"):
            raise ModelOffline(self.reason)
        with self._lock:
            path = self._inventory().get(model)
            if path is None:
                raise ValueError("Selecciona un GGUF o contenedor Colibrì disponible del catálogo local")
            if self._model == model and self._ready() and params == self._load_params:
                return {"status": "loaded", "instance_id": model, "engine": "llama.cpp-local",
                        "engine_display": "Matick.cpp (Colibrì)" if self._active_backend == "colibri" else "Matick.cpp (CUDA/NVMe-Turbo)"}
            self._stop()
            es_cont = matick_cpp.es_contenedor_colibri(path)
            meta_m = {} if es_cont else (self._models_cache.get(model, (0, 0, {}))[2] or inspect_gguf(path))
            arch_m = matick_cpp.arquitectura_de_contenedor(path) if es_cont else str(meta_m.get("architecture") or "")
            size_tot, _ = matick_cpp.tamano_total_modelo(path)
            projector = None if es_cont else self._vision_projector(path)
            colibri_info = matick_cpp.localizar_colibri(self.home)
            vram_tot, _ = gpu_ram_tuner.vram_libre_mib()
            backend_elegido, motivo_backend = matick_cpp.elegir_backend_matick(
                preferencia=str(params.get("matick_backend") or "auto"),
                arch=arch_m,
                size_bytes=size_tot,
                vram_total_mib=vram_tot,
                tiene_mmproj=projector is not None,
                es_contenedor=es_cont,
                colibri_disponible=bool(colibri_info.get("instalado")),
            )
            if backend_elegido == "colibri" and os.environ.get("MATICK_FAST_MODE") != "1":
                try:
                    return self._load_colibri(model, path, params, arch_m, size_tot, motivo_backend)
                except ModelOffline:
                    if es_cont or str(params.get("matick_backend") or "") == "colibri" or size_tot > 48 * (1024 ** 3):
                        raise
            if not self.configured:
                raise ModelOffline(self.reason)
            gpu_layers = params.get("gpu_layers", os.getenv("MATICK_GPU_LAYERS", "auto").strip().lower())
            if isinstance(gpu_layers, int):
                gpu_layers = str(gpu_layers)
            gpu_requested = (gpu_layers in ("auto", "all") or
                             (gpu_layers.isdecimal() and int(gpu_layers) > 0))
            if gpu_requested and not _cuda_device_available(self.executable):
                raise ModelOffline(
                    "El motor de Matick no detectó una GPU CUDA. Se canceló la carga para no "
                    "ejecutar en CPU; revisa CUDA/Matick-Inference/ y el controlador NVIDIA."
                )
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            key = secrets.token_urlsafe(28)
            if gpu_layers != "auto" and gpu_layers != "all" and (not gpu_layers.isdecimal() or int(gpu_layers) > 999):
                raise ValueError("gpu_layers debe ser auto, all o un entero entre 0 y 999")
            command = [
                str(self.executable), "--host", "127.0.0.1", "--port", str(port),
                "--model", str(path), "--alias", model, "--api-key", key,
                "--ctx-size", str(params.get("context_length", 16384)),
                "--batch-size", str(params.get("eval_batch_size", 2048)),
                "--ubatch-size", str(params.get("physical_batch_size", 512)),
                "--gpu-layers", gpu_layers,
                "--fit", "on" if params.get("fit_gpu_memory", True) else "off", "--no-webui",
                "--parallel", str(params.get("parallel", 1)),
                # Por defecto todos los núcleos que Matick tiene permitidos (Configuración → Rendimiento).
                "--threads", str(params.get("threads", 0) or _hilos_generacion()),
                "--threads-batch", str(params.get("threads_batch", 0) or params.get("threads", 0) or _hilos_lote()),
                "--ctx-checkpoints", str(params.get("ctx_checkpoints", 32)),
            ]
            if params.get("fit_gpu_memory", True) and not any(x in (params.get("llama_args_override") or "") for x in ("--fit-target", "-fitt")):
                command += ["--fit-target", str(params.get("fit_target_mib") or 320)]
            if params.get("cpu_mask"):
                command += ["--cpu-mask", str(params["cpu_mask"]).strip()]
            if params.get("cpu_strict") is True:
                command += ["--cpu-strict", "1"]
            if params.get("cpu_mask_batch"):
                command += ["--cpu-mask-batch", str(params["cpu_mask_batch"]).strip()]
            if params.get("cpu_strict_batch") is True:
                command += ["--cpu-strict-batch", "1"]
            if params.get("poll") is not None and "--poll" not in extra_args:
                command += ["--poll", str(int(params["poll"]))]
            if params.get("poll_batch") is not None and "--poll-batch" not in extra_args:
                command += ["--poll-batch", str(int(params["poll_batch"]))]
            if params.get("repack") is True and not any(f in extra_args for f in ("--no-repack", "-nr", "--repack")):
                command.append("--repack")
            baja_prioridad = params.get("process_priority") == "below_normal" or bool(params.get("background_safe"))
            if baja_prioridad and params.get("process_priority") != "normal":
                command += ["--prio", "-1"]
            if params.get("kv_unified_per_slot", 0) > 0:
                command += ["--kv-unified-per-slot", str(params["kv_unified_per_slot"])]
            if params.get("reasoning_budget") is not None:
                command += ["--reasoning-budget", str(params["reasoning_budget"])]
            if params.get("reasoning_budget_message"):
                command += ["--reasoning-budget-message", params["reasoning_budget_message"]]
            reasoning = params.get("reasoning", "auto")
            if reasoning in ("low", "medium", "high"):
                command += ["--reasoning", "on", "--reasoning-effort", reasoning]
            elif reasoning in ("on", "off", "auto"):
                command += ["--reasoning", reasoning]
            for field, flag in (("rope_freq_base", "--rope-freq-base"),
                                ("rope_freq_scale", "--rope-freq-scale")):
                if params.get(field) is not None:
                    command += [flag, str(params[field])]
            if params.get("rope_scaling"):
                command += ["--rope-scaling", params["rope_scaling"]]
            if params.get("flash_attention") is not None:
                command += ["--flash-attn", "on" if params["flash_attention"] else "off"]
            if params.get("offload_kv_cache_to_gpu") is False:
                command.append("--no-kv-offload")
            if params.get("mmproj_offload") is False:
                command.append("--no-mmproj-offload")
            if params.get("cache_type_k"):
                command += ["--cache-type-k", params["cache_type_k"]]
            if params.get("cache_type_v"):
                command += ["--cache-type-v", params["cache_type_v"]]
            mode = params.get("load_mode")
            if not mode:
                mmap = params.get("mmap", True)
                keep = params.get("keep_model_in_memory", False)
                mode = "mmap+mlock" if mmap and keep else "mlock" if keep else "mmap" if mmap else "none"
            command += ["--load-mode", mode, "--lazy-mode", params.get("lazy_mode", "auto")]
            command.append("--context-shift" if params.get("context_shift", False) else "--no-context-shift")
            if params.get("prompt_cache", True):
                command.append("--cache-prompt")
                home_root = getattr(self, "home", None) or Path(__file__).resolve().parents[3]
                if "--cache-ram" not in extra_args and "-cram" not in extra_args:
                    command += ["--cache-ram", str(gpu_ram_tuner.cache_ram_llama_mib(es_embedding=False))]
                if "--cache-idle-slots" not in extra_args and "--no-cache-idle-slots" not in extra_args:
                    command.append("--cache-idle-slots")
                if "--slot-save-path" not in extra_args:
                    slots_dir = Path(home_root) / "datos" / "cache" / "llama" / "slots"
                    try:
                        slots_dir.mkdir(parents=True, exist_ok=True)
                        command += ["--slot-save-path", str(slots_dir)]
                    except OSError:
                        pass
                if params.get("context_shift", False) and "--cache-reuse" not in extra_args:
                    command += ["--cache-reuse", "256"]
            else:
                command.append("--no-cache-prompt")
            # «tensor» (experimental) truena con GGML_ASSERT al inferir en una sola GPU: Matick deja de
            # responder. Se usa «layer», el modo estable; «none» y «row» se respetan.
            split = params.get("split_mode") or "layer"
            command += ["--split-mode", "layer" if split == "tensor" else split]
            if params.get("tensor_split"):
                command += ["--tensor-split", params["tensor_split"]]
            if params.get("main_gpu") is not None:
                command += ["--main-gpu", str(params["main_gpu"])]
            spec_type = params.get("speculative_type", "none")
            command += ["--spec-type", spec_type]
            if spec_type == "draft-mtp":
                command += ["--spec-draft-n-max", str(params.get("speculative_tokens", 3))]
            elif spec_type.startswith("draft-"):
                draft_id = params.get("speculative_model", "")
                draft_path = self._inventory().get(draft_id)
                if not draft_path or draft_path == path:
                    raise ValueError("Elige un modelo GGUF local distinto como borrador especulativo")
                command += ["--model-draft", str(draft_path), "--spec-draft-n-max", str(params.get("speculative_tokens", 16 if spec_type == "draft-dflash" else 3))]
                draft_gl = params.get("draft_gpu_layers")
                if draft_gl is not None and draft_gl != "":
                    command += ["--gpu-layers-draft", str(draft_gl)]
                if params.get("draft_cache_type_k"):
                    command += ["--spec-draft-type-k", str(params["draft_cache_type_k"])]
                if params.get("draft_cache_type_v"):
                    command += ["--spec-draft-type-v", str(params["draft_cache_type_v"])]
                if params.get("cpu_mask"):
                    command += ["--spec-draft-cpu-mask", str(params["cpu_mask"]).strip()]
                if params.get("threads", 0) > 0:
                    command += ["--spec-draft-threads", str(params["threads"])]
            elif spec_type == "ngram-simple":
                command += ["--spec-ngram-simple-size-m", str(params.get("speculative_tokens", 48))]
            elif spec_type == "ngram-map-k":
                command += ["--spec-ngram-map-k-size-m", str(params.get("speculative_tokens", 48))]
            elif spec_type == "ngram-map-k4v":
                command += ["--spec-ngram-map-k4v-size-m", str(params.get("speculative_tokens", 48))]
            elif spec_type == "ngram-mod":
                command += ["--spec-ngram-mod-n-max", str(params.get("speculative_tokens", 64))]
            chat_template = params.get("chat_template", "").strip()
            if chat_template:
                command += ["--chat-template", chat_template]
            if "--no-jinja" not in extra_args and "--jinja" not in extra_args:
                command.append("--jinja")
            if "--log-verbosity" not in extra_args and "-lv" not in extra_args:
                try:
                    cfg_motor = json.loads((self.home / "datos" / "configuracion" / "motor-llama.json").read_text(encoding="utf-8"))
                    lvl = int(cfg_motor.get("log_verbosity", 2))
                    if 0 <= lvl <= 5:
                        command += ["--log-verbosity", str(lvl)]
                except (OSError, ValueError, TypeError):
                    pass
            tiene_flag_moe = any(f in extra_args for f in ("--cpu-moe", "-cmoe", "--n-cpu-moe", "-ncmoe"))
            if params.get("cpu_moe") is True and not tiene_flag_moe:
                command.append("--cpu-moe")
            elif params.get("n_cpu_moe") is not None and int(params["n_cpu_moe"]) >= 0 and not tiene_flag_moe:
                command += ["--n-cpu-moe", str(int(params["n_cpu_moe"]))]
            if params.get("moe_cache_mib") and int(params["moe_cache_mib"]) > 0 and "--moe-cache-mib" not in extra_args:
                command += ["--moe-cache-mib", str(int(params["moe_cache_mib"]))]
            if params.get("n_cpu_ffn") is not None and int(params["n_cpu_ffn"]) >= 0 and "--n-cpu-ffn" not in extra_args and "-ncffn" not in extra_args:
                command += ["--n-cpu-ffn", str(int(params["n_cpu_ffn"]))]
            command += extra_args
            projector = self._vision_projector(path)
            if projector is not None:
                command += ["--mmproj", str(projector)]
            # «Espacio libre»: adaptador LoRA junto al modelo; se monta solo y se renueva con solo reemplazar el archivo.
            espacio_libre = Path(path).parent / "espacio-libre.lora"
            if espacio_libre.is_file() and "--lora" not in command:
                command += ["--lora", str(espacio_libre)]
            log_root =Path(self.home) / "datos" / "registros"
            log_root.mkdir(parents=True, exist_ok=True)
            log_path = log_root / "llama-inference.log"
            self._log_file = log_path.open("ab")
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if baja_prioridad and params.get("process_priority") != "normal":
                creationflags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
            gpu_ram_tuner.precalentar_archivo_dram(path, async_bg=True)
            if projector is not None:
                gpu_ram_tuner.precalentar_archivo_dram(projector, async_bg=True)
            try:
                self._process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=self._log_file,
                    stderr=subprocess.STDOUT, cwd=str(self.executable.parent),
                    env=llama_child_environment(self.executable),
                    creationflags=creationflags,
                )
                if os.name == "nt" and params.get("cpu_mask") and not params.get("cpu_mask_batch"):
                    try:
                        import ctypes, ctypes.wintypes as wt
                        mask_val = int(str(params["cpu_mask"]).strip(), 16)
                        handle = getattr(self._process, "_handle", None)
                        if mask_val > 0 and handle:
                            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                            k32.SetProcessAffinityMask.argtypes = [wt.HANDLE, ctypes.c_size_t]
                            k32.SetProcessAffinityMask.restype = wt.BOOL
                            k32.SetProcessAffinityMask(wt.HANDLE(int(handle)), ctypes.c_size_t(mask_val))
                    except (OSError, ValueError, TypeError):
                        pass
            except OSError as exc:
                self._stop(force=True)
                raise ModelOffline("No se pudo iniciar llama-server; verifica el ejecutable y sus DLL") from exc
            self._port, self._model, self._key = port, model, key
            self._load_params = dict(params)
            self._active_backend = "cuda-turbo"
            deadline = time.monotonic() + self.startup_timeout
            while time.monotonic() < deadline:
                if self._ready():
                    self._publicar_motor(projector is not None)
                    return {"status": "loaded", "instance_id": model, "engine": "llama.cpp-local",
                            "engine_display": "Matick.cpp (CUDA/NVMe-Turbo)"}
                if not self._alive():
                    break
                time.sleep(0.08)
            self._stop(force=True)
            raise ModelOffline("Matick.cpp no cargó el GGUF a tiempo. Revisa llama-inference.log y la VRAM disponible")

    def _load_colibri(self, model, path: Path, params: dict, arch: str, size_tot: int, motivo: str):
        """Carga el modelo en el motor Colibrì v2.2.0 (streaming NVMe-MoE 30B–744B + CUDA)."""
        modo_nvme = str(params.get("nvme_layout_mode") or "link")
        try:
            model_dir = matick_cpp.asegurar_import_colibri(self.home, path, modo=modo_nvme)
        except Exception as exc:
            raise ModelOffline(f"Colibrì no pudo preparar el modelo: {str(exc)[:240]}") from exc
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        key = secrets.token_urlsafe(28)
        cmd, env, timeout_s = matick_cpp.construir_comando_y_env_colibri(
            self.home,
            model_dir,
            port=port,
            model_id=model,
            api_key=key,
            arch=arch,
            size_bytes=size_tot,
            params=params,
        )
        log_root = Path(self.home) / "datos" / "registros"
        log_root.mkdir(parents=True, exist_ok=True)
        log_path = log_root / "matick-cpp-colibri.log"
        self._log_file = log_path.open("ab")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        baja_prioridad = params.get("process_priority") == "below_normal" or bool(params.get("background_safe"))
        if baja_prioridad and params.get("process_priority") != "normal":
            creationflags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        try:
            self._process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                cwd=str(Path(cmd[2]).parent),
                env=env,
                creationflags=creationflags,
            )
        except OSError as exc:
            self._stop(force=True)
            raise ModelOffline("No se pudo iniciar Colibrì en Matick.cpp") from exc
        self._port, self._model, self._key = port, model, key
        self._load_params = dict(params)
        self._active_backend = "colibri"
        deadline = time.monotonic() + max(self.startup_timeout, timeout_s)
        while time.monotonic() < deadline:
            if self._ready():
                self._publicar_motor(arch in matick_cpp.COLIBRI_VISION_ARCHS)
                return {
                    "status": "loaded",
                    "instance_id": model,
                    "engine": "llama.cpp-local",
                    "engine_display": "Matick.cpp (Colibrì NVMe-MoE)",
                    "motivo_backend": motivo,
                }
            if not self._alive():
                break
            time.sleep(0.15)
        self._stop(force=True)
        raise ModelOffline("Colibrì no cargó el modelo a tiempo. Revisa datos\\registros\\matick-cpp-colibri.log")

    def chat(self, model, messages, params, previous_response_id=None, stateful=False,
             system_prompt=None, system_context=None, tools=None, tool_choice=None, turn_context=None,
             razonar_es=False):
        if previous_response_id is not None or stateful:
            raise ValueError("El motor local recibe el historial reciente en cada petición; no usa sesiones remotas")
        with self.proteger_modelo_durante_tarea(), self._infer_lock:
            with self._lock:
                if model != self._model or not self._ready():
                    raise ModelOffline("Este modelo no está cargado y verificado en Matick.cpp")
                port, model_id, key = self._port, self._model, self._key
                es_colibri = (self._active_backend == "colibri")
            provider = OpenAICompatibleProvider(
                "http://127.0.0.1:%d" % port, model=model_id, api_key=key)
            try:
                reply = provider.respond(messages, params, timeout=(900 if es_colibri else 600),
                                         llama_cpp=True, colibri_backend=es_colibri,
                                         system_prompt=system_prompt, system_context=system_context,
                                         turn_context=turn_context, tools=tools, tool_choice=tool_choice,
                                         razonar_es=razonar_es)
            except ProviderUnavailable as exc:
                if str(exc).startswith("El mensaje no cabe"):
                    raise ModelError(str(exc)) from exc
                causa = exc.__cause__
                detalle = (" (%s: %s)" % (type(causa).__name__, str(causa)[:160])) if causa else ""
                raise ModelOffline("El proceso de inferencia local no respondió" + detalle) from exc
            except ProviderResponseError as exc:
                raise ModelError("La respuesta de Matick.cpp no es válida: " + str(exc)) from exc
            reply["engine"] = "llama.cpp-local"
            reply["engine_display"] = "Matick.cpp (Colibrì NVMe-MoE)" if es_colibri else "Matick.cpp (CUDA/NVMe-Turbo)"
            reply["model_instance_id"] = model_id
            return reply

    def contar_tokens(self, texto):
        """Tokens reales del modelo cargado (endpoint /tokenize o estimación en Colibrì)."""
        port, key = self._port, self._key
        if not port or not self._model:
            raise ModelOffline("No hay un modelo cargado para contar tokens")
        if self._active_backend == "colibri":
            return max(1, (len(str(texto or "")) + 3) // 4)
        import urllib.request
        pedido = urllib.request.Request(
            "http://127.0.0.1:%d/tokenize" % port, data=json.dumps({"content": str(texto)}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + (key or "")}, method="POST")
        with urllib.request.urlopen(pedido, timeout=30) as respuesta:
            return len(json.loads(respuesta.read().decode("utf-8")).get("tokens") or [])

    def cambiar_ejecutable(self, ruta):
        """Cambia el llama-server que usa Matick sin reiniciar la app: detiene el modelo cargado y el próximo se carga con el nuevo motor."""
        ruta = Path(ruta).expanduser().resolve()
        if not ruta.is_file():
            raise ValueError("No encuentro el ejecutable de ese motor.")
        with self._lock:
            if self._model or self._process is not None:
                self._stop()
            self.executable = ruta
            self._models_cache = {}
        return {"executable": str(ruta)}

    def unload(self, instance):
        with self._lock:
            if not self._model or instance != self._model:
                raise ValueError("La instancia seleccionada ya no está cargada")
            self._stop()
            return {"status": "unloaded", "instance_id": instance}

    @staticmethod
    def _archivo_motor():
        return Path(__file__).resolve().parents[3] / "datos" / "temporales" / "motor-local.json"

    def _publicar_motor(self, vision):
        """Para herramientas internas de Matick (p. ej. el jugador de videojuegos): dónde está el modelo cargado."""
        try:
            ruta = self._archivo_motor()
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(json.dumps({"base": "http://127.0.0.1:%d/v1" % self._port, "key": self._key,
                                        "modelo": self._model, "vision": bool(vision)}), encoding="utf-8")
        except OSError:
            pass

    def _stop(self, *, force=False):
        if self._protected_tasks and self._model and not force:
            raise ModelBusyError(
                "No cambié ni descargué «%s»: está protegido hasta que termine la tarea activa." % self._model
            )
        try:
            self._archivo_motor().unlink()
        except OSError:
            pass
        proc = self._process
        self._process = self._model = self._port = self._key = None
        self._load_params = {}
        self._active_backend = "cuda-turbo"
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        if self._log_file:
            self._log_file.close()
            self._log_file = None

    def close(self):
        with self._lock:
            self._stop(force=True)


def _hilos_lote() -> int:
    """Procesar el prompt escala al óptimo de lote (P-Cores y prefills) dentro del tope permitido."""
    from . import telemetria
    disponibles = max(1, int(telemetria.nucleos_disponibles()))
    totales = max(disponibles, int(telemetria.nucleos_totales()))
    pcores = max(1, int(gpu_ram_tuner.perfil_cpu_hardware().get("pcores") or disponibles))
    if pcores < totales and disponibles >= totales:
        return min(max(pcores, totales - 2), disponibles)
    return disponibles


def _hilos_generacion() -> int:
    """Generar tokens usa P-Cores físicos para evitar E-Cores y respetar el tope configurado."""
    from . import telemetria
    disponibles = max(1, int(telemetria.nucleos_disponibles()))
    totales = max(disponibles, int(telemetria.nucleos_totales()))
    pcores = max(1, int(gpu_ram_tuner.perfil_cpu_hardware().get("pcores") or disponibles))
    if pcores < totales:
        return min(pcores, disponibles)
    return -1 if disponibles >= totales else disponibles
