// Vista en vivo de las cámaras dentro de Matick:
// - «webcam»: Cámara Web (Principal) conectada directo a la PC por DirectShow/USB.
// - «vigilancia»: Cámara de vigilancia (Steren, ONVIF/RTSP) con controles PTZ y seguimiento.
(() => {
  const video = document.getElementById("video");
  const estado = document.getElementById("estado");
  const aviso = document.getElementById("aviso");
  const titulo = document.getElementById("titulo");
  const notaPie = document.getElementById("nota-pie");
  const ctrlPtz = document.getElementById("ctrl-ptz");
  const ctrlSeg = document.getElementById("ctrl-seg");
  const tabs = document.querySelectorAll(".cam-tab");
  const params = new URLSearchParams(window.location.search);
  let tipo = (params.get("tipo") || "").toLowerCase();
  if (tipo !== "webcam" && tipo !== "vigilancia") tipo = "";
  let token = "";
  let dispositivoWebcam = "";

  function avisar(texto) {
    aviso.textContent = texto || "";
    aviso.hidden = !texto;
  }

  function aplicarModoUI() {
    const esWebcam = tipo !== "vigilancia";
    if (titulo) {
      titulo.textContent = esWebcam
        ? "📷 Cámara Web (Principal) · en vivo"
        : "📹 Cámara de vigilancia (Steren) · en vivo";
    }
    if (ctrlPtz) ctrlPtz.hidden = esWebcam;
    if (ctrlSeg) ctrlSeg.hidden = esWebcam;
    if (notaPie) {
      notaPie.textContent = esWebcam
        ? "Cámara Web (Principal) conectada directo a tu PC (DirectShow). Todo se procesa localmente sin salir de esta máquina."
        : "Conexión directa por tu red (RTSP), sin pasar por la nube. Para buscar cosas en el cuarto, pídeselo a Mini Clare: «busca mis llaves con la cámara de vigilancia».";
    }
    tabs.forEach((tb) => {
      const activa = tb.dataset.tipo === (esWebcam ? "webcam" : "vigilancia");
      tb.classList.toggle("activa", activa);
      tb.setAttribute("aria-selected", String(activa));
    });
  }

  function conectar() {
    const modo = tipo || "webcam";
    estado.textContent = "Conectando…";
    video.src = `/app/camara/vivo?tipo=${encodeURIComponent(modo)}&t=${Date.now()}`;
  }

  video.addEventListener("load", () => {
    if (tipo === "vigilancia") {
      estado.textContent = "🟢 En vivo";
    } else {
      estado.textContent = "🟢 En vivo" + (dispositivoWebcam ? ` · ${dispositivoWebcam}` : "");
    }
    avisar("");
  });

  video.addEventListener("error", () => {
    estado.textContent = "Sin video";
    if (tipo === "vigilancia") {
      avisar("No llega video de la Cámara de vigilancia (¿desactivada, apagada, sin Wi-Fi o sin contraseña en camara-steren.json?). Reintentando…");
    } else {
      avisar("No llega video de la Cámara Web Principal (¿desactivada o desconectada en Configuración → Cámaras?). Reintentando…");
    }
    setTimeout(conectar, 4000);
  });

  async function obtenerToken() {
    if (token) return token;
    const r = await fetch("/app/session.json", { cache: "no-store", headers: { Accept: "application/json" } });
    token = (await r.json()).token || "";
    return token;
  }

  async function camara(cuerpo) {
    const t = await obtenerToken();
    const r = await fetch("/v1/camara", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + t,
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(cuerpo),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "La cámara no respondió");
    return j;
  }

  function pintar(j) {
    if (j.webcam && j.webcam.dispositivo) dispositivoWebcam = j.webcam.dispositivo;
    if (tipo !== "vigilancia") {
      const w = j.webcam || {};
      if (!w.activa) {
        estado.textContent = "⏸ Cámara Web (Principal) desactivada";
      } else if (!w.detectada) {
        estado.textContent = "⚠ Sin cámara web detectada";
      } else {
        estado.textContent = "🟢 En vivo" + (w.dispositivo ? ` · ${w.dispositivo}` : "");
      }
      return;
    }
    const partes = [];
    const accel = j.prediccion && j.prediccion.aceleracion > 1.05 ? ` (×${j.prediccion.aceleracion})` : "";
    const objAct = j.prediccion ? j.prediccion.objetivo_actual : "";
    const fw = j.prediccion && j.prediccion.firmware_activo ? " · ⚡ firmware" : "";
    const rostro = objAct === "barrido_360" ? " · 🔄 barriendo 360° (esperando rostro)" : (objAct === "rostro" ? " · 👤 rostro" : "");
    if (j.siguiendo) partes.push("🧠 siguiendo a " + j.siguiendo + rostro + fw + accel);
    else if (j.seguimiento) partes.push("🎯 seguimiento predictivo" + rostro + fw + accel);
    if (j.espacio) {
      const e = j.espacio;
      partes.push(`x=${e.x} y=${e.y} z=${e.z}m · alt=${e.altitud}m · lat=${e.latitud}°`);
    }
    estado.textContent = "🟢 En vivo" + (partes.length ? " · " + partes.join(" · ") : "");
  }

  tabs.forEach((tb) => {
    tb.addEventListener("click", () => {
      const nuevo = tb.dataset.tipo;
      if (!nuevo || nuevo === tipo) return;
      tipo = nuevo;
      const u = new URL(window.location.href);
      u.searchParams.set("tipo", tipo);
      window.history.replaceState(null, "", u.toString());
      aplicarModoUI();
      avisar("");
      conectar();
      camara({ accion: "estado" }).then(pintar).catch(() => {});
    });
  });

  document.querySelectorAll("button[data-dir], button[data-accion]").forEach((b) => {
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        const cuerpo = b.dataset.dir
          ? { accion: "mover", direccion: b.dataset.dir, cantidad: "poco" }
          : { accion: b.dataset.accion };
        const j = await camara(cuerpo);
        pintar(j);
        avisar(j.mensaje && b.dataset.accion ? j.mensaje : "");
        if (b.dataset.accion) setTimeout(() => avisar(""), 4000);
      } catch (e) {
        avisar(e.message);
      } finally {
        b.disabled = false;
      }
    });
  });

  (async () => {
    try {
      const st = await camara({ accion: "estado" });
      if (!tipo) {
        tipo = st.webcam && st.webcam.detectada ? "webcam" : "vigilancia";
      }
      aplicarModoUI();
      pintar(st);
    } catch {
      if (!tipo) tipo = "webcam";
      aplicarModoUI();
    }
    conectar();
    setInterval(() => {
      if (!document.hidden) camara({ accion: "estado" }).then(pintar).catch(() => {});
    }, 1500);
  })();
})();
