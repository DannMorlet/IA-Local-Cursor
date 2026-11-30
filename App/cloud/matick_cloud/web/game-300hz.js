const $ = id => document.getElementById(id);
const MODES = new Set(["combate", "exploracion", "pausa", "benchmark_dry_run"]);
const SESSION_AI_NAMES = {
  clasico: "Matick Clásico",
  nitrogen: "NitroGen · Action",
  sb3: "Stable-Baselines3",
  rllib: "Ray RLlib",
};
const elements = {
  tokenForm: $("token-form"), tokenInput: $("bearer-token"), connect: $("connect-button"), forget: $("forget-token"),
  mode: $("game-mode"), inputs: $("inputs-enabled"), start: $("start-button"), stop: $("stop-button"),
  connection: $("connection-status"), engine: $("engine-indicator"), engineText: $("engine-indicator").querySelector("span"),
  stream: $("stream-status"), fps: $("fps-value"), latency: $("latency-value"), reportedMode: $("reported-mode"),
  lastUpdate: $("last-update"), actionFeedback: $("action-feedback"), telemetryFeedback: $("telemetry-feedback"),
  iaBadge: $("ia-session-badge"), iaBadgeText: $("ia-session-badge")?.querySelector("span"),
  iaExtra: $("ia-session-extra"), iaAlgo: $("ia-algo"), iaEnv: $("ia-env"), iaJuego: $("ia-juego"),
  iaFeedback: $("ia-session-feedback"), iaButtons: Array.from(document.querySelectorAll("[data-session-ai]")),
};
let selectedSessionAI = "clasico";
let iaBusy = false;
let token = "";
let socket = null;
let pollTimer = 0;
let reconnectTimer = 0;
let reconnectDelay = 1500;
let requestBusy = false;
let profileBusy = false;
let streamRequested = false;
let alive = true;

function showFeedback(element, message, kind = "") {
  element.textContent = message;
  element.dataset.kind = kind;
}

function setConnection(message, state = "idle") {
  elements.connection.dataset.state = state;
  elements.connection.querySelector("span").textContent = message;
}

function setStream(message, state = "idle") {
  elements.stream.dataset.state = state;
  elements.stream.lastChild.textContent = " " + message;
}

function setAuthenticated(connected) {
  elements.mode.disabled = !connected || profileBusy || selectedSessionAI !== "clasico";
  elements.inputs.disabled = !connected || requestBusy || (selectedSessionAI === "clasico" && elements.mode.value === "benchmark_dry_run");
  elements.start.disabled = !connected || requestBusy || iaBusy;
  elements.stop.disabled = !connected || requestBusy || iaBusy;
  elements.connect.hidden = connected;
  elements.forget.hidden = !connected;
  elements.tokenInput.disabled = connected;
  for (const btn of elements.iaButtons) btn.disabled = !connected || requestBusy || iaBusy;
  if (elements.iaAlgo) elements.iaAlgo.disabled = !connected || iaBusy;
  if (elements.iaEnv) elements.iaEnv.disabled = !connected || iaBusy;
  if (elements.iaJuego) elements.iaJuego.disabled = !connected || iaBusy;
}

function renderIAState(ia) {
  if (!ia || typeof ia !== "object") return;
  const elegido = ia.motor_elegido || "clasico";
  selectedSessionAI = elegido;
  for (const btn of elements.iaButtons) {
    const activoBtn = btn.dataset.sessionAi === elegido;
    btn.setAttribute("aria-pressed", String(activoBtn));
  }
  const showExtra = elegido === "sb3" || elegido === "rllib" || elegido === "nitrogen";
  if (elements.iaExtra) elements.iaExtra.hidden = !showExtra;
  const envWrap = elements.iaEnv?.parentElement;
  const algoWrap = elements.iaAlgo?.parentElement;
  if (envWrap) envWrap.hidden = elegido === "nitrogen";
  if (algoWrap) algoWrap.hidden = elegido === "nitrogen";
  if (ia.config) {
    if (elements.iaAlgo && ia.config.algoritmo) elements.iaAlgo.value = ia.config.algoritmo;
    if (elements.iaEnv && ia.config.entorno) elements.iaEnv.value = ia.config.entorno;
    if (elements.iaJuego && document.activeElement !== elements.iaJuego && ia.config.juego !== undefined) {
      elements.iaJuego.value = ia.config.juego || "";
    }
  }
  if (elements.iaBadge && elements.iaBadgeText) {
    elements.iaBadge.dataset.state = ia.activo ? "on" : "off";
    elements.iaBadgeText.textContent = (SESSION_AI_NAMES[elegido] || elegido) + (ia.activo ? " · Activa" : " · Lista");
  }
  if (ia.activo && ia.motor_activo && ia.motor_activo !== "clasico" && ia.telemetry) {
    renderState({
      enabled: true,
      estado: ia.telemetry.estado || "activo",
      inputs_habilitados: ia.telemetry.inputs_habilitados,
      modo_actual: `${ia.motor_activo}${ia.telemetry.algoritmo ? " " + ia.telemetry.algoritmo : ""}`,
      fps_reales: ia.telemetry.fps_reales,
      total_ms: ia.telemetry.latencia_ms,
    });
  }
  if (elements.iaFeedback && ia.telemetry?.ultimo_mensaje) {
    showFeedback(elements.iaFeedback, ia.telemetry.ultimo_mensaje, ia.telemetry.error ? "error" : (ia.activo ? "success" : ""));
  }
  setAuthenticated(Boolean(token));
}

async function refreshIAState() {
  if (!token) return;
  try {
    const ia = await api("/v1/game/ia");
    renderIAState(ia);
  } catch { /* fallback si el backend previo aún no expone /v1/game/ia */ }
}

function formatNumber(value, digits = 1) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString("es-MX", { maximumFractionDigits: digits }) : null;
}

function findValue(source, keys) {
  const wanted = new Set(keys.map(key => key.toLowerCase()));
  const pending = [source];
  const seen = new Set();
  while (pending.length) {
    const value = pending.shift();
    if (!value || typeof value !== "object" || seen.has(value)) continue;
    seen.add(value);
    for (const [key, nested] of Object.entries(value)) {
      if (wanted.has(key.toLowerCase()) && nested !== null && nested !== undefined && nested !== "") return nested;
    }
    for (const nested of Object.values(value)) if (nested && typeof nested === "object") pending.push(nested);
  }
  return undefined;
}

function setEngineState(value) {
  let isOn;
  if (typeof value === "boolean") isOn = value;
  else if (typeof value === "number") isOn = value > 0;
  else if (typeof value === "string") {
    const normalized = value.toLowerCase();
    if (["on", "running", "activo", "encendido", "started", "true", "iniciando", "deteniendo"].includes(normalized)) isOn = true;
    if (["off", "stopped", "inactivo", "apagado", "false", "idle"].includes(normalized)) isOn = false;
    if (normalized === "error") {
      elements.engine.dataset.state = "error";
      elements.engineText.textContent = "Error del motor";
      return;
    }
  }
  if (isOn === undefined) {
    elements.engine.dataset.state = "unknown";
    elements.engineText.textContent = "Estado desconocido";
  } else {
    elements.engine.dataset.state = isOn ? "on" : "off";
    elements.engineText.textContent = isOn ? "Motor encendido" : "Motor apagado";
  }
}

function renderTelemetry(payload) {
  const fps = findValue(payload, ["fps_reales", "fps", "fps_actual", "frame_rate", "frames_per_second", "framesPerSecond"]);
  const latency = findValue(payload, ["total_ms", "latencia_total_ms", "latency_total_ms", "total_latency_ms", "latencia_total", "latency_total", "total_latency", "latencia_ms", "latency_ms"]);
  if (fps !== undefined) elements.fps.textContent = formatNumber(fps, 2) ?? "—";
  if (latency !== undefined) elements.latency.textContent = formatNumber(latency, 2) ?? "—";
  const mode = findValue(payload, ["modo_actual", "mode", "modo"]);
  if (typeof mode === "string" && mode) {
    elements.reportedMode.textContent = mode;
    if (MODES.has(mode) && !profileBusy) elements.mode.value = mode;
  }
  const hasMetrics = fps !== undefined || latency !== undefined;
  if (hasMetrics) {
    elements.lastUpdate.textContent = new Date().toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    showFeedback(elements.telemetryFeedback, "Telemetría actualizada.", "success");
  }
}

async function readResponse(response) {
  let data = {};
  try { data = await response.json(); } catch { /* respuestas vacías o no JSON */ }
  if (!response.ok) {
    const detail = data?.error || data?.detail || data?.message;
    const blockedByGameRule = response.status === 403 && typeof detail === "string" && /anti-cheat|en línea|bloqueado/i.test(detail);
    if ((response.status === 401 || response.status === 403) && !blockedByGameRule) throw Object.assign(new Error("Token inválido o sin permiso."), { auth: true });
    throw new Error(detail ? String(detail) : `Servicio no disponible (HTTP ${response.status}).`);
  }
  return data;
}

async function api(path, body, methodOverride) {
  if (!token) throw new Error("Introduce tu token para continuar.");
  const headers = { Authorization: `Bearer ${token}`, Accept: "application/json" };
  const options = { method: methodOverride || (body === undefined ? "GET" : "POST"), headers, cache: "no-store" };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("No se pudo contactar la API. Comprueba tu conexión e inténtalo de nuevo."); }
  return readResponse(response);
}

function disconnectSocket() {
  streamRequested = false;
  clearTimeout(reconnectTimer);
  reconnectTimer = 0;
  if (socket) {
    socket.onclose = null;
    socket.onerror = null;
    socket.onmessage = null;
    try { socket.close(); } catch { /* socket ya cerrado */ }
    socket = null;
  }
}

function forgetToken(message = "Token eliminado de memoria.") {
  token = "";
  clearInterval(pollTimer);
  pollTimer = 0;
  disconnectSocket();
  setAuthenticated(false);
  setConnection("Token requerido", "idle");
  setStream("Esperando conexión", "idle");
  elements.inputs.checked = false;
  showFeedback(elements.actionFeedback, message);
  showFeedback(elements.telemetryFeedback, "Conecta para consultar la telemetría.");
}

function handleError(error, feedbackElement = elements.actionFeedback) {
  if (error?.auth) {
    forgetToken("El token fue rechazado. Introduce uno válido para continuar.");
    elements.tokenInput.focus();
    return;
  }
  showFeedback(feedbackElement, error?.message || "Ocurrió un error inesperado.", "error");
}

function renderState(state) {
  if (!state || typeof state !== "object") return;
  const engine = typeof state.enabled === "boolean" ? state.enabled : findValue(state, ["running", "activo", "encendido", "is_running", "isRunning", "estado"]);
  if (engine !== undefined) setEngineState(engine);
  if (typeof state.inputs_habilitados === "boolean") elements.inputs.checked = state.inputs_habilitados;
  if (MODES.has(state.modo_actual) && !profileBusy) elements.mode.value = state.modo_actual;
  if (state.estado === "error" || state.error) {
    setEngineState("error");
    showFeedback(elements.actionFeedback, state.error || "El motor no pudo iniciarse.", "error");
  } else if (state.estado === "iniciando") {
    showFeedback(elements.actionFeedback, "Iniciando en segundo plano; esperando estado real del motor.");
  }
  renderTelemetry(state);
}

async function refreshState() {
  if (!token || requestBusy) return;
  try {
    const state = await api("/v1/game/state");
    renderState(state);
    await refreshIAState();
    setConnection("API conectada", "connected");
    if (elements.telemetryFeedback.dataset.kind === "error") showFeedback(elements.telemetryFeedback, "API disponible; esperando datos de telemetría.");
  } catch (error) {
    handleError(error, elements.telemetryFeedback);
    if (!error?.auth) setConnection("API no disponible", "error");
  }
}

async function requestTicket() {
  if (!token || !streamRequested || !alive) return;
  try {
    const response = await api("/v1/game/stream-ticket", {});
    const ticket = findValue(response, ["ticket", "stream_ticket", "streamTicket"]);
    if (typeof ticket !== "string" || !ticket) throw new Error("La API no proporcionó un ticket para la telemetría.");
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${protocol}//${location.host}/v1/game/stream?ticket=${encodeURIComponent(ticket)}`;
    const nextSocket = new WebSocket(url);
    socket = nextSocket;
    setStream("Conectando telemetría…");
    nextSocket.onopen = () => {
      if (socket !== nextSocket) return;
      reconnectDelay = 1500;
      setStream("En vivo", "live");
      showFeedback(elements.telemetryFeedback, "Telemetría en tiempo real conectada.", "success");
    };
    nextSocket.onmessage = event => {
      if (socket !== nextSocket) return;
      try { renderState(JSON.parse(event.data)); }
      catch { showFeedback(elements.telemetryFeedback, "Se recibió un dato de telemetría con formato no válido.", "error"); }
    };
    nextSocket.onerror = () => {
      if (socket === nextSocket) setStream("Stream no disponible · consulta periódica activa", "error");
    };
    nextSocket.onclose = () => {
      if (socket !== nextSocket) return;
      socket = null;
      if (!token || !streamRequested || !alive) return;
      setStream("Stream interrumpido · consulta periódica activa", "error");
      const delay = reconnectDelay;
      reconnectDelay = Math.min(reconnectDelay * 2, 30000);
      reconnectTimer = setTimeout(() => { reconnectTimer = 0; requestTicket(); }, delay);
    };
  } catch (error) {
    if (error?.auth) handleError(error, elements.telemetryFeedback);
    else {
      setStream("Stream no disponible · consulta periódica activa", "error");
      if (token && streamRequested && alive && !reconnectTimer) {
        const delay = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 2, 30000);
        reconnectTimer = setTimeout(() => { reconnectTimer = 0; requestTicket(); }, delay);
      }
    }
  }
}

async function connectWithToken(candidate) {
  token = candidate;
  setAuthenticated(true);
  setConnection("Conectando…", "idle");
  showFeedback(elements.actionFeedback, "Consultando el estado del motor…");
  try {
    const state = await api("/v1/game/state");
    renderState(state);
    await refreshIAState();
    setConnection("API conectada", "connected");
    showFeedback(elements.actionFeedback, "Conectado. Los inputs permanecen desactivados.", "success");
    clearInterval(pollTimer);
    pollTimer = setInterval(refreshState, 4000);
    streamRequested = true;
    requestTicket();
  } catch (error) {
    handleError(error);
    if (!error?.auth) {
      setConnection("API no disponible", "error");
      clearInterval(pollTimer);
      pollTimer = setInterval(refreshState, 4000);
      streamRequested = true;
      requestTicket();
    }
    if (error?.auth) elements.tokenInput.focus();
  }
}

async function runAction(path, body, successText) {
  if (!token || requestBusy) return;
  requestBusy = true;
  setAuthenticated(true);
  showFeedback(elements.actionFeedback, "Enviando solicitud…");
  try {
    const result = await api(path, body, "POST");
    if (result?.estado && typeof result.estado === "object") renderIAState(result.estado);
    else if (result && typeof result === "object") renderState(result);
    showFeedback(elements.actionFeedback, successText, "success");
    await refreshState();
  } catch (error) {
    handleError(error);
  } finally {
    requestBusy = false;
    setAuthenticated(Boolean(token));
  }
}

async function selectSessionAI(motor) {
  if (!token || iaBusy || requestBusy) return;
  iaBusy = true;
  setAuthenticated(true);
  showFeedback(elements.iaFeedback, `Cambiando sesión exclusiva a ${SESSION_AI_NAMES[motor] || motor}…`);
  try {
    const payload = {
      motor,
      algoritmo: elements.iaAlgo?.value || "PPO",
      entorno: elements.iaEnv?.value || "CartPole-v1",
      juego: (elements.iaJuego?.value || "").trim(),
      ventana: (elements.iaJuego?.value || "").trim(),
      inputs_habilitados: elements.inputs.checked === true,
    };
    const res = await api("/v1/game/ia/elegir", payload, "POST");
    if (res?.estado) renderIAState(res.estado);
    const prevTxt = res?.detenido_previo ? ` Se detuvo «${SESSION_AI_NAMES[res.detenido_previo] || res.detenido_previo}» antes.` : "";
    showFeedback(elements.iaFeedback, `Solo 1 a la vez: ${SESSION_AI_NAMES[motor] || motor} quedó seleccionada.${prevTxt}`, "success");
  } catch (error) {
    handleError(error, elements.iaFeedback);
  } finally {
    iaBusy = false;
    setAuthenticated(Boolean(token));
  }
}

elements.tokenForm.addEventListener("submit", event => {
  event.preventDefault();
  const candidate = elements.tokenInput.value.trim();
  if (!candidate) return;
  elements.tokenInput.value = "";
  connectWithToken(candidate);
});
elements.forget.addEventListener("click", () => forgetToken());
for (const btn of elements.iaButtons) {
  btn.addEventListener("click", () => selectSessionAI(btn.dataset.sessionAi));
}
elements.start.addEventListener("click", () => {
  if (selectedSessionAI !== "clasico") {
    const juegoVal = (elements.iaJuego?.value || "").trim();
    const entornoVal = elements.iaEnv?.value || "CartPole-v1";
    const modoExec = elements.mode.value === "benchmark_dry_run" ? "probar" : "jugar";
    runAction("/v1/game/ia/iniciar", {
      motor: selectedSessionAI,
      modo: modoExec,
      algoritmo: elements.iaAlgo?.value || "PPO",
      entorno: (juegoVal && entornoVal === "CartPole-v1" && modoExec === "jugar") ? "ventana_juego" : entornoVal,
      juego: juegoVal,
      ventana: juegoVal,
      inputs_habilitados: modoExec === "probar" ? false : elements.inputs.checked === true,
    }, `Iniciando sesión exclusiva con ${SESSION_AI_NAMES[selectedSessionAI] || selectedSessionAI}…`);
    return;
  }
  runAction("/v1/game/start", {
    modo_actual: elements.mode.value,
    inputs_habilitados: elements.inputs.checked === true
  }, "Solicitud de encendido enviada.");
});
elements.stop.addEventListener("click", async () => {
  if (!token || requestBusy) return;
  if (selectedSessionAI !== "clasico") {
    await runAction("/v1/game/ia/detener", {}, "Sesión exclusiva de juego detenida.");
    return;
  }
  await runAction("/v1/game/stop", {}, "Solicitud de apagado enviada.");
});
elements.mode.addEventListener("change", async () => {
  if (elements.mode.value === "benchmark_dry_run") elements.inputs.checked = false;
  elements.inputs.disabled = !token || elements.mode.value === "benchmark_dry_run" || requestBusy;
  if (!token || profileBusy) return;
  profileBusy = true;
  elements.mode.disabled = true;
  try {
    await api("/v1/game/profile", { modo_actual: elements.mode.value });
    showFeedback(elements.actionFeedback, "Perfil actualizado.", "success");
  } catch (error) { handleError(error); }
  finally {
    profileBusy = false;
    elements.mode.disabled = !token;
  }
});
window.addEventListener("pagehide", () => {
  alive = false;
  clearInterval(pollTimer);
  clearTimeout(reconnectTimer);
  disconnectSocket();
});