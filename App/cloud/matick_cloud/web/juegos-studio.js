// Matick Creador de Videojuegos 3D — Interfaz integrada en Matick Studio LM.
// Conecta Diseño GDD + Blender 5.3 + Música Studio (ACE-Step) + Voces Neurales + Motor 3D Three.js + NPCs IA.
const vistaRoot = document.getElementById("view-juegos-studio");

if (vistaRoot) {
  const $ = (id) => document.getElementById(id);
  let token = "";
  let estadoActual = null;
  let pollTimer = null;
  let tabActiva = "crear";
  let coverCache = new Map();

  const PRESETS = {
    battle_royale: {
      genero: "battle_royale",
      prompt: "Crea un videojuego Battle Royale 3D táctico estilo PUBG Mobile Crónicas Árticas: mapa abierto de día con colinas, casas con techos de terracota, Caballo Espectral montable, Portal Azul dimensional, rifles ACE32 y UZI con mira Punto Rojo/Holo/6x, granadas de humo y fragmentación, cajas de botín con humo verde, escuadra de 4 con voces en español e IA jugadora en vivo.",
    },
    survival_horror: {
      genero: "survival_horror",
      prompt: "Crea un videojuego 3D de survival horror en tercera persona estilo Resident Evil 2: comisaría nocturna bajo la lluvia, linterna táctica, estatua central, tres medallones secretos, criaturas acechadoras, sobrevivientes con IA y voz en español, y banda sonora tensa.",
    },
    rpg_fantasia: {
      genero: "rpg_fantasia",
      prompt: "Crea un videojuego RPG de acción y fantasía 3D estilo Skyrim de noche: aldea nórdica nevada con cabañas iluminadas, brújula superior, espada y hechizo de fuego, draugr en ruinas del norte y aldeanos NPC con IA con los que pueda hablar por texto y voz en español.",
    },
    accion_scifi: {
      genero: "accion_scifi",
      prompt: "Crea un videojuego 3D de acción sci-fi cyberpunk en una estación espacial oscura con neón, rifle de plasma, centinelas mecánicos, androide ingeniero con IA conversacional, banda sonora synthwave y voces en español.",
    },
    aventura_3d: {
      genero: "aventura_3d",
      prompt: "Crea un videojuego 3D de aventura y misterio en un templo antiguo mexicano entre la niebla con antorchas, tres reliquias de jade, guardianes de obsidiana, arqueóloga aliada con IA y voz, y música mística.",
    },
  };

  async function obtenerToken() {
    if (token) return token;
    try {
      const r = await fetch("/app/session.json", { cache: "no-store" });
      if (r.ok) {
        const j = await r.json();
        token = j.token || "";
      }
    } catch { /* modo estático */ }
    return token;
  }

  async function api(ruta, cuerpo) {
    const tk = await obtenerToken();
    const opts = { headers: { Accept: "application/json" }, cache: "no-store" };
    if (tk) opts.headers.Authorization = "Bearer " + tk;
    if (cuerpo !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(cuerpo);
    }
    const r = await fetch(ruta, opts);
    if (r.status === 401) token = "";
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "HTTP " + r.status);
    return j;
  }

  async function cargarImagenAuth(url, imgEl) {
    if (!url || !imgEl) return;
    if (coverCache.has(url)) {
      imgEl.src = coverCache.get(url);
      return;
    }
    try {
      const tk = await obtenerToken();
      const headers = tk ? { Authorization: "Bearer " + tk } : {};
      const r = await fetch(url, { headers, cache: "no-store" });
      if (!r.ok) return;
      const blob = await r.blob();
      const objUrl = URL.createObjectURL(blob);
      coverCache.set(url, objUrl);
      imgEl.src = objUrl;
    } catch { /* ignore */ }
  }

  function setTab(nombre) {
    tabActiva = nombre;
    for (const b of vistaRoot.querySelectorAll(".jgs-tab")) {
      b.setAttribute("aria-selected", String(b.dataset.jgsTab === nombre));
    }
    for (const p of vistaRoot.querySelectorAll(".jgs-panel")) {
      p.hidden = p.dataset.jgsPanel !== nombre;
    }
  }

  function pintarMotores(motores) {
    const strip = $("jgs-motores-strip");
    if (!strip || !motores) return;
    const items = [
      ["Blender 5.3 · 3D", Boolean(motores.blender)],
      ["FreeCAD 1.1.4 · CAD", Boolean(motores.freecad)],
      ["Música ACE-Step", Boolean(motores.musica_acestep)],
      ["Voces Neurales", Boolean(motores.voz_neural)],
      ["Motor 3D Three.js", Boolean(motores.motor_3d)],
    ];
    strip.replaceChildren();
    for (const [nom, ok] of items) {
      const sp = document.createElement("span");
      sp.className = "jgs-chip";
      sp.dataset.ok = ok ? "1" : "0";
      sp.textContent = (ok ? "✓ " : "○ ") + nom;
      strip.appendChild(sp);
    }
  }

  function abrirEnReproductor(juego) {
    const wrap = $("jgs-embed-wrap");
    const frame = $("jgs-embed-frame");
    const title = $("jgs-embed-title");
    const full = $("jgs-embed-full");
    if (!wrap || !frame || !juego) return;
    setTab("biblioteca");
    title.textContent = "🎮 Jugando: " + (juego.titulo || juego.id);
    frame.src = juego.url_jugar;
    if (full) full.href = juego.url_jugar;
    wrap.hidden = false;
    wrap.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function cerrarReproductor() {
    const wrap = $("jgs-embed-wrap");
    const frame = $("jgs-embed-frame");
    if (frame) frame.src = "about:blank";
    if (wrap) wrap.hidden = true;
  }

  function pintarBiblioteca(juegos) {
    const grid = $("jgs-juegos-grid");
    const tabCount = $("jgs-tab-count");
    if (tabCount) tabCount.textContent = `🕹️ Mis Juegos (${juegos.length})`;
    if (!grid) return;
    grid.replaceChildren();
    if (!juegos.length) {
      const div = document.createElement("div");
      div.className = "jgs-empty";
      div.textContent = "Todavía no creas ningún videojuego 3D. Elige una plantilla arriba o escribe «Crea un juego…» en Chat o Trabajo.";
      grid.appendChild(div);
      return;
    }

    for (const jg of juegos) {
      const card = document.createElement("article");
      card.className = "jgs-card";

      const img = document.createElement("img");
      img.className = "jgs-cover";
      img.alt = jg.titulo || "Portada del videojuego";
      cargarImagenAuth(jg.url_portada, img);

      const body = document.createElement("div");
      body.className = "jgs-card-body";
      const h3 = document.createElement("h3");
      h3.textContent = jg.titulo || jg.id;
      const p = document.createElement("p");
      p.textContent = jg.subtitulo || jg.genero_nombre || "";

      const pills = document.createElement("div");
      pills.className = "jgs-meta-pills";
      const pipe = jg.resumen_pipeline || {};
      const m3d = String(pipe.motor_3d || "blender");
      const tag3d = m3d === "freecad" ? "FreeCAD" : (m3d === "mixto" ? "FreeCAD+Blender" : "Blender");
      const metas = [
        jg.genero_nombre || jg.genero,
        `🧊 ${jg.total_assets_3d || pipe.modelos_3d_total || 0} GLB (${tag3d})`,
        ...(Number(pipe.archivos_cad_total) > 0 ? [`📐 ${pipe.archivos_cad_total} CAD`] : []),
        pipe.acestep_usado ? "🎵 ACE-Step" : "🎵 Ambiente",
        `🎙 ${pipe.voces_total || 0} voces`,
        `🧠 ${jg.total_npcs || 0} NPCs IA`,
      ];
      for (const m of metas) {
        const sp = document.createElement("span");
        sp.className = "jgs-pill";
        sp.textContent = m;
        pills.appendChild(sp);
      }

      const actions = document.createElement("div");
      actions.className = "jgs-card-actions";

      const btnPlay = document.createElement("button");
      btnPlay.type = "button";
      btnPlay.className = "primary";
      btnPlay.textContent = "▶ Jugar aquí";
      btnPlay.addEventListener("click", () => abrirEnReproductor(jg));

      const btnFull = document.createElement("a");
      btnFull.className = "ghost";
      btnFull.href = jg.url_jugar;
      btnFull.target = "_blank";
      btnFull.rel = "noopener";
      btnFull.textContent = "⛶ Ventana";

      const btnDir = document.createElement("button");
      btnDir.type = "button";
      btnDir.className = "ghost";
      btnDir.textContent = "📂 Carpeta";
      btnDir.addEventListener("click", async () => {
        try { await api("/v1/juegos-studio/abrir-carpeta", { id: jg.id }); }
        catch (err) { alert("No pude abrir la carpeta: " + err.message); }
      });

      const btnEdit = document.createElement("button");
      btnEdit.type = "button";
      btnEdit.className = "ghost";
      btnEdit.textContent = "✨ Mejorar";

      const btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.className = "ghost";
      btnDel.textContent = "🗑";
      btnDel.title = "Borrar videojuego";
      btnDel.addEventListener("click", async () => {
        if (!window.confirm(`¿Borrar «${jg.titulo}» del disco?`)) return;
        try {
          await api("/v1/juegos-studio/borrar", { id: jg.id });
          await actualizar();
        } catch (err) { alert("Error al borrar: " + err.message); }
      });

      // Caja rápida de mejoras (añadir NPC IA, cambiar clima, regenerar 3D)
      const editBox = document.createElement("div");
      editBox.className = "jgs-mejorar-box";
      editBox.hidden = true;
      editBox.innerHTML = `
        <div class="jgs-mejorar-row">
          <input type="text" class="jgs-npc-new-nom" placeholder="Nuevo NPC (ej. Aldeano Luis)">
          <select class="jgs-clima-sel" aria-label="Clima">
            <option value="">Clima sin cambio</option>
            <option value="lluvia">🌧 Lluvia</option>
            <option value="nieve">❄ Nieve</option>
            <option value="niebla">🌫 Niebla</option>
            <option value="brasas">🔥 Brasas</option>
            <option value="despejado">✨ Despejado</option>
          </select>
        </div>
        <div class="jgs-mejorar-row">
          <select class="jgs-re3d-motor" aria-label="Motor 3D">
            <option value="blender">Blender 5.3</option>
            <option value="freecad">FreeCAD 1.1.4 CAD</option>
            <option value="mixto">Mixto (FC+Bl)</option>
          </select>
          <button type="button" class="primary jgs-btn-aplicar">Aplicar mejora</button>
          <button type="button" class="ghost jgs-btn-re3d">🧊 Regenerar 3D</button>
        </div>
      `;
      btnEdit.addEventListener("click", () => { editBox.hidden = !editBox.hidden; });
      editBox.querySelector(".jgs-re3d-motor").value = ["blender", "freecad", "mixto"].includes(m3d) ? m3d : "blender";
      editBox.querySelector(".jgs-btn-aplicar").addEventListener("click", async () => {
        const nom = editBox.querySelector(".jgs-npc-new-nom").value.trim();
        const clima = editBox.querySelector(".jgs-clima-sel").value;
        const payload = { juego_id: jg.id };
        if (clima) payload.clima = clima;
        if (nom) payload.nuevo_npc = { nombre: nom, rol: "Aliado IA", voz: "dalia" };
        try {
          await api("/v1/juegos-studio/mejorar", payload);
          editBox.hidden = true;
          await actualizar();
        } catch (err) { alert("No pude aplicar la mejora: " + err.message); }
      });
      editBox.querySelector(".jgs-btn-re3d").addEventListener("click", async () => {
        try {
          const motor3d = editBox.querySelector(".jgs-re3d-motor").value || "blender";
          await api("/v1/juegos-studio/mejorar", { juego_id: jg.id, regenerar_3d: true, motor_3d: motor3d });
          await actualizar();
        } catch (err) { alert("No pude regenerar el 3D: " + err.message); }
      });

      actions.append(btnPlay, btnFull, btnDir, btnEdit, btnDel);
      body.append(h3, p, pills, actions, editBox);
      card.append(img, body);
      grid.appendChild(card);
    }
  }

  function mostrarProgreso(job) {
    const box = $("jgs-progreso");
    if (!box) return;
    if (!job) { box.hidden = true; return; }
    box.hidden = false;
    $("jgs-progreso-fase").textContent = job.fase || "Construyendo videojuego 3D…";
    $("jgs-progreso-pct").textContent = `${Math.max(4, Math.min(100, Number(job.porcentaje) || 0))}%`;
    $("jgs-progreso-barra").value = Math.max(4, Math.min(100, Number(job.porcentaje) || 0));
    const ul = $("jgs-progreso-log");
    if (ul) {
      ul.replaceChildren();
      for (const item of (job.log || []).slice(-6)) {
        const li = document.createElement("li");
        li.textContent = `[${item.t}s] ${item.msg}`;
        ul.appendChild(li);
      }
    }
  }

  function seguirJob(jid) {
    clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      try {
        const job = await api("/v1/juegos-studio/trabajo?id=" + encodeURIComponent(jid));
        mostrarProgreso(job);
        if (job.estado === "listo") {
          clearInterval(pollTimer);
          $("jgs-btn-crear").disabled = false;
          await actualizar();
          const jg = job.resultado?.juego;
          if (jg) abrirEnReproductor(jg);
        } else if (job.estado === "error") {
          clearInterval(pollTimer);
          $("jgs-btn-crear").disabled = false;
          $("jgs-progreso-fase").textContent = "Error: " + (job.error || "no se pudo completar");
        }
      } catch {
        clearInterval(pollTimer);
        $("jgs-btn-crear").disabled = false;
      }
    }, 900);
  }

  async function actualizar() {
    try {
      const est = await api("/v1/juegos-studio");
      estadoActual = est;
      pintarMotores(est.motores);
      pintarBiblioteca(est.juegos || []);
      if (est.jobs_activos?.length) {
        mostrarProgreso(est.jobs_activos[0]);
        seguirJob(est.jobs_activos[0].id);
      }
    } catch {
      /* servidor apagado en modo estático */
    }
  }

  // Enlazar eventos
  for (const b of vistaRoot.querySelectorAll(".jgs-tab")) {
    b.addEventListener("click", () => setTab(b.dataset.jgsTab));
  }
  for (const btn of vistaRoot.querySelectorAll(".jgs-preset-btn")) {
    btn.addEventListener("click", () => {
      const key = btn.dataset.jgsPreset;
      const p = PRESETS[key];
      if (!p) return;
      for (const x of vistaRoot.querySelectorAll(".jgs-preset-btn")) {
        x.dataset.activo = x === btn ? "1" : "0";
      }
      $("jgs-genero").value = p.genero;
      $("jgs-prompt").value = p.prompt;
    });
  }
  $("jgs-embed-close")?.addEventListener("click", cerrarReproductor);
  $("jgs-btn-refrescar")?.addEventListener("click", actualizar);

  window.addEventListener("message", (ev) => {
    if (ev.origin === window.location.origin && ev.data?.type === "matick-juego-cerrar") {
      cerrarReproductor();
    }
  });

  $("jgs-form-crear")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const prompt = $("jgs-prompt").value.trim();
    if (!prompt) return;
    $("jgs-btn-crear").disabled = true;
    try {
      const modo = $("jgs-modo").value;
      const motor3d = $("jgs-motor-3d")?.value || "blender";
      const res = await api("/v1/juegos-studio/crear", {
        prompt,
        genero: $("jgs-genero").value || "",
        modo,
        motor_3d: motor3d,
        usar_blender: motor3d !== "ninguno",
        usar_musica_ia: $("jgs-chk-musica").checked && modo !== "rapido",
        usar_voces: $("jgs-chk-voces").checked,
      });
      if (res.job?.id) {
        mostrarProgreso(res.job);
        seguirJob(res.job.id);
      }
    } catch (err) {
      $("jgs-btn-crear").disabled = false;
      mostrarProgreso({ fase: "Error: " + err.message, porcentaje: 100, log: [] });
    }
  });

  window.matickJuegosStudio = { actualizar, abrirEnReproductor };
}
