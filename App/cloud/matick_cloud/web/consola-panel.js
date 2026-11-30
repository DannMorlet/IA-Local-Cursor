// Panel de la consola integrada de Matick (Matick Code, PowerShell 7, CMD).
// El iframe /app/consola se crea una vez y solo se oculta: las consolas siguen vivas al cerrar el panel.
const VERSION = "20261123-consola2";
let panel = null, marco = null, listo = false, pendiente = null, ultimoToken = "";

function crear() {
  panel = document.createElement("div");
  panel.className = "mc-consola-panel hidden";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Consola de Matick Studio LM");
  panel.setAttribute("aria-modal", "true");
  const cab = document.createElement("div");
  cab.className = "mc-consola-cab";
  const titulo = document.createElement("strong");
  titulo.textContent = "Consola de Matick";
  const ayuda = document.createElement("span");
  ayuda.className = "mc-consola-ayuda";
  ayuda.textContent = "Ctrl+` muestra u oculta · las consolas siguen abiertas al ocultar";
  const ocultar = document.createElement("button");
  ocultar.type = "button"; ocultar.className = "ghost mc-consola-ocultar"; ocultar.textContent = "Ocultar";
  ocultar.addEventListener("click", () => cerrar());
  cab.append(titulo, ayuda, ocultar);
  marco = document.createElement("iframe");
  marco.className = "mc-consola-marco";
  marco.title = "Consola de Matick Studio LM";
  marco.src = "/app/consola?v=" + VERSION;
  panel.append(cab, marco);
  document.body.append(panel);
}

function mandar(msg) {
  if (!listo) { pendiente = msg; return; }
  marco.contentWindow.postMessage(msg, location.origin);
}

window.addEventListener("message", (ev) => {
  if (!marco || ev.source !== marco.contentWindow || ev.origin !== location.origin) return;
  if (ev.data?.tipo === "matick-consola-alternar") { alternar(); return; }
  if (ev.data?.tipo === "matick-consola-lista") {
    listo = true;
    const msg = pendiente || { tipo: "matick-consola", token: ultimoToken };
    pendiente = null;
    marco.contentWindow.postMessage(msg, location.origin);
  }
});

// Modal: mientras la consola está a la vista, el resto de Matick queda inerte (sin clics ni foco detrás).
let inertes = [];
function bloquearFondo(si) {
  if (si) {
    inertes = [...document.body.children].filter((n) => n !== panel && !n.hasAttribute("inert"));
    inertes.forEach((n) => n.setAttribute("inert", ""));
  } else {
    inertes.forEach((n) => n.removeAttribute("inert"));
    inertes = [];
  }
}

function mostrar() {
  if (!panel) crear();
  if (panel.classList.contains("hidden")) {
    panel.classList.remove("hidden");
    bloquearFondo(true);
  }
  setTimeout(() => marco.focus(), 30);
}

function cerrar() {
  if (!panel || panel.classList.contains("hidden")) return;
  panel.classList.add("hidden");
  bloquearFondo(false);
}

function alternar() {
  if (!panel || !ultimoToken) return;
  if (panel.classList.contains("hidden")) mostrar(); else cerrar();
}

/** Abre el panel; con `tipo` ("matick" | "pwsh" | "cmd") inicia además una consola nueva. */
export function abrir({ token, tipo = "", directorio = "", modelo = "" } = {}) {
  if (!token) throw new Error("Conecta Matick primero.");
  ultimoToken = token;
  mostrar();
  mandar({ tipo: "matick-consola", token, modelo, directorio, abrir: tipo });
}

document.addEventListener("keydown", (ev) => {
  if (ev.ctrlKey && !ev.altKey && !ev.shiftKey && (ev.key === "`" || ev.code === "Backquote")) {
    if (!panel || !ultimoToken) return;
    ev.preventDefault();
    alternar();
  }
});

window.matickConsola = { abrir, cerrar };
