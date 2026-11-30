"""Búsqueda, seguimiento inteligente y memoria visual de la cámara Steren.

Dos modelos trabajan juntos, todo dentro de la PC:
- **Gemma (visión, el modelo cargado en Matick)** mira cada foto y decide si ahí está lo que Morlet pide y dónde.
- **EmbeddingGemma 2 (con su proyector de visión)** convierte cada vista de la cámara en un vector de 768 en el mismo
  espacio que el texto. Así Matick **recuerda qué vio en cada posición** (datos\\camara\\memoria-camara.json) y, cuando
  Morlet pide buscar algo, primero gira a las posiciones cuyo recuerdo se parece más a lo pedido y solo después barre.
  También contesta «¿dónde viste…?» desde esa memoria.

Órdenes (texto normalizado, sin acentos): «busca mis llaves con la cámara», «sígueme con la cámara»,
«sigue al gato con la cámara», «mapea el cuarto con la cámara», «¿dónde viste mi casco con la cámara?».
"""
from __future__ import annotations

import base64
import io
import json
import math
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageChops, ImageFilter

from . import camara_espacio as esp_mod
from . import camara_ip
from . import camara_movimiento as mov
from . import camara_rostros as rostros_mod

PREFIJO_CONSULTA = "task: search result | query: "   # mismo prefijo que el índice visual de Matick
MAX_RECUERDOS = 600
_LOCK = threading.Lock()


@dataclass
class Ojos:
    ver: Callable[[str, str], str]                                  # (jpg_b64, pregunta) -> texto de Gemma visión
    imagen: Callable[[list[str]], list[list[float]] | None]         # EmbeddingGemma 2: imágenes -> vectores
    texto: Callable[[str], list[float] | None]                      # EmbeddingGemma 2: consulta -> vector


_PREGUNTA = (
    "Esta es una imagen en vivo de una cámara de seguridad en una casa. Busco ÚNICAMENTE: «%s».\n"
    "Si es una persona, toma como referencia la posición de su CARA/CABEZA.\n"
    "Responde EXACTAMENTE en 3 líneas, sin nada más:\n"
    "VISTO: SÍ o NO (SÍ solo si ese objetivo concreto realmente aparece en la imagen)\n"
    "POSICIÓN: centro | poco izquierda | izquierda | poco derecha | derecha | arriba | abajo (solo del objetivo buscado, no de otros objetos; si VISTO es NO pon NINGUNA)\n"
    "DESCRIPCIÓN: una frase corta en español de México de lo que se ve y dónde está el objetivo.")
_DESCRIBE = ("Imagen en vivo de una cámara de seguridad. En UNA frase en español de México, enumera los objetos, muebles y "
             "personas que se ven (con su color). Sin introducción.")

# Órdenes
BUSCA = re.compile(r"\b(?:busca|buscame|buscalo|buscala|buscar|encuentra|encuentrame|encuentralo|encuentrala|"
                   r"localiza|localizame|ubica|ubicame)\b\s*(.*)")
DONDE = re.compile(r"\b(?:donde (?:viste|has visto|vistes|esta|estan|quedo|quedaron|deje|dejaste)|"
                   r"(?:has visto|viste|vistes))\b\s*(.*)")
SIGUE = re.compile(r"\b(?:sigueme|sigue(?:le)?|siga|sigan|seguir a|rastrea|rastrear|no pierdas de vista)\b\s*(.*)")
MAPEA = re.compile(r"\b(?:mapea|mapear|explora|explorar|escanea|escanear|recorre|recorrer|aprende|aprender|memoriza|memorizar)\b"
                   r"[^.?!]{0,30}?\b(?:cuarto|habitacion|recamara|cuarto|casa|lugar|alrededor|todo|sala|cocina|camara)\b")
_RELLENO = re.compile(r"\b(?:con|en|por|desde) (?:la|mi|tu|esa) camara(?: de seguridad)?\b|\b(?:la|mi) camara\b|"
                      r"\bpor favor\b|\bporfa(?:vor)?\b|\bahora\b|\b(?:y )?(?:dime|avisame)\b.*$|[?¿!¡.,]")


def _limpiar(objetivo: str) -> str:
    objetivo = _RELLENO.sub(" ", objetivo)
    objetivo = re.sub(r"^(?:a |al |a la |a los |a las |lo que |el |la |los |las |mi |mis |un |una )+", "", objetivo.strip())
    return re.sub(r"\s+", " ", objetivo).strip()[:80]


def _es_persona(objetivo: str) -> bool:
    return bool(re.search(r"\b(?:persona|morlet|rostro|rostros|cara|caras|cabeza|humano|alguien|gente)\b", objetivo.lower()))


def orden(texto_norm: str) -> tuple[str, str] | None:
    """('buscar'|'seguir'|'seguir_360'|'donde'|'mapear'|'chequeo_nocturno', objetivo) o None."""
    if re.search(
        r"\b(?:(?:chequeo|revision|ronda|vigilancia) nocturn[oa]|vigil[ae]\w* (?:mientras duermo|la casa|el cuarto|de noche)|"
        r"haz (?:un )?chequeo(?: con la camara)?|ronda con la camara|modo guardia|cuida mientras duermo)\b",
        texto_norm,
    ):
        return ("chequeo_nocturno", texto_norm)
    if "camara" not in texto_norm:
        return None
    if re.search(r"\b(movimiento|lo que se mueve)\b", texto_norm) or mov.NO_SEGUIR.search(texto_norm):
        return None  # seguimiento de movimiento simple o apagarlo: lo maneja camara_movimiento
    if MAPEA.search(texto_norm):
        return ("mapear", "")
    # «gira / barre 360 grados rápido e interrumpe cuando veas un rostro / una cara»
    if re.search(r"\b(?:360|vuelta completa|todo alrededor|barr\w* rapido|gira\w* rapido)\b", texto_norm) and re.search(
            r"\b(?:rostro|rostros|cara|caras|persona|alguien|interrump\w*|deten\w*|par\w*|busca\w*)\b", texto_norm):
        return ("seguir_360", "el rostro de la persona (barrido rápido 360° con interrupción al detectar rostro)")
    # «sigue mi cara / mi rostro / los rostros», «céntrame la cara»
    if re.search(r"\b(?:rostro|rostros|cara|caras)\b", texto_norm) and re.search(
            r"\b(?:sigue|seguir|sigas|siga|centr\w*|enfoca\w*|manten\w*|rastrea\w*)\b", texto_norm):
        return ("seguir", "el rostro de la persona (centra la cara y síguela anticipadamente)")
    # «céntrame la cámara todo el tiempo», «mantenme en el centro», «que la cámara no me pierda», «enfócame»
    if re.search(r"\b(?:centr\w*|mantenme|manten\w*|enfoca\w*|no me pierdas|no me pierda|que me siga\w*|siguiendome|"
                 r"apunta\w* (?:a|hacia) mi)\b", texto_norm) and re.search(
            r"\b(?:me|mi|morlet|todo el tiempo|siempre|centrame|centrarme|mantenme|enfocame|enfocarme)\b", texto_norm):
        return ("seguir", "una persona (cualquier persona que se vea; frente a esta cámara siempre es Morlet)")
    m = SIGUE.search(texto_norm)
    if m:
        objetivo = "una persona (cualquier persona que se vea; frente a esta cámara siempre es Morlet)" if re.search(r"\bsigueme\b", texto_norm) else _limpiar(m.group(1))
        return ("seguir", objetivo or "la persona")
    m = DONDE.search(texto_norm)
    if m and _limpiar(m.group(1)):
        return ("donde", _limpiar(m.group(1)))
    m = BUSCA.search(texto_norm)
    if m:
        obj = _limpiar(m.group(1))
        if obj:
            return ("buscar", obj)
        if re.search(r"\b(?:buscame|encuentrame|localizame|ubicame)\b", m.group(0)):
            return ("buscar", "el rostro de Morlet (persona)")
    return None


# ───────────────────────── Memoria visual (EmbeddingGemma 2) ─────────────────────────

def _unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _archivo(datos: Path) -> Path:
    return Path(datos) / "camara" / "memoria-camara.json"


def _cargar(datos: Path) -> list[dict]:
    try:
        v = json.loads(_archivo(datos).read_text(encoding="utf-8"))
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def recordar(datos: Path, ojos: Ojos, jpg: bytes, desc: str = "") -> bool:
    """Guarda la vista actual: vector de EmbeddingGemma 2 + posición estimada + descripción. False si no hay embeddings."""
    try:
        vecs = ojos.imagen([base64.b64encode(jpg).decode("ascii")])
    except Exception:  # noqa: BLE001 - sin embeddings la cámara sigue funcionando
        return False
    if not vecs:
        return False
    snap = esp_mod.espacio(datos).snapshot()
    item = {
        "t": round(time.time()),
        "pan": snap["pan"],
        "tilt": snap["tilt"],
        "x": snap["x"],
        "y": snap["y"],
        "z": snap["z"],
        "altitud": snap["altitud"],
        "altitud_deg": snap["altitud_deg"],
        "latitud": snap["latitud"],
        "acimut": snap["acimut"],
        "desc": desc[:300],
        "vec": [round(x, 4) for x in _unit(vecs[0])],
    }
    with _LOCK:
        mem = _cargar(datos)
        # una sola entrada por posición parecida: la más nueva reemplaza a la vieja (salvo que la vieja tenga descripción)
        mem = [m for m in mem if not (abs(m.get("pan", 0) - item["pan"]) < 0.25 and abs(m.get("tilt", 0) - item["tilt"]) < 0.25
                                       and (desc or not m.get("desc")))]
        mem.append(item)
        mem = mem[-MAX_RECUERDOS:]
        ruta = _archivo(datos)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(mem, ensure_ascii=False), encoding="utf-8")
        tmp.replace(ruta)
    return True


def recordar_en_fondo(datos: Path, ojos: Ojos, jpg: bytes, desc: str = "") -> None:
    threading.Thread(target=recordar, args=(datos, ojos, jpg, desc), name="camara-recuerdo", daemon=True).start()


def parecidos(datos: Path, ojos: Ojos, consulta: str, cuantos: int = 3) -> list[tuple[float, dict]]:
    """Recuerdos más parecidos a la consulta (similitud coseno texto↔imagen de EmbeddingGemma 2)."""
    mem = _cargar(datos)
    if not mem:
        return []
    try:
        q = ojos.texto(PREFIJO_CONSULTA + consulta[:300])
    except Exception:  # noqa: BLE001
        return []
    if not q:
        return []
    q = _unit(q)
    puntos = sorted(((sum(a * b for a, b in zip(q, m["vec"])), m) for m in mem if len(m.get("vec", [])) == len(q)),
                    key=lambda p: -p[0])
    return puntos[:cuantos]


def _hace(t: float) -> str:
    s = max(0, int(time.time() - t))
    return "hace %d s" % s if s < 90 else ("hace %d min" % (s // 60) if s < 5400 else ("hace %d h" % (s // 3600) if s < 172800
                                                                                       else "hace %d días" % (s // 86400)))


def _lado(pan: float) -> str:
    return "más a la derecha" if pan > 0.4 else ("más a la izquierda" if pan < -0.4 else "al frente")


def donde(datos: Path, ojos: Ojos, objetivo: str) -> str:
    """Respuesta desde la memoria visual (no gira la cámara)."""
    mejores = parecidos(datos, ojos, objetivo)
    if not mejores:
        return ("No tengo recuerdos de la cámara todavía (o EmbeddingGemma 2 no está disponible). "
                "Pide «mapea el cuarto con la cámara» o «busca %s con la cámara»." % objetivo)
    s, m = mejores[0]
    pos_txt = ""
    if "x" in m and "latitud" in m:
        pos_txt = " (x=%.2f, y=%.2f, z=%.2f m · altitud %.2f m · latitud %.1f°)" % (
            m["x"], m["y"], m["z"], m.get("altitud", m["z"]), m["latitud"])
    texto = "Lo más parecido a «%s» en mi memoria de la cámara (parecido %.2f) lo vi %s, %s%s." % (
        objetivo, s, _hace(m["t"]), _lado(m["pan"]), pos_txt)
    if m.get("desc"):
        texto += " Ahí se veía: %s" % m["desc"]
    return texto + " Es un recuerdo; para confirmarlo pide «busca %s con la cámara»." % objetivo


# ───────────────────────── Búsqueda activa ─────────────────────────

def _leer(respuesta: str) -> tuple[bool, float, float, str]:
    """(visto, x, y, descripción). x: -1 izquierda … 1 derecha; y: -1 abajo … 1 arriba."""
    t = re.sub(r"[*_`#]+", "", respuesta)
    visto = bool(re.search(r"VISTO\s*:?\s*S[IÍ]\b", t, re.I) or re.match(r"\s*S[IÍ]\b", t, re.I))
    m_pos = re.search(r"POSICI[OÓ]N\s*:?\s*([^\n]+)", t, re.I)
    p = m_pos.group(1).strip().lower() if m_pos else ""
    if not visto and p and not re.search(r"ningun", p) and re.search(r"izquierd|derech|centro|arriba|abajo", p):
        visto = True   # dio una posición: sí lo ve (el modelo a veces duda en VISTO)

    # Si mencionó un objeto secundario tras «;» o «y <otra cosa> (», toma solo la cláusula principal.
    p_princ = re.split(r";|\)\s*y\s+", p, maxsplit=1)[0]
    if "centro" in p_princ and re.search(r"\by\s+(?:izquierd|derech)", p_princ) and not re.search(r"poco|liger|centro[\s-]+(?:izquierd|derech)", p_princ):
        p_princ = re.split(r"\by\s+", p_princ, maxsplit=1)[0]

    mx_num = re.search(r"\bx\s*[:=]\s*([-+]?\d+(?:\.\d+)?)", p)
    my_num = re.search(r"\by\s*[:=]\s*([-+]?\d+(?:\.\d+)?)", p)
    suave_x = bool(re.search(r"poco|liger|levement|casi\s+centro|centro[\s-]+(?:izquierd|derech)", p_princ))
    if mx_num:
        x = max(-1.0, min(1.0, float(mx_num.group(1))))
    elif "izquierd" in p_princ:
        x = -0.45 if suave_x else -0.95
    elif "derech" in p_princ:
        x = 0.45 if suave_x else 0.95
    else:
        x = 0.0

    suave_y = bool(re.search(r"poco|liger|levement|centro[\s-]+(?:arriba|abajo)", p_princ))
    if my_num:
        y = max(-1.0, min(1.0, float(my_num.group(1))))
    elif "arriba" in p_princ:
        y = 0.45 if suave_y else 0.9
    elif "abajo" in p_princ:
        y = -0.45 if suave_y else -0.9
    else:
        y = 0.0

    d = re.search(r"DESCRIPCI[OÓ]N\s*:?\s*(.+)", t, re.I | re.S)
    return visto, x, y, (d.group(1).strip() if d else t.strip())[:300]


def _foto(datos: Path, ligera: bool = False, ancho: int = 896) -> bytes:
    """Una foto; si la cámara tarda (pasa al girar), reintenta una vez."""
    try:
        return camara_ip.cuadro_jpeg(datos, ligera=ligera, ancho=ancho)
    except OSError:
        time.sleep(1.5)
        return camara_ip.cuadro_jpeg(datos, ligera=ligera, ancho=ancho)


def _capturar_busqueda(
    datos: Path,
    lector: mov.LectorStream | None = None,
    seq_min: int = 0,
    ancho: int = 448,
) -> tuple[bytes, int, Image.Image | None]:
    """Obtiene un frame fresco reutilizando LectorStream si está activo; respaldo con _foto."""
    if lector is not None:
        item = lector.esperar_cuadro(seq_min, timeout=1.2)
        if item is not None:
            seq_n, rgb_img, _ = item
            img_v = rgb_img.resize((ancho, max(1, round(rgb_img.height * ancho / max(1, rgb_img.width)))), Image.Resampling.BILINEAR) if rgb_img.width > ancho else rgb_img
            buf = io.BytesIO()
            img_v.save(buf, format="JPEG", quality=78)
            return buf.getvalue(), seq_n, rgb_img
    return _foto(datos, ligera=True, ancho=ancho), seq_min, None


def _mirar(datos: Path, ojos: Ojos, objetivo: str) -> tuple[bool, float, float, str, bytes]:
    jpg = _foto(datos, ligera=True, ancho=448)
    visto, x, y, desc = _leer(ojos.ver(base64.b64encode(jpg).decode("ascii"), _PREGUNTA % objetivo))
    recordar_en_fondo(datos, ojos, jpg, desc)
    return visto, x, y, desc, jpg


def _mirar_busqueda(
    datos: Path,
    ojos: Ojos,
    objetivo: str,
    det_rostros: rostros_mod.DetectorRostros | None = None,
    lector: mov.LectorStream | None = None,
    seq_ref: list[int] | None = None,
    permitir_vlm: bool = True,
) -> tuple[bool, float, float, str, bytes, bool]:
    """Revisa una vista para buscar(). Prioriza YuNet (~8 ms) cuando busca rostro/persona; vuelve a VLM si hace falta."""
    seq_prev = seq_ref[0] if seq_ref is not None else 0
    jpg, seq_n, rgb_img = _capturar_busqueda(datos, lector=lector, seq_min=seq_prev, ancho=448)
    if seq_ref is not None:
        seq_ref[0] = seq_n

    if det_rostros is not None:
        try:
            img_det = rgb_img if rgb_img is not None else Image.open(io.BytesIO(jpg)).convert("RGB")
            r_det = det_rostros.detectar(img_det, min_score=0.48)
        except (OSError, ValueError):
            r_det = None
        if r_det is not None:
            desc_r = "Rostro detectado por YuNet (score=%.2f, ~%.1f m)." % (
                float(r_det["score"]), float(r_det["dist_m"]),
            )
            return True, float(r_det["cx"]), -float(r_det["cy"]), desc_r, jpg, True

    if not permitir_vlm:
        return False, 0.0, 0.0, "Sin rostros visibles por YuNet en esta vista.", jpg, False

    try:
        visto, x, y, desc = _leer(ojos.ver(base64.b64encode(jpg).decode("ascii"), _PREGUNTA % objetivo))
    except Exception:  # noqa: BLE001 - permite búsqueda autónoma de rostros incluso sin VLM activo
        if det_rostros is not None:
            return False, 0.0, 0.0, "Sin rostros detectados.", jpg, False
        raise
    recordar_en_fondo(datos, ojos, jpg, desc)
    return visto, x, y, desc, jpg, False


def _parecidas(a: bytes, b: bytes) -> bool:
    """¿La imagen casi no cambió tras girar? (tope del giro)."""
    ia = Image.open(io.BytesIO(a)).convert("L").resize((64, 36))
    ib = Image.open(io.BytesIO(b)).convert("L").resize((64, 36))
    hist = ImageChops.difference(ia, ib).histogram()
    return sum(hist[i] * i for i in range(256)) / (64 * 36) < 6


def _hx(conf: dict) -> int:
    return -1 if conf.get("invertir_horizontal") else 1


def _ir_a(conf: dict, pan: float, tilt: float) -> None:
    """Gira a una posición estimada de la memoria."""
    hx = _hx(conf)
    hy = -1 if conf.get("invertir_vertical") else 1
    dp, dt = pan - mov.POS["pan"], tilt - mov.POS["tilt"]
    if abs(dp) > 0.15:
        mov._girar(conf, 0.6 * (1 if dp > 0 else -1) * hx, 0.0, abs(dp) / 0.6)
    if abs(dt) > 0.15:
        mov._girar(conf, 0.0, 0.6 * (1 if dt > 0 else -1) * hy, abs(dt) / 0.6)
    time.sleep(0.6)


def _ir_a_recuerdo(datos: Path, conf: dict, recuerdo: dict) -> None:
    if "acimut" in recuerdo and "latitud" in recuerdo:
        mov.ir_a_angulos(datos, conf, float(recuerdo["acimut"]), float(recuerdo["latitud"]))
        time.sleep(0.5)
        return
    _ir_a(conf, float(recuerdo.get("pan", 0.0)), float(recuerdo.get("tilt", 0.0)))


def _centrar(conf: dict, x: float, y: float) -> None:
    if x or y:
        hy = -1 if conf.get("invertir_vertical") else 1
        mov._girar(conf, 0.5 * x * _hx(conf), 0.5 * y * hy, 0.45)
        time.sleep(0.7)


def buscar(datos: Path, ojos: Ojos, objetivo: str, avisar: Callable[[str], None] = lambda _t: None,
           pasos_por_lado: int = 4) -> tuple[bool, str, bytes]:
    """Busca girando la cámara. Para rostros/personas usa YuNet (~8 ms/cuadro) + stream continuo; si hace falta, memoria EmbeddingGemma 2 y VLM."""
    SEGUIR_OBJETIVO.detener()
    mov.SEGUIMIENTO.detener()
    conf = camara_ip.leer(datos)
    es_rostro = _es_persona(objetivo)
    det_rostros: rostros_mod.DetectorRostros | None = None
    if es_rostro and rostros_mod.disponible():
        rostros_mod.precalentar()
        det_rostros = rostros_mod.DetectorRostros()

    lector: mov.LectorStream | None = None
    seq_ref = [0]
    try:
        # Si cuadro_jpeg no está parcheado por una prueba unitaria, abre LectorStream continuo
        if getattr(camara_ip.cuadro_jpeg, "__module__", "") == camara_ip.__name__:
            lector = mov.LectorStream(conf, ancho=640, alto=360, color=True)
            lector.iniciar()
            first = lector.esperar_cuadro(0, timeout=3.0)
            if first is not None:
                seq_ref[0] = first[0]
            else:
                lector.detener()
                lector = None

        revisadas = 0
        # Si busca explícitamente rostro/persona con YuNet listo, barre rápido sin frenar cada vista en el VLM grande.
        solo_yunet_barrido = det_rostros is not None and bool(
            re.search(r"\b(?:rostro|rostros|cara|caras|morlet|persona)\b", objetivo.lower())
        )
        visto, x, y, desc, jpg, por_yunet = _mirar_busqueda(
            datos, ojos, objetivo, det_rostros=det_rostros, lector=lector, seq_ref=seq_ref,
            permitir_vlm=not solo_yunet_barrido,
        )
        revisadas += 1
        pista = ""
        if not visto:  # 1) posiciones que la memoria visual relaciona con lo pedido
            for s, m in parecidos(datos, ojos, objetivo, cuantos=2):
                if abs(m["pan"] - mov.POS["pan"]) < 0.25 and abs(m["tilt"] - mov.POS["tilt"]) < 0.25:
                    continue
                avisar("Cámara: EmbeddingGemma 2 recuerda algo parecido a «%s» (%.2f); voy a esa posición…" % (objetivo, s))
                _ir_a_recuerdo(datos, conf, m)
                if lector is not None and lector.ultimo() is not None:
                    seq_ref[0] = lector.ultimo()[0]
                visto, x, y, desc, jpg, por_yunet = _mirar_busqueda(
                    datos, ojos, objetivo, det_rostros=det_rostros, lector=lector, seq_ref=seq_ref,
                    permitir_vlm=not solo_yunet_barrido,
                )
                revisadas += 1
                if visto:
                    pista = " Fui directo gracias a la memoria visual (EmbeddingGemma 2)."
                    break
        if not visto:  # 2) barrido horizontal: derecha y luego izquierda
            for lado in (1, -1):
                pasos = pasos_por_lado if lado == 1 else pasos_por_lado * 2
                for _ in range(pasos):
                    avisar("Cámara: buscando «%s» (vista %d)…" % (objetivo, revisadas + 1))
                    mov._girar(conf, 0.6 * lado * _hx(conf), 0.0, 0.9)
                    time.sleep(0.65 if lector is not None else 0.8)
                    if lector is not None and lector.ultimo() is not None:
                        seq_ref[0] = lector.ultimo()[0]
                    anterior = jpg
                    visto, x, y, desc, jpg, por_yunet = _mirar_busqueda(
                        datos, ojos, objetivo, det_rostros=det_rostros, lector=lector, seq_ref=seq_ref,
                        permitir_vlm=not solo_yunet_barrido,
                    )
                    revisadas += 1
                    if visto or _parecidas(anterior, jpg):
                        break
                if visto:
                    break
        if not visto:  # 3) punto ciego inferior: revisa debajo de la cámara (-34°)
            m_esp = esp_mod.espacio(datos, float(conf.get("altura_camara_m") or 1.8))
            for ac_baja in (0.0, -45.0, 45.0):
                avisar("Cámara: revisando punto ciego debajo de la cámara (vista %d)…" % (revisadas + 1))
                mov.ir_a_angulos(datos, conf, max(-165.0, min(165.0, m_esp.acimut + ac_baja)) if ac_baja else m_esp.acimut, -34.0)
                time.sleep(0.65 if lector is not None else 0.75)
                if lector is not None and lector.ultimo() is not None:
                    seq_ref[0] = lector.ultimo()[0]
                visto, x, y, desc, jpg, por_yunet = _mirar_busqueda(
                    datos, ojos, objetivo, det_rostros=det_rostros, lector=lector, seq_ref=seq_ref,
                    permitir_vlm=True,
                )
                revisadas += 1
                if visto:
                    pista = " Lo encontré en el punto ciego debajo de la cámara."
                    break
        if not visto:
            return False, "Revisé %d vistas (incluido el punto ciego debajo de la cámara) y no encontré «%s». Lo último que vi: %s" % (
                revisadas, objetivo, desc), jpg
        _centrar(conf, x, y)
        if x or y or por_yunet:
            if lector is not None and lector.ultimo() is not None:
                seq_ref[0] = lector.ultimo()[0]
            jpg, _, _ = _capturar_busqueda(datos, lector=lector, seq_min=seq_ref[0], ancho=640)
            if por_yunet:
                try:
                    desc_vlm = re.sub(r"[*_`#]+", "", ojos.ver(base64.b64encode(jpg).decode("ascii"), _DESCRIBE)).strip()
                    if desc_vlm:
                        desc = desc + " " + desc_vlm[:240]
                except Exception:  # noqa: BLE001 - sin VLM cargado igualmente devuelve el hallazgo de YuNet
                    pass
            recordar_en_fondo(datos, ojos, jpg, desc)
        return True, "Encontré «%s» (revisé %d vistas) y centré la cámara.%s %s" % (objetivo, revisadas, pista, desc), jpg
    finally:
        if lector is not None:
            lector.detener()
        if det_rostros is not None:
            det_rostros.cerrar()


def mapear(datos: Path, ojos: Ojos, avisar: Callable[[str], None] = lambda _t: None, pasos_por_lado: int = 7) -> str:
    """Recorre todo el giro, describe cada vista y la guarda en la memoria visual."""
    SEGUIR_OBJETIVO.detener()
    mov.SEGUIMIENTO.detener()
    conf = camara_ip.leer(datos)
    guardadas = 0
    anterior = None
    for lado in (-1, 1):  # primero al tope izquierdo (sin describir), luego recorre hacia la derecha describiendo
        for _ in range(pasos_por_lado * (1 if lado == -1 else 2) + 1):
            jpg = _foto(datos)
            if lado == 1:
                desc = re.sub(r"[*_`#]+", "", ojos.ver(base64.b64encode(jpg).decode("ascii"), _DESCRIBE)).strip()
                guardadas += int(recordar(datos, ojos, jpg, desc))
                avisar("Cámara: mapeando, vista %d guardada…" % guardadas)
            if anterior is not None and _parecidas(anterior, jpg):
                break  # tope del giro
            anterior = jpg
            mov._girar(conf, 0.6 * lado * _hx(conf), 0.0, 0.9)
            time.sleep(0.8)
        anterior = None
    _ir_a(conf, 0.0, mov.POS["tilt"])
    if not guardadas:
        return "Recorrí el cuarto, pero no pude guardar recuerdos: EmbeddingGemma 2 no está disponible."
    return "Mapeé el cuarto: guardé %d vistas con EmbeddingGemma 2. Ahora busco más rápido y puedo decirte dónde vi las cosas." % guardadas


def chequeo_nocturno(
    datos: Path,
    ojos: Ojos,
    activar_vigilancia: bool = True,
    avisar: Callable[[str], None] = lambda _t: None,
) -> tuple[str, bytes]:
    """Ronda rápida de seguridad cubriendo frente, laterales y el punto ciego debajo de la cámara."""
    falta = camara_ip.estado(datos)
    if falta:
        raise OSError(falta)
    SEGUIR_OBJETIVO.detener()
    mov.SEGUIMIENTO.detener()
    rostros_mod.precalentar()
    conf = camara_ip.leer(datos)
    m = esp_mod.espacio(datos, float(conf.get("altura_camara_m") or 1.8))
    det_rostros = rostros_mod.DetectorRostros() if rostros_mod.disponible() else None

    ac_base = m.acimut
    puntos = [
        ("frente", ac_base, -8.0, True),
        ("izquierda", max(-165.0, ac_base - 55.0), -12.0, False),
        ("derecha", min(165.0, ac_base + 55.0), -12.0, False),
        ("debajo de la cámara (punto ciego)", ac_base, -36.0, True),
    ]
    hallazgos: list[str] = []
    caras_vistas: list[str] = []
    ultima_jpg = b""

    for etiqueta, ac_t, lat_t, analizar_vlm in puntos:
        avisar("Cámara (chequeo nocturno): revisando %s…" % etiqueta)
        mov.ir_a_angulos(datos, conf, ac_t, lat_t)
        time.sleep(0.55)
        jpg = _foto(datos, ligera=True, ancho=448)
        ultima_jpg = jpg
        rostro_visto = None
        if det_rostros is not None:
            try:
                rgb = Image.open(io.BytesIO(jpg)).convert("RGB")
                rostro_visto = det_rostros.detectar(rgb, min_score=0.48)
            except OSError:
                rostro_visto = None
        if rostro_visto is not None:
            caras_vistas.append("%s (~%.1f m)" % (etiqueta, float(rostro_visto["dist_m"])))
        desc = ""
        if analizar_vlm:
            try:
                desc = re.sub(r"[*_`#]+", "", ojos.ver(base64.b64encode(jpg).decode("ascii"), _DESCRIBE)).strip()
            except Exception:  # noqa: BLE001 - sin VLM igual reporta YuNet + recuerdos
                desc = ""
        if desc:
            hallazgos.append("**%s**: %s" % (etiqueta.capitalize(), desc[:280]))
        recordar_en_fondo(datos, ojos, jpg, desc or ("Chequeo nocturno: " + etiqueta))

    # Deja en ángulo mixto de vigilancia (-22°: cubre cuarto y zona debajo) y enciende guardia de 8 h.
    snap_fin = mov.ir_a_angulos(datos, conf, ac_base, -22.0)
    nota_vig = ""
    if activar_vigilancia:
        mov.SEGUIMIENTO.iniciar(datos, minutos=480)
        nota_vig = (
            " Dejé encendida la vigilancia predictiva nocturna por 8 h (detección de movimiento + rostros "
            "+ eventos ONVIF + revisión automática del punto ciego debajo de la cámara)."
        )

    partes = ["Chequeo nocturno completo (4 sectores, incluyendo el punto ciego debajo de la cámara):"]
    if caras_vistas:
        partes.append("⚠️ Detecté rostro/persona en: " + ", ".join(caras_vistas) + ".")
    else:
        partes.append("No detecté rostros durante la ronda.")
    if hallazgos:
        partes.append("\n- " + "\n- ".join(hallazgos))
    partes.append(
        "\nPosición final de guardia: x=%.2f, y=%.2f, z=%.2f m · altitud=%.2f m · latitud=%.1f°.%s"
        % (snap_fin["x"], snap_fin["y"], snap_fin["z"], snap_fin["altitud"], snap_fin["latitud"], nota_vig)
    )
    return "\n".join(partes), ultima_jpg


# ───────────────────────── Seguimiento inteligente ─────────────────────────

# Altura de la cámara donde suele quedar una persona (el mapa 360° fija tope abajo = -2.0 y sube 0.33 por altura):
# la fila de en medio del mapa.
ALTURA_PERSONA = -1.67


class SeguirObjetivo:
    """Gemma (visión) dice dónde está el objetivo y la cámara lo centra; si lo pierde, barre y usa la memoria."""

    def __init__(self) -> None:
        self._hilo: threading.Thread | None = None
        self._alto = threading.Event()
        self._lector: mov.LectorStream | None = None
        self.objetivo = ""
        self.hasta = 0.0
        self.giros = 0
        self.ultimo = ""
        self.aceleracion = 1.0
        self.vel_objetivo_deg_s = 0.0
        self.objetivo_actual = ""
        self.firmware_activo = False

    @property
    def activo(self) -> bool:
        return bool(self._hilo and self._hilo.is_alive())

    def iniciar(
        self,
        datos: Path,
        ojos: Ojos,
        objetivo: str,
        minutos: float | None = None,
        barrido_inicial: bool = False,
    ) -> str:
        if minutos is None:
            minutos = float(camara_ip.leer(datos).get("minutos_seguimiento") or 10)
        falta = camara_ip.estado(datos)
        if falta:
            raise OSError(falta)
        mov.SEGUIMIENTO.detener()
        self.detener()
        if self._hilo:
            self._hilo.join(timeout=8)
        self._alto.clear()
        self.objetivo, self.hasta, self.giros, self.ultimo = objetivo, time.time() + minutos * 60, 0, ""
        self.aceleracion = 1.0
        self.vel_objetivo_deg_s = 0.0
        self.objetivo_actual = "barrido_360" if barrido_inicial else ("rostro" if _es_persona(objetivo) else "")
        self._hilo = threading.Thread(
            target=self._bucle, args=(Path(datos), ojos, barrido_inicial), name="camara-sigue-objetivo", daemon=True
        )
        self._hilo.start()
        if barrido_inicial:
            return ("Inicié barrido rápido 360° por %d minutos: la cámara girará rápido e interrumpirá en cuanto detecte un rostro." % minutos)
        return ("Activé el seguimiento inteligente de «%s» por %d minutos "
                "(centrado en rostros, predicción anticipada y memoria 3D)." % (objetivo, minutos))

    def detener(self) -> str:
        if not self.activo:
            return ""
        self._alto.set()
        if self._lector:
            self._lector.detener()
        if self._hilo and self._hilo.is_alive() and threading.current_thread() is not self._hilo:
            self._hilo.join(timeout=3.0)
        return "Apagué el seguimiento inteligente de «%s» (%d ajustes suaves)." % (self.objetivo, self.giros)

    def resumen_estado(self) -> dict[str, object]:
        return {
            "activo": self.activo,
            "objetivo": self.objetivo if self.activo else "",
            "giros": self.giros,
            "aceleracion": round(self.aceleracion, 2),
            "vel_objetivo_deg_s": round(self.vel_objetivo_deg_s, 1),
            "objetivo_actual": self.objetivo_actual if self.activo else "",
            "firmware_activo": self.firmware_activo if self.activo else False,
        }

    def _bucle(self, datos: Path, ojos: Ojos, barrido_inicial: bool = False) -> None:
        conf = camara_ip.leer(datos)
        hx = _hx(conf)
        hy = -1 if conf.get("invertir_vertical") else 1
        usar_pred = conf.get("prediccion_movimiento", True) is not False
        usar_rostros = _es_persona(self.objetivo) and conf.get("priorizar_rostros", True) is not False and rostros_mod.disponible()
        m = esp_mod.espacio(datos, altura_camara_m=float(conf.get("altura_camara_m") or 1.8))
        predictor = esp_mod.PredictorMovimiento(m)
        lector = mov.LectorStream(conf, ancho=640, alto=360, color=True)
        self._lector = lector
        lector.iniciar()
        servo = mov.ServoPTZ(conf)
        detector_rostros = rostros_mod.DetectorRostros() if usar_rostros else None
        if usar_rostros:
            rostros_mod.precalentar()
        eventos_hw = mov.EscuchaEventosCamera(conf, predictor.registrar_alerta_hw) if usar_pred else None

        g_lock = threading.Lock()
        g_state: dict[str, object] = {"seq": 0, "visto": False, "gx": 0.0, "gy": 0.0, "desc": "", "jpg": b"", "t_foto": 0.0}
        no_antes_de = [time.monotonic() + 0.6 if (barrido_inicial and usar_rostros) else 0.0]
        ultimo_rostro_t = [0.0]

        def _hilo_vision() -> None:
            # Si YuNet ya sigue el rostro a 15 Hz, evita despertar a Gemma hasta que falte rostro >2.5 s
            ultimo_eval = time.monotonic()
            while not self._alto.is_set() and time.time() < self.hasta:
                ahora = time.monotonic()
                if ahora < no_antes_de[0] or (usar_rostros and ahora - ultimo_rostro_t[0] < 2.5):
                    self._alto.wait(0.22)
                    continue
                if ahora - ultimo_eval < (1.6 if usar_rostros else 1.0):
                    self._alto.wait(0.2)
                    continue
                ult = lector.ultimo()
                if ult is None:
                    self._alto.wait(0.2)
                    continue
                _, rgb_img, t_foto_g = ult
                try:
                    buf = io.BytesIO()
                    img_v = rgb_img.resize((416, 234), Image.Resampling.BILINEAR) if rgb_img.width > 416 else rgb_img
                    img_v.save(buf, format="JPEG", quality=76)
                    jpg = buf.getvalue()
                    visto_g, gx_g, gy_g, desc_g = _leer(
                        ojos.ver(base64.b64encode(jpg).decode("ascii"), _PREGUNTA % self.objetivo)
                    )
                    ultimo_eval = time.monotonic()
                    with g_lock:
                        g_state["seq"] = int(g_state["seq"]) + 1
                        g_state["visto"] = visto_g
                        g_state["gx"] = gx_g
                        g_state["gy"] = gy_g
                        g_state["desc"] = desc_g
                        g_state["jpg"] = jpg
                        g_state["t_foto"] = t_foto_g
                except Exception:  # noqa: BLE001 - un fallo de visión no tumba el bucle
                    self._alto.wait(2.5)

        vis_thread = threading.Thread(target=_hilo_vision, name="camara-gemma-vision", daemon=True)
        vis_thread.start()

        seq = 0
        g_proc = 0
        prev_gray: Image.Image | None = None
        prev_t = time.monotonic()
        perdido, lado, vueltas = 0, 1, 0
        t_visto_gemma = 0.0
        t_visto_rostro = 0.0
        en_barrido_360 = bool(barrido_inicial and usar_rostros)
        barrido_dir = 1
        barrido_deg = 0.0
        banda_baja = False
        cal_guardado = int(m.cal.get("muestras", 0))
        ultimo_disco = time.monotonic()

        if en_barrido_360 and m.latitud > 20.0:
            mov.ir_a_angulos(datos, conf, m.acimut, -8.0)

        try:
            while not self._alto.is_set() and time.time() < self.hasta:
                try:
                    item = lector.esperar_cuadro(seq, timeout=1.5)
                    if item is None:
                        servo.comandar(0.0, 0.0)
                        predictor.paso_sin_deteccion()
                        continue
                    seq, rgb_img, t_curr = item
                    curr_gray = rgb_img.convert("L").resize((224, 126), Image.Resampling.BILINEAR).filter(ImageFilter.BoxBlur(1))
                    dt = max(0.01, min(0.5, t_curr - prev_t))
                    prev_t = t_curr

                    vx_act, vy_act = servo.vx_activo, servo.vy_activo
                    m.integrar_movimiento(vx_act, vy_act, dt, guardar_disco=False)
                    det, pred_norm, _ = esp_mod.procesar_cuadro_optico(m, predictor, prev_gray, curr_gray, vx_act, vy_act, dt)
                    prev_gray = curr_gray
                    self.firmware_activo = predictor.firmware_activo

                    umbral_rostro = 0.44 if (en_barrido_360 or abs(vx_act) >= 0.65) else 0.55
                    rostro = detector_rostros.detectar(
                        rgb_img, pred_norm=None if en_barrido_360 else pred_norm, min_score=umbral_rostro
                    ) if detector_rostros else None

                    if en_barrido_360:
                        if rostro is not None:
                            # ¡Rostro detectado en pleno giro rápido 360°! Interrumpe de inmediato y engancha.
                            en_barrido_360 = False
                            barrido_deg = 0.0
                            perdido = 0
                            t_visto_rostro = t_curr
                            ultimo_rostro_t[0] = time.monotonic()
                            self.objetivo_actual = "rostro"
                            self.giros += 1
                            predictor.reiniciar()
                            predictor.actualizar_deteccion(
                                float(rostro["cx"]), float(rostro["cy"]), t_curr,
                                confianza=1.45 * float(rostro["score"]),
                                distancia_m=float(rostro["dist_m"]),
                                etiqueta="rostro",
                            )
                            vx_init, vy_init = predictor.calcular_comando(
                                t_curr, usar_prediccion=usar_pred, modo_rostro=True
                            )
                            servo.comandar(vx_init, vy_init)
                            self.aceleracion = predictor.aceleracion_factor
                            no_antes_de[0] = time.monotonic() + 0.35
                            continue
                        else:
                            self.objetivo_actual = "barrido_360"
                            barrido_deg += abs(vx_act) * float(m.cal["vel_pan_deg_s"]) * dt
                            if barrido_deg >= 325.0:
                                barrido_deg = 0.0
                                barrido_dir = -barrido_dir
                                banda_baja = not banda_baja
                            lat_obj = -34.0 if banda_baja else -8.0
                            err_lat_b = lat_obj - m.latitud
                            vy_b = (-0.65 if err_lat_b < 0 else 0.65) if abs(err_lat_b) > 5.0 else 0.0
                            servo.comandar(0.88 * barrido_dir, vy_b)
                            self.aceleracion = 1.0
                            self.vel_objetivo_deg_s = 0.0
                            no_antes_de[0] = time.monotonic() + 0.5
                            if t_curr - ultimo_disco >= 2.5:
                                m.guardar()
                                ultimo_disco = t_curr
                            continue

                    if rostro is not None:
                        perdido = 0
                        t_visto_rostro = t_curr
                        ultimo_rostro_t[0] = time.monotonic()
                        self.objetivo_actual = "rostro"
                        predictor.actualizar_deteccion(
                            float(rostro["cx"]), float(rostro["cy"]), t_curr,
                            confianza=1.4 * float(rostro["score"]),
                            distancia_m=float(rostro["dist_m"]),
                            etiqueta="rostro",
                        )

                    with g_lock:
                        g_seq = int(g_state["seq"])
                        g_visto = bool(g_state["visto"])
                        gx = float(g_state["gx"])
                        gy = float(g_state["gy"])
                        desc = str(g_state["desc"])
                        jpg_g = bytes(g_state["jpg"])
                        t_foto_g = float(g_state["t_foto"]) or t_curr

                    if g_seq != g_proc:
                        g_proc = g_seq
                        self.ultimo = desc
                        vueltas += 1
                        if g_visto:
                            perdido = 0
                            t_visto_gemma = t_curr
                            if vueltas % 5 == 1 and jpg_g:
                                recordar_en_fondo(datos, ojos, jpg_g, desc)
                            # Si el detector de rostros ya está centrado en la cara, conserva su precisión exacta
                            if rostro is None:
                                if det is not None and (gx == 0.0 or det[0] * gx >= -0.08):
                                    predictor.actualizar_deteccion(
                                        det[0], det[1], t_curr, confianza=max(0.9, det[2]),
                                        distancia_m=det[3], etiqueta="rostro" if usar_rostros else self.objetivo[:40],
                                    )
                                else:
                                    predictor.actualizar_deteccion(
                                        gx * 0.26, -gy * 0.22, t_foto_g, confianza=0.75,
                                        distancia_m=m.distancia_m, etiqueta="rostro" if usar_rostros else self.objetivo[:40],
                                    )
                        elif rostro is None and (t_curr - t_visto_rostro) >= 1.5:
                            perdido += 1
                            if perdido >= 2 or det is None:
                                predictor.reiniciar()
                                servo.comandar(0.0, 0.0)
                                time.sleep(0.18)
                                # Nivelar solo si apunta al techo; al perder enfrente busca primero en el punto ciego inferior (-30°).
                                if re.search(r"\btecho\b", desc, re.I) and m.latitud > 18.0:
                                    mov._girar(conf, 0.0, -0.60 * hy, 0.60)
                                    self.giros += 1
                                elif perdido == 2:
                                    if m.latitud > 16.0:
                                        mov.ir_a_angulos(datos, conf, m.acimut, -8.0)
                                    elif m.latitud > -20.0:
                                        mov.ir_a_angulos(datos, conf, m.acimut, -30.0)
                                    self.giros += 1
                                elif perdido == 3:
                                    mejores = parecidos(datos, ojos, self.objetivo, cuantos=1)
                                    if mejores and mejores[0][0] > 0.2:
                                        _ir_a_recuerdo(datos, conf, mejores[0][1])
                                        self.giros += 1
                                elif perdido >= 4:
                                    if usar_rostros:
                                        # Inicia giro rápido continuo 360° que se interrumpe al detectar un rostro
                                        en_barrido_360 = True
                                        barrido_deg = 0.0
                                        barrido_dir = lado
                                        lado = -lado
                                    else:
                                        mov._girar(conf, 0.6 * lado * hx, 0.0, 0.75)
                                        self.giros += 1
                                        if perdido % 4 == 0:
                                            lado = -lado
                                no_antes_de[0] = time.monotonic() + 0.5
                                prev_gray = None
                                continue
                    elif rostro is None:
                        if usar_pred and perdido == 0 and det is not None and (
                            (t_curr - t_visto_rostro) <= 2.2 or (t_curr - t_visto_gemma) <= 8.5
                        ):
                            # Si la cara giró brevemente o entre revisiones de Gemma, anticipa con el flujo óptico cercano
                            if pred_norm is None or ((det[0] - pred_norm[0]) ** 2 + (det[1] - pred_norm[1]) ** 2) ** 0.5 < 0.36:
                                predictor.actualizar_deteccion(
                                    det[0], det[1], t_curr, confianza=det[2],
                                    distancia_m=det[3], etiqueta="rostro" if usar_rostros else self.objetivo[:40],
                                )
                            else:
                                predictor.paso_sin_deteccion(t_curr)
                        else:
                            predictor.paso_sin_deteccion(t_curr)

                    en_espera_perdido = perdido > 0 and (t_curr - max(t_visto_rostro, t_visto_gemma)) > 1.3
                    if en_espera_perdido:
                        servo.comandar(0.0, 0.0)
                        self.aceleracion = 1.0
                        self.vel_objetivo_deg_s = 0.0
                    else:
                        vx_cmd, vy_cmd = predictor.calcular_comando(
                            t_curr, usar_prediccion=usar_pred, modo_rostro=usar_rostros
                        )
                        servo.comandar(vx_cmd, vy_cmd)
                        self.aceleracion = predictor.aceleracion_factor
                        self.vel_objetivo_deg_s = (
                            (predictor.pan_k.vel ** 2 + predictor.tilt_k.vel ** 2) ** 0.5 if predictor.activo else 0.0
                        )
                        if vx_cmd != 0.0 or vy_cmd != 0.0:
                            self.giros += 1

                    if t_curr - ultimo_disco >= 2.5:
                        m.guardar()
                        if int(m.cal.get("muestras", 0)) - cal_guardado >= 25:
                            esp_mod.guardar_calibracion(datos, m.cal)
                            cal_guardado = int(m.cal.get("muestras", 0))
                        ultimo_disco = t_curr
                except Exception:  # noqa: BLE001 - un fallo puntual de cuadro o red no tumba el seguimiento
                    servo.comandar(0.0, 0.0)
                    self._alto.wait(1.0)
        finally:
            self._alto.set()
            if eventos_hw:
                eventos_hw.detener()
            if detector_rostros:
                detector_rostros.cerrar()
            servo.parar()
            lector.detener()
            self._lector = None
            vis_thread.join(timeout=0.05)
            self.aceleracion = 1.0
            self.vel_objetivo_deg_s = 0.0
            self.objetivo_actual = ""
            self.firmware_activo = False
            m.guardar()
            esp_mod.guardar_calibracion(datos, m.cal)


SEGUIR_OBJETIVO = SeguirObjetivo()
