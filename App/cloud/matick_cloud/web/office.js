/* Vista Office IA en Matick Studio LM: GenOffice, HermesOffice y OfficeCLI. */
(() => {
  const $ = (id) => document.getElementById(id);
  let cachedToken = "";

  async function obtenerToken() {
    const tokApp = window.matickApp?.state?.token;
    if (tokApp) return tokApp;
    if (cachedToken) return cachedToken;
    try {
      const r = await fetch("/app/session.json", { cache: "no-store" });
      if (r.ok) cachedToken = (await r.json()).token || "";
    } catch { /* sin sesión */ }
    return cachedToken;
  }

  async function api(path, body = null) {
    const token = await obtenerToken();
    const headers = token ? { Authorization: "Bearer " + token } : {};
    const opts = { method: body ? "POST" : "GET", headers };
    if (body) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    let data = {};
    try { data = await resp.json(); } catch { throw new Error("Respuesta inválida del servidor"); }
    if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
    return data;
  }

  function setNota(txt) {
    const el = $("office-note");
    if (el) el.textContent = txt;
  }

  function pintarMemoriaPdf(mem) {
    const el = $("pdf-memoria-txt");
    if (!el) return;
    if (!mem) {
      el.textContent = "🧠 Memoria Editorial PDF: lista para aprender de tus documentos y calibrar maquetación.";
      return;
    }
    const nm = mem.nivel_maestria || {};
    const partes = [];
    if (nm.etiqueta) partes.push(`Nivel ${nm.etiqueta} (${nm.promedio || 0}/100)`);
    if (mem.total_pdfs) partes.push(`${mem.total_pdfs} PDFs`);
    const temas = (mem.temas_favoritos || []).slice(0, 2).map((x) => x.nombre);
    if (temas.length) partes.push(temas.join(", "));
    const cal = (mem.perfiles_calibrados || []).length;
    if (cal) partes.push(`${cal} perfil${cal === 1 ? "" : "es"} calibrado${cal === 1 ? "" : "s"}`);
    const lecs = (mem.lecciones_editoriales || []).length;
    if (lecs) partes.push(`${lecs} lecciones editoriales`);
    el.textContent = partes.length
      ? "🧠 Memoria Editorial PDF: " + partes.join(" · ")
      : "🧠 Memoria Editorial PDF: pide «hazme un PDF» o pulsa Sorpréndeme con un PDF.";
  }

  function pintar(data) {
    for (const item of data.herramientas || []) {
      const badge = $("office-badge-" + item.id);
      const nota = $("office-meta-" + item.id);
      const btn = document.querySelector('[data-open-office="' + item.id + '"]');
      if (badge) {
        if (item.ejecutable) {
          badge.dataset.estado = "listo";
          badge.textContent = "● Listo" + (item.version ? " · v" + item.version : "");
        } else if (item.cli_listo) {
          badge.dataset.estado = "listo";
          badge.textContent = "● CLI + MCP" + (item.version ? " · v" + item.version : "");
        } else if (item.instalado) {
          badge.dataset.estado = "parcial";
          badge.textContent = "◐ En carpeta";
        } else {
          badge.dataset.estado = "falta";
          badge.textContent = "○ No instalado";
        }
      }
      if (nota) nota.textContent = item.nota || "";
      if (btn) {
        if (item.ejecutable) {
          btn.disabled = false;
          btn.dataset.openOffice = item.id;
        } else if (item.cli_listo && item.id === "hermesoffice") {
          btn.disabled = false;
          btn.className = "ghost";
          btn.textContent = "Abrir carpeta";
          btn.setAttribute("data-open-office", "carpeta");
          const cliBtn = document.querySelector('[data-office-motor="hermesoffice"]');
          if (cliBtn) cliBtn.className = "primary";
        } else {
          btn.disabled = true;
        }
      }
    }
    pintarMemoriaPdf(data.memoria_pdf || null);
    setNota("Suite alojada en " + (data.carpeta || "tools\\office") + " · API local para IA: " + (data.api_local || "http://127.0.0.1:8787/v1"));
  }

  async function actualizar() {
    try {
      const data = await api("/v1/office");
      pintar(data);
    } catch (err) {
      setNota("Conecta Matick para consultar el estado de Office IA: " + err.message);
    }
  }

  async function abrirHerramienta(id) {
    setNota("Abriendo " + id + "…");
    try {
      const r = await api("/v1/office/abrir", { herramienta: id });
      setNota(r.aviso || "Listo.");
    } catch (err) {
      setNota("No se pudo abrir " + id + ": " + err.message);
    }
  }

  async function correrCli(comando, motorForzado = null) {
    const out = $("office-cli-out");
    const sel = $("office-cli-motor");
    const motor = motorForzado || (sel ? sel.value : "officecli") || "officecli";
    const cmd = String(comando || "").trim() || "--version";
    if (sel && motorForzado) sel.value = motorForzado;
    if (out) out.textContent = "Ejecutando: " + motor + " " + cmd + " …";
    try {
      const r = await api("/v1/office/cli", { argumentos: cmd, motor });
      if (out) out.textContent = (r.salida || "(sin salida)") + "\n\n[motor=" + r.motor + " · código=" + r.codigo + " · carpeta=" + r.cwd + "]";
    } catch (err) {
      if (out) out.textContent = "Error: " + err.message;
    }
  }

  document.querySelectorAll("[data-open-office]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-open-office");
      if (id) abrirHerramienta(id);
    });
  });

  $("office-copy-api")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText("http://127.0.0.1:8787/v1");
      setNota("URL copiada: http://127.0.0.1:8787/v1 (pégala como proveedor OpenAI compatible en GenOffice / HermesOffice).");
    } catch {
      setNota("API local de Matick: http://127.0.0.1:8787/v1");
    }
  });

  $("office-open-docs")?.addEventListener("click", () => abrirHerramienta("officecli_carpeta"));
  $("office-refresh")?.addEventListener("click", actualizar);
  $("pdf-sorprendeme-btn")?.addEventListener("click", () => {
    window.matickApp?.lanzarEnChat?.("Sorpréndeme con un PDF ilustrado usando mi memoria editorial");
  });
  $("pdf-memoria-limpiar")?.addEventListener("click", async () => {
    try {
      const r = await api("/v1/pdf/memoria", { accion: "limpiar" });
      pintarMemoriaPdf(r?.memoria);
      setNota(r?.mensaje || "Memoria editorial PDF reiniciada.");
    } catch (err) {
      setNota("No pude reiniciar la memoria PDF: " + err.message);
    }
  });

  document.querySelectorAll("[data-office-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.getAttribute("data-office-preset") || "--version";
      const mot = btn.getAttribute("data-office-motor") || null;
      const inp = $("office-cli-input");
      if (inp) inp.value = cmd;
      correrCli(cmd, mot);
    });
  });

  $("office-cli-form")?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const inp = $("office-cli-input");
    correrCli(inp ? inp.value : "--version");
  });

  window.matickOffice = { actualizar, abrir: abrirHerramienta, cli: correrCli };
})();
