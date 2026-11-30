"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { NOMBRE_APP, VERSION, existeArchivo } = require("./constantes");
const { guardarConfigUsuario } = require("./configuracion");
const { textoAyuda } = require("./argumentos");
const { ejecutarCodigoMatick, LENGUAJES } = require("./motor_codigo");
const { PERFILES_SUBAGENTE } = require("./agente");

function versionBinario(bin, args = ["--version"]) {
  try {
    const r = spawnSync(bin, args, { encoding: "utf8", timeout: 4000, windowsHide: true });
    if (r.status === 0) {
      const txt = (r.stdout || r.stderr || "").trim().split(/\r?\n/)[0];
      return { ok: true, detalle: txt.slice(0, 75) };
    }
    return { ok: false, detalle: (r.stderr || r.error?.message || `código ${r.status}`).trim().slice(0, 75) };
  } catch (err) {
    return { ok: false, detalle: err.message };
  }
}

async function ejecutarDiagnostico(cfg, cliente, pintor, cwd) {
  console.log("\n" + pintor.lineaSeparadora(`Diagnóstico de ${NOMBRE_APP} v${VERSION}`));
  const filas = [];
  const marca = (ok) => (ok ? pintor.verde("✓ OK") : pintor.rojo("✗ FALTA"));

  // 1. Conexión a Matick Studio LM
  const salud = await cliente.salud();
  let detalleApi = salud.conectado ? `Conectado (${cfg.api_base})` : `Sin respuesta en ${cfg.api_base}`;
  if (salud.conectado) {
    try {
      const mods = await cliente.listarModelos();
      detalleApi += ` · ${mods.length} modelo(s)`;
    } catch { /* noop */ }
  } else if (salud.estadoHttp === 401) {
    detalleApi = `Servidor activo en ${cfg.api_base}, requiere token válido (MATICK_API_KEY)`;
  }
  filas.push(["Matick Studio LM", salud.conectado ? pintor.verde("✓ ACTIVO") : pintor.amarillo("○ OFFLINE"), detalleApi]);

  // 2. Runtimes portables
  const r = cfg.runtimes;
  const cheques = [
    ["PowerShell 7", r.pwsh, ["-NoLogo", "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"]],
    ["Python 3.15", r.python, ["--version"]],
    ["Node.js", r.node, ["-v"]],
    [".NET SDK (C#)", r.dotnet, ["--version"]],
    ["Java (JDK)", r.java, ["-version"]],
    ["Git", r.git, ["--version"]],
  ];
  for (const [nombre, bin, args] of cheques) {
    const v = versionBinario(bin, args);
    filas.push([nombre, marca(v.ok), `${v.detalle} (${bin})`]);
  }

  // 3. Recursos Matick
  filas.push(["Raíz Matick", marca(fs.existsSync(cfg.raiz_matick)), cfg.raiz_matick]);
  filas.push(["Skills Activas", marca(fs.existsSync(r.skillsActivas)), r.skillsActivas]);
  filas.push(["MCP Matick", marca(existeArchivo(r.mcpMatick)), r.mcpMatick]);
  filas.push(["MATICK.md local", fs.existsSync(path.join(cwd, "MATICK.md")) ? pintor.verde("✓ PRESENTE") : pintor.tenue("○ Opcional"), path.join(cwd, "MATICK.md")]);
  filas.push(["Casa usuario", pintor.verde("✓ LISTA"), cfg.casa_usuario]);

  console.log(pintor.tabla(["Componente", "Estado", "Detalle"], filas) + "\n");
}

function leerAssetEmbebido(nombre) {
  try {
    const sea = require("node:sea");
    if (sea && typeof sea.isSea === "function" && sea.isSea()) {
      return sea.getAsset(nombre, "utf8");
    }
  } catch { /* modo sin compilar */ }
  const local = path.resolve(__dirname, "..", "assets", nombre);
  if (fs.existsSync(local)) return fs.readFileSync(local, "utf8");
  return "";
}

async function ejecutarSubcomando(subcomando, subArgs, ctx) {
  const { cfg, cliente, pintor, sesiones, fondo, mcp, habilidades, memoria, cwd } = ctx;

  switch (subcomando) {
    case "manual": {
      const texto = leerAssetEmbebido("manual-es-mx.md") || textoAyuda();
      console.log("\n" + pintor.renderizarMarkdown(texto) + "\n");
      return 0;
    }

    case "version":
      console.log(`${VERSION} (${NOMBRE_APP} · Matick Studio LM)`);
      return 0;

    case "ayuda":
      console.log(textoAyuda());
      return 0;

    case "diagnostico":
      await ejecutarDiagnostico(cfg, cliente, pintor, cwd);
      return 0;

    case "sesiones": {
      const acc = (subArgs[0] || "listar").toLowerCase();
      if (acc === "listar" || acc === "list") {
        const lista = sesiones.listar({ filtro: subArgs[1] || "", limite: 30 });
        if (!lista.length) {
          console.log("No hay sesiones guardadas.");
          return 0;
        }
        const filas = lista.map((s) => [
          pintor.oro(s.id),
          s.nombre || "—",
          path.basename(s.cwd),
          s.modelo || "—",
          `${s.turnos} turnos`,
          s.actualizada_en.slice(0, 16).replace("T", " "),
        ]);
        console.log(pintor.tabla(["ID", "Nombre", "Proyecto", "Modelo", "Turnos", "Actualizada"], filas));
        return 0;
      }
      if (acc === "ver" || acc === "exportar") {
        const s = sesiones.obtener(subArgs[1]);
        if (!s) { console.error(`Sesión no encontrada: ${subArgs[1] || ""}`); return 1; }
        const md = sesiones.exportarMarkdown(s);
        if (acc === "exportar" && subArgs[2]) {
          fs.writeFileSync(subArgs[2], md, "utf8");
          console.log(pintor.verde(`Exportado a ${subArgs[2]}`));
        } else {
          console.log(md);
        }
        return 0;
      }
      if (acc === "eliminar" || acc === "rm") {
        const ok = sesiones.eliminar(subArgs[1]);
        console.log(ok ? pintor.verde(`Sesión ${subArgs[1]} eliminada.`) : pintor.rojo(`No se encontró ${subArgs[1]}.`));
        return ok ? 0 : 1;
      }
      console.error("Uso: matick-code sesiones [listar|ver <id>|exportar <id> [archivo]|eliminar <id>]");
      return 1;
    }

    case "agentes": {
      const bg = fondo.listar();
      console.log("\n" + pintor.lineaSeparadora("Sesiones en segundo plano (--fondo)"));
      if (!bg.length) {
        console.log(pintor.tenue("Sin sesiones en segundo plano registradas."));
      } else {
        const filasBg = bg.map((b) => [
          pintor.oro(b.id),
          b.vivo ? pintor.verde(`Activo (PID ${b.pid})`) : pintor.tenue("Terminado"),
          b.nombre,
          path.basename(b.cwd),
          b.creado_en.slice(0, 16).replace("T", " "),
        ]);
        console.log(pintor.tabla(["ID", "Estado", "Nombre", "Carpeta", "Creado"], filasBg));
      }
      console.log("\n" + pintor.lineaSeparadora("Perfiles de subagentes integrados"));
      const filasPerf = Object.entries(PERFILES_SUBAGENTE).map(([k, v]) => [
        pintor.cian(k),
        v.soloLectura ? "Solo lectura" : "Completo",
        v.descripcion,
      ]);
      console.log(pintor.tabla(["Perfil", "Permiso", "Descripción"], filasPerf) + "\n");
      return 0;
    }

    case "registros": {
      const id = subArgs[0];
      if (!id) { console.error("Uso: matick-code registros <id> [--lineas N]"); return 1; }
      const idxL = subArgs.indexOf("--lineas");
      const n = idxL >= 0 ? Number(subArgs[idxL + 1]) || 80 : 80;
      const r = fondo.leerRegistros(id, n);
      if (!r) { console.error(`No se encontró la sesión en segundo plano «${id}».`); return 1; }
      console.log(pintor.tenue(`=== ${r.item.id} (${r.item.vivo ? "activo" : "terminado"}) · ${r.item.cwd} ===`));
      console.log(r.texto);
      return 0;
    }

    case "adjuntar": {
      const id = subArgs[0];
      if (!id) { console.error("Uso: matick-code adjuntar <id>"); return 1; }
      const r = fondo.leerRegistros(id, 120);
      if (!r) { console.error(`No se encontró la sesión «${id}».`); return 1; }
      console.log(pintor.acentoFuerte(`Adjuntado a ${r.item.id} (${r.item.vivo ? "en vivo" : "terminada"}) · Ctrl+C para salir de la vista`));
      console.log(r.texto);
      if (!r.item.vivo) return 0;
      await new Promise((resolve) => {
        let pos = fs.existsSync(r.item.log) ? fs.statSync(r.item.log).size : 0;
        const timer = setInterval(() => {
          if (fs.existsSync(r.item.log)) {
            const st = fs.statSync(r.item.log);
            if (st.size > pos) {
              const fd = fs.openSync(r.item.log, "r");
              const buf = Buffer.alloc(st.size - pos);
              fs.readSync(fd, buf, 0, buf.length, pos);
              fs.closeSync(fd);
              pos = st.size;
              process.stdout.write(buf.toString("utf8"));
            }
          }
          const actual = fondo.buscar(r.item.id);
          if (!actual || !actual.vivo) {
            clearInterval(timer);
            console.log(pintor.tenue("\n[Sesión en segundo plano terminada]"));
            resolve();
          }
        }, 400);
        process.once("SIGINT", () => { clearInterval(timer); resolve(); });
      });
      return 0;
    }

    case "detener": {
      const id = subArgs[0];
      if (!id) { console.error("Uso: matick-code detener <id>"); return 1; }
      const r = fondo.detener(id);
      console.log(r.ok ? pintor.verde(r.mensaje) : pintor.rojo(r.mensaje));
      return r.ok ? 0 : 1;
    }

    case "eliminar": {
      const id = subArgs[0];
      if (!id) { console.error("Uso: matick-code eliminar <id>"); return 1; }
      const r = fondo.eliminar(id);
      console.log(r.ok ? pintor.verde(r.mensaje) : pintor.rojo(r.mensaje));
      return r.ok ? 0 : 1;
    }

    case "mcp": {
      const acc = (subArgs[0] || "listar").toLowerCase();
      if (acc === "listar" || acc === "list") {
        const defs = mcp.listarDefiniciones();
        if (!defs.length) { console.log("No hay servidores MCP configurados."); return 0; }
        const filas = defs.map((d) => [d.nombre, d.tipo, d.habilitado ? pintor.verde("Activo") : pintor.tenue("Desactivado"), d.origen, String(d.destino).slice(0, 48)]);
        console.log(pintor.tabla(["Servidor", "Tipo", "Estado", "Origen", "Destino"], filas));
        return 0;
      }
      if (acc === "agregar" || acc === "add") {
        const nombre = subArgs[1];
        const destino = subArgs[2];
        const resto = subArgs.slice(3);
        if (!nombre || !destino) {
          console.error("Uso: matick-code mcp agregar <nombre> <comando|https://url> [args...]");
          return 1;
        }
        const def = /^https?:\/\//i.test(destino) ? { url: destino } : { command: destino, args: resto };
        const ruta = mcp.agregarServidorUsuario(nombre, def);
        console.log(pintor.verde(`✓ Servidor MCP «${nombre}» guardado en ${ruta}`));
        return 0;
      }
      if (acc === "quitar" || acc === "remove") {
        const ok = mcp.quitarServidorUsuario(subArgs[1]);
        console.log(ok ? pintor.verde(`✓ Servidor MCP «${subArgs[1]}» eliminado.`) : pintor.rojo(`No se encontró «${subArgs[1]}» en el perfil de usuario.`));
        return ok ? 0 : 1;
      }
      if (acc === "probar" || acc === "test") {
        const res = await mcp.conectarActivos();
        for (const r of res) {
          console.log(r.ok ? pintor.verde(`✓ ${r.nombre}: ${r.herramientas} herramienta(s)`) : pintor.rojo(`✗ ${r.nombre}: ${r.error}`));
        }
        mcp.cerrarTodos();
        return 0;
      }
      console.error("Uso: matick-code mcp [listar|agregar|quitar|probar]");
      return 1;
    }

    case "habilidades": {
      const acc = (subArgs[0] || "listar").toLowerCase();
      if (acc === "ver" && subArgs[1]) {
        const h = habilidades.leer(subArgs[1]);
        if (!h) { console.error(`Habilidad no encontrada: ${subArgs[1]}`); return 1; }
        console.log(h.contenido);
        return 0;
      }
      const filtro = acc === "buscar" ? (subArgs[1] || "").toLowerCase() : "";
      const lista = habilidades.listar().filter((h) => !filtro || h.nombre.toLowerCase().includes(filtro) || h.descripcion.toLowerCase().includes(filtro));
      if (!lista.length) { console.log("Sin habilidades coincidentes."); return 0; }
      const filas = lista.map((h) => [pintor.verde(h.nombre), h.origen, h.descripcion.slice(0, 70)]);
      console.log(pintor.tabla(["Habilidad", "Origen", "Descripción"], filas));
      return 0;
    }

    case "memoria": {
      const acc = (subArgs[0] || "ver").toLowerCase();
      if (acc === "agregar" && subArgs.length >= 3) {
        const ruta = memoria.guardar(subArgs[1], subArgs.slice(2).join(" "));
        console.log(pintor.verde(`✓ Memoria guardada en ${ruta}`));
        return 0;
      }
      if (acc === "limpiar") {
        const n = memoria.limpiar();
        console.log(pintor.verde(`✓ Se eliminaron ${n} nota(s) de memoria del proyecto.`));
        return 0;
      }
      const lista = memoria.listar();
      if (!lista.length) { console.log("Sin notas en .matick/memoria."); return 0; }
      for (const n of lista) console.log(`${pintor.cian(n.nombre)}: ${n.resumen}`);
      return 0;
    }

    case "configuracion": {
      const acc = (subArgs[0] || "ver").toLowerCase();
      if (acc === "rutas") {
        console.log(JSON.stringify(cfg._rutas, null, 2));
        return 0;
      }
      if (acc === "fijar" && subArgs.length >= 3) {
        const clave = subArgs[1];
        let valor = subArgs.slice(2).join(" ");
        if (valor === "true") valor = true;
        else if (valor === "false") valor = false;
        else if (/^\d+(\.\d+)?$/.test(valor)) valor = Number(valor);
        const ruta = guardarConfigUsuario(cfg, { [clave]: valor });
        console.log(pintor.verde(`✓ ${clave} = ${JSON.stringify(valor)} guardado en ${ruta}`));
        return 0;
      }
      const limpia = { ...cfg };
      delete limpia.runtimes;
      delete limpia._rutas;
      if (limpia.api_key && limpia.api_key !== "matick-local") limpia.api_key = "***";
      console.log(JSON.stringify(limpia, null, 2));
      return 0;
    }

    case "ejecutar": {
      const lang = subArgs[0];
      const resto = subArgs.slice(1).join(" ").trim();
      if (!lang || !resto) {
        console.error(`Uso: matick-code ejecutar <${LENGUAJES.join("|")}> <código o archivo>`);
        return 1;
      }
      const esArch = fs.existsSync(path.isAbsolute(resto) ? resto : path.resolve(cwd, resto));
      const r = ejecutarCodigoMatick({
        lenguaje: lang,
        comando: esArch ? "" : resto,
        archivo: esArch ? resto : "",
        carpeta: cwd,
        runtimes: cfg.runtimes,
      });
      console.log(r.texto);
      return r.ok ? 0 : (r.codigoSalida || 1);
    }

    case "revisar": {
      const objetivo = subArgs[0];
      if (objetivo) {
        const abs = path.isAbsolute(objetivo) ? objetivo : path.resolve(cwd, objetivo);
        const r = ejecutarCodigoMatick({ archivo: abs, accion: "revisar", carpeta: cwd, runtimes: cfg.runtimes });
        console.log(r.texto);
        return r.ok ? 0 : 1;
      }
      const diff = spawnSync(cfg.runtimes.git, ["diff", "--stat"], { cwd, encoding: "utf8", windowsHide: true });
      console.log(diff.stdout || "Sin cambios pendientes en git. Pasa un archivo: matick-code revisar <archivo>");
      return 0;
    }

    case "deshacer": {
      const sid = subArgs[0];
      if (!sid) {
        console.error("Uso: matick-code deshacer <sesion_id> [turno]");
        return 1;
      }
      const sesion = sesiones.obtener(sid);
      if (!sesion) {
        console.error(`Sesión no encontrada: ${sid}`);
        return 1;
      }
      const turnoObj = subArgs[1] !== undefined && subArgs[1] !== "" ? Number(subArgs[1]) : null;
      const r = sesiones.deshacerUltimoTurno(sesion.id, Number.isFinite(turnoObj) ? turnoObj : null);
      if (!r.restaurados.length) {
        console.log(pintor.amarillo(r.mensaje || "No había puntos de control que restaurar."));
      } else {
        console.log(pintor.verde(`✓ Cambios revertidos en sesión ${sesion.id} (desde turno ${r.turno}):`));
        for (const l of r.restaurados) console.log("  " + l);
      }
      return 0;
    }

    case "limpiar-proyecto": {
      const objetivo = subArgs[0] ? path.resolve(subArgs[0]) : cwd;
      const borradas = sesiones.limpiarProyecto(objetivo);
      console.log(pintor.verde(`✓ Se limpiaron ${borradas} sesión(es) de ${objetivo}.`));
      return 0;
    }

    default:
      console.error(`Subcomando no reconocido: ${subcomando}`);
      return 1;
  }
}

module.exports = { ejecutarSubcomando, ejecutarDiagnostico };
