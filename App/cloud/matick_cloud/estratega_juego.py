"""Cerebro estratégico visual + Cuaderno de Campaña para videojuegos en Matick Studio LM.

Permite jugar de principio a fin cualquier videojuego offline de un jugador (conocido como
Sudeki o completamente nuevo), uniendo:
  1) `CuadernoCampana`: memoria viva de partida inicial/continuar, controles descubiertos desde
     tutoriales en pantalla, misiones principales, subobjetivos, zonas y anti-bucle.
  2) `AutoVLMJuego`: reutiliza UI-TARS / motor-local si ya están activos o levanta de forma
     adaptativa un VLM ligero (Matick Gemma 4 E2B + mmproj) cuidando la VRAM para NitroGen.
  3) `CerebroEstrategaJuego`: hilo paralelo (OCR con coordenadas + VLM + heurísticas HUD/color)
     que guía menús, diálogos, tutoriales, curación, cambios de personaje, diario y rumbo 3D
     sin bloquear los 30 Hz de NitroGen ni los 60 Hz de Manos.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen


RAIZ = Path(__file__).resolve().parents[3]
CAP_DIR = RAIZ / "MCP" / "servers" / "capacidades-matick" / "capacidades"
JUEGOS_DATASETS = RAIZ / "Datasets" / "juegos-jugados"
MEMORIA_DIR = JUEGOS_DATASETS / "_memoria"
TEMPORALES_DIR = RAIZ / "datos" / "temporales"
BACKUPS_SAVES_DIR = RAIZ / "backups" / "saves-juegos"


def norm_texto(texto: str) -> str:
    """Minúsculas sin acentos y espacios compactados."""
    base = unicodedata.normalize("NFKD", str(texto or "").casefold())
    limpio = "".join(c for c in base if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", limpio).strip()


def _limpiar_slug(texto: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(texto or "")).strip()
    return re.sub(r"\s+", " ", s)[:80] or "Juego"


def _escribir_json(ruta: Path, datos: dict[str, Any]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    contenido = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    tmp = ruta.with_suffix(ruta.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(contenido, encoding="utf-8")
    try:
        for i in range(6):
            try:
                os.replace(tmp, ruta)
                return
            except PermissionError:
                if i < 5:
                    time.sleep(0.03)
        ruta.write_text(contenido, encoding="utf-8")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _leer_json(ruta: Path) -> dict[str, Any]:
    try:
        d = json.loads(ruta.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def vram_libre_mib() -> int | None:
    """Consulta VRAM libre en MiB mediante nvidia-smi (sin importar torch)."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and r.stdout.strip():
            return int(float(r.stdout.strip().splitlines()[0].strip()))
    except Exception:
        pass
    return None


def respaldar_saves_juego(juego: str, backup_root: Path | None = None) -> str | None:
    """Respalda las partidas guardadas existentes antes de iniciar campaña desde cero."""
    nombre_n = norm_texto(juego)
    destino_base = backup_root or BACKUPS_SAVES_DIR
    if "sudeki" in nombre_n:
        appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        save_dir = appdata / "Sudeki" / "Save"
        if not save_dir.is_dir():
            return None
        slots = [p for p in save_dir.iterdir() if p.is_dir()]
        if not slots:
            return None
        marca_dia = time.strftime("%Y%m%d")
        ya_hoy = sorted(destino_base.glob(f"Sudeki-{marca_dia}*")) if destino_base.is_dir() else []
        if ya_hoy:
            return str(ya_hoy[-1])
        destino = destino_base / f"Sudeki-{time.strftime('%Y%m%d-%H%M%S')}"
        destino.mkdir(parents=True, exist_ok=True)
        shutil.copytree(save_dir, destino / "Save", dirs_exist_ok=True)
        return str(destino)
    return None


_PLANTILLAS_BASE: dict[str, dict[str, Any]] = {
    "sudeki": {
        "guia_mecanicas": (
            "Sudeki (Action-RPG en grupo de 4 héroes). "
            "Controles Xbox: A=ataque rápido / hablar / abrir cofre / confirmar; "
            "X=ataque fuerte (NUNCA usar X en menú Cargar partida porque borra slots); "
            "B=esquivar/rodar o volver atrás; Y=menú rápido de habilidades, espíritus y curación; "
            "LT=bloquear con escudo; RT=apuntar/disparar en 1ª persona (Ailish/Elco); "
            "LB/RB=cambiar personaje del grupo; BACK=diario de misiones y mapa. "
            "En confirmaciones (¿Cargar/Sobrescribir?) el cursor suele empezar en No (elegir Sí explícitamente)."
        ),
        "controles_iniciales": {
            "atacar_rapido": "A",
            "atacar_fuerte": "X",
            "esquivar": "B",
            "bloquear": "LT",
            "disparar_apuntar": "RT",
            "habilidades": "Y",
            "cambiar_personaje_sig": "RB",
            "cambiar_personaje_ant": "LB",
            "interactuar": "A",
            "diario_misiones": "BACK",
            "saltar_dialogo": "A",
        },
        "ruta_campana": [
            "Prólogo en Castillo de Illumina con Tal (aprender combos A-A-X y bloqueo LT)",
            "Vencer a Talos y completar defensa inicial del castillo",
            "Reunir al grupo (Ailish, Buki, Elco) y usar habilidades de cada uno (curación Ailish / V. de los espíritus Buki / disparos RT)",
            "Avanzar por Reino de Illumina, Nueva Brightwater, Templo, Shadani-Mo y Mundo de las Tinieblas",
            "Conseguir los cristales/llaves principales hasta derrotar a Heigou/Tetsu y Lord Krag para acabar el juego",
        ],
    },
    "shooter_tactico_br": {
        "guia_mecanicas": (
            "Battle Royale / Shooter Táctico 3D offline o entrenamiento local (estilo PUBG Mobile / Crónicas Árticas). "
            "Táctica clave: 1) Mantenerse siempre dentro de la Zona Segura blanca/azul (usar montura o vehículo si está lejos); "
            "2) Apuntar con mira (RMB/LT) en ráfagas controladas, usar asomado lateral Q/E desde cobertura (casas, muros, techos, rocas); "
            "3) Si la salud baja de 55% bajo fuego, lanzar Granada de Humo (H), agacharse (C) o tumbarse (Z) y usar Botiquín (5) + Bebida Energética (6); "
            "4) Saquear Cajas de Botín humeantes (Tab/E) para equipar Casco/Chaleco/Mochila Niv. 2-3, mira 6x y munición; "
            "5) Alternar rifle principal (1 · ACE32) y subfusil cercano (2 · UZI), apoyar a la escuadra y aprovechar portales o altura."
        ),
        "controles_iniciales": {
            "atacar_rapido": "RT",
            "disparar_apuntar": "LT",
            "agacharse": "C",
            "tumbarse": "Z",
            "asomar_izq": "Q",
            "asomar_der": "E",
            "recargar": "R",
            "arma_1": "1",
            "arma_2": "2",
            "botiquin": "5",
            "bebida_energia": "6",
            "granada_frag": "G",
            "granada_humo": "H",
            "montar_vehiculo": "F",
            "saquear_interactuar": "E",
            "cambiar_perspectiva": "V",
        },
        "ruta_campana": [
            "Aterrizar, equipar rifle principal y armadura Nivel 2-3 desde edificios o cajas de botín",
            "Rotar hacia la Zona Segura usando cobertura, montura espectral o portal dimensional",
            "Ganar altura (techos de terracota / colinas), flanquear con la escuadra y eliminar enemigos con mira y ráfagas",
            "Sobrevivir al cierre final de la zona azul con humo, curación y boost hasta quedar último en pie",
        ],
    },
}


def evaluar_tactica_br(estado: dict[str, Any]) -> dict[str, Any]:
    """Motor táctico determinista estilo PUBG Mobile para shooters/battle royale offline y juegos 3D de Matick.

    Evalúa salud, fuego entrante, zona azul, enemigos, cobertura, botín, montura y escuadra,
    devolviendo la acción de mayor prioridad con postura, tecla/control sugerido y razón en español de México.
    """
    hp = float(estado.get("hp", 100))
    boost = float(estado.get("boost", 0))
    bajo_fuego = bool(estado.get("bajo_fuego", False))
    en_humo = bool(estado.get("en_humo", False))
    fuera_zona = bool(estado.get("fuera_zona", False))
    dist_zona = float(estado.get("distancia_zona", 0))
    radio_zona = max(1.0, float(estado.get("radio_zona", 80)))
    enemigo_visible = bool(estado.get("enemigo_visible", False))
    dist_enemigo = float(estado.get("distancia_enemigo", 999))
    enemigo_cubierto = bool(estado.get("enemigo_cubierto", False))
    municion = int(estado.get("municion_cargador", 30))
    municion_res = int(estado.get("municion_reserva", 120))
    botiquines = int(estado.get("botiquines", 0))
    bebidas = int(estado.get("bebidas", 0))
    humos = int(estado.get("humos", 0))
    frags = int(estado.get("frags", 0))
    montado = bool(estado.get("montado", False))
    vehiculo_cerca = bool(estado.get("vehiculo_cerca", False))
    portal_cerca = bool(estado.get("portal_cerca", False))
    caja_botin_cerca = bool(estado.get("caja_botin_cerca", False))
    casco_nv = int(estado.get("casco_nivel", 1))
    chaleco_nv = int(estado.get("chaleco_nivel", 1))
    arma_activa = int(estado.get("arma_activa", 1))

    # 1. Supervivencia táctica bajo fuego o vida crítica: humo + cobertura + curación
    if hp < 55:
        if (bajo_fuego or (enemigo_visible and dist_enemigo < 45)) and not en_humo and humos > 0:
            return {
                "accion": "lanzar_humo_cubrirse",
                "prioridad": 100,
                "postura": "agachado",
                "tecla": "H",
                "apuntar": False,
                "disparar": False,
                "razon": "Salud baja bajo fuego: lanzo granada de humo y me cubro",
            }
        if botiquines > 0:
            return {
                "accion": "curar_botiquin",
                "prioridad": 96,
                "postura": "agachado",
                "tecla": "5",
                "apuntar": False,
                "disparar": False,
                "razon": "Aplicando botiquín de primeros auxilios en cobertura",
            }

    # 2. Rotación urgente a la Zona Segura (montar caballo espectral/vehículo o portal si está lejos)
    if fuera_zona or dist_zona > radio_zona * 0.92:
        if portal_cerca and dist_zona > 38 and not montado:
            return {
                "accion": "usar_portal_zona",
                "prioridad": 92,
                "postura": "de_pie",
                "tecla": "E",
                "apuntar": False,
                "disparar": False,
                "razon": "Entrando al portal azul para rotar rápido a la zona segura",
            }
        if vehiculo_cerca and dist_zona > 30 and not montado:
            return {
                "accion": "montar_vehiculo",
                "prioridad": 90,
                "postura": "montado",
                "tecla": "F",
                "apuntar": False,
                "disparar": False,
                "razon": "Montando caballo espectral para escapar de la zona azul",
            }
        return {
            "accion": "rotar_zona_segura",
            "prioridad": 88,
            "postura": "montado" if montado else "sprint",
            "tecla": "W+SHIFT",
            "apuntar": False,
            "disparar": False,
            "razon": "Rotando hacia la zona segura blanca",
        }

    # 3. Combate táctico con mira, cambio de arma, granada y ráfagas controladas
    if enemigo_visible and dist_enemigo <= 95:
        if montado and dist_enemigo < 38:
            return {
                "accion": "bajar_para_combate",
                "prioridad": 86,
                "postura": "de_pie",
                "tecla": "F",
                "apuntar": True,
                "disparar": False,
                "razon": "Desmontando para tomar cobertura y responder fuego",
            }
        if municion <= 0:
            if municion_res > 0:
                return {
                    "accion": "recargar_en_cobertura",
                    "prioridad": 85,
                    "postura": "agachado",
                    "tecla": "R",
                    "apuntar": False,
                    "disparar": False,
                    "razon": "Sin balas en cargador: recargando agachado",
                }
            return {
                "accion": "cambiar_arma",
                "prioridad": 84,
                "postura": "agachado",
                "tecla": "2" if arma_activa == 1 else "1",
                "apuntar": False,
                "disparar": False,
                "razon": "Cambiando a arma secundaria",
            }
        if enemigo_cubierto and frags > 0 and 10 <= dist_enemigo <= 34:
            return {
                "accion": "lanzar_granada_frag",
                "prioridad": 82,
                "postura": "agachado",
                "tecla": "G",
                "apuntar": True,
                "disparar": False,
                "razon": "Enemigo atrincherado: lanzando granada de fragmentación",
            }
        if dist_enemigo <= 18 and arma_activa == 1:
            return {
                "accion": "combate_cercano_rafaga",
                "prioridad": 80,
                "postura": "strafe",
                "tecla": "LMB",
                "apuntar": False,
                "disparar": True,
                "mira_sugerida": "punto_rojo",
                "razon": "Combate cercano: strafe lateral y ráfaga rápida",
            }
        mira = "6x" if dist_enemigo >= 36 else "holo"
        return {
            "accion": "combate_ads_rafaga",
            "prioridad": 79,
            "postura": "peek_agachado",
            "tecla": "RMB+LMB",
            "apuntar": True,
            "disparar": True,
            "mira_sugerida": mira,
            "razon": f"Apuntando con mira {mira} y ráfaga controlada a {int(dist_enemigo)} m",
        }

    # 4. Curación preventiva y barra de Boost (bebida energética)
    if hp < 84 and botiquines > 0 and not montado:
        return {
            "accion": "curar_botiquin",
            "prioridad": 68,
            "postura": "agachado",
            "tecla": "5",
            "apuntar": False,
            "disparar": False,
            "razon": "Completando salud con botiquín antes del siguiente choque",
        }
    if boost < 55 and bebidas > 0 and not montado:
        return {
            "accion": "beber_energia",
            "prioridad": 62,
            "postura": "de_pie",
            "tecla": "6",
            "apuntar": False,
            "disparar": False,
            "razon": "Tomando bebida energética para regeneración y velocidad",
        }

    # 5. Saqueo táctico de Cajas de Botín humeantes
    if caja_botin_cerca and (casco_nv < 3 or chaleco_nv < 3 or municion_res < 90 or botiquines < 2):
        return {
            "accion": "saquear_caja_botin",
            "prioridad": 58,
            "postura": "agachado",
            "tecla": "E",
            "apuntar": False,
            "disparar": False,
            "razon": "Saqueando caja de botín para mejorar casco, chaleco y munición",
        }

    # 6. Movilidad y dominio de altura
    if vehiculo_cerca and dist_zona > 26 and not montado:
        return {
            "accion": "montar_vehiculo",
            "prioridad": 45,
            "postura": "montado",
            "tecla": "F",
            "apuntar": False,
            "disparar": False,
            "razon": "Subiendo al caballo espectral para flanquear rápido",
        }

    return {
        "accion": "patrullar_y_flanquear",
        "prioridad": 30,
        "postura": "montado" if montado else "trote",
        "tecla": "W",
        "apuntar": False,
        "disparar": False,
        "razon": "Avanzando por terreno alto y buscando línea de tiro",
    }


_TUT_PREF = (
    r"\b(?:pulsa|presiona|oprime|aprieta|usa|utiliza|manten(?:\s+pulsado)?|press|hold|hit|push|use)"
    r"\s+(?:el\s+boton\s+|la\s+tecla\s+|el\s+|la\s+|the\s+|button\s+|key\s+)?([a-z0-9]{1,8})\b"
)
_RE_TUTORIALES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(_TUT_PREF + tail), rol)
    for tail, rol in (
        (r"[^.:\n]{0,55}?\b(bloqu|defend|escud|guard|block|shield)", "bloquear"),
        (r"[^.:\n]{0,55}?\b(esquiv|rodar|dodge|roll|evad)", "esquivar"),
        (r"[^.:\n]{0,55}?\b(salt|jump)", "saltar"),
        (r"[^.:\n]{0,55}?\b(habilidad|magia|skill|magic|curar|heal|espirit)", "habilidades"),
        (r"[^.:\n]{0,55}?\b(diario|mision|quest|journal|mapa|map)", "diario_misiones"),
        (r"[^.:\n]{0,55}?\b(cambi|personaj|character|switch|compan)", "cambiar_personaje_sig"),
        (r"[^.:\n]{0,55}?\b(hablar|interact|abrir|recoger|talk|open|interact)", "interactuar"),
        (r"[^.:\n]{0,55}?\b(atac|golp|combo|attack|strike|dispar|shoot|fire)", "atacar_rapido"),
        (r"", "tutorial_directo"),
    )
)

_TOKEN_BOTON_NORM: dict[str, str] = {
    "a": "A", "b": "B", "x": "X", "y": "Y",
    "lb": "LB", "rb": "RB", "lt": "LT", "rt": "RT",
    "l1": "LB", "r1": "RB", "l2": "LT", "r2": "RT",
    "back": "BACK", "select": "BACK", "start": "START",
    "enter": "ENTER", "espacio": "SPACE", "space": "SPACE",
    "tab": "TAB", "shift": "SHIFT", "e": "E", "f": "F",
    "q": "Q", "r": "R", "m": "M", "j": "J", "i": "I",
}


class CuadernoCampana:
    """Memoria estructurada de campaña, mecánicas aprendidas, misiones y anti-estancamiento."""

    def __init__(
        self,
        juego: str,
        partida: str = "continuar",
        meta: str = "",
        datasets_root: Path | None = None,
        memoria_root: Path | None = None,
    ) -> None:
        self.juego = _limpiar_slug(juego)
        self.partida = "nueva" if str(partida or "").lower().startswith("nuev") else "continuar"
        self.meta = str(meta or "").strip()[:300]
        self.datasets_root = datasets_root or JUEGOS_DATASETS
        self.memoria_root = memoria_root or MEMORIA_DIR
        self.carp_juego = self.datasets_root / self.juego / "aprendizaje"
        self.campana_path = self.carp_juego / "campana.json"
        self.resumen_md_path = self.memoria_root / f"{self.juego}-campana.md"
        self._lock = threading.RLock()
        self._dirty = False
        self._ultimo_guardado = 0.0

        nombre_norm = norm_texto(self.juego)
        plantilla = next(
            (v for k, v in _PLANTILLAS_BASE.items() if k in nombre_norm),
            {},
        )
        if not plantilla and any(
            kw in nombre_norm
            for kw in ("battle royale", "erangel", "cronicas articas", "pubg", "shooter", "tactico", "warzone", "brigada")
        ):
            plantilla = _PLANTILLAS_BASE["shooter_tactico_br"]
        existente = _leer_json(self.campana_path)
        if self.partida == "nueva" and existente:
            # Conserva mecánicas descubiertas, reinicia objetivo activo de la campaña nueva
            controles_prev = existente.get("controles_descubiertos") or {}
        else:
            controles_prev = (existente.get("controles_descubiertos") or {}) if existente else {}

        self.datos: dict[str, Any] = {
            "juego": self.juego,
            "partida": self.partida,
            "meta_usuario": self.meta or existente.get("meta_usuario") or f"Aprender mecánicas y avanzar misiones principales de {self.juego}",
            "guia_mecanicas": str(existente.get("guia_mecanicas") or plantilla.get("guia_mecanicas") or ""),
            "controles_descubiertos": {**(plantilla.get("controles_iniciales") or {}), **controles_prev},
            "ruta_campana": list(existente.get("ruta_campana") or plantilla.get("ruta_campana") or []),
            "etapa_idx": 0 if self.partida == "nueva" else int(existente.get("etapa_idx") or 0),
            "mision_principal": "" if self.partida == "nueva" else str(existente.get("mision_principal") or ""),
            "subobjetivo_actual": "" if self.partida == "nueva" else str(existente.get("subobjetivo_actual") or ""),
            "zona_actual": "" if self.partida == "nueva" else str(existente.get("zona_actual") or ""),
            "personaje_actual": str(existente.get("personaje_actual") or ""),
            "misiones_completadas": [] if self.partida == "nueva" else list(existente.get("misiones_completadas") or [])[-30:],
            "zonas_visitadas": [] if self.partida == "nueva" else list(existente.get("zonas_visitadas") or [])[-40:],
            "hitos": [] if self.partida == "nueva" else list(existente.get("hitos") or [])[-40:],
            "dialogos_recientes": [] if self.partida == "nueva" else list(existente.get("dialogos_recientes") or [])[-20:],
            "lecciones_aprendidas": list(existente.get("lecciones_aprendidas") or [])[-25:],
            # Errores que ya cometió en ESTE juego (de todas las sesiones): se le recuerdan para no repetirlos.
            "errores_a_evitar": list(existente.get("errores_a_evitar") or [])[-30:],
            # Lo que Morlet le dijo por voz / Mini-Clare: se conserva entre sesiones.
            "indicaciones_morlet": list(existente.get("indicaciones_morlet") or [])[-20:],
            "actualizado": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._ultimo_avance_t = time.monotonic()
        self._ultima_firma_progreso = ""
        self.guardar(forzar=True)

    def aprender_de_ocr(self, ocr_texto: str) -> tuple[str | None, str | None]:
        """Detecta instrucciones de tutorial o teclas/botones nuevos desde el texto OCR.

        Devuelve (rol_detectado, boton_normalizado) si aparece una instrucción accionable ahora.
        """
        s = norm_texto(ocr_texto)
        if not s:
            return None, None
        for pat, rol in _RE_TUTORIALES:
            m = pat.search(s)
            if not m:
                continue
            raw_tok = m.group(1).lower()
            btn = _TOKEN_BOTON_NORM.get(raw_tok)
            if not btn or btn in {"TAB"} and "diario" not in s and "mision" not in s and "map" not in s:
                continue
            with self._lock:
                if rol != "tutorial_directo" and btn:
                    prev = self.datos["controles_descubiertos"].get(rol)
                    if prev != btn:
                        self.datos["controles_descubiertos"][rol] = btn
                        nota = f"Descubierto por tutorial/pantalla: {rol} -> {btn}"
                        if nota not in self.datos["lecciones_aprendidas"]:
                            self.datos["lecciones_aprendidas"] = (self.datos["lecciones_aprendidas"] + [nota])[-25:]
                        self._dirty = True
                return rol, btn
        return None, None

    def registrar_mecanica(self, rol: str, boton: str, nota: str = "") -> None:
        rol_l = norm_texto(rol).replace(" ", "_")
        btn_u = str(boton or "").strip().upper()
        if not rol_l or not btn_u:
            return
        with self._lock:
            self.datos["controles_descubiertos"][rol_l] = btn_u
            if nota:
                txt = f"{rol_l}={btn_u}: {nota[:110]}"
                if txt not in self.datos["lecciones_aprendidas"]:
                    self.datos["lecciones_aprendidas"] = (self.datos["lecciones_aprendidas"] + [txt])[-25:]
            self._dirty = True

    def registrar_observacion(
        self,
        *,
        fase: str = "",
        mision: str = "",
        subobjetivo: str = "",
        zona: str = "",
        dialogo: str = "",
        personaje: str = "",
        progreso_logrado: str = "",
    ) -> None:
        with self._lock:
            algo_nuevo = False
            m_clean = str(mision or "").strip()[:180]
            m_norm = norm_texto(m_clean)
            meta_norm = norm_texto(self.datos.get("meta_usuario") or "")
            es_eco_meta = bool(
                m_norm in {"vacio", "ninguna", "no visible", "desconocida", "guardar", "guardar partida", "cargar partida"}
                or (meta_norm and m_norm == meta_norm)
                or re.match(r"^(?:juega|jugar|abre|guardando|confirmando el guardado)\s*", m_norm)
                or fase in {"guardado", "menu"}
            )
            if m_clean and not es_eco_meta:
                if m_clean != self.datos["mision_principal"]:
                    if self.datos["mision_principal"] and not re.match(r"^(?:juega|jugar|abre)\s+", norm_texto(self.datos["mision_principal"])):
                        self.datos["misiones_completadas"] = (
                            self.datos["misiones_completadas"] + [self.datos["mision_principal"]]
                        )[-30:]
                    self.datos["mision_principal"] = m_clean
                    algo_nuevo = True
            s_clean = str(subobjetivo or "").strip()[:160]
            if s_clean and s_clean != self.datos["subobjetivo_actual"]:
                self.datos["subobjetivo_actual"] = s_clean
                algo_nuevo = True
            z_clean = str(zona or "").strip()[:100]
            if z_clean and z_clean != self.datos["zona_actual"]:
                self.datos["zona_actual"] = z_clean
                if z_clean not in self.datos["zonas_visitadas"]:
                    self.datos["zonas_visitadas"] = (self.datos["zonas_visitadas"] + [z_clean])[-40:]
                algo_nuevo = True
            p_clean = str(personaje or "").strip()[:40]
            if p_clean:
                self.datos["personaje_actual"] = p_clean
            d_clean = str(dialogo or "").strip()[:200]
            if d_clean and (not self.datos["dialogos_recientes"] or self.datos["dialogos_recientes"][-1] != d_clean):
                self.datos["dialogos_recientes"] = (self.datos["dialogos_recientes"] + [d_clean])[-20:]
                algo_nuevo = True
            if progreso_logrado:
                hito = f"[{time.strftime('%H:%M:%S')}] {str(progreso_logrado).strip()[:140]}"
                self.datos["hitos"] = (self.datos["hitos"] + [hito])[-40:]
                algo_nuevo = True

            firma = f"{fase}|{self.datos['zona_actual']}|{self.datos['mision_principal']}"
            if algo_nuevo or firma != self._ultima_firma_progreso:
                self._ultima_firma_progreso = firma
                self._ultimo_avance_t = time.monotonic()
                self._dirty = True

    def segundos_sin_avance(self) -> float:
        with self._lock:
            return time.monotonic() - self._ultimo_avance_t

    def resumen_para_vlm(self) -> str:
        with self._lock:
            etapas = self.datos.get("ruta_campana") or []
            etapa_txt = etapas[min(self.datos["etapa_idx"], len(etapas) - 1)] if etapas else ""
            ctrls = ", ".join(f"{k}={v}" for k, v in list(self.datos["controles_descubiertos"].items())[:10])
            partes = [
                f"Juego: {self.juego} (partida {self.partida}). Meta: {self.datos['meta_usuario'][:140]}.",
                f"Misión principal actual: {self.datos['mision_principal'] or etapa_txt or 'Descubrir primer objetivo en pantalla/diario.'}",
            ]
            if self.datos["subobjetivo_actual"]:
                partes.append(f"Subobjetivo previo: {self.datos['subobjetivo_actual']}")
            if self.datos["zona_actual"]:
                partes.append(f"Zona: {self.datos['zona_actual']}")
            if self.datos["personaje_actual"]:
                partes.append(f"Personaje activo: {self.datos['personaje_actual']}")
            if ctrls:
                partes.append(f"Controles conocidos: {ctrls}")
            if self.datos["hitos"]:
                partes.append("Último hito: " + self.datos["hitos"][-1])
            if self.datos.get("indicaciones_morlet"):
                partes.append("Indicaciones de Morlet para este juego: " + " | ".join(self.datos["indicaciones_morlet"][-3:]))
            if self.datos.get("errores_a_evitar"):
                partes.append("Errores que YA cometiste aquí (no los repitas): " + " | ".join(self.datos["errores_a_evitar"][-4:]))
            if self.datos.get("lecciones_aprendidas"):
                partes.append("Lo que ya aprendiste: " + " | ".join(self.datos["lecciones_aprendidas"][-3:]))
            return "\n".join(partes)

    def anotar(self, texto: str, tipo: str = "leccion") -> bool:
        """Guarda una lección, un error a evitar o una indicación de Morlet (sin duplicados). True si era nueva."""
        clave = {"error": "errores_a_evitar", "morlet": "indicaciones_morlet"}.get(tipo, "lecciones_aprendidas")
        limite = {"errores_a_evitar": 30, "indicaciones_morlet": 20}.get(clave, 25)
        texto = " ".join(str(texto or "").split())[:200]
        if not texto:
            return False
        with self._lock:
            lista = [x for x in (self.datos.get(clave) or []) if x != texto]
            nuevo = len(lista) == len(self.datos.get(clave) or [])
            self.datos[clave] = (lista + [texto])[-limite:]
            self._dirty = True
        return nuevo

    def veces_error(self, fragmento: str) -> int:
        """Cuántos errores guardados mencionan este lugar/acción (para detectar que ya lo intentó antes)."""
        f = str(fragmento or "").lower()[:60]
        with self._lock:
            return sum(1 for e in (self.datos.get("errores_a_evitar") or []) if f and f in e.lower())

    def guardar(self, forzar: bool = False) -> None:
        ahora = time.monotonic()
        with self._lock:
            if not forzar and (not self._dirty or (ahora - self._ultimo_guardado) < 4.0):
                return
            self.datos["actualizado"] = time.strftime("%Y-%m-%d %H:%M:%S")
            _escribir_json(self.campana_path, self.datos)
            try:
                self.memoria_root.mkdir(parents=True, exist_ok=True)
                lineas = [
                    f"# Campaña de {self.juego} ({self.datos['partida']})",
                    f"_Actualizado: {self.datos['actualizado']}_",
                    "",
                    f"- **Meta:** {self.datos['meta_usuario']}",
                    f"- **Misión principal:** {self.datos['mision_principal'] or '(leyendo en partida)'}",
                    f"- **Subobjetivo:** {self.datos['subobjetivo_actual'] or '-'}",
                    f"- **Zona:** {self.datos['zona_actual'] or '-'} | **Personaje:** {self.datos['personaje_actual'] or '-'}",
                    "",
                    "## Controles descubiertos",
                ]
                for k, v in self.datos["controles_descubiertos"].items():
                    lineas.append(f"- `{k}`: `{v}`")
                lineas += ["", "## Hitos recientes"]
                lineas += [f"- {h}" for h in self.datos["hitos"][-10:]] or ["- (sin hitos todavía)"]
                lineas += ["", "## Errores a evitar"] + ([f"- {e}" for e in self.datos.get("errores_a_evitar", [])[-15:]] or ["- (ninguno todavía)"])
                lineas += ["", "## Indicaciones de Morlet"] + ([f"- {e}" for e in self.datos.get("indicaciones_morlet", [])[-10:]] or ["- (ninguna todavía)"])
                self.resumen_md_path.write_text("\n".join(lineas) + "\n", encoding="utf-8")
            except OSError:
                pass
            self._dirty = False
            self._ultimo_guardado = ahora


def _http_json(url: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: float = 2.0) -> dict[str, Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = Request(url, data=raw, headers=hdrs, method="POST" if body is not None else "GET")
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class AutoVLMJuego:
    """Provee un endpoint VLM vivo para entender pantalla del juego sin ahogar VRAM."""

    def __init__(self, gestionar_propio: bool = True) -> None:
        self._lock = threading.Lock()
        self._gestionar_propio = gestionar_propio
        self._proc: subprocess.Popen[Any] | None = None
        self.base = ""
        self.key = ""
        self.modelo = ""
        self.propio = False
        self.vram_capas = 0
        self.ultimo_error = ""

    def _candidato_activo(self) -> tuple[str, str, str] | None:
        for cfg_path in (TEMPORALES_DIR / "ojos-juego.json", TEMPORALES_DIR / "motor-local.json"):
            d = _leer_json(cfg_path)
            if not d.get("base"):
                continue
            if cfg_path.name == "motor-local.json" and not d.get("vision"):
                continue
            base = str(d["base"]).rstrip("/")
            key = str(d.get("key") or "")
            hdr = {"Authorization": f"Bearer {key}"} if key else {}
            try:
                ms = _http_json(base + "/models", headers=hdr, timeout=1.2)
                lista = ms.get("data") or []
                mod = str(d.get("modelo") or (lista[0].get("id") if lista else "") or "")
                return base, key, mod
            except Exception:
                continue
        # Respaldo vivo: si llama-server de Matick ya está corriendo con --mmproj (visión), conectarse directo
        # y publicar datos/temporales/motor-local.json para no levantar otro motor ni gastar VRAM doble.
        try:
            cmd_ps = (
                "Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
                "Select-Object -ExpandProperty CommandLine"
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", cmd_ps],
                text=True,
                timeout=2.5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in (out or "").splitlines():
                if "--mmproj" not in line or "--port" not in line:
                    continue
                m_port = re.search(r"--port\s+(\d+)", line)
                if not m_port:
                    continue
                port = int(m_port.group(1))
                m_key = re.search(r"--api-key\s+([^\s\"']+)", line)
                key = m_key.group(1).strip() if m_key else ""
                m_alias = re.search(r"--alias\s+([^\s\"']+)", line)
                mod_hint = m_alias.group(1).strip() if m_alias else ""
                base = f"http://127.0.0.1:{port}/v1"
                hdr = {"Authorization": f"Bearer {key}"} if key else {}
                ms = _http_json(base + "/models", headers=hdr, timeout=1.2)
                lista = ms.get("data") or []
                mod = str(mod_hint or (lista[0].get("id") if lista else "") or "matick-game-vlm")
                try:
                    _escribir_json(
                        TEMPORALES_DIR / "motor-local.json",
                        {"base": base, "key": key, "modelo": mod, "vision": True},
                    )
                except Exception:
                    pass
                return base, key, mod
        except Exception:
            pass
        return None

    def _buscar_binario_y_vlm(self) -> tuple[Path | None, Path | None, Path | None]:
        llama = None
        for rel in (
            r"Motores de Inferencia\llama.cpp\b12608-cuda13.5\llama-server.exe",
            r"Motores de Inferencia\llama.cpp\b12606-cuda13.5\llama-server.exe",
        ):
            cand = RAIZ / rel
            if cand.is_file():
                llama = cand
                break
        if llama is None:
            for p in (RAIZ / "Motores de Inferencia" / "llama.cpp").rglob("llama-server.exe"):
                llama = p
                break
        pares = [
            (
                RAIZ / "modelos" / "Modelos IA" / "Matick Gemma 4 E2B + Mexicano v4" / "Matick-Gemma-4-E2B-Mexicano-v4-Q4_K_M.gguf",
                RAIZ / "modelos" / "Modelos IA" / "Matick Gemma 4 E2B + Mexicano v4" / "mmproj-Matick-Gemma-4-E2B-Mexicano-v4-Vision-BF16.gguf",
            ),
            (
                RAIZ / "modelos" / "Modelos IA" / "Matick Gemma 4 E2B + Mexicano v5" / "Matick-Gemma-4-E2B-Mexicano-v5-Tal-Q5_K_M.gguf",
                RAIZ / "modelos" / "Modelos IA" / "Matick Gemma 4 E2B + Mexicano v5" / "mmproj-Matick-Gemma-4-E2B-Mexicano-v5-Tal-Vision-BF16.gguf",
            ),
        ]
        for mod, mm in pares:
            if mod.is_file() and mm.is_file():
                return llama, mod, mm
        return llama, None, None

    def asegurar_listo(self) -> bool:
        with self._lock:
            if self.base:
                try:
                    hdr = {"Authorization": f"Bearer {self.key}"} if self.key else {}
                    _http_json(self.base + "/models", headers=hdr, timeout=1.0)
                    return True
                except Exception:
                    if not self.propio:
                        self.base = ""
            externo = self._candidato_activo()
            if externo:
                self.base, self.key, self.modelo = externo
                self.propio = False
                return True
            if not self._gestionar_propio:
                return False
            if self._proc is not None and self._proc.poll() is None and self.base:
                return True
            llama, mod, mm = self._buscar_binario_y_vlm()
            if not (llama and mod and mm):
                self.ultimo_error = "No encontré llama-server o el VLM ligero Matick E2B."
                return False

            libre = vram_libre_mib()
            # Cuida VRAM para que NitroGen (~1935 MiB) y el videojuego (~450 MiB) corran fluidos sin OOM.
            if libre is not None and libre >= 1500:
                gpu_layers = 4
                mmproj_cpu = False
            elif libre is not None and libre >= 700:
                gpu_layers = 0
                mmproj_cpu = False
            else:
                gpu_layers = 0
                mmproj_cpu = True
            self.vram_capas = gpu_layers

            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]

            try:
                from .local_engine import llama_child_environment
                env = llama_child_environment(llama)
            except Exception:
                env = os.environ.copy()

            cmd = [
                str(llama),
                "--host", "127.0.0.1",
                "--port", str(port),
                "--model", str(mod),
                "--mmproj", str(mm),
                "--alias", "matick-game-vlm",
                "--ctx-size", "1536",
                "--n-gpu-layers", str(gpu_layers),
                "--threads", "6",
                "--threads-batch", "6",
                "--parallel", "1",
                "--no-webui",
                "--flash-attn", "on",
                "--reasoning-budget", "0",
                "--image-max-tokens", "168",
                "--image-min-tokens", "64",
                "--no-warmup",
            ]
            if mmproj_cpu:
                cmd.append("--no-mmproj-offload")
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(llama.parent),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception as exc:
                self.ultimo_error = str(exc)[:150]
                return False

            salud_url = f"http://127.0.0.1:{port}/health"
            for _ in range(70):
                if self._proc.poll() is not None:
                    self.ultimo_error = f"llama-server salió con código {self._proc.returncode}"
                    return False
                try:
                    with urlopen(salud_url, timeout=1.0) as r:
                        if r.status == 200:
                            self.base = f"http://127.0.0.1:{port}/v1"
                            self.key = ""
                            self.modelo = "matick-game-vlm"
                            self.propio = True
                            return True
                except Exception:
                    time.sleep(0.35)
            self.cerrar()
            self.ultimo_error = "Tiempo agotado esperando al VLM ligero de juego."
            return False

    def consultar(self, img_rgb: Any, prompt_texto: str, timeout: float = 12.0) -> dict[str, Any]:
        if not self.asegurar_listo():
            raise RuntimeError(self.ultimo_error or "Sin servidor VLM disponible")
        im = img_rgb.copy()
        im.thumbnail((512, 512))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="JPEG", quality=68)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        body = {
            "model": self.modelo or "matick-game-vlm",
            "temperature": 0.1,
            "max_tokens": 280,
            "reasoning_budget": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt_texto},
                        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
                    ],
                }
            ],
        }
        hdr = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        try:
            res = _http_json(self.base + "/chat/completions", body=body, headers=hdr, timeout=timeout)
            msg = (res.get("choices") or [{}])[0].get("message") or {}
            txt = str(msg.get("content") or "")
            if "{" not in txt and msg.get("reasoning_content"):
                txt = str(msg.get("reasoning_content") or "")
            # Limpia bloques <think>...</think> o <|channel|>thought si se filtraron
            txt_clean = re.sub(r"<think>[\s\S]*?</think>", " ", txt, flags=re.I)
            txt_clean = re.sub(r"<\|channel\|>thought[\s\S]*?<\|channel\|>", " ", txt_clean, flags=re.I)
            for cand in (txt_clean, txt):
                i, j = cand.find("{"), cand.rfind("}")
                if i != -1 and j > i:
                    try:
                        return json.loads(cand[i : j + 1])
                    except Exception:
                        for m in re.finditer(r"\{[^{}]*\}", cand):
                            try:
                                obj = json.loads(m.group(0))
                                if isinstance(obj, dict) and ("fase" in obj or "accion" in obj):
                                    return obj
                            except Exception:
                                continue
            return {}
        except Exception as exc:
            self.ultimo_error = str(exc)[:140]
            if not self.propio:
                self.base = ""
            raise

    def cerrar(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            if self.propio:
                self.base = ""
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=4)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass


def _ocr_detalles_imagen(img_rgb: Any, tmp_png: Path) -> dict[str, Any]:
    """Ejecuta Windows OCR con cajas sobre un PIL.Image sin bloquear si falta."""
    try:
        if str(CAP_DIR) not in sys.path:
            sys.path.insert(0, str(CAP_DIR))
        import nucleo  # type: ignore

        ow, oh = img_rgb.size
        im = img_rgb.copy()
        im.thumbnail((1400, 1400))
        sw, sh = max(1, im.size[0]), max(1, im.size[1])
        tmp_png.parent.mkdir(parents=True, exist_ok=True)
        im.save(tmp_png, format="PNG")
        det = nucleo.ocr_detalles(str(tmp_png))
        det["_scale_x"] = ow / float(det.get("ancho") or sw)
        det["_scale_y"] = oh / float(det.get("alto") or sh)
        return det
    except Exception:
        return {"texto": "", "ancho": 0, "alto": 0, "lineas": [], "_scale_x": 1.0, "_scale_y": 1.0}


def _buscar_caja_ocr(det: dict[str, Any], ow: int, oh: int, objetivos: list[str], evitar: tuple[str, ...]) -> tuple[str, float, float] | None:
    """Encuentra el centro normalizado (0..1) de una opción de menú en OCR evitando palabras destructivas."""
    if not objetivos or not ow or not oh:
        return None
    sx = float(det.get("_scale_x") or 1.0)
    sy = float(det.get("_scale_y") or 1.0)
    lineas = det.get("lineas") or []
    for target in objetivos:
        t_norm = norm_texto(target)
        for ln in lineas:
            texto_l = norm_texto(ln.get("text") or "")
            if not texto_l or any(bad in texto_l for bad in evitar):
                continue
            if t_norm == texto_l or (len(t_norm) >= 3 and t_norm in texto_l):
                words = ln.get("words") or []
                if words:
                    xs = [float(w["x"]) * sx for w in words]
                    ys = [float(w["y"]) * sy for w in words]
                    ws = [float(w["w"]) * sx for w in words]
                    hs = [float(w["h"]) * sy for w in words]
                    cx = (min(xs) + max(x + w for x, w in zip(xs, ws))) * 0.5 / float(ow)
                    cy = (min(ys) + max(y + h for y, h in zip(ys, hs))) * 0.5 / float(oh)
                    if 0.03 <= cx <= 0.97 and 0.03 <= cy <= 0.97:
                        return str(ln.get("text") or target), cx, cy
    return None


def _analizar_hud_y_salud(img_rgb: Any) -> dict[str, Any]:
    """Heurística ligera (numpy o PIL puro): detecta vida baja/enemigos en HUD y pantalla oscura."""
    mini = img_rgb.convert("RGB").resize((160, 90))
    try:
        import numpy as np

        arr = np.asarray(mini, dtype=np.float32)
        oscura = float(arr.mean()) < 14.0
        hud_corner = arr[66:, :56, :]
        r_c, g_c, b_c = hud_corner[:, :, 0], hud_corner[:, :, 1], hud_corner[:, :, 2]
        verde = int(((g_c > 120) & (g_c > r_c * 1.25) & (g_c > b_c * 1.25)).sum())
        rojo_hud = int(((r_c > 145) & (r_c > g_c * 1.55) & (r_c > b_c * 1.55)).sum())
        centro = arr[15:72, 24:136, :]
        rojo_centro = int(((centro[:, :, 0] > 165) & (centro[:, :, 0] > centro[:, :, 1] * 1.6) & (centro[:, :, 0] > centro[:, :, 2] * 1.6)).sum())
        medio = arr[32:70, :, :]
        e_izq = float(medio[:, :50, :].std())
        e_cen = float(medio[:, 55:105, :].std())
        e_der = float(medio[:, 110:, :].std())
    except ImportError:
        raw = mini.tobytes()
        total_b = len(raw) or 1
        oscura = (sum(raw[::12]) / max(1, len(raw[::12]))) < 14.0
        verde = rojo_hud = rojo_centro = 0
        for y in range(66, 90, 2):
            base = y * 160 * 3
            for x in range(0, 56, 2):
                i = base + x * 3
                r_v, g_v, b_v = raw[i], raw[i + 1], raw[i + 2]
                if g_v > 120 and g_v > r_v * 1.25 and g_v > b_v * 1.25:
                    verde += 4
                if r_v > 145 and r_v > g_v * 1.55 and r_v > b_v * 1.55:
                    rojo_hud += 4
        for y in range(15, 72, 2):
            base = y * 160 * 3
            for x in range(24, 136, 2):
                i = base + x * 3
                r_v, g_v, b_v = raw[i], raw[i + 1], raw[i + 2]
                if r_v > 165 and r_v > g_v * 1.6 and r_v > b_v * 1.6:
                    rojo_centro += 4
        e_izq = e_cen = e_der = 18.0
    rumbo_libre = 0.5
    if e_cen < 12.0 and max(e_izq, e_der) > 20.0:
        rumbo_libre = 0.22 if e_izq > e_der else 0.78
    return {
        "oscura": oscura,
        "verde_hud": verde,
        "rojo_hud": rojo_hud,
        "rojo_centro": rojo_centro,
        "rumbo_libre": rumbo_libre,
    }


def _directiva_vlm_prompt(cuaderno_txt: str, ocr_txt: str, partida: str, estancado_s: float) -> str:
    return (
        "Eres el cerebro estratégico que dirige a un jugador en tiempo real para entender el juego, "
        "leer todas las indicaciones en pantalla, hacer las misiones principales y terminar la historia.\n"
        f"{cuaderno_txt}\n"
        f"Texto visible OCR ahora: {(ocr_txt or '(sin texto)')[:420]}\n"
        f"Segundos sin cambio/avance de zona: {estancado_s:.1f}s\n"
        "REGLAS TÁCTICAS DE IDENTIFICACIÓN Y RAZONAMIENTO:\n"
        "1. ENEMIGOS HOSTILES (entidad='enemigo_hostil'): atacan, tienen barra roja de combate o son objetivo de misión (ej. Talos, Aklorianos). Usa combate_melee o combate_distancia.\n"
        "2. MONSTRUOS NEUTRALES / FAUNA PACÍFICA (entidad='monstruo_neutral'): criaturas o animales que NO están atacando ni bloquean la misión. PROHIBIDO atacarlos; usa evitar_neutral o explorar_rumbo para rodearlos.\n"
        "3. NPCs AMISTOSOS / ALDEANOS / ALIADOS (entidad='npc_amistoso'): personajes con quienes hablar o recibir misión (ej. Reina Lusica, soldados aliados, mercaderes). PROHIBIDO atacarlos; usa hablar_npc, interactuar o continuar_dialogo con botón A/ENTER.\n"
        "4. INDICACIONES DEL JUEGO: lee subtítulos, letreros de misión y tutoriales en pantalla y síguelos paso a paso.\n"
        "Devuelve SOLO un objeto JSON con valores concretos (no copies listas de opciones):\n"
        "- fase: una palabra exacta entre menu, dialogo, tutorial, cinematica, combate, exploracion, puzzle, habilidades, guardado, derrota, victoria, carga.\n"
        "- entidad: una palabra exacta entre enemigo_hostil, monstruo_neutral, npc_amistoso, objeto_interactivo, ninguno.\n"
        "- entidad_nombre: nombre o descripción breve de lo identificado (ej. 'Soldados Aklorianos', 'Reina Lusica', 'Fauna neutral', '').\n"
        "- accion: una entre clic_ocr, continuar_dialogo, hablar_npc, evitar_neutral, pulsar_boton, explorar_rumbo, combate_melee, combate_distancia, defender_esquivar, curar_habilidad, cambiar_personaje, interactuar, revisar_diario, desatascar_360, esperar.\n"
        "- rumbo_x: numero decimal de 0.0 (extremo izquierdo) a 1.0 (extremo derecho), 0.5 al centro.\n"
        "- target_xy: null o [x, y] normalizados entre 0.0 y 1.0 del botón/puerta/NPC/enemigo.\n"
        "- boton: cadena corta (A, B, Y, LT, RT, RB, LB, BACK, ENTER, SPACE) o vacia. PROHIBIDO elegir X si es menú de carga/guardado.\n"
        "- hp_estado: normal, bajo o critico.\n"
        "- indicacion_juego: texto breve de la instrucción o pista del juego leída en pantalla (o vacia).\n"
        "- mision: misión u objetivo visible (cadena vacía si no aparece).\n"
        "- zona: nombre del lugar si aparece.\n"
        "- dialogo: texto breve de diálogo visible.\n"
        "- personaje: personaje controlado (ej. Tal, Ailish, Buki, Elco) si se distingue.\n"
        "- razon: frase corta (<18 palabras) explicando qué identificaste (enemigo/NPC/neutral/indicación) y por qué actúas así."
    )


class CerebroEstrategaJuego:
    """Coordina percepción (OCR + VLM + HUD), cuaderno de campaña y directivas tácticas en paralelo."""

    def __init__(
        self,
        juego: str,
        *,
        partida: str = "continuar",
        meta: str = "",
        data_root: Path | None = None,
        usar_vlm: bool = True,
        solo_simular_ocr: bool = False,
    ) -> None:
        self.juego = juego
        self.partida = "nueva" if str(partida or "").lower().startswith("nuev") else "continuar"
        self.cuaderno = CuadernoCampana(juego, partida=self.partida, meta=meta)
        self.data_root = data_root or (RAIZ / "datos")
        self.tmp_ocr_png = self.data_root / "temporales" / "estratega-ocr.png"
        self.vlm = AutoVLMJuego(gestionar_propio=usar_vlm) if usar_vlm else None
        self.solo_simular_ocr = solo_simular_ocr

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._frame_img: Any = None
        self._frame_meta: dict[str, Any] = {}
        self._ultima_ocr_t = 0.0
        self._ultimo_det_ocr: dict[str, Any] = {"texto": "", "lineas": [], "_scale_x": 1.0, "_scale_y": 1.0}
        self._ultima_vision_ui_t = 0.0
        self._ultima_vlm_t = 0.0
        self._ultimo_diario_t = 0.0
        self._ultimo_cambio_t = time.monotonic()
        self._ultima_escena_sig = ""
        self._directiva: dict[str, Any] = {
            "fase": "exploracion",
            "entidad": "ninguno",
            "entidad_nombre": "",
            "accion": "explorar_rumbo",
            "rumbo_x": 0.5,
            "target_xy": None,
            "boton": "",
            "hp_estado": "normal",
            "personaje": "",
            "indicacion_juego": "",
            "mision": self.cuaderno.datos.get("mision_principal") or "",
            "subobjetivo": self.cuaderno.datos.get("subobjetivo_actual") or "",
            "zona": self.cuaderno.datos.get("zona_actual") or "",
            "razon": "Observando escena inicial",
            "usa_vlm": False,
            "ts": 0.0,
        }

    def iniciar(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._bucle, name="estratega-juego", daemon=True)
        self._thread.start()

    def detener(self) -> None:
        self._stop.set()
        self.cuaderno.guardar(forzar=True)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        if self.vlm is not None:
            self.vlm.cerrar()

    def actualizar_frame(self, img_rgb: Any, delta_visual: float = 0.0, enfocado: bool = True) -> None:
        with self._lock:
            self._frame_img = img_rgb
            self._frame_meta = {
                "delta": float(delta_visual),
                "enfocado": bool(enfocado),
                "ts": time.monotonic(),
            }
            if delta_visual >= 2.2:
                self._ultimo_cambio_t = time.monotonic()

    def directiva_actual(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._directiva)

    def _consultar_vision_ui_boton(
        self,
        img_rgb: Any,
        objetivos: list[str],
        *,
        evitar: tuple[str, ...] = (),
        descripcion: str = "",
        permitir_showui: bool = False,
        cooldown_s: float = 2.6,
    ) -> dict[str, Any] | None:
        """Consulta OmniParser V2 (+ ShowUI-2B si se permite) con cooldown para nunca frenar gameplay."""
        ahora = time.monotonic()
        if self.solo_simular_ocr or (ahora - self._ultima_vision_ui_t) < cooldown_s:
            return None
        self._ultima_vision_ui_t = ahora
        try:
            from . import vision_juegos_escritorio as vj
            modo = "auto_boton" if permitir_showui else "elementos"
            res = vj.pedir_vision_ui(
                modo,
                img_rgb=img_rgb,
                objetivos=objetivos,
                evitar=list(evitar) if evitar else None,
                descripcion=descripcion,
                timeout=9.0 if permitir_showui else 4.5,
            )
            hit = res.get("hit") if isinstance(res, dict) else None
            if hit and isinstance(hit.get("fx"), (int, float)) and isinstance(hit.get("fy"), (int, float)):
                return {
                    "fx": float(hit["fx"]),
                    "fy": float(hit["fy"]),
                    "texto": str(hit.get("texto") or objetivos[0] if objetivos else ""),
                    "fuente": str(res.get("fuente") or "vision-ui"),
                }
        except Exception:
            pass
        return None

    def _evaluar_frame(self, img_rgb: Any, delta_visual: float) -> None:
        ahora = time.monotonic()
        ow, oh = img_rgb.size
        hud = _analizar_hud_y_salud(img_rgb)
        det = dict(self._ultimo_det_ocr)
        if not self.solo_simular_ocr and (ahora - self._ultima_ocr_t >= 1.15):
            det = _ocr_detalles_imagen(img_rgb, self.tmp_ocr_png)
            self._ultimo_det_ocr = det
            self._ultima_ocr_t = ahora
        ocr_raw = str(det.get("texto") or "")
        ocr_n = norm_texto(ocr_raw)

        # 1. Aprender tutoriales y controles reales desde OCR inmediatamente
        rol_tut, btn_tut = self.cuaderno.aprender_de_ocr(ocr_n)
        hp_estado = "critico" if (hud["verde_hud"] == 0 and hud["rojo_hud"] > 24) else ("bajo" if hud["rojo_hud"] > 14 else "normal")
        estancado_s = ahora - self._ultimo_cambio_t

        # 2. Reglas rápidas de alta precisión sin depender del VLM (<120 ms)
        evitar_menu = ("borrar", "eliminar", "delete", "salir", "exit", "quit", "credits", "creditos")
        es_cargando_texto = any(k in ocr_n for k in ("cargando", "loading", "por favor espera", "please wait"))
        if es_cargando_texto or (hud["oscura"] and len(ocr_n) < 12 and delta_visual < 0.8 and hud.get("verde_hud", 0) == 0):
            self._fijar_directiva(fase="carga", accion="esperar", hp_estado=hp_estado, razon="Transición o pantalla de carga")
            return

        # Confirmación de salida accidental / menú peligroso
        if any(k in ocr_n for k in ("salir del juego", "exit game", "volver al menu principal", "sobrescribir", "sobreescribir")):
            caja = _buscar_caja_ocr(det, ow, oh, ["cancelar", "no", "volver", "resume", "continuar jugando"], ("si", "yes", "aceptar", "salir", "borrar"))
            if caja:
                _, fx, fy = caja
                self._fijar_directiva(fase="menu", accion="clic_ocr", target_xy=[fx, fy], razon=f"Evitando menú peligroso: {caja[0]}")
                return
            self._fijar_directiva(fase="menu", accion="pulsar_boton", boton="B", razon="Cancelar menú de salida/sobrescritura con B")
            return

        # Menú principal / título / cargar partida
        if any(k in ocr_n for k in ("nueva partida", "new game", "continuar partida", "cargar partida", "press any", "presiona cualquier", "press start", "cargar la partida guardada")):
            if any(k in ocr_n for k in ("cargar la partida guardada", "cargar partida")) and self.partida == "continuar":
                caja_si = _buscar_caja_ocr(det, ow, oh, ["si", "yes", "aceptar", "cargar"], ("no", "cancelar", "borrar", "eliminar"))
                if not caja_si:
                    v_si = self._consultar_vision_ui_boton(img_rgb, ["si", "yes", "aceptar", "cargar"], evitar=("no", "cancelar", "borrar", "eliminar"), descripcion="botón Sí o Aceptar para cargar partida", permitir_showui=False)
                    if v_si:
                        caja_si = (v_si["texto"], v_si["fx"], v_si["fy"])
                if caja_si:
                    self._fijar_directiva(fase="menu", accion="clic_ocr", target_xy=[caja_si[1], caja_si[2]], razon="Confirmar carga de partida")
                else:
                    self._fijar_directiva(fase="menu", accion="pulsar_boton", boton="DPAD_LEFT", razon="Mover cursor de No a Sí para cargar")
                return
            if any(k in ocr_n for k in ("nueva partida", "new game", "continuar partida", "continue")):
                objetivos = (
                    ["nueva partida", "new game", "empezar", "iniciar", "normal", "si", "yes"]
                    if self.partida == "nueva"
                    else ["continuar partida", "continuar", "continue", "reanudar", "cargar"]
                )
                caja = _buscar_caja_ocr(det, ow, oh, objetivos, evitar_menu)
                if not caja:
                    v_btn = self._consultar_vision_ui_boton(img_rgb, objetivos, evitar=evitar_menu, descripcion=f"opción de menú {objetivos[0]}", permitir_showui=True)
                    if v_btn:
                        caja = (v_btn["texto"], v_btn["fx"], v_btn["fy"])
                if caja:
                    self._fijar_directiva(fase="menu", accion="clic_ocr", target_xy=[caja[1], caja[2]], razon=f"Seleccionar {caja[0]}")
                else:
                    btn_m = "DPAD_DOWN" if (self.partida == "nueva" and "continuar" in ocr_n) else "A"
                    self._fijar_directiva(fase="menu", accion="pulsar_boton", boton=btn_m, razon="Navegar menú principal sin X")
                return
            self._fijar_directiva(fase="menu", accion="pulsar_boton", boton="A", razon="Pasar pantalla inicial")
            return

        # Menú de diario/mapa/habilidades abierto: leer objetivo/habilidad y volver o activar curación
        if any(k in ocr_n for k in ("diario de misiones", "quest log", "mision actual", "objetivo actual", "misiones principales")):
            self.cuaderno.registrar_observacion(fase="revisar_diario", mision=ocr_raw[:180], progreso_logrado="Misión consultada en diario")
            self._fijar_directiva(fase="menu", accion="pulsar_boton", boton="B", hp_estado=hp_estado, razon="Diario leído; regresando al juego")
            return
        if any(k in ocr_n for k in ("habilidades", "espiritus", "curar", "sanar", "beso de bruja", "v. de los espiritus")) and hp_estado != "normal":
            caja_cura = _buscar_caja_ocr(det, ow, oh, ["beso de bruja", "v. de los espiritus", "curar", "sanar", "pocion", "heal"], ("borrar", "eliminar", "salir"))
            if caja_cura:
                self._fijar_directiva(fase="habilidades", accion="clic_ocr", target_xy=[caja_cura[1], caja_cura[2]], hp_estado=hp_estado, razon=f"Activando curación: {caja_cura[0]}")
            else:
                self._fijar_directiva(fase="habilidades", accion="pulsar_boton", boton="B", hp_estado=hp_estado, razon="Cerrando menú de habilidades")
            return

        # Diálogos / prompts interactivos claros en OCR (antes que tutorial genérico para no perder diálogos de historia)
        if any(k in ocr_n for k in ("siguiente", "pulsa a para continuar", "press a to continue", "hablar", "abrir cofre")):
            if "hablar" in ocr_n or "abrir" in ocr_n:
                es_npc_prompt = "hablar" in ocr_n
                self._fijar_directiva(
                    fase="exploracion",
                    entidad="npc_amistoso" if es_npc_prompt else "objeto_interactivo",
                    entidad_nombre="NPC cercano" if es_npc_prompt else "Cofre/Objeto",
                    accion="hablar_npc" if es_npc_prompt else "interactuar",
                    boton=self.cuaderno.datos["controles_descubiertos"].get("interactuar", "A"),
                    hp_estado=hp_estado,
                    indicacion_juego=ocr_raw.splitlines()[0][:120],
                    razon="Hablar con NPC amistoso sin atacar" if es_npc_prompt else "Interactuar con cofre/objeto visible",
                )
                return
            mision_dial = ""
            if any(p in ocr_n for p in ("derrota", "ve a", "busca", "encuentra", "mision", "objetivo", "defeat", "go to", "find")):
                mision_dial = ocr_raw.splitlines()[0][:160]
            self.cuaderno.registrar_observacion(fase="dialogo", dialogo=ocr_raw[:180], mision=mision_dial)
            self._fijar_directiva(
                fase="dialogo",
                entidad="npc_amistoso",
                accion="continuar_dialogo",
                boton="A",
                hp_estado=hp_estado,
                indicacion_juego=ocr_raw.splitlines()[0][:120],
                razon="Leyendo diálogo de NPC e indicaciones",
            )
            return

        # Tutorial explícito en pantalla
        if rol_tut and btn_tut:
            self.cuaderno.registrar_observacion(fase="tutorial", progreso_logrado=f"Tutorial detectado: {rol_tut} ({btn_tut})")
            self._fijar_directiva(
                fase="tutorial",
                accion="pulsar_boton",
                boton=btn_tut,
                hp_estado=hp_estado,
                indicacion_juego=f"{rol_tut} ({btn_tut})",
                razon=f"Siguiendo indicación del juego: {rol_tut} -> {btn_tut}",
            )
            return

        # 3. Consulta estratégica VLM periódica o por cambio de escena / atasco
        sig = f"{len(ocr_n)//20}:{hud['rojo_centro']>8}"
        debe_consultar_vlm = (
            self.vlm is not None
            and (
                (ahora - self._ultima_vlm_t >= 2.8)
                or (sig != self._ultima_escena_sig and ahora - self._ultima_vlm_t >= 1.2)
                or (estancado_s > 7.5 and ahora - self._ultima_vlm_t >= 1.6)
            )
        )
        if debe_consultar_vlm and self.vlm is not None:
            self._ultima_escena_sig = sig
            self._ultima_vlm_t = ahora
            try:
                prompt = _directiva_vlm_prompt(self.cuaderno.resumen_para_vlm(), ocr_raw, self.partida, estancado_s)
                v = self.vlm.consultar(img_rgb, prompt, timeout=11.0)
                if isinstance(v, dict) and v:
                    fase = norm_texto(v.get("fase") or "exploracion")
                    accion = norm_texto(v.get("accion") or "explorar_rumbo").replace(" ", "_")
                    entidad = norm_texto(v.get("entidad") or "ninguno").replace(" ", "_")
                    if "|" in fase:
                        fase = fase.split("|")[0].strip()
                    if "|" in accion:
                        accion = accion.split("|")[0].strip()
                    if "|" in entidad:
                        entidad = entidad.split("|")[0].strip()
                    if entidad in {"enemigo", "hostil", "jefe", "boss"}:
                        entidad = "enemigo_hostil"
                    elif entidad in {"neutral", "fauna", "monstruo_pacifico", "animal"}:
                        entidad = "monstruo_neutral"
                    elif entidad in {"npc", "aliado", "aldeano", "amistoso"}:
                        entidad = "npc_amistoso"
                    elif entidad in {"cofre", "objeto", "puerta", "palanca"}:
                        entidad = "objeto_interactivo"
                    elif entidad not in {"enemigo_hostil", "monstruo_neutral", "npc_amistoso", "objeto_interactivo", "ninguno"}:
                        entidad = "ninguno"
                    entidad_nombre = str(v.get("entidad_nombre") or "").strip()[:70]
                    indicacion_v = str(v.get("indicacion_juego") or "").strip()[:140]
                    try:
                        rumbo_x = max(0.0, min(1.0, float(v.get("rumbo_x") if v.get("rumbo_x") is not None else 0.5)))
                    except (TypeError, ValueError):
                        rumbo_x = 0.5
                    tgt = v.get("target_xy")
                    if not (isinstance(tgt, list) and len(tgt) == 2):
                        tgt = None
                    else:
                        try:
                            tgt = [max(0.02, min(0.98, float(tgt[0]))), max(0.02, min(0.98, float(tgt[1])))]
                        except (TypeError, ValueError):
                            tgt = None
                    # Regla dura de razonamiento: jamás atacar a un NPC amistoso ni a un monstruo neutral
                    if entidad == "npc_amistoso" and accion in {"combate_melee", "combate_distancia"}:
                        accion = "hablar_npc"
                        fase = "exploracion" if fase == "combate" else fase
                    elif entidad == "monstruo_neutral" and accion in {"combate_melee", "combate_distancia"}:
                        accion = "evitar_neutral"
                        fase = "exploracion"
                    elif entidad == "enemigo_hostil" and accion in {"explorar_rumbo", "evitar_neutral"} and fase == "combate":
                        accion = "combate_melee"
                    boton = str(v.get("boton") or "").strip().upper()
                    if boton == "X" and fase in {"menu", "guardado"}:
                        boton = "A"
                    if entidad in {"npc_amistoso", "monstruo_neutral"} and boton in {"X", "RT", "LT"}:
                        boton = "A" if entidad == "npc_amistoso" else ""
                    mision_v = str(v.get("mision") or "").strip()
                    zona_v = str(v.get("zona") or "").strip()
                    dial_v = str(v.get("dialogo") or "").strip()
                    pers_v = str(v.get("personaje") or "").strip()
                    razon_v = str(v.get("razon") or "Guía VLM activa").strip()[:120]
                    hp_v = norm_texto(v.get("hp_estado") or hp_estado)
                    if hp_v not in {"normal", "bajo", "critico"}:
                        hp_v = hp_estado
                    self.cuaderno.registrar_observacion(
                        fase=fase,
                        mision=mision_v,
                        zona=zona_v,
                        dialogo=dial_v or indicacion_v,
                        personaje=pers_v,
                        subobjetivo=razon_v,
                    )
                    self.cuaderno.guardar()
                    self._fijar_directiva(
                        fase=fase,
                        entidad=entidad,
                        entidad_nombre=entidad_nombre,
                        accion=accion,
                        rumbo_x=rumbo_x,
                        target_xy=tgt,
                        boton=boton,
                        hp_estado=hp_v,
                        personaje=pers_v,
                        indicacion_juego=indicacion_v,
                        razon=razon_v,
                        usa_vlm=True,
                    )
                    return
            except Exception:
                pass

        # 4. Respaldo táctico sin espera VLM: diario anti-bucle / curación / desatasco / combate / rumbo
        if hp_estado == "critico":
            self._fijar_directiva(fase="combate", accion="curar_habilidad", boton=self.cuaderno.datos["controles_descubiertos"].get("habilidades", "Y"), hp_estado=hp_estado, razon="Salud crítica: cubrir y curar/habilidades")
            return
        if self.cuaderno.segundos_sin_avance() > 40.0 and (ahora - self._ultimo_diario_t > 45.0):
            btn_diario = self.cuaderno.datos["controles_descubiertos"].get("diario_misiones")
            if btn_diario and btn_diario not in {"TAB"}:
                self._ultimo_diario_t = ahora
                self._fijar_directiva(fase="revisar_diario", accion="revisar_diario", boton=btn_diario, hp_estado=hp_estado, razon="Revisar diario de misiones para reorientar campaña")
                return
        if estancado_s >= 5.5:
            # Ante bloqueo visual prolongado (menú gráfico, diálogo estilizado o botón sin texto claro), consulta OmniParser V2 / ShowUI-2B
            v_destraba = self._consultar_vision_ui_boton(
                img_rgb,
                ["continuar", "continue", "siguiente", "aceptar", "si", "yes", "jugar", "play", "hablar", "abrir", "saltar"],
                evitar=evitar_menu,
                descripcion="botón principal para continuar, aceptar, cerrar diálogo o interactuar",
                permitir_showui=(estancado_s >= 10.0),
                cooldown_s=3.5,
            )
            if v_destraba:
                self._fijar_directiva(
                    fase="menu",
                    accion="clic_ocr",
                    target_xy=[v_destraba["fx"], v_destraba["fy"]],
                    hp_estado=hp_estado,
                    razon=f"{v_destraba['fuente']}: clic en «{v_destraba['texto'][:35]}»",
                )
                return
        if estancado_s >= 7.5:
            self._fijar_directiva(fase="exploracion", entidad="ninguno", entidad_nombre="", accion="desatascar_360", rumbo_x=0.82 if int(ahora) % 2 == 0 else 0.18, hp_estado=hp_estado, razon="Sin avance visual: girar y rodear obstáculo")
            return
        if hud["rojo_centro"] >= 10:
            self._fijar_directiva(fase="combate", entidad="enemigo_hostil", entidad_nombre="Enemigo en mira", accion="combate_melee", rumbo_x=0.5, hp_estado=hp_estado, razon="Enemigo hostil detectado en zona central")
            return
        self._fijar_directiva(
            fase="exploracion",
            entidad="ninguno",
            entidad_nombre="",
            accion="explorar_rumbo",
            rumbo_x=hud["rumbo_libre"],
            hp_estado=hp_estado,
            razon="Avance guiado por espacio abierto",
        )

    def _fijar_directiva(self, **campos: Any) -> None:
        with self._lock:
            self._directiva.update(campos)
            self._directiva["mision"] = self.cuaderno.datos.get("mision_principal") or ""
            self._directiva["subobjetivo"] = self.cuaderno.datos.get("subobjetivo_actual") or ""
            self._directiva["zona"] = self.cuaderno.datos.get("zona_actual") or ""
            self._directiva["ts"] = time.monotonic()

    def _bucle(self) -> None:
        while not self._stop.is_set():
            img = None
            meta: dict[str, Any] = {}
            with self._lock:
                img = self._frame_img
                meta = dict(self._frame_meta)
            if img is not None and meta.get("enfocado", True) and (time.monotonic() - meta.get("ts", 0.0) < 4.0):
                try:
                    self._evaluar_frame(img, float(meta.get("delta") or 0.0))
                except Exception:
                    pass
            self.cuaderno.guardar()
            self._stop.wait(0.35)
