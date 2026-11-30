/* Agentes y Sub-Agentes de Matick (Trabajo).
   - «Agente»: el predeterminado es el Enrutador, que elige agente + modelo y lo carga solo.
   - «Sub-Agentes»: los crea sobre todo la IA (función crear_subagente) y se reutilizan después. */
const A = window.matickApp;
const $ = id => document.getElementById(id);
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };

let cat = null;            // catálogo del servidor
let seleccion = "enrutador";
let ultimaRuta = null;
let adaptable = true;
try { adaptable = localStorage.getItem("matick-ag-adaptable") !== "0"; } catch {}



/* ---------- barra en el compositor (zona izquierda de la fila inferior) ---------- */
const fila = document.querySelector("#home-form .compose-send");
const bar = el("div", "agent-bar");
const btnAg = el("button", "agent-btn"); btnAg.type = "button"; btnAg.id = "agent-btn";
btnAg.setAttribute("aria-haspopup", "true"); btnAg.setAttribute("aria-expanded", "false");
const btnHermes = el("button", "agent-btn"); btnHermes.type = "button"; btnHermes.id = "hermes-agent-btn";
btnHermes.setAttribute("aria-pressed", "false");
btnHermes.append(el("span", "ag-i", "☤"), el("span", "ag-nom", "Hermes"));
btnHermes.title = "Hermes: activa Hermes Agent en Trabajo (clic secundario para opciones)";
const btnSub = el("button", "agent-btn"); btnSub.type = "button"; btnSub.id = "subagent-btn";
btnSub.setAttribute("aria-haspopup", "true"); btnSub.setAttribute("aria-expanded", "false");
const ruta = el("span", "agent-ruta"); ruta.setAttribute("aria-live", "polite");
bar.append(btnAg, btnHermes, btnSub, ruta);
fila?.prepend(bar);

const menuAg = el("div", "home-tools-menu ag-menu"); menuAg.hidden = true; menuAg.setAttribute("role", "menu");
const menuSub = el("div", "home-tools-menu ag-menu"); menuSub.hidden = true; menuSub.setAttribute("role", "menu");
document.body.append(menuAg, menuSub);

/* Resumen de la petición local sobre el feed, fuera de su zona desplazable. */
const panel = el("details", "ag-panel");
panel.dataset.tab = "vivo";
const botonPanel = el("summary", "", "Agentes en reposo");
const identidad = el("strong");
const accionPanel = el("p");
const catalogoPanel = el("div", "ag-catalogo");
// Quién está trabajando en esta petición: el agente principal y cada especialista al que le delegó.
const equipoPanel = el("div", "ag-equipo");
equipoPanel.setAttribute("aria-live", "polite");
const filasEquipo = new Map();
const textosEstado = { trabajando: "Trabajando…", listo: "Listo ✓", error: "No terminó" };
function filaEquipo(id, titulo, estado, detalle) {
  let f = filasEquipo.get(id);
  if (!f) {
    f = el("div", "ag-fila");
    f.append(el("span", "ag-fila-nombre"), el("span", "ag-fila-estado"), el("small", "ag-fila-detalle"));
    filasEquipo.set(id, f); equipoPanel.append(f);
  }
  f.dataset.estado = estado;
  if (titulo) f.children[0].textContent = titulo;
  f.children[1].textContent = textosEstado[estado] || estado;
  if (detalle != null) f.children[2].textContent = detalle;
  const activos = [...filasEquipo.values()].filter(x => x.dataset.estado === "trabajando").length;
  if (inicioPanel) botonPanel.textContent = "Trabajando…" + (activos > 1 ? " · " + activos + " agentes" : "");
}
function vaciarEquipo() { filasEquipo.clear(); equipoPanel.replaceChildren(); }
panel.append(botonPanel, identidad, accionPanel, equipoPanel, catalogoPanel);
document.querySelector(".live-feed-wrap")?.before(panel);
const apodos = { enrutador: "Brújula", conversacion: "Colibrí", razonamiento: "Esfinge",
  trabajo: "Mapache", codigo: "Ajolote", multimedia: "Caleidoscopio", web: "Luciérnaga" };
// Los agentes y subagentes creados reciben un apodo e icono fijos según su ID (siempre el mismo para cada uno).
const apodosCreados = ["Picachito", "Bomllosito", "Marpiyito", "Chispita", "Nubecito", "Pelusín", "Tamalito", "Frijolito",
  "Churrito", "Pulpito", "Motita", "Cacahuatito", "Burbujín", "Galletín", "Coquito", "Lunita"];
const iconosCreados = ["🐣", "🦊", "🐙", "🦉", "🐝", "🦎", "🐳", "🦔", "🐧", "🦋", "🐢", "🦜", "🐿️", "🦦", "🐞", "🦕"];
function numeroDe(id) { let n = 0; for (const c of String(id || "")) n = (n * 31 + c.codePointAt(0)) >>> 0; return n; }
function etiqueta(a) {
  const n = numeroDe(a.id);
  const alias = a.fabrica ? apodos[a.id] : apodosCreados[n % apodosCreados.length];
  const icono = a.icono && a.icono !== "🤖" ? a.icono : (a.fabrica ? "🤖" : iconosCreados[(n >>> 4) % iconosCreados.length]);
  return [icono, alias, a.nombre].filter(Boolean).join(" · ");
}
const avisoChat = el("div", "ag-aviso-chat");
avisoChat.setAttribute("role", "status");
avisoChat.setAttribute("aria-atomic", "true");
$("chat-form")?.prepend(avisoChat);
let agentePreparado = null;
let inicioPanel = 0;
let catalogoFallido = false;
function pintarCatalogoPanel() {
  catalogoPanel.replaceChildren();
  if (!cat || catalogoFallido || !A?.state?.token) {
    catalogoPanel.textContent = A?.state?.token ? "Catálogo pendiente de consulta." : "Conecta Matick para ver el catálogo.";
    return;
  }
  for (const [titulo, lista] of [["Agentes", cat.agentes], ["Subagentes", cat.subagentes]]) {
    catalogoPanel.append(el("strong", "", titulo));
    for (const a of lista) catalogoPanel.append(el("div", "", etiqueta(a) + (a.id === cat.seleccion ? " · Seleccionado" : "")));
    if (!lista.length) catalogoPanel.append(el("div", "", "Ninguno guardado"));
  }
}
panel.addEventListener("toggle", () => { if (panel.open) { pintarCatalogoPanel(); cargar(); } });
window.addEventListener("matick:work-start", ev => {
  inicioPanel = Date.now();
  botonPanel.textContent = "Trabajando…";
  const a = ev.detail?.work && seleccion !== "ninguno" && agentePreparado;
  agentePreparado = null;
  avisoChat.textContent = a ? (a.sub ? "Subagente" : "Agente") + " en curso · " + etiqueta(a) : "";
  identidad.textContent = a ? etiqueta(a) : "Matick";
  accionPanel.textContent = "Procesando la petición";
  vaciarEquipo();
  filaEquipo("principal", a ? etiqueta(a) : "⚡ Matick", "trabajando", "Atiende tu petición");
});
window.addEventListener("matick:live-events", ev => {
  if (!inicioPanel) return;
  for (const e of ev.detail || []) {
    if (!(e.t * 1000 >= inicioPanel - 1500)) continue;
    const m = e.meta || {};
    if (m.agente && m.estado) {
      const conocido = todos().find(x => x.id === m.agente) || { id: m.agente, nombre: m.agente_nombre || m.agente, icono: m.agente_icono, sub: true };
      filaEquipo("sub:" + m.agente, etiqueta(conocido), m.estado, String(e.texto || "").replace(/^[^:]*:\s*/, "").slice(0, 220));
    }
    if (["herramienta", "terminal", "resultado", "error", "aviso"].includes(e.tipo)) {
      accionPanel.textContent = e.tipo + " · " + String(e.texto || "").split(/\r?\n/)[0].slice(0, 180);
    } else if (e.tipo === "razonamiento" || e.tipo === "respuesta") {
      accionPanel.textContent = e.tipo === "razonamiento" ? "Razonando" : "Generando respuesta";
    }
  }
});
window.addEventListener("matick:work-end", ev => {
  avisoChat.textContent = "";
  inicioPanel = 0;
  for (const [id, f] of filasEquipo) if (f.dataset.estado === "trabajando") filaEquipo(id, null, ev.detail?.ok ? "listo" : "error");
  botonPanel.textContent = "Agentes en reposo";
  accionPanel.textContent = ev.detail?.ok ? "Petición finalizada" : "Petición detenida";
});
accionPanel.textContent = "Sin petición en curso";
function todos() { return cat ? [...cat.agentes, ...cat.subagentes] : []; }
function actual() { return todos().find(a => a.id === seleccion) || null; }

const corto = n => String(n || "").replace(/^agente\s+/i, "").replace(/^./, c => c.toUpperCase());
function pintarBotones() {
  if (panel.open) pintarCatalogoPanel();
  const a = actual();
  btnAg.replaceChildren();
  if (seleccion === "ninguno") btnAg.append(el("span", "ag-i", "◇"), el("span", "ag-nom", "Sin agente"));
  else if (a && !a.sub) btnAg.append(el("span", "ag-i", a.icono || "🧭"), el("span", "ag-nom", corto(a.nombre)));
  else btnAg.append(el("span", "ag-i", "🧭"), el("span", "ag-nom", "Agente"));
  btnAg.append(el("span", "htm-caret", "▾"));
  btnAg.title = "Agente: " + (a && !a.sub ? a.nombre : seleccion === "ninguno" ? "ninguno (usa el modelo que cargaste)" : "elige uno") +
    " · elige quién atiende tus peticiones en Trabajo";
  const esHermes = seleccion === "hermes";
  btnHermes.classList.toggle("activo", esHermes);
  btnHermes.setAttribute("aria-pressed", String(esHermes));
  btnSub.replaceChildren();
  const subSel = a && a.sub;
  btnSub.append(el("span", "ag-i", subSel ? (a.icono || "🤖") : "🤖"), el("span", "ag-nom", subSel ? corto(a.nombre) : "Sub-Agentes"));
  const n = cat?.subagentes?.length || 0;
  if (n && !subSel) btnSub.append(el("span", "ag-num", String(n)));
  btnSub.append(el("span", "htm-caret", "▾"));
  btnSub.title = subSel ? "Sub-Agente activo: " + a.nombre : "Especialistas guardados (la IA los crea mientras trabaja)";
}

async function cargar() {
  if (!A?.state?.token) return;
  try {
    cat = await A.api("/v1/agentes"); catalogoFallido = false;
    seleccion = cat.seleccion || "enrutador";
    if (seleccion !== "ninguno" && !todos().some(a => a.id === seleccion)) seleccion = "enrutador";
  } catch { catalogoFallido = true; /* sin conexión: el enrutador sigue siendo el predeterminado */ }
  pintarBotones();
}

async function elegir(id) {
  seleccion = id; pintarBotones(); cerrarMenus();
  ruta.textContent = id === "ninguno" ? "Se usará el modelo que tengas cargado." : id === "hermes" ? "☤ Hermes atenderá tus peticiones en Trabajo." : "";
  try { cat = await A.api("/v1/agentes", { accion: "seleccionar", id }); pintarBotones(); } catch (err) { A.showMessage("No se guardó la selección: " + err.message); }
  window.dispatchEvent(new CustomEvent("matick:agente-cambiado", { detail: { id: seleccion } }));
}

function colocar(btn, menu) {
  const r = btn.getBoundingClientRect();
  menu.style.left = Math.max(8, Math.min(r.left, innerWidth - menu.offsetWidth - 8)) + "px";
  const abajo = innerHeight - r.bottom - 12;
  if (abajo >= 300 || abajo >= r.top) { menu.style.top = (r.bottom + 6) + "px"; menu.style.bottom = ""; menu.style.maxHeight = Math.max(200, abajo) + "px"; }
  else { menu.style.top = ""; menu.style.bottom = (innerHeight - r.top + 6) + "px"; menu.style.maxHeight = Math.max(200, r.top - 12) + "px"; }
}

function fila_(a, { editable = true, borrable = false } = {}) {
  const row = el("div", "ag-row" + (a.id === seleccion ? " sel" : "")); row.tabIndex = 0; row.setAttribute("role", "menuitemradio");
  row.setAttribute("aria-checked", String(a.id === seleccion));
  const txt = el("div", "ag-txt"); const t = el("strong", null, a.nombre);
  if (a.sub) t.append(el("span", "ag-badge " + (a.origen === "ia" ? "ia" : "tu"), a.origen === "ia" ? "IA" : "Tú"));
  const extra = a.sub && a.usos ? " · usado " + a.usos + (a.usos === 1 ? " vez" : " veces") : "";
  const desc = el("small", null, (a.descripcion || cat?.tipos?.[a.tipo] || "") + extra); row.title = desc.textContent;
  txt.append(t, desc);
  const acc = el("div", "ag-acc");
  if (editable) { const b = el("button", null, "✎"); b.type = "button"; b.title = "Configurar"; b.addEventListener("click", e => { e.stopPropagation(); cerrarMenus(); editor(a); }); acc.append(b); }
  if (borrable) { const b = el("button", null, "🗑"); b.type = "button"; b.title = "Eliminar"; b.addEventListener("click", async e => { e.stopPropagation(); if (!confirm("¿Eliminar «" + a.nombre + "»?")) return; try { cat = await A.api("/v1/agentes", { accion: "borrar", id: a.id }); if (seleccion === a.id) seleccion = "enrutador"; pintarBotones(); abrirSub(); } catch (err) { A.showMessage(err.message); } }); acc.append(b); }
  row.append(el("span", "ag-ico", a.icono || "✨"), txt, acc);
  const usar = () => elegir(a.id);
  row.addEventListener("click", usar);
  row.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); usar(); } });
  return row;
}

function filaAdaptable_() {
  const lbl = el("label", "ag-sep");
  lbl.style.display = "flex"; lbl.style.alignItems = "center"; lbl.style.gap = "8px";
  lbl.style.padding = "8px 12px"; lbl.style.fontSize = "12px"; lbl.style.cursor = "pointer";
  const chk = el("input"); chk.type = "checkbox"; chk.checked = adaptable;
  chk.addEventListener("change", () => {
    adaptable = chk.checked;
    try { localStorage.setItem("matick-ag-adaptable", adaptable ? "1" : "0"); } catch {}
    A.showMessage(adaptable ? "🧭 Cambio contextual activo: cambia de agente/subagente según la petición actual." : "📌 Especialista fijado sin cambio automático.");
  });
  lbl.append(chk, document.createTextNode("Cambiar de agente/subagente según contexto actual"));
  return lbl;
}

async function abrirAg() {
  cerrarMenus(); await cargar();
  menuAg.replaceChildren();
  const head = el("div", "htm-head"); head.append(el("strong", null, "Agentes"), el("span", "htm-count", cat ? "eligen modelo y herramientas" : "conecta Matick"));
  const cuerpo = el("div", "htm-body");
  if (!cat) cuerpo.append(el("div", "ag-vacio", "Conecta Matick para ver y crear agentes."));
  else {
    for (const a of cat.agentes) cuerpo.append(fila_(a, { borrable: !a.fabrica }));
    const ninguno = { id: "ninguno", nombre: "Sin agente", icono: "◇", descripcion: "Usa el modelo que cargaste tú" };
    cuerpo.append(el("div", "ag-sep"), fila_(ninguno, { editable: false }), filaAdaptable_());
  }
  const pie = el("div", "ag-pie"); const nuevo = el("button", "ghost", "＋ Crear agente"); nuevo.type = "button";
  nuevo.addEventListener("click", () => { cerrarMenus(); editor(null, false); }); pie.append(nuevo);
  menuAg.append(head, cuerpo, pie);
  menuAg.hidden = false; btnAg.setAttribute("aria-expanded", "true"); colocar(btnAg, menuAg);
}
async function abrirSub() {
  cerrarMenus(); await cargar();
  menuSub.replaceChildren();
  const head = el("div", "htm-head"); head.append(el("strong", null, "Sub-Agentes"), el("span", "htm-count", (cat?.subagentes?.length || 0) + " guardados"));
  const cuerpo = el("div", "htm-body");
  if (!cat?.subagentes?.length) cuerpo.append(el("div", "ag-vacio", "Aún no hay. La IA los crea cuando una tarea vale la pena repetirla, o pídeselo: «crea un sub-agente que…»."));
  else {
    for (const a of cat.subagentes) cuerpo.append(fila_(a, { borrable: true }));
    cuerpo.append(filaAdaptable_());
  }
  const pie = el("div", "ag-pie");
  const nuevo = el("button", "ghost", "＋ Crear sub-agente"); nuevo.type = "button";
  nuevo.addEventListener("click", () => { cerrarMenus(); editor(null, true); });
  pie.append(nuevo);
  if (actual()?.sub) { const volver = el("button", "ghost", "🧭 Volver al Enrutador"); volver.type = "button"; volver.addEventListener("click", () => elegir("enrutador")); pie.append(volver); }
  menuSub.append(head, cuerpo, pie);
  menuSub.hidden = false; btnSub.setAttribute("aria-expanded", "true"); colocar(btnSub, menuSub);
}
function cerrarMenus() {
  menuAg.hidden = true; menuSub.hidden = true;
  btnAg.setAttribute("aria-expanded", "false"); btnSub.setAttribute("aria-expanded", "false");
}
btnAg.addEventListener("click", e => { e.stopPropagation(); menuAg.hidden ? abrirAg() : cerrarMenus(); });
btnHermes.addEventListener("click", e => {
  e.stopPropagation();
  cerrarMenus();
  elegir(seleccion === "hermes" ? "enrutador" : "hermes");
});
btnSub.addEventListener("click", e => { e.stopPropagation(); menuSub.hidden ? abrirSub() : cerrarMenus(); });
for (const m of [menuAg, menuSub]) m.addEventListener("click", e => e.stopPropagation());
document.addEventListener("click", cerrarMenus);
document.addEventListener("keydown", e => { if (e.key === "Escape") cerrarMenus(); });
addEventListener("resize", () => { if (!menuAg.hidden) colocar(btnAg, menuAg); if (!menuSub.hidden) colocar(btnSub, menuSub); });

/* ---------- editor con todas las opciones ---------- */
const dlg = el("dialog", "ag-dlg"); document.body.append(dlg);

function opciones(select, pares, valor) {
  select.replaceChildren();
  for (const [v, t] of pares) { const o = el("option", null, t); o.value = v; if (String(v) === String(valor)) o.selected = true; select.append(o); }
}

async function editor(agente, sub = agente?.sub ?? false) {
  if (!cat) await cargar();
  if (!cat) { A.showMessage("Conecta Matick para configurar agentes."); return; }
  const a = agente || { nombre: "", tipo: sub ? "trabajo" : "trabajo", icono: sub ? "🤖" : "✨", grupos: ["todas"], razonamiento: "medium",
    prioridad: "equilibrado", modelo: "auto", memoria: true, vision: false, tono: "amable", idioma: "español de México", palabras_clave: [] };
  const hw = cat.hardware || {};
  dlg.innerHTML = `<form method="dialog">
   <div class="ag-cab"><div><h2></h2><p></p></div><button type="button" class="sk-x" data-x aria-label="Cerrar">✕</button></div>
   <div class="ag-cuerpo">
    <label>Nombre<input type="text" name="nombre" maxlength="60" required></label>
    <label>Icono (emoji)<input type="text" name="icono" maxlength="4"></label>
    <label>Tipo de agente<select name="tipo"></select><small>Define qué modelo se elige y cómo trabaja.</small></label>
    <label>Guardar en<select name="donde"><option value="agente">Agentes</option><option value="sub">Sub-Agentes</option></select></label>
    <label class="full">Descripción<input type="text" name="descripcion" maxlength="300" placeholder="Para qué sirve, en una frase"></label>
    <label class="full">Instrucciones<textarea name="instrucciones" maxlength="6000" placeholder="Cómo debe trabajar, paso a paso. Ej.: «Siempre confirma antes de mover archivos y al final dime cuántos ordenaste»."></textarea></label>
    <label class="full">Palabras clave<input type="text" name="palabras_clave" placeholder="descargas, ordenar, limpiar"><small>Separadas por comas. El Enrutador usa este agente cuando tu petición contiene 2 o más.</small></label>
    <div class="ag-sec">Modelo y recursos · tu equipo: ${hw.vram_gb ?? "?"} GB de VRAM · ${hw.ram_gb ?? "?"} GB de RAM</div>
    <label>Modelo<select name="modelo"></select><small>«Automático» elige el que mejor quepa en tu equipo para el tipo de tarea.</small></label>
    <label>Prioridad<select name="prioridad"></select></label>
    <label>Contexto al cargar (tokens)<input type="number" name="contexto" min="0" max="131072" step="1024"><small>0 = el guardado para ese modelo. Si no cabe, Matick lo reduce solo.</small></label>
    <label>Razonamiento<select name="razonamiento"></select></label>
    <div class="ag-sec">Generación</div>
    <label>Temperatura<input type="number" name="temperatura" min="0" max="2" step="0.05" placeholder="la del modelo"><small>Baja = precisa · alta = creativa.</small></label>
    <label>Top-p<input type="number" name="top_p" min="0" max="1" step="0.05" placeholder="la del modelo"></label>
    <label>Máx. tokens de respuesta<input type="number" name="max_tokens" min="0" max="32768" step="256" placeholder="sin límite"></label>
    <label>Tono<select name="tono"></select></label>
    <label>Idioma de respuesta<input type="text" name="idioma" maxlength="40"></label>
    <div class="ag-linea"><label><input type="checkbox" name="vision"> Necesita visión (modelo con mmproj)</label><label><input type="checkbox" name="memoria"> Usar memoria personal</label></div>
    <div class="ag-sec">Herramientas que puede usar</div>
    <div class="ag-checks full" data-grupos></div>
   </div>
   <div class="ag-botones"><button type="button" class="ghost izq" data-borrar></button><button type="button" class="ghost" data-x>Cancelar</button>
    <button type="button" class="ghost" data-guardar>Guardar</button><button type="button" class="primary" data-usar>Guardar y usar</button></div></form>`;
  const f = dlg.querySelector("form"), q = n => f.elements[n];
  dlg.querySelector("h2").textContent = agente ? (agente.icono || "✨") + " Configurar «" + agente.nombre + "»" : (sub ? "🤖 Nuevo sub-agente" : "✨ Nuevo agente");
  dlg.querySelector(".ag-cab p").textContent = "Todo se guarda en la carpeta de Matick y funciona en español en tu computadora.";
  q("nombre").value = a.nombre || ""; q("icono").value = a.icono || "";
  opciones(q("tipo"), Object.entries(cat.tipos).filter(([k]) => k !== "enrutador" || a.tipo === "enrutador"), a.tipo);
  q("tipo").disabled = a.id === "enrutador";
  q("donde").value = sub ? "sub" : "agente"; q("donde").disabled = Boolean(a.fabrica);
  q("descripcion").value = a.descripcion || ""; q("instrucciones").value = a.instrucciones || "";
  q("palabras_clave").value = (a.palabras_clave || []).join(", ");
  const modelos = (A.state.models || []).filter(m => m.chat_supported !== false && m.type !== "embedding");
  opciones(q("modelo"), [["auto", "Automático (recomendado)"], ...modelos.map(m => [m.key, (m.name || m.key) + " · " + ((m.size_bytes || 0) / 1073741824).toFixed(1) + " GB" + (m.vision ? " · visión" : "")])], a.modelo || "auto");
  opciones(q("prioridad"), [["rapido", "Rápido (modelo ligero)"], ["equilibrado", "Equilibrado"], ["calidad", "Calidad (modelo más capaz)"]], a.prioridad);
  opciones(q("razonamiento"), [["off", "Apagado"], ["low", "Bajo"], ["medium", "Medio"], ["high", "Alto"]], a.razonamiento);
  opciones(q("tono"), [["amable", "Amable"], ["breve", "Breve"], ["formal", "Formal"], ["detallado", "Detallado"], ["divertido", "Divertido"]], a.tono);
  q("contexto").value = a.contexto ?? 0; q("temperatura").value = a.temperatura ?? ""; q("top_p").value = a.top_p ?? "";
  q("max_tokens").value = a.max_tokens ?? ""; q("idioma").value = a.idioma || "español de México";
  q("vision").checked = Boolean(a.vision); q("memoria").checked = a.memoria !== false;
  const caja = dlg.querySelector("[data-grupos]");
  for (const [k, t] of [["todas", "Todas"], ...Object.entries(cat.grupos), ["ninguna", "Ninguna (solo pensar)"]]) {
    const l = el("label"); const c = el("input"); c.type = "checkbox"; c.value = k; c.checked = (a.grupos || ["todas"]).includes(k);
    c.addEventListener("change", () => {
      if (c.checked && (k === "todas" || k === "ninguna")) caja.querySelectorAll("input").forEach(o => { if (o !== c) o.checked = false; });
      else if (c.checked) caja.querySelectorAll('input[value="todas"],input[value="ninguna"]').forEach(o => o.checked = false);
    });
    l.append(c, document.createTextNode(t)); caja.append(l);
  }
  const borrar = dlg.querySelector("[data-borrar]");
  if (!agente) borrar.hidden = true;
  else if (agente.fabrica) borrar.textContent = "↺ Restablecer";
  else borrar.textContent = "🗑 Eliminar";
  borrar.addEventListener("click", async () => {
    if (!confirm(agente.fabrica ? "¿Restablecer «" + agente.nombre + "» a como venía?" : "¿Eliminar «" + agente.nombre + "»?")) return;
    try { cat = await A.api("/v1/agentes", { accion: "borrar", id: agente.id }); if (!agente.fabrica && seleccion === agente.id) seleccion = "enrutador"; pintarBotones(); dlg.close(); }
    catch (err) { A.showMessage(err.message); }
  });
  const datos = () => ({
    id: agente?.id || undefined, nombre: q("nombre").value, icono: q("icono").value, tipo: agente?.id === "enrutador" ? "enrutador" : q("tipo").value,
    descripcion: q("descripcion").value, instrucciones: q("instrucciones").value, palabras_clave: q("palabras_clave").value,
    modelo: q("modelo").value, prioridad: q("prioridad").value, razonamiento: q("razonamiento").value,
    contexto: Number(q("contexto").value) || 0, temperatura: q("temperatura").value, top_p: q("top_p").value, max_tokens: q("max_tokens").value,
    tono: q("tono").value, idioma: q("idioma").value, vision: q("vision").checked, memoria: q("memoria").checked,
    grupos: [...caja.querySelectorAll("input:checked")].map(c => c.value),
  });
  const guardar = async usar => {
    if (!q("nombre").value.trim()) { q("nombre").focus(); return; }
    try {
      const r = await A.api("/v1/agentes", { accion: "guardar", sub: q("donde").value === "sub", agente: datos() });
      cat = r; dlg.close();
      if (usar) await elegir(r.agente.id); else pintarBotones();
      A.showMessage("«" + r.agente.nombre + "» guardado.");
    } catch (err) { A.showMessage("No se guardó: " + err.message); }
  };
  dlg.querySelector("[data-guardar]").addEventListener("click", () => guardar(false));
  dlg.querySelector("[data-usar]").addEventListener("click", () => guardar(true));
  dlg.querySelectorAll("[data-x]").forEach(b => b.addEventListener("click", () => dlg.close()));
  dlg.showModal();
}

/* ---------- lo que usa app.js al enviar ---------- */
window.matickAgentes = {
  activo: () => seleccion !== "ninguno",
  adaptable: () => adaptable,
  async preparar(texto, conImagenes = false, opciones = {}) {
    agentePreparado = null;
    const id = seleccion === "ninguno" ? null : seleccion;
    ruta.textContent = "🧭 Eligiendo agente y modelo…";
    const chip = $("home-model-chip"); const previo = chip?.textContent;
    let aviso = setTimeout(() => { ruta.textContent = "⏳ Cargando el modelo más apto… (la primera vez tarda un poco)"; }, 1500);
    try {
      const r = await A.api("/v1/agentes", {
        accion: "preparar",
        texto,
        agente_id: id,
        vision: conImagenes,
        contexto: opciones?.contexto || "",
        egm: opciones?.egm || null,
        adaptable,
      });
      ultimaRuta = r;
      agentePreparado = r.agente;
      const nombreModelo = (A.state.models.find(m => m.key === r.modelo)?.name) || r.modelo;
      const pref = r.cambiado ? "🔄 " : "";
      ruta.textContent = pref + (r.agente.icono || "") + " " + r.agente.nombre + " · " + nombreModelo + (r.ajustado ? " · ajustado a tu VRAM" : "");
      ruta.title = (r.razon ? "Por qué: " + r.razon + ". " : "") + "Modelo: " + r.razon_modelo;
      if (r.cargar) A.showMessage("🧭 " + r.agente.nombre + " cargó " + nombreModelo + (r.ajustado ? " (ajustado para que quepa en tu VRAM/RAM)" : "") + ".");
      return r;
    } catch (err) { ruta.textContent = ""; if (chip && previo) chip.textContent = previo; throw err; }
    finally { clearTimeout(aviso); }
  },
  ultimaRuta: () => ultimaRuta,
  recargar: cargar,
  /* Para el clic secundario de la barra (app.js): el mismo catálogo y las mismas acciones de los menús. */
  catalogo: () => cat,
  etiqueta,
  elegir,
  editar: a => editor(a),
  nuevo: sub => editor(null, Boolean(sub)),
};

/* Carga inicial y cuando la IA cree sub-agentes durante una respuesta. */
let intentos = 0;
const esperarToken = setInterval(() => { if (A?.state?.token || ++intentos > 120) { clearInterval(esperarToken); cargar(); } }, 500);
pintarBotones();
setInterval(() => { if (A?.state?.token && document.visibilityState === "visible" && menuAg.hidden && menuSub.hidden) cargar(); }, 20000);

/* ---------- 💡 Ideas: atajos a lo que Matick sabe hacer + tus sub-agentes ---------- */
const btnIdeas = el("button", "agent-btn"); btnIdeas.type = "button"; btnIdeas.id = "ideas-btn";
btnIdeas.setAttribute("aria-haspopup", "true"); btnIdeas.setAttribute("aria-expanded", "false");
btnIdeas.title = "Ideas: ejemplos listos para usar (un clic los escribe por ti)";
btnIdeas.append(el("span", "ag-i", "💡"), el("span", "ag-nom", "Ideas"), el("span", "htm-caret", "▾"));
bar.insertBefore(btnIdeas, ruta);
const menuIdeas = el("div", "home-tools-menu ag-menu ideas-menu"); menuIdeas.hidden = true; menuIdeas.setAttribute("role", "menu");
document.body.append(menuIdeas);
menuIdeas.addEventListener("click", e => e.stopPropagation());
const IDEAS = [
  ["Documentos", [
    ["📗", "Hazme un Excel de gastos mensuales con categorías, totales, porcentaje por categoría y una gráfica"],
    ["📗", "Crea una hoja de cálculo de inventario con alertas cuando el stock baje de 10"],
    ["📄", "Hazme un PDF de 3 páginas sobre la historia de los videojuegos con imágenes"],
    ["🧩", "Junta los PDFs que te adjunte en uno solo con el mismo formato"],
  ]],
  ["Tu computadora", [
    ["🖼️", "Busca fotos de mi perro en la playa"],
    ["🎵", "Pon música relajante en Spotify"],
    ["🗂️", "Organiza mi carpeta de Descargas por tipo de archivo"],
    ["📎", "Resume el archivo que te adjunto y dime los puntos importantes"],
  ]],
  ["Pensar e investigar", [
    ["🧠", "Explícame a fondo cómo funciona la memoria RAM y la VRAM en mi PC"],
    ["🌐", "Busca en internet las noticias de tecnología de hoy y resúmelas"],
    ["🤖", "Crea un sub-agente que me ayude a estudiar matemáticas paso a paso"],
  ]],
];
function usarIdea(texto) {
  const p = $("home-prompt"); if (!p) return;
  p.value = texto; p.focus(); p.setSelectionRange(texto.length, texto.length);
  p.dispatchEvent(new Event("input", { bubbles: true }));
  cerrarIdeas();
}
function abrirIdeas() {
  cerrarMenus(); menuIdeas.replaceChildren();
  const head = el("div", "htm-head"); head.append(el("strong", null, "Ideas"), el("span", "htm-count", "un clic y se escribe"));
  const cuerpo = el("div", "htm-body");
  const grupos = IDEAS.slice();
  const subs = (cat?.subagentes || []).slice(0, 5);
  if (subs.length) grupos.unshift(["Tus sub-agentes", subs.map(s => [s.icono || "🤖", (s.palabras_clave?.length ? s.palabras_clave.slice(0, 3).join(", ") + " — " : "") + s.nombre, s])]);
  for (const [titulo, lista] of grupos) {
    cuerpo.append(el("div", "ideas-grupo", titulo));
    for (const [ico, texto, sub] of lista) {
      const row = el("div", "idea-row"); row.tabIndex = 0; row.setAttribute("role", "menuitem");
      row.append(el("span", "ag-ico", ico), el("span", null, texto));
      const accion = sub ? () => { elegir(sub.id); cerrarIdeas(); $("home-prompt")?.focus(); A.showMessage("Sub-Agente «" + sub.nombre + "» listo: escribe tu petición."); } : () => usarIdea(texto);
      row.addEventListener("click", accion);
      row.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); accion(); } });
      cuerpo.append(row);
    }
  }
  menuIdeas.append(head, cuerpo);
  menuIdeas.hidden = false; btnIdeas.setAttribute("aria-expanded", "true"); colocar(btnIdeas, menuIdeas);
}
function cerrarIdeas() { menuIdeas.hidden = true; btnIdeas.setAttribute("aria-expanded", "false"); }
btnIdeas.addEventListener("click", e => { e.stopPropagation(); menuIdeas.hidden ? abrirIdeas() : cerrarIdeas(); });
btnAg.addEventListener("click", cerrarIdeas); btnSub.addEventListener("click", cerrarIdeas);
document.addEventListener("click", cerrarIdeas);
document.addEventListener("keydown", e => { if (e.key === "Escape") cerrarIdeas(); });

/* ---------- Chip del modelo: siempre el modelo REAL cargado (gris si no hay) ---------- */
let revisando = false;
async function revisarModelo() {
  if (revisando || !A?.state?.token || document.visibilityState !== "visible") return;
  revisando = true;
  try {
    const inv = await A.api("/v1/models");
    const nuevos = Array.isArray(inv.models) ? inv.models : [];
    const firma = m => (m || []).map(x => x.key + ":" + (x.loaded_instances?.length ? 1 : 0)).join("|");
    if (firma(nuevos) !== firma(A.state.models)) {
      for (const m of A.state.models) { const n = nuevos.find(x => x.key === m.key); if (n) m.loaded_instances = n.loaded_instances; }
      A.pintarChipModelo?.();
    }
  } catch { /* sin conexión: se reintenta */ }
  finally { revisando = false; }
}
setInterval(revisarModelo, 5000);
setTimeout(() => A.pintarChipModelo?.(), 3000);
