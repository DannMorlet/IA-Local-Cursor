"""Secuencias cortas de navegación. Sólo el hilo de mantenimiento accede al disco."""
import hashlib
import json
import os
import queue
import re
import sqlite3
import tempfile
import unicodedata
from pathlib import Path

ROLES = {"izquierda", "derecha", "avanzar", "retroceder", "girar_izquierda", "girar_derecha", "arriba", "abajo"}

def normalizar(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c)).strip()

def carpeta(raiz, tipo, juego):
    clave = hashlib.sha256(normalizar(juego).encode()).hexdigest()[:20]
    return Path(raiz) / tipo / "Videojuegos" / clave

def ensenar(raiz, mensaje):
    m = re.fullmatch(r"correccion:\s*(.{1,80}?)\s+atasco\s*=\s*(.{1,120})", normalizar(mensaje))
    if not m:
        return
    juego, texto = m.groups()
    pasos = [p.strip().replace(" ", "_") for p in texto.rstrip(".").split(",")]
    if not 1 <= len(pasos) <= 4 or any(p not in ROLES for p in pasos):
        return
    base = carpeta(raiz, "Memorias", juego)
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=base, delete=False) as f:
        json.dump(dict(juego=juego, pasos=pasos), f)
    try:
        os.replace(f.name, base / "atasco.json")
    finally:
        Path(f.name).unlink(missing_ok=True)

class Maniobras:
    def __init__(self, raiz, juego, modo, roles):
        self.manual = carpeta(raiz, "Memorias", juego) / "atasco.json"
        self.base = carpeta(raiz, "Autoaprendizaje", juego)
        self.modo = modo
        self.roles = set(roles)
        avance = "avanzar" if "avanzar" in roles else "arriba"
        self.opciones = [(lado, avance) for lado in ("izquierda", "derecha") if {lado, avance} <= self.roles]
        self.cargado = False
        self.resultados = {}
        self.pendientes = queue.SimpleQueue()
        self.preferida = ()
        self.cancelar()
        self.proxima = 0

    def sincronizar(self):
        try:
            pasos = tuple(json.loads(self.manual.read_text("utf8"))["pasos"])
            self.preferida = pasos if 0 < len(pasos) <= 4 and set(pasos) <= ROLES & self.roles else ()
        except (ValueError, KeyError, OSError, TypeError):
            self.preferida = ()
        if self.cargado and self.pendientes.empty():
            return
        self.base.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.base / "movimientos.sqlite")
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS intentos(modo TEXT, pasos TEXT, aciertos INTEGER, total INTEGER, PRIMARY KEY(modo,pasos))")
                while not self.pendientes.empty():
                    pasos, exito = self.pendientes.get()
                    db.execute("INSERT INTO intentos VALUES(?,?,?,1) ON CONFLICT(modo,pasos) DO UPDATE SET total=total+1, aciertos=aciertos+excluded.aciertos",
                               (self.modo, ",".join(pasos), int(exito)))
                self.resultados = {tuple(s.split(",")): (a,n) for s,a,n in db.execute("SELECT pasos,aciertos,total FROM intentos WHERE modo=?", (self.modo,))}
            self.cargado = True
        finally:
            db.close()

    def cancelar(self):
        self.secuencia = ()
        self.indice = 0

    def siguiente(self, ahora, atasco):
        if not self.secuencia and atasco and ahora >= self.proxima:
            def valor(p):
                a, n = self.resultados.get(p, (0,0))
                return 1 if not n else (a+1)/(n+2)
            self.secuencia = self.preferida or max(self.opciones, key=valor, default=())
        if self.indice < len(self.secuencia):
            paso = self.secuencia[self.indice]
            self.indice += 1
            return paso

    def observar(self, ahora, movimiento):
        if self.secuencia and self.indice == len(self.secuencia):
            self.pendientes.put((self.secuencia, movimiento))
            self.cancelar()
            self.proxima = ahora + 2
