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

  function iniciar(doc, root) {
    const $ = (id) => doc.getElementById(id);
    const frame = $("webview-frame");
    if (!frame) return;
    const estado = $("webview-status");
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

  return { validarUrl, construirSrcdoc, abrirUrl, iniciar };
});
