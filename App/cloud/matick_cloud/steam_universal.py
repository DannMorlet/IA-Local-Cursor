"""Catalogo universal de Steam para el agente jugador de Matick.

Descubre los juegos *realmente instalados* en esta PC (libraryfolders.vdf +
appmanifest_*.acf, solo stdlib), los clasifica como jugables offline o
bloqueados (en linea / MMO / anti-cheat) y genera el perfil de controles
(`aprendizaje/ajustes.json`) que ya lee el jugador clasico.

No lanza nada ni envia inputs: solo describe y prepara. El lanzamiento sigue
siendo `steam://rungameid/<appid>` via MCP (`steam.py`) y el control sigue en
`vision_300hz_engine.py` / `MCP/.../juegos/jugador.py`.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
DATASETS = RAIZ / "Datasets" / "juegos-jugados"

NO_JUEGOS = (
    "steamworks common redistributables", "steam linux runtime", "proton",
    "steamvr", "steam controller configs", "steamworks shared",
)

# Mismos criterios de seguridad que juegos_ia.py / juegos_ia_worker.py:
# jamas se prepara perfil jugable para online competitivo o con anti-cheat.
EN_LINEA = (
    "pubg", "fortnite", "valorant", "apex legends", "counter-strike", "counter strike",
    "rainbow six", "call of duty", "overwatch", "destiny", "escape from tarkov",
    "fall guys", "dead by daylight", "league of legends", "rocket league",
    "warzone", "battlefield", "the finals", "marvel rivals",
)
MMO_Y_LINEA = (
    "conquer", "mu online", "ragnarok", "world of warcraft", "wow classic",
    "lineage", "tibia", "maplestory", "runescape", "albion", "black desert",
    "lost ark", "new world", "final fantasy xiv", "guild wars", "perfect world",
    "metin2", "silkroad", "gunbound", "flyff", "aion", "archeage", "tera",
    "diablo iv", "path of exile", "roblox", "minecraft online", "gta online",
    "fifa online", "free fire", "genshin",
)
ANTICHEAT = ("easyanticheat", "beclient", "battleye", "vanguard", "equ8", "xigncode", "gameguard")

# Genero -> ajustes base (formato de App/docs/AGENTE-DE-JUEGO.md).
_PERFILES: dict[str, dict[str, Any]] = {
    "shooter": {
        "dim": "3D", "ataque": ["RT"], "defensa": "LB", "saltar": "A",
        "interactuar": "X", "gatillos_libres": False, "seguir_objetivo": True,
        "solo_con_vision": True,
        "objetivo_largo": "Sobrevive, busca cobertura y botin, y entra a la zona segura.",
    },
    "rpg": {
        "dim": "3D", "ataque": ["A", "X"], "defensa": "LT", "saltar": "SPACE",
        "interactuar": "A", "gatillos_libres": False, "seguir_objetivo": True,
        "solo_con_vision": False,
        "objetivo_largo": "Avanza la mision principal, habla con NPC y saquea.",
    },
    "horror": {
        "dim": "3D", "ataque": ["RT"], "defensa": "LB", "saltar": "SPACE",
        "interactuar": "E", "gatillos_libres": False, "seguir_objetivo": True,
        "solo_con_vision": True,
        "objetivo_largo": "Explora con calma, conserva municion y resuelve la salida.",
    },
    "carreras": {
        "dim": "3D", "ataque": [], "defensa": "", "saltar": "",
        "interactuar": "", "gatillos_libres": True, "seguir_objetivo": False,
        "solo_con_vision": False, "girar_con": "palanca_izq",
        "objetivo_largo": "Sigue la pista y termina la carrera sin chocar.",
    },
    "plataformas": {
        "dim": "2D", "ataque": ["X"], "defensa": "", "saltar": "A",
        "interactuar": "Y", "gatillos_libres": True, "seguir_objetivo": False,
        "solo_con_vision": False,
        "objetivo_largo": "Avanza el nivel de izquierda a derecha y llega a la meta.",
    },
    "estrategia": {
        "dim": "2D", "ataque": [], "defensa": "", "saltar": "",
        "interactuar": "", "gatillos_libres": True, "seguir_objetivo": False,
        "solo_con_vision": False,
        "objetivo_largo": "Gestiona recursos y cumple el objetivo del escenario.",
    },
    "general": {
        "dim": "3D", "ataque": ["A"], "defensa": "", "saltar": "A",
        "interactuar": "A", "gatillos_libres": False, "seguir_objetivo": True,
        "solo_con_vision": False,
        "objetivo_largo": "Aprende los controles del tutorial y avanza el objetivo en pantalla.",
    },
}

_CLAVES_GENERO: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("shooter", ("call of duty", "battlefield", "doom", "halo", "shooter", "fps",
                 "counter", "borderlands", "titanfall", "wolfenstein", "crysis",
                 "payday", "left 4 dead", "back 4 blood", "ready or not")),
    ("horror", ("resident evil", "silent hill", "dead space", "amnesia", "outlast",
                "alien isolation", "evil within", "horror")),
    ("carreras", ("forza", "need for speed", "gran turismo", "f1 ", "dirt", "grid",
                  "assetto", "project cars", "wreckfest", "hot wheels", "racing")),
    ("plataformas", ("hollow knight", "celeste", "ori and", "cuphead", "rayman",
                      "trine", "limbo", "inside", "dead cells", "hades")),
    ("estrategia", ("age of empires", "civilization", "total war", "starcraft",
                     "warcraft", "command", "crusader kings", "stellaris", "xcom")),
    ("rpg", ("skyrim", "witcher", "elden ring", "dark souls", "fallout", "cyberpunk",
             "baldur", "dragon", "final fantasy", "persona", "diablo", "sudeki",
             "grand theft auto", "red dead", "horizon", "god of war")),
)


def _norm(texto: str) -> str:
    base = unicodedata.normalize("NFKD", str(texto or "").casefold())
    limpio = "".join(c for c in base if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", limpio).strip()


def _raices_steam() -> list[Path]:
    raices: list[Path] = []
    try:  # Registro oficial de Valve (sin dependencias externas)
        import winreg  # type: ignore[import-not-found]

        for hive, ruta in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
        ):
            try:
                with winreg.OpenKey(hive, ruta) as clave:
                    for campo in ("SteamPath", "InstallPath"):
                        try:
                            valor, _ = winreg.QueryValueEx(clave, campo)
                        except OSError:
                            continue
                        if valor:
                            raices.append(Path(str(valor)))
            except OSError:
                continue
    except Exception:  # noqa: BLE001 - en no-Windows se usan las rutas conocidas
        pass
    for cand in (
        r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam", r"C:\Steam",
        r"D:\Steam", r"E:\Steam", r"D:\SteamLibrary", r"E:\SteamLibrary",
        r"F:\SteamLibrary", r"C:\SteamLibrary",
    ):
        raices.append(Path(cand))
    env = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
    if env:
        raices.append(Path(env) / "Steam")
    return raices


def bibliotecas() -> list[Path]:
    """Carpetas Steam con `steamapps`, incluyendo las de libraryfolders.vdf."""
    libs: list[Path] = []
    for raiz in _raices_steam():
        vdf = raiz / "steamapps" / "libraryfolders.vdf"
        if (raiz / "steamapps").exists():
            libs.append(raiz)
        if vdf.exists():
            try:
                texto = vdf.read_text(encoding="utf-8", errors="replace")
                for m in re.finditer(r'"path"\s+"([^"]+)"', texto):
                    libs.append(Path(m.group(1).replace("\\\\", "\\")))
            except OSError:
                pass
    vistos: set[str] = set()
    out: list[Path] = []
    for lib in libs:
        clave = str(lib).lower()
        if clave not in vistos and (lib / "steamapps").exists():
            vistos.add(clave)
            out.append(lib)
    return out


def _campo(texto: str, clave: str) -> str:
    m = re.search(r'"%s"\s+"([^"]*)"' % re.escape(clave), texto)
    return m.group(1) if m else ""


def instalados() -> list[dict[str, Any]]:
    """[{appid, name, installdir, ruta, biblioteca}] de lo instalado de verdad."""
    out: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for lib in bibliotecas():
        try:
            manifiestos = sorted((lib / "steamapps").glob("appmanifest_*.acf"))
        except OSError:
            continue
        for acf in manifiestos:
            try:
                texto = acf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            appid = _campo(texto, "appid")
            name = _campo(texto, "name")
            installdir = _campo(texto, "installdir")
            ruta = lib / "steamapps" / "common" / installdir
            if (
                not appid or not name or appid in vistos
                or any(x in name.lower() for x in NO_JUEGOS)
                or not installdir or not ruta.exists()
            ):
                continue
            vistos.add(appid)
            out.append({
                "appid": appid, "name": name, "installdir": installdir,
                "ruta": str(ruta), "biblioteca": str(lib),
                "url": f"steam://rungameid/{appid}",
            })
    out.sort(key=lambda j: str(j["name"]).lower())
    return out


def genero_de(nombre: str) -> str:
    n = _norm(nombre)
    for genero, claves in _CLAVES_GENERO:
        if any(c in n for c in claves):
            return genero
    return "general"


def motivo_bloqueo(nombre: str) -> str | None:
    """None si es jugable offline; texto claro si debe bloquearse."""
    n = _norm(nombre)
    for marca in ANTICHEAT:
        if marca in n:
            return f"Usa anti-cheat ({marca}): jugarlo con bot pone en riesgo tu cuenta."
    for marca in EN_LINEA + MMO_Y_LINEA:
        if marca in n:
            return f"Es en linea / MMO ({marca}): Matick no juega partidas online con bot."
    return None


def clasificar(juego: dict[str, Any]) -> dict[str, Any]:
    """Añade `genero`, `jugable`, `motivo` y `ajustes` a un item de instalados()."""
    nombre = str(juego.get("name") or "")
    genero = genero_de(nombre)
    motivo = motivo_bloqueo(nombre)
    return {
        **juego,
        "genero": genero,
        "jugable": motivo is None,
        "motivo": motivo or "",
        "ajustes": dict(_PERFILES.get(genero) or _PERFILES["general"]),
    }


def catalogo() -> dict[str, Any]:
    """Resumen listo para UI/chat: totales y lista clasificada."""
    juegos = [clasificar(j) for j in instalados()]
    return {
        "total": len(juegos),
        "jugables": sum(1 for j in juegos if j["jugable"]),
        "bloqueados": sum(1 for j in juegos if not j["jugable"]),
        "juegos": juegos,
    }


def buscar(nombre: str) -> dict[str, Any] | None:
    """Mejor coincidencia instalada por nombre (exacta, contenida o por tokens)."""
    q = _norm(nombre)
    if not q:
        return None
    juegos = instalados()
    for j in juegos:
        if _norm(str(j["name"])) == q:
            return clasificar(j)
    tokens = {t for t in q.split() if len(t) >= 2}
    mejor: tuple[float, dict[str, Any]] | None = None
    for j in juegos:
        n = _norm(str(j["name"]))
        if q in n:
            puntaje = 0.9
        elif tokens and tokens <= set(n.split()):
            puntaje = 0.85
        elif tokens:
            puntaje = len(tokens & set(n.split())) / max(1, len(tokens)) * 0.7
        else:
            puntaje = 0.0
        if mejor is None or puntaje > mejor[0]:
            mejor = (puntaje, j)
    if mejor and mejor[0] >= 0.5:
        return clasificar(mejor[1])
    return None


def asegurar_perfil(nombre: str, datasets_root: Path | None = None) -> dict[str, Any]:
    """Crea (sin pisar ajustes tuyos) el ajustes.json del juego si falta.

    Devuelve {ok, juego, genero, jugable, motivo, ajustes_path}.
    """
    hallado = buscar(nombre)
    if hallado is None:
        return {"ok": False, "error": f"No encontre «{nombre}» instalado en Steam."}
    if not hallado["jugable"]:
        return {"ok": False, "juego": hallado["name"], "jugable": False,
                "motivo": hallado["motivo"]}
    raiz = Path(datasets_root) if datasets_root else DATASETS
    carpeta = raiz / str(hallado["name"]) / "aprendizaje"
    ruta = carpeta / "ajustes.json"
    existentes: dict[str, Any] = {}
    if ruta.is_file():
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8-sig"))
            if isinstance(datos, dict):
                existentes = datos
        except (OSError, ValueError):
            existentes = {}
    fusion = {**hallado["ajustes"], **existentes}  # lo tuyo siempre gana
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
        if fusion != existentes:
            ruta.write_text(
                json.dumps(fusion, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    except OSError as exc:
        return {"ok": False, "juego": hallado["name"], "error": str(exc)[:200]}
    return {
        "ok": True, "juego": hallado["name"], "genero": hallado["genero"],
        "jugable": True, "ajustes_path": str(ruta), "ajustes": fusion,
    }

