// Matick Música Studio — UI conversacional estilo Google Flow Music (Local PC + Remoto Morlet Reloj).
const rootEl = document.getElementById("view-musica") || document.getElementById("ms-root");

if (rootEl) {
  const $ = (id) => document.getElementById(id);

  let token = "";
  let estadoStudio = null;
  let sesionActual = null;
  let pistaActiva = null;
  let vozActiva = null;
  let modoVoz = "timbre"; // timbre | complete | superponer
  let adjuntosPendientes = [];
  let mixerStems = [];
  let jobActivoId = "";
  let pollTimer = null;

  const blobCache = new Map();
  const audioEl = new Audio();
  let trackReproduciendo = null;

  async function obtenerToken() {
    if (token) return token;
    if (window.MatickRelojBridge && typeof window.MatickRelojBridge.obtenerToken === "function") {
      token = String(window.MatickRelojBridge.obtenerToken() || "");
      if (token) return token;
    }
    if (typeof window.__MATICK_RELOJ_TOKEN__ === "string" && window.__MATICK_RELOJ_TOKEN__) {
      token = window.__MATICK_RELOJ_TOKEN__;
      return token;
    }
    const saved = sessionStorage.getItem("matick_musica_token");
    if (saved) {
      token = saved;
      return token;
    }
    try {
      const r = await fetch("/app/session.json", { cache: "no-store" });
      if (r.ok) {
        const j = await r.json();
        token = j.token || "";
      }
    } catch { /* modo remoto sin /app/session.json */ }
    return token;
  }

  async function api(ruta, cuerpo) {
    const tk = await obtenerToken();
    const opts = {
      headers: { Accept: "application/json" },
      cache: "no-store",
    };
    if (tk) opts.headers.Authorization = "Bearer " + tk;
    if (cuerpo !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(cuerpo);
    }
    const r = await fetch(ruta, opts);
    if (r.status === 401) token = "";
    let j = {};
    try { j = await r.json(); } catch { /* vacío */ }
    if (!r.ok) throw new Error(j.error || "HTTP " + r.status);
    return j;
  }

  async function cargarBlobUrl(url) {
    if (!url) return "";
    if (blobCache.has(url)) return blobCache.get(url);
    const tk = await obtenerToken();
    const headers = tk ? { Authorization: "Bearer " + tk } : {};
    const r = await fetch(url, { headers, cache: "no-store" });
    if (!r.ok) throw new Error("No pude cargar el archivo (" + r.status + ")");
    const blob = await r.blob();
    const objUrl = URL.createObjectURL(blob);
    blobCache.set(url, objUrl);
    return objUrl;
  }

  async function descargarArchivo(url, nombreSugerido) {
    try {
      if (window.MatickRelojBridge && typeof window.MatickRelojBridge.descargarArchivo === "function") {
        window.MatickRelojBridge.descargarArchivo(String(url || ""), String(nombreSugerido || "matick-musica.mp3"));
        setChip("Guardando en Descargas del teléfono…", "listo");
        return;
      }
      const objUrl = await cargarBlobUrl(url);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = nombreSugerido || "matick-musica.mp3";
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (err) {
      setChip("Error al descargar: " + err.message, "error");
    }
  }

  function fmtTiempo(seg) {
    const s = Math.max(0, Math.floor(Number(seg) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function setChip(texto, modo = "normal") {
    const el = $("ms-estado-chip");
    if (!el) return;
    el.textContent = texto;
    el.dataset.estado = modo;
  }

  function mostrarProgreso(visible, fase = "", pct = 0, segs = 0) {
    const box = $("ms-progreso");
    if (!box) return;
    box.hidden = !visible;
    if (!visible) return;
    const lbl = $("ms-progreso-fase");
    const tmp = $("ms-progreso-tiempo");
    const bar = $("ms-progreso-barra");
    if (lbl) lbl.textContent = fase || "Procesando en RTX 5060…";
    if (tmp) tmp.textContent = `${Math.max(5, Math.min(100, pct))}% · ${segs.toFixed(0)} s`;
    if (bar) bar.value = Math.max(8, Math.min(100, pct));
  }

  // ---------------- Reproductor global
  async function reproducirTrack(track) {
    if (!track || !track.url_audio) return;
    const player = $("ms-player");
    const btnPlay = $("ms-player-play");
    if (trackReproduciendo && trackReproduciendo.id === track.id && audioEl.src) {
      if (audioEl.paused) {
        audioEl.play().catch(() => {});
        if (btnPlay) btnPlay.textContent = "⏸";
      } else {
        audioEl.pause();
        if (btnPlay) btnPlay.textContent = "▶";
      }
      return;
    }
    try {
      setChip("Cargando audio…", "cargando");
      const blobUrl = await cargarBlobUrl(track.url_audio);
      trackReproduciendo = track;
      audioEl.src = blobUrl;
      await audioEl.play();
      if (player) player.hidden = false;
      if ($("ms-player-titulo")) $("ms-player-titulo").textContent = track.titulo || "Canción";
      if ($("ms-player-estilo")) $("ms-player-estilo").textContent = track.estilo || track.motor || "";
      if (btnPlay) btnPlay.textContent = "⏸";
      const img = $("ms-player-cover");
      if (img && track.url_portada) {
        cargarBlobUrl(track.url_portada).then((u) => { img.src = u; }).catch(() => {});
      }
      actualizarChipListo();
    } catch (err) {
      setChip("No pude reproducir: " + err.message, "error");
    }
  }

  audioEl.addEventListener("timeupdate", () => {
    const seek = $("ms-player-seek");
    const tiempo = $("ms-player-tiempo");
    const dur = audioEl.duration || trackReproduciendo?.duracion_s || 0;
    if (seek && dur > 0) seek.value = String(Math.round((audioEl.currentTime / dur) * 1000));
    if (tiempo) tiempo.textContent = `${fmtTiempo(audioEl.currentTime)} / ${fmtTiempo(dur)}`;
  });
  audioEl.addEventListener("ended", () => {
    const btnPlay = $("ms-player-play");
    if (btnPlay) btnPlay.textContent = "▶";
  });
  $("ms-player-play")?.addEventListener("click", () => {
    if (!audioEl.src) return;
    if (audioEl.paused) {
      audioEl.play().catch(() => {});
      $("ms-player-play").textContent = "⏸";
    } else {
      audioEl.pause();
      $("ms-player-play").textContent = "▶";
    }
  });
  $("ms-player-seek")?.addEventListener("input", (e) => {
    const dur = audioEl.duration || 0;
    if (dur > 0) audioEl.currentTime = (Number(e.target.value) / 1000) * dur;
  });
  $("ms-player-descargar")?.addEventListener("click", () => {
    if (!trackReproduciendo) return;
    descargarArchivo(trackReproduciendo.url_audio, (trackReproduciendo.archivo_mp3 || "cancion.mp3"));
  });

  // ---------------- Pestañas
  const tabs = [...rootEl.querySelectorAll(".ms-tab")];
  const panels = [...rootEl.querySelectorAll(".ms-panel")];
  function activarTab(nombre) {
    tabs.forEach((t) => t.setAttribute("aria-selected", String(t.dataset.msTab === nombre)));
    panels.forEach((p) => { p.hidden = p.dataset.msPanel !== nombre; });
  }
  tabs.forEach((t) => t.addEventListener("click", () => activarTab(t.dataset.msTab)));

  $("ms-ajustes-btn")?.addEventListener("click", () => {
    const drawer = $("ms-ajustes-drawer");
    if (drawer) drawer.hidden = !drawer.hidden;
  });

  // ---------------- Renderizado
  function actualizarChipListo() {
    if (!estadoStudio) return;
    if (estadoStudio.acestep_listo && estadoStudio.qwen_tts_listo && estadoStudio.demucs_listo) {
      setChip("RTX 5060 lista · ACE-Step 1.5 + Voces + Demucs", "listo");
    } else if (estadoStudio.acestep_listo) {
      setChip("ACE-Step 1.5 listo (RTX 5060)", "listo");
    } else if (estadoStudio.runtime_listo) {
      setChip("Runtime instalado · faltan modelos", "cargando");
    } else {
      setChip("Sin runtime musical", "error");
    }
  }

  function crearTarjetaCancion(track) {
    const card = document.createElement("div");
    card.className = "ms-track-card" + (pistaActiva?.id === track.id ? " activa" : "");

    const covBtn = document.createElement("button");
    covBtn.type = "button";
    covBtn.className = "ms-track-cover-wrap";
    covBtn.setAttribute("aria-label", "Reproducir " + (track.titulo || "canción"));
    const img = document.createElement("img");
    img.alt = "";
    if (track.url_portada) {
      cargarBlobUrl(track.url_portada).then((u) => { img.src = u; }).catch(() => {});
    }
    const ico = document.createElement("span");
    ico.className = "ms-track-play-ico";
    ico.textContent = "▶";
    covBtn.append(img, ico);
    covBtn.addEventListener("click", () => reproducirTrack(track));

    const info = document.createElement("div");
    info.className = "ms-track-info";
    const strong = document.createElement("strong");
    strong.textContent = track.titulo || "Canción";
    const small = document.createElement("small");
    small.textContent = `${track.estilo || track.motor || ""} · ${fmtTiempo(track.duracion_s)}`;
    info.append(strong, small);

    const btns = document.createElement("div");
    btns.className = "ms-track-btns";

    const bAct = document.createElement("button");
    bAct.type = "button";
    bAct.className = "ms-mini-btn";
    bAct.textContent = pistaActiva?.id === track.id ? "✓ Activa" : "Usar base";
    bAct.addEventListener("click", () => {
      pistaActiva = track;
      pintarContexto();
      pintarChat();
    });

    const bStems = document.createElement("button");
    bStems.type = "button";
    bStems.className = "ms-mini-btn";
    bStems.textContent = "🎛 Stems";
    bStems.addEventListener("click", () => lanzarSeparacionStems(track.id));

    const bMp3 = document.createElement("button");
    bMp3.type = "button";
    bMp3.className = "ms-mini-btn";
    bMp3.textContent = "⬇ MP3";
    bMp3.addEventListener("click", () => descargarArchivo(track.url_audio, track.archivo_mp3 || "cancion.mp3"));

    const bWav = document.createElement("button");
    bWav.type = "button";
    bWav.className = "ms-mini-btn";
    bWav.textContent = "WAV";
    bWav.addEventListener("click", () => descargarArchivo(track.url_wav || track.url_audio, track.archivo_wav || "cancion.wav"));

    btns.append(bAct, bStems, bMp3, bWav);
    card.append(covBtn, info, btns);
    return card;
  }

  function pintarContexto() {
    const barra = $("ms-contexto-barra");
    if (!barra) return;
    barra.replaceChildren();

    if (pistaActiva) {
      const p = document.createElement("span");
      p.className = "ms-ctx-pill";
      const t = document.createElement("span");
      t.textContent = `🎵 Pista activa: ${pistaActiva.titulo}`;
      const x = document.createElement("button");
      x.type = "button";
      x.textContent = "×";
      x.setAttribute("aria-label", "Quitar pista activa");
      x.addEventListener("click", () => { pistaActiva = null; pintarContexto(); pintarChat(); });
      p.append(t, x);
      barra.append(p);
    }

    if (vozActiva) {
      const p = document.createElement("span");
      p.className = "ms-ctx-pill";
      const t = document.createElement("span");
      const mLbl = modoVoz === "complete" ? "Completar música" : modoVoz === "superponer" ? "Intro/Capa" : "Timbre cantante";
      t.textContent = `🎤 Voz IA: ${vozActiva.nombre} (${mLbl})`;
      const x = document.createElement("button");
      x.type = "button";
      x.textContent = "×";
      x.setAttribute("aria-label", "Quitar voz activa");
      x.addEventListener("click", () => { vozActiva = null; pintarContexto(); });
      p.append(t, x);
      barra.append(p);
    }

    adjuntosPendientes.forEach((adj, idx) => {
      const p = document.createElement("span");
      p.className = "ms-ctx-pill";
      const t = document.createElement("span");
      t.textContent = `📎 ${adj.nombre} (${fmtTiempo(adj.duracion_s)})`;
      const x = document.createElement("button");
      x.type = "button";
      x.textContent = "×";
      x.setAttribute("aria-label", "Quitar adjunto");
      x.addEventListener("click", () => {
        adjuntosPendientes.splice(idx, 1);
        pintarContexto();
      });
      p.append(t, x);
      barra.append(p);
    });
  }

  function pintarSugerencias(lista) {
    const row = $("ms-sugs-row");
    if (!row) return;
    row.replaceChildren();
    (lista || []).slice(0, 4).forEach((txt) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "ms-sug-chip";
      b.textContent = txt;
      b.addEventListener("click", () => {
        const inp = $("ms-prompt");
        if (inp) {
          inp.value = txt;
          inp.focus();
        }
      });
      row.append(b);
    });
  }

  function pintarChat() {
    const feed = $("ms-chat-feed");
    if (!feed) return;
    feed.replaceChildren();
    const msgs = sesionActual?.mensajes || [];
    if (!msgs.length) {
      const vac = document.createElement("div");
      vac.className = "ms-vacio";
      const h = document.createElement("h3");
      h.textContent = "🎵 Matick Música Studio (estilo Flow Music)";
      const p = document.createElement("p");
      p.textContent = "Describe tu canción, pega una letra, adjunta stems (drums/bass/acordeón) o crea una Voz IA propia y genera canciones completas en tu RTX 5060.";
      const grid = document.createElement("div");
      grid.className = "ms-presets-grid";
      (estadoStudio?.presets || []).slice(0, 6).forEach((pr) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "ms-sug-chip";
        b.textContent = `✨ ${pr.nombre} (${pr.bpm} BPM)`;
        b.addEventListener("click", () => {
          const inp = $("ms-prompt");
          if (inp) {
            inp.value = `Crea una canción estilo ${pr.nombre} en español con letra emotiva y ritmo pegajoso`;
            inp.focus();
          }
        });
        grid.append(b);
      });
      vac.append(h, p, grid);
      feed.append(vac);
      pintarSugerencias(sesionActual?.sugerencias || []);
      return;
    }

    msgs.forEach((m) => {
      const wrap = document.createElement("div");
      wrap.className = "ms-msg " + (m.rol === "user" ? "ms-msg-user" : "ms-msg-assistant");

      if (m.rol === "user") {
        if (Array.isArray(m.adjuntos) && m.adjuntos.length) {
          const adjs = document.createElement("div");
          adjs.className = "ms-adjuntos-msg";
          m.adjuntos.forEach((a) => {
            const pill = document.createElement("span");
            pill.className = "ms-stem-pill";
            pill.textContent = `🎵 ${a.nombre} · ${fmtTiempo(a.duracion_s)}`;
            adjs.append(pill);
          });
          wrap.append(adjs);
        }
        const bur = document.createElement("div");
        bur.className = "ms-burbuja-user";
        bur.textContent = m.texto || "";
        wrap.append(bur);
      } else {
        if (m.plan && m.plan.lyrics) {
          const planCard = document.createElement("div");
          planCard.className = "ms-plan-card";
          const head = document.createElement("div");
          head.className = "ms-plan-head";
          const lbl = document.createElement("span");
          lbl.textContent = `📝 Letra y sonido · ${m.plan.estilo || ""} (${m.plan.bpm || "auto"} BPM)`;
          const tog = document.createElement("button");
          tog.type = "button";
          tog.className = "ms-mini-btn";
          tog.textContent = "Mostrar más";
          head.append(lbl, tog);

          const pre = document.createElement("pre");
          pre.className = "ms-plan-letra";
          pre.textContent = m.plan.lyrics;
          tog.addEventListener("click", () => {
            const open = pre.classList.toggle("abierta");
            tog.textContent = open ? "Ocultar" : "Mostrar más";
          });
          planCard.append(head, pre);
          wrap.append(planCard);
        }

        if (m.texto) {
          const bur = document.createElement("div");
          bur.className = "ms-burbuja-ia";
          bur.textContent = m.texto;
          wrap.append(bur);
        }

        if (Array.isArray(m.canciones) && m.canciones.length) {
          const lista = document.createElement("div");
          lista.className = "ms-tracks-lista";
          m.canciones.forEach((c) => lista.append(crearTarjetaCancion(c)));
          wrap.append(lista);
        }
      }
      feed.append(wrap);
    });

    pintarSugerencias(sesionActual?.sugerencias || []);
    feed.scrollTop = feed.scrollHeight;
  }

  function pintarVoces() {
    const lista = $("ms-voces-lista");
    const selVozChat = $("ms-sel-voz-rapida");
    const voces = estadoStudio?.voces || [];
    if (selVozChat) {
      selVozChat.replaceChildren();
      const opt0 = document.createElement("option");
      opt0.value = "";
      opt0.textContent = "Sin voz IA específica (automática)";
      selVozChat.append(opt0);
      voces.forEach((v) => {
        const o = document.createElement("option");
        o.value = v.id;
        o.textContent = `🎤 ${v.nombre} (${v.modo})`;
        if (vozActiva?.id === v.id) o.selected = true;
        selVozChat.append(o);
      });
    }
    if (!lista) return;
    lista.replaceChildren();
    if (!voces.length) {
      const p = document.createElement("p");
      p.textContent = "Todavía no has creado voces IA. Diseña una nueva o clona una muestra arriba.";
      lista.append(p);
      return;
    }
    voces.forEach((v) => {
      const row = document.createElement("div");
      row.className = "ms-track-card";
      const info = document.createElement("div");
      info.className = "ms-track-info";
      const st = document.createElement("strong");
      st.textContent = `🎤 ${v.nombre}`;
      const sm = document.createElement("small");
      sm.textContent = `${v.motor || "Qwen3-TTS"} · ${v.descripcion || ""} · ${fmtTiempo(v.duracion_s)}`;
      info.append(st, sm);

      const btns = document.createElement("div");
      btns.className = "ms-track-btns";

      const bPlay = document.createElement("button");
      bPlay.type = "button";
      bPlay.className = "ms-mini-btn";
      bPlay.textContent = "▶ Escuchar";
      bPlay.addEventListener("click", () => reproducirTrack({ id: v.id, titulo: v.nombre, estilo: v.descripcion, url_audio: v.url_audio, archivo_mp3: v.archivo_mp3, duracion_s: v.duracion_s }));

      const bTimbre = document.createElement("button");
      bTimbre.type = "button";
      bTimbre.className = "ms-mini-btn";
      bTimbre.textContent = "✨ Usar en canción";
      bTimbre.addEventListener("click", () => {
        vozActiva = v;
        modoVoz = "timbre";
        pintarContexto();
        activarTab("chat");
      });

      const bComp = document.createElement("button");
      bComp.type = "button";
      bComp.className = "ms-mini-btn";
      bComp.textContent = "🎹 Armar música";
      bComp.addEventListener("click", () => {
        vozActiva = v;
        modoVoz = "complete";
        pintarContexto();
        activarTab("chat");
      });

      const bDel = document.createElement("button");
      bDel.type = "button";
      bDel.className = "ms-mini-btn";
      bDel.textContent = "🗑";
      bDel.addEventListener("click", async () => {
        try {
          await api("/v1/musica/voz/borrar", { id: v.id });
          if (vozActiva?.id === v.id) vozActiva = null;
          await refrescarEstado();
        } catch (err) {
          setChip("Error: " + err.message, "error");
        }
      });

      btns.append(bPlay, bTimbre, bComp, bDel);
      row.append(info, btns);
      lista.append(row);
    });
  }

  function pintarMixer() {
    const cont = $("ms-mixer-lista");
    const btnMix = $("ms-mezclar-btn");
    if (!cont) return;
    cont.replaceChildren();
    if (!mixerStems.length) {
      const p = document.createElement("p");
      p.textContent = "Separa una canción con Demucs o selecciona una pista con stems para ajustar volúmenes por instrumento.";
      cont.append(p);
      if (btnMix) btnMix.disabled = true;
      return;
    }
    if (btnMix) btnMix.disabled = false;
    mixerStems.forEach((st) => {
      const row = document.createElement("div");
      row.className = "ms-mixer-fila";

      const lbl = document.createElement("strong");
      lbl.textContent = `${st.nombre} (${fmtTiempo(st.duracion_s)})`;

      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = "-24";
      slider.max = "12";
      slider.step = "0.5";
      slider.value = String(st.db ?? 0);
      slider.setAttribute("aria-label", "Volumen " + st.nombre);

      const dbSpan = document.createElement("span");
      dbSpan.className = "ms-mixer-db";
      dbSpan.textContent = `${Number(st.db || 0) >= 0 ? "+" : ""}${Number(st.db || 0).toFixed(1)} dB`;

      slider.addEventListener("input", () => {
        st.db = Number(slider.value);
        dbSpan.textContent = `${st.db >= 0 ? "+" : ""}${st.db.toFixed(1)} dB`;
      });

      const bPlay = document.createElement("button");
      bPlay.type = "button";
      bPlay.className = "ms-mini-btn";
      bPlay.textContent = "▶";
      bPlay.addEventListener("click", () => reproducirTrack({ id: st.ruta, titulo: st.archivo, estilo: "Stem Demucs", url_audio: st.url, archivo_mp3: st.archivo, duracion_s: st.duracion_s }));

      const bChat = document.createElement("button");
      bChat.type = "button";
      bChat.className = "ms-mini-btn";
      bChat.textContent = "＋ Al Chat";
      bChat.addEventListener("click", () => {
        if (!adjuntosPendientes.some((a) => a.id === st.ruta)) {
          adjuntosPendientes.push({ id: st.ruta, nombre: st.archivo, duracion_s: st.duracion_s });
        }
        pintarContexto();
        activarTab("chat");
      });

      row.append(lbl, slider, dbSpan, bPlay, bChat);
      cont.append(row);
    });
  }

  function pintarBiblioteca() {
    const lista = $("ms-bib-lista");
    const selStems = $("ms-stems-cancion");
    const canciones = estadoStudio?.canciones || [];
    const filtro = ($("ms-bib-buscar")?.value || "").trim().toLowerCase();

    if (selStems) {
      const prev = selStems.value;
      selStems.replaceChildren();
      const o0 = document.createElement("option");
      o0.value = "";
      o0.textContent = "Elige una canción de tu biblioteca…";
      selStems.append(o0);
      canciones.forEach((c) => {
        const o = document.createElement("option");
        o.value = c.id;
        o.textContent = `${c.titulo} (${fmtTiempo(c.duracion_s)})`;
        if (c.id === prev) o.selected = true;
        selStems.append(o);
      });
    }

    if (!lista) return;
    lista.replaceChildren();
    const filtradas = filtro
      ? canciones.filter((c) => `${c.titulo} ${c.estilo} ${c.lyrics}`.toLowerCase().includes(filtro))
      : canciones;
    if (!filtradas.length) {
      const p = document.createElement("p");
      p.textContent = "No hay canciones guardadas todavía.";
      lista.append(p);
      return;
    }
    filtradas.forEach((c) => lista.append(crearTarjetaCancion(c)));
  }

  function pintarMemoria() {
    const lbl = $("ms-memoria-resumen");
    if (!lbl) return;
    const mem = estadoStudio?.memoria;
    if (!mem) {
      lbl.textContent = "🧠 Memoria musical: lista para aprender tus gustos.";
      return;
    }
    const partes = [];
    const ests = (mem.estilos_favoritos || []).slice(0, 2).map((x) => x.nombre);
    if (ests.length) partes.push(ests.join(", "));
    const insts = (mem.instrumentos_favoritos || []).slice(0, 3);
    if (insts.length) partes.push(insts.join(", "));
    const temas = (mem.temas_favoritos || []).slice(0, 2).map((x) => x.nombre);
    if (temas.length) partes.push("temas: " + temas.join("/"));
    if (mem.total_voces_ia > 0) partes.push(`${mem.total_voces_ia} voz IA`);
    lbl.textContent = partes.length
      ? `🧠 Memoria musical: ${partes.join(" · ")}`
      : "🧠 Memoria musical: pide «hazme una canción» o dale a Sorpréndeme para crear una al azar.";
  }

  function pintarSesionesSelect() {
    const sel = $("ms-sesion-sel");
    if (!sel) return;
    sel.replaceChildren();
    (estadoStudio?.sesiones || []).forEach((s) => {
      const o = document.createElement("option");
      o.value = s.id;
      o.textContent = s.titulo || s.id;
      if (sesionActual && sesionActual.id === s.id) o.selected = true;
      sel.append(o);
    });
  }

  // ---------------- Polling de trabajos GPU
  function vigilarJob(jid, alTerminar) {
    jobActivoId = jid;
    if (pollTimer) clearInterval(pollTimer);
    mostrarProgreso(true, "Iniciando en RTX 5060…", 8, 0);
    setChip("Generando en GPU…", "cargando");

    const revisar = async () => {
      try {
        const j = await api("/v1/musica/trabajo?id=" + encodeURIComponent(jid));
        mostrarProgreso(true, j.fase || "Procesando…", j.porcentaje || 25, j.transcurrido_s || 0);
        if (j.estado === "listo") {
          clearInterval(pollTimer);
          pollTimer = null;
          jobActivoId = "";
          mostrarProgreso(false);
          await refrescarEstado();
          if (typeof alTerminar === "function") alTerminar(j.resultado);
          actualizarChipListo();
        } else if (j.estado === "error") {
          clearInterval(pollTimer);
          pollTimer = null;
          jobActivoId = "";
          mostrarProgreso(false);
          setChip("Error: " + (j.error || "Fallo en GPU"), "error");
        }
      } catch (err) {
        clearInterval(pollTimer);
        pollTimer = null;
        mostrarProgreso(false);
        setChip("Error de seguimiento: " + err.message, "error");
      }
    };
    revisar();
    pollTimer = setInterval(revisar, 1200);
  }

  // ---------------- Acciones API
  async function subirAudio(file) {
    const tk = await obtenerToken();
    const headers = {
      "Content-Type": "application/octet-stream",
      "X-Nombre": encodeURIComponent(file.name),
    };
    if (tk) headers.Authorization = "Bearer " + tk;
    const r = await fetch("/v1/musica/subir", { method: "POST", headers, body: file });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || "Error subiendo " + file.name);
    return j;
  }

  async function lanzarSeparacionStems(refId) {
    if (!refId) return;
    activarTab("stems");
    try {
      const modelo = $("ms-demucs-modelo")?.value || "htdemucs_6s";
      const r = await api("/v1/musica/stems", {
        cancion_id: refId.startsWith("song-") ? refId : "",
        upload_id: refId.startsWith("up-") ? refId : "",
        ruta: refId,
        modelo,
      });
      vigilarJob(r.job.id, (res) => {
        mixerStems = (res?.stems || []).map((s) => ({ ...s, db: 0, mute: false }));
        pintarMixer();
      });
    } catch (err) {
      setChip("Error stems: " + err.message, "error");
    }
  }

  async function enviarChatMusical(texto, extraOpts = {}) {
    if (jobActivoId) return;
    const msg = String(texto || "").trim();
    if (!msg) return;

    const payload = {
      sesion_id: sesionActual?.id || "",
      mensaje: msg,
      adjuntos: adjuntosPendientes.map((a) => a.id),
      pista_activa_id: pistaActiva?.id || "",
      voz_id: vozActiva?.id || "",
      modo_voz: $("ms-modo-voz")?.value || modoVoz,
      motor: $("ms-motor")?.value || "acestep",
      task_type: $("ms-task-type")?.value || "auto",
      duration: Number($("ms-duracion")?.value || 60),
      variaciones: Number($("ms-variaciones")?.value || 1),
      bpm: $("ms-bpm")?.value ? Number($("ms-bpm").value) : null,
      idioma: $("ms-idioma")?.value || "es",
      instrumental: Boolean($("ms-instrumental")?.checked),
      audio_cover_strength: Number($("ms-cover-fuerza")?.value || 0.85),
      track_name: $("ms-lego-track")?.value || "vocals",
      ...extraOpts,
    };

    try {
      const inp = $("ms-prompt");
      if (inp && !extraOpts.sorpresa) inp.value = "";
      adjuntosPendientes = [];
      pintarContexto();
      const r = await api("/v1/musica/chat", payload);
      if (r.sesion_id) {
        sesionActual = await api("/v1/musica/sesion?id=" + encodeURIComponent(r.sesion_id));
        pintarChat();
      }
      vigilarJob(r.job.id, (res) => {
        if (res?.sesion) {
          sesionActual = res.sesion;
          if (Array.isArray(res.canciones) && res.canciones.length) {
            pistaActiva = res.canciones[0];
          }
          pintarContexto();
          pintarChat();
        }
      });
    } catch (err) {
      setChip("Error: " + err.message, "error");
    }
  }

  $("ms-form-chat")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const texto = ($("ms-prompt")?.value || "").trim();
    if (!texto) return;
    await enviarChatMusical(texto);
  });

  $("ms-sorprendeme-btn")?.addEventListener("click", async () => {
    activarTab("chat");
    await enviarChatMusical("Sorpréndeme con una canción al azar usando mi memoria musical", { sorpresa: true });
  });

  $("ms-memoria-limpiar")?.addEventListener("click", async () => {
    try {
      await api("/v1/musica/memoria", { accion: "limpiar" });
      await refrescarEstado();
      setChip("Memoria musical reiniciada", "listo");
    } catch (err) {
      setChip("Error memoria: " + err.message, "error");
    }
  });

  $("ms-prompt")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("ms-form-chat")?.requestSubmit();
    }
  });

  $("ms-adjuntar-btn")?.addEventListener("click", () => $("ms-file-input")?.click());
  $("ms-file-input")?.addEventListener("change", async (e) => {
    const files = [...(e.target.files || [])];
    e.target.value = "";
    if (!files.length) return;
    setChip(`Subiendo ${files.length} audio(s)…`, "cargando");
    try {
      for (const f of files) {
        const up = await subirAudio(f);
        adjuntosPendientes.push({ id: up.id, nombre: up.nombre, duracion_s: up.duracion_s });
      }
      pintarContexto();
      actualizarChipListo();
    } catch (err) {
      setChip("Error al subir: " + err.message, "error");
    }
  });

  $("ms-voz-btn")?.addEventListener("click", () => activarTab("voces"));
  $("ms-sel-voz-rapida")?.addEventListener("change", (e) => {
    const vid = e.target.value;
    vozActiva = (estadoStudio?.voces || []).find((v) => v.id === vid) || null;
    pintarContexto();
  });
  $("ms-modo-voz")?.addEventListener("change", (e) => {
    modoVoz = e.target.value || "timbre";
    pintarContexto();
  });

  $("ms-nueva-sesion")?.addEventListener("click", async () => {
    try {
      sesionActual = await api("/v1/musica/sesion", { titulo: "Nueva sesión musical" });
      pistaActiva = null;
      adjuntosPendientes = [];
      await refrescarEstado();
      pintarContexto();
      pintarChat();
    } catch (err) {
      setChip("Error: " + err.message, "error");
    }
  });

  $("ms-sesion-sel")?.addEventListener("change", async (e) => {
    const sid = e.target.value;
    if (!sid) return;
    try {
      sesionActual = await api("/v1/musica/sesion?id=" + encodeURIComponent(sid));
      pistaActiva = (estadoStudio?.canciones || []).find((c) => c.id === sesionActual.pista_activa_id) || null;
      pintarContexto();
      pintarChat();
    } catch (err) {
      setChip("Error sesión: " + err.message, "error");
    }
  });

  // Crear Voz IA (Voice Design)
  $("ms-form-disenar-voz")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (jobActivoId) return;
    try {
      const r = await api("/v1/musica/voz", {
        modo: "disenar",
        nombre: $("ms-voz-nombre").value.trim() || "Mi Voz IA",
        descripcion: $("ms-voz-desc").value.trim(),
        texto: $("ms-voz-texto").value.trim(),
        idioma: $("ms-voz-idioma").value || "es",
      });
      vigilarJob(r.job.id, (res) => {
        if (res?.voz) {
          vozActiva = res.voz;
          pintarContexto();
          pintarVoces();
        }
      });
    } catch (err) {
      setChip("Error voz IA: " + err.message, "error");
    }
  });

  // Clonar Voz IA (Voice Clone)
  let clonRefUpload = null;
  $("ms-clon-subir-btn")?.addEventListener("click", () => $("ms-clon-file")?.click());
  $("ms-clon-file")?.addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setChip("Subiendo muestra vocal…", "cargando");
    try {
      clonRefUpload = await subirAudio(f);
      if ($("ms-clon-estado")) $("ms-clon-estado").textContent = `Muestra lista: ${clonRefUpload.nombre} (${fmtTiempo(clonRefUpload.duracion_s)})`;
      actualizarChipListo();
    } catch (err) {
      setChip("Error muestra: " + err.message, "error");
    }
  });

  $("ms-form-clonar-voz")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (jobActivoId) return;
    if (!clonRefUpload) {
      setChip("Primero sube un audio de referencia (3–15 s).", "error");
      return;
    }
    try {
      const r = await api("/v1/musica/voz", {
        modo: "clonar",
        nombre: $("ms-clon-nombre").value.trim() || "Voz Clonada",
        ref_audio_id: clonRefUpload.id,
        ref_text: $("ms-clon-ref-texto").value.trim(),
        texto: $("ms-clon-texto").value.trim(),
        idioma: $("ms-clon-idioma").value || "es",
      });
      vigilarJob(r.job.id, (res) => {
        if (res?.voz) {
          vozActiva = res.voz;
          pintarContexto();
          pintarVoces();
        }
      });
    } catch (err) {
      setChip("Error clonación: " + err.message, "error");
    }
  });

  // Separación Demucs desde pestaña Stems
  $("ms-separar-btn")?.addEventListener("click", () => {
    const cid = $("ms-stems-cancion")?.value;
    if (cid) lanzarSeparacionStems(cid);
  });
  $("ms-stems-subir-btn")?.addEventListener("click", () => $("ms-stems-file")?.click());
  $("ms-stems-file")?.addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    try {
      setChip("Subiendo canción para Demucs…", "cargando");
      const up = await subirAudio(f);
      lanzarSeparacionStems(up.id);
    } catch (err) {
      setChip("Error subida: " + err.message, "error");
    }
  });

  $("ms-mezclar-btn")?.addEventListener("click", async () => {
    if (!mixerStems.length) return;
    setChip("Masterizando mezcla multipista…", "cargando");
    try {
      const r = await api("/v1/musica/mezclar", {
        titulo: $("ms-mix-titulo")?.value.trim() || "Mezcla Master",
        reverb_vocal: Boolean($("ms-mix-reverb")?.checked),
        pistas: mixerStems.map((s) => ({ ruta: s.ruta, nombre: s.nombre, db: s.db || 0, mute: Boolean(s.mute) })),
      });
      await refrescarEstado();
      if (r.cancion) {
        pistaActiva = r.cancion;
        reproducirTrack(r.cancion);
      }
      actualizarChipListo();
    } catch (err) {
      setChip("Error mezcla: " + err.message, "error");
    }
  });

  $("ms-liberar-vram")?.addEventListener("click", async () => {
    try {
      await api("/v1/musica/vram/liberar", {});
      setChip("VRAM liberada (RTX 5060 libre)", "listo");
    } catch (err) {
      setChip("Error VRAM: " + err.message, "error");
    }
  });

  $("ms-bib-buscar")?.addEventListener("input", () => pintarBiblioteca());

  async function refrescarEstado() {
    try {
      estadoStudio = await api("/v1/musica");
      actualizarChipListo();
      pintarMemoria();
      pintarSesionesSelect();
      pintarVoces();
      pintarBiblioteca();
      if (!sesionActual) {
        if (estadoStudio.sesiones && estadoStudio.sesiones.length) {
          sesionActual = await api("/v1/musica/sesion?id=" + encodeURIComponent(estadoStudio.sesiones[0].id));
        } else {
          sesionActual = await api("/v1/musica/sesion", { titulo: "Sesión principal" });
        }
        pistaActiva = (estadoStudio.canciones || []).find((c) => c.id === sesionActual.pista_activa_id) || null;
        pintarContexto();
        pintarChat();
      }
    } catch (err) {
      setChip("Sin conexión con Música Studio: " + err.message, "error");
    }
  }

  window.matickMusica = {
    actualizar: refrescarEstado,
    definirToken(tk) {
      token = String(tk || "");
      if (token) sessionStorage.setItem("matick_musica_token", token);
      refrescarEstado();
    },
  };

  if (document.body.classList.contains("musica-standalone")) {
    refrescarEstado();
  }
}
