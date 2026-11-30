"""Matick Code: el modelo programa por su cuenta en C#, Java, Python, JavaScript, PowerShell 7 o CMD.

Todo corre con herramientas portables dentro de Matick:
  PowerShell 7  runtime\\powershell\\pwsh.exe      Python 3.15  runtime\\python\\3.15.2\\python.exe
  Node.js       runtime\\node\\node.exe            .NET 8 SDK   tools\\dotnet\\dotnet.exe (C#)
  JDK 21        runtime\\java\\bin (Java)          CMD          cmd.exe de Windows
Acciones: «ejecutar» (por defecto) corre el código o el archivo; «revisar» solo compila o comprueba la sintaxis.
Con «archivo», el código se guarda como archivo real (con respaldo si ya existía) y se ejecuta o revisa desde ahí.
La salida se transmite en vivo al panel «En vivo» y al chat (evento «terminal»). Respeta el modo de aprobación
de Matick y bloquea comandos destructivos del sistema aunque haya permiso.
"""
from __future__ import annotations

import ast
import locale
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import envivo
from .security import read_security_settings

RAIZ = Path(__file__).resolve().parents[3]
# Permiso de una vez (lo fija el servidor cuando la persona pulsa «Permitir esta vez»).
PERMISO_HASTA = [0.0]
def _pwsh_preferida() -> Path:
    """PowerShell 7.7 instalada (WindowsApps o Archivos de programa) antes que la rc.1 del runtime o Windows PowerShell 5.1."""
    import os as _os
    candidatos = []
    local = _os.environ.get("LOCALAPPDATA")
    if local:
        candidatos.append(Path(local) / "Microsoft" / "WindowsApps" / "pwsh.exe")
    for base in (_os.environ.get("ProgramFiles"), _os.environ.get("ProgramW6432")):
        if base:
            candidatos.append(Path(base) / "PowerShell" / "7" / "pwsh.exe")
    candidatos.append(Path(r"C:\IA\Matick Studio LM\runtime\powershell\pwsh.exe"))
    for c in candidatos:
        if c.exists():
            # 2026-11-24: antes devolvía str(c) y todo lo que espera Path (.is_file, .parent) tronaba con
            # «'str' object has no attribute 'is_file'» (HTTP 500 en /muse/v1/chat/completions).
            return Path(c)
    return RAIZ / "runtime" / "powershell" / "pwsh.exe"


PWSH = _pwsh_preferida()   # 2026-11-24: PowerShell 7.7.0 instalada antes que la 7.7.0-rc.1 del runtime
PYTHON = RAIZ / "runtime" / "python" / "3.15.2" / "python.exe"
NODE = RAIZ / "runtime" / "node" / "node.exe"
DOTNET = RAIZ / "tools" / "dotnet" / "dotnet.exe"
JAVA = RAIZ / "runtime" / "java" / "bin" / "java.exe"
JAVAC = RAIZ / "runtime" / "java" / "bin" / "javac.exe"
CMD = Path(os.environ.get("COMSPEC") or r"C:\Windows\System32\cmd.exe")
TEMPORALES = RAIZ / "datos" / "temporales" / "matick-code"
RESPALDOS = TEMPORALES / "respaldos"

LENGUAJES = ("powershell", "cmd", "python", "javascript", "typescript", "sql", "csharp", "java")
_EXT = {".ps1": "powershell", ".psm1": "powershell", ".bat": "cmd", ".cmd": "cmd", ".py": "python", ".pyw": "python",
        ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".cs": "csharp", ".csproj": "csharp",
        ".sln": "csharp", ".java": "java", ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
         ".sql": "sql"}
_ALIAS = {"ps": "powershell", "pwsh": "powershell", "shell": "powershell", "consola": "powershell", "terminal": "powershell",
          "bat": "cmd", "batch": "cmd", "py": "python", "python3": "python", "js": "javascript", "node": "javascript",
          "ts": "typescript", "tsx": "typescript", "sqlite": "sql", "c#": "csharp", "cs": "csharp", "dotnet": "csharp", ".net": "csharp"}
_JAVA_UTF8 = ["-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8"]

TOOL = {"type": "function", "function": {
    "name": "matick_code",
    "description": (
        "Matick Code (ejecución directa en 8 entornos portables): escribe, ejecuta y revisa código real en el equipo por tu cuenta. "
        "Úsalo para scripts rápidos, cálculos, procesar/convertir archivos, pruebas unitarias o compilar en: "
        "python (3.15 + librería `matickcode`), javascript (Node 26), typescript (Node 26 sin enum/namespace), "
        "csharp (.NET 8 SDK), java (JDK 21 con -Xlint:all), sql (SQLite en memoria), powershell (7.7.0) o cmd. "
        "accion=«revisar» compila/verifica sintaxis sin ejecutar; «ejecutar» (por defecto) corre y transmite la salida en vivo. "
        "Para tareas de ingeniería multi-archivo con sesiones persistentes SQLite, modo Plan, puntos de control /deshacer, "
        "subagentes, Git worktrees, habilidades o MCP, usa la herramienta hermana `matick_code_agente` (Matick Code.exe v2.0)."),
    "parameters": {"type": "object", "properties": {
        "lenguaje": {"type": "string", "enum": list(LENGUAJES),
                     "description": "Lenguaje del código. Si falta, se deduce de «archivo»; si no, powershell."},
        "comando": {"type": "string", "description": "OBLIGATORIO para ejecutar código inline: escribe aquí el código fuente completo a correr (ej. script Python, SELECT SQL, clase Java o TypeScript) o comando de consola. Usa \"\" solo si pasas un archivo existente para ejecutarlo tal cual."},
        "accion": {"type": "string", "enum": ["ejecutar", "revisar"], "description": "ejecutar (por defecto) o revisar (compilar/sintaxis, sin correrlo)."},
        "archivo": {"type": "string", "description": "Opcional: ruta donde guardar el código, o archivo/proyecto existente a ejecutar o revisar."},
        "carpeta": {"type": "string", "description": "Carpeta de trabajo (opcional; por defecto la del archivo o la de Matick)."},
        "segundos": {"type": "integer", "description": "Tiempo máximo, 5 a 600 (por defecto 60; 180 en C# y Java)."}},
        "required": ["comando"]}}}

# Nunca, ni con permiso: borrar o formatear discos y sistema, apagar, tocar el registro o usuarios, desactivar seguridad.
_PROHIBIDO = re.compile(
    r"(format-volume|\bformat\s+[a-z]:|diskpart|clear-disk|initialize-disk|remove-partition|bcdedit|"
    r"stop-computer|restart-computer|\bshutdown\b|reg\s+delete|remove-itemproperty\s+.*hklm|set-mppreference|"
    r"net\s+user|remove-localuser|takeown|icacls\s+.*\s/grant|cipher\s+/w|vssadmin\s+delete|"
    r"remove-item[^|;]*-recurse[^|;]*\s([a-z]:\\?\s*$|[a-z]:\\(windows|users|program files))|"
    r"\brd\s+/s\s+/q\s+[a-z]:\\?\s*$|\bdel\s+/[fsq].*\s[a-z]:\\(windows|users|program files))",
    re.IGNORECASE)
_PROTEGIDAS = ("c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata\\microsoft")

_CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>disable</Nullable>
    <AllowUnsafeBlocks>true</AllowUnsafeBlocks>
    <AssemblyName>MatickCode</AssemblyName>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <NuGetAudit>false</NuGetAudit>
    <SatelliteResourceLanguages>es</SatelliteResourceLanguages>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="Program.cs" />
    <Compile Include="MatickInit.cs" />
  </ItemGroup>
</Project>
"""
_CS_INIT = ("static class MatickInit { [System.Runtime.CompilerServices.ModuleInitializer] internal static void Init() "
            "{ try { System.Console.OutputEncoding = new System.Text.UTF8Encoding(false); } catch { } } }\n")
_CS_LOCK = threading.Lock()
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _texto(texto: str, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": texto}], "isError": error}


def _decodificar(crudo: bytes) -> str:
    try:
        return crudo.decode("utf-8")
    except UnicodeDecodeError:  # programas que escriben en la página de códigos de la consola (CMD: OEM 850)
        for codec in ("oem", locale.getpreferredencoding(False) or "cp1252"):
            try:
                return crudo.decode(codec)
            except (UnicodeDecodeError, LookupError):
                continue
        return crudo.decode("cp1252", errors="replace")


def _entorno() -> dict[str, str]:
    e = dict(os.environ, POWERSHELL_TELEMETRY_OPTOUT="1", NO_COLOR="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
             DOTNET_ROOT=str(DOTNET.parent), DOTNET_CLI_HOME=str(RAIZ / "tools" / "dotnet-home"),
             DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1",
             DOTNET_CLI_UI_LANGUAGE="es", MSBUILDDISABLENODEREUSE="1")
    if JAVA.is_file():
        e["JAVA_HOME"] = str(JAVA.parents[1])
    rutas = [str(p) for p in (PWSH.parent, PYTHON.parent, NODE.parent, DOTNET.parent, JAVA.parent) if p.is_dir()]
    e["PATH"] = os.pathsep.join(rutas + [e.get("PATH", "")])  # las herramientas de Matick primero
    biblioteca = Path(__file__).resolve().parent / "matick_code_lib"
    e["MATICK_CODE_HOME"] = str(RAIZ)
    e["MATICK_CODE_LIB"] = str(biblioteca)
    e["PYTHONPATH"] = os.pathsep.join(filter(None, (str(biblioteca), e.get("PYTHONPATH", ""))))
    return e


def _correr(orden: list[str], carpeta: Path, encabezado: str, limite: int, meta: dict[str, Any],
            aviso_previo: str = "") -> tuple[str, int, bool, float]:
    """Corre un proceso, transmite su salida en vivo y devuelve (salida, código, vencido, segundos)."""
    ev = envivo.abrir("terminal", encabezado + aviso_previo, dict(meta, fin=False))
    salida: list[str] = []
    try:
        proc = subprocess.Popen(orden, cwd=str(carpeta), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=_entorno(), creationflags=_SIN_VENTANA)
    except OSError as exc:
        envivo.actualizar(ev, encabezado + "No se pudo iniciar: %s" % exc, {"fin": True, "codigo": -1})
        return "No se pudo iniciar %s: %s" % (Path(orden[0]).name, exc), -1, False, 0.0

    def leer() -> None:
        assert proc.stdout is not None
        for crudo in iter(proc.stdout.readline, b""):
            salida.append(_decodificar(crudo).rstrip("\r\n"))

    lector = threading.Thread(target=leer, daemon=True)
    lector.start()
    inicio, mostrado, vencido = time.monotonic(), -1, False
    while proc.poll() is None:
        if time.monotonic() - inicio > limite:
            try:  # también los procesos hijos (dotnet run, javac…)
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                               creationflags=_SIN_VENTANA)
            except (OSError, subprocess.SubprocessError):
                proc.kill()
            vencido = True
            break
        if len(salida) != mostrado:  # transmitir en vivo
            mostrado = len(salida)
            envivo.actualizar(ev, encabezado + aviso_previo + "\n".join(salida[-400:])[-20000:], {"fin": False})
        time.sleep(0.25)
    lector.join(timeout=3)
    codigo = proc.returncode if proc.returncode is not None else -1
    segundos = time.monotonic() - inicio
    cuerpo = "\n".join(salida)
    pie = ("\n[detenido: pasó el límite de %d s]" % limite) if vencido else ("\n[código de salida %d · %.1f s]" % (codigo, segundos))
    envivo.actualizar(ev, encabezado + aviso_previo + cuerpo[-20000:] + pie, {"fin": True, "codigo": codigo})
    return cuerpo, codigo, vencido, segundos


_MARCA_BASURA = re.compile(r"(?:<\|?tool_call\|?>|<\|channel>|<\|\")[\s\S]*$")
_COLA_ARG_BASURA = re.compile(r'\}?(?:\\n|\s)*,\s*(?:lenguaje|accion|archivo|carpeta)\s*:.*$', re.S)
_PISTA_PYTHON = re.compile(
    r"(?:^\s*(?:import|from)\s+[A-Za-z_][\w.]*|print\s*\(|^\s*def\s+[A-Za-z_]\w*\s*\(|sys\.version)",
    re.M,
)
_PISTA_CSHARP = re.compile(
    r"(?:^\s*using\s+System\b|\bConsole\.Write(?:Line)?\s*\(|\bnamespace\s+[A-Za-z_][\w.]*|\bstatic\s+(?:async\s+)?(?:Task|int|void)\s+Main\s*\()",
    re.M,
)
_PISTA_JAVA = re.compile(
    r"(?:^\s*public\s+(?:class|interface|enum|record)\s+[A-Za-z_]\w*|\bSystem\.out\.print(?:ln|f)?\s*\(|\bpublic\s+static\s+void\s+main\s*\()",
    re.M,
)
_PISTA_TS = re.compile(
    r"(?:^\s*(?:export\s+)?(?:interface|type)\s+[A-Za-z_]\w*\s*(?:=|\{)|:\s*(?:string|number|boolean|unknown|never|Record<|Promise<)\b)",
    re.M,
)
_PISTA_JS = re.compile(
    r"(?:\bconsole\.log\s*\(|^\s*(?:const|let|function)\s+[A-Za-z_]\w*|\bmodule\.exports\b|\brequire\s*\()",
    re.M,
)
_PISTA_SQL = re.compile(
    r"^\s*(?:CREATE\s+(?:TABLE|VIEW|INDEX)|SELECT\b[\s\S]+?\bFROM\b|INSERT\s+INTO\b|UPDATE\s+\w+\s+SET\b|PRAGMA\s+\w+)",
    re.I | re.M,
)
_PISTA_PWSH = re.compile(r"\$(?:env:|PSVersionTable|[A-Za-z_]\w*\s*=)|\b(?:Get|Set|Write|Select|New|Invoke)-[A-Za-z]+\b")


def _limpiar_valor_llm(txt: str) -> str:
    limpio = _MARCA_BASURA.sub("", txt)
    if limpio != txt:
        limpio = limpio.rstrip().rstrip("}")
    return _COLA_ARG_BASURA.sub("", limpio).strip()


def _detectar_lenguaje_codigo(codigo: str) -> str:
    """Infiere el lenguaje real cuando falta `lenguaje` o llega corrompido."""
    if not codigo:
        return "powershell"
    if _PISTA_PWSH.search(codigo):
        return "powershell"
    if _PISTA_CSHARP.search(codigo):
        return "csharp"
    if _PISTA_JAVA.search(codigo):
        return "java"
    if _PISTA_TS.search(codigo):
        return "typescript"
    if _PISTA_SQL.search(codigo):
        return "sql"
    if _PISTA_PYTHON.search(codigo):
        return "python"
    if _PISTA_JS.search(codigo):
        return "javascript"
    return "powershell"


def _lenguaje(args: dict[str, Any], archivo: Path | None, codigo: str = "") -> str:
    pedido = _limpiar_valor_llm(str(args.get("lenguaje") or "")).strip(" '\"").lower()
    pedido = _ALIAS.get(pedido, pedido)
    if pedido in LENGUAJES:
        return pedido
    if archivo is not None and archivo.suffix.lower() in _EXT:
        return _EXT[archivo.suffix.lower()]
    if archivo is not None and archivo.is_dir() and any(archivo.glob("*.csproj")):
        return "csharp"
    return _detectar_lenguaje_codigo(codigo)


def _protegida(ruta: Path) -> bool:
    r = str(ruta).lower()
    return any(r == p or r.startswith(p + "\\") for p in _PROTEGIDAS) or "\\privado\\" in r


def _guardar(archivo: Path, codigo: str) -> str:
    """Guarda el código como archivo real; si ya existía, deja un respaldo y lo dice."""
    nota = ""
    archivo.parent.mkdir(parents=True, exist_ok=True)
    if archivo.exists():
        RESPALDOS.mkdir(parents=True, exist_ok=True)
        copia = RESPALDOS / ("%s.%d%s" % (archivo.stem, int(time.time()), archivo.suffix))
        shutil.copy2(archivo, copia)
        nota = " (la versión anterior quedó en %s)" % copia
    archivo.write_text(codigo, encoding="utf-8")
    envivo.registrar("aviso", "Matick Code guardó %s%s." % (archivo, nota))
    return "Guardado en %s%s.\n" % (archivo, nota)


def _proyecto_cs(codigo: str) -> Path:
    carpeta = TEMPORALES / "csharp"
    carpeta.mkdir(parents=True, exist_ok=True)
    csproj = carpeta / "MatickCode.csproj"
    if not csproj.exists() or csproj.read_text(encoding="utf-8") != _CSPROJ:
        csproj.write_text(_CSPROJ, encoding="utf-8")
    (carpeta / "MatickInit.cs").write_text(_CS_INIT, encoding="utf-8")
    (carpeta / "Program.cs").write_text(codigo, encoding="utf-8")
    return csproj


def ejecutar(args: Any) -> dict[str, Any]:
    # Defensa adicional si la función se llama fuera del despachador de herramientas.
    if read_security_settings(RAIZ / "datos").get("sandbox_level") == "high":
        return _texto("El modo estricto bloquea Matick Code y la ejecución o revisión de código.", True)
    if not isinstance(args, dict):
        return _texto("matick_code necesita «comando» o «archivo».", True)
    codigo = next(
        (args.get(k) for k in ("comando", "codigo", "code", "script", "sql", "query", "programa", "fuente")
         if isinstance(args.get(k), str) and args.get(k).strip()),
        args.get("comando") if isinstance(args.get("comando"), str) else "",
    )
    codigo = _limpiar_valor_llm(codigo).strip("\n")[:60000] if re.search(r"<\|?tool_call|<\|channel|,\s*lenguaje\s*:", codigo) else codigo.strip("\n")[:60000]
    ruta_txt = str(args.get("archivo") or "").strip().strip('"')
    archivo = Path(os.path.expandvars(ruta_txt)).expanduser() if ruta_txt else None
    if archivo is not None and not archivo.is_absolute():
        archivo = Path(str(args.get("carpeta") or RAIZ)).expanduser() / archivo
    if archivo is not None:
        archivo = archivo.resolve()
    if not codigo.strip() and archivo is None:
        return _texto(
            "Falta el código en «comando». Para ejecutar código inline pon tu código fuente completo en «comando» "
            "(ejemplo: {\"accion\": \"ejecutar\", \"lenguaje\": \"python\", \"comando\": \"print(2+2)\"}). "
            "No necesitas especificar «archivo».",
            True,
        )
    lenguaje = _lenguaje(args, archivo, codigo)
    accion = "revisar" if str(args.get("accion") or "").lower() in ("revisar", "compilar", "revision", "check") else "ejecutar"

    necesarios = {"powershell": [PWSH], "python": [PYTHON], "javascript": [NODE], "typescript": [NODE], "sql": [PYTHON], "csharp": [DOTNET],
                  "java": [JAVA, JAVAC], "cmd": [CMD]}[lenguaje]
    falta = next((Path(p) for p in necesarios if not Path(p).is_file()), None)
    if falta is not None:
        donde = falta.relative_to(RAIZ) if falta.is_relative_to(RAIZ) else falta
        extra = " Se instala con: runtime\\python\\3.15.2\\python.exe tools\\instalar_java.py" if lenguaje == "java" else ""
        return _texto("Matick Code no tiene %s listo dentro de Matick (falta %s).%s" % (lenguaje, donde, extra), True)
    if lenguaje in ("powershell", "cmd") and _PROHIBIDO.search(codigo):
        envivo.registrar("aviso", "Matick Code bloqueó un comando peligroso para el sistema.")
        return _texto("Comando bloqueado por seguridad (afecta discos, sistema, registro o usuarios). Pídele a la persona que lo haga ella misma.", True)
    try:
        modo = read_security_settings(RAIZ / "datos").get("approval_mode", "automatic")
    except Exception:  # noqa: BLE001 - sin ajustes legibles, lo más seguro es pedir aprobación
        modo = "ask"
    if modo == "ask" and time.time() > PERMISO_HASTA[0]:
        return _texto("DENEGADA por el modo «Pedir aprobación»: Matick Code necesita permiso para ejecutar código. "
                      "Pide a la persona que lo permita (botón «Permitir esta vez»).", True)

    previo = ""
    _ext_datos = {".json", ".csv", ".tsv", ".txt", ".md", ".xml", ".yml", ".yaml", ".xlsx", ".pdf",
                  ".db", ".sqlite", ".sqlite3", ".ini", ".toml", ".env", ".log"}
    accion_raw = str(args.get("accion") or "").lower().strip()
    if archivo is not None and codigo.strip():  # guardar solo archivos nuevos o temporales (proteger proyectos existentes)
        if _protegida(archivo):
            return _texto("No guardo código en carpetas del sistema ni privadas: %s" % archivo, True)
        if archivo.suffix.lower() in (".csproj", ".sln") or archivo.is_dir():
            return _texto("Para guardar código usa un archivo (.cs, .java, .py, .js, .ps1, .bat); "
                          "las carpetas y los .csproj/.sln solo se compilan o ejecutan (usa `archivo_escribir` para .csproj).", True)
        if archivo.suffix.lower() in _ext_datos:
            if archivo.name.lower() in codigo.lower() and not str(args.get("accion") or "").lower().startswith("sobrescrib"):
                if not args.get("carpeta") and archivo.parent.is_dir():
                    args = dict(args, carpeta=str(archivo.parent))
                previo = "Nota: se conservó intacto %s (archivo de datos); ejecutando tu script aparte.\n" % archivo.name
                archivo = None
            else:
                return _texto("No sobrescribo archivos de datos o configuración (%s) con código. "
                              "Para leerlo o analizarlo desde Python/Node/SQL, omite el parámetro «archivo» "
                              "(o guarda tu script en un .py/.js propio) y abre esa ruta dentro de tu código." % archivo.name, True)
        if archivo is not None:
            es_temporal_mc = False
            try:
                es_temporal_mc = archivo.resolve().is_relative_to(TEMPORALES.resolve())
            except Exception:
                es_temporal_mc = False
            if accion_raw == "revisar":
                # En «revisar» nunca se crean carpetas ni se sobrescriben archivos del proyecto.
                if archivo.parent.is_dir() and not args.get("carpeta"):
                    args = dict(args, carpeta=str(archivo.parent))
                archivo = None
            elif archivo.exists() and archivo.is_file() and accion_raw != "sobrescribir" and not es_temporal_mc:
                if codigo.strip().lower().startswith("dotnet ") and archivo.suffix.lower() in (".cs", ".csproj", ".sln"):
                    csprojs = sorted(archivo.parent.glob("*.csproj"))
                    if csprojs:
                        if not args.get("carpeta"):
                            args = dict(args, carpeta=str(archivo.parent))
                        archivo = csprojs[0]
                        codigo = ""
                    else:
                        return _texto("Para ejecutar `dotnet` necesitas un archivo .csproj en %s (créalo con `archivo_escribir`)." % archivo.parent, True)
                elif accion_raw in ("", "ejecutar", "correr", "run", "probar"):
                    if not args.get("carpeta") and archivo.parent.is_dir():
                        args = dict(args, carpeta=str(archivo.parent))
                    if lenguaje == "python" and archivo.suffix.lower() == ".py" and archivo.stem.isidentifier():
                        try:
                            src_orig = archivo.read_text(encoding="utf-8", errors="replace")
                            defs_orig = set(re.findall(r"^(?:def|class)\s+([A-Za-z_]\w*)|^([A-Za-z_][A-Za-z0-9_]*)\s*=", src_orig, re.M))
                            simbolos = {a or b for a, b in defs_orig if (a or b)}
                            if any(re.search(r"\b" + re.escape(s) + r"\b", codigo) for s in simbolos):
                                codigo = (
                                    f"import sys as _sys_mc\n_sys_mc.path.insert(0, {str(archivo.parent)!r})\n"
                                    f"from {archivo.stem} import *\n" + codigo
                                )
                        except OSError:
                            pass
                    previo = "Nota: se conservó intacto %s; ejecutando tu código inline aparte.\n" % archivo.name
                    archivo = None
                else:
                    return _texto(
                        "«%s» ya existe en disco (%d B): `matick_code` no sobrescribe archivos existentes para no borrar código del proyecto. "
                        "Para editarlo usa `codigo_cambio_aplicar` (o `archivo_editar`); y para ejecutarlo pasa `archivo` SIN `comando` "
                        "(o ejecuta el código inline sin `archivo`)." % (archivo.name, archivo.stat().st_size),
                        True,
                    )
            elif archivo is not None and not es_temporal_mc and not archivo.parent.is_dir():
                return _texto("La carpeta destino no existe: %s. Verifica el nombre exacto antes de crear el archivo." % archivo.parent, True)
            else:
                try:
                    previo = _guardar(archivo, codigo + "\n")
                except OSError as exc:
                    return _texto("No se pudo guardar %s: %s" % (archivo, exc), True)
    elif archivo is not None:
        if not archivo.exists():
            return _texto("El archivo no existe: %s" % archivo, True)
        if archivo.is_file() and archivo.suffix.lower() not in (".csproj", ".sln"):
            try:
                codigo = archivo.read_text(encoding="utf-8", errors="replace")[:60000]
            except OSError:
                codigo = ""
    if args.get("carpeta"):
        carpeta = Path(str(args["carpeta"])).expanduser()
    elif archivo is not None:
        carpeta = archivo if archivo.is_dir() else archivo.parent
    else:
        carpeta = RAIZ
    if not carpeta.is_dir():
        sugerencia = ""
        try:
            if carpeta.parent.is_dir():
                norm_busq = carpeta.name.replace("-", "_").casefold()
                cand = [p for p in carpeta.parent.iterdir()
                        if p.is_dir() and (p.name.replace("-", "_").casefold() == norm_busq or norm_busq[:6] in p.name.casefold())]
                if cand:
                    sugerencia = " ¿Quisiste decir «%s»?" % cand[0]
        except OSError:
            pass
        return _texto("La carpeta no existe: %s.%s" % (carpeta, sugerencia), True)
    lento = lenguaje in ("csharp", "java")
    try:
        limite = max(5, min(600, int(args.get("segundos") or (180 if lento else 60))))
    except (TypeError, ValueError):
        limite = 180 if lento else 60

    TEMPORALES.mkdir(parents=True, exist_ok=True)
    marca = int(time.time() * 1000)
    meta = {"comando": codigo[:4000] or str(archivo), "lenguaje": lenguaje, "accion": accion, "carpeta": str(carpeta)}
    muestra = ("\n" + codigo[:3000] + "\n---\n") if codigo and lenguaje not in ("powershell", "cmd") else "\n"
    revisar = accion == "revisar"
    etiqueta = "[revisar] " if revisar else ""
    bloqueo: threading.Lock | None = None

    if lenguaje == "powershell":
        destino = archivo
        if destino is None and revisar:
            destino = TEMPORALES / ("script_%d.ps1" % marca)
            destino.write_text(codigo, encoding="utf-8-sig")
        if revisar:
            ruta = str(destino).replace("'", "''")
            orden = [str(PWSH), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                     "$t=$null;$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$t,[ref]$e);"
                     "if($e){$e|ForEach-Object{'Línea '+$_.Extent.StartLineNumber+': '+$_.Message};exit 1}" % ruta]
        elif destino is not None:
            orden = [str(PWSH), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(destino)]
        else:
            orden = [str(PWSH), "-NoLogo", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-Command",
                     "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + codigo]
        encabezado = "PS %s> %s%s\n" % (carpeta, etiqueta, destino or codigo)
    elif lenguaje == "cmd":
        if revisar:
            return _texto("CMD no tiene revisión de sintaxis; ejecuta el comando o usa PowerShell.", True)
        # cmd a la perfección (2026-11-23): un script de varias líneas (if/for/goto/setlocal/%%i) NO corre pasado entero a
        # «cmd /c»: se guarda como .bat (CRLF, UTF-8 con chcp 65001) y se ejecuta; al final se informa el ERRORLEVEL real.
        multilinea = archivo is None and ("\n" in codigo.strip() or "%%" in codigo or re.search(r"(?im)^\s*(:\w+|goto\b|setlocal\b)", codigo))
        if archivo is None and multilinea:
            bat = TEMPORALES / ("script_%d.bat" % marca)
            cuerpo_bat = codigo.replace("\r\n", "\n").strip("\n")
            if not re.match(r"(?i)\s*@echo\s+off", cuerpo_bat):
                cuerpo_bat = "@echo off\n" + cuerpo_bat
            cuerpo_bat = cuerpo_bat.replace("@echo off", "@echo off\nchcp 65001>nul", 1)
            bat.write_bytes((cuerpo_bat + "\nexit /b %ERRORLEVEL%\n").replace("\n", "\r\n").encode("utf-8"))
            orden = [str(CMD), "/d", "/c", str(bat)]                 # subprocess pone las comillas de la ruta
        elif archivo is not None:
            orden = [str(CMD), "/d", "/c", "call", str(archivo)]
        else:
            orden = [str(CMD), "/d", "/s", "/c", "chcp 65001>nul & " + codigo]
        encabezado = "%s> %s\n" % (carpeta, archivo or codigo)
    elif lenguaje == "typescript":
        script = archivo if archivo is not None else TEMPORALES / ("script_%d.ts" % marca)
        if archivo is None:
            script.write_text(codigo, encoding="utf-8")
        if revisar:  # quita tipos TS y valida sintaxis JS resultante sin ejecutar
            orden = [str(NODE), "--no-warnings", "-e",
                     "const m=require('node:module'),vm=require('node:vm'),f=require('fs');"
                     "try{const js=m.stripTypeScriptTypes(f.readFileSync(process.argv[1],'utf8'));"
                     "new vm.Script(js,{filename:process.argv[1]});console.log('ok')}"
                     "catch(e){console.error(e.message);process.exit(1)}", str(script)]
        else:
            orden = [str(NODE), "--no-warnings", str(script)]
        encabezado = "node %s> %s%s%s" % (carpeta, etiqueta, script.name, muestra)
    elif lenguaje == "sql":
        if revisar:
            return _texto("SQL no tiene revisión aparte: ejecútalo (corre en una base SQLite en memoria).", True)
        script = archivo if archivo is not None else TEMPORALES / ("consulta_%d.sql" % marca)
        if archivo is None:
            script.write_text(codigo, encoding="utf-8")
        inicio = ("import sqlite3,sys\n"
                  "con=sqlite3.connect(':memory:');txt=open(sys.argv[1],encoding='utf-8').read()\n"
                  "def _sentencias(s):\n"
                  " i,n,ini,q=0,len(s),0,None\n"
                  " while i<n:\n"
                  "  c=s[i]\n"
                  "  if q:\n"
                  "   if c==q:\n"
                  "    if i+1<n and s[i+1]==q: i+=2; continue\n"
                  "    q=None\n"
                  "  elif c in (\"'\",'\"'): q=c\n"
                  "  elif c=='-' and i+1<n and s[i+1]=='-':\n"
                  "   j=s.find('\\n',i); i=n if j<0 else j+1; continue\n"
                  "  elif c==';' and sqlite3.complete_statement(s[ini:i+1]):\n"
                  "   yield s[ini:i+1]; ini=i+1\n"
                  "  i+=1\n"
                  " if s[ini:].strip(): yield s[ini:]\n"
                  "for bloque in _sentencias(txt):\n"
                  " cur=con.execute(bloque)\n"
                  " if cur.description:\n"
                  "  cols=[d[0] for d in cur.description];filas=cur.fetchall()\n"
                  "  print(' | '.join(cols));print('-+-'.join('-'*max(3,len(c)) for c in cols))\n"
                  "  for f in filas[:200]:print(' | '.join('' if v is None else str(v) for v in f))\n"
                  "  print('(%d filas)'%len(filas))\n"
                  "con.commit()")
        orden = [str(PYTHON), "-X", "utf8", "-u", "-c", inicio, str(script)]
        encabezado = "sqlite %s> %s%s%s" % (carpeta, etiqueta, script.name, muestra)
    elif lenguaje in ("python", "javascript"):
        if lenguaje == "python" and archivo is None and codigo.strip():
            if "\n" not in codigo and "\\n" in codigo:
                try:
                    ast.parse(codigo)
                except SyntaxError:
                    cand_py = codigo.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
                    try:
                        ast.parse(cand_py)
                        codigo = cand_py
                    except SyntaxError:
                        pass
            if not revisar:
                try:
                    arbol_py = ast.parse(codigo)
                    if len(arbol_py.body) == 1 and isinstance(arbol_py.body[0], ast.Expr):
                        nodo_val = arbol_py.body[0].value
                        es_print = isinstance(nodo_val, ast.Call) and isinstance(nodo_val.func, ast.Name) and nodo_val.func.id == "print"
                        if not es_print:
                            codigo = "print(%s)" % codigo.strip()
                except SyntaxError:
                    pass
        script = archivo if archivo is not None else TEMPORALES / ("script_%d.%s" % (marca, "py" if lenguaje == "python" else "js"))
        if archivo is None:
            script.write_text(codigo, encoding="utf-8")
        if lenguaje == "python":
            inicio = ("import runpy,sys,os;lib=sys.argv[1];script=sys.argv[2];"
                      "sys.argv=sys.argv[2:];sys.path.insert(0,lib);"
                      "sys.path.insert(0,os.path.dirname(os.path.abspath(script)));"
                      "runpy.run_path(script,run_name='__main__')")
            orden = ([str(PYTHON), "-X", "utf8", "-m", "py_compile", str(script)] if revisar
                     else [str(PYTHON), "-X", "utf8", "-u", "-c", inicio,
                           str(Path(__file__).resolve().parent / "matick_code_lib"), str(script)])
        else:
            orden = [str(NODE), "--check", str(script)] if revisar else [str(NODE), str(script)]
        encabezado = "%s %s> %s%s%s" % ("python" if lenguaje == "python" else "node", carpeta, etiqueta, script.name, muestra)
    elif lenguaje == "java":
        m_pub = re.search(r"\bpublic\s+(?:class|interface|enum|record)\s+([A-Za-z_]\w*)", codigo) if archivo is None else None
        java_nombre = (m_pub.group(1) + ".java") if m_pub else "Main.java"
        fuente = archivo if archivo is not None else TEMPORALES / ("java_%d" % marca) / java_nombre
        if archivo is None:
            fuente.parent.mkdir(parents=True, exist_ok=True)
            fuente.write_text(codigo, encoding="utf-8")
        if revisar:
            orden = [str(JAVAC), "-J-Dstdout.encoding=UTF-8", "-J-Dstderr.encoding=UTF-8", "-encoding", "UTF-8",
                     "-Xlint:all", "-d", str(TEMPORALES / ("java_clases_%d" % marca)), str(fuente)]
        else:  # modo «archivo fuente» del JDK: compila en memoria y ejecuta
            orden = [str(JAVA)] + _JAVA_UTF8 + [str(fuente)]
        encabezado = "java %s> %s%s%s" % (carpeta, etiqueta, fuente.name, muestra)
    else:  # csharp
        if archivo is not None and (archivo.is_dir() or archivo.suffix.lower() in (".csproj", ".sln")):
            proyecto, nombre = archivo, archivo.name
        else:
            bloqueo = _CS_LOCK
            bloqueo.acquire()
            proyecto, nombre = _proyecto_cs(codigo), (archivo.name if archivo is not None else "Program.cs")
            if not args.get("carpeta"):
                carpeta = proyecto.parent
        if revisar or proyecto.suffix.lower() == ".sln":
            orden = [str(DOTNET), "build", str(proyecto), "-nologo", "-v", "q", "-clp:NoSummary", "--property:NuGetAudit=false"]
        else:
            orden = [str(DOTNET), "run", "--project", str(proyecto), "-v", "q", "--property:NuGetAudit=false"]
        encabezado = "dotnet %s> %s%s%s" % (carpeta, "[revisar] " if revisar else "[ejecutar] ", nombre, muestra)
    try:
        cuerpo, codigo_salida, vencido, segundos = _correr(orden, carpeta, encabezado, limite, meta, previo)
    finally:
        if bloqueo is not None:
            bloqueo.release()
    if revisar and codigo_salida == 0 and not vencido and not cuerpo.strip():
        cuerpo = "Sin errores: el código de %s compila / la sintaxis es correcta." % lenguaje
    pie = ("\n[detenido: pasó el límite de %d s]" % limite) if vencido else ("\n[código de salida %d · %.1f s]" % (codigo_salida, segundos))
    texto = previo + (cuerpo[-12000:] or "(sin salida)") + pie
    if codigo_salida != 0 and not vencido:
        texto += "\nFalló: lee el error, corrige el código y vuelve a llamar a matick_code."
    resultado = _texto(texto, vencido or codigo_salida != 0)
    resultado["evidencia_proceso"] = {"codigo_salida": codigo_salida, "tiempo_agotado": vencido, "segundos": segundos, "accion": accion}
    return resultado
