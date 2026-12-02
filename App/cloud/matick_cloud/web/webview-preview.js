(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.MatickWebViewPreview = api;
  if (typeof document !== "undefined") api.iniciar(document, root);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const MAX_ARCHIVO = 2 * 1024 * 1024;
  const POLITICA = "default-src 'none'; img-src data: blob:; media-src data: blob:; font-src data: blob:; "
    + "style-src 'unsafe-inline' data:; script-src 'unsafe-inline'; connect-src 'none'; form-action 'none'; "
    + "base-uri 'none'; object-src 'none'; frame-src 'none'";

  function validarUrl(valor, origenBase) {
    let entrada = String(valor || "").trim();
    if (!entrada) throw new Error("Escribe una dirección web o local.");
    if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(entrada)) entrada = "http://" + entrada;
    let url;
    try { url = new URL(entrada); }
    catch { throw new Error("La dirección no tiene un formato válido."); }
    if (!new Set(["http:", "https:"]).has(url.protocol)) {
      throw new Error("La vista previa solo admite direcciones HTTP o HTTPS.");
    }
    if (url.username || url.password) throw new Error("Quita el usuario y la contraseña de la dirección.");
    const localhost = new Set(["localhost", "127.0.0.1", "[::1]"]);
    if (url.protocol === "http:" && !localhost.has(url.hostname.toLowerCase())) {
      throw new Error("Las direcciones externas deben usar HTTPS; HTTP se permite solo en tu PC.");
    }
    if (origenBase && url.origin === new URL(origenBase).origin && url.pathname === "/") {
      throw new Error("Abre una página de proyecto, no la portada de Matick.");
    }
    return url.href;
  }

  function construirSrcdoc(html, css = "", js = "") {
    let documento = String(html || "").trim();
    if (!documento) throw new Error("Selecciona un archivo HTML para previsualizar.");
    if (!/<html\b/i.test(documento)) {
      documento = "<!doctype html><html><head></head><body>" + documento + "</body></html>";
    }
    const cssSeguro = String(css || "").replace(/<\/style/gi, "<\\/style");
    const jsSeguro = String(js || "").replace(/<\/script/gi, "<\\/script");
    const proteccion = '<meta http-equiv="Content-Security-Policy" content="' + POLITICA + '">';
    const estilos = cssSeguro ? "<style>" + cssSeguro + "</style>" : "";
    const cabeza = '<meta charset="utf-8">' + proteccion + estilos;
    if (/<head\b[^>]*>/i.test(documento)) {
      documento = documento.replace(/<head\b[^>]*>/i, (m) => m + cabeza);
    } else {
      documento = documento.replace(/<html\b[^>]*>/i, (m) => m + "<head>" + cabeza + "</head>");
    }
    if (jsSeguro) {
      const script = "<script>" + jsSeguro + "</script>";
      if (/<\/body\s*>/i.test(documento)) documento = documento.replace(/<\/body\s*>/i, script + "</body>");
      else documento += script;
    }
    return documento;
  }

  function abrirUrl(frame, valor, origenBase) {
    const url = validarUrl(valor, origenBase);
    frame.setAttribute("sandbox", "allow-scripts");
    frame.referrerPolicy = "no-referrer";
    frame.srcdoc = "";
    frame.removeAttribute("srcdoc");
    frame.src = url;
    return url;
  }

  function validarConsulta(valor) {
    const consulta = String(valor || "").trim();
    if (!consulta) throw new Error("Escribe una búsqueda para Nube IA.");
    if (consulta.length > 300) throw new Error("La búsqueda admite hasta 300 caracteres.");
    return consulta;
  }

  function normalizarResultados(filas) {
    if (!Array.isArray(filas)) return [];
    const resultados = [];
    for (const fila of filas) {
      if (!fila || typeof fila !== "object") continue;
      try {
        const url = new URL(String(fila.url || fila.href || "").trim());
        if (!new Set(["http:", "https:"]).has(url.protocol) || url.username || url.password) continue;
        if (url.protocol === "http:" && !new Set(["localhost", "127.0.0.1", "[::1]"]).has(url.hostname.toLowerCase())) continue;
        resultados.push({
          titulo: String(fila.titulo || fila.title || "Resultado web").trim().slice(0, 200) || "Resultado web",
          resumen: String(fila.resumen || fila.texto || fila.snippet || fila.body || "").trim().slice(0, 800),
          url: url.href,
        });
        if (resultados.length === 3) break;
      } catch { /* Un resultado mal formado no bloquea a los demás. */ }
    }
    return resultados;
  }

  function dibujarResultados(doc, contenedor, filas, abrir) {
    contenedor.replaceChildren();
    if (!filas.length) {
      contenedor.textContent = "No encontré fuentes para esa búsqueda.";
      return;
    }
    for (const fila of filas) {
      const tarjeta = doc.createElement("article");
      tarjeta.className = "webview-search-result";
      const titulo = doc.createElement("h3");
      titulo.textContent = fila.titulo;
      const resumen = doc.createElement("p");
      resumen.textContent = fila.resumen;
      const enlace = doc.createElement("small");
      enlace.textContent = fila.url;
      const boton = doc.createElement("button");
      boton.type = "button";
      boton.className = "ghost";
      boton.textContent = "Ver aquí";
      boton.addEventListener("click", () => abrir(fila.url));
      tarjeta.append(titulo, resumen, enlace, boton);
      contenedor.append(tarjeta);
    }
  }

  function iniciar(doc, root) {
    const $ = (id) => doc.getElementById(id);
    const frame = $("webview-frame");
    if (!frame) return;
    const estado = $("webview-status");
    const busquedaForma = $("webview-search-form");
    const consultaWeb = $("webview-search-query");
    const resultadosWeb = $("webview-search-results");
    const forma = $("webview-url-form");
    const direccion = $("webview-url");
    const htmlInput = $("webview-html-file");
    const cssInput = $("webview-css-file");
    const jsInput = $("webview-js-file");
    let ultimaUrl = "";
    let ultimoDocumento = "";

    frame.setAttribute("sandbox", "allow-scripts");
    frame.referrerPolicy = "no-referrer";
    frame.addEventListener("load", () => {
      if (ultimoDocumento) estado.textContent = "Archivo listo en la vista previa aislada.";
      else if (ultimaUrl) estado.textContent = "Página abierta dentro de Matick.";
    });

    busquedaForma?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      let consulta;
      try { consulta = validarConsulta(consultaWeb.value); }
      catch (error) { estado.textContent = error.message; return; }
      const botonBuscar = $("webview-search-button");
      botonBuscar.disabled = true;
      estado.textContent = "Buscando en Nube IA…";
      resultadosWeb.replaceChildren();
      try {
        const respuesta = await root.fetch("/v1/web/nube/buscar?q=" + encodeURIComponent(consulta), {
          headers: { Accept: "application/json" },
        });
        const datos = await respuesta.json();
        if (!respuesta.ok) throw new Error(datos.error || datos.detalle || "La búsqueda de Nube IA no respondió.");
        const filas = normalizarResultados(datos.resultados);
        dibujarResultados(doc, resultadosWeb, filas, (url) => {
          try {
            ultimaUrl = abrirUrl(frame, url, root.location?.origin || "http://127.0.0.1");
            ultimoDocumento = "";
            direccion.value = ultimaUrl;
            estado.textContent = "Abriendo fuente en la vista web de Matick…";
          } catch (error) { estado.textContent = error.message || "No pude abrir esa fuente."; }
        });
        const origen = datos.origen === "Matick local" ? "Matick local" : "Nube IA";
        estado.textContent = filas.length
          ? `${origen} encontró ${filas.length} fuente(s). Elige «Ver aquí» para abrir una.`
          : "No encontré fuentes para esa búsqueda.";
      } catch (error) {
        resultadosWeb.textContent = "No pude conectar con Nube IA ni con la búsqueda local de Matick.";
        estado.textContent = error.message || "La búsqueda web no respondió.";
      } finally { botonBuscar.disabled = false; }
    });

    forma.addEventListener("submit", (ev) => {
      ev.preventDefault();
      try {
        ultimaUrl = abrirUrl(frame, direccion.value, root.location?.origin || "http://127.0.0.1");
        ultimoDocumento = "";
        estado.textContent = "Abriendo " + ultimaUrl + "…";
      } catch (error) {
        estado.textContent = error.message || "No pude abrir esa dirección.";
      }
    });

    $("webview-reload").addEventListener("click", () => {
      if (ultimoDocumento) frame.srcdoc = ultimoDocumento;
      else if (ultimaUrl) frame.src = ultimaUrl;
      else estado.textContent = "Escribe una dirección o carga archivos para iniciar la vista previa.";
    });

    $("webview-render-files").addEventListener("click", async () => {
      const archivo = htmlInput.files?.[0];
      if (!archivo) {
        estado.textContent = "Selecciona primero un archivo HTML.";
        return;
      }
      const archivos = [archivo, cssInput.files?.[0], jsInput.files?.[0]].filter(Boolean);
      const grande = archivos.find((f) => f.size > MAX_ARCHIVO);
      if (grande) {
        estado.textContent = grande.name + " supera el límite de 2 MB para esta vista previa.";
        return;
      }
      try {
        const [html, css, js] = await Promise.all([
          archivo.text(),
          cssInput.files?.[0]?.text() || "",
          jsInput.files?.[0]?.text() || "",
        ]);
        ultimoDocumento = construirSrcdoc(html, css, js);
        ultimaUrl = "";
        frame.removeAttribute("src");
        frame.srcdoc = ultimoDocumento;
        estado.textContent = "Renderizando " + archivo.name + " en una vista aislada…";
      } catch (error) {
        estado.textContent = error.message || "No pude renderizar los archivos.";
      }
    });

    $("webview-mobile").addEventListener("click", () => {
      frame.classList.add("webview-frame-mobile");
      $("webview-mobile").setAttribute("aria-pressed", "true");
      $("webview-desktop").setAttribute("aria-pressed", "false");
    });
    $("webview-desktop").addEventListener("click", () => {
      frame.classList.remove("webview-frame-mobile");
      $("webview-mobile").setAttribute("aria-pressed", "false");
      $("webview-desktop").setAttribute("aria-pressed", "true");
    });
  }

  return { validarUrl, construirSrcdoc, abrirUrl, validarConsulta, normalizarResultados, iniciar };
});
