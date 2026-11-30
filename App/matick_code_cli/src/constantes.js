"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const VERSION = "2.0.0";
const NOMBRE_APP = "Matick Code";
const SUBTITULO = "Agente avanzado de ingeniería en consola · Matick Studio LM";

const MODOS_PERMISO = Object.freeze(["manual", "aprobar", "automatico", "plan", "omitir"]);
const ETIQUETAS_MODO = Object.freeze({
  manual: { nombre: "Manual", descripcion: "Pide permiso antes de editar archivos o correr comandos", color: "amarillo" },
  aprobar: { nombre: "Aprobar ediciones", descripcion: "Edita archivos del proyecto sin preguntar; pide permiso en consola", color: "cian" },
  automatico: { nombre: "Automático", descripcion: "Aprueba acciones seguras de desarrollo; pregunta en cambios riesgosos", color: "verde" },
  plan: { nombre: "Modo Plan", descripcion: "Solo lectura: explora y diseña un plan sin modificar nada", color: "magenta" },
  omitir: { nombre: "Omitir permisos", descripcion: "Ejecuta sin pausas (mantiene bloqueo contra destrucción del sistema)", color: "rojo" },
});

const NIVELES_ESFUERZO = Object.freeze(["bajo", "medio", "alto", "maximo"]);
const MAPA_ESFUERZO_API = Object.freeze({
  bajo: "low",
  medio: "medium",
  alto: "high",
  maximo: "high",
});

const ESTILOS_SALIDA = Object.freeze(["predeterminado", "explicativo", "breve", "aprendizaje"]);
const TEMAS = Object.freeze(["matick", "oscuro", "claro"]);

const CARPETAS_IGNORADAS = new Set([
  ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
  "dist", "build", ".next", ".nuxt", ".cache", "target", ".idea", ".vscode",
  "obj", "bin", ".pytest_cache", ".mypy_cache", ".ruff_cache", "coverage",
  "backups",
]);

const COMANDOS_PROHIBIDOS = new RegExp(
  "(format-volume|\\bformat\\s+[a-z]:|diskpart|clear-disk|initialize-disk|remove-partition|bcdedit|" +
  "stop-computer|restart-computer|\\bshutdown\\b|reg\\s+delete|remove-itemproperty\\s+.*hklm|set-mppreference|" +
  "net\\s+user|remove-localuser|takeown|icacls\\s+.*\\s/grant|cipher\\s+/w|vssadmin\\s+delete|" +
  "remove-item[^|;]*-recurse[^|;]*\\s([a-z]:\\\\?\\s*$|[a-z]:\\\\(windows|users|program files))|" +
  "\\brd\\s+/s\\s+/q\\s+[a-z]:\\\\?\\s*$|\\bdel\\s+/[fsq].*\\s[a-z]:\\\\(windows|users|program files)|" +
  "\\brm\\s+-[rf]{1,2}\\s+/\\s*$)",
  "i"
);

const RUTAS_PROTEGIDAS = [
  "c:\\windows",
  "c:\\program files",
  "c:\\program files (x86)",
  "c:\\programdata\\microsoft",
];

function existeArchivo(p) {
  if (!p) return false;
  try {
    return fs.statSync(p).isFile();
  } catch {
    try {
      // En Windows 11, los App Execution Aliases (WindowsApps\pwsh.exe) son reparse points
      // donde statSync/existsSync fallan con EACCES, pero lstatSync + accessSync funcionan.
      const lst = fs.lstatSync(p);
      if (lst.isDirectory()) return false;
      fs.accessSync(p, fs.constants.F_OK);
      return true;
    } catch {
      return false;
    }
  }
}

function existeCarpeta(p) {
  try {
    return Boolean(p) && fs.statSync(p).isDirectory();
  } catch {
    return false;
  }
}

function detectarRaizMatick() {
  const candidatos = [];
  if (process.env.MATICK_ROOT) candidatos.push(process.env.MATICK_ROOT);
  if (process.env.MATICK_CODE_HOME && existeArchivo(path.join(process.env.MATICK_CODE_HOME, ".matick-root"))) {
    candidatos.push(process.env.MATICK_CODE_HOME);
  }
  const exeDir = path.dirname(process.execPath);
  candidatos.push(exeDir);
  candidatos.push(path.resolve(exeDir, ".."));
  candidatos.push(path.resolve(exeDir, "..", ".."));
  candidatos.push(path.resolve(__dirname, "..", "..", ".."));
  candidatos.push("C:\\IA\\Matick Studio LM");

  for (const c of candidatos) {
    if (
      existeArchivo(path.join(c, ".matick-root")) ||
      existeCarpeta(path.join(c, "App", "cloud", "matick_cloud"))
    ) {
      return path.resolve(c);
    }
  }
  return "C:\\IA\\Matick Studio LM";
}

function detectarCasaUsuario() {
  if (process.env.MATICK_CODE_HOME) {
    const p = path.resolve(process.env.MATICK_CODE_HOME);
    // Evitar confundir MATICK_CODE_HOME si alguien apuntó a la raíz de la app
    if (!existeArchivo(path.join(p, ".matick-root"))) {
      return p;
    }
  }
  const home = os.homedir() || process.env.USERPROFILE || process.env.LOCALAPPDATA || process.cwd();
  const nuevo = path.join(home, ".matick-code");
  return nuevo;
}

function detectarPowerShell(raizMatick) {
  if (process.platform !== "win32") {
    return process.env.SHELL || "/bin/bash";
  }
  const local = process.env.LOCALAPPDATA || "";
  const pf = process.env.ProgramFiles || "C:\\Program Files";
  const pf64 = process.env.ProgramW6432 || pf;
  const candidatos = [
    local ? path.join(local, "Microsoft", "WindowsApps", "pwsh.exe") : "",
    path.join(pf, "PowerShell", "7", "pwsh.exe"),
    path.join(pf64, "PowerShell", "7", "pwsh.exe"),
    path.join(raizMatick, "runtime", "powershell", "pwsh.exe"),
    "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
  ];
  for (const c of candidatos) {
    if (existeArchivo(c)) return c;
  }
  return "powershell.exe";
}

function detectarRuntimes(raizMatick) {
  const pwsh = detectarPowerShell(raizMatick);
  const python = existeArchivo(path.join(raizMatick, "runtime", "python", "3.15.2", "python.exe"))
    ? path.join(raizMatick, "runtime", "python", "3.15.2", "python.exe")
    : "python";
  const node = existeArchivo(path.join(raizMatick, "runtime", "node", "node.exe"))
    ? path.join(raizMatick, "runtime", "node", "node.exe")
    : process.execPath;
  const dotnet = existeArchivo(path.join(raizMatick, "tools", "dotnet", "dotnet.exe"))
    ? path.join(raizMatick, "tools", "dotnet", "dotnet.exe")
    : "dotnet";
  const java = existeArchivo(path.join(raizMatick, "runtime", "java", "bin", "java.exe"))
    ? path.join(raizMatick, "runtime", "java", "bin", "java.exe")
    : "java";
  const javac = existeArchivo(path.join(raizMatick, "runtime", "java", "bin", "javac.exe"))
    ? path.join(raizMatick, "runtime", "java", "bin", "javac.exe")
    : "javac";
  const cmd = process.env.COMSPEC || "C:\\Windows\\System32\\cmd.exe";
  const git = existeArchivo("C:\\Program Files\\Git\\cmd\\git.exe")
    ? "C:\\Program Files\\Git\\cmd\\git.exe"
    : "git";
  const bibliotecaPython = path.join(raizMatick, "App", "cloud", "matick_cloud", "matick_code_lib");

  return {
    raizMatick,
    pwsh,
    python,
    node,
    dotnet,
    java,
    javac,
    cmd,
    git,
    bibliotecaPython,
    temporales: path.join(raizMatick, "datos", "temporales", "matick-code"),
    skillsActivas: path.join(raizMatick, "Skills", "Activas"),
    habilidadesExtra: path.join(raizMatick, "Habilidades"),
    mcpMatick: path.join(raizMatick, "MCP", "config", "mcp.json"),
    ajustesMatick: path.join(raizMatick, "datos", "configuracion", "matick-code.json"),
    habilidadesConfig: path.join(raizMatick, "datos", "configuracion", "habilidades.json"),
    agentesConfig: path.join(raizMatick, "datos", "agentes.json"),
  };
}

function esRutaProtegida(rutaAbs) {
  const norm = path.resolve(rutaAbs).toLowerCase();
  if (norm.includes("\\privado\\") || norm.endsWith("\\privado")) return true;
  return RUTAS_PROTEGIDAS.some((p) => norm === p || norm.startsWith(p + "\\"));
}

module.exports = {
  VERSION,
  NOMBRE_APP,
  SUBTITULO,
  MODOS_PERMISO,
  ETIQUETAS_MODO,
  NIVELES_ESFUERZO,
  MAPA_ESFUERZO_API,
  ESTILOS_SALIDA,
  TEMAS,
  CARPETAS_IGNORADAS,
  COMANDOS_PROHIBIDOS,
  RUTAS_PROTEGIDAS,
  existeArchivo,
  existeCarpeta,
  detectarRaizMatick,
  detectarCasaUsuario,
  detectarPowerShell,
  detectarRuntimes,
  esRutaProtegida,
};
