"use strict";

const ESC = "\x1b[";
const RESET = `${ESC}0m`;

const PALETAS = {
  matick: {
    acento: `${ESC}38;5;209m`,      // terracota cálido Matick
    acentoFuerte: `${ESC}1;38;5;209m`,
    oro: `${ESC}38;5;221m`,
    cian: `${ESC}38;5;81m`,
    verde: `${ESC}38;5;114m`,
    amarillo: `${ESC}38;5;222m`,
    rojo: `${ESC}38;5;203m`,
    magenta: `${ESC}38;5;177m`,
    azul: `${ESC}38;5;111m`,
    tenue: `${ESC}38;5;244m`,
    borde: `${ESC}38;5;240m`,
    fondoCodigo: `${ESC}48;5;235m`,
    negrita: `${ESC}1m`,
    cursiva: `${ESC}3m`,
    subrayado: `${ESC}4m`,
    inverso: `${ESC}7m`,
  },
  oscuro: {
    acento: `${ESC}38;5;75m`,
    acentoFuerte: `${ESC}1;38;5;75m`,
    oro: `${ESC}38;5;220m`,
    cian: `${ESC}38;5;87m`,
    verde: `${ESC}38;5;120m`,
    amarillo: `${ESC}38;5;228m`,
    rojo: `${ESC}38;5;210m`,
    magenta: `${ESC}38;5;183m`,
    azul: `${ESC}38;5;117m`,
    tenue: `${ESC}38;5;245m`,
    borde: `${ESC}38;5;239m`,
    fondoCodigo: `${ESC}48;5;235m`,
    negrita: `${ESC}1m`,
    cursiva: `${ESC}3m`,
    subrayado: `${ESC}4m`,
    inverso: `${ESC}7m`,
  },
  claro: {
    acento: `${ESC}38;5;166m`,
    acentoFuerte: `${ESC}1;38;5;166m`,
    oro: `${ESC}38;5;136m`,
    cian: `${ESC}38;5;30m`,
    verde: `${ESC}38;5;28m`,
    amarillo: `${ESC}38;5;130m`,
    rojo: `${ESC}38;5;160m`,
    magenta: `${ESC}38;5;127m`,
    azul: `${ESC}38;5;25m`,
    tenue: `${ESC}38;5;242m`,
    borde: `${ESC}38;5;248m`,
    fondoCodigo: `${ESC}48;5;254m`,
    negrita: `${ESC}1m`,
    cursiva: `${ESC}3m`,
    subrayado: `${ESC}4m`,
    inverso: `${ESC}7m`,
  },
};

const ANSI_RE = /\x1b\[[0-9;]*[a-zA-Z]/g;

class Pintor {
  constructor(opciones = {}) {
    this.sinColor = Boolean(opciones.sinColor || process.env.NO_COLOR || !process.stdout.isTTY && !process.env.FORCE_COLOR);
    this.lectorPantalla = Boolean(opciones.lectorPantalla);
    this.tema = PALETAS[opciones.tema] ? opciones.tema : "matick";
  }

  configurar({ tema, sinColor, lectorPantalla } = {}) {
    if (tema && PALETAS[tema]) this.tema = tema;
    if (typeof sinColor === "boolean") this.sinColor = sinColor;
    if (typeof lectorPantalla === "boolean") this.lectorPantalla = lectorPantalla;
  }

  get p() {
    return PALETAS[this.tema] || PALETAS.matick;
  }

  ancho() {
    const cols = Number(process.stdout.columns || 100);
    return Math.max(50, Math.min(cols, 160));
  }

  sinAnsi(texto) {
    return String(texto || "").replace(ANSI_RE, "");
  }

  largoVisible(texto) {
    return [...this.sinAnsi(texto)].length;
  }

  envolver(codigo, texto) {
    const s = String(texto ?? "");
    if (this.sinColor || !codigo) return s;
    return `${codigo}${s}${RESET}`;
  }

  acento(t) { return this.envolver(this.p.acento, t); }
  acentoFuerte(t) { return this.envolver(this.p.acentoFuerte, t); }
  oro(t) { return this.envolver(this.p.oro, t); }
  cian(t) { return this.envolver(this.p.cian, t); }
  verde(t) { return this.envolver(this.p.verde, t); }
  amarillo(t) { return this.envolver(this.p.amarillo, t); }
  rojo(t) { return this.envolver(this.p.rojo, t); }
  magenta(t) { return this.envolver(this.p.magenta, t); }
  azul(t) { return this.envolver(this.p.azul, t); }
  tenue(t) { return this.envolver(this.p.tenue, t); }
  negrita(t) { return this.envolver(this.p.negrita, t); }
  cursiva(t) { return this.envolver(this.p.cursiva, t); }
  subrayado(t) { return this.envolver(this.p.subrayado, t); }
  porNombre(nombre, t) {
    const fn = this[nombre];
    return typeof fn === "function" ? fn.call(this, t) : this.acento(t);
  }

  lineaSeparadora(titulo = "") {
    const w = this.ancho();
    if (this.lectorPantalla) {
      return titulo ? `--- ${titulo} ---` : "--------------------";
    }
    if (!titulo) {
      return this.envolver(this.p.borde, "─".repeat(Math.min(w - 2, 96)));
    }
    const clean = ` ${titulo} `;
    const rem = Math.max(4, Math.min(w - 2, 96) - this.largoVisible(clean) - 2);
    return this.envolver(this.p.borde, "──") + this.acentoFuerte(clean) + this.envolver(this.p.borde, "─".repeat(rem));
  }

  caja(titulo, contenido, estiloBorde = "borde") {
    const lineasCrudas = String(contenido ?? "").split(/\r?\n/);
    if (this.lectorPantalla) {
      const cab = titulo ? `[${titulo}]\n` : "";
      return `${cab}${lineasCrudas.join("\n")}\n`;
    }
    const maxW = Math.min(this.ancho() - 2, 110);
    const interior = Math.max(30, maxW - 4);
    const colorBorde = this.p[estiloBorde] || this.p.borde;
    const b = (s) => this.envolver(colorBorde, s);

    const envueltas = [];
    for (const linea of lineasCrudas) {
      if (this.largoVisible(linea) <= interior) {
        envueltas.push(linea);
      } else if (!ANSI_RE.test(linea)) {
        let rest = linea;
        while (rest.length > interior) {
          envueltas.push(rest.slice(0, interior));
          rest = rest.slice(interior);
        }
        envueltas.push(rest);
      } else {
        envueltas.push(linea);
      }
    }

    const tituloVis = titulo ? ` ${titulo} ` : "";
    const topRem = Math.max(0, interior + 2 - this.largoVisible(tituloVis) - (titulo ? 1 : 0));
    const sup = titulo
      ? b("╭─") + this.negrita(this.porNombre(estiloBorde === "borde" ? "acento" : estiloBorde, tituloVis)) + b("─".repeat(topRem) + "╮")
      : b("╭" + "─".repeat(interior + 2) + "╮");
    const inf = b("╰" + "─".repeat(interior + 2) + "╯");
    const cuerpo = envueltas.map((l) => {
      const pad = Math.max(0, interior - this.largoVisible(l));
      return b("│ ") + l + " ".repeat(pad) + b(" │");
    });
    return [sup, ...cuerpo, inf].join("\n");
  }

  tabla(encabezados, filas) {
    const anchos = encabezados.map((h, i) => {
      let m = this.largoVisible(h);
      for (const f of filas) m = Math.max(m, this.largoVisible(f[i] ?? ""));
      return Math.min(m, 56);
    });
    const trunc = (v, n) => {
      const s = String(v ?? "");
      const vis = this.largoVisible(s);
      if (vis <= n) return s + " ".repeat(n - vis);
      if (ANSI_RE.test(s)) return s;
      return s.slice(0, Math.max(1, n - 1)) + "…";
    };
    const cab = encabezados.map((h, i) => this.acentoFuerte(trunc(h, anchos[i]))).join("  ");
    const sep = this.envolver(this.p.borde, anchos.map((n) => "─".repeat(n)).join("──"));
    const body = filas.map((f) => encabezados.map((_, i) => trunc(f[i] ?? "", anchos[i])).join("  "));
    return [cab, sep, ...body].join("\n");
  }

  barraProgreso(porcentaje, largo = 24) {
    const pct = Math.max(0, Math.min(100, Number(porcentaje) || 0));
    const llenos = Math.round((pct / 100) * largo);
    const vacios = Math.max(0, largo - llenos);
    const color = pct >= 85 ? "rojo" : pct >= 65 ? "amarillo" : "verde";
    if (this.lectorPantalla) return `[${Math.round(pct)}%]`;
    return this.porNombre(color, "█".repeat(llenos)) + this.tenue("░".repeat(vacios));
  }

  renderizarDiff(diffTexto, maxLineas = 80) {
    const lineas = String(diffTexto || "").split(/\r?\n/);
    const recortado = lineas.length > maxLineas;
    const mostrar = recortado ? lineas.slice(0, maxLineas) : lineas;
    const out = mostrar.map((l) => {
      if (l.startsWith("+++") || l.startsWith("---")) return this.negrita(this.tenue(l));
      if (l.startsWith("@@")) return this.cian(l);
      if (l.startsWith("+")) return this.verde(l);
      if (l.startsWith("-")) return this.rojo(l);
      return this.tenue(l);
    });
    if (recortado) {
      out.push(this.tenue(`… (${lineas.length - maxLineas} líneas más ocultas)`));
    }
    return out.join("\n");
  }

  renderizarMarkdown(texto) {
    const lineas = String(texto || "").split(/\r?\n/);
    const salida = [];
    let enCodigo = false;
    let lang = "";

    const formatearInline = (s) => {
      let r = s;
      // Código en línea
      r = r.replace(/`([^`]+)`/g, (_, code) => this.oro(code));
      // Negritas
      r = r.replace(/\*\*([^*]+)\*\*/g, (_, bold) => this.negrita(bold));
      // Cursivas simples
      r = r.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, (_, pre, it) => `${pre}${this.cursiva(it)}`);
      return r;
    };

    for (const linea of lineas) {
      const mFence = linea.match(/^```([\w.+#-]*)\s*$/);
      if (mFence) {
        if (!enCodigo) {
          enCodigo = true;
          lang = mFence[1] || "código";
          salida.push(this.tenue(`┌── ${lang} ──────────────────────`));
        } else {
          enCodigo = false;
          lang = "";
          salida.push(this.tenue("└───────────────────────────────"));
        }
        continue;
      }
      if (enCodigo) {
        salida.push(this.tenue("│ ") + this.cian(linea));
        continue;
      }
      const mHead = linea.match(/^(#{1,4})\s+(.+)$/);
      if (mHead) {
        salida.push(this.acentoFuerte(formatearInline(mHead[2])));
        continue;
      }
      if (/^---+$/.test(linea.trim())) {
        salida.push(this.lineaSeparadora());
        continue;
      }
      if (/^\s*>\s?/.test(linea)) {
        salida.push(this.tenue("┃ ") + this.cursiva(formatearInline(linea.replace(/^\s*>\s?/, ""))));
        continue;
      }
      const mBullet = linea.match(/^(\s*)[-*]\s+(.*)$/);
      if (mBullet) {
        salida.push(`${mBullet[1]}${this.acento("•")} ${formatearInline(mBullet[2])}`);
        continue;
      }
      salida.push(formatearInline(linea));
    }
    return salida.join("\n");
  }
}

class Spinner {
  constructor(pintor) {
    this.pintor = pintor;
    this.timer = null;
    this.cuadros = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];
    this.indice = 0;
    this.texto = "";
    this.inicio = 0;
    this.activo = false;
  }

  iniciar(texto) {
    this.detener();
    this.texto = texto;
    this.inicio = Date.now();
    this.activo = true;
    if (!process.stdout.isTTY || this.pintor.lectorPantalla) {
      process.stdout.write(`${this.pintor.tenue("… " + texto)}\n`);
      return;
    }
    this.indice = 0;
    this._dibujar();
    this.timer = setInterval(() => this._dibujar(), 90);
  }

  actualizar(texto) {
    this.texto = texto;
    if (this.activo && process.stdout.isTTY && !this.pintor.lectorPantalla) {
      this._dibujar();
    }
  }

  _dibujar() {
    const seg = ((Date.now() - this.inicio) / 1000).toFixed(1);
    const frame = this.cuadros[this.indice++ % this.cuadros.length];
    const maxL = Math.max(20, this.pintor.ancho() - 14);
    const msg = this.texto.length > maxL ? this.texto.slice(0, maxL - 1) + "…" : this.texto;
    process.stdout.write(`\r\x1b[2K${this.pintor.acento(frame)} ${msg} ${this.pintor.tenue(`(${seg}s)`)}`);
  }

  detener(mensajeFinal = "") {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
    if (this.activo && process.stdout.isTTY && !this.pintor.lectorPantalla) {
      process.stdout.write("\r\x1b[2K");
    }
    this.activo = false;
    if (mensajeFinal) {
      process.stdout.write(`${mensajeFinal}\n`);
    }
  }
}

module.exports = { Pintor, Spinner, PALETAS };
