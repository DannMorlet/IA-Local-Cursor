"""Índice visual de Matick: Embedding Gemma 2 «ve» tus fotos y videos y los guarda como vectores de 768.

- Cada imagen (y 4 cuadros de cada video) entra al MISMO espacio de 768 dimensiones que el texto: buscar
  «video donde canto con guitarra» encuentra el video aunque se llame «VID_20240311.mp4».
- También se busca con una imagen de ejemplo («fotos parecidas a esta»).
- Las mejores coincidencias las revisa Gemma 4 con su visión: dice qué se ve y si ES o NO lo que pediste.
- Aprende: cada descripción de Gemma 4 se guarda y se vuelve buscable por palabras (la próxima vez es instantáneo),
  y cada verificación (sí/no) sube o baja ese archivo para consultas parecidas.
- Indexa en segundo plano, cede la GPU cuando chateas, y empieza por tus carpetas (Imágenes, Videos, Descargas…).
"""
from __future__ import annotations

import json
import math
import queue
import random
import re
import sqlite3
import struct
import subprocess
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

from . import cpu_simd, gpu_ram_tuner

DIM = 768
PREFIJO_CONSULTA = "task: search result | query: "
EXT_IMAGEN = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "tif", "tiff", "heic", "avif", "jfif"}
EXT_VIDEO = {"mp4", "mkv", "mov", "avi", "webm", "m4v", "wmv", "3gp", "mpg", "mpeg", "flv"}
RUIDO = ["\\appdata\\", "\\node_modules\\", "site-packages", "\\.git\\", "\\cache\\", "\\caches\\", "\\temp\\", "\\tmp\\",
         "\\$recycle.bin\\", "\\windows\\", "\\program files", "\\programdata\\", "\\matick studio lm\\", "\\.venv\\", "\\venv\\",
         "\\steamapps\\", "\\icons\\", "\\iconos\\", "\\thumbnails\\", "\\.thumbnails\\", "\\dist\\", "\\build\\", "\\obj\\",
         "\\__pycache__\\", "\\sprites\\", "\\textures\\", "\\assets\\"]
MIN_IMAGEN, MIN_VIDEO = 15_000, 100_000
CUADROS_VIDEO = 4
TIPO_ARCHIVO = re.compile(r"^\s*(?:busca(?:me)?|encuentra(?:me)?|d[oó]nde est[aá]|ens[eé][nñ]ame)?\s*(?:el|la|los|las|un|una|unos|unas|mis?|tus?)?\s*"
                          r"(?:fotos?|fotograf[ií]as?|im[aá]gen(?:es)?|v[ií]deos?|capturas?(?:\s+de\s+pantalla)?|pantallazos?|screenshots?|"
                          r"clips?|grabaci[oó]n(?:es)?|selfies?)\s+(?:de\s+(?:la|el|los|las)?|del|donde(?:\s+(?:sale|salen|aparece|aparecen|se\s+ve|hay))?|"
                          r"en\s+(?:el|la)\s+que|con|que)?\s*", re.I)
VACIAS = {"donde", "cuando", "frente", "sobre", "entre", "tiene", "tengo", "algun", "alguna", "busca", "buscame", "encuentra", "quiero",
          "acuerdo", "llama", "nombre", "archivo", "archivos", "carpeta", "mismo", "misma", "estan", "esta", "este", "esto", "aquel",
          "video", "videos", "fotos", "imagen", "imagenes", "captura", "capturas", "pantalla", "donde", "cuales"}
PALABRAS_MEDIO = re.compile(r"\b(fotos?|im[aá]gen(?:es)?|videos?|v[ií]deos?|capturas?|clips?|grabaci[oó]n(?:es)?|pel[ií]culas?|"
                            r"selfies?|screenshots?|pantallazos?|wallpapers?|fondos? de pantalla)\b", re.I)


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").casefold())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def _unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _f16(v: list[float]) -> bytes:
    return struct.pack("<%de" % DIM, *v)


def _de16(b: bytes) -> tuple[float, ...]:
    return struct.unpack("<%de" % DIM, b)


def _bits(v: list[float] | tuple[float, ...], media: list[float]) -> int:
    b = 0
    for i, x in enumerate(v):
        if x > media[i]:
            b |= 1 << i
    return b


def _hms(s: float) -> str:
    s = int(s or 0)
    return "%d:%02d" % (s // 60, s % 60) if s < 3600 else "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)


class _Extractor:
    """Proceso persistente con OpenCV + Pillow (runtime\\vision-medios) que saca cuadros JPEG."""

    def __init__(self, python: Path, script: Path):
        self.python, self.script = python, script
        self.p: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.n = 0
        self.lock = threading.Lock()

    @property
    def disponible(self) -> bool:
        return self.python.is_file() and self.script.is_file()

    def _iniciar(self) -> None:
        if self.p and self.p.poll() is None:
            return
        self.q = queue.Queue()
        self.p = subprocess.Popen([str(self.python), "-X", "utf8", str(self.script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x00004000)  # BELOW_NORMAL
        q, p = self.q, self.p

        def leer() -> None:
            for linea in p.stdout:  # type: ignore[union-attr]
                try:
                    q.put(json.loads(linea))
                except ValueError:
                    pass
            q.put({"murio": True})
        threading.Thread(target=leer, daemon=True, name="MatickExtractorCuadros").start()
        if not q.get(timeout=60).get("listo"):
            raise RuntimeError("El extractor de cuadros no arrancó.")

    def cuadros(self, ruta: str, tipo: str, n: int = CUADROS_VIDEO, lado: int = 640, espera: float = 60) -> dict[str, Any]:
        with self.lock:
            self._iniciar()
            self.n += 1
            self.p.stdin.write(json.dumps({"id": self.n, "ruta": ruta, "tipo": tipo, "cuadros": n, "lado": lado}) + "\n")  # type: ignore[union-attr]
            self.p.stdin.flush()  # type: ignore[union-attr]
            fin = time.time() + espera
            while True:
                try:
                    r = self.q.get(timeout=max(0.5, fin - time.time()))
                except queue.Empty:
                    self.cerrar()                                   # archivo atorado (video corrupto): se reinicia
                    return {"ok": False, "error": "tardó demasiado"}
                if r.get("murio"):
                    self.p = None
                    return {"ok": False, "error": "el extractor se cerró con este archivo"}
                if r.get("id") == self.n:
                    return r

    def cerrar(self) -> None:
        p, self.p = self.p, None
        if p and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass


class IndiceVisual:
    def __init__(self, root: Path, motor: Any, archivos_db: Path):
        self.root = Path(root).resolve()
        self.dir = self.root / "datos" / "indice-visual"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.dir / "visual.db"
        self.archivos_db = Path(archivos_db)
        self.motor = motor                                          # LocalEmbeddingEngine (embed_texts / embed_images)
        self.extractor = _Extractor(self.root / "runtime" / "vision-medios" / "Scripts" / "python.exe",
                                    Path(__file__).with_name("medios_worker.py"))
        self.verificador: Callable[[str, str], tuple[bool | None, str]] | None = None   # lo pone el servidor (Gemma 4)
        self._stop = threading.Event()
        self._pausa_hasta = 0.0
        self._hilo: threading.Thread | None = None
        self._mem: dict[str, Any] = {"n": -1, "ids": [], "bits": []}
        self._media: list[float] | None = None
        self.estado_vivo: dict[str, Any] = {"fase": "inactivo", "sesion": 0, "por_minuto": 0.0, "ultimo": "", "error": ""}
        self._init_db()

    # ------------------------------------------------------------------ base de datos
    def _con(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30)
        gpu_ram_tuner.optimizar_sqlite_dram(con, mmap_bytes=536_870_912, cache_kib=65_536)
        return con

    def _init_db(self) -> None:
        con = self._con()
        try:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS medios(id INTEGER PRIMARY KEY, ruta TEXT UNIQUE NOT NULL, nombre TEXT, tipo TEXT,
                    mtime INTEGER, tam INTEGER, orden INTEGER DEFAULT 1, estado INTEGER DEFAULT 0, error TEXT,
                    dur REAL DEFAULT 0, w INTEGER, h INTEGER, descripcion TEXT DEFAULT '', visto REAL);
                CREATE INDEX IF NOT EXISTS medios_pend ON medios(estado, orden, mtime);
                CREATE TABLE IF NOT EXISTS vec(id INTEGER PRIMARY KEY, b BLOB, v BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS cuadros(medio INTEGER, t REAL, v BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS cuadros_medio ON cuadros(medio);
                CREATE TABLE IF NOT EXISTS aprendido(consulta TEXT, medio INTEGER, coincide INTEGER, t REAL,
                    PRIMARY KEY(consulta, medio));
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
                CREATE VIRTUAL TABLE IF NOT EXISTS medios_fts USING fts5(nombre, descripcion, tokenize='unicode61 remove_diacritics 2');
            """)
            if "segundo" not in {r[1] for r in con.execute("PRAGMA table_info(aprendido)")}:
                con.execute("ALTER TABLE aprendido ADD COLUMN segundo REAL")   # momento del video que Gemma 4 confirmó
                con.commit()
            fila = con.execute("SELECT v FROM meta WHERE k='media'").fetchone()
            if fila:
                self._media = json.loads(fila[0])
        finally:
            con.close()

    # ------------------------------------------------------------------ sincronizar con el índice de archivos
    def sincronizar(self) -> int:
        """Agrega fotos y videos nuevos o cambiados del índice de archivos (1M+ archivos) a la cola visual."""
        if not self.archivos_db.is_file():
            return 0
        con = self._con()
        try:
            con.execute("ATTACH DATABASE ? AS a", (str(self.archivos_db),))
            ruido = " AND ".join("lower(ruta) NOT LIKE ?" for _ in RUIDO)
            args = ["%" + r + "%" for r in RUIDO]
            img = ",".join("'%s'" % e for e in EXT_IMAGEN)
            vid = ",".join("'%s'" % e for e in EXT_VIDEO)
            antes = con.total_changes
            con.execute(f"""
                INSERT INTO medios(ruta, nombre, tipo, mtime, tam, orden, estado)
                SELECT ruta, nombre, CASE WHEN lower(ext) IN ({vid}) THEN 'video' ELSE 'imagen' END, mtime, tam,
                       CASE WHEN lower(ruta) LIKE '%\\users\\%' THEN 0 ELSE 1 END, 0
                FROM a.archivos
                WHERE es_dir=0 AND prio>=1 AND ((lower(ext) IN ({img}) AND tam>={MIN_IMAGEN}) OR (lower(ext) IN ({vid}) AND tam>={MIN_VIDEO}))
                  AND {ruido}
                ON CONFLICT(ruta) DO UPDATE SET estado=0, mtime=excluded.mtime, tam=excluded.tam
                  WHERE medios.mtime IS NOT excluded.mtime""", args)
            con.commit()
            nuevos = con.total_changes - antes
            con.execute("DETACH DATABASE a")
            return nuevos
        finally:
            con.close()

    # ------------------------------------------------------------------ indexado en segundo plano
    def start(self) -> None:
        if self._hilo and self._hilo.is_alive():
            return
        self._stop.clear()
        self._hilo = threading.Thread(target=self._run, name="MatickIndiceVisual", daemon=True)
        self._hilo.start()

    def stop(self) -> None:
        self._stop.set()
        self.extractor.cerrar()

    def pausar_por(self, segundos: float) -> None:
        self._pausa_hasta = max(self._pausa_hasta, time.time() + segundos)

    def _run(self) -> None:
        if self._stop.wait(40):                                     # deja arrancar Matick y el modelo primero
            return
        ultima_sync = 0.0
        hechos, t_ini = 0, time.time()
        while not self._stop.is_set():
            try:
                if not (self.motor and self.motor.available and self.motor.vision_disponible and self.extractor.disponible):
                    self.estado_vivo.update(fase="sin visión", error="Falta Embedding Gemma 2 con su proyector o el extractor de cuadros.")
                    self._stop.wait(300)
                    continue
                if time.time() - ultima_sync > 900:
                    self.estado_vivo["fase"] = "buscando fotos y videos nuevos"
                    self.sincronizar()
                    ultima_sync = time.time()
                if time.time() < self._pausa_hasta:
                    self.estado_vivo["fase"] = "en pausa (estás usando el modelo)"
                    self._stop.wait(2)
                    continue
                con = self._con()
                try:
                    lote = con.execute("SELECT id, ruta, tipo FROM medios WHERE estado=0 ORDER BY orden, mtime DESC LIMIT 6").fetchall()
                finally:
                    con.close()
                if not lote:
                    self.estado_vivo["fase"] = "al día"
                    self._stop.wait(120)
                    continue
                self.estado_vivo["fase"] = "viendo fotos y videos"
                for mid, ruta, tipo in lote:
                    if self._stop.is_set() or time.time() < self._pausa_hasta:
                        break
                    self._indexar(mid, ruta, tipo)
                    hechos += 1
                    self.estado_vivo["sesion"] += 1
                    self.estado_vivo["ultimo"] = ruta
                    mins = max(0.2, (time.time() - t_ini) / 60)
                    self.estado_vivo["por_minuto"] = round(hechos / mins, 1)
                self._recalcular_media_si_toca()
            except Exception as exc:  # noqa: BLE001 - el índice nunca debe tumbar Matick
                self.estado_vivo.update(error=str(exc)[:300])
                self._stop.wait(30)

    def _indexar(self, mid: int, ruta: str, tipo: str) -> None:
        if not Path(ruta).is_file():
            self._marcar(mid, -2, "ya no existe")
            return
        r = self.extractor.cuadros(ruta, tipo)
        if not r.get("ok"):
            self._marcar(mid, -1, r.get("error", "no se pudo leer"))
            return
        cuadros = r["cuadros"][:CUADROS_VIDEO]
        try:
            vecs = [_unit(v) for v in self.motor.embed_images([c["jpg"] for c in cuadros])]
        except Exception as exc:  # noqa: BLE001
            self._marcar(mid, -1, "Embedding Gemma 2: " + str(exc)[:200])
            return
        prom = _unit([sum(col) / len(vecs) for col in zip(*vecs)])
        con = self._con()
        try:
            bits = _bits(prom, self._media).to_bytes(DIM // 8, "little") if self._media else None
            con.execute("INSERT OR REPLACE INTO vec(id, b, v) VALUES(?,?,?)", (mid, bits, _f16(prom)))
            con.execute("DELETE FROM cuadros WHERE medio=?", (mid,))
            if tipo == "video":
                con.executemany("INSERT INTO cuadros(medio, t, v) VALUES(?,?,?)", [(mid, c["t"], _f16(v)) for c, v in zip(cuadros, vecs)])
            con.execute("UPDATE medios SET estado=1, error=NULL, dur=?, w=?, h=?, visto=? WHERE id=?",
                        (r.get("dur") or 0, r.get("w"), r.get("h"), time.time(), mid))
            nombre = con.execute("SELECT nombre, descripcion FROM medios WHERE id=?", (mid,)).fetchone()
            con.execute("INSERT OR REPLACE INTO medios_fts(rowid, nombre, descripcion) VALUES(?,?,?)",
                        (mid, re.sub(r"[_\-.]+", " ", nombre[0] or ""), nombre[1] or ""))
            con.commit()
        finally:
            con.close()

    def _marcar(self, mid: int, estado: int, error: str) -> None:
        con = self._con()
        try:
            con.execute("UPDATE medios SET estado=?, error=? WHERE id=?", (estado, error[:300], mid))
            con.commit()
        finally:
            con.close()

    def _recalcular_media_si_toca(self) -> None:
        """Con 200+ vectores se fija la media (para los bits de búsqueda rápida); se recalcula al crecer 10×."""
        con = self._con()
        try:
            n = con.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
            base = int((con.execute("SELECT v FROM meta WHERE k='media_n'").fetchone() or ["0"])[0])
            if n < 200 or (base and n < base * 10):
                return
            ids = [r[0] for r in con.execute("SELECT id FROM vec")]
            muestra = random.sample(ids, min(3000, len(ids)))
            suma = [0.0] * DIM
            for (b,) in con.execute("SELECT v FROM vec WHERE id IN (%s)" % ",".join("?" * len(muestra)), muestra):
                for i, x in enumerate(_de16(b)):
                    suma[i] += x
            media = [x / len(muestra) for x in suma]
            filas = con.execute("SELECT id, v FROM vec").fetchall()      # bits de todos con la media nueva (una vez)
            con.executemany("UPDATE vec SET b=? WHERE id=?", [(_bits(_de16(v), media).to_bytes(DIM // 8, "little"), i) for i, v in filas])
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('media', ?)", (json.dumps(media),))
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('media_n', ?)", (str(n),))
            con.commit()
            self._media = media
            self._mem = {"n": -1, "ids": [], "bits": []}
        finally:
            con.close()

    # ------------------------------------------------------------------ búsqueda
    def _candidatos(self, con: sqlite3.Connection, q: list[float], cuantos: int) -> list[tuple[float, int]]:
        n = con.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
        if not n:
            return []
        if self._media is None or n < 3000:                         # pocos: comparación completa
            filas = con.execute("SELECT id, v FROM vec").fetchall()
        else:
            if self._mem["n"] != n:
                ids, bits = [], []
                for i, b in con.execute("SELECT id, b FROM vec WHERE b IS NOT NULL"):
                    ids.append(i)
                    bits.append(int.from_bytes(b, "little"))
                self._mem = {"n": n, "ids": ids, "bits": bits}
            qb = _bits(q, self._media)
            ids, bits = self._mem["ids"], self._mem["bits"]
            orden = sorted(range(len(ids)), key=lambda k: (qb ^ bits[k]).bit_count())[:max(400, cuantos * 30)]
            sel = [ids[k] for k in orden]
            filas = con.execute("SELECT id, v FROM vec WHERE id IN (%s)" % ",".join("?" * len(sel)), sel).fetchall()
        scores = cpu_simd.batch_dot_f16_blobs(q, [v for _, v in filas], DIM)
        punt = sorted(zip(scores, (i for i, _ in filas)), reverse=True)
        return punt

    def _z(self, con: sqlite3.Connection, q: list[float]) -> tuple[float, float]:
        ids = [r[0] for r in con.execute("SELECT id FROM vec ORDER BY random() LIMIT 400")]
        if len(ids) < 20:
            return 0.0, 1.0
        blobs = [v for (v,) in con.execute("SELECT v FROM vec WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)]
        sims = cpu_simd.batch_dot_f16_blobs(q, blobs, DIM)
        m = sum(sims) / len(sims)
        return m, (sum((x - m) ** 2 for x in sims) / len(sims)) ** 0.5 or 1e-6

    def buscar(self, consulta: str = "", parecida_a: str = "", tipo: str | None = None, limite: int = 8,
               verificar: bool = True, cuantos_verificar: int = 5) -> dict[str, Any]:
        t0 = time.perf_counter()
        consulta = (consulta or "").strip()
        parecida_a = (parecida_a or "").strip().strip('"')
        if not consulta and not parecida_a:
            raise ValueError("Dime qué buscar («video donde…», «foto de…») o pasa una imagen de ejemplo en «parecida_a».")
        tipo = tipo if tipo in ("imagen", "video") else None
        limite = max(1, min(int(limite or 8), 30))
        # vector de la consulta: texto (lo que describes) o imagen/video de ejemplo
        if parecida_a:
            p = Path(parecida_a)
            if not p.is_file():
                raise ValueError("No existe el archivo de ejemplo: %s" % parecida_a)
            ext = p.suffix.lower().lstrip(".")
            r = self.extractor.cuadros(str(p), "video" if ext in EXT_VIDEO else "imagen")
            if not r.get("ok"):
                raise ValueError("No pude ver el archivo de ejemplo: %s" % r.get("error"))
            vs = [_unit(v) for v in self.motor.embed_images([c["jpg"] for c in r["cuadros"]])]
            q = _unit([sum(c) / len(vs) for c in zip(*vs)])
        else:
            q = _unit(self.motor.embed_texts([PREFIJO_CONSULTA + consulta[:400]], max_items=1, max_chars=1000)[0])
        con = self._con()
        try:
            cand = self._candidatos(con, q, limite)
            media, sd = self._z(con, q)
            puntos: dict[int, float] = {i: (s - media) / sd for s, i in cand[: max(200, limite * 20)]}
            # palabras: nombre del archivo y lo que Gemma 4 ya describió antes (aprendido)
            if consulta:
                contenido = TIPO_ARCHIVO.sub("", consulta).strip() or consulta
                raices = sorted({w[:5] for w in re.findall(r"\w{4,}", _norm(contenido)) if w not in VACIAS})[:10]
                if raices:
                    # lo que Gemma 4 describió antes (y el nombre): cada palabra pedida que aparece suma (canta ≈ cantando)
                    try:
                        filas = con.execute("SELECT rowid, nombre, descripcion FROM medios_fts WHERE medios_fts MATCH ? LIMIT 300",
                                            (" OR ".join('"%s"*' % r for r in raices),)).fetchall()
                    except sqlite3.OperationalError:
                        filas = []
                    for i, nombre, desc in filas:
                        texto = {w[:5] for w in re.findall(r"\w{4,}", _norm((nombre or "") + " " + (desc or "")))}
                        hits = sum(1 for r in raices if r in texto)
                        if hits:
                            puntos[i] = puntos.get(i, 0.0) + min(4.0, 0.9 * hits * (len(raices) and hits / len(raices) + 0.5))
                # verificaciones anteriores de consultas iguales o parecidas: sí sube, no baja
                propias = set(raices) if consulta else set()
                for c, i, ok in con.execute("SELECT consulta, medio, coincide FROM aprendido"):
                    otras = {w[:5] for w in re.findall(r"\w{4,}", c) if w not in VACIAS}
                    parecido = len(propias & otras) / max(1, len(propias | otras))
                    if c == _norm(consulta) or parecido >= 0.5:
                        puntos[i] = puntos.get(i, 0.0) + (4.0 if ok else -3.0) * (1.0 if c == _norm(consulta) else parecido)
            if tipo:
                ids = list(puntos)
                if ids:
                    ok_tipo = {r[0] for r in con.execute("SELECT id FROM medios WHERE tipo=? AND id IN (%s)" % ",".join("?" * len(ids)),
                                                          [tipo] + ids)}
                    puntos = {i: s for i, s in puntos.items() if i in ok_tipo}
            mejores = sorted(puntos.items(), key=lambda x: -x[1])[: limite + cuantos_verificar * 2]
            res = []
            for i, z in mejores:
                f = con.execute("SELECT ruta, nombre, tipo, dur, descripcion FROM medios WHERE id=?", (i,)).fetchone()
                if not f or not Path(f[0]).exists():
                    continue
                if parecida_a and _norm(f[0]) == _norm(parecida_a):     # el propio ejemplo no cuenta como resultado
                    continue
                item = {"id": i, "ruta": f[0], "nombre": f[1], "tipo": f[2], "relevancia": round(z, 2),
                        "descripcion": f[4] or "", "coincide": None}
                if f[2] == "video":                                  # en qué momento del video se parece más
                    fr = con.execute("SELECT t, v FROM cuadros WHERE medio=?", (i,)).fetchall()
                    if fr:
                        orden_t = [t for t, _s in sorted(((t, cpu_simd.dot_f32(q, _de16(v))) for t, v in fr), key=lambda x: -x[1])]
                        item["segundo"] = orden_t[0]
                        item["momento"] = _hms(orden_t[0])
                        item["_cuadros"] = orden_t
                    item["duracion"] = _hms(f[3])
                res.append(item)
        finally:
            con.close()
        # Gemma 4 mira las mejores y dice si ES lo que pediste (y qué se ve). Eso se aprende.
        verificados = 0
        if verificar and self.verificador and res:
            pedido = consulta or ("algo parecido a " + Path(parecida_a).name)
            # «video de una mujer cantando» → «una mujer cantando»: el tipo de archivo no es parte de lo que debe verse
            pedido = TIPO_ARCHIVO.sub("", pedido).strip(" ,.") or pedido
            si = 0
            ya = {}
            if consulta:                                             # veredictos ya aprendidos para esta misma consulta
                con = self._con()
                try:
                    ya = {m: (c, s) for m, c, s in con.execute("SELECT medio, coincide, segundo FROM aprendido WHERE consulta=?",
                                                                   (_norm(consulta),)).fetchall()}
                finally:
                    con.close()
            for item in res:
                # revisa los 5 mejores; si ninguno es, sigue hasta 10 antes de rendirse
                if verificados >= cuantos_verificar * 2 or (verificados >= cuantos_verificar and si) or si >= limite:
                    break
                if item["id"] in ya and item["descripcion"]:            # ya lo vio Gemma 4 con esta pregunta: instantáneo
                    c, seg = ya[item["id"]]
                    item["coincide"], item["aprendido"] = bool(c), True
                    if seg is not None and item.get("segundo") is not None:   # el momento que Gemma 4 confirmó
                        item["segundo"], item["momento"] = seg, _hms(seg)
                    verificados += 1
                    si += 1 if item["coincide"] else 0
                    continue
                try:
                    r = self.extractor.cuadros(item["ruta"], item["tipo"], CUADROS_VIDEO, 768)
                    if not r.get("ok"):
                        item["error_verificacion"] = r.get("error", "no se pudo leer")
                        continue
                    # videos: el cuadro más parecido y, si no es, el segundo (otra escena del mismo video)
                    momentos = (item.get("_cuadros") or [None])[:2]
                    for k, t in enumerate(momentos):
                        cuadro = r["cuadros"][0] if t is None else min(r["cuadros"], key=lambda c: abs(c["t"] - t))
                        coincide, desc = self.verificador(cuadro["jpg"], pedido)
                        if t is not None:
                            item["segundo"], item["momento"] = cuadro["t"], _hms(cuadro["t"])
                        if coincide is not False or k == len(momentos) - 1:
                            break
                    item["coincide"], verificados = coincide, verificados + 1
                    si += 1 if coincide else 0
                    if desc:
                        item["descripcion"] = desc
                    self._aprender(item["id"], consulta, coincide, desc, item.get("segundo"))
                except Exception as exc:  # noqa: BLE001 - sin verificación, queda el orden por vectores
                    item["error_verificacion"] = str(exc)[:160]
            res.sort(key=lambda x: (0 if x["coincide"] is True else 1, -x["relevancia"]))
        for x in res:
            x.pop("_cuadros", None)
        descartados = [x for x in res if x["coincide"] is False]       # Gemma 4 los vio y NO son lo pedido
        res = [x for x in res if x["coincide"] is not False][:limite]
        return {"consulta": consulta or None, "parecida_a": parecida_a or None, "resultados": res, "descartados": descartados,
                "verificados": verificados,
                "ms": round((time.perf_counter() - t0) * 1000), **{k: v for k, v in self.conteo().items() if k in ("vistos", "pendientes")}}

    def _aprender(self, mid: int, consulta: str, coincide: bool | None, desc: str, segundo: float | None = None) -> None:
        con = self._con()
        try:
            if desc:
                con.execute("UPDATE medios SET descripcion=? WHERE id=?", (desc[:600], mid))
                n = con.execute("SELECT nombre FROM medios WHERE id=?", (mid,)).fetchone()
                con.execute("INSERT OR REPLACE INTO medios_fts(rowid, nombre, descripcion) VALUES(?,?,?)",
                            (mid, re.sub(r"[_\-.]+", " ", (n[0] if n else "") or ""), desc[:600]))
            if consulta and coincide is not None:
                con.execute("INSERT OR REPLACE INTO aprendido(consulta, medio, coincide, t, segundo) VALUES(?,?,?,?,?)",
                            (_norm(consulta), mid, 1 if coincide else 0, time.time(), segundo))
            con.commit()
        finally:
            con.close()

    # ------------------------------------------------------------------ para el RAG del chat
    def contexto(self, pedido: str, limite: int = 5) -> str:
        """Si el pedido habla de fotos o videos, agrega al contexto los más parecidos (sin verificar: rápido)."""
        if not pedido or not PALABRAS_MEDIO.search(pedido) or self.conteo().get("vistos", 0) < 1:
            return ""
        try:
            r = self.buscar(pedido[:400], limite=limite, verificar=False)
        except Exception:  # noqa: BLE001
            return ""
        lineas = []
        for x in r["resultados"]:
            if x["relevancia"] < 2.0:
                continue
            extra = (" · " + x["tipo"]) + ((" · momento " + x["momento"]) if x.get("momento") else "")
            lineas.append("- %s%s%s" % (x["ruta"], extra, (" — " + x["descripcion"][:160]) if x["descripcion"] else ""))
        if not lineas:
            return ""
        return ("ÍNDICE VISUAL (Embedding Gemma 2 vio estas fotos/videos de la PC y se parecen al pedido; sin verificar. "
                "Para confirmar qué hay en ellas usa la herramienta buscar_medios):\n" + "\n".join(lineas))

    # ------------------------------------------------------------------ estado
    def conteo(self) -> dict[str, Any]:
        con = self._con()
        try:
            filas = dict(((t, e), n) for t, e, n in con.execute("SELECT tipo, estado, COUNT(*) FROM medios GROUP BY tipo, estado"))
            descritos = con.execute("SELECT COUNT(*) FROM medios WHERE descripcion<>''").fetchone()[0]
            aprendidas = con.execute("SELECT COUNT(*) FROM aprendido").fetchone()[0]
        finally:
            con.close()
        g = lambda t, e: filas.get((t, e), 0)  # noqa: E731
        return {"imagenes_vistas": g("imagen", 1), "videos_vistos": g("video", 1), "vistos": g("imagen", 1) + g("video", 1),
                "pendientes": g("imagen", 0) + g("video", 0), "errores": sum(n for (t, e), n in filas.items() if e < 0),
                "descritos_por_gemma4": descritos, "verificaciones_aprendidas": aprendidas}

    def estado(self) -> dict[str, Any]:
        return {**self.conteo(), **self.estado_vivo}
