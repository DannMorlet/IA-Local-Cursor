"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { leerJsonSeguro } = require("./configuracion");

function parsearFrontmatter(texto) {
  if (!texto.startsWith("---")) return { campos: {}, cuerpo: texto };
  const fin = texto.indexOf("\n---", 3);
  if (fin < 0) return { campos: {}, cuerpo: texto };
  const bloque = texto.slice(3, fin);
  const cuerpo = texto.slice(fin + 4).trim();
  const campos = {};
  let clave = null;
  for (const linea of bloque.split(/\r?\n/)) {
    if (!linea.trim()) continue;
    const m = linea.match(/^([A-Za-z_][\w-]*)\s*:\s*(.*)$/);
    if (m) {
      clave = m[1];
      let val = m[2].trim();
      if (val === ">" || val === "|" || val === ">-" || val === "|-") val = "";
      else val = val.replace(/^["']|["']$/g, "");
      campos[clave] = val;
    } else if (clave && /^\s+/.test(linea)) {
      campos[clave] = `${campos[clave]} ${linea.trim()}`.trim();
    }
  }
  return { campos, cuerpo };
}

function recorrerHabilidades(baseDir, origen, profMax = 2, salida = [], prof = 0) {
  if (!baseDir || !fs.existsSync(baseDir) || prof > profMax) return salida;
  let entradas;
  try {
    entradas = fs.readdirSync(baseDir, { withFileTypes: true });
  } catch {
    return salida;
  }
  for (const ent of entradas) {
    const nombreLower = ent.name.toLowerCase();
    if (["_original", "backups", "backup", ".git", "node_modules"].includes(nombreLower)) continue;
    const ruta = path.join(baseDir, ent.name);
    if (ent.isFile() && ent.name === "SKILL.md") {
      salida.push({ origen, ruta });
    } else if (ent.isDirectory()) {
      recorrerHabilidades(ruta, origen, profMax, salida, prof + 1);
    }
  }
  return salida;
}

class GestorHabilidades {
  constructor(cfg, cwd, carpetasExtra = []) {
    this.cfg = cfg;
    this.cwd = cwd;
    this.carpetasExtra = carpetasExtra;
  }

  desactivadasMatick() {
    const j = leerJsonSeguro(this.cfg.runtimes.habilidadesConfig);
    return new Set(Array.isArray(j.desactivadas) ? j.desactivadas : []);
  }

  listar() {
    const desact = this.desactivadasMatick();
    const bases = [
      { origen: "Proyecto", dir: path.join(this.cwd, ".matick", "habilidades"), prof: 2 },
      { origen: "Usuario", dir: path.join(this.cfg.casa_usuario, "habilidades"), prof: 2 },
      { origen: "Matick", dir: this.cfg.runtimes.skillsActivas, prof: 2 },
      { origen: "Habilidades", dir: this.cfg.runtimes.habilidadesExtra, prof: 3 },
      ...this.carpetasExtra.map((d) => ({ origen: "Extra", dir: path.resolve(d), prof: 2 })),
    ];

    const vistos = new Map();
    for (const b of bases) {
      const hallados = recorrerHabilidades(b.dir, b.origen, b.prof);
      for (const h of hallados) {
        try {
          const txt = fs.readFileSync(h.ruta, "utf8");
          const { campos } = parsearFrontmatter(txt);
          const nombre = (campos.nombre || campos.name || path.basename(path.dirname(h.ruta))).trim();
          const descripcion = (campos.descripcion || campos.description || "").trim().slice(0, 350);
          if (!nombre || desact.has(nombre)) continue;
          if (!vistos.has(nombre)) {
            vistos.set(nombre, {
              nombre,
              descripcion,
              origen: h.origen,
              ruta: h.ruta,
            });
          }
        } catch {
          // saltar habilidad ilegible
        }
      }
    }
    const prioridad = { Proyecto: 0, Usuario: 1, Matick: 2, Extra: 3, Habilidades: 4 };
    return [...vistos.values()].sort((a, b) => {
      const pa = prioridad[a.origen] ?? 9;
      const pb = prioridad[b.origen] ?? 9;
      if (pa !== pb) return pa - pb;
      return a.nombre.localeCompare(b.nombre, "es");
    });
  }

  leer(nombre) {
    const todas = this.listar();
    const q = String(nombre || "").trim().toLowerCase();
    const encontrada = todas.find((h) => h.nombre.toLowerCase() === q)
      || todas.find((h) => h.nombre.toLowerCase().includes(q));
    if (!encontrada) return null;
    const contenido = fs.readFileSync(encontrada.ruta, "utf8").slice(0, 24000);
    return { ...encontrada, contenido };
  }
}

class GestorMemoria {
  constructor(cfg, cwd) {
    this.cfg = cfg;
    this.cwd = cwd;
    this.carpetaProyecto = path.join(cwd, ".matick", "memoria");
    this.carpetaUsuario = path.join(cfg.casa_usuario, "memoria");
  }

  cargarInstruccionesProyecto() {
    const bloques = [];
    const candidatos = [
      { etiqueta: "Global (~/.matick-code/MATICK.md)", ruta: path.join(this.cfg.casa_usuario, "MATICK.md") },
      { etiqueta: "Proyecto (MATICK.md)", ruta: path.join(this.cwd, "MATICK.md") },
      { etiqueta: "Proyecto (.matick/MATICK.md)", ruta: path.join(this.cwd, ".matick", "MATICK.md") },
      { etiqueta: "Proyecto (CLAUDE.md)", ruta: path.join(this.cwd, "CLAUDE.md") },
    ];
    for (const c of candidatos) {
      if (fs.existsSync(c.ruta)) {
        try {
          const txt = fs.readFileSync(c.ruta, "utf8").trim().slice(0, 5000);
          if (txt) bloques.push(`### ${c.etiqueta}\n${txt}`);
        } catch {
          // ignorar
        }
      }
    }
    // Incluir resumen de notas de memoria del proyecto
    const notas = this.listar();
    if (notas.length) {
      const resumen = notas.slice(0, 8).map((n) => `- ${n.nombre}: ${n.resumen}`).join("\n");
      bloques.push(`### Notas de memoria del proyecto (.matick/memoria)\n${resumen}`);
    }
    return bloques.join("\n\n");
  }

  listar(ambito = "proyecto") {
    const dir = ambito === "usuario" ? this.carpetaUsuario : this.carpetaProyecto;
    if (!fs.existsSync(dir)) return [];
    const out = [];
    for (const f of fs.readdirSync(dir)) {
      if (!f.endsWith(".md") && !f.endsWith(".txt")) continue;
      const ruta = path.join(dir, f);
      try {
        const txt = fs.readFileSync(ruta, "utf8").trim();
        const primera = txt.split(/\r?\n/).find((l) => l.trim()) || "";
        out.push({ nombre: f.replace(/\.(md|txt)$/, ""), archivo: f, ruta, resumen: primera.slice(0, 140), bytes: txt.length });
      } catch { /* noop */ }
    }
    return out.sort((a, b) => a.nombre.localeCompare(b.nombre, "es"));
  }

  leer(nombre, ambito = "proyecto") {
    const dir = ambito === "usuario" ? this.carpetaUsuario : this.carpetaProyecto;
    const limpio = String(nombre || "").replace(/[^a-zA-Z0-9._-]/g, "_").replace(/\.md$/, "");
    const ruta = path.join(dir, `${limpio}.md`);
    if (!fs.existsSync(ruta)) return null;
    return fs.readFileSync(ruta, "utf8");
  }

  guardar(nombre, contenido, ambito = "proyecto") {
    const dir = ambito === "usuario" ? this.carpetaUsuario : this.carpetaProyecto;
    fs.mkdirSync(dir, { recursive: true });
    const limpio = String(nombre || "nota").replace(/[^a-zA-Z0-9._-]/g, "_").replace(/\.md$/, "");
    const ruta = path.join(dir, `${limpio}.md`);
    fs.writeFileSync(ruta, String(contenido || "").trim() + "\n", "utf8");
    return ruta;
  }

  buscar(texto, ambito = "proyecto") {
    const q = String(texto || "").toLowerCase();
    const notas = this.listar(ambito);
    const hits = [];
    for (const n of notas) {
      const txt = fs.readFileSync(n.ruta, "utf8");
      if (n.nombre.toLowerCase().includes(q) || txt.toLowerCase().includes(q)) {
        hits.push({ nombre: n.nombre, fragmento: txt.slice(0, 400) });
      }
    }
    return hits;
  }

  limpiar(ambito = "proyecto") {
    const dir = ambito === "usuario" ? this.carpetaUsuario : this.carpetaProyecto;
    if (!fs.existsSync(dir)) return 0;
    let n = 0;
    for (const f of fs.readdirSync(dir)) {
      if (f.endsWith(".md") || f.endsWith(".txt")) {
        fs.unlinkSync(path.join(dir, f));
        n++;
      }
    }
    return n;
  }
}

module.exports = { GestorHabilidades, GestorMemoria, parsearFrontmatter };
