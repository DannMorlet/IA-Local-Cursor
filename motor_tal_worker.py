#!/usr/bin/env python3
"""Worker persistente multi-acelerador (GPU RTX 5060 CUDA · NPU Intel AI Boost OpenVINO · CPU 10 núcleos)
para Matick (C:\\IA\\Matick) sobre los modelos locales de C:\\IA\\Matick\\modelo IA\\.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")

ROOT = Path(__file__).resolve().parent
MODEL_DIR = Path(os.environ.get("MATICK_MODEL_DIR", str(ROOT / "modelo IA"))).resolve()
DATA_DIR = Path(os.environ.get("MATICK_DATA_DIR", str(ROOT / "datos"))).resolve()
EMBEDDING_DIR = Path(os.environ.get("MATICK_EMBEDDING_DIR", str(ROOT / "Embedding Gemma 2"))).resolve()
NPU_CACHE_DIR = DATA_DIR / "npu_cache"

sys.path.insert(0, str(ROOT))
from motor.herramientas import (
    EstadoSesionTurno,
    Memoria,
    calculo,
    canon,
    decision,
    normalizar,
    resolver_aritmetica_natural,
    resolver_comparaciones_transitivas,
    resolver_decision_natural,
    resolver_idioma_y_codigo_turno,
    verificar,
)

BOS = 256
EOS = 257


class MotorTalMatick:
    def __init__(self, dispositivo: str) -> None:
        self.dispositivo = dispositivo.strip().lower()
        if self.dispositivo not in {"pc", "gpu", "npu", "cpu", "buki", "vulkan", "retro"}:
            raise ValueError(f"Dispositivo inválido: {dispositivo}. Usa pc, retro, gpu, npu o cpu.")

        t0 = time.perf_counter()
        self.tal_path = Path(os.environ.get("MATICK_TAL_GGUF") or MODEL_DIR / "Tal.gguf")
        self.vis_path = MODEL_DIR / "mmproj-Tal-Vision.gguf"
        self.aud_path = MODEL_DIR / "mmproj-Tal-Audio.gguf"
        if not self.tal_path.is_file():
            raise FileNotFoundError(f"Falta {self.tal_path}")

        self.identidad_tal: dict[str, Any] = {}
        self.sesion = EstadoSesionTurno()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.memoria = Memoria(DATA_DIR / "memoria.sqlite3")
        self.turnos: list[tuple[str, str]] = []
        from collections import deque

        self._recientes: deque[str] = deque(maxlen=40)  # memoria anti-repetición de respuestas
        self.indice: Any = None
        self.visual_state: dict[str, Any] | None = None
        self.audio_state: dict[str, Any] | None = None

        self._torch: Any = None
        self._decodificar_bytes: Any = None
        self.modelo_torch: Any = None
        self.buki: Any = None
        self.npu_turbo: Any = None
        self.cpu_nvme: Any = None
        self.directml: Any = None
        self.retro_fallback: str | None = None
        self._sandbox: Any = None
        from motor.cliente_matematicas import ClienteMatematicas

        self.mate = ClienteMatematicas()
        self.torch_device: Any = None
        self.hardware_nombre = ""
        self.parametros = 0
        self.banco: list[dict[str, Any]] = []
        if self.dispositivo == "pc":
            fallos = []
            for candidato in self._opciones_automaticas():
                self.dispositivo = candidato
                try:
                    self._cargar_dispositivo()
                    break
                except Exception as exc:
                    fallos.append(f"{candidato.upper()}: {exc}")
                    self.buki = self.npu_turbo = self.modelo_torch = None
                    self.torch_device = None
            else:
                raise RuntimeError("No se pudo iniciar Tal. " + " · ".join(fallos))
        else:
            self._cargar_dispositivo()
        from motor.lecciones import Lecciones
        self.lecciones = Lecciones(self.tal_path, DATA_DIR, self.identidad_tal["sha256"])
        self.mate.precalentar()
        self.carga_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self._ultima_metrica_neuronal: dict[str, Any] | None = None
        self._ultima_telemetria_npu: dict[str, Any] | None = None
        self._ultima_telemetria_cpu: dict[str, Any] | None = None

    @staticmethod
    def _opciones_automaticas():
        try:
            import torch
            if torch.cuda.is_available():
                yield "gpu"
        except (ImportError, OSError, RuntimeError):
            pass
        try:
            import openvino as ov
            if "NPU" in ov.Core().available_devices:
                yield "npu"
        except (ImportError, OSError, RuntimeError):
            pass
        yield "cpu"

    def _cargar_cpu(self) -> None:
        try:
            from motor.cpu_nvme import MotorCpuNvme
            self.cpu_nvme = MotorCpuNvme(self.tal_path, DATA_DIR / "cpu_cache")
        except Exception:
            # Equipos donde OpenVINO o sus instrucciones optimizadas no están disponibles.
            from motor.gguf import identidad_artefacto
            self.torch_device = self._asegurar_torch().device("cpu")
            self._asegurar_modelo_torch_cpu()
            self.hardware_nombre = "CPU · PyTorch"
            self.identidad_tal = identidad_artefacto(self.tal_path)
            self.parametros = sum(t.numel() for t in self.modelo_torch.parameters())
            self.contexto_max_tokens = 4096
            return
        self.hardware_nombre = self.cpu_nvme.nombre_motor
        self.parametros = self.cpu_nvme.parametros
        self.banco = self.cpu_nvme.banco
        self.identidad_tal = {"sha256": self.cpu_nvme.sha256_tal}
        self.contexto_max_tokens = self.cpu_nvme.contexto_max_tokens

    def _cargar_dispositivo(self) -> None:
        meta: dict[str, str] = {}
        if self.dispositivo == "retro":
            try:
                from motor.compatibilidad import MotorDirectML
                self.directml = MotorDirectML(self.tal_path, DATA_DIR)
                self.hardware_nombre = self.directml.nombre_motor
                self.parametros = self.directml.parametros
                self.identidad_tal = {"sha256": self.directml.sha256}
                self.contexto_max_tokens = 4096
            except Exception as exc:
                self.retro_fallback = str(exc)
                self._cargar_cpu()
                self.hardware_nombre += " · respaldo compatible"
        elif self.dispositivo == "npu":
            from motor.npu_turbo import MotorNpuTurbo

            self.npu_turbo = MotorNpuTurbo(self.tal_path, NPU_CACHE_DIR)
            self.hardware_nombre = self.npu_turbo.nombre_motor
            self.parametros = self.npu_turbo.parametros
            self.banco = self.npu_turbo.banco
            self.identidad_tal = {"sha256": self.npu_turbo.sha256_tal}
            self.contexto_max_tokens = self.npu_turbo.contexto_max_tokens
        elif self.dispositivo == "cpu":
            self._cargar_cpu()
        else:
            torch = self._asegurar_torch()
            from motor.gguf import cargar_tensores_gguf, identidad_artefacto
            from motor.red import TalGPU, decodificar_bytes_seguros

            self._decodificar_bytes = decodificar_bytes_seguros
            self.identidad_tal = identidad_artefacto(self.tal_path)
            self.torch_device = torch.device("cpu")

            if self.dispositivo in {"gpu", "buki", "vulkan"}:
                try:
                    from motor.buki_cpp import MotorBuki
                except Exception:
                    MotorBuki = None  # type: ignore[assignment]

                if not torch.cuda.is_available():
                    raise RuntimeError("CUDA no está disponible para Buki.cpp / GPU.")
                self.torch_device = torch.device("cuda")
                if MotorBuki is not None:
                    # Carga directa NVMe mmap zero-copy -> RAM Pinned -> PCIe DMA -> RTX 5060 VRAM
                    self.buki = MotorBuki(ruta_gguf=self.tal_path, precision="fp16")
                    self.modelo_torch = self.buki.modelo
                    self.hardware_nombre = self.buki.nombre_motor
                    meta = self.buki.meta
                    self.parametros = self.buki.parametros
                else:
                    meta, state = cargar_tensores_gguf(self.tal_path, validar_arquitectura=True)
                    self.modelo_torch = TalGPU.desde_state_dict(state, self.torch_device).eval()
                    with torch.inference_mode():
                        self.modelo_torch(torch.tensor([[BOS]], dtype=torch.long, device=self.torch_device))
                        torch.cuda.synchronize()
                    self.hardware_nombre = torch.cuda.get_device_name(0)
                    self.parametros = sum(int(t.numel()) for t in state.values())

            raw_bank = meta.get("tal.corpus_jsonl", "[]")
            try:
                bank = json.loads(raw_bank)
            except json.JSONDecodeError:
                bank = [json.loads(ln) for ln in raw_bank.splitlines() if ln.strip()]
            self.banco = [p for p in bank if isinstance(p, dict) and p.get("pregunta") and p.get("respuesta")]
            self.contexto_max_tokens = 1_048_576 if self.buki is not None else 4096

    def _asegurar_torch(self) -> Any:
        if self._torch is None:
            import torch

            self._torch = torch
            if self.torch_device is None:
                self.torch_device = torch.device("cpu")
        return self._torch

    def _asegurar_modelo_torch_cpu(self) -> None:
        if self.modelo_torch is not None:
            return
        torch = self._asegurar_torch()
        from motor.gguf import cargar_tensores_gguf
        from motor.red import TalGPU

        _, state = cargar_tensores_gguf(self.tal_path, validar_arquitectura=True)
        self.modelo_torch = TalGPU.desde_state_dict(state, torch.device("cpu")).eval()

    def planificar_mate(self, mensaje: str) -> str | None:
        """Compilador de Tal v4: 'Intencion: ...\\nPlan: ' -> {"m":"mate","q":"..."} o None.

        Genera primero sólo la cabecera (~12 bytes) y sigue únicamente si Tal decidió "mate",
        para no agregar latencia a las conversaciones normales.
        """
        try:
            from motor.matematicas import desenmascarar_consulta, enmascarar_para_tal

            if not hasattr(self, "_umbral_mate"):
                cal = MODEL_DIR / "Tal_compilador.json"
                self._umbral_mate = float(json.loads(cal.read_text(encoding="utf-8"))["umbral_confianza_mate"]) if cal.is_file() else None
            if self._umbral_mate is None or self._umbral_mate > 1.0:
                return None  # este Tal no fue entrenado/calibrado para el compilador de matemáticas
            self._asegurar_modelo_torch_cpu()
            torch = self._torch
            modelo = self.modelo_torch
            # Tal ve "traigo N1 y pago N2": aprende la estructura y nunca copia (ni inventa) números
            enmascarado, mapa = enmascarar_para_tal(mensaje.strip()[:400])
            prefijo = ("Intencion: " + enmascarado + "\nPlan: ").encode("utf-8")
            dev = next(modelo.parameters()).device
            with torch.inference_mode():
                ids = torch.tensor([[BOS, *prefijo]], dtype=torch.long, device=dev)
                logits, h = modelo(ids)
                out: list[int] = []
                pmin = 1.0
                nxt = torch.empty((1, 1), dtype=torch.long, device=dev)
                for _ in range(220):
                    pr = torch.softmax(logits[0, -1].float(), -1)
                    tok = int(pr.argmax())
                    if tok in (BOS, EOS):
                        break
                    pmin = min(pmin, float(pr[tok]))
                    out.append(tok)
                    if len(out) == 12 and bytes(out) != b'{"m":"mate",':
                        return None
                    nxt[0, 0] = tok
                    logits, h = modelo(nxt, h)
            if pmin < self._umbral_mate:
                return None  # Tal no está suficientemente seguro: mejor no adivinar una cuenta
            plan = json.loads(bytes(out).decode("utf-8", errors="strict"))
            q = str(plan.get("q") or "").strip() if plan.get("m") == "mate" else ""
            q = desenmascarar_consulta(q, mapa) if q else None  # None si Tal inventó una etiqueta
            # candado: debe haber una operación de verdad, no sólo repetir un número de la plática
            if not q or not re.search(r"[+\-*/^%!=]|\b(deriva|integral|limite|resuelve|factoriza|simplifica|expande|grafica|raiz|sqrt|cbrt|"
                                      r"laplace|fourier|taylor|mcd|mcm|primo|suma|serie)\b", q):
                return None
            return q
        except Exception:
            return None

    def planificar_accion_pc(self, mensaje: str) -> dict[str, str] | None:
        """Tal v5 escribe la acción de PC para el mensaje, o {"a":"nada"} si no es una acción."""
        from motor.acciones_pc import PREFIJO_INTENCION, PREFIJO_PLAN, parsear
        from motor.muestreo_lotes import muestrear_lotes

        self._asegurar_modelo_torch_cpu()
        s = muestrear_lotes(self.modelo_torch, PREFIJO_INTENCION + mensaje.strip()[:200] + PREFIJO_PLAN, "",
                            n=1, temperaturas=(0.0,), limite=200)[0]
        return parsear(s.texto) if s.terminada else None

    def manejar_accion_pc(self, mensaje: str) -> tuple[str, str] | None:
        """Comandos de solo lectura: se ejecutan. Teclado, clics, apps e internet: piden confirmación."""
        from motor import acciones_pc as ap

        plano = canon(mensaje)
        pendiente = getattr(self, "_accion_pendiente", None)
        if pendiente is not None:
            self._accion_pendiente = None
            if plano in {"si", "dale", "hazlo", "confirmo", "va", "ok", "sale", "adelante", "/confirmar"}:
                r = ap.ejecutar(pendiente)
                return (r.get("salida") if r.get("ok") else f"No pude: {r.get('error')}") or "Listo.", "Tal (acciones PC) · confirmada por Morlet"
            if plano in {"no", "cancela", "mejor no", "/cancelar", "nel"}:
                return "Va, no hice nada.", "Tal (acciones PC)"
        if mensaje.startswith("/") or re.match(r"^\w+\(", mensaje) or len(mensaje) > 200:
            return None
        if not (MODEL_DIR / "Tal_acciones_pc.json").is_file():
            return None  # este Tal no fue entrenado para acciones de PC
        try:
            accion = self.planificar_accion_pc(mensaje)
        except Exception:  # noqa: BLE001
            return None
        if accion is None or accion["a"] == "nada":
            return None
        if not ap.requiere_confirmacion(accion):
            r = ap.ejecutar(accion)
            salida = r.get("salida") or ("(sin resultados)" if r.get("ok") else r.get("error") or "falló")
            return f"*Entendí:* `{accion['c']}`\n\n```\n{salida}\n```", "Tal (acciones PC) · PowerShell solo lectura"
        self._accion_pendiente = accion
        que = {"cmd": "correr el comando", "tecla": "presionar", "escribir": "escribir", "clic": "dar clic en",
               "abrir": "abrir", "web": "buscar en internet"}[accion["a"]]
        valor = accion[ap.ACCIONES[accion["a"]]]
        return f"Entendí que quieres que vaya a **{que}** `{valor}`. ¿Lo hago? Responde «sí» o «no».", "Tal (acciones PC)"

    def generar_neuronal(
        self,
        pregunta: str,
        limite: int = 220,
        contexto_largo: str | None = None,
        archivo_contexto: str | None = None,
        creativo: bool = True,
    ) -> str:
        """Respuesta de Tal con creatividad real: muestreo con temperatura + memoria anti-repetición.

        - Plática: temperatura 0.75 (cambia saludos, frases y orden).
        - Con documento/contexto largo: 0.35 (variado pero pegado al texto).
        - Si la respuesta ya se dijo en las últimas 40, se vuelve a muestrear con más temperatura.
        """
        from motor.red import TEMPERATURA_CHARLA

        if not creativo:
            return self._generar_una(pregunta, limite, contexto_largo, archivo_contexto, 0.0)
        temp = 0.35 if (contexto_largo or archivo_contexto) else TEMPERATURA_CHARLA
        texto = primera = ""
        for intento in range(4):
            # misma temperatura en cada intento: subirla para "no repetir" lo saca de tema
            texto = self._generar_una(pregunta, limite, contexto_largo, archivo_contexto, temp)
            primera = primera or texto
            if self._clave_respuesta(texto) not in self._recientes:
                break
        else:
            texto = primera  # mejor una respuesta correcta repetida que una fuera de tema
        self._recientes.append(self._clave_respuesta(texto))
        return texto

    @staticmethod
    def _clave_respuesta(texto: str) -> str:
        return re.sub(r"[^a-z0-9ñ]+", " ", canon(texto)).strip()

    def elegir_variante(self, opciones: list[str]) -> str:
        """Elige una respuesta fija distinta a las que Tal dijo hace poco."""
        import random

        libres = [o for o in opciones if self._clave_respuesta(o) not in self._recientes] or opciones
        r = random.choice(libres)
        self._recientes.append(self._clave_respuesta(r))
        return r

    def _generar_una(
        self,
        pregunta: str,
        limite: int,
        contexto_largo: str | None,
        archivo_contexto: str | None,
        temperatura: float,
    ) -> str:
        if self.buki is not None:
            res_b = self.buki.generar_1stream(
                pregunta, limite=limite, contexto_largo=contexto_largo, archivo_contexto=archivo_contexto,
                temperatura=temperatura,
            )
            self._ultima_telemetria_buki = {
                "tokens_entrada": res_b["tokens_entrada"],
                "tokens_salida": res_b["tokens_salida"],
                "decode_ms": res_b["decode_ms"],
                "decode_tok_s": res_b["decode_tok_s"],
                "total_ms": res_b["total_ms"],
                "prefill_masivo": res_b["prefill_masivo"],
            }
            pref_ms = (
                res_b["prefill_masivo"]["prefill_ms"]
                if res_b.get("prefill_masivo")
                else round(max(0.0, float(res_b["total_ms"]) - float(res_b["decode_ms"])), 2)
            )
            self._ultima_metrica_neuronal = {
                "es_inferencia_neuronal": True,
                "tokens_entrada": int(res_b["tokens_entrada"]),
                "tokens_salida": int(res_b["tokens_salida"]),
                "prefill_ms": pref_ms,
                "decode_ms": float(res_b["decode_ms"]),
                "tok_s": float(res_b["decode_tok_s"]),
            }
            return str(res_b["texto"])

        if self.directml is not None:
            res_d = self.directml.generar(pregunta, limite=limite, temperatura=temperatura)
            self._ultima_telemetria_directml = res_d
            self._ultima_metrica_neuronal = {
                "es_inferencia_neuronal": True,
                "tokens_entrada": int(res_d["tokens_entrada"]),
                "tokens_salida": int(res_d["tokens_salida"]),
                "prefill_ms": float(res_d["prefill_ms"]),
                "decode_ms": float(res_d["decode_ms"]),
                "tok_s": float(res_d["decode_tok_s"]),
            }
            return str(res_d["texto"])

        if self.npu_turbo is not None:
            ctx_ef = contexto_largo
            if not ctx_ef and archivo_contexto and Path(archivo_contexto).is_file():
                ctx_ef = Path(archivo_contexto).read_bytes()[:1_048_576].decode("utf-8", errors="ignore")
            res_n = self.npu_turbo.generar(pregunta, limite=limite, contexto_largo=ctx_ef, temperatura=temperatura)
            self._ultima_telemetria_npu = {
                "tokens_entrada": res_n["tokens_entrada"],
                "tokens_salida": res_n["tokens_salida"],
                "prefill_ms": res_n["prefill_ms"],
                "decode_ms": res_n["decode_ms"],
                "decode_tok_s": res_n["decode_tok_s"],
                "total_ms": res_n["total_ms"],
                "prefill_masivo": res_n["prefill_masivo"],
            }
            self._ultima_metrica_neuronal = {
                "es_inferencia_neuronal": True,
                "tokens_entrada": int(res_n["tokens_entrada"]),
                "tokens_salida": int(res_n["tokens_salida"]),
                "prefill_ms": float(res_n["prefill_ms"]),
                "decode_ms": float(res_n["decode_ms"]),
                "tok_s": float(res_n["decode_tok_s"]),
            }
            return str(res_n["texto"])

        if self.cpu_nvme is not None:
            res_c = self.cpu_nvme.generar(
                pregunta, limite=limite, contexto_largo=contexto_largo, archivo_contexto=archivo_contexto,
                temperatura=temperatura,
            )
            self._ultima_telemetria_cpu = {
                "tokens_entrada": res_c["tokens_entrada"],
                "tokens_salida": res_c["tokens_salida"],
                "prefill_ms": res_c["prefill_ms"],
                "decode_ms": res_c["decode_ms"],
                "decode_tok_s": res_c["decode_tok_s"],
                "total_ms": res_c["total_ms"],
                "prefill_masivo": res_c["prefill_masivo"],
            }
            self._ultima_metrica_neuronal = {
                "es_inferencia_neuronal": True,
                "tokens_entrada": int(res_c["tokens_entrada"]),
                "tokens_salida": int(res_c["tokens_salida"]),
                "prefill_ms": float(res_c["prefill_ms"]),
                "decode_ms": float(res_c["decode_ms"]),
                "tok_s": float(res_c["decode_tok_s"]),
            }
            return str(res_c["texto"])

        torch = self._asegurar_torch()
        if self._decodificar_bytes is None:
            from motor.red import decodificar_bytes_seguros

            self._decodificar_bytes = decodificar_bytes_seguros

        prefijo = ("Pregunta: " + pregunta.strip() + "\nTal: ").encode("utf-8")[:4095]
        tokens_entrada = len(prefijo) + 1
        t_pref0 = time.perf_counter()

        assert self.modelo_torch is not None
        with torch.inference_mode():
            tokens = torch.tensor([[BOS, *prefijo]], dtype=torch.long, device=self.torch_device)
            output, h = self.modelo_torch(tokens)
            if self.torch_device.type == "cuda":
                torch.cuda.synchronize()
            t_dec0 = time.perf_counter()
            from motor.red import elegir_token, ruido_gumbel

            buf = []
            for _ in range(limite):
                ultimo = output[:, -1]
                sig = elegir_token(ultimo, ruido_gumbel(tuple(ultimo.shape), temperatura, device=ultimo.device) if temperatura > 0 else None)
                t = int(sig.item())
                if t in (BOS, EOS) or (len(buf) >= 12 and all(x == t for x in buf[-12:])):
                    break
                buf.append(t)
                output, h = self.modelo_torch(sig, h)
            if self.torch_device.type == "cuda":
                torch.cuda.synchronize()
            t_dec1 = time.perf_counter()

        dt_dec = max(1e-6, t_dec1 - t_dec0)
        self._ultima_metrica_neuronal = {
            "es_inferencia_neuronal": True,
            "tokens_entrada": tokens_entrada,
            "tokens_salida": len(buf),
            "prefill_ms": round((t_dec0 - t_pref0) * 1000.0, 2),
            "decode_ms": round(dt_dec * 1000.0, 2),
            "tok_s": round(len(buf) / dt_dec, 1) if buf else 0.0,
        }

        s = self._decodificar_bytes(buf, hasta_limite=limite).strip()
        return s or "La red terminó sin generar una respuesta."

    def analizar_imagen_b64(self, data_url_o_b64: str, nombre: str) -> str:
        if not self.vis_path.is_file():
            return f"[Visión] No se encontró {self.vis_path}"
        self._asegurar_torch()
        from PIL import Image, ImageStat
        from motor.gguf import cargar_tensores_gguf
        from motor.vision import _clasificar_color_rgb, _ejecutar_vit16

        if self.visual_state is None:
            _, self.visual_state = cargar_tensores_gguf(self.vis_path)
        crudo = data_url_o_b64.split(",", 1)[-1]
        raw = base64.b64decode(crudo)
        with Image.open(io.BytesIO(raw)) as im:
            im_rgb = im.convert("RGB").copy()
        rgb = tuple(round(v) for v in ImageStat.Stat(im_rgb).mean[:3])
        color = _clasificar_color_rgb(rgb, self.visual_state)
        vit = _ejecutar_vit16(im_rgb, self.visual_state)
        vit.pop("vector_768", None)
        return (
            f"**{nombre}** (`{im_rgb.width}×{im_rgb.height}`): color promedio **{color}**, "
            f"ViT-16 ({vit.get('bloques', 0)} bloques, foco **{vit.get('zona_foco', 'centro')}**, norma `{vit.get('norma', 0.0)}`)."
        )

    def analizar_audio_b64(self, wav_b64: str) -> str:
        if not self.aud_path.is_file():
            return f"[Audio] No se encontró {self.aud_path}"
        torch = self._asegurar_torch()
        from motor.audio import rasgos
        from motor.gguf import cargar_tensores_gguf

        if self.audio_state is None:
            _, self.audio_state = cargar_tensores_gguf(self.aud_path)
        crudo = wav_b64.split(",", 1)[-1]
        x = torch.from_numpy(rasgos(base64.b64decode(crudo)))
        a = self.audio_state
        p = (a["digitos.2.weight"] @ torch.relu(a["digitos.0.weight"] @ x + a["digitos.0.bias"]) + a["digitos.2.bias"]).softmax(0)
        return (
            f"**Numeral detectado por audio (`mmproj-Tal-Audio.gguf`)**: **{int(p.argmax())}** "
            f"(confianza `{float(p.max()) * 100:.1f}%`)."
            if p.max() > 0.90
            else "El clasificador de audio se abstuvo (señal sin numeral claro 0–9)."
        )

    def _buscar_hibrido(self, consulta: str, k: int = 3) -> list[dict]:
        if not self.banco:
            return []
        torch = self._asegurar_torch()
        self._asegurar_modelo_torch_cpu()
        if self.modelo_torch is None:
            return []
        with torch.inference_mode():
            dev_emb = next(self.modelo_torch.parameters()).device
            if self.indice is None:
                frases = [e["pregunta"] for e in self.banco]
                vecs = []
                for i in range(0, len(frases), 24):
                    lote = [[BOS, *s.casefold().encode("utf8")[:191]] for s in frases[i : i + 24]]
                    w = max(map(len, lote))
                    x = torch.tensor([t + [0] * (w - len(t)) for t in lote], device=dev_emb)
                    sal, _ = self.modelo_torch.recurrente(self.modelo_torch.embedding(x))
                    lens = torch.tensor([len(t) for t in lote], device=dev_emb)
                    mask = torch.arange(w, device=dev_emb)[None, :] < lens[:, None]
                    med = (sal * mask[:, :, None]).sum(1) / lens[:, None]
                    vecs.append(torch.nn.functional.normalize(med.float(), dim=1).cpu())
                self.indice = torch.cat(vecs, dim=0)

            tok = torch.tensor([[BOS, *consulta.casefold().encode("utf8")[:191]]], device=dev_emb)
            q_sal, _ = self.modelo_torch.recurrente(self.modelo_torch.embedding(tok))
            q_vec = torch.nn.functional.normalize(q_sal.mean(dim=1).float(), dim=1).cpu()
            sims, ids = (q_vec @ self.indice.T).topk(min(k, len(self.banco)), dim=1)
            out = []
            for s, idx in zip(sims[0].tolist(), ids[0].tolist()):
                item = dict(self.banco[int(idx)])
                item["similitud"] = round(float(s), 4)
                out.append(item)
            return out

    def atender_turno(self, req: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        modo = str(req.get("modo") or "neuronal").strip().lower()
        mensaje = str(req.get("mensaje") or "").strip()
        contexto_largo = str(req.get("contexto") or "").strip() or None
        archivo_contexto = str(req.get("archivo_contexto") or "").strip() or None
        limite_req = max(32, min(int(req.get("max_tokens") or (220 if modo != "neuronal" else 220)), 16384))
        imagenes = list(req.get("imagenes") or [])
        audio_b64 = str(req.get("audio_wav") or "").strip()
        self._ultima_telemetria_buki: dict[str, Any] | None = None
        self._ultima_telemetria_npu = None
        self._ultima_telemetria_cpu = None
        self._ultima_telemetria_directml = None
        self._ultima_metrica_neuronal = None

        partes_salida: list[str] = []
        fuente = "pesos causales"
        if self.directml is not None:
            fuente_neuronal = "DirectML · GPU DirectX 12 (AMD / Intel / NVIDIA)"
        elif self.buki is not None:
            fuente_neuronal = "Buki.cpp (Vulkan + CUDA Tensor Cores + NVMe mmap)"
        elif self.npu_turbo is not None:
            fuente_neuronal = "NPU Turbo INT4 (Intel AI Boost)"
        elif self.cpu_nvme is not None:
            fuente_neuronal = "CPU Turbo INT8 (10 núcleos + NVMe mmap)"
        else:
            fuente_neuronal = f"pesos causales ({self.dispositivo.upper()})"

        if audio_b64:
            partes_salida.append(self.analizar_audio_b64(audio_b64))
            fuente = "modelo auxiliar"
        for idx, im in enumerate(imagenes[:4]):
            data_url = im.get("dataUrl") if isinstance(im, dict) else str(im)
            nombre = im.get("nombre", f"Imagen {idx+1}") if isinstance(im, dict) else f"Imagen {idx+1}"
            if data_url:
                partes_salida.append(self.analizar_imagen_b64(data_url, nombre))
                fuente = "modelo auxiliar"

        respuesta_aprendida = None
        if (mensaje and not imagenes and not audio_b64 and not contexto_largo and not archivo_contexto
                and not mensaje.startswith("/") and not re.match(r"^\w+\(", mensaje)):
            respuesta_aprendida = self.lecciones.responder(mensaje)
        resp_texto = None
        resultado_sandbox: dict[str, Any] | None = None
        graficas: list[str] = []
        manejo_mate: dict[str, Any] | None = None
        fuente_mate = "Motor matemático exacto (SymPy)"
        if respuesta_aprendida is None and mensaje and not imagenes and not audio_b64:
            # Motor matemático exacto (SymPy): aritmética, álgebra, cálculo, Laplace, Fourier y gráficas.
            try:
                from motor.matematicas import parece_matematica

                if parece_matematica(mensaje):
                    manejo_mate = self.mate.resolver(mensaje)

                def sin_entender(r: dict[str, Any] | None) -> bool:
                    return not r or not r.get("texto") or str(r["texto"]).startswith("No logré entender")

                # Tal decide: si el filtro no la reconoció o el motor no la entendió, Tal la reescribe
                if sin_entender(manejo_mate) and not re.match(r"^\s*(/|\w+\()", mensaje) and len(mensaje) <= 400:
                    q_tal = self.planificar_mate(mensaje)
                    if q_tal:
                        r_tal = self.mate.resolver("/mate " + q_tal)
                        if not sin_entender(r_tal):
                            r_tal["texto"] = f"*Entendí:* `{q_tal}`\n\n" + str(r_tal["texto"])
                            manejo_mate = r_tal
                            fuente_mate = "Tal (compilador v4) + Motor matemático exacto (SymPy)"
            except Exception:  # noqa: BLE001
                manejo_mate = None
        if respuesta_aprendida is None and (not manejo_mate) and mensaje and re.search(
            r"\b(?:puedes|sabes|podrias|eres capaz de|se puede)\b.{0,30}\b(?:multiplicar|sumar|restar|dividir|calcular|matematicas|mate|derivar|"
            r"integrar|graficar|resolver ecuaciones|algebra|laplace|fourier|raices|hacer cuentas|operaciones)\b", canon(mensaje)):
            ejemplos = ("`23 x 232 x 14`, `raíz cúbica de -27`, `deriva x^3 sen(x)`, `integral de e^-x de 0 a infinito`, "
                        "`resuelve x^2 - 5x + 6 = 0`, `transformada de laplace de t^2`, `serie de fourier de x` o `grafica tan(x)`")
            manejo_mate = {"texto": self.elegir_variante([
                f"¡Claro que sí! Las cuentas las hago con un motor matemático exacto, así que no adivino. Escríbeme, por ejemplo: {ejemplos}.",
                f"Sí puedo, y exacto: no las calculo de memoria, uso el motor matemático de Matick. Prueba con {ejemplos}.",
                f"¡Por supuesto! Multiplico, divido, saco raíces, derivo, integro, resuelvo ecuaciones y grafico. Algunos ejemplos: {ejemplos}.",
                f"Sí. Para que nunca me equivoque, las operaciones las resuelve un motor exacto y yo te las explico. Mándame algo como {ejemplos}.",
            ]), "graficas": []}
            fuente_mate = "Tal (capacidades)"
        if respuesta_aprendida is not None:
            resp_texto = respuesta_aprendida
            fuente = "Tal · lección entrenada en CPU"
            self._ultima_metrica_neuronal = self.lecciones.metricas
        elif manejo_mate and manejo_mate.get("texto"):
            resp_texto = str(manejo_mate["texto"])
            graficas = [g for g in (manejo_mate.get("graficas") or []) if isinstance(g, str) and g.startswith("data:image/png;base64,")]
            fuente = fuente_mate
        elif mensaje and not imagenes and not audio_b64 and (manejo_pc := self.manejar_accion_pc(mensaje)) is not None:
            resp_texto, fuente = manejo_pc
        elif mensaje:
            # Sandbox de Tal en español mexicano: Leer(), Buscar(), Crear(), Editar(), Ejecutar(), /sandbox, /indexar
            manejo_sb = self.sandbox.intentar_manejar_mensaje(mensaje)
            if manejo_sb is not None:
                resp_texto, resultado_sandbox = manejo_sb
                fuente = "Sandbox Tal · EmbeddingGemma 2"
            else:
                plano = canon(mensaje)
                if modo == "neuronal":
                    # Modo Tal directo: si pregunta identidad básica o herramientas explícitas (/...) resolver o generar en el acelerador real
                    if mensaje.startswith("/calcular "):
                        resp_texto = f"[Cálculo exacto] {calculo(mensaje[10:].strip())}"
                        fuente = "herramienta determinista"
                    elif mensaje.startswith("/verificar "):
                        resp_texto = verificar(mensaje[11:].strip())
                        fuente = "herramienta determinista"
                    elif mensaje.startswith("/decidir "):
                        resp_texto = "[Criterios declarados] " + decision(mensaje[9:].strip())
                        fuente = "herramienta determinista"
                    else:
                        resp_texto = self.generar_neuronal(
                            mensaje, limite=limite_req, contexto_largo=contexto_largo, archivo_contexto=archivo_contexto,
                        )
                        fuente = fuente_neuronal
                else:
                    # Modo "chat" (Tal + Memoria + Visión) o "codigo" (Tal Code)
                    if re.fullmatch(r"(?:quien (?:te creo|es tu creador|creo a tal)|como se llama tu creador)", plano):
                        resp_texto, fuente = self.elegir_variante([
                            "Morlet es mi creador.", "Me creó Morlet.", "Mi creador es Morlet, de principio a fin.",
                            "Fue Morlet. Él diseñó mi red y me entrena en su PC.", "Morlet. Todo lo que sé me lo enseñó él.",
                            "Tú, Morlet. Por eso te hablo de tú.",
                        ]), "herramienta determinista"
                    elif plano in ("como te llamas", "quien eres", "cual es tu nombre"):
                        resp_texto, fuente = self.elegir_variante([
                            "Me llamo Tal. Mi creador es Morlet.", "Soy Tal, la IA que creó Morlet.",
                            "Aquí Tal. Me creaste tú, Morlet, y vivo dentro de Matick.",
                            "Tal, para servirte. Mi creador es Morlet.", "Soy Tal: rápido, en español de México y hecho por Morlet.",
                            "Me llamo Tal y corro en tu PC. Morlet me creó.",
                        ]), "herramienta determinista"
                    else:
                        r_turno = self.sesion.actualizar_y_responder(mensaje)
                        if r_turno is not None:
                            resp_texto, fuente = r_turno, "herramienta determinista"
                        else:
                            for fn in (resolver_comparaciones_transitivas, resolver_decision_natural, resolver_aritmetica_natural, resolver_idioma_y_codigo_turno):
                                r = fn(mensaje)
                                if r is not None:
                                    resp_texto, fuente = r, "herramienta determinista"
                                    break
                        if resp_texto is None:
                            if (contexto_largo or archivo_contexto) and (self.buki is not None or self.npu_turbo is not None or self.cpu_nvme is not None):
                                resp_texto = self.generar_neuronal(
                                    mensaje, limite=limite_req, contexto_largo=contexto_largo, archivo_contexto=archivo_contexto,
                                )
                                fuente = fuente_neuronal
                            else:
                                hits = self._buscar_hibrido(mensaje, k=1)
                                # La frase guardada sólo se usa si no la dijo hace poco; si no, Tal la redacta de nuevo
                                if hits and hits[0]["similitud"] >= 0.88 and self._clave_respuesta(hits[0]["respuesta"]) not in self._recientes:
                                    self._recientes.append(self._clave_respuesta(hits[0]["respuesta"]))
                                    resp_texto = hits[0]["respuesta"]
                                    fuente = "recuperador + pesos"
                                else:
                                    resp_texto = self.generar_neuronal(
                                        mensaje, limite=limite_req, contexto_largo=contexto_largo, archivo_contexto=archivo_contexto,
                                    )
                                    fuente = fuente_neuronal

        if resp_texto:
            partes_salida.append(resp_texto)
            if mensaje:
                self.turnos.append((mensaje, resp_texto))
                self.turnos = self.turnos[-8:]

        lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        respuesta_final = "\n\n".join(partes_salida) or "Listo."
        contexto_sesion_tokens = sum(len(p.encode("utf-8")) + len(r.encode("utf-8")) for p, r in self.turnos)

        if self._ultima_metrica_neuronal is not None:
            m_neu = self._ultima_metrica_neuronal
            tok_in = int(m_neu["tokens_entrada"])
            tok_out = int(m_neu["tokens_salida"])
            tok_tot = tok_in + tok_out
            metricas = {
                "es_inferencia_neuronal": True,
                "tokens_entrada": tok_in,
                "tokens_salida": tok_out,
                "tokens_total_turno": tok_tot,
                "prefill_ms": float(m_neu["prefill_ms"]),
                "decode_ms": float(m_neu["decode_ms"]),
                "tok_s": float(m_neu["tok_s"]),
                "contexto_usado_tokens": max(contexto_sesion_tokens, tok_tot),
                "contexto_max_tokens": self.contexto_max_tokens,
                "unidad": "tokens UTF-8",
            }
        else:
            tok_in = len(mensaje.encode("utf-8"))
            tok_out = len(respuesta_final.encode("utf-8"))
            tok_tot = tok_in + tok_out
            metricas = {
                "es_inferencia_neuronal": False,
                "tokens_entrada": tok_in,
                "tokens_salida": tok_out,
                "tokens_total_turno": tok_tot,
                "prefill_ms": 0.0,
                "decode_ms": lat_ms,
                "tok_s": 0.0,
                "contexto_usado_tokens": max(contexto_sesion_tokens, tok_tot),
                "contexto_max_tokens": self.contexto_max_tokens,
                "unidad": "tokens UTF-8",
            }

        salida_dict: dict[str, Any] = {
            "ok": True,
            "respuesta": respuesta_final,
            "dispositivo": "cpu" if respuesta_aprendida is not None else self.dispositivo,
            "hardware_nombre": "Tal personalizado" if respuesta_aprendida is not None else self.hardware_nombre,
            "fuente": fuente,
            "latencia_ms": lat_ms,
            "metricas": metricas,
        }
        if self._ultima_telemetria_buki is not None:
            salida_dict["buki"] = self._ultima_telemetria_buki
        if self._ultima_telemetria_npu is not None:
            salida_dict["npu"] = self._ultima_telemetria_npu
        if self._ultima_telemetria_cpu is not None:
            salida_dict["cpu_nvme"] = self._ultima_telemetria_cpu
        if self._ultima_telemetria_directml is not None:
            salida_dict["directml"] = self._ultima_telemetria_directml
        if resultado_sandbox is not None:
            salida_dict["sandbox"] = resultado_sandbox
        if graficas:
            salida_dict["graficas"] = graficas[:4]
        return salida_dict

    @property
    def sandbox(self) -> Any:
        if self._sandbox is None:
            from motor.sandbox_tal import SandboxTal

            self._sandbox = SandboxTal()
        return self._sandbox

    def cerrar(self) -> None:
        try:
            self.mate.cerrar()
        except Exception:
            pass
        if self._sandbox is not None and getattr(self._sandbox, "_buscador", None) is not None:
            try:
                self._sandbox._buscador.motor.detener()
            except Exception:
                pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dispositivo", default="cpu", choices=["pc", "retro", "gpu", "buki", "vulkan", "npu", "cpu"])
    args = parser.parse_args()

    motor = MotorTalMatick(args.dispositivo)
    print(
        json.dumps(
            {
                "ready": True,
                "dispositivo": motor.dispositivo,
                "hardware_nombre": motor.hardware_nombre,
                "parametros": motor.parametros,
                "carga_ms": motor.carga_ms,
                "sha256_tal": str(motor.identidad_tal["sha256"])[:12],
                "pid": os.getpid(),
                "buki_activo": motor.buki is not None,
                "npu_turbo_activo": motor.npu_turbo is not None,
                "cpu_nvme_activo": motor.cpu_nvme is not None,
                "sandbox_activo": True,
                "permisos_tal": ["Leer()", "Buscar()", "Crear()", "Editar()", "Ejecutar()"],
                "contexto_max_tokens": motor.contexto_max_tokens,
                "nvme": motor.buki.nvme if motor.buki is not None else (motor.cpu_nvme.nvme if motor.cpu_nvme is not None else None),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )

    try:
        for linea in sys.stdin:
            ln = linea.strip()
            if not ln:
                continue
            try:
                req = json.loads(ln)
                cmd = str(req.get("cmd") or "chat").lower()
                if cmd == "salir":
                    break
                if cmd == "benchmark_buki":
                    if motor.buki is None:
                        resp = {"ok": False, "error": "Buki.cpp solo corre cuando el motor está cargado en GPU."}
                    else:
                        resp = {"ok": True, "benchmark": motor.buki.benchmark_1m()}
                elif cmd == "lecciones":
                    if req.get("accion") == "listar":
                        resp = {"ok": True, "lecciones": motor.lecciones.listar()}
                    elif req.get("accion") in ("retirar", "reactivar"):
                        resp = {"ok": True, **motor.lecciones.cambiar_estado_futuro_entrenamiento(
                            req.get("id"), req.get("accion") == "retirar")}
                    elif req.get("accion") == "entrenar":
                        pregunta = req.get("pregunta")
                        if isinstance(pregunta, str) and re.match(r"^\s*(?:/|\w+\()", pregunta):
                            raise ValueError("Escribe una pregunta en palabras. Los comandos se ejecutan como herramientas.")
                        resp = {"ok": True, **motor.lecciones.entrenar(pregunta, req.get("respuesta"))}
                    elif req.get("accion") == "entrenar_lote":
                        ejemplos = req.get("ejemplos")
                        if not isinstance(ejemplos, list):
                            raise ValueError("No se recibió una lista de ejemplos válida.")
                        for item in ejemplos:
                            pregunta = item.get("pregunta") if isinstance(item, dict) else None
                            if isinstance(pregunta, str) and re.match(r"^\s*(?:/|\w+\()", pregunta):
                                raise ValueError("Las preguntas del archivo deben ser ejemplos en palabras, no comandos.")
                        resp = motor.lecciones.entrenar_lote(ejemplos)
                    elif req.get("accion") == "exportar_respaldo":
                        ruta = req.get("ruta")
                        if not isinstance(ruta, str) or not ruta.strip():
                            raise ValueError("Elige dónde crear el archivo de respaldo.")
                        resp = {"ok": True, **motor.lecciones.exportar_respaldo(ruta)}
                    elif req.get("accion") == "restaurar_respaldo":
                        ruta = req.get("ruta")
                        if not isinstance(ruta, str) or not ruta.strip():
                            raise ValueError("Selecciona un archivo .talbackup.")
                        resp = {"ok": True, **motor.lecciones.restaurar_respaldo(ruta)}
                    else:
                        raise ValueError("Elige una acción del taller.")
                    try:
                        from motor.bitacora import registrar_lecciones
                        registrar_lecciones(motor.lecciones.db, Path(os.getenv("MATICK_BITACORA") or ROOT / "BITACORA.md"))
                    except (OSError, sqlite3.Error):
                        resp["aviso_bitacora"] = "La actualización de la bitácora quedó pendiente. Se reintentará al abrir el taller."
                elif cmd == "sandbox":
                    resp = motor.sandbox.ejecutar_accion_json(req)
                elif cmd == "embedding_indexar":
                    carpetas = req.get("carpetas") or motor.sandbox.politica.get("carpetas_rapidas_pc", [])
                    resp = motor.sandbox.buscador.indexar_carpetas(
                        carpetas, max_archivos=int(req.get("max_archivos") or 400),
                    )
                elif cmd == "embedding_buscar":
                    resp = motor.sandbox.buscador.buscar(
                        consulta=str(req.get("consulta") or ""),
                        imagen_ruta=req.get("imagen_ruta"),
                        tipo=str(req.get("tipo") or "todos"),
                        carpeta=req.get("carpeta"),
                        limite=int(req.get("limite") or 10),
                    )
                elif cmd == "embedding_estado":
                    resp = {"ok": True, "embedding_gemma2": motor.sandbox.buscador.estadisticas()}
                elif cmd == "estado":
                    resp = {
                        "ok": True,
                        "dispositivo": motor.dispositivo,
                        "hardware_nombre": motor.hardware_nombre,
                        "parametros": motor.parametros,
                        "carga_ms": motor.carga_ms,
                        "pid": os.getpid(),
                        "buki_activo": motor.buki is not None,
                        "npu_turbo_activo": motor.npu_turbo is not None,
                        "cpu_nvme_activo": motor.cpu_nvme is not None,
                        "sandbox_activo": True,
                        "permisos_tal": ["Leer()", "Buscar()", "Crear()", "Editar()", "Ejecutar()"],
                        "contexto_max_tokens": motor.contexto_max_tokens,
                        "vulkan": motor.buki.vulkan if motor.buki is not None else None,
                        "nvme": motor.buki.nvme if motor.buki is not None else (motor.cpu_nvme.nvme if motor.cpu_nvme is not None else None),
                        "carga_gguf_nvme_dma": motor.buki.stats_carga_dma if motor.buki is not None else None,
                        "carga_nvme_mmap": motor.cpu_nvme.stats_carga_nvme if motor.cpu_nvme is not None else None,
                        "cache_nvme": motor.buki.cache_nvme.estadisticas() if motor.buki is not None else (motor.cpu_nvme.cache_nvme.estadisticas() if motor.cpu_nvme is not None else None),
                        "sandbox": motor.sandbox.estado(),
                    }
                else:
                    resp = motor.atender_turno(req)
            except Exception as exc:
                resp = {"ok": False, "error": str(exc)}
            print(json.dumps(resp, ensure_ascii=False), flush=True)
    finally:
        motor.cerrar()


if __name__ == "__main__":
    main()
