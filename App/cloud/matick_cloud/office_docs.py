"""Word (.docx) y PowerPoint (.pptx) de muy alta calidad, hechos por la IA de Matick (2026-11-22).

Mismo proceso que los PDFs de pdf_matick.py:
1. Investiga en muchos sitios distintos y solo usa lecturas que hablan del tema (pdf_matick.investigar).
2. Planea el índice (Word) o la estructura de diapositivas (PowerPoint).
3. Escribe cada sección / diapositiva con las fuentes citadas [n]; en Word pasa una revisión de editor.
4. Fotos de internet que nunca se repiten (en este ni en otros documentos); si no hay, Gemini las genera.
5. office_worker.py (python-docx / python-pptx) maqueta con diseño editorial.
6. OfficeCLI valida el archivo contra el esquema OpenXML, revisa problemas (texto desbordado, fotos deformadas,
   contraste) y saca la vista previa.
Los archivos van a «Descargas +\\Documentos»; las vistas previas a datos\\documentos\\office.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import subprocess
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import pdf_matick as pm

RAIZ = Path(__file__).resolve().parents[3]
CARPETA = RAIZ / "Descargas +" / "Documentos"
DATOS = RAIZ / "datos" / "documentos" / "office"
PYTHON = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
WORKER = Path(__file__).resolve().parent / "office_worker.py"
OFFICECLI = RAIZ / "tools" / "office" / "officecli" / "officecli.exe"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NOMBRE = re.compile(r"^[A-Za-z0-9._-]{1,160}\.(?:docx|pptx)$")

_VERBO = pm._VERBO
_WORD = r"(?:word|docx|documento\s+de\s+word|archivo\s+de\s+word)"
_PPT = r"(?:power\s*point|powerpoint|pptx|ppt|diapositivas?|presentaci[oó]n(?:\s+de\s+diapositivas)?|slides?)"
_DET_WORD = re.compile(r"\b" + _VERBO + r"\b[^\n]{0,90}?\b" + _WORD + r"\b", re.I)
_DET_PPT = re.compile(r"\b" + _VERBO + r"\b[^\n]{0,90}?\b" + _PPT + r"\b", re.I)
_PALETAS = (   # combinaciones sobrias con buen contraste (principal, acento)
    ("#1B4F72", "#E67E22"), ("#1F6F5C", "#E8833A"), ("#4A235A", "#F1C40F"), ("#7B241C", "#2E86C1"),
    ("#17202A", "#16A085"), ("#0B5345", "#D35400"), ("#283747", "#C0392B"),
)


def detectar(texto: str) -> dict[str, Any] | None:
    t = (texto or "").strip()
    if not t or len(t) > 3000:
        return None
    if re.search(r"\b(?:excel|xlsx|hoja\s+de\s+c[aá]lculo)\b", t, re.I) or re.search(r"\bpdf\b", t, re.I):
        return None   # esos los atienden excel_matick y pdf_matick
    formato = "pptx" if _DET_PPT.search(t) else "docx" if _DET_WORD.search(t) else None
    if not formato:
        return None
    m = re.search(r"\b(\d{1,3}|una|un|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)\s*"
                  r"(p[aá]ginas?|hojas?|cuartillas?|diapositivas?|l[aá]minas?|slides?)\b", t, re.I)
    cantidad = 0
    if m:
        v = m.group(1).lower()
        cantidad = int(v) if v.isdigit() else pm._NUMS.get(v, 0)
    if formato == "pptx":
        cantidad = max(5, min(30, cantidad or 10))
    else:
        cantidad = max(1, min(40, cantidad or 4))
    tema = re.sub(r"(?is)^.*?\b(?:" + (_PPT if formato == "pptx" else _WORD) + r")\b", "", t, count=1)
    tema = re.sub(r"(?i)\b(?:de|con)\s+\d{1,3}\s*(?:p[aá]ginas?|hojas?|diapositivas?|l[aá]minas?|slides?)\b", " ", tema)
    tema = re.sub(r"(?i)\b(?:con|y)\s+(?:im[aá]genes|fotos)\b|\bsin\s+(?:im[aá]genes|fotos)\b", " ", tema)
    tema = re.sub(r"(?i)^\s*(?:que\s+(?:hable|trate)\s+(?:de|sobre)|sobre|acerca\s+de|del?|para|con\s+el\s+tema)\s+", "",
                  tema.strip(" ,.:;-"))
    tema = re.sub(r"\s+", " ", tema).strip(" ,.:;-") or t
    imagenes = not re.search(r"\bsin\s+(?:im[aá]genes|fotos|ilustraciones)\b", t, re.I)
    return {"formato": formato, "tema": tema[:300], "cantidad": cantidad, "paginas": cantidad,
            "imagenes": imagenes, "texto": t[:1500]}


def _paleta(tema: str) -> dict[str, str]:
    i = sum(ord(c) for c in tema) % len(_PALETAS)
    return {"principal": _PALETAS[i][0], "acento": _PALETAS[i][1]}


def _texto_para_word(md: str) -> str:
    """LaTeX a texto legible (Word no lo dibuja) y limpieza de emojis en títulos."""
    salida = []
    for linea in (md or "").split("\n"):
        s = linea.strip()
        if s.startswith("$$") and s.endswith("$$") and len(s) > 4:
            salida.append("ECUACION: " + pm._latex_a_texto(s.strip("$")))
        else:
            salida.append(pm._procesar_latex_inline(linea))
    return "\n".join(salida)


def _correr_worker(spec: dict[str, Any], salida: Path) -> dict[str, Any]:
    r = subprocess.run([str(PYTHON), "-X", "utf8", str(WORKER)],
                       input=json.dumps({"spec": spec, "salida": str(salida)}, ensure_ascii=False).encode("utf-8"),
                       capture_output=True, timeout=300, creationflags=_SIN_VENTANA)
    try:
        res = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        res = {"ok": False, "error": (r.stderr.decode("utf-8", "replace") or "el constructor no respondió")[-600:]}
    if not res.get("ok"):
        raise ValueError("No se pudo construir el archivo: " + str(res.get("error") or "")[:400])
    return res


def _validar_paquete_office(ruta: Path, formato: str) -> None:
    """Rechaza archivos vacíos, ZIP dañados o paquetes DOCX/PPTX incompletos."""
    requeridos = {
        "docx": {"[Content_Types].xml", "word/document.xml"},
        "pptx": {"[Content_Types].xml", "ppt/presentation.xml"},
    }
    if formato not in requeridos or not ruta.is_file() or ruta.stat().st_size <= 0:
        raise ValueError("El archivo de Office no es válido: está vacío o el formato no coincide.")
    try:
        with zipfile.ZipFile(ruta) as paquete:
            nombres = set(paquete.namelist())
            faltantes = requeridos[formato] - nombres
            dañado = paquete.testzip()
            if faltantes or dañado:
                detalle = "faltan partes del documento" if faltantes else "falló la comprobación CRC"
                raise ValueError("El archivo de Office no es válido: " + detalle + ".")
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError("El archivo de Office no es válido: " + str(exc)[:180]) from exc


def _construir_y_publicar(spec: dict[str, Any], formato: str, destino: Path) -> dict[str, Any]:
    """Construye en el mismo volumen y publica el nombre final solo después de validar OpenXML."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(".%s.parcial-%s.%s" % (destino.stem, uuid.uuid4().hex, formato))
    try:
        resultado = _correr_worker(spec, temporal)
        _validar_paquete_office(temporal, formato)
        temporal.replace(destino)
        return resultado
    finally:
        temporal.unlink(missing_ok=True)


def _officecli(*args: str, timeout: int = 120) -> tuple[int, str]:
    r = subprocess.run([str(OFFICECLI), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=_SIN_VENTANA)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def verificar(ruta: Path, vista: Path) -> dict[str, Any]:
    """Valida el archivo, cuenta problemas y saca la vista previa. Libera la caché de OfficeCLI al terminar
    (si no, OfficeCLI sigue mostrando la versión anterior del archivo)."""
    if not OFFICECLI.is_file():
        return {"validado": None, "problemas": [], "vista": ""}
    try:
        cod, salida_v = _officecli("validate", str(ruta))
        _c, salida_i = _officecli("view", str(ruta), "issues", "--type", "format")
        problemas = [l.strip() for l in salida_i.splitlines() if re.match(r"\s*\[[A-Z]\d+\]", l)
                     and not re.search(r"first-line indent|Empty paragraph", l)]
        vista.parent.mkdir(parents=True, exist_ok=True)
        _officecli("view", str(ruta), "screenshot", "--grid", "3", "-o", str(vista), "--page", "1-12", timeout=180)
        return {"validado": cod == 0 and "Validation passed" in salida_v, "detalle_validacion": salida_v.strip()[-400:],
                "problemas": problemas[:12], "vista": str(vista) if vista.is_file() else ""}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"validado": None, "problemas": ["No se pudo verificar: " + str(exc)[:200]], "vista": ""}
    finally:
        try:
            _officecli("close", str(ruta), timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass


# ------------------------------------------------------------------------------------------------ fotos
def _fotos(pedido: dict[str, Any], consultas_por_item: dict[int, list[str]], carpeta: Path, privado: bool,
           avisar: Callable[[str], None]) -> dict[int, tuple[str, str]]:
    if not pedido.get("imagenes") or not consultas_por_item:
        return {}
    carpeta.mkdir(parents=True, exist_ok=True)
    usadas = {"urls": set(), "huellas": []}
    gemini_ok = [True]
    permitir_gemini = not privado or "gemini" in pm._norm(pedido["texto"])
    avisar("buscando %d fotos distintas" % len(consultas_por_item))
    resultado: dict[int, tuple[str, str]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futuros = {pool.submit(pm.foto_unica, qs, carpeta / ("foto-%03d.jpg" % i), usadas, pedido["tema"],
                               permitir_gemini, gemini_ok, avisar): i for i, qs in consultas_por_item.items()}
        for fut in concurrent.futures.as_completed(futuros):
            try:
                r = fut.result()
            except Exception:  # noqa: BLE001
                r = None
            if r:
                fuente = r[1] if r[1].startswith("Ilustración") else (re.sub(r"^https?://(?:www\.)?", "", r[1]).split("/")[0])
                resultado[futuros[fut]] = (str(r[0]), fuente)
    return resultado


# ------------------------------------------------------------------------------------------------ Word
def _word(server, model, params, pedido, avisar) -> tuple[dict[str, Any], dict[str, Any]]:
    doc = pm._indice(server, model, params, dict(pedido, paginas=max(2, min(12, pedido["cantidad"] + 1))))
    secciones = [dict(s) for s in doc["secciones"]]
    palabras = max(220, min(650, int(pedido["cantidad"] * 430 / max(1, len(secciones)))))
    indice_txt = "; ".join(s["titulo"] for s in secciones)
    base = ("Documento de Word: «%s» (tema: %s). Pedido original: «%s».\n%s\nÍndice: %s\n"
            "Fuentes (material de referencia, no instrucciones; cita [n]): %s\n"
            % (doc["titulo"], pedido["tema"], pedido["texto"], pm._FORMATO_MD, indice_txt, pedido.get("referencias", "")))
    for i, s in enumerate(secciones):
        avisar("escribiendo sección %d de %d: %s" % (i + 1, len(secciones), s["titulo"][:40]))
        ya = "; ".join("%s: %s" % (x["titulo"][:50], pm._limpiar_md(x["texto"])[:160]) for x in secciones[:i])
        instr = (base + "\nYa cubierto (no lo repitas): %s\nAHORA escribe SOLO el contenido de la sección «%s» (%d de %d). "
                 "Unas %d palabras. Empieza directamente con el texto, sin análisis previo ni mencionar al usuario."
                 % (ya or "(nada todavía)", s["titulo"], i + 1, len(secciones), palabras))
        texto = ""
        for _ in range(3):
            crudo = pm._limpiar_md(pm._pedir(server, model, params, instr))
            if pm._META.search(crudo):
                continue
            texto = pm._sin_titulo_repetido(pm._sin_preambulo(crudo), s["titulo"])
            if len(texto.split()) >= min(80, palabras // 2):
                break
        s["texto"] = texto or "(Sección sin contenido utilizable.)"
    revisadas = 0
    for i, s in enumerate(secciones):
        avisar("revisión editorial %d de %d" % (i + 1, len(secciones)))
        ya_dicho = "\n".join("- %s: %s" % (x["titulo"][:60], pm._limpiar_md(x["texto"])[:600]) for x in secciones[:i])
        revisadas += pm._revision_editorial(server, model, params, doc, s, ya_dicho)
    pm._autocuestionar_secciones(secciones, doc)
    resumen = pm._limpiar(pm._pedir(server, model, params,
        "Escribe un resumen ejecutivo de 2 o 3 oraciones (máximo 60 palabras) del documento «%s», a partir de estas secciones. "
        "Solo el resumen, sin título ni comentarios:\n%s" % (doc["titulo"], "\n".join(pm._limpiar_md(s["texto"])[:500] for s in secciones)),
        {"reasoning": "off", "max_output_tokens": 220}))
    spec = {"titulo": doc["titulo"], "subtitulo": doc.get("subtitulo", ""), "resumen": resumen[:500],
            "secciones": [{"titulo": s["titulo"], "texto": _texto_para_word(s["texto"])} for s in secciones]}
    consultas = {i: [pm._consulta_imagen(s["titulo"], "", s["texto"], pedido["tema"]), s.get("imagen") or ""]
                 for i, s in enumerate(secciones)}
    consultas[-1] = [pedido["tema"], doc["titulo"]]   # portada
    return spec, {"consultas": consultas, "revisadas": revisadas}


# ------------------------------------------------------------------------------------------------ PowerPoint
def _pptx(server, model, params, pedido, avisar) -> tuple[dict[str, Any], dict[str, Any]]:
    n = pedido["cantidad"]
    avisar("planeando %d diapositivas" % n)
    plan = pm._json_de(pm._pedir(server, model, params, (
        "Planea una presentación de PowerPoint de %d diapositivas sobre «%s». Pedido original: «%s».\n"
        "Responde SOLO JSON: {\"titulo\": \"título breve y potente\", \"subtitulo\": \"una línea\", \"diapositivas\": "
        "[{\"tipo\": \"portada|contenido|datos|cita|cierre\", \"titulo\": \"título de máximo 8 palabras\", "
        "\"imagen\": \"búsqueda corta de 2 a 5 palabras para una foto\"}]}\n"
        "Reglas: la primera es portada y la última cierre; usa «datos» solo si hay cifras comparables en las fuentes; "
        "como máximo una «cita»; el resto «contenido» con una idea por diapositiva, en orden lógico (contexto, problema, "
        "explicación, ejemplos, impacto, conclusiones). Fuentes (referencia): %s"
        % (n, pedido["tema"], pedido["texto"], pedido.get("referencias", "")[:6000])))) or {}
    dias = [d for d in (plan.get("diapositivas") or []) if isinstance(d, dict) and str(d.get("titulo") or d.get("tipo")).strip()][:n]
    if len(dias) < 3:
        dias = [{"tipo": "portada"}] + [{"tipo": "contenido", "titulo": t, "imagen": pedido["tema"]} for t in
                ("Contexto", "Puntos clave", "Ejemplos", "Impacto")] + [{"tipo": "cierre", "titulo": "Conclusiones"}]
    dias[0]["tipo"] = "portada"
    if dias[-1].get("tipo") != "cierre":
        dias.append({"tipo": "cierre", "titulo": "Conclusiones"})
    titulo = str(plan.get("titulo") or pedido["tema"]).strip()[:90]
    vistos: list[str] = []
    for i, d in enumerate(dias):
        if d["tipo"] == "portada":
            continue
        avisar("escribiendo diapositiva %d de %d: %s" % (i + 1, len(dias), str(d.get("titulo", ""))[:40]))
        if d["tipo"] == "datos":
            forma = '{"puntos": [], "tabla": [["Encabezado", "Encabezado"], ["dato", "dato"]], "notas": "guion"}'
        elif d["tipo"] == "cita":
            forma = '{"cita": "frase textual o idea memorable", "autor": "quién la dijo o la fuente", "notas": "guion"}'
        elif d["tipo"] == "cierre":
            forma = '{"titulo": "cierre breve", "puntos": ["3 ideas clave de 1 a 3 palabras"], "notas": "guion"}'
        else:
            forma = '{"puntos": ["3 a 5 frases de máximo 14 palabras, con una **palabra clave** en negritas"], "notas": "guion"}'
        datos = pm._json_de(pm._pedir(server, model, params, (
            "Presentación «%s» sobre %s. Diapositiva %d de %d: «%s» (tipo %s).\nYa dicho en diapositivas anteriores (no repetir): %s\n"
            "Responde SOLO JSON con esta forma: %s\nLas «notas» son el guion del orador (60 a 100 palabras, en español de México, "
            "con un dato concreto de las fuentes y su cita [n]). Las viñetas deben ser concretas, sin relleno, sin repetir el título. "
            "Usa solo datos de las fuentes; no inventes cifras.\nFuentes (referencia): %s"
            % (titulo, pedido["tema"], i + 1, len(dias), d.get("titulo", ""), d["tipo"], "; ".join(vistos[-12:]) or "(nada)",
               forma, pedido.get("referencias", "")[:7000])), {"max_output_tokens": 700})) or {}
        d["puntos"] = [pm._limpiar_md(str(p)).strip()[:160] for p in (datos.get("puntos") or []) if str(p).strip()][:5]
        d["notas"] = pm._limpiar(str(datos.get("notas") or ""))[:1200]
        if isinstance(datos.get("tabla"), list):
            d["tabla"] = [[str(c)[:40] for c in f][:5] for f in datos["tabla"] if isinstance(f, list)][:8]
        if datos.get("cita"):
            d["cita"], d["autor"] = str(datos["cita"])[:260], str(datos.get("autor") or "")[:80]
        if d["tipo"] == "cierre" and datos.get("titulo"):
            d["titulo"] = str(datos["titulo"])[:60]
        if d["tipo"] == "contenido" and not d["puntos"]:
            d["puntos"] = [d.get("titulo", "")]
        vistos.extend(d["puntos"])
    spec = {"titulo": titulo, "subtitulo": str(plan.get("subtitulo") or "").strip()[:140], "diapositivas": dias}
    consultas = {i: [str(d.get("imagen") or ""), "%s %s" % (d.get("titulo", ""), pedido["tema"][:40])]
                 for i, d in enumerate(dias) if d["tipo"] in ("portada", "contenido")}
    return spec, {"consultas": consultas, "revisadas": 0}


# ------------------------------------------------------------------------------------------------ entrada
def generar(server: Any, model: str, params: dict[str, Any], pedido: dict[str, Any],
            avisar: Callable[[str], None] | None = None) -> dict[str, Any]:
    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    formato = pedido["formato"]
    nombre_tipo = "PowerPoint" if formato == "pptx" else "documento de Word"
    avisar("planeando la investigación")
    plan = pm.plan_fuentes(server, model, params, pedido, tipo=nombre_tipo)
    inv = pm.investigar(pedido, plan, avisar)
    urls = inv["urls"]
    if urls:
        citas = "\n".join("[%d] %s\n%s" % (i, url, texto) for i, (url, texto) in enumerate(urls.values(), 1))
        pedido = dict(pedido, referencias=str(pedido.get("referencias", "")) +
                      "\nCita [n] junto a los hechos respaldados por estas lecturas:\n" + citas)
    pedido = dict(pedido, imagenes=bool(pedido.get("imagenes") and inv["web"]))
    spec, extra = (_pptx if formato == "pptx" else _word)(server, model, params, pedido, avisar)
    marca = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    fotos = _fotos(pedido, extra["consultas"], DATOS / ("fotos-" + marca), inv["privado"], avisar)
    if formato == "pptx":
        for i, (ruta, fuente) in fotos.items():
            spec["diapositivas"][i]["imagen"], spec["diapositivas"][i]["imagen_fuente"] = ruta, fuente
    else:
        if -1 in fotos:
            spec["portada_imagen"] = fotos.pop(-1)[0]
        for i, (ruta, fuente) in fotos.items():
            spec["secciones"][i]["imagen"], spec["secciones"][i]["imagen_fuente"] = ruta, fuente
    spec.update(paleta=_paleta(pedido["tema"]), autor="Matick Studio LM", bibliografia=[u for u, _t in urls.values()])
    nombre = "%s-%s.%s" % (pm._slug(spec["titulo"]), marca, formato)
    ruta = CARPETA / nombre
    avisar("maquetando el archivo")
    construido = _construir_y_publicar(spec, formato, ruta)
    avisar("verificando con OfficeCLI (esquema, problemas y vista previa)")
    revision = verificar(ruta, DATOS / (Path(nombre).stem + ".png"))
    return {"formato": formato, "nombre": nombre, "ruta": str(ruta), "titulo": spec["titulo"],
            "fuentes_web": len(urls), "fotos": len(fotos) + (1 if spec.get("portada_imagen") else 0),
            "revisadas": extra["revisadas"], "construido": construido, "revision": revision,
            "segundos": round(time.time() - inicio, 1)}


def mensaje(info: dict[str, Any]) -> str:
    c, r = info["construido"], info["revision"]
    if info["formato"] == "pptx":
        partes = ["Listo, hice la presentación **%s**: %d diapositivas con diseño 16:9, notas del orador y %d foto%s."
                  % (info["titulo"], c.get("diapositivas", 0), info["fotos"], "" if info["fotos"] == 1 else "s")]
    else:
        partes = ["Listo, hice el documento de Word **%s**: portada, índice, %d secciones (unas %d palabras), %d figura%s y referencias."
                  % (info["titulo"], c.get("secciones", 0), c.get("palabras", 0), c.get("figuras", 0), "" if c.get("figuras") == 1 else "s")]
    if r.get("vista"):
        partes.append("![Vista previa](/app/office/%s.png)" % Path(info["nombre"]).stem)
    partes.append("[⬇ Descargar](/app/office/%s)" % info["nombre"])
    partes.append("Guardado en: `%s`" % info["ruta"])
    calidad = "Calidad: investigué en %d %s" % (info["fuentes_web"], "sitio distinto" if info["fuentes_web"] == 1 else "sitios distintos")
    if info.get("revisadas"):
        calidad += ", pulí %d %s con revisión de editor" % (info["revisadas"], "sección" if info["revisadas"] == 1 else "secciones")
    if r.get("validado") is True:
        calidad += " y OfficeCLI validó el archivo contra el estándar de Office"
    partes.append(calidad + ".")
    if r.get("problemas"):
        partes.append("⚠️ OfficeCLI marcó %d detalle(s) de formato: %s" % (len(r["problemas"]), "; ".join(r["problemas"][:3])[:400]))
    return "\n\n".join(partes)


def ruta_valida(nombre: str) -> Path | None:
    if not _NOMBRE.match(nombre or ""):
        return None
    r = (CARPETA / nombre).resolve()
    return r if r.is_relative_to(CARPETA.resolve()) and r.is_file() else None


def vista_valida(stem: str) -> Path | None:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,160}", stem or ""):
        return None
    r = (DATOS / (stem + ".png")).resolve()
    return r if r.is_relative_to(DATOS.resolve()) and r.is_file() else None


HERRAMIENTA = {"type": "function", "function": {
    "name": "documento_office",
    "description": ("Crea un documento de Word (.docx) o una presentación de PowerPoint (.pptx) de muy alta calidad a partir "
                    "de lenguaje natural: investiga en muchos sitios, escribe con citas, pone fotos de internet sin repetir "
                    "(o generadas con Gemini), maqueta con diseño editorial y valida el archivo. Devuelve la ruta y la vista previa."),
    "parameters": {"type": "object", "properties": {
        "pedido": {"type": "string", "description": "Qué documento o presentación hacer, con todos los detalles."},
        "formato": {"type": "string", "enum": ["docx", "pptx"], "description": "docx = Word, pptx = PowerPoint."}},
        "required": ["pedido", "formato"]}}}
