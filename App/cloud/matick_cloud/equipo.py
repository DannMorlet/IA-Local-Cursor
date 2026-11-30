"""Lectura rápida de todo el equipo para Matick: listar carpetas, medir su peso, leer archivos y buscar texto dentro de ellos.

Solo lectura y solo biblioteca estándar. Pensado para un NVMe rápido: lecturas en paralelo (8 hilos), medición con
varios hilos y presupuesto de lectura configurable (por defecto hasta 2 GB por búsqueda).
Resguardos: no sigue enlaces/uniones, no lee rutas de red, no toca archivos aún en la nube (OneDrive/Drive sin descargar)
y se niega a leer credenciales (.env, claves privadas, tokens, contraseñas, cookies).
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import threading
import time
import zipfile
import zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from .file_index import FileIndex
from . import aritmetica, herramientas_calidad
from .lector import ATTR_NUBE, PROTEGIDO, TEXTO_EXT

HILOS = 24
LEER_MAX = 60000


def _kb(n: float) -> str:
    for unidad, f in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= f:
            return "%.1f %s" % (n / f, unidad)
    return "%d B" % n


def _ruta(valor: Any) -> str:
    texto = os.path.expandvars(str(valor or "").strip().strip('"'))
    if not texto:
        raise ValueError("Falta la ruta.")
    if texto.startswith("\\\\") or texto.startswith("//"):
        raise ValueError("No se leen rutas de red.")
    ruta = os.path.abspath(texto)
    if not os.path.exists(ruta):
        raise ValueError("No existe: %s" % ruta)
    return ruta


def _rango(prefijo: str) -> tuple[str, str]:
    p = prefijo.rstrip("\\") + "\\"
    return p, p[:-1] + "]"  # "]" va justo después de "\" (0x5C): rango del contenido de la carpeta


def _sistema_web():
    """Carga perezosa del módulo cursor/sistema.py para reutilizar búsqueda, SSRF guard y parser YouTube sin duplicar lógica."""
    import importlib.util
    import sys
    mod_name = "_matick_cursor_sistema"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    ruta = Path(__file__).resolve().parents[3] / "MCP" / "servers" / "cursor-mcp" / "cursor-mcp" / "cursor" / "sistema.py"
    if not ruta.is_file():
        return None
    spec = importlib.util.spec_from_file_location(mod_name, str(ruta))
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _elegir_mejor_video_youtube(videos: list[dict[str, Any]], consulta: str) -> dict[str, Any]:
    """Puntúa candidatos por coincidencia con la consulta, evitando Shorts cortos salvo que se pidan, y popularidad."""
    terminos = [t for t in re.findall(r"[a-z0-9áéíóúñ]{3,}", consulta.casefold())]
    quiere_short = "short" in consulta.casefold()
    mejor = videos[0]
    mejor_score = -1.0
    for idx, v in enumerate(videos):
        titulo_low = str(v.get("titulo") or "").casefold()
        hits = sum(1 for t in terminos if t in titulo_low)
        vistas = int(v.get("vistas_num") or 0)
        penal_short = -3.0 if (v.get("es_short") and not quiere_short) else 0.0
        pos_bonus = max(0.0, 2.5 - idx * 0.35)
        pop_bonus = min(3.0, len(str(vistas)) * 0.4) if vistas > 0 else 0.0
        sc = pos_bonus + hits * 1.4 + pop_bonus + penal_short
        if sc > mejor_score:
            mejor_score = sc
            mejor = v
    return mejor


class Equipo:
    def __init__(self, indice: FileIndex) -> None:
        self.indice = indice

    # ------------------------------------------------------------------ listar
    def listar_carpeta(self, ruta: str, limite: int = 40, orden: str = "tamano") -> str:
        base = _ruta(ruta)
        if not os.path.isdir(base):
            raise ValueError("No es una carpeta: %s" % base)
        limite = max(1, min(int(limite or 40), 200))
        hijos: dict[str, tuple[int, int]] = {}
        try:
            con = self.indice._connect()
            try:
                p, fin = _rango(base)
                L = len(p)
                for nombre, total, cuenta in con.execute(
                        "SELECT substr(ruta,?, CASE instr(substr(ruta,?),'\\') WHEN 0 THEN length(ruta) ELSE instr(substr(ruta,?),'\\')-1 END) h, "
                        "SUM(tam), COUNT(*) FROM archivos WHERE ruta COLLATE NOCASE >= ? AND ruta COLLATE NOCASE < ? AND es_dir=0 GROUP BY h",
                        (L + 1, L + 1, L + 1, p, fin)):
                    hijos[nombre.casefold()] = (total or 0, cuenta)
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - sin índice se listan igual, solo sin pesos de carpetas
            pass
        filas = []
        n_dirs = n_files = 0
        total_archivos = 0
        with os.scandir(base) as it:
            for e in it:
                try:
                    es_dir = e.is_dir(follow_symlinks=False)
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if es_dir:
                    n_dirs += 1
                    peso, cuenta = hijos.get(e.name.casefold(), (None, None))
                    filas.append((e.name, True, peso, cuenta, int(st.st_mtime)))
                else:
                    n_files += 1
                    total_archivos += st.st_size
                    filas.append((e.name, False, st.st_size, None, int(st.st_mtime)))
        claves = {"tamano": lambda f: -(f[2] or 0), "nombre": lambda f: f[0].casefold(), "fecha": lambda f: -f[4]}
        filas.sort(key=claves.get(orden, claves["tamano"]))
        out = ["%s — %d carpetas, %d archivos aquí (%s en archivos sueltos). Orden: %s." % (base, n_dirs, n_files, _kb(total_archivos), orden)]
        for nombre, es_dir, peso, cuenta, mt in filas[:limite]:
            fecha = time.strftime("%Y-%m-%d", time.localtime(mt))
            if es_dir:
                extra = ("%s, %s archivos indexados" % (_kb(peso), format(cuenta, ",")) if peso is not None
                         else "peso sin medir (usa tamano_carpeta)")
                out.append("[carpeta] %s — %s — %s" % (nombre, extra, fecha))
            else:
                out.append("[archivo] %s — %s — %s" % (nombre, _kb(peso), fecha))
        if len(filas) > limite:
            out.append("… y %d más (sube el límite o cambia el orden)." % (len(filas) - limite))
        return "\n".join(out)

    # ------------------------------------------------------------------ tamaño exacto (varios hilos)
    def tamano_carpeta(self, ruta: str, segundos: float = 30) -> str:
        base = _ruta(ruta)
        t0 = time.perf_counter()
        limite = t0 + max(3.0, min(float(segundos or 30), 120.0))
        q: queue.Queue = queue.Queue()
        q.put(base)
        lock = threading.Lock()
        acum = {"bytes": 0, "archivos": 0, "carpetas": 0, "errores": 0, "parcial": False}
        grandes: list[tuple[int, str]] = []

        def trabajo() -> None:
            while True:
                try:
                    d = q.get(timeout=0.2)
                except queue.Empty:
                    if q.unfinished_tasks == 0:
                        return
                    continue
                try:
                    if time.perf_counter() > limite:
                        acum["parcial"] = True
                        continue
                    b = a = c = err = 0
                    mayores: list[tuple[int, str]] = []
                    try:
                        with os.scandir(d) as it:
                            for e in it:
                                try:
                                    if e.is_dir(follow_symlinks=False):
                                        if getattr(e, "is_junction", None) and e.is_junction():
                                            continue
                                        c += 1
                                        q.put(e.path)
                                    else:
                                        s = e.stat(follow_symlinks=False).st_size
                                        b += s
                                        a += 1
                                        if s > 200 << 20:
                                            mayores.append((s, e.path))
                                except OSError:
                                    err += 1
                    except OSError:
                        err += 1
                    with lock:
                        acum["bytes"] += b
                        acum["archivos"] += a
                        acum["carpetas"] += c
                        acum["errores"] += err
                        grandes.extend(mayores)
                finally:
                    q.task_done()

        hilos = [threading.Thread(target=trabajo, daemon=True) for _ in range(20)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(max(0.1, limite - time.perf_counter() + 5))
        dt = time.perf_counter() - t0
        grandes.sort(reverse=True)
        out = ["%s: %s en %s archivos y %s carpetas (medido en %.1f s%s)." % (
            base, _kb(acum["bytes"]), format(acum["archivos"], ","), format(acum["carpetas"], ","), dt,
            ", INCOMPLETO por tiempo: sube 'segundos' o mide una subcarpeta" if acum["parcial"] else "")]
        if acum["errores"]:
            out.append("%d elementos sin permiso o inaccesibles." % acum["errores"])
        if grandes:
            out.append("Archivos más grandes (>200 MB):")
            out += ["  %s — %s" % (_kb(s), p) for s, p in grandes[:8]]
        return "\n".join(out)

    # ------------------------------------------------------------------ leer
    @staticmethod
    def _texto_docx(ruta: str) -> str:
        with zipfile.ZipFile(ruta) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "", xml))

    @staticmethod
    def _texto_xlsx(ruta: str) -> str:
        with zipfile.ZipFile(ruta) as z:
            xml = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
        return "\n".join(re.findall(r"<t[^>]*>([^<]*)</t>", xml)[:5000])

    @staticmethod
    def _texto_pdf(datos: bytes, limite: int) -> str:
        """Extracción básica (PDF con texto, sin OCR). En PDF con fuentes especiales puede salir parcial o vacío."""
        escapes = {b"n": b"\n", b"r": b"", b"t": b" ", b"b": b"", b"f": b"", b"(": b"(", b")": b")", b"\\": b"\\"}
        piezas: list[str] = []
        total = 0
        for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", datos, re.S):
            blob = m.group(1)
            try:
                blob = zlib.decompress(blob)
            except Exception:  # noqa: BLE001
                pass
            if b"BT" not in blob:
                continue
            for seg in re.finditer(rb"\((?:\\.|[^\\)])*\)\s*Tj|\[(?:.|\n)*?\]\s*TJ", blob):
                for s in re.findall(rb"\(((?:\\.|[^\\)])*)\)", seg.group(0)):
                    s = re.sub(rb"\\([nrtbf()\\])", lambda x: escapes[x.group(1)], s)
                    s = re.sub(rb"\\([0-7]{1,3})", lambda x: bytes([int(x.group(1), 8) & 255]), s)
                    t = s.decode("latin-1")
                    piezas.append(t)
                    total += len(t)
                piezas.append(" ")
            if total > limite * 2:
                break
        return re.sub(r"[ \t]{2,}", " ", "".join(piezas))

    def leer_archivo(self, ruta: str, desde: int = 0, max_caracteres: int = 12000) -> str:
        r = _ruta(ruta)
        if os.path.isdir(r):
            raise ValueError("Es una carpeta; usa listar_carpeta.")
        if PROTEGIDO.search(r):
            return "Protegido: «%s» parece contener credenciales (claves, tokens, contraseñas). Ábrelo tú si lo necesitas." % os.path.basename(r)
        st = os.stat(r)
        if getattr(st, "st_file_attributes", 0) & ATTR_NUBE:
            return "«%s» está en la nube y no se ha descargado; no lo leo para no consumir tu conexión." % os.path.basename(r)
        max_caracteres = max(200, min(int(max_caracteres or 12000), LEER_MAX))
        desde = max(0, int(desde or 0))
        ext = os.path.splitext(r)[1].lstrip(".").casefold()
        encabezado = "%s (%s, modificado %s)" % (r, _kb(st.st_size), time.strftime("%Y-%m-%d", time.localtime(st.st_mtime)))
        try:
            if ext in TEXTO_EXT or ext == "":
                with open(r, "rb", buffering=1024 * 1024) as f:
                    muestra = f.read(4096)
                    if b"\x00" in muestra and ext == "":
                        return encabezado + "\nArchivo binario: no se puede leer como texto."
                    f.seek(0)
                    datos = f.read(min(st.st_size, 8 << 20))
                texto = datos.decode("utf-8", "replace")
            elif ext == "docx":
                texto = self._texto_docx(r)
            elif ext == "xlsx":
                texto = self._texto_xlsx(r)
            elif ext == "pdf":
                with open(r, "rb") as f:
                    texto = self._texto_pdf(f.read(min(st.st_size, 40 << 20)), desde + max_caracteres)
                if not texto.strip():
                    return encabezado + "\nNo pude extraer texto de este PDF (probablemente son imágenes escaneadas o usa fuentes especiales)."
            else:
                return encabezado + "\nTipo «%s» sin lector de texto. Se puede localizar por nombre con buscar_archivos." % (ext or "desconocido")
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            return encabezado + "\nNo se pudo leer: %s" % str(exc)[:160]
        # Dato exacto para que el modelo no lo confunda con el tamaño en KB ni lo cuente a ojo.
        encabezado = encabezado[:-1] + ", %d líneas, %d caracteres)" % (texto.count("\n") + (1 if texto and not texto.endswith("\n") else 0), len(texto))
        trozo = texto[desde:desde + max_caracteres]
        resto = len(texto) - (desde + len(trozo))
        pie = ("\n… quedan %d caracteres; sigue con desde=%d." % (resto, desde + len(trozo))) if resto > 0 else ""
        return "%s\n---\n%s%s" % (encabezado, trozo, pie)

    # ------------------------------------------------------------------ buscar texto dentro de archivos
    def buscar_en_archivos(self, texto: str, carpeta: str = "C:\\", extensiones: list[str] | None = None,
                           max_resultados: int = 20, presupuesto_mb: int = 2048, segundos: float = 25) -> str:
        terminos = [t.casefold().encode("utf-8") for t in re.findall(r"\S+", str(texto or "")) if len(t) >= 2][:6]
        if not terminos:
            raise ValueError("Escribe el texto que buscas (al menos 2 letras).")
        base = _ruta(carpeta)
        exts = {e.lstrip(".").casefold() for e in (extensiones or [])} or TEXTO_EXT
        if not extensiones:
            try:
                rapido = self.indice.buscar_contenido(texto, base, max_resultados)
            except Exception:  # noqa: BLE001 - si el índice falla se busca en vivo
                rapido = None
            if rapido and rapido["indexados"] > 0:
                return rapido["texto"]
        presupuesto = max(16, min(int(presupuesto_mb or 2048), 16384)) << 20
        max_resultados = max(1, min(int(max_resultados or 20), 100))
        t0 = time.perf_counter()
        limite = t0 + max(3.0, min(float(segundos or 25), 120.0))
        p, fin = _rango(base) if os.path.isdir(base) else (base, base + "\x00")
        con = self.indice._connect()
        try:
            marcas = ",".join("?" * len(exts))
            candidatos = con.execute(
                "SELECT ruta,tam FROM archivos WHERE es_dir=0 AND ext IN (%s) AND tam BETWEEN 1 AND 8388608 AND "
                "ruta COLLATE NOCASE >= ? AND ruta COLLATE NOCASE < ? ORDER BY prio DESC, mtime DESC LIMIT 600000" % marcas,
                list(exts) + [p, fin]).fetchall()
        finally:
            con.close()
        revisados = leidos = 0
        resultados: list[tuple[str, str]] = []
        detenido = "completo"

        def revisar(item: tuple[str, int]) -> tuple[str, str] | None:
            ruta, tam = item
            if PROTEGIDO.search(ruta):
                return None
            try:
                if os.stat(ruta).st_file_attributes & ATTR_NUBE:
                    return None
                with open(ruta, "rb", buffering=1024 * 1024) as f:
                    datos = f.read(tam)
            except OSError:
                return None
            bajo = datos.lower()
            if not all(t in bajo for t in terminos):
                return None
            i = bajo.find(terminos[0])
            a = datos.rfind(b"\n", 0, i) + 1
            b = datos.find(b"\n", i)
            linea = datos[a:b if b != -1 else len(datos)][:220].decode("utf-8", "replace").strip()
            return ruta, linea

        # Tubería continua (sin esperar lotes completos): un archivo lento no frena a los demás.
        pool = ThreadPoolExecutor(HILOS)
        pendientes: set = set()
        siguiente = iter(candidatos)
        agotado = False

        def razon() -> str:
            if len(resultados) >= max_resultados:
                return "ya hay suficientes resultados"
            if leidos >= presupuesto:
                return "alcancé el presupuesto de lectura (%s)" % _kb(presupuesto)
            if time.perf_counter() > limite:
                return "alcancé el tiempo máximo"
            return ""

        try:
            while True:
                parar = razon()
                while not parar and not agotado and len(pendientes) < HILOS * 8:
                    try:
                        item = next(siguiente)
                    except StopIteration:
                        agotado = True
                        break
                    pendientes.add(pool.submit(revisar, item))
                    leidos += item[1]
                    revisados += 1
                    parar = razon()
                if not pendientes:
                    detenido = parar or detenido
                    break
                hechos, pendientes = wait(pendientes, timeout=0.5, return_when=FIRST_COMPLETED)
                for f in hechos:
                    r = f.result()
                    if r:
                        resultados.append(r)
                if parar:
                    detenido = parar
                    hechos, pendientes = wait(pendientes, timeout=1.0)
                    for f in hechos:
                        r = f.result()
                        if r:
                            resultados.append(r)
                    break
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        dt = time.perf_counter() - t0
        cabecera = "Busqué «%s» en %s: %s archivos de texto revisados (%s leídos) en %.1f s — %s." % (
            texto, base, format(revisados, ","), _kb(leidos), dt, detenido)
        if not resultados:
            return cabecera + "\nSin coincidencias."
        return cabecera + "\n" + "\n".join("%d. %s\n     %s" % (i, r, l) for i, (r, l) in enumerate(resultados[:max_resultados], 1))

    # ------------------------------------------------------------------ lo más reciente, abrir y ver
    IMG_EXT = {"png", "jpg", "jpeg", "webp", "bmp", "gif", "heic", "tif", "tiff"}
    VIDEO_EXT = {"mp4", "mkv", "mov", "avi", "wmv", "webm", "m4v"}
    DOC_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "csv", "rtf"}
    AUDIO_EXT = {"mp3", "wav", "flac", "m4a", "ogg"}
    ABRIR_OK = IMG_EXT | VIDEO_EXT | DOC_EXT | AUDIO_EXT

    def _recientes_en(self, carpeta: str, exts: set | None, profundidad: int, tope: int = 80000) -> list[tuple[str, float, int]]:
        salida: list[tuple[str, float, int]] = []
        pila = [(carpeta, 0)]
        vistos = 0
        while pila and vistos < tope:
            d, nivel = pila.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        vistos += 1
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if nivel < profundidad - 1 and not e.name.startswith("."):
                                    pila.append((e.path, nivel + 1))
                                continue
                            ext = e.name.rsplit(".", 1)[-1].casefold() if "." in e.name else ""
                            if exts and ext not in exts:
                                continue
                            st = e.stat(follow_symlinks=False)
                            if getattr(st, "st_file_attributes", 0) & ATTR_NUBE:
                                continue
                            salida.append((e.path, st.st_mtime, st.st_size))
                        except OSError:
                            continue
            except OSError:
                continue
            if len(salida) > 400:
                salida.sort(key=lambda x: -x[1])
                del salida[100:]
        return salida

    def _carpetas_captura_indexadas(self) -> list[str]:
        try:
            con = self.indice._connect()
            try:
                filas = con.execute(
                    "SELECT ruta FROM archivos WHERE es_dir=1 AND prio>=2 AND (nombre LIKE '%screenshot%' OR nombre LIKE '%captura%' "
                    "OR nombre LIKE '%pantallazo%') AND ruta NOT LIKE '%observador%' AND ruta NOT LIKE '%skills%' LIMIT 25").fetchall()
            finally:
                con.close()
            return [r[0] for r in filas if os.path.isdir(r[0])]
        except Exception:  # noqa: BLE001
            return []

    def ultimos(self, tipo: str, n: int = 3) -> list[tuple[str, float, int]]:
        """Los n archivos más recientes de un tipo, mirando las carpetas reales en este momento (no el índice)."""
        tipo = (tipo or "cualquiera").casefold()
        home = Path(os.path.expanduser("~"))
        bases = [home] + [Path(os.environ[k]) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if os.environ.get(k)]
        partes = {
            "captura": [("Pictures", "Screenshots"), ("Imágenes", "Capturas de pantalla"), ("Pictures", "Capturas de pantalla"), ("Videos", "Captures")],
            "descarga": [("Downloads",), ("Descargas",)],
            "foto": [("Pictures",), ("Imágenes",)],
            "video": [("Videos",), ("Vídeos",)],
            "documento": [("Documents",), ("Documentos",)],
        }.get(tipo, [("Downloads",), ("Desktop",), ("Documents",), ("Pictures",)])
        carpetas = [str(b.joinpath(*ps)) for b in bases for ps in partes]
        carpetas = [c for i, c in enumerate(carpetas) if os.path.isdir(c) and c not in carpetas[:i]]
        if tipo == "captura" and not carpetas:
            carpetas = self._carpetas_captura_indexadas()
        exts = {"captura": self.IMG_EXT, "foto": self.IMG_EXT, "video": self.VIDEO_EXT, "documento": self.DOC_EXT}.get(tipo)
        profundidad = 1 if tipo in ("captura", "descarga") else 2
        hallados: list[tuple[str, float, int]] = []
        for c in carpetas:
            hallados += self._recientes_en(c, exts, profundidad)
        hallados.sort(key=lambda x: -x[1])
        salida, vistos = [], set()
        for ruta, mt, tam in hallados:  # OneDrive espeja carpetas: sin duplicados
            clave = (os.path.basename(ruta).casefold(), int(mt), tam)
            if clave in vistos:
                continue
            vistos.add(clave)
            salida.append((ruta, mt, tam))
        return salida[:max(1, min(int(n or 3), 10))]

    def ultimo_archivo(self, tipo: str, cantidad: int = 3) -> str:
        res = self.ultimos(tipo, cantidad)
        if not res:
            return "No encontré archivos de tipo «%s» en las carpetas habituales (puedes decirme la carpeta)." % (tipo or "cualquiera")
        filas = ["%d. %s — %s — %s" % (i, r, time.strftime("%Y-%m-%d %H:%M", time.localtime(mt)), _kb(tam)) for i, (r, mt, tam) in enumerate(res, 1)]
        return "Más reciente(s) de tipo «%s» (revisado ahora mismo en el disco):\n%s" % (tipo or "cualquiera", "\n".join(filas))

    def abrir_archivo(self, ruta: str) -> str:
        r = _ruta(ruta)
        if os.path.isdir(r):
            os.startfile(r)  # noqa: S606 - abrir una carpeta en el Explorador
            return "Abrí la carpeta %s en el Explorador." % r
        ext = os.path.splitext(r)[1].lstrip(".").casefold()
        if ext not in self.ABRIR_OK:
            return "No abro archivos de tipo «%s» (solo imágenes, videos, audio y documentos; nunca programas)." % (ext or "sin extensión")
        os.startfile(r)  # noqa: S606 - con el programa predeterminado del usuario
        return "Abrí %s con el programa predeterminado de Windows." % r

    def ver_imagen(self, ruta: str) -> dict[str, Any]:
        r = _ruta(ruta)
        ext = os.path.splitext(r)[1].lstrip(".").casefold()
        tam = os.path.getsize(r)
        if ext not in ("png", "jpg", "jpeg"):
            return {"content": [{"type": "text", "text": "Solo puedo cargar imágenes PNG o JPG para que el modelo las vea (esta es %s)." % (ext or "desconocida")}], "isError": False}
        if tam > 9 << 20:
            return {"content": [{"type": "text", "text": "La imagen pesa %s; es demasiado grande para analizarla (máximo 9 MB)." % _kb(tam)}], "isError": False}
        with open(r, "rb") as f:
            datos = base64.b64encode(f.read()).decode("ascii")
        return {"content": [{"type": "text", "text": "Imagen cargada: %s (%s)." % (r, _kb(tam))},
                            {"type": "image", "data": datos, "mimeType": "image/png" if ext == "png" else "image/jpeg"}], "isError": False}

    # ------------------------------------------------------------------ música y videos
    @staticmethod
    def buscar_video_youtube(consulta: str) -> tuple[str, str]:
        """(id del mejor video, título) de la búsqueda de YouTube comparando coincidencias y vistas."""
        import urllib.parse
        import urllib.request
        busqueda = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(consulta)
        req = urllib.request.Request(busqueda, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                                                        "Accept-Language": "es-MX,es;q=0.9"})
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read(1_800_000).decode("utf-8", "replace")
        sys_web = _sistema_web()
        if sys_web is not None and hasattr(sys_web, "extraer_videos_youtube"):
            vids = sys_web.extraer_videos_youtube(html, limite=8)
            if vids:
                elegido = _elegir_mejor_video_youtube(vids, consulta)
                return str(elegido["id"]), str(elegido.get("titulo") or "")
        m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', html) or re.search(r'"videoId":"([\w-]{11})"', html)
        if not m:
            raise ValueError("YouTube no devolvió resultados legibles")
        vid = m.group(1)
        tit = re.search(r'"videoId":"%s".{0,600}?"title":\{"runs":\[\{"text":"([^"]{1,160})"' % vid, html, re.S)
        return vid, (tit.group(1).encode("utf-8").decode("unicode_escape", "ignore") if tit else "")

    def reproducir_youtube(self, consulta: str) -> str:
        import urllib.parse
        consulta = (consulta or "").strip()
        if not consulta:
            raise ValueError("Dime qué video quieres ver.")
        busqueda = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(consulta)
        try:
            vid, titulo = self.buscar_video_youtube(consulta)
            os.startfile("https://www.youtube.com/watch?v=" + vid)  # noqa: S606 - navegador predeterminado
            return "Abrí en YouTube la mejor coincidencia para «%s»%s: https://www.youtube.com/watch?v=%s" % (
                consulta, (" — «" + titulo + "»") if titulo else "", vid)
        except Exception as exc:  # noqa: BLE001
            os.startfile(busqueda)  # noqa: S606
            return "No pude elegir el video automáticamente (%s); abrí los resultados de YouTube para «%s»." % (str(exc)[:80], consulta)

    def reproducir_spotify(self, consulta: str) -> str:
        import urllib.parse
        consulta = (consulta or "").strip()
        if not consulta:
            raise ValueError("Dime qué música quieres escuchar.")
        try:
            os.startfile("spotify:search:" + urllib.parse.quote(consulta))  # noqa: S606 - app de Spotify si está instalada
            donde = "la app de Spotify"
        except OSError:
            os.startfile("https://open.spotify.com/search/" + urllib.parse.quote(consulta))  # noqa: S606
            donde = "Spotify Web"
        return ("Abrí %s con la búsqueda «%s». Spotify no deja iniciar una canción desde fuera sin tu cuenta enlazada: "
                "elige el resultado y dale reproducir (o dime y la pongo en YouTube)." % (donde, consulta))

    def control_multimedia(self, accion: str) -> str:
        import ctypes
        teclas = {"pausa": (0xB3, "Pausa/Reanudar"), "reanudar": (0xB3, "Pausa/Reanudar"), "siguiente": (0xB0, "Siguiente"),
                  "anterior": (0xB1, "Anterior"), "subir_volumen": (0xAF, "Subir volumen"), "bajar_volumen": (0xAE, "Bajar volumen"),
                  "silenciar": (0xAD, "Silenciar")}
        if accion not in teclas:
            raise ValueError("Acción no válida: " + str(accion))
        vk, nombre = teclas[accion]
        u = ctypes.windll.user32
        for _ in range(3 if accion in ("subir_volumen", "bajar_volumen") else 1):
            u.keybd_event(vk, 0, 0, 0)
            u.keybd_event(vk, 0, 2, 0)
        return "Envié la tecla multimedia de Windows: %s." % nombre

    # ------------------------------------------------------------------ interfaz de herramientas
    def llamar(self, nombre: str, a: dict[str, Any]) -> dict[str, Any]:
        try:
            if nombre == "listar_carpeta":
                texto = self.listar_carpeta(a.get("ruta"), a.get("limite", 40), a.get("orden", "tamano"))
            elif nombre == "tamano_carpeta":
                texto = self.tamano_carpeta(a.get("ruta"), a.get("segundos", 30))
            elif nombre == "leer_archivo":
                desde = a.get("desde", 0)
                limite = a.get("max_caracteres", 12000)
                relacionados = a.get("relacionados", [])
                if not relacionados:
                    texto = self.leer_archivo(a.get("ruta"), desde, limite)
                else:
                    principal = Path(_ruta(a.get("ruta")))
                    carpeta = principal.parent.resolve()
                    if not isinstance(relacionados, list) or len(relacionados) > 3:
                        raise ValueError("Indica hasta tres archivos relacionados.")
                    rutas = [principal]
                    for nombre_archivo in relacionados:
                        if not isinstance(nombre_archivo, str) or not nombre_archivo or Path(nombre_archivo).name != nombre_archivo or ":" in nombre_archivo:
                            raise ValueError("Usa nombres de archivos de la misma carpeta.")
                        ruta = (carpeta / nombre_archivo).resolve()
                        if ruta.parent != carpeta or not ruta.is_file():
                            raise ValueError("El archivo relacionado debe existir dentro de la misma carpeta.")
                        if ruta not in rutas:
                            rutas.append(ruta)
                    por_archivo = max(200, min(int(limite), 10000) // len(rutas))
                    with ThreadPoolExecutor(max_workers=len(rutas)) as pool:
                        lecturas = [pool.submit(self.leer_archivo, str(ruta), desde, por_archivo) for ruta in rutas]
                        texto = "\n\n".join(lectura.result() for lectura in lecturas)
            elif nombre == "buscar_en_archivos":
                texto = self.buscar_en_archivos(a.get("texto"), a.get("carpeta", "C:\\"), a.get("extensiones"),
                                                a.get("max_resultados", 20), a.get("presupuesto_mb", 2048))
            elif nombre == "ultimo_archivo":
                texto = self.ultimo_archivo(a.get("tipo"), a.get("cantidad", 3))
            elif nombre == "abrir_archivo":
                texto = self.abrir_archivo(a.get("ruta"))
            elif nombre == "ver_imagen":
                return self.ver_imagen(a.get("ruta"))
            elif nombre == "reproducir_youtube":
                texto = self.reproducir_youtube(a.get("consulta"))
            elif nombre == "reproducir_spotify":
                texto = self.reproducir_spotify(a.get("consulta"))
            elif nombre == "control_multimedia":
                texto = self.control_multimedia(a.get("accion"))
            elif nombre == "editar_video_local":
                from . import video_local
                texto = video_local.ejecutar(a.get("accion"), a.get("ruta"), a.get("inicio", 0), a.get("fin"))
            elif nombre == "entrenar_matick_qlora":
                from . import auto_qlora
                if a.get("accion") == "estado":
                    texto = auto_qlora.estado()
                elif a.get("accion") == "iniciar":
                    texto = auto_qlora.iniciar(a.get("ruta"))
                else:
                    raise ValueError("Acción disponible: estado o iniciar.")
            elif nombre == "navegador" and a.get("accion") in _NAV_CONTROL:
                r = nav_comando({"accion": a["accion"], **{k: a[k] for k in _NAV_CAMPOS if k in a}})
                partes = [{"type": "text", "text": str(r.get("texto") or "")}]
                if r.get("imagen"):
                    partes.append({"type": "image", "data": r["imagen"], "mimeType": "image/jpeg"})
                return {"content": partes, "isError": not r.get("ok")}
            elif nombre == "navegador":
                texto = navegador(a.get("accion"), a.get("url"), a.get("consulta"))
            elif nombre == "web_investigar":
                from . import web_investigacion
                texto = web_investigacion.investigar_web_y_videos(
                    consulta=str(a.get("consulta") or ""),
                    url=str(a.get("url") or ""),
                    plataformas=a.get("plataformas"),
                    max_fuentes=int(a.get("max_fuentes") or 4),
                    guardar_rag=bool(a.get("guardar_rag", True)),
                )
            elif nombre == "office_cli":
                from . import office_studio
                r_oc = office_studio.ejecutar_officecli(a.get("argumentos") or "--help", cwd=a.get("cwd"))
                texto = (r_oc.get("salida") or "(sin salida)") + f"\n[código={r_oc['codigo']} · cwd={r_oc['cwd']}]"
            elif nombre == "calcular_exacto":
                texto = aritmetica.calcular(a.get("expresion"))
            elif nombre in herramientas_calidad.NOMBRES:
                return herramientas_calidad.llamar(nombre, a)
            else:
                raise ValueError("Herramienta desconocida: %s" % nombre)
            return {"content": [{"type": "text", "text": texto}], "isError": False}
        except Exception as exc:  # noqa: BLE001 - el modelo recibe un error legible
            return {"content": [{"type": "text", "text": "No se pudo: %s" % str(exc)[:300]}], "isError": True}


def url_navegador(accion: Any, url: Any, consulta: Any) -> str:
    """URL que debe abrir el navegador interno de Matick, o "" si la acción no navega."""
    from urllib.parse import quote_plus, urlsplit
    if accion == "buscar":
        if not isinstance(consulta, str) or not consulta.strip():
            raise ValueError("Escribe qué buscar en «consulta».")
        return "https://www.google.com/search?q=" + quote_plus(consulta.strip()[:300])
    if accion == "abrir":
        if not isinstance(url, str) or not url.strip():
            raise ValueError("Escribe la dirección en «url».")
        url = url.strip()
        if "://" not in url:
            url = "https://" + url
        partes = urlsplit(url)
        if partes.scheme not in ("http", "https") or not partes.netloc:
            raise ValueError("Solo se pueden abrir direcciones http o https.")
        return url[:2000]
    return ""


_NAV_CONTROL = ("clic", "escribir", "tecla", "desplazar", "captura", "nueva", "pestanas", "activar")
_NAV_CAMPOS = ("objetivo", "texto", "x", "y", "tecla", "direccion", "cantidad", "enter", "limpiar", "veces", "url", "indice")


def nav_comando(datos: dict, espera: float = 20.0) -> dict:
    """Manda una orden al navegador interno (la ventana de Matick la ejecuta con eventos de Chromium, sin tocar
    el mouse ni el teclado de Windows) y espera su respuesta."""
    import uuid
    base = Path(__file__).resolve().parents[3] / "datos" / "temporales"
    base.mkdir(parents=True, exist_ok=True)
    comando, resultado = base / "navegador-comando.json", base / "navegador-resultado.json"
    ident = uuid.uuid4().hex
    tmp = base / "navegador-comando.json.tmp"
    tmp.write_text(json.dumps(dict(datos, id=ident), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, comando)
    fin = time.time() + espera
    try:
        while time.time() < fin:
            try:
                r = json.loads(resultado.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                r = None
            if isinstance(r, dict) and r.get("id") == ident:
                return r
            time.sleep(0.15)
    finally:
        try:
            comando.unlink()
        except OSError:
            pass
    return {"ok": False, "texto": "El navegador interno de Matick no respondió (¿está abierta la ventana de Matick Studio LM?)."}


_NAV_PEDIDO = {"t": 0.0}   # cuándo se pidió la última página (para no leer una vieja)


def _extraer_query_url(url: str) -> str:
    """Obtiene el término de búsqueda (?q= o ?search_query=) de una URL de buscador o YouTube."""
    from urllib.parse import parse_qs, urlsplit
    if not url:
        return ""
    qs = parse_qs(urlsplit(url).query)
    for key in ("search_query", "q", "query", "p"):
        vals = qs.get(key)
        if vals and vals[0].strip():
            return vals[0].strip()
    return ""


def _leer_navegador_actual(refrescar: bool = True) -> dict | None:
    if refrescar and time.time() - _NAV_PEDIDO["t"] > 3:  # sin página recién pedida: refrescar texto
        nav_comando({"accion": "texto"}, espera=4)
    ruta = Path(__file__).resolve().parents[3] / "datos" / "temporales" / "navegador-actual.json"
    datos = None
    limite = time.time() + 15 if refrescar else time.time() + 0.5
    while True:
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            datos = None
        if not refrescar or (datos and float(datos.get("t", 0)) >= _NAV_PEDIDO["t"] - 1) or time.time() > limite:
            break
        time.sleep(0.5)
    return datos


def _enriquecer_lectura_navegador(url_actual: str, texto: str) -> str:
    """Complementa navegador(leer) cuando Chromium devuelve texto vacío o una página de búsqueda sin URLs."""
    sys_web = _sistema_web()
    if sys_web is None or not url_actual.startswith(("http://", "https://")):
        return ""
    u_low = url_actual.lower()
    extras: list[str] = []
    try:
        if "youtube.com/results" in u_low:
            res_yt = sys_web._web_leer({"url": url_actual, "max_caracteres": 9000})
            if res_yt:
                extras.append(res_yt)
        elif any(d in u_low for d in ("youtube.com/watch", "youtu.be/", "youtube.com/shorts/", "tiktok.com/", "instagram.com/", "facebook.com/", "fb.watch/")):
            from . import web_investigacion
            lec = web_investigacion.leer_url_inteligente(url_actual, max_caracteres=10000, guardar_rag=True)
            if lec.get("contenido"):
                extras.append(lec["contenido"])
        elif any(d in u_low for d in ("google.com/search", "bing.com/search", "duckduckgo.com/")):
            q = _extraer_query_url(url_actual)
            if q:
                extras.append("Opciones estructuradas de búsqueda para «%s»:\n%s" % (q, sys_web._web_buscar({"consulta": q, "max": 8})))
        elif len(texto.strip()) < 180:
            res_pag = sys_web._web_leer({"url": url_actual, "max_caracteres": 6000})
            if res_pag:
                extras.append("Lectura directa de respaldo:\n" + res_pag)
    except Exception as exc:  # noqa: BLE001 - el navegador sigue devolviendo su texto base si falla red
        extras.append("Nota: no se pudo ampliar lectura en red (%s); usa navegador(accion='captura') si necesitas verlo visualmente." % str(exc)[:120])
    return "\n\n".join(extras)


def navegador(accion: Any, url: Any, consulta: Any) -> str:
    """Navegador interno de Matick (panel derecho). Soporta abrir, buscar, leer enriquecido y comparar opciones."""
    if accion in ("abrir", "buscar"):
        destino = url_navegador(accion, url, consulta)
        _NAV_PEDIDO["t"] = time.time()
        return ("Abriendo %s en el navegador interno de Matick (panel derecho, pestaña Navegador). "
                "Luego usa navegador(accion='leer') o navegador(accion='comparar') para revisar y elegir la mejor opción." % destino)
    if accion == "leer":
        datos = _leer_navegador_actual(refrescar=True)
        if not datos:
            return "El navegador interno todavía no tiene una página cargada. Ábrela primero con accion=abrir o buscar."
        if float(datos.get("t", 0)) < _NAV_PEDIDO["t"] - 1:
            return "La página pedida aún no termina de cargar en el navegador de Matick; espera un poco y vuelve a usar accion=leer."
        url_actual = str(datos.get("url", ""))
        texto = str(datos.get("texto", ""))[:12000]
        extra = _enriquecer_lectura_navegador(url_actual, texto)
        cuerpo = texto if texto else "(texto vacío en Chromium; usa `captura` si hay tabla o tarjetas visuales)"
        if extra:
            cuerpo = (texto + "\n\n" + extra) if texto else extra
        return "Página: %s\nDirección: %s\n\n%s" % (datos.get("titulo", ""), url_actual, cuerpo)
    if accion == "comparar":
        sys_web = _sistema_web()
        if sys_web is None:
            raise RuntimeError("No está disponible el módulo web de comparación.")
        consulta_limpia = str(consulta or "").strip()
        url_explicita = str(url or "").strip()
        datos = None if (consulta_limpia or url_explicita) else _leer_navegador_actual(refrescar=False)
        url_actual = url_explicita or str((datos or {}).get("url") or "").strip()
        q = consulta_limpia or _extraer_query_url(url_actual)
        es_youtube_results = "youtube.com/results" in url_actual.lower()
        pide_youtube = "youtube" in consulta_limpia.lower() and not url_explicita
        if es_youtube_results or (pide_youtube and q):
            objetivo_yt = url_actual if es_youtube_results else (
                "https://www.youtube.com/results?search_query=" + __import__("urllib.parse").parse.quote_plus(q)
            )
            return sys_web._web_leer({"url": objetivo_yt, "max_caracteres": 10000}) + (
                "\n\nElige el mejor candidato comparando relevancia, duración y vistas, y ábrelo con navegador(accion='abrir', url=...) si quieres mostrarlo."
            )
        if q:
            return sys_web._web_buscar({"consulta": q, "max": 8, "comparar": True}) + (
                "\n\nCompara estas fuentes y, si quieres mostrarle la ganadora al usuario, ábrela con navegador(accion='abrir', url=...)."
            )
        if url_actual.startswith(("http://", "https://")):
            return navegador("leer", url_actual, None) + "\n\nSugerencia: si la página muestra tarjetas o tablas visuales, llama también a navegador(accion='captura') para compararlas visualmente."
        raise ValueError("Indica 'consulta' o abre primero una búsqueda/página en el navegador para comparar.")
    raise ValueError("accion debe ser abrir, buscar, leer, comparar, captura, clic, escribir, tecla o desplazar.")


def _t(nombre: str, descripcion: str, props: dict, req: list[str]) -> dict:
    return {"type": "function", "function": {"name": nombre, "description": descripcion,
                                              "parameters": {"type": "object", "properties": props, "required": req}}}


EQUIPO_TOOLS = [
    _t("listar_carpeta", "Muestra el contenido de una carpeta del PC con el peso de cada subcarpeta (rápido, usa el índice). "
       "Úsala cuando la persona escriba una ruta o pida ver qué hay en una carpeta.",
       {"ruta": {"type": "string", "description": "Ruta, p. ej. C:\\IA"},
        "limite": {"type": "integer", "description": "Máximo de elementos (por defecto 40)."},
        "orden": {"type": "string", "enum": ["tamano", "nombre", "fecha"]}}, ["ruta"]),
    _t("tamano_carpeta", "Mide el peso EXACTO de una carpeta recorriéndola con varios hilos (puede tardar unos segundos).",
       {"ruta": {"type": "string"}, "segundos": {"type": "integer", "description": "Tiempo máximo (por defecto 30)."}}, ["ruta"]),
    _t("leer_archivo", "Lee el contenido de un archivo de texto, código, JSON, CSV, DOCX, XLSX o PDF con texto. "
       "Para archivos largos usa 'desde' para continuar. No lee credenciales.",
       {"ruta": {"type": "string"}, "desde": {"type": "integer"}, "max_caracteres": {"type": "integer", "description": "Hasta 60000."},
        "relacionados": {"type": "array", "items": {"type": "string"}, "maxItems": 3,
                         "description": "Opcional. Nombres de hasta tres archivos de la misma carpeta para leer en paralelo junto al principal."}}, ["ruta"]),
    _t("buscar_en_archivos", "Busca un texto DENTRO de los archivos de texto/código de una carpeta (como grep), en paralelo y rápido. "
       "Lee hasta 2 GB por búsqueda. Para buscar por nombre usa buscar_archivos.",
       {"texto": {"type": "string", "description": "Palabras que deben aparecer (todas)."},
        "carpeta": {"type": "string", "description": "Dónde buscar (por defecto C:\\)."},
        "extensiones": {"type": "array", "items": {"type": "string"}, "description": "Opcional, p. ej. [\"py\",\"md\"]."},
        "max_resultados": {"type": "integer"}}, ["texto"]),
]
EQUIPO_TOOLS += [
    _t("ultimo_archivo", "Encuentra el archivo MÁS RECIENTE de un tipo (última captura de pantalla, última descarga, última foto, último video "
       "o documento) mirando las carpetas reales del PC en este momento. Úsala cuando pidan «mi última captura» o algo parecido.",
       {"tipo": {"type": "string", "enum": ["captura", "descarga", "foto", "video", "documento", "cualquiera"]},
        "cantidad": {"type": "integer", "description": "Cuántos devolver (por defecto 3)."}}, ["tipo"]),
    _t("abrir_archivo", "Abre un archivo o carpeta con el programa predeterminado de Windows para que la persona lo VEA (imágenes, videos, "
       "audio, documentos). No ejecuta programas.", {"ruta": {"type": "string"}}, ["ruta"]),
    _t("ver_imagen", "Carga una imagen PNG o JPG para que el modelo la vea y la describa (necesita un modelo con visión cargado).",
       {"ruta": {"type": "string"}}, ["ruta"]),
]
EQUIPO_TOOLS += [
    _t("entrenar_matick_qlora", "Consulta o inicia QLoRA local sobre Gemma E2B base usando ejemplos revisados en JSONL. La base NO es Matick v5. Iniciar solo cuando el usuario lo pida explícitamente e indique el archivo; no instala ni evalúa automáticamente el adaptador.",
       {"accion": {"type": "string", "enum": ["estado", "iniciar"]},
        "ruta": {"type": "string", "description": "Ruta JSONL con mensajes user y assistant revisados; necesaria para iniciar."}}, ["accion"]),
    _t("editar_video_local", "Edita un video local con FFmpeg + Whisper (todo en la PC) y guarda una copia MP4 en Descargas +\\Videos Matick "
       "(el original nunca se toca): informacion; recortar (inicio y fin en segundos); subtitulos (transcribe en español y graba los "
       "subtítulos en el video, también deja un .srt); vertical (9:16 para TikTok/Reels/Shorts con fondo desenfocado); "
       "quitar_silencios (corta las pausas largas); short (vertical + subtítulos de una vez). No elige solo los mejores momentos.",
       {"accion": {"type": "string", "enum": ["informacion", "recortar", "subtitulos", "vertical", "quitar_silencios", "short"]},
        "ruta": {"type": "string", "description": "Ruta del video local."},
        "inicio": {"type": "number", "description": "Inicio del recorte en segundos."},
        "fin": {"type": "number", "description": "Fin del recorte en segundos."}}, ["accion", "ruta"]),
    _t("reproducir_youtube", "Busca en YouTube y reproduce el primer video en el navegador (videos, música, tutoriales). "
       "Úsala cuando pidan «pon un video de…» o «pon X en YouTube».", {"consulta": {"type": "string"}}, ["consulta"]),
    _t("reproducir_spotify", "Abre Spotify con la búsqueda de una canción, artista o playlist. Úsala cuando pidan música en Spotify.",
       {"consulta": {"type": "string"}}, ["consulta"]),
    _t("control_multimedia", "Controla la música o el video que suena: pausa/reanudar, siguiente, anterior, volumen.",
       {"accion": {"type": "string", "enum": ["pausa", "reanudar", "siguiente", "anterior", "subir_volumen", "bajar_volumen", "silenciar"]}},
       ["accion"]),
]
EQUIPO_TOOLS += [
    _t("navegador", "Navegador interno de Matick (Chromium dentro de Matick, panel derecho; la persona lo ve en vivo). Gestiona pestañas: nueva abre otra sin reemplazar, pestanas lista número/título/sitio, activar usa el índice 1-based. "
       "Tienes libertad total dentro de él SIN usar el Escritorio Local ni tocar el mouse o teclado de Windows: "
       "abrir (url), buscar (consulta en Google), leer (texto y resultados estructurados de la página), comparar (analiza resultados de búsqueda o YouTube y lee en paralelo las top 3 fuentes para elegir la mejor opción), captura (imagen para verla), "
       "clic (objetivo = texto del botón/enlace/campo, o x,y de la última captura; veces=2 para doble clic), "
       "escribir (texto; objetivo = campo; enter=true para enviar; limpiar=true para borrar antes), "
       "tecla (enter, tab, escape, borrar, flechas, avpag, ctrl+a…; cantidad para repetir) y desplazar (direccion arriba/abajo, cantidad). "
       "Úsalo para investigar, comparar opciones y abrir la mejor fuente; comprueba con leer, comparar o captura. Nunca compres, pagues, "
       "envíes mensajes ni escribas contraseñas o datos personales sin que la persona lo pida y lo confirme.",
       {"accion": {"type": "string", "enum": ["abrir", "buscar", "leer", "comparar", "captura", "clic", "escribir", "tecla", "desplazar", "nueva", "pestanas", "activar"]},
        "url": {"type": "string"}, "consulta": {"type": "string"},
        "objetivo": {"type": "string", "description": "Texto visible, etiqueta o placeholder del botón, enlace o campo."},
        "texto": {"type": "string", "description": "Texto a escribir."},
        "x": {"type": "number", "description": "X en la última captura."}, "y": {"type": "number", "description": "Y en la última captura."},
        "tecla": {"type": "string"}, "direccion": {"type": "string", "enum": ["abajo", "arriba"]},
        "cantidad": {"type": "integer"}, "indice": {"type": "integer"}, "enter": {"type": "boolean"}, "limpiar": {"type": "boolean"}, "veces": {"type": "integer"}},
       ["accion"]),
    _t("web_investigar", "Investiga en internet como Gemini/Google en múltiples páginas y plataformas (Web, Google News, Wikipedia, "
       "YouTube, Instagram, Facebook, TikTok). Si recibe una URL de video o página, extrae metadatos, capítulos, subtítulos/transcripción pública "
       "y contexto web relacionado; guarda automáticamente el conocimiento limpio (sin basura ni muros de login) en el RAG local `web_conocimiento`.",
       {"consulta": {"type": "string", "description": "Tema o pregunta a investigar en internet y videos."},
        "url": {"type": "string", "description": "URL directa de una página web o video (YouTube, TikTok, Instagram, Facebook) para leer/resumir."},
        "plataformas": {"type": "string", "description": "Opcional: auto, todas, web, google, noticias, wikipedia, youtube, tiktok, instagram, facebook."},
        "max_fuentes": {"type": "integer", "description": "Máximo de fuentes a contrastar (por defecto 4)."},
        "guardar_rag": {"type": "boolean", "description": "Guardar conocimiento verificado en RAG web_conocimiento (por defecto true)."}},
       []),
    _t("office_cli", "Ejecuta OfficeCLI local (`tools\\office\\officecli\\officecli.exe`) para crear, leer, editar, validar o renderizar "
       "documentos reales de Word (.docx), Excel (.xlsx) y PowerPoint (.pptx) sin necesitar Microsoft Office instalado.",
       {"argumentos": {"type": "string", "description": "Subcomando y argumentos de officecli, ej. 'create reporte.docx', 'view archivo.xlsx', 'add doc.docx /body --type paragraph --prop text=\"Hola\"'."},
        "cwd": {"type": "string", "description": "Carpeta de trabajo opcional (por defecto datos\\documentos-office)."}},
       ["argumentos"]),
]
EQUIPO_TOOLS.append(aritmetica.TOOL)
EQUIPO_TOOLS += herramientas_calidad.TOOLS
EQUIPO_NAMES = {t["function"]["name"] for t in EQUIPO_TOOLS}
