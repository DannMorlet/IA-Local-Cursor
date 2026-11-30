"""Voz natural de Mini Clare: voces neuronales en español de México con entonación por frase.

- Motor principal: voces neuronales de Microsoft (Dalia es-MX por defecto), las mismas que usa Edge «Leer en voz alta».
  Necesitan internet: el texto de cada frase se manda a Microsoft para generar el audio.
- Respaldo sin internet: Piper local (es_MX-claude-high), todo en la PC.
- Cada frase se prepara para hablarse (sin markdown, siglas en español, se conservan ¿? ¡! para la entonación)
  y lleva su propia prosodia: las preguntas suben, las exclamaciones van con más energía.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import gpu_ram_tuner

RAIZ = Path(__file__).resolve().parents[3]
VOZ = RAIZ / "Mascotas" / "mini-matick" / "voz"
SCRIPT = VOZ / "servidor_neural.py"
PY_EDGE = VOZ / "venv-neural" / "Scripts" / "python.exe"
PY_PIPER = VOZ / "venv" / "Scripts" / "python.exe"

# id → (nombre, motor, voz del motor, prosodia base (rate, pitch))
VOCES: dict[str, tuple[str, str, str, tuple[int, int]]] = {
    "dalia": ("Dalia · mexicana, natural (recomendada)", "edge", "es-MX-DaliaNeural", (16, 1)),
    "ava": ("Ava · la voz de Copilot (multilingüe)", "edge", "en-US-AvaMultilingualNeural", (14, 0)),
    "paloma": ("Paloma · latina, cálida", "edge", "es-US-PalomaNeural", (14, 0)),
    "jorge": ("Jorge · mexicano", "edge", "es-MX-JorgeNeural", (14, 0)),
    "claude": ("Claude · mexicana sin internet (Piper)", "piper", "es_MX-claude-high.onnx", (12, 0)),
}
PREDETERMINADA = "dalia"

_SIGLAS = {"MCP": "eme ce pe", "NPU": "ene pe u", "GPU": "ge pe u", "CPU": "ce pe u", "VRAM": "ve ram", "RAM": "ram",
           "USB": "u ese be", "PDF": "pe de efe", "API": "a pe i", "URL": "u erre ele", "HTML": "ache te eme ele",
           "JSON": "yéison", "SSD": "ese ese de", "IA": "i a", "PC": "pe ce", "RTX": "erre te equis", "GB": "gigas",
           "MB": "megas", "tok/s": "tokens por segundo", "LM Studio": "ele eme estudio", "OK": "okey", "Ok": "okey",
           "ok": "okey", "Wi-Fi": "wai fai", "WiFi": "wai fai", "etc.": "etcétera", "vs.": "contra", "vs": "contra",
           "EGM": "elefante y pez dorado", "RAG": "rag", "LLM": "ele ele eme"}
_EMOJI = re.compile(r"[☀-➿\U0001F000-\U0001FAFF️‍]")


_LINEA_DECORATIVA = re.compile(r"(?m)^\s*[-=_*~+#/:|.─━═┄┅┈┉·•\s]{3,}\s*$")
_CAJAS_ASCII = re.compile(r"[─━│┃┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓■□▪▫◆◇●○•]+")
_SIMBOLOS_REPETIDOS = re.compile(r"([=_~*+|/\\^<>#@$%`\-:])\1+")


def para_voz(texto: str) -> str:
    """Texto escrito → texto para hablar en español de México, conservando la puntuación que da entonación."""
    t = str(texto or "")
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", " un enlace ", t)
    t = re.sub(r"\b[A-Za-z]:[\\/][^\s,;)]*", " una ruta ", t)
    t = _LINEA_DECORATIVA.sub(" ", t)
    t = _CAJAS_ASCII.sub(" ", t)
    t = _SIMBOLOS_REPETIDOS.sub(" ", t)
    t = re.sub(r"(?<=\d)\s*=\s*(?=\d)", " igual a ", t)          # solo ecuaciones numéricas cortas
    t = re.sub(r"=", " ", t)                                       # nunca leer «igual a» por decoración/claves
    t = _EMOJI.sub(" ", t)
    for k, v in _SIGLAS.items():
        t = re.sub(r"(?<![\w])" + re.escape(k) + r"(?![\w])", v, t)
    t = re.sub(r"(\d)\s*%", r"\1 por ciento", t).replace("&", " y ")
    t = re.sub(r"(?m)^\s*(?:[-•*+]|\d+[.)])\s+", "", t)           # viñetas y listas numeradas
    t = re.sub(r"(?m)^\s*#+\s*", "", t)                           # títulos
    t = re.sub(r"[*_~>|#^{}<>\\\[\]]+", " ", t)
    t = re.sub(r"\.{3,}", "…", t)
    t = re.sub(r"\s*[—–]\s*", ", ", t)
    t = re.sub(r":\s*\n", ": ", t)
    t = re.sub(r"([^.!?…:;,\s])\s*\n+\s*", r"\1. ", t)             # salto de línea sin punto → pausa de frase
    t = re.sub(r"\s*\n+\s*", " ", t)
    t = re.sub(r"\s+([.,;:!?…])", r"\1", t)
    t = re.sub(r"([.,;:]){2,}", r"\1", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip(" ,;")


_FRASE = re.compile(r"[^.!?…]+(?:[.!?…]+[\"'”»)]*|$)")


def frases(texto: str, maximo: int = 260) -> list[str]:
    """Divide en frases (para que Clare empiece a hablar en cuanto la primera está lista); junta las muy cortas."""
    if maximo < 1:
        raise ValueError("El máximo de una frase debe ser positivo.")
    t = para_voz(texto)
    out: list[str] = []
    for m in _FRASE.finditer(t):
        f = m.group(0).strip()
        if not f:
            continue
        while len(f) > maximo:                                     # frase enorme: se corta en la última coma
            corte = max(f.rfind(", ", 0, maximo), f.rfind("; ", 0, maximo))
            corte = corte if corte > 60 else f.rfind(" ", 0, maximo)
            if corte < 0:
                corte = maximo - 1                                # una palabra larga también debe avanzar
            out.append(f[: corte + 1].strip())
            f = f[corte + 1:].strip()
        if out and len(out[-1]) < 28 and not out[-1].rstrip(" \"'”»)").endswith(("?", "!")) and len(out[-1]) + len(f) < maximo:
            out[-1] = out[-1] + " " + f
        else:
            out.append(f)
    return out


def prosodia(frase: str, base: tuple[int, int]) -> tuple[str, str]:
    """Entonación mexicana por frase: preguntas suben al final, exclamaciones con más energía, explicaciones largas más pausadas."""
    rate, pitch = base
    f = frase.rstrip(" \"'”»)")
    if f.endswith("?"):
        pitch += 4
        rate += 1
    elif f.endswith("!"):
        pitch += 6
        rate += 5
    elif len(f) > 170:
        rate -= 2
    if re.match(r"^(?:¡?(?:órale|ándale|híjole|qué padre|va|sale|listo|claro|ay|oye|mira))\b", f, re.I):
        pitch += 3                                                 # muletillas mexicanas al inicio: tono más vivo
    return "%+d%%" % rate, "%+dHz" % pitch


class VozCancelada(RuntimeError):
    """La síntesis se detuvo por petición del consumidor, sin intentar otro motor."""


class _Trabajador:
    """Proceso generador persistente (una conexión de Python por motor; así cada frase sale rápido)."""

    def __init__(self, motor: str):
        self.motor = motor
        self.p: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.salida: queue.Queue = queue.Queue()
        self.n = 0

    def _python(self) -> Path:
        return PY_EDGE if self.motor == "edge" else PY_PIPER

    def disponible(self) -> bool:
        return self._python().is_file() and SCRIPT.is_file() and (self.motor != "piper" or all(
            (VOZ / nombre).is_file() for nombre in ("es_MX-claude-high.onnx", "es_MX-claude-high.onnx.json")))

    def _esperar(self, fin: float, cancelacion: threading.Event) -> dict[str, Any]:
        while True:
            if cancelacion.is_set():
                raise VozCancelada("Síntesis de voz cancelada.")
            restante = fin - time.monotonic()
            if restante <= 0:
                raise TimeoutError("El generador de voz agotó el tiempo de espera.")
            try:
                return self.salida.get(timeout=min(0.1, restante))
            except queue.Empty:
                pass

    def _iniciar(self, fin: float, cancelacion: threading.Event) -> None:
        if self.p and self.p.poll() is None:
            return
        self.salida = queue.Queue()
        # Cada motor tiene su propio venv; no heredar rutas del Python principal de Matick.
        entorno = dict(os.environ)
        gpu_ram_tuner.configurar_cache_dram_nvme(RAIZ, entorno)
        for clave in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE"):
            entorno.pop(clave, None)
        self.p = subprocess.Popen([str(self._python()), "-X", "utf8", str(SCRIPT), self.motor], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                  env=entorno,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        sal, p = self.salida, self.p

        def leer() -> None:
            for linea in p.stdout:  # type: ignore[union-attr]
                try:
                    sal.put(json.loads(linea))
                except ValueError:
                    pass
            sal.put({"murio": True})
        threading.Thread(target=leer, daemon=True).start()
        primero = self._esperar(fin, cancelacion)                  # {"listo": true}: Piper tarda en cargar
        if not primero.get("listo"):
            raise RuntimeError("El generador de voz %s no arrancó." % self.motor)

    def generar(self, texto: str, voz: str, rate: str, pitch: str, salida: Path, espera: float = 25,
                cancelacion: threading.Event | None = None) -> None:
        cancelacion = cancelacion if cancelacion is not None else threading.Event()
        fin = time.monotonic() + espera
        while not self.lock.acquire(timeout=0.1):
            if cancelacion.is_set():
                raise VozCancelada("Síntesis de voz cancelada.")
            if time.monotonic() >= fin:
                raise TimeoutError("El generador de voz sigue ocupado.")
        try:
            if cancelacion.is_set():
                raise VozCancelada("Síntesis de voz cancelada.")
            try:
                self._generar(texto, voz, rate, pitch, salida, fin, cancelacion)
            except Exception:
                # Una respuesta tardía no debe contaminar la siguiente petición ni escribir su caché.
                self._cerrar()
                raise
        finally:
            self.lock.release()

    def _generar(self, texto: str, voz: str, rate: str, pitch: str, salida: Path, fin: float,
                 cancelacion: threading.Event) -> None:
            self._iniciar(fin, cancelacion)
            self.n += 1
            orden = {"id": self.n, "texto": texto, "voz": voz, "rate": rate, "pitch": pitch, "salida": str(salida),
                     "espera": max(0.1, fin - time.monotonic())}
            self.p.stdin.write(json.dumps(orden, ensure_ascii=False) + "\n")  # type: ignore[union-attr]
            self.p.stdin.flush()  # type: ignore[union-attr]
            while True:
                r = self._esperar(fin, cancelacion)
                if r.get("murio"):
                    self.p = None
                    raise RuntimeError("El generador de voz se cerró.")
                if r.get("id") == self.n:
                    if not r.get("ok"):
                        raise RuntimeError(r.get("error") or "No se generó audio.")
                    return

    def cerrar(self) -> None:
        with self.lock:
            self._cerrar()

    def _cerrar(self) -> None:
        if self.p and self.p.poll() is None:
            try:
                self.p.kill()
                self.p.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
        if self.p:
            for flujo in (self.p.stdin, self.p.stdout):
                if flujo:
                    flujo.close()
        self.p = None


class VozNeural:
    def __init__(self, data_root: Path):
        self.cache = Path(data_root) / "voz-cache"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.trabajadores = {"edge": _Trabajador("edge"), "piper": _Trabajador("piper")}
        self.sin_internet_hasta = 0.0                               # tras un fallo de red, usa Piper un rato sin esperar
        self._lock_cancelacion = threading.Lock()
        self._cancelacion = threading.Event()

    def cancelar(self) -> None:
        """Cancela las solicitudes actuales y en cola; permite síntesis nuevas después.

        El consumidor debe llamar este método al detener la voz; detener la reproducción
        en el navegador por sí solo no cancela una petición HTTP del servidor.
        """
        with self._lock_cancelacion:
            self._cancelacion.set()
            self._cancelacion = threading.Event()

    def voces(self) -> dict[str, Any]:
        lista = [{"id": i, "nombre": n, "motor": m, "en_linea": m == "edge", "disponible": self.trabajadores[m].disponible()}
                 for i, (n, m, _v, _b) in VOCES.items()]
        return {"voces": lista, "predeterminada": PREDETERMINADA,
                "nota": "Las voces en línea (Dalia, Ava, Paloma, Jorge) mandan cada frase a Microsoft para generar el audio; "
                        "sin internet, Mini Clare usa Claude (Piper) dentro de tu PC."}

    def _limpiar_cache(self) -> None:
        archivos = sorted(self.cache.glob("*.*"), key=lambda p: p.stat().st_mtime)
        for p in archivos[:-400]:
            try:
                p.unlink()
            except OSError:
                pass

    def sintetizar(self, texto: str, voz: str = "") -> tuple[bytes, str, str]:
        """Una frase → (audio, tipo MIME, voz realmente usada)."""
        frase = para_voz(texto)[:600]
        if not frase or not re.search(r"\w", frase):
            raise ValueError("No hay texto para decir.")
        with self._lock_cancelacion:
            cancelacion = self._cancelacion
        vid = voz if voz in VOCES else PREDETERMINADA
        orden = [vid]
        if VOCES[vid][1] == "edge":
            orden.append("claude")                                  # respaldo sin internet
        if VOCES[vid][1] == "edge" and time.time() < self.sin_internet_hasta:
            orden = ["claude"]
        ultimo = ""
        for v in orden:
            if cancelacion.is_set():
                raise VozCancelada("Síntesis de voz cancelada.")
            nombre, motor, voz_motor, base = VOCES[v]
            t = self.trabajadores[motor]
            if not t.disponible():
                ultimo = "%s no está instalada" % nombre
                continue
            rate, pitch = prosodia(frase, base)
            ext, mime = (".mp3", "audio/mpeg") if motor == "edge" else (".wav", "audio/wav")
            clave = hashlib.sha256(("%s|%s|%s|%s" % (voz_motor, rate, pitch, frase)).encode("utf-8")).hexdigest()[:32]
            ruta = self.cache / (clave + ext)
            if ruta.exists() and ruta.stat().st_size > 200:
                ruta.touch()
                return ruta.read_bytes(), mime, v
            try:
                t.generar(frase, voz_motor, rate, pitch, ruta, espera=20 if motor == "edge" else 40,
                          cancelacion=cancelacion)
                if cancelacion.is_set():
                    raise VozCancelada("Síntesis de voz cancelada.")
                if motor == "edge":
                    self.sin_internet_hasta = 0.0
                self._limpiar_cache()
                return ruta.read_bytes(), mime, v
            except VozCancelada:
                ruta.unlink(missing_ok=True)
                raise
            except Exception as e:  # noqa: BLE001
                ultimo = str(e)[:200]
                if motor == "edge":
                    self.sin_internet_hasta = time.time() + 90
                try:
                    ruta.unlink()
                except OSError:
                    pass
        raise RuntimeError("No pude generar la voz: " + ultimo)

    def cerrar(self) -> None:
        self.cancelar()
        for t in self.trabajadores.values():
            t.cerrar()
