// Trabajo en vivo (estilo agente): pasos en tiempo real dentro del chat, tarea actual
// en el panel derecho y mini navegador integrado. Se alimenta del flujo «En vivo».
const $ = id => document.getElementById(id);
const ICONO = { terminal: "›_", peticion: "✉", modelo: "◈", plan: "☷", razonamiento: "💭", herramienta: "⚙", resultado: "✓", respuesta: "✦", aviso: "!", error: "✕" };
const TITULO = { terminal: "Terminal de Matick", modelo: "Modelo", plan: "Plan", razonamiento: "Pensando", herramienta: "Usando herramienta", resultado: "Resultado", aviso: "Aviso", error: "Error", respuesta: "Escribiendo" };
const SIN_RAZON = "(el modelo respondió directamente, sin pasos de razonamiento)";
// «respuesta» se renderiza en vivo fuera de la traza para distinguir qué dice Matick de qué está pensando.
const MOSTRAR = new Set(["modelo", "plan", "razonamiento", "herramienta", "resultado", "aviso", "error", "terminal", "respuesta"]);
// Seguir lo último (definido en app.js); si no existe, no hace nada.
const pegar = el => (window.matickPegarAbajo ? window.matickPegarAbajo(el) : el);
const bajar = (el, forzar = false) => { if (window.matickBajarSiSigue) window.matickBajarSiSigue(el, forzar); };

let actual = null;          // {el, lista, pasos:Map, inicio, timer, liveEl, esperandoTraduccionRazon, idSinRazon, idRespuestaTraduccion}
let ultimoIdVisto = 0;      // los eventos anteriores al envío no pertenecen a esta tarea

function esRuidoInterno(e) {
  const t = String(e?.texto || "").trim();
  if (e?.tipo === "aviso") {
    return /^(Memoria:|Modo Programación:|Embedding Gemma 2|Programación:|Escritorio Local|Control Local|Sandbox|No pude traducir el razonamiento)/i.test(t);
  }
  if (e?.tipo === "modelo") {
    return /^Consultando al modelo/i.test(t);
  }
  return false;
}

function mostrarRespuestaEnVivo(texto) {
  const conv = $("conversation");
  if (!conv || !actual) return;
  let live = actual.liveEl || conv.querySelector(":scope > .live-streaming");
  if (!live) {
    live = document.createElement("div");
    live.className = "message assistant live-streaming";
    live.innerHTML = '<span class="byline">MATICK · respondiendo…</span><div class="md chat-answer-body"></div>';
    actual.el.after(live);
    actual.liveEl = live;
  }
  const body = live.querySelector(".chat-answer-body");
  if (window.matickMarkdown) body.innerHTML = window.matickMarkdown(texto);
  else body.textContent = texto;
}

function seg(ms) { const s = Math.max(0, Math.round(ms / 1000)); return s < 60 ? s + " s" : Math.floor(s / 60) + " min " + (s % 60) + " s"; }
function primeraLinea(t) { const l = String(t || "").split(/\r?\n/).find(x => x.trim()) || ""; return l.length > 110 ? l.slice(0, 107) + "…" : l; }

// La traza distingue la llamada activa del resultado que ya terminó.
function tituloPaso(tipo, texto, meta) {
  if (tipo === "terminal") return "Terminal de Matick · " + primeraLinea((meta && meta.comando) || texto.replace(/^PS [^>]*>\s*/, ""));
  const herr = meta?.herramienta || (texto.match(/«([^»]+)»/) || [])[1];
  if (tipo === "herramienta" && herr) {
    const args = texto.slice(texto.indexOf("»") + 1).replace(/^[^{:]*[:]?\s*/, "");
    const valores = (args.match(/"[^"]*"\s*:\s*"([^"]{1,60})"/g) || []).map(x => x.replace(/^"[^"]*"\s*:\s*"/, "").replace(/"$/, ""));
    const etiqueta = String(meta?.etiqueta || (herr === "musica_crear_cancion" ? "Música Studio IA · ACE-Step 1.5" : herr === "juego_crear_videojuego" ? "Creador de Videojuegos 3D · Blender + Música + Voces" : herr));
    return "Llamando a " + etiqueta + (valores.length ? " · " + valores.slice(0, 2).join(", ") : "");
  }
  if (tipo === "resultado" && herr) {
    const resto = texto.slice(texto.indexOf("»") + 1).replace(/^:\s*/, "");
    return herr + " → " + (primeraLinea(resto) || "listo");
  }
  if (tipo === "razonamiento" || tipo === "respuesta") {
    const fin = !(meta && meta.fin === false);
    const nombre = tipo === "razonamiento" ? (fin ? "Pensó" : "Pensando") : (fin ? "Escribió" : "Escribiendo");
    return nombre + " · " + primeraLinea(texto.replace(/^Respuesta final:\s*/, ""));
  }
  return (TITULO[tipo] || "Paso") + " · " + primeraLinea(texto);
}

/* ---------- traza de trabajo dentro del chat ---------- */
// Matick Code → «Vista de pasos»: Compacta deja los pasos plegados (se abren con un clic).
const compacta = () => window.matickCode?.vista_pasos === "compacta";

function iniciar() {
  terminar(true, true);
  const conv = $("conversation"); if (!conv) return;
  conv.querySelectorAll(":scope > .live-streaming").forEach(n => n.remove());
  const el = document.createElement("details"); el.className = "work-trace activo"; el.open = false;
  const sum = document.createElement("summary");
  sum.innerHTML = '<span class="wt-spin" aria-hidden="true"></span><span class="wt-title">Pensando…</span><span class="wt-time">0 s</span>';
  const lista = document.createElement("ol"); lista.className = "wt-steps";
  pegar(conv);
  el.append(sum, lista); conv.append(el); bajar(conv, true);   // al enviar, la conversación sigue lo último
  actual = { el, lista, pasos: new Map(), inicio: Date.now(), timer: 0, liveEl: null, esperandoTraduccionRazon: false, idSinRazon: 0, idRespuestaTraduccion: 0 };
  actual.timer = setInterval(() => { if (actual) { actual.el.querySelector(".wt-time").textContent = seg(Date.now() - actual.inicio); tareaPanel(); } }, 500);
  tareaPanel();
}

// Bloque estilo Claude Code: título, «Entrada» (parámetros) y «Salida» (resultado, con imagen si la hay).
function bloqueHerramienta(e) {
  const li = document.createElement("li"); li.className = "wt-step t-herramienta wt-card en-curso";
  const d = document.createElement("details"); d.open = !compacta();
  const s = document.createElement("summary");
  s.innerHTML = '<span class="wt-ico"></span><span class="wt-name"></span><span class="wt-meta"></span>';
  s.querySelector(".wt-ico").textContent = "⚙";
  s.querySelector(".wt-name").textContent = tituloPaso("herramienta", String(e.texto || ""), e.meta);
  li.dataset.herramienta = e.meta?.herramienta || (String(e.texto || "").match(/«([^»]+)»/) || [])[1] || "Herramienta";
  s.querySelector(".wt-meta").textContent = "ejecutando…";
  const io = document.createElement("div"); io.className = "wt-io";
  const ent = e.meta && e.meta.entrada;
  const textoEntrada = ent == null || (typeof ent === "object" && !Object.keys(ent).length) ? "(sin parámetros)"
    : typeof ent === "object" ? Object.entries(ent).map(([k, v]) => k + ": " + (typeof v === "string" ? v : JSON.stringify(v))).join("\n") : String(ent);
  io.innerHTML = '<div class="wt-label">Entrada</div><pre class="wt-in"></pre><div class="wt-label">Salida</div><pre class="wt-out">…</pre>';
  io.querySelector(".wt-in").textContent = textoEntrada;
  d.append(s, io); li.append(d); pegar(io.querySelector(".wt-out"));
  return li;
}
function llenarSalida(li, e) {
  const texto = String(e.texto || "").replace(/^Resultado de «[^»]+»:\s*/, "");
  const obstaculo = /^La herramienta informó un obstáculo técnico/i.test(texto);
  const fallo = !obstaculo && (e.tipo === "error" || /^(La herramienta informó un error|No se pudo|DENEGAD)/i.test(texto));
  li.querySelector(".wt-out").textContent = texto || "(sin salida)";
  li.classList.remove("en-curso"); li.classList.toggle("fallo", fallo);
  li.querySelector(".wt-name").textContent = li.dataset.herramienta;
  li.querySelector(".wt-meta").textContent = obstaculo ? "obstáculo" : (fallo ? "falló" : "listo");
  if (e.meta && e.meta.imagen) {
    const img = document.createElement("img"); img.className = "wt-img"; img.alt = "Imagen que devolvió la herramienta"; img.src = e.meta.imagen;
    img.addEventListener("click", () => window.open(e.meta.imagen, "_blank"));
    li.querySelector(".wt-io").append(img);
  }
  li.querySelector("details").open = !compacta();   // la salida real queda a la vista (se puede plegar con un clic)
  bajar(li.querySelector(".wt-out"));
}

function paso(e) {
  if (!actual || !MOSTRAR.has(e.tipo)) return;
  let texto = String(e.texto || "").replace(e.tipo === "respuesta" ? /^Respuesta final:\s*/ : /$^/, "");
  if (esRuidoInterno(e)) return;
  if (e.tipo === "herramienta" && e.meta?.estado === "solicitada") {
    return paso({ ...e, tipo: "aviso" });
  }
  if (e.tipo === "razonamiento") {
    const limpioR = texto.trim();
    if (limpioR === SIN_RAZON || (limpioR === "Pensando…" && e.meta?.fin)) {
      if (actual.pasos.has(e.id)) {
        actual.pasos.get(e.id).remove();
        actual.pasos.delete(e.id);
      }
      if (limpioR === SIN_RAZON && actual.lista.querySelector(".wt-step.t-razonamiento")) {
        actual.esperandoTraduccionRazon = true;
        actual.idSinRazon = e.id || actual.idSinRazon;
      }
      return;
    }
    if (limpioR === "Pensando…" && !e.meta?.fin) {
      const wt = actual.el.querySelector(".wt-title");
      if (wt && actual.el.classList.contains("activo")) wt.textContent = "Pensando…";
      return;
    }
  }
  if (e.tipo === "respuesta") {
    if ((actual.esperandoTraduccionRazon && e.id > (actual.idSinRazon || 0)) || (actual.idRespuestaTraduccion && e.id === actual.idRespuestaTraduccion)) {
      actual.idRespuestaTraduccion = e.id;
      actual.esperandoTraduccionRazon = false;
      const ultRazon = [...actual.lista.querySelectorAll(".wt-step.t-razonamiento")].pop();
      const limpioT = texto.trim();
      if (ultRazon && limpioT) {
        const preR = ultRazon.querySelector(".wt-detail");
        if (preR) preR.textContent = limpioT;
        const nomR = ultRazon.querySelector(".wt-name");
        if (nomR) nomR.textContent = tituloPaso("razonamiento", limpioT, { fin: true });
      }
      return;
    }
    actual.esperandoTraduccionRazon = false;
    if (!actual.el.classList.contains("activo")) return;
    const limpioResp = texto.trim();
    if (!limpioResp) return;
    actual.el.open = false;
    const wt = actual.el.querySelector(".wt-title");
    if (wt) wt.textContent = "Pensó · Respondiendo…";
    mostrarRespuestaEnVivo(limpioResp);
    bajar($("conversation"));
    return;
  }
  actual.esperandoTraduccionRazon = false;
  const herr = (e.meta && e.meta.herramienta) || (String(e.texto || "").match(/«([^»]+)»/) || [])[1];
  if (!actual.abiertas) actual.abiertas = new Map();
  if (e.tipo === "herramienta" && !actual.pasos.has(e.id)) {
    const wt = actual.el.querySelector(".wt-title");
    if (wt && actual.el.classList.contains("activo")) wt.textContent = "Llamando a " + (herr || "la herramienta");
    const li = bloqueHerramienta(e); actual.lista.append(li); actual.pasos.set(e.id, li); actual.abiertas.set(herr, li);
    navegarSiHayUrl(String(e.texto || ""));
    bajar($("conversation"));
    return;
  }
  if ((e.tipo === "resultado" || e.tipo === "error") && herr && actual.abiertas.has(herr)) {
    const li = actual.abiertas.get(herr); actual.abiertas.delete(herr); actual.pasos.set(e.id, li); llenarSalida(li, e);
    actual.el.querySelector(".wt-title").textContent = herr + " · " + li.querySelector(".wt-meta").textContent;
    bajar($("conversation"));
    return;
  }
  if (e.tipo === "aviso" && e.meta?.fase && actual.abiertas.has(herr)) {
    actual.el.querySelector(".wt-title").textContent = e.meta.fase;
    actual.abiertas.get(herr).querySelector(".wt-meta").textContent = e.meta.fase;
  }
  if (actual.pasos.has(e.id) && actual.pasos.get(e.id).classList.contains("wt-card")) return;
  let li = actual.pasos.get(e.id);
  if (!li) {
    li = document.createElement("li"); li.className = "wt-step t-" + e.tipo;
    const d = document.createElement("details");
    const s = document.createElement("summary");
    s.innerHTML = '<span class="wt-ico"></span><span class="wt-name"></span><span class="wt-meta"></span>';
    s.querySelector(".wt-ico").textContent = ICONO[e.tipo] || "•";
    const pre = document.createElement("pre"); pre.className = "wt-detail";
    d.append(s, pre); li.append(d); actual.lista.append(li); actual.pasos.set(e.id, li); pegar(pre);
    // Dentro del bloque plegado, el pensamiento se muestra abierto al expandir el acordeón.
    if (e.tipo === "razonamiento" || e.tipo === "plan") d.open = !compacta();
  }
  if (e.tipo === "plan" && Array.isArray(e.meta?.pasos)) texto += "\n" + e.meta.pasos.map(p => ({hecho:"✓",en_curso:"▶",pendiente:"○"}[p.estado] || "○") + " " + String(p.texto || "")).join("\n");
  li.querySelector(".wt-name").textContent = tituloPaso(e.tipo, texto, e.meta);
  // La terminal SIEMPRE se ve en tiempo real mientras corre (también en vista compacta); en compacta se pliega al terminar.
  if (e.tipo === "terminal") { const d = li.querySelector("details"); if (e.meta && e.meta.fin === false) d.open = true; else if (e.meta && e.meta.fin === true && compacta()) d.open = false; }
  const pre = li.querySelector(".wt-detail"); if (pre.textContent !== texto) { pre.textContent = texto; bajar(pre); }
  const m = e.meta || {};
  li.querySelector(".wt-meta").textContent = e.tipo === "razonamiento" && m.tokens
    ? (m.fin ? m.tokens + " tokens" : (m.tps || 0).toFixed(1) + " tok/s · " + m.tokens + " tokens") : "";
  li.classList.toggle("en-curso", !!(m && m.fin === false));
  bajar($("conversation"));
  if (e.tipo === "herramienta") navegarSiHayUrl(texto);
}

function terminar(ok, silencioso) {
  $("conversation")?.querySelectorAll(":scope > .live-streaming").forEach(n => n.remove());
  if (!actual) return;
  clearInterval(actual.timer);
  const t = seg(Date.now() - actual.inicio);
  const nPasos = actual.lista.querySelectorAll(".wt-step").length;
  const nHerr = actual.lista.querySelectorAll(".wt-step.t-herramienta, .wt-step.t-terminal").length;
  const tienePlan = Boolean(actual.el.querySelector(".wt-plan"));
  actual.el.classList.remove("activo"); actual.el.classList.add(ok ? "listo" : "fallo");
  actual.el.open = false;
  if (nPasos === 0 && !tienePlan) {
    actual.el.remove();
  } else {
    actual.el.querySelector(".wt-title").textContent = ok
      ? (nHerr > 0 ? "Pensó y trabajó durante " + t + " · " + nPasos + (nPasos === 1 ? " paso" : " pasos") : "Pensó durante " + t)
      : "Se detuvo tras " + nPasos + (nPasos === 1 ? " paso" : " pasos");
    actual.el.querySelector(".wt-time").textContent = "";
    actual.lista.querySelectorAll(".wt-card.en-curso").forEach(x => {
      x.classList.remove("en-curso");
      x.querySelector(".wt-name").textContent = x.dataset.herramienta;
      x.querySelector(".wt-meta").textContent = "Sin resultado registrado";
    });
  }
  ultimaTraza = actual;   // sus pasos aún pueden recibir actualización tardía
  actual = null; tareaPanel(ok ? "Listo · " + t : "Sin respuesta");
  bajar($("conversation"));
}
let ultimaTraza = null;

window.addEventListener("matick:work-start", ev => { iniciar(); if(actual)actual.solicitudId=ev.detail?.solicitud_id||""; });
window.addEventListener("matick:work-end", ev => {
  terminar(ev.detail?.ok !== false, false);
});
window.addEventListener("matick:live-events", ev => {
  for (const e of ev.detail || []) {
    if (!actual) {
      ultimoIdVisto = Math.max(ultimoIdVisto, e.id);
      if (ultimaTraza && e.meta?.solicitud_id === ultimaTraza.solicitudId && ultimaTraza.pasos.has(e.id)) { actual = ultimaTraza; try { paso(e); } finally { actual = null; } }   // actualización tardía
      continue;
    }
    if (actual.solicitudId && e.meta?.solicitud_id === actual.solicitudId) paso(e);
  }
});
window.addEventListener("matick:work-start", () => { if (actual) actual.desdeId = ultimoIdVisto; }, { capture: false });

/* ---------- panel derecho: tarea actual + mini navegador ---------- */
function construirPanel() {
  const feed = $("live-feed"); if (!feed || $("work-now")) return;
  const tarea = document.createElement("div"); tarea.id = "work-now"; tarea.className = "work-now idle";
  tarea.innerHTML = '<span class="wn-dot" aria-hidden="true"></span><div class="wn-text"><strong id="work-now-title">Sin tareas en curso</strong><small id="work-now-detail">Cuando le pidas algo, aquí ves en qué está trabajando.</small></div>';
  feed.parentNode.insertBefore(tarea, feed.previousElementSibling || feed);

  const nav = document.createElement("section"); nav.className = "mini-browser"; nav.id = "mini-browser";
  nav.innerHTML =
    '<div class="right-suggest-title mb-title"><span>Navegador</span><button type="button" id="mb-toggle" class="mb-btn" aria-expanded="true" title="Ocultar o mostrar">▾</button></div>' +
    '<div class="mb-body" id="mb-body">' +
    '<form class="mb-bar" id="mb-form"><button type="button" class="mb-btn" id="mb-back" title="Atrás">←</button>' +
    '<button type="button" class="mb-btn" id="mb-reload" title="Recargar">↻</button>' +
    '<input id="mb-url" type="text" spellcheck="false" placeholder="Escribe una dirección o búsqueda…" aria-label="Dirección">' +
    '<button type="button" class="mb-btn" id="mb-pop" title="Abrir en ventana grande">⧉</button></form>' +
    '<label class="mb-follow"><input type="checkbox" id="mb-follow" checked> Seguir lo que Matick abre</label>' +
    '<div class="mb-frame-wrap"><iframe id="mb-frame" title="Mini navegador" referrerpolicy="no-referrer" sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox"></iframe>' +
    '<div class="mb-empty" id="mb-empty">Mini navegador de Matick.<br>Algunos sitios (Google, bancos) no permiten verse aquí: usa ⧉ para abrirlos en ventana.</div></div></div>';
  const modelo = $("model-live");
  (modelo || feed).parentNode.insertBefore(nav, modelo ? modelo.nextSibling : feed.nextSibling);

  const historial = [];
  const frame = $("mb-frame"), url = $("mb-url");
  function normalizar(v) {
    v = String(v || "").trim(); if (!v) return "";
    if (/^https?:\/\//i.test(v)) return v;
    if (/^[\w-]+(\.[\w-]+)+(\/\S*)?$/.test(v)) return "https://" + v;
    return "https://duckduckgo.com/?q=" + encodeURIComponent(v);
  }
  window.matickNavegar = function (v, guardar = true) {
    const destino = normalizar(v); if (!destino) return;
    if (guardar) historial.push(destino);
    url.value = destino; frame.src = destino; $("mb-empty").hidden = true;
    abrirSeccion(true);
  };
  $("mb-form").addEventListener("submit", e => { e.preventDefault(); window.matickNavegar(url.value); });
  url.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); window.matickNavegar(url.value); } });
  $("mb-reload").addEventListener("click", () => { if (frame.src) frame.src = frame.src; });
  $("mb-back").addEventListener("click", () => { if (historial.length > 1) { historial.pop(); window.matickNavegar(historial[historial.length - 1], false); } });
  $("mb-pop").addEventListener("click", () => { const d = normalizar(url.value) || frame.src; if (d) window.open(d, "_blank", "noopener"); });
  function abrirSeccion(abrir) {
    $("mb-body").hidden = !abrir; $("mb-toggle").textContent = abrir ? "▾" : "▸"; $("mb-toggle").setAttribute("aria-expanded", String(abrir));
    try { localStorage.setItem("matick-mini-browser", abrir ? "1" : "0"); } catch { }
  }
  $("mb-toggle").addEventListener("click", () => abrirSeccion($("mb-body").hidden));
  let abierto = true; try { abierto = localStorage.getItem("matick-mini-browser") !== "0"; } catch { }
  abrirSeccion(abierto);
}

function navegarSiHayUrl(texto) {
  const m = String(texto).match(/https?:\/\/[^\s"'<>)\]]+/i);
  if (m && $("mb-follow")?.checked && window.matickNavegar) window.matickNavegar(m[0]);
}

function tareaPanel(fin) {
  const box = $("work-now"); if (!box) return;
  const t = $("work-now-title"), d = $("work-now-detail");
  if (actual) {
    box.className = "work-now activo";
    const ult = [...actual.pasos.values()].pop();
    t.textContent = "Trabajando · " + seg(Date.now() - actual.inicio);
    d.textContent = ult ? ult.querySelector(".wt-name").textContent : "Pensando…";
  } else if (fin) {
    box.className = "work-now " + (fin.startsWith("Listo") ? "listo" : "fallo");
    t.textContent = fin; d.textContent = "La respuesta está en el chat.";
  }
}

construirPanel();

/* ---------- panel derecho en pestañas: En vivo · Navegador · Sistema ---------- */
(function pestanas() {
  const bar = document.querySelector(".rightbar"); if (!bar || bar.querySelector(".right-tabs")) return;
  const grupos = {
    vivo: ["#work-now", ".live-title", ".live-feed-wrap", "#live-feed", "#model-live"],
    nav: ["#mini-browser"],
    sistema: [".right-connection", ".right-quick-grid", ".right-state-panel"],
  };
  // Los títulos «Accesos rápidos» y «Estado del sistema» van con Sistema.
  bar.querySelectorAll(".right-suggest-title:not(.live-title):not(.mb-title)").forEach(t => t.dataset.tab = "sistema");
  for (const [tab, sels] of Object.entries(grupos)) for (const s of sels) bar.querySelectorAll(s).forEach(e => e.dataset.tab = tab);
  const tabs = document.createElement("div"); tabs.className = "right-tabs"; tabs.setAttribute("role", "tablist");
  const nombres = { vivo: "En vivo", nav: "Navegador", sistema: "Sistema" };
  for (const [id, txt] of Object.entries(nombres)) {
    const b = document.createElement("button"); b.type = "button"; b.dataset.rt = id; b.textContent = txt; b.setAttribute("role", "tab");
    b.addEventListener("click", () => { elegir(id); compactar(false); }); tabs.append(b);
  }
  const contraer = document.createElement("button"); contraer.type = "button"; contraer.className = "right-tabs-collapse";
  contraer.addEventListener("click", () => compactar(!bar.classList.contains("panel-pestanas-contraido")));
  tabs.append(contraer);
  function compactar(estado) {
    bar.classList.toggle("panel-pestanas-contraido", estado);
    const nombre = nombres[bar.dataset.rtab] || "panel";
    contraer.textContent = estado ? "⌄" : "⌃";
    contraer.title = (estado ? "Mostrar " : "Contraer ") + nombre;
    contraer.setAttribute("aria-label", contraer.title);
    contraer.setAttribute("aria-expanded", String(!estado));
    try { localStorage.setItem("matick-right-content-collapsed", estado ? "1" : "0"); } catch { }
    window.dispatchEvent(new Event("resize"));
  }
  bar.querySelector(".right-head").after(tabs);
  const mbt = bar.querySelector(".mb-title"); if (mbt) mbt.hidden = true;   // la pestaña ya dice «Navegador»
  function elegir(id) {
    bar.dataset.rtab = id;
    tabs.querySelectorAll("[data-rt]").forEach(b => b.setAttribute("aria-selected", String(b.dataset.rt === id)));
    if (id === "nav") { const body = document.getElementById("mb-body"); if (body && body.hidden) document.getElementById("mb-toggle")?.click(); }
    try { localStorage.setItem("matick-right-tab", id); } catch { }
  }
  let inicial = "vivo"; try { inicial = localStorage.getItem("matick-right-tab") || "vivo"; } catch { }
  elegir(nombres[inicial] ? inicial : "vivo");
  let contraido = false; try { contraido = localStorage.getItem("matick-right-content-collapsed") === "1"; } catch { }
  compactar(contraido);
  // Si Matick abre una página mientras trabajas, mostrar la pestaña Navegador.
  const navegar = window.matickNavegar;
  if (navegar) window.matickNavegar = (v, g) => { navegar(v, g); elegir("nav"); };
})();

/* ---------- botón para ensanchar el panel derecho (navegar más cómodo) ---------- */
(function ensanchar() {
  const shell = document.querySelector(".shell"), head = document.querySelector(".rightbar .right-head");
  if (!shell || !head || document.getElementById("right-wide")) return;
  const b = document.createElement("button"); b.type = "button"; b.id = "right-wide"; b.className = "panel-collapse right-wide-btn";
  const pintar = on => { b.textContent = on ? "⤡" : "⤢"; b.title = on ? "Volver al tamaño normal" : "Ampliar el panel (navegador más grande)"; b.setAttribute("aria-label", b.title); b.setAttribute("aria-pressed", String(on)); };
  const aplicar = (on, guardar) => {
    shell.classList.toggle("right-wide", on); pintar(on);
    if (on && document.querySelector(".rightbar")?.dataset.rtab !== "nav") document.querySelector('.right-tabs [data-rt="nav"]')?.click();
    if (guardar) try { localStorage.setItem("matick-right-wide", on ? "1" : "0"); } catch { }
  };
  b.addEventListener("click", () => aplicar(!shell.classList.contains("right-wide"), true));
  const cerrar = document.getElementById("right-collapse"); (cerrar || head.lastChild).before(b);
  let on = false; try { on = localStorage.getItem("matick-right-wide") === "1"; } catch { }
  pintar(on); if (on) shell.classList.add("right-wide");
})();

/* ---------- navegador real: Chromium nativo de Matick sobre el recuadro (sin bloqueos de iframe) ---------- */
(function nativo() {
  const C = window.CefSharp;
  if (!C || typeof C.PostMessage !== "function") return;   // fuera de Matick (navegador normal) se queda el iframe
  const wrap = document.querySelector(".mb-frame-wrap"), frame = document.getElementById("mb-frame"), url = document.getElementById("mb-url");
  if (!wrap || !frame || !url) return;
  const enviar = o => { try { C.PostMessage(JSON.stringify(Object.assign({ tipo: "nav" }, o))); } catch { } };
  frame.hidden = true;
  const vacio = document.getElementById("mb-empty");
  if (vacio) vacio.textContent = "Escribe una dirección o búsqueda arriba. Este es un Chromium real: carga Google, YouTube y cualquier sitio.";
  let abierto = false;
  const orig = window.matickNavegar;
  window.matickNavegar = (v, g) => {
    orig(v, g); frame.removeAttribute("src"); frame.hidden = true;
    abierto = true; if (vacio) vacio.hidden = true;
    enviar({ accion: "ir", url: url.value }); zona();
  };
  const urlSegura = v => {
    try {
      let raw = String(v || "").trim();
      if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(raw)) raw = "https://" + raw;
      const u = new URL(raw);
      return (u.protocol === "https:" || u.protocol === "http:") ? u.href : "";
    } catch { return ""; }
  };
  const hostDe = v => { try { return new URL(v).hostname.toLowerCase(); } catch { return ""; } };
  window.matickNuevaPestana = v => {
    const destino = urlSegura(v); if (!destino) return;
    abierto = true; if (vacio) vacio.hidden = true;
    frame.removeAttribute("src"); frame.hidden = true;
    enviar({ accion: "nueva", url: destino }); zona();
  };
  window.matickAbrirPestana = v => {
    const destino = urlSegura(v); if (!destino) return false;
    const host = hostDe(destino);
    const i = itemsPestanas.findIndex(p => hostDe(p.url || "") === host);
    if (i >= 0) {
      abierto = true; if (vacio) vacio.hidden = true;
      enviar({ accion: "pestana", indice: i });
      itemsPestanas = itemsPestanas.map((p, j) => ({ ...p, activa: j === i }));
      zona();
    } else if (!itemsPestanas.length) {
      window.matickNavegar(destino);
      itemsPestanas = [{ titulo: host, url: destino, activa: true }];
    } else {
      window.matickNuevaPestana(destino);
      itemsPestanas = [...itemsPestanas.map(p => ({ ...p, activa: false })), { titulo: host, url: destino, activa: true }];
    }
    return true;
  };
  const cap = (id, fn) => document.getElementById(id)?.addEventListener("click", e => { e.stopImmediatePropagation(); fn(); }, true);
  cap("mb-back", () => enviar({ accion: "atras" }));
  cap("mb-reload", () => enviar({ accion: "recargar" }));
  // Pestañas: varias páginas abiertas a la vez, cada una con ✕ para cerrarla y ＋ para abrir otra.
  const tira = document.createElement("div"); tira.className = "mb-tabs"; tira.setAttribute("role", "tablist"); tira.setAttribute("aria-label", "Pestañas del navegador");
  const lista = document.createElement("div"); lista.className = "mb-tabs-lista";
  let itemsPestanas = [];
  const mas = document.createElement("button"); mas.type = "button"; mas.className = "mb-tab-nueva"; mas.textContent = "＋";
  mas.title = "Nueva pestaña"; mas.setAttribute("aria-label", "Nueva pestaña");
  mas.addEventListener("click", () => { abierto = true; if (vacio) vacio.hidden = true; url.value = ""; enviar({ accion: "nueva" }); zona(); url.focus(); });
  tira.append(lista, mas);
  document.getElementById("mb-form")?.before(tira);
  // Zoom de la página (50 % – 150 %) y pantalla completa dentro de la ventana de Matick.
  const herr = document.createElement("div"); herr.className = "mb-herramientas";
  const boton = (txt, titulo, fn, clase = "") => { const b = document.createElement("button"); b.type = "button"; b.className = "mb-herr " + clase; b.textContent = txt;
    b.title = titulo; b.setAttribute("aria-label", titulo); b.addEventListener("click", fn); return b; };
  let zoomPct = 100;
  const pintarZoom = p => { zoomPct = p; zoomTxt.textContent = Math.round(p) + "%"; menos.disabled = p <= 50; masZ.disabled = p >= 150; };
  const pedirZoom = p => { p = Math.max(50, Math.min(150, Math.round(p / 10) * 10)); pintarZoom(p); enviar({ accion: "zoom", porcentaje: p }); };
  const menos = boton("−", "Alejar (zoom −10 %)", () => pedirZoom(zoomPct - 10));
  const zoomTxt = boton("100%", "Volver al 100 %", () => pedirZoom(100), "mb-zoom-num");
  const masZ = boton("+", "Acercar (zoom +10 %)", () => pedirZoom(zoomPct + 10));
  const grupoZoom = document.createElement("div"); grupoZoom.className = "mb-zoom"; grupoZoom.setAttribute("role", "group"); grupoZoom.setAttribute("aria-label", "Zoom de la página");
  grupoZoom.append(menos, zoomTxt, masZ);
  const mini = document.getElementById("mini-browser");
  const lugar = document.createComment("lugar del navegador");
  const completoBtn = boton("⛶ Pantalla completa", "Ver el navegador en toda la ventana de Matick (Esc para regresar)", () => completo(!document.body.classList.contains("nav-completo")), "mb-completo");
  function completo(on) {
    if (!mini) return;
    if (on && !document.body.classList.contains("nav-completo")) {
      mini.before(lugar); document.body.append(mini);           // sale del panel: así ocupa toda la ventana sin importar el diseño
      document.body.classList.add("nav-completo"); mini.classList.add("nav-completo");
      const body = document.getElementById("mb-body"); if (body?.hidden) document.getElementById("mb-toggle")?.click();
    } else if (!on && document.body.classList.contains("nav-completo")) {
      document.body.classList.remove("nav-completo"); mini.classList.remove("nav-completo");
      if (lugar.parentNode) { lugar.replaceWith(mini); }
    }
    completoBtn.textContent = on ? "⤡ Regresar al panel" : "⛶ Pantalla completa";
    completoBtn.setAttribute("aria-pressed", String(on));
    zona(); setTimeout(zona, 60); setTimeout(zona, 300);
  }
  document.addEventListener("keydown", e => { if (e.key === "Escape" && document.body.classList.contains("nav-completo")) completo(false); });
  herr.append(grupoZoom, completoBtn);
  document.getElementById("mb-form")?.after(herr);
  function pintarPestanas(items) {
    itemsPestanas = Array.isArray(items) ? items : [];
    lista.replaceChildren();
    items.forEach((p, i) => {
      const t = document.createElement("div"); t.className = "mb-tab" + (p.activa ? " activa" : ""); t.setAttribute("role", "tab");
      t.setAttribute("aria-selected", String(!!p.activa)); t.title = (p.titulo || "") + (p.url ? "\n" + p.url : "");
      const nombre = document.createElement("button"); nombre.type = "button"; nombre.className = "mb-tab-nombre"; nombre.textContent = p.titulo || "Nueva pestaña";
      nombre.addEventListener("click", () => enviar({ accion: "pestana", indice: i }));
      const x = document.createElement("button"); x.type = "button"; x.className = "mb-tab-cerrar"; x.textContent = "✕";
      x.title = "Cerrar pestaña"; x.setAttribute("aria-label", "Cerrar pestaña " + (p.titulo || ""));
      x.addEventListener("click", ev => { ev.stopPropagation(); enviar({ accion: "cerrar", indice: i }); });
      t.append(nombre, x); lista.append(t);
    });
    tira.classList.toggle("vacia", !items.length);
    zona();
  }
  window.addEventListener("matick:nav-nativo", e => {
    const d = e.detail || {};
    if (d.clave === "pestanas") { try { pintarPestanas(JSON.parse(d.valor || "[]")); } catch { } return; }
    if (d.clave === "zoom") { const p = Number(d.valor); if (p >= 50 && p <= 150) pintarZoom(p); return; }
    if (d.clave === "vacio") { abierto = false; url.value = ""; if (vacio) vacio.hidden = false; zona(); return; }
    if (d.clave === "url" && d.valor && d.valor !== "about:blank" && document.activeElement !== url) url.value = d.valor;
    // Si la página la abrió Matick (no la persona), también hay que mostrar el Chromium nativo.
    if ((d.clave === "url" && d.valor && d.valor !== "about:blank") || (d.clave === "control" && d.valor === "ir")) { abierto = true; if (vacio) vacio.hidden = true; zona(); }
    if (d.clave === "cargando") wrap.classList.toggle("cargando", d.valor === "1");
  });
  // Mantener el Chromium nativo exactamente sobre el recuadro, y ocultarlo cuando algo de la interfaz debe verse encima.
  let pend = 0, ultimaZona = "";
  function zona() {
    if (pend) return;
    pend = requestAnimationFrame(() => {
      pend = 0;
      const bar = document.querySelector(".rightbar"), r = wrap.getBoundingClientRect();
      const tapado = document.querySelector("dialog[open]") || document.querySelector(".side-pop") ||
        [...document.querySelectorAll(".home-tools-menu")].some(m => !m.hidden);
      const enCompleto = document.body.classList.contains("nav-completo");
      const visible = abierto && !tapado && document.visibilityState === "visible" &&
        (enCompleto || (bar?.dataset.rtab === "nav" && !document.querySelector(".shell")?.classList.contains("right-collapsed"))) &&
        !document.getElementById("mb-body")?.hidden && r.width > 20 && r.height > 20;
      const z = { accion: "zona", visible, x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height), dpr: window.devicePixelRatio || 1 };
      const k = JSON.stringify(z); if (k === ultimaZona) return; ultimaZona = k; enviar(z);   // solo si cambió
    });
  }
  new ResizeObserver(zona).observe(wrap);
  addEventListener("resize", zona);
  document.addEventListener("visibilitychange", zona);
  new MutationObserver(zona).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["open", "hidden", "data-rtab", "class"] });
  document.querySelector(".shell")?.addEventListener("transitionend", zona);
})();


/* ---------- control del PC (borde amarillo) y navegador usado por el modelo ---------- */
(function controlYNavegador() {
  const C = window.CefSharp, puente = C && typeof C.PostMessage === "function";
  const enviar = o => { if (puente) try { C.PostMessage(JSON.stringify(o)); } catch { } };
  let vistos = 0;
  window.addEventListener("matick:live-events", ev => {
    for (const e of ev.detail || []) {
      if (e.id <= vistos) continue; vistos = Math.max(vistos, e.id);
      const m = e.meta || {};
      if (e.tipo === "herramienta" && m.control_pc) enviar({ tipo: "control", activo: true, segundos: 25,
        ...(Number.isInteger(m.monitor) ? {monitor:m.monitor} : {}), cursor: false });
      if (e.tipo === "herramienta" && m.navegar && window.matickNavegar) {
        document.querySelector('.right-tabs [data-rt="nav"]')?.click();
        window.matickNavegar(m.navegar);
      }
    }
  });
  window.addEventListener("matick:work-end", () => enviar({ tipo: "control", activo: false }));
  // Presionaste Esc: Matick deja de usar tu computadora (el servidor termina la tarea en el siguiente paso).
  window.addEventListener("matick:control-detenido", () => {
    const aviso = document.createElement("div");
    aviso.className = "control-detenido"; aviso.setAttribute("role", "status");
    aviso.textContent = "Detuviste a Matick con Esc: ya no está usando tu computadora.";
    document.body.append(aviso); setTimeout(() => aviso.remove(), 4200);
  });
})();

/* ---------- Tareas en segundo plano (pestaña Sistema), como en Claude, en español ---------- */
(function tareasFondo() {
  const bar = document.querySelector(".rightbar"); if (!bar) return;
  const caja = document.createElement("section"); caja.className = "bg-tasks"; caja.dataset.tab = "sistema";
  caja.innerHTML =
    '<div class="bg-head"><strong>Tareas en segundo plano</strong>' +
    '<button type="button" class="bg-btn" id="bg-clear" title="Limpiar las finalizadas" aria-label="Limpiar las finalizadas">🗑</button></div>' +
    '<div class="bg-group" data-g="run"><button type="button" class="bg-gtitle" aria-expanded="true"><span class="bg-caret">▾</span> En ejecución <span class="bg-n" id="bg-n-run">0</span></button><div class="bg-list" id="bg-run"></div></div>' +
    '<div class="bg-group" data-g="done"><button type="button" class="bg-gtitle" aria-expanded="true"><span class="bg-caret">▾</span> Finalizado <span class="bg-n" id="bg-n-done">0</span></button><div class="bg-list" id="bg-done"></div>' +
    '<button type="button" class="bg-more" id="bg-more" hidden>Mostrar más</button></div>' +
    '<p class="bg-empty" id="bg-empty">Aquí verás cada cosa que Matick hace por ti: buscar, abrir, leer, controlar el PC o navegar.</p>';
  const ancla = bar.querySelector(".right-connection");
  if (ancla) ancla.before(caja); else bar.querySelector(".right-tabs")?.after(caja);
  if (bar.dataset.rtab && bar.dataset.rtab !== "sistema") { /* la regla CSS de pestañas la oculta */ }

  const tareas = [];   // {id, nombre, detalle, estado: "corriendo"|"ok"|"fallo"|"detenido", t, fin}
  let limite = 8, vistos = 0;
  const seg = ms => { const s = Math.max(0, Math.round(ms / 1000)); return s < 60 ? s + " s" : Math.floor(s / 60) + " min " + (s % 60) + " s"; };
  const nombreTarea = e => {
    const h = (String(e.texto).match(/«([^»]+)»/) || [])[1] || "acción";
    const accion = (String(e.texto).match(/\(([^)]+)\)/) || [])[1] || "";
    return accion ? accion.charAt(0).toUpperCase() + accion.slice(1) : "Usar " + h;
  };
  function fila(t) {
    const d = document.createElement("details"); d.className = "bg-item " + t.estado;
    const s = document.createElement("summary");
    const n = document.createElement("span"); n.className = "bg-name"; n.textContent = t.nombre;
    const est = document.createElement("span"); est.className = "bg-state";
    est.textContent = t.estado === "corriendo" ? seg(Date.now() - t.t) : t.estado === "fallo" ? "Fallido" : t.estado === "detenido" ? "Detenido" : seg((t.fin || Date.now()) - t.t);
    s.append(n, est);
    const pre = document.createElement("pre"); pre.className = "bg-detail"; pre.textContent = t.detalle;
    d.append(s, pre); return d;
  }
  function pintar() {
    const run = tareas.filter(t => t.estado === "corriendo"), done = tareas.filter(t => t.estado !== "corriendo").reverse();
    document.getElementById("bg-n-run").textContent = run.length;
    document.getElementById("bg-n-done").textContent = done.length;
    const lr = document.getElementById("bg-run"), ld = document.getElementById("bg-done");
    const abiertos = new Set([...caja.querySelectorAll(".bg-item[open]")].map(x => x.dataset.id));
    lr.replaceChildren(...run.map(t => { const f = fila(t); f.dataset.id = t.id; f.open = abiertos.has(String(t.id)); return f; }));
    ld.replaceChildren(...done.slice(0, limite).map(t => { const f = fila(t); f.dataset.id = t.id; f.open = abiertos.has(String(t.id)); return f; }));
    document.getElementById("bg-more").hidden = done.length <= limite;
    caja.querySelector('[data-g="run"]').hidden = !run.length;
    caja.querySelector('[data-g="done"]').hidden = !done.length;
    document.getElementById("bg-empty").hidden = tareas.length > 0;
  }
  window.addEventListener("matick:live-events", ev => {
    let cambio = false;
    for (const e of ev.detail || []) {
      if (e.id <= vistos) continue; vistos = Math.max(vistos, e.id);
      if (e.tipo === "herramienta") {
        tareas.push({ id: e.id, herramienta: (String(e.texto).match(/«([^»]+)»/) || [])[1], nombre: nombreTarea(e), detalle: e.texto, estado: "corriendo", t: Date.now() });
        cambio = true;
      } else if (e.tipo === "resultado" || e.tipo === "error") {
        const h = (String(e.texto).match(/«([^»]+)»/) || [])[1];
        const t = [...tareas].reverse().find(x => x.estado === "corriendo" && (!h || x.herramienta === h)) || [...tareas].reverse().find(x => x.estado === "corriendo");
        if (t) { t.estado = e.tipo === "error" || /error|no se pudo|denegad/i.test(e.texto.slice(0, 160)) ? "fallo" : "ok"; t.fin = Date.now(); t.detalle += "\n\n" + e.texto; cambio = true; }
      }
    }
    while (tareas.length > 200) tareas.shift();
    if (cambio) pintar();
  });
  // Al terminar el turno, lo que siga «corriendo» queda como detenido.
  window.addEventListener("matick:work-end", () => { for (const t of tareas) if (t.estado === "corriendo") { t.estado = "detenido"; t.fin = Date.now(); } pintar(); });
  document.getElementById("bg-clear").addEventListener("click", () => { for (let i = tareas.length - 1; i >= 0; i--) if (tareas[i].estado !== "corriendo") tareas.splice(i, 1); limite = 8; pintar(); });
  document.getElementById("bg-more").addEventListener("click", () => { limite += 10; pintar(); });
  caja.querySelectorAll(".bg-gtitle").forEach(b => b.addEventListener("click", () => {
    const g = b.parentElement, abierto = b.getAttribute("aria-expanded") !== "true";
    b.setAttribute("aria-expanded", String(abierto)); g.classList.toggle("plegado", !abierto);
  }));
  setInterval(() => { if (tareas.some(t => t.estado === "corriendo")) pintar(); }, 1000);
  pintar();
})();

/* ---------- plan en vivo (herramienta plan_tareas): lo hecho y lo que falta, arriba del trabajo ---------- */
(function planEnVivo() {
  const ICO = { hecho: "✓", en_curso: "", pendiente: "" };
  function pintarPlan(destino, pasos) {
    let box = destino.querySelector(":scope > .wt-plan");
    if (!box) { box = document.createElement("div"); box.className = "wt-plan"; destino.querySelector(":scope > summary").after(box); }
    const hechos = pasos.filter(p => p.estado === "hecho").length;
    box.replaceChildren();
    const head = document.createElement("div"); head.className = "wp-head";
    head.innerHTML = '<span>Plan</span><span class="wp-count"></span>';
    head.querySelector(".wp-count").textContent = hechos + " de " + pasos.length;
    const barra = document.createElement("div"); barra.className = "wp-bar";
    const lleno = document.createElement("span"); lleno.style.width = Math.round(100 * hechos / pasos.length) + "%"; barra.append(lleno);
    const ol = document.createElement("ol"); ol.className = "wp-steps";
    for (const p of pasos) {
      const li = document.createElement("li"); li.className = "wp-step " + p.estado;
      const ic = document.createElement("span"); ic.className = "wp-ico"; ic.textContent = ICO[p.estado] || "";
      const tx = document.createElement("span"); tx.className = "wp-text"; tx.textContent = p.texto;
      li.append(ic, tx); ol.append(li);
    }
    box.append(head, barra, ol);
  }
  window.addEventListener("matick:live-events", ev => {
    for (const e of ev.detail || []) {
      if (e.tipo !== "plan" || !Array.isArray(e.meta?.pasos)) continue;
      const traza = (actual && actual.el) || [...document.querySelectorAll(".work-trace")].pop();
      if (traza) { pintarPlan(traza, e.meta.pasos); }
      const enCurso = e.meta.pasos.find(p => p.estado === "en_curso");
      const d = document.getElementById("work-now-detail");
      if (d && enCurso) d.textContent = "Paso actual: " + enCurso.texto;
    }
  });
})();
// Al terminar, la traza queda plegada; al abrirla se ve el plan primero y el botón «Ver pasos».
window.addEventListener("matick:work-end", () => {
  const traza = [...document.querySelectorAll(".work-trace")].pop();
  if (!traza || !traza.querySelector(".wt-plan")) return;
  traza.open = false; traza.classList.add("solo-plan");
  if (!traza.querySelector(".wt-ver-pasos")) {
    const b = document.createElement("button"); b.type = "button"; b.className = "wt-ver-pasos"; b.textContent = "Ver pasos ▾";
    b.addEventListener("click", () => { const s = traza.classList.toggle("solo-plan"); b.textContent = s ? "Ver pasos ▾" : "Ocultar pasos ▴"; });
    traza.querySelector(".wt-plan").after(b);
  }
});

/* ---------- tarjeta compacta de modelos auxiliares (arriba del modelo cargado, en «En vivo»):
   Embedding Gemma 2 + Modelo de Decisión, con la última decisión en barras en tiempo real ---------- */
(function tarjetaEmbeddings() {
  const modelo = document.getElementById("model-live"); if (!modelo || document.getElementById("emb-live")) return;
  const card = document.createElement("div"); card.id = "emb-live"; card.className = "emb-live"; card.dataset.tab = "vivo";
  card.innerHTML =
    '<div class="emb-live-head"><strong>Motores auxiliares</strong><small id="emb-live-actualizado">Consultando estado…</small></div>' +
    '<div id="emb-live-body" class="emb-live-body">' +
    '<div class="ml-fila dec" id="dec-fila" title="Clic secundario para cambiar Modelo de Decisión (NPU / GPU)"><span class="emb-dot" aria-hidden="true"></span><strong class="ml-nombre" id="dec-nombre">Decisión</strong><span class="emb-badge" id="dec-badge"></span><small class="ml-detalle" id="dec-detail">Consultando…</small>' +
    '<button type="button" class="ml-detalles-btn" aria-expanded="false" aria-controls="dec-panel">Detalles</button></div>' +
    '<div class="emb-more-grid ml-panel" id="dec-panel" hidden><div id="dec-more"></div></div>' +
    '<div class="dec-barras" id="dec-barras" hidden><small class="emb-decision-rel" id="emb-decision-rel" hidden></small></div>' +
    '<div class="ml-fila" id="emb-fila" title="Clic secundario para elegir CPU, NPU o GPU"><span class="emb-dot" aria-hidden="true"></span><strong class="ml-nombre">Embedding Gemma 2</strong><span class="emb-badge" id="emb-badge"></span><small class="ml-detalle" id="emb-detail">Consultando…</small>' +
    '<button type="button" class="ml-detalles-btn" aria-expanded="false" aria-controls="emb-panel">Detalles</button></div>' +
    '<div class="emb-more-grid ml-panel" id="emb-panel" hidden><div id="emb-more"></div></div></div>';
  modelo.before(card);
  const fila = document.getElementById("emb-fila"), filaDec = document.getElementById("dec-fila"), barras = document.getElementById("dec-barras");
  card.querySelectorAll(".ml-detalles-btn").forEach(boton => {
    boton.addEventListener("click", ev => {
      ev.stopPropagation();
      const panel = document.getElementById(boton.getAttribute("aria-controls"));
      const abrir = panel.hidden;
      panel.hidden = !abrir;
      boton.setAttribute("aria-expanded", String(abrir));
      boton.textContent = abrir ? "Ocultar detalles" : "Detalles";
      if (abrir) requestAnimationFrame(() => panel.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    });
  });
  const fmt = n => Number(n || 0).toLocaleString("es-MX");
  const NOMBRES = { conversacion: "Conversación", razonamiento: "Razonamiento", trabajo: "Trabajo", codigo: "Programación", multimedia: "Fotos y videos", web: "Web" };
  const relacion = document.getElementById("emb-decision-rel");
  let ultimaT = 0;
  function pintarDetalles(id, filas) {
    const contenedor = document.getElementById(id);
    if (!contenedor) return;
    contenedor.replaceChildren();
    const lista = document.createElement("dl"); lista.className = "emb-detail-list";
    for (const [etiqueta, valor] of filas) {
      if (valor === undefined || valor === null || valor === "") continue;
      const termino = document.createElement("dt"); termino.textContent = etiqueta;
      const dato = document.createElement("dd"); dato.textContent = String(valor);
      lista.append(termino, dato);
    }
    contenedor.append(lista);
  }
  function actualizarMarca() {
    const marca = document.getElementById("emb-live-actualizado");
    if (marca) marca.textContent = "Actualizado " + new Date().toLocaleTimeString("es-MX", { hour12: false });
  }
  function pintarDecision(u) {
    if (!u || !u.probabilidades || (u.t && u.t <= ultimaT)) return;
    const marca = Number(u.t) || Date.now() / 1000;
    ultimaT = Math.max(ultimaT, marca);
    barras.replaceChildren(); barras.hidden = false;
    for (const [k, v] of Object.entries(u.probabilidades).sort((a, b) => b[1] - a[1]).slice(0, 6)) {
      const f = document.createElement("div"); f.className = "dec-barra" + (k === u.tipo ? " top" : "");
      const n = document.createElement("span"); n.className = "dec-nom"; n.textContent = NOMBRES[k] || k;
      const b = document.createElement("span"); b.className = "dec-pista";
      const l = document.createElement("span"); l.style.width = Math.max(3, Math.round(v * 100)) + "%"; b.append(l);
      const p = document.createElement("span"); p.className = "dec-pct"; p.textContent = Math.round(v * 100) + " %";
      f.append(n, b, p); barras.append(f);
    }
    const m = document.createElement("small"); m.className = "dec-motivo";
    m.textContent = (u.usada ? "✓ " : "· ") + (NOMBRES[u.tipo] || u.tipo || "Decisión") +
      " → " + (u.final || NOMBRES[u.tipo] || u.tipo) +
      (u.confianza != null ? " · " + Math.round(Number(u.confianza) * 100) + "% confianza" : "") +
      (u.ms != null ? " · " + Math.round(Number(u.ms)) + " ms" : "");
    m.title = m.textContent; barras.append(m);
    const motorDecision = String(u.motor || "");
    relacion.hidden = !motorDecision;
    relacion.textContent = /embedding\s*gemma|embeddinggemma/i.test(motorDecision)
      ? "Embedding Gemma 2 → Modelo de Decisión (motor usado)"
      : "Motor: " + motorDecision + " · Embedding Gemma no confirmado";
    barras.append(relacion);
  }
  window.addEventListener("matick:decision", ev => {
    const d = ev.detail || {}, c = d.config || {};
    const activo = d.instalado && c.activo && c.modo !== "apagado";
    const backendReal = String(d.dispositivo || d.backend || "").toLowerCase();
    const backend = backendReal === "cuda" ? "gpu" : backendReal;
    const nombreBackend = backend === "npu" ? (d.npu_nombre || "NPU Intel AI Boost") :
      backend === "gpu" ? "GPU" : backend === "cpu" ? "CPU" :
      (c.dispositivo === "npu" ? "NPU seleccionado" : "Acelerador automático");
    filaDec.classList.toggle("cargado", !!d.cargado);
    filaDec.classList.toggle("usando", !!d.usando);
    filaDec.classList.toggle("apagado", !activo);
    filaDec.dataset.backend = backend || "auto";
    const nom = document.getElementById("dec-nombre");
    if (nom) nom.textContent = d.modelo_nombre || d.nombre || "Decisión";
    document.getElementById("dec-badge").textContent = !d.instalado ? "No instalado" :
      !activo ? "Pausado" : d.cargando ? ("Cargando " + nombreBackend + "…") :
      d.error && !d.cargado ? "Error" : d.usando ? (nombreBackend + " · Trabajando") :
      d.cargado ? (nombreBackend + " · Listo") : (nombreBackend + " · En espera");
    const partes = [];
    if (d.cargado) {
      if (backend === "npu") partes.push(nombreBackend + " · 0 MB VRAM");
      else if (backend === "gpu") partes.push("GPU" + (d.vram_mb ? " " + fmt(d.vram_mb) + " MB" : "") + (d.cuant_4bit ? " · 4-bit" : ""));
      else if (backend === "cpu") partes.push("CPU · 0 MB VRAM");
    } else if (d.cargando) {
      partes.push("Cargando en " + nombreBackend + "…");
    }
    if (d.usando) partes.push("Inferencia en curso");
    if (d.llamadas) partes.push(fmt(d.llamadas) + " dec. · prom. " + Math.round(d.ms_promedio || 0) + " ms");
    if (activo) partes.push("modo " + c.modo);
    const det = document.getElementById("dec-detail");
    det.textContent = d.error && !d.cargado ? d.error : (partes.join(" · ") || "Clic secundario: elegir NPU o GPU");
    det.title = det.textContent;
    if (!d.usando) pintarDecision(d.ultima);
    const ultima = d.ultima || {};
    pintarDetalles("dec-more", [
      ["Estado real", d.usando ? "Inferencia activa" : d.cargando ? "Cargando modelo" : d.cargado ? "Modelo cargado" : d.instalado ? "En espera" : "No instalado"],
      ["Modelo", d.modelo_nombre || d.nombre],
      ["Identificador", d.modelo_id],
      ["Motor de la última decisión", ultima.motor || d.modelo_nombre || d.modelo_id],
      ["Dispositivo configurado", c.dispositivo || backend || "auto"],
      ["Acelerador real", d.usando ? nombreBackend + " · inferencia activa" : d.cargado ? nombreBackend + " · worker activo" : "Sin worker ni inferencia activa"],
      ["Ruta de ejecución", d.cargado ? (backend === "npu" ? "OpenVINO → Intel AI Boost" : backend === "gpu" ? "Worker GPU/CUDA" : "Worker CPU") : "Se confirmará al cargar"],
      ["NPU", backend === "npu" ? (d.npu_nombre || "Intel AI Boost · 0 MB VRAM") : undefined],
      ["VRAM", backend === "npu" || backend === "cpu" ? "0 MB" : d.vram_mb ? fmt(d.vram_mb) + " MB" : undefined],
      ["Cuantización", c.cuantizacion || (d.cuant_4bit ? "4-bit" : undefined)],
      ["Modo", c.modo],
      ["Umbral", c.umbral],
      ["Llamadas", d.llamadas],
      ["Latencia última / promedio", (d.ms_ultimo != null ? Math.round(d.ms_ultimo) : "—") + " / " + Math.round(d.ms_promedio || 0) + " ms"],
      ["Última clasificación", ultima.tipo ? (NOMBRES[ultima.tipo] || ultima.tipo) + " → " + (ultima.final || "") : undefined],
      ["Confianza", ultima.confianza != null ? Math.round(Number(ultima.confianza) * 100) + "%" : undefined],
      ["Motivo", ultima.motivo],
      ["Error", d.error],
    ]);
    actualizarMarca();
  });
  window.addEventListener("matick:live-events", ev => {
    for (const e of ev.detail || []) if (e.meta && e.meta.decision) pintarDecision(e.meta.decision);
  });
  window.addEventListener("matick:embeddings", ev => {
    const d = ev.detail || {}, ix = d.indice || {};
    const backend = String(d.backend || d.dispositivo || "gpu").toLowerCase();
    const etqDev = backend === "npu" ? (d.npu_nombre || "Intel AI Boost") :
      backend === "cpu" ? "CPU" : backend === "gpu" ? "GPU" : "acelerador requerido";
    const cfgAuto = String(d.dispositivo_config || "auto") === "auto";
    fila.dataset.backend = backend;
    fila.classList.toggle("usando", !!d.usando);
    fila.classList.toggle("cargado", !!d.cargado);
    fila.classList.toggle("apagado", !d.disponible);
    document.getElementById("emb-badge").textContent = !d.disponible ? "No disponible" :
      d.cargando ? ("Cargando " + etqDev + "…") :
      d.usando ? (etqDev + " · Inferencia") :
      d.error && !d.cargado ? "Error" :
      d.cargado ? (etqDev + " · Listo") :
      ("En espera · " + (cfgAuto ? "Auto (" + etqDev + ")" : etqDev));
    const partes = [];
    if (backend === "npu") partes.push(etqDev + " · NPU · 0 MB VRAM");
    else if (backend === "cpu") partes.push("CPU · 0 MB VRAM");
    else if (d.cargado) partes.push("GPU RTX 5060");
    if (ix.archivos_indexados) partes.push(fmt(ix.archivos_indexados) + " archivos");
    if (ix.vectorizados) partes.push(fmt(ix.vectorizados) + " por significado");
    if (ix.fase === "escaneando") partes.push("indexando " + fmt(ix.escaneados) + "…");
    if (d.error && !d.cargado) partes.push(d.error);
    const vi = d.visual || {};
    if (vi.vistos || vi.pendientes) {
      partes.push("👁 " + fmt(vi.imagenes_vistas) + " fotos · " + fmt(vi.videos_vistos) + " videos vistos" +
        (vi.pendientes ? " (" + fmt(vi.pendientes) + " por ver" + (vi.por_minuto ? ", " + fmt(Math.round(vi.por_minuto)) + "/min" : "") + ")" : ""));
      if (vi.descritos_por_gemma4) partes.push(fmt(vi.descritos_por_gemma4) + " descritos por Gemma 4");
    }
    if (d.textos) partes.push(fmt(d.textos) + " vectores esta sesión");
    if (d.hace != null) partes.push("usado hace " + (d.hace < 60 ? d.hace + " s" : Math.round(d.hace / 60) + " min"));
    const det = document.getElementById("emb-detail");
    det.textContent = d.error && !d.cargado ? d.error :
      (d.disponible ? (partes.join(" · ") || "Clic secundario: elegir CPU, NPU o GPU") : "Falta el modelo de embeddings en Matick");
    det.title = det.textContent;
    const disponibles = d.dispositivos_disponibles || {};
    const visual = d.visual || {};
    pintarDetalles("emb-more", [
      ["Motor real", d.motor],
      ["Modelo", d.archivo],
      ["Dispositivo configurado", cfgAuto ? "Automático (" + etqDev + ")" : d.dispositivo_config],
      ["Acelerador real", d.usando ? etqDev + " · inferencia activa" : d.cargado ? etqDev + " · worker activo" : "Sin worker ni inferencia activa"],
      ["Ruta de ejecución", d.cargado ? (backend === "npu" ? "OpenVINO → Intel AI Boost" : backend === "gpu" ? "llama.cpp → CUDA" : "llama.cpp → CPU") : "Se confirmará al cargar"],
      ["NPU", backend === "npu" ? (d.npu_nombre || "Intel AI Boost · 0 MB VRAM") : undefined],
      ["VRAM", d.vram_libre_modo ? "No usada por CPU/NPU" : backend === "gpu" ? "Aceleración GPU" : "0 MB"],
      ["Modo rápido", d.modo_fast ? "Activado" : "Desactivado"],
      ["Aceleradores disponibles", Object.entries(disponibles).map(([k, v]) => (k.toUpperCase() + ": " + (v ? "sí" : "no"))).join(" · ")],
      ["Índice", [ix.fase && ("fase " + ix.fase), ix.archivos_indexados != null && (fmt(ix.archivos_indexados) + " archivos"),
        ix.vectorizados != null && (fmt(ix.vectorizados) + " vectores"), ix.candidatos_significado != null && (fmt(ix.candidatos_significado) + " candidatos"),
        ix.escaneados != null && (fmt(ix.escaneados) + " escaneados")].filter(Boolean).join(" · ")],
      ["Uso del motor", fmt(d.llamadas) + " consultas · " + fmt(d.textos) + " textos · " + fmt(d.imagenes) + " imágenes"],
      ["Último uso", d.hace != null ? (d.hace < 60 ? d.hace + " s" : Math.round(d.hace / 60) + " min") + " atrás" : undefined],
      ["Análisis visual", [visual.imagenes_vistas != null && (fmt(visual.imagenes_vistas) + " fotos"),
        visual.videos_vistos != null && (fmt(visual.videos_vistos) + " videos"),
        visual.pendientes != null && (fmt(visual.pendientes) + " pendientes"),
        visual.descritos_por_gemma4 != null && (fmt(visual.descritos_por_gemma4) + " descritos")].filter(Boolean).join(" · ")],
      ["Error", d.error],
    ]);
    actualizarMarca();
  });
})();
