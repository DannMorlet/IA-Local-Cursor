// Vista «Mascota / API»: lo que le piden a Matick fuera de Chat y Trabajo (Mini Clare, Morlet Reloj, API, ChatGPT…).
// Cada petición se muestra como una tarjeta: quién la pidió, qué se escribió, qué hizo Matick y qué respondió.
const lista = document.getElementById("ext-lista");
const filtros = document.querySelector(".ext-filtros");
const vista = document.getElementById("view-externos");
let token = "", desde = 0, filtro = "";
const grupos = new Map();          // sid -> {origen, t, peticion, pasos[], respuesta, fin}
const origenes = new Set();

async function obtenerToken() {
  if (token) return token;
  token = (await (await fetch("/app/session.json", { cache: "no-store" })).json()).token || "";
  return token;
}

function nodo(tag, clase, texto) { const n = document.createElement(tag); if (clase) n.className = clase; if (texto != null) n.textContent = texto; return n; }
function hora(t) { const d = new Date(t * 1000); return d.toLocaleDateString("es-MX", { day: "2-digit", month: "short" }) + " " + d.toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" }); }
function limpiar(texto) { return String(texto || "").replace(/^Petición recibida(?: \([^)]*\))?:\s*/, ""); }
// Algunos modelos pequeños escriben la llamada a herramienta como texto en vez de ejecutarla: no se muestra cruda.
function limpiarRespuesta(texto) {
  let s = String(texto || "");
  if (!/<tool_call>|<function=|DSML|<\/?invoke\b|<parameter=/i.test(s)) return { texto: s, herramientas: [] };
  const herramientas = [...s.matchAll(/<function=([\w.-]+)|invoke name="([\w.-]+)"/g)].map(m => m[1] || m[2]);
  s = s.replace(/<tool_call>[\s\S]*?(<\/tool_call>|$)/g, "")
       .replace(/<function=[\s\S]*?(<\/function>|$)/g, "")
       .replace(/<[｜|]DSML[｜|][\s\S]*?(<\/[｜|]DSML[｜|]function_calls>|$)/g, "")
       .replace(/<\/?(tool_call|function_calls|invoke|parameter)[^>]*>/g, "").trim();
  return { texto: s, herramientas: [...new Set(herramientas)] };
}
function icono(origen) {
  const o = String(origen || "").toLowerCase();
  if (o.includes("objetivo")) return "🎯";
  if (o.includes("deepseek") || o.includes("harness")) return "⚡";
  if (o.includes("hermes")) return "☤";
  if (o.includes("openjarvis") || o.includes("jarvis")) return "🧠";
  if (o.includes("tal")) return "🌱";
  if (o.includes("muse")) return "✨";
  if (o.includes("gemini")) return "✦";
  if (o.includes("clare")) return "🐾";
  if (o.includes("reloj")) return "⌚";
  if (o.includes("chatgpt")) return "💬";
  if (o.includes("alexa")) return "🔊";
  if (o.includes("api") || o.includes("openai")) return "⌘";
  return "•";
}

// Notas de voz del celular: llegan antes que la petición (el cel transcribe y luego manda el texto como chat).
const audiosPendientes = [];   // {origen, t, texto, ms, ok, g}
const VENTANA_AUDIO = 180;     // segundos entre la transcripción y la petición
function normal(t) { return String(t || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9ñ]+/g, " ").trim(); }
function familia(o) { return String(o || "").split(" · ")[0].trim(); }
function leerAudio(texto) { const m = /^(\d+) ms · ([\s\S]*)$/.exec(String(texto || "")); return m ? { ms: +m[1], texto: m[2] } : { ms: 0, texto: String(texto || "") }; }
function unirAudio(g, t) {
  const pet = normal(g.peticion);
  let mejor = -1;
  for (let i = audiosPendientes.length - 1; i >= 0; i--) {
    const a = audiosPendientes[i];
    if (!a.ok || familia(a.origen) !== familia(g.origen) || t - a.t < 0 || t - a.t > VENTANA_AUDIO) continue;
    const voz = normal(a.texto);
    if (voz && pet && (pet.includes(voz) || voz.includes(pet))) { mejor = i; break; }
    if (mejor < 0 && t - a.t <= 45) mejor = i;   // el texto se pudo pulir/editar en el cel: la más reciente y cercana
  }
  if (mejor < 0) return;
  const a = audiosPendientes.splice(mejor, 1)[0];
  if (a.g) grupos.delete(a.g);
  g.audio = { texto: a.texto, ms: a.ms };
}

function agregar(e) {
  if (e.tipo === "audio" || e.tipo === "audio_error") {
    const { ms, texto } = leerAudio(e.texto), ok = e.tipo === "audio";
    origenes.add(e.origen);
    // Tarjeta propia mientras no llegue la petición (o si la nota no se entendió).
    const clave = "a" + e.t;
    grupos.set(clave, { origen: e.origen, t: e.t, peticion: "", pasos: [], respuesta: "", fin: true, soloAudio: { texto, ms, ok } });
    audiosPendientes.push({ origen: e.origen, t: e.t, texto, ms, ok, g: clave });
    while (audiosPendientes.length > 20) audiosPendientes.shift();
    return;
  }
  const clave = e.sid || ("t" + Math.floor(e.t));
  let g = grupos.get(clave);
  if (!g) { g = { origen: e.origen, t: e.t, peticion: "", pasos: [], respuesta: "", fin: false }; grupos.set(clave, g); }
  origenes.add(e.origen);
  if (e.tipo === "peticion" && !g.peticion) { g.peticion = limpiar(e.texto); unirAudio(g, e.t); }
  else if (e.tipo === "respuesta") g.respuesta = e.texto;
  else if (e.tipo === "fin_solicitud") g.fin = true;
  else if (e.tipo === "herramienta" || e.tipo === "aviso" || e.tipo === "error") g.pasos.push({ tipo: e.tipo, texto: e.texto });
}

function pintarFiltros() {
  const ya = new Set([...filtros.querySelectorAll("[data-origen]")].map(b => b.dataset.origen));
  for (const o of origenes) {
    if (ya.has(o)) continue;
    const b = nodo("button", "ext-filtro", icono(o) + " " + o); b.type = "button"; b.dataset.origen = o; filtros.append(b);
  }
  filtros.querySelectorAll("[data-origen]").forEach(b => b.classList.toggle("activo", b.dataset.origen === filtro));
}

function pintar() {
  const abajo = lista.scrollHeight - lista.scrollTop - lista.clientHeight < 80;
  const items = [...grupos.values()].filter(g => !filtro || g.origen === filtro).sort((a, b) => a.t - b.t).slice(-150);
  lista.replaceChildren();
  if (!items.length) { lista.append(nodo("p", "ext-vacio", "Todavía no hay conversaciones de la mascota ni de la API.")); return; }
  for (const g of items) {
    const tarjeta = nodo("article", "ext-tarjeta");
    const cab = nodo("div", "ext-tarjeta-cab");
    cab.append(nodo("span", "ext-origen", icono(g.origen) + " " + g.origen), nodo("span", "ext-hora", hora(g.t) + (g.fin || g.respuesta ? "" : " · trabajando…")));
    tarjeta.append(cab);
    if (g.soloAudio) {
      const a = g.soloAudio, p = nodo("div", "ext-msg ext-usuario ext-audio" + (a.ok ? "" : " ext-fallo"));
      p.append(nodo("strong", null, a.ok ? "🎙️ Nota de voz transcrita" + (a.ms ? " (" + (a.ms / 1000).toFixed(1) + " s)" : "") : "🎙️ La nota de voz no se pudo transcribir"),
               nodo("p", null, a.texto));
      if (a.ok) p.append(nodo("small", "ext-audio-nota", Date.now() / 1000 - g.t < VENTANA_AUDIO ? "Esperando la petición del celular…" : "El celular no mandó una petición con este texto."));
      tarjeta.append(p);
    }
    if (g.peticion) {
      const p = nodo("div", "ext-msg ext-usuario" + (g.audio ? " ext-audio" : ""));
      p.append(nodo("strong", null, g.audio ? "🎙️ Le dijeron (nota de voz" + (g.audio.ms ? " · " + (g.audio.ms / 1000).toFixed(1) + " s" : "") + ")" : "Le escribieron"),
               nodo("p", null, g.peticion));
      if (g.audio && normal(g.audio.texto) !== normal(g.peticion)) p.append(nodo("small", "ext-audio-nota", "Se escuchó: «" + g.audio.texto + "»"));
      tarjeta.append(p);
    }
    if (g.pasos.length) {
      const d = nodo("details", "ext-pasos"); d.append(nodo("summary", null, "Lo que hizo Matick (" + g.pasos.length + " pasos)"));
      const ul = nodo("ol"); for (const s of g.pasos) ul.append(nodo("li", "ext-paso-" + s.tipo, s.texto)); d.append(ul); tarjeta.append(d);
    }
    if (g.respuesta) {
      const lr = limpiarRespuesta(g.respuesta), r = nodo("div", "ext-msg ext-matick");
      r.append(nodo("strong", null, "Respondió Matick"));
      if (lr.texto) r.append(nodo("p", null, lr.texto));
      if (lr.herramientas.length) r.append(nodo("small", "ext-audio-nota", "⚠ El modelo escribió la herramienta «" + lr.herramientas.join("», «") + "» como texto en lugar de ejecutarla."));
      else if (!lr.texto) r.append(nodo("p", null, "(respuesta vacía)"));
      tarjeta.append(r);
    }
    else {
      const err = [...g.pasos].reverse().find(s => s.tipo === "error");
      if (err) { const r = nodo("div", "ext-msg ext-fallo"); r.append(nodo("strong", null, "Matick no pudo responder"), nodo("p", null, err.texto)); tarjeta.append(r); }
    }
    lista.append(tarjeta);
  }
  if (abajo) lista.scrollTop = lista.scrollHeight;
}

async function actualizar() {
  if (!vista || vista.classList.contains("hidden")) return;
  try {
    const r = await fetch("/v1/externos?desde=" + desde, { headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" }, cache: "no-store" });
    if (r.status === 401) { token = ""; return; }
    const j = await r.json();
    if (j.eventos?.length) { for (const e of j.eventos) { agregar(e); desde = Math.max(desde, e.t); } pintarFiltros(); pintar(); }
  } catch { /* Matick reiniciándose: se reintenta solo */ }
}

filtros?.addEventListener("click", e => { const b = e.target.closest("[data-origen]"); if (!b) return; filtro = b.dataset.origen; pintarFiltros(); pintar(); });
let extObjetivoActivo = false;
const extObjBtn = document.getElementById("ext-objetivo-toggle");
function pintarExtObjetivo() {
  if (!extObjBtn) return;
  extObjBtn.classList.toggle("activo", extObjetivoActivo);
  extObjBtn.setAttribute("aria-pressed", String(extObjetivoActivo));
  extObjBtn.textContent = extObjetivoActivo ? "● Objetivo" : "○ Objetivo";
}
extObjBtn?.addEventListener("click", () => {
  extObjetivoActivo = !extObjetivoActivo;
  pintarExtObjetivo();
});
document.getElementById("ext-open-objetivos")?.addEventListener("click", () => {
  window.matickAbrirObjetivos?.();
});
pintarExtObjetivo();
document.getElementById("ext-form")?.addEventListener("submit", async e => {
  e.preventDefault();
  const caja = document.getElementById("ext-texto"), texto = caja.value.trim(); if (!texto) return;
  caja.value = ""; caja.disabled = true;
  const esObj = extObjetivoActivo || /^\s*\/objetivo\b/i.test(texto);
  if (extObjetivoActivo) { extObjetivoActivo = false; pintarExtObjetivo(); }
  try {
    await fetch("/v1/mascota/pedir", { method: "POST", headers: { Authorization: "Bearer " + await obtenerToken(), "Content-Type": "application/json" },
      body: JSON.stringify({
        texto,
        modo: esObj ? "trabajo" : "chat",
        auto_agent: true,
        objetivo: esObj,
        objetivo_continuo: true,
      }) });
    if (esObj) window.matickLeerObjetivo?.();
  } catch { /* la respuesta aparece en la lista cuando llegue */ }
  finally { caja.disabled = false; caja.focus(); actualizar(); }
});
new MutationObserver(() => actualizar()).observe(vista, { attributes: true, attributeFilter: ["class"] });
setInterval(actualizar, 2000);

// ---------------------------------------------------------------- PDF en vivo (2026-11-24)
// Mientras Matick escribe un PDF, esta tarjeta muestra el avance y la página recién escrita como una hoja,
// con efecto de máquina de escribir, para ver el documento formarse en tiempo real. Lee GET /v1/pdf/vivo.
const pdfVivo = nodo("section", "ext-pdf-vivo");
pdfVivo.hidden = true;
pdfVivo.setAttribute("aria-live", "polite");
pdfVivo.setAttribute("aria-label", "PDF en vivo");
lista?.parentNode?.insertBefore(pdfVivo, lista);
let pdfVersion = -1, pdfPagina = 0, pdfOcultoEn = "", pdfAnim = 0;

function pdfDuracion(seg) {
  seg = Math.max(0, Math.round(seg));
  if (seg < 60) return seg + " s";
  const m = Math.round(seg / 60);
  return m < 90 ? m + " min" : (m / 60).toFixed(1) + " h";
}

function pdfEscribir(destino, texto) {
  // Revela el texto de la página nueva en ~1.6 s (sin bloquear: un trozo por cuadro).
  cancelAnimationFrame(pdfAnim);
  const parrafos = String(texto || "").split(/\n{2,}/).map(p => p.trim()).filter(Boolean).slice(0, 14);
  destino.replaceChildren();
  const nodos = parrafos.map(() => destino.appendChild(nodo("p")));
  const total = parrafos.reduce((n, p) => n + p.length, 0) || 1;
  const t0 = performance.now(), dur = Math.min(1600, 300 + total * 0.6);
  const paso = (ahora) => {
    let quedan = Math.ceil(total * Math.min(1, (ahora - t0) / dur));
    parrafos.forEach((p, i) => { const k = Math.min(p.length, Math.max(0, quedan)); nodos[i].textContent = p.slice(0, k); quedan -= p.length; });
    if (ahora - t0 < dur) pdfAnim = requestAnimationFrame(paso);
  };
  pdfAnim = requestAnimationFrame(paso);
}

function pintarPdfVivo(v) {
  const clave = (v.inicio || 0) + ":" + v.estado;
  if (!v || v.estado === "inactivo" || pdfOcultoEn === clave) { pdfVivo.hidden = true; return; }
  pdfVivo.hidden = false;
  pdfVivo.className = "ext-pdf-vivo ext-pdf-" + v.estado;
  let cab = pdfVivo.querySelector(".ext-pdf-cab");
  if (!cab) {
    cab = nodo("div", "ext-pdf-cab");
    const info = nodo("div", "ext-pdf-info");
    info.append(nodo("span", "ext-pdf-etiqueta"), nodo("strong", "ext-pdf-titulo"));
    const acciones = nodo("div", "ext-pdf-acciones");
    const abrir = nodo("a", "ext-pdf-abrir", "Abrir PDF"); abrir.target = "_blank"; abrir.rel = "noopener"; abrir.hidden = true;
    const ocultar = nodo("button", "ext-pdf-ocultar", "Ocultar"); ocultar.type = "button";
    ocultar.addEventListener("click", () => { pdfOcultoEn = pdfVivo.dataset.clave || ""; pdfVivo.hidden = true; });
    acciones.append(abrir, ocultar);
    cab.append(info, acciones);
    const barra = nodo("progress", "ext-pdf-barra"); barra.max = 1; barra.value = 0;
    const estado = nodo("p", "ext-pdf-estado");
    const hoja = nodo("article", "ext-pdf-hoja");
    hoja.append(nodo("small", "ext-pdf-cap"), nodo("h4", "ext-pdf-tit-pag"), nodo("div", "ext-pdf-texto"), nodo("span", "ext-pdf-folio"));
    const recientes = nodo("ol", "ext-pdf-recientes");
    const error = nodo("p", "ext-pdf-error");
    pdfVivo.append(cab, barra, estado, error, hoja, recientes);
  }
  pdfVivo.dataset.clave = clave;
  const total = Number(v.total) || 0, actual = Number(v.actual) || 0;
  pdfVivo.querySelector(".ext-pdf-etiqueta").textContent =
    v.estado === "listo" ? "✅ PDF listo" : v.estado === "error" ? "⚠️ El PDF se detuvo" : "📄 Escribiendo PDF en vivo";
  pdfVivo.querySelector(".ext-pdf-titulo").textContent = v.titulo || v.tema || "Documento";
  const barra = pdfVivo.querySelector(".ext-pdf-barra");
  barra.max = Math.max(1, total); barra.value = v.estado === "listo" ? barra.max : Math.min(actual, barra.max);
  const transcurrido = v.inicio ? (Date.now() / 1000 - v.inicio) : 0;
  pdfVivo.querySelector(".ext-pdf-estado").textContent = v.estado === "listo"
    ? "Terminado: " + (v.paginas_pdf || total) + " páginas en " + pdfDuracion(transcurrido) + (v.ruta ? " · " + v.ruta : "")
    : (total ? "Página " + actual + " de " + total + " · " : "") + (v.etapa || "") + (transcurrido ? " · lleva " + pdfDuracion(transcurrido) : "");
  const err = pdfVivo.querySelector(".ext-pdf-error");
  err.hidden = v.estado !== "error";
  err.textContent = v.estado === "error" ? v.error + " — Lo ya escrito quedó guardado: repite el mismo pedido y Matick sigue desde ahí." : "";
  const abrir = pdfVivo.querySelector(".ext-pdf-abrir");
  abrir.hidden = !(v.estado === "listo" && v.nombre);
  if (v.nombre) abrir.href = "/app/pdf/ver/" + encodeURIComponent(v.nombre);
  const hoja = pdfVivo.querySelector(".ext-pdf-hoja");
  const p = v.pagina;
  hoja.hidden = !p;
  if (p && p.n !== pdfPagina) {
    pdfPagina = p.n;
    hoja.querySelector(".ext-pdf-cap").textContent = p.capitulo || "";
    hoja.querySelector(".ext-pdf-tit-pag").textContent = p.n + ". " + (p.titulo || "");
    hoja.querySelector(".ext-pdf-folio").textContent = "página " + p.n + (total ? " de " + total : "");
    pdfEscribir(hoja.querySelector(".ext-pdf-texto"), p.texto);
  }
  const ol = pdfVivo.querySelector(".ext-pdf-recientes");
  ol.replaceChildren(...(v.recientes || []).slice(0, -1).reverse().slice(0, 5).map(r => nodo("li", null, r.n + ". " + r.titulo)));
  ol.hidden = !ol.children.length;
}

async function actualizarPdfVivo() {
  if (!vista || vista.classList.contains("hidden")) return;
  try {
    const r = await fetch("/v1/pdf/vivo", { headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" }, cache: "no-store" });
    if (r.status === 401) { token = ""; return; }
    if (!r.ok) return;
    const v = await r.json();
    if (v.version === pdfVersion && v.estado !== "trabajando") return;
    pdfVersion = v.version;
    pintarPdfVivo(v);
  } catch { /* Matick reiniciándose */ }
}
new MutationObserver(() => actualizarPdfVivo()).observe(vista, { attributes: true, attributeFilter: ["class"] });
setInterval(actualizarPdfVivo, 1200);

// ---------------------------------------------------------------- Muse en vivo (Mascota / API, 2026-11-24)
const museVivo = nodo("section", "ext-muse-vivo");
museVivo.hidden = true;
museVivo.setAttribute("aria-live", "polite");
museVivo.setAttribute("aria-label", "Estado en vivo de Muse");
lista?.parentNode?.insertBefore(museVivo, pdfVivo);

function abrirBitacoraMuse() {
  document.querySelector('[data-view="settings"]')?.click();
  setTimeout(() => {
    document.querySelector('[data-settings-section="api"]')?.click();
    setTimeout(() => document.getElementById("muse-bitacora-card")?.scrollIntoView({ behavior: "smooth", block: "start" }), 180);
  }, 80);
}

function pintarMuseVivo(st) {
  const bloques = [];
  if (st?.mascota?.asistente_activo) {
    const b = nodo("div", "muse-estado-alerta");
    const info = nodo("div");
    info.append(
      nodo("strong", null, "✨ Muse conectado a la Mini-Clare flotante (en tiempo real)"),
      nodo("small", null, "Lo que hables o escribas en Mini-Clare va directo a Muse. Puedes decir «vuelve con Matick» o desconectar aquí.")
    );
    const acc = nodo("div", "settings-actions");
    const bBit = nodo("button", "ghost", "Bitácora Muse"); bBit.type = "button"; bBit.addEventListener("click", abrirBitacoraMuse);
    const bOff = nodo("button", "ghost", "Desconectar Muse"); bOff.type = "button";
    bOff.addEventListener("click", async () => {
      try {
        await fetch("/v1/muse/mascota", { method: "POST", headers: { Authorization: "Bearer " + await obtenerToken(), "Content-Type": "application/json" }, body: JSON.stringify({ accion: "desconectar" }) });
        actualizarMuseVivo();
      } catch {}
    });
    acc.append(bBit, bOff);
    b.append(info, acc);
    bloques.push(b);
  }
  if (st?.energia?.pendiente) {
    const pen = st.energia.pendiente;
    const b = nodo("div", "muse-estado-alerta muse-estado-energia");
    const info = nodo("div");
    info.append(
      nodo("strong", null, "⚠️ Muse solicitó " + pen.etiqueta + (pen.motivo ? " (" + pen.motivo + ")" : "")),
      nodo("small", null, "Confirma aquí o en el globo de Mini-Clare. Nunca se ejecuta a media tarea.")
    );
    const acc = nodo("div", "settings-actions");
    const bSi = nodo("button", "primary", "Confirmar " + pen.accion); bSi.type = "button";
    const bNo = nodo("button", "ghost", "Cancelar"); bNo.type = "button";
    const resolver = async (confirmar) => {
      try {
        await fetch("/v1/muse/energia/resolver", { method: "POST", headers: { Authorization: "Bearer " + await obtenerToken(), "Content-Type": "application/json" }, body: JSON.stringify({ confirmar, id: pen.id }) });
        actualizarMuseVivo();
      } catch {}
    };
    bSi.addEventListener("click", () => resolver(true));
    bNo.addEventListener("click", () => resolver(false));
    acc.append(bSi, bNo);
    b.append(info, acc);
    bloques.push(b);
  }
  museVivo.replaceChildren(...bloques);
  museVivo.hidden = !bloques.length;
}

async function actualizarMuseVivo() {
  if (!vista || vista.classList.contains("hidden")) return;
  try {
    const r = await fetch("/v1/muse/estado", { headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" }, cache: "no-store" });
    if (r.status === 401) { token = ""; return; }
    if (!r.ok) return;
    pintarMuseVivo(await r.json());
  } catch {}
}
new MutationObserver(() => actualizarMuseVivo()).observe(vista, { attributes: true, attributeFilter: ["class"] });
setInterval(actualizarMuseVivo, 3000);
actualizarPdfVivo();
