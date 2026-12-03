"""Sesión aislada de estabilidad para inferencia CUDA de Tal.

Registra solo métricas y huellas de salidas sintéticas; nunca escribe el texto
generado ni consulta la biblioteca de lecciones.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def sha256_archivo(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(8 * 1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def escribir_evento(archivo, evento: dict) -> None:
    archivo.write(json.dumps(evento, ensure_ascii=False, separators=(",", ":")) + "\n")
    archivo.flush()


def leer_gpu(nvidia_smi: str) -> dict:
    resultado = subprocess.run(
        [
            nvidia_smi,
            "--query-gpu=name,memory.used,memory.total,temperature.gpu,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        check=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    valores = [parte.strip() for parte in resultado.stdout.splitlines()[0].split(",")]
    return {
        "gpu": valores[0],
        "vram_usada_mb": int(valores[1]),
        "vram_total_mb": int(valores[2]),
        "temperatura_gpu_c": round(float(valores[3]), 1),
        "uso_gpu_pct": int(valores[4]),
    }


def argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prueba aislada de inferencia CUDA de Tal.")
    parser.add_argument("--modelo", required=True, type=Path)
    parser.add_argument("--salida", required=True, type=Path, help="Archivo JSONL de métricas.")
    parser.add_argument("--duracion-segundos", type=float, default=7200.0)
    parser.add_argument("--intervalo-segundos", type=float, default=60.0)
    parser.add_argument("--limite-tokens", type=int, default=64)
    parser.add_argument("--vram-libre-minima-mb", type=int, default=2048)
    return parser.parse_args()


def main() -> int:
    args = argumentos()
    modelo = args.modelo.resolve()
    salida = args.salida.resolve()
    if not modelo.is_file():
        raise FileNotFoundError(modelo)
    if args.duracion_segundos <= 0 or args.intervalo_segundos <= 0:
        raise ValueError("La duración y el intervalo deben ser mayores que cero.")

    nvidia_smi = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    salida.parent.mkdir(parents=True, exist_ok=True)
    cache = salida.parent / "cache_buki"
    cache.mkdir(parents=True, exist_ok=True)
    base_sha = sha256_archivo(modelo)
    gpu_inicial = leer_gpu(nvidia_smi)
    vram_libre = gpu_inicial["vram_total_mb"] - gpu_inicial["vram_usada_mb"]
    if vram_libre < args.vram_libre_minima_mb:
        raise RuntimeError(
            f"VRAM libre insuficiente para iniciar de forma aislada: {vram_libre} MB."
        )

    import torch
    from motor.buki_cpp import MotorBuki

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA no está disponible en este proceso.")

    proceso = psutil.Process()
    motor = MotorBuki(
        ruta_gguf=modelo,
        precision="fp16",
        cache_dir=cache,
        max_cache_nvme_mb=512,
    )
    inicio = time.monotonic()
    fin = inicio + args.duracion_segundos
    respuestas = 0
    ciclos = 0
    max_ram_mb = 0.0
    max_vram_mb = gpu_inicial["vram_usada_mb"]
    max_temperatura_c = gpu_inicial["temperatura_gpu_c"]
    prompts = (
        "Prueba sintética de estabilidad {n}: saluda en una frase breve.",
        "Prueba sintética de estabilidad {n}: explica cómo organizar dos tareas.",
        "Prueba sintética de estabilidad {n}: menciona una figura geométrica sencilla.",
    )

    with salida.open("w", encoding="utf-8", newline="\n") as registro:
        escribir_evento(
            registro,
            {
                "evento": "inicio",
                "utc": datetime.now(timezone.utc).isoformat(),
                "pid": proceso.pid,
                "modelo_sha256": base_sha,
                "dispositivo": motor.nombre_motor,
                "duracion_objetivo_s": args.duracion_segundos,
                "intervalo_s": args.intervalo_segundos,
                "vram_libre_inicio_mb": vram_libre,
                **gpu_inicial,
            },
        )
        try:
            while time.monotonic() < fin:
                ciclo_inicio = time.monotonic()
                respuestas_ciclo = []
                for plantilla in prompts:
                    if time.monotonic() >= fin:
                        break
                    prompt = plantilla.format(n=ciclos + 1)
                    resultado = motor.generar_1stream(
                        prompt,
                        limite=args.limite_tokens,
                        temperatura=0.0,
                    )
                    texto = str(resultado.get("texto") or "").strip()
                    if not texto:
                        raise RuntimeError("Tal devolvió una respuesta vacía.")
                    respuestas += 1
                    respuestas_ciclo.append(
                        {
                            "pregunta_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                            "respuesta_sha256": hashlib.sha256(texto.encode("utf-8")).hexdigest(),
                            "caracteres_salida": len(texto),
                            "tokens_entrada": int(resultado.get("tokens_entrada") or 0),
                            "tokens_salida": int(resultado.get("tokens_salida") or 0),
                            "total_ms": float(resultado.get("total_ms") or 0.0),
                            "decode_tok_s": float(resultado.get("decode_tok_s") or 0.0),
                        }
                    )

                if not respuestas_ciclo:
                    break
                ciclos += 1
                memoria = proceso.memory_info().rss / (1024 * 1024)
                max_ram_mb = max(max_ram_mb, memoria)
                try:
                    gpu = leer_gpu(nvidia_smi)
                except Exception as error:
                    gpu = {"medicion_gpu_error": f"{type(error).__name__}: {error}"}
                if "vram_usada_mb" in gpu:
                    max_vram_mb = max(max_vram_mb, gpu["vram_usada_mb"])
                    max_temperatura_c = max(max_temperatura_c, gpu["temperatura_gpu_c"])
                escribir_evento(
                    registro,
                    {
                        "evento": "ciclo",
                        "utc": datetime.now(timezone.utc).isoformat(),
                        "segundos_transcurridos": round(time.monotonic() - inicio, 3),
                        "ciclo": ciclos,
                        "pid": proceso.pid,
                        "ram_proceso_mb": round(memoria, 1),
                        "ram_disponible_sistema_mb": round(
                            psutil.virtual_memory().available / (1024 * 1024), 1
                        ),
                        "respuestas": respuestas_ciclo,
                        **gpu,
                    },
                )
                espera = min(
                    max(0.0, args.intervalo_segundos - (time.monotonic() - ciclo_inicio)),
                    max(0.0, fin - time.monotonic()),
                )
                if espera:
                    time.sleep(espera)

            transcurrido = time.monotonic() - inicio
            base_sha_final = sha256_archivo(modelo)
            completado = transcurrido >= args.duracion_segundos and base_sha_final == base_sha
            escribir_evento(
                registro,
                {
                    "evento": "fin",
                    "utc": datetime.now(timezone.utc).isoformat(),
                    "estado": "completado" if completado else "incompleto",
                    "segundos_transcurridos": round(transcurrido, 3),
                    "ciclos": ciclos,
                    "respuestas": respuestas,
                    "reinicios_motor": 0,
                    "ram_proceso_max_mb": round(max_ram_mb, 1),
                    "vram_usada_max_mb": max_vram_mb,
                    "temperatura_gpu_max_c": max_temperatura_c,
                    "modelo_base_sha256_inicio": base_sha,
                    "modelo_base_sha256_fin": base_sha_final,
                    "modelo_base_inmutable": base_sha_final == base_sha,
                },
            )
            return 0 if completado else 3
        except Exception as error:
            escribir_evento(
                registro,
                {
                    "evento": "error",
                    "utc": datetime.now(timezone.utc).isoformat(),
                    "segundos_transcurridos": round(time.monotonic() - inicio, 3),
                    "ciclos": ciclos,
                    "respuestas": respuestas,
                    "tipo": type(error).__name__,
                    "mensaje": str(error),
                },
            )
            return 2
        finally:
            del motor
            if torch.cuda.is_available():
                torch.cuda.synchronize()
                torch.cuda.empty_cache()


if __name__ == "__main__":
    raise SystemExit(main())
