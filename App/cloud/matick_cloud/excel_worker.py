"""Constructor de hojas de cálculo de Matick (corre con runtime\\aprendizaje-local, que trae openpyxl + pycel).

Entrada (stdin, JSON): {"spec": {...}, "salida": "C:\\...\\archivo.xlsx", "vista": "C:\\...\\vista.png"}
Salida  (stdout, JSON): {"ok": true, "hojas": [...], "formulas": n, "errores": [...], "vista": ruta}

El .xlsx usa solo funciones estándar (nombres en inglés, separador coma), así abre igual en Excel y Google Sheets.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import re
import sys
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo

PALETAS = {  # encabezado, banda, texto encabezado
    "azul": ("1F4E79", "DDEBF7", "FFFFFF"), "verde": ("1E6B3A", "E2F0D9", "FFFFFF"), "naranja": ("C55A11", "FCE4D6", "FFFFFF"),
    "gris": ("3A3A3A", "EDEDED", "FFFFFF"), "morado": ("5B2C8F", "E9DDF7", "FFFFFF"), "amarillo": ("BF8F00", "FFF2CC", "FFFFFF"),
    "rojo": ("A61C1C", "F8D7D7", "FFFFFF"),
}
TABLA_ESTILO = {"azul": "TableStyleMedium2", "verde": "TableStyleMedium7", "naranja": "TableStyleMedium3", "gris": "TableStyleMedium1",
                "morado": "TableStyleMedium5", "amarillo": "TableStyleMedium12", "rojo": "TableStyleMedium10"}
FORMATOS = {"texto": "@", "entero": "#,##0", "decimal": "#,##0.00", "moneda": '"$"#,##0.00', "porcentaje": "0.0%",
            "fecha": "dd/mm/yyyy", "fecha_hora": "dd/mm/yyyy hh:mm", "hora": "hh:mm", "general": "General"}
COLORES = {"verde": "C6EFCE", "rojo": "FFC7CE", "amarillo": "FFEB9C", "azul": "BDD7EE", "naranja": "F8CBAD", "gris": "D9D9D9", "morado": "D9C3E9"}
TEXTO_COLORES = {"verde": "006100", "rojo": "9C0006", "amarillo": "9C5700", "azul": "1F4E79", "naranja": "843C0C", "gris": "3A3A3A", "morado": "5B2C8F"}
FINO = Side(style="thin", color="BFBFBF")
# Funciones reales de Excel/Google Sheets (si el previsualizador no las calcula, NO es un error del archivo).
FUNCIONES_EXCEL = set("""ABS ACOS AND ASIN ATAN AVERAGE AVERAGEA AVERAGEIF AVERAGEIFS CEILING CHOOSE CLEAN CODE COLUMN COLUMNS CONCAT
CONCATENATE CORREL COS COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS DATE DATEDIF DATEVALUE DAY DAYS EDATE EOMONTH EXACT EXP FILTER FIND
FLOOR FV HLOOKUP HOUR IF IFERROR IFNA IFS INDEX INDIRECT INT IPMT IRR ISBLANK ISERROR ISNUMBER ISTEXT LARGE LEFT LEN LN LOG LOWER
MATCH MAX MAXIFS MEDIAN MID MIN MINIFS MINUTE MOD MONTH NETWORKDAYS NOT NOW NPER NPV OFFSET OR PERCENTILE PI PMT POWER PPMT PRODUCT
PROPER PV QUARTILE RAND RANDBETWEEN RANK RATE REPLACE REPT RIGHT ROUND ROUNDDOWN ROUNDUP ROW ROWS SEARCH SECOND SEQUENCE SIGN SIN
SMALL SORT SQRT STDEV STDEVP SUBSTITUTE SUBTOTAL SUM SUMIF SUMIFS SUMPRODUCT SWITCH TAN TEXT TEXTJOIN TIME TODAY TRANSPOSE TRIM TRUNC
UNIQUE UPPER VALUE VAR VLOOKUP WEEKDAY WEEKNUM WORKDAY XLOOKUP XOR YEAR""".split())


FILAS_HOJA: dict[str, tuple[int, int]] = {}  # nombre de hoja (minúsculas) -> (primera, última fila de datos)
_REF_HOJA = re.compile(r"(?:'([^']+)'|([A-Za-z_][\w.]*))!(\$?[A-Z]{1,3}\$?)\{(ini|fin)\}(?::(\$?[A-Z]{1,3}\$?)\{(ini|fin)\})?")


def _filas_de(hoja: str, ini: int, fin: int) -> tuple[int, int]:
    return FILAS_HOJA.get(hoja.strip().lower(), (ini, fin))


def _formula(v: Any, fila: int, ini: int, fin: int, col: str) -> Any:
    if isinstance(v, str) and v.startswith("="):
        # Referencias a OTRA hoja usan las filas de datos de esa hoja: 'Registro'!D{ini}:D{fin}
        def otra(m: re.Match) -> str:
            nombre = m.group(1) or m.group(2)
            a, b = _filas_de(nombre, ini, fin)
            pref = ("'%s'" % m.group(1)) if m.group(1) else m.group(2)
            txt = "%s!%s%d" % (pref, m.group(3), a if m.group(4) == "ini" else b)
            if m.group(5):
                txt += ":%s%d" % (m.group(5), a if m.group(6) == "ini" else b)
            return txt
        v = _REF_HOJA.sub(otra, v)
        v = re.sub(r"\{(ini|fin):([^}]+)\}", lambda m: str(_filas_de(m.group(2), ini, fin)[0 if m.group(1) == "ini" else 1]), v)
        v = v.replace("{r}", str(fila)).replace("{fila}", str(fila)).replace("{ini}", str(ini)).replace("{fin}", str(fin)).replace("{col}", col)
        v = re.sub(r";(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", ",", v)  # separador ; (es-MX) -> ,
    return v


# Referencia a celda o rango con números de fila escritos a mano: B2, $D$4, B2:B4, 'Otra hoja'!C5
_REF_LITERAL = re.compile(r"((?:'[^']+'|[A-Za-z_][\w.]*)!)?(?<![A-Za-z0-9_.$])(\$?[A-Z]{1,3}\$?)(\d+)(?::(\$?[A-Z]{1,3}\$?)(\d+))?(?![\d(A-Za-z_])")


def _refs_literales(formula: str) -> list[tuple[int, int | None]]:
    """Filas escritas a mano en las referencias a ESTA hoja (se ignoran los textos entre comillas y las otras hojas)."""
    refs = []
    for i, parte in enumerate(re.split(r'("[^"]*")', formula)):
        if i % 2:
            continue
        for m in _REF_LITERAL.finditer(parte):
            if not m.group(1):
                refs.append((int(m.group(3)), int(m.group(5)) if m.group(5) else None))
    return refs


def _desplazar_refs(formula: str, salto: int) -> str:
    def mover(m: re.Match) -> str:
        if m.group(1):
            return m.group(0)
        txt = "%s%d" % (m.group(2), int(m.group(3)) + salto)
        if m.group(4):
            txt += ":%s%d" % (m.group(4), int(m.group(5)) + salto)
        return txt
    partes = re.split(r'("[^"]*")', formula)
    return "".join(p if i % 2 else _REF_LITERAL.sub(mover, p) for i, p in enumerate(partes))


def _celda_simple(v: Any) -> Any:
    """Una celda solo admite texto, número, fecha o fórmula; si el modelo mandó un objeto o una lista, se aplana."""
    if isinstance(v, dict):
        for clave in ("valor", "value", "formula", "texto"):
            if clave in v:
                return _celda_simple(v[clave])
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return ", ".join(str(_celda_simple(x)) for x in v)
    return v


def _sanear_hoja(hoja: dict[str, Any]) -> None:
    """Deja "filas" como lista de listas de celdas simples y "totales" como una sola fila plana."""
    filas = hoja.get("filas")
    if isinstance(filas, list):
        hoja["filas"] = [[_celda_simple(v) for v in (f if isinstance(f, (list, tuple)) else [f])] for f in filas]
    tot = hoja.get("totales")
    if isinstance(tot, dict):
        tot = list(tot.values())
    if isinstance(tot, list):
        plano: list[Any] = []
        for v in tot:  # [["Total", "=SUM(...)"]] o ["Total", ["=SUM(...)"]] -> una sola fila
            plano.extend(v if isinstance(v, (list, tuple)) else [v])
        hoja["totales"] = [_celda_simple(v) for v in plano]
    elif tot is not None:
        hoja["totales"] = []
    for e in hoja.get("celdas_extra") or []:
        if isinstance(e, dict) and "valor" in e:
            e["valor"] = _celda_simple(e["valor"])


def _alinear_filas_literales(hoja: dict[str, Any], enc: int) -> int:
    """El modelo a veces escribe las filas a mano (=B2*C2) como si el encabezado estuviera en la fila 1, aunque la hoja
    lleve título y el encabezado baje. Si TODA la evidencia apunta a eso, se recorre la hoja completa las filas que bajó
    el encabezado: fórmulas, totales, celdas extra (su posición también), formato condicional, validaciones y congelar.
    Devuelve cuántas filas se recorrió (0 = no se tocó nada)."""
    salto = enc - 1
    filas = hoja.get("filas") or []
    if salto <= 0 or not filas:
        return 0
    n = len(filas)

    def es_literal(v: Any) -> bool:
        return isinstance(v, str) and v.startswith("=") and "{" not in v

    ingenuas = correctas = 0
    for f_i, fila in enumerate(filas):
        for v in fila if isinstance(fila, list) else []:
            if not es_literal(v):
                continue
            usadas = [x for a, b in _refs_literales(v) for x in (a, b) if x is not None]
            if not usadas:
                continue
            if max(usadas) == f_i + 2:          # su propia fila si el encabezado estuviera en la 1
                ingenuas += 1
            elif max(usadas) == enc + 1 + f_i:  # su propia fila real
                correctas += 1
    extras = [e for e in hoja.get("celdas_extra") or [] if isinstance(e, dict)]
    for v in list(hoja.get("totales") or []) + [e.get("valor") for e in extras]:
        if not es_literal(v):
            continue
        for a, b in _refs_literales(v):
            if b is None:
                continue
            if (a, b) == (2, n + 1):
                ingenuas += 1
            elif (a, b) == (enc + 1, enc + n):
                correctas += 1
    if not ingenuas or correctas:
        return 0

    def mover(v: Any) -> Any:
        return _desplazar_refs(v, salto) if isinstance(v, str) and v.startswith("=") else v

    hoja["filas"] = [[mover(v) for v in fila] if isinstance(fila, list) else fila for fila in filas]
    if isinstance(hoja.get("totales"), list):
        hoja["totales"] = [mover(v) for v in hoja["totales"]]
    for e in extras:
        e["valor"] = mover(e.get("valor"))
        m = re.fullmatch(r"\s*([A-Za-z]{1,3})(\d+)\s*", str(e.get("celda") or ""))
        if m:
            e["celda"] = "%s%d" % (m.group(1).upper(), int(m.group(2)) + salto)
    for clave in ("formato_condicional", "validaciones"):
        for regla in hoja.get(clave) or []:
            if isinstance(regla, dict) and isinstance(regla.get("rango"), str) and "{" not in regla["rango"]:
                regla["rango"] = _desplazar_refs(regla["rango"], salto)
    m = re.fullmatch(r"\s*([A-Za-z]{1,3})(\d+)\s*", str(hoja.get("congelar") or ""))
    if m:
        hoja["congelar"] = "%s%d" % (m.group(1).upper(), int(m.group(2)) + salto)
    for g in ([hoja["grafica"]] if isinstance(hoja.get("grafica"), dict) else hoja.get("graficas") or []):
        m = re.fullmatch(r"\s*([A-Za-z]{1,3})(\d+)\s*", str(g.get("celda") or "")) if isinstance(g, dict) else None
        if m:
            g["celda"] = "%s%d" % (m.group(1).upper(), int(m.group(2)) + salto)
    return salto


def _valor(v: Any, formato: str) -> Any:
    if isinstance(v, str) and not v.startswith("=") and formato in ("fecha", "fecha_hora"):
        for f in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"):
            try:
                return _dt.datetime.strptime(v.strip(), f)
            except ValueError:
                continue
    if isinstance(v, str) and not v.startswith("=") and formato in ("entero", "decimal", "moneda", "porcentaje"):
        limpio = v.replace("$", "").replace(",", "").replace("%", "").strip()
        try:
            n = float(limpio)
            return n / 100 if formato == "porcentaje" and "%" in v else n
        except ValueError:
            return v
    return v


def construir(spec: dict[str, Any]) -> tuple[Workbook, list[dict[str, Any]]]:
    wb = Workbook()
    wb.remove(wb.active)
    resumen = []
    FILAS_HOJA.clear()
    for h_i, hoja in enumerate(spec.get("hojas") or []):  # primero: dónde quedan los datos de cada hoja
        nom = re.sub(r"[\[\]:*?/\\]", "", str(hoja.get("nombre") or "Hoja%d" % (h_i + 1)))[:31] or "Hoja%d" % (h_i + 1)
        enc0 = ((3 if hoja.get("subtitulo") else 2) + 1) if hoja.get("titulo") else 1
        FILAS_HOJA[nom.lower()] = (enc0 + 1, enc0 + max(1, len(hoja.get("filas") or [])))
    for nombre_def in spec.get("nombres") or []:
        try:
            wb.defined_names[str(nombre_def["nombre"])] = DefinedName(str(nombre_def["nombre"]), attr_text=str(nombre_def["valor"]).lstrip("="))
        except Exception:  # noqa: BLE001
            pass
    for h_i, hoja in enumerate(spec.get("hojas") or []):
        nombre = re.sub(r"[\[\]:*?/\\]", "", str(hoja.get("nombre") or "Hoja%d" % (h_i + 1)))[:31] or "Hoja%d" % (h_i + 1)
        ws = wb.create_sheet(nombre)
        _sanear_hoja(hoja)
        paleta = PALETAS.get(str(hoja.get("color") or spec.get("color") or "azul"), PALETAS["azul"])
        cols = hoja.get("columnas") or []
        filas = hoja.get("filas") or []
        fila0 = 1
        if hoja.get("titulo"):
            ws.cell(1, 1, str(hoja["titulo"])).font = Font(bold=True, size=15, color=paleta[0])
            if len(cols) > 1:
                ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(cols))
            ws.row_dimensions[1].height = 24
            fila0 = 3 if hoja.get("subtitulo") else 2
            if hoja.get("subtitulo"):
                ws.cell(2, 1, str(hoja["subtitulo"])).font = Font(italic=True, size=10, color="595959")
            fila0 += 1
        enc = fila0
        recorrido = _alinear_filas_literales(hoja, enc)
        filas = hoja.get("filas") or []
        for c_i, col in enumerate(cols, 1):
            celda = ws.cell(enc, c_i, str(col.get("nombre", "")))
            celda.font = Font(bold=True, color=paleta[2])
            celda.fill = PatternFill("solid", fgColor=paleta[0])
            celda.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            celda.border = Border(top=FINO, bottom=FINO, left=FINO, right=FINO)
            ws.column_dimensions[get_column_letter(c_i)].width = float(col.get("ancho") or max(10, min(40, len(str(col.get("nombre", ""))) + 4)))
        ws.row_dimensions[enc].height = 22
        ini, fin = enc + 1, enc + len(filas)
        for f_i, fila in enumerate(filas):
            r = ini + f_i
            for c_i, v in enumerate(fila[:max(len(cols), len(fila))], 1):
                col = cols[c_i - 1] if c_i - 1 < len(cols) else {}
                formato = str(col.get("formato") or "general")
                celda = ws.cell(r, c_i, _valor(_formula(v, r, ini, fin, get_column_letter(c_i)), formato))
                celda.number_format = FORMATOS.get(formato, "General")
                celda.border = Border(top=FINO, bottom=FINO, left=FINO, right=FINO)
                if f_i % 2 == 1 and not hoja.get("tabla_estilo"):
                    celda.fill = PatternFill("solid", fgColor=paleta[1])
                if formato in ("texto", "general") and isinstance(celda.value, str) and len(celda.value) > 30:
                    celda.alignment = Alignment(wrap_text=True, vertical="top")
        ultima = fin
        if hoja.get("totales") and filas:
            ultima = fin + 1
            for c_i, v in enumerate(hoja["totales"], 1):
                col = cols[c_i - 1] if c_i - 1 < len(cols) else {}
                celda = ws.cell(ultima, c_i, _formula(v, ultima, ini, fin, get_column_letter(c_i)))
                celda.font = Font(bold=True)
                celda.number_format = FORMATOS.get(str(col.get("formato") or "general"), "General")
                celda.fill = PatternFill("solid", fgColor=paleta[1])
                celda.border = Border(top=Side(style="medium", color=paleta[0]), bottom=FINO, left=FINO, right=FINO)
        for extra in hoja.get("celdas_extra") or []:
            try:
                ref = str(extra["celda"]).upper()
                if extra.get("etiqueta"):
                    m = re.match(r"([A-Z]+)(\d+)", ref)
                    col_n = column_index_from_string(m.group(1))
                    if col_n > 1:
                        et = ws.cell(int(m.group(2)), col_n - 1, str(extra["etiqueta"]))
                        et.font = Font(bold=True)
                        et.alignment = Alignment(horizontal="right")
                celda = ws[ref]
                formato = str(extra.get("formato") or "general")
                celda.value = _valor(_formula(extra.get("valor"), celda.row, ini, fin, celda.column_letter), formato)
                celda.number_format = FORMATOS.get(formato, "General")
                if extra.get("negrita"):
                    celda.font = Font(bold=True)
                if extra.get("color") in COLORES:
                    celda.fill = PatternFill("solid", fgColor=COLORES[extra["color"]])
                celda.border = Border(top=FINO, bottom=FINO, left=FINO, right=FINO)
            except Exception:  # noqa: BLE001
                continue
        if hoja.get("tabla_estilo") and cols and filas:
            ref = "A%d:%s%d" % (enc, get_column_letter(len(cols)), fin)
            nombres = [str(c.get("nombre", "")) for c in cols]
            if len(set(nombres)) == len(nombres) and all(nombres):
                t = Table(displayName=re.sub(r"\W", "", "T" + nombre)[:30] or "Tabla%d" % h_i, ref=ref)
                t.tableStyleInfo = TableStyleInfo(name=TABLA_ESTILO.get(str(hoja["tabla_estilo"]), "TableStyleMedium2"), showRowStripes=True)
                ws.add_table(t)
        elif hoja.get("filtro", True) and cols and filas:
            ws.auto_filter.ref = "A%d:%s%d" % (enc, get_column_letter(len(cols)), fin)
        for cf in hoja.get("formato_condicional") or []:
            try:
                rango = _formula(str(cf["rango"]), ini, ini, fin, "A").replace("{ini}", str(ini)).replace("{fin}", str(fin))
                color = str(cf.get("color") or "verde")
                tipo = cf.get("tipo")
                if tipo in ("mayor_que", "menor_que", "igual_a", "entre"):
                    op = {"mayor_que": "greaterThan", "menor_que": "lessThan", "igual_a": "equal", "entre": "between"}[tipo]
                    valores = [str(cf.get("valor"))] + ([str(cf.get("valor2"))] if tipo == "entre" else [])
                    ws.conditional_formatting.add(rango, CellIsRule(operator=op, formula=valores,
                                                                    fill=PatternFill("solid", fgColor=COLORES.get(color, "C6EFCE")),
                                                                    font=Font(color=TEXTO_COLORES.get(color, "006100"))))
                elif tipo == "escala_color":
                    ws.conditional_formatting.add(rango, ColorScaleRule(start_type="min", start_color="F8696B", mid_type="percentile",
                                                                        mid_value=50, mid_color="FFEB84", end_type="max", end_color="63BE7B"))
                elif tipo == "barra_datos":
                    ws.conditional_formatting.add(rango, DataBarRule(start_type="min", end_type="max", color="5B9BD5"))
            except Exception:  # noqa: BLE001
                continue
        for val in hoja.get("validaciones") or []:
            try:
                rango = str(val["rango"]).replace("{ini}", str(ini)).replace("{fin}", str(fin))
                if val.get("lista"):
                    dv = DataValidation(type="list", formula1='"%s"' % ",".join(str(x).replace(",", " ") for x in val["lista"]), allow_blank=True)
                elif val.get("minimo") is not None or val.get("maximo") is not None:
                    dv = DataValidation(type="decimal", operator="between", formula1=str(val.get("minimo", -1e12)), formula2=str(val.get("maximo", 1e12)))
                else:
                    continue
                dv.error, dv.errorTitle = "Valor no permitido", "Matick"
                ws.add_data_validation(dv)
                dv.add(rango)
            except Exception:  # noqa: BLE001
                continue
        for g in ([hoja["grafica"]] if isinstance(hoja.get("grafica"), dict) else hoja.get("graficas") or []):
            try:
                tipo = g.get("tipo", "barras")
                ch = {"lineas": LineChart, "pastel": PieChart}.get(tipo, BarChart)()
                ch.title = str(g.get("titulo") or "")
                cat_col = column_index_from_string(str(g.get("categorias", "A")).upper())
                for v_col in g.get("valores") or ["B"]:
                    vc = column_index_from_string(str(v_col).upper())
                    ch.add_data(Reference(ws, min_col=vc, min_row=enc, max_row=fin), titles_from_data=True)
                ch.set_categories(Reference(ws, min_col=cat_col, min_row=ini, max_row=fin))
                ch.height, ch.width = 8, 15
                ws.add_chart(ch, str(g.get("celda") or "%s%d" % (get_column_letter(len(cols) + 2), enc)))
            except Exception:  # noqa: BLE001
                continue
        congelar = hoja.get("congelar", "A%d" % (enc + 1))
        if congelar:
            try:
                ws.freeze_panes = str(congelar)
            except Exception:  # noqa: BLE001
                pass
        ws.sheet_view.showGridLines = True
        resumen.append({"nombre": nombre, "encabezado": enc, "ini": ini, "fin": fin, "ultima": ultima, "columnas": len(cols),
                        "filas_recorridas": recorrido})
    if not wb.sheetnames:
        wb.create_sheet("Hoja1")
    return wb, resumen


# ----------------------------------------------------------------- cálculo y vista previa
def evaluar(ruta: str, wb: Workbook) -> tuple[dict[str, Any], list[str], int]:
    from pycel import ExcelCompiler
    valores, errores, n = {}, [], 0
    try:
        xc = ExcelCompiler(filename=ruta, plugins=["excel_extra"])
    except Exception as exc:  # noqa: BLE001
        return valores, ["No se pudo calcular: %s" % str(exc)[:200]], 0
    for ws in wb.worksheets:
        for fila in ws.iter_rows():
            for c in fila:
                if isinstance(c.value, str) and c.value.startswith("="):
                    n += 1
                    ref = "%s!%s" % (ws.title, c.coordinate)
                    try:
                        v = xc.evaluate(ref)
                        if isinstance(v, str) and v.startswith("#"):
                            errores.append("%s %s da %s" % (ref, c.value, v))
                        valores[ref] = v
                    except Exception as exc:  # noqa: BLE001
                        completo = str(exc)
                        falta = re.search(r"Function (\w+) is not implemented", completo)
                        if falta and falta.group(1).upper() in FUNCIONES_EXCEL:
                            valores[ref] = None  # válida en Excel/Sheets; el previsualizador no la calcula (se muestra ƒ)
                        elif falta:
                            errores.append("%s %s: la función %s no existe en Excel (daría #¿NOMBRE?)" % (ref, c.value, falta.group(1)))
                            valores[ref] = "#¿NOMBRE?"
                        else:
                            lineas = [l for l in completo.splitlines() if l.strip() and not l.startswith(("Traceback", "  File", "    "))]
                            errores.append("%s %s: %s" % (ref, c.value, (lineas[-1] if lineas else type(exc).__name__)[:140]))
                            valores[ref] = "#ERROR"
    return valores, errores, n


def _texto_celda(v: Any, formato: str) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "VERDADERO" if v else "FALSO"
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.strftime("%d/%m/%Y" if "hh" not in formato else "%d/%m/%Y %H:%M")
    if isinstance(v, (int, float)) and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        if "%" in formato:
            return "{:,.1f}%".format(v * 100)
        if "$" in formato:
            return "${:,.2f}".format(v)
        if formato == "#,##0":
            return "{:,.0f}".format(v)
        if "0.00" in formato:
            return "{:,.2f}".format(v)
        return ("{:,.0f}" if float(v).is_integer() else "{:,.2f}").format(v)
    return str(v)


def vista(wb: Workbook, valores: dict[str, Any], ruta_png: str) -> None:
    from PIL import Image, ImageDraw, ImageFont
    try:
        f = ImageFont.truetype("segoeui.ttf", 13)
        fb = ImageFont.truetype("segoeuib.ttf", 13)
        fg = ImageFont.truetype("segoeuib.ttf", 18)
    except OSError:
        f = fb = fg = ImageFont.load_default()
    ws = wb.worksheets[0]
    max_c = min(ws.max_column, 12)
    max_r = min(ws.max_row, 32)
    anchos = [max(60, min(260, int((ws.column_dimensions[get_column_letter(c)].width or 10) * 7.2))) for c in range(1, max_c + 1)]
    alto_f, cab_w, cab_h = 24, 38, 22
    W = cab_w + sum(anchos) + 1
    H = cab_h + alto_f * max_r + 34
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, cab_h), fill="#F3F3F3")
    x = cab_w
    for c in range(max_c):
        d.rectangle((x, 0, x + anchos[c], cab_h), outline="#D0D0D0")
        d.text((x + anchos[c] / 2, cab_h / 2), get_column_letter(c + 1), fill="#555555", font=f, anchor="mm")
        x += anchos[c]
    combinadas = {}
    for rng in ws.merged_cells.ranges:
        combinadas[(rng.min_row, rng.min_col)] = (rng.max_row, rng.max_col)
    cubiertas = {(r, c) for rng in ws.merged_cells.ranges for r in range(rng.min_row, rng.max_row + 1)
                 for c in range(rng.min_col, rng.max_col + 1) if (r, c) != (rng.min_row, rng.min_col)}
    for r in range(1, max_r + 1):
        y = cab_h + (r - 1) * alto_f
        d.rectangle((0, y, cab_w, y + alto_f), fill="#F3F3F3", outline="#D0D0D0")
        d.text((cab_w / 2, y + alto_f / 2), str(r), fill="#555555", font=f, anchor="mm")
        x = cab_w
        for c in range(1, max_c + 1):
            w = anchos[c - 1]
            if (r, c) in cubiertas:
                x += w
                continue
            celda = ws.cell(r, c)
            if (r, c) in combinadas:
                w = sum(anchos[c - 1:combinadas[(r, c)][1]])
            relleno = None
            try:
                if celda.fill and celda.fill.fill_type == "solid":
                    rgb = str(celda.fill.fgColor.rgb or "")[-6:]
                    if re.fullmatch(r"[0-9A-Fa-f]{6}", rgb):
                        relleno = "#" + rgb
            except Exception:  # noqa: BLE001
                pass
            d.rectangle((x, y, x + w, y + alto_f), fill=relleno or "white", outline="#E1E1E1")
            v = celda.value
            if isinstance(v, str) and v.startswith("="):
                v = valores.get("%s!%s" % (ws.title, celda.coordinate), v)
                if v is None:
                    v = "ƒ"
            texto = _texto_celda(v, celda.number_format or "")
            fuente = fg if (celda.font and celda.font.sz and celda.font.sz >= 14) else (fb if celda.font and celda.font.b else f)
            color = "#000000"
            try:
                rgb = str(celda.font.color.rgb or "")[-6:] if celda.font and celda.font.color is not None else ""
                if re.fullmatch(r"[0-9A-Fa-f]{6}", rgb):
                    color = "#" + rgb
            except Exception:  # noqa: BLE001
                pass
            while texto and d.textlength(texto, font=fuente) > w - 8:
                texto = texto[:-2] + "…" if len(texto) > 2 else ""
            numerico = isinstance(v, (int, float)) and not isinstance(v, bool)
            centro = celda.alignment is not None and celda.alignment.horizontal == "center"
            if centro:
                d.text((x + w / 2, y + alto_f / 2), texto, fill=color, font=fuente, anchor="mm")
            elif numerico or (celda.alignment is not None and celda.alignment.horizontal == "right"):
                d.text((x + w - 5, y + alto_f / 2), texto, fill=color, font=fuente, anchor="rm")
            else:
                d.text((x + 5, y + alto_f / 2), texto, fill=color, font=fuente, anchor="lm")
            x += w
    # pestañas de hojas
    y = H - 30
    d.rectangle((0, y, W, H), fill="#F3F3F3")
    x = 8
    for i, h in enumerate(wb.sheetnames):
        tw = int(d.textlength(h, font=fb)) + 22
        d.rectangle((x, y + 4, x + tw, y + 26), fill="white" if i == 0 else "#E6E6E6", outline="#C8C8C8")
        d.text((x + tw / 2, y + 15), h, fill="#1E6B3A" if i == 0 else "#555555", font=fb if i == 0 else f, anchor="mm")
        x += tw + 4
    if any(ws._charts for ws in wb.worksheets):
        d.text((W - 8, y + 15), "Incluye gráfica(s) dentro del Excel", fill="#555555", font=f, anchor="rm")
    img.save(ruta_png, optimize=True)


def _rango_es_texto(wb: Workbook, hoja_def: str, rango: str) -> bool:
    """¿La mayoría de las celdas con datos del rango son texto?"""
    m = re.fullmatch(r"(?:(?:'([^']+)'|([\w.]+))!)?\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)", rango.strip())
    if not m:
        return False
    nombre = m.group(1) or m.group(2) or hoja_def
    ws = next((w for w in wb.worksheets if w.title.lower() == nombre.lower()), None)
    if ws is None:
        return False
    textos = numeros = 0
    for fila in ws[m.group(3) + m.group(4):m.group(5) + m.group(6)]:
        for c in fila:
            if isinstance(c.value, str) and not c.value.startswith("="):
                textos += 1
            elif isinstance(c.value, (int, float)) or (isinstance(c.value, str) and c.value.startswith("=")):
                numeros += 1
    return textos > numeros


def _arreglar_count(wb: Workbook) -> int:
    """COUNT solo cuenta números: sobre una columna de texto siempre da 0. Se cambia por COUNTA."""
    cambios = 0
    for ws in wb.worksheets:
        for fila in ws.iter_rows():
            for c in fila:
                if isinstance(c.value, str) and c.value.startswith("=") and "COUNT(" in c.value.upper():
                    def cambio(m: re.Match) -> str:
                        nonlocal cambios
                        if _rango_es_texto(wb, ws.title, m.group(1)):
                            cambios += 1
                            return "COUNTA(" + m.group(1) + ")"
                        return m.group(0)
                    c.value = re.sub(r"(?<![A-Z])COUNT\(([^(),]+)\)", cambio, c.value, flags=re.I)
    return cambios


def main() -> None:
    entrada = json.loads(sys.stdin.read())
    spec, salida = entrada["spec"], entrada["salida"]
    wb, resumen = construir(spec)
    _arreglar_count(wb)
    wb.properties.creator = "Matick Studio LM"
    wb.properties.title = str(spec.get("titulo") or "")[:200]
    wb.save(salida)
    valores, errores, n = evaluar(salida, wb)
    if entrada.get("vista"):
        try:
            vista(wb, valores, entrada["vista"])
        except Exception as exc:  # noqa: BLE001
            errores.append("vista previa: %s" % str(exc)[:200])
    print(json.dumps({"ok": True, "hojas": resumen, "formulas": n, "errores": errores[:30], "vista": entrada.get("vista")},
                     ensure_ascii=False, default=str))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:500])}, ensure_ascii=False))
