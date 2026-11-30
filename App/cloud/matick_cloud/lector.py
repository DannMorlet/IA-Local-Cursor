"""Extracción de texto de archivos (solo biblioteca estándar): texto plano, código, DOCX, XLSX y PDF con texto."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
import zlib

TEXTO_EXT = {"txt", "md", "csv", "log", "json", "jsonl", "py", "pyw", "js", "ts", "cs", "cpp", "c", "h", "java", "go", "rs", "html",
             "htm", "css", "xml", "yaml", "yml", "ini", "toml", "sql", "ps1", "bat", "cmd", "sh", "rtf", "tsv", "cfg", "conf", "tex", "srt"}
DOC_EXT = {"docx", "xlsx", "pdf"}
# Caracteres que se indexan por archivo: lo "máquina" (json, logs, csv) pesa mucho y casi nunca se busca por contenido.
LIMITE_EXT = {"json": 15000, "jsonl": 8000, "log": 8000, "csv": 15000, "tsv": 15000, "xml": 15000, "srt": 20000,
              "md": 80000, "txt": 80000, "docx": 60000, "xlsx": 40000, "pdf": 60000}
LIMITE_DEFECTO = 20000


def texto_docx(ruta: str) -> str:
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "", xml))


def texto_xlsx(ruta: str) -> str:
    with zipfile.ZipFile(ruta) as z:
        names = z.namelist()
        strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            shared = ET.fromstring(z.read("xl/sharedStrings.xml"))
            strings = [
                "".join(node.text or "" for node in item.iter() if node.tag.rsplit("}", 1)[-1] == "t")
                for item in shared.iter() if item.tag.rsplit("}", 1)[-1] == "si"
            ]
        sheets = sorted(
            (name for name in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)),
            key=lambda name: int(re.search(r"sheet(\d+)\.xml$", name).group(1)),
        )
        rows: list[str] = []
        cells_read = 0
        for sheet in sheets:
            root = ET.fromstring(z.read(sheet))
            for row in (node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "row"):
                values: list[str] = []
                for cell in (node for node in row if node.tag.rsplit("}", 1)[-1] == "c"):
                    kind = cell.attrib.get("t")
                    if kind == "inlineStr":
                        value = "".join(node.text or "" for node in cell.iter()
                                        if node.tag.rsplit("}", 1)[-1] == "t")
                    else:
                        node = next((child for child in cell if child.tag.rsplit("}", 1)[-1] == "v"), None)
                        value = node.text or "" if node is not None else ""
                        if kind == "s" and value:
                            try:
                                value = strings[int(value)]
                            except (IndexError, ValueError):
                                value = ""
                    if value:
                        values.append(value)
                        cells_read += 1
                        if cells_read >= 5000:
                            break
                if values:
                    rows.append(" ".join(values))
                if cells_read >= 5000:
                    break
            if cells_read >= 5000:
                break
    return "\n".join(rows)


_ESCAPES = {b"n": b"\n", b"r": b"", b"t": b" ", b"b": b"", b"f": b"", b"(": b"(", b")": b")", b"\\": b"\\"}


def texto_pdf(datos: bytes, limite: int, segundos: float = 1.5) -> str:
    """Extracción básica (PDF con texto, sin OCR). Con fuentes especiales puede salir parcial o vacío.
    Acotada: solo flujos comprimidos pequeños que no sean imágenes, y se detiene al juntar suficiente texto o al agotar el tiempo."""
    import time as _t
    fin = _t.perf_counter() + segundos
    piezas: list[str] = []
    total = 0
    pos = 0
    revisados = 0
    while total < limite * 2 and revisados < 400 and _t.perf_counter() < fin:
        i = datos.find(b"stream", pos)
        if i == -1:
            break
        ini = i + 6
        if datos[ini:ini + 2] == b"\r\n":
            ini += 2
        elif datos[ini:ini + 1] == b"\n":
            ini += 1
        j = datos.find(b"endstream", ini)
        if j == -1:
            break
        pos = j + 9
        revisados += 1
        cabecera = datos[max(0, i - 300):i]
        if b"/Image" in cabecera or b"/DCTDecode" in cabecera or b"/JPXDecode" in cabecera or j - ini > 600_000:
            continue
        blob = datos[ini:j]
        try:
            blob = zlib.decompress(blob)
        except Exception:  # noqa: BLE001
            if b"/FlateDecode" in cabecera:
                continue
        if b"BT" not in blob[:200000]:
            continue
        for seg in re.finditer(rb"\((?:\\.|[^\\)])*\)\s*Tj|\[(?:.|\n)*?\]\s*TJ", blob):
            for s_ in re.findall(rb"\(((?:\\.|[^\\)])*)\)", seg.group(0)):
                s_ = re.sub(rb"\\([nrtbf()\\])", lambda x: _ESCAPES[x.group(1)], s_)
                s_ = re.sub(rb"\\([0-7]{1,3})", lambda x: bytes([int(x.group(1), 8) & 255]), s_)
                t = s_.decode("latin-1")
                piezas.append(t)
                total += len(t)
            piezas.append(" ")
    return re.sub(r"[ \t]{2,}", " ", "".join(piezas))


def extraer(ruta: str, ext: str, tam: int, limite: int = 200_000) -> str:
    """Texto legible del archivo o '' si no aplica. Lanza OSError/zipfile.BadZipFile si no se puede abrir."""
    if ext in TEXTO_EXT:
        with open(ruta, "rb") as f:
            datos = f.read(min(tam, limite * 2))
        if b"\x00" in datos[:2048]:
            return ""
        return datos.decode("utf-8", "replace")[:limite]
    if ext == "docx":
        return texto_docx(ruta)[:limite]
    if ext == "xlsx":
        return texto_xlsx(ruta)[:limite]
    if ext == "pdf":
        with open(ruta, "rb") as f:
            return texto_pdf(f.read(min(tam, 12 << 20)), limite)[:limite]
    return ""


# Credenciales y secretos: no se leen ni se indexan.
PROTEGIDO = re.compile(
    r"(^|[\\/])(\.env(\..*)?|id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|\.git-credentials|\.npmrc|\.pypirc|login data|cookies|web data|"
    r"wallet\.dat|credentials(\.json)?|[^\\/]*\.(pem|key|pfx|p12|ppk|kdbx|keystore|jks)|[^\\/]*(password|passwd|contrase[nñ]a|secret|"
    r"token|apikey|api_key)[^\\/]*\.(txt|json|ya?ml|ini|env|cfg|conf|csv|xml|db|sqlite3?))$", re.I)
ATTR_NUBE = 0x1000 | 0x400000 | 0x40000   # OFFLINE | RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN (archivos aún en la nube)
