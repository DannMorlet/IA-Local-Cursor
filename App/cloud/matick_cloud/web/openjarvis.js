// Vista «OpenJarvis»: chat con OpenJarvis (tools\openjarvis) dentro de Matick, con las mismas burbujas que el chat normal.
// Matick enciende OpenJarvis en segundo plano (API 8795 + llama-server 8796) y le pasa los mensajes por /v1/openjarvis/chat.
import { markdownAHtml } from "./markdown.mjs?v=20261109-excel";

const vista = document.getElementById("view-openjarvis");
const lista = document.getElementById("oj-lista");
const form = document.getElementById("oj-form");
const caja = document.getElementById("oj-texto");
const enviar = document.getElementById("oj-enviar");
const chip = document.getElementById("oj-estado");
const selModelo = document.getElementById("oj-modelo");
const gpu = document.getElementById("oj-gpu");
const btnEncender = document.getElementById("oj-encender");
const btnApagar = document.getElementById("oj-apagar");
const btnAdjuntar = document.getElementById("oj-adjuntar");
const archivo = document.getElementById("oj-archivo");
const zonaAdjuntos = document.getElementById("oj-adjuntos");
const CLAVE = "matick-openjarvis-chat";
let pendientes = [], infoModelos = [], motorVe = false;   // pendientes: [{grande (dataURL para enviar), mini (dataURL chica)}]
let token = "", mensajes = [], ocupado = false, listo = false, encendiendo = false, modelosPintados = false, instalado = true, textoPensando = "Pensando…";

try { mensajes = JSON.parse(localStorage.getItem(CLAVE) || "[]"); if (!Array.isArray(mensajes)) mensajes = []; } catch { mensajes = []; }
// En localStorage solo van las miniaturas; las imágenes grandes viven en memoria mientras la ventana esté abierta.
function guardar() { try { localStorage.setItem(CLAVE, JSON.stringify(mensajes.slice(-60).map(({ imagenes, ...resto }) => resto))); } catch { /* sin almacenamiento */ } }

// ---- Imágenes: botón, Ctrl+V y arrastrar. La CSP solo permite blob: en <img>, así que las miniaturas se muestran como blob.
function dataUrlABlobUrl(dataUrl) {
  const [cab, b64] = dataUrl.split(","); const tipo = (cab.match(/data:([^;]+)/) || [])[1] || "image/jpeg";
  const bin = atob(b64); const bytes = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([bytes], { type: tipo }));
}
function blobADataUrl(blob) { return new Promise((ok, mal) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = mal; r.readAsDataURL(blob); }); }
async function reducir(bitmap, lado, calidad) {
  const k = Math.min(1, lado / Math.max(bitmap.width, bitmap.height));
  const c = document.createElement("canvas"); c.width = Math.max(1, Math.round(bitmap.width * k)); c.height = Math.max(1, Math.round(bitmap.height * k));
  const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.drawImage(bitmap, 0, 0, c.width, c.height);
  return blobADataUrl(await new Promise(ok => c.toBlob(ok, "image/jpeg", calidad)));
}
async function agregarImagenes(archivos) {
  const imgs = [...archivos].filter(a => a && a.type && a.type.startsWith("image/"));
  for (const a of imgs) {
    if (pendientes.length >= 4) { aviso("Puedes mandar hasta 4 imágenes por mensaje."); break; }
    try { const bm = await createImageBitmap(a); pendientes.push({ grande: await reducir(bm, 1536, 0.9), mini: await reducir(bm, 240, 0.72) }); bm.close?.(); }
    catch { aviso("No pude leer la imagen «" + (a.name || "pegada") + "»."); }
  }
  pintarPendientes(); avisarSiNoVe();
}
function pintarPendientes() {
  zonaAdjuntos.replaceChildren(); zonaAdjuntos.hidden = !pendientes.length;
  pendientes.forEach((p, i) => {
    const d = document.createElement("div"); d.className = "oj-adjunto";
    const im = document.createElement("img"); im.src = dataUrlABlobUrl(p.mini); im.alt = "Imagen " + (i + 1);
    const x = document.createElement("button"); x.type = "button"; x.className = "oj-quitar"; x.textContent = "×"; x.title = "Quitar imagen"; x.setAttribute("aria-label", "Quitar imagen " + (i + 1));
    x.addEventListener("click", () => { pendientes.splice(i, 1); pintarPendientes(); });
    d.append(im, x); zonaAdjuntos.append(d);
  });
}
function modeloElegidoVe() { return Boolean(infoModelos.find(m => m.ruta === selModelo.value)?.vision); }
function avisarSiNoVe() {
  if (!pendientes.length) return;
  const ve = listo ? motorVe : modeloElegidoVe();
  btnAdjuntar.title = ve ? "Adjuntar imagen (también puedes pegar con Ctrl+V o arrastrarla)" : "Ojo: el modelo " + (listo ? "cargado" : "elegido") + " no ve imágenes";
  zonaAdjuntos.dataset.aviso = ve ? "" : (listo ? "El modelo cargado no ve imágenes: apaga y enciende uno con 👁 (por ejemplo Matick Gemma 4 E2B v4)." : "El modelo elegido no ve imágenes: elige uno con 👁.");
}
btnAdjuntar?.addEventListener("click", () => archivo.click());
archivo?.addEventListener("change", () => { agregarImagenes(archivo.files); archivo.value = ""; });
caja?.addEventListener("paste", e => { const fs = [...(e.clipboardData?.files || [])]; if (fs.some(f => f.type.startsWith("image/"))) { e.preventDefault(); agregarImagenes(fs); } });
for (const zona of [caja, lista]) {
  zona?.addEventListener("dragover", e => { if ([...(e.dataTransfer?.items || [])].some(i => i.kind === "file")) { e.preventDefault(); form.classList.add("oj-soltar"); } });
  zona?.addEventListener("dragleave", () => form.classList.remove("oj-soltar"));
  zona?.addEventListener("drop", e => { form.classList.remove("oj-soltar"); if (e.dataTransfer?.files?.length) { e.preventDefault(); agregarImagenes(e.dataTransfer.files); } });
}

async function obtenerToken() {
  if (token) return token;
  token = (await (await fetch("/app/session.json", { cache: "no-store" })).json()).token || "";
  return token;
}
async function api(ruta, cuerpo) {
  const opciones = { headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" }, cache: "no-store" };
  if (cuerpo !== undefined) { opciones.method = "POST"; opciones.headers["Content-Type"] = "application/json"; opciones.body = JSON.stringify(cuerpo); }
  const r = await fetch(ruta, opciones);
  if (r.status === 401) token = "";
  let j = {}; try { j = await r.json(); } catch { /* respuesta vacía */ }
  if (!r.ok) throw new Error(j.error || "Error " + r.status);
  return j;
}

function limpiarRespuesta(t) { return String(t || "").replace(/<think>[\s\S]*?<\/think>/gi, "").trim(); }

function burbuja(rol, texto, extra, msj) {
  const m = document.createElement("div"); m.className = "message " + rol + (extra ? " " + extra : "");
  const b = document.createElement("span"); b.className = "byline"; b.textContent = rol === "user" ? "TÚ" : "OPENJARVIS";
  m.append(b);
  if (msj?.minis?.length) {
    const g = document.createElement("div"); g.className = "oj-fotos";
    for (const mini of msj.minis) { const im = document.createElement("img"); im.src = dataUrlABlobUrl(mini); im.alt = "Imagen enviada"; g.append(im); }
    m.append(g);
  }
  if (rol === "assistant") { const c = document.createElement("div"); c.className = "md chat-answer-body"; c.innerHTML = markdownAHtml(texto); m.append(c); }
  else if (texto) { const c = document.createElement("span"); c.textContent = texto; m.append(c); }
  if (msj?.via === "motor") { const n = document.createElement("small"); n.className = "oj-via"; n.textContent = "👁 Imagen vista por el modelo en el motor de OpenJarvis (su API solo acepta texto)"; m.append(n); }
  return m;
}

function pintar() {
  lista.replaceChildren();
  if (!mensajes.length) {
    const w = document.createElement("div"); w.className = "welcome";
    const l = document.createElement("span"); l.className = "mini-logo"; l.textContent = "🤖";
    const h = document.createElement("h2"); h.textContent = "Chatea con OpenJarvis";
    const p = document.createElement("p"); p.textContent = listo ? "Está encendido. Escribe tu primera pregunta." : "Elige un modelo y pulsa Encender. Todo corre en tu PC.";
    w.append(l, h, p); lista.append(w); return;
  }
  for (const m of mensajes) lista.append(burbuja(m.role, m.content, "", m));
  if (ocupado) lista.append(burbuja("assistant", textoPensando, "oj-pensando"));
  lista.scrollTop = lista.scrollHeight;
}

function pintarEstado(e) {
  listo = Boolean(e.api && e.motor); instalado = Boolean(e.instalado); motorVe = Boolean(e.vision);
  if (listo) encendiendo = false;
  chip.dataset.estado = listo ? "listo" : encendiendo ? "cargando" : "apagado";
  chip.textContent = listo ? "● Encendido" + (e.modelo ? " · " + e.modelo : "") : encendiendo ? "◌ Encendiendo…" : "○ Apagado";
  if (!e.instalado) { chip.dataset.estado = "apagado"; chip.textContent = "No instalado"; }
  chip.title = chip.textContent;
  if (!modelosPintados && Array.isArray(e.modelos)) {
    modelosPintados = true; selModelo.replaceChildren();
    infoModelos = e.modelos;
    for (const m of e.modelos) { const o = document.createElement("option"); o.value = m.ruta; o.textContent = (m.vision ? "👁 " : "") + m.nombre + " · " + (m.mb >= 1024 ? (m.mb / 1024).toFixed(1) + " GB" : m.mb + " MB"); selModelo.append(o); }
    const chico = e.modelos.find(m => /qwen3-0\.6b/i.test(m.nombre)); if (chico) selModelo.value = chico.ruta;
  }
  btnEncender.disabled = encendiendo || !e.instalado;
  btnApagar.disabled = !(e.api || e.motor);
  enviar.disabled = ocupado || !instalado;
  caja.placeholder = listo ? "Escribe a OpenJarvis…   Enter envía · Shift + Enter nueva línea" : "Escribe a OpenJarvis… si está apagado, se enciende solo con el modelo elegido";
  avisarSiNoVe();
  if (!mensajes.length) pintar();
}
selModelo?.addEventListener("change", avisarSiNoVe);

async function actualizar() {
  if (!vista || vista.classList.contains("hidden")) return;
  try { pintarEstado(await api("/v1/openjarvis")); } catch { /* Matick reiniciándose */ }
}

function aviso(texto) { mensajes.push({ role: "assistant", content: "⚠️ " + texto, aviso: true }); guardar(); pintar(); }

btnEncender?.addEventListener("click", async () => {
  encendiendo = true; btnEncender.disabled = true; chip.dataset.estado = "cargando"; chip.textContent = "◌ Encendiendo…";
  try { await api("/v1/openjarvis/encender", { modelo: selModelo.value, gpu: gpu.checked }); }
  catch (e) { encendiendo = false; aviso("No pude encender OpenJarvis: " + e.message); }
  setTimeout(() => { encendiendo = false; actualizar(); }, 120000);
  actualizar();
});
btnApagar?.addEventListener("click", async () => {
  btnApagar.disabled = true;
  try { await api("/v1/openjarvis/apagar", {}); } catch (e) { aviso("No pude apagar OpenJarvis: " + e.message); }
  encendiendo = false; actualizar();
});
document.getElementById("oj-nueva")?.addEventListener("click", () => { mensajes = []; guardar(); pintar(); });

// Si OpenJarvis está apagado al enviar, lo enciende con el modelo elegido y espera hasta 3 minutos a que cargue.
async function asegurarEncendido() {
  let e = await api("/v1/openjarvis");
  if (e.api && e.motor) { pintarEstado(e); return; }
  if (!encendiendo) {
    encendiendo = true; chip.dataset.estado = "cargando"; chip.textContent = "◌ Encendiendo…";
    await api("/v1/openjarvis/encender", { modelo: selModelo.value, gpu: gpu.checked });
  }
  for (let i = 0; i < 120; i++) {
    await new Promise(r => setTimeout(r, 1500));
    e = await api("/v1/openjarvis");
    if (e.api && e.motor) { encendiendo = false; pintarEstado(e); return; }
  }
  encendiendo = false;
  throw new Error("OpenJarvis no terminó de encender en 3 minutos. Revisa tools\\openjarvis\\home\\serve-matick.log.");
}

form?.addEventListener("submit", async e => {
  e.preventDefault();
  const texto = caja.value.trim(); if ((!texto && !pendientes.length) || ocupado || !instalado) return;
  const fotos = pendientes; pendientes = []; pintarPendientes();
  caja.value = ""; mensajes.push({ role: "user", content: texto || (fotos.length ? "¿Qué ves en esta imagen?" : ""), ...(fotos.length ? { minis: fotos.map(f => f.mini), imagenes: fotos.map(f => f.grande) } : {}) });
  ocupado = true; enviar.disabled = true;
  textoPensando = listo ? "Pensando…" : "Encendiendo OpenJarvis con " + (selModelo.selectedOptions[0]?.textContent || "el modelo elegido") + "…"; guardar(); pintar();
  try {
    await asegurarEncendido();
    textoPensando = "Pensando…"; pintar();
    const historial = mensajes.filter(m => !m.aviso).map(m => ({ role: m.role, content: m.content, ...(m.imagenes ? { imagenes: m.imagenes } : {}) }));
    const r = await api("/v1/openjarvis/chat", { mensajes: historial });
    mensajes.push({ role: "assistant", content: limpiarRespuesta(r.texto) || "(OpenJarvis no devolvió texto)", via: r.via });
  } catch (err) { mensajes.push({ role: "assistant", content: "⚠️ " + err.message, aviso: true }); }
  finally { ocupado = false; guardar(); pintar(); actualizar(); caja.focus(); }
});
caja?.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });

if (vista) new MutationObserver(() => { if (!vista.classList.contains("hidden")) { pintar(); actualizar(); } }).observe(vista, { attributes: true, attributeFilter: ["class"] });
setInterval(actualizar, 3000);
pintar();
