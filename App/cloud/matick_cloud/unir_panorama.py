"""Une las fotos de un barrido de la cámara Steren en un panorama (se ejecuta con el Python del venv, que tiene numpy).

Uso: python -I unir_panorama.py <carpeta del mapa>
Lee <carpeta>/fotos.json ([{"archivo", "fila", "orden"}...]) y escribe panorama.jpg, panorama-chico.jpg y layout.json.

Cómo: dentro de cada fila, correlación de fase entre fotos vecinas (dx, dy); entre filas, la foto del extremo donde
empieza la fila nueva contra la foto del mismo extremo de la fila anterior. Luego se pegan todas con mezcla suave.
La cámara solo gira (no se mueve de lugar), así que es una vista 360° del cuarto, no una reconstrucción con profundidad.
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ANCHO_TRABAJO = 320      # resolución para medir los corrimientos


def abrir(ruta, modo="RGB"):
    """Foto sin la franja de arriba donde la cámara pinta la fecha y hora."""
    im = Image.open(ruta).convert(modo)
    return im.crop((0, int(im.height * 0.08), im.width, im.height))


def gris(ruta, ancho):
    im = abrir(ruta, "L")
    alto = round(im.height * ancho / im.width)
    return np.asarray(im.resize((ancho, alto)), dtype=np.float32)


RECORTE_ARRIBA = 0.08    # franja de la hora que pinta la cámara (se quita de cada foto)
PASO_X = 0.36            # corrimiento esperado por paso horizontal (0.6 s a 0.6 de velocidad ≈ 36 % del ancho)
PASO_Y = 0.34            # corrimiento esperado entre alturas (0.55 s ≈ 34 % del alto)


def fase(a, b, esperado=None, tolerancia=0.12, tol_y=None):
    """Corrimiento (dx, dy) de b respecto a a, y confianza. Con `esperado` (dx, dy en px) solo busca el pico cerca de ahí."""
    h = min(a.shape[0], b.shape[0]); w = min(a.shape[1], b.shape[1])
    a = a[:h, :w] - a[:h, :w].mean(); b = b[:h, :w] - b[:h, :w].mean()
    ventana = np.outer(np.hanning(h), np.hanning(w))
    fa, fb = np.fft.fft2(a * ventana), np.fft.fft2(b * ventana)
    r = fa * np.conj(fb)
    r /= np.abs(r) + 1e-9
    c = np.abs(np.fft.ifft2(r))
    if esperado is not None:   # máscara: solo picos a ±tolerancia del corrimiento esperado
        ys = np.arange(h); xs = np.arange(w)
        ys = np.where(ys > h // 2, ys - h, ys); xs = np.where(xs > w // 2, xs - w, xs)
        dentro = (np.abs(ys[:, None] - esperado[1]) <= (tolerancia if tol_y is None else tol_y) * h) & (np.abs(xs[None, :] - esperado[0]) <= tolerancia * w)
        c = np.where(dentro, c, 0)
    y, x = np.unravel_index(np.argmax(c), c.shape)
    if y > h // 2: y -= h
    if x > w // 2: x -= w
    return float(x), float(y), float(c.max() / (c.mean() + 1e-9)) / 100.0


def main(carpeta):
    carpeta = Path(carpeta)
    fotos = json.loads((carpeta / "fotos.json").read_text(encoding="utf-8"))
    filas = {}
    for f in fotos:
        filas.setdefault(f["fila"], []).append(f)
    for v in filas.values():
        v.sort(key=lambda f: f["orden"])
    muestra = abrir(carpeta / fotos[0]["archivo"])
    W, H = muestra.size
    k = W / ANCHO_TRABAJO
    hw = round(H / k)                      # alto de trabajo
    cache = {}

    def g(f):
        if f["archivo"] not in cache:
            cache[f["archivo"]] = gris(carpeta / f["archivo"], ANCHO_TRABAJO)
        return cache[f["archivo"]]

    # fase(a, b) da d tal que a(x) ≈ b(x - d): es justo cuánto más allá queda b en el panorama → pos(b) = pos(a) + d.
    pos = {}
    confianzas = []
    usados_modelo = 0
    filas_ordenadas = sorted(filas)
    for i, fila in enumerate(filas_ordenadas):
        lista = filas[fila]
        lado = 1 if i % 2 == 0 else -1     # zigzag: fila 0 hacia la derecha, fila 1 hacia la izquierda…
        if i == 0:
            pos[lista[0]["archivo"]] = (0.0, 0.0)
        else:  # la primera foto de esta fila está arriba de la última de la fila anterior (mismo giro)
            ancla = filas[filas_ordenadas[i - 1]][-1]
            esperado = (0.0, -PASO_Y * hw)  # medido: subir da corrimiento negativo
            dx, dy, conf = fase(g(ancla), g(lista[0]), esperado, 0.15)
            if conf < 0.08:
                dx, dy = esperado; usados_modelo += 1
            confianzas.append(conf)
            px, py = pos[ancla["archivo"]]
            pos[lista[0]["archivo"]] = (px + dx * k, py + dy * k)
        for a, b in zip(lista, lista[1:]):
            esperado = (lado * PASO_X * ANCHO_TRABAJO, 0.0)  # medido: girar a la derecha da corrimiento positivo
            dx, dy, conf = fase(g(a), g(b), esperado, 0.12, tol_y=0.025)  # misma altura: casi sin movimiento vertical
            if conf < 0.08:
                dx, dy = esperado; usados_modelo += 1
            confianzas.append(conf)
            px, py = pos[a["archivo"]]
            pos[b["archivo"]] = (px + dx * k, py + dy * k)

    xs = [p[0] for p in pos.values()]; ys = [p[1] for p in pos.values()]
    x0, y0 = min(xs), min(ys)
    ancho_tot = int(max(xs) - x0 + W); alto_tot = int(max(ys) - y0 + H)
    escala = min(1.0, 9000 / ancho_tot)          # tope de tamaño para no gastar memoria
    AW, AH = max(1, int(ancho_tot * escala)), max(1, int(alto_tot * escala))
    fw, fh = max(1, int(W * escala)), max(1, int(H * escala))
    lienzo = np.zeros((AH, AW, 3), np.float32)
    pesos = np.zeros((AH, AW, 1), np.float32)
    # peso: 1 en el centro y 0 en los bordes (mezcla suave en las uniones)
    wx = 1 - np.abs(np.linspace(-1, 1, fw)); wy = 1 - np.abs(np.linspace(-1, 1, fh))
    peso = (np.outer(wy, wx) ** 6)[..., None].astype(np.float32) + 1e-6   # manda el centro de cada foto (menos deformación)
    for f in fotos:
        px, py = pos[f["archivo"]]
        x = int((px - x0) * escala); y = int((py - y0) * escala)
        im = np.asarray(abrir(carpeta / f["archivo"]).resize((fw, fh)), dtype=np.float32)
        x2, y2 = min(AW, x + fw), min(AH, y + fh)
        lienzo[y:y2, x:x2] += im[: y2 - y, : x2 - x] * peso[: y2 - y, : x2 - x]
        pesos[y:y2, x:x2] += peso[: y2 - y, : x2 - x]
    vacio = pesos[..., 0] < 1e-3
    final = (lienzo / np.maximum(pesos, 1e-4)).clip(0, 255).astype(np.uint8)
    final[vacio] = (24, 22, 20)
    img = Image.fromarray(final)
    img.save(carpeta / "panorama.jpg", quality=88)
    chico = img.copy(); chico.thumbnail((2400, 2400)); chico.save(carpeta / "panorama-chico.jpg", quality=85)
    layout = {"ancho": AW, "alto": AH, "fotos": len(fotos), "filas": len(filas),
              "confianza_media": round(sum(confianzas) / max(1, len(confianzas)), 3), "pasos_por_modelo": usados_modelo,
              "posiciones": {a: [round((p[0] - x0) * escala), round((p[1] - y0) * escala)] for a, p in pos.items()},
              "foto_ancho": fw, "foto_alto": fh}
    (carpeta / "layout.json").write_text(json.dumps(layout), encoding="utf-8")
    print(json.dumps({"ok": True, "ancho": AW, "alto": AH, "confianza": layout["confianza_media"]}))


if __name__ == "__main__":
    main(sys.argv[1])
