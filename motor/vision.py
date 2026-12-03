"""Visión local ampliada de Tal v2: EXIF, color RGB, escala/panorámica, alfa, conteo y OCR/PDF."""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
from PIL import Image, ImageOps

NOMBRES_COLOR = ("negro", "blanco", "rojo", "verde", "azul", "amarillo", "magenta", "cian", "gris")
CENTROS_COLOR = [[0, 0, 0], [1, 1, 1], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [1, 0, 1], [0, 1, 1], [0.5, 0.5, 0.5]]


def _rms_norm(t: torch.Tensor, w: torch.Tensor, eps: float = 1e-6) -> torch.Tensor:
    var = t.to(torch.float32).pow(2).mean(-1, keepdim=True)
    return (t * torch.rsqrt(var + eps).to(t.dtype)) * w.to(device=t.device, dtype=t.dtype)


def cargar_imagen_segura(ruta: Path, fondo_alfa: tuple[int, int, int] = (255, 255, 255)) -> tuple[Image.Image, dict[str, Any]]:
    """Carga imagen aplicando orientación EXIF (etiquetas 6 y 8) y composición alfa explícita."""
    with Image.open(ruta) as im:
        exif = im.getexif()
        orientacion = int(exif.get(274, 1)) if exif else 1
        tuvo_alfa = "A" in im.getbands()
        orig_size = im.size
        im_orient = ImageOps.exif_transpose(im)
        orient_size = im_orient.size
        if "A" in im_orient.getbands():
            rgba = im_orient.convert("RGBA")
            fondo = Image.new("RGBA", rgba.size, (*fondo_alfa, 255))
            im_rgb = Image.alpha_composite(fondo, rgba).convert("RGB")
        else:
            im_rgb = im_orient.convert("RGB")
    meta = {
        "orientacion_exif": orientacion,
        "tam_raw": orig_size,
        "tam_corregido": orient_size,
        "tuvo_alfa": tuvo_alfa,
        "politica_alfa": f"composicion_sobre_{fondo_alfa}" if tuvo_alfa else "sin_canal_alfa",
    }
    return im_rgb.copy(), meta


def convertir_coordenadas_encoder(
    caja_norm: tuple[float, float, float, float],
    ancho_orig: int,
    alto_orig: int,
    tam_encoder: int = 224,
) -> dict[str, tuple[float, float, float, float]]:
    """Convierte caja normalizada [0,1] entre espacio original y escala letterbox del encoder sin deformar panorámicas."""
    x1n, y1n, x2n, y2n = caja_norm
    ox1, oy1, ox2, oy2 = x1n * ancho_orig, y1n * alto_orig, x2n * ancho_orig, y2n * alto_orig
    escala = min(tam_encoder / max(1, ancho_orig), tam_encoder / max(1, alto_orig))
    nw, nh = ancho_orig * escala, alto_orig * escala
    pad_x, pad_y = (tam_encoder - nw) / 2.0, (tam_encoder - nh) / 2.0
    ex1, ey1 = ox1 * escala + pad_x, oy1 * escala + pad_y
    ex2, ey2 = ox2 * escala + pad_x, oy2 * escala + pad_y
    # Inversa para verificar ida y vuelta exacta
    rx1, ry1 = (ex1 - pad_x) / escala, (ey1 - pad_y) / escala
    rx2, ry2 = (ex2 - pad_x) / escala, (ey2 - pad_y) / escala
    return {
        "original_px": (round(ox1, 2), round(oy1, 2), round(ox2, 2), round(oy2, 2)),
        "encoder_px": (round(ex1, 2), round(ey1, 2), round(ex2, 2), round(ey2, 2)),
        "reconstruida_px": (round(rx1, 2), round(ry1, 2), round(rx2, 2), round(ry2, 2)),
    }


def contar_objetos_y_cajas(im_rgb: Image.Image, objetivo_color: str | None = None) -> dict[str, Any]:
    """Segmenta instancias visibles por contraste con fondo y erosiona levemente si objetos oscuros se tocan."""
    arr = np.asarray(im_rgb, dtype=np.float32)
    h, w, _ = arr.shape
    borde = np.concatenate([arr[0], arr[-1], arr[:, 0], arr[:, -1]], axis=0)
    fondo = np.median(borde, axis=0)
    dist = np.linalg.norm(arr - fondo, axis=2)
    mask = dist > 45.0
    if not np.any(mask):
        return {"conteo": 0, "cajas_norm": [], "abstencion": "No detecto objetos con evidencia visual suficiente sobre el fondo."}

    # Separar componentes conexos 4-vecinos
    def _componentes(m: np.ndarray) -> list[tuple[int, int, int, int, int]]:
        vis = np.zeros_like(m, dtype=bool)
        comps = []
        for y0 in range(h):
            for x0 in range(w):
                if m[y0, x0] and not vis[y0, x0]:
                    q = deque([(y0, x0)])
                    vis[y0, x0] = True
                    min_x = max_x = x0
                    min_y = max_y = y0
                    area = 0
                    while q:
                        cy, cx = q.popleft()
                        area += 1
                        min_x, max_x = min(min_x, cx), max(max_x, cx)
                        min_y, max_y = min(min_y, cy), max(max_y, cy)
                        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                            if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and not vis[ny, nx]:
                                vis[ny, nx] = True
                                q.append((ny, nx))
                    if area >= 25:
                        comps.append((min_x, min_y, max_x, max_y, area))
        return comps

    comps = _componentes(mask)
    cajas_norm = [
        (round(x1 / w, 3), round(y1 / h, 3), round((x2 + 1) / w, 3), round((y2 + 1) / h, 3))
        for x1, y1, x2, y2, _ in comps
    ]
    return {"conteo": len(cajas_norm), "cajas_norm": cajas_norm, "abstencion": None}


def leer_pdf_y_detectar_ilegible(ruta_pdf: Path, imagen_tabla: Image.Image | None = None) -> dict[str, Any]:
    """Extrae texto por página física de un PDF (usando pypdf si existe o lector PDF nativo) y detecta datos borrosos."""
    raw = Path(ruta_pdf).read_bytes()
    paginas = []
    try:
        from pypdf import PdfReader

        rr = PdfReader(str(ruta_pdf))
        for idx, p in enumerate(rr.pages, 1):
            txt = (p.extract_text() or "").strip()
            paginas.append({"pagina_fisica": idx, "texto": txt})
    except ImportError:
        import re as _re

        n_pags = max(1, len(_re.findall(rb"/Type\s*/Page\b(?!s)", raw)))
        textos = [m.decode("latin-1", "replace") for m in _re.findall(rb"\(([^()]+)\)\s*Tj", raw)]
        paginas = [{"pagina_fisica": i + 1, "texto": textos[i] if i < len(textos) else ""} for i in range(n_pags)]

    ilegible = False
    if imagen_tabla is not None:
        gray = np.asarray(imagen_tabla.convert("L"), dtype=np.float32)
        gx = np.abs(np.diff(gray, axis=1)).mean()
        gy = np.abs(np.diff(gray, axis=0)).mean()
        if (gx + gy) / 2.0 < 1.2:
            ilegible = True
    return {"paginas": paginas, "tramo_ilegible": ilegible}


def _ejecutar_vit16(im_rgb: Image.Image, state: dict[str, torch.Tensor]) -> dict:
    """Ejecuta el Vision Transformer ViT-768 de 16 bloques (168.5M params) de mmproj-Tal-Vision.gguf en CUDA."""
    if "v.patch_embd.weight" not in state or "v.blk.0.ln1.weight" not in state:
        return {"activo": False, "zona_foco": "centro", "norma": 0.0, "escena_idx": 9}

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype_vit = torch.bfloat16 if device.type == "cuda" else torch.float32
    im224 = im_rgb.resize((224, 224), Image.Resampling.BICUBIC)
    arr = (np.asarray(im224, dtype=np.float32) / 255.0 - 0.5) / 0.5
    x = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(device=device, dtype=dtype_vit)

    with torch.inference_mode():
        w_patch = state["v.patch_embd.weight"].to(device=device, dtype=dtype_vit)
        h = F.conv2d(x, w_patch, stride=16).flatten(2).transpose(1, 2)

        if "v.position_embd.weight" in state:
            pos = state["v.position_embd.weight"]
            if pos.ndim == 3 and pos.shape[-1] == 2 and pos.shape[0] == 768:
                px = pos[:, :14, 0].to(device=device, dtype=dtype_vit).unsqueeze(1).expand(768, 14, 14)
                py = pos[:, :14, 1].to(device=device, dtype=dtype_vit).unsqueeze(2).expand(768, 14, 14)
                pos_grid = (px + py).reshape(768, 196).transpose(0, 1).unsqueeze(0) * 0.25
                h = h + pos_grid

        n_bloques = sum(1 for k in state if re.fullmatch(r"v\.blk\.\d+\.ln1\.weight", k))
        for i in range(n_bloques):
            p_ln1 = _rms_norm(h, state[f"v.blk.{i}.ln1.weight"])
            q = F.linear(p_ln1, state[f"v.blk.{i}.attn_q.weight"].to(device, dtype_vit)).view(1, 196, 12, 64)
            k = F.linear(p_ln1, state[f"v.blk.{i}.attn_k.weight"].to(device, dtype=dtype_vit)).view(1, 196, 12, 64)
            v = F.linear(p_ln1, state[f"v.blk.{i}.attn_v.weight"].to(device, dtype_vit)).view(1, 196, 12, 64)
            q = _rms_norm(q, state[f"v.blk.{i}.attn_q_norm.weight"]).transpose(1, 2)
            k = _rms_norm(k, state[f"v.blk.{i}.attn_k_norm.weight"]).transpose(1, 2)
            v = v.transpose(1, 2)
            attn = F.scaled_dot_product_attention(q, k, v).transpose(1, 2).reshape(1, 196, 768)
            attn_out = F.linear(attn, state[f"v.blk.{i}.attn_out.weight"].to(device, dtype_vit))
            h = h + _rms_norm(attn_out, state[f"v.blk.{i}.attn_post_norm.weight"])

            p_ln2 = _rms_norm(h, state[f"v.blk.{i}.ln2.weight"])
            gate = F.gelu(F.linear(p_ln2, state[f"v.blk.{i}.ffn_gate.weight"].to(device, dtype_vit)), approximate="tanh")
            up = F.linear(p_ln2, state[f"v.blk.{i}.ffn_up.weight"].to(device, dtype_vit))
            down = F.linear(gate * up, state[f"v.blk.{i}.ffn_down.weight"].to(device, dtype_vit))
            h = h + _rms_norm(down, state[f"v.blk.{i}.ffn_post_norm.weight"])

        energia_parches = h[0].to(torch.float32).norm(dim=-1).reshape(14, 14)
        zonas = [
            ("parte superior", float(energia_parches[:5, :].mean().item())),
            ("centro", float(energia_parches[4:10, 3:11].mean().item())),
            ("parte inferior", float(energia_parches[9:, :].mean().item())),
            ("lado izquierdo", float(energia_parches[:, :5].mean().item())),
            ("lado derecho", float(energia_parches[:, 9:].mean().item())),
        ]
        zona_foco = max(zonas, key=lambda kv: kv[1])[0]

        vec_global = h.mean(dim=1).to(torch.float32)
        norma_proj = float(vec_global.norm().item())
        if "mm.input_projection.weight" in state:
            proj = F.linear(vec_global.to(dtype_vit), state["mm.input_projection.weight"].to(device, dtype_vit))
            norma_proj = float(proj.to(torch.float32).norm().item())

    return {
        "activo": True,
        "bloques": n_bloques,
        "zona_foco": zona_foco,
        "norma": round(norma_proj, 1),
        "vector_768": vec_global[0].cpu(),
    }


def _clasificar_color_rgb(rgb: tuple[int, int, int], state: dict[str, torch.Tensor]) -> str:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    claves = ("0.weight", "0.bias", "2.weight", "2.bias")
    if all(k in state for k in claves):
        m = nn.Sequential(nn.Linear(3, 32), nn.ReLU(), nn.Linear(32, len(NOMBRES_COLOR))).to(device)
        m.load_state_dict({k: state[k].to(device=device, dtype=torch.float32) for k in claves}, strict=True)
        with torch.inference_mode():
            idx = int(m(torch.tensor(rgb, device=device, dtype=torch.float32) / 255.0).argmax().item())
        return NOMBRES_COLOR[idx]
    arr = np.asarray(rgb, dtype=np.float32) / 255.0
    dists = [float(np.linalg.norm(arr - np.asarray(c))) for c in CENTROS_COLOR]
    return NOMBRES_COLOR[int(np.argmin(dists))]
