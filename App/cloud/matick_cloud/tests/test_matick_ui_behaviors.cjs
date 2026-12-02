const assert = require("node:assert/strict");
const test = require("node:test");
const jarvis = require("../web/jarvis-3d.js");

function control() {
  const attrs = {};
  const video = {
    src: "",
    removeAttribute(name) { if (name === "src") this.src = ""; },
  };
  const button = {
    textContent: "",
    title: "",
    setAttribute(name, value) { attrs[name] = value; },
    getAttribute(name) { return attrs[name]; },
  };
  return { button, video };
}

test("activa permiso en Matick antes de mostrar el stream", async () => {
  assert.equal(typeof jarvis.cambiarPermisoWebcam, "function");
  const { button, video } = control();
  let llamada;
  const camara = await jarvis.cambiarPermisoWebcam(async (path, body) => {
    llamada = { path, body };
    return { mensaje: "Cámara activa", webcam: { activa: true, detectada: true, dispositivo: "Web Camera" } };
  }, button, video, true, 1234);

  assert.deepEqual(llamada, {
    path: "/v1/camara",
    body: { accion: "permiso", camara: "webcam", activa: true },
  });
  assert.equal(camara.activa, true);
  assert.equal(button.getAttribute("aria-pressed"), "true");
  assert.equal(video.src, "/app/camara/vivo?tipo=webcam&t=1234");
});

test("si el permiso falla no anuncia ni muestra una cámara activa", async () => {
  assert.equal(typeof jarvis.cambiarPermisoWebcam, "function");
  const { button, video } = control();
  await assert.rejects(
    jarvis.cambiarPermisoWebcam(async () => { throw new Error("permiso rechazado"); }, button, video, true),
    /permiso rechazado/,
  );
  assert.equal(button.getAttribute("aria-pressed"), undefined);
  assert.equal(video.src, "");
});

test("al apagar, quita el stream después de confirmar el permiso", async () => {
  assert.equal(typeof jarvis.sincronizarWebcam, "function");
  assert.equal(typeof jarvis.cambiarPermisoWebcam, "function");
  const { button, video } = control();
  jarvis.sincronizarWebcam(button, video, { activa: true, detectada: true }, 1);
  const llamada = [];
  await jarvis.cambiarPermisoWebcam(async (path, body) => {
    llamada.push({ path, body });
    return { webcam: { activa: false, detectada: true } };
  }, button, video, false, 2);

  assert.equal(llamada[0].body.activa, false);
  assert.equal(button.getAttribute("aria-pressed"), "false");
  assert.equal(video.src, "");
});

test("la vista previa permite HTTP local y HTTPS", () => {
  assert.equal(typeof preview.validarUrl, "function");
  assert.equal(preview.validarUrl("http://localhost:5173", "http://127.0.0.1:8787"), "http://localhost:5173/");
  assert.equal(preview.validarUrl("https://example.com/demo", "http://127.0.0.1:8787"), "https://example.com/demo");
});

let preview = {};
try { preview = require("../web/webview-preview.js"); } catch {}

test("la vista previa bloquea protocolos inseguros y HTTP remoto", () => {
  assert.equal(typeof preview.validarUrl, "function");
  for (const url of ["file:///C:/proyecto/index.html", "javascript:alert(1)", "http://example.com", "https://user:pass@example.com"]) {
    assert.throws(() => preview.validarUrl(url, "http://127.0.0.1:8787"));
  }
});

test("los archivos HTML/CSS/JS se renderizan sin acceso de red ni al origen de Matick", () => {
  assert.equal(typeof preview.construirSrcdoc, "function");
  const srcdoc = preview.construirSrcdoc(
    "<!doctype html><html><head><title>Prueba</title></head><body><h1>Hola</h1></body></html>",
    "h1 { color: tomato }",
    "document.body.dataset.preview = 'ok';",
  );
  assert.match(srcdoc, /Content-Security-Policy/);
  assert.match(srcdoc, /connect-src 'none'/);
  assert.match(srcdoc, /form-action 'none'/);
  assert.match(srcdoc, /<style>h1 \{ color: tomato \}<\/style>/);
  assert.match(srcdoc, /document.body.dataset.preview/);
  assert.match(srcdoc, /<h1>Hola<\/h1>/);
  assert.match(srcdoc, /<\/script>/, "the injected script must be closed so the preview can execute");
});

test("la navegación conserva un iframe con origen aislado", () => {
  assert.equal(typeof preview.abrirUrl, "function");
  const attrs = {};
  const frame = {
    referrerPolicy: "",
    src: "",
    srcdoc: "inicial",
    setAttribute(name, value) { attrs[name] = value; },
    removeAttribute(name) { delete attrs[name]; },
  };
  preview.abrirUrl(frame, "http://localhost:3000", "http://127.0.0.1:8787");

  assert.equal(attrs.sandbox, "allow-scripts");
  assert.equal(frame.referrerPolicy, "no-referrer");
  assert.equal(frame.src, "http://localhost:3000/");
  assert.equal(frame.srcdoc, "");
});
