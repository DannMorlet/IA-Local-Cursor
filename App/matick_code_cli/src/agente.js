"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { estimarTokensMensajes } = require("./cliente_ia");
const {
  ESQUEMAS_HERRAMIENTAS,
  arbolProyecto,
  ejecutarHerramienta,
  resolverRuta,
} = require("./herramientas");

const PERFILES_SUBAGENTE = {
  programador: {
    descripcion: "Ingeniero de software completo: explora, planea, edita, compila y prueba con evidencia.",
    soloLectura: false,
    instrucciones:
      "Actúas como el agente programador principal de Matick Code. Sigue siempre el ciclo: " +
      "1) Explora archivos reales antes de opinar o modificar; 2) Planea con lista_tareas si son 2+ pasos; " +
      "3) Edita con cambios exactos y mínimos (editar_archivo / editar_lote); " +
      "4) Compila, revisa y ejecuta pruebas reales con ejecutar_codigo o ejecutar_consola; " +
      "5) Reporta con honestidad radical qué comprobaste y qué quedó pendiente.",
  },
  explorador: {
    descripcion: "Especialista en investigación rápida de código (solo lectura).",
    soloLectura: true,
    instrucciones:
      "Eres el subagente explorador (solo lectura). Ubica archivos, símbolos, dependencias y arquitectura exacta usando buscar_archivos, buscar_texto, listar_carpeta y leer_archivo. Devuelve un informe técnico conciso con rutas exactas y números de línea.",
  },
  planificador: {
    descripcion: "Arquitecto que analiza el repositorio y diseña planes paso a paso sin editar archivos.",
    soloLectura: true,
    instrucciones:
      "Eres el subagente planificador (solo lectura). Inspecciona el proyecto real y entrega un plan concreto con archivos a tocar, riesgos, orden de implementación y criterio de verificación.",
  },
  revisor: {
    descripcion: "Revisor estricto de calidad, seguridad, rendimiento y bugs en cambios de código.",
    soloLectura: true,
    instrucciones:
      "Eres el subagente revisor (solo lectura). Revisa el código y los cambios de git buscando errores reales, condiciones de carrera, problemas de seguridad, casos borde y regresiones. Sé concreto: archivo, línea, impacto y arreglo sugerido.",
  },
};

const INSTRUCCION_ESTILO = {
  predeterminado: "",
  explicativo: "\n[Estilo Explicativo] Explica brevemente el porqué de cada decisión técnica y qué alternativas descartaste.",
  breve: "\n[Estilo Breve] Responde lo más directo y corto posible: resultado, archivos cambiados y pruebas.",
  aprendizaje: "\n[Estilo Aprendizaje] Explica como tutor paso a paso y, en cambios sencillos, señala qué parte conviene practicar.",
};

function obtenerRamaGit(cwd, gitBin) {
  try {
    const r = spawnSync(gitBin || "git", ["rev-parse", "--abbrev-ref", "HEAD"], {
      cwd,
      encoding: "utf8",
      timeout: 2000,
      windowsHide: true,
    });
    if (r.status === 0) return String(r.stdout || "").trim();
  } catch { /* noop */ }
  return "";
}

function validarEsquemaBasico(obj, esquema) {
  if (!esquema || typeof esquema !== "object") return { valido: true };
  if (esquema.type === "object" && (typeof obj !== "object" || obj === null || Array.isArray(obj))) {
    return { valido: false, error: "Se esperaba un objeto JSON." };
  }
  if (esquema.type === "array" && !Array.isArray(obj)) {
    return { valido: false, error: "Se esperaba un arreglo JSON." };
  }
  if (Array.isArray(esquema.required) && typeof obj === "object" && obj !== null) {
    for (const req of esquema.required) {
      if (!(req in obj)) return { valido: false, error: `Falta la propiedad obligatoria «${req}».` };
    }
  }
  if (esquema.properties && typeof obj === "object" && obj !== null) {
    for (const [k, def] of Object.entries(esquema.properties)) {
      if (!(k in obj)) continue;
      if (def.type === "string" && typeof obj[k] !== "string") return { valido: false, error: `«${k}» debe ser string.` };
      if (def.type === "number" && typeof obj[k] !== "number") return { valido: false, error: `«${k}» debe ser number.` };
      if (def.type === "integer" && !Number.isInteger(obj[k])) return { valido: false, error: `«${k}» debe ser integer.` };
      if (def.type === "boolean" && typeof obj[k] !== "boolean") return { valido: false, error: `«${k}» debe ser boolean.` };
      if (def.type === "array" && !Array.isArray(obj[k])) return { valido: false, error: `«${k}» debe ser array.` };
    }
  }
  return { valido: true };
}

class AgenteMatick {
  constructor({
    cfg,
    cliente,
    permisos,
    ganchos,
    habilidades,
    memoria,
    mcp,
    sesiones,
    procesos,
    cwd,
    opciones = {},
  }) {
    this.cfg = cfg;
    this.cliente = cliente;
    this.permisos = permisos;
    this.ganchos = ganchos;
    this.habilidades = habilidades;
    this.memoria = memoria;
    this.mcp = mcp;
    this.sesiones = sesiones;
    this.procesos = procesos;
    this.cwd = path.resolve(cwd);
    this.opciones = opciones;

    this.sesionId = opciones.idSesion || (sesiones ? sesiones.generarId() : "mc-efimera");
    this.nombreSesion = opciones.nombre || "";
    this.perfil = opciones.agente || "programador";
    this.perfiles = { ...PERFILES_SUBAGENTE, ...(cfg.agentes_personalizados || {}) };
    if (opciones.agentesPersonalizados) {
      Object.assign(this.perfiles, opciones.agentesPersonalizados);
    }

    this.mensajes = [];
    this.tareas = [];
    this.turnos = 0;
    this.tokensEntradaTotal = 0;
    this.tokensSalidaTotal = 0;
    this.ultimoTps = 0;
    this.ultimaRespuesta = "";
    this.herramientasUsadas = [];
    this.abortActivo = null;

    this.reiniciarSesion(false);
  }

  obtenerHerramientasActivas(soloLectura = false) {
    let base = [...ESQUEMAS_HERRAMIENTAS];
    if (this.mcp) {
      base.push(...this.mcp.esquemasOpenAI().map(({ type, function: fn }) => ({ type, function: fn })));
    }
    if (this.opciones.herramientas !== null && this.opciones.herramientas !== undefined) {
      const spec = String(this.opciones.herramientas).trim();
      if (spec === "") return [];
      if (spec !== "predeterminadas" && spec !== "default") {
        const permitidas = new Set(spec.split(",").map((s) => s.trim()).filter(Boolean));
        base = base.filter((h) => permitidas.has(h.function.name));
      }
    }
    if (soloLectura) {
      const lect = new Set([
        "leer_archivo", "listar_carpeta", "buscar_archivos", "buscar_texto",
        "git_herramienta", "buscar_rag_matick", "usar_habilidad", "memoria_proyecto",
      ]);
      base = base.filter((h) => lect.has(h.function.name));
    }
    if (this.permisos.restringido) {
      base = base.filter((h) => !["ejecutar_consola", "ejecutar_codigo", "consultar_web", "detener_proceso"].includes(h.function.name));
    }
    return base;
  }

  construirPromptSistema() {
    if (this.opciones.sistema) {
      return this.opciones.sistema + (this.opciones.anexarSistema ? `\n\n${this.opciones.anexarSistema}` : "");
    }
    const perfilDef = this.perfiles[this.perfil] || PERFILES_SUBAGENTE.programador;
    const rama = obtenerRamaGit(this.cwd, this.cfg.runtimes.git);
    const ctxCompacto = (Number(this.cfg.contexto_max_estimado) || 32768) <= 16384;
    const arbol = this.opciones.basico ? "(modo básico: sin escaneo inicial)" : arbolProyecto(this.cwd, 2, ctxCompacto ? 35 : 70);
    const instruccionesProyecto = (this.opciones.modoSeguro || this.opciones.basico)
      ? ""
      : this.memoria.cargarInstruccionesProyecto().slice(0, ctxCompacto ? 3200 : 12000);
    const listaHab = (this.opciones.modoSeguro || this.opciones.basico || this.opciones.sinComandosBarra)
      ? []
      : this.habilidades.listar().slice(0, ctxCompacto ? 10 : 25);

    const bloqueHab = listaHab.length
      ? "\n\nHabilidades disponibles (usa usar_habilidad cuando alguna aplique):\n" +
        listaHab.map((h) => `- ${h.nombre}: ${h.descripcion.slice(0, 120)}`).join("\n")
      : "";

    const avisoPlan = this.permisos.modo === "plan"
      ? "\n\n[MODO PLAN ACTIVO] Estás en solo lectura. No intentes modificar archivos ni ejecutar cambios; explora el código y entrega un plan claro, ordenado y verificable."
      : "";

    const avisoEsquema = this.opciones.esquemaJson
      ? `\n\n[SALIDA ESTRUCTURADA] Tu respuesta final debe ser ÚNICAMENTE JSON válido que cumpla este esquema:\n${this.opciones.esquemaJson}`
      : "";

    return (
      "Eres Matick Code v2.0, la herramienta avanzada de ingeniería de software en consola de Matick Studio LM.\n" +
      "Idioma y estilo: responde SIEMPRE en español de México natural, técnico, claro y conciso. Trata al usuario con cercanía y sin rodeos.\n" +
      `Entorno actual: ${os.platform()} ${os.release()} | Shell: ${this.cfg.shell} | Carpeta: ${this.cwd}` +
      (rama ? ` | Rama Git: ${rama}` : "") +
      `\nRaíz de Matick Studio LM: ${this.cfg.raiz_matick}\n` +
      `Perfil activo (${this.perfil}): ${perfilDef.instrucciones}\n\n` +
      "Reglas clave de ingeniería autónoma:\n" +
      "1. Lee e inspecciona los archivos reales antes de editar o afirmar cómo funciona algo.\n" +
      "2. Prefiere editar_archivo / editar_lote sobre sobrescribir archivos enteros; revisa siempre la verificación de sintaxis que devuelve la herramienta.\n" +
      "3. Ejecuta TÚ MISMO el código, compilación y pruebas reales con ejecutar_codigo (Python 3.15, Node 26, TypeScript, C# .NET 8, Java 21, SQL, PowerShell 7.7, CMD) o ejecutar_consola. Si falla, analiza el error real, arregla la causa raíz y vuelve a ejecutar hasta que pase. NUNCA le pidas al usuario que corra tus scripts.\n" +
      "4. Distingue siempre entre validación de sintaxis, prueba aislada y prueba real.\n" +
      "5. Si no logras verificar algo, dilo de frente sin inventar resultados." +
      (INSTRUCCION_ESTILO[this.cfg.estilo_salida] || "") +
      avisoPlan +
      avisoEsquema +
      bloqueHab +
      (instruccionesProyecto ? `\n\n${instruccionesProyecto}` : "") +
      `\n\nEstructura inicial de la carpeta:\n${arbol}` +
      (this.opciones.anexarSistema ? `\n\n${this.opciones.anexarSistema}` : "")
    );
  }

  reiniciarSesion(nuevaId = true) {
    if (nuevaId && this.sesiones) this.sesionId = this.sesiones.generarId();
    this.mensajes = [{ role: "system", content: this.construirPromptSistema() }];
    this.tareas = [];
    this.turnos = 0;
    this.tokensEntradaTotal = 0;
    this.tokensSalidaTotal = 0;
    this.ultimaRespuesta = "";
  }

  refrescarPromptSistema() {
    const prompt = this.construirPromptSistema();
    if (this.mensajes.length && this.mensajes[0].role === "system") {
      this.mensajes[0].content = prompt;
    } else {
      this.mensajes.unshift({ role: "system", content: prompt });
    }
  }

  cargarDesdeSesion(sesion, bifurcar = false) {
    this.sesionId = bifurcar && this.sesiones ? this.sesiones.generarId() : sesion.id;
    this.nombreSesion = bifurcar ? `${sesion.nombre || sesion.id} (rama)` : (sesion.nombre || "");
    this.mensajes = Array.isArray(sesion.mensajes) && sesion.mensajes.length
      ? sesion.mensajes
      : [{ role: "system", content: this.construirPromptSistema() }];
    this.tokensEntradaTotal = sesion.tokens_entrada || 0;
    this.tokensSalidaTotal = sesion.tokens_salida || 0;
    this.turnos = sesion.turnos || 0;
    if (sesion.modelo && !this.opciones.modeloExplicito) this.cfg.modelo = sesion.modelo;
    this.refrescarPromptSistema();
  }

  guardarSesion() {
    if (!this.sesiones || this.opciones.sinPersistencia) return;
    this.sesiones.guardar({
      id: this.sesionId,
      nombre: this.nombreSesion,
      cwd: this.cwd,
      modelo: this.cfg.modelo,
      modo: this.permisos.modo,
      esfuerzo: this.cfg.esfuerzo,
      mensajes: this.mensajes,
      tokensEntrada: this.tokensEntradaTotal,
      tokensSalida: this.tokensSalidaTotal,
      turnos: this.turnos,
    });
  }

  estadoContexto() {
    const tokensEstimados = estimarTokensMensajes(this.mensajes);
    const maxCtx = Math.max(4096, Number(this.cfg.contexto_max_estimado) || 32768);
    const umbral = Math.min(maxCtx - 1024, Number(this.cfg.compactar_en_tokens) || Math.round(maxCtx * 0.82));
    const porcentaje = Math.min(100, Math.round((tokensEstimados / maxCtx) * 100));
    return {
      mensajes: this.mensajes.length,
      tokensEstimados,
      maxContexto: maxCtx,
      umbralCompactacion: umbral,
      faltaParaCompactar: Math.max(0, umbral - tokensEstimados),
      porcentaje,
      tokensEntradaTotal: this.tokensEntradaTotal,
      tokensSalidaTotal: this.tokensSalidaTotal,
      ultimoTps: this.ultimoTps,
    };
  }

  expandirMencionesArchivo(textoUsuario) {
    const adjuntos = [];
    const rx = /(?:^|\s)@([^\s"']+)/g;
    let m;
    while ((m = rx.exec(textoUsuario)) !== null) {
      const candidato = m[1].replace(/[.,;:!?]+$/, "");
      const abs = resolverRuta(this.cwd, candidato);
      if (fs.existsSync(abs) && fs.statSync(abs).isFile()) {
        try {
          const st = fs.statSync(abs);
          if (st.size <= 250_000) {
            const contenido = fs.readFileSync(abs, "utf8").slice(0, 18000);
            adjuntos.push({ ruta: candidato, contenido });
          }
        } catch { /* noop */ }
      }
    }
    if (!adjuntos.length) return { texto: textoUsuario, adjuntos: [] };
    const bloque = adjuntos
      .map((a) => `\n\n--- Archivo mencionado @${a.ruta} ---\n${a.contenido}`)
      .join("");
    return { texto: textoUsuario + bloque, adjuntos: adjuntos.map((a) => a.ruta) };
  }

  async compactar(enfoque = "", callbacks = {}) {
    if (this.mensajes.length <= 3) {
      return { compactado: false, mensaje: "La conversación es muy corta; todavía no hace falta compactarla." };
    }
    const antes = estimarTokensMensajes(this.mensajes);
    const transcripcion = this.mensajes
      .slice(1)
      .map((m) => `[${m.role}]: ${String(m.content || "").slice(0, 2000)}`)
      .join("\n\n")
      .slice(-24000);

    const promptResumen = [
      {
        role: "system",
        content:
          "Eres el compactador de contexto de Matick Code. Resume la sesión en español de México preservando: " +
          "1) Objetivo actual, 2) Archivos leídos/modificados con rutas exactas, 3) Decisiones técnicas y comandos probados, " +
          "4) Errores resueltos o pendientes, 5) Siguientes pasos exactos. Sé denso y sin relleno.",
      },
      {
        role: "user",
        content: (enfoque ? `Enfoque prioritario: ${enfoque}\n\n` : "") + `Historial a compactar:\n\n${transcripcion}`,
      },
    ];

    if (callbacks.alEstado) callbacks.alEstado("Compactando contexto con el modelo…");
    let resumen = "";
    try {
      const r = await this.cliente.chatFlujo({
        modelo: this.cfg.modelo,
        modelosRespaldo: this.cfg.modelos_respaldo,
        mensajes: promptResumen,
        temperatura: 0.1,
        maxTokens: 1500,
        esfuerzo: "bajo",
      });
      resumen = r.texto.trim();
    } catch {
      // Compactación local determinista de respaldo si el modelo no responde
      const recientes = this.mensajes.slice(-6).map((m) => `- ${m.role}: ${String(m.content || "").slice(0, 250)}`);
      resumen = `Resumen automático local (sin modelo):\n${recientes.join("\n")}`;
    }

    const ultimos = this.mensajes.slice(-2).filter((m) => m.role !== "system");
    this.mensajes = [
      { role: "system", content: this.construirPromptSistema() },
      { role: "assistant", content: `[Resumen de contexto compactado]\n${resumen}` },
      ...ultimos,
    ];
    const despues = estimarTokensMensajes(this.mensajes);
    this.guardarSesion();
    return {
      compactado: true,
      tokensAntes: antes,
      tokensDespues: despues,
      ahorro: Math.max(0, antes - despues),
      resumen,
    };
  }

  cancelar() {
    if (this.abortActivo) {
      this.abortActivo.abort();
      this.abortActivo = null;
    }
  }

  async ejecutarSubagente(perfilNombre, tarea, callbacks = {}) {
    const def = this.perfiles[perfilNombre] || PERFILES_SUBAGENTE.explorador;
    const soloLectura = def.soloLectura !== false && perfilNombre !== "programador";
    if (callbacks.alEvento) {
      callbacks.alEvento({ tipo: "subagente_inicio", perfil: perfilNombre, tarea: tarea.slice(0, 160) });
    }
    const sub = new AgenteMatick({
      cfg: { ...this.cfg, max_pasos: Math.min(12, this.cfg.max_pasos) },
      cliente: this.cliente,
      permisos: this.permisos,
      ganchos: this.ganchos,
      habilidades: this.habilidades,
      memoria: this.memoria,
      mcp: null,
      sesiones: null,
      procesos: this.procesos,
      cwd: this.cwd,
      opciones: {
        ...this.opciones,
        agente: perfilNombre,
        sinPersistencia: true,
        esSubagente: true,
      },
    });
    const res = await sub.ejecutarTurno(tarea, {
      soloLectura,
      confirmarHerramienta: callbacks.confirmarHerramienta,
      alEvento: (ev) => {
        if (callbacks.alEvento && ev.tipo === "herramienta_fin") {
          callbacks.alEvento({ ...ev, subagente: perfilNombre });
        }
      },
    });
    if (callbacks.alEvento) {
      callbacks.alEvento({ tipo: "subagente_fin", perfil: perfilNombre, longitud: res.texto.length });
    }
    return `[Subagente ${perfilNombre}]\n${res.texto || "(sin respuesta)"}`;
  }

  async ejecutarTurno(entradaUsuario, callbacks = {}) {
    const inicioTurno = Date.now();
    this.turnos++;
    const { texto: textoExpandido, adjuntos } = this.expandirMencionesArchivo(entradaUsuario);
    if (adjuntos.length && callbacks.alEvento) {
      callbacks.alEvento({ tipo: "adjuntos", archivos: adjuntos });
    }

    // Gancho al_enviar
    const gEnv = this.ganchos.ejecutar("al_enviar", { texto: entradaUsuario, sesion_id: this.sesionId }, this.cwd);
    if (gEnv.bloqueado) {
      return { texto: `Acción bloqueada por gancho al_enviar: ${gEnv.motivo}`, uso: {}, herramientas: [], cancelado: false };
    }

    // Auto-compactación preventiva si el contexto excede umbral
    const ctxEstado = this.estadoContexto();
    if (!this.opciones.esSubagente && ctxEstado.tokensEstimados >= ctxEstado.umbralCompactacion) {
      await this.compactar("", callbacks);
    }

    this.refrescarPromptSistema();
    this.mensajes.push({ role: "user", content: textoExpandido });

    const tools = this.obtenerHerramientasActivas(Boolean(callbacks.soloLectura));
    let textoFinal = "";
    let usoTurno = { tokensEntrada: 0, tokensSalida: 0, tokensPorSegundo: 0, duracionMs: 0 };
    const herramientasTurno = [];
    let reintentosVerificacion = 0;
    let errorSintaxisPendiente = "";

    const recortarSalidasViejas = () => {
      const est = this.estadoContexto();
      if (est.porcentaje < 68) return;
      // Comprime resultados tool antiguos (dejando intactos los últimos 6 mensajes) para sostener bucles largos
      const limite = Math.max(2, this.mensajes.length - 6);
      for (let i = 1; i < limite; i++) {
        const m = this.mensajes[i];
        if (m && m.role === "tool" && typeof m.content === "string" && m.content.length > 700) {
          m.content = `${m.content.slice(0, 420)}\n… [salida anterior resumida para conservar ventana de contexto] …\n${m.content.slice(-220)}`;
        }
      }
    };

    for (let paso = 0; paso < this.cfg.max_pasos; paso++) {
      recortarSalidasViejas();
      this.abortActivo = new AbortController();
      let respuesta;
      try {
        if (callbacks.alInicioPaso) callbacks.alInicioPaso(paso + 1);
        respuesta = await this.cliente.chatFlujo({
          modelo: this.cfg.modelo,
          modelosRespaldo: this.cfg.modelos_respaldo,
          mensajes: this.mensajes,
          herramientas: tools.length ? tools : null,
          temperatura: this.cfg.temperatura,
          maxTokens: this.cfg.max_tokens,
          esfuerzo: this.cfg.esfuerzo,
          signal: this.abortActivo.signal,
          alToken: (tok, esPensamiento) => {
            if (callbacks.alToken) callbacks.alToken(tok, esPensamiento);
          },
        });
      } catch (err) {
        if (err.name === "AbortError") {
          this.guardarSesion();
          return {
            texto: textoFinal,
            uso: usoTurno,
            herramientas: herramientasTurno,
            cancelado: true,
          };
        }
        throw err;
      } finally {
        this.abortActivo = null;
      }

      usoTurno.tokensEntrada += respuesta.uso.tokensEntrada;
      usoTurno.tokensSalida += respuesta.uso.tokensSalida;
      usoTurno.tokensPorSegundo = respuesta.uso.tokensPorSegundo;
      this.tokensEntradaTotal += respuesta.uso.tokensEntrada;
      this.tokensSalidaTotal += respuesta.uso.tokensSalida;
      this.ultimoTps = respuesta.uso.tokensPorSegundo;

      const msgAsistente = { role: "assistant", content: respuesta.texto || "" };
      if (respuesta.toolCalls.length) msgAsistente.tool_calls = respuesta.toolCalls;
      this.mensajes.push(msgAsistente);

      if (callbacks.alFinStream) callbacks.alFinStream(respuesta);

      if (!respuesta.toolCalls.length) {
        textoFinal = respuesta.texto || "";
        // Guardián de autonomía real: evita cierres con error de sintaxis pendiente o promesas sin herramientas
        if (!this.opciones.esSubagente && this.permisos.modo !== "plan" && reintentosVerificacion < 2 && paso + 1 < this.cfg.max_pasos) {
          const usoEdicion = herramientasTurno.some((h) => ["editar_archivo", "editar_lote", "escribir_archivo"].includes(h.nombre) && h.permitida);
          const usoEjecucion = herramientasTurno.some((h) => ["ejecutar_codigo", "ejecutar_consola"].includes(h.nombre) && h.permitida);
          const diceEditoSinEditar = !usoEdicion && /\b(ya (?:edit[eé]|arregl[eé]|correg[ií]|modifiqu[eé]|cre[eé])|apliqu[eé] los cambios)\b/i.test(textoFinal);
          const delegaEjecucion = !usoEjecucion && /\b(ejecuta este script|t[uú] debes ejecutar|c[oó]rrelo en tu|no puedo ejecutar c[oó]digo)\b/i.test(textoFinal);
          if (errorSintaxisPendiente) {
            reintentosVerificacion++;
            this.mensajes.push({
              role: "user",
              content: `Todavía hay un error de sintaxis pendiente (${errorSintaxisPendiente.slice(0, 300)}). Edita el archivo, corrígelo y verifícalo con ejecutar_codigo o ejecutar_consola antes de responder.`,
            });
            continue;
          }
          if (diceEditoSinEditar || delegaEjecucion) {
            reintentosVerificacion++;
            this.mensajes.push({
              role: "user",
              content: diceEditoSinEditar
                ? "Afirmaste haber editado archivos pero no llamaste a editar_archivo ni escribir_archivo. Aplica el cambio real ahora y verifícalo."
                : "No delegues la ejecución al usuario: tienes ejecutar_codigo y ejecutar_consola activos. Ejecuta y verifica tú mismo el código ahora.",
            });
            continue;
          }
        }
        // Validación opcional contra --esquema-json
        if (this.opciones.esquemaJson && !this.opciones.esSubagente) {
          let esquemaObj = null;
          try { esquemaObj = JSON.parse(this.opciones.esquemaJson); } catch { esquemaObj = null; }
          const limpio = textoFinal.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, "");
          let valido = false;
          let errVal = "";
          try {
            const parsed = JSON.parse(limpio);
            const v = validarEsquemaBasico(parsed, esquemaObj);
            valido = v.valido;
            errVal = v.error || "";
          } catch (e) {
            errVal = `JSON inválido: ${e.message}`;
          }
          if (!valido && paso + 1 < this.cfg.max_pasos) {
            this.mensajes.push({
              role: "user",
              content: `Tu respuesta no cumplió el esquema JSON (${errVal}). Devuelve ÚNICAMENTE el objeto JSON válido conforme al esquema.`,
            });
            continue;
          }
        }
        break;
      }

      // Ejecutar cada llamada a herramienta
      for (const tc of respuesta.toolCalls) {
        const nombre = tc.function?.name || "desconocida";
        let args = {};
        try {
          const raw = tc.function?.arguments;
          args = typeof raw === "string" ? (raw.trim() ? JSON.parse(raw) : {}) : (raw || {});
        } catch (err) {
          const msgErr = `Error: argumentos JSON inválidos para ${nombre}: ${err.message}`;
          this.mensajes.push({ role: "tool", tool_call_id: tc.id, content: msgErr });
          continue;
        }

        const inicioTool = Date.now();
        if (callbacks.alEvento) callbacks.alEvento({ tipo: "herramienta_inicio", nombre, args });

        // 1. Gancho antes_herramienta
        const gAntes = this.ganchos.ejecutar("antes_herramienta", { herramienta: nombre, argumentos: args, cwd: this.cwd }, this.cwd);
        if (callbacks.alEvento && gAntes.eventos.length) {
          callbacks.alEvento({ tipo: "gancho", eventos: gAntes.eventos });
        }

        let resultado = "";
        let permitida = true;

        if (gAntes.bloqueado) {
          permitida = false;
          resultado = `Bloqueado por gancho antes_herramienta: ${gAntes.motivo}`;
        } else {
          // 2. Evaluación de permisos
          const evalP = this.permisos.evaluar(nombre, args, this.cwd);
          if (evalP.decision === "bloquear") {
            permitida = false;
            resultado = `DENEGADO: ${evalP.motivo}`;
          } else if (evalP.decision === "pedir") {
            if (typeof callbacks.confirmarHerramienta === "function") {
              const dec = await callbacks.confirmarHerramienta(nombre, args, evalP.motivo);
              if (!dec.permitir) {
                permitida = false;
                resultado = dec.comentario
                  ? `Cancelado por la persona con indicación: ${dec.comentario}`
                  : "Acción rechazada por la persona.";
              }
            } else {
              permitida = false;
              resultado = `DENEGADO en modo no interactivo (${evalP.motivo}). Usa --modo automatico o --permitir.`;
            }
          }
        }

        if (permitida) {
          resultado = await ejecutarHerramienta(nombre, args, {
            cwd: this.cwd,
            cfg: this.cfg,
            sesiones: this.sesiones,
            sesionId: this.sesionId,
            turno: this.turnos,
            tareas: this.tareas,
            memoria: this.memoria,
            habilidades: this.habilidades,
            cliente: this.cliente,
            mcp: this.mcp,
            procesos: this.procesos,
            ejecutarSubagente: this.opciones.esSubagente
              ? null
              : (perf, tar) => this.ejecutarSubagente(perf, tar, callbacks),
            preguntarUsuario: callbacks.preguntarUsuario || null,
          });
        }

        const durMs = Date.now() - inicioTool;
        herramientasTurno.push({ nombre, permitida, duracionMs: durMs });
        this.herramientasUsadas.push(nombre);
        const resTxt = String(resultado || "");
        if (/\[ERROR DE SINTAXIS/i.test(resTxt)) {
          errorSintaxisPendiente = resTxt.slice(0, 400);
        } else if (["editar_archivo", "editar_lote", "escribir_archivo"].includes(nombre) && /\[Verificación automática.*OK\]/i.test(resTxt)) {
          errorSintaxisPendiente = "";
        } else if (["ejecutar_codigo", "ejecutar_consola"].includes(nombre) && /Código de salida:\s*0\b/i.test(resTxt)) {
          errorSintaxisPendiente = "";
        }

        // 3. Gancho despues_herramienta
        this.ganchos.ejecutar("despues_herramienta", {
          herramienta: nombre,
          argumentos: args,
          permitida,
          duracion_ms: durMs,
          resumen: String(resultado || "").slice(0, 400),
        }, this.cwd);

        if (callbacks.alEvento) {
          callbacks.alEvento({
            tipo: "herramienta_fin",
            nombre,
            permitida,
            duracionMs: durMs,
            resultado: String(resultado || ""),
          });
        }

        this.mensajes.push({
          role: "tool",
          tool_call_id: tc.id,
          content: String(resultado || "").slice(0, 24000),
        });
      }
    }

    usoTurno.duracionMs = Date.now() - inicioTurno;
    this.ultimaRespuesta = textoFinal;
    this.guardarSesion();

    this.ganchos.ejecutar("al_terminar", {
      sesion_id: this.sesionId,
      duracion_ms: usoTurno.duracionMs,
      herramientas: herramientasTurno.length,
    }, this.cwd);

    return {
      texto: textoFinal,
      uso: usoTurno,
      herramientas: herramientasTurno,
      cancelado: false,
    };
  }

  async ejecutarObjetivo(meta, maxCiclos = 5, callbacks = {}) {
    const ciclos = Math.max(1, Math.min(20, Number(maxCiclos) || 5));
    let ultimo = null;
    for (let c = 1; c <= ciclos; c++) {
      if (callbacks.alEvento) {
        callbacks.alEvento({ tipo: "objetivo_ciclo", ciclo: c, total: ciclos, meta: String(meta || "").slice(0, 140) });
      }
      const promptCiclo = c === 1
        ? `OBJETIVO AUTÓNOMO (ciclo 1/${ciclos}): ${meta}\n` +
          "Trabaja por tu cuenta con rigor: 1) Explora los archivos reales, 2) Define tu lista_tareas, " +
          "3) Aplica los cambios y corrige errores en bucle, 4) Ejecuta compilación/pruebas reales para verificar.\n" +
          "Cuando TODO esté verificado y completo, termina tu respuesta con la marca exacta: [OBJETIVO_CUMPLIDO]. " +
          "Si aún falta trabajo o alguna prueba falla, explica exactamente qué hiciste y qué sigue en el próximo ciclo."
        : `OBJETIVO AUTÓNOMO — CONTINUACIÓN (ciclo ${c}/${ciclos}): retoma lo pendiente para completar: ${meta}\n` +
          "No repitas pasos ya hechos; corrige cualquier error pendiente, verifica con ejecución/pruebas reales y cierra con [OBJETIVO_CUMPLIDO] solo cuando todo pase.";
      ultimo = await this.ejecutarTurno(promptCiclo, callbacks);
      if (ultimo.cancelado) break;
      if (/\[OBJETIVO_CUMPLIDO\]/i.test(String(ultimo.texto || ""))) {
        ultimo.objetivoCumplido = true;
        break;
      }
    }
    return ultimo || { texto: "", uso: {}, herramientas: [], cancelado: false, objetivoCumplido: false };
  }
}

module.exports = { AgenteMatick, PERFILES_SUBAGENTE };
