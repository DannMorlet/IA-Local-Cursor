"""Detección de gestos en tiempo real, mapa evolutivo personalizado e inteligencia emocional proactiva.

Analiza los cuadros vivos de la Cámara Web (Principal) usando:
1) YuNet ONNX en CPU (~6 ms, 0 VRAM) con landmarks faciales normalizados (boca, comisuras,
   nariz, inclinación lateral de cabeza) para detectar estabilidad y cambios reales sin molestar a la GPU.
2) Embedding Gemma 2 Visión (si está disponible) para comparar cada expresión contra el mapa
   vectorial de gestos aprendidos de Morlet en `datos\\camara\\mapa-gestos.json`.
3) El modelo con visión cargado (cuando el usuario no está en medio de una generación) para
   identificar gestos nuevos con precisión y conversar con tacto, carisma, consideración y humor actual.

Privacidad: nunca guarda fotos JPEG del rostro ni contraseñas en el mapa; solo guarda rasgos
numéricos, etiquetas descriptivas y las confirmaciones textuales de Morlet.
"""
from __future__ import annotations

import base64
import io
import json
import math
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from . import camara_rostros, camara_webcam

# Rasgos geométricos usados para comparar posturas y expresiones independientemente de la distancia.
_GEO_CLAVES = ("boca_ancho", "boca_nariz", "nariz_caida", "asimetria", "roll_deg", "aspecto")
_GEO_ESCALAS = {
    "boca_ancho": 0.14,
    "boca_nariz": 0.12,
    "nariz_caida": 0.12,
    "asimetria": 0.08,
    "roll_deg": 10.0,
    "aspecto": 0.14,
}

CATEGORIAS_VALIDAS = {
    "alegre", "concentrado", "triste", "pensativo", "sorprendido", "cansado", "neutral", "otro",
}

ESTADOS_SENSIBLES = {"triste", "cansado"}

_FALLBACK_PREGUNTAS: dict[str, tuple[str, list[str]]] = {
    "triste": (
        "Te veo algo triste o pensativo ahorita, ¿está todo bien? Aquí ando por si quieres platicar o distraerte un rato.",
        ["Todo bien, solo pensativo", "Tuve un día pesado", "Vamos a distraernos"],
    ),
    "cansado": (
        "Se te nota un poco cansado, Morlet. ¿Todo bien o ya hace falta un respiro y agüita?",
        ["Solo cansado, sigo", "Necesito un respiro", "Pon música para despertar"],
    ),
    "concentrado": (
        "Te veo súper concentrado 👀, nivel protagonista resolviendo el misterio del universo. ¿Seguimos sin interrumpir o necesitas ayuda?",
        ["Sigo concentrado", "Ayúdame con algo", "Tírame un chiste rápido"],
    ),
    "alegre": (
        "¡Órale! Te veo muy alegre, ¿se puede saber por qué esa sonrisa? Hasta parece que compiló todo a la primera como en TikTok 😂",
        ["¡Pasó algo bueno!", "Vi algo chistoso", "Solo de buen humor"],
    ),
    "sorprendido": (
        "¡Esa cara de sorpresa qué! 👀 Se ve como escena de plot twist viral. ¿Qué viste o qué pasó?",
        ["¡Mira esto!", "Nada grave, solo sorpresa", "Luego te cuento"],
    ),
    "pensativo": (
        "Te veo bien pensativo con esa expresión, como calculando la jugada maestra 🤔. ¿En qué andas pensando?",
        ["Analizando un proyecto", "Solo pensando cosas", "A ver, ayúdame a decidir"],
    ),
}


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    if na <= 1e-9 or nb <= 1e-9:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def _norm_vec(v: list[float]) -> list[float]:
    n = sum(x * x for x in v) ** 0.5
    if n <= 1e-9:
        return v
    return [round(float(x / n), 6) for x in v]


def distancia_geo(g1: dict[str, Any] | None, g2: dict[str, Any] | None) -> float:
    """Distancia normalizada entre dos firmas geométricas faciales de YuNet."""
    if not isinstance(g1, dict) or not isinstance(g2, dict):
        return 9.9
    total = 0.0
    usados = 0
    for k in _GEO_CLAVES:
        v1 = g1.get(k)
        v2 = g2.get(k)
        if isinstance(v1, (int, float)) and isinstance(v2, (int, float)):
            escala = _GEO_ESCALAS[k]
            total += ((float(v1) - float(v2)) / escala) ** 2
            usados += 1
    if not usados:
        return 9.9
    return round((total / usados) ** 0.5, 4)


def _slug(texto: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (texto or "").lower()).strip("_")
    return s[:42] or "gesto"


def extraer_rostro_y_recorte(jpg_bytes: bytes) -> dict[str, Any] | None:
    """Detecta el rostro principal y devuelve su firma geométrica + recorte JPEG base64 en RAM."""
    if not jpg_bytes or not camara_rostros.disponible():
        return None
    try:
        im = Image.open(io.BytesIO(jpg_bytes)).convert("RGB")
    except OSError:
        return None
    rostro = camara_rostros.DetectorRostros().detectar(im, min_score=0.52)
    if not rostro or "geo" not in rostro or "bbox" not in rostro:
        return None
    w, h = im.size
    x1, y1, x2, y2 = [float(v) for v in rostro["bbox"]]
    bw = max(0.05, x2 - x1)
    bh = max(0.05, y2 - y1)
    # Margen para captar cejas, mentón, inclinación y manos cerca de la cara.
    px1 = max(0, int((x1 - 0.30 * bw) * w))
    py1 = max(0, int((y1 - 0.25 * bh) * h))
    px2 = min(w, int((x2 + 0.30 * bw) * w))
    py2 = min(h, int((y2 + 0.35 * bh) * h))
    if (px2 - px1) < 24 or (py2 - py1) < 24:
        crop = im
    else:
        crop = im.crop((px1, py1, px2, py2))
    if max(crop.size) > 384:
        crop.thumbnail((384, 384), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=85)
    return {
        "rostro": rostro,
        "geo": dict(rostro["geo"]),
        "dist_m": float(rostro.get("dist_m", 1.0)),
        "crop_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
    }


def heuristica_geo(geo: dict[str, Any], previo: dict[str, Any] | None = None) -> tuple[str, str]:
    """Estimación de respaldo muy ligera cuando aún no se consulta el VLM."""
    ba = float(geo.get("boca_ancho", 0.72))
    bn = float(geo.get("boca_nariz", 0.56))
    roll = abs(float(geo.get("roll_deg", 0.0)))
    nc = float(geo.get("nariz_caida", 0.62))
    if ba >= 0.88 and bn <= 0.56:
        return "alegre", "Sonrisa amplia"
    if roll >= 13.0:
        return "pensativo", "Cabeza ladeada pensativa"
    if previo:
        p_ba = float(previo.get("boca_ancho", ba))
        p_nc = float(previo.get("nariz_caida", nc))
        if (ba - p_ba) >= 0.14:
            return "alegre", "Sonrisa espontánea"
        if (nc - p_nc) >= 0.14 and ba < 0.74:
            return "triste", "Cabeza baja y expresión seria"
    return "neutral", "Expresión atenta normal"


class MapaGestos:
    """Almacén persistente en JSON de los gestos aprendidos de Morlet y sus significados."""

    def __init__(self, datos: Path) -> None:
        self.datos = Path(datos)
        self.ruta = self.datos / "camara" / "mapa-gestos.json"
        self._lock = threading.Lock()
        self._estado = self._cargar()

    def _vacio(self) -> dict[str, Any]:
        return {
            "version": 1,
            "gestos": {},
            "historial": [],
            "ultimo_estado": {},
            "pendiente": None,
        }

    def _cargar(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.ruta.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("gestos"), dict):
                base = self._vacio()
                base.update(raw)
                return base
        except (OSError, ValueError):
            pass
        return self._vacio()

    def _guardar(self) -> None:
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._estado, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.ruta)

    def buscar_coincidencia(
        self,
        geo: dict[str, Any],
        vec: list[float] | None = None,
    ) -> tuple[str | None, float]:
        """Busca el gesto más parecido en el mapa. Regresa (gesto_id, score 0..1) o (None, 0)."""
        with self._lock:
            gestos = self._estado.get("gestos", {})
            mejor_id: str | None = None
            mejor_score = 0.0
            for gid, info in gestos.items():
                d_geo = distancia_geo(geo, info.get("perfil_geo"))
                score_geo = max(0.0, 1.0 - (d_geo / 1.45))
                info_vec = info.get("vec")
                if vec and isinstance(info_vec, list) and len(info_vec) == len(vec):
                    sim_v = max(0.0, _cosine(vec, info_vec))
                    score = 0.65 * sim_v + 0.35 * score_geo
                else:
                    score = score_geo
                if score > mejor_score:
                    mejor_score = score
                    mejor_id = gid
            if mejor_id is not None and mejor_score >= 0.72:
                return mejor_id, round(mejor_score, 4)
            return None, round(mejor_score, 4)

    def registrar_observacion(
        self,
        categoria: str,
        etiqueta: str,
        descripcion: str,
        geo: dict[str, Any],
        vec: list[float] | None = None,
        coincide_con: str = "",
        forzar_nuevo: bool = False,
    ) -> dict[str, Any]:
        """Registra o actualiza un gesto en el mapa evolutivo. Devuelve ficha con `es_nuevo`."""
        ahora = time.time()
        cat = categoria.strip().lower()
        if cat not in CATEGORIAS_VALIDAS:
            cat = "otro"
        etiq = (etiqueta or cat).strip()[:80]
        desc = (descripcion or etiq).strip()[:220]

        with self._lock:
            gestos = self._estado.setdefault("gestos", {})
            match_id: str | None = None
            score_match = 0.0
            if coincide_con and coincide_con in gestos and not forzar_nuevo:
                match_id = coincide_con
                score_match = 0.90
            elif not forzar_nuevo:
                # Reutiliza solo si coincide bien y es compatible en categoría (o categoría 'otro').
                candidato, sc = self._buscar_unlocked(geo, vec)
                if candidato and sc >= 0.78:
                    cand_cat = gestos[candidato].get("categoria", "")
                    if cand_cat == cat or cat in ("otro", "neutral") or cand_cat in ("otro",):
                        match_id, score_match = candidato, sc

            es_nuevo = match_id is None
            if es_nuevo:
                base_slug = _slug(etiq)
                gid = base_slug
                suf = 2
                while gid in gestos:
                    gid = f"{base_slug}_{suf}"
                    suf += 1
                if len(gestos) >= 64:
                    # Conserva los más frecuentes / recientes eliminando el menos usado (nunca el último)
                    victima = min(
                        gestos.keys(),
                        key=lambda k: (int(gestos[k].get("veces", 1)), float(gestos[k].get("ultima_vez", 0.0))),
                    )
                    del gestos[victima]
                gestos[gid] = {
                    "id": gid,
                    "etiqueta": etiq,
                    "categoria": cat,
                    "descripcion": desc,
                    "perfil_geo": {k: float(geo[k]) for k in _GEO_CLAVES if isinstance(geo.get(k), (int, float))},
                    "vec": _norm_vec(vec) if vec else None,
                    "veces": 1,
                    "primera_vez": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "ultima_vez": ahora,
                    "ejemplos_morlet": [],
                }
            else:
                gid = match_id  # type: ignore[assignment]
                reg = gestos[gid]
                reg["veces"] = int(reg.get("veces", 0)) + 1
                reg["ultima_vez"] = ahora
                if desc and len(desc) >= len(str(reg.get("descripcion", ""))):
                    reg["descripcion"] = desc
                # Promedio móvil exponencial para adaptarse gradualmente al rostro e iluminación reales.
                pg = reg.setdefault("perfil_geo", {})
                alpha = 0.25
                for k in _GEO_CLAVES:
                    if isinstance(geo.get(k), (int, float)):
                        prev_val = float(pg.get(k, geo[k]))
                        pg[k] = round((1.0 - alpha) * prev_val + alpha * float(geo[k]), 4)
                if vec:
                    prev_vec = reg.get("vec")
                    if isinstance(prev_vec, list) and len(prev_vec) == len(vec):
                        mezcla = [(1.0 - alpha) * a + alpha * b for a, b in zip(prev_vec, vec)]
                        reg["vec"] = _norm_vec(mezcla)
                    else:
                        reg["vec"] = _norm_vec(vec)

            ficha = {
                "gesto_id": gid,
                "etiqueta": gestos[gid]["etiqueta"],
                "categoria": gestos[gid]["categoria"],
                "descripcion": gestos[gid]["descripcion"],
                "veces": gestos[gid]["veces"],
                "es_nuevo": es_nuevo,
                "score": score_match,
                "ts": ahora,
                "ejemplos_morlet": list(gestos[gid].get("ejemplos_morlet", []))[-3:],
            }
            self._estado["ultimo_estado"] = {k: v for k, v in ficha.items() if k != "ejemplos_morlet"}
            hist = self._estado.setdefault("historial", [])
            if not hist or hist[-1].get("gesto_id") != gid or (ahora - float(hist[-1].get("ts", 0.0))) >= 25.0:
                hist.append({
                    "ts": ahora,
                    "gesto_id": gid,
                    "etiqueta": ficha["etiqueta"],
                    "categoria": ficha["categoria"],
                    "es_nuevo": es_nuevo,
                })
                if len(hist) > 40:
                    del hist[:-40]
            self._guardar()
            return ficha

    def _buscar_unlocked(self, geo: dict[str, Any], vec: list[float] | None) -> tuple[str | None, float]:
        gestos = self._estado.get("gestos", {})
        mejor_id: str | None = None
        mejor_score = 0.0
        for gid, info in gestos.items():
            d_geo = distancia_geo(geo, info.get("perfil_geo"))
            score_geo = max(0.0, 1.0 - (d_geo / 1.45))
            info_vec = info.get("vec")
            if vec and isinstance(info_vec, list) and len(info_vec) == len(vec):
                sim_v = max(0.0, _cosine(vec, info_vec))
                score = 0.65 * sim_v + 0.35 * score_geo
            else:
                score = score_geo
            if score > mejor_score:
                mejor_score = score
                mejor_id = gid
        return mejor_id, round(mejor_score, 4)

    def marcar_pregunta_pendiente(self, ficha: dict[str, Any], pregunta: str) -> None:
        with self._lock:
            self._estado["pendiente"] = {
                "ts": time.time(),
                "gesto_id": ficha["gesto_id"],
                "etiqueta": ficha["etiqueta"],
                "categoria": ficha["categoria"],
                "pregunta": pregunta[:300],
            }
            self._guardar()

    def registrar_respuesta_usuario(self, texto_usuario: str) -> dict[str, Any] | None:
        """Si había una pregunta proactiva reciente (< 5 min), aprende la respuesta de Morlet en ese gesto."""
        texto = re.sub(r"\s+", " ", (texto_usuario or "")).strip()
        if not texto or len(texto) < 2:
            return None
        with self._lock:
            pend = self._estado.get("pendiente")
            if not isinstance(pend, dict):
                return None
            if (time.time() - float(pend.get("ts", 0.0))) > 300.0:
                self._estado["pendiente"] = None
                self._guardar()
                return None
            gid = pend.get("gesto_id")
            self._estado["pendiente"] = None
            reg = self._estado.get("gestos", {}).get(gid)
            if not reg:
                self._guardar()
                return None
            ej = reg.setdefault("ejemplos_morlet", [])
            ej.append({"ts": time.time(), "texto": texto[:220]})
            if len(ej) > 6:
                del ej[:-6]
            # Si Morlet corrige explícitamente cómo se sentía («no estaba triste, estaba concentrado»), aprende al instante.
            norm = texto.lower()
            if re.search(r"\bno\s+(?:estoy|estaba)\s+triste\b.*\bconcentrad", norm):
                reg["categoria"] = "concentrado"
                reg["etiqueta"] = "Concentración seria (corregida)"
            elif re.search(r"\bno\s+(?:estoy|estaba)\s+enojad|\bno\s+es\s+enojo\b", norm) and "pensando" in norm:
                reg["categoria"] = "pensativo"
            self._guardar()
            return {"gesto_id": gid, "etiqueta": reg["etiqueta"], "aprendido": texto[:180]}

    def catalogo_breve(self) -> list[dict[str, str]]:
        with self._lock:
            out = []
            for gid, g in sorted(
                self._estado.get("gestos", {}).items(),
                key=lambda kv: float(kv[1].get("ultima_vez", 0.0)),
                reverse=True,
            )[:12]:
                out.append({
                    "id": gid,
                    "etiqueta": str(g.get("etiqueta", "")),
                    "categoria": str(g.get("categoria", "")),
                })
            return out

    def resumen(self) -> dict[str, Any]:
        with self._lock:
            gestos = self._estado.get("gestos", {})
            top = sorted(
                gestos.values(),
                key=lambda g: (int(g.get("veces", 0)), float(g.get("ultima_vez", 0.0))),
                reverse=True,
            )[:6]
            return {
                "total_gestos": len(gestos),
                "ultimo_estado": dict(self._estado.get("ultimo_estado") or {}),
                "frecuentes": [
                    {
                        "id": g["id"],
                        "etiqueta": g["etiqueta"],
                        "categoria": g["categoria"],
                        "veces": g["veces"],
                        "ejemplos_morlet": [e.get("texto", "") for e in (g.get("ejemplos_morlet") or [])[-2:]],
                    }
                    for g in top
                ],
                "ruta_mapa": str(self.ruta),
            }


def contexto_chat(datos: Path) -> str:
    """Resumen compacto de estado emocional solo si la webcam está activa y vio una expresión reciente."""
    if not camara_webcam.activa(datos):
        return ""
    res = MapaGestos(datos).resumen()
    ult = res.get("ultimo_estado") or {}
    if not ult:
        return ""
    edad = max(0, int(time.time() - float(ult.get("ts", 0.0))))
    if edad > 90:
        return ""
    total = int(res.get("total_gestos") or 0)
    partes = ["[Inteligencia emocional y Mapa de Gestos de Morlet]"]
    partes.append(
        f"Expresión detectada hace {edad}s en la webcam: «{ult.get('etiqueta', '')}» "
        f"(categoría: {ult.get('categoria', 'neutral')}, vista {ult.get('veces', 1)} veces en el mapa)."
    )
    if total:
        conocidos = ", ".join(
            f"{g['etiqueta']} ({g['veces']}×)"
            + (f" [{g['ejemplos_morlet'][-1]}]" if g["ejemplos_morlet"] else "")
            for g in res.get("frecuentes", [])[:4]
        )
        partes.append(f"Mapa personal ({total} gestos aprendidos): {conocidos}.")
    cat = str(ult.get("categoria", "neutral"))
    if cat in ESTADOS_SENSIBLES:
        partes.append("Tono sugerido: prioriza tacto, consideración y empatía genuina; evita chistes forzados.")
    else:
        partes.append(
            "Tono sugerido: carismático, considerado y con humor cercano/actual "
            "(puedes comparar con un meme o tendencia tipo TikTok si encaja natural y alegre)."
        )
    return "\n".join(partes)


def _extraer_json(texto: str) -> dict[str, Any] | None:
    if not texto:
        return None
    limpio = texto.strip()
    m = re.search(r"\{[\s\S]*\}", limpio)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


class MonitorGestos:
    """Hilo ligero que observa continuamente la Cámara Web Principal, arma el mapa de gestos
    y lanza preguntas proactivas con tacto, carisma y humor cuando nota un gesto nuevo o cambio de ánimo."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._stop = threading.Event()
        self._ultimo_geo: dict[str, Any] | None = None
        self._ultimo_eval_ts = 0.0
        self._ultima_pregunta_ts = 0.0
        self._ultima_cat_preguntada = ""
        self._geo_estable: list[dict[str, Any]] = []
        self._en_pausa = False
        self.cooldown_pregunta_s = 150.0
        self._mapa_cache: dict[str, MapaGestos] = {}

    def mapa(self, datos: Path) -> MapaGestos:
        clave = str(Path(datos).resolve())
        with self._lock:
            if clave not in self._mapa_cache:
                self._mapa_cache[clave] = MapaGestos(Path(datos))
            return self._mapa_cache[clave]

    def iniciar(
        self,
        datos_fn: Callable[[], Path],
        analizar_vlm_fn: Callable[[str, list[dict[str, str]]], dict[str, Any] | None] | None = None,
        redactar_pregunta_fn: Callable[[dict[str, Any], dict[str, Any]], tuple[str, list[str]] | None] | None = None,
        embed_fn: Callable[[str], list[float] | None] | None = None,
        on_pregunta_fn: Callable[[str, list[str], dict[str, Any]], None] | None = None,
        on_mapa_nuevo_fn: Callable[[dict[str, Any], int], None] | None = None,
        busy_fn: Callable[[], bool] | None = None,
    ) -> None:
        with self._lock:
            if self._hilo and self._hilo.is_alive():
                return
            self._stop.clear()
            self._hilo = threading.Thread(
                target=self._bucle,
                args=(
                    datos_fn, analizar_vlm_fn, redactar_pregunta_fn,
                    embed_fn, on_pregunta_fn, on_mapa_nuevo_fn, busy_fn,
                ),
                name="matick-monitor-gestos",
                daemon=True,
            )
            self._hilo.start()

    def detener(self) -> None:
        self._stop.set()

    def _debe_preguntar(self, ficha: dict[str, Any], ahora: float) -> bool:
        cat = str(ficha.get("categoria", "neutral"))
        es_nuevo = bool(ficha.get("es_nuevo"))
        if cat == "neutral" and not es_nuevo:
            return False
        # Evita preguntar si ya preguntó hace muy poco, incluso por otro gesto leve.
        if (ahora - self._ultima_pregunta_ts) < self.cooldown_pregunta_s:
            return False
        # Si es el primer 'neutral' al arrancar (aun marcado como nuevo al sembrar el mapa), no interrumpir.
        if es_nuevo and cat == "neutral" and int(ficha.get("veces", 1)) <= 1 and re.search(r"normal|neutr|serio|atent", ficha["etiqueta"], re.I):
            return False
        return True

    def procesar_cuadro(
        self,
        datos: Path,
        jpg_bytes: bytes,
        analizar_vlm_fn: Callable[[str, list[dict[str, str]]], dict[str, Any] | None] | None = None,
        redactar_pregunta_fn: Callable[[dict[str, Any], dict[str, Any]], tuple[str, list[str]] | None] | None = None,
        embed_fn: Callable[[str], list[float] | None] | None = None,
        on_pregunta_fn: Callable[[str, list[str], dict[str, Any]], None] | None = None,
        on_mapa_nuevo_fn: Callable[[dict[str, Any], int], None] | None = None,
        forzar_eval: bool = False,
    ) -> dict[str, Any] | None:
        """Evalúa un cuadro JPEG de webcam y actualiza el mapa de gestos / pregunta proactiva."""
        info = extraer_rostro_y_recorte(jpg_bytes)
        if not info:
            self._geo_estable.clear()
            return None
        geo = info["geo"]
        ahora = time.time()
        self._geo_estable.append(geo)
        if len(self._geo_estable) > 3:
            del self._geo_estable[:-3]

        # Exige al menos 2 cuadros coherentes (~3 s) antes de reaccionar para filtrar parpadeos/movimientos rápidos.
        if not forzar_eval:
            if len(self._geo_estable) < 2:
                return None
            if distancia_geo(self._geo_estable[-1], self._geo_estable[-2]) > 0.72:
                return None

        delta_ultimo = distancia_geo(geo, self._ultimo_geo)
        tiempo_desde_eval = ahora - self._ultimo_eval_ts
        if not forzar_eval and self._ultimo_geo is not None and delta_ultimo < 0.48 and tiempo_desde_eval < 120.0:
            return None

        mapa = self.mapa(datos)
        vec = embed_fn(info["crop_b64"]) if embed_fn else None
        match_id, score = mapa.buscar_coincidencia(geo, vec=vec)

        cat = ""
        etiq = ""
        desc = ""
        coincide = match_id or ""
        forzar_nuevo = False

        # Consulta al modelo visual solo cuando no hay match fuerte o hubo un cambio facial claro (no en bucle constante).
        necesita_vlm = bool(
            analizar_vlm_fn
            and (match_id is None or delta_ultimo >= 0.50 or tiempo_desde_eval >= 180.0 or forzar_eval)
        )
        if necesita_vlm and analizar_vlm_fn is not None:
            parsed = analizar_vlm_fn(info["crop_b64"], mapa.catalogo_breve())
            if isinstance(parsed, dict):
                cat = str(parsed.get("categoria") or "").strip().lower()
                etiq = str(parsed.get("etiqueta") or "").strip()
                desc = str(parsed.get("descripcion") or "").strip()
                cand = str(parsed.get("coincide_con") or "").strip()
                if cand:
                    coincide = cand
                elif parsed.get("es_gesto_nuevo") is True and score < 0.92:
                    forzar_nuevo = True
                    coincide = ""

        if not cat or not etiq:
            if match_id:
                res_cat = next((c["categoria"] for c in mapa.catalogo_breve() if c["id"] == match_id), "neutral")
                res_eti = next((c["etiqueta"] for c in mapa.catalogo_breve() if c["id"] == match_id), "Gesto conocido")
                cat, etiq, desc = res_cat, res_eti, res_eti
            else:
                cat, etiq = heuristica_geo(geo, previo=self._ultimo_geo)
                desc = etiq

        ficha = mapa.registrar_observacion(
            categoria=cat,
            etiqueta=etiq,
            descripcion=desc,
            geo=geo,
            vec=vec,
            coincide_con=coincide,
            forzar_nuevo=forzar_nuevo,
        )
        self._ultimo_geo = dict(geo)
        self._ultimo_eval_ts = ahora

        if ficha.get("es_nuevo") and on_mapa_nuevo_fn:
            try:
                on_mapa_nuevo_fn(ficha, mapa.resumen()["total_gestos"])
            except Exception:  # noqa: BLE001
                pass

        if self._debe_preguntar(ficha, ahora):
            pregunta_tupla = None
            if redactar_pregunta_fn:
                try:
                    pregunta_tupla = redactar_pregunta_fn(ficha, mapa.resumen())
                except Exception:  # noqa: BLE001
                    pregunta_tupla = None
            if not pregunta_tupla:
                pregunta_tupla = construir_pregunta_fallback(ficha)
            texto_p, opciones_p = pregunta_tupla
            if texto_p:
                self._ultima_pregunta_ts = ahora
                self._ultima_cat_preguntada = str(ficha["categoria"])
                mapa.marcar_pregunta_pendiente(ficha, texto_p)
                if on_pregunta_fn:
                    try:
                        on_pregunta_fn(texto_p, opciones_p, ficha)
                    except Exception:  # noqa: BLE001
                        pass
                ficha["pregunta_emitida"] = texto_p
        return ficha

    def _bucle(
        self,
        datos_fn: Callable[[], Path],
        analizar_vlm_fn,
        redactar_pregunta_fn,
        embed_fn,
        on_pregunta_fn,
        on_mapa_nuevo_fn,
        busy_fn,
    ) -> None:
        while not self._stop.is_set():
            try:
                datos = datos_fn()
                if not camara_webcam.activa(datos) or not camara_webcam.VIVO.en_uso():
                    time.sleep(1.5)
                    continue
                if busy_fn and busy_fn():
                    time.sleep(1.0)
                    continue
                jpg = camara_webcam.VIVO.ultimo_cuadro(max_edad=1.5)
                if jpg:
                    self.procesar_cuadro(
                        datos,
                        jpg,
                        analizar_vlm_fn=analizar_vlm_fn,
                        redactar_pregunta_fn=redactar_pregunta_fn,
                        embed_fn=embed_fn,
                        on_pregunta_fn=on_pregunta_fn,
                        on_mapa_nuevo_fn=on_mapa_nuevo_fn,
                    )
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(timeout=4.5)


def construir_pregunta_fallback(ficha: dict[str, Any]) -> tuple[str, list[str]]:
    cat = str(ficha.get("categoria", "neutral"))
    etiq = str(ficha.get("etiqueta", "")).strip()
    if ficha.get("es_nuevo") and cat not in ESTADOS_SENSIBLES:
        return (
            f"Oye, ese gesto no lo tenía en mi mapa de ti 👀 (lo registré como «{etiq}»). ¿Qué significa esa cara ahorita?",
            ["Concentración total", "Pensando algo bueno", "Puro cotorreo / meme"],
        )
    if cat in _FALLBACK_PREGUNTAS:
        return _FALLBACK_PREGUNTAS[cat]
    return (
        f"Veo que traes expresión de «{etiq}», ¿todo bien por ahí?",
        ["Todo bien", "Te cuento qué pasó", "Seguimos chambeando"],
    )


def parsear_analisis_vlm(texto: str) -> dict[str, Any] | None:
    obj = _extraer_json(texto)
    if not obj:
        return None
    cat = str(obj.get("categoria", "")).strip().lower()
    if cat not in CATEGORIAS_VALIDAS:
        cat = "otro"
    return {
        "categoria": cat,
        "etiqueta": str(obj.get("etiqueta", cat)).strip()[:80],
        "descripcion": str(obj.get("descripcion", "")).strip()[:220],
        "es_gesto_nuevo": bool(obj.get("es_gesto_nuevo")),
        "coincide_con": str(obj.get("coincide_con", "")).strip()[:60],
    }


def parsear_pregunta_vlm(texto: str) -> tuple[str, list[str]] | None:
    raw = (texto or "").strip()
    if not raw:
        return None
    opciones: list[str] = []
    lineas = []
    _meta_rx = re.compile(r"^(?:esperar\s+la\s+siguiente|mantener\s+la\s+actitud|seguir\s+atent[oa]|atender\s+a\s+mi\s+lord)\b", re.I)
    for ln in raw.splitlines():
        m = re.match(r"^\s*opciones\s*:\s*(.+)$", ln, re.IGNORECASE)
        if m:
            opciones = [
                o.strip(" *`")[:45]
                for o in m.group(1).split("|")
                if o.strip(" *`") and not _meta_rx.search(o.strip(" *`"))
            ][:4]
            continue
        lineas.append(ln)
    cuerpo = re.sub(r"\s+", " ", " ".join(lineas)).strip()[:280]
    if not cuerpo:
        return None
    if not opciones:
        opciones = ["Todo bien", "Te cuento qué pasó", "Luego platicamos"]
    return cuerpo, opciones


MONITOR = MonitorGestos()
