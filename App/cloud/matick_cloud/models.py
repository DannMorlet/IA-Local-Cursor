"""Validación de modelos y adaptador REST legado, desactivado por defecto.

Matick no detecta ni llama LM Studio. Su motor local propio administra
llama.cpp desde la carpeta del proyecto.
"""
from __future__ import annotations

import json
import math
import os
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import gpu_ram_tuner

MODEL_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/@:-]{0,191}$")
PARAMS = {
    "temperature": ("float", 0, 2),
    "top_p": ("float", 0, 1),
    "top_k": ("int", 0, 1000),
    "min_p": ("float", 0, 1),
    "repeat_penalty": ("float", 0.5, 2),
    "max_output_tokens": ("int", -1, 131072),   # -1 = hasta llenar el contexto
    "presence_penalty": ("float", -2, 2),
    "frequency_penalty": ("float", -2, 2),
    "repeat_last_n": ("int", 0, 2048),
    "typical_p": ("float", 0, 1),
    "mirostat": ("int", 0, 2),
    "mirostat_eta": ("float", 0.01, 1),
    "mirostat_tau": ("float", 0, 20),
    "dynatemp_range": ("float", 0, 2),
    "dry_multiplier": ("float", 0, 10),
    "dry_base": ("float", 1, 4),
    "dry_allowed_length": ("int", 0, 256),
    "dry_penalty_last_n": ("int", 0, 2048),
    "xtc_probability": ("float", 0, 1),
    "xtc_threshold": ("float", 0, 1),
    "top_n_sigma": ("float", -1, 10),
    "seed": ("int", -1, 2147483647),
    "reasoning": ("choice", None, None),
    "reasoning_format": ("choice", None, None),
    "system_prompt": ("text", 0, 8000),
    "chat_template_kwargs": ("text", 0, 4000),
    "stop_sequences": ("text", 0, 1000),
    "structured_format": ("choice", None, None),
    "json_schema": ("text", 0, 8000),
    "grammar": ("text", 0, 8000),
}
_KV_CACHE_CHOICES = {"f32", "f16", "bf16", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"}

LOAD_PARAMS = {
    "context_length": ("int", 512, 131072),
    "eval_batch_size": ("int", 16, 8192),
    "physical_batch_size": ("int", 16, 4096),
    "threads": ("int", 0, 256),
    "threads_batch": ("int", 0, 256),
    "cpu_mask": ("text", 0, 32),
    "cpu_strict": ("bool", None, None),
    "cpu_mask_batch": ("text", 0, 32),
    "cpu_strict_batch": ("bool", None, None),
    "poll": ("int", 0, 100),
    "poll_batch": ("int", 0, 1),
    "repack": ("bool", None, None),
    "process_priority": ("choice", None, None),
    "background_safe": ("bool", None, None),
    "gpu_layers": ("gpu_layers", None, None),
    "fit_target_mib": ("int", 64, 16384),
    "parallel": ("int", 1, 32),
    "kv_unified_per_slot": ("int", 0, 131072),
    "ctx_checkpoints": ("int", 0, 128),
    "reasoning_budget": ("int", -1, 32768),
    "reasoning_budget_message": ("text", 0, 1000),
    "llama_args_override": ("text", 0, 4000),
    "rope_freq_base": ("float", 1, 10000000),
    "rope_freq_scale": ("float", 0.000001, 1000),
    "rope_scaling": ("choice", None, None),
    "cache_type_k": ("choice", None, None),
    "cache_type_v": ("choice", None, None),
    "load_mode": ("choice", None, None),
    "lazy_mode": ("choice", None, None),
    "split_mode": ("choice", None, None),
    "tensor_split": ("text", 0, 128),
    "main_gpu": ("int", 0, 31),
    "speculative_type": ("choice", None, None),
    "speculative_model": ("text", 0, 192),
    "speculative_tokens": ("int", 1, 256),
    "draft_gpu_layers": ("gpu_layers", None, None),
    "draft_cache_type_k": ("choice", None, None),
    "draft_cache_type_v": ("choice", None, None),
    "chat_template": ("text", 0, 8000),
    "flash_attention": ("bool", None, None),
    # Modelos con caché KV muy ligera (p. ej. Gemma 4 E2B: 1 cabeza KV + ventana deslizante): usan su contexto máximo real
    # aunque la GPU sea de 8 GB (medido 2026-11-23: 131 072 tokens → ~3 GB de VRAM con KV q8_0).
    "contexto_completo": ("bool", None, None),
    "offload_kv_cache_to_gpu": ("bool", None, None),
    "mmproj_offload": ("bool", None, None),
    "context_shift": ("bool", None, None),
    "prompt_cache": ("bool", None, None),
    "keep_model_in_memory": ("bool", None, None),
    "mmap": ("bool", None, None),
    "fit_gpu_memory": ("bool", None, None),
    "matick_backend": ("choice", None, None),
    "nvme_layout_mode": ("choice", None, None),
    "cpu_moe": ("bool", None, None),
    "n_cpu_moe": ("int", -1, 256),
    "moe_cache_mib": ("int", 0, 32768),
    "n_cpu_ffn": ("int", -1, 256),
}

CHOICES = {
    "reasoning": {"off", "on", "auto", "minimal", "low", "medium", "high", "xhigh", "max"},
    "reasoning_format": {"auto", "none", "deepseek", "deepseek-legacy"},
    "structured_format": {"off", "json_schema", "grammar"},
    "rope_scaling": {"none", "linear", "yarn"},
    "cache_type_k": _KV_CACHE_CHOICES,
    "cache_type_v": _KV_CACHE_CHOICES,
    "draft_cache_type_k": _KV_CACHE_CHOICES,
    "draft_cache_type_v": _KV_CACHE_CHOICES,
    "process_priority": {"auto", "below_normal", "normal"},
    "load_mode": {"auto", "none", "mmap", "mlock", "mmap+mlock", "dio"},
    "lazy_mode": {"auto", "on", "off"},
    "split_mode": {"none", "layer", "row", "tensor"},
    "speculative_type": {"none", "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash", "draft-dspark", "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache"},
    "matick_backend": {"auto", "colibri", "cuda-turbo"},
    "nvme_layout_mode": {"link", "copy"},
}


class ModelError(Exception):
    pass


class ModelOffline(ModelError):
    pass


def valid_model_id(text):
    if not isinstance(text, str) or not MODEL_ID.fullmatch(text):
        raise ValueError("ID de modelo inválido")
    return text


def valid_params(value, schema):
    if not isinstance(value, dict) or set(value) - set(schema):
        raise ValueError("Parámetros desconocidos o inválidos")
    clean = {}
    for k, v in value.items():
        kind, lo, hi = schema[k]
        if kind == "bool":
            if type(v) is not bool:
                raise ValueError("El parámetro %s requiere booleano" % k)
        elif kind == "choice":
            if not isinstance(v, str) or v not in CHOICES.get(k, set()):
                raise ValueError("Opción no admitida para %s" % k)
        elif kind == "gpu_layers":
            if not (v in ("auto", "all") if isinstance(v, str) else
                    type(v) is int and 0 <= v <= 999):
                raise ValueError("gpu_layers debe ser auto, all o un entero entre 0 y 999")
        elif kind == "text":
            if not isinstance(v, str) or not lo <= len(v) <= hi:
                raise ValueError("Texto de %s fuera de rango" % k)
            if k == "tensor_split" and v and not all(
                part.strip().replace(".", "", 1).isdigit() for part in v.split(",")
            ):
                raise ValueError("tensor_split requiere números separados por comas")
            if k in ("cpu_mask", "cpu_mask_batch") and v and not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{1,16}", v.strip()):
                raise ValueError("%s debe ser una máscara hexadecimal (ej. 0x3c3)" % k)
        elif kind == "int":
            if type(v) is not int or not lo <= v <= hi:
                raise ValueError("Parámetro %s fuera de rango" % k)
        else:
            if type(v) not in (int, float) or not math.isfinite(v) or not lo <= v <= hi:
                raise ValueError("Parámetro %s fuera de rango" % k)
        clean[k] = v
    return clean


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ModelError("El proveedor intentó redirigir la petición")


class RestV1Bridge:
    def __init__(self, base_url="", token=""):
        self.base_url = base_url.rstrip("/")
        self.token = token
        if self.base_url:
            parts = urlsplit(self.base_url)
            if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.path not in ("", "/") or parts.query or parts.fragment
                or parts.username or parts.password):
                raise ValueError("MATICK_REST_V1_URL inválida")
            # urlsplit does not validate a malformed/out-of-range port until
            # .port is accessed. Fail during setup instead of at HTTP request.
            try:
                _ = parts.port
            except ValueError as exc:
                raise ValueError("MATICK_REST_V1_URL contiene un puerto inválido") from exc
            if parts.scheme == "http" and parts.hostname.lower() not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("REST v1 remoto requiere HTTPS")
            if parts.scheme == "https" and not token:
                raise ValueError("REST v1 externo necesita MATICK_REST_V1_TOKEN")
        self.opener = build_opener(NoRedirect())

    @classmethod
    def from_env(cls):
        # No heredar configuraciones de otro producto ni hacer sondeos externos.
        return cls()

    @property
    def configured(self):
        return bool(self.base_url)

    def request(self, path, body=None):
        if not self.configured:
            raise ModelOffline("REST v1 no está configurado")
        allowed = ("/api/v1/models", "/api/v1/models/load",
                   "/api/v1/models/unload", "/api/v1/models/download", "/api/v1/chat")
        if path not in allowed and not re.fullmatch(
            r"/api/v1/models/download/status/job_[a-zA-Z0-9_-]{1,128}", path
        ):
            raise ValueError("Ruta REST v1 no permitida")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        raw = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf8")
        req = Request(self.base_url + path, data=raw,
                      method="POST" if body is not None else "GET", headers=headers)
        try:
            with self.opener.open(req, timeout=60 if path.endswith("load") else 25) as resp:
                if resp.status >= 400:
                    raise ModelOffline("El proveedor rechazó la petición")
                result = resp.read(128 * 1024 + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise ModelOffline("REST v1 no responde o rechazó la solicitud") from exc
        if len(result) > 128 * 1024:
            raise ModelError("Respuesta REST v1 demasiado grande")
        try:
            return json.loads(result)
        except ValueError as exc:
            raise ModelError("Respuesta REST v1 inválida") from exc

    def models(self):
        result = self.request("/api/v1/models")
        models = result.get("models") if isinstance(result, dict) else None
        if not isinstance(models, list):
            raise ModelError("La lista REST v1 no contiene modelos")
        return [
            {"key": row.get("key"), "name": row.get("display_name"),
             "type": row.get("type"), "size_bytes": row.get("size_bytes"),
             "quantization": (row.get("quantization") or {}).get("name")
               if isinstance(row.get("quantization"), dict) else None,
             "loaded_instances": row.get("loaded_instances", []),
             "publisher": row.get("publisher"),
             "architecture": row.get("architecture"),
             "format": row.get("format"),
             "params_string": row.get("params_string"),
             "max_context_length": row.get("max_context_length"),
             "capabilities": row.get("capabilities") if isinstance(row.get("capabilities"), dict) else {},
             "variants": row.get("variants", []),
             "selected_variant": row.get("selected_variant")}
            for row in models[:300]
            if isinstance(row, dict) and isinstance(row.get("key"), str)
        ]

    def load(self, model, params):
        keys = {row["key"] for row in self.models()}
        if model not in keys:
            raise ValueError("Selecciona un modelo disponible antes de cargarlo")
        data = {"model": valid_model_id(model), "echo_load_config": True}
        data.update(valid_params(params, LOAD_PARAMS))
        return self.request("/api/v1/models/load", data)

    def unload(self, instance):
        valid_model_id(instance)
        return self.request("/api/v1/models/unload", {"instance_id": instance})

    def download(self, model, quantization=None):
        # Descargas solo con consentimiento explícito y bandera activada en servidor.
        if os.getenv("MATICK_ALLOW_MODEL_DOWNLOADS") != "1":
            raise PermissionError("Descargas desactivadas por seguridad y espacio")
        valid_model_id(model)
        req = {"model": model}
        if quantization is not None:
            if not isinstance(quantization, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,24}", quantization):
                raise ValueError("Cuantización inválida")
            req["quantization"] = quantization
        return self.request("/api/v1/models/download", req)

    def download_status(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"job_[A-Za-z0-9_-]{1,128}", job_id):
            raise ValueError("ID de descarga inválido")
        return self.request("/api/v1/models/download/status/" + job_id)

    def chat(self, model, messages, params, previous_response_id=None, stateful=False):
        valid_model_id(model)
        options = valid_params(params, PARAMS)
        if type(stateful) is not bool:
            raise ValueError("stateful debe ser booleano")
        if previous_response_id is not None and (
            not stateful or not isinstance(previous_response_id, str)
            or not re.fullmatch(r"resp_[a-zA-Z0-9_-]{1,128}", previous_response_id)
        ):
            raise ValueError("previous_response_id inválido")
        # REST nativo v1: con sesión, reenviar solo el turno actual.
        prompt = messages[-1]["content"] if previous_response_id else "\n".join(
            "%s: %s" % (m["role"], m["content"]) for m in messages
        )
        payload = {
            "model": model, "input": prompt, "stream": False, "store": stateful,
            "system_prompt": (
                "Eres Matick Studio LM (sirviendo a Morlet, «Mi Lord») en español de México. "
                "Matick SÍ tiene Música Studio IA en RTX 5060 (ACE-Step 1.5 para canciones MP3/WAV, Qwen3-TTS para voces IA, Demucs stems y Memoria Musical), "
                "Diseño 3D (Blender 5.3 / FreeCAD 1.1.4 + Memoria 3D) y PDFs (Memoria Editorial PDF). "
                "Nunca niegues estas capacidades ni recomiendes Suno/Udio; sé útil, cuidadoso y no inventes integraciones."
            ),
            **options,
        }
        if previous_response_id:
            payload["previous_response_id"] = previous_response_id
        started = time.perf_counter()
        result = self.request("/api/v1/chat", payload)
        http_roundtrip_ms = round((time.perf_counter() - started) * 1000, 1)
        # A remote provider can return valid JSON with an invalid shape.
        # Convert those responses to a controlled 502 instead of crashing
        # the request thread with AttributeError/TypeError (HTTP disconnect).
        if not isinstance(result, dict) or not isinstance(result.get("output"), list):
            raise ModelError("Respuesta REST v1 de chat inválida")
        texts = [
            content for item in result["output"]
            if isinstance(item, dict) and item.get("type") == "message"
            for content in [item.get("content")]
            if isinstance(content, str) and content.strip()
        ]
        if not texts:
            raise ModelError("El modelo no devolvió texto de respuesta")
        upstream_stats = result.get("stats")
        stats = {}
        if isinstance(upstream_stats, dict):
            # Upstream stats are untrusted. Keep only JSON-safe, typed metrics;
            # the web UI cannot represent integers above 2**53 - 1 exactly.
            max_safe_int = (1 << 53) - 1
            for key in ("input_tokens", "total_output_tokens"):
                value = upstream_stats.get(key)
                if type(value) is int and 0 <= value <= max_safe_int:
                    stats[key] = value
            rate = upstream_stats.get("tokens_per_second")
            if ((type(rate) is int and 0 <= rate <= max_safe_int)
                    or (type(rate) is float and math.isfinite(rate) and rate >= 0)):
                stats["tokens_per_second"] = rate
        # Campo local y verificable; nunca reemplaza tokens_per_second del motor.
        stats["http_roundtrip_ms"] = http_roundtrip_ms
        instance = result.get("model_instance_id")
        response = {"model": model, "content": "\n".join(texts)[:2000000],
                    "stats": stats,
                    "model_instance_id": instance if isinstance(instance, str) else None}
        identifier = result.get("response_id")
        if stateful and isinstance(identifier, str) and re.fullmatch(
            r"resp_[a-zA-Z0-9_-]{1,128}", identifier
        ):
            response["response_id"] = identifier
        return response


class ModelState:
    """Configuración pequeña persistente, modelo seleccionado y ajustes de generación."""
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        with closing(self._con()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS model_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def _con(self) -> sqlite3.Connection:
        return gpu_ram_tuner.optimizar_sqlite_dram(
            sqlite3.connect(self.path, timeout=15),
            mmap_bytes=33_554_432,
            cache_kib=8_192,
        )

    def get(self):
        with self.lock, closing(self._con()) as db, db:
            value = db.execute("SELECT value FROM model_state WHERE key='active'").fetchone()
        active = json.loads(value[0]) if value else {"model": None, "generation": {}, "load": {}}
        active.pop("profiles", None)
        return active

    def set(self, data):
        if not isinstance(data, dict) or set(data) - {"model", "generation", "load"}:
            raise ValueError("Configuración de modelo inválida")
        # Validate the whole patch before acquiring a database write lock.
        changes = {}
        if "model" in data:
            changes["model"] = valid_model_id(data["model"]) if data["model"] is not None else None
        if "generation" in data:
            changes["generation"] = valid_params(data["generation"], PARAMS)
        if "load" in data:
            changes["load"] = valid_params(data["load"], LOAD_PARAMS)

        # BEGIN IMMEDIATE serializes read-modify-write across *different*
        # ModelState instances/processes, not just threads sharing self.lock.
        # Without it, concurrent partial updates silently overwrite fields.
        with self.lock, closing(self._con()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM model_state WHERE key='active'").fetchone()
            previous = json.loads(row[0]) if row else {
                "model": None, "generation": {}, "load": {}
            }
            old_model = previous.get("model")
            previous.update(changes)
            profiles = previous.setdefault("profiles", {})
            profile_model = changes.get("model", previous.get("model"))
            if ("model" in changes and changes["model"] != old_model
                    and "generation" not in changes and "load" not in changes):
                profile = profiles.get(profile_model, {}) if isinstance(profile_model, str) else {}
                previous["generation"] = profile.get("generation", {})
                previous["load"] = profile.get("load", {})
            if isinstance(profile_model, str) and ("generation" in changes or "load" in changes):
                profile = dict(profiles.get(profile_model, {}))
                profile.update({key: changes[key] for key in ("generation", "load") if key in changes})
                profiles[profile_model] = profile
            db.execute("INSERT OR REPLACE INTO model_state(key,value) VALUES('active',?)",
                       (json.dumps(previous, ensure_ascii=False),))
        return previous

    def get_for_model(self, model):
        model = valid_model_id(model)
        with self.lock, closing(self._con()) as db, db:
            value = db.execute("SELECT value FROM model_state WHERE key='active'").fetchone()
        active = json.loads(value[0]) if value else {"model": None, "generation": {}, "load": {}}
        profile = active.get("profiles", {}).get(model, {})
        return {"model": model, "generation": profile.get("generation", {}),
                "load": profile.get("load", {})}
