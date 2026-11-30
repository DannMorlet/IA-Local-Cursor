// Sesiones por API en la barra lateral (2026-11-24): las peticiones de Muse, Discord, Morlet Reloj, Mini Clare y la API
// aparecen como chats dentro de su proyecto «API · …». Mientras Matick trabaja en una, su fila (y la del proyecto)
// muestra un punto que parpadea; al terminar cambia a ✓ (o ⚠ si hubo error). Lee GET /v1/sesiones-api.
const app = () => window.matickApp;
let version = -1, sesiones = {}, pendiente = 0;

function marcar() {
  pendiente = 0;
  const porProyecto = {};
  for (const [cid, s] of Object.entries(sesiones)) {
    if (s.estado === "trabajando" && s.proyecto_id != null) porProyecto[s.proyecto_id] = true;
  }
  document.querySelectorAll(".side-item[data-key]").forEach(row => {
    const key = row.dataset.key;
    let estado = "";
    if (/^p\d+$/.test(key)) estado = porProyecto[Number(key.slice(1))] ? "trabajando" : "";
    else if (sesiones[key]) estado = sesiones[key].estado;
    let ico = row.querySelector(".api-estado");
    if (!estado) { ico?.remove(); row.classList.remove("api-trabajando"); return; }
    if (!ico) {
      ico = document.createElement("span");
      ico.className = "api-estado";
      const nombre = row.querySelector(".side-name");
      nombre ? nombre.after(ico) : row.append(ico);
    }
    if (ico.dataset.estado !== estado) {
      ico.dataset.estado = estado;
      ico.textContent = estado === "listo" ? "✓" : estado === "error" ? "⚠" : "";
      ico.title = estado === "trabajando" ? "Matick está trabajando en esta sesión" : estado === "listo" ? "Terminó" : "Terminó con error";
      ico.setAttribute("aria-label", ico.title);
    }
    row.classList.toggle("api-trabajando", estado === "trabajando");
  });
}

function programarMarcado() { if (!pendiente) pendiente = requestAnimationFrame(marcar); }

async function leer() {
  const a = app();
  if (!a?.state?.token || document.hidden) return;
  try {
    const r = await a.api("/v1/sesiones-api");
    sesiones = r.sesiones || {};
    if (r.version !== version) {
      const antes = version;
      version = r.version;
      if (antes !== -1) await window.matickConversaciones?.recargar?.();   // una sesión nueva o con mensajes nuevos
    }
    programarMarcado();
  } catch { /* Matick reiniciándose o servidor sin esta ruta todavía */ }
}

new MutationObserver(muts => {
  if (muts.some(m => [...m.addedNodes].some(n => n.nodeType === 1 && (n.matches?.(".side-item") || n.querySelector?.(".side-item"))))) programarMarcado();
}).observe(document.body, { childList: true, subtree: true });
setInterval(leer, 2000);
leer();
