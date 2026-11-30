// Visor del mapa 360° del cuarto: panorama cilíndrico que se arrastra para mirar alrededor, y plano desde arriba.
(() => {
  const $ = id => document.getElementById(id);
  const lienzo = $("lienzo"), ctx = lienzo.getContext("2d"), plano = $("plano"), estado = $("estado");
  let img = null, vista = { x: 0.5, zoom: 1 }, mapas = [], actual = null, token = "";

  function dibujar() {
    const r = lienzo.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    lienzo.width = Math.max(1, Math.round(r.width * dpr)); lienzo.height = Math.max(1, Math.round(r.height * dpr));
    ctx.fillStyle = "#111"; ctx.fillRect(0, 0, lienzo.width, lienzo.height);
    if (!img) return;
    const W = lienzo.width, H = lienzo.height;
    const esc = (H / img.height) * vista.zoom;                 // alto del panorama = alto de la vista (con zoom)
    const ancho = img.width * esc;
    vista.x = Math.min(1, Math.max(0, vista.x));
    const cx = vista.x * ancho;
    // Proyección cilíndrica sencilla: tiras verticales con un poco de curvatura para sensación de «estar dentro».
    const tiras = 120, curva = 0.18;
    for (let i = 0; i < tiras; i++) {
      const t0 = i / tiras, t1 = (i + 1) / tiras, u = (t0 + t1) / 2 - 0.5;
      const dx0 = t0 * W, dw = W / tiras + 1;
      const sx = (cx - W / 2 + (t0 * W)) / esc, sw = (W / tiras) / esc;
      const k = 1 + curva * (u * 2) ** 2;                      // los lados se ven un poco más altos
      const dh = H * k, dy = (H - dh) / 2;
      const fy = (img.height - img.height / vista.zoom) / 2;
      if (sx + sw < 0 || sx > img.width) continue;
      ctx.drawImage(img, Math.max(0, sx), fy, sw, img.height / vista.zoom, dx0, dy, dw, dh);
    }
  }

  async function obtenerToken() {
    if (token) return token;
    token = (await (await fetch("/app/session.json", { cache: "no-store" })).json()).token || "";
    return token;
  }

  function mostrar(m) {
    actual = m; estado.textContent = m ? "Mapa del " + m.fecha + " · " + m.fotos + " fotos" : "Sin mapas";
    $("vacio").hidden = !!m;
    $("objetos").textContent = m && m.sectores ? "Lo que vio Gemma: " + m.sectores.map(s => s.objetos).filter(Boolean).join(" · ") : "";
    if (!m) { img = null; dibujar(); return; }
    const i = new Image(); i.onload = () => { img = i; vista = { x: 0.5, zoom: 1 }; dibujar(); }; i.src = m.panorama_grande;
    plano.src = m.plano;
  }

  async function cargar(elegir) {
    try {
      mapas = await (await fetch("/app/camara-mapa/lista.json", { cache: "no-store" })).json();
    } catch { mapas = []; }
    const sel = $("mapas"); sel.replaceChildren();
    mapas.forEach((m, i) => { const o = document.createElement("option"); o.value = String(i); o.textContent = m.fecha; sel.append(o); });
    sel.hidden = !mapas.length;
    mostrar(mapas[elegir || 0] || null);
  }

  function modo(plan) {
    $("ver-plano").setAttribute("aria-pressed", String(plan)); $("ver-360").setAttribute("aria-pressed", String(!plan));
    plano.hidden = !plan; lienzo.hidden = plan; if (!plan) dibujar();
  }

  let arrastre = null;
  lienzo.addEventListener("pointerdown", e => { arrastre = { x: e.clientX, v: vista.x }; lienzo.setPointerCapture(e.pointerId); });
  lienzo.addEventListener("pointermove", e => {
    if (!arrastre || !img) return;
    const ancho = img.width * (lienzo.clientHeight / img.height) * vista.zoom;
    vista.x = arrastre.v - (e.clientX - arrastre.x) / ancho; dibujar();
  });
  lienzo.addEventListener("pointerup", () => { arrastre = null; });
  lienzo.addEventListener("wheel", e => { e.preventDefault(); vista.zoom = Math.min(3, Math.max(1, vista.zoom * (e.deltaY < 0 ? 1.12 : 1 / 1.12))); dibujar(); }, { passive: false });
  $("izq").addEventListener("click", () => { vista.x -= 0.08 / vista.zoom; dibujar(); });
  $("der").addEventListener("click", () => { vista.x += 0.08 / vista.zoom; dibujar(); });
  $("acercar").addEventListener("click", () => { vista.zoom = Math.min(3, vista.zoom * 1.25); dibujar(); });
  $("alejar").addEventListener("click", () => { vista.zoom = Math.max(1, vista.zoom / 1.25); dibujar(); });
  $("ver-360").addEventListener("click", () => modo(false));
  $("ver-plano").addEventListener("click", () => modo(true));
  $("mapas").addEventListener("change", e => mostrar(mapas[Number(e.target.value)] || null));
  $("nuevo").addEventListener("click", async () => {
    const b = $("nuevo"); b.disabled = true;
    try {
      const r = await fetch("/v1/camara", { method: "POST", headers: { Authorization: "Bearer " + await obtenerToken(),
        "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify({ accion: "mapa3d" }) });
      const j = await r.json().catch(() => ({}));
      estado.textContent = j.mensaje || j.error || "No se pudo empezar";
      vigilar();
    } finally { b.disabled = false; }
  });
  function vigilar() {   // mientras mapea, muestra el avance y carga el mapa nuevo al terminar
    const t = setInterval(async () => {
      try {
        const j = await (await fetch("/v1/camara", { method: "POST", headers: { Authorization: "Bearer " + await obtenerToken(),
          "Content-Type": "application/json" }, body: JSON.stringify({ accion: "estado" }) })).json();
        if (j.mapeo && j.mapeo.activo) estado.textContent = "Mapeando: " + j.mapeo.mensaje;
        else { clearInterval(t); cargar(0); }
      } catch { clearInterval(t); }
    }, 3000);
  }
  addEventListener("resize", dibujar);
  cargar(0).then(() => { if (new URLSearchParams(location.search).get("mapeando")) vigilar(); });
})();
