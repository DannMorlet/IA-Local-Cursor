"""Matick Chispa Bridge: puente MCP privado y seguro entre ChatGPT y Matick Studio LM.

Reutiliza los modulos existentes de Matick Studio LM (api_externa, conectores DPAPI,
file_index, equipo, rag, gemma_funciones y cursor-mcp) agregando:
- Autenticacion por token Bearer cifrado con Windows DPAPI.
- Validacion estricta de argumentos y proteccion de rutas/datos privados.
- Modo en dos fases (solo_lectura=True por defecto hasta comprobar lectura).
- Aprobacion explicita de un solo uso para operaciones destructivas o sensibles.
- Registro JSONL rotativo con enmascaramiento de secretos y parada de emergencia.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlparse
from urllib.request import Request, urlopen
import csv
import ctypes
import hashlib
import hmac
import html
import io
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import sys
import threading
import time

RAIZ = Path(os.environ.get("MATICK_ROOT", r"C:\IA\Matick Studio LM")).resolve()
APP_CLOUD = RAIZ / "App" / "cloud"
CURSOR_MCP_DIR = RAIZ / "MCP" / "servers" / "cursor-mcp" / "cursor-mcp"

if str(APP_CLOUD) not in sys.path:
    sys.path.insert(0, str(APP_CLOUD))

DATOS = RAIZ / "datos"
DIR_CONF = DATOS / "configuracion"
DIR_REG = DATOS / "registros"
DIR_TEMP = DATOS / "temporales" / "chispa"
DIR_BACKUPS_MCP = RAIZ / "backups" / "chispa-mcp"

RUTA_CONF = DIR_CONF / "chispa-bridge.json"
RUTA_TOKEN_DPAPI = DIR_CONF / "chispa-token.dpapi"
RUTA_OPENAI_DPAPI = DIR_CONF / "chispa-openai.dpapi"
RUTA_APROBACIONES = DIR_CONF / "chispa-aprobaciones.json"
RUTA_PENDIENTE = DIR_CONF / "chispa-pendiente.json"
RUTA_PARAR = DIR_CONF / "chispa-PARAR"
RUTA_AUDIT = DIR_REG / "chispa-audit.jsonl"
RUTA_PID = DIR_REG / "chispa-bridge.pid"
RUTA_LOG = DIR_REG / "chispa-bridge.log"

MATICK_API_URL = os.environ.get("MATICK_API_URL", "http://127.0.0.1:8787").rstrip("/")
PWSH = RAIZ / "runtime" / "powershell" / "pwsh.exe"
MAX_AUDIT_BYTES = 5 * 1024 * 1024
TTL_APROBACION_SEG = 300

DEFAULT_CONFIG: dict[str, Any] = {
    "habilitado": True,
    "solo_lectura": True,
    "host": "127.0.0.1",
    "puerto": 8791,
    "tailscale_habilitado": False,
    "tailscale_ip": "",
    "puerto_tailscale": 8791,
    "requiere_aprobacion_dialogo": False,
    "token_sha256": "",
    "token_prefijo": "",
    "modelo_defecto": "",
    "max_bytes_lectura": 131072,
    "timeout_shell": 20,
    "ultima_prueba_lectura": "",
}

_LOCK_CONF = threading.Lock()
_LOCK_AUDIT = threading.Lock()
_LOCK_SERVICIOS = threading.Lock()

_SERVICIOS: dict[str, Any] = {
    "indice": None,
    "equipo": None,
    "rag": None,
    "cursor": None,
}

# Patrones de redaccion para evitar fuga de secretos en logs, respuestas o memoria.
_RE_SECRETO_TEXTO = re.compile(
    r"(?i)("
    r"\bsk-[A-Za-z0-9_-]{12,}\b|"
    r"\bmcp_chispa_[A-Za-z0-9_-]{12,}\b|"
    r"\bghp_[A-Za-z0-9]{20,}\b|"
    r"\bAIza[0-9A-Za-z_-]{20,}\b|"
    r"(?:bearer\s+)[A-Za-z0-9._-]{12,}|"
    r"(?:api[_-]?key|token|secret|password|contrase(?:na|ña)|contrasena|clave|private[_-]?key)"
    r"\s*[:=]\s*['\"]?[^\s'\",;}{]{4,}"
    r")"
)

_CLAVES_SENSIBLES = frozenset({
    "api_key", "apikey", "token", "secret", "password", "contrasena", "contraseña",
    "authorization", "codigo_aprobacion", "private_key", "control_plane_api_key",
})

# Rutas o fragmentos permanentemente bloqueados por privacidad o credenciales.
_SEGMENTOS_BLOQUEADOS = (
    "api-local.json",
    "chispa-token.dpapi",
    "chispa-openai.dpapi",
    "chispa-aprobaciones.json",
    "health_connect",
    "health-connect",
    "morlet-salud",
    "datos-salud",
    "\\datos\\salud",
    "/datos/salud",
    "\\salud\\",
    "/salud/",
    "ubicacion",
    "coordenadas",
    ".git-credentials",
    "id_rsa",
    "id_ed25519",
    ".pypirc",
    ".npmrc",
    "\\microsoft\\credentials",
    "\\microsoft\\protect",
    "\\system32\\config",
    "\\appdata\\roaming\\tailscale",
    "\\programdata\\tailscale",
)

_NOMBRES_ARCHIVO_SECRETOS = re.compile(
    r"(?i)^(\.env(\..+)?|.*\.dpapi|.*\.pem|.*\.key|.*\.pfx|.*\.p12|.*\.kdbx|"
    r"secrets?\.json|credentials?\.json|api-local\.json)$"
)

# Rutas criticas de sistema protegidas contra escritura/edicion/borrado.
_RUTAS_SISTEMA_PROTEGIDAS = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata\\microsoft",
    "c:\\recovery",
    "c:\\$recycle.bin",
    "c:\\system volume information",
)

_ARCHIVOS_INTERNOS_SENSIBLES = (
    str(RAIZ / "MCP" / "config" / "mcp.json").lower(),
    str(RAIZ / "App" / "cloud" / "matick_cloud" / "server.py").lower(),
    str(RAIZ / "App" / "cloud" / "matick_cloud" / "chispa_bridge.py").lower(),
    str(RAIZ / "App" / "cloud" / "matick_cloud" / "api_externa.py").lower(),
    str(RAIZ / "App" / "cloud" / "matick_cloud" / "security.py").lower(),
    str(RAIZ / "herramientas" / "chispa-bridge" / "chispa-bridge.ps1").lower(),
)

# Comandos PowerShell permanentemente prohibidos (ni con aprobacion).
_PS_PROHIBIDO = re.compile(
    r"(?is)("
    r"\bformat-volume\b|\bclear-disk\b|\binitialize-disk\b|\bdiskpart\b|"
    r"\bbcdedit\b|\bvssadmin\s+delete\b|\bwbadmin\s+delete\b|\bcipher\s+/w\b|"
    r"\bwevtutil\s+cl\b|\bstop-computer\b|\brestart-computer\b|"
    r"\bdisable-realtimeMonitoring\b|-DisableRealtimeMonitoring|"
    r"\bnetsh\s+advfirewall\s+set\b.*\boff\b|"
    r"\bInvoke-Mimikatz\b|\bmimikatz\b|\breg\s+save\s+hk|\blsass\b|"
    r"\bCryptUnprotectData\b|\bConvertFrom-SecureString\b|"
    r"\bInvoke-Expression\b|\biex\b|"
    r"\|\s*(?:iex|Invoke-Expression)\b|"
    r"(?:DownloadString|DownloadFile)\s*\(|"
    r"\bdel\s+/[fsq]+.*\\windows\b|\brm\s+-rf\s+[/~]\b"
    r")"
)

# Cmdlets seguros de consulta en fase solo_lectura (sin redireccion ni encadenado).
_PS_CMDLETS_LECTURA = frozenset({
    "get-date", "get-location", "get-childitem", "get-item", "get-content",
    "get-process", "get-service", "get-computerinfo", "get-ciminstance",
    "get-netipaddress", "get-netadapter", "get-volume", "test-path",
    "resolve-path", "select-string", "measure-object", "where-object",
    "select-object", "sort-object", "format-list", "format-table",
    "convertto-json", "out-string", "write-output", "nvidia-smi",
    "tailscale", "where.exe",
})

_PS_OPERADORES_ESCRITURA = re.compile(
    r"(?is)("
    r";|&&|\|\||`|\$\(|>{1,2}|\btee-object\b|"
    r"\b(?:set|new|remove|delete|rename|move|copy|clear|stop|restart|"
    r"start|invoke|add|enable|disable|grant|revoke|install|uninstall)-"
    r")"
)

_TECLAS_PROHIBIDAS = frozenset({
    "win+ctrl+d",
    "ctrl+win+d",
    "ctrl+alt+del",
    "ctrl+alt+delete",
    "win+l",
})

_TECLAS_APROBACION = frozenset({
    "alt+f4",
    "ctrl+shift+esc",
    "win+r",
})


def _asegurar_directorios() -> None:
    for carpeta in (DIR_CONF, DIR_REG, DIR_TEMP, DIR_BACKUPS_MCP):
        carpeta.mkdir(parents=True, exist_ok=True)


def _ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dpapi_call(datos: bytes, cifrar: bool) -> bytes:
    """Usa conectores._dpapi y mantiene respaldo Windows DPAPI directo."""
    try:
        from matick_cloud import conectores  # type: ignore
        return conectores._dpapi(datos, cifrar)
    except Exception:
        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(datos, len(datos)) if datos else ctypes.create_string_buffer(1)
        blob_in = _DATA_BLOB(len(datos), ctypes.cast(buf, ctypes.c_void_p).value if datos else 0)
        blob_out = _DATA_BLOB()
        fn = crypt32.CryptProtectData if cifrar else crypt32.CryptUnprotectData
        args = (
            (ctypes.byref(blob_in), "MatickChispa", None, None, None, 0x1, ctypes.byref(blob_out))
            if cifrar
            else (ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out))
        )
        if not fn(*args):
            raise OSError(f"DPAPI fallo ({ctypes.GetLastError()})")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            if blob_out.pbData:
                kernel32.LocalFree(blob_out.pbData)


def redactar_texto(texto: str) -> str:
    """Enmascara tokens, claves y secretos en cualquier cadena."""
    if not texto:
        return ""
    return _RE_SECRETO_TEXTO.sub("[SEC_OCULTO]", str(texto))


def redactar_obj(obj: Any) -> Any:
    """Sanitiza diccionarios/listas antes de escribirlos en auditoria."""
    if isinstance(obj, dict):
        limpio: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _CLAVES_SENSIBLES:
                limpio[str(k)] = "[SEC_OCULTO]"
            elif isinstance(v, str) and len(v) > 240:
                limpio[str(k)] = redactar_texto(v[:200]) + f"...({len(v)} chars)"
            else:
                limpio[str(k)] = redactar_obj(v)
        return limpio
    if isinstance(obj, list):
        return [redactar_obj(x) for x in obj[:25]]
    if isinstance(obj, str):
        return redactar_texto(obj)
    return obj


def _leer_json(ruta: Path, defecto: Any) -> Any:
    if not ruta.exists():
        return json.loads(json.dumps(defecto))
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(defecto))


def _escribir_json_atomico(ruta: Path, data: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, ruta)


def leer_config() -> dict[str, Any]:
    _asegurar_directorios()
    with _LOCK_CONF:
        conf = dict(DEFAULT_CONFIG)
        raw = _leer_json(RUTA_CONF, {})
        if isinstance(raw, dict):
            conf.update(raw)
        return conf


def guardar_config(actualizacion: dict[str, Any]) -> dict[str, Any]:
    _asegurar_directorios()
    with _LOCK_CONF:
        conf = dict(DEFAULT_CONFIG)
        raw = _leer_json(RUTA_CONF, {})
        if isinstance(raw, dict):
            conf.update(raw)
        conf.update(actualizacion)
        _escribir_json_atomico(RUTA_CONF, conf)
        return conf


def registrar_auditoria(
    herramienta: str,
    argumentos: dict[str, Any],
    estado: str,
    detalle: str = "",
    origen: str = "mcp",
) -> None:
    """Registra cada invocacion en JSONL con rotacion a 5 MB y sin secretos."""
    _asegurar_directorios()
    evento = {
        "ts": _ahora_iso(),
        "origen": origen,
        "herramienta": herramienta,
        "estado": estado,
        "detalle": redactar_texto(detalle)[:400],
        "argumentos": redactar_obj(argumentos),
    }
    linea = json.dumps(evento, ensure_ascii=False) + "\n"
    with _LOCK_AUDIT:
        try:
            if RUTA_AUDIT.exists() and RUTA_AUDIT.stat().st_size >= MAX_AUDIT_BYTES:
                respaldo = RUTA_AUDIT.with_suffix(".jsonl.1")
                if respaldo.exists():
                    respaldo.unlink()
                RUTA_AUDIT.rename(respaldo)
            with RUTA_AUDIT.open("a", encoding="utf-8") as fh:
                fh.write(linea)
        except Exception:
            pass


def _sha256_hex(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def asegurar_token(regenerar: bool = False) -> str:
    """Genera o recupera el Bearer token local cifrado con DPAPI."""
    _asegurar_directorios()
    if not regenerar and RUTA_TOKEN_DPAPI.exists():
        try:
            token = _dpapi_call(RUTA_TOKEN_DPAPI.read_bytes(), cifrar=False).decode("utf-8").strip()
            if token:
                guardar_config({
                    "token_sha256": _sha256_hex(token),
                    "token_prefijo": f"{token[:14]}...",
                })
                return token
        except Exception:
            pass
    token = "mcp_chispa_" + secrets.token_urlsafe(32)
    cifrado = _dpapi_call(token.encode("utf-8"), cifrar=True)
    RUTA_TOKEN_DPAPI.write_bytes(cifrado)
    guardar_config({
        "token_sha256": _sha256_hex(token),
        "token_prefijo": f"{token[:14]}...",
    })
    return token


def obtener_token() -> str:
    """Lee el token activo descifrado desde DPAPI (sin crear uno nuevo)."""
    if not RUTA_TOKEN_DPAPI.exists():
        return ""
    try:
        return _dpapi_call(RUTA_TOKEN_DPAPI.read_bytes(), cifrar=False).decode("utf-8").strip()
    except Exception:
        return ""


def verificar_token(token: str) -> tuple[bool, str]:
    """Valida parada de emergencia, habilitacion y SHA-256 en tiempo constante."""
    if RUTA_PARAR.exists():
        return False, "Parada de emergencia activa (archivo chispa-PARAR presente)."
    conf = leer_config()
    if not conf.get("habilitado", False):
        return False, "Matick Chispa Bridge esta deshabilitado o revocado."
    esperado = str(conf.get("token_sha256") or "")
    if not esperado:
        return False, "No hay token configurado. Ejecuta activar/iniciar."
    if not token or not isinstance(token, str):
        return False, "Falta Authorization Bearer token."
    recibido = _sha256_hex(token.strip())
    if not hmac.compare_digest(recibido, esperado):
        return False, "Token invalido o revocado."
    return True, "ok"


def guardar_credenciales_openai(tunnel_id: str, api_key: str) -> dict[str, Any]:
    """Guarda credenciales OpenAI cifradas con DPAPI (nunca en texto plano)."""
    tid = tunnel_id.strip()
    key = api_key.strip()
    if not tid or not re.match(r"^[A-Za-z0-9_-]{8,128}$", tid):
        raise ValueError("tunnel_id invalido.")
    if not key or len(key) < 12 or " " in key:
        raise ValueError("api_key invalida.")
    payload = json.dumps({"CONTROL_PLANE_TUNNEL_ID": tid, "CONTROL_PLANE_API_KEY": key}).encode("utf-8")
    _asegurar_directorios()
    RUTA_OPENAI_DPAPI.write_bytes(_dpapi_call(payload, cifrar=True))
    registrar_auditoria("openai_credenciales", {"tunnel_id": tid[:12] + "..."}, "ok")
    return {"guardado": True, "archivo": str(RUTA_OPENAI_DPAPI), "tunnel_id_prefijo": tid[:12] + "..."}


def cargar_credenciales_openai() -> dict[str, str]:
    """Devuelve credenciales OpenAI desde variables de entorno o DPAPI."""
    env_tid = os.environ.get("CONTROL_PLANE_TUNNEL_ID", "").strip()
    env_key = os.environ.get("CONTROL_PLANE_API_KEY", "").strip()
    if env_tid and env_key:
        return {"CONTROL_PLANE_TUNNEL_ID": env_tid, "CONTROL_PLANE_API_KEY": env_key}
    if RUTA_OPENAI_DPAPI.exists():
        try:
            raw = _dpapi_call(RUTA_OPENAI_DPAPI.read_bytes(), cifrar=False).decode("utf-8")
            data = json.loads(raw)
            if isinstance(data, dict):
                return {
                    "CONTROL_PLANE_TUNNEL_ID": str(data.get("CONTROL_PLANE_TUNNEL_ID", "")),
                    "CONTROL_PLANE_API_KEY": str(data.get("CONTROL_PLANE_API_KEY", "")),
                }
        except Exception:
            pass
    return {"CONTROL_PLANE_TUNNEL_ID": env_tid, "CONTROL_PLANE_API_KEY": env_key}


def parada_emergencia(activar: bool = True, motivo: str = "Detencion manual") -> dict[str, Any]:
    _asegurar_directorios()
    if activar:
        RUTA_PARAR.write_text(f"{_ahora_iso()} {motivo}\n", encoding="utf-8")
        guardar_config({"habilitado": False})
        registrar_auditoria("parada_emergencia", {"activar": True}, "detenido", motivo, origen="cli")
    else:
        if RUTA_PARAR.exists():
            RUTA_PARAR.unlink()
        guardar_config({"habilitado": True})
        registrar_auditoria("parada_emergencia", {"activar": False}, "reactivado", motivo, origen="cli")
    return {"parada_emergencia": RUTA_PARAR.exists(), "habilitado": not RUTA_PARAR.exists()}


def revocar_acceso(eliminar_openai: bool = False) -> dict[str, Any]:
    """Revoca inmediatamente el token MCP, invalida aprobaciones y activa parada."""
    _asegurar_directorios()
    if RUTA_TOKEN_DPAPI.exists():
        RUTA_TOKEN_DPAPI.unlink()
    if RUTA_APROBACIONES.exists():
        RUTA_APROBACIONES.unlink()
    if RUTA_PENDIENTE.exists():
        RUTA_PENDIENTE.unlink()
    if eliminar_openai and RUTA_OPENAI_DPAPI.exists():
        RUTA_OPENAI_DPAPI.unlink()
    guardar_config({"habilitado": False, "solo_lectura": True, "token_sha256": "", "token_prefijo": ""})
    RUTA_PARAR.write_text(f"{_ahora_iso()} Acceso revocado\n", encoding="utf-8")
    registrar_auditoria("revocar_acceso", {"eliminar_openai": eliminar_openai}, "revocado", origen="cli")
    return {"revocado": True, "solo_lectura": True, "token_activo": False}


def reactivar_acceso(regenerar_token: bool = True) -> dict[str, Any]:
    """Limpia parada de emergencia y asegura token DPAPI nuevo o existente."""
    if RUTA_PARAR.exists():
        RUTA_PARAR.unlink()
    guardar_config({"habilitado": True})
    token = asegurar_token(regenerar=regenerar_token)
    registrar_auditoria("reactivar_acceso", {"regenerar_token": regenerar_token}, "ok", origen="cli")
    return {"reactivado": True, "token_prefijo": f"{token[:14]}..."}


def establecer_solo_lectura(activo: bool, motivo: str = "") -> dict[str, Any]:
    conf = guardar_config({"solo_lectura": bool(activo)})
    registrar_auditoria("modo_solo_lectura", {"activo": bool(activo)}, "ok", motivo, origen="cli")
    return {"solo_lectura": conf["solo_lectura"]}


def generar_codigo_aprobacion(herramienta: str, resumen: str = "", ttl_seg: int = TTL_APROBACION_SEG) -> dict[str, Any]:
    """Crea un codigo de aprobacion de un solo uso valido por ttl_seg segundos."""
    _asegurar_directorios()
    codigo = "APR-" + secrets.token_hex(4).upper()
    ahora = time.time()
    with _LOCK_CONF:
        items = _leer_json(RUTA_APROBACIONES, [])
        if not isinstance(items, list):
            items = []
        items = [x for x in items if isinstance(x, dict) and float(x.get("expira", 0)) > ahora and not x.get("usado")]
        items.append({
            "sha256": _sha256_hex(codigo),
            "herramienta": herramienta.strip(),
            "resumen": redactar_texto(resumen)[:200],
            "creado": _ahora_iso(),
            "expira": ahora + max(30, min(int(ttl_seg), 3600)),
            "usado": False,
        })
        _escribir_json_atomico(RUTA_APROBACIONES, items)
    registrar_auditoria("generar_aprobacion", {"herramienta": herramienta}, "ok", resumen, origen="cli")
    return {"codigo": codigo, "herramienta": herramienta, "ttl_seg": ttl_seg}


def _consumir_codigo_aprobacion(codigo: str, herramienta: str) -> tuple[bool, str]:
    if not codigo or not isinstance(codigo, str):
        return False, "Falta codigo_aprobacion."
    objetivo = _sha256_hex(codigo.strip().upper())
    ahora = time.time()
    with _LOCK_CONF:
        items = _leer_json(RUTA_APROBACIONES, [])
        if not isinstance(items, list):
            return False, "Sin aprobaciones activas."
        actualizado = False
        motivo = "Codigo invalido o expirado."
        for item in items:
            if not isinstance(item, dict):
                continue
            if hmac.compare_digest(str(item.get("sha256", "")), objetivo):
                if item.get("usado"):
                    motivo = "El codigo de aprobacion ya fue usado."
                    break
                if float(item.get("expira", 0)) < ahora:
                    motivo = "El codigo de aprobacion expiro."
                    break
                h_apr = str(item.get("herramienta", "*"))
                if h_apr not in {"*", herramienta}:
                    motivo = f"El codigo es para '{h_apr}', no para '{herramienta}'."
                    break
                item["usado"] = True
                item["usado_en"] = _ahora_iso()
                actualizado = True
                break
        items = [x for x in items if isinstance(x, dict) and float(x.get("expira", 0)) > ahora - 60]
        _escribir_json_atomico(RUTA_APROBACIONES, items)
        return (True, "ok") if actualizado else (False, motivo)


def _registrar_solicitud_pendiente(herramienta: str, resumen: str, argumentos: dict[str, Any]) -> dict[str, Any]:
    _asegurar_directorios()
    data = {
        "ts": _ahora_iso(),
        "herramienta": herramienta,
        "resumen": redactar_texto(resumen),
        "argumentos": redactar_obj(argumentos),
        "como_aprobar": f'powershell -File "{RAIZ}\\herramientas\\chispa-bridge\\chispa-bridge.ps1" aprobar {herramienta}',
    }
    _escribir_json_atomico(RUTA_PENDIENTE, data)
    return data


def _dialogo_windows(titulo: str, mensaje: str) -> bool:
    """Confirmacion interactiva opcional via MessageBoxW."""
    try:
        res = ctypes.windll.user32.MessageBoxW(None, mensaje, titulo, 0x04 | 0x30 | 0x40000)
        return res == 6
    except Exception:
        return False


def _exigir_aprobacion(herramienta: str, resumen: str, args: dict[str, Any]) -> None:
    """Verifica codigo de un solo uso (o dialogo opcional); lanza PermissionError si falta."""
    codigo = str(args.get("codigo_aprobacion") or "").strip()
    if codigo:
        ok, msg = _consumir_codigo_aprobacion(codigo, herramienta)
        if ok:
            return
        raise PermissionError(f"Aprobacion rechazada: {msg}")
    conf = leer_config()
    if conf.get("requiere_aprobacion_dialogo"):
        texto = f"ChatGPT solicita ejecutar '{herramienta}':\n\n{redactar_texto(resumen)}\n\nPermitir?"
        if _dialogo_windows("Matick Chispa Bridge - Aprobacion", texto):
            return
    _registrar_solicitud_pendiente(herramienta, resumen, args)
    raise PermissionError(
        f"Accion '{herramienta}' requiere aprobacion explicita de Morlet ({resumen}). "
        f"Genera un codigo de un solo uso con chispa-bridge.ps1 aprobar {herramienta} "
        "y reintenta enviando codigo_aprobacion."
    )


def es_ruta_secreta(ruta: str | Path) -> tuple[bool, str]:
    """Detecta rutas con salud, credenciales, tokens, DPAPI o secretos."""
    texto_raw = str(ruta).strip().strip('"').strip("'")
    if not texto_raw:
        return True, "Ruta vacia."
    try:
        p = Path(os.path.expandvars(os.path.expanduser(texto_raw)))
        nombre = p.name
        completo_low = str(p).lower().replace("/", "\\")
        abs_low = str(p.resolve(strict=False)).lower().replace("/", "\\")
    except Exception:
        return True, "Ruta invalida."
    if _NOMBRES_ARCHIVO_SECRETOS.match(nombre):
        return True, f"Archivo bloqueado por politica de secretos ({nombre})."
    for seg in _SEGMENTOS_BLOQUEADOS:
        seg_w = seg.replace("/", "\\").lower()
        if seg_w in completo_low or seg_w in abs_low:
            return True, f"Acceso bloqueado por privacidad/credenciales ({seg})."
    return False, ""


def _es_ruta_critica_escritura(ruta: Path) -> tuple[bool, str]:
    abs_low = str(ruta.resolve(strict=False)).lower()
    for base in _RUTAS_SISTEMA_PROTEGIDAS:
        if abs_low == base or abs_low.startswith(base + "\\"):
            return True, f"Ruta protegida del sistema Windows ({base})."
    if abs_low in _ARCHIVOS_INTERNOS_SENSIBLES:
        return True, "Archivo critico de configuracion/seguridad de Matick Chispa Bridge."
    return False, ""


def _resolver_ruta_segura(ruta: str, para_escritura: bool = False) -> Path:
    if not ruta or not isinstance(ruta, str):
        raise ValueError("La ruta es obligatoria.")
    bloqueada, razon = es_ruta_secreta(ruta)
    if bloqueada:
        raise PermissionError(razon)
    p = Path(os.path.expandvars(os.path.expanduser(ruta.strip()))).resolve(strict=False)
    bloqueada_res, razon_res = es_ruta_secreta(p)
    if bloqueada_res:
        raise PermissionError(razon_res)
    if para_escritura:
        critica, razon_c = _es_ruta_critica_escritura(p)
        if critica:
            raise PermissionError(razon_c)
    return p


def _respaldar_antes_de_editar(ruta: Path) -> str:
    if not ruta.exists() or not ruta.is_file():
        return ""
    DIR_BACKUPS_MCP.mkdir(parents=True, exist_ok=True)
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = DIR_BACKUPS_MCP / f"{ruta.name}.{sello}.bak"
    shutil.copy2(ruta, dest)
    return str(dest)


def clasificar_powershell(comando: str) -> tuple[str, str]:
    """Clasifica un comando PowerShell en: 'prohibido', 'solo_lectura' o 'aprobacion'."""
    cmd = (comando or "").strip()
    if not cmd:
        return "prohibido", "Comando vacio."
    if _PS_PROHIBIDO.search(cmd):
        return "prohibido", "Comando bloqueado permanentemente por seguridad del sistema."
    # Detectar menciones de archivos o carpetas secretas/salud dentro del script.
    for token in re.findall(r"['\"]([^'\"]+)['\"]|([A-Za-z]:\\[^\s|;]+)", cmd):
        candidato = token[0] or token[1]
        if candidato:
            bloq, raz = es_ruta_secreta(candidato)
            if bloq:
                return "prohibido", f"Ruta prohibida en comando: {raz}"
    for seg in ("api-local", ".dpapi", "health_connect", "health-connect", "salud", "chispa-token", "chispa-openai"):
        if seg in cmd.lower():
            return "prohibido", f"Referencia bloqueada por privacidad/credenciales ({seg})."
    if _PS_OPERADORES_ESCRITURA.search(cmd):
        return "aprobacion", "El comando usa operadores de escritura, encadenado o modificacion."
    segmentos = [s.strip() for s in cmd.split("|") if s.strip()]
    if not segmentos:
        return "prohibido", "Comando invalido."
    for seg in segmentos:
        primer_token = seg.split()[0].lower().lstrip("&").strip("\"'")
        base_exe = Path(primer_token).name.lower()
        if primer_token not in _PS_CMDLETS_LECTURA and base_exe not in _PS_CMDLETS_LECTURA:
            return "aprobacion", f"Cmdlet '{primer_token}' fuera de la lista blanca de solo lectura."
    return "solo_lectura", "Consulta segura de solo lectura."


def _clave_api_matick() -> str:
    try:
        from matick_cloud import api_externa  # type: ignore
        return api_externa.clave(DATOS, regenerar=False)
    except Exception:
        ruta = DATOS / "configuracion" / "api-local.json"
        if ruta.exists():
            data = json.loads(ruta.read_text(encoding="utf-8"))
            return str(data.get("clave", ""))
    return ""


def _http_matick(ruta: str, metodo: str = "GET", cuerpo: dict[str, Any] | None = None, timeout: int = 90) -> dict[str, Any]:
    """Llama a la API local 127.0.0.1:8787 reutilizando el token local."""
    clave = _clave_api_matick()
    if not clave:
        raise RuntimeError("No se encontro la clave local de Matick Studio LM en api-local.json.")
    url = f"{MATICK_API_URL}{ruta}"
    data_bytes = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8") if cuerpo is not None else None
    headers = {
        "Authorization": f"Bearer {clave}",
        "Accept": "application/json",
    }
    if data_bytes is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data_bytes, headers=headers, method=metodo)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except HTTPError as err:
        detalle = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Matick HTTP {err.code}: {redactar_texto(detalle)[:300]}") from err
    except URLError as err:
        raise RuntimeError(f"No se pudo conectar con Matick Studio LM ({MATICK_API_URL}): {err.reason}") from err


def _obtener_servicios() -> tuple[Any, Any]:
    with _LOCK_SERVICIOS:
        if _SERVICIOS["indice"] is None:
            from matick_cloud.file_index import FileIndex  # type: ignore
            from matick_cloud.equipo import Equipo  # type: ignore
            indice = FileIndex(RAIZ)
            _SERVICIOS["indice"] = indice
            _SERVICIOS["equipo"] = Equipo(indice)
        return _SERVICIOS["indice"], _SERVICIOS["equipo"]


def _obtener_rag() -> Any:
    with _LOCK_SERVICIOS:
        if _SERVICIOS["rag"] is None:
            from matick_cloud.rag import RagKnowledgeBase  # type: ignore
            _SERVICIOS["rag"] = RagKnowledgeBase(RAIZ)
        return _SERVICIOS["rag"]


def _obtener_cursor() -> tuple[Any, Any, Any]:
    with _LOCK_SERVICIOS:
        if _SERVICIOS["cursor"] is None:
            if str(CURSOR_MCP_DIR) not in sys.path:
                sys.path.insert(0, str(CURSOR_MCP_DIR))
            from cursor import sistema, pantalla, entrada  # type: ignore
            _SERVICIOS["cursor"] = (sistema, pantalla, entrada)
        return _SERVICIOS["cursor"]


def _validar_url_segura(url: str) -> str:
    u = (url or "").strip()
    parsed = urlparse(u)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL invalida: solo se permiten esquemas http:// o https://.")
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1", "metadata.google.internal"}:
        raise PermissionError(f"Host bloqueado en navegador MCP: {host}")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_loopback or ip.is_unspecified:
            raise PermissionError(f"IP reservada bloqueada: {ip}")
    except ValueError:
        pass
    return u


def _modelo_activo_matick(modelos_resp: dict[str, Any] | None = None) -> tuple[str, str]:
    """Obtiene clave y nombre del modelo cargado en Matick Studio LM."""
    data = modelos_resp if modelos_resp is not None else _http_matick("/v1/models", timeout=10)
    models = data.get("models") or data.get("data") or []
    for m in models:
        if not isinstance(m, dict):
            continue
        if m.get("loaded_instances") or m.get("cargado"):
            return str(m.get("key") or m.get("id") or ""), str(m.get("name") or m.get("key") or "")
    if models and isinstance(models[0], dict):
        return str(models[0].get("key") or models[0].get("id") or ""), str(models[0].get("name") or "")
    return "", ""


def _estado_tailscale() -> dict[str, Any]:
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    if not exe or not Path(exe).exists():
        return {"instalado": False, "ip_pc": ""}
    try:
        proc = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5)
        ips = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        return {"instalado": True, "ip_pc": ips[0] if ips else ""}
    except Exception:
        return {"instalado": True, "ip_pc": ""}


# ---------------------------------------------------------------------------
# Implementacion de herramientas MCP
# ---------------------------------------------------------------------------

def _h_estado(args: dict[str, Any]) -> dict[str, Any]:
    conf = leer_config()
    matick_ok = False
    modelo_key, modelo_name = "", ""
    matick_err = ""
    try:
        st = _http_matick("/v1/status", timeout=5)
        matick_ok = bool(st)
        modelo_key, modelo_name = _modelo_activo_matick()
    except Exception as exc:
        matick_err = str(exc)
    cred_openai = cargar_credenciales_openai()
    tunnel_exe = RAIZ / "tools" / "openai-tunnel" / "tunnel-client.exe"
    return {
        "servicio": "matick-chispa-bridge",
        "habilitado": bool(conf.get("habilitado")) and not RUTA_PARAR.exists(),
        "solo_lectura": bool(conf.get("solo_lectura")),
        "parada_emergencia": RUTA_PARAR.exists(),
        "listen": f"http://{conf.get('host')}:{conf.get('puerto')}/mcp",
        "matick_api": {"url": MATICK_API_URL, "activo": matick_ok, "error": matick_err},
        "modelo_activo": {"key": modelo_key, "name": modelo_name},
        "tailscale": {**_estado_tailscale(), "escucha_habilitada": bool(conf.get("tailscale_habilitado"))},
        "openai_secure_tunnel": {
            "binario_instalado": tunnel_exe.exists(),
            "ruta_binario": str(tunnel_exe),
            "credenciales_configuradas": bool(cred_openai["CONTROL_PLANE_TUNNEL_ID"] and cred_openai["CONTROL_PLANE_API_KEY"]),
        },
        "hardware": {"gpu": "NVIDIA RTX 5060 8 GB", "ram": "32 GB"},
    }


def _h_chat(args: dict[str, Any]) -> dict[str, Any]:
    prompt = str(args.get("prompt") or "").strip()
    mensajes = args.get("mensajes")
    if not prompt and not isinstance(mensajes, list):
        raise ValueError("Debes enviar 'prompt' o 'mensajes'.")
    if prompt and _RE_SECRETO_TEXTO.search(prompt):
        raise ValueError("El prompt parece contener una credencial o secreto; retiralo antes de enviarlo.")
    conf = leer_config()
    modelo = str(args.get("modelo") or conf.get("modelo_defecto") or "").strip()
    if not modelo:
        modelo, _ = _modelo_activo_matick()
    modo = str(args.get("modo") or "chat").strip().lower()
    if modo not in {"chat", "trabajo"}:
        raise ValueError("'modo' debe ser 'chat' o 'trabajo'.")
    lista_msgs: list[dict[str, str]] = []
    sistema = str(args.get("sistema") or "").strip()
    if sistema:
        lista_msgs.append({"role": "system", "content": sistema})
    if isinstance(mensajes, list) and mensajes:
        for m in mensajes:
            if isinstance(m, dict) and m.get("role") in {"system", "user", "assistant"}:
                lista_msgs.append({"role": str(m["role"]), "content": str(m.get("content", ""))})
    if prompt:
        lista_msgs.append({"role": "user", "content": prompt})
    payload: dict[str, Any] = {
        "model": modelo or "local/default",
        "messages": lista_msgs,
        "stream": False,
        "matick_mode": modo,
    }
    if "temperatura" in args and args["temperatura"] is not None:
        payload["temperature"] = float(args["temperatura"])
    if "max_tokens" in args and args["max_tokens"] is not None:
        payload["max_tokens"] = max(16, min(int(args["max_tokens"]), 4096))
    resp = _http_matick("/v1/chat/completions", metodo="POST", cuerpo=payload, timeout=120)
    choices = resp.get("choices") or []
    texto = ""
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        texto = str(msg.get("content") or "")
    return {
        "modelo": resp.get("model") or modelo,
        "respuesta": redactar_texto(texto),
        "usage": resp.get("usage") or {},
    }


def _memoria_sqlite_fallback(accion: str, texto: str = "", limite: int = 8) -> dict[str, Any]:
    db = DATOS / "memoria" / "memoria-gemma.sqlite3"
    if not db.exists():
        return {"ok": True, "recuerdos": []}
    with sqlite3.connect(str(db), timeout=5) as conn:
        if accion == "listar":
            filas = conn.execute(
                "SELECT id, texto, etiqueta, creado FROM recuerdos ORDER BY id DESC LIMIT ?",
                (limite,),
            ).fetchall()
        else:
            q = f"%{texto}%"
            filas = conn.execute(
                "SELECT id, texto, etiqueta, creado FROM recuerdos WHERE texto LIKE ? OR etiqueta LIKE ? ORDER BY id DESC LIMIT ?",
                (q, q, limite),
            ).fetchall()
    return {
        "ok": True,
        "origen": "sqlite-fallback",
        "recuerdos": [
            {"id": f[0], "texto": redactar_texto(f[1]), "etiqueta": f[2], "creado": f[3]}
            for f in filas
        ],
    }


def _recuerdos_por_ids(ids: list[int]) -> list[dict[str, Any]]:
    db = DATOS / "memoria" / "memoria-gemma.sqlite3"
    if not ids or not db.exists():
        return []
    placeholders = ",".join("?" for _ in ids)
    with sqlite3.connect(str(db), timeout=5) as conn:
        filas = conn.execute(
            f"SELECT id, texto, etiqueta, creado FROM recuerdos WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    por_id = {
        int(f[0]): {"id": int(f[0]), "texto": redactar_texto(str(f[1])), "etiqueta": str(f[2] or ""), "creado": f[3]}
        for f in filas
    }
    return [por_id[i] for i in ids if i in por_id]


def _h_memoria(args: dict[str, Any]) -> dict[str, Any]:
    accion = str(args.get("accion") or "buscar").strip().lower()
    if accion not in {"buscar", "listar", "guardar", "buscar_rag", "preguntar_carpeta"}:
        raise ValueError("accion invalida. Usa: buscar, listar, guardar, buscar_rag, preguntar_carpeta.")
    texto = str(args.get("texto") or args.get("consulta") or "").strip()
    etiqueta = str(args.get("etiqueta") or "chispa").strip()[:60]
    limite = max(1, min(int(args.get("limite", 6)), 20))

    if accion == "guardar":
        conf = leer_config()
        if conf.get("solo_lectura"):
            raise PermissionError("Modo solo_lectura activo: guardar en memoria requiere operaciones habilitadas.")
        if not texto:
            raise ValueError("Debes proporcionar 'texto' para guardar.")
        if _RE_SECRETO_TEXTO.search(texto):
            raise PermissionError("Rechazado: no se guardan secretos ni contrasenas en la memoria.")
        res = _http_matick(
            "/v1/gemma",
            metodo="POST",
            cuerpo={"funcion": "memoria", "accion": "guardar", "texto": texto, "etiqueta": etiqueta, "limite": limite},
            timeout=30,
        )
        msg = redactar_texto(str(res.get("resultado") or ""))
        if msg.lower().startswith("no guard"):
            raise PermissionError(msg)
        return {"ok": True, "accion": "guardar", "resultado": msg, "ms": res.get("ms")}

    if accion in {"buscar", "listar"}:
        if accion == "buscar" and not texto:
            raise ValueError("Debes proporcionar 'texto' o 'consulta' para buscar en memoria.")
        try:
            res = _http_matick(
                "/v1/gemma",
                metodo="POST",
                cuerpo={"funcion": "memoria", "accion": accion, "texto": texto, "etiqueta": etiqueta, "limite": limite},
                timeout=30,
            )
            bruto = redactar_texto(str(res.get("resultado") or ""))
            ids = [int(m) for m in re.findall(r"(?m)^-\s*#(\d+)\b", bruto)][:limite]
            recuerdos = _recuerdos_por_ids(ids)
            if not recuerdos and "vacía" not in bruto.lower() and "vacia" not in bruto.lower():
                recuerdos = _memoria_sqlite_fallback(accion, texto, limite).get("recuerdos", [])
            return {
                "ok": True,
                "funcion": "memoria",
                "accion": accion,
                "resultado": bruto,
                "recuerdos": recuerdos,
                "ms": res.get("ms"),
            }
        except Exception:
            return _memoria_sqlite_fallback(accion, texto, limite)

    if accion == "buscar_rag":
        if not texto:
            raise ValueError("Debes proporcionar 'texto' o 'consulta' para buscar_rag.")
        coleccion = str(args.get("coleccion") or "").strip() or None
        rag = _obtener_rag()
        hits = rag.search(texto, limit=limite, collection_id=coleccion)
        filtrados = []
        for h in hits:
            fuente = str(h.get("source") or "")
            if es_ruta_secreta(fuente)[0]:
                continue
            filtrados.append({
                "collection": h.get("collection"),
                "collection_name": h.get("collection_name"),
                "source": fuente,
                "title": h.get("title"),
                "snippet": redactar_texto(str(h.get("snippet") or "")),
                "score": h.get("score"),
                "search_mode": h.get("search_mode"),
            })
        return {"ok": True, "resultados": filtrados}

    # preguntar_carpeta
    carpeta = str(args.get("carpeta") or "").strip()
    if not carpeta or not texto:
        raise ValueError("'carpeta' y 'texto'/'consulta' son obligatorios para preguntar_carpeta.")
    carpeta_ok = _resolver_ruta_segura(carpeta)
    return _http_matick(
        "/v1/gemma",
        metodo="POST",
        cuerpo={"funcion": "preguntar_a_carpeta", "carpeta": str(carpeta_ok), "pregunta": texto, "limite": limite},
        timeout=60,
    )


def _h_archivo_listar(args: dict[str, Any]) -> dict[str, Any]:
    ruta_raw = str(args.get("ruta") or RAIZ)
    ruta = _resolver_ruta_segura(ruta_raw)
    if not ruta.exists() or not ruta.is_dir():
        raise FileNotFoundError(f"Carpeta no encontrada: {ruta}")
    max_ent = max(1, min(int(args.get("max_entradas", 100)), 500))
    incluir_ocultos = bool(args.get("incluir_ocultos", False))
    entradas = []
    for item in sorted(ruta.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if not incluir_ocultos and item.name.startswith("."):
            continue
        if es_ruta_secreta(item)[0]:
            continue
        info: dict[str, Any] = {
            "nombre": item.name,
            "tipo": "carpeta" if item.is_dir() else "archivo",
            "ruta": str(item),
        }
        if item.is_file():
            try:
                info["bytes"] = item.stat().st_size
            except OSError:
                pass
        entradas.append(info)
        if len(entradas) >= max_ent:
            break
    return {"carpeta": str(ruta), "total_mostradas": len(entradas), "entradas": entradas}


def _h_archivo_buscar(args: dict[str, Any]) -> dict[str, Any]:
    consulta = str(args.get("consulta") or "").strip()
    if not consulta:
        raise ValueError("Debes enviar 'consulta'.")
    max_res = max(1, min(int(args.get("max_resultados", 20)), 100))
    carpeta = str(args.get("carpeta") or "").strip()
    if carpeta:
        _resolver_ruta_segura(carpeta)
    indice, _equipo = _obtener_servicios()
    resultados: list[dict[str, Any]] = []
    vistos: set[str] = set()
    try:
        hits = indice.search(consulta, limit=max_res * 2) if hasattr(indice, "search") else []
        for h in hits:
            ruta = str(h.get("path") or h.get("ruta") or "")
            if not ruta or es_ruta_secreta(ruta)[0]:
                continue
            if carpeta and not ruta.lower().startswith(str(_resolver_ruta_segura(carpeta)).lower()):
                continue
            if ruta not in vistos:
                vistos.add(ruta)
                resultados.append({
                    "ruta": ruta,
                    "nombre": Path(ruta).name,
                    "snippet": redactar_texto(str(h.get("snippet") or "")),
                    "fuente": "indice",
                })
            if len(resultados) >= max_res:
                return {"consulta": consulta, "resultados": resultados}
    except Exception:
        pass
    # Complemento directo con glob seguro en carpeta indicada o RAIZ.
    base = _resolver_ruta_segura(carpeta) if carpeta else RAIZ
    patron = f"*{consulta}*" if not any(c in consulta for c in "*?") else consulta
    try:
        for p in base.rglob(patron):
            sp = str(p)
            if "\\backups\\" in sp.lower() or "\\runtime\\" in sp.lower() or "\\models\\" in sp.lower():
                continue
            if es_ruta_secreta(p)[0] or sp in vistos:
                continue
            vistos.add(sp)
            resultados.append({"ruta": sp, "nombre": p.name, "tipo": "carpeta" if p.is_dir() else "archivo", "fuente": "rglob"})
            if len(resultados) >= max_res:
                break
    except Exception:
        pass
    return {"consulta": consulta, "resultados": resultados}


def _h_archivo_leer(args: dict[str, Any]) -> dict[str, Any]:
    ruta = _resolver_ruta_segura(str(args.get("ruta") or ""))
    if not ruta.exists() or not ruta.is_file():
        raise FileNotFoundError(f"Archivo no encontrado: {ruta}")
    conf = leer_config()
    max_bytes = min(int(args.get("max_bytes", conf.get("max_bytes_lectura", 131072))), 262144)
    tam = ruta.stat().st_size
    linea_inicio = max(1, int(args.get("linea_inicio", 1)))
    max_lineas = max(1, min(int(args.get("max_lineas", 250)), 800))
    raw = ruta.read_bytes()[:max_bytes]
    if b"\x00" in raw[:4096]:
        raise ValueError("El archivo parece binario y no se puede leer como texto.")
    texto = raw.decode("utf-8", errors="replace")
    lineas = texto.splitlines()
    sub = lineas[linea_inicio - 1 : linea_inicio - 1 + max_lineas]
    contenido = redactar_texto("\n".join(sub))
    return {
        "ruta": str(ruta),
        "bytes_totales": tam,
        "linea_inicio": linea_inicio,
        "lineas_devueltas": len(sub),
        "truncado": tam > max_bytes or (linea_inicio - 1 + len(sub)) < len(lineas),
        "contenido": contenido,
    }


def _dentro_de_area_trabajo(ruta: Path) -> bool:
    abs_low = str(ruta.resolve(strict=False)).lower()
    seguras = (
        str(DIR_TEMP).lower(),
        str(RAIZ / "datos" / "temporales").lower(),
        str(RAIZ / "Descargas +").lower(),
    )
    return any(abs_low == s or abs_low.startswith(s + "\\") for s in seguras)


def _h_archivo_escribir(args: dict[str, Any]) -> dict[str, Any]:
    conf = leer_config()
    if conf.get("solo_lectura"):
        raise PermissionError("Modo solo_lectura activo: no se permite escribir archivos.")
    ruta = _resolver_ruta_segura(str(args.get("ruta") or ""), para_escritura=True)
    contenido = args.get("contenido")
    if not isinstance(contenido, str):
        raise ValueError("'contenido' debe ser texto.")
    if len(contenido.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Contenido excede el limite de 2 MB.")
    sobrescribir = bool(args.get("sobrescribir", True))
    if ruta.exists() and not sobrescribir:
        raise FileExistsError(f"El archivo ya existe y sobrescribir=false: {ruta}")
    if not _dentro_de_area_trabajo(ruta):
        _exigir_aprobacion("chispa_archivo_escribir", f"Escribir archivo fuera de temporales: {ruta}", args)
    respaldo = _respaldar_antes_de_editar(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido, encoding="utf-8")
    return {
        "escrito": True,
        "ruta": str(ruta),
        "bytes": len(contenido.encode("utf-8")),
        "respaldo": respaldo,
    }


def _h_archivo_editar(args: dict[str, Any]) -> dict[str, Any]:
    conf = leer_config()
    if conf.get("solo_lectura"):
        raise PermissionError("Modo solo_lectura activo: no se permite editar archivos.")
    ruta = _resolver_ruta_segura(str(args.get("ruta") or ""), para_escritura=True)
    if not ruta.exists() or not ruta.is_file():
        raise FileNotFoundError(f"Archivo no encontrado: {ruta}")
    buscar = args.get("buscar")
    reemplazar = args.get("reemplazar")
    if not isinstance(buscar, str) or not buscar:
        raise ValueError("'buscar' es obligatorio.")
    if not isinstance(reemplazar, str):
        raise ValueError("'reemplazar' debe ser texto.")
    if not _dentro_de_area_trabajo(ruta):
        _exigir_aprobacion("chispa_archivo_editar", f"Editar archivo: {ruta}", args)
    actual = ruta.read_text(encoding="utf-8")
    todas = bool(args.get("todas_ocurrencias", False))
    from . import codex as _codex_edit
    nuevo, reemplazos, modo_match = _codex_edit.aplicar_reemplazo_resiliente(actual, buscar, reemplazar, todas=todas)
    if nuevo is None:
        raise ValueError(modo_match)
    respaldo = _respaldar_antes_de_editar(ruta)
    ruta.write_text(nuevo, encoding="utf-8")
    check = _codex_edit.verificar_sintaxis_archivo(ruta)
    res_out: dict[str, Any] = {
        "editado": True,
        "ruta": str(ruta),
        "reemplazos": reemplazos,
        "coincidencia": modo_match,
        "respaldo": respaldo,
    }
    if check.get("verificado"):
        res_out["sintaxis_ok"] = bool(check.get("ok"))
        res_out["sintaxis_detalle"] = check.get("detalle", "")
    return res_out


def _h_archivo_borrar(args: dict[str, Any]) -> dict[str, Any]:
    conf = leer_config()
    if conf.get("solo_lectura"):
        raise PermissionError("Modo solo_lectura activo: no se permite borrar archivos.")
    ruta = _resolver_ruta_segura(str(args.get("ruta") or ""), para_escritura=True)
    if not ruta.exists():
        raise FileNotFoundError(f"Archivo no encontrado: {ruta}")
    if ruta.is_dir():
        raise PermissionError("Por seguridad, chispa_archivo_borrar solo borra archivos individuales, no carpetas.")
    _exigir_aprobacion("chispa_archivo_borrar", f"Borrar archivo {ruta}", args)
    respaldo = _respaldar_antes_de_editar(ruta)
    ruta.unlink()
    return {"borrado": True, "ruta": str(ruta), "respaldo": respaldo}


def _h_powershell(args: dict[str, Any]) -> dict[str, Any]:
    comando = str(args.get("comando") or "").strip()
    if not comando:
        raise ValueError("'comando' es obligatorio.")
    clase, razon = clasificar_powershell(comando)
    if clase == "prohibido":
        raise PermissionError(razon)
    conf = leer_config()
    if clase != "solo_lectura":
        if conf.get("solo_lectura"):
            raise PermissionError(f"Modo solo_lectura activo. {razon}")
        _exigir_aprobacion("chispa_powershell", f"Ejecutar comando PowerShell: {comando[:140]}", args)
    cwd_raw = str(args.get("directorio") or RAIZ)
    cwd = _resolver_ruta_segura(cwd_raw)
    if not cwd.is_dir():
        raise ValueError(f"Directorio de trabajo invalido: {cwd}")
    timeout = max(2, min(int(args.get("timeout", conf.get("timeout_shell", 20))), 60))
    exe = str(PWSH if PWSH.exists() else Path("powershell.exe"))
    proc = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-Command", comando],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return {
        "clasificacion": clase,
        "exit_code": proc.returncode,
        "stdout": redactar_texto(proc.stdout)[:16000],
        "stderr": redactar_texto(proc.stderr)[:4000],
    }


def _listar_procesos_nativo(filtro: str = "") -> str:
    """Fallback nativo Windows 11 con tasklist CSV cuando psutil no esta instalado."""
    proc = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or "tasklist fallo")
    flt = filtro.strip().lower()
    filas = []
    reader = csv.reader(io.StringIO(proc.stdout))
    for row in reader:
        if len(row) < 5:
            continue
        nombre, pid, _ses, _num, mem = row[0], row[1], row[2], row[3], row[4]
        if flt and flt not in nombre.lower():
            continue
        filas.append(f"{pid}\t{mem}\t{nombre}")
    return f"{len(filas)} procesos (mostrando {min(40, len(filas))})\nPID\tMEM\tNOMBRE\n" + "\n".join(filas[:40])


def _info_sistema_nativo() -> dict[str, Any]:
    """Fallback nativo Windows 11 sin psutil."""
    class _MEMSTAT(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_uint32),
            ("dwMemoryLoad", ctypes.c_uint32),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    ms = _MEMSTAT()
    ms.dwLength = ctypes.sizeof(_MEMSTAT)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
    disco = shutil.disk_usage(RAIZ)
    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "ram_total_gb": round(ms.ullTotalPhys / (1024 ** 3), 2),
        "ram_disponible_gb": round(ms.ullAvailPhys / (1024 ** 3), 2),
        "ram_uso_pct": ms.dwMemoryLoad,
        "disco_libre_gb": round(disco.free / (1024 ** 3), 2),
        "disco_total_gb": round(disco.total / (1024 ** 3), 2),
    }


def _limpiar_html_texto(bruto: str) -> str:
    sin_scripts = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", bruto)
    sin_tags = re.sub(r"<[^>]+>", " ", sin_scripts)
    return re.sub(r"\s+", " ", html.unescape(sin_tags)).strip()


def _ssl_context_seguro() -> ssl.SSLContext:
    """Construye SSLContext verificando certificados con CA bundle disponible en Matick o Windows."""
    candidatos = [
        Path(os.environ["SSL_CERT_FILE"]) if os.environ.get("SSL_CERT_FILE") else None,
        RAIZ / "Mascotas" / "mini-matick" / "voz" / "venv-neural" / "Lib" / "site-packages" / "certifi" / "cacert.pem",
        RAIZ / "Motores de Inferencia" / "omniparser" / "venv" / "Lib" / "site-packages" / "certifi" / "cacert.pem",
        RAIZ / "datos" / "configuracion" / "cacert.pem",
    ]
    for c in candidatos:
        if c and c.is_file():
            return ssl.create_default_context(cafile=str(c))
    ctx = ssl.create_default_context()
    try:
        pems = []
        for store in ("ROOT", "CA"):
            for der, enc, _ in ssl.enum_certificates(store):
                if enc == "x509_asn":
                    pems.append(ssl.DER_cert_to_PEM_cert(der))
        if pems:
            ctx.load_verify_locations(cadata="\n".join(pems))
    except Exception:
        pass
    return ctx


def _h_aplicaciones(args: dict[str, Any]) -> dict[str, Any]:
    accion = str(args.get("accion") or "").strip().lower()
    if accion not in {"listar_procesos", "listar_instaladas", "info_sistema", "abrir", "cerrar"}:
        raise ValueError("accion invalida. Usa: listar_procesos, listar_instaladas, info_sistema, abrir, cerrar.")
    sistema, _pantalla, _entrada = _obtener_cursor()
    filtro = str(args.get("filtro") or "")
    if accion == "listar_procesos":
        try:
            return {"resultado": redactar_texto(str(sistema.call("proceso_listar", {"filtro": filtro})))}
        except ModuleNotFoundError:
            return {"resultado": redactar_texto(_listar_procesos_nativo(filtro)), "origen": "tasklist"}
    if accion == "listar_instaladas":
        return {"resultado": redactar_texto(str(sistema.call("app_listar_instaladas", {"filtro": filtro})))}
    if accion == "info_sistema":
        try:
            return {"resultado": redactar_obj(sistema.call("sistema_info", {}))}
        except ModuleNotFoundError:
            return {"resultado": _info_sistema_nativo(), "origen": "win32-nativo"}

    conf = leer_config()
    if conf.get("solo_lectura"):
        raise PermissionError(f"Modo solo_lectura activo: '{accion}' requiere operaciones habilitadas.")

    if accion == "abrir":
        objetivo = str(args.get("objetivo") or args.get("nombre") or "").strip()
        if not objetivo:
            raise ValueError("'objetivo' es obligatorio para abrir.")
        if any(x in objetivo.lower() for x in ("regedit", "diskpart", "bcdedit", "powershell", "cmd.exe")):
            _exigir_aprobacion("chispa_aplicaciones", f"Abrir herramienta administrativa/shell: {objetivo}", args)
        return {"resultado": redactar_texto(str(sistema.call("app_abrir", {"nombre": objetivo})))}

    # cerrar
    pid = args.get("pid")
    nombre = str(args.get("nombre") or args.get("objetivo") or "").strip()
    if not pid and not nombre:
        raise ValueError("Debes indicar 'pid' o 'nombre' para cerrar.")
    if any(p in nombre.lower() for p in ("lsass", "csrss", "wininit", "svchost", "explorer", "matick")):
        raise PermissionError(f"No se permite cerrar procesos criticos del sistema o Matick ({nombre}).")
    _exigir_aprobacion("chispa_aplicaciones", f"Cerrar proceso pid={pid} nombre={nombre}", args)
    payload: dict[str, Any] = {}
    if pid is not None:
        payload["pid"] = int(pid)
    if nombre:
        payload["nombre"] = nombre
    try:
        return {"resultado": redactar_texto(str(sistema.call("proceso_cerrar", payload)))}
    except ModuleNotFoundError:
        cmd = ["taskkill", "/F"]
        if pid is not None:
            cmd += ["/PID", str(int(pid))]
        else:
            exe_name = nombre if nombre.lower().endswith(".exe") else f"{nombre}.exe"
            cmd += ["/IM", exe_name]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr or proc.stdout or "taskkill fallo")
        return {"resultado": redactar_texto(proc.stdout.strip()), "origen": "taskkill"}


def _h_escritorio(args: dict[str, Any]) -> dict[str, Any]:
    accion = str(args.get("accion") or "").strip().lower()
    acciones_lectura = {"ver_pantalla", "listar_ventanas", "controles_ventana", "posicion_raton", "leer_portapapeles"}
    acciones_control = {"activar_ventana", "clic", "mover_raton", "escribir", "tecla", "escribir_portapapeles"}
    if accion not in acciones_lectura and accion not in acciones_control:
        raise ValueError(f"accion invalida para escritorio: {accion}")

    _sistema, pantalla, entrada = _obtener_cursor()
    if accion == "ver_pantalla":
        try:
            res = pantalla.call("pantalla_ver", {k: v for k, v in args.items() if k in {"monitor", "escala"}})
            return {"captura_disponible": True, "resultado": "Captura realizada.", "detalle_tipo": type(res).__name__, "bloques": len(res) if isinstance(res, list) else 1}
        except RuntimeError as exc:
            return {"captura_disponible": False, "motivo": redactar_texto(str(exc))}
    if accion == "listar_ventanas":
        return {"ventanas": redactar_obj(pantalla.call("ventana_listar", {"filtro": args.get("filtro", "")}))}
    if accion == "controles_ventana":
        return {"controles": redactar_obj(pantalla.call("ventana_controles", {"titulo": str(args.get("titulo") or "")}))}
    if accion == "posicion_raton":
        return {"posicion": entrada.call("raton_posicion", {})}
    if accion == "leer_portapapeles":
        return {"contenido": redactar_texto(str(entrada.call("portapapeles_leer", {})))}

    conf = leer_config()
    if conf.get("solo_lectura"):
        raise PermissionError(f"Modo solo_lectura activo: '{accion}' controla el escritorio y esta desactivado.")

    if accion == "activar_ventana":
        titulo = str(args.get("titulo") or "").strip()
        if not titulo:
            raise ValueError("'titulo' obligatorio.")
        return {"resultado": redactar_obj(pantalla.call("ventana_activar", {"titulo": titulo}))}
    if accion == "mover_raton":
        return {"resultado": redactar_obj(entrada.call("raton_mover", {"x": int(args["x"]), "y": int(args["y"])}))}
    if accion == "clic":
        payload = {"x": int(args["x"]), "y": int(args["y"]), "boton": str(args.get("boton", "izquierdo"))}
        if "doble" in args:
            payload["doble"] = bool(args["doble"])
        return {"resultado": redactar_obj(entrada.call("raton_clic", payload))}
    if accion == "escribir":
        texto = str(args.get("texto") or "")
        if _RE_SECRETO_TEXTO.search(texto):
            _exigir_aprobacion("chispa_escritorio", "Escribir texto sensible en escritorio.", args)
        return {"resultado": redactar_obj(entrada.call("teclado_escribir", {"texto": texto}))}
    if accion == "escribir_portapapeles":
        texto = str(args.get("texto") or "")
        return {"resultado": redactar_obj(entrada.call("portapapeles_escribir", {"texto": texto}))}
    # tecla
    teclas = str(args.get("teclas") or "").strip().lower().replace(" ", "")
    if not teclas:
        raise ValueError("'teclas' obligatorio.")
    if teclas in _TECLAS_PROHIBIDAS:
        raise PermissionError(f"Combinacion de teclas bloqueada permanentemente ({teclas}).")
    if teclas in _TECLAS_APROBACION:
        _exigir_aprobacion("chispa_escritorio", f"Enviar atajo sensible '{teclas}'", args)
    return {"resultado": redactar_obj(entrada.call("teclado_tecla", {"tecla": teclas}))}


def _h_navegador(args: dict[str, Any]) -> dict[str, Any]:
    accion = str(args.get("accion") or "buscar_web").strip().lower()
    if accion not in {"buscar_web", "leer_url", "abrir_url", "accion_pestana"}:
        raise ValueError("accion invalida. Usa: buscar_web, leer_url, abrir_url, accion_pestana.")
    sistema, _pantalla, _entrada = _obtener_cursor()
    if accion == "buscar_web":
        consulta = str(args.get("consulta") or "").strip()
        if not consulta:
            raise ValueError("'consulta' es obligatoria.")
        lim = max(1, min(int(args.get("limite", 5)), 10))
        try:
            res = sistema.call("web_buscar", {"consulta": consulta, "limite": lim})
            return {"consulta": consulta, "resultados": redactar_obj(res)}
        except ModuleNotFoundError:
            url_q = "https://html.duckduckgo.com/html/?" + urlencode({"q": consulta})
            req = Request(url_q, headers={"User-Agent": "Mozilla/5.0 MatickChispa/1.0"})
            with urlopen(req, timeout=15, context=_ssl_context_seguro()) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            enlaces = re.findall(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw, re.I | re.S)
            resultados = [
                {"titulo": _limpiar_html_texto(tit), "url": html.unescape(href)}
                for href, tit in enlaces[:lim]
            ]
            return {"consulta": consulta, "resultados": resultados, "origen": "urllib-ddg"}
    if accion == "leer_url":
        url = _validar_url_segura(str(args.get("url") or ""))
        try:
            res = sistema.call("web_leer", {"url": url})
            return {"url": url, "contenido": redactar_texto(str(res))[:16000]}
        except ModuleNotFoundError:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0 MatickChispa/1.0"})
            with urlopen(req, timeout=20, context=_ssl_context_seguro()) as resp:
                final_url = _validar_url_segura(resp.geturl())
                raw = resp.read(262144).decode("utf-8", errors="replace")
            return {"url": final_url, "contenido": redactar_texto(_limpiar_html_texto(raw))[:16000], "origen": "urllib"}

    conf = leer_config()
    if conf.get("solo_lectura"):
        raise PermissionError(f"Modo solo_lectura activo: '{accion}' requiere operaciones habilitadas.")
    _indice, equipo = _obtener_servicios()
    if accion == "abrir_url":
        url = _validar_url_segura(str(args.get("url") or ""))
        return {"resultado": equipo.navegador("abrir", url)}
    comando = str(args.get("comando") or "").strip()
    if not comando:
        raise ValueError("'comando' obligatorio para accion_pestana.")
    return {"resultado": equipo.nav_comando(comando, str(args.get("texto") or ""))}


def _h_search(args: dict[str, Any]) -> dict[str, Any]:
    """Herramienta compatible con OpenAI ChatGPT MCP (`search`)."""
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("'query' es obligatorio.")
    limit = max(1, min(int(args.get("limit", 8)), 20))
    items: list[dict[str, str]] = []

    try:
        arch = _h_archivo_buscar({"consulta": query, "max_resultados": limit})
        for r in arch.get("resultados", []):
            ruta = str(r.get("ruta", ""))
            eid = "file:" + quote(ruta, safe="")
            items.append({
                "id": eid,
                "title": str(r.get("nombre") or Path(ruta).name),
                "url": f"matick://archivo/{quote(ruta, safe='')}",
                "text": str(r.get("snippet") or ruta),
            })
    except Exception:
        pass

    try:
        mem = _h_memoria({"accion": "buscar", "texto": query, "limite": 5})
        for rec in mem.get("recuerdos", []):
            if not isinstance(rec, dict):
                continue
            mid = rec.get("id", "")
            items.append({
                "id": f"mem:{mid}",
                "title": f"Memoria [{rec.get('etiqueta', 'general')}] #{mid}",
                "url": f"matick://memoria/{mid}",
                "text": str(rec.get("texto", ""))[:300],
            })
    except Exception:
        pass

    try:
        rag_res = _h_memoria({"accion": "buscar_rag", "texto": query, "limite": 5})
        for h in rag_res.get("resultados", []):
            src = str(h.get("source") or "")
            items.append({
                "id": "file:" + quote(src, safe="") if Path(src).exists() else f"rag:{quote(src, safe='')}",
                "title": str(h.get("title") or h.get("collection_name") or src),
                "url": f"matick://rag/{quote(src, safe='')}",
                "text": str(h.get("snippet") or "")[:350],
            })
    except Exception:
        pass

    return {"results": items[:limit]}


def _h_fetch(args: dict[str, Any]) -> dict[str, Any]:
    """Herramienta compatible con OpenAI ChatGPT MCP (`fetch`)."""
    item_id = str(args.get("id") or "").strip()
    if not item_id:
        raise ValueError("'id' es obligatorio.")
    if item_id.startswith("file:"):
        ruta = unquote(item_id[5:])
        data = _h_archivo_leer({"ruta": ruta, "max_lineas": 200})
        return {
            "id": item_id,
            "title": Path(ruta).name,
            "url": f"matick://archivo/{quote(ruta, safe='')}",
            "text": data["contenido"],
            "metadata": {"ruta": data["ruta"], "bytes": data["bytes_totales"]},
        }
    if item_id.startswith("mem:"):
        mid = item_id[4:]
        mem = _memoria_sqlite_fallback("listar", "", 50)
        for r in mem.get("recuerdos", []):
            if str(r.get("id")) == mid:
                return {
                    "id": item_id,
                    "title": f"Memoria #{mid}",
                    "url": f"matick://memoria/{mid}",
                    "text": r.get("texto", ""),
                    "metadata": {"etiqueta": r.get("etiqueta"), "creado": r.get("creado")},
                }
        raise FileNotFoundError(f"Recuerdo no encontrado: {mid}")
    if item_id.startswith("rag:"):
        src = unquote(item_id[4:])
        if Path(src).exists():
            data = _h_archivo_leer({"ruta": src, "max_lineas": 200})
            return {"id": item_id, "title": Path(src).name, "url": f"matick://rag/{quote(src, safe='')}", "text": data["contenido"]}
    raise ValueError(f"Formato o ID no encontrado: {item_id}")


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]
    required: tuple[str, ...]
    read_only: bool
    handler: Callable[[dict[str, Any]], dict[str, Any]]


TOOLS: list[ToolDef] = [
    ToolDef(
        name="chispa_estado",
        description="Consulta el estado de Matick Chispa Bridge, modo solo_lectura, Matick API 8787, modelo activo, Tailscale y OpenAI Tunnel.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        required=(),
        read_only=True,
        handler=_h_estado,
    ),
    ToolDef(
        name="chispa_chat",
        description="Envia una consulta o conversacion al modelo activo en Matick Studio LM (127.0.0.1:8787/v1/chat/completions, ej. Gemma 4 E2B Mexicano V3).",
        input_schema={
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Mensaje para el modelo local de Matick."},
                "sistema": {"type": "string", "description": "Prompt de sistema opcional."},
                "mensajes": {"type": "array", "description": "Historial opcional [{role, content}]."},
                "modelo": {"type": "string", "description": "Clave de modelo opcional (si se omite usa el cargado)."},
                "modo": {"type": "string", "enum": ["chat", "trabajo"], "description": "Modo de respuesta."},
                "temperatura": {"type": "number"},
                "max_tokens": {"type": "integer"},
            },
            "additionalProperties": False,
        },
        required=(),
        read_only=True,
        handler=_h_chat,
    ),
    ToolDef(
        name="chispa_memoria",
        description="Consulta o guarda recuerdos en memoria semantica (EmbeddingGemma 2) y RAGs de Matick Studio LM.",
        input_schema={
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["buscar", "listar", "guardar", "buscar_rag", "preguntar_carpeta"]},
                "texto": {"type": "string", "description": "Texto a buscar o guardar."},
                "consulta": {"type": "string", "description": "Alias de texto para busquedas."},
                "etiqueta": {"type": "string"},
                "coleccion": {"type": "string"},
                "carpeta": {"type": "string"},
                "limite": {"type": "integer"},
            },
            "required": ["accion"],
            "additionalProperties": False,
        },
        required=("accion",),
        read_only=True,
        handler=_h_memoria,
    ),
    ToolDef(
        name="chispa_archivo_listar",
        description="Lista archivos y carpetas en Windows 11 bloqueando credenciales y datos de salud.",
        input_schema={
            "type": "object",
            "properties": {
                "ruta": {"type": "string"},
                "max_entradas": {"type": "integer"},
                "incluir_ocultos": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        required=(),
        read_only=True,
        handler=_h_archivo_listar,
    ),
    ToolDef(
        name="chispa_archivo_buscar",
        description="Busca archivos por nombre o contenido indexado en Matick FileIndex.",
        input_schema={
            "type": "object",
            "properties": {
                "consulta": {"type": "string"},
                "carpeta": {"type": "string"},
                "max_resultados": {"type": "integer"},
            },
            "required": ["consulta"],
            "additionalProperties": False,
        },
        required=("consulta",),
        read_only=True,
        handler=_h_archivo_buscar,
    ),
    ToolDef(
        name="chispa_archivo_leer",
        description="Lee un archivo de texto con limite seguro y bloqueo automatico de secretos o salud.",
        input_schema={
            "type": "object",
            "properties": {
                "ruta": {"type": "string"},
                "linea_inicio": {"type": "integer"},
                "max_lineas": {"type": "integer"},
                "max_bytes": {"type": "integer"},
            },
            "required": ["ruta"],
            "additionalProperties": False,
        },
        required=("ruta",),
        read_only=True,
        handler=_h_archivo_leer,
    ),
    ToolDef(
        name="chispa_archivo_escribir",
        description="Crea o sobrescribe un archivo (requiere solo_lectura=false; fuera de temporales exige codigo_aprobacion).",
        input_schema={
            "type": "object",
            "properties": {
                "ruta": {"type": "string"},
                "contenido": {"type": "string"},
                "sobrescribir": {"type": "boolean"},
                "codigo_aprobacion": {"type": "string"},
            },
            "required": ["ruta", "contenido"],
            "additionalProperties": False,
        },
        required=("ruta", "contenido"),
        read_only=False,
        handler=_h_archivo_escribir,
    ),
    ToolDef(
        name="chispa_archivo_editar",
        description="Edita un archivo mediante reemplazo exacto seguro con respaldo previo.",
        input_schema={
            "type": "object",
            "properties": {
                "ruta": {"type": "string"},
                "buscar": {"type": "string"},
                "reemplazar": {"type": "string"},
                "todas_ocurrencias": {"type": "boolean"},
                "codigo_aprobacion": {"type": "string"},
            },
            "required": ["ruta", "buscar", "reemplazar"],
            "additionalProperties": False,
        },
        required=("ruta", "buscar", "reemplazar"),
        read_only=False,
        handler=_h_archivo_editar,
    ),
    ToolDef(
        name="chispa_archivo_borrar",
        description="Elimina un archivo individual tras respaldo y con codigo_aprobacion explicito de un solo uso.",
        input_schema={
            "type": "object",
            "properties": {
                "ruta": {"type": "string"},
                "codigo_aprobacion": {"type": "string"},
            },
            "required": ["ruta"],
            "additionalProperties": False,
        },
        required=("ruta",),
        read_only=False,
        handler=_h_archivo_borrar,
    ),
    ToolDef(
        name="chispa_powershell",
        description="Ejecuta PowerShell controlado en Windows 11. Consultas seguras pasan en solo lectura; cambios piden codigo_aprobacion.",
        input_schema={
            "type": "object",
            "properties": {
                "comando": {"type": "string"},
                "directorio": {"type": "string"},
                "timeout": {"type": "integer"},
                "codigo_aprobacion": {"type": "string"},
            },
            "required": ["comando"],
            "additionalProperties": False,
        },
        required=("comando",),
        read_only=False,
        handler=_h_powershell,
    ),
    ToolDef(
        name="chispa_aplicaciones",
        description="Lista procesos, aplicaciones instaladas o info del sistema, y abre o cierra aplicaciones bajo control de permisos.",
        input_schema={
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["listar_procesos", "listar_instaladas", "info_sistema", "abrir", "cerrar"]},
                "filtro": {"type": "string"},
                "objetivo": {"type": "string"},
                "nombre": {"type": "string"},
                "pid": {"type": "integer"},
                "codigo_aprobacion": {"type": "string"},
            },
            "required": ["accion"],
            "additionalProperties": False,
        },
        required=("accion",),
        read_only=False,
        handler=_h_aplicaciones,
    ),
    ToolDef(
        name="chispa_escritorio",
        description="Inspecciona o controla pantalla, ventanas, raton, teclado y portapapeles de Windows 11 reutilizando cursor-mcp.",
        input_schema={
            "type": "object",
            "properties": {
                "accion": {
                    "type": "string",
                    "enum": [
                        "ver_pantalla", "listar_ventanas", "controles_ventana", "posicion_raton", "leer_portapapeles",
                        "activar_ventana", "clic", "mover_raton", "escribir", "tecla", "escribir_portapapeles",
                    ],
                },
                "filtro": {"type": "string"},
                "titulo": {"type": "string"},
                "monitor": {"type": "integer"},
                "escala": {"type": "number"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "boton": {"type": "string"},
                "doble": {"type": "boolean"},
                "texto": {"type": "string"},
                "teclas": {"type": "string"},
                "codigo_aprobacion": {"type": "string"},
            },
            "required": ["accion"],
            "additionalProperties": False,
        },
        required=("accion",),
        read_only=False,
        handler=_h_escritorio,
    ),
    ToolDef(
        name="chispa_navegador",
        description="Busca en web, lee URL publica segura o abre paginas en el navegador del equipo.",
        input_schema={
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["buscar_web", "leer_url", "abrir_url", "accion_pestana"]},
                "consulta": {"type": "string"},
                "url": {"type": "string"},
                "comando": {"type": "string"},
                "texto": {"type": "string"},
                "limite": {"type": "integer"},
            },
            "required": ["accion"],
            "additionalProperties": False,
        },
        required=("accion",),
        read_only=False,
        handler=_h_navegador,
    ),
    ToolDef(
        name="search",
        description="Busca en archivos, memoria Gemma y RAGs de Matick (formato compatible con ChatGPT MCP search).",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        required=("query",),
        read_only=True,
        handler=_h_search,
    ),
    ToolDef(
        name="fetch",
        description="Recupera el contenido completo de un resultado devuelto por search (formato ChatGPT MCP fetch).",
        input_schema={
            "type": "object",
            "properties": {
                "id": {"type": "string"},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        required=("id",),
        read_only=True,
        handler=_h_fetch,
    ),
]

TOOLS_BY_NAME: dict[str, ToolDef] = {t.name: t for t in TOOLS}


def listar_herramientas_mcp() -> list[dict[str, Any]]:
    """Devuelve catalogo en formato oficial MCP tools/list."""
    return [
        {
            "name": t.name,
            "description": t.description,
            "inputSchema": t.input_schema,
            "annotations": {"readOnlyHint": t.read_only},
        }
        for t in TOOLS
    ]


def validar_argumentos(tool: ToolDef, args: Any) -> dict[str, Any]:
    """Valida tipos basicos, campos requeridos y rechaza propiedades desconocidas."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError("Los argumentos de la herramienta deben ser un objeto JSON.")
    props = tool.input_schema.get("properties", {})
    desconocidos = set(args.keys()) - set(props.keys())
    if desconocidos:
        raise ValueError(f"Parametros no permitidos para {tool.name}: {', '.join(sorted(desconocidos))}")
    for req in tool.required:
        if req not in args or args[req] is None or (isinstance(args[req], str) and not args[req].strip()):
            raise ValueError(f"Falta parametro obligatorio '{req}' en {tool.name}.")
    for k, v in args.items():
        if v is None:
            continue
        espec = props.get(k, {})
        tipo = espec.get("type")
        if tipo == "string" and not isinstance(v, str):
            raise ValueError(f"'{k}' debe ser string.")
        if tipo == "integer" and (isinstance(v, bool) or not isinstance(v, int)):
            raise ValueError(f"'{k}' debe ser integer.")
        if tipo == "number" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise ValueError(f"'{k}' debe ser number.")
        if tipo == "boolean" and not isinstance(v, bool):
            raise ValueError(f"'{k}' debe ser boolean.")
        if tipo == "array" and not isinstance(v, list):
            raise ValueError(f"'{k}' debe ser array.")
        if "enum" in espec and v not in espec["enum"]:
            raise ValueError(f"'{k}' debe ser uno de: {', '.join(espec['enum'])}")
    return args


def ejecutar_herramienta(nombre: str, argumentos: Any, origen: str = "mcp") -> dict[str, Any]:
    """Despacha cualquier herramienta MCP con guardas de parada, validacion y auditoria."""
    if RUTA_PARAR.exists():
        registrar_auditoria(nombre, {}, "bloqueado_parada", "chispa-PARAR activo", origen=origen)
        return {
            "ok": False,
            "isError": True,
            "error": "Parada de emergencia activa (chispa-PARAR).",
            "herramienta": nombre,
        }
    conf = leer_config()
    if not conf.get("habilitado", False):
        registrar_auditoria(nombre, {}, "bloqueado_deshabilitado", "Puente deshabilitado", origen=origen)
        return {"ok": False, "isError": True, "error": "Matick Chispa Bridge deshabilitado.", "herramienta": nombre}
    tool = TOOLS_BY_NAME.get(nombre)
    if not tool:
        registrar_auditoria(nombre, {}, "error_herramienta", "No existe", origen=origen)
        return {"ok": False, "isError": True, "error": f"Herramienta desconocida: {nombre}"}
    if nombre in ("chispa_powershell", "chispa_aplicaciones", "chispa_escritorio"):
        from . import server as _servidor  # la palanca «Escritorio Local» manda también sobre el puente
        if not _servidor._escritorio_activo():
            registrar_auditoria(nombre, {}, "bloqueado_palanca", "Escritorio Local apagado", origen=origen)
            return {"ok": False, "isError": True, "herramienta": nombre,
                    "error": "Escritorio Local apagado: no se ejecutan comandos, programas ni control del escritorio. "
                             "Leer, escribir archivos y programar sí está permitido."}

    try:
        args_ok = validar_argumentos(tool, argumentos)
        resultado = tool.handler(args_ok)
        registrar_auditoria(nombre, args_ok, "ok", origen=origen)
        return {"ok": True, "isError": False, "herramienta": nombre, "resultado": resultado}
    except PermissionError as exc:
        msg = str(exc)
        estado = "requiere_aprobacion" if "aprobacion explicita" in msg.lower() else "denegado"
        registrar_auditoria(nombre, argumentos if isinstance(argumentos, dict) else {}, estado, msg, origen=origen)
        return {
            "ok": False,
            "isError": True,
            "requiere_aprobacion": estado == "requiere_aprobacion",
            "error": redactar_texto(msg),
            "herramienta": nombre,
        }
    except Exception as exc:
        msg = redactar_texto(str(exc))
        registrar_auditoria(nombre, argumentos if isinstance(argumentos, dict) else {}, "error", msg, origen=origen)
        return {"ok": False, "isError": True, "error": msg, "herramienta": nombre}


def comprobar_y_habilitar_operaciones() -> dict[str, Any]:
    """Fase 1 -> Fase 2: verifica herramientas de solo lectura antes de habilitar escritura/control."""
    establecer_solo_lectura(True, "Inicio comprobacion lectura previa")
    pruebas = [
        ("chispa_estado", {}),
        ("chispa_archivo_listar", {"ruta": str(RAIZ / "docs"), "max_entradas": 5}),
        ("chispa_powershell", {"comando": "Get-Date -Format o"}),
        ("chispa_aplicaciones", {"accion": "listar_procesos", "filtro": "python"}),
    ]
    detalles = []
    todo_ok = True
    for nombre, args in pruebas:
        res = ejecutar_herramienta(nombre, args, origen="autocomprobacion")
        ok = bool(res.get("ok"))
        detalles.append({"herramienta": nombre, "ok": ok, "error": res.get("error", "")})
        if not ok:
            todo_ok = False
    if todo_ok:
        guardar_config({"solo_lectura": False, "ultima_prueba_lectura": _ahora_iso()})
        registrar_auditoria("habilitar_operaciones", {}, "ok", "Lectura verificada; solo_lectura=false", origen="cli")
    return {"solo_lectura_verificada": todo_ok, "solo_lectura": not todo_ok, "pruebas": detalles}


def manejar_api_http(server: Any, metodo: str, ruta: str, data: dict[str, Any] | None = None) -> tuple[HTTPStatus, dict[str, Any]]:
    """Endpoints locales opcionales /v1/chispa para integrar en server.py."""
    if metodo == "GET":
        return HTTPStatus.OK, _h_estado({})
    body = data or {}
    accion = str(body.get("accion") or "estado").strip().lower()
    if accion == "estado":
        return HTTPStatus.OK, _h_estado({})
    if accion == "probar_lectura":
        return HTTPStatus.OK, comprobar_y_habilitar_operaciones()
    if accion == "solo_lectura":
        return HTTPStatus.OK, establecer_solo_lectura(bool(body.get("activo", True)), "API /v1/chispa")
    if accion == "aprobar":
        h = str(body.get("herramienta") or "*").strip()
        return HTTPStatus.OK, generar_codigo_aprobacion(h, str(body.get("motivo") or ""))
    if accion == "revocar":
        return HTTPStatus.OK, revocar_acceso(bool(body.get("eliminar_openai", False)))
    if accion == "reactivar":
        return HTTPStatus.OK, reactivar_acceso(bool(body.get("regenerar_token", True)))
    return HTTPStatus.BAD_REQUEST, {"error": f"Accion /v1/chispa desconocida: {accion}"}
