"""Capacidades extendidas del conector personal de Muse (Meta) en Matick Studio LM.

Centraliza de forma segura, auditable y persistente:
- Permisos y candados de Muse (datos/configuracion/muse-connector.json; solo modificables desde Matick local).
- Bitácora persistente de todo lo que Muse revisa o cambia (datos/muse/bitacora.jsonl).
- Avisos pendientes para Muse (datos/muse/avisos.json) + vigilante en segundo plano
  (GPU >= 85 °C, PDF listo/fallido, juego atorado/duda, modelo caído, objetivo listo, descargas HF).
- Canal bidireccional en tiempo real a través de la Mini-Clare flotante (mensajes en escritorio +
  conversación interactiva voz/texto/botones con Muse como Asistente de PC).
- Recepción segura de archivos enviados desde WhatsApp/Muse hacia la PC (base64, binario o URL HTTPS).
- Control de energía (apagar/reiniciar/suspender) con doble candado: nunca a media tarea y
  confirmación obligatoria de Morlet en pantalla por Mini-Clare.
- Acceso a la webcam con interruptor independiente (apagado por defecto).
"""
from __future__ import annotations

import base64
import ctypes
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import adjuntos as adjuntos_mod
from . import api_externa
from . import camara_webcam
from . import envivo

_SECRETO_RE = re.compile(
    r"[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{20,}"
    r"|(?:sk|pk|rk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{16,}"
    r"|(?i:bearer)\s+[A-Za-z0-9_\-.~+/=]{12,}"
    r"|matick-(?:muse-)?[0-9a-f]{24,}"
    r"| [A-Za-z0-9_\-]{40,} "
)

_EXT_BLOQUEADAS = frozenset({
    ".exe", ".msi", ".msp", ".bat", ".cmd", ".com", ".scr", ".pif",
    ".vbs", ".vbe", ".hta", ".lnk", ".dll", ".sys", ".cpl", ".reg",
})

_SALIR_ASISTENTE_RE = re.compile(
    r"\b(?:termina(?:r)?\s+(?:con\s+)?muse|salir\s+de\s+muse|desconecta(?:r)?\s+(?:a\s+)?muse|"
    r"cierra\s+(?:a\s+|el\s+enlace\s+con\s+)?muse|vuelve\s+(?:a|con)\s+matick|"
    r"ya\s+no\s+hables\s+con\s+muse|apaga\s+(?:a\s+)?muse)\b",
    re.IGNORECASE,
)

_CFG_LOCK = threading.Lock()
_BITACORA_LOCK = threading.Lock()
_AVISOS_LOCK = threading.Lock()
_ENERGIA_LOCK = threading.Lock()

MAX_BITACORA = 1000
MAX_AVISOS = 200
MAX_SUBIDA_BYTES = 50 * 1024 * 1024
ENERGIA_TTL_S = 120.0
GPU_TEMP_ALERTA_C = 85

_PERMISOS_DEFECTO: dict[str, bool] = {
    "trabajo_completo": False,
    "permitir_escritorio": True,
    "permitir_objetivos": False,
    "permitir_energia": True,
    "permitir_webcam": False,
}


def ocultar(texto: Any, tope: int = 1200) -> str:
    """Sanea cualquier token/clave potencial antes de guardar en bitácora o responder a Muse."""
    limpio = _SECRETO_RE.sub("[oculto]", str(texto or ""))
    return limpio if len(limpio) <= tope else limpio[:tope] + "…"


def _ahora_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _hora_corta() -> str:
    return time.strftime("%H:%M:%S")


def _escribir_json(ruta: Path, datos: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(f"{ruta.suffix}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for intento in range(5):
        try:
            os.replace(tmp, ruta)
            return
        except PermissionError:
            if intento == 4:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.02)


# ================================================================== Permisos / candados
def _ruta_config(root: Path) -> Path:
    return Path(root) / "datos" / "configuracion" / "muse-connector.json"


def leer_config(root: Path) -> dict[str, Any]:
    """Lee datos/configuracion/muse-connector.json con defaults seguros para cada candado."""
    ruta = _ruta_config(root)
    with _CFG_LOCK:
        crudo: dict[str, Any] = {}
        try:
            d = json.loads(ruta.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                crudo = d
        except (OSError, ValueError):
            pass
    salida = dict(crudo)
    for k, defecto in _PERMISOS_DEFECTO.items():
        salida[k] = crudo[k] is True if k in crudo else defecto
    return salida


def leer_permisos(root: Path) -> dict[str, bool]:
    cfg = leer_config(root)
    return {k: bool(cfg.get(k)) for k in _PERMISOS_DEFECTO}


def guardar_permisos(root: Path, cambios: dict[str, Any]) -> dict[str, Any]:
    """Actualiza solo los candados booleanos de Muse (uso exclusivo de Matick local)."""
    if not isinstance(cambios, dict):
        raise ValueError("Se esperaba un objeto JSON con los permisos.")
    invalidas = set(cambios) - set(_PERMISOS_DEFECTO)
    if invalidas:
        raise ValueError("Permisos no reconocidos: " + ", ".join(sorted(invalidas)))
    ruta = _ruta_config(root)
    with _CFG_LOCK:
        actual: dict[str, Any] = {}
        try:
            d = json.loads(ruta.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                actual = d
        except (OSError, ValueError):
            pass
        for k, v in cambios.items():
            if type(v) is not bool:
                raise ValueError(f"{k} debe ser verdadero o falso.")
            actual[k] = v
        _escribir_json(ruta, actual)
    return {k: bool(actual.get(k, defecto)) for k, defecto in _PERMISOS_DEFECTO.items()}


# ================================================================== 1. Bitácora de Muse
def _ruta_bitacora(root: Path) -> Path:
    return Path(root) / "datos" / "muse" / "bitacora.jsonl"


def registrar_bitacora(
    root: Path,
    metodo: str,
    ruta: str,
    categoria: str,
    resumen: str,
    *,
    estado: int = 200,
    es_cambio: bool = False,
    detalle: str = "",
) -> dict[str, Any]:
    """Agrega un evento auditable de Muse a datos/muse/bitacora.jsonl."""
    entrada = {
        "id": secrets.token_hex(6),
        "ts": round(time.time(), 3),
        "hora": _ahora_str(),
        "metodo": str(metodo or "GET").upper()[:10],
        "ruta": str(ruta or "")[:120],
        "categoria": str(categoria or "general")[:32],
        "es_cambio": bool(es_cambio),
        "estado": int(estado),
        "resumen": ocultar(resumen, 320),
        "detalle": ocultar(detalle, 600) if detalle else "",
    }
    archivo = _ruta_bitacora(root)
    linea = json.dumps(entrada, ensure_ascii=False) + "\n"
    with _BITACORA_LOCK:
        try:
            archivo.parent.mkdir(parents=True, exist_ok=True)
            with archivo.open("a", encoding="utf-8") as fh:
                fh.write(linea)
            # Rotar cuando supere el doble del tope para mantener lecturas instantáneas.
            if archivo.stat().st_size > 450_000:
                lineas = archivo.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_BITACORA:]
                tmp = archivo.with_suffix(".tmp")
                tmp.write_text("\n".join(lineas) + "\n", encoding="utf-8")
                os.replace(tmp, archivo)
        except OSError:
            pass
    return entrada


def leer_bitacora(
    root: Path,
    *,
    limite: int = 100,
    categoria: str = "",
    solo_cambios: bool = False,
) -> dict[str, Any]:
    """Devuelve las entradas más recientes de la bitácora de Muse (más nueva primero)."""
    limite = max(1, min(500, int(limite or 100)))
    cat = str(categoria or "").strip().lower()
    archivo = _ruta_bitacora(root)
    with _BITACORA_LOCK:
        try:
            lineas = archivo.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lineas = []
    entradas: list[dict[str, Any]] = []
    categorias: set[str] = set()
    for linea in reversed(lineas):
        if not linea.strip():
            continue
        try:
            item = json.loads(linea)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        c = str(item.get("categoria") or "general").lower()
        categorias.add(c)
        if cat and c != cat:
            continue
        if solo_cambios and not item.get("es_cambio"):
            continue
        entradas.append(item)
        if len(entradas) >= limite:
            break
    return {
        "items": entradas,
        "total": len(lineas),
        "categorias": sorted(categorias),
    }


def limpiar_bitacora(root: Path) -> dict[str, Any]:
    archivo = _ruta_bitacora(root)
    with _BITACORA_LOCK:
        try:
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_text("", encoding="utf-8")
        except OSError:
            pass
    return {"ok": True, "total": 0}


# ================================================================== 2. Avisos pendientes
def _ruta_avisos(root: Path) -> Path:
    return Path(root) / "datos" / "muse" / "avisos.json"


_DEDUP_TS: dict[str, float] = {}


def _avisos_leer_unlocked(root: Path) -> list[dict[str, Any]]:
    try:
        crudo = json.loads(_ruta_avisos(root).read_text(encoding="utf-8"))
        if isinstance(crudo, list):
            return [x for x in crudo if isinstance(x, dict)]
    except (OSError, ValueError):
        pass
    return []


def publicar_aviso(
    root: Path,
    tipo: str,
    titulo: str,
    mensaje: str,
    *,
    prioridad: str = "normal",
    datos: dict[str, Any] | None = None,
    clave_dedup: str = "",
    enfriamiento_s: float = 0.0,
) -> dict[str, Any] | None:
    """Guarda un aviso pendiente para que Muse le avise a Morlet en WhatsApp sin preguntar."""
    ahora = time.time()
    with _AVISOS_LOCK:
        if clave_dedup and enfriamiento_s > 0:
            prev = _DEDUP_TS.get(clave_dedup, 0.0)
            if ahora - prev < enfriamiento_s:
                return None
            _DEDUP_TS[clave_dedup] = ahora
        lista = _avisos_leer_unlocked(root)
        aviso = {
            "id": secrets.token_hex(6),
            "ts": round(ahora, 3),
            "hora": _ahora_str(),
            "tipo": str(tipo or "aviso")[:40],
            "prioridad": "alta" if str(prioridad).lower() == "alta" else "normal",
            "titulo": ocultar(titulo, 160),
            "mensaje": ocultar(mensaje, 800),
            "datos": datos if isinstance(datos, dict) else {},
            "leido": False,
        }
        lista.append(aviso)
        lista = lista[-MAX_AVISOS:]
        try:
            _escribir_json(_ruta_avisos(root), lista)
        except OSError:
            pass
    return aviso


def listar_avisos(
    root: Path,
    *,
    solo_pendientes: bool = True,
    marcar_leidos: bool = False,
    limite: int = 50,
    publicar_archivo_fn: Callable[[list[Path]], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """Lista avisos pendientes (o todos). Si un aviso trae un archivo (ej. PDF), adjunta enlace 24 h."""
    limite = max(1, min(100, int(limite or 50)))
    with _AVISOS_LOCK:
        lista = _avisos_leer_unlocked(root)
        pendientes_tot = sum(1 for a in lista if not a.get("leido"))
        filtrados = [dict(a) for a in reversed(lista) if (not solo_pendientes or not a.get("leido"))][:limite]
        ids_vistos = {a["id"] for a in filtrados if a.get("id")}
        if marcar_leidos and ids_vistos:
            cambio = False
            for a in lista:
                if a.get("id") in ids_vistos and not a.get("leido"):
                    a["leido"] = True
                    a["leido_en"] = _ahora_str()
                    cambio = True
            if cambio:
                try:
                    _escribir_json(_ruta_avisos(root), lista)
                except OSError:
                    pass
                pendientes_tot = sum(1 for a in lista if not a.get("leido"))
    if publicar_archivo_fn is not None:
        for a in filtrados:
            d = a.get("datos")
            if isinstance(d, dict) and isinstance(d.get("archivo_local"), str) and d["archivo_local"]:
                p = Path(d["archivo_local"])
                if p.is_file():
                    try:
                        enlaces = publicar_archivo_fn([p])
                        if enlaces:
                            a["datos"] = {**d, "descarga_url": enlaces[0]["url"], "archivo_nombre": enlaces[0]["nombre"]}
                    except OSError:
                        pass
    return {
        "avisos": filtrados,
        "pendientes": pendientes_tot,
        "total": len(lista),
        "hora": _ahora_str(),
    }


def marcar_avisos_leidos(root: Path, ids: list[str] | None = None, todos: bool = False) -> dict[str, Any]:
    id_set = {str(x) for x in (ids or []) if str(x).strip()}
    marcados = 0
    with _AVISOS_LOCK:
        lista = _avisos_leer_unlocked(root)
        for a in lista:
            if a.get("leido"):
                continue
            if todos or a.get("id") in id_set:
                a["leido"] = True
                a["leido_en"] = _ahora_str()
                marcados += 1
        if marcados:
            try:
                _escribir_json(_ruta_avisos(root), lista)
            except OSError:
                pass
        restantes = sum(1 for a in lista if not a.get("leido"))
    return {"ok": True, "marcados": marcados, "pendientes": restantes}


def _consultar_temp_gpu() -> tuple[int | None, str]:
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        linea = (p.stdout or "").strip().splitlines()[0]
        nombre, temp = [x.strip() for x in linea.split(",")[:2]]
        return int(float(temp)), nombre
    except Exception:  # noqa: BLE001
        return None, ""


_VIGILANTE_HILO: threading.Thread | None = None
_VIGILANTE_PARAR = threading.Event()


def iniciar_vigilante(server: Any, root: Path, data_root: Path) -> None:
    """Hilo ligero en segundo plano que detecta eventos importantes para avisar a Muse."""
    global _VIGILANTE_HILO
    if _VIGILANTE_HILO is not None and _VIGILANTE_HILO.is_alive():
        return

    def _bucle() -> None:
        from . import juego_canal

        ultima_gpu_ts = 0.0
        ultima_duda_id = ""
        juego_firma = ""
        juego_sin_cambio_desde = 0.0
        modelo_vivo_antes = ""
        hf_estados_vistos: dict[str, str] = {}

        while not _VIGILANTE_PARAR.wait(10.0):
            ahora = time.time()
            # 1) GPU caliente (>= 85 °C)
            if ahora - ultima_gpu_ts >= 20.0:
                ultima_gpu_ts = ahora
                temp, nombre_gpu = _consultar_temp_gpu()
                if temp is not None and temp >= GPU_TEMP_ALERTA_C:
                    publicar_aviso(
                        root,
                        "gpu_caliente",
                        f"GPU a {temp} °C",
                        f"La GPU ({nombre_gpu or 'NVIDIA'}) llegó a {temp} °C (umbral {GPU_TEMP_ALERTA_C} °C).",
                        prioridad="alta",
                        datos={"temperatura_c": temp, "gpu": nombre_gpu},
                        clave_dedup="gpu_caliente",
                        enfriamiento_s=600.0,
                    )

            # 2) Juego: duda del jugador o partida atorada
            try:
                if juego_canal.jugando():
                    est_j = juego_canal._leer(juego_canal.EST)
                    duda_j = juego_canal._leer(juego_canal.DUDA)
                    did = str(duda_j.get("id") or "")
                    if did and did != ultima_duda_id and ahora - float(duda_j.get("t") or 0) < 120:
                        ultima_duda_id = did
                        preg = str(duda_j.get("pregunta") or "El jugador tiene una duda.")[:260]
                        publicar_aviso(
                            root,
                            "juego_duda",
                            "El jugador preguntó qué hacer",
                            preg,
                            prioridad="alta",
                            datos={"opciones": list(duda_j.get("opciones") or [])[:4]},
                            clave_dedup="juego_duda_" + did,
                            enfriamiento_s=60.0,
                        )
                    firma = json.dumps(
                        [est_j.get("paso"), est_j.get("accion"), est_j.get("ultima_accion"), est_j.get("objetivo"), est_j.get("estado")],
                        ensure_ascii=False,
                        default=str,
                    )
                    atorado_flag = bool(est_j.get("atorado") or est_j.get("atascado") or est_j.get("error"))
                    if atorado_flag:
                        publicar_aviso(
                            root,
                            "juego_atorado",
                            "El juego se atoró",
                            str(est_j.get("error") or est_j.get("detalle") or "El jugador reportó que está atorado."),
                            prioridad="alta",
                            datos={"juego": est_j.get("juego") or ""},
                            clave_dedup="juego_atorado",
                            enfriamiento_s=300.0,
                        )
                    elif firma != juego_firma:
                        juego_firma = firma
                        juego_sin_cambio_desde = ahora
                    elif juego_sin_cambio_desde > 0 and ahora - juego_sin_cambio_desde >= 90.0:
                        publicar_aviso(
                            root,
                            "juego_atorado",
                            "El juego parece atorado",
                            "El jugador lleva más de 90 s sin cambiar de acción ni avanzar paso.",
                            prioridad="alta",
                            datos={"juego": est_j.get("juego") or "", "sin_cambio_s": int(ahora - juego_sin_cambio_desde)},
                            clave_dedup="juego_atorado",
                            enfriamiento_s=300.0,
                        )
                else:
                    juego_firma = ""
                    juego_sin_cambio_desde = 0.0
            except Exception:  # noqa: BLE001
                pass

            # 3) Caída inesperada del modelo local (llama-server)
            try:
                if getattr(server, "use_local", False) and getattr(server, "local", None) is not None:
                    local = server.local
                    proc = getattr(local, "_proc", None)
                    modelo_actual = str(getattr(local, "_model", None) or "")
                    if proc is not None and modelo_actual:
                        rc = proc.poll()
                        if rc is None:
                            modelo_vivo_antes = modelo_actual
                        elif modelo_vivo_antes == modelo_actual and rc != 0:
                            publicar_aviso(
                                root,
                                "modelo_caido",
                                "Se cayó el modelo local",
                                f"El motor local de «{modelo_actual}» se detuvo inesperadamente (código {rc}).",
                                prioridad="alta",
                                datos={"model": modelo_actual, "returncode": rc},
                                clave_dedup="modelo_caido_" + modelo_actual,
                                enfriamiento_s=120.0,
                            )
                            modelo_vivo_antes = ""
                    elif not modelo_actual:
                        modelo_vivo_antes = ""
            except Exception:  # noqa: BLE001
                pass

            # 4) Descargas de Hugging Face finalizadas o con error
            try:
                hf = getattr(server, "hf", None)
                if hf is not None:
                    for d in hf.estado():
                        if not isinstance(d, dict):
                            continue
                        did = str(d.get("id") or "")
                        est_d = str(d.get("estado") or "").lower()
                        if not did:
                            continue
                        prev_d = hf_estados_vistos.get(did)
                        hf_estados_vistos[did] = est_d
                        if prev_d and prev_d != est_d:
                            if est_d in ("completada", "completo", "listo", "descargado"):
                                publicar_aviso(
                                    root,
                                    "hf_descarga",
                                    "Modelo descargado de Hugging Face",
                                    f"Ya quedó listo «{d.get('archivo') or d.get('repo')}» en modelos/descargas.",
                                    prioridad="normal",
                                    datos={"id": did, "repo": d.get("repo"), "archivo": d.get("archivo")},
                                    clave_dedup="hf_ok_" + did,
                                    enfriamiento_s=3600.0,
                                )
                            elif est_d == "error":
                                publicar_aviso(
                                    root,
                                    "hf_descarga",
                                    "Falló descarga de Hugging Face",
                                    f"No se pudo descargar «{d.get('archivo') or d.get('repo')}»: {d.get('error') or 'error desconocido'}.",
                                    prioridad="alta",
                                    datos={"id": did, "repo": d.get("repo"), "archivo": d.get("archivo")},
                                    clave_dedup="hf_err_" + did,
                                    enfriamiento_s=3600.0,
                                )
            except Exception:  # noqa: BLE001
                pass

    _VIGILANTE_HILO = threading.Thread(target=_bucle, name="MatickMuseVigilante", daemon=True)
    _VIGILANTE_HILO.start()


# ================================================================== 5. Archivos de Muse → PC
def _validar_host_publico(host: str) -> None:
    if not host:
        raise ValueError("La URL no tiene un servidor válido.")
    low = host.lower().strip(".")
    if low in ("localhost", "ip6-localhost") or low.endswith(".local") or low.endswith(".internal"):
        raise ValueError("No se permite descargar desde direcciones locales.")
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("No se pudo resolver el servidor de la URL: " + str(exc)[:120]) from exc
    for info in infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("La URL apunta a una dirección privada o local no permitida.")


class _RedirectSeguro(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Request | None:
        partes = urlsplit(newurl)
        if partes.scheme != "https":
            raise ValueError("Solo se permiten redirecciones HTTPS.")
        _validar_host_publico(partes.hostname or "")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _nombre_seguro(nombre: str) -> str:
    limpio = Path(str(nombre or "archivo").replace("\\", "/")).name
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", limpio).strip(" .") or "archivo"
    return limpio[:120]


def recibir_archivo_bytes(root: Path, nombre: str, datos: bytes, *, nota: str = "") -> dict[str, Any]:
    """Guarda un archivo enviado por Muse/WhatsApp en datos/muse/recibidos y en adjuntos de Matick."""
    if not datos:
        raise ValueError("El archivo está vacío.")
    if len(datos) > MAX_SUBIDA_BYTES:
        raise ValueError("El archivo supera el límite de 50 MB.")
    nom = _nombre_seguro(nombre)
    ext = Path(nom).suffix.lower()
    if ext in _EXT_BLOQUEADAS:
        raise ValueError(f"Por seguridad no se aceptan archivos ejecutables ({ext}).")
    ident = secrets.token_hex(6)
    fecha = time.strftime("%Y-%m-%d")
    carpeta = Path(root) / "datos" / "muse" / "recibidos" / fecha
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta_muse = carpeta / f"{ident}_{nom}"
    ruta_muse.write_bytes(datos)
    info_adj = adjuntos_mod.guardar(Path(root), nom, datos)
    registro = {
        "id": ident,
        "adjunto_id": info_adj["id"],
        "nombre": nom,
        "tipo": info_adj["tipo"],
        "tamano": len(datos),
        "ruta": str(ruta_muse),
        "ruta_relativa": str(ruta_muse.relative_to(Path(root))),
        "nota": ocultar(nota, 400),
        "hora": _ahora_str(),
        "ts": round(time.time(), 3),
    }
    indice = Path(root) / "datos" / "muse" / "recibidos" / "indice.json"
    try:
        actual = json.loads(indice.read_text(encoding="utf-8"))
        if not isinstance(actual, list):
            actual = []
    except (OSError, ValueError):
        actual = []
    actual.append(registro)
    _escribir_json(indice, actual[-200:])
    envivo.registrar(
        "aviso",
        f"📥 Muse mandó un archivo a la PC: {nom} ({info_adj['tipo']}, {len(datos) / 1048576:.2f} MB)",
    )
    return {
        "ok": True,
        **registro,
        "como_usar": (
            f"Archivo guardado en {registro['ruta_relativa']}. "
            "Ya puedes mencionarlo en /muse/v1/chat/completions para que Matick lo lea, analice o transforme."
        ),
    }


def recibir_archivo_desde_json(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    """Recibe un archivo por base64 o por URL HTTPS segura."""
    nota = str(data.get("nota") or data.get("instruccion") or "").strip()
    if isinstance(data.get("contenido_base64"), str) and data["contenido_base64"].strip():
        b64 = data["contenido_base64"].strip()
        if "," in b64 and b64.lower().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            crudo = base64.b64decode(b64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ValueError("contenido_base64 no es base64 válido.") from exc
        nombre = str(data.get("nombre") or "archivo.bin")
        return recibir_archivo_bytes(root, nombre, crudo, nota=nota)

    url = str(data.get("url") or "").strip()
    if url:
        partes = urlsplit(url)
        if partes.scheme != "https":
            raise ValueError("Solo se permiten descargas desde URLs https://.")
        _validar_host_publico(partes.hostname or "")
        opener = build_opener(_RedirectSeguro())
        req = Request(url, headers={"User-Agent": "MatickStudioLM-Muse/2.0"})
        try:
            with opener.open(req, timeout=45) as resp:
                partes_b: list[bytes] = []
                total = 0
                while True:
                    bloque = resp.read(256 * 1024)
                    if not bloque:
                        break
                    total += len(bloque)
                    if total > MAX_SUBIDA_BYTES:
                        raise ValueError("El archivo remoto supera el límite de 50 MB.")
                    partes_b.append(bloque)
                crudo = b"".join(partes_b)
                nombre = str(data.get("nombre") or "").strip()
                if not nombre:
                    cd = str(resp.headers.get("Content-Disposition") or "")
                    m_cd = re.search(r'filename="?([^";]+)"?', cd, re.I)
                    nombre = m_cd.group(1) if m_cd else Path(partes.path).name or "archivo.bin"
        except (HTTPError, URLError, OSError, TimeoutError) as exc:
            raise ValueError("No pude descargar el archivo desde la URL: " + str(exc)[:200]) from exc
        return recibir_archivo_bytes(root, nombre, crudo, nota=nota)

    raise ValueError("Envía contenido_base64 + nombre, o url https://, o el archivo binario con cabecera X-Nombre.")


def listar_archivos_recibidos(root: Path, limite: int = 30) -> list[dict[str, Any]]:
    indice = Path(root) / "datos" / "muse" / "recibidos" / "indice.json"
    try:
        actual = json.loads(indice.read_text(encoding="utf-8"))
        if isinstance(actual, list):
            return list(reversed([x for x in actual if isinstance(x, dict)]))[: max(1, min(100, limite))]
    except (OSError, ValueError):
        pass
    return []


# ================================================================== 6. Mini-Clare flotante + Asistente en tiempo real
class CanalMascotaMuse:
    """Puente en vivo entre la Mini-Clare flotante de Windows y Muse.

    Permite dos modos:
    1. Aviso/pregunta puntual en el escritorio (globo + voz + botones opcionales + espera opcional de respuesta).
    2. Modo Asistente en tiempo real: mientras está activo, lo que Morlet diga por voz (Live/nota/ALT+M),
       escriba en la barra de Mini-Clare flotante o elija en sus botones llega al instante a Muse, y la
       respuesta de Muse sale directo por el globo y la voz de Mini-Clare flotante.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition(threading.RLock())
        self._activo = False
        self._expira_ts = 0.0
        self._seq = 0
        self._mensajes: list[dict[str, Any]] = []
        self._esperas_muse: dict[str, dict[str, Any]] = {}  # turno_id de Morlet esperando respuesta de Muse
        self._esperando_morlet_id: str = ""  # cuando Muse hizo una pregunta con esperar_respuesta=True

    def _caducado_unlocked(self) -> bool:
        if self._activo and self._expira_ts > 0 and time.time() > self._expira_ts:
            self._activo = False
            self._expira_ts = 0.0
            return True
        return False

    def activo_ahora(self) -> bool:
        with self._cond:
            self._caducado_unlocked()
            return self._activo or bool(self._esperando_morlet_id)

    def estado(self) -> dict[str, Any]:
        with self._cond:
            self._caducado_unlocked()
            restante = max(0, int(self._expira_ts - time.time())) if self._activo else 0
            return {
                "asistente_activo": self._activo,
                "esperando_respuesta_morlet": bool(self._esperando_morlet_id),
                "segundos_restantes": restante,
                "ultimo_seq": self._seq,
                "turnos_pendientes_de_muse": len(self._esperas_muse),
                "ultimos_mensajes": [dict(m) for m in self._mensajes[-12:]],
            }

    def _agregar_unlocked(
        self,
        de: str,
        texto: str,
        medio: str,
        *,
        opciones: list[str] | None = None,
        turno_id: str = "",
    ) -> dict[str, Any]:
        self._seq += 1
        msg = {
            "seq": self._seq,
            "id": turno_id or secrets.token_hex(6),
            "de": de,
            "texto": ocultar(texto, 2000),
            "medio": medio,
            "opciones": list(opciones or [])[:4],
            "hora": _hora_corta(),
            "ts": round(time.time(), 3),
        }
        self._mensajes.append(msg)
        if len(self._mensajes) > 120:
            self._mensajes = self._mensajes[-120:]
        self._cond.notify_all()
        return msg

    def activar_asistente(
        self,
        activo: bool,
        *,
        saludo: str = "",
        duracion_min: int = 15,
        hablar: bool = True,
        guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        duracion_min = max(1, min(60, int(duracion_min or 15)))
        with self._cond:
            self._activo = bool(activo)
            self._expira_ts = time.time() + duracion_min * 60 if self._activo else 0.0
            if not self._activo:
                self._esperando_morlet_id = ""
                for w in list(self._esperas_muse.values()):
                    w["event"].set()
                self._esperas_muse.clear()
            texto_evento = saludo.strip() if saludo.strip() else (
                "Muse conectado como Asistente en tiempo real en Mini-Clare flotante. Háblame o escríbeme aquí."
                if self._activo
                else "Sesión en tiempo real de Muse cerrada. Mini-Clare vuelve a Matick local."
            )
            self._agregar_unlocked("sistema", texto_evento, "asistente")
        if guardar_mascota is not None:
            try:
                if self._activo:
                    guardar_mascota({
                        "visible": True,
                        "summary": ("✨ Muse: " + texto_evento)[:236],
                        "options": ["Cerrar sesión Muse"],
                        "options_kind": "muse",
                    })
                else:
                    guardar_mascota({
                        "summary": texto_evento[:236],
                        "options": [],
                        "options_kind": "",
                    })
                if hablar:
                    envivo.registrar("voz", texto_evento[:500], {"mascota": True, "origen": "Muse (Meta) · Mini Clare"})
            except Exception:  # noqa: BLE001
                pass
        envivo.registrar(
            "aviso",
            "✨ Modo Asistente de Muse en Mini-Clare flotante: " + ("ENCENDIDO" if self._activo else "APAGADO"),
        )
        return self.estado()

    def muse_hablar(
        self,
        texto: str,
        guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        hablar: bool = True,
        mostrar_mascota: bool = True,
        opciones: list[str] | None = None,
        esperar_respuesta: bool = False,
        timeout_s: float = 45.0,
        turno_id: str = "",
        activar_asistente: bool = False,
        duracion_min: int = 15,
    ) -> dict[str, Any]:
        """Muse habla/muestra globo en Mini-Clare flotante y opcionalmente contesta o espera a Morlet."""
        limpio, de_texto = api_externa.texto_para_mascota(texto)
        if not limpio:
            raise ValueError("Escribe el texto que debe decir Mini-Clare.")
        fuente_ops = opciones if opciones is not None else de_texto
        ops = [str(o).strip()[:60] for o in fuente_ops if isinstance(o, str) and o.strip()][:4]

        # Si hay un turno de Morlet esperando respuesta directa de Muse, entregarlo al instante.
        entregado_a_turno = ""
        with self._cond:
            self._caducado_unlocked()
            if activar_asistente:
                self._activo = True
                self._expira_ts = time.time() + max(1, min(60, int(duracion_min or 15))) * 60
            elif self._activo:
                self._expira_ts = max(self._expira_ts, time.time() + 10 * 60)

            objetivo = None
            if turno_id and turno_id in self._esperas_muse:
                objetivo = turno_id
            elif self._esperas_muse:
                objetivo = next(iter(self._esperas_muse.keys()))
            if objetivo:
                caja = self._esperas_muse.pop(objetivo, None)
                if caja is not None:
                    caja["respuesta"] = limpio
                    caja["event"].set()
                    entregado_a_turno = objetivo

            msg_muse = self._agregar_unlocked("muse", limpio, "api", opciones=ops)
            seq_despues = self._seq
            if esperar_respuesta:
                self._esperando_morlet_id = msg_muse["id"]

        # Publicar en Mini-Clare flotante (si MiniClareChatWindow ya está recibiendo la respuesta directa
        # por `entregado_a_turno`, igual actualizamos opciones/globo si trae botones o si no hubo turno bloqueado).
        resumen = limpio[:235] + "…" if len(limpio) > 236 else limpio
        payload_pet: dict[str, Any] = {
            "summary": ("✨ Muse: " + resumen)[:236] if self._activo else resumen,
            "options": ops,
            "options_kind": "muse" if ops else "",
        }
        if mostrar_mascota:
            payload_pet["visible"] = True
        guardado = guardar_mascota(payload_pet)

        # Si no había una ventana esperando que ya va a reproducir el texto por DeliverMiniClareResponse,
        # emitimos la voz aquí directamente.
        if hablar and not entregado_a_turno:
            envivo.registrar("voz", limpio[:500], {"mascota": True, "origen": "Muse (Meta) · Mini Clare"})

        envivo.registrar("aviso", f"🐾 Muse habló por Mini-Clare: «{limpio[:200]}»")

        respuesta_out: dict[str, Any] = {
            "ok": True,
            "id": msg_muse["id"],
            "seq": msg_muse["seq"],
            "globo": guardado.get("summary", resumen),
            "opciones": ops,
            "hablando": bool(hablar),
            "visible": bool(guardado.get("visible", False)),
            "asistente_activo": self._activo,
            "respondio_turno_morlet": entregado_a_turno or None,
        }

        if not esperar_respuesta:
            return respuesta_out

        # Esperar respuesta de Morlet (botón en globo, texto en Mini-Clare flotante o voz/Live).
        tope = time.time() + max(5.0, min(85.0, float(timeout_s or 45.0)))
        respuesta_morlet: dict[str, Any] | None = None
        with self._cond:
            try:
                while True:
                    for m in self._mensajes:
                        if m["seq"] > seq_despues and m["de"] == "morlet":
                            respuesta_morlet = dict(m)
                            break
                    if respuesta_morlet is not None:
                        break
                    queda = tope - time.time()
                    if queda <= 0:
                        break
                    self._cond.wait(timeout=min(1.0, queda))
            finally:
                if self._esperando_morlet_id == msg_muse["id"]:
                    self._esperando_morlet_id = ""
        if respuesta_morlet is not None:
            respuesta_out["respondido"] = True
            respuesta_out["respuesta_morlet"] = respuesta_morlet["texto"]
            respuesta_out["medio"] = respuesta_morlet["medio"]
            respuesta_out["turno_id"] = respuesta_morlet["id"]
        else:
            respuesta_out["respondido"] = False
            respuesta_out["pendiente"] = True
            respuesta_out["nota"] = (
                "Morlet aún no responde; puedes seguir escuchando con GET /muse/v1/mascota/dialogo?desde=%d."
                % seq_despues
            )
        return respuesta_out

    def recibir_de_morlet(
        self,
        root: Path,
        texto: str,
        medio: str,
        guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        *,
        esperar_muse_s: float = 40.0,
        forzar: bool = False,
    ) -> tuple[bool, str]:
        """Llamado cuando Morlet habla/escribe/pulsa botón en Mini-Clare.

        Devuelve (interceptado, texto_para_mostrar_en_Mini_Clare).
        """
        texto_limpio = " ".join(str(texto or "").split())[:2000]
        if not texto_limpio:
            return False, ""

        with self._cond:
            self._caducado_unlocked()
            en_sesion = self._activo or bool(self._esperando_morlet_id) or forzar
            if not en_sesion:
                return False, ""

        # ¿Morlet pidió cerrar la sesión con Muse?
        if _SALIR_ASISTENTE_RE.search(texto_limpio) or texto_limpio.strip().lower() == "cerrar sesión muse":
            self.activar_asistente(
                False,
                saludo="Listo, Mi Lord: cerré el enlace en vivo con Muse y volví con Matick local.",
                hablar=False,
                guardar_mascota=guardar_mascota,
            )
            publicar_aviso(
                root,
                "mascota_mensaje",
                "Morlet cerró la sesión en Mini-Clare",
                "Morlet desactivó el modo Asistente de Muse en Mini-Clare flotante.",
            )
            return True, "Listo, Mi Lord: cerré el enlace en vivo con Muse y volví con Matick local."

        ev = threading.Event()
        turno_id = secrets.token_hex(6)
        caja: dict[str, Any] = {"event": ev, "respuesta": "", "texto_morlet": texto_limpio}
        with self._cond:
            if esperar_muse_s > 0:
                self._esperas_muse[turno_id] = caja
            self._agregar_unlocked("morlet", texto_limpio, medio, turno_id=turno_id)
            hay_esperando_pregunta = bool(self._esperando_morlet_id)

        envivo.registrar("aviso", f"🗣️ Morlet → Muse (Mini-Clare · {medio}): «{texto_limpio[:200]}»")
        if not hay_esperando_pregunta:
            publicar_aviso(
                root,
                "mascota_mensaje",
                "Morlet te habló desde Mini-Clare",
                f"({medio}) {texto_limpio[:400]}",
                prioridad="alta",
                datos={"turno_id": turno_id, "medio": medio},
            )

        if guardar_mascota is not None and esperar_muse_s > 0:
            try:
                guardar_mascota({"summary": "✨ Pasando a Muse…", "options": [], "options_kind": ""})
            except Exception:  # noqa: BLE001
                pass

        if esperar_muse_s <= 0:
            if guardar_mascota is not None:
                try:
                    guardar_mascota({"summary": f"Le pasé a Muse: «{texto_limpio[:180]}»", "options": [], "options_kind": ""})
                except Exception:  # noqa: BLE001
                    pass
            return True, f"Le pasé tu respuesta a Muse: «{texto_limpio[:180]}»."

        ev.wait(timeout=max(1.0, float(esperar_muse_s)))
        with self._cond:
            self._esperas_muse.pop(turno_id, None)
            resp = str(caja.get("respuesta") or "").strip()

        if resp:
            return True, resp
        return True, "Le mandé tu mensaje a Muse por el canal en vivo; en cuanto conteste te lo digo aquí en Mini-Clare."

    def leer_dialogo(self, desde: int = 0, esperar_s: float = 0.0) -> dict[str, Any]:
        """Devuelve mensajes nuevos desde `desde` (long-poll opcional hasta 30 s)."""
        desde = max(0, int(desde or 0))
        esperar_s = max(0.0, min(30.0, float(esperar_s or 0.0)))
        limite_ts = time.time() + esperar_s
        with self._cond:
            self._caducado_unlocked()
            if self._activo:
                self._expira_ts = max(self._expira_ts, time.time() + 10 * 60)
            while True:
                nuevos = [dict(m) for m in self._mensajes if m["seq"] > desde]
                if nuevos or time.time() >= limite_ts:
                    return {
                        "mensajes": nuevos,
                        "ultimo_seq": self._seq,
                        "asistente_activo": self._activo,
                        "turnos_pendientes_de_muse": len(self._esperas_muse),
                        "como_responder": "Usa POST /muse/v1/mascota/hablar con texto (y turno_id si respondes un mensaje de Morlet).",
                    }
                self._cond.wait(timeout=min(1.0, max(0.05, limite_ts - time.time())))

    def iterar_stream(self, desde: int = 0, minutos: int = 15) -> Iterator[tuple[str, Any]]:
        """Genera eventos SSE en tiempo real para GET /muse/v1/mascota/dialogo/stream."""
        cursor = max(0, int(desde or 0))
        fin = time.time() + max(1, min(60, int(minutos or 15))) * 60
        ultimo_latido = time.time()
        while time.time() < fin:
            paquete = self.leer_dialogo(desde=cursor, esperar_s=2.0)
            if paquete["mensajes"]:
                for m in paquete["mensajes"]:
                    yield ("mensaje", m)
                cursor = paquete["ultimo_seq"]
                ultimo_latido = time.time()
            elif time.time() - ultimo_latido >= 15.0:
                yield ("latido", {"ultimo_seq": cursor, "asistente_activo": paquete["asistente_activo"]})
                ultimo_latido = time.time()


CANAL_MASCOTA = CanalMascotaMuse()


# ================================================================== 9. Energía de la PC con doble candado
_ENERGIA_PENDIENTE: dict[str, Any] | None = None
_ENERGIA_HISTORIAL: list[dict[str, Any]] = []
_ENERGIA_NOMBRES = {
    "apagar": "apagar la PC",
    "reiniciar": "reiniciar la PC",
    "suspender": "suspender la PC",
}


def detectar_tareas_activas(
    server: Any,
    root: Path,
    *,
    chat_en_curso: int = 0,
    chat_activas: int = 0,
    objetivo_pub: dict[str, Any] | None = None,
    pdf_vivo: dict[str, Any] | None = None,
) -> list[str]:
    """Devuelve lista legible de tareas en curso que impiden apagar/reiniciar/suspender."""
    from . import game_api, juego_canal

    tareas: list[str] = []
    if chat_en_curso > 0 or chat_activas > 0:
        tareas.append("Hay una respuesta de Matick en curso")
    if isinstance(objetivo_pub, dict) and objetivo_pub.get("estado") in ("trabajando", "esperando-modelo"):
        tareas.append("Hay un Objetivo autónomo trabajando: " + str(objetivo_pub.get("titulo") or "")[:60])
    if isinstance(pdf_vivo, dict) and pdf_vivo.get("estado") == "trabajando":
        tareas.append("Se está generando un PDF en vivo: " + str(pdf_vivo.get("titulo") or "")[:60])
    try:
        hf = getattr(server, "hf", None)
        if hf is not None:
            for d in hf.estado():
                if isinstance(d, dict) and str(d.get("estado") or "").lower() in ("descargando", "en_curso", "iniciando", "preparando"):
                    tareas.append("Hay una descarga de Hugging Face en curso: " + str(d.get("archivo") or d.get("repo") or "")[:60])
                    break
    except Exception:  # noqa: BLE001
        pass
    try:
        if juego_canal.jugando() or bool(game_api.snapshot().get("enabled")):
            tareas.append("Matick está jugando una partida ahora mismo")
    except Exception:  # noqa: BLE001
        pass
    try:
        ctrl = json.loads((Path(root) / "datos" / "temporales" / "control-pc.json").read_text(encoding="utf-8"))
        if isinstance(ctrl, dict) and ctrl.get("activo") and float(ctrl.get("hasta") or 0) > time.time():
            tareas.append("Matick está controlando el escritorio")
    except (OSError, ValueError, TypeError):
        pass
    return tareas


def estado_energia() -> dict[str, Any]:
    global _ENERGIA_PENDIENTE
    with _ENERGIA_LOCK:
        if _ENERGIA_PENDIENTE and _ENERGIA_PENDIENTE["estado"] == "pendiente" and time.time() > _ENERGIA_PENDIENTE["expira_ts"]:
            _ENERGIA_PENDIENTE["estado"] = "expirada"
            _ENERGIA_PENDIENTE["resuelta_en"] = _ahora_str()
            _ENERGIA_HISTORIAL.append(dict(_ENERGIA_PENDIENTE))
            _ENERGIA_HISTORIAL[:] = _ENERGIA_HISTORIAL[-20:]
        return {
            "pendiente": dict(_ENERGIA_PENDIENTE) if (_ENERGIA_PENDIENTE and _ENERGIA_PENDIENTE["estado"] == "pendiente") else None,
            "ultima": dict(_ENERGIA_PENDIENTE) if _ENERGIA_PENDIENTE else (_ENERGIA_HISTORIAL[-1] if _ENERGIA_HISTORIAL else None),
            "historial": [dict(x) for x in reversed(_ENERGIA_HISTORIAL[-10:])],
        }


def solicitar_energia(
    root: Path,
    accion: str,
    motivo: str,
    tareas: list[str],
    guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]],
) -> tuple[int, dict[str, Any]]:
    """Crea una solicitud de apagar/reiniciar/suspender que exige confirmación de Morlet en Mini-Clare."""
    global _ENERGIA_PENDIENTE
    accion = str(accion or "").strip().lower()
    if accion == "cancelar":
        with _ENERGIA_LOCK:
            if _ENERGIA_PENDIENTE and _ENERGIA_PENDIENTE["estado"] == "pendiente":
                _ENERGIA_PENDIENTE["estado"] = "cancelada_por_muse"
                _ENERGIA_PENDIENTE["resuelta_en"] = _ahora_str()
                _ENERGIA_HISTORIAL.append(dict(_ENERGIA_PENDIENTE))
                sol = dict(_ENERGIA_PENDIENTE)
                try:
                    guardar_mascota({"summary": "Muse canceló la solicitud de energía.", "options": [], "options_kind": ""})
                except Exception:  # noqa: BLE001
                    pass
                return 200, {"ok": True, "solicitud": sol}
            return 200, {"ok": True, "solicitud": None, "detalle": "No había ninguna solicitud de energía pendiente."}

    if accion not in _ENERGIA_NOMBRES:
        return 400, {"error": "accion debe ser apagar, reiniciar, suspender o cancelar."}

    if not leer_permisos(root).get("permitir_energia"):
        return 403, {"error": "El permiso de energía está apagado en Matick (Configuración → API → Muse)."}

    if tareas:
        return 409, {
            "error": "No se puede solicitar " + _ENERGIA_NOMBRES[accion] + " mientras hay tareas activas.",
            "tareas_activas": tareas,
        }

    ahora = time.time()
    motivo_limpio = ocultar(str(motivo or "").strip(), 140)
    sol = {
        "id": secrets.token_hex(6),
        "accion": accion,
        "etiqueta": _ENERGIA_NOMBRES[accion],
        "motivo": motivo_limpio,
        "estado": "pendiente",
        "creada_en": _ahora_str(),
        "expira_ts": ahora + ENERGIA_TTL_S,
        "expira_en_s": int(ENERGIA_TTL_S),
    }
    with _ENERGIA_LOCK:
        _ENERGIA_PENDIENTE = sol

    texto_pregunta = f"⚠️ Muse pide {_ENERGIA_NOMBRES[accion]}" + (f" ({motivo_limpio})" if motivo_limpio else "") + ". ¿Confirmas?"
    boton_si = f"Confirmar {accion}"
    try:
        guardar_mascota({
            "visible": True,
            "summary": texto_pregunta[:236],
            "options": [boton_si, "Cancelar"],
            "options_kind": "muse_energia",
        })
        envivo.registrar("voz", texto_pregunta, {"mascota": True, "origen": "Muse (Meta) · Energía"})
    except Exception:  # noqa: BLE001
        pass
    envivo.registrar("aviso", texto_pregunta + " (esperando tu confirmación en pantalla; caduca en 2 min).")
    return 202, {
        "ok": True,
        "requiere_confirmacion": True,
        "solicitud": dict(sol),
        "detalle": "Mini-Clare ya le preguntó a Morlet en pantalla. Consulta GET /muse/v1/energia para saber si confirmó.",
    }


def _ejecutar_energia_windows(accion: str) -> None:
    """Ejecuta el comando real de Windows SOLO tras confirmación explícita local de Morlet."""
    if os.name != "nt":
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if accion == "apagar":
        subprocess.Popen(
            ["shutdown", "/s", "/t", "10", "/c", "Confirmado por Morlet en Mini-Clare (solicitado por Muse)"],
            creationflags=flags,
        )
    elif accion == "reiniciar":
        subprocess.Popen(
            ["shutdown", "/r", "/t", "10", "/c", "Confirmado por Morlet en Mini-Clare (solicitado por Muse)"],
            creationflags=flags,
        )
    elif accion == "suspender":
        def _dormir() -> None:
            time.sleep(3.0)
            try:
                ctypes.windll.powrprof.SetSuspendState(False, False, False)
            except Exception:  # noqa: BLE001
                subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=flags)

        threading.Thread(target=_dormir, name="MatickSuspenderPC", daemon=True).start()


def resolver_energia_local(
    root: Path,
    confirmar: bool,
    solicitud_id: str,
    tareas: list[str],
    guardar_mascota: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    simular: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Resuelve la solicitud de energía DESDE MATICK LOCAL únicamente (nunca accesible para Muse)."""
    global _ENERGIA_PENDIENTE
    with _ENERGIA_LOCK:
        sol = _ENERGIA_PENDIENTE
        if not sol or sol["estado"] != "pendiente":
            return 404, {"error": "No hay ninguna solicitud de energía pendiente."}
        if solicitud_id and sol["id"] != solicitud_id:
            return 409, {"error": "La solicitud indicada ya no coincide con la pendiente."}
        if time.time() > sol["expira_ts"]:
            sol["estado"] = "expirada"
            sol["resuelta_en"] = _ahora_str()
            _ENERGIA_HISTORIAL.append(dict(sol))
            return 410, {"error": "La solicitud expiró (pasaron más de 2 minutos).", "solicitud": dict(sol)}
        if not confirmar:
            sol["estado"] = "cancelada"
            sol["resuelta_en"] = _ahora_str()
            _ENERGIA_HISTORIAL.append(dict(sol))
            copia = dict(sol)
        elif tareas:
            sol["estado"] = "bloqueada_por_tarea"
            sol["resuelta_en"] = _ahora_str()
            sol["tareas_activas"] = list(tareas)
            _ENERGIA_HISTORIAL.append(dict(sol))
            copia = dict(sol)
            try:
                guardar_mascota({"summary": "Cancelé la energía: hay una tarea en curso.", "options": [], "options_kind": ""})
            except Exception:  # noqa: BLE001
                pass
            publicar_aviso(
                root,
                "energia_respuesta",
                f"No se pudo {copia['etiqueta']}",
                "Se bloqueó porque había tareas activas: " + "; ".join(tareas),
                prioridad="alta",
                datos=copia,
            )
            return 409, {"error": "No se ejecutó porque hay tareas activas.", "tareas_activas": tareas, "solicitud": copia}
        else:
            sol["estado"] = "confirmada"
            sol["resuelta_en"] = _ahora_str()
            _ENERGIA_HISTORIAL.append(dict(sol))
            copia = dict(sol)

    if not confirmar:
        try:
            guardar_mascota({"summary": f"Cancelado: no se va a {copia['etiqueta']}.", "options": [], "options_kind": ""})
        except Exception:  # noqa: BLE001
            pass
        envivo.registrar("aviso", f"🛑 Morlet canceló la solicitud de Muse para {copia['etiqueta']}.")
        publicar_aviso(
            root,
            "energia_respuesta",
            f"Morlet canceló {copia['etiqueta']}",
            f"Morlet rechazó la solicitud ({copia['id']}) desde Mini-Clare.",
            datos=copia,
        )
        return 200, {"ok": True, "confirmada": False, "solicitud": copia}

    aviso_voz = f"Confirmado. Voy a {copia['etiqueta']} en unos segundos."
    try:
        guardar_mascota({"summary": aviso_voz, "options": [], "options_kind": ""})
        envivo.registrar("voz", aviso_voz, {"mascota": True})
    except Exception:  # noqa: BLE001
        pass
    envivo.registrar("aviso", f"✅ Morlet confirmó desde Mini-Clare: {copia['etiqueta']}.")
    publicar_aviso(
        root,
        "energia_respuesta",
        f"Morlet confirmó {copia['etiqueta']}",
        f"Ejecutando {copia['etiqueta']} tras confirmación en pantalla.",
        datos=copia,
    )
    if not simular:
        _ejecutar_energia_windows(copia["accion"])
    return 200, {"ok": True, "confirmada": True, "simulada": bool(simular), "solicitud": copia}


# ================================================================== 10. Webcam con candado
def capturar_webcam_muse(root: Path, data_root: Path, publicar_descarga_fn: Callable[[list[Path]], list[dict[str, str]]]) -> dict[str, Any]:
    """Toma una foto puntual de la Webcam Principal SOLO si ambos candados están encendidos."""
    permisos = leer_permisos(root)
    if not permisos.get("trabajo_completo"):
        raise PermissionError("Muse no tiene permiso (trabajo_completo apagado).")
    if not permisos.get("permitir_webcam"):
        raise PermissionError(
            "La webcam está bloqueada para Muse. Morlet debe activar el interruptor «Permitir webcam a Muse» "
            "en Configuración → API → Muse."
        )
    if not camara_webcam.activa(data_root):
        raise PermissionError(
            "La Cámara Web (Principal) está apagada en Matick (botón de la barra lateral). Enciéndela primero."
        )
    jpg = camara_webcam.cuadro_jpeg(data_root, ligera=True, ancho=1280)
    carpeta = Path(root) / "datos" / "muse" / "capturas"
    carpeta.mkdir(parents=True, exist_ok=True)
    for viejo in sorted(carpeta.glob("webcam-*.jpg"))[:-10]:
        viejo.unlink(missing_ok=True)
    ruta = carpeta / ("webcam-%s.jpg" % time.strftime("%Y%m%d-%H%M%S"))
    ruta.write_bytes(jpg)
    disp = camara_webcam.resolver_dispositivo(data_root)
    nombre_disp = disp["nombre"] if isinstance(disp, dict) and disp.get("nombre") else "Cámara Web Principal"
    envivo.registrar("aviso", f"📷 Muse vio tu webcam ({nombre_disp}).")
    enlace = publicar_descarga_fn([ruta])[0]
    return {
        "_ruta": str(ruta),
        "imagen": enlace["url"],
        "nombre": enlace["nombre"],
        "dispositivo": nombre_disp,
        "hora": _hora_corta(),
        "valido_horas": 24,
    }
