// Panel derecho estilo Claude (2026-11-24): títulos «Entorno» y «Contexto» y la barra de uso del contexto.
// Datos reales: tokens de la conversación medidos por el modelo local (POST /v1/compact {accion:"medir"}) y el
// tamaño de contexto del modelo cargado (state.modeloVivo). No inventa desgloses que Matick no mide.
const $ = (s, r = document) => r.querySelector(s);
const nodo = (tag, cls, txt) => { const n = document.createElement(tag); if (cls) n.className = cls; if (txt != null) n.textContent = txt; return n; };
const app = () => window.matickApp;
const k = n => n >= 1000 ? (n / 1000).toLocaleString("es-MX", { maximumFractionDigits: 1 }) + " k" : String(Math.round(n));
const UMBRAL_DEF = 5000;

let caja = null, medida = { tokens: 0, exacto: false, umbral: UMBRAL_DEF }, firmaMedida = "", midiendo = false;

function montar() {
  const bar = $(".rightbar");
  if (!bar || $(".pc-contexto", bar)) return !!bar;
  const esc = $("#escritorio-local", bar) || $("#enlace-movil", bar);
  const con = $("#conectores", bar);
  if (!esc && !con) return false;   // los módulos del panel aún no se montan
  const titulo = nodo("div", "pc-titulo pc-titulo-contexto", "Contexto");
  caja = nodo("section", "pc-contexto");
  caja.setAttribute("aria-label", "Uso del contexto de la conversación");
  const linea = nodo("div", "pc-ctx-linea"); linea.append(nodo("span", "pc-uso", "—"), nodo("span", "pc-total", ""));
  const barra = nodo("div", "pc-barra"); barra.append(nodo("i", "pc-msg"));
  const filas = nodo("div", "pc-filas");
  const pie = nodo("div", "pc-pie");
  const nota = nodo("small", "pc-nota", "");
  const btn = nodo("button", "pc-compactar", "Compactar sesión"); btn.type = "button";
  btn.title = "Resume la conversación (/compact) y guarda la completa en el RAG «Conversaciones compactadas».";
  btn.addEventListener("click", compactar);
  pie.append(nota, btn);
  caja.append(linea, barra, filas, pie);
  bar.append(nodo("div", "pc-titulo pc-titulo-entorno", "Entorno"), titulo, caja);
  colocar();
  pintar();
  return true;
}

// Los módulos del panel reacomodan sus tarjetas al cargar: «Entorno» va bajo la cabecera y «Contexto», antes de las pestañas.
function colocar() {
  const bar = $(".rightbar");
  if (!bar || !caja) return;
  const head = $(".right-head", bar), ent = $(".pc-titulo-entorno", bar), tit = $(".pc-titulo-contexto", bar);
  if (head && ent && head.nextElementSibling !== ent) head.after(ent);
  const tabs = $(".right-tabs", bar);
  if (tabs && tit && (tabs.previousElementSibling !== caja || caja.previousElementSibling !== tit)) tabs.before(tit, caja);
}

function contextoModelo() {
  const m = app()?.state?.modeloVivo;
  if (!m || !m.cargado) return 0;
  return Number(m.contextos > 1 ? m.por_contexto : m.contexto_total) || 0;
}

function pintar() {
  if (!caja) return;
  const s = app()?.state || {};
  const ctx = contextoModelo();
  const usados = medida.tokens;
  const pct = ctx ? Math.min(100, usados * 100 / ctx) : 0;
  caja.querySelector(".pc-uso").textContent = ctx ? pct.toLocaleString("es-MX", { maximumFractionDigits: 0 }) + " % usado" : (s.geminiMode ? "Gemini en la nube" : "Sin modelo cargado");
  caja.querySelector(".pc-total").textContent = ctx ? k(usados) + " / " + k(ctx) : (usados ? k(usados) + " tokens" : "");
  caja.querySelector(".pc-msg").style.width = pct.toFixed(2) + "%";
  const filas = caja.querySelector(".pc-filas");
  filas.replaceChildren();
  const fila = (color, nombre, valor, porc) => {
    const c = nodo("span", "pc-cuadro"); c.style.background = color;
    filas.append(c, nodo("span", null, nombre), nodo("span", "pc-num", valor), nodo("span", "pc-num", porc));
  };
  fila("#4a7fd4", "Mensajes" + (medida.exacto ? "" : " (aprox.)"), k(usados), ctx ? pct.toFixed(1) + " %" : "");
  if (ctx) fila("rgba(127,127,127,.25)", "Espacio libre", k(Math.max(0, ctx - usados)), (100 - pct).toFixed(1) + " %");
  const mensajes = (s.chat || []).filter(m => m.role === "user" || m.role === "assistant").length;
  const falta = Math.max(0, (medida.umbral || UMBRAL_DEF) - usados);
  caja.querySelector(".pc-nota").textContent = !mensajes ? "Conversación nueva"
    : falta > 0 ? k(falta) + " hasta la compactación automática" : "Se compactará al enviar el siguiente mensaje";
  const btn = caja.querySelector(".pc-compactar");
  btn.disabled = mensajes < 2 || !s.token || !!app()?.busy;
}

async function medir() {
  const s = app()?.state;
  if (!s || !caja) return;
  const msgs = (s.chat || []).filter(m => m.role === "user" || m.role === "assistant").map(m => ({ role: m.role, content: String(m.content || "") }));
  const firma = msgs.length + ":" + msgs.reduce((a, m) => a + m.content.length, 0) + ":" + (s.selected || "");
  if (firma === firmaMedida || midiendo) { pintar(); return; }
  const aprox = Math.round(msgs.reduce((a, m) => a + m.content.length, 0) / 3.6);
  if (msgs.length < 2 || !s.token || s.geminiMode) {
    medida = { tokens: aprox, exacto: false, umbral: medida.umbral || UMBRAL_DEF }; firmaMedida = firma; pintar(); return;
  }
  midiendo = true;
  try {
    const r = await app().api("/v1/compact", { accion: "medir", model: s.selected, messages: msgs });
    medida = { tokens: Number(r.tokens) || aprox, exacto: !!r.exacto, umbral: Number(r.umbral) || UMBRAL_DEF };
  } catch {
    medida = { tokens: aprox, exacto: false, umbral: medida.umbral || UMBRAL_DEF };   // sin modelo local: se estima
  } finally {
    midiendo = false; firmaMedida = firma; pintar();
  }
}

function compactar() {
  const caja_ = document.getElementById("prompt"), form = document.getElementById("chat-form");
  if (!caja_ || !form) return;
  caja_.value = "/compact";
  form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
  setTimeout(medir, 1500);
}

let espera = 0;
function programar() { clearTimeout(espera); espera = setTimeout(medir, 700); }

const intento = setInterval(() => { if (montar()) { clearInterval(intento); medir(); } }, 400);
setTimeout(() => clearInterval(intento), 60000);
window.addEventListener("matick:chat-updated", programar);
setInterval(() => { if (caja && !document.hidden) medir(); }, 8000);
setInterval(colocar, 2000);
window.matickPanelContexto = { medir, pintar };
