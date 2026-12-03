/* Matick · Interfaz local conectada al motor de inferencia de Tal.
   Prepara conversaciones múltiples, modos de Tal, adjuntos de imagen/audio y puntos
   limpios de conexión (MatickEngineAdapter) para conectar Tal cuando Morlet lo pida. */

(() => {
  "use strict";

  const STORAGE_KEY = "matick-pc-conversaciones-v1";
  const THEME_KEY = "matick-pc-tema-v1";
  const PERFIL_KEY = "matick-perfil-compatibilidad-v1";
  let perfilCompatibilidad = localStorage.getItem(PERFIL_KEY) === "retro" ? "retro" : "pc";
  const MODO_LABELS = {
    neuronal: "Tal",
    chat: "Tal + Memoria + Visión",
    codigo: "Tal Code",
  };
  const UTF8_ENC = new TextEncoder();

  function contarTokensUtf8(txt) {
    if (!txt) return 0;
    return UTF8_ENC.encode(String(txt)).length;
  }

  function calcularContextoConv(conv) {
    if (!conv || !Array.isArray(conv.mensajes)) return 0;
    let total = 0;
    for (const m of conv.mensajes) {
      total += contarTokensUtf8(m.content || "");
    }
    return total;
  }

  function fmtNum(n) {
    return Number(n || 0).toLocaleString("es-MX");
  }

  /** Conector HTTP local hacia Matick.exe y su trabajador multi-acelerador (GPU / NPU / CPU). */
  const MatickEngineAdapter = {
    conectado: false,
    cargando: false,
    dispositivo: "",
    hardwareNombre: "",
    cargaMs: 0,
    contextoMaxTokens: 0,
    bukiActivo: false,
    ultimoTokS: null,
    ultimaMetrica: null,

    esRespaldoCpu(motor) {
      const dispositivo = motor?.dispositivo || this.dispositivo;
      const hardware = motor?.hardware_nombre || this.hardwareNombre;
      return dispositivo === "retro" && /respaldo compatible/i.test(hardware);
    },

    etiquetaDispositivo(motor) {
      const dispositivo = motor?.dispositivo || this.dispositivo;
      if (this.esRespaldoCpu(motor)) return "CPU (respaldo)";
      if (dispositivo === "retro") return "DirectML";
      return String(dispositivo || "").toUpperCase();
    },

    sincronizarVisualMotor(motor) {
      const m = motor || {};
      this.conectado = Boolean(m.cargado);
      this.dispositivo = m.dispositivo || "";
      this.hardwareNombre = m.hardware_nombre || "";
      this.cargaMs = Number(m.carga_ms || 0);
      this.contextoMaxTokens = this.conectado ? Number(m.contexto_max_tokens || 4096) : 0;
      this.bukiActivo = Boolean(this.conectado && m.buki_activo);
      if (!this.conectado) {
        this.ultimoTokS = null;
        this.ultimaMetrica = null;
      }

      document.querySelectorAll(".accel-btn").forEach(btn => {
        const dev = btn.dataset.accel || "";
        btn.classList.toggle("active", this.conectado && this.dispositivo === dev);
        btn.classList.remove("loading");
        btn.disabled = this.cargando;
      });
      actualizarPerfilCompatibilidad();
      document.querySelectorAll(".compat-profile-btn").forEach(btn => {
        btn.disabled = this.cargando;
        btn.classList.remove("loading");
      });

      const btnUnload = $("btn-descargar-motor");
      if (btnUnload) {
        btnUnload.hidden = !this.conectado;
        btnUnload.disabled = this.cargando;
      }

      const badge = $("tal-badge-motor");
      const sub = $("tal-profesor");
      const dot = $("side-motor-dot");
      const sideTit = $("side-motor-titulo");
      const sideSub = $("side-motor-sub");
      const resModal = $("sys-motor-resumen");

      if (this.conectado) {
        const respaldoCpu = this.esRespaldoCpu(m);
        const etiquetaCorta =
          this.dispositivo === "retro" ? (respaldoCpu ? "CPU · respaldo" : "DirectML") :
          this.dispositivo === "gpu" ? (this.hardwareNombre || "GPU") :
          this.dispositivo === "npu" ? (this.hardwareNombre || "NPU") :
          "CPU";
        if (badge) {
          badge.dataset.estado = "activo";
          badge.textContent = `Tal · ${etiquetaCorta}`;
        }
        if (sub) {
          sub.textContent = `Tal · ${fmtNum(m.parametros || 0)} parámetros · Activo en ${this.hardwareNombre} (${this.cargaMs} ms)`;
        }
        if (dot) dot.classList.add("online");
        if (sideTit) sideTit.textContent = `Tal en ${etiquetaCorta}`;
        if (sideSub) sideSub.textContent = `${m.parametros ? `${fmtNum(m.parametros)} params · ` : ""}${this.hardwareNombre}`;
        if (resModal) resModal.textContent = `Tal activo en ${this.hardwareNombre} (${this.cargaMs} ms · PID ${m.pid || "?"} · ctx máx ${fmtNum(this.contextoMaxTokens)})`;
      } else {
        if (badge) {
          badge.dataset.estado = this.cargando ? "cargando" : "esperando";
          badge.textContent = this.cargando ? "Cargando Tal…" : "Tal · Listo";
        }
        if (sub) {
          sub.textContent = perfilCompatibilidad === "retro"
            ? "Tal · Modo compatible · acelerador disponible o CPU"
            : "Tal · Perfil Automático o acelerador manual";
        }
        if (dot) dot.classList.remove("online");
        if (sideTit) sideTit.textContent = "Tal en espera";
        if (sideSub) sideSub.textContent = perfilCompatibilidad === "retro" ? "Pulsa Modo compatible" : "Elige perfil o acelerador";
        if (resModal) resModal.textContent = perfilCompatibilidad === "retro"
          ? "Tal · Modo compatible · DirectML o CPU disponible"
          : "Tal · Perfil Automático o acelerador manual";
      }

      actualizarPillMetricas();
    },

    async cargarAcelerador(disp) {
      if (this.cargando) return false;
      if (disp === "pc" || disp === "retro") {
        perfilCompatibilidad = disp;
      } else if (["gpu", "npu", "cpu"].includes(disp)) {
        perfilCompatibilidad = "pc";
      }
      try { localStorage.setItem(PERFIL_KEY, perfilCompatibilidad); } catch {}
      actualizarPerfilCompatibilidad();
      this.cargando = true;
      const btn = document.querySelector(`.accel-btn[data-accel="${disp}"]`) || document.querySelector(`.compat-profile-btn[data-perfil="${disp}"]`);
      document.querySelectorAll(".accel-btn,.compat-profile-btn").forEach(b => { b.disabled = true; });
      if (btn) btn.classList.add("loading");
      const badge = $("tal-badge-motor");
      if (badge) {
        badge.dataset.estado = "cargando";
        badge.textContent = `Cargando ${disp.toUpperCase()}…`;
      }
      const destino = disp === "pc" ? "el mejor acelerador disponible" : disp === "retro" ? "el modo compatible" : disp.toUpperCase();
      mostrarBannerInterfaz(`Cargando Tal en ${destino}…`);

      try {
        const res = await fetch("/api/motor/cargar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ dispositivo: disp }),
        });
        const d = await res.json();
        this.cargando = false;
        if (!res.ok || !d.ok) {
          this.sincronizarVisualMotor({ cargado: false });
          mostrarBannerInterfaz(`No pude cargar Tal en ${disp.toUpperCase()}: ${d.error || "error de motor"}`);
          return false;
        }
        this.sincronizarVisualMotor(d.motor);
        await actualizarTelemetriaSistema();
        const etiquetaDispositivo = this.etiquetaDispositivo(d.motor);
        const mensajeCarga = this.esRespaldoCpu(d.motor)
          ? `Tal quedó activo en CPU como respaldo compatible (${d.motor.carga_ms} ms).`
          : `Tal cargado en ${d.motor.hardware_nombre} (${etiquetaDispositivo}) en ${d.motor.carga_ms} ms.`;
        mostrarBannerInterfaz(mensajeCarga);
        return true;
      } catch (err) {
        this.cargando = false;
        this.sincronizarVisualMotor({ cargado: false });
        mostrarBannerInterfaz(`Error de conexión cargando ${disp.toUpperCase()}: ${err?.message || err}`);
        return false;
      }
    },

    async descargarMotor() {
      if (this.cargando) return;
      this.cargando = true;
      try {
        const res = await fetch("/api/motor/descargar", { method: "POST" });
        const d = await res.json();
        this.cargando = false;
        this.ultimoTokS = null;
        this.ultimaMetrica = null;
        this.sincronizarVisualMotor(d.motor || { cargado: false });
        await actualizarTelemetriaSistema();
        mostrarBannerInterfaz("Tal descargado. GPU, NPU y CPU quedaron libres hasta que elijas otro acelerador.");
      } catch {
        this.cargando = false;
        this.ultimoTokS = null;
        this.ultimaMetrica = null;
        this.sincronizarVisualMotor({ cargado: false });
      }
    },

    async enviarTurno({ modo, mensaje, imagenes, audioDataUrl, reintentoCarga = false }) {
      if (!this.conectado) {
        const cargado = await this.cargarAcelerador(perfilCompatibilidad);
        if (!cargado || !this.conectado) throw new Error("No pude cargar Tal con el perfil seleccionado. Revisa los ajustes del motor e inténtalo de nuevo.");
      }
      const res = await fetch("/api/motor/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          modo,
          mensaje,
          imagenes,
          audio_wav: audioDataUrl || "",
        }),
      });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (d.requiere_carga) this.sincronizarVisualMotor({ cargado: false });
        if (d.requiere_carga && !reintentoCarga) {
          const cargado = await this.cargarAcelerador(perfilCompatibilidad);
          if (cargado && this.conectado) return this.enviarTurno({ modo, mensaje, imagenes, audioDataUrl, reintentoCarga: true });
        }
        return {
          ok: false,
          meta: "MATICK · ERROR DE MOTOR",
          texto: d.error || "No pude completar la respuesta con Tal.",
          metricas: null,
          fuente: "",
          latenciaMs: 0,
        };
      }
      return {
        ok: true,
        meta: `TAL ${this.etiquetaDispositivo(d)} · ${d.hardware_nombre || this.hardwareNombre} · ${d.latencia_ms} ms`,
        texto: d.respuesta,
        graficas: Array.isArray(d.graficas)
          ? d.graficas.filter(g => typeof g === "string" && g.startsWith("data:image/png;base64,")).slice(0, 4)
          : [],
        metricas: d.metricas || null,
        fuente: d.fuente || "",
        latenciaMs: Number(d.latencia_ms || 0),
      };
    },
  };

  const estado = {
    conversaciones: [],
    activaId: null,
    modo: "neuronal",
    filtro: "",
    imagenesAdjuntas: [], // [{ nombre, dataUrl }]
    audioAdjunto: null,   // { nombre, dataUrl }
    sidebarAbierta: window.innerWidth > 960,
  };

  const $ = id => document.getElementById(id);

  function actualizarPerfilCompatibilidad() {
    document.querySelectorAll(".compat-profile-btn").forEach(btn => {
      const activo = btn.dataset.perfil === perfilCompatibilidad;
      btn.classList.toggle("active", activo);
      btn.setAttribute("aria-pressed", String(activo));
    });
    document.querySelectorAll(".accel-btn[data-accel]").forEach(btn => {
      btn.hidden = perfilCompatibilidad === "retro" && btn.dataset.accel !== "cpu";
    });
  }

  function crearConversacionInicial() {
    return {
      id: "conv-" + Date.now(),
      titulo: "Presentación de Matick",
      creadaEn: Date.now(),
      mensajes: [
        { role: "user", content: "Holaaa", t: Date.now() - 4000 },
        {
          role: "assistant",
          meta: "TAL FP32 · MATICK",
          content: "¡Qué onda, Morlet! Soy **Tal**, tu inteligencia artificial creada desde cero. Esta es la aplicación de **Matick** en tu PC.",
          t: Date.now() - 3000,
        },
        { role: "user", content: "¿Quién te creó?", t: Date.now() - 2000 },
        {
          role: "assistant",
          meta: "TAL · MODELO IA LISTO",
          content: "Morlet creó a **Tal** y a **Matick**. Usa **Automático** para elegir el mejor acelerador disponible o **Modo compatible** para usar una ruta más amplia.",
          t: Date.now() - 1000,
        },
      ],
    };
  }

  function cargarEstado() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
      if (raw && Array.isArray(raw.conversaciones) && raw.conversaciones.length) {
        estado.conversaciones = raw.conversaciones;
        estado.activaId = raw.activaId || raw.conversaciones[0].id;
      } else {
        const init = crearConversacionInicial();
        estado.conversaciones = [init];
        estado.activaId = init.id;
      }
    } catch {
      const init = crearConversacionInicial();
      estado.conversaciones = [init];
      estado.activaId = init.id;
    }
    const tema = localStorage.getItem(THEME_KEY) || "light";
    aplicarTema(tema);
  }

  function guardarEstado() {
    const guardar = convs => localStorage.setItem(STORAGE_KEY, JSON.stringify({
      activaId: estado.activaId,
      conversaciones: convs,
    }));
    try {
      guardar(estado.conversaciones.slice(0, 40));
    } catch {
      // Sin espacio: guardar el texto aunque se pierdan las gráficas antiguas.
      try {
        guardar(estado.conversaciones.slice(0, 40).map(c => Object.assign({}, c, {
          mensajes: (c.mensajes || []).map((m, i, arr) =>
            m.graficas && (c.id !== estado.activaId || i < arr.length - 6)
              ? Object.assign({}, m, { graficas: undefined })
              : m),
        })));
      } catch {}
    }
  }

  function aplicarTema(tema) {
    const oscuro = tema === "dark";
    document.body.dataset.theme = oscuro ? "dark" : "light";
    const btn = $("btn-tema");
    if (btn) btn.textContent = oscuro ? "☀" : "☾";
    try { localStorage.setItem(THEME_KEY, oscuro ? "dark" : "light"); } catch {}
  }

  function convActiva() {
    return estado.conversaciones.find(c => c.id === estado.activaId) || estado.conversaciones[0];
  }

  function sincronizarSidebar() {
    const app = $("matick-app");
    const ws = document.querySelector(".matick-workspace");
    const back = $("sidebar-backdrop");
    const toggle = $("btn-toggle-sidebar");
    if (!app) return;
    const esMovil = window.innerWidth <= 960;
    app.classList.toggle("sidebar-collapsed", !estado.sidebarAbierta);
    if (toggle) toggle.setAttribute("aria-expanded", String(estado.sidebarAbierta));
    if (ws) {
      if (esMovil && estado.sidebarAbierta) ws.setAttribute("inert", "");
      else ws.removeAttribute("inert");
    }
    if (back) {
      back.hidden = !(esMovil && estado.sidebarAbierta);
    }
  }

  /** Renderizado seguro de Markdown básico sin interpretar HTML arbitrario del usuario. */
  function renderizarCuerpoSeguro(contenedor, texto) {
    contenedor.replaceChildren();
    const partes = String(texto || "").split(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g);
    for (let i = 0; i < partes.length; i += 3) {
      const bloqueTexto = partes[i] || "";
      const lineas = bloqueTexto.split(/\r?\n/);
      let ul = null;
      for (const ln of lineas) {
        const trim = ln.trim();
        if (!trim) { ul = null; continue; }
        if (trim.startsWith("- ") || trim.startsWith("* ")) {
          if (!ul) { ul = document.createElement("ul"); contenedor.append(ul); }
          const li = document.createElement("li");
          agregarInlineSeguro(li, trim.slice(2));
          ul.append(li);
        } else {
          ul = null;
          const p = document.createElement("p");
          agregarInlineSeguro(p, ln);
          contenedor.append(p);
        }
      }
      if (i + 2 < partes.length) {
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = partes[i + 2].replace(/\n$/, "");
        pre.append(code);
        contenedor.append(pre);
      }
    }
  }

  function agregarInlineSeguro(el, txt) {
    const tokens = String(txt).split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    for (const tok of tokens) {
      if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
        const st = document.createElement("strong");
        st.textContent = tok.slice(2, -2);
        el.append(st);
      } else if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
        const cd = document.createElement("code");
        cd.textContent = tok.slice(1, -1);
        el.append(cd);
      } else if (tok) {
        el.append(document.createTextNode(tok));
      }
    }
  }

  function pintarListaChats() {
    const lista = $("lista-chats");
    if (!lista) return;
    lista.replaceChildren();
    const q = estado.filtro.trim().toLowerCase();
    const filtradas = estado.conversaciones.filter(c => !q || String(c.titulo || "").toLowerCase().includes(q));
    for (const c of filtradas) {
      const fila = document.createElement("div");
      fila.className = "chat-hist-item" + (c.id === estado.activaId ? " active" : "");
      fila.setAttribute("role", "listitem");

      const titulo = document.createElement("span");
      titulo.className = "chat-hist-title";
      titulo.textContent = c.titulo || "Nueva conversación";
      fila.append(titulo);

      fila.addEventListener("click", () => {
        estado.activaId = c.id;
        MatickEngineAdapter.ultimaMetrica = null;
        guardarEstado();
        pintarListaChats();
        pintarMensajes();
        if (window.innerWidth <= 960) {
          estado.sidebarAbierta = false;
          sincronizarSidebar();
        }
      });

      if (estado.conversaciones.length > 1) {
        const del = document.createElement("button");
        del.type = "button";
        del.className = "chat-hist-del";
        del.title = "Eliminar conversación";
        del.setAttribute("aria-label", "Eliminar conversación");
        del.textContent = "✕";
        del.addEventListener("click", ev => {
          ev.stopPropagation();
          estado.conversaciones = estado.conversaciones.filter(x => x.id !== c.id);
          if (estado.activaId === c.id && estado.conversaciones.length) {
            estado.activaId = estado.conversaciones[0].id;
          }
          MatickEngineAdapter.ultimaMetrica = null;
          guardarEstado();
          pintarListaChats();
          pintarMensajes();
        });
        fila.append(del);
      }
      lista.append(fila);
    }
  }

  function actualizarPillMetricas(ultimaMetrica) {
    const pill = $("pill-tok-ctx");
    if (!pill) return;
    const conv = convActiva();
    const ctxConv = calcularContextoConv(conv);

    if (ultimaMetrica && typeof ultimaMetrica === "object") {
      MatickEngineAdapter.ultimaMetrica = ultimaMetrica;
      if (ultimaMetrica.es_inferencia_neuronal && Number(ultimaMetrica.tok_s) > 0) {
        MatickEngineAdapter.ultimoTokS = Number(ultimaMetrica.tok_s);
      }
    }

    let refMetrica = ultimaMetrica !== undefined ? ultimaMetrica : MatickEngineAdapter.ultimaMetrica;
    if (!refMetrica && conv && Array.isArray(conv.mensajes)) {
      for (let i = conv.mensajes.length - 1; i >= 0; i--) {
        if (conv.mensajes[i]?.metricas) {
          refMetrica = conv.mensajes[i].metricas;
          break;
        }
      }
    }

    const tokS =
      (MatickEngineAdapter.ultimoTokS && MatickEngineAdapter.ultimoTokS > 0 ? MatickEngineAdapter.ultimoTokS : 0) ||
      (refMetrica?.es_inferencia_neuronal && Number(refMetrica.tok_s) > 0 ? Number(refMetrica.tok_s) : 0);

    const ctxUsado = ctxConv > 0 ? Math.max(ctxConv, Number(refMetrica?.contexto_usado_tokens || 0)) : 0;
    const ctxMax = MatickEngineAdapter.contextoMaxTokens || Number(refMetrica?.contexto_max_tokens || 0);

    const txtVel = tokS > 0 ? `⚡ ${fmtNum(tokS)} tok/s` : "⚡ — tok/s";
    const txtCtx = ctxMax > 0 ? `${fmtNum(ctxUsado)} / ${fmtNum(ctxMax)} ctx` : `${fmtNum(ctxConv)} ctx`;
    pill.textContent = `${txtVel} · ${txtCtx}`;

    if (refMetrica) {
      pill.title =
        `Último turno: ${fmtNum(refMetrica.tokens_entrada)} entrada · ${fmtNum(refMetrica.tokens_salida)} salida · ` +
        `prefill ${refMetrica.prefill_ms ?? 0} ms · decode ${refMetrica.decode_ms ?? 0} ms · ${refMetrica.unidad || "tokens UTF-8"}`;
    } else {
      pill.title = "Velocidad real de generación y tokens usados en contexto (tokens UTF-8)";
    }
  }

  function pintarMensajes() {
    const feed = $("tal-chat-feed");
    const conv = convActiva();
    if (!feed || !conv) return;
    feed.replaceChildren();

    if (!conv.mensajes.length) {
      const box = document.createElement("div");
      box.className = "tal-msg assistant";
      const h = document.createElement("div");
      h.className = "tal-msg-head";
      h.textContent = "MATICK · TAL";
      const b = document.createElement("div");
      b.className = "tal-msg-body";
      renderizarCuerpoSeguro(
        b,
        "¡Qué onda, Morlet! Soy **Tal** dentro de **Matick**. Elige **🎮 GPU**, **⚡ NPU** o **🧠 CPU** arriba cuando quieras cargarme con visión y audio."
      );
      box.append(h, b);
      feed.append(box);
      actualizarPillMetricas(null);
      return;
    }

    for (const m of conv.mensajes) {
      const box = document.createElement("div");
      box.className = "tal-msg " + (m.role === "user" ? "user" : "assistant");
      const head = document.createElement("div");
      head.className = "tal-msg-head";
      head.textContent = m.role === "user" ? "MORLET" : (m.meta || "TAL");
      const body = document.createElement("div");
      body.className = "tal-msg-body";
      if (m.role === "assistant") {
        renderizarCuerpoSeguro(body, m.content);
      } else {
        body.textContent = String(m.content || "");
      }
      box.append(head, body);

      if (m.role === "assistant" && Array.isArray(m.graficas) && m.graficas.length) {
        const cont = document.createElement("div");
        cont.className = "tal-msg-graficas";
        for (const src of m.graficas) {
          if (typeof src !== "string" || !src.startsWith("data:image/png;base64,")) continue;
          const img = document.createElement("img");
          img.className = "tal-msg-grafica";
          img.src = src;
          img.alt = "Gráfica generada por Tal";
          img.title = "Clic para abrir en grande";
          img.addEventListener("click", () => img.classList.toggle("ampliada"));
          cont.append(img);
        }
        box.append(cont);
      }

      if (m.role === "assistant" && m.metricas && typeof m.metricas === "object") {
        const mt = m.metricas;
        const metBar = document.createElement("div");
        metBar.className = "tal-msg-metrics";
        const spd = document.createElement("span");
        spd.className = "tal-msg-metric-speed";
        if (mt.es_inferencia_neuronal && Number(mt.tok_s) > 0) {
          spd.textContent = `⚡ ${fmtNum(mt.tok_s)} tok/s`;
        } else {
          spd.textContent = `⚙ ${mt.latencia_ms ?? mt.decode_ms ?? 0} ms`;
        }
        const ctxMostrar = mt.contexto_conv_tokens || mt.contexto_usado_tokens || 0;
        const ctxMax = mt.contexto_max_tokens || 4096;
        const det = document.createElement("span");
        det.textContent =
          `· ${fmtNum(mt.tokens_entrada)} entrada · ${fmtNum(mt.tokens_salida)} salida · ` +
          `${fmtNum(ctxMostrar)} / ${fmtNum(ctxMax)} ctx`;
        metBar.title =
          `Prefill: ${mt.prefill_ms ?? 0} ms · Decode: ${mt.decode_ms ?? 0} ms · ` +
          `${mt.unidad || "tokens UTF-8"}` + (mt.fuente ? ` · ${mt.fuente}` : "");
        metBar.append(spd, det);
        box.append(metBar);
      }

      if (Array.isArray(m.imagenes) && m.imagenes.length) {
        const atts = document.createElement("div");
        atts.className = "tal-msg-attachments";
        for (const im of m.imagenes) {
          const img = document.createElement("img");
          img.className = "tal-msg-thumb";
          img.src = im.dataUrl;
          img.alt = im.nombre || "Imagen adjunta";
          atts.append(img);
        }
        box.append(atts);
      }
      feed.append(box);
    }
    feed.scrollTop = feed.scrollHeight;
    actualizarPillMetricas();
  }

  function pintarAdjuntos() {
    const strip = $("tal-preview-strip");
    const status = $("tal-imagenes-estado");
    if (!strip || !status) return;
    strip.replaceChildren();

    const hayAlgo = estado.imagenesAdjuntas.length > 0 || Boolean(estado.audioAdjunto);
    strip.hidden = !hayAlgo;

    if (!hayAlgo) {
      status.textContent = "Sin imágenes adjuntas.";
      return;
    }

    const partesEstado = [];
    if (estado.imagenesAdjuntas.length) {
      partesEstado.push(`${estado.imagenesAdjuntas.length} imagen(es)`);
    }
    if (estado.audioAdjunto) {
      partesEstado.push(`WAV: ${estado.audioAdjunto.nombre}`);
    }
    status.textContent = partesEstado.join(" · ");

    estado.imagenesAdjuntas.forEach((im, idx) => {
      const chip = document.createElement("div");
      chip.className = "preview-chip";
      const thumb = document.createElement("img");
      thumb.src = im.dataUrl;
      thumb.alt = im.nombre;
      const lbl = document.createElement("span");
      lbl.textContent = im.nombre;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.textContent = "✕";
      rm.title = "Quitar imagen";
      rm.addEventListener("click", () => {
        estado.imagenesAdjuntas.splice(idx, 1);
        pintarAdjuntos();
      });
      chip.append(thumb, lbl, rm);
      strip.append(chip);
    });

    if (estado.audioAdjunto) {
      const chip = document.createElement("div");
      chip.className = "preview-chip";
      const lbl = document.createElement("span");
      lbl.textContent = `🎧 ${estado.audioAdjunto.nombre}`;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.textContent = "✕";
      rm.title = "Quitar audio";
      rm.addEventListener("click", () => {
        estado.audioAdjunto = null;
        pintarAdjuntos();
      });
      chip.append(lbl, rm);
      strip.append(chip);
    }
  }

  function seleccionarModo(modo) {
    estado.modo = modo;
    document.querySelectorAll(".tal-mode-tab").forEach(tab => {
      const activo = tab.dataset.modo === modo;
      tab.classList.toggle("active", activo);
      tab.setAttribute("aria-selected", String(activo));
    });
    document.querySelectorAll(".side-nav-btn").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.espacio === modo);
    });
  }

  function mostrarBannerInterfaz(texto) {
    const box = $("tal-progress-box");
    const span = $("tal-progress-text");
    if (!box || !span) return;
    span.textContent = texto;
    box.hidden = false;
  }

  function abrirModalMotor() {
    actualizarTelemetriaSistema();
    const modal = $("modal-motor");
    if (modal && !modal.open) modal.showModal();
  }

  async function actualizarTelemetriaSistema() {
    const pill = $("pill-hw");
    const box = $("sys-telemetria-txt");
    const modBox = $("sys-modelo-txt");
    const chk = $("chk-auto-eficiencia");
    try {
      const res = await fetch("/api/sistema/estado", { cache: "no-store" });
      if (!res.ok) return;
      const d = await res.json();
      if (chk && typeof d.auto_eficiencia_minimizar === "boolean") {
        chk.checked = d.auto_eficiencia_minimizar;
      }
      document.querySelectorAll(".win11-mode").forEach(b => {
        b.classList.toggle("active", b.dataset.win11 === d.modo_energia_win11);
      });
      if (d.motor_activo) {
        MatickEngineAdapter.sincronizarVisualMotor(d.motor_activo);
      }
      if (modBox && d.modelo_ia) {
        const mi = d.modelo_ia;
        const fmt = f => (f && f.existe ? `${f.nombre} (${f.mb} MB · ${f.gguf_valido ? `GGUF v${f.version}, ${f.tensores} tensores` : "inválido"})` : `${f?.nombre || "?"} (faltante)`);
        modBox.textContent = `${fmt(mi.texto)} | ${fmt(mi.vision)} | ${fmt(mi.audio)} · Total ${mi.total_mb} MB`;
      }
      if (pill) {
        const ecoTxt = d.eco_qos_activo ? "EcoQoS ON" : "Rendimiento";
        pill.textContent = `🚀 ${d.dram_cache_kb} KB DRAM · ${d.nucleos_logicos} núcleos · ${d.arranque_ms} ms (${ecoTxt})`;
      }
      if (box) {
        box.textContent =
          `PID ${d.pid} (principal) · Win11 ${d.modo_energia_win11} (EcoQoS=${d.eco_qos_activo ? "Activo" : "Desactivado"}, Prioridad=${d.prioridad}) · ` +
          `${d.nucleos_logicos} núcleos · DRAM proceso ${d.dram_proceso_mb} MB (${d.dram_disponible_gb}/${d.dram_total_gb} GB libres) · ` +
          `Caché NVMe→DRAM ${d.dram_cache_recursos} archivos (${d.precarga_nvme_ms} ms)`;
      }
    } catch {
      if (pill) pill.textContent = "🚀 Vista de navegador · Ejecuta Matick.exe";
    }
  }

  async function cambiarModoWin11(modo, autoMin) {
    try {
      const payload = {};
      if (modo) payload.modo = modo;
      if (typeof autoMin === "boolean") payload.auto_eficiencia_minimizar = autoMin;
      const res = await fetch("/api/sistema/modo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) return;
      const d = await res.json();
      await actualizarTelemetriaSistema();
      if (d.modo_energia_win11 === "pausado") {
        mostrarBannerInterfaz("Matick entró en modo Pausado. Pulsa ⚡ Rendimiento para reanudar.");
      } else if (d.modo_energia_win11 === "eficiencia") {
        mostrarBannerInterfaz("Modo Eficiencia activado.");
      } else if (modo) {
        mostrarBannerInterfaz("Modo Rendimiento activo.");
      }
    } catch {}
  }

  function cerrarModalMotor() {
    const modal = $("modal-motor");
    if (modal?.open) modal.close();
  }

  let lessonTraining = false;
  let lessonOpening = null;
  let lessonLastTrainedQuestion = "";
  let lessonItems = [];
  let lessonBatchItems = [];
  let lessonBatchIssues = [];
  let lessonBatchCompletados = 0;
  let lessonBatchTotalAnterior = 0;
  let longTrainingTimer = null;
  let longTrainingId = "";
  let longTrainingStartKey = "";
  let longTrainingBaseline = null;
  let longTrainingRates = [];
  const utf8Length = value => new TextEncoder().encode(String(value || "")).length;
  function contarTokensContextoLeccion(pregunta, respuesta) {
    return 1 + utf8Length(`Pregunta: ${String(pregunta || "").trim()}\nTal: `) + utf8Length(String(respuesta || "").trim());
  }
  function limiteContextoLeccion() {
    return Math.max(1, Math.min(4096, Number(MatickEngineAdapter.contextoMaxTokens) || 4096));
  }
  function estadoImportacionLote() {
    const grupos = new Map();
    lessonBatchItems.forEach(item => {
      if (!item.conflicto) return;
      const grupo = grupos.get(item.conflicto) || [];
      grupo.push(item);
      grupos.set(item.conflicto, grupo);
    });
    const sinElegir = [...grupos.values()].filter(grupo => !grupo.some(item => item.valido)).length;
    const total = lessonBatchItems.filter(item => !item.omitida).length;
    const aceptados = lessonBatchItems.filter(item => item.valido).length;
    const observaciones = lessonBatchIssues.length + sinElegir;
    return { total, aceptados, observaciones, listo: total > 0 && aceptados === total && observaciones === 0 };
  }
  function pintarConteosLeccion() {
    [["lesson-question", "lesson-question-count"], ["lesson-answer", "lesson-answer-count"]].forEach(([input, count]) => {
      const remaining = Math.max(0, 240 - utf8Length($(input)?.value));
      $(count).textContent = `${remaining} bytes disponibles`;
      $(count).dataset.invalid = String(utf8Length($(input)?.value) > 240);
    });
    const contexto = $("lesson-context-count");
    if (contexto) {
      const tokens = contarTokensContextoLeccion($("lesson-question")?.value, $("lesson-answer")?.value);
      const limite = limiteContextoLeccion();
      contexto.textContent = `Entrenamiento: ${fmtNum(tokens)} de ${fmtNum(limite)} tokens de contexto.`;
      contexto.dataset.invalid = String(tokens > limite);
    }
  }
  function bloquearLeccion(bloqueado) {
    ["lesson-question", "lesson-answer", "lesson-example", "lesson-preview-before", "lesson-train", "lesson-batch-file"].forEach(id => { const el = $(id); if (el) el.disabled = bloqueado; });
    const lote = estadoImportacionLote();
    if ($("lesson-batch-train")) $("lesson-batch-train").disabled = bloqueado || lessonTraining
      || !lote.listo || !MatickEngineAdapter.conectado
      || (lessonBatchTotalAnterior > 0 && lessonBatchCompletados === lessonBatchTotalAnterior);
    if ($("lesson-test")) $("lesson-test").disabled = bloqueado || !lessonLastTrainedQuestion;
    document.querySelectorAll(".lesson-pick, .lesson-state-toggle").forEach(el => { el.disabled = bloqueado; });
  }
  function pintarBibliotecaLecciones() {
    const list = $("lesson-list");
    if (!list) return;
    const filtro = String($("lesson-search")?.value || "").trim().toLocaleLowerCase("es-MX");
    list.replaceChildren();
    const visibles = lessonItems.filter(item => `${item.pregunta || ""} ${item.respuesta || ""}`.toLocaleLowerCase("es-MX").includes(filtro));
    visibles.forEach((lesson, index) => {
      const retirada = Boolean(lesson.retirada);
      const row = document.createElement("div"); row.className = "lesson-row"; row.setAttribute("role", "listitem");
      const pick = document.createElement("button"); pick.type = "button"; pick.className = "lesson-pick";
      pick.textContent = String(lesson.pregunta || ""); pick.setAttribute("aria-label", `Editar lección ${index + 1}: ${pick.textContent}`);
      const answer = document.createElement("span"); answer.className = "lesson-row-answer"; answer.textContent = String(lesson.respuesta || "");
      const edit = document.createElement("span"); edit.className = "lesson-row-edit"; edit.textContent = "Editar";
      const status = document.createElement("small"); status.className = "lesson-status";
      status.dataset.retirada = String(retirada);
      status.textContent = retirada ? "Retirada de futuros entrenamientos" : "Incluida en futuros entrenamientos";
      pick.append(answer, edit, status);
      pick.addEventListener("click", () => { cambiarModoLeccion("simple"); $("lesson-question").value = String(lesson.pregunta || ""); $("lesson-answer").value = String(lesson.respuesta || ""); pintarConteosLeccion(); $("lesson-question").focus(); });
      const toggle = document.createElement("button"); toggle.type = "button"; toggle.className = "ghost tal-btn-sm lesson-state-toggle";
      toggle.textContent = retirada ? "Reactivar" : "Retirar";
      toggle.setAttribute("aria-label", `${retirada ? "Reactivar para" : "Retirar de"} futuros entrenamientos: ${String(lesson.pregunta || "")}`);
      toggle.addEventListener("click", () => cambiarEstadoFuturoLeccion(lesson));
      row.append(pick, toggle); list.append(row);
    });
    if (!visibles.length) list.textContent = lessonItems.length ? "No encontré lecciones con ese texto." : "Aún no hay lecciones guardadas.";
  }
  async function cargarLecciones() {

    const list = $("lesson-list");
    if (!list) return;
    list.textContent = "Cargando lecciones…";
    try {
      const res = await fetch("/api/motor/lecciones", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ accion: "listar" }) });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "No se pudo cargar la biblioteca.");
      lessonItems = Array.isArray(data.lecciones) ? data.lecciones : [];
      pintarBibliotecaLecciones();
    } catch (err) { list.textContent = err?.message || "No pude cargar la biblioteca."; throw err; }
  }

  async function cambiarEstadoFuturoLeccion(lesson) {
    const retirar = !Boolean(lesson.retirada);
    const accion = retirar ? "retirar" : "reactivar";
    const boton = [...document.querySelectorAll(".lesson-state-toggle")].find(el => el.getAttribute("aria-label")?.endsWith(String(lesson.pregunta || "")));
    if (boton) boton.disabled = true;
    try {
      const res = await fetch("/api/motor/lecciones", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accion, id: lesson.id })
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "No pude cambiar el estado de la lección.");
      if (retirar) {
        const incluidos = Array.isArray(data.versiones_anteriores) ? data.versiones_anteriores.length : 0;
        const sinDetalle = Array.isArray(data.versiones_anteriores_sin_detalle_por_leccion)
          ? data.versiones_anteriores_sin_detalle_por_leccion.length : 0;
        const noLegibles = Array.isArray(data.manifiestos_no_legibles) ? data.manifiestos_no_legibles.length : 0;
        $("lesson-feedback").textContent = `Retirada de futuros entrenamientos. ${incluidos} trabajo(s) anterior(es) identificados${sinDetalle ? `; ${sinDetalle} antiguos no guardaron detalle por lección` : ""}${noLegibles ? `; no pude revisar ${noLegibles} historial(es) antiguo(s)` : ""}. La lección guardada todavía puede responder en el chat.`;
      } else {
        $("lesson-feedback").textContent = "Lección reactivada para futuros entrenamientos.";
      }
      await cargarLecciones();
    } catch (err) {
      $("lesson-feedback").textContent = err?.message || "No pude cambiar el estado de la lección.";
      if (boton) boton.disabled = false;
    }
  }

  function establecerEstadoRespaldo(texto, error = false) {
    const estado = $("lesson-backup-status");
    if (!estado) return;
    estado.textContent = texto;
    estado.dataset.error = error ? "true" : "false";
  }
  async function descargarRespaldoLecciones() {
    const boton = $("lesson-backup-export");
    if (!boton) return;
    boton.disabled = true;
    establecerEstadoRespaldo("Preparando una copia segura de tus lecciones…");
    try {
      const res = await fetch("/api/motor/lecciones/respaldo/crear", { method: "POST", cache: "no-store" });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.error || "No se pudo crear la copia.");
      }
      const archivo = await res.blob();
      if (!archivo.size || archivo.size > 512 * 1024 * 1024) throw new Error("La copia está vacía o supera el tamaño permitido.");
      const url = URL.createObjectURL(archivo);
      const enlace = document.createElement("a");
      enlace.href = url;
      enlace.download = `Tal-lecciones-${new Date().toISOString().replace(/[:.]/g, "-")}.talbackup`;
      enlace.hidden = true;
      document.body.append(enlace);
      enlace.click();
      enlace.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      establecerEstadoRespaldo("Descarga iniciada. Guarda la copia en un lugar que recuerdes.");
    } catch (err) {
      establecerEstadoRespaldo(err?.message || "No pude crear la copia. Inténtalo otra vez.", true);
    } finally {
      boton.disabled = false;
    }
  }
  async function restaurarRespaldoLecciones() {
    const boton = $("lesson-backup-restore"), entrada = $("lesson-backup-file");
    const archivo = entrada?.files?.[0];
    if (!boton || !archivo) return;
    if (archivo.size <= 0 || archivo.size > 512 * 1024 * 1024) {
      establecerEstadoRespaldo("Elige una copia válida de hasta 512 MB.", true);
      return;
    }
    const restaurar = window.confirm("Se agregarán las lecciones que falten y se conservarán las actuales. ¿Quieres continuar?");
    if (!restaurar) return;
    boton.disabled = true;
    $("lesson-backup-pick").disabled = true;
    $("lesson-backup-export").disabled = true;
    establecerEstadoRespaldo("Revisando y recuperando la copia…");
    try {
      const res = await fetch("/api/motor/lecciones/respaldo/restaurar", {
        method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/vnd.matick.talbackup" },
        body: archivo,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) throw new Error(data.error || "No se pudo restaurar la copia.");
      await cargarLecciones();
      const total = Number(data.lecciones_restauradas || data.lecciones_agregadas || data.restauradas || 0);
      establecerEstadoRespaldo(total
        ? `Listo. Se recuperaron ${fmtNum(total)} lecciones; las actuales se conservaron.`
        : "Listo. No había lecciones nuevas por recuperar; se conservaron las actuales.");
      if (data.aviso_bitacora) establecerEstadoRespaldo("Lecciones recuperadas. El registro de actividad se actualizará al volver a abrir el taller.");
      entrada.value = "";
    } catch (err) {
      establecerEstadoRespaldo(err?.message || "No pude restaurar la copia. Tus lecciones actuales siguen guardadas.", true);
    } finally {
      boton.disabled = !entrada?.files?.[0];
      $("lesson-backup-pick").disabled = false;
      $("lesson-backup-export").disabled = false;
    }
  }
  function seleccionarRespaldoLecciones(archivo) {
    const boton = $("lesson-backup-restore");
    if (!archivo) {
      if (boton) boton.disabled = true;
      establecerEstadoRespaldo("");
      return;
    }
    const valido = archivo.name.toLowerCase().endsWith(".talbackup") && archivo.size > 0 && archivo.size <= 512 * 1024 * 1024;
    if (boton) boton.disabled = !valido;
    establecerEstadoRespaldo(valido
      ? `Copia seleccionada (${(archivo.size / (1024 * 1024)).toFixed(1)} MB). Pulsa “Restaurar lecciones” para continuar.`
      : "Elige un archivo .talbackup de hasta 512 MB.", !valido);
  }
  function cambiarModoLeccion(modo) {
    const ejemplos = modo === "ejemplos";
    $("lesson-panel-single").hidden = ejemplos;
    $("lesson-panel-examples").hidden = !ejemplos;
    $("lesson-single-actions").hidden = ejemplos;
    $("lesson-mode-single").classList.toggle("active", !ejemplos);
    $("lesson-mode-examples").classList.toggle("active", ejemplos);
    $("lesson-mode-single").setAttribute("aria-selected", String(!ejemplos));
    $("lesson-mode-examples").setAttribute("aria-selected", String(ejemplos));
    $("lesson-mode-single").tabIndex = ejemplos ? -1 : 0;
    $("lesson-mode-examples").tabIndex = ejemplos ? 0 : -1;
  }
  function contenerFocoModalEnsenanza(e) {
    if (e.key !== "Tab") return;
    const modal = $("modal-ensenar");
    if (!modal?.open) return;
    const candidatos = modal.querySelectorAll("a[href], button, input, select, textarea, [tabindex]");
    const alcanzables = [...candidatos].filter(el =>
      el.tabIndex >= 0 && !el.matches(":disabled") && !el.closest("[hidden], [aria-hidden='true']")
      && getComputedStyle(el).visibility !== "hidden" && el.getClientRects().length > 0
    );
    if (!alcanzables.length) return;
    const primero = alcanzables[0], ultimo = alcanzables[alcanzables.length - 1];
    if (!modal.contains(document.activeElement)) {
      e.preventDefault();
      (e.shiftKey ? ultimo : primero).focus();
    } else if (e.shiftKey && document.activeElement === primero) {
      e.preventDefault();
      ultimo.focus();
    } else if (!e.shiftKey && document.activeElement === ultimo) {
      e.preventDefault();
      primero.focus();
    }
  }
  function leerCsvLecciones(texto) {
    const filas = []; let fila = [], campo = "", citado = false;
    for (let i = 0; i < texto.length; i++) {
      const c = texto[i];
      if (c === '"') {
        if (citado && texto[i + 1] === '"') { campo += '"'; i++; }
        else citado = !citado;
      } else if (c === "," && !citado) { fila.push(campo); campo = ""; }
      else if ((c === "\n" || c === "\r") && !citado) {
        if (c === "\r" && texto[i + 1] === "\n") i++;
        fila.push(campo); if (fila.some(x => String(x).trim())) filas.push(fila); fila = []; campo = "";
      } else campo += c;
    }
    if (citado) throw new Error("El CSV tiene comillas sin cerrar. Revisa el archivo y vuelve a importarlo.");
    fila.push(campo); if (fila.some(x => String(x).trim())) filas.push(fila);
    if (filas.length < 2) throw new Error("El CSV necesita encabezados y al menos un ejemplo.");
    const canon = valor => String(valor || "").trim().toLocaleLowerCase("es-MX").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    const cabeceras = filas[0].map(canon), qi = cabeceras.indexOf("pregunta"), ai = cabeceras.indexOf("respuesta");
    if (qi < 0 || ai < 0) throw new Error("Incluye columnas llamadas pregunta y respuesta en la primera fila.");
    return filas.slice(1).map((r, i) => ({ fila: i + 2, pregunta: String(r[qi] || "").trim(), respuesta: String(r[ai] || "").trim() }));
  }
  function normalizarImportacion(items) {
    const issues = [], validos = [], primeras = new Map(), respuestasVistas = new Map();
    if (!Array.isArray(items)) throw new Error("El JSON debe ser una lista de ejemplos.");
    if (items.length > 100) throw new Error("El archivo tiene más de 100 ejemplos. Divide la lista para revisarla en partes.");
    items.forEach((raw, i) => {
      const fila = raw?.fila || i + 1;
      const item = { fila, pregunta: String(raw?.pregunta ?? "").trim(), respuesta: String(raw?.respuesta ?? "").trim(), valido: true, omitida: false };
      const razones = [];
      if (!item.pregunta || !item.respuesta) razones.push("falta pregunta o respuesta");
      if (utf8Length(item.pregunta) > 240 || utf8Length(item.respuesta) > 240) razones.push("supera 240 bytes en un campo");
      const key = item.pregunta.normalize("NFKC").toLocaleLowerCase("es-MX").replace(/[¿¡!?.,;:]+/g, " ").trim().split(/\s+/).filter(Boolean).join(" ");
      const respuestaKey = item.respuesta.normalize("NFKC");
      if (key) {
        const respuestas = respuestasVistas.get(key) || new Map();
        if (respuestas.has(respuestaKey)) {
          razones.push(`duplicado del ejemplo ${respuestas.get(respuestaKey).fila}`);
        } else {
          respuestas.set(respuestaKey, item);
          respuestasVistas.set(key, respuestas);
          const previo = primeras.get(key);
          if (previo) {
            const conflicto = previo.conflicto || key;
            previo.conflicto = conflicto;
            previo.valido = false;
            item.conflicto = conflicto;
            item.valido = false;
          } else primeras.set(key, item);
        }
      }
      if (razones.length) { item.valido = false; issues.push(`Fila ${fila}: ${razones.join("; ")}.`); }
      validos.push(item);
    });
    return { items: validos, issues };
  }
  function pintarImportacion() {
    const summary = $("lesson-batch-summary"), errors = $("lesson-batch-errors"), preview = $("lesson-batch-preview");
    if (!summary || !errors || !preview) return;
    errors.replaceChildren(); preview.replaceChildren();
    const estadoLote = estadoImportacionLote();
    const { total, aceptados, observaciones } = estadoLote;
    summary.textContent = lessonBatchTotalAnterior && lessonBatchCompletados === lessonBatchTotalAnterior
      ? `Tal guardó ${lessonBatchCompletados} de ${lessonBatchTotalAnterior} ejemplos.`
      : total ? `${aceptados} de ${total} ${total === 1 ? "ejemplo" : "ejemplos"} listos para revisión. ${observaciones} observaciones.` : "Aún no seleccionas un archivo. Máximo 100 ejemplos, 240 bytes por pregunta y por respuesta.";
    lessonBatchIssues.forEach(m => { const li = document.createElement("p"); li.textContent = m; errors.append(li); });
    const grupos = new Map();
    lessonBatchItems.slice(0, 100).forEach(item => {
      const row = document.createElement("article");
      row.className = `lesson-import-row${item.valido || item.omitida ? "" : " invalid"}${item.omitida ? " omitted" : ""}`;
      const estado = item.conflicto ? (item.valido ? "Elegida" : item.omitida ? "No elegida" : "Elige una respuesta") : item.valido ? "Lista" : "Revisar";
      const title = document.createElement("strong"); title.textContent = `Fila ${item.fila} · ${estado}`;
      const question = document.createElement("p"); question.textContent = `Pregunta: ${item.pregunta || "(vacía)"}`;
      const answer = document.createElement("p"); answer.textContent = `Respuesta: ${item.respuesta || "(vacía)"}`;
      row.append(title, question, answer); preview.append(row);
      if (item.conflicto) {
        const grupo = grupos.get(item.conflicto) || [];
        grupo.push(item);
        grupos.set(item.conflicto, grupo);
      }
    });
    [...grupos.entries()].forEach(([clave, opciones], indice) => {
      const fieldset = document.createElement("fieldset"); fieldset.className = "lesson-import-conflict";
      const legend = document.createElement("legend"); legend.textContent = `Elige la respuesta que Tal debe aprender para: ${opciones[0].pregunta}`;
      fieldset.append(legend);
      opciones.forEach(item => {
        const label = document.createElement("label");
        const radio = document.createElement("input"); radio.type = "radio"; radio.name = `lesson-conflict-${indice}`;
        radio.value = String(item.fila); radio.checked = item.valido; radio.dataset.conflicto = clave;
        const texto = document.createElement("span"); texto.textContent = `Fila ${item.fila}: ${item.respuesta}`;
        label.append(radio, texto); fieldset.append(label);
      });
      preview.append(fieldset);
    });
    if (total > 0 && !aceptados && !grupos.size) { const no = document.createElement("p"); no.textContent = "Corrige el archivo y selecciónalo de nuevo para revisar los ejemplos."; preview.append(no); }
    const boton = $("lesson-batch-train");
    if (boton) {
      boton.disabled = lessonTraining || !estadoLote.listo
        || !MatickEngineAdapter.conectado
        || (lessonBatchTotalAnterior > 0 && lessonBatchCompletados === lessonBatchTotalAnterior);
      boton.textContent = lessonBatchCompletados === lessonBatchTotalAnterior && lessonBatchTotalAnterior
        ? "Ejemplos guardados" : `Entrenar con ${aceptados || 0} ${aceptados === 1 ? "ejemplo" : "ejemplos"}`;
    }
  }
  async function importarEjemplos(file) {
    lessonBatchItems = []; lessonBatchIssues = [];
    lessonBatchCompletados = 0; lessonBatchTotalAnterior = 0;
    if (!file) { pintarImportacion(); return; }
    if (file.size > 1024 * 1024) { lessonBatchIssues = ["El archivo supera 1 MB. Usa un archivo más pequeño."]; pintarImportacion(); return; }
    try {
      const texto = await file.text();
      let raw;
      if (/\.json$/i.test(file.name) || file.type.includes("json")) raw = JSON.parse(texto);
      else raw = leerCsvLecciones(texto);
      const resultado = normalizarImportacion(raw);
      lessonBatchItems = resultado.items; lessonBatchIssues = resultado.issues;
    } catch (err) { lessonBatchIssues = [err?.message || "No pude leer este archivo. Revisa el formato y vuelve a intentarlo."]; }
    pintarImportacion();
  }
  async function entrenarLoteLecciones() {
    if (lessonTraining) return;
    const ejemplos = lessonBatchItems.filter(x => x.valido).map(({ pregunta, respuesta }) => ({ pregunta, respuesta }));
    if (!ejemplos.length || !estadoImportacionLote().listo) {
      $("lesson-batch-progress").textContent = "Corrige las observaciones del archivo antes de entrenar.";
      return;
    }
    if (!MatickEngineAdapter.conectado) {
      $("lesson-batch-progress").textContent = "Carga Tal antes de iniciar el entrenamiento por lotes.";
      return;
    }
    lessonTraining = true;
    bloquearLeccion(true);
    $("lesson-batch-progress").textContent = `Tal está aprendiendo y verificando ${ejemplos.length} respuestas…`;
    try {
      const res = await fetch("/api/motor/lecciones", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accion: "entrenar_lote", ejemplos })
      });
      const data = await res.json();
      const procesados = Math.max(0, Math.min(ejemplos.length, Number(data.procesados) || 0));
      if (data.persistido || procesados) {
        lessonBatchCompletados = procesados;
        lessonBatchTotalAnterior = ejemplos.length;
        await cargarLecciones();
      }
      if (!res.ok || !data.ok) {
        const fila = data.errores?.[0]?.fila;
        const detalle = data.errores?.[0]?.error || data.error || "";
        $("lesson-batch-progress").textContent = `Tal guardó ${procesados} de ${ejemplos.length} ejemplos.${fila ? ` Revisa la fila ${fila}: ${detalle}` : detalle}`.trim();
        if (lessonBatchCompletados < lessonBatchTotalAnterior) lessonBatchTotalAnterior = 0;
        pintarImportacion();
        return;
      }
      lessonBatchCompletados = ejemplos.length;
      lessonBatchTotalAnterior = ejemplos.length;
      $("lesson-batch-progress").textContent = `Tal guardó y verificó ${ejemplos.length} ejemplos. Ya aparecen en tu biblioteca.`;
      pintarImportacion();
    } catch (err) {
      $("lesson-batch-progress").textContent = err?.message || "No pude terminar el lote. Revisa la biblioteca antes de reintentar.";
    } finally {
      lessonTraining = false;
      bloquearLeccion(false);
      pintarImportacion();
    }
  }
  function formatoTiempoActivo(segundos) {
    const total = Math.max(0, Math.floor(Number(segundos) || 0));
    const horas = Math.floor(total / 3600), minutos = Math.floor((total % 3600) / 60), seg = total % 60;
    return `${String(horas).padStart(2, "0")}:${String(minutos).padStart(2, "0")}:${String(seg).padStart(2, "0")}`;
  }
  function formatoHora(unix) {
    const fecha = new Date(Number(unix) * 1000);
    return Number.isFinite(fecha.getTime()) ? fecha.toLocaleString("es-MX", { dateStyle: "short", timeStyle: "short" }) : "—";
  }
  function detenerMonitoreoEntrenamientoLargo() {
    if (longTrainingTimer) clearInterval(longTrainingTimer);
    longTrainingTimer = null;
  }
  function actualizarRitmoEntrenamiento(d) {
    const id = String(d.id || ""), estado = String(d.estado || "");
    const activos = Number(d.tiempo_entrenado_s || 0), ahora = Date.now();
    if (id !== longTrainingId) {
      longTrainingId = id;
      longTrainingBaseline = null;
      longTrainingRates = [];
    }
    if (estado !== "ejecutando") { longTrainingBaseline = null; return; }
    if (!longTrainingBaseline) { longTrainingBaseline = { activos, ahora }; return; }
    const deltaActivo = activos - longTrainingBaseline.activos;
    const deltaPared = (ahora - longTrainingBaseline.ahora) / 1000;
    if (deltaActivo > 0 && deltaPared >= 2) {
      longTrainingRates.push(deltaActivo / deltaPared);
      if (longTrainingRates.length > 5) longTrainingRates.shift();
      longTrainingBaseline = { activos, ahora };
    }
  }
  function pintarEstadoEntrenamientoLargo(d) {
    const state = $("lesson-long-state"), time = $("lesson-long-time"), saved = $("lesson-long-saved");
    const examples = $("lesson-long-examples"), quality = $("lesson-long-quality"), estimate = $("lesson-long-estimate"), target = $("lesson-long-target");
    if (!state) return;
    const estado = String(d.estado || "inactivo"), pasos = Number(d.pasos || 0);
    const activo = Number(d.tiempo_entrenado_s || 0), objetivo = Number(d.segundos_objetivo || 0);
    if (d.id) longTrainingId = String(d.id);
    else if (estado === "inactivo") longTrainingId = "";
    if (time) time.textContent = objetivo ? `${formatoTiempoActivo(activo)} de ${formatoTiempoActivo(objetivo)} · ${Math.round(Number(d.progreso || 0) * 100)} %` : "—";
    if (saved) saved.textContent = d.ultimo_guardado ? formatoHora(d.ultimo_guardado) : "Aún no hay checkpoint";
    if (examples) examples.textContent = d.ejemplos_entrenamiento
      ? `${fmtNum(d.ejemplos_entrenamiento)} para aprender · ${fmtNum(d.preguntas_validacion || 0)} para revisar el ajuste · ${fmtNum(d.preguntas_evaluacion_calidad || 0)} para comprobar respuestas`
      : "Se calculan al preparar el trabajo";
    if (quality) quality.textContent = d.calidad_f1_candidato != null && Number.isFinite(Number(d.calidad_f1_candidato))
      ? `Global ${Number(d.calidad_f1_base || 0).toLocaleString("es-MX", { maximumFractionDigits: 2 })} → ${Number(d.calidad_f1_candidato).toLocaleString("es-MX", { maximumFractionDigits: 2 })} · tuyas ${Number(d.calidad_f1_usuario_base || 0).toLocaleString("es-MX", { maximumFractionDigits: 2 })} → ${Number(d.calidad_f1_usuario_candidato || 0).toLocaleString("es-MX", { maximumFractionDigits: 2 })} · general ${Number(d.calidad_f1_publico_base || 0).toLocaleString("es-MX", { maximumFractionDigits: 2 })} → ${Number(d.calidad_f1_publico_candidato || 0).toLocaleString("es-MX", { maximumFractionDigits: 2 })} · ${d.candidato_aprobado ? "aprobado" : "no aprobado"}`
      : "Al terminar se prueban tus preguntas reservadas y un banco general";
    if (target) target.textContent = d.directorio || "Se asigna al iniciar.";
    actualizarRitmoEntrenamiento(d);

    const estados = {
      inactivo: "No hay un entrenamiento reciente de Tal.", iniciando: "Preparando datos y el primer punto de guardado…",
      ejecutando: `Entrenamiento activo · ${fmtNum(pasos)} pasos confirmados.`, pausando: "Pausando y guardando el punto de recuperación…",
      pausado: `Entrenamiento pausado · ${fmtNum(pasos)} pasos guardados.`, cancelando: "Cancelando después de guardar el avance…",
      cancelado: `Entrenamiento cancelado · se conservaron ${fmtNum(pasos)} pasos y el checkpoint.`,
      interrumpido: `El proceso se interrumpió · ${fmtNum(pasos)} pasos confirmados en el último checkpoint.`,
      completado: d.modelo ? `Entrenamiento terminado · candidato aprobado en ${d.modelo}.`
        : d.candidato ? `La prueba de respuestas no aprobó el candidato; quedó guardado aparte. Tal.gguf sigue intacto.${d.calidad_error ? ` ${d.calidad_error}` : ""}`
          : "Entrenamiento terminado sin mejora suficiente de validación; no se creó un candidato.",
      error: `Entrenamiento detenido por error: ${d.error || "revisa el checkpoint y vuelve a consultar."}`,
    };
    state.textContent = estados[estado] || `Estado del entrenamiento: ${estado}.`;

    const remaining = Number(d.segundos_restantes_s ?? Math.max(0, objetivo - activo));
    if (estimate) {
      if (estado === "pausado" || estado === "cancelado") estimate.textContent = `Faltan ${formatoTiempoActivo(remaining)} de entrenamiento activo.`;
      else if (estado === "ejecutando" && longTrainingRates.length >= 2) {
        const tasas = [...longTrainingRates].sort((a, b) => a - b), mediana = tasas[Math.floor(tasas.length / 2)];
        const centro = remaining / Math.max(0.05, mediana), ahora = Date.now();
        estimate.textContent = `Aproximación: ${formatoHora((ahora + centro * 0.8 * 1000) / 1000)} a ${formatoHora((ahora + centro * 1.25 * 1000) / 1000)} · puede variar.`;
      } else if (estado === "ejecutando" || estado === "iniciando") estimate.textContent = `Faltan ${formatoTiempoActivo(remaining)} activos; reuniendo mediciones para estimar la hora.`;
      else if (estado === "completado") estimate.textContent = "Trabajo cerrado y evaluación guardada.";
      else estimate.textContent = "La hora estimada aparecerá cuando haya suficientes mediciones.";
    }

    const activoAhora = ["iniciando", "ejecutando", "pausando", "cancelando"].includes(estado);
    const pause = $("lesson-long-pause"), resume = $("lesson-long-resume"), recover = $("lesson-long-recover"), evaluate = $("lesson-long-evaluate"), cancel = $("lesson-long-cancel"), start = $("lesson-long-start");
    if (pause) pause.disabled = !["iniciando", "ejecutando"].includes(estado);
    if (resume) resume.disabled = estado !== "pausado";
    if (recover) recover.hidden = estado !== "interrumpido";
    if (evaluate) { evaluate.hidden = estado !== "completado" || !d.candidato || Boolean(d.candidato_aprobado); evaluate.disabled = activoAhora; }
    if (cancel) cancel.disabled = !["iniciando", "ejecutando", "pausando"].includes(estado);
    if (start) start.disabled = activoAhora;
    const duration = $("lesson-long-duration");
    if (duration) {
      // La orden persistida es la fuente de verdad, incluso si la opción
      // seleccionada antes de iniciar era distinta.
      const segundosPersistidos = String(Math.trunc(objetivo));
      if (d.id && objetivo > 0 && Array.from(duration.options || []).some((option) => String(option.value) === segundosPersistidos)) {
        duration.value = segundosPersistidos;
      }
      duration.disabled = activoAhora;
    }
  }
  async function consultarTrabajoLargo(accion, detalles = {}) {
    const res = await fetch("/api/motor/entrenamiento", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ accion, ...(longTrainingId && accion !== "estado" && accion !== "iniciar" ? { id: longTrainingId } : {}), ...detalles, version_contrato: 1 })
    });
    let data;
    try { data = await res.json(); } catch { throw new Error("Matick no devolvió un estado legible. Vuelve a consultar antes de reintentar."); }
    if (!res.ok && !data.estado) throw new Error(data.error || "No pude comunicarme con el entrenador de Tal.");
    return data;
  }
  async function actualizarEstadoEntrenamientoLargo() {
    try {
      const data = await consultarTrabajoLargo("estado");
      pintarEstadoEntrenamientoLargo(data);
    } catch (err) {
      const state = $("lesson-long-state");
      if (state) state.textContent = err?.message || "No pude consultar el entrenamiento. Intenta actualizar de nuevo.";
    }
  }
  async function controlarEntrenamientoLargo(accion) {
    const state = $("lesson-long-state");
    try {
      if (accion === "iniciar") {
        const segundos = Number($("lesson-long-duration")?.value || 10);
        const texto = segundos === 86400
          ? "Iniciarás 24 horas de entrenamiento activo en esta PC. Tal guardará checkpoints y un candidato separado en la carpeta que aparece en el panel. ¿Confirmas iniciar ahora?"
          : segundos >= 3600
            ? `Iniciarás ${formatoTiempoActivo(segundos)} de entrenamiento activo. Se guardará el candidato en una carpeta separada. ¿Confirmas?`
            : "Iniciarás una práctica corta con Tal.gguf y sus lecciones aprobadas. ¿Continuar?";
        if (!window.confirm(texto)) return;
        if (!longTrainingStartKey) longTrainingStartKey = globalThis.crypto?.randomUUID?.() || `matick-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        const data = await consultarTrabajoLargo("iniciar", { segundos, idempotencia: longTrainingStartKey, confirmado: segundos >= 3600 });
        if (!data.ok) throw new Error(data.error || data.mensaje || "No se inició el entrenamiento.");
        longTrainingStartKey = "";
        longTrainingId = String(data.id || "");
        longTrainingRates = []; longTrainingBaseline = null;
        pintarEstadoEntrenamientoLargo(data);
        return;
      }
      if (accion === "cancelar" && !window.confirm("¿Cancelar este entrenamiento? Tal conservará el último guardado y el modelo base.")) return;
      if (accion === "evaluar" && state) state.textContent = "Revisando el candidato guardado con el mismo banco y los mismos umbrales…";
      const evaluateButton = accion === "evaluar" ? $("lesson-long-evaluate") : null;
      if (evaluateButton) evaluateButton.disabled = true;
      const data = await consultarTrabajoLargo(accion);
      if (!data.ok && data.estado !== "inactivo") throw new Error(data.error || data.mensaje || "No pude cambiar el estado del entrenamiento.");
      pintarEstadoEntrenamientoLargo(data);
    } catch (err) {
      if (state) state.textContent = err?.message || "No pude comunicarme con el entrenador. Consulta el estado antes de repetir la acción.";
      const evaluateButton = $("lesson-long-evaluate");
      if (evaluateButton) evaluateButton.disabled = false;
    }
  }
  function abrirPanelEntrenamientoLargo() {
    actualizarEstadoEntrenamientoLargo();
    if (!longTrainingTimer) longTrainingTimer = setInterval(() => {
      if (!$("modal-ensenar")?.open) { detenerMonitoreoEntrenamientoLargo(); return; }
      actualizarEstadoEntrenamientoLargo();
    }, 5000);
  }
  async function abrirEnsenar() {
    const modal = $("modal-ensenar"); if (!modal) return;
    const nuevaApertura = !modal.open;
    if (nuevaApertura) modal.showModal();
    abrirPanelEntrenamientoLargo();
    cambiarModoLeccion("simple");
    pintarConteosLeccion();
    if (nuevaApertura) requestAnimationFrame(() => {
      if (!modal.open) return;
      const pregunta = $("lesson-question");
      (pregunta && !pregunta.disabled ? pregunta : $("lesson-close"))?.focus();
    });
    if (lessonOpening) return lessonOpening;
    lessonOpening = (async () => {
      bloquearLeccion(true); $("lesson-retry").hidden = true; $("lesson-feedback").textContent = "Preparando Tal y sus lecciones…";
      try {
        while (MatickEngineAdapter.cargando) await new Promise(resolve => setTimeout(resolve, 150));
        if (!MatickEngineAdapter.conectado) {
          const ok = await MatickEngineAdapter.cargarAcelerador(perfilCompatibilidad);
          if (!ok) throw new Error("No pude cargar Tal. Conservé tu borrador; vuelve a abrir para reintentar.");
        }
        await cargarLecciones();
        pintarConteosLeccion();
        $("lesson-feedback").textContent = "Tal está listo para recibir la lección.";
        bloquearLeccion(false);
        if (lessonTraining) bloquearLeccion(true);
        if (nuevaApertura && document.activeElement === $("lesson-close")) $("lesson-question")?.focus();
      } catch (err) {
        $("lesson-feedback").textContent = err?.message || "No pude preparar el diálogo. Puedes volver a intentar.";
        bloquearLeccion(false);
        if (lessonTraining) bloquearLeccion(true);
        $("lesson-retry").hidden = false;
      }
    })().finally(() => { lessonOpening = null; });
    return lessonOpening;
  }
  async function entrenarLeccion() {
    if (lessonTraining) return;
    const pregunta = $("lesson-question").value.trim(), respuesta = $("lesson-answer").value.trim();
    if (!pregunta || !respuesta) {
      const campoFaltante = !pregunta ? $("lesson-question") : $("lesson-answer");
      $("lesson-feedback").textContent = !pregunta && !respuesta
        ? "Empieza escribiendo una pregunta y la respuesta que Tal debe aprender."
        : !pregunta
          ? "Falta la pregunta. Escribe cómo te harán esta pregunta."
          : "Falta la respuesta esperada. Escribe qué debe contestar Tal.";
      campoFaltante.focus();
      return;
    }
    if (utf8Length(pregunta) > 240 || utf8Length(respuesta) > 240) { $("lesson-feedback").textContent = "Cada campo debe tener como máximo 240 bytes UTF-8."; return; }
    const contextoUsado = contarTokensContextoLeccion(pregunta, respuesta), contextoMaximo = limiteContextoLeccion();
    if (contextoUsado > contextoMaximo) { $("lesson-feedback").textContent = `Esta lección necesita ${fmtNum(contextoUsado)} tokens y Tal admite ${fmtNum(contextoMaximo)}. Acorta la pregunta o la respuesta antes de entrenar.`; return; }
    if (!MatickEngineAdapter.conectado) { $("lesson-feedback").textContent = "Tal no está cargado. Vuelve a abrir este diálogo para reintentar."; return; }
    lessonTraining = true; bloquearLeccion(true);
    $("lesson-feedback").textContent = "Entrenando la lección…";
    try {
      const res = await fetch("/api/motor/lecciones", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ accion: "entrenar", pregunta, respuesta }) });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "No pude entrenar esta lección.");
      lessonLastTrainedQuestion = pregunta;
      $("lesson-before").textContent = String(data.antes ?? "Respuesta anterior no disponible.");
      $("lesson-after").textContent = "Guardada. Comprobando ahora desde el chat…";
      $("lesson-comparison").hidden = false;
      $("lesson-feedback").textContent = "Lección guardada. Voy a probarla desde una conversación nueva…";
      const comprobacion = await MatickEngineAdapter.enviarTurno({ modo: "neuronal", mensaje: pregunta, imagenes: [], audioDataUrl: "" });
      if (comprobacion.ok) {
        $("lesson-after").textContent = String(comprobacion.texto || "Tal no devolvió texto.");
        $("lesson-feedback").textContent = data.aviso_bitacora || "Lección guardada y comprobada desde el chat. Puedes repetir la prueba en un chat nuevo.";
      } else {
        $("lesson-after").textContent = "No se pudo comprobar desde el chat. La lección sí quedó guardada; revisa el estado de Tal e inténtalo de nuevo.";
        $("lesson-feedback").textContent = comprobacion.texto || "La lección quedó guardada, pero no se pudo comprobar su respuesta en el chat.";
      }
      try { await cargarLecciones(); } catch { $("lesson-feedback").textContent = "La lección se entrenó; no pude actualizar la biblioteca ahora."; }
    } catch (err) { $("lesson-feedback").textContent = err?.message || "Ocurrió un problema al entrenar. Tu borrador sigue aquí."; }
    finally { lessonTraining = false; bloquearLeccion(false); }
  }
  async function probarRespuestaAntes() {
    const pregunta = $("lesson-question").value.trim();
    if (!pregunta) { $("lesson-feedback").textContent = "Escribe una pregunta antes de revisar la respuesta actual de Tal."; $("lesson-question").focus(); return; }
    if (utf8Length(pregunta) > 240) { $("lesson-feedback").textContent = "La pregunta supera 240 bytes. Acórtala para poder probarla."; return; }
    $("lesson-preview-before").disabled = true; $("lesson-feedback").textContent = "Preguntándole a Tal antes de guardar…";
    $("lesson-before").textContent = "Generando con Tal…"; $("lesson-after").textContent = "Aún no se ha guardado la lección."; $("lesson-comparison").hidden = false;
    try {
      const resultado = await MatickEngineAdapter.enviarTurno({ modo: "neuronal", mensaje: pregunta, imagenes: [], audioDataUrl: "" });
      if (!resultado.ok) throw new Error(resultado.texto || "No pude probar a Tal en este momento.");
      $("lesson-before").textContent = String(resultado.texto || "Tal no devolvió texto.");
      $("lesson-feedback").textContent = "Esta es la respuesta actual de Tal. Ahora puedes enseñarle una corrección.";
    } catch (err) { $("lesson-before").textContent = "No se pudo obtener la respuesta actual."; $("lesson-feedback").textContent = err?.message || "No pude probar a Tal en este momento."; }
    finally { $("lesson-preview-before").disabled = false; }
  }

  function leerArchivoDataUrl(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ""));
      r.onerror = () => reject(new Error("No se pudo leer el archivo."));
      r.readAsDataURL(file);
    });
  }

  async function enviarFormulario(e) {
    if (e) e.preventDefault();
    const input = $("tal-pregunta");
    const texto = String(input?.value || "").trim();
    if (!texto && !estado.imagenesAdjuntas.length && !estado.audioAdjunto) return;

    const conv = convActiva();
    const imagenesCopia = estado.imagenesAdjuntas.slice();
    const audioNombre = estado.audioAdjunto ? estado.audioAdjunto.nombre : "";
    const audioDataUrl = estado.audioAdjunto ? estado.audioAdjunto.dataUrl : "";

    if (conv.mensajes.length === 0 || conv.titulo === "Nueva conversación") {
      conv.titulo = (texto || audioNombre || "Imagen adjunta").slice(0, 42);
    }
    conv.mensajes.push({
      role: "user",
      content: texto || "(Solo archivos adjuntos)",
      imagenes: imagenesCopia,
      t: Date.now(),
    });

    if (input) input.value = "";
    estado.imagenesAdjuntas = [];
    estado.audioAdjunto = null;
    pintarAdjuntos();
    guardarEstado();
    pintarListaChats();
    pintarMensajes();

    const btnEnviar = $("tal-enviar-btn");
    if (btnEnviar) btnEnviar.disabled = true;
    try {
      const resp = await MatickEngineAdapter.enviarTurno({
        modo: estado.modo,
        mensaje: texto,
        imagenes: imagenesCopia,
        audioDataUrl,
      });
      const msgAsist = {
        role: "assistant",
        meta: resp.meta || `TAL (${MODO_LABELS[estado.modo]})`,
        content: resp.texto,
        t: Date.now(),
      };
      if (Array.isArray(resp.graficas) && resp.graficas.length) msgAsist.graficas = resp.graficas;
      conv.mensajes.push(msgAsist);
      if (resp.metricas && typeof resp.metricas === "object") {
        msgAsist.metricas = Object.assign({}, resp.metricas, {
          contexto_conv_tokens: calcularContextoConv(conv),
          fuente: resp.fuente || "",
          latencia_ms: resp.latenciaMs || 0,
        });
        actualizarPillMetricas(msgAsist.metricas);
      } else {
        actualizarPillMetricas();
      }
    } catch (err) {
      conv.mensajes.push({
        role: "assistant",
        meta: "MATICK · ERROR",
        content: `Error enviando mensaje: ${err?.message || err}`,
        t: Date.now(),
      });
    } finally {
      if (btnEnviar) btnEnviar.disabled = false;
    }

    guardarEstado();
    pintarListaChats();
    pintarMensajes();
  }

  function enlazarEventos() {
    $("btn-toggle-sidebar")?.addEventListener("click", () => {
      estado.sidebarAbierta = !estado.sidebarAbierta;
      sincronizarSidebar();
    });
    $("sidebar-backdrop")?.addEventListener("click", () => {
      estado.sidebarAbierta = false;
      sincronizarSidebar();
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth <= 960 && estado.sidebarAbierta) {
        estado.sidebarAbierta = false;
      }
      sincronizarSidebar();
    });

    $("btn-tema")?.addEventListener("click", () => {
      const actual = document.body.dataset.theme === "dark" ? "dark" : "light";
      aplicarTema(actual === "dark" ? "light" : "dark");
    });

    $("btn-nueva-charla")?.addEventListener("click", () => {
      const nueva = {
        id: "conv-" + Date.now(),
        titulo: "Nueva conversación",
        creadaEn: Date.now(),
        mensajes: [],
      };
      estado.conversaciones.unshift(nueva);
      estado.activaId = nueva.id;
      MatickEngineAdapter.ultimaMetrica = null;
      guardarEstado();
      pintarListaChats();
      pintarMensajes();
      $("tal-pregunta")?.focus();
    });

    $("buscador-chats")?.addEventListener("input", e => {
      estado.filtro = String(e.target.value || "");
      pintarListaChats();
    });

    document.querySelectorAll(".tal-mode-tab").forEach(tab => {
      tab.addEventListener("click", () => seleccionarModo(tab.dataset.modo || "neuronal"));
    });
    document.querySelectorAll(".side-nav-btn").forEach(btn => {
      btn.addEventListener("click", () => seleccionarModo(btn.dataset.espacio || "neuronal"));
    });

    document.querySelectorAll(".tal-quick-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const caja = $("tal-pregunta");
        if (!caja) return;
        caja.value = btn.dataset.prompt || "";
        caja.focus();
      });
    });

    $("tal-ensenar")?.addEventListener("click", abrirEnsenar);
    document.addEventListener("keydown", contenerFocoModalEnsenanza, true);
    $("lesson-close")?.addEventListener("click", () => $("modal-ensenar").close());
    $("modal-ensenar")?.addEventListener("close", detenerMonitoreoEntrenamientoLargo);
    $("lesson-retry")?.addEventListener("click", abrirEnsenar);
    ["lesson-question", "lesson-answer"].forEach(id => $(id)?.addEventListener("input", () => { pintarConteosLeccion(); $("lesson-comparison").hidden = true; }));
    $("lesson-search")?.addEventListener("input", pintarBibliotecaLecciones);
    $("lesson-mode-single")?.addEventListener("click", () => cambiarModoLeccion("simple"));
    $("lesson-mode-examples")?.addEventListener("click", () => cambiarModoLeccion("ejemplos"));
    $("lesson-mode-single")?.parentElement?.addEventListener("keydown", e => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      const next = e.target.id === "lesson-mode-single" ? $("lesson-mode-examples") : $("lesson-mode-single");
      next.focus(); next.click();
    });
    $("lesson-batch-file")?.addEventListener("change", e => importarEjemplos(e.target.files?.[0]));
    $("lesson-batch-preview")?.addEventListener("change", e => {
      const radio = e.target.closest("input[type='radio'][data-conflicto]");
      if (!radio) return;
      const grupo = lessonBatchItems.filter(item => item.conflicto === radio.dataset.conflicto);
      const elegida = grupo.find(item => String(item.fila) === radio.value);
      if (!elegida) return;
      grupo.forEach(item => { item.valido = false; item.omitida = true; });
      elegida.valido = true; elegida.omitida = false;
      pintarImportacion();
    });
    $("lesson-batch-train")?.addEventListener("click", entrenarLoteLecciones);
    $("lesson-backup-export")?.addEventListener("click", descargarRespaldoLecciones);
    $("lesson-backup-pick")?.addEventListener("click", () => $("lesson-backup-file")?.click());
    $("lesson-backup-file")?.addEventListener("change", e => seleccionarRespaldoLecciones(e.target.files?.[0]));
    $("lesson-backup-restore")?.addEventListener("click", restaurarRespaldoLecciones);
    $("lesson-long-start")?.addEventListener("click", () => controlarEntrenamientoLargo("iniciar"));
    $("lesson-long-pause")?.addEventListener("click", () => controlarEntrenamientoLargo("pausar"));
    $("lesson-long-resume")?.addEventListener("click", () => controlarEntrenamientoLargo("reanudar"));
    $("lesson-long-recover")?.addEventListener("click", () => controlarEntrenamientoLargo("recuperar"));
    $("lesson-long-evaluate")?.addEventListener("click", () => controlarEntrenamientoLargo("evaluar"));
    $("lesson-long-cancel")?.addEventListener("click", () => controlarEntrenamientoLargo("cancelar"));
    $("lesson-example")?.addEventListener("click", () => {
      $("lesson-question").value = "¿Cuál es la capital de México?";
      $("lesson-answer").value = "La capital de México es la Ciudad de México.";
      pintarConteosLeccion();
    });
    $("lesson-train")?.addEventListener("click", entrenarLeccion);
    $("lesson-preview-before")?.addEventListener("click", probarRespuestaAntes);
    ["lesson-question", "lesson-answer"].forEach(id => $(id)?.addEventListener("keydown", e => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); entrenarLeccion(); }
    }));
    $("lesson-test")?.addEventListener("click", () => {
      const input = $("tal-pregunta"), form = $("tal-form"), pregunta = lessonLastTrainedQuestion;
      if (!pregunta) { $("lesson-feedback").textContent = "Entrena una lección antes de probarla."; return; }
      $("modal-ensenar").close();
      $("btn-nueva-charla")?.click();
      input.value = pregunta;
      form.requestSubmit();
    });

    $("tal-progress-close")?.addEventListener("click", () => {
      const box = $("tal-progress-box");
      if (box) box.hidden = true;
    });

    $("tal-limpiar-chat")?.addEventListener("click", () => {
      const conv = convActiva();
      if (!conv) return;
      conv.mensajes = [];
      MatickEngineAdapter.ultimaMetrica = null;
      guardarEstado();
      pintarMensajes();
    });

    ["pill-conv", "pill-vis", "pill-aud"].forEach(id => {
      $(id)?.addEventListener("click", () => {
        const b = $(id);
        if (!b) return;
        const on = b.classList.toggle("active");
        b.setAttribute("aria-pressed", String(on));
      });
    });

    document.querySelectorAll(".accel-btn").forEach(btn => {
      btn.addEventListener("click", () => MatickEngineAdapter.cargarAcelerador(btn.dataset.accel || "gpu"));
    });
    document.querySelectorAll(".compat-profile-btn").forEach(btn => {
      btn.addEventListener("click", () => MatickEngineAdapter.cargarAcelerador(btn.dataset.perfil || "pc"));
    });
    $("btn-descargar-motor")?.addEventListener("click", () => MatickEngineAdapter.descargarMotor());

    $("pill-hw")?.addEventListener("click", abrirModalMotor);
    $("btn-ajustes-side")?.addEventListener("click", abrirModalMotor);
    $("tal-carpeta")?.addEventListener("click", abrirModalMotor);
    $("cerrar-modal-motor")?.addEventListener("click", cerrarModalMotor);
    $("btn-cerrar-modal-ok")?.addEventListener("click", cerrarModalMotor);

    document.querySelectorAll(".win11-mode").forEach(btn => {
      btn.addEventListener("click", () => cambiarModoWin11(btn.dataset.win11 || "rendimiento"));
    });

    $("chk-auto-eficiencia")?.addEventListener("change", e => {
      cambiarModoWin11(null, Boolean(e.target.checked));
    });

    $("btn-bench-nvme")?.addEventListener("click", async () => {
      const fb = $("modal-motor-feedback");
      if (fb) fb.textContent = "Midiendo el almacenamiento…";
      try {
        const res = await fetch("/api/sistema/benchmark-nvme", { method: "POST" });
        const d = await res.json();
        if (fb) fb.textContent = `Lectura NVMe → DRAM (${d.nucleos} núcleos): ${d.lectura_nvme_dram_mbs} MB/s · Escritura directa: ${d.escritura_mbs} MB/s (${d.tiempo_lectura_ms} ms)`;
      } catch {
        if (fb) fb.textContent = "Ejecuta Matick.exe para usar la medición directa Win32.";
      }
    });

    $("btn-abrir-modelo-ia")?.addEventListener("click", async () => {
      const fb = $("modal-motor-feedback");
      try {
        const res = await fetch("/api/abrir-carpeta", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ objetivo: "modelo" }),
        });
        const data = await res.json();
        if (fb) fb.textContent = data.mensaje || "Carpeta local de modelos abierta.";
      } catch {
        if (fb) fb.textContent = "No pude abrir la carpeta local de modelos. Revisa matick.local.json.";
      }
    });

    $("btn-probar-carpeta")?.addEventListener("click", async () => {
      const fb = $("modal-motor-feedback");
      try {
        const res = await fetch("/api/abrir-carpeta", { method: "POST" });
        const data = await res.json();
        if (fb) fb.textContent = data.mensaje || "Carpeta local del proyecto abierta.";
      } catch {
        if (fb) fb.textContent = "No pude abrir la carpeta del proyecto.";
      }
    });

    $("tal-adjuntar-btn")?.addEventListener("click", () => $("tal-imagenes")?.click());
    $("tal-imagenes")?.addEventListener("change", async e => {
      const files = Array.from(e.target.files || []).slice(0, 4 - estado.imagenesAdjuntas.length);
      e.target.value = "";
      for (const f of files) {
        const dataUrl = await leerArchivoDataUrl(f);
        estado.imagenesAdjuntas.push({ nombre: f.name, dataUrl });
      }
      pintarAdjuntos();
    });

    $("tal-wav-btn")?.addEventListener("click", () => $("tal-wav")?.click());
    $("tal-wav")?.addEventListener("change", async e => {
      const f = e.target.files?.[0];
      e.target.value = "";
      if (!f) return;
      const dataUrl = await leerArchivoDataUrl(f);
      estado.audioAdjunto = { nombre: f.name, dataUrl };
      pintarAdjuntos();
    });

    $("tal-form")?.addEventListener("submit", enviarFormulario);
    $("tal-pregunta")?.addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        enviarFormulario();
      }
    });
  }

  cargarEstado();
  sincronizarSidebar();
  pintarListaChats();
  pintarMensajes();
  pintarAdjuntos();
  enlazarEventos();
  actualizarPerfilCompatibilidad();
  actualizarTelemetriaSistema();
})();
