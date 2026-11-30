"""Orquestador nativo de Matick.cpp: combina Colibrì v2.2.0 (NVMe-MoE 30B–744B) y CUDA/NVMe-Turbo.

Diseñado para el hardware de Morlet (Windows 11 x64, RTX 5060 8 GB VRAM, 32 GB RAM,
Intel Core Ultra 5 225F, SSD NVMe PCIe 5.0 hasta 14,000 MB/s):
- Modelos MoE grandes (> VRAM, 22 GB–744 GB) de arquitecturas compatibles corren
  mediante Colibrì v2.2.0 con jerarquía GPU (CUDA) -> RAM -> NVMe + caché .coli_usage.
- Modelos compactos/medianos o arquitecturas GGUF/Visión generales corren mediante
  Matick.cpp CUDA/NVMe-Turbo (llama-server optimizado con KV q8_0, DFlash y DirectIO).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from . import gpu_ram_tuner


COLIBRI_ARCHS = frozenset({
    "qwen35moe", "qwen35", "qwen3moe", "qwen3", "qwen4exp",
    "glm-dsa", "glm5-next", "mistral-large4",
    "deepseek4", "deepseek41", "kimi-k3", "mimo2",
    "inkling", "inkling2", "inkling2_loop", "olmoe",
    "muse-spark", "lfm3", "flint",
})

COLIBRI_MOE_ARCHS = frozenset({
    "qwen35moe", "qwen3moe", "qwen4exp",
    "glm-dsa", "glm5-next", "mistral-large4",
    "deepseek4", "deepseek41", "kimi-k3", "mimo2",
    "inkling", "inkling2", "inkling2_loop", "olmoe",
})

# Arquitecturas GGUF que en Colibrì soportan proyector visual mmproj directo.
COLIBRI_VISION_ARCHS = frozenset({"lfm3", "inkling2", "inkling2_loop"})

# Mapeo de arquitectura GGUF -> familia Colibrì y ejecutable esperado (para pasar solo env compatible).
_ARCH_ENGINE_MAP = {
    "qwen35moe": ("qwen36", "qwen36.exe"),
    "qwen35": ("qwen36", "qwen36.exe"),
    "qwen3moe": ("qwen36", "qwen36.exe"),
    "qwen3": ("qwen36", "qwen36.exe"),
    "flint": ("qwen36", "qwen36.exe"),
    "muse-spark": ("qwen36", "qwen36.exe"),
    "lfm3": ("qwen36", "qwen36.exe"),
    "qwen4exp": ("qwen38", "qwen38.exe"),
    "glm-dsa": ("glm", "colibri.exe"),
    "mistral-large4": ("glm", "colibri.exe"),
    "glm5-next": ("glm53", "glm53.exe"),
    "deepseek4": ("deepseek_v4", "deepseek_v4.exe"),
    "deepseek41": ("deepseek_v41", "deepseek_v41.exe"),
    "kimi-k3": ("kimi_k3", "kimi_k3.exe"),
    "mimo2": ("mimo", "mimo.exe"),
    "inkling": ("inkling", "inkling.exe"),
    "inkling2": ("inkling", "inkling.exe"),
    "inkling2_loop": ("inkling", "inkling.exe"),
    "olmoe": ("olmoe", "olmoe.exe"),
}

_MODEL_TYPE_TO_ARCH = {
    "qwen3_5_moe": "qwen35moe",
    "qwen3_5_moe_text": "qwen35moe",
    "qwen3_5": "qwen35",
    "qwen3_5_text": "qwen35",
    "qwen3_moe": "qwen3moe",
    "qwen3": "qwen3",
    "glm_moe_dsa": "glm-dsa",
    "glm5_moe": "glm-dsa",
    "glm": "glm-dsa",
    "mistral_large4": "mistral-large4",
    "glm5_next": "glm5-next",
    "glm5_next_text": "glm5-next",
    "deepseek_v4": "deepseek4",
    "deepseek4": "deepseek4",
    "deepseek_v41": "deepseek41",
    "kimi_k3": "kimi-k3",
    "mimo2": "mimo2",
    "olmoe": "olmoe",
    "inkling": "inkling",
    "inkling2": "inkling2",
    "inkling2_loop": "inkling2_loop",
    "muse_spark": "muse-spark",
    "lfm3": "lfm3",
    "flint": "flint",
}

_SPLIT_PART_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)


def python_colibri(root: Path) -> Path:
    """Devuelve el Python portátil de Matick adecuado para ejecutar el gateway de Colibrì."""
    for rel in (
        Path("runtime/python/3.15.2/python.exe"),
        Path("runtime/python/3.12.10/python.exe"),
        Path("App/runtime/python.exe"),
    ):
        cand = Path(root) / rel
        if cand.is_file():
            return cand
    return Path("python")


def localizar_colibri(root: Path) -> dict[str, Any]:
    """Detecta la instalación de Colibrì dentro de Motores de Inferencia\\Matick.cpp."""
    base = Path(root).resolve() / "Motores de Inferencia" / "Matick.cpp"
    if not base.is_dir():
        return {"instalado": False, "version": "", "ruta": "", "cuda": False, "motores": []}
    candidatos = sorted(
        (d for d in base.iterdir() if d.is_dir() and d.name.lower().startswith("colibri")),
        key=lambda d: d.name.casefold(),
        reverse=True,
    )
    for carp in candidatos:
        coli = carp / "coli"
        if not coli.is_file():
            continue
        ver = ""
        vfile = carp / "version.py"
        if vfile.is_file():
            try:
                m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', vfile.read_text(encoding="utf-8"))
                if m:
                    ver = m.group(1)
            except OSError:
                pass
        exes = sorted(p.name for p in carp.glob("*.exe"))
        cuda_ok = (carp / "coli_cuda.dll").is_file() and (carp / "cudart64_12.dll").is_file()
        return {
            "instalado": True,
            "version": ver or carp.name,
            "carpeta": str(carp),
            "coli": str(coli),
            "cuda": cuda_ok,
            "motores": exes,
            "total_motores": len([e for e in exes if not e.startswith(("colibri-desktop", "colibri-tui"))]),
            "max_parametros": "744B+",
        }
    return {"instalado": False, "version": "", "ruta": "", "cuda": False, "motores": []}


def es_contenedor_colibri(path: Path) -> bool:
    """Determina si una carpeta es un modelo nativo o importado de Colibrì (hasta 744B)."""
    p = Path(path)
    if not p.is_dir():
        return False
    cfg = p / "config.json"
    tok = p / "tokenizer.json"
    if not (cfg.is_file() and tok.is_file()):
        return False
    if (p / "gguf.json").is_file() or (p / "model.colibri.gguf").is_file():
        return True
    if any(p.glob("*.coli")) or any(p.glob("*.colibri")):
        return True
    # Contenedores convertidos de HuggingFace/Colibrì (ej. glm52_i4) suelen tener trunk/experts o manifest.
    return (p / "manifest.json").is_file() or (p / "experts").is_dir()


def arquitectura_de_contenedor(path: Path) -> str:
    """Extrae la arquitectura normalizada desde config.json / gguf.json de un contenedor Colibrì."""
    p = Path(path)
    for fname in ("config.json", "gguf.json"):
        f = p / fname
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(data, dict):
            mt = str(data.get("model_type") or data.get("arch") or "").strip().lower()
            if mt in _MODEL_TYPE_TO_ARCH:
                return _MODEL_TYPE_TO_ARCH[mt]
            if mt in COLIBRI_ARCHS:
                return mt
            tc = data.get("text_config")
            if isinstance(tc, dict):
                mt2 = str(tc.get("model_type") or "").strip().lower()
                if mt2 in _MODEL_TYPE_TO_ARCH:
                    return _MODEL_TYPE_TO_ARCH[mt2]
    return ""


def tamano_total_modelo(path: Path) -> tuple[int, int]:
    """Devuelve (bytes_totales, cantidad_partes) sumando shards si el GGUF está dividido o es contenedor."""
    p = Path(path)
    if p.is_dir():
        total = 0
        count = 0
        for item in p.rglob("*"):
            if item.is_file() and "mmproj" not in item.name.casefold():
                try:
                    total += item.stat().st_size
                    count += 1
                except OSError:
                    pass
        return total, max(1, count)
    if not p.is_file():
        return 0, 0
    m = _SPLIT_PART_RE.search(p.name)
    if m:
        prefix = p.name[:m.start()]
        total_parts = int(m.group(2))
        total_b = 0
        encontradas = 0
        for idx in range(1, total_parts + 1):
            shard = p.with_name(f"{prefix}-{idx:05d}-of-{total_parts:05d}.gguf")
            if shard.is_file():
                try:
                    total_b += shard.stat().st_size
                    encontradas += 1
                except OSError:
                    pass
        if total_b > 0:
            return total_b, max(1, encontradas)
    try:
        return p.stat().st_size, 1
    except OSError:
        return 0, 1


def es_parte_secundaria_split(path: Path) -> bool:
    """Devuelve True si es -00002-of-NNNNN.gguf o superior (solo la parte 00001 se lista)."""
    m = _SPLIT_PART_RE.search(path.name)
    return bool(m and int(m.group(1)) > 1)


def elegir_backend_matick(
    *,
    preferencia: str = "auto",
    arch: str = "",
    size_bytes: int = 0,
    vram_total_mib: int = gpu_ram_tuner.DEFAULT_VRAM_TOTAL_MIB,
    tiene_mmproj: bool = False,
    es_contenedor: bool = False,
    colibri_disponible: bool = False,
) -> tuple[str, str]:
    """Decide entre 'colibri' y 'cuda-turbo' y devuelve (backend, motivo_es)."""
    pref = (preferencia or "auto").strip().lower()
    arch_n = (arch or "").strip().lower()
    vram_gb = max(4.0, float(vram_total_mib) / 1024.0)
    size_gb = max(0.0, float(size_bytes) / float(1024 ** 3))

    if es_contenedor:
        if not colibri_disponible:
            return "colibri", "Contenedor Colibrì nativo (requiere instalar Colibrì en Motores)"
        return "colibri", "Contenedor nativo Colibrì (streaming NVMe)"

    soporta_colibri = arch_n in COLIBRI_ARCHS

    if pref == "colibri":
        if not colibri_disponible:
            return "cuda-turbo", "Colibrì no está instalado; usando CUDA/NVMe-Turbo"
        if not soporta_colibri:
            return "cuda-turbo", f"La arquitectura «{arch_n or 'desconocida'}» corre en CUDA/NVMe-Turbo"
        return "colibri", "Colibrì v2.2.0 seleccionado manualmente para NVMe-MoE"

    if pref == "cuda-turbo":
        return "cuda-turbo", "CUDA/NVMe-Turbo seleccionado manualmente"

    # Modo automático:
    # 1) Si el modelo supera 26 GB (30 GB..744B) y es compatible con Colibrì, usa streaming NVMe+CUDA
    #    para no agotar los 32 GB de RAM ni la VRAM.
    # 2) Modelos < 26 GB (como Qwen3.6-35B-A3B 22.85 GB o LFM2-24B) caben íntegros en 32 GB DDR5-6000 +
    #    RTX 5060: CUDA+DDR5 logra ~22.6 tok/s medidos (vs ~6.8 tok/s en Colibrì frío) y conserva visión.
    if colibri_disponible and soporta_colibri and size_gb >= 26.0:
        return "colibri", f"Auto: modelo grande ({size_gb:.1f} GB) -> Colibrì NVMe+CUDA"
    if size_gb > (vram_gb * 0.95):
        return "cuda-turbo", f"Auto: cabe en DDR5+GPU ({size_gb:.1f} GB) -> Matick.cpp CUDA+DDR5 (máx. tok/s y visión)"

    return "cuda-turbo", "Auto: ejecución óptima en Matick.cpp CUDA/NVMe-Turbo"


def entorno_colibri(root: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Prepara PATH con coli_cuda.dll, cudart64_12.dll y runtime\\vcredist + variables de caché."""
    env = dict(os.environ if base_env is None else base_env)
    info = localizar_colibri(root)
    rutas = []
    if info.get("carpeta"):
        rutas.append(info["carpeta"])
    vcredist = Path(root) / "runtime" / "vcredist"
    if vcredist.is_dir():
        rutas.append(str(vcredist))
    if rutas:
        prev = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(rutas + ([prev] if prev else []))
    gpu_ram_tuner.configurar_cpu_ia_entorno(env)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _slug_modelo(path: Path) -> str:
    h = hashlib.sha256(str(path.resolve()).casefold().encode("utf-8")).hexdigest()[:12]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", path.stem).strip("-")[:48] or "modelo"
    return f"{h}-{stem}"


def ruta_uso_colibri(root: Path, model_path: Path) -> tuple[Path, Path]:
    """Devuelve (usage_file, heat_file) persistentes en NVMe para el aprendizaje de expertos."""
    carp = Path(root).resolve() / "datos" / "cache" / "matick-cpp" / "colibri-usage" / _slug_modelo(model_path)
    carp.mkdir(parents=True, exist_ok=True)
    return carp / "experts.coli_usage", carp / "heat.bin"


def asegurar_import_colibri(
    root: Path,
    model_path: Path,
    *,
    modo: str = "link",
    timeout_s: int = 300,
) -> Path:
    """Importa un GGUF (o devuelve el contenedor si ya es .colibri) dentro de datos\\cache\\matick-cpp."""
    p = Path(model_path).resolve()
    if p.is_dir() and es_contenedor_colibri(p):
        return p
    if not p.is_file():
        raise FileNotFoundError(f"No existe el archivo GGUF: {p}")

    info = localizar_colibri(root)
    if not info.get("instalado"):
        raise RuntimeError("Colibrì v2.2.0 no está instalado en Motores de Inferencia\\Matick.cpp.")

    modo_real = "copy" if str(modo).lower() == "copy" else "link"
    slug = _slug_modelo(p)
    out_dir = Path(root).resolve() / "datos" / "cache" / "matick-cpp" / "colibri-models" / slug
    stamp_file = out_dir / ".matick-import.json"
    st = p.stat()
    size_total, parts = tamano_total_modelo(p)
    esperado = {
        "src": str(p),
        "mtime_ns": int(st.st_mtime_ns),
        "size_total": int(size_total),
        "parts": int(parts),
    }

    if (out_dir / "config.json").is_file() and (out_dir / "tokenizer.json").is_file() and stamp_file.is_file():
        try:
            prev = json.loads(stamp_file.read_text(encoding="utf-8"))
            if (
                prev.get("mtime_ns") == esperado["mtime_ns"]
                and prev.get("size_total") == esperado["size_total"]
                and (modo_real == "link" or (out_dir / "model.colibri.gguf").is_file())
            ):
                return out_dir
        except (OSError, ValueError, TypeError):
            pass

    if modo_real == "copy":
        uso_disco = shutil.disk_usage(out_dir.parent if out_dir.parent.exists() else Path(root))
        necesario = size_total + 15 * (1024 ** 3)
        if uso_disco.free < necesario:
            gb_lib = uso_disco.free / (1024 ** 3)
            gb_req = necesario / (1024 ** 3)
            raise RuntimeError(
                f"Espacio insuficiente en disco para optimizar con --mode copy: "
                f"hay {gb_lib:.1f} GB libres y se requieren {gb_req:.1f} GB."
            )

    if out_dir.exists() and modo_real == "link":
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.parent.mkdir(parents=True, exist_ok=True)

    py = python_colibri(Path(root))
    coli = Path(info["coli"])
    env = entorno_colibri(Path(root))
    cmd = [str(py), str(coli), "import", str(p), "--mode", modo_real, "--out", str(out_dir)]
    res = subprocess.run(
        cmd,
        cwd=info["carpeta"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout_s if modo_real == "link" else max(timeout_s, 1800),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode != 0 or not (out_dir / "config.json").is_file():
        salida = res.stdout.decode("utf-8", errors="replace")[-600:]
        raise RuntimeError(f"Colibrì no pudo importar {p.name}: {salida}")

    esperado["mode"] = modo_real
    esperado["imported_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    stamp_file.write_text(json.dumps(esperado, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_dir


def presupuesto_ram_colibri_gb(size_bytes: int, background_safe: bool = False) -> int:
    """Calcula el presupuesto RAM seguro para Colibrì dejando colchón a Windows/Matick."""
    tot_mib, avail_mib = gpu_ram_tuner.dram_estado_mib()
    size_gb = max(1.0, float(size_bytes) / float(1024 ** 3))
    colchon_mib = 7168 if background_safe else 5120
    seguro_mib = max(4096, min(tot_mib - colchon_mib, avail_mib - 2048))
    if avail_mib < 8192:
        seguro_mib = max(4096, avail_mib - 1536)
    seguro_gb = max(4, int(seguro_mib // 1024))
    # Si el modelo completo cabe holgado en el presupuesto RAM, no pedir más de lo necesario (+3 GB KV/buffers)
    objetivo_max = int(round(size_gb + 4.0))
    return max(4, min(seguro_gb, max(10, objetivo_max)))


def construir_comando_y_env_colibri(
    root: Path,
    model_dir: Path,
    *,
    port: int,
    model_id: str,
    api_key: str,
    arch: str = "",
    size_bytes: int = 0,
    params: dict[str, Any] | None = None,
) -> tuple[list[str], dict[str, str], int]:
    """Arma el comando `coli serve` y variables específicas del motor para Matick.cpp."""
    params = dict(params or {})
    info = localizar_colibri(root)
    if not info.get("instalado"):
        raise RuntimeError("Colibrì v2.2.0 no está instalado.")
    py = python_colibri(Path(root))
    coli = Path(info["coli"])
    env = entorno_colibri(Path(root))

    arch_n = (arch or arquitectura_de_contenedor(model_dir) or "").lower()
    engine_id, _ = _ARCH_ENGINE_MAP.get(arch_n, ("colibri", "colibri.exe"))
    baja_prioridad = params.get("process_priority") == "below_normal" or bool(params.get("background_safe"))

    ram_gb = presupuesto_ram_colibri_gb(size_bytes, background_safe=baja_prioridad)
    ctx = int(params.get("context_length") or 16384)
    size_gb = float(size_bytes) / float(1024 ** 3)
    if size_gb >= 120.0:
        # Modelos de 120B–744B en 32 GB RAM: mantener contexto manejable para maximizar caché de expertos.
        ctx = min(ctx, 16384)
    else:
        ctx = max(4096, min(ctx, 65536))

    _, vram_free_mib = gpu_ram_tuner.vram_libre_mib()
    vram_tot_mib, _ = gpu_ram_tuner.vram_libre_mib()
    usa_cuda = bool(info.get("cuda")) and str(params.get("gpu_layers", "auto")) != "0"

    gpu_arg = "0" if usa_cuda else "none"
    vram_gb = max(2, int((min(vram_free_mib + 512, vram_tot_mib - 1024)) // 1024)) if usa_cuda else 0

    env["COLI_API_KEY"] = api_key
    usage_file, heat_file = ruta_uso_colibri(Path(root), Path(model_dir))
    env["COLI_USAGE"] = str(usage_file)
    env["USAGE_SAVE"] = "1"
    if usa_cuda:
        if engine_id == "deepseek_v4":
            env["DSV4_CUDA"] = "1"
        else:
            env["COLI_CUDA"] = "1"
        if engine_id in ("colibri", "qwen36"):
            env["HEAT_FILE"] = str(heat_file)

    pcores = max(2, int(gpu_ram_tuner.perfil_cpu_hardware().get("pcores") or 6))
    env["OMP_NUM_THREADS"] = str(max(2, min(pcores, int(params.get("threads") or pcores))))

    cmd = [
        str(py), "-u", str(coli), "serve",
        "--model", str(model_dir),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--model-id", str(model_id),
        "--api-key", str(api_key),
        "--ram", str(ram_gb),
        "--ctx", str(ctx),
        "--gpu", gpu_arg,
        "--kv-slots", "1",
    ]
    if usa_cuda and vram_gb > 0:
        cmd += ["--vram", str(vram_gb)]

    timeout_s = 420 if size_gb >= 80.0 else (210 if size_gb >= 20.0 else 120)
    return cmd, env, timeout_s


def traducir_anthropic_a_openai(body: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Convierte una petición Anthropic /v1/messages (Claude Code) al formato interno de Matick."""
    mensajes: list[dict[str, Any]] = []
    system_raw = body.get("system")
    system_parts: list[str] = []
    if isinstance(system_raw, str) and system_raw.strip():
        system_parts.append(system_raw.strip())
    elif isinstance(system_raw, list):
        for blk in system_raw:
            if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                system_parts.append(str(blk["text"]))
            elif isinstance(blk, str) and blk.strip():
                system_parts.append(blk.strip())

    for msg in body.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user")
        content = msg.get("content")
        if isinstance(content, str):
            mensajes.append({"role": role, "content": content})
            continue
        if isinstance(content, list):
            partes_texto: list[str] = []
            partes_multi: list[dict[str, Any]] = []
            tiene_img = False
            for blk in content:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "text":
                    txt = str(blk.get("text") or "")
                    partes_texto.append(txt)
                    partes_multi.append({"type": "text", "text": txt})
                elif btype == "image":
                    src = blk.get("source") or {}
                    if src.get("type") == "base64" and src.get("data"):
                        mime = src.get("media_type") or "image/png"
                        tiene_img = True
                        partes_multi.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{src['data']}"},
                        })
                elif btype == "tool_result":
                    t_id = str(blk.get("tool_use_id") or "")
                    res_c = blk.get("content")
                    if isinstance(res_c, list):
                        res_txt = "\n".join(str(x.get("text") or "") for x in res_c if isinstance(x, dict))
                    else:
                        res_txt = str(res_c or "")
                    partes_texto.append(f"[Resultado de herramienta {t_id}]: {res_txt}")
                elif btype == "tool_use":
                    nombre = str(blk.get("name") or "")
                    inp = json.dumps(blk.get("input") or {}, ensure_ascii=False)
                    partes_texto.append(f"[Llamada a herramienta {nombre}]: {inp}")
            if tiene_img:
                mensajes.append({"role": role, "content": partes_multi})
            else:
                mensajes.append({"role": role, "content": "\n".join(partes_texto)})

    params: dict[str, Any] = {}
    if isinstance(body.get("max_tokens"), int) and body["max_tokens"] > 0:
        params["max_output_tokens"] = min(131072, int(body["max_tokens"]))
    if isinstance(body.get("temperature"), (int, float)):
        params["temperature"] = max(0.0, min(2.0, float(body["temperature"])))
    if isinstance(body.get("top_p"), (int, float)):
        params["top_p"] = max(0.0, min(1.0, float(body["top_p"])))
    if system_parts:
        params["system_prompt"] = "\n\n".join(system_parts)[:8000]
    return mensajes, params


def traducir_openai_a_anthropic(reply: dict[str, Any], model_name: str) -> dict[str, Any]:
    """Convierte la respuesta de Matick / OpenAI al formato oficial Anthropic Messages API."""
    texto = str(reply.get("content") or "")
    uso = reply.get("stats") or {}
    in_tok = int(uso.get("input_tokens") or 0)
    out_tok = int(uso.get("total_output_tokens") or max(1, len(texto) // 4))
    blocks: list[dict[str, Any]] = []
    razon = str(reply.get("reasoning") or "").strip()
    if razon:
        blocks.append({"type": "thinking", "thinking": razon})
    blocks.append({"type": "text", "text": texto})
    return {
        "id": f"msg_matick_{int(time.time() * 1000)}",
        "type": "message",
        "role": "assistant",
        "model": model_name,
        "content": blocks,
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        },
    }
