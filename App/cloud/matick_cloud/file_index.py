"""Búsqueda de archivos de C:\\ para Matick: nombres (SQLite FTS5) + significado (Embedding Gemma 2).

- Capa 1, nombres: TODOS los archivos y carpetas de C:\\ (menos basura: papelera, caches, node_modules...). Búsqueda por
  fragmentos de texto en milisegundos, sin acentos ni mayúsculas.
- Capa 2, significado: los archivos de las zonas del usuario (documentos, imágenes, videos, audio y carpetas) se convierten en
  vectores con Embedding Gemma 2 en segundo plano; así "foto de mi gato" encuentra gato_dormido.jpg aunque no coincida el texto.
- Solo biblioteca estándar (el runtime portable no trae numpy): los vectores se guardan como bits (96 bytes) para
  preseleccionar con XOR + popcount y se reordenan con el vector completo (float16).
- Todo queda dentro de Matick: datos/indice-archivos/archivos.db. Nada sale de la PC.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sqlite3
import struct
import threading
import time
import unicodedata
import zipfile
from pathlib import Path
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Any, Callable

from . import cpu_simd, gpu_ram_tuner
from .lector import ATTR_NUBE, DOC_EXT, LIMITE_DEFECTO, LIMITE_EXT, PROTEGIDO, TEXTO_EXT as LEER_TEXTO, extraer

DIM = 768
TIPOS = {
    "documento": {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "rtf", "csv", "odt", "ods", "epub"},
    "imagen": {"jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "tif", "tiff", "svg", "ico", "raw", "cr2", "nef"},
    "video": {"mp4", "mkv", "mov", "avi", "wmv", "webm", "m4v", "flv", "mpg", "mpeg"},
    "audio": {"mp3", "wav", "flac", "m4a", "ogg", "aac", "wma", "opus"},
    "codigo": {"py", "pyw", "js", "ts", "cs", "cpp", "c", "h", "java", "go", "rs", "html", "css", "json", "yaml", "yml",
               "ps1", "bat", "cmd", "sh", "sql", "xml", "ini", "toml"},
    "programa": {"exe", "msi", "lnk", "dll"},
    "comprimido": {"zip", "rar", "7z", "tar", "gz"},
    "modelo": {"gguf", "safetensors", "bin", "pt", "onnx", "ckpt"},
}
EXT_TIPO = {ext: tipo for tipo, exts in TIPOS.items() for ext in exts}
TEXTO = {"txt", "md", "csv", "log", "json", "py", "js", "cs", "html", "ps1", "bat", "sql", "xml", "yaml", "yml", "ini", "toml", "rtf"}
EMBED_TIPOS = {"documento", "imagen", "video", "audio", "carpeta"}
RUIDO_RUTA = re.compile(r"(^|\\)(\.[^\\]+|[^\\]*cache[^\\]*|extensions?|temp|tmp|target|build|dist|bin|obj|lib|libs|vendor|"
                        r"assets|resources|icons?|images|skills|plugins?|sdk|runtime|\$[^\\]+)(\\|$)", re.I)
HASH = re.compile(r"^[0-9a-f]{12,}([-_][0-9a-f]+)*$", re.I)
SKIP_NAMES = {"$recycle.bin", "system volume information", "node_modules", "__pycache__", "site-packages", ".venv", "venv",
              ".mypy_cache", ".pytest_cache", "winsxs", "$windows.~bt", "$windows.~ws", "appdata", ".git", "$sysreset",
              "windowsapps", "softwaredistribution", "driverstore", "installer", "servicing", "assembly", "package cache"}
USER_AREAS = {"desktop", "documents", "documentos", "pictures", "imágenes", "imagenes", "videos", "vídeos", "downloads",
              "descargas", "music", "música", "musica", "onedrive", "escritorio"}
STOP = {"de", "la", "el", "los", "las", "un", "una", "mi", "mis", "que", "con", "para", "por", "del", "en", "y", "o", "a",
        "al", "lo", "su", "sus", "es", "se", "me", "te", "tu", "busca", "buscar", "encuentra", "archivo", "archivos"}
BATCH_EMBED = 64
CONTENIDO_MAX_BYTES = 6 << 30   # tope de texto leído para el índice de contenido (por corrida)
CONTENIDO_TEXTO_MAX = 3 << 20   # archivos de texto de hasta 3 MB (se indexan sus primeros 200 000 caracteres)
CONTENIDO_DOC_MAX = 25 << 20    # DOCX / XLSX / PDF de hasta 25 MB
# Embedding Gemma rinde mucho mejor con sus prefijos de tarea (medido: sin ellos "curriculum" devolvía fotos).
PREFIJO_DOC = "title: none | text: "
PREFIJO_CONSULTA = "task: search result | query: "
MUESTRA = 600       # vectores al azar para estimar la media y la desviación de la similitud de una consulta
Z_FACTOR = 0.96     # umbral = Z_FACTOR * sqrt(2 ln N): lo esperable para el "mejor" de N vectores sin relación
Z_VENTANA = 1.2     # y a menos de esto (en desviaciones) del mejor


def default_roots() -> list[str]:
    """Discos fijos del equipo (el del sistema primero). Se omiten los virtuales de la nube (Google Drive)."""
    if os.name != "nt":
        return ["/"]
    import ctypes
    import string
    k = ctypes.windll.kernel32
    mask = k.GetLogicalDrives()
    sistema = (os.environ.get("SYSTEMDRIVE") or "C:").upper()
    roots = []
    for i, letra in enumerate(string.ascii_uppercase):
        if not (mask >> i) & 1:
            continue
        raiz = letra + ":\\"
        if k.GetDriveTypeW(raiz) != 3:  # solo discos fijos
            continue
        etiqueta, sistema_archivos = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(raiz, etiqueta, 261, None, None, None, sistema_archivos, 261):
            continue
        if "google" in etiqueta.value.casefold() or sistema_archivos.value.upper() in ("FAT", "FAT32", "EXFAT"):
            continue
        roots.append(raiz)
    roots.sort(key=lambda r: (r[:2].upper() != sistema, r))
    return roots or ["C:\\"]


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[0-9a-z]+", _norm(text)) if w not in STOP]


def _vec_to_blobs(vec: list[float], mean: list[float] | None) -> tuple[bytes, bytes]:
    """Devuelve (bits de 96 bytes, vector float16 normalizado)."""
    norm = sum(x * x for x in vec) ** 0.5 or 1.0
    unit = [x / norm for x in vec]
    ref = mean or [0.0] * DIM
    bits = 0
    for i, x in enumerate(unit):
        if x > ref[i]:
            bits |= 1 << i
    return bits.to_bytes(DIM // 8, "little"), struct.pack("<%de" % DIM, *unit)


class FileIndex:
    def __init__(self, root: Path, embedder: Callable[..., list[list[float]]] | None = None,
                 roots: list[str] | None = None, max_embed: int = 80000) -> None:
        self.root = Path(root).resolve()
        self.dir = self.root / "datos" / "indice-archivos"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.dir / "archivos.db"
        self.embedder = embedder
        self._vectores_consulta = {}
        self.roots = roots or default_roots()
        self.max_embed = max_embed
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pause_embed = threading.Event()
        self._pause_until = 0.0
        self._state: dict[str, Any] = {"fase": "inactivo", "escaneados": 0, "ultimo_escaneo": None, "error": ""}
        self._estado_cache: tuple[float, dict[str, Any]] | None = None
        self._mem: dict[str, Any] = {"count": -1, "generation": -1, "ids": [], "bits": []}
        self._mean: list[float] | None = None
        self._init_db()

    # ------------------------------------------------------------------ base de datos
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        gpu_ram_tuner.optimizar_sqlite_dram(con, mmap_bytes=536_870_912, cache_kib=65_536)
        return con

    def _init_db(self) -> None:
        con = self._connect()
        try:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS archivos(
                    id INTEGER PRIMARY KEY, ruta TEXT NOT NULL UNIQUE, nombre TEXT NOT NULL, carpeta TEXT NOT NULL DEFAULT '',
                    ext TEXT, tipo TEXT, tam INTEGER, mtime INTEGER, es_dir INTEGER DEFAULT 0,
                    prio INTEGER DEFAULT 0, embed INTEGER DEFAULT 0, seen INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS vec(id INTEGER PRIMARY KEY, b BLOB NOT NULL, v BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
                CREATE INDEX IF NOT EXISTS ix_embed ON archivos(embed, prio DESC, mtime DESC);
                CREATE TABLE IF NOT EXISTS contenido_meta(id INTEGER PRIMARY KEY, mtime INTEGER, tam INTEGER);
            """)
            try:
                con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS archivos_fts USING fts5("
                            "nombre, carpeta, content='archivos', content_rowid='id', tokenize='trigram remove_diacritics 1')")
            except sqlite3.OperationalError:
                con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS archivos_fts USING fts5("
                            "nombre, carpeta, content='archivos', content_rowid='id', tokenize='trigram')")
            con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS contenido USING fts5(texto, tokenize='unicode61 remove_diacritics 2')")
            con.executescript("""
                CREATE TRIGGER IF NOT EXISTS archivos_ai AFTER INSERT ON archivos BEGIN
                    INSERT INTO archivos_fts(rowid, nombre, carpeta) VALUES (new.id, new.nombre, new.carpeta); END;
                CREATE TRIGGER IF NOT EXISTS archivos_ad AFTER DELETE ON archivos BEGIN
                    INSERT INTO archivos_fts(archivos_fts, rowid, nombre, carpeta) VALUES('delete', old.id, old.nombre, old.carpeta); END;
            """)
            self._ensure_vector_triggers(con)
            row = con.execute("SELECT v FROM meta WHERE k='mean'").fetchone()
            if row:
                self._mean = json.loads(row[0])
            con.commit()
        finally:
            con.close()

    @staticmethod
    def _ensure_vector_triggers(con: sqlite3.Connection) -> None:
        con.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('vec_generation', '0')")
        con.executescript("""
            CREATE TRIGGER IF NOT EXISTS archivos_au_vec AFTER UPDATE OF tam, mtime ON archivos
            WHEN old.tam IS NOT new.tam OR old.mtime IS NOT new.mtime
            BEGIN DELETE FROM vec WHERE id=old.id; END;
            CREATE TRIGGER IF NOT EXISTS vec_ai_generation AFTER INSERT ON vec BEGIN
                UPDATE meta SET v=CAST(v AS INTEGER)+1 WHERE k='vec_generation'; END;
            CREATE TRIGGER IF NOT EXISTS vec_au_generation AFTER UPDATE ON vec BEGIN
                UPDATE meta SET v=CAST(v AS INTEGER)+1 WHERE k='vec_generation'; END;
            CREATE TRIGGER IF NOT EXISTS vec_ad_generation AFTER DELETE ON vec BEGIN
                UPDATE meta SET v=CAST(v AS INTEGER)+1 WHERE k='vec_generation'; END;
        """)

    # ------------------------------------------------------------------ escaneo
    @staticmethod
    def _prioridad(path: str) -> int:
        parts = [p.casefold() for p in Path(path).parts]
        if len(parts) >= 3 and parts[1] == "users":
            return 3 if (len(parts) >= 4 and parts[3] in USER_AREAS) else 2
        if len(parts) >= 2 and parts[1] in ("windows", "program files", "program files (x86)", "programdata", "$recycle.bin"):
            return 0
        if parts and parts[0][:2].upper() != (os.environ.get("SYSTEMDRIVE") or "C:").upper():
            return 2  # otros discos: se vectorizan después de las zonas del usuario
        return 3 if len(parts) >= 2 and parts[1] in ("ia", "download", "datos", "proyectos") else 1

    def _clasificar(self, name: str, es_dir: bool, prio: int, ruido: bool = False) -> tuple[str, str, int]:
        # "ruido": la ruta pasa por carpetas de caches, extensiones, recursos o compilaciones: se busca por nombre, no por significado.
        if es_dir:
            return "", "carpeta", 1 if (prio >= 3 and not ruido and not HASH.match(name) and len(name) > 3) else 0
        ext = name.rsplit(".", 1)[-1].casefold() if "." in name else ""
        tipo = EXT_TIPO.get(ext, "otro")
        stem = name.rsplit(".", 1)[0]
        return ext, tipo, 1 if (prio >= 2 and tipo in EMBED_TIPOS and not ruido and not HASH.match(stem)) else 0

    def _escanear(self) -> None:
        scan_id = int(time.time())
        con = self._connect()
        sql = ("INSERT INTO archivos(ruta,nombre,carpeta,ext,tipo,tam,mtime,es_dir,prio,embed,seen) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
               "ON CONFLICT(ruta) DO UPDATE SET tam=excluded.tam, mtime=excluded.mtime, tipo=excluded.tipo, "
               "prio=excluded.prio, embed=excluded.embed, seen=excluded.seen")
        batch: list[tuple] = []
        total = 0
        stack = [r for r in self.roots]
        errors = 0
        try:
            while stack and not self._stop.is_set():
                d = stack.pop()
                prio_dir = self._prioridad(d)
                ruido = bool(RUIDO_RUTA.search(d[3:] if len(d) > 3 else ""))
                carpeta = "/".join(Path(d).parts[-3:]) if d else ""
                try:
                    with os.scandir(d) as it:
                        for e in it:
                            try:
                                name = e.name
                                low = name.casefold()
                                if e.is_dir(follow_symlinks=False):
                                    if low in SKIP_NAMES:
                                        continue
                                    if getattr(e, "is_junction", None) and e.is_junction():
                                        continue
                                    stack.append(e.path)
                                    ext, tipo, emb = self._clasificar(name, True, prio_dir, ruido)
                                    batch.append((e.path, name, carpeta, ext, tipo, 0, 0, 1, prio_dir - 2 if ruido else prio_dir, emb, scan_id))
                                else:
                                    st = e.stat(follow_symlinks=False)
                                    ext, tipo, emb = self._clasificar(name, False, prio_dir, ruido)
                                    batch.append((e.path, name, carpeta, ext, tipo, st.st_size, st.st_mtime_ns, 0, prio_dir - 2 if ruido else prio_dir, emb, scan_id))
                            except OSError:
                                errors += 1
                except OSError:
                    errors += 1
                if len(batch) >= 15000:
                    con.executemany(sql, batch)
                    con.commit()
                    total += len(batch)
                    batch.clear()
                    self._state.update(escaneados=total, errores=errors)
                    if d[:2].upper() != (os.environ.get("SYSTEMDRIVE") or "C:").upper():
                        time.sleep(0.01)  # cede el turno en discos externos o lentos; el NVMe de C: va a máxima velocidad
            if batch:
                con.executemany(sql, batch)
                total += len(batch)
            con.commit()
            if not self._stop.is_set():
                prefixes = [r.rstrip("\\") for r in self.roots]
                for pre in prefixes:
                    con.execute("DELETE FROM archivos WHERE seen != ? AND ruta LIKE ?", (scan_id, pre + "\\%"))
                con.execute("DELETE FROM vec WHERE id NOT IN (SELECT id FROM archivos)")
                con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('ultimo_escaneo', ?)", (time.strftime("%Y-%m-%d %H:%M:%S"),))
                con.commit()
                self._state.update(escaneados=total, errores=errors, ultimo_escaneo=time.strftime("%Y-%m-%d %H:%M:%S"))
                self._estado_cache = None
        finally:
            con.close()

    # ------------------------------------------------------------------ vectores
    @staticmethod
    def _snippet(path: str, ext: str, size: int) -> str:
        try:
            if ext in TEXTO and size <= 3_000_000:
                with open(path, "rb") as f:
                    return re.sub(r"\s+", " ", f.read(1500).decode("utf-8", "ignore")).strip()[:400]
            if ext == "docx" and size <= 30_000_000:
                with zipfile.ZipFile(path) as z:
                    xml = z.read("word/document.xml")[:60000].decode("utf-8", "ignore")
                return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml)).strip()[:400]
        except (OSError, KeyError, zipfile.BadZipFile, ValueError):
            pass
        return ""

    def _texto_embedding(self, row: tuple) -> str:
        _id, ruta, nombre, carpeta, ext, tipo, tam = row
        stem = nombre.rsplit(".", 1)[0] if ext else nombre
        stem = re.sub(r"[_\-.]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", stem))
        texto = "%s: %s | en %s" % (tipo, stem, carpeta)
        extra = self._snippet(ruta, ext, tam or 0) if tipo == "documento" else ""
        return (texto + (" | " + extra if extra else ""))[:900]

    def _embeber(self) -> None:
        if self.embedder is None:
            return
        con = self._connect()
        try:
            hechos = con.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
            while not self._stop.is_set() and hechos < self.max_embed:
                while (self._pause_embed.is_set() or time.monotonic() < self._pause_until) and not self._stop.is_set():
                    time.sleep(0.5)
                rows = con.execute(
                    "SELECT a.id,a.ruta,a.nombre,a.carpeta,a.ext,a.tipo,a.tam FROM archivos a "
                    "WHERE a.embed=1 AND a.id NOT IN (SELECT id FROM vec) ORDER BY a.prio DESC, a.mtime DESC LIMIT ?",
                    (BATCH_EMBED,)).fetchall()
                if not rows:
                    break
                textos = [self._texto_embedding(r) for r in rows]
                try:
                    vectors = self.embedder([PREFIJO_DOC + t for t in textos], max_items=BATCH_EMBED, max_chars=1000)
                except Exception as exc:  # noqa: BLE001 - el motor puede estar ocupado o apagado; se reintenta
                    self._state["error"] = "embeddings: %s" % str(exc)[:160]
                    time.sleep(5)
                    continue
                self._state["error"] = ""
                if self._mean is None:  # calibración: media por dimensión del primer lote (sesga los bits a la media real)
                    cols = list(zip(*[[x / (sum(y * y for y in v) ** 0.5 or 1.0) for x in v] for v in vectors]))
                    self._mean = [sum(c) / len(c) for c in cols]
                    con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('mean', ?)", (json.dumps(self._mean),))
                con.executemany("INSERT OR REPLACE INTO vec(id,b,v) VALUES(?,?,?)",
                                [(r[0],) + _vec_to_blobs(v, self._mean) for r, v in zip(rows, vectors)])
                con.commit()
                hechos += len(rows)
                self._state["vectorizados"] = hechos
                time.sleep(0.05)
        finally:
            con.close()

    # ------------------------------------------------------------------ contenido (texto dentro de los archivos)
    def _lanzar_contenido(self):
        """Arranca el proceso de baja prioridad que lee el texto de los archivos (no bloquea al servidor)."""
        import subprocess
        import sys
        (self.dir / "parar-contenido.txt").unlink(missing_ok=True)
        log = (self.root / "datos" / "registros" / "indice-contenido.log").open("ab")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        return subprocess.Popen([sys.executable, "-m", "matick_cloud.contenido_worker", str(self.root)], stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, env=env, cwd=str(Path(__file__).resolve().parents[1]),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x4000)

    def buscar_contenido(self, texto: str, carpeta: str | None = None, limite: int = 20) -> dict[str, Any]:
        """Busca palabras dentro de los archivos ya leídos (milisegundos). Devuelve el texto listo para mostrar."""
        t0 = time.perf_counter()
        palabras = re.findall(r"[0-9a-z]+", _norm(texto))
        palabras = [w for w in palabras if len(w) >= 2][:6]
        if not palabras:
            raise ValueError("Escribe el texto que buscas (al menos 2 letras).")
        expr = " ".join('"%s"' % w for w in palabras)
        limite = max(1, min(int(limite), 50))
        con = self._connect()
        try:
            indexados = con.execute("SELECT COUNT(*) FROM contenido_meta").fetchone()[0]
            if indexados == 0:
                return {"indexados": 0, "texto": ""}
            args: list[Any] = [expr]
            filtro = ""
            if carpeta and carpeta.rstrip("\\") not in ("", "C:", "c:"):
                p = carpeta.rstrip("\\") + "\\"
                filtro = " AND a.ruta COLLATE NOCASE >= ? AND a.ruta COLLATE NOCASE < ?"
                args += [p, p[:-1] + "]"]
            args.append(limite)
            filas = con.execute(
                "SELECT a.ruta, snippet(contenido, 0, '«', '»', ' … ', 18) FROM contenido JOIN archivos a ON a.id=contenido.rowid "
                "WHERE contenido MATCH ?" + filtro + " ORDER BY bm25(contenido) LIMIT ?", args).fetchall()
            meta = dict(con.execute("SELECT k,v FROM meta WHERE k IN ('contenido_pendiente','contenido_hechos')").fetchall())
            pendiente = int(meta.get("contenido_pendiente", 0) or 0) - int(meta.get("contenido_hechos", 0) or 0)
        finally:
            con.close()
        ms = (time.perf_counter() - t0) * 1000
        cab = "Busqué «%s» dentro de %s archivos ya leídos (índice de contenido) en %.0f ms%s." % (
            texto, format(indexados, ","), ms, "; el índice aún se está completando (faltan ~%s)" % format(pendiente, ",") if pendiente > 0 else "")
        if not filas:
            return {"indexados": indexados, "texto": cab + "\nSin coincidencias."}
        cuerpo = "\n".join("%d. %s\n     %s" % (i, r, re.sub(r"\s+", " ", f)) for i, (r, f) in enumerate(filas, 1))
        return {"indexados": indexados, "texto": cab + "\n" + cuerpo}

    # ------------------------------------------------------------------ ciclo de fondo
    def start(self, escanear: bool = True) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, args=(escanear,), name="MatickFileIndex", daemon=True)
            self._thread.start()
            threading.Thread(target=self._latido, name="MatickIndexHeartbeat", daemon=True).start()

    def _indice_rutas(self) -> None:
        """Índice por ruta sin distinguir mayúsculas: pesa carpetas y lista rangos de rutas al instante."""
        con = self._connect()
        try:
            con.execute("CREATE INDEX IF NOT EXISTS ix_ruta_nc ON archivos(ruta COLLATE NOCASE)")
            con.commit()
        finally:
            con.close()

    def _latido(self) -> None:
        """El proceso de contenido se detiene solo si este servidor deja de dar señales (cierre o cuelgue)."""
        while not self._stop.is_set():
            try:
                (self.dir / "latido.txt").write_text(str(time.time()))
            except OSError:
                pass
            time.sleep(5)

    def _run(self, escanear: bool) -> None:
        try:
            self._indice_rutas()
            if escanear:
                self._state["fase"] = "escaneando"
                self._escanear()
            self._contenido_proc = None
            if not self._stop.is_set():
                try:
                    self._contenido_proc = self._lanzar_contenido()
                except Exception as exc:  # noqa: BLE001
                    self._state["error"] = ("contenido: %s" % exc)[:200]
            self._state["fase"] = "vectorizando" if self.embedder else "indexando contenido"
            self._embeber()
            if self._contenido_proc is not None and self._contenido_proc.poll() is None:
                self._state["fase"] = "indexando contenido"
                while self._contenido_proc.poll() is None and not self._stop.is_set():
                    time.sleep(1.0)
            self._state["fase"] = "listo"
        except Exception as exc:  # noqa: BLE001
            self._state.update(fase="error", error=str(exc)[:200])

    def stop(self) -> None:
        self._stop.set()
        try:
            (self.dir / "parar-contenido.txt").write_text("1")
        except OSError:
            pass
        proc = getattr(self, "_contenido_proc", None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def pausar_por(self, segundos: float) -> None:
        """Pausa la vectorización de fondo un rato (mientras el modelo de chat usa la GPU)."""
        self._pause_until = time.monotonic() + segundos
        try:
            (self.dir / "pausa-contenido.txt").write_text(str(time.time() + segundos))
        except OSError:
            pass

    def pausar_vectores(self, pausa: bool) -> None:
        (self._pause_embed.set if pausa else self._pause_embed.clear)()

    def estado(self) -> dict[str, Any]:
        prev = self._estado_cache
        if prev and time.monotonic() - prev[0] < 5.0:
            return {
                **prev[1],
                **self._state,
                "ultimo_escaneo": prev[1]["ultimo_escaneo_meta"] or self._state.get("ultimo_escaneo"),
                "motor_embeddings": self.embedder is not None,
            }
        con = self._connect()
        try:
            total = con.execute("SELECT COUNT(*) FROM archivos").fetchone()[0]
            curados = con.execute("SELECT COUNT(*) FROM archivos WHERE embed=1").fetchone()[0]
            vecs = con.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
            ultimo = con.execute("SELECT v FROM meta WHERE k='ultimo_escaneo'").fetchone()
            try:
                contenido = con.execute("SELECT COUNT(*) FROM contenido_meta").fetchone()[0]
            except Exception:  # noqa: BLE001
                contenido = 0
        finally:
            con.close()
        size = sum(f.stat().st_size for f in self.dir.glob("archivos.db*") if f.is_file())
        base = {
            "contenido_indexados": contenido,
            "archivos_indexados": total,
            "candidatos_significado": curados,
            "vectorizados": vecs,
            "ultimo_escaneo_meta": ultimo[0] if ultimo else None,
            "tamano_indice_mb": round(size / 1048576, 1),
        }
        self._estado_cache = (time.monotonic(), base)
        return {
            **base,
            **self._state,
            "ultimo_escaneo": base["ultimo_escaneo_meta"] or self._state.get("ultimo_escaneo"),
            "motor_embeddings": self.embedder is not None,
        }

    # ------------------------------------------------------------------ búsqueda
    def _cargar_bits(self, con: sqlite3.Connection) -> None:
        count = con.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
        generation = int(con.execute("SELECT v FROM meta WHERE k='vec_generation'").fetchone()[0])
        if count == self._mem["count"] and generation == self._mem.get("generation"):
            return
        ids, bits = [], []
        for _id, b in con.execute("SELECT id,b FROM vec"):
            ids.append(_id)
            bits.append(int.from_bytes(b, "little"))
        self._mem = {"count": count, "generation": generation, "ids": ids, "bits": bits}

    @staticmethod
    def _fecha_modificado(mtime: int) -> str:
        timestamp = mtime / 1_000_000_000 if mtime > 1_000_000_000_000 else mtime
        return time.strftime("%Y-%m-%d", time.localtime(timestamp)) if timestamp else ""

    def _lexica(self, con: sqlite3.Connection, palabras: list[str], tipo: str | None, limite: int) -> list[int]:
        usable = [w for w in palabras if len(w) >= 3]
        if not usable:
            return []
        filtro = " AND a.tipo=?" if tipo else ""

        def consultar(terminos: list[str], operador: str, solo_utiles: bool) -> list[int]:
            expr = operador.join('"%s"' % w for w in terminos)
            args: list[Any] = [expr] + ([tipo] if tipo else []) + [limite]
            try:
                rows = con.execute(
                    "SELECT a.id FROM archivos_fts f JOIN archivos a ON a.id=f.rowid WHERE archivos_fts MATCH ?" + filtro +
                    (" AND a.prio >= 0" if solo_utiles else "") +
                    " ORDER BY bm25(archivos_fts, 6.0, 1.0) - a.prio * 0.5 LIMIT ?", args).fetchall()
            except sqlite3.OperationalError:
                return []
            return [r[0] for r in rows]

        todas = consultar(usable, " AND ", False)
        if len(usable) == 1 or len(todas) >= min(5, limite):
            return todas
        # Respaldo: basta con alguna palabra, pero solo de 4+ letras y sin rutas de caches
        # (evita que "luz" encuentre "logo-Cluzi2Zq.js" en una carpeta de dist).
        largas = [w for w in usable if len(w) >= 4]
        extra = consultar(largas, " OR ", True) if largas else []
        return todas + [i for i in extra if i not in set(todas)]

    def _semantica(self, con: sqlite3.Connection, consulta: str, tipo: str | None, limite: int) -> list[tuple[int, float]]:
        if self.embedder is None or self._mean is None:
            return []
        self._cargar_bits(con)
        if not self._mem["ids"]:
            return []
        clave = consulta[:500]
        with self._lock:
            q = self._vectores_consulta.get(clave)
        if q is None:
            q = self.embedder([PREFIJO_CONSULTA + clave], max_items=1, max_chars=1000)[0]
            if len(q) == DIM:
                with self._lock:
                    if len(self._vectores_consulta) >= 128:
                        self._vectores_consulta.pop(next(iter(self._vectores_consulta)))
                    self._vectores_consulta[clave] = q
        qbits, qvec = _vec_to_blobs(q, self._mean)
        qb = int.from_bytes(qbits, "little")
        ids, bits = self._mem["ids"], self._mem["bits"]
        dist = [(qb ^ b).bit_count() for b in bits]
        pre = sorted(range(len(dist)), key=dist.__getitem__)[:max(limite * 12, 300)]
        qf = struct.unpack("<%de" % DIM, qvec)
        marks = ",".join("?" * len(pre))
        vec_rows = dict(con.execute("SELECT id,v FROM vec WHERE id IN (%s)" % marks, [ids[i] for i in pre]).fetchall())
        valid_ids = [ids[i] for i in pre if vec_rows.get(ids[i]) is not None]
        dots = cpu_simd.batch_dot_f16_blobs(qf, [vec_rows[_id] for _id in valid_ids], DIM)
        scored = sorted(zip(dots, valid_ids), reverse=True)
        if tipo:
            keep = {r[0] for r in con.execute("SELECT id FROM archivos WHERE tipo=? AND id IN (%s)" %
                                              ",".join("?" * len(scored)), [tipo] + [s[1] for s in scored])} if scored else set()
            scored = [s for s in scored if s[1] in keep]
        if not scored:
            return []
        # Solo lo que de verdad se parece. La similitud absoluta engaña (todo ronda 0.6-0.8), así que se mide cuántas desviaciones
        # estándar queda por encima de un vector cualquiera: "pasaporte" sin pasaportes no supera el umbral y no devuelve ruido.
        muestra_ids = random.sample(ids, min(MUESTRA, len(ids)))
        marks2 = ",".join("?" * len(muestra_ids))
        sample_blobs = [blob for (blob,) in con.execute("SELECT v FROM vec WHERE id IN (%s)" % marks2, muestra_ids)]
        sims = cpu_simd.batch_dot_f16_blobs(qf, sample_blobs, DIM)
        media = sum(sims) / len(sims)
        sd = (sum((x - media) ** 2 for x in sims) / len(sims)) ** 0.5 or 1e-6
        z_min = Z_FACTOR * math.sqrt(2 * math.log(max(len(ids), 3)))
        mejor_z = (scored[0][0] - media) / sd
        corte = max(z_min, mejor_z - Z_VENTANA)
        return [(i, round((sim - media) / sd, 2)) for sim, i in scored[:limite] if (sim - media) / sd >= corte]

    def buscar(self, consulta: str, tipo: str | None = None, limite: int = 15, semantico: bool = True) -> dict[str, Any]:
        t0 = time.perf_counter()
        consulta = (consulta or "").strip()
        if not consulta:
            raise ValueError("Escribe qué archivo buscas.")
        limite = max(1, min(int(limite), 50))
        tipo = tipo if tipo in set(TIPOS) | {"carpeta", "otro"} else None
        con = self._connect()
        try:
            lex = self._lexica(con, _words(consulta), tipo, 60)
            sem: list[tuple[int, float]] = []
            sem_error = ""
            if semantico:
                try:
                    sem = self._semantica(con, consulta, tipo, 40)
                except Exception as exc:  # noqa: BLE001
                    sem_error = str(exc)[:120]
            # Fusión por rangos (RRF): lo que sale en ambas listas sube.
            puntaje: dict[int, float] = {}
            via: dict[int, set] = {}
            sims = dict(sem)
            for lista, nombre in ((lex, "nombre"), ([i for i, _s in sem], "significado")):
                for rank, _id in enumerate(lista):
                    puntaje[_id] = puntaje.get(_id, 0.0) + 1.0 / (60 + rank)
                    via.setdefault(_id, set()).add(nombre)
            orden = sorted(puntaje, key=lambda i: (i in sims, puntaje[i]), reverse=True)[:limite]
            if not orden:
                resultados: list[dict[str, Any]] = []
            else:
                marks = ",".join("?" * len(orden))
                filas = {r[0]: r for r in con.execute(
                    "SELECT id,ruta,nombre,tipo,tam,mtime FROM archivos WHERE id IN (%s)" % marks, orden)}
                resultados = []
                for _id in orden:
                    if _id not in filas:
                        continue
                    _i, ruta, nombre, tp, tam, mt = filas[_id]
                    resultados.append({"ruta": ruta, "nombre": nombre, "tipo": tp, "tam_kb": round((tam or 0) / 1024, 1),
                                       "modificado": self._fecha_modificado(mt or 0),
                                       "coincide_por": "+".join(sorted(via[_id])),
                                       **({"similitud_z": sims[_id]} if _id in sims else {})})
        finally:
            con.close()
        return {"consulta": consulta, "resultados": resultados, "ms": round((time.perf_counter() - t0) * 1000),
                "significado": bool(semantico and self.embedder and self._mean) and not sem_error, "aviso": sem_error}
