"""Puente de herramienta agéntica para que Matick Studio LM opere Matick Code.exe v2.0.

Permite que cualquier agente dentro de Matick Studio LM (Trabajo, Chat/Enrutador, Programación,
Gemini Studio, Mini-Clare, Discord, Muse, Objetivos y Tal) delegue tareas de ingeniería completas
a Matick Code.exe (19 herramientas en español mexicano, sesiones persistentes SQLite, puntos de
control /deshacer, modo Plan, subagentes, Git worktrees, MCP, habilidades y 8 lenguajes)
transmitiendo cada paso en vivo al panel «En vivo».
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import envivo, matick_code, matick_code_bridge
from .security import read_security_settings

RAIZ = Path(__file__).resolve().parents[3]
NOMBRE = "matick_code_agente"
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ACCIONES_LECTURA = frozenset({
    "plan", "diagnostico", "sesiones", "habilidades", "mcp", "agentes", "registros", "revisar",
})
_ACCIONES_VALIDAS = frozenset({
    "ejecutar", "plan", "continuar", "deshacer", "revisar",
    "diagnostico", "sesiones", "habilidades", "mcp",
    "fondo", "agentes", "registros", "detener",
})
_HERRAMIENTAS_EDICION_CLI = frozenset({"escribir_archivo", "editar_archivo", "editar_lote"})

TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": NOMBRE,
        "description": (
            "Matick Code v2.0 (ejecutable nativo Matick Code.exe en español de México): tu motor completo "
            "de ingeniería de software en consola (estilo Astra 6.2 / Antigravity / Fable 5.2). "
            "Úsalo para tareas de programación multi-archivo, explorar y planear repositorios (accion='plan'), "
            "editar proyectos con puntos de control automáticos (accion='ejecutar', revertibles con accion='deshacer'), "
            "retomar sesiones persistentes SQLite (accion='continuar'), revisar git diff o compilar (accion='revisar'), "
            "correr tareas largas en segundo plano (accion='fondo', 'agentes', 'registros', 'detener'), "
            "o diagnosticar los 8 runtimes, habilidades y servidores MCP (accion='diagnostico', 'sesiones', 'habilidades', 'mcp'). "
            "Para un solo snippet rápido de Python/JS/TS/SQL/C#/Java/PowerShell/CMD usa `matick_code`; "
            "para ingeniería completa de un proyecto usa `matick_code_agente`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "accion": {
                    "type": "string",
                    "enum": sorted(_ACCIONES_VALIDAS),
                    "description": (
                        "ejecutar (por defecto: tarea completa), plan (solo lectura), continuar (retoma SQLite), "
                        "deshacer (revierte puntos de control), revisar, diagnostico, sesiones, habilidades, mcp, "
                        "fondo, agentes, registros o detener."
                    ),
                },
                "tarea": {
                    "type": "string",
                    "description": "Instrucción clara y completa para Matick Code (requerida en ejecutar, plan, continuar y fondo).",
                },
                "carpeta": {
                    "type": "string",
                    "description": "Carpeta del proyecto donde trabajará Matick Code (por defecto C:\\IA\\Matick Studio LM).",
                },
                "sesion_id": {
                    "type": "string",
                    "description": "ID de sesión SQLite (para continuar o deshacer) o ID bg-... (para registros o detener).",
                },
                "archivo": {
                    "type": "string",
                    "description": "Archivo opcional a revisar cuando accion='revisar'.",
                },
                "esfuerzo": {
                    "type": "string",
                    "enum": ["bajo", "medio", "alto", "maximo"],
                    "description": "Nivel de razonamiento de Matick Code (por defecto 'medio').",
                },
                "trabajo_git": {
                    "type": "string",
                    "description": "Opcional: nombre de git worktree aislado donde trabajar sin tocar la rama actual.",
                },
                "segundos": {
                    "type": "integer",
                    "description": "Límite de tiempo en segundos (15 a 480; por defecto 180 en tareas, 30 en consultas).",
                },
            },
            "required": ["accion"],
        },
    },
}


_VERIF_LOCK = threading.Lock()
_VERIF: dict[str, Any] = {}


def verificar(forzar: bool = False, max_edad_s: float = 600.0) -> dict[str, Any]:
    """Comprueba de verdad que matick_code_agente puede trabajar: Matick Code.exe existe y responde --version.

    El resultado se guarda unos minutos. Sirve para que Matick (y Muse por GET /muse/v1/herramientas)
    digan con honestidad si la herramienta está lista, en vez de afirmarlo sin comprobar.
    """
    with _VERIF_LOCK:
        if not forzar and _VERIF and time.time() - float(_VERIF.get("comprobado_ts") or 0) < max_edad_s:
            return dict(_VERIF)
    info: dict[str, Any] = {"nombre": NOMBRE, "disponible": False, "exe": "", "version": "", "error": "",
                            "comprobado": time.strftime("%Y-%m-%d %H:%M:%S"), "comprobado_ts": time.time()}
    try:
        exe = matick_code_bridge.matick_code_exe()
        if exe is None:
            info["error"] = "No encontré Matick Code.exe en la raíz de Matick Studio LM."
        else:
            info["exe"] = str(exe)
            res = subprocess.run([str(exe), "--version"], capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=25, creationflags=_SIN_VENTANA,
                                 env=dict(os.environ, NO_COLOR="1"))
            salida = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            if res.returncode == 0 and salida:
                info["disponible"] = True
                info["version"] = salida.splitlines()[0][:120]
            else:
                info["error"] = "Matick Code.exe --version terminó con código %s: %s" % (res.returncode, salida[:200])
    except subprocess.TimeoutExpired:
        info["error"] = "Matick Code.exe no respondió a --version en 25 s."
    except Exception as exc:  # noqa: BLE001 - se informa, nunca se truena
        info["error"] = "%s: %s" % (exc.__class__.__name__, str(exc)[:200])
    with _VERIF_LOCK:
        _VERIF.clear()
        _VERIF.update(info)
    return dict(info)


def estado_cache() -> dict[str, Any]:
    """Último resultado de verificar() sin volver a correr el ejecutable (vacío si aún no se comprobó)."""
    with _VERIF_LOCK:
        return dict(_VERIF)


def _texto(texto: str, error: bool = False, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"content": [{"type": "text", "text": texto}], "isError": error}
    out.update(extra)
    return out


def _resolver_entorno(server: Any = None, modelo: str = "") -> dict[str, str]:
    env = os.environ.copy()
    puerto = int(os.environ.get("MATICK_PORT", "8787"))
    token = ""
    modelo_eff = str(modelo or "").strip()

    if server is not None:
        if getattr(server, "server_address", None):
            try:
                puerto = int(server.server_address[1])
            except (TypeError, ValueError):
                pass
        tokens = getattr(server, "tokens", None)
        if isinstance(tokens, dict):
            token = str(tokens.get("windows-dx12") or tokens.get("matick-studio-lm") or "").strip()
        if not modelo_eff and getattr(server, "local", None) is not None:
            modelo_eff = str(getattr(server.local, "_model", "") or "").strip()
        if not modelo_eff and getattr(server, "model_state", None) is not None:
            try:
                modelo_eff = str((server.model_state.get() or {}).get("model") or "").strip()
            except Exception:  # noqa: BLE001
                pass

    if len(token) >= 16:
        try:
            env.update(matick_code_bridge.matick_code_env(f"http://127.0.0.1:{puerto}/v1", token, modelo_eff))
        except Exception:  # noqa: BLE001
            env["MATICK_API_BASE"] = f"http://127.0.0.1:{puerto}/v1"
            env["MATICK_API_KEY"] = token
            if modelo_eff:
                env["MATICK_MODEL"] = modelo_eff
    else:
        env.setdefault("MATICK_API_BASE", f"http://127.0.0.1:{puerto}/v1")
        if modelo_eff:
            env["MATICK_MODEL"] = modelo_eff

    env["MATICK_ROOT"] = str(RAIZ)
    env["NO_COLOR"] = "1"
    depth = int(env.get("MATICK_CODE_DEPTH") or "0")
    env["MATICK_CODE_DEPTH"] = str(depth + 1)
    return env


def _modo_cli_desde_seguridad(accion: str, datos: Path) -> str:
    if accion == "plan":
        return "plan"
    try:
        ap = str(read_security_settings(datos).get("approval_mode") or "automatic").strip().lower()
    except Exception:  # noqa: BLE001
        ap = "ask"
    return {
        "full": "omitir",
        "automatic": "automatico",
        "smart": "aprobar",
        "ask": "automatico",  # Solo llega aquí tras validar PERMISO_HASTA
    }.get(ap, "automatico")


def _correr_subcomando(exe: Path, args: list[str], cwd: Path, env: dict[str, str], limite: int) -> tuple[str, int, bool, float]:
    inicio = time.monotonic()
    try:
        res = subprocess.run(
            [str(exe), *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=limite,
            creationflags=_SIN_VENTANA,
        )
        out = "\n".join(p for p in ((res.stdout or "").strip(), (res.stderr or "").strip()) if p)
        return out, int(res.returncode), False, time.monotonic() - inicio
    except subprocess.TimeoutExpired:
        return f"Matick Code superó el límite de {limite} s.", -1, True, time.monotonic() - inicio
    except OSError as exc:
        return f"No se pudo iniciar Matick Code.exe: {exc}", -1, False, time.monotonic() - inicio


def _correr_flujo_agente(
    exe: Path,
    args: list[str],
    cwd: Path,
    env: dict[str, str],
    limite: int,
    etiqueta: str,
) -> dict[str, Any]:
    """Ejecuta Matick Code.exe con --formato-salida flujo-json y transmite cada evento a envivo."""
    inicio = time.monotonic()
    ev_term = envivo.abrir("terminal", f"💻 Matick Code v2.0 ({etiqueta}) · {cwd}\n", {"lenguaje": "matick-code", "fin": False})
    try:
        proc = subprocess.Popen(
            [str(exe), *args],
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            creationflags=_SIN_VENTANA,
        )
    except OSError as exc:
        envivo.actualizar(ev_term, f"No se pudo abrir Matick Code.exe: {exc}", {"fin": True, "codigo": -1})
        return {"ok": False, "error": str(exc), "codigo": -1, "segundos": 0.0}

    err_lineas: list[str] = []

    def _leer_err() -> None:
        assert proc.stderr is not None
        for raw in iter(proc.stderr.readline, b""):
            txt = raw.decode("utf-8", errors="replace").strip()
            if txt:
                err_lineas.append(txt[:300])

    hilo_err = threading.Thread(target=_leer_err, daemon=True)
    hilo_err.start()

    sesion_id = ""
    modelo_usado = ""
    texto_resultado = ""
    deltas: list[str] = []
    herramientas: list[str] = []
    archivos_cambiados: list[str] = []
    uso: dict[str, Any] = {}
    bitacora: list[str] = []
    vencido = False
    error_evento = ""

    def _refrescar_panel(fin: bool = False, codigo: int = 0) -> None:
        cuerpo = f"💻 Matick Code v2.0 ({etiqueta}) · {cwd}\n" + "\n".join(bitacora[-180:])
        envivo.actualizar(ev_term, cuerpo[-18000:], {"fin": fin, "codigo": codigo})

    assert proc.stdout is not None
    deadline = inicio + limite
    for raw in iter(proc.stdout.readline, b""):
        if time.monotonic() > deadline:
            vencido = True
            try:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                               creationflags=_SIN_VENTANA)
            except (OSError, subprocess.SubprocessError):
                proc.kill()
            break
        linea = raw.decode("utf-8", errors="replace").strip()
        if not linea:
            continue
        if not linea.startswith("{"):
            bitacora.append(linea[:300])
            continue
        try:
            ev = json.loads(linea)
        except ValueError:
            bitacora.append(linea[:300])
            continue

        tipo = str(ev.get("tipo") or "")
        if tipo == "inicio":
            sesion_id = str(ev.get("sesion_id") or "")
            modelo_usado = str(ev.get("modelo") or "")
            bitacora.append(f"Sesión {sesion_id} · modelo {modelo_usado}")
            _refrescar_panel()
        elif tipo == "delta":
            deltas.append(str(ev.get("texto") or ""))
        elif tipo == "herramienta_inicio":
            nom = str(ev.get("nombre") or "herramienta")
            arg_d = ev.get("args") if isinstance(ev.get("args"), dict) else {}
            resumen = ", ".join(f"{k}={str(v)[:50]}" for k, v in list(arg_d.items())[:3])
            linea_h = f"▸ {nom}({resumen})" if resumen else f"▸ {nom}()"
            bitacora.append(linea_h)
            if nom in _HERRAMIENTAS_EDICION_CLI and arg_d.get("ruta"):
                ruta_ed = str(arg_d["ruta"])
                if ruta_ed not in archivos_cambiados:
                    archivos_cambiados.append(ruta_ed)
            envivo.registrar("herramienta", f"💻 Matick Code → {linea_h}")
            _refrescar_panel()
        elif tipo == "herramienta_fin":
            nom = str(ev.get("nombre") or "herramienta")
            herramientas.append(nom)
            ok_h = bool(ev.get("permitida", True))
            dur = int(ev.get("duracionMs") or 0)
            prim = str(ev.get("resultado") or "").splitlines()[0][:140] if ev.get("resultado") else "OK"
            marca = "✓" if ok_h else "✗"
            bitacora.append(f"  {marca} {nom} ({dur} ms) → {prim}")
            _refrescar_panel()
        elif tipo == "subagente_inicio":
            perf = str(ev.get("perfil") or "subagente")
            bitacora.append(f"  ↳ Subagente {perf}: {str(ev.get('tarea') or '')[:120]}")
            envivo.registrar("aviso", f"💻 Matick Code lanzó subagente {perf}")
            _refrescar_panel()
        elif tipo == "subagente_fin":
            perf = str(ev.get("perfil") or "subagente")
            bitacora.append(f"  ✓ Subagente {perf} terminó")
            _refrescar_panel()
        elif tipo == "resultado":
            texto_resultado = str(ev.get("texto") or "").strip()
            if isinstance(ev.get("uso"), dict):
                uso = ev["uso"]
            if ev.get("sesion_id"):
                sesion_id = str(ev["sesion_id"])
        elif tipo == "error":
            error_evento = str(ev.get("error") or "Error desconocido en Matick Code")
            bitacora.append(f"⚠ {error_evento}")

    try:
        rc = int(proc.wait(timeout=10))
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = -1
        vencido = True
    hilo_err.join(timeout=2)
    segundos = time.monotonic() - inicio

    final_txt = texto_resultado or "".join(deltas).strip()
    pie = (f"[detenido: límite de {limite} s]" if vencido else f"[código {rc} · {segundos:.1f} s]")
    bitacora.append(pie)
    _refrescar_panel(fin=True, codigo=rc)

    return {
        "ok": (not vencido) and rc == 0 and not error_evento,
        "codigo": rc,
        "vencido": vencido,
        "segundos": segundos,
        "sesion_id": sesion_id,
        "modelo": modelo_usado,
        "texto": final_txt,
        "error": error_evento or ("\n".join(err_lineas[-4:]) if rc != 0 else ""),
        "herramientas": list(dict.fromkeys(herramientas)),
        "archivos_cambiados": archivos_cambiados,
        "uso": uso,
    }


def ejecutar(args: Any, *, server: Any = None, solo_lectura: bool = False) -> dict[str, Any]:
    datos_root = RAIZ / "datos"
    if read_security_settings(datos_root).get("sandbox_level") == "high":
        return _texto("El modo estricto bloquea matick_code_agente.", True)
    if not isinstance(args, dict):
        return _texto("matick_code_agente requiere un objeto JSON con «accion» (y «tarea» si aplica).", True)

    accion = str(args.get("accion") or "ejecutar").strip().lower()
    if accion not in _ACCIONES_VALIDAS:
        return _texto(f"Acción desconocida «{accion}». Usa: {', '.join(sorted(_ACCIONES_VALIDAS))}.", True)

    es_lectura = accion in _ACCIONES_LECTURA
    if solo_lectura and not es_lectura:
        return _texto(
            f"Modo solo lectura activo: «{accion}» modifica estado. Usa accion='plan', 'revisar', 'diagnostico', 'sesiones', 'habilidades' o 'mcp'.",
            True,
        )

    if not es_lectura:
        try:
            modo_seg = read_security_settings(datos_root).get("approval_mode", "automatic")
        except Exception:  # noqa: BLE001
            modo_seg = "ask"
        if modo_seg == "ask" and time.time() > matick_code.PERMISO_HASTA[0]:
            return _texto(
                "DENEGADA por el modo «Pedir aprobación»: matick_code_agente necesita permiso para modificar archivos o ejecutar comandos. "
                "Pide a la persona que pulse «Permitir esta vez» (o usa accion='plan' que es solo lectura).",
                True,
            )

    if int(os.environ.get("MATICK_CODE_DEPTH") or "0") >= 2:
        return _texto("Límite de anidación alcanzado: ya estás ejecutando dentro de Matick Code.", True)

    exe = matick_code_bridge.matick_code_exe()
    if exe is None:
        return _texto(
            "No encontré Matick Code.exe en la raíz de Matick Studio LM. "
            "Compílalo con: runtime\\node\\node.exe App\\matick_code_cli\\build.mjs",
            True,
        )

    carpeta_txt = str(args.get("carpeta") or "").strip().strip('"')
    cwd = Path(os.path.expandvars(carpeta_txt)).expanduser().resolve() if carpeta_txt else RAIZ
    if not cwd.is_dir():
        return _texto(f"La carpeta del proyecto no existe: {cwd}", True)

    env = _resolver_entorno(server=server)
    esfuerzo = str(args.get("esfuerzo") or "medio").strip().lower()
    if esfuerzo not in ("bajo", "medio", "alto", "maximo"):
        esfuerzo = "medio"

    def _limite(defecto: int) -> int:
        try:
            return max(15, min(480, int(args.get("segundos") or defecto)))
        except (TypeError, ValueError):
            return defecto

    # Subcomandos rápidos directos
    if accion in ("diagnostico", "sesiones", "habilidades", "mcp", "agentes", "revisar", "registros", "detener", "deshacer"):
        cli_args: list[str]
        if accion == "diagnostico":
            cli_args = ["diagnostico", "--sin-color"]
        elif accion == "sesiones":
            cli_args = ["sesiones", "listar", "--sin-color"]
        elif accion == "habilidades":
            cli_args = ["habilidades", "listar", "--sin-color"]
        elif accion == "mcp":
            cli_args = ["mcp", "listar", "--sin-color"]
        elif accion == "agentes":
            cli_args = ["agentes", "--sin-color"]
        elif accion == "revisar":
            arch = str(args.get("archivo") or "").strip()
            cli_args = (["revisar", arch, "--sin-color"] if arch else ["revisar", "--sin-color"])
        elif accion in ("registros", "detener", "deshacer"):
            sid = str(args.get("sesion_id") or "").strip()
            if not sid:
                return _texto(f"Falta «sesion_id» para accion='{accion}'.", True)
            cli_args = [accion, sid, "--sin-color"]
        else:
            cli_args = [accion, "--sin-color"]

        out, rc, vencido, seg = _correr_subcomando(exe, cli_args, cwd, env, _limite(45))
        cuerpo_sub = out[:12000] if accion in ("diagnostico", "sesiones", "habilidades", "mcp", "agentes") else out[-12000:]
        return _texto(
            (cuerpo_sub or "(sin salida)") + f"\n[Matick Code {accion} · código {rc} · {seg:.1f} s]",
            vencido or rc != 0,
            evidencia_proceso={"codigo_salida": rc, "tiempo_agotado": vencido, "segundos": seg, "accion": accion},
        )

    tarea = str(args.get("tarea") or args.get("comando") or "").strip()
    if not tarea:
        return _texto(f"Falta la instrucción en «tarea» para accion='{accion}'.", True)

    modo_cli = _modo_cli_desde_seguridad(accion, datos_root)

    if accion == "fondo":
        cli_args = ["--fondo", "--modo", modo_cli, "--esfuerzo", esfuerzo, "--sin-color"]
        if args.get("trabajo_git"):
            cli_args.extend(["--trabajo-git", str(args["trabajo_git"]).strip()])
        cli_args.append(tarea)
        out, rc, vencido, seg = _correr_subcomando(exe, cli_args, cwd, env, _limite(30))
        return _texto(
            (out[-6000:] or "(sin salida)") + f"\n[Matick Code fondo · código {rc} · {seg:.1f} s]",
            vencido or rc != 0,
            evidencia_proceso={"codigo_salida": rc, "tiempo_agotado": vencido, "segundos": seg, "accion": "fondo"},
        )

    # Flujo agéntico completo con streaming NDJSON (ejecutar | plan | continuar)
    cli_args = ["-p", "--formato-salida", "flujo-json", "--modo", modo_cli, "--esfuerzo", esfuerzo, "--sin-color"]
    if accion == "continuar":
        sid = str(args.get("sesion_id") or "").strip()
        if sid:
            cli_args.extend(["--reanudar", sid])
        else:
            cli_args.append("--continuar")
    if args.get("trabajo_git"):
        cli_args.extend(["--trabajo-git", str(args["trabajo_git"]).strip()])
    cli_args.append(tarea)

    res = _correr_flujo_agente(exe, cli_args, cwd, env, _limite(180), accion)
    if not res["ok"]:
        err = res.get("error") or res.get("texto") or f"Matick Code terminó con código {res['codigo']}"
        return _texto(
            f"Matick Code ({accion}) no pudo completar la tarea:\n{err[:6000]}",
            True,
            evidencia_proceso={"codigo_salida": res["codigo"], "tiempo_agotado": res["vencido"], "segundos": res["segundos"], "accion": accion},
            sesion_id=res.get("sesion_id", ""),
        )

    pie_partes = [f"Matick Code v2.0 ({accion})"]
    if res.get("sesion_id"):
        pie_partes.append(f"sesión {res['sesion_id']}")
    if res.get("herramientas"):
        pie_partes.append("herramientas: " + ", ".join(res["herramientas"][:8]))
    if res.get("archivos_cambiados"):
        pie_partes.append("archivos tocados: " + ", ".join(res["archivos_cambiados"][:8]))
    uso = res.get("uso") or {}
    if uso.get("tokensPorSegundo"):
        pie_partes.append(f"{uso['tokensPorSegundo']} tok/s")
    pie_partes.append(f"{res['segundos']:.1f} s")

    cuerpo = (res.get("texto") or "(Matick Code terminó sin texto adicional)")[-12000:]
    return _texto(
        cuerpo + "\n\n[" + " · ".join(pie_partes) + "]",
        False,
        evidencia_proceso={"codigo_salida": 0, "tiempo_agotado": False, "segundos": res["segundos"], "accion": accion},
        sesion_id=res.get("sesion_id", ""),
        herramientas_cli=res.get("herramientas", []),
        archivos_cambiados=res.get("archivos_cambiados", []),
    )
