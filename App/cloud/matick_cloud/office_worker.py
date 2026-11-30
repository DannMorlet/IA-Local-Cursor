"""Constructor de Word (.docx) y PowerPoint (.pptx) de Matick (2026-11-22).

Corre con runtime\\aprendizaje-local\\venv (python-docx, python-pptx, Pillow).
Entrada (stdin, JSON): {"spec": {...}, "salida": "C:\\...\\archivo.docx|.pptx"}
Salida  (stdout, JSON): {"ok": true, "tipo": "docx|pptx", "paginas_aprox"|"diapositivas": n, "imagenes": n}

El contenido llega ya escrito, investigado y revisado por el modelo (office_docs.py); aquí solo se maqueta con
diseño editorial: portada, índice, estilos, recuadros, tablas, figuras con pie y referencias (Word); y diapositivas
16:9 con portada, contenido con viñetas numeradas, foto, datos en tabla, cita, cierre y notas del orador (PowerPoint).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")
_INLINE = re.compile(r"\*\*(.+?)\*\*|\*(.+?)\*|`([^`]+)`")
_RECUADRO = re.compile(r"^\*\*([^*:]{2,30}):?\*\*:?\s*(.*)$")
_EMOJI = re.compile("[⌀-⏿☀-➿⬀-⯿\U0001f000-\U0001ffff]+")


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _mezcla(c: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(v + (255 - v) * t) for v in c)  # type: ignore[return-value]


def _fecha() -> str:
    hoy = date.today()
    return "%d de %s de %d" % (hoy.day, _MESES[hoy.month - 1], hoy.year)


def _trozos(texto: str) -> list[tuple[str, str]]:
    """«Hola **mundo** y *más*» -> [("Hola ", ""), ("mundo", "b"), (" y ", ""), ("más", "i")]."""
    salida, pos = [], 0
    for m in _INLINE.finditer(texto):
        if m.start() > pos:
            salida.append((texto[pos:m.start()], ""))
        if m.group(1) is not None:
            salida.append((m.group(1), "b"))
        elif m.group(2) is not None:
            salida.append((m.group(2), "i"))
        else:
            salida.append((m.group(3), "c"))
        pos = m.end()
    if pos < len(texto):
        salida.append((texto[pos:], ""))
    return salida


# ============================================================================ WORD
def construir_docx(spec: dict[str, Any], salida: Path) -> dict[str, Any]:
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    pal = spec.get("paleta") or {}
    principal = _hex(pal.get("principal", "#1B4F72"))
    acento = _hex(pal.get("acento", "#E67E22"))
    cuerpo_font, titulo_font = "Calibri", "Segoe UI Semibold"

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.59), Cm(27.94)   # carta
    for lado in ("left_margin", "right_margin"):
        setattr(sec, lado, Cm(2.5))
    sec.top_margin, sec.bottom_margin = Cm(2.4), Cm(2.2)

    estilos = doc.styles
    normal = estilos["Normal"]
    normal.font.name = cuerpo_font
    normal.font.size = Pt(11)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), cuerpo_font)
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.line_spacing = 1.18
    for nivel, tam in ((1, 20), (2, 14.5), (3, 12.5)):
        h = estilos["Heading %d" % nivel]
        h.font.name, h.font.size, h.font.bold = titulo_font, Pt(tam), True
        h.font.color.rgb = RGBColor(*(principal if nivel < 3 else _mezcla(principal, 0.15)))
        h.element.rPr.rFonts.set(qn("w:eastAsia"), titulo_font)
        h.paragraph_format.space_before = Pt(18 if nivel == 1 else 12)
        h.paragraph_format.space_after = Pt(6)
        h.paragraph_format.keep_with_next = True

    def sombrear(celda, color: tuple[int, int, int]) -> None:
        tc = celda._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), "%02X%02X%02X" % color)
        tc.append(shd)

    def bordes_celda(celda, color: tuple[int, int, int], izquierdo_grueso: bool = False) -> None:
        tc = celda._tc.get_or_add_tcPr()
        b = OxmlElement("w:tcBorders")
        for lado in ("top", "left", "bottom", "right"):
            e = OxmlElement("w:" + lado)
            e.set(qn("w:val"), "single")
            e.set(qn("w:sz"), "24" if (izquierdo_grueso and lado == "left") else "4")
            e.set(qn("w:color"), "%02X%02X%02X" % color)
            b.append(e)
        tc.append(b)

    def escribir(parrafo, texto: str, tam: float | None = None, color=None, negrita=False) -> None:
        for trozo, estilo in _trozos(texto):
            r = parrafo.add_run(trozo)
            r.bold = negrita or estilo == "b"
            r.italic = estilo == "i"
            if estilo == "c":
                r.font.name = "Consolas"
            if tam:
                r.font.size = Pt(tam)
            if color:
                r.font.color.rgb = RGBColor(*color)

    def campo(parrafo, instr: str) -> None:
        r = parrafo.add_run()
        for tipo, texto in (("begin", None), (None, instr), ("separate", None), (None, "1"), ("end", None)):
            if tipo:
                e = OxmlElement("w:fldChar")
                e.set(qn("w:fldCharType"), tipo)
                r._r.append(e)
            elif texto == instr:
                e = OxmlElement("w:instrText")
                e.set(qn("xml:space"), "preserve")
                e.text = instr
                r._r.append(e)
            else:
                t = OxmlElement("w:t")
                t.text = texto
                r._r.append(t)

    # ---- portada
    banda = doc.add_table(rows=1, cols=1)
    banda.alignment = WD_TABLE_ALIGNMENT.CENTER
    c = banda.rows[0].cells[0]
    sombrear(c, principal)
    p = c.paragraphs[0]
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(70), Pt(6)
    escribir(p, spec.get("titulo", "Documento"), 30, (255, 255, 255), True)
    p2 = c.add_paragraph()
    escribir(p2, spec.get("subtitulo", ""), 14, _mezcla(principal, 0.75))
    p3 = c.add_paragraph()
    p3.paragraph_format.space_after = Pt(60)
    escribir(p3, _fecha() + "  ·  " + spec.get("autor", "Matick Studio LM"), 10.5, _mezcla(principal, 0.6))
    portada_img = spec.get("portada_imagen")
    if portada_img and Path(portada_img).is_file():
        pi = doc.add_paragraph()
        pi.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pi.paragraph_format.space_before = Pt(18)
        pi.add_run().add_picture(portada_img, width=Cm(16.5))
    resumen = (spec.get("resumen") or "").strip()
    if resumen:
        pr = doc.add_paragraph()
        pr.paragraph_format.space_before = Pt(14)
        escribir(pr, resumen, 11.5, (70, 70, 78))
        pr.runs[0].italic = True if pr.runs else None

    # ---- índice
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    doc.add_heading("Contenido", level=1)
    for i, s in enumerate(spec.get("secciones") or [], 1):
        pi = doc.add_paragraph()
        pi.paragraph_format.space_after = Pt(3)
        escribir(pi, "%d.  %s" % (i, s.get("titulo", "")), 11.5, (50, 50, 58))
    if spec.get("bibliografia"):
        escribir(doc.add_paragraph(), "Referencias", 11.5, (50, 50, 58))

    # ---- encabezado y pie: en todas las páginas menos la portada
    sec.different_first_page_header_footer = True
    eh = sec.header.paragraphs[0]
    eh.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    escribir(eh, spec.get("titulo", "")[:90], 8.5, (130, 130, 140))
    pie = sec.footer.paragraphs[0]
    pie.alignment = WD_ALIGN_PARAGRAPH.CENTER
    escribir(pie, "Página ", 9, (130, 130, 140))
    campo(pie, "PAGE")
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ---- secciones
    figura = 0
    for i, s in enumerate(spec.get("secciones") or [], 1):
        doc.add_heading("%d. %s" % (i, s.get("titulo", "")), level=1)
        img = s.get("imagen")
        if img and Path(img).is_file():
            figura += 1
            pf = doc.add_paragraph()
            pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pf.paragraph_format.keep_with_next = True
            pf.add_run().add_picture(img, width=Cm(14.5))
            pc = doc.add_paragraph()
            pc.alignment = WD_ALIGN_PARAGRAPH.CENTER
            escribir(pc, "Figura %d. %s%s" % (figura, s.get("titulo", ""), (" · Fuente: " + s["imagen_fuente"]) if s.get("imagen_fuente") else ""),
                     8.5, (110, 110, 120))
            pc.runs[0].italic = True
        lineas = (s.get("texto") or "").split("\n")
        k = 0
        while k < len(lineas):
            linea = lineas[k].rstrip()
            if not linea.strip():
                k += 1
                continue
            if linea.startswith("|"):
                filas = []
                while k < len(lineas) and lineas[k].strip().startswith("|"):
                    celdas = [x.strip() for x in lineas[k].strip().strip("|").split("|")]
                    if not all(re.fullmatch(r":?-{2,}:?", x or "--") for x in celdas):
                        filas.append(celdas)
                    k += 1
                if filas:
                    ncol = max(len(f) for f in filas)
                    tabla = doc.add_table(rows=len(filas), cols=ncol)
                    tabla.alignment = WD_TABLE_ALIGNMENT.CENTER
                    tabla.style = "Table Grid"
                    for fi, fila in enumerate(filas):
                        for ci in range(ncol):
                            celda = tabla.rows[fi].cells[ci]
                            par = celda.paragraphs[0]
                            escribir(par, fila[ci] if ci < len(fila) else "", 10, (255, 255, 255) if fi == 0 else None, fi == 0)
                            if fi == 0:
                                sombrear(celda, principal)
                            elif fi % 2 == 0:
                                sombrear(celda, _mezcla(principal, 0.9))
                    doc.add_paragraph().paragraph_format.space_after = Pt(2)
                continue
            if linea.startswith(">"):
                bloque = []
                while k < len(lineas) and lineas[k].startswith(">"):
                    bloque.append(lineas[k].lstrip("> ").strip())
                    k += 1
                etiqueta, resto = "", " ".join(bloque)
                m = _RECUADRO.match(bloque[0] if bloque else "")
                if m:
                    etiqueta, resto = m.group(1).strip(), " ".join([m.group(2)] + bloque[1:]).strip()
                caja = doc.add_table(rows=1, cols=1)
                celda = caja.rows[0].cells[0]
                bordes_celda(celda, acento, izquierdo_grueso=True)   # el esquema OpenXML exige tcBorders ANTES que shd
                sombrear(celda, _mezcla(acento, 0.88))
                if etiqueta:
                    pe = celda.paragraphs[0]
                    escribir(pe, etiqueta.upper(), 9, acento, True)
                    pt = celda.add_paragraph()
                else:
                    pt = celda.paragraphs[0]
                escribir(pt, resto, 10.5, (45, 45, 52))
                doc.add_paragraph().paragraph_format.space_after = Pt(2)
                continue
            m = re.match(r"^(#{2,4})\s+(.*)$", linea)
            if m:
                doc.add_heading(_EMOJI.sub("", m.group(2)).strip(), level=min(3, len(m.group(1))))
                k += 1
                continue
            m = re.match(r"^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$", linea)
            if m:
                par = doc.add_paragraph(style="List Number" if m.group(1) else "List Bullet")
                escribir(par, m.group(2))
                k += 1
                continue
            if linea.strip().startswith("$$") or linea.strip().startswith("ECUACION:"):
                par = doc.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                escribir(par, linea.strip().strip("$").removeprefix("ECUACION:").strip(), 12, principal)
                par.runs[0].italic = True
                k += 1
                continue
            par = doc.add_paragraph()
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            escribir(par, linea.strip())
            k += 1

    # ---- referencias
    if spec.get("bibliografia"):
        doc.add_heading("Referencias", level=1)
        for n, url in enumerate(spec["bibliografia"], 1):
            par = doc.add_paragraph()
            par.paragraph_format.space_after = Pt(2)
            escribir(par, "[%d] %s" % (n, url), 9, (60, 60, 70))
    salida.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(salida))
    palabras = sum(len((s.get("texto") or "").split()) for s in spec.get("secciones") or [])
    return {"ok": True, "tipo": "docx", "secciones": len(spec.get("secciones") or []), "figuras": figura,
            "palabras": palabras, "paginas_aprox": 2 + max(1, round(palabras / 420 + figura * 0.35))}


# ============================================================================ POWERPOINT
def construir_pptx(spec: dict[str, Any], salida: Path) -> dict[str, Any]:
    from PIL import Image
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    pal = spec.get("paleta") or {}
    principal = _hex(pal.get("principal", "#1B4F72"))
    acento = _hex(pal.get("acento", "#E67E22"))
    oscuro = tuple(max(0, int(v * 0.55)) for v in principal)
    fuente = "Segoe UI"
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height
    blanco = prs.slide_layouts[6]
    total = len(spec.get("diapositivas") or [])
    imagenes = 0

    def rect(sl, x, y, w, h, color, forma=MSO_SHAPE.RECTANGLE):
        s = sl.shapes.add_shape(forma, x, y, w, h)
        s.fill.solid()
        s.fill.fore_color.rgb = RGBColor(*color)
        s.line.fill.background()
        s.shadow.inherit = False
        return s

    def texto(sl, x, y, w, h, contenido: str, tam: float, color, negrita=False, alinear=PP_ALIGN.LEFT,
              anclar=MSO_ANCHOR.TOP, interlineado=1.1):
        caja = sl.shapes.add_textbox(x, y, w, h)
        tf = caja.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anclar
        tf.margin_left = tf.margin_right = Inches(0.05)
        p = tf.paragraphs[0]
        p.alignment = alinear
        p.line_spacing = interlineado
        for trozo, est in _trozos(_EMOJI.sub("", contenido)):
            r = p.add_run()
            r.text = trozo
            r.font.size, r.font.name = Pt(tam), fuente
            r.font.bold = negrita or est == "b"
            r.font.italic = est == "i"
            r.font.color.rgb = RGBColor(*color)
        return caja

    def foto_cubriendo(sl, ruta: str, x, y, w, h):
        """Pone la foto llenando el recuadro sin deformarla (recorta lo que sobra)."""
        with Image.open(ruta) as im:
            iw, ih = im.size
        pic = sl.shapes.add_picture(ruta, x, y, w, h)
        caja, foto = w / h, iw / ih
        if foto > caja:
            sobra = (1 - caja / foto) / 2
            pic.crop_left = pic.crop_right = sobra
        else:
            sobra = (1 - foto / caja) / 2
            pic.crop_top = pic.crop_bottom = sobra
        return pic

    def pie(sl, n: int, oscuro_fondo=False):
        col = (200, 205, 215) if oscuro_fondo else (140, 140, 150)
        texto(sl, Inches(0.6), H - Inches(0.5), Inches(8), Inches(0.3), spec.get("titulo", "")[:80], 9, col)
        texto(sl, W - Inches(1.6), H - Inches(0.5), Inches(1), Inches(0.3), "%d / %d" % (n, total), 9, col, alinear=PP_ALIGN.RIGHT)

    def notas(sl, d):
        if d.get("notas"):
            sl.notes_slide.notes_text_frame.text = d["notas"]

    for n, d in enumerate(spec.get("diapositivas") or [], 1):
        sl = prs.slides.add_slide(blanco)
        tipo = d.get("tipo", "contenido")
        img = d.get("imagen") if d.get("imagen") and Path(d["imagen"]).is_file() else None
        if tipo == "portada":
            rect(sl, 0, 0, W, H, oscuro)
            if img:
                foto_cubriendo(sl, img, int(W * 0.48), 0, W - int(W * 0.48), H)
                imagenes += 1
            rect(sl, 0, 0, int(W * 0.5), H, principal)
            rect(sl, Inches(0.8), Inches(2.35), Inches(1.1), Inches(0.09), acento)
            largo_t = len(spec.get("titulo", ""))
            texto(sl, Inches(0.8), Inches(2.6), Inches(5.6), Inches(2.4), spec.get("titulo", ""),
                  40 if largo_t <= 28 else 32 if largo_t <= 55 else 26, (255, 255, 255), True,
                  anclar=MSO_ANCHOR.TOP, interlineado=1.0)
            texto(sl, Inches(0.8), Inches(5.0), Inches(5.6), Inches(1.2), spec.get("subtitulo", ""), 17, _mezcla(principal, 0.72))
            texto(sl, Inches(0.8), H - Inches(0.9), Inches(5.6), Inches(0.4), _fecha() + " · " + spec.get("autor", "Matick Studio LM"),
                  11, _mezcla(principal, 0.55))
        elif tipo == "cita":
            rect(sl, 0, 0, W, H, principal)
            texto(sl, Inches(1.2), Inches(0.9), Inches(2), Inches(1.6), "“", 120, acento, True)
            texto(sl, Inches(1.6), Inches(2.1), Inches(10.2), Inches(3.2), d.get("cita") or d.get("titulo", ""), 30, (255, 255, 255),
                  alinear=PP_ALIGN.LEFT, anclar=MSO_ANCHOR.MIDDLE, interlineado=1.15)
            if d.get("autor"):
                texto(sl, Inches(1.6), Inches(5.5), Inches(10), Inches(0.6), "— " + d["autor"], 16, _mezcla(principal, 0.7))
            pie(sl, n, True)
        elif tipo == "cierre":
            rect(sl, 0, 0, W, H, oscuro)
            rect(sl, int(W / 2) - Inches(0.6), Inches(2.2), Inches(1.2), Inches(0.09), acento)
            texto(sl, Inches(1), Inches(2.5), W - Inches(2), Inches(1.3), d.get("titulo") or "Gracias", 44, (255, 255, 255), True,
                  alinear=PP_ALIGN.CENTER)
            puntos = d.get("puntos") or []
            if puntos:
                texto(sl, Inches(2), Inches(4.0), W - Inches(4), Inches(2.2), "   ·   ".join(puntos[:3]), 17, _mezcla(principal, 0.7),
                      alinear=PP_ALIGN.CENTER, interlineado=1.3)
            pie(sl, n, True)
        else:
            rect(sl, 0, 0, W, H, (250, 250, 252))
            rect(sl, 0, 0, Inches(0.18), H, principal)
            texto(sl, Inches(0.7), Inches(0.45), Inches(11.8), Inches(1.0), d.get("titulo", ""), 30, principal, True,
                  anclar=MSO_ANCHOR.MIDDLE)
            rect(sl, Inches(0.72), Inches(1.45), Inches(1.0), Inches(0.07), acento)
            ancho_txt = Inches(6.6) if img else Inches(11.9)
            if img:
                x_img, y_img = Inches(7.75), Inches(1.75)
                w_img, h_img = W - x_img - Inches(0.6), H - y_img - Inches(0.9)
                foto_cubriendo(sl, img, x_img, y_img, w_img, h_img)
                imagenes += 1
                if d.get("imagen_fuente"):
                    texto(sl, x_img, y_img + h_img + Inches(0.02), w_img, Inches(0.3), "Fuente: " + d["imagen_fuente"], 8,
                          (150, 150, 160), alinear=PP_ALIGN.RIGHT)
            tabla = d.get("tabla") if isinstance(d.get("tabla"), list) else None
            if tipo == "datos" and tabla and all(isinstance(f, list) for f in tabla):
                filas, cols = len(tabla[:8]), max(len(f) for f in tabla[:8])
                forma = sl.shapes.add_table(filas, cols, Inches(0.75), Inches(1.9), ancho_txt, Inches(0.62) * filas)
                t = forma.table
                for fi, fila in enumerate(tabla[:8]):
                    for ci in range(cols):
                        celda = t.cell(fi, ci)
                        celda.text = str(fila[ci]) if ci < len(fila) else ""
                        celda.fill.solid()
                        celda.fill.fore_color.rgb = RGBColor(*(principal if fi == 0 else (_mezcla(principal, 0.9) if fi % 2 else (255, 255, 255))))
                        for p in celda.text_frame.paragraphs:
                            for r in p.runs:
                                r.font.size, r.font.name = Pt(18 if fi == 0 else 17), fuente
                                r.font.bold = fi == 0
                                r.font.color.rgb = RGBColor(*((255, 255, 255) if fi == 0 else (40, 40, 48)))
            else:
                puntos = [p for p in (d.get("puntos") or []) if str(p).strip()][:5]
                alto_p = min(Inches(1.05), int((H - Inches(2.6)) / max(1, len(puntos))))
                tam = 20 if len(puntos) <= 3 else 18
                for j, punto in enumerate(puntos):
                    y = Inches(1.95) + j * alto_p
                    circ = rect(sl, Inches(0.76), y + Inches(0.04), Inches(0.56), Inches(0.56), acento if j == 0 else principal, MSO_SHAPE.OVAL)
                    tf = circ.text_frame
                    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                    tf.text = str(j + 1)
                    tf.paragraphs[0].alignment = PP_ALIGN.CENTER
                    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
                    for r in tf.paragraphs[0].runs:
                        r.font.size, r.font.bold, r.font.name = Pt(13), True, fuente
                        r.font.color.rgb = RGBColor(255, 255, 255)
                    texto(sl, Inches(1.45), y, ancho_txt - Inches(0.75), alto_p, str(punto), tam, (40, 40, 48), interlineado=1.08)
            pie(sl, n)
        notas(sl, d)

    if spec.get("bibliografia"):
        sl = prs.slides.add_slide(blanco)
        rect(sl, 0, 0, W, H, (250, 250, 252))
        rect(sl, 0, 0, Inches(0.18), H, principal)
        texto(sl, Inches(0.7), Inches(0.45), Inches(11), Inches(0.9), "Fuentes consultadas", 26, principal, True)
        lista = "\n".join("[%d] %s" % (i, u) for i, u in enumerate(spec["bibliografia"][:12], 1))
        caja = texto(sl, Inches(0.75), Inches(1.5), Inches(11.8), Inches(5.4), "", 12, (70, 70, 80))
        tf = caja.text_frame
        tf.paragraphs[0].text = ""
        for i, u in enumerate(spec["bibliografia"][:12], 1):
            p = tf.paragraphs[0] if i == 1 else tf.add_paragraph()
            r = p.add_run()
            r.text = "[%d] %s" % (i, u)
            r.font.size, r.font.name = Pt(12), fuente
            r.font.color.rgb = RGBColor(70, 70, 80)
        _ = lista
    salida.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(salida))
    return {"ok": True, "tipo": "pptx", "diapositivas": len(prs.slides), "imagenes": imagenes}


def main() -> None:
    datos = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    salida = Path(datos["salida"])
    try:
        if salida.suffix.lower() == ".docx":
            r = construir_docx(datos["spec"], salida)
        elif salida.suffix.lower() == ".pptx":
            r = construir_pptx(datos["spec"], salida)
        else:
            raise ValueError("Formato no soportado: " + salida.suffix)
    except Exception as exc:  # noqa: BLE001 - se informa al servidor
        import traceback
        r = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "detalle": traceback.format_exc()[-1500:]}
    sys.stdout.write(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
