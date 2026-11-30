/* ==========================================================================
   Matick Studio LM v2.0 — Compositor Pro (estilo discreto tipo Antigravity)
   + Grabación real de notas de audio (WinMM local + respaldo getUserMedia)
   + Modo Live continuo manos libres (VAD + Whisper CUDA + /v1/voz Dalia/Piper)
   ========================================================================== */
(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, cls, txt) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt != null) n.textContent = txt;
    return n;
  };
  const svg = (paths, vb = "0 0 24 24") => {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", vb);
    s.setAttribute("fill", "none");
    s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "1.9");
    s.setAttribute("stroke-linecap", "round");
    s.setAttribute("stroke-linejoin", "round");
    s.setAttribute("aria-hidden", "true");
    s.innerHTML = paths;
    return s;
  };

  const ICONS = {
    plus: '<path d="M12 5v14M5 12h14"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/>',
    shield: '<path d="M12 3 5 6v6c0 4.5 3 7.8 7 9 4-1.2 7-4.5 7-9V6l-7-3Z"/><path d="M12 8v4M12 15.5h.01"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"/>',
    live: '<path d="M5 10v4M9 7v10M13 5v14M17 9v6"/><path d="M19.5 4.5v3M18 6h3"/>',
  };

  const PERMISOS = [
    // 2026-11-24: nombres y descripciones como el selector de modo de Claude (atajos 1–4 y Shift+Tab).
    { val: "ask", ico: "✋", titulo: "Manual", desc: "Pregunta siempre antes de realizar cambios en tu PC.", corto: "Manual" },
    { val: "smart", ico: "🔒", titulo: "Aprobar por mí", desc: "Solo pregunta en lo delicado: borrar, instalar o tocar el sistema.", corto: "Por mí" },
    { val: "automatic", ico: "🛡", titulo: "Automático", desc: "Matick gestiona las decisiones de permisos.", corto: "Automático" },
    { val: "full", ico: "⚡", titulo: "Omitir permisos", desc: "Acepta todo sin preguntar. Úsalo con cuidado.", corto: "Total" },
  ];

  const app = () => window.matickApp;
  const st = () => app()?.state || {};
  const avisar = msg => app()?.showMessage?.(msg);
  const api = (path, body) => app()?.api ? app().api(path, body) : Promise.reject(new Error("Matick no conectado"));

  /* ---------- Popover único compartido ---------- */
  const pop = el("div", "pro-pop");
  pop.hidden = true;
  pop.setAttribute("role", "menu");
  document.body.append(pop);
  pop.addEventListener("click", e => e.stopPropagation());

  let popAncla = null;
  let popTipo = "";

  const CLASES_ALTURA_POP = ["pro-pop-h40", "pro-pop-h80", "pro-pop-h120", "pro-pop-h160", "pro-pop-h200", "pro-pop-h240", "pro-pop-h320", "pro-pop-h400", "pro-pop-h460"];

  function cerrarPop() {
    if (pop.hidden) return;
    const anclaAnterior = popAncla;
    pop.hidden = true;
    if (anclaAnterior) {
      anclaAnterior.setAttribute("aria-expanded", "false");
      anclaAnterior.closest("form")?.classList.remove("pro-menu-open");
    }
    pop.classList.remove("pro-pop-below", "pro-pop-right", ...CLASES_ALTURA_POP);
    popAncla = null;
    popTipo = "";
  }

  function posicionarPop(anchor) {
    const barra = anchor.closest(".pro-bar");
    if (!barra) return;
    if (pop.parentElement !== barra) barra.append(pop);
    pop.hidden = false;
    anchor.closest("form")?.classList.add("pro-menu-open");

    const bounds = barra.getBoundingClientRect();
    const viewport = barra.closest(".view");
    const viewBounds = viewport?.getBoundingClientRect();
    const clipTop = viewBounds ? viewBounds.top + viewport.clientTop : 0;
    const clipLeft = viewBounds ? viewBounds.left + viewport.clientLeft : 0;
    const clipBottom = viewBounds ? clipTop + viewport.clientHeight : window.innerHeight;
    const clipRight = viewBounds ? clipLeft + viewport.clientWidth : window.innerWidth;
    const alto = Math.max(1, clipBottom - clipTop);
    const ancho = Math.max(1, clipRight - clipLeft);
    const tope = Math.min(460, Math.floor(alto * 0.72));
    const espacioArriba = Math.max(0, Math.floor(bounds.top - clipTop - 12));
    const espacioAbajo = Math.max(0, Math.floor(clipBottom - bounds.bottom - 12));
    const abrirAbajo = espacioAbajo > espacioArriba;
    const espacioDisponible = Math.min(tope, abrirAbajo ? espacioAbajo : espacioArriba);
    const alturas = [...CLASES_ALTURA_POP].map(c => Number(c.replace("pro-pop-h", "")));
    let altura = 40;
    for (const h of alturas) if (h <= espacioDisponible) altura = h;
    pop.classList.remove(...CLASES_ALTURA_POP);
    pop.classList.toggle("pro-pop-below", abrirAbajo);
    pop.classList.add("pro-pop-h" + altura);

    const anchoMenu = Math.min(pop.getBoundingClientRect().width || 350, ancho - 16);
    pop.classList.toggle("pro-pop-right", bounds.left + anchoMenu > clipRight - 8);
  }

  function abrirPop(anchor, tipo, construir) {
    if (!pop.hidden && popAncla === anchor && popTipo === tipo) {
      cerrarPop();
      return;
    }
    cerrarPop();
    pop.replaceChildren();
    pop.scrollTop = 0;
    construir(pop);
    pop.scrollTop = 0;
    popAncla = anchor;
    popTipo = tipo;
    anchor.setAttribute("aria-expanded", "true");
    posicionarPop(anchor);
  }

  document.addEventListener("click", cerrarPop);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") { cerrarPop(); return; }
    if (pop.hidden || e.ctrlKey || e.altKey || e.metaKey) return;
    // Como en Claude: con un menú abierto, 1–9 elige la opción numerada y las flechas recorren las opciones.
    if (/^[1-9]$/.test(e.key)) {
      const item = pop.querySelector('[data-kbd="' + e.key + '"]');
      if (item) { e.preventDefault(); item.click(); }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const items = [...pop.querySelectorAll(".pro-item")];
      if (!items.length) return;
      e.preventDefault();
      const i = items.indexOf(document.activeElement);
      const j = e.key === "ArrowDown" ? (i + 1) % items.length : (i <= 0 ? items.length - 1 : i - 1);
      items[j].focus();
    }
  });
  window.addEventListener("resize", () => { if (!pop.hidden && popAncla) posicionarPop(popAncla); });
  window.addEventListener("scroll", () => { if (!pop.hidden && popAncla) posicionarPop(popAncla); }, true);

  function addItem(parent, { ico, titulo, sub, tag, tagOk, activo, check, switchOn, flecha, kbd, onClick }) {
    const b = el("button", "pro-item");
    b.type = "button";
    b.setAttribute("role", "menuitem");
    if (kbd) b.dataset.kbd = String(kbd);
    if (ico) b.append(el("span", "pro-item-ico", ico));
    const body = el("span", "pro-item-body");
    const main = el("span", "pro-item-main");
    main.append(el("span", null, titulo));
    if (tag) main.append(el("span", "pro-tag" + (tagOk ? " ok" : ""), tag));
    body.append(main);
    if (sub) body.append(el("span", "pro-item-sub", sub));
    b.append(body);
    if (typeof switchOn === "boolean") {
      b.append(el("span", "pro-switch" + (switchOn ? " on" : "")));
    } else if (check || activo) {
      b.append(el("span", "pro-check", "✓"));
    } else if (flecha) {
      b.append(el("span", "pro-item-arrow", "›"));
    } else if (kbd) {
      b.append(el("span", "pro-check pro-check-vacio"));
    }
    if (kbd) b.append(el("span", "pro-kbd", String(kbd)));
    b.addEventListener("click", e => {
      e.stopPropagation();
      onClick?.(e);
    });
    parent.append(b);
    return b;
  }

  /* ---------- Menú «＋»: adjuntos, audio y accesos rápidos ---------- */
  function construirMenuMas(box) {
    box.append(el("div", "pro-pop-title", "Agregar a la conversación"));
    addItem(box, {
      ico: "📎", titulo: "Adjuntar archivo, imagen o audio", sub: "Imágenes, PDF, audio (.wav/.mp3/.ogg) o código",
      onClick: () => { cerrarPop(); $("home-image-input")?.click(); }
    });
    addItem(box, {
      ico: "🎙", titulo: "Grabar nota de audio", sub: "Dicta o envía un mensaje de voz real",
      onClick: () => { cerrarPop(); iniciarNotaDeVoz(); }
    });
    addItem(box, {
      ico: "＋", titulo: "Nuevo trabajo", sub: "Crea una tarea nueva en Trabajo",
      onClick: () => { cerrarPop(); $("home-new-task")?.click(); }
    });

    const loadBtn = $("load-last-model");
    if (loadBtn && !loadBtn.disabled) {
      addItem(box, {
        ico: "⚡", titulo: "Cargar modelos predeterminados", sub: "Matick v5 + Visión + Embeddings + Decisión",
        onClick: () => { cerrarPop(); loadBtn.click(); }
      });
    }

    box.append(el("div", "pro-pop-sep"));
    box.append(el("div", "pro-pop-title", "Herramientas y espacios"));
    addItem(box, { ico: "✦", titulo: "Abrir Tal", tag: "Tal.gguf", flecha: true, onClick: () => { cerrarPop(); $("abrir-tal")?.click(); } });
    addItem(box, { ico: "📄", titulo: "Office IA", sub: "Word, Excel y PowerPoint locales", flecha: true, onClick: () => { cerrarPop(); app()?.view?.("office"); } });
    addItem(box, { ico: "🧬", titulo: "Clonar / Reversa", flecha: true, onClick: () => { cerrarPop(); app()?.view?.("reversa"); } });
    addItem(box, { ico: "○", titulo: "Objetivos autónomos", flecha: true, onClick: () => { cerrarPop(); $("abrir-objetivos")?.click(); } });
    addItem(box, { ico: "📰", titulo: "Feeds y Proyectos", flecha: true, onClick: () => { cerrarPop(); $("home-ideas")?.click(); } });
    addItem(box, { ico: "⚙", titulo: "Conectores MCP", flecha: true, onClick: () => { cerrarPop(); app()?.view?.("tools"); } });
  }

  /* ---------- Menú «Modelo» (estilo Antigravity Model picker) ---------- */
  async function seleccionarOCargarModelo(model) {
    cerrarPop();
    const A = app();
    if (!A?.state?.token) { avisar("Conecta Matick para seleccionar o cargar modelos."); return; }
    if (A.state.geminiMode) A.toggleGemini?.(false);
    const cargado = Array.isArray(model.loaded_instances) && model.loaded_instances.length > 0;
    A.selectModel?.(model.key);
    if (!cargado) {
      avisar("Cargando " + (model.name || model.key) + "…");
      try {
        await api("/v1/models/load", { model: model.key });
        await A.refreshModels?.();
        A.selectModel?.(model.key, false, true);
        avisar("Modelo cargado: " + (model.name || model.key));
      } catch (err) {
        avisar("No se pudo cargar el modelo: " + err.message);
      }
    }
    sincronizarBarras();
  }

  function construirMenuModelo(box) {
    const s = st();
    const modelos = (s.models || []).filter(m => m && m.chat_supported !== false && !m.borrador);
    box.append(el("div", "pro-pop-title", "Modelo"));

    // Opción Gemini API integrada limpiamente
    addItem(box, {
      ico: "✦",
      titulo: "Gemini API",
      sub: s.geminiMode ? (s.geminiModel || "Activo") : "Usar Gemini en la nube",
      tag: s.geminiMode ? "Activo" : "Nube",
      tagOk: Boolean(s.geminiMode),
      check: Boolean(s.geminiMode),
      onClick: () => {
        app()?.toggleGemini?.(!s.geminiMode);
        sincronizarBarras();
        cerrarPop();
      }
    });

    if (modelos.length) {
      box.append(el("div", "pro-pop-sep"));
      // Cargados primero
      const ordenados = [...modelos].sort((a, b) => {
        const ca = a.loaded_instances?.length ? 1 : 0;
        const cb = b.loaded_instances?.length ? 1 : 0;
        return cb - ca;
      });
      let numero = 0;
      for (const m of ordenados.slice(0, 12)) {
        numero++;
        const cargado = Array.isArray(m.loaded_instances) && m.loaded_instances.length > 0;
        const elegido = !s.geminiMode && s.selected === m.key;
        const nombre = m.name || m.key;
        const extra = [m.vision ? "Visión" : "", cargado ? "Cargado" : "Local"].filter(Boolean).join(" · ");
        addItem(box, {
          ico: cargado ? "●" : "○",
          titulo: nombre,
          sub: extra,
          tag: cargado ? "Listo" : null,
          tagOk: cargado,
          check: elegido,
          kbd: numero <= 9 ? numero : undefined,
          onClick: () => seleccionarOCargarModelo(m)
        });
      }
    } else {
      addItem(box, {
        ico: "◈", titulo: "Explorar o cargar modelos locales", sub: "Abre el centro de modelos GGUF",
        flecha: true,
        onClick: () => { cerrarPop(); app()?.view?.("models"); }
      });
    }

    box.append(el("div", "pro-pop-sep"));
    box.append(el("div", "pro-pop-title", "Rendimiento y motor"));
    const fila = el("div", "pro-inline-row");
    const delegar = (selector, etiqueta) => {
      const orig = document.querySelector(selector);
      const b = el("button", "pro-mini-pill", orig?.textContent?.trim() || etiqueta);
      b.type = "button";
      b.addEventListener("click", e => {
        e.stopPropagation();
        cerrarPop();
        const t = document.querySelector(selector);
        if (t) {
          t.click();
        } else {
          app()?.view?.("motors");
        }
      });
      fila.append(b);
    };
    delegar("#home-form .esf-boton, #chat-form .esf-boton", "Esfuerzo");
    delegar("#home-form .motor-boton, #chat-form .motor-boton", "Matick.cpp");
    delegar("#home-form .velocidad-boton, #chat-form .velocidad-boton", "⚡ Velocidad");
    box.append(fila);

    box.append(el("div", "pro-pop-sep"));
    addItem(box, {
      ico: "◈", titulo: "Administrar todos los modelos", flecha: true,
      onClick: () => { cerrarPop(); app()?.view?.("models"); }
    });
  }

  /* ---------- Menú «Herramientas / Opciones» (unifica Agentes, MCP, Habilidades, EGM, Objetivo, Razonamiento) ---------- */
  function construirMenuOpciones(box, esChat) {
    const s = st();
    box.append(el("div", "pro-pop-title", "Modos de razonamiento"));

    if (esChat) {
      addItem(box, {
        ico: "🌐", titulo: "Buscar en internet", sub: "Consulta internet en Chat rápido (solo lectura, sin herramientas del PC)",
        switchOn: Boolean(s.chatWebSearch),
        onClick: () => {
          $("chat-web-toggle")?.click();
          sincronizarBarras();
          construirMenuOpcionesReabrir(box, esChat);
        }
      });
      addItem(box, {
        ico: "⚡", titulo: "Modo Trabajo (herramientas completas)", sub: "Activa herramientas locales, habilidades, embeddings y modelo de decisión",
        switchOn: Boolean(s.reasoningMode),
        onClick: () => {
          $("reasoning-toggle")?.click();
          sincronizarBarras();
          construirMenuOpcionesReabrir(box, esChat);
        }
      });
    } else {
      addItem(box, {
        ico: "💡", titulo: "Pensar y Visión", sub: "Siempre activos en Trabajo",
        tag: "Activos", tagOk: true,
        onClick: () => avisar("Pensar y Visión permanecen activos en Trabajo.")
      });
    }

    addItem(box, {
      ico: "○", titulo: "Modo Objetivo", sub: "Ejecuta por ciclos hasta verificar la meta",
      switchOn: Boolean(s.objetivoMode),
      onClick: () => {
        document.querySelector(".obj-toggle-btn")?.click();
        sincronizarBarras();
        construirMenuOpcionesReabrir(box, esChat);
      }
    });

    addItem(box, {
      ico: "🐘", titulo: "Elefante y peces dorados", sub: "Razonamiento profundo + contexto compacto",
      switchOn: Boolean(s.egm),
      onClick: () => {
        document.querySelector(".egm-btn")?.click();
        sincronizarBarras();
        construirMenuOpcionesReabrir(box, esChat);
      }
    });

    box.append(el("div", "pro-pop-sep"));
    box.append(el("div", "pro-pop-title", "Agentes y capacidades"));

    const delegarClick = (idOrSel, fallbackMsg) => () => {
      cerrarPop();
      const target = idOrSel.startsWith("#") ? $(idOrSel.slice(1)) : document.querySelector(idOrSel);
      if (target) target.click();
      else if (fallbackMsg) avisar(fallbackMsg);
    };

    const agNombre = $("agent-btn")?.textContent?.trim() || "Enrutador";
    addItem(box, { ico: "🧭", titulo: "Agente / Enrutador", sub: agNombre, flecha: true, onClick: delegarClick("#agent-btn", "Agentes disponibles en Trabajo.") });
    addItem(box, { ico: "⚡", titulo: "Hermes Agent", sub: "Agente autónomo especializado", flecha: true, onClick: delegarClick("#hermes-agent-btn", "Abre Hermes desde la barra lateral.") });
    addItem(box, { ico: "🤖", titulo: "Sub-Agentes", sub: $("subagent-btn")?.textContent?.trim() || "Administrar sub-agentes", flecha: true, onClick: delegarClick("#subagent-btn", "Sub-Agentes disponibles en Trabajo.") });
    addItem(box, { ico: "⚙", titulo: "Herramientas locales", flecha: true, onClick: delegarClick("#home-tools-btn") });
    addItem(box, { ico: "⌘", titulo: "Servidores MCP", flecha: true, onClick: delegarClick("#home-mcp-btn") });
    addItem(box, { ico: "✦", titulo: "Habilidades", flecha: true, onClick: delegarClick("#home-skills-btn") });
    addItem(box, { ico: "💡", titulo: "Ideas listas para usar", flecha: true, onClick: delegarClick("#ideas-btn") });
  }

  function construirMenuOpcionesReabrir(box, esChat) {
    box.replaceChildren();
    construirMenuOpciones(box, esChat);
  }

  /* ---------- Menú «Permisos locales» (calcado al de Antigravity) ---------- */
  function construirMenuPermisos(box) {
    const sel = $("approval-mode");
    const actual = sel?.value || st().securitySettings?.approval_mode || "automatic";
    box.append(el("div", "pro-pop-title", "Modo"));
    PERMISOS.forEach((p, i) => {
      const item = addItem(box, {
        ico: p.ico,
        titulo: p.titulo,
        sub: p.desc,
        check: actual === p.val,
        kbd: i + 1,
        onClick: () => { cerrarPop(); fijarPermiso(p.val); }
      });
      if (p.val === "full") item.classList.add("pro-item-peligro");
    });
    box.append(el("div", "pro-pop-nota", "Shift+Tab en el cuadro de texto cambia de modo."));
  }

  function fijarPermiso(val) {
    const sel = $("approval-mode");
    if (sel && sel.value !== val) {
      sel.value = val;
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
    sincronizarBarras();
  }

  // Shift+Tab en el compositor recorre los modos (como Claude Code) y avisa cuál quedó.
  function ciclarPermiso() {
    const actual = $("approval-mode")?.value || st().securitySettings?.approval_mode || "automatic";
    const i = PERMISOS.findIndex(p => p.val === actual);
    const sig = PERMISOS[(i + 1) % PERMISOS.length];
    fijarPermiso(sig.val);
    avisar("Modo: " + sig.titulo + " — " + sig.desc);
  }

  /* ==========================================================================
     AUDIO REAL (Notas de voz + Modo Live continuo)
     Motor 1 (PC local): WinMM nativo del servidor (/v1/audio/grabar, /v1/audio/live)
       -> funciona SIEMPRE dentro de Matick Studio LM.exe (CefSharp) sin popup.
     Motor 2 (respaldo navegador/red): getUserMedia + WAV/WebM -> /v1/audio/transcribir.
     ========================================================================== */
  const audioState = {
    modo: "inactivo", // inactivo | nota | live
    dictado: false,
    motor: "windows", // windows | browser
    microfonos: [],
    micId: localStorage.getItem("matick-mic-id") || "",
    pollTimer: 0,
    liveSeq: 0,
    liveEsperandoIA: false,
    liveHablando: false,
    livePausado: false,
    liveAudioEl: null,
    // Respaldo navegador
    mediaStream: null,
    mediaRecorder: null,
    chunks: [],
    audioCtx: null,
    analyser: null,
    recInicio: 0,
    liveVadTimer: 0,
    liveVadVoz: false,
    liveVadSilencioMs: 0,
    docks: [],
  };

  async function consultarAudioEstado() {
    if (!st().token) return null;
    try {
      const info = await api("/v1/audio/estado");
      if (Array.isArray(info.microfonos)) {
        audioState.microfonos = info.microfonos;
        poblarSelectoresMic();
      }
      return info;
    } catch (error) {
      return { _error: String(error?.message || "Error al consultar el servicio de audio.") };
    }
  }

  function crearDockAudio(form) {
    const dock = el("div", "pro-audio-dock");
    dock.hidden = true;
    dock.setAttribute("role", "status");
    dock.setAttribute("aria-live", "polite");

    const status = el("div", "pro-audio-status");
    const dot = el("span", "pro-rec-dot");
    const label = el("span", null, "Listo");
    status.append(dot, label);

    const meter = el("div", "pro-meter");
    meter.setAttribute("aria-hidden", "true");
    const bars = [];
    for (let i = 0; i < 6; i++) {
      const b = el("span");
      meter.append(b);
      bars.push(b);
    }

    const transcript = el("span", "pro-audio-transcript", "");

    const micSel = el("select", "pro-mic-select");
    micSel.setAttribute("aria-label", "Micrófono");
    micSel.addEventListener("change", () => {
      audioState.micId = micSel.value;
      try { localStorage.setItem("matick-mic-id", micSel.value); } catch {}
      for (const d of audioState.docks) if (d.micSel !== micSel) d.micSel.value = micSel.value;
    });

    const actions = el("div", "pro-dock-actions");
    dock.append(status, meter, transcript, micSel, actions);

    const ta = form.querySelector("textarea");
    if (ta) form.insertBefore(dock, ta);
    else form.prepend(dock);

    const ref = { form, dock, dot, label, bars, transcript, micSel, actions };
    audioState.docks.push(ref);
    return ref;
  }

  function poblarSelectoresMic() {
    for (const d of audioState.docks) {
      const sel = d.micSel;
      const prev = audioState.micId || sel.value;
      sel.replaceChildren();
      const optDef = el("option", null, "Micrófono predeterminado");
      optDef.value = "";
      sel.append(optDef);
      for (const m of audioState.microfonos) {
        const o = el("option", null, m.nombre);
        o.value = String(m.id);
        sel.append(o);
      }
      if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
    }
  }

  function pintarNivel(rms) {
    const n = Math.min(1, Math.max(0, Number(rms) || 0) * 5.2);
    for (const d of audioState.docks) {
      d.bars.forEach((b, i) => {
        const factor = [0.55, 0.85, 1.0, 0.9, 0.7, 0.5][i] || 0.7;
        const h = Math.max(4, Math.round(4 + n * 14 * factor));
        b.style.height = h + "px";
      });
    }
  }

  function formatoTiempo(s) {
    const tot = Math.max(0, Math.floor(s || 0));
    return Math.floor(tot / 60) + ":" + String(tot % 60).padStart(2, "0");
  }

  function pintarDocks() {
    const modo = audioState.modo;
    for (const d of audioState.docks) {
      d.dock.hidden = modo === "inactivo";
      d.dock.classList.toggle("is-live", modo === "live");
      d.actions.replaceChildren();
      if (modo === "nota") {
        d.dot.className = "pro-rec-dot";
        const bCancel = el("button", "pro-dock-btn", "Cancelar");
        bCancel.type = "button";
        bCancel.addEventListener("click", cancelarNotaDeVoz);

        const bTrans = el("button", "pro-dock-btn", "Solo transcribir");
        bTrans.type = "button";
        bTrans.addEventListener("click", () => finalizarNotaDeVoz(false));

        const bSend = el("button", "pro-dock-btn primary", "Enviar audio");
        bSend.type = "button";
        bSend.addEventListener("click", () => finalizarNotaDeVoz(true));

        d.actions.append(bCancel, bTrans, bSend);
      } else if (modo === "live") {
        d.dot.className = "pro-rec-dot" + (audioState.livePausado ? " ok" : "");

        if (audioState.liveHablando) {
          const bInt = el("button", "pro-dock-btn primary", "Interrumpir");
          bInt.type = "button";
          bInt.addEventListener("click", interrumpirVozLive);
          d.actions.append(bInt);
        } else {
          const bYa = el("button", "pro-dock-btn", "Enviar ya");
          bYa.type = "button";
          bYa.addEventListener("click", enviarTurnoLiveAhora);
          d.actions.append(bYa);
        }

        const bMute = el("button", "pro-dock-btn", audioState.livePausado ? "Reanudar mic" : "Silenciar");
        bMute.type = "button";
        bMute.addEventListener("click", alternarPausaLive);

        const bStop = el("button", "pro-dock-btn danger", "Terminar Live");
        bStop.type = "button";
        bStop.addEventListener("click", detenerModoLive);

        d.actions.append(bMute, bStop);
      }
    }
    sincronizarBarras();
  }

  function setEstadoDock(texto, transcripcion) {
    for (const d of audioState.docks) {
      if (texto != null) d.label.textContent = texto;
      if (transcripcion != null) d.transcript.textContent = transcripcion;
    }
  }

  function textareaActiva() {
    const viewChat = $("view-chat");
    const enChat = viewChat && !viewChat.classList.contains("hidden");
    return enChat ? $("prompt") : $("home-prompt");
  }

  function formActivo() {
    const viewChat = $("view-chat");
    const enChat = viewChat && !viewChat.classList.contains("hidden");
    return enChat ? $("chat-form") : $("home-form");
  }

  function b64ABlobUrl(b64, mime = "audio/wav") {
    try {
      const bin = atob(b64);
      const arr = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
      return URL.createObjectURL(new Blob([arr], { type: mime }));
    } catch {
      return "";
    }
  }

  function limpiarStreamNavegador() {
    clearInterval(audioState.liveVadTimer);
    audioState.liveVadTimer = 0;
    try { audioState.mediaRecorder?.stop(); } catch {}
    audioState.mediaRecorder = null;
    try { audioState.mediaStream?.getTracks().forEach(t => t.stop()); } catch {}
    audioState.mediaStream = null;
    try { audioState.audioCtx?.close(); } catch {}
    audioState.audioCtx = null;
    audioState.analyser = null;
    audioState.chunks = [];
  }

  /* ---- Notas de voz ---- */
  async function iniciarNotaDeVoz(dictado = false) {
    if (!st().token) { avisar("Conecta Matick antes de grabar una nota de audio."); return; }
    if (audioState.modo === "nota") { await finalizarNotaDeVoz(!(dictado || audioState.dictado)); return; }
    if (audioState.modo === "live") { await detenerModoLive(); }
    audioState.dictado = Boolean(dictado);

    const info = await consultarAudioEstado();
    if (info?.captura_windows) {
      try {
        const disp = audioState.micId !== "" ? Number(audioState.micId) : null;
        await api("/v1/audio/grabar", { accion: "iniciar", dispositivo: disp, idioma: "es" });
        audioState.modo = "nota";
        audioState.motor = "windows";
        pintarDocks();
        setEstadoDock((audioState.dictado ? "Dictando " : "Grabando ") + "0:00", "Habla ahora…");
        clearInterval(audioState.pollTimer);
        audioState.pollTimer = setInterval(async () => {
          if (audioState.modo !== "nota") return;
          try {
            const g = await api("/v1/audio/grabacion");
            pintarNivel(g.nivel);
            setEstadoDock((audioState.dictado ? "Dictando " : "Grabando ") + formatoTiempo(g.duracion_s), g.error || "Habla ahora…");
            if (g.error) { avisar(g.error); cancelarNotaDeVoz(); }
          } catch {}
        }, 140);
        return;
      } catch (err) {
        avisar("Micrófono Windows no respondió, probando navegador: " + err.message);
      }
    }

    // Respaldo navegador (getUserMedia)
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
      const mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      audioState.mediaStream = stream;
      audioState.mediaRecorder = mr;
      audioState.chunks = [];
      audioState.recInicio = Date.now();
      mr.ondataavailable = e => { if (e.data && e.data.size > 0) audioState.chunks.push(e.data); };
      mr.start(200);
      const actx = new (window.AudioContext || window.webkitAudioContext)();
      const src = actx.createMediaStreamSource(stream);
      const an = actx.createAnalyser();
      an.fftSize = 256;
      src.connect(an);
      audioState.audioCtx = actx;
      audioState.analyser = an;
      const buf = new Uint8Array(an.fftSize);
      audioState.modo = "nota";
      audioState.motor = "browser";
      pintarDocks();
      setEstadoDock((audioState.dictado ? "Dictando " : "Grabando ") + "0:00", "Habla ahora…");
      clearInterval(audioState.pollTimer);
      audioState.pollTimer = setInterval(() => {
        if (audioState.modo !== "nota" || !audioState.analyser) return;
        audioState.analyser.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; sum += v * v; }
        pintarNivel(Math.sqrt(sum / buf.length));
        setEstadoDock((audioState.dictado ? "Dictando " : "Grabando ") + formatoTiempo((Date.now() - audioState.recInicio) / 1000), "Habla ahora…");
      }, 120);
    } catch (err) {
      audioState.dictado = false;
      avisar("No se pudo abrir el micrófono: " + (err?.message || "permiso denegado"));
    }
  }

  async function cancelarNotaDeVoz() {
    clearInterval(audioState.pollTimer);
    audioState.pollTimer = 0;
    if (audioState.motor === "windows") {
      api("/v1/audio/grabar", { accion: "cancelar" }).catch(() => {});
    } else {
      limpiarStreamNavegador();
    }
    audioState.modo = "inactivo";
    audioState.dictado = false;
    pintarNivel(0);
    pintarDocks();
  }

  async function finalizarNotaDeVoz(enviarDirecto) {
    if (audioState.modo !== "nota") return;
    clearInterval(audioState.pollTimer);
    audioState.pollTimer = 0;
    setEstadoDock("Transcribiendo…", "Procesando audio localmente con Whisper…");
    pintarNivel(0);
    try {
      let res;
      let blobUrl = "";
      if (audioState.motor === "windows") {
        res = await api("/v1/audio/grabar", { accion: "detener", guardar_adjunto: Boolean(enviarDirecto), incluir_audio: Boolean(enviarDirecto) });
        if (res.audio_b64) blobUrl = b64ABlobUrl(res.audio_b64, res.mime || "audio/wav");
      } else {
        const mr = audioState.mediaRecorder;
        const chunks = audioState.chunks;
        await new Promise(resolve => {
          if (!mr || mr.state === "inactive") { resolve(); return; }
          mr.onstop = resolve;
          mr.stop();
        });
        const mime = mr?.mimeType || "audio/webm";
        const blob = new Blob(chunks, { type: mime });
        blobUrl = URL.createObjectURL(blob);
        limpiarStreamNavegador();
        const r = await fetch("/v1/audio/transcribir", {
          method: "POST",
          headers: {
            Authorization: "Bearer " + st().token,
            "Content-Type": mime,
            "X-Audio-Mime": mime,
            "X-Nombre": encodeURIComponent("nota-de-voz-" + Math.floor(Date.now() / 1000) + ".webm"),
            "X-Idioma": "es",
            "X-Guardar-Adjunto": enviarDirecto ? "1" : "0",
          },
          body: blob,
        });
        res = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(res.error || "No se pudo transcribir el audio.");
      }

      const texto = String(res.texto || "").trim();
      audioState.modo = "inactivo";
      audioState.dictado = false;
      pintarDocks();

      if (!texto && !res.adjunto) {
        avisar("No se detectó voz clara en la grabación.");
        return;
      }

      if (enviarDirecto && res.adjunto) {
        const s = st();
        s.workAttachments.push({
          id: res.adjunto.id,
          name: res.adjunto.nombre || "nota-de-voz.wav",
          size: res.adjunto.tamano || 0,
          type: "audio/wav",
          tipo: "audio",
          previewUrl: blobUrl,
          subiendo: false,
        });
        app()?.renderWorkAttachments?.();
      }

      const ta = textareaActiva();
      if (ta) {
        ta.value = texto ? (ta.value.trim() ? ta.value.trim() + " " + texto : texto) : (ta.value || "🎙️ Nota de audio");
        ta.dispatchEvent(new Event("input", { bubbles: true }));
        ta.focus();
      }
      if (enviarDirecto) {
        formActivo()?.requestSubmit();
      } else {
        avisar("Audio transcrito (" + Math.round(res.ms || 0) + " ms).");
      }
    } catch (err) {
      audioState.modo = "inactivo";
      audioState.dictado = false;
      pintarDocks();
      avisar("Error al transcribir audio: " + err.message);
    }
  }

  /* ---- Modo Live continuo manos libres ---- */
  function detenerAudioSalidaLive() {
    if (audioState.liveAudioEl) {
      try { audioState.liveAudioEl.pause(); audioState.liveAudioEl.src = ""; } catch {}
      audioState.liveAudioEl = null;
    }
    try { window.speechSynthesis?.cancel(); } catch {}
    audioState.liveHablando = false;
  }

  async function hablarRespuestaLive(texto) {
    const limpio = String(texto || "")
      .replace(/```[\s\S]*?```/g, " código omitido ")
      .replace(/[#*_`>~]/g, " ")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 750);
    if (!limpio || audioState.modo !== "live") return;

    detenerAudioSalidaLive();
    audioState.liveHablando = true;
    // Pausamos la captura del mic mientras Matick habla para evitar eco
    if (audioState.motor === "windows") api("/v1/audio/live", { accion: "pausar" }).catch(() => {});
    pintarDocks();
    setEstadoDock("Hablando…", limpio.slice(0, 95) + (limpio.length > 95 ? "…" : ""));

    try {
      const vozPref = localStorage.getItem("matick-clare-voice") || "";
      const voz = vozPref.startsWith("neural:") ? vozPref.slice(7) : "";
      const resp = await fetch("/v1/voz", {
        method: "POST",
        headers: { Authorization: "Bearer " + st().token, "Content-Type": "application/json" },
        body: JSON.stringify({ texto: limpio, voz }),
      });
      if (!resp.ok) throw new Error("TTS HTTP " + resp.status);
      const blob = await resp.blob();
      if (audioState.modo !== "live") return;
      const url = URL.createObjectURL(blob);
      await new Promise(resolve => {
        const au = new Audio(url);
        audioState.liveAudioEl = au;
        const fin = () => {
          URL.revokeObjectURL(url);
          if (audioState.liveAudioEl === au) audioState.liveAudioEl = null;
          resolve();
        };
        au.onended = fin;
        au.onerror = fin;
        au.play().catch(fin);
      });
    } catch {
      // Mini-Clare conserva una sola voz, sin fallback secundario si /v1/voz no respondió
      if (audioState.modo === "live") {
        setEstadoDock("Live - voz no disponible", "Respuesta lista; voz Mini-Clare no disponible.");
      }
    } finally {
      audioState.liveHablando = false;
      if (audioState.modo === "live") {
        if (audioState.motor === "windows" && !audioState.livePausado) {
          await api("/v1/audio/live", { accion: "reanudar" }).catch(() => {});
        }
        pintarDocks();
        setEstadoDock(audioState.livePausado ? "Live en silencio" : "Live · Escuchando…", "Habla cuando quieras…");
      }
    }
  }

  async function interrumpirVozLive() {
    detenerAudioSalidaLive();
    if (app()?.busy) app().stopChat?.();
    if (audioState.modo === "live" && audioState.motor === "windows" && !audioState.livePausado) {
      await api("/v1/audio/live", { accion: "reanudar" }).catch(() => {});
    }
    pintarDocks();
    setEstadoDock("Live · Escuchando…", "Interrumpido; te escucho…");
  }

  async function enviarTurnoLiveAhora() {
    if (audioState.modo !== "live") return;
    if (audioState.motor === "windows") {
      await api("/v1/audio/live", { accion: "enviar_ya" }).catch(() => {});
    }
  }

  async function alternarPausaLive() {
    if (audioState.modo !== "live") return;
    audioState.livePausado = !audioState.livePausado;
    if (audioState.motor === "windows") {
      await api("/v1/audio/live", { accion: audioState.livePausado ? "pausar" : "reanudar" }).catch(() => {});
    }
    pintarDocks();
    setEstadoDock(audioState.livePausado ? "Live en silencio" : "Live · Escuchando…", audioState.livePausado ? "Micrófono pausado" : "Habla cuando quieras…");
  }

  function despacharTurnoLive(texto) {
    const limpio = String(texto || "").trim();
    if (!limpio || audioState.modo !== "live") return;
    audioState.liveEsperandoIA = true;
    if (audioState.motor === "windows") api("/v1/audio/live", { accion: "pausar" }).catch(() => {});
    setEstadoDock("Pensando…", "«" + limpio + "»");
    const ta = textareaActiva();
    if (ta) {
      ta.value = limpio;
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    }
    formActivo()?.requestSubmit();
  }

  window.addEventListener("matick:assistant-message", ev => {
    if (audioState.modo !== "live" || !audioState.liveEsperandoIA) return;
    audioState.liveEsperandoIA = false;
    const texto = ev.detail?.summary || ev.detail?.text || "";
    hablarRespuestaLive(texto);
  });

  window.addEventListener("matick:work-end", ev => {
    if (audioState.modo !== "live" || !audioState.liveEsperandoIA) return;
    if (ev.detail && ev.detail.ok === false) {
      audioState.liveEsperandoIA = false;
      if (audioState.motor === "windows" && !audioState.livePausado) {
        api("/v1/audio/live", { accion: "reanudar" }).catch(() => {});
      }
      setEstadoDock("Live · Escuchando…", "No hubo respuesta; intenta hablar de nuevo.");
    }
  });

  async function iniciarModoLive() {
    if (!st().token) { avisar("Conecta Matick antes de iniciar Modo Live."); return; }
    if (audioState.modo === "live") { await detenerModoLive(); return; }
    if (audioState.modo === "nota") { await cancelarNotaDeVoz(); }

    const info = await consultarAudioEstado();
    if (!info || info._error) {
      const detalle = info?._error ? " " + info._error : "";
      avisar("No pude consultar el servicio de audio de Matick." + detalle + " Revisa que Matick esté conectado y actualizado.");
      return;
    }
    if (info.stt_disponible === false) {
      avisar("No está disponible el motor local de transcripción (faster-whisper).");
      return;
    }

    if (info.captura_windows) {
      try {
        const disp = audioState.micId !== "" ? Number(audioState.micId) : null;
        const stInit = await api("/v1/audio/live", { accion: "iniciar", dispositivo: disp, idioma: "es" });
        audioState.modo = "live";
        audioState.motor = "windows";
        audioState.liveSeq = Number(stInit.live_seq || 0);
        audioState.livePausado = false;
        audioState.liveEsperandoIA = false;
        audioState.liveHablando = false;
        pintarDocks();
        setEstadoDock("Live · Escuchando…", "Habla con naturalidad; Matick responde por voz.");

        clearInterval(audioState.pollTimer);
        audioState.pollTimer = setInterval(async () => {
          if (audioState.modo !== "live") return;
          try {
            const g = await api("/v1/audio/grabacion?desde=" + audioState.liveSeq);
            pintarNivel(audioState.liveHablando ? 0.08 : g.nivel);
            if (!audioState.liveHablando && !audioState.liveEsperandoIA) {
              if (g.live_fase === "hablando") setEstadoDock("Live · Te escucho…", "Detectando voz…");
              else if (g.live_fase === "transcribiendo") setEstadoDock("Transcribiendo…", "Whisper local en CUDA…");
              else if (g.live_fase === "pausado") setEstadoDock("Live en silencio", "Micrófono pausado");
              else if (g.live_fase === "escuchando") setEstadoDock("Live · Escuchando…", "Habla cuando quieras…");
            }
            if (g.error) {
              setEstadoDock("Live · Aviso", g.error);
            }
            if (Array.isArray(g.turnos) && g.turnos.length) {
              const ultimo = g.turnos[g.turnos.length - 1];
              audioState.liveSeq = Math.max(audioState.liveSeq, Number(ultimo.seq || 0));
              if (!audioState.liveEsperandoIA && !audioState.liveHablando && ultimo.texto) {
                despacharTurnoLive(ultimo.texto);
              }
            }
          } catch {}
        }, 180);
        return;
      } catch (err) {
        avisar("No se pudo iniciar Modo Live con el micrófono local: " + err.message);
        return;
      }
    }

    avisar("No se detectó ningún micrófono local para Modo Live.");
  }

  async function detenerModoLive() {
    clearInterval(audioState.pollTimer);
    audioState.pollTimer = 0;
    detenerAudioSalidaLive();
    limpiarStreamNavegador();
    if (audioState.motor === "windows") {
      api("/v1/audio/live", { accion: "detener" }).catch(() => {});
    }
    audioState.modo = "inactivo";
    audioState.liveEsperandoIA = false;
    audioState.livePausado = false;
    pintarNivel(0);
    pintarDocks();
  }

  /* ---------- Construcción de las 2 barras compactas (Trabajo y Chat) ---------- */
  const barras = [];

  function crearBarra(form, sendBtn, esChat) {
    const host = esChat ? form.querySelector(".composer-bottom") : form.querySelector(".home-compose-actions");
    if (!host || host.querySelector(".pro-bar")) return null;

    crearDockAudio(form);

    const bar = el("div", "pro-bar");
    const left = el("div", "pro-left");
    const right = el("div", "pro-right");

    // 1. Botón ＋
    const btnMas = el("button", "pro-btn pro-icon-btn");
    btnMas.type = "button";
    btnMas.setAttribute("aria-label", "Agregar archivos, audio o herramientas");
    btnMas.setAttribute("aria-haspopup", "menu");
    btnMas.setAttribute("aria-expanded", "false");
    btnMas.title = "Adjuntar archivo/audio y accesos rápidos";
    btnMas.append(svg(ICONS.plus));
    btnMas.addEventListener("click", e => {
      e.stopPropagation();
      abrirPop(btnMas, "mas", construirMenuMas);
    });

    // 2. Selector de Modelo unificado (estilo Antigravity)
    const btnModelo = el("button", "pro-btn pro-model-btn");
    btnModelo.type = "button";
    btnModelo.setAttribute("aria-haspopup", "menu");
    btnModelo.setAttribute("aria-expanded", "false");
    btnModelo.title = "Elegir modelo, esfuerzo y motor";
    const modDot = el("span", "pro-dot off");
    const modLbl = el("span", "pro-lbl", "Modelo");
    btnModelo.append(modDot, modLbl, el("span", "pro-caret", "▾"));
    btnModelo.addEventListener("click", e => {
      e.stopPropagation();
      abrirPop(btnModelo, "modelo", construirMenuModelo);
    });

    // 3. Menú compacto de Herramientas / Opciones y botón directo Buscar web en Chat
    const btnOps = el("button", "pro-btn pro-tools-btn");
    btnOps.type = "button";
    btnOps.setAttribute("aria-haspopup", "menu");
    btnOps.setAttribute("aria-expanded", "false");
    btnOps.title = esChat ? "Opciones de Chat, búsqueda web, modos y herramientas" : "Agentes, MCP, Habilidades, Objetivo y Razonamiento";
    const opsBadge = el("span", "pro-badge");
    opsBadge.hidden = true;
    btnOps.append(svg(ICONS.gear), el("span", "pro-tools-lbl", esChat ? "Opciones" : "Herramientas"), opsBadge, el("span", "pro-caret", "▾"));
    btnOps.addEventListener("click", e => {
      e.stopPropagation();
      abrirPop(btnOps, "ops-" + (esChat ? "chat" : "home"), box => construirMenuOpciones(box, esChat));
    });

    let btnWeb = null;
    if (esChat) {
      btnWeb = el("button", "pro-btn pro-web-btn");
      btnWeb.type = "button";
      btnWeb.setAttribute("aria-pressed", String(Boolean(st().chatWebSearch)));
      btnWeb.title = "Buscar en internet desde Chat normal (solo lectura, rápido y seguro)";
      btnWeb.append(el("span", "pro-web-ico", "🌐"), el("span", "pro-web-lbl", "Web"));
      btnWeb.addEventListener("click", e => {
        e.stopPropagation();
        $("chat-web-toggle")?.click();
        sincronizarBarras();
      });
      left.append(btnMas, btnModelo, btnWeb, btnOps);
    } else {
      left.append(btnMas, btnModelo, btnOps);
    }

    // 4. Permisos locales (derecha)
    const btnPerm = el("button", "pro-btn pro-perm-btn");
    btnPerm.type = "button";
    btnPerm.setAttribute("aria-haspopup", "menu");
    btnPerm.setAttribute("aria-expanded", "false");
    btnPerm.title = "Modo de permisos (Shift+Tab en el cuadro de texto para cambiarlo)";
    const permLbl = el("span", "pro-perm-lbl", "Automático");
    btnPerm.append(svg(ICONS.shield), permLbl, el("span", "pro-caret", "▾"));
    btnPerm.addEventListener("click", e => {
      e.stopPropagation();
      abrirPop(btnPerm, "perm", construirMenuPermisos);
    });

    // 5. Micrófono (nota de audio)
    const btnMic = el("button", "pro-btn pro-icon-btn pro-mic-btn");
    btnMic.type = "button";
    btnMic.setAttribute("aria-label", "Grabar nota o dictar");
    btnMic.title = "Clic: grabar nota. Ctrl+Shift+M: dictar en el cuadro activo, sin enviar.";
    btnMic.append(svg(ICONS.mic));
    btnMic.addEventListener("click", e => {
      e.stopPropagation();
      iniciarNotaDeVoz();
    });

    // 6. Botón circular Modo Live
    const btnLive = el("button", "pro-btn pro-live-btn");
    btnLive.type = "button";
    btnLive.setAttribute("aria-label", "Modo Live por voz");
    btnLive.title = "Modo Live: conversación continua por voz";
    btnLive.append(svg(ICONS.live));
    btnLive.addEventListener("click", e => {
      e.stopPropagation();
      iniciarModoLive();
    });

    const esfuerzo = el("select", "pro-btn pro-esfuerzo");
    esfuerzo.setAttribute("aria-label", "Esfuerzo");
    esfuerzo.title = "Elegir esfuerzo local";
    esfuerzo.addEventListener("change", () => window.matickEsfuerzo?.opciones()?.fijar(esfuerzo.value));
    right.append(esfuerzo, btnPerm, btnMic, btnLive);
    if (sendBtn) right.append(sendBtn);

    bar.append(left, right);
    host.append(bar);

    const ref = { form, esChat, modDot, modLbl, esfuerzo, opsBadge, btnWeb, btnPerm, permLbl, btnMic, btnLive };
    barras.push(ref);
    return ref;
  }

  function textoModeloActual() {
    const s = st();
    if (s.geminiMode) {
      return { txt: "✦ " + (s.geminiModel || "Gemini").replace(/^gemini-/i, "Gemini "), dot: "gemini" };
    }
    const chipName = $("home-model-chip")?.querySelector(".model-name")?.textContent?.trim()
      || $("model-chip")?.querySelector(".model-name")?.textContent?.trim()
      || "";
    const cargado = (s.models || []).find(m => Array.isArray(m.loaded_instances) && m.loaded_instances.length && m.chat_supported !== false);
    if (cargado) {
      return { txt: chipName && chipName !== "Modelo sin cargar" ? chipName : (cargado.name || cargado.key), dot: "ok" };
    }
    if (chipName && chipName !== "Sin modelo seleccionado" && chipName !== "Modelo sin seleccionar") {
      return { txt: chipName, dot: chipName === "Modelo sin cargar" ? "off" : "warn" };
    }
    return { txt: "Modelo sin cargar", dot: "off" };
  }

  function sincronizarBarras() {
    const s = st();
    const mod = textoModeloActual();
    const control = window.matickEsfuerzo?.opciones?.();
    const permVal = $("approval-mode")?.value || s.securitySettings?.approval_mode || "automatic";
    const permObj = PERMISOS.find(p => p.val === permVal) || PERMISOS[2];

    let activos = 0;
    if (s.objetivoMode) activos++;
    if (s.egm) activos++;
    if (s.reasoningMode) activos++;
    if (window.matickAgentes?.activo?.()) activos++;

    for (const b of barras) {
      b.modLbl.textContent = mod.txt;
      if (control && !b.esfuerzo.options.length) {
        for (const nivel of [...control.niveles, "auto"]) {
          // Compacto: ícono + nivel («⚡ Instantánea»); «Esfuerzo» va en aria-label y title (a 900 px no cabía).
          const ico = (control.iconos && control.iconos[nivel]) || (nivel === "auto" ? "🤖" : "");
          b.esfuerzo.add(new Option((ico ? ico + " " : "") + control.nombres[nivel], nivel));
        }
      }
      b.esfuerzo.disabled = !control?.est || Boolean(s.geminiMode);
      if (control?.est) b.esfuerzo.value = control.est.nivel;
      b.modDot.className = "pro-dot " + mod.dot;
      b.permLbl.textContent = permObj.corto;
      if (b.btnWeb) {
        b.btnWeb.hidden = Boolean(s.workMode || s.reasoningMode);
        b.btnWeb.setAttribute("aria-pressed", String(Boolean(s.chatWebSearch)));
      }
      b.btnPerm.classList.toggle("is-full", permVal === "full");
      b.opsBadge.textContent = String(activos);
      b.opsBadge.hidden = activos === 0;
      b.btnMic.classList.toggle("is-recording", audioState.modo === "nota");
      b.btnLive.classList.toggle("is-live", audioState.modo === "live");
      b.btnLive.setAttribute("aria-pressed", String(audioState.modo === "live"));
    }
  }

  let inicioObserver = null;
  let compositorIniciado = false;

  function iniciar() {
    if (compositorIniciado) return;
    const homeForm = $("home-form");
    const chatForm = $("chat-form");
    const homeBar = homeForm && (homeForm.querySelector(".pro-bar") || crearBarra(homeForm, $("home-send"), false));
    const chatBar = chatForm && (chatForm.querySelector(".pro-bar") || crearBarra(chatForm, $("send-chat"), true));

    if (!homeBar && !chatBar) {
      if (!inicioObserver && document.body) {
        inicioObserver = new MutationObserver(() => {
          const homeHost = $("home-form")?.querySelector(".home-compose-actions");
          const chatHost = $("chat-form")?.querySelector(".composer-bottom");
          if ((homeHost && $("home-send")) || (chatHost && $("send-chat"))) {
            inicioObserver.disconnect();
            inicioObserver = null;
            iniciar();
          }
        });
        inicioObserver.observe(document.body, { childList: true, subtree: true });
      }
      return;
    }

    compositorIniciado = true;
    document.addEventListener("keydown", event => {
      if (event.key !== "Tab" || !event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
      const id = event.target?.id;
      if (id !== "prompt" && id !== "home-prompt") return;
      event.preventDefault();
      ciclarPermiso();
    });
    document.addEventListener("keydown", event => {
      if (event.code !== "KeyM" || !event.ctrlKey || !event.shiftKey || event.altKey || event.metaKey || event.repeat || event.isComposing) return;
      const target = event.target instanceof HTMLElement ? event.target : null;
      const esCompositor = target?.id === "prompt" || target?.id === "home-prompt";
      const esEditable = target?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target?.tagName || "");
      if (esEditable && !esCompositor) return;
      const dialogoAbierto = Array.from(document.querySelectorAll('dialog[open], [role="dialog"]'))
        .some(node => !node.hidden && node.getClientRects().length > 0);
      if (dialogoAbierto || !textareaActiva()) return;
      event.preventDefault();
      iniciarNotaDeVoz(true);
    });
    document.body.classList.add("matick-pro-ui");
    sincronizarBarras();

    // Observar cambios del chip de modelo y selector de permisos para mantenerse sincronizado sin polling pesado
    for (const id of ["home-model-chip", "model-chip"]) {
      const n = $(id);
      if (n) new MutationObserver(sincronizarBarras).observe(n, { childList: true, subtree: true, characterData: true, attributes: true });
    }
    $("approval-mode")?.addEventListener("change", sincronizarBarras);
    window.addEventListener("matick:chat-updated", sincronizarBarras);
    window.addEventListener("matick:esfuerzo", sincronizarBarras);
    setInterval(() => { if (!document.hidden) sincronizarBarras(); }, 2000);

    // Precargar micrófonos cuando haya sesión autenticada
    let intentos = 0;
    const tMic = setInterval(() => {
      if (st().token) {
        clearInterval(tMic);
        consultarAudioEstado();
      } else if (++intentos > 60) {
        clearInterval(tMic);
      }
    }, 500);
  }

  // Esperar un tick para que app.js y agentes.js terminen de montar controles dinámicos
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => setTimeout(iniciar, 60));
  } else {
    setTimeout(iniciar, 60);
  }

  window.matickAudioMode = () => audioState.modo;
  window.matickCompositorPro = {
    sincronizar: sincronizarBarras,
    grabarNota: iniciarNotaDeVoz,
    iniciarLive: iniciarModoLive,
    detenerLive: detenerModoLive,
    consultarAudio: consultarAudioEstado,
  };

})();
