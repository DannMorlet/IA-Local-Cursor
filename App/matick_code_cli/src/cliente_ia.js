"use strict";

const crypto = require("node:crypto");
const { MAPA_ESFUERZO_API } = require("./constantes");

function pareceHerramientasNoSoportadas(texto) {
  const t = String(texto || "").toLowerCase();
  return [
    "tool_choice", "tool_calls", "tools", "function calling",
    "unsupported", "not supported", "unknown parameter",
  ].some((k) => t.includes(k));
}

function parsearJsonReparado(texto) {
  const s = String(texto || "").trim();
  if (!s) return null;
  try { return JSON.parse(s); } catch { /* intentar reparar */ }
  try {
    // Quitar comas colgantes antes de } o ] y escapes inválidos de rutas Windows
    const reparado = s
      .replace(/,\s*([}\]])/g, "$1")
      .replace(/\\(?![\\/"bfnrtu])/g, "\\\\");
    return JSON.parse(reparado);
  } catch {
    return null;
  }
}

function construirLlamada(nombre, args) {
  if (!nombre || typeof nombre !== "string") return null;
  let a = args ?? {};
  if (typeof a !== "string") a = JSON.stringify(a);
  return {
    id: `llamada_${crypto.randomBytes(5).toString("hex")}`,
    type: "function",
    function: { name: nombre.trim(), arguments: a },
  };
}

function extraerLlamadasXml(texto) {
  const s = String(texto || "");
  if (!s) return [];
  const llamadas = [];

  // 1) Formato Qwen3 / Qwen3.5 <tool_call>...</tool_call> (JSON o XML <function=name><parameter=k>v</parameter>)
  const rxQwen = /<tool_call>\s*([\s\S]*?)(?:<\/tool_call>|$)/gi;
  let m;
  while ((m = rxQwen.exec(s)) !== null) {
    const cuerpo = m[1].trim();
    const mFn = cuerpo.match(/<function=([A-Za-z0-9_.-]+)>([\s\S]*?)<\/function>/i);
    if (mFn) {
      const argsObj = {};
      const rxP = /<parameter=([A-Za-z0-9_.-]+)>([\s\S]*?)<\/parameter>/gi;
      let mp;
      while ((mp = rxP.exec(mFn[2])) !== null) {
        const valRaw = mp[2].trim();
        const parsedVal = parsearJsonReparado(valRaw);
        argsObj[mp[1].trim()] = parsedVal !== null && (/^[\[{"0-9-]/.test(valRaw) || /^(true|false|null)$/.test(valRaw)) ? parsedVal : valRaw;
      }
      const lc = construirLlamada(mFn[1], argsObj);
      if (lc) llamadas.push(lc);
      continue;
    }
    const obj = parsearJsonReparado(cuerpo);
    if (obj && typeof obj === "object") {
      const lc = construirLlamada(obj.name || obj.nombre, obj.arguments ?? obj.parameters ?? obj.argumentos ?? {});
      if (lc) llamadas.push(lc);
    }
  }

  // 2) Formato Gemma 4 <|tool_call>call:nombre{...}<tool_call|>
  if (!llamadas.length && s.includes("<|tool_call>")) {
    const rxGemma = /<\|tool_call>\s*call:([A-Za-z0-9_.-]+)\s*(\{[\s\S]*?\})\s*(?:<\|?tool_call\|>)?/g;
    while ((m = rxGemma.exec(s)) !== null) {
      const cuerpoG = m[2].replace(/<\|"\|>/g, '"').replace(/([{,]\s*)([A-Za-z_][\w-]*)(\s*:)/g, '$1"$2"$3');
      const objG = parsearJsonReparado(cuerpoG) || {};
      const lc = construirLlamada(m[1], objG);
      if (lc) llamadas.push(lc);
    }
  }

  // 3) Bloques cercados ```tool_call o ```json con {"name":"...","arguments":{...}}
  if (!llamadas.length && s.includes("```") && s.includes('"name"')) {
    const rxFence = /```(?:tool_call|tool|json)?\s*\r?\n(\{[\s\S]*?\})\s*\r?\n```/gi;
    while ((m = rxFence.exec(s)) !== null) {
      const obj = parsearJsonReparado(m[1]);
      if (obj && typeof obj === "object" && typeof (obj.name || obj.nombre) === "string" && (obj.arguments || obj.parameters || obj.argumentos)) {
        const lc = construirLlamada(obj.name || obj.nombre, obj.arguments ?? obj.parameters ?? obj.argumentos ?? {});
        if (lc) llamadas.push(lc);
      }
    }
  }

  return llamadas;
}

function inyectarContratoXml(mensajes, herramientas) {
  const contrato = (herramientas || [])
    .filter((h) => h && h.function)
    .map((h) => ({
      name: h.function.name,
      description: h.function.description || "",
      parameters: h.function.parameters || {},
    }));
  const instrucciones =
    "El servidor no aceptó herramientas nativas. Para invocar una herramienta responde con una etiqueta exacta sin Markdown: " +
    '<tool_call>{"name":"NOMBRE","arguments":{...}}</tool_call>. ' +
    "Usa JSON válido y solo los nombres de esta lista: " +
    JSON.stringify(contrato);

  const copia = mensajes.map((m) => ({ ...m }));
  const sys = copia.find((m) => m.role === "system");
  if (sys) {
    sys.content = `${sys.content || ""}\n\n${instrucciones}`;
  } else {
    copia.unshift({ role: "system", content: instrucciones });
  }
  return copia;
}

function estimarTokensTexto(texto) {
  const s = String(texto || "");
  if (!s) return 0;
  return Math.ceil(s.length / 3.8);
}

function estimarTokensMensajes(mensajes) {
  let total = 0;
  for (const m of mensajes || []) {
    total += 6;
    if (typeof m.content === "string") total += estimarTokensTexto(m.content);
    if (Array.isArray(m.tool_calls)) total += estimarTokensTexto(JSON.stringify(m.tool_calls));
  }
  return total;
}

class ClienteMatickIA {
  constructor(apiBase, apiKey = "matick-local", opciones = {}) {
    this.apiBase = String(apiBase || "http://127.0.0.1:8787/v1").replace(/\/+$/, "");
    this.apiKey = String(apiKey || "matick-local");
    this.depurar = opciones.depurar || (() => {});
  }

  _cabeceras(extra = {}) {
    return {
      Authorization: `Bearer ${this.apiKey}`,
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "X-Matick-Cliente": "matick-code-cli/2.0",
      ...extra,
    };
  }

  async salud() {
    const baseRaiz = this.apiBase.replace(/\/v1$/, "");
    for (const url of [`${baseRaiz}/health`, `${this.apiBase}/models`]) {
      try {
        const ac = new AbortController();
        const t = setTimeout(() => ac.abort(), 3000);
        const r = await fetch(url, { headers: this._cabeceras(), signal: ac.signal });
        clearTimeout(t);
        if (r.ok || r.status === 401) {
          return { conectado: r.ok, estadoHttp: r.status, url };
        }
      } catch {
        // intentar siguiente
      }
    }
    return { conectado: false, estadoHttp: 0, url: this.apiBase };
  }

  async listarModelos() {
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), 8000);
    try {
      const resp = await fetch(`${this.apiBase}/models`, {
        method: "GET",
        headers: this._cabeceras(),
        signal: ac.signal,
      });
      const texto = await resp.text();
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status} desde Matick Studio LM: ${texto.slice(0, 300)}`);
      }
      const data = JSON.parse(texto);
      const items = Array.isArray(data.data) ? data.data : (Array.isArray(data.models) ? data.models : []);
      const modelos = [];
      for (const item of items) {
        if (!item || typeof item !== "object") continue;
        const id = item.id || item.key || item.name;
        const esEmbedding = item.type === "embedding" || item.chat_supported === false || item.borrador === true || /embed/i.test(String(id || ""));
        const instancias = Array.isArray(item.loaded_instances) ? item.loaded_instances : [];
        if (typeof id === "string" && id.trim() && !modelos.some((m) => m.id === id)) {
          modelos.push({
            id: id.trim(),
            nombre: item.name || item.display_name || id.trim(),
            contexto: Number(instancias[0]?.config?.context_length || item.context_length || item.max_context || 0) || 0,
            cargado: Boolean(item.loaded || item.active || instancias.length > 0),
            aptoChat: !esEmbedding,
            tamanoBytes: Number(item.size_bytes || 0) || 0,
          });
        }
      }
      return modelos;
    } catch (err) {
      if (err.name === "AbortError") {
        throw new Error(`Tiempo de espera agotado conectando a ${this.apiBase}/models`);
      }
      throw err;
    } finally {
      clearTimeout(t);
    }
  }

  async cargarModelo(modeloId) {
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), 180000);
    try {
      const resp = await fetch(`${this.apiBase}/models/load`, {
        method: "POST",
        headers: this._cabeceras(),
        body: JSON.stringify({ model: modeloId, security_approval: true }),
        signal: ac.signal,
      });
      const txt = await resp.text();
      if (!resp.ok) {
        throw new Error(`No se pudo cargar ${modeloId} (HTTP ${resp.status}): ${txt.slice(0, 260)}`);
      }
      return parsearJsonReparado(txt) || { ok: true, model: modeloId };
    } finally {
      clearTimeout(t);
    }
  }

  elegirMejorModeloCodigo(modelos) {
    const aptos = (modelos || []).filter((m) => m && m.aptoChat !== false);
    if (!aptos.length) return (modelos || [])[0] || null;
    const yaCargado = aptos.find((m) => m.cargado);
    if (yaCargado) return yaCargado;
    const puntaje = (m) => {
      const n = `${m.id} ${m.nombre}`.toLowerCase();
      if (/qwen3\.5-9b/.test(n)) return 100;
      if (/qwen3\.6|qwen3-coder|deepseek-r1.*8b/.test(n)) return 95;
      if (/qwen3\.5-4b/.test(n)) return 90;
      if (/gemma-4-12b|gemma-4-e4b/.test(n)) return 82;
      if (/qwen/.test(n)) return 75;
      if (/gemma/.test(n)) return 65;
      return 50;
    };
    return [...aptos].sort((a, b) => puntaje(b) - puntaje(a))[0];
  }

  async buscarRag(consulta, coleccion = null) {
    const body = { query: String(consulta || "").slice(0, 2900) };
    if (coleccion) body.collection = coleccion;
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), 12000);
    try {
      const resp = await fetch(`${this.apiBase}/rags/search`, {
        method: "POST",
        headers: this._cabeceras(),
        body: JSON.stringify(body),
        signal: ac.signal,
      });
      const txt = await resp.text();
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}: ${txt.slice(0, 250)}`);
      }
      const json = JSON.parse(txt);
      return Array.isArray(json.results) ? json.results : [];
    } finally {
      clearTimeout(t);
    }
  }

  async chatFlujo({
    modelo,
    modelosRespaldo = [],
    mensajes,
    herramientas = null,
    temperatura = 0.2,
    maxTokens = 4096,
    esfuerzo = "medio",
    alToken = null,
    signal = null,
  }) {
    const listaModelos = [modelo, ...modelosRespaldo].filter(Boolean);
    let ultimoError = null;

    for (let idx = 0; idx < listaModelos.length; idx++) {
      const m = listaModelos[idx];
      try {
        return await this._intentarChat({
          modelo: m,
          mensajes,
          herramientas,
          temperatura,
          maxTokens,
          esfuerzo,
          alToken,
          signal,
          permitirFallbackXml: Boolean(herramientas && herramientas.length),
        });
      } catch (err) {
        if (err.name === "AbortError" || (signal && signal.aborted)) throw err;
        ultimoError = err;
        this.depurar("api", `Falló modelo ${m}: ${err.message}`);
        if (idx + 1 < listaModelos.length) {
          this.depurar("api", `Intentando modelo de respaldo: ${listaModelos[idx + 1]}`);
        }
      }
    }
    throw ultimoError || new Error("No hay ningún modelo configurado para consultar.");
  }

  async _intentarChat({
    modelo,
    mensajes,
    herramientas,
    temperatura,
    maxTokens,
    esfuerzo,
    alToken,
    signal,
    permitirFallbackXml,
  }) {
    const payload = {
      model: modelo,
      messages: mensajes,
      temperature: temperatura,
      max_tokens: maxTokens,
      stream: true,
      stream_options: { include_usage: true },
      matick_mode: "raw",
    };
    if (MAPA_ESFUERZO_API[esfuerzo]) {
      payload.reasoning_effort = MAPA_ESFUERZO_API[esfuerzo];
    }
    if (herramientas && herramientas.length > 0) {
      payload.tools = herramientas;
      payload.tool_choice = "auto";
    }

    const inicio = performance.now();
    this.depurar("api", `POST ${this.apiBase}/chat/completions modelo=${modelo} msgs=${mensajes.length} tools=${herramientas?.length || 0}`);

    const resp = await fetch(`${this.apiBase}/chat/completions`, {
      method: "POST",
      headers: this._cabeceras(),
      body: JSON.stringify(payload),
      signal,
    });

    if (!resp.ok) {
      const cuerpoErr = await resp.text().catch(() => "");
      if (permitirFallbackXml && [400, 404, 422].includes(resp.status) && pareceHerramientasNoSoportadas(cuerpoErr)) {
        this.depurar("api", "El backend rechazó tools nativas; reintentando con protocolo XML <tool_call>.");
        const mensajesXml = inyectarContratoXml(mensajes, herramientas);
        return this._intentarChat({
          modelo,
          mensajes: mensajesXml,
          herramientas: null,
          temperatura,
          maxTokens,
          esfuerzo,
          alToken,
          signal,
          permitirFallbackXml: false,
        });
      }
      throw new Error(`Error HTTP ${resp.status} desde Matick Studio LM: ${cuerpoErr.slice(0, 400)}`);
    }

    const contentType = String(resp.headers.get("content-type") || "").toLowerCase();
    // Si el servidor respondió JSON sin SSE (algunos backends en modo no-stream)
    if (contentType.includes("application/json")) {
      const json = await resp.json();
      const msg = json.choices?.[0]?.message || {};
      const texto = String(msg.content || "");
      const pensamiento = String(msg.reasoning_content || "");
      if (pensamiento && alToken) alToken(pensamiento, true);
      if (texto && alToken) alToken(texto, false);
      let toolCalls = Array.isArray(msg.tool_calls) ? msg.tool_calls : [];
      if (!toolCalls.length && texto) toolCalls = extraerLlamadasXml(texto);
      const duracionMs = Math.max(1, performance.now() - inicio);
      const uso = json.usage || {};
      const tokensSalida = Number(uso.completion_tokens) || estimarTokensTexto(texto + pensamiento);
      const tokensEntrada = Number(uso.prompt_tokens) || estimarTokensMensajes(mensajes);
      const tps = Number(json.stats?.tokens_per_second) || (tokensSalida / (duracionMs / 1000));
      return {
        modelo,
        texto,
        pensamiento,
        toolCalls,
        uso: {
          tokensEntrada,
          tokensSalida,
          tokensPorSegundo: Number(tps.toFixed(1)),
          duracionMs: Math.round(duracionMs),
          ttftMs: Math.round(duracionMs),
        },
      };
    }

    // Lectura de stream SSE
    const partesTexto = [];
    const partesPensamiento = [];
    const mapaTools = new Map();
    let tokensEntrada = 0;
    let tokensSalida = 0;
    let tpsReportado = 0;
    let ttftMs = 0;
    let chunksSalida = 0;

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    const procesarLinea = (linea) => {
      const limpia = linea.trim();
      if (!limpia || !limpia.startsWith("data:")) return;
      const dato = limpia.slice(5).trim();
      if (dato === "[DONE]") return;
      let chunk;
      try { chunk = JSON.parse(dato); } catch { return; }

      if (chunk.usage) {
        if (chunk.usage.prompt_tokens) tokensEntrada = Number(chunk.usage.prompt_tokens);
        if (chunk.usage.completion_tokens) tokensSalida = Number(chunk.usage.completion_tokens);
      }
      if (chunk.stats && chunk.stats.tokens_per_second) {
        tpsReportado = Number(chunk.stats.tokens_per_second);
      }
      if (chunk.timings && chunk.timings.predicted_per_second) {
        tpsReportado = Number(chunk.timings.predicted_per_second);
      }

      const choice = chunk.choices?.[0];
      if (!choice) return;
      const delta = choice.delta || {};

      if (delta.reasoning_content) {
        if (!ttftMs) ttftMs = Math.round(performance.now() - inicio);
        partesPensamiento.push(delta.reasoning_content);
        chunksSalida++;
        if (alToken) alToken(delta.reasoning_content, true);
      }
      if (delta.content) {
        if (!ttftMs) ttftMs = Math.round(performance.now() - inicio);
        partesTexto.push(delta.content);
        chunksSalida++;
        if (alToken) alToken(delta.content, false);
      }
      if (Array.isArray(delta.tool_calls)) {
        for (const tc of delta.tool_calls) {
          const idx = Number(tc.index ?? 0);
          if (!mapaTools.has(idx)) {
            mapaTools.set(idx, {
              id: tc.id || `llamada_${crypto.randomBytes(5).toString("hex")}`,
              type: "function",
              function: { name: "", arguments: "" },
            });
          }
          const entrada = mapaTools.get(idx);
          if (tc.id) entrada.id = tc.id;
          if (tc.function?.name) entrada.function.name += tc.function.name;
          if (tc.function?.arguments) entrada.function.arguments += tc.function.arguments;
        }
      }
    };

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let salto;
        while ((salto = buffer.indexOf("\n")) !== -1) {
          const linea = buffer.slice(0, salto);
          buffer = buffer.slice(salto + 1);
          procesarLinea(linea);
        }
      }
      if (buffer.trim()) procesarLinea(buffer);
    } finally {
      try { reader.releaseLock(); } catch { /* noop */ }
    }

    const texto = partesTexto.join("");
    const pensamiento = partesPensamiento.join("");
    let toolCalls = [...mapaTools.entries()].sort((a, b) => a[0] - b[0]).map(([, v]) => v);
    if (!toolCalls.length && texto) {
      toolCalls = extraerLlamadasXml(texto);
    }

    const duracionMs = Math.max(1, performance.now() - inicio);
    if (!tokensEntrada) tokensEntrada = estimarTokensMensajes(mensajes);
    if (!tokensSalida) tokensSalida = Math.max(chunksSalida, estimarTokensTexto(texto + pensamiento + JSON.stringify(toolCalls)));
    const tps = tpsReportado || (tokensSalida / Math.max(0.05, duracionMs / 1000));

    return {
      modelo,
      texto,
      pensamiento,
      toolCalls,
      uso: {
        tokensEntrada,
        tokensSalida,
        tokensPorSegundo: Number(tps.toFixed(1)),
        duracionMs: Math.round(duracionMs),
        ttftMs: ttftMs || Math.round(duracionMs),
      },
    };
  }
}

module.exports = {
  ClienteMatickIA,
  extraerLlamadasXml,
  estimarTokensTexto,
  estimarTokensMensajes,
};
