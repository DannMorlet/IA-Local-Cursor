"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {
  MODOS_PERMISO,
  NIVELES_ESFUERZO,
  ESTILOS_SALIDA,
  TEMAS,
  detectarRaizMatick,
  detectarCasaUsuario,
  detectarRuntimes,
} = require("./constantes");

function leerJsonSeguro(ruta) {
  try {
    if (!fs.existsSync(ruta)) return {};
    const txt = fs.readFileSync(ruta, "utf8");
    const parsed = JSON.parse(txt);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function escribirJsonAtomico(ruta, datos) {
  fs.mkdirSync(path.dirname(ruta), { recursive: true });
  const tmp = `${ruta}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(datos, null, 2) + "\n", "utf8");
  fs.renameSync(tmp, ruta);
}

function leerTokenApiLocal(raizMatick) {
  try {
    const ruta = path.join(raizMatick, "datos", "configuracion", "api-local.json");
    if (!fs.existsSync(ruta)) return "";
    const parsed = JSON.parse(fs.readFileSync(ruta, "utf8"));
    return typeof parsed?.token === "string" ? parsed.token.trim() : "";
  } catch {
    return "";
  }
}

function crearConfigPorDefecto(raizMatick, casaUsuario) {
  const runtimes = detectarRuntimes(raizMatick);
  return {
    api_base: "http://127.0.0.1:8787/v1",
    api_key: "matick-local",
    modelo: "",
    modelos_respaldo: [],
    temperatura: 0.2,
    max_tokens: 4096,
    max_pasos: 35,
    esfuerzo: "medio",
    modo: "aprobar",
    estilo_salida: "predeterminado",
    tema: "matick",
    shell: runtimes.pwsh,
    compactar_en_tokens: 28000,
    contexto_max_estimado: 32768,
    mostrar_pensamiento: true,
    sonido_fin: false,
    sitios_permitidos: [],
    permisos: {
      permitir: [],
      pedir: [],
      bloquear: [],
    },
    ganchos: {
      antes_herramienta: [],
      despues_herramienta: [],
      al_enviar: [],
      al_terminar: [],
    },
    mcp_servidores: {},
    agentes_personalizados: {},
    casa_usuario: casaUsuario,
    raiz_matick: raizMatick,
    runtimes,
  };
}

function fusionarListasUnicas(a = [], b = []) {
  const out = [];
  for (const item of [...(Array.isArray(a) ? a : []), ...(Array.isArray(b) ? b : [])]) {
    if (item && !out.includes(item)) out.push(item);
  }
  return out;
}

function fusionarConfig(base, extra) {
  if (!extra || typeof extra !== "object") return base;
  const res = { ...base };
  const escalares = [
    "api_base", "api_key", "modelo", "temperatura", "max_tokens", "max_pasos",
    "esfuerzo", "modo", "estilo_salida", "tema", "shell", "compactar_en_tokens",
    "contexto_max_estimado", "mostrar_pensamiento", "sonido_fin",
  ];
  for (const k of escalares) {
    if (extra[k] !== undefined && extra[k] !== null && extra[k] !== "") {
      res[k] = extra[k];
    }
  }
  // Compatibilidad con claves viejas del CLI Python
  if (extra.model && !extra.modelo) res.modelo = extra.model;
  if (extra.auto_approve === true && !extra.modo) res.modo = "automatico";
  if (typeof extra.max_steps === "number" && !extra.max_pasos) res.max_pasos = extra.max_steps;

  if (Array.isArray(extra.modelos_respaldo)) {
    res.modelos_respaldo = fusionarListasUnicas(res.modelos_respaldo, extra.modelos_respaldo);
  }
  if (Array.isArray(extra.sitios_permitidos)) {
    res.sitios_permitidos = fusionarListasUnicas(res.sitios_permitidos, extra.sitios_permitidos);
  }
  if (extra.permisos && typeof extra.permisos === "object") {
    res.permisos = {
      permitir: fusionarListasUnicas(res.permisos.permitir, extra.permisos.permitir),
      pedir: fusionarListasUnicas(res.permisos.pedir, extra.permisos.pedir),
      bloquear: fusionarListasUnicas(res.permisos.bloquear, extra.permisos.bloquear),
    };
  }
  if (extra.ganchos && typeof extra.ganchos === "object") {
    res.ganchos = {
      antes_herramienta: [...(res.ganchos.antes_herramienta || []), ...(extra.ganchos.antes_herramienta || [])],
      despues_herramienta: [...(res.ganchos.despues_herramienta || []), ...(extra.ganchos.despues_herramienta || [])],
      al_enviar: [...(res.ganchos.al_enviar || []), ...(extra.ganchos.al_enviar || [])],
      al_terminar: [...(res.ganchos.al_terminar || []), ...(extra.ganchos.al_terminar || [])],
    };
  }
  if (extra.mcp_servidores && typeof extra.mcp_servidores === "object") {
    res.mcp_servidores = { ...res.mcp_servidores, ...extra.mcp_servidores };
  }
  if (extra.mcpServers && typeof extra.mcpServers === "object") {
    res.mcp_servidores = { ...res.mcp_servidores, ...extra.mcpServers };
  }
  if (extra.agentes_personalizados && typeof extra.agentes_personalizados === "object") {
    res.agentes_personalizados = { ...res.agentes_personalizados, ...extra.agentes_personalizados };
  }
  return res;
}

function cargarConfiguracion(cwd, opciones = {}) {
  const raizMatick = detectarRaizMatick();
  const casaUsuario = detectarCasaUsuario();
  const modoSeguro = Boolean(opciones.modoSeguro);
  const fuentes = opciones.fuentes || ["usuario", "proyecto", "local"];

  let cfg = crearConfigPorDefecto(raizMatick, casaUsuario);

  // Sincronización con ajustes visuales/estilo de Matick Studio LM
  const ajustesMatick = leerJsonSeguro(cfg.runtimes.ajustesMatick);
  if (ajustesMatick.tema_codigo && TEMAS.includes(ajustesMatick.tema_codigo)) {
    cfg.tema = ajustesMatick.tema_codigo === "oscuro" ? "matick" : ajustesMatick.tema_codigo;
  }
  if (ajustesMatick.estilo_salida && ESTILOS_SALIDA.includes(ajustesMatick.estilo_salida)) {
    cfg.estilo_salida = ajustesMatick.estilo_salida;
  }
  if (Array.isArray(ajustesMatick.sitios_permitidos)) {
    cfg.sitios_permitidos = fusionarListasUnicas(cfg.sitios_permitidos, ajustesMatick.sitios_permitidos);
  }

  // Leer config legado ~/.matick_code/config.json si existe
  const legado = path.join(os.homedir() || "", ".matick_code", "config.json");
  if (!modoSeguro && fuentes.includes("usuario") && fs.existsSync(legado)) {
    cfg = fusionarConfig(cfg, leerJsonSeguro(legado));
  }

  // Jerarquía: usuario -> proyecto -> local
  const rutaUsuario = path.join(casaUsuario, "configuracion.json");
  const rutaProyecto = path.join(cwd, ".matick", "configuracion.json");
  const rutaLocal = path.join(cwd, ".matick", "configuracion.local.json");

  if (!modoSeguro) {
    if (fuentes.includes("usuario")) cfg = fusionarConfig(cfg, leerJsonSeguro(rutaUsuario));
    if (fuentes.includes("proyecto")) cfg = fusionarConfig(cfg, leerJsonSeguro(rutaProyecto));
    if (fuentes.includes("local")) cfg = fusionarConfig(cfg, leerJsonSeguro(rutaLocal));
  }

  // Configuración explícita --configuracion <archivo|json>
  if (opciones.configExtra) {
    const raw = String(opciones.configExtra).trim();
    let parsed = {};
    if (raw.startsWith("{")) {
      try { parsed = JSON.parse(raw); } catch { parsed = {}; }
    } else if (fs.existsSync(raw)) {
      parsed = leerJsonSeguro(raw);
    }
    cfg = fusionarConfig(cfg, parsed);
  }

  // Variables de entorno (tienen prioridad sobre disco)
  if (process.env.MATICK_API_BASE) cfg.api_base = process.env.MATICK_API_BASE.replace(/\/+$/, "");
  if (process.env.MATICK_API_KEY) cfg.api_key = process.env.MATICK_API_KEY;
  if (process.env.MATICK_MODEL) cfg.modelo = process.env.MATICK_MODEL;
  if (process.env.MATICK_MODO && MODOS_PERMISO.includes(process.env.MATICK_MODO)) {
    cfg.modo = process.env.MATICK_MODO;
  }
  if (process.env.MATICK_ESFUERZO && NIVELES_ESFUERZO.includes(process.env.MATICK_ESFUERZO)) {
    cfg.esfuerzo = process.env.MATICK_ESFUERZO;
  }
  if (process.env.MATICK_TEMA && TEMAS.includes(process.env.MATICK_TEMA)) {
    cfg.tema = process.env.MATICK_TEMA;
  }
  if (process.env.MATICK_ESTILO_SALIDA && ESTILOS_SALIDA.includes(process.env.MATICK_ESTILO_SALIDA)) {
    cfg.estilo_salida = process.env.MATICK_ESTILO_SALIDA;
  }

  // Autenticación automática con la clave local de Matick Studio LM (solo en memoria; jamás se guarda en config ni logs)
  cfg._tokenAutoLocal = false;
  if ((!cfg.api_key || cfg.api_key === "matick-local") && /^https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?\b/i.test(cfg.api_base)) {
    const tokenLocal = leerTokenApiLocal(raizMatick);
    if (tokenLocal) {
      cfg.api_key = tokenLocal;
      cfg._tokenAutoLocal = true;
    }
  }

  // Validaciones finales
  cfg.api_base = String(cfg.api_base || "http://127.0.0.1:8787/v1").replace(/\/+$/, "");
  if (!MODOS_PERMISO.includes(cfg.modo)) cfg.modo = "aprobar";
  if (!NIVELES_ESFUERZO.includes(cfg.esfuerzo)) cfg.esfuerzo = "medio";
  if (!ESTILOS_SALIDA.includes(cfg.estilo_salida)) cfg.estilo_salida = "predeterminado";
  if (!TEMAS.includes(cfg.tema)) cfg.tema = "matick";
  cfg.temperatura = Math.max(0, Math.min(2, Number(cfg.temperatura) || 0.2));
  cfg.max_tokens = Math.max(256, Math.min(65536, Number(cfg.max_tokens) || 4096));
  cfg.max_pasos = Math.max(1, Math.min(200, Number(cfg.max_pasos) || 35));

  cfg._rutas = { usuario: rutaUsuario, proyecto: rutaProyecto, local: rutaLocal };
  return cfg;
}

function guardarConfigUsuario(cfg, cambios = null) {
  const ruta = cfg._rutas.usuario;
  const actual = leerJsonSeguro(ruta);
  const aGuardar = cambios ? { ...actual, ...cambios } : {
    ...actual,
    api_base: cfg.api_base,
    modelo: cfg.modelo,
    esfuerzo: cfg.esfuerzo,
    modo: cfg.modo,
    estilo_salida: cfg.estilo_salida,
    tema: cfg.tema,
    temperatura: cfg.temperatura,
    max_tokens: cfg.max_tokens,
    max_pasos: cfg.max_pasos,
    compactar_en_tokens: cfg.compactar_en_tokens,
    mostrar_pensamiento: cfg.mostrar_pensamiento,
  };
  // Nunca guardar la clave efímera o auto-leída de Matick Studio LM en disco
  if (process.env.MATICK_API_KEY || cfg._tokenAutoLocal) {
    delete aGuardar.api_key;
  }
  escribirJsonAtomico(ruta, aGuardar);
  return ruta;
}

function agregarReglaPermisoProyecto(cwd, tipo, regla) {
  const ruta = path.join(cwd, ".matick", "configuracion.local.json");
  const actual = leerJsonSeguro(ruta);
  if (!actual.permisos || typeof actual.permisos !== "object") {
    actual.permisos = { permitir: [], pedir: [], bloquear: [] };
  }
  if (!Array.isArray(actual.permisos[tipo])) actual.permisos[tipo] = [];
  if (!actual.permisos[tipo].includes(regla)) {
    actual.permisos[tipo].push(regla);
  }
  escribirJsonAtomico(ruta, actual);
  return ruta;
}

module.exports = {
  leerJsonSeguro,
  escribirJsonAtomico,
  cargarConfiguracion,
  guardarConfigUsuario,
  agregarReglaPermisoProyecto,
};
