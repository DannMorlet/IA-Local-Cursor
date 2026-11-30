// Vista «Gemini Studio»: Chat Gemini 4 (SSE), Deep Research, Nano Banana 2.1 y Voz TTS en Matick Studio LM.
import { markdownAHtml } from "./markdown.mjs?v=20261109-excel";

const vista = document.getElementById("view-gemini");
const chip = document.getElementById("gm-estado");
const btnClaveToggle = document.getElementById("gm-clave-toggle");
const btnUsarGlobal = document.getElementById("gm-usar-global");
const panelClave = document.getElementById("gm-clave-panel");
const inputClave = document.getElementById("gm-clave-input");
const btnClaveGuardar = document.getElementById("gm-clave-guardar");
const btnClaveProbar = document.getElementById("gm-clave-probar");
const btnClaveBorrar = document.getElementById("gm-clave-borrar");
const avisoClave = document.getElementById("gm-clave-aviso");

const tabs = [...document.querySelectorAll("#view-gemini .gm-tab")];
const paneles = {
  chat: document.getElementById("gm-panel-chat"),
  research: document.getElementById("gm-panel-research"),
  imagen: document.getElementById("gm-panel-imagen"),
  voz: document.getElementById("gm-panel-voz"),
};

// Chat Gemini 4
const selModelo = document.getElementById("gm-modelo");
const selPensar = document.getElementById("gm-pensar");
const chkSearch = document.getElementById("gm-search");
const btnNueva = document.getElementById("gm-nueva");
const pillHilo = document.getElementById("gm-hilo-pill");
const listaChat = document.getElementById("gm-lista");
const zonaAdjChat = document.getElementById("gm-adjuntos");
const formChat = document.getElementById("gm-form");
const archivoChat = document.getElementById("gm-archivo");
const btnAdjChat = document.getElementById("gm-adjuntar");
const cajaChat = document.getElementById("gm-texto");
const btnEnviarChat = document.getElementById("gm-enviar");

// Deep Research
const selAgenteInv = document.getElementById("gm-inv-agente");
const formInv = document.getElementById("gm-inv-form");
const cajaInv = document.getElementById("gm-inv-texto");
const btnLanzarInv = document.getElementById("gm-inv-lanzar");
const listaInv = document.getElementById("gm-inv-lista");
const cajaReporte = document.getElementById("gm-reporte-box");
const tituloReporte = document.getElementById("gm-reporte-titulo");
const cuerpoReporte = document.getElementById("gm-reporte-cuerpo");
const btnCopiarReporte = document.getElementById("gm-reporte-copiar");

// Imagen (Nano Banana 2.1)
const selImgModelo = document.getElementById("gm-img-modelo");
const selImgRatio = document.getElementById("gm-img-ratio");
const selImgTam = document.getElementById("gm-img-tam");
const chkImgSearch = document.getElementById("gm-img-search");
const pillImgEdit = document.getElementById("gm-img-edit-pill");
const btnImgLimpiarEdit = document.getElementById("gm-img-edit-clear");
const zonaAdjImg = document.getElementById("gm-img-adjuntos");
const formImg = document.getElementById("gm-img-form");
const archivoImg = document.getElementById("gm-img-archivo");
const btnAdjImg = document.getElementById("gm-img-adjuntar");
const cajaImg = document.getElementById("gm-img-texto");
const btnGenerarImg = document.getElementById("gm-img-generar");
const galeriaImg = document.getElementById("gm-galeria");

// Voz TTS
const selVozModelo = document.getElementById("gm-voz-modelo");
const selVoz1 = document.getElementById("gm-voz-1");
const chkVozMulti = document.getElementById("gm-voz-multi");
const selVoz2 = document.getElementById("gm-voz-2");
const inputVozEstilo = document.getElementById("gm-voz-estilo");
const formVoz = document.getElementById("gm-voz-form");
const cajaVoz = document.getElementById("gm-voz-texto");
const btnGenerarVoz = document.getElementById("gm-voz-generar");
const listaAudios = document.getElementById("gm-audios");

const STORAGE_CHAT = "matick-gemini-chat-v1";
const STORAGE_PREV = "matick-gemini-prev-id-v1";
const STORAGE_MODEL = "matick-gemini-model";
const STORAGE_THINK = "matick-gemini-thinking";
const STORAGE_SEARCH = "matick-gemini-search";

let token = "";
let tabActual = "chat";
let ultimoEstado = null;
let ocupadoChat = false;
let mensajes = [];
let prevInteractionId = "";
let pendientesChat = [];
let pendientesImg = [];
let imgEditPrevId = "";
let ultimoReporteMd = "";
let pollTimer = null;
const blobCache = new Map();

try {
  mensajes = JSON.parse(localStorage.getItem(STORAGE_CHAT) || "[]");
  if (!Array.isArray(mensajes)) mensajes = [];
} catch { mensajes = []; }
try {
  prevInteractionId = localStorage.getItem(STORAGE_PREV) || "";
} catch { prevInteractionId = ""; }

function guardarChat() {
  try {
    localStorage.setItem(STORAGE_CHAT, JSON.stringify(mensajes.slice(-40)));
    localStorage.setItem(STORAGE_PREV, prevInteractionId || "");
  } catch { /* sin almacenamiento */ }
}

function dataUrlABlobUrl(dataUrl) {
  const [cab, b64] = String(dataUrl || "").split(",");
  const tipo = (cab?.match(/data:([^;]+)/) || [])[1] || "image/jpeg";
  const bin = atob(b64 || "");
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([bytes], { type: tipo }));
}

function blobADataUrl(blob) {
  return new Promise((ok, mal) => {
    const r = new FileReader();
    r.onload = () => ok(r.result);
    r.onerror = mal;
    r.readAsDataURL(blob);
  });
}

async function reducirImagen(bitmap, lado, calidad) {
  const k = Math.min(1, lado / Math.max(bitmap.width, bitmap.height));
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(bitmap.width * k));
  c.height = Math.max(1, Math.round(bitmap.height * k));
  const g = c.getContext("2d");
  g.fillStyle = "#fff";
  g.fillRect(0, 0, c.width, c.height);
  g.drawImage(bitmap, 0, 0, c.width, c.height);
  return blobADataUrl(await new Promise(ok => c.toBlob(ok, "image/jpeg", calidad)));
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
  if (!r.ok) throw new Error(j.error || ("Error HTTP " + r.status));
  return j;
}

async function cargarBlobProtegido(url) {
  if (!url) return "";
  if (blobCache.has(url)) return blobCache.get(url);
  const r = await fetch(url, {
    headers: { Authorization: "Bearer " + await obtenerToken() },
    cache: "no-store",
  });
  if (!r.ok) return "";
  const b = await r.blob();
  const objUrl = URL.createObjectURL(b);
  blobCache.set(url, objUrl);
  return objUrl;
}

function mostrarAvisoClave(texto) {
  if (!avisoClave) return;
  avisoClave.textContent = texto || "";
  avisoClave.hidden = !texto;
}

function pintarEstadoChip(est, trabajandoTexto = "") {
  if (!chip) return;
  if (trabajandoTexto) {
    chip.dataset.estado = "trabajando";
    chip.textContent = "● " + trabajandoTexto;
    return;
  }
  if (est?.configurada) {
    chip.dataset.estado = "listo";
    chip.textContent = "● API lista · " + (est.cuenta || "configurada");
  } else {
    chip.dataset.estado = "falta";
    chip.textContent = "○ Falta API key";
  }
}

function pintarHiloPill() {
  if (!pillHilo) return;
  pillHilo.textContent = prevInteractionId
    ? ("Memoria stateful activa · " + prevInteractionId.slice(0, 14) + "…")
    : "Conversación nueva (Interactions API)";
}

function llenarSelect(el, items, claveTexto = "nombre") {
  if (!el || !Array.isArray(items) || !items.length) return;
  const previo = el.value;
  el.replaceChildren();
  for (const it of items) {
    const opt = document.createElement("option");
    opt.value = it.id;
    opt.textContent = claveTexto === "estilo" ? (it.id + " · " + it.estilo) : it.nombre;
    if (it.descripcion) opt.title = it.descripcion;
    el.append(opt);
  }
  if (previo && items.some(it => it.id === previo)) el.value = previo;
}

function abrirTab(nombre) {
  if (!paneles[nombre]) return;
  tabActual = nombre;
  for (const t of tabs) {
    const act = t.dataset.gmTab === nombre;
    t.setAttribute("aria-selected", String(act));
  }
  for (const [k, p] of Object.entries(paneles)) {
    if (p) p.hidden = k !== nombre;
  }
  if (nombre === "research") programarPollInv();
}

function abrirClave(mostrar = true) {
  if (panelClave) panelClave.hidden = !mostrar;
  if (mostrar) inputClave?.focus();
}

async function agregarImagenesA(listaDestino, archivos, onPintar) {
  const imgs = [...archivos].filter(a => a && a.type && a.type.startsWith("image/"));
  for (const a of imgs) {
    if (listaDestino.length >= 6) break;
    try {
      const bm = await createImageBitmap(a);
      listaDestino.push({ grande: await reducirImagen(bm, 1536, 0.9), mini: await reducirImagen(bm, 240, 0.72) });
      bm.close?.();
    } catch { /* imagen ilegible */ }
  }
  onPintar();
}

function pintarAdjuntos(zona, listaDestino, onPintar) {
  if (!zona) return;
  zona.replaceChildren();
  zona.hidden = !listaDestino.length;
  listaDestino.forEach((p, i) => {
    const d = document.createElement("div"); d.className = "gm-adjunto";
    const im = document.createElement("img"); im.src = dataUrlABlobUrl(p.mini); im.alt = "Imagen " + (i + 1);
    const x = document.createElement("button"); x.type = "button"; x.className = "gm-quitar"; x.textContent = "×";
    x.setAttribute("aria-label", "Quitar imagen " + (i + 1));
    x.addEventListener("click", () => { listaDestino.splice(i, 1); onPintar(); });
    d.append(im, x);
    zona.append(d);
  });
}

function burbujaChat(msj, extra = "") {
  const rol = msj.role === "user" ? "user" : "assistant";
  const m = document.createElement("div");
  m.className = "message " + rol + (extra ? " " + extra : "");
  const b = document.createElement("span");
  b.className = "byline";
  b.textContent = rol === "user" ? "TÚ" : ("GEMINI" + (msj.model ? " · " + msj.model : ""));
  m.append(b);

  if (msj.minis?.length) {
    const g = document.createElement("div"); g.className = "gm-fotos";
    for (const mini of msj.minis) {
      const im = document.createElement("img"); im.src = dataUrlABlobUrl(mini); im.alt = "Imagen adjunta";
      g.append(im);
    }
    m.append(g);
  }
  if (msj.aviso) {
    const av = document.createElement("div"); av.className = "gm-aviso";
    av.textContent = "ℹ " + msj.aviso;
    m.append(av);
  }
  if (msj.pensamiento) {
    const det = document.createElement("details"); det.className = "gm-bloque-det";
    if (extra === "gm-pensando") det.open = true;
    const sum = document.createElement("summary");
    sum.textContent = "💡 Razonamiento de Gemini";
    const p = document.createElement("div"); p.className = "gm-pens-txt"; p.textContent = msj.pensamiento;
    det.append(sum, p);
    m.append(det);
  }
  if (msj.consultas?.length) {
    const det = document.createElement("details"); det.className = "gm-bloque-det";
    const sum = document.createElement("summary");
    sum.textContent = "🔎 Google Search (" + msj.consultas.length + ")";
    const p = document.createElement("div"); p.className = "gm-pens-txt"; p.textContent = msj.consultas.join(" · ");
    det.append(sum, p);
    m.append(det);
  }
  if (rol === "assistant") {
    const c = document.createElement("div");
    c.className = "md chat-answer-body";
    c.innerHTML = markdownAHtml(msj.content || "");
    m.append(c);
  } else if (msj.content) {
    const c = document.createElement("span");
    c.textContent = msj.content;
    m.append(c);
  }
  if (msj.fuentes?.length) {
    const fwrap = document.createElement("div"); fwrap.className = "gm-fuentes";
    for (const f of msj.fuentes.slice(0, 8)) {
      const a = document.createElement("a");
      a.className = "gm-fuente";
      a.href = f.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "↗ " + (f.titulo || f.url);
      fwrap.append(a);
    }
    m.append(fwrap);
  }
  if (msj.usage?.total_tokens || msj.duracion_ms) {
    const pie = document.createElement("div"); pie.className = "gm-meta-pie";
    const partes = [];
    if (msj.usage?.input_tokens) partes.push(msj.usage.input_tokens + " entrada");
    if (msj.usage?.output_tokens) partes.push(msj.usage.output_tokens + " salida");
    if (msj.usage?.thought_tokens) partes.push(msj.usage.thought_tokens + " pensamiento");
    if (msj.duracion_ms) partes.push((msj.duracion_ms / 1000).toFixed(1) + " s");
    pie.textContent = partes.join(" · ");
    m.append(pie);
  }
  return m;
}

function pintarChat(enVivo = null) {
  if (!listaChat) return;
  listaChat.replaceChildren();
  if (!mensajes.length && !ocupadoChat) {
    const w = document.createElement("div"); w.className = "welcome";
    const l = document.createElement("span"); l.className = "mini-logo"; l.textContent = "✦";
    const h = document.createElement("h2"); h.textContent = "Gemini Studio en Matick";
    const p = document.createElement("p");
    p.textContent = ultimoEstado?.configurada
      ? "Usa Gemini 4 con Interactions API (streaming SSE, Google Search, visión y memoria stateful), Deep Research, Nano Banana 2.1 y Voz 3.8 TTS. También puedes escribir @gemini en el chat normal."
      : "Pega tu clave de Google AI Studio en «🔑 Clave API» (se cifra en tu PC con Windows DPAPI) para activar Gemini 4, Deep Research, Nano Banana 2.1, Voz TTS y @gemini.";
    w.append(l, h, p);
    listaChat.append(w);
    return;
  }
  for (const m of mensajes) listaChat.append(burbujaChat(m));
  if (enVivo) listaChat.append(burbujaChat(enVivo, "gm-pensando"));
  listaChat.scrollTop = listaChat.scrollHeight;
}

async function enviarChat(e) {
  e.preventDefault();
  if (ocupadoChat) return;
  const texto = cajaChat.value.trim();
  if (!texto && !pendientesChat.length) return;
  if (!ultimoEstado?.configurada) {
    abrirClave(true);
    mostrarAvisoClave("Configura primero tu clave de Gemini API para conversar con Gemini 4.");
    return;
  }
  const imgsEnviar = pendientesChat.map(p => p.grande);
  const minis = pendientesChat.map(p => p.mini);
  pendientesChat = [];
  pintarAdjuntos(zonaAdjChat, pendientesChat, () => pintarAdjuntos(zonaAdjChat, pendientesChat, () => {}));
  cajaChat.value = "";
  mensajes.push({ role: "user", content: texto, minis });
  ocupadoChat = true;
  btnEnviarChat.disabled = true;
  pintarEstadoChip(ultimoEstado, "Respondiendo…");
  const vivo = { role: "assistant", model: selModelo?.value || "gemini-4-hydrogen", content: "", pensamiento: "", consultas: [], fuentes: [] };
  pintarChat(vivo);

  try {
    const resp = await fetch("/v1/gemini/chat", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + await obtenerToken(),
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        prompt: texto,
        model: selModelo?.value || "gemini-4-hydrogen",
        thinking_level: selPensar?.value || "medium",
        google_search: Boolean(chkSearch?.checked),
        previous_interaction_id: prevInteractionId,
        imagenes: imgsEnviar,
        stream: true,
      }),
    });
    if (!resp.ok || !resp.body) {
      let errTxt = "Error HTTP " + resp.status;
      try { const j = await resp.json(); if (j.error) errTxt = j.error; } catch {}
      throw new Error(errTxt);
    }
    const lector = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let finalRes = null;

    while (true) {
      const { value, done } = await lector.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const trozos = buf.split("\n\n");
      buf = trozos.pop() || "";
      for (const trozo of trozos) {
        const linea = trozo.split("\n").find(l => l.startsWith("data:"));
        if (!linea) continue;
        let ev = null;
        try { ev = JSON.parse(linea.slice(5).trim()); } catch { continue; }
        if (!ev) continue;
        if (ev.tipo === "meta" && ev.interaction_id) {
          prevInteractionId = ev.interaction_id;
          pintarHiloPill();
        } else if (ev.tipo === "pensamiento") {
          vivo.pensamiento += ev.texto || "";
          pintarChat(vivo);
        } else if (ev.tipo === "delta") {
          vivo.content += ev.texto || "";
          pintarChat(vivo);
        } else if (ev.tipo === "busqueda" && ev.consulta) {
          vivo.consultas.push(ev.consulta);
          pintarChat(vivo);
        } else if (ev.tipo === "fuente" && ev.url) {
          vivo.fuentes.push({ titulo: ev.titulo, url: ev.url });
          pintarChat(vivo);
        } else if (ev.tipo === "aviso" && ev.texto) {
          vivo.aviso = ev.texto;
          pintarChat(vivo);
        } else if (ev.tipo === "done") {
          finalRes = ev.response || null;
        } else if (ev.tipo === "error") {
          throw new Error(ev.error || "Error durante el streaming de Gemini.");
        }
      }
    }
    if (finalRes?.id) prevInteractionId = finalRes.id;
    mensajes.push({
      role: "assistant",
      model: finalRes?.model || vivo.model,
      content: (finalRes?.texto || vivo.content || "(sin texto)").trim(),
      aviso: finalRes?.aviso || vivo.aviso || "",
      pensamiento: finalRes?.pensamiento || vivo.pensamiento,
      consultas: finalRes?.consultas || vivo.consultas,
      fuentes: finalRes?.fuentes || vivo.fuentes,
      usage: finalRes?.usage || null,
      duracion_ms: finalRes?.duracion_ms || 0,
    });
    guardarChat();
    pintarHiloPill();
  } catch (err) {
    mensajes.push({ role: "assistant", model: selModelo?.value || "gemini", content: "⚠ " + err.message });
    guardarChat();
  } finally {
    ocupadoChat = false;
    btnEnviarChat.disabled = false;
    pintarEstadoChip(ultimoEstado);
    pintarChat();
  }
}

// ------------------------------------------------------------------ Deep Research
function pintarInvestigaciones(items) {
  if (!listaInv) return;
  listaInv.replaceChildren();
  const lista = Array.isArray(items) ? items : [];
  if (!lista.length) {
    const p = document.createElement("p"); p.className = "gm-vacio";
    p.textContent = "Aún no has lanzado investigaciones de Deep Research. Escribe un tema complejo arriba y Gemini investigará en segundo plano con fuentes citadas.";
    listaInv.append(p);
    return;
  }
  for (const it of lista) {
    const row = document.createElement("div"); row.className = "gm-inv-item";
    const info = document.createElement("div"); info.className = "gm-inv-info";
    const st = document.createElement("strong"); st.textContent = it.prompt || it.id;
    const sm = document.createElement("small");
    const estadoEtq = { completed: "✓ Completado", in_progress: "⏳ Investigando…", queued: "⏳ En cola…", failed: "⚠ Falló", cancelled: "Cancelado" }[it.status] || it.status;
    sm.textContent = `${estadoEtq} · ${it.agent || "deep-research"} · ${it.id.slice(0, 18)}`;
    info.append(st, sm);

    const acc = document.createElement("div"); acc.className = "gm-inv-acciones";
    const btnVer = document.createElement("button"); btnVer.type = "button"; btnVer.className = "ghost";
    btnVer.textContent = it.status === "completed" ? "Ver reporte" : "Consultar estado";
    btnVer.addEventListener("click", () => consultarInv(it.id));
    acc.append(btnVer);
    row.append(info, acc);
    listaInv.append(row);
  }
}

async function consultarInv(id, silencioso = false) {
  try {
    if (!silencioso) pintarEstadoChip(ultimoEstado, "Consultando Deep Research…");
    const res = await api("/v1/gemini/investigacion?id=" + encodeURIComponent(id));
    if (ultimoEstado) {
      const prev = (ultimoEstado.investigaciones || []).filter(x => x.id !== res.id);
      ultimoEstado.investigaciones = [res, ...prev];
      pintarInvestigaciones(ultimoEstado.investigaciones);
    }
    if (res.texto || res.error) {
      ultimoReporteMd = res.texto || ("⚠ " + res.error);
      if (cajaReporte) cajaReporte.hidden = false;
      if (tituloReporte) tituloReporte.textContent = (res.prompt || res.id) + " (" + res.status + ")";
      if (cuerpoReporte) cuerpoReporte.innerHTML = markdownAHtml(ultimoReporteMd);
    }
  } catch (err) {
    if (!silencioso && cajaReporte && cuerpoReporte) {
      cajaReporte.hidden = false;
      cuerpoReporte.textContent = "⚠ " + err.message;
    }
  } finally {
    if (!silencioso) pintarEstadoChip(ultimoEstado);
  }
}

function programarPollInv() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  pollTimer = setInterval(() => {
    if (!vista || vista.classList.contains("hidden") || tabActual !== "research") return;
    const pendientes = (ultimoEstado?.investigaciones || []).filter(x => x.status === "in_progress" || x.status === "queued");
    if (pendientes.length) consultarInv(pendientes[0].id, true);
  }, 8000);
}

async function lanzarInvestigacion(e) {
  e.preventDefault();
  const tema = cajaInv.value.trim();
  if (!tema) return;
  if (!ultimoEstado?.configurada) { abrirClave(true); mostrarAvisoClave("Configura primero tu clave de Gemini API."); return; }
  btnLanzarInv.disabled = true;
  pintarEstadoChip(ultimoEstado, "Iniciando Deep Research…");
  try {
    const reg = await api("/v1/gemini/investigacion", {
      prompt: tema,
      agent: selAgenteInv?.value || "deep-research-preview-04-2026",
    });
    cajaInv.value = "";
    ultimoEstado.investigaciones = [reg, ...(ultimoEstado.investigaciones || []).filter(x => x.id !== reg.id)];
    pintarInvestigaciones(ultimoEstado.investigaciones);
    programarPollInv();
  } catch (err) {
    if (cajaReporte && cuerpoReporte) {
      cajaReporte.hidden = false;
      tituloReporte.textContent = "Error al iniciar Deep Research";
      cuerpoReporte.textContent = "⚠ " + err.message;
    }
  } finally {
    btnLanzarInv.disabled = false;
    pintarEstadoChip(ultimoEstado);
  }
}

// ------------------------------------------------------------------ Nano Banana 2.1
function actualizarEditPill() {
  if (!pillImgEdit || !btnImgLimpiarEdit) return;
  const activo = Boolean(imgEditPrevId);
  pillImgEdit.hidden = !activo;
  btnImgLimpiarEdit.hidden = !activo;
  if (activo) pillImgEdit.textContent = "Editando turno: " + imgEditPrevId.slice(0, 14) + "…";
}

async function pintarGaleria(items) {
  if (!galeriaImg) return;
  galeriaImg.replaceChildren();
  const lista = Array.isArray(items) ? items : [];
  if (!lista.length) {
    const p = document.createElement("p"); p.className = "gm-vacio";
    p.textContent = "Genera imágenes o infografías con Nano Banana 2.1. Después puedes editar cualquier resultado en un turno siguiente.";
    galeriaImg.append(p);
    return;
  }
  for (const it of lista) {
    const card = document.createElement("div"); card.className = "gm-img-card";
    const img = document.createElement("img"); img.alt = it.prompt || "Imagen generada con Nano Banana";
    const p = document.createElement("p"); p.textContent = it.prompt || it.nombre;
    const acc = document.createElement("div"); acc.className = "gm-img-acciones";
    if (it.interaction_id) {
      const btnEd = document.createElement("button"); btnEd.type = "button"; btnEd.className = "ghost";
      btnEd.textContent = "✎ Editar siguiente";
      btnEd.addEventListener("click", () => {
        imgEditPrevId = it.interaction_id;
        actualizarEditPill();
        cajaImg?.focus();
      });
      acc.append(btnEd);
    }
    const btnDesc = document.createElement("button"); btnDesc.type = "button"; btnDesc.className = "ghost";
    btnDesc.textContent = "⬇ Descargar";
    btnDesc.addEventListener("click", async () => {
      const blobUrl = await cargarBlobProtegido(it.url);
      if (!blobUrl) return;
      const a = document.createElement("a"); a.href = blobUrl; a.download = it.nombre || "nanobanana.png";
      a.click();
    });
    acc.append(btnDesc);
    card.append(img, p, acc);
    galeriaImg.append(card);
    cargarBlobProtegido(it.url).then(u => { if (u) img.src = u; });
  }
}

async function generarImagen(e) {
  e.preventDefault();
  const desc = cajaImg.value.trim();
  if (!desc) return;
  if (!ultimoEstado?.configurada) { abrirClave(true); mostrarAvisoClave("Configura primero tu clave de Gemini API."); return; }
  btnGenerarImg.disabled = true;
  pintarEstadoChip(ultimoEstado, "Generando imagen…");
  try {
    const res = await api("/v1/gemini/imagen", {
      prompt: desc,
      model: selImgModelo?.value || "gemini-nano-banana-2.1",
      aspect_ratio: selImgRatio?.value || "1:1",
      image_size: selImgTam?.value || "1K",
      google_search: Boolean(chkImgSearch?.checked),
      previous_interaction_id: imgEditPrevId,
      imagenes: pendientesImg.map(p => p.grande),
    });
    cajaImg.value = "";
    pendientesImg = [];
    pintarAdjuntos(zonaAdjImg, pendientesImg, () => pintarAdjuntos(zonaAdjImg, pendientesImg, () => {}));
    if (res.interaction_id) {
      imgEditPrevId = res.interaction_id;
      actualizarEditPill();
    }
    ultimoEstado.galeria = [...(res.imagenes || []), ...(ultimoEstado.galeria || [])];
    await pintarGaleria(ultimoEstado.galeria);
  } catch (err) {
    const aviso = document.createElement("div"); aviso.className = "gm-aviso"; aviso.textContent = "⚠ " + err.message;
    galeriaImg?.prepend(aviso);
  } finally {
    btnGenerarImg.disabled = false;
    pintarEstadoChip(ultimoEstado);
  }
}

// ------------------------------------------------------------------ Voz TTS
async function pintarAudios(items) {
  if (!listaAudios) return;
  listaAudios.replaceChildren();
  const lista = Array.isArray(items) ? items : [];
  if (!lista.length) {
    const p = document.createElement("p"); p.className = "gm-vacio";
    p.textContent = "Genera locuciones expresivas o diálogos de dos voces (ej. «Ana: Hola… / Luis: ¿Qué tal?») con Gemini 3.8 TTS.";
    listaAudios.append(p);
    return;
  }
  for (const it of lista) {
    const card = document.createElement("div"); card.className = "gm-audio-card";
    const head = document.createElement("div"); head.className = "gm-audio-head";
    const info = document.createElement("strong"); info.textContent = `${it.voz || "TTS"} · ${it.model || "gemini-3.8-flash-tts"}`;
    const btnDesc = document.createElement("button"); btnDesc.type = "button"; btnDesc.className = "ghost";
    btnDesc.textContent = "⬇ WAV";
    btnDesc.addEventListener("click", async () => {
      const u = await cargarBlobProtegido(it.url);
      if (!u) return;
      const a = document.createElement("a"); a.href = u; a.download = it.nombre || "gemini-tts.wav";
      a.click();
    });
    head.append(info, btnDesc);
    const p = document.createElement("p"); p.className = "gm-vacio"; p.textContent = it.texto || it.nombre;
    const audio = document.createElement("audio"); audio.controls = true; audio.preload = "metadata";
    card.append(head, p, audio);
    listaAudios.append(card);
    cargarBlobProtegido(it.url).then(u => { if (u) audio.src = u; });
  }
}

async function generarVoz(e) {
  e.preventDefault();
  const texto = cajaVoz.value.trim();
  if (!texto) return;
  if (!ultimoEstado?.configurada) { abrirClave(true); mostrarAvisoClave("Configura primero tu clave de Gemini API."); return; }
  btnGenerarVoz.disabled = true;
  pintarEstadoChip(ultimoEstado, "Sintetizando voz…");
  try {
    const res = await api("/v1/gemini/voz", {
      texto,
      model: selVozModelo?.value || "gemini-3.8-flash-tts",
      voz: selVoz1?.value || "Kore",
      estilo: inputVozEstilo?.value?.trim() || "",
      multi_hablante: Boolean(chkVozMulti?.checked),
      voz_secundaria: selVoz2?.value || "Puck",
    });
    if (res.audio) {
      ultimoEstado.audios = [res.audio, ...(ultimoEstado.audios || [])];
      await pintarAudios(ultimoEstado.audios);
    }
  } catch (err) {
    const aviso = document.createElement("div"); aviso.className = "gm-aviso"; aviso.textContent = "⚠ " + err.message;
    listaAudios?.prepend(aviso);
  } finally {
    btnGenerarVoz.disabled = false;
    pintarEstadoChip(ultimoEstado);
  }
}

// ------------------------------------------------------------------ Clave API + Ciclo de vida
async function actualizar() {
  if (!vista) return;
  try {
    const est = await api("/v1/gemini");
    ultimoEstado = est;
    pintarEstadoChip(est);
    llenarSelect(selModelo, est.modelos_chat);
    try {
      const mGuard = localStorage.getItem(STORAGE_MODEL);
      if (mGuard && selModelo && est.modelos_chat?.some(x => x.id === mGuard)) selModelo.value = mGuard;
      const tGuard = localStorage.getItem(STORAGE_THINK);
      if (tGuard && selPensar && ["low", "medium", "high"].includes(tGuard)) selPensar.value = tGuard;
      if (chkSearch) chkSearch.checked = localStorage.getItem(STORAGE_SEARCH) === "1";
    } catch {}
    llenarSelect(selAgenteInv, est.agentes_investigacion);
    llenarSelect(selImgModelo, est.modelos_imagen);
    llenarSelect(selVozModelo, est.modelos_voz);
    llenarSelect(selVoz1, est.voces_tts, "estilo");
    llenarSelect(selVoz2, est.voces_tts, "estilo");
    if (selVoz2 && selVoz2.value === "Kore") selVoz2.value = "Puck";
    pintarHiloPill();
    pintarChat();
    pintarInvestigaciones(est.investigaciones);
    pintarGaleria(est.galeria);
    pintarAudios(est.audios);
    if (!est.configurada && panelClave) panelClave.hidden = false;
  } catch (err) {
    if (chip) { chip.dataset.estado = "falta"; chip.textContent = "○ Conecta Matick"; }
    pintarChat();
  }
}

if (vista) {
  tabs.forEach(t => t.addEventListener("click", () => abrirTab(t.dataset.gmTab)));
  btnClaveToggle?.addEventListener("click", () => { if (panelClave) panelClave.hidden = !panelClave.hidden; });
  btnUsarGlobal?.addEventListener("click", () => { window.matickApp?.toggleGemini?.(); });
  const publicarPrefs = () => {
    try {
      if (selModelo?.value) localStorage.setItem(STORAGE_MODEL, selModelo.value);
      if (selPensar?.value) localStorage.setItem(STORAGE_THINK, selPensar.value);
      if (chkSearch) localStorage.setItem(STORAGE_SEARCH, chkSearch.checked ? "1" : "0");
    } catch {}
    window.dispatchEvent(new CustomEvent("matick:gemini-config"));
  };
  selModelo?.addEventListener("change", publicarPrefs);
  selPensar?.addEventListener("change", publicarPrefs);
  chkSearch?.addEventListener("change", publicarPrefs);
  window.addEventListener("matick:gemini-config", () => {
    try {
      const m = localStorage.getItem(STORAGE_MODEL);
      if (m && selModelo && [...selModelo.options].some(o => o.value === m)) selModelo.value = m;
      const t = localStorage.getItem(STORAGE_THINK);
      if (t && selPensar && ["low", "medium", "high"].includes(t)) selPensar.value = t;
      if (chkSearch) chkSearch.checked = localStorage.getItem(STORAGE_SEARCH) === "1";
    } catch {}
  });
  btnClaveGuardar?.addEventListener("click", async () => {
    const val = inputClave?.value?.trim() || "";
    if (!val) { mostrarAvisoClave("Pega tu clave de Google AI Studio primero."); return; }
    btnClaveGuardar.disabled = true;
    try {
      const est = await api("/v1/gemini/clave", { accion: "guardar", api_key: val });
      inputClave.value = "";
      ultimoEstado = est;
      pintarEstadoChip(est);
      mostrarAvisoClave("✓ Clave guardada y cifrada con Windows DPAPI (" + (est.cuenta || "") + "). Ya funcionan Gemini Studio y @gemini.");
      pintarChat();
    } catch (err) {
      mostrarAvisoClave("⚠ " + err.message);
    } finally {
      btnClaveGuardar.disabled = false;
    }
  });
  btnClaveProbar?.addEventListener("click", async () => {
    btnClaveProbar.disabled = true;
    mostrarAvisoClave("Probando conexión con Google Gemini API…");
    try {
      const val = inputClave?.value?.trim() || "";
      const res = await api("/v1/gemini/clave", { accion: "verificar", ...(val ? { api_key: val } : {}) });
      mostrarAvisoClave("✓ " + (res.mensaje || "Conexión verificada") + " (" + (res.cuenta || "") + ").");
    } catch (err) {
      mostrarAvisoClave("⚠ " + err.message);
    } finally {
      btnClaveProbar.disabled = false;
    }
  });
  btnClaveBorrar?.addEventListener("click", async () => {
    btnClaveBorrar.disabled = true;
    try {
      const est = await api("/v1/gemini/clave", { accion: "eliminar" });
      ultimoEstado = est;
      pintarEstadoChip(est);
      mostrarAvisoClave(est.configurada ? "Se eliminó el archivo DPAPI, pero sigue activa la variable de entorno." : "Clave eliminada de esta PC.");
      pintarChat();
    } catch (err) {
      mostrarAvisoClave("⚠ " + err.message);
    } finally {
      btnClaveBorrar.disabled = false;
    }
  });

  btnNueva?.addEventListener("click", () => {
    mensajes = [];
    prevInteractionId = "";
    guardarChat();
    pintarHiloPill();
    pintarChat();
  });
  btnAdjChat?.addEventListener("click", () => archivoChat?.click());
  archivoChat?.addEventListener("change", () => {
    if (archivoChat.files?.length) {
      agregarImagenesA(pendientesChat, archivoChat.files, () => pintarAdjuntos(zonaAdjChat, pendientesChat, () => pintarAdjuntos(zonaAdjChat, pendientesChat, () => {})));
    }
    archivoChat.value = "";
  });
  cajaChat?.addEventListener("paste", e => {
    const items = [...(e.clipboardData?.items || [])].filter(i => i.type.startsWith("image/")).map(i => i.getAsFile()).filter(Boolean);
    if (items.length) {
      e.preventDefault();
      agregarImagenesA(pendientesChat, items, () => pintarAdjuntos(zonaAdjChat, pendientesChat, () => pintarAdjuntos(zonaAdjChat, pendientesChat, () => {})));
    }
  });
  cajaChat?.addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); formChat?.requestSubmit(); }
  });
  formChat?.addEventListener("submit", enviarChat);

  formInv?.addEventListener("submit", lanzarInvestigacion);
  btnCopiarReporte?.addEventListener("click", async () => {
    if (!ultimoReporteMd) return;
    try { await navigator.clipboard.writeText(ultimoReporteMd); btnCopiarReporte.textContent = "✓ Copiado"; setTimeout(() => { btnCopiarReporte.textContent = "Copiar Markdown"; }, 1800); } catch {}
  });

  btnImgLimpiarEdit?.addEventListener("click", () => { imgEditPrevId = ""; actualizarEditPill(); });
  btnAdjImg?.addEventListener("click", () => archivoImg?.click());
  archivoImg?.addEventListener("change", () => {
    if (archivoImg.files?.length) {
      agregarImagenesA(pendientesImg, archivoImg.files, () => pintarAdjuntos(zonaAdjImg, pendientesImg, () => pintarAdjuntos(zonaAdjImg, pendientesImg, () => {})));
    }
    archivoImg.value = "";
  });
  cajaImg?.addEventListener("paste", e => {
    const items = [...(e.clipboardData?.items || [])].filter(i => i.type.startsWith("image/")).map(i => i.getAsFile()).filter(Boolean);
    if (items.length) {
      e.preventDefault();
      agregarImagenesA(pendientesImg, items, () => pintarAdjuntos(zonaAdjImg, pendientesImg, () => pintarAdjuntos(zonaAdjImg, pendientesImg, () => {})));
    }
  });
  formImg?.addEventListener("submit", generarImagen);

  chkVozMulti?.addEventListener("change", () => { if (selVoz2) selVoz2.hidden = !chkVozMulti.checked; });
  formVoz?.addEventListener("submit", generarVoz);

  pintarHiloPill();
  pintarChat();
}

window.matickGemini = { actualizar, abrirTab, abrirClave };
