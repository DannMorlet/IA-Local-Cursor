"""Worker GPU bajo demanda para Matick Música Studio (corre en runtime\\musica-ia, Python 3.12 + CUDA 12.8).

Protocolo:
- Lee un objeto JSON por línea en stdin (`{"id": 1, "cmd": "...", ...}`).
- Escribe exactamente un objeto JSON por línea en stdout (`{"id": 1, "ok": true, ...}`).
- Todo log de PyTorch / ACE-Step / Qwen3-TTS / Demucs se redirige a stderr para no contaminar stdout.

Gestión estricta de VRAM (8 GB RTX 5060):
- Solo un motor pesado vive en GPU a la vez: ACE-Step 1.5 (con offload a CPU), Qwen3-TTS o Demucs.
- Al cambiar de motor se vacía el anterior con `gc.collect()` y `torch.cuda.empty_cache()`.
"""
from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

# Asegurar que stdout real sea exclusivo del protocolo JSONL
_PROTO_OUT = sys.stdout
sys.stdout = sys.stderr

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("ACESTEP_DISABLE_TQDM", "1")

RAIZ = Path(__file__).resolve().parents[3]
REPO_ACESTEP = RAIZ / "tools" / "musica-ia" / "ACE-Step-1.5"
MODELOS_DIR = RAIZ / "modelos" / "musica-ia"
CKPT_ACESTEP = MODELOS_DIR / "acestep"
DIR_QWEN_TTS = MODELOS_DIR / "qwen-tts"
DIR_DEMUCS = MODELOS_DIR / "demucs"
FFMPEG_BIN = RAIZ / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"

os.environ["ACESTEP_CHECKPOINTS_DIR"] = str(CKPT_ACESTEP)
os.environ["TORCH_HOME"] = str(DIR_DEMUCS)
os.environ["HF_HOME"] = str(MODELOS_DIR / "hf-cache")
if FFMPEG_BIN.parent.is_dir():
    os.environ["PATH"] = str(FFMPEG_BIN.parent) + os.pathsep + os.environ.get("PATH", "")

if str(REPO_ACESTEP) not in sys.path:
    sys.path.insert(0, str(REPO_ACESTEP))


def _emitir(payload: dict[str, Any]) -> None:
    _PROTO_OUT.write(json.dumps(payload, ensure_ascii=False) + "\n")
    _PROTO_OUT.flush()


def _progreso(req_id: Any, fase: str, porcentaje: int = 0) -> None:
    _emitir({"id": req_id, "evento": "progreso", "fase": fase, "porcentaje": int(porcentaje)})


class EstadoWorker:
    def __init__(self) -> None:
        self.dit_handler: Any = None
        self.dit_modelo: str = ""
        self.dit_dispositivo: str = ""
        self.llm_handler: Any = None
        self.llm_modelo: str = ""
        self.qwen_tts_model: Any = None
        self.qwen_tts_id: str = ""
        self.demucs_model: Any = None
        self.demucs_nombre: str = ""

    def limpiar_gpu(self, mantener: str = "") -> None:
        """Libera VRAM de los motores que no coinciden con `mantener`."""
        import torch

        if mantener != "acestep":
            if self.llm_handler is not None:
                try:
                    self.llm_handler.unload()
                except Exception:
                    pass
                self.llm_handler = None
                self.llm_modelo = ""
            if self.dit_handler is not None:
                for attr in ("model", "vae", "text_encoder", "text_tokenizer", "silence_latent"):
                    if hasattr(self.dit_handler, attr):
                        try:
                            setattr(self.dit_handler, attr, None)
                        except Exception:
                            pass
                self.dit_handler = None
                self.dit_modelo = ""

        if mantener != "qwen_tts" and self.qwen_tts_model is not None:
            self.qwen_tts_model = None
            self.qwen_tts_id = ""

        if mantener != "demucs" and self.demucs_model is not None:
            self.demucs_model = None
            self.demucs_nombre = ""

        gc.collect()
        if torch.cuda.is_available():
            try:
                torch.cuda.synchronize()
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
            except Exception:
                pass

    def vram_info(self) -> dict[str, Any]:
        import torch

        if not torch.cuda.is_available():
            return {"cuda": False, "gpu": "CPU", "total_gb": 0.0, "libre_gb": 0.0, "usada_gb": 0.0}
        libre, total = torch.cuda.mem_get_info(0)
        return {
            "cuda": True,
            "gpu": torch.cuda.get_device_name(0),
            "capability": list(torch.cuda.get_device_capability(0)),
            "total_gb": round(total / (1024 ** 3), 2),
            "libre_gb": round(libre / (1024 ** 3), 2),
            "usada_gb": round((total - libre) / (1024 ** 3), 2),
        }

    def modelos_disponibles(self) -> dict[str, Any]:
        acestep_items = {}
        for nombre in (
            "acestep-v15-turbo",
            "acestep-v15-base",
            "acestep-5Hz-lm-0.6B",
            "acestep-5Hz-lm-1.7B",
            "vae",
            "Qwen3-Embedding-0.6B",
        ):
            p = CKPT_ACESTEP / nombre
            acestep_items[nombre] = p.is_dir() and any(p.glob("*.safetensors"))

        qwen_items = {}
        for clave, sub in (
            ("voice_design", "Qwen3-TTS-12Hz-1.7B-VoiceDesign"),
            ("voice_clone", "Qwen3-TTS-12Hz-0.6B-Base"),
        ):
            p = DIR_QWEN_TTS / sub
            qwen_items[clave] = p.is_dir() and any(p.glob("*.safetensors"))

        demucs_archivos = list(DIR_DEMUCS.rglob("*.th")) if DIR_DEMUCS.is_dir() else []
        hf_demucs = list((MODELOS_DIR / "hf-cache").glob("hub/models--*HTDemucs*")) if (MODELOS_DIR / "hf-cache").is_dir() else []
        return {
            "acestep": acestep_items,
            "acestep_listo": bool(
                acestep_items.get("vae")
                and acestep_items.get("Qwen3-Embedding-0.6B")
                and (acestep_items.get("acestep-v15-turbo") or acestep_items.get("acestep-v15-base"))
            ),
            "acestep_base_listo": bool(acestep_items.get("acestep-v15-base")),
            "qwen_tts": qwen_items,
            "qwen_tts_listo": any(qwen_items.values()),
            "demucs_pesos": len(demucs_archivos) + len(hf_demucs),
            "cargado": {
                "dit": self.dit_modelo,
                "lm": self.llm_modelo,
                "qwen_tts": self.qwen_tts_id,
                "demucs": self.demucs_nombre,
            },
        }

    # ------------------------------------------------------------------ ACE-Step 1.5
    def _asegurar_acestep(self, req_id: Any, modelo_dit: str, usar_lm: bool) -> tuple[Any, Any]:
        import torch
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler

        self.limpiar_gpu(mantener="acestep")

        if modelo_dit == "base" and not (CKPT_ACESTEP / "acestep-v15-base").is_dir():
            modelo_dit = "turbo"
        ckpt_dit = "acestep-v15-base" if modelo_dit == "base" else "acestep-v15-turbo"
        if not (CKPT_ACESTEP / ckpt_dit).is_dir():
            raise RuntimeError(f"No está instalado el checkpoint {ckpt_dit} en {CKPT_ACESTEP}.")

        libre, total = torch.cuda.mem_get_info(0) if torch.cuda.is_available() else (0, 0)
        dispositivo = (self.dit_dispositivo if self.dit_handler is not None and self.dit_modelo == ckpt_dit
                       else ("cuda" if libre >= 4600 * 1024**2 else "cpu"))
        offload_cpu = dispositivo == "cuda" and total < 15 * 1024**3
        offload_dit = offload_cpu and total <= 9.5 * 1024**3

        if self.dit_handler is None or self.dit_modelo != ckpt_dit:
            if self.dit_handler is not None:
                self.limpiar_gpu(mantener="")
            _progreso(req_id, f"Cargando {ckpt_dit} en {dispositivo.upper()}…", 18)
            dit = AceStepHandler()
            msg, ok = dit.initialize_service(
                project_root=str(REPO_ACESTEP),
                config_path=ckpt_dit,
                device=dispositivo,
                use_flash_attention=False,
                compile_model=False,
                offload_to_cpu=offload_cpu,
                offload_dit_to_cpu=offload_dit,
                use_mlx_dit=False,
            )
            if not ok:
                raise RuntimeError(f"Error al cargar ACE-Step DiT ({ckpt_dit}): {msg}")
            self.dit_handler = dit
            self.dit_modelo = ckpt_dit
            self.dit_dispositivo = dispositivo

        if usar_lm:
            lm_cands = [
                n for n in ("acestep-5Hz-lm-1.7B", "acestep-5Hz-lm-0.6B")
                if (CKPT_ACESTEP / n).is_dir() and any((CKPT_ACESTEP / n).glob("*.safetensors"))
            ]
            if not lm_cands:
                usar_lm = False
            elif self.llm_handler is None or self.llm_modelo not in lm_cands or self.llm_modelo != lm_cands[0]:
                lm_cargado = False
                ultimo_msg = ""
                for lm_pref in lm_cands:
                    if self.llm_handler is not None and self.llm_modelo == lm_pref:
                        lm_cargado = True
                        break
                    if self.llm_handler is not None:
                        try:
                            self.llm_handler.unload()
                        except Exception:
                            pass
                        self.llm_handler = None
                        self.llm_modelo = ""
                    _progreso(req_id, f"Cargando planificador musical {lm_pref}…", 32)
                    lm = LLMHandler()
                    msg_lm, ok_lm = lm.initialize(
                        checkpoint_dir=str(CKPT_ACESTEP),
                        lm_model_path=lm_pref,
                        backend="pt",
                        device=dispositivo,
                        offload_to_cpu=offload_cpu,
                        dtype=None,
                    )
                    if ok_lm:
                        self.llm_handler = lm
                        self.llm_modelo = lm_pref
                        lm_cargado = True
                        break
                    ultimo_msg = str(msg_lm)
                    sys.stderr.write(f"[musica_worker] {lm_pref} no inicializó ({ultimo_msg}); probando respaldo…\n")
                if not lm_cargado:
                    sys.stderr.write(f"[musica_worker] Aviso LM 5Hz desactivado: {ultimo_msg}\n")
                    self.llm_handler = None
                    self.llm_modelo = ""
        else:
            if self.llm_handler is not None:
                try:
                    self.llm_handler.unload()
                except Exception:
                    pass
                self.llm_handler = None
                self.llm_modelo = ""

        return self.dit_handler, self.llm_handler

    def generar_cancion(self, req_id: Any, args: dict[str, Any]) -> dict[str, Any]:
        from acestep.constants import TASK_INSTRUCTIONS
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        task_type = str(args.get("task_type") or "text2music").strip().lower()
        if task_type not in {"text2music", "cover", "lego", "complete", "repaint", "extract"}:
            task_type = "text2music"

        # lego / complete / extract requieren el modelo base
        modelo_req = str(args.get("modelo_dit") or "auto").strip().lower()
        if task_type in {"lego", "complete", "extract"}:
            modelo_dit = "base"
        elif modelo_req in {"turbo", "base"}:
            modelo_dit = modelo_req
        else:
            modelo_dit = "turbo"

        direct_task = task_type in {"cover", "repaint", "extract", "complete", "lego"}
        thinking_req = bool(args.get("thinking", True)) and not direct_task
        dit, lm = self._asegurar_acestep(req_id, modelo_dit, usar_lm=thinking_req)
        thinking = bool(thinking_req and lm is not None and getattr(lm, "llm_initialized", False))

        # Construir instrucción exacta para tareas especiales
        track_name = str(args.get("track_name") or "").strip().lower()
        track_classes = str(args.get("track_classes") or "").strip()
        if task_type == "lego":
            instruction = (
                TASK_INSTRUCTIONS["lego"].format(TRACK_NAME=track_name.upper() if track_name else "VOCALS")
                if track_name
                else TASK_INSTRUCTIONS["lego_default"]
            )
        elif task_type == "extract":
            instruction = (
                TASK_INSTRUCTIONS["extract"].format(TRACK_NAME=track_name.upper() if track_name else "VOCALS")
                if track_name
                else TASK_INSTRUCTIONS["extract_default"]
            )
        elif task_type == "complete":
            instruction = (
                TASK_INSTRUCTIONS["complete"].format(TRACK_CLASSES=track_classes)
                if track_classes
                else TASK_INSTRUCTIONS["complete_default"]
            )
        else:
            instruction = TASK_INSTRUCTIONS.get(task_type, TASK_INSTRUCTIONS["text2music"])

        es_turbo = self.dit_modelo == "acestep-v15-turbo"
        steps_def = 8 if es_turbo else 48
        steps = int(args.get("inference_steps") or steps_def)
        steps = max(4, min(100, steps))
        guidance = float(args.get("guidance_scale") or (1.0 if es_turbo else 7.0))
        shift = float(args.get("shift") or 3.0)
        use_adg = bool(args.get("use_adg", not es_turbo))
        infer_method = str(args.get("infer_method") or "ode").strip().lower()
        if infer_method not in {"ode", "sde"}:
            infer_method = "ode"
        lm_temp = float(args.get("lm_temperature") or 0.85)
        lm_cfg = float(args.get("lm_cfg_scale") or 2.0)

        instrumental = bool(args.get("instrumental", False))
        lyrics = str(args.get("lyrics") or "").strip()
        if instrumental or not lyrics:
            if instrumental:
                lyrics = "[Instrumental]"
        vocal_lang = str(args.get("vocal_language") or ("unknown" if instrumental else "es")).strip().lower()
        caption = str(args.get("caption") or "Modern melodic song with rich production").strip()

        bpm_val = args.get("bpm")
        bpm = int(bpm_val) if bpm_val not in (None, "", 0, "auto") else None
        if bpm is not None:
            bpm = max(30, min(300, bpm))

        duration_val = args.get("duration")
        duration = float(duration_val) if duration_val not in (None, "", 0, "auto") else 60.0
        if duration > 0:
            duration = max(10.0, min(300.0, duration))

        src_audio = str(args.get("src_audio") or "").strip() or None
        reference_audio = str(args.get("reference_audio") or "").strip() or None
        if src_audio and not Path(src_audio).is_file():
            raise FileNotFoundError(f"Audio base no encontrado: {src_audio}")
        if reference_audio and not Path(reference_audio).is_file():
            raise FileNotFoundError(f"Audio de referencia no encontrado: {reference_audio}")

        cover_strength = float(args.get("audio_cover_strength") if args.get("audio_cover_strength") is not None else 0.85)
        cover_strength = max(0.05, min(1.0, cover_strength))
        cover_noise = float(args.get("cover_noise_strength") or 0.0)
        cover_noise = max(0.0, min(1.0, cover_noise))

        repaint_start = float(args.get("repainting_start") or 0.0)
        repaint_end = float(args.get("repainting_end") if args.get("repainting_end") is not None else -1.0)
        seed = int(args.get("seed") if args.get("seed") is not None else -1)
        batch_size = max(1, min(2, int(args.get("batch_size") or 1)))
        save_dir = Path(str(args.get("save_dir") or (RAIZ / "datos" / "musica" / "canciones")))
        save_dir.mkdir(parents=True, exist_ok=True)
        audio_format = str(args.get("audio_format") or "wav").strip().lower()
        if audio_format not in {"wav", "mp3", "flac"}:
            audio_format = "wav"

        params = GenerationParams(
            task_type=task_type,
            instruction=instruction,
            caption=caption,
            lyrics=lyrics,
            instrumental=instrumental,
            vocal_language=vocal_lang,
            bpm=bpm,
            keyscale=str(args.get("keyscale") or "").strip(),
            timesignature=str(args.get("timesignature") or "").strip(),
            duration=duration,
            inference_steps=steps,
            guidance_scale=guidance,
            use_adg=use_adg,
            shift=shift,
            infer_method=infer_method,
            seed=seed,
            src_audio=None,
            reference_audio=None,
            audio_cover_strength=cover_strength,
            cover_noise_strength=cover_noise,
            repainting_start=repaint_start,
            repainting_end=repaint_end,
            thinking=thinking,
            lm_temperature=lm_temp,
            lm_cfg_scale=lm_cfg,
            use_cot_metas=thinking and (bpm is None),
            use_cot_caption=thinking,
            use_cot_language=thinking and (vocal_lang in {"", "unknown", "auto"}),
            enable_normalization=True,
            normalization_db=-1.0,
        )
        config = GenerationConfig(
            batch_size=batch_size,
            use_random_seed=(seed < 0),
            seeds=None if seed < 0 else [seed + i for i in range(batch_size)],
            audio_format=audio_format,
        )

        with tempfile.TemporaryDirectory(prefix="matick-acestep-audio-") as carpeta:
            for campo, fuente in (("src_audio", src_audio), ("reference_audio", reference_audio)):
                if fuente:
                    _progreso(req_id, f"FFmpeg está preparando {Path(fuente).name} para ACE-Step", 36)
                    copia = Path(carpeta) / f"{campo}.wav"
                    _convertir_con_ffmpeg(Path(fuente), copia, sr=48000, channels=2, max_seconds=300)
                    setattr(params, campo, str(copia))
            _progreso(req_id, f"Sintetizando con {self.dit_modelo} en {self.dit_dispositivo.upper()}…", 52)
            t0 = time.perf_counter()
            res = generate_music(dit, lm, params=params, config=config, save_dir=str(save_dir))
        elapsed = round(time.perf_counter() - t0, 2)
        if not res.success or not res.audios:
            raise RuntimeError(res.error or res.status_message or "ACE-Step no generó audio.")

        _progreso(req_id, "Finalizando pistas de audio…", 92)
        salidas = []
        for idx, item in enumerate(res.audios):
            ruta_p = str(item.get("path") or "").strip()
            if not ruta_p or not Path(ruta_p).is_file():
                continue
            dur_real = _duracion_archivo(Path(ruta_p))
            salidas.append({
                "indice": idx,
                "ruta": ruta_p,
                "duracion_s": dur_real,
                "seed": item.get("params", {}).get("seed") if isinstance(item.get("params"), dict) else None,
                "sample_rate": int(item.get("sample_rate") or 48000),
            })

        if not salidas:
            raise RuntimeError("No se encontraron archivos de salida válidos tras la generación.")

        return {
            "audios": salidas,
            "modelo_dit": self.dit_modelo,
            "modelo_lm": self.llm_modelo if thinking else "",
            "dispositivo": self.dit_dispositivo,
            "task_type": task_type,
            "duracion_gen_s": elapsed,
            "status_message": str(res.status_message or ""),
        }

    # ------------------------------------------------------------------ Demucs Stems
    def separar_stems(self, req_id: Any, args: dict[str, Any]) -> dict[str, Any]:
        import soundfile as sf
        import torch
        from demucs.apply import apply_model
        from demucs.pretrained import get_model

        audio_path = Path(str(args.get("ruta") or "")).resolve()
        if not audio_path.is_file():
            raise FileNotFoundError(f"Archivo no encontrado: {audio_path}")

        modelo_nombre = str(args.get("modelo") or "htdemucs_6s").strip()
        if modelo_nombre not in {"htdemucs", "htdemucs_ft", "htdemucs_6s"}:
            modelo_nombre = "htdemucs_6s"

        salida_dir = Path(str(args.get("salida_dir") or (RAIZ / "datos" / "musica" / "stems" / f"stems-{int(time.time())}")))
        salida_dir.mkdir(parents=True, exist_ok=True)

        self.limpiar_gpu(mantener="demucs")
        device = "cuda" if torch.cuda.is_available() else "cpu"

        if self.demucs_model is None or self.demucs_nombre != modelo_nombre:
            _progreso(req_id, f"Cargando separador Demucs ({modelo_nombre})…", 20)
            m = get_model(modelo_nombre)
            m.to(device)
            m.eval()
            self.demucs_model = m
            self.demucs_nombre = modelo_nombre

        _progreso(req_id, "Decodificando audio para separación multipista…", 35)
        wav_np, sr = _cargar_audio_pcm_estandar(audio_path, target_sr=self.demucs_model.samplerate, channels=self.demucs_model.audio_channels)
        wav = torch.from_numpy(wav_np.T.copy()).float().unsqueeze(0)  # [1, C, T]
        ref = wav.mean(0)
        wav_norm = (wav - ref.mean()) / (ref.std() + 1e-8)

        _progreso(req_id, f"Separando pistas con Demucs ({', '.join(self.demucs_model.sources)})…", 55)
        t0 = time.perf_counter()
        with torch.no_grad():
            sources = apply_model(
                self.demucs_model,
                wav_norm.to(device),
                shifts=1,
                split=True,
                overlap=0.25,
                progress=False,
                device=device,
            )[0]
        sources = sources * (ref.std() + 1e-8) + ref.mean()
        sources_np = sources.cpu().numpy()  # [S, C, T]
        elapsed = round(time.perf_counter() - t0, 2)

        _progreso(req_id, "Guardando archivos WAV de cada stem…", 88)
        stems = []
        for idx, nombre_stem in enumerate(self.demucs_model.sources):
            audio_stem = sources_np[idx].T  # [T, C]
            archivo_out = salida_dir / f"demucs_{nombre_stem}.wav"
            sf.write(str(archivo_out), audio_stem, self.demucs_model.samplerate, subtype="PCM_16")
            rms = float((audio_stem ** 2).mean() ** 0.5)
            stems.append({
                "nombre": nombre_stem,
                "archivo": archivo_out.name,
                "ruta": str(archivo_out),
                "duracion_s": round(len(audio_stem) / float(self.demucs_model.samplerate), 2),
                "rms": round(rms, 5),
                "activo": rms > 0.002,
            })

        return {
            "modelo": modelo_nombre,
            "stems": stems,
            "carpeta": str(salida_dir),
            "duracion_proc_s": elapsed,
        }

    # ------------------------------------------------------------------ Qwen3-TTS Voces IA
    def _cargar_qwen_tts(self, req_id: Any, subcarpeta: str) -> Any:
        import torch
        from qwen_tts import Qwen3TTSModel

        ruta_modelo = DIR_QWEN_TTS / subcarpeta
        if not ruta_modelo.is_dir() or not any(ruta_modelo.glob("*.safetensors")):
            raise RuntimeError(f"Modelo Qwen3-TTS no encontrado en {ruta_modelo}.")

        self.limpiar_gpu(mantener="qwen_tts")
        if self.qwen_tts_model is not None and self.qwen_tts_id == subcarpeta:
            return self.qwen_tts_model

        self.limpiar_gpu(mantener="")
        _progreso(req_id, f"Cargando motor de voz IA ({subcarpeta})…", 28)
        device_map = "cuda:0" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8) else torch.float32
        self.qwen_tts_model = Qwen3TTSModel.from_pretrained(
            str(ruta_modelo),
            device_map=device_map,
            dtype=dtype,
        )
        self.qwen_tts_id = subcarpeta
        return self.qwen_tts_model

    def crear_voz(self, req_id: Any, args: dict[str, Any]) -> dict[str, Any]:
        import soundfile as sf

        modo = str(args.get("modo") or "disenar").strip().lower()
        texto = str(args.get("texto") or "").strip()
        if not texto:
            raise ValueError("Debes escribir el texto que dirá o cantará la voz IA.")

        idioma_map = {
            "es": "Spanish", "es-mx": "Spanish", "spanish": "Spanish", "español": "Spanish",
            "en": "English", "english": "English", "inglés": "English",
            "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese",
            "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "ru": "Russian",
        }
        lang_raw = str(args.get("idioma") or "es").strip().lower()
        language = idioma_map.get(lang_raw, "Spanish")
        salida = Path(str(args.get("salida") or (RAIZ / "datos" / "musica" / "voces" / f"voz-{int(time.time())}.wav")))
        salida.parent.mkdir(parents=True, exist_ok=True)

        t0 = time.perf_counter()
        if modo == "disenar":
            instruct = str(args.get("descripcion_voz") or "Voz masculina mexicana joven, cálida, clara y musical con energía urbana.").strip()
            modelo = self._cargar_qwen_tts(req_id, "Qwen3-TTS-12Hz-1.7B-VoiceDesign")
            _progreso(req_id, "Creando voz IA original desde tu descripción…", 60)
            wavs, sr = modelo.generate_voice_design(
                text=texto,
                language=language,
                instruct=instruct,
            )
            motor_usado = "Qwen3-TTS-1.7B-VoiceDesign"
        elif modo == "clonar":
            ref_audio = Path(str(args.get("ref_audio") or "")).resolve()
            if not ref_audio.is_file():
                raise FileNotFoundError(f"Audio de referencia vocal no encontrado: {ref_audio}")
            ref_text = str(args.get("ref_text") or "").strip()
            modelo = self._cargar_qwen_tts(req_id, "Qwen3-TTS-12Hz-0.6B-Base")
            _progreso(req_id, "Clonando timbre vocal y sintetizando voz IA…", 60)
            # Convertir referencia a WAV limpio 24kHz mono para máxima compatibilidad
            with tempfile.TemporaryDirectory() as tmpd:
                ref_wav = Path(tmpd) / "ref.wav"
                _convertir_con_ffmpeg(ref_audio, ref_wav, sr=24000, channels=1, max_seconds=18)
                x_vector_only = not bool(ref_text)
                wavs, sr = modelo.generate_voice_clone(
                    text=texto,
                    language=language,
                    ref_audio=str(ref_wav),
                    ref_text=ref_text if ref_text else None,
                    x_vector_only_mode=x_vector_only,
                )
            motor_usado = "Qwen3-TTS-0.6B-Base"
        else:
            raise ValueError(f"Modo de voz no soportado: {modo}")

        if not wavs or len(wavs) == 0:
            raise RuntimeError("Qwen3-TTS no devolvió audio.")
        audio_arr = wavs[0]
        sf.write(str(salida), audio_arr, int(sr), subtype="PCM_16")
        elapsed = round(time.perf_counter() - t0, 2)
        dur = round(len(audio_arr) / float(sr), 2)
        return {
            "ruta": str(salida),
            "sample_rate": int(sr),
            "duracion_s": dur,
            "motor": motor_usado,
            "idioma": language,
            "duracion_proc_s": elapsed,
        }

    # ------------------------------------------------------------------ Análisis BPM / Key
    def analizar_audio(self, args: dict[str, Any]) -> dict[str, Any]:
        import librosa
        import numpy as np

        ruta = Path(str(args.get("ruta") or "")).resolve()
        if not ruta.is_file():
            raise FileNotFoundError(f"Audio no encontrado: {ruta}")

        wav_np, sr = _cargar_audio_pcm_estandar(ruta, target_sr=22050, channels=1, max_seconds=120)
        y = wav_np[:, 0] if wav_np.ndim > 1 else wav_np
        dur_real = _duracion_archivo(ruta)
        if len(y) < 1024:
            return {"duracion_s": dur_real, "bpm": None, "tonalidad": "", "rms": 0.0}

        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        bpm_val = float(np.asarray(tempo).reshape(-1)[0]) if np.size(tempo) else 0.0
        bpm = int(round(bpm_val)) if 35 <= bpm_val <= 240 else None

        # Estimación simple de tonalidad por croma Krumhansl-Schmuckler
        chroma = librosa.feature.chroma_cqt(y=y, sr=sr).mean(axis=1)
        maj_prof = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
        min_prof = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
        notas = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
        mejor_score, mejor_key = -999.0, ""
        for i, nota in enumerate(notas):
            c_rot = np.roll(chroma, -i)
            s_maj = float(np.corrcoef(c_rot, maj_prof)[0, 1])
            s_min = float(np.corrcoef(c_rot, min_prof)[0, 1])
            if s_maj > mejor_score:
                mejor_score, mejor_key = s_maj, f"{nota} major"
            if s_min > mejor_score:
                mejor_score, mejor_key = s_min, f"{nota} minor"

        rms = float(np.sqrt(np.mean(y ** 2)))
        return {
            "duracion_s": dur_real,
            "bpm": bpm,
            "tonalidad": mejor_key if mejor_score > 0.25 else "",
            "rms": round(rms, 5),
        }


def _convertir_con_ffmpeg(src: Path, dst: Path, *, sr: int = 44100, channels: int = 2, max_seconds: int = 0) -> None:
    cmd = [str(FFMPEG_BIN), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if max_seconds > 0:
        cmd += ["-t", str(max_seconds)]
    cmd += ["-ar", str(sr), "-ac", str(channels), "-c:a", "pcm_s16le", str(dst)]
    r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("FFmpeg falló al decodificar audio: " + r.stderr.decode("utf-8", "replace")[:260])


def _cargar_audio_pcm_estandar(ruta: Path, *, target_sr: int = 44100, channels: int = 2, max_seconds: int = 0):
    import numpy as np
    import soundfile as sf

    with tempfile.TemporaryDirectory() as tmpd:
        wav_tmp = Path(tmpd) / "in.wav"
        _convertir_con_ffmpeg(ruta, wav_tmp, sr=target_sr, channels=channels, max_seconds=max_seconds)
        data, sr = sf.read(str(wav_tmp), dtype="float32", always_2d=True)
        return np.asarray(data, dtype="float32"), int(sr)


def _duracion_archivo(ruta: Path) -> float:
    try:
        import soundfile as sf
        info = sf.info(str(ruta))
        return round(float(info.duration), 2)
    except Exception:
        pass
    try:
        ffprobe = FFMPEG_BIN.with_name("ffprobe.exe")
        if ffprobe.is_file():
            r = subprocess.run(
                [str(ffprobe), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(ruta)],
                capture_output=True, stdin=subprocess.DEVNULL, timeout=15,
            )
            val = r.stdout.decode("utf-8", "replace").strip()
            if val:
                return round(float(val), 2)
    except Exception:
        pass
    return 0.0


def main() -> None:
    estado = EstadoWorker()
    _emitir({"listo": True, "vram": estado.vram_info(), "modelos": estado.modelos_disponibles()})

    for linea in sys.stdin:
        linea = linea.strip()
        if not linea:
            continue
        req_id = None
        try:
            req = json.loads(linea)
            req_id = req.get("id")
            cmd = str(req.get("cmd") or "").strip().lower()
            args = req.get("args") if isinstance(req.get("args"), dict) else {}

            if cmd in {"ping", "estado"}:
                _emitir({"id": req_id, "ok": True, "vram": estado.vram_info(), "modelos": estado.modelos_disponibles()})
            elif cmd == "descargar_vram":
                estado.limpiar_gpu(mantener="")
                _emitir({"id": req_id, "ok": True, "vram": estado.vram_info(), "modelos": estado.modelos_disponibles()})
            elif cmd == "generar_cancion":
                res = estado.generar_cancion(req_id, args)
                _emitir({"id": req_id, "ok": True, "resultado": res, "vram": estado.vram_info()})
            elif cmd == "separar_stems":
                res = estado.separar_stems(req_id, args)
                _emitir({"id": req_id, "ok": True, "resultado": res, "vram": estado.vram_info()})
            elif cmd == "crear_voz":
                res = estado.crear_voz(req_id, args)
                _emitir({"id": req_id, "ok": True, "resultado": res, "vram": estado.vram_info()})
            elif cmd == "analizar_audio":
                res = estado.analizar_audio(args)
                _emitir({"id": req_id, "ok": True, "resultado": res})
            elif cmd == "salir":
                estado.limpiar_gpu(mantener="")
                _emitir({"id": req_id, "ok": True})
                break
            else:
                _emitir({"id": req_id, "ok": False, "error": f"Comando desconocido: {cmd}"})
        except Exception as exc:
            sys.stderr.write(traceback.format_exc() + "\n")
            sys.stderr.flush()
            _emitir({"id": req_id, "ok": False, "error": str(exc)[:600]})


if __name__ == "__main__":
    main()
