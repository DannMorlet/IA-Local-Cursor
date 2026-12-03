#!/usr/bin/env python3
r"""Buki.cpp · EmbeddingGemma 2 (arquitectura `gemma-embedding2`) sobre la RTX 5060.

Port fiel del grafo oficial de llama.cpp (`src/models/gemma-embedding2.cpp`) al runtime de Buki:
- Carga del GGUF con `cargar_gguf_nvme_dma` (NVMe mmap -> RAM pinned -> VRAM por DMA, Q8_0/BF16/F32).
- 24 capas: 5 de ventana deslizante simétrica (±512 tokens, 4 cabezas Q / 2 KV de 256, RoPE NEOX base 1e4)
  por cada capa global (4 cabezas Q / 1 KV de 512, RoPE NEOX base 1e6). Atención bidireccional, escala 1.0
  (q_norm/k_norm por cabeza, v con rms_norm sin peso).
- Embeddings por capa (PLE) proyectados desde la entrada, FFN GELU(tanh) con compuerta, escala por capa.
- Salida: output_norm -> proyección 512->768 -> pooling medio -> normalización L2.
- Tokenizador `gemma4` (BPE estilo SPM: espacios -> '▁', división por saltos de línea, rangos de merges,
  bytes de respaldo <0xXX>, BOS + EOS), igual que `llama-vocab.cpp`.

Sin llama.cpp, sin procesos externos: todo corre dentro de Matick.
"""
from __future__ import annotations

import heapq
import math
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F

ROOT_MATICK = Path(__file__).resolve().parents[1]
EMBEDDING_DIR = Path(os.environ.get("MATICK_EMBEDDING_DIR", str(ROOT_MATICK / "Embedding Gemma 2"))).resolve()
MODELO_DEFAULT = EMBEDDING_DIR / "embeddinggemma-2-Q8_0.gguf"
MMPROJ_DEFAULT = EMBEDDING_DIR / "mmproj-embeddinggemma-2-Q8_0.gguf"


def cargar_tensores_filtrados(ruta: Path, prefijos: tuple[str, ...], device: torch.device) -> dict[str, torch.Tensor]:
    """Carga sólo los tensores cuyo nombre empieza con `prefijos` (NVMe mmap -> GPU, FP32)."""
    import mmap

    from motor.gguf import _decodificar_q8_0, inspeccionar_gguf

    info = inspeccionar_gguf(ruta)
    base = int(info["data_start"])
    salida: dict[str, torch.Tensor] = {}
    with Path(ruta).open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        for it in info["infos"]:
            nombre = str(it["name"])
            if not nombre.startswith(prefijos):
                continue
            ini = base + int(it["offset"])
            nb = int(it["nbytes"])
            forma = list(it["shape"])
            tipo = int(it["ggml_type"])
            crudo = mm[ini:ini + nb]
            if tipo == 0:
                t = torch.frombuffer(bytearray(crudo), dtype=torch.float32).view(forma)
            elif tipo == 1:
                t = torch.frombuffer(bytearray(crudo), dtype=torch.float16).view(forma).float()
            elif tipo == 30:
                t = torch.frombuffer(bytearray(crudo), dtype=torch.bfloat16).view(forma).float()
            elif tipo == 8:
                t = _decodificar_q8_0(crudo, forma).float()
            else:
                raise ValueError(f"Tipo GGML no soportado en {nombre}: {tipo}")
            salida[nombre] = t.to(device)
    return salida


class BukiAudioGemma4:
    """Codificador de audio `gemma4a` (Conformer; port de tools/mtmd/models/gemma4a.cpp) dentro de Buki."""

    SR = 16000
    N_FFT = 512
    VENTANA = 320  # 20 ms
    SALTO = 160  # 10 ms
    SEGMENTO_S = 30
    CHUNK = 12  # attention_chunk_size
    PASADO = 12  # attention_context_left - 1

    def __init__(self, mmproj: Path, device: torch.device) -> None:
        meta = leer_metadatos_gguf(mmproj)
        self.device = device
        self.n_mel = int(meta["clip.audio.num_mel_bins"])
        self.n_embd = int(meta["clip.audio.embedding_length"])
        self.n_head = int(meta["clip.audio.attention.head_count"])
        self.n_layer = int(meta["clip.audio.block_count"])
        self.d_head = self.n_embd // self.n_head
        self.eps = 1e-6  # llama.cpp lo fija a 1e-6 (el GGUF trae un valor erróneo de la conversión)
        self.w = cargar_tensores_filtrados(mmproj, ("a.", "mm.a."), device)
        # Gemma4ClippableLinear: límites por peso (input_min/max, output_min/max)
        self.limites: dict[str, tuple[float, float, float, float]] = {}
        for nombre in list(self.w):
            if nombre.endswith(".weight"):
                base = nombre[: -len(".weight")]
                vals = [self.w.get(f"{base}.{s}") for s in ("input_min", "input_max", "output_min", "output_max")]
                if any(v is not None for v in vals):
                    d = (-math.inf, math.inf, -math.inf, math.inf)
                    self.limites[nombre] = tuple(float(v.reshape(-1)[0]) if v is not None else d[i] for i, v in enumerate(vals))  # type: ignore[assignment]
        self._preparar_mel()
        self._preparar_rpe()

    # -- espectrograma log-mel ----------------------------------------------
    def _preparar_mel(self) -> None:
        ventana = torch.zeros(self.N_FFT, dtype=torch.float64)
        i = torch.arange(self.VENTANA, dtype=torch.float64)
        ventana[: self.VENTANA] = 0.5 - 0.5 * torch.cos(2.0 * math.pi * i / self.VENTANA)
        self.ventana = ventana.to(self.device)
        n_bins = self.N_FFT // 2 + 1

        def hz_a_mel(f: float) -> float:
            return 2595.0 * math.log10(1.0 + f / 700.0)

        def mel_a_hz(m: float) -> float:
            return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

        m_lo, m_hi = hz_a_mel(0.0), hz_a_mel(self.SR / 2.0)
        hz = [mel_a_hz(m_lo + (m_hi - m_lo) * (k / (self.n_mel + 1))) for k in range(self.n_mel + 2)]
        paso = self.SR / self.N_FFT
        fil = np.zeros((self.n_mel, n_bins), dtype=np.float64)
        for m in range(self.n_mel):
            fl, fc, fr = hz[m], hz[m + 1], hz[m + 2]
            dl, dr = max(1e-30, fc - fl), max(1e-30, fr - fc)
            for k in range(n_bins):
                f = k * paso
                if fl <= f <= fc:
                    fil[m, k] = (f - fl) / dl
                elif fc < f <= fr:
                    fil[m, k] = (fr - f) / dr
        self.filtros = torch.from_numpy(fil).to(self.device)

    def log_mel(self, muestras: np.ndarray) -> torch.Tensor:
        """Un segmento (<=30 s) -> [frames, n_mel], igual que mtmd_audio_preprocessor_gemma4a."""
        n = int(len(muestras))
        pad_izq = self.VENTANA // 2
        pt_frames = int((n + pad_izq - (self.VENTANA + 1)) / self.SALTO) + 1
        necesarios = (pt_frames - 1) * self.SALTO + self.N_FFT
        total_pad = max(necesarios - n, pad_izq)
        x = torch.zeros(total_pad + n, dtype=torch.float64, device=self.device)
        x[pad_izq:pad_izq + n] = torch.from_numpy(np.asarray(muestras, dtype=np.float64)).to(self.device)
        n_frames = (x.shape[0] - self.N_FFT) // self.SALTO + 1
        marcos = x.unfold(0, self.N_FFT, self.SALTO)[:n_frames] * self.ventana
        mag = torch.fft.rfft(marcos, n=self.N_FFT).abs()
        mel = (mag @ self.filtros.T).clamp_min(0.001).log()
        return mel[: min(n_frames, pt_frames)].float()

    # -- posiciones relativas sinusoidales (13 posiciones: 12..0) -------------
    def _preparar_rpe(self) -> None:
        nts = self.n_embd // 2
        inc = math.log(10000.0) / max(nts - 1, 1)
        inv = torch.exp(-torch.arange(nts, dtype=torch.float64) * inc)
        dist = torch.arange(self.PASADO + 1, dtype=torch.float64)  # distancia d = consulta - clave
        ang = dist[:, None] * inv[None, :]
        self.senos_rpe = torch.cat([ang.sin(), ang.cos()], dim=1).float().to(self.device)  # [13, n_embd]

    def _mm(self, nombre: str, x: torch.Tensor) -> torch.Tensor:
        lim = self.limites.get(nombre)
        if lim is not None:
            x = x.clamp(lim[0], lim[1])
        y = x @ self.w[nombre].T
        if lim is not None:
            y = y.clamp(lim[2], lim[3])
        return y

    def _conv_sscp(self, x: torch.Tensor, i: int) -> torch.Tensor:
        # x: [1, C, T, F]; tiempo: 1 de relleno a cada lado (estado frío = ceros), frecuencia: padding=1
        x = F.pad(x, (0, 0, 1, 1))
        x = F.conv2d(x, self.w[f"a.conv1d.{i}.weight"], self.w.get(f"a.conv1d.{i}.bias"), stride=2, padding=(0, 1))
        nw = self.w.get(f"a.conv1d.{i}.norm.weight")
        if nw is not None:  # LayerNorm sobre canales, sin sesgo
            x = x.permute(0, 2, 3, 1)
            x = F.layer_norm(x, (x.shape[-1],), eps=1e-6) * nw
            x = x.permute(0, 3, 1, 2)
        return F.relu(x)

    def _atencion(self, il: int, h: torch.Tensor) -> torch.Tensor:
        b = f"a.blk.{il}."
        N = h.shape[0]
        H, D = self.n_head, self.d_head
        q = self._mm(b + "attn_q.weight", h).view(N, H, D)
        k = self._mm(b + "attn_k.weight", h).view(N, H, D)
        v = self._mm(b + "attn_v.weight", h).view(N, H, D)
        q = q * ((1.0 / math.sqrt(D)) / math.log(2.0))
        if b + "per_dim_scale.weight" in self.w:
            q = q * self.w[b + "per_dim_scale.weight"]
        k = k * (math.log(1.0 + math.e) / math.log(2.0))
        if b + "per_dim_k_scale.weight" in self.w:
            k = k * self.w[b + "per_dim_k_scale.weight"]
        # Ventana causal local: cada cuadro ve los 12 anteriores (incluido él mismo), sin cuadros futuros
        P = self.PASADO
        kp = F.pad(k, (0, 0, 0, 0, P, 0))  # [P+N, H, D] con ceros al inicio (estado frío)
        vp = F.pad(v, (0, 0, 0, 0, P, 0))
        idx = torch.arange(N, device=h.device)[:, None] + torch.arange(P + 1, device=h.device)[None, :]  # [N, 13]
        kw = kp[idx]  # [N, 13, H, D]; columna j -> posición i - P + j, distancia d = P - j
        vw = vp[idx]
        ac = torch.einsum("nhd,njhd->nhj", q, kw)
        if b + "attn_k_rel.weight" in self.w:
            prel = (self.senos_rpe @ self.w[b + "attn_k_rel.weight"].T).view(P + 1, H, D)  # [d, H, D]
            prel = prel.flip(0)  # columna j <-> distancia P - j
            ac = ac + torch.einsum("nhd,jhd->nhj", q, prel)
        s = 50.0 * torch.tanh(ac / 50.0)
        pos_clave = torch.arange(N, device=h.device)[:, None] - P + torch.arange(P + 1, device=h.device)[None, :]
        dist = P - torch.arange(P + 1, device=h.device)[None, :]
        valido = (pos_clave >= 0) & (dist < P)  # distancia 12 queda fuera (gq - gk < max_past)
        s = s.masked_fill(~valido[:, None, :], -1e9)
        a = torch.softmax(s, dim=-1)
        out = torch.einsum("nhj,njhd->nhd", a, vw).reshape(N, H * D)
        return self._mm(b + "attn_out.weight", out)

    def _conv_modulo(self, il: int, h: torch.Tensor) -> torch.Tensor:
        b = f"a.blk.{il}."
        x = self._mm(b + "conv_pw1.weight", h)
        d = x.shape[1] // 2
        x = x[:, :d] * torch.sigmoid(x[:, d:])
        kdw = self.w[b + "conv_dw.weight"]  # [C, K]
        K = kdw.shape[1]
        xp = F.pad(x.T, (K - 1, 0))  # causal: K-1 ceros a la izquierda
        x = F.conv1d(xp[None], kdw[:, None, :], groups=kdw.shape[0])[0].T
        if b + "conv_dw.bias" in self.w:
            x = x + self.w[b + "conv_dw.bias"]
        # el GGUF trae intercambiados conv_norm / norm_conv: "norm_conv" es la norma tras la conv depthwise
        if b + "norm_conv.weight" in self.w:
            x = _rms(x, self.w[b + "norm_conv.weight"], self.eps)
        x = F.silu(x)
        return self._mm(b + "conv_pw2.weight", x)

    def _ffn(self, il: int, h: torch.Tensor, suf: str) -> torch.Tensor:
        b = f"a.blk.{il}."
        x = _rms(h, self.w[b + f"ffn_norm{suf}.weight"], self.eps)
        x = F.silu(self._mm(b + f"ffn_up{suf}.weight", x))
        x = self._mm(b + f"ffn_down{suf}.weight", x)
        if b + f"ffn_post_norm{suf}.weight" in self.w:
            x = _rms(x, self.w[b + f"ffn_post_norm{suf}.weight"], self.eps)
        return x

    @torch.inference_mode()
    def _codificar_segmento(self, muestras: np.ndarray) -> torch.Tensor:
        mel = self.log_mel(muestras)  # [T, F]
        x = mel[None, None]  # [1, 1, T, F]
        for i in range(2):
            x = self._conv_sscp(x, i)
        _, C, T, Fq = x.shape
        x = x[0].permute(1, 2, 0).reshape(T, Fq * C)  # rasgo = f*C + c
        x = self._mm("a.input_projection.weight", x)
        if "a.input_projection.bias" in self.w:
            x = x + self.w["a.input_projection.bias"]
        for il in range(self.n_layer):
            b = f"a.blk.{il}."
            res = x
            res = res + 0.5 * self._ffn(il, res, "")
            h = _rms(res, self.w[b + "attn_pre_norm.weight"], self.eps)
            a = self._atencion(il, h)
            if b + "attn_post_norm.weight" in self.w:
                a = _rms(a, self.w[b + "attn_post_norm.weight"], self.eps)
            res = res + a
            # "conv_norm" del GGUF es la norma previa al módulo de convolución
            h = _rms(res, self.w[b + "conv_norm.weight"], self.eps)
            res = res + self._conv_modulo(il, h)
            res = res + 0.5 * self._ffn(il, res, "_1")
            x = _rms(res, self.w[b + "ln2.weight"], self.eps) if b + "ln2.weight" in self.w else res
        if "a.pre_encode.out.weight" in self.w:
            x = self._mm("a.pre_encode.out.weight", x)
            if "a.pre_encode.out.bias" in self.w:
                x = x + self.w["a.pre_encode.out.bias"]
        x = _rms(x, self.w.get("mm.a.soft_emb_norm.weight"), self.eps)
        return self._mm("mm.a.input_projection.weight", x)  # [N, 512]

    @staticmethod
    def leer_audio(audio: Any) -> np.ndarray:
        """WAV (bytes/ruta) o arreglo -> mono float32 a 16 kHz."""
        import io
        import wave

        if isinstance(audio, np.ndarray):
            return audio.astype(np.float32)
        datos = Path(audio).read_bytes() if isinstance(audio, (str, Path)) else bytes(audio)
        with wave.open(io.BytesIO(datos), "rb") as wf:
            sr, ch, sw = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
            crudo = wf.readframes(wf.getnframes())
        if sw == 2:
            x = np.frombuffer(crudo, dtype="<i2").astype(np.float32) / 32768.0
        elif sw == 4:
            x = np.frombuffer(crudo, dtype="<i4").astype(np.float32) / 2147483648.0
        elif sw == 1:
            x = (np.frombuffer(crudo, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        else:
            raise ValueError(f"WAV de {sw * 8} bits no soportado")
        if ch > 1:
            x = x.reshape(-1, ch).mean(axis=1)
        if sr != BukiAudioGemma4.SR:
            from scipy.signal import resample_poly

            g = math.gcd(sr, BukiAudioGemma4.SR)
            x = resample_poly(x, BukiAudioGemma4.SR // g, sr // g).astype(np.float32)
        return x

    def codificar(self, audio: Any) -> list[torch.Tensor]:
        x = self.leer_audio(audio)
        seg = self.SEGMENTO_S * self.SR
        return [self._codificar_segmento(x[i:i + seg]) for i in range(0, max(len(x), 1), seg) if len(x[i:i + seg]) > self.VENTANA + 1]


class BukiVisionGemma4:
    """Codificador de visión `gemma4v` (port de tools/mtmd/models/gemma4v.cpp) dentro de Buki."""

    def __init__(self, mmproj: Path, device: torch.device) -> None:
        meta = leer_metadatos_gguf(mmproj)
        self.device = device
        self.patch = int(meta["clip.vision.patch_size"])
        self.n_embd = int(meta["clip.vision.embedding_length"])
        self.n_head = int(meta["clip.vision.attention.head_count"])
        self.n_layer = int(meta["clip.vision.block_count"])
        self.eps = float(meta.get("clip.vision.attention.layer_norm_epsilon", 1e-6))
        self.merge = int(meta.get("clip.vision.projector.scale_factor", 3))
        self.mean = [float(v) for v in meta.get("clip.vision.image_mean", [0.0, 0.0, 0.0])]
        self.std = [float(v) for v in meta.get("clip.vision.image_std", [1.0, 1.0, 1.0])]
        self.rope_theta = 100.0
        area = self.patch * self.patch * self.merge * self.merge
        self.min_pix = 70 * area
        self.max_pix = 1120 * area
        self.w = cargar_tensores_filtrados(mmproj, ("v.", "mm.input_projection"), device)

    # tamaño destino: img_tool::calc_size_preserved_ratio (alineado a patch*merge, 70..1120 tokens)
    def tamano_destino(self, ancho: int, alto: int) -> tuple[int, int]:
        a = self.patch * self.merge

        def redondear(x: float) -> int:
            q = x / a
            return int(math.floor(q + 0.5) if q >= 0 else math.ceil(q - 0.5)) * a

        w_bar = max(a, redondear(ancho))
        h_bar = max(a, redondear(alto))
        if w_bar * h_bar > self.max_pix:
            beta = math.sqrt(alto * ancho / self.max_pix)
            h_bar = max(a, int(math.floor(alto / beta / a)) * a)
            w_bar = max(a, int(math.floor(ancho / beta / a)) * a)
        elif w_bar * h_bar < self.min_pix:
            beta = math.sqrt(self.min_pix / (alto * ancho))
            h_bar = int(math.ceil(alto * beta / a)) * a
            w_bar = int(math.ceil(ancho * beta / a)) * a
        return w_bar, h_bar

    def preprocesar(self, imagen: Any) -> torch.Tensor:
        from PIL import Image

        if isinstance(imagen, (bytes, bytearray)):
            import io

            imagen = Image.open(io.BytesIO(imagen))
        elif isinstance(imagen, (str, Path)):
            imagen = Image.open(imagen)
        im = imagen.convert("RGB")
        w, h = self.tamano_destino(*im.size)
        if (w, h) != im.size:
            im = im.resize((w, h), Image.Resampling.BICUBIC)  # Pillow == resize_pillow de mtmd
        arr = torch.from_numpy(np.asarray(im, dtype=np.float32) / 255.0)  # [H, W, 3]
        mean = torch.tensor(self.mean)
        std = torch.tensor(self.std)
        arr = (arr - mean) / std
        return arr.permute(2, 0, 1).contiguous()  # [3, H, W]

    def _rope2d(self, x: torch.Tensor, px: torch.Tensor, py: torch.Tensor) -> torch.Tensor:
        d = x.shape[-1]
        mitad = d // 2

        def neox(seg: torch.Tensor, pos: torch.Tensor) -> torch.Tensor:
            return _rope_neox(seg, pos, self.rope_theta, seg.shape[-1])

        return torch.cat([neox(x[..., :mitad], px), neox(x[..., mitad:], py)], dim=-1)

    @torch.inference_mode()
    def codificar(self, imagen: Any) -> torch.Tensor:
        w = self.w
        dev = self.device
        pix = self.preprocesar(imagen).to(dev)
        H, W = pix.shape[1:]
        nx, ny = W // self.patch, H // self.patch
        x = pix * 2.0 - 1.0  # patches = 2 * (patches - 0.5)
        x = F.conv2d(x[None], w["v.patch_embd.weight"], stride=self.patch)  # [1, C, ny, nx]
        x = x[0].flatten(1).T  # [P, C], índice = y*nx + x
        P = x.shape[0]
        idx = torch.arange(P, device=dev)
        px, py = idx % nx, idx // nx
        tabla = w["v.position_embd.weight"]  # [2, n_pos, C]
        x = x + tabla[0].index_select(0, px) + tabla[1].index_select(0, py)
        hd = self.n_embd // self.n_head
        for il in range(self.n_layer):
            b = f"v.blk.{il}."
            h = _rms(x, w[b + "ln1.weight"], self.eps)
            q = (h @ w[b + "attn_q.weight"].T).view(P, self.n_head, hd)
            k = (h @ w[b + "attn_k.weight"].T).view(P, self.n_head, hd)
            v = (h @ w[b + "attn_v.weight"].T).view(P, self.n_head, hd)
            q = _rms(q, w[b + "attn_q_norm.weight"], self.eps)
            k = _rms(k, w[b + "attn_k_norm.weight"], self.eps)
            q = self._rope2d(q, px, py)
            k = self._rope2d(k, px, py)
            v = _rms(v, None, self.eps)
            qh, kh, vh = q.transpose(0, 1), k.transpose(0, 1), v.transpose(0, 1)
            if dev.type == "cuda":
                # FP16 + Flash Attention: evita materializar P×P en FP32 (9,576 parches = ~4 GB)
                a = F.scaled_dot_product_attention(qh.half(), kh.half(), vh.half(), scale=1.0).float()
            else:
                a = F.scaled_dot_product_attention(qh, kh, vh, scale=1.0)
            a = a.transpose(0, 1).reshape(P, self.n_embd) @ w[b + "attn_out.weight"].T
            a = _rms(a, w[b + "attn_post_norm.weight"], self.eps)
            x = x + a
            h = _rms(x, w[b + "ln2.weight"], self.eps)
            f = F.gelu(h @ w[b + "ffn_gate.weight"].T, approximate="tanh") * (h @ w[b + "ffn_up.weight"].T)
            f = f @ w[b + "ffn_down.weight"].T
            f = _rms(f, w[b + "ffn_post_norm.weight"], self.eps)
            x = x + f
        # Gemma4VisionPooler: promedio 3x3 sobre la rejilla de parches, luego * sqrt(n_embd)
        g = x.T.reshape(1, self.n_embd, ny, nx)
        g = F.avg_pool2d(g, kernel_size=self.merge, stride=self.merge)
        oy, ox = g.shape[2], g.shape[3]
        x = g[0].reshape(self.n_embd, oy * ox).T * math.sqrt(self.n_embd)
        if "v.std_bias" in w and "v.std_scale" in w:
            x = (x - w["v.std_bias"]) * w["v.std_scale"]
        x = _rms(x, None, self.eps)
        return x @ w["mm.input_projection.weight"].T  # [N, 512]

_TAM_TIPO = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_FMT_TIPO = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


def leer_metadatos_gguf(ruta: Path) -> dict[str, Any]:
    """Lee TODOS los metadatos KV del GGUF (incluidos arreglos: vocabulario, merges, patrones por capa)."""
    with Path(ruta).open("rb") as f:
        cab = f.read(24)
        if cab[:4] != b"GGUF":
            raise ValueError(f"No es GGUF: {ruta}")
        n_kv = struct.unpack_from("<Q", cab, 16)[0]

        def leer(n: int) -> bytes:
            b = f.read(n)
            if len(b) != n:
                raise EOFError("GGUF truncado")
            return b

        def rstr() -> str:
            (ln,) = struct.unpack("<Q", leer(8))
            return leer(ln).decode("utf-8", errors="replace")

        def rval(tipo: int) -> Any:
            if tipo == 8:
                return rstr()
            if tipo == 9:
                at, ln = struct.unpack("<IQ", leer(12))
                if at == 8:
                    return [rstr() for _ in range(ln)]
                tam = _TAM_TIPO[at]
                return list(struct.unpack("<" + _FMT_TIPO[at] * ln, leer(tam * ln)))
            return struct.unpack("<" + _FMT_TIPO[tipo], leer(_TAM_TIPO[tipo]))[0]

        meta: dict[str, Any] = {}
        for _ in range(n_kv):
            k = rstr()
            (tipo,) = struct.unpack("<I", leer(4))
            meta[k] = rval(tipo)
        return meta


# ---------------------------------------------------------------------------
# Tokenizador gemma4 (BPE con merges por rango, espacios como '▁')
# ---------------------------------------------------------------------------

class TokenizadorGemma4:
    ESPACIO = "▁"

    def __init__(self, meta: dict[str, Any]) -> None:
        tokens: list[str] = meta["tokenizer.ggml.tokens"]
        tipos: list[int] = meta.get("tokenizer.ggml.token_type") or [1] * len(tokens)
        self.token_a_id: dict[str, int] = {}
        for i, t in enumerate(tokens):
            self.token_a_id.setdefault(t, i)
        self.rangos: dict[tuple[str, str], int] = {}
        for r, m in enumerate(meta["tokenizer.ggml.merges"]):
            i = m.find(" ", 1)
            if i > 0:
                self.rangos.setdefault((m[:i], m[i + 1:]), r)
        self.bos = int(meta.get("tokenizer.ggml.bos_token_id", 2))
        self.eos = int(meta.get("tokenizer.ggml.eos_token_id", 1))
        self.add_bos = True  # llama.cpp fuerza BOS para gemma4
        self.add_eos = bool(meta.get("tokenizer.ggml.add_eos_token", True))
        # Tokens especiales/de control (tipo 3 control, 4 definidos por usuario) se reconocen en el texto
        self._especiales = sorted(
            (t for t, ty in zip(tokens, tipos) if ty in (3, 4) and len(t) > 1),
            key=len, reverse=True,
        )
        self._re_especiales = re.compile("|".join(re.escape(t) for t in self._especiales)) if self._especiales else None

    def _bpe(self, palabra: str) -> list[int]:
        if not palabra:
            return []
        if palabra.strip("\n") == "":
            tid = self.token_a_id.get(palabra)
            if tid is not None:
                return [tid]
        simbolos = list(palabra)  # caracteres UTF-8 completos
        n = len(simbolos)
        prev = list(range(-1, n - 1))
        sig = list(range(1, n + 1))
        sig[-1] = -1
        vivos = [True] * n
        heap: list[tuple[int, int, int, str, str]] = []

        def agregar(i: int, j: int) -> None:
            if i < 0 or j < 0:
                return
            r = self.rangos.get((simbolos[i], simbolos[j]))
            if r is not None:
                heapq.heappush(heap, (r, i, j, simbolos[i], simbolos[j]))

        for i in range(n - 1):
            agregar(i, i + 1)
        while heap:
            r, i, j, a, b = heapq.heappop(heap)
            if not vivos[i] or not vivos[j] or sig[i] != j or simbolos[i] != a or simbolos[j] != b:
                continue
            simbolos[i] = a + b
            vivos[j] = False
            sig[i] = sig[j]
            if sig[j] >= 0:
                prev[sig[j]] = i
            agregar(prev[i], i)
            agregar(i, sig[i])
        ids: list[int] = []
        i = 0
        while i != -1 and i < n:
            if vivos[i]:
                s = simbolos[i]
                tid = self.token_a_id.get(s)
                if tid is not None:
                    ids.append(tid)
                else:
                    for byte in s.encode("utf-8"):
                        bt = self.token_a_id.get(f"<0x{byte:02X}>")
                        if bt is not None:
                            ids.append(bt)
            i = sig[i]
        return ids

    def _texto_plano(self, texto: str) -> list[int]:
        texto = texto.replace(" ", self.ESPACIO)
        ids: list[int] = []
        for palabra in re.findall(r"[^\n]+|\n+", texto):
            ids.extend(self._bpe(palabra))
        return ids

    def codificar(self, texto: str, especiales: bool = True, parsear_especiales: bool = True) -> list[int]:
        ids: list[int] = [self.bos] if (especiales and self.add_bos) else []
        if parsear_especiales and self._re_especiales is not None:
            pos = 0
            for m in self._re_especiales.finditer(texto):
                ids.extend(self._texto_plano(texto[pos:m.start()]))
                ids.append(self.token_a_id[m.group(0)])
                pos = m.end()
            ids.extend(self._texto_plano(texto[pos:]))
        else:
            ids.extend(self._texto_plano(texto))
        if especiales and self.add_eos:
            ids.append(self.eos)
        return ids


# ---------------------------------------------------------------------------
# Red gemma-embedding2 en PyTorch CUDA (runtime Buki)
# ---------------------------------------------------------------------------

def _rms(x: torch.Tensor, w: torch.Tensor | None, eps: float) -> torch.Tensor:
    y = x * torch.rsqrt(x.pow(2).mean(dim=-1, keepdim=True) + eps)
    return y * w if w is not None else y


def _rope_neox(x: torch.Tensor, pos: torch.Tensor, base: float, n_rot: int) -> torch.Tensor:
    # x: [T, H, D]; NEOX: rota las dos mitades de las primeras n_rot dimensiones
    d2 = n_rot // 2
    inv = base ** (-torch.arange(0, d2, device=x.device, dtype=torch.float64) * 2.0 / n_rot)
    ang = pos.to(torch.float64)[:, None] * inv[None, :]
    cos = ang.cos().to(x.dtype)[:, None, :]
    sin = ang.sin().to(x.dtype)[:, None, :]
    x1, x2 = x[..., :d2], x[..., d2:n_rot]
    rot = torch.cat([x1 * cos - x2 * sin, x2 * cos + x1 * sin], dim=-1)
    return torch.cat([rot, x[..., n_rot:]], dim=-1) if n_rot < x.shape[-1] else rot


class BukiEmbeddingGemma2:
    """EmbeddingGemma 2 de texto ejecutado por Buki en la GPU (sin llama.cpp)."""

    DIM = 768

    def __init__(self, modelo: Path = MODELO_DEFAULT, device: str | None = None, max_tokens: int = 2048,
                 mmproj: Path = MMPROJ_DEFAULT) -> None:
        self.modelo = Path(modelo)
        self.mmproj = Path(mmproj)
        self.vision: BukiVisionGemma4 | None = None
        self.audio: BukiAudioGemma4 | None = None
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.max_tokens = int(max_tokens)
        self._lock = threading.Lock()
        self.cargado = False
        self.carga_ms = 0.0
        self.stats_carga: dict[str, Any] = {}

    # -- carga -------------------------------------------------------------
    def cargar(self) -> None:
        with self._lock:
            if self.cargado:
                return
            t0 = time.perf_counter()
            meta = leer_metadatos_gguf(self.modelo)
            arq = meta.get("general.architecture")
            if arq != "gemma-embedding2":
                raise ValueError(f"Arquitectura no soportada por Buki: {arq}")
            p = "gemma-embedding2."
            self.n_layer = int(meta[p + "block_count"])
            self.n_embd = int(meta[p + "embedding_length"])
            self.n_head = int(meta[p + "attention.head_count"])
            self.n_embd_pl = int(meta[p + "embedding_length_per_layer_input"])
            self.eps = float(meta[p + "attention.layer_norm_rms_epsilon"])
            self.base_full = float(meta[p + "rope.freq_base"])
            self.base_swa = float(meta.get(p + "rope.freq_base_swa", self.base_full))
            self.head_full = int(meta[p + "attention.key_length"])
            self.head_swa = int(meta.get(p + "attention.key_length_swa", self.head_full))
            self.rot_full = int(meta.get(p + "rope.dimension_count", self.head_full))
            self.rot_swa = int(meta.get(p + "rope.dimension_count_swa", self.head_swa))
            self.n_swa = int(meta[p + "attention.sliding_window"])
            kv = meta.get(p + "attention.head_count_kv", self.n_head)
            self.n_head_kv = list(kv) if isinstance(kv, list) else [int(kv)] * self.n_layer
            patron = meta.get(p + "attention.sliding_window_pattern")
            if isinstance(patron, list):
                self.es_swa = [bool(v) for v in patron]
            else:
                n = int(patron) if patron else 6
                self.es_swa = [(il % n) < (n - 1) for il in range(self.n_layer)]
            self.tokenizador = TokenizadorGemma4(meta)

            if self.device.type == "cuda":
                from motor.buki_cpp import cargar_gguf_nvme_dma

                _, pesos, stats = cargar_gguf_nvme_dma(self.modelo, self.device, torch.float32, validar_arquitectura=False)
            else:
                from motor.gguf import cargar_tensores_gguf

                _, pesos = cargar_tensores_gguf(self.modelo)
                pesos = {k: v.float() for k, v in pesos.items()}
                stats = {}
            self.w = pesos
            self.stats_carga = stats
            self.cargado = True
            self.carga_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    # -- red ---------------------------------------------------------------
    def _capa(self, il: int, x: torch.Tensor, ple: torch.Tensor, pos: torch.Tensor, mascara_swa: torch.Tensor | None) -> torch.Tensor:
        w = self.w
        b = f"blk.{il}."
        T = x.shape[0]
        swa = self.es_swa[il]
        hd = self.head_swa if swa else self.head_full
        n_rot = self.rot_swa if swa else self.rot_full
        base = self.base_swa if swa else self.base_full
        nh, nkv = self.n_head, int(self.n_head_kv[il])

        h = _rms(x, w[b + "attn_norm.weight"], self.eps)
        q = (h @ w[b + "attn_q.weight"].T).view(T, nh, hd)
        k = (h @ w[b + "attn_k.weight"].T).view(T, nkv, hd)
        v = (h @ w[b + "attn_v.weight"].T).view(T, nkv, hd)
        q = _rms(q, w[b + "attn_q_norm.weight"], self.eps)
        k = _rms(k, w[b + "attn_k_norm.weight"], self.eps)
        v = _rms(v, None, self.eps)
        q = _rope_neox(q, pos, base, n_rot)
        k = _rope_neox(k, pos, base, n_rot)
        if nkv != nh:
            k = k.repeat_interleave(nh // nkv, dim=1)
            v = v.repeat_interleave(nh // nkv, dim=1)
        # [H, T, D]
        qh, kh, vh = q.transpose(0, 1), k.transpose(0, 1), v.transpose(0, 1)
        mascara = mascara_swa if swa else None
        att = F.scaled_dot_product_attention(qh, kh, vh, attn_mask=mascara, scale=1.0)
        att = att.transpose(0, 1).reshape(T, nh * hd)
        att = att @ w[b + "attn_output.weight"].T
        att = _rms(att, w[b + "post_attention_norm.weight"], self.eps)
        attn_out = att + x

        h = _rms(attn_out, w[b + "ffn_norm.weight"], self.eps)
        g = F.gelu(h @ w[b + "ffn_gate.weight"].T, approximate="tanh")
        u = h @ w[b + "ffn_up.weight"].T
        f = (g * u) @ w[b + "ffn_down.weight"].T
        f = _rms(f, w[b + "post_ffw_norm.weight"], self.eps)
        cur = f + attn_out

        pe_in = cur
        gt = F.gelu(cur @ w[b + "inp_gate.weight"].T, approximate="tanh")
        gt = gt * ple[:, il, :]
        gt = gt @ w[b + "proj.weight"].T
        gt = _rms(gt, w[b + "post_norm.weight"], self.eps)
        cur = pe_in + gt
        return cur * w[b + "layer_output_scale.weight"]

    @torch.inference_mode()
    def _hacia_adelante(self, ids: list[int] | None = None, partes: list[Any] | None = None) -> torch.Tensor:
        """Pasa una secuencia por la red de texto.

        `partes` mezcla listas de ids de tokens (se escalan por sqrt(n_embd)) y tensores [N, 512] de
        embeddings crudos (imagen/audio ya proyectados, que NO se escalan, igual que llama.cpp).
        """
        w = self.w
        dev = self.device
        if partes is None:
            partes = [ids or []]
        trozos = []
        for p in partes:
            if isinstance(p, torch.Tensor):
                trozos.append(p.to(device=dev, dtype=torch.float32))
            elif p:
                tok = torch.tensor(p, dtype=torch.long, device=dev)
                trozos.append(w["token_embd.weight"].index_select(0, tok) * math.sqrt(self.n_embd))
        x = torch.cat(trozos, dim=0)
        T = x.shape[0]
        pos = torch.arange(T, device=dev)
        ple = (x @ w["per_layer_model_proj.weight"].T) * (1.0 / math.sqrt(self.n_embd))
        ple = _rms(ple.view(T, self.n_layer, self.n_embd_pl), w["per_layer_proj_norm.weight"], self.eps)
        mascara_swa = None
        mitad = self.n_swa // 2
        if T > mitad + 1:
            d = pos[None, :] - pos[:, None]
            mascara_swa = (d >= -mitad) & (d <= mitad)
        for il in range(self.n_layer):
            x = self._capa(il, x, ple, pos, mascara_swa)
        x = _rms(x, w["output_norm.weight"], self.eps)
        x = x @ w["output.weight"].T  # proyectar por token == proyectar tras el pooling medio
        return x.mean(dim=0)

    def tokens(self, texto: str) -> list[int]:
        self.cargar()
        return self.tokenizador.codificar(texto)

    def embed_texto(self, texto: str) -> np.ndarray:
        self.cargar()
        ids = self.tokenizador.codificar(texto)
        if len(ids) > self.max_tokens:
            ids = ids[: self.max_tokens - 1] + [self.tokenizador.eos]
        with self._lock:
            v = self._hacia_adelante(ids).float().cpu().numpy()
        n = float(np.linalg.norm(v))
        return (v / (n if n > 1e-12 else 1.0)).astype(np.float32)

    # -- visión (gemma4v del mmproj) ----------------------------------------
    def embed_imagen(self, imagen: "Any", contexto: str = "") -> np.ndarray:
        """Embedding multimodal: BOS <|image> [tokens de imagen] <image|> contexto EOS, como llama-server."""
        self.cargar()
        if self.vision is None:
            self.vision = BukiVisionGemma4(self.mmproj, self.device)
        with self._lock:
            img_tok = self.vision.codificar(imagen)
            tk = self.tokenizador
            antes = [tk.bos] + tk.codificar("<|image>", especiales=False)
            despues = tk.codificar("<image|>" + (contexto or ""), especiales=False) + [tk.eos]
            v = self._hacia_adelante(partes=[antes, img_tok, despues]).float().cpu().numpy()
        n = float(np.linalg.norm(v))
        return (v / (n if n > 1e-12 else 1.0)).astype(np.float32)

    # -- audio (gemma4a del mmproj) -----------------------------------------
    def embed_audio(self, audio: Any, contexto: str = "") -> np.ndarray:
        """Embedding multimodal: BOS <|audio> [tokens de audio] <audio|> contexto EOS, como llama-server."""
        self.cargar()
        if self.audio is None:
            self.audio = BukiAudioGemma4(self.mmproj, self.device)
        with self._lock:
            segmentos = self.audio.codificar(audio)
            tk = self.tokenizador
            # un solo par de marcas envuelve todos los segmentos de 30 s (cada uno codificado por separado)
            partes: list[Any] = [[tk.bos] + tk.codificar("<|audio>", especiales=False)]
            partes += segmentos
            partes.append(tk.codificar("<audio|>" + (contexto or ""), especiales=False) + [tk.eos])
            v = self._hacia_adelante(partes=partes).float().cpu().numpy()
        n = float(np.linalg.norm(v))
        return (v / (n if n > 1e-12 else 1.0)).astype(np.float32)

    def estado(self) -> dict[str, Any]:
        return {
            "motor": "Buki.cpp · EmbeddingGemma 2 (gemma-embedding2)",
            "audio": "gemma4a cargado" if self.audio is not None else "gemma4a bajo demanda",
            "vision": "gemma4v cargada" if self.vision is not None else "gemma4v bajo demanda",
            "dispositivo": str(self.device),
            "gpu": torch.cuda.get_device_name(self.device) if self.device.type == "cuda" else "CPU",
            "cargado": self.cargado,
            "carga_ms": self.carga_ms,
            "dim": self.DIM,
            **({"nvme_dma": self.stats_carga} if self.stats_carga else {}),
        }
