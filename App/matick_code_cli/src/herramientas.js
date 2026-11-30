"use strict";

const { spawn, spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { CARPETAS_IGNORADAS, esRutaProtegida } = require("./constantes");
const { ejecutarCodigoMatick, LENGUAJES } = require("./motor_codigo");

// ------------------------------------------------------------------ Diff unificado limpio (LCS)
function generarDiffUnificado(textoViejo, textoNuevo, etiqueta) {
  const a = String(textoViejo || "").split(/\r?\n/);
  const b = String(textoNuevo || "").split(/\r?\n/);
  if (a.join("\n") === b.join("\n")) return "(Sin cambios)";

  // Para archivos muy grandes usar resumen directo para no consumir memoria O(n*m)
  if (a.length * b.length > 400000) {
    return [
      `--- a/${etiqueta}`,
      `+++ b/${etiqueta}`,
      `@@ archivo grande: ${a.length} líneas -> ${b.length} líneas @@`,
      ...b.slice(0, 30).map((l) => `+${l}`),
    ].join("\n");
  }

  const m = a.length;
  const n = b.length;
  const dp = Array.from({ length: m + 1 }, () => new Uint32Array(n + 1));
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const ops = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      ops.push({ t: " ", l: a[i], ia: i + 1, ib: j + 1 });
      i++; j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      ops.push({ t: "-", l: a[i], ia: i + 1, ib: j + 1 });
      i++;
    } else {
      ops.push({ t: "+", l: b[j], ia: i + 1, ib: j + 1 });
      j++;
    }
  }
  while (i < m) { ops.push({ t: "-", l: a[i], ia: i + 1, ib: j + 1 }); i++; }
  while (j < n) { ops.push({ t: "+", l: b[j], ia: i + 1, ib: j + 1 }); j++; }

  const contexto = 3;
  const cambios = ops.map((op, idx) => (op.t !== " " ? idx : -1)).filter((x) => x >= 0);
  if (!cambios.length) return "(Sin cambios)";

  const salida = [`--- a/${etiqueta}`, `+++ b/${etiqueta}`];
  let grupoInicio = Math.max(0, cambios[0] - contexto);
  let grupoFin = Math.min(ops.length - 1, cambios[0] + contexto);

  const emitirGrupo = (ini, fin) => {
    const slice = ops.slice(ini, fin + 1);
    const aIni = slice[0].ia;
    const bIni = slice[0].ib;
    const aCnt = slice.filter((o) => o.t !== "+").length;
    const bCnt = slice.filter((o) => o.t !== "-").length;
    salida.push(`@@ -${aIni},${aCnt} +${bIni},${bCnt} @@`);
    for (const o of slice) salida.push(`${o.t}${o.l}`);
  };

  for (let k = 1; k < cambios.length; k++) {
    const idx = cambios[k];
    if (idx - contexto <= grupoFin + 1) {
      grupoFin = Math.min(ops.length - 1, idx + contexto);
    } else {
      emitirGrupo(grupoInicio, grupoFin);
      grupoInicio = Math.max(0, idx - contexto);
      grupoFin = Math.min(ops.length - 1, idx + contexto);
    }
  }
  emitirGrupo(grupoInicio, grupoFin);
  return salida.join("\n");
}

// ------------------------------------------------------------------ Utilidades de archivos
function resolverRuta(cwd, objetivo) {
  const s = String(objetivo || ".");
  return path.isAbsolute(s) ? path.resolve(s) : path.resolve(cwd, s);
}

function esArchivoBinario(ruta) {
  const fd = fs.openSync(ruta, "r");
  try {
    const buf = Buffer.alloc(1024);
    const n = fs.readSync(fd, buf, 0, 1024, 0);
    for (let i = 0; i < n; i++) {
      if (buf[i] === 0) return true;
    }
    return false;
  } finally {
    fs.closeSync(fd);
  }
}

function arbolProyecto(cwd, profMax = 2, maxEntradas = 120) {
  const lineas = [`${path.basename(cwd)}/`];
  let total = 0;

  function caminar(actual, prefijo, prof) {
    if (prof > profMax || total >= maxEntradas) return;
    let items;
    try {
      items = fs.readdirSync(actual, { withFileTypes: true });
    } catch {
      return;
    }
    items = items
      .filter((d) => !CARPETAS_IGNORADAS.has(d.name))
      .sort((a, b) => {
        if (a.isDirectory() !== b.isDirectory()) return a.isDirectory() ? -1 : 1;
        return a.name.localeCompare(b.name, "es", { sensitivity: "base" });
      });

    for (let i = 0; i < items.length; i++) {
      if (total >= maxEntradas) {
        lineas.push(`${prefijo}… (truncado)`);
        return;
      }
      const item = items[i];
      const esUltimo = i === items.length - 1;
      lineas.push(`${prefijo}${esUltimo ? "└── " : "├── "}${item.name}${item.isDirectory() ? "/" : ""}`);
      total++;
      if (item.isDirectory()) {
        caminar(path.join(actual, item.name), prefijo + (esUltimo ? "    " : "│   "), prof + 1);
      }
    }
  }

  caminar(cwd, "", 1);
  return lineas.join("\n");
}

function globSimpleARegex(patron) {
  let s = String(patron || "*").replace(/\\/g, "/").trim();
  if (!s.includes("/")) s = `**/${s}`;
  let rx = "^";
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === "*" && s[i + 1] === "*") {
      if (s[i + 2] === "/") { rx += "(?:.*/)?"; i += 2; }
      else { rx += ".*"; i += 1; }
    } else if (c === "*") {
      rx += "[^/]*";
    } else if (c === "?") {
      rx += "[^/]";
    } else if (/[.+^${}()|[\]\\]/.test(c)) {
      rx += "\\" + c;
    } else {
      rx += c;
    }
  }
  return new RegExp(rx + "$", "i");
}

function esIpPrivada(host) {
  const h = String(host || "").toLowerCase();
  if (["localhost", "127.0.0.1", "::1", "0.0.0.0"].includes(h)) return true;
  if (h.endsWith(".local") || h.endsWith(".internal")) return true;
  if (net.isIPv4(h)) {
    const p = h.split(".").map(Number);
    if (p[0] === 10 || p[0] === 127) return true;
    if (p[0] === 169 && p[1] === 254) return true;
    if (p[0] === 192 && p[1] === 168) return true;
    if (p[0] === 172 && p[1] >= 16 && p[1] <= 31) return true;
  }
  return false;
}

// ------------------------------------------------------------------ Esquemas en español de México
const ESQUEMAS_HERRAMIENTAS = [
  {
    type: "function",
    function: {
      name: "leer_archivo",
      description: "Lee un archivo de texto mostrando números de línea. Úsalo siempre antes de editar un archivo.",
      parameters: {
        type: "object",
        properties: {
          ruta: { type: "string", description: "Ruta relativa o absoluta del archivo." },
          linea_inicio: { type: "integer", description: "Línea inicial (1-indexada)." },
          linea_fin: { type: "integer", description: "Línea final (inclusiva)." },
        },
        required: ["ruta"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "escribir_archivo",
      description: "Crea un archivo nuevo o sobrescribe uno existente (guarda punto de control automático para /deshacer).",
      parameters: {
        type: "object",
        properties: {
          ruta: { type: "string", description: "Ruta del archivo a escribir." },
          contenido: { type: "string", description: "Contenido completo UTF-8 del archivo." },
        },
        required: ["ruta", "contenido"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "editar_archivo",
      description: "Edita un archivo existente reemplazando un bloque exacto (texto_anterior → texto_nuevo). Prefiere esta herramienta sobre escribir_archivo.",
      parameters: {
        type: "object",
        properties: {
          ruta: { type: "string", description: "Ruta del archivo a editar." },
          texto_anterior: { type: "string", description: "Bloque exacto que existe actualmente en el archivo." },
          texto_nuevo: { type: "string", description: "Nuevo bloque que lo reemplazará." },
          reemplazar_todo: { type: "boolean", description: "Si es true, reemplaza todas las apariciones; por defecto exige coincidencia única." },
        },
        required: ["ruta", "texto_anterior", "texto_nuevo"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "editar_lote",
      description: "Aplica varias ediciones atómicas sobre un mismo archivo; si una falla, el archivo queda intacto.",
      parameters: {
        type: "object",
        properties: {
          ruta: { type: "string", description: "Ruta del archivo." },
          cambios: {
            type: "array",
            description: "Lista ordenada de objetos {texto_anterior, texto_nuevo}.",
            items: {
              type: "object",
              properties: {
                texto_anterior: { type: "string" },
                texto_nuevo: { type: "string" },
              },
              required: ["texto_anterior", "texto_nuevo"],
            },
          },
        },
        required: ["ruta", "cambios"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "listar_carpeta",
      description: "Muestra el árbol de archivos y subcarpetas ignorando dependencias y temporales.",
      parameters: {
        type: "object",
        properties: {
          ruta: { type: "string", description: "Carpeta base (por defecto '.')." },
          profundidad: { type: "integer", description: "Profundidad máxima (1 a 5, por defecto 3)." },
        },
      },
    },
  },
  {
    type: "function",
    function: {
      name: "buscar_archivos",
      description: "Busca archivos por patrón glob (ej. '**/*.py', 'src/*.js'), ordenados por última modificación.",
      parameters: {
        type: "object",
        properties: {
          patron: { type: "string", description: "Patrón glob a buscar." },
          ruta: { type: "string", description: "Carpeta base (por defecto '.')." },
          limite: { type: "integer", description: "Máximo de resultados (por defecto 60)." },
        },
        required: ["patron"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "buscar_texto",
      description: "Busca texto o expresiones regulares en archivos del proyecto con líneas de contexto opcionales.",
      parameters: {
        type: "object",
        properties: {
          patron: { type: "string", description: "Texto o expresión regular." },
          ruta: { type: "string", description: "Carpeta o archivo donde buscar (por defecto '.')." },
          filtro: { type: "string", description: "Filtro glob opcional de archivo, ej. '*.py' o '*.js'." },
          contexto: { type: "integer", description: "Líneas de contexto antes y después (0 a 5)." },
          modo: { type: "string", enum: ["contenido", "archivos", "conteo"], description: "Formato del resultado." },
          sensible_mayusculas: { type: "boolean", description: "Respetar mayúsculas y minúsculas." },
        },
        required: ["patron"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "ejecutar_consola",
      description: "Ejecuta un comando en PowerShell 7.7 (Windows) o Bash. Soporta ejecución en segundo plano con ID.",
      parameters: {
        type: "object",
        properties: {
          comando: { type: "string", description: "Comando de consola a ejecutar." },
          carpeta: { type: "string", description: "Carpeta de trabajo (opcional)." },
          segundos: { type: "integer", description: "Tiempo máximo en segundos (por defecto 60)." },
          en_segundo_plano: { type: "boolean", description: "Si es true, devuelve un ID inmediatamente y sigue corriendo." },
        },
        required: ["comando"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "leer_proceso",
      description: "Lee la salida acumulada y el estado de un proceso lanzado en segundo plano.",
      parameters: {
        type: "object",
        properties: {
          id: { type: "string", description: "ID del proceso en segundo plano." },
        },
        required: ["id"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "detener_proceso",
      description: "Termina un proceso lanzado en segundo plano y todos sus hijos.",
      parameters: {
        type: "object",
        properties: {
          id: { type: "string", description: "ID del proceso en segundo plano." },
        },
        required: ["id"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "ejecutar_codigo",
      description: "Motor multi-lenguaje de Matick Code: ejecuta o revisa sintaxis/compilación en 8 lenguajes (python, javascript, typescript, sql, csharp, java, powershell, cmd) usando los runtimes portables de Matick Studio LM.",
      parameters: {
        type: "object",
        properties: {
          lenguaje: { type: "string", enum: LENGUAJES, description: "Lenguaje de programación." },
          comando: { type: "string", description: "Código fuente inline a ejecutar o revisar." },
          archivo: { type: "string", description: "Archivo o proyecto existente a ejecutar/revisar." },
          accion: { type: "string", enum: ["ejecutar", "revisar"], description: "ejecutar (por defecto) o revisar sintaxis/compilar." },
          carpeta: { type: "string", description: "Carpeta de trabajo opcional." },
          segundos: { type: "integer", description: "Tiempo máximo en segundos." },
        },
      },
    },
  },
  {
    type: "function",
    function: {
      name: "git_herramienta",
      description: "Consulta estado, diferencias, historial, ramas o worktrees de Git en el repositorio actual.",
      parameters: {
        type: "object",
        properties: {
          accion: {
            type: "string",
            enum: ["estado", "diferencias", "historial", "ramas", "trabajo_listar", "trabajo_crear"],
            description: "Operación de Git a ejecutar.",
          },
          argumento: { type: "string", description: "Ruta, rama, nombre de worktree o cantidad según la acción." },
        },
        required: ["accion"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "consultar_web",
      description: "Descarga una página o recurso HTTP/HTTPS público y devuelve su texto limpio (con protección anti-SSRF).",
      parameters: {
        type: "object",
        properties: {
          url: { type: "string", description: "URL http:// o https:// a consultar." },
        },
        required: ["url"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "buscar_rag_matick",
      description: "Busca en la base de conocimiento RAG local de Matick Studio LM.",
      parameters: {
        type: "object",
        properties: {
          consulta: { type: "string", description: "Pregunta o términos a buscar en los RAGs locales." },
          coleccion: { type: "string", description: "Colección RAG opcional." },
        },
        required: ["consulta"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "lista_tareas",
      description: "Administra el plan de tareas visibles de la sesión actual (pendiente, en_progreso, hecha, bloqueada).",
      parameters: {
        type: "object",
        properties: {
          accion: { type: "string", enum: ["ver", "definir", "actualizar"], description: "Operación sobre la lista de tareas." },
          tareas: {
            type: "array",
            description: "Lista completa de tareas para accion=definir.",
            items: {
              type: "object",
              properties: {
                id: { type: "string" },
                titulo: { type: "string" },
                estado: { type: "string", enum: ["pendiente", "en_progreso", "hecha", "bloqueada"] },
              },
              required: ["titulo"],
            },
          },
          id: { type: "string", description: "ID de tarea a actualizar." },
          estado: { type: "string", enum: ["pendiente", "en_progreso", "hecha", "bloqueada"] },
        },
        required: ["accion"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "memoria_proyecto",
      description: "Lee, guarda o busca notas persistentes del proyecto en .matick/memoria.",
      parameters: {
        type: "object",
        properties: {
          accion: { type: "string", enum: ["listar", "leer", "guardar", "buscar"] },
          nombre: { type: "string", description: "Nombre de la nota (para leer/guardar)." },
          contenido: { type: "string", description: "Texto Markdown (para guardar)." },
          consulta: { type: "string", description: "Texto a buscar (para buscar)." },
        },
        required: ["accion"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "usar_habilidad",
      description: "Carga las instrucciones completas de una habilidad SKILL.md disponible en Matick Studio LM o en el proyecto.",
      parameters: {
        type: "object",
        properties: {
          nombre: { type: "string", description: "Nombre de la habilidad a cargar." },
        },
        required: ["nombre"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "lanzar_subagente",
      description: "Delega una subtarea a un subagente autónomo con contexto propio (explorador, planificador, revisor, programador o personalizado) y recibe un resumen conciso.",
      parameters: {
        type: "object",
        properties: {
          perfil: { type: "string", description: "Perfil: explorador (solo lectura), planificador, revisor, programador o uno personalizado." },
          tarea: { type: "string", description: "Descripción clara y autocontenida de lo que debe hacer y devolver." },
        },
        required: ["tarea"],
      },
    },
  },
  {
    type: "function",
    function: {
      name: "preguntar_usuario",
      description: "Hace una pregunta concreta a la persona con opciones numeradas cuando falta una decisión real.",
      parameters: {
        type: "object",
        properties: {
          pregunta: { type: "string", description: "Pregunta clara en español de México." },
          opciones: { type: "array", items: { type: "string" }, description: "Opciones opcionales para elegir." },
        },
        required: ["pregunta"],
      },
    },
  },
];

// ------------------------------------------------------------------ Registro de procesos en segundo plano
class GestorProcesos {
  constructor() {
    this.procesos = new Map();
  }

  iniciar(comando, cwd, shell, env) {
    const id = "proc-" + crypto.randomBytes(3).toString("hex");
    const esWin = process.platform === "win32";
    const esPwsh = /pwsh|powershell/i.test(shell);
    const args = esWin && esPwsh
      ? ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", comando]
      : ["-c", comando];
    const hijo = spawn(shell, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"], windowsHide: true });
    const reg = {
      id,
      comando,
      cwd,
      pid: hijo.pid,
      vivo: true,
      codigo: null,
      salida: "",
      creado: Date.now(),
      hijo,
    };
    const anexar = (chunk) => {
      reg.salida += chunk.toString("utf8");
      if (reg.salida.length > 100000) reg.salida = reg.salida.slice(-100000);
    };
    hijo.stdout.on("data", anexar);
    hijo.stderr.on("data", anexar);
    hijo.on("exit", (code) => {
      reg.vivo = false;
      reg.codigo = code;
    });
    this.procesos.set(id, reg);
    return reg;
  }

  leer(id) {
    const reg = this.procesos.get(id);
    if (!reg) return null;
    return {
      id: reg.id,
      pid: reg.pid,
      comando: reg.comando,
      vivo: reg.vivo,
      codigo: reg.codigo,
      salida: reg.salida.slice(-12000),
    };
  }

  detener(id) {
    const reg = this.procesos.get(id);
    if (!reg) return false;
    if (reg.vivo && reg.pid) {
      if (process.platform === "win32") {
        spawnSync("taskkill", ["/T", "/F", "/PID", String(reg.pid)], { windowsHide: true });
      } else {
        try { reg.hijo.kill("SIGTERM"); } catch { /* noop */ }
      }
      reg.vivo = false;
    }
    return true;
  }

  cerrarTodos() {
    for (const id of this.procesos.keys()) this.detener(id);
  }
}

// ------------------------------------------------------------------ Previsualización para confirmación
function previsualizarHerramienta(nombre, args, cwd) {
  if (nombre === "ejecutar_consola") {
    return { titulo: "Ejecutar comando en consola", tipo: "comando", contenido: String(args.comando || "") };
  }
  if (nombre === "ejecutar_codigo") {
    return {
      titulo: `Matick Code (${args.lenguaje || "auto"} · ${args.accion || "ejecutar"})`,
      tipo: "comando",
      contenido: String(args.archivo || args.comando || "").slice(0, 2000),
    };
  }
  if (nombre === "escribir_archivo") {
    const abs = resolverRuta(cwd, args.ruta);
    const nuevo = String(args.contenido || "");
    if (fs.existsSync(abs) && fs.statSync(abs).isFile()) {
      const viejo = fs.readFileSync(abs, "utf8");
      return { titulo: `Sobrescribir ${args.ruta}`, tipo: "diff", contenido: generarDiffUnificado(viejo, nuevo, args.ruta) };
    }
    const lineas = nuevo.split(/\r?\n/);
    const muestra = lineas.slice(0, 35).map((l) => `+${l}`).join("\n") + (lineas.length > 35 ? `\n… (+${lineas.length - 35} líneas)` : "");
    return { titulo: `Crear ${args.ruta}`, tipo: "diff", contenido: muestra };
  }
  if (nombre === "editar_archivo") {
    const abs = resolverRuta(cwd, args.ruta);
    if (fs.existsSync(abs) && fs.statSync(abs).isFile()) {
      const viejo = fs.readFileSync(abs, "utf8");
      const ant = String(args.texto_anterior || "");
      const nue = String(args.texto_nuevo || "");
      const actualizado = args.reemplazar_todo ? viejo.split(ant).join(nue) : viejo.replace(ant, nue);
      return { titulo: `Editar ${args.ruta}`, tipo: "diff", contenido: generarDiffUnificado(viejo, actualizado, args.ruta) };
    }
    return { titulo: `Editar ${args.ruta}`, tipo: "diff", contenido: generarDiffUnificado(args.texto_anterior, args.texto_nuevo, args.ruta) };
  }
  if (nombre === "editar_lote") {
    return {
      titulo: `Editar lote en ${args.ruta} (${(args.cambios || []).length} cambios)`,
      tipo: "texto",
      contenido: JSON.stringify(args.cambios || [], null, 2).slice(0, 1500),
    };
  }
  return { titulo: nombre, tipo: "texto", contenido: JSON.stringify(args || {}, null, 2).slice(0, 1500) };
}

function reemplazarResiliente(contenido, ant, nue, reemplazarTodo = false) {
  if (!ant) return { ok: false, error: "texto_anterior no puede estar vacío." };
  // Nivel 1: exacto
  const partes = contenido.split(ant);
  const veces = partes.length - 1;
  if (veces === 1 || (reemplazarTodo && veces > 1)) {
    const actualizado = reemplazarTodo ? partes.join(nue) : contenido.replace(ant, nue);
    return { ok: true, actualizado, veces: reemplazarTodo ? veces : 1, nivel: "exacto" };
  }
  if (veces > 1 && !reemplazarTodo) {
    return { ok: false, error: `texto_anterior aparece ${veces} veces. Agrega más contexto o pasa reemplazar_todo: true.` };
  }
  // Nivel 2: normalizar CRLF ↔ LF preservando fin de línea del archivo original
  const eol = contenido.includes("\r\n") ? "\r\n" : "\n";
  const srcLf = contenido.replace(/\r\n/g, "\n");
  const antLf = ant.replace(/\r\n/g, "\n");
  const nueLf = nue.replace(/\r\n/g, "\n");
  const partes2 = srcLf.split(antLf);
  const veces2 = partes2.length - 1;
  if (veces2 === 1 || (reemplazarTodo && veces2 > 1)) {
    const actLf = reemplazarTodo ? partes2.join(nueLf) : srcLf.replace(antLf, nueLf);
    const actualizado = eol === "\r\n" ? actLf.replace(/\n/g, "\r\n") : actLf;
    return { ok: true, actualizado, veces: reemplazarTodo ? veces2 : 1, nivel: "eol" };
  }
  if (veces2 > 1 && !reemplazarTodo) {
    return { ok: false, error: `texto_anterior aparece ${veces2} veces (al normalizar saltos de línea). Agrega más contexto.` };
  }
  // Nivel 3: coincidencia única por líneas ignorando espacios finales
  const srcL = srcLf.split("\n");
  const antL = antLf.split("\n").map((l) => l.replace(/[ \t]+$/, ""));
  const hits = [];
  for (let i = 0; i <= srcL.length - antL.length; i++) {
    let match = true;
    for (let j = 0; j < antL.length; j++) {
      if (srcL[i + j].replace(/[ \t]+$/, "") !== antL[j]) { match = false; break; }
    }
    if (match) hits.push(i);
  }
  if (hits.length === 1 || (reemplazarTodo && hits.length > 1)) {
    const nueL = nueLf.split("\n");
    const copia = [...srcL];
    const aplicar = reemplazarTodo ? [...hits].reverse() : [hits[0]];
    for (const idx of aplicar) copia.splice(idx, antL.length, ...nueL);
    const actLf = copia.join("\n");
    const actualizado = eol === "\r\n" ? actLf.replace(/\n/g, "\r\n") : actLf;
    return { ok: true, actualizado, veces: aplicar.length, nivel: "espacios_finales" };
  }
  if (hits.length > 1) {
    return { ok: false, error: `texto_anterior coincide ${hits.length} veces al ignorar espacios finales. Agrega más contexto.` };
  }
  return { ok: false, error: "texto_anterior no coincide en el archivo. Usa leer_archivo para verificar las líneas exactas." };
}

function verificarSintaxisPostEdicion(abs, cfg) {
  const ext = path.extname(abs).toLowerCase();
  try {
    if (ext === ".json") {
      JSON.parse(fs.readFileSync(abs, "utf8"));
      return "\n[Verificación automática JSON: OK]";
    }
    if (ext === ".py" && cfg?.runtimes?.python && fs.existsSync(cfg.runtimes.python)) {
      const r = spawnSync(cfg.runtimes.python, ["-m", "py_compile", abs], { encoding: "utf8", timeout: 10000, windowsHide: true });
      return r.status === 0
        ? "\n[Verificación automática Python (py_compile): OK]"
        : `\n[ERROR DE SINTAXIS PYTHON]: ${(r.stderr || r.stdout || "").trim().slice(0, 600)}\nCorrige este error de inmediato.`;
    }
    if ([".js", ".mjs", ".cjs"].includes(ext) && cfg?.runtimes?.node && fs.existsSync(cfg.runtimes.node)) {
      const r = spawnSync(cfg.runtimes.node, ["--check", abs], { encoding: "utf8", timeout: 10000, windowsHide: true });
      return r.status === 0
        ? "\n[Verificación automática JS (node --check): OK]"
        : `\n[ERROR DE SINTAXIS JS]: ${(r.stderr || r.stdout || "").trim().slice(0, 600)}\nCorrige este error de inmediato.`;
    }
    if (ext === ".ps1" && cfg?.shell) {
      const esc = abs.replace(/'/g, "''");
      const cmd = `$e=$null;[System.Management.Automation.Language.Parser]::ParseFile('${esc}',[ref]$null,[ref]$e)|Out-Null;if($e -and $e.Count -gt 0){$e|ForEach-Object{"L$($_.Extent.StartLineNumber): $($_.Message)"};exit 1}`;
      const r = spawnSync(cfg.shell, ["-NoLogo", "-NoProfile", "-Command", cmd], { encoding: "utf8", timeout: 10000, windowsHide: true });
      return r.status === 0
        ? "\n[Verificación automática PowerShell: OK]"
        : `\n[ERROR DE SINTAXIS POWERSHELL]: ${(r.stdout || r.stderr || "").trim().slice(0, 600)}\nCorrige este error de inmediato.`;
    }
  } catch (err) {
    return `\n[ERROR DE SINTAXIS ${ext.toUpperCase()}]: ${err.message}\nCorrige este error de inmediato.`;
  }
  return "";
}

// ------------------------------------------------------------------ Ejecutor unificado
async function ejecutarHerramienta(nombre, args, ctx) {
  const { cwd, cfg, sesiones, sesionId, turno, tareas, memoria, habilidades, cliente, mcp, procesos, ejecutarSubagente, preguntarUsuario } = ctx;

  try {
    if (nombre.startsWith("mcp__") && mcp) {
      return await mcp.ejecutarHerramientaMcp(nombre, args);
    }

    switch (nombre) {
      case "leer_archivo": {
        const abs = resolverRuta(cwd, args.ruta);
        if (!fs.existsSync(abs) || !fs.statSync(abs).isFile()) {
          return `Error: el archivo «${args.ruta}» no existe.`;
        }
        if (esArchivoBinario(abs)) {
          const stat = fs.statSync(abs);
          return `Archivo binario (${stat.size} bytes): ${abs}. Usa herramientas específicas para inspeccionarlo.`;
        }
        const lineas = fs.readFileSync(abs, "utf8").split(/\r?\n/);
        const ini = Math.max(1, Number(args.linea_inicio) || 1);
        const fin = Math.min(lineas.length, Number(args.linea_fin) || Math.min(lineas.length, ini + 399));
        if (ini > lineas.length && lineas.length > 0) {
          return `Error: linea_inicio (${ini}) excede el total de líneas (${lineas.length}).`;
        }
        const salida = [];
        for (let i = ini; i <= fin; i++) {
          salida.push(`${String(i).padStart(4, " ")} │ ${lineas[i - 1]}`);
        }
        if (fin < lineas.length) {
          salida.push(`… (mostrando líneas ${ini}-${fin} de ${lineas.length})`);
        }
        return salida.length ? salida.join("\n") : "(archivo vacío)";
      }

      case "escribir_archivo": {
        const abs = resolverRuta(cwd, args.ruta);
        if (esRutaProtegida(abs)) return `Error: ruta protegida por el sistema (${abs}).`;
        if (sesiones && sesionId) sesiones.registrarPuntoControl(sesionId, turno, abs);
        fs.mkdirSync(path.dirname(abs), { recursive: true });
        fs.writeFileSync(abs, String(args.contenido ?? ""), "utf8");
        const bytes = Buffer.byteLength(String(args.contenido ?? ""), "utf8");
        const chk = verificarSintaxisPostEdicion(abs, cfg);
        return `Archivo guardado correctamente: ${abs} (${bytes} bytes).${chk}`;
      }

      case "editar_archivo": {
        const abs = resolverRuta(cwd, args.ruta);
        if (esRutaProtegida(abs)) return `Error: ruta protegida por el sistema (${abs}).`;
        if (!fs.existsSync(abs) || !fs.statSync(abs).isFile()) {
          return `Error: el archivo «${args.ruta}» no existe.`;
        }
        const contenido = fs.readFileSync(abs, "utf8");
        const ant = String(args.texto_anterior ?? "");
        const nue = String(args.texto_nuevo ?? "");
        const resRep = reemplazarResiliente(contenido, ant, nue, Boolean(args.reemplazar_todo));
        if (!resRep.ok) return `Error: ${resRep.error}`;
        if (sesiones && sesionId) sesiones.registrarPuntoControl(sesionId, turno, abs);
        fs.writeFileSync(abs, resRep.actualizado, "utf8");
        const diff = generarDiffUnificado(contenido, resRep.actualizado, args.ruta).slice(0, 1800);
        const chk = verificarSintaxisPostEdicion(abs, cfg);
        return `Archivo editado correctamente (${resRep.veces} reemplazo(s) · ${resRep.nivel}): ${abs}${chk}\n${diff}`;
      }

      case "editar_lote": {
        const abs = resolverRuta(cwd, args.ruta);
        if (esRutaProtegida(abs)) return `Error: ruta protegida por el sistema (${abs}).`;
        if (!fs.existsSync(abs) || !fs.statSync(abs).isFile()) {
          return `Error: el archivo «${args.ruta}» no existe.`;
        }
        const cambios = Array.isArray(args.cambios) ? args.cambios : [];
        if (!cambios.length) return "Error: la lista de cambios está vacía.";
        const original = fs.readFileSync(abs, "utf8");
        let contenido = original;
        for (let idx = 0; idx < cambios.length; idx++) {
          const { texto_anterior: ant, texto_nuevo: nue } = cambios[idx] || {};
          const r = reemplazarResiliente(contenido, String(ant || ""), String(nue ?? ""), false);
          if (!r.ok) {
            return `Error en cambio #${idx + 1}: ${r.error} Ningún cambio fue escrito.`;
          }
          contenido = r.actualizado;
        }
        if (sesiones && sesionId) sesiones.registrarPuntoControl(sesionId, turno, abs);
        fs.writeFileSync(abs, contenido, "utf8");
        const diff = generarDiffUnificado(original, contenido, args.ruta).slice(0, 2200);
        const chk = verificarSintaxisPostEdicion(abs, cfg);
        return `Se aplicaron ${cambios.length} cambios atómicos en ${abs}.${chk}\n${diff}`;
      }

      case "listar_carpeta": {
        const abs = resolverRuta(cwd, args.ruta || ".");
        if (!fs.existsSync(abs) || !fs.statSync(abs).isDirectory()) {
          return `Error: la carpeta «${args.ruta || "."}» no existe.`;
        }
        const prof = Math.max(1, Math.min(5, Number(args.profundidad) || 3));
        return arbolProyecto(abs, prof, 220);
      }

      case "buscar_archivos": {
        const base = resolverRuta(cwd, args.ruta || ".");
        if (!fs.existsSync(base)) return `Error: la carpeta «${args.ruta || "."}» no existe.`;
        const rx = globSimpleARegex(args.patron);
        const limite = Math.max(1, Math.min(300, Number(args.limite) || 60));
        const encontrados = [];

        const recorrer = (dir) => {
          let items;
          try { items = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
          for (const item of items) {
            if (CARPETAS_IGNORADAS.has(item.name)) continue;
            const full = path.join(dir, item.name);
            if (item.isDirectory()) {
              recorrer(full);
            } else {
              const rel = path.relative(base, full).replace(/\\/g, "/");
              if (rx.test(rel)) {
                let mtime = 0;
                try { mtime = fs.statSync(full).mtimeMs; } catch { /* noop */ }
                encontrados.push({ rel, mtime });
              }
            }
          }
        };
        recorrer(base);
        encontrados.sort((a, b) => b.mtime - a.mtime);
        const top = encontrados.slice(0, limite).map((x) => x.rel);
        if (!top.length) return `Sin archivos que coincidan con «${args.patron}».`;
        if (encontrados.length > limite) top.push(`… (${encontrados.length - limite} más)`);
        return top.join("\n");
      }

      case "buscar_texto": {
        const base = resolverRuta(cwd, args.ruta || ".");
        if (!fs.existsSync(base)) return `Error: ruta inexistente «${args.ruta || "."}».`;
        const flags = args.sensible_mayusculas ? "g" : "gi";
        let rx;
        try { rx = new RegExp(args.patron, flags); } catch (e) { return `Error en expresión regular: ${e.message}`; }
        const filtroRx = args.filtro ? globSimpleARegex(args.filtro) : null;
        const ctxN = Math.max(0, Math.min(5, Number(args.contexto) || 0));
        const modo = args.modo || "contenido";
        const resultados = [];
        let totalHits = 0;

        const analizarArchivo = (full) => {
          if (resultados.length >= 120) return;
          const rel = path.relative(cwd, full).replace(/\\/g, "/");
          if (filtroRx && !filtroRx.test(rel) && !filtroRx.test(path.basename(full))) return;
          let stat;
          try { stat = fs.statSync(full); } catch { return; }
          if (stat.size > 1_500_000 || esArchivoBinario(full)) return;
          let txt;
          try { txt = fs.readFileSync(full, "utf8"); } catch { return; }
          const lineas = txt.split(/\r?\n/);
          let hitsArchivo = 0;
          for (let i = 0; i < lineas.length; i++) {
            rx.lastIndex = 0;
            if (rx.test(lineas[i])) {
              hitsArchivo++;
              totalHits++;
              if (modo === "contenido" && resultados.length < 120) {
                if (ctxN > 0) {
                  const ini = Math.max(0, i - ctxN);
                  const fin = Math.min(lineas.length - 1, i + ctxN);
                  const bloque = [];
                  for (let k = ini; k <= fin; k++) {
                    const marca = k === i ? ">" : " ";
                    bloque.push(`${rel}:${k + 1}:${marca} ${lineas[k].slice(0, 180)}`);
                  }
                  resultados.push(bloque.join("\n"));
                } else {
                  resultados.push(`${rel}:${i + 1}: ${lineas[i].trim().slice(0, 180)}`);
                }
              }
            }
          }
          if (hitsArchivo > 0) {
            if (modo === "archivos") resultados.push(rel);
            else if (modo === "conteo") resultados.push(`${rel}: ${hitsArchivo}`);
          }
        };

        const caminar = (p) => {
          if (resultados.length >= 120) return;
          const st = fs.statSync(p);
          if (st.isFile()) { analizarArchivo(p); return; }
          let items;
          try { items = fs.readdirSync(p, { withFileTypes: true }); } catch { return; }
          for (const item of items) {
            if (CARPETAS_IGNORADAS.has(item.name)) continue;
            const full = path.join(p, item.name);
            if (item.isDirectory()) caminar(full);
            else analizarArchivo(full);
          }
        };
        caminar(base);
        if (!resultados.length) return `No se encontraron coincidencias para «${args.patron}».`;
        if (resultados.length >= 120) resultados.push(`… (límite mostrado; ${totalHits} coincidencias totales)`);
        return resultados.join("\n");
      }

      case "ejecutar_consola": {
        const cmd = String(args.comando || "");
        const dir = args.carpeta ? resolverRuta(cwd, args.carpeta) : cwd;
        const env = { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8", MATICK_ROOT: cfg.raiz_matick };
        if (args.en_segundo_plano) {
          const reg = procesos.iniciar(cmd, dir, cfg.shell, env);
          return `Proceso iniciado en segundo plano. ID: ${reg.id} · PID: ${reg.pid}. Usa leer_proceso o detener_proceso con este ID.`;
        }
        const timeoutMs = Math.max(5, Math.min(600, Number(args.segundos) || 60)) * 1000;
        const esWin = process.platform === "win32";
        const esPwsh = /pwsh|powershell/i.test(cfg.shell);
        const procArgs = esWin && esPwsh
          ? ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
            "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + cmd]
          : ["-c", cmd];

        const inicio = Date.now();
        const res = spawnSync(cfg.shell, procArgs, {
          cwd: dir,
          env,
          encoding: "utf8",
          timeout: timeoutMs,
          maxBuffer: 10 * 1024 * 1024,
          windowsHide: true,
        });
        const seg = ((Date.now() - inicio) / 1000).toFixed(2);
        if (res.error && res.error.code === "ETIMEDOUT") {
          return `Error: el comando superó el límite de ${timeoutMs / 1000}s.`;
        }
        const out = String(res.stdout || "").trim();
        const err = String(res.stderr || "").trim();
        const bloques = [`Código de salida: ${res.status ?? -1} (${seg}s)`];
        if (out) bloques.push(`SALIDA:\n${out.slice(0, 10000)}`);
        if (err) bloques.push(`ERRORES:\n${err.slice(0, 4000)}`);
        return bloques.join("\n");
      }

      case "leer_proceso": {
        const info = procesos.leer(String(args.id || ""));
        if (!info) return `No existe el proceso en segundo plano «${args.id}».`;
        return `ID: ${info.id} · PID: ${info.pid} · Estado: ${info.vivo ? "en ejecución" : `terminado (código ${info.codigo})`}\n---\n${info.salida || "(sin salida aún)"}`;
      }

      case "detener_proceso": {
        const ok = procesos.detener(String(args.id || ""));
        return ok ? `Proceso ${args.id} detenido.` : `No se encontró el proceso ${args.id}.`;
      }

      case "ejecutar_codigo": {
        const r = ejecutarCodigoMatick({
          lenguaje: args.lenguaje || "",
          comando: args.comando || "",
          archivo: args.archivo || "",
          accion: args.accion || "ejecutar",
          carpeta: args.carpeta ? resolverRuta(cwd, args.carpeta) : cwd,
          segundos: args.segundos || 0,
          runtimes: cfg.runtimes,
        });
        return r.texto;
      }

      case "git_herramienta": {
        const accion = args.accion;
        const arg = String(args.argumento || "").trim();
        const correrGit = (gitArgs) => {
          const r = spawnSync(cfg.runtimes.git, gitArgs, { cwd, encoding: "utf8", timeout: 20000, windowsHide: true });
          const txt = [String(r.stdout || "").trim(), String(r.stderr || "").trim()].filter(Boolean).join("\n");
          return txt.slice(0, 12000) || "(sin salida)";
        };
        if (accion === "estado") return correrGit(["status", "-sb"]);
        if (accion === "diferencias") return correrGit(arg ? ["diff", "--", arg] : ["diff", "--stat", "-p"]);
        if (accion === "historial") {
          const n = Math.max(1, Math.min(30, Number(arg) || 10));
          return correrGit(["log", `-${n}`, "--oneline", "--decorate"]);
        }
        if (accion === "ramas") return correrGit(["branch", "-a", "-v"]);
        if (accion === "trabajo_listar") return correrGit(["worktree", "list"]);
        if (accion === "trabajo_crear") {
          const nombre = (arg || `matick-${Date.now().toString(36)}`).replace(/[^a-zA-Z0-9._-]/g, "-");
          const destino = path.resolve(cwd, "..", `${path.basename(cwd)}-${nombre}`);
          return correrGit(["worktree", "add", "-b", `matick/${nombre}`, destino]);
        }
        return `Acción de git desconocida: ${accion}`;
      }

      case "consultar_web": {
        let u;
        try { u = new URL(String(args.url || "")); } catch { return "Error: URL inválida."; }
        if (!["http:", "https:"].includes(u.protocol)) return "Error: solo se permiten protocolos http y https.";
        if (esIpPrivada(u.hostname)) return "Error: bloqueado por protección anti-SSRF (IP/host privado).";
        const ac = new AbortController();
        const t = setTimeout(() => ac.abort(), 15000);
        try {
          const resp = await fetch(u.toString(), {
            headers: { "User-Agent": "MatickCode/2.0 (Matick Studio LM)" },
            signal: ac.signal,
          });
          const raw = await resp.text();
          const limpio = raw
            .replace(/<script[\s\S]*?<\/script>/gi, " ")
            .replace(/<style[\s\S]*?<\/style>/gi, " ")
            .replace(/<[^>]+>/g, " ")
            .replace(/\s+/g, " ")
            .trim();
          return `HTTP ${resp.status} (${u.toString()})\n${limpio.slice(0, 10000)}`;
        } finally {
          clearTimeout(t);
        }
      }

      case "buscar_rag_matick": {
        const res = await cliente.buscarRag(args.consulta, args.coleccion || null);
        if (!res.length) return "Sin resultados en el RAG local de Matick Studio LM.";
        return res.slice(0, 6).map((r, idx) =>
          `${idx + 1}. [${r.collection || "rag"}] ${r.title || r.source || r.path || "Documento"}\n${String(r.snippet || r.content || r.text || "").slice(0, 600)}`
        ).join("\n\n");
      }

      case "lista_tareas": {
        if (args.accion === "definir" && Array.isArray(args.tareas)) {
          tareas.length = 0;
          args.tareas.forEach((t, idx) => {
            tareas.push({
              id: String(t.id || idx + 1),
              titulo: String(t.titulo || "Sin título"),
              estado: t.estado || "pendiente",
            });
          });
        } else if (args.accion === "actualizar" && args.id) {
          const t = tareas.find((x) => x.id === String(args.id));
          if (!t) return `No existe la tarea #${args.id}.`;
          if (args.estado) t.estado = args.estado;
        }
        if (!tareas.length) return "La lista de tareas está vacía.";
        return tareas.map((t) => `[${t.estado}] #${t.id} ${t.titulo}`).join("\n");
      }

      case "memoria_proyecto": {
        if (args.accion === "listar") {
          const lista = memoria.listar();
          return lista.length ? lista.map((n) => `- ${n.nombre}: ${n.resumen}`).join("\n") : "Sin notas guardadas en .matick/memoria.";
        }
        if (args.accion === "leer") {
          const txt = memoria.leer(args.nombre);
          return txt !== null ? txt : `No existe la nota «${args.nombre}».`;
        }
        if (args.accion === "guardar") {
          const ruta = memoria.guardar(args.nombre || "nota", args.contenido || "");
          return `Memoria guardada en ${ruta}`;
        }
        if (args.accion === "buscar") {
          const hits = memoria.buscar(args.consulta || "");
          return hits.length ? hits.map((h) => `## ${h.nombre}\n${h.fragmento}`).join("\n\n") : "Sin coincidencias en la memoria.";
        }
        return "Acción de memoria desconocida.";
      }

      case "usar_habilidad": {
        const hab = habilidades.leer(args.nombre);
        if (!hab) return `No se encontró la habilidad «${args.nombre}».`;
        return `# Habilidad: ${hab.nombre} (${hab.origen})\nRuta: ${hab.ruta}\n\n${hab.contenido}`;
      }

      case "lanzar_subagente": {
        if (typeof ejecutarSubagente !== "function") {
          return "Los subagentes anidados están desactivados en este nivel.";
        }
        return await ejecutarSubagente(args.perfil || "explorador", String(args.tarea || ""));
      }

      case "preguntar_usuario": {
        if (typeof preguntarUsuario !== "function") {
          return "Modo no interactivo: no se puede esperar respuesta del usuario. Continúa con la opción más segura o reporta qué decisión hace falta.";
        }
        return await preguntarUsuario(String(args.pregunta || ""), Array.isArray(args.opciones) ? args.opciones : []);
      }

      default:
        return `Error: herramienta desconocida «${nombre}».`;
    }
  } catch (err) {
    return `Error ejecutando ${nombre}: ${err.message}`;
  }
}

module.exports = {
  ESQUEMAS_HERRAMIENTAS,
  GestorProcesos,
  generarDiffUnificado,
  arbolProyecto,
  previsualizarHerramienta,
  ejecutarHerramienta,
  resolverRuta,
};
