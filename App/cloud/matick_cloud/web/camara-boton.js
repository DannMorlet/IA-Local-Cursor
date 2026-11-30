// Botones de cámaras en la barra lateral y sección Configuración → Cámaras.
// 1) #webcam-rail: Cámara Web (Principal), autodetectada por USB/DirectShow.
// 2) #camara-rail: Cámara de vigilancia (Steren), RTSP/ONVIF en la red local.
const botonWebcam = document.getElementById("webcam-rail");
const botonVig = document.getElementById("camara-rail");
let token = "";
let webcamActiva = false;
let webcamInfo = null;
let vigActiva = false;
let ocupadoWebcam = false;
let ocupadoVig = false;

async function obtenerToken() {
  if (token) return token;
  const r = await fetch("/app/session.json", { cache: "no-store", headers: { Accept: "application/json" } });
  token = (await r.json()).token || "";
  return token;
}

async function camara(cuerpo) {
  const r = await fetch("/v1/camara", {
    method: "POST",
    headers: {
      Authorization: "Bearer " + await obtenerToken(),
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(cuerpo),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "La cámara no respondió");
  return j;
}

function fotoABlobUrl(dataUrl) {
  if (!dataUrl || !dataUrl.startsWith("data:")) return dataUrl || "";
  const idx = dataUrl.indexOf(",");
  if (idx < 0) return dataUrl;
  const meta = dataUrl.slice(5, idx);
  const mime = meta.split(";")[0] || "image/jpeg";
  const bin = atob(dataUrl.slice(idx + 1));
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([bytes], { type: mime }));
}

function pintarWebcam(info) {
  if (info && typeof info === "object") {
    webcamInfo = info;
    webcamActiva = !!info.activa;
  } else if (typeof info === "boolean") {
    webcamActiva = info;
  }
  if (!botonWebcam) return;
  const detectada = webcamInfo ? !!webcamInfo.detectada : true;
  const viendoVivo = webcamActiva && detectada && !!(webcamInfo && (webcamInfo.en_vivo || webcamInfo.vivo_activo || webcamInfo.activa));
  const nombreDisp = webcamInfo && webcamInfo.dispositivo ? ` · ${webcamInfo.dispositivo}` : "";
  botonWebcam.classList.toggle("encendida", webcamActiva);
  botonWebcam.classList.toggle("sin-dispositivo", webcamActiva && !detectada);
  botonWebcam.classList.toggle("viendo-vivo", viendoVivo);
  botonWebcam.setAttribute("aria-pressed", String(webcamActiva));
  let titulo;
  if (!webcamActiva) {
    titulo = `Cámara Web (Principal${nombreDisp}): DESACTIVADA (Matick no puede ver por ella). Clic para activar`;
  } else if (!detectada) {
    titulo = "Cámara Web (Principal): ACTIVADA, sin dispositivo USB detectado. Clic para desactivar";
  } else {
    titulo = `Cámara Web (Principal${nombreDisp}): EN VIVO (Matick ve todo en tiempo real). Clic para apagar · Clic derecho vista en vivo`;
  }
  botonWebcam.title = titulo;
  botonWebcam.setAttribute("aria-label", titulo);
}

function pintarVig(on) {
  vigActiva = !!on;
  if (!botonVig) return;
  botonVig.classList.toggle("encendida", vigActiva);
  botonVig.setAttribute("aria-pressed", String(vigActiva));
  const t = vigActiva
    ? "Cámara de vigilancia (Steren): ACTIVADA (Matick puede verla, moverla y escucharla). Clic para desactivar"
    : "Cámara de vigilancia (Steren): DESACTIVADA (Matick no puede usarla). Clic para activar";
  botonVig.title = t;
  botonVig.setAttribute("aria-label", t);
}

function avisar(texto) {
  const a = document.createElement("div");
  a.className = "control-detenido";
  a.setAttribute("role", "status");
  a.textContent = texto;
  document.body.append(a);
  setTimeout(() => a.remove(), 3800);
}

// ───────────── Configuración → 📷 Cámaras ─────────────
function nodo(tag, clase, texto) {
  const n = document.createElement(tag);
  if (clase) n.className = clase;
  if (texto != null) n.textContent = texto;
  return n;
}

function fila(titulo, nota, control) {
  const l = nodo("label", "setting-row setting-select");
  const s = nodo("span");
  s.append(nodo("strong", null, titulo));
  if (nota) s.append(nodo("small", null, nota));
  l.append(s, control);
  return l;
}

function entrada(tipo, valor, extra = {}) {
  const i = nodo("input");
  i.type = tipo;
  if (tipo === "checkbox") i.checked = !!valor;
  else i.value = valor ?? "";
  Object.assign(i, extra);
  return i;
}

function mostrarFotoPrueba(imgEl, dataUrl) {
  if (imgEl.dataset.blobUrl) {
    try { URL.revokeObjectURL(imgEl.dataset.blobUrl); } catch {}
    delete imgEl.dataset.blobUrl;
  }
  const url = fotoABlobUrl(dataUrl);
  if (url.startsWith("blob:")) imgEl.dataset.blobUrl = url;
  imgEl.src = url;
  imgEl.hidden = false;
}

function crearTarjetaWebcam(a, swPrincipalCb) {
  let w = a.webcam || {};
  const card = nodo("div", "settings-card cam-principal-card");
  card.append(nodo("div", "settings-group-title", "📷 Cámara Web (Principal)"));

  const badge = nodo("span", "cam-badge");
  const swW = entrada("checkbox", w.activa);
  const autoDet = entrada("checkbox", w.auto_detectar !== false);
  const selDisp = nodo("select", "cam-select");
  selDisp.setAttribute("aria-label", "Dispositivo de Cámara Web Principal");

  const refrescarOpciones = (webData) => {
    w = webData || {};
    swW.checked = !!w.activa;
    autoDet.checked = w.auto_detectar !== false;
    badge.className = "cam-badge" + (w.detectada ? "" : " aviso");
    if (w.detectada) {
      const etiqueta = w.fisica_detectada ? "USB física · Principal" : "Virtual";
      badge.textContent = `● Detectada: ${w.seleccionada} (${etiqueta})`;
    } else {
      badge.textContent = "○ Sin cámara web detectada en Windows";
    }
    selDisp.replaceChildren();
    const opAuto = document.createElement("option");
    opAuto.value = "";
    opAuto.textContent = w.seleccionada
      ? `Automática (${w.seleccionada})`
      : "Automática (primera cámara USB física)";
    selDisp.append(opAuto);
    for (const d of (w.dispositivos || [])) {
      const op = document.createElement("option");
      op.value = d.nombre;
      const sufijo = d.fisica ? "USB física" : "Virtual";
      op.textContent = `${d.nombre} (${sufijo})`;
      selDisp.append(op);
    }
    selDisp.value = w.dispositivo_guardado || "";
  };

  const filaEstado = nodo("div", "setting-row");
  const infoDisp = nodo("div");
  infoDisp.append(
    nodo("strong", null, "Cámara principal de tu PC"),
    nodo("small", null, "Se usa por defecto al pedirle a Matick ver la cámara o abrir la vista en vivo.")
  );
  filaEstado.append(infoDisp, badge);

  card.append(
    filaEstado,
    fila("Cámara Web (Principal) activada", "Interruptor independiente (también lo cambia el botón de webcam en la barra lateral).", swW),
    fila("Dispositivo elegido", "Prioriza cámaras USB físicas sobre cámaras virtuales de teléfono.", selDisp),
    fila("Priorizar cámara USB física automáticamente", "Si conectas tu cámara USB física, la pone como principal aunque estuviera una virtual.", autoDet)
  );

  const accW = nodo("div", "cam-ajustes-acciones");
  const guardarW = nodo("button", "primary", "Guardar cámara web");
  const detectarW = nodo("button", "ghost", "🔄 Detectar cámaras");
  const probarW = nodo("button", "ghost", "📷 Probar cámara web");
  const vivoW = nodo("button", "ghost", "▶ Ver cámara web en vivo");
  guardarW.type = detectarW.type = probarW.type = vivoW.type = "button";
  accW.append(guardarW, detectarW, probarW, vivoW);

  const resW = nodo("p", "hint", "");
  const fotoW = nodo("img", "cam-ajustes-foto");
  fotoW.alt = "Foto de prueba de la Cámara Web (Principal)";
  fotoW.hidden = true;
  card.append(accW, resW, fotoW);

  refrescarOpciones(w);

  swW.addEventListener("change", async () => {
    try {
      const j = await camara({ accion: "permiso", camara: "webcam", activa: swW.checked });
      pintarWebcam(j.webcam || j.activa);
      if (swPrincipalCb) swPrincipalCb(j.webcam);
      avisar(j.mensaje);
    } catch (e) {
      swW.checked = !swW.checked;
      avisar(e.message);
    }
  });

  guardarW.addEventListener("click", async () => {
    guardarW.disabled = true;
    try {
      const j = await camara({
        accion: "guardar",
        camara: "webcam",
        ajustes: {
          activa: swW.checked,
          dispositivo: selDisp.value,
          auto_detectar: autoDet.checked,
        },
      });
      if (j.ajustes_webcam) refrescarOpciones(j.ajustes_webcam);
      if (j.webcam) pintarWebcam(j.webcam);
      resW.textContent = j.mensaje || "Guardado.";
    } catch (e) {
      resW.textContent = "No se guardó: " + e.message;
    } finally {
      guardarW.disabled = false;
    }
  });

  detectarW.addEventListener("click", async () => {
    detectarW.disabled = true;
    resW.textContent = "Buscando cámaras conectadas…";
    try {
      const j = await camara({ accion: "detectar" });
      refrescarOpciones(j.webcam || {});
      pintarWebcam(j.webcam || {});
      const lista = (j.webcam && j.webcam.dispositivos) || [];
      resW.textContent = lista.length
        ? `Detectadas ${lista.length}: ` + lista.map(d => `${d.nombre} (${d.fisica ? "USB" : "virtual"})`).join(", ")
        : "No detecté ninguna cámara web conectada.";
    } catch (e) {
      resW.textContent = "❌ " + e.message;
    } finally {
      detectarW.disabled = false;
    }
  });

  probarW.addEventListener("click", async () => {
    probarW.disabled = true;
    resW.textContent = "Capturando cuadro de la Cámara Web (Principal)…";
    fotoW.hidden = true;
    try {
      const j = await camara({ accion: "probar", camara: "webcam" });
      resW.textContent = "✅ " + j.mensaje;
      mostrarFotoPrueba(fotoW, j.foto);
    } catch (e) {
      resW.textContent = "❌ " + e.message;
    } finally {
      probarW.disabled = false;
    }
  });

  vivoW.addEventListener("click", () => window.open("/app/camara?tipo=webcam", "_blank", "noopener"));
  return card;
}

window.matickCamaraAjustes = async function (add) {
  const tarjeta = nodo("div", "cam-ajustes");
  tarjeta.append(nodo("p", "hint", "Consultando las cámaras…"));
  add(tarjeta);
  let a;
  try {
    a = await camara({ accion: "ajustes", refrescar: true });
  } catch (e) {
    tarjeta.replaceChildren(nodo("p", "hint", "No pude leer los ajustes: " + e.message));
    return;
  }
  tarjeta.replaceChildren();
  pintarWebcam(a.webcam || {});
  pintarVig(a.activa);

  // Tarjeta 1: Cámara Web (Principal)
  tarjeta.append(crearTarjetaWebcam(a));

  // Tarjeta 2: Permiso de Cámara de vigilancia (Steren)
  const permiso = nodo("div", "settings-card");
  permiso.append(nodo("div", "settings-group-title", "📹 Cámara de vigilancia (Steren)"));
  const sw = entrada("checkbox", a.activa);
  permiso.append(fila(
    "Cámara de vigilancia activada",
    "Apagada, Matick no puede ver, mover, seguir, mapear ni escuchar la Steren (también lo cambia el botón 📹 de la barra lateral).",
    sw
  ));
  sw.addEventListener("change", async () => {
    try {
      const j = await camara({ accion: "permiso", camara: "vigilancia", activa: sw.checked });
      pintarVig(j.activa);
      avisar(j.mensaje);
    } catch (e) {
      sw.checked = !sw.checked;
      avisar(e.message);
    }
  });
  tarjeta.append(permiso);

  // Conexión Steren
  const con = nodo("div", "settings-card");
  con.append(nodo("div", "settings-group-title", "Conexión Cámara de vigilancia (red de tu casa)"));
  const ip = entrada("text", a.ip, { spellcheck: false });
  const usuario = entrada("text", a.usuario, { spellcheck: false, autocomplete: "off" });
  const clave = entrada("password", "", {
    placeholder: a.tiene_contrasena ? "•••••• (guardada: escribe solo para cambiarla)" : "Escribe la contraseña ONVIF",
    autocomplete: "new-password",
  });
  const rtsp = entrada("number", a.puerto_rtsp, { min: 1, max: 65535 });
  const onvif = entrada("number", a.puerto_onvif, { min: 1, max: 65535 });
  const rp = entrada("text", a.ruta_principal, { spellcheck: false });
  const rl = entrada("text", a.ruta_ligera, { spellcheck: false });
  con.append(
    fila("IP de la cámara", "Solo direcciones de tu red local.", ip),
    fila("Usuario ONVIF", "", usuario),
    fila("Contraseña ONVIF", a.tiene_contrasena ? "Ya hay una guardada en esta PC. No se muestra ni se envía al modelo." : "Falta: sin ella no se puede ver la cámara de vigilancia.", clave),
    fila("Puerto RTSP (video)", "", rtsp),
    fila("Puerto ONVIF (mover)", "", onvif),
    fila("Video principal", "Alta calidad (fotos, búsqueda, mapa).", rp),
    fila("Video ligero", "Menos peso (seguimiento, micrófono).", rl)
  );
  tarjeta.append(con);

  // Movimiento, seguimiento y micrófono (Vigilancia)
  const mov = nodo("div", "settings-card");
  mov.append(nodo("div", "settings-group-title", "Movimiento, seguimiento y micrófono (Vigilancia)"));
  const invH = entrada("checkbox", a.invertir_horizontal);
  const invV = entrada("checkbox", a.invertir_vertical);
  const pred = entrada("checkbox", a.prediccion_movimiento !== false);
  const rostros = entrada("checkbox", a.priorizar_rostros !== false);
  const altura = entrada("number", a.altura_camara_m ?? 1.8, { min: 0.2, max: 10, step: "0.1" });
  const minutos = entrada("number", a.minutos_seguimiento, { min: 1, max: 120 });
  const filas = entrada("number", a.filas_mapa, { min: 1, max: 4 });
  const mic = entrada("checkbox", a.microfono_live);
  mov.append(
    fila("Predicción de movimiento", "Acelera y anticipa el desplazamiento para seguir objetivos con fluidez.", pred),
    fila("Priorizar y centrar rostros", "Ubica la cara (ojos y nariz) para centrarla y seguirla anticipadamente.", rostros),
    fila("Altura de la cámara (m)", "Referencia vertical para calcular coordenadas x, y, z y altitud.", altura),
    fila("Invertir izquierda/derecha", "Si al pedir «izquierda» gira a la derecha.", invH),
    fila("Invertir arriba/abajo", "Si al pedir «arriba» baja.", invV),
    fila("Minutos de seguimiento", "Cuánto dura «sígueme» o «seguir movimiento» antes de apagarse solo.", minutos),
    fila("Alturas del mapa 360°", "Más alturas = mapa más completo y más tardado (3 ≈ 4 min).", filas),
    fila("Micrófono de vigilancia en Live", "Mini Clare Live te escucha también por la cámara de vigilancia.", mic)
  );
  tarjeta.append(mov);

  const acciones = nodo("div", "cam-ajustes-acciones");
  const guardar = nodo("button", "primary", "Guardar vigilancia");
  const probar = nodo("button", "ghost", "📹 Probar vigilancia");
  const vivo = nodo("button", "ghost", "▶ Ver vigilancia en vivo");
  const mapa = nodo("button", "ghost", "🧭 Ver mapa 360°");
  guardar.type = probar.type = vivo.type = mapa.type = "button";
  acciones.append(guardar, probar, vivo, mapa);
  tarjeta.append(acciones);
  const resultado = nodo("p", "hint", "");
  const foto = nodo("img", "cam-ajustes-foto");
  foto.alt = "Foto de prueba de la cámara de vigilancia";
  foto.hidden = true;
  tarjeta.append(resultado, foto);

  guardar.addEventListener("click", async () => {
    guardar.disabled = true;
    try {
      const ajustes = {
        ip: ip.value,
        usuario: usuario.value,
        puerto_rtsp: +rtsp.value,
        puerto_onvif: +onvif.value,
        ruta_principal: rp.value,
        ruta_ligera: rl.value,
        invertir_horizontal: invH.checked,
        invertir_vertical: invV.checked,
        prediccion_movimiento: pred.checked,
        priorizar_rostros: rostros.checked,
        altura_camara_m: +altura.value || 1.8,
        minutos_seguimiento: +minutos.value,
        filas_mapa: +filas.value,
        microfono_live: mic.checked,
      };
      if (clave.value) ajustes.contrasena = clave.value;
      const j = await camara({ accion: "guardar", camara: "vigilancia", ajustes });
      clave.value = "";
      if (ajustes.contrasena) clave.placeholder = "•••••• (guardada: escribe solo para cambiarla)";
      resultado.textContent = j.mensaje || "Guardado.";
    } catch (e) {
      resultado.textContent = "No se guardó: " + e.message;
    } finally {
      guardar.disabled = false;
    }
  });

  probar.addEventListener("click", async () => {
    probar.disabled = true;
    resultado.textContent = "Probando Cámara de vigilancia…";
    foto.hidden = true;
    try {
      const j = await camara({ accion: "probar", camara: "vigilancia" });
      resultado.textContent = "✅ " + j.mensaje;
      mostrarFotoPrueba(foto, j.foto);
    } catch (e) {
      resultado.textContent = "❌ " + e.message;
    } finally {
      probar.disabled = false;
    }
  });

  vivo.addEventListener("click", () => window.open("/app/camara?tipo=vigilancia", "_blank", "noopener"));
  mapa.addEventListener("click", () => window.open("/app/camara-3d", "_blank", "noopener"));

  // Memoria y mapas de vigilancia
  const mem = nodo("div", "settings-card");
  mem.append(nodo("div", "settings-group-title", "Memoria visual, espacial 3D y mapas (Vigilancia)"));
  const fmtEsp = (e) => e ? `x=${e.x} y=${e.y} z=${e.z} m · alt=${e.altitud} m · lat=${e.latitud}° (${e.posiciones_recordadas} pts)` : "—";
  const estadoEsp = nodo("span", "setting-value", fmtEsp(a.espacio));
  const fe = nodo("div", "setting-row");
  const fes = nodo("div");
  fes.append(
    nodo("strong", null, "Posición 3D recordada (x, y, z, altitud, latitud)"),
    nodo("small", null, "Orientación calibrada en línea y últimas posiciones del objetivo.")
  );
  fe.append(fes, estadoEsp);
  const estadoMem = nodo("span", "setting-value", a.recuerdos + " vistas · " + a.mapas + " mapas");
  const fm = nodo("div", "setting-row");
  const fs = nodo("div");
  fs.append(
    nodo("strong", null, "Guardado con EmbeddingGemma 2"),
    nodo("small", null, "Lo que la cámara de vigilancia recuerda haber visto (para «¿dónde viste…?» y búsquedas) y los mapas 360°.")
  );
  fm.append(fs, estadoMem);
  const fijarOrigen = nodo("button", "ghost", "🧭 Fijar frente aquí (0, 0)");
  const borrarMem = nodo("button", "ghost", "Borrar memoria visual");
  const borrarMapas = nodo("button", "ghost", "Borrar mapas 360°");
  fijarOrigen.type = borrarMem.type = borrarMapas.type = "button";
  const acc2 = nodo("div", "cam-ajustes-acciones");
  acc2.append(fijarOrigen, borrarMem, borrarMapas);
  mem.append(fe, fm, acc2);
  tarjeta.append(mem);

  fijarOrigen.addEventListener("click", async () => {
    try {
      const j = await camara({ accion: "calibrar_origen" });
      avisar(j.mensaje);
      estadoEsp.textContent = fmtEsp(j.espacio);
    } catch (e) {
      avisar(e.message);
    }
  });
  for (const [b, que, txt] of [[borrarMem, "borrar_memoria", "la memoria visual de la cámara de vigilancia"], [borrarMapas, "borrar_mapas", "todos los mapas 360°"]]) {
    b.addEventListener("click", async () => {
      if (!confirm("¿Borrar " + txt + "? Quedará una copia en datos\\camara\\papelera.")) return;
      try {
        const j = await camara({ accion: que });
        avisar(j.mensaje);
        const n = await camara({ accion: "ajustes" });
        estadoMem.textContent = n.recuerdos + " vistas · " + n.mapas + " mapas";
      } catch (e) {
        avisar(e.message);
      }
    });
  }
  if (!a.ffmpeg) resultado.textContent = "⚠ Falta ffmpeg en tools\\ffmpeg: sin él no se puede leer el video.";
  if (a.error) resultado.textContent = "⚠ " + a.error;
};

if (botonWebcam) {
  botonWebcam.addEventListener("click", async () => {
    if (ocupadoWebcam) return;
    ocupadoWebcam = true;
    try {
      const j = await camara({ accion: "permiso", camara: "webcam", activa: !webcamActiva });
      pintarWebcam(j.webcam || j.activa);
      avisar(j.mensaje || (webcamActiva ? "Cámara Web (Principal) encendida en vivo" : "Cámara Web (Principal) desactivada"));
    } catch (e) {
      avisar("No pude cambiar la Cámara Web: " + e.message);
    } finally {
      ocupadoWebcam = false;
    }
  });
  botonWebcam.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    window.open("/app/camara?tipo=webcam", "_blank", "noopener");
  });
}

if (botonVig) {
  botonVig.addEventListener("click", async () => {
    if (ocupadoVig) return;
    ocupadoVig = true;
    try {
      const j = await camara({ accion: "permiso", camara: "vigilancia", activa: !vigActiva });
      pintarVig(j.activa);
      avisar(j.mensaje || (j.activa ? "Cámara de vigilancia (Steren) activada" : "Cámara de vigilancia desactivada"));
    } catch (e) {
      avisar("No pude cambiar la Cámara de vigilancia: " + e.message);
    } finally {
      ocupadoVig = false;
    }
  });
  botonVig.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    window.open("/app/camara?tipo=vigilancia", "_blank", "noopener");
  });
}

if (botonWebcam || botonVig) {
  const sincronizarRail = () => camara({ accion: "estado" })
    .then((j) => {
      pintarVig(j.activa);
      pintarWebcam(j.webcam || { activa: false, detectada: false });
    })
    .catch(() => {
      pintarVig(false);
      pintarWebcam({ activa: false, detectada: false });
    });
  sincronizarRail();
  setInterval(() => { if (!document.hidden) sincronizarRail(); }, 10000);
}
