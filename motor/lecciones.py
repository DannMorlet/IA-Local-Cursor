"""Ajustes de salida aislados por lección para la GRU de Tal."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
import unicodedata
import uuid
import zipfile
from contextlib import closing
from pathlib import Path
from datetime import datetime, timezone

_FORMATO_RESPALDO = "matick-tal-lecciones"
_VERSION_RESPALDO = 1
_MAX_BYTES_RESPALDO = 512 * 1024 * 1024
CONTEXTO_MAX_ENTRENAMIENTO = 4096


def _sha_archivo(ruta: Path) -> str:
    h = hashlib.sha256()
    with Path(ruta).open("rb") as archivo:
        while bloque := archivo.read(1024 * 1024):
            h.update(bloque)
    return h.hexdigest()


def _clave(texto: str) -> str:
    texto = unicodedata.normalize("NFKC", texto).casefold().strip()
    return " ".join(texto.strip("¿¡!?., ").split())


def _validar(texto: str, campo: str) -> str:
    if not isinstance(texto, str) or not texto.strip():
        raise ValueError(f"{campo.capitalize()} debe ser texto no vacío.")
    if len(texto.encode("utf-8")) > 240:
        raise ValueError(f"{campo.capitalize()} no puede superar 240 bytes UTF-8.")
    return texto.strip()


def asegurar_estado_lecciones(con: sqlite3.Connection) -> None:
    """Crea identificadores opacos y estables sin alterar las preguntas guardadas."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS estado_leccion (
            sha TEXT NOT NULL, clave TEXT NOT NULL, leccion_id TEXT NOT NULL UNIQUE,
            retirada_en TEXT, PRIMARY KEY(sha, clave)
        )"""
    )
    faltantes = con.execute(
        """SELECT l.sha,l.clave FROM lecciones l
           LEFT JOIN estado_leccion e ON e.sha=l.sha AND e.clave=l.clave
           WHERE e.leccion_id IS NULL"""
    ).fetchall()
    for sha, clave in faltantes:
        con.execute(
            "INSERT OR IGNORE INTO estado_leccion(sha,clave,leccion_id,retirada_en) VALUES(?,?,?,NULL)",
            (sha, clave, uuid.uuid4().hex),
        )


def contar_tokens_entrada_entrenamiento(pregunta: str, respuesta: str) -> int:
    """Cuenta BOS, plantilla y respuesta con el tokenizador real de Tal (un token por byte UTF-8)."""
    prompt = f"Pregunta: {pregunta}\nTal: "
    return 1 + len(prompt.encode("utf-8")) + len(respuesta.encode("utf-8"))


def validar_contexto_entrenamiento(
    pregunta: str,
    respuesta: str,
    limite: int = CONTEXTO_MAX_ENTRENAMIENTO,
) -> int:
    """Evita comenzar una lección cuya secuencia completa exceda el contexto permitido."""
    maximo = int(limite)
    if maximo < 1:
        raise ValueError("El límite de contexto debe ser mayor que cero.")
    tokens = contar_tokens_entrada_entrenamiento(pregunta, respuesta)
    if tokens > maximo:
        raise ValueError(
            f"Esta lección necesita {tokens} tokens de contexto y el máximo es {maximo}. "
            "Acorta la pregunta o la respuesta antes de entrenar."
        )
    return tokens


class Lecciones:
    def __init__(self, ruta_gguf: str | Path, carpeta_datos: str | Path, sha256: str):
        self.ruta = Path(ruta_gguf)
        self.carpeta = Path(carpeta_datos)
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(sha256)):
            raise ValueError("El SHA-256 debe contener 64 dígitos hexadecimales.")
        self.sha256 = sha256.lower()
        if not self.ruta.is_file():
            raise FileNotFoundError(f"No se encontró el GGUF: {self.ruta}")
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self.db = self.carpeta / "lecciones.sqlite3"
        self._modelo = self._torch = None
        self.metricas = None
        self._en_entrenamiento_lote = False

    def _con(self):
        c = sqlite3.connect(self.db, timeout=30)
        c.execute("CREATE TABLE IF NOT EXISTS lecciones (sha TEXT NOT NULL, clave TEXT NOT NULL, pregunta TEXT NOT NULL, respuesta TEXT NOT NULL, prompt TEXT NOT NULL, adaptador BLOB NOT NULL, PRIMARY KEY(sha,clave))")
        c.execute("CREATE TABLE IF NOT EXISTS actividad_lecciones (id INTEGER PRIMARY KEY AUTOINCREMENT, momento TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, tipo TEXT NOT NULL)")
        asegurar_estado_lecciones(c)
        c.commit()
        return c

    def _cargar(self):
        if self._modelo is not None:
            return
        h = hashlib.sha256()
        with self.ruta.open("rb") as f:
            for b in iter(lambda: f.read(1024 * 1024), b""):
                h.update(b)
        if h.hexdigest() != self.sha256:
            raise ValueError("El SHA-256 del GGUF no coincide; se rechazó cargar lecciones incompatibles.")
        import torch
        from motor.gguf import cargar_tensores_gguf
        from motor.red import TalGPU
        _, pesos = cargar_tensores_gguf(self.ruta, validar_arquitectura=True)
        self._torch = torch
        self._modelo = TalGPU.desde_state_dict(pesos, torch.device("cpu")).eval()

    def listar(self) -> list[dict]:
        with closing(self._con()) as c, c:
            rows = c.execute(
                """SELECT e.leccion_id,l.pregunta,l.respuesta,e.retirada_en
                   FROM lecciones l JOIN estado_leccion e ON e.sha=l.sha AND e.clave=l.clave
                   WHERE l.sha=? ORDER BY l.rowid""",
                (self.sha256,),
            ).fetchall()
        return [
            {"id": identificador, "pregunta": pregunta, "respuesta": respuesta,
             "retirada": retirada_en is not None, "retirada_en": retirada_en}
            for identificador, pregunta, respuesta, retirada_en in rows
        ]


    def _versiones_que_usaron(self, leccion_id: str) -> tuple[list[dict], list[dict]]:
        raiz = self.carpeta / "entrenamiento_continuo"
        manifiestos = [raiz / "manifest.json", *sorted((raiz / "jobs").glob("*/manifest.json"))]
        incluidos, sin_detalle, no_legibles = [], [], []
        for ruta in manifiestos:
            if not ruta.is_file():
                continue
            try:
                manifest = json.loads(ruta.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict):
                    raise ValueError("El manifiesto no contiene un objeto JSON.")
                trabajo_id = str(manifest.get("id") or ruta.parent.name)
                resumen = {"id": trabajo_id, "dataset_sha256": manifest.get("dataset_sha256", "")}
                ids = manifest.get("lecciones_ids")
                if ids is not None and not isinstance(ids, list):
                    raise ValueError("La lista de lecciones del manifiesto no es válida.")
                if isinstance(ids, list) and leccion_id in ids:
                    incluidos.append(resumen)
                elif ids is None and int(manifest.get("lecciones_aprobadas", 0) or 0) > 0:
                    sin_detalle.append(resumen)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                no_legibles.append({"id": ruta.parent.name})
                continue
        return incluidos, sin_detalle, no_legibles

    def cambiar_estado_futuro_entrenamiento(self, leccion_id: str, retirar: bool) -> dict:
        if not re.fullmatch(r"[0-9a-f]{32}", str(leccion_id or "")):
            raise ValueError("No encontré un identificador de lección válido.")
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if retirar else None
        with closing(self._con()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT retirada_en FROM estado_leccion WHERE sha=? AND leccion_id=?",
                (self.sha256, leccion_id),
            ).fetchone()
            if row is None:
                raise ValueError("No encontré esa lección en la biblioteca de este modelo.")
            estaba_retirada = row[0] is not None
            cambio = estaba_retirada != retirar
            if cambio:
                c.execute("UPDATE estado_leccion SET retirada_en=? WHERE sha=? AND leccion_id=?",
                          (timestamp, self.sha256, leccion_id))
                c.execute("INSERT INTO actividad_lecciones(tipo) VALUES(?)",
                          ("retiro_futuro_entrenamiento" if retirar else "reactivacion_futuro_entrenamiento",))
        anteriores, sin_detalle, no_legibles = self._versiones_que_usaron(leccion_id) if retirar else ([], [], [])
        return {"id": leccion_id, "retirada": retirar, "cambio": cambio,
                "versiones_anteriores": anteriores,
                "versiones_anteriores_sin_detalle_por_leccion": sin_detalle,
                "manifiestos_no_legibles": no_legibles}

    @staticmethod
    def _resumir_base_respaldo(ruta_db: Path) -> dict:
        uri = Path(ruta_db).resolve().as_uri() + "?mode=ro"
        try:
            con = sqlite3.connect(uri, uri=True, timeout=15)
        except sqlite3.Error as exc:
            raise ValueError("El respaldo no contiene una base SQLite válida.") from exc
        with closing(con):
            integridad = con.execute("PRAGMA integrity_check").fetchone()
            if not integridad or integridad[0] != "ok":
                raise ValueError("La base del respaldo no pasó la comprobación de integridad.")
            tablas = {fila[0] for fila in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"lecciones", "actividad_lecciones"}.issubset(tablas):
                raise ValueError("El respaldo no pertenece a la biblioteca de lecciones de Tal.")
            columnas = {fila[1] for fila in con.execute("PRAGMA table_info(lecciones)")}
            requeridas = {"sha", "clave", "pregunta", "respuesta", "prompt", "adaptador"}
            if not requeridas.issubset(columnas):
                raise ValueError("La biblioteca del respaldo usa un formato no compatible.")
            por_modelo: dict[str, int] = {}
            for sha, clave, pregunta, respuesta, prompt, adaptador in con.execute(
                "SELECT sha,clave,pregunta,respuesta,prompt,adaptador FROM lecciones"
            ):
                if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                    raise ValueError("El respaldo contiene una huella de modelo inválida.")
                if not all(isinstance(x, str) for x in (clave, pregunta, respuesta, prompt)):
                    raise ValueError("El respaldo contiene una lección incompleta.")
                if not pregunta.strip() or len(pregunta.encode("utf-8")) > 240 or not respuesta.strip() or len(respuesta.encode("utf-8")) > 240:
                    raise ValueError("El respaldo contiene una pregunta o respuesta fuera del límite de Tal.")
                if _clave(pregunta) != clave or prompt != f"Pregunta: {pregunta}\nTal: ":
                    raise ValueError("Una referencia de lección no coincide con su pregunta.")
                if not isinstance(adaptador, (bytes, bytearray, memoryview)) or len(adaptador) == 0:
                    raise ValueError("El respaldo contiene una lección sin su ajuste guardado.")
                por_modelo[sha] = por_modelo.get(sha, 0) + 1
            lecciones_retiradas = 0
            if "estado_leccion" in tablas:
                for sha, clave, leccion_id, retirada_en in con.execute(
                    "SELECT e.sha,e.clave,e.leccion_id,e.retirada_en FROM estado_leccion e"
                ):
                    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                        raise ValueError("El respaldo contiene una huella de modelo inválida en el estado de lección.")
                    if not isinstance(clave, str) or not re.fullmatch(r"[0-9a-f]{32}", str(leccion_id or "")):
                        raise ValueError("El respaldo contiene un identificador de lección inválido.")
                    if con.execute("SELECT 1 FROM lecciones WHERE sha=? AND clave=?", (sha, clave)).fetchone() is None:
                        raise ValueError("El estado del respaldo apunta a una lección inexistente.")
                    if retirada_en is not None and not isinstance(retirada_en, str):
                        raise ValueError("El respaldo contiene una fecha de retiro inválida.")
                    lecciones_retiradas += int(retirada_en is not None)
            actividad: dict[str, int] = {}
            for momento, tipo in con.execute("SELECT momento,tipo FROM actividad_lecciones"):
                if not isinstance(momento, str) or not isinstance(tipo, str) or not tipo:
                    raise ValueError("El respaldo contiene un registro de actividad incompleto.")
                actividad[tipo] = actividad.get(tipo, 0) + 1
        return {"lecciones_por_modelo": dict(sorted(por_modelo.items())),
                "actividad_por_tipo": dict(sorted(actividad.items())),
                "lecciones": sum(por_modelo.values()),
                "lecciones_retiradas": lecciones_retiradas,
                "eventos": sum(actividad.values())}

    @staticmethod
    def _extraer_respaldo(ruta: Path, carpeta_temporal: Path) -> tuple[Path, dict, dict]:
        ruta = Path(ruta)
        carpeta_temporal = Path(carpeta_temporal)
        carpeta_temporal.mkdir(parents=True, exist_ok=True)
        if not ruta.is_file() or ruta.stat().st_size > _MAX_BYTES_RESPALDO:
            raise ValueError("El archivo de respaldo no existe o supera el tamaño permitido.")
        salida_db = Path(carpeta_temporal) / "lecciones.sqlite3"
        try:
            with zipfile.ZipFile(ruta, "r") as archivo:
                miembros = archivo.infolist()
                if len(miembros) != 2 or {m.filename for m in miembros} != {"manifest.json", "lecciones.sqlite3"}:
                    raise ValueError("El respaldo debe contener solo su manifiesto y biblioteca.")
                info_manifest = archivo.getinfo("manifest.json")
                info_db = archivo.getinfo("lecciones.sqlite3")
                if info_manifest.file_size > 64 * 1024 or info_db.file_size > _MAX_BYTES_RESPALDO:
                    raise ValueError("El respaldo supera los límites de lectura.")
                manifest = json.loads(archivo.read(info_manifest).decode("utf-8"))
                if manifest.get("formato") != _FORMATO_RESPALDO or manifest.get("version") != _VERSION_RESPALDO:
                    raise ValueError("El formato de respaldo no es compatible con Matick.")
                digest = hashlib.sha256()
                bytes_escritos = 0
                with archivo.open(info_db, "r") as fuente, salida_db.open("wb") as destino:
                    while bloque := fuente.read(1024 * 1024):
                        bytes_escritos += len(bloque)
                        if bytes_escritos > _MAX_BYTES_RESPALDO:
                            raise ValueError("La base del respaldo supera el tamaño permitido.")
                        digest.update(bloque)
                        destino.write(bloque)
                    destino.flush()
                    os.fsync(destino.fileno())
        except (OSError, zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("El archivo de respaldo está dañado o no se puede leer.") from exc

        sha_db = digest.hexdigest()
        if bytes_escritos != manifest.get("bytes_db") or sha_db != str(manifest.get("sha256_db", "")).casefold():
            raise ValueError("La huella del archivo de respaldo no coincide.")
        resumen = Lecciones._resumir_base_respaldo(salida_db)
        for clave in ("lecciones_por_modelo", "actividad_por_tipo", "lecciones", "eventos"):
            if resumen[clave] != manifest.get(clave):
                raise ValueError("Los conteos del respaldo no coinciden con su manifiesto.")
        if "lecciones_retiradas" in manifest and resumen["lecciones_retiradas"] != manifest["lecciones_retiradas"]:
            raise ValueError("El conteo de lecciones retiradas del respaldo no coincide con su manifiesto.")
        return salida_db, manifest, resumen

    def exportar_respaldo(self, destino: str | Path) -> dict:
        """Crea un archivo .talbackup verificable sin alterar la base de lecciones activa."""
        salida = Path(destino).expanduser().resolve()
        if salida.suffix.casefold() != ".talbackup":
            raise ValueError("Guarda el respaldo con la extensión .talbackup.")
        if salida == self.db.resolve():
            raise ValueError("El archivo de respaldo no puede reemplazar la biblioteca activa.")
        salida.parent.mkdir(parents=True, exist_ok=True)
        self._con().close()  # Asegura el esquema incluso si todavía no hay lecciones.

        with tempfile.TemporaryDirectory(prefix="tal-respaldo-") as temporal:
            carpeta = Path(temporal)
            snapshot = carpeta / "lecciones.sqlite3"
            with closing(self._con()) as fuente, closing(sqlite3.connect(snapshot)) as copia:
                fuente.backup(copia)
            resumen = self._resumir_base_respaldo(snapshot)
            bytes_db = snapshot.stat().st_size
            sha_db = _sha_archivo(snapshot)
            manifest = {
                "formato": _FORMATO_RESPALDO,
                "version": _VERSION_RESPALDO,
                "creado_utc": datetime.now(timezone.utc).isoformat(),
                "sha_tal_actual": self.sha256,
                "bytes_db": bytes_db,
                "sha256_db": sha_db,
                **resumen,
            }
            temporal_salida = salida.with_name(f"{salida.name}.{os.getpid()}.tmp")
            try:
                with zipfile.ZipFile(temporal_salida, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archivo:
                    archivo.write(snapshot, "lecciones.sqlite3")
                    archivo.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True))
                with temporal_salida.open("r+b") as archivo:
                    os.fsync(archivo.fileno())
                # Releer la copia antes de publicarla evita entregar archivos truncados.
                self._extraer_respaldo(temporal_salida, carpeta / "verificacion")
                os.replace(temporal_salida, salida)
            finally:
                try:
                    temporal_salida.unlink(missing_ok=True)
                except OSError:
                    pass

        return {
            "ruta": str(salida),
            "bytes": salida.stat().st_size,
            "sha256": _sha_archivo(salida),
            "lecciones": resumen["lecciones"],
            "lecciones_retiradas": resumen["lecciones_retiradas"],
            "eventos": resumen["eventos"],
            "sha_tal_actual": self.sha256,
        }

    def restaurar_respaldo(self, origen: str | Path) -> dict:
        """Valida y fusiona una copia; nunca elimina ni reemplaza lecciones ya existentes."""
        ruta = Path(origen).expanduser().resolve()
        with tempfile.TemporaryDirectory(prefix="tal-restaurar-") as temporal:
            db_respaldo, manifest, resumen = self._extraer_respaldo(ruta, Path(temporal))
            with closing(self._con()) as destino, closing(sqlite3.connect(db_respaldo)) as fuente:
                destino.execute("BEGIN IMMEDIATE")
                lecciones_agregadas = 0
                for fila in fuente.execute(
                    "SELECT sha,clave,pregunta,respuesta,prompt,adaptador FROM lecciones ORDER BY rowid"
                ):
                    cursor = destino.execute(
                        "INSERT OR IGNORE INTO lecciones(sha,clave,pregunta,respuesta,prompt,adaptador) VALUES(?,?,?,?,?,?)",
                        fila,
                    )
                    lecciones_agregadas += max(0, cursor.rowcount)

                tablas_fuente = {fila[0] for fila in fuente.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                estados_agregados = 0
                if "estado_leccion" in tablas_fuente:
                    for fila in fuente.execute("SELECT sha,clave,leccion_id,retirada_en FROM estado_leccion ORDER BY sha,clave"):
                        cursor = destino.execute(
                            "INSERT OR IGNORE INTO estado_leccion(sha,clave,leccion_id,retirada_en) VALUES(?,?,?,?)", fila)
                        estados_agregados += max(0, cursor.rowcount)
                asegurar_estado_lecciones(destino)

                eventos_agregados = 0
                for momento, tipo in fuente.execute("SELECT momento,tipo FROM actividad_lecciones ORDER BY id"):
                    existe = destino.execute(
                        "SELECT 1 FROM actividad_lecciones WHERE momento=? AND tipo=? LIMIT 1", (momento, tipo)
                    ).fetchone()
                    if not existe:
                        destino.execute("INSERT INTO actividad_lecciones(momento,tipo) VALUES(?,?)", (momento, tipo))
                        eventos_agregados += 1
                if lecciones_agregadas or eventos_agregados:
                    destino.execute("INSERT INTO actividad_lecciones(tipo) VALUES(?)", ("restauracion_respaldo",))
                destino.commit()

        return {
            "lecciones_agregadas": lecciones_agregadas,
            "eventos_agregados": eventos_agregados,
            "lecciones_en_respaldo": resumen["lecciones"],
            "lecciones_retiradas_en_respaldo": resumen["lecciones_retiradas"],
            "estados_agregados": estados_agregados,
            "eventos_en_respaldo": resumen["eventos"],
            "sha256_respaldo": _sha_archivo(ruta),
            "sha_tal_actual": self.sha256,
            "fusion_no_destructiva": True,
            "sha_tal_en_respaldo": manifest.get("sha_tal_actual", ""),
        }

    def _generar(self, prompt: str, adapter=None, limite: int = 260) -> tuple[str, bool]:
        self._cargar()
        torch = self._torch
        from motor.red import BOS, EOS
        modelo = self._modelo
        ts = torch.get_num_threads()
        try:
            if ts > 4:
                torch.set_num_threads(4)
            with torch.inference_mode():
                tokens = torch.tensor([[BOS, *prompt.encode("utf-8")]], dtype=torch.long)
                inicio = time.perf_counter()
                acts, h = modelo.recurrente(modelo.embedding(tokens))
                logits = modelo.salida(acts)
                decodificacion = time.perf_counter()
                salida, eos = [], False
                for _ in range(limite):
                    z = logits[0, -1].float()
                    if adapter is not None:
                        z = z + acts[0, -1].float() @ adapter
                    t = int(z.argmax().item())
                    if t == EOS:
                        eos = True
                        break
                    if t == BOS:
                        break
                    salida.append(t)
                    one = torch.tensor([[t]], dtype=torch.long)
                    act1, h = modelo.recurrente(modelo.embedding(one), h)
                    acts = act1
                    logits = modelo.salida(act1)
            duracion = max(1e-6, time.perf_counter() - decodificacion)
            self.metricas = {
                "tokens_entrada": tokens.numel(), "tokens_salida": len(salida),
                "prefill_ms": round(1000 * (decodificacion - inicio), 2),
                "decode_ms": round(1000 * duracion, 2), "tok_s": round(len(salida) / duracion, 1),
            }
            return bytes(salida).decode("utf-8", "replace"), eos
        finally:
            if torch.get_num_threads() != ts:
                torch.set_num_threads(ts)

    def _ajustar(self, prompt: str, respuesta: str):
        self._cargar()
        torch = self._torch
        from motor.red import BOS, EOS
        p = list(prompt.encode("utf-8"))
        r = list(respuesta.encode("utf-8")) + [EOS]
        seq = [BOS, *p, *r[:-1]]
        with torch.inference_mode():
            acts, _ = self._modelo.recurrente(self._modelo.embedding(torch.tensor([seq], dtype=torch.long)))
            base = self._modelo.salida(acts)[0]
        # Solo filas de activación previas a cada byte objetivo de respuesta / EOS.
        start = len(p) + 1
        X = acts[0, start - 1:start - 1 + len(r)].double()
        targets = torch.tensor(r, dtype=torch.long)
        residual = torch.nn.functional.one_hot(targets, 258).double() * 18.0 - base[start - 1:start - 1 + len(r)].double()
        # Ridge mínimo-norma: X.T @ A aproxima el residual en los estados de respuesta.
        gram = X @ X.T + 0.05 * torch.eye(X.shape[0], dtype=torch.double)
        adapter = X.T @ torch.linalg.solve(gram, residual)
        return adapter.float().contiguous()

    def entrenar(self, pregunta: str, respuesta: str) -> dict:
        pregunta = _validar(pregunta, "pregunta")
        respuesta = _validar(respuesta, "respuesta")
        if not _clave(pregunta):
            raise ValueError("Escribe una pregunta con palabras.")
        validar_contexto_entrenamiento(pregunta, respuesta)
        prompt = f"Pregunta: {pregunta}\nTal: "
        self._cargar()
        with closing(self._con()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT prompt,adaptador FROM lecciones WHERE sha=? AND clave=?", (self.sha256, _clave(pregunta))).fetchone()
            antes = self._generar(old[0], self._deserializar(old[1]))[0] if old else self._generar(prompt)[0]
            adapter = self._ajustar(prompt, respuesta)
            generada, eos = self._generar(prompt, adapter, len(respuesta.encode("utf-8")) + 1)
            if not eos or generada != respuesta:
                raise ValueError("Tal aún no pudo repetir esta respuesta completa. Prueba con una respuesta más corta. Se conservó la versión anterior.")
            blob = self._serializar(adapter)
            c.execute("INSERT INTO lecciones VALUES(?,?,?,?,?,?) ON CONFLICT(sha,clave) DO UPDATE SET pregunta=excluded.pregunta,respuesta=excluded.respuesta,prompt=excluded.prompt,adaptador=excluded.adaptador", (self.sha256, _clave(pregunta), pregunta, respuesta, prompt, blob))
            c.execute(
                """INSERT INTO estado_leccion(sha,clave,leccion_id,retirada_en) VALUES(?,?,?,NULL)
                   ON CONFLICT(sha,clave) DO UPDATE SET retirada_en=NULL""",
                (self.sha256, _clave(pregunta), uuid.uuid4().hex),
            )
            tipo_actividad = "lote" if self._en_entrenamiento_lote else ("correccion" if old else "alta")
            c.execute("INSERT INTO actividad_lecciones(tipo) VALUES(?)", (tipo_actividad,))
            c.commit()
        return {"generada": generada, "antes": antes, "eos": eos}

    def entrenar_lote(self, ejemplos: list[dict]) -> dict:
        if not isinstance(ejemplos, list) or not 1 <= len(ejemplos) <= 100:
            raise ValueError("El archivo debe contener entre 1 y 100 ejemplos.")
        preparados = []
        vistos = {}
        for fila, item in enumerate(ejemplos, 1):
            if not isinstance(item, dict):
                raise ValueError(f"Fila {fila}: el ejemplo debe tener pregunta y respuesta.")
            pregunta = _validar(item.get("pregunta"), "pregunta")
            respuesta = _validar(item.get("respuesta"), "respuesta")
            clave = _clave(pregunta)
            if not clave:
                raise ValueError(f"Fila {fila}: escribe una pregunta con palabras.")
            if clave in vistos:
                tipo = "respuesta distinta" if vistos[clave] != respuesta else "duplicado"
                raise ValueError(f"Fila {fila}: {tipo} para la misma pregunta; corrige el archivo antes de entrenar.")
            vistos[clave] = respuesta
            preparados.append((pregunta, respuesta))

        resultados, errores = [], []
        self._en_entrenamiento_lote = True
        try:
            for fila, (pregunta, respuesta) in enumerate(preparados, 1):
                try:
                    self.entrenar(pregunta, respuesta)
                    resultados.append({"fila": fila, "ok": True})
                except (ValueError, RuntimeError) as exc:
                    errores.append({"fila": fila, "error": str(exc)[:240]})
                    break
        finally:
            self._en_entrenamiento_lote = False
        return {"ok": not errores and len(resultados) == len(preparados),
                "procesados": len(resultados), "total": len(preparados),
                "resultados": resultados, "errores": errores,
                "persistido": bool(resultados)}

    def _serializar(self, a) -> bytes:
        import io
        b = io.BytesIO()
        self._torch.save(a.cpu(), b)
        return b.getvalue()

    def _deserializar(self, b):
        import io
        return self._torch.load(io.BytesIO(b), map_location="cpu", weights_only=True)

    def responder(self, pregunta: str) -> str | None:
        if not isinstance(pregunta, str) or not pregunta.strip() or len(pregunta.encode("utf-8")) > 240:
            return None
        if not self.db.exists():
            return None
        with closing(self._con()) as c, c:
            row = c.execute("SELECT prompt,adaptador FROM lecciones WHERE sha=? AND clave=?", (self.sha256, _clave(pregunta))).fetchone()
        if row is None:
            return None
        self._cargar()
        return self._generar(row[0], self._deserializar(row[1]))[0]
