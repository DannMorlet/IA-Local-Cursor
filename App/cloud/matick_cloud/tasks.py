"""Tablero de trabajo persistente estilo Codex (no ejecuta comandos remotos)."""
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from . import gpu_ram_tuner


class TaskStore:
    def __init__(self, path):
        self.path = path
        with closing(self._con()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS tasks ("
                       "id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
                       "detail TEXT NOT NULL, status TEXT NOT NULL, "
                       "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")

    def _con(self) -> sqlite3.Connection:
        return gpu_ram_tuner.optimizar_sqlite_dram(
            sqlite3.connect(self.path, timeout=15),
            mmap_bytes=33_554_432,
            cache_kib=8_192,
        )

    def list(self):
        with closing(self._con()) as db, db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 100").fetchall()
        return [dict(row) for row in rows]
    def create(self, title, detail=""):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120 or (
            not isinstance(detail, str) or len(detail) > 2000):
            raise ValueError("Título o detalle inválido")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._con()) as db, db:
            cursor = db.execute("INSERT INTO tasks(title,detail,status,created_at,updated_at) "
                                "VALUES(?,?,?,?,?)",
                                (title.strip(), detail, "todo", now, now))
            return {"id": cursor.lastrowid, "title": title.strip(),
                    "detail": detail, "status": "todo", "created_at": now}
    def rename(self, task_id, title):
        if type(task_id) is not int or task_id < 1 or not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError("ID o título de tarea inválido")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._con()) as db, db:
            result = db.execute("UPDATE tasks SET title=?, updated_at=? WHERE id=?", (title.strip(), now, task_id))
            if not result.rowcount:
                raise ValueError("Tarea no encontrada")
        return {"id": task_id, "title": title.strip()}
    def set_status(self, task_id, status):
        if type(task_id) is not int or task_id < 1 or status not in ("todo","doing","done"):
            raise ValueError("ID o estado de tarea inválido")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._con()) as db, db:
            result = db.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=?",
                                (status, now, task_id))
            if not result.rowcount:
                raise ValueError("Tarea no encontrada")
        return {"id": task_id, "status": status}
