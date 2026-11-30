// Vista «Hermes»: chat y tareas autónomas con Hermes Agent integrado en Matick Studio LM.
import { markdownAHtml } from "./markdown.mjs?v=20261109-excel";

const vista = document.getElementById("view-hermes");
const lista = document.getElementById("hm-lista");
const form = document.getElementById("hm-form");
const caja = document.getElementById("hm-texto");
const enviar = document.getElementById("hm-enviar");
const chip = document.getElementById("hm-estado");
const selProv = document.getElementById("hm-proveedor");
const selRaz = document.getElementById("hm-razonamiento");
const btnTrabajo = document.getElementById("hm-trabajo-btn");
const btnSync = document.getElementById("hm-sync-btn");
const btnNueva = document.getElementById("hm-nueva");
const btnConsola = document.getElementById("hm-consola");
const btnAdjuntar = document.getElementById("hm-adjuntar");
const archivo = document.getElementById("hm-archivo");
const zonaAdjuntos = document.getElementById("hm-adjuntos");
const metaBar = document.getElementById("hm-meta");

const CLAVE = "matick-hermes-chat";
const CLAVE_CONV = "matick-hermes-conv";
let token = "";
let mensajes = [];
let pendientes = [];
let ocupado = false;
let ultimoEstado = null;
let convId = "";

try {
  mensajes = JSON.parse(localStorage.getItem(CLAVE) || "[]");
  if (!Array.isArray(mensajes)) mensajes = [];
} catch { mensajes = []; }
try {
  convId = localStorage.getItem(CLAVE_CONV) || ("hermes-" + Date.now().toString(36));
  localStorage.setItem(CLAVE_CONV, convId);
} catch { convId = "hermes-local"; }

function guardar() {
  try {
    localStorage.setItem(CLAVE, JSON.stringify(mensajes.slice(-50).map(({ imagenes, ...rest }) => rest)));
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

async function reducir(bitmap, lado, calidad) {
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

async function agregarImagenes(archivos) {
  const imgs = [...archivos].filter(a => a && a.type && a.type.startsWith("image/"));
  for (const a of imgs) {
    if (pendientes.length >= 4) break;
    try {
      const bm = await createImageBitmap(a);
      pendientes.push({ grande: await reducir(bm, 1536, 0.9), mini: await reducir(bm, 240, 0.72) });
      bm.close?.();
    } catch { /* imagen ilegible */ }
  }
  pintarPendientes();
}

function pintarPendientes() {
  if (!zonaAdjuntos) return;
  zonaAdjuntos.replaceChildren();
  zonaAdjuntos.hidden = !pendientes.length;
  pendientes.forEach((p, i) => {
    const d = document.createElement("div"); d.className = "hm-adjunto";
    const im = document.createElement("img"); im.src = dataUrlABlobUrl(p.mini); im.alt = "Imagen " + (i + 1);
    const x = document.createElement("button"); x.type = "button"; x.className = "hm-quitar"; x.textContent = "×";
    x.addEventListener("click", () => { pendientes.splice(i, 1); pintarPendientes(); });
    d.append(im, x);
    zonaAdjuntos.append(d);
  });
}

async function obtenerToken() {
  const tokApp = window.matickApp?.state?.token;
  if (tokApp) return tokApp;
  if (token) return token;
  token = (await (await fetch("/app/session.json", { cache: "no-store" })).json()).token || "";
  return token;
}

async function api(ruta, cuerpo) {
  const opciones = { headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" }, cache: "no-store" };
  if (cuerpo !== undefined) {
    opciones.method = "POST";
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = JSON.stringify(cuerpo);
  }
  const r = await fetch(ruta, opciones);
  if (r.status === 401) token = "";
  let j = {}; try { j = await r.json(); } catch { /* vacío */ }
  if (!r.ok) throw new Error(j.error || "Error " + r.status);
  return j;
}

function burbuja(rol, texto, extra, msj) {
  const m = document.createElement("div");
  m.className = "message " + rol + (extra ? " " + extra : "");
  const b = document.createElement("span");
  b.className = "byline";
  b.textContent = rol === "user" ? "TÚ" : "HERMES";
  m.append(b);
  if (msj?.minis?.length) {
    const g = document.createElement("div"); g.className = "hm-fotos";
    for (const mini of msj.minis) {
      const im = document.createElement("img"); im.src = dataUrlABlobUrl(mini); im.alt = "Imagen adjunta";
      g.append(im);
    }
    m.append(g);
  }
  if (Array.isArray(msj?.pasos) && msj.pasos.length) {
    const det = document.createElement("details"); det.className = "hm-pasos";
    if (extra === "hm-pensando") det.open = true;
    const usos = msj.pasos.filter(p => p.tipo === "tool_use").length;
    const sum = document.createElement("summary");
    sum.textContent = usos ? (`☤ ${usos} herramienta${usos === 1 ? "" : "s"} usada${usos === 1 ? "" : "s"}`) : "☤ Actividad de Hermes";
    det.append(sum);
    for (const p of msj.pasos) {
      const row = document.createElement("div"); row.className = "hm-paso";
      const code = document.createElement("code");
      code.textContent = p.tipo === "tool_use" ? ("▶ " + p.nombre) : ((p.is_error ? "⚠ " : "✓ ") + p.nombre);
      const span = document.createElement("span"); span.className = "hm-paso-res";
      span.textContent = p.tipo === "tool_use"
        ? (p.resumen || "ejecutando…")
        : ((p.duration_ms ? p.duration_ms + " ms · " : "") + (p.output || "listo"));
      row.append(code, span);
      det.append(row);
    }
    m.append(det);
  }
  if (rol === "assistant") {
    const c = document.createElement("div");
    c.className = "md chat-answer-body";
    c.innerHTML = markdownAHtml(texto || "");
    m.append(c);
  } else if (texto) {
    const c = document.createElement("span");
    c.textContent = texto;
    m.append(c);
  }
  return m;
}

function pintar(enVivoPasos = null, enVivoTexto = "") {
  if (!lista) return;
  lista.replaceChildren();
  if (!mensajes.length && !ocupado) {
    const w = document.createElement("div"); w.className = "welcome";
    const l = document.createElement("span"); l.className = "mini-logo"; l.textContent = "☤";
    const h = document.createElement("h2"); h.textContent = "Hermes Agent en Matick";
    const p = document.createElement("p");
    p.textContent = ultimoEstado?.instalado
      ? "Listo para trabajar con archivos, terminal, web, memorias y tus conectores MCP usando Matick Local o tu perfil."
      : "No se detectó hermes.exe en tools\\hermes ni en %LOCALAPPDATA%\\hermes.";
    w.append(l, h, p);
    lista.append(w);
    return;
  }
  for (const m of mensajes) lista.append(burbuja(m.role, m.content, "", m));
  if (ocupado) {
    lista.append(burbuja("assistant", enVivoTexto || "Hermes está pensando y preparando herramientas…", "hm-pensando", { pasos: enVivoPasos || [] }));
  }
  lista.scrollTop = lista.scrollHeight;
}

function pintarEstado(e) {
  if (!e) return;
  ultimoEstado = e;
  if (!chip) return;
  const inst = Boolean(e?.instalado);
  const trab = Boolean(e?.trabajando || ocupado);
  chip.dataset.estado = !inst ? "apagado" : trab ? "trabajando" : "listo";
  chip.textContent = !inst
    ? "No instalado"
    : trab
    ? "◌ Trabajando…"
    : ("● Listo" + (e.version ? " · " + e.version : ""));
  if (selProv && e?.config?.proveedor) selProv.value = e.config.proveedor;
  if (selRaz && e?.config?.razonamiento) selRaz.value = e.config.razonamiento;
  if (enviar) enviar.disabled = ocupado || !inst;
  if (btnConsola) btnConsola.disabled = !inst;
  if (btnSync) btnSync.disabled = !inst;
  if (btnTrabajo) {
    const act = window.matickAgentes?.catalogo?.()?.seleccion === "hermes";
    btnTrabajo.classList.toggle("primary", act);
    btnTrabajo.classList.toggle("ghost", !act);
    btnTrabajo.textContent = act ? "✓ Activo en Trabajo" : "⚡ Usar en Trabajo";
  }
  if (metaBar && e) {
    const pills = [];
    const provNom = e.config?.proveedor === "perfil"
      ? ("Perfil (" + (e.perfil?.provider || "auto") + (e.perfil?.model_default ? " · " + e.perfil.model_default : "") + ")")
      : ("Matick Local" + (e.modelo_matick ? " · " + e.modelo_matick : " (carga automática al enviar)"));
    pills.push("Cerebro: " + provNom);
    if (e.mcps?.length) pills.push("MCPs: " + e.mcps.join(", "));
    if (e.memoria_ok) pills.push("Memoria MEMORY.md");
    if (e.skills_count) pills.push(e.skills_count + " habilidades");
    metaBar.replaceChildren(...pills.map(t => {
      const s = document.createElement("span"); s.className = "hm-pill"; s.textContent = t; return s;
    }));
  }
  if (!mensajes.length && !ocupado) pintar();
}

async function refrescar() {
  if (!vista) return;
  try {
    pintarEstado(await api("/v1/hermes"));
  } catch (err) {
    if (chip && !ultimoEstado) {
      chip.dataset.estado = "apagado";
      chip.textContent = "Conecta Matick";
    }
  }
}

async function enviarMensaje() {
  if (ocupado) return;
  const texto = String(caja?.value || "").trim();
  if (!texto && !pendientes.length) return;
  const lote = pendientes.splice(0, pendientes.length);
  pintarPendientes();
  if (caja) caja.value = "";
  const msjUser = { role: "user", content: texto, minis: lote.map(x => x.mini) };
  mensajes.push(msjUser);
  guardar();
  ocupado = true;
  const pasosEnVivo = [];
  let textoEnVivo = "";
  pintar(pasosEnVivo, "");
  pintarEstado(ultimoEstado);
  try {
    const tkn = await obtenerToken();
    const resp = await fetch("/v1/hermes/chat", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + tkn,
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        prompt: texto,
        conversacion_id: convId,
        imagenes: lote.map(x => x.grande),
        stream: true,
      }),
    });
    if (!resp.ok) {
      const errJ = await resp.json().catch(() => ({}));
      throw new Error(errJ.error || "Error HTTP " + resp.status);
    }
    const reader = resp.body.getReader();
    const dec = new TextDecoder("utf-8");
    let buf = "";
    let finalRes = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const trozos = buf.split("\n\n");
      buf = trozos.pop() || "";
      for (const trozo of trozos) {
        for (const linea of trozo.split("\n")) {
          if (!linea.startsWith("data:")) continue;
          let ev = null;
          try { ev = JSON.parse(linea.slice(5).trim()); } catch { continue; }
          if (ev.tipo === "tool_use" || ev.tipo === "tool_result") {
            pasosEnVivo.push(ev);
            pintar(pasosEnVivo, textoEnVivo);
          } else if (ev.tipo === "text") {
            textoEnVivo += String(ev.text || "");
            pintar(pasosEnVivo, textoEnVivo);
          } else if (ev.tipo === "error") {
            throw new Error(ev.error || "Hermes devolvió un error");
          } else if (ev.tipo === "done") {
            finalRes = ev.response || {};
          }
        }
      }
    }
    const textoFinal = String(finalRes?.content || textoEnVivo || "Listo.").trim();
    mensajes.push({
      role: "assistant",
      content: textoFinal,
      pasos: Array.isArray(finalRes?.pasos) && finalRes.pasos.length ? finalRes.pasos : pasosEnVivo,
    });
    guardar();
  } catch (err) {
    mensajes.push({ role: "assistant", content: "No pude completar la petición en Hermes: " + err.message, pasos: pasosEnVivo });
    guardar();
  } finally {
    ocupado = false;
    pintar();
    refrescar();
  }
}

form?.addEventListener("submit", e => { e.preventDefault(); enviarMensaje(); });
caja?.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    enviarMensaje();
  }
});
btnAdjuntar?.addEventListener("click", () => archivo?.click());
archivo?.addEventListener("change", () => { agregarImagenes(archivo.files || []); archivo.value = ""; });
caja?.addEventListener("paste", e => {
  const fs = [...(e.clipboardData?.files || [])];
  if (fs.some(f => f.type.startsWith("image/"))) {
    e.preventDefault();
    agregarImagenes(fs);
  }
});

selProv?.addEventListener("change", async () => {
  try {
    const est = await api("/v1/hermes/config", { proveedor: selProv.value, sincronizar: selProv.value === "matick" });
    pintarEstado(est);
    window.matickApp?.showMessage?.(selProv.value === "matick" ? "Hermes usará el modelo local de Matick." : "Hermes usará su config.yaml propio.");
  } catch (err) {
    window.matickApp?.showMessage?.(err.message);
  }
});

selRaz?.addEventListener("change", async () => {
  try {
    const est = await api("/v1/hermes/config", { razonamiento: selRaz.value });
    pintarEstado(est);
  } catch (err) {
    window.matickApp?.showMessage?.(err.message);
  }
});

btnSync?.addEventListener("click", async () => {
  btnSync.disabled = true;
  try {
    const r = await api("/v1/hermes/sincronizar", {});
    if (r?.estado) pintarEstado(r.estado);
    window.matickApp?.showMessage?.("Hermes sincronizado con Matick (" + (r.base_url || "127.0.0.1:8787/v1") + ").");
  } catch (err) {
    window.matickApp?.showMessage?.("No se sincronizó: " + err.message);
  } finally {
    btnSync.disabled = false;
  }
});

btnTrabajo?.addEventListener("click", async () => {
  if (!window.matickAgentes?.elegir) return;
  const act = window.matickAgentes?.catalogo?.()?.seleccion === "hermes";
  await window.matickAgentes.elegir(act ? "enrutador" : "hermes");
  pintarEstado(ultimoEstado);
  window.matickApp?.showMessage?.(act ? "Trabajo volvió al Enrutador." : "Hermes activado en Trabajo.");
});

btnNueva?.addEventListener("click", () => {
  mensajes = [];
  convId = "hermes-" + Date.now().toString(36);
  try { localStorage.setItem(CLAVE_CONV, convId); } catch {}
  guardar();
  pintar();
});

btnConsola?.addEventListener("click", async () => {
  try {
    const r = await api("/v1/hermes/abrir", {});
    window.matickApp?.showMessage?.(r.aviso || "Hermes abierto en consola.");
  } catch (err) {
    window.matickApp?.showMessage?.("No se pudo abrir consola: " + err.message);
  }
});

window.addEventListener("matick:agente-cambiado", () => { if (ultimoEstado) pintarEstado(ultimoEstado); else refrescar(); });
window.matickHermes = { actualizar: refrescar };
pintar();
setTimeout(refrescar, 1200);
setInterval(() => { if (vista && !vista.classList.contains("hidden")) refrescar(); }, 8000);
