// Vista «Orquestador IA»: espacio separado de Trabajo donde el Modelo de Decisión manda primero.
// Flujo: 1) carga primero el Modelo de Decisión, 2) decide Embedding/RAG sí/no,
// 3) Enrutador + Decisión eligen el GGUF más apto (conserva o cambia modelo),
// 4) el Modelo de Decisión planifica todo, 5) el modelo cargado ejecuta el proyecto.
import { markdownAHtml } from "./markdown.mjs?v=20261109-excel";

const vista = document.getElementById("view-orquestador");
const lista = document.getElementById("oq-lista");
const form = document.getElementById("oq-form");
const caja = document.getElementById("oq-texto");
const enviar = document.getElementById("oq-enviar");
const chip = document.getElementById("oq-estado");
const chipDecision = document.getElementById("oq-decision");
const chipModelo = document.getElementById("oq-modelo");
const selModelo = document.getElementById("oq-modelo-sel");
const chkAuto = document.getElementById("oq-auto");
const chkMoe = document.getElementById("oq-moe");
const btnPreparar = document.getElementById("oq-preparar");
const btnNueva = document.getElementById("oq-nueva");
const metaBar = document.getElementById("oq-meta");

const CLAVE = "matick-orquestador-chat";
const CLAVE_CONV = "matick-orquestador-conv";
let token = "";
let mensajes = [];
let ocupado = false;
let convId = "";
let ultimoEstado = null;

try {
  mensajes = JSON.parse(localStorage.getItem(CLAVE) || "[]");
  if (!Array.isArray(mensajes)) mensajes = [];
} catch { mensajes = []; }
try {
  convId = localStorage.getItem(CLAVE_CONV) || ("orq-" + Date.now().toString(36));
  localStorage.setItem(CLAVE_CONV, convId);
} catch { convId = "orq-local"; }

function guardar() {
  try {
    localStorage.setItem(CLAVE, JSON.stringify(mensajes.slice(-60)));
  } catch { /* sin almacenamiento */ }
}

async function obtenerToken() {
  const tokApp = window.matickApp?.state?.token;
  if (tokApp) return tokApp;
  if (token) return token;
  token = (await (await fetch("/app/session.json", { cache: "no-store" })).json()).token || "";
  return token;
}

async function api(ruta, cuerpo) {
  const opciones = {
    headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" },
    cache: "no-store",
  };
  if (cuerpo !== undefined) {
    opciones.method = "POST";
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = JSON.stringify(cuerpo);
  }
  const r = await fetch(ruta, opciones);
  if (r.status === 401) token = "";
  let j = {};
  try { j = await r.json(); } catch { /* vacío */ }
  if (!r.ok) throw new Error(j.error || "Error " + r.status);
  return j;
}

function burbuja(rol, texto, extra, meta) {
  const m = document.createElement("div");
  m.className = "message " + rol + (extra ? " " + extra : "");
  const b = document.createElement("span");
  b.className = "byline";
  b.textContent = rol === "user" ? "TÚ · ORQUESTADOR" : "ORQUESTADOR IA";
  m.append(b);
  if (rol === "assistant") {
    const c = document.createElement("div");
    c.className = "md chat-answer-body";
    try { c.innerHTML = markdownAHtml(texto); }
    catch { c.textContent = texto; }
    m.append(c);
    if (meta?.orquestador) {
      const det = document.createElement("details");
      det.className = "oq-detalle";
      const sum = document.createElement("summary");
      sum.textContent = "Cómo trabajó el Orquestador (5 etapas)";
      det.append(sum);
      det.append(pasoOrquestador(meta.orquestador));
      m.append(det);
    }
  } else if (texto) {
    const c = document.createElement("span");
    c.textContent = texto;
    m.append(c);
  }
  return m;
}

function pasoOrquestador(oq) {
  const box = document.createElement("div");
  box.className = "oq-pasos";
  const filas = [
    ["1 · Decisión", (oq.etapa1_decision?.modelo || "") + (oq.etapa1_decision?.cargado ? " · cargado" : "")],
    ["2 · Embedding", oq.etapa2_embedding?.usado ? ("usado · " + (oq.etapa2_embedding?.fuentes ?? 0) + " fuentes") : "saltado por velocidad"],
    ["3 · Enrutador", (oq.etapa3_enrutador?.agente_nombre || "") + " → " + (oq.etapa3_enrutador?.modelo_nombre || "") + " (" + (oq.etapa3_enrutador?.accion_modelo || "") + ")"],
    ["4 · Plan", (oq.etapa4_plan?.alcance || "") + " · " + (oq.etapa4_plan?.arranque || "") + " · " + (oq.etapa4_plan?.estrategia || "")],
  ];
  for (const [k, v] of filas) {
    const p = document.createElement("p");
    const s = document.createElement("strong");
    s.textContent = k + ": ";
    p.append(s, document.createTextNode(String(v || "—")));
    box.append(p);
  }
  if (oq.etapa5_reconsultas?.length) {
    const p = document.createElement("p");
    p.textContent = "Reconsultas al Modelo de Decisión: " + oq.etapa5_reconsultas.length;
    box.append(p);
  }
  return box;
}

function pintar(pensando) {
  if (!lista) return;
  lista.replaceChildren();
  if (!mensajes.length) {
    const w = document.createElement("div");
    w.className = "welcome";
    w.innerHTML = "<span class='mini-logo'>🧭</span><h2>Orquestador IA listo, Mi Lord</h2>"
      + "<p>Cargo primero el Modelo de Decisión, decido si uso RAG, elijo el mejor modelo para tu tarea y la ejecuto completa.</p>";
    lista.append(w);
    return;
  }
  for (const m of mensajes) lista.append(burbuja(m.role, m.content, "", m));
  if (pensando) lista.append(burbuja("assistant", "🧭 Orquestando: decisión → enrutador → modelo → plan → ejecución…", "oq-pensando"));
  lista.scrollTop = lista.scrollHeight;
}

function pintarEstado(e) {
  if (!e) return;
  ultimoEstado = e;
  const dec = e.decision || {};
  if (chipDecision) {
    chipDecision.textContent = dec.cargado ? ("🎯 Decisión: " + (dec.nombre || "listo")) : "🎯 Decisión: sin cargar";
    chipDecision.dataset.estado = dec.cargado ? "listo" : "apagado";
  }
  if (chipModelo) {
    chipModelo.textContent = e.modelo_cargado ? ("⚡ " + (e.modelo_cargado.name || e.modelo_cargado.key)) : "⚡ Sin modelo cargado";
  }
  if (chip) {
    const ok = Boolean(dec.cargado || e.modelo_cargado);
    chip.dataset.estado = ok ? "listo" : "normal";
    chip.textContent = ok ? "● Listo" : "○ Preparar primero";
  }
  if (metaBar) {
    const pills = [];
    pills.push("Embedding: " + (e.embedding_disponible ? "disponible" : "no disponible"));
    if (dec.dispositivo) pills.push("Decisión en " + dec.dispositivo);
    if (e.modelos_chat?.length) pills.push(e.modelos_chat.length + " modelos chat");
    metaBar.replaceChildren(...pills.map((t) => {
      const s = document.createElement("span");
      s.className = "oq-pill";
      s.textContent = t;
      return s;
    }));
  }
  if (selModelo && Array.isArray(e.modelos_chat)) {
    const actual = selModelo.value;
    selModelo.replaceChildren();
    const auto = document.createElement("option");
    auto.value = "";
    auto.textContent = "Automático (Enrutador + Decisión eligen)";
    selModelo.append(auto);
    for (const m of e.modelos_chat) {
      const o = document.createElement("option");
      o.value = m.key;
      o.textContent = (m.vision ? "👁 " : "") + m.name + " · " + m.gb + " GB";
      selModelo.append(o);
    }
    if (actual) selModelo.value = actual;
  }
  if (enviar) enviar.disabled = ocupado;
}

async function refrescar() {
  if (!vista) return;
  try {
    pintarEstado(await api("/v1/orquestador/estado"));
  } catch (err) {
    if (chip) {
      chip.dataset.estado = "apagado";
      chip.textContent = "⚠ Sin conexión con Matick: " + (err?.message || "revisa que el servidor esté abierto");
    }
    if (chipDecision) chipDecision.textContent = "🎯 Decisión: sin conexión";
    if (chipModelo) chipModelo.textContent = "⚡ Sin conexión";
  }
}

btnPreparar?.addEventListener("click", async () => {
  if (ocupado) return;
  btnPreparar.disabled = true;
  try {
    const r = await api("/v1/orquestador/preparar", {});
    if (r.estado) pintarEstado(r.estado);
  } catch (err) {
    mensajes.push({ role: "assistant", content: "⚠️ " + err.message });
    guardar();
    pintar(false);
  } finally {
    btnPreparar.disabled = false;
  }
});

btnNueva?.addEventListener("click", () => {
  mensajes = [];
  convId = "orq-" + Date.now().toString(36);
  try {
    localStorage.setItem(CLAVE_CONV, convId);
  } catch { /* sin almacenamiento */ }
  guardar();
  pintar(false);
});

form?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (ocupado) return;
  const texto = String(caja?.value || "").trim();
  if (!texto) return;
  caja.value = "";
  mensajes.push({ role: "user", content: texto });
  guardar();
  ocupado = true;
  pintar(true);
  pintarEstado(ultimoEstado);
  const historial = mensajes.map((m) => ({ role: m.role, content: m.content }));
  try {
    const cuerpo = {
      messages: historial,
      conversacion_id: convId,
      cambio_auto_modelo: chkAuto ? chkAuto.checked !== false : true,
      permitir_moe: Boolean(chkMoe?.checked),
      modelo_forzado: selModelo?.value || undefined,
    };
    const r = await api("/v1/orquestador/chat", cuerpo);
    const contenido = String(r.content || "(El Orquestador no devolvió texto.)");
    mensajes.push({ role: "assistant", content: contenido, orquestador: r.orquestador });
    guardar();
    try {
      await api("/v1/conversaciones", {
        accion: "guardar",
        id: convId,
        titulo: texto.slice(0, 80),
        mensajes: mensajes.map((m) => ({ role: m.role, content: m.content, meta: m.orquestador ? { orquestador: m.orquestador } : undefined })),
        modo: "orquestador",
      });
    } catch { /* el chat ya se mostró aunque no se guarde */ }
  } catch (err) {
    mensajes.push({ role: "assistant", content: "⚠️ " + err.message });
    guardar();
  } finally {
    ocupado = false;
    pintar(false);
    refrescar().catch(() => null);
  }
});

caja?.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) {
    ev.preventDefault();
    form.requestSubmit();
  }
});

window.matickOrquestador = { actualizar: refrescar };
pintar(false);
refrescar().catch(() => null);
