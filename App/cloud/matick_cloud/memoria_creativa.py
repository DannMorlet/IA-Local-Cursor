"""Memoria Evolutiva Creativa para Diseño 3D (Blender 5.3 + FreeCAD 1.1.4) y PDFs de Matick Studio LM.

Dos propósitos reales y medibles:
1. Aprender en cada ejecución qué funcionó mejor (técnicas, métodos `kit.*`/`cad.*`, parámetros de maquetación PDF,
   correcciones de Morlet y errores a evitar) para elevar objetivamente la calidad en cada nueva creación.
2. Permitir pedidos abiertos o al azar («hazme un modelo 3D», «sorpréndeme en 3D», «hazme un PDF») usando los
   últimos gustos, categorías, estilos y proyectos reales de Morlet sin repetir títulos anteriores.
"""
from __future__ import annotations

import ast
import datetime as _dt
import json
import random
import re
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
ARCHIVO_MEMORIA_3D = RAIZ / "datos" / "blender" / "memoria_3d.json"
ARCHIVO_LECCIONES_3D = RAIZ / "datos" / "blender" / "lecciones_3d.json"
ARCHIVO_MEMORIA_PDF = RAIZ / "datos" / "documentos" / "pdf" / "memoria_pdf.json"
CARPETA_3D_BLENDER = RAIZ / "Descargas +" / "Modelos 3D" / "Blender"
CARPETA_3D_FREECAD = RAIZ / "Descargas +" / "Modelos 3D" / "FreeCAD"
CARPETA_DOCS_PDF = RAIZ / "Descargas +" / "Documentos"

_LOCK_3D = threading.Lock()
_LOCK_PDF = threading.Lock()


def _norm(texto: Any) -> str:
    n = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in n if not unicodedata.combining(c))


def _leer_json(ruta: Path, defecto: Any = None) -> Any:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def _escribir_json(ruta: Path, data: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(ruta)


def _nivel_maestria(total: int, promedio: float) -> dict[str, Any]:
    if total <= 0:
        return {"nivel": 1, "etiqueta": "Inicial", "promedio": 0.0}
    if total >= 12 and promedio >= 86:
        return {"nivel": 5, "etiqueta": "Maestro", "promedio": round(promedio, 1)}
    if total >= 7 and promedio >= 78:
        return {"nivel": 4, "etiqueta": "Experto", "promedio": round(promedio, 1)}
    if total >= 4 and promedio >= 70:
        return {"nivel": 3, "etiqueta": "Avanzado", "promedio": round(promedio, 1)}
    if total >= 2 and promedio >= 58:
        return {"nivel": 2, "etiqueta": "En progreso", "promedio": round(promedio, 1)}
    return {"nivel": 1, "etiqueta": "Aprendiendo", "promedio": round(promedio, 1)}


def _tendencia_scores(historial: list[dict[str, Any]]) -> float:
    scores = [float(x.get("score") or 0) for x in historial if isinstance(x.get("score"), (int, float))]
    if len(scores) < 4:
        return 0.0
    mitad = max(1, len(scores) // 2)
    recientes = scores[-mitad:]
    previos = scores[:-mitad]
    return round((sum(recientes) / len(recientes)) - (sum(previos) / len(previos)), 1)


# ==============================================================================
# 1. MEMORIA EVOLUTIVA 3D (BLENDER 5.3.0 + FREECAD 1.1.4)
# ==============================================================================

_CATEGORIAS_3D: dict[str, tuple[str, tuple[str, ...]]] = {
    "arquitectura_moderna": (
        "Arquitectura moderna",
        ("casa", "villa", "residencia", "edificio", "fachada", "alberca", "piscina", "balcon", "minimalista", "infonavit", "departamento", "cabana", "torre"),
    ),
    "personaje_humanoide": (
        "Personajes 3D",
        ("personaje", "humanoide", "mini clare", "clare", "kat", "chica", "chico", "guerrero", "heroe", "estatua", "busto", "capucha", "avatar", "muñec", "munec"),
    ),
    "vehiculo_moto": (
        "Motos y vehículos",
        ("moto", "motocicleta", "dt150", "italika", "coche", "auto", "carro", "camioneta", "motor", "carburador", "llanta", "escape", "nave", "avion", "drone"),
    ),
    "mecha_robot": (
        "Mechas y robots",
        ("robot", "mecha", "optimus", "armadura", "casco", "exoesqueleto", "iron man", "mark", "androide", "cyber", "dron"),
    ),
    "criatura_animal": (
        "Criaturas y animales",
        ("pikachu", "pantera", "lobo", "perro", "gato", "dragon", "leon", "aguila", "dinosaurio", "pokemon", "animal", "criatura", "unicornio", "caballo"),
    ),
    "producto_cad": (
        "Piezas CAD e impresión 3D",
        ("freecad", "cad", "soporte", "carcasa", "engranaje", "brida", "pieza", "mecanismo", "caja", "organizador", "llavero", "base", "step", "impresion", "parametric"),
    ),
    "escena_fantasia": (
        "Escenas y utilería",
        ("espada", "escudo", "castillo", "templo", "escena", "diorama", "lampara", "escritorio", "setup", "pc gamer", "silla", "mesa", "trofeo"),
    ),
}

_ESTILOS_3D: dict[str, tuple[str, ...]] = {
    "lujo contemporáneo": ("lujo", "lujosa", "contemporane", "elegante", "premium", "moderna", "moderno"),
    "realista HD": ("realista", "hiperrealista", "ultra detallad", "alta fidelidad", "cine", "documental", "escultura"),
    "minimalista limpio": ("minimalista", "limpio", "geometric", "sobrio"),
    "estilizado / coleccionable": ("estilizad", "chibi", "anime", "coleccionable", "figura", "tiern", "bonit"),
    "industrial / mecánico": ("industrial", "mecanic", "parametric", "ingenieria", "impresion 3d", "funcional"),
    "cyberpunk / neón": ("cyberpunk", "neon", "futurista", "sci-fi", "holograma"),
}

_MATERIALES_3D: dict[str, tuple[str, ...]] = {
    "cristal y ventanales": ("cristal", "vidrio", "ventana", "ventanal", "balcon"),
    "madera natural": ("madera", "roble", "nogal", "cedro", "deck"),
    "metal y aluminio": ("metal", "acero", "aluminio", "cromo", "hierro", "titanio"),
    "concreto arquitectónico": ("concreto", "cemento", "piedra", "marmol", "estuco"),
    "agua / alberca": ("agua", "alberca", "piscina", "fuente"),
    "tela / cuero / peluche": ("tela", "cuero", "peluche", "capucha", "cabello", "pelaje"),
    "emisivo / iluminación LED": ("led", "neon", "emisivo", "brillo", "iluminacion", "faros"),
}

_RUIDO_TEMA_3D = re.compile(
    r"(?:desde chat local|dialogo_pc|if the task is open|eso no se parece|nada que ver|hazlo bien|aun no se parece)",
    re.I,
)

# Catálogo creativo rico para pedidos abiertos/al azar (nunca genérico ni plano)
_IDEAS_SORPRESA_3D: dict[str, list[tuple[str, str]]] = {
    "arquitectura_moderna": [
        (
            "Villa Minimalista en Voladizo con Alberca Infinita",
            "Crea un modelo 3D arquitectónico en Blender de una villa moderna de lujo de dos niveles en voladizo, "
            "con ventanales amplios de cristal tintado, terraza superior con pérgola de madera natural, barandales de vidrio, "
            "alberca infinita con agua azul cristalina, muros en contraste de concreto blanco y piedra gris, jardín minimalista "
            "con jardineras y cálida iluminación LED arquitectónica.",
        ),
        (
            "Loft Contemporáneo con Patio Interior y Techo de Madera",
            "Crea un modelo 3D arquitectónico en Blender de una residencia contemporánea de dos plantas con fachada asimétrica, "
            "celosías de madera cálida, acceso techado con columnas metálicas oscuras, balcón panorámico de cristal, "
            "espejo de agua en la entrada y escalera exterior flotante.",
        ),
        (
            "Cabaña Alpina Moderna de Cristal y Acero Negro",
            "Crea un modelo 3D arquitectónico en Blender de una cabaña moderna tipo A-frame de lujo con fachada frontal de cristal, "
            "estructura de acero negro mate, revestimiento de madera de cedro, terraza elevada con barandal limpio y chimenea exterior de piedra.",
        ),
    ],
    "vehiculo_moto": [
        (
            "Motocicleta Deportiva Urbana 150cc Detallada",
            "Crea un modelo 3D detallado en Blender de una motocicleta urbana deportiva estilo street 150cc con chasis tubular, "
            "motor monocilíndrico con aletas de enfriamiento y tapa de clutch metálica, tanque esculpido con pintura metálica brillante, "
            "horquilla delantera invertida, escape cromado lateral, faro LED moderno, rines de aleación y llantas de goma con dibujo.",
        ),
        (
            "Motor Monocilíndrico 4 Tiempos en Corte Técnico",
            "Crea un modelo 3D mecánico detallado en Blender de un motor monocilíndrico de motocicleta de 4 tiempos con bloque de aluminio fundido, "
            "cilindro con aletas de refrigeración, culata con tapa de punterías, carburador con filtro cónico, tubo de escape cromado, "
            "tornillería hexagonal visible y base de exhibición metálica.",
        ),
        (
            "Auto Deportivo Futurista Concepto GT",
            "Crea un modelo 3D en Blender de un automóvil deportivo concepto GT con carrocería aerodinámica esculpida en pintura metálica azul medianoche, "
            "cabina panorámica de cristal ahumado, difusor trasero, alerón integrado, faros LED afilados y rines deportivos con pinzas de freno rojas.",
        ),
    ],
    "personaje_humanoide": [
        (
            "Exploradora Estilizada con Capucha y Mochila Táctica",
            "Crea un modelo 3D completo 360° en Blender de una personaje estilizada aventurera con rostro detallado, cabello recogido, "
            "capucha abierta con forro contrastante, chamarra corta con correas de cuero y hebillas metálicas, mochila trasera con bolsillos, "
            "guantes sin dedos y botas detalladas sobre una base circular de exhibición.",
        ),
        (
            "Guerrero Cibernético Estilizado con Capa Corta",
            "Crea un modelo 3D completo 360° en Blender de un personaje futurista estilizado con peto modular biselado, hombreras asimétricas, "
            "visor luminoso cyan, cinturón táctico con compartimentos, capa corta asimétrica en la espalda y postura heroica firme.",
        ),
    ],
    "mecha_robot": [
        (
            "Mecha Explorador Articulado Serie MX-07",
            "Crea un modelo 3D hard-surface detallado en Blender de un robot mecha bípedo articulado estilo ingeniería industrial, "
            "con cabina blindada en el torso, visor emisivo cian, hombreras trapeciales biseladas, pistones hidráulicos en rodillas y codos, "
            "antenas de comunicación en la espalda, propulsores traseros y acabado en pintura mate, acero cepillado y acentos naranja.",
        ),
        (
            "Dron Autónomo Cuadricóptero de Inspección Pro",
            "Crea un modelo 3D detallado en Blender de un dron cuadricóptero profesional con chasis aerodinámico de fibra oscura, "
            "cuatro brazos tubulares con motores brushless, hélices perfiladas, cámara gimbal frontal de tres ejes con lente de vidrio, "
            "tren de aterrizaje y luces LED de navegación.",
        ),
    ],
    "criatura_animal": [
        (
            "Pantera Negra Esculpida sobre Roca Volcánica",
            "Crea una escultura 3D orgánica detallada en Blender de una pantera negra en pose de acecho sobre una roca volcánica angular, "
            "con musculatura estilizada en hombros y lomo, cabeza esculpida con orejas alertas, ojos ámbar luminosos y cola curva fluida.",
        ),
        (
            "Dragón Mecánico-Orgánico Guardián en Pedestal",
            "Crea un modelo 3D detallado en Blender de un pequeño dragón guardián estilizado sobre un pedestal octogonal, "
            "con alas desplegadas con nervaduras, crestas dorsales, escamas contrastantes en bronce oscuro y detalles emisivos turquesa.",
        ),
    ],
    "producto_cad": [
        (
            "Soporte Ergonómico Paramétrico de Escritorio para Smartphone",
            "Diseña en FreeCAD una base paramétrica imprimible en 3D para smartphone (en milímetros) con ángulo de inclinación de 62°, "
            "ranura inferior pasacables centrada para cargador USB-C, pestaña frontal antideslizante con chaflanes suaves, "
            "costillas traseras de refuerzo estructural y orificio trasero para gestión de cable.",
        ),
        (
            "Reductor Planetario Compacto con Engranajes y Carcasa",
            "Diseña en FreeCAD un mecanismo CAD paramétrico compacto (en milímetros) de carcasa cilíndrica con brida de montaje de 4 barrenos avellanados, "
            "engranaje solar central con chavetero, engranajes satélite y tapa superior atornillada lista para impresión 3D.",
        ),
        (
            "Organizador Modular de Escritorio para Herramientas y USB",
            "Diseña en FreeCAD un organizador modular de escritorio imprimible en 3D (en milímetros) con compartimentos escalonados, "
            "ranuras calibradas para memorias USB y tarjetas microSD, base con chaflán perimetral y cavidad frontal para notas.",
        ),
    ],
    "escena_fantasia": [
        (
            "Estación Creativa Minimalista de Escritorio con Monitor Curvo",
            "Crea un modelo 3D en Blender de un escritorio creativo moderno de madera y acero negro con monitor ultrawide curvo, "
            "teclado mecánico compacto, micrófono en brazo articulado, lámpara arquitectónica cálida, bocinas de estudio y una planta en maceta cerámica.",
        ),
        (
            "Lámpara Escultórica Geométrica de Mesa",
            "Crea un modelo 3D de diseño industrial en Blender de una lámpara de mesa escultórica con base de concreto texturizado, "
            "aros concéntricos de latón cepillado y difusor central de vidrio esmerilado con luz cálida suave.",
        ),
    ],
}


def _clasificar_categoria_3d(texto: str, motor: str = "blender") -> str:
    n = _norm(texto)
    if motor == "freecad" and not any(k in n for k in ("casa", "villa", "personaje", "robot", "mecha", "moto")):
        return "producto_cad"
    for cat, (_lbl, kws) in _CATEGORIAS_3D.items():
        if any(kw in n for kw in kws):
            return cat
    return "producto_cad" if motor == "freecad" else "general"


def _extraer_rasgos_3d(texto: str, motor: str = "blender") -> dict[str, Any]:
    n = _norm(texto)
    cat = _clasificar_categoria_3d(texto, motor=motor)
    estilos = [est for est, kws in _ESTILOS_3D.items() if any(kw in n for kw in kws)]
    materiales = [mat for mat, kws in _MATERIALES_3D.items() if any(kw in n for kw in kws)]
    return {"categoria": cat, "estilos": estilos, "materiales": materiales}


def _limpiar_tema_3d(texto: str) -> str:
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not t or _RUIDO_TEMA_3D.search(t):
        return ""
    return t[:100]


def _extraer_metodos_script(codigo: str, prefijo: str = "kit") -> list[str]:
    metodos: list[str] = []
    try:
        arbol = ast.parse(codigo or "")
        vistos: set[str] = set()
        for nodo in ast.walk(arbol):
            if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute):
                if isinstance(nodo.func.value, ast.Name) and nodo.func.value.id == prefijo:
                    nm = str(nodo.func.attr)
                    if nm not in vistos:
                        vistos.add(nm)
                        metodos.append(nm)
    except SyntaxError:
        pass
    return metodos[:14]


def calcular_score_3d(info: dict[str, Any] | None, motor: str = "blender") -> int:
    """Puntaje objetivo de calidad 3D (0-100) basado en métricas reales del motor."""
    d = info if isinstance(info, dict) else {}
    if motor == "freecad":
        score = 0
        solidos = int(d.get("solidos") or 0)
        piezas = int(d.get("piezas") or d.get("objetos") or 0)
        caras = int(d.get("caras_brep") or 0)
        avisos = len(d.get("avisos") or [])
        if d.get("all_shapes_valid") and solidos > 0:
            score += 32
        elif solidos > 0:
            score += 18
        score += min(24, piezas * 3)
        score += min(14, caras // 8)
        if d.get("glb") and d.get("vista"):
            score += 16
        elif d.get("vista") or d.get("step"):
            score += 10
        if d.get("verificado"):
            score += 14
        score -= min(18, avisos * 5)
        return max(10, min(100, int(round(score))))

    # Blender
    score = 0
    cal = d.get("calidad_diseno") if isinstance(d.get("calidad_diseno"), dict) else {}
    piezas = int(cal.get("objetos_malla") or d.get("objetos") or d.get("piezas") or 0)
    poligonos = int(d.get("poligonos") or d.get("caras") or 0)
    mats = int(cal.get("materiales_distintos") or 0)
    avisos = len(d.get("avisos") or [])
    if d.get("verificado"):
        score += 24
    elif d.get("vista"):
        score += 12
    if piezas >= 32:
        score += 24
    elif piezas >= 18:
        score += 18
    elif piezas >= 8:
        score += 12
    elif piezas >= 1:
        score += 6
    if poligonos >= 4000:
        score += 15
    elif poligonos >= 1200:
        score += 11
    elif poligonos >= 300:
        score += 7
    elif poligonos > 0:
        score += 4
    if mats >= 6:
        score += 15
    elif mats >= 3:
        score += 11
    elif mats >= 1:
        score += 6
    else:
        # En meta.json viejos no se guardaba materiales_distintos: estimar moderado si hubo piezas ricas
        score += 8 if piezas >= 15 else 4
    sil = d.get("silueta") if isinstance(d.get("silueta"), dict) else {}
    fid = sil.get("puntaje_fidelidad")
    if isinstance(fid, (int, float)) and fid > 0:
        score += int(round(max(0.0, min(1.0, float(fid))) * 22))
    else:
        score += 16 if d.get("glb") else 10
    score -= min(18, avisos * 4)
    return max(10, min(100, int(round(score))))


def _memoria_3d_vacia() -> dict[str, Any]:
    return {
        "version": 2,
        "actualizado": time.time(),
        "categorias_pesos": {},
        "estilos_pesos": {},
        "materiales_pesos": {},
        "motores_pesos": {"blender": 1.0, "freecad": 0.5},
        "mejores_por_categoria": {},
        "errores_blender": {},
        "errores_freecad": {},
        "correcciones_usuario": [],
        "notas_gustos": [],
        "historial": [],
    }


def _registrar_en_mem_3d(
    mem: dict[str, Any],
    *,
    motor: str = "blender",
    pedido: str = "",
    titulo: str = "",
    categoria: str = "",
    score: int = 75,
    piezas: int = 0,
    materiales_n: int = 0,
    poligonos: int = 0,
    metodos: list[str] | None = None,
    errores_evitar: list[str] | None = None,
    queja_usuario: str = "",
    nota_gusto: str = "",
    fecha: str = "",
) -> None:
    mot = "freecad" if motor == "freecad" else "blender"
    texto_anal = f"{pedido} {titulo}".strip()
    rasgos = _extraer_rasgos_3d(texto_anal, motor=mot)
    cat = categoria if (categoria and categoria != "general") else rasgos["categoria"]
    if cat and cat != "general":
        mem["categorias_pesos"][cat] = round(float(mem["categorias_pesos"].get(cat, 0.0)) + 1.5, 2)
    for est in rasgos["estilos"]:
        mem["estilos_pesos"][est] = round(float(mem["estilos_pesos"].get(est, 0.0)) + 1.5, 2)
    for mat in rasgos["materiales"]:
        mem["materiales_pesos"][mat] = round(float(mem["materiales_pesos"].get(mat, 0.0)) + 1.5, 2)
    mem["motores_pesos"][mot] = round(float(mem["motores_pesos"].get(mot, 0.0)) + 1.0, 2)

    # Registrar errores técnicos con contador de frecuencia
    campo_err = "errores_freecad" if mot == "freecad" else "errores_blender"
    errs_map = mem.setdefault(campo_err, {})
    for err in (errores_evitar or []):
        limpio = re.sub(r"\s+", " ", str(err or "")).strip()[:170]
        # Quitar rutas absolutas específicas de proyecto para agrupar el error técnico real
        limpio = re.sub(r'File\s+"[^"]+"', 'File "<script>"', limpio)
        if limpio and len(limpio) >= 8:
            errs_map[limpio] = int(errs_map.get(limpio, 0)) + 1
    if len(errs_map) > 25:
        top_e = sorted(errs_map.items(), key=lambda kv: kv[1], reverse=True)[:25]
        mem[campo_err] = dict(top_e)

    if queja_usuario:
        q = re.sub(r"\s+", " ", str(queja_usuario)).strip()[:180]
        if q and not _RUIDO_TEMA_3D.search(q):
            corrs = list(mem.get("correcciones_usuario") or [])
            regla = f"[{cat}/{mot}] Corregido tras pedir: {q}"
            if regla not in corrs:
                corrs.append(regla)
            mem["correcciones_usuario"] = corrs[-14:]

    if nota_gusto:
        ng = re.sub(r"\s+", " ", str(nota_gusto)).strip()[:180]
        if ng:
            notas = list(mem.get("notas_gustos") or [])
            if ng not in notas:
                notas.append(ng)
            mem["notas_gustos"] = notas[-12:]

    # Actualizar mejor marca por categoría+motor para elevar el estándar progresivamente
    clave_cat = f"{mot}:{cat}"
    prev_mejor = (mem.get("mejores_por_categoria") or {}).get(clave_cat)
    met_clean = [str(m) for m in (metodos or []) if str(m)][:12]
    if score >= 50 and (not isinstance(prev_mejor, dict) or score >= int(prev_mejor.get("score") or 0)):
        mem.setdefault("mejores_por_categoria", {})[clave_cat] = {
            "score": int(score),
            "piezas": int(piezas),
            "materiales": int(materiales_n),
            "poligonos": int(poligonos),
            "metodos": met_clean or (prev_mejor.get("metodos") if isinstance(prev_mejor, dict) else []),
            "fecha": fecha or _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

    tit_limpio = _limpiar_tema_3d(titulo)
    if tit_limpio:
        hist = list(mem.get("historial") or [])
        hist.append({
            "titulo": tit_limpio,
            "categoria": cat,
            "motor": mot,
            "score": int(score),
            "piezas": int(piezas),
            "poligonos": int(poligonos),
            "fecha": fecha or _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "ts": time.time(),
        })
        mem["historial"] = hist[-30:]
    mem["actualizado"] = time.time()


def _limpiar_lecciones_3d_ruido() -> None:
    """Elimina entradas contaminadas por logs del chat en datos/blender/lecciones_3d.json."""
    lecs = _leer_json(ARCHIVO_LECCIONES_3D)
    if not isinstance(lecs, list):
        return
    limpias = [x for x in lecs if isinstance(x, dict) and not _RUIDO_TEMA_3D.search(str(x.get("tema") or ""))]
    if len(limpias) != len(lecs):
        try:
            _escribir_json(ARCHIVO_LECCIONES_3D, limpias)
        except OSError:
            pass


def _cargar_memoria_3d(*, forzar_reconstruccion: bool = False) -> dict[str, Any]:
    with _LOCK_3D:
        if not forzar_reconstruccion:
            mem = _leer_json(ARCHIVO_MEMORIA_3D)
            if isinstance(mem, dict) and mem.get("version") == 2 and isinstance(mem.get("categorias_pesos"), dict):
                return mem

        _limpiar_lecciones_3d_ruido()
        mem = _memoria_3d_vacia()

        # 1. Auto-sembrar desde proyectos reales de Blender y FreeCAD en Descargas +\Modelos 3D
        for mot, carpeta in (("blender", CARPETA_3D_BLENDER), ("freecad", CARPETA_3D_FREECAD)):
            if not carpeta.is_dir():
                continue
            metas = sorted(carpeta.rglob("meta.json"), key=lambda p: p.stat().st_mtime)[-24:]
            for mf in metas:
                d = _leer_json(mf)
                if not isinstance(d, dict) or not d.get("titulo"):
                    continue
                tit = _limpiar_tema_3d(str(d.get("titulo") or ""))
                if not tit:
                    continue
                script_file = mf.parent / ("script_freecad.py" if mot == "freecad" else "script_modelo.py")
                metodos = []
                if script_file.is_file():
                    try:
                        metodos = _extraer_metodos_script(script_file.read_text(encoding="utf-8", errors="replace"), "cad" if mot == "freecad" else "kit")
                    except OSError:
                        pass
                cal = d.get("calidad_diseno") if isinstance(d.get("calidad_diseno"), dict) else {}
                _registrar_en_mem_3d(
                    mem,
                    motor=mot,
                    pedido=tit,
                    titulo=tit,
                    score=calcular_score_3d(d, motor=mot),
                    piezas=int(cal.get("objetos_malla") or d.get("objetos") or d.get("piezas") or 0),
                    materiales_n=int(cal.get("materiales_distintos") or 0),
                    poligonos=int(d.get("poligonos") or d.get("caras") or 0),
                    metodos=metodos,
                    fecha=str(d.get("fecha") or ""),
                )

        # 2. Enriquecer con errores técnicos reales de datos/blender/lecciones_3d.json
        lecs = _leer_json(ARCHIVO_LECCIONES_3D)
        if isinstance(lecs, list):
            for lec in reversed(lecs[-20:]):
                if not isinstance(lec, dict):
                    continue
                errs = lec.get("errores_evitar") or []
                tema = _limpiar_tema_3d(str(lec.get("tema") or ""))
                if errs or tema:
                    _registrar_en_mem_3d(
                        mem,
                        motor="blender",
                        pedido=tema,
                        titulo="",  # no duplicar en historial si ya vino de meta.json
                        categoria=str(lec.get("categoria") or ""),
                        score=76,
                        metodos=lec.get("metodos") or [],
                        errores_evitar=errs,
                    )

        _escribir_json(ARCHIVO_MEMORIA_3D, mem)
        return mem


def registrar_proyecto_3d(
    motor: str,
    pedido: str,
    info: dict[str, Any] | None,
    codigo: str = "",
    *,
    errores_corregidos: list[str] | None = None,
    problemas_auditoria: list[str] | None = None,
    es_correccion: bool = False,
    queja_usuario: str = "",
) -> dict[str, Any]:
    """Registra un proyecto 3D terminado (Blender o FreeCAD) para evolucionar la memoria 3D."""
    mot = "freecad" if motor == "freecad" else "blender"
    d = info if isinstance(info, dict) else {}
    score = calcular_score_3d(d, motor=mot)
    metodos = _extraer_metodos_script(codigo, "cad" if mot == "freecad" else "kit")
    errs_tot = list(errores_corregidos or []) + [f"Auditoría: {p}" for p in (problemas_auditoria or [])[:2]]
    cal = d.get("calidad_diseno") if isinstance(d.get("calidad_diseno"), dict) else {}
    with _LOCK_3D:
        mem = _leer_json(ARCHIVO_MEMORIA_3D)
        if not (isinstance(mem, dict) and mem.get("version") == 2):
            mem = _memoria_3d_vacia()
        _registrar_en_mem_3d(
            mem,
            motor=mot,
            pedido=pedido,
            titulo=str(d.get("titulo") or pedido),
            score=score,
            piezas=int(cal.get("objetos_malla") or d.get("objetos") or d.get("piezas") or 0),
            materiales_n=int(cal.get("materiales_distintos") or 0),
            poligonos=int(d.get("poligonos") or d.get("caras") or 0),
            metodos=metodos,
            errores_evitar=errs_tot,
            queja_usuario=(queja_usuario or pedido) if es_correccion else "",
            fecha=str(d.get("fecha") or ""),
        )
        _escribir_json(ARCHIVO_MEMORIA_3D, mem)
    return {"score": score, "resumen": _resumen_memoria_3d(mem)}


def _resumen_memoria_3d(mem: dict[str, Any]) -> dict[str, Any]:
    cats = sorted((mem.get("categorias_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    ests = sorted((mem.get("estilos_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    mats = sorted((mem.get("materiales_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    hist = list(mem.get("historial") or [])
    scores = [int(x.get("score") or 0) for x in hist if x.get("score") is not None]
    prom = (sum(scores) / len(scores)) if scores else 0.0
    maestria = _nivel_maestria(len(hist), prom)
    errs_bl = sorted((mem.get("errores_blender") or {}).items(), key=lambda kv: kv[1], reverse=True)
    errs_fc = sorted((mem.get("errores_freecad") or {}).items(), key=lambda kv: kv[1], reverse=True)
    return {
        "nivel_maestria": maestria,
        "tendencia_score": _tendencia_scores(hist),
        "total_proyectos": len(hist),
        "categorias_favoritas": [{"id": k, "nombre": _CATEGORIAS_3D.get(k, (k, ()))[0], "peso": v} for k, v in cats[:5]],
        "estilos_favoritos": [k for k, _ in ests[:5]],
        "materiales_favoritos": [k for k, _ in mats[:5]],
        "lecciones_blender": len(errs_bl) + len([k for k in (mem.get("mejores_por_categoria") or {}) if k.startswith("blender:")]),
        "lecciones_freecad": len(errs_fc) + len([k for k in (mem.get("mejores_por_categoria") or {}) if k.startswith("freecad:")]),
        "errores_evitados_top": [k for k, _ in (errs_bl[:3] + errs_fc[:2])],
        "correcciones_usuario": list(mem.get("correcciones_usuario") or [])[-5:],
        "notas_gustos": list(mem.get("notas_gustos") or [])[-6:],
        "ultimos_proyectos": [{"titulo": x.get("titulo"), "motor": x.get("motor"), "score": x.get("score"), "categoria": x.get("categoria")} for x in hist[-6:]][::-1],
    }


def contexto_evolutivo_3d(pedido: str = "", *, motor: str = "blender", memoria: dict[str, Any] | None = None) -> str:
    """Bloque de aprendizaje técnico + preferencias para inyectar en el prompt de Blender o FreeCAD."""
    mem = memoria if isinstance(memoria, dict) else _cargar_memoria_3d()
    mot = "freecad" if motor == "freecad" else "blender"
    cat = _clasificar_categoria_3d(pedido, motor=mot)
    res = _resumen_memoria_3d(mem)
    pref = "cad" if mot == "freecad" else "kit"

    lineas = [
        f"=== MEMORIA EVOLUTIVA 3D ({mot.upper()} · Nivel {res['nivel_maestria']['etiqueta']} · promedio {res['nivel_maestria']['promedio']}/100) ===",
        "- REGLA DE ORO: aplica la TÉCNICA aprendida para superar el nivel anterior; PROHIBIDO reciclar o copiar modelos viejos, diseña desde cero para el pedido actual.",
    ]
    mejor = (mem.get("mejores_por_categoria") or {}).get(f"{mot}:{cat}")
    if isinstance(mejor, dict) and mejor.get("score"):
        mets = ", ".join(f"{pref}.{m}" for m in (mejor.get("metodos") or [])[:8])
        lineas.append(
            f"- Estándar mínimo alcanzado en «{_CATEGORIAS_3D.get(cat, (cat, ()))[0]}»: {mejor['score']}/100 "
            f"({mejor.get('piezas', 0)} piezas"
            + (f", {mejor.get('materiales', 0)} materiales PBR" if mot == "blender" and mejor.get("materiales") else "")
            + "). SUPERAR este estándar con más limpieza geométrica, proporciones exactas y detalle real."
            + (f" Métodos efectivos: {mets}." if mets else "")
        )
    if res["estilos_favoritos"] or res["materiales_favoritos"]:
        lineas.append(
            f"- Gustos estéticos recientes de Morlet: estilos [{', '.join(res['estilos_favoritos'][:3]) or 'equilibrado'}]; "
            f"materiales [{', '.join(res['materiales_favoritos'][:4]) or 'PBR contrastados'}]."
        )
    if res["notas_gustos"]:
        lineas.append("- Notas explícitas de Morlet: " + " | ".join(res["notas_gustos"][-3:]))
    corrs = list(mem.get("correcciones_usuario") or [])[-3:]
    for c in corrs:
        lineas.append(f"- Corrección previa de Morlet (no repetir fallo): {c}")

    errs_map = mem.get("errores_freecad" if mot == "freecad" else "errores_blender") or {}
    for err, veces in sorted(errs_map.items(), key=lambda kv: kv[1], reverse=True)[:5]:
        lineas.append(f"- Error técnico aprendido ({veces}x, PROHIBIDO repetir): {err}")
    return "\n".join(lineas)


def es_pedido_3d_abierto(texto: str) -> bool:
    """Detecta pedidos 3D sin objeto específico («hazme un modelo 3D», «sorpréndeme en 3D», «crea algo en FreeCAD»)."""
    n = _norm(texto).strip()
    if not n or len(n) > 220:
        return False
    if not re.search(r"\b(3d|blender|freecad|cad|modelo\s+3d|escultura\s+3d)\b", n):
        return False
    if re.search(r"\b(sorprend\w*|al azar|aleatori\w*|lo que quieras|como quieras|con mi memoria|con mi estilo|otro modelo 3d|otra pieza|algo nuevo en 3d|algo chido en 3d|algo en blender|algo en freecad|algo en 3d)\b", n):
        return True
    # Quitar palabras de comando y ver si quedó algún objeto concreto
    limpio = re.sub(
        r"\b(por favor|porfa|oye|matick|haz|hazme|has|crea|creame|genera|generame|modela|modelame|disena|disename|"
        r"construye|arma|armame|un|una|otro|otra|nuevo|nueva|algo|bonit[oa]|chido|padre|epico|genial|"
        r"modelo|diseno|escena|figura|pieza|objeto|proyecto|en|con|usando|para|mi|el|la|de|3d|blender|freecad|cad|"
        r"interactivo|real|hd|por|favor|pc)\b",
        " ",
        n,
    )
    restantes = [w for w in re.findall(r"[a-z]{3,}", limpio) if len(w) >= 3]
    return len(restantes) == 0


def elegir_idea_3d_desde_memoria(*, motor: str = "blender", memoria: dict[str, Any] | None = None) -> dict[str, Any]:
    """Elige al azar pero ponderado a los últimos gustos 3D de Morlet, evitando repetir proyectos recientes."""
    mem = memoria if isinstance(memoria, dict) else _cargar_memoria_3d()
    mot = "freecad" if motor == "freecad" else "blender"
    hist = list(mem.get("historial") or [])
    recientes = {_norm(x.get("titulo") or "") for x in hist[-8:]}
    ultima_cat = hist[-1].get("categoria") if hist else ""

    if mot == "freecad":
        cat_sel = "producto_cad"
    else:
        cats_validas = [c for c in _IDEAS_SORPRESA_3D if c != "producto_cad"]
        pesos_mem = {k: float(v) for k, v in (mem.get("categorias_pesos") or {}).items() if k in cats_validas}
        if pesos_mem and random.random() < 0.75:
            cands = list(pesos_mem.keys())
            pesos = [pesos_mem[k] * (0.4 if k == ultima_cat and len(cands) > 1 else 1.0) for k in cands]
            cat_sel = random.choices(cands, weights=pesos, k=1)[0]
        else:
            cands = [c for c in cats_validas if c != ultima_cat] or cats_validas
            cat_sel = random.choice(cands)

    opciones = list(_IDEAS_SORPRESA_3D.get(cat_sel) or _IDEAS_SORPRESA_3D["arquitectura_moderna"])
    frescas = [op for op in opciones if _norm(op[0]) not in recientes] or opciones
    titulo, prompt_base = random.choice(frescas)

    res = _resumen_memoria_3d(mem)
    extras = []
    if res["estilos_favoritos"]:
        extras.append(f"con estética {res['estilos_favoritos'][0]}")
    if mot == "blender" and res["materiales_favoritos"]:
        extras.append(f"destacando acabados de {', '.join(res['materiales_favoritos'][:2])}")
    prompt_final = prompt_base + ((" Aplica además preferencia aprendida de Morlet: " + " y ".join(extras) + ".") if extras else "")
    return {
        "titulo": titulo,
        "categoria": cat_sel,
        "categoria_nombre": _CATEGORIAS_3D.get(cat_sel, (cat_sel, ()))[0],
        "motor": mot,
        "prompt": prompt_final,
        "uso_memoria": True,
    }


def obtener_memoria_3d() -> dict[str, Any]:
    return _resumen_memoria_3d(_cargar_memoria_3d())


def actualizar_memoria_3d(payload: dict[str, Any]) -> dict[str, Any]:
    accion = str(payload.get("accion") or "agregar").strip().lower()
    if accion == "limpiar":
        with _LOCK_3D:
            mem = _memoria_3d_vacia()
            _escribir_json(ARCHIVO_MEMORIA_3D, mem)
        return {"ok": True, "memoria": _resumen_memoria_3d(mem), "mensaje": "Memoria 3D reiniciada."}
    if accion == "reconstruir":
        mem = _cargar_memoria_3d(forzar_reconstruccion=True)
        return {"ok": True, "memoria": _resumen_memoria_3d(mem), "mensaje": "Memoria 3D reconstruida desde tus modelos reales."}
    if accion == "sorpresa":
        motor = str(payload.get("motor") or "blender").strip().lower()
        idea = elegir_idea_3d_desde_memoria(motor=motor)
        return {"ok": True, "idea": idea, "memoria": obtener_memoria_3d()}
    texto = " ".join(str(payload.get(k) or "").strip() for k in ("texto", "nota", "estilo", "material", "categoria") if str(payload.get(k) or "").strip())
    if not texto:
        raise ValueError("Envía una preferencia, estilo, material o nota técnica para recordar en 3D.")
    with _LOCK_3D:
        mem = _cargar_memoria_3d()
        _registrar_en_mem_3d(
            mem,
            motor=str(payload.get("motor") or "blender"),
            pedido=texto,
            titulo="",
            nota_gusto=str(payload.get("nota") or texto)[:180],
        )
        _escribir_json(ARCHIVO_MEMORIA_3D, mem)
    return {"ok": True, "memoria": _resumen_memoria_3d(mem), "mensaje": "Preferencia guardada en tu Memoria Evolutiva 3D."}


# ==============================================================================
# 2. MEMORIA EVOLUTIVA PDF (CALIDAD EDITORIAL, MAQUETACIÓN Y MODO SORPRESA)
# ==============================================================================

_TEMAS_PDF: dict[str, tuple[str, tuple[str, ...]]] = {
    "ia_tecnologia": (
        "IA y tecnología",
        ("ia", "inteligencia artificial", "llm", "modelo", "agente", "gpu", "npu", "matick", "programacion", "software", "codigo", "python", "computacion", "tecnologia"),
    ),
    "ciencia_ingenieria": (
        "Ciencia e ingeniería",
        ("ciencia", "fisica", "ingenieria", "mecanica", "moto", "motor", "electronica", "robot", "espacio", "energia", "matematicas", "3d", "cad", "impresion"),
    ),
    "gastronomia_enologia": (
        "Enología y gastronomía",
        ("vino", "enologia", "cepa", "copa", "gastronomia", "cafe", "cocina", "receta", "fermentacion", "bodega", "cata"),
    ),
    "negocios_estrategia": (
        "Productividad y estrategia",
        ("negocio", "finanzas", "productividad", "estrategia", "proyecto", "liderazgo", "emprendimiento", "empresa", "plan", "reporte"),
    ),
    "cultura_historia": (
        "Historia y cultura",
        ("historia", "cultura", "mexico", "arte", "musica", "arquitectura", "filosofia", "biografia", "civilizacion"),
    ),
    "salud_bienestar": (
        "Bienestar y deporte",
        ("entrenamiento", "deporte", "habitos", "sueno", "nutricion", "concentracion", "rendimiento"),
    ),
}

_ESTILOS_PDF: dict[str, tuple[str, ...]] = {
    "tratado profundo / editorial": ("tratado", "profundo", "libro", "integral", "completo", "enciclopedi"),
    "guía práctica con ejemplos": ("guia", "manual", "paso a paso", "practico", "tutorial", "como"),
    "análisis comparativo / ejecutivo": ("mejor", "comparativa", "cual usar", "analisis", "reporte", "informe", "ejecutivo", "por que"),
    "revista visual ilustrada": ("ilustrado", "imagenes", "fotos", "visual", "revista", "bonito", "presentacion"),
    "científico / técnico con cifras": ("cientific", "tecnic", "datos", "cifras", "ecuacion", "formula", "referencias"),
}

_IDEAS_SORPRESA_PDF: dict[str, list[tuple[str, int, bool]]] = {
    "ia_tecnologia": [
        ("Guía práctica de IA local en 2026: GPU, NPU, cuantización y agentes privados en tu PC", 5, True),
        ("Arquitectura moderna de agentes autónomos: memoria persistente, herramientas MCP y verificación real", 5, True),
        ("Cómo diseñar prompts, flujos multimodales y pipelines híbridos de audio, 3D y texto", 4, True),
    ],
    "ciencia_ingenieria": [
        ("Ingeniería de motores monocilíndricos 4 tiempos: funcionamiento, carburación y mantenimiento preventivo", 5, True),
        ("Del concepto al objeto físico: diseño 3D paramétrico, tolerancias y secretos de impresión 3D", 5, True),
        ("Física del sonido y síntesis musical moderna: frecuencias, mezcla multipista y acústica aplicada", 4, True),
    ],
    "gastronomia_enologia": [
        ("Atlas práctico de regiones vinícolas de México: terroir, uvas emblemáticas y guía de maridaje", 5, True),
        ("Ciencia y arte del café de especialidad: tueste, molienda y métodos de extracción", 4, True),
    ],
    "negocios_estrategia": [
        ("Sistemas de alto rendimiento personal: foco profundo, automatización inteligente y gestión de proyectos", 4, True),
        ("Manual de toma de decisiones con datos: métricas reales, sesgos cognitivos y validación práctica", 4, True),
    ],
    "cultura_historia": [
        ("Arquitectura contemporánea mexicana: luz natural, materiales honestos y casas icónicas", 5, True),
        ("Historia viva de la música electrónica y la producción musical moderna desde el estudio casero", 4, True),
    ],
    "salud_bienestar": [
        ("Ciencia del descanso, energía y enfoque para jornadas creativas y técnicas de alto desempeño", 4, True),
    ],
}


def _perfil_pdf(pedido: dict[str, Any]) -> str:
    es_libro = int(pedido.get("paginas") or 3) > 10
    con_img = bool(pedido.get("imagenes"))
    return ("libro_" if es_libro else "corto_") + ("img" if con_img else "txt")


def _clasificar_pdf(texto: str) -> dict[str, Any]:
    n = _norm(texto)
    temas = [tid for tid, (_lbl, kws) in _TEMAS_PDF.items() if any(kw in n for kw in kws)]
    estilos = [est for est, kws in _ESTILOS_PDF.items() if any(kw in n for kw in kws)]
    return {"temas": temas, "estilos": estilos}


def calcular_score_pdf(
    pedido: dict[str, Any],
    resultado: dict[str, Any],
    auditoria_final: dict[str, Any] | None = None,
    avisos_pdf: list[str] | None = None,
) -> int:
    """Puntaje objetivo de calidad editorial y maquetación del PDF (0-100)."""
    meta = max(1, int(pedido.get("paginas") or 1))
    reales = max(1, int(resultado.get("paginas") or 0))
    es_libro = meta > 10
    score = 0

    # 1. Exactitud de páginas (hasta 25 pts)
    dif = abs(reales - meta)
    tol = max(2, int(meta * 0.06)) if es_libro else 1
    if dif == 0:
        score += 25
    elif dif <= tol:
        score += 21
    elif dif <= tol * 2 + 1:
        score += 14
    else:
        score += 7

    # 2. Maquetación real medida con pypdfium2 (hasta 25 pts)
    aud = auditoria_final if isinstance(auditoria_final, dict) else {}
    flojas = len(aud.get("flojas") or []) if "flojas" in aud else int(resultado.get("paginas_flojas_final") or 0)
    ocup_ult = float(aud.get("ocupacion_ultima") if aud.get("ocupacion_ultima") is not None else 0.65)
    score += max(0, 17 - flojas * 5)
    if reales == 1 or ocup_ult >= 0.34:
        score += 8
    elif ocup_ult >= 0.22:
        score += 4

    # 3. Integridad del renderizado Markdown / tablas / fórmulas (hasta 20 pts)
    n_avisos = len(avisos_pdf or [])
    score += max(0, 20 - n_avisos * 6)

    # 4. Calidad editorial: fuentes + revisión editorial + autocuestionamiento + imágenes (hasta 30 pts)
    fuentes = int(resultado.get("fuentes_web") or 0)
    revisadas = int(resultado.get("secciones_revisadas") or 0)
    ajustes = int(resultado.get("ajustes_autocritica") or 0)
    pedidas_img = int(resultado.get("pedidas") or 0)
    ok_img = int(resultado.get("imagenes") or 0)

    score += 10 if fuentes >= 3 else (6 if fuentes >= 1 else 4)
    score += 8 if (revisadas > 0 or es_libro) else 4
    score += 6 if ajustes <= 2 else (3 if ajustes <= 6 else 1)
    if pedidas_img > 0:
        score += int(round(6 * min(1.0, ok_img / pedidas_img)))
    else:
        score += 6

    return max(15, min(100, int(round(score))))


def _memoria_pdf_vacia() -> dict[str, Any]:
    return {
        "version": 2,
        "actualizado": time.time(),
        "temas_pesos": {},
        "estilos_pesos": {},
        "paginas_recientes": [],
        "votos_imagenes": {"si": 1, "no": 0},
        "presets_maquetacion": {},
        "lecciones_editoriales": {},
        "notas_gustos": [],
        "historial": [],
    }


def _registrar_en_mem_pdf(
    mem: dict[str, Any],
    *,
    titulo: str = "",
    texto: str = "",
    paginas_pedidas: int = 0,
    paginas_reales: int = 0,
    con_imagenes: bool | None = None,
    score: int = 80,
    perfil: str = "",
    preset_layout: tuple[float, float, float, float] | None = None,
    lecciones: list[str] | None = None,
    nota_gusto: str = "",
    fecha: str = "",
) -> None:
    rasgos = _clasificar_pdf(f"{titulo} {texto}")
    for tm in rasgos["temas"]:
        mem["temas_pesos"][tm] = round(float(mem["temas_pesos"].get(tm, 0.0)) + 1.5, 2)
    for est in rasgos["estilos"]:
        mem["estilos_pesos"][est] = round(float(mem["estilos_pesos"].get(est, 0.0)) + 1.5, 2)

    if paginas_pedidas > 0:
        pags = list(mem.get("paginas_recientes") or [])
        pags.append(int(paginas_pedidas))
        mem["paginas_recientes"] = pags[-12:]
    if con_imagenes is not None:
        vi = mem.setdefault("votos_imagenes", {"si": 1, "no": 0})
        k = "si" if con_imagenes else "no"
        vi[k] = int(vi.get(k, 0)) + 1

    # Calibración tipográfica ganadora por perfil
    if perfil and preset_layout and len(preset_layout) == 4 and score >= 76:
        prev = (mem.get("presets_maquetacion") or {}).get(perfil)
        if not isinstance(prev, dict) or score >= int(prev.get("score") or 0):
            mem.setdefault("presets_maquetacion", {})[perfil] = {
                "escala": round(float(preset_layout[0]), 3),
                "tam_cuerpo": round(float(preset_layout[1]), 2),
                "alto_renglon": round(float(preset_layout[2]), 2),
                "salto_cap_min_y": round(float(preset_layout[3]), 2),
                "score": int(score),
            }

    lecs_map = mem.setdefault("lecciones_editoriales", {})
    for lec in (lecciones or []):
        limpia = re.sub(r"\s+", " ", str(lec or "")).strip()[:180]
        if limpia:
            lecs_map[limpia] = int(lecs_map.get(limpia, 0)) + 1
    if len(lecs_map) > 20:
        mem["lecciones_editoriales"] = dict(sorted(lecs_map.items(), key=lambda kv: kv[1], reverse=True)[:20])

    if nota_gusto:
        ng = re.sub(r"\s+", " ", str(nota_gusto)).strip()[:180]
        if ng:
            notas = list(mem.get("notas_gustos") or [])
            if ng not in notas:
                notas.append(ng)
            mem["notas_gustos"] = notas[-12:]

    tit_limpio = re.sub(r"\s+", " ", str(titulo or "")).strip()[:110]
    if tit_limpio:
        hist = list(mem.get("historial") or [])
        hist.append({
            "titulo": tit_limpio,
            "paginas": int(paginas_reales or paginas_pedidas or 0),
            "score": int(score),
            "temas": rasgos["temas"],
            "fecha": fecha or _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "ts": time.time(),
        })
        mem["historial"] = hist[-30:]
    mem["actualizado"] = time.time()


def _limpiar_titulo_archivo_pdf(stem: str) -> str:
    s = re.sub(r"-\d{8}-\d{6}(?:-[a-f0-9]{4,8})?$", "", str(stem or ""), flags=re.I)
    s = re.sub(r"-formal$", "", s, flags=re.I)
    s = re.sub(r"[-_]+", " ", s).strip()
    return (s[:1].upper() + s[1:]) if s else ""


def _cargar_memoria_pdf(*, forzar_reconstruccion: bool = False) -> dict[str, Any]:
    with _LOCK_PDF:
        if not forzar_reconstruccion:
            mem = _leer_json(ARCHIVO_MEMORIA_PDF)
            if isinstance(mem, dict) and mem.get("version") == 2 and isinstance(mem.get("temas_pesos"), dict):
                return mem

        mem = _memoria_pdf_vacia()
        if CARPETA_DOCS_PDF.is_dir():
            pdfs = sorted(CARPETA_DOCS_PDF.glob("*.pdf"), key=lambda p: p.stat().st_mtime)[-20:]
            vistos_tit: set[str] = set()
            for pf in pdfs:
                if pf.name.startswith(("parcial-", "prueba-")):
                    continue
                tit = _limpiar_titulo_archivo_pdf(pf.stem)
                if not tit or _norm(tit) in vistos_tit:
                    continue
                vistos_tit.add(_norm(tit))
                pags = 0
                try:
                    import pypdfium2 as pdfium
                    doc = pdfium.PdfDocument(str(pf))
                    try:
                        pags = len(doc)
                    finally:
                        doc.close()
                except Exception:
                    pags = 4
                _registrar_en_mem_pdf(
                    mem,
                    titulo=tit,
                    texto=tit,
                    paginas_pedidas=pags if pags <= 30 else 0,
                    paginas_reales=pags,
                    con_imagenes=pf.stat().st_size > 400_000,
                    score=82,
                    fecha=_dt.datetime.fromtimestamp(pf.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                )
        _escribir_json(ARCHIVO_MEMORIA_PDF, mem)
        return mem


def preset_maquetacion_pdf(pedido: dict[str, Any], *, memoria: dict[str, Any] | None = None) -> tuple[float, float, float, float]:
    """Devuelve la calibración inicial óptima (escala, tam_cuerpo, alto_renglon, salto_cap_min_y) aprendida para este tipo de PDF."""
    mem = memoria if isinstance(memoria, dict) else _cargar_memoria_pdf()
    perfil = _perfil_pdf(pedido)
    pr = (mem.get("presets_maquetacion") or {}).get(perfil)
    if isinstance(pr, dict) and all(k in pr for k in ("escala", "tam_cuerpo", "alto_renglon", "salto_cap_min_y")):
        return (
            max(0.72, min(1.15, float(pr["escala"]))),
            max(9.5, min(12.2, float(pr["tam_cuerpo"]))),
            max(4.7, min(6.6, float(pr["alto_renglon"]))),
            max(0.45, min(0.88, float(pr["salto_cap_min_y"]))),
        )
    return (1.0, 11.0, 5.8, 0.62)


def registrar_pdf_generado(
    pedido: dict[str, Any],
    resultado: dict[str, Any],
    *,
    auditoria_final: dict[str, Any] | None = None,
    avisos_pdf: list[str] | None = None,
    preset_ganador: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Registra resultados reales de un PDF generado y extrae lecciones editoriales/tipográficas verificables."""
    score = calcular_score_pdf(pedido, resultado, auditoria_final, avisos_pdf)
    lecciones: list[str] = []
    if avisos_pdf:
        lecciones.append("Cierra siempre tablas Markdown con columnas balanceadas y bloques $$...$$ limpios para evitar caídas a texto plano.")
    if int(resultado.get("ajustes_autocritica") or 0) >= 3:
        lecciones.append("Termina siempre cada sección con oraciones completas con punto final y evita repetir definiciones entre secciones.")
    if int(resultado.get("paginas_flojas_final") or 0) > 0:
        lecciones.append("Equilibra la densidad de cada sección (párrafos con ejemplos concretos y tablas breves) para evitar páginas casi vacías.")
    if int(resultado.get("pedidas") or 0) > 0 and int(resultado.get("imagenes") or 0) < int(resultado.get("pedidas") or 0):
        lecciones.append("Propón búsquedas de imagen descriptivas y concretas (2-5 palabras visuales) para lograr cobertura fotográfica completa.")
    if score >= 88:
        lecciones.append("Mantén estructura clara con subtítulos, recuadros > **Tip:** o > **Regla:**, cifras citadas con [n] y cierre sólido.")

    with _LOCK_PDF:
        mem = _leer_json(ARCHIVO_MEMORIA_PDF)
        if not (isinstance(mem, dict) and mem.get("version") == 2):
            mem = _memoria_pdf_vacia()
        _registrar_en_mem_pdf(
            mem,
            titulo=str(resultado.get("titulo") or pedido.get("tema") or "Documento"),
            texto=str(pedido.get("texto") or pedido.get("tema") or ""),
            paginas_pedidas=int(pedido.get("paginas") or 0),
            paginas_reales=int(resultado.get("paginas") or 0),
            con_imagenes=bool(pedido.get("imagenes")),
            score=score,
            perfil=_perfil_pdf(pedido),
            preset_layout=preset_ganador,
            lecciones=lecciones,
        )
        _escribir_json(ARCHIVO_MEMORIA_PDF, mem)
    return {"score": score, "resumen": _resumen_memoria_pdf(mem)}


def _resumen_memoria_pdf(mem: dict[str, Any]) -> dict[str, Any]:
    temas = sorted((mem.get("temas_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    ests = sorted((mem.get("estilos_pesos") or {}).items(), key=lambda kv: kv[1], reverse=True)
    hist = list(mem.get("historial") or [])
    scores = [int(x.get("score") or 0) for x in hist if x.get("score") is not None]
    prom = (sum(scores) / len(scores)) if scores else 0.0
    pags = [int(p) for p in (mem.get("paginas_recientes") or []) if 1 <= int(p) <= 30]
    pags_tip = int(round(sum(pags) / len(pags))) if pags else 4
    vi = mem.get("votos_imagenes") or {}
    pref_img = int(vi.get("si", 1)) >= int(vi.get("no", 0))
    lecs = sorted((mem.get("lecciones_editoriales") or {}).items(), key=lambda kv: kv[1], reverse=True)
    return {
        "nivel_maestria": _nivel_maestria(len(hist), prom),
        "tendencia_score": _tendencia_scores(hist),
        "total_pdfs": len(hist),
        "temas_favoritos": [{"id": k, "nombre": _TEMAS_PDF.get(k, (k, ()))[0], "peso": v} for k, v in temas[:5]],
        "estilos_favoritos": [k for k, _ in ests[:4]],
        "paginas_tipicas": pags_tip,
        "prefiere_imagenes": pref_img,
        "perfiles_calibrados": list((mem.get("presets_maquetacion") or {}).keys()),
        "lecciones_editoriales": [k for k, _ in lecs[:5]],
        "notas_gustos": list(mem.get("notas_gustos") or [])[-6:],
        "ultimos_pdfs": [{"titulo": x.get("titulo"), "paginas": x.get("paginas"), "score": x.get("score")} for x in hist[-6:]][::-1],
    }


def contexto_evolutivo_pdf(pedido: dict[str, Any] | None = None, *, memoria: dict[str, Any] | None = None) -> str:
    """Directrices aprendidas de calidad editorial y gustos de Morlet para inyectar en el generador PDF."""
    mem = memoria if isinstance(memoria, dict) else _cargar_memoria_pdf()
    res = _resumen_memoria_pdf(mem)
    lineas = [
        f"\nMEMORIA EDITORIAL EVOLUTIVA DE MATICK (Nivel {res['nivel_maestria']['etiqueta']} · calidad promedio {res['nivel_maestria']['promedio']}/100):",
        "- Eleva la claridad, precisión y presentación por encima de entregas previas: combina prosa ágil, ejemplos concretos, subtítulos útiles, tablas limpias cuando comparen datos y recuadros breves (> **Tip:** / > **Clave:**).",
    ]
    if res["estilos_favoritos"]:
        lineas.append("- Enfoque editorial preferido por Morlet: " + ", ".join(res["estilos_favoritos"][:3]) + ".")
    if res["notas_gustos"]:
        lineas.append("- Preferencias explícitas de Morlet: " + " | ".join(res["notas_gustos"][-3:]))
    for lec in res["lecciones_editoriales"][:4]:
        lineas.append("- Lección verificada de PDFs previos (aplicar): " + lec)
    if isinstance(pedido, dict) and pedido.get("uso_memoria"):
        lineas.append("- Este PDF nació en modo sorpresa desde la Memoria Editorial de Morlet: entrégalo con nivel publicable y enfoque original sin repetir títulos previos.")
    return "\n".join(lineas) + "\n"


def es_pedido_pdf_abierto(texto: str, tema_extraido: str = "") -> bool:
    """True cuando el usuario pide un PDF sin especificar tema («hazme un pdf», «sorpréndeme con un pdf», «otro pdf al azar»)."""
    n = _norm(texto).strip()
    if not n:
        return False
    if re.search(r"\b(sorprend\w*|al azar|aleatori\w*|lo que quieras|como quieras|con mi memoria|con mi estilo|otro pdf|un pdf cualquiera)\b", n):
        return True
    t_limpio = re.sub(
        r"\b(por favor|porfa|oye|matick|haz|hazme|has|crea|creame|genera|generame|elabora|arma|armame|prepara|redacta|"
        r"quiero|necesito|dame|ocupo|un|una|otro|otra|nuevo|nueva|buen|bonito|ilustrado|pdf|pdfs|documento|libro|revista|"
        r"de|con|sin|paginas?|pags?|hojas?|cuartillas?|imagenes|fotos|ilustraciones|\d+|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|"
        r"en|mi|pc|computadora|para|sobre|acerca|del|al|azar|sorpresa)\b",
        " ",
        _norm(tema_extraido or texto),
    )
    palabras = [w for w in re.findall(r"[a-z]{3,}", t_limpio) if len(w) >= 3]
    return len(palabras) == 0


def elegir_idea_pdf_desde_memoria(
    *,
    memoria: dict[str, Any] | None = None,
    paginas_explicitas: int | None = None,
    imagenes_explicitas: bool | None = None,
) -> dict[str, Any]:
    """Elige un tema original al azar ponderado a la Memoria PDF de Morlet, evitando repetir títulos anteriores."""
    mem = memoria if isinstance(memoria, dict) else _cargar_memoria_pdf()
    res = _resumen_memoria_pdf(mem)
    hist = list(mem.get("historial") or [])
    recientes = {_norm(x.get("titulo") or "") for x in hist[-10:]}
    ult_tema = (hist[-1].get("temas") or [""])[0] if hist else ""

    pesos_mem = {k: float(v) for k, v in (mem.get("temas_pesos") or {}).items() if k in _IDEAS_SORPRESA_PDF}
    if pesos_mem and random.random() < 0.75:
        cands = list(pesos_mem.keys())
        pesos = [pesos_mem[k] * (0.4 if k == ult_tema and len(cands) > 1 else 1.0) for k in cands]
        tema_id = random.choices(cands, weights=pesos, k=1)[0]
    else:
        cands = [k for k in _IDEAS_SORPRESA_PDF if k != ult_tema] or list(_IDEAS_SORPRESA_PDF.keys())
        tema_id = random.choice(cands)

    opciones = list(_IDEAS_SORPRESA_PDF.get(tema_id) or _IDEAS_SORPRESA_PDF["ia_tecnologia"])
    frescas = [op for op in opciones if _norm(op[0]) not in recientes] or opciones
    tema_txt, pags_sug, img_sug = random.choice(frescas)

    paginas_final = int(paginas_explicitas) if (paginas_explicitas and paginas_explicitas > 0) else max(3, min(8, res["paginas_tipicas"] or pags_sug))
    imagenes_final = bool(imagenes_explicitas) if imagenes_explicitas is not None else bool(res["prefiere_imagenes"] or img_sug)
    return {
        "tema": tema_txt,
        "categoria": tema_id,
        "categoria_nombre": _TEMAS_PDF.get(tema_id, (tema_id, ()))[0],
        "paginas": paginas_final,
        "imagenes": imagenes_final,
        "uso_memoria": True,
    }


def obtener_memoria_pdf() -> dict[str, Any]:
    return _resumen_memoria_pdf(_cargar_memoria_pdf())


def actualizar_memoria_pdf(payload: dict[str, Any]) -> dict[str, Any]:
    accion = str(payload.get("accion") or "agregar").strip().lower()
    if accion == "limpiar":
        with _LOCK_PDF:
            mem = _memoria_pdf_vacia()
            _escribir_json(ARCHIVO_MEMORIA_PDF, mem)
        return {"ok": True, "memoria": _resumen_memoria_pdf(mem), "mensaje": "Memoria editorial PDF reiniciada."}
    if accion == "reconstruir":
        mem = _cargar_memoria_pdf(forzar_reconstruccion=True)
        return {"ok": True, "memoria": _resumen_memoria_pdf(mem), "mensaje": "Memoria PDF reconstruida desde tus documentos reales."}
    if accion == "sorpresa":
        idea = elegir_idea_pdf_desde_memoria()
        return {"ok": True, "idea": idea, "memoria": obtener_memoria_pdf()}
    texto = " ".join(str(payload.get(k) or "").strip() for k in ("texto", "nota", "tema", "estilo") if str(payload.get(k) or "").strip())
    if not texto:
        raise ValueError("Envía una preferencia, tema, estilo o regla editorial para recordar en PDFs.")
    with _LOCK_PDF:
        mem = _cargar_memoria_pdf()
        _registrar_en_mem_pdf(
            mem,
            titulo="",
            texto=texto,
            nota_gusto=str(payload.get("nota") or texto)[:180],
        )
        _escribir_json(ARCHIVO_MEMORIA_PDF, mem)
    return {"ok": True, "memoria": _resumen_memoria_pdf(mem), "mensaje": "Preferencia guardada en tu Memoria Evolutiva PDF."}
