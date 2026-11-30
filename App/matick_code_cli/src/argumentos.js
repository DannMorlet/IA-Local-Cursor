"use strict";

const { VERSION, NOMBRE_APP, SUBTITULO } = require("./constantes");

const SUBCOMANDOS = new Set([
  "diagnostico", "sesiones", "agentes", "adjuntar", "registros",
  "detener", "eliminar", "deshacer", "mcp", "habilidades", "memoria",
  "configuracion", "ejecutar", "revisar", "limpiar-proyecto",
  "manual", "version", "ayuda",
]);

function textoAyuda() {
  return `${NOMBRE_APP} v${VERSION} — ${SUBTITULO}

Uso:
  matick-code [opciones] [subcomando] [petición]

Por defecto abre una sesión interactiva en español de México conectada a Matick Studio LM.
Usa -p / --imprimir para ejecución directa en scripts o tuberías (pipes).

Opciones principales:
  -p, --imprimir                    Imprime la respuesta final y sale (modo no interactivo)
  --objetivo                        Ejecuta en modo autónomo multi-ciclo hasta completar y verificar la meta
  --ciclos <n>                      Máximo de ciclos para --objetivo (defecto 5)
  -m, --modelo <nombre>             Modelo a usar en Matick Studio LM (o alias)
  --modelo-respaldo <lista>         Modelos de respaldo separados por coma si el principal falla
  --esfuerzo <nivel>                Nivel de razonamiento: bajo, medio, alto, maximo
  --modo <modo>                     Modo de permisos: manual, aprobar, automatico, plan, omitir
  --omitir-permisos                 Atajo para --modo omitir (conserva bloqueo contra destrucción)
  --restringido                     Desactiva consola/código y confina archivos a la carpeta actual
  --modo-seguro                     Ignora MATICK.md, habilidades, ganchos y MCP personalizados
  --basico                          Modo mínimo sin descubrimiento automático de proyecto ni memoria
  -c, --continuar                   Continúa la conversación más reciente de esta carpeta
  -r, --reanudar [id|nombre]        Reanuda una sesión guardada (o abre selector si se omite)
  --bifurcar                        Al reanudar/continuar, crea una copia con nuevo ID de sesión
  --id-sesion <id>                  Usa un identificador de sesión específico
  -n, --nombre <título>             Asigna nombre visible a la sesión actual
  --sin-persistencia                No guarda el historial de esta ejecución en SQLite
  --agregar-carpeta <ruta>          Autoriza acceso a una carpeta adicional (repetible)
  --herramientas <lista>            Herramientas activas ("predeterminadas", "" o separadas por coma)
  --permitir <reglas>               Reglas permitidas, ej. "ejecutar_consola(git *),editar_archivo"
  --bloquear <reglas>               Reglas bloqueadas, ej. "ejecutar_consola(rm *),consultar_web"
  --formato-salida <formato>        Con -p: texto (predeterminado), json o flujo-json
  --formato-entrada <formato>       Con -p: texto (predeterminado) o flujo-json
  --esquema-json <json>             Valida y fuerza respuesta JSON conforme al esquema indicado
  --sistema <texto>                 Reemplaza el prompt del sistema
  --archivo-sistema <ruta>          Carga el prompt del sistema desde un archivo
  --anexar-sistema <texto>          Agrega instrucciones al final del prompt del sistema
  --agente <perfil>                 Perfil inicial: programador, explorador, planificador, revisor
  --agentes <json|archivo>          Define subagentes personalizados en JSON o ruta de archivo
  --mcp <archivo|json>              Carga servidores MCP adicionales (repetible)
  --mcp-estricto                    Usa únicamente los servidores pasados con --mcp
  --habilidad-dir <ruta>            Agrega una carpeta extra de habilidades SKILL.md (repetible)
  --sin-comandos-barra              Desactiva habilidades y comandos / personalizados
  --compactar-en <tokens>           Umbral de tokens para compactación automática
  -w, --trabajo-git [nombre]        Crea un git worktree aislado para trabajar esta sesión
  --fondo                           Ejecuta la sesión en segundo plano y devuelve su ID
  -u, --url <url>                   URL base de Matick Studio LM (defecto http://127.0.0.1:8787/v1)
  --clave <token>                   Token Bearer para la API
  --configuracion <archivo|json>    Archivo o JSON de configuración adicional
  --fuentes-config <lista>          Fuentes a cargar: usuario,proyecto,local
  --max-pasos <n>                   Máximo de iteraciones de herramientas por turno (defecto 35)
  --max-tokens <n>                  Máximo de tokens de salida por llamada
  --temperatura <num>               Temperatura de muestreo (0.0 a 2.0)
  --tema <matick|oscuro|claro>      Paleta visual de la terminal
  -d, --depurar [filtro]            Muestra trazas de depuración (opcional: api,mcp,ganchos,herramientas)
  --archivo-depuracion <ruta>       Guarda registros de depuración en el archivo indicado
  --detallado                       Muestra salida completa de herramientas y métricas
  --sin-color                       Desactiva códigos ANSI de color
  --lector-pantalla                 Salida plana accesible sin bordes ni animaciones
  -v, --version                     Muestra la versión de Matick Code
  -h, --ayuda                       Muestra esta ayuda

Subcomandos:
  diagnostico                       Revisa la salud de Matick Code, Matick Studio LM y runtimes
  sesiones [listar|ver|exportar|eliminar]
                                    Administra las conversaciones guardadas en SQLite
  agentes                           Lista sesiones en segundo plano y perfiles de subagentes
  adjuntar <id>                     Sigue la salida en vivo o retoma una sesión en segundo plano
  registros <id> [--lineas N]       Muestra la salida reciente de una sesión en segundo plano
  detener <id>                      Detiene una sesión en segundo plano conservando su historial
  eliminar <id>                     Borra una sesión en segundo plano ya terminada
  mcp [listar|agregar|quitar|probar]
                                    Configura y prueba servidores MCP (stdio / HTTP)
  habilidades [listar|ver|buscar]   Explora las habilidades SKILL.md de Matick Studio LM y del proyecto
  memoria [ver|agregar|limpiar]     Consulta o edita la memoria persistente del proyecto
  configuracion [ver|fijar|rutas]   Inspecciona o modifica la configuración de Matick Code
  ejecutar <lenguaje> <código|archivo>
                                    Ejecuta código con los 8 entornos portables de Matick Studio LM
  revisar [archivo]                 Revisa sintaxis/compilación de un archivo o el diff de git
  deshacer <sesion_id> [turno]      Revierte cambios de archivos de una sesión usando puntos de control
  limpiar-proyecto [ruta]           Elimina sesiones y caché local de un proyecto
  version                           Imprime la versión de Matick Code
  ayuda                             Muestra esta guía

Atajos en modo interactivo:
  Shift+Tab                         Alterna modo de permisos (Manual → Aprobar → Auto → Plan → Omitir)
  Tab                               Autocompleta comandos / y rutas @archivo
  !<comando>                        Ejecuta un comando directo en PowerShell 7.7 / shell
  @archivo                          Adjunta el contenido de un archivo directamente en tu mensaje
  Ctrl+C                            Interrumpe la generación actual (doble Ctrl+C sale)
  Ctrl+L                            Limpia la pantalla
`;
}

function normalizarLista(valores) {
  const out = [];
  for (const v of valores) {
    for (const parte of String(v || "").split(",")) {
      const t = parte.trim();
      if (t) out.push(t);
    }
  }
  return out;
}

function parsearArgumentos(argv) {
  const res = {
    subcomando: null,
    subArgs: [],
    prompt: "",
    imprimir: false,
    objetivo: false,
    ciclosObjetivo: 5,
    modelo: "",
    modelosRespaldo: [],
    esfuerzo: "",
    modo: "",
    omitirPermisos: false,
    permitirOmitir: false,
    restringido: false,
    modoSeguro: false,
    basico: false,
    continuar: false,
    reanudar: null,
    bifurcar: false,
    idSesion: "",
    nombre: "",
    sinPersistencia: false,
    carpetasExtra: [],
    herramientas: null,
    permitir: [],
    bloquear: [],
    formatoSalida: "texto",
    formatoEntrada: "texto",
    esquemaJson: "",
    sistema: "",
    archivoSistema: "",
    anexarSistema: "",
    agente: "",
    agentesJson: "",
    mcpConfigs: [],
    mcpEstricto: false,
    habilidadDirs: [],
    sinComandosBarra: false,
    compactarEn: 0,
    trabajoGit: null,
    fondo: false,
    url: "",
    clave: "",
    configExtra: "",
    fuentesConfig: null,
    maxPasos: 0,
    maxTokens: 0,
    temperatura: null,
    tema: "",
    depurar: false,
    filtroDepurar: "",
    archivoDepurar: "",
    detallado: false,
    sinColor: false,
    lectorPantalla: false,
    mostrarVersion: false,
    mostrarAyuda: false,
    error: "",
  };

  const posicionales = [];
  let i = 0;

  const siguiente = (bandera) => {
    if (i + 1 >= argv.length) {
      res.error = `La opción ${bandera} requiere un valor.`;
      return "";
    }
    return argv[++i];
  };

  while (i < argv.length) {
    const arg = argv[i];

    // Si el primer token posicional es un subcomando, el resto se entrega como subArgs
    if (!arg.startsWith("-") && !res.subcomando && posicionales.length === 0 && SUBCOMANDOS.has(arg.toLowerCase())) {
      res.subcomando = arg.toLowerCase();
      res.subArgs = argv.slice(i + 1);
      break;
    }

    if (arg === "--") {
      posicionales.push(...argv.slice(i + 1));
      break;
    }

    // Separar --opcion=valor
    let flag = arg;
    let inlineVal = null;
    if (arg.startsWith("--") && arg.includes("=")) {
      const idx = arg.indexOf("=");
      flag = arg.slice(0, idx);
      inlineVal = arg.slice(idx + 1);
    }

    const tomar = () => (inlineVal !== null ? inlineVal : siguiente(flag));

    switch (flag) {
      case "-h":
      case "--ayuda":
      case "--help":
        res.mostrarAyuda = true;
        break;
      case "-v":
      case "--version":
        res.mostrarVersion = true;
        break;
      case "-p":
      case "--imprimir":
      case "--print":
      case "--prompt":
        res.imprimir = true;
        if (inlineVal !== null) posicionales.push(inlineVal);
        break;
      case "--objetivo":
      case "--goal":
        res.objetivo = true;
        if (inlineVal !== null) posicionales.push(inlineVal);
        break;
      case "--ciclos":
      case "--max-cycles":
        res.ciclosObjetivo = Math.max(1, Math.min(20, Number(tomar()) || 5));
        break;
      case "-m":
      case "--modelo":
      case "--model":
        res.modelo = tomar();
        break;
      case "--modelo-respaldo":
      case "--fallback-model":
        res.modelosRespaldo.push(...normalizarLista([tomar()]));
        break;
      case "--esfuerzo":
      case "--effort":
        res.esfuerzo = tomar().toLowerCase();
        break;
      case "--modo":
      case "--permission-mode":
        res.modo = tomar().toLowerCase();
        break;
      case "--omitir-permisos":
      case "--auto":
      case "--dangerously-skip-permissions":
        res.omitirPermisos = true;
        res.modo = "omitir";
        break;
      case "--permitir-omitir-permisos":
        res.permitirOmitir = true;
        break;
      case "--restringido":
      case "--restricted":
        res.restringido = true;
        break;
      case "--modo-seguro":
      case "--safe-mode":
        res.modoSeguro = true;
        break;
      case "--basico":
      case "--bare":
        res.basico = true;
        break;
      case "-c":
      case "--continuar":
      case "--continue":
        res.continuar = true;
        break;
      case "-r":
      case "--reanudar":
      case "--resume":
        if (inlineVal !== null) {
          res.reanudar = inlineVal;
        } else if (i + 1 < argv.length && !argv[i + 1].startsWith("-")) {
          res.reanudar = argv[++i];
        } else {
          res.reanudar = "";
        }
        break;
      case "--bifurcar":
      case "--fork-session":
        res.bifurcar = true;
        break;
      case "--id-sesion":
      case "--session-id":
        res.idSesion = tomar();
        break;
      case "-n":
      case "--nombre":
      case "--name":
        res.nombre = tomar();
        break;
      case "--sin-persistencia":
      case "--no-session-persistence":
        res.sinPersistencia = true;
        break;
      case "--agregar-carpeta":
      case "--add-dir":
        res.carpetasExtra.push(tomar());
        break;
      case "--herramientas":
      case "--tools":
        res.herramientas = tomar();
        break;
      case "--permitir":
      case "--allowed-tools":
        res.permitir.push(...normalizarLista([tomar()]));
        break;
      case "--bloquear":
      case "--disallowed-tools":
        res.bloquear.push(...normalizarLista([tomar()]));
        break;
      case "--formato-salida":
      case "--output-format":
        res.formatoSalida = tomar().toLowerCase();
        break;
      case "--formato-entrada":
      case "--input-format":
        res.formatoEntrada = tomar().toLowerCase();
        break;
      case "--esquema-json":
      case "--json-schema":
        res.esquemaJson = tomar();
        break;
      case "--sistema":
      case "--system-prompt":
        res.sistema = tomar();
        break;
      case "--archivo-sistema":
      case "--system-prompt-file":
        res.archivoSistema = tomar();
        break;
      case "--anexar-sistema":
      case "--append-system-prompt":
        res.anexarSistema = tomar();
        break;
      case "--agente":
      case "--agent":
        res.agente = tomar();
        break;
      case "--agentes":
      case "--agents":
        res.agentesJson = tomar();
        break;
      case "--mcp":
      case "--mcp-config":
        res.mcpConfigs.push(tomar());
        break;
      case "--mcp-estricto":
      case "--strict-mcp-config":
        res.mcpEstricto = true;
        break;
      case "--habilidad-dir":
      case "--plugin-dir":
        res.habilidadDirs.push(tomar());
        break;
      case "--sin-comandos-barra":
      case "--disable-slash-commands":
        res.sinComandosBarra = true;
        break;
      case "--compactar-en":
      case "--autocompact":
        res.compactarEn = Number(tomar()) || 0;
        break;
      case "-w":
      case "--trabajo-git":
      case "--worktree":
        if (inlineVal !== null) {
          res.trabajoGit = inlineVal;
        } else if (i + 1 < argv.length && !argv[i + 1].startsWith("-")) {
          res.trabajoGit = argv[++i];
        } else {
          res.trabajoGit = "";
        }
        break;
      case "--fondo":
      case "--bg":
      case "--background":
        res.fondo = true;
        break;
      case "-u":
      case "--url":
        res.url = tomar();
        break;
      case "--clave":
        res.clave = tomar();
        break;
      case "--configuracion":
      case "--settings":
        res.configExtra = tomar();
        break;
      case "--fuentes-config":
      case "--setting-sources":
        res.fuentesConfig = normalizarLista([tomar()]);
        break;
      case "--max-pasos":
        res.maxPasos = Number(tomar()) || 0;
        break;
      case "--max-tokens":
        res.maxTokens = Number(tomar()) || 0;
        break;
      case "--temperatura":
        res.temperatura = Number(tomar());
        break;
      case "--tema":
        res.tema = tomar().toLowerCase();
        break;
      case "-d":
      case "--depurar":
      case "--debug":
        res.depurar = true;
        if (inlineVal !== null) res.filtroDepurar = inlineVal;
        break;
      case "--archivo-depuracion":
      case "--debug-file":
        res.depurar = true;
        res.archivoDepurar = tomar();
        break;
      case "--detallado":
      case "--verbose":
        res.detallado = true;
        break;
      case "--sin-color":
        res.sinColor = true;
        break;
      case "--lector-pantalla":
      case "--ax-screen-reader":
        res.lectorPantalla = true;
        break;
      default:
        if (arg.startsWith("-")) {
          res.error = `Opción desconocida: ${arg}. Usa --ayuda para ver las opciones disponibles.`;
        } else {
          posicionales.push(arg);
        }
        break;
    }
    i++;
  }

  // Mapear alias en inglés si alguien los usó en --formato-salida / --modo
  if (res.formatoSalida === "text") res.formatoSalida = "texto";
  if (res.formatoSalida === "stream-json") res.formatoSalida = "flujo-json";
  if (res.formatoEntrada === "text") res.formatoEntrada = "texto";
  if (res.formatoEntrada === "stream-json") res.formatoEntrada = "flujo-json";
  const mapaModos = {
    acceptedits: "aprobar",
    auto: "automatico",
    bypasspermissions: "omitir",
    dontask: "automatico",
  };
  if (mapaModos[res.modo]) res.modo = mapaModos[res.modo];

  if (posicionales.length > 0) {
    res.prompt = posicionales.join(" ").trim();
  }
  return res;
}

module.exports = { parsearArgumentos, textoAyuda, SUBCOMANDOS };
