"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { Spinner } = require("./colores");
const { ETIQUETAS_MODO, NOMBRE_APP, SUBTITULO, VERSION } = require("./constantes");
const { agregarReglaPermisoProyecto } = require("./configuracion");
const { CATALOGO_COMANDOS, ejecutarComandoBarra } = require("./comandos_barra");
const { previsualizarHerramienta } = require("./herramientas");

const BANNER_ASCII = [
  " ███╗   ███╗ █████╗ ████████╗██╗ ██████╗██╗  ██╗     ██████╗ ██████╗ ██████╗ ███████╗",
  " ████╗ ████║██╔══██╗╚══██╔══╝██║██╔════╝██║ ██╔╝    ██╔════╝██╔═══██╗██╔══██╗██╔════╝",
  " ██╔████╔██║███████║   ██║   ██║██║     █████╔╝     ██║     ██║   ██║██║  ██║█████╗  ",
  " ██║╚██╔╝██║██╔══██║   ██║   ██║██║     ██╔═██╗     ██║     ██║   ██║██║  ██║██╔══╝  ",
  " ██║ ╚═╝ ██║██║  ██║   ██║   ██║╚██████╗██║  ██╗    ╚██████╗╚██████╔╝██████╔╝███████╗",
  " ╚═╝     ╚═╝╚═╝  ╚═╝   ╚═╝   ╚═╝ ╚═════╝╚═╝  ╚═╝     ╚═════╝ ╚═════╝ ╚═════╝ ╚══════╝",
];

function cargarHistorial(ruta) {
  try {
    if (!fs.existsSync(ruta)) return [];
    return fs.readFileSync(ruta, "utf8").split(/\r?\n/).filter(Boolean).slice(-400);
  } catch {
    return [];
  }
}

function guardarEnHistorial(ruta, linea) {
  const limpia = String(linea || "").replace(/\r?\n/g, " ").trim();
  if (!limpia) return;
  try {
    fs.mkdirSync(path.dirname(ruta), { recursive: true });
    fs.appendFileSync(ruta, limpia + "\n", "utf8");
  } catch { /* noop */ }
}

function obtenerRamaRapida(cwd, gitBin) {
  try {
    const r = spawnSync(gitBin || "git", ["rev-parse", "--abbrev-ref", "HEAD"], {
      cwd,
      encoding: "utf8",
      timeout: 1500,
      windowsHide: true,
    });
    return r.status === 0 ? String(r.stdout || "").trim() : "";
  } catch {
    return "";
  }
}

function ejecutarShellDirecta(comando, cwd, shell) {
  const esWin = process.platform === "win32";
  const esPwsh = /pwsh|powershell/i.test(shell);
  const args = esWin && esPwsh
    ? ["-NoLogo", "-NoProfile", "-Command", comando]
    : ["-c", comando];
  spawnSync(shell, args, { cwd, stdio: "inherit" });
}

class InterfazTui {
  constructor(ctx) {
    this.ctx = ctx;
    this.pintor = ctx.pintor;
    this.historialRuta = path.join(ctx.cfg.casa_usuario, "historial.txt");
    this.historial = cargarHistorial(this.historialRuta);
    this.ultimoCtrlC = 0;
    this.generando = false;
    this._keypressListo = false;
  }

  mostrarCabecera(conectado) {
    const { cfg, agente, permisos, mcp } = this.ctx;
    const p = this.pintor;
    if (!p.lectorPantalla && p.ancho() >= 90) {
      console.log("");
      for (const linea of BANNER_ASCII) console.log(p.acentoFuerte(linea));
    } else {
      console.log("\n" + p.acentoFuerte(`${NOMBRE_APP} v${VERSION}`));
    }
    console.log(p.tenue(` ${SUBTITULO} · v${VERSION} (100% español mexicano)\n`));

    const rama = obtenerRamaRapida(agente.cwd, cfg.runtimes.git);
    const infoModo = ETIQUETAS_MODO[permisos.modo];
    const mcpActivos = [...mcp.clientes.values()].filter((c) => c.conectado).length;
    const estadoApi = conectado ? p.verde("● Conectado") : p.amarillo("○ Sin conexión");

    const cuerpo = [
      `${p.negrita("API:")} ${cfg.api_base} ${estadoApi}   ${p.negrita("Modelo:")} ${p.cian(cfg.modelo || "pendiente")} ${p.tenue(`(${cfg.esfuerzo})`)}`,
      `${p.negrita("Permisos:")} ${p.porNombre(infoModo.color, infoModo.nombre)}   ${p.negrita("Sesión:")} ${p.oro(agente.sesionId)}` +
        (mcpActivos ? `   ${p.negrita("MCP:")} ${p.verde(mcpActivos + " activo(s)")}` : ""),
      `${p.negrita("Carpeta:")} ${agente.cwd}` + (rama ? `   ${p.negrita("Git:")} ${p.magenta(rama)}` : ""),
      p.tenue("Escribe /ayuda · Shift+Tab cambia modo · Tab autocompleta · !<cmd> shell · @archivo adjunta · /salir"),
    ].join("\n");
    console.log(p.caja(`${NOMBRE_APP} v${VERSION}`, cuerpo, "acento"));
    console.log("");
  }

  lineaEstadoPrompt() {
    const { agente, permisos, cfg } = this.ctx;
    const p = this.pintor;
    const infoModo = ETIQUETAS_MODO[permisos.modo];
    const c = agente.estadoContexto();
    const tareasTxt = agente.tareas.length
      ? ` · 📋 ${agente.tareas.filter((t) => t.estado === "hecha").length}/${agente.tareas.length}`
      : "";
    const tpsTxt = c.ultimoTps ? ` · ${c.ultimoTps} tok/s` : "";
    return (
      p.tenue("─ ") +
      p.porNombre(infoModo.color, `[${infoModo.nombre}]`) +
      p.tenue(` ${cfg.modelo || "sin-modelo"} · ctx ${c.porcentaje}%${tareasTxt}${tpsTxt} · Shift+Tab modo`)
    );
  }

  autocompletar(buffer) {
    if (buffer.startsWith("/")) {
      const pref = buffer.toLowerCase();
      const hits = CATALOGO_COMANDOS
        .map(([c]) => c.split(" ")[0])
        .filter((c) => c.startsWith(pref));
      if (hits.length === 1) return { texto: hits[0] + " ", sugerencias: [] };
      return { texto: buffer, sugerencias: hits.slice(0, 8) };
    }
    const mAt = buffer.match(/@([^\s]*)$/);
    if (mAt) {
      const parcial = mAt[1];
      const baseDir = path.dirname(parcial) === "." ? this.ctx.agente.cwd : path.resolve(this.ctx.agente.cwd, path.dirname(parcial));
      const prefNombre = path.basename(parcial).toLowerCase();
      try {
        const items = fs.readdirSync(baseDir).filter((n) => n.toLowerCase().startsWith(prefNombre));
        if (items.length === 1) {
          const rel = path.dirname(parcial) === "." ? items[0] : path.join(path.dirname(parcial), items[0]);
          const full = path.resolve(this.ctx.agente.cwd, rel);
          const suf = fs.existsSync(full) && fs.statSync(full).isDirectory() ? path.sep : " ";
          return { texto: buffer.slice(0, mAt.index) + "@" + rel + suf, sugerencias: [] };
        }
        return { texto: buffer, sugerencias: items.slice(0, 8) };
      } catch {
        return { texto: buffer, sugerencias: [] };
      }
    }
    return { texto: buffer, sugerencias: [] };
  }

  leerEntradaInteractiva() {
    const p = this.pintor;
    const carpetaCorta = path.basename(this.ctx.agente.cwd);
    const promptVis = `${p.acentoFuerte("matick")} ${p.tenue(`(${carpetaCorta})`)} ${p.oro("❯")} `;

    // Si no es TTY (ej. pipe o prueba automatizada), usar readline simple
    if (!process.stdin.isTTY) {
      return new Promise((resolve) => {
        const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: false });
        let resuelto = false;
        rl.once("line", (line) => {
          resuelto = true;
          rl.close();
          resolve({ tipo: "texto", valor: line });
        });
        rl.once("close", () => {
          if (!resuelto) resolve({ tipo: "eof" });
        });
      });
    }

    console.log(this.lineaEstadoPrompt());

    return new Promise((resolve) => {
      let buffer = "";
      let cursor = 0;
      let histIdx = this.historial.length;
      let borrador = "";

      if (!this._keypressListo) {
        readline.emitKeypressEvents(process.stdin);
        this._keypressListo = true;
      }
      if (process.stdin.setRawMode) process.stdin.setRawMode(true);
      process.stdin.resume();

      const redibujar = () => {
        const promptLen = p.largoVisible(promptVis);
        process.stdout.write(`\r\x1b[2K${promptVis}${buffer}`);
        const moverAtras = buffer.length - cursor;
        if (moverAtras > 0) process.stdout.write(`\x1b[${moverAtras}D`);
        void promptLen;
      };

      const terminar = (resultado) => {
        process.stdin.removeListener("keypress", onKey);
        if (process.stdin.setRawMode) process.stdin.setRawMode(false);
        resolve(resultado);
      };

      const onKey = (str, key = {}) => {
        // Shift+Tab -> rotar modo de permisos en vivo (como Claude Code / Compositor Matick)
        if ((key.name === "tab" && key.shift) || str === "\x1b[Z") {
          const nuevo = this.ctx.permisos.siguienteModo();
          this.ctx.cfg.modo = nuevo;
          this.ctx.agente.refrescarPromptSistema();
          const info = ETIQUETAS_MODO[nuevo];
          process.stdout.write(`\r\x1b[2K${p.porNombre(info.color, `⇄ Modo cambiado a ${info.nombre}: ${info.descripcion}`)}\n`);
          console.log(this.lineaEstadoPrompt());
          redibujar();
          return;
        }

        // Tab -> autocompletar comandos / y @archivos
        if (key.name === "tab") {
          const ac = this.autocompletar(buffer);
          if (ac.texto !== buffer) {
            buffer = ac.texto;
            cursor = buffer.length;
            redibujar();
          } else if (ac.sugerencias.length) {
            process.stdout.write(`\n${p.tenue("  " + ac.sugerencias.join("   "))}\n`);
            redibujar();
          }
          return;
        }

        // Ctrl+C
        if (key.ctrl && key.name === "c") {
          if (buffer.length > 0) {
            buffer = "";
            cursor = 0;
            redibujar();
            return;
          }
          const ahora = Date.now();
          if (ahora - this.ultimoCtrlC < 1800) {
            process.stdout.write("\n");
            terminar({ tipo: "salir" });
            return;
          }
          this.ultimoCtrlC = ahora;
          process.stdout.write(`\r\x1b[2K${p.tenue("Presiona Ctrl+C otra vez o escribe /salir para cerrar Matick Code.")}\n`);
          redibujar();
          return;
        }

        // Ctrl+D (EOF)
        if (key.ctrl && key.name === "d") {
          if (!buffer.length) {
            process.stdout.write("\n");
            terminar({ tipo: "eof" });
          }
          return;
        }

        // Ctrl+L limpiar pantalla
        if (key.ctrl && key.name === "l") {
          process.stdout.write("\x1b[2J\x1b[H");
          console.log(this.lineaEstadoPrompt());
          redibujar();
          return;
        }

        // Enter (si termina en \, permite continuar en otra línea)
        if (key.name === "return" || key.name === "enter") {
          if (key.shift || key.meta || buffer.endsWith("\\")) {
            if (buffer.endsWith("\\")) buffer = buffer.slice(0, -1);
            buffer = buffer.slice(0, cursor) + "\n" + buffer.slice(cursor);
            cursor++;
            process.stdout.write("\n  ");
            return;
          }
          process.stdout.write("\n");
          terminar({ tipo: "texto", valor: buffer });
          return;
        }

        if (key.name === "backspace") {
          if (cursor > 0) {
            buffer = buffer.slice(0, cursor - 1) + buffer.slice(cursor);
            cursor--;
            redibujar();
          }
          return;
        }

        if (key.name === "delete") {
          if (cursor < buffer.length) {
            buffer = buffer.slice(0, cursor) + buffer.slice(cursor + 1);
            redibujar();
          }
          return;
        }

        if (key.name === "left") {
          if (cursor > 0) { cursor--; redibujar(); }
          return;
        }
        if (key.name === "right") {
          if (cursor < buffer.length) { cursor++; redibujar(); }
          return;
        }
        if (key.name === "home" || (key.ctrl && key.name === "a")) {
          cursor = 0; redibujar(); return;
        }
        if (key.name === "end" || (key.ctrl && key.name === "e")) {
          cursor = buffer.length; redibujar(); return;
        }

        if (key.name === "up") {
          if (histIdx > 0) {
            if (histIdx === this.historial.length) borrador = buffer;
            histIdx--;
            buffer = this.historial[histIdx] || "";
            cursor = buffer.length;
            redibujar();
          }
          return;
        }
        if (key.name === "down") {
          if (histIdx < this.historial.length) {
            histIdx++;
            buffer = histIdx === this.historial.length ? borrador : (this.historial[histIdx] || "");
            cursor = buffer.length;
            redibujar();
          }
          return;
        }

        if (str && !key.ctrl && !key.meta && str >= " ") {
          buffer = buffer.slice(0, cursor) + str + buffer.slice(cursor);
          cursor += str.length;
          redibujar();
        }
      };

      process.stdin.on("keypress", onKey);
      redibujar();
    });
  }

  preguntarLinea(promptTexto) {
    return new Promise((resolve) => {
      const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
      rl.question(promptTexto, (resp) => {
        rl.close();
        resolve(resp);
      });
    });
  }

  async confirmarHerramienta(nombre, args, motivo) {
    const p = this.pintor;
    const prev = previsualizarHerramienta(nombre, args, this.ctx.agente.cwd);
    const cuerpo = prev.tipo === "diff"
      ? p.renderizarDiff(prev.contenido, 55)
      : p.cian(prev.contenido.slice(0, 2000));

    console.log("\n" + p.caja(`Confirmar · ${prev.titulo}`, `${p.tenue(motivo)}\n\n${cuerpo}`, "amarillo"));

    while (true) {
      const resp = (await this.preguntarLinea(
        p.amarillo("¿Permitir? [s] Sí / [n] No / [e] Siempre en sesión / [p] Guardar regla en proyecto / [c] Comentar: ")
      )).trim().toLowerCase();

      if (["s", "si", "sí", "y", "yes"].includes(resp)) {
        return { permitir: true };
      }
      if (["e", "siempre", "a", "always"].includes(resp)) {
        this.ctx.permisos.aprobarEnSesion(nombre);
        console.log(p.tenue(`✓ «${nombre}» aprobada por el resto de esta sesión.`));
        return { permitir: true };
      }
      if (["p", "proyecto"].includes(resp)) {
        const regla = nombre === "ejecutar_consola" && args.comando
          ? `${nombre}(${String(args.comando).split(/\s+/)[0]} *)`
          : nombre;
        this.ctx.permisos.reglas.permitir.push(regla);
        const ruta = agregarReglaPermisoProyecto(this.ctx.agente.cwd, "permitir", regla);
        console.log(p.verde(`✓ Regla «${regla}» guardada en ${ruta}`));
        return { permitir: true };
      }
      if (["c", "comentar"].includes(resp)) {
        const nota = (await this.preguntarLinea(p.cian("Indicación para Matick Code: "))).trim();
        return { permitir: false, comentario: nota || "Rechazado por la persona." };
      }
      if (["n", "no", ""].includes(resp)) {
        return { permitir: false };
      }
    }
  }

  async preguntarUsuario(pregunta, opciones = []) {
    const p = this.pintor;
    console.log("\n" + p.caja("Matick Code pregunta", pregunta, "cian"));
    if (opciones.length) {
      opciones.forEach((op, idx) => console.log(`  ${p.oro(String(idx + 1) + ".")} ${op}`));
    }
    const ans = (await this.preguntarLinea(p.cian("Tu respuesta: "))).trim();
    const num = Number(ans);
    if (opciones.length && Number.isInteger(num) && num >= 1 && num <= opciones.length) {
      return opciones[num - 1];
    }
    return ans || "(sin respuesta)";
  }

  async ejecutarBucle(conectadoInicial, promptInicial = "") {
    const p = this.pintor;
    const { agente, cfg } = this.ctx;
    this.mostrarCabecera(conectadoInicial);

    // Capturar SIGINT durante la generación para cancelar solo el turno sin cerrar la consola
    const onSigInt = () => {
      if (this.generando) {
        agente.cancelar();
      }
    };
    process.on("SIGINT", onSigInt);

    let pendiente = String(promptInicial || "").trim();

    try {
      while (true) {
        let texto = "";
        if (pendiente) {
          texto = pendiente;
          pendiente = "";
          console.log(`${p.acentoFuerte("matick")} ${p.oro("❯")} ${texto}`);
        } else {
          const ev = await this.leerEntradaInteractiva();
          if (ev.tipo === "eof" || ev.tipo === "salir") {
            console.log(p.tenue("Hasta luego, Mi Lord."));
            break;
          }
          texto = String(ev.valor || "").trim();
        }
        if (!texto) continue;

        if (this.historial[this.historial.length - 1] !== texto) {
          this.historial.push(texto);
          guardarEnHistorial(this.historialRuta, texto);
        }

        // Shell directa con !
        if (texto.startsWith("!")) {
          const cmd = texto.slice(1).trim();
          if (cmd) ejecutarShellDirecta(cmd, agente.cwd, cfg.shell);
          continue;
        }

        // Comandos de barra /
        let promptEnviar = texto;
        if (texto.startsWith("/")) {
          const rCmd = await ejecutarComandoBarra(texto, this.ctx);
          if (rCmd.salir) {
            console.log(p.tenue("Hasta luego, Mi Lord."));
            break;
          }
          if (!rCmd.promptAgente) continue;
          promptEnviar = rCmd.promptAgente;
        }

        // Turno del agente con streaming + spinner
        const spinner = new Spinner(p);
        let enPensamiento = false;
        let imprimioTexto = false;
        let primerToken = false;
        this.generando = true;

        try {
          spinner.iniciar("Pensando con Matick Studio LM…");
          const resultado = await agente.ejecutarTurno(promptEnviar, {
            alInicioPaso: (n) => {
              enPensamiento = false;
              imprimioTexto = false;
              primerToken = false;
              spinner.iniciar(n === 1 ? "Conectando con el modelo…" : `Analizando resultado (paso ${n})…`);
            },
            alToken: (tok, esPensamiento) => {
              if (!primerToken) {
                spinner.detener();
                primerToken = true;
              }
              if (esPensamiento) {
                if (!cfg.mostrar_pensamiento) return;
                if (!enPensamiento) {
                  process.stdout.write(p.tenue("💭 Pensando: "));
                  enPensamiento = true;
                }
                process.stdout.write(p.tenue(tok));
              } else {
                if (enPensamiento) {
                  process.stdout.write("\n");
                  enPensamiento = false;
                }
                if (!imprimioTexto) {
                  process.stdout.write(`\n${p.acentoFuerte("Matick Code")} ${p.tenue("›")} `);
                  imprimioTexto = true;
                }
                process.stdout.write(tok);
              }
            },
            alFinStream: () => {
              spinner.detener();
              if (enPensamiento || imprimioTexto) process.stdout.write("\n");
            },
            alEvento: (evento) => {
              if (evento.tipo === "adjuntos") {
                console.log(p.tenue(`📎 Adjuntado en contexto: ${evento.archivos.join(", ")}`));
              } else if (evento.tipo === "herramienta_inicio") {
                const resumenArgs = Object.entries(evento.args || {})
                  .slice(0, 3)
                  .map(([k, v]) => `${k}=${JSON.stringify(v).slice(0, 40)}`)
                  .join(", ");
                spinner.iniciar(`${evento.nombre}(${resumenArgs})`);
              } else if (evento.tipo === "herramienta_fin") {
                spinner.detener();
                const primera = String(evento.resultado || "").split(/\r?\n/)[0] || "OK";
                const marca = evento.permitida ? p.verde("●") : p.rojo("✗");
                const prefSub = evento.subagente ? p.magenta(`[${evento.subagente}] `) : "";
                console.log(`  ${marca} ${prefSub}${p.cian(evento.nombre)} ${p.tenue(`(${evento.duracionMs}ms)`)} → ${p.tenue(primera.slice(0, 100))}`);
                if (this.ctx.argsCli.detallado && evento.resultado) {
                  console.log(p.tenue("    " + evento.resultado.slice(0, 800).replace(/\n/g, "\n    ")));
                }
              } else if (evento.tipo === "subagente_inicio") {
                spinner.detener();
                console.log(p.magenta(`  ↳ Subagente ${evento.perfil}: ${evento.tarea}`));
              } else if (evento.tipo === "subagente_fin") {
                console.log(p.magenta(`  ✓ Subagente ${evento.perfil} entregó informe (${evento.longitud} chars)`));
              }
            },
            confirmarHerramienta: async (nombre, args, motivo) => {
              spinner.detener();
              return await this.confirmarHerramienta(nombre, args, motivo);
            },
            preguntarUsuario: async (pregunta, opciones) => {
              spinner.detener();
              return await this.preguntarUsuario(pregunta, opciones);
            },
          });
          spinner.detener();

          if (resultado.cancelado) {
            console.log(p.amarillo("\n⚠ Generación interrumpida por la persona."));
          } else {
            const u = resultado.uso || {};
            const seg = ((u.duracionMs || 0) / 1000).toFixed(1);
            const resumenPie = `${u.tokensEntrada || 0} entrada · ${u.tokensSalida || 0} salida · ${u.tokensPorSegundo || 0} tok/s · ${seg}s`;
            console.log(p.tenue(`\n  [${resumenPie}]\n`));
          }
        } catch (err) {
          spinner.detener();
          console.log(p.rojo(`\nError en el turno: ${err.message}\n`));
        } finally {
          this.generando = false;
        }
      }
    } finally {
      process.off("SIGINT", onSigInt);
    }
  }
}

module.exports = { InterfazTui, BANNER_ASCII };
