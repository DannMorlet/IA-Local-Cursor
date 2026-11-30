"""Cola persistente y configuración de objetivos autónomos de Matick."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import gpu_ram_tuner


ESTADOS = frozenset({
    "pendiente",
    "trabajando",
    "esperando-modelo",
    "pausado",
    "cumplido",
    "detenido",
    "error",
})
TIPOS = frozenset({"trabajo", "investigacion_web", "entrenamiento_tal", "pdf"})
CANALES = frozenset({
    "trabajo",
    "chat",
    "mascota",
    "api",
    "hermes",
    "gemini",
    "openjarvis",
    "tal",
})
MOTORES = frozenset({
    "auto",
    "local",
    "hermes",
    "gemini",
    "openjarvis",
    "freellmapi",
    "provider",
})

CONFIG_DEFECTO: dict[str, Any] = {
    "forzar_chat": False,
    "forzar_trabajo": False,
    "forzar_mascota": False,
    "forzar_api": False,
    "motor_predeterminado": "auto",
    "notificar_mascota": True,
    "continuo_por_defecto": True,
}


def normalizar_canal(valor: Any, defecto: str = "trabajo") -> str:
    limpio = str(valor or "").strip().lower()
    return limpio if limpio in CANALES else defecto


def normalizar_motor(valor: Any, defecto: str = "auto") -> str:
    limpio = str(valor or "").strip().lower()
    return limpio if limpio in MOTORES else defecto


def leer_config(path: str | Path) -> dict[str, Any]:
    cfg = dict(CONFIG_DEFECTO)
    ruta = Path(path)
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(datos, dict):
            for clave in (
                "forzar_chat",
                "forzar_trabajo",
                "forzar_mascota",
                "forzar_api",
                "notificar_mascota",
                "continuo_por_defecto",
            ):
                if clave in datos:
                    cfg[clave] = bool(datos[clave])
            if "motor_predeterminado" in datos:
                cfg["motor_predeterminado"] = normalizar_motor(datos["motor_predeterminado"])
    except (OSError, ValueError, TypeError):
        pass
    return cfg


def guardar_config(path: str | Path, cambios: dict[str, Any]) -> dict[str, Any]:
    ruta = Path(path)
    actual = leer_config(ruta)
    if isinstance(cambios, dict):
        for clave in (
            "forzar_chat",
            "forzar_trabajo",
            "forzar_mascota",
            "forzar_api",
            "notificar_mascota",
            "continuo_por_defecto",
        ):
            if clave in cambios:
                actual[clave] = bool(cambios[clave])
        if "motor_predeterminado" in cambios:
            actual["motor_predeterminado"] = normalizar_motor(cambios["motor_predeterminado"])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(actual, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)
    return actual


def forzar_para_canal(config: dict[str, Any] | None, canal: str) -> bool:
    cfg = config or CONFIG_DEFECTO
    c = normalizar_canal(canal, "trabajo")
    if c == "chat":
        return bool(cfg.get("forzar_chat"))
    if c == "trabajo":
        return bool(cfg.get("forzar_trabajo"))
    if c == "mascota":
        return bool(cfg.get("forzar_mascota"))
    if c in ("api", "hermes", "gemini", "openjarvis", "tal"):
        return bool(cfg.get("forzar_api"))
    return False


class ObjetivosStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._con()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS objetivos ("
                "id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL, "
                "tipo TEXT NOT NULL, estado TEXT NOT NULL, continuo INTEGER NOT NULL DEFAULT 0, "
                "prioridad INTEGER NOT NULL DEFAULT 100, metadata TEXT NOT NULL DEFAULT '{}', "
                "progreso TEXT NOT NULL DEFAULT '{}', creado TEXT NOT NULL, actualizado TEXT NOT NULL, "
                "request_key TEXT)"
            )
            columnas = {str(fila[1]) for fila in db.execute("PRAGMA table_info(objetivos)")}
            if "request_key" not in columnas:
                db.execute("ALTER TABLE objetivos ADD COLUMN request_key TEXT")
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_objetivos_estado_prioridad "
                "ON objetivos(estado, prioridad, creado)"
            )
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_objetivos_request_key "
                "ON objetivos(request_key) WHERE request_key IS NOT NULL AND request_key <> ''"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS chat_requests ("
                "actor TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, "
                "estado TEXT NOT NULL, creado TEXT NOT NULL, actualizado TEXT NOT NULL, "
                "PRIMARY KEY(actor, request_id))"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_chat_requests_actualizado ON chat_requests(actualizado)")

    def _con(self) -> sqlite3.Connection:
        return gpu_ram_tuner.optimizar_sqlite_dram(
            sqlite3.connect(self.path, timeout=30),
            mmap_bytes=67_108_864,
            cache_kib=16_384,
        )

    @staticmethod
    def _ahora() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def iniciar_solicitud_chat(self, actor: str, request_id: str, fingerprint: str) -> str:
        """Reserva una orden de chat una sola vez; las claves se conservan 30 días."""
        actor = str(actor or "").strip()[:80]
        request_id = str(request_id or "").strip()
        fingerprint = str(fingerprint or "").strip()
        if not actor or not request_id or len(request_id) > 128:
            raise ValueError("Actor o ID de solicitud inválido.")
        if not fingerprint or len(fingerprint) > 128:
            raise ValueError("Huella de solicitud inválida.")
        ahora = datetime.now(timezone.utc)
        now = ahora.isoformat(timespec="seconds")
        from datetime import timedelta
        vencido = (ahora - timedelta(days=30)).isoformat(timespec="seconds")
        with closing(self._con()) as db, db:
            db.execute("DELETE FROM chat_requests WHERE actualizado < ?", (vencido,))
            insertado = db.execute(
                "INSERT OR IGNORE INTO chat_requests(actor,request_id,fingerprint,estado,creado,actualizado) "
                "VALUES(?,?,?,'en_proceso',?,?)",
                (actor, request_id, fingerprint, now, now),
            ).rowcount
            if insertado == 1:
                return "nueva"
            fila = db.execute(
                "SELECT fingerprint,estado FROM chat_requests WHERE actor=? AND request_id=?",
                (actor, request_id),
            ).fetchone()
            if not fila:
                raise sqlite3.DatabaseError("No se pudo reservar la solicitud.")
            if str(fila[0]) != fingerprint:
                return "conflicto"
            return str(fila[1])

    def finalizar_solicitud_chat(self, actor: str, request_id: str) -> None:
        with closing(self._con()) as db, db:
            db.execute(
                "UPDATE chat_requests SET estado='finalizada',actualizado=? WHERE actor=? AND request_id=?",
                (self._ahora(), str(actor or "").strip()[:80], str(request_id or "").strip()[:128]),
            )

    def crear(
        self,
        titulo: str,
        detalle: str = "",
        tipo: str = "trabajo",
        continuo: bool = False,
        prioridad: int = 100,
        metadata: dict[str, Any] | None = None,
        request_key: str | None = None,
    ) -> dict[str, Any]:
        titulo = str(titulo or "").strip()
        if not 1 <= len(titulo) <= 1500:
            raise ValueError("El objetivo debe tener entre 1 y 1500 caracteres.")
        detalle = str(detalle or "").strip()[:8000]
        if tipo not in TIPOS:
            raise ValueError("Tipo de objetivo desconocido.")
        if isinstance(prioridad, bool) or not isinstance(prioridad, int) or not 1 <= prioridad <= 1000:
            raise ValueError("Prioridad inválida.")
        request_key = str(request_key or "").strip() or None
        if request_key and len(request_key) > 192:
            raise ValueError("La clave de reintento es demasiado larga.")
        now = self._ahora()
        meta_limpia = dict(metadata or {})
        obj = {
            "id": uuid.uuid4().hex,
            "titulo": titulo,
            "detalle": detalle,
            "tipo": tipo,
            "estado": "pendiente",
            "continuo": bool(continuo),
            "prioridad": prioridad,
            "metadata": meta_limpia,
            "progreso": {},
            "creado": now,
            "actualizado": now,
        }
        existente_id = None
        try:
            with closing(self._con()) as db, db:
                if request_key:
                    fila = db.execute("SELECT id FROM objetivos WHERE request_key=?", (request_key,)).fetchone()
                    existente_id = str(fila[0]) if fila else None
                if not existente_id:
                    db.execute(
                        "INSERT INTO objetivos(id,titulo,detalle,tipo,estado,continuo,prioridad,"
                        "metadata,progreso,creado,actualizado,request_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            obj["id"],
                            titulo,
                            detalle,
                            tipo,
                            "pendiente",
                            int(bool(continuo)),
                            prioridad,
                            json.dumps(meta_limpia, ensure_ascii=False),
                            "{}",
                            now,
                            now,
                            request_key,
                        ),
                    )
        except sqlite3.IntegrityError:
            # Otra solicitud simultánea pudo insertar la misma clave después de nuestro SELECT.
            if not request_key:
                raise
            with closing(self._con()) as db:
                fila = db.execute("SELECT id FROM objetivos WHERE request_key=?", (request_key,)).fetchone()
            existente_id = str(fila[0]) if fila else None
            if not existente_id:
                raise
        if existente_id:
            existente = self.obtener(existente_id)
            if existente:
                if (existente["titulo"], existente["detalle"], existente["tipo"]) != (titulo, detalle, tipo):
                    raise ValueError("La clave de reintento ya pertenece a otra solicitud.")
                return {**existente, "_reutilizado": True}
        return obj

    def listar(self, limite: int = 100) -> list[dict[str, Any]]:
        limite = max(1, min(int(limite or 100), 500))
        with closing(self._con()) as db:
            db.row_factory = sqlite3.Row
            filas = db.execute(
                "SELECT * FROM objetivos ORDER BY CASE estado "
                "WHEN 'trabajando' THEN 0 WHEN 'esperando-modelo' THEN 1 "
                "WHEN 'pendiente' THEN 2 WHEN 'pausado' THEN 3 "
                "WHEN 'detenido' THEN 4 WHEN 'error' THEN 5 ELSE 6 END, "
                "prioridad ASC, creado DESC LIMIT ?",
                (limite,),
            ).fetchall()
        return [self._row(row) for row in filas]

    def obtener(self, objetivo_id: str) -> dict[str, Any] | None:
        with closing(self._con()) as db:
            db.row_factory = sqlite3.Row
            fila = db.execute("SELECT * FROM objetivos WHERE id=?", (str(objetivo_id),)).fetchone()
        return self._row(fila) if fila else None

    def siguiente(self) -> dict[str, Any] | None:
        with closing(self._con()) as db:
            db.row_factory = sqlite3.Row
            fila = db.execute(
                "SELECT * FROM objetivos WHERE estado='pendiente' "
                "ORDER BY prioridad ASC, creado ASC LIMIT 1"
            ).fetchone()
        return self._row(fila) if fila else None

    def actualizar_estado(
        self,
        objetivo_id: str,
        estado: str,
        progreso: dict[str, Any] | None = None,
        metadata_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if estado not in ESTADOS:
            raise ValueError("Estado de objetivo desconocido.")
        actual = self.obtener(objetivo_id)
        if actual is None:
            raise ValueError("Objetivo no encontrado.")
        metadata = dict(actual["metadata"])
        if metadata_extra:
            metadata.update(metadata_extra)
        progreso_nuevo = dict(actual["progreso"])
        if progreso:
            progreso_nuevo.update(progreso)
        now = self._ahora()
        with closing(self._con()) as db, db:
            db.execute(
                "UPDATE objetivos SET estado=?, progreso=?, metadata=?, actualizado=? WHERE id=?",
                (
                    estado,
                    json.dumps(progreso_nuevo, ensure_ascii=False),
                    json.dumps(metadata, ensure_ascii=False),
                    now,
                    str(objetivo_id),
                ),
            )
        actualizado = self.obtener(objetivo_id)
        if actualizado is None:
            raise ValueError("Objetivo no encontrado después de actualizar.")
        return actualizado

    def preparar_para_iniciar(self, objetivo_id: str) -> dict[str, Any]:
        actual = self.obtener(objetivo_id)
        if actual is None:
            raise ValueError("Objetivo no encontrado.")
        return self.actualizar_estado(objetivo_id, "pendiente")

    def detener_todos(self) -> int:
        now = self._ahora()
        with closing(self._con()) as db, db:
            cur = db.execute(
                "UPDATE objetivos SET estado='detenido', actualizado=? "
                "WHERE estado IN ('pendiente','trabajando','esperando-modelo','pausado')",
                (now,),
            )
            return int(cur.rowcount)

    def borrar(self, objetivo_id: str) -> bool:
        with closing(self._con()) as db, db:
            cur = db.execute("DELETE FROM objetivos WHERE id=?", (str(objetivo_id),))
            return cur.rowcount > 0

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "titulo": row["titulo"],
            "detalle": row["detalle"],
            "tipo": row["tipo"],
            "estado": row["estado"],
            "continuo": bool(row["continuo"]),
            "prioridad": row["prioridad"],
            "metadata": json.loads(row["metadata"] or "{}"),
            "progreso": json.loads(row["progreso"] or "{}"),
            "creado": row["creado"],
            "actualizado": row["actualizado"],
        }
