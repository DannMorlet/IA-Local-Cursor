"""Constructor del Excel de inventarios de Salvaje Lindavista (corre con el Python de runtime\\aprendizaje-local).

Lee por stdin {"destino", "nombre", "fecha", "hojas": [{"titulo", "hoja", "tipo", "filas": [...]}]} y escribe el .xlsx
con el mismo aspecto de las hojas del restaurante. En Cocina Caliente / Sushi la columna PEDIDO es fórmula: se recalcula
sola si el inventario se llena a mano en Excel.
"""
from __future__ import annotations

import json
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

AZUL = PatternFill("solid", fgColor="203864")
GRIS = PatternFill("solid", fgColor="D9D9D9")
CLARO = PatternFill("solid", fgColor="F2F2F2")
LINEA = Side(style="thin", color="B7B7B7")
BORDE = Border(left=LINEA, right=LINEA, top=LINEA, bottom=LINEA)
FUENTE = "Century Gothic"
CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)
IZQ = Alignment(horizontal="left", vertical="center", wrap_text=True)
NUM = "0.000"


def hoja(wb: Workbook, h: dict, nombre: str, fecha: str, primera: bool) -> None:
    ws = wb.active if primera else wb.create_sheet()
    ws.title = h["hoja"][:31]
    mm = h["tipo"] == "minmax"
    cols = (["ÁREA", "PROVEEDOR", "INSUMO", "UNIDAD", "MÍNIMO", "INVENTARIO", "PEDIDO", "MÁXIMO", "NOTAS"] if mm else
            ["ÁREA", "PROVEEDOR", "NOMBRE DEL INSUMO", "UNIDAD DE MEDIDA", "INVENTARIO", "PEDIDO", "NOTAS"])
    anchos = ([16, 14, 30, 22, 11, 12, 11, 11, 14] if mm else [14, 17, 32, 18, 13, 11, 22])
    n = len(cols)
    for i, a in enumerate(anchos, 1):
        ws.column_dimensions[chr(64 + i)].width = a
    ultima = chr(64 + n)

    ws.merge_cells("A1:%s1" % ultima)
    ws["A1"] = h["titulo"]
    ws["A1"].font = Font(name=FUENTE, bold=True, size=14, color="FFFFFF")
    ws["A1"].fill = AZUL
    ws["A1"].alignment = CENTRO
    ws.row_dimensions[1].height = 30
    for fila, etiqueta, valor in ((2, "Nombre:", nombre), (3, "Fecha:", fecha)):
        ws.merge_cells("A%d:B%d" % (fila, fila))
        ws.merge_cells("C%d:%s%d" % (fila, ultima, fila))
        ws["A%d" % fila] = etiqueta
        ws["C%d" % fila] = valor
        for c in range(1, n + 1):
            celda = ws.cell(fila, c)
            celda.border = BORDE
            celda.font = Font(name=FUENTE, size=10)
        ws["A%d" % fila].alignment = CENTRO
        ws["C%d" % fila].alignment = IZQ
    for c, titulo in enumerate(cols, 1):
        celda = ws.cell(4, c, titulo)
        celda.font = Font(name=FUENTE, bold=True, size=9, color="FFFFFF")
        celda.fill = AZUL
        celda.alignment = CENTRO
        celda.border = BORDE
    ws.row_dimensions[4].height = 28

    r = 5
    for f in h["filas"]:
        valores = [f.get("area"), f.get("proveedor"), f.get("insumo"), f.get("unidad")]
        if mm:
            paso = 0.5 if str(f.get("unidad") or "").strip().lower() == "kg" else 1
            # PEDIDO: si hay inventario y está en el mínimo o debajo → hasta el máximo, redondeado hacia arriba.
            formula = ('=IF(F{r}="","",IF(F{r}<=E{r},MAX(0,CEILING(H{r}-F{r},{p})),0))'.format(r=r, p=paso)
                       if f.get("regla", "minimo") == "minimo" else f.get("pedido"))
            valores += [f.get("minimo"), f.get("inventario"), formula, f.get("maximo"), f.get("notas") or None]
        else:
            valores += [f.get("inventario"), f.get("pedido"), f.get("notas") or None]
        for c, v in enumerate(valores, 1):
            celda = ws.cell(r, c, v)
            celda.border = BORDE
            celda.font = Font(name=FUENTE, size=9)
            celda.alignment = CENTRO if c in (1, 2) or c >= 5 else IZQ
            if mm and c in (5, 8):
                celda.fill = GRIS
                celda.number_format = NUM
            elif c in ((6, 7) if mm else (5, 6)):
                celda.fill = CLARO
                celda.number_format = NUM
        if mm:
            ws.cell(r, 7).font = Font(name=FUENTE, size=9, bold=True, color="9C0006")
        ws.row_dimensions[r].height = 22
        r += 1

    col_inv = "F" if mm else "E"
    dv = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0", allow_blank=True,
                        error="Escribe una cantidad (0 o más).", errorTitle="Inventario")
    ws.add_data_validation(dv)
    dv.add("%s5:%s%d" % (col_inv, col_inv, r - 1))
    ws.freeze_panes = "A5"
    ws.print_title_rows = "1:4"
    ws.page_setup.orientation = "landscape" if mm else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True


def main() -> None:
    spec = json.loads(sys.stdin.read())
    wb = Workbook()
    for i, h in enumerate(spec["hojas"]):
        hoja(wb, h, spec.get("nombre") or "", spec.get("fecha") or "", i == 0)
    wb.save(spec["destino"])
    print(json.dumps({"ok": True, "destino": spec["destino"]}))


if __name__ == "__main__":
    main()
