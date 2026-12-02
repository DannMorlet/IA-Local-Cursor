const assert = require("node:assert/strict");
const test = require("node:test");
const webview = require("../web/webview-preview.js");

test("valida consultas breves para la búsqueda integrada de Nube IA", () => {
  assert.equal(webview.validarConsulta("  FreeCAD 26.3  "), "FreeCAD 26.3");
  assert.throws(() => webview.validarConsulta("   "), /Escribe una búsqueda/);
  assert.throws(() => webview.validarConsulta("x".repeat(301)), /300 caracteres/);
});

test("normaliza hasta tres resultados seguros del buscador de Nube IA", () => {
  const filas = webview.normalizarResultados([
    { titulo: "Fuente válida", resumen: "Resumen", url: "https://example.com/a" },
    { titulo: "Script", resumen: "No abrir", url: "javascript:alert(1)" },
    { titulo: "Con credenciales", url: "https://user:secret@example.com/" },
    { titulo: "Otra fuente", url: "https://example.org/" },
    { titulo: "Cuarta fuente", url: "https://example.net/" },
  ]);

  assert.deepEqual(filas.map((fila) => fila.titulo), ["Fuente válida", "Otra fuente", "Cuarta fuente"]);
  assert.deepEqual(filas.map((fila) => fila.url), [
    "https://example.com/a", "https://example.org/", "https://example.net/",
  ]);
});

test("busca en Nube IA y abre una fuente dentro del visor de Matick", async () => {
  const elementos = new Map();
  const crearElemento = () => ({
    attrs: {}, listeners: {}, children: [], files: [], value: "",
    addEventListener(nombre, fn) { this.listeners[nombre] = fn; },
    setAttribute(nombre, valor) { this.attrs[nombre] = valor; },
    getAttribute(nombre) { return this.attrs[nombre]; },
    removeAttribute(nombre) { delete this.attrs[nombre]; },
    replaceChildren(...children) { this.children = children; this.textContent = ""; },
    append(...children) { this.children.push(...children); },
    classList: { add() {}, remove() {} },
  });
  const doc = {
    getElementById(id) {
      if (!elementos.has(id)) elementos.set(id, crearElemento());
      return elementos.get(id);
    },
    createElement: crearElemento,
  };
  const frame = doc.getElementById("webview-frame");
  const consulta = doc.getElementById("webview-search-query");
  consulta.value = "Matick Studio LM";
  let llamada;
  const root = {
    location: { origin: "http://127.0.0.1:8000" },
    fetch: async (url, opciones) => {
      llamada = { url, opciones };
      return {
        ok: true,
        json: async () => ({ origen: "Nube IA", resultados: [
          { titulo: "Fuente", resumen: "Texto", url: "https://example.com" },
        ] }),
      };
    },
  };
  webview.iniciar(doc, root);

  await doc.getElementById("webview-search-form").listeners.submit({ preventDefault() {} });

  assert.equal(llamada.url, "/v1/web/nube/buscar?q=Matick%20Studio%20LM");
  assert.equal(llamada.opciones.headers.Accept, "application/json");
  assert.equal(doc.getElementById("webview-search-results").children.length, 1);
  assert.match(doc.getElementById("webview-status").textContent, /Nube IA encontró 1 fuente/);
  await doc.getElementById("webview-search-results").children[0].children[3].listeners.click();
  assert.equal(frame.src, "https://example.com/");
});
