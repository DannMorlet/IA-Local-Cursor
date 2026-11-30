"""Hojas de cálculo de Matick: Excel (.xlsx) 100 % compatible con Excel y Google Sheets, desde lenguaje natural.

1. El modelo convierte el pedido en una especificación JSON (hojas, columnas, filas, fórmulas, formatos, gráficas…).
2. excel_worker.py (openpyxl + pycel) arma el .xlsx, CALCULA todas las fórmulas y dibuja la vista previa PNG.
3. Si alguna fórmula da error, el modelo la corrige automáticamente (hasta 2 vueltas).
4. Correcciones: «no me gusta…» (texto o captura) -> nueva versión a partir de la especificación anterior.
Los .xlsx se guardan en «Descargas +\\Documentos»; las vistas previas y especificaciones en datos\\documentos\\excel.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parents[3]
CARPETA = RAIZ / "Descargas +" / "Documentos"
DATOS = RAIZ / "datos" / "documentos" / "excel"
PYTHON = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
WORKER = Path(__file__).resolve().parent / "excel_worker.py"
_NOMBRE = re.compile(r"^[A-Za-z0-9._-]{1,140}\.xlsx$")

_VERBO = r"(?:haz|hazme|has|crea|cr[eé]ame|genera|gen[eé]rame|elabora|arma|[aá]rmame|prepara|prep[aá]rame|quiero|necesito|dame|ocupo|dise[nñ]a|construye|programa)"
_OBJETO = r"(?:excel|exel|hojas?\s+de\s+c[aá]lculos?|xlsx|spreadsheet|google\s+sheets?|planilla|libro\s+de\s+excel|tabla\s+de\s+excel)"
_DETECTA = re.compile(r"\b" + _VERBO + r"\b[^\n]{0,100}?\b" + _OBJETO + r"\b|\b" + _OBJETO + r"\b[^\n]{0,30}\b(?:de|para|con|que)\b", re.I)
_CORRIGE = re.compile(r"\b(no me gusta|c[aá]mbia|cambiale|corrige|corr[ií]gelo|arregla|mejora|ajusta|modifica|agrega|agr[eé]gale|a[nñ]ade|quita|qu[ií]tale|"
                      r"pon(?:le)?|cambia|haz que|mal|feo|est[aá] mal|no sirve|no funciona|otra columna|m[aá]s grande|m[aá]s chico|color)\b", re.I)


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def detectar(texto: str) -> bool:
    t = (texto or "").strip()
    return bool(t) and len(t) < 6000 and bool(_DETECTA.search(t))


# ----------------------------------------------------------------- último Excel de cada conversación
def _estado_ruta() -> Path:
    return DATOS / "ultimos.json"


def _leer_estado() -> dict[str, Any]:
    try:
        return json.loads(_estado_ruta().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ultimo(conversacion: str | None) -> dict[str, Any] | None:
    est = _leer_estado()
    r = est.get(str(conversacion or "_")) or (est.get("_") if not conversacion else None)
    if r and (CARPETA / r["nombre"]).is_file() and (DATOS / (Path(r["nombre"]).stem + ".json")).is_file():
        return r
    return None


def _recordar(conversacion: str | None, info: dict[str, Any]) -> None:
    DATOS.mkdir(parents=True, exist_ok=True)
    est = _leer_estado()
    dato = {"nombre": info["nombre"], "titulo": info["titulo"], "t": time.time()}
    est[str(conversacion or "_")] = dato
    est["_"] = dato
    if len(est) > 400:
        for k in sorted(est, key=lambda k: est[k].get("t", 0))[:100]:
            est.pop(k, None)
    _estado_ruta().write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")


def es_correccion(texto: str, conversacion: str | None, con_imagen: bool) -> dict[str, Any] | None:
    """¿El mensaje pide cambiar el último Excel de esta conversación?"""
    previo = ultimo(conversacion)
    if not previo or time.time() - previo.get("t", 0) > 6 * 3600:
        return None
    t = texto or ""
    if detectar(t) and not re.search(r"\b(ese|este|el|la)\s+(excel|hoja|archivo|tabla)\b", t, re.I):
        return None  # pide uno nuevo
    sobre_excel = re.search(r"\b(excel|hoja|tabla|columnas?|filas?|celdas?|f[oó]rmulas?|gr[aá]ficas?|encabezados?|formato|totales?|"
                            r"colou?res?|ancho|t[ií]tulo|datos|resumen|pesta[nñ]a)\b", t, re.I)
    if _CORRIGE.search(t) and (sobre_excel or con_imagen):
        return previo
    return None


# ----------------------------------------------------------------- especificación con el modelo
_SISTEMA = """Eres el experto en hojas de cálculo de Matick Studio LM. Conviertes lo que pide la persona (en español) en una
ESPECIFICACIÓN JSON de un libro de Excel profesional, funcional y bonito. Responde SOLO con el JSON, sin texto alrededor.

Esquema:
{"titulo": "Nombre del libro", "color": "azul|verde|naranja|gris|morado|amarillo|rojo",
 "nombres": [{"nombre": "IVA", "valor": "0.16"}],
 "hojas": [{
   "nombre": "Ventas", "titulo": "Título grande arriba (opcional)", "subtitulo": "opcional", "color": "verde",
   "columnas": [{"nombre": "Producto", "ancho": 22, "formato": "texto|entero|decimal|moneda|porcentaje|fecha|hora|general"}],
   "filas": [["Tacos", 25, 18.5, "=B{r}*C{r}"]],
   "totales": ["Total", "=SUM(B{ini}:B{fin})", "", "=SUM(D{ini}:D{fin})"],
   "celdas_extra": [{"celda": "G4", "etiqueta": "Promedio", "valor": "=AVERAGE(D{ini}:D{fin})", "formato": "moneda", "negrita": true, "color": "amarillo"}],
   "formato_condicional": [{"rango": "D{ini}:D{fin}", "tipo": "mayor_que|menor_que|igual_a|entre|escala_color|barra_datos", "valor": 1000, "valor2": 0, "color": "verde|rojo|amarillo"}],
   "validaciones": [{"rango": "E{ini}:E{fin}", "lista": ["Pendiente", "Pagado"]}, {"rango": "B{ini}:B{fin}", "minimo": 0, "maximo": 1000}],
   "graficas": [{"tipo": "barras|lineas|pastel", "titulo": "Ventas por producto", "categorias": "A", "valores": ["D"], "celda": "G8"}],
   "tabla_estilo": "azul (opcional: convierte los datos en Tabla de Excel con filtros y bandas)",
   "congelar": "A2"
 }]}

REGLAS para que funcione igual en Excel y Google Sheets:
- Fórmulas con nombres de función en INGLÉS y separador coma: SUM, AVERAGE, MIN, MAX, COUNT, COUNTA, COUNTIF, COUNTIFS, SUMIF,
  SUMIFS, AVERAGEIF, IF, IFS, AND, OR, NOT, IFERROR, ROUND, ROUNDUP, ROUNDDOWN, ABS, VLOOKUP, HLOOKUP, INDEX, MATCH, XLOOKUP,
  TODAY, NOW, DATE, YEAR, MONTH, DAY, EDATE, EOMONTH, NETWORKDAYS, DATEDIF, TEXT, CONCATENATE, LEFT, RIGHT, MID, LEN, UPPER, PROPER,
  TRIM, PMT, FV, PV, RATE, NPV, IRR, RANK, LARGE, SMALL, MEDIAN, STDEV, SUMPRODUCT.
- {r} = número de la fila actual; {ini} y {fin} = primera y última fila de datos; {col} = letra de la columna actual.
  Usa {r}/{ini}/{fin} en vez de números fijos. Entre hojas: 'Nombre de hoja'!B{ini}:B{fin} (ahí {ini} y {fin} son las filas de datos de ESA otra hoja, Matick las calcula solo).
- Los datos empiezan debajo del encabezado; si la hoja tiene "titulo", el encabezado baja de fila (por eso usa siempre {r}, {ini}, {fin}).
- Calcula con FÓRMULAS todo lo que se pueda calcular (totales, subtotales, porcentajes, saldos, estados con IF, búsquedas), no con números escritos a mano.
- Fechas como "AAAA-MM-DD". Montos como números (sin $). Porcentajes como 0.16.
- Llena datos de ejemplo realistas (en español de México) si la persona no dio datos: entre 8 y 25 filas.
- Usa varias hojas cuando ayude (p. ej. Datos, Resumen, Catálogo) y una gráfica cuando haya algo que comparar.
- Nunca macros VBA (Google Sheets no las ejecuta): toda la lógica va en fórmulas, validaciones y formato condicional."""


def _pedir_spec(server: Any, model: str, params: dict[str, Any], contenido: Any) -> dict[str, Any]:
    p = dict(params or {})
    p["max_output_tokens"] = 9000
    p["temperature"] = 0.3
    if p.get("reasoning") not in ("off",):
        p["reasoning"] = "low"
    mensajes = [{"role": "user", "content": contenido}]
    for intento in range(2):
        r = server.local.chat(model, mensajes, p, system_prompt=_SISTEMA, system_context="")
        texto = str(r.get("content") or "")
        spec = _json_de(texto)
        if spec and isinstance(spec.get("hojas"), list) and spec["hojas"]:
            return spec
        # Segunda vuelta: se le pide SOLO el JSON (sin explicación ni razonamiento).
        p["reasoning"] = "off"
        mensajes = [{"role": "user", "content": contenido}, {"role": "assistant", "content": texto[:6000] or "(vacío)"},
                    {"role": "user", "content": "Eso no es un JSON válido con la clave \"hojas\". Devuelve SOLO el JSON completo y válido, "
                                                "empezando con { y terminando con }, sin texto ni comentarios."}]
    raise ValueError("El modelo no devolvió una especificación de hoja de cálculo válida (ni al segundo intento).")


def _cargar(texto: str) -> Any:
    for t in (texto, re.sub(r",\s*([}\]])", r"\1", texto),
              re.sub(r",\s*([}\]])", r"\1", re.sub(r'(?m)(^|[^:"\\])//[^\n"]*$', r"\1", texto))):
        try:
            return json.loads(t)
        except ValueError:
            continue
    return None


def _escanear(texto: str, ini: int) -> tuple[int | None, str]:
    """Busca el cierre del objeto que abre en ini; si está truncado, devuelve una versión reparada."""
    pila, en_cadena, escapado, seguro = [], False, False, None
    for i in range(ini, len(texto)):
        ch = texto[i]
        if en_cadena:
            if escapado:
                escapado = False
            elif ch == "\\":
                escapado = True
            elif ch == '"':
                en_cadena = False
            continue
        if ch == '"':
            en_cadena = True
        elif ch in "{[":
            pila.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not pila:
                return None, ""
            pila.pop()
            if not pila:
                return i, ""
            seguro = (i + 1, list(pila))
        elif ch == ",":
            seguro = (i, list(pila))
    if seguro:  # truncado (se acabaron los tokens): se cierra en el último punto completo
        corte, abiertos = seguro
        return None, texto[ini:corte] + "".join(reversed(abiertos))
    return None, ""


def _json_de(texto: str) -> dict[str, Any] | None:
    texto = re.sub(r"```(?:json)?", "", texto or "")
    for m in list(re.finditer(r"\{", texto))[:300]:
        fin, reparado = _escanear(texto, m.start())
        v = _cargar(texto[m.start():fin + 1]) if fin is not None else (_cargar(reparado) if reparado else None)
        if isinstance(v, dict) and isinstance(v.get("hojas"), list):
            return v
    return None


def _correr_worker(spec: dict[str, Any], salida: Path, vista: Path) -> dict[str, Any]:
    if not PYTHON.is_file():
        raise RuntimeError("Falta el entorno de Python de Matick (runtime\\aprendizaje-local).")
    proc = subprocess.run([str(PYTHON), "-X", "utf8", str(WORKER)], input=json.dumps({"spec": spec, "salida": str(salida), "vista": str(vista)}),
                          capture_output=True, text=True, encoding="utf-8", timeout=180,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    linea = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        r = json.loads(linea[0])
    except ValueError:
        raise RuntimeError("El constructor de Excel falló: " + (proc.stderr or proc.stdout or "")[-400:]) from None
    if not r.get("ok"):
        raise RuntimeError("El constructor de Excel falló: " + str(r.get("error"))[:400])
    return r


def _slug(texto: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", _norm(texto)).strip("-")
    return (s or "hoja-de-calculo")[:60]


def _construir(server: Any, model: str, params: dict[str, Any], spec: dict[str, Any], base: str,
               avisar: Callable[[str], None]) -> tuple[dict[str, Any], dict[str, Any], Path, Path]:
    CARPETA.mkdir(parents=True, exist_ok=True)
    DATOS.mkdir(parents=True, exist_ok=True)
    for vuelta in range(3):
        salida = CARPETA / (base + ".xlsx")
        vista = DATOS / (base + ".png")
        avisar("armando el Excel y calculando sus fórmulas" if vuelta == 0 else "corrigiendo fórmulas (vuelta %d)" % vuelta)
        r = _correr_worker(spec, salida, vista)
        errores = [e for e in r.get("errores") or [] if not e.startswith("vista previa")]
        if not errores or vuelta == 2:
            r["errores"] = errores
            return spec, r, salida, vista
        avisar("%d fórmula(s) con error; las corrijo" % len(errores))
        try:
            spec = _pedir_spec(server, model, params, (
                "Esta especificación de Excel tiene fórmulas con error al calcularse:\n" + "\n".join(errores[:15]) +
                "\n\nCorrígelas (misma estructura, mismos datos) y devuelve la especificación COMPLETA en JSON:\n" +
                json.dumps(spec, ensure_ascii=False)[:24000]))
        except ValueError:
            r["errores"] = errores
            return spec, r, salida, vista
    raise RuntimeError("No se pudo construir el Excel")


def generar(server: Any, model: str, params: dict[str, Any], contenido: Any, conversacion: str | None,
            avisar: Callable[[str], None] | None = None) -> dict[str, Any]:
    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    avisar("diseñando la hoja de cálculo")
    spec = _pedir_spec(server, model, params, contenido)
    base = "%s-%s" % (_slug(spec.get("titulo") or "hoja de calculo"), time.strftime("%Y%m%d-%H%M%S"))
    spec, r, salida, vista = _construir(server, model, params, spec, base, avisar)
    (DATOS / (base + ".json")).write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    info = {"nombre": salida.name, "ruta": str(salida), "titulo": spec.get("titulo") or base, "hojas": r["hojas"], "formulas": r["formulas"],
            "errores": r["errores"], "vista": vista.name if vista.is_file() else None, "segundos": round(time.time() - inicio, 1), "version": 1}
    _recordar(conversacion, info)
    return info


_REGLAS_CAMBIO = ("\n\nAplica SOLO lo que se pide y conserva todo lo demás. Si agregas, quitas o mueves columnas, actualízalo en "
                  "TODAS las filas, en \"totales\" (cada total debajo de SU columna), en las letras de las fórmulas, en "
                  "\"celdas_extra\", \"formato_condicional\", \"validaciones\" y \"graficas\". Para contar celdas con texto usa COUNTA. "
                  "Devuelve la especificación COMPLETA corregida en JSON.")


def corregir(server: Any, model: str, params: dict[str, Any], contenido: Any, previo: dict[str, Any], conversacion: str | None,
             avisar: Callable[[str], None] | None = None) -> dict[str, Any]:
    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    stem = Path(previo["nombre"]).stem
    spec_prev = json.loads((DATOS / (stem + ".json")).read_text(encoding="utf-8"))
    avisar("aplicando tus cambios al Excel")
    peticion = ("Esta es la especificación ACTUAL del Excel:\n" + json.dumps(spec_prev, ensure_ascii=False)[:24000] +
                "\n\nLa persona pide estos cambios (si adjuntó una captura, mírala: muestra lo que no le gusta):\n")
    if isinstance(contenido, list):
        partes = [dict(p) for p in contenido]
        for p in partes:
            if p.get("type") == "text":
                p["text"] = peticion + p["text"] + _REGLAS_CAMBIO
                break
        nuevo = partes
    else:
        nuevo = peticion + str(contenido) + _REGLAS_CAMBIO
    spec = _pedir_spec(server, model, params, nuevo)
    m = re.match(r"(.*?)(?:-v(\d+))?$", stem)
    version = int(m.group(2) or 1) + 1
    base = "%s-v%d" % (m.group(1), version)
    spec, r, salida, vista = _construir(server, model, params, spec, base, avisar)
    (DATOS / (base + ".json")).write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    info = {"nombre": salida.name, "ruta": str(salida), "titulo": spec.get("titulo") or base, "hojas": r["hojas"], "formulas": r["formulas"],
            "errores": r["errores"], "vista": vista.name if vista.is_file() else None, "segundos": round(time.time() - inicio, 1),
            "version": version, "anterior": previo["nombre"]}
    _recordar(conversacion, info)
    return info


def mensaje(info: dict[str, Any], abierto: bool) -> str:
    hojas = ", ".join("%s (%d filas)" % (h["nombre"], max(0, h["fin"] - h["ini"] + 1)) for h in info["hojas"])
    stem = Path(info["nombre"]).stem
    partes = ["Listo, %s **%s** — %s; %d fórmula%s calculadas y verificadas." % (
        "corregí tu Excel (versión %d):" % info["version"] if info.get("version", 1) > 1 else "hice la hoja de cálculo",
        info["titulo"], hojas, info["formulas"], "" if info["formulas"] == 1 else "s")]
    if info.get("vista"):
        partes.append("![Vista previa de %s](/app/excel/%s.png)" % (info["titulo"].replace("]", ""), stem))
    partes.append("[📗 Abrir en Excel](/app/excel/abrir/%s) · [👁 Ver la hoja](/app/excel/ver/%s) · [⬇ Descargar](/app/excel/%s)"
                  % (info["nombre"], info["nombre"], info["nombre"]))
    partes.append("Guardado en: `%s`" % info["ruta"])
    if info.get("errores"):
        partes.append("⚠️ %d fórmula(s) siguen marcando error al calcularse: %s" % (len(info["errores"]), "; ".join(info["errores"][:3])))
    partes.append("Si algo no te gusta, dímelo (o mándame una captura) y lo corrijo.")
    return "\n\n".join(partes)


def pagina(nombre: str) -> str:
    import html
    stem = Path(nombre).stem
    t = html.escape(nombre)
    return ("""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%s</title><style>
body{margin:0;background:#eef3ef;font-family:Segoe UI,system-ui,sans-serif;color:#1d2b22}
header{position:sticky;top:0;display:flex;gap:10px;align-items:center;justify-content:space-between;padding:10px 16px;background:#1e6b3a;color:#fff;box-shadow:0 2px 10px #0004}
header b{font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
nav{display:flex;gap:8px;flex:none}
a{color:#1e6b3a;background:#fff;padding:7px 14px;border-radius:999px;text-decoration:none;font-weight:700;font-size:12.5px}
main{display:flex;justify-content:center;padding:18px 10px 40px}
img{max-width:100%%;background:#fff;box-shadow:0 6px 22px #0003;border-radius:4px}
</style></head><body><header><b>📗 %s</b><nav><a href="/app/excel/abrir/%s">Abrir en Excel</a><a href="/app/excel/%s" download>Descargar</a></nav></header>
<main><img src="/app/excel/%s.png" alt="Vista previa"></main></body></html>""" % (t, t, t, t, html.escape(stem)))


def ruta_valida(nombre: str) -> Path | None:
    if not _NOMBRE.match(nombre or ""):
        return None
    r = (CARPETA / nombre).resolve()
    return r if r.is_relative_to(CARPETA.resolve()) and r.is_file() else None


def vista_valida(stem: str) -> Path | None:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,140}", stem or ""):
        return None
    r = (DATOS / (stem + ".png")).resolve()
    return r if r.is_relative_to(DATOS.resolve()) and r.is_file() else None


HERRAMIENTA = {"type": "function", "function": {
    "name": "hoja_de_calculo",
    "description": ("Crea o corrige una hoja de cálculo de Excel (.xlsx, compatible con Google Sheets) a partir de lenguaje natural: "
                    "con fórmulas reales calculadas y verificadas, formato, validaciones, formato condicional y gráficas. "
                    "Devuelve vista previa y enlace para abrirla. Para cambiar la última, usa corregir=true y describe los cambios."),
    "parameters": {"type": "object", "properties": {
        "pedido": {"type": "string", "description": "Qué hoja de cálculo hacer o qué cambiar, con todos los detalles."},
        "corregir": {"type": "boolean", "description": "true = modificar el último Excel de esta conversación."}},
        "required": ["pedido"]}}}
