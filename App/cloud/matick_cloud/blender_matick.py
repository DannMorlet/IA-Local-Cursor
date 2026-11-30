"""Modelado 2D y 3D universal de Matick con el Blender 5.3.0 instalado, desde lenguaje natural.

Modos de trabajo:
- **3D Universal (Estudio Creativo)**: el modelo diseña un script Python limpio usando ``Matick3DKit``
  (``bpy``/``bmesh``/``mathutils``), puede auto-crear herramientas procedurales reutilizables en
  ``Descargas +/Modelos 3D/Blender/_herramientas_3d/``, pasa un validador AST estricto y corre en Blender 5.3.0
  con auto-reparación hasta lograr geometría válida, exportando ``.blend``, ``.glb`` limpio (sin suelo),
  cuatro vistas PNG (3/4, frontal, lateral, trasera) y ``meta.json``.
- **2D y respaldo JSON**: convierte el pedido en una especificación JSON con parser blindado
  (recuperación automática de truncados y sinónimos), normalizada y construida por ``blender_worker.py``.

Los proyectos viven siempre dentro de ``Descargas +\\Modelos 3D\\Blender``.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

from . import llm_3d_bridge, matick_3d_kit
from .blender_adapter import find_blender
from .excel_matick import _cargar, _escanear

RAIZ = Path(__file__).resolve().parents[3]
PROYECTOS = RAIZ / "Descargas +" / "Modelos 3D" / "Blender"
DATOS = RAIZ / "datos" / "documentos" / "blender"
WORKER = Path(__file__).resolve().parent / "blender_worker.py"
NEURAL_PYTHON = RAIZ / "tools" / "diseno-3d" / "hunyuan3d-venv" / "Scripts" / "python.exe"
NEURAL_WORKER = Path(__file__).resolve().parent / "neural_3d_worker.py"
NEURAL_REPO = RAIZ / "tools" / "diseno-3d" / "hunyuan3d"
NEURAL_MODELOS = RAIZ / "Modelos" / "diseno-3d-ia"
_CARPETA = re.compile(r"^[a-z0-9][a-z0-9._-]{0,120}$")

# ----------------------------------------------------------------------------- vocabulario JSON (2D y respaldo 3D)
FORMAS_3D = {"cubo", "esfera", "icoesfera", "cilindro", "cono", "piramide", "prisma", "tubo", "toro", "plano", "capsula", "cuna", "tejado",
             "torno", "extruir", "estrella", "corazon", "gota", "luna", "texto", "mono"}
TAM_COMPUESTO = {"arbol": (2.2, 2.2, 3.4), "pino": (1.8, 1.8, 3.6), "arbusto": (1.6, 1.3, 0.9), "roca": (1.2, 1.0, 0.8), "nube": (3.0, 1.4, 1.2),
                 "montana": (8.0, 8.0, 5.0), "casa": (5.0, 4.4, 4.2), "edificio": (6.0, 6.0, 14.0), "mesa": (1.6, 0.9, 0.76),
                 "silla": (0.46, 0.46, 0.99), "lampara": (0.45, 0.45, 1.6), "farola": (0.5, 0.5, 4.0), "coche": (4.2, 1.9, 1.46),
                 "cohete": (1.7, 1.7, 4.3), "muneco_nieve": (1.1, 1.1, 2.1), "personaje": (0.9, 0.5, 1.75), "robot": (1.1, 0.6, 1.8),
                 "flor": (0.42, 0.42, 0.55), "seta": (0.5, 0.5, 0.5), "taza": (0.115, 0.09, 0.095), "botella": (0.08, 0.08, 0.3),
                 "jarron": (0.3, 0.3, 0.5), "copa": (0.09, 0.09, 0.2), "barril": (0.6, 0.6, 0.9), "valla": (2.0, 0.1, 1.0)}
FORMAS_2D = {"rectangulo", "circulo", "elipse", "triangulo", "poligono", "estrella", "corazon", "gota", "luna", "anillo", "forma", "linea", "trazo", "texto"}
TAM_3D = {"toro": (1, 1, 0.25), "plano": (2, 2, 0), "cono": (1, 1, 1.5), "piramide": (1.5, 1.5, 1.2), "texto": (1, 0.15, 0.5), "estrella": (1, 1, 0.2),
          "corazon": (1, 1, 0.25), "gota": (0.7, 1, 0.2), "luna": (0.8, 1, 0.2), "capsula": (0.5, 0.5, 1.2), "tejado": (2, 2, 1), "cuna": (1, 2, 1)}
SIN_3D = {"cube": "cubo", "box": "cubo", "caja": "cubo", "bloque": "cubo", "sphere": "esfera", "uv_sphere": "esfera", "bola": "esfera",
          "ico_sphere": "icoesfera", "icosfera": "icoesfera", "cylinder": "cilindro", "cone": "cono", "pyramid": "piramide", "prism": "prisma",
          "tube": "tubo", "pipe": "tubo", "torus": "toro", "dona": "toro", "anillo": "toro", "ring": "toro", "plane": "plano", "capsule": "capsula",
          "rampa": "cuna", "wedge": "cuna", "techo": "tejado", "roof": "tejado", "revolucion": "torno", "lathe": "torno", "extrusion": "extruir",
          "extrude": "extruir", "poligono": "prisma", "star": "estrella", "heart": "corazon", "text": "texto", "letrero": "texto", "monkey": "mono",
          "suzanne": "mono", "tree": "arbol", "pine": "pino", "bush": "arbusto", "rock": "roca", "piedra": "roca", "cloud": "nube",
          "mountain": "montana", "house": "casa", "building": "edificio", "table": "mesa", "chair": "silla", "lamp": "lampara",
          "streetlight": "farola", "car": "coche", "carro": "coche", "auto": "coche", "automovil": "coche", "rocket": "cohete",
          "snowman": "muneco_nieve", "muneco_de_nieve": "muneco_nieve", "character": "personaje", "persona": "personaje", "humano": "personaje",
          "flower": "flor", "mushroom": "seta", "hongo": "seta", "cup": "taza", "mug": "taza", "bottle": "botella", "vase": "jarron",
          "florero": "jarron", "glass": "copa", "barrel": "barril", "fence": "valla", "cerca": "valla", "elipse": "esfera", "circulo": "cilindro"}
SIN_2D = {"cuadrado": "rectangulo", "rect": "rectangulo", "rectangle": "rectangulo", "square": "rectangulo", "cubo": "rectangulo",
          "plano": "rectangulo", "circle": "circulo", "esfera": "circulo", "ellipse": "elipse", "ovalo": "elipse", "triangle": "triangulo",
          "polygon": "poligono", "hexagono": "poligono", "pentagono": "poligono", "star": "estrella", "heart": "corazon", "drop": "gota",
          "moon": "luna", "ring": "anillo", "aro": "anillo", "shape": "forma", "path": "trazo", "curva": "trazo", "line": "linea", "text": "texto"}
MATERIALES = {"mate", "plastico", "metal", "cromo", "oro", "vidrio", "agua", "madera", "piedra", "tela", "goma", "ceramica", "piel", "pelaje", "hoja", "emisivo", "neon"}
SIN_MAT = {"plastic": "plastico", "metalico": "metal", "acero": "metal", "hierro": "metal", "aluminio": "metal", "chrome": "cromo", "espejo": "cromo",
           "gold": "oro", "dorado": "oro", "glass": "vidrio", "cristal": "vidrio", "water": "agua", "wood": "madera", "stone": "piedra", "roca": "piedra",
           "concreto": "piedra", "fabric": "tela", "rubber": "goma", "caucho": "goma", "ceramic": "ceramica", "porcelana": "ceramica", "skin": "piel",
           "fur": "pelaje", "pelo": "pelaje", "terciopelo": "pelaje",
           "leaf": "hoja", "planta": "hoja", "emission": "emisivo", "luz": "emisivo", "brillante": "emisivo", "luminoso": "emisivo", "glow": "neon",
           "matte": "mate", "pintura": "mate"}
ESTILOS = {"realista", "lowpoly", "cartoon", "arcilla"}
SIN_ESTILO = {"low_poly": "lowpoly", "low-poly": "lowpoly", "poligonal": "lowpoly", "caricatura": "cartoon", "toon": "cartoon", "clay": "arcilla",
              "realistic": "realista"}
AMBIENTES = {"estudio", "arquitectura", "cinematografico", "selva", "exterior", "atardecer", "noche", "oscuro"}
SIN_AMB = {"studio": "estudio", "archviz": "arquitectura", "cine": "cinematografico", "pelicula": "cinematografico", "documental": "cinematografico",
           "jungla": "selva", "bosque": "selva", "dia": "exterior", "outdoor": "exterior", "soleado": "exterior",
           "sunset": "atardecer", "night": "noche", "dark": "oscuro"}
COLORES = {"rojo": "#D0342C", "red": "#D0342C", "azul": "#2F6FDE", "blue": "#2F6FDE", "verde": "#3E9B4F", "green": "#3E9B4F",
           "amarillo": "#F5C93A", "yellow": "#F5C93A", "naranja": "#F08A24", "orange": "#F08A24", "morado": "#7A4BC2", "purple": "#7A4BC2",
           "violeta": "#8A5BD6", "rosa": "#F06AA8", "pink": "#F06AA8", "negro": "#17181C", "black": "#17181C", "blanco": "#F4F4F2",
           "white": "#F4F4F2", "gris": "#8A8F98", "gray": "#8A8F98", "grey": "#8A8F98", "cafe": "#7A5230", "marron": "#7A5230", "brown": "#7A5230",
           "dorado": "#E0B03C", "gold": "#E0B03C", "plateado": "#C9CED6", "silver": "#C9CED6", "cian": "#2CC7D6", "cyan": "#2CC7D6",
           "turquesa": "#2BB8A6", "beige": "#E8D8B8", "celeste": "#8FC8F2", "crema": "#F3EAD8", "vino": "#7B1E3A", "lila": "#B79BE8"}
_CLAVES_PIEZAS = ("piezas", "objetos", "objects", "parts", "components", "elements")


def _norm(t: Any) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _clave(t: Any) -> str:
    return re.sub(r"[\s-]+", "_", _norm(t).strip())


# ----------------------------------------------------------------------------- detección
_VERBO = r"(?:haz|hazme|has|hacer|hacerme|crea|creame|crear|crearme|modela|modelame|modelar|modelarme|disena|disename|disenar|disenarme|construye|construyeme|construir|genera|generame|generar|generarme|arma|armame|armar|armarme|esculpe|esculpir|dibuja|dibujame|dibujar|ilustra|ilustrar|explicame|representa|pasa|pasar|pasalo|pasame|convierte|convertir|conviertelo|recrea|recrear|recrealo|sorprend\w*)"
_DOMINIO = r"(?:blender|3d|en 3d|a 3d|con blender|figura 3d|modelo 3d|escultura|tres dimensiones|low ?poly|2d|dos dimensiones|anatomy|anatomia|diagrama tecnico|figura explicativa)"
_DETECTA = re.compile(
    r"\b" + _VERBO + r"\b[^\n]{0,260}?\b" + _DOMINIO + r"\b|"
    r"\b" + _DOMINIO + r"\b[^\n]{0,90}?\b" + _VERBO + r"\b|"
    r"\bmodela(?:r|me|lo|la)?\b|"
    r"\b(?:quiero\s+est[eo]|haz(?:me)?\s+est[eo]|igual(?:ito)?\s+a\s+la\s+(?:foto|imagen)|como\s+(?:en\s+)?la\s+(?:foto|imagen))\s+en\s+3d\b"
)
_PREGUNTA_NO_3D = re.compile(r"^\s*(?:que\s+(?:dice|es\s+esto|ves|hay)|lee(?:me)?|transcribe|traduce|resume|explica(?:me)?\s+que\s+es)\b")


def detectar_con_imagen(texto: str, tiene_imagen: bool = False) -> bool:
    """Detecta pedidos 3D incluso si el usuario subió una foto y escribió una frase corta («hazme esto en 3d»)."""
    if detectar(texto):
        return True
    if not tiene_imagen:
        return False
    t = _norm(texto).strip()
    if not t or len(t) > 1500 or _PREGUNTA_NO_3D.search(t):
        return False
    return bool(re.search(
        r"\b(3d|blender|modela\w*|esculp\w*|hazme\s+est[eo]|hazlo\s+figura|estatua|maqueta|figura\s+exacta|pasalo\s+a|conviertelo\s+a)\b",
        t,
    ))


def _es_modelo_pequeno(model: str | None) -> bool:
    m = str(model or "").lower()
    if not m:
        return True
    return bool(re.search(r"(?:^|[-_/])(?:0\.[56]|1(?:\.[57])?|2|e2|3|4)b\b", m))
_ES_2D = re.compile(r"\b(2d|dos dimensiones|logo|logotipo|icono|sprite|ilustracion|dibujo|dibuja|dibujame|bandera|plano|vectorial|pixel)\b")
_ES_3D = re.compile(r"\b(3d|en 3d|con blender|tres dimensiones|low ?poly|modela|escultura|render|motor|maquina|vehiculo|personaje)\b")
_CORRIGE = re.compile(r"\b(no me gusta|cambia|cambiale|corrige|corrigelo|arregla|mejora|ajusta|modifica|agrega|agregale|anade|quita|quitale|pon|ponle|"
                      r"haz que|hazlo|hazla|mas grande|mas chico|mas pequeno|mas alto|mas bajo|mas ancho|gira|rota|mueve|sube|baja|otro color|de color)\b")
_SOBRE = re.compile(r"\b(modelo|escena|figura|pieza|piezas|objeto|color|colores|tamano|grande|chico|pequeno|alto|bajo|ancho|luz|luces|camara|fondo|"
                    r"suelo|blender|dibujo|render|material|textura|forma|3d|2d|ambiente|estilo|lowpoly|motor|cilindro|escape|carburador|aletas|cromo|"
                    r"cabeza|cuerpo|patas?|cola|ojos?|orejas?|boca|colmillos?|pose|postura|roca|pelaje|piel)\b")
_REHACER_3D = re.compile(
    r"\b(no se parece|nada que ver|sali[oó] (?:mal|feo|raro|en blanco|cuadrad\w*)|se ve (?:mal|feo|raro|en blanco|cuadrad\w*)|"
    r"parece(?:n)? (?:bloque|bloques|caja|cajas|cubo|cubos|tubo|tubos|robot)|pila de bloques|muy cuadrad\w*|deforme|"
    r"rehaz\w*|rehacer\w*|volver a hacer\w*|hazl[oa] de nuevo|otra vez|desde cero)\b"
)
_ESTILO_SEGUIMIENTO = re.compile(
    r"\b(como (?:de|en) (?:un |una )?(?:video|pelicula|documental|cine|foto|escena)|"
    r"tipo (?:pelicula|documental|cine|realista|salvaje)|"
    r"mas (?:salvaje|realista|organic[oa]|natural|tiern[oa]|detallad[oa]|feroz|cinematografic[oa]|dramatic[oa]|oscur[oa]|clar[oa])|"
    r"menos (?:brillante|cuadrad[oa]|oscur[oa]|clar[oa]|plastic[oa])|"
    r"(?:en )?(?:pose|postura) (?:de )?|acechando|rugiendo|caminando|corriendo|sentad[oa]|en guardia|"
    r"con (?:luz|luces|sombra|sombras|roca|colmillos|garras|boca abierta)|sobre (?:una )?roca)\b"
)
_OTRO_TEMA_NO_3D = re.compile(
    r"\b(pdf|excel|xlsx|word|powerpoint|pptx|spotify|cancion|musica|videojuego|juego|python|javascript|server\.py|matick_code|git|hora|fecha|clima|correo|whatsapp)\b"
)


def menciona_blender(texto: str) -> bool:
    return bool(re.search(r"\b(blender|3d|2d|low ?poly|anatomy|anatomia|diagrama tecnico|figura explicativa|figura 3d|modelo 3d)\b", _norm(texto)))


def detectar(texto: str) -> bool:
    t = _norm(texto).strip()
    if not t or len(t) >= 6000:
        return False
    try:
        from . import juegos_studio
        if juegos_studio.detectar(texto):
            return False
    except Exception:  # noqa: BLE001
        pass
    if _DETECTA.search(t):
        return True
    try:
        from . import memoria_creativa
        return ("freecad" not in t) and memoria_creativa.es_pedido_3d_abierto(t)
    except Exception:  # noqa: BLE001
        return False


def modo_pedido(texto: str) -> str:
    t = _norm(texto)
    if _ES_2D.search(t) and not _ES_3D.search(t):
        return "2d"
    return "3d"


# ----------------------------------------------------------------------------- último modelo de cada conversación
def _estado_ruta() -> Path:
    return DATOS / "ultimos.json"


def _leer_estado() -> dict[str, Any]:
    try:
        return json.loads(_estado_ruta().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ultimo(conversacion: str | None) -> dict[str, Any] | None:
    est = _leer_estado()
    r = est.get(str(conversacion or "_")) or (est.get("_") if not conversacion else None)
    if r and (((PROYECTOS / r["carpeta"] / "script_modelo.py").is_file())
              or ((PROYECTOS / r["carpeta"] / "escena.json").is_file())
              or ((PROYECTOS / r["carpeta"] / "malla-neural.glb").is_file())):
        return r
    return None


def _recordar(conversacion: str | None, info: dict[str, Any]) -> None:
    DATOS.mkdir(parents=True, exist_ok=True)
    est = _leer_estado()
    dato = {"carpeta": info["carpeta"], "titulo": info["titulo"], "version": info.get("version", 1), "t": time.time()}
    est[str(conversacion or "_")] = dato
    est["_"] = dato
    if len(est) > 400:
        for k in sorted(est, key=lambda k: est[k].get("t", 0))[:100]:
            est.pop(k, None)
    _estado_ruta().write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")


def es_correccion(texto: str, conversacion: str | None, con_imagen: bool) -> dict[str, Any] | None:
    """¿El mensaje pide cambiar o rehacer el último modelo de Blender de esta conversación?"""
    previo = ultimo(conversacion)
    if not previo:
        return None
    edad_s = time.time() - float(previo.get("t") or 0)
    if edad_s > 6 * 3600:
        return None
    t = _norm(texto)
    if not t or len(t) > 2500 or _OTRO_TEMA_NO_3D.search(t):
        return None
    if _REHACER_3D.search(t):
        return {**previo, "_rehacer": True}
    if detectar(t) and not re.search(r"\b(ese|este|el|la|al|mismo|misma)\s+(modelo|escena|figura|dibujo|render|pantera|personaje|animal)\b", t):
        return None  # pide un modelo distinto nuevo
    if _CORRIGE.search(t) and (_SOBRE.search(t) or con_imagen or edad_s <= 1800):
        return previo
    if edad_s <= 1800 and len(t.split()) <= 28 and _ESTILO_SEGUIMIENTO.search(t):
        return previo
    return None


# ----------------------------------------------------------------------------- prompts (3D creativo Python + JSON 2D/respaldo)
_SISTEMA_SCRIPT_3D = """Eres el Ingeniero y Artista 3D Principal de Matick Studio LM. Construyes CUALQUIER objeto, máquina, vehículo, edificio, arma, robot, criatura o figura en Blender 5.3.0 mediante un script Python limpio y modular usando `kit` (`Matick3DKit`).

Responde SOLO con un bloque ```python ... ``` completo y funcional. No pongas explicaciones fuera del bloque ni llames funciones prohibidas.

=== ESTRUCTURA OBLIGATORIA DEL SCRIPT ===
```python
import math
from mathutils import Vector

TITULO = "Nombre descriptivo del modelo"
AMBIENTE = "estudio"  # estudio | oscuro | exterior | atardecer | noche

def construir(kit):
    # tu código usando kit, bmesh, bpy, math, random, Vector...
```

=== API DISPONIBLE DE `kit` (UNIDADES EN METROS REALES · Z=arriba · X=derecha · -Y=frente · rot=(grados X,Y,Z)) ===
- Materiales PBR:
  `m = kit.mat(nombre, color="#RRGGBB", tipo="aluminio|aluminio_fundido|acero|hierro|cromo|oro|cobre|bronce|pintura|plastico|goma|vidrio|agua|ceramica|madera|piedra|tela|peluche|cuero|cabello|piel|piel_suave|hoja|mate|emisivo|neon", metal=None, rugosidad=None, emisivo=0.0, barniz=None, transmision=None)`
- Primitivas exactas (`centro=False`: `pos[2]` es la BASE INFERIOR y sube hasta `pos[2]+alto`; `centro=True`: `pos` es el centro):
  `kit.caja(nombre, tam=(x,y,z), pos=(x,y,z), rot=(rx,ry,rz), mat=m, bisel=0.0, centro=False)`
  `kit.prisma_trapecio(nombre, tam_base=(bx,by), tam_top=(tx,ty), alto=0.1, desplazamiento_top=(0,0), pos=(0,0,0), rot=(0,0,0), mat=m, bisel=0.002, centro=False)` (placas trapeciales/armadura hard-surface biseladas, cabinas, carenados, grebas)
  `kit.cilindro(nombre, radio=0.05, alto=0.1, pos=(0,0,0), rot=(0,0,0), mat=m, lados=48, radio_top=None, hueco=0.0, bisel=0.0, centro=False)` (si `hueco>0` crea tubo con pared)
  `kit.conectar(nombre, p1, p2, radio=0.01, tam_seccion=None, mat=m)` (une dos puntos 3D exactos con cilindro o viga sin errores de ángulos)
  `kit.esfera(nombre, radio=0.05, pos=(0,0,0), rot=(0,0,0), escala=(1,1,1), mat=m, seg=36, ruido=0.0, centro=True)`
  `kit.capsula(nombre, radio=0.03, alto=0.15, pos=(0,0,0), rot=(0,0,0), mat=m, centro=False)`
  `kit.toro(nombre, radio_mayor=0.08, radio_menor=0.015, pos=(0,0,0), rot=(0,0,0), mat=m, centro=True)`
  `kit.torno(nombre, perfil_rz=[(r,z),...], pos=(0,0,0), rot=(0,0,0), mat=m, lados=48, centro=False)` (revolución 360° sobre Z)
  `kit.extruir(nombre, puntos_xy=[(x,y),...], alto=0.04, pos=(0,0,0), rot=(0,0,0), mat=m, bisel=0.0, centro=False)` (contorno 2D real en metros)
  `kit.tubo_curvo(nombre, puntos_3d=[(x,y,z),...], radio=0.012, mat=m, resolucion=16, suave=True, cerrar=False)`
  `kit.tubo_perfil(nombre, puntos=[(x,y,z),...], radios=[r0,r1,...], escala_xy=(1,1), mat=m, lados=24, tapas=True, subdiv=1)` (extremidades orgánicas, colas curvas, orejas caídas, coletas de cabello)
  `kit.loft_secciones(nombre, secciones=[(x,y,z,rx,ry),...], mat=m, lados=28, cerrado_tapas=True, subdiv=1)` (torsos orgánicos continuos, cabezas, vestidos, carenados suaves)
  `kit.loft(nombre, secciones_3d=[[(x,y,z),...], ...], mat=m, cerrar_extremos=True, suave=True)`
  `kit.aletas(nombre, perfil_o_tam=(ancho_x, fondo_y), cantidad=10, paso_z=0.011, grosor=0.0025, pos=(0,0,0), rot=(0,0,0), mat=m, bisel=0.0005, hueco_radio=0.0)`
  `kit.engranaje(nombre, radio=0.04, dientes=16, grosor=0.01, pos=(0,0,0), rot=(0,0,0), mat=m, agujero=0.01)`
  `kit.resorte(nombre, radio=0.02, radio_alambre=0.003, vueltas=8, alto=0.08, pos=(0,0,0), rot=(0,0,0), mat=m)`
  `kit.tornillo(nombre, radio_cabeza=0.005, alto_cabeza=0.004, radio_vasto=0.0025, largo=0.01, pos=(0,0,0), rot=(0,0,0), mat=m, tipo="hex")`
  `kit.texto_3d(nombre, texto="150", alto=0.025, grosor=0.003, pos=(0,0,0), rot=(0,0,0), mat=m)`
  `kit.malla(nombre, vertices, caras, pos=(0,0,0), rot=(0,0,0), mat=m, suave=True)`
- Subensamblajes componibles para personajes, ropa y accesorios 360° (úsalos combinados a medida de cada referencia; NUNCA entregues robots genéricos):
  `kit.cabeza_estilizada(nombre, pos=(0,0,1.52), radio=0.095, mat_piel="#F2C6B2", color_ojos="#5B3A29", color_labios="#D97B73", cejas_color="#5A3825")` (rostro completo mirando a `-Y` con ojos, iris, brillo, nariz, cejas y labios)
  `kit.capucha(nombre, pos=(0,0,1.52), tam=(0.24,0.25,0.27), abertura=0.72, grosor=0.022, mat=m_ext, mat_interior=m_forro, subdiv=2)` (capucha hueca abierta al frente con forro interior y reborde acolchado)
  `kit.correa(nombre, pos=(0,0,0.9), rx=0.13, ry=0.10, ancho=0.024, grosor=0.005, rot=(0,0,0), mat="#5C3A21", hebilla=True, mat_hebilla="#C8A24A", funda_tam=(0.04,0.03,0.09), funda_ang_deg=0)` (cinturones, musleras con cartuchera, collares)
  `kit.mochila(nombre, pos=(0,0.12,1.18), tam=(0.20,0.11,0.24), mat="#6B3F22", mat_hebilla="#C8A24A", bolsillos_laterales=True, tirantes=True, pecho_prof=0.18)`
  `kit.mancha_superficie(nombre, pos=(0,0,1.0), rx=0.03, rz=0.025, grosor=0.006, rot=(0,0,0), mat="#6B3F22")`
  `kit.rifle_tactico(nombre, pos=(0,0,1.15), rot=(0,0,0), largo=0.86, mat_cuerpo="#1A1E26", mat_acento="#1898FF", mat_metal="#485260", con_mira=True)` (rifle de asalto táctico AAA con culata, receptor, riel Picatinny, cargador curvo, mira holográfica y acentos neón estilo PUBG Mobile)
  `kit.montura_espectral(nombre, pos=(0,0,0), largo=2.2, mat_cuerpo="#465A8A", mat_crin="#4CF0FF", mat_silla="#222634")` (caballo/montura estilizada 3D con cuerpo anatómico, cuello arqueado, crin y cola luminosas y silla táctica)
  `kit.caja_botin_tactica(nombre, pos=(0,0,0), tam=(0.76,0.48,0.42), mat_caja="#4E4234", mat_metal="#30363E", mat_luz="#35E88A")` (caja militar de suministros/botín con esquineros metálicos, broches y baliza emisiva)
- Patrones, simetría y operaciones:
  `kit.simetria_x([obj1, obj2, ...])` (duplica y espeja limpiamente un brazo, pierna, oreja, guante o subensamblaje de `-X` a `+X`)
  `kit.grupo("Subensamblaje", [obj1, obj2, ...])` (organiza el árbol de objetos del `.blend`)
  `kit.remesh_organico("parte_suave", [obj1, obj2], voxel_size=0.004, suavizado=2, mat=m)` (fusiona piezas orgánicas sin costuras; admite hasta 2,000,000 polígonos)
  `kit.densificar_escena(objetivo_poligonos=2_000_000, detalle_relieve=0.0, proteger_duros=True)` (escala el modelo bajo demanda hasta 2,000,000 polígonos si el pedido exige ultra-detalle/escultura/resina 8K; en modelos normales no hace falta llamarlo)
  `kit.desplazar_relieve(obj, fuerza=0.0005, escala=0.015, tipo="CLOUDS", nivel_subdiv=0)` (añade micro-relieve geométrico 3D real sobre mallas densas)
  `kit.contar_poligonos()` (devuelve `(vertices, poligonos)` evaluados)
  `kit.patron_circular(obj_o_fn, n, centro=(0,0,0), radio=0.0, eje="Z", rotar_items=True)`
  `kit.patron_lineal(obj, n, paso=(dx,dy,dz))`
  `kit.espejo(obj, eje="X")`
  `kit.booleana(destino, cortador, operacion="DIFFERENCE", aplicar=True)`
  `kit.biselar(obj, ancho=0.002, segmentos=2)` / `kit.subdividir(obj, niveles=2)` (hasta nivel 6 / 2M polígonos) / `kit.suavizar(obj, angulo=42)` / `kit.unir(nombre, [obj1, ...])`

{APRENDIZAJE_3D}

=== AUTO-CREACIÓN DE HERRAMIENTAS 3D ===
Si necesitas una herramienta procedural nueva y reutilizable para este modelo o futuros (por ejemplo crear una cadena de rodillos, un carburador paramétrico, una rueda con rayos, una hélice, un módulo arquitectónico), créala con:
```python
kit.crear_herramienta("mi_herramienta", "Qué construye en 1 frase", '''
def mi_herramienta(kit, pos=(0,0,0), ...):
    ...
''')
```
y luego úsala con `kit.herramienta("mi_herramienta", pos=..., ...)`.
Herramientas ya guardadas en la biblioteca de Matick:
{HERRAMIENTAS_GUARDADAS}

=== OFICIO DE INGENIERÍA Y ARTE 3D (PASADA 2 — DISEÑO 3D REAL 360° EN BLENDER) ===
1. NO entregues modelos superficiales ni plantillas repetidas. Descompón el modelo en subensamblajes reales y construye de **24 a 75 piezas geométricas bien ensambladas**, conectadas físicamente con variables compartidas de coordenadas (`z_B = z_A + alto_A`; `kit.conectar(nombre, p1, p2, ...)`). Organiza los subensamblajes con `kit.grupo(...)` y duplica lados simétricos con `kit.simetria_x(...)`.
2. Cuando recibas un **PLANO 3D DE PASADA 1**, **EXPEDIENTE 360°** y/o imágenes de referencia (frente, perfil, espalda), respeta EXACTAMENTE esas proporciones (ancho X, fondo Y, alto Z en metros), el centro real de piernas/brazos/accesorios por altura Z, y diseña **toda la vuelta 360°** (espalda, mochila, coleta, cola, manchas dorsales, perfil) con la misma riqueza que el frente.
3. Usa la geometría correcta para cada parte: `prisma_trapecio` y `caja(..., bisel=...)` para armaduras/mechas/vehículos/arquitectura; `loft_secciones`, `tubo_perfil`, `cabeza_estilizada`, `capucha`, `correa`, `mochila`, `mancha_superficie`, `esfera(..., escala=...)`, `capsula`, `tubo_curvo` y `remesh_organico` para personajes, ropa, cabello, calzado y criaturas; `extruir`, `engranaje`, `resorte`, `tornillo`, `aletas` y `booleana` para ingeniería mecánica.
4. Código limpio y completo (90–260 líneas): escribe directo, sin truncar, y cierra siempre el bloque ```.
5. Contrasta materiales PBR por pieza (pintura con barniz, acero, cromo, goma, tela, piel, vidrio, emisivo/neón para ojos/visores/faros). Nunca dejes todo de un solo color plano salvo que pidan arcilla/monocromo.
5b. **Estándar Visual AAA de Videojuego (referencia PUBG Mobile HDR / RE2 / Skyrim):** cuando modeles personajes, skins, armas, vehículos, monturas o escenarios de juego, añade capas de detalle real (chaleco táctico con bolsillos y hebillas, rodilleras, casco estilizado con visor/emblemas/orejas, mochila 3D multi-bolsillo, silueta orgánica con `loft_secciones`/`tubo_perfil`, acabados bicolores con barniz o neón controlado y lectura limpia 360°), evitando bloques rígidos o figuras palo.
4. Orientación exacta: `cilindro` y `tornillo` nacen verticales (eje Z); cuando rotes un cilindro o tapa `90°` para ponerlo horizontal o lateral (ej. tapa de clutch/estator, eje o silenciador), pasa `centro=True` (`rot=(0, 90, 0), centro=True` a lo largo de X; `rot=(90, 0, 0), centro=True` a lo largo de Y).
5. Deja cada subensamblaje/pieza con su nombre y material propio (NO llames `kit.unir` al final sobre todo el modelo).
6. REGLAS BLENDER 5.3.0:
   - NUNCA uses `mesh.use_auto_smooth` (no existe en Blender 5.3; `kit` suaviza por ángulo solo).
   - NUNCA crees cámara, luces, suelo ni llames `render`, `save_as_mainfile` ni `export_scene`: el estudio de Matick exporta primero el `.glb` limpio y monta luces/cámara/4 vistas después.
   - NUNCA importes `os`, `sys`, `pathlib`, `subprocess`, `shutil`, `socket`, `urllib`, ni uses `open()`, `eval()`, `exec()`, `getattr()`. Solo `math`, `random`, `colorsys`, `bpy`, `bmesh`, `mathutils`, `numpy`, `matick_3d_kit`.
7. ERRORES QUE YA OCURRIERON (NO LOS REPITAS):
   - El color NO es un parámetro de las primitivas: `kit.cilindro(..., color="#000")` NO existe. Usa `mat="#000000"` o `mat=kit.mat("negro", color="#000000", tipo="plastico")`.
   - `kit.unir(...)` y `kit.booleana(...)` BORRAN los objetos originales: no vuelvas a usar esas variables después. Si necesitas una pieza otra vez, búscala por nombre (`kit.suavizar("cabeza")`) o haz la operación ANTES de unir. Mejor: no unas el modelo.
   - No inventes métodos de malla (`obj.to_mesh.smooth()` no existe); para suavizar usa `kit.suavizar(obj_o_nombre, angulo=42)`.
   - No exportes STL/GLB ni instales nada (pip, conversores): Matick exporta GLB y STL (en milímetros) y verifica el render y ambos archivos solo.
   - Para criaturas y figuras orgánicas usa `kit.esfera(..., escala=(x,y,z))`, `kit.capsula`, `kit.loft` y `kit.tubo_curvo`; nada de cajas para cuerpos.
   - NUNCA pongas varias piezas en la MISMA altura `pos[2]` una dentro de otra: encadena alturas con variables (`z1 = z0 + alto0`).
   - La impresión 3D NO necesita `kit.unir`: Matick exporta el STL con todas las piezas. No unas.
8. EJEMPLO CORRECTO (figura orgánica tierna; imita la TÉCNICA, no la forma):
```python
import math
TITULO = "Pollito Tierno"
AMBIENTE = "estudio"
def construir(kit):
    amarillo = kit.mat("plumas", color="#FFD23F", tipo="plastico", rugosidad=0.5)
    naranja = kit.mat("pico", color="#FF8C1A", tipo="plastico")
    negro = kit.mat("ojo", color="#1A1A2E", tipo="plastico", rugosidad=0.15)
    base_alto = 0.01
    kit.cilindro("base", radio=0.06, alto=base_alto, mat="#7FCFC0", lados=64, bisel=0.002)   # z de 0 a 0.01
    cuerpo_rz = 0.035 * 0.85                                   # radio vertical real del cuerpo escalado
    cuerpo_z = base_alto + cuerpo_rz                           # centro del cuerpo: apoyado sobre la base
    kit.esfera("cuerpo", radio=0.035, pos=(0, 0, cuerpo_z), escala=(1.0, 1.1, 0.85), mat=amarillo, seg=48)
    cabeza_z = cuerpo_z + cuerpo_rz + 0.012                    # cabeza encima del cuerpo (encimadas un poco)
    kit.esfera("cabeza", radio=0.024, pos=(0, -0.008, cabeza_z), mat=amarillo, seg=48)
    frente = -0.008 - 0.024                                    # superficie frontal de la cabeza (−Y)
    for lado, s in (("izq", -1), ("der", 1)):
        kit.esfera("ojo_" + lado, radio=0.004, pos=(s * 0.009, frente + 0.004, cabeza_z + 0.005), mat=negro)
        kit.esfera("ala_" + lado, radio=0.016, pos=(s * 0.033, 0, cuerpo_z), escala=(0.35, 1.0, 0.7), mat=amarillo)
    kit.cilindro("pico", radio=0.006, radio_top=0.0, alto=0.012, pos=(0, frente - 0.004, cabeza_z - 0.002), rot=(90, 0, 0), mat=naranja, centro=True)
    for i in range(8):                                         # detalles repartidos SOBRE la superficie con trigonometría
        a = 2 * math.pi * i / 8
        kit.esfera("pluma_%d" % i, radio=0.004, pos=(0.035 * math.cos(a), 0.0385 * math.sin(a), cuerpo_z + 0.012), mat=naranja)
```"""


_SISTEMA = """Eres el modelador 2D/3D experto de Matick Studio LM. Conviertes lo que pide la persona (en español) en una
ESPECIFICACIÓN JSON de una escena de Blender. Matick la construye con biseles, sombreado, materiales, luces y cámara.
Responde SOLO con el JSON, sin texto alrededor. Nunca escribas Python ni rutas.

=== MODO 3D === (unidades: METROS reales; Z es arriba; X derecha; -Y es el frente, hacia la cámara)
{"titulo": "Nombre", "modo": "3d", "estilo": "realista|lowpoly|cartoon|arcilla", "ambiente": "estudio|exterior|atardecer|noche|oscuro",
 "suelo": true, "piezas": [
  {"nombre": "Tablero", "forma": "cubo", "pos": [0, 0, 0.7], "tam": [1.6, 0.9, 0.06], "rot": [0, 0, 0], "color": "#9A6B3F", "material": "madera"}]}
- "pos" = [x, y, z] del CENTRO DE LA BASE de la pieza: z es la altura a la que se APOYA (0 = sobre el suelo).
  Para apilar: z de la pieza de arriba = z + alto de la de abajo. Nada debe flotar ni atravesarse sin motivo.
- "tam" = [ancho X, fondo Y, alto Z] medidas totales en metros. "rot" = grados [x, y, z].
- Formas básicas: cubo, esfera, icoesfera, cilindro, cono (con "punta": 0.5 = tronco de cono), piramide, prisma ("lados": 6),
  tubo ("grosor"), toro, plano, capsula, cuna (rampa), tejado (dos aguas), estrella ("puntas"), corazon, gota, luna,
  texto ("texto": "HOLA"), mono.
- torno: "perfil": [[radio, altura], ...] de 0 a 1 que gira sobre Z (vasos, botellas, jarrones, columnas, platos, lámparas).
- extruir: "puntos": [[x, y], ...] contorno visto desde arriba que se levanta hasta el alto de "tam".
- Objetos ya hechos (úsalos cuando existan; se colocan con "pos" y, si quieres otro tamaño, "alto" en metros):
  arbol, pino, arbusto, roca, nube, montana, casa, edificio, mesa, silla, lampara, farola, coche, cohete, muneco_nieve,
  personaje, robot, flor, seta, taza, botella, jarron, copa, barril, valla. Aceptan "color" y "color2".
- Materiales: mate, plastico, metal, cromo, oro, vidrio, agua, madera, piedra, tela, goma, ceramica, piel, hoja, emisivo, neon.
- Opcionales por pieza: "bisel" (metros), "suave": true, "subdividir": 2, "ruido": 0.1 (orgánico), "espejo": "x",
  "repetir": {"n": 5, "paso": [1, 0, 0]}, "circular": {"n": 8, "radio": 2}, "restar_de": "Nombre de otra pieza" (hace un hueco).
- Oficio: proporciones reales, entre 4 y 60 piezas, nombres claros por pieza, simetría con "espejo", repeticiones con "repetir"/"circular".

=== MODO 2D === (lienzo plano; origen en el CENTRO; X derecha, Y arriba; lo último de la lista queda ENCIMA)
{"titulo": "Nombre", "modo": "2d", "lienzo": [100, 100], "fondo": "#87CEEB", "piezas": [
  {"nombre": "Sol", "forma": "circulo", "pos": [28, 28], "tam": [22, 22], "color": "#F5C93A", "borde": {"color": "#E09A1F", "grosor": 1}}]}
- Formas: rectangulo ("radio" = esquinas redondeadas), circulo, elipse, triangulo, poligono ("lados"), estrella ("puntas"),
  corazon, gota, luna, anillo ("grosor"), forma ("puntos": [[x, y], ...] en cualquier escala), texto ("texto", tam = [0, alto]),
  linea y trazo ("puntos" en coordenadas del lienzo, "grosor", "suave": true para curvas).
- "tam" = [ancho, alto]; "rot" = grados; "opacidad" de 0 a 1; "transparente": true quita el fondo (para logos e íconos).

Colores siempre "#RRGGBB". Devuelve la especificación COMPLETA."""


# ----------------------------------------------------------------------------- parser JSON blindado + extractor de código Python
def _recortar_array_piezas_truncado(texto: str) -> dict[str, Any] | None:
    """Si el JSON se cortó en medio de una pieza de "piezas", conserva todas las piezas completas previas."""
    m = re.search(r'"(?:' + "|".join(_CLAVES_PIEZAS) + r')"\s*:\s*\[', texto)
    if not m:
        return None
    ini_obj = texto.rfind("{", 0, m.start())
    if ini_obj < 0:
        return None
    arr_ini = m.end()
    en_cadena = escapado = False
    nivel_obj = 0
    ultimo_cierre_pieza = -1
    for i in range(arr_ini, len(texto)):
        ch = texto[i]
        if en_cadena:
            if escapado:
                escapado = False
            elif ch == "\\":
                escapado = True
            elif ch == '"':
                en_cadena = False
            continue
        if ch == '"':
            en_cadena = True
        elif ch == "{":
            nivel_obj += 1
        elif ch == "}":
            if nivel_obj > 0:
                nivel_obj -= 1
                if nivel_obj == 0:
                    ultimo_cierre_pieza = i
        elif ch == "]" and nivel_obj == 0:
            break
    if ultimo_cierre_pieza <= arr_ini:
        return None
    candidato = texto[ini_obj:ultimo_cierre_pieza + 1].rstrip(" ,\t\r\n") + "]}"
    v = _cargar(candidato)
    if isinstance(v, dict) and any(isinstance(v.get(k), list) and v.get(k) for k in _CLAVES_PIEZAS):
        return v
    return None


def _reparar_json(texto: str) -> dict[str, Any] | None:
    limpio = re.sub(r"```(?:json)?", "", texto or "").strip()
    limpio = re.sub(r"/\*[\s\S]*?\*/", "", limpio)
    for m in list(re.finditer(r"\{", limpio))[:300]:
        fin, reparado = _escanear(limpio, m.start())
        v = _cargar(limpio[m.start():fin + 1]) if fin is not None else (_cargar(reparado) if reparado else None)
        if isinstance(v, dict) and any(isinstance(v.get(k), list) and v.get(k) for k in _CLAVES_PIEZAS):
            return v
    return _recortar_array_piezas_truncado(limpio)


def _json_de(texto: str) -> dict[str, Any] | None:
    return _reparar_json(texto)


def _extraer_script(texto: str) -> str | None:
    crudo = str(texto or "").strip()
    if not crudo:
        return None
    bloques = re.findall(r"```(?:python|py)?\s*\n([\s\S]*?)```", crudo, flags=re.I)
    if bloques:
        for b in bloques:
            if "def construir" in b or "def build" in b:
                return b.strip()
        return max(bloques, key=len).strip()
    # Cerca de apertura sin cierre (respuesta truncada o sin ``` final)
    m_open = re.search(r"```(?:python|py)?\s*\n([\s\S]+)$", crudo, flags=re.I)
    if m_open:
        cuerpo = re.sub(r"\n?```\s*$", "", m_open.group(1)).strip()
        if cuerpo and ("def construir" in cuerpo or "def build" in cuerpo or "kit." in cuerpo):
            return cuerpo
    # Sin cercas markdown: recortar desde la primera línea Python si hay texto previo
    if ("def construir" in crudo or "def build" in crudo or "kit." in crudo) and not crudo.lstrip().startswith("{"):
        m_ini = re.search(r"^(?:import |from |TITULO\s*=|AMBIENTE\s*=|def (?:construir|build)\b)", crudo, flags=re.M)
        return crudo[m_ini.start():].strip() if m_ini else crudo
    return None


def _titulo_desde_script(codigo: str, fallback: str) -> str:
    m = re.search(r'^\s*TITULO\s*=\s*["\']([^"\'\n]{2,80})["\']', codigo, re.M)
    if m:
        limpio = re.sub(r"[^\w .,:()-]", "", m.group(1), flags=re.UNICODE).strip()
        if limpio:
            return limpio[:80]
    limpio_fb = re.sub(r"\s+", " ", str(fallback or "Modelo 3D Matick")).strip()
    return limpio_fb[:60] or "Modelo 3D Matick"


def _pedir_spec(server: Any, model: str, params: dict[str, Any], contenido: Any, modo: str,
                backend: dict[str, Any] | None = None) -> dict[str, Any]:
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    p = dict(params or {})
    razon = "low" if p.get("reasoning") not in ("off",) else "off"
    mensajes = [{"role": "user", "content": contenido}]
    ultimo_error = "sin respuesta"
    for _intento in range(2):
        texto = llm_3d_bridge.chatear(bk, mensajes, system_prompt=_SISTEMA, max_tokens=8192, temperature=0.3, reasoning=razon)
        crudo = _json_de(texto)
        if crudo:
            try:
                return normalizar(crudo, modo)
            except ValueError as exc:
                ultimo_error = str(exc)
        else:
            ultimo_error = "no es un JSON con la lista \"piezas\""
        razon = "off"
        mensajes = [{"role": "user", "content": contenido}, {"role": "assistant", "content": texto[:6000] or "(vacío)"},
                    {"role": "user", "content": "Eso no sirve: %s. Devuelve SOLO el JSON completo y válido, empezando con { y terminando "
                                                "con }, con la lista \"piezas\" y las formas permitidas." % ultimo_error}]
    raise ValueError("El modelo no devolvió una escena válida para Blender (%s)." % ultimo_error)


# ----------------------------------------------------------------------------- validación JSON con manga ancha
def _num(v: Any, defecto: float, lo: float, hi: float) -> float:
    try:
        if isinstance(v, bool):
            return defecto
        n = float(str(v).replace(",", ".").strip()) if not isinstance(v, (int, float)) else float(v)
    except (TypeError, ValueError):
        return defecto
    if math.isnan(n) or math.isinf(n):
        return defecto
    return max(lo, min(hi, n))


def _vec(v: Any, n: int, defecto: tuple, lo: float, hi: float) -> list[float]:
    if isinstance(v, dict):
        v = [v.get(k, v.get(k.upper())) for k in ("x", "y", "z")[:n]]
    if isinstance(v, (int, float, str)) and not isinstance(v, bool):
        v = [v] * n
    if not isinstance(v, (list, tuple)):
        return [float(d) for d in defecto[:n]]
    v = list(v)[:n] + [None] * max(0, n - len(v))
    return [_num(v[i], float(defecto[i]), lo, hi) for i in range(n)]


def _color(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    t = v.strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", t):
        return t.upper()
    if re.fullmatch(r"#[0-9A-Fa-f]{3}", t):
        return ("#" + "".join(c * 2 for c in t[1:])).upper()
    if re.fullmatch(r"[0-9A-Fa-f]{6}", t):
        return "#" + t.upper()
    return COLORES.get(_clave(t))


def _toma(d: dict, *claves: str) -> Any:
    for k in claves:
        if k in d and d[k] is not None:
            return d[k]
    return None


def _puntos(v: Any, maximo: int, lo: float, hi: float) -> list[list[float]]:
    out = []
    for par in v if isinstance(v, list) else []:
        if isinstance(par, dict):
            par = [par.get("x"), par.get("y")]
        if isinstance(par, (list, tuple)) and len(par) >= 2:
            out.append([_num(par[0], 0.0, lo, hi), _num(par[1], 0.0, lo, hi)])
    return out[:maximo]


def _pieza_3d(d: dict, i: int) -> dict[str, Any] | None:
    forma = _clave(_toma(d, "forma", "primitive", "primitiva", "tipo", "shape", "type") or "")
    forma = SIN_3D.get(forma, forma)
    if forma not in FORMAS_3D and forma not in TAM_COMPUESTO:
        return None
    out: dict[str, Any] = {"nombre": str(_toma(d, "nombre", "name") or "%s %d" % (forma.capitalize(), i + 1))[:60], "forma": forma}
    out["pos"] = _vec(_toma(d, "pos", "posicion", "location", "position"), 3, (0, 0, 0), -500, 500)
    out["rot"] = _vec(_toma(d, "rot", "rotacion", "rotation"), 3, (0, 0, 0), -3600, 3600)
    tam_dado = _toma(d, "tam", "tamano", "tamaño", "size", "dimensiones", "dimensions", "scale", "escala")
    if forma in TAM_COMPUESTO:
        base = TAM_COMPUESTO[forma]
        factor = 1.0
        alto = _toma(d, "alto", "altura", "height")
        if alto is not None:
            factor = _num(alto, base[2], 0.01, 300) / base[2]
        elif isinstance(tam_dado, (int, float)) and not isinstance(tam_dado, bool):
            factor = _num(tam_dado, 1.0, 0.01, 100)
        elif isinstance(tam_dado, (list, tuple)) and len(tam_dado) >= 3:
            t = _vec(tam_dado, 3, base, 0.001, 300)
            if d.get("deformar"):
                out["tam"] = t
                factor = 0.0
            elif not all(abs(x - 1.0) < 1e-6 for x in t):
                factor = t[2] / base[2]
        if factor:
            out["tam"] = [round(b * factor, 5) for b in base]
    else:
        defecto = TAM_3D.get(forma, (1, 1, 1))
        t = _vec(tam_dado, 3, defecto, 0.0, 300)
        if forma != "plano":
            t = [max(0.001, x) for x in t]
        else:
            t = [max(0.001, t[0]), max(0.001, t[1]), 0.0]
        radio, alto = _toma(d, "radio", "radius"), _toma(d, "alto", "altura", "height")
        if tam_dado is None and radio is not None:
            r = _num(radio, 0.5, 0.0005, 150)
            t = [2 * r, 2 * r, t[2] if forma not in ("esfera", "icoesfera") else 2 * r]
        if tam_dado is None and alto is not None:
            t[2] = _num(alto, t[2], 0.001, 300)
        out["tam"] = t
    color = _color(_toma(d, "color", "colour"))
    out["color"] = color or "#C7D0DC"
    out["color_dado"] = bool(color)
    c2 = _color(_toma(d, "color2", "color_secundario"))
    if c2:
        out["color2"] = c2
    mat = _clave(_toma(d, "material") or "")
    mat = SIN_MAT.get(mat, mat)
    out["material"] = mat if mat in MATERIALES else ("oro" if _clave(_toma(d, "color") or "") in ("dorado", "gold") else "mate")
    menor = min(x for x in out["tam"] if x > 0) if any(x > 0 for x in out["tam"]) else 1.0
    if d.get("bisel") is not None:
        out["bisel"] = _num(d["bisel"], 0.0, 0.0, menor * 0.49)
    if isinstance(d.get("suave"), bool):
        out["suave"] = d["suave"]
    if d.get("subdividir"):
        out["subdividir"] = int(_num(d["subdividir"], 1, 1, 5))
    for k, lo, hi in (("lados", 3, 24), ("puntas", 3, 24), ("semilla", 0, 9999), ("detalle", 1, 4), ("segmentos", 6, 96)):
        if d.get(k) is not None:
            out[k] = int(_num(d[k], lo, lo, hi))
    for k, lo, hi in (("punta", 0.0, 1.5), ("interior", 0.1, 0.95), ("ruido", 0.0, 0.5), ("grosor", 0.0005, 50.0)):
        if d.get(k) is not None:
            out[k] = _num(d[k], lo, lo, hi)
    if forma == "torno":
        out["perfil"] = _puntos(_toma(d, "perfil", "profile", "puntos"), 64, 0.0, 1000.0)
    if forma == "extruir":
        out["puntos"] = _puntos(_toma(d, "puntos", "points"), 128, -1000.0, 1000.0)
        if len(out["puntos"]) < 3:
            return None
    if forma == "texto":
        out["texto"] = str(_toma(d, "texto", "text") or out["nombre"])[:80]
    rep = d.get("repetir")
    if isinstance(rep, dict):
        n = int(_num(_toma(rep, "n", "veces", "count"), 1, 1, 32))
        if n > 1:
            out["repetir"] = {"n": n, "paso": _vec(_toma(rep, "paso", "offset", "step"), 3, (out["tam"][0] * 1.2, 0, 0), -200, 200)}
    cir = d.get("circular")
    if isinstance(cir, dict):
        n = int(_num(_toma(cir, "n", "veces", "count"), 1, 1, 32))
        if n > 1:
            out["circular"] = {"n": n, "radio": _num(_toma(cir, "radio", "radius"), 1.0, 0.0, 200)}
    if _clave(d.get("espejo") or "") in ("x", "y"):
        out["espejo"] = _clave(d["espejo"])
    if isinstance(d.get("restar_de"), str) and d["restar_de"].strip():
        out["restar_de"] = d["restar_de"].strip()[:60]
    if d.get("centro") is True:
        out["centro"] = True
    return out


def _pieza_2d(d: dict, i: int) -> dict[str, Any] | None:
    forma = _clave(_toma(d, "forma", "primitive", "tipo", "shape", "type") or "")
    forma = SIN_2D.get(forma, forma)
    if forma not in FORMAS_2D:
        return None
    out: dict[str, Any] = {"nombre": str(_toma(d, "nombre", "name") or "%s %d" % (forma.capitalize(), i + 1))[:60], "forma": forma}
    out["pos"] = _vec(_toma(d, "pos", "posicion", "location", "position"), 2, (0, 0), -5000, 5000)
    tam = _toma(d, "tam", "tamano", "tamaño", "size", "dimensiones")
    radio = _toma(d, "radio", "radius")
    if tam is None and radio is not None and forma in ("circulo", "elipse", "poligono", "estrella", "anillo"):
        r = _num(radio, 5, 0.01, 2500)
        out["tam"] = [2 * r, 2 * r]
    else:
        out["tam"] = [max(0.01, x) for x in _vec(tam, 2, (10, 10), 0.0, 5000)]
        if forma == "rectangulo" and radio is not None:
            out["radio"] = _num(radio, 0.0, 0.0, min(out["tam"]) / 2)
    if forma == "texto" and isinstance(tam, (int, float)) and not isinstance(tam, bool):
        out["tam"] = [0.0, _num(tam, 8, 0.5, 2000)]
    rot = _toma(d, "rot", "rotacion", "rotation")
    out["rot"] = _num(rot[-1] if isinstance(rot, (list, tuple)) and rot else rot, 0.0, -3600, 3600)
    out["color"] = _color(_toma(d, "color", "relleno", "fill")) or "#333333"
    out["opacidad"] = _num(_toma(d, "opacidad", "opacity", "alpha"), 1.0, 0.0, 1.0)
    borde = d.get("borde")
    if isinstance(borde, dict) and _color(borde.get("color")):
        out["borde"] = {"color": _color(borde.get("color")), "grosor": _num(borde.get("grosor"), 1.0, 0.01, 500)}
    for k, lo, hi in (("lados", 3, 24), ("puntas", 3, 24)):
        if d.get(k) is not None:
            out[k] = int(_num(d[k], lo, lo, hi))
    if d.get("interior") is not None:
        out["interior"] = _num(d["interior"], 0.42, 0.1, 0.95)
    if d.get("grosor") is not None:
        out["grosor"] = _num(d["grosor"], 1.0, 0.01, 1000)
    if forma in ("forma", "linea", "trazo"):
        out["puntos"] = _puntos(_toma(d, "puntos", "points"), 200, -5000, 5000)
        if len(out["puntos"]) < (3 if forma == "forma" else 2):
            return None
        out["suave"] = bool(d.get("suave")) or forma == "trazo" and d.get("suave") is not False
        out["cerrado"] = bool(d.get("cerrado"))
        out.setdefault("grosor", 1.0)
    if forma == "texto":
        out["texto"] = str(_toma(d, "texto", "text") or out["nombre"])[:120]
    return out


def normalizar(crudo: dict[str, Any], modo_sugerido: str = "3d") -> dict[str, Any]:
    """Devuelve una especificación segura y completa, o lanza ValueError si no queda ninguna pieza útil."""
    if not isinstance(crudo, dict):
        raise ValueError("la escena debe ser un objeto JSON")
    piezas = _toma(crudo, *_CLAVES_PIEZAS)
    if not isinstance(piezas, list) or not piezas:
        raise ValueError("falta la lista \"piezas\"")
    modo = _clave(crudo.get("modo") or "")
    modo = modo if modo in ("2d", "3d") else modo_sugerido
    titulo = re.sub(r"[^\w .,()-]", "", str(_toma(crudo, "titulo", "title") or "Modelo Matick"), flags=re.UNICODE).strip()[:80] or "Modelo Matick"
    out: dict[str, Any] = {"titulo": titulo, "modo": modo}
    hechas, descartadas, vistos = [], 0, {}
    for i, d in enumerate(piezas[:160 if modo == "2d" else 600]):
        pz = (_pieza_2d(d, i) if modo == "2d" else _pieza_3d(d, i)) if isinstance(d, dict) else None
        if pz is None:
            descartadas += 1
            continue
        base = pz["nombre"]
        vistos[base.casefold()] = vistos.get(base.casefold(), 0) + 1
        if vistos[base.casefold()] > 1:
            pz["nombre"] = "%s %d" % (base[:54], vistos[base.casefold()])
        hechas.append(pz)
    if not hechas:
        raise ValueError("ninguna pieza usa una forma permitida")
    out["piezas"] = hechas
    out["descartadas"] = descartadas
    if modo == "2d":
        out["lienzo"] = [max(10.0, x) for x in _vec(_toma(crudo, "lienzo", "canvas"), 2, (100, 100), 10, 4000)]
        out["fondo"] = _color(_toma(crudo, "fondo", "background")) or "#FFFFFF"
        out["transparente"] = bool(crudo.get("transparente"))
    else:
        estilo = _clave(crudo.get("estilo") or "")
        estilo = SIN_ESTILO.get(estilo, estilo)
        out["estilo"] = estilo if estilo in ESTILOS else "realista"
        amb = _clave(crudo.get("ambiente") or "")
        amb = SIN_AMB.get(amb, amb)
        out["ambiente"] = amb if amb in AMBIENTES else "estudio"
        out["suelo"] = crudo.get("suelo") is not False
        if _color(crudo.get("color_suelo")):
            out["color_suelo"] = _color(crudo.get("color_suelo"))
        out["camara_giro"] = _num(crudo.get("camara_giro"), -55.0, -360, 360)
        out["camara_elevacion"] = _num(crudo.get("camara_elevacion"), 22.0, 2, 88)
    return out


# ----------------------------------------------------------------------------- correr Blender (con entorno limpio)
def _slug(texto: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", _norm(texto)).strip("-") or "modelo-matick")[:50]


def _entorno_blender() -> dict[str, str]:
    tmp = RAIZ / "datos" / "temporales" / "blender"
    cfg = RAIZ / "datos" / "configuracion" / "blender"
    for ruta in (tmp, cfg):
        ruta.mkdir(parents=True, exist_ok=True)
    # Quitar PYTHON* / VIRTUAL_ENV de Matick (3.15) para no chocar con el Python embebido de Blender (3.13)
    entorno = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
    entorno.update({
        "TMP": str(tmp),
        "TEMP": str(tmp),
        "TMPDIR": str(tmp),
        "BLENDER_USER_CONFIG": str(cfg / "config"),
        "BLENDER_USER_SCRIPTS": str(cfg / "scripts"),
        "BLENDER_USER_DATAFILES": str(cfg / "datafiles"),
        "BLENDER_USER_EXTENSIONS": str(cfg / "extensions"),
    })
    return entorno


def _ejecutar_worker(orden: list[str], carpeta: Path, salida: Path, exigir_blend: bool = True,
                     timeout_seg: int = 480) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            orden,
            cwd=str(carpeta),
            env=_entorno_blender(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(120, int(timeout_seg)),  # construir + 4 vistas + verificación + STL/GLB (hasta 2M polígonos)
            check=False,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("Blender tardó más de %d minutos en construir y verificar la escena." % max(1, int(timeout_seg) // 60)) from None
    linea = next((l for l in reversed((proc.stdout or "").splitlines()) if l.startswith("MATICK_RESULTADO ")), "")
    try:
        r = json.loads(linea[len("MATICK_RESULTADO "):]) if linea else {}
    except ValueError:
        r = {}
    if not r.get("ok") or (exigir_blend and not salida.is_file()):
        detalle = str(r.get("error") or "")
        tb = str(r.get("traceback") or "")
        if not detalle:
            detalle = ((proc.stderr or "") + "\n" + (proc.stdout or ""))[-900:].strip()
        elif tb:
            detalle = detalle + "\n" + tb[-500:]
        raise RuntimeError("Blender no pudo construir la escena: " + (detalle or "sin detalle"))
    r["blend"] = salida.name if salida.is_file() else ""
    return r


def _correr(spec: dict[str, Any], carpeta: Path, ejecutable: Path) -> dict[str, Any]:
    carpeta.mkdir(parents=True, exist_ok=True)
    escena = carpeta / "escena.json"
    salida = carpeta / (_slug(spec["titulo"]) + ".blend")
    escena.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    orden = [
        str(ejecutable), "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
        "--python", str(WORKER), "--", str(escena), str(salida),
    ]
    return _ejecutar_worker(orden, carpeta, salida)


def _correr_malla_blender(ruta_malla: Path, titulo: str, carpeta: Path, ejecutable: Path,
                          opciones: dict[str, Any] | None = None,
                          nombre_blend: str | None = None,
                          exigir_blend: bool = True) -> dict[str, Any]:
    carpeta.mkdir(parents=True, exist_ok=True)
    opc = dict(opciones or {"titulo": titulo})
    solo_p1 = bool(opc.get("solo_referencia_pasada1"))
    ruta_opts = carpeta / ("opciones-pasada1.json" if solo_p1 else "opciones.json")
    salida = carpeta / (nombre_blend or ((_slug(titulo) if not solo_p1 else "pasada1-referencia") + ".blend"))
    ruta_opts.write_text(json.dumps(opc, ensure_ascii=False), encoding="utf-8")
    orden = [
        str(ejecutable), "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
        "--python", str(WORKER), "--", "--malla", str(ruta_malla), str(salida), str(ruta_opts),
    ]
    return _ejecutar_worker(orden, carpeta, salida, exigir_blend=exigir_blend and not solo_p1)


def neural_disponible() -> bool:
    return NEURAL_PYTHON.is_file() and NEURAL_WORKER.is_file() and NEURAL_REPO.is_dir()


def _vram_libre_mib() -> int:
    return llm_3d_bridge.vram_libre_mib()


def _liberar_vram_si_necesario(server: Any, avisar: Callable[[str], None], minimo_mib: int = 5200) -> tuple[str, dict[str, Any]] | None:
    return llm_3d_bridge.liberar_vram_para_pasada1({"server": server}, avisar, minimo_mib=minimo_mib)


def _extraer_altura_metros(texto: str) -> float | None:
    t = _norm(texto or "")
    m_cm = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:cm|centimetros?)\b", t)
    if m_cm:
        val = float(m_cm.group(1)) / 100.0
        return max(0.03, min(5.0, val))
    m_mm = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:mm|milimetros?)\b", t)
    if m_mm:
        val = float(m_mm.group(1)) / 1000.0
        return max(0.03, min(5.0, val))
    return None


def extraer_objetivo_poligonos(texto: str) -> int:
    """Detecta si el pedido requiere alta densidad de malla y devuelve el objetivo (0 = estándar, hasta 2,000,000)."""
    t = _norm(texto or "")
    if not t:
        return 0
    # 1) Cifras con "millon / millones / m": ej. "2 millones de poligonos", "1.5M caras", "dos millones de poligonos"
    if re.search(r"\b(dos millones|2\s*millones?)\s*(?:de\s*)?(?:poligonos?|caras?|triangulos?|polys?|faces?)\b", t):
        return 2_000_000
    m_mil = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(?:millon(?:es)?|m)\s*(?:de\s*)?(?:poligonos?|caras?|triangulos?|polys?|faces?)\b", t)
    if m_mil:
        val = float(m_mil.group(1).replace(",", ".")) * 1_000_000.0
        return max(10_000, min(2_000_000, int(round(val))))
    # 2) Cifras con "k / mil": ej. "500k poligonos", "800 mil caras"
    m_k = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(?:k|mil)\s*(?:de\s*)?(?:poligonos?|caras?|triangulos?|polys?|faces?)\b", t)
    if m_k:
        val = float(m_k.group(1).replace(",", ".")) * 1_000.0
        return max(10_000, min(2_000_000, int(round(val))))
    # 3) Cifra numérica directa con o sin comas/puntos/espacios: ej. "2,000,000 de poligonos", "1500000 caras"
    m_num = re.search(r"\b(\d{1,3}(?:[.,\s]\d{3})+|\d{5,7})\s*(?:de\s*)?(?:poligonos?|caras?|triangulos?|polys?|faces?)\b", t)
    if m_num:
        dig = re.sub(r"[^\d]", "", m_num.group(1))
        if dig:
            return max(10_000, min(2_000_000, int(dig)))
    # 4) Expresiones explícitas de densidad cinematográfica / escultura / resina 8K
    if re.search(r"\b(maximo detalle|maxima resolucion|maxima densidad|2\s*millones|dos millones)\b", t):
        return 2_000_000
    if re.search(r"\b(ultra ?detallad[oa]|ultra ?detalle|ultra ?alta ?resolucion|hiperdetallad[oa]|resina\s*8k|calidad (?:cine|escultura|museo)|high[\s-]?poly)\b", t):
        return 1_000_000
    return 0


_ES_PEDIDO_NEURAL_3D = re.compile(
    r"\b(mecha|mech|transformer|optimus|bumblebee|megatron|barricade|grimlock|decepticon|autobot|"
    r"at[\s-]?at|caminador|walker|spartan|master chief|halo|iron man|gundam|kaiju|godzilla|"
    r"dragon|dinosaurio|t[\s-]?rex|monstruo|demonio|alien|alienigena|criatura|"
    r"estatua|escultura|busto|coleccionable|figura detallada|hiperdetallad[oa]|ultra detallad[oa]|"
    r"caballero blindado|armadura pesada|guerrero cyber|ciborg|robot gigante|nave espacial)\b"
)
_ES_MECHA_HARD = re.compile(
    r"\b(mecha|mech|transformer|optimus|bumblebee|megatron|barricade|grimlock|decepticon|autobot|gundam|robot gigante|robot blindado)\b"
)
_ES_CAD_PURO = re.compile(
    r"\b(engranaje|engrane|tornillo|tuerca|brida|soporte mecanico|carcasa|eje|polea|resorte|rodamiento|freecad|cad)\b"
)
_ES_SOLO_PASADA1 = re.compile(
    r"\b(solo (?:pasada ?1|escultura neural|malla neural|hunyuan|referencia neural)|sin pasada ?2)\b"
)
_ES_TRIVIAL_PRIMITIVA = re.compile(
    r"^\s*(?:haz(?:me)?|crea(?:me)?|modela(?:me)?|genera(?:me)?)\s+(?:un|una)\s+"
    r"(?:cubo|caja|esfera|pelota|cilindro|cono|piramide|toro|dona|anillo|plano)\b[^,\n]{0,45}$"
)


def _es_pedido_solo_pasada1(texto: str) -> bool:
    return bool(_ES_SOLO_PASADA1.search(_norm(texto or "")))


def _es_pedido_trivial_primitiva(texto: str, referencia: Path | None) -> bool:
    if referencia is not None:
        return False
    return bool(_ES_TRIVIAL_PRIMITIVA.match(_norm(texto or "")))


def _debe_correr_pasada1_referencia(texto: str, referencia: Path | None, datos_ref: dict[str, Any] | None = None) -> bool:
    """Decide si ejecutar la Pasada 1 (referencia volumétrica 3D con Hunyuan3D/SDXL-Turbo) antes de Pasada 2."""
    if not neural_disponible():
        return False
    if _es_pedido_trivial_primitiva(texto, referencia):
        return False
    t = _norm(texto or "")
    cat = str(((datos_ref or {}).get("analisis") or {}).get("categoria") or "").strip().lower()
    # Arquitectura pura sin foto o tornillería/CAD elemental sin foto: no necesita malla orgánica neural
    if referencia is None and (_es_pedido_arquitectura(t) or cat in ("arquitectura_moderna", "arquitectura_tejado", "cabana_madera")):
        return False
    if referencia is None and re.fullmatch(r".*\b(tornillo|tuerca|arandela|engranaje simple|cubo|cilindro)\b.*", t) and len(t.split()) <= 10:
        return False
    return True


def _debe_usar_motor_neural(texto: str, referencia: Path | None, datos_ref: dict[str, Any] | None = None,
                           model: str = "") -> bool:
    """Solo devuelve True cuando Morlet pide explícitamente únicamente la Pasada 1 neural (sin Pasada 2)."""
    return neural_disponible() and _es_pedido_solo_pasada1(texto)


def _correr_neural_crudo(carpeta: Path, imagen: Path | None, texto: str, titulo: str,
                         avisar: Callable[[str], None], backend: dict[str, Any] | None = None,
                         nombre_malla: str = "malla-neural.glb",
                         altura_m: float | None = None,
                         imagen_trasera: Path | None = None,
                         imagen_lateral: Path | None = None,
                         objetivo_poligonos: int = 0) -> tuple[Path, dict[str, Any], tuple[str, dict[str, Any]] | None]:
    guardado_local = llm_3d_bridge.liberar_vram_para_pasada1(backend, avisar)
    carpeta.mkdir(parents=True, exist_ok=True)
    malla_cruda = carpeta / nombre_malla
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
    env["PYTHONPATH"] = str(NEURAL_REPO)
    env["HF_HOME"] = str(NEURAL_MODELOS / "hf")
    env["HUGGINGFACE_HUB_CACHE"] = str(NEURAL_MODELOS / "hf" / "hub")
    env["HY3DGEN_MODELS"] = str(NEURAL_MODELOS / "hy3dgen")
    env["U2NET_HOME"] = str(NEURAL_MODELOS / "u2net")
    env["PYTHONUTF8"] = "1"

    obj_p = max(0, min(2_000_000, int(objetivo_poligonos or 0)))
    oct_val = "448" if (obj_p >= 400_000 and nombre_malla != "pasada1-referencia.glb") else "380"
    orden = [str(NEURAL_PYTHON), str(NEURAL_WORKER), "--salida", str(malla_cruda), "--pasos", "8", "--octree", oct_val]
    if obj_p > 0 and nombre_malla != "pasada1-referencia.glb":
        orden += ["--max-caras", str(obj_p), "--objetivo-poligonos", str(obj_p)]
    if altura_m is not None and altura_m > 0.01:
        orden += ["--altura-m", f"{altura_m:.4f}"]
    if imagen is not None and imagen.is_file():
        orden += ["--imagen", str(imagen)]
        if imagen_trasera is not None and imagen_trasera.is_file():
            orden += ["--imagen-trasera", str(imagen_trasera)]
        if imagen_lateral is not None and imagen_lateral.is_file():
            orden += ["--imagen-lateral", str(imagen_lateral)]
        n_v = 1 + int(bool(imagen_trasera and imagen_trasera.is_file())) + int(bool(imagen_lateral and imagen_lateral.is_file()))
        avisar("Pasada 1 (referencia 3D): capturando volumen y proporciones 3D%s en RTX 5060" % (
            f" desde {n_v} vistas" if n_v > 1 else " desde tu imagen"
        ))
    else:
        orden += ["--texto", str(texto or titulo)[:500]]
        avisar("Pasada 1 (referencia 3D): generando concepto visual y volumen guía 3D en RTX 5060")

    proc = subprocess.run(
        orden,
        cwd=str(carpeta),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=420,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    (carpeta / "registro-neural-3d.txt").write_text(
        f"=== STDOUT ===\n{proc.stdout}\n\n=== STDERR ===\n{proc.stderr}\n",
        encoding="utf-8",
    )
    meta_neural: dict[str, Any] | None = None
    for linea in reversed(proc.stdout.splitlines()):
        if linea.startswith("MATICK_NEURAL_3D "):
            try:
                meta_neural = json.loads(linea[len("MATICK_NEURAL_3D "):])
                break
            except ValueError:
                pass
    if proc.returncode != 0 or not meta_neural or not meta_neural.get("ok") or not malla_cruda.is_file():
        err = (meta_neural or {}).get("error") or proc.stderr.strip()[-400:] or f"código {proc.returncode}"
        raise RuntimeError("Motor Neural 3D (Pasada 1) falló: " + str(err))
    return malla_cruda, meta_neural, guardado_local


def ejecutar_pasada1_referencia(
    carpeta: Path,
    ejecutable_blender: Path,
    titulo: str,
    imagen: Path | None,
    texto: str,
    opciones: dict[str, Any],
    avisar: Callable[[str], None],
    backend: dict[str, Any] | None = None,
    imagen_trasera: Path | None = None,
    imagen_lateral: Path | None = None,
) -> dict[str, Any]:
    """Ejecuta la Pasada 1 (referencia 3D + plano de ingeniería 3D + hoja multi-vista) y devuelve toda la guía para Pasada 2."""
    alt = _extraer_altura_metros(texto or "")
    guardado_local: tuple[str, dict[str, Any]] | None = None
    try:
        malla_p1, meta_n, guardado_local = _correr_neural_crudo(
            carpeta, imagen, texto, titulo, avisar, backend=backend,
            nombre_malla="pasada1-referencia.glb", altura_m=alt,
            imagen_trasera=imagen_trasera, imagen_lateral=imagen_lateral,
        )
        avisar("Pasada 1: renderizando hoja multi-vista de referencia (3/4, frontal, lateral) en Blender")
        opc_p1 = dict(opciones or {})
        opc_p1.update({
            "titulo": titulo + " (Pasada 1 Referencia)",
            "ambiente": "estudio",
            "acabado": "metal_escultura",
            "solo_referencia_pasada1": True,
        })
        if alt is not None:
            opc_p1["altura_m"] = alt
        if imagen is not None and imagen.is_file():
            opc_p1["foto_referencia_p1"] = str(imagen)
        elif meta_n.get("concepto_ia"):
            opc_p1["foto_referencia_p1"] = str(meta_n["concepto_ia"])
        r_p1 = _correr_malla_blender(
            malla_p1, titulo, carpeta, ejecutable_blender,
            opciones=opc_p1, nombre_blend="pasada1-referencia.blend", exigir_blend=False,
        )
        imagenes_vision: list[Path] = []
        if imagen is not None and imagen.is_file():
            imagenes_vision.append(imagen)
        elif meta_n.get("concepto_ia") and Path(str(meta_n["concepto_ia"])).is_file():
            imagenes_vision.append(Path(str(meta_n["concepto_ia"])))
        hoja_nom = str(r_p1.get("hoja_referencia") or "")
        if hoja_nom and (carpeta / hoja_nom).is_file():
            imagenes_vision.append(carpeta / hoja_nom)
        elif (carpeta / "pasada1-vista.png").is_file():
            imagenes_vision.append(carpeta / "pasada1-vista.png")
        return {
            "ok": True,
            "glb": malla_p1.name,
            "vista": "pasada1-vista.png" if (carpeta / "pasada1-vista.png").is_file() else "",
            "vistas": list(r_p1.get("vistas") or []),
            "hoja_referencia": hoja_nom,
            "concepto_ia": Path(str(meta_n["concepto_ia"])).name if meta_n.get("concepto_ia") and Path(str(meta_n["concepto_ia"])).is_file() else "",
            "entrada_limpia": "entrada-limpia.png" if (carpeta / "entrada-limpia.png").is_file() else "",
            "plano_3d": meta_n.get("plano_3d") or {},
            "meta_neural": meta_n,
            "imagenes_vision": imagenes_vision,
        }
    finally:
        # Si liberamos llama-server y la Pasada 2 usa backend local, recargarlo antes de pedir el script real
        if guardado_local and isinstance(backend, dict) and backend.get("tipo") == "local":
            llm_3d_bridge.restaurar_local_tras_pasada1(backend, guardado_local, avisar)


def _correr_neural_3d(carpeta: Path, ejecutable_blender: Path, titulo: str,
                      imagen: Path | None, texto: str, opciones: dict[str, Any],
                      avisar: Callable[[str], None], server: Any = None,
                      backend: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    alt = _extraer_altura_metros(texto or "")
    obj_p = int((opciones or {}).get("objetivo_poligonos") or extraer_objetivo_poligonos(texto or "") or 0)
    bk = backend or {"server": server, "tipo": "local"}
    malla_cruda, meta_neural, _ = _correr_neural_crudo(
        carpeta, imagen, texto, titulo, avisar, backend=bk, nombre_malla="malla-neural.glb", altura_m=alt,
        objetivo_poligonos=obj_p,
    )
    avisar("importando escultura (%s vértices) en Blender 5.3, aplicando PBR, 4 vistas, GLB y STL" % (
        f"{int(meta_neural.get('vertices') or 0):,}".replace(",", " ")
    ))
    opc_b = dict(opciones or {})
    opc_b.setdefault("titulo", titulo)
    opc_b.setdefault("ambiente", "cinematografico")
    if "acabado" not in opc_b:
        tn = _norm(texto or "")
        opc_b["acabado"] = "arcilla" if re.search(r"\b(arcilla|clay|gris|sin color|impresion)\b", tn) else "metal_escultura"
    if alt is not None:
        opc_b["altura_m"] = alt
    r_b = _correr_malla_blender(malla_cruda, titulo, carpeta, ejecutable_blender, opciones=opc_b)
    return r_b, meta_neural


def _formatear_plano_pasada1(plano_3d: dict[str, Any], datos_ref: dict[str, Any] | None = None,
                             unidad: str = "m") -> str:
    """Traduce el plano de ingeniería 3D de la Pasada 1 a instrucciones geométricas precisas para la Pasada 2."""
    if not isinstance(plano_3d, dict) or not plano_3d.get("dimensiones_m"):
        return ""
    dim_m = plano_3d["dimensiones_m"]
    dim_mm = plano_3d.get("dimensiones_mm") or [round(v * 1000, 1) for v in dim_m]
    es_mm = unidad == "mm"
    escala = 1000.0 if es_mm else 1.0
    u_lbl = "mm" if es_mm else "m"
    lineas = [
        "\n\n=== PLANO DE INGENIERÍA 3D EXTRAÍDO DE LA PASADA 1 (REFERENCIA VOLUMÉTRICA REAL) ===",
        f"Dimensiones objetivo exactas (X ancho × Y fondo × Z alto): "
        f"{dim_mm[0]:.1f} × {dim_mm[1]:.1f} × {dim_mm[2]:.1f} mm ({dim_m[0]:.3f} × {dim_m[1]:.3f} × {dim_m[2]:.3f} m).",
        f"Simetría izquierda-derecha 3D medida: {float(plano_3d.get('simetria_x_3d') or 0) * 100:.0f} %.",
        f"Cortes horizontales reales de Z=0 hasta Z={dim_m[2] * escala:.3f} {u_lbl} (usa estas coordenadas para que las piezas encajen sin deformarse):",
    ]
    for c in (plano_3d.get("cortes_z") or [])[:12]:
        z0, z1 = c["z_m"][0] * escala, c["z_m"][1] * escala
        ax, fy = c["ancho_x_m"] * escala, c["fondo_y_m"] * escala
        sub_txt = ""
        subz = c.get("subzonas") or []
        if len(subz) >= 2:
            trozos = [
                f"cx={s.get('x_centro', 0)*escala:.3f}, X[{s['x'][0]*escala:.3f},{s['x'][1]*escala:.3f}] col={s['color']}"
                for s in subz[:4]
            ]
            sub_txt = " · %d partes separadas: %s" % (len(subz), "; ".join(trozos))
        lineas.append(
            f"  - Franja {c['franja']:02d} (Z={z0:.3f}..{z1:.3f} {u_lbl}): cx={c.get('x_centro_m', 0)*escala:.3f}, cy={c.get('y_centro_m', 0)*escala:.3f}, anchoX={ax:.3f}, fondoY={fy:.3f}, color={c['color']}{sub_txt}"
        )
    pal = plano_3d.get("paleta_3d") or []
    if pal:
        lineas.append("Paleta 3D real por altura: " + ", ".join(
            f"{p['hex']} ({p['porcentaje']:.0f}% @ Z≈{p['altura_media_pct']:.0f}%)" for p in pal[:6]
        ))
    lineas.append(
        "MISIÓN DE PASADA 2: NO entregues un bulto superficial ni 5 cajas simples. Construye el modelo 3D COMPLETO, "
        "LIMPIO, MULTIPARTE y EDITABLE siguiendo estas medidas, silueta, subcomponentes y paleta real."
    )
    return "\n".join(lineas)


def _auditar_calidad_pasada2(r_b: dict[str, Any], texto_pedido: str, tuvo_pasada1: bool) -> list[str]:
    """Audita que el resultado de Pasada 2 sea un diseño 3D real multiparte y no un boceto superficial."""
    problemas: list[str] = []
    t = _norm(texto_pedido or "")
    if _es_pedido_trivial_primitiva(texto_pedido, None):
        return problemas
    cal = r_b.get("calidad_diseno") or {}
    n_obj = int(cal.get("objetos_malla") or r_b.get("objetos") or 0)
    n_mats = int(cal.get("materiales_distintos") or 0)
    n_verts = int(r_b.get("vertices") or 0)
    min_obj = 14 if (tuvo_pasada1 or _ES_PEDIDO_NEURAL_3D.search(t) or _ES_HUMANOIDE.search(t)) else 8
    if n_obj < min_obj:
        problemas.append(f"demasiado simple/superficial ({n_obj} objetos; se requieren al menos {min_obj} piezas bien ensambladas)")
    if n_verts < 900:
        problemas.append(f"muy poca definición geométrica ({n_verts} vértices; agrega biseles, subdivisiones, detalles y subensamblajes)")
    es_mono = bool(re.search(r"\b(arcilla|clay|monocromo|un solo color|gris liso|blanco puro)\b", t))
    if n_mats < 2 and not es_mono and n_obj >= 4:
        problemas.append("solo usaste 1 material; aplica materiales PBR contrastados por pieza (metal, pintura, cromo, visor/emisivo, goma/tela)")
    sil = r_b.get("silueta") or {}
    fid = sil.get("puntaje_fidelidad")
    if isinstance(fid, (int, float)) and fid < 0.44:
        problemas.append(f"baja fidelidad contra la referencia ({fid * 100:.0f} %; ajusta proporciones ancho/alto y silueta)")
    return problemas


def _datos_mecha(texto: str, datos_ref: dict[str, Any], plano_3d: dict[str, Any] | None = None) -> dict[str, Any]:
    t = _norm(texto or "")
    altura = _extraer_altura_metros(texto) or float(((plano_3d or {}).get("dimensiones_m") or [0, 0, 0.24])[2] or 0.24)
    estilo = "lowpoly" if re.search(r"\b(low[\s-]?poly|poligonal)\b", t) else "geometrico"
    arma = "espada" if "espada" in t else ("ninguna" if re.search(r"\bsin arma\b", t) else "canon")
    # Colores por defecto (Optimus / mecha clásico) ajustados con el texto o la paleta 3D real
    c_pri, c_sec, c_cha, c_ace, c_vis = "#C82828", "#224FA8", "#78808C", "#E2B22C", "#38C8FF"
    if "bumblebee" in t:
        c_pri, c_sec, c_ace = "#E6B81E", "#1F2229", "#F5D042"
    elif "megatron" in t or "barricade" in t:
        c_pri, c_sec, c_ace, c_vis = "#5E646E", "#1E2128", "#8A929E", "#E63232"
    elif "grimlock" in t:
        c_pri, c_sec, c_ace, c_vis = "#888E96", "#2E333B", "#D9A426", "#38C8FF"
    elif "optimus" not in t:
        pal = (plano_3d or {}).get("paleta_3d") or ((datos_ref or {}).get("medidas") or {}).get("colores_dominantes") or []
        hexes = [p["hex"] for p in pal if isinstance(p, dict) and p.get("hex")]
        if len(hexes) >= 1:
            c_pri = hexes[0]
        if len(hexes) >= 2:
            c_sec = hexes[1]
        if len(hexes) >= 3:
            c_cha = hexes[2]
    tit = "Optimus Prime 3D Geometrico" if "optimus" in t else (re.sub(r"[^\w .,:()-]", "", str(texto or "Mecha 3D").strip(), flags=re.UNICODE)[:54] or "Mecha 3D")
    return {
        "titulo": tit,
        "altura": max(0.08, min(3.0, altura)),
        "color_primario": c_pri,
        "color_secundario": c_sec,
        "color_chasis": c_cha,
        "color_acento": c_ace,
        "color_visor": c_vis,
        "estilo": estilo,
        "arma": arma,
    }


def _script_mecha(d: dict[str, Any]) -> str:
    return (
        "import math\n\n"
        f"TITULO = {d['titulo']!r}\n"
        "AMBIENTE = 'cinematografico'\n\n\n"
        "def construir(kit):\n"
        "    kit.mecha(\n"
        "        'mecha',\n"
        f"        altura={d['altura']:.4f},\n"
        f"        color_primario={d['color_primario']!r},\n"
        f"        color_secundario={d['color_secundario']!r},\n"
        f"        color_chasis={d['color_chasis']!r},\n"
        f"        color_acento={d['color_acento']!r},\n"
        f"        color_visor={d['color_visor']!r},\n"
        f"        estilo={d['estilo']!r},\n"
        f"        arma={d['arma']!r},\n"
        "        base=False,\n"
        "    )\n"
    )


def _correr_script(codigo: str, titulo: str, carpeta: Path, ejecutable: Path,
                   opciones: dict[str, Any] | None = None) -> dict[str, Any]:
    codigo, _ = matick_3d_kit.normalizar_script_bpy(codigo)
    matick_3d_kit.validar_script_bpy(codigo)
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta_script = carpeta / "script_modelo.py"
    ruta_opts = carpeta / "opciones.json"
    salida = carpeta / (_slug(titulo) + ".blend")
    ruta_script.write_text(codigo.rstrip() + "\n", encoding="utf-8")
    ruta_opts.write_text(json.dumps(opciones or {"titulo": titulo}, ensure_ascii=False), encoding="utf-8")
    orden = [
        str(ejecutable), "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
        "--python", str(WORKER), "--", "--script", str(ruta_script), str(salida), str(ruta_opts),
    ]
    obj_p = int((opciones or {}).get("objetivo_poligonos") or 0)
    t_seg = 900 if obj_p >= 400_000 else 480
    return _ejecutar_worker(orden, carpeta, salida, timeout_seg=t_seg)


def _persistir_herramientas_nuevas(r: dict[str, Any]) -> list[str]:
    guardadas = []
    for h in r.get("herramientas_nuevas") or []:
        if not isinstance(h, dict):
            continue
        try:
            entrada = matick_3d_kit.guardar_herramienta(h.get("nombre", ""), h.get("descripcion", ""), h.get("codigo", ""))
            guardadas.append(entrada["nombre"])
        except (ValueError, OSError):
            continue
    return guardadas


def _guardar_meta(info: dict[str, Any], carpeta: Path) -> None:
    try:
        (carpeta / "meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _info(titulo: str, modo: str, r: dict[str, Any], carpeta: Path, inicio: float,
          version: int, ejecutable: Path, descartadas: int = 0,
          herramientas_creadas: list[str] | None = None) -> dict[str, Any]:
    stem = Path(r["blend"]).stem
    vistas = [v for v in (r.get("vistas") or []) if (carpeta / v).is_file()]
    if not vistas and (carpeta / "vista-previa.png").is_file():
        vistas = ["vista-previa.png"]
    info = {
        "titulo": str(r.get("titulo") or titulo or "Modelo Matick")[:80],
        "modo": modo,
        "motor": r.get("motor") or ("json" if (carpeta / "escena.json").is_file() else "script"),
        "carpeta": carpeta.name,
        "ruta": str(carpeta),
        "blend": r["blend"],
        "vista": vistas[0] if vistas else ("vista-previa.png" if (carpeta / "vista-previa.png").is_file() else None),
        "vistas": vistas,
        "glb": stem + ".glb" if (carpeta / (stem + ".glb")).is_file() else None,
        "glb_alta": (
            str(r.get("glb_alta"))
            if r.get("glb_alta") and (carpeta / str(r.get("glb_alta"))).is_file()
            else (stem + "-alta.glb" if (carpeta / (stem + "-alta.glb")).is_file() else None)
        ),
        "stl": stem + ".stl" if (carpeta / (stem + ".stl")).is_file() else None,
        "verificacion": r.get("verificacion") or {},
        "silueta": r.get("silueta") or {},
        "verificado": bool(r.get("verificacion")) and all(
            isinstance(v, dict) and v.get("ok") for v in (r.get("verificacion") or {}).values()),
        "script": "script_modelo.py" if (carpeta / "script_modelo.py").is_file() else None,
        "piezas": int(r.get("piezas") or r.get("objetos") or 0),
        "objetos": int(r.get("objetos") or 0),
        "vertices": int(r.get("vertices") or 0),
        "caras": int(r.get("caras") or 0),
        "poligonos": int(r.get("poligonos") or r.get("caras") or 0),
        "dimensiones": r.get("dimensiones") or [],
        "avisos": list(r.get("avisos") or []),
        "descartadas": descartadas,
        "herramientas_creadas": list(herramientas_creadas or []),
        "version": version,
        "segundos": round(time.time() - inicio, 1),
        "blender": str(ejecutable),
        "blender_version": r.get("blender", ""),
        "fecha": time.strftime("%Y-%m-%d %H:%M"),
    }
    _guardar_meta(info, carpeta)
    return info


# ----------------------------------------------------------------------------- generación 3D creativa con auto-reparación
def _sistema_script_actual(texto_pedido: str = "") -> str:
    return (
        _SISTEMA_SCRIPT_3D
        .replace("{APRENDIZAJE_3D}", matick_3d_kit.resumen_aprendizaje_3d(texto_pedido))
        .replace("{HERRAMIENTAS_GUARDADAS}", matick_3d_kit.resumen_herramientas_prompt())
    )


def _con_pista(contenido: Any, pista: str, antes: str = "") -> Any:
    if isinstance(contenido, list):
        partes = [dict(p) if isinstance(p, dict) else p for p in contenido]
        for p in partes:
            if isinstance(p, dict) and p.get("type") == "text":
                p["text"] = antes + str(p.get("text") or "") + pista
                return partes
        return [{"type": "text", "text": antes + pista}] + partes
    return antes + str(contenido) + pista


_ES_HUMANOIDE = re.compile(
    r"\b(persona|personaje|humanoide|soldad[oa]|guerrer[oa]|astronauta|explorador[a]?|caballer[oa]|ninja|piloto|"
    r"superheroe|heroe|heroina|villan[oa]|figura de accion|action figure|muneco|muneca|mini ?figura|figurita|"
    r"cazador[a]?|mercenari[oa]|marine|spartan|cyborg|androide|robot humanoide|mech|armadura completa|traje de combate)\b")
_POSES = ("de_pie", "guardia", "apuntando")
_ARMADURAS = ("ninguna", "ligera", "pesada")
_CASCOS = ("ninguno", "abierto", "cerrado")
_ARMAS = ("ninguna", "rifle", "pistola", "espada", "escudo")


def _color_valido(v: Any) -> str | None:
    c = _color(v)
    return c if c and re.fullmatch(r"#[0-9A-Fa-f]{6}", c) else None


def _datos_humanoide(server: Any, model: str, params: dict[str, Any], contenido: Any, texto: str,
                     datos_ref: dict[str, Any], backend: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parámetros de kit.humanoide: los pide al modelo en un JSON corto (fácil hasta para 4B) y completa con el texto
    y con los colores medidos en la foto de referencia."""
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    instruccion = (
        "Devuelve SOLO un JSON con los datos de una figura humanoide para modelarla en 3D, sin texto alrededor:\n"
        '{"titulo": "nombre corto", "pose": "de_pie|guardia|apuntando", "armadura": "ninguna|ligera|pesada", '
        '"casco": "ninguno|abierto|cerrado", "arma": "ninguna|rifle|pistola|espada|escudo", "complexion": 0.8-1.4, '
        '"color_armadura": "#RRGGBB", "color_cuerpo": "#RRGGBB", "color_detalle": "#RRGGBB", "color_visor": "#RRGGBB", '
        '"color_piel": "#RRGGBB", "color_arma": "#RRGGBB"}\n'
        "color_armadura = color principal de la armadura o ropa; color_cuerpo = traje de abajo/articulaciones; "
        "color_detalle = acentos. Si sostiene un arma de fuego larga es «rifle» y la pose suele ser «apuntando».")
    crudo: dict[str, Any] = {}
    try:
        resp_txt = llm_3d_bridge.chatear(
            bk, [{"role": "user", "content": _con_pista(contenido, "\n\n" + instruccion)}],
            system_prompt="Respondes solo JSON válido.", max_tokens=500, temperature=0.1, reasoning="off",
        )
        crudo = _json_de(resp_txt) or {}
    except Exception:  # noqa: BLE001 - sin JSON se usan el texto y la foto
        crudo = {}
    t = _norm(texto or "")

    def _color_palabra(w: str) -> str | None:  # «blanca», «moradas», «grises» → blanco, morado, gris
        for cand in (w, re.sub(r"as?$", "o", w), re.sub(r"os$", "o", w), re.sub(r"es$", "", w), re.sub(r"s$", "", w)):
            if cand in COLORES:
                return COLORES[cand]
        return None

    sin_visor = re.sub(r"visor (?:de color )?[a-z]+", " ", t)   # el color del visor no es el de la armadura
    colores_texto = [c for c in (_color_palabra(w) for w in re.findall(r"[a-z]+", sin_visor)) if c]
    medidos = [c["hex"] for c in ((datos_ref.get("medidas") or {}).get("colores_dominantes") or [])]

    def elegir(clave, opciones, defecto):
        v = str(crudo.get(clave) or "").strip().lower().replace(" ", "_")
        if v in opciones:
            return v
        for o in opciones:
            if o.replace("_", " ") in t or o in t:
                return o
        return defecto

    m_t = _ES_HUMANOIDE.search(t)
    titulo_def = "Figura"
    if m_t:
        sigue = re.match(r"\s+([a-z]+)", t[m_t.end():])
        titulo_def = (m_t.group(1) + (" " + sigue.group(1) if sigue and sigue.group(1) not in ("con", "de", "en", "y", "que", "sobre") else "")).title()
    datos = {
        "titulo": str(crudo.get("titulo") or "").strip()[:60] or titulo_def,
        "pose": elegir("pose", _POSES, "de_pie"),
        "armadura": elegir("armadura", _ARMADURAS, "ligera"),
        "casco": elegir("casco", _CASCOS, "cerrado"),
        "arma": elegir("arma", _ARMAS, "ninguna"),
    }
    if datos["arma"] in ("rifle", "pistola") and datos["pose"] == "de_pie" and "apuntando" not in str(crudo.get("pose") or ""):
        datos["pose"] = "apuntando"
    try:
        datos["complexion"] = max(0.7, min(1.5, float(crudo.get("complexion") or 1.0)))
    except (TypeError, ValueError):
        datos["complexion"] = 1.0
    defectos = {"color_armadura": "#5B7DB1", "color_cuerpo": "#2E3440", "color_detalle": "#E8A33D",
                "color_visor": "#4FC3F7", "color_piel": "#E0AC8C", "color_arma": "#3B3F46"}
    respaldo = {"color_armadura": (colores_texto[0] if colores_texto else (medidos[0] if medidos else None)),
                "color_detalle": (colores_texto[1] if len(colores_texto) > 1 else (medidos[2] if len(medidos) > 2 else None)),
                "color_cuerpo": (medidos[1] if len(medidos) > 1 else None)}
    for k, d in defectos.items():
        datos[k] = _color_valido(crudo.get(k)) or respaldo.get(k) or d
    # «visor naranja/dorado/…» en el texto manda sobre lo que haya dicho el modelo.
    m_v = re.search(r"visor (?:de color )?([a-z]+)", t)
    if m_v and m_v.group(1) in COLORES:
        datos["color_visor"] = COLORES[m_v.group(1)]
    return datos


def _script_humanoide(d: dict[str, Any]) -> str:
    """Script completo y válido para el sandbox que arma la figura con kit.humanoide."""
    args = ", ".join("%s=%r" % (k, d[k]) for k in ("complexion", "pose", "armadura", "casco", "arma", "color_cuerpo",
                                                    "color_armadura", "color_detalle", "color_visor", "color_piel", "color_arma"))
    return ("import math\n\nTITULO = %r\nAMBIENTE = \"estudio\"\n\n\ndef construir(kit):\n"
            "    fig = kit.humanoide(\"figura\", altura=0.30, %s, base=True)\n"
            "    u = fig[\"u\"]\n"
            "    x, y, z = fig[\"puntos\"][\"cintura\"]\n"
            "    for s in (-1, 1):  # cartucheras del cinturón\n"
            "        kit.caja(\"figura_bolsa_%%d\" %% (s + 1), tam=(0.35 * u, 0.25 * u, 0.3 * u), pos=(x + s * 0.55 * u, y - 0.5 * u, z - 0.35 * u),\n"
            "                 mat=%r, bisel=0.04 * u)\n" % (d["titulo"], args, d["color_detalle"]))


_ES_ARQUITECTURA = re.compile(
    r"\b(casa|casita|casona|residencia|mansion|villa|chalet|cabana|bungalow|hacienda|penthouse|duplex|edificio residencial|arquitectura residencial)\b"
)
_EXCLUIR_ARQUITECTURA = re.compile(r"\b(casa (?:de|para) (?:perro|gato|pajaro|muneca)|casita de perro)\b")


def _es_pedido_arquitectura(texto: str) -> bool:
    t = _norm(texto or "")
    if not _ES_ARQUITECTURA.search(t) or _EXCLUIR_ARQUITECTURA.search(t):
        return False
    return not _es_pedido_cuadrupedo(t)


def _datos_arquitectura(server: Any, model: str, params: dict[str, Any], contenido: Any, texto: str,
                        datos_ref: dict[str, Any], backend: dict[str, Any] | None = None) -> dict[str, Any]:
    """Extrae parámetros arquitectónicos limpios para kit.casa(...) combinando pedido, análisis visual y JSON corto."""
    t = _norm(texto or "")
    an = (datos_ref or {}).get("analisis") or {}
    cat_an = str(an.get("categoria") or "").lower()
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    crudo: dict[str, Any] = {}
    if llm_3d_bridge.es_modelo_fuerte(bk):
        instruccion = (
            "Devuelve SOLO un JSON corto para modelar esta casa/residencia en 3D, sin texto alrededor:\n"
            '{"titulo": "nombre descriptivo en español", "estilo": "moderna|minimalista|clasica|campestre|cabana|mexicana", '
            '"pisos": 2, "alberca": true, "cochera": true, "balcon": true, "jardin": true, "chimenea": true, '
            '"ambiente": "atardecer|exterior|noche|estudio"}'
        )
        try:
            resp_txt = llm_3d_bridge.chatear(
                bk, [{"role": "user", "content": _con_pista(contenido, "\n\n" + instruccion)}],
                system_prompt="Respondes solo JSON válido.", max_tokens=360, temperature=0.1, reasoning="off",
            )
            crudo = _json_de(resp_txt) or {}
        except Exception:  # noqa: BLE001
            crudo = {}

    if re.search(r"\b(cabana|alpina|bosque|troncos|chalet)\b", t) or cat_an == "cabana_madera":
        estilo = "cabana"
    elif re.search(r"\b(mexican[oa]|hacienda|colonial|terracota)\b", t):
        estilo = "mexicana"
    elif re.search(r"\b(clasic[oa]|tradicional|teja|tejado|dos aguas|campestre|inglesa)\b", t) or cat_an == "arquitectura_tejado" or an.get("techo_triangular"):
        estilo = "clasica"
    elif re.search(r"\bminimalista\b", t):
        estilo = "minimalista"
    elif cat_an == "arquitectura_moderna":
        estilo = "moderna"
    else:
        est_c = str(crudo.get("estilo") or "moderna").strip().lower()
        estilo = est_c if est_c in ("moderna", "minimalista", "clasica", "campestre", "cabana", "mexicana") else "moderna"

    if re.search(r"\b(3|tres)\s*(?:pisos|niveles|plantas)\b", t):
        pisos = 3
    elif re.search(r"\b(1|un|una)\s*(?:piso|nivel|planta)\b", t) or (estilo == "cabana" and not re.search(r"\b(2|dos)\s*(?:pisos|niveles)\b", t)):
        pisos = 1 if re.search(r"\b(1|un|una)\s*(?:piso|nivel|planta)\b", t) else 2
    else:
        prop_an = float(an.get("proporcion_alto_ancho") or 0.0)
        if prop_an > 0:
            pisos = 1 if prop_an < 0.52 else (3 if prop_an > 0.92 else 2)
        else:
            try:
                pisos = max(1, min(3, int(crudo.get("pisos") or 2)))
            except (TypeError, ValueError):
                pisos = 2

    sin_alberca = bool(re.search(r"\bsin (?:alberca|piscina)\b", t))
    pide_alberca = bool(re.search(r"\b(alberca|piscina|lujo|mansion|villa|complej[oa]|bonit[oa]|moderna)\b", t)) or bool(an.get("tiene_azul_agua"))
    alberca = False if sin_alberca else (True if pide_alberca else bool(crudo.get("alberca", estilo in ("moderna", "minimalista", "mexicana"))))
    cochera = not bool(re.search(r"\bsin (?:cochera|garage|garaje)\b", t))
    balcon = not bool(re.search(r"\bsin (?:balcon|terraza)\b", t))
    jardin = not bool(re.search(r"\bsin (?:jardin|arboles|pasto)\b", t))
    chimenea = not bool(re.search(r"\bsin chimenea\b", t))

    zonas = an.get("colores_zonas") or {}
    color_muro = "#6E472B" if estilo == "cabana" else ("#DFB795" if estilo == "mexicana" else "#F2EFE9")
    if re.search(r"\b(gris|concreto)\b", t):
        color_muro = "#C9CDD2"
    elif re.search(r"\b(negra|oscura)\b", t):
        color_muro = "#25282E"
    elif re.search(r"\b(beige|arena|crema)\b", t):
        color_muro = "#E8DEC8"
    elif isinstance(zonas.get("medio"), str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", zonas["medio"]):
        color_muro = zonas["medio"]

    ambiente = "noche" if re.search(r"\b(noche|nocturn[oa])\b", t) else (
        "atardecer" if re.search(r"\b(atardecer|ocaso)\b", t) else "arquitectura"
    )
    titulo_sug = str(crudo.get("titulo") or "").strip()[:60]
    if not titulo_sug:
        mapa_tit = {
            "moderna": "Residencia Moderna con Alberca",
            "minimalista": "Residencia Minimalista",
            "clasica": "Casa Clasica Campestre",
            "campestre": "Casa Campestre",
            "cabana": "Cabana Alpina de Madera",
            "mexicana": "Hacienda Contemporanea Mexicana",
        }
        titulo_sug = mapa_tit.get(estilo, "Residencia Arquitectonica 3D")

    return {
        "titulo": titulo_sug,
        "estilo": estilo,
        "pisos": pisos,
        "ancho": 13.5 if "mansion" in t else 12.0,
        "fondo": 9.8 if "mansion" in t else 9.2,
        "alberca": alberca,
        "cochera": cochera,
        "balcon": balcon,
        "jardin": jardin,
        "chimenea": chimenea,
        "color_muro": color_muro,
        "ambiente": ambiente,
    }


def _script_arquitectura(d: dict[str, Any]) -> str:
    return (
        "import math\n\n"
        f"TITULO = {d['titulo']!r}\n"
        f"AMBIENTE = {d['ambiente']!r}\n\n\n"
        "def construir(kit):\n"
        "    # casa_completa: fachada y acabados + cimentación, estructura, escalera e instalaciones (vistas normal/render/BIM)\n"
        "    kit.casa_completa(\n"
        "        \"residencia\",\n"
        f"        estilo={d['estilo']!r},\n"
        f"        pisos={d['pisos']!r},\n"
        f"        ancho={d['ancho']!r},\n"
        f"        fondo={d['fondo']!r},\n"
        f"        alberca={d['alberca']!r},\n"
        f"        cochera={d['cochera']!r},\n"
        f"        balcon={d['balcon']!r},\n"
        f"        jardin={d['jardin']!r},\n"
        f"        chimenea={d['chimenea']!r},\n"
        f"        color_muro={d['color_muro']!r},\n"
        "    )\n"
    )


_ES_CUADRUPEDO = re.compile(
    r"\b(pantera|panera|jaguar|leopardo|guepardo|chita|tigre|tigresa|leon|leona|puma|gato|gatito|gata|felino|"
    r"lobo|loba|perro|perrito|perra|cachorro|zorro|coyote|oso|osa|caballo|yegua|potro|unicornio|venado|ciervo|reno|toro|bisonte)\b"
)
_CONTEXTO_SUPERHEROE = re.compile(r"\b(marvel|wakanda|tchalla|superheroe|armadura|casco|traje|humanoide|escudo|rifle|espada)\b")
_MAPA_ESPECIE = {
    "panera": "pantera", "tigresa": "tigre", "leona": "leon", "gatito": "gato", "gata": "gato", "felino": "pantera",
    "loba": "lobo", "perrito": "perro", "perra": "perro", "cachorro": "perro", "osa": "oso", "yegua": "caballo",
    "potro": "caballo", "ciervo": "venado",
}
_DEFAULTS_ESPECIE: dict[str, tuple[str, str, str, float]] = {
    "pantera": ("#0B0D12", "#F5A623", "ninguno", 1.28),
    "jaguar": ("#C88A32", "#E6A12E", "rosetas", 1.26),
    "leopardo": ("#D29B42", "#D9A830", "rosetas", 1.20),
    "guepardo": ("#D8A648", "#C87D28", "rosetas", 1.18),
    "chita": ("#D8A648", "#C87D28", "rosetas", 1.18),
    "tigre": ("#D96B22", "#F0B429", "rayas", 1.42),
    "leon": ("#C49245", "#D98E2B", "melena", 1.40),
    "puma": ("#B5895A", "#D49B38", "ninguno", 1.22),
    "gato": ("#2B2E36", "#7ED957", "ninguno", 0.46),
    "lobo": ("#5B626E", "#E8B931", "ninguno", 1.15),
    "perro": ("#8C6239", "#4A321F", "ninguno", 0.85),
    "zorro": ("#D45D24", "#D99B26", "ninguno", 0.68),
    "coyote": ("#8E795E", "#D9A436", "ninguno", 0.92),
    "oso": ("#4A3322", "#2E1F14", "ninguno", 1.55),
    "caballo": ("#5C3A24", "#261810", "ninguno", 1.75),
    "unicornio": ("#EAECEF", "#7A5BD6", "ninguno", 1.70),
    "venado": ("#9E6B43", "#241812", "ninguno", 1.35),
    "reno": ("#7D5A3C", "#241812", "ninguno", 1.42),
    "toro": ("#231F20", "#2E1C14", "ninguno", 1.68),
    "bisonte": ("#3B281B", "#241812", "ninguno", 1.80),
}


def _es_pedido_cuadrupedo(texto: str) -> bool:
    t = _norm(texto or "")
    return bool(_ES_CUADRUPEDO.search(t)) and not bool(_CONTEXTO_SUPERHEROE.search(t))


def _datos_cuadrupedo(server: Any, model: str, params: dict[str, Any], contenido: Any, texto: str,
                      datos_ref: dict[str, Any], backend: dict[str, Any] | None = None) -> dict[str, Any]:
    """Obtiene parámetros limpios para kit.cuadrupedo combinando reglas del pedido + JSON corto del modelo."""
    t = _norm(texto or "")
    m_esp = _ES_CUADRUPEDO.search(t)
    bruto_esp = m_esp.group(1) if m_esp else "pantera"
    esp = _MAPA_ESPECIE.get(bruto_esp, bruto_esp)
    col_def, ojos_def, pat_def, largo_def = _DEFAULTS_ESPECIE.get(esp, ("#0B0D12", "#F5A623", "ninguno", 1.25))

    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    instruccion = (
        "Devuelve SOLO un JSON corto para modelar este animal cuadrúpedo en 3D, sin texto alrededor:\n"
        '{"titulo": "nombre descriptivo en español", "pose": "acechando|caminando|rugiendo|alerta|sentado", '
        '"boca": "auto|cerrada|entreabierta|rugiendo", "escenario": "roca|base|ninguno", '
        '"ambiente": "cinematografico|selva|estudio|atardecer|noche"}'
    )
    crudo: dict[str, Any] = {}
    if llm_3d_bridge.es_modelo_fuerte(bk):
        try:
            resp_txt = llm_3d_bridge.chatear(
                bk, [{"role": "user", "content": _con_pista(contenido, "\n\n" + instruccion)}],
                system_prompt="Respondes solo JSON válido.", max_tokens=360, temperature=0.1, reasoning="off",
            )
            crudo = _json_de(resp_txt) or {}
        except Exception:  # noqa: BLE001
            crudo = {}

    es_cine = bool(re.search(r"\b(pelicula|video|documental|cine|cinematograf\w*|salvaje|selva|jungla|acech\w*|caz\w*|dramatic\w*)\b", t))
    if re.search(r"\b(rugi\w*|feroz|ataq\w*|colmillos|gruñ\w*|grun\w*|boca abierta)\b", t):
        pose = "rugiendo"
        boca = "rugiendo"
    elif re.search(r"\bsentad[oa]\b", t):
        pose = "sentado"
        boca = "cerrada"
    elif re.search(r"\b(caminando|paso)\b", t):
        pose = "caminando"
        boca = "cerrada"
    elif re.search(r"\b(quiet[oa]|estatic[oa]|parada|de pie|relajad[oa])\b", t) and not es_cine:
        pose = "alerta"
        boca = "cerrada"
    elif es_cine or esp in ("pantera", "jaguar", "tigre", "leopardo", "puma", "lobo"):
        pose = str(crudo.get("pose") or "").strip().lower()
        if pose not in ("acechando", "caminando", "rugiendo", "alerta", "sentado"):
            pose = "acechando"
        boca = "rugiendo" if pose == "rugiendo" else "entreabierta"
    else:
        pose = str(crudo.get("pose") or "alerta").strip().lower()
        if pose not in ("acechando", "caminando", "rugiendo", "alerta", "sentado"):
            pose = "alerta"
        boca = "cerrada"

    color_pelaje = col_def
    if re.search(r"\b(negr[oa]|melanic[oa]|oscur[oa])\b", t):
        color_pelaje = "#0B0D12"
        if esp in ("jaguar", "leopardo"):
            pat_def = "ninguno"
    elif re.search(r"\b(blanc[oa]|albin[oa]|polar)\b", t):
        color_pelaje = "#E8ECF2"
    elif datos_ref.get("medidas", {}).get("colores_dominantes"):
        color_pelaje = datos_ref["medidas"]["colores_dominantes"][0]["hex"]

    color_ojos = ojos_def
    m_ojos = re.search(r"ojos (?:de color )?(verdes?|azules?|amarillos?|dorados?|ambar|rojos?)", t)
    if m_ojos:
        w_o = m_ojos.group(1)
        if w_o.startswith("verd"):
            color_ojos = "#6AD94E"
        elif w_o.startswith("azul"):
            color_ojos = "#4BA8FF"
        elif w_o.startswith("roj"):
            color_ojos = "#E03A2E"
        else:
            color_ojos = "#F5A623"

    escenario = "ninguno" if re.search(r"\bsin (?:base|roca|suelo)\b", t) else ("roca" if (es_cine or esp in ("pantera", "jaguar", "lobo", "tigre", "leon", "puma")) else "base")
    ambiente = "selva" if re.search(r"\b(selva|jungla|bosque)\b", t) else (
        "atardecer" if "atardecer" in t else (
            "noche" if "noche" in t else (
                "cinematografico" if (es_cine or color_pelaje == "#0B0D12") else "estudio"
            )
        )
    )
    titulo_sug = str(crudo.get("titulo") or "").strip()[:60]
    if not titulo_sug or "marvel" in _norm(titulo_sug) or "superheroe" in _norm(titulo_sug):
        adj = "Negra Salvaje" if (esp == "pantera" and color_pelaje == "#0B0D12") else ("Salvaje" if es_cine else "3D")
        titulo_sug = f"{esp.capitalize()} {adj}"

    return {
        "titulo": titulo_sug,
        "especie": esp,
        "largo": largo_def,
        "pose": pose,
        "boca": boca,
        "complexion": 1.04 if es_cine else 1.0,
        "color_pelaje": color_pelaje,
        "color_ojos": color_ojos,
        "patron": pat_def,
        "escenario": escenario,
        "ambiente": ambiente,
    }


def _script_cuadrupedo(d: dict[str, Any]) -> str:
    """Script limpio y reproducible para el sandbox usando kit.cuadrupedo (+ cuerno si pidió unicornio)."""
    extra = ""
    if d["especie"] == "unicornio":
        extra = (
            "\n    cx, cy, cz = ani[\"puntos\"][\"cabeza\"]\n"
            "    kit.tubo_curvo(\"unicornio_cuerno\", [(cx, cy - 0.06, cz + 0.09), (cx, cy - 0.28, cz + 0.34)], "
            "radio=0.024, radio_fin=0.003, mat=kit.mat(\"oro_cuerno\", \"#F5D061\", \"oro\"))\n"
        )
    return (
        "import math\n\n"
        "TITULO = %r\n"
        "AMBIENTE = %r\n\n\n"
        "def construir(kit):\n"
        "    ani = kit.cuadrupedo(\n"
        "        %r,\n"
        "        especie=%r,\n"
        "        largo=%.2f,\n"
        "        pose=%r,\n"
        "        boca=%r,\n"
        "        complexion=%.2f,\n"
        "        color_pelaje=%r,\n"
        "        color_ojos=%r,\n"
        "        patron=%r,\n"
        "        escenario=%r,\n"
        "    )%s"
        % (
            d["titulo"], d["ambiente"], d["especie"], d["especie"], float(d["largo"]),
            d["pose"], d["boca"], float(d["complexion"]), d["color_pelaje"],
            d["color_ojos"], d["patron"], d["escenario"], extra or "\n",
        )
    )


def _clasificar_vistas_referencia(rutas: list[Path]) -> dict[str, Path | None]:
    """Asigna frontal / trasera / lateral entre múltiples fotos subidas usando análisis visual y simetría."""
    if not rutas:
        return {"frontal": None, "trasera": None, "lateral": None}
    if len(rutas) == 1:
        return {"frontal": rutas[0], "trasera": None, "lateral": None}

    info_v: list[tuple[Path, str, float]] = []
    for p in rutas[:4]:
        an = analizar_referencia_visual(p)
        vista = str(an.get("vista") or "tres_cuartos").lower()
        sim = float(an.get("simetria_lr") or 0.5)
        info_v.append((p, vista, sim))

    frontal = next((p for p, v, _ in info_v if v in ("frontal", "tres_cuartos")), info_v[0][0])
    restantes = [(p, v, s) for p, v, s in info_v if p != frontal]
    lateral = next((p for p, v, _ in restantes if v == "lateral"), None)
    if lateral is None and len(restantes) >= 2:
        # La foto menos simétrica horizontalmente suele ser el perfil lateral
        rest_ord = sorted(restantes, key=lambda it: it[2])
        lateral = rest_ord[0][0]
    trasera = next((p for p, v, _ in restantes if p != lateral and v == "trasera"), None)
    if trasera is None:
        trasera = next((p for p, _, _ in restantes if p != lateral), None)
    return {"frontal": frontal, "trasera": trasera, "lateral": lateral}


def _visualizar_partes_faltantes_360(
    server: Any,
    bk: dict[str, Any],
    texto_pedido: str,
    carpeta: Path | None,
    rutas_ref: list[Path],
    vistas_ref: dict[str, Path | None],
    pasada1_info: dict[str, Any] | None,
    datos_ref: dict[str, Any],
    avisar: Callable[[str], None],
) -> tuple[str, list[Path]]:
    """Usa la IA activa (y Gemini Imagen si hay cuota al usar Gemini) para deducir o generar las vistas
    y detalles ocultos 360° (espalda, perfil, conexiones de correas, cabello, cola, proporciones reales)."""
    imgs_extra_gen: list[Path] = []
    tiene_trasera = vistas_ref.get("trasera") is not None
    tiene_lateral = vistas_ref.get("lateral") is not None

    # A) Si solo hay 1 foto (o texto) y el usuario usa Gemini con cuota de imagen activa, sintetizar vista trasera de apoyo
    if not tiene_trasera and carpeta is not None and str(bk.get("tipo") or "") == "gemini" and server is not None:
        try:
            gm = getattr(server, "gemini_media", None)
            if gm is not None and gm.estado().get("configurada"):
                avisar("IA 360°: generando referencia visual trasera para completar ángulos ocultos")
                args_img: dict[str, Any] = {
                    "prompt": (
                        f"Clean 3D character turnaround BACK VIEW and SIDE PROFILE on dark neutral background matching: "
                        f"{str(texto_pedido or '')[:320]}. Keep exact outfit, hair, hood, backpack straps, tail, colors and proportions."
                    ),
                    "proporcion": "1:1",
                    "calidad": "1K",
                }
                if vistas_ref.get("frontal") is not None and vistas_ref["frontal"].is_file():
                    args_img["imagen_base"] = str(vistas_ref["frontal"])
                r_img = gm._imagen(args_img)
                ims = r_img.get("imagenes") or []
                if ims and ims[0].get("ruta") and Path(ims[0]["ruta"]).is_file():
                    import shutil
                    dest = carpeta / "ia-vistas-faltantes.png"
                    shutil.copy2(Path(ims[0]["ruta"]), dest)
                    imgs_extra_gen.append(dest)
        except Exception:  # noqa: BLE001 - sin cuota o fallo de red, continuamos directo con Expediente IA 360°
            pass

    # B) Expediente Estructural 360° con la IA activa (local con/sin visión o cualquier API)
    imgs_analisis: list[Path] = []
    for cand in [*rutas_ref, *imgs_extra_gen]:
        if isinstance(cand, Path) and cand.is_file() and cand not in imgs_analisis:
            imgs_analisis.append(cand)
    if pasada1_info and carpeta is not None:
        hoja_p1 = pasada1_info.get("hoja_referencia")
        if hoja_p1 and (carpeta / str(hoja_p1)).is_file():
            imgs_analisis.append(carpeta / str(hoja_p1))

    vista_str = (
        f"Vistas disponibles: frontal={vistas_ref['frontal'].name if vistas_ref.get('frontal') else 'ninguna'}, "
        f"trasera={vistas_ref['trasera'].name if tiene_trasera else 'deducir por coherencia 360°'}, "
        f"lateral={vistas_ref['lateral'].name if tiene_lateral else 'deducir por coherencia 360°'}."
    )
    paleta_txt = ""
    if (pasada1_info or {}).get("plano_3d"):
        paleta_txt = _formatear_plano_pasada1(pasada1_info["plano_3d"], datos_ref=datos_ref, unidad="m")[:1800]

    prompt_360 = (
        f"Pedido del usuario: {str(texto_pedido or 'Modelo 3D')[:600]}\n{vista_str}\n"
        "Genera un EXPEDIENTE DE DISEÑO 3D 360° técnico y breve (máximo 18 líneas) para modelar TODAS las piezas "
        "fielmente en Blender 5.3.0 (Z arriba, -Y frente, +Y espalda, X derecha):\n"
        "1) FRENTE (-Y): rostro/visor, capucha/casco, pecho, tirantes/cierres, brazos/guantes, cintura, piernas y calzado con colores #RRGGBB y materiales (peluche/cuero/cabello/metal).\n"
        "2) PERFIL LATERAL (±X): volumen de capucha, orejas/cabello, musleras/fundas laterales, curvatura de espalda y cola/capas.\n"
        "3) ESPALDA (+Y, leída de la foto trasera si existe o deducida lógicamente de los tirantes/cinturón frontales): mochila o espalda, salida de coleta/cabello, manchas dorsales, inserción y curva en S de la cola, continuación trasera de correas.\n"
        "4) PROPORCIÓN EXACTA (cabezas de alto, relación ancho/alto y postura).\n"
        + (f"\nReferencia de medidas:\n{paleta_txt}" if paleta_txt else "")
    )
    avisar("IA 360°: analizando y deduciendo partes ocultas (frente, perfil y espalda)")
    expediente = ""
    try:
        expediente = llm_3d_bridge.chatear(
            bk,
            [{"role": "user", "content": prompt_360}],
            system_prompt=(
                "Eres Director de Arte y Modelado 3D Técnico. Visualizas con precisión las caras no visibles "
                "(espalda y perfil) con coherencia física total con el frente y las medidas."
            ),
            max_tokens=900,
            temperature=0.15,
            reasoning="off",
            imagenes_extra=imgs_analisis[:4],
        ).strip()
    except Exception:  # noqa: BLE001
        expediente = ""

    if expediente and carpeta is not None:
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            (carpeta / "diseno-360.txt").write_text(expediente + "\n", encoding="utf-8")
        except OSError:
            pass
    return expediente, imgs_extra_gen


def _generar_y_correr_script_3d(server: Any, model: str, params: dict[str, Any], contenido: Any,
                                texto_pedido: str, carpeta_base: Path | None, version: int,
                                ejecutable: Path, inicio: float, avisar: Callable[[str], None],
                                es_edicion: bool = False, referencia: Path | None = None,
                                backend: dict[str, Any] | None = None,
                                referencias_extra: list[Path] | None = None) -> dict[str, Any]:
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    es_fuerte = llm_3d_bridge.es_modelo_fuerte(bk)
    rutas_ref: list[Path] = []
    for r_cand in ([referencia] + list(referencias_extra or [])):
        if isinstance(r_cand, Path) and r_cand.is_file() and r_cand not in rutas_ref:
            rutas_ref.append(r_cand)
    vistas_ref = _clasificar_vistas_referencia(rutas_ref)
    ref_frontal = vistas_ref.get("frontal") or referencia
    ref_trasera = vistas_ref.get("trasera")
    ref_lateral = vistas_ref.get("lateral")

    datos_ref: dict[str, Any] = {}
    if ref_frontal is not None:
        avisar("estudiando %d imagen(es) de referencia (%s)" % (len(rutas_ref), ", ".join(p.name for p in rutas_ref[:3])))
        pista_r, datos_ref = pista_referencia(
            server, model, params, ref_frontal, avisar, backend=bk, imagenes_extra=rutas_ref,
        )
        datos_ref["vistas_recibidas"] = {
            k: v.name for k, v in vistas_ref.items() if v is not None
        }
        contenido = _con_pista(contenido, pista_r)

    objetivo_pol = extraer_objetivo_poligonos(texto_pedido)
    if objetivo_pol > 0:
        contenido = _con_pista(
            contenido,
            f"\n\n=== PRESUPUESTO DE ALTA DENSIDAD SOLICITADO: hasta {objetivo_pol:,} polígonos ===\n"
            "El pedido requiere malla de ultra-alta densidad. Construye geometría orgánica/multiparte limpia y detallada; "
            f"puedes usar niveles altos de subdivisión y al final llamar a `kit.densificar_escena(objetivo_poligonos={objetivo_pol}, detalle_relieve=0.0004)` "
            "(o definir `OBJETIVO_POLIGONOS = " + str(objetivo_pol) + "`).",
        )

    def _opciones(titulo_o: str, carpeta_o: Path, ref_extra: Path | None = None) -> dict[str, Any]:
        o: dict[str, Any] = {"titulo": titulo_o}
        if objetivo_pol > 0:
            o["objetivo_poligonos"] = objetivo_pol
        ref_usar = ref_frontal or ref_extra
        if ref_usar is not None and ref_usar.is_file():
            import shutil
            carpeta_o.mkdir(parents=True, exist_ok=True)
            destino = carpeta_o / ("referencia" + ref_usar.suffix.lower())
            if not destino.is_file():
                shutil.copy2(ref_usar, destino)
            o["referencia"] = destino.name
        return o

    def _enriquecer_meta(info_r: dict[str, Any], pasada1_info: dict[str, Any] | None = None,
                         diseno_360: str = "") -> dict[str, Any]:
        carpeta_r = PROYECTOS / info_r["carpeta"]
        if datos_ref:
            info_r["referencia"] = datos_ref
        info_r["backend_llm"] = bk.get("etiqueta") or bk.get("tipo") or "local"
        if diseno_360:
            info_r["diseno_360"] = diseno_360[:2400]
        if pasada1_info:
            p1_limpio = {k: v for k, v in pasada1_info.items() if k != "imagenes_vision"}
            info_r["pipeline"] = "2-pasadas"
            info_r["pasada1"] = p1_limpio
        else:
            info_r.setdefault("pipeline", "pasada-directa")
        _guardar_meta(info_r, carpeta_r)
        return info_r

    ultimo_codigo = ""
    ultimo_error = "sin respuesta"
    errores_turno: list[str] = []
    ejecuciones_blender = 0
    carpeta_trabajo: Path | None = carpeta_base

    # Solo Pasada 1 explícita (si Morlet pidió explícitamente únicamente la malla neural superficial)
    if _debe_usar_motor_neural(texto_pedido, ref_frontal, datos_ref=datos_ref, model=model) and not es_edicion:
        try:
            titulo_n = re.sub(r"[^\w .,:()-]", "", str(texto_pedido or "Escultura 3D").strip(), flags=re.UNICODE)[:60] or "Escultura 3D"
            carpeta_trabajo = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(titulo_n), time.strftime("%Y%m%d-%H%M%S"))))
            opts_n = _opciones(titulo_n, carpeta_trabajo)
            r_n, meta_n = _correr_neural_3d(
                carpeta_trabajo, ejecutable, titulo_n, ref_frontal, texto_pedido, opts_n, avisar, server=server, backend=bk
            )
            info_n = _enriquecer_meta(_info(titulo_n, "3d", r_n, carpeta_trabajo, inicio, version, ejecutable))
            info_n["neural_3d"] = meta_n
            info_n["pipeline"] = "solo-pasada1"
            _guardar_meta(info_n, carpeta_trabajo)
            return info_n
        except (RuntimeError, ValueError, OSError) as exc:
            avisar("la pasada 1 neural falló (%s); continúo con diseño 3D en Blender" % str(exc)[:160])
            ultimo_error = str(exc)[:600]

    # ================== PASADA 1: REFERENCIA 3D VOLUMÉTRICA Y MULTI-VISTA ==================
    pasada1_info: dict[str, Any] | None = None
    imagenes_vision_p2: list[Path] = list(rutas_ref)
    ref_concepto_p1: Path | None = None
    if not es_edicion and _debe_correr_pasada1_referencia(texto_pedido, ref_frontal, datos_ref=datos_ref):
        titulo_p1 = re.sub(r"[^\w .,:()-]", "", str(texto_pedido or "Modelo 3D").strip(), flags=re.UNICODE)[:54] or "Modelo 3D"
        carpeta_trabajo = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(titulo_p1), time.strftime("%Y%m%d-%H%M%S"))))
        try:
            pasada1_info = ejecutar_pasada1_referencia(
                carpeta_trabajo, ejecutable, titulo_p1, ref_frontal, texto_pedido,
                {"titulo": titulo_p1}, avisar, backend=bk,
                imagen_trasera=ref_trasera, imagen_lateral=ref_lateral,
            )
            plano_txt = _formatear_plano_pasada1(pasada1_info.get("plano_3d") or {}, datos_ref=datos_ref, unidad="m")
            if plano_txt:
                contenido = _con_pista(contenido, plano_txt)
            for im_p1 in pasada1_info.get("imagenes_vision") or []:
                if isinstance(im_p1, Path) and im_p1.is_file() and im_p1 not in imagenes_vision_p2:
                    imagenes_vision_p2.append(im_p1)
            if pasada1_info.get("concepto_ia"):
                cand_c = carpeta_trabajo / pasada1_info["concepto_ia"]
                if cand_c.is_file():
                    ref_concepto_p1 = cand_c
            elif pasada1_info.get("entrada_limpia"):
                cand_e = carpeta_trabajo / pasada1_info["entrada_limpia"]
                if cand_e.is_file():
                    ref_concepto_p1 = cand_e
            avisar("Pasada 1 lista → visualizando 360° e iniciando Pasada 2 en Blender 5.3 (%s)" % (bk.get("etiqueta") or "LLM"))
        except Exception as exc_p1:  # noqa: BLE001
            avisar("Pasada 1 de referencia omitida (%s); diseñando directamente en Blender 5.3" % str(exc_p1)[:140])
            pasada1_info = None

    # ================== ETAPA IA 360°: VISUALIZAR/DEDUCIR PARTES FALTANTES ==================
    diseno_360 = ""
    if not es_edicion:
        if carpeta_trabajo is None:
            tit_tmp = re.sub(r"[^\w .,:()-]", "", str(texto_pedido or "Modelo 3D").strip(), flags=re.UNICODE)[:54] or "Modelo 3D"
            carpeta_trabajo = carpeta_base or (PROYECTOS / ("%s-%s" % (_slug(tit_tmp), time.strftime("%Y%m%d-%H%M%S"))))
        diseno_360, imgs_360_gen = _visualizar_partes_faltantes_360(
            server, bk, texto_pedido, carpeta_trabajo, rutas_ref, vistas_ref, pasada1_info, datos_ref, avisar
        )
        for im_g in imgs_360_gen:
            if im_g.is_file() and im_g not in imagenes_vision_p2:
                imagenes_vision_p2.append(im_g)
        if diseno_360:
            contenido = _con_pista(contenido, "\n\n=== EXPEDIENTE IA 360° (FRENTE, PERFIL Y ESPALDA A MODELAR) ===\n" + diseno_360)

    # ================== PASADA 2: DISEÑO 3D REAL GENERATIVO (SIN RECICLAR PLANTILLAS) ==================
    sistema = _sistema_script_actual(texto_pedido)
    if pasada1_info:
        contenido_p2 = _con_pista(
            contenido,
            "\n\n=== INSTRUCCIÓN FINAL DE PASADA 2 ===\n"
            "Tienes el plano 3D real, el Expediente 360° y las vistas de referencia de la Pasada 1. "
            "Construye el modelo 3D DEFINITIVO y COMPLETAMENTE BIEN HECHO desde cero en Blender 5.3.0 "
            "fiel a este pedido (NUNCA copies modelos previos ni uses robots genéricos): "
            "24 a 75 piezas geométricas multiparte bien conectadas con variables de coordenadas, organizadas con `kit.grupo(...)` "
            "y `kit.simetria_x(...)`, topología rica (`loft_secciones`, `tubo_perfil`, `cabeza_estilizada`, `capucha`, `correa`, "
            "`mochila`, `mancha_superficie`, `prisma_trapecio`, `torno`, `extruir`, `biseles`) y materiales PBR reales "
            "(`peluche`, `cuero`, `cabello`, `piel_suave`, `pintura`, `metal`, `emisivo`). "
            "Devuelve SOLO el bloque ```python ... ``` completo."
        )
    else:
        contenido_p2 = contenido

    mensajes: list[dict[str, Any]] = [{"role": "user", "content": contenido_p2}]
    temp_actual = 0.22 if (es_edicion or not es_fuerte) else 0.28
    mejor_resultado_valido: tuple[dict[str, Any], str, Path, list[str]] | None = None

    for ronda in range(4):
        if ronda == 0:
            avisar("Pasada 2: diseñando script 3D multiparte en Blender (%s)" % (bk.get("etiqueta") or "LLM"))
        else:
            avisar("Pasada 2: refinando / reparando diseño 3D (ronda %d: %s)" % (ronda + 1, ultimo_error[:110]))

        imgs_ronda = list(imagenes_vision_p2) if ronda == 0 else list(rutas_ref[:2])
        if ronda > 0 and carpeta_trabajo is not None:
            for cand_v in ("auditoria-4vistas.png", "comparacion-referencia.png", "vista-previa.png"):
                pv = carpeta_trabajo / cand_v
                if pv.is_file() and pv not in imgs_ronda:
                    imgs_ronda.append(pv)
                    if len(imgs_ronda) >= 4:
                        break

        try:
            texto_llm = llm_3d_bridge.chatear(
                bk,
                mensajes,
                system_prompt=sistema,
                max_tokens=8192,
                temperature=temp_actual,
                reasoning="off",
                imagenes_extra=imgs_ronda,
            )
        except Exception as exc_llm:  # noqa: BLE001
            ultimo_error = str(exc_llm)[:600]
            errores_turno.append(ultimo_error)
            if ronda >= 1:
                break
            continue

        codigo = _extraer_script(texto_llm)
        if not codigo:
            crudo_json = _json_de(texto_llm)
            if crudo_json and not es_edicion and not es_fuerte:
                spec = normalizar(crudo_json, "3d")
                carpeta_json = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(spec["titulo"]), time.strftime("%Y%m%d-%H%M%S"))))
                avisar("construyendo %d piezas en Blender y renderizando vistas" % len(spec["piezas"]))
                r_b = _correr(spec, carpeta_json, ejecutable)
                return _enriquecer_meta(_info(spec["titulo"], "3d", r_b, carpeta_json, inicio, version, ejecutable, descartadas=spec.get("descartadas", 0)), pasada1_info, diseno_360)
            ultimo_error = "No devolviste un bloque ```python ... ``` con `def construir(kit):`."
            errores_turno.append(ultimo_error)
            temp_actual = 0.2
            mensajes = [
                {"role": "user", "content": contenido_p2},
                {"role": "assistant", "content": texto_llm[:4000] or "(vacío)"},
                {"role": "user", "content": ultimo_error + " Devuelve SOLO el bloque ```python ... ``` completo con `TITULO = ...` y `def construir(kit):`."},
            ]
            continue

        ultimo_codigo = codigo
        try:
            matick_3d_kit.validar_script_bpy(codigo)
        except ValueError as exc:
            ultimo_error = "Validación AST/Sandbox: %s" % exc
            errores_turno.append(ultimo_error)
            temp_actual = 0.2
            mensajes = [
                {"role": "user", "content": contenido_p2},
                {"role": "assistant", "content": "```python\n" + codigo[:10000] + "\n```"},
                {"role": "user", "content": f"Corrige este error en tu script ({ultimo_error}) y devuelve SOLO el bloque ```python ... ``` completo y corregido."},
            ]
            continue

        if ejecuciones_blender >= 3:
            break
        ejecuciones_blender += 1
        titulo = _titulo_desde_script(codigo, texto_pedido)
        if carpeta_trabajo is None:
            carpeta_trabajo = carpeta_base or (PROYECTOS / ("%s-%s" % (_slug(titulo), time.strftime("%Y%m%d-%H%M%S"))))

        avisar("Pasada 2: construyendo geometría multiparte en Blender 5.3, exportando GLB/STL y 4 vistas")
        try:
            r_b = _correr_script(codigo, titulo, carpeta_trabajo, ejecutable,
                                 opciones=_opciones(titulo, carpeta_trabajo, ref_extra=ref_concepto_p1))
            creadas = _persistir_herramientas_nuevas(r_b)
            mejor_resultado_valido = (r_b, titulo, carpeta_trabajo, creadas)

            # Auditoría de calidad y fidelidad visual 360° de Pasada 2
            problemas_cal = _auditar_calidad_pasada2(r_b, texto_pedido, bool(pasada1_info))
            sil_r = r_b.get("silueta") or {}
            fid_r = sil_r.get("puntaje_fidelidad")
            pm_r = float(sil_r.get("proporcion_modelo") or 0.0)
            pr_r = float(sil_r.get("proporcion_referencia") or 0.0)
            if isinstance(fid_r, (int, float)) and fid_r < 0.78 and ref_frontal is not None:
                problemas_cal.append(
                    f"fidelidad visual actual {fid_r * 100:.0f}% (ajusta silueta, contorno y accesorios visibles en frente/perfil/espalda)"
                )
            if pm_r > 0 and pr_r > 0 and abs(pm_r - pr_r) / pr_r > 0.18:
                problemas_cal.append(
                    f"proporción alto/ancho desviada ({pm_r:.2f} vs {pr_r:.2f} en referencia); ajusta anchos y alturas de torso/piernas/cabeza"
                )
            if problemas_cal and ejecuciones_blender < 2 and ronda < 2 and not es_edicion:
                ultimo_error = "; ".join(problemas_cal)
                avisar("crítica visual 360° detectó mejoras (%s); refinando modelo en Blender…" % ultimo_error[:110])
                temp_actual = 0.22
                mensajes = [
                    {"role": "user", "content": contenido_p2},
                    {"role": "assistant", "content": "```python\n" + codigo[:12000] + "\n```"},
                    {"role": "user", "content": (
                        "Tu modelo ya compiló en Blender y te adjunto `auditoria-4vistas.png` (3/4, frente, perfil y espalda de lo que acabas de construir) "
                        "junto con la referencia original. La auditoría 360° encontró estos puntos a mejorar:\n"
                        + "\n".join(f"- {p}" for p in problemas_cal)
                        + "\n\nCorrige proporciones, piezas flotantes, espalda/perfil/detalles faltantes y materiales PBR (`peluche`/`cuero`/`cabello`/`piel_suave`). "
                        "Devuelve SOLO el bloque ```python ... ``` completo."
                    )},
                ]
                continue

            try:
                cat_lec = str((datos_ref.get("analisis") or {}).get("categoria") or "general")
                matick_3d_kit.guardar_leccion_3d(texto_pedido, cat_lec, codigo, r_b, errores_turno)
            except Exception:  # noqa: BLE001
                pass
            info_fin = _enriquecer_meta(_info(titulo, "3d", r_b, carpeta_trabajo, inicio, version, ejecutable, herramientas_creadas=creadas), pasada1_info, diseno_360)
            try:
                from . import memoria_creativa
                evo = memoria_creativa.registrar_proyecto_3d(
                    "blender",
                    texto_pedido,
                    info_fin,
                    codigo,
                    errores_corregidos=errores_turno,
                    problemas_auditoria=problemas_cal,
                    es_correccion=es_edicion,
                    queja_usuario=texto_pedido if es_edicion else "",
                )
                info_fin["calidad_score"] = evo["score"]
                info_fin["nivel_maestria"] = evo["resumen"]["nivel_maestria"]
                _guardar_meta(info_fin, carpeta_trabajo)
            except Exception:  # noqa: BLE001
                pass
            return info_fin
        except RuntimeError as exc:
            ultimo_error = str(exc)[:900]
            errores_turno.append(ultimo_error[:180])
            temp_actual = 0.2
            mensajes = [
                {"role": "user", "content": contenido_p2},
                {"role": "assistant", "content": "```python\n" + codigo[:11000] + "\n```"},
                {"role": "user", "content": (
                    f"Al ejecutar tu script en Blender 5.3.0 ocurrió este error:\n{ultimo_error}\n\n"
                    "Recuerda: en Blender 5.3 no existe `use_auto_smooth`; usa la API de `kit` descrita y respeta nombres exactos de parámetros. "
                    "Devuelve SOLO el bloque ```python ... ``` completo y corregido."
                )},
            ]

    # Si hubo un resultado válido en una ronda previa antes de un intento fallido de refinamiento, conservar el mejor!
    if mejor_resultado_valido is not None:
        r_ok, tit_ok, carp_ok, creadas_ok = mejor_resultado_valido
        try:
            cat_lec = str((datos_ref.get("analisis") or {}).get("categoria") or "general")
            matick_3d_kit.guardar_leccion_3d(texto_pedido, cat_lec, ultimo_codigo, r_ok, errores_turno)
        except Exception:  # noqa: BLE001
            pass
        info_ok = _enriquecer_meta(_info(tit_ok, "3d", r_ok, carp_ok, inicio, version, ejecutable, herramientas_creadas=creadas_ok), pasada1_info, diseno_360)
        try:
            from . import memoria_creativa
            evo = memoria_creativa.registrar_proyecto_3d(
                "blender",
                texto_pedido,
                info_ok,
                ultimo_codigo,
                errores_corregidos=errores_turno,
                es_correccion=es_edicion,
                queja_usuario=texto_pedido if es_edicion else "",
            )
            info_ok["calidad_score"] = evo["score"]
            info_ok["nivel_maestria"] = evo["resumen"]["nivel_maestria"]
            _guardar_meta(info_ok, carp_ok)
        except Exception:  # noqa: BLE001
            pass
        return info_ok

    # Último recurso solo si el LLM falló las 4 rondas sin generar ningún .blend válido:
    # Nunca sustituir un personaje/referencia orgánica por un robot genérico con visor azul;
    # si existe malla de Pasada 1 o es arquitectura/mecha explícito, resolver con dignidad.
    if not es_edicion:
        ruta_malla_p1 = (carpeta_trabajo / "pasada1-referencia.glb") if (carpeta_trabajo is not None) else None
        if ruta_malla_p1 is not None and ruta_malla_p1.is_file():
            tit_fb = re.sub(r"[^\w .,:()-]", "", str(texto_pedido or "Modelo 3D").strip(), flags=re.UNICODE)[:60] or "Modelo 3D"
            avisar("ningún script pasó las 4 rondas; refinando la geometría capturada en Pasada 1 dentro de Blender")
            opc_fb = _opciones(tit_fb, carpeta_trabajo, ref_extra=ref_concepto_p1)
            opc_fb["acabado"] = "arcilla" if re.search(r"\b(arcilla|clay|sin color|impresion)\b", _norm(texto_pedido or "")) else "metal_escultura"
            alt_fb = _extraer_altura_metros(texto_pedido or "")
            if alt_fb is not None:
                opc_fb["altura_m"] = alt_fb
            r_fb = _correr_malla_blender(ruta_malla_p1, tit_fb, carpeta_trabajo, ejecutable, opciones=opc_fb, nombre_blend=_slug(tit_fb) + ".blend")
            return _enriquecer_meta(_info(tit_fb, "3d", r_fb, carpeta_trabajo, inicio, version, ejecutable), pasada1_info, diseno_360)
        if _es_pedido_arquitectura(texto_pedido):
            datos_a = _datos_arquitectura(server, model, params, contenido, texto_pedido, datos_ref, backend=bk)
            carp_fb = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(datos_a["titulo"]), time.strftime("%Y%m%d-%H%M%S"))))
            r_a = _correr_script(_script_arquitectura(datos_a), datos_a["titulo"], carp_fb, ejecutable, opciones=_opciones(datos_a["titulo"], carp_fb, ref_extra=ref_concepto_p1) | {"ambiente": datos_a["ambiente"]})
            return _enriquecer_meta(_info(datos_a["titulo"], "3d", r_a, carp_fb, inicio, version, ejecutable), pasada1_info, diseno_360)
        if _ES_MECHA_HARD.search(_norm(texto_pedido or "")):
            dm = _datos_mecha(texto_pedido, datos_ref, (pasada1_info or {}).get("plano_3d"))
            carp_fb = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(dm["titulo"]), time.strftime("%Y%m%d-%H%M%S"))))
            r_m = _correr_script(_script_mecha(dm), dm["titulo"], carp_fb, ejecutable, opciones=_opciones(dm["titulo"], carp_fb, ref_extra=ref_concepto_p1))
            return _enriquecer_meta(_info(dm["titulo"], "3d", r_m, carp_fb, inicio, version, ejecutable), pasada1_info, diseno_360)
        avisar("usando constructor JSON de respaldo en Blender")
        spec = _pedir_spec(server, model, params, _con_pista(contenido, "\n\n(MODO PEDIDO: 3D)"), "3d", backend=bk)
        carpeta_fb = carpeta_trabajo or (PROYECTOS / ("%s-%s" % (_slug(spec["titulo"]), time.strftime("%Y%m%d-%H%M%S"))))
        r_b = _correr(spec, carpeta_fb, ejecutable)
        return _enriquecer_meta(_info(spec["titulo"], "3d", r_b, carpeta_fb, inicio, version, ejecutable, descartadas=spec.get("descartadas", 0)), pasada1_info, diseno_360)

    raise RuntimeError("No pude completar el modelo 3D tras reparar el script (%s)." % (ultimo_error[:300] if ultimo_codigo else ultimo_error))


def generar(server: Any, model: str, params: dict[str, Any], contenido: Any, texto: str, conversacion: str | None,
            avisar: Callable[[str], None] | None = None, imagen: str | None = None,
            historial: list[dict[str, Any]] | None = None,
            backend: dict[str, Any] | None = None) -> dict[str, Any]:
    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    ejecutable = find_blender()
    if not ejecutable or not WORKER.is_file():
        raise RuntimeError("No encontré Blender instalado (Steam o portátil en tools\\diseno-3d). Matick no descarga ni copia Blender.")
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    modo = modo_pedido(texto)
    if modo == "2d":
        avisar("diseñando la escena 2D")
        spec = _pedir_spec(server, model, params, _con_pista(contenido, "\n\n(MODO PEDIDO: 2D)"), "2d", backend=bk)
        carpeta = PROYECTOS / ("%s-%s" % (_slug(spec["titulo"]), time.strftime("%Y%m%d-%H%M%S")))
        avisar("construyendo %d piezas en Blender y sacando la vista previa" % len(spec["piezas"]))
        r = _correr(spec, carpeta, ejecutable)
        info = _info(spec["titulo"], "2d", r, carpeta, inicio, 1, ejecutable, descartadas=spec.get("descartadas", 0))
        info["backend_llm"] = bk.get("etiqueta") or "local"
        _guardar_meta(info, carpeta)
    else:
        refs = rutas_referencia(contenido, texto, imagen, historial=historial)
        ref = refs[0] if refs else None
        idea_mem = None
        if ref is None:
            try:
                from . import memoria_creativa
                if memoria_creativa.es_pedido_3d_abierto(texto):
                    idea_mem = memoria_creativa.elegir_idea_3d_desde_memoria(motor="blender")
                    avisar("🎲 Memoria 3D: elegí «%s» (%s) inspirado en tus gustos" % (idea_mem["titulo"], idea_mem["categoria_nombre"]))
                    texto = idea_mem["prompt"]
                    if isinstance(contenido, str):
                        contenido = idea_mem["prompt"]
            except Exception:  # noqa: BLE001
                idea_mem = None
        info = _generar_y_correr_script_3d(server, model, params, contenido, texto, None, 1, ejecutable, inicio, avisar,
                                           es_edicion=False, referencia=ref, backend=bk, referencias_extra=refs[1:])
        if idea_mem:
            info["uso_memoria"] = True
            info["inspirado_en"] = idea_mem.get("categoria_nombre") or ""
            _guardar_meta(info, PROYECTOS / info["carpeta"])
    _recordar(conversacion, info)
    return info


def corregir(server: Any, model: str, params: dict[str, Any], contenido: Any, previo: dict[str, Any], conversacion: str | None,
             avisar: Callable[[str], None] | None = None, imagen: str | None = None,
             historial: list[dict[str, Any]] | None = None,
             backend: dict[str, Any] | None = None) -> dict[str, Any]:
    avisar = avisar or (lambda _t: None)
    inicio = time.time()
    ejecutable = find_blender()
    if not ejecutable or not WORKER.is_file():
        raise RuntimeError("No encontré Blender instalado.")
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    carpeta_prev = PROYECTOS / previo["carpeta"]
    version = int(previo.get("version", 1)) + 1
    base = re.sub(r"-v\d+(?:-\d{6})?$", "", previo["carpeta"])
    carpeta = PROYECTOS / ("%s-v%d" % (base, version))
    if carpeta.exists():
        carpeta = PROYECTOS / ("%s-v%d-%s" % (base, version, time.strftime("%H%M%S")))

    ruta_malla_prev = carpeta_prev / "malla-neural.glb"
    ruta_script_prev = carpeta_prev / "script_modelo.py"
    if ruta_malla_prev.is_file() and not ruta_script_prev.is_file():
        texto_cambio = (
            " ".join(str(p.get("text") or "") for p in contenido if isinstance(p, dict) and p.get("type") == "text")
            if isinstance(contenido, list) else str(contenido or "")
        ).strip()
        ref_corr = ruta_referencia(contenido, texto_cambio, imagen, historial=historial) or next(iter(sorted(carpeta_prev.glob("referencia.*"))), None)
        pedido_comb = f"{previo.get('titulo') or 'Modelo 3D'}. {texto_cambio}".strip()
        avisar("convirtiendo el modelo previo a diseño 3D real multiparte en Blender (Pasada 2)")
        info = _generar_y_correr_script_3d(
            server, model, params, contenido, pedido_comb, carpeta, version, ejecutable, inicio, avisar,
            es_edicion=False, referencia=ref_corr, backend=bk,
        )
    elif ruta_script_prev.is_file():
        script_anterior = ruta_script_prev.read_text(encoding="utf-8")[:24000]
        texto_cambio = (
            " ".join(str(p.get("text") or "") for p in contenido if isinstance(p, dict) and p.get("type") == "text")
            if isinstance(contenido, list) else str(contenido or "")
        ).strip()
        pedido_combinado = f"{previo.get('titulo') or ''}. {texto_cambio}".strip()
        ref_corr = ruta_referencia(contenido, texto_cambio, imagen, historial=historial) or next(iter(sorted(carpeta_prev.glob("referencia.*"))), None)
        if bool(previo.get("_rehacer")):
            avisar("rehaciendo el modelo 3D en 2 pasadas incorporando tus indicaciones")
            refs_re = rutas_referencia(contenido, texto_cambio, imagen, historial=historial)
            info = _generar_y_correr_script_3d(
                server, model, params, _con_pista(contenido, "", f"Modelo solicitado: {previo.get('titulo') or 'Modelo 3D'}.\nAjuste pedido ahora: "),
                pedido_combinado, carpeta, version, ejecutable, inicio, avisar, es_edicion=False,
                referencia=(refs_re[0] if refs_re else ref_corr), backend=bk, referencias_extra=refs_re[1:],
            )
        else:
            avisar("aplicando tus cambios al script 3D multiparte actual en Blender (%s)" % (bk.get("etiqueta") or "LLM"))
            antes = ("Este es el script Python ACTUAL del modelo en Blender:\n```python\n" + script_anterior +
                     "\n```\n\nLa persona pide estos cambios (si adjuntó una captura, obsérvala):\n")
            despues = ("\n\nAplica SOLO lo que se pide y conserva el resto de los subensamblajes, proporciones y detalles. "
                       "Devuelve el script COMPLETO actualizado dentro de un bloque ```python ... ```.")
            refs_ed = rutas_referencia(contenido, texto_cambio, imagen, historial=historial)
            info = _generar_y_correr_script_3d(
                server, model, params, _con_pista(contenido, despues, antes),
                previo.get("titulo") or "Modelo 3D", carpeta, version, ejecutable, inicio, avisar, es_edicion=True,
                referencia=(refs_ed[0] if refs_ed else ref_corr), backend=bk, referencias_extra=refs_ed[1:],
            )
    else:
        anterior = json.loads((carpeta_prev / "escena.json").read_text(encoding="utf-8"))
        for pz in anterior.get("piezas", []):
            if not pz.pop("color_dado", True):
                pz.pop("color", None)
        anterior.pop("descartadas", None)
        avisar("aplicando tus cambios al modelo")
        antes = ("Esta es la especificación ACTUAL de la escena de Blender:\n" + json.dumps(anterior, ensure_ascii=False)[:20000] +
                 "\n\nLa persona pide estos cambios (si adjuntó una captura, mírala):\n")
        despues = ("\n\nAplica SOLO lo que se pide y conserva todo lo demás (mismo \"modo\", mismas piezas y nombres salvo las que cambien). "
                   "Devuelve la especificación COMPLETA corregida en JSON.")
        spec = _pedir_spec(server, model, params, _con_pista(contenido, despues, antes), anterior.get("modo", "3d"), backend=bk)
        avisar("reconstruyendo en Blender (versión %d)" % version)
        r = _correr(spec, carpeta, ejecutable)
        info = _info(spec["titulo"], anterior.get("modo", "3d"), r, carpeta, inicio, version, ejecutable, descartadas=spec.get("descartadas", 0))

    info["anterior"] = previo["carpeta"]
    try:
        from . import memoria_creativa
        txt_corr = (
            " ".join(str(p.get("text") or "") for p in contenido if isinstance(p, dict) and p.get("type") == "text")
            if isinstance(contenido, list) else str(contenido or "")
        ).strip()
        if txt_corr:
            memoria_creativa.registrar_proyecto_3d(
                "blender", info.get("titulo") or "", info, "", es_correccion=True, queja_usuario=txt_corr[:180],
            )
    except Exception:  # noqa: BLE001
        pass
    _guardar_meta(info, carpeta)
    _recordar(conversacion, info)
    return info


# ----------------------------------------------------------------------------- mensaje, enlaces, listado y archivos
def mensaje(info: dict[str, Any]) -> str:
    dim = info.get("dimensiones") or []
    if info["modo"] == "2d":
        medida = "lienzo de %g × %g" % (dim[0], dim[1]) if len(dim) >= 2 else "2D"
    else:
        medida = "%.2f × %.2f × %.2f m" % tuple(dim[:3]) if len(dim) >= 3 else "3D"
    hecho = "corregí tu modelo (versión %d):" % info["version"] if info.get("version", 1) > 1 else "modelé"
    partes_m = []
    if info.get("objetos"):
        partes_m.append("%d objeto%s" % (info["objetos"], "" if info["objetos"] == 1 else "s"))
    elif info.get("piezas"):
        partes_m.append("%d pieza%s" % (info["piezas"], "" if info["piezas"] == 1 else "s"))
    if info.get("poligonos") or info.get("caras"):
        n_pol = int(info.get("poligonos") or info.get("caras") or 0)
        partes_m.append("%s polígonos" % f"{n_pol:,}".replace(",", " "))
    if info.get("vertices"):
        partes_m.append("%s vértices" % f"{int(info['vertices']):,}".replace(",", " "))
    partes_m.append(medida)
    partes_m.append("%s s" % info["segundos"])
    partes = ["Listo, %s **%s** en Blender (%s) — %s." % (hecho, info["titulo"], info["modo"].upper(), ", ".join(partes_m))]
    if info.get("pipeline") == "2-pasadas":
        bk_txt = (" · diseñado con **%s**" % info["backend_llm"]) if info.get("backend_llm") else ""
        partes.append("🔁 **Flujo de 2 pasadas:** Pasada 1 (referencia 3D volumétrica + cortes Z/paleta) → Pasada 2 (diseño 3D multiparte real y editable en Blender)%s." % bk_txt)
    elif info.get("backend_llm"):
        partes.append("⚙️ Motor de diseño: **%s**." % info["backend_llm"])
    if info.get("herramientas_creadas"):
        partes.append("🛠️ Herramientas 3D nuevas creadas y guardadas: " + ", ".join("`%s`" % h for h in info["herramientas_creadas"]))
    c = info["carpeta"]
    vistas_ed = [v for v in ("vista-render.png", "vista-normal.png", "vista-bim.png") if v in (info.get("vistas") or [])]
    if len(vistas_ed) == 3:   # casa/edificio: render de lujo + vista normal + vista BIM (cimentación, estructura, instalaciones)
        tit = info["titulo"].replace("]", "")
        partes.append("![Render de %s](/app/blender/%s/vista-render.png)" % (tit, c))
        partes.append("Vista normal · Vista BIM (cimentación, estructura, muros, escalera e instalaciones por colores):\n\n"
                      "![Vista normal](/app/blender/%s/vista-normal.png) ![Vista BIM](/app/blender/%s/vista-bim.png)" % (c, c))
    elif info.get("vista"):
        partes.append("![Vista previa de %s](/app/blender/%s/%s)" % (info["titulo"].replace("]", ""), c, info["vista"]))
    enlaces = ["[🟠 Abrir en Blender](/app/blender/abrir/%s)" % c, "[📁 Abrir la carpeta](/app/blender/carpeta/%s)" % c]
    if info.get("glb_alta"):
        enlaces.append("[⬇ GLB Alta Res](/app/blender/%s/%s)" % (c, info["glb_alta"]))
    if info.get("glb"):
        etq_glb = "[⬇ GLB Visor Web](/app/blender/%s/%s)" if info.get("glb_alta") else "[⬇ Descargar GLB](/app/blender/%s/%s)"
        enlaces.append(etq_glb % (c, info["glb"]))
    if info.get("stl"):
        enlaces.append("[⬇ STL para imprimir (mm)](/app/blender/%s/%s)" % (c, info["stl"]))
    if info.get("blend"):
        enlaces.append("[⬇ .blend](/app/blender/%s/%s)" % (c, info["blend"]))
    p1 = info.get("pasada1") or {}
    if p1.get("hoja_referencia") and (PROYECTOS / c / str(p1["hoja_referencia"])).is_file():
        enlaces.append("[🧩 Ver Referencia Pasada 1](/app/blender/%s/%s)" % (c, p1["hoja_referencia"]))
    if (PROYECTOS / c / "comparacion-referencia.png").is_file():
        enlaces.append("[🔍 Ver comparación con tu foto](/app/blender/%s/comparacion-referencia.png)" % c)
    partes.append(" · ".join(enlaces))
    ver = info.get("verificacion") or {}
    if ver:
        r_v, g_v, s_v = ver.get("render") or {}, ver.get("glb") or {}, ver.get("stl") or {}
        partes.append("✅ Verificado: vista previa con %.0f %% de píxeles distintos del fondo y modelo centrado (%.0f %% del encuadre); "
                      "GLB reabierto (%s mallas, %s vértices) y STL reabierto (%s vértices)." % (
                          float(r_v.get("pixeles_distintos_del_fondo") or 0) * 100, float(r_v.get("cobertura_modelo") or 0) * 100,
                          g_v.get("mallas", "?"), g_v.get("vertices", "?"), s_v.get("vertices", "?")))
    if info.get("uso_memoria"):
        partes.append("🎲 **Memoria Evolutiva 3D:** concepto creado al azar inspirado en tus gustos (%s)." % (info.get("inspirado_en") or "3D"))
    if info.get("calidad_score"):
        nm = info.get("nivel_maestria") or {}
        partes.append("📈 **Aprendizaje 3D:** calidad %d/100 · Nivel %s (registrado para superar el estándar en tu próximo modelo)." % (
            int(info["calidad_score"]), str(nm.get("etiqueta") or "En progreso"),
        ))
    sil = info.get("silueta") or {}
    ver_n = (info.get("neural_3d") or {}).get("verificacion_neural") or {}
    if ver_n and sil.get("puntaje_fidelidad") is None:
        partes.append("🔍 Verificado contra tu imagen: fidelidad %.0f %% (silueta %.0f %%, perfiles %.0f %%; %d ronda(s) de ajuste)." % (
            float(ver_n.get("puntaje_final") or 0) * 100,
            float(ver_n.get("iou_silueta") or 0) * 100,
            float(ver_n.get("parecido_perfiles") or 0) * 100,
            int(ver_n.get("rondas_ejecutadas") or 1),
        ))
    elif sil.get("parecido") is not None:
        ref_d = info.get("referencia") or {}
        fid_s = sil.get("puntaje_fidelidad")
        if fid_s is not None:
            rondas_txt = "; %d ronda(s) de ajuste" % int(ver_n.get("rondas_ejecutadas") or 1) if ver_n else ""
            partes.append("🔍 Verificado contra tu imagen: fidelidad %.0f %% (silueta %.0f %%, perfiles %.0f %%, proporción %.2f vs %.2f%s) — %s." % (
                float(fid_s) * 100, float(sil["parecido"]) * 100, float(sil.get("parecido_perfiles") or 0) * 100,
                float(sil.get("proporcion_modelo") or 0), float(sil.get("proporcion_referencia") or 0),
                rondas_txt, sil.get("nota") or "",
            ))
        else:
            partes.append("📐 Comparado con tu imagen (de frente): silueta %.0f %% parecida, proporción alto/ancho %.2f vs %.2f en la foto — %s.%s" % (
                float(sil["parecido"]) * 100, float(sil.get("proporcion_modelo") or 0), float(sil.get("proporcion_referencia") or 0),
                sil.get("nota") or "", "" if ref_d.get("vision") else " (El modelo cargado no ve imágenes: usé análisis visual directo de tu foto.)"))
    partes.append("Guardado en: `%s`" % info["ruta"])
    notas = list(info.get("avisos") or [])
    if info.get("descartadas"):
        notas.append("%d pieza(s) pedían una forma que no existe y se omitieron" % info["descartadas"])
    if not info.get("vista"):
        notas.append("Blender guardó el proyecto pero no pudo generar la vista previa")
    if notas:
        partes.append("⚠️ " + "; ".join(notas[:4]))
    partes.append("Puedes rotar el modelo 3D aquí mismo en el chat o pedirme ajustes (color, tamaño, más detalle, otra luz o estilo).")
    return "\n\n".join(partes)


def carpeta_valida(nombre: str) -> Path | None:
    if not _CARPETA.match(nombre or ""):
        return None
    r = (PROYECTOS / nombre).resolve()
    return r if r.is_relative_to(PROYECTOS.resolve()) and r.is_dir() else None


def archivo_valido(carpeta: str, nombre: str) -> tuple[Path, str] | None:
    base = carpeta_valida(carpeta)
    if base is None or not re.fullmatch(r"[A-Za-z0-9._-]{1,140}\.(png|glb|blend|json|py|stl|txt)", nombre or ""):
        return None
    ext = Path(nombre).suffix.lower()
    if ext == ".json" and nombre not in ("meta.json", "escena.json", "plano-pasada1.json"):
        return None
    if ext == ".py" and nombre != "script_modelo.py":
        return None
    if ext == ".txt" and nombre != "diseno-360.txt":
        return None
    r = (base / nombre).resolve()
    if not r.is_relative_to(base) or not r.is_file():
        return None
    tipo = {
        "png": "image/png",
        "glb": "model/gltf-binary",
        "blend": "application/octet-stream",
        "json": "application/json; charset=utf-8",
        "py": "text/plain; charset=utf-8",
        "stl": "model/stl",
        "txt": "text/plain; charset=utf-8",
    }[ext[1:]]
    return r, tipo


def listar_proyectos(limite: int = 24) -> list[dict[str, Any]]:
    """Lista los proyectos recientes en ``Descargas +\\Modelos 3D\\Blender`` (ignorando carpetas internas ``_...``)."""
    if not PROYECTOS.is_dir():
        return []
    carpetas = [
        d for d in PROYECTOS.iterdir()
        if d.is_dir() and not d.name.startswith("_") and _CARPETA.match(d.name)
    ]
    carpetas.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    salida = []
    for d in carpetas[:max(1, min(60, int(limite)))]:
        meta_path = d / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except (OSError, ValueError):
                pass
        glb = meta.get("glb") or next((f.name for f in sorted(d.glob("*.glb"))), None)
        blend = meta.get("blend") or next((f.name for f in sorted(d.glob("*.blend"))), None)
        vista = meta.get("vista") or ("vista-previa.png" if (d / "vista-previa.png").is_file() else None)
        vistas = meta.get("vistas") or [
            v for v in ("vista-previa.png", "vista-frontal.png", "vista-lateral.png", "vista-trasera.png")
            if (d / v).is_file()
        ]
        if not blend and not glb and not vista:
            continue
        titulo = str(meta.get("titulo") or d.name.rsplit("-", 2)[0].replace("-", " ").title())[:80]
        salida.append({
            "carpeta": d.name,
            "titulo": titulo,
            "modo": meta.get("modo") or "3d",
            "motor": meta.get("motor") or ("script" if (d / "script_modelo.py").is_file() else "json"),
            "blend": blend,
            "glb": glb,
            "vista": vista,
            "vistas": vistas,
            "script": "script_modelo.py" if (d / "script_modelo.py").is_file() else None,
            "objetos": int(meta.get("objetos") or meta.get("piezas") or 0),
            "vertices": int(meta.get("vertices") or 0),
            "dimensiones": meta.get("dimensiones") or [],
            "herramientas_creadas": list(meta.get("herramientas_creadas") or []),
            "fecha": meta.get("fecha") or time.strftime("%Y-%m-%d %H:%M", time.localtime(d.stat().st_mtime)),
        })
    return salida


# ----------------------------------------------------------------------------- imagen de referencia (2026-11-24)
# Antes la herramienta blender_modelar solo recibía TEXTO: la foto que Morlet mandaba por WhatsApp/Muse nunca llegaba
# a Blender. Ahora se localiza la imagen, se mide (proporción y colores reales por píxeles), se describe con el modelo
# si tiene visión, y el worker compara la silueta del modelo de frente contra ella.
_EXT_IMG = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_PIDE_REFERENCIA = re.compile(r"\b(imagen|foto|referencia|como (?:esta|este|en la|la de)|igual (?:a|que)|parecid[oa]|se vea como|esto|esta)\b", re.I)
_RX_RUTA_ADJUNTO = re.compile(r"\[Archivo adjunto:[^\]]*?guardado en ([^\]]+\.(?:png|jpe?g|webp|bmp))\]", re.I)
_CACHE_ANALISIS_VISUAL: dict[tuple[str, float], dict[str, Any]] = {}


def _imagenes_de_contenido(contenido: Any, destino_dir: Path, max_imgs: int = 4) -> list[Path]:
    """Extrae TODAS las imágenes adjuntas en el mensaje (data URL o ruta `[Archivo adjunto: ... guardado en ...]`)."""
    import base64
    salida: list[Path] = []
    vistas_norm: set[str] = set()

    def _agregar_ruta(ruta_raw: str) -> None:
        p = Path(str(ruta_raw or "").strip().strip('"'))
        try:
            p_res = p.resolve()
            if p_res.is_file() and p_res.is_relative_to(RAIZ.resolve()) and str(p_res) not in vistas_norm:
                vistas_norm.add(str(p_res))
                salida.append(p_res)
        except (OSError, ValueError):
            pass

    if isinstance(contenido, str):
        for m_adj in _RX_RUTA_ADJUNTO.finditer(contenido):
            _agregar_ruta(m_adj.group(1))
            if len(salida) >= max_imgs:
                break
        return salida
    if not isinstance(contenido, list):
        return salida
    base_ts = int(time.time() * 1000)
    idx_data = 0
    for parte in contenido:
        if len(salida) >= max_imgs:
            break
        if not isinstance(parte, dict):
            continue
        if parte.get("type") == "text":
            for m_adj in _RX_RUTA_ADJUNTO.finditer(str(parte.get("text") or "")):
                _agregar_ruta(m_adj.group(1))
                if len(salida) >= max_imgs:
                    break
            continue
        if parte.get("type") not in ("image_url", "input_image", "image"):
            continue
        url = parte.get("image_url")
        url = url.get("url") if isinstance(url, dict) else (url or parte.get("url") or "")
        m = re.match(r"data:image/(png|jpe?g|webp);base64,(.+)$", str(url), re.S)
        if not m:
            continue
        destino_dir.mkdir(parents=True, exist_ok=True)
        ext = "jpg" if m.group(1).startswith("jp") else m.group(1)
        idx_data += 1
        ruta = destino_dir / ("referencia-%d-%d.%s" % (base_ts, idx_data, ext))
        ruta.write_bytes(base64.b64decode(m.group(2)))
        r_res = str(ruta.resolve())
        if r_res not in vistas_norm:
            vistas_norm.add(r_res)
            salida.append(ruta)
    return salida[:max_imgs]


def _imagen_de_contenido(contenido: Any, destino_dir: Path) -> Path | None:
    """Compatibilidad: devuelve la primera imagen adjunta en el mensaje."""
    res = _imagenes_de_contenido(contenido, destino_dir, max_imgs=1)
    return res[0] if res else None


def rutas_referencia(contenido: Any, texto: str, imagen: str | None = None, max_horas: float = 3.0,
                     historial: list[dict[str, Any]] | None = None, max_imgs: int = 4) -> list[Path]:
    """Localiza TODAS las imágenes de referencia del pedido (explícita + adjuntos + historial/Muse, hasta max_imgs)."""
    encontradas: list[Path] = []
    vistas_s: set[str] = set()

    def _add(p_cand: Path | None) -> None:
        if p_cand is None or len(encontradas) >= max_imgs:
            return
        try:
            pr = p_cand.resolve()
            if pr.is_file() and pr.suffix.lower() in _EXT_IMG and pr.is_relative_to(RAIZ.resolve()) and pr.stat().st_size < 25 * 1024 * 1024:
                k = str(pr)
                if k not in vistas_s:
                    vistas_s.add(k)
                    encontradas.append(pr)
        except (OSError, ValueError):
            pass

    if imagen:
        for trozo in re.split(r"\s*[\r\n;|]+\s*", str(imagen).strip()):
            if not trozo:
                continue
            p = Path(trozo.strip().strip('"'))
            if not p.is_absolute():
                p = RAIZ / p
            _add(p)

    for p_c in _imagenes_de_contenido(contenido, DATOS / "referencias", max_imgs=max_imgs):
        _add(p_c)

    if len(encontradas) < max_imgs and isinstance(historial, list) and (_PIDE_REFERENCIA.search(_norm(texto or "")) or len((texto or "").split()) <= 10):
        u_msgs = [m for m in historial if isinstance(m, dict) and m.get("role") == "user"][-3:]
        for msg in reversed(u_msgs):
            for p_h in _imagenes_de_contenido(msg.get("content"), DATOS / "referencias", max_imgs=max_imgs):
                _add(p_h)
            if encontradas:
                break

    if not encontradas and (_PIDE_REFERENCIA.search(_norm(texto or "")) or detectar(texto or "")):
        try:
            raiz_adj = RAIZ / "datos" / "adjuntos"
            if raiz_adj.is_dir():
                limite_adj = time.time() - 900.0
                cands = [
                    (f_a.stat().st_mtime, f_a)
                    for f_a in raiz_adj.glob("*/*/*")
                    if f_a.is_file() and f_a.suffix.lower() in _EXT_IMG and f_a.stat().st_mtime >= limite_adj
                ]
                cands.sort(reverse=True)
                for _, f_a in cands[:max_imgs]:
                    _add(f_a)
        except OSError:
            pass

    if not encontradas and _PIDE_REFERENCIA.search(_norm(texto or "")):
        try:
            indice = json.loads((RAIZ / "datos" / "muse" / "recibidos" / "indice.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            indice = []
        limite = time.time() - max_horas * 3600
        for item in reversed(indice if isinstance(indice, list) else []):
            if not isinstance(item, dict) or float(item.get("ts") or 0) < limite:
                continue
            p = Path(str(item.get("ruta") or ""))
            _add(p)
            if len(encontradas) >= max_imgs:
                break
    return encontradas


def ruta_referencia(contenido: Any, texto: str, imagen: str | None = None, max_horas: float = 3.0,
                    historial: list[dict[str, Any]] | None = None) -> Path | None:
    """Compatibilidad: devuelve la primera imagen de referencia del pedido."""
    lista = rutas_referencia(contenido, texto, imagen=imagen, max_horas=max_horas, historial=historial, max_imgs=1)
    return lista[0] if lista else None


def analizar_referencia_visual(ruta: Path) -> dict[str, Any]:
    """Analiza cualquier foto con CLIP Zero-Shot + geometría OpenCV (sin depender de si el LLM tiene visión).

    Usa caché en memoria por (ruta, mtime) para no repetir trabajo en el mismo turno.
    """
    try:
        clave = (str(ruta.resolve()), float(ruta.stat().st_mtime))
    except OSError:
        clave = (str(ruta), 0.0)
    if clave in _CACHE_ANALISIS_VISUAL:
        return dict(_CACHE_ANALISIS_VISUAL[clave])

    if neural_disponible():
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
        env["PYTHONPATH"] = str(NEURAL_REPO)
        env["HF_HOME"] = str(NEURAL_MODELOS / "hf")
        env["HUGGINGFACE_HUB_CACHE"] = str(NEURAL_MODELOS / "hf" / "hub")
        env["HY3DGEN_MODELS"] = str(NEURAL_MODELOS / "hy3dgen")
        env["U2NET_HOME"] = str(NEURAL_MODELOS / "u2net")
        env["PYTHONUTF8"] = "1"
        try:
            proc = subprocess.run(
                [str(NEURAL_PYTHON), str(NEURAL_WORKER), "--analizar", str(ruta)],
                cwd=str(NEURAL_REPO),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=35,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                for linea in reversed(proc.stdout.splitlines()):
                    if linea.startswith("MATICK_ANALISIS_3D "):
                        data = json.loads(linea[len("MATICK_ANALISIS_3D "):])
                        if isinstance(data, dict) and data.get("ok"):
                            _CACHE_ANALISIS_VISUAL[clave] = data
                            return dict(data)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return {}


def ficha_pixeles(ruta: Path) -> dict[str, Any]:
    """Datos medidos de la imagen (sin modelo): proporción alto/ancho de la figura y sus colores dominantes."""
    from PIL import Image
    import numpy as np
    with Image.open(ruta) as im:
        im = im.convert("RGBA")
        im.thumbnail((240, 240))
        px = np.asarray(im).astype(np.float32) / 255.0
    rgb, alfa = px[:, :, :3], px[:, :, 3]
    if float(alfa.min()) < 0.5:
        mask = alfa > 0.5
    else:
        mask = _mascara_figura(rgb)
    ys, xs = np.nonzero(mask)
    if len(xs) < 20:
        return {"error": "no distinguí la figura del fondo"}
    prop = (ys.max() - ys.min() + 1) / max(1, xs.max() - xs.min() + 1)
    q = (rgb[mask] * 255 // 32).astype(int)                      # colores cuantizados en 8 niveles por canal
    codigos = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
    claves, cuenta = np.unique(codigos, return_counts=True)
    colores = []
    for i in np.argsort(-cuenta)[:6]:
        r, g, bb = (rgb[mask][codigos == claves[i]].mean(axis=0) * 255).astype(int)
        colores.append({"hex": "#%02X%02X%02X" % (r, g, bb), "porcentaje": round(float(cuenta[i]) / len(q) * 100, 1)})
    return {"proporcion_alto_ancho": round(float(prop), 2), "colores_dominantes": colores, "es_figura_de_pie": bool(prop > 1.6)}


def _mascara_figura(rgb, tol: float = 0.045):
    """Misma separación figura/fondo que blender_worker.mascara_figura (relleno desde los bordes, tolera degradados)."""
    import numpy as np
    h, w, _ = rgb.shape
    fondo = np.zeros((h, w), dtype=bool)
    fondo[0, :] = fondo[-1, :] = True
    fondo[:, 0] = fondo[:, -1] = True
    dv = np.abs(rgb[1:] - rgb[:-1]).max(axis=2) < tol
    dh = np.abs(rgb[:, 1:] - rgb[:, :-1]).max(axis=2) < tol
    for _ in range(4 * (h + w)):
        nuevo = fondo.copy()
        nuevo[1:] |= fondo[:-1] & dv
        nuevo[:-1] |= fondo[1:] & dv
        nuevo[:, 1:] |= fondo[:, :-1] & dh
        nuevo[:, :-1] |= fondo[:, 1:] & dh
        if (nuevo == fondo).all():
            break
        fondo = nuevo
    return ~fondo


def _modelo_con_vision(server: Any, model: str, backend: dict[str, Any] | None = None) -> bool:
    bk = llm_3d_bridge.resolver_backend(server, model, {}, backend=backend)
    return llm_3d_bridge.soporta_vision(bk)


def ficha_vision(server: Any, model: str, params: dict[str, Any], ruta: Path,
                 backend: dict[str, Any] | None = None,
                 imagenes_extra: list[Path] | None = None) -> str:
    """Descripción estructurada de la(s) imagen(es) con el modelo/API activo, si tiene visión."""
    bk = llm_3d_bridge.resolver_backend(server, model, params, backend=backend)
    if not llm_3d_bridge.soporta_vision(bk):
        return ""
    imgs = [ruta]
    for ex in (imagenes_extra or []):
        if isinstance(ex, Path) and ex.is_file() and ex not in imgs:
            imgs.append(ex)
    instruccion = (
        f"Describe estas {len(imgs)} imagen(es) SOLO para modelarlas en 3D multiparte en Blender 5.3.0. "
        "Responde en español, en viñetas cortas:\n"
        "- tipo de objeto/personaje, postura y hacia dónde mira\n"
        "- proporciones (cabezas de alto o relación ancho/fondo/alto)\n"
        "- cada pieza visible de FRENTE, PERFIL y ESPALDA (casco/cabeza/cabello/capucha/orejas, rostro/ojos/visor, pecho, hombros, brazos, guantes, cintura, mochila/tirantes, piernas, calzado, cola, accesorios, manchas) "
        "con su geometría y color #RRGGBB\n- objeto que sostiene y en qué mano\nNo inventes nada que no se vea."
    )
    return llm_3d_bridge.chatear(
        bk,
        [{"role": "user", "content": instruccion}],
        system_prompt="Eres un director de arte y modelador 3D técnico que describe referencias multi-vista para modelar geometría real.",
        max_tokens=900,
        temperature=0.1,
        reasoning="off",
        imagenes_extra=imgs[:4],
    )[:3200]


def pista_referencia(server: Any, model: str, params: dict[str, Any], ruta: Path,
                     avisar: Callable[[str], None], backend: dict[str, Any] | None = None,
                     imagenes_extra: list[Path] | None = None) -> tuple[str, dict[str, Any]]:
    """Texto que se agrega al pedido con lo que se sabe de la imagen (CLIP + píxeles + visión si existe) + datos para meta.json."""
    datos: dict[str, Any] = {"archivo": ruta.name}
    analisis = analizar_referencia_visual(ruta)
    if analisis:
        datos["analisis"] = analisis
        avisar("entendí tu imagen: %s (vista %s, proporción %.2f)" % (
            str(analisis.get("categoria") or "objeto").replace("_", " "),
            analisis.get("vista") or "3/4",
            float(analisis.get("proporcion_alto_ancho") or 1.0),
        ))
    try:
        datos["medidas"] = {
            "proporcion_alto_ancho": analisis["proporcion_alto_ancho"],
            "colores_dominantes": analisis.get("colores_dominantes") or [],
            "es_figura_de_pie": bool(float(analisis["proporcion_alto_ancho"]) > 1.6),
        } if analisis.get("proporcion_alto_ancho") else ficha_pixeles(ruta)
    except Exception as exc:  # noqa: BLE001
        datos["medidas"] = {"error": str(exc)[:160]}
    vision = ""
    try:
        vision = ficha_vision(server, model, params, ruta, backend=backend, imagenes_extra=imagenes_extra)
    except Exception as exc:  # noqa: BLE001
        avisar("no pude describir la imagen con el modelo/API: %s" % str(exc)[:120])
    datos["vision"] = bool(vision)
    if not vision and not analisis:
        avisar("el motor activo no ve imágenes: uso las medidas y colores reales de la foto y comparo la silueta al final")
    med = datos["medidas"]
    partes = ["\n\n=== IMAGEN DE REFERENCIA DE MORLET (respétala) ==="]
    if analisis.get("categoria"):
        partes.append("Clasificación visual independiente: %s (vista %s, simetría %.0f %%)." % (
            analisis["categoria"], analisis.get("vista") or "tres_cuartos", float(analisis.get("simetria_lr") or 0) * 100
        ))
    if med.get("proporcion_alto_ancho"):
        partes.append("Medido en la foto: la figura mide %.2f veces más alto que ancho." % med["proporcion_alto_ancho"])
        partes.append("Colores dominantes reales: " + ", ".join("%s (%.0f %%)" % (c["hex"], c["porcentaje"])
                                                                for c in med.get("colores_dominantes", [])))
    if vision:
        partes.append("Descripción visual detallada:\n" + vision)
    partes.append("Usa esos colores exactos, esa postura y esas proporciones. Verifica al final contra la foto.")
    return "\n".join(partes), datos


def abrir_en_blender(carpeta: str) -> Path:
    """Abre el .blend del proyecto en la ventana normal de Blender."""
    base = carpeta_valida(carpeta)
    if base is None:
        raise FileNotFoundError("Proyecto de Blender no encontrado")
    blend = next(iter(sorted(base.glob("*.blend"))), None)
    ejecutable = find_blender()
    if blend is None or ejecutable is None:
        raise FileNotFoundError("Falta el archivo .blend o la instalación de Blender")
    subprocess.Popen(
        [str(ejecutable), str(blend)],
        cwd=str(base),
        env=_entorno_blender(),
        shell=False,  # noqa: S603 - ejecutable detectado, archivo propio
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    return blend


def abrir_carpeta(carpeta: str) -> Path:
    base = carpeta_valida(carpeta)
    if base is None:
        raise FileNotFoundError("Proyecto de Blender no encontrado")
    os.startfile(str(base))  # noqa: S606 - carpeta propia dentro de «Descargas +\\Modelos 3D\\Blender»
    return base
