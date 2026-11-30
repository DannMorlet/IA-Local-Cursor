import { markdownAHtml } from "./markdown.mjs?v=20261109-excel";

const $ = id => document.getElementById(id);

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  return el;
}

/** Genera un logotipo vectorial limpio (sin reglas CSS inline por CSP). */
export function crearLogoFamilia(familia, etiqueta = "M", grande = false) {
  const fam = String(familia || "hf").toLowerCase();
  const box = document.createElement("span");
  box.className = "hub-brand-logo" + (grande ? " grande" : "");
  box.dataset.familia = fam;
  box.setAttribute("aria-hidden", "true");

  if (fam === "google") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22 });
    s.append(
      svgEl("path", { fill: "#4285F4", d: "M21.8 12.2c0-.7-.1-1.4-.2-2H12v3.9h5.5c-.2 1.2-.9 2.3-2 3v2.5h3.2c1.9-1.7 3.1-4.3 3.1-7.4z" }),
      svgEl("path", { fill: "#34A853", d: "M12 22c2.7 0 5-.9 6.7-2.4l-3.2-2.5c-.9.6-2.1 1-3.5 1-2.7 0-4.9-1.8-5.7-4.2H3v2.6C4.7 19.9 8.1 22 12 22z" }),
      svgEl("path", { fill: "#FBBC05", d: "M6.3 13.9c-.2-.6-.3-1.2-.3-1.9s.1-1.3.3-1.9V7.5H3C2.4 8.8 2 10.4 2 12s.4 3.2 1 4.5l3.3-2.6z" }),
      svgEl("path", { fill: "#EA4335", d: "M12 5.9c1.5 0 2.8.5 3.9 1.5l2.9-2.9C17 2.9 14.7 2 12 2 8.1 2 4.7 4.1 3 7.5l3.3 2.6C7.1 7.7 9.3 5.9 12 5.9z" }),
    );
    box.append(s);
    return box;
  }
  if (fam === "qwen") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "none" });
    s.append(
      svgEl("path", { stroke: "currentColor", "stroke-width": "2.1", "stroke-linejoin": "round", d: "M12 3.2 19.6 7.6v8.8L12 20.8l-7.6-4.4V7.6z" }),
      svgEl("circle", { cx: "12", cy: "11.5", r: "3.4", stroke: "currentColor", "stroke-width": "2" }),
      svgEl("path", { stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", d: "m14.4 13.9 2.6 2.6" }),
    );
    box.append(s);
    return box;
  }
  if (fam === "meta") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "none" });
    s.append(
      svgEl("path", { stroke: "currentColor", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round", d: "M3.5 14.2c0-3.7 2.2-6.7 4.6-6.7 1.8 0 3 1.4 3.9 3.2.9-1.8 2.1-3.2 3.9-3.2 2.4 0 4.6 3 4.6 6.7 0 2.1-1.3 3.3-3 3.3-1.8 0-3-1.4-5.5-5.6-2.5 4.2-3.7 5.6-5.5 5.6-1.7 0-3-1.2-3-3.3z" }),
    );
    box.append(s);
    return box;
  }
  if (fam === "nvidia") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "none" });
    s.append(
      svgEl("path", { stroke: "currentColor", "stroke-width": "2", "stroke-linejoin": "round", d: "M2.5 12S6.5 6 12 6s9.5 6 9.5 6-4 6-9.5 6S2.5 12 2.5 12z" }),
      svgEl("circle", { cx: "12", cy: "12", r: "2.8", fill: "currentColor" }),
    );
    box.append(s);
    return box;
  }
  if (fam === "deepseek") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "none" });
    s.append(
      svgEl("path", { stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round", d: "M4 13.5c0-4 3.5-7 8-7 3.5 0 6.2 1.8 7.5 4.4 1.1.3 2 .9 2 2.1 0 1.4-1.4 2.5-3 2.5-1.2 2.1-3.7 3-6.5 3-4.6 0-8-2.3-8-5z" }),
      svgEl("circle", { cx: "14.5", cy: "11.5", r: "1.1", fill: "currentColor" }),
    );
    box.append(s);
    return box;
  }
  if (fam === "liquid") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "none" });
    s.append(
      svgEl("path", { stroke: "currentColor", "stroke-width": "2.1", "stroke-linecap": "round", d: "M4 9c2.5-2.5 5.5-2.5 8 0s5.5 2.5 8 0" }),
      svgEl("path", { stroke: "currentColor", "stroke-width": "2.1", "stroke-linecap": "round", d: "M4 15c2.5-2.5 5.5-2.5 8 0s5.5 2.5 8 0" }),
    );
    box.append(s);
    return box;
  }
  if (fam === "tal") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "currentColor" });
    s.append(svgEl("path", { d: "M12 2.5c1.1 5.2 4.3 8.4 9.5 9.5-5.2 1.1-8.4 4.3-9.5 9.5-1.1-5.2-4.3-8.4-9.5-9.5 5.2-1.1 8.4-4.3 9.5-9.5z" }));
    box.append(s);
    return box;
  }
  if (fam === "matick") {
    const s = svgEl("svg", { viewBox: "0 0 24 24", width: grande ? 32 : 22, height: grande ? 32 : 22, fill: "none" });
    s.append(
      svgEl("path", { stroke: "currentColor", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round", d: "M5 18V6l7 7 7-7v12" }),
    );
    box.append(s);
    return box;
  }

  const txt = document.createElement("span");
  txt.textContent = String(etiqueta || "?").slice(0, 2).toUpperCase();
  box.append(txt);
  return box;
}

export function inferirFamiliaTexto(texto = "") {
  const t = String(texto).toLowerCase();
  if (/\btal\b|tal\.gguf/.test(t)) return "tal";
  if (/matick|morlet/.test(t)) return "matick";
  if (/gemma|google/.test(t)) return "google";
  if (/qwen|qwq|bartowski\/qwen/.test(t)) return "qwen";
  if (/deepseek/.test(t)) return "deepseek";
  if (/llama|muse-glimmer|meta-/.test(t)) return "meta";
  if (/nvidia|nemotron/.test(t)) return "nvidia";
  if (/lfm|liquid/.test(t)) return "liquid";
  return "hf";
}

function iconoSvgCapacidad(tipo, titulo) {
  const wrap = document.createElement("span");
  wrap.className = "explore-cap-ico";
  wrap.title = titulo;
  wrap.setAttribute("aria-label", titulo);
  const s = svgEl("svg", { viewBox: "0 0 24 24", width: 14, height: 14, fill: "none", stroke: "currentColor", "stroke-width": "1.9", "stroke-linecap": "round", "stroke-linejoin": "round" });
  if (tipo === "vision") {
    s.append(
      svgEl("path", { d: "M2 12s3.8-6.5 10-6.5S22 12 22 12s-3.8 6.5-10 6.5S2 12 2 12z" }),
      svgEl("circle", { cx: 12, cy: 12, r: 2.6 }),
    );
  } else if (tipo === "herramientas") {
    s.append(svgEl("path", { d: "M14.7 6.3a4 4 0 0 0-5.4 5.4l-5.6 5.6a2 2 0 1 0 2.8 2.8l5.6-5.6a4 4 0 0 0 5.4-5.4l-2.3 2.3-2.8-2.8 2.3-2.3Z" }));
  } else {
    s.append(
      svgEl("path", { d: "M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.6.6 1 1.4 1 2.2V16h6v-.3c0-.8.4-1.6 1-2.2A6 6 0 0 0 12 3z" }),
    );
  }
  wrap.append(s);
  return wrap;
}

function iconoVerificado() {
  const wrap = document.createElement("span");
  wrap.className = "explore-verified";
  wrap.title = "Publicador o cuantizador verificado";
  wrap.setAttribute("aria-label", "Verificado");
  const s = svgEl("svg", { viewBox: "0 0 24 24", width: 14, height: 14, fill: "none", stroke: "currentColor", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round" });
  s.append(
    svgEl("circle", { cx: 12, cy: 12, r: 9 }),
    svgEl("path", { d: "m8.5 12.5 2.4 2.3 4.8-5.1" }),
  );
  wrap.append(s);
  return wrap;
}

function tiempoRelativo(iso) {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "";
  const seg = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (seg < 3600) return "hace " + Math.max(1, Math.round(seg / 60)) + " min";
  const hrs = Math.round(seg / 3600);
  if (hrs < 48) return "hace " + hrs + " h";
  const dias = Math.round(hrs / 24);
  if (dias < 60) return "hace " + dias + " d";
  return new Date(t).toLocaleDateString("es-MX", { day: "numeric", month: "short" });
}

function fmtCompacto(n) {
  if (!Number.isFinite(n)) return "—";
  return Number(n).toLocaleString("es-MX");
}

function fmtSizeGB(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "Tamaño variable";
  const gb = bytes / 1073741824;
  if (gb >= 1) return gb.toFixed(2) + " GiB";
  return Math.round(bytes / 1048576) + " MiB";
}

export function inicializarExploradorHF({ api, secureAction, state, refreshModels, cambiarOrigenHub, selectModel, showMessage }) {
  const ex = {
    cargadoInicial: false,
    resultados: [],
    seleccionadoRepo: "",
    fichaActual: null,
    fichaReqId: 0,
    descargas: [],
    timerDescargas: 0,
    descargasVistas: new Map(),
  };

  function evaluarHardwareArchivo(file, mmprojFile) {
    const hw = state.hardwareHub || {};
    const vramGb = Number(hw.vram_gb) || 8;
    const ramGb = Number(hw.ram_gb) || 32;
    const totalBytes = (Number(file?.tamano) || 0) + (mmprojFile && $("hf-include-mmproj")?.checked ? (Number(mmprojFile.tamano) || 0) : 0);
    if (!totalBytes) {
      return { nivel: "info", texto: "Tamaño pendiente de confirmar · verifica tu VRAM y RAM disponibles." };
    }
    const gb = totalBytes / 1073741824;
    if (gb <= Math.max(1, vramGb - 1.1)) {
      return {
        nivel: "ok",
        texto: `Cabe completo en la GPU (${vramGb.toFixed(0)} GiB VRAM libres aprox.) · Rendimiento máximo`,
      };
    }
    if (gb <= vramGb + ramGb * 0.68) {
      return {
        nivel: "parcial",
        texto: `Se puede cargar parcialmente en la GPU (VRAM ${vramGb.toFixed(0)} GiB + RAM ${ramGb.toFixed(0)} GiB)`,
      };
    }
    return {
      nivel: "alerta",
      texto: `Excede la memoria recomendada (${gb.toFixed(1)} GiB vs ${vramGb.toFixed(0)} GiB VRAM + ${ramGb.toFixed(0)} GiB RAM)`,
    };
  }

  function modeloLocalInstalado(repo, archivo) {
    const repoCarpeta = String(repo || "").replace("/", "__").toLowerCase();
    const archivoBase = String(archivo || "").split("/").pop().toLowerCase();
    return (state.models || []).find(m => {
      const rel = String(m.relative_path || "").toLowerCase();
      return (repoCarpeta && rel.includes(repoCarpeta) && archivoBase && rel.endsWith(archivoBase))
        || (archivoBase && rel.endsWith("/" + archivoBase));
    }) || null;
  }

  function pintarLista(lista) {
    ex.resultados = Array.isArray(lista) ? lista : [];
    const box = $("hf-results");
    if (!box) return;
    box.replaceChildren();
    if (!ex.resultados.length) {
      const emp = document.createElement("div");
      emp.className = "empty";
      emp.textContent = "No encontré modelos GGUF con esa búsqueda.";
      box.append(emp);
      return;
    }

    for (const item of ex.resultados) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "explore-card" + (ex.seleccionadoRepo === item.repo ? " selected" : "");
      row.dataset.repo = item.repo;

      const logo = crearLogoFamilia(item.familia, item.titulo || item.repo, false);
      const mid = document.createElement("div");
      mid.className = "explore-card-main";

      const top = document.createElement("div");
      top.className = "explore-card-title";
      const tit = document.createElement("strong");
      tit.textContent = item.titulo || item.repo;
      top.append(tit);
      if (item.verificado) top.append(iconoVerificado());

      const desc = document.createElement("small");
      desc.className = "explore-card-desc";
      desc.textContent = item.resumen || item.repo;

      mid.append(top, desc);

      const right = document.createElement("div");
      right.className = "explore-card-side";
      const caps = document.createElement("div");
      caps.className = "explore-card-caps";
      if (item.vision) caps.append(iconoSvgCapacidad("vision", "Soporta visión / imágenes"));
      if (item.herramientas) caps.append(iconoSvgCapacidad("herramientas", "Soporta herramientas / llamadas a función"));
      if (item.razonamiento) caps.append(iconoSvgCapacidad("razonamiento", "Razonamiento"));
      const time = document.createElement("span");
      time.className = "explore-card-time";
      time.textContent = tiempoRelativo(item.actualizado) || (item.parametros ? item.parametros : "GGUF");
      right.append(caps, time);

      row.append(logo, mid, right);
      row.addEventListener("click", () => abrirFicha(item.repo, item));
      box.append(row);
    }
  }

  function marcarSeleccionado(repo) {
    ex.seleccionadoRepo = repo;
    document.querySelectorAll("#hf-results .explore-card").forEach(btn => {
      btn.classList.toggle("selected", btn.dataset.repo === repo);
    });
  }

  function pintarOpcionesDescarga(ficha) {
    const sel = $("hf-file-select");
    const hwBox = $("hf-hw-fit");
    const btnDesc = $("hf-download-btn");
    const mmWrap = $("hf-mmproj-wrap");
    const mmCheck = $("hf-include-mmproj");
    const mmLabel = $("hf-mmproj-label");
    const estadoLocal = $("hf-local-status");
    const goLocalBtn = $("hf-open-local-btn");
    if (!sel || !btnDesc) return;

    const archivos = Array.isArray(ficha?.archivos) ? ficha.archivos : [];
    const mmproj = archivos.find(a => a.proyector_vision);
    const modelos = archivos.filter(a => !a.proyector_vision);
    const candidatos = modelos.length ? modelos : archivos;

    sel.replaceChildren();
    if (!candidatos.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "Este repositorio no publica archivos .gguf compatibles";
      sel.append(opt);
      sel.disabled = true;
      btnDesc.disabled = true;
      btnDesc.textContent = "Sin GGUF disponible";
      if (mmWrap) mmWrap.hidden = true;
      if (hwBox) {
        hwBox.dataset.nivel = "alerta";
        hwBox.textContent = "No hay archivos GGUF descargables en la rama principal.";
      }
      return;
    }

    const prevSel = sel.dataset.repo === ficha.repo ? sel.value : "";
    sel.dataset.repo = ficha.repo || "";
    sel.disabled = false;
    for (const file of candidatos) {
      const opt = document.createElement("option");
      opt.value = file.archivo;
      const nombreCorto = file.archivo.split("/").pop();
      const partes = [
        "GGUF",
        file.cuantizacion || "Modelo",
        fmtSizeGB(file.tamano),
        file.recomendado ? "· Recomendado" : "",
        file.dividido ? "· Dividido" : "",
        nombreCorto !== file.archivo ? `(${nombreCorto})` : "",
      ].filter(Boolean);
      opt.textContent = partes.join("  ");
      sel.append(opt);
    }

    const defecto = candidatos.find(f => f.archivo === prevSel) || candidatos.find(f => f.recomendado) || candidatos[0];
    sel.value = defecto.archivo;

    const actualizarSeleccion = () => {
      const eleg = candidatos.find(f => f.archivo === sel.value) || candidatos[0];
      const usarMmproj = Boolean(mmproj && !eleg.proyector_vision);
      if (mmWrap && mmCheck && mmLabel) {
        mmWrap.hidden = !usarMmproj;
        if (usarMmproj) {
          mmLabel.textContent = `Incluir proyector de visión (${mmproj.archivo.split("/").pop()} · +${fmtSizeGB(mmproj.tamano)})`;
        }
      }
      const hwInfo = evaluarHardwareArchivo(eleg, usarMmproj ? mmproj : null);
      if (hwBox) {
        hwBox.dataset.nivel = hwInfo.nivel;
        hwBox.textContent = hwInfo.texto;
      }

      const existente = modeloLocalInstalado(ficha.repo, eleg.archivo);
      const enCurso = (ex.descargas || []).find(j => j.repo === ficha.repo && j.archivo === eleg.archivo && (j.estado === "descargando" || j.estado === "en_cola"));
      if (estadoLocal && goLocalBtn) {
        if (existente) {
          estadoLocal.hidden = false;
          estadoLocal.textContent = "✓ Ya instalado en «En este equipo»";
          goLocalBtn.hidden = false;
          goLocalBtn.onclick = () => {
            cambiarOrigenHub("equipo");
            if (selectModel && existente.chat_supported !== false) selectModel(existente.key);
          };
        } else {
          estadoLocal.hidden = true;
          goLocalBtn.hidden = true;
        }
      }

      let bytesTotales = Number(eleg.tamano) || 0;
      if (usarMmproj && mmCheck?.checked && Number(mmproj?.tamano)) {
        bytesTotales += Number(mmproj.tamano);
      }

      if (enCurso) {
        const pct = enCurso.total ? Math.min(100, (enCurso.bytes / enCurso.total) * 100) : 0;
        btnDesc.disabled = true;
        btnDesc.textContent = `Descargando ${pct.toFixed(0)}%…`;
      } else if (existente) {
        btnDesc.disabled = true;
        btnDesc.textContent = "✓ Descargado";
      } else {
        btnDesc.disabled = false;
        btnDesc.textContent = "⬇ Descargar " + fmtSizeGB(bytesTotales);
      }

      btnDesc.onclick = async () => {
        if (!state.token) {
          showMessage("Conecta Matick primero para descargar modelos.");
          return;
        }
        const listaBajar = [eleg];
        if (usarMmproj && mmCheck?.checked && mmproj && !modeloLocalInstalado(ficha.repo, mmproj.archivo)) {
          listaBajar.push(mmproj);
        }
        btnDesc.disabled = true;
        try {
          for (const itemBajar of listaBajar) {
            await secureAction(
              "/v1/models/download",
              { repo: ficha.repo, archivo: itemBajar.archivo },
              "model.download",
              `descargar ${itemBajar.archivo} de ${ficha.repo} (${fmtSizeGB(itemBajar.tamano)}) en modelos\\descargas`,
              { alwaysAsk: true },
            );
          }
          showMessage("Descarga iniciada en modelos\\descargas: " + eleg.archivo.split("/").pop());
          await refrescarDescargas(true);
        } catch (err) {
          showMessage(err.message);
        } finally {
          actualizarSeleccion();
        }
      };
    };

    sel.onchange = actualizarSeleccion;
    if (mmCheck) mmCheck.onchange = actualizarSeleccion;
    actualizarSeleccion();
  }

  function pintarFicha(ficha, cargando = false) {
    const emptyBox = $("hf-detail-empty");
    const content = $("hf-detail-content");
    if (!content || !emptyBox) return;

    if (!ficha) {
      emptyBox.hidden = false;
      content.hidden = true;
      return;
    }

    emptyBox.hidden = true;
    content.hidden = false;

    const logoWrap = $("hf-detail-logo");
    if (logoWrap) {
      logoWrap.replaceChildren(crearLogoFamilia(ficha.familia, ficha.titulo || ficha.repo, true));
    }
    const titleEl = $("hf-detail-title");
    if (titleEl) {
      titleEl.replaceChildren();
      const span = document.createElement("span");
      span.textContent = ficha.titulo || ficha.repo;
      titleEl.append(span);
      if (ficha.verificado) titleEl.append(iconoVerificado());
    }
    const repoEl = $("hf-detail-repo");
    if (repoEl) repoEl.textContent = ficha.repo;

    const webLink = $("hf-detail-web");
    if (webLink) webLink.href = ficha.url_web || ("https://huggingface.co/" + ficha.repo);

    const statsEl = $("hf-detail-stats");
    if (statsEl) {
      statsEl.replaceChildren();
      const piezas = [
        { txt: "↓ " + fmtCompacto(ficha.descargas), cls: "" },
        { txt: "☆ " + fmtCompacto(ficha.me_gusta), cls: "" },
        ficha.recomendado ? { txt: "✓ Recomendado por el equipo", cls: "accent" } : null,
        ficha.actualizado ? { txt: "Actualizado " + tiempoRelativo(ficha.actualizado), cls: "" } : null,
      ].filter(Boolean);
      for (const p of piezas) {
        const sp = document.createElement("span");
        sp.className = "explore-stat" + (p.cls ? " " + p.cls : "");
        sp.textContent = p.txt;
        statsEl.append(sp);
      }
    }

    const summaryEl = $("hf-detail-summary");
    if (summaryEl) {
      summaryEl.textContent = ficha.resumen || (cargando ? "Cargando descripción y archivos desde Hugging Face…" : "Modelo GGUF compatible con llama.cpp en Matick Studio LM.");
    }

    const specsEl = $("hf-detail-specs");
    if (specsEl) {
      specsEl.replaceChildren();
      const addSpec = (lbl, val) => {
        if (!val) return;
        const card = document.createElement("div");
        card.className = "explore-spec-pill";
        const k = document.createElement("span");
        k.className = "explore-spec-k";
        k.textContent = lbl;
        const v = document.createElement("strong");
        v.textContent = val;
        card.append(k, v);
        specsEl.append(card);
      };
      addSpec("Parámetros", ficha.parametros || "GGUF");
      addSpec("Arquitectura", ficha.arquitectura || "Compatible llama.cpp");
      if (ficha.contexto) addSpec("Contexto", Number(ficha.contexto).toLocaleString("es-MX") + " tokens");
      addSpec("Formatos", ficha.formato || "GGUF");
    }

    const capsEl = $("hf-detail-caps");
    if (capsEl) {
      capsEl.replaceChildren();
      const funcs = [];
      if (ficha.vision) funcs.push(["vision", "Visión"]);
      if (ficha.herramientas) funcs.push(["herramientas", "Herramientas"]);
      if (ficha.razonamiento) funcs.push(["razonamiento", "Razonamiento"]);
      if (!funcs.length) funcs.push(["chat", "Texto / Chat"]);
      for (const [k, label] of funcs) {
        const chip = document.createElement("span");
        chip.className = "explore-func-pill";
        if (k !== "chat") chip.append(iconoSvgCapacidad(k, label));
        const tx = document.createElement("span");
        tx.textContent = label;
        chip.append(tx);
        capsEl.append(chip);
      }
    }

    if (cargando) {
      const sel = $("hf-file-select");
      if (sel) {
        sel.replaceChildren(Object.assign(document.createElement("option"), { textContent: "Leyendo cuantizaciones GGUF disponibles…", value: "" }));
        sel.disabled = true;
      }
      const btn = $("hf-download-btn");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Cargando opciones…";
      }
    } else {
      pintarOpcionesDescarga(ficha);
    }

    const readmeBox = $("hf-detail-readme");
    if (readmeBox) {
      if (cargando) {
        readmeBox.textContent = "Cargando README desde Hugging Face…";
      } else if (ficha.readme_md) {
        readmeBox.innerHTML = markdownAHtml(ficha.readme_md);
      } else {
        readmeBox.textContent = "Este repositorio no incluye un archivo README.md adicional o está resumido en Detalles.";
      }
    }
  }

  async function abrirFicha(repo, preliminar = null, refrescar = false) {
    marcarSeleccionado(repo);
    const reqId = ++ex.fichaReqId;
    if (preliminar) {
      pintarFicha(preliminar, true);
    }
    try {
      const data = await api(`/v1/models/hf?accion=ficha&repo=${encodeURIComponent(repo)}&refrescar=${refrescar ? "1" : "0"}`);
      if (reqId !== ex.fichaReqId) return;
      ex.fichaActual = data;
      pintarFicha(data, false);
    } catch (err) {
      if (reqId !== ex.fichaReqId) return;
      const readmeBox = $("hf-detail-readme");
      if (readmeBox) readmeBox.textContent = "No pude consultar la ficha completa: " + err.message;
      const hwBox = $("hf-hw-fit");
      if (hwBox) {
        hwBox.dataset.nivel = "alerta";
        hwBox.textContent = err.message;
      }
    }
  }

  async function cargarRecomendados(refrescar = false) {
    if (!state.token) return;
    const box = $("hf-results");
    const listTitle = $("hf-list-title");
    if (listTitle) listTitle.textContent = "Recomendados por el equipo";
    if (box && !ex.resultados.length) {
      box.replaceChildren(Object.assign(document.createElement("div"), { className: "empty", textContent: "Cargando modelos recomendados…" }));
    }
    try {
      const orden = $("hf-sort")?.value || "recomendado";
      const data = orden === "recomendado"
        ? await api("/v1/models/hf?accion=recomendados&refrescar=" + (refrescar ? "1" : "0"))
        : await api(`/v1/models/hf?accion=buscar&q=&orden=${encodeURIComponent(orden)}`);
      ex.cargadoInicial = true;
      pintarLista(data.resultados || []);
      if (data.resultados?.length) {
        const elegir = data.resultados.find(x => x.repo === ex.seleccionadoRepo) || data.resultados[0];
        abrirFicha(elegir.repo, elegir, refrescar);
      }
    } catch (err) {
      if (box) box.replaceChildren(Object.assign(document.createElement("div"), { className: "empty", textContent: err.message }));
    }
  }

  async function buscarHF() {
    if (!state.token) {
      showMessage("Conecta Matick primero para buscar en Hugging Face.");
      return;
    }
    const q = ($("hf-query")?.value || "").trim();
    const orden = $("hf-sort")?.value || "recomendado";
    const listTitle = $("hf-list-title");
    if (!q) {
      await cargarRecomendados(false);
      return;
    }
    if (listTitle) listTitle.textContent = `Resultados para «${q}»`;
    const btn = $("hf-search");
    const box = $("hf-results");
    if (box) box.replaceChildren(Object.assign(document.createElement("div"), { className: "empty", textContent: "Buscando en Hugging Face…" }));
    if (btn) btn.disabled = true;
    try {
      const data = await api(`/v1/models/hf?accion=buscar&q=${encodeURIComponent(q)}&orden=${encodeURIComponent(orden)}`);
      pintarLista(data.resultados || []);
      if (data.resultados?.length) {
        const primero = data.resultados[0];
        abrirFicha(primero.repo, primero, false);
      } else {
        pintarFicha(null, false);
      }
    } catch (err) {
      if (box) box.replaceChildren(Object.assign(document.createElement("div"), { className: "empty", textContent: err.message }));
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderDescargas(list) {
    ex.descargas = Array.isArray(list) ? list : [];
    const box = $("hf-downloads");
    const toggleBtn = $("hub-downloads-toggle");
    const countEl = $("hub-downloads-count");
    const drawer = $("hf-downloads-drawer");
    const activas = ex.descargas.filter(j => j.estado === "descargando" || j.estado === "en_cola");

    if (countEl) {
      countEl.textContent = String(activas.length || ex.descargas.length);
      countEl.hidden = ex.descargas.length === 0;
    }
    if (toggleBtn) {
      toggleBtn.classList.toggle("activo", activas.length > 0);
    }
    if (drawer && activas.length > 0) {
      drawer.hidden = false;
    }

    if (!box) return;
    box.replaceChildren();
    if (!ex.descargas.length) {
      box.append(Object.assign(document.createElement("div"), { className: "empty", textContent: "Aún no hay descargas registradas en esta sesión." }));
      return;
    }

    const labels = { en_cola: "En cola", descargando: "Descargando", completado: "Completada", error: "Error", cancelado: "Cancelada" };
    for (const job of ex.descargas) {
      const row = document.createElement("div");
      row.className = "model-row hf-job";
      const name = document.createElement("strong");
      name.textContent = job.archivo;
      const detail = document.createElement("small");
      const pct = job.total ? Math.min(100, (job.bytes / job.total) * 100) : 0;
      detail.textContent = (labels[job.estado] || job.estado)
        + " · " + job.repo
        + " · " + fmtSizeGB(job.bytes) + (job.total ? " de " + fmtSizeGB(job.total) + " (" + pct.toFixed(0) + "%)" : "")
        + (job.estado === "descargando" && job.velocidad ? " · " + (job.velocidad / 1048576).toFixed(1) + " MiB/s" : "")
        + (job.error ? " · " + job.error : "")
        + (job.estado === "completado" ? " · en modelos\\" + job.destino.replace(/\//g, "\\") : "");
      row.append(name, detail);

      if (job.estado === "descargando" || job.estado === "en_cola") {
        const bar = document.createElement("progress");
        bar.max = 100;
        bar.value = pct;
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "ghost";
        cancel.textContent = "Cancelar";
        cancel.addEventListener("click", async () => {
          try { await api("/v1/models/download", { cancelar: job.id }); } catch (err) { showMessage(err.message); }
          refrescarDescargas(true);
        });
        row.append(bar, cancel);
      }
      box.append(row);
    }

    if (ex.fichaActual && !$("hf-detail-content")?.hidden && !$("hub-panel-descubrir")?.hidden) {
      pintarOpcionesDescarga(ex.fichaActual);
    }
  }

  async function refrescarDescargas(forzar = false) {
    if (!state.token) return;
    window.clearTimeout(ex.timerDescargas);
    try {
      const data = await api("/v1/models/hf?accion=estado");
      const lista = data.descargas || [];
      let recienTerminado = false;
      for (const job of lista) {
        if (job.estado === "completado" && ex.descargasVistas.has(job.id) && ex.descargasVistas.get(job.id) !== "completado") {
          recienTerminado = true;
          showMessage("Modelo descargado: " + job.archivo);
        }
        ex.descargasVistas.set(job.id, job.estado);
      }
      renderDescargas(lista);
      if (recienTerminado || forzar) {
        if (recienTerminado && refreshModels) await refreshModels();
      }
      if (lista.some(j => j.estado === "descargando" || j.estado === "en_cola")) {
        ex.timerDescargas = window.setTimeout(() => refrescarDescargas(false), 1400);
      }
    } catch { /* reintento silencioso */ }
  }

  $("hf-form")?.addEventListener("submit", event => {
    event.preventDefault();
    buscarHF();
  });
  $("hf-sort")?.addEventListener("change", () => {
    if (($("hf-query")?.value || "").trim()) buscarHF();
    else cargarRecomendados(false);
  });
  $("hf-refresh-rec")?.addEventListener("click", () => {
    if (($("hf-query")?.value || "").trim()) buscarHF();
    else cargarRecomendados(true);
  });
  $("hf-query")?.addEventListener("search", () => {
    if (!($("hf-query")?.value || "").trim()) cargarRecomendados(false);
  });
  $("hub-downloads-toggle")?.addEventListener("click", () => {
    const dr = $("hf-downloads-drawer");
    if (!dr) return;
    dr.hidden = !dr.hidden;
    if (!dr.hidden) refrescarDescargas(false);
  });
  $("hf-downloads-close")?.addEventListener("click", () => {
    const dr = $("hf-downloads-drawer");
    if (dr) dr.hidden = true;
  });

  const apiPublico = {
    entrar() {
      if (!ex.cargadoInicial && state.token) cargarRecomendados(false);
      else if (ex.fichaActual) pintarFicha(ex.fichaActual, false);
    },
    abrirRepo(repo) {
      if (cambiarOrigenHub) cambiarOrigenHub("descubrir");
      abrirFicha(repo, { repo, titulo: repo.split("/").pop(), familia: inferirFamiliaTexto(repo), verificado: true }, false);
    },
    refrescarDescargas,
  };
  window.matickExplorar = apiPublico;
  return apiPublico;
}
