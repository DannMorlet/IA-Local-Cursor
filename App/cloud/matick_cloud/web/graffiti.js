const $ = id => document.getElementById(id);
let cargando = false;
let mapaCargado = false;
let mapaTema = "";

function mostrarResultado(texto) {
  $("graffiti-result").querySelector("pre").textContent = texto;
}

function mostrarMapa(url, theme) {
  const iframe = $("graffiti-map");
  iframe.addEventListener("load", () => {
    mapaCargado = true;
    mapaTema = theme;
    $("graffiti-map-loading").hidden = true;
  }, { once: true });
  iframe.src = url;
}

async function cargarMapa(forzar = false) {
  const theme = document.body.dataset.theme === "dark" ? "dark" : "light";
  if (mapaCargado && mapaTema === theme && !forzar) return;
  $("graffiti-map-loading").hidden = false;
  const app = window.matickApp;
  const token = app?.state?.token;
  if (!token) throw new Error("Conecta Matick para leer el mapa local.");
  const data = await app.api("/v1/graffiti/map-ticket", { theme });
  const url = new URL(data.url, window.location.href);
  if (url.origin !== window.location.origin || !url.pathname.startsWith("/app/graffiti/map/")) {
    throw new Error("Matick devolvió una ruta de mapa no válida.");
  }
  mapaCargado = false;
  mostrarMapa(url.href, theme);
}

async function actualizar(forzarMapa = false) {
  if (cargando) return;
  cargando = true;
  const status = $("graffiti-status");
  const app = window.matickApp;
  if (!app?.state?.token) {
    status.textContent = "Conecta Matick para consultar Graffiti.";
    $("graffiti-query-submit").disabled = true;
    $("graffiti-build").disabled = true;
    cargando = false;
    return;
  }
  try {
    const data = await app.api("/v1/graffiti");
    const version = data.version || "sin versión";
    status.textContent = data.installed
      ? "Graffiti " + version + (data.map_ready ? " · mapa listo" : " · falta generar el mapa")
        + (data.map_error ? " · " + data.map_error : "")
      : "No se encontró Graffiti en este equipo.";
    status.dataset.ready = String(Boolean(data.installed && data.map_ready));
    $("graffiti-query-submit").disabled = !data.installed || !data.map_ready;
    $("graffiti-build").disabled = !data.installed;
    if (data.map_ready) await cargarMapa(forzarMapa);
    else {
      mapaCargado = false;
      mapaTema = "";
      $("graffiti-map-loading").hidden = false;
      $("graffiti-map-loading").textContent = "Genera el mapa para explorarlo aquí.";
    }
  } catch (error) {
    status.textContent = "No se pudo consultar Graffiti: " + error.message;
    $("graffiti-query-submit").disabled = true;
    $("graffiti-build").disabled = true;
    $("graffiti-map-loading").hidden = false;
    $("graffiti-map-loading").textContent = error.message;
  } finally {
    cargando = false;
  }
}

$("graffiti-query-form").addEventListener("submit", async event => {
  event.preventDefault();
  const submit = $("graffiti-query-submit");
  const query = $("graffiti-query").value.trim();
  if (!query) return;
  submit.disabled = true;
  $("graffiti-result").hidden = false;
  mostrarResultado("Consultando el subgrafo local…");
  try {
    const data = await window.matickApp.api("/v1/graffiti/query", { query });
    mostrarResultado(data.result || "Graffiti no devolvió resultados para esa consulta.");
  } catch (error) {
    mostrarResultado("No se pudo consultar el mapa: " + error.message);
  } finally {
    submit.disabled = false;
  }
});

$("graffiti-build").addEventListener("click", async () => {
  const button = $("graffiti-build");
  button.disabled = true;
  $("graffiti-status").textContent = "Reconstruyendo el mapa local…";
  $("graffiti-status").dataset.ready = "false";
  try {
    const data = await window.matickApp.api("/v1/graffiti/build", {});
    await actualizar(true);
    if (data.output) {
      $("graffiti-result").hidden = false;
      mostrarResultado(data.output);
    }
  } catch (error) {
    $("graffiti-status").textContent = "No se pudo reconstruir el mapa: " + error.message;
  } finally {
    button.disabled = false;
  }
});

$("graffiti-result-close").addEventListener("click", () => {
  $("graffiti-result").hidden = true;
});

$("graffiti-fullscreen").addEventListener("click", async () => {
  const stage = $("graffiti-map-wrap");
  try {
    if (document.fullscreenElement === stage) await document.exitFullscreen();
    else await stage.requestFullscreen();
  } catch (error) {
    $("graffiti-status").textContent = "No se pudo expandir el mapa: " + error.message;
  }
});

document.querySelectorAll('[data-view="graffiti"]').forEach(button => {
  button.addEventListener("click", () => void actualizar());
});
window.matickGraffiti = { actualizar };
