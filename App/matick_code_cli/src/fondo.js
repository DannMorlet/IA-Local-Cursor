"use strict";

const { spawn, spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { leerJsonSeguro, escribirJsonAtomico } = require("./configuracion");

class GestorFondo {
  constructor(casaUsuario) {
    this.dir = path.join(casaUsuario, "fondo");
    fs.mkdirSync(this.dir, { recursive: true });
  }

  _rutaMeta(id) { return path.join(this.dir, `${id}.json`); }
  _rutaLog(id) { return path.join(this.dir, `${id}.log`); }

  _estaVivo(pid) {
    if (!pid || pid <= 0) return false;
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  }

  lanzar({ argvHijo, cwd, nombre = "", sesionId = "" }) {
    const id = "bg-" + crypto.randomBytes(3).toString("hex");
    const logPath = this._rutaLog(id);
    const metaPath = this._rutaMeta(id);
    const outFd = fs.openSync(logPath, "a");

    // Detectar si corremos como SEA compilado o como script Node
    const esNodeScript = path.basename(process.execPath).toLowerCase() === "node.exe"
      && process.argv[1] && fs.existsSync(process.argv[1]);
    const cmd = process.execPath;
    const args = esNodeScript ? [process.argv[1], ...argvHijo] : [...argvHijo];

    const hijo = spawn(cmd, args, {
      cwd,
      detached: true,
      stdio: ["ignore", outFd, outFd],
      windowsHide: true,
      env: { ...process.env, MATICK_FONDO_ID: id },
    });
    hijo.unref();
    fs.closeSync(outFd);

    const meta = {
      id,
      pid: hijo.pid,
      nombre: nombre || id,
      sesion_id: sesionId || "",
      cwd: path.resolve(cwd),
      log: logPath,
      creado_en: new Date().toISOString(),
      args: argvHijo,
    };
    escribirJsonAtomico(metaPath, meta);
    return meta;
  }

  listar() {
    if (!fs.existsSync(this.dir)) return [];
    const filas = [];
    for (const f of fs.readdirSync(this.dir)) {
      if (!f.endsWith(".json")) continue;
      const meta = leerJsonSeguro(path.join(this.dir, f));
      if (!meta.id) continue;
      filas.push({
        ...meta,
        vivo: this._estaVivo(meta.pid),
      });
    }
    return filas.sort((a, b) => String(b.creado_en).localeCompare(String(a.creado_en)));
  }

  buscar(idONombre) {
    const q = String(idONombre || "").trim().toLowerCase();
    if (!q) return null;
    const todos = this.listar();
    return todos.find((x) => x.id.toLowerCase() === q)
      || todos.find((x) => x.id.toLowerCase().startsWith(q) || String(x.nombre || "").toLowerCase().includes(q))
      || null;
  }

  leerRegistros(idONombre, maxLineas = 80) {
    const item = this.buscar(idONombre);
    if (!item) return null;
    const log = item.log || this._rutaLog(item.id);
    if (!fs.existsSync(log)) return { item, texto: "(sin salida registrada aún)" };
    const lineas = fs.readFileSync(log, "utf8").split(/\r?\n/);
    return { item, texto: lineas.slice(-maxLineas).join("\n") };
  }

  detener(idONombre) {
    const item = this.buscar(idONombre);
    if (!item) return { ok: false, mensaje: `No se encontró ninguna sesión en segundo plano que coincida con «${idONombre}».` };
    if (!item.vivo) return { ok: true, mensaje: `La sesión ${item.id} ya había terminado.` };
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/T", "/F", "/PID", String(item.pid)], { windowsHide: true });
    } else {
      try { process.kill(item.pid, "SIGTERM"); } catch { /* noop */ }
    }
    return { ok: true, mensaje: `Sesión ${item.id} (PID ${item.pid}) detenida. Su historial en SQLite se conservó.` };
  }

  eliminar(idONombre) {
    const item = this.buscar(idONombre);
    if (!item) return { ok: false, mensaje: `No se encontró la sesión «${idONombre}».` };
    if (item.vivo) return { ok: false, mensaje: `La sesión ${item.id} sigue activa (PID ${item.pid}). Deténla primero con «matick-code detener ${item.id}».` };
    try { fs.unlinkSync(this._rutaMeta(item.id)); } catch { /* noop */ }
    try { fs.unlinkSync(this._rutaLog(item.id)); } catch { /* noop */ }
    return { ok: true, mensaje: `Registro de segundo plano ${item.id} eliminado.` };
  }
}

module.exports = { GestorFondo };
