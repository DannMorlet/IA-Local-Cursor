"""Matick Creador de Videojuegos 3D — Pipeline unificado de creación de juegos.

Conecta en una sola cadena orquestada todos los motores reales de Matick Studio LM:
  1. Diseño de Juego (GDD): LLM local / Gemini / nube (con plantillas ricas de respaldo)
     para crear historia, escenarios, misiones, enemigos, pistas y personalidades de NPCs.
  2. Modelado 3D real: Blender 5.3.0 headless (`juego_blender_worker.py`) genera mallas
     `.glb` PBR listas para jugar (`protagonista`, `enemigo`, `monumento`, `npc`, `arma_reliquia`).
  3. Banda Sonora real: Matick Música Studio (`musica_studio.py` · ACE-Step 1.5 en RTX 5060)
     + respaldo atmosférico sintetizado en estéreo / FFmpeg para que nunca falte audio.
  4. Voces de personajes y narración: Voz Neural (`voz_neural.py`: Dalia, Jorge, Paloma,
     Piper offline) y opción de Qwen3-TTS VoiceDesign.
  5. Motor 3D Jugable + NPCs IA en vivo: Three.js 0.187 offline (WebGL2), cámara 3ª/1ª persona,
     soporte de teclado+mouse y mando Xbox, y diálogo por texto/voz con NPCs vía Matick LLM.

IMPORTANTE: Este módulo es EXCLUSIVAMENTE para **crear videojuegos** («crea un juego»,
«hazme un videojuego como Resident Evil / Skyrim»). Es completamente independiente del
agente jugador (`juegos_ia.py` / `game_api.py` / «juega un juego»).
"""
from __future__ import annotations

import base64
import html
import json
import math
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import unicodedata
import uuid
import wave
from pathlib import Path
from typing import Any, Callable

from . import llm_3d_bridge, musica_studio
from .blender_adapter import find_blender

RAIZ = Path(__file__).resolve().parents[3]
CARPETA_JUEGOS = RAIZ / "Descargas +" / "Videojuegos"
DATOS_STUDIO = RAIZ / "datos" / "juegos_studio"
WORKER_BLENDER = Path(__file__).resolve().with_name("juego_blender_worker.py")
WORKER_FREECAD = Path(__file__).resolve().with_name("juego_freecad_worker.py")
FFMPEG_BIN = RAIZ / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
_NO_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SAFE_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,110}$")

_MIME_ASSETS = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".fcstd": "application/octet-stream",
    ".step": "application/step",
    ".stp": "application/step",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}


def find_freecad_cmd() -> Path | None:
    """Localiza el binario headless freecadcmd.exe de FreeCAD 1.1.4 dentro de tools\\diseno-3d."""
    base = RAIZ / "tools" / "diseno-3d"
    for cand in (
        base / "FreeCAD_1.1.4-Windows-x86_64-py311" / "bin" / "freecadcmd.exe",
        base / "FreeCAD" / "bin" / "freecadcmd.exe",
    ):
        if cand.is_file():
            return cand
    if base.is_dir():
        for exe in sorted(base.rglob("freecadcmd.exe"), reverse=True):
            if exe.is_file():
                return exe
    return None


# ------------------------------------------------------------------ Normalización y detección de intención

def _norm(texto: Any) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _slug(texto: str, fallback: str = "juego-3d") -> str:
    n = _norm(texto)
    n = re.sub(r"[^a-z0-9]+", "-", n).strip("-")
    return (n[:48].strip("-") or fallback)


_RX_VERBO_CREAR = re.compile(
    r"\b(?:crea|creame|crear|crearme|haz|hazme|has|hasme|hacer|hacerme|construye|construyeme|construir|"
    r"desarrolla|desarrollame|desarrollar|disena|disename|disenar|arma|armame|armar|genera|generame|generar|"
    r"fabrica|fabricame|inventa|inventame|programa|programame|monta|montame|recrea|recrear)\b"
)
_RX_SUSTANTIVO_JUEGO = re.compile(
    r"\b(?:videojuego\w*|videjuego\w*|juego\s*3d|juego\s+de\s+\w+|un\s+juego|el\s+juego|mi\s+juego|"
    r"este\s+juego|ese\s+juego|juego\s+como|juego\s+estilo|juego\s+tipo|juego\s+parecido|"
    r"survival\s+horror|rpg\s*3d|mundo\s+3d\s+jugable|demo\s+jugable)\b"
)
_RX_COMANDO_CREAR_JUEGO = re.compile(r"^\s*/(?:crear-juego|juego-studio|gamestudio|nuevo-juego)\b", re.I)
_RX_ES_JUGAR_NO_CREAR = re.compile(
    r"^\s*(?:por favor\s+|porfa\s+|oye\s+|hey\s+)?(?:juega|jugar|juguemos|ponte\s+a\s+jugar|"
    r"empieza\s+a\s+jugar|abre\s+y\s+juega|abre\s+el\s+juego|continua\s+jugando|retoma\s+la\s+partida|"
    r"para\s+el\s+juego|deten\s+el\s+juego|deja\s+de\s+jugar)\b"
)
_RX_NO_CREAR_JUEGO = re.compile(
    r"\b(?:server\.py|juegos_ia\.py|game_api\.py|matick\s+studio\s+lm|arregla\s+el\s+codigo|"
    r"edita\s+el\s+archivo|que\s+juegos\s+tengo|cuantos\s+juegos|como\s+juegas|"
    r"juego\s+de\s+(?:llaves|herramientas|datos|palabras|mesa\s+de\s+excel))\b"
)
_RX_PREGUNTA_SOLO = re.compile(
    r"^\s*(?:que\s+es|como\s+funciona|cual\s+es|quien\s+hizo|puedes\s+explicarme|explicame)\b"
)


def detectar(texto: str) -> bool:
    """Detecta si Morlet pidió CREAR un videojuego (estrictamente separado de «juega un juego»)."""
    bruto = str(texto or "").strip()
    if not bruto or len(bruto) > 6000:
        return False
    if _RX_COMANDO_CREAR_JUEGO.search(bruto):
        return True
    n = _norm(bruto)
    if _RX_PREGUNTA_SOLO.search(n) or _RX_NO_CREAR_JUEGO.search(n):
        return False
    # Si la orden empieza pidiendo jugar («Juguemos Sudeki y haz que sea bueno… acabar el juego»), NO es creación.
    if _RX_ES_JUGAR_NO_CREAR.search(n):
        return False
    # Evitar falsos positivos tipo «haz que sea bueno jugando ... acabar el juego»
    if re.search(r"\b(?:crea|creame|crear|crearme|haz|hazme|has|hasme|hacer|hacerme|construye|construyeme|construir|desarrolla|desarrollame|desarrollar|disena|disename|disenar|arma|armame|armar|genera|generame|generar|fabrica|fabricame|inventa|inventame|programa|programame|monta|montame|recrea|recrear)\b(?:\s+\w+){0,6}\s+(?:videojuego\w*|videjuego\w*|juego\b|survival\s+horror|rpg\s*3d|battle\s+royale|mundo\s+3d\s+jugable|demo\s+jugable)", n):
        return True
    if _RX_VERBO_CREAR.search(n) and re.search(r"\b(?:videojuego\w*|videjuego\w*|juego\s*3d|survival\s+horror|rpg\s*3d|battle\s+royale|mundo\s+3d\s+jugable|demo\s+jugable)\b", n):
        return True
    return False


def extraer_genero(texto: str) -> str:
    n = _norm(texto)
    pts = {
        "battle_royale": 0,
        "survival_horror": 0,
        "rpg_fantasia": 0,
        "accion_scifi": 0,
        "aventura_3d": 0,
    }
    for kw in ("pubg", "battle royale", "erangel", "escuadra", "squad", "zona azul", "zona segura",
               "botin", "loot", "caballo espectral", "mira 6x", "holografica", "granada", "humo",
               "eliminador", "cronicas articas", "ace32", "uzi", "paracaid", "tactico", "free fire",
               "warzone", "call of duty", "fortnite", "como este video", "como el video", "muchas funciones"):
        if kw in n:
            pts["battle_royale"] += 4
    for kw in ("resident evil", "re2", "re4", "terror", "horror", "zombi", "zombie", "survival",
               "comisaria", "mansion", "linterna", "mutante", "infectad", "oscuro", "miedo", "claire", "leon", "pikachu"):
        if kw in n:
            pts["survival_horror"] += 3
    for kw in ("skyrim", "rpg", "fantasia", "medieval", "nordic", "dragon", "aldea", "espada",
               "magia", "escudo", "hechizo", "sven", "npc", "hablar con", "misiones", "taberna", "bosque", "armadura", "draugr"):
        if kw in n:
            pts["rpg_fantasia"] += 3
    for kw in ("cyberpunk", "sci-fi", "scifi", "espacio", "futur", "robot", "androide", "neon",
               "laser", "plasma", "nave", "alien", "estacion espacial"):
        if kw in n:
            pts["accion_scifi"] += 3
    for kw in ("aventura", "templo", "azteca", "maya", "ruinas", "tesoro", "piramide", "misterio", "explorar", "acertijo"):
        if kw in n:
            pts["aventura_3d"] += 3

    mejor = max(pts.items(), key=lambda kv: kv[1])
    if mejor[1] == 0:
        # Por preferencia directa de Morlet, un pedido genérico «Crea un juego» usa el motor estrella Battle Royale 3D completo
        return "battle_royale"
    return mejor[0]


def extraer_motor_3d(texto: str) -> str:
    """Detecta qué motor CAD/3D pidió el usuario: 'freecad', 'mixto' o 'blender'."""
    n = _norm(texto)
    pide_fc = bool(re.search(r"\b(?:free\s*cad|freecad|fcstd|step|brep)\b|\ben\s+cad\b|\bcon\s+cad\b|\bpiezas\s+cad\b", n))
    pide_bl = bool(re.search(r"\bblender\b", n))
    if pide_fc and pide_bl:
        return "mixto"
    if pide_fc:
        return "freecad"
    return "blender"


# ------------------------------------------------------------------ Plantillas maestras de GDD (respaldo + estructura)

PRESETS_GDD: dict[str, dict[str, Any]] = {
    "battle_royale": {
        "genero": "battle_royale",
        "genero_nombre": "Battle Royale Táctico 3D (estilo PUBG Mobile)",
        "titulo": "Crónicas Árticas: Erangel 3D",
        "subtitulo": "Sobrevive con tu escuadra en campo abierto, monta el Caballo Espectral, cruza el Portal Azul y sé el Eliminador As.",
        "sinopsis": (
            "El sol ilumina las colinas y aldeas árticas mientras la tormenta azul comienza a cerrarse sobre el valle.\n\n"
            "Equipa tu rifle ACE32 y tu UZI, apunta con mira Holográfica o 6x, saquea cajas de botín con humo verde, "
            "lanza granadas de fragmentación o humo, cabalga a 85 km/h en tu Caballo Espectral o deja que la IA táctica de Matick juegue en vivo."
        ),
        "clima": "nieve",
        "camara": "third_person_br",
        "hud_estilo": "pubg_br",
        "paleta": {
            "fondo": "#68a8dc",
            "niebla": "#b2d0e6",
            "luz_ambiente": "#dceeff",
            "luz_calida": "#fff1cc",
            "protagonista": "#262335",
            "secundario": "#d83848",
            "acento": "#20b4ff",
            "brillo": "#4cf0ff",
            "peligro": "#ff4252",
        },
        "protagonista": {
            "nombre": "Valkiria Ártica",
            "estilo": "operadora_pubg",
            "frase_inicio": "Escuadra lista en tierra. La zona segura ya está marcada; aseguremos equipamiento nivel tres y vamos por la victoria.",
            "voz": "dalia",
        },
        "musica_prompt": (
            "Epic modern tactical battle royale video game soundtrack like PUBG Mobile Arctic lobby and action theme, "
            "cinematic brass hits, driving rhythmic percussion, soaring heroic strings, crisp energetic hybrid orchestral, instrumental only"
        ),
        "musica_bpm": 124,
        "enemigo_nombre": "Operador Rival",
        "enemigo_cantidad": 18,
        "reliquias": [
            {"id": "suministro_alfa", "nombre": "Caja Aérea · Mira 6x y Casco Niv.3", "zona": "Aldea Norte · Techos Terracota"},
            {"id": "suministro_beta", "nombre": "Estuche Táctico · Chaleco Niv.3", "zona": "Colina del Portal Azul"},
            {"id": "suministro_omega", "nombre": "Núcleo Ártico · Munición y Botiquines", "zona": "Puesto del Bosque Este"},
        ],
        "notas_lore": [
            {
                "titulo": "Manual Táctico de Escuadra (Xbox Series X y PC)",
                "texto": "Control Xbox Series X (100% nativo): LS mover (click LS Sprint · x2 Auto-correr) · RS cámara (click RS PPP 3ª/1ª) · LT apuntar con Aim Assist · RT disparar con vibración · A saltar · B agacharse (mantener = tumbarse) · X interactuar/saquear/montar caballo/recargar · Y cambiar ACE32↔UZI · LB cambiar mira (LT+LB/RB Peek izq/der) · RB granada Frag (mantener = Humo) · D-Pad ↑ Botiquín / ↓ Bebida / ← Humo / → Frag · View (Ventanas) Caja de Botín o IA Juega · Menu (≡) Pausa.",
            },
        ],
        "npcs": [
            {
                "id": "viviana",
                "nombre": "Viviana",
                "rol": "Francotiradora de escuadra #2",
                "voz": "paloma",
                "saludo": "¡Morlet, te cubro el flanco izquierdo! Vi movimiento cerca de las casas de techo naranja y un caballo espectral listo junto al camino.",
                "personalidad": "Compañera mexicana de escuadra táctica, alegre y precisa con rifle francotirador. Da avisos de enemigos, botín y cierre de zona.",
                "opciones": [
                    "¿Dónde viste enemigos?",
                    "Cúbreme mientras rotamos a la zona segura",
                    "¿Dónde está el Portal Azul o el caballo?",
                ],
                "pos": [-4.5, 0.0, 4.0],
            },
            {
                "id": "manny",
                "nombre": "Manny",
                "rol": "Asalto de escuadra #3",
                "voz": "jorge",
                "saludo": "¡A darle con todo! Tengo granadas de humo y botiquines listos; si se cierra la zona azul nos lanzamos por el portal o en caballo.",
                "personalidad": "Compañero mexicano valiente y bromista de combate cercano en escuadra. Aconseja sobre cajas de botín, chalecos nivel 3 y empujar casas.",
                "opciones": [
                    "Vamos por una caja de botín",
                    "Dame consejos para ser Eliminador As",
                    "Mantén la formación conmigo",
                ],
                "pos": [4.8, 0.0, 3.6],
            },
            {
                "id": "sincebolla",
                "nombre": "SinCebollaXfa",
                "rol": "Soporte médico de escuadra #4",
                "voz": "jorge",
                "saludo": "¡Qué onda jefe! Aquí traigo bebidas energéticas y botiquines. Recuerda activar la IA jugadora con la tecla B cuando quieras verme rotar solo.",
                "personalidad": "Compañero relajado y muy leal de la escuadra, experto en curación, humo y bebidas energéticas.",
                "opciones": [
                    "¿Cuándo conviene usar bebida energética?",
                    "¿Cómo usamos el humo en combate?",
                    "¡Excelente partida equipo!",
                ],
                "pos": [0.6, 0.0, 6.2],
            },
        ],
        "mision_principal": "Sobrevive dentro de la Zona Segura, equipa tu escuadra y elimina a los rivales para ser el Eliminador As.",
    },
    "survival_horror": {
        "genero": "survival_horror",
        "genero_nombre": "Survival Horror 3D (estilo RE2)",
        "titulo": "Protocolo Sombras: Comisaría Nocturna",
        "subtitulo": "Sobrevive al vestíbulo central, reúne los tres medallones y escapa bajo la tormenta.",
        "sinopsis": (
            "La lluvia golpea los vitrales de la antigua comisaría central. Un brote biológico dejó "
            "atrapados a los últimos sobrevivientes entre pasillos en penumbra.\n\n"
            "Solo con tu linterna táctica y munición limitada deberás recuperar los tres Medallones "
            "de la Diosa, abrir la compuerta de evacuación y descubrir qué ocurrió en el ala norte."
        ),
        "clima": "lluvia",
        "camara": "third_person_ots",
        "hud_estilo": "horror_re",
        "paleta": {
            "fondo": "#090d11",
            "niebla": "#0c1318",
            "luz_ambiente": "#2a3846",
            "luz_calida": "#ffba75",
            "protagonista": "#c8323b",
            "secundario": "#20262e",
            "acento": "#d8a44a",
            "brillo": "#5be0c8",
            "peligro": "#ff3b3b",
        },
        "protagonista": {
            "nombre": "Valeria Cruz",
            "estilo": "tactico",
            "frase_inicio": "La tormenta empeora y la energía falló. Tengo que encontrar los tres medallones y salir de aquí con vida.",
            "voz": "dalia",
        },
        "musica_prompt": (
            "Dark cinematic survival horror video game soundtrack, slow melancholic haunting piano, "
            "deep ominous cello and low brass drones, eerie rainy atmosphere, subtle tension pulse, instrumental only"
        ),
        "musica_bpm": 72,
        "enemigo_nombre": "Acechador Biológico",
        "enemigo_cantidad": 4,
        "reliquias": [
            {"id": "medallon_leon", "nombre": "Medallón del León", "zona": "Salón Central · Balcón Oeste"},
            {"id": "medallon_diosa", "nombre": "Medallón de la Diosa", "zona": "Ala Este · Archivo Oscuro"},
            {"id": "medallon_aguila", "nombre": "Medallón del Águila", "zona": "Ala Norte · Patio de Lluvia"},
        ],
        "notas_lore": [
            {
                "titulo": "Bitácora del Oficial Morales",
                "texto": "Sellamos la compuerta sur con el mecanismo de los tres medallones. Si alguien llega al vestíbulo, revisen el balcón superior y el ala este. No disparen a lo loco: la linterna ayuda a detectar a los acechadores antes de que embistan.",
            },
            {
                "titulo": "Nota de Evacuación",
                "texto": "El generador auxiliar mantiene encendidas las lámparas de pared. Habla con el cabo Darío cerca de la estatua; él conoce el código del patio norte.",
            },
        ],
        "npcs": [
            {
                "id": "dario",
                "nombre": "Cabo Darío",
                "rol": "Oficial sobreviviente",
                "voz": "jorge",
                "saludo": "¡Ey, qué bueno ver a alguien con vida! Mantén tu linterna encendida, hay cosas rondando los pasillos y necesitamos los tres medallones para abrir la salida.",
                "personalidad": "Oficial mexicano valiente, tenso pero solidario, herido de una pierna junto a la estatua del vestíbulo. Da pistas sobre los medallones y las criaturas.",
                "opciones": [
                    "¿Dónde encuentro los medallones?",
                    "¿Qué pasó en la comisaría?",
                    "¿Tienes munición o botiquines?",
                ],
                "pos": [-3.6, 0.0, 2.2],
            },
            {
                "id": "elena",
                "nombre": "Dra. Elena Vega",
                "rol": "Investigadora forense",
                "voz": "paloma",
                "saludo": "Shhh, baja la voz. Logré descifrar los planos de la estatua central: cuando reúnas los tres medallones, el mecanismo abrirá la salida.",
                "personalidad": "Científica aguda y serena que investiga el brote en el ala de archivos. Habla español de México natural y da consejos tácticos.",
                "opciones": [
                    "¿Cómo vencemos a los acechadores?",
                    "¿Qué descubriste sobre el brote?",
                    "Quédate aquí, yo abriré la compuerta.",
                ],
                "pos": [4.4, 0.0, -3.4],
            },
        ],
        "mision_principal": "Reúne los 3 Medallones de la Diosa y activa la estatua central para escapar.",
    },
    "rpg_fantasia": {
        "genero": "rpg_fantasia",
        "genero_nombre": "RPG de Fantasía 3D + NPCs IA (estilo Skyrim)",
        "titulo": "Crónicas de Valhielo: Ecos del Norte",
        "subtitulo": "Explora la aldea nocturna, conversa con sus habitantes con IA y recupera las reliquias rúnicas.",
        "sinopsis": (
            "La nieve cae suavemente sobre Valhielo mientras las antorchas iluminan las cabañas de madera y piedra.\n\n"
            "Los antiguos guardianes draugr han despertado en las ruinas del norte. Habla con los aldeanos, "
            "empuña tu acero y tu magia arcana, y devuelve las tres Runas del Alba al santuario central."
        ),
        "clima": "nieve",
        "camara": "third_person_rpg",
        "hud_estilo": "rpg_skyrim",
        "paleta": {
            "fondo": "#0b141c",
            "niebla": "#11202c",
            "luz_ambiente": "#3e5870",
            "luz_calida": "#ffae52",
            "protagonista": "#252932",
            "secundario": "#3a2c22",
            "acento": "#d8a84e",
            "brillo": "#54d6ff",
            "peligro": "#4ad8ff",
        },
        "protagonista": {
            "nombre": "Kael del Norte",
            "estilo": "armadura_nordica",
            "frase_inicio": "Qué fría está la noche en Valhielo. Debo hablar con Sven y Astrid antes de adentrarme en las ruinas.",
            "voz": "jorge",
        },
        "musica_prompt": (
            "Atmospheric Nordic fantasy RPG soundtrack like Skyrim night exploration, gentle harp arpeggios, "
            "warm low strings, soft Nordic flute, distant mystical choir pad, peaceful snowy medieval village at night, instrumental only"
        ),
        "musica_bpm": 80,
        "enemigo_nombre": "Guerrero Draugr",
        "enemigo_cantidad": 4,
        "reliquias": [
            {"id": "runa_escarcha", "nombre": "Runa de la Escarcha", "zona": "Ruinas del Norte"},
            {"id": "runa_forja", "nombre": "Runa de la Forja", "zona": "Sendero del Bosque Este"},
            {"id": "runa_alba", "nombre": "Runa del Alba", "zona": "Altar de Piedra Oeste"},
        ],
        "notas_lore": [
            {
                "titulo": "Pergamino del Santuario",
                "texto": "Tres runas sostienen el pacto de Valhielo. Cuando el portador las reúna junto al Obelisco del Alba, la niebla de los draugr retrocederá hasta la próxima era.",
            },
        ],
        "npcs": [
            {
                "id": "sven",
                "nombre": "Sven el Bardo",
                "rol": "Bardo de la aldea",
                "voz": "jorge",
                "saludo": "¡Ah, viajero! Qué bueno verte por Valhielo esta noche. Si buscas gloria, los draugr están rondando las ruinas del norte con nuestras runas sagradas.",
                "personalidad": "Bardo nórdico amigable y algo fanfarrón que vive en la aldea de Valhielo. Habla español de México cálido y épico, conoce leyendas, chismes de la aldea y la ubicación de las runas.",
                "opciones": [
                    "¿Qué sabes sobre las ruinas del norte?",
                    "Cuéntame una leyenda de Valhielo.",
                    "¿Quién más necesita ayuda aquí?",
                ],
                "pos": [-4.2, 0.0, 3.0],
            },
            {
                "id": "astrid",
                "nombre": "Astrid la Herrera",
                "rol": "Maestra forjadora",
                "voz": "dalia",
                "saludo": "Acércate al fuego, forastero. Mi acero aguanta el frío, pero contra los draugr te va a convenir combinar golpes de espada con tu hechizo de fuego.",
                "personalidad": "Herrera experta, directa y sabia que trabaja cerca de la forja de Valhielo. Aconseja sobre combate, magia y la Runa de la Forja.",
                "opciones": [
                    "¿Cómo peleo mejor contra los draugr?",
                    "¿Dónde quedó la Runa de la Forja?",
                    "Forjas unas armas increíbles.",
                ],
                "pos": [4.8, 0.0, 2.6],
            },
            {
                "id": "hilde",
                "nombre": "Hilde la Sabia",
                "rol": "Guardiana del santuario",
                "voz": "paloma",
                "saludo": "Los vientos susurran tu nombre, viajero. Trae las tres runas al santuario central y el sello antiguo volverá a brillar.",
                "personalidad": "Anciana mística serena que protege el obelisco central de Valhielo. Conoce la magia antigua y guía al jugador en su misión.",
                "opciones": [
                    "¿Para qué sirven las tres runas?",
                    "¿Qué amenaza despierta en la niebla?",
                    "Volveré con las runas.",
                ],
                "pos": [0.8, 0.0, -4.6],
            },
        ],
        "mision_principal": "Habla con los habitantes de Valhielo, recupera las 3 Runas del Alba y devuélvelas al santuario.",
    },
    "accion_scifi": {
        "genero": "accion_scifi",
        "genero_nombre": "Acción Sci-Fi / Cyberpunk 3D",
        "titulo": "Horizonte Neón: Estación Orbital 9",
        "subtitulo": "Infiltra el núcleo cuántico, conversa con androides IA y recupera los tres núcleos de datos.",
        "sinopsis": (
            "Una tormenta magnética aisló la Estación Orbital 9. Los centinelas de seguridad perdieron control "
            "y sellaron el reactor central.\n\n"
            "Equipa tu rifle de plasma, coordínate con los androides aliados y recupera los tres Núcleos Cuánticos."
        ),
        "clima": "brasas",
        "camara": "third_person_ots",
        "hud_estilo": "scifi_hud",
        "paleta": {
            "fondo": "#070b14",
            "niebla": "#0b1426",
            "luz_ambiente": "#284068",
            "luz_calida": "#38e8ff",
            "protagonista": "#1e6e9e",
            "secundario": "#161d2e",
            "acento": "#ff4fd8",
            "brillo": "#38e8ff",
            "peligro": "#ff3b6b",
        },
        "protagonista": {
            "nombre": "Comandante Nova",
            "estilo": "traje_ciber",
            "frase_inicio": "Sistemas en línea. Tengo que estabilizar el núcleo cuántico antes de que la estación colapse.",
            "voz": "dalia",
        },
        "musica_prompt": (
            "Cyberpunk sci-fi action game soundtrack, atmospheric analog synthwave pads, deep pulsing bassline, "
            "futuristic neon space station mood, tense rhythmic electronic percussion, instrumental only"
        ),
        "musica_bpm": 108,
        "enemigo_nombre": "Centinela Autónomo",
        "enemigo_cantidad": 4,
        "reliquias": [
            {"id": "nucleo_alfa", "nombre": "Núcleo Cuántico Alfa", "zona": "Cubierta Superior"},
            {"id": "nucleo_beta", "nombre": "Núcleo Cuántico Beta", "zona": "Laboratorio Este"},
            {"id": "nucleo_omega", "nombre": "Núcleo Cuántico Omega", "zona": "Muelle Norte"},
        ],
        "notas_lore": [
            {
                "titulo": "Registro del Reactor 09",
                "texto": "Los tres núcleos fueron eyectados por seguridad. Recupéralos y regresa al Monolito Cuántico central para restaurar la IA de navegación.",
            },
        ],
        "npcs": [
            {
                "id": "orion",
                "nombre": "Orión-7",
                "rol": "Androide ingeniero",
                "voz": "jorge",
                "saludo": "Comandante, qué alivio que llegó. Mis sensores detectan tres núcleos cuánticos activos y varios centinelas hostiles patrullando el perímetro.",
                "personalidad": "Androide ingeniero leal y un poco sarcástico con acento mexicano natural. Ayuda a ubicar los núcleos y explica cómo hackear la estación.",
                "opciones": [
                    "¿Cuál es el estado del reactor?",
                    "¿Dónde están los tres núcleos?",
                    "¿Cómo desactivo a los centinelas?",
                ],
                "pos": [-3.8, 0.0, 2.5],
            },
        ],
        "mision_principal": "Recupera los 3 Núcleos Cuánticos y reactiva el Monolito Central.",
    },
    "aventura_3d": {
        "genero": "aventura_3d",
        "genero_nombre": "Aventura y Misterio 3D",
        "titulo": "El Templo del Sol Oculto",
        "subtitulo": "Explora las ruinas sagradas, descifra sus secretos y despierta el altar ancestral.",
        "sinopsis": (
            "Entre la neblina de la sierra mexicana se alza un templo olvidado que guarda tres reliquias de jade.\n\n"
            "Explora sus patios iluminados por antorchas, conversa con el cronista y enfrenta a los guardianes de piedra."
        ),
        "clima": "niebla",
        "camara": "third_person_rpg",
        "hud_estilo": "rpg_skyrim",
        "paleta": {
            "fondo": "#0e1210",
            "niebla": "#18221c",
            "luz_ambiente": "#445c4c",
            "luz_calida": "#ffba58",
            "protagonista": "#9e4d28",
            "secundario": "#2b3028",
            "acento": "#e0b044",
            "brillo": "#3be098",
            "peligro": "#ff6238",
        },
        "protagonista": {
            "nombre": "Mateo Solís",
            "estilo": "explorador",
            "frase_inicio": "Al fin llegamos al templo del sol. Hay que revisar el altar y recuperar las tres reliquias de jade.",
            "voz": "jorge",
        },
        "musica_prompt": (
            "Mystical adventure video game soundtrack, ambient wooden flute, ancient stone percussion, "
            "lush warm strings, mysterious Mesoamerican temple exploration at twilight, instrumental only"
        ),
        "musica_bpm": 88,
        "enemigo_nombre": "Guardián de Obsidiana",
        "enemigo_cantidad": 4,
        "reliquias": [
            {"id": "jade_sol", "nombre": "Reliquia del Sol", "zona": "Patio del Este"},
            {"id": "jade_jaguar", "nombre": "Reliquia del Jaguar", "zona": "Senda del Norte"},
            {"id": "jade_viento", "nombre": "Reliquia del Viento", "zona": "Terraza Oeste"},
        ],
        "notas_lore": [
            {
                "titulo": "Estela de Jade",
                "texto": "Quien devuelva el Sol, el Jaguar y el Viento al altar central abrirá la cámara del conocimiento antiguo.",
            },
        ],
        "npcs": [
            {
                "id": "citlali",
                "nombre": "Citlali",
                "rol": "Arqueóloga y guía",
                "voz": "dalia",
                "saludo": "¡Por fin llegaste! Este templo tiene mecanismos increíbles, pero los guardianes despertaron en cuanto abrimos la puerta.",
                "personalidad": "Arqueóloga mexicana entusiasta e inteligente que estudia el templo ancestral. Comparte pistas sobre las reliquias y la historia del lugar.",
                "opciones": [
                    "¿Dónde están las reliquias de jade?",
                    "¿Qué significan los símbolos del altar?",
                    "Ten cuidado, yo me encargo de los guardianes.",
                ],
                "pos": [-3.8, 0.0, 2.8],
            },
        ],
        "mision_principal": "Encuentra las 3 Reliquias de Jade y actívalas en el Altar Central.",
    },
}


# ------------------------------------------------------------------ Helpers de JSON / Disco

def _escribir_json(ruta: Path, datos: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(ruta.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, ruta)


def _leer_json(ruta: Path) -> dict[str, Any]:
    try:
        d = json.loads(ruta.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _extraer_json_objeto(texto: str) -> dict[str, Any] | None:
    raw = str(texto or "").strip()
    if not raw:
        return None
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S | re.I)
    raw = re.sub(r"<\|channel>thought.*?<channel\|>", "", raw, flags=re.S | re.I)
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw, re.I)
    cand = m.group(1) if m else raw
    i = cand.find("{")
    j = cand.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        obj = json.loads(cand[i:j + 1])
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def _limpiar_linea_npc(texto: str) -> str:
    t = re.sub(r"<think>.*?</think>", "", str(texto or ""), flags=re.S | re.I)
    t = re.sub(r"<\|channel>thought[\s\S]*?(?:<channel\|>|$)", "", t, flags=re.I)
    t = re.sub(r"\*[^*]{1,120}\*", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:Pienso|Pensamiento|Respuesta|Razonamiento|[A-ZÁÉÍÓÚÑ][a-zA-Záéíóúñ]{1,20})\s*:\s*", "", t).strip()
    if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "«" and t[-1] == "»")):
        t = t[1:-1].strip()
    return t


# ------------------------------------------------------------------ Generadores de soporte (Ambiente WAV + Portada SVG)

def _generar_ambiente_wav(destino_wav: Path, genero: str, duracion_s: float = 28.0) -> Path:
    """Genera una banda sonora ambiental estéreo cinematográfica en Python puro (sin GPU, ~0.4 s)
    como respaldo garantizado y capa ambiental adicional."""
    destino_wav.parent.mkdir(parents=True, exist_ok=True)
    sr = 22050
    n_muestras = int(sr * max(10.0, min(45.0, duracion_s)))

    if genero == "battle_royale":
        acordes = [(110.00, 164.81, 220.00, 329.63), (98.00, 146.83, 196.00, 293.66)]
        pulso_hz = 2.1
        brillo = 0.52
    elif genero == "survival_horror":
        acordes = [(65.41, 77.78, 98.00, 196.00), (61.74, 73.42, 92.50, 185.00)]
        pulso_hz = 0.65
        brillo = 0.22
    elif genero == "rpg_fantasia":
        acordes = [(73.42, 110.00, 146.83, 220.00), (82.41, 123.47, 164.81, 246.94)]
        pulso_hz = 0.45
        brillo = 0.38
    elif genero == "accion_scifi":
        acordes = [(55.00, 110.00, 164.81, 220.00), (65.41, 130.81, 196.00, 261.63)]
        pulso_hz = 1.8
        brillo = 0.45
    else:
        acordes = [(82.41, 123.47, 164.81, 246.94), (73.42, 110.00, 146.83, 220.00)]
        pulso_hz = 0.55
        brillo = 0.34

    # Intentar versión vectorizada rápida con numpy si está instalado
    try:
        import numpy as np  # type: ignore[import-not-found]
        t = np.linspace(0.0, duracion_s, n_muestras, endpoint=False, dtype=np.float32)
        seg_mitad = duracion_s * 0.5
        fade_acorde = 0.5 * (1.0 - np.cos(2.0 * np.pi * t / duracion_s))
        w1 = 1.0 - fade_acorde
        w2 = fade_acorde

        pad_l = np.zeros(n_muestras, dtype=np.float32)
        pad_r = np.zeros(n_muestras, dtype=np.float32)
        for idx, (f1, f2) in enumerate(zip(acordes[0], acordes[1])):
            amp = (0.24 / (idx + 1.0)) * (1.0 if idx < 2 else brillo)
            detune = 1.0 + (0.003 if idx % 2 == 0 else -0.0025)
            pad_l += amp * (w1 * np.sin(2.0 * np.pi * f1 * t) + w2 * np.sin(2.0 * np.pi * f2 * t))
            pad_r += amp * (w1 * np.sin(2.0 * np.pi * f1 * detune * t + 0.4) + w2 * np.sin(2.0 * np.pi * f2 * detune * t + 0.6))

        # Motivo melódico suave (arpa / piano / arpegio)
        notas = [acordes[0][2] * 2, acordes[0][3] * 1.5, acordes[1][2] * 2, acordes[1][3] * 1.25]
        mel = np.zeros(n_muestras, dtype=np.float32)
        paso_s = 2.0 if genero != "accion_scifi" else 0.75
        n_pasos = int(duracion_s / paso_s)
        for k in range(n_pasos):
            ini = int(k * paso_s * sr)
            fin = min(n_muestras, int((k + 1.2) * paso_s * sr))
            if fin <= ini:
                continue
            lt = np.arange(fin - ini, dtype=np.float32) / sr
            env = np.exp(-lt * (1.9 if genero == "survival_horror" else 2.6)) * np.minimum(1.0, lt * 35.0)
            freq = notas[k % len(notas)]
            mel[ini:fin] += 0.14 * env * (np.sin(2.0 * np.pi * freq * lt) + 0.3 * np.sin(4.0 * np.pi * freq * lt))

        # Textura ambiental (lluvia/viento filtrado) + respiración grave
        rng = np.random.default_rng(42)
        ruido = rng.standard_normal(n_muestras).astype(np.float32)
        kernel = np.ones(15, dtype=np.float32) / 15.0
        viento = np.convolve(ruido, kernel, mode="same") * (0.09 if genero == "survival_horror" else 0.05)
        pulso = 0.85 + 0.15 * np.sin(2.0 * np.pi * pulso_hz * t)

        # Fade in / out suave para loop limpio
        fade_n = min(int(sr * 1.2), n_muestras // 4)
        ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
        left = (pad_l * pulso + mel * 0.9 + viento) * 0.75
        right = (pad_r * pulso + mel * 1.05 + viento * 0.85) * 0.75
        left[:fade_n] *= ramp
        right[:fade_n] *= ramp
        left[-fade_n:] *= ramp[::-1]
        right[-fade_n:] *= ramp[::-1]

        inter = np.empty(n_muestras * 2, dtype=np.int16)
        inter[0::2] = np.clip(left * 32767.0, -32767, 32767).astype(np.int16)
        inter[1::2] = np.clip(right * 32767.0, -32767, 32767).astype(np.int16)
        with wave.open(str(destino_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(inter.tobytes())
        return destino_wav
    except Exception:
        # Respaldo puro sin numpy
        frames = bytearray()
        f_base = acordes[0][0]
        f_quinta = acordes[0][2]
        fade_n = min(sr, n_muestras // 4)
        for i in range(n_muestras):
            t = i / sr
            env = 1.0
            if i < fade_n:
                env = i / fade_n
            elif i > n_muestras - fade_n:
                env = (n_muestras - i) / fade_n
            v = env * 0.25 * (math.sin(2 * math.pi * f_base * t) + 0.5 * math.sin(2 * math.pi * f_quinta * t))
            s = max(-32767, min(32767, int(v * 32767)))
            frames += struct.pack("<hh", s, s)
        with wave.open(str(destino_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(frames))
        return destino_wav


def _convertir_audio_mp3(origen: Path, destino_mp3: Path) -> Path:
    if FFMPEG_BIN.is_file():
        try:
            r = subprocess.run(
                [str(FFMPEG_BIN), "-y", "-i", str(origen), "-codec:a", "libmp3lame", "-b:a", "160k", str(destino_mp3)],
                capture_output=True,
                timeout=60,
                creationflags=_NO_VENTANA,
            )
            if r.returncode == 0 and destino_mp3.is_file() and destino_mp3.stat().st_size > 500:
                return destino_mp3
        except Exception:
            pass
    return origen


def _generar_portada_svg(destino: Path, gdd: dict[str, Any]) -> Path:
    pal = gdd.get("paleta") or {}
    c_bg = html.escape(str(pal.get("fondo") or "#090d11"))
    c_fog = html.escape(str(pal.get("niebla") or "#14202b"))
    c_acc = html.escape(str(pal.get("acento") or "#d8a44a"))
    c_glow = html.escape(str(pal.get("brillo") or "#5be0c8"))
    titulo = html.escape(str(gdd.get("titulo") or "Videojuego 3D"))[:46]
    sub = html.escape(str(gdd.get("genero_nombre") or "Videojuego 3D · Matick"))[:52]
    prota = html.escape(str((gdd.get("protagonista") or {}).get("nombre") or "Héroe"))[:36]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" width="640" height="360">'
        f'<defs>'
        f'<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{c_bg}"/><stop offset="55%" stop-color="{c_fog}"/><stop offset="100%" stop-color="#05070a"/>'
        f'</linearGradient>'
        f'<radialGradient id="halo" cx="72%" cy="32%" r="55%">'
        f'<stop offset="0%" stop-color="{c_acc}" stop-opacity="0.34"/><stop offset="100%" stop-color="{c_bg}" stop-opacity="0"/>'
        f'</radialGradient>'
        f'</defs>'
        f'<rect width="640" height="360" fill="url(#bg)"/>'
        f'<rect width="640" height="360" fill="url(#halo)"/>'
        f'<path d="M0 290 L110 230 L215 268 L340 198 L470 255 L560 212 L640 248 L640 360 L0 360 Z" fill="#06090d" opacity="0.82"/>'
        f'<circle cx="485" cy="112" r="46" fill="{c_glow}" opacity="0.16"/>'
        f'<circle cx="485" cy="112" r="22" fill="{c_acc}" opacity="0.45"/>'
        f'<rect x="34" y="34" rx="14" ry="14" width="240" height="28" fill="{c_acc}" opacity="0.22"/>'
        f'<text x="48" y="53" fill="{c_acc}" font-family="Segoe UI,Arial,sans-serif" font-size="12" font-weight="700" letter-spacing="1">{sub}</text>'
        f'<text x="34" y="168" fill="#f5f3ec" font-family="Segoe UI,Arial,sans-serif" font-size="30" font-weight="800">{titulo}</text>'
        f'<text x="34" y="204" fill="#c7d0da" font-family="Segoe UI,Arial,sans-serif" font-size="14">Protagonista: {prota} · 3D Blender + Música + Voces + NPCs IA</text>'
        f'<rect x="34" y="296" rx="8" ry="8" width="166" height="34" fill="{c_acc}"/>'
        f'<text x="117" y="318" text-anchor="middle" fill="#0a0c10" font-family="Segoe UI,Arial,sans-serif" font-size="13" font-weight="800">▶ MATICK 3D ENGINE</text>'
        f'</svg>'
    )
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(svg, encoding="utf-8")
    return destino


# ------------------------------------------------------------------ Gestor principal de Creador de Videojuegos

class _GestorJuegosStudio:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        CARPETA_JUEGOS.mkdir(parents=True, exist_ok=True)
        DATOS_STUDIO.mkdir(parents=True, exist_ok=True)

    # ---------- Estado y capacidades conectadas
    def estado(self, server: Any = None) -> dict[str, Any]:
        blender_exe = find_blender()
        freecad_exe = find_freecad_cmd()
        ms_est = musica_studio.STUDIO.estado()
        voz_obj = getattr(server, "voz", None)
        voz_info = voz_obj.voces() if voz_obj is not None else {"voces": []}
        voces_disp = [v["id"] for v in (voz_info.get("voces") or []) if v.get("disponible")]
        three_ok = (Path(__file__).resolve().parent / "web" / "vendor" / "three-bundle.mjs").is_file()
        return {
            "ok": True,
            "motores": {
                "blender": bool(blender_exe and WORKER_BLENDER.is_file()),
                "blender_ruta": str(blender_exe or ""),
                "freecad": bool(freecad_exe and WORKER_FREECAD.is_file()),
                "freecad_ruta": str(freecad_exe or ""),
                "musica_acestep": bool(ms_est.get("acestep_listo") and ms_est.get("runtime_listo")),
                "qwen_tts": bool(ms_est.get("qwen_tts_listo") and ms_est.get("runtime_listo")),
                "voz_neural": bool(voces_disp) or True,
                "voces_disponibles": voces_disp,
                "motor_3d": three_ok,
                "ffmpeg": FFMPEG_BIN.is_file(),
            },
            "carpeta_juegos": str(CARPETA_JUEGOS),
            "juegos": self.listar_juegos(),
            "jobs_activos": [j for j in self._jobs.values() if j.get("estado") == "trabajando"],
        }

    def listar_juegos(self) -> list[dict[str, Any]]:
        salida: list[dict[str, Any]] = []
        if not CARPETA_JUEGOS.is_dir():
            return salida
        for d in sorted(CARPETA_JUEGOS.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            jf = d / "juego.json"
            if not jf.is_file():
                continue
            data = _leer_json(jf)
            if not data:
                continue
            salida.append({
                "id": d.name,
                "titulo": str(data.get("titulo") or d.name),
                "subtitulo": str(data.get("subtitulo") or ""),
                "genero": str(data.get("genero") or "survival_horror"),
                "genero_nombre": str(data.get("genero_nombre") or "Videojuego 3D"),
                "clima": str(data.get("clima") or "lluvia"),
                "creado_ts": float(data.get("creado_ts") or d.stat().st_mtime),
                "ruta": str(d),
                "url_jugar": f"/app/juegos-studio/jugar?id={d.name}",
                "url_portada": f"/v1/juegos-studio/archivo?id={d.name}&ruta=assets/portada.svg",
                "resumen_pipeline": data.get("pipeline") or {},
                "total_npcs": len(data.get("npcs") or []),
                "total_assets_3d": len((data.get("assets") or {}).get("modelos_3d") or {}),
                "tiene_musica": bool((data.get("assets") or {}).get("musica")),
                "tiene_voces": bool((data.get("assets") or {}).get("voces")),
            })
        return salida

    def obtener_juego(self, slug: str) -> dict[str, Any]:
        s = str(slug or "").strip()
        if not _SAFE_SLUG.fullmatch(s):
            raise ValueError("Identificador de juego no válido.")
        carpeta = (CARPETA_JUEGOS / s).resolve()
        if CARPETA_JUEGOS.resolve() not in carpeta.parents or not (carpeta / "juego.json").is_file():
            raise FileNotFoundError(f"No encontré el videojuego «{s}».")
        return _leer_json(carpeta / "juego.json")

    def borrar_juego(self, slug: str) -> dict[str, Any]:
        s = str(slug or "").strip()
        if not _SAFE_SLUG.fullmatch(s):
            raise ValueError("Identificador de juego no válido.")
        carpeta = (CARPETA_JUEGOS / s).resolve()
        if CARPETA_JUEGOS.resolve() not in carpeta.parents or not carpeta.is_dir():
            raise FileNotFoundError(f"No encontré el videojuego «{s}».")
        shutil.rmtree(carpeta)
        return {"ok": True, "id": s, "borrado": True}

    def abrir_carpeta(self, slug: str) -> Path:
        s = str(slug or "").strip()
        if not _SAFE_SLUG.fullmatch(s):
            raise ValueError("Identificador de juego no válido.")
        carpeta = (CARPETA_JUEGOS / s).resolve()
        if CARPETA_JUEGOS.resolve() not in carpeta.parents or not carpeta.is_dir():
            raise FileNotFoundError(f"No encontré el videojuego «{s}».")
        if os.name == "nt":
            os.startfile(str(carpeta))  # type: ignore[attr-defined]
        return carpeta

    def resolver_archivo_http(self, slug: str, rel_ruta: str) -> tuple[Path, str]:
        s = str(slug or "").strip()
        if not _SAFE_SLUG.fullmatch(s):
            raise ValueError("Identificador de juego no válido.")
        rel = str(rel_ruta or "").strip().replace("\\", "/").lstrip("/")
        if not rel or ".." in rel.split("/"):
            raise ValueError("Ruta de asset no válida.")
        base = (CARPETA_JUEGOS / s).resolve()
        destino = (base / rel).resolve()
        if base not in destino.parents or not destino.is_file():
            raise FileNotFoundError("Asset del juego no encontrado.")
        mime = _MIME_ASSETS.get(destino.suffix.lower(), "application/octet-stream")
        return destino, mime

    # ---------- Gestión de jobs en segundo plano
    def _crear_job(self, prompt: str) -> dict[str, Any]:
        jid = f"jg-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:5]}"
        job = {
            "id": jid,
            "estado": "trabajando",
            "fase": "Iniciando Estudio de Videojuegos 3D…",
            "porcentaje": 4,
            "prompt": prompt[:500],
            "log": [],
            "inicio_ts": time.time(),
            "fin_ts": None,
            "resultado": None,
            "error": "",
        }
        with self._lock:
            self._jobs[jid] = job
            if len(self._jobs) > 25:
                for viejo in sorted(self._jobs.values(), key=lambda x: x["inicio_ts"])[:-25]:
                    self._jobs.pop(viejo["id"], None)
        return dict(job)

    def _act_job(self, jid: str, **campos: Any) -> None:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                return
            log_msg = campos.pop("log_msg", None)
            job.update(campos)
            if log_msg:
                job["log"].append({"t": round(time.time() - job["inicio_ts"], 1), "msg": str(log_msg)})

    def obtener_job(self, jid: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(str(jid or "").strip())
            if not job:
                raise FileNotFoundError("Trabajo de creación de juego no encontrado.")
            return dict(job)

    # ---------- Fase 1: Diseño de Juego (GDD) con LLM + respaldo inteligente
    def _disenar_gdd(
        self,
        server: Any,
        prompt: str,
        genero_forzado: str = "",
        *,
        backend: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], str]:
        genero = genero_forzado if genero_forzado in PRESETS_GDD else extraer_genero(prompt)
        base = json.loads(json.dumps(PRESETS_GDD[genero], ensure_ascii=False))
        n_prompt = _norm(prompt)

        # Ajustes directos detectados del prompt de Morlet (ej. hoodie amarillo / Pikachu, lluvia, nieve, noche, etc.)
        if "pikachu" in n_prompt or "amarill" in n_prompt:
            base["protagonista"]["estilo"] = "hoodie_amarillo_pikachu"
            base["paleta"]["protagonista"] = "#e5be2c"
        if "nieve" in n_prompt or "nevando" in n_prompt:
            base["clima"] = "nieve"
        elif "lluvia" in n_prompt or "tormenta" in n_prompt:
            base["clima"] = "lluvia"
        elif "fuego" in n_prompt or "volcan" in n_prompt or "brasas" in n_prompt:
            base["clima"] = "brasas"
        if "primera persona" in n_prompt or "fps" in n_prompt:
            base["camara"] = "first_person"

        # Intentar enriquecer el GDD con el modelo cargado en Matick (si está listo, sin bloquear ni fallar)
        motor_gdd = "Plantilla Matick 3D"
        try:
            bk = backend
            if bk is None and server is not None:
                local = getattr(server, "local", None)
                mod_activo = getattr(local, "_model", None) if local is not None else None
                if mod_activo:
                    bk = llm_3d_bridge.resolver_backend(server, mod_activo, {}, root=RAIZ)
            if bk is not None:
                sys_p = (
                    "Eres director creativo de videojuegos 3D de Matick Studio LM. "
                    "Devuelve SOLO un objeto JSON válido (sin markdown ni texto fuera) en español de México con: "
                    '{"titulo":"...", "subtitulo":"...", "sinopsis":"2 párrafos cortos separados por \\n\\n", '
                    '"protagonista_nombre":"...", "protagonista_frase":"1 frase corta al empezar", '
                    '"enemigo_nombre":"...", "mision_principal":"...", '
                    '"musica_prompt":"short English instrumental soundtrack description", '
                    '"reliquias":[{"nombre":"...","zona":"..."},{"nombre":"...","zona":"..."},{"nombre":"...","zona":"..."}], '
                    '"npcs":[{"nombre":"...","rol":"...","saludo":"1-2 frases en español de México","personalidad":"1 frase","opciones":["...","...","..."]}]}.'
                )
                usr_p = (
                    f"Pedido de Morlet: {prompt[:900]}\n"
                    f"Género elegido: {base['genero_nombre']} ({genero}). "
                    f"Crea un juego original, memorable y coherente con el pedido."
                )
                resp = llm_3d_bridge.pedir_texto(bk, sys_p, usr_p, max_tokens=900, temperature=0.55)
                parsed = _extraer_json_objeto(resp)
                if parsed:
                    if str(parsed.get("titulo") or "").strip():
                        base["titulo"] = str(parsed["titulo"]).strip()[:72]
                    if str(parsed.get("subtitulo") or "").strip():
                        base["subtitulo"] = str(parsed["subtitulo"]).strip()[:140]
                    if str(parsed.get("sinopsis") or "").strip():
                        base["sinopsis"] = str(parsed["sinopsis"]).strip()[:700]
                    if str(parsed.get("protagonista_nombre") or "").strip():
                        base["protagonista"]["nombre"] = str(parsed["protagonista_nombre"]).strip()[:48]
                    if str(parsed.get("protagonista_frase") or "").strip():
                        base["protagonista"]["frase_inicio"] = str(parsed["protagonista_frase"]).strip()[:220]
                    if str(parsed.get("enemigo_nombre") or "").strip():
                        base["enemigo_nombre"] = str(parsed["enemigo_nombre"]).strip()[:48]
                    if str(parsed.get("mision_principal") or "").strip():
                        base["mision_principal"] = str(parsed["mision_principal"]).strip()[:180]
                    if str(parsed.get("musica_prompt") or "").strip():
                        base["musica_prompt"] = str(parsed["musica_prompt"]).strip()[:280]
                    rels = parsed.get("reliquias")
                    if isinstance(rels, list) and len(rels) >= 3:
                        for idx in range(3):
                            r = rels[idx] if isinstance(rels[idx], dict) else {}
                            if str(r.get("nombre") or "").strip():
                                base["reliquias"][idx]["nombre"] = str(r["nombre"]).strip()[:48]
                            if str(r.get("zona") or "").strip():
                                base["reliquias"][idx]["zona"] = str(r["zona"]).strip()[:56]
                    npcs_llm = parsed.get("npcs")
                    if isinstance(npcs_llm, list) and npcs_llm:
                        voces_rot = ["jorge", "dalia", "paloma"]
                        pos_def = [[-4.0, 0.0, 2.8], [4.5, 0.0, 2.4], [0.8, 0.0, -4.6]]
                        nuevos_npcs = []
                        for idx, np_it in enumerate(npcs_llm[:3]):
                            if not isinstance(np_it, dict):
                                continue
                            nom = str(np_it.get("nombre") or "").strip()[:40]
                            sal = str(np_it.get("saludo") or "").strip()[:240]
                            if not nom or not sal:
                                continue
                            ops = [str(o).strip()[:70] for o in (np_it.get("opciones") or []) if str(o).strip()][:3]
                            if not ops:
                                ops = ["¿Qué sabes de este lugar?", "¿Dónde busco las reliquias?", "¿Algún consejo para sobrevivir?"]
                            nuevos_npcs.append({
                                "id": _slug(nom, f"npc-{idx + 1}"),
                                "nombre": nom,
                                "rol": str(np_it.get("rol") or "Habitante").strip()[:42],
                                "voz": voces_rot[idx % len(voces_rot)],
                                "saludo": sal,
                                "personalidad": str(np_it.get("personalidad") or f"{nom}, aliado en español de México.").strip()[:240],
                                "opciones": ops,
                                "pos": pos_def[idx % len(pos_def)],
                            })
                        if nuevos_npcs:
                            base["npcs"] = nuevos_npcs
                    motor_gdd = f"LLM ({bk.get('etiqueta') or bk.get('model') or 'local'})"
        except Exception:
            motor_gdd = "Plantilla Matick 3D (respaldo local)"

        base["prompt_original"] = prompt[:1500]
        return base, motor_gdd

    # ---------- Fase 2: Modelado 3D real en Blender 5.3.0
    def _generar_assets_blender(
        self,
        carpeta_juego: Path,
        gdd: dict[str, Any],
        *,
        solo_assets: set[str] | None = None,
    ) -> dict[str, Any]:
        blender_exe = find_blender()
        if not blender_exe or not WORKER_BLENDER.is_file():
            return {"ok": False, "motivo": "Blender 5.3.0 no encontrado.", "modelos": {}}

        dir_3d = carpeta_juego / "assets" / "3d"
        dir_3d.mkdir(parents=True, exist_ok=True)
        gen_actual = str(gdd.get("genero") or "battle_royale")
        assets_lista = ["protagonista", "enemigo", "monumento", "npc", "arma_reliquia"]
        if gen_actual == "battle_royale":
            assets_lista.extend(["arma_principal", "vehiculo", "caja_botin"])
        if solo_assets is not None:
            assets_lista = [a for a in assets_lista if a in solo_assets]
        manifest = {
            "genero": gen_actual,
            "paleta": gdd.get("paleta") or {},
            "protagonista_estilo": (gdd.get("protagonista") or {}).get("estilo") or "",
            "assets": assets_lista,
        }
        mf_path = dir_3d / "manifest_blender.json"
        _escribir_json(mf_path, manifest)

        entorno = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
        try:
            proc = subprocess.run(
                [
                    str(blender_exe),
                    "--background",
                    "--factory-startup",
                    "--python",
                    str(WORKER_BLENDER),
                    "--",
                    str(mf_path),
                    str(dir_3d),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=entorno,
                timeout=120,
                creationflags=_NO_VENTANA,
            )
        except Exception as exc:
            return {"ok": False, "motivo": str(exc)[:240], "modelos": {}}

        parsed: dict[str, Any] = {}
        for linea in reversed((proc.stdout or "").splitlines()):
            s = linea.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    parsed = json.loads(s)
                    break
                except ValueError:
                    pass

        modelos: dict[str, dict[str, Any]] = {}
        slug = carpeta_juego.name
        for item in parsed.get("assets") or []:
            aid = str(item.get("id") or "")
            arch = str(item.get("archivo") or "")
            if aid and arch and (dir_3d / arch).is_file():
                modelos[aid] = {
                    "id": aid,
                    "archivo": arch,
                    "motor": "blender_5.3",
                    "url": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/3d/{arch}",
                    "bytes": int(item.get("bytes") or (dir_3d / arch).stat().st_size),
                    "vertices": int(item.get("vertices") or 0),
                    "triangulos": int(item.get("triangulos") or 0),
                    "dimensiones_m": item.get("dimensiones_m") or [1, 1, 1],
                }
        return {
            "ok": bool(modelos),
            "blender_version": str(parsed.get("blender_version") or "Blender 5.3"),
            "tiempo_s": float(parsed.get("tiempo_s") or 0.0),
            "modelos": modelos,
            "motivo": "" if modelos else (proc.stderr or proc.stdout or "Sin salida de Blender")[-260:],
        }

    def _generar_assets_freecad(
        self,
        carpeta_juego: Path,
        gdd: dict[str, Any],
        *,
        solo_assets: set[str] | None = None,
    ) -> dict[str, Any]:
        fc_exe = find_freecad_cmd()
        if not fc_exe or not WORKER_FREECAD.is_file():
            return {"ok": False, "motivo": "FreeCAD 1.1.4 no encontrado.", "modelos": {}, "archivos_cad": 0}

        dir_3d = carpeta_juego / "assets" / "3d"
        dir_3d.mkdir(parents=True, exist_ok=True)
        mf_path = dir_3d / "manifest_freecad.fcmanifest"
        spec = {
            "genero": str(gdd.get("genero") or "battle_royale"),
            "paleta": gdd.get("paleta") or {},
            "protagonista_estilo": (gdd.get("protagonista") or {}).get("estilo") or "",
        }
        _escribir_json(mf_path, spec)

        entorno = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
        entorno["MATICK_FC_GDD"] = str(mf_path)
        entorno["MATICK_FC_OUT"] = str(dir_3d)
        entorno["MATICK_FC_ASSETS"] = ",".join(sorted(solo_assets)) if solo_assets else ""

        t_ini = time.perf_counter()
        try:
            proc = subprocess.run(
                [str(fc_exe), str(WORKER_FREECAD)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=entorno,
                timeout=140,
                creationflags=_NO_VENTANA,
            )
        except Exception as exc:
            return {"ok": False, "motivo": str(exc)[:240], "modelos": {}, "archivos_cad": 0}

        parsed: dict[str, Any] = {}
        for linea in reversed((proc.stdout or "").splitlines()):
            s = linea.strip()
            if s.startswith("FREECAD_RESULTADO_JSON="):
                try:
                    parsed = json.loads(s[len("FREECAD_RESULTADO_JSON="):])
                    break
                except ValueError:
                    pass

        modelos: dict[str, dict[str, Any]] = {}
        archivos_cad = 0
        slug = carpeta_juego.name
        for aid, item in (parsed.get("modelos") or {}).items():
            glb_f = dir_3d / f"{aid}.glb"
            if not glb_f.is_file():
                continue
            fcstd_f = dir_3d / f"{aid}.FCStd"
            step_f = dir_3d / f"{aid}.step"
            if fcstd_f.is_file():
                archivos_cad += 1
            if step_f.is_file():
                archivos_cad += 1
            modelos[aid] = {
                "id": aid,
                "archivo": glb_f.name,
                "motor": "freecad_1.1.4",
                "url": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/3d/{glb_f.name}",
                "fcstd": fcstd_f.name if fcstd_f.is_file() else "",
                "step": step_f.name if step_f.is_file() else "",
                "url_fcstd": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/3d/{fcstd_f.name}" if fcstd_f.is_file() else "",
                "url_step": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/3d/{step_f.name}" if step_f.is_file() else "",
                "bytes": int(glb_f.stat().st_size),
                "vertices": int(item.get("vertices") or 0),
                "triangulos": int(item.get("triangulos") or 0),
            }
        return {
            "ok": bool(modelos),
            "freecad_version": "1.1.4",
            "tiempo_s": round(time.perf_counter() - t_ini, 2),
            "modelos": modelos,
            "archivos_cad": archivos_cad,
            "motivo": "" if modelos else str(parsed.get("error") or proc.stderr or proc.stdout or "Sin salida de FreeCAD")[-260:],
        }

    def _generar_assets_3d(
        self,
        carpeta_juego: Path,
        gdd: dict[str, Any],
        *,
        motor_3d: str = "blender",
    ) -> dict[str, Any]:
        m3 = (motor_3d or "blender").strip().lower()
        if m3 == "ninguno":
            return {"ok": False, "motor_3d": "ninguno", "modelos": {}, "archivos_cad": 0, "motivo": "Desactivado"}
        if m3 == "freecad":
            res = self._generar_assets_freecad(carpeta_juego, gdd)
            res["motor_3d"] = "freecad"
            return res
        if m3 == "mixto":
            assets_fc = {"monumento", "arma_principal", "vehiculo", "caja_botin", "arma_reliquia"}
            assets_bl = {"protagonista", "enemigo", "npc"}
            res_fc = self._generar_assets_freecad(carpeta_juego, gdd, solo_assets=assets_fc)
            res_bl = self._generar_assets_blender(carpeta_juego, gdd, solo_assets=assets_bl)
            comb: dict[str, dict[str, Any]] = {}
            comb.update(res_fc.get("modelos") or {})
            comb.update(res_bl.get("modelos") or {})
            return {
                "ok": bool(comb),
                "motor_3d": "mixto",
                "blender_version": res_bl.get("blender_version") or "5.3",
                "freecad_version": res_fc.get("freecad_version") or "1.1.4",
                "tiempo_s": round(float(res_fc.get("tiempo_s") or 0) + float(res_bl.get("tiempo_s") or 0), 2),
                "modelos": comb,
                "archivos_cad": int(res_fc.get("archivos_cad") or 0),
                "motivo": "" if comb else (res_fc.get("motivo") or res_bl.get("motivo") or ""),
            }
        res = self._generar_assets_blender(carpeta_juego, gdd)
        res["motor_3d"] = "blender"
        res["archivos_cad"] = 0
        return res

    # ---------- Fase 3: Banda sonora (Música Studio ACE-Step 1.5 + ambiente garantizado)
    def _generar_musica_juego(
        self,
        server: Any,
        carpeta_juego: Path,
        gdd: dict[str, Any],
        *,
        usar_musica_ia: bool = True,
        duracion_s: float = 35.0,
        on_progreso: Callable[[str, int], None] | None = None,
    ) -> dict[str, Any]:
        dir_aud = carpeta_juego / "assets" / "audio"
        dir_aud.mkdir(parents=True, exist_ok=True)
        slug = carpeta_juego.name

        # Siempre generamos la pista ambiental estéreo local (rápida, 0 VRAM, garantía de audio)
        amb_wav = _generar_ambiente_wav(dir_aud / "bgm_ambiente.wav", str(gdd.get("genero") or "survival_horror"), duracion_s=24.0)
        amb_final = _convertir_audio_mp3(amb_wav, dir_aud / "bgm_ambiente.mp3")
        if amb_final != amb_wav:
            amb_wav.unlink(missing_ok=True)

        info_musica: dict[str, Any] = {
            "principal": {
                "archivo": amb_final.name,
                "url": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/audio/{amb_final.name}",
                "motor": "Sintetizador Atmosférico Matick",
                "bytes": amb_final.stat().st_size if amb_final.is_file() else 0,
            },
            "ambiente": {
                "archivo": amb_final.name,
                "url": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/audio/{amb_final.name}",
            },
            "acestep_usado": False,
        }

        ms_est = musica_studio.STUDIO.estado()
        if usar_musica_ia and ms_est.get("acestep_listo") and ms_est.get("runtime_listo"):
            try:
                if on_progreso:
                    on_progreso("Componiendo banda sonora original en RTX 5060 (ACE-Step 1.5)…", 52)
                payload_m = {
                    "mensaje": str(gdd.get("musica_prompt") or "Dark atmospheric video game soundtrack, instrumental"),
                    "instrumental": True,
                    "duration": max(20.0, min(90.0, float(duracion_s))),
                    "bpm": int(gdd.get("musica_bpm") or 80),
                    "idioma": "es",
                    "variaciones": 1,
                }
                job_m = musica_studio.STUDIO.lanzar_chat(server, payload_m, esperar=True)
                try:
                    musica_studio.STUDIO.liberar_vram()
                except Exception:
                    pass
                cancs = (job_m.get("resultado") or {}).get("canciones") or []
                if job_m.get("estado") == "listo" and cancs:
                    c0 = cancs[0]
                    src_mp3 = Path(str(c0.get("ruta_mp3") or c0.get("ruta_wav") or ""))
                    if src_mp3.is_file():
                        dst_bgm = dir_aud / f"bgm_principal{src_mp3.suffix.lower()}"
                        shutil.copy2(src_mp3, dst_bgm)
                        info_musica["principal"] = {
                            "archivo": dst_bgm.name,
                            "url": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/audio/{dst_bgm.name}",
                            "motor": "Matick Música Studio · ACE-Step 1.5 (RTX 5060)",
                            "titulo": str(c0.get("titulo") or gdd.get("titulo") or "Banda Sonora"),
                            "duracion_s": float(c0.get("duracion_s") or duracion_s),
                            "bytes": dst_bgm.stat().st_size,
                        }
                        info_musica["acestep_usado"] = True
            except Exception as exc:
                info_musica["aviso_acestep"] = str(exc)[:220]

        return info_musica

    # ---------- Fase 4: Voces de personajes y narración (VozNeural Edge/Piper)
    def _sintetizar_linea(self, voz_engine: Any, texto: str, voz_id: str, destino_base: Path) -> dict[str, Any] | None:
        if voz_engine is None or not str(texto or "").strip():
            return None
        try:
            audio_bytes, mime, usada = voz_engine.sintetizar(str(texto).strip()[:500], voz=voz_id)
            ext = ".mp3" if "mpeg" in mime else ".wav"
            destino = destino_base.with_suffix(ext)
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(audio_bytes)
            return {
                "archivo": destino.name,
                "mime": mime,
                "voz": usada,
                "bytes": len(audio_bytes),
            }
        except Exception:
            return None

    def _generar_voces_juego(self, server: Any, carpeta_juego: Path, gdd: dict[str, Any], *, usar_voces: bool = True) -> dict[str, Any]:
        voces_out: dict[str, dict[str, Any]] = {}
        if not usar_voces:
            return voces_out
        voz_engine = getattr(server, "voz", None)
        if voz_engine is None:
            try:
                from .voz_neural import VozNeural
                voz_engine = VozNeural(RAIZ / "datos")
            except Exception:
                return voces_out

        dir_voc = carpeta_juego / "assets" / "voces"
        dir_voc.mkdir(parents=True, exist_ok=True)
        slug = carpeta_juego.name

        # 1. Narración de pantalla de carga / intro (estilo RE2 / Skyrim)
        sinopsis = str(gdd.get("sinopsis") or "").replace("\n\n", " ").strip()
        if sinopsis:
            r = self._sintetizar_linea(voz_engine, sinopsis[:380], "jorge", dir_voc / "intro_narracion")
            if r:
                r["url"] = f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/voces/{r['archivo']}"
                r["texto"] = sinopsis[:380]
                voces_out["intro_narracion"] = r

        # 2. Frase inicial del protagonista
        prota = gdd.get("protagonista") or {}
        if prota.get("frase_inicio"):
            r = self._sintetizar_linea(
                voz_engine,
                str(prota["frase_inicio"]),
                str(prota.get("voz") or "dalia"),
                dir_voc / "protagonista_inicio",
            )
            if r:
                r["url"] = f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/voces/{r['archivo']}"
                r["texto"] = str(prota["frase_inicio"])
                voces_out["protagonista_inicio"] = r

        # 3. Saludo hablado de cada NPC
        for npc in gdd.get("npcs") or []:
            nid = str(npc.get("id") or "npc")
            sal = str(npc.get("saludo") or "").strip()
            if not sal:
                continue
            r = self._sintetizar_linea(voz_engine, sal, str(npc.get("voz") or "jorge"), dir_voc / f"npc_{nid}_saludo")
            if r:
                r["url"] = f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/voces/{r['archivo']}"
                r["texto"] = sal
                voces_out[f"npc_{nid}_saludo"] = r
                npc["url_saludo"] = r["url"]

        return voces_out

    # ---------- Pipeline completo de creación
    def crear_juego(
        self,
        server: Any,
        payload: dict[str, Any],
        *,
        esperar: bool = False,
        on_progreso: Callable[[str, int], None] | None = None,
        backend: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        prompt = str(payload.get("prompt") or payload.get("descripcion") or payload.get("mensaje") or "").strip()
        if not prompt:
            prompt = "Crea un videojuego 3D de survival horror cinematográfico con linterna, música y voces."
        genero_req = str(payload.get("genero") or "").strip().lower()
        modo = str(payload.get("modo") or "completo").strip().lower()
        motor_req = str(payload.get("motor_3d") or "").strip().lower()
        usar_blender = bool(payload.get("usar_blender", True))
        if motor_req in {"blender", "freecad", "mixto", "ninguno"}:
            motor_3d = motor_req
        elif not usar_blender:
            motor_3d = "ninguno"
        else:
            motor_3d = extraer_motor_3d(prompt)
        usar_musica_ia = bool(payload.get("usar_musica_ia", modo != "rapido"))
        usar_voces = bool(payload.get("usar_voces", True))
        duracion_musica = float(payload.get("duracion_musica") or 35.0)

        job = self._crear_job(prompt)

        def _avisar(fase: str, pct: int) -> None:
            self._act_job(job["id"], fase=fase, porcentaje=pct, log_msg=fase)
            if on_progreso:
                try:
                    on_progreso(fase, pct)
                except Exception:
                    pass

        def _ejecutar() -> None:
            t0 = time.time()
            try:
                _avisar("Fase 1/5 · Diseñando historia, mundo 3D, misiones y NPCs IA…", 12)
                gdd, motor_gdd = self._disenar_gdd(server, prompt, genero_forzado=genero_req, backend=backend)

                slug = f"{_slug(gdd.get('titulo') or 'juego-3d')}-{time.strftime('%Y%m%d-%H%M%S')}"
                carpeta = CARPETA_JUEGOS / slug
                carpeta.mkdir(parents=True, exist_ok=True)

                # Portada SVG inmediata
                _generar_portada_svg(carpeta / "assets" / "portada.svg", gdd)

                # Fase 2: Blender 5.3 / FreeCAD 1.1.4 / Mixto
                info_3d: dict[str, Any] = {"ok": False, "motor_3d": motor_3d, "modelos": {}, "archivos_cad": 0, "motivo": "Desactivado por usuario"}
                if motor_3d != "ninguno":
                    if motor_3d == "freecad":
                        _avisar("Fase 2/5 · Modelando piezas CAD BRep (.FCStd, .STEP y .glb) en FreeCAD 1.1.4…", 28)
                    elif motor_3d == "mixto":
                        _avisar("Fase 2/5 · Modelando escenario/armas en FreeCAD 1.1.4 y personajes en Blender 5.3…", 28)
                    else:
                        _avisar("Fase 2/5 · Modelando personaje, enemigos, monumento, NPCs y reliquias 3D en Blender 5.3…", 28)
                    info_3d = self._generar_assets_3d(carpeta, gdd, motor_3d=motor_3d)
                    if info_3d.get("ok"):
                        n_mods = len(info_3d["modelos"])
                        n_cad = int(info_3d.get("archivos_cad") or 0)
                        etq_m = "FreeCAD 1.1.4" if motor_3d == "freecad" else ("FreeCAD + Blender" if motor_3d == "mixto" else "Blender 5.3")
                        extra = f" + {n_cad} archivos .FCStd/.STEP" if n_cad else ""
                        _avisar(f"{etq_m} exportó {n_mods} modelos .glb PBR{extra} ({info_3d.get('tiempo_s', 0)} s).", 44)
                    else:
                        _avisar("El motor 3D no devolvió GLB; el juego usará mallas PBR integradas.", 44)

                # Fase 3: Banda sonora
                _avisar("Fase 3/5 · Componiendo banda sonora y ambiente sonoro…", 50)
                info_musica = self._generar_musica_juego(
                    server,
                    carpeta,
                    gdd,
                    usar_musica_ia=usar_musica_ia,
                    duracion_s=duracion_musica,
                    on_progreso=_avisar,
                )
                _avisar(f"Banda sonora lista ({info_musica['principal'].get('motor')}).", 72)

                # Fase 4: Voces
                _avisar("Fase 4/5 · Grabando voces de narración, protagonista y NPCs en español…", 78)
                voces = self._generar_voces_juego(server, carpeta, gdd, usar_voces=usar_voces)
                _avisar(f"Voces sintetizadas: {len(voces)} pistas habladas.", 90)

                # Fase 5: Ensamblado final del paquete jugable
                _avisar("Fase 5/5 · Ensamblando mundo 3D jugable, controles Xbox/PC y NPCs IA…", 95)
                gdd["id"] = slug
                gdd["creado_ts"] = time.time()
                gdd["url_jugar"] = f"/app/juegos-studio/jugar?id={slug}"
                gdd["url_portada"] = f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/portada.svg"
                gdd["assets"] = {
                    "modelos_3d": info_3d.get("modelos") or {},
                    "musica": info_musica,
                    "voces": voces,
                    "portada": f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/portada.svg",
                }
                gdd["pipeline"] = {
                    "motor_gdd": motor_gdd,
                    "motor_3d": motor_3d,
                    "blender_ok": bool(info_3d.get("ok")),
                    "blender_version": info_3d.get("blender_version") or "",
                    "freecad_version": info_3d.get("freecad_version") or ("1.1.4" if motor_3d in {"freecad", "mixto"} else ""),
                    "archivos_cad_total": int(info_3d.get("archivos_cad") or 0),
                    "modelos_3d_total": len(info_3d.get("modelos") or {}),
                    "musica_motor": info_musica["principal"].get("motor") or "",
                    "acestep_usado": bool(info_musica.get("acestep_usado")),
                    "voces_total": len(voces),
                    "npcs_ia_total": len(gdd.get("npcs") or []),
                    "tiempo_total_s": round(time.time() - t0, 2),
                }
                _escribir_json(carpeta / "juego.json", gdd)

                # Lanzador rápido en la carpeta del juego
                (carpeta / "Jugar.cmd").write_text(
                    f'@echo off\r\nstart "" "http://127.0.0.1:8787/app/juegos-studio/jugar?id={slug}"\r\n',
                    encoding="utf-8",
                )
                (carpeta / "README.txt").write_text(
                    f"{gdd['titulo']}\n"
                    f"Creado con Matick Studio LM · Creador de Videojuegos 3D\n"
                    f"Jugar en Matick: http://127.0.0.1:8787/app/juegos-studio/jugar?id={slug}\n"
                    f"Modelos 3D (.glb): {len(info_3d.get('modelos') or {})}\n"
                    f"Música: {info_musica['principal'].get('motor')}\n"
                    f"Voces: {len(voces)}\n",
                    encoding="utf-8",
                )

                self._act_job(
                    job["id"],
                    estado="listo",
                    fase="¡Videojuego 3D listo para jugar!",
                    porcentaje=100,
                    fin_ts=time.time(),
                    resultado={"juego": gdd, "ruta": str(carpeta), "url_jugar": gdd["url_jugar"]},
                )
            except Exception as exc:
                self._act_job(
                    job["id"],
                    estado="error",
                    fase="Error al construir el juego",
                    error=str(exc)[:500],
                    fin_ts=time.time(),
                )

        hilo = threading.Thread(target=_ejecutar, daemon=True, name=f"juego-studio-{job['id']}")
        hilo.start()
        if esperar:
            hilo.join(timeout=420.0)
            return self.obtener_job(job["id"])
        return {"ok": True, "job": job}

    # ---------- Consulta multi-motor real de Matick Studio LM para NPCs
    def _consultar_ia_npc(
        self,
        server: Any,
        sys_prompt: str,
        msgs: list[dict[str, str]],
        *,
        temperatura: float = 0.88,
    ) -> tuple[str, str, list[str]]:
        """Consulta el cerebro IA activo de Matick Studio LM con cascada real y sin bloqueo de tokens de razonamiento.
        Devuelve (respuesta_limpia, etiqueta_motor, motores_intentados)."""
        intentados: list[str] = []

        # 1) Motor Local cargado en Matick Studio LM (server.local._model)
        local = getattr(server, "local", None)
        mod_activo = getattr(local, "_model", None) if local is not None else None
        if local is not None and mod_activo:
            intentados.append(f"local:{mod_activo}")
            for extra_params in (
                {
                    "temperature": temperatura,
                    "top_p": 0.94,
                    "repeat_penalty": 1.18,
                    "max_output_tokens": 260,
                    "reasoning": "off",
                    "chat_template_kwargs": '{"enable_thinking": false}',
                },
                {
                    "temperature": temperatura,
                    "top_p": 0.94,
                    "repeat_penalty": 1.18,
                    "max_output_tokens": 680,
                    "reasoning": "low",
                    "chat_template_kwargs": '{"enable_thinking": true}',
                },
            ):
                try:
                    res_llm = local.chat(
                        mod_activo,
                        msgs,
                        extra_params,
                        system_prompt=sys_prompt,
                        system_context="",
                    )
                    cand = _limpiar_linea_npc((res_llm or {}).get("content") or "")
                    if cand:
                        return cand[:440], f"Matick IA · Local ({mod_activo})", intentados
                except Exception:
                    continue

        # 2) Servidor llama.cpp local externo / motor-local.json o puerto vivo en localhost
        try:
            from urllib.request import Request, urlopen

            bases_cand: list[tuple[str, str, str]] = []
            ml_file = RAIZ / "datos" / "temporales" / "motor-local.json"
            if ml_file.is_file():
                ml = _leer_json(ml_file)
                b = str(ml.get("base") or "").rstrip("/")
                if b:
                    bases_cand.append((b, str(ml.get("key") or ""), str(ml.get("modelo") or "matick-local")))
            if local is not None and getattr(local, "base_url", ""):
                bu = str(local.base_url).rstrip("/")
                if not any(x[0] == bu for x in bases_cand):
                    bases_cand.append((bu, str(getattr(local, "api_key", "") or ""), str(mod_activo or "local")))

            for base_u, key_u, mod_u in bases_cand:
                if not base_u.startswith(("http://127.0.0.1", "http://localhost")):
                    continue
                try:
                    req_m = Request(f"{base_u}/models", headers={"Authorization": f"Bearer {key_u}"} if key_u else {})
                    with urlopen(req_m, timeout=1.2) as rm:
                        dm = json.loads(rm.read().decode("utf-8"))
                    m_ids = [str(m.get("id")) for m in (dm.get("data") or []) if m.get("id")]
                    if m_ids:
                        mod_real = mod_u if mod_u in m_ids else m_ids[0]
                        intentados.append(f"http_local:{mod_real}")
                        payload_c = {
                            "model": mod_real,
                            "messages": [{"role": "system", "content": sys_prompt}, *msgs],
                            "temperature": temperatura,
                            "top_p": 0.94,
                            "repeat_penalty": 1.18,
                            "max_tokens": 260,
                            "chat_template_kwargs": {"enable_thinking": False},
                        }
                        hdrs = {"Content-Type": "application/json"}
                        if key_u:
                            hdrs["Authorization"] = f"Bearer {key_u}"
                        req_c = Request(
                            f"{base_u}/chat/completions",
                            data=json.dumps(payload_c, ensure_ascii=False).encode("utf-8"),
                            headers=hdrs,
                            method="POST",
                        )
                        with urlopen(req_c, timeout=35) as rc:
                            dc = json.loads(rc.read().decode("utf-8"))
                        txt_http = ((dc.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                        cand = _limpiar_linea_npc(txt_http)
                        if cand:
                            return cand[:440], f"Matick IA · Local ({mod_real})", intentados
                except Exception:
                    pass
        except Exception:
            pass

        # 3) OpenJarvis vivo en PC
        try:
            from . import openjarvis_puente

            oj_est = openjarvis_puente.estado(RAIZ)
            if oj_est.get("api") or oj_est.get("motor"):
                intentados.append("openjarvis")
                oj_msgs = [{"role": "system", "content": sys_prompt}, *msgs]
                oj_res = openjarvis_puente.chat(oj_msgs)
                cand = _limpiar_linea_npc((oj_res or {}).get("texto") or "")
                if cand:
                    return cand[:440], f"Matick IA · OpenJarvis ({oj_res.get('modelo') or 'local'})", intentados
        except Exception:
            pass

        # 4) FreeLLMAPI configurado en server
        freellmapi = getattr(server, "freellmapi", None)
        if freellmapi is not None:
            try:
                fcfg = freellmapi.settings()
                if fcfg.get("configured"):
                    intentados.append("freellmapi")
                    rf = freellmapi.respond(
                        msgs,
                        {"temperature": temperatura, "max_output_tokens": 260},
                        system_prompt=sys_prompt,
                    )
                    cand = _limpiar_linea_npc((rf or {}).get("content") or "")
                    if cand:
                        return cand[:440], f"Matick IA · FreeLLMAPI ({fcfg.get('model') or 'chat'})", intentados
            except Exception:
                pass

        # 5) Proveedor OpenAI externo conectado en server
        prov = getattr(server, "provider", None)
        if prov is not None and getattr(prov, "configured", False):
            try:
                intentados.append("provider")
                rp = prov.respond(
                    msgs,
                    {"temperature": temperatura, "max_output_tokens": 260},
                    system_prompt=sys_prompt,
                )
                cand = _limpiar_linea_npc((rp or {}).get("content") or "")
                if cand:
                    return cand[:440], f"Matick IA · API ({getattr(prov, 'model', '') or 'externa'})", intentados
            except Exception:
                pass

        # 6) Gemini Studio API (si tiene clave DPAPI/entorno configurada en Matick)
        try:
            from . import gemini_studio

            if gemini_studio.estado(RAIZ).get("configurada"):
                clave_gm, _ = gemini_studio.leer_clave(RAIZ)
                if clave_gm:
                    conv_txt = "\n".join(
                        f"{'Jugador' if m['role'] == 'user' else 'Tú'}: {m['content']}"
                        for m in msgs
                    )
                    for g_mod in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"):
                        intentados.append(f"gemini:{g_mod}")
                        try:
                            rg = gemini_studio._chat_clasico(clave_gm, g_mod, conv_txt, sys_prompt, None, timeout=18)
                            cand = _limpiar_linea_npc((rg or {}).get("texto") or "")
                            if cand:
                                return cand[:440], f"Matick IA · Gemini ({g_mod})", intentados
                        except Exception:
                            continue
        except Exception:
            pass

        # 7) Hermes Agent solo en perfil propio (evita recursión al server 8787)
        try:
            from . import hermes_puente

            if hermes_puente.instalado(RAIZ):
                hcfg = hermes_puente.leer_config(RAIZ)
                if hcfg.get("proveedor") == "perfil":
                    intentados.append("hermes")
                    prompt_h = sys_prompt + "\n\nJugador: " + msgs[-1]["content"]
                    rh = hermes_puente.ejecutar_turno(RAIZ, prompt_h, server, conversacion_id="npc-juego")
                    cand = _limpiar_linea_npc((rh or {}).get("content") or "")
                    if cand:
                        return cand[:440], "Matick IA · Hermes", intentados
        except Exception:
            pass

        # 8) Proveedores Nube (@fable / @astra / @grok / @deepseek) si hay clave configurada
        try:
            from . import nube

            for alias, cfg_n in (nube.disponibles(RAIZ) or {}).items():
                if not isinstance(cfg_n, dict) or not cfg_n.get("listo") or alias == "gemini":
                    continue
                intentados.append(f"nube:{alias}")
                try:
                    rn = nube.responder(RAIZ, alias, [{"role": "system", "content": sys_prompt}, *msgs], msgs[-1]["content"])
                    cand = _limpiar_linea_npc((rn or {}).get("content") or "")
                    if cand:
                        return cand[:440], f"Matick IA · Nube ({alias})", intentados
                except Exception:
                    continue
        except Exception:
            pass

        return "", "Sin IA activa (guion dinámico)", intentados

    # ---------- Diálogo en vivo con NPCs IA (estilo Skyrim + Mantella)
    def hablar_con_npc(self, server: Any, payload: dict[str, Any]) -> dict[str, Any]:
        slug = str(payload.get("juego_id") or payload.get("id") or "").strip()
        npc_id = str(payload.get("npc_id") or "").strip()
        mensaje = str(payload.get("mensaje") or "").strip()[:500]
        es_saludo = bool(payload.get("es_saludo", False))
        con_voz = bool(payload.get("con_voz", True))
        historial = payload.get("historial") if isinstance(payload.get("historial"), list) else []
        reliquias_halladas = int(payload.get("reliquias_halladas") or 0)
        reliquias_total = int(payload.get("reliquias_total") or 3)
        est_juego = payload.get("estado_juego") if isinstance(payload.get("estado_juego"), dict) else {}

        gdd = self.obtener_juego(slug)
        npc = next((n for n in (gdd.get("npcs") or []) if str(n.get("id")) == npc_id), None)
        if npc is None:
            raise FileNotFoundError(f"NPC «{npc_id}» no encontrado en el juego.")
        if not mensaje:
            mensaje = (
                "Acabo de acercarme a ti en medio de la partida. Dame un comentario o saludo totalmente nuevo según lo que está pasando."
                if es_saludo
                else "Hola, ¿cómo ves la situación por aquí?"
            )

        frases_previas: list[str] = []
        if npc.get("saludo"):
            frases_previas.append(str(npc["saludo"]).strip())
        for h in historial:
            if isinstance(h, dict) and h.get("role") == "assistant" and str(h.get("content") or "").strip():
                frases_previas.append(str(h["content"]).strip())
        norm_previas = {_norm(f) for f in frases_previas if f}

        detalles_vivos: list[str] = [f"reliquias/objetivos: {reliquias_halladas}/{reliquias_total}"]
        if est_juego:
            if "hp" in est_juego:
                detalles_vivos.append(f"salud del jugador: {est_juego.get('hp')}%")
            if est_juego.get("arma"):
                detalles_vivos.append(f"arma equipada: {est_juego.get('arma')}")
            if est_juego.get("kills") is not None and str(gdd.get("genero") or "") == "battle_royale":
                detalles_vivos.append(f"eliminaciones: {est_juego.get('kills')}, vivos en isla: {est_juego.get('vivos', '?')}")
            if est_juego.get("zona_txt"):
                detalles_vivos.append(f"zona azul: {est_juego.get('zona_txt')}")
            if est_juego.get("montado"):
                detalles_vivos.append("va montado en el Caballo Espectral")
            if est_juego.get("clima"):
                detalles_vivos.append(f"clima actual: {est_juego.get('clima')}")

        bloque_evitar = ""
        if frases_previas:
            muestra_evitar = " | ".join(f'"{f[:120]}"' for f in frases_previas[-5:])
            bloque_evitar = f"\nFRASES YA DICHAS ANTES (PROHIBIDO repetirlas o copiar su estructura): {muestra_evitar}."

        reliquias_txt = ", ".join(
            f"{r.get('nombre')} ({r.get('zona')})" for r in (gdd.get("reliquias") or [])[:4] if isinstance(r, dict)
        )
        sys_prompt = (
            f"Eres {npc['nombre']}, {npc.get('rol', 'personaje')} dentro del videojuego 3D «{gdd.get('titulo')}» ({gdd.get('genero_nombre', '')}). "
            f"Personalidad: {npc.get('personalidad', 'aliado inmersivo en español de México')}. "
            f"Misión principal: {gdd.get('mision_principal', '')}. Puntos clave del mapa: {reliquias_txt}. "
            f"Estado EN VIVO del jugador: {'; '.join(detalles_vivos)}."
            f"{bloque_evitar}\n"
            "REGLAS ESTRICTAS DE ACTUACIÓN:\n"
            "1) Habla COMO el personaje vivo en español de México natural (sin sonar a robot ni asistente de IA).\n"
            "2) Inventa una respuesta 100% NUEVA, fresca y específica al momento actual de la partida.\n"
            "3) Máximo 1 a 3 frases cortas y habladas; sin asteriscos, sin comillas y sin escribir tu nombre al inicio."
        )
        msgs: list[dict[str, str]] = []
        for h in historial[-6:]:
            if isinstance(h, dict) and h.get("role") in ("user", "assistant") and str(h.get("content") or "").strip():
                msgs.append({"role": str(h["role"]), "content": str(h["content"])[:280]})
        if msgs and msgs[-1]["role"] == "user":
            msgs.append({"role": "assistant", "content": frases_previas[-1] if frases_previas else "Aquí sigo alerta."})
        msgs.append({"role": "user", "content": mensaje})

        respuesta, motor_usado, intentados = self._consultar_ia_npc(server, sys_prompt, msgs, temperatura=0.88)
        ia_real = bool(respuesta)

        # Garantizar anti-repetición si la IA recicló su línea anterior
        if respuesta and _norm(respuesta) in norm_previas:
            msgs_retry = [*msgs[:-1], {
                "role": "user",
                "content": f"{mensaje} (IMPORTANTE: di algo completamente distinto a lo anterior, menciona otro ángulo del combate o del terreno.)",
            }]
            cand2, motor2, _ = self._consultar_ia_npc(server, sys_prompt, msgs_retry, temperatura=0.98)
            if cand2 and _norm(cand2) not in norm_previas:
                respuesta = cand2
                motor_usado = motor2

        if not respuesta:
            nm = _norm(mensaje)
            reliquias = gdd.get("reliquias") or []
            p_nom = gdd.get("protagonista", {}).get("nombre", "compa")
            hp_act = est_juego.get("hp")
            if es_saludo and hp_act is not None and int(hp_act) < 45:
                respuesta = f"¡Aguas, {p_nom}, traes la vida en {hp_act}%! Cúbrete y cúrate antes de que nos alcancen."
            elif any(k in nm for k in ("donde", "reliquia", "medallon", "runa", "nucleo", "mision", "buscar", "botin")):
                pistas = ", ".join(f"{r.get('nombre')} ({r.get('zona')})" for r in reliquias[:3])
                respuesta = f"Escucha bien: lo que buscas está repartido por la zona — {pistas}. Llevas {reliquias_halladas} de {reliquias_total}, ¡dale con todo!"
            elif any(k in nm for k in ("enemig", "monstru", "draugr", "zombi", "acechador", "centinela", "pelear", "vencer", "zona")):
                respuesta = f"Los {gdd.get('enemigo_nombre', 'hostiles')} no perdonan si te ven en campo abierto. Aprovecha cobertura o mueve rápido el flanco."
            elif any(k in nm for k in ("gracias", "adios", "nos vemos", "cuida")):
                respuesta = f"Cuídate la espalda, {p_nom}. Aquí sigo cubriendo el sector si ocupas otro dato."
            else:
                respuesta = (
                    f"Aquí {npc['nombre']}: mantén los ojos abiertos en {reliquias[0].get('zona', 'este sector') if reliquias else 'la zona'} "
                    f"(carga un modelo local o activa Gemini Studio para respuestas 100% improvisadas por IA)."
                )

        audio_b64 = ""
        audio_mime = ""
        voz_usada = str(npc.get("voz") or "jorge")
        if con_voz:
            voz_engine = getattr(server, "voz", None)
            if voz_engine is not None:
                try:
                    ab, am, vu = voz_engine.sintetizar(respuesta, voz=voz_usada)
                    audio_b64 = base64.b64encode(ab).decode("ascii")
                    audio_mime = am
                    voz_usada = vu
                except Exception:
                    pass

        return {
            "ok": True,
            "npc": npc["nombre"],
            "respuesta": respuesta,
            "motor": motor_usado,
            "ia_real": ia_real,
            "intentados": intentados,
            "voz_usada": voz_usada,
            "audio_b64": audio_b64,
            "audio_mime": audio_mime,
        }

    # ---------- Modificar / mejorar un juego ya creado
    def mejorar_juego(self, server: Any, payload: dict[str, Any]) -> dict[str, Any]:
        slug = str(payload.get("juego_id") or payload.get("id") or "").strip()
        gdd = self.obtener_juego(slug)
        carpeta = CARPETA_JUEGOS / slug
        cambios: list[str] = []

        clima = str(payload.get("clima") or "").strip().lower()
        if clima in ("lluvia", "nieve", "niebla", "brasas", "despejado"):
            gdd["clima"] = clima
            cambios.append(f"clima → {clima}")

        nuevo_npc = payload.get("nuevo_npc")
        if isinstance(nuevo_npc, dict) and str(nuevo_npc.get("nombre") or "").strip():
            nom = str(nuevo_npc["nombre"]).strip()[:40]
            nid = _slug(nom, f"npc-{len(gdd.get('npcs') or []) + 1}")
            npc_obj = {
                "id": nid,
                "nombre": nom,
                "rol": str(nuevo_npc.get("rol") or "Aliado").strip()[:40],
                "voz": str(nuevo_npc.get("voz") or "dalia"),
                "saludo": str(nuevo_npc.get("saludo") or f"¡Hola! Soy {nom}, cuenta conmigo en esta aventura.").strip()[:240],
                "personalidad": str(nuevo_npc.get("personalidad") or f"{nom}, aliado en español de México.").strip()[:240],
                "opciones": ["¿Qué sabes de esta zona?", "¿Algún consejo?", "Gracias por el apoyo."],
                "pos": [float(nuevo_npc.get("x") or 2.8), 0.0, float(nuevo_npc.get("z") or 4.2)],
            }
            voz_engine = getattr(server, "voz", None)
            r_v = self._sintetizar_linea(voz_engine, npc_obj["saludo"], npc_obj["voz"], carpeta / "assets" / "voces" / f"npc_{nid}_saludo")
            if r_v:
                r_v["url"] = f"/v1/juegos-studio/archivo?id={slug}&ruta=assets/voces/{r_v['archivo']}"
                npc_obj["url_saludo"] = r_v["url"]
                gdd.setdefault("assets", {}).setdefault("voces", {})[f"npc_{nid}_saludo"] = r_v
            gdd.setdefault("npcs", []).append(npc_obj)
            cambios.append(f"NPC IA añadido: {nom}")

        if payload.get("regenerar_3d"):
            if str(payload.get("protagonista_estilo") or "").strip():
                gdd.setdefault("protagonista", {})["estilo"] = str(payload["protagonista_estilo"]).strip()
            m3d_upd = str(payload.get("motor_3d") or (gdd.get("pipeline") or {}).get("motor_3d") or "blender").strip().lower()
            if m3d_upd not in {"blender", "freecad", "mixto"}:
                m3d_upd = "blender"
            info_3d = self._generar_assets_3d(carpeta, gdd, motor_3d=m3d_upd)
            if info_3d.get("ok"):
                gdd.setdefault("assets", {})["modelos_3d"] = info_3d["modelos"]
                pipe_d = gdd.setdefault("pipeline", {})
                pipe_d["motor_3d"] = m3d_upd
                pipe_d["modelos_3d_total"] = len(info_3d["modelos"])
                pipe_d["archivos_cad_total"] = int(info_3d.get("archivos_cad") or 0)
                if m3d_upd in {"freecad", "mixto"}:
                    pipe_d["freecad_version"] = "1.1.4"
                etq_m = "FreeCAD 1.1.4" if m3d_upd == "freecad" else ("FreeCAD + Blender" if m3d_upd == "mixto" else "Blender 5.3")
                cambios.append(f"3D regenerados en {etq_m} ({len(info_3d['modelos'])} GLB)")

        if payload.get("regenerar_musica"):
            if str(payload.get("musica_prompt") or "").strip():
                gdd["musica_prompt"] = str(payload["musica_prompt"]).strip()[:280]
            info_m = self._generar_musica_juego(
                server,
                carpeta,
                gdd,
                usar_musica_ia=bool(payload.get("usar_musica_ia", True)),
                duracion_s=float(payload.get("duracion_musica") or 35.0),
            )
            gdd.setdefault("assets", {})["musica"] = info_m
            cambios.append(f"música actualizada ({info_m['principal'].get('motor')})")

        _escribir_json(carpeta / "juego.json", gdd)
        return {"ok": True, "id": slug, "cambios": cambios, "juego": gdd}


STUDIO = _GestorJuegosStudio()


# ------------------------------------------------------------------ Herramientas MCP / Propias para Matick Trabajo

JUEGOS_STUDIO_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "juego_crear_videojuego",
            "description": (
                "Conecta diseño de mundo/guión, modelado 3D AAA real en Blender 5.3 o FreeCAD 1.1.4 CAD (.glb + .FCStd + .step), "
                "banda sonora en Matick Música Studio (ACE-Step 1.5 / ambiente), voces habladas en español (Voz Neural), "
                "IA jugadora táctica en vivo y NPCs IA conectados al modelo activo (estilo PUBG Mobile Battle Royale 3D, RE2, Skyrim, Sci-Fi o Aventura). "
                "NO usar para jugar juegos ya instalados (para eso es juego_jugar)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Descripción del videojuego 3D a crear (género, historia, atmósfera, personajes, Blender o FreeCAD)."},
                    "genero": {"type": "string", "enum": ["battle_royale", "survival_horror", "rpg_fantasia", "accion_scifi", "aventura_3d"]},
                    "motor_3d": {"type": "string", "enum": ["blender", "freecad", "mixto"], "description": "Motor CAD/3D: blender (PBR orgánico), freecad (CAD BRep + .FCStd + .step + .glb) o mixto."},
                    "modo": {"type": "string", "enum": ["completo", "rapido"], "description": "completo incluye música IA ACE-Step si está lista; rapido usa ambiente instantáneo + 3D + Voces."},
                    "usar_blender": {"type": "boolean"},
                    "usar_musica_ia": {"type": "boolean"},
                    "usar_voces": {"type": "boolean"},
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "juego_studio_listar",
            "description": "Lista los videojuegos 3D creados por Morlet en Matick Creador de Juegos con sus enlaces jugables.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "juego_studio_mejorar",
            "description": "Modifica un videojuego 3D creado: cambia clima, agrega un NPC con IA y voz, regenera modelos 3D en Blender o FreeCAD o compone una nueva banda sonora.",
            "parameters": {
                "type": "object",
                "properties": {
                    "juego_id": {"type": "string", "description": "Slug/ID de la carpeta del juego creado."},
                    "clima": {"type": "string", "enum": ["lluvia", "nieve", "niebla", "brasas", "despejado"]},
                    "motor_3d": {"type": "string", "enum": ["blender", "freecad", "mixto"]},
                    "regenerar_3d": {"type": "boolean"},
                    "regenerar_musica": {"type": "boolean"},
                    "musica_prompt": {"type": "string"},
                    "nuevo_npc": {
                        "type": "object",
                        "properties": {
                            "nombre": {"type": "string"},
                            "rol": {"type": "string"},
                            "saludo": {"type": "string"},
                            "personalidad": {"type": "string"},
                            "voz": {"type": "string", "enum": ["jorge", "dalia", "paloma", "claude"]},
                        },
                    },
                },
                "required": ["juego_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "juego_studio_estado",
            "description": "Consulta el estado de los motores conectados para crear videojuegos 3D (Blender 5.3, FreeCAD 1.1.4, Música ACE-Step, Voz Neural, Three.js).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

JUEGOS_STUDIO_NAMES = frozenset(t["function"]["name"] for t in JUEGOS_STUDIO_TOOLS)


def llamar_herramienta(server: Any, nombre: str, args: dict[str, Any]) -> str:
    if nombre == "juego_studio_estado":
        return json.dumps(STUDIO.estado(server), ensure_ascii=False)
    if nombre == "juego_studio_listar":
        return json.dumps({"ok": True, "juegos": STUDIO.listar_juegos()}, ensure_ascii=False)
    if nombre == "juego_crear_videojuego":
        job = STUDIO.crear_juego(server, args, esperar=True)
        if job.get("estado") != "listo":
            return json.dumps({"ok": False, "error": job.get("error") or "No pude crear el videojuego."}, ensure_ascii=False)
        res = job.get("resultado") or {}
        j = res.get("juego") or {}
        return json.dumps({
            "ok": True,
            "id": j.get("id"),
            "titulo": j.get("titulo"),
            "genero": j.get("genero_nombre"),
            "url_jugar": j.get("url_jugar"),
            "ruta": res.get("ruta"),
            "pipeline": j.get("pipeline"),
        }, ensure_ascii=False)
    if nombre == "juego_studio_mejorar":
        res = STUDIO.mejorar_juego(server, args)
        return json.dumps(res, ensure_ascii=False)
    return json.dumps({"ok": False, "error": f"Herramienta desconocida: {nombre}"}, ensure_ascii=False)


def llamar(server: Any, nombre: str, args: dict[str, Any]) -> dict[str, Any]:
    """Punto de entrada estándar de herramientas para server.py."""
    try:
        salida = llamar_herramienta(server, nombre, args if isinstance(args, dict) else {})
        es_err = False
        try:
            p = json.loads(salida)
            if isinstance(p, dict) and p.get("ok") is False:
                es_err = True
        except ValueError:
            pass
        return {"content": [{"type": "text", "text": salida[:20000]}], "isError": es_err}
    except Exception as exc:  # noqa: BLE001
        return {"content": [{"type": "text", "text": f"Error en Matick Creador de Videojuegos: {str(exc)[:400]}"}], "isError": True}
