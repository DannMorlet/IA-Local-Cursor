"""Puente entre Matick Studio LM y Hermes Agent (tools\\hermes / AppData\\Local\\hermes).

Permite usar Hermes Agent v0.23+ directamente:
  - Como agente desde Trabajo (botón «Hermes» entre Enrutador y Sub-Agentes).
  - Desde su vista propia en la barra lateral (#view-hermes) con pasos en vivo.
  - Conectado al servidor local de Matick (http://127.0.0.1:8787/v1) o al perfil propio de Hermes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import api_externa, codex, envivo

_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOCK = threading.RLock()
_TRABAJANDO = False
_VERSION_CACHE: dict[str, str] = {"bin": "", "ver": ""}


def _localappdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def home_hermes(raiz: Path) -> Path:
    """Directorio home efectivo de Hermes (prioriza tools\\hermes\\hermes-local dentro de Matick)."""
    for cand in (
        raiz / "tools" / "hermes" / "hermes-local",
        raiz / "tools" / "hermes" / "home",
        _localappdata() / "hermes",
    ):
        if cand.exists():
            return cand
    return _localappdata() / "hermes"


def binario(raiz: Path) -> Path | None:
    """Localiza hermes.exe en tools\\hermes o en %LOCALAPPDATA%\\hermes\\bin."""
    for cand in (
        raiz / "tools" / "hermes" / "bin" / "hermes.exe",
        raiz / "tools" / "hermes" / "hermes-local" / "bin" / "hermes.exe",
        _localappdata() / "hermes" / "bin" / "hermes.exe",
    ):
        if cand.is_file():
            return cand
    return None


def instalado(raiz: Path) -> bool:
    return binario(raiz) is not None


def _entorno_limpio() -> dict[str, str]:
    """Limpia variables de Python 3.15 de Matick para que Hermes use su Python 3.14."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV"))}
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["NO_COLOR"] = "1"
    return env


def _ruta_config(raiz: Path) -> Path:
    return raiz / "datos" / "configuracion" / "hermes.json"


_DEFECTO_CFG: dict[str, Any] = {
    "proveedor": "matick",   # matick | perfil
    "modelo": "",            # vacío = usa el modelo cargado/preferido de Matick
    "razonamiento": "medium",
    "max_turns": 40,
    "yolo": True,
    "toolsets": "",
}


def leer_config(raiz: Path) -> dict[str, Any]:
    cfg = dict(_DEFECTO_CFG)
    try:
        raw = json.loads(_ruta_config(raiz).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k in _DEFECTO_CFG:
                if k in raw:
                    cfg[k] = raw[k]
    except (OSError, ValueError, TypeError):
        pass
    if cfg.get("proveedor") not in ("matick", "perfil"):
        cfg["proveedor"] = "matick"
    if cfg.get("razonamiento") not in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
        cfg["razonamiento"] = "medium"
    try:
        cfg["max_turns"] = max(1, min(150, int(cfg.get("max_turns") or 40)))
    except (TypeError, ValueError):
        cfg["max_turns"] = 40
    cfg["yolo"] = bool(cfg.get("yolo", True))
    cfg["modelo"] = str(cfg.get("modelo") or "")[:180]
    cfg["toolsets"] = str(cfg.get("toolsets") or "")[:240]
    return cfg


def guardar_config(raiz: Path, cambios: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(cambios, dict):
        raise ValueError("La configuración de Hermes debe ser un objeto.")
    cfg = leer_config(raiz)
    if "proveedor" in cambios:
        prov = str(cambios["proveedor"] or "").strip().lower()
        if prov not in ("matick", "perfil"):
            raise ValueError("El proveedor de Hermes debe ser matick o perfil.")
        cfg["proveedor"] = prov
    if "modelo" in cambios:
        cfg["modelo"] = str(cambios["modelo"] or "").strip()[:180]
    if "razonamiento" in cambios:
        raz = str(cambios["razonamiento"] or "").strip().lower()
        if raz not in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("Nivel de razonamiento inválido para Hermes.")
        cfg["razonamiento"] = raz
    if "max_turns" in cambios:
        cfg["max_turns"] = max(1, min(150, int(cambios["max_turns"])))
    if "yolo" in cambios:
        cfg["yolo"] = bool(cambios["yolo"])
    if "toolsets" in cambios:
        cfg["toolsets"] = str(cambios["toolsets"] or "").strip()[:240]

    ruta = _ruta_config(raiz)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(ruta)
    return cfg


def _leer_yaml_resumen(home: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "model_default": "",
        "provider": "",
        "base_url": "",
        "mcps": [],
        "plugins": [],
    }
    p = home / "config.yaml"
    if not p.is_file():
        return info
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return info

    seccion = ""
    for ln in lines:
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if not ln.startswith(" ") and ":" in ln:
            seccion = ln.split(":", 1)[0].strip()
            continue
        if seccion == "model":
            m_def = re.match(r"^\s{2}(?:default|model):\s*[\"']?([^\"'#\r\n]+)", ln)
            m_prv = re.match(r"^\s{2}provider:\s*[\"']?([^\"'#\r\n]+)", ln)
            m_url = re.match(r"^\s{2}base_url:\s*[\"']?([^\"'#\r\n]+)", ln)
            if m_def:
                info["model_default"] = m_def.group(1).strip()
            elif m_prv:
                info["provider"] = m_prv.group(1).strip()
            elif m_url:
                info["base_url"] = m_url.group(1).strip()
        elif seccion == "mcp_servers":
            m_mcp = re.match(r"^\s{2}([A-Za-z0-9._-]+):\s*(?:#.*)?$", ln)
            if m_mcp and m_mcp.group(1) not in info["mcps"]:
                info["mcps"].append(m_mcp.group(1))
        elif seccion == "plugins":
            m_pl = re.match(r"^\s{4}-\s*([A-Za-z0-9._-]+)", ln)
            if m_pl and m_pl.group(1) not in info["plugins"]:
                info["plugins"].append(m_pl.group(1))
    return info


def _version(bin_path: Path | None, raiz: Path | None = None) -> str:
    if not bin_path:
        return ""
    s = str(bin_path)
    if _VERSION_CACHE["bin"] == s and _VERSION_CACHE["ver"]:
        return _VERSION_CACHE["ver"]
    try:
        st = bin_path.stat()
        mtime_ns, sz = int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        mtime_ns, sz = 0, -1
    base = raiz if raiz is not None else Path(__file__).resolve().parents[3]
    cache_path = base / "datos" / "cache" / "hermes-version.json"
    if mtime_ns and sz >= 0:
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            if (isinstance(raw, dict) and raw.get("bin") == s and int(raw.get("mtime_ns", -1)) == mtime_ns
                    and int(raw.get("size", -2)) == sz and isinstance(raw.get("ver"), str) and raw["ver"]):
                _VERSION_CACHE.update(bin=s, ver=raw["ver"])
                return raw["ver"]
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    try:
        r = subprocess.run(
            [s, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
            env=_entorno_limpio(),
            creationflags=_SIN_VENTANA,
        )
        m = re.search(r"v\d+\.\d+\.\d+", (r.stdout or "") + (r.stderr or ""))
        ver = m.group(0) if m else (r.stdout or "").strip().splitlines()[0][:30]
    except (OSError, subprocess.SubprocessError, IndexError):
        ver = ""
    _VERSION_CACHE.update(bin=s, ver=ver)
    if ver and mtime_ns and sz >= 0:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_name(cache_path.name + ".tmp")
            tmp.write_text(json.dumps({"bin": s, "mtime_ns": mtime_ns, "size": sz, "ver": ver}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, cache_path)
        except OSError:
            pass
    return ver


def estado(raiz: Path, server: Any = None) -> dict[str, Any]:
    bin_p = binario(raiz)
    home = home_hermes(raiz)
    cfg = leer_config(raiz)
    yaml_info = _leer_yaml_resumen(home)

    skills_dir = home / "skills"
    skills_count = sum(1 for _ in skills_dir.rglob("SKILL.md")) if skills_dir.is_dir() else 0
    mem_file = home / "memories" / "MEMORY.md"
    modelo_matick = ""
    if server is not None:
        try:
            local = getattr(server, "local", None)
            modelo_matick = str(getattr(local, "_model", "") or (server.model_state.get().get("model") or ""))
        except Exception:  # noqa: BLE001
            pass

    return {
        "instalado": bin_p is not None,
        "trabajando": _TRABAJANDO,
        "version": _version(bin_p, raiz) if bin_p else "",
        "binario": str(bin_p) if bin_p else "",
        "home": str(home),
        "config": cfg,
        "perfil": yaml_info,
        "mcps": yaml_info["mcps"],
        "plugins": yaml_info["plugins"],
        "memoria_ok": mem_file.is_file(),
        "skills_count": skills_count,
        "modelo_matick": modelo_matick,
    }


def _reemplazar_clave_yaml_model(texto: str, clave: str, valor_yaml: str) -> str:
    patron = re.compile(rf"(^model:\s*\r?\n(?:(?:  .*|#.*)?\r?\n)*?  {re.escape(clave)}:\s*)([^\r\n]+)", re.M)
    return patron.sub(rf"\g<1>{valor_yaml}", texto, count=1)


def sincronizar_matick(raiz: Path, puerto: int = 8787, forzar: bool = False) -> dict[str, Any]:
    """Configura config.yaml y .env de Hermes para hablar con Matick Studio LM (127.0.0.1)."""
    home = home_hermes(raiz)
    cfg_path = home / "config.yaml"
    env_path = home / ".env"
    if not cfg_path.is_file():
        raise FileNotFoundError("No se encontró config.yaml de Hermes en " + str(home))

    yaml_actual = _leer_yaml_resumen(home)
    es_default_wizard = (
        yaml_actual.get("provider") in ("", "auto")
        and yaml_actual.get("model_default") in ("", "anthropic/claude-opus-4.6")
    )

    data_root = raiz / "datos"
    token_api = api_externa.clave(data_root)
    base_url = f"http://127.0.0.1:{int(puerto)}/v1"

    actualizado = False
    if forzar or es_default_wizard:
        txt = cfg_path.read_text(encoding="utf-8", errors="replace")
        nuevo = _reemplazar_clave_yaml_model(txt, "default", '"matick-local"')
        nuevo = _reemplazar_clave_yaml_model(nuevo, "provider", '"custom"')
        nuevo = _reemplazar_clave_yaml_model(nuevo, "base_url", f'"{base_url}"')
        if nuevo != txt:
            tmp = cfg_path.with_suffix(".tmp")
            tmp.write_text(nuevo, encoding="utf-8")
            os.replace(tmp, cfg_path)
            actualizado = True

    if env_path.is_file():
        lineas = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        lineas = []

    def _set_env(lines: list[str], k: str, v: str, only_if_missing: bool) -> tuple[list[str], bool]:
        pref = k + "="
        for i, ln in enumerate(lines):
            if ln.startswith(pref):
                val = ln[len(pref):].strip()
                if only_if_missing and val:
                    return lines, False
                out = list(lines)
                out[i] = f"{k}={v}"
                return out, True
        return lines + [f"{k}={v}"], True

    c_env = False
    lineas, c1 = _set_env(lineas, "OPENAI_BASE_URL", base_url, only_if_missing=not forzar and not es_default_wizard)
    lineas, c2 = _set_env(lineas, "OPENAI_API_KEY", token_api, only_if_missing=not forzar and not es_default_wizard)
    c_env = c1 or c2
    if c_env:
        tmp_e = env_path.with_suffix(".tmp")
        tmp_e.write_text("\n".join(lineas) + "\n", encoding="utf-8")
        os.replace(tmp_e, env_path)

    return {"actualizado": actualizado or c_env, "base_url": base_url, "home": str(home)}


def _preparar_modelo_matick(server: Any, modelo_preferido: str = "") -> str:
    """Asegura que haya un modelo local listo cuando Hermes corre sobre Matick Local."""
    if server is None or not getattr(server, "use_local", False):
        return modelo_preferido or "matick-local"
    local = server.local
    cargado = getattr(local, "_model", None)
    if cargado and getattr(local, "_port", None):
        return cargado
    inventario = local.models()
    elegible = [m for m in inventario if m.get("chat_supported") is not False and m.get("type") != "embedding"]
    objetivo = ""
    if modelo_preferido and any(m.get("key") == modelo_preferido for m in elegible):
        objetivo = modelo_preferido
    elif server.model_state.get().get("model") and any(m.get("key") == server.model_state.get().get("model") for m in elegible):
        objetivo = str(server.model_state.get()["model"])
    elif elegible:
        pref = next((m for m in elegible if m.get("preferred")), elegible[0])
        objetivo = str(pref["key"])
    if not objetivo:
        raise RuntimeError("No hay ningún modelo GGUF de chat disponible en Matick para ejecutar Hermes.")

    from . import gpu_ram_tuner
    from .models import LOAD_PARAMS, valid_params

    params = valid_params(server.model_state.get_for_model(objetivo).get("load") or {}, LOAD_PARAMS)
    ruta = local._inventory().get(objetivo)
    gguf_b, mmproj_b = gpu_ram_tuner.tamano_modelo_y_mmproj(ruta)
    vram_tot, _ = gpu_ram_tuner.vram_libre_mib()
    params = valid_params(gpu_ram_tuner.sanear_parametros_carga(params, gguf_b, mmproj_b, vram_total_mib=vram_tot), LOAD_PARAMS)
    envivo.registrar("modelo", f"☤ Hermes cargando «{objetivo}» en llama.cpp local…")
    res = local.load(objetivo, params)
    efectivos = res.pop("params_efectivos", params)
    server.model_state.set({"model": objetivo, "load": efectivos})
    return objetivo


_OVERFLOW_HERMES_RX = re.compile(
    r"(this conversation has grown too long|couldn't shrink it enough|session auto-reset|"
    r"exceeded the maximum context size|cannot compress further|exceed_context_size_error|context length exceeded)",
    re.I,
)


def _sanear_respuesta_hermes_es(texto: str) -> str:
    """Convierte mensajes internos o errores en inglés de Hermes a español mexicano para Mi Lord."""
    t = str(texto or "").strip()
    if not t:
        return ""
    if _OVERFLOW_HERMES_RX.search(t):
        return (
            "Mi Lord, esa sesión acumulada de Hermes superó el contexto del modelo activo; "
            "reinicié el hilo automáticamente para que puedas seguir al instante sin saturar la memoria."
        )
    if codex.parece_ingles(t):
        trad = codex.traducir_error_es(t)
        if codex.parece_ingles(trad):
            return "Mi Lord, Hermes reportó un detalle técnico en la sesión: " + trad[:500]
        return trad
    return t


def _correr_cli_hermes(
    cmd: list[str],
    cuerpo_prompt: str,
    carpeta: Path,
    timeout: int,
    on_event: Callable[[dict[str, Any]], None] | None,
    registrar_envivo: bool,
) -> tuple[int, str, str, dict[str, Any], list[str], list[dict[str, Any]], list[str]]:
    herramientas_usadas: list[str] = []
    pasos: list[dict[str, Any]] = []
    partes_texto: list[str] = []
    resultado_final: dict[str, Any] = {}
    err_stderr: list[str] = []

    proc = subprocess.Popen(
        cmd,
        cwd=str(carpeta),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_entorno_limpio(),
        creationflags=_SIN_VENTANA,
    )

    def _leer_err() -> None:
        if proc.stderr:
            for ln in proc.stderr:
                s = ln.strip()
                if s and len(err_stderr) < 25:
                    err_stderr.append(s[:400])

    t_err = threading.Thread(target=_leer_err, daemon=True)
    t_err.start()

    if proc.stdin:
        proc.stdin.write(cuerpo_prompt)
        proc.stdin.close()

    deadline = time.monotonic() + max(30, int(timeout))
    if proc.stdout:
        for raw in proc.stdout:
            if time.monotonic() > deadline:
                proc.kill()
                raise TimeoutError(f"Hermes superó el límite de {timeout} s.")
            linea = raw.strip()
            if not linea or not linea.startswith("{"):
                continue
            try:
                ev = json.loads(linea)
            except ValueError:
                continue
            tipo = ev.get("type")
            if tipo == "tool_use":
                nom = str(ev.get("name") or "herramienta")
                herramientas_usadas.append(nom)
                inp = ev.get("input") if isinstance(ev.get("input"), dict) else {}
                resumen_arg = ", ".join(f"{k}={str(v)[:60]}" for k, v in list(inp.items())[:3])
                paso = {"tipo": "tool_use", "nombre": nom, "input": inp, "resumen": resumen_arg}
                pasos.append(paso)
                if registrar_envivo:
                    envivo.registrar("herramienta", f"☤ Hermes → {nom}" + (f" ({resumen_arg})" if resumen_arg else ""),
                                     {"agente": "hermes", "agente_nombre": "Hermes", "agente_icono": "☤", "estado": "trabajando"})
                if on_event:
                    on_event(paso)
            elif tipo == "tool_result":
                nom = str(ev.get("name") or "herramienta")
                out_txt = str(ev.get("output") or "")[:300]
                es_err = bool(ev.get("is_error"))
                dur_ms = int(ev.get("duration_ms") or 0)
                paso = {"tipo": "tool_result", "nombre": nom, "output": out_txt, "is_error": es_err, "duration_ms": dur_ms}
                pasos.append(paso)
                if registrar_envivo:
                    marca = "⚠" if es_err else "✓"
                    envivo.registrar("resultado" if not es_err else "aviso",
                                     f"☤ {nom} {marca} ({dur_ms} ms): {out_txt.splitlines()[0][:180] if out_txt else 'listo'}")
                if on_event:
                    on_event(paso)
            elif tipo == "text":
                delta = str(ev.get("text") or "")
                if delta:
                    partes_texto.append(delta)
                    if on_event:
                        on_event({"tipo": "text", "text": delta})
            elif tipo == "result":
                resultado_final = ev

    rc = proc.wait(timeout=15)
    t_err.join(timeout=2)
    texto_final = str(resultado_final.get("text") or "").strip() or "".join(partes_texto).strip()
    err_final = str(resultado_final.get("error") or "").strip()
    return rc, texto_final, err_final, resultado_final, herramientas_usadas, pasos, err_stderr


def ejecutar_turno(
    raiz: Path,
    prompt: str,
    server: Any = None,
    *,
    conversacion_id: str | None = None,
    imagenes: list[str] | None = None,
    carpeta_trabajo: Path | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    registrar_envivo: bool = True,
    timeout: int = 600,
) -> dict[str, Any]:
    """Ejecuta un turno real de Hermes Agent consumiendo JSONL (--format stream-json)."""
    global _TRABAJANDO
    bin_p = binario(raiz)
    if not bin_p:
        raise FileNotFoundError("Hermes Agent no está instalado todavía en este equipo.")
    texto = str(prompt or "").strip()
    if not texto and not imagenes:
        raise ValueError("Escribe una petición para Hermes.")

    cfg = leer_config(raiz)
    modelo_usado = cfg.get("modelo") or ""
    puerto = int(os.environ.get("MATICK_PORT", "8787"))
    if server is not None and getattr(server, "server_address", None):
        puerto = int(server.server_address[1])

    try:
        sincronizar_matick(raiz, puerto=puerto, forzar=False)
    except OSError:
        pass

    base_cmd: list[str] = [
        str(bin_p),
        "chat",
        "--query-file", "-",
        "--oneshot",
        "--format", "stream-json",
        "--max-turns", str(cfg["max_turns"]),
    ]
    if cfg.get("yolo", True):
        base_cmd.append("--yolo")
    if cfg.get("razonamiento"):
        base_cmd.extend(["--reasoning", str(cfg["razonamiento"])])
    if cfg.get("toolsets"):
        base_cmd.extend(["--toolsets", str(cfg["toolsets"])])
    if carpeta_trabajo and Path(carpeta_trabajo).is_dir():
        base_cmd.extend(["--in", str(carpeta_trabajo)])

    for img in (imagenes or [])[:4]:
        if img and Path(img).is_file():
            base_cmd.extend(["--image", str(img)])

    if cfg["proveedor"] == "matick":
        modelo_efectivo = _preparar_modelo_matick(server, modelo_usado)
        token_api = api_externa.clave(raiz / "datos")
        base_cmd.extend([
            "--provider", "custom",
            "--base-url", f"http://127.0.0.1:{puerto}/v1",
            "--api-key", token_api,
            "-m", modelo_efectivo,
        ])
    else:
        modelo_efectivo = modelo_usado or _leer_yaml_resumen(home_hermes(raiz)).get("model_default") or ""
        if modelo_efectivo:
            base_cmd.extend(["-m", modelo_efectivo])

    conv_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(conversacion_id or "").strip())[:48]
    cmd = list(base_cmd)
    if conv_slug:
        cmd.extend(["--continue", f"matick-{conv_slug}", "--create-if-missing"])

    cuerpo_prompt = (
        "[Matick Studio LM v2.0 · piensa y responde SIEMPRE en español mexicano natural; "
        "llama a Morlet «Mi Lord»; coordina terminal, archivos, MCP, habilidades y el ejecutable nativo "
        "`C:\\IA\\Matick Studio LM\\Matick Code.exe` (alias `matick-code`: subcomandos `diagnostico`, `ejecutar <lang>`, "
        "`revisar`, `sesiones`, `deshacer <id>`, `habilidades`, `mcp`, y `-p --formato-salida json|flujo-json`), "
        "además de Matick Música Studio IA (ACE-Step 1.5 + Qwen3-TTS + Demucs en `/v1/musica*`), Diseño 3D (Blender 5.3/FreeCAD 1.1.4) y PDFs "
        "trabajando con rigor de ingeniería (explorar → planear → editar con respaldo → compilar y probar con evidencia real)]\n\n"
        + texto
    )

    if registrar_envivo:
        envivo.registrar("aviso", f"☤ Hermes ejecutando ({cfg['proveedor']} · {modelo_efectivo or 'perfil'})…",
                         {"agente": "hermes", "agente_nombre": "Hermes", "agente_icono": "☤", "estado": "trabajando"})

    carpeta = Path(carpeta_trabajo or raiz)
    with _LOCK:
        _TRABAJANDO = True
        try:
            rc, texto_final, err_final, resultado_final, herramientas_usadas, pasos, err_stderr = _correr_cli_hermes(
                cmd, cuerpo_prompt, carpeta, timeout, on_event, registrar_envivo
            )
            # Auto-recuperación si una sesión previa acumuló demasiado contexto o arrojó aviso de reset en inglés.
            if conv_slug and (_OVERFLOW_HERMES_RX.search(texto_final) or _OVERFLOW_HERMES_RX.search(err_final)):
                if registrar_envivo:
                    envivo.registrar("aviso", "☤ La sesión previa llenó el contexto; abro hilo limpio y reintento para Mi Lord…")
                cmd_limpio = list(base_cmd) + ["--continue", f"matick-{conv_slug}-r{int(time.time()) % 100000}", "--create-if-missing"]
                rc2, txt2, err2, res2, tools2, pasos2, stderr2 = _correr_cli_hermes(
                    cmd_limpio, cuerpo_prompt, carpeta, timeout, on_event, registrar_envivo
                )
                if txt2 and not _OVERFLOW_HERMES_RX.search(txt2):
                    rc, texto_final, err_final, resultado_final = rc2, txt2, err2, res2
                    herramientas_usadas, pasos, err_stderr = tools2, pasos2, stderr2
        finally:
            _TRABAJANDO = False

    if rc != 0 and not texto_final:
        detalle = err_final or ("\n".join(err_stderr[-3:]) if err_stderr else f"código de salida {rc}")
        raise RuntimeError("Mi Lord, Hermes no pudo completar la petición: " + _sanear_respuesta_hermes_es(detalle)[:360])
    if not texto_final:
        texto_final = _sanear_respuesta_hermes_es(err_final) or "Mi Lord, Hermes terminó la tarea sin salida adicional."
    else:
        texto_final = _sanear_respuesta_hermes_es(texto_final)

    if registrar_envivo:
        envivo.registrar("respuesta", texto_final[:600],
                         {"agente": "hermes", "agente_nombre": "Hermes", "agente_icono": "☤", "estado": "listo"})

    return {
        "content": texto_final,
        "model": str(resultado_final.get("model") or modelo_efectivo or "hermes"),
        "session_id": str(resultado_final.get("session_id") or ""),
        "tokens": resultado_final.get("tokens") or {},
        "duration_ms": int(resultado_final.get("duration_ms") or 0),
        "herramientas_usadas": list(dict.fromkeys(herramientas_usadas)),
        "pasos": pasos,
        "proveedor": cfg["proveedor"],
    }


def abrir_consola(raiz: Path, server: Any = None) -> dict[str, Any]:
    """Abre Hermes Agent en una consola interactiva propia usando tools\\hermes\\Abrir-Hermes.ps1."""
    carpeta = raiz / "tools" / "hermes"
    lanzador = carpeta / "Abrir-Hermes.ps1"
    pwsh = raiz / "runtime" / "powershell" / "pwsh.exe"
    if not lanzador.is_file() or not pwsh.is_file() or not instalado(raiz):
        raise FileNotFoundError("No encontré Hermes o Abrir-Hermes.ps1 en tools\\hermes.")

    puerto = int(os.environ.get("MATICK_PORT", "8787"))
    if server is not None and getattr(server, "server_address", None):
        puerto = int(server.server_address[1])
    sincronizar_matick(raiz, puerto=puerto, forzar=False)

    modelo = ""
    if server is not None:
        try:
            modelo = str(getattr(server.local, "_model", "") or (server.model_state.get().get("model") or ""))
        except Exception:  # noqa: BLE001
            modelo = ""

    args = [str(pwsh), "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(lanzador),
            "-Modo", "chat", "-BaseUrl", f"http://127.0.0.1:{puerto}/v1"]
    if modelo:
        args.extend(["-Modelo", modelo])
    subprocess.Popen(
        args,
        cwd=str(raiz),
        env=_entorno_limpio(),
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        close_fds=True,
    )
    return {"estado": "iniciado", "aviso": "Abrí Hermes Agent en una consola nueva conectado a Matick."}


def imagenes_desde_datos(raiz: Path, urls_o_mensajes: Any) -> tuple[list[Path], Callable[[], None]]:
    """Extrae data URLs de imagen a archivos temporales locales y devuelve (rutas, funcion_limpiar)."""
    import base64
    import secrets

    carpeta = raiz / "datos" / "temporales" / "hermes_imgs"
    creados: list[Path] = []

    def _guardar_data_url(url: str) -> None:
        if len(creados) >= 4:
            return
        m = re.match(r"^data:image/([a-z0-9.+-]+);base64,(.+)$", str(url or ""), re.I | re.S)
        if not m:
            return
        ext = m.group(1).lower().replace("jpeg", "jpg")
        if ext not in ("png", "jpg", "webp", "gif", "bmp"):
            ext = "jpg"
        try:
            raw = base64.b64decode(m.group(2), validate=False)
        except Exception:  # noqa: BLE001
            return
        if not raw:
            return
        carpeta.mkdir(parents=True, exist_ok=True)
        dest = carpeta / f"img_{int(time.time())}_{secrets.token_hex(4)}.{ext}"
        dest.write_bytes(raw)
        creados.append(dest)

    if isinstance(urls_o_mensajes, list):
        for item in urls_o_mensajes:
            if isinstance(item, str):
                _guardar_data_url(item)
            elif isinstance(item, dict) and isinstance(item.get("content"), list):
                for part in item["content"]:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        u = (part.get("image_url") or {}).get("url")
                        if isinstance(u, str):
                            _guardar_data_url(u)

    def _limpiar() -> None:
        for p in creados:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    return creados, _limpiar

