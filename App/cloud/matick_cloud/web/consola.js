// Consola integrada de Matick Studio LM: pestañas de Matick Code, PowerShell 7 y CMD sobre un PTY real.
// La página vive en un iframe del mismo origen; el panel principal le manda el token por postMessage.
const $ = (id) => document.getElementById(id);
const NOMBRES = { matick: "Matick Code", pwsh: "PowerShell 7", cmd: "CMD" };
const TEMA = {
  background: "#0f1115", foreground: "#e6e6e6", cursor: "#ff9b6b", cursorAccent: "#0f1115",
  selectionBackground: "#3a4252", black: "#1b1e24", red: "#f2777a", green: "#99cc99", yellow: "#ffcc66",
  blue: "#6699cc", magenta: "#cc99cc", cyan: "#66cccc", white: "#d3d0c8", brightBlack: "#747369",
  brightRed: "#ff8f8f", brightGreen: "#b5e5b5", brightYellow: "#ffe08a", brightBlue: "#8fb8e8",
  brightMagenta: "#e0b0e0", brightCyan: "#8fe0e0", brightWhite: "#f2f0ec",
};

let token = "";
let modelo = "";
const sesiones = new Map();   // id → {id, tipo, term, fit, nodo, pestana, pos, vivo, cola}
let activa = null;
const estado = (t) => { $("cs-estado").textContent = t; };

async function api(cuerpo) {
  if (!token) throw new Error("Falta la sesión de Matick.");
  let r;
  try {
    r = await fetch("/v1/consola", {
      method: "POST",
      headers: { Authorization: "Bearer " + token, Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(cuerpo),
    });
  } catch {
    const e = new Error("No hay conexión con el servidor de Matick."); e.red = true; throw e;
  }
  let j = {};
  try { j = await r.json(); } catch { /* respuesta vacía */ }
  if (!r.ok) { const e = new Error(j.error || "Error HTTP " + r.status); e.status = r.status; throw e; }
  return j;
}

function vacio() {
  const t = $("cs-terminales");
  let v = t.querySelector(".cs-vacio");
  if (sesiones.size) { v?.remove(); return; }
  if (!v) { v = document.createElement("div"); v.className = "cs-vacio"; t.append(v); }
  v.textContent = "Abre Matick Code, PowerShell 7 o CMD con los botones de arriba.";
}

function activar(id) {
  activa = id;
  for (const s of sesiones.values()) {
    const sel = s.id === id;
    s.nodo.hidden = !sel;
    s.pestana.setAttribute("aria-selected", String(sel));
    s.pestana.tabIndex = sel ? 0 : -1;
  }
  const s = sesiones.get(id);
  if (s) {
    requestAnimationFrame(() => { ajustar(s); s.term.focus(); });
    estado(NOMBRES[s.tipo] + " · " + s.directorio + (s.vivo ? "" : " · terminada"));
  }
}

let tamTimer = 0;
function ajustar(s) {
  if (!s || s.nodo.hidden) return;
  try { s.fit.fit(); } catch { return; }
  const { cols, rows } = s.term;
  if (cols === s.cols && rows === s.rows) return;
  s.cols = cols; s.rows = rows;
  clearTimeout(tamTimer);
  tamTimer = setTimeout(() => { if (s.vivo) api({ accion: "tamano", id: s.id, cols, rows }).catch(() => {}); }, 120);
}

function enviar(s, datos) {
  // Encadena las escrituras para que las teclas lleguen en orden.
  s.cola = s.cola.then(() => (s.vivo ? api({ accion: "escribir", id: s.id, datos }) : null)).catch((e) => {
    if (e.status === 404) marcarMuerta(s);
  });
}

function marcarMuerta(s) {
  if (!s.vivo) return;
  s.vivo = false;
  s.pestana.classList.add("cs-muerta");
  if (activa === s.id) estado(NOMBRES[s.tipo] + " terminó. Ciérrala o abre otra.");
}

async function leerBucle(s) {
  while (s.vivo && sesiones.has(s.id)) {
    try {
      const r = await api({ accion: "leer", id: s.id, pos: s.pos, espera: 20 });
      if (r.datos) s.term.write(r.datos);
      s.pos = r.pos;
      if (!r.vivo) marcarMuerta(s);
    } catch (e) {
      if (e.status === 404) { s.term.write("\r\n\x1b[90m[" + e.message + "]\x1b[0m\r\n"); marcarMuerta(s); break; }
      await new Promise((ok) => setTimeout(ok, e.red ? 1500 : 800));
    }
  }
}

// Ctrl+` dentro del iframe no llega al documento de Matick: se lo avisamos al panel.
function avisarAlternar() {
  if (window.parent !== window) window.parent.postMessage({ tipo: "matick-consola-alternar" }, location.origin);
}
document.addEventListener("keydown", (ev) => {
  if (ev.ctrlKey && !ev.altKey && !ev.shiftKey && (ev.key === "`" || ev.code === "Backquote")) {
    ev.preventDefault(); avisarAlternar();
  }
});

function copiar(texto) {
  if (!texto) return;
  if (navigator.clipboard?.writeText) navigator.clipboard.writeText(texto).catch(() => {});
}

async function nueva(tipo, directorio) {
  const carpeta = (directorio ?? $("cs-carpeta").value).trim();
  const botones = [...document.querySelectorAll(".cs-nueva")];
  botones.forEach((b) => { b.disabled = true; });
  estado("Iniciando " + NOMBRES[tipo] + "…");
  try {
    const nodo = document.createElement("div");
    nodo.className = "cs-term"; nodo.setAttribute("role", "tabpanel");
    $("cs-terminales").append(nodo);
    const term = new window.Terminal({
      cursorBlink: true, fontSize: 14, scrollback: 10000, allowProposedApi: false,
      fontFamily: '"Cascadia Mono", "Cascadia Code", Consolas, "Courier New", monospace',
      theme: TEMA, windowsPty: { backend: "conpty" },
    });
    const fit = new window.FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(nodo);
    try { fit.fit(); } catch { /* aún sin tamaño */ }
    const info = await api({ accion: "crear", tipo, directory: carpeta, model: modelo,
      cols: term.cols || 120, rows: term.rows || 30 }).catch((e) => { term.dispose(); nodo.remove(); throw e; });
    if (!$("cs-carpeta").value.trim()) $("cs-carpeta").value = info.directorio;

    const pestana = document.createElement("div");
    pestana.className = "cs-pestana"; pestana.setAttribute("role", "tab");
    const nombre = document.createElement("span"); nombre.className = "cs-nombre";
    const carpetaCorta = info.directorio.split(/[\\/]/).filter(Boolean).pop() || info.directorio;
    nombre.textContent = NOMBRES[tipo] + " · " + carpetaCorta;
    pestana.title = NOMBRES[tipo] + " en " + info.directorio;
    const cerrar = document.createElement("button");
    cerrar.type = "button"; cerrar.className = "cs-cerrar"; cerrar.textContent = "×";
    cerrar.setAttribute("aria-label", "Cerrar " + NOMBRES[tipo]);
    pestana.append(nombre, cerrar);
    $("cs-pestanas").append(pestana);

    const s = { id: info.id, tipo, term, fit, nodo, pestana, pos: 0, vivo: true, cola: Promise.resolve(),
      directorio: info.directorio, cols: term.cols, rows: term.rows };
    sesiones.set(s.id, s);
    term.onData((d) => enviar(s, d));
    term.attachCustomKeyEventHandler((ev) => {
      if (ev.type !== "keydown") return true;
      // Ctrl+C con texto seleccionado copia (sin selección manda la interrupción); Ctrl+Shift+C siempre copia.
      if (ev.ctrlKey && (ev.key === "c" || ev.key === "C") && (ev.shiftKey || term.hasSelection())) {
        copiar(term.getSelection()); term.clearSelection(); ev.preventDefault(); return false;
      }
      if (ev.ctrlKey && ev.shiftKey && (ev.key === "v" || ev.key === "V")) return false; // pegar lo hace el navegador
      // Ctrl+`: xterm no lo procesa; el evento sube al listener del documento, que avisa al panel.
      if (ev.ctrlKey && !ev.altKey && !ev.shiftKey && (ev.key === "`" || ev.code === "Backquote")) return false;
      return true;
    });
    pestana.addEventListener("click", (ev) => { if (ev.target !== cerrar) activar(s.id); });
    cerrar.addEventListener("click", () => cerrarSesion(s));
    new ResizeObserver(() => ajustar(s)).observe(nodo);
    vacio();
    activar(s.id);
    leerBucle(s);
  } catch (e) {
    estado("No se pudo abrir " + NOMBRES[tipo] + ": " + e.message);
    vacio();
  } finally {
    botones.forEach((b) => { b.disabled = false; });
  }
}

function cerrarSesion(s) {
  sesiones.delete(s.id);
  s.vivo = false;
  api({ accion: "cerrar", id: s.id }).catch(() => {});
  s.term.dispose(); s.nodo.remove(); s.pestana.remove();
  const siguiente = [...sesiones.keys()].pop();
  if (siguiente) activar(siguiente); else { activa = null; estado("Sin consolas abiertas."); }
  vacio();
}

for (const b of document.querySelectorAll(".cs-nueva")) b.addEventListener("click", () => nueva(b.dataset.tipo));
$("cs-carpeta").addEventListener("keydown", (ev) => { if (ev.key === "Enter") nueva("matick"); });

window.addEventListener("message", (ev) => {
  if (ev.origin !== location.origin || ev.source !== window.parent) return;
  const m = ev.data || {};
  if (m.tipo !== "matick-consola") return;
  if (m.token) token = String(m.token);
  if (typeof m.modelo === "string") modelo = m.modelo;
  if (m.directorio) $("cs-carpeta").value = m.directorio;
  if (!sesiones.size && !m.abrir) estado("Listo. Elige qué consola abrir.");
  if (m.abrir && NOMBRES[m.abrir]) nueva(m.abrir, m.directorio || undefined);
  else activar(activa);
});
window.addEventListener("pagehide", () => {
  for (const s of sesiones.values()) {
    fetch("/v1/consola", { method: "POST", keepalive: true,
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify({ accion: "cerrar", id: s.id }) }).catch(() => {});
  }
});
vacio();
window.parent.postMessage({ tipo: "matick-consola-lista" }, location.origin);
