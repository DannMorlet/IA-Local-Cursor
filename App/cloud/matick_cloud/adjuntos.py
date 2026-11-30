"""Adjuntos de Matick: cualquier archivo de hasta 60 MB.

Se guardan en datos\\adjuntos\\AAAA-MM-DD\\ y se interpretan para el modelo:
texto y código, PDF (texto y, si es escaneado, sus páginas como imagen), Word, Excel, PowerPoint,
OpenDocument, imágenes (visión), videos (cuadros clave con visión), ZIP (lista de contenido),
audio y otros binarios (datos reales del archivo; sin inventar su contenido).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

from . import lector

MAX_BYTES = 60 * 1024 * 1024
MAX_POR_MENSAJE = 10
TEXTO_POR_ARCHIVO = 60_000
TEXTO_TOTAL = 120_000
_ID = re.compile(r"^[a-z0-9]{16}$")

EXT_IMAGEN = {"png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff", "ico", "heic", "avif"}
EXT_VIDEO = {"mp4", "mkv", "mov", "avi", "webm", "wmv", "m4v", "flv", "3gp", "mpg", "mpeg", "ts"}
EXT_AUDIO = {
    "mp3", "wav", "ogg", "oga", "flac", "m4a", "m4b", "aac", "wma", "opus", "webm",
    "aif", "aiff", "aifc", "amr", "caf", "ape", "wv", "au", "snd", "ac3", "dts", "mid", "midi",
    "mka", "mpc", "mp+", "mpp", "mp1", "mp2", "mpga", "tta", "tak", "ra", "rm", "ram",
    "voc", "8svx", "w64", "rf64", "gsm", "vox", "ircam", "sf", "sbc", "thd", "mlp", "dsf", "dff",
}
EXT_CAD = {"ipt"}
EXT_APP_PAQUETE = {"apk", "aab", "jar", "war", "ear", "class", "asar", "whl", "pyc", "exe", "dll", "so", "elf"}
EXT_TEXTO = lector.TEXTO_EXT | {"jsx", "tsx", "vue", "php", "rb", "kt", "swift", "lua", "r", "m", "scala", "dart", "gradle",
                                "properties", "env", "gitignore", "dockerfile", "makefile", "csproj", "sln", "xaml", "svg",
                                "vtt", "ass", "nfo", "reg", "vbs", "asm", "pas", "bas", "md5", "sha256"}


def _raiz(root: Path) -> Path:
    return Path(root) / "datos" / "adjuntos"


def _nombre_seguro(nombre: str) -> str:
    nombre = Path(str(nombre or "archivo").replace("\\", "/")).name
    nombre = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nombre).strip(" .") or "archivo"
    return nombre[:120]


def guardar(root: Path, nombre: str, datos: bytes) -> dict[str, Any]:
    if not datos:
        raise ValueError("El archivo está vacío.")
    if len(datos) > MAX_BYTES:
        raise ValueError("Cada archivo puede pesar hasta 60 MB.")
    ident = secrets.token_hex(8)
    carpeta = _raiz(root) / time.strftime("%Y-%m-%d") / ident
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / _nombre_seguro(nombre)
    ruta.write_bytes(datos)
    info = {"id": ident, "nombre": ruta.name, "ruta": str(ruta), "tamano": len(datos), "tipo": tipo_de(ruta, datos[:16]),
            "subido": time.time()}
    (carpeta / "adjunto.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return info


def obtener(root: Path, ident: str) -> dict[str, Any] | None:
    if not isinstance(ident, str) or not _ID.match(ident):
        return None
    for meta in _raiz(root).glob("*/%s/adjunto.json" % ident):
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            ruta = Path(info["ruta"])
            if ruta.is_file():
                # Reclassify older uploads too; their saved metadata may predate format support.
                with ruta.open("rb") as archivo:
                    info["tipo"] = tipo_de(ruta, archivo.read(16))
                return info
        except (OSError, ValueError, KeyError):
            return None
    return None


def tipo_de(ruta: Path, cabecera: bytes = b"") -> str:
    ext = ruta.suffix.lower().lstrip(".")
    if cabecera.startswith(b"%PDF") or ext == "pdf":
        return "pdf"
    if ext in EXT_IMAGEN:
        return "imagen"
    if ext in EXT_VIDEO:
        return "video"
    if ext in EXT_AUDIO:
        return "audio"
    if ext in EXT_CAD:
        return "cad_inventor"
    if ext in ("docx", "docm", "dotx"):
        return "word"
    if ext in ("xlsx", "xlsm"):
        return "excel"
    if ext in ("pptx", "ppsx"):
        return "powerpoint"
    if ext in ("odt", "ods", "odp"):
        return "opendocument"
    if ext in ("zip", "7z", "rar", "tar", "gz"):
        return "comprimido"
    if ext in EXT_APP_PAQUETE:
        return "aplicacion"
    if ext in EXT_TEXTO or ruta.name.lower() in ("dockerfile", "makefile", "readme", "license"):
        return "texto"
    if tiene_pista_audio(ruta):
        return "audio"
    return "binario"


def tiene_pista_audio(ruta: Path) -> bool:
    """Detecta formatos de audio menos comunes con el FFprobe incluido en Matick."""
    ffprobe = Path(__file__).resolve().parents[3] / "tools" / "ffmpeg" / "bin" / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if not ffprobe.is_file():
        encontrado = shutil.which("ffprobe")
        if not encontrado:
            return False
        ffprobe = Path(encontrado)
    try:
        r = subprocess.run(
            [str(ffprobe), "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0", "-show_entries", "stream=codec_type",
             "-of", "default=noprint_wrappers=1:nokey=1", str(ruta)],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0 and "audio" in r.stdout.decode("utf-8", "replace").lower()
    except (OSError, subprocess.SubprocessError):
        return False


def _decodificar(datos: bytes) -> str:
    for cod in ("utf-8-sig", "utf-16") if datos[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return datos.decode(cod)
        except UnicodeDecodeError:
            continue
    return datos.decode("utf-8", "replace")


def _parece_texto(datos: bytes) -> bool:
    muestra = datos[:4096]
    if not muestra or b"\x00" in muestra:
        return False
    imprimibles = sum(1 for b in muestra if b in (9, 10, 13) or 32 <= b < 127 or b >= 128)
    return imprimibles / len(muestra) > 0.92


def _xml_texto(xml: str) -> str:
    xml = re.sub(r"</(a:p|w:p|text:p|text:h)>", "\n", xml)
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "", xml)).strip()


def _pptx(ruta: Path) -> str:
    with zipfile.ZipFile(ruta) as z:
        nombres = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                         key=lambda n: int(re.findall(r"\d+", n)[-1]))
        partes = []
        for i, n in enumerate(nombres, 1):
            partes.append("— Diapositiva %d —\n%s" % (i, _xml_texto(z.read(n).decode("utf-8", "ignore"))))
            notas = "ppt/notesSlides/notesSlide%d.xml" % i
            if notas in z.namelist():
                partes.append("(Notas: %s)" % _xml_texto(z.read(notas).decode("utf-8", "ignore"))[:1500])
    return "\n".join(partes)


def _xlsx(ruta: Path) -> str:
    """Hojas con sus celdas (valores y textos compartidos), en forma de tabla."""
    with zipfile.ZipFile(ruta) as z:
        compartidos = []
        if "xl/sharedStrings.xml" in z.namelist():
            xml = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
            compartidos = [_xml_texto(si) for si in re.findall(r"<si>(.*?)</si>", xml, re.S)]
        libro = z.read("xl/workbook.xml").decode("utf-8", "ignore") if "xl/workbook.xml" in z.namelist() else ""
        nombres_hojas = re.findall(r'<sheet[^>]*name="([^"]+)"', libro)
        hojas = sorted((n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                       key=lambda n: int(re.findall(r"\d+", n)[-1]))
        salida = []
        for k, h in enumerate(hojas):
            xml = z.read(h).decode("utf-8", "ignore")
            salida.append("== Hoja: %s ==" % (nombres_hojas[k] if k < len(nombres_hojas) else k + 1))
            for fila in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S)[:2000]:
                celdas = []
                for attrs, cuerpo in re.findall(r"<c([^>]*)>(.*?)</c>", fila, re.S):
                    v = re.search(r"<v>(.*?)</v>", cuerpo, re.S)
                    t = re.search(r'\bt="(\w+)"', attrs)
                    if t and t.group(1) == "s" and v:
                        try:
                            celdas.append(compartidos[int(v.group(1))])
                        except (ValueError, IndexError):
                            celdas.append("")
                    elif t and t.group(1) == "inlineStr":
                        celdas.append(_xml_texto(cuerpo))
                    else:
                        celdas.append(v.group(1) if v else "")
                if any(c.strip() for c in celdas):
                    salida.append(" | ".join(celdas))
    return "\n".join(salida)


def _opendocument(ruta: Path) -> str:
    with zipfile.ZipFile(ruta) as z:
        return _xml_texto(z.read("content.xml").decode("utf-8", "ignore"))


def _pdf(ruta: Path, con_imagenes: bool) -> tuple[str, list[str], int]:
    """Texto de todas las páginas; si casi no hay texto (escaneado), las primeras páginas como imagen."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(ruta))
    try:
        paginas = len(doc)
        textos, imagenes = [], []
        for i in range(paginas):
            pagina = doc[i]
            tp = pagina.get_textpage()
            t = tp.get_text_range().replace("\r\n", "\n").replace("\r", "\n").strip()
            tp.close()
            textos.append("— Página %d —\n%s" % (i + 1, t) if t else "— Página %d — (sin texto: es imagen)" % (i + 1))
            if sum(len(x) for x in textos) > TEXTO_POR_ARCHIVO * 2:
                textos.append("… (el resto de las páginas no se incluyó por longitud)")
                break
        letras = sum(len(re.sub(r"\s", "", t)) for t in textos)
        if con_imagenes and letras < 80 * max(1, min(paginas, 6)):  # escaneado: que el modelo lo vea
            for i in range(min(paginas, 4)):
                img = doc[i].render(scale=1.4).to_pil()
                imagenes.append(_data_url(img))
        return "\n".join(textos), imagenes, paginas
    finally:
        doc.close()


def _data_url(img: Any, lado: int = 1280) -> str:
    from PIL import Image
    img = img.convert("RGB") if img.mode not in ("RGB", "L") else img
    img.thumbnail((lado, lado), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=86)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _imagen(ruta: Path) -> tuple[str, list[str]]:
    from PIL import Image, ImageSequence
    with Image.open(ruta) as img:
        desc = "Imagen %s de %d×%d píxeles" % (img.format or ruta.suffix.upper().lstrip("."), img.width, img.height)
        cuadros = getattr(img, "n_frames", 1)
        if cuadros > 1:
            desc += ", animada con %d cuadros" % cuadros
            img.seek(0)
        exif = {}
        try:
            for k, v in (img.getexif() or {}).items():
                if k in (306, 271, 272):  # fecha, marca, modelo
                    exif[{306: "fecha", 271: "marca", 272: "cámara"}[k]] = str(v)[:40]
        except Exception:  # noqa: BLE001
            pass
        if exif:
            desc += " (" + ", ".join("%s: %s" % kv for kv in exif.items()) + ")"
        return desc, [_data_url(img.copy())]


def _comprimido(ruta: Path) -> str:
    if ruta.suffix.lower() != ".zip":
        return "Archivo comprimido %s: Matick solo puede listar el contenido de .zip; este formato no se abrió." % ruta.suffix
    with zipfile.ZipFile(ruta) as z:
        items = z.infolist()
        lineas = ["ZIP con %d elementos:" % len(items)]
        for it in items[:300]:
            lineas.append("  %s (%s)" % (it.filename, _kb(it.file_size)))
        textos = [it for it in items if Path(it.filename).suffix.lower().lstrip(".") in EXT_TEXTO and it.file_size < 300_000][:8]
        for it in textos:
            lineas.append("\n--- %s ---\n%s" % (it.filename, _decodificar(z.read(it))[:6000]))
    return "\n".join(lineas)


def _kb(n: float) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return ("%d %s" if u == "B" else "%.1f %s") % (n, u)
        n /= 1024
    return "%.1f TB" % n


def interpretar(info: dict[str, Any], con_vision: bool, visual: Any = None,
                cad_result: dict[str, Any] | None = None) -> dict[str, Any]:
    """Devuelve {"texto": str, "imagenes": [data_url], "nota": str} con lo que de verdad se pudo leer."""
    ruta = Path(info["ruta"])
    tipo = info["tipo"]
    cab = "[Archivo adjunto: %s · %s · %s · guardado en %s]" % (info["nombre"], tipo, _kb(info["tamano"]), ruta)
    imagenes: list[str] = []
    try:
        if tipo == "texto" or (tipo == "binario" and _parece_texto(ruta.read_bytes()[:4096])):
            cuerpo = _decodificar(ruta.read_bytes())
        elif tipo == "pdf":
            cuerpo, imagenes, paginas = _pdf(ruta, con_vision)
            cab += " (%d página%s)" % (paginas, "" if paginas == 1 else "s")
            if imagenes:
                cuerpo += "\n(El PDF parece escaneado: te muestro sus primeras páginas como imagen.)"
        elif tipo == "word":
            cuerpo = lector.texto_docx(str(ruta))
        elif tipo == "excel":
            cuerpo = _xlsx(ruta)
        elif tipo == "powerpoint":
            cuerpo = _pptx(ruta)
        elif tipo == "opendocument":
            cuerpo = _opendocument(ruta)
        elif tipo == "imagen":
            cuerpo, imgs = _imagen(ruta)
            if con_vision:
                imagenes = imgs
                cuerpo += ". Te la muestro abajo para que la veas."
            else:
                cuerpo += ". (El modelo cargado no tiene visión: no puedo ver la imagen, solo sus datos.)"
        elif tipo == "video":
            cuerpo = "Video %s." % ruta.suffix.upper().lstrip(".")
            extractor = getattr(visual, "extractor", None)
            if extractor is not None and extractor.disponible:
                r = extractor.cuadros(str(ruta), "video", 6, 768, espera=90)
                if r.get("ok"):
                    cuerpo = "Video de %s (%d×%d)." % (_hms(r.get("dur") or 0), r.get("w") or 0, r.get("h") or 0)
                    if con_vision:
                        imagenes = ["data:image/jpeg;base64," + c["jpg"] for c in r["cuadros"][:6]]
                        cuerpo += " Te muestro %d cuadros repartidos en el video, en los segundos: %s." % (
                            len(imagenes), ", ".join(_hms(c["t"]) for c in r["cuadros"][:6]))
                    else:
                        cuerpo += " (Sin visión en el modelo cargado: no puedo ver sus cuadros.)"
                else:
                    cuerpo += " No pude sacar cuadros: %s." % r.get("error", "formato no compatible")
            cuerpo += " No tengo transcripción de audio: describe solo lo que se ve."
        elif tipo == "audio":
            try:
                from . import audio_local
                tr = audio_local.transcribir_archivo(ruta, idioma="es", con_marcas=False, timeout=90.0)
                txt = str(tr.get("texto") or "").strip()
                motor = str(tr.get("motor") or "faster-whisper local")
                if txt:
                    cuerpo = (
                        "Nota/archivo de audio %s (%s) transcrito localmente con %s:\n\"%s\""
                        % (ruta.suffix.upper().lstrip("."), _kb(info["tamano"]), motor, txt)
                    )
                else:
                    cuerpo = (
                        "Archivo de audio %s (%s) analizado localmente con %s, pero no se detectó voz audible o estaba en silencio."
                        % (ruta.suffix.upper().lstrip("."), _kb(info["tamano"]), motor)
                    )
            except Exception as exc:  # noqa: BLE001
                cuerpo = (
                    "Archivo de audio %s de %s. No se pudo transcribir localmente en este momento (%s)."
                    % (ruta.suffix.upper().lstrip("."), _kb(info["tamano"]), str(exc)[:180])
                )
        elif tipo == "cad_inventor":
            if not isinstance(cad_result, dict):
                cuerpo = "No se ejecutó el importador CAD local; no se extrajeron dimensiones ni geometría."
            elif cad_result.get("error"):
                cuerpo = ("FreeCAD no pudo importar esta pieza IPT. No se extrajeron dimensiones ni se generó geometría. "
                          "Motivo: %s" % str(cad_result["error"])[:400])
            else:
                medidas = cad_result["bbox_mm"]
                cuerpo = (
                    "Pieza Autodesk Inventor (.ipt) importada localmente con FreeCAD e InventorLoader. "
                    "Envolvente medida: %.2f × %.2f × %.2f mm (X × Y × Z); %s objeto(s) con forma, "
                    "%s sólido(s), %s cara(s); topología %s."
                    % (medidas["x"], medidas["y"], medidas["z"],
                       cad_result.get("objects_with_shape", 0), cad_result.get("solids", 0),
                       cad_result.get("faces", 0), "válida" if cad_result.get("all_shapes_valid") else "con defectos")
                )
                superficies = cad_result.get("surface_types")
                if isinstance(superficies, dict) and superficies:
                    cuerpo += "\nTipos de superficie y cantidad: " + ", ".join(
                        "%s: %s" % (str(tipo)[:40], int(cantidad))
                        for tipo, cantidad in sorted(superficies.items())[:12]
                        if isinstance(cantidad, int) and not isinstance(cantidad, bool) and cantidad >= 0
                    )
                circulares = cad_result.get("circular_edges_total")
                if isinstance(circulares, int) and not isinstance(circulares, bool) and circulares > 0:
                    cuerpo += "\nAristas circulares medidas: %d; se incluyen hasta 40 centros y radios (mm): %s" % (
                        circulares, json.dumps(cad_result.get("circular_edges", [])[:40], ensure_ascii=False))
                if cad_result.get("warning"):
                    cuerpo += "\nAviso del proceso: " + str(cad_result["warning"])[:300]
                cuerpo += "\nArchivo FreeCAD editable: %s\nIntercambio STEP: %s" % (
                    cad_result["fcstd"], cad_result["step"])
                cuerpo += (
                    "\nLímite de esta lectura: la envolvente no identifica automáticamente puertos, tolerancias ni "
                    "interferencias con el equipo; no afirmes que la carcasa cabe o que sus conectores coinciden "
                    "sin comprobar esas geometrías."
                )
        elif tipo == "comprimido":
            cuerpo = _comprimido(ruta)
        elif tipo == "aplicacion":
            try:
                from . import reversa_studio
                res_rev = reversa_studio.analizar_app(str(ruta), profundidad="completo", sintetizar_ia=False)
                cuerpo = (
                    f"{res_rev['resumen']}\n\n"
                    f"--- Especificación preliminar (estilo GitReverse) ---\n{res_rev['prompt_maestro'][:14000]}\n\n"
                    f"Para reconstruirla desde cero en una carpeta limpia usa `reconstruir_app(analisis_id=\"{res_rev['id']}\")`."
                )
            except Exception as exc_rev:  # noqa: BLE001
                datos = ruta.read_bytes()[:64]
                cuerpo = ("Paquete/binario de aplicación %s (%s). Firma inicial: %s. "
                          "Usa `descompilar_app(origen=\"%s\")` para analizarlo." % (ruta.suffix, str(exc_rev)[:140], datos[:16].hex(" "), ruta))
        else:
            datos = ruta.read_bytes()[:64]
            cuerpo = ("Archivo binario %s. Su contenido no es texto ni un formato que Matick sepa abrir; firma inicial: %s. "
                      "Puedo usar la ruta con las herramientas si hace falta." % (ruta.suffix or "sin extensión", datos[:16].hex(" ")))
    except Exception as exc:  # noqa: BLE001 - se dice la verdad: no se pudo leer
        cuerpo = "No pude leer este archivo: %s" % str(exc)[:200]
    cuerpo = cuerpo.strip() or "(El archivo no tiene texto legible.)"
    if len(cuerpo) > TEXTO_POR_ARCHIVO:
        cuerpo = cuerpo[:TEXTO_POR_ARCHIVO] + "\n… (recortado: el archivo sigue completo en la ruta indicada)"
    return {"texto": cab + "\n" + cuerpo, "imagenes": imagenes, "tipo": tipo}


def _hms(s: float) -> str:
    s = int(s or 0)
    return "%d:%02d" % (s // 60, s % 60) if s < 3600 else "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)


def aplicar(root: Path, ids: list[str], messages: list[dict[str, Any]], con_vision: bool, visual: Any = None,
            max_total: int = TEXTO_TOTAL) -> list[dict[str, Any]]:
    """Agrega al último mensaje del usuario el contenido de los adjuntos. Devuelve sus datos."""
    infos = [i for i in (obtener(root, x) for x in ids[:MAX_POR_MENSAJE]) if i]
    if not infos:
        return []
    cad_infos = [info for info in infos if info.get("tipo") == "cad_inventor"]
    cad_results: dict[str, dict[str, Any]] = {}
    if cad_infos:
        try:
            from . import freecad_matick
            resultados = freecad_matick.inspeccionar_ipt(root, cad_infos)
            for index, resultado in enumerate(resultados):
                if index < len(cad_infos):
                    ident = str(resultado.get("attachment_id") or cad_infos[index].get("id") or "")
                    cad_results[ident] = resultado
        except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
            for info in cad_infos:
                cad_results[str(info.get("id") or "")] = {"error": str(exc)[:400]}
    ultimo = messages[-1]
    texto = ultimo["content"] if isinstance(ultimo["content"], str) else " ".join(
        p.get("text", "") for p in ultimo["content"] if isinstance(p, dict) and p.get("type") == "text")
    previas = [p for p in ultimo["content"] if isinstance(p, dict) and p.get("type") == "image_url"] if isinstance(ultimo["content"], list) else []
    bloques, imagenes, total = [], [], 0
    for info in infos:
        r = interpretar(info, con_vision, visual, cad_results.get(str(info.get("id") or "")))
        t = r["texto"]
        if total + len(t) > max_total:
            t = t[:max(1500, max_total - total)] + "\n… (recortado para que quepa en el contexto del modelo; el archivo completo sigue en su ruta)"
        total += len(t)
        bloques.append(t)
        imagenes += r["imagenes"]
        info["leido"] = r["tipo"]
    imagenes = imagenes[:12]
    partes = [{"type": "text", "text": texto + "\n\n" + "\n\n".join(bloques)}]
    partes += previas + [{"type": "image_url", "image_url": {"url": u}} for u in imagenes]
    ultimo["content"] = partes if len(partes) > 1 else partes[0]["text"]
    return infos
