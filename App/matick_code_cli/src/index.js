"use strict";

const { spawn, spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { parsearArgumentos, textoAyuda } = require("./argumentos");
const { AgenteMatick } = require("./agente");
const { ClienteMatickIA } = require("./cliente_ia");
const { Pintor } = require("./colores");
const { NOMBRE_APP, VERSION } = require("./constantes");
const { cargarConfiguracion, leerJsonSeguro } = require("./configuracion");
const { GestorFondo } = require("./fondo");
const { GestorGanchos } = require("./ganchos");
const { GestorHabilidades, GestorMemoria } = require("./habilidades");
const { GestorProcesos } = require("./herramientas");
const { GestorMcp } = require("./mcp");
const { GestorPermisos } = require("./permisos");
const { AlmacenSesiones } = require("./sesiones");
const { ejecutarDiagnostico, ejecutarSubcomando } = require("./subcomandos");
const { InterfazTui } = require("./tui");

function crearDepurador(argsCli) {
  const filtro = String(argsCli.filtroDepurar || "").trim();
  const archivo = argsCli.archivoDepurar ? path.resolve(argsCli.archivoDepurar) : "";
  return (categoria, mensaje) => {
    if (!argsCli.depurar) return;
    if (filtro) {
      const partes = filtro.split(",").map((s) => s.trim()).filter(Boolean);
      const negados = partes.filter((x) => x.startsWith("!")).map((x) => x.slice(1));
      const positivos = partes.filter((x) => !x.startsWith("!"));
      if (negados.includes(categoria)) return;
      if (positivos.length && !positivos.includes(categoria)) return;
    }
    const linea = `[depurar:${categoria}] ${new Date().toISOString()} ${mensaje}\n`;
    if (archivo) {
      try { fs.appendFileSync(archivo, linea, "utf8"); } catch { /* noop */ }
    } else {
      process.stderr.write(linea);
    }
  };
}

function obtenerPuertoLibre() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function iniciarBackendEfimero(cfg, depurar) {
  const py = cfg.runtimes?.python;
  const cloudRoot = path.join(cfg.raiz_matick, "App", "cloud");
  if (!py || !fs.existsSync(py) || !fs.existsSync(path.join(cloudRoot, "matick_cloud"))) {
    return null;
  }
  const puerto = await obtenerPuertoLibre();
  const tokenEfimero = crypto.randomBytes(24).toString("hex");
  const dataRoot = path.join(cfg.raiz_matick, "datos");
  const modelsRoot = path.join(cfg.raiz_matick, "modelos");
  const env = {
    ...process.env,
    PYTHONPATH: cloudRoot,
    PYTHONUTF8: "1",
    MATICK_HOST: "127.0.0.1",
    MATICK_PORT: String(puerto),
    MATICK_DATA_DIR: dataRoot,
    MATICK_DB_PATH: path.join(dataRoot, "matick-events.db"),
    MATICK_HOME: cfg.raiz_matick,
    MATICK_LOCAL_MODELS_DIR: modelsRoot,
    MATICK_INFERENCE_BACKEND: "local",
    MATICK_FAST_MODE: "1",
    MATICK_GPU_LAYERS: "all",
    MATICK_TOKENS_JSON: JSON.stringify({ "api-local": tokenEfimero }),
  };
  depurar("api", `Iniciando motor local headless efímero en 127.0.0.1:${puerto}…`);
  const hijo = spawn(py, ["-m", "matick_cloud"], {
    cwd: cloudRoot,
    env,
    stdio: ["ignore", "ignore", "ignore"],
    windowsHide: true,
  });
  const baseUrl = `http://127.0.0.1:${puerto}`;
  const limite = Date.now() + 25000;
  while (Date.now() < limite) {
    if (hijo.exitCode !== null) return null;
    try {
      const r = await fetch(`${baseUrl}/health`, { signal: AbortSignal.timeout(1200) });
      if (r.ok) {
        return {
          hijo,
          apiBase: `${baseUrl}/v1`,
          apiKey: tokenEfimero,
          cerrar() {
            if (!hijo || hijo.killed || hijo.exitCode !== null) return;
            try {
              if (process.platform === "win32" && hijo.pid) {
                spawnSync("taskkill", ["/T", "/F", "/PID", String(hijo.pid)], { windowsHide: true });
              } else {
                hijo.kill("SIGTERM");
              }
            } catch { /* noop */ }
          },
        };
      }
    } catch { /* esperando arranque */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  try {
    if (process.platform === "win32" && hijo.pid) {
      spawnSync("taskkill", ["/T", "/F", "/PID", String(hijo.pid)], { windowsHide: true });
    } else {
      hijo.kill("SIGTERM");
    }
  } catch { /* noop */ }
  return null;
}

function leerStdinSiPipe() {
  if (process.stdin.isTTY) return "";
  try {
    return fs.readFileSync(0, "utf8").trim();
  } catch {
    return "";
  }
}

async function main() {
  const profundidad = Number(process.env.MATICK_CODE_DEPTH || "0") || 0;
  if (profundidad > 2) {
    process.stderr.write("Error: límite de anidación de Matick Code alcanzado (MATICK_CODE_DEPTH > 2).\n");
    process.exit(1);
  }
  process.env.MATICK_CODE_DEPTH = String(profundidad + 1);

  const argsCli = parsearArgumentos(process.argv.slice(2));
  if (argsCli.error) {
    process.stderr.write(`Error: ${argsCli.error}\n`);
    process.exit(2);
  }
  if (argsCli.mostrarVersion) {
    console.log(`${VERSION} (${NOMBRE_APP} · Matick Studio LM)`);
    process.exit(0);
  }
  if (argsCli.mostrarAyuda) {
    console.log(textoAyuda());
    process.exit(0);
  }

  let cwd = process.cwd();
  const depurar = crearDepurador(argsCli);

  // Cargar configuración jerárquica
  const cfg = cargarConfiguracion(cwd, {
    modoSeguro: argsCli.modoSeguro || argsCli.basico,
    fuentes: argsCli.fuentesConfig || undefined,
    configExtra: argsCli.configExtra || "",
  });

  // Aplicar overrides de CLI
  if (argsCli.url) cfg.api_base = argsCli.url.replace(/\/+$/, "");
  if (argsCli.clave) cfg.api_key = argsCli.clave;
  if (argsCli.modelo) cfg.modelo = argsCli.modelo;
  if (argsCli.modelosRespaldo.length) cfg.modelos_respaldo = argsCli.modelosRespaldo;
  if (argsCli.esfuerzo) cfg.esfuerzo = argsCli.esfuerzo;
  if (argsCli.modo) cfg.modo = argsCli.modo;
  if (argsCli.maxPasos > 0) cfg.max_pasos = argsCli.maxPasos;
  if (argsCli.maxTokens > 0) cfg.max_tokens = argsCli.maxTokens;
  if (typeof argsCli.temperatura === "number" && Number.isFinite(argsCli.temperatura)) cfg.temperatura = argsCli.temperatura;
  if (argsCli.compactarEn > 0) cfg.compactar_en_tokens = argsCli.compactarEn;
  if (argsCli.tema) cfg.tema = argsCli.tema;

  // Modo --trabajo-git / -w: crear worktree aislado antes de iniciar
  if (argsCli.trabajoGit !== null) {
    const suf = (argsCli.trabajoGit || `sesion-${Date.now().toString(36)}`).replace(/[^a-zA-Z0-9._-]/g, "-");
    const destino = path.resolve(cwd, "..", `${path.basename(cwd)}-${suf}`);
    const r = spawnSync(cfg.runtimes.git, ["worktree", "add", "-b", `matick/${suf}`, destino], {
      cwd,
      encoding: "utf8",
      windowsHide: true,
    });
    if (r.status !== 0) {
      process.stderr.write(`No se pudo crear el worktree de Git: ${r.stderr || r.stdout}\n`);
      process.exit(1);
    }
    cwd = destino;
    process.chdir(cwd);
  }

  // Modo --fondo: relanzar en segundo plano sin --fondo y salir con el ID
  if (argsCli.fondo) {
    const fondo = new GestorFondo(cfg.casa_usuario);
    const argvHijo = process.argv.slice(2).filter((a) => !["--fondo", "--bg", "--background"].includes(a));
    if (!argvHijo.includes("-p") && !argvHijo.includes("--imprimir")) {
      argvHijo.unshift("-p");
    }
    const meta = fondo.lanzar({
      argvHijo,
      cwd,
      nombre: argsCli.nombre || argsCli.prompt.slice(0, 40) || "tarea-fondo",
      sesionId: argsCli.idSesion || "",
    });
    console.log(`Sesión iniciada en segundo plano.`);
    console.log(`ID: ${meta.id} · PID: ${meta.pid}`);
    console.log(`Ver salida: matick-code registros ${meta.id}  |  Seguir: matick-code adjuntar ${meta.id}  |  Detener: matick-code detener ${meta.id}`);
    process.exit(0);
  }

  const pintor = new Pintor({
    tema: cfg.tema,
    sinColor: argsCli.sinColor || argsCli.formatoSalida !== "texto",
    lectorPantalla: argsCli.lectorPantalla,
  });

  const cliente = new ClienteMatickIA(cfg.api_base, cfg.api_key, { depurar });
  const sesiones = new AlmacenSesiones(cfg.casa_usuario);
  const fondo = new GestorFondo(cfg.casa_usuario);
  const habilidades = new GestorHabilidades(cfg, cwd, argsCli.habilidadDirs);
  const memoria = new GestorMemoria(cfg, cwd);
  const mcp = new GestorMcp(cfg, cwd, {
    estricto: argsCli.mcpEstricto || argsCli.modoSeguro || argsCli.basico,
    extraConfigs: argsCli.mcpConfigs,
    depurar,
  });

  // Subcomandos directos
  if (argsCli.subcomando) {
    try {
      const code = await ejecutarSubcomando(argsCli.subcomando, argsCli.subArgs, {
        cfg, cliente, pintor, sesiones, fondo, mcp, habilidades, memoria, cwd,
      });
      sesiones.cerrar();
      mcp.cerrarTodos();
      process.exit(code);
    } catch (err) {
      process.stderr.write(`Error: ${err.message}\n`);
      sesiones.cerrar();
      mcp.cerrarTodos();
      process.exit(1);
    }
  }

  // Cargar prompt de sistema desde archivo si se pidió
  let sistemaTexto = argsCli.sistema;
  if (!sistemaTexto && argsCli.archivoSistema && fs.existsSync(argsCli.archivoSistema)) {
    sistemaTexto = fs.readFileSync(argsCli.archivoSistema, "utf8");
  }

  // Cargar agentes personalizados --agentes
  let agentesExtra = null;
  if (argsCli.agentesJson) {
    const raw = argsCli.agentesJson.trim();
    if (raw.startsWith("{")) {
      try { agentesExtra = JSON.parse(raw); } catch { agentesExtra = null; }
    } else if (fs.existsSync(raw)) {
      agentesExtra = leerJsonSeguro(raw);
    }
  }

  const permisos = new GestorPermisos({
    modo: cfg.modo,
    restringido: argsCli.restringido,
    carpetas: [cwd, ...argsCli.carpetasExtra],
    permitir: [...cfg.permisos.permitir, ...argsCli.permitir],
    pedir: [...cfg.permisos.pedir],
    bloquear: [...cfg.permisos.bloquear, ...argsCli.bloquear],
    sitiosPermitidos: cfg.sitios_permitidos,
  });

  const ganchos = new GestorGanchos(
    argsCli.modoSeguro || argsCli.basico ? {} : cfg.ganchos,
    cfg.shell,
    depurar
  );
  const procesos = new GestorProcesos();

  // Resolver conexión y modelo local: si Matick Studio LM está cerrado y la URL es local por defecto,
  // inicia un motor headless efímero (sin abrir ventana) y auto-carga el mejor modelo de código si ninguno está cargado.
  let conectadoApi = false;
  let backendEfimero = null;
  const esUrlLocalDefecto = !argsCli.url && /^http:\/\/(?:127\.0\.0\.1|localhost):8787\/v1$/i.test(cfg.api_base);
  const conectarYCargarModelo = async () => {
    const modelos = await cliente.listarModelos();
    conectadoApi = true;
    const elegido = cfg.modelo
      ? (modelos.find((m) => m.id === cfg.modelo) || { id: cfg.modelo, cargado: false, contexto: 0 })
      : cliente.elegirMejorModeloCodigo(modelos);
    if (elegido && elegido.id) {
      cfg.modelo = elegido.id;
      if (elegido.contexto) cfg.contexto_max_estimado = elegido.contexto;
      if (!elegido.cargado && modelos.some((m) => m.id === elegido.id)) {
        try {
          if (argsCli.formatoSalida === "texto" && !argsCli.sinColor) {
            process.stderr.write(pintor.tenue(`⚡ Cargando modelo local en GPU: ${elegido.id}…\n`));
          }
          await cliente.cargarModelo(elegido.id);
          const rec = await cliente.listarModelos().catch(() => modelos);
          const act = rec.find((m) => m.id === elegido.id);
          if (act?.contexto) cfg.contexto_max_estimado = act.contexto;
        } catch (errLoad) {
          depurar("api", `No se pudo autocargar ${elegido.id}: ${errLoad.message}`);
        }
      }
    }
  };

  try {
    await conectarYCargarModelo();
  } catch (err) {
    depurar("api", `Sin conexión inicial con Matick Studio LM: ${err.message}`);
    if (esUrlLocalDefecto) {
      if (argsCli.formatoSalida === "texto" && !argsCli.sinColor) {
        process.stderr.write(pintor.tenue("⚡ Matick Studio LM cerrado — iniciando motor local autónomo en segundo plano…\n"));
      }
      backendEfimero = await iniciarBackendEfimero(cfg, depurar);
      if (backendEfimero) {
        cfg.api_base = backendEfimero.apiBase;
        cfg.api_key = backendEfimero.apiKey;
        cliente.apiBase = backendEfimero.apiBase;
        cliente.apiKey = backendEfimero.apiKey;
        try {
          await conectarYCargarModelo();
        } catch (err2) {
          depurar("api", `Error tras iniciar motor efímero: ${err2.message}`);
        }
      }
    }
    if (!cfg.modelo) cfg.modelo = "local-model";
  }

  // Conectar servidores MCP habilitados si se pidió explícitamente o en modo normal (rápido y no bloqueante)
  if (!argsCli.modoSeguro && !argsCli.basico && argsCli.mcpConfigs.length) {
    await mcp.conectarActivos();
  }

  const agente = new AgenteMatick({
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
    opciones: {
      idSesion: argsCli.idSesion,
      nombre: argsCli.nombre,
      agente: argsCli.agente || "programador",
      agentesPersonalizados: agentesExtra,
      herramientas: argsCli.herramientas,
      sistema: sistemaTexto,
      anexarSistema: argsCli.anexarSistema,
      esquemaJson: argsCli.esquemaJson,
      sinPersistencia: argsCli.sinPersistencia,
      modoSeguro: argsCli.modoSeguro,
      basico: argsCli.basico,
      sinComandosBarra: argsCli.sinComandosBarra,
      modeloExplicito: Boolean(argsCli.modelo),
    },
  });

  // Continuar o reanudar sesión previa
  if (argsCli.continuar) {
    const ultima = sesiones.ultimaDeCarpeta(cwd);
    if (ultima) agente.cargarDesdeSesion(ultima, argsCli.bifurcar);
  } else if (argsCli.reanudar !== null) {
    const objetivo = argsCli.reanudar ? sesiones.obtener(argsCli.reanudar) : sesiones.ultimaDeCarpeta(cwd);
    if (objetivo) agente.cargarDesdeSesion(objetivo, argsCli.bifurcar);
  }

  const limpiarRecursos = () => {
    procesos.cerrarTodos();
    mcp.cerrarTodos();
    sesiones.cerrar();
    if (backendEfimero) {
      backendEfimero.cerrar();
      backendEfimero = null;
    }
  };
  process.on("exit", limpiarRecursos);
  process.on("SIGINT", () => { limpiarRecursos(); process.exit(130); });
  process.on("SIGTERM", () => { limpiarRecursos(); process.exit(143); });

  // Detectar modo no interactivo (-p / --imprimir, --objetivo o entrada por tubería)
  const piped = leerStdinSiPipe();
  const esNoInteractivo = argsCli.imprimir || argsCli.objetivo || (!process.stdin.isTTY && Boolean(piped || argsCli.prompt));

  if (esNoInteractivo) {
    const promptCompleto = [piped, argsCli.prompt].filter(Boolean).join("\n\n").trim();
    if (!promptCompleto) {
      process.stderr.write("Falta el mensaje para ejecutar en modo no interactivo (-p).\n");
      limpiarRecursos();
      process.exit(1);
    }

    const emitirJson = (obj) => process.stdout.write(JSON.stringify(obj) + "\n");
    if (argsCli.formatoSalida === "flujo-json") {
      emitirJson({ tipo: "inicio", sesion_id: agente.sesionId, modelo: cfg.modelo, cwd, version: VERSION });
    }

    try {
      const cbNoInt = {
        alToken: (tok, esPens) => {
          if (argsCli.formatoSalida === "flujo-json") {
            emitirJson({ tipo: esPens ? "pensamiento" : "delta", texto: tok });
          } else if (argsCli.formatoSalida === "texto" && !esPens) {
            process.stdout.write(tok);
          }
        },
        alEvento: (ev) => {
          if (argsCli.formatoSalida === "flujo-json") emitirJson(ev);
        },
      };
      const res = argsCli.objetivo
        ? await agente.ejecutarObjetivo(promptCompleto, argsCli.ciclosObjetivo, cbNoInt)
        : await agente.ejecutarTurno(promptCompleto, cbNoInt);

      if (argsCli.formatoSalida === "json") {
        let estructurado = null;
        if (argsCli.esquemaJson) {
          try {
            estructurado = JSON.parse(res.texto.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, ""));
          } catch { estructurado = null; }
        }
        emitirJson({
          ok: !res.cancelado,
          sesion_id: agente.sesionId,
          modelo: cfg.modelo,
          resultado: res.texto,
          salida_estructurada: estructurado,
          uso: res.uso,
          herramientas: res.herramientas,
        });
      } else if (argsCli.formatoSalida === "flujo-json") {
        emitirJson({ tipo: "resultado", sesion_id: agente.sesionId, texto: res.texto, uso: res.uso, herramientas: res.herramientas });
      } else {
        if (!res.texto.endsWith("\n")) process.stdout.write("\n");
      }
      limpiarRecursos();
      process.exit(0);
    } catch (err) {
      if (argsCli.formatoSalida === "json" || argsCli.formatoSalida === "flujo-json") {
        emitirJson({ tipo: "error", ok: false, error: err.message });
      } else {
        process.stderr.write(`Error: ${err.message}\n`);
      }
      limpiarRecursos();
      process.exit(1);
    }
  }

  // Si se pasó un prompt posicional en modo interactivo, ejecutarlo y luego quedar en el prompt
  if (process.platform === "win32" && process.stdout.isTTY) {
    process.stdout.write(`\x1b]0;${NOMBRE_APP} v${VERSION} · ${path.basename(cwd)}\x07`);
  }

  const tui = new InterfazTui({
    agente,
    pintor,
    cfg,
    cliente,
    permisos,
    sesiones,
    memoria,
    habilidades,
    mcp,
    ganchos,
    argsCli,
    ejecutarDiagnostico,
  });

  await tui.ejecutarBucle(conectadoApi, argsCli.prompt || "");
  limpiarRecursos();
}

main().catch((err) => {
  process.stderr.write(`Error fatal en ${NOMBRE_APP}: ${err.stack || err.message}\n`);
  process.exit(1);
});
