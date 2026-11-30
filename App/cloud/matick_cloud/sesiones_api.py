"""Sesiones por API (2026-11-24): cada petición que llega de fuera (Muse, Discord, Morlet Reloj, Mini Clare, API externa,
Objetivos…) se guarda como una conversación nueva dentro del proyecto de esa API («API · Discord», «API · Muse»…),
para abrirla desde la barra lateral de Trabajo como cualquier otro chat.

Se alimenta de los mismos eventos que la vista «Mascota / API» (envivo._guardar_externo) y trabaja en un hilo aparte:
nunca frena ni rompe una respuesta. Lleva en memoria el estado de cada sesión (trabajando / listo / error) para que la
barra lateral muestre el indicador que parpadea mientras Matick trabaja.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from typing import Any

_PREFIJO = "API · "
_INSTRUCCIONES = ("Proyecto automático de Matick: aquí se guarda cada petición que llega por %s como una sesión propia, "
                  "con lo que se pidió, los pasos que hizo Matick y su respuesta.")


def proyecto_de(origen: str) -> str:
    """Nombre del proyecto para un origen de la vista «Mascota / API»."""
    o = (origen or "").strip()
    n = o.lower()
    if n.startswith("muse"):
        return "Muse"
    if n.startswith("discord"):
        return "Discord"
    if "mini clare" in n:
        return "Mini Clare (Morlet Reloj)" if n.startswith("api externa") or "reloj" in n else "Mini Clare (Mascota)"
    if n.startswith(("matick reloj", "morlet reloj")):
        return "Morlet Reloj"
    if n.startswith("objetivo"):
        return "Objetivos"
    if n.startswith("api externa"):
        resto = o.split("·", 1)[1].strip() if "·" in o else ""
        return resto or "API externa"
    partes = [p.strip() for p in o.split("·") if p.strip()]
    if partes and partes[0] in ("Matick (app)", "Matick") and len(partes) > 1:
        return partes[1][:60]
    return (partes[0] if partes else "Otra")[:60]


class SesionesAPI:
    def __init__(self, convs: Any, tasks: Any) -> None:
        self.convs = convs
        self.tasks = tasks
        self._cola: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=5000)
        self._lock = threading.Lock()
        self._sesiones: dict[str, dict[str, Any]] = {}   # cid -> {estado, t, proyecto, mensajes, proceso, titulo, modo}
        self._proyectos: dict[str, int] = {}
        self.version = 0
        threading.Thread(target=self._trabajar, name="MatickSesionesAPI", daemon=True).start()

    # ---------------------------------------------------------------- entrada (desde envivo, sin bloquear)
    def evento(self, fila: dict[str, Any]) -> None:
        if not fila.get("sid") or fila.get("tipo") in ("audio", "audio_error"):
            return
        try:
            self._cola.put_nowait(dict(fila))
        except queue.Full:
            pass

    # ---------------------------------------------------------------- estado para la barra lateral
    def estado(self) -> dict[str, Any]:
        ahora = time.time()
        with self._lock:
            sesiones = {cid: {"estado": s["estado"], "t": s["t"], "proyecto_id": s.get("proyecto_id")}
                        for cid, s in self._sesiones.items() if s["estado"] == "trabajando" or ahora - s["t"] < 1800}
            return {"version": self.version, "sesiones": sesiones}

    # ---------------------------------------------------------------- hilo
    def _trabajar(self) -> None:
        while True:
            fila = self._cola.get()
            try:
                self._procesar(fila)
            except Exception:  # noqa: BLE001 - una sesión mal formada no detiene a las demás
                pass

    def _proyecto_id(self, nombre: str) -> int | None:
        titulo = (_PREFIJO + nombre)[:120]
        if titulo in self._proyectos and self.convs.proyecto_existe(self._proyectos[titulo]):
            return self._proyectos[titulo]
        for pid, p in self.convs._proyectos().items():   # noqa: SLF001 - mismo paquete
            if p.get("titulo") == titulo:
                self._proyectos[titulo] = pid
                return pid
        nuevo = self.tasks.create(titulo, (_INSTRUCCIONES % nombre)[:2000])
        pid = int(nuevo["id"])
        try:
            self.convs.proyecto(pid, instrucciones=_INSTRUCCIONES % nombre)
        except Exception:  # noqa: BLE001
            pass
        self._proyectos[titulo] = pid
        return pid

    def _procesar(self, fila: dict[str, Any]) -> None:
        sid = re.sub(r"[^A-Za-z0-9_-]", "", str(fila.get("sid") or ""))[:56]
        if not sid:
            return
        cid = "api-" + sid
        tipo = fila.get("tipo")
        texto = str(fila.get("texto") or "").strip()
        origen = str(fila.get("origen") or "")
        with self._lock:
            s = self._sesiones.get(cid)
        if s is None:
            if tipo not in ("inicio_solicitud", "peticion"):
                return   # eventos sueltos de una solicitud que empezó antes de reiniciar Matick
            nombre = proyecto_de(origen)
            s = {"estado": "trabajando", "t": time.time(), "proyecto": nombre, "proyecto_id": self._proyecto_id(nombre),
                 "mensajes": [], "proceso": [], "titulo": "", "modo": "trabajo" if "trabajo" in origen.lower() or nombre == "Muse" else "chat",
                 "origen": origen}
            with self._lock:
                self._sesiones[cid] = s
        cambio = True
        if tipo == "inicio_solicitud":
            s["estado"] = "trabajando"
        elif tipo == "peticion":
            limpio = re.sub(r"^Petición recibida(?: \([^)]*\))?:\s*", "", texto)
            if limpio:
                s["mensajes"].append({"role": "user", "content": limpio})
                if not s["titulo"]:
                    s["titulo"] = re.sub(r"\s+", " ", limpio)[:60]
            s["estado"] = "trabajando"
        elif tipo in ("herramienta", "aviso"):
            s["proceso"] = (s["proceso"] + [{"tipo": "herramienta" if tipo == "herramienta" else "nota", "texto": texto[:1200]}])[-60:]
            cambio = len(s["proceso"]) % 5 == 1   # no reescribe la base en cada paso
        elif tipo == "respuesta":
            if texto:
                msg = {"role": "assistant", "content": texto}
                if s["proceso"]:
                    msg["proceso"] = list(s["proceso"])
                s["mensajes"].append(msg)
                s["proceso"] = []
            s["estado"] = "listo"
        elif tipo == "error":
            s["proceso"].append({"tipo": "error", "texto": texto[:1200], "ok": False})
            s["estado"] = "error"
        elif tipo == "fin_solicitud":
            if s["estado"] == "trabajando":
                s["estado"] = "listo"
            if s["proceso"] and not any(m["role"] == "assistant" for m in s["mensajes"][-1:]):
                s["mensajes"].append({"role": "assistant", "content": "(Matick terminó sin respuesta de texto: revisa los pasos.)",
                                      "proceso": list(s["proceso"])})
                s["proceso"] = []
        s["t"] = time.time()
        with self._lock:
            self.version += 1
        if cambio and s["mensajes"]:
            nombre_origen = s["origen"].split("·")[0].strip() or s["proyecto"]
            titulo = s["titulo"] or ("Sesión de " + nombre_origen)
            # El proyecto solo se fija la primera vez: si Morlet mueve la sesión a otro proyecto, se respeta.
            self.convs.guardar(cid, titulo, s["mensajes"], proyecto_id=s["proyecto_id"] if not s.get("guardada") else "sin-cambio",
                               modo=s["modo"])
            s["guardada"] = True
        if len(self._sesiones) > 400:   # memoria acotada: se olvidan las sesiones terminadas hace más de un día
            limite = time.time() - 86400
            with self._lock:
                for k in [k for k, v in self._sesiones.items() if v["estado"] != "trabajando" and v["t"] < limite]:
                    self._sesiones.pop(k, None)
