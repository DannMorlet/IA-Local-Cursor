"use strict";

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { leerJsonSeguro, escribirJsonAtomico } = require("./configuracion");

function expandirVars(valor, raizMatick) {
  if (typeof valor !== "string") return valor;
  return valor
    .replace(/\$\{MATICK_ROOT\}/g, raizMatick)
    .replace(/%MATICK_ROOT%/gi, raizMatick);
}

class ClienteMcpStdio {
  constructor(nombre, def, raizMatick, depurar) {
    this.nombre = nombre;
    this.def = def;
    this.raizMatick = raizMatick;
    this.depurar = depurar;
    this.proc = null;
    this.nextId = 1;
    this.pendientes = new Map();
    this.buffer = Buffer.alloc(0);
    this.herramientas = [];
    this.conectado = false;
    this.usaContentLength = false;
  }

  async conectar(timeoutMs = 8000) {
    const cmd = expandirVars(this.def.command || this.def.comando, this.raizMatick);
    const args = (this.def.args || this.def.argumentos || []).map((a) => expandirVars(String(a), this.raizMatick));
    const cwd = this.def.cwd ? expandirVars(this.def.cwd, this.raizMatick) : process.cwd();
    const env = { ...process.env, MATICK_ROOT: this.raizMatick, ...(this.def.env || {}) };

    this.proc = spawn(cmd, args, { cwd, env, stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    this.proc.stdout.on("data", (chunk) => this._alRecibir(chunk));
    this.proc.stderr.on("data", (chunk) => {
      this.depurar("mcp", `[${this.nombre} stderr] ${chunk.toString("utf8").trim().slice(0, 200)}`);
    });
    this.proc.on("exit", (code) => {
      this.conectado = false;
      for (const [, p] of this.pendientes) {
        p.reject(new Error(`Servidor MCP ${this.nombre} terminó (código ${code}).`));
      }
      this.pendientes.clear();
    });

    await this.solicitar("initialize", {
      protocolVersion: "2024-11-05",
      capabilities: {},
      clientInfo: { name: "matick-code", version: "2.0.0" },
    }, timeoutMs);
    this._enviar({ jsonrpc: "2.0", method: "notifications/initialized" });
    const lista = await this.solicitar("tools/list", {}, timeoutMs);
    this.herramientas = Array.isArray(lista?.tools) ? lista.tools : [];
    this.conectado = true;
    return this.herramientas;
  }

  _enviar(obj) {
    if (!this.proc || !this.proc.stdin.writable) return;
    const json = JSON.stringify(obj);
    if (this.usaContentLength) {
      const payload = `Content-Length: ${Buffer.byteLength(json, "utf8")}\r\n\r\n${json}`;
      this.proc.stdin.write(payload, "utf8");
    } else {
      this.proc.stdin.write(json + "\n", "utf8");
    }
  }

  _alRecibir(chunk) {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    while (this.buffer.length > 0) {
      const txt = this.buffer.toString("utf8");
      if (txt.startsWith("Content-Length:")) {
        this.usaContentLength = true;
        const sep = this.buffer.indexOf("\r\n\r\n");
        if (sep < 0) return;
        const header = this.buffer.slice(0, sep).toString("utf8");
        const m = header.match(/Content-Length:\s*(\d+)/i);
        const len = m ? Number(m[1]) : 0;
        const inicio = sep + 4;
        if (this.buffer.length < inicio + len) return;
        const cuerpo = this.buffer.slice(inicio, inicio + len).toString("utf8");
        this.buffer = this.buffer.slice(inicio + len);
        this._procesarJson(cuerpo);
      } else {
        const nl = this.buffer.indexOf("\n");
        if (nl < 0) return;
        const linea = this.buffer.slice(0, nl).toString("utf8").trim();
        this.buffer = this.buffer.slice(nl + 1);
        if (linea) this._procesarJson(linea);
      }
    }
  }

  _procesarJson(cadena) {
    let msg;
    try { msg = JSON.parse(cadena); } catch { return; }
    if (msg.id !== undefined && this.pendientes.has(msg.id)) {
      const p = this.pendientes.get(msg.id);
      this.pendientes.delete(msg.id);
      if (msg.error) p.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
      else p.resolve(msg.result);
    }
  }

  solicitar(method, params, timeoutMs = 15000) {
    return new Promise((resolve, reject) => {
      const id = this.nextId++;
      const timer = setTimeout(() => {
        if (this.pendientes.has(id)) {
          this.pendientes.delete(id);
          reject(new Error(`Tiempo de espera agotado en MCP ${this.nombre}:${method}`));
        }
      }, timeoutMs);
      this.pendientes.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      this._enviar({ jsonrpc: "2.0", id, method, params });
    });
  }

  async llamarHerramienta(nombreTool, args) {
    const res = await this.solicitar("tools/call", { name: nombreTool, arguments: args || {} }, 60000);
    if (Array.isArray(res?.content)) {
      return res.content.map((c) => (c.type === "text" ? c.text : JSON.stringify(c))).join("\n");
    }
    return typeof res === "string" ? res : JSON.stringify(res, null, 2);
  }

  cerrar() {
    if (this.proc) {
      try { this.proc.kill(); } catch { /* noop */ }
      this.proc = null;
    }
    this.conectado = false;
  }
}

class ClienteMcpHttp {
  constructor(nombre, def, depurar) {
    this.nombre = nombre;
    this.url = def.url;
    this.headers = def.headers || {};
    this.depurar = depurar;
    this.herramientas = [];
    this.conectado = false;
    this.nextId = 1;
  }

  async _rpc(method, params, timeoutMs = 15000) {
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), timeoutMs);
    try {
      const r = await fetch(this.url, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", ...this.headers },
        body: JSON.stringify({ jsonrpc: "2.0", id: this.nextId++, method, params }),
        signal: ac.signal,
      });
      const data = await r.json();
      if (data.error) throw new Error(data.error.message || JSON.stringify(data.error));
      return data.result;
    } finally {
      clearTimeout(t);
    }
  }

  async conectar(timeoutMs = 8000) {
    await this._rpc("initialize", {
      protocolVersion: "2024-11-05",
      capabilities: {},
      clientInfo: { name: "matick-code", version: "2.0.0" },
    }, timeoutMs);
    const lista = await this._rpc("tools/list", {}, timeoutMs);
    this.herramientas = Array.isArray(lista?.tools) ? lista.tools : [];
    this.conectado = true;
    return this.herramientas;
  }

  async llamarHerramienta(nombreTool, args) {
    const res = await this._rpc("tools/call", { name: nombreTool, arguments: args || {} }, 60000);
    if (Array.isArray(res?.content)) {
      return res.content.map((c) => (c.type === "text" ? c.text : JSON.stringify(c))).join("\n");
    }
    return typeof res === "string" ? res : JSON.stringify(res, null, 2);
  }

  cerrar() {
    this.conectado = false;
  }
}

class GestorMcp {
  constructor(cfg, cwd, opciones = {}) {
    this.cfg = cfg;
    this.cwd = cwd;
    this.estricto = Boolean(opciones.estricto);
    this.extraConfigs = opciones.extraConfigs || [];
    this.depurar = opciones.depurar || (() => {});
    this.clientes = new Map();
    this.definiciones = this._descubrir();
  }

  _descubrir() {
    const defs = {};
    const agregarMapa = (mapa, origen) => {
      if (!mapa || typeof mapa !== "object") return;
      for (const [nombre, def] of Object.entries(mapa)) {
        if (!def || typeof def !== "object") continue;
        defs[nombre] = { ...def, _origen: origen };
      }
    };

    if (!this.estricto) {
      const deMatick = leerJsonSeguro(this.cfg.runtimes.mcpMatick);
      agregarMapa(deMatick.mcpServers || deMatick.servidores, "Matick Studio LM");
      const deUsuario = leerJsonSeguro(path.join(this.cfg.casa_usuario, "mcp.json"));
      agregarMapa(deUsuario.mcpServers || deUsuario.servidores, "Usuario");
      const deProyecto = leerJsonSeguro(path.join(this.cwd, ".matick", "mcp.json"));
      agregarMapa(deProyecto.mcpServers || deProyecto.servidores, "Proyecto");
      agregarMapa(this.cfg.mcp_servidores, "Configuración");
    }

    for (const extra of this.extraConfigs) {
      const s = String(extra || "").trim();
      let j = {};
      if (s.startsWith("{")) {
        try { j = JSON.parse(s); } catch { j = {}; }
      } else if (fs.existsSync(s)) {
        j = leerJsonSeguro(s);
      }
      agregarMapa(j.mcpServers || j.servidores || j, "CLI --mcp");
    }
    return defs;
  }

  listarDefiniciones() {
    return Object.entries(this.definiciones).map(([nombre, def]) => ({
      nombre,
      tipo: def.url ? "http" : "stdio",
      habilitado: !def.disabled && def.habilitado !== false,
      conectado: Boolean(this.clientes.get(nombre)?.conectado),
      herramientas: this.clientes.get(nombre)?.herramientas?.length || 0,
      origen: def._origen || "desconocido",
      destino: def.url || def.command || def.comando || "",
    }));
  }

  async conectarActivos() {
    const resultados = [];
    for (const [nombre, def] of Object.entries(this.definiciones)) {
      if (def.disabled || def.habilitado === false) continue;
      if (this.clientes.has(nombre)) continue;
      try {
        const cliente = def.url
          ? new ClienteMcpHttp(nombre, def, this.depurar)
          : new ClienteMcpStdio(nombre, def, this.cfg.raiz_matick, this.depurar);
        const tools = await cliente.conectar(7000);
        this.clientes.set(nombre, cliente);
        resultados.push({ nombre, ok: true, herramientas: tools.length });
      } catch (err) {
        this.depurar("mcp", `No se pudo conectar MCP ${nombre}: ${err.message}`);
        resultados.push({ nombre, ok: false, error: err.message });
      }
    }
    return resultados;
  }

  esquemasOpenAI() {
    const out = [];
    for (const [servidor, cliente] of this.clientes.entries()) {
      if (!cliente.conectado) continue;
      for (const t of cliente.herramientas) {
        const nombreSeguro = `mcp__${servidor.replace(/[^a-zA-Z0-9_-]/g, "_")}__${String(t.name).replace(/[^a-zA-Z0-9_-]/g, "_")}`;
        out.push({
          type: "function",
          function: {
            name: nombreSeguro,
            description: `[MCP ${servidor}] ${t.description || t.name}`,
            parameters: t.inputSchema || { type: "object", properties: {} },
          },
          _mcpServidor: servidor,
          _mcpTool: t.name,
        });
      }
    }
    return out;
  }

  async ejecutarHerramientaMcp(nombreCompleto, args) {
    const m = String(nombreCompleto).match(/^mcp__([^_]+(?:_[^_]+)*)__(.+)$/);
    for (const [servidor, cliente] of this.clientes.entries()) {
      const prefijo = `mcp__${servidor.replace(/[^a-zA-Z0-9_-]/g, "_")}__`;
      if (nombreCompleto.startsWith(prefijo)) {
        const toolSlug = nombreCompleto.slice(prefijo.length);
        const real = cliente.herramientas.find((t) => String(t.name).replace(/[^a-zA-Z0-9_-]/g, "_") === toolSlug);
        return await cliente.llamarHerramienta(real ? real.name : toolSlug, args);
      }
    }
    if (!m) throw new Error(`Herramienta MCP no reconocida: ${nombreCompleto}`);
    throw new Error(`Servidor MCP no conectado para ${nombreCompleto}`);
  }

  agregarServidorUsuario(nombre, definicion) {
    const ruta = path.join(this.cfg.casa_usuario, "mcp.json");
    const actual = leerJsonSeguro(ruta);
    if (!actual.mcpServers || typeof actual.mcpServers !== "object") actual.mcpServers = {};
    actual.mcpServers[nombre] = definicion;
    escribirJsonAtomico(ruta, actual);
    this.definiciones[nombre] = { ...definicion, _origen: "Usuario" };
    return ruta;
  }

  quitarServidorUsuario(nombre) {
    const ruta = path.join(this.cfg.casa_usuario, "mcp.json");
    const actual = leerJsonSeguro(ruta);
    if (actual.mcpServers && actual.mcpServers[nombre]) {
      delete actual.mcpServers[nombre];
      escribirJsonAtomico(ruta, actual);
      delete this.definiciones[nombre];
      return true;
    }
    return false;
  }

  cerrarTodos() {
    for (const cliente of this.clientes.values()) cliente.cerrar();
    this.clientes.clear();
  }
}

module.exports = { GestorMcp };
