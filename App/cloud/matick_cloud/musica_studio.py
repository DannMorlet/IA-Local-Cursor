"""Matick Música Studio — Estudio de creación musical conversacional estilo Google Flow Music.

Integra de forma 100 % local en tu PC (RTX 5060 8 GB VRAM, dentro de `C:\\IA\\Matick Studio LM`):
- **ACE-Step 1.5 (`acestep-v15-turbo` + `acestep-v15-base` + `acestep-5Hz-lm-0.6B`)**:
  generación de canciones completas con voces cantadas en español/inglés/50+ idiomas,
  covers y remixes sobre tus stems (`demucs_drums.wav`, `demucs_bass.wav`, etc.),
  sobregrabación multipista (`lego`), completar canciones desde una voz (`complete`),
  extracción (`extract`) y edición por tramos (`repaint`).
- **Qwen3-TTS (`1.7B-VoiceDesign` + `0.6B-Base`)**:
  creación de voces IA totalmente nuevas desde una descripción en texto y clonación vocal
  desde muestras de 3–15 s; las voces creadas se guardan en la Biblioteca de Voces IA y se
  pueden usar como timbre vocal (`reference_audio`), pista base (`complete`) o capa hablada/intro.
- **Demucs 4 (`htdemucs_6s` y `htdemucs`)**:
  separación real de cualquier canción en stems (`vocals`, `drums`, `bass`, `guitar`, `piano`, `other`).
- **Mezclador Multipista + Mastering FFmpeg**:
  mezcla en dB por stem (ej. «sube el volumen del acordeón»), reverb opcional y exportación WAV/MP3.
- **Motor opcional Nube Google Lyria 3.5 (`lyria-3.5` / `lyria-3-clip-preview`)**:
  si hay clave configurada en Gemini Studio con facturación, también se puede generar con Lyria 3.5.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import queue
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from . import gemini_studio as gs
from .local_engine import proteger_modelo_local
from . import gpu_ram_tuner

RAIZ = Path(__file__).resolve().parents[3]
VENV_PYTHON = RAIZ / "runtime" / "musica-ia" / "Scripts" / "python.exe"
WORKER_SCRIPT = Path(__file__).with_name("musica_worker.py")
FFMPEG_BIN = RAIZ / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
FFPROBE_BIN = RAIZ / "tools" / "ffmpeg" / "bin" / "ffprobe.exe"
MODELOS_DIR = RAIZ / "modelos" / "musica-ia"
CKPT_ACESTEP = MODELOS_DIR / "acestep"
DIR_QWEN_TTS = MODELOS_DIR / "qwen-tts"
DIR_DEMUCS = MODELOS_DIR / "demucs"

CARPETA_MUSICA = RAIZ / "datos" / "musica"
CARPETA_SESIONES = CARPETA_MUSICA / "sesiones"
CARPETA_CANCIONES = CARPETA_MUSICA / "canciones"
CARPETA_STEMS = CARPETA_MUSICA / "stems"
CARPETA_VOCES = CARPETA_MUSICA / "voces"
CARPETA_UPLOADS = CARPETA_MUSICA / "uploads"
CARPETA_DESCARGAS_MUSICA = RAIZ / "Descargas +" / "Musica"
ARCHIVO_MEMORIA_MUSICAL = CARPETA_MUSICA / "memoria_musical.json"

MAX_UPLOAD_BYTES = 120 * 1024 * 1024
WORKER_IDLE_TIMEOUT_S = 480.0
_NO_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_EXT_AUDIO_VALIDAS = {
    ".wav", ".mp3", ".flac", ".ogg", ".oga", ".m4a", ".m4b", ".aac", ".opus", ".webm",
    ".wma", ".aif", ".aiff", ".aifc", ".amr", ".caf", ".ape", ".wv", ".au", ".snd", ".ac3", ".dts",
    ".mka", ".mpc", ".mp+", ".mpp", ".mp1", ".mp2", ".mpga", ".tta", ".tak", ".ra", ".rm", ".ram",
    ".voc", ".8svx", ".w64", ".rf64", ".gsm", ".vox", ".ircam", ".sf", ".sbc", ".thd", ".mlp", ".dsf", ".dff",
}
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,96}$")

_MIME_AUDIO = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".opus": "audio/opus",
    ".webm": "audio/webm",
    ".wma": "audio/x-ms-wma",
    ".aif": "audio/aiff",
    ".aiff": "audio/aiff",
    ".aifc": "audio/aiff",
    ".amr": "audio/amr",
    ".caf": "audio/x-caf",
    ".oga": "audio/ogg",
    ".m4b": "audio/mp4",
    ".ape": "audio/ape",
    ".wv": "audio/wavpack",
    ".au": "audio/basic",
    ".snd": "audio/basic",
    ".ac3": "audio/ac3",
    ".dts": "audio/vnd.dts",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".json": "application/json; charset=utf-8",
}

ESTILOS_PRESETS: list[dict[str, Any]] = [
    {
        "id": "reggaeton_acustico",
        "nombre": "Reggaetón acústico",
        "bpm": 96,
        "caption": "Acoustic Latin reggaeton, warm nylon guitar chords, punchy dembow drums, deep sub bass, melodic expressive Spanish vocals, clean modern Latin pop mix",
    },
    {
        "id": "reggaeton_mexa",
        "nombre": "Reggaetón mexa urbano",
        "bpm": 102,
        "caption": "Mexican urban reggaeton, crisp dembow percussion, heavy 808 bass, catchy accordion accent hooks, confident rhythmic male Spanish vocals, street Latin club polish",
    },
    {
        "id": "corrido_tumbado",
        "nombre": "Corrido tumbado",
        "bpm": 116,
        "caption": "Modern Mexican corrido tumbado, fast requinto acoustic twelve-string guitar, deep tololoche upright bass, brass trombones, emotional raspy Mexican male vocals",
    },
    {
        "id": "cumbia_nortena",
        "nombre": "Cumbia norteña",
        "bpm": 94,
        "caption": "Festive Mexican cumbia nortena, bright diatonic accordion melody, bajo sexto rhythm, driving cumbia guiro and congas, warm danceable Spanish vocals",
    },
    {
        "id": "pop_latino",
        "nombre": "Pop latino melódico",
        "bpm": 118,
        "caption": "Modern Latin pop, shimmering acoustic and electric guitars, lush warm synth pads, tight pop drums, soaring clear emotional vocals in Spanish, radio-ready master",
    },
    {
        "id": "balada_adoracion",
        "nombre": "Balada / Adoración",
        "bpm": 74,
        "caption": "Reverent contemporary acoustic worship ballad, grand piano, gentle fingerpicked acoustic guitar, swelling warm strings, heartfelt intimate Spanish vocals",
    },
    {
        "id": "rap_hiphop",
        "nombre": "Rap / Hip-Hop boom bap",
        "bpm": 92,
        "caption": "Classic Latin boom bap hip-hop, dusty punchy snare and kick drums, soulful chopped piano sample, groovy deep bassline, crisp rhythmic Spanish rap flow",
    },
    {
        "id": "rock_alternativo",
        "nombre": "Rock alternativo",
        "bpm": 128,
        "caption": "Energetic Latin alternative rock, crunchy overdriven electric guitars, driving live rock drums, punchy bass guitar, passionate raw Spanish vocals",
    },
    {
        "id": "electronica_house",
        "nombre": "Electrónica / Melodic House",
        "bpm": 124,
        "caption": "Euphoric melodic house, pulsing four-on-the-floor kick, atmospheric arpeggiated synths, warm sub bass, airy ethereal vocals, wide festival stereo mix",
    },
    {
        "id": "lofi_chill",
        "nombre": "Lo-Fi Chill",
        "bpm": 80,
        "caption": "Cozy lo-fi chillhop beats, dusty vinyl crackle, mellow Rhodes electric piano chords, soft boom bap drums, warm deep bass, relaxing late night mood",
    },
]

_PALETAS_PORTADA = [
    ("#1e1b4b", "#c026d3", "#f59e0b"),
    ("#0f172a", "#0284c7", "#22d3ee"),
    ("#1f172a", "#e11d48", "#fb923c"),
    ("#052e16", "#16a34a", "#a3e635"),
    ("#2e1065", "#7c3aed", "#ec4899"),
    ("#1c1917", "#d97706", "#fde047"),
    ("#172554", "#2563eb", "#38bdf8"),
    ("#31102f", "#be123c", "#f43f5e"),
]


def _asegurar_carpetas() -> None:
    for d in (CARPETA_MUSICA, CARPETA_SESIONES, CARPETA_CANCIONES, CARPETA_STEMS, CARPETA_VOCES, CARPETA_UPLOADS, CARPETA_DESCARGAS_MUSICA):
        d.mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ Memoria Musical de Morlet

_INSTRUMENTOS_CONOCIDOS: dict[str, tuple[str, str]] = {
    "acordeon": ("acordeón", "prominent melodic accordion lead"),
    "acordenon": ("acordeón", "prominent melodic accordion lead"),
    "guitarra": ("guitarra acústica", "warm nylon acoustic guitar strumming"),
    "requinto": ("requinto", "fast twelve-string requinto guitar"),
    "piano": ("piano", "expressive warm piano chords"),
    "bajo": ("bajo potente", "deep punchy bassline"),
    "bass": ("bajo potente", "deep punchy bassline"),
    "drums": ("batería marcada", "crisp punchy drums groove"),
    "bateria": ("batería marcada", "crisp punchy drums groove"),
    "violin": ("violín", "emotional soaring violin strings"),
    "cuerdas": ("cuerdas", "lush warm orchestral strings"),
    "trompeta": ("metales/trompeta", "bright brass trumpet accents"),
    "sintetizador": ("sintetizador", "atmospheric analog synth pads"),
    "sinte": ("sintetizador", "atmospheric analog synth pads"),
}

_TEMAS_CONOCIDOS: dict[str, tuple[str, list[str]]] = {
    "amor": ("amor y romance", ["amor", "corazon", "enamor", "beso", "contigo", "romance", "romantic", "cariño", "carino", "pareja"]),
    "fe": ("fe y gratitud", ["dios", "senor", "fe", "cristian", "himno", "asombro", "gracia", "iglesia", "alabanza", "adoracion", "paz"]),
    "superacion": ("superación y trabajo duro", ["trabajo", "trabajando", "oficio", "esfuerzo", "adelante", "exito", "sueño", "sueno", "meta", "lucha", "ruta", "chamba"]),
    "fiesta": ("fiesta y ritmo", ["fiesta", "bailar", "bailable", "noche", "ritmo", "flow", "ciudad", "verano", "alegre", "cumbia", "club"]),
    "camino": ("viaje y libertad", ["camino", "moto", "carretera", "viaje", "viento", "libre", "libertad", "horizonte", "amanecer", "estrellas"]),
    "melancolia": ("nostalgia y reflexión", ["lluvia", "recuerdo", "nostalgia", "triste", "tiempo", "silencio", "luna", "niebla", "alma"]),
}

_PLANTILLAS_SORPRESA: dict[str, list[tuple[str, str]]] = {
    "amor": [
        (
            "Brillo en Tu Mirada",
            "[Intro]\n(Suave, sintiendo cada latido)\n(Contigo todo cobra sentido)\n\n"
            "[Verse 1]\nLlegaste sin avisar cambiando el color del día,\n"
            "tu risa enciende el aire y cura cada herida mía,\n"
            "no necesito mapas si camino de tu mano,\n"
            "contigo el invierno frío se convierte en verano.\n\n"
            "[Chorus]\nHay un brillo en tu mirada que me vuelve a enamorar,\n"
            "como música infinita que no deja de sonar,\n"
            "quédate cerquita, no nos vamos a soltar,\n"
            "que este amor verdadero nadie lo puede apagar.\n\n"
            "[Verse 2]\nCuando baja el silencio y la ciudad se queda atrás,\n"
            "tu voz es mi refugio, mi calma y mi compás.\n\n"
            "[Outro]\n(Brillo en tu mirada)\n(Siempre contigo, oh-oh)",
        ),
        (
            "Latido Compartido",
            "[Intro]\n(Oh-oh, escucha el corazón)\n\n"
            "[Verse 1]\nCada mensaje tuyo me dibuja una sonrisa,\n"
            "el tiempo pasa lento cuando estamos sin prisa,\n"
            "en tus ojos descubro un universo entero,\n"
            "eres el mejor verso de todo lo que quiero.\n\n"
            "[Chorus]\nUn latido compartido bajo el cielo estrellado,\n"
            "todo suena más bonito si te tengo a mi lado,\n"
            "sube el ritmo lento, baila pegadito a mí,\n"
            "que la mejor canción empezó cuando te vi.\n\n"
            "[Outro]\n(Latido compartido)\n(Para ti, solo para ti)",
        ),
    ],
    "fe": [
        (
            "Luz en Mi Camino",
            "[Intro]\n(Tu paz me sostiene hoy)\n\n"
            "[Verse 1]\nCuando el cielo se nubla y cuesta dar el paso,\n"
            "recuerdo que tu mano me levanta del cansancio,\n"
            "no camino solo aunque la cuesta sea empinada,\n"
            "tu luz abre veredas al llegar la madrugada.\n\n"
            "[Chorus]\nEres luz en mi camino, fuerza en mi interior,\n"
            "cada nota que canto nace llena de valor,\n"
            "con el alma agradecida y el corazón en paz,\n"
            "sigo firme hacia adelante sin mirar atrás.\n\n"
            "[Outro]\n(Luz en mi camino)\n(Gracias por guiar mi andar)",
        ),
    ],
    "superacion": [
        (
            "Paso Firme en la Ruta",
            "[Intro]\n(Desde temprano, con toda la actitud)\n\n"
            "[Verse 1]\nSuena el despertador antes de que salga el sol,\n"
            "con la mente enfocada y las ganas a mil por hoy,\n"
            "aquí nadie regala nada, todo se gana a pulso,\n"
            "cada tropiezo viejo hoy me sirve de impulso.\n\n"
            "[Chorus]\nPaso firme en la ruta, mirando al frente voy,\n"
            "construyendo mañana con lo que siembro hoy,\n"
            "que retumbe el bajo fuerte, que se escuche el acordeón,\n"
            "cuando hay fe y disciplina no te frena ningún bajón.\n\n"
            "[Verse 2]\nDe noche se planea lo que en el día se logra,\n"
            "cuando sobra corazón el miedo siempre sobra.\n\n"
            "[Outro]\n(Paso firme, sin parar)\n(Puro trabajo de verdad)",
        ),
        (
            "Mente en Alto",
            "[Intro]\n(Dale play, que hoy se corona)\n\n"
            "[Verse 1]\nDe cero empezamos con sueños en la libreta,\n"
            "pasito a pasito acercándonos a la meta,\n"
            "el sudor en la frente habla más que mil promesas,\n"
            "convirtiendo las dudas en pura fortaleza.\n\n"
            "[Chorus]\nMente en alto, ritmo claro, corazón encendido,\n"
            "recordando siempre todo lo que hemos vencido,\n"
            "sube el volumen que la historia apenas va empezando,\n"
            "con el beat bien firme seguimos avanzando.\n\n"
            "[Outro]\n(Mente en alto)\n(Seguimos avanzando)",
        ),
    ],
    "fiesta": [
        (
            "Ritmo de Media Noche",
            "[Intro]\n(Sube el volumen, siente el dembow)\n\n"
            "[Verse 1]\nSe prenden las luces cuando empieza a sonar el bajo,\n"
            "dejamos por un rato el estrés y el trabajo,\n"
            "la melodía envuelve toda la habitación,\n"
            "y el cuerpo solito se mueve con este son.\n\n"
            "[Chorus]\nRitmo de media noche que nos pone a disfrutar,\n"
            "con el sabor latino que te invita a bailar,\n"
            "de la mano con la música hasta el amanecer,\n"
            "que esta vibra buena nadie la va a detener.\n\n"
            "[Outro]\n(Ritmo de media noche)\n(¡Súbele más!)",
        ),
    ],
    "camino": [
        (
            "Viento en la Carretera",
            "[Intro]\n(Motor encendido, horizonte abierto)\n\n"
            "[Verse 1]\nEl asfalto refleja las luces de la ciudad,\n"
            "el viento en la cara me regala libertad,\n"
            "cada kilómetro borra el peso del ayer,\n"
            "mientras suena este ritmo que me hace renacer.\n\n"
            "[Chorus]\nViento en la carretera, cielo abierto frente a mí,\n"
            "sin cadenas ni fronteras, disfrutando estar aquí,\n"
            "rodando con música y el alma bien ligera,\n"
            "la vida sabe a gloria cuando sigues tu bandera.\n\n"
            "[Outro]\n(Viento en la carretera)\n(Hasta el amanecer)",
        ),
    ],
    "melancolia": [
        (
            "Ecos de la Lluvia",
            "[Intro]\n(Gotas en la ventana, piano suave)\n\n"
            "[Verse 1]\nCae la lluvia despacio sobre la calle dormida,\n"
            "trae recuerdos bonitos de capítulos de vida,\n"
            "respiro profundo mirando el cielo pasar,\n"
            "sabiendo que toda tormenta termina en calma al final.\n\n"
            "[Chorus]\nEcos de la lluvia cantando en mi ventana,\n"
            "guardando las memorias para un mejor mañana,\n"
            "cada acorde suave abraza el pensamiento,\n"
            "transformando en melodía todo lo que siento.\n\n"
            "[Outro]\n(Ecos de la lluvia)\n(Calma en el alma)",
        ),
    ],
}


def _extraer_rasgos_musicales(texto: str) -> dict[str, Any]:
    n = _norm(texto)
    preset_detectado = None
    if re.search(r"\b(regg?[aeu]{1,2}t[oó]n|dembow)\b", n):
        preset_detectado = ESTILOS_PRESETS[0]["id"] if any(k in n for k in ("acustic", "guitarra", "suave", "reverent", "cristian", "himno", "asombro")) else ESTILOS_PRESETS[1]["id"]
    elif re.search(r"\b(corrido|tumbado|requinto|belic)\b", n):
        preset_detectado = ESTILOS_PRESETS[2]["id"]
    elif re.search(r"\b(cumbia|norten|gruper)\b", n):
        preset_detectado = ESTILOS_PRESETS[3]["id"]
    elif re.search(r"\b(himno|adoracion|alabanza|balada|romantic|cristian)\b", n):
        preset_detectado = ESTILOS_PRESETS[5]["id"]
    elif re.search(r"\b(rap|hip\s*hop|trap|freestyle|boom\s*bap)\b", n):
        preset_detectado = ESTILOS_PRESETS[6]["id"]
    elif re.search(r"\b(rock|metal|punk)\b", n):
        preset_detectado = ESTILOS_PRESETS[7]["id"]
    elif re.search(r"\b(house|edm|techno|electronic|synthwave)\b", n):
        preset_detectado = ESTILOS_PRESETS[8]["id"]
    elif re.search(r"\b(lofi|lo-fi|chill)\b", n):
        preset_detectado = ESTILOS_PRESETS[9]["id"]
    elif re.search(r"\b(pop)\b", n):
        preset_detectado = ESTILOS_PRESETS[4]["id"]

    instrumentos = []
    for k, (nombre_es, _cap) in _INSTRUMENTOS_CONOCIDOS.items():
        if k in n and nombre_es not in instrumentos:
            instrumentos.append(nombre_es)

    temas = []
    for tid, (_lbl, kws) in _TEMAS_CONOCIDOS.items():
        if any(kw in n for kw in kws):
            temas.append(tid)

    return {"preset_id": preset_detectado, "instrumentos": instrumentos, "temas": temas}


def _es_pedido_sorpresa(mensaje: str, *, lyrics_explicit: str = "", pista_activa: dict[str, Any] | None = None, adjuntos_nombres: list[str] | None = None) -> bool:
    """True cuando el usuario pide una canción sin especificar estilo ni letra (ej. «hazme una cansion», «sorpréndeme»)."""
    if lyrics_explicit or adjuntos_nombres:
        return False
    bruto = str(mensaje or "").strip()
    if _RX_TIENE_LETRA.search(bruto) or len([ln for ln in bruto.splitlines() if ln.strip()]) >= 4:
        return False
    n = _norm(bruto)
    if re.search(r"\b(al azar|sorprend\w*|aleatori\w*|lo que quieras|como quieras|con mi estilo|mi memoria|parecida a|otra igual|otra rolita|otra cancion|otra cansion)\b", n):
        return True
    rasgos = _extraer_rasgos_musicales(bruto)
    if rasgos["preset_id"] is not None or rasgos["instrumentos"]:
        return False
    # Quitar palabras de orden y duración para ver si quedó algún tema específico o está abierto
    limpio = re.sub(
        r"\b(por favor|porfa|oye|matick|haz|hazme|crea|creame|genera|generame|compone|compon|inventa|inventame|"
        r"una|un|otra|nueva|original|canci[oó]n\w*|cansi[oó]n\w*|rola\w*|rolita\w*|musi[ck]a|pista|tema|"
        r"que|dure|de|dura|minutos?|min|segundos?|seg|\d+|por|favor|en|espanol|con|voz|ia|para|mi)\b",
        " ",
        n,
    )
    palabras_utiles = [w for w in re.findall(r"[a-z]{3,}", limpio) if len(w) >= 3]
    if len(palabras_utiles) <= 1 and not rasgos["temas"]:
        return True
    return False


def _memoria_vacia() -> dict[str, Any]:
    return {
        "actualizado": time.time(),
        "estilos_pesos": {},
        "instrumentos_pesos": {},
        "temas_pesos": {},
        "notas_gustos": [],
        "bpms": [],
        "idiomas": {"es": 1},
        "voces_preferidas": [],
        "ultimas_canciones": [],
    }


def _cargar_memoria_musical() -> dict[str, Any]:
    _asegurar_carpetas()
    mem = _leer_json(ARCHIVO_MEMORIA_MUSICAL)
    if isinstance(mem, dict) and isinstance(mem.get("estilos_pesos"), dict):
        return mem
    # Auto-sembrar la memoria escaneando sesiones, canciones y voces previas en datos\musica\
    mem = _memoria_vacia()
    for f in sorted(CARPETA_CANCIONES.glob("*.json"), key=lambda p: p.stat().st_mtime):
        d = _leer_json(f)
        if not (isinstance(d, dict) and d.get("url_audio")):
            continue
        _registrar_en_memoria_dict(
            mem,
            texto=f"{d.get('titulo','')} {d.get('estilo','')} {d.get('caption','')} {str(d.get('lyrics',''))[:240]}",
            titulo=str(d.get("titulo") or ""),
            bpm=d.get("bpm"),
            idioma=str(d.get("idioma") or "es"),
            voz_nombre=str(d.get("voz_usada") or ""),
        )
    for f in sorted(CARPETA_SESIONES.glob("*.json"), key=lambda p: p.stat().st_mtime)[-10:]:
        s = _leer_json(f)
        if not isinstance(s, dict):
            continue
        for m in (s.get("mensajes") or [])[-8:]:
            if m.get("rol") == "user" and m.get("texto"):
                _registrar_en_memoria_dict(mem, texto=str(m["texto"]))
    _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem)
    return mem


def _registrar_en_memoria_dict(
    mem: dict[str, Any],
    *,
    texto: str = "",
    preset_id: str | None = None,
    titulo: str = "",
    bpm: int | None = None,
    idioma: str = "es",
    voz_id: str = "",
    voz_nombre: str = "",
    nota_gusto: str = "",
) -> None:
    rasgos = _extraer_rasgos_musicales(texto)
    pid = preset_id or rasgos["preset_id"]
    if pid:
        mem["estilos_pesos"][pid] = round(float(mem["estilos_pesos"].get(pid, 0.0)) + 1.5, 2)
    for inst in rasgos["instrumentos"]:
        mem["instrumentos_pesos"][inst] = round(float(mem["instrumentos_pesos"].get(inst, 0.0)) + 1.5, 2)
    for tm in rasgos["temas"]:
        mem["temas_pesos"][tm] = round(float(mem["temas_pesos"].get(tm, 0.0)) + 1.5, 2)
    if bpm and 45 <= int(bpm) <= 210:
        bpms = list(mem.get("bpms") or [])
        bpms.append(int(bpm))
        mem["bpms"] = bpms[-16:]
    if idioma:
        mem.setdefault("idiomas", {})[idioma] = int(mem.get("idiomas", {}).get(idioma, 0)) + 1
    if voz_id or voz_nombre:
        vp = list(mem.get("voces_preferidas") or [])
        etq = voz_id or voz_nombre
        vp = [x for x in vp if x != etq]
        vp.append(etq)
        mem["voces_preferidas"] = vp[-8:]
    if nota_gusto:
        notas = list(mem.get("notas_gustos") or [])
        limpia = nota_gusto.strip()[:180]
        if limpia and limpia not in notas:
            notas.append(limpia)
        mem["notas_gustos"] = notas[-12:]
    if titulo:
        ult = list(mem.get("ultimas_canciones") or [])
        ult.append({"titulo": titulo[:70], "preset_id": pid or "", "temas": rasgos["temas"], "ts": time.time()})
        mem["ultimas_canciones"] = ult[-20:]
    mem["actualizado"] = time.time()


def _resumen_memoria(mem: dict[str, Any]) -> dict[str, Any]:
    id_a_nombre = {p["id"]: p["nombre"] for p in ESTILOS_PRESETS}
    estilos_top = sorted((mem.get("estilos_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    insts_top = sorted((mem.get("instrumentos_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    temas_top = sorted((mem.get("temas_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    bpms = mem.get("bpms") or []
    bpm_prom = int(round(sum(bpms) / len(bpms))) if bpms else None
    return {
        "estilos_favoritos": [{"id": k, "nombre": id_a_nombre.get(k, k), "peso": v} for k, v in estilos_top[:5]],
        "instrumentos_favoritos": [k for k, _ in insts_top[:6]],
        "temas_favoritos": [{"id": k, "nombre": _TEMAS_CONOCIDOS.get(k, (k, []))[0], "peso": v} for k, v in temas_top[:5]],
        "bpm_promedio": bpm_prom,
        "notas_gustos": list(mem.get("notas_gustos") or [])[-8:],
        "ultimas_canciones": [x.get("titulo") for x in (mem.get("ultimas_canciones") or [])[-8:] if x.get("titulo")],
        "total_recuerdos": len(mem.get("ultimas_canciones") or []) + len(mem.get("notas_gustos") or []),
    }


def _elegir_desde_memoria(mem: dict[str, Any], voces_disponibles: list[dict[str, Any]], tema_forzado: str | None = None) -> dict[str, Any]:
    """Elige al azar pero ponderado a los últimos gustos de Morlet, evitando repetir la última canción."""
    by_id = {p["id"]: p for p in ESTILOS_PRESETS}
    ult = list(mem.get("ultimas_canciones") or [])
    ultimo_pid = ult[-1].get("preset_id") if ult else ""
    titulos_recientes = {_norm(x.get("titulo") or "") for x in ult[-6:]}

    # 1. Estilo: 75% de sus estilos recordados (si existen), 25% sorpresa fresca; rota para no repetir el último exacto
    estilos_pesos = {k: float(v) for k, v in (mem.get("estilos_pesos") or {}).items() if k in by_id}
    if estilos_pesos and random.random() < 0.78:
        cands = list(estilos_pesos.keys())
        pesos = [estilos_pesos[k] * (0.35 if k == ultimo_pid and len(cands) > 1 else 1.0) for k in cands]
        pid_sel = random.choices(cands, weights=pesos, k=1)[0]
    else:
        cands = [p["id"] for p in ESTILOS_PRESETS if p["id"] != ultimo_pid] or [ESTILOS_PRESETS[0]["id"]]
        pid_sel = random.choice(cands)
    preset = by_id[pid_sel]

    # 2. Instrumentos favoritos (tomar 1-2 al azar de su memoria)
    inst_pesos = list((mem.get("instrumentos_pesos") or {}).items())
    inst_elegidos: list[str] = []
    if inst_pesos:
        nombres_i = [k for k, _ in inst_pesos]
        pesos_i = [max(0.5, float(v)) for _, v in inst_pesos]
        k_n = min(2, len(nombres_i))
        for _ in range(k_n):
            el = random.choices(nombres_i, weights=pesos_i, k=1)[0]
            if el not in inst_elegidos:
                inst_elegidos.append(el)

    # 3. Tema/mood
    if tema_forzado and tema_forzado in _PLANTILLAS_SORPRESA:
        tema_id = tema_forzado
    else:
        t_pesos = {k: float(v) for k, v in (mem.get("temas_pesos") or {}).items() if k in _PLANTILLAS_SORPRESA}
        if t_pesos and random.random() < 0.75:
            tema_id = random.choices(list(t_pesos.keys()), weights=list(t_pesos.values()), k=1)[0]
        else:
            tema_id = random.choice(list(_PLANTILLAS_SORPRESA.keys()))

    # 4. Plantilla de título + letra sin repetir los últimos títulos usados
    opciones_letra = list(_PLANTILLAS_SORPRESA.get(tema_id) or _PLANTILLAS_SORPRESA["superacion"])
    frescas = [op for op in opciones_letra if _norm(op[0]) not in titulos_recientes] or opciones_letra
    titulo_base, letra_base = random.choice(frescas)

    # 5. Voz IA de su biblioteca (si existe alguna, usarla como timbre o rotar entre las guardadas)
    voz_sugerida = None
    if voces_disponibles:
        voz_sugerida = random.choice(voces_disponibles[:4])

    return {
        "preset": preset,
        "instrumentos": inst_elegidos,
        "tema_id": tema_id,
        "tema_nombre": _TEMAS_CONOCIDOS.get(tema_id, (tema_id, []))[0],
        "titulo": titulo_base,
        "lyrics": letra_base,
        "voz_sugerida": voz_sugerida,
    }


def _norm(texto: str) -> str:
    n = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in n if not unicodedata.combining(c))


def _slug(texto: str, defecto: str = "pista") -> str:
    limpio = re.sub(r"[^a-z0-9]+", "-", _norm(texto)).strip("-")
    return (limpio[:42] or defecto)


def _leer_json(ruta: Path, defecto: Any = None) -> Any:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def _escribir_json(ruta: Path, data: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)


def _url_archivo(subcarpeta: str, nombre: str) -> str:
    return f"/v1/musica/archivo?tipo={subcarpeta}&nombre={nombre}"


def _duracion_ffmpeg(ruta: Path) -> float:
    if FFPROBE_BIN.is_file():
        try:
            r = subprocess.run(
                [str(FFPROBE_BIN), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(ruta)],
                capture_output=True, stdin=subprocess.DEVNULL, timeout=15, creationflags=_NO_VENTANA,
            )
            txt = r.stdout.decode("utf-8", "replace").strip()
            if txt:
                return round(float(txt), 2)
        except Exception:
            pass
    return 0.0


def _convertir_mp3(src: Path, dst_mp3: Path, bitrate: str = "320k") -> Path:
    if not FFMPEG_BIN.is_file():
        return src
    r = subprocess.run(
        [str(FFMPEG_BIN), "-y", "-hide_banner", "-loglevel", "error",
         "-i", str(src), "-ar", "48000", "-ac", "2", "-c:a", "libmp3lame", "-b:a", bitrate, str(dst_mp3)],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180, creationflags=_NO_VENTANA,
    )
    if r.returncode != 0 or not dst_mp3.is_file():
        return src
    return dst_mp3


def _nombre_descarga_limpio(titulo: str, cid: str = "", ext: str = ".mp3") -> str:
    """Genera un nombre legible para Windows en Descargas +\\Musica sin caracteres prohibidos."""
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(titulo or "")).strip(" .")
    limpio = re.sub(r"\s+", " ", limpio)[:72].strip()
    if not limpio:
        limpio = "Cancion Matick"
    suf = ""
    if cid:
        m = re.search(r"(\d{8}-\d{6})", cid)
        suf = f" ({m.group(1)})" if m else f" ({cid[-8:]})"
    ext_n = ext if ext.startswith(".") else f".{ext}"
    return f"{limpio}{suf}{ext_n}"


def guardar_en_descargas_musica(src_audio: Path, titulo: str, cid: str = "") -> Path:
    """Guarda siempre una copia legible del audio final en C:\\IA\\Matick Studio LM\\Descargas +\\Musica."""
    CARPETA_DESCARGAS_MUSICA.mkdir(parents=True, exist_ok=True)
    ext = src_audio.suffix.lower() or ".mp3"
    nombre = _nombre_descarga_limpio(titulo, cid, ext)
    dst = CARPETA_DESCARGAS_MUSICA / nombre
    if dst.exists() and dst.stat().st_size != src_audio.stat().st_size:
        dst = CARPETA_DESCARGAS_MUSICA / _nombre_descarga_limpio(titulo, f"{cid}-{uuid.uuid4().hex[:4]}", ext)
    if src_audio.resolve() != dst.resolve():
        shutil.copy2(src_audio, dst)
    return dst


def _masterizar_audio_estudio(
    src: Path,
    dst_wav: Path,
    dst_mp3: Path,
    *,
    titulo: str = "",
    estilo: str = "",
    bitrate: str = "320k",
) -> tuple[Path, Path]:
    """Mastering profesional (EQ cálido/presencia + compresión suave + 2-pass loudnorm -12.5 LUFS / TP -1.5 + 320 kbps)."""
    if not FFMPEG_BIN.is_file() or not src.is_file():
        return src, _convertir_mp3(src, dst_mp3, bitrate=bitrate) if src != dst_mp3 else src

    cadena_eq = (
        "aformat=sample_rates=48000:channel_layouts=stereo,"
        "highpass=f=28:poles=2,"
        "equalizer=f=65:t=q:w=1.1:g=1.4,"
        "equalizer=f=280:t=q:w=1.3:g=-1.2,"
        "equalizer=f=3200:t=q:w=1.2:g=1.4,"
        "equalizer=f=10500:t=q:w=0.9:g=1.6,"
        "acompressor=threshold=-16dB:ratio=2.2:attack=18:release=140:makeup=1.5"
    )
    medido: dict[str, Any] = {}
    try:
        r1 = subprocess.run(
            [
                str(FFMPEG_BIN), "-y", "-hide_banner", "-i", str(src),
                "-af", f"{cadena_eq},loudnorm=I=-12.5:TP=-1.5:LRA=7:print_format=json",
                "-f", "null", "NUL" if os.name == "nt" else "/dev/null",
            ],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=180, creationflags=_NO_VENTANA,
        )
        stderr_txt = r1.stderr.decode("utf-8", "replace")
        m_json = re.search(r"\{\s*\"input_i\"\s*:.*?\}", stderr_txt, re.S)
        if m_json:
            medido = json.loads(m_json.group(0))
    except Exception:
        medido = {}

    def _fval(k: str) -> float | None:
        try:
            v = float(medido[k])
            return v if (-90.0 <= v <= 30.0) else None
        except Exception:
            return None

    in_i = _fval("input_i")
    in_tp = _fval("input_tp")
    in_lra = _fval("input_lra")
    in_th = _fval("input_thresh")
    off = _fval("target_offset")

    if None not in (in_i, in_tp, in_lra, in_th, off) and in_i > -55.0:
        ln_filter = (
            f"loudnorm=I=-12.5:TP=-1.5:LRA=7:measured_I={in_i:.2f}:measured_TP={in_tp:.2f}"
            f":measured_LRA={in_lra:.2f}:measured_thresh={in_th:.2f}:offset={off:.2f}:linear=true"
        )
    else:
        ln_filter = "loudnorm=I=-12.5:TP=-1.5:LRA=7"

    filtro_final = f"{cadena_eq},{ln_filter},alimiter=limit=0.85:attack=3:release=50"
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = dst_wav.with_name(f".master-{uuid.uuid4().hex[:6]}.wav")
    r2 = subprocess.run(
        [
            str(FFMPEG_BIN), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(src), "-af", filtro_final,
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(tmp_wav),
        ],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=240, creationflags=_NO_VENTANA,
    )
    if r2.returncode == 0 and tmp_wav.is_file() and tmp_wav.stat().st_size > 4096:
        shutil.move(str(tmp_wav), str(dst_wav))
    else:
        tmp_wav.unlink(missing_ok=True)
        if src.resolve() != dst_wav.resolve():
            shutil.copy2(src, dst_wav)

    tmp_mp3 = dst_mp3.with_name(f".master-{uuid.uuid4().hex[:6]}.mp3")
    cmd_mp3 = [
        str(FFMPEG_BIN), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(dst_wav), "-ar", "48000", "-ac", "2",
        "-c:a", "libmp3lame", "-b:a", bitrate,
    ]
    if titulo:
        cmd_mp3 += ["-metadata", f"title={titulo[:80]}"]
    cmd_mp3 += ["-metadata", "artist=Matick Música Studio IA", "-metadata", "album=Matick Studio LM"]
    if estilo:
        cmd_mp3 += ["-metadata", f"genre={estilo[:60]}"]
    cmd_mp3.append(str(tmp_mp3))
    r3 = subprocess.run(cmd_mp3, capture_output=True, stdin=subprocess.DEVNULL, timeout=180, creationflags=_NO_VENTANA)
    if r3.returncode == 0 and tmp_mp3.is_file() and tmp_mp3.stat().st_size > 2048:
        shutil.move(str(tmp_mp3), str(dst_mp3))
    else:
        tmp_mp3.unlink(missing_ok=True)
        _convertir_mp3(dst_wav, dst_mp3, bitrate=bitrate)
    return dst_wav, (dst_mp3 if dst_mp3.is_file() else dst_wav)


def combinar_stems_ffmpeg(
    entradas: list[dict[str, Any]],
    salida_wav: Path,
    *,
    normalizar: bool = True,
    reverb_vocal: bool = False,
) -> dict[str, Any]:
    """Mezcla N archivos de audio/stems sincronizados desde t=0 con ganancias individuales en dB."""
    if not FFMPEG_BIN.is_file():
        raise RuntimeError("No se encontró FFmpeg en tools\\ffmpeg\\bin\\ffmpeg.exe.")
    validas: list[dict[str, Any]] = []
    for item in entradas:
        ruta = Path(str(item.get("ruta") or "")).resolve()
        if not ruta.is_file():
            continue
        if bool(item.get("mute")):
            continue
        db = max(-36.0, min(18.0, float(item.get("db") or 0.0)))
        inicio_ms = max(0, int(float(item.get("inicio_s") or 0.0) * 1000))
        validas.append({
            "ruta": ruta,
            "db": db,
            "inicio_ms": inicio_ms,
            "nombre": str(item.get("nombre") or ruta.stem),
            "es_voz": bool(item.get("es_voz") or "vocal" in ruta.stem.lower() or "voz" in ruta.stem.lower()),
        })
    if not validas:
        raise ValueError("No hay pistas activas válidas para mezclar.")

    salida_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(FFMPEG_BIN), "-y", "-hide_banner", "-loglevel", "error"]
    filtros = []
    etiquetas = []
    for i, e in enumerate(validas):
        cmd += ["-i", str(e["ruta"])]
        cadena = [f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo", f"volume={e['db']:+.2f}dB"]
        if e["inicio_ms"] > 0:
            cadena.append(f"adelay={e['inicio_ms']}|{e['inicio_ms']}")
        if reverb_vocal and e["es_voz"]:
            cadena.append("aecho=0.8:0.88:45|75:0.25|0.18")
        tag = f"s{i}"
        filtros.append(",".join(cadena) + f"[{tag}]")
        etiquetas.append(f"[{tag}]")

    if len(validas) == 1:
        post = f"{etiquetas[0]}alimiter=limit=0.95[out]"
    else:
        mix = f"{''.join(etiquetas)}amix=inputs={len(validas)}:duration=longest:dropout_transition=0:normalize=0"
        if normalizar:
            post = f"{mix},dynaudnorm=f=150:g=11:p=0.92,alimiter=limit=0.96[out]"
        else:
            post = f"{mix},alimiter=limit=0.96[out]"
    filtros.append(post)

    cmd += ["-filter_complex", ";".join(filtros), "-map", "[out]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(salida_wav)]
    r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=240, creationflags=_NO_VENTANA)
    if r.returncode != 0 or not salida_wav.is_file():
        raise RuntimeError("FFmpeg falló al mezclar stems: " + r.stderr.decode("utf-8", "replace")[:320])
    return {
        "ruta": str(salida_wav),
        "duracion_s": _duracion_ffmpeg(salida_wav),
        "pistas": len(validas),
    }


def generar_portada_svg(titulo: str, estilo: str, track_id: str, destino: Path) -> Path:
    """Crea una portada artística SVG limpia (compatible con CSP) para cada canción."""
    digest = hashlib.sha256(f"{track_id}:{titulo}:{estilo}".encode("utf-8")).digest()
    c1, c2, c3 = _PALETAS_PORTADA[digest[0] % len(_PALETAS_PORTADA)]
    ang = (digest[1] * 360) // 256
    barras = []
    for i in range(18):
        h = 18 + (digest[(i + 2) % len(digest)] % 72)
        x = 24 + i * 15
        y = 148 - h // 2
        op = 0.45 + (i % 4) * 0.14
        barras.append(f'<rect x="{x}" y="{y}" width="8" height="{h}" rx="4" fill="#ffffff" fill-opacity="{op:.2f}"/>')
    t_esc = html.escape((titulo or "Nueva Canción")[:26])
    e_esc = html.escape((estilo or "Matick Música Studio")[:34])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 320" width="320" height="320">'
        f'<defs><linearGradient id="g" gradientTransform="rotate({ang} .5 .5)">'
        f'<stop offset="0%" stop-color="{c1}"/><stop offset="55%" stop-color="{c2}"/><stop offset="100%" stop-color="{c3}"/>'
        f'</linearGradient></defs>'
        f'<rect width="320" height="320" rx="28" fill="url(#g)"/>'
        f'<circle cx="255" cy="68" r="78" fill="#ffffff" fill-opacity="0.10"/>'
        f'<circle cx="62" cy="264" r="96" fill="#000000" fill-opacity="0.18"/>'
        f'{"".join(barras)}'
        f'<rect x="18" y="222" width="284" height="78" rx="16" fill="#0b0d14" fill-opacity="0.62"/>'
        f'<text x="32" y="254" font-family="Segoe UI,Arial,sans-serif" font-size="19" font-weight="700" fill="#ffffff">{t_esc}</text>'
        f'<text x="32" y="279" font-family="Segoe UI,Arial,sans-serif" font-size="12" fill="#dbeafe">{e_esc}</text>'
        f'</svg>'
    )
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(svg, encoding="utf-8")
    return destino


# ------------------------------------------------------------------ Cliente del Worker GPU

class _WorkerMusicaCliente:
    """Gestiona `musica_worker.py` bajo demanda con apagado automático tras inactividad."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._salida: queue.Queue[dict[str, Any]] = queue.Queue()
        self._seq = 0
        self._ultimo_uso = 0.0
        self._timer: threading.Timer | None = None

    def instalado(self) -> bool:
        return VENV_PYTHON.is_file() and WORKER_SCRIPT.is_file()

    def _programar_apagado(self) -> None:
        if self._timer:
            self._timer.cancel()
        def _verificar() -> None:
            with self._lock:
                if self._proc and self._proc.poll() is None:
                    if time.monotonic() - self._ultimo_uso >= WORKER_IDLE_TIMEOUT_S:
                        self._cerrar_unsafe()
        self._timer = threading.Timer(WORKER_IDLE_TIMEOUT_S + 5.0, _verificar)
        self._timer.daemon = True
        self._timer.start()

    def _iniciar_unsafe(self) -> None:
        if self._proc and self._proc.poll() is None:
            return
        if not self.instalado():
            raise RuntimeError("Falta instalar el runtime de Música Studio en runtime\\musica-ia.")
        self._salida = queue.Queue()
        entorno = dict(os.environ)
        try:
            gpu_ram_tuner.configurar_cache_dram_nvme(RAIZ, entorno)
        except Exception:
            pass
        for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE"):
            entorno.pop(k, None)
        entorno["PYTHONUTF8"] = "1"
        self._proc = subprocess.Popen(
            [str(VENV_PYTHON), "-u", "-X", "utf8", str(WORKER_SCRIPT)],
            cwd=str(RAIZ),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=entorno,
            creationflags=_NO_VENTANA,
        )
        sal, proc = self._salida, self._proc

        def _leer_stdout() -> None:
            assert proc.stdout is not None
            for linea in proc.stdout:
                linea = linea.strip()
                if not linea:
                    continue
                try:
                    sal.put(json.loads(linea))
                except ValueError:
                    pass
            sal.put({"_murio": True})

        def _drenar_stderr() -> None:
            assert proc.stderr is not None
            for _ in proc.stderr:
                pass

        threading.Thread(target=_leer_stdout, daemon=True, name="musica-worker-out").start()
        threading.Thread(target=_drenar_stderr, daemon=True, name="musica-worker-err").start()

        try:
            boot = sal.get(timeout=45.0)
        except queue.Empty:
            self._cerrar_unsafe()
            raise RuntimeError("El motor de Música Studio tardó demasiado en arrancar.")
        if not boot.get("listo"):
            self._cerrar_unsafe()
            raise RuntimeError("El motor de Música Studio cerró durante el arranque.")
        self._ultimo_uso = time.monotonic()

    def _cerrar_unsafe(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._proc and self._proc.poll() is None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write(json.dumps({"id": 0, "cmd": "salir"}) + "\n")
                    self._proc.stdin.flush()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
        self._proc = None

    def llamar(
        self,
        cmd: str,
        args: dict[str, Any] | None = None,
        *,
        timeout: float = 900.0,
        on_progreso: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._iniciar_unsafe()
            assert self._proc is not None and self._proc.stdin is not None
            self._seq += 1
            req_id = self._seq
            orden = {"id": req_id, "cmd": cmd, "args": args or {}}
            try:
                self._proc.stdin.write(json.dumps(orden, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except OSError as exc:
                self._cerrar_unsafe()
                raise RuntimeError(f"Error de comunicación con Música Worker: {exc}") from exc

            limite = time.monotonic() + timeout
            while True:
                restante = limite - time.monotonic()
                if restante <= 0:
                    self._cerrar_unsafe()
                    raise TimeoutError(f"El motor musical agotó el tiempo ({int(timeout)} s) en '{cmd}'.")
                try:
                    msg = self._salida.get(timeout=min(1.0, restante))
                except queue.Empty:
                    if self._proc.poll() is not None:
                        self._cerrar_unsafe()
                        raise RuntimeError("El motor musical se detuvo inesperadamente.")
                    continue
                if msg.get("_murio"):
                    self._cerrar_unsafe()
                    raise RuntimeError("El motor musical se cerró durante la operación.")
                if msg.get("id") != req_id:
                    continue
                if msg.get("evento") == "progreso":
                    if callable(on_progreso):
                        try:
                            on_progreso(str(msg.get("fase") or ""), int(msg.get("porcentaje") or 0))
                        except Exception:
                            pass
                    continue
                self._ultimo_uso = time.monotonic()
                self._programar_apagado()
                if not msg.get("ok"):
                    raise RuntimeError(str(msg.get("error") or "Error en el motor musical."))
                return msg

    def apagar(self) -> None:
        with self._lock:
            self._cerrar_unsafe()


_WORKER = _WorkerMusicaCliente()


# ------------------------------------------------------------------ Planificador Musical IA (Productor)

_RX_TIENE_LETRA = re.compile(r"(\[(?:intro|verse|verso|chorus|coro|bridge|puente|outro|pre-chorus)\b|\n.{10,}\n.{10,})", re.I)


def _detectar_estilo_base(texto: str) -> dict[str, Any]:
    n = _norm(texto)
    if "reggaeton" in n or "reggeton" in n or "regeton" in n or "dembow" in n:
        if any(k in n for k in ("acustic", "guitarra", "suave", "reverent", "cristian", "himno", "asombro")):
            return ESTILOS_PRESETS[0]
        return ESTILOS_PRESETS[1]
    if "corrido" in n or "tumbado" in n or "requinto" in n or "belic" in n:
        return ESTILOS_PRESETS[2]
    if "cumbia" in n or "norten" in n or "acordeon" in n or "gruper" in n:
        return ESTILOS_PRESETS[3]
    if any(k in n for k in ("himno", "adoracion", "alabanza", "balada", "cristian", "iglesia", "senor", "dios")):
        return ESTILOS_PRESETS[5]
    if any(k in n for k in ("rap", "hip hop", "hiphop", "trap", "freestyle", "flow", "barra")):
        return ESTILOS_PRESETS[6]
    if any(k in n for k in ("rock", "metal", "punk", "guitarra electrica")):
        return ESTILOS_PRESETS[7]
    if any(k in n for k in ("house", "edm", "techno", "electronic", "synthwave", "club")):
        return ESTILOS_PRESETS[8]
    if any(k in n for k in ("lofi", "lo-fi", "chill", "estudiar", "relaj")):
        return ESTILOS_PRESETS[9]
    return ESTILOS_PRESETS[4]


def _construir_letra_base(prompt: str, titulo: str, instrumental: bool) -> str:
    if instrumental:
        return "[Instrumental]"
    lineas = [ln.strip() for ln in str(prompt or "").splitlines() if ln.strip()]
    # Si el usuario pegó una letra real (4+ líneas o etiquetas [Verse]/[Coro]), conservarla íntegra
    if len(lineas) >= 4 or _RX_TIENE_LETRA.search(prompt):
        texto_limpio = str(prompt).strip()
        if not re.search(r"\[(?:intro|verse|verso|chorus|coro|bridge)\b", texto_limpio, re.I):
            mitad = max(2, len(lineas) // 2)
            v1 = "\n".join(lineas[:mitad])
            c1 = "\n".join(lineas[mitad:])
            return f"[Verse 1]\n{v1}\n\n[Chorus]\n{c1}"
        return texto_limpio
    tema = titulo or "Esta noche"
    return (
        f"[Intro]\n({tema})\n(Siente el ritmo en el alma)\n\n"
        f"[Verse 1]\nCada paso firme mirando hacia adelante,\n"
        f"con el corazón despierto y la mente constante,\n"
        f"no importa la tormenta si la fe no se apaga,\n"
        f"cada nota en este beat hoy el alma me abraza.\n\n"
        f"[Chorus]\n{tema}, suena fuerte en la ciudad,\n"
        f"con todo el sentimiento y la pura verdad,\n"
        f"sube el ritmo lento que se siente de verdad,\n"
        f"cantando con el alma hasta el amanecer llegar.\n\n"
        f"[Outro]\n({tema}, oh-oh)\n(Con todo el flow)"
    )


def _planificar_con_llm(
    server: Any,
    mensaje: str,
    *,
    pista_activa: dict[str, Any] | None = None,
    adjuntos_nombres: list[str] | None = None,
    voz_activa: dict[str, Any] | None = None,
    opciones: dict[str, Any] | None = None,
    memoria: dict[str, Any] | None = None,
    voces_disponibles: list[dict[str, Any]] | None = None,
    on_progreso: Any = None,
) -> dict[str, Any]:
    """Usa el LLM local de Matick (si está cargado) + la Memoria Musical de Morlet para planificar la canción.
    Si Morlet solo dice «hazme una cansion» sin detalles, elige estilo, tema, letra y voz desde su memoria musical."""
    opts = opciones or {}
    instrumental = bool(opts.get("instrumental", False))
    mem = memoria if isinstance(memoria, dict) else _cargar_memoria_musical()
    res_mem = _resumen_memoria(mem)

    # Detectar si el usuario ya escribió una letra larga en el mensaje
    letra_usuario = str(opts.get("lyrics") or "").strip()
    if not letra_usuario and (_RX_TIENE_LETRA.search(mensaje) or len([l for l in mensaje.splitlines() if l.strip()]) >= 4):
        letra_usuario = mensaje.strip()

    rasgos_msg = _extraer_rasgos_musicales(mensaje)
    es_sorpresa = bool(opts.get("sorpresa")) or _es_pedido_sorpresa(
        mensaje, lyrics_explicit=letra_usuario, pista_activa=pista_activa, adjuntos_nombres=adjuntos_nombres,
    )

    semilla_mem = _elegir_desde_memoria(
        mem,
        voces_disponibles or [],
        tema_forzado=(rasgos_msg["temas"][0] if rasgos_msg["temas"] else None),
    )

    if es_sorpresa:
        preset = semilla_mem["preset"]
    elif rasgos_msg["preset_id"]:
        preset = next((p for p in ESTILOS_PRESETS if p["id"] == rasgos_msg["preset_id"]), _detectar_estilo_base(mensaje))
    elif pista_activa and pista_activa.get("estilo"):
        preset = _detectar_estilo_base(str(pista_activa.get("estilo")))
    else:
        # Si mencionó tema (ej. «que hable de amor») pero no género, usar sus estilos favoritos de la memoria!
        preset = semilla_mem["preset"] if res_mem["estilos_favoritos"] else _detectar_estilo_base(mensaje)

    bpm_def = int(opts.get("bpm") or (pista_activa or {}).get("bpm") or preset["bpm"])
    idioma = str(opts.get("idioma") or "es").strip().lower()
    voz_auto = voz_activa or (semilla_mem["voz_sugerida"] if es_sorpresa else None)

    # Intentar enriquecimiento con el LLM local real de Matick (`server.local`) si está cargado
    plan_llm: dict[str, Any] | None = None
    try:
        local_eng = getattr(server, "local", None) if server is not None else None
        modelo_activo = getattr(local_eng, "_model", None) if local_eng is not None else None
        if local_eng is not None and modelo_activo and hasattr(local_eng, "chat"):
            ctx_partes = []
            if res_mem["estilos_favoritos"] or res_mem["instrumentos_favoritos"] or res_mem["ultimas_canciones"]:
                ctx_partes.append(
                    "MEMORIA MUSICAL DE MORLET (últimos gustos y datos):\n"
                    f"- Estilos recientes: {', '.join(x['nombre'] for x in res_mem['estilos_favoritos']) or 'variados'}\n"
                    f"- Instrumentos favoritos: {', '.join(res_mem['instrumentos_favoritos']) or 'guitarra, acordeón, bajo'}\n"
                    f"- Temas recientes: {', '.join(x['nombre'] for x in res_mem['temas_favoritos']) or 'amor, fe, superación'}\n"
                    f"- Notas de gustos: {'; '.join(res_mem['notas_gustos']) or 'ninguna'}\n"
                    f"- Títulos ya usados (NO los repitas): {', '.join(res_mem['ultimas_canciones']) or 'ninguno'}\n"
                    f"- Semilla creativa sugerida para este turno: estilo={preset['nombre']}, tema={semilla_mem['tema_nombre']}"
                )
            if pista_activa:
                ctx_partes.append(
                    f"Canción activa: título='{pista_activa.get('titulo')}', estilo='{pista_activa.get('estilo')}', "
                    f"bpm={pista_activa.get('bpm')}. Letra previa:\n{str(pista_activa.get('lyrics') or '')[:900]}"
                )
            if adjuntos_nombres:
                ctx_partes.append("Stems/audios adjuntos por Morlet: " + ", ".join(adjuntos_nombres))
            if voz_auto:
                ctx_partes.append(f"Voz IA seleccionada: {voz_auto.get('nombre')} ({voz_auto.get('descripcion')})")
            sys_prompt = (
                "Eres el Productor Musical IA de Matick Música Studio (estilo Google Flow Music). "
                "Si Morlet pide una canción sin especificar detalles, inspírate en su MEMORIA MUSICAL y crea algo original, fresco y diferente a sus últimos títulos. "
                "Responde SOLO con un JSON válido (sin markdown ni texto extra) con las claves exactas:\n"
                '{"titulo": "nombre corto original", "caption": "descripción técnica musical en inglés para el sintetizador '
                '(género, instrumentos, tipo de voz cantada, mezcla, emoción)", "estilo_es": "etiqueta corta en español", '
                '"bpm": 100, "keyscale": "C minor", "lyrics": "letra completa original en español con [Intro], [Verse 1], [Chorus], [Verse 2], [Outro] '
                '(si el usuario dio letra, consérvala intacta; si pidió instrumental usa [Instrumental])", '
                '"respuesta": "respuesta entusiasta y breve en español de México (1-2 frases) explicando en qué te inspiraste", '
                '"sugerencias": ["chip 1 corto", "chip 2 corto", "chip 3 corto"]}'
            )
            user_prompt = ("\n".join(ctx_partes) + "\n\n" if ctx_partes else "") + f"Pedido de Morlet:\n{mensaje}"
            if callable(on_progreso):
                on_progreso(f"Consultando {modelo_activo} para preparar la letra y el estilo", 12)
            resp = local_eng.chat(
                modelo_activo,
                [{"role": "user", "content": user_prompt}],
                {"max_output_tokens": 900, "temperature": 0.8 if es_sorpresa else 0.65, "reasoning": "off"},
                system_prompt=sys_prompt,
            )
            texto_llm = str(resp.get("content") or resp.get("text") or "") if isinstance(resp, dict) else str(resp or "")
            m = re.search(r"\{.*\}", texto_llm, re.S)
            if m:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict) and parsed.get("caption"):
                    plan_llm = parsed
    except Exception:
        plan_llm = None

    if plan_llm:
        titulo = str(plan_llm.get("titulo") or semilla_mem["titulo"]).strip()[:80]
        raw_cap = str(plan_llm.get("caption") or "").strip()
        # Si el LLM redactó el caption en español o muy corto, reforzar en inglés con producción de estudio
        tiene_pistas_en = bool(re.search(r"\b(guitar|drums|bass|vocal|piano|accordion|synth|mix|beat|latin|rock|pop|reggaeton|ballad)\b", raw_cap, re.I))
        tiene_acentos_es = bool(re.search(r"[áéíóúñ]|\b(con|para|canción|mezcla|bajo|batería|guitarra|estilo)\b", raw_cap, re.I))
        if not raw_cap:
            caption = preset["caption"]
        elif tiene_acentos_es or not tiene_pistas_en:
            tag_vocal = "rich stereo studio master" if instrumental else "expressive clear Spanish lead vocals, studio mastered crisp balanced mix"
            caption = f"{preset['caption']}, {tag_vocal}, {raw_cap}"
        else:
            caption = raw_cap
        caption = caption[:480]
        estilo_es = str(plan_llm.get("estilo_es") or preset["nombre"]).strip()[:90]
        try:
            bpm_llm = int(plan_llm.get("bpm") or bpm_def)
            bpm_final = bpm_llm if 40 <= bpm_llm <= 220 else bpm_def
        except (ValueError, TypeError):
            bpm_final = bpm_def
        keyscale = str(opts.get("keyscale") or plan_llm.get("keyscale") or "").strip()
        lyrics_llm = str(plan_llm.get("lyrics") or "").strip()
        if instrumental:
            lyrics = "[Instrumental]"
        else:
            if not lyrics_llm or lyrics_llm.lower() == "[instrumental]":
                lyrics_llm = semilla_mem["lyrics"]
            lyrics = letra_usuario or lyrics_llm
        respuesta = str(plan_llm.get("respuesta") or f"¡Listo! Produje «{titulo}» inspirado en tu memoria musical. Dale play.").strip()
        sugs = [str(s).strip()[:52] for s in (plan_llm.get("sugerencias") or []) if str(s).strip()][:4]
    else:
        # Planificador creativo instantáneo basado en Memoria Musical (0 LLM requerido, siempre variado)
        if es_sorpresa or not letra_usuario:
            titulo = str(opts.get("titulo") or semilla_mem["titulo"]).strip()
        else:
            primera_linea = next((ln.strip() for ln in mensaje.splitlines() if ln.strip()), semilla_mem["titulo"])
            titulo = str(opts.get("titulo") or (pista_activa.get("titulo") if pista_activa and len(mensaje) < 120 else primera_linea[:38])).strip()
            titulo = re.sub(r"^(?:haz(?:la|me|lo)?|crea(?:me)?|genera(?:me)?|quiero)\s+(?:una\s+)?(?:canci[oó]n\s+|cansi[oó]n\s+)?(?:de\s+)?", "", titulo, flags=re.I).strip() or semilla_mem["titulo"]
        titulo = titulo[:48]
        partes_cap = [preset["caption"]]
        n_msg = _norm(mensaje)
        inst_aplicados = list(rasgos_msg["instrumentos"]) or (semilla_mem["instrumentos"] if es_sorpresa or not rasgos_msg["preset_id"] else [])
        for nom_i in inst_aplicados:
            for _k, (es_n, en_desc) in _INSTRUMENTOS_CONOCIDOS.items():
                if es_n == nom_i and en_desc not in partes_cap:
                    partes_cap.append(en_desc)
                    break
        if "femenin" in n_msg or "mujer" in n_msg:
            partes_cap.append("clear expressive female vocals")
        elif "masculin" in n_msg or "hombre" in n_msg:
            partes_cap.append("confident warm male vocals")
        if "coro" in n_msg or "gospel" in n_msg:
            partes_cap.append("layered backing choir harmonies")
        if voz_auto and voz_auto.get("descripcion"):
            partes_cap.append(f"vocal timbre inspired by: {str(voz_auto['descripcion'])[:100]}")
        if adjuntos_nombres:
            partes_cap.append("tightly locked to the rhythm, groove, drums and bass of the provided stems")
        if opts.get("estilo_extra"):
            partes_cap.append(str(opts["estilo_extra"]).strip())
        caption = ", ".join(partes_cap)[:480]
        estilo_es = f"{preset['nombre']} · {bpm_def} BPM"
        bpm_final = bpm_def
        keyscale = str(opts.get("keyscale") or (pista_activa or {}).get("keyscale") or "").strip()
        if letra_usuario:
            lyrics = _construir_letra_base(letra_usuario, titulo, instrumental)
        elif pista_activa and pista_activa.get("lyrics") and not instrumental and not es_sorpresa:
            lyrics = str(pista_activa["lyrics"])
        else:
            lyrics = "[Instrumental]" if instrumental else semilla_mem["lyrics"]

        inst_txt = f" con {' y '.join(inst_aplicados[:2])}" if inst_aplicados else ""
        if adjuntos_nombres:
            respuesta = f"¡Listo! Monté «{titulo}» sobre la base rítmica de tus archivos ({', '.join(adjuntos_nombres[:3])}) en estilo {preset['nombre']}. Escucha cómo suena."
        elif es_sorpresa:
            base_voz = f" usando tu voz IA «{voz_auto.get('nombre')}»" if voz_auto else ""
            respuesta = f"🎲 ¡Sorpresa basada en tu Memoria Musical! Creé «{titulo}» en estilo {preset['nombre']}{inst_txt} sobre {semilla_mem['tema_nombre']}{base_voz}. Dale play y dime si quieres otra."
        elif voz_auto:
            respuesta = f"¡Listo! Generé «{titulo}» usando el timbre de tu voz IA «{voz_auto.get('nombre')}» en estilo {preset['nombre']}{inst_txt}. Dale play."
        else:
            respuesta = f"¡Listo! Creé «{titulo}» en estilo {preset['nombre']}{inst_txt} ({bpm_final} BPM). Dale play y dime qué te gustaría ajustar."
        sugs = [
            "Sorpréndeme con otra usando mi memoria",
            "Sube el volumen de la voz",
            "Añade más fuerza al bajo",
            "Separa esta canción en stems",
        ]

    if opts.get("caption_override"):
        caption = str(opts["caption_override"]).strip()[:480]
    if opts.get("bpm"):
        bpm_final = max(40, min(220, int(opts["bpm"])))

    return {
        "titulo": titulo,
        "caption": caption,
        "estilo_es": estilo_es,
        "preset_id": preset["id"],
        "bpm": bpm_final,
        "keyscale": keyscale,
        "idioma": idioma,
        "instrumental": instrumental,
        "lyrics": lyrics,
        "respuesta": respuesta,
        "sugerencias": sugs or ["Sorpréndeme con otra", "Sube el volumen del bajo", "Separa en stems"],
        "uso_memoria": es_sorpresa or bool(res_mem["estilos_favoritos"]),
        "voz_auto": voz_auto,
    }


def _detectar_ajuste_mezcla(mensaje: str) -> dict[str, float] | None:
    """Detecta peticiones tipo 'sube el volumen del acordeón / bajo / batería / voz'."""
    n = _norm(mensaje)
    if not re.search(r"\b(sube|baja|aumenta|reduce|mas volumen|menos volumen|silencia|quita|mutea)\b", n):
        return None
    if re.search(r"\b(haz|crea|genera|nueva cancion|con estos|con esos|estilo|remix|cover|letra)\b", n):
        return None
    mapa = {
        "vocals": ("voz", "voces", "cantante", "vocal", "coro"),
        "drums": ("bateria", "drums", "percusion", "bombo", "tarola", "ritmo"),
        "bass": ("bajo", "bass", "sub", "808"),
        "guitar": ("guitarra", "requinto", "guitar"),
        "piano": ("piano", "teclado", "keys"),
        "other": ("acordeon", "acordenon", "sinte", "sintetizador", "cuerdas", "metales", "other", "instrumental"),
    }
    subir = bool(re.search(r"\b(sube|aumenta|mas volumen|mas fuerte|dale mas)\b", n))
    quitar = bool(re.search(r"\b(silencia|quita|mutea|sin )\b", n))
    ajustes: dict[str, float] = {}
    for stem, claves in mapa.items():
        if any(c in n for c in claves):
            if quitar:
                ajustes[stem] = -36.0
            elif subir:
                ajustes[stem] = 4.5
            else:
                ajustes[stem] = -5.5
    return ajustes or None


# ------------------------------------------------------------------ Motor opcional Lyria 3.5 (Gemini API)

def _generar_con_lyria(prompt: str, lyrics: str, modelo: str = "lyria-3.5") -> dict[str, Any]:
    clave, _ = gs.leer_clave(RAIZ)
    if not clave:
        raise RuntimeError("No hay clave de Google Gemini configurada en Gemini Studio. Usa el motor local ACE-Step 1.5 (gratis) o guarda tu clave API.")
    model_id = "lyria-3-clip-preview" if "clip" in modelo else "lyria-3.5"
    entrada = prompt.strip()
    if lyrics and lyrics.strip() != "[Instrumental]":
        entrada += "\n\nLyrics:\n" + lyrics.strip()
    t0 = time.perf_counter()
    # Interactions API de Gemini con Api-Revision para Lyria 3.5
    import urllib.error
    import urllib.request

    url = f"{gs.API_BASE}/interactions"
    body = json.dumps({"model": model_id, "input": entrada}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": clave,
            "Api-Revision": "2026-05-20",
            "User-Agent": gs.USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            crudo = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detalle = exc.read().decode("utf-8", "replace")[:360]
        if "limit: 0" in detalle or "RESOURCE_EXHAUSTED" in detalle:
            raise RuntimeError("Tu cuenta de Google AI Studio no tiene cuota activa para Lyria 3.5 (plan gratuito = 0). Usa el motor local ACE-Step 1.5 (ilimitado y gratis en tu RTX 5060).")
        raise RuntimeError(f"Lyria API HTTP {exc.code}: {detalle}") from None

    audio_b64 = ""
    texto_out = ""

    def _buscar(nodo: Any) -> None:
        nonlocal audio_b64, texto_out
        if isinstance(nodo, dict):
            mime = str(nodo.get("mime_type") or nodo.get("mimeType") or "")
            if (nodo.get("type") == "audio" or mime.startswith("audio/")) and isinstance(nodo.get("data"), str) and len(nodo["data"]) > 200:
                audio_b64 = nodo["data"]
            if nodo.get("type") == "text" and isinstance(nodo.get("text"), str) and len(nodo["text"]) > len(texto_out):
                texto_out = nodo["text"]
            for v in nodo.values():
                _buscar(v)
        elif isinstance(nodo, list):
            for v in nodo:
                _buscar(v)

    _buscar(crudo)
    if not audio_b64:
        raise RuntimeError("Lyria 3.5 no devolvió bloque de audio.")
    datos = base64.b64decode(audio_b64)
    return {
        "bytes": datos,
        "ext": ".mp3",
        "lyrics_out": texto_out,
        "modelo": model_id,
        "duracion_gen_s": round(time.perf_counter() - t0, 2),
    }


# ------------------------------------------------------------------ Persistencia de biblioteca y trabajos

def ignora_audio_base(mensaje: str) -> bool:
    return bool(re.search(
        r"\b(desde cero|sin (?:usar )?(?:(?:el|la|ese|esa) )?(?:audio|base|pista)|ignora (?:el |la )?(?:audio|base)|"
        r"no (?:uses|utilices|tomes|quiero usar) (?:el |la )?(?:audio|base|pista|archivo))\b", _norm(mensaje),
    ))


def pide_audio_guardado(mensaje: str) -> bool:
    n_mensaje = _norm(mensaje)
    menciona_base = bool(
        re.search(r"\b(audio|base|pista|archivo|referencia|mismo|misma|ese|esa|este|esta|anterior|adjunt\w*|subi|mande|envie|pase)\b", n_mensaje)
        and re.search(r"\b(usa\w*|utili[cz]\w*|tom[ae]\w*|basad\w*|partir|conserva|otra|igual|version|crea\w*|genera\w*|haz(?:me)?|hacer\w*|compon\w*|produc\w*)\b", n_mensaje)
    )
    continuacion_corta = len(n_mensaje) <= 56 and bool(re.search(r"\b(otra|igual|misma|version)\b", n_mensaje))
    return not ignora_audio_base(mensaje) and (menciona_base or continuacion_corta)


def _resolver_audio_base_de_sesion(sesion: dict[str, Any], mensaje: str,
                                   adjuntos: list[str]) -> tuple[list[str], bool]:
    ids = [str(x).strip() for x in adjuntos if str(x).strip()]
    bases = [str(x).strip() for x in (sesion.get("audio_base_ids") or []) if str(x).strip()]
    reutilizar = not ids and bool(bases) and pide_audio_guardado(mensaje)
    return (bases if reutilizar else ids), reutilizar

class _GestorMusicaStudio:
    def __init__(self) -> None:
        _asegurar_carpetas()
        self._jobs_lock = threading.Lock()
        self._sesiones_lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}

    def _crear_job(self, tipo: str, descripcion: str) -> dict[str, Any]:
        jid = f"mus-{uuid.uuid4().hex[:10]}"
        job = {
            "id": jid,
            "tipo": tipo,
            "descripcion": descripcion,
            "estado": "en_proceso",
            "fase": "Preparando…",
            "porcentaje": 5,
            "inicio_ts": time.time(),
            "fin_ts": None,
            "resultado": None,
            "error": "",
        }
        with self._jobs_lock:
            self._jobs[jid] = job
            # Conservar últimos 40 jobs en memoria
            if len(self._jobs) > 40:
                viejos = sorted(self._jobs.values(), key=lambda x: x["inicio_ts"])[:-40]
                for v in viejos:
                    self._jobs.pop(v["id"], None)
        return dict(job)

    def _actualizar_job(self, jid: str, **campos: Any) -> None:
        with self._jobs_lock:
            if jid in self._jobs:
                self._jobs[jid].update(campos)

    def obtener_job(self, jid: str) -> dict[str, Any]:
        with self._jobs_lock:
            j = self._jobs.get(str(jid or "").strip())
            if not j:
                raise FileNotFoundError("Trabajo no encontrado.")
            out = dict(j)
            out["transcurrido_s"] = round((out["fin_ts"] or time.time()) - out["inicio_ts"], 1)
            return out

    # ---------------- Estado general
    def estado(self) -> dict[str, Any]:
        _asegurar_carpetas()
        acestep_items = {}
        for nombre in ("acestep-v15-turbo", "acestep-v15-base", "acestep-5Hz-lm-0.6B", "acestep-5Hz-lm-1.7B", "vae", "Qwen3-Embedding-0.6B"):
            p = CKPT_ACESTEP / nombre
            acestep_items[nombre] = p.is_dir() and any(p.glob("*.safetensors"))
        qwen_items = {
            "voice_design": (DIR_QWEN_TTS / "Qwen3-TTS-12Hz-1.7B-VoiceDesign").is_dir() and any((DIR_QWEN_TTS / "Qwen3-TTS-12Hz-1.7B-VoiceDesign").glob("*.safetensors")),
            "voice_clone": (DIR_QWEN_TTS / "Qwen3-TTS-12Hz-0.6B-Base").is_dir() and any((DIR_QWEN_TTS / "Qwen3-TTS-12Hz-0.6B-Base").glob("*.safetensors")),
        }
        demucs_th = list(DIR_DEMUCS.rglob("*.th")) if DIR_DEMUCS.is_dir() else []
        hf_demucs = list((MODELOS_DIR / "hf-cache").glob("hub/models--*HTDemucs*")) if (MODELOS_DIR / "hf-cache").is_dir() else []
        demucs_n = len(demucs_th) + len(hf_demucs)
        try:
            gemini_ok = bool(gs.leer_clave(RAIZ)[0])
        except Exception:
            gemini_ok = False
        return {
            "ok": True,
            "runtime_listo": _WORKER.instalado(),
            "ffmpeg_listo": FFMPEG_BIN.is_file(),
            "acestep_listo": bool(acestep_items["vae"] and acestep_items["Qwen3-Embedding-0.6B"] and (acestep_items["acestep-v15-turbo"] or acestep_items["acestep-v15-base"])),
            "acestep_base_listo": bool(acestep_items["acestep-v15-base"]),
            "qwen_tts_listo": bool(qwen_items["voice_design"] or qwen_items["voice_clone"]),
            "demucs_listo": demucs_n > 0,
            "lyria_disponible": gemini_ok,
            "modelos": {"acestep": acestep_items, "qwen_tts": qwen_items, "demucs_archivos": demucs_n},
            "presets": ESTILOS_PRESETS,
            "sesiones": self.listar_sesiones(),
            "canciones": self.listar_canciones()[:40],
            "voces": self.listar_voces(),
            "uploads": self.listar_uploads()[:40],
            "memoria": self.obtener_memoria(),
        }

    # ---------------- Memoria Musical de Morlet
    def obtener_memoria(self) -> dict[str, Any]:
        mem = _cargar_memoria_musical()
        res = _resumen_memoria(mem)
        res["total_voces_ia"] = len(self.listar_voces())
        return res

    def actualizar_memoria(self, payload: dict[str, Any]) -> dict[str, Any]:
        accion = str(payload.get("accion") or "agregar").strip().lower()
        if accion == "limpiar":
            mem = _memoria_vacia()
            _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem)
            return {"ok": True, "memoria": self.obtener_memoria(), "mensaje": "Memoria musical reiniciada."}
        if accion == "reconstruir":
            try:
                ARCHIVO_MEMORIA_MUSICAL.unlink(missing_ok=True)
            except OSError:
                pass
            return {"ok": True, "memoria": self.obtener_memoria(), "mensaje": "Memoria musical reconstruida desde tus canciones y sesiones."}
        mem = _cargar_memoria_musical()
        texto = " ".join(
            str(payload.get(k) or "").strip()
            for k in ("texto", "estilo", "instrumento", "tema", "nota")
            if str(payload.get(k) or "").strip()
        )
        nota = str(payload.get("nota") or "").strip()
        if not texto and not nota:
            raise ValueError("Envía una nota, estilo, instrumento o tema para recordar.")
        _registrar_en_memoria_dict(
            mem,
            texto=texto,
            preset_id=str(payload.get("preset_id") or "").strip() or None,
            bpm=int(payload["bpm"]) if payload.get("bpm") else None,
            nota_gusto=nota or texto[:120],
        )
        _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem)
        return {"ok": True, "memoria": self.obtener_memoria(), "mensaje": "Guardado en tu Memoria Musical."}

    # ---------------- Sesiones de chat musical
    def listar_sesiones(self) -> list[dict[str, Any]]:
        _asegurar_carpetas()
        items = []
        for f in sorted(CARPETA_SESIONES.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            d = _leer_json(f)
            if isinstance(d, dict) and d.get("id"):
                items.append({
                    "id": d["id"],
                    "titulo": d.get("titulo") or "Nueva sesión musical",
                    "actualizado": d.get("actualizado") or 0,
                    "mensajes_n": len(d.get("mensajes") or []),
                    "pista_activa_id": d.get("pista_activa_id") or "",
                })
        return items

    def obtener_sesion(self, sid: str) -> dict[str, Any]:
        _asegurar_carpetas()
        if not sid or not _SAFE_ID.match(sid):
            return self.crear_sesion("Nueva sesión musical")
        p = CARPETA_SESIONES / f"{sid}.json"
        d = _leer_json(p)
        if isinstance(d, dict) and d.get("id"):
            return d
        return self.crear_sesion("Nueva sesión musical")

    def crear_sesion(self, titulo: str = "Nueva sesión musical") -> dict[str, Any]:
        _asegurar_carpetas()
        sid = f"ses-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        sesion = {
            "id": sid,
            "titulo": str(titulo or "Nueva sesión musical").strip()[:80],
            "creado": time.time(),
            "actualizado": time.time(),
            "pista_activa_id": "",
            "voz_activa_id": "",
            "conversacion_id": "",
            "audio_base_ids": [],
            "audio_base_nombres": [],
            "sugerencias": [
                "🎲 Sorpréndeme con una canción usando mi memoria",
                "Crea un reggaetón acústico melódico en español",
                "Haz un corrido tumbado sobre salir adelante",
                "Crea una cumbia norteña con acordeón alegre",
            ],
            "mensajes": [],
        }
        _escribir_json(CARPETA_SESIONES / f"{sid}.json", sesion)
        return sesion

    def obtener_o_crear_sesion_conversacion(self, conversacion_id: str, titulo: str = "Sesión desde Trabajo") -> dict[str, Any]:
        """Vincula una conversación de Matick con una sesión musical persistente."""
        cid = str(conversacion_id or "").strip()[:128]
        if not cid:
            return self.crear_sesion(titulo)
        _asegurar_carpetas()
        with self._sesiones_lock:
            for archivo in CARPETA_SESIONES.glob("*.json"):
                sesion = _leer_json(archivo)
                if isinstance(sesion, dict) and sesion.get("conversacion_id") == cid:
                    return sesion
            sesion = self.crear_sesion(titulo)
            sesion["conversacion_id"] = cid
            self._guardar_sesion(sesion)
            return sesion

    def _guardar_sesion(self, sesion: dict[str, Any]) -> None:
        sesion["actualizado"] = time.time()
        with self._sesiones_lock:
            _escribir_json(CARPETA_SESIONES / f"{sesion['id']}.json", sesion)

    def recordar_adjuntos_chat(self, conversacion_id: str, adjuntos_ids: list[str]) -> None:
        with self._sesiones_lock:
            sesion = self.obtener_o_crear_sesion_conversacion(conversacion_id)
            sesion["ultimos_adjuntos_audio"] = list(adjuntos_ids)
            self._guardar_sesion(sesion)

    # ---------------- Canciones
    def listar_canciones(self) -> list[dict[str, Any]]:
        _asegurar_carpetas()
        out = []
        for f in sorted(CARPETA_CANCIONES.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            d = _leer_json(f)
            if not (isinstance(d, dict) and d.get("id") and d.get("url_audio")):
                continue
            p_mp3 = Path(str(d.get("ruta_mp3") or d.get("ruta_wav") or ""))
            if p_mp3.is_file() and p_mp3.stat().st_size > 1024:
                out.append(d)
        return out

    def obtener_cancion(self, cid: str) -> dict[str, Any]:
        if not cid or not _SAFE_ID.match(cid):
            raise ValueError("ID de canción inválido.")
        d = _leer_json(CARPETA_CANCIONES / f"{cid}.json")
        if not isinstance(d, dict):
            raise FileNotFoundError("Canción no encontrada.")
        return d

    def _registrar_cancion(
        self,
        *,
        archivo_src: Path,
        titulo: str,
        estilo_es: str,
        caption: str,
        lyrics: str,
        bpm: int | None,
        keyscale: str,
        idioma: str,
        motor: str,
        task_type: str,
        seed: Any = None,
        stems: list[dict[str, Any]] | None = None,
        voz_usada: str = "",
        origen_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        _asegurar_carpetas()
        cid = f"song-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:5]}"
        slug = _slug(titulo, "cancion")
        wav_name = f"{cid}-{slug}.wav"
        wav_dst = CARPETA_CANCIONES / wav_name
        mp3_name = f"{cid}-{slug}.mp3"
        mp3_dst = CARPETA_CANCIONES / mp3_name

        # Mastering de estudio (EQ + compresión suave + loudnorm -12.5 LUFS + MP3 320 kbps 48 kHz)
        wav_dst, mp3_dst = _masterizar_audio_estudio(
            archivo_src, wav_dst, mp3_dst, titulo=titulo, estilo=estilo_es, bitrate="320k",
        )

        cover_name = f"{cid}-cover.svg"
        generar_portada_svg(titulo, estilo_es, cid, CARPETA_CANCIONES / cover_name)
        dur = _duracion_ffmpeg(mp3_dst) or _duracion_ffmpeg(wav_dst)

        # Copia automática del MP3 masterizado con nombre legible a «C:\IA\Matick Studio LM\Descargas +\Musica»
        ruta_descarga = ""
        try:
            dst_desc = guardar_en_descargas_musica(mp3_dst, titulo, cid)
            ruta_descarga = str(dst_desc)
        except OSError:
            ruta_descarga = ""

        meta = {
            "id": cid,
            "titulo": titulo,
            "estilo": estilo_es,
            "caption": caption,
            "lyrics": lyrics,
            "bpm": bpm,
            "keyscale": keyscale,
            "idioma": idioma,
            "motor": motor,
            "task_type": task_type,
            "seed": seed,
            "duracion_s": dur,
            "creado": time.time(),
            "archivo_wav": wav_dst.name,
            "archivo_mp3": mp3_dst.name,
            "ruta_wav": str(wav_dst),
            "ruta_mp3": str(mp3_dst),
            "ruta_descargas": ruta_descarga,
            "url_audio": _url_archivo("canciones", mp3_dst.name),
            "url_wav": _url_archivo("canciones", wav_dst.name),
            "url_portada": _url_archivo("canciones", cover_name),
            "voz_usada": voz_usada,
            "origen_ids": origen_ids or [],
            "stems": stems or [],
        }
        _escribir_json(CARPETA_CANCIONES / f"{cid}.json", meta)
        return meta

    # ---------------- Voces IA
    def listar_voces(self) -> list[dict[str, Any]]:
        _asegurar_carpetas()
        out = []
        for f in sorted(CARPETA_VOCES.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            d = _leer_json(f)
            if isinstance(d, dict) and d.get("id"):
                out.append(d)
        return out

    def obtener_voz(self, vid: str) -> dict[str, Any]:
        if not vid or not _SAFE_ID.match(vid):
            raise ValueError("ID de voz inválido.")
        d = _leer_json(CARPETA_VOCES / f"{vid}.json")
        if not isinstance(d, dict):
            raise FileNotFoundError("Voz IA no encontrada.")
        return d

    def borrar_voz(self, vid: str) -> dict[str, Any]:
        v = self.obtener_voz(vid)
        for k in ("archivo_wav", "archivo_mp3"):
            fn = v.get(k)
            if fn:
                try:
                    (CARPETA_VOCES / fn).unlink(missing_ok=True)
                except OSError:
                    pass
        (CARPETA_VOCES / f"{vid}.json").unlink(missing_ok=True)
        return {"ok": True, "id": vid}

    # ---------------- Uploads / Stems adjuntos
    def listar_uploads(self) -> list[dict[str, Any]]:
        _asegurar_carpetas()
        out = []
        for f in sorted(CARPETA_UPLOADS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            d = _leer_json(f)
            if isinstance(d, dict) and d.get("id"):
                out.append(d)
        return out

    def guardar_upload_stream(self, nombre_orig: str, rfile: Any, size: int) -> dict[str, Any]:
        _asegurar_carpetas()
        if size < 1 or size > MAX_UPLOAD_BYTES:
            raise ValueError(f"El archivo debe medir entre 1 B y {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        base = Path(str(nombre_orig or "audio.wav")).name
        ext = Path(base).suffix.lower()
        uid = f"up-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:5]}"
        fname = f"{uid}-{_slug(Path(base).stem, 'audio')}{ext if ext in _EXT_AUDIO_VALIDAS else '.audio'}"
        destino = CARPETA_UPLOADS / fname
        restante = size
        with destino.open("wb") as fh:
            while restante > 0:
                chunk = rfile.read(min(262144, restante))
                if not chunk:
                    break
                fh.write(chunk)
                restante -= len(chunk)
        if restante:
            destino.unlink(missing_ok=True)
            raise ValueError("No pude leer completo el archivo de audio adjunto.")
        from . import adjuntos as adjuntos_mod
        if not adjuntos_mod.tiene_pista_audio(destino):
            destino.unlink(missing_ok=True)
            raise ValueError(f"FFprobe no encontró una pista de audio en {base}.")
        dur = _duracion_ffmpeg(destino)
        meta = {
            "id": uid,
            "nombre": base,
            "archivo": fname,
            "ruta": str(destino),
            "url": _url_archivo("uploads", fname),
            "tamano": destino.stat().st_size,
            "duracion_s": dur,
            "creado": time.time(),
        }
        _escribir_json(CARPETA_UPLOADS / f"{uid}.json", meta)
        try:
            mem = _cargar_memoria_musical()
            if _extraer_rasgos_musicales(base)["instrumentos"] or _extraer_rasgos_musicales(base)["preset_id"]:
                _registrar_en_memoria_dict(mem, texto=base)
                _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem)
        except Exception:
            pass
        return meta

    def guardar_upload_desde_adjunto(self, nombre_orig: str, ruta_orig: str | Path) -> dict[str, Any]:
        """Copia un audio del chat a la biblioteca musical para poder reutilizarlo."""
        fuente = Path(ruta_orig).expanduser().resolve()
        if not fuente.is_file():
            raise FileNotFoundError("No encontré el archivo de audio adjunto.")
        try:
            fuente.relative_to(RAIZ.resolve())
        except ValueError as exc:
            raise ValueError("El audio debe venir de un adjunto local de Matick.") from exc
        size = fuente.stat().st_size
        with fuente.open("rb") as archivo:
            return self.guardar_upload_stream(nombre_orig or fuente.name, archivo, size)

    def resolver_ruta_referencia(self, ref_id: str) -> Path | None:
        """Resuelve un ID de upload, canción, voz o stem a su Path físico seguro."""
        if not ref_id:
            return None
        s = str(ref_id).strip()
        if _SAFE_ID.match(s):
            for carpeta, clave in (
                (CARPETA_UPLOADS, "ruta"),
                (CARPETA_CANCIONES, "ruta_wav"),
                (CARPETA_VOCES, "ruta_wav"),
            ):
                d = _leer_json(carpeta / f"{s}.json")
                if isinstance(d, dict) and d.get(clave):
                    p = Path(d[clave])
                    if p.is_file():
                        return p
            # Buscar stem por ruta relativa dentro de CARPETA_STEMS
            for p in CARPETA_STEMS.rglob(s):
                if p.is_file():
                    return p
        # Si es ruta directa dentro de CARPETA_MUSICA o RAIZ
        p_raw = Path(s)
        if p_raw.is_file():
            try:
                p_res = p_raw.resolve()
                if p_res.is_relative_to(RAIZ):
                    return p_res
            except OSError:
                pass
        return None

    def resolver_archivo_http(self, tipo: str, nombre: str) -> tuple[Path, str]:
        mapa = {
            "canciones": CARPETA_CANCIONES,
            "voces": CARPETA_VOCES,
            "uploads": CARPETA_UPLOADS,
            "stems": CARPETA_STEMS,
        }
        base = mapa.get(str(tipo or "").strip().lower())
        if base is None:
            raise ValueError("Tipo de archivo musical inválido.")
        # Permitir subcarpeta de un nivel solo para stems (ej. song-xxx/demucs_drums.wav)
        limpio = str(nombre or "").replace("\\", "/").strip("/")
        if not limpio or ".." in limpio.split("/"):
            raise ValueError("Nombre de archivo inválido.")
        ruta = (base / limpio).resolve()
        if not ruta.is_relative_to(base.resolve()) or not ruta.is_file():
            raise FileNotFoundError("Archivo de audio no encontrado.")
        mime = _MIME_AUDIO.get(ruta.suffix.lower(), "application/octet-stream")
        return ruta, mime

    # ---------------- Operaciones principales (síncronas y asíncronas con jobs)

    def lanzar_chat(self, server: Any, payload: dict[str, Any], *, esperar: bool = False,
                    on_progreso: Any = None) -> dict[str, Any]:
        """Flujo completo conversacional estilo Google Flow Music."""
        mensaje = str(payload.get("mensaje") or payload.get("prompt") or "").strip()
        if not mensaje and not payload.get("lyrics"):
            raise ValueError("Escribe qué canción, voz o cambio quieres crear.")
        sesion_id = str(payload.get("sesion_id") or "").strip()
        conversacion_id = str(payload.get("conversacion_id") or "").strip()[:128]
        sesion = (
            self.obtener_sesion(sesion_id) if sesion_id else
            self.obtener_o_crear_sesion_conversacion(conversacion_id, mensaje[:48] or "Sesión musical") if conversacion_id else
            self.crear_sesion(mensaje[:48] or "Sesión musical")
        )
        if conversacion_id and not sesion.get("conversacion_id"):
            sesion["conversacion_id"] = conversacion_id
        adjunto_ids, reutilizar_audio_base = _resolver_audio_base_de_sesion(
            sesion, mensaje, payload.get("adjuntos") or [],
        )
        payload["audio_base_reutilizado"] = reutilizar_audio_base
        pista_activa_id = str(payload.get("pista_activa_id") or sesion.get("pista_activa_id") or "").strip()
        voz_id = str(payload.get("voz_id") or sesion.get("voz_activa_id") or "").strip()

        # Guardar turno del usuario en la sesión de inmediato
        adjuntos_meta = []
        for aid in adjunto_ids:
            p_ref = self.resolver_ruta_referencia(aid)
            if not p_ref:
                raise FileNotFoundError("No encontré el audio base «%s» guardado en la sesión musical." % aid)
            adj_json = _leer_json(CARPETA_UPLOADS / f"{aid}.json")
            adjuntos_meta.append({
                "id": aid,
                "nombre": (adj_json or {}).get("nombre") or p_ref.name,
                "duracion_s": (adj_json or {}).get("duracion_s") or _duracion_ffmpeg(p_ref),
                "ruta": str(p_ref),
            })

        if adjuntos_meta and payload.get("guardar_audio_como_base", True):
            sesion["audio_base_ids"] = [a["id"] for a in adjuntos_meta]
            sesion["audio_base_nombres"] = [a["nombre"] for a in adjuntos_meta]
            sesion["audio_base_actualizado"] = time.time()
            if payload.get("adjuntos_chat_origen"):
                sesion["audio_base_adjuntos_chat"] = list(payload["adjuntos_chat_origen"])
                sesion["ultimos_adjuntos_audio"] = list(payload["adjuntos_chat_origen"])

        sesion["mensajes"].append({
            "id": f"m-{uuid.uuid4().hex[:8]}",
            "rol": "user",
            "texto": mensaje,
            "adjuntos": [{k: v for k, v in a.items() if k != "ruta"} for a in adjuntos_meta],
            "audio_base_reutilizado": reutilizar_audio_base,
            "ts": time.time(),
        })
        if len(sesion["mensajes"]) == 1 and sesion.get("titulo") in ("Nueva sesión musical", ""):
            sesion["titulo"] = (mensaje[:52] or "Nueva canción").strip()
        self._guardar_sesion(sesion)

        job = self._crear_job("chat", mensaje[:80])

        def _ejecutar() -> None:
            try:
                if callable(on_progreso):
                    on_progreso("Preparando la solicitud musical", 10)
                pista_activa = None
                if pista_activa_id:
                    try:
                        pista_activa = self.obtener_cancion(pista_activa_id)
                    except Exception:
                        pista_activa = None
                voz_activa = None
                if voz_id:
                    try:
                        voz_activa = self.obtener_voz(voz_id)
                    except Exception:
                        voz_activa = None

                # Caso 1: ajuste de volumen de stems sobre la pista activa ("Sube el volumen del acordeón")
                ajustes_db = _detectar_ajuste_mezcla(mensaje)
                if ajustes_db and pista_activa and not adjuntos_meta:
                    self._actualizar_job(job["id"], fase="Ajustando mezcla de stems…", porcentaje=20)
                    stems = pista_activa.get("stems") or []
                    if not stems:
                        self._actualizar_job(job["id"], fase="Separando stems con Demucs para ajustar volumen…", porcentaje=25)
                        sep = self._ejecutar_separacion(pista_activa["ruta_wav"], "htdemucs_6s", pista_activa["id"], job["id"])
                        stems = sep["stems"]
                        pista_activa["stems"] = stems
                        _escribir_json(CARPETA_CANCIONES / f"{pista_activa['id']}.json", pista_activa)
                    entradas = []
                    for st in stems:
                        entradas.append({
                            "ruta": st["ruta"],
                            "nombre": st["nombre"],
                            "db": ajustes_db.get(st["nombre"], 0.0),
                            "mute": ajustes_db.get(st["nombre"], 0.0) <= -35.0,
                        })
                    tmp_mix = CARPETA_CANCIONES / f"mix-{uuid.uuid4().hex[:8]}.wav"
                    combinar_stems_ffmpeg(entradas, tmp_mix)
                    desc_cambios = ", ".join(f"{k} {v:+.1f} dB" for k, v in ajustes_db.items())
                    nueva = self._registrar_cancion(
                        archivo_src=tmp_mix,
                        titulo=f"{pista_activa['titulo']} (Mix)",
                        estilo_es=f"{pista_activa.get('estilo') or 'Mix'} · {desc_cambios}",
                        caption=pista_activa.get("caption") or "",
                        lyrics=pista_activa.get("lyrics") or "",
                        bpm=pista_activa.get("bpm"),
                        keyscale=pista_activa.get("keyscale") or "",
                        idioma=pista_activa.get("idioma") or "es",
                        motor="FFmpeg Stem Mixer",
                        task_type="mix",
                        stems=stems,
                        origen_ids=[pista_activa["id"]],
                    )
                    tmp_mix.unlink(missing_ok=True)
                    sesion_act = self.obtener_sesion(sesion["id"])
                    sesion_act["pista_activa_id"] = nueva["id"]
                    sesion_act["mensajes"].append({
                        "id": f"m-{uuid.uuid4().hex[:8]}",
                        "rol": "assistant",
                        "texto": f"¡Listo! Ajusté la mezcla ({desc_cambios}) sobre los stems reales de «{pista_activa['titulo']}». Escucha la nueva versión.",
                        "canciones": [nueva],
                        "sugerencias": ["Sube un poco más la voz", "Baja la batería", "Haz un remix reggaetón"],
                        "ts": time.time(),
                    })
                    self._guardar_sesion(sesion_act)
                    try:
                        mem = _cargar_memoria_musical()
                        subidos = [k for k, v in ajustes_db.items() if v > 0]
                        if subidos:
                            _registrar_en_memoria_dict(mem, texto=f"{mensaje} {' '.join(subidos)}", nota_gusto=f"Le gusta subir: {', '.join(subidos)}")
                            _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem)
                    except Exception:
                        pass
                    self._actualizar_job(job["id"], estado="listo", fase="Mezcla terminada", porcentaje=100, fin_ts=time.time(),
                                         resultado={"sesion": sesion_act, "canciones": [nueva]})
                    return

                # Caso 2: generación / cover / lego / complete musical completa
                self._actualizar_job(job["id"], fase="El Productor IA consulta tu Memoria Musical y escribe la letra…", porcentaje=12)
                mem_actual = _cargar_memoria_musical()
                voces_disp = self.listar_voces()
                plan = _planificar_con_llm(
                    server,
                    mensaje,
                    pista_activa=pista_activa,
                    adjuntos_nombres=[a["nombre"] for a in adjuntos_meta],
                    voz_activa=voz_activa,
                    opciones=payload,
                    memoria=mem_actual,
                    voces_disponibles=voces_disp,
                    on_progreso=on_progreso,
                )
                if voz_activa is None and isinstance(plan.get("voz_auto"), dict):
                    voz_activa = plan["voz_auto"]

                # Preparar audio base si hay adjuntos (stems como demucs_drums + demucs_bass) o si pide remix de pista activa
                src_audio_path: Path | None = None
                tmp_guia: Path | None = None
                bpm_detectado: int | None = None
                key_detectada = ""
                dur_guia = 0.0

                if adjuntos_meta:
                    if len(adjuntos_meta) == 1:
                        src_audio_path = Path(adjuntos_meta[0]["ruta"])
                    else:
                        self._actualizar_job(job["id"], fase="Mezclando tus stems adjuntos en pista guía…", porcentaje=20)
                        tmp_guia = CARPETA_UPLOADS / f"guia-{uuid.uuid4().hex[:8]}.wav"
                        combinar_stems_ffmpeg([{"ruta": a["ruta"], "nombre": a["nombre"], "db": 0.0} for a in adjuntos_meta], tmp_guia)
                        src_audio_path = tmp_guia
                    try:
                        if callable(on_progreso):
                            on_progreso("Analizando el ritmo y la tonalidad del audio base", 20)
                        an = _WORKER.llamar("analizar_audio", {"ruta": str(src_audio_path)}, timeout=60.0)["resultado"]
                        bpm_detectado = an.get("bpm")
                        key_detectada = str(an.get("tonalidad") or "")
                        dur_guia = float(an.get("duracion_s") or 0.0)
                    except Exception:
                        pass
                elif pista_activa and str(payload.get("task_type") or "").lower() in {"cover", "lego", "complete", "repaint"}:
                    src_audio_path = Path(pista_activa["ruta_wav"])

                task_type = str(payload.get("task_type") or "auto").strip().lower()
                if task_type == "auto":
                    if src_audio_path is not None:
                        task_type = "cover"
                    else:
                        task_type = "text2music"

                # Si la voz IA está seleccionada, decidir cómo inyectarla:
                # - timbre (por defecto): reference_audio en ACE-Step 1.5
                # - complete: usa la voz IA como src_audio y ACE-Step Base compone toda la música alrededor
                # - superponer: mezcla la pista vocal IA encima al final con FFmpeg
                modo_voz = str(payload.get("modo_voz") or "timbre").strip().lower()
                reference_audio_path: Path | None = None
                if voz_activa and Path(str(voz_activa.get("ruta_wav") or "")).is_file():
                    if modo_voz == "complete" and src_audio_path is None:
                        src_audio_path = Path(voz_activa["ruta_wav"])
                        task_type = "complete"
                    else:
                        reference_audio_path = Path(voz_activa["ruta_wav"])

                motor = str(payload.get("motor") or "acestep").strip().lower()
                canciones_creadas: list[dict[str, Any]] = []

                if motor in {"lyria-3.5", "lyria-3-clip"}:
                    self._actualizar_job(job["id"], fase=f"Generando canción con Google {motor}…", porcentaje=45)
                    prompt_lyria = f"{plan['caption']}. BPM: {plan['bpm']}. Language: {plan['idioma']}."
                    res_l = _generar_con_lyria(prompt_lyria, plan["lyrics"], modelo=motor)
                    tmp_l = CARPETA_CANCIONES / f"lyria-{uuid.uuid4().hex[:8]}.mp3"
                    tmp_l.write_bytes(res_l["bytes"])
                    cancion = self._registrar_cancion(
                        archivo_src=tmp_l,
                        titulo=plan["titulo"],
                        estilo_es=plan["estilo_es"],
                        caption=plan["caption"],
                        lyrics=res_l.get("lyrics_out") or plan["lyrics"],
                        bpm=plan["bpm"],
                        keyscale=plan["keyscale"],
                        idioma=plan["idioma"],
                        motor=res_l["modelo"],
                        task_type="lyria",
                    )
                    tmp_l.unlink(missing_ok=True)
                    canciones_creadas.append(cancion)
                else:
                    duracion = float(payload.get("duration") or (dur_guia if dur_guia >= 15 else 60))
                    duracion = max(15.0, min(240.0, duracion))
                    variaciones = max(1, min(2, int(payload.get("variaciones") or 1)))
                    bpm_final = int(payload.get("bpm") or bpm_detectado or plan["bpm"])
                    key_final = str(payload.get("keyscale") or key_detectada or plan["keyscale"] or "")
                    cover_strength = float(payload.get("audio_cover_strength") if payload.get("audio_cover_strength") is not None else 0.85)
                    modelo_dit = str(payload.get("modelo_dit") or "auto")
                    track_name = str(payload.get("track_name") or ("vocals" if task_type == "lego" else ""))
                    track_classes = str(payload.get("track_classes") or ("drums, bass, guitar, keyboard, strings" if task_type == "complete" else ""))

                    def _cb_prog(fase: str, pct: int) -> None:
                        self._actualizar_job(job["id"], fase=fase, porcentaje=pct)
                        if callable(on_progreso):
                            on_progreso(fase, pct)

                    resp_w = _WORKER.llamar(
                        "generar_cancion",
                        {
                            "task_type": task_type,
                            "caption": plan["caption"],
                            "lyrics": plan["lyrics"],
                            "instrumental": plan["instrumental"],
                            "vocal_language": plan["idioma"],
                            "bpm": bpm_final,
                            "keyscale": key_final,
                            "duration": duracion,
                            "batch_size": variaciones,
                            "src_audio": str(src_audio_path) if src_audio_path else None,
                            "reference_audio": str(reference_audio_path) if reference_audio_path else None,
                            "audio_cover_strength": cover_strength,
                            "modelo_dit": modelo_dit,
                            "track_name": track_name,
                            "track_classes": track_classes,
                            "repainting_start": float(payload.get("repainting_start") or 0.0),
                            "repainting_end": float(payload.get("repainting_end") if payload.get("repainting_end") is not None else -1.0),
                            "thinking": bool(payload.get("thinking", True)),
                            "seed": int(payload.get("seed") if payload.get("seed") is not None else -1),
                            "save_dir": str(CARPETA_CANCIONES / "_tmp"),
                            "audio_format": "wav",
                        },
                        timeout=900.0,
                        on_progreso=_cb_prog,
                    )
                    res_gen = resp_w["resultado"]
                    for idx, au in enumerate(res_gen["audios"]):
                        src_out = Path(au["ruta"])
                        # Si pidió superponer tag/intro de Voz IA encima de la canción generada
                        if modo_voz == "superponer" and voz_activa and Path(str(voz_activa.get("ruta_wav") or "")).is_file():
                            mezclado = src_out.with_name(f"vozmix-{uuid.uuid4().hex[:6]}.wav")
                            combinar_stems_ffmpeg(
                                [
                                    {"ruta": str(src_out), "nombre": "base", "db": -1.0},
                                    {"ruta": str(voz_activa["ruta_wav"]), "nombre": "voz_ia", "db": 2.5, "inicio_s": 1.0, "es_voz": True},
                                ],
                                mezclado,
                                reverb_vocal=True,
                            )
                            src_out.unlink(missing_ok=True)
                            src_out = mezclado
                        suf = "" if len(res_gen["audios"]) == 1 else f" (Opción {idx + 1})"
                        c = self._registrar_cancion(
                            archivo_src=src_out,
                            titulo=f"{plan['titulo']}{suf}",
                            estilo_es=plan['estilo_es'] if "bpm" in plan['estilo_es'].lower() else f"{plan['estilo_es']} · {bpm_final} BPM",
                            caption=plan["caption"],
                            lyrics=plan["lyrics"],
                            bpm=bpm_final,
                            keyscale=key_final,
                            idioma=plan["idioma"],
                            motor="ACE-Step 1.5 (%s · %s)" % (res_gen["modelo_dit"], (res_gen.get("dispositivo") or "local").upper()),
                            task_type=task_type,
                            seed=au.get("seed"),
                            voz_usada=str(voz_activa.get("nombre") or "") if voz_activa else "",
                            origen_ids=adjunto_ids,
                        )
                        try:
                            src_out.unlink(missing_ok=True)
                        except OSError:
                            pass
                        canciones_creadas.append(c)

                if tmp_guia:
                    tmp_guia.unlink(missing_ok=True)

                # Actualizar Memoria Musical automáticamente con el nuevo gusto/canción creada
                try:
                    mem_upd = _cargar_memoria_musical()
                    _registrar_en_memoria_dict(
                        mem_upd,
                        texto=f"{mensaje} {plan['estilo_es']} {plan['caption']} {' '.join(a['nombre'] for a in adjuntos_meta)}",
                        preset_id=plan.get("preset_id"),
                        titulo=plan["titulo"],
                        bpm=plan["bpm"],
                        idioma=plan["idioma"],
                        voz_id=str(voz_activa.get("id") or "") if voz_activa else "",
                        voz_nombre=str(voz_activa.get("nombre") or "") if voz_activa else "",
                    )
                    _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem_upd)
                except Exception:
                    pass

                # Guardar respuesta del Productor IA en la sesión
                sesion_act = self.obtener_sesion(sesion["id"])
                if canciones_creadas:
                    sesion_act["pista_activa_id"] = canciones_creadas[0]["id"]
                sesion_act["sugerencias"] = plan["sugerencias"]
                sesion_act["mensajes"].append({
                    "id": f"m-{uuid.uuid4().hex[:8]}",
                    "rol": "assistant",
                    "texto": plan["respuesta"],
                    "plan": {
                        "titulo": plan["titulo"],
                        "estilo": plan["estilo_es"],
                        "caption": plan["caption"],
                        "lyrics": plan["lyrics"],
                        "bpm": plan["bpm"],
                        "idioma": plan["idioma"],
                        "task_type": task_type,
                    },
                    "canciones": canciones_creadas,
                    "sugerencias": plan["sugerencias"],
                    "ts": time.time(),
                })
                self._guardar_sesion(sesion_act)
                self._actualizar_job(
                    job["id"],
                    estado="listo",
                    fase="Canción lista",
                    porcentaje=100,
                    fin_ts=time.time(),
                    resultado={"sesion": sesion_act, "canciones": canciones_creadas},
                )
            except Exception as exc:
                self._actualizar_job(job["id"], estado="error", fase="Error", error=str(exc)[:500], fin_ts=time.time())

        def ejecutar_protegido() -> None:
            with proteger_modelo_local(getattr(server, "local", None)):
                _ejecutar()

        hilo = threading.Thread(target=ejecutar_protegido, daemon=True, name=f"musica-job-{job['id']}")
        hilo.start()
        if esperar:
            # El worker tiene su propio plazo por operación y siempre publica el estado final antes del retorno.
            hilo.join()
            return self.obtener_job(job["id"])
        return {"ok": True, "job": job, "sesion_id": sesion["id"]}

    def _ejecutar_separacion(self, ruta_audio: str, modelo: str, prefijo_id: str, jid: str) -> dict[str, Any]:
        carpeta = CARPETA_STEMS / prefijo_id
        def _cb(fase: str, pct: int) -> None:
            self._actualizar_job(jid, fase=fase, porcentaje=pct)
        res = _WORKER.llamar(
            "separar_stems",
            {"ruta": ruta_audio, "modelo": modelo, "salida_dir": str(carpeta)},
            timeout=360.0,
            on_progreso=_cb,
        )["resultado"]
        stems_web = []
        for s in res["stems"]:
            stems_web.append({
                "nombre": s["nombre"],
                "archivo": s["archivo"],
                "ruta": s["ruta"],
                "url": _url_archivo("stems", f"{prefijo_id}/{s['archivo']}"),
                "duracion_s": s["duracion_s"],
                "activo": s["activo"],
            })
        return {"modelo": res["modelo"], "stems": stems_web, "carpeta": str(carpeta), "duracion_proc_s": res["duracion_proc_s"]}

    def lanzar_separacion(self, payload: dict[str, Any], *, esperar: bool = False) -> dict[str, Any]:
        ref = str(payload.get("cancion_id") or payload.get("upload_id") or payload.get("ruta") or "").strip()
        ruta = self.resolver_ruta_referencia(ref)
        if not ruta:
            raise FileNotFoundError("Indica una canción o archivo de audio válido para separar stems.")
        modelo = str(payload.get("modelo") or "htdemucs_6s").strip()
        prefijo = _slug(ref, f"stems-{int(time.time())}")
        job = self._crear_job("stems", f"Separar stems de {ruta.name}")

        def _ejecutar() -> None:
            try:
                res = self._ejecutar_separacion(str(ruta), modelo, prefijo, job["id"])
                # Si corresponde a una canción de la biblioteca, guardar los stems en su JSON
                if payload.get("cancion_id") and _SAFE_ID.match(str(payload["cancion_id"])):
                    p_meta = CARPETA_CANCIONES / f"{payload['cancion_id']}.json"
                    meta = _leer_json(p_meta)
                    if isinstance(meta, dict):
                        meta["stems"] = res["stems"]
                        _escribir_json(p_meta, meta)
                self._actualizar_job(job["id"], estado="listo", fase="Stems listos", porcentaje=100, fin_ts=time.time(), resultado=res)
            except Exception as exc:
                self._actualizar_job(job["id"], estado="error", fase="Error", error=str(exc)[:500], fin_ts=time.time())

        hilo = threading.Thread(target=_ejecutar, daemon=True, name=f"musica-stems-{job['id']}")
        hilo.start()
        if esperar:
            hilo.join(timeout=380.0)
            return self.obtener_job(job["id"])
        return {"ok": True, "job": job}

    def lanzar_crear_voz(self, payload: dict[str, Any], *, esperar: bool = False) -> dict[str, Any]:
        """Crea o clona una Voz IA real con Qwen3-TTS y la guarda en la Biblioteca de Voces."""
        modo = str(payload.get("modo") or "disenar").strip().lower()
        nombre = str(payload.get("nombre") or "Voz IA").strip()[:60]
        texto = str(payload.get("texto") or "").strip()
        if not texto:
            raise ValueError("Escribe el texto de muestra o frase que dirá la voz IA.")
        descripcion = str(payload.get("descripcion") or payload.get("descripcion_voz") or "").strip()
        idioma = str(payload.get("idioma") or "es").strip().lower()
        ref_id = str(payload.get("ref_audio_id") or payload.get("ref_audio") or "").strip()
        ref_text = str(payload.get("ref_text") or "").strip()
        ref_path = self.resolver_ruta_referencia(ref_id) if ref_id else None
        if modo == "clonar" and not ref_path:
            raise ValueError("Para clonar una voz necesitas adjuntar o seleccionar un audio de referencia (3–15 s).")

        job = self._crear_job("voz", f"Crear voz IA: {nombre}")

        def _ejecutar() -> None:
            try:
                vid = f"voz-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:5]}"
                wav_name = f"{vid}-{_slug(nombre, 'voz')}.wav"
                wav_path = CARPETA_VOCES / wav_name

                def _cb(fase: str, pct: int) -> None:
                    self._actualizar_job(job["id"], fase=fase, porcentaje=pct)

                res = _WORKER.llamar(
                    "crear_voz",
                    {
                        "modo": modo,
                        "texto": texto,
                        "descripcion_voz": descripcion,
                        "idioma": idioma,
                        "ref_audio": str(ref_path) if ref_path else None,
                        "ref_text": ref_text,
                        "salida": str(wav_path),
                    },
                    timeout=360.0,
                    on_progreso=_cb,
                )["resultado"]

                mp3_path = _convertir_mp3(wav_path, CARPETA_VOCES / f"{vid}-{_slug(nombre, 'voz')}.mp3")
                voz_meta = {
                    "id": vid,
                    "nombre": nombre,
                    "modo": modo,
                    "descripcion": descripcion or ("Voz clonada desde referencia" if modo == "clonar" else "Voz diseñada por IA"),
                    "texto_muestra": texto[:400],
                    "idioma": idioma,
                    "motor": res.get("motor") or "Qwen3-TTS",
                    "duracion_s": res.get("duracion_s") or _duracion_ffmpeg(wav_path),
                    "archivo_wav": wav_path.name,
                    "archivo_mp3": mp3_path.name,
                    "ruta_wav": str(wav_path),
                    "url_audio": _url_archivo("voces", mp3_path.name),
                    "url_wav": _url_archivo("voces", wav_path.name),
                    "creado": time.time(),
                }
                _escribir_json(CARPETA_VOCES / f"{vid}.json", voz_meta)
                try:
                    mem_v = _cargar_memoria_musical()
                    _registrar_en_memoria_dict(
                        mem_v,
                        texto=f"{nombre} {descripcion}",
                        idioma=idioma,
                        voz_id=vid,
                        voz_nombre=nombre,
                        nota_gusto=f"Voz IA propia: {nombre} ({descripcion[:80]})" if descripcion else f"Voz IA propia: {nombre}",
                    )
                    _escribir_json(ARCHIVO_MEMORIA_MUSICAL, mem_v)
                except Exception:
                    pass
                self._actualizar_job(job["id"], estado="listo", fase="Voz IA creada", porcentaje=100, fin_ts=time.time(), resultado={"voz": voz_meta})
            except Exception as exc:
                self._actualizar_job(job["id"], estado="error", fase="Error", error=str(exc)[:500], fin_ts=time.time())

        hilo = threading.Thread(target=_ejecutar, daemon=True, name=f"musica-voz-{job['id']}")
        hilo.start()
        if esperar:
            hilo.join(timeout=380.0)
            return self.obtener_job(job["id"])
        return {"ok": True, "job": job}

    def mezclar_y_exportar(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Mezcla stems o pistas con niveles en dB, opcional reverb vocal, y registra la canción resultante."""
        pistas_req = payload.get("pistas") or []
        if not isinstance(pistas_req, list) or not pistas_req:
            raise ValueError("Envía al menos una pista para mezclar.")
        entradas = []
        for p in pistas_req:
            ruta = self.resolver_ruta_referencia(str(p.get("ruta") or p.get("id") or ""))
            if not ruta:
                continue
            entradas.append({
                "ruta": str(ruta),
                "nombre": str(p.get("nombre") or ruta.stem),
                "db": float(p.get("db") or 0.0),
                "mute": bool(p.get("mute", False)),
                "inicio_s": float(p.get("inicio_s") or 0.0),
                "es_voz": bool(p.get("es_voz", False)),
            })
        titulo = str(payload.get("titulo") or "Mezcla Master").strip()[:60]
        tmp_wav = CARPETA_CANCIONES / f"mix-{uuid.uuid4().hex[:8]}.wav"
        combinar_stems_ffmpeg(entradas, tmp_wav, normalizar=bool(payload.get("normalizar", True)),
                              reverb_vocal=bool(payload.get("reverb_vocal", False)))
        cancion = self._registrar_cancion(
            archivo_src=tmp_wav,
            titulo=titulo,
            estilo_es=f"Mezcla multipista ({len(entradas)} pistas)",
            caption="Custom multipista stem mix",
            lyrics=str(payload.get("lyrics") or ""),
            bpm=payload.get("bpm"),
            keyscale=str(payload.get("keyscale") or ""),
            idioma="es",
            motor="FFmpeg Mastering Mixer",
            task_type="mix",
        )
        tmp_wav.unlink(missing_ok=True)
        return {"ok": True, "cancion": cancion}

    def liberar_vram(self) -> dict[str, Any]:
        if _WORKER.instalado():
            try:
                r = _WORKER.llamar("descargar_vram", {}, timeout=30.0)
                return {"ok": True, "vram": r.get("vram"), "mensaje": "VRAM de Música Studio liberada."}
            except Exception:
                _WORKER.apagar()
        return {"ok": True, "mensaje": "Worker musical detenido y VRAM liberada."}


STUDIO = _GestorMusicaStudio()


# ------------------------------------------------------------------ Herramientas MCP / Propias para Matick Trabajo

MUSICA_STUDIO_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "musica_crear_cancion",
            "description": (
                "Crea una canción completa con voces cantadas e instrumental en Matick Música Studio "
                "(ACE-Step 1.5 local en GPU RTX 5060 o Lyria 3.5). Soporta letra personalizada, estilo, BPM, "
                "stems adjuntos (drums/bass/etc.) para cover/remix/lego y voces IA de la biblioteca. "
                "Si Morlet pide una canción sin especificar género ni letra (ej. «hazme una canción», «sorpréndeme»), "
                "usa automáticamente su Memoria Musical con sus últimos gustos, instrumentos y voces IA."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "mensaje": {"type": "string", "description": "Descripción de la canción, estilo, mood o pedido abierto («hazme una canción»)."},
                    "lyrics": {"type": "string", "description": "Letra opcional con [Verse 1], [Chorus], etc."},
                    "bpm": {"type": "integer", "description": "BPM opcional (40-220)."},
                    "duration": {"type": "number", "description": "Duración en segundos (15-240, por defecto 60)."},
                    "idioma": {"type": "string", "description": "Idioma vocal (es, en, etc.; por defecto es)."},
                    "instrumental": {"type": "boolean", "description": "True para canción solo instrumental sin voz."},
                    "sorpresa": {"type": "boolean", "description": "True para elegir estilo, tema, letra y voz al azar desde la Memoria Musical de Morlet."},
                    "task_type": {"type": "string", "enum": ["auto", "text2music", "cover", "lego", "complete", "repaint"]},
                    "adjuntos": {"type": "array", "items": {"type": "string"}, "description": "Rutas o IDs de stems/audios base (ej. demucs_drums.wav)."},
                    "voz_id": {"type": "string", "description": "ID opcional de una Voz IA creada para usar su timbre vocal."},
                    "motor": {"type": "string", "enum": ["acestep", "lyria-3.5", "lyria-3-clip"]},
                },
                "required": ["mensaje"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "musica_crear_voz_ia",
            "description": (
                "Crea una voz con IA desde cero describiendo cómo suena (Qwen3-TTS VoiceDesign) "
                "o clona una voz desde un audio de referencia (Qwen3-TTS Base), guardándola para usarla en canciones."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre": {"type": "string", "description": "Nombre para guardar la voz en la biblioteca."},
                    "modo": {"type": "string", "enum": ["disenar", "clonar"], "description": "disenar desde texto o clonar desde audio."},
                    "texto": {"type": "string", "description": "Frase o letra que dirá/cantará la voz IA."},
                    "descripcion": {"type": "string", "description": "Descripción de la voz (género, edad, acento, emoción, estilo) para modo disenar."},
                    "ref_audio": {"type": "string", "description": "Ruta o ID de audio de referencia (3-15 s) para modo clonar."},
                    "idioma": {"type": "string", "description": "Idioma (es, en, etc.; por defecto es)."},
                },
                "required": ["nombre", "texto"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "musica_separar_stems",
            "description": "Separa una canción en stems reales (vocals, drums, bass, guitar, piano, other) usando Demucs local en GPU.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ruta": {"type": "string", "description": "Ruta de archivo o ID de canción en Música Studio."},
                    "modelo": {"type": "string", "enum": ["htdemucs_6s", "htdemucs"], "description": "6 stems o 4 stems."},
                },
                "required": ["ruta"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "musica_studio_estado",
            "description": "Consulta los modelos instalados, canciones generadas y voces IA disponibles en Matick Música Studio.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]
MUSICA_STUDIO_NAMES = frozenset(t["function"]["name"] for t in MUSICA_STUDIO_TOOLS)


def llamar_herramienta(server: Any, nombre: str, args: dict[str, Any]) -> str:
    if nombre == "musica_studio_estado":
        est = STUDIO.estado()
        resumen = {
            "runtime_listo": est["runtime_listo"],
            "acestep_listo": est["acestep_listo"],
            "acestep_base_listo": est["acestep_base_listo"],
            "qwen_tts_listo": est["qwen_tts_listo"],
            "demucs_listo": est["demucs_listo"],
            "lyria_disponible": est["lyria_disponible"],
            "total_canciones": len(est["canciones"]),
            "total_voces_ia": len(est["voces"]),
            "ultimas_canciones": [{"id": c["id"], "titulo": c["titulo"], "duracion_s": c["duracion_s"], "ruta": c["ruta_mp3"]} for c in est["canciones"][:6]],
            "voces": [{"id": v["id"], "nombre": v["nombre"], "modo": v["modo"]} for v in est["voces"][:10]],
            "memoria_musical": est.get("memoria") or {},
        }
        return json.dumps(resumen, ensure_ascii=False)
    if nombre == "musica_crear_cancion":
        job = STUDIO.lanzar_chat(server, args, esperar=True)
        # Al terminar desde Trabajo/Chat, liberar VRAM del worker musical para devolverla al LLM de Matick
        STUDIO.liberar_vram()
        if job.get("estado") != "listo":
            return json.dumps({"ok": False, "error": job.get("error") or "No se pudo generar la canción."}, ensure_ascii=False)
        canciones = (job.get("resultado") or {}).get("canciones") or []
        return json.dumps({
            "ok": True,
            "canciones": [
                {"id": c["id"], "titulo": c["titulo"], "estilo": c["estilo"], "duracion_s": c["duracion_s"],
                 "voz_usada": c.get("voz_usada", ""),
                 "lyrics": c.get("lyrics", ""), "ruta_descargas": c.get("ruta_descargas", ""),
                 "ruta_mp3": c["ruta_mp3"], "ruta_wav": c["ruta_wav"], "url_audio": c["url_audio"]}
                for c in canciones
            ],
        }, ensure_ascii=False)
    if nombre == "musica_crear_voz_ia":
        job = STUDIO.lanzar_crear_voz(args, esperar=True)
        STUDIO.liberar_vram()
        if job.get("estado") != "listo":
            return json.dumps({"ok": False, "error": job.get("error") or "No se pudo crear la voz IA."}, ensure_ascii=False)
        return json.dumps({"ok": True, "voz": (job.get("resultado") or {}).get("voz")}, ensure_ascii=False)
    if nombre == "musica_separar_stems":
        job = STUDIO.lanzar_separacion(args, esperar=True)
        STUDIO.liberar_vram()
        if job.get("estado") != "listo":
            return json.dumps({"ok": False, "error": job.get("error") or "No se pudieron separar los stems."}, ensure_ascii=False)
        return json.dumps({"ok": True, "resultado": job.get("resultado")}, ensure_ascii=False)
    return json.dumps({"ok": False, "error": f"Herramienta desconocida: {nombre}"}, ensure_ascii=False)


def llamar(server: Any, nombre: str, args: dict[str, Any]) -> dict[str, Any]:
    """Punto de entrada estándar MCP/propias para server.py (igual que reversa_studio.llamar)."""
    try:
        salida = llamar_herramienta(server, nombre, args if isinstance(args, dict) else {})
        es_error = False
        try:
            parsed = json.loads(salida)
            if isinstance(parsed, dict) and parsed.get("ok") is False:
                es_error = True
        except ValueError:
            pass
        return {"content": [{"type": "text", "text": salida[:20000]}], "isError": es_error}
    except Exception as exc:  # noqa: BLE001
        return {"content": [{"type": "text", "text": f"Error en Matick Música Studio: {str(exc)[:400]}"}], "isError": True}
