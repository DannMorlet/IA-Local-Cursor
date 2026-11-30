"""Habilidades (skills) de Matick: carpetas con SKILL.md en Skills\\Activas y Habilidades.

Cada habilidad activa se anuncia al modelo en modo Trabajo (nombre, descripción y ruta de su SKILL.md),
así sabe que existe y la lee con leer_archivo cuando la necesita. Las desactivadas no se anuncian.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

_NOMBRE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_CACHE_TTL_S = 30.0


def _norm_hab(texto: str) -> str:
    n = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in n if not unicodedata.combining(c))


def _frontmatter(texto: str) -> tuple[dict[str, str], str]:
    """Lee el bloque YAML simple ---\\nclave: valor\\n---. Devuelve (campos, error)."""
    if not texto.startswith("---"):
        return {}, "SKILL.md no empieza con el bloque --- de nombre y descripción."
    fin = texto.find("\n---", 3)
    if fin < 0:
        return {}, "El bloque --- de SKILL.md no está cerrado."
    campos: dict[str, str] = {}
    clave = None
    for linea in texto[3:fin].splitlines():
        if not linea.strip() or linea.lstrip().startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", linea)
        if m:
            clave, valor = m.group(1), m.group(2).strip()
            campos[clave] = valor.strip("\"'") if valor not in (">", "|", ">-", "|-") else ""
        elif clave and (linea.startswith((" ", "\t")) or linea.lstrip().startswith("- ")):
            campos[clave] = (campos[clave] + " " + linea.strip()).strip()
        else:
            return campos, "Línea no válida en el bloque ---: " + linea.strip()[:60]
    if not campos.get("name"):
        return campos, "Falta «name» en SKILL.md."
    if not campos.get("description"):
        return campos, "Falta «description» en SKILL.md."
    return campos, ""


# Conceptos en español → palabras en inglés con que se nombran las habilidades y Sub-Agentes de ECC (2026-11-29).
# Sin esto, «escribe pruebas antes de implementar» no encontraba tdd-workflow ni «vulnerabilidades» security-review.
CONCEPTOS_ES_EN: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\bbase(s)? de datos\b|\bpostgres|\bmysql\b|\bsqlite\b|\bsql\b|\bconsulta(s)? sql", ("database", "postgres", "sql")),
    (r"\bprueba(s)? (unitaria|de integracion|e2e|automatizada)|\bantes de implementar|\bprimero (la|las) prueba|\btdd\b",
     ("tdd", "test", "testing")),
    (r"\bprueba(s)?\b|\btesteo\b|\bcobertura\b", ("test", "testing", "tdd", "e2e")),
    (r"\bsegur(o|a|idad)\b|\bvulnerab|\bowasp\b|\binyeccion|\bxss\b|\bsecreto(s)?\b|\bhackeo|\bataque", ("security", "secure", "vulnerability")),
    (r"\bverific|\bcomprob|\bvalid(a|ar|acion)\b|\bantes de (publicar|subir|enviar|liberar)", ("verification", "verify", "verification-loop")),
    (r"\brevis(a|ar|ion)\b|\baudit", ("review", "reviewer", "audit")),
    (r"\brendimiento\b|\blento\b|\boptimiz|\bvelocidad\b|\blatencia\b", ("performance", "optimization", "benchmark")),
    (r"\barquitectura\b|\bdiseno del sistema\b|\bestructura del proyecto", ("architecture", "architect", "design")),
    (r"\bdespleg|\bdeploy|\bpublicar en (produccion|el servidor)|\bproduccion\b", ("deploy", "deployment", "release")),
    (r"\bdepur|\bdebug|\berror(es)? de compil|\bno compila|\bfalla la compil", ("debug", "debugging", "build-error", "resolver")),
    (r"\brefactor", ("refactor", "refactoring", "cleaner")),
    (r"\bdocumenta", ("docs", "documentation", "doc-updater")),
    (r"\baccesib", ("accessibility", "a11y")),
    (r"\bagente(s)?\b|\bllm\b|\bharness\b", ("agent", "agentic", "harness")),
    (r"\bcommit\b|\bgit\b|\bpull request\b|\brama\b", ("git", "commit", "pr")),
    (r"\bapi\b|\bendpoint", ("api", "backend")),
    (r"\bfrontend\b|\binterfaz\b|\breact\b|\bcomponente", ("frontend", "react", "ui")),
    (r"\bkotlin\b|\bandroid\b", ("kotlin", "android")),
    (r"\bpython\b", ("python",)),
    (r"\btypescript\b|\bjavascript\b|\bnode\b", ("typescript", "javascript", "node")),
)


# Habilidades atadas a un framework/lenguaje: si el pedido no lo menciona, ceden el lugar a las generales.
_ESPECIFICAS = {"django", "laravel", "rails", "spring", "quarkus", "flutter", "dart", "rust", "golang", "kotlin", "swift",
                "android", "ios", "angular", "vue", "svelte", "nextjs", "nestjs", "php", "ruby", "elixir", "cpp", "csharp",
                "java", "react", "springboot", "dotnet", "defi", "solidity", "roblox", "godot", "unity", "unreal"}


def expandir_conceptos(texto_norm: str) -> list[str]:
    """Palabras en inglés que corresponden a los conceptos en español del texto (ya normalizado, sin acentos)."""
    extra: list[str] = []
    for patron, palabras in CONCEPTOS_ES_EN:
        if re.search(patron, texto_norm):
            extra.extend(p for p in palabras if p not in extra)
    return extra


class Habilidades:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.path = self.root / "datos" / "configuracion" / "habilidades.json"
        self.nuevas = self.root / "Skills" / "Activas"
        self._lock = threading.Lock()
        self._cache_catalogo: dict[str, Any] | None = None
        self._cache_ts: float = 0.0
        self._cache_sig: tuple[Any, ...] = ()

    def invalidar_cache(self) -> None:
        self._cache_catalogo = None
        self._cache_ts = 0.0
        self._cache_sig = ()

    def _firma_cache(self) -> tuple[Any, ...]:
        firma: list[Any] = []
        for ruta in (self.path, self.root / "Skills" / "Activas", self.root / "Habilidades"):
            try:
                st = ruta.stat()
                firma.append((st.st_mtime_ns, st.st_size))
            except OSError:
                firma.append(None)
        return tuple(firma)

    # ---------------------------------------------------------------- estado
    def desactivadas(self) -> set[str]:
        try:
            datos = json.loads(self.path.read_text(encoding="utf-8"))
            return {n for n in datos.get("desactivadas", []) if isinstance(n, str)}
        except (OSError, ValueError, AttributeError):
            return set()

    def fijar(self, nombre: str, activa: bool) -> None:
        if not isinstance(nombre, str) or not 1 <= len(nombre) <= 128:
            raise ValueError("Nombre de habilidad no válido.")
        with self._lock:
            off = self.desactivadas()
            (off.discard if activa else off.add)(nombre)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"desactivadas": sorted(off)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
            self.invalidar_cache()

    # ---------------------------------------------------------------- catálogo
    def _archivos(self) -> list[tuple[str, Path]]:
        salida: list[tuple[str, Path]] = []
        for origen, base, profundidad in (("Matick", self.root / "Skills" / "Activas", 1),
                                          ("Habilidades", self.root / "Habilidades", 3)):
            if not base.is_dir():
                continue
            for skill in sorted(base.rglob("SKILL.md")):
                rel_parts = skill.relative_to(base).parts
                if any(p.casefold() in {"_original", "backups", "backup", ".git", "node_modules"} for p in rel_parts):
                    continue
                if len(rel_parts) - 1 <= profundidad:
                    salida.append((origen, skill))
        return salida

    def catalogo(self) -> dict[str, Any]:
        ahora = time.monotonic()
        firma = self._firma_cache()
        cached = self._cache_catalogo
        if cached is not None and (ahora - self._cache_ts) < _CACHE_TTL_S and firma == self._cache_sig:
            return {
                "habilidades": [dict(f) for f in cached["habilidades"]],
                "total": cached["total"],
                "activas": cached["activas"],
                "carpeta": cached["carpeta"],
            }
        off = self.desactivadas()
        filas = []
        for origen, archivo in self._archivos():
            try:
                campos, error = _frontmatter(archivo.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:
                campos, error = {}, str(exc)[:200]
            nombre = campos.get("name") or archivo.parent.name
            filas.append({"nombre": nombre, "descripcion": campos.get("description", "")[:700], "origen": origen,
                          "archivo": str(archivo.relative_to(self.root)), "valida": not error, "error": error,
                          "activa": not error and nombre not in off})
        filas.sort(key=lambda f: f["nombre"].casefold())
        resultado = {"habilidades": filas, "total": len(filas), "activas": sum(1 for f in filas if f["activa"]),
                     "carpeta": str(self.nuevas.relative_to(self.root))}
        self._cache_catalogo = resultado
        self._cache_ts = ahora
        self._cache_sig = firma
        return {
            "habilidades": [dict(f) for f in filas],
            "total": resultado["total"],
            "activas": resultado["activas"],
            "carpeta": resultado["carpeta"],
        }

    def _ruta(self, nombre: str) -> Path:
        for f in self.catalogo()["habilidades"]:
            if f["nombre"] == nombre:
                ruta = (self.root / f["archivo"]).resolve()
                if ruta.is_relative_to(self.root) and ruta.name == "SKILL.md" and ruta.exists():
                    return ruta
        raise ValueError("Habilidad desconocida.")

    def leer(self, nombre: str) -> str:
        return self._ruta(nombre).read_text(encoding="utf-8", errors="replace")[:60000]

    def leer_activa(self, nombre: str) -> str:
        """Solo expone al agente una habilidad válida que la persona mantenga activa."""
        if not isinstance(nombre, str) or not nombre or len(nombre) > 128:
            raise ValueError("Nombre de habilidad no válido.")
        if not any(f["nombre"] == nombre and f["activa"] for f in self.catalogo()["habilidades"]):
            raise ValueError("La habilidad no existe, no es válida o está desactivada.")
        return self.leer(nombre)[:16000]

    def guardar(self, nombre: str, contenido: str) -> None:
        if not isinstance(contenido, str) or not 0 < len(contenido) <= 60000:
            raise ValueError("El contenido debe ser texto de hasta 60 000 caracteres.")
        ruta = self._ruta(nombre)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(contenido, encoding="utf-8")
        os.replace(tmp, ruta)
        self.invalidar_cache()

    def crear(self, nombre: str, descripcion: str) -> str:
        nombre = (nombre or "").strip().lower()
        if not _NOMBRE.match(nombre):
            raise ValueError("Usa un nombre en minúsculas con letras, números y guiones (por ejemplo: mi-habilidad).")
        descripcion = " ".join((descripcion or "").split())
        if not 10 <= len(descripcion) <= 600:
            raise ValueError("Escribe una descripción de 10 a 600 caracteres: cuándo debe usarla Matick.")
        if any(f["nombre"] == nombre for f in self.catalogo()["habilidades"]):
            raise ValueError("Ya existe una habilidad con ese nombre.")
        carpeta = self.nuevas / nombre
        carpeta.mkdir(parents=True, exist_ok=False)
        desc = descripcion.replace("\n", " ")
        (carpeta / "SKILL.md").write_text(
            "---\nname: %s\ndescription: %s\n---\n\n# %s\n\nEscribe aquí los pasos que Matick debe seguir.\n" % (nombre, desc, nombre),
            encoding="utf-8")
        self.invalidar_cache()
        return str((carpeta / "SKILL.md").relative_to(self.root))

    def aprender(self, nombre: str, descripcion: str, instrucciones: str) -> dict[str, Any]:
        """Crea o enriquece una habilidad nueva aprendida por Matick en Skills\\Activas\\<nombre>\\SKILL.md."""
        slug = re.sub(r"[^a-z0-9-]+", "-", (nombre or "").strip().lower()).strip("-")[:62]
        if not _NOMBRE.match(slug):
            raise ValueError("Usa un nombre corto con letras, números y guiones (ej. analizar-csv-rapido).")
        desc = " ".join((descripcion or "").split())[:600]
        if len(desc) < 10:
            raise ValueError("Describe en al menos 10 caracteres cuándo debe usarse esta habilidad.")
        cuerpo = str(instrucciones or "").strip()[:16000]
        if len(cuerpo) < 15:
            raise ValueError("Incluye pasos claros y comprobados de cómo ejecutar la habilidad.")
        if re.search(r"contrase[ñn]a|password|api[_ -]?key|token de acceso|clave secreta|bearer\s+", desc + "\n" + cuerpo, re.I):
            raise ValueError("No guardes contraseñas, tokens ni claves privadas en una habilidad.")
        with self._lock:
            carpeta = self.nuevas / slug
            carpeta.mkdir(parents=True, exist_ok=True)
            destino = carpeta / "SKILL.md"
            creada = not destino.is_file()
            contenido = (
                "---\nname: %s\ndescription: %s\n---\n\n# %s\n\n%s\n"
                % (slug, desc.replace("\n", " "), slug, cuerpo)
            )
            tmp = destino.with_suffix(".tmp")
            tmp.write_text(contenido, encoding="utf-8")
            os.replace(tmp, destino)
            self.invalidar_cache()
        return {"nombre": slug, "creada": creada, "archivo": str(destino.relative_to(self.root))}

    def mostrar_en_explorador(self, nombre: str | None = None) -> None:
        if nombre:
            subprocess.Popen(["explorer.exe", "/select," + str(self._ruta(nombre))])
        else:
            self.nuevas.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer.exe", str(self.nuevas)])

    # ---------------------------------------------------------------- para el modelo
    @staticmethod
    def detectar_gamedev(consulta: str) -> list[str]:
        """Detecta consultas de desarrollo de videojuegos y devuelve nombres clave de skills sugeridos."""
        q = _norm_hab(consulta or "")
        if not q:
            return []
        triggers_general = (
            "videojuego", "videojuegos", "gamedev", "hacer un juego", "crea un juego",
            "crear un juego", "godot", "gdscript", "unity", "unreal", "roblox", "luau",
            "phaser", "pixijs", "three.js", "threejs", "bevy", "pygame", "defold",
            "ebitengine", "love2d", "game feel", "shader", "steam", "itch.io",
            "roguelike", "plataformas", "platformer", "tower defense", "visual novel",
            "novela visual", "rpg", "fps", "juego 2d", "juego 3d",
        )
        if not any(t in q for t in triggers_general):
            return []
        sugeridos = ["gamedev-router"]
        mapa = (
            (("godot", "gdscript"), ("godot-gdscript", "godot-nodes-scenes", "godot-2d-movement", "godot-3d-essentials")),
            (("unity", "scriptableobject", "navmesh"), ("unity-csharp-scripting", "unity-physics", "unity-animation")),
            (("unreal", "blueprint", "niagara"), ("unreal-blueprints", "unreal-cpp-gameplay", "unreal-enhanced-input")),
            (("roblox", "luau"), ("roblox-luau", "roblox-characters", "roblox-studio-workflow")),
            (("phaser",), ("phaser-core", "phaser-arcade-physics")),
            (("pixijs", "pixi"), ("pixijs-rendering",)),
            (("three.js", "threejs", "gltf", "webgl"), ("threejs-scene-setup", "threejs-materials-lighting", "threejs-gltf-loading")),
            (("bevy",), ("bevy-ecs",)),
            (("pygame",), ("pygame-core",)),
            (("defold",), ("defold-core",)),
            (("ebitengine",), ("ebitengine-game",)),
            (("love2d", "love"), ("love2d-core",)),
            (("steam",), ("steam-publish",)),
            (("itch",), ("itch-publish",)),
            (("shader", "glsl", "hlsl"), ("shader-programming",)),
            (("audio", "sonido", "musica", "sfx"), ("audio-design",)),
            (("enemigo", "ia de juego", "behavior tree", "boss"), ("game-ai", "ai-behavior-trees-utility-ai")),
            (("guardado", "save", "partida"), ("save-systems",)),
            (("procedural", "generacion procedural", "mazmorra"), ("procedural-gen",)),
            (("nivel", "niveles", "level design"), ("level-design",)),
            (("menu", "hud", "interfaz", "ui"), ("game-ui-ux",)),
            (("sensacion", "game feel", "jugabilidad", "juice"), ("game-feel",)),
            (("roguelike",), ("roguelike",)),
            (("plataforma", "platformer"), ("platformer",)),
            (("rpg",), ("rpg",)),
            (("tower defense",), ("tower-defense",)),
            (("fps", "shooter"), ("fps-shooter",)),
            (("novela visual", "visual novel"), ("visual-novel",)),
        )
        for claves, skills in mapa:
            if any(c in q for c in claves):
                for s in skills:
                    if s not in sugeridos:
                        sugeridos.append(s)
        return sugeridos[:8]

    def buscar(self, consulta: str, limite: int = 6) -> list[dict[str, Any]]:
        """Búsqueda rápida bajo demanda en todas las habilidades activas (sin rellenar con habilidades ajenas)."""
        activas = [f for f in self.catalogo()["habilidades"] if f["activa"]]
        lim = max(1, min(20, int(limite or 6)))
        q_norm = _norm_hab(consulta or "").strip()
        if not activas or not q_norm:
            return []
        gamedev_hits = set(self.detectar_gamedev(q_norm))
        stopwords = {
            "para", "como", "esta", "este", "esto", "esos", "esas", "con", "los", "las", "del",
            "una", "uno", "unos", "unas", "por", "que", "haz", "hazme", "hola", "cuanto", "cuanta",
            "dos", "tres", "mas", "menos", "cual", "donde", "cuando", "quien", "tengo", "puedes",
            "quiero", "necesito", "favor", "dime", "ayuda", "hacer", "cosa", "aqui", "algo",
            "todo", "nada", "bien", "muy", "sobre", "entre", "desde", "hasta", "tiene", "pero",
            "porque", "solo", "tambien", "son", "hay", "ver", "usa", "usar",
        }
        tokens_raw = [w for w in re.findall(r"[a-z0-9]{3,}", q_norm) if w not in stopwords]
        if not tokens_raw and not gamedev_hits:
            return []
        raices = {w[:max(4, len(w) - 2)] for w in tokens_raw if len(w) >= 4}
        conceptos = [c for c in expandir_conceptos(q_norm) if c not in tokens_raw]
        resultados: list[tuple[float, str, dict[str, Any]]] = []
        for f in activas:
            nom_n = _norm_hab(f["nombre"])
            desc_n = _norm_hab(f["descripcion"])
            nom_palabras = set(re.findall(r"[a-z0-9]+", nom_n))
            desc_palabras = set(re.findall(r"[a-z0-9]+", desc_n))
            pts = 0.0
            if f["nombre"] in gamedev_hits:
                pts += 8.0 if f["nombre"] == "gamedev-router" else 6.0
            if len(q_norm) >= 4 and q_norm in nom_n:
                pts += 4.0
            for w in tokens_raw:
                if w in nom_palabras:
                    pts += 3.0
                elif len(w) >= 4 and any(p.startswith(w) for p in nom_palabras):
                    pts += 2.2
                elif w in desc_palabras:
                    pts += 1.4
                elif len(w) >= 5 and any(p.startswith(w) for p in desc_palabras):
                    pts += 1.0
            for r in raices:
                if r not in tokens_raw:
                    if any(p.startswith(r) for p in nom_palabras):
                        pts += 1.5
                    elif any(p.startswith(r) for p in desc_palabras):
                        pts += 0.8
            # Nombre exacto citado («usa la habilidad tdd-workflow»): gana siempre.
            if len(nom_n) >= 3 and re.search(r"(?:^|[^a-z0-9-])" + re.escape(nom_n) + r"(?:$|[^a-z0-9-])", q_norm):
                pts += 12.0
            # Conceptos en español que nombran habilidades en inglés (ECC): pesan como palabra del nombre.
            for i_c, c in enumerate(conceptos):
                c_n = _norm_hab(c)
                if c_n == nom_n:
                    pts += 6.0
                elif c_n in nom_palabras or ("-" in c and c_n in nom_n):
                    # El primer término es el del concepto más específico detectado (p. ej. «antes de implementar» → tdd).
                    pts += 6.0 if i_c == 0 else (3.2 if i_c < 3 else 1.6)
            # Habilidad de un framework/lenguaje que el pedido no menciona (django-tdd ante «pruebas»): cede su lugar.
            if pts > 0 and (nom_palabras & _ESPECIFICAS) and not any(w in q_norm.split() for w in nom_palabras & _ESPECIFICAS):
                pts = max(0.1, pts - 3.0)
            if pts > 0:
                if f["origen"] == "Matick":
                    pts += 0.5
                resultados.append((pts, f["nombre"].casefold(), {
                    "nombre": f["nombre"],
                    "descripcion": f["descripcion"][:220],
                    "origen": f["origen"],
                    "archivo": f["archivo"],
                    "puntaje": round(pts, 2),
                }))
        resultados.sort(key=lambda x: (-x[0], x[1]))
        return [item for _, _, item in resultados[:lim]]

    def relevantes(self, consulta: str = "", limite: int = 16) -> list[dict[str, Any]]:
        """Selecciona entre TODAS las habilidades activas las más afines a la petición actual."""
        activas = [f for f in self.catalogo()["habilidades"] if f["activa"]]
        if not activas or not (consulta or "").strip():
            return activas[:limite]
        palabras = {w[:max(4, len(w) - 2)] for w in re.findall(r"[a-záéíóúüñ0-9]{3,}", consulta.lower())}
        puntuadas: list[tuple[float, str, dict[str, Any]]] = []
        for f in activas:
            txt = (f["nombre"] + " " + f["descripcion"]).lower()
            pts = float(sum(2.0 if w in f["nombre"].lower() else 1.0 for w in palabras if w in txt))
            if f["origen"] == "Matick" and pts > 0:
                pts += 0.5  # prioriza levemente habilidades propias aprendidas en Skills/Activas si coinciden
            puntuadas.append((pts, f["nombre"].casefold(), f))
        puntuadas.sort(key=lambda x: (-x[0], x[1]))
        # 2026-11-29: primero lo que encuentra buscar() (entiende español → nombres en inglés de ECC y nombres exactos);
        # después, el puntaje literal de siempre para completar.
        por_nombre = {f["nombre"]: f for f in activas}
        try:
            primeras = [por_nombre[b["nombre"]] for b in self.buscar(consulta, limite=limite)
                        if b["nombre"] in por_nombre and float(b.get("puntaje") or 0) >= 3.0]
        except Exception:  # noqa: BLE001 - si falla la búsqueda nueva queda la de siempre
            primeras = []
        vistas_b = {f["nombre"] for f in primeras}
        elegidas = (primeras + [f for pts, _, f in puntuadas if pts > 0 and f["nombre"] not in vistas_b])[:limite]
        if len(elegidas) < min(limite, len(activas)):
            vistas = {f["nombre"] for f in elegidas}
            esenciales = ("desarrollo-software", "operacion-matick", "conocimiento-y-habilidades",
                          "investigacion-productividad", "agent-introspection-debugging", "agentic-engineering")
            for nom in esenciales:
                match = next((f for f in activas if f["nombre"] == nom and f["nombre"] not in vistas), None)
                if match:
                    elegidas.append(match)
                    vistas.add(nom)
            for f in activas:
                if len(elegidas) >= limite:
                    break
                if f["nombre"] not in vistas:
                    elegidas.append(f)
                    vistas.add(f["nombre"])
        return elegidas[:limite]

    def para_prompt(self, consulta: str = "", limite: int = 16, *, solo_coincidencias: bool = False,
                    puntaje_minimo: float = 0.0) -> str:
        activas = [f for f in self.catalogo()["habilidades"] if f["activa"]]
        if not activas:
            return ""
        if solo_coincidencias:
            coincidencias = [c for c in self.buscar(consulta, limite=limite) if float(c.get("puntaje") or 0) >= puntaje_minimo]
            if not coincidencias:
                return ""
            lineas = ["- %s: %s" % (c["nombre"], c["descripcion"][:150]) for c in coincidencias]
            return ("Habilidades afines detectadas (%d de %d activas; llama `leer_habilidad(nombre)` si la necesitas "
                    "o `buscar_habilidades` para explorar otras):\n" % (len(coincidencias), len(activas))) + "\n".join(lineas) + "\n"
        elegidas = self.relevantes(consulta, limite=limite) if consulta else activas[:40]
        lineas = ["- %s: %s (instrucciones en %s)" % (f["nombre"], f["descripcion"][:220], self.root / f["archivo"]) for f in elegidas]
        return ("Habilidades activas relevantes (%d mostradas de %d disponibles). Si una encaja, consulta sus pasos con "
                "`leer_habilidad` y síguelos; cuando descubras y verifiques un procedimiento nuevo útil, guárdalo con `aprender_habilidad`:\n"
                % (len(elegidas), len(activas))) + "\n".join(lineas) + "\n"
