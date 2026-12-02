// Parser GLB aislado para probar y transformar las mallas según la escena activa.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.MatickJarvisGlb = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const COMPONENTES = {
    5120: { bytes: 1, read: "getInt8", signed: true, max: 127 },
    5121: { bytes: 1, read: "getUint8", signed: false, max: 255 },
    5122: { bytes: 2, read: "getInt16", signed: true, max: 32767 },
    5123: { bytes: 2, read: "getUint16", signed: false, max: 65535 },
    5125: { bytes: 4, read: "getUint32", signed: false, max: 4294967295 },
    5126: { bytes: 4, read: "getFloat32", signed: null, max: null },
  };
  const COMPONENTES_TIPO = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16 };

  function multiply4(a, b) {
    const out = new Float32Array(16);
    for (let c = 0; c < 4; c++) {
      for (let r = 0; r < 4; r++) {
        out[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1]
          + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
      }
    }
    return out;
  }

  function nodeMatrix(node) {
    if (Array.isArray(node.matrix) && node.matrix.length === 16) return new Float32Array(node.matrix);
    const t = node.translation || [0, 0, 0];
    const q = node.rotation || [0, 0, 0, 1];
    const s = node.scale || [1, 1, 1];
    const x = q[0], y = q[1], z = q[2], w = q[3];
    return new Float32Array([
      (1 - 2 * (y * y + z * z)) * s[0], (2 * (x * y + z * w)) * s[0], (2 * (x * z - y * w)) * s[0], 0,
      (2 * (x * y - z * w)) * s[1], (1 - 2 * (x * x + z * z)) * s[1], (2 * (y * z + x * w)) * s[1], 0,
      (2 * (x * z + y * w)) * s[2], (2 * (y * z - x * w)) * s[2], (1 - 2 * (x * x + y * y)) * s[2], 0,
      t[0], t[1], t[2], 1,
    ]);
  }

  function point(m, x, y, z) {
    const w = m[3] * x + m[7] * y + m[11] * z + m[15] || 1;
    return [(m[0] * x + m[4] * y + m[8] * z + m[12]) / w,
      (m[1] * x + m[5] * y + m[9] * z + m[13]) / w,
      (m[2] * x + m[6] * y + m[10] * z + m[14]) / w];
  }

  function transformNormal(m, x, y, z) {
    const a = m[0], b = m[4], c = m[8];
    const d = m[1], e = m[5], f = m[9];
    const g = m[2], h = m[6], i = m[10];
    const c00 = e * i - f * h, c01 = f * g - d * i, c02 = d * h - e * g;
    const c10 = c * h - b * i, c11 = a * i - c * g, c12 = b * g - a * h;
    const c20 = b * f - c * e, c21 = c * d - a * f, c22 = a * e - b * d;
    const det = a * c00 + b * c01 + c * c02;
    const divisor = Math.abs(det) > 1e-12 ? det : 1;
    let nx = (c00 * x + c01 * y + c02 * z) / divisor;
    let ny = (c10 * x + c11 * y + c12 * z) / divisor;
    let nz = (c20 * x + c21 * y + c22 * z) / divisor;
    const len = Math.hypot(nx, ny, nz) || 1;
    nx /= len; ny /= len; nz /= len;
    return [nx, ny, nz];
  }

  function parseGlb(buffer) {
    const dv = new DataView(buffer);
    if (dv.byteLength < 20 || dv.getUint32(0, true) !== 0x46546c67 || dv.getUint32(4, true) !== 2) {
      throw new Error("GLB inválido");
    }
    let offset = 12, gltf = null, bin = null;
    while (offset + 8 <= dv.byteLength) {
      const length = dv.getUint32(offset, true), type = dv.getUint32(offset + 4, true), start = offset + 8;
      const end = start + length;
      if (end > dv.byteLength) throw new Error("Chunk GLB incompleto");
      if (type === 0x4e4f534a) gltf = JSON.parse(new TextDecoder("utf-8").decode(new Uint8Array(buffer, start, length)).trim());
      else if (type === 0x004e4942) bin = new DataView(buffer, start, length);
      offset = start + ((length + 3) & ~3);
    }
    if (!gltf || !bin) throw new Error("GLB sin geometría binaria");

    function readAccessor(index) {
      const accessor = gltf.accessors?.[index];
      const view = accessor && gltf.bufferViews?.[accessor.bufferView];
      const component = accessor && COMPONENTES[accessor.componentType];
      if (!accessor || !view || !component || view.buffer !== undefined && view.buffer !== 0) {
        throw new Error("Accessor GLB no compatible");
      }
      const width = COMPONENTES_TIPO[accessor.type];
      if (!width) throw new Error("Tipo de accessor GLB no compatible");
      const stride = view.byteStride || width * component.bytes;
      const base = (view.byteOffset || 0) + (accessor.byteOffset || 0);
      if (base + Math.max(0, accessor.count - 1) * stride + width * component.bytes > bin.byteLength) {
        throw new Error("Accessor GLB fuera del bloque binario");
      }
      const output = component.read === "getUint32" ? new Uint32Array(accessor.count * width)
        : new Float32Array(accessor.count * width);
      for (let row = 0; row < accessor.count; row++) {
        for (let col = 0; col < width; col++) {
          const at = base + row * stride + col * component.bytes;
          let value = bin[component.read](at, true);
          if (accessor.normalized && component.signed !== null) {
            value = component.signed ? Math.max(value / component.max, -1) : value / component.max;
          }
          output[row * width + col] = value;
        }
      }
      return output;
    }

    function parseMesh(meshIndex, world) {
      const mesh = gltf.meshes?.[meshIndex];
      if (!mesh) throw new Error("Malla GLB inexistente");
      const output = [];
      for (const primitive of mesh.primitives || []) {
        if (primitive.mode !== undefined && primitive.mode !== 4) continue;
        if (typeof primitive.attributes?.POSITION !== "number") continue;
        const rawPos = readAccessor(primitive.attributes.POSITION);
        const rawNorm = typeof primitive.attributes.NORMAL === "number" ? readAccessor(primitive.attributes.NORMAL) : null;
        const indices = typeof primitive.indices === "number" ? readAccessor(primitive.indices) : null;
        const vertexCount = Math.floor(rawPos.length / 3);
        const order = indices || Uint32Array.from({ length: vertexCount }, (_, index) => index);
        const usableCount = order.length - order.length % 3;
        const pos = new Float32Array(usableCount * 3);
        const norm = new Float32Array(usableCount * 3);
        for (let tri = 0; tri < usableCount; tri += 3) {
          const transformed = [];
          for (let corner = 0; corner < 3; corner++) {
            const vi = order[tri + corner];
            if (vi >= vertexCount) throw new Error("Índice fuera de la malla GLB");
            transformed.push(point(world, rawPos[vi * 3], rawPos[vi * 3 + 1], rawPos[vi * 3 + 2]));
            const dst = (tri + corner) * 3;
            if (rawNorm) {
              const n = transformNormal(world, rawNorm[vi * 3], rawNorm[vi * 3 + 1], rawNorm[vi * 3 + 2]);
              norm[dst] = n[0]; norm[dst + 1] = n[1]; norm[dst + 2] = n[2];
            }
          }
          for (let corner = 0; corner < 3; corner++) {
            const dst = (tri + corner) * 3;
            pos[dst] = transformed[corner][0]; pos[dst + 1] = transformed[corner][1]; pos[dst + 2] = transformed[corner][2];
          }
          if (!rawNorm) {
            const p0 = transformed[0], p1 = transformed[1], p2 = transformed[2];
            const ux = p1[0] - p0[0], uy = p1[1] - p0[1], uz = p1[2] - p0[2];
            const vx = p2[0] - p0[0], vy = p2[1] - p0[1], vz = p2[2] - p0[2];
            const n = transformNormal(new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
              uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx);
            for (let corner = 0; corner < 3; corner++) {
              const dst = (tri + corner) * 3;
              norm[dst] = n[0]; norm[dst + 1] = n[1]; norm[dst + 2] = n[2];
            }
          }
        }
        if (pos.length) output.push({ pos, norm });
      }
      return output;
    }

    const nodes = gltf.nodes || [];
    const scene = gltf.scenes?.[gltf.scene || 0];
    let roots = scene?.nodes;
    if (!roots && nodes.length) {
      const children = new Set(nodes.flatMap((node) => node.children || []));
      roots = nodes.map((_, index) => index).filter((index) => !children.has(index));
    }
    const parts = [];
    if (roots) {
      const visit = (nodeIndex, parent, ancestors) => {
        if (ancestors.has(nodeIndex)) return;
        const node = nodes[nodeIndex];
        if (!node) return;
        const world = multiply4(parent, nodeMatrix(node));
        if (typeof node.mesh === "number") parts.push(...parseMesh(node.mesh, world));
        const path = new Set(ancestors);
        path.add(nodeIndex);
        for (const child of node.children || []) visit(child, world, path);
      };
      const identity = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
      for (const rootIndex of roots) visit(rootIndex, identity, new Set());
    } else {
      const identity = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
      for (let mesh = 0; mesh < (gltf.meshes || []).length; mesh++) parts.push(...parseMesh(mesh, identity));
    }
    return parts;
  }

  function sincronizarWebcam(boton, video, webcam, tiempo = Date.now()) {
    const estado = webcam && typeof webcam === "object" ? webcam : {};
    const activa = estado.activa === true;
    const detectada = estado.detectada !== false;
    boton.setAttribute("aria-pressed", String(activa));
    boton.textContent = activa
      ? (detectada ? "📷 Webcam: Encendida" : "📷 Webcam: Sin cámara")
      : "📷 Webcam: Apagada";
    boton.title = activa
      ? (detectada
        ? `Permiso activo · ${estado.dispositivo || "cámara principal"}`
        : "El permiso está activo, pero Matick no detecta una cámara")
      : "Webcam apagada · pulsa para activar la cámara principal en Matick";
    video.removeAttribute("src");
    video.src = activa && detectada ? "/app/camara/vivo?tipo=webcam&t=" + tiempo : "";
    return { ...estado, activa, detectada };
  }

  async function cambiarPermisoWebcam(api, boton, video, activa, tiempo = Date.now()) {
    const solicitada = activa === true;
    const respuesta = await api("/v1/camara", {
      accion: "permiso",
      camara: "webcam",
      activa: solicitada,
    });
    const estado = respuesta && respuesta.webcam;
    if (!estado || estado.activa !== solicitada) {
      throw new Error(respuesta?.mensaje || "Matick no confirmó el cambio de permiso de la cámara.");
    }
    return sincronizarWebcam(boton, video, estado, tiempo);
  }

  return { parseGlb, sincronizarWebcam, cambiarPermisoWebcam };
});

// J.A.R.V.I.S. Mark 59 · Control por gestos de manos, holograma 3D (.GLB y .STL) e Impresora 3D.
// 100% autocontenido, compatible con la CSP de Matick Studio LM.
(() => {
  if (typeof document === "undefined") return;
  const $ = (id) => document.getElementById(id);
  const arVideo = $("ar-video");
  const arOverlay = $("ar-overlay");
  const arCtx = arOverlay.getContext("2d");
  const arSubs = $("ar-subtitulos");
  const arAviso = $("ar-aviso");
  const listaBox = $("modelos-lista");
  const buscarInp = $("modelos-buscar");
  const holoCanvas = $("holo-canvas");
  const holoEmpty = $("holo-empty");
  const dlgImp = $("dlg-impresora");

  let token = "";
  let modelos = [];
  let seleccionadoId = "";
  let secuenciaCargaModelo = 0;
  let hoverIdx = 0;
  let camaraActiva = false;
  let camaraEstadoTimer = 0;
  let consultandoEstadoWebcam = false;
  let modoHolograma = true;
  let trackTimer = 0;
  let impTimer = 0;
  let ultimoTrack = null;
  let vozActiva = false;
  let recVoz = null;
  let vozRespondiendo = false;
  let chatEnCurso = false;
  const historialChat = [];

  // Estado 3D
  let gl = null;
  let prog = null;
  let meshBuffers = [];
  let rotYaw = 0.65;
  let rotPitch = 0.35;
  let zoomDist = 2.6;
  let modeloCentro = [0, 0, 0];
  let modeloRadio = 1.0;

  const CONEXIONES_MANO = [
    [0,1],[1,2],[2,3],[3,4],
    [0,5],[5,6],[6,7],[7,8],
    [0,9],[9,10],[10,11],[11,12],
    [0,13],[13,14],[14,15],[15,16],
    [0,17],[17,18],[18,19],[19,20],
    [5,9],[9,13],[13,17]
  ];

  function decir(texto) {
    arSubs.textContent = texto;
    if (!("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(texto);
      u.lang = "es-MX";
      u.rate = 1.06;
      window.speechSynthesis.speak(u);
    } catch {}
  }

  arVideo.addEventListener("load", () => {
    if (!camaraActiva) return;
    $("hud-track-chip").textContent = "Webcam: en vivo";
    arAviso.hidden = true;
  });
  arVideo.addEventListener("error", () => {
    if (!camaraActiva) return;
    $("hud-track-chip").textContent = "Webcam: sin cuadro";
    arAviso.textContent = "Matick tiene el permiso, pero la cámara no está entregando video. Revisa el dispositivo y vuelve a activar la webcam.";
    arAviso.hidden = false;
  });

  function pintarMensajeChat(rol, texto) {
    const vacio = $("jarvis-chat-messages").querySelector(".jarvis-chat-empty");
    if (vacio) vacio.remove();
    const mensaje = document.createElement("div");
    mensaje.className = "jarvis-chat-message " + rol;
    mensaje.textContent = texto;
    $("jarvis-chat-messages").append(mensaje);
    mensaje.scrollIntoView({ block: "nearest" });
  }

  async function enviarAlAsistente(texto, desdeVoz = false) {
    const mensaje = String(texto || "").trim();
    if (!mensaje || chatEnCurso) return;
    const entrada = $("jarvis-chat-input");
    const enviar = $("jarvis-chat-send");
    const estado = $("jarvis-chat-status");
    chatEnCurso = true;
    entrada.value = "";
    historialChat.push({ role: "user", content: mensaje });
    pintarMensajeChat("user", mensaje);
    enviar.disabled = true;
    estado.textContent = "Matick está trabajando con las herramientas disponibles…";
    const solicitudId = (globalThis.crypto?.randomUUID?.() || (Date.now() + Math.random()).toString(36)).replaceAll("-", "").toLowerCase();
    try {
      const respuesta = await api("/v1/chat", {
        messages: historialChat.slice(-24),
        work_mode: true,
        auto_agent: true,
        stream: false,
        solicitud_id: solicitudId,
      });
      const contenido = String(respuesta.content || "Matick terminó sin texto de respuesta.");
      historialChat.push({ role: "assistant", content: contenido });
      pintarMensajeChat("assistant", contenido);
      estado.textContent = respuesta.model ? "Respondió " + respuesta.model : "Respuesta lista.";
      if (desdeVoz) hablarRespuesta(contenido.slice(0, 360));
    } catch (error) {
      historialChat.pop();
      pintarMensajeChat("assistant", "No pude completar la solicitud: " + error.message);
      estado.textContent = "La solicitud falló; puedes corregirla o intentarlo de nuevo.";
      if (desdeVoz) hablarRespuesta("No pude completar la solicitud. Revisa el mensaje en pantalla.");
    } finally {
      chatEnCurso = false;
      enviar.disabled = false;
      entrada.focus();
    }
  }

  function hablarRespuesta(texto) {
    if (!("speechSynthesis" in window)) return;
    try {
      vozRespondiendo = true;
      if (recVoz) recVoz.stop();
      window.speechSynthesis.cancel();
      const voz = new SpeechSynthesisUtterance(texto);
      voz.lang = "es-MX";
      voz.rate = 1.04;
      voz.onend = () => {
        vozRespondiendo = false;
        if (vozActiva && recVoz) try { recVoz.start(); } catch {}
      };
      window.speechSynthesis.speak(voz);
    } catch { vozRespondiendo = false; }
  }

  async function obtenerToken() {
    if (token) return token;
    const r = await fetch("/app/session.json", { cache: "no-store", headers: { Accept: "application/json" } });
    const j = await r.json();
    token = j.token || "";
    return token;
  }

  async function api(ruta, cuerpo = null) {
    const t = await obtenerToken();
    const opts = {
      method: cuerpo !== null ? "POST" : "GET",
      cache: "no-store",
      headers: { Authorization: "Bearer " + t, Accept: "application/json" },
    };
    if (cuerpo !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(cuerpo);
    }
    const r = await fetch(ruta, opts);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Error " + r.status);
    return j;
  }

  function mostrarEstadoWebcam(webcam) {
    if (!webcam?.activa) {
      $("hud-track-chip").textContent = "Webcam: apagada";
      arAviso.textContent = "Pulsa Webcam para permitir que J.A.R.V.I.S. use la cámara principal.";
      arAviso.hidden = false;
    } else if (!webcam.detectada) {
      $("hud-track-chip").textContent = "Webcam: sin dispositivo";
      arAviso.textContent = "El permiso está activo, pero Matick no detecta una cámara conectada.";
      arAviso.hidden = false;
    } else if (webcam.en_vivo) {
      $("hud-track-chip").textContent = "Webcam: en vivo";
      arAviso.hidden = true;
    } else {
      $("hud-track-chip").textContent = "Webcam: sin cuadros";
      arAviso.textContent = webcam.error_vivo
        ? "Matick detecta " + (webcam.dispositivo || "la cámara") + ", pero no recibe video: " + webcam.error_vivo
        : "Matick detecta " + (webcam.dispositivo || "la cámara") + ", pero todavía no recibe cuadros de video.";
      arAviso.hidden = false;
    }
  }

  function programarConsultaEstadoWebcam() {
    clearInterval(camaraEstadoTimer);
    camaraEstadoTimer = 0;
    if (!camaraActiva) return;
    camaraEstadoTimer = setInterval(async () => {
      if (consultandoEstadoWebcam || !camaraActiva) return;
      consultandoEstadoWebcam = true;
      try {
        const estado = await api("/v1/jarvis3d/estado");
        if (camaraActiva) mostrarEstadoWebcam(estado.webcam || {});
      } catch {}
      finally { consultandoEstadoWebcam = false; }
    }, 2500);
  }

  async function sincronizarCamaraInicial() {
    const boton = $("btn-camara");
    try {
      const estado = await api("/v1/jarvis3d/estado");
      const webcam = window.MatickJarvisGlb.sincronizarWebcam(boton, arVideo, estado.webcam);
      camaraActiva = webcam.activa;
      mostrarEstadoWebcam(webcam);
      programarConsultaEstadoWebcam();
      return webcam;
    } catch (error) {
      camaraActiva = false;
      window.MatickJarvisGlb.sincronizarWebcam(boton, arVideo, { activa: false, detectada: false });
      $("hud-track-chip").textContent = "Webcam: no disponible";
      arAviso.textContent = "No pude consultar el estado de la cámara en Matick: " + (error?.message || "error de conexión");
      arAviso.hidden = false;
      return null;
    }
  }

  // ---------------- Parser STL (binario y ASCII) y GLB básico ----------------
  function parseStl(buf) {
    const dv = new DataView(buf);
    if (buf.byteLength >= 84) {
      const tris = dv.getUint32(80, true);
      if (84 + tris * 50 === buf.byteLength || tris > 0 && buf.byteLength >= 84 + tris * 50) {
        const pos = new Float32Array(tris * 9);
        const norm = new Float32Array(tris * 9);
        let off = 84;
        for (let i = 0; i < tris; i++) {
          const nx = dv.getFloat32(off, true), ny = dv.getFloat32(off + 4, true), nz = dv.getFloat32(off + 8, true);
          for (let v = 0; v < 3; v++) {
            const p = off + 12 + v * 12;
            const dst = i * 9 + v * 3;
            pos[dst] = dv.getFloat32(p, true);
            pos[dst + 1] = dv.getFloat32(p + 4, true);
            pos[dst + 2] = dv.getFloat32(p + 8, true);
            norm[dst] = nx; norm[dst + 1] = ny; norm[dst + 2] = nz;
          }
          off += 50;
        }
        return [{ pos, norm }];
      }
    }
    const txt = new TextDecoder("utf-8").decode(new Uint8Array(buf));
    const verts = [];
    const norms = [];
    let curN = [0, 0, 1];
    for (const rawLine of txt.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (line.startsWith("facet normal")) {
        const p = line.split(/\s+/);
        curN = [parseFloat(p[2]) || 0, parseFloat(p[3]) || 0, parseFloat(p[4]) || 1];
      } else if (line.startsWith("vertex")) {
        const p = line.split(/\s+/);
        verts.push(parseFloat(p[1]) || 0, parseFloat(p[2]) || 0, parseFloat(p[3]) || 0);
        norms.push(curN[0], curN[1], curN[2]);
      }
    }
    return [{ pos: new Float32Array(verts), norm: new Float32Array(norms) }];
  }

  // ---------------- Motor WebGL holográfico ----------------
  function initGL() {
    if (gl) return true;
    gl = holoCanvas.getContext("webgl", { antialias: true, alpha: true });
    if (!gl) return false;
    const vsSrc = `
      attribute vec3 aPos; attribute vec3 aNorm;
      uniform mat4 uMVP; uniform mat3 uNMat;
      varying vec3 vN;
      void main(){ vN = normalize(uNMat * aNorm); gl_Position = uMVP * vec4(aPos, 1.0); }`;
    const fsSrc = `
      precision mediump float;
      varying vec3 vN;
      uniform float uHolo;
      void main(){
        vec3 n = normalize(vN);
        float diff = max(dot(n, normalize(vec3(0.4, 0.8, 0.6))), 0.0);
        float rim = pow(1.0 - abs(n.z), 1.6);
        vec3 base = uHolo > 0.5 ? vec3(0.0, 0.85, 1.0) : vec3(0.82, 0.90, 0.96);
        vec3 col = base * (0.28 + 0.72 * diff) + vec3(0.2, 0.95, 1.0) * rim * 0.65;
        gl_FragColor = vec4(col, uHolo > 0.5 ? 0.88 : 1.0);
      }`;
    const comp = (type, src) => {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s;
    };
    prog = gl.createProgram();
    gl.attachShader(prog, comp(gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(prog, comp(gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(prog);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    return true;
  }

  function cargarGeometriaEnGL(partes) {
    if (!initGL()) return;
    for (const b of meshBuffers) { gl.deleteBuffer(b.posBuf); gl.deleteBuffer(b.normBuf); }
    meshBuffers = [];
    let minX = Infinity, minY = Infinity, minZ = Infinity, maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
    for (const pt of partes) {
      if (!pt.pos.length) continue;
      for (let i = 0; i < pt.pos.length; i += 3) {
        const x = pt.pos[i], y = pt.pos[i + 1], z = pt.pos[i + 2];
        if (x < minX) minX = x; if (y < minY) minY = y; if (z < minZ) minZ = z;
        if (x > maxX) maxX = x; if (y > maxY) maxY = y; if (z > maxZ) maxZ = z;
      }
      const posBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
      gl.bufferData(gl.ARRAY_BUFFER, pt.pos, gl.STATIC_DRAW);
      const normBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, normBuf);
      gl.bufferData(gl.ARRAY_BUFFER, pt.norm, gl.STATIC_DRAW);
      meshBuffers.push({ posBuf, normBuf, count: Math.floor(pt.pos.length / 3) });
    }
    modeloCentro = [(minX + maxX) / 2 || 0, (minY + maxY) / 2 || 0, (minZ + maxZ) / 2 || 0];
    const span = Math.hypot(maxX - minX, maxY - minY, maxZ - minZ);
    modeloRadio = span > 1e-4 ? span * 0.5 : 1.0;
    zoomDist = 2.6;
    holoEmpty.hidden = meshBuffers.length > 0;
  }

  function limpiarGeometriaHolo() {
    if (gl) for (const b of meshBuffers) { gl.deleteBuffer(b.posBuf); gl.deleteBuffer(b.normBuf); }
    meshBuffers = [];
    modeloCentro = [0, 0, 0];
    modeloRadio = 1;
  }

  function mat4Mul(a, b) {
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
      o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
    }
    return o;
  }

  function renderHoloLoop() {
    requestAnimationFrame(renderHoloLoop);
    if (!gl || !prog) return;
    const rect = holoCanvas.getBoundingClientRect();
    if (rect.width > 10 && rect.height > 10 && (holoCanvas.width !== Math.round(rect.width) || holoCanvas.height !== Math.round(rect.height))) {
      holoCanvas.width = Math.round(rect.width);
      holoCanvas.height = Math.round(rect.height);
    }
    gl.viewport(0, 0, holoCanvas.width, holoCanvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!meshBuffers.length) return;

    const aspect = holoCanvas.width / Math.max(1, holoCanvas.height);
    const f = 1 / Math.tan(Math.PI / 6);
    const near = 0.05, far = 40, nf = 1 / (near - far);
    const proj = new Float32Array([f / aspect,0,0,0, 0,f,0,0, 0,0,(far+near)*nf,-1, 0,0,2*far*near*nf,0]);

    const s = 1 / modeloRadio;
    const cy = Math.cos(rotYaw), sy = Math.sin(rotYaw), cp = Math.cos(rotPitch), sp = Math.sin(rotPitch);
    const rotY = new Float32Array([cy,0,-sy,0, 0,1,0,0, sy,0,cy,0, 0,0,0,1]);
    const rotX = new Float32Array([1,0,0,0, 0,cp,sp,0, 0,-sp,cp,0, 0,0,0,1]);
    const scl = new Float32Array([s,0,0,0, 0,s,0,0, 0,0,s,0, -modeloCentro[0]*s, -modeloCentro[1]*s, -modeloCentro[2]*s, 1]);
    const trans = new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,-zoomDist,1]);
    const mv = mat4Mul(trans, mat4Mul(rotX, mat4Mul(rotY, scl)));
    const mvp = mat4Mul(proj, mv);
    const nMat = new Float32Array([mv[0],mv[1],mv[2], mv[4],mv[5],mv[6], mv[8],mv[9],mv[10]]);

    gl.useProgram(prog);
    gl.uniformMatrix4fv(gl.getUniformLocation(prog, "uMVP"), false, mvp);
    gl.uniformMatrix3fv(gl.getUniformLocation(prog, "uNMat"), false, nMat);
    gl.uniform1f(gl.getUniformLocation(prog, "uHolo"), modoHolograma ? 1.0 : 0.0);

    const aPos = gl.getAttribLocation(prog, "aPos");
    const aNorm = gl.getAttribLocation(prog, "aNorm");
    gl.enableVertexAttribArray(aPos);
    gl.enableVertexAttribArray(aNorm);
    for (const b of meshBuffers) {
      gl.bindBuffer(gl.ARRAY_BUFFER, b.posBuf);
      gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, b.normBuf);
      gl.vertexAttribPointer(aNorm, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, b.count);
    }
  }

  let drag = null;
  holoCanvas.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY }; });
  window.addEventListener("pointerup", () => { drag = null; });
  window.addEventListener("pointermove", (e) => {
    if (!drag) return;
    rotYaw += (e.clientX - drag.x) * 0.01;
    rotPitch = Math.max(-1.4, Math.min(1.4, rotPitch + (e.clientY - drag.y) * 0.01));
    drag = { x: e.clientX, y: e.clientY };
  });
  holoCanvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    zoomDist = Math.max(1.1, Math.min(7.0, zoomDist + e.deltaY * 0.002));
  }, { passive: false });

  // ---------------- Biblioteca de modelos 3D ----------------
  async function seleccionarModelo(id, hablar = true) {
    const m = modelos.find((x) => x.id === id);
    if (!m) return;
    const secuencia = ++secuenciaCargaModelo;
    seleccionadoId = m.id;
    renderLista();
    $("holo-titulo").textContent = "HOLOGRAMA · " + m.nombre.slice(0, 26).toUpperCase();
    $("holo-eta").textContent = `Esperado: ${m.tiempo_texto} · ~${m.filamento_g} g`;
    $("modelo-meta").textContent = `${m.formato} · ${m.tamano_mb} MB · ${m.tiempo_texto}`;
    let url3d = m.glb_url || m.stl_url;
    if (!url3d) {
      limpiarGeometriaHolo();
      holoEmpty.textContent = "Este archivo (" + m.formato + ") está listo para enviarse a la impresora.";
      holoEmpty.hidden = false;
      if (hablar) decir("Modelo " + m.nombre + " seleccionado. Tiempo estimado: " + m.tiempo_texto + ".");
      return;
    }
    limpiarGeometriaHolo();
    holoEmpty.textContent = "Cargando geometría 3D…";
    holoEmpty.hidden = false;
    try {
      url3d = await urlGlbFinalDelProyecto(m, url3d);
      if (secuencia !== secuenciaCargaModelo) return;
      const r = await fetch(url3d + "?inline=1", { cache: "no-store" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const buf = await r.arrayBuffer();
      const partes = url3d.toLowerCase().endsWith(".stl") ? parseStl(buf) : window.MatickJarvisGlb.parseGlb(buf);
      if (secuencia !== secuenciaCargaModelo) return;
      if (!partes.length) throw new Error("el archivo no contiene triángulos visibles");
      cargarGeometriaEnGL(partes);
      if (hablar) decir(`Listo, señor. ${m.nombre}. Tiempo estimado: ${m.tiempo_texto}.`);
    } catch (err) {
      if (secuencia !== secuenciaCargaModelo) return;
      limpiarGeometriaHolo();
      holoEmpty.textContent = "No pude renderizar vista 3D (" + err.message + "), pero puedes imprimirlo.";
      holoEmpty.hidden = false;
    }
  }

  async function urlGlbFinalDelProyecto(m, fallback) {
    if (m.origen !== "blender" || !m.carpeta || !fallback || !fallback.toLowerCase().endsWith(".glb")) return fallback;
    if (!/^[a-z0-9._-]+$/i.test(m.carpeta) || m.carpeta.includes("..")) return fallback;
    try {
      const r = await fetch(`/app/blender/${encodeURIComponent(m.carpeta)}/meta.json?inline=1`, { cache: "no-store" });
      if (!r.ok) return fallback;
      const meta = await r.json();
      const nombre = meta?.glb;
      if (typeof nombre !== "string" || nombre !== nombre.split(/[\\/]/).pop()
          || !/^[a-z0-9._-]+\.glb$/i.test(nombre) || nombre.includes("..")) return fallback;
      return `/app/blender/${encodeURIComponent(m.carpeta)}/${encodeURIComponent(nombre)}`;
    } catch (_) {
      return fallback;
    }
  }

  function renderLista() {
    const q = (buscarInp.value || "").trim().toLowerCase();
    const filtrados = modelos.filter((m) => !q || m.nombre.toLowerCase().includes(q) || m.formato.toLowerCase().includes(q));
    listaBox.replaceChildren();
    if (!filtrados.length) {
      const v = document.createElement("div");
      v.className = "hud-vacio";
      v.textContent = "Sin modelos 3D en Descargas +\\Modelos 3D o Impresion 3D.";
      listaBox.append(v);
      return;
    }
    filtrados.forEach((m, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "modelo-item" + (m.id === seleccionadoId ? " activo" : "") + (idx === hoverIdx ? " hover-gesto" : "");
      const st = document.createElement("strong");
      st.textContent = m.nombre;
      const sm = document.createElement("small");
      sm.textContent = `${m.origen.toUpperCase()} · ${m.formato} · ${m.tiempo_texto}`;
      btn.append(st, sm);
      btn.addEventListener("click", () => { hoverIdx = idx; seleccionarModelo(m.id); });
      listaBox.append(btn);
    });
  }

  async function cargarModelos() {
    try {
      const d = await api("/v1/jarvis3d/modelos");
      modelos = d.modelos || [];
      renderLista();
      if (modelos.length && !seleccionadoId) seleccionarModelo(modelos[0].id, false);
    } catch (err) {
      listaBox.textContent = "Error cargando modelos: " + err.message;
    }
  }

  // ---------------- AR Overlay + Seguimiento de gestos ----------------
  function dibujarOverlay(data) {
    const rect = arOverlay.getBoundingClientRect();
    if (rect.width > 10 && rect.height > 10 && (arOverlay.width !== Math.round(rect.width) || arOverlay.height !== Math.round(rect.height))) {
      arOverlay.width = Math.round(rect.width);
      arOverlay.height = Math.round(rect.height);
    }
    const W = arOverlay.width, H = arOverlay.height;
    arCtx.clearRect(0, 0, W, H);
    if (!data || !data.ok) return;

    // La imagen #ar-video tiene scaleX(-1) para vista espejo, así que espejamos x -> (1 - x)
    if (data.rostro && Array.isArray(data.rostro.bbox)) {
      const [x1, y1, x2, y2] = data.rostro.bbox;
      const rx = (1 - x2) * W, ry = y1 * H, rw = (x2 - x1) * W, rh = (y2 - y1) * H;
      arCtx.strokeStyle = "#38f29e";
      arCtx.lineWidth = 2;
      arCtx.strokeRect(rx, ry, rw, rh);
      arCtx.fillStyle = "#38f29e";
      arCtx.font = "12px Segoe UI, sans-serif";
      arCtx.fillText("MORLET · FACE TRACK", rx, Math.max(14, ry - 6));
    }

    for (const mano of data.manos || []) {
      const pts = mano.puntos || [];
      arCtx.strokeStyle = "#00e5ff";
      arCtx.lineWidth = 2;
      for (const [a, b] of CONEXIONES_MANO) {
        if (!pts[a] || !pts[b]) continue;
        arCtx.beginPath();
        arCtx.moveTo((1 - pts[a][0]) * W, pts[a][1] * H);
        arCtx.lineTo((1 - pts[b][0]) * W, pts[b][1] * H);
        arCtx.stroke();
      }
      for (let i = 0; i < pts.length; i++) {
        const px = (1 - pts[i][0]) * W, py = pts[i][1] * H;
        arCtx.fillStyle = i === 8 || i === 4 ? "#ffbe3b" : "#00e5ff";
        arCtx.beginPath();
        arCtx.arc(px, py, i === 8 ? 5.5 : 3.2, 0, Math.PI * 2);
        arCtx.fill();
      }
    }

    const ctrl = data.control || {};
    if (ctrl.hold_progress > 0) {
      const cx = (1 - (ctrl.cursor?.[0] ?? 0.5)) * W;
      const cy = (ctrl.cursor?.[1] ?? 0.5) * H;
      arCtx.strokeStyle = "#38f29e";
      arCtx.lineWidth = 5;
      arCtx.beginPath();
      arCtx.arc(cx, cy, 34, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * ctrl.hold_progress);
      arCtx.stroke();
      arCtx.fillStyle = "#fff";
      arCtx.font = "bold 12px Segoe UI, sans-serif";
      arCtx.fillText("IMPRIMIENDO " + Math.round(ctrl.hold_progress * 100) + "%", cx - 44, cy - 42);
    }
  }

  async function cicloTrack() {
    if (!camaraActiva || document.hidden) {
      trackTimer = setTimeout(cicloTrack, 500);
      return;
    }
    try {
      const d = await api("/v1/jarvis3d/track");
      ultimoTrack = d;
      if (!d.ok) {
        $("hud-track-chip").textContent = "Webcam: " + (d.motivo || "Pausa");
        arAviso.textContent = d.mensaje || "Activa la Cámara Web (Principal) en Matick para seguimiento con manos.";
        arAviso.hidden = false;
      } else {
        arAviso.hidden = true;
        const nManos = (d.manos || []).length;
        const ctrl = d.control || {};
        $("hud-track-chip").textContent = `Rostro: ${d.rostro ? "OK" : "—"} · Manos: ${nManos}`;
        $("hud-gesto-chip").textContent = "Gesto: " + (ctrl.gesto || "none");
        dibujarOverlay(d);

        if (ctrl.swipe === "swipe_up" && modelos.length) {
          hoverIdx = (hoverIdx - 1 + modelos.length) % modelos.length;
          renderLista();
        } else if (ctrl.swipe === "swipe_down" && modelos.length) {
          hoverIdx = (hoverIdx + 1) % modelos.length;
          renderLista();
        }
        if (ctrl.trigger_select && modelos[hoverIdx]) {
          seleccionarModelo(modelos[hoverIdx].id, true);
        }
        if (ctrl.gesto === "pinch" && ctrl.pinch_delta) {
          rotYaw -= ctrl.pinch_delta[0] * 6.5;
          rotPitch = Math.max(-1.4, Math.min(1.4, rotPitch + ctrl.pinch_delta[1] * 5.0));
        }
        if (ctrl.gesto === "two_fingers") {
          zoomDist = Math.max(1.4, zoomDist - 0.03);
        } else if (ctrl.gesto === "open_palm") {
          rotYaw += 0.02;
        }
        if (ctrl.trigger_print && seleccionadoId) {
          lanzarImpresion();
        }
      }
    } catch {}
    trackTimer = setTimeout(cicloTrack, 95);
  }

  // ---------------- Impresora 3D ----------------
  async function actualizarImpresora() {
    try {
      const e = await api("/v1/jarvis3d/estado");
      const imp = e.impresora || {};
      $("imp-modo-tag").textContent = imp.modo || "simulador";
      $("hud-imp-chip").textContent = "Impresora: " + (imp.estado || "Lista");
      $("imp-nozzle").textContent = (imp.nozzle_temp ?? 25) + " °C";
      $("imp-bed").textContent = (imp.bed_temp ?? 24) + " °C";
      $("imp-pct").textContent = (imp.progreso ?? 0) + "%";
      $("imp-estado-txt").textContent = imp.estado || "Lista";
      $("imp-bar").style.width = Math.min(100, Math.max(0, Number(imp.progreso || 0))) + "%";

      const cfg = imp.config || {};
      const camImg = $("imp-cam-img"), simHud = $("imp-sim-hud");
      if (cfg.camara_modo && cfg.camara_modo !== "simulador") {
        camImg.hidden = false;
        simHud.hidden = true;
        const esStreamUrl = cfg.camara_modo === "url" && String(cfg.camara_url || "").toLowerCase().includes("stream");
        if (!esStreamUrl || !camImg.dataset.srcSet) {
          camImg.src = "/app/jarvis3d/impresora/camara?t=" + Date.now();
          camImg.dataset.srcSet = esStreamUrl ? "1" : "";
        }
      } else {
        camImg.hidden = true;
        simHud.hidden = false;
      }
    } catch {}
  }

  async function lanzarImpresion() {
    if (!seleccionadoId) { decir("Selecciona primero un modelo 3D, señor."); return; }
    try {
      decir("De acuerdo, señor. Enviando modelo a impresión.");
      const r = await api("/v1/jarvis3d/imprimir", { modelo_id: seleccionadoId });
      decir(r.mensaje || "Impresión iniciada.");
      await actualizarImpresora();
    } catch (err) {
      decir("No pude iniciar la impresión: " + err.message);
    }
  }

  // ---------------- Voz J.A.R.V.I.S. ----------------
  function toggleVoz() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { decir("Este navegador no soporta reconocimiento de voz Web Speech."); return; }
    vozActiva = !vozActiva;
    $("btn-voz").textContent = vozActiva ? "🎙 Voz: Escuchando" : "🎙 Voz: Apagada";
    $("btn-voz").setAttribute("aria-pressed", String(vozActiva));
    if (!vozActiva && recVoz) { recVoz.stop(); recVoz = null; return; }
    recVoz = new SR();
    recVoz.lang = "es-MX";
    recVoz.continuous = true;
    recVoz.interimResults = false;
    recVoz.onresult = (ev) => {
      const txt = (ev.results[ev.results.length - 1]?.[0]?.transcript || "").toLowerCase();
      arSubs.textContent = "Tú: " + txt;
      if (txt.includes("imprim")) lanzarImpresion();
      else if (txt.includes("siguiente") && modelos.length) {
        hoverIdx = (hoverIdx + 1) % modelos.length;
        seleccionarModelo(modelos[hoverIdx].id, true);
      } else if (txt.includes("anterior") && modelos.length) {
        hoverIdx = (hoverIdx - 1 + modelos.length) % modelos.length;
        seleccionarModelo(modelos[hoverIdx].id, true);
      } else if (txt.includes("jarvis") || txt.includes("matick")) {
        const peticion = txt.replace(/\b(?:hey\s+)?(?:jarvis|matick)\b[:,\s]*/i, "").trim();
        if (peticion.length > 2) enviarAlAsistente(peticion, true);
        else decir("A sus órdenes. Dime qué necesitas.");
      }
    };
    recVoz.onend = () => { if (vozActiva && !vozRespondiendo) try { recVoz.start(); } catch {} };
    recVoz.start();
  }

  // ---------------- Eventos UI ----------------
  buscarInp.addEventListener("input", renderLista);
  $("jarvis-chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    enviarAlAsistente($("jarvis-chat-input").value);
  });
  $("jarvis-chat-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("jarvis-chat-form").requestSubmit();
    }
  });
  $("btn-refrescar-modelos").addEventListener("click", cargarModelos);
  $("btn-imprimir").addEventListener("click", lanzarImpresion);
  $("btn-pausar").addEventListener("click", () => api("/v1/jarvis3d/impresora/control", { accion: "pausar" }).then(actualizarImpresora));
  $("btn-cancelar").addEventListener("click", () => api("/v1/jarvis3d/impresora/control", { accion: "cancelar" }).then(actualizarImpresora));
  $("holo-rot-izq").addEventListener("click", () => { rotYaw -= 0.45; });
  $("holo-rot-der").addEventListener("click", () => { rotYaw += 0.45; });
  $("holo-zoom-in").addEventListener("click", () => { zoomDist = Math.max(1.2, zoomDist - 0.3); });
  $("holo-zoom-out").addEventListener("click", () => { zoomDist = Math.min(6.5, zoomDist + 0.3); });
  $("holo-reset").addEventListener("click", () => { rotYaw = 0.65; rotPitch = 0.35; zoomDist = 2.6; });
  $("btn-holo").addEventListener("click", () => {
    modoHolograma = !modoHolograma;
    $("btn-holo").setAttribute("aria-pressed", String(modoHolograma));
  });
  $("btn-camara").addEventListener("click", async () => {
    const boton = $("btn-camara");
    const siguiente = !camaraActiva;
    boton.disabled = true;
    try {
      const webcam = await window.MatickJarvisGlb.cambiarPermisoWebcam(api, boton, arVideo, siguiente);
      camaraActiva = webcam.activa;
      mostrarEstadoWebcam(webcam);
      programarConsultaEstadoWebcam();
    } catch (error) {
      arAviso.textContent = "No pude cambiar el permiso de la cámara: " + (error?.message || "error desconocido");
      arAviso.hidden = false;
    } finally {
      boton.disabled = false;
    }
  });
  $("btn-voz").addEventListener("click", toggleVoz);

  $("btn-cfg-imp").addEventListener("click", async () => {
    const e = await api("/v1/jarvis3d/estado").catch(() => ({}));
    const cfg = e?.impresora?.config || {};
    $("cfg-driver").value = cfg.driver || "simulador";
    $("cfg-nombre").value = cfg.nombre || "";
    $("cfg-url").value = cfg.url || "";
    $("cfg-apikey").value = "";
    $("cfg-cam-modo").value = cfg.camara_modo || "simulador";
    $("cfg-cam-url").value = cfg.camara_url || "";
    dlgImp.showModal();
  });
  $("dlg-cerrar").addEventListener("click", () => dlgImp.close());
  $("form-impresora").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("/v1/jarvis3d/impresora/config", {
        driver: $("cfg-driver").value,
        nombre: $("cfg-nombre").value,
        url: $("cfg-url").value,
        api_key: $("cfg-apikey").value,
        camara_modo: $("cfg-cam-modo").value,
        camara_url: $("cfg-cam-url").value,
      });
      $("imp-cam-img").dataset.srcSet = "";
      dlgImp.close();
      await actualizarImpresora();
      decir("Configuración de impresora guardada, señor.");
    } catch (err) {
      alert(err.message);
    }
  });

  window.addEventListener("beforeunload", () => {
    clearTimeout(trackTimer);
    clearInterval(impTimer);
    if (token) {
      fetch("/v1/jarvis3d/impresora/control", {
        method: "POST",
        keepalive: true,
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ accion: "detener_worker" }),
      }).catch(() => {});
    }
  });

  (async () => {
    await obtenerToken();
    await sincronizarCamaraInicial();
    await Promise.all([cargarModelos(), actualizarImpresora()]);
    requestAnimationFrame(renderHoloLoop);
    cicloTrack();
    impTimer = setInterval(actualizarImpresora, 2000);
  })();
})();
