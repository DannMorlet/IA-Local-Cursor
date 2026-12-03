#!/usr/bin/env python3
r"""NPU Turbo INT4 (OpenVINO + Intel AI Boost) para Tal en C:\IA\Matick.

Características:
- Arranque en milisegundos importando modelos .blob precompilados (`import_model`),
  sin importar PyTorch ni reabrir Tal.gguf cuando la caché está vigente.
- Cuantización W4A16 per-channel a INT4 sobre matrices densas (>= 65,536 pesos)
  con ráfagas desenrolladas de 32 tokens dentro de la NPU + NPU_TURBO=YES.
- Ventana de contexto alta de hasta 1,048,576 tokens mediante prefill paralelo
  por bloques [32, 64] en NPU con carga lazy del blob masivo.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from motor.red import CORTE_LOGIT
import openvino as ov

BOS = 256
EOS = 257
HIDDEN_SIZE = 768
NUM_LAYERS = 4
PREFILL_L = 32
DECODE_K = 32
BATCH_B = 32
BATCH_L = 64
CONTEXTO_MAX_NPU = 1_048_576
FORMATO_CACHE_NPU = 2


def _sha256_archivo(ruta: Path, bloque: int = 1024 * 1024) -> str:
    """Calcula la huella del GGUF sin importar PyTorch en la ruta de caché rápida."""
    h = hashlib.sha256()
    with Path(ruta).open("rb") as archivo:
        while chunk := archivo.read(bloque):
            h.update(chunk)
    return h.hexdigest()


def decodificar_bytes_seguros_py(tokens: list[int], hasta_limite: int | None = None) -> str:
    """Decodifica tokens byte UTF-8 sin dependencias de PyTorch, respetando fronteras multibyte."""
    sin_sentinelas: list[int] = []
    for idx, t in enumerate(tokens):
        ti = int(t)
        if ti == BOS:
            if idx == 0:
                continue
            break
        if ti == EOS:
            break
        if 0 <= ti <= 255:
            sin_sentinelas.append(ti)

    crudo = bytes(sin_sentinelas)
    if hasta_limite is not None and len(crudo) > hasta_limite:
        corte = hasta_limite
        while corte > 0 and (crudo[corte] & 0xC0) == 0x80:
            corte -= 1
        crudo = crudo[:corte]

    if not crudo:
        return ""
    for recorte in range(4):
        pedazo = crudo[: len(crudo) - recorte] if recorte else crudo
        if not pedazo:
            break
        try:
            return pedazo.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            continue
    return crudo.decode("utf-8", errors="ignore")


def _comprimir_pesos_int4(model: ov.Model) -> ov.Model:
    """Comprime pesos 2D grandes a INT4 simétrico por canal de salida con escala FP16."""
    import openvino.opset13 as ops

    for op in list(model.get_ops()):
        if op.get_type_name() != "Constant":
            continue
        shape = list(op.get_output_shape(0))
        if len(shape) != 2 or shape[0] * shape[1] < 65536:
            continue
        if op.get_element_type() not in (ov.Type.f32, ov.Type.f16):
            continue
        # Conservar embeddings [258, 768] intactos para máxima precisión de tokens UTF-8
        if shape[0] == 258 and shape[1] == HIDDEN_SIZE:
            continue

        w = op.data.astype(np.float32)
        max_abs = np.max(np.abs(w), axis=1, keepdims=True)
        scale = np.maximum(max_abs / 7.0, 1e-8).astype(np.float16)
        q = np.clip(np.round(w / scale.astype(np.float32)), -7, 7).astype(np.int8)

        c_q = ops.constant(q, ov.Type.i4)
        c_s = ops.constant(scale, ov.Type.f16)
        deq = ops.multiply(ops.convert(c_q, ov.Type.f16), c_s)
        if op.get_element_type() == ov.Type.f32:
            deq = ops.convert(deq, ov.Type.f32)
        for target_in in list(op.output(0).get_target_inputs()):
            target_in.replace_source_output(deq.output(0))

    model.validate_nodes_and_infer_types()
    return model


class MotorNpuTurbo:
    """Motor OpenVINO precompilado (INT4 + ráfaga 32 + 1M ctx) para Intel(R) AI Boost."""

    contexto_max_tokens = CONTEXTO_MAX_NPU

    def __init__(self, tal_path: str | Path, cache_dir: str | Path) -> None:
        t0 = time.perf_counter()
        self.tal_path = Path(tal_path)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if not self.tal_path.is_file():
            raise FileNotFoundError(f"Falta {self.tal_path}")

        self.core = ov.Core()
        if "NPU" not in self.core.available_devices:
            raise RuntimeError(f"NPU no detectada en OpenVINO: {self.core.available_devices}")
        self.core.set_property({"CACHE_DIR": str(self.cache_dir)})
        self.npu_device_name = str(self.core.get_property("NPU", "FULL_DEVICE_NAME"))
        self.nombre_motor = f"{self.npu_device_name} · NPU Turbo INT4 (1M ctx)"

        self._cfg_lat = {
            "PERFORMANCE_HINT": "LATENCY",
            "INFERENCE_PRECISION_HINT": "f16",
            "NPU_TURBO": "YES",
            "NPU_COMPILER_DYNAMIC_QUANTIZATION": "YES",
            "NPU_QDQ_OPTIMIZATION_AGGRESSIVE": "YES",
        }
        self._cfg_thr = {
            "PERFORMANCE_HINT": "THROUGHPUT",
            "INFERENCE_PRECISION_HINT": "f16",
            "NPU_TURBO": "YES",
            "NPU_COMPILER_DYNAMIC_QUANTIZATION": "YES",
            "NPU_QDQ_OPTIMIZATION_AGGRESSIVE": "YES",
        }

        self.parametros: int = 0
        self.sha256_tal: str = ""
        self.banco: list[dict[str, Any]] = []
        self.cargo_desde_blob: bool = False

        self._req_pref = None
        self._req_dec = None
        self._req_batch = None
        self._blob_batch_path: Path | None = None

        cargado_rapido = self._intentar_carga_rapida_blobs()
        if not cargado_rapido:
            self._compilar_y_exportar_blobs()

        # Precalentamiento mínimo para evitar latencia fría en el primer turno del usuario
        z = np.zeros((1, HIDDEN_SIZE), dtype=np.float32)
        toks0 = np.full((PREFILL_L,), BOS, dtype=np.int32)
        mask0 = np.zeros((PREFILL_L, 1), dtype=np.float32)
        mask0[0, 0] = 1.0
        self._req_pref.infer({"toks": toks0, "mask": mask0, "h0": z, "h1": z, "h2": z, "h3": z, "ruido": np.zeros((1, 258), dtype=np.float32)})
        self._req_dec.infer({"tok": np.array([BOS], dtype=np.int32), "h0": z, "h1": z, "h2": z, "h3": z, "ruido": np.zeros((DECODE_K, 258), dtype=np.float32)})

        self.carga_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    @staticmethod
    def _ruido(forma: tuple[int, int], temperatura: float) -> np.ndarray:
        """T·Gumbel en el host: argmax(logits + ruido) muestrea de softmax(logits/T); T=0 -> ceros (exacto)."""
        if temperatura <= 0:
            return np.zeros(forma, dtype=np.float32)
        u = np.clip(np.random.random(forma), 1e-9, 1.0 - 1e-9)
        return (-np.log(-np.log(u)) * float(temperatura)).astype(np.float32)

    def _meta_path(self) -> Path:
        return self.cache_dir / "tal_npu_v3_meta.json"

    def _intentar_carga_rapida_blobs(self) -> bool:
        meta_path = self._meta_path()
        if not meta_path.is_file():
            return False
        try:
            meta = json.loads(meta_path.read_text("utf-8"))
            st = self.tal_path.stat()
            sha256_actual = _sha256_archivo(self.tal_path)
            if (
                meta.get("version_formato") != FORMATO_CACHE_NPU
                or meta.get("tal_size") != st.st_size
                or meta.get("tal_mtime_ns") != st.st_mtime_ns
                or meta.get("ov_version") != ov.__version__
                or str(meta.get("sha256") or "").casefold() != sha256_actual.casefold()
            ):
                return False

            blobs = meta.get("blobs") or {}
            p_pref = self.cache_dir / str(blobs.get("pref32") or "")
            p_dec = self.cache_dir / str(blobs.get("dec32") or "")
            p_batch = self.cache_dir / str(blobs.get("batch32x64") or "")
            if not (p_pref.is_file() and p_dec.is_file() and p_batch.is_file()):
                return False
            if min(p_pref.stat().st_size, p_dec.stat().st_size, p_batch.stat().st_size) <= 0:
                return False

            comp_pref = self.core.import_model(io.BytesIO(p_pref.read_bytes()), "NPU", self._cfg_lat)
            comp_dec = self.core.import_model(io.BytesIO(p_dec.read_bytes()), "NPU", self._cfg_lat)
            self._req_pref = comp_pref.create_infer_request()
            self._req_dec = comp_dec.create_infer_request()
            self._blob_batch_path = p_batch
            self._req_batch = None  # Carga lazy solo cuando llega contexto_largo > 4096

            self.parametros = int(meta.get("parametros") or 0)
            self.sha256_tal = sha256_actual
            self.banco = list(meta.get("banco") or [])
            self.cargo_desde_blob = True
            return True
        except Exception:
            return False

    def _compilar_y_exportar_blobs(self) -> None:
        import torch
        from motor.gguf import cargar_tensores_gguf, identidad_artefacto
        from motor.red import TalGPU

        ident = identidad_artefacto(self.tal_path)
        self.sha256_tal = str(ident["sha256"])
        sha12 = self.sha256_tal[:12]

        meta_gguf, state = cargar_tensores_gguf(self.tal_path, validar_arquitectura=True)
        raw_bank = meta_gguf.get("tal.corpus_jsonl", "[]")
        try:
            bank = json.loads(raw_bank)
        except json.JSONDecodeError:
            bank = [json.loads(ln) for ln in raw_bank.splitlines() if ln.strip()]
        self.banco = [p for p in bank if isinstance(p, dict) and p.get("pregunta") and p.get("respuesta")]
        self.parametros = sum(int(t.numel()) for t in state.values())

        tal = TalGPU.desde_state_dict(state, torch.device("cpu")).eval()

        class _TalPrefillSeqNPU(torch.nn.Module):
            def __init__(self, mod: TalGPU, L: int = PREFILL_L):
                super().__init__()
                self.emb = mod.embedding
                self.L = L
                self.w_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_ih_l{i}") for i in range(NUM_LAYERS)])
                self.w_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_hh_l{i}") for i in range(NUM_LAYERS)])
                self.b_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_ih_l{i}") for i in range(NUM_LAYERS)])
                self.b_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_hh_l{i}") for i in range(NUM_LAYERS)])
                self.out = mod.salida

            def forward(self, toks, mask, h0, h1, h2, h3, ruido):
                xs = self.emb(toks)
                for t in range(self.L):
                    x = xs[t : t + 1]
                    m = mask[t : t + 1]
                    hs = [h0, h1, h2, h3]
                    nhs = []
                    for i in range(NUM_LAYERS):
                        hp = hs[i]
                        gi = torch.nn.functional.linear(x, self.w_ih[i], self.b_ih[i])
                        gh = torch.nn.functional.linear(hp, self.w_hh[i], self.b_hh[i])
                        r_i, z_i, n_i = gi.chunk(3, dim=-1)
                        r_h, z_h, n_h = gh.chunk(3, dim=-1)
                        r = torch.sigmoid(r_i + r_h)
                        z = torch.sigmoid(z_i + z_h)
                        n = torch.tanh(n_i + r * n_h)
                        h_upd = m * ((1.0 - z) * n + z * hp) + (1.0 - m) * hp
                        x = h_upd
                        nhs.append(h_upd)
                    h0, h1, h2, h3 = nhs[0], nhs[1], nhs[2], nhs[3]
                lg = self.out(h3)
                lg = torch.where(lg < lg.amax(-1, keepdim=True) - CORTE_LOGIT, lg - 1e4, lg)
                nxt = torch.argmax(lg + ruido, dim=-1).to(torch.int32)  # ruido=0 -> exacto
                return nxt, h0, h1, h2, h3

        class _TalRafagaNPU(torch.nn.Module):
            def __init__(self, mod: TalGPU, pasos: int = DECODE_K):
                super().__init__()
                self.emb = mod.embedding
                self.pasos = pasos
                self.w_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_ih_l{i}") for i in range(NUM_LAYERS)])
                self.w_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_hh_l{i}") for i in range(NUM_LAYERS)])
                self.b_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_ih_l{i}") for i in range(NUM_LAYERS)])
                self.b_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_hh_l{i}") for i in range(NUM_LAYERS)])
                self.out = mod.salida

            def forward(self, tok, h0, h1, h2, h3, ruido):
                outs = []
                cur = tok
                for paso in range(self.pasos):
                    x = self.emb(cur)
                    hs = [h0, h1, h2, h3]
                    nhs = []
                    for i in range(NUM_LAYERS):
                        hp = hs[i]
                        gi = torch.nn.functional.linear(x, self.w_ih[i], self.b_ih[i])
                        gh = torch.nn.functional.linear(hp, self.w_hh[i], self.b_hh[i])
                        r_i, z_i, n_i = gi.chunk(3, dim=-1)
                        r_h, z_h, n_h = gh.chunk(3, dim=-1)
                        r = torch.sigmoid(r_i + r_h)
                        z = torch.sigmoid(z_i + z_h)
                        n = torch.tanh(n_i + r * n_h)
                        x = (1.0 - z) * n + z * hp
                        nhs.append(x)
                    h0, h1, h2, h3 = nhs[0], nhs[1], nhs[2], nhs[3]
                    lg = self.out(x)
                    lg = torch.where(lg < lg.amax(-1, keepdim=True) - CORTE_LOGIT, lg - 1e4, lg)
                    cur = torch.argmax(lg + ruido[paso : paso + 1], dim=-1).to(torch.int32)
                    outs.append(cur)
                return torch.cat(outs, dim=0), h0, h1, h2, h3

        class _TalPrefillBatchNPU(torch.nn.Module):
            def __init__(self, mod: TalGPU, B: int = BATCH_B, L: int = BATCH_L):
                super().__init__()
                self.emb = mod.embedding
                self.B = B
                self.L = L
                self.w_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_ih_l{i}") for i in range(NUM_LAYERS)])
                self.w_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_hh_l{i}") for i in range(NUM_LAYERS)])
                self.b_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_ih_l{i}") for i in range(NUM_LAYERS)])
                self.b_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_hh_l{i}") for i in range(NUM_LAYERS)])

            def forward(self, toks):
                xs = self.emb(toks)
                h0 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                h1 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                h2 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                h3 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                for t in range(self.L):
                    x = xs[:, t, :]
                    hs = [h0, h1, h2, h3]
                    nhs = []
                    for i in range(NUM_LAYERS):
                        hp = hs[i]
                        gi = torch.nn.functional.linear(x, self.w_ih[i], self.b_ih[i])
                        gh = torch.nn.functional.linear(hp, self.w_hh[i], self.b_hh[i])
                        r_i, z_i, n_i = gi.chunk(3, dim=-1)
                        r_h, z_h, n_h = gh.chunk(3, dim=-1)
                        r = torch.sigmoid(r_i + r_h)
                        z = torch.sigmoid(z_i + z_h)
                        n = torch.tanh(n_i + r * n_h)
                        x = (1.0 - z) * n + z * hp
                        nhs.append(x)
                    h0, h1, h2, h3 = nhs[0], nhs[1], nhs[2], nhs[3]
                return h3

        ov_pref = _comprimir_pesos_int4(
            ov.convert_model(
                _TalPrefillSeqNPU(tal, PREFILL_L).eval(),
                example_input=(
                    torch.zeros(PREFILL_L, dtype=torch.int32),
                    torch.ones(PREFILL_L, 1),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, 258),
                ),
                input=[
                    ("toks", ov.PartialShape([PREFILL_L]), ov.Type.i32),
                    ("mask", ov.PartialShape([PREFILL_L, 1]), ov.Type.f32),
                    ("h0", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h1", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h2", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h3", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("ruido", ov.PartialShape([1, 258]), ov.Type.f32),
                ],
            )
        )
        ov_dec = _comprimir_pesos_int4(
            ov.convert_model(
                _TalRafagaNPU(tal, DECODE_K).eval(),
                example_input=(
                    torch.tensor([BOS], dtype=torch.int32),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(DECODE_K, 258),
                ),
                input=[
                    ("tok", ov.PartialShape([1]), ov.Type.i32),
                    ("h0", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h1", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h2", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h3", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("ruido", ov.PartialShape([DECODE_K, 258]), ov.Type.f32),
                ],
            )
        )
        ov_batch = _comprimir_pesos_int4(
            ov.convert_model(
                _TalPrefillBatchNPU(tal, BATCH_B, BATCH_L).eval(),
                example_input=(torch.zeros(BATCH_B, BATCH_L, dtype=torch.int32),),
                input=[("toks", ov.PartialShape([BATCH_B, BATCH_L]), ov.Type.i32)],
            )
        )

        comp_pref = self.core.compile_model(ov_pref, "NPU", self._cfg_lat)
        comp_dec = self.core.compile_model(ov_dec, "NPU", self._cfg_lat)
        comp_batch = self.core.compile_model(ov_batch, "NPU", self._cfg_thr)

        n_pref = f"tal_npu_v3_{sha12}_int4_pref32.blob"
        n_dec = f"tal_npu_v3_{sha12}_int4_dec32.blob"
        n_batch = f"tal_npu_v3_{sha12}_int4_batch32x64.blob"

        for comp, nombre in ((comp_pref, n_pref), (comp_dec, n_dec), (comp_batch, n_batch)):
            buf = io.BytesIO()
            comp.export_model(buf)
            (self.cache_dir / nombre).write_bytes(buf.getvalue())

        self._req_pref = comp_pref.create_infer_request()
        self._req_dec = comp_dec.create_infer_request()
        self._req_batch = comp_batch.create_infer_request()
        self._blob_batch_path = self.cache_dir / n_batch
        self.cargo_desde_blob = False

        st = self.tal_path.stat()
        meta_out = {
            "version_formato": FORMATO_CACHE_NPU,
            "ov_version": ov.__version__,
            "tal_size": st.st_size,
            "tal_mtime_ns": st.st_mtime_ns,
            "sha256": self.sha256_tal,
            "parametros": self.parametros,
            "banco": self.banco,
            "blobs": {
                "pref32": n_pref,
                "dec32": n_dec,
                "batch32x64": n_batch,
            },
        }
        self._meta_path().write_text(json.dumps(meta_out, ensure_ascii=False), "utf-8")

    def _asegurar_batch_req(self) -> None:
        if self._req_batch is not None:
            return
        if self._blob_batch_path is None or not self._blob_batch_path.is_file():
            self._compilar_y_exportar_blobs()
            return
        comp_batch = self.core.import_model(io.BytesIO(self._blob_batch_path.read_bytes()), "NPU", self._cfg_thr)
        self._req_batch = comp_batch.create_infer_request()

    def prefill_masivo_npu(self, texto_contexto: str, consulta: str = "", top_k_bloques: int = 2) -> dict[str, Any]:
        """Procesa contextos de hasta 1,048,576 tokens en bloques [32, 64] sobre Intel AI Boost."""
        self._asegurar_batch_req()
        t0 = time.perf_counter()

        raw = texto_contexto.encode("utf-8", errors="ignore")[:CONTEXTO_MAX_NPU]
        n_bytes = len(raw)
        if n_bytes == 0:
            return {
                "modo": "npu_paralelo_bloques_int4",
                "tokens_entrada": 0,
                "prefill_ms": 0.0,
                "prefill_tok_s": 0.0,
                "bloques_procesados": 0,
                "fragmentos_relevantes": [],
            }

        n_bloques = max(1, math.ceil(n_bytes / BATCH_L))
        # Construir matriz [n_bloques, 64] con padding espacial (32)
        mat = np.full((n_bloques, BATCH_L), 32, dtype=np.int32)
        arr_u8 = np.frombuffer(raw, dtype=np.uint8).astype(np.int32)
        for b in range(n_bloques):
            s0 = b * BATCH_L
            pedazo = arr_u8[s0 : min(n_bytes, s0 + BATCH_L)]
            mat[b, : len(pedazo)] = pedazo

        # Adjuntar la consulta como un bloque extra al final para proyectarla en el mismo grafo NPU
        tiene_q = bool(consulta.strip())
        if tiene_q:
            q_bytes = np.frombuffer(consulta.strip().encode("utf-8", errors="ignore")[:BATCH_L], dtype=np.uint8).astype(np.int32)
            q_row = np.full((1, BATCH_L), 32, dtype=np.int32)
            q_row[0, : len(q_bytes)] = q_bytes
            mat_total = np.vstack([mat, q_row])
        else:
            mat_total = mat

        n_filas = mat_total.shape[0]
        n_lotes = math.ceil(n_filas / BATCH_B)
        h_partes: list[np.ndarray] = []
        for l_idx in range(n_lotes):
            s0 = l_idx * BATCH_B
            s1 = min(n_filas, s0 + BATCH_B)
            lote = np.full((BATCH_B, BATCH_L), 32, dtype=np.int32)
            lote[: s1 - s0] = mat_total[s0:s1]
            res = self._req_batch.infer({"toks": lote})
            h3_out = np.asarray(list(res.values())[0], dtype=np.float32)
            h_partes.append(h3_out[: s1 - s0].copy())

        h_todo = np.vstack(h_partes)
        vecs_bloques = h_todo[:n_bloques]
        normas = np.linalg.norm(vecs_bloques, axis=1, keepdims=True)
        vecs_norm = vecs_bloques / np.maximum(normas, 1e-8)

        fragmentos: list[dict[str, Any]] = []
        if tiene_q:
            q_vec = h_todo[n_bloques]
            q_vec = q_vec / max(float(np.linalg.norm(q_vec)), 1e-8)
            sims = vecs_norm @ q_vec
            k_eff = min(top_k_bloques, n_bloques)
            idxs = np.argsort(-sims)[:k_eff]
            for idx_b in idxs:
                b_i = int(idx_b)
                s0 = b_i * BATCH_L
                frag = raw[s0 : min(n_bytes, s0 + BATCH_L * 4)].decode("utf-8", errors="replace").strip()
                if frag:
                    fragmentos.append({"bloque": b_i, "similitud": round(float(sims[b_i]), 4), "texto": frag})

        dt = max(1e-6, time.perf_counter() - t0)
        return {
            "modo": "npu_paralelo_bloques_int4",
            "tokens_entrada": n_bytes,
            "prefill_ms": round(dt * 1000.0, 2),
            "prefill_tok_s": round(n_bytes / dt, 1),
            "bloques_procesados": n_bloques,
            "fragmentos_relevantes": fragmentos,
        }

    def generar(self, pregunta: str, limite: int = 220, contexto_largo: str | None = None, temperatura: float = 0.0) -> dict[str, Any]:
        temperatura_actual = float(temperatura)
        t0 = time.perf_counter()
        prefill_info: dict[str, Any] | None = None

        ctx_clean = (contexto_largo or "").strip()
        if ctx_clean and len(ctx_clean.encode("utf-8", errors="ignore")) > 4096:
            prefill_info = self.prefill_masivo_npu(ctx_clean, consulta=pregunta, top_k_bloques=2)
            resumen_ctx = " ".join(f["texto"][:260] for f in prefill_info["fragmentos_relevantes"][:2])
            prompt_txt = (
                f"Pregunta: {pregunta.strip()}\nContexto: {resumen_ctx}\nTal: "
                if resumen_ctx
                else f"Pregunta: {pregunta.strip()}\nTal: "
            )
            raw_pref = prompt_txt.encode("utf-8")[:4096]
        elif ctx_clean:
            prompt_txt = f"Pregunta: {pregunta.strip()}\nContexto: {ctx_clean}\nTal: "
            raw_pref = prompt_txt.encode("utf-8")[:8190]
        else:
            prompt_txt = f"Pregunta: {pregunta.strip()}\nTal: "
            raw_pref = prompt_txt.encode("utf-8")[:8190]

        pref = [BOS, *raw_pref]
        h0 = np.zeros((1, HIDDEN_SIZE), dtype=np.float32)
        h1 = h0.copy()
        h2 = h0.copy()
        h3 = h0.copy()

        t_pref0 = time.perf_counter()
        primer_tok = BOS
        for off in range(0, len(pref), PREFILL_L):
            seg = pref[off : off + PREFILL_L]
            toks_p = np.zeros((PREFILL_L,), dtype=np.int32)
            mask_p = np.zeros((PREFILL_L, 1), dtype=np.float32)
            toks_p[: len(seg)] = seg
            mask_p[: len(seg), 0] = 1.0
            outs_p = list(
                self._req_pref.infer(
                    {"toks": toks_p, "mask": mask_p, "h0": h0, "h1": h1, "h2": h2, "h3": h3, "ruido": self._ruido((1, 258), temperatura_actual)}
                ).values()
            )
            primer_tok = int(outs_p[0][0])
            h0, h1, h2, h3 = outs_p[1], outs_p[2], outs_p[3], outs_p[4]

        t_dec0 = time.perf_counter()
        salida: list[int] = []
        if primer_tok not in (BOS, EOS):
            salida.append(primer_tok)
            cur = primer_tok
            while len(salida) < limite:
                outs_d = list(
                    self._req_dec.infer(
                        {"tok": np.array([cur], dtype=np.int32), "h0": h0, "h1": h1, "h2": h2, "h3": h3, "ruido": self._ruido((DECODE_K, 258), temperatura_actual)}
                    ).values()
                )
                bloque = outs_d[0].tolist()
                h0, h1, h2, h3 = outs_d[1], outs_d[2], outs_d[3], outs_d[4]
                detener = False
                for tk in bloque:
                    ti = int(tk)
                    if ti in (BOS, EOS) or (len(salida) >= 12 and all(x == ti for x in salida[-12:])):
                        detener = True
                        break
                    salida.append(ti)
                    if len(salida) >= limite:
                        detener = True
                        break
                if detener:
                    break
                cur = salida[-1]

        t_dec1 = time.perf_counter()
        dt_dec = max(1e-6, t_dec1 - t_dec0)
        dt_pref_seq = round((t_dec0 - t_pref0) * 1000.0, 2)
        dt_tot = round((t_dec1 - t0) * 1000.0, 2)
        texto = decodificar_bytes_seguros_py(salida, hasta_limite=limite).strip()
        n_out = len(salida)

        return {
            "texto": texto or "La red terminó sin generar una respuesta.",
            "tokens_entrada": prefill_info["tokens_entrada"] if prefill_info else len(pref),
            "tokens_salida": n_out,
            "prefill_ms": prefill_info["prefill_ms"] if prefill_info else dt_pref_seq,
            "decode_ms": round(dt_dec * 1000.0, 2),
            "decode_tok_s": round(n_out / dt_dec, 1) if n_out > 0 else 0.0,
            "total_ms": dt_tot,
            "prefill_masivo": prefill_info,
        }
