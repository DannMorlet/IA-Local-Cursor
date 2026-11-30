"""Mapa 360° del cuarto con la cámara Steren: barrido en 3 alturas + panorama + plano visto desde arriba.

- La cámara recorre todo su giro (tope izquierdo → derecho, en zigzag por 3 alturas) y guarda cada foto.
- `unir_panorama.py` (Python del venv, con numpy) las une en un panorama que se ve en /app/camara-3d como vista 360°.
- Gemma (visión) nombra los objetos de cada sector y se dibuja un plano visto desde arriba con las fotos alrededor
  de la cámara. EmbeddingGemma 2 guarda cada vista en la memoria visual (para «¿dónde viste…?» y búsquedas).
- Es una vista 360° desde el punto donde está la cámara (la cámara solo gira, no se desplaza): no mide distancias reales.
"""
from __future__ import annotations

import base64
import io
import json
import math
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from . import camara_ip
from . import camara_inteligente as ci
from . import camara_movimiento as mov

RAIZ = camara_ip.RAIZ
PY_VENV = RAIZ / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
UNIR = Path(__file__).with_name("unir_panorama.py")

# «mapea todo mi cuarto en 3D», «hazme un panorama 360 de mi cuarto», «genera una imagen de cómo se ve mi cuarto»
PIDE = re.compile(
    r"\b(?:mapea|mapear|mapeame|escanea|escanear|recorre|recorrer|hazme|haz|genera|generame|crea|creame|arma)\b[^.?!]{0,50}?"
    r"\b(?:3d|360|panorama|panoramica|mapa completo|todo (?:mi|el) (?:cuarto|alrededor|recamara|habitacion)|"
    r"imagen de (?:como|lo que) (?:se ve|hay))\b|"
    r"\b(?:cuarto|recamara|habitacion|alrededor)\b[^.?!]{0,30}?\b(?:en 3d|en 360|panorama)\b")

# «dame / muéstrame / abre el mapa 3D», «quiero ver el panorama del cuarto»
VER = re.compile(r"\b(?:dame|damelo|muestrame|muestra|muestralo|abre|abreme|ensename|ver|veo|quiero ver|pon|ponme|ensena|donde esta)\b"
                 r"[^.?!]{0,25}?\b(?:mapa|panorama|vista 360|vista 3d)\b")

_OBJETOS = ("Imagen de una cámara de seguridad dentro de una casa. Escribe SOLO una lista corta (máximo 5) de los objetos o "
            "muebles más grandes que se ven, separados por comas, en español de México. Sin introducción.")


def carpeta_mapas(datos: Path) -> Path:
    return Path(datos) / "camara" / "mapas"


def lista(datos: Path) -> list[dict]:
    salida = []
    for d in sorted(carpeta_mapas(datos).glob("*/resumen.json"), reverse=True):
        try:
            salida.append(json.loads(d.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return salida


def archivo_valido(datos: Path, ident: str, nombre: str) -> Path | None:
    if not re.fullmatch(r"\d{8}-\d{6}", ident or "") or nombre not in ("panorama.jpg", "panorama-chico.jpg", "plano.jpg"):
        return None
    ruta = carpeta_mapas(datos) / ident / nombre
    return ruta if ruta.is_file() else None


class Mapeo:
    def __init__(self) -> None:
        self._hilo: threading.Thread | None = None
        self.estado = {"activo": False, "mensaje": "", "id": ""}

    @property
    def activo(self) -> bool:
        return bool(self._hilo and self._hilo.is_alive())

    def iniciar(self, datos: Path, ojos: ci.Ojos, al_terminar: Callable[[dict], None],
                avisar: Callable[[str], None] = lambda _t: None) -> str:
        if self.activo:
            return "Ya estoy mapeando el cuarto (%s). Te aviso cuando termine." % self.estado.get("mensaje", "")
        falta = camara_ip.estado(datos)
        if falta:
            raise OSError(falta)
        ci.SEGUIR_OBJETIVO.detener()
        mov.SEGUIMIENTO.detener()
        ident = time.strftime("%Y%m%d-%H%M%S")
        self.estado = {"activo": True, "mensaje": "empezando", "id": ident}
        self._hilo = threading.Thread(target=self._trabajo, args=(Path(datos), ojos, ident, al_terminar, avisar),
                                      name="camara-mapa3d", daemon=True)
        self._hilo.start()
        return ("Empecé a mapear todo el cuarto en 360°: la cámara va a recorrer su giro completo en 3 alturas "
                "(unas 30-40 fotos, tarda 3 a 5 minutos). Cuando termine te aviso y abro la vista 3D.")

    def renombrar(self, datos: Path, ojos: ci.Ojos, avisar: Callable[[str], None] = lambda _t: None) -> str:
        """Vuelve a pedirle a Gemma los objetos del último mapa y redibuja el plano (sin mover la cámara)."""
        mapas = lista(datos)
        if not mapas:
            return "No hay mapas para nombrar."
        ident = mapas[0]["id"]
        carpeta = carpeta_mapas(datos) / ident
        fotos = json.loads((carpeta / "fotos.json").read_text(encoding="utf-8"))
        sectores = self._sectores(datos, carpeta, fotos, ojos, avisar)
        self._plano(carpeta, sectores)
        resumen = json.loads((carpeta / "resumen.json").read_text(encoding="utf-8"))
        resumen["sectores"] = [{"angulo": s["angulo"], "objetos": s["objetos"]} for s in sectores]
        (carpeta / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1), encoding="utf-8")
        nombrados = sum(1 for s in sectores if s["objetos"])
        return "Gemma nombró %d de %d sectores del mapa del %s." % (nombrados, len(sectores), resumen.get("fecha"))

    def _paso(self, avisar, texto):
        self.estado["mensaje"] = texto
        avisar("Mapa 3D: " + texto)

    def _trabajo(self, datos, ojos, ident, al_terminar, avisar):
        carpeta = carpeta_mapas(datos) / ident
        resultado = {"ok": False, "id": ident}
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            fotos = self._barrer(datos, carpeta, avisar)
            (carpeta / "fotos.json").write_text(json.dumps(fotos, ensure_ascii=False), encoding="utf-8")
            self._paso(avisar, "uniendo %d fotos en el panorama…" % len(fotos))
            r = subprocess.run([str(PY_VENV), "-I", str(UNIR), str(carpeta)], capture_output=True, timeout=600,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0 or not (carpeta / "panorama.jpg").exists():
                raise OSError("No pude unir el panorama: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
            unido = json.loads(r.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
            self._paso(avisar, "Gemma está nombrando lo que hay en cada lado…")
            sectores = self._sectores(datos, carpeta, fotos, ojos, avisar)
            self._plano(carpeta, sectores)
            resumen = {"id": ident, "fecha": time.strftime("%Y-%m-%d %H:%M"), "fotos": len(fotos),
                       "ancho": unido.get("ancho"), "alto": unido.get("alto"), "confianza": unido.get("confianza"),
                       "sectores": [{"angulo": s["angulo"], "objetos": s["objetos"]} for s in sectores],
                       "panorama": "/app/camara-mapa/%s/panorama-chico.jpg" % ident,
                       "panorama_grande": "/app/camara-mapa/%s/panorama.jpg" % ident,
                       "plano": "/app/camara-mapa/%s/plano.jpg" % ident}
            (carpeta / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1), encoding="utf-8")
            resultado = dict(resumen, ok=True)
        except Exception as exc:  # noqa: BLE001 - se informa a Morlet, no tumba Matick
            resultado["error"] = str(exc)[:300]
        finally:
            self.estado = {"activo": False, "mensaje": "terminado" if resultado.get("ok") else "falló", "id": ident}
            try:
                al_terminar(resultado)
            except Exception:  # noqa: BLE001
                pass

    def _barrer(self, datos, carpeta, avisar) -> list[dict]:
        conf = camara_ip.leer(datos)
        hx = -1 if conf.get("invertir_horizontal") else 1
        hy = -1 if conf.get("invertir_vertical") else 1
        foto = lambda: ci._foto(datos, ligera=False, ancho=1280)  # noqa: E731
        # 1) topes: todo a la izquierda y todo abajo
        self._paso(avisar, "yendo a la esquina izquierda de abajo…")
        anterior = foto()
        for _ in range(10):
            mov._girar(conf, -0.8 * hx, 0, 1.5)
            time.sleep(0.8)
            nueva = foto()
            if ci._parecidas(anterior, nueva):
                break
            anterior = nueva
        for _ in range(5):
            mov._girar(conf, 0, -0.8 * hy, 1.2)
            time.sleep(0.8)
            nueva = foto()
            if ci._parecidas(anterior, nueva):
                break
            anterior = nueva
        mov.POS["pan"], mov.POS["tilt"] = -6.0, -2.0   # referencia: esquina izquierda-abajo
        mov._guardar_pos()
        # 2) zigzag por 3 alturas
        fotos: list[dict] = []
        for fila in range(max(1, min(4, int(conf.get("filas_mapa") or 3)))):   # Configuración → Cámara
            if fila:
                mov._girar(conf, 0, 0.6 * hy, 0.55)
                time.sleep(0.9)
            lado = 1 if fila % 2 == 0 else -1
            jpg = foto()
            orden = 0
            for paso in range(24):
                nombre = "f%d-%02d.jpg" % (fila, orden)
                (carpeta / nombre).write_bytes(jpg)
                snap_m = mov._espacio(datos, conf).snapshot()
                fotos.append({"archivo": nombre, "fila": fila, "orden": orden,
                              "pan": round(mov.POS["pan"], 2), "tilt": round(mov.POS["tilt"], 2),
                              "x": snap_m["x"], "y": snap_m["y"], "z": snap_m["z"],
                              "altitud": snap_m["altitud"], "latitud": snap_m["latitud"], "acimut": snap_m["acimut"]})
                self._paso(avisar, "altura %d de 3, foto %d…" % (fila + 1, orden + 1))
                mov._girar(conf, 0.6 * lado * hx, 0, 0.6)
                time.sleep(0.8)
                siguiente = foto()
                if ci._parecidas(jpg, siguiente):
                    break   # tope del giro
                jpg = siguiente
                orden += 1
        return fotos

    def _sectores(self, datos, carpeta, fotos, ojos, avisar) -> list[dict]:
        """Objetos por sector (fila del medio, una de cada dos fotos) + memoria visual con EmbeddingGemma 2."""
        layout = json.loads((carpeta / "layout.json").read_text(encoding="utf-8"))
        medio = [f for f in fotos if f["fila"] == 1] or [f for f in fotos if f["fila"] == 0]
        ancho = max(1, layout["ancho"]); fw = layout["foto_ancho"]
        cobertura = min(355.0, 95.0 * ancho / max(1, fw))      # campo de visión aprox. 95° por foto
        sectores = []
        for f in medio[::2]:
            x = layout["posiciones"].get(f["archivo"], [0, 0])[0] + fw / 2
            jpg = (carpeta / f["archivo"]).read_bytes()
            try:
                objetos = re.sub(r"[*_`#\n]+", " ", ojos.ver(base64.b64encode(jpg).decode("ascii"), _OBJETOS)).strip()[:160]
            except Exception as exc:  # noqa: BLE001 - sin modelo de visión el plano sale sin nombres
                objetos = ""
                avisar("Mapa 3D: Gemma no pudo ver este sector (%s: %s)" % (type(exc).__name__, str(exc)[:200]))
            ci.recordar(datos, ojos, jpg, objetos)   # memoria visual (EmbeddingGemma 2) con su posición
            sectores.append({"archivo": f["archivo"], "angulo": round(x / ancho * cobertura - cobertura / 2, 1), "objetos": objetos})
            avisar("Mapa 3D: sector %d/%d — %s" % (len(sectores), len(medio[::2]), objetos[:60]))
        return sectores

    def _plano(self, carpeta: Path, sectores: list[dict]) -> None:
        """Plano visto desde arriba: la cámara al centro y lo que ve en cada dirección alrededor."""
        from PIL import Image, ImageDraw, ImageFont
        L = 1600
        img = Image.new("RGB", (L, L), (246, 242, 236))
        d = ImageDraw.Draw(img)
        try:
            fuente = ImageFont.truetype("segoeui.ttf", 26); fuente_b = ImageFont.truetype("segoeuib.ttf", 40)
        except OSError:
            fuente = fuente_b = ImageFont.load_default()
        c = L // 2
        d.ellipse((c - 640, c - 640, c + 640, c + 640), outline=(214, 201, 184), width=4)
        d.ellipse((c - 300, c - 300, c + 300, c + 300), outline=(232, 222, 208), width=2)
        d.text((40, 30), "Mapa del cuarto visto desde la cámara (360°)", font=fuente_b, fill=(43, 38, 32))
        d.text((40, 84), "Cada foto está en la dirección en que la cámara la vio. Arriba = al frente de la cámara.",
               font=fuente, fill=(111, 102, 91))
        for s in sectores:
            ang = math.radians(s["angulo"] - 90)         # 0° = arriba (frente)
            ex, ey = c + 470 * math.cos(ang), c + 470 * math.sin(ang)
            d.line((c, c, ex, ey), fill=(226, 214, 198), width=3)
            try:
                mini = Image.open(carpeta / s["archivo"]).convert("RGB"); mini.thumbnail((250, 160))
                img.paste(mini, (int(ex - mini.width / 2), int(ey - mini.height / 2)))
                d.rectangle((int(ex - mini.width / 2), int(ey - mini.height / 2), int(ex + mini.width / 2), int(ey + mini.height / 2)),
                            outline=(217, 101, 59), width=3)
            except OSError:
                pass
            texto = s["objetos"] or "—"
            lineas, linea = [], ""
            for palabra in texto.split():
                if len(linea) + len(palabra) > 24:
                    lineas.append(linea); linea = ""
                linea = (linea + " " + palabra).strip()
            lineas.append(linea)
            tx, ty = c + 690 * math.cos(ang), c + 690 * math.sin(ang)
            for i, l in enumerate(lineas[:3]):
                w = d.textlength(l, font=fuente)
                d.text((min(L - w - 10, max(10, tx - w / 2)), min(L - 40, max(130, ty - 40 + i * 30))), l, font=fuente, fill=(43, 38, 32))
        d.ellipse((c - 34, c - 34, c + 34, c + 34), fill=(217, 101, 59))
        d.text((c - 18, c - 20), "📹", font=fuente, fill=(255, 255, 255))
        d.text((c - 60, c + 44), "Cámara", font=fuente, fill=(43, 38, 32))
        img.save(carpeta / "plano.jpg", quality=90)


MAPEO = Mapeo()
