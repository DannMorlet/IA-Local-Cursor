"""Inventarios de Salvaje Lindavista: Suministros (piso), Cocina Caliente y Sushi.

Herramienta determinista pensada para que Gemma E2B (Matick v5) solo tenga que pasar los conteos: el catálogo,
el cálculo de pedidos y el formato (Excel + PDF iguales a las hojas del restaurante) los hace este módulo.

Columnas de las hojas originales:
  - Suministros: ÁREA · PROVEEDOR · NOMBRE DEL INSUMO · UNIDAD DE MEDIDA · INVENTARIO · PEDIDO · NOTAS
  - Cocina Caliente / Sushi: ÁREA · PROVEEDOR · INSUMO · UNIDAD · MÍNIMO · INVENTARIO · PEDIDO · MÁXIMO · NOTAS
    (las hojas no traen encabezado; las dos columnas grises se leen como stock mínimo y máximo).
Regla de pedido (Cocina/Sushi): si el inventario está en el mínimo o debajo, se pide hasta el máximo
(redondeado hacia arriba: 0.5 kg si la unidad es «Kg», unidades enteras en lo demás). Suministros no tiene
mínimo/máximo: el pedido lo dicta la persona.
"""
from __future__ import annotations

import datetime as _dt
import difflib
import html
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]  # C:\IA\Matick Studio LM
SALIDA = RAIZ / "Descargas +" / "Documentos"   # misma carpeta que sirve /app/excel/
DATOS = RAIZ / "datos" / "inventarios" / "salvaje-lindavista"
CATALOGO = DATOS / "catalogo.json"
PYTHON_XLSX = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
WORKER_XLSX = Path(__file__).resolve().parent / "inventario_salvaje_xlsx.py"
NEGOCIO = "Salvaje Lindavista"

_lock = threading.Lock()

LISTAS = {
    "suministros": {"titulo": "LISTA DE SUMINISTROS -PISO-", "tipo": "suministros", "archivo": "Suministros",
                    "nombre": "Suministros"},
    "cocina_caliente": {"titulo": "INVENTARIO COCINA CALIENTE", "tipo": "minmax", "archivo": "Cocina-Caliente",
                        "nombre": "Cocina Caliente"},
    "sushi": {"titulo": "INVENTARIO SUSHI", "tipo": "minmax", "archivo": "Sushi", "nombre": "Sushi"},
}
ORDEN = ("suministros", "cocina_caliente", "sushi")


def _s(area: str, prov: str, insumo: str, unidad: str, notas: str = "") -> dict[str, Any]:
    return {"area": area, "proveedor": prov, "insumo": insumo, "unidad": unidad, "notas": notas}


def _m(area: str, prov: str, insumo: str, unidad: str, minimo: float, maximo: float, notas: str = "") -> dict[str, Any]:
    return {"area": area, "proveedor": prov, "insumo": insumo, "unidad": unidad,
            "minimo": minimo, "maximo": maximo, "notas": notas}


# Catálogo de las hojas originales (respetando nombres y unidades tal como vienen en el PDF).
_CC, _RP, _SU = "COCINA CALIENTE", "REPOSTERÍA", "SUSHI"
CATALOGO_BASE: dict[str, list[dict[str, Any]]] = {
    "suministros": [
        _s("SUSHI", "Sams", "Salvo (2.8lt)", "Pza"),
        _s("SUSHI", "IKEA", "Mangas pasteleras", "CAJA"),
        _s("PISO", "KEY", "Rollo papel higienico key", "CAJA"),
        _s("PISO", "KEY", "Rollo papel para manos key", "CAJA"),
        _s("PISO", "KEY", "Jabon para manos (4lt)", "BOTE"),
        _s("PISO", "Jarcería Celaya", "Pino (20lt)", "GALON"),
        _s("PISO", "Jarcería Celaya", "Cloro (20lt)", "GALON"),
        _s("PISO", "Zorro", "Veladoras Felipe 10-10", "Paq"),
        _s("PISO", "COLIMPSA", "Servilleta economica", "Paq"),
        _s("PISO", "COLIMPSA", "Servilleta delujo", "CAJA"),
        _s("PISO", "COLIMPSA", "Bolsa cafe de asa chica", "Paq"),
        _s("PISO", "COLIMPSA", "Bolsa cafe de asa mediana", "Paq"),
        _s("PISO", "COLIMPSA", "Bolsa cafe de asa grande", "Paq"),
        _s("PISO", "COLIMPSA", "Bolsa Negra CH", "Paq", "SIEMPRE SON 6"),
        _s("PISO", "COLIMPSA", "Bolsa Negra GR", "Paq", "SIEMPRE SON 6"),
        _s("PISO", "COLIMPSA", "Contenedores Hamburguesas", "Paq"),
        _s("PISO", "COLIMPSA", "Contenedor 7x7", "Paq"),
        _s("PISO", "COLIMPSA", "Fibra Negra", "1 CAJA"),
        _s("PISO", "COLIMPSA", "Fibra Verde", "1 CAJA"),
        _s("PISO", "COLIMPSA", "Fibra Blanca", "Pza"),
        _s("PISO", "COLIMPSA", "Fibra Metálica", "Pza"),
        _s("PISO", "COLIMPSA", "Egapack", "Pza"),
        _s("PISO", "OTRO", "Bolsa Kraft", "CAJA"),
        _s("PISO", "COLIMPSA", "Red Protectora de Cabello", "Paq"),
        _s("PISO", "COLIMPSA", "Guante Negro N8", "CAJA"),
        _s("PISO", "COLIMPSA", "Mechudos", "Pza"),
        _s("PISO", "COLIMPSA", "Jaladores", "Pza"),
        _s("PISO", "COLIMPSA", "Recojedores", "Pza"),
        _s("PISO", "COLIMPSA", "Escobas", "Pza"),
        _s("PISO", "COLIMPSA", "Aspersores", "Pza"),
        _s("PISO", "COLIMPSA", "Vaso Unisel 1 Lt", "Paq"),
        _s("PISO", "COLIMPSA", "Vaso Unisel 1/2 Lt", "Paq"),
        _s("PISO", "COLIMPSA", "Tapa para vaso Unicel", "Paq"),
        _s("PISO", "COLIMPSA", "Souffle 2 onz", "Paq"),
        _s("PISO", "COLIMPSA", "Tapa Souffle 2 onz", "Paq"),
        _s("PISO", "TOYO", "Ohashis", "CAJA"),
        _s("PISO", "Jarcería Celaya", "Guantes para trastes N8 Rojos", "Paq"),
        _s("PISO", "Jarcería Celaya", "AJAX Bicloro en polvo (582g)", "Pza"),
        _s("PISO", "Jarcería Celaya", "Piedra Pomex", "Pza"),
        _s("PISO", "COLIMPSA", "Palillos", "CAJA"),
        _s("PISO", "COLIMPSA", "Mopeador", "Pza"),
        _s("PISO", "Office Depot", "Cajas transparentes", "Pza"),
        _s("PISO", "COLIMPSA", "Gel antibacterial", "Pza"),
        _s("MIXO", "COLIMPSA", "Egapack", "Pza"),
        _s("MIXO", "COLIMPSA", "Vaso plastico 1 lt", "Paq"),
        _s("MIXO", "COLIMPSA", "Vaso plastico 1/2 Lt", "Paq"),
        _s("MIXO", "COLIMPSA", "Tapa para vaso plastico", "Paq"),
        _s("MIXO", "Sams", "Salvo (2.8lt)", "Pza"),
        _s("DESAYUNOS", "COLIMPSA", "Egapack", "Pza"),
        _s("C.C", "KEY", "Desengrasante KEY (4lt)", "BOTE"),
        _s("C.C", "KEY", "Desincrustante KEY (4lt)", "BOTE"),
        _s("C.C", "KEY", "KEY B100N (10LT)", "BOTE"),
        _s("C.C", "KEY", "KEY Lavance (4lt)", "BOTE"),
        _s("C.C", "COLIMPSA", "Rollo papel servitualla", "CAJA"),
        _s("C.C", "Jarcería Celaya", "Cloro (20lt)", "GALON"),
        _s("C.C", "Jarcería Celaya", "Desengrasante (20lt)", "GALON"),
        _s("C.C", "Zorro", "Jabon roma", "BULTO"),
        _s("C.C", "COLIMPSA", "Egapack", "Pza"),
        _s("C.C", "COLIMPSA", "Vaso plastico 1 lt", "Paq"),
        _s("C.C", "COLIMPSA", "Vaso plastico 1/2 Lt", "Paq"),
        _s("C.C", "COLIMPSA", "Tapa para vaso plastico", "Paq"),
        _s("C.C", "COLIMPSA", "Bolsa de rollo 15 X 25", "Pza"),
        _s("C.C", "COLIMPSA", "Bolsa de rollo 18 X 25", "Pza"),
        _s("C.C", "COLIMPSA", "Bolsa de rollo 20 X 25", "Pza"),
    ],
    "cocina_caliente": [
        _m(_CC, "TOYO", "Pasta Miso", "Bolsa 1 Kg", 1, 2),
        _m(_CC, "TOYO", "Pasta Ramen", "Paq (5 p - 1 kg)", 6, 12),
        _m(_CC, "Procampo", "Ranch", "Bidón (5.3 Lt)", 0.5, 1),
        _m(_CC, "TOYO", "Tofu extrafirme", "pza (308 gr)", 2, 4),
        _m(_CC, "TOYO", "Wakame", "Bolsa (454 gr)", 1, 2),
        _m(_CC, "TOYO", "Gyozas", "Paq (280 gr)", 3, 7),
        _m(_CC, "VILLAGRANA", "Alitas", "Kg", 8, 18),
        _m(_CC, "Mariscos", "Pulpo 3-4", "Kg", 6, 15, "KOCC"),
        _m(_CC, "Mariscos", "Salmón Fresco Entero", "Pza", 1, 2, "KOCC"),
        _m(_CC, "TOYO", "Surimi", "Kg", 2, 4),
        _m(_CC, "TOYO", "Vinagre de Arroz", "Caja de 20 Lts", 0.1, 1),
        _m(_CC, "CARNE", "Hueso de Cerdo", "Kg", 1.5, 3, "UZU"),
        _m(_CC, "Procampo", "Palillo Kushiage", "Bolsa (100 pza)", 2, 5),
        _m(_CC, "TOYO", "Udón", "Paq 5 pzas (1.250 kg)", 2, 4),
        _m(_RP, "Procampo", "QUESO PHILADELPHIA", "pza (1.9 kg)", 1, 2),
        _m(_RP, "Procampo", "QUESO MASCARPONE", "Pza 400 gr", 2, 5),
        _m(_RP, "Procampo", "Papel Estrella", "Pza", 8, 20),
        _m(_RP, "Procampo", "Harina Hoja de Plata", "Bulto 25 kg", 0.5, 1),
        _m(_RP, "MCS", "Azúcar Invertido - Trimoline", "Kg", 0.2, 1),
    ],
    "sushi": [
        _m(_SU, "TOYO", "Hondashi", "1 Kg", 1, 2),
        _m(_SU, "TOYO", "Kanikama", ".5 kg", 4, 6),
        _m(_SU, "TOYO", "Maeploy Sweet Chili", "pza (3.8 kg)", 0.5, 1),
        _m(_SU, "Procampo", "Miel de abeja", "Bote 5 kg", 0.2, 1),
        _m(_SU, "TOYO", "Mirin", "Bote 1 Lt", 2, 4),
        _m(_SU, "TOYO", "Panko", "Bulto (10kg)", 0.5, 2),
        _m(_SU, "TOYO", "Sake para cocinar", "1 Lt", 2, 4),
        _m(_SU, "Mariscos", "Lomo Saku (parte de la ventresca)", "Kg", 8, 12),
        _m(_SU, "TOYO", "Tobiko", "Kg", 0.5, 1),
        _m(_SU, "Mariscos", "Pulpo 3-4", "Kg", 6, 10),
        _m(_SU, "Mariscos", "Salmón Ahumado", "Kg", 3, 5),
        _m(_SU, "Mariscos", "Salmón Fresco Entero", "pza (5-6 kg)", 2.5, 5),
        _m(_SU, "Procampo", "Vinagre de manzana", "Presentación 4 lts", 2, 4),
        _m(_SU, "Procampo", "Vinagre Blanco", "Presentación 4 lts", 2, 4),
    ],
}

_ALIAS_LISTA = {
    "suministros": "suministros", "suministro": "suministros", "piso": "suministros", "limpieza": "suministros",
    "desechables": "suministros", "cocina_caliente": "cocina_caliente", "cocina caliente": "cocina_caliente",
    "cocina": "cocina_caliente", "cc": "cocina_caliente", "reposteria": "cocina_caliente", "sushi": "sushi",
    "barra": "sushi", "todas": "todas", "todos": "todas", "completo": "todas", "": "todas",
}


# ----------------------------------------------------------------------------------- utilidades
def _norm(t: Any) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9./ -]+", " ", t)).strip()


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    t = str(v).strip().lower().replace(",", ".")
    fr = re.fullmatch(r"(\d+)\s*/\s*(\d+)", t)
    if fr and int(fr.group(2)):
        return int(fr.group(1)) / int(fr.group(2))
    palabras = {"cero": 0, "nada": 0, "medio": 0.5, "media": 0.5, "uno": 1, "una": 1, "dos": 2, "tres": 3,
                "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10}
    if t in palabras:
        return float(palabras[t])
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def _fmt(v: float | None) -> str:
    if v is None:
        return ""
    return ("%.3f" % v)


def _lista(nombre: Any) -> str:
    clave = _ALIAS_LISTA.get(_norm(nombre).replace("-", " ").replace("_", " "), None)
    if clave is None:
        clave = _ALIAS_LISTA.get(_norm(nombre).replace(" ", "_"), None)
    if clave is None:
        raise ValueError("Lista desconocida. Usa: suministros, cocina_caliente, sushi o todas.")
    return clave


def catalogo() -> dict[str, list[dict[str, Any]]]:
    """Catálogo editable en datos\\inventarios\\salvaje-lindavista\\catalogo.json (se crea desde el base)."""
    with _lock:
        try:
            datos = json.loads(CATALOGO.read_text(encoding="utf-8"))
            if isinstance(datos, dict) and all(isinstance(datos.get(k), list) for k in ORDEN):
                return datos
        except (OSError, ValueError):
            pass
        DATOS.mkdir(parents=True, exist_ok=True)
        CATALOGO.write_text(json.dumps(CATALOGO_BASE, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return json.loads(json.dumps(CATALOGO_BASE))


def _guardar_catalogo(cat: dict[str, list[dict[str, Any]]]) -> None:
    with _lock:
        DATOS.mkdir(parents=True, exist_ok=True)
        tmp = CATALOGO.with_suffix(".tmp")
        tmp.write_text(json.dumps(cat, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, CATALOGO)


def paso_pedido(unidad: str) -> float:
    return 0.5 if _norm(unidad) == "kg" else 1.0


def calcular_pedido(minimo: float | None, maximo: float | None, inventario: float | None, unidad: str,
                    regla: str = "minimo") -> float | None:
    """Pedido sugerido. regla «minimo»: solo si inventario <= mínimo; «maximo»: siempre rellena hasta el máximo."""
    if inventario is None or maximo is None:
        return None
    if regla != "maximo" and minimo is not None and inventario > minimo:
        return 0.0
    falta = maximo - inventario
    if falta <= 0:
        return 0.0
    paso = paso_pedido(unidad)
    return round(math.ceil(round(falta / paso, 6)) * paso, 3)


# ----------------------------------------------------------------------------------- conteos
def _partir_texto(texto: str) -> list[tuple[str, str, str]]:
    """«pasta miso 1, ramen 3.5, alitas: 6 kg» → [(area, nombre, cantidad)]. Una coma decimal entre dígitos se respeta."""
    t = re.sub(r"(\d),(\d)", r"\1.\2", str(texto or ""))
    trozos = [x.strip(" -•*\t") for x in re.split(r"[\n;,]+", t) if x.strip(" -•*\t")]
    salida = []
    for tr in trozos:
        area = ""
        m_area = re.match(r"^\s*\[?(piso|mixo|desayunos|c\.?c\.?|sushi|cocina caliente|reposter[ií]a)\]?\s*[:\-]\s*(.+)$", tr, re.I)
        if m_area:
            area, tr = m_area.group(1), m_area.group(2)
        m = re.search(r"(-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?|\b(?:cero|nada|medio|media|uno|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)\b)"
                      r"\s*(?:kg|kilos?|pzas?|piezas?|paq(?:uetes?)?|bolsas?|cajas?|botes?|bultos?|galon(?:es)?|lts?|litros?)?\.?\s*$",
                      tr, re.I)
        if m and tr[:m.start()].strip(" :=-"):
            salida.append((area, tr[:m.start()].strip(" :=-"), m.group(1)))
            continue
        # «3 ramen», «1.5 kg de alitas», «medio bidón de ranch»
        m2 = re.match(r"^\s*(-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?|cero|nada|medio|media|uno|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)\b"
                      r"\s*(?:kg|kilos?|pzas?|piezas?|paq(?:uetes?)?|bolsas?|cajas?|botes?|bultos?|bid[oó]n(?:es)?|galon(?:es)?|lts?|litros?)?"
                      r"\s*(?:de\s+)?(.+)$", tr, re.I)
        if m2 and m2.group(2).strip():
            salida.append((area, m2.group(2).strip(" :=-"), m2.group(1)))
    return salida


def _normalizar_conteos(conteos: Any, conteos_texto: str) -> list[tuple[str, str, Any]]:
    filas: list[tuple[str, str, Any]] = []
    if isinstance(conteos, dict):
        filas += [("", str(k), v) for k, v in conteos.items()]
    elif isinstance(conteos, list):
        for c in conteos:
            if isinstance(c, dict):
                filas.append((str(c.get("area") or ""), str(c.get("insumo") or c.get("nombre") or ""),
                              c.get("inventario", c.get("cantidad"))))
    elif isinstance(conteos, str) and conteos.strip():
        filas += _partir_texto(conteos)
    if conteos_texto:
        filas += _partir_texto(conteos_texto)
    return filas


def _buscar(cat: dict[str, list[dict[str, Any]]], listas: list[str], area: str, nombre: str) -> list[tuple[str, int]]:
    """Devuelve [(lista, índice)] de las filas que coinciden con nombre (y área si se dio)."""
    n = _norm(nombre)
    a = _norm(area).replace(".", "")
    candidatas = [(l, i, f) for l in listas for i, f in enumerate(cat[l])]
    if a:
        filtro = [(l, i, f) for l, i, f in candidatas
                  if _norm(f["area"]).replace(".", "") == a or (a == "cc" and _norm(f["area"]) == "cocina caliente")]
        candidatas = filtro or candidatas
    exactas = [(l, i) for l, i, f in candidatas if _norm(f["insumo"]) == n]
    if exactas:
        return exactas
    contiene = [(l, i) for l, i, f in candidatas if n and (n in _norm(f["insumo"]) or _norm(f["insumo"]) in n)]
    if contiene:
        return contiene
    nombres = {}
    for l, i, f in candidatas:
        nombres.setdefault(_norm(f["insumo"]), []).append((l, i))
    parecido = difflib.get_close_matches(n, list(nombres), n=1, cutoff=0.72)
    return nombres[parecido[0]] if parecido else []


# ----------------------------------------------------------------------------------- documento
def _filas_lista(cat: dict[str, list[dict[str, Any]]], lista: str, valores: dict[tuple[str, int], float],
                 pedidos_manual: dict[tuple[str, int], float], regla: str) -> list[dict[str, Any]]:
    filas = []
    for i, f in enumerate(cat[lista]):
        inv = valores.get((lista, i))
        fila = dict(f, inventario=inv, regla=regla)
        if LISTAS[lista]["tipo"] == "minmax":
            fila["pedido"] = calcular_pedido(f.get("minimo"), f.get("maximo"), inv, f.get("unidad", ""), regla)
        else:
            fila["pedido"] = pedidos_manual.get((lista, i))
        filas.append(fila)
    return filas


_CSS = """
@page { size: %(pagina)s; margin: 10mm; }
* { box-sizing: border-box; }
body { margin: 0; font-family: "Century Gothic", "Segoe UI", Arial, sans-serif; font-size: 9pt; color: #111; }
section { page-break-after: always; }
section:last-child { page-break-after: auto; }
table { width: 100%%; border-collapse: collapse; table-layout: fixed; }
th, td { border: 1px solid #b7b7b7; padding: 4px 5px; vertical-align: middle; word-wrap: break-word; }
.titulo { background: #203864; color: #fff; font-weight: bold; font-size: 13pt; text-align: center; padding: 9px; }
.meta td { border-color: #b7b7b7; height: 18px; }
.meta td.et { text-align: center; width: 18%%; }
thead th { background: #203864; color: #fff; font-weight: bold; text-align: center; font-size: 8pt; padding: 8px 4px; }
td.c { text-align: center; }
td.n { text-align: center; }
td.gris { background: #d9d9d9; text-align: center; }
td.claro { background: #f2f2f2; text-align: center; }
td.pide { background: #f2f2f2; text-align: center; font-weight: bold; color: #9c0006; }
tr { page-break-inside: avoid; }
.pie { margin-top: 6px; font-size: 7.5pt; color: #555; }
"""


def _html(secciones: list[tuple[str, list[dict[str, Any]]]], nombre: str, fecha: str, pagina: str) -> str:
    e = html.escape
    partes = ["<!doctype html><html lang='es-MX'><head><meta charset='utf-8'><title>Inventario %s</title><style>%s</style></head><body>"
              % (e(NEGOCIO), _CSS % {"pagina": pagina})]
    for lista, filas in secciones:
        cfg = LISTAS[lista]
        mm = cfg["tipo"] == "minmax"
        cols = (["ÁREA", "PROVEEDOR", "INSUMO", "UNIDAD", "MÍNIMO", "INVENTARIO", "PEDIDO", "MÁXIMO", "NOTAS"] if mm else
                ["ÁREA", "PROVEEDOR", "NOMBRE DEL INSUMO", "UNIDAD DE MEDIDA", "INVENTARIO", "PEDIDO", "NOTAS"])
        anchos = ([8, 11, 19, 15, 8, 9, 9, 8, 13] if mm else [12, 12, 20, 15, 12, 9, 20])
        partes.append("<section><table><colgroup>%s</colgroup>" % "".join("<col style='width:%d%%'>" % a for a in anchos))
        partes.append("<thead><tr><td class='titulo' colspan='%d'>%s</td></tr>" % (len(cols), e(cfg["titulo"])))
        partes.append("<tr class='meta'><td class='et' colspan='2'>Nombre:</td><td colspan='%d'>%s</td></tr>" % (len(cols) - 2, e(nombre)))
        partes.append("<tr class='meta'><td class='et' colspan='2'>Fecha:</td><td colspan='%d'>%s</td></tr>" % (len(cols) - 2, e(fecha)))
        partes.append("<tr>%s</tr></thead><tbody>" % "".join("<th>%s</th>" % e(c) for c in cols))
        for f in filas:
            ped = f.get("pedido")
            clase_ped = "pide" if ped else "claro"
            celdas = ["<td class='c'>%s</td>" % e(f["area"]), "<td class='c'>%s</td>" % e(f["proveedor"]),
                      "<td>%s</td>" % e(f["insumo"]), "<td>%s</td>" % e(f["unidad"])]
            if mm:
                celdas += ["<td class='gris'>%s</td>" % _fmt(f.get("minimo")), "<td class='claro'>%s</td>" % _fmt(f.get("inventario")),
                           "<td class='%s'>%s</td>" % (clase_ped, _fmt(ped) if ped else ("0" if ped == 0 else "")),
                           "<td class='gris'>%s</td>" % _fmt(f.get("maximo")), "<td class='c'>%s</td>" % e(f.get("notas") or "")]
            else:
                celdas += ["<td class='claro'>%s</td>" % _fmt(f.get("inventario")),
                           "<td class='%s'>%s</td>" % (clase_ped, _fmt(ped) if ped else ""),
                           "<td>%s</td>" % e(f.get("notas") or "")]
            partes.append("<tr>%s</tr>" % "".join(celdas))
        partes.append("</tbody></table>")
        if mm:
            partes.append("<p class='pie'>Pedido sugerido: si el inventario está en el mínimo o debajo, se pide hasta el máximo "
                          "(Kg en múltiplos de 0.5; lo demás en unidades enteras).</p>")
        partes.append("</section>")
    partes.append("</body></html>")
    return "".join(partes)


def _edge() -> str | None:
    for c in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", shutil.which("msedge")):
        if c and Path(c).is_file():
            return c
    return None


def _pdf(html_texto: str, destino: Path) -> str:
    edge = _edge()
    if not edge:
        return "No encontré Microsoft Edge para imprimir el PDF."
    with tempfile.TemporaryDirectory(prefix="matick-inv-") as tmp:
        fuente = Path(tmp) / "inventario.html"
        fuente.write_text(html_texto, encoding="utf-8")
        perfil = Path(tmp) / "perfil"
        cmd = [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
               "--user-data-dir=" + str(perfil), "--print-to-pdf=" + str(destino), fuente.as_uri()]
        try:
            subprocess.run(cmd, capture_output=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            return "Edge no pudo imprimir el PDF: %s" % str(exc)[:200]
    return "" if destino.is_file() and destino.stat().st_size > 1000 else "Edge no generó el PDF."


def _xlsx(secciones: list[tuple[str, list[dict[str, Any]]]], nombre: str, fecha: str, destino: Path) -> str:
    if not PYTHON_XLSX.is_file():
        return "Falta el Python de runtime\\aprendizaje-local (openpyxl) para el Excel."
    spec = {"destino": str(destino), "nombre": nombre, "fecha": fecha, "hojas": [
        {"lista": l, "titulo": LISTAS[l]["titulo"], "hoja": LISTAS[l]["nombre"], "tipo": LISTAS[l]["tipo"], "filas": f}
        for l, f in secciones]}
    try:
        p = subprocess.run([str(PYTHON_XLSX), "-X", "utf8", str(WORKER_XLSX)], input=json.dumps(spec, ensure_ascii=False),
                           capture_output=True, text=True, encoding="utf-8", timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return "No se pudo crear el Excel: %s" % str(exc)[:200]
    if p.returncode != 0 or not destino.is_file():
        return "No se pudo crear el Excel: %s" % (p.stderr or p.stdout or "sin detalle")[-300:]
    return ""


# ----------------------------------------------------------------------------------- acciones
def generar(lista: str = "todas", nombre: str = "", fecha: str = "", conteos: Any = None, conteos_texto: str = "",
            pedidos: Any = None, regla: str = "minimo") -> dict[str, Any]:
    clave = _lista(lista)
    listas = list(ORDEN) if clave == "todas" else [clave]
    cat = catalogo()
    fecha = (fecha or "").strip() or _dt.date.today().strftime("%d/%m/%Y")
    regla = "maximo" if _norm(regla) in {"maximo", "max", "rellenar", "siempre"} else "minimo"

    valores: dict[tuple[str, int], float] = {}
    no_encontrados, ambiguos = [], []
    for area, nom, cant in _normalizar_conteos(conteos, conteos_texto):
        v = _num(cant)
        if v is None or not nom.strip():
            continue
        hits = _buscar(cat, listas, area, nom)
        if not hits:
            no_encontrados.append(nom)
        elif len(hits) > 1 and len({(cat[l][i]["area"], cat[l][i]["insumo"]) for l, i in hits}) > 1:
            ambiguos.append("%s (%s)" % (nom, ", ".join(sorted({cat[l][i]["area"] for l, i in hits}))))
        else:
            for h in hits:
                valores[h] = v
    manual: dict[tuple[str, int], float] = {}
    for area, nom, cant in _normalizar_conteos(pedidos, ""):
        v = _num(cant)
        hits = _buscar(cat, [l for l in listas if LISTAS[l]["tipo"] == "suministros"], area, nom) if v is not None else []
        if len(hits) == 1:
            manual[hits[0]] = v
        elif hits:
            ambiguos.append("pedido de %s" % nom)

    secciones = [(l, _filas_lista(cat, l, valores, manual, regla)) for l in listas]
    marca = _dt.datetime.now().strftime("%Y-%m-%d-%H%M")
    base = "Inventario-Salvaje-Lindavista-%s-%s" % ("Completo" if clave == "todas" else LISTAS[clave]["archivo"], marca)
    SALIDA.mkdir(parents=True, exist_ok=True)
    xlsx, pdf = SALIDA / (base + ".xlsx"), SALIDA / (base + ".pdf")
    vertical = all(LISTAS[l]["tipo"] == "suministros" for l in listas)
    err_x = _xlsx(secciones, nombre, fecha, xlsx)
    err_p = _pdf(_html(secciones, nombre, fecha, "letter portrait" if vertical else "letter landscape"), pdf)

    por_proveedor: dict[str, list[str]] = {}
    sin_contar = 0
    for l, filas in secciones:
        for f in filas:
            if f.get("inventario") is None:
                sin_contar += 1
            if f.get("pedido"):
                cant = _fmt(f["pedido"]).rstrip("0").rstrip(".")
                cuanto = "%s Kg" % cant if _norm(f["unidad"]) == "kg" else "%s × %s" % (cant, f["unidad"])
                por_proveedor.setdefault(f["proveedor"], []).append("%s: %s [%s]" % (f["insumo"], cuanto, f["area"]))
    return {"lista": clave, "xlsx": str(xlsx) if not err_x else "", "pdf": str(pdf) if not err_p else "",
            "errores": [x for x in (err_x, err_p) if x], "contados": len(valores), "sin_contar": sin_contar,
            "no_encontrados": no_encontrados, "ambiguos": ambiguos, "pedido_por_proveedor": por_proveedor,
            "regla": regla, "fecha": fecha}


def texto_catalogo(lista: str = "todas") -> str:
    clave = _lista(lista)
    cat = catalogo()
    lineas = []
    for l in (ORDEN if clave == "todas" else (clave,)):
        lineas.append("== %s (%d insumos) ==" % (LISTAS[l]["nombre"], len(cat[l])))
        for f in cat[l]:
            extra = " · mín %s · máx %s" % (_fmt(f.get("minimo")), _fmt(f.get("maximo"))) if "minimo" in f else ""
            nota = " · %s" % f["notas"] if f.get("notas") else ""
            lineas.append("- [%s] %s · %s · %s%s%s" % (f["area"], f["insumo"], f["proveedor"], f["unidad"], extra, nota))
    return "\n".join(lineas)


def agregar_insumo(lista: str, area: str, proveedor: str, insumo: str, unidad: str,
                   minimo: Any = None, maximo: Any = None, notas: str = "") -> str:
    clave = _lista(lista)
    if clave == "todas":
        raise ValueError("Indica a qué lista va: suministros, cocina_caliente o sushi.")
    if not (str(area).strip() and str(insumo).strip() and str(unidad).strip()):
        raise ValueError("Faltan área, insumo o unidad.")
    cat = catalogo()
    if _buscar(cat, [clave], area, insumo) and any(_norm(cat[clave][i]["insumo"]) == _norm(insumo) and _norm(cat[clave][i]["area"]) == _norm(area)
                                                   for _, i in _buscar(cat, [clave], area, insumo)):
        raise ValueError("Ese insumo ya existe en esa área.")
    fila: dict[str, Any] = {"area": str(area).strip().upper(), "proveedor": str(proveedor or "OTRO").strip(),
                            "insumo": str(insumo).strip(), "unidad": str(unidad).strip(), "notas": str(notas or "").strip()}
    if LISTAS[clave]["tipo"] == "minmax":
        mn, mx = _num(minimo), _num(maximo)
        if mn is None or mx is None or mx < mn:
            raise ValueError("Para Cocina Caliente y Sushi indica mínimo y máximo (máximo ≥ mínimo).")
        fila.update(minimo=mn, maximo=mx)
    cat[clave].append(fila)
    _guardar_catalogo(cat)
    return "Agregué «%s» (%s) a %s." % (fila["insumo"], fila["area"], LISTAS[clave]["nombre"])


def quitar_insumo(lista: str, insumo: str, area: str = "") -> str:
    clave = _lista(lista)
    cat = catalogo()
    listas = list(ORDEN) if clave == "todas" else [clave]
    hits = _buscar(cat, listas, area, insumo)
    if len(hits) != 1:
        raise ValueError("No encontré exactamente un insumo con ese nombre; indica también el área." if hits else "No encontré ese insumo.")
    l, i = hits[0]
    fila = cat[l].pop(i)
    _guardar_catalogo(cat)
    return "Quité «%s» (%s) de %s." % (fila["insumo"], fila["area"], LISTAS[l]["nombre"])


def resumen(r: dict[str, Any], puerto: int = 8787) -> str:
    partes = []
    if r.get("xlsx"):
        partes.append("Excel: %s (ver: http://127.0.0.1:%d/app/excel/ver/%s)" % (r["xlsx"], puerto, Path(r["xlsx"]).name))
    if r.get("pdf"):
        partes.append("PDF para imprimir: %s" % r["pdf"])
    for e in r.get("errores") or []:
        partes.append("Aviso: " + e)
    partes.append("Insumos contados: %d · sin contar: %d · fecha %s." % (r["contados"], r["sin_contar"], r["fecha"]))
    if r.get("pedido_por_proveedor"):
        partes.append("PEDIDO SUGERIDO POR PROVEEDOR (regla: %s):" % ("hasta el máximo si está en el mínimo o debajo"
                                                                    if r["regla"] == "minimo" else "rellenar siempre hasta el máximo"))
        for prov, items in sorted(r["pedido_por_proveedor"].items(), key=lambda x: x[0].lower()):
            partes.append("- %s: %s" % (prov, "; ".join(items)))
    elif r["contados"]:
        partes.append("Con estos conteos no hace falta pedir nada.")
    else:
        partes.append("Formato en blanco listo para imprimir y llenar a mano.")
    if r.get("no_encontrados"):
        partes.append("No reconocí: %s. Revisa el nombre o agrégalo al catálogo." % ", ".join(r["no_encontrados"]))
    if r.get("ambiguos"):
        partes.append("Ambiguo (existe en varias áreas, dime cuál): %s." % "; ".join(r["ambiguos"]))
    return "\n".join(partes)


HERRAMIENTA = {"type": "function", "function": {
    "name": "inventario_salvaje",
    "description": ("Inventarios de Salvaje Lindavista (restaurante): hace el Excel y el PDF con el formato del restaurante "
                    "(Suministros de piso, Cocina Caliente con Repostería, y Sushi) y calcula el pedido por proveedor. "
                    "accion=generar con los conteos (o sin conteos = formato en blanco para imprimir); accion=catalogo para ver insumos, "
                    "proveedores, unidades, mínimos y máximos; agregar_insumo / quitar_insumo para cambiar el catálogo."),
    "parameters": {"type": "object", "properties": {
        "accion": {"type": "string", "enum": ["generar", "catalogo", "agregar_insumo", "quitar_insumo"]},
        "lista": {"type": "string", "enum": ["suministros", "cocina_caliente", "sushi", "todas"],
                  "description": "Qué inventario. Repostería va dentro de cocina_caliente."},
        "conteos_texto": {"type": "string", "description": "Lo que se contó, tal cual lo dijo la persona: «pasta miso 1, ramen 3, alitas 5.5». "
                                                           "Para insumos repetidos en varias áreas antepón el área: «C.C: egapack 2»."},
        "pedidos_texto": {"type": "string", "description": "Solo Suministros: cuánto pedir de cada insumo («escobas 2, cloro 1»)."},
        "nombre": {"type": "string", "description": "Quién hizo el inventario."},
        "fecha": {"type": "string", "description": "Fecha del inventario (dd/mm/aaaa); vacío = hoy."},
        "regla": {"type": "string", "enum": ["minimo", "maximo"], "description": "minimo (predeterminada): pide hasta el máximo solo lo que está en el mínimo o debajo."},
        "area": {"type": "string"}, "proveedor": {"type": "string"}, "insumo": {"type": "string"},
        "unidad": {"type": "string"}, "minimo": {"type": "number"}, "maximo": {"type": "number"}, "notas": {"type": "string"}},
        "required": ["accion"]}}}


def ejecutar(a: dict[str, Any], puerto: int = 8787) -> str:
    a = a if isinstance(a, dict) else {}
    accion = str(a.get("accion") or "generar")
    if accion == "catalogo":
        return texto_catalogo(str(a.get("lista") or "todas"))
    if accion == "agregar_insumo":
        return agregar_insumo(str(a.get("lista") or ""), str(a.get("area") or ""), str(a.get("proveedor") or ""),
                              str(a.get("insumo") or ""), str(a.get("unidad") or ""), a.get("minimo"), a.get("maximo"),
                              str(a.get("notas") or ""))
    if accion == "quitar_insumo":
        return quitar_insumo(str(a.get("lista") or "todas"), str(a.get("insumo") or ""), str(a.get("area") or ""))
    if accion == "generar":
        r = generar(str(a.get("lista") or "todas"), str(a.get("nombre") or ""), str(a.get("fecha") or ""),
                    a.get("conteos"), str(a.get("conteos_texto") or ""), a.get("pedidos_texto") or a.get("pedidos"),
                    str(a.get("regla") or "minimo"))
        return resumen(r, puerto)
    raise ValueError("Acción desconocida: usa generar, catalogo, agregar_insumo o quitar_insumo.")
