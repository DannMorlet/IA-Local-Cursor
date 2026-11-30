"""Herramientas de diagnóstico de solo lectura para Matick Studio LM.

No ejecuta el contenido inspeccionado. Limita recorridos, tamaños y tiempos,
rechaza rutas de red y evita seguir enlaces simbólicos.
"""
from __future__ import annotations

import ast
import csv
import difflib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
_EXT_CODIGO = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".cs", ".java", ".kt", ".go", ".rs", ".cpp", ".h", ".sql", ".ps1", ".json", ".toml", ".yaml", ".yml"}
_OMITIR = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", ".mypy_cache", ".pytest_cache"}
_SECRET_PARTS = {".ssh", ".gnupg", "secrets", "credentials", "credential", "private_keys"}
_SECRET_FILES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "id_ecdsa", "known_hosts", "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml", "token.json", "auth.json", "cookies.txt", ".npmrc", ".netrc", ".pypirc"}
_SECRET_RE = re.compile(r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|authorization|bearer)\s*([:=])\s*((?:bearer|basic)\s+[^\s,;]+|[^\s,;]+)")
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9._~+/-]+=*)")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _tool(nombre: str, descripcion: str, propiedades: dict[str, Any], requeridos: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": nombre, "description": descripcion,
            "parameters": {"type": "object", "properties": propiedades, "required": requeridos}}}


def _archivo_protegido(p: Path) -> bool:
    nombre = p.name.casefold()
    if any(x.casefold() in _SECRET_PARTS for x in p.parts) or nombre in _SECRET_FILES or nombre.startswith(".env"):
        return True
    ext = p.suffix.casefold()
    return ext in {".pem", ".key", ".p12", ".pfx", ".kdbx"} or bool(
        re.search(r"(?:^|[._-])(secret|credentials?|tokens?|api[_-]?keys?|private[_-]?keys?|auth)(?:[._-]|$)", p.stem, re.I)
        and ext in {".json", ".txt", ".yaml", ".yml", ".toml", ".ini", ".env"}
    )


_RUTA = {"type": "string", "description": "Ruta local existente; no acepta rutas de red ni archivos secretos."}
_CONSULTA = {"type": "string", "description": "Texto o símbolo que quieres localizar."}
TOOLS = [
    _tool("calidad_auditar_habilidades", "Compara las habilidades válidas en disco con su manifiesto y señala faltantes o duplicados.", {}, []),
    _tool("calidad_resumir_proyecto", "Resume archivos y extensiones de una carpeta sin seguir enlaces ni entrar a dependencias grandes.", {"ruta": _RUTA, "max_archivos": {"type": "integer", "minimum": 100, "maximum": 5000}}, ["ruta"]),
    _tool("calidad_buscar_archivos", "Busca nombres de archivo dentro de una carpeta con límites de recorrido.", {"ruta": _RUTA, "consulta": _CONSULTA, "max_resultados": {"type": "integer", "minimum": 1, "maximum": 50}}, ["ruta", "consulta"]),
    _tool("calidad_buscar_definiciones", "Busca definiciones de clases, funciones y tipos en código; solo lee texto.", {"ruta": _RUTA, "simbolo": _CONSULTA, "max_resultados": {"type": "integer", "minimum": 1, "maximum": 80}}, ["ruta", "simbolo"]),
    _tool("calidad_buscar_referencias", "Encuentra referencias a un símbolo en archivos de código de una carpeta.", {"ruta": _RUTA, "simbolo": _CONSULTA, "max_resultados": {"type": "integer", "minimum": 1, "maximum": 80}}, ["ruta", "simbolo"]),
    _tool("calidad_validar_json", "Valida la sintaxis de un archivo JSON y muestra la ubicación del error.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_validar_toml", "Valida la sintaxis de un archivo TOML sin ejecutarlo.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_validar_python", "Comprueba sintaxis Python con AST; no importa ni ejecuta el archivo.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_validar_javascript", "Comprueba sintaxis JavaScript con node --check, sin ejecutar el archivo.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_validar_enlaces_markdown", "Comprueba enlaces relativos de un Markdown en disco sin abrir sitios web.", {"ruta": _RUTA, "max_enlaces": {"type": "integer", "minimum": 1, "maximum": 200}}, ["ruta"]),
    _tool("calidad_resumir_markdown", "Extrae títulos y enlaces de un Markdown para navegar documentos largos.", {"ruta": _RUTA, "max_titulos": {"type": "integer", "minimum": 1, "maximum": 100}}, ["ruta"]),
    _tool("calidad_analizar_csv", "Resume encabezados, filas y muestra de un CSV local acotado.", {"ruta": _RUTA, "muestra": {"type": "integer", "minimum": 1, "maximum": 10}}, ["ruta"]),
    _tool("calidad_sqlite_esquema", "Inspecciona tablas y vistas de SQLite en modo solo lectura.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_sqlite_consulta", "Ejecuta una consulta SELECT limitada sobre SQLite en modo solo lectura.", {"ruta": _RUTA, "consulta": {"type": "string", "description": "Una sola consulta SELECT o WITH ... SELECT, máximo 4,000 caracteres."}, "max_filas": {"type": "integer", "minimum": 1, "maximum": 200}}, ["ruta", "consulta"]),
    _tool("calidad_resumir_log", "Resume errores recientes de un log y oculta valores que parezcan claves o contraseñas.", {"ruta": _RUTA, "max_lineas": {"type": "integer", "minimum": 1, "maximum": 100}}, ["ruta"]),
    _tool("calidad_diff_texto", "Compara dos textos y devuelve un diff unificado, sin escribir archivos.", {"antes": {"type": "string"}, "despues": {"type": "string"}, "etiqueta": {"type": "string"}}, ["antes", "despues"]),
    _tool("calidad_sha256", "Calcula SHA-256 de un archivo local de hasta 256 MB.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_buscar_duplicados", "Busca duplicados exactos por tamaño y SHA-256 dentro de una carpeta acotada.", {"ruta": _RUTA, "max_archivos": {"type": "integer", "minimum": 100, "maximum": 2000}}, ["ruta"]),
    _tool("calidad_metadatos_imagen", "Lee formato y dimensiones de una imagen sin generar una vista previa.", {"ruta": _RUTA}, ["ruta"]),
    _tool("calidad_metadatos_video", "Lee metadatos técnicos con ffprobe si está instalado; no modifica el video.", {"ruta": _RUTA}, ["ruta"]),
]
NOMBRES = frozenset(t["function"]["name"] for t in TOOLS)


def _ruta(valor: Any, *, carpeta: bool | None = None, max_bytes: int | None = None) -> Path:
    texto = os.path.expandvars(str(valor or "").strip().strip('"'))
    if not texto:
        raise ValueError("Indica una ruta local.")
    if texto.startswith(("\\\\", "//", "\\?\\", "\\.\\")):
        raise ValueError("No se aceptan rutas UNC ni dispositivos.")
    lexical = Path(os.path.abspath(texto))
    cursor = Path(lexical.anchor)
    for parte in lexical.parts[1:]:
        cursor = cursor / parte
        try:
            if cursor.is_symlink() or (getattr(cursor, "is_junction", lambda: False)()):
                raise ValueError("No se siguen enlaces simbólicos ni uniones.")
        except OSError:
            pass
    p = lexical.resolve(strict=True)
    if _archivo_protegido(p):
        raise ValueError("La ruta parece contener credenciales; no la leo.")
    if carpeta is True and not p.is_dir():
        raise ValueError("La ruta debe ser una carpeta.")
    if carpeta is False and not p.is_file():
        raise ValueError("La ruta debe ser un archivo.")
    if max_bytes is not None and p.is_file() and p.stat().st_size > max_bytes:
        raise ValueError("El archivo excede el límite de lectura (%d MB)." % max(1, max_bytes // (1 << 20)))
    return p


def _walk(root: Path, max_files: int = 2000, max_depth: int = 8):
    count = 0
    for base, dirs, files in os.walk(root, topdown=True, followlinks=False):
        bp = Path(base)
        depth = len(bp.relative_to(root).parts)
        dirs[:] = sorted(d for d in dirs if d.casefold() not in _OMITIR | _SECRET_PARTS and not (bp / d).is_symlink()
                         and not getattr((bp / d), "is_junction", lambda: False)()) if depth < max_depth else []
        for name in sorted(files):
            p = bp / name
            if p.is_symlink() or getattr(p, "is_junction", lambda: False)():
                continue
            if _archivo_protegido(p):
                continue
            yield p
            count += 1
            if count >= max_files:
                return


def _texto(p: Path, limite: int = 2 << 20) -> str:
    if p.stat().st_size > limite:
        raise ValueError("El archivo supera el límite de lectura.")
    datos = p.read_bytes()
    if len(datos) > limite:  # cambia entre stat y lectura
        raise ValueError("El archivo supera el límite de lectura.")
    try:
        return datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        return datos.decode("cp1252", "replace")


def _limite(a: dict[str, Any], clave: str, defecto: int, maximo: int) -> int:
    try:
        n = int(a.get(clave, defecto))
    except (TypeError, ValueError):
        n = defecto
    return max(1, min(n, maximo))


def _buscar(ruta: Any, patron: str, *, definiciones: bool, max_resultados: int = 40) -> str:
    root = _ruta(ruta, carpeta=True)
    patron = str(patron or "").strip()[:120]
    if not patron:
        raise ValueError("Indica un símbolo para buscar.")
    rx = re.compile(r"\b(?:async\s+def|def|class|function|interface|type|enum|struct|record|const|let|var)\s+" + re.escape(patron) + r"\b") if definiciones else re.compile(r"\b" + re.escape(patron) + r"\b")
    salida: list[str] = []
    revisados = 0
    for p in _walk(root, max_files=2000):
        if p.suffix.casefold() not in _EXT_CODIGO or p.stat().st_size > (2 << 20):
            continue
        revisados += 1
        try:
            for i, linea in enumerate(_texto(p).splitlines(), 1):
                if rx.search(linea):
                    salida.append(f"{p.relative_to(root)}:{i}: {linea.strip()[:220]}")
                    if len(salida) >= max_resultados:
                        return f"Encontré {len(salida)} coincidencias (límite alcanzado; {revisados} archivos revisados):\n" + "\n".join(salida)
        except (OSError, UnicodeError, ValueError):
            continue
    return (f"{len(salida)} coincidencias en {revisados} archivos:\n" + "\n".join(salida)) if salida else f"No hubo coincidencias en {revisados} archivos."


def _auditar_habilidades() -> str:
    base = RAIZ / "Skills" / "Activas"
    man = RAIZ / "Skills" / "manifest.json"
    data = json.loads(man.read_text(encoding="utf-8"))
    entradas = data.get("active_skills") or []
    registradas = {str(x.get("name") or "") for x in entradas if isinstance(x, dict)}
    carpetas: dict[str, str] = {}
    rutas_por_nombre: dict[str, list[str]] = defaultdict(list)
    sin_frontmatter: list[str] = []
    for f in sorted(base.glob("*/SKILL.md")):
        txt = f.read_text(encoding="utf-8-sig")[:8000]
        m = re.match(r"\A---\s*\n(.*?)\n---", txt, re.S)
        nombre = re.search(r"(?m)^name:\s*([a-z0-9][a-z0-9-]{1,62})\s*$", m.group(1)) if m else None
        desc = re.search(r"(?m)^description:\s*(.+?)\s*$", m.group(1)) if m else None
        if not nombre or not desc:
            sin_frontmatter.append(str(f.relative_to(RAIZ)))
            continue
        skill_nombre = nombre.group(1)
        carpetas[skill_nombre] = desc.group(1).strip().strip('"\'')
        rutas_por_nombre[skill_nombre].append(str(f.parent.relative_to(RAIZ)))
    faltan = sorted(set(carpetas) - registradas)
    sobran = sorted(registradas - set(carpetas))
    conteo_manifiesto = Counter(str(x.get("name") or "") for x in entradas if isinstance(x, dict))
    duplicados = sorted(n for n, c in conteo_manifiesto.items() if c > 1)
    duplicados_disco = sorted(n for n, rutas in rutas_por_nombre.items() if len(rutas) > 1)
    detalle_duplicados = []
    for n in sorted(set(duplicados) | set(duplicados_disco)):
        partes = []
        if n in duplicados_disco:
            partes.append("carpetas: " + ", ".join(rutas_por_nombre[n]))
        if conteo_manifiesto[n] > 1:
            partes.append(f"manifiesto: {conteo_manifiesto[n]} entradas")
        detalle_duplicados.append(f"{n} ({'; '.join(partes)})")
    return (f"Habilidades activas válidas: {len(carpetas)}; manifiesto: {len(entradas)}.\n"
            f"Faltan en manifiesto: {', '.join(faltan) or 'ninguna'}.\n"
            f"Ya no existen en disco: {', '.join(sobran) or 'ninguna'}.\n"
            f"Duplicadas: {'; '.join(detalle_duplicados) or 'ninguna'}.\n"
            f"Sin frontmatter válido: {', '.join(sin_frontmatter) or 'ninguna' }.")


def _resumir_proyecto(a: dict[str, Any]) -> str:
    root = _ruta(a.get("ruta"), carpeta=True)
    limite = _limite(a, "max_archivos", 2000, 5000)
    exts: Counter[str] = Counter()
    total = 0
    bytes_total = 0
    for p in _walk(root, max_files=limite):
        try:
            st = p.stat()
            total += 1
            bytes_total += st.st_size
            exts[(p.suffix.lower() or "(sin extensión)")] += 1
        except OSError:
            continue
    mayor = ", ".join(f"{e}: {n}" for e, n in exts.most_common(15)) or "sin archivos"
    return f"{root}: {total} archivos inspeccionados, {bytes_total / 1048576:.1f} MB. Extensiones: {mayor}. El recorrido tiene un máximo de {limite} archivos y no entra en carpetas de dependencias."


def _buscar_archivos(a: dict[str, Any]) -> str:
    root = _ruta(a.get("ruta"), carpeta=True)
    q = str(a.get("consulta") or "").strip().casefold()
    if not q:
        raise ValueError("Indica parte del nombre.")
    maxr = _limite(a, "max_resultados", 30, 50)
    hits = [str(p.relative_to(root)) for p in _walk(root, max_files=5000) if q in p.name.casefold()]
    return "\n".join(hits[:maxr]) if hits else "No encontré nombres coincidentes en el recorrido acotado."


def _markdown_enlaces(p: Path, maxr: int) -> str:
    text = _texto(p, 2 << 20)
    rx = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
    missing: list[str] = []
    checked = 0
    for raw in rx.findall(text):
        dest = raw.strip().strip("<>").split("#", 1)[0].split("?", 1)[0]
        if not dest or re.match(r"(?i)^(https?://|mailto:|data:|tel:|#)", dest):
            continue
        checked += 1
        try:
            target = (p.parent / dest.replace("/", os.sep)).resolve(strict=False)
            if not target.exists():
                missing.append(dest[:180])
        except (OSError, ValueError):
            missing.append(dest[:180])
        if checked >= maxr:
            break
    return f"Revisé {checked} enlaces relativos; {len(missing)} faltantes.\n" + "\n".join(missing[:maxr] or ["Todos los enlaces locales revisados existen."])


def _sqlite(ruta: Any) -> tuple[sqlite3.Connection, Path]:
    p = _ruta(ruta, carpeta=False, max_bytes=512 << 20)
    if p.suffix.casefold() not in {".db", ".sqlite", ".sqlite3"}:
        raise ValueError("La ruta no tiene extensión SQLite reconocida.")
    uri = "file:" + quote(p.as_posix(), safe="/:\\") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=0.25)
    con.execute("PRAGMA query_only=ON")
    con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1 << 20)
    con.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 5000)
    con.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50)
    return con, p


def _sqlite_consulta(a: dict[str, Any]) -> str:
    sql = str(a.get("consulta") or "").strip()
    if len(sql) > 4000 or not re.match(r"(?is)^(select|with)\b", sql):
        raise ValueError("Solo se permite una consulta SELECT o WITH ... SELECT de hasta 4,000 caracteres.")
    maxr = _limite(a, "max_filas", 50, 200)
    con, _ = _sqlite(a.get("ruta"))
    fin = time.monotonic() + 2.0
    peligrosas = {"load_extension", "writefile", "readfile"}
    permitidas = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", -1)}
    def autorizar(op, _uno, segundo, _db, _origen):
        if op not in permitidas:
            return sqlite3.SQLITE_DENY
        if op == sqlite3.SQLITE_FUNCTION and str(segundo or _uno or "").casefold() in peligrosas:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    con.set_authorizer(autorizar)
    con.set_progress_handler(lambda: 1 if time.monotonic() > fin else 0, 1000)
    try:
        cur = con.execute(sql)
        columnas = [d[0] for d in cur.description or []]
        filas = cur.fetchmany(maxr + 1)
        trunc = len(filas) > maxr
        filas = filas[:maxr]
        return json.dumps({"columnas": columnas, "filas": filas, "truncado": trunc}, ensure_ascii=False, default=str)[:24000]
    except sqlite3.OperationalError as exc:
        raise ValueError("Consulta bloqueada o excedió 2 s: " + str(exc)[:180]) from None
    finally:
        con.close()


def _resumir_log(a: dict[str, Any]) -> str:
    p = _ruta(a.get("ruta"), carpeta=False, max_bytes=5 << 20)
    lineas = _texto(p, 5 << 20).splitlines()[-20000:]
    maxr = _limite(a, "max_lineas", 30, 100)
    err = [x for x in lineas if re.search(r"(?i)\b(error|exception|traceback|fatal|failed|fall[oó]|error)\b", x)]
    def ocultar(linea: str) -> str:
        linea = _SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + "[OCULTO]", linea)
        linea = _BEARER_RE.sub(lambda m: m.group(1) + " [OCULTO]", linea)
        return linea[:500]
    redactadas = [ocultar(x) for x in err[-maxr:]]
    return f"{len(lineas)} líneas recientes leídas; {len(err)} parecen errores. Valores sensibles se ocultan.\n" + "\n".join(redactadas or ["No encontré errores reconocibles."])


def llamar(nombre: str, a: dict[str, Any] | None = None) -> dict[str, Any]:
    a = a if isinstance(a, dict) else {}
    try:
        if nombre == "calidad_auditar_habilidades":
            texto = _auditar_habilidades()
        elif nombre == "calidad_resumir_proyecto":
            texto = _resumir_proyecto(a)
        elif nombre == "calidad_buscar_archivos":
            texto = _buscar_archivos(a)
        elif nombre in {"calidad_buscar_definiciones", "calidad_buscar_referencias"}:
            texto = _buscar(a.get("ruta"), str(a.get("simbolo") or ""), definiciones=nombre.endswith("definiciones"), max_resultados=_limite(a, "max_resultados", 40, 80))
        elif nombre in {"calidad_validar_json", "calidad_validar_toml", "calidad_validar_python", "calidad_validar_javascript"}:
            p = _ruta(a.get("ruta"), carpeta=False, max_bytes=2 << 20)
            if nombre == "calidad_validar_json":
                try:
                    json.loads(_texto(p))
                except json.JSONDecodeError as exc:
                    raise ValueError(f"JSON inválido en línea {exc.lineno}, columna {exc.colno}: {exc.msg}") from None
                texto = "JSON válido."
            elif nombre == "calidad_validar_toml":
                try:
                    tomllib.loads(_texto(p))
                except tomllib.TOMLDecodeError as exc:
                    raise ValueError("TOML inválido: " + str(exc)[:220]) from None
                texto = "TOML válido."
            elif nombre == "calidad_validar_python":
                try:
                    ast.parse(_texto(p), filename=str(p))
                except SyntaxError as exc:
                    raise ValueError(f"Python inválido en línea {exc.lineno}, columna {exc.offset}: {exc.msg}") from None
                texto = "Sintaxis Python válida; el archivo no se ejecutó."
            else:
                node = shutil.which("node")
                if not node:
                    raise ValueError("Node.js no está instalado; no puedo validar JavaScript.")
                try:
                    r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, timeout=8, shell=False, creationflags=_NO_WINDOW)
                except subprocess.TimeoutExpired:
                    raise ValueError("Node.js excedió el límite de 8 segundos.") from None
                if r.returncode:
                    raise ValueError("JavaScript inválido: " + (r.stderr or r.stdout).strip()[:300])
                texto = "Sintaxis JavaScript válida; node --check no ejecutó el archivo."
        elif nombre == "calidad_validar_enlaces_markdown":
            p = _ruta(a.get("ruta"), carpeta=False, max_bytes=2 << 20)
            texto = _markdown_enlaces(p, _limite(a, "max_enlaces", 100, 200))
        elif nombre == "calidad_resumir_markdown":
            p = _ruta(a.get("ruta"), carpeta=False, max_bytes=2 << 20)
            lines = _texto(p).splitlines()
            headings = [(i, re.sub(r"^\s{0,3}#{1,6}\s+", "", line).strip()) for i, line in enumerate(lines, 1) if re.match(r"^\s{0,3}#{1,6}\s+", line)]
            links = re.findall(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)", "\n".join(lines))
            maxh = _limite(a, "max_titulos", 50, 100)
            return _ok(f"{len(headings)} títulos, {len(links)} enlaces.\n" + "\n".join(f"L{i}: {h[:180]}" for i, h in headings[:maxh]))
        elif nombre == "calidad_analizar_csv":
            p = _ruta(a.get("ruta"), carpeta=False, max_bytes=5 << 20)
            text = _texto(p, 5 << 20)
            sample = text[:4096]
            try:
                dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                dialect = csv.excel
            reader = csv.reader(text.splitlines(), dialect)
            rows = list(reader)
            headers = rows[0] if rows else []
            muestra = rows[1:1 + _limite(a, "muestra", 5, 10)]
            irregular = sum(1 for row in rows[1:] if len(row) != len(headers))
            texto = json.dumps({"filas_datos": max(0, len(rows) - 1), "columnas": headers, "muestra": muestra, "filas_con_columnas_irregulares": irregular, "se_leyeron_maximo_bytes": 5 << 20}, ensure_ascii=False)[:16000]
        elif nombre == "calidad_sqlite_esquema":
            con, _ = _sqlite(a.get("ruta"))
            try:
                rows = con.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE type IN ('table','view','index') ORDER BY type,name LIMIT 200").fetchall()
                texto = json.dumps(rows, ensure_ascii=False)[:22000]
            finally:
                con.close()
        elif nombre == "calidad_sqlite_consulta":
            texto = _sqlite_consulta(a)
        elif nombre == "calidad_resumir_log":
            texto = _resumir_log(a)
        elif nombre == "calidad_diff_texto":
            antes, despues = str(a.get("antes") or ""), str(a.get("despues") or "")
            if len(antes) > 20000 or len(despues) > 20000:
                raise ValueError("Cada texto debe tener máximo 20,000 caracteres.")
            etiqueta = str(a.get("etiqueta") or "texto")[:80]
            lines = list(difflib.unified_diff(antes.splitlines(), despues.splitlines(), fromfile=etiqueta + " antes", tofile=etiqueta + " después", lineterm=""))
            texto = "\n".join(lines[:600])[:20000] or "Los textos son iguales."
        elif nombre == "calidad_sha256":
            p = _ruta(a.get("ruta"), carpeta=False, max_bytes=256 << 20)
            h = hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            texto = f"SHA-256 {h.hexdigest()} · {p.stat().st_size} bytes · {p.name}"
        elif nombre == "calidad_buscar_duplicados":
            root = _ruta(a.get("ruta"), carpeta=True)
            maxf = _limite(a, "max_archivos", 1000, 2000)
            por_tamano: dict[int, list[Path]] = defaultdict(list)
            for p in _walk(root, max_files=maxf):
                try:
                    por_tamano[p.stat().st_size].append(p)
                except OSError:
                    continue
            groups: dict[str, list[Path]] = defaultdict(list)
            bytes_hash = 0
            for size, paths in por_tamano.items():
                if len(paths) < 2:
                    continue
                if size > (128 << 20) or bytes_hash + size * len(paths) > (1 << 30):
                    continue
                for p in paths:
                    h = hashlib.sha256()
                    with p.open("rb") as f:
                        for chunk in iter(lambda: f.read(1 << 20), b""):
                            h.update(chunk)
                    bytes_hash += size
                    groups[h.hexdigest()].append(p)
            dupes = [ps for ps in groups.values() if len(ps) > 1]
            texto = "\n\n".join("Duplicado exacto (%d bytes):\n%s" % (ps[0].stat().st_size, "\n".join(str(x.relative_to(root)) for x in ps[:10])) for ps in dupes[:30]) or f"No encontré duplicados exactos en hasta {maxf} archivos (lectura de hash acotada a 1 GB)."
        elif nombre == "calidad_metadatos_imagen":
            p = _ruta(a.get("ruta"), carpeta=False, max_bytes=64 << 20)
            try:
                from PIL import Image
                with Image.open(p) as im:
                    ancho, alto, fmt, modo = im.width, im.height, im.format, im.mode
                    if ancho * alto > 100_000_000:
                        raise ValueError("Imagen con más de 100 millones de píxeles; detengo la lectura segura.")
                    texto = f"{fmt or 'desconocido'} · {ancho}×{alto} · modo {modo} · {p.stat().st_size} bytes"
            except ImportError:
                raise ValueError("Pillow no está instalado en este entorno; no se decodificó la imagen.") from None
        elif nombre == "calidad_metadatos_video":
            p = _ruta(a.get("ruta"), carpeta=False)
            exe = shutil.which("ffprobe")
            if not exe:
                raise ValueError("ffprobe no está instalado o no está en PATH.")
            args = [exe, "-v", "error", "-show_entries", "format=duration,size:stream=codec_name,codec_type,width,height,avg_frame_rate", "-of", "json", str(p)]
            try:
                r = subprocess.run(args, capture_output=True, text=True, timeout=8, shell=False, creationflags=_NO_WINDOW)
            except subprocess.TimeoutExpired:
                raise ValueError("ffprobe excedió el límite de 8 segundos.") from None
            if r.returncode:
                raise ValueError("ffprobe no pudo leer el archivo: " + (r.stderr or "formato no reconocido").strip()[:240])
            texto = json.dumps(json.loads(r.stdout), ensure_ascii=False)[:12000]
        else:
            raise ValueError("Herramienta desconocida.")
        return _ok(texto)
    except Exception as exc:  # resultado breve y legible para el modelo
        return {"content": [{"type": "text", "text": "No se pudo completar la revisión: " + str(exc)[:350]}], "isError": True}


def _ok(texto: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": texto[:24000]}], "isError": False}
