"""Motor Neural 3D local de Matick Studio LM (Hunyuan3D-2mini-Turbo + SDXL-Turbo + CLIP + rembg).

Corre dentro del entorno aislado `tools\\diseno-3d\\hunyuan3d-venv\\Scripts\\python.exe` (PyTorch CUDA en RTX 5060)
manteniendo todos los pesos dentro de `Modelos\\diseno-3d-ia\\`.

Modos:
  1. Análisis visual de referencia (CLIP Zero-Shot + geometría OpenCV/NumPy, sin depender del LLM):
     python neural_3d_worker.py --analizar foto.jpg
  2. Imagen -> Malla 3D esculpida con bucle cerrado de verificación y auto-corrección (hasta 3 rondas):
     python neural_3d_worker.py --imagen foto.jpg --salida carpeta\\malla-neural.glb
  3. Texto -> Imagen conceptual 3D (SDXL-Turbo) -> Malla 3D esculpida y verificada:
     python neural_3d_worker.py --texto "mecha caballero blindado con espada" --salida carpeta\\malla-neural.glb
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
REPO_HY3D = RAIZ / "tools" / "diseno-3d" / "hunyuan3d"
MODELOS_DIR = RAIZ / "Modelos" / "diseno-3d-ia"
CLIP_DIR = MODELOS_DIR / "clip-vit-base-patch32"

os.environ.setdefault("HF_HOME", str(MODELOS_DIR / "hf"))
os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(MODELOS_DIR / "hf" / "hub"))
os.environ.setdefault("HY3DGEN_MODELS", str(MODELOS_DIR / "hy3dgen"))
os.environ.setdefault("U2NET_HOME", str(MODELOS_DIR / "u2net"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

if str(REPO_HY3D) not in sys.path:
    sys.path.insert(0, str(REPO_HY3D))

import cv2
import numpy as np
from PIL import Image, ImageOps
import torch
import trimesh


_GLOSARIO_3D_ES_EN: tuple[tuple[str, str], ...] = (
    (r"\bcaminador\s+imperial\b|\bat[\s-]?at\b", "imperial four-legged armored AT-AT mechanical walker"),
    (r"\bmecha\s*bestia\b|\bbestia\s+mecanica\b", "armored mechanical kaiju mecha beast"),
    (r"\btransformer\b|\bmecha\b|\bmech\b", "intricate cinematic heavy mecha robot"),
    (r"\bguerrero\b|\bsoldado\b|\bspartan\b", "futuristic heavy armored sci-fi trooper soldier"),
    (r"\bcaballero\b", "armored cybernetic knight"),
    (r"\bespada\b", "giant detailed broadsword"),
    (r"\bmazo\b|\bmartillo\b", "spiked heavy war mace"),
    (r"\brifle\b|\bcanon\b|\bcañón\b", "tactical sci-fi blaster weapon"),
    (r"\bdinosaurio\b|\bt[\s-]?rex\b|\bdragon\b|\bdragón\b", "mechanical dinosaur dragon"),
    (r"\bmonstruo\b|\bkaiju\b|\bcriatura\b", "hyper-detailed sculpted monster creature"),
    (r"\bestatua\b|\bfigura\b|\bminiatura\b", "collectible high-detail sculpture figurine"),
    (r"\bbusto\b", "sculpted detailed bust"),
    (r"\barmadura\b", "heavy layered tactical armor plates"),
    (r"\bcasco\b", "sci-fi visor helmet"),
    (r"\bvisor\s+dorado\b", "golden reflective visor"),
    (r"\bverde\s+militar\b|\bverde\s+olivo\b", "olive military green"),
    (r"\bnegro\b|\bnegra\b|\boscuro\b", "matte dark gunmetal black"),
    (r"\bplateado\b|\bmetalico\b|\bmetálico\b|\bacero\b", "weathered brushed steel metal"),
    (r"\bdorado\b|\boro\b", "metallic gold"),
    (r"\bazul\b", "deep metallic blue"),
    (r"\brojo\b|\broja\b", "crimson metallic red"),
    (r"\bblanco\b|\bblanca\b", "matte white"),
    (r"\bpantera\b", "wild muscular black panther"),
    (r"\blobo\b", "wild wolf"),
    (r"\btigre\b", "bengal tiger"),
    (r"\bleon\b|\bleón\b", "african lion"),
    (r"\bvehiculo\b|\bvehículo\b|\bcoche\b|\bauto\b|\bmoto\b", "detailed hard-surface vehicle"),
    (r"\bnave\s+espacial\b|\bnave\b", "detailed sci-fi starship"),
)

_CATEGORIAS_CLIP: tuple[tuple[str, str], ...] = (
    ("arquitectura_moderna", "a photograph or 3d render of a modern flat-roof house or luxury villa architecture with swimming pool"),
    ("arquitectura_tejado", "a photograph or 3d render of a classic house with a pitched triangular tile roof"),
    ("cabana_madera", "a photograph or 3d render of a wooden cabin chalet house in the forest"),
    ("mecha_robot", "an armored mecha robot or transformer action figure"),
    ("caminador_mecanico", "a four-legged mechanical walker AT-AT sci-fi war machine"),
    ("soldado_armadura", "an armored sci-fi soldier or spartan warrior holding a weapon"),
    ("personaje_humanoide", "a standing human character, figurine, or superhero portrait"),
    ("animal_cuadrupedo", "a wild four-legged animal like a panther, wolf, lion, tiger, or horse"),
    ("criatura_monstruo", "a mechanical beast, kaiju monster, dinosaur, or dragon figure"),
    ("vehiculo", "a detailed car, motorcycle, tank, or sci-fi spaceship vehicle"),
    ("pieza_mecanica", "a mechanical CAD part, gear, bracket, engine block, or industrial tool"),
    ("objeto_escultura", "a detailed 3d sculpture, statue, bust, or tabletop object"),
)

_VISTAS_CLIP: tuple[tuple[str, str], ...] = (
    ("frontal", "straight-on front view facing directly toward the camera"),
    ("tres_cuartos", "three-quarter diagonal angle view"),
    ("lateral", "pure side profile view"),
)


def _prompt_concepto_3d(texto_usuario: str) -> str:
    base = str(texto_usuario or "").strip()
    t = base.lower()
    piezas_en: list[str] = []
    for pat, trad in _GLOSARIO_3D_ES_EN:
        if re.search(pat, t):
            piezas_en.append(trad)
    sujeto = ", ".join(dict.fromkeys(piezas_en))
    descripcion = f"{sujeto} ({base})" if sujeto else base
    es_geom = bool(re.search(r"\b(geometric\w*|low[\s-]?poly|cad|mecan\w*|freecad|industrial|hard[\s-]?surface)\b", t))
    estilo_extra = (
        "clean faceted geometric hard-surface CAD design with crisp distinct modular parts, flat bevels, "
        if es_geom else
        "thick solid sculpted modular armor plates and clear separate proportions, "
    )
    return (
        f"studio product photograph of a single solid 3D collectible model of {descripcion}, "
        "entire full body and accessories completely inside frame with generous empty margin on all four sides, "
        "centered, front three-quarter angle, solid uniform neutral light gray studio background, "
        + estilo_extra
        + "sharp crisp silhouettes, soft flat diffuse even studio lighting without harsh black shadows, no text, no watermark"
    )


def generar_concepto_sdxl_turbo(texto: str, destino_png: Path, semilla: int = 42) -> Path:
    from diffusers import AutoPipelineForText2Image

    prompt = _prompt_concepto_3d(texto)
    kwargs: dict[str, Any] = {
        "torch_dtype": torch.float16,
        "variant": "fp16",
        "use_safetensors": True,
    }
    try:
        pipe = AutoPipelineForText2Image.from_pretrained("stabilityai/sdxl-turbo", local_files_only=True, **kwargs)
    except Exception:  # noqa: BLE001
        pipe = AutoPipelineForText2Image.from_pretrained("stabilityai/sdxl-turbo", **kwargs)

    pipe = pipe.to("cuda")
    if hasattr(pipe, "enable_attention_slicing"):
        pipe.enable_attention_slicing()
    if hasattr(pipe, "enable_vae_slicing"):
        pipe.enable_vae_slicing()

    gen = torch.Generator(device="cuda").manual_seed(int(semilla))
    with torch.inference_mode():
        out = pipe(
            prompt=prompt,
            num_inference_steps=4,
            guidance_scale=0.0,
            width=768,
            height=768,
            generator=gen,
        )
    img = out.images[0]
    destino_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(destino_png, "PNG")

    del out, pipe
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return destino_png


def _mascara_bordes_lab_y_grabcut(im_rgb: Image.Image) -> Image.Image:
    """Respaldo cuando u2net recorta de más (<4%) o falla en quitar el fondo (>92%)."""
    arr = np.asarray(im_rgb.convert("RGB"))
    h, w, _ = arr.shape
    lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB).astype(np.float32)
    borde = np.concatenate([
        lab[0, :, :], lab[-1, :, :], lab[:, 0, :], lab[:, -1, :]
    ], axis=0)
    fondo_med = np.median(borde, axis=0)
    disp = float(np.percentile(np.linalg.norm(borde - fondo_med, axis=1), 85))
    tol = max(14.0, min(42.0, disp * 1.45 + 10.0))

    dif = np.linalg.norm(lab - fondo_med, axis=2)
    candidato_fondo = (dif < tol).astype(np.uint8)
    # Inundar solo conectado al borde exterior
    mask_ff = np.zeros((h + 2, w + 2), dtype=np.uint8)
    es_fondo = np.zeros((h, w), dtype=bool)
    semillas = (
        [(0, x) for x in range(0, w, max(1, w // 24))]
        + [(h - 1, x) for x in range(0, w, max(1, w // 24))]
        + [(y, 0) for y in range(0, h, max(1, h // 24))]
        + [(y, w - 1) for y in range(0, h, max(1, h // 24))]
    )
    for sy, sx in semillas:
        if candidato_fondo[sy, sx] and not es_fondo[sy, sx]:
            pass
    # Floodfill rápido en componentes conexas de candidato_fondo
    n_lab, labels = cv2.connectedComponents(candidato_fondo, connectivity=4)
    borde_labels = set(labels[0, :].tolist()) | set(labels[-1, :].tolist()) | set(labels[:, 0].tolist()) | set(labels[:, -1].tolist())
    borde_labels.discard(0)
    for lb in borde_labels:
        es_fondo |= (labels == lb)

    mask_fg = (~es_fondo).astype(np.uint8)
    # Limpiar ruido y refinar con GrabCut si queda área razonable
    kernel = np.ones((5, 5), np.uint8)
    mask_fg = cv2.morphologyEx(mask_fg, cv2.MORPH_CLOSE, kernel)
    frac = float(mask_fg.mean())
    if 0.04 <= frac <= 0.90:
        try:
            gc_mask = np.where(mask_fg > 0, cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
            gc_mask[0:4, :] = cv2.GC_BGD
            gc_mask[-4:, :] = cv2.GC_BGD
            gc_mask[:, 0:4] = cv2.GC_BGD
            gc_mask[:, -4:] = cv2.GC_BGD
            bgd_model = np.zeros((1, 65), np.float64)
            fgd_model = np.zeros((1, 65), np.float64)
            cv2.grabCut(arr, gc_mask, None, bgd_model, fgd_model, 3, cv2.GC_INIT_WITH_MASK)
            mask_gc = np.where((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD), 1, 0).astype(np.uint8)
            if 0.05 <= float(mask_gc.mean()) <= 0.90:
                mask_fg = mask_gc
        except Exception:  # noqa: BLE001
            pass

    alfa = (cv2.GaussianBlur(mask_fg.astype(np.float32) * 255.0, (3, 3), 0)).clip(0, 255).astype(np.uint8)
    rgba = np.dstack([arr, alfa])
    return Image.fromarray(rgba, mode="RGBA")


def _puntaje_mascara(mask: np.ndarray) -> float:
    frac = float(mask.mean())
    if frac < 0.03 or frac > 0.94:
        return 0.0
    esquinas = int(mask[0, 0]) + int(mask[0, -1]) + int(mask[-1, 0]) + int(mask[-1, -1])
    score = 1.0 - abs(frac - 0.36) * 0.9 - esquinas * 0.18
    if 0.06 <= frac <= 0.85:
        score += 0.25
    return score


def _aplicar_clahe_rgba(im_rgba: Image.Image) -> Image.Image:
    """Realce suave de contraste en luminancia solo para que el encoder DINOv2 lea relieves en fotos oscuras."""
    arr = np.asarray(im_rgba.convert("RGBA")).copy()
    rgb = arr[:, :, :3]
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_chan)
    # Levantar suavemente sombras oscuras dentro del sujeto opaco
    l_blend = np.clip(0.55 * l_chan.astype(np.float32) + 0.45 * l_eq.astype(np.float32) + 8.0, 0, 255).astype(np.uint8)
    rgb_eq = cv2.cvtColor(cv2.merge([l_blend, a_chan, b_chan]), cv2.COLOR_LAB2RGB)
    arr[:, :, :3] = rgb_eq
    return Image.fromarray(arr, mode="RGBA")


def preparar_imagen_rgba(
    ruta_entrada: Path,
    ruta_limpia: Path,
    modo_recorte: str = "auto",
    margen: float = 0.08,
    realzar_contraste: bool = False,
) -> Image.Image:
    """Recorta fondo con verificación automática y centra el sujeto en 1024×1024 RGBA."""
    im = ImageOps.exif_transpose(Image.open(ruta_entrada))
    if im.mode == "RGBA":
        alfa = np.asarray(im.split()[-1])
        frac_opaco = float((alfa > 20).mean())
        necesita_rembg = frac_opaco > 0.96 or frac_opaco < 0.03
    else:
        necesita_rembg = True

    if necesita_rembg:
        from rembg import new_session, remove

        im_rgb = im.convert("RGB")
        if max(im_rgb.size) > 1400:
            im_rgb.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        sesion = new_session("u2net")
        im_u2 = remove(im_rgb, session=sesion, bgcolor=[255, 255, 255, 0]).convert("RGBA")
        mask_u2 = np.asarray(im_u2)[:, :, 3] > 22
        frac_u2 = float(mask_u2.mean())
        if modo_recorte == "grabcut" or (modo_recorte == "auto" and (frac_u2 < 0.04 or frac_u2 > 0.92)):
            im_gc = _mascara_bordes_lab_y_grabcut(im_rgb)
            mask_gc = np.asarray(im_gc)[:, :, 3] > 22
            if _puntaje_mascara(mask_gc) >= _puntaje_mascara(mask_u2):
                im_rgba = im_gc
            else:
                im_rgba = im_u2
        else:
            im_rgba = im_u2
    else:
        im_rgba = im.convert("RGBA")

    if realzar_contraste:
        im_rgba = _aplicar_clahe_rgba(im_rgba)

    arr = np.asarray(im_rgba)
    mask = arr[:, :, 3] > 22
    ys, xs = np.nonzero(mask)
    if len(xs) > 40 and len(ys) > 40:
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        recorte = im_rgba.crop((x0, y0, x1, y1))
    else:
        recorte = im_rgba

    lado = 1024
    objetivo = int(lado * max(0.60, min(0.92, 1.0 - 2.0 * float(margen))))
    w, h = recorte.size
    escala = min(objetivo / max(1, w), objetivo / max(1, h))
    nw, nh = max(1, int(round(w * escala))), max(1, int(round(h * escala)))
    recorte_rs = recorte.resize((nw, nh), Image.Resampling.LANCZOS)
    lienzo = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    lienzo.paste(recorte_rs, ((lado - nw) // 2, (lado - nh) // 2), recorte_rs)
    ruta_limpia.parent.mkdir(parents=True, exist_ok=True)
    lienzo.save(ruta_limpia, "PNG")
    return lienzo


def _perfiles_y_geometria_mascara(mask: np.ndarray, rgb: np.ndarray | None = None) -> dict[str, Any]:
    """Extrae proporción alto/ancho, simetría, 16 anchos verticales, techo triangular y color por zona."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 20 or len(ys) < 20:
        return {"error": "máscara vacía"}
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    sub = mask[y0:y1, x0:x1]
    sh, sw = sub.shape
    prop = sh / max(1, sw)

    # Simetría izquierda-derecha de la silueta normalizada
    inter_lr = float((sub & np.fliplr(sub)).sum())
    union_lr = float((sub | np.fliplr(sub)).sum())
    simetria_lr = inter_lr / union_lr if union_lr else 0.0

    # 16 anchos normalizados de arriba hacia abajo
    perfiles_16: list[float] = []
    for i in range(16):
        ra = int(i * sh / 16)
        rb = max(ra + 1, int((i + 1) * sh / 16))
        fila = sub[ra:rb, :]
        col_on = np.any(fila, axis=0)
        cx_idxs = np.nonzero(col_on)[0]
        ancho_rel = float(cx_idxs[-1] - cx_idxs[0] + 1) / max(1, sw) if len(cx_idxs) > 0 else 0.0
        perfiles_16.append(round(ancho_rel, 3))

    # Detección de techo triangular en el 25% superior (útil para arquitectura clásica vs moderna)
    techo_triangular = bool(perfiles_16[0] < 0.38 and perfiles_16[3] > perfiles_16[0] * 1.65 and perfiles_16[3] >= 0.45)

    salida: dict[str, Any] = {
        "proporcion_alto_ancho": round(float(prop), 3),
        "simetria_lr": round(float(simetria_lr), 3),
        "cobertura_cruda": round(float(mask.mean()), 3),
        "techo_triangular": techo_triangular,
        "perfiles_16": perfiles_16,
    }

    if rgb is not None:
        sub_rgb = rgb[y0:y1, x0:x1]
        if sub_rgb.max() <= 1.0:
            sub_rgb = (sub_rgb * 255.0).astype(np.uint8)
        else:
            sub_rgb = sub_rgb.astype(np.uint8)

        def _hex_zona(za: int, zb: int) -> str:
            m_z = sub[za:zb, :]
            if not np.any(m_z):
                return "#808080"
            px_z = sub_rgb[za:zb, :][m_z]
            med = np.median(px_z, axis=0).astype(int)
            return "#%02X%02X%02X" % (int(med[0]), int(med[1]), int(med[2]))

        t1, t2 = max(1, sh // 3), max(2, (2 * sh) // 3)
        salida["colores_zonas"] = {
            "superior": _hex_zona(0, t1),
            "medio": _hex_zona(t1, t2),
            "inferior": _hex_zona(t2, sh),
        }
        # Presencia de azul turquesa / agua en tercio inferior (alberca en fotos arquitectónicas)
        inf_m = sub[t2:sh, :]
        if np.any(inf_m):
            hsv_inf = cv2.cvtColor(sub_rgb[t2:sh, :], cv2.COLOR_RGB2HSV)[inf_m]
            agua_px = (hsv_inf[:, 0] >= 80) & (hsv_inf[:, 0] <= 112) & (hsv_inf[:, 1] >= 75) & (hsv_inf[:, 2] >= 70)
            salida["tiene_azul_agua"] = bool(float(agua_px.mean()) >= 0.03)
        else:
            salida["tiene_azul_agua"] = False

        # Top 6 colores dominantes dentro de la máscara
        px_all = sub_rgb[sub]
        q = (px_all // 32).astype(int)
        codigos = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
        claves, cuenta = np.unique(codigos, return_counts=True)
        colores = []
        for idx_c in np.argsort(-cuenta)[:6]:
            r_c, g_c, b_c = px_all[codigos == claves[idx_c]].mean(axis=0).astype(int)
            colores.append({
                "hex": "#%02X%02X%02X" % (int(r_c), int(g_c), int(b_c)),
                "porcentaje": round(float(cuenta[idx_c]) / max(1, len(q)) * 100.0, 1),
            })
        salida["colores_dominantes"] = colores
    return salida


def _clasificar_con_clip(img_rgb: Image.Image) -> dict[str, Any]:
    """Clasifica categoría y vista usando openai/clip-vit-base-patch32 local sin depender del LLM."""
    from transformers import CLIPModel, CLIPProcessor

    ruta_clip = str(CLIP_DIR) if CLIP_DIR.is_dir() else "openai/clip-vit-base-patch32"
    try:
        modelo = CLIPModel.from_pretrained(ruta_clip, local_files_only=True)
        proc = CLIPProcessor.from_pretrained(ruta_clip, local_files_only=True)
    except Exception:  # noqa: BLE001
        modelo = CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
        proc = CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")

    dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
    modelo = modelo.to(dispositivo).eval()

    textos_cat = [desc for _, desc in _CATEGORIAS_CLIP]
    textos_vista = [desc for _, desc in _VISTAS_CLIP]
    todos_textos = textos_cat + textos_vista

    inputs = proc(text=todos_textos, images=img_rgb.convert("RGB"), return_tensors="pt", padding=True)
    inputs = {k: v.to(dispositivo) if hasattr(v, "to") else v for k, v in inputs.items()}
    with torch.inference_mode():
        out = modelo(**inputs)
        logits = out.logits_per_image[0]
        probs_cat = torch.softmax(logits[:len(textos_cat)], dim=0).detach().cpu().numpy()
        probs_vista = torch.softmax(logits[len(textos_cat):], dim=0).detach().cpu().numpy()

    idx_cat = int(np.argmax(probs_cat))
    idx_vista = int(np.argmax(probs_vista))
    top_cat = [
        {"categoria": _CATEGORIAS_CLIP[i][0], "confianza": round(float(probs_cat[i]), 3)}
        for i in np.argsort(-probs_cat)[:3]
    ]

    del out, modelo, proc
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    return {
        "categoria": _CATEGORIAS_CLIP[idx_cat][0],
        "confianza_categoria": round(float(probs_cat[idx_cat]), 3),
        "top_categorias": top_cat,
        "vista": _VISTAS_CLIP[idx_vista][0],
        "confianza_vista": round(float(probs_vista[idx_vista]), 3),
    }


def analizar_imagen_3d(ruta_entrada: Path) -> dict[str, Any]:
    """Comprensión visual independiente (CLIP Zero-Shot + recorte adaptativo + geometría 2D)."""
    t0 = time.time()
    im_orig = ImageOps.exif_transpose(Image.open(ruta_entrada)).convert("RGB")
    tmp_limpia = ruta_entrada.parent / f".tmp_analisis_{os.getpid()}.png"
    try:
        im_rgba = preparar_imagen_rgba(ruta_entrada, tmp_limpia, modo_recorte="auto", margen=0.06)
    finally:
        try:
            if tmp_limpia.is_file():
                tmp_limpia.unlink()
        except OSError:
            pass

    arr = np.asarray(im_rgba)
    mask = arr[:, :, 3] > 22
    geom = _perfiles_y_geometria_mascara(mask, arr[:, :, :3])
    try:
        semantica = _clasificar_con_clip(im_orig)
    except Exception as exc:  # noqa: BLE001
        semantica = {"categoria": "objeto_escultura", "confianza_categoria": 0.0, "vista": "tres_cuartos", "error_clip": str(exc)[:180]}

    return {
        "ok": True,
        "segundos": round(time.time() - t0, 2),
        **semantica,
        **geom,
    }


def _normalizar_silueta_grid(mask: np.ndarray, size: int = 96) -> tuple[np.ndarray | None, float]:
    ys, xs = np.nonzero(mask)
    if len(xs) < 10 or len(ys) < 10:
        return None, 0.0
    sub = mask[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
    h, w = sub.shape
    prop = h / max(1, w)
    fy = (np.arange(size) * h / size).astype(int)
    fx = (np.arange(size) * w / size).astype(int)
    return sub[fy][:, fx], float(prop)


def _perfiles_16_grid(grid: np.ndarray) -> np.ndarray:
    sh, sw = grid.shape
    out = np.zeros(16, dtype=np.float32)
    for i in range(16):
        ra = int(i * sh / 16)
        rb = max(ra + 1, int((i + 1) * sh / 16))
        col_on = np.any(grid[ra:rb, :], axis=0)
        xs = np.nonzero(col_on)[0]
        out[i] = float(xs[-1] - xs[0] + 1) / max(1, sw) if len(xs) > 0 else 0.0
    return out


def evaluar_malla_contra_foto(mesh: trimesh.Trimesh, img_rgba: Image.Image) -> dict[str, Any]:
    """Compara rápidamente la silueta 3D proyectada en varios yaws contra la foto de referencia."""
    arr_ref = np.asarray(img_rgba.convert("RGBA"))
    mask_ref = arr_ref[:, :, 3] > 22
    grid_ref, prop_ref = _normalizar_silueta_grid(mask_ref, 96)
    if grid_ref is None:
        return {"puntaje": 0.0, "iou_silueta": 0.0, "parecido_perfiles": 0.0, "error_proporcion": 1.0,
                "ratio_espesor": 0.0, "mejor_yaw_deg": 0.0, "prop_ref": 1.0, "prop_mod": 1.0}
    prof_ref = _perfiles_16_grid(grid_ref)

    verts = np.asarray(mesh.vertices, dtype=np.float32)
    if len(verts) < 20:
        return {"puntaje": 0.0, "iou_silueta": 0.0, "parecido_perfiles": 0.0, "error_proporcion": 1.0,
                "ratio_espesor": 0.0, "mejor_yaw_deg": 0.0, "prop_ref": prop_ref, "prop_mod": 0.0}

    # Submuestrear densamente + incluir centroides de caras para rasterizar silueta sólida sin huecos
    if len(mesh.faces) > 0:
        pts_tri = verts[mesh.faces]
        centros = pts_tri.mean(axis=1)
        nube = np.vstack([verts, centros])
    else:
        nube = verts
    if len(nube) > 65000:
        paso = max(1, len(nube) // 65000)
        nube = nube[::paso]

    ext = np.ptp(verts, axis=0)
    ratio_espesor = float(min(ext[0], ext[2]) / max(float(ext.max()), 1e-6))

    angulos_eval = (-180, -135, -90, -45, -25, -10, 0, 10, 25, 45, 90, 135)
    mejor: dict[str, Any] | None = None
    kernel = np.ones((3, 3), np.uint8)

    y_vals = nube[:, 1]
    y_min, y_max = float(y_vals.min()), float(y_vals.max())
    dy = max(1e-6, y_max - y_min)
    py_n = np.clip(((1.0 - (y_vals - y_min) / dy) * 95.0).round().astype(np.int32), 0, 95)

    for yaw_deg in angulos_eval:
        rad = np.deg2rad(yaw_deg)
        c, s = float(np.cos(rad)), float(np.sin(rad))
        x_rot = nube[:, 0] * c + nube[:, 2] * s
        x_min, x_max = float(x_rot.min()), float(x_rot.max())
        dx = max(1e-6, x_max - x_min)
        prop_mod = dy / dx
        px_n = np.clip(((x_rot - x_min) / dx * 95.0).round().astype(np.int32), 0, 95)

        rej = np.zeros((96, 96), dtype=np.uint8)
        rej[py_n, px_n] = 1
        rej = cv2.morphologyEx(rej, cv2.MORPH_CLOSE, kernel)
        # Re-normalizar la caja exacta del render rasterizado
        grid_mod, _ = _normalizar_silueta_grid(rej > 0, 96)
        if grid_mod is None:
            continue

        inter = float((grid_ref & grid_mod).sum())
        union = float((grid_ref | grid_mod).sum())
        iou = inter / union if union else 0.0
        prof_mod = _perfiles_16_grid(grid_mod)
        parecido_prof = float(max(0.0, 1.0 - float(np.mean(np.abs(prof_mod - prof_ref)))))
        err_prop = abs(prop_mod - prop_ref) / max(0.25, prop_ref)
        puntaje = 0.50 * iou + 0.30 * parecido_prof + 0.20 * max(0.0, 1.0 - err_prop)
        if ratio_espesor < 0.12:
            puntaje *= 0.5

        if mejor is None or puntaje > mejor["puntaje"]:
            mejor = {
                "puntaje": round(float(puntaje), 3),
                "iou_silueta": round(float(iou), 3),
                "parecido_perfiles": round(float(parecido_prof), 3),
                "error_proporcion": round(float(err_prop), 3),
                "ratio_espesor": round(float(ratio_espesor), 3),
                "mejor_yaw_deg": float(yaw_deg),
                "prop_ref": round(float(prop_ref), 3),
                "prop_mod": round(float(prop_mod), 3),
            }

    return mejor or {
        "puntaje": 0.0, "iou_silueta": 0.0, "parecido_perfiles": 0.0, "error_proporcion": 1.0,
        "ratio_espesor": round(ratio_espesor, 3), "mejor_yaw_deg": 0.0,
        "prop_ref": round(prop_ref, 3), "prop_mod": 1.0,
    }


def _rotar_y_mesh(mesh: trimesh.Trimesh, ang_deg: float) -> trimesh.Trimesh:
    if abs(ang_deg) < 1e-3:
        return mesh
    mat = trimesh.transformations.rotation_matrix(np.deg2rad(ang_deg), [0.0, 1.0, 0.0])
    mesh.apply_transform(mat)
    return mesh


def _inpaint_bordes_rgb(img_rgba: Image.Image) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Rellena los píxeles transparentes con el color más cercano del sujeto para evitar halos al proyectar."""
    arr = np.asarray(img_rgba.convert("RGBA"))
    rgb = arr[:, :, :3].copy()
    mask_opaco = (arr[:, :, 3] > 32).astype(np.uint8)
    ys, xs = np.nonzero(mask_opaco)
    if len(xs) < 20 or len(ys) < 20:
        return rgb, (0, 0, rgb.shape[1], rgb.shape[0])
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    inv_mask = (1 - mask_opaco).astype(np.uint8)
    peq_w, peq_h = 256, 256
    rgb_p = cv2.resize(rgb, (peq_w, peq_h), interpolation=cv2.INTER_AREA)
    m_p = (cv2.resize(inv_mask * 255, (peq_w, peq_h), interpolation=cv2.INTER_NEAREST) > 127).astype(np.uint8) * 255
    relleno_p = cv2.inpaint(rgb_p, m_p, 12, cv2.INPAINT_TELEA)
    relleno = cv2.resize(relleno_p, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_LINEAR)
    salida = np.where(mask_opaco[:, :, None] > 0, rgb, relleno)
    return salida, bbox


def _albedo_limpio(img_rgba: Image.Image) -> tuple[np.ndarray, int, int]:
    rgb_lleno, (bx0, by0, bx1, by1) = _inpaint_bordes_rgb(img_rgba)
    bw = max(1, bx1 - bx0)
    bh = max(1, by1 - by0)
    recorte_rgb = rgb_lleno[by0:by1, bx0:bx1]

    suave_rgb = cv2.bilateralFilter(recorte_rgb, d=9, sigmaColor=55, sigmaSpace=55)
    hsv = cv2.cvtColor(suave_rgb, cv2.COLOR_RGB2HSV)
    sat_media = float(np.median(hsv[:, :, 1]))
    lab = cv2.cvtColor(suave_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    med_l = float(np.clip(np.median(lab[:, :, 0]), 85.0, 175.0))
    peso_l = 0.16 if sat_media < 32.0 else 0.34
    lab[:, :, 0] = np.clip(med_l * (1.0 - peso_l) + lab[:, :, 0] * peso_l, 45.0, 210.0)
    albedo_rgb = cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2RGB)
    return albedo_rgb, bw, bh


def proyectar_colores_multivista(
    mesh: trimesh.Trimesh,
    img_frontal_rgba: Image.Image,
    img_trasera_rgba: Image.Image | None = None,
    img_lateral_rgba: Image.Image | None = None,
) -> trimesh.Trimesh:
    """Proyecta albedo limpio 360° combinando vistas frontal, trasera y lateral cuando existen;
    si solo hay foto frontal, conserva colores limpios por franja vertical atrás sin manchar a gris."""
    verts = np.asarray(mesh.vertices, dtype=np.float32)
    if len(verts) < 10:
        return mesh

    albedo_f, bw_f, bh_f = _albedo_limpio(img_frontal_rgba)
    vx, vy, vz = verts[:, 0], verts[:, 1], verts[:, 2]
    x_min, x_max = float(vx.min()), float(vx.max())
    y_min, y_max = float(vy.min()), float(vy.max())
    z_min, z_max = float(vz.min()), float(vz.max())
    dx = max(1e-6, x_max - x_min)
    dy = max(1e-6, y_max - y_min)
    dz = max(1e-6, z_max - z_min)

    u_norm = np.clip((vx - x_min) / dx, 0.0, 1.0)
    v_norm = np.clip(1.0 - (vy - y_min) / dy, 0.0, 1.0)
    w_norm = np.clip((vz - z_min) / dz, 0.0, 1.0)

    px_f = np.clip((u_norm * (bw_f - 1)).round().astype(np.int32), 0, bw_f - 1)
    py_f = np.clip((v_norm * (bh_f - 1)).round().astype(np.int32), 0, bh_f - 1)
    col_f = albedo_f[py_f, px_f].astype(np.float32)

    try:
        vnorm = np.asarray(mesh.vertex_normals, dtype=np.float32)
        if len(vnorm) != len(verts):
            vnorm = None
    except Exception:  # noqa: BLE001
        vnorm = None

    if img_trasera_rgba is None and img_lateral_rgba is None:
        colores_rgb = col_f
        if vnorm is not None:
            # Conservar color limpio dominante por franja vertical en espalda sin oscurecer prendas blancas
            back_mask = vnorm[:, 2] < -0.15
            if np.any(back_mask):
                atras = np.clip((-vnorm[:, 2] - 0.10) / 0.90, 0.0, 1.0)[:, None]
                franja = np.clip((v_norm * 15.99).astype(np.int32), 0, 15)
                banda_col = col_f.copy()
                front_ok = vnorm[:, 2] >= -0.05
                for f_id in range(16):
                    sel_src = (franja == f_id) & front_ok
                    sel_dst = (franja == f_id) & back_mask
                    if np.any(sel_src) and np.any(sel_dst):
                        banda_col[sel_dst] = np.median(col_f[sel_src], axis=0)
                colores_rgb = np.clip(col_f * (1.0 - 0.80 * atras) + banda_col * (0.80 * atras), 0, 255)
    else:
        nz = vnorm[:, 2] if vnorm is not None else np.zeros(len(verts), dtype=np.float32)
        nx = vnorm[:, 0] if vnorm is not None else np.zeros(len(verts), dtype=np.float32)
        w_f = np.clip(nz + 0.15, 0.0, 1.0) ** 2 + 1e-4
        acum = col_f * w_f[:, None]
        peso_tot = w_f.copy()

        if img_trasera_rgba is not None:
            albedo_b, bw_b, bh_b = _albedo_limpio(img_trasera_rgba)
            px_b = np.clip(((1.0 - u_norm) * (bw_b - 1)).round().astype(np.int32), 0, bw_b - 1)
            py_b = np.clip((v_norm * (bh_b - 1)).round().astype(np.int32), 0, bh_b - 1)
            col_b = albedo_b[py_b, px_b].astype(np.float32)
            w_b = np.clip(-nz + 0.15, 0.0, 1.0) ** 2
            acum += col_b * w_b[:, None]
            peso_tot += w_b

        if img_lateral_rgba is not None:
            albedo_s, bw_s, bh_s = _albedo_limpio(img_lateral_rgba)
            # La silueta lateral mapea profundidad Z (-Z espalda -> +Z frente) según la orientación
            u_s_a = np.clip(1.0 - w_norm, 0.0, 1.0)
            px_s = np.clip((u_s_a * (bw_s - 1)).round().astype(np.int32), 0, bw_s - 1)
            py_s = np.clip((v_norm * (bh_s - 1)).round().astype(np.int32), 0, bh_s - 1)
            col_s = albedo_s[py_s, px_s].astype(np.float32)
            w_s = (np.clip(np.abs(nx), 0.0, 1.0) ** 2) * 0.85
            acum += col_s * w_s[:, None]
            peso_tot += w_s

        colores_rgb = np.clip(acum / peso_tot[:, None], 0, 255)

    alfa = np.full((len(verts), 1), 255, dtype=np.uint8)
    rgba = np.concatenate([colores_rgb.astype(np.uint8), alfa], axis=1)
    mesh.visual = trimesh.visual.ColorVisuals(mesh=mesh, vertex_colors=rgba)
    return mesh


def proyectar_colores_foto(mesh: trimesh.Trimesh, img_rgba: Image.Image) -> trimesh.Trimesh:
    """Compatibilidad con llamadas de 1 imagen: delega en proyectar_colores_multivista."""
    return proyectar_colores_multivista(mesh, img_rgba)


def _limpiar_y_reducir(mesh: trimesh.Trimesh, max_caras: int, objetivo_poligonos: int = 0) -> trimesh.Trimesh:
    from hy3dgen.shapegen import DegenerateFaceRemover, FaceReducer, FloaterRemover

    limite_caras = max(4000, min(2_000_000, int(max_caras)))
    try:
        mesh = FloaterRemover()(mesh)
    except Exception:  # noqa: BLE001
        pass
    try:
        mesh = DegenerateFaceRemover()(mesh)
    except Exception:  # noqa: BLE001
        pass
    try:
        if len(mesh.faces) > limite_caras:
            mesh = FaceReducer()(mesh, max_facenum=limite_caras)
    except Exception:  # noqa: BLE001
        pass
    # Subdivisión controlada bajo demanda cuando el usuario requiere ultra-alta densidad (hasta 2,000,000 caras)
    obj_p = max(0, min(2_000_000, int(objetivo_poligonos or 0)))
    if obj_p > 0 and len(mesh.faces) < int(obj_p * 0.65):
        for _ in range(3):
            if len(mesh.faces) * 4 > int(min(2_000_000, obj_p) * 1.05):
                break
            try:
                mesh = mesh.subdivide_loop(iterations=1)
            except Exception:  # noqa: BLE001
                try:
                    mesh = mesh.subdivide()
                except Exception:  # noqa: BLE001
                    break
            if len(mesh.faces) >= int(obj_p * 0.72):
                break
    return mesh


def reconstruir_con_verificacion(
    ruta_img: Path,
    ruta_limpia: Path,
    pasos: int = 8,
    octree: int = 380,
    max_caras: int = 120000,
    semilla: int = 12345,
    ruta_img_trasera: Path | None = None,
    ruta_img_lateral: Path | None = None,
    objetivo_poligonos: int = 0,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    """Carga Hunyuan3D-2mini una sola vez y ejecuta hasta 3 rondas de auto-corrección verificadas contra la foto."""
    from hy3dgen.shapegen import Hunyuan3DDiTFlowMatchingPipeline

    t_load = time.time()
    dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if dispositivo == "cuda" else torch.float32

    pipe = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained(
        "tencent/Hunyuan3D-2mini",
        subfolder="hunyuan3d-dit-v2-mini-turbo",
        use_safetensors=True,
        device=dispositivo,
        dtype=dtype,
    )
    pipe.enable_flashvdm(topk_mode="merge", mc_algo="mc", replace_vae=True)
    pipe.to(dispositivo, dtype)
    segundos_carga = round(time.time() - t_load, 2)

    t_inf = time.time()
    img_base_rgba = preparar_imagen_rgba(ruta_img, ruta_limpia, modo_recorte="auto", margen=0.08, realzar_contraste=False)

    config_rondas = [
        {"ronda": 1, "pasos": max(6, int(pasos)), "margen": 0.08, "realzar": False, "semilla": int(semilla), "nota": "pasada estándar"},
        {"ronda": 2, "pasos": max(16, int(pasos) + 8), "margen": 0.08, "realzar": True, "semilla": 202611, "nota": "contraste CLAHE + mayor precisión"},
        {"ronda": 3, "pasos": max(20, int(pasos) + 12), "margen": 0.14, "realzar": True, "semilla": 77889, "nota": "margen amplio + alta densidad"},
    ]

    intentos: list[dict[str, Any]] = []
    mejor_candidato: tuple[float, trimesh.Trimesh, dict[str, Any], int] | None = None
    octree_usado = int(octree)

    for cfg in config_rondas:
        if cfg["ronda"] == 1:
            img_in = img_base_rgba
        else:
            tmp_var = ruta_limpia.with_name(f".entrada_r{cfg['ronda']}.png")
            try:
                img_in = preparar_imagen_rgba(
                    ruta_img, tmp_var, modo_recorte="auto",
                    margen=float(cfg["margen"]), realzar_contraste=bool(cfg["realzar"])
                )
            finally:
                try:
                    if tmp_var.is_file():
                        tmp_var.unlink()
                except OSError:
                    pass

        mesh_r = None
        oct_cands = []
        for oc_val, ch_val in ((min(512, max(192, octree_usado)), 16000), (384, 14000), (288, 8000), (224, 6000)):
            if oc_val <= max(512, octree_usado) and all(x[0] != oc_val for x in oct_cands):
                oct_cands.append((oc_val, ch_val))
        for oct_try, chunks_try in oct_cands:
            try:
                gen = torch.Generator(device=dispositivo).manual_seed(int(cfg["semilla"]))
                with torch.inference_mode():
                    out_m = pipe(
                        image=img_in,
                        num_inference_steps=int(cfg["pasos"]),
                        octree_resolution=oct_try,
                        num_chunks=chunks_try,
                        generator=gen,
                        output_type="trimesh",
                    )[0]
                mesh_r = out_m
                octree_usado = oct_try
                break
            except torch.cuda.OutOfMemoryError:
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()

        if mesh_r is None:
            continue

        ev = evaluar_malla_contra_foto(mesh_r, img_base_rgba)
        intento_info = {"ronda": cfg["ronda"], "nota": cfg["nota"], "pasos": cfg["pasos"], **ev}
        intentos.append(intento_info)

        if mejor_candidato is None or float(ev["puntaje"]) > mejor_candidato[0]:
            mejor_candidato = (float(ev["puntaje"]), mesh_r, ev, int(cfg["pasos"]))

        if float(ev["puntaje"]) >= 0.72 and float(ev["iou_silueta"]) >= 0.58 and float(ev["ratio_espesor"]) >= 0.14:
            break

    del pipe
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    if mejor_candidato is None:
        raise RuntimeError("No pude reconstruir una malla válida tras las rondas de verificación.")

    _, mesh, ev_ganador, pasos_ganador = mejor_candidato
    segundos_inf = round(time.time() - t_inf, 2)

    mesh = _limpiar_y_reducir(mesh, max_caras=max_caras, objetivo_poligonos=objetivo_poligonos)

    # Alinear el mejor yaw para que mire hacia +Z (frente exacto de proyección y luego -Y en Blender)
    yaw_opt = float(ev_ganador.get("mejor_yaw_deg") or 0.0)
    if abs(yaw_opt) > 1e-3:
        _rotar_y_mesh(mesh, -yaw_opt)

    # Corrección proporcional suave en ancho X si difiere > 18% respecto a la foto
    err_prop = float(ev_ganador.get("error_proporcion") or 0.0)
    prop_ref = float(ev_ganador.get("prop_ref") or 1.0)
    prop_mod = float(ev_ganador.get("prop_mod") or 1.0)
    if err_prop > 0.18 and prop_ref > 0.05 and prop_mod > 0.05:
        factor_x = max(0.82, min(1.22, prop_mod / prop_ref))
        verts_corr = np.asarray(mesh.vertices, dtype=np.float32)
        verts_corr[:, 0] *= factor_x
        mesh.vertices = verts_corr

    ev_final = evaluar_malla_contra_foto(mesh, img_base_rgba)
    img_trasera_rgba = None
    img_lateral_rgba = None
    if ruta_img_trasera is not None and Path(ruta_img_trasera).is_file():
        try:
            img_trasera_rgba = preparar_imagen_rgba(Path(ruta_img_trasera), ruta_limpia.with_name(".entrada_trasera.png"), modo_recorte="auto", margen=0.08)
        except Exception:  # noqa: BLE001
            img_trasera_rgba = None
    if ruta_img_lateral is not None and Path(ruta_img_lateral).is_file():
        try:
            img_lateral_rgba = preparar_imagen_rgba(Path(ruta_img_lateral), ruta_limpia.with_name(".entrada_lateral.png"), modo_recorte="auto", margen=0.08)
        except Exception:  # noqa: BLE001
            img_lateral_rgba = None
    mesh = proyectar_colores_multivista(mesh, img_base_rgba, img_trasera_rgba, img_lateral_rgba)
    for tmp_f in (ruta_limpia.with_name(".entrada_trasera.png"), ruta_limpia.with_name(".entrada_lateral.png")):
        try:
            if tmp_f.is_file():
                tmp_f.unlink()
        except OSError:
            pass

    meta = {
        "motor_neural": "Hunyuan3D-2mini-Turbo + FlashVDM",
        "dispositivo": dispositivo,
        "gpu": torch.cuda.get_device_name(0) if dispositivo == "cuda" else "cpu",
        "octree_resolution": octree_usado,
        "pasos": pasos_ganador,
        "vertices": int(len(mesh.vertices)),
        "caras": int(len(mesh.faces)),
        "segundos_carga": segundos_carga,
        "segundos_inferencia": segundos_inf,
        "verificacion_neural": {
            "rondas_ejecutadas": len(intentos),
            "puntaje_final": float(ev_final.get("puntaje") or ev_ganador.get("puntaje") or 0.0),
            "iou_silueta": float(ev_final.get("iou_silueta") or ev_ganador.get("iou_silueta") or 0.0),
            "parecido_perfiles": float(ev_final.get("parecido_perfiles") or ev_ganador.get("parecido_perfiles") or 0.0),
            "ratio_espesor": float(ev_final.get("ratio_espesor") or ev_ganador.get("ratio_espesor") or 0.0),
            "yaw_alineado_deg": -yaw_opt,
            "intentos": intentos,
        },
    }
    return mesh, meta


def extraer_plano_ingenieria_3d(mesh: trimesh.Trimesh, altura_m: float = 0.24) -> dict[str, Any]:
    """Convierte la malla de Pasada 1 a coordenadas reales de Blender (Z arriba, -Y frente, base en Z=0)
    y extrae un plano de ingeniería 3D (dimensiones, 12 cortes horizontales Z, subcomponentes en X y paleta real)."""
    verts = np.asarray(mesh.vertices, dtype=np.float32)
    if len(verts) < 16:
        return {}

    # Coordenadas glTF de Hunyuan3D (Y arriba, +Z frente) -> Blender con rotacion_z=180° (Z arriba, -Y frente):
    # glTF (x, y, z) -> import Blender (x, -z, y) -> rotZ 180° (-x, z, y) -> frente apunta a -Y cuando +Z glTF -> -Y Blender:
    # Usamos mapeo consistente con escena_malla_neural: x_b = -x, y_b = -z, z_b = y
    xb = -verts[:, 0]
    yb = -verts[:, 2]
    zb = verts[:, 1]
    pts = np.stack([xb, yb, zb], axis=1)

    mn = pts.min(axis=0)
    mx = pts.max(axis=0)
    dim = mx - mn
    alto_raw = max(float(dim[2]), 1e-5)
    lado_max = max(float(dim.max()), 1e-5)
    alt_obj = float(altura_m) if (altura_m and float(altura_m) > 0.01) else 0.24
    escala = alt_obj / alto_raw if altura_m else (0.24 / lado_max)
    pts = pts * escala
    mn = pts.min(axis=0)
    mx = pts.max(axis=0)
    cx = 0.5 * (mn[0] + mx[0])
    cy = 0.5 * (mn[1] + mx[1])
    pts[:, 0] -= cx
    pts[:, 1] -= cy
    pts[:, 2] -= mn[2]
    mn = pts.min(axis=0)
    mx = pts.max(axis=0)
    dim = mx - mn

    # Colores de vértice si existen
    vcols: np.ndarray | None = None
    try:
        vc = getattr(mesh.visual, "vertex_colors", None)
        if vc is not None and len(vc) == len(verts):
            vcols = np.asarray(vc)[:, :3].astype(np.uint8)
    except Exception:  # noqa: BLE001
        vcols = None

    def _color_dominante(arr_rgb: np.ndarray) -> str:
        if arr_rgb is None or len(arr_rgb) < 4:
            return "#8A94A0"
        q = (arr_rgb // 32).astype(int)
        cod = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
        cl, cnt = np.unique(cod, return_counts=True)
        top = cl[int(np.argmax(cnt))]
        med = arr_rgb[cod == top].mean(axis=0).astype(int)
        return "#%02X%02X%02X" % (int(med[0]), int(med[1]), int(med[2]))

    # Simetría izquierda-derecha 3D aproximada
    x_abs_max = max(float(abs(mn[0])), float(abs(mx[0])), 1e-4)
    izq_m = pts[:, 0] < -0.02 * x_abs_max
    der_m = pts[:, 0] > 0.02 * x_abs_max
    n_izq, n_der = int(izq_m.sum()), int(der_m.sum())
    sim_x = round(min(n_izq, n_der) / max(1, max(n_izq, n_der)), 3)

    # 12 cortes horizontales Z desde la base (0%) hasta la cima (100%)
    n_cortes = 12
    alto_total = max(float(dim[2]), 1e-5)
    cortes: list[dict[str, Any]] = []
    for i in range(n_cortes):
        z0 = float(mn[2] + alto_total * (i / n_cortes))
        z1 = float(mn[2] + alto_total * ((i + 1) / n_cortes))
        m_z = (pts[:, 2] >= z0) & (pts[:, 2] <= z1 + 1e-6)
        if int(m_z.sum()) < 8:
            continue
        p_z = pts[m_z]
        c_z = vcols[m_z] if vcols is not None else None
        xmin, xmax = float(p_z[:, 0].min()), float(p_z[:, 0].max())
        ymin, ymax = float(p_z[:, 1].min()), float(p_z[:, 1].max())

        # Detectar subcomponentes separados a lo largo de X (ej. 2 piernas, torso + 2 brazos)
        subzonas: list[dict[str, Any]] = []
        dx_c = max(1e-5, xmax - xmin)
        if dx_c > 0.015 and len(p_z) >= 24:
            hist, bordes = np.histogram(p_z[:, 0], bins=24, range=(xmin, xmax))
            umbral = max(2, int(hist.max() * 0.10))
            activos = hist >= umbral
            en_seg = False
            ini_b = 0
            segs: list[tuple[int, int]] = []
            for bi, act in enumerate(activos):
                if act and not en_seg:
                    en_seg, ini_b = True, bi
                elif not act and en_seg:
                    segs.append((ini_b, bi))
                    en_seg = False
            if en_seg:
                segs.append((ini_b, len(activos)))
            for sa, sb in segs[:4]:
                xa, xb_s = float(bordes[sa]), float(bordes[sb])
                ms = (p_z[:, 0] >= xa) & (p_z[:, 0] <= xb_s + 1e-6)
                if int(ms.sum()) < 6:
                    continue
                ps = p_z[ms]
                cs = c_z[ms] if c_z is not None else None
                subzonas.append({
                    "x": [round(float(ps[:, 0].min()), 4), round(float(ps[:, 0].max()), 4)],
                    "y": [round(float(ps[:, 1].min()), 4), round(float(ps[:, 1].max()), 4)],
                    "x_centro": round(float(0.5 * (ps[:, 0].min() + ps[:, 0].max())), 4),
                    "y_centro": round(float(0.5 * (ps[:, 1].min() + ps[:, 1].max())), 4),
                    "ancho": round(float(ps[:, 0].max() - ps[:, 0].min()), 4),
                    "fondo": round(float(ps[:, 1].max() - ps[:, 1].min()), 4),
                    "color": _color_dominante(cs),
                })

        cortes.append({
            "franja": i + 1,
            "z_pct": [round(i * 100.0 / n_cortes, 1), round((i + 1) * 100.0 / n_cortes, 1)],
            "z_m": [round(z0, 4), round(z1, 4)],
            "ancho_x_m": round(xmax - xmin, 4),
            "fondo_y_m": round(ymax - ymin, 4),
            "x_centro_m": round(float(0.5 * (xmin + xmax)), 4),
            "y_centro_m": round(float(0.5 * (ymin + ymax)), 4),
            "x_rango_m": [round(xmin, 4), round(xmax, 4)],
            "y_rango_m": [round(ymin, 4), round(ymax, 4)],
            "color": _color_dominante(c_z),
            "componentes_x": len(subzonas) or 1,
            "subzonas": subzonas,
        })

    # Paleta 3D global con ubicación vertical media de cada color
    paleta_3d: list[dict[str, Any]] = []
    if vcols is not None and len(vcols) >= 16:
        q = (vcols // 32).astype(int)
        cod = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
        claves, cuentas = np.unique(cod, return_counts=True)
        for idx_c in np.argsort(-cuentas)[:6]:
            m_c = cod == claves[idx_c]
            rgb_m = vcols[m_c].mean(axis=0).astype(int)
            z_pct_m = float(((pts[m_c, 2] - mn[2]) / alto_total * 100.0).mean())
            paleta_3d.append({
                "hex": "#%02X%02X%02X" % (int(rgb_m[0]), int(rgb_m[1]), int(rgb_m[2])),
                "porcentaje": round(float(cuentas[idx_c]) / len(vcols) * 100.0, 1),
                "altura_media_pct": round(z_pct_m, 1),
            })

    return {
        "dimensiones_m": [round(float(dim[0]), 4), round(float(dim[1]), 4), round(float(dim[2]), 4)],
        "dimensiones_mm": [round(float(dim[0] * 1000.0), 1), round(float(dim[1] * 1000.0), 1), round(float(dim[2] * 1000.0), 1)],
        "simetria_x_3d": sim_x,
        "cortes_z": cortes,
        "paleta_3d": paleta_3d,
    }


def main() -> None:
    t0 = time.time()
    ap = argparse.ArgumentParser(description="Motor Neural 3D de Matick (Hunyuan3D-2mini + SDXL-Turbo + CLIP)")
    ap.add_argument("--analizar", type=str, default="", help="Analiza una imagen (CLIP + geometría) e imprime JSON")
    ap.add_argument("--imagen", type=str, default="", help="Ruta de la imagen frontal de entrada")
    ap.add_argument("--imagen-trasera", type=str, default="", help="Ruta opcional de la vista trasera para color 360°")
    ap.add_argument("--imagen-lateral", type=str, default="", help="Ruta opcional de la vista lateral para color 360°")
    ap.add_argument("--texto", type=str, default="", help="Descripción en texto (genera imagen conceptual con SDXL-Turbo)")
    ap.add_argument("--salida", type=str, default="", help="Ruta del .glb esculpido de salida")
    ap.add_argument("--pasos", type=int, default=8)
    ap.add_argument("--octree", type=int, default=380)
    ap.add_argument("--max-caras", type=int, default=120000)
    ap.add_argument("--objetivo-poligonos", type=int, default=0, help="Presupuesto opcional hasta 2,000,000 polígonos")
    ap.add_argument("--semilla", type=int, default=12345)
    ap.add_argument("--altura-m", type=float, default=0.0, help="Altura física objetivo en metros para el plano 3D")
    args = ap.parse_args()

    if args.analizar:
        ruta_an = Path(args.analizar).resolve()
        if not ruta_an.is_file():
            raise FileNotFoundError(f"Imagen para analizar no encontrada: {ruta_an}")
        res_an = analizar_imagen_3d(ruta_an)
        print("MATICK_ANALISIS_3D " + json.dumps(res_an, ensure_ascii=False))
        return

    if not args.salida:
        raise ValueError("Debes indicar --salida al construir un modelo 3D.")

    salida = Path(args.salida).resolve()
    salida.parent.mkdir(parents=True, exist_ok=True)
    imagen_concepto: Path | None = None

    if args.imagen:
        ruta_img = Path(args.imagen).resolve()
        if not ruta_img.is_file():
            raise FileNotFoundError(f"Imagen de entrada no encontrada: {ruta_img}")
    elif args.texto.strip():
        imagen_concepto = salida.parent / "concepto-ia.png"
        ruta_img = generar_concepto_sdxl_turbo(args.texto.strip(), imagen_concepto, semilla=args.semilla)
    else:
        raise ValueError("Debes indicar --imagen o --texto.")

    ruta_limpia = salida.parent / "entrada-limpia.png"
    img_tras_p = Path(args.imagen_trasera).resolve() if args.imagen_trasera else None
    img_lat_p = Path(args.imagen_lateral).resolve() if args.imagen_lateral else None
    mesh, meta = reconstruir_con_verificacion(
        ruta_img,
        ruta_limpia,
        pasos=args.pasos,
        octree=args.octree,
        max_caras=args.max_caras,
        semilla=args.semilla,
        ruta_img_trasera=img_tras_p,
        ruta_img_lateral=img_lat_p,
        objetivo_poligonos=args.objetivo_poligonos,
    )
    mesh.export(str(salida))

    plano_3d = extraer_plano_ingenieria_3d(mesh, altura_m=float(args.altura_m or 0.0))
    ruta_plano = salida.parent / "plano-pasada1.json"
    if plano_3d:
        try:
            ruta_plano.write_text(json.dumps(plano_3d, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    resultado = {
        "ok": True,
        "glb": str(salida),
        "entrada_limpia": str(ruta_limpia),
        "concepto_ia": str(imagen_concepto) if imagen_concepto else None,
        "plano_3d_archivo": str(ruta_plano) if plano_3d else None,
        "plano_3d": plano_3d,
        "segundos_total": round(time.time() - t0, 2),
        **meta,
    }
    print("MATICK_NEURAL_3D " + json.dumps(resultado, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        print("MATICK_NEURAL_3D " + json.dumps({
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:400]}",
            "traceback": tb[-1200:],
        }, ensure_ascii=False))
        sys.exit(1)
