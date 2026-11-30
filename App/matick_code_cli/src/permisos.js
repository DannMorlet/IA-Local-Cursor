"use strict";

const path = require("node:path");
const {
  MODOS_PERMISO,
  COMANDOS_PROHIBIDOS,
  esRutaProtegida,
} = require("./constantes");

const HERRAMIENTAS_LECTURA = new Set([
  "leer_archivo",
  "listar_carpeta",
  "buscar_archivos",
  "buscar_texto",
  "buscar_rag_matick",
  "lista_tareas",
  "usar_habilidad",
  "leer_proceso",
  "preguntar_usuario",
]);

const HERRAMIENTAS_EDICION = new Set([
  "escribir_archivo",
  "editar_archivo",
  "editar_lote",
]);

const HERRAMIENTAS_EJECUCION = new Set([
  "ejecutar_consola",
  "ejecutar_codigo",
  "detener_proceso",
]);

function globARegex(patron) {
  const esc = String(patron || "").replace(/[.+^${}()|[\]\\]/g, "\\$&");
  const rx = esc.replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${rx}$`, "i");
}

function coincideRegla(regla, nombreHerramienta, objetivo) {
  const r = String(regla || "").trim();
  if (!r) return false;
  const m = r.match(/^([a-zA-Z0-9_:*.-]+)\((.*)\)$/);
  if (!m) {
    return globARegex(r).test(nombreHerramienta);
  }
  const [, nomPatron, argPatron] = m;
  if (!globARegex(nomPatron).test(nombreHerramienta)) return false;
  return globARegex(argPatron).test(String(objetivo || ""));
}

class GestorPermisos {
  constructor(opciones = {}) {
    this.modo = MODOS_PERMISO.includes(opciones.modo) ? opciones.modo : "manual";
    this.restringido = Boolean(opciones.restringido);
    this.carpetasPermitidas = (opciones.carpetas || [process.cwd()]).map((c) => path.resolve(c));
    this.reglas = {
      permitir: [...(opciones.permitir || [])],
      pedir: [...(opciones.pedir || [])],
      bloquear: [...(opciones.bloquear || [])],
    };
    this.permitidasSesion = new Set();
    this.sitiosPermitidos = new Set((opciones.sitiosPermitidos || []).map((s) => String(s).toLowerCase()));
  }

  agregarCarpeta(carpeta) {
    const abs = path.resolve(carpeta);
    if (!this.carpetasPermitidas.includes(abs)) {
      this.carpetasPermitidas.push(abs);
    }
    return abs;
  }

  fijarModo(nuevoModo) {
    if (!MODOS_PERMISO.includes(nuevoModo)) {
      throw new Error(`Modo inválido: ${nuevoModo}. Usa: ${MODOS_PERMISO.join(", ")}`);
    }
    if (this.restringido && nuevoModo === "omitir") {
      throw new Error("El modo restringido no permite activar «omitir».");
    }
    this.modo = nuevoModo;
    return this.modo;
  }

  siguienteModo() {
    const lista = this.restringido
      ? MODOS_PERMISO.filter((m) => m !== "omitir")
      : MODOS_PERMISO;
    const idx = lista.indexOf(this.modo);
    this.modo = lista[(idx + 1) % lista.length];
    return this.modo;
  }

  estaDentroDeCarpetas(rutaAbs) {
    const norm = path.resolve(rutaAbs).toLowerCase();
    return this.carpetasPermitidas.some((base) => {
      const b = base.toLowerCase();
      return norm === b || norm.startsWith(b + path.sep);
    });
  }

  extraerObjetivo(nombre, args = {}) {
    if (nombre === "ejecutar_consola") return String(args.comando || "");
    if (nombre === "ejecutar_codigo") return String(args.archivo || args.comando || "");
    if (args.ruta) return String(args.ruta);
    if (args.url) return String(args.url);
    if (args.accion) return String(args.accion);
    return "";
  }

  evaluar(nombre, args = {}, cwd = process.cwd()) {
    const objetivo = this.extraerObjetivo(nombre, args);

    // 1. Barrera dura inviolable: comandos destructivos y rutas críticas del sistema
    if (nombre === "ejecutar_consola" || nombre === "ejecutar_codigo") {
      const cmd = String(args.comando || "");
      if (COMANDOS_PROHIBIDOS.test(cmd)) {
        return {
          decision: "bloquear",
          motivo: "Bloqueado por seguridad dura: comando destructivo para discos, sistema, registro o usuarios.",
        };
      }
    }
    if (HERRAMIENTAS_EDICION.has(nombre) && args.ruta) {
      const abs = path.isAbsolute(args.ruta) ? path.resolve(args.ruta) : path.resolve(cwd, args.ruta);
      if (esRutaProtegida(abs)) {
        return {
          decision: "bloquear",
          motivo: `Bloqueado por seguridad dura: no se puede escribir en ruta protegida (${abs}).`,
        };
      }
      if (this.restringido && !this.estaDentroDeCarpetas(abs)) {
        return {
          decision: "bloquear",
          motivo: `Modo restringido: escritura fuera de las carpetas permitidas (${abs}).`,
        };
      }
    }

    // 2. Modo restringido bloquea consola y código
    if (this.restringido && (HERRAMIENTAS_EJECUCION.has(nombre) || nombre === "consultar_web")) {
      return {
        decision: "bloquear",
        motivo: `Modo restringido activo: la herramienta «${nombre}» está deshabilitada.`,
      };
    }

    // 3. Reglas explícitas de bloqueo siempre ganan
    for (const r of this.reglas.bloquear) {
      if (coincideRegla(r, nombre, objetivo)) {
        return { decision: "bloquear", motivo: `Bloqueado por regla «${r}».` };
      }
    }

    // 4. Modo Plan: solo lectura
    if (this.modo === "plan") {
      const esGitSoloLectura = nombre === "git_herramienta" && ["estado", "diferencias", "historial", "ramas", "trabajo_listar"].includes(args.accion);
      const esMemLectura = nombre === "memoria_proyecto" && ["listar", "leer", "buscar"].includes(args.accion);
      const esSubLectura = nombre === "lanzar_subagente" && ["explorador", "planificador", "revisor"].includes(args.perfil || "explorador");
      if (HERRAMIENTAS_LECTURA.has(nombre) || esGitSoloLectura || esMemLectura || esSubLectura) {
        return { decision: "permitir", motivo: "Permitido en Modo Plan (solo lectura)." };
      }
      return {
        decision: "bloquear",
        motivo: "Modo Plan activo (solo lectura): presenta primero el plan a la persona o cambia de modo con Shift+Tab.",
      };
    }

    // 5. Reglas explícitas de pedir
    for (const r of this.reglas.pedir) {
      if (coincideRegla(r, nombre, objetivo)) {
        return { decision: "pedir", motivo: `Requiere confirmación por regla «${r}».` };
      }
    }

    // 6. Lecturas seguras siempre permitidas
    if (HERRAMIENTAS_LECTURA.has(nombre)) {
      if (args.ruta && this.restringido) {
        const abs = path.isAbsolute(args.ruta) ? path.resolve(args.ruta) : path.resolve(cwd, args.ruta);
        if (!this.estaDentroDeCarpetas(abs)) {
          return { decision: "bloquear", motivo: `Modo restringido: lectura fuera de las carpetas permitidas (${abs}).` };
        }
      }
      return { decision: "permitir", motivo: "Herramienta de solo lectura." };
    }

    if (nombre === "git_herramienta" && ["estado", "diferencias", "historial", "ramas", "trabajo_listar"].includes(args.accion)) {
      return { decision: "permitir", motivo: "Consulta git de solo lectura." };
    }
    if (nombre === "memoria_proyecto") {
      return { decision: "permitir", motivo: "Memoria local del proyecto." };
    }

    // 7. Reglas explícitas de permitir o aprobadas en sesión
    if (this.permitidasSesion.has(nombre)) {
      return { decision: "permitir", motivo: "Aprobada para toda esta sesión." };
    }
    for (const r of this.reglas.permitir) {
      if (coincideRegla(r, nombre, objetivo)) {
        return { decision: "permitir", motivo: `Permitido por regla «${r}».` };
      }
    }

    // 8. Decisión según modo
    if (this.modo === "omitir") {
      return { decision: "permitir", motivo: "Modo Omitir permisos." };
    }
    if (this.modo === "automatico") {
      if (HERRAMIENTAS_EDICION.has(nombre)) {
        const abs = args.ruta ? (path.isAbsolute(args.ruta) ? path.resolve(args.ruta) : path.resolve(cwd, args.ruta)) : cwd;
        return this.estaDentroDeCarpetas(abs)
          ? { decision: "permitir", motivo: "Edición dentro del proyecto en modo Automático." }
          : { decision: "pedir", motivo: "Edición fuera de la carpeta del proyecto." };
      }
      if (nombre === "ejecutar_codigo" && args.accion === "revisar") {
        return { decision: "permitir", motivo: "Revisión de sintaxis/compilación en modo Automático." };
      }
      if (nombre === "lanzar_subagente") {
        return { decision: "permitir", motivo: "Subagente en modo Automático." };
      }
      if (nombre === "consultar_web" && args.url) {
        try {
          const host = new URL(args.url).hostname.replace(/^www\./, "").toLowerCase();
          if ([...this.sitiosPermitidos].some((s) => host === s || host.endsWith("." + s))) {
            return { decision: "permitir", motivo: `Sitio permitido (${host}).` };
          }
        } catch {
          // pedir
        }
      }
      if (nombre === "ejecutar_consola") {
        const cmd = String(args.comando || "").trim();
        const riesgoso = /\b(rm|del|erase|rmdir|remove-item|git\s+push|git\s+reset\s+--hard|git\s+clean|npm\s+publish|pip\s+uninstall|taskkill)\b/i.test(cmd);
        if (!riesgoso) {
          return { decision: "permitir", motivo: "Comando local estándar en modo Automático." };
        }
        return { decision: "pedir", motivo: "Comando potencialmente destructivo o remoto." };
      }
      return { decision: "permitir", motivo: "Aprobado en modo Automático." };
    }
    if (this.modo === "aprobar") {
      if (HERRAMIENTAS_EDICION.has(nombre)) {
        const abs = args.ruta ? (path.isAbsolute(args.ruta) ? path.resolve(args.ruta) : path.resolve(cwd, args.ruta)) : cwd;
        return this.estaDentroDeCarpetas(abs)
          ? { decision: "permitir", motivo: "Edición dentro del proyecto en modo Aprobar ediciones." }
          : { decision: "pedir", motivo: "Edición fuera de la carpeta del proyecto." };
      }
      return { decision: "pedir", motivo: "Confirmación requerida en modo Aprobar ediciones." };
    }

    // manual
    return { decision: "pedir", motivo: "Confirmación requerida en modo Manual." };
  }

  aprobarEnSesion(nombre) {
    this.permitidasSesion.add(nombre);
  }

  resumenReglas() {
    return {
      modo: this.modo,
      restringido: this.restringido,
      carpetas: [...this.carpetasPermitidas],
      permitir: [...this.reglas.permitir],
      pedir: [...this.reglas.pedir],
      bloquear: [...this.reglas.bloquear],
      sesion: [...this.permitidasSesion],
    };
  }
}

module.exports = { GestorPermisos, HERRAMIENTAS_LECTURA, HERRAMIENTAS_EDICION, HERRAMIENTAS_EJECUCION };
