"""Catálogo real de herramientas de Matick: qué hay, si está activa y dónde vive su código."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any
from .agentes import REVISION_CODIGO_TOOL


class Herramientas:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.path = self.root / "datos" / "configuracion" / "herramientas.json"
        self._lock = threading.Lock()
        self._mcp_cache: tuple[float, list[dict[str, Any]], str] | None = None

    # ------------------------------------------------------------------ estado activa / desactivada
    def desactivadas(self) -> set[str]:
        try:
            datos = json.loads(self.path.read_text(encoding="utf-8"))
            lista = datos.get("desactivadas", [])
            return {n for n in lista if isinstance(n, str)}
        except (OSError, ValueError, AttributeError):
            return set()

    def fijar(self, nombre: str, activa: bool) -> None:
        if not isinstance(nombre, str) or not 1 <= len(nombre) <= 128:
            raise ValueError("Nombre de herramienta no válido.")
        with self._lock:
            off = self.desactivadas()
            (off.discard if activa else off.add)(nombre)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporal = self.path.with_suffix(".tmp")
            temporal.write_text(json.dumps({"desactivadas": sorted(off)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(temporal, self.path)

    # ------------------------------------------------------------------ catálogo
    def _relativa(self, ruta: Path) -> str:
        try:
            return str(ruta.resolve().relative_to(self.root))
        except ValueError:
            return str(ruta)

    @staticmethod
    def _linea(archivo: Path, nombre: str, patron: str | None = None) -> int | None:
        import re
        try:
            rx = re.compile(patron % re.escape(nombre)) if patron else None
            for i, texto in enumerate(archivo.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx is not None:
                    if rx.search(texto):
                        return i
                elif ('"%s"' % nombre) in texto or ("'%s'" % nombre) in texto or ("def %s(" % nombre) in texto:
                    return i
        except OSError:
            pass
        return None

    @staticmethod
    def _parametros(esquema: Any) -> list[dict[str, Any]]:
        if not isinstance(esquema, dict):
            return []
        props = esquema.get("properties") or {}
        req = set(esquema.get("required") or [])
        salida = []
        for nombre, p in props.items():
            p = p if isinstance(p, dict) else {}
            tipo = p.get("type", "")
            if isinstance(tipo, list):
                tipo = "/".join(map(str, tipo))
            if p.get("enum"):
                tipo = "uno de: " + ", ".join(map(str, p["enum"]))[:120]
            salida.append({"nombre": nombre, "tipo": str(tipo), "requerido": nombre in req,
                           "descripcion": str(p.get("description", ""))[:300]})
        return salida

    def _fila(self, tool: dict[str, Any], archivo: Path, origen: str, off: set[str]) -> dict[str, Any]:
        fn = tool.get("function") or {}
        nombre = fn.get("name") or tool.get("name") or ""
        esquema = fn.get("parameters") if fn else tool.get("inputSchema")
        return {"nombre": nombre, "descripcion": str(fn.get("description") or tool.get("description") or "")[:600],
                "activa": nombre not in off, "parametros": self._parametros(esquema), "origen": origen,
                "archivo": self._relativa(archivo), "linea": self._linea(archivo, nombre)}

    def _mcp_tools(self, server: Any) -> tuple[list[dict[str, Any]], str]:
        import time
        ahora = time.time()
        if self._mcp_cache and ahora - self._mcp_cache[0] < 30:
            return self._mcp_cache[1], self._mcp_cache[2]
        try:
            filas, error = server.mcp.list_tools(), ""
        except Exception as exc:  # noqa: BLE001 - el catálogo debe mostrarse aunque el MCP falle
            filas, error = [], str(exc)[:300]
        self._mcp_cache = (ahora, filas, error)
        return filas, error

    def catalogo(self, server: Any, equipo_tools: list[dict[str, Any]], buscar_tool: dict[str, Any]) -> dict[str, Any]:
        off = self.desactivadas()
        base = Path(__file__).resolve().parent
        grupos = []
        propias = [self._fila(buscar_tool, base / "server.py", "equipo", off)]
        propias.append(self._fila(REVISION_CODIGO_TOOL, base / "agentes.py", "equipo", off))
        propias += [self._fila(t, base / "equipo.py", "equipo", off) for t in equipo_tools]
        grupos.append({"id": "equipo", "nombre": "Equipo de Matick",
                       "descripcion": "Herramientas propias: buscar, leer y abrir archivos, medir carpetas, música y videos.",
                       "archivo": self._relativa(base / "equipo.py"), "herramientas": propias, "error": ""})
        from . import ojo_de_dios
        grupos.append({"id": "ojo-de-dios", "nombre": "Ojo de Dios · cámaras y vuelos",
                       "descripcion": "Cámaras públicas con enlace a su imagen y vuelos en vivo (cuál es, dónde va y cómo se mueve). Solo lectura.",
                       "archivo": self._relativa(base / "ojo_de_dios.py"),
                       "herramientas": [self._fila(t, base / "ojo_de_dios.py", "equipo", off) for t in ojo_de_dios.TOOLS],
                       "error": "" if ojo_de_dios.instalado() else "No encontré Ojo de Dios en C:\\IA\\Ojo de Dios."})
        from . import reversa_studio
        grupos.append({"id": "reversa", "nombre": "Matick Reversa Studio · estilo GitReverse",
                       "descripcion": "Analiza repos GitHub/GitReverse, web, APK, JAR, ASAR, Python o .NET/PE y prepara su reconstrucción limpia.",
                       "archivo": self._relativa(base / "reversa_studio.py"),
                       "herramientas": [self._fila(t, base / "reversa_studio.py", "equipo", off) for t in reversa_studio.REVERSA_TOOLS],
                       "error": ""})
        from . import musica_studio
        ms_est = musica_studio.STUDIO.estado()
        grupos.append({"id": "musica-studio", "nombre": "Matick Música Studio · estilo Flow Music (ACE-Step 1.5 + Qwen3-TTS + Demucs)",
                       "descripcion": "Crea canciones completas con voces cantadas en español, diseña/clona voces IA, separa stems con Demucs y mezcla pistas en tu RTX 5060.",
                       "archivo": self._relativa(base / "musica_studio.py"),
                       "herramientas": [self._fila(t, base / "musica_studio.py", "equipo", off) for t in musica_studio.MUSICA_STUDIO_TOOLS],
                       "error": "" if ms_est.get("runtime_listo") else "Falta runtime\\musica-ia."})
        from . import juegos_studio
        jg_est = juegos_studio.STUDIO.estado(server)
        grupos.append({"id": "juegos-studio", "nombre": "Matick Creador de Videojuegos 3D (Blender + Música IA + Voces + Motor 3D)",
                       "descripcion": "Crea videojuegos 3D jugables conectando diseño GDD, modelos 3D reales en Blender 5.3, banda sonora en Música Studio, voces neuronales y NPCs IA conversacionales (separado de Juega un juego).",
                       "archivo": self._relativa(base / "juegos_studio.py"),
                       "herramientas": [self._fila(t, base / "juegos_studio.py", "equipo", off) for t in juegos_studio.JUEGOS_STUDIO_TOOLS],
                       "error": "" if (jg_est.get("motores") or {}).get("motor_3d") else "Falta motor Three.js local."})
        mcp_dir = self.root / "MCP" / "servers" / "cursor-mcp" / "cursor-mcp"
        script = mcp_dir / "server.py"
        filas, error = self._mcp_tools(server)
        mcp = []
        archivos = sorted((mcp_dir / "cursor").glob("*.py")) + sorted(mcp_dir.glob("*.py")) if mcp_dir.is_dir() else []
        for t in sorted(filas, key=lambda x: x.get("name", "")):
            donde, linea = script, None
            for f in archivos:
                linea = self._linea(f, t["name"], r'"name"\s*:\s*"%s"')
                if linea:
                    donde = f
                    break
            mcp.append({"nombre": t["name"], "descripcion": str(t.get("description", ""))[:600], "activa": t["name"] not in off,
                        "parametros": self._parametros(t.get("inputSchema")), "origen": "mcp",
                        "archivo": self._relativa(donde), "linea": linea})
        grupos.append({"id": "mcp", "nombre": "Cursor · control del PC (MCP)",
                       "descripcion": "Ver la pantalla, mover el mouse, escribir, ejecutar y más, según tu modo de permisos.",
                       "archivo": self._relativa(script), "herramientas": mcp, "error": error})
        hf_tools = []
        hf_state = server.higgsfield.estado()
        hf_module = Path(__file__).with_name("higgsfield.py")
        for tool in server.higgsfield.list_tools():
            row = self._fila(tool, hf_module, "mcp", off)
            if not hf_state.get("configurada"):
                row["activa"] = False
                row["bloqueada"] = True
            hf_tools.append(row)
        grupos.append({
            "id": "higgsfield",
            "nombre": "Higgsfield · generación de imagen y video",
            "descripcion": (
                "El modelo local de Matick orquesta la API remota de Higgsfield. "
                "Generar contenido puede consumir créditos de la cuenta."
            ),
            "archivo": self._relativa(hf_module),
            "herramientas": hf_tools,
            "error": hf_state.get("error", ""),
            "aviso": "" if hf_state.get("configurada") else (
                "Conecta HF_API_KEY y HF_SECRET para ofrecer estas herramientas a Trabajo."
            ),
        })
        gm_estado = server.gemini_media.estado()
        gm_module = Path(__file__).with_name("gemini_media.py")
        gm_tools = []
        for tool in server.gemini_media.list_tools():
            row = self._fila(tool, gm_module, "mcp", off)
            if not gm_estado.get("configurada"):
                row["activa"] = False
                row["bloqueada"] = True
            gm_tools.append(row)
        grupos.append({
            "id": "gemini-media",
            "nombre": "Gemini · generación de fotos y video",
            "descripcion": (
                "El modelo local de Matick decide cuándo crear fotos (Nano Banana) o videos (Gemini Omni) con la clave "
                "de Gemini Studio. Cada generación pide tu permiso y consume cuota de tu cuenta de Google."
            ),
            "archivo": self._relativa(gm_module),
            "herramientas": gm_tools,
            "error": gm_estado.get("error", ""),
            "aviso": (
                "En el plan gratuito Google da 0 de cuota para imagen y video: activa la facturación en Google AI Studio."
                if gm_estado.get("configurada") else "Guarda tu clave de Gemini en Gemini Studio para usar estas herramientas."
            ),
        })
        servidores = []
        try:
            cfg = json.loads((self.root / "MCP" / "config" / "mcp.json").read_text(encoding="utf-8"))
            for nombre, s in sorted((cfg.get("mcpServers") or {}).items()):
                servidores.append({"nombre": nombre, "habilitado": s.get("disabled") is not True, "conectado": nombre == "cursor-mcp"})
        except (OSError, ValueError, AttributeError):
            pass
        servidores.append({
            "nombre": "higgsfield-api",
            "habilitado": bool(hf_state.get("configurada")),
            "conectado": False,
        })
        todas = [h for g in grupos for h in g["herramientas"]]
        return {"grupos": grupos, "servidores": servidores, "total": len(todas), "activas": sum(1 for h in todas if h["activa"])}

    def ubicacion(self, nombre: str, catalogo: dict[str, Any]) -> Path:
        for g in catalogo["grupos"]:
            for h in g["herramientas"]:
                if h["nombre"] == nombre:
                    ruta = Path(h["archivo"])
                    ruta = ruta if ruta.is_absolute() else self.root / ruta
                    ruta = ruta.resolve()
                    if not ruta.is_relative_to(self.root) or not ruta.exists():
                        raise ValueError("El archivo de esta herramienta no está dentro de Matick o ya no existe.")
                    return ruta
        raise ValueError("Herramienta desconocida.")

    @staticmethod
    def mostrar_en_explorador(ruta: Path) -> None:
        """Abre el Explorador de Windows con el archivo seleccionado."""
        subprocess.Popen(["explorer.exe", "/select," + str(ruta)])
