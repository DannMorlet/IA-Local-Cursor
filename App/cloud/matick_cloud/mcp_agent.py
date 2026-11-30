"""Selección local de servidores y herramientas para un turno de Trabajo."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re
from threading import Lock
import time
import unicodedata

from .mcp_runtime import McpRuntimeError


def _normal(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))


# Vocabulario del catálogo compacto de Cursor. Los nombres de otros servidores
# se puntúan por el nombre y la descripción que entregan en tools/list.
_INTENTS = (
    (r"^\s*crear\s*\(", ("archivo_escribir",)),
    (r"\b(pantalla|captura|monitor|escritorio)\b", ("pantalla_ver", "pantalla_zoom")),
    (r"\b(ventanas?|programas abiertos)\b", ("ventana_listar",)),
    (r"\b(lee|leer|contenido|dice)\b.*\b(archivo|fichero|readme)\b", ("archivo_leer",)),
    (r"\b(lista|listar|muestra|que hay)\b.*\b(carpeta|directorio|descargas)\b", ("archivo_listar",)),
    (r"\b(editar|edita|modifica|corrige|reemplaza|sustituye|cambia)\b", ("archivo_editar", "codigo_archivo_leer", "codigo_cambio_aplicar")),
    (r"\b(guarda|escribe|crear|crea)\b.*\b(archivo|fichero)\b", ("archivo_escribir",)),
    (r"\b(codigo|depura|programacion|compila)\b", ("codigo_archivo_leer", "codigo_revision_profunda")),
    (r"\b(noticias|internet|web|investiga|sitio)\b", ("web_buscar", "web_leer")),
    (r"\b(clic|click|raton|mouse)\b", ("raton_clic", "accion_y_ver")),
    (r"\b(teclado|tecla|pulsa)\b", ("teclado_tecla",)),
    (r"\b(permisos?|modo manual|estado de cursor)\b", ("permisos_estado", "cursor_estado")),
    (r"\b(herramientas|catalogo)\b", ("cursor_herramientas",)),
)
_STOP = frozenset("para puedes favor como desde dime necesito hacer quiero sobre esta este esto archivo de la el los las con una por del mi que mcp".split())
# Operaciones completas que ya resuelven herramientas propias de Trabajo.
# Los pedidos compuestos y los servidores pedidos expresamente conservan MCP.
_NATIVE = re.compile(
    r"^(?:por favor\s+)?(?:"
    r"(?:fusiona|combina|une)\b.*\bpdfs?\b|"
    r"(?:consulta|revisa|dime)\b.*\b(?:pulso|pasos|bpm)\b|"
    r"(?:busca|encuentra|localiza)(?:me)?\s+(?:(?:el|los|mis?|un)\s+)?archivos?\b.*)"
)
_MULTISTEP = re.compile(r"[;\n]|\b(?:y|luego|despues|tambien|ademas)\b")
_DOMAINS = {
    "codigo": ("codigo_",), "multimedia": ("pantalla_", "archivo_"),
    "web": ("web_",), "trabajo": (),
}


def _rank(rows, text, domain, limit):
    words = set(re.findall(r"[a-z0-9]{3,}", text)) - _STOP
    preferred = {name for regex, names in _INTENTS if re.search(regex, text) for name in names}
    explicit = set(re.findall(r"[a-z0-9_]+", text))
    scores = []
    for row in rows:
        name = row["name"]
        parts = set(re.findall(r"[a-z0-9]+", _normal(name)))
        desc = set(re.findall(r"[a-z0-9]{3,}", _normal(str(row.get("description", ""))[:500])))
        score = (100 if name.casefold() in explicit else 0) + (30 if name in preferred else 0)
        score += len(words & parts) * 6 + len(words & desc)
        if name.startswith(_DOMAINS.get(domain, ())):
            score += 3
        if score:
            scores.append((score, name, row))
    scores.sort(key=lambda x: (-x[0], x[1]))
    return [row for _, _, row in scores[:limit]]


class IntelligentMcpAgent:
    def __init__(self, registry, cursor, *, ttl=90.0, clock=time.monotonic, limit=6):
        self.registry = registry
        self.cursor = cursor
        self.ttl = ttl
        self.clock = clock
        self.limit = limit
        self._catalogs = {}
        self._locks = {}
        self._lock = Lock()
        self._stats = Counter()
        self._last_error = None

    def _record(self, **changes):
        with self._lock:
            self._stats.update(changes)

    def fast_path(self):
        self._record(trivial_work_turns=1)

    def snapshot(self):
        with self._lock:
            return {"counters": dict(self._stats), "ttl_seconds": self.ttl,
                    "max_tools": self.limit, "last_discovery_error": self._last_error}

    def _catalog(self, server):
        with self._lock:
            lock = self._locks.setdefault(server, Lock())
        if not lock.acquire(timeout=3):
            raise McpRuntimeError("Ocupado el descubrimiento MCP.")
        try:
            version = self.registry.version()
            entry = self._catalogs.get(server)
            if entry and entry[0] == version and self.clock() < entry[1]:
                self._record(cache_hits=1)
                return entry[2]
            start = self.clock()
            self._record(list_requests=1)
            try:
                rows = self.registry.list_tools(server)
            finally:
                self._record(list_ms=round((self.clock() - start) * 1000, 2))
            if version != self.registry.version():
                raise McpRuntimeError("La configuración MCP cambió durante el descubrimiento.")
            self._catalogs[server] = (version, self.clock() + self.ttl, rows)
            return rows
        finally:
            lock.release()

    def select(self, text, decision=None, *, needs_tools=False, excluded=(), threshold=0.95):
        """Usa el resultado del clasificador de este turno. No inicia inferencia."""
        text = _normal(text[:5000])
        if not text.strip() or re.search(r"\b(sin (?:usar )?herramientas|no (?:uses|utilices) herramientas)\b", text):
            self._record(skipped=1)
            return []
        domain = ""
        if decision and decision.get("confianza", 0) >= threshold:
            domain = decision.get("tipo", "")
            self._record(decision_reused=1)
        try:
            servers = list(self.registry.candidate_servers(text))
        except (McpRuntimeError, OSError, ValueError) as exc:
            self._discovery_failed("registro", exc)
            return []
        if not servers and _NATIVE.search(text) and not _MULTISTEP.search(text):
            self._record(native_only=1)
            return []
        if not servers and (needs_tools or domain in _DOMAINS):
            servers = [self.cursor.name]
        if not servers:
            self._record(skipped=1)
            return []
        ranked = []
        for server in dict.fromkeys(servers):
            try:
                catalog = self._catalog(server)
            except (McpRuntimeError, OSError, ValueError) as exc:
                self._discovery_failed(server, exc)
                continue
            eligible = [row for row in catalog if row["name"] not in excluded]
            best = _rank(eligible, text, domain, self.limit)
            if not best:
                if server == self.cursor.name:
                    best = [r for r in eligible if r["name"] in {"cursor_herramientas", "cursor_llamar"}]
                else:
                    best = eligible[:self.limit]
            ranked.append(best)
        # Distribuye los cupos cuando la solicitud nombra varios servidores.
        selected = [items[i] for i in range(self.limit) for items in ranked if i < len(items)][:self.limit]
        self._record(selections=1, tools_selected=len(selected))
        return deepcopy(selected)

    def _discovery_failed(self, server, exc):
        with self._lock:
            self._stats["discovery_errors"] += 1
            self._last_error = {"server": server, "type": type(exc).__name__, "detail": str(exc)[:200]}

    def list_tools(self):
        """Catálogo Cursor para las pantallas que solicitan inventario explícito."""
        return deepcopy(self._catalog(self.cursor.name))

    def call_tool(self, name, arguments):
        start = self.clock()
        self._record(calls=1)
        try:
            result = self.registry.call_tool(name, arguments)
            if result.get("isError"):
                self._record(call_errors=1)
            return result
        except Exception:
            self._record(call_errors=1)
            raise
        finally:
            self._record(call_ms=round((self.clock() - start) * 1000, 2))

    def is_configured(self):
        return self.cursor.is_configured()

    def is_running(self):
        return self.registry.is_running()

    def close(self):
        self.registry.close()
