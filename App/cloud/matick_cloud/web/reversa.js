// Vista «Reversa Studio»: analiza repos GitHub/GitReverse, web, carpetas y paquetes/binarios para generar su Prompt Maestro y reconstruirlos en Matick.
import { markdownAHtml } from "./markdown.mjs?v=20261109-excel";

const vista = document.getElementById("view-reversa");
const form = document.getElementById("rv-form");
const inpOrigen = document.getElementById("rv-origen");
const inpArchivo = document.getElementById("rv-archivo");
const btnSubir = document.getElementById("rv-subir-btn");
const btnCarpeta = document.getElementById("rv-carpeta-btn");
const tagArchivo = document.getElementById("rv-archivo-tag");
const tagNombre = document.getElementById("rv-archivo-nombre");
const tagQuitar = document.getElementById("rv-archivo-quitar");
const selStack = document.getElementById("rv-stack");
const chkIa = document.getElementById("rv-ia");
const btnAnalizar = document.getElementById("rv-analizar");
const chipEstado = document.getElementById("rv-estado");
const promptBox = document.getElementById("rv-prompt-box");
const arqGrid = document.getElementById("rv-arq-grid");
const histLista = document.getElementById("rv-hist-lista");
const metaActual = document.getElementById("rv-meta-actual");
const btnCopiar = document.getElementById("rv-copiar");
const btnPreparar = document.getElementById("rv-preparar");
const btnReconstruir = document.getElementById("rv-reconstruir");
const tabs = [...document.querySelectorAll("#view-reversa .rv-tab")];
const panels = [...document.querySelectorAll("#view-reversa .rv-panel")];

const MAX_SUBIDA_BYTES = 512 * 1024 * 1024;
let token = "";
let actual = null;
let adjunto = null;
let ocupado = false;

async function obtenerToken() {
  if (token) return token;
  token = (await (await fetch("/app/session.json", { cache: "no-store" })).json()).token || "";
  return token;
}

async function api(ruta, cuerpo) {
  const opts = { headers: { Authorization: "Bearer " + await obtenerToken(), Accept: "application/json" }, cache: "no-store" };
  if (cuerpo !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(cuerpo);
  }
  const r = await fetch(ruta, opts);
  if (r.status === 401) token = "";
  let j = {};
  try { j = await r.json(); } catch { /* vacío */ }
  if (!r.ok) throw new Error(j.error || "Error " + r.status);
  return j;
}

function estado(texto, modo = "normal") {
  if (chipEstado) {
    chipEstado.textContent = texto;
    chipEstado.dataset.estado = modo;
  }
}

function avisoCaja(texto) {
  if (!promptBox || actual?.prompt_maestro) return;
  const p = document.createElement("p");
  p.className = "rv-vacio";
  p.textContent = texto;
  promptBox.replaceChildren(p);
}

function activarTab(idTab) {
  tabs.forEach(t => {
    const activo = t.id === idTab;
    t.setAttribute("aria-selected", String(activo));
  });
  panels.forEach(p => {
    p.hidden = p.dataset.rvPanel !== idTab;
  });
}

tabs.forEach(t => t.addEventListener("click", () => activarTab(t.id)));

function formatoMb(bytes) {
  const mb = Number(bytes || 0) / (1024 * 1024);
  return mb >= 1 ? mb.toFixed(1) + " MB" : Math.max(1, Math.round(Number(bytes || 0) / 1024)) + " KB";
}

function pintarAdjunto() {
  if (!tagArchivo || !tagNombre) return;
  if (!adjunto) {
    tagArchivo.hidden = true;
    tagNombre.textContent = "";
    return;
  }
  tagArchivo.hidden = false;
  tagNombre.textContent = `📦 ${adjunto.nombre} (${formatoMb(adjunto.tamano)})`;
}

tagQuitar?.addEventListener("click", () => { adjunto = null; pintarAdjunto(); });
inpOrigen?.addEventListener("input", () => { if (adjunto && inpOrigen.value.trim()) { adjunto = null; pintarAdjunto(); } });
btnSubir?.addEventListener("click", () => inpArchivo?.click());

btnCarpeta?.addEventListener("click", async () => {
  if (ocupado) return;
  btnCarpeta.disabled = true;
  estado("Abriendo selector de carpeta…", "cargando");
  try {
    const res = await api("/v1/reversa/elegir", { tipo: "carpeta" });
    if (!res.cancelado && res.ruta) {
      adjunto = null;
      pintarAdjunto();
      inpOrigen.value = res.ruta;
      estado("Carpeta seleccionada. Analizando…", "cargando");
      await ejecutarAnalisis();
    } else {
      estado("Listo para analizar", "normal");
    }
  } catch (err) {
    estado("No se pudo abrir selector: " + err.message, "normal");
    avisoCaja("No pude abrir el selector de carpeta: " + err.message);
  } finally {
    btnCarpeta.disabled = false;
  }
});

inpArchivo?.addEventListener("change", async () => {
  const file = inpArchivo.files?.[0];
  inpArchivo.value = "";
  if (!file) return;
  if (file.size > MAX_SUBIDA_BYTES) {
    const msg = `${file.name} pesa ${formatoMb(file.size)} y supera el límite web de 512 MB. Pega su ruta local (ej. C:\\ruta\\${file.name}) en el cuadro de arriba.`;
    estado("Archivo > 512 MB: usa su ruta local", "normal");
    avisoCaja(msg);
    return;
  }
  const msgCarga = `Subiendo ${file.name} (${formatoMb(file.size)})…`;
  estado(msgCarga, "cargando");
  avisoCaja(msgCarga);
  try {
    const tk = await obtenerToken();
    const r = await fetch("/v1/reversa/subir", {
      method: "POST",
      headers: { Authorization: "Bearer " + tk, "Content-Type": "application/octet-stream", "X-Nombre": encodeURIComponent(file.name) },
      body: file,
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || "Error " + r.status);
    adjunto = j;
    inpOrigen.value = "";
    pintarAdjunto();
    estado(`Subido: ${file.name}. Analizando…`, "cargando");
    await ejecutarAnalisis();
  } catch (err) {
    estado("Error al subir: " + err.message, "normal");
    avisoCaja("No se pudo cargar " + file.name + ": " + err.message);
  }
});

function crearBloqueLista(titulo, items) {
  const box = document.createElement("div");
  box.className = "rv-bloque";
  const h = document.createElement("h3");
  h.textContent = titulo;
  box.append(h);
  if (!items || !items.length) {
    const p = document.createElement("small");
    p.textContent = "Sin elementos detectados.";
    box.append(p);
    return box;
  }
  const ul = document.createElement("ul");
  for (const it of items.slice(0, 30)) {
    const li = document.createElement("li");
    li.textContent = typeof it === "string" ? it : JSON.stringify(it);
    ul.append(li);
  }
  box.append(ul);
  return box;
}

function pintarAnalisis(res) {
  actual = res;
  const a = res?.analisis || {};
  const tiene = Boolean(res?.prompt_maestro);
  btnCopiar.disabled = !tiene;
  btnPreparar.disabled = !tiene;
  btnReconstruir.disabled = !tiene;
  if (!tiene) return;

  metaActual.textContent = `${a.nombre || res.id} · ${a.tipo_app || ""} · Stack: ${(a.stacks || []).join(", ")}`;
  promptBox.innerHTML = markdownAHtml(res.prompt_maestro);

  arqGrid.replaceChildren();
  arqGrid.append(
    crearBloqueLista("Stack y Puntos de Entrada", [...(a.stacks || []), ...(a.puntos_entrada || []).map(e => "Entrada: " + e)]),
    crearBloqueLista("Dependencias y Permisos", a.dependencias || []),
    crearBloqueLista("Módulos / Clases Clave", (a.modulos || []).map(m => m.archivo || m.clase || JSON.stringify(m))),
    crearBloqueLista("Rutas / API / Pantallas", [...(a.rutas_api || []), ...(a.componentes_ui || [])]),
  );
  if (Array.isArray(a.arbol) && a.arbol.length) {
    const boxArbol = document.createElement("div");
    boxArbol.className = "rv-bloque";
    const h = document.createElement("h3");
    h.textContent = `Árbol de Archivos (${a.total_archivos || a.arbol.length})`;
    const pre = document.createElement("pre");
    pre.textContent = a.arbol.slice(0, 120).join("\n");
    boxArbol.append(h, pre);
    arqGrid.append(boxArbol);
  }
}

function pintarHistorial(lista) {
  histLista.replaceChildren();
  if (!Array.isArray(lista) || !lista.length) {
    const p = document.createElement("div");
    p.className = "rv-vacio";
    p.textContent = "Aún no has analizado apps aquí. Pega un enlace de GitHub/GitReverse o ruta arriba.";
    histLista.append(p);
    return;
  }
  for (const item of lista) {
    const row = document.createElement("div");
    row.className = "rv-hist-item";
    const meta = document.createElement("div");
    meta.className = "rv-hist-meta";
    const st = document.createElement("strong");
    st.textContent = `${item.nombre} (${item.tipo_app || "App"})`;
    const sm = document.createElement("small");
    sm.textContent = `${(item.stacks || []).join(", ")} · ${item.creado_en || ""}`;
    meta.append(st, sm);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ghost";
    btn.textContent = "Abrir";
    btn.addEventListener("click", async () => {
      try {
        estado("Cargando análisis…", "cargando");
        const det = await api("/v1/reversa?id=" + encodeURIComponent(item.id));
        pintarAnalisis(det);
        activarTab("rv-tab-prompt");
        estado("Análisis cargado: " + item.nombre, "listo");
      } catch (err) {
        estado("No se pudo abrir: " + err.message, "normal");
      }
    });
    row.append(meta, btn);
    histLista.append(row);
  }
}

async function refrescar() {
  if (!vista || vista.classList.contains("hidden")) return;
  try {
    const d = await api("/v1/reversa");
    pintarHistorial(d.analisis || []);
  } catch { /* sin sesión o reiniciando */ }
}

async function ejecutarAnalisis() {
  if (ocupado) return;
  const origen = inpOrigen.value.trim();
  if (!origen && !adjunto) {
    estado("Escribe una URL de GitHub/GitReverse/web o ruta local, o elige un archivo.", "normal");
    avisoCaja("Escribe arriba una URL (github.com / gitreverse.com), ruta local o elige un archivo/carpeta.");
    return;
  }
  ocupado = true;
  btnAnalizar.disabled = true;
  estado("Analizando arquitectura estilo GitReverse…", "cargando");
  avisoCaja("Descompilando estructura y generando Prompt Maestro…");
  try {
    const body = {
      origen,
      upload_id: adjunto?.id || "",
      stack_destino: selStack.value || "original",
      profundidad: "completo",
      sintetizar_ia: Boolean(chkIa?.checked),
    };
    const res = await api("/v1/reversa/analizar", body);
    pintarAnalisis(res);
    activarTab("rv-tab-prompt");
    estado("Listo: " + (res.analisis?.nombre || res.id), "listo");
    refrescar();
  } catch (err) {
    estado("Error: " + err.message, "normal");
    avisoCaja("No pude analizar esa app: " + err.message);
  } finally {
    ocupado = false;
    btnAnalizar.disabled = false;
  }
}

form?.addEventListener("submit", async e => {
  e.preventDefault();
  await ejecutarAnalisis();
});

btnCopiar?.addEventListener("click", async () => {
  if (!actual?.prompt_maestro) return;
  try {
    await navigator.clipboard.writeText(actual.prompt_maestro);
    estado("Prompt Maestro copiado al portapapeles.", "listo");
  } catch {
    estado("No se pudo copiar automáticamente; selecciona el texto del cuadro.", "normal");
  }
});

async function ejecutarReconstruccion(lanzarEnTrabajo) {
  if (!actual?.id) return;
  btnReconstruir.disabled = true;
  btnPreparar.disabled = true;
  estado("Preparando carpeta limpia de reconstrucción…", "cargando");
  try {
    const res = await api("/v1/reversa/reconstruir", {
      analisis_id: actual.id,
      stack_destino: selStack.value || "original",
    });
    estado("Carpeta lista: " + res.carpeta_destino, "listo");
    if (lanzarEnTrabajo) {
      window.dispatchEvent(new CustomEvent("matick:reversa-lanzar", { detail: { prompt: res.orden_trabajo, carpeta: res.carpeta_destino } }));
    }
  } catch (err) {
    estado("No se pudo preparar: " + err.message, "normal");
  } finally {
    btnReconstruir.disabled = !actual?.prompt_maestro;
    btnPreparar.disabled = !actual?.prompt_maestro;
  }
}

btnPreparar?.addEventListener("click", () => ejecutarReconstruccion(false));
btnReconstruir?.addEventListener("click", () => ejecutarReconstruccion(true));

if (vista) {
  new MutationObserver(() => {
    if (!vista.classList.contains("hidden")) refrescar();
  }).observe(vista, { attributes: true, attributeFilter: ["class"] });
}
