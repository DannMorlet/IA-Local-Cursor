"""Worker persistente en la NPU (Intel AI Boost) para Modelos de Decisión OpenVINO.

Corre en «NPU drivers\\venv\\Scripts\\python.exe» (openvino, openvino_tokenizers, numpy),
aislado de CUDA y sin consumir VRAM de la RTX 5060.

Protocolo por stdin/stdout, una línea JSON por petición (mismo contrato que decision_worker.py):
  entrada: {"id": 1, "workflow": "...", "state": ..., "questions": {...}}
  salida:  {"id": 1, "ok": true, "answers": {...}, "ms": 215.0}
La primera línea emitida al cargar es {"listo": true, ...} o {"listo": false, "error": "..."}.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

# El stdout se reserva estrictamente para el protocolo JSON en UTF-8; diagnósticos a stderr.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
_CANAL = sys.stdout
sys.stdout = sys.stderr


def _emitir(obj: dict[str, Any]) -> None:
    _CANAL.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _CANAL.flush()


class _ByteLevelBPE:
    """Tokenizador ByteLevel BPE en Python puro desde tokenizer.json (paridad HF ModernBERT)."""

    def __init__(self, tokenizer_json: Path) -> None:
        raw = json.loads(tokenizer_json.read_text(encoding="utf-8"))
        model = raw["model"]
        self.vocab: dict[str, int] = dict(model["vocab"])
        self.merges: dict[tuple[str, str], int] = {}
        for rank, item in enumerate(model.get("merges") or []):
            a, b = item if isinstance(item, (list, tuple)) else item.split(" ", 1)
            self.merges[(a, b)] = rank

        self.added: dict[str, int] = {}
        for t in raw.get("added_tokens", []):
            self.added[t["content"]] = int(t["id"])
            self.vocab.setdefault(t["content"], int(t["id"]))

        self.unk_id = self.added.get("[UNK]", self.vocab.get("[UNK]", 50280))
        self.cls_id = self.added.get("[CLS]", self.vocab.get("[CLS]", 50281))
        self.sep_id = self.added.get("[SEP]", self.vocab.get("[SEP]", 50282))
        self.pad_id = self.added.get("[PAD]", self.vocab.get("[PAD]", 50283))
        self.mask_id = self.added.get("[MASK]", self.vocab.get("[MASK]", 50284))
        self.mask_token = "[MASK]"

        added_sorted = sorted((k for k in self.added if k), key=len, reverse=True)
        self._added_re = re.compile("|".join(re.escape(k) for k in added_sorted)) if added_sorted else None
        self._byte_enc = self._bytes_to_unicode()
        self._bpe_cache: dict[str, tuple[str, ...]] = {}

    @staticmethod
    def _bytes_to_unicode() -> dict[int, str]:
        bs = (
            list(range(ord("!"), ord("~") + 1))
            + list(range(ord("¡"), ord("¬") + 1))
            + list(range(ord("®"), ord("ÿ") + 1))
        )
        cs = bs[:]
        n = 0
        for b in range(256):
            if b not in bs:
                bs.append(b)
                cs.append(256 + n)
                n += 1
        return dict(zip(bs, [chr(c) for c in cs]))

    @staticmethod
    def _gpt2_split(text: str) -> list[str]:
        tokens: list[str] = []
        i, n = 0, len(text)
        while i < n:
            m = re.match(r"'(?:[sdmt]|ll|ve|re)", text[i:], re.I)
            if m:
                tokens.append(m.group(0))
                i += len(m.group(0))
                continue
            if text[i] == " " and i + 1 < n:
                nxt_cat = unicodedata.category(text[i + 1])[0]
                if nxt_cat in ("L", "N"):
                    j = i + 2
                    while j < n and unicodedata.category(text[j])[0] == nxt_cat:
                        j += 1
                    tokens.append(text[i:j])
                    i = j
                    continue
                if not text[i + 1].isspace():
                    j = i + 2
                    while j < n and not text[j].isspace() and unicodedata.category(text[j])[0] not in ("L", "N"):
                        j += 1
                    tokens.append(text[i:j])
                    i = j
                    continue
            cat = unicodedata.category(text[i])[0]
            if cat in ("L", "N"):
                j = i + 1
                while j < n and unicodedata.category(text[j])[0] == cat:
                    j += 1
                tokens.append(text[i:j])
                i = j
                continue
            if not text[i].isspace():
                j = i + 1
                while j < n and not text[j].isspace() and unicodedata.category(text[j])[0] not in ("L", "N"):
                    j += 1
                tokens.append(text[i:j])
                i = j
                continue
            j = i + 1
            while j < n and text[j].isspace():
                j += 1
            if j < n and text[j - 1] == " " and j - i > 1:
                tokens.append(text[i : j - 1])
                i = j - 1
            else:
                tokens.append(text[i:j])
                i = j
        return tokens

    def _bpe(self, token: str) -> tuple[str, ...]:
        cached = self._bpe_cache.get(token)
        if cached is not None:
            return cached
        word = tuple(token)
        if len(word) <= 1:
            self._bpe_cache[token] = word
            return word
        pairs = {(word[i], word[i + 1]) for i in range(len(word) - 1)}
        while pairs:
            bigram = min(pairs, key=lambda p: self.merges.get(p, 10**9))
            if bigram not in self.merges:
                break
            first, second = bigram
            new_word: list[str] = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                    new_word.extend(word[i:j])
                    i = j
                except ValueError:
                    new_word.extend(word[i:])
                    break
                if i < len(word) - 1 and word[i] == first and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = {(word[i], word[i + 1]) for i in range(len(word) - 1)}
        if len(self._bpe_cache) < 20000:
            self._bpe_cache[token] = word
        return word

    def encode(self, text: str, max_tokens: int | None = None) -> list[int]:
        text = unicodedata.normalize("NFC", text)
        ids: list[int] = []
        pos = 0
        matches = list(self._added_re.finditer(text)) if self._added_re else []
        for m in matches + [None]:
            end = m.start() if m else len(text)
            if end > pos:
                for chunk in self._gpt2_split(text[pos:end]):
                    b = "".join(self._byte_enc[x] for x in chunk.encode("utf-8"))
                    for sub in self._bpe(b):
                        ids.append(self.vocab.get(sub, self.unk_id))
                        if max_tokens and len(ids) >= max_tokens:
                            return ids[:max_tokens]
            if m:
                ids.append(self.added[m.group(0)])
                if max_tokens and len(ids) >= max_tokens:
                    return ids[:max_tokens]
                pos = m.end()
        return ids[:max_tokens] if max_tokens else ids


class _OpenVINOTokWrapper:
    """Usa un tokenizador compilado con openvino_tokenizers (p. ej. SentencePiece/Unigram)."""

    def __init__(self, core: Any, tok_xml: Path, tokenizer_json: Path) -> None:
        import numpy as np  # noqa: F401
        import openvino_tokenizers  # noqa: F401 — registra la extensión CustomOp de tokenizadores

        self.np = np
        comp = core.compile_model(str(tok_xml), "CPU")
        self.req = comp.create_infer_request()
        raw = json.loads(tokenizer_json.read_text(encoding="utf-8")) if tokenizer_json.is_file() else {}
        added = {t["content"]: int(t["id"]) for t in raw.get("added_tokens", [])}
        vocab = raw.get("model", {}).get("vocab")
        if isinstance(vocab, dict):
            added.update({k: int(v) for k, v in vocab.items() if k.startswith(("[", "<"))})
        elif isinstance(vocab, list):
            for idx, item in enumerate(vocab):
                if isinstance(item, list) and item and isinstance(item[0], str) and item[0].startswith(("[", "<")):
                    added.setdefault(item[0], idx)

        def _pick(cands: tuple[str, ...], default: int) -> tuple[str, int]:
            for c in cands:
                if c in added:
                    return c, added[c]
            return cands[0], default

        _, self.cls_id = _pick(("[CLS]", "<bos>", "<s>"), 2)
        _, self.sep_id = _pick(("[SEP]", "<eos>", "</s>"), 1)
        _, self.pad_id = _pick(("[PAD]", "<pad>"), 0)
        self.mask_token, self.mask_id = _pick(("[MASK]", "<mask>"), 4)

    def encode(self, text: str, max_tokens: int | None = None) -> list[int]:
        out = self.req.infer([text])
        arr = out.get("input_ids") if isinstance(out, dict) else list(out.values())[0]
        flat = arr.reshape(-1).tolist()
        # Quitar CLS/SEP automáticos si el pipeline OV Tokenizer los añadió alrededor.
        if len(flat) >= 2 and flat[0] == self.cls_id and flat[-1] == self.sep_id:
            flat = flat[1:-1]
        elif len(flat) >= 1 and flat[0] == self.cls_id:
            flat = flat[1:]
        ids = [int(x) for x in flat]
        return ids[:max_tokens] if max_tokens else ids


_QTYPES = {"choice": 0, "score": 1, "noul": 2}
_QTYPE_NAMES = {0: "choice", 1: "score", 2: "noul"}


def _render_criterion(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _render_question_options(q: dict[str, Any]) -> tuple[str, list[str], list[str], str]:
    """Devuelve (tipo, claves_retorno, textos_renderizados, instrucciones)."""
    qtype = str(q.get("type") or "choice").strip().lower()
    if qtype not in _QTYPES:
        qtype = "choice"
    ins = str(q.get("instructions") or "").strip()
    crit = q.get("criteria")

    if qtype == "noul":
        c = crit if isinstance(crit, dict) else {}
        f_txt = _render_criterion(c["false"]) if c.get("false") not in (None, "") else "no, the statement does not hold"
        t_txt = _render_criterion(c["true"]) if c.get("true") not in (None, "") else "yes, the statement holds"
        return "noul", ["false", "true"], [f"false: {f_txt}", f"true: {t_txt}"], ins

    if qtype == "score":
        if isinstance(crit, dict):
            pares = list(crit.items())
        elif isinstance(crit, list):
            pares = [(str(i), v) for i, v in enumerate(crit)]
        else:
            pares = [("0", "low"), ("1", "medium"), ("2", "high")]
        keys = [str(k) for k, _ in pares]
        opts = [f"level {i}: {_render_criterion(v)}" for i, (_, v) in enumerate(pares)]
        return "score", keys, opts, ins

    # choice
    if isinstance(crit, dict):
        pares = list(crit.items())
    elif isinstance(crit, list):
        pares = [(str(v), "") for v in crit]
    else:
        pares = [("yes", ""), ("no", "")]
    keys = [str(k) for k, _ in pares]
    opts = [
        str(k) if v is None or v == "" else f"{k}: {_render_criterion(v)}"
        for k, v in pares
    ]
    return "choice", keys, opts, ins


def _cargar_tokenizer(core: Any, ruta: Path):
    tok_xml = ruta / "openvino_tokenizer.xml"
    tok_json = ruta / "tokenizer.json"
    if not tok_json.is_file() and (ruta / "tokenizer" / "tokenizer.json").is_file():
        tok_json = ruta / "tokenizer" / "tokenizer.json"
    if tok_xml.is_file():
        return _OpenVINOTokWrapper(core, tok_xml, tok_json)
    if tok_json.is_file():
        raw = json.loads(tok_json.read_text(encoding="utf-8"))
        mtype = (raw.get("model") or {}).get("type", "")
        pre_type = (raw.get("pre_tokenizer") or {}).get("type", "")
        if mtype == "BPE" and pre_type in ("ByteLevel", ""):
            return _ByteLevelBPE(tok_json)
    raise RuntimeError("El modelo NPU no trae openvino_tokenizer.xml ni un tokenizer BPE compatible.")


def _leer_config_modelo(ruta: Path) -> dict[str, Any]:
    for nombre in ("decision_config.json", "rl_agent_config.json"):
        p = ruta / nombre
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
    return {}


def main() -> None:
    if len(sys.argv) < 2:
        _emitir({"listo": False, "error": "Falta la ruta del modelo OpenVINO para NPU."})
        return

    ruta = Path(sys.argv[1])
    seq_len = int(sys.argv[2]) if len(sys.argv) > 2 and str(sys.argv[2]).isdigit() else 512
    max_opts = 32

    if (ruta / "eg2_npu_config.json").is_file():
        try:
            app_cloud = Path(__file__).resolve().parents[1]
            if str(app_cloud) not in sys.path:
                sys.path.insert(0, str(app_cloud))
            from matick_cloud.embedding_npu_worker import EmbeddingGemma2NpuRunner

            t0 = time.perf_counter()
            runner = EmbeddingGemma2NpuRunner(ruta, cache_dir=ruta.parent.parent / "cache")
            _emitir({
                "listo": True,
                "dispositivo": "npu",
                "npu_nombre": runner.npu_name,
                "vram_mb": 0,
                "carga_s": round(time.perf_counter() - t0, 2),
                "seq_len": runner.seq_len,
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
                ans = runner.decide(
                    pedido.get("state", ""),
                    pedido.get("questions") or {},
                    workflow=str(pedido.get("workflow") or ""),
                )
                for a in (ans or {}).values():
                    if isinstance(a, dict) and "expected" not in a and "expected_level" in a:
                        a["expected"] = a["expected_level"]
                _emitir({
                    "id": pedido.get("id"),
                    "ok": True,
                    "answers": ans,
                    "ms": round((time.perf_counter() - t) * 1000, 1),
                })
            except Exception as exc:  # noqa: BLE001
                _emitir({
                    "id": pedido.get("id"),
                    "ok": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                })
        return

    try:
        import numpy as np
        import openvino as ov
        try:
            import openvino_tokenizers  # noqa: F401 — debe importarse ANTES de ov.Core()
        except ImportError:
            pass

        xml = ruta / "openvino_model.xml"
        if not xml.is_file():
            raise FileNotFoundError(f"No existe openvino_model.xml en {ruta}")

        t0 = time.perf_counter()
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
        dispositivos = list(core.available_devices)
        if "NPU" not in dispositivos:
            raise RuntimeError(f"No se detectó la NPU Intel AI Boost (disponibles: {dispositivos}).")

        npu_name = ""
        try:
            npu_name = str(core.get_property("NPU", "FULL_DEVICE_NAME"))
        except Exception:  # noqa: BLE001
            npu_name = "Intel(R) AI Boost"

        cache_dir = ruta.parent.parent / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        core.set_property({"CACHE_DIR": str(cache_dir)})

        cfg = _leer_config_modelo(ruta)
        max_len = min(int(cfg.get("max_len") or seq_len), seq_len)
        head_max_len = int(cfg.get("head_max_len") or 256)
        temps_list = cfg.get("temperature") or [1.0, 1.0, 1.0]
        temps_bucket = cfg.get("temperature_by_options") or {}

        tok = _cargar_tokenizer(core, ruta)
        ov_model = core.read_model(str(xml))
        inps = ov_model.inputs
        if len(inps) < 5:
            raise RuntimeError(f"Grafo OpenVINO inesperado ({len(inps)} entradas); se esperan 5 entradas Laya.")

        # Forma estática obligatoria en NPU Intel: dinámicas fallan en ze_graph_ext_wrappers.
        shapes: dict[Any, list[int]] = {
            inps[0]: [1, max_len],
            inps[1]: [1, max_len],
            inps[2]: [1, max_opts],
            inps[3]: [1, max_opts],
            inps[4]: [1],
        }
        ov_model.reshape(shapes)
        compiled = core.compile_model(ov_model, "NPU")
        raw_exec = compiled.get_property("EXECUTION_DEVICES")
        exec_str = raw_exec if isinstance(raw_exec, str) else ",".join(str(d) for d in raw_exec)
        if "NPU" not in exec_str.upper():
            raise RuntimeError(f"OpenVINO no asignó el modelo a NPU (ejecutando en: {exec_str}).")

        req = compiled.create_infer_request()
        # Prueba de calentamiento real para verificar inferencia en NPU antes de decir «listo».
        warm_ids = np.full((1, max_len), tok.pad_id, dtype=np.int64)
        warm_ids[0, 0] = tok.cls_id
        warm_ids[0, 1] = tok.mask_id
        warm_ids[0, 2] = tok.mask_id
        warm_ids[0, 3] = tok.sep_id
        warm_mask = np.zeros((1, max_len), dtype=np.int64)
        warm_mask[0, :4] = 1
        warm_mpos = np.zeros((1, max_opts), dtype=np.int64)
        warm_mpos[0, 0], warm_mpos[0, 1] = 1, 2
        warm_mmask = np.zeros((1, max_opts), dtype=bool)
        warm_mmask[0, :2] = True
        req.infer([warm_ids, warm_mask, warm_mpos, warm_mmask, np.zeros((1,), dtype=np.int64)])

        carga_s = round(time.perf_counter() - t0, 2)
        _emitir({
            "listo": True,
            "dispositivo": "npu",
            "npu_nombre": npu_name,
            "vram_mb": 0,
            "carga_s": carga_s,
            "seq_len": max_len,
        })
    except Exception as exc:  # noqa: BLE001
        _emitir({"listo": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
        return

    def _temperatura(qtype_id: int, k: int) -> float:
        size = "2" if k <= 2 else "3-5" if k <= 5 else "6-10" if k <= 10 else "11+"
        bucket = f"{_QTYPE_NAMES[qtype_id]}:{size}"
        raw_t = temps_bucket.get(bucket, temps_list[qtype_id] if qtype_id < len(temps_list) else 1.0)
        try:
            t = float(raw_t)
        except (TypeError, ValueError):
            t = 1.0
        return max(0.5, min(5.0, t))

    def _evaluar_pregunta(state_text: str, q: dict[str, Any]) -> dict[str, Any]:
        qtype, keys, opt_texts, ins = _render_question_options(q)
        keys = keys[:max_opts]
        opt_texts = opt_texts[:max_opts]
        k = len(keys)

        opt_ids: list[list[int]] = []
        for ot in opt_texts:
            cleaned = ot.replace(tok.mask_token, " ")
            opt_ids.append([tok.mask_id] + tok.encode(" " + cleaned, max_tokens=48))

        opt_budget = head_max_len - sum(len(o) for o in opt_ids)
        if opt_budget < 16:
            per = max(4, (head_max_len - 16) // max(1, len(opt_ids)))
            opt_ids = [o[:per] for o in opt_ids]
            opt_budget = head_max_len - sum(len(o) for o in opt_ids)

        head_ids = tok.encode(f"{qtype} question: {ins.replace(tok.mask_token, ' ')}")[: max(8, opt_budget)]
        ids: list[int] = [tok.cls_id] + head_ids + [tok.sep_id]
        markers: list[int] = []
        for o in opt_ids:
            markers.append(len(ids))
            ids.extend(o)
        ids.append(tok.sep_id)

        room = max(0, max_len - len(ids) - 1)
        if room > 0:
            ids.extend(tok.encode(state_text, max_tokens=room))
        ids = (ids + [tok.sep_id])[:max_len]

        s_ids = np.full((1, max_len), tok.pad_id, dtype=np.int64)
        s_mask = np.zeros((1, max_len), dtype=np.int64)
        s_ids[0, : len(ids)] = ids
        s_mask[0, : len(ids)] = 1

        s_mpos = np.zeros((1, max_opts), dtype=np.int64)
        s_mmask = np.zeros((1, max_opts), dtype=bool)
        s_mpos[0, :k] = markers
        s_mmask[0, :k] = True

        qtype_id = _QTYPES[qtype]
        out = req.infer([s_ids, s_mask, s_mpos, s_mmask, np.array([qtype_id], dtype=np.int64)])
        raw_logits = out.get("logits") if isinstance(out, dict) else list(out.values())[0]
        logits = raw_logits[0, :k].astype(np.float64)
        z = logits / _temperatura(qtype_id, k)
        p = np.exp(z - np.max(z))
        probs_arr = (p / np.sum(p)).tolist()
        probs_map = {keys[i]: float(probs_arr[i]) for i in range(k)}
        best_i = int(np.argmax(probs_arr))
        label = keys[best_i]
        conf = float(probs_arr[best_i])
        expected = None
        if qtype == "noul":
            val: Any = (label == "true")
        elif qtype == "score":
            try:
                val = int(label)
                expected = float(sum(int(keys[i]) * float(probs_arr[i]) for i in range(k)))
            except ValueError:
                val = label
        else:
            val = label
        return {
            "type": qtype,
            "label": label,
            "value": val,
            "confidence": conf,
            "probabilities": probs_map,
            "expected": expected,
        }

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
            state_raw = pedido.get("state", "")
            if isinstance(state_raw, str):
                state_str = state_raw
            else:
                state_str = json.dumps(state_raw, ensure_ascii=False)
            questions = pedido.get("questions") or {}
            answers = {str(qid): _evaluar_pregunta(state_str, qspec) for qid, qspec in questions.items()}
            _emitir({
                "id": pedido.get("id"),
                "ok": True,
                "answers": answers,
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
