"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const {
  ESTILOS_SALIDA,
  ETIQUETAS_MODO,
  MODOS_PERMISO,
  NIVELES_ESFUERZO,
  TEMAS,
} = require("./constantes");
const { guardarConfigUsuario } = require("./configuracion");
const { ejecutarCodigoMatick, LENGUAJES } = require("./motor_codigo");

const CATALOGO_COMANDOS = [
  ["/ayuda", "Muestra todos los comandos y atajos de Matick Code"],
  ["/manual", "Abre el manual integrado de Matick Code en español mexicano"],
  ["/modelo [nombre]", "Lista los modelos de Matick Studio LM o cambia al indicado"],
  ["/esfuerzo [nivel]", "Cambia esfuerzo de razonamiento: bajo, medio, alto, maximo"],
  ["/modo [modo]", "Cambia permisos: manual, aprobar, automatico, plan, omitir (o Shift+Tab)"],
  ["/contexto", "Muestra barra de uso de contexto, tokens y compactación"],
  ["/compactar [tema]", "Compacta el historial actual resumiendo lo esencial"],
  ["/sesiones [filtro]", "Lista sesiones guardadas en SQLite"],
  ["/reanudar <id>", "Cambia a otra sesión guardada"],
  ["/renombrar <título>", "Pone nombre visible a la sesión actual"],
  ["/bifurcar", "Crea una copia independiente (fork) de esta sesión"],
  ["/exportar [archivo]", "Exporta la conversación actual a Markdown"],
  ["/deshacer [turno]", "Revierte ediciones/creaciones de archivos usando puntos de control"],
  ["/diferencias", "Muestra git diff a color de los cambios actuales"],
  ["/revisar", "Pide una revisión estricta de los cambios actuales en git"],
  ["/objetivo <meta>", "Ejecuta un objetivo autónomo multi-ciclo hasta verificar que pase"],
  ["/codigo <lang> <cód>", "Ejecuta código directo en Python, JS, TS, C#, Java, SQL, PowerShell o CMD"],
  ["/rag <consulta>", "Consulta directamente el RAG local de Matick Studio LM"],
  ["/iniciar", "Analiza el proyecto y genera un archivo MATICK.md"],
  ["/tareas", "Muestra la lista de tareas activas del agente"],
  ["/memoria [accion]", "Lista, lee o guarda notas en .matick/memoria"],
  ["/habilidades [nombre]", "Lista habilidades SKILL.md activas o lee una en detalle"],
  ["/agentes", "Muestra los perfiles de subagentes disponibles"],
  ["/mcp [conectar]", "Muestra estado de servidores MCP o conecta los activos"],
  ["/ganchos", "Muestra los ganchos (hooks) configurados"],
  ["/permisos", "Muestra las reglas activas de permitir, pedir y bloquear"],
  ["/trabajo-git [nombre]", "Crea o lista worktrees de Git"],
  ["/carpeta <ruta>", "Cambia la carpeta de trabajo actual"],
  ["/agregar-carpeta <ruta>", "Autoriza acceso a una carpeta adicional"],
  ["/url [url]", "Consulta o cambia la URL de Matick Studio LM"],
  ["/tema [tema]", "Cambia la paleta: matick, oscuro o claro"],
  ["/estilo [estilo]", "Cambia estilo: predeterminado, explicativo, breve, aprendizaje"],
  ["/copiar", "Copia la última respuesta al portapapeles de Windows"],
  ["/estado", "Panel completo de la sesión, modelo, tok/s y entorno"],
  ["/diagnostico", "Comprueba salud de Matick Studio LM y los 8 entornos de código"],
  ["/limpiar", "Reinicia la conversación actual con sesión nueva"],
  ["/salir", "Sale de Matick Code limpiamente"],
];

const ALIAS_COMANDOS = {
  "/help": "/ayuda",
  "/model": "/modelo",
  "/effort": "/esfuerzo",
  "/mode": "/modo",
  "/context": "/contexto",
  "/compact": "/compactar",
  "/resume": "/reanudar",
  "/rename": "/renombrar",
  "/fork": "/bifurcar",
  "/export": "/exportar",
  "/rewind": "/deshacer",
  "/diff": "/diferencias",
  "/review": "/revisar",
  "/goal": "/objetivo",
  "/init": "/iniciar",
  "/tasks": "/tareas",
  "/memory": "/memoria",
  "/skills": "/habilidades",
  "/agents": "/agentes",
  "/hooks": "/ganchos",
  "/permissions": "/permisos",
  "/cd": "/carpeta",
  "/status": "/estado",
  "/doctor": "/diagnostico",
  "/theme": "/tema",
  "/copy": "/copiar",
  "/clear": "/limpiar",
  "/exit": "/salir",
  "/quit": "/salir",
  "/q": "/salir",
};

function copiarPortapapeles(texto) {
  if (process.platform === "win32") {
    const r = spawnSync("clip.exe", [], { input: texto, encoding: "utf8", windowsHide: true });
    return r.status === 0;
  }
  return false;
}

async function ejecutarComandoBarra(linea, ctx) {
  const { agente, pintor, cfg, cliente, permisos, sesiones, memoria, habilidades, mcp, ganchos, ejecutarDiagnostico } = ctx;
  const partes = linea.trim().split(/\s+/);
  const rawCmd = partes[0].toLowerCase();
  const cmd = ALIAS_COMANDOS[rawCmd] || rawCmd;
  const arg = linea.trim().slice(partes[0].length).trim();

  switch (cmd) {
    case "/salir":
      return { salir: true };

    case "/objetivo": {
      if (!arg) {
        console.log(pintor.amarillo("Uso: /objetivo <descripción de lo que debo construir, arreglar y verificar>"));
        return {};
      }
      console.log(pintor.acentoFuerte(`\n🎯 Iniciando objetivo autónomo (hasta 5 ciclos): ${arg}\n`));
      const resObj = await agente.ejecutarObjetivo(arg, 5, {
        alEvento: (ev) => {
          if (ev.tipo === "objetivo_ciclo") {
            console.log(pintor.cian(`\n── Ciclo ${ev.ciclo}/${ev.total} ──`));
          } else if (ev.tipo === "herramienta_inicio") {
            console.log(pintor.tenue(`  ⚙ ${ev.nombre}(${JSON.stringify(ev.args || {}).slice(0, 120)})`));
          }
        },
        alToken: (tok, esPens) => {
          if (!esPens) process.stdout.write(tok);
        },
      });
      if (resObj.texto && !resObj.texto.endsWith("\n")) process.stdout.write("\n");
      console.log(resObj.objetivoCumplido
        ? pintor.verde("\n✓ Objetivo cumplido y verificado.")
        : pintor.amarillo("\n⚠ Objetivo pausado al alcanzar límite de ciclos; puedes continuar con /objetivo o enviar otro mensaje."));
      return {};
    }

    case "/manual": {
      let txt = "";
      try {
        const sea = require("node:sea");
        if (sea && typeof sea.isSea === "function" && sea.isSea()) {
          txt = sea.getAsset("manual-es-mx.md", "utf8");
        }
      } catch { /* noop */ }
      if (!txt) {
        const local = path.resolve(__dirname, "..", "assets", "manual-es-mx.md");
        if (fs.existsSync(local)) txt = fs.readFileSync(local, "utf8");
      }
      console.log("\n" + pintor.renderizarMarkdown(txt || "Manual no disponible.") + "\n");
      return {};
    }

    case "/ayuda": {
      const filas = CATALOGO_COMANDOS.map(([c, d]) => [pintor.verde(c), d]);
      console.log("\n" + pintor.tabla(["Comando", "Descripción"], filas));
      console.log(pintor.tenue("\nAtajos: Shift+Tab cambia modo · Tab autocompleta · !<cmd> shell directa · @archivo adjunta archivo · Ctrl+C interrumpe\n"));
      return {};
    }

    case "/limpiar":
      agente.reiniciarSesion(true);
      console.log(pintor.verde(`✓ Sesión reiniciada (${agente.sesionId}).`));
      return {};

    case "/modelo": {
      if (arg) {
        cfg.modelo = arg;
        guardarConfigUsuario(cfg);
        console.log(pintor.verde(`✓ Modelo cambiado a: ${cfg.modelo}`));
        return {};
      }
      try {
        const modelos = await cliente.listarModelos();
        if (!modelos.length) {
          console.log(pintor.amarillo("No hay modelos reportados por Matick Studio LM."));
          return {};
        }
        const filas = modelos.map((m) => [
          m.id === cfg.modelo ? pintor.verde("● " + m.id) : "  " + m.id,
          m.nombre,
          m.contexto ? `${m.contexto.toLocaleString("es-MX")} ctx` : "—",
        ]);
        console.log("\n" + pintor.tabla(["ID del modelo", "Nombre", "Contexto"], filas) + "\n");
      } catch (err) {
        console.log(pintor.rojo(`No se pudieron listar los modelos: ${err.message}`));
      }
      return {};
    }

    case "/esfuerzo": {
      if (!arg) {
        console.log(`Esfuerzo actual: ${pintor.acentoFuerte(cfg.esfuerzo)} (opciones: ${NIVELES_ESFUERZO.join(", ")})`);
        return {};
      }
      const n = arg.toLowerCase();
      if (!NIVELES_ESFUERZO.includes(n)) {
        console.log(pintor.rojo(`Nivel inválido. Usa: ${NIVELES_ESFUERZO.join(", ")}`));
        return {};
      }
      cfg.esfuerzo = n;
      guardarConfigUsuario(cfg);
      console.log(pintor.verde(`✓ Esfuerzo fijado en: ${n}`));
      return {};
    }

    case "/modo": {
      if (!arg) {
        const filas = MODOS_PERMISO.map((m) => {
          const info = ETIQUETAS_MODO[m];
          const activo = m === permisos.modo ? pintor.verde("● ") : "  ";
          return [activo + pintor.porNombre(info.color, m), info.nombre, info.descripcion];
        });
        console.log("\n" + pintor.tabla(["Modo", "Etiqueta", "Comportamiento"], filas) + "\n");
        return {};
      }
      try {
        const nuevo = permisos.fijarModo(arg.toLowerCase());
        cfg.modo = nuevo;
        agente.refrescarPromptSistema();
        const info = ETIQUETAS_MODO[nuevo];
        console.log(pintor.porNombre(info.color, `✓ Modo cambiado a ${info.nombre}: ${info.descripcion}`));
      } catch (err) {
        console.log(pintor.rojo(err.message));
      }
      return {};
    }

    case "/contexto": {
      const c = agente.estadoContexto();
      const barra = pintor.barraProgreso(c.porcentaje, 28);
      const contenido = [
        `${barra}  ${pintor.negrita(c.porcentaje + "%")} (${c.tokensEstimados.toLocaleString("es-MX")} / ${c.maxContexto.toLocaleString("es-MX")} tokens aprox.)`,
        `Mensajes en ventana: ${c.mensajes} · Turnos: ${agente.turnos}`,
        `Faltan para auto-compactar: ${c.faltaParaCompactar.toLocaleString("es-MX")} tokens (umbral ${c.umbralCompactacion.toLocaleString("es-MX")})`,
        `Acumulado sesión: ${c.tokensEntradaTotal.toLocaleString("es-MX")} entrada · ${c.tokensSalidaTotal.toLocaleString("es-MX")} salida` +
          (c.ultimoTps ? ` · ${c.ultimoTps} tok/s` : ""),
      ].join("\n");
      console.log("\n" + pintor.caja("Contexto de la sesión", contenido, "cian") + "\n");
      return {};
    }

    case "/compactar": {
      const r = await agente.compactar(arg, {
        alEstado: (m) => console.log(pintor.tenue(m)),
      });
      if (!r.compactado) {
        console.log(pintor.amarillo(r.mensaje));
      } else {
        console.log(pintor.verde(`✓ Contexto compactado: ${r.tokensAntes} → ${r.tokensDespues} tokens (ahorro de ${r.ahorro}).`));
      }
      return {};
    }

    case "/sesiones": {
      const lista = sesiones.listar({ filtro: arg, limite: 20 });
      if (!lista.length) {
        console.log(pintor.tenue("No hay sesiones guardadas aún."));
        return {};
      }
      const filas = lista.map((s) => [
        s.id === agente.sesionId ? pintor.verde("● " + s.id) : "  " + s.id,
        s.nombre || "—",
        path.basename(s.cwd),
        `${s.turnos} turnos`,
        s.actualizada_en.slice(0, 16).replace("T", " "),
      ]);
      console.log("\n" + pintor.tabla(["ID", "Nombre", "Carpeta", "Turnos", "Actualizada"], filas) + "\n");
      return {};
    }

    case "/reanudar": {
      if (!arg) {
        console.log(pintor.amarillo("Indica el ID o nombre: /reanudar <id>. Usa /sesiones para ver la lista."));
        return {};
      }
      const s = sesiones.obtener(arg);
      if (!s) {
        console.log(pintor.rojo(`No se encontró ninguna sesión que coincida con «${arg}».`));
        return {};
      }
      agente.cargarDesdeSesion(s, false);
      console.log(pintor.verde(`✓ Sesión reanudada: ${agente.sesionId}${agente.nombreSesion ? ` (${agente.nombreSesion})` : ""} · ${agente.mensajes.length} mensajes.`));
      return {};
    }

    case "/renombrar": {
      if (!arg) {
        console.log(`Nombre actual: ${agente.nombreSesion || "(sin nombre)"}`);
        return {};
      }
      agente.nombreSesion = arg.slice(0, 80);
      agente.guardarSesion();
      console.log(pintor.verde(`✓ Sesión renombrada a: ${agente.nombreSesion}`));
      return {};
    }

    case "/bifurcar": {
      const anterior = agente.sesionId;
      agente.sesionId = sesiones.generarId();
      agente.nombreSesion = `${agente.nombreSesion || anterior} (rama)`;
      agente.guardarSesion();
      console.log(pintor.verde(`✓ Sesión bifurcada: ${anterior} → ${agente.sesionId}`));
      return {};
    }

    case "/exportar": {
      agente.guardarSesion();
      const s = sesiones.obtener(agente.sesionId) || {
        id: agente.sesionId,
        nombre: agente.nombreSesion,
        cwd: agente.cwd,
        modelo: cfg.modelo,
        modo: permisos.modo,
        esfuerzo: cfg.esfuerzo,
        mensajes: agente.mensajes,
        tokens_entrada: agente.tokensEntradaTotal,
        tokens_salida: agente.tokensSalidaTotal,
        creada_en: new Date().toISOString(),
        actualizada_en: new Date().toISOString(),
      };
      const md = sesiones.exportarMarkdown(s);
      const destino = arg
        ? (path.isAbsolute(arg) ? arg : path.resolve(agente.cwd, arg))
        : path.resolve(agente.cwd, `sesion-${agente.sesionId}.md`);
      fs.writeFileSync(destino, md, "utf8");
      console.log(pintor.verde(`✓ Conversación exportada a: ${destino}`));
      return {};
    }

    case "/deshacer": {
      const turnoObj = arg ? Number(arg) : null;
      const r = sesiones.deshacerUltimoTurno(agente.sesionId, Number.isFinite(turnoObj) && arg !== "" ? turnoObj : null);
      if (!r.restaurados.length) {
        console.log(pintor.amarillo(r.mensaje || "No había archivos para restaurar."));
      } else {
        console.log(pintor.verde(`✓ Cambios revertidos (desde turno ${r.turno}):`));
        for (const linea of r.restaurados) console.log("  " + linea);
      }
      return {};
    }

    case "/diferencias": {
      const r = spawnSync(cfg.runtimes.git, ["diff"], { cwd: agente.cwd, encoding: "utf8", windowsHide: true });
      const txt = String(r.stdout || "").trim();
      if (!txt) {
        console.log(pintor.tenue("No hay diferencias sin confirmar en git."));
      } else {
        console.log("\n" + pintor.renderizarDiff(txt, 140) + "\n");
      }
      return {};
    }

    case "/revisar":
      return {
        promptAgente:
          "Usa git_herramienta(accion='diferencias') y git_herramienta(accion='estado') para hacer una revisión rigurosa de los cambios actuales. " +
          "Reporta bugs reales, riesgos de seguridad, regresiones o casos borde con archivo y línea exacta.",
      };

    case "/iniciar":
      return {
        promptAgente:
          "Explora este proyecto con listar_carpeta y leer_archivo (README, package.json, pyproject.toml, archivos clave) " +
          "y crea un archivo MATICK.md conciso en español de México con la arquitectura, comandos de compilación/pruebas y reglas del repositorio.",
      };

    case "/codigo": {
      const p = arg.split(/\s+/);
      const lang = p[0] || "";
      const resto = arg.slice(lang.length).trim();
      if (!lang || !resto) {
        console.log(pintor.amarillo(`Uso: /codigo <${LENGUAJES.join("|")}> <código o ruta de archivo>`));
        return {};
      }
      const esArchivo = fs.existsSync(path.isAbsolute(resto) ? resto : path.resolve(agente.cwd, resto));
      const r = ejecutarCodigoMatick({
        lenguaje: lang,
        comando: esArchivo ? "" : resto,
        archivo: esArchivo ? resto : "",
        carpeta: agente.cwd,
        runtimes: cfg.runtimes,
      });
      console.log("\n" + pintor.caja(`Matick Code · ${r.lenguaje}`, r.texto, r.ok ? "verde" : "rojo") + "\n");
      return {};
    }

    case "/rag": {
      if (!arg) {
        console.log(pintor.amarillo("Uso: /rag <consulta>"));
        return {};
      }
      try {
        const hits = await cliente.buscarRag(arg);
        if (!hits.length) {
          console.log(pintor.tenue("Sin resultados en el RAG local de Matick Studio LM."));
          return {};
        }
        for (const [i, h] of hits.slice(0, 5).entries()) {
          console.log(pintor.acentoFuerte(`\n${i + 1}. [${h.collection || "rag"}] ${h.title || h.source || "Documento"}`));
          console.log(pintor.tenue(String(h.snippet || h.content || "").slice(0, 350)));
        }
        console.log("");
      } catch (err) {
        console.log(pintor.rojo(`Error consultando RAG de Matick Studio LM: ${err.message}`));
      }
      return {};
    }

    case "/tareas": {
      if (!agente.tareas.length) {
        console.log(pintor.tenue("Sin tareas registradas en esta sesión."));
        return {};
      }
      const iconos = { hecha: pintor.verde("✓"), en_progreso: pintor.amarillo("◐"), bloqueada: pintor.rojo("✗"), pendiente: pintor.tenue("○") };
      console.log("");
      for (const t of agente.tareas) {
        console.log(`  ${iconos[t.estado] || "○"} #${t.id} ${t.titulo} ${pintor.tenue(`[${t.estado}]`)}`);
      }
      console.log("");
      return {};
    }

    case "/memoria": {
      const sub = arg.split(/\s+/);
      if (sub[0] === "guardar" && sub.length >= 3) {
        const nom = sub[1];
        const cont = arg.slice(arg.indexOf(nom) + nom.length).trim();
        const ruta = memoria.guardar(nom, cont);
        console.log(pintor.verde(`✓ Nota guardada en ${ruta}`));
        return {};
      }
      const lista = memoria.listar();
      if (!lista.length) {
        console.log(pintor.tenue("No hay notas en .matick/memoria. Usa: /memoria guardar <nombre> <texto>"));
        return {};
      }
      const filas = lista.map((n) => [pintor.cian(n.nombre), n.resumen, `${n.bytes} B`]);
      console.log("\n" + pintor.tabla(["Nota", "Resumen", "Tamaño"], filas) + "\n");
      return {};
    }

    case "/habilidades": {
      if (arg) {
        const h = habilidades.leer(arg);
        if (!h) {
          console.log(pintor.rojo(`No se encontró la habilidad «${arg}».`));
        } else {
          console.log("\n" + pintor.caja(`Habilidad: ${h.nombre} (${h.origen})`, h.contenido.slice(0, 2500), "cian") + "\n");
        }
        return {};
      }
      const lista = habilidades.listar();
      if (!lista.length) {
        console.log(pintor.tenue("No se encontraron habilidades SKILL.md."));
        return {};
      }
      const filas = lista.slice(0, 35).map((h) => [pintor.verde(h.nombre), h.origen, h.descripcion.slice(0, 65)]);
      console.log("\n" + pintor.tabla(["Habilidad", "Origen", "Descripción"], filas));
      if (lista.length > 35) console.log(pintor.tenue(`… y ${lista.length - 35} habilidades más.`));
      console.log("");
      return {};
    }

    case "/agentes": {
      const filas = Object.entries(agente.perfiles).map(([k, v]) => [
        k === agente.perfil ? pintor.verde("● " + k) : "  " + k,
        v.soloLectura ? "Solo lectura" : "Completo",
        v.descripcion || "",
      ]);
      console.log("\n" + pintor.tabla(["Perfil", "Acceso", "Descripción"], filas) + "\n");
      return {};
    }

    case "/mcp": {
      if (arg === "conectar" || arg === "recargar") {
        const res = await mcp.conectarActivos();
        for (const r of res) {
          console.log(r.ok ? pintor.verde(`✓ MCP ${r.nombre}: ${r.herramientas} herramienta(s)`) : pintor.rojo(`✗ MCP ${r.nombre}: ${r.error}`));
        }
        return {};
      }
      const defs = mcp.listarDefiniciones();
      if (!defs.length) {
        console.log(pintor.tenue("No hay servidores MCP configurados."));
        return {};
      }
      const filas = defs.map((d) => [
        d.nombre,
        d.tipo,
        d.conectado ? pintor.verde(`Conectado (${d.herramientas})`) : (d.habilitado ? pintor.amarillo("Pendiente") : pintor.tenue("Desactivado")),
        d.origen,
      ]);
      console.log("\n" + pintor.tabla(["Servidor MCP", "Tipo", "Estado", "Origen"], filas) + "\n");
      return {};
    }

    case "/ganchos": {
      const lista = ganchos.listar();
      if (!lista.length) {
        console.log(pintor.tenue("Sin ganchos configurados en .matick/configuracion.json ni ~/.matick-code/configuracion.json."));
        return {};
      }
      const filas = lista.map((g) => [pintor.cian(g.evento), g.filtro, g.comando]);
      console.log("\n" + pintor.tabla(["Evento", "Filtro", "Comando"], filas) + "\n");
      return {};
    }

    case "/permisos": {
      const r = permisos.resumenReglas();
      const txt = [
        `Modo actual: ${r.modo}${r.restringido ? " (RESTRINGIDO)" : ""}`,
        `Carpetas autorizadas: ${r.carpetas.join(", ")}`,
        `Permitir: ${r.permitir.join(", ") || "(ninguna)"}`,
        `Pedir: ${r.pedir.join(", ") || "(ninguna)"}`,
        `Bloquear: ${r.bloquear.join(", ") || "(ninguna)"}`,
        `Aprobadas en sesión: ${r.sesion.join(", ") || "(ninguna)"}`,
      ].join("\n");
      console.log("\n" + pintor.caja("Permisos activos", txt, "amarillo") + "\n");
      return {};
    }

    case "/trabajo-git": {
      if (!arg) {
        const r = spawnSync(cfg.runtimes.git, ["worktree", "list"], { cwd: agente.cwd, encoding: "utf8", windowsHide: true });
        console.log(r.stdout || r.stderr || "(no es un repositorio git)");
        return {};
      }
      const nombre = arg.replace(/[^a-zA-Z0-9._-]/g, "-");
      const destino = path.resolve(agente.cwd, "..", `${path.basename(agente.cwd)}-${nombre}`);
      const r = spawnSync(cfg.runtimes.git, ["worktree", "add", "-b", `matick/${nombre}`, destino], {
        cwd: agente.cwd,
        encoding: "utf8",
        windowsHide: true,
      });
      if (r.status === 0) {
        agente.cwd = destino;
        process.chdir(destino);
        permisos.agregarCarpeta(destino);
        agente.refrescarPromptSistema();
        console.log(pintor.verde(`✓ Worktree creado y activo en: ${destino}`));
      } else {
        console.log(pintor.rojo(r.stderr || r.stdout || "No se pudo crear el worktree."));
      }
      return {};
    }

    case "/carpeta": {
      if (!arg) {
        console.log(`Carpeta actual: ${agente.cwd}`);
        return {};
      }
      const destino = path.isAbsolute(arg) ? path.resolve(arg) : path.resolve(agente.cwd, arg);
      if (!fs.existsSync(destino) || !fs.statSync(destino).isDirectory()) {
        console.log(pintor.rojo(`No existe la carpeta: ${destino}`));
        return {};
      }
      agente.cwd = destino;
      process.chdir(destino);
      permisos.agregarCarpeta(destino);
      agente.refrescarPromptSistema();
      console.log(pintor.verde(`✓ Carpeta cambiada a: ${destino}`));
      return {};
    }

    case "/agregar-carpeta": {
      if (!arg) {
        console.log("Carpetas autorizadas:\n  " + permisos.carpetasPermitidas.join("\n  "));
        return {};
      }
      const abs = path.isAbsolute(arg) ? path.resolve(arg) : path.resolve(agente.cwd, arg);
      if (!fs.existsSync(abs) || !fs.statSync(abs).isDirectory()) {
        console.log(pintor.rojo(`No existe la carpeta: ${abs}`));
        return {};
      }
      permisos.agregarCarpeta(abs);
      console.log(pintor.verde(`✓ Carpeta autorizada: ${abs}`));
      return {};
    }

    case "/url": {
      if (!arg) {
        console.log(`URL actual de Matick Studio LM: ${cfg.api_base}`);
        return {};
      }
      cfg.api_base = arg.replace(/\/+$/, "");
      cliente.apiBase = cfg.api_base;
      guardarConfigUsuario(cfg);
      console.log(pintor.verde(`✓ URL actualizada a: ${cfg.api_base}`));
      return {};
    }

    case "/tema": {
      if (!arg) {
        console.log(`Tema actual: ${pintor.tema} (opciones: ${TEMAS.join(", ")})`);
        return {};
      }
      const t = arg.toLowerCase();
      if (!TEMAS.includes(t)) {
        console.log(pintor.rojo(`Tema inválido. Usa: ${TEMAS.join(", ")}`));
        return {};
      }
      cfg.tema = t;
      pintor.configurar({ tema: t });
      guardarConfigUsuario(cfg);
      console.log(pintor.acentoFuerte(`✓ Tema cambiado a: ${t}`));
      return {};
    }

    case "/estilo": {
      if (!arg) {
        console.log(`Estilo de salida actual: ${cfg.estilo_salida} (opciones: ${ESTILOS_SALIDA.join(", ")})`);
        return {};
      }
      const e = arg.toLowerCase();
      if (!ESTILOS_SALIDA.includes(e)) {
        console.log(pintor.rojo(`Estilo inválido. Usa: ${ESTILOS_SALIDA.join(", ")}`));
        return {};
      }
      cfg.estilo_salida = e;
      agente.refrescarPromptSistema();
      guardarConfigUsuario(cfg);
      console.log(pintor.verde(`✓ Estilo de salida fijado en: ${e}`));
      return {};
    }

    case "/copiar": {
      if (!agente.ultimaRespuesta) {
        console.log(pintor.amarillo("Todavía no hay ninguna respuesta que copiar."));
        return {};
      }
      const ok = copiarPortapapeles(agente.ultimaRespuesta);
      console.log(ok ? pintor.verde("✓ Última respuesta copiada al portapapeles.") : pintor.rojo("No se pudo copiar al portapapeles."));
      return {};
    }

    case "/estado": {
      const c = agente.estadoContexto();
      const infoModo = ETIQUETAS_MODO[permisos.modo];
      const txt = [
        `Sesión: ${agente.sesionId}${agente.nombreSesion ? ` · ${agente.nombreSesion}` : ""}`,
        `API: ${cfg.api_base}`,
        `Modelo: ${cfg.modelo || "(sin asignar)"} · Esfuerzo: ${cfg.esfuerzo} · Estilo: ${cfg.estilo_salida}`,
        `Permisos: ${infoModo.nombre} (${permisos.modo})`,
        `Shell: ${cfg.shell}`,
        `Carpeta: ${agente.cwd}`,
        `Contexto: ${c.porcentaje}% (${c.tokensEstimados}/${c.maxContexto} tokens aprox., ${c.mensajes} mensajes)`,
        `Tokens acumulados: ${c.tokensEntradaTotal} entrada · ${c.tokensSalidaTotal} salida` + (c.ultimoTps ? ` · ${c.ultimoTps} tok/s` : ""),
      ].join("\n");
      console.log("\n" + pintor.caja("Estado de Matick Code", txt, "acento") + "\n");
      return {};
    }

    case "/diagnostico":
      await ejecutarDiagnostico(cfg, cliente, pintor, agente.cwd);
      return {};

    default:
      console.log(pintor.amarillo(`Comando desconocido: ${rawCmd}. Escribe /ayuda para ver todos los comandos.`));
      return {};
  }
}

module.exports = { CATALOGO_COMANDOS, ejecutarComandoBarra };
