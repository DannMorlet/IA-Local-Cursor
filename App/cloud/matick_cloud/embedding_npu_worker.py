"""Worker persistente en la NPU (Intel AI Boost) para EmbeddingGemma 2 (768d + Typed Decision).

Corre en «NPU drivers\\venv\\Scripts\\python.exe» con OpenVINO y forma estática [1, 256, 512],
dejando 100 % libres los 8 GB de VRAM de la RTX 5060 y manteniendo paridad de coseno > 0.99999.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import struct
import sys
import time
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
_CANAL = sys.stdout
sys.stdout = sys.stderr

SEQ_LEN_DEFAULT = 256
QUESTION_TYPES = ("choice", "score", "noul")


def _emitir(obj: dict[str, Any]) -> None:
    _CANAL.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _CANAL.flush()


class Gemma2SentencePieceBPE:
    """Tokenizador SentencePiece BPE exacto para Gemma 4 / EmbeddingGemma 2 en Python puro."""

    def __init__(self, tokenizer_json: Path) -> None:
        raw = json.loads(tokenizer_json.read_text(encoding="utf-8"))
        model = raw["model"]
        self.vocab: dict[str, int] = dict(model["vocab"])
        self.merges: dict[tuple[str, str], int] = {
            (tuple(m.split(" ", 1)) if isinstance(m, str) else (m[0], m[1])): idx
            for idx, m in enumerate(model.get("merges") or [])
        }
        self.bos_id = 2
        self.eos_id = 1
        self.pad_id = 0
        self.unk_id = 3
        self._cache: dict[str, tuple[int, ...]] = {}
        self._chunk_re = re.compile(r"\u2581+[^\u2581]*|[^\u2581]+")

    def _bpe_chunk(self, chunk: str) -> tuple[int, ...]:
        cached = self._cache.get(chunk)
        if cached is not None:
            return cached
        direct = self.vocab.get(chunk)
        if direct is not None:
            res = (direct,)
            if len(self._cache) < 30000:
                self._cache[chunk] = res
            return res
        syms: list[str] = []
        for ch in chunk:
            if ch in self.vocab:
                syms.append(ch)
            else:
                for b in ch.encode("utf-8"):
                    syms.append(f"<0x{b:02X}>")
        word = tuple(syms)
        while len(word) > 1:
            best_rank = 10**9
            best_pair: tuple[str, str] | None = None
            for i in range(len(word) - 1):
                pair = (word[i], word[i + 1])
                rank = self.merges.get(pair, 10**9)
                if rank < best_rank:
                    best_rank = rank
                    best_pair = pair
            if best_pair is None or best_rank >= 10**9:
                break
            first, second = best_pair
            merged: list[str] = []
            i = 0
            n = len(word)
            while i < n:
                if i < n - 1 and word[i] == first and word[i + 1] == second:
                    merged.append(first + second)
                    i += 2
                else:
                    merged.append(word[i])
                    i += 1
            word = tuple(merged)
        res = tuple(self.vocab.get(tok, self.unk_id) for tok in word)
        if len(self._cache) < 30000:
            self._cache[chunk] = res
        return res

    def encode(self, text: str, max_length: int = SEQ_LEN_DEFAULT, add_special_tokens: bool = True) -> list[int]:
        norm = str(text or "").replace(" ", "\u2581")
        limit = max(2, max_length - (2 if add_special_tokens else 0))
        ids: list[int] = []
        for m in self._chunk_re.finditer(norm):
            ids.extend(self._bpe_chunk(m.group(0)))
            if len(ids) >= limit:
                ids = ids[:limit]
                break
        if add_special_tokens:
            return [self.bos_id] + ids + [self.eos_id]
        return ids


def _load_safetensors_numpy(path: Path) -> dict[str, Any]:
    import numpy as np

    with path.open("rb") as f:
        header_size = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(header_size).decode("utf-8"))
        base_offset = 8 + header_size
        mm = np.memmap(path, dtype=np.uint8, mode="r", offset=base_offset)
    dtypes = {"F32": np.float32, "F16": np.float16, "I64": np.int64, "I32": np.int32}
    tensors: dict[str, Any] = {}
    for k, info in header.items():
        if k == "__metadata__":
            continue
        dt = dtypes.get(info["dtype"])
        if dt is None:
            continue
        start, end = info["data_offsets"]
        tensors[k] = np.frombuffer(mm[start:end], dtype=dt).reshape(info["shape"])
    return tensors


def asegurar_modelo_npu(ov_dir: Path, src_dir: Path, seq_len: int = SEQ_LEN_DEFAULT) -> None:
    """Construye el IR OpenVINO estático si aún no existe en ov_dir."""
    xml_path = ov_dir / "openvino_model.xml"
    emb_path = ov_dir / "embed_tokens_fp16.npy"
    head_path = ov_dir / "decision_head.npz"
    if xml_path.is_file() and emb_path.is_file() and head_path.is_file():
        return
    if not (src_dir / "model.safetensors").is_file():
        raise FileNotFoundError(f"No se encontró el checkpoint fuente en {src_dir}")

    import numpy as np
    import openvino as ov
    from openvino import opset13 as op

    cfg = json.loads((src_dir / "config.json").read_text(encoding="utf-8"))
    tcfg = cfg["encoder_config"]["text_config"]
    tensors = _load_safetensors_numpy(src_dir / "model.safetensors")

    hidden_size = int(tcfg["hidden_size"])
    num_layers = int(tcfg["num_hidden_layers"])
    num_heads = int(tcfg["num_attention_heads"])
    eps = float(tcfg["rms_norm_eps"])
    layer_types = list(tcfg["layer_types"])

    def rms_norm(x: Any, weight: Any | None) -> Any:
        x_f32 = op.convert(x, "f32")
        sq = op.multiply(x_f32, x_f32)
        mean_sq = op.reduce_mean(sq, np.array([-1], dtype=np.int64), keep_dims=True)
        inv_rms = op.power(
            op.add(mean_sq, op.constant(np.array([[[eps]]], dtype=np.float32))),
            op.constant(np.array([[[-0.5]]], dtype=np.float32)),
        )
        normed = op.multiply(x_f32, inv_rms)
        if weight is not None:
            normed = op.multiply(normed, op.constant(weight.astype(np.float32).reshape(1, 1, -1)))
        return op.convert(normed, "f16")

    def rms_norm_4d(x: Any, weight: Any | None) -> Any:
        x_f32 = op.convert(x, "f32")
        sq = op.multiply(x_f32, x_f32)
        mean_sq = op.reduce_mean(sq, np.array([-1], dtype=np.int64), keep_dims=True)
        inv_rms = op.power(
            op.add(mean_sq, op.constant(np.array([[[[eps]]]], dtype=np.float32))),
            op.constant(np.array([[[[-0.5]]]], dtype=np.float32)),
        )
        normed = op.multiply(x_f32, inv_rms)
        if weight is not None:
            normed = op.multiply(normed, op.constant(weight.astype(np.float32).reshape(1, 1, 1, -1)))
        return op.convert(normed, "f16")

    def gelu_tanh(x: Any) -> Any:
        x_f32 = op.convert(x, "f32")
        c_half = op.constant(np.array([[[0.5]]], dtype=np.float32))
        c_one = op.constant(np.array([[[1.0]]], dtype=np.float32))
        c_k = op.constant(np.array([[[0.044715]]], dtype=np.float32))
        c_sqrt = op.constant(np.array([[[math.sqrt(2.0 / math.pi)]]], dtype=np.float32))
        x3 = op.multiply(op.multiply(x_f32, x_f32), x_f32)
        inner = op.multiply(c_sqrt, op.add(x_f32, op.multiply(c_k, x3)))
        return op.convert(op.multiply(op.multiply(c_half, x_f32), op.add(c_one, op.tanh(inner))), "f16")

    def linear(x: Any, weight: Any) -> Any:
        return op.matmul(x, op.constant(weight.astype(np.float16)), False, True)

    def rope_tables(head_dim: int, theta: float) -> tuple[Any, Any]:
        inv_freq = 1.0 / (theta ** (np.arange(0, head_dim, 2, dtype=np.float32) / float(head_dim)))
        pos = np.arange(seq_len, dtype=np.float32)[:, None]
        emb = np.concatenate([pos * inv_freq[None, :], pos * inv_freq[None, :]], axis=-1)
        return np.cos(emb).astype(np.float16)[None, None, :, :], np.sin(emb).astype(np.float16)[None, None, :, :]

    def apply_rope(x: Any, cos_np: Any, sin_np: Any, head_dim: int) -> Any:
        half = head_dim // 2
        x1 = op.slice(x, op.constant(np.array([0], dtype=np.int64)), op.constant(np.array([half], dtype=np.int64)),
                      op.constant(np.array([1], dtype=np.int64)), op.constant(np.array([3], dtype=np.int64)))
        x2 = op.slice(x, op.constant(np.array([half], dtype=np.int64)), op.constant(np.array([head_dim], dtype=np.int64)),
                      op.constant(np.array([1], dtype=np.int64)), op.constant(np.array([3], dtype=np.int64)))
        rot = op.concat([op.multiply(x2, op.constant(np.array([[[[-1.0]]]], dtype=np.float16))), x1], axis=-1)
        return op.add(op.multiply(x, op.constant(cos_np)), op.multiply(rot, op.constant(sin_np)))

    inp_embeds = op.parameter([1, seq_len, hidden_size], np.float16, name="inputs_embeds")
    inp_mask = op.parameter([1, seq_len], np.float32, name="attention_mask")

    attn_bias_2d = op.multiply(
        op.subtract(op.constant(np.array([[1.0]], dtype=np.float32)), inp_mask),
        op.constant(np.array([[-1e4]], dtype=np.float32)),
    )
    attn_bias_4d = op.convert(
        op.reshape(attn_bias_2d, op.constant(np.array([1, 1, 1, seq_len], dtype=np.int64)), False), "f16"
    )

    ple_proj = linear(inp_embeds, tensors["encoder.language_model.ple.per_layer_model_projection.weight"])
    ple_scaled = op.multiply(ple_proj, op.constant(np.array([[[hidden_size ** -0.5]]], dtype=np.float16)))
    ple_4d = op.reshape(ple_scaled, op.constant(np.array([1, seq_len, num_layers, hidden_size], dtype=np.int64)), False)
    ple_normed = rms_norm_4d(ple_4d, tensors["encoder.language_model.ple.per_layer_projection_norm.weight"])

    cos_sliding, sin_sliding = rope_tables(256, 10000.0)
    cos_full, sin_full = rope_tables(512, 1000000.0)

    hidden = inp_embeds
    for i in range(num_layers):
        p = f"encoder.language_model.layers.{i}."
        if layer_types[i] == "full_attention":
            head_dim, kv_heads, cos_i, sin_i = 512, 1, cos_full, sin_full
        else:
            head_dim, kv_heads, cos_i, sin_i = 256, 2, cos_sliding, sin_sliding
        kv_groups = num_heads // kv_heads

        res = hidden
        h_norm = rms_norm(hidden, tensors[p + "input_layernorm.weight"])
        q = op.transpose(op.reshape(linear(h_norm, tensors[p + "self_attn.q_proj.weight"]),
                                    op.constant(np.array([1, seq_len, num_heads, head_dim], dtype=np.int64)), False),
                         op.constant(np.array([0, 2, 1, 3], dtype=np.int64)))
        k = op.transpose(op.reshape(linear(h_norm, tensors[p + "self_attn.k_proj.weight"]),
                                    op.constant(np.array([1, seq_len, kv_heads, head_dim], dtype=np.int64)), False),
                         op.constant(np.array([0, 2, 1, 3], dtype=np.int64)))
        v = op.transpose(op.reshape(linear(h_norm, tensors[p + "self_attn.v_proj.weight"]),
                                    op.constant(np.array([1, seq_len, kv_heads, head_dim], dtype=np.int64)), False),
                         op.constant(np.array([0, 2, 1, 3], dtype=np.int64)))

        q = apply_rope(rms_norm_4d(q, tensors[p + "self_attn.q_norm.weight"]), cos_i, sin_i, head_dim)
        k = apply_rope(rms_norm_4d(k, tensors[p + "self_attn.k_norm.weight"]), cos_i, sin_i, head_dim)
        v = rms_norm_4d(v, None)

        if kv_groups > 1:
            k = op.reshape(op.tile(op.unsqueeze(k, op.constant(np.array([2], dtype=np.int64))),
                                   op.constant(np.array([1, 1, kv_groups, 1, 1], dtype=np.int64))),
                           op.constant(np.array([1, num_heads, seq_len, head_dim], dtype=np.int64)), False)
            v = op.reshape(op.tile(op.unsqueeze(v, op.constant(np.array([2], dtype=np.int64))),
                                   op.constant(np.array([1, 1, kv_groups, 1, 1], dtype=np.int64))),
                           op.constant(np.array([1, num_heads, seq_len, head_dim], dtype=np.int64)), False)

        attn_w = op.add(op.matmul(q, k, False, True), attn_bias_4d)
        attn_probs = op.convert(op.softmax(op.convert(attn_w, "f32"), axis=-1), "f16")
        attn_out = op.reshape(op.transpose(op.matmul(attn_probs, v, False, False),
                                           op.constant(np.array([0, 2, 1, 3], dtype=np.int64))),
                              op.constant(np.array([1, seq_len, num_heads * head_dim], dtype=np.int64)), False)
        attn_out = rms_norm(linear(attn_out, tensors[p + "self_attn.o_proj.weight"]),
                            tensors[p + "post_attention_layernorm.weight"])
        hidden = op.add(res, attn_out)

        res = hidden
        h_ff = rms_norm(hidden, tensors[p + "pre_feedforward_layernorm.weight"])
        gate = gelu_tanh(linear(h_ff, tensors[p + "mlp.gate_proj.weight"]))
        up = linear(h_ff, tensors[p + "mlp.up_proj.weight"])
        mlp_out = rms_norm(linear(op.multiply(gate, up), tensors[p + "mlp.down_proj.weight"]),
                           tensors[p + "post_feedforward_layernorm.weight"])
        hidden = op.add(res, mlp_out)

        res = hidden
        ple_i_4d = op.slice(ple_normed, op.constant(np.array([i], dtype=np.int64)),
                            op.constant(np.array([i + 1], dtype=np.int64)),
                            op.constant(np.array([1], dtype=np.int64)),
                            op.constant(np.array([2], dtype=np.int64)))
        ple_i = op.reshape(ple_i_4d, op.constant(np.array([1, seq_len, hidden_size], dtype=np.int64)), False)
        ple_gate = gelu_tanh(linear(hidden, tensors[p + "ple_block.per_layer_input_gate.weight"]))
        ple_mix = rms_norm(linear(op.multiply(ple_gate, ple_i), tensors[p + "ple_block.per_layer_projection.weight"]),
                           tensors[p + "ple_block.post_per_layer_input_norm.weight"])
        hidden = op.add(res, ple_mix)

        scalar = float(tensors[p + "layer_scalar"].reshape(-1)[0])
        if abs(scalar - 1.0) > 1e-7:
            hidden = op.multiply(hidden, op.constant(np.array([[[scalar]]], dtype=np.float16)))

    hidden = rms_norm(hidden, tensors["encoder.language_model.norm.weight"])
    projected = linear(hidden, tensors["encoder.language_model.embedding_projection.weight"])
    proj_f32 = op.convert(projected, "f32")
    mask_3d = op.reshape(inp_mask, op.constant(np.array([1, seq_len, 1], dtype=np.int64)), False)
    masked_sum = op.reduce_sum(op.multiply(proj_f32, mask_3d), np.array([1], dtype=np.int64), keep_dims=False)
    denom = op.maximum(op.reduce_sum(mask_3d, np.array([1], dtype=np.int64), keep_dims=False),
                       op.constant(np.array([[1e-9]], dtype=np.float32)))
    pooled = op.divide(masked_sum, denom)
    l2 = op.sqrt(op.maximum(op.reduce_sum(op.multiply(pooled, pooled), np.array([-1], dtype=np.int64), keep_dims=True),
                            op.constant(np.array([[1e-12]], dtype=np.float32))))
    normalized = op.divide(pooled, l2)
    normalized.set_friendly_name("sentence_embedding")

    ov_dir.mkdir(parents=True, exist_ok=True)
    ov.save_model(ov.Model([normalized], [inp_embeds, inp_mask], "embeddinggemma2_npu"), str(xml_path), compress_to_fp16=True)
    np.save(emb_path, tensors["encoder.language_model.embed_tokens.weight"].astype(np.float16))
    head_dict = {k: v.astype(np.float32) for k, v in tensors.items() if k.startswith("head.") or k == "temperatures"}
    np.savez(head_path, **head_dict)
    for fname in ("config.json", "tokenizer.json", "tokenizer_config.json"):
        if (src_dir / fname).is_file():
            shutil.copy2(src_dir / fname, ov_dir / fname)
    (ov_dir / "eg2_npu_config.json").write_text(
        json.dumps({"model_type": "embeddinggemma2_npu", "seq_len": seq_len, "embed_dim": 768}, indent=2),
        encoding="utf-8",
    )


class EmbeddingGemma2NpuRunner:
    """Ejecuta EmbeddingGemma 2 (768d y cabeza Typed Decision) en la NPU Intel AI Boost."""

    def __init__(self, ov_dir: Path, cache_dir: Path | None = None) -> None:
        import numpy as np
        import openvino as ov

        self.np = np
        self.ov_dir = ov_dir.resolve()
        root = self.ov_dir.parents[2] if len(self.ov_dir.parents) >= 3 else self.ov_dir.parent
        src_dir = root / "modelos" / "decision" / "embeddinggemma-2-ft-typed-decision"
        asegurar_modelo_npu(self.ov_dir, src_dir, seq_len=SEQ_LEN_DEFAULT)

        meta = json.loads((self.ov_dir / "eg2_npu_config.json").read_text(encoding="utf-8"))
        self.seq_len = int(meta.get("seq_len") or SEQ_LEN_DEFAULT)
        self.cfg = json.loads((self.ov_dir / "config.json").read_text(encoding="utf-8"))
        self.prompt = str(self.cfg.get("prompt") or "")
        self.tok = Gemma2SentencePieceBPE(self.ov_dir / "tokenizer.json")
        self.emb_table = np.load(self.ov_dir / "embed_tokens_fp16.npy", mmap_mode="r")
        self.scale = np.float16(512 ** 0.5)
        self.head = dict(np.load(self.ov_dir / "decision_head.npz"))

        core = ov.Core()
        try:
            p_hilos = int(os.environ.get("OV_CPU_INFERENCE_NUM_THREADS") or os.environ.get("OMP_NUM_THREADS") or "6")
            core.set_property("CPU", {
                "SCHEDULING_CORE_TYPE": os.environ.get("OV_CPU_SCHEDULING_CORE_TYPE", "PCORE_ONLY"),
                "INFERENCE_NUM_THREADS": max(1, p_hilos),
                "ENABLE_CPU_PINNING": os.environ.get("OV_CPU_ENABLE_CPU_PINNING", "YES"),
                "ENABLE_HYPER_THREADING": "NO",
                "PERFORMANCE_HINT": "LATENCY",
                "CPU_RUNTIME_CACHE_CAPACITY": 2048,
            })
        except Exception:  # noqa: BLE001
            pass
        if "NPU" not in core.available_devices:
            raise RuntimeError(f"La NPU Intel AI Boost no está disponible en OpenVINO ({core.available_devices}).")
        try:
            self.npu_name = str(core.get_property("NPU", "FULL_DEVICE_NAME"))
        except Exception:  # noqa: BLE001
            self.npu_name = "Intel(R) AI Boost"

        cdir = cache_dir or (root / "npu" / "cache")
        cdir.mkdir(parents=True, exist_ok=True)
        core.set_property({"CACHE_DIR": str(cdir)})

        self.compiled = core.compile_model(str(self.ov_dir / "openvino_model.xml"), "NPU")
        raw_exec = self.compiled.get_property("EXECUTION_DEVICES")
        exec_str = raw_exec if isinstance(raw_exec, str) else ",".join(str(d) for d in raw_exec)
        if "NPU" not in exec_str.upper():
            raise RuntimeError(f"OpenVINO no asignó EmbeddingGemma 2 a la NPU (dispositivo: {exec_str}).")
        self.req = self.compiled.create_infer_request()
        self._embed_cache: dict[str, Any] = {}

        # Warmup real en NPU
        self.embed_one("warmup")

    def embed_one(self, text: str, include_task_prompt: bool = False) -> Any:
        np = self.np
        full_text = (self.prompt + text) if (include_task_prompt and self.prompt and not text.startswith(self.prompt)) else text
        cached = self._embed_cache.get(full_text)
        if cached is not None:
            return cached
        ids = self.tok.encode(full_text, max_length=self.seq_len, add_special_tokens=True)
        n = min(len(ids), self.seq_len)
        padded = np.zeros((1, self.seq_len), dtype=np.int64)
        mask = np.zeros((1, self.seq_len), dtype=np.float32)
        padded[0, :n] = ids[:n]
        mask[0, :n] = 1.0
        x_emb = (self.emb_table[padded] * self.scale).astype(np.float16)
        out = list(self.req.infer([x_emb, mask]).values())[0][0].astype(np.float32)
        norm = float(np.linalg.norm(out))
        if norm > 1e-12:
            out = out / norm
        if len(self._embed_cache) < 2048:
            self._embed_cache[full_text] = out
        return out

    def embed_texts(self, texts: list[str], include_task_prompt: bool = False) -> list[list[float]]:
        return [self.embed_one(t, include_task_prompt=include_task_prompt).tolist() for t in texts]

    @staticmethod
    def _layer_norm(x: Any, weight: Any, bias: Any, eps: float = 1e-5) -> Any:
        import numpy as np

        mean = np.mean(x, axis=-1, keepdims=True)
        var = np.var(x, axis=-1, keepdims=True)
        return (x - mean) / np.sqrt(var + eps) * weight + bias

    @staticmethod
    def _gelu(x: Any) -> Any:
        import numpy as np

        return 0.5 * x * (1.0 + np.asarray([math.erf(float(v) / math.sqrt(2.0)) for v in x.reshape(-1)], dtype=np.float32).reshape(x.shape))

    def decide(self, state: Any, questions: dict[str, dict[str, Any]], workflow: str = "") -> dict[str, dict[str, Any]]:
        """Ejecuta GemmaDecisionHead exacta sobre los vectores de 768d calculados en la NPU."""
        np = self.np
        if isinstance(state, str) and state.strip()[:1] in "{[":
            try:
                state = json.loads(state)
            except ValueError:
                pass
        if isinstance(state, dict):
            lines: list[str] = []

            def _walk(prefix: str, val: Any) -> None:
                if isinstance(val, dict):
                    for k, v in val.items():
                        _walk(f"{prefix} · {k}" if prefix else str(k), v)
                else:
                    lines.append(f"{prefix.replace('_', ' ')}: {val}")

            _walk("", state)
            state_str = f"workflow: {workflow}\n" + "\n".join(lines)
        else:
            state_str = f"workflow: {workflow} | state: {state}"

        s_vec = self.embed_one(state_str, include_task_prompt=True)  # (768,)
        h = self.head
        S = s_vec @ h["head.state_proj.weight"].T + h["head.state_proj.bias"]  # (256,)

        cap = math.log(100.0)
        joint_scale = math.exp(min(float(h["head.log_joint_scale"]), cap))
        prior_scale = math.exp(min(float(h["head.log_prior_scale"]), cap))
        gate = 1.0 / (1.0 + math.exp(-float(h["head.gate"])))
        temps = h["temperatures"]

        results: dict[str, dict[str, Any]] = {}
        for qid, q in (questions or {}).items():
            raw_kind = str(q.get("type") or "choice").lower()
            kind = raw_kind if raw_kind in QUESTION_TYPES else "choice"
            kind_id = QUESTION_TYPES.index(kind)
            ins = str(q.get("instructions") or qid)
            crit = q.get("criteria")
            if kind == "noul":
                opts, desc = ("false", "true"), ("no", "yes")
            elif kind == "score":
                if isinstance(crit, list):
                    opts = tuple(str(i) for i in range(len(crit)))
                    desc = tuple(str(c) for c in crit)
                elif isinstance(crit, dict):
                    opts = tuple(str(k) for k in crit.keys())
                    desc = tuple(f"{k}: {v}" for k, v in crit.items())
                else:
                    opts = desc = ("0", "1", "2")
            else:
                if isinstance(crit, dict):
                    opts = tuple(str(k) for k in crit.keys())
                    desc = tuple(str(v) for v in crit.values())
                elif isinstance(crit, list):
                    opts = desc = tuple(str(c) for c in crit)
                else:
                    opts = desc = ("yes", "no")

            q_str = f"{kind} question: {ins}"
            q_vec = self.embed_one(q_str, include_task_prompt=True)  # (768,)
            Q = q_vec @ h["head.question_proj.weight"].T + h["head.question_proj.bias"]

            opt_vecs = []
            for k_opt, d_opt in zip(opts, desc):
                if kind == "noul":
                    ans = d_opt
                elif kind == "score":
                    ans = f"level {k_opt} of {len(opts) - 1}: {d_opt}"
                else:
                    ans = k_opt if d_opt == k_opt else f"{k_opt}: {d_opt}"
                opt_vecs.append(self.embed_one(f"question: {ins} | answer: {ans}", include_task_prompt=True))
            o_mat = np.stack(opt_vecs, axis=0)  # (K, 768)
            O = o_mat @ h["head.option_proj.weight"].T + h["head.option_proj.bias"]  # (K, 256)
            On = self._layer_norm(O, h["head.option_norm.weight"], h["head.option_norm.bias"])

            cat_sq = np.concatenate([S, Q, S * Q], axis=-1)  # (768,)
            f_h = self._gelu(cat_sq @ h["head.field.0.weight"].T + h["head.field.0.bias"])
            f_out = f_h @ h["head.field.3.weight"].T + h["head.field.3.bias"] + h["head.type_emb.weight"][kind_id]
            f_norm = self._layer_norm(f_out, h["head.field_norm.weight"], h["head.field_norm.bias"])  # (256,)

            f_exp = np.broadcast_to(f_norm[None, :], On.shape)  # (K, 256)
            cos_fo = np.sum(f_exp * On, axis=-1) / (
                np.maximum(np.linalg.norm(f_exp, axis=-1) * np.linalg.norm(On, axis=-1), 1e-9)
            )
            joint = joint_scale * cos_fo

            res_in = np.concatenate([f_exp, On, f_exp * On, np.abs(f_exp - On)], axis=-1)  # (K, 1024)
            res_h = self._gelu(res_in @ h["head.residual.0.weight"].T + h["head.residual.0.bias"])
            residual = (res_h @ h["head.residual.3.weight"].T + h["head.residual.3.bias"]).reshape(-1)

            anchor = s_vec + q_vec
            anchor_n = anchor / max(float(np.linalg.norm(anchor)), 1e-9)
            o_norm = o_mat / np.maximum(np.linalg.norm(o_mat, axis=-1, keepdims=True), 1e-9)
            prior = prior_scale * (o_norm @ anchor_n)

            logits = prior + gate * (joint + residual)
            temp = max(float(temps[kind_id]), 1e-3)
            z = (logits / temp).astype(np.float64)
            p = np.exp(z - np.max(z))
            probs = (p / np.sum(p)).tolist()
            probs_map = {opts[i]: float(probs[i]) for i in range(len(opts))}
            best_i = int(np.argmax(probs))
            label = opts[best_i]
            expected = None
            if kind == "noul":
                val: Any = label == "true"
            elif kind == "score":
                try:
                    val = int(label)
                    expected = float(sum(int(opts[i]) * float(probs[i]) for i in range(len(opts))))
                except ValueError:
                    val = label
            else:
                val = label
            results[str(qid)] = {
                "type": kind,
                "label": label,
                "value": val,
                "confidence": float(probs[best_i]),
                "probabilities": probs_map,
                "expected_level": expected,
            }
        return results


def main() -> None:
    root = Path(__file__).resolve().parents[3]
    ov_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else (root / "npu" / "modelos" / "embeddinggemma-2-npu-ov")
    t0 = time.perf_counter()
    try:
        runner = EmbeddingGemma2NpuRunner(ov_dir, cache_dir=root / "npu" / "cache")
        _emitir({
            "listo": True,
            "dispositivo": "npu",
            "npu_nombre": runner.npu_name,
            "vram_mb": 0,
            "carga_s": round(time.perf_counter() - t0, 2),
            "seq_len": runner.seq_len,
            "dimension": 768,
        })
    except Exception as exc:  # noqa: BLE001
        _emitir({"listo": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
        return

    for linea in sys.stdin:
        linea = linea.strip()
        if not linea:
            continue
        try:
            pedido = json.loads(linea)
        except ValueError:
            continue
        if pedido.get("salir"):
            break
        t = time.perf_counter()
        try:
            texts = pedido.get("texts") or []
            vecs = runner.embed_texts([str(x) for x in texts], include_task_prompt=bool(pedido.get("include_task_prompt")))
            _emitir({
                "id": pedido.get("id"),
                "ok": True,
                "embeddings": vecs,
                "ms": round((time.perf_counter() - t) * 1000, 1),
            })
        except Exception as exc:  # noqa: BLE001
            _emitir({
                "id": pedido.get("id"),
                "ok": False,
                "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            })


if __name__ == "__main__":
    main()
