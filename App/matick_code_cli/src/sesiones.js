"use strict";

const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { DatabaseSync } = require("node:sqlite");

class AlmacenSesiones {
  constructor(casaUsuario) {
    this.casaUsuario = casaUsuario;
    this.dbPath = path.join(casaUsuario, "sesiones.sqlite3");
    fs.mkdirSync(casaUsuario, { recursive: true });
    this.db = new DatabaseSync(this.dbPath);
    this._migrar();
  }

  _migrar() {
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      CREATE TABLE IF NOT EXISTS sesiones (
        id TEXT PRIMARY KEY,
        nombre TEXT NOT NULL DEFAULT '',
        cwd TEXT NOT NULL,
        modelo TEXT NOT NULL DEFAULT '',
        modo TEXT NOT NULL DEFAULT 'manual',
        esfuerzo TEXT NOT NULL DEFAULT 'medio',
        mensajes_json TEXT NOT NULL DEFAULT '[]',
        tokens_entrada INTEGER NOT NULL DEFAULT 0,
        tokens_salida INTEGER NOT NULL DEFAULT 0,
        turnos INTEGER NOT NULL DEFAULT 0,
        creada_en TEXT NOT NULL,
        actualizada_en TEXT NOT NULL
      );
      CREATE INDEX IF NOT EXISTS idx_sesiones_cwd ON sesiones(cwd, actualizada_en DESC);

      CREATE TABLE IF NOT EXISTS puntos_control (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sesion_id TEXT NOT NULL,
        turno INTEGER NOT NULL,
        ruta TEXT NOT NULL,
        existia INTEGER NOT NULL,
        contenido_previo TEXT,
        creado_en TEXT NOT NULL
      );
      CREATE INDEX IF NOT EXISTS idx_pc_sesion ON puntos_control(sesion_id, turno DESC);
    `);
  }

  generarId() {
    return "mc-" + crypto.randomBytes(4).toString("hex");
  }

  crear({ id, nombre = "", cwd, modelo = "", modo = "manual", esfuerzo = "medio", mensajes = [] }) {
    const sid = id || this.generarId();
    const ahora = new Date().toISOString();
    const stmt = this.db.prepare(`
      INSERT OR REPLACE INTO sesiones
        (id, nombre, cwd, modelo, modo, esfuerzo, mensajes_json, tokens_entrada, tokens_salida, turnos, creada_en, actualizada_en)
      VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?)
    `);
    stmt.run(sid, nombre, path.resolve(cwd), modelo, modo, esfuerzo, JSON.stringify(mensajes), ahora, ahora);
    return sid;
  }

  guardar({ id, nombre, cwd, modelo, modo, esfuerzo, mensajes, tokensEntrada = 0, tokensSalida = 0, turnos = 0 }) {
    const ahora = new Date().toISOString();
    const existe = this.db.prepare("SELECT id FROM sesiones WHERE id = ?").get(id);
    if (!existe) {
      this.crear({ id, nombre: nombre || "", cwd, modelo, modo, esfuerzo, mensajes });
    }
    const stmt = this.db.prepare(`
      UPDATE sesiones
      SET nombre = ?, cwd = ?, modelo = ?, modo = ?, esfuerzo = ?,
          mensajes_json = ?, tokens_entrada = ?, tokens_salida = ?, turnos = ?, actualizada_en = ?
      WHERE id = ?
    `);
    stmt.run(
      nombre || "",
      path.resolve(cwd),
      modelo || "",
      modo || "manual",
      esfuerzo || "medio",
      JSON.stringify(mensajes || []),
      Math.max(0, Math.round(tokensEntrada)),
      Math.max(0, Math.round(tokensSalida)),
      Math.max(0, Math.round(turnos)),
      ahora,
      id
    );
  }

  obtener(idONombre) {
    const q = String(idONombre || "").trim();
    if (!q) return null;
    let row = this.db.prepare("SELECT * FROM sesiones WHERE id = ?").get(q);
    if (!row) {
      row = this.db.prepare("SELECT * FROM sesiones WHERE id LIKE ? OR nombre LIKE ? ORDER BY actualizada_en DESC LIMIT 1")
        .get(`${q}%`, `%${q}%`);
    }
    return row ? this._hidratar(row) : null;
  }

  ultimaDeCarpeta(cwd) {
    const row = this.db.prepare("SELECT * FROM sesiones WHERE LOWER(cwd) = LOWER(?) ORDER BY actualizada_en DESC LIMIT 1")
      .get(path.resolve(cwd));
    return row ? this._hidratar(row) : null;
  }

  listar({ cwd = null, limite = 25, filtro = "" } = {}) {
    let sql = "SELECT id, nombre, cwd, modelo, modo, esfuerzo, tokens_entrada, tokens_salida, turnos, creada_en, actualizada_en FROM sesiones";
    const params = [];
    const conds = [];
    if (cwd) {
      conds.push("LOWER(cwd) = LOWER(?)");
      params.push(path.resolve(cwd));
    }
    if (filtro) {
      conds.push("(id LIKE ? OR nombre LIKE ? OR cwd LIKE ?)");
      params.push(`%${filtro}%`, `%${filtro}%`, `%${filtro}%`);
    }
    if (conds.length) sql += " WHERE " + conds.join(" AND ");
    sql += " ORDER BY actualizada_en DESC LIMIT ?";
    params.push(limite);
    return this.db.prepare(sql).all(...params);
  }

  eliminar(id) {
    this.db.prepare("DELETE FROM puntos_control WHERE sesion_id = ?").run(id);
    const info = this.db.prepare("DELETE FROM sesiones WHERE id = ?").run(id);
    return info.changes > 0;
  }

  limpiarProyecto(cwd) {
    const norm = path.resolve(cwd);
    const ids = this.db.prepare("SELECT id FROM sesiones WHERE LOWER(cwd) = LOWER(?)").all(norm).map((r) => r.id);
    for (const id of ids) {
      this.db.prepare("DELETE FROM puntos_control WHERE sesion_id = ?").run(id);
    }
    const info = this.db.prepare("DELETE FROM sesiones WHERE LOWER(cwd) = LOWER(?)").run(norm);
    return info.changes;
  }

  registrarPuntoControl(sesionId, turno, rutaAbs) {
    if (!sesionId) return;
    const abs = path.resolve(rutaAbs);
    const existia = fs.existsSync(abs) && fs.statSync(abs).isFile();
    let contenido = null;
    if (existia) {
      const stat = fs.statSync(abs);
      if (stat.size <= 2 * 1024 * 1024) {
        contenido = fs.readFileSync(abs, "utf8");
      }
    }
    this.db.prepare(`
      INSERT INTO puntos_control (sesion_id, turno, ruta, existia, contenido_previo, creado_en)
      VALUES (?, ?, ?, ?, ?, ?)
    `).run(sesionId, turno, abs, existia ? 1 : 0, contenido, new Date().toISOString());
  }

  listarPuntosControl(sesionId) {
    return this.db.prepare(`
      SELECT id, turno, ruta, existia, creado_en
      FROM puntos_control WHERE sesion_id = ? ORDER BY id DESC LIMIT 40
    `).all(sesionId);
  }

  deshacerUltimoTurno(sesionId, hastaTurno = null) {
    const ultimo = this.db.prepare("SELECT MAX(turno) AS t FROM puntos_control WHERE sesion_id = ?").get(sesionId);
    if (!ultimo || ultimo.t === null || ultimo.t === undefined) {
      return { restaurados: [], mensaje: "No hay cambios registrados para deshacer en esta sesión." };
    }
    const objetivo = hastaTurno !== null ? Math.max(0, Number(hastaTurno)) : ultimo.t;
    const filas = this.db.prepare(`
      SELECT * FROM puntos_control WHERE sesion_id = ? AND turno >= ? ORDER BY id DESC
    `).all(sesionId, objetivo);

    const restaurados = [];
    for (const f of filas) {
      try {
        if (f.existia) {
          if (f.contenido_previo !== null) {
            fs.mkdirSync(path.dirname(f.ruta), { recursive: true });
            fs.writeFileSync(f.ruta, f.contenido_previo, "utf8");
            restaurados.push(`Restaurado: ${f.ruta}`);
          }
        } else if (fs.existsSync(f.ruta)) {
          fs.unlinkSync(f.ruta);
          restaurados.push(`Eliminado (archivo recién creado): ${f.ruta}`);
        }
      } catch (err) {
        restaurados.push(`Error restaurando ${f.ruta}: ${err.message}`);
      }
    }
    this.db.prepare("DELETE FROM puntos_control WHERE sesion_id = ? AND turno >= ?").run(sesionId, objetivo);
    return { turno: objetivo, restaurados };
  }

  exportarMarkdown(sesion) {
    const lineas = [
      `# Sesión de Matick Code: ${sesion.nombre || sesion.id}`,
      "",
      `- **ID:** \`${sesion.id}\``,
      `- **Carpeta:** \`${sesion.cwd}\``,
      `- **Modelo:** \`${sesion.modelo}\``,
      `- **Modo:** ${sesion.modo} · **Esfuerzo:** ${sesion.esfuerzo}`,
      `- **Tokens:** ${sesion.tokens_entrada} entrada / ${sesion.tokens_salida} salida`,
      `- **Creada:** ${sesion.creada_en}`,
      `- **Actualizada:** ${sesion.actualizada_en}`,
      "",
      "---",
      "",
    ];
    for (const msg of sesion.mensajes || []) {
      if (msg.role === "system") continue;
      if (msg.role === "user") {
        lineas.push(`## Morlet\n\n${msg.content || ""}\n`);
      } else if (msg.role === "assistant") {
        lineas.push(`## Matick Code\n\n${msg.content || ""}\n`);
        if (Array.isArray(msg.tool_calls) && msg.tool_calls.length) {
          for (const tc of msg.tool_calls) {
            lineas.push(`> Herramienta: \`${tc.function?.name}\`(\`${String(tc.function?.arguments || "").slice(0, 200)}\`)\n`);
          }
        }
      } else if (msg.role === "tool") {
        lineas.push(`<details><summary>Resultado de herramienta</summary>\n\n\`\`\`\n${String(msg.content || "").slice(0, 2000)}\n\`\`\`\n</details>\n`);
      }
    }
    return lineas.join("\n");
  }

  _hidratar(row) {
    let mensajes = [];
    try { mensajes = JSON.parse(row.mensajes_json || "[]"); } catch { mensajes = []; }
    return {
      id: row.id,
      nombre: row.nombre,
      cwd: row.cwd,
      modelo: row.modelo,
      modo: row.modo,
      esfuerzo: row.esfuerzo,
      mensajes,
      tokens_entrada: row.tokens_entrada,
      tokens_salida: row.tokens_salida,
      turnos: row.turnos,
      creada_en: row.creada_en,
      actualizada_en: row.actualizada_en,
    };
  }

  cerrar() {
    try { this.db.close(); } catch { /* noop */ }
  }
}

module.exports = { AlmacenSesiones };
