// Matick 3D Game Engine — Motor WebGL2 offline (Three.js 0.187 + GLTFLoader)
// Soporta Battle Royale Táctico 3D (estilo PUBG Mobile HDR), Survival Horror (RE2), RPG Fantasía + NPCs IA (Skyrim), Sci-Fi y Aventura.
import * as THREE from "/app/vendor/three-bundle.mjs";
import { GLTFLoader } from "/app/vendor/three-bundle.mjs";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(window.location.search);
const GAME_ID = (params.get("id") || "").trim();

let authToken = "";
let gdd = null;
let started = false;
let paused = false;
let dialogOpen = false;
let noteOpen = false;
let lootOpen = false;
let gameEnded = false;
let muted = false;
let cameraFirstPerson = false;

// Audio
let bgmAudio = null;
let voiceAudio = null;
let audioCtx = null;

// Three.js scene
let renderer, scene, camera;
let glbCache = new Map();
let playerGroup, playerMesh, weaponMesh, flashlight, muzzleLight;
let colliders = [];          // {minX, maxX, minZ, maxZ, maxY}
let walkableSurfaces = [];   // {minX, maxX, minZ, maxZ, y, rampAxis?, rampStart?, rampEnd?, yStart?, yEnd?}
let buildingsMap = [];       // para minimapa {x, z, w, d}
let enemies = [];            // {id, name, group, hp, maxHp, speed, attackCd, fireCd, hitFlash, home, dead, patrolAng, targetPos}
let npcs = [];               // {data, group, orb, hp, maxHp, fireCd, allyMode}
let relics = [];             // {data, group, collected, pos}
let loreNotes = [];          // {data, group, pos}
let pickups = [];            // {kind, group, pos, taken}
let projectiles = [];        // {mesh, vel, life, dmg, fromEnemy, ownerName}
let throwables = [];         // {kind: 'frag'|'smoke', mesh, vel, fuse}
let smokeClouds = [];        // {group, pos, radius, life, maxLife}
let lootCrates = [];         // {id, title, group, smokePuffs, pos, items, opened}
let activeLootCrate = null;
let particles = null;
let particleVel = [];
let flickerLights = [];
let monumentPos = new THREE.Vector3(0, 0, 0);
let portalRing = null;

// Caballo Espectral montable (Battle Royale)
let horse = null;            // {group, pos, yaw, speed, trailTimer}

// Zona Segura azul (Battle Royale)
const zoneState = {
  center: new THREE.Vector3(0, 0, -8),
  radius: 86,
  targetRadius: 24,
  phase: 1,
  timer: 140,
  wallMesh: null,
  ringMesh: null,
  dmgTick: 0,
};

// Kill Feed & Eliminador As
let killFeed = [];
let aceUnlocked = false;
let aceBannerTimer = 0;
let dmgFlashTimer = 0;

// Piloto Automático IA Jugadora en vivo
const aiState = {
  enabled: false,
  action: "Apagada",
  reason: "",
  strafeDir: 1,
  strafeTimer: 0,
  decisionTimer: 0,
  burstTimer: 0,
};

// Scopes Battle Royale
const SCOPES = [
  { id: "reddot", label: "Punto Rojo", fov: 46, tag: "1.4x" },
  { id: "holo", label: "Holo", fov: 36, tag: "2x" },
  { id: "6x", label: "Mira 6x", fov: 20, tag: "6x" },
];

// Estado jugador
const playerState = {
  pos: new THREE.Vector3(0, 0, 12),
  velY: 0,
  onGround: true,
  yaw: 0,
  pitch: 0.14,
  hp: 100,
  maxHp: 100,
  mp: 100,
  maxMp: 100,
  sp: 100,
  maxSp: 100,
  boost: 25,
  ammo: 12,
  reserveAmmo: 48,
  potions: 3,
  // Battle Royale loadout
  weapons: [
    { id: "ace32", name: "ACE32", magSize: 35, ammo: 35, reserve: 210, dmg: 34, cd: 0.11, speed: 78, color: "#4cc9ff" },
    { id: "uzi", name: "UZI", magSize: 32, ammo: 32, reserve: 180, dmg: 22, cd: 0.068, speed: 70, color: "#ffd166" },
  ],
  weaponIdx: 0,
  scopeIdx: 1,
  helmetLv: 1,
  vestLv: 1,
  bagLv: 1,
  medkits: 2,
  drinks: 2,
  frags: 2,
  smokes: 3,
  stance: "stand",   // stand | crouch | prone
  peek: 0,           // -1 | 0 | 1
  autoRun: false,
  mounted: false,
  aiming: false,
  blocking: false,
  flashlightOn: true,
  attackCd: 0,
  stepTimer: 0,
  bobPhase: 0,
  kills: 0,
  npcChats: 0,
  startTime: 0,
  lastHitTime: -99,
};

const keys = new Set();
let mouseFireHeld = false;
let draggingLook = false;
let lastMouseX = 0;
let lastMouseY = 0;
let activeNpc = null;
let npcHistories = new Map();
let subtitleTimer = 0;
let toastTimer = 0;

// Estado completo Control Xbox Series X (Web Gamepad API "standard" · USB-C / Bluetooth)
let virtualGamepad = null;
const xboxState = {
  connected: false,
  activeInput: false,
  name: "",
  prevBtns: new Array(18).fill(false),
  bHoldTime: 0,
  bProneDone: false,
  rbHoldTime: 0,
  rbSmokeDone: false,
  lsClickLast: 0,
  sprintToggled: false,
  navCd: 0,
  menuIdx: 0,
  lastOverlayKey: "",
  aimWasGamepad: false,
  rumblesCount: 0,
};

const isBR = () => gdd?.genero === "battle_royale";

// ------------------------------------------------------------------ Altura de Terreno 3D (Heightmap Erangel)

function terrainY(x, z) {
  if (!isBR()) return 0;
  // Meseta plana alrededor de la aldea central (-28..28, -26..26) para que casas y calles asienten perfecto
  const distAldea = Math.hypot(x * 0.9, (z + 2) * 0.9);
  const flatFactor = Math.max(0, Math.min(1, (distAldea - 24) / 22));
  const h =
    Math.sin(x * 0.052) * Math.cos(z * 0.048) * 3.8 +
    Math.sin(x * 0.11 + z * 0.09) * 1.45 +
    Math.max(0, (distAldea - 52) * 0.14);
  return Math.max(-0.6, h * flatFactor);
}

function getFloorY(x, z, curY = 0) {
  let y = terrainY(x, z);
  for (const s of walkableSurfaces) {
    if (x >= s.minX && x <= s.maxX && z >= s.minZ && z <= s.maxZ) {
      let sy = s.y;
      if (s.rampAxis === "z") {
        const t = Math.max(0, Math.min(1, (z - s.rampStart) / Math.max(0.01, s.rampEnd - s.rampStart)));
        sy = s.yStart + (s.yEnd - s.yStart) * t;
      } else if (s.rampAxis === "x") {
        const t = Math.max(0, Math.min(1, (x - s.rampStart) / Math.max(0.01, s.rampEnd - s.rampStart)));
        sy = s.yStart + (s.yEnd - s.yStart) * t;
      }
      if (sy <= curY + 1.15 && sy > y) {
        y = sy;
      }
    }
  }
  return y;
}

// ------------------------------------------------------------------ Auth & API

async function getToken() {
  if (authToken) return authToken;
  try {
    const r = await fetch("/app/session.json", { cache: "no-store" });
    if (r.ok) {
      const j = await r.json();
      authToken = j.token || "";
    }
  } catch { /* modo sin sesión */ }
  return authToken;
}

async function apiJson(url, body) {
  const tk = await getToken();
  const opts = { headers: { Accept: "application/json" }, cache: "no-store" };
  if (tk) opts.headers.Authorization = "Bearer " + tk;
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "HTTP " + r.status);
  return j;
}

async function fetchAuthBuffer(url) {
  const tk = await getToken();
  const headers = tk ? { Authorization: "Bearer " + tk } : {};
  const r = await fetch(url, { headers, cache: "no-store" });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return await r.arrayBuffer();
}

async function fetchAuthBlobUrl(url) {
  const buf = await fetchAuthBuffer(url);
  const ext = (url.split(".").pop() || "").toLowerCase();
  const mime = ext.includes("wav") ? "audio/wav" : ext.includes("mp3") ? "audio/mpeg" : "application/octet-stream";
  return URL.createObjectURL(new Blob([buf], { type: mime }));
}

// ------------------------------------------------------------------ SFX Procedural WebAudio

function ensureAudioCtx() {
  if (!audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) audioCtx = new Ctx();
  }
  if (audioCtx && audioCtx.state === "suspended") {
    audioCtx.resume().catch(() => {});
  }
  return audioCtx;
}

function playSfx(tipo) {
  if (muted) return;
  const ctx = ensureAudioCtx();
  if (!ctx) return;
  const now = ctx.currentTime;
  const g = ctx.createGain();
  g.connect(ctx.destination);

  if (tipo === "step") {
    const o = ctx.createOscillator();
    o.type = "triangle";
    o.frequency.setValueAtTime(115 + Math.random() * 25, now);
    o.frequency.exponentialRampToValueAtTime(42, now + 0.055);
    g.gain.setValueAtTime(0.05, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + 0.065);
    o.connect(g);
    o.start(now);
    o.stop(now + 0.07);
    return;
  }
  if (tipo === "shoot" || tipo === "uzi") {
    const dur = tipo === "uzi" ? 0.08 : 0.13;
    const buf = ctx.createBuffer(1, Math.floor(ctx.sampleRate * dur), ctx.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = (Math.random() * 2 - 1) * Math.exp(-i / (data.length * 0.22));
    const src = ctx.createBufferSource();
    src.buffer = buf;
    g.gain.setValueAtTime(tipo === "uzi" ? 0.20 : 0.28, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + dur);
    src.connect(g);
    src.start(now);
    return;
  }
  if (tipo === "explode") {
    const buf = ctx.createBuffer(1, Math.floor(ctx.sampleRate * 0.55), ctx.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = (Math.random() * 2 - 1) * Math.exp(-i / (data.length * 0.35));
    const src = ctx.createBufferSource();
    src.buffer = buf;
    g.gain.setValueAtTime(0.42, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + 0.55);
    src.connect(g);
    src.start(now);
    return;
  }
  if (tipo === "smoke" || tipo === "portal") {
    const o = ctx.createOscillator();
    o.type = "sine";
    o.frequency.setValueAtTime(tipo === "portal" ? 320 : 180, now);
    o.frequency.exponentialRampToValueAtTime(tipo === "portal" ? 920 : 60, now + 0.35);
    g.gain.setValueAtTime(0.16, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + 0.38);
    o.connect(g);
    o.start(now);
    o.stop(now + 0.4);
    return;
  }
  if (tipo === "slash") {
    const o = ctx.createOscillator();
    o.type = "sawtooth";
    o.frequency.setValueAtTime(420, now);
    o.frequency.exponentialRampToValueAtTime(110, now + 0.14);
    g.gain.setValueAtTime(0.11, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
    o.connect(g);
    o.start(now);
    o.stop(now + 0.16);
    return;
  }
  if (tipo === "spell") {
    const o = ctx.createOscillator();
    o.type = "sine";
    o.frequency.setValueAtTime(260, now);
    o.frequency.exponentialRampToValueAtTime(680, now + 0.18);
    g.gain.setValueAtTime(0.14, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + 0.22);
    o.connect(g);
    o.start(now);
    o.stop(now + 0.23);
    return;
  }
  if (tipo === "pickup" || tipo === "victory") {
    const freqs = tipo === "victory" ? [440, 554, 659, 880] : [523, 659, 784];
    freqs.forEach((f, idx) => {
      const o = ctx.createOscillator();
      const gn = ctx.createGain();
      o.type = "triangle";
      o.frequency.setValueAtTime(f, now + idx * 0.08);
      gn.gain.setValueAtTime(0.12, now + idx * 0.08);
      gn.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.08 + 0.28);
      o.connect(gn);
      gn.connect(ctx.destination);
      o.start(now + idx * 0.08);
      o.stop(now + idx * 0.08 + 0.3);
    });
    return;
  }
  if (tipo === "hit" || tipo === "hurt") {
    const o = ctx.createOscillator();
    o.type = "square";
    o.frequency.setValueAtTime(tipo === "hurt" ? 130 : 240, now);
    o.frequency.exponentialRampToValueAtTime(52, now + 0.11);
    g.gain.setValueAtTime(0.14, now);
    g.gain.exponentialRampToValueAtTime(0.001, now + 0.12);
    o.connect(g);
    o.start(now);
    o.stop(now + 0.13);
  }
}

async function playVoiceUrl(url, subtitulo = "") {
  if (subtitulo) showSubtitle(subtitulo, 6500);
  if (muted || !url) return;
  try {
    const blobUrl = await fetchAuthBlobUrl(url);
    if (voiceAudio) voiceAudio.pause();
    voiceAudio = new Audio(blobUrl);
    voiceAudio.volume = 0.95;
    voiceAudio.play().catch(() => {});
  } catch { /* sin audio */ }
}

function playVoiceBase64(b64, mime, subtitulo = "") {
  if (subtitulo) showSubtitle(subtitulo, 6500);
  if (muted || !b64) return;
  try {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const blobUrl = URL.createObjectURL(new Blob([bytes], { type: mime || "audio/mpeg" }));
    if (voiceAudio) voiceAudio.pause();
    voiceAudio = new Audio(blobUrl);
    voiceAudio.volume = 0.95;
    voiceAudio.play().catch(() => {});
  } catch { /* ignore */ }
}

async function startBgm() {
  const musUrl = gdd?.assets?.musica?.principal?.url || gdd?.assets?.musica?.ambiente?.url || "";
  if (!musUrl) return;
  try {
    const blobUrl = await fetchAuthBlobUrl(musUrl);
    bgmAudio = new Audio(blobUrl);
    bgmAudio.loop = true;
    bgmAudio.volume = muted ? 0 : 0.30;
    bgmAudio.play().catch(() => {});
  } catch { /* fallback silencioso */ }
}

// ------------------------------------------------------------------ Texturas procedurales PBR (Canvas2D)

function makeCheckerTexture(c1, c2, size = 256, cells = 4) {
  const cv = document.createElement("canvas");
  cv.width = cv.height = size;
  const ctx = cv.getContext("2d");
  const step = size / cells;
  for (let y = 0; y < cells; y++) {
    for (let x = 0; x < cells; x++) {
      ctx.fillStyle = (x + y) % 2 === 0 ? c1 : c2;
      ctx.fillRect(x * step, y * step, step, step);
      ctx.strokeStyle = "rgba(0,0,0,0.22)";
      ctx.strokeRect(x * step, y * step, step, step);
    }
  }
  const tex = new THREE.CanvasTexture(cv);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(10, 10);
  return tex;
}

function makeStoneTexture(baseHex, accentHex, repeatX = 6, repeatY = 6) {
  const cv = document.createElement("canvas");
  cv.width = cv.height = 256;
  const ctx = cv.getContext("2d");
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, 256, 256);
  for (let row = 0; row < 8; row++) {
    const y = row * 32;
    const off = (row % 2) * 32;
    for (let col = -1; col < 5; col++) {
      const x = col * 64 + off;
      ctx.fillStyle = accentHex;
      ctx.globalAlpha = 0.08 + ((row * 7 + col * 13) & 7) * 0.025;
      ctx.fillRect(x + 2, y + 2, 60, 28);
      ctx.globalAlpha = 0.32;
      ctx.strokeStyle = "#080a0d";
      ctx.lineWidth = 2;
      ctx.strokeRect(x, y, 64, 32);
    }
  }
  ctx.globalAlpha = 1;
  const tex = new THREE.CanvasTexture(cv);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(repeatX, repeatY);
  return tex;
}

function makeTerracottaTexture() {
  const cv = document.createElement("canvas");
  cv.width = cv.height = 256;
  const ctx = cv.getContext("2d");
  ctx.fillStyle = "#b5522c";
  ctx.fillRect(0, 0, 256, 256);
  for (let r = 0; r < 12; r++) {
    const y = r * 22;
    for (let c = 0; c < 8; c++) {
      const x = c * 32 + (r % 2) * 16;
      ctx.fillStyle = (r + c) % 2 === 0 ? "#c86238" : "#9c4121";
      ctx.fillRect(x, y, 30, 19);
      ctx.strokeStyle = "rgba(40,12,4,0.45)";
      ctx.lineWidth = 2;
      ctx.strokeRect(x, y, 30, 19);
    }
  }
  const tex = new THREE.CanvasTexture(cv);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(4, 3);
  return tex;
}

function makePlasterTexture(baseHex, stainHex) {
  const cv = document.createElement("canvas");
  cv.width = cv.height = 256;
  const ctx = cv.getContext("2d");
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, 256, 256);
  for (let i = 0; i < 40; i++) {
    ctx.fillStyle = stainHex;
    ctx.globalAlpha = 0.08;
    ctx.fillRect((i * 53) % 240, (i * 37) % 240, 38, 26);
  }
  ctx.globalAlpha = 0.25;
  ctx.fillStyle = "#5c574d";
  ctx.fillRect(0, 226, 256, 30);
  ctx.globalAlpha = 1;
  const tex = new THREE.CanvasTexture(cv);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(2, 1);
  return tex;
}

function makeSkyDomeTexture() {
  const cv = document.createElement("canvas");
  cv.width = 512;
  cv.height = 256;
  const ctx = cv.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 0, 256);
  grad.addColorStop(0.0, "#2468b4");
  grad.addColorStop(0.36, "#58a2dc");
  grad.addColorStop(0.56, "#a8d4ee");
  grad.addColorStop(0.70, "#e6efe8");
  grad.addColorStop(1.0, "#8ba680");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 512, 256);
  // Nubes suaves soleadas
  for (let i = 0; i < 24; i++) {
    const cx = (i * 73) % 512;
    const cy = 48 + (i * 19) % 68;
    const rx = 28 + (i % 5) * 14;
    const g = ctx.createRadialGradient(cx, cy, 4, cx, cy, rx);
    g.addColorStop(0, "rgba(255,255,255,0.72)");
    g.addColorStop(0.6, "rgba(255,255,255,0.28)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, rx * 0.42, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  // Disco solar cálido
  const sun = ctx.createRadialGradient(380, 68, 3, 380, 68, 42);
  sun.addColorStop(0, "rgba(255,252,225,1)");
  sun.addColorStop(0.35, "rgba(255,240,180,0.65)");
  sun.addColorStop(1, "rgba(255,240,180,0)");
  ctx.fillStyle = sun;
  ctx.fillRect(330, 20, 100, 100);
  return new THREE.CanvasTexture(cv);
}

function makeWoodTexture(baseHex, darkHex) {
  const cv = document.createElement("canvas");
  cv.width = cv.height = 256;
  const ctx = cv.getContext("2d");
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, 256, 256);
  for (let i = 0; i < 16; i++) {
    ctx.fillStyle = i % 2 === 0 ? darkHex : baseHex;
    ctx.globalAlpha = 0.25;
    ctx.fillRect(0, i * 16, 256, 14);
    ctx.strokeStyle = "rgba(0,0,0,0.4)";
    ctx.beginPath();
    ctx.moveTo(0, i * 16);
    ctx.lineTo(256, i * 16);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  const tex = new THREE.CanvasTexture(cv);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(3, 3);
  return tex;
}

// ------------------------------------------------------------------ Carga real de .GLB desde Blender

async function loadGameGlbs(onProgress) {
  const modelos = gdd?.assets?.modelos_3d || {};
  const entries = Object.entries(modelos);
  const loader = new GLTFLoader();
  if (!entries.length) {
    onProgress(100);
    return;
  }
  let done = 0;
  for (const [id, info] of entries) {
    try {
      const buf = await fetchAuthBuffer(info.url);
      const gltf = await new Promise((resolve, reject) => {
        loader.parse(buf, "", resolve, reject);
      });
      gltf.scene.traverse((child) => {
        if (child.isMesh) {
          child.castShadow = true;
          child.receiveShadow = true;
        }
      });
      glbCache.set(id, gltf.scene);
    } catch {
      /* fallback procedural */
    }
    done++;
    onProgress(Math.round((done / entries.length) * 100));
  }
}

function cloneAssetOrFallback(id, targetHeight, fallbackColor = "#c8a050") {
  const tpl = glbCache.get(id);
  if (tpl) {
    const inst = tpl.clone(true);
    const box = new THREE.Box3().setFromObject(inst);
    const size = new THREE.Vector3();
    box.getSize(size);
    const curH = Math.max(0.1, size.y);
    const s = targetHeight / curH;
    inst.scale.setScalar(s);
    const box2 = new THREE.Box3().setFromObject(inst);
    inst.position.y -= box2.min.y;
    return inst;
  }
  const grp = new THREE.Group();
  const mat = new THREE.MeshStandardMaterial({ color: fallbackColor, roughness: 0.45, metalness: 0.25 });
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(targetHeight * 0.16, targetHeight * 0.45, 6, 12), mat);
  body.position.y = targetHeight * 0.45;
  body.castShadow = true;
  const head = new THREE.Mesh(new THREE.SphereGeometry(targetHeight * 0.12, 12, 12), mat);
  head.position.y = targetHeight * 0.85;
  head.castShadow = true;
  grp.add(body, head);
  return grp;
}

// ------------------------------------------------------------------ Construcción de Escenarios 3D

function addCollider(cx, cz, sx, sz, maxY = 4) {
  colliders.push({ minX: cx - sx / 2, maxX: cx + sx / 2, minZ: cz - sz / 2, maxZ: cz + sz / 2, maxY });
}

function addBoxMesh(w, h, d, x, y, z, mat, collide = true) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
  m.position.set(x, y, z);
  m.castShadow = true;
  m.receiveShadow = true;
  scene.add(m);
  if (collide) addCollider(x, z, w + 0.45, d + 0.45, y + h / 2);
  return m;
}

function buildBattleRoyaleWorld(pal) {
  // 1) Cúpula de cielo HDR con nubes y sol brillante
  const sky = new THREE.Mesh(
    new THREE.SphereGeometry(240, 28, 18),
    new THREE.MeshBasicMaterial({ map: makeSkyDomeTexture(), side: THREE.BackSide, fog: false })
  );
  scene.add(sky);

  // 2) Terreno 3D con colinas suaves Erangel + parches de nieve ártica
  const size = 180;
  const segs = 72;
  const tGeo = new THREE.PlaneGeometry(size, size, segs, segs);
  tGeo.rotateX(-Math.PI / 2);
  const posAttr = tGeo.attributes.position;
  const colors = new Float32Array(posAttr.count * 3);
  const cGrass = new THREE.Color("#5c8442");
  const cMeadow = new THREE.Color("#73974d");
  const cRoad = new THREE.Color("#8a8376");
  const cSnow = new THREE.Color("#dde9f2");
  const cRock = new THREE.Color("#6b6d72");
  const tmpC = new THREE.Color();

  for (let i = 0; i < posAttr.count; i++) {
    const vx = posAttr.getX(i);
    const vz = posAttr.getZ(i);
    const vy = terrainY(vx, vz);
    posAttr.setY(i, vy);

    const onRoadNS = Math.abs(vx) < 3.4 && Math.abs(vz) < 76;
    const onRoadEW = Math.abs(vz - 2) < 3.0 && Math.abs(vx) < 76;
    if (onRoadNS || onRoadEW) {
      tmpC.copy(cRoad);
    } else if (vy > 3.2 || (vz < -32 && Math.sin(vx * 0.08) > -0.25)) {
      tmpC.copy(cGrass).lerp(cSnow, Math.min(1, Math.max(0.35, (vy - 2.0) / 3.2)));
    } else if (vy > 2.2) {
      tmpC.copy(cGrass).lerp(cRock, 0.32);
    } else {
      const mix = 0.5 + 0.5 * Math.sin(vx * 0.14) * Math.cos(vz * 0.14);
      tmpC.copy(cGrass).lerp(cMeadow, mix);
    }
    colors[i * 3] = tmpC.r;
    colors[i * 3 + 1] = tmpC.g;
    colors[i * 3 + 2] = tmpC.b;
  }
  tGeo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  tGeo.computeVertexNormals();
  const terrain = new THREE.Mesh(
    tGeo,
    new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.92, metalness: 0.04 })
  );
  terrain.receiveShadow = true;
  scene.add(terrain);

  // 3) Aldea Táctica: 6 Casas Entrables con Escalera al Techo de Terracota (estilo Erangel f_6.jpg / f_1.jpg)
  const plasterA = new THREE.MeshStandardMaterial({ map: makePlasterTexture("#d6ccb8", "#b5a892"), roughness: 0.85 });
  const plasterB = new THREE.MeshStandardMaterial({ map: makePlasterTexture("#c6b8a2", "#9e8e78"), roughness: 0.86 });
  const roofTerracotta = new THREE.MeshStandardMaterial({ map: makeTerracottaTexture(), roughness: 0.68, metalness: 0.06 });
  const floorWood = new THREE.MeshStandardMaterial({ map: makeWoodTexture("#6e5238", "#4f3926"), roughness: 0.78 });
  const stoneWallMat = new THREE.MeshStandardMaterial({ map: makeStoneTexture("#848688", "#9ea2a6", 4, 2), roughness: 0.9 });
  const winGlassMat = new THREE.MeshStandardMaterial({ color: "#2b3e52", roughness: 0.2, metalness: 0.55 });
  const trimWood = new THREE.MeshStandardMaterial({ color: "#4e3422", roughness: 0.8 });

  const houses = [
    { x: -13.5, z: -8.0, w: 8.6, d: 6.8, mat: plasterA },
    { x: 14.5, z: -9.5, w: 8.8, d: 7.0, mat: plasterB },
    { x: -15.0, z: 12.0, w: 8.2, d: 6.4, mat: plasterB },
    { x: 15.0, z: 11.5, w: 8.4, d: 6.6, mat: plasterA },
    { x: -24.0, z: -26.0, w: 9.0, d: 7.0, mat: plasterA },
    { x: 25.0, z: -25.0, w: 8.6, d: 6.8, mat: plasterB },
  ];

  buildingsMap = [];
  for (const h of houses) {
    const gy = terrainY(h.x, h.z);
    buildingsMap.push({ x: h.x, z: h.z, w: h.w, d: h.d });
    const grp = new THREE.Group();
    grp.position.set(h.x, gy, h.z);

    // Piso interior + terraza 2do nivel (azotea transitable con teja terracota alrededor)
    const fl = new THREE.Mesh(new THREE.BoxGeometry(h.w, 0.25, h.d), floorWood);
    fl.position.y = 0.12;
    fl.receiveShadow = true;
    grp.add(fl);

    const wallH = 3.5;
    const wt = 0.35;
    // Muros laterales, trasero y frontal con puerta ancha abierta en el centro (para entrar!)
    const backW = new THREE.Mesh(new THREE.BoxGeometry(h.w, wallH, wt), h.mat);
    backW.position.set(0, wallH / 2, -h.d / 2);
    const leftW = new THREE.Mesh(new THREE.BoxGeometry(wt, wallH, h.d), h.mat);
    leftW.position.set(-h.w / 2, wallH / 2, 0);
    const rightW = new THREE.Mesh(new THREE.BoxGeometry(wt, wallH, h.d), h.mat);
    rightW.position.set(h.w / 2, wallH / 2, 0);
    const frontSegW = (h.w - 2.4) / 2;
    const frontL = new THREE.Mesh(new THREE.BoxGeometry(frontSegW, wallH, wt), h.mat);
    frontL.position.set(-h.w / 2 + frontSegW / 2, wallH / 2, h.d / 2);
    const frontR = new THREE.Mesh(new THREE.BoxGeometry(frontSegW, wallH, wt), h.mat);
    frontR.position.set(h.w / 2 - frontSegW / 2, wallH / 2, h.d / 2);
    const frontTop = new THREE.Mesh(new THREE.BoxGeometry(2.5, 1.0, wt), h.mat);
    frontTop.position.set(0, wallH - 0.5, h.d / 2);
    [backW, leftW, rightW, frontL, frontR, frontTop].forEach((m) => {
      m.castShadow = m.receiveShadow = true;
      grp.add(m);
    });

    // Ventanas exteriores con marco de madera
    for (const sx of [-1, 1]) {
      const win = new THREE.Mesh(new THREE.BoxGeometry(1.4, 1.2, 0.12), winGlassMat);
      win.position.set(sx * (h.w * 0.28), 2.0, h.d / 2 + 0.14);
      const frm = new THREE.Mesh(new THREE.BoxGeometry(1.56, 1.36, 0.08), trimWood);
      frm.position.set(sx * (h.w * 0.28), 2.0, h.d / 2 + 0.1);
      grp.add(frm, win);
    }

    // Losa transitable de techo + faldones inclinados de TEJA TERRACOTA (estilo f_6.jpg)
    const deck = new THREE.Mesh(new THREE.BoxGeometry(h.w + 0.6, 0.3, h.d + 0.6), roofTerracotta);
    deck.position.y = wallH + 0.15;
    deck.castShadow = deck.receiveShadow = true;
    grp.add(deck);

    // Pretil/borde de teja en los bordes para cubrirse como francotirador en el techo
    const parapL = new THREE.Mesh(new THREE.BoxGeometry(0.45, 0.72, h.d + 0.5), roofTerracotta);
    parapL.position.set(-h.w / 2 - 0.1, wallH + 0.66, 0);
    const parapR = new THREE.Mesh(new THREE.BoxGeometry(0.45, 0.72, h.d + 0.5), roofTerracotta);
    parapR.position.set(h.w / 2 + 0.1, wallH + 0.66, 0);
    const parapB = new THREE.Mesh(new THREE.BoxGeometry(h.w + 0.6, 0.72, 0.45), roofTerracotta);
    parapB.position.set(0, wallH + 0.66, -h.d / 2 - 0.1);
    const ridge = new THREE.Mesh(new THREE.CylinderGeometry(0.18, 0.18, h.w + 0.7, 6), roofTerracotta);
    ridge.rotation.z = Math.PI / 2;
    ridge.position.set(0, wallH + 1.05, -h.d / 2 - 0.1);
    grp.add(parapL, parapR, parapB, ridge);

    // Rampa / escalera lateral exterior de madera para subir caminando al techo terracota
    const stairW = 1.65;
    const stairX = h.w / 2 + stairW / 2 + 0.1;
    const rampLen = Math.hypot(h.d, wallH + 0.3);
    const rampAng = Math.atan2(wallH + 0.3, h.d);
    const ramp = new THREE.Mesh(new THREE.BoxGeometry(stairW, 0.24, rampLen), floorWood);
    ramp.position.set(stairX, (wallH + 0.3) / 2, 0);
    ramp.rotation.x = -rampAng;
    ramp.castShadow = ramp.receiveShadow = true;
    grp.add(ramp);
    scene.add(grp);

    // Colisionadores de paredes (dejando la puerta libre!) y superficies caminables
    addCollider(h.x, h.z - h.d / 2, h.w, 0.7, gy + wallH);
    addCollider(h.x - h.w / 2, h.z, 0.7, h.d, gy + wallH);
    addCollider(h.x + h.w / 2, h.z, 0.7, h.d, gy + wallH);
    addCollider(h.x - h.w / 2 + frontSegW / 2, h.z + h.d / 2, frontSegW, 0.7, gy + wallH);
    addCollider(h.x + h.w / 2 - frontSegW / 2, h.z + h.d / 2, frontSegW, 0.7, gy + wallH);

    // Superficie del techo terracota y rampa de subida
    walkableSurfaces.push({
      minX: h.x - h.w / 2 - 0.3, maxX: h.x + h.w / 2 + 0.3,
      minZ: h.z - h.d / 2 - 0.3, maxZ: h.z + h.d / 2 + 0.3,
      y: gy + wallH + 0.3,
    });
    walkableSurfaces.push({
      minX: h.x + h.w / 2, maxX: h.x + h.w / 2 + stairW + 0.4,
      minZ: h.z - h.d / 2 - 0.4, maxZ: h.z + h.d / 2 + 0.6,
      y: gy + wallH + 0.3,
      rampAxis: "z",
      rampStart: h.z + h.d / 2,
      rampEnd: h.z - h.d / 2,
      yStart: gy,
      yEnd: gy + wallH + 0.3,
    });
  }

  // 4) Muros bajos tácticos de piedra para cobertura y peek (Q/E)
  const wallsCover = [
    [-7.5, 2.0, 4.8, 1.25, 0.45],
    [7.8, 1.5, 4.8, 1.25, 0.45],
    [0.0, -13.5, 6.2, 1.3, 0.48],
    [-6.5, -21.0, 5.4, 1.25, 0.45],
    [8.0, 17.5, 5.2, 1.25, 0.45],
  ];
  for (const [wx, wz, ww, wh, wd] of wallsCover) {
    const gy = terrainY(wx, wz);
    addBoxMesh(ww, wh, wd, wx, gy + wh / 2, wz, stoneWallMat, true);
  }

  // 5) Vehículos decorativos estacionados (camioneta y buggy) para atmósfera PUBG
  const carColors = ["#3c6f9c", "#b8443c", "#d6a442"];
  const carPos = [[-6.0, -1.5, 0.15], [22.0, 3.0, -1.2], [-22.5, -14.0, 0.6]];
  carPos.forEach(([cx, cz, ry], idx) => {
    const gy = terrainY(cx, cz);
    const car = new THREE.Group();
    car.position.set(cx, gy, cz);
    car.rotation.y = ry;
    const bodyM = new THREE.MeshStandardMaterial({ color: carColors[idx % 3], roughness: 0.38, metalness: 0.45 });
    const tireM = new THREE.MeshStandardMaterial({ color: "#191c22", roughness: 0.85 });
    const ch = new THREE.Mesh(new THREE.BoxGeometry(1.9, 0.72, 4.2), bodyM);
    ch.position.y = 0.72;
    ch.castShadow = ch.receiveShadow = true;
    const cab = new THREE.Mesh(new THREE.BoxGeometry(1.72, 0.72, 2.1), winGlassMat);
    cab.position.set(0, 1.38, -0.1);
    cab.castShadow = true;
    car.add(ch, cab);
    for (const [wx, wz] of [[-0.95, 1.3], [0.95, 1.3], [-0.95, -1.3], [0.95, -1.3]]) {
      const w = new THREE.Mesh(new THREE.CylinderGeometry(0.38, 0.38, 0.28, 12), tireM);
      w.rotation.z = Math.PI / 2;
      w.position.set(wx, 0.38, wz);
      car.add(w);
    }
    scene.add(car);
    addCollider(cx, cz, 2.5, 4.4, gy + 1.8);
  });

  // 6) Bosque vibrante: pinos árticos con nieve + robles verdes + abedules dorados
  const trunkMat = new THREE.MeshStandardMaterial({ color: "#4e3422", roughness: 0.92 });
  const pineMat = new THREE.MeshStandardMaterial({ color: "#2c5b3e", roughness: 0.86 });
  const oakMat = new THREE.MeshStandardMaterial({ color: "#4f7e34", roughness: 0.84 });
  const autumnMat = new THREE.MeshStandardMaterial({ color: "#c98b32", roughness: 0.82 });
  const snowCapMat = new THREE.MeshStandardMaterial({ color: "#e8f2fa", roughness: 0.75 });
  const rockMat = new THREE.MeshStandardMaterial({ color: "#767b82", roughness: 0.92 });

  for (let i = 0; i < 42; i++) {
    const ang = i * 2.39996;
    const rad = 24 + (i % 7) * 9.5 + ((i * 7) % 5);
    const tx = Math.cos(ang) * rad;
    const tz = Math.sin(ang) * rad;
    if (Math.abs(tx) < 5.5 || Math.abs(tz - 2) < 5.0) continue;
    const gy = terrainY(tx, tz);
    const tgrp = new THREE.Group();
    tgrp.position.set(tx, gy, tz);
    const sc = 0.85 + (i % 4) * 0.22;
    const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.24 * sc, 0.38 * sc, 2.8 * sc, 7), trunkMat);
    trunk.position.y = 1.4 * sc;
    trunk.castShadow = true;
    tgrp.add(trunk);

    if (tz < -16) {
      // Pino ártico con nieve en la copa
      const c1 = new THREE.Mesh(new THREE.ConeGeometry(2.2 * sc, 4.2 * sc, 8), pineMat);
      c1.position.y = 4.0 * sc;
      const c2 = new THREE.Mesh(new THREE.ConeGeometry(1.5 * sc, 3.4 * sc, 8), snowCapMat);
      c2.position.y = 6.2 * sc;
      c1.castShadow = c2.castShadow = true;
      tgrp.add(c1, c2);
    } else {
      const fMat = i % 3 === 0 ? autumnMat : oakMat;
      const f1 = new THREE.Mesh(new THREE.DodecahedronGeometry(2.1 * sc, 1), fMat);
      f1.position.set(0, 4.3 * sc, 0);
      f1.scale.set(1.1, 0.92, 1.05);
      const f2 = new THREE.Mesh(new THREE.DodecahedronGeometry(1.4 * sc, 1), fMat);
      f2.position.set(0.8 * sc, 5.2 * sc, 0.4 * sc);
      f1.castShadow = f2.castShadow = true;
      tgrp.add(f1, f2);
    }
    scene.add(tgrp);
    addCollider(tx, tz, 1.0, 1.0, gy + 5);
  }

  for (let i = 0; i < 24; i++) {
    const ang = i * 1.9 + 0.5;
    const rad = 18 + (i % 6) * 11;
    const rx = Math.cos(ang) * rad;
    const rz = Math.sin(ang) * rad;
    if (Math.abs(rx) < 5.5 || Math.abs(rz - 2) < 5.0) continue;
    const gy = terrainY(rx, rz);
    const sz = 1.1 + (i % 4) * 0.55;
    const rock = new THREE.Mesh(new THREE.DodecahedronGeometry(sz, 0), rockMat);
    rock.position.set(rx, gy + sz * 0.45, rz);
    rock.scale.set(1.3, 0.78, 1.1);
    rock.rotation.set(i * 0.4, i * 0.9, 0);
    rock.castShadow = rock.receiveShadow = true;
    scene.add(rock);
    addCollider(rx, rz, sz * 1.9, sz * 1.7, gy + sz * 1.2);
  }

  // 7) Portal Dimensional Azul (monumento.glb de Blender + halo giratorio + haz de luz al cielo)
  monumentPos.set(22.0, terrainY(22.0, -18.0), -18.0);
  const portalGrp = new THREE.Group();
  portalGrp.position.copy(monumentPos);
  const mon = cloneAssetOrFallback("monumento", 4.6, "#20b4ff");
  portalGrp.add(mon);
  portalRing = new THREE.Mesh(
    new THREE.TorusGeometry(1.9, 0.14, 12, 36),
    new THREE.MeshStandardMaterial({ color: "#48ecff", emissive: "#14b8ff", emissiveIntensity: 3.4 })
  );
  portalRing.position.y = 2.4;
  const beam = new THREE.Mesh(
    new THREE.CylinderGeometry(0.45, 1.4, 48, 16, 1, true),
    new THREE.MeshBasicMaterial({ color: "#40d8ff", transparent: true, opacity: 0.16, side: THREE.DoubleSide, depthWrite: false })
  );
  beam.position.y = 24;
  const pLight = new THREE.PointLight("#38d4ff", 24, 24, 1.4);
  pLight.position.y = 2.6;
  portalGrp.add(portalRing, beam, pLight);
  scene.add(portalGrp);

  // 8) Caballo Espectral Montable (vehiculo.glb de Blender, visible cerca del jugador!)
  const hx = 6.2;
  const hz = 10.5;
  const hGrp = new THREE.Group();
  hGrp.position.set(hx, terrainY(hx, hz), hz);
  const hMesh = cloneAssetOrFallback("vehiculo", 1.85, "#4cf0ff");
  hGrp.add(hMesh);
  const hGlow = new THREE.PointLight("#46eeff", 10, 12, 1.6);
  hGlow.position.set(0, 1.4, 0);
  hGrp.add(hGlow);
  scene.add(hGrp);
  horse = {
    group: hGrp,
    pos: hGrp.position.clone(),
    yaw: -0.5,
    speed: 0,
    trailTimer: 0,
  };

  // 9) Muro cilíndrico translúcido de la Zona Azul que se cierra
  zoneState.center.set(0, 0, -6);
  zoneState.radius = 84;
  zoneState.targetRadius = 18;
  zoneState.phase = 1;
  zoneState.timer = 150;
  zoneState.wallMesh = new THREE.Mesh(
    new THREE.CylinderGeometry(1, 1, 56, 64, 1, true),
    new THREE.MeshBasicMaterial({ color: "#1d8dff", transparent: true, opacity: 0.22, side: THREE.DoubleSide, depthWrite: false })
  );
  zoneState.wallMesh.position.set(zoneState.center.x, 22, zoneState.center.z);
  zoneState.wallMesh.scale.set(zoneState.radius, 1, zoneState.radius);
  scene.add(zoneState.wallMesh);

  // 10) Dos Cajas de Botín iniciales humeantes en la aldea para saquear ya
  spawnLootCrate("Caja de Suministros Alfa", -4.2, 5.8, [
    { kind: "helmet", lv: 2, label: "Casco Militar (Niv. 2)", sub: "Protección craneal media" },
    { kind: "vest", lv: 2, label: "Chaleco Policial (Niv. 2)", sub: "-35% daño recibido" },
    { kind: "scope", idx: 2, label: "Mira 6x Táctica", sub: "Zoom óptico de largo alcance" },
    { kind: "medkit", qty: 2, label: "Botiquín x2", sub: "+65 salud instantánea" },
    { kind: "smoke", qty: 2, label: "Granada de Humo x2", sub: "Cobertura visual 3D" },
    { kind: "ammo", qty: 90, label: "Munición 7.62mm x90", sub: "Para ACE32 / UZI" },
  ]);
  spawnLootCrate("Caja Táctica del Tejado", 14.5, -9.5, [
    { kind: "helmet", lv: 3, label: "Casco Spetsnaz (Niv. 3)", sub: "Máxima protección" },
    { kind: "vest", lv: 3, label: "Chaleco Blindado (Niv. 3)", sub: "-50% daño recibido" },
    { kind: "bag", lv: 3, label: "Mochila Táctica (Niv. 3)", sub: "Capacidad máxima" },
    { kind: "drink", qty: 3, label: "Bebida Energética x3", sub: "Boost de velocidad y cura" },
    { kind: "frag", qty: 3, label: "Granada Frag x3", sub: "Explosivo de área" },
  ], true);

  playerState.pos.set(0, terrainY(0, 14.5), 14.5);
  playerState.yaw = 0;

  const enemySpawns = [];
  for (let i = 0; i < 18; i++) {
    const ang = (i / 18) * Math.PI * 2 + 0.25;
    const rad = 26 + (i % 3) * 18;
    const ex = Math.cos(ang) * rad;
    const ez = Math.sin(ang) * rad - 4;
    enemySpawns.push(new THREE.Vector3(ex, terrainY(ex, ez), ez));
  }

  return {
    relicPositions: [
      new THREE.Vector3(-13.5, terrainY(-13.5, -8.0) + 3.9, -8.0),
      new THREE.Vector3(21.0, terrainY(21.0, -15.0) + 0.3, -15.0),
      new THREE.Vector3(32.0, terrainY(32.0, 12.0) + 0.3, 12.0),
    ],
    enemySpawns,
    notePositions: [
      new THREE.Vector3(-2.4, terrainY(-2.4, 9.5) + 0.4, 9.5),
    ],
  };
}

function buildHorrorHallWorld(pal) {
  const floorTex = makeCheckerTexture("#23292f", "#14181d", 256, 4);
  const floorMat = new THREE.MeshStandardMaterial({ map: floorTex, roughness: 0.34, metalness: 0.15 });
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(56, 56), floorMat);
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  scene.add(floor);

  const wallTex = makeStoneTexture("#1c2128", "#2d3540", 8, 3);
  const wallMat = new THREE.MeshStandardMaterial({ map: wallTex, roughness: 0.78 });
  const woodMat = new THREE.MeshStandardMaterial({ map: makeWoodTexture("#2e1f16", "#1d130d"), roughness: 0.65 });
  const trimMat = new THREE.MeshStandardMaterial({ color: "#3d3328", roughness: 0.55, metalness: 0.2 });

  addBoxMesh(44, 12, 1.2, 0, 6, -22, wallMat);
  addBoxMesh(44, 12, 1.2, 0, 6, 22, wallMat);
  addBoxMesh(1.2, 12, 44, -22, 6, 0, wallMat);
  addBoxMesh(1.2, 12, 44, 22, 6, 0, wallMat);

  const ceil = new THREE.Mesh(new THREE.PlaneGeometry(46, 46), new THREE.MeshStandardMaterial({ color: "#0b0e13", roughness: 0.9 }));
  ceil.rotation.x = Math.PI / 2;
  ceil.position.y = 12;
  scene.add(ceil);

  const colGeo = new THREE.CylinderGeometry(0.55, 0.65, 11.6, 12);
  const colPositions = [
    [-9, -10], [9, -10], [-9, 0], [9, 0], [-9, 10], [9, 10],
    [-16, -14], [16, -14], [-16, 14], [16, 14],
  ];
  for (const [cx, cz] of colPositions) {
    const col = new THREE.Mesh(colGeo, wallMat);
    col.position.set(cx, 5.8, cz);
    col.castShadow = true;
    col.receiveShadow = true;
    scene.add(col);
    addCollider(cx, cz, 1.6, 1.6, 11);

    if (Math.abs(cx) === 9) {
      const lamp = new THREE.Mesh(
        new THREE.SphereGeometry(0.22, 10, 10),
        new THREE.MeshStandardMaterial({ color: pal.luz_calida || "#ffba75", emissive: pal.luz_calida || "#ff9f45", emissiveIntensity: 3.2 })
      );
      lamp.position.set(cx > 0 ? cx - 0.72 : cx + 0.72, 4.4, cz);
      scene.add(lamp);
      const pl = new THREE.PointLight(pal.luz_calida || "#ffba75", 14, 16, 1.6);
      pl.position.copy(lamp.position);
      scene.add(pl);
      flickerLights.push({ light: pl, base: 14, phase: Math.random() * 10 });
    }
  }

  addBoxMesh(18, 0.6, 5.5, 0, 3.6, -18.5, woodMat, false);
  addBoxMesh(18, 1.1, 0.28, 0, 4.4, -15.8, trimMat, false);
  addBoxMesh(0.8, 7, 12, -14.5, 3.5, -2, woodMat);
  addBoxMesh(0.8, 7, 12, 14.5, 3.5, -2, woodMat);
  addBoxMesh(8, 1.2, 2.2, 0, 0.6, 5.6, woodMat);

  monumentPos.set(0, 0, -5.5);
  const mon = cloneAssetOrFallback("monumento", 4.6, pal.acento || "#c9bfa8");
  mon.position.copy(monumentPos);
  scene.add(mon);
  addCollider(monumentPos.x, monumentPos.z, 2.6, 2.6, 4.5);

  const spotMon = new THREE.SpotLight("#ffe0b0", 28, 22, Math.PI / 5, 0.55, 1.4);
  spotMon.position.set(0, 10.5, 1.5);
  spotMon.target.position.set(0, 2.4, -5.5);
  spotMon.castShadow = true;
  scene.add(spotMon, spotMon.target);

  playerState.pos.set(0, 0, 15.5);
  playerState.yaw = 0;

  return {
    relicPositions: [
      new THREE.Vector3(-18.2, 0.2, -16.5),
      new THREE.Vector3(18.2, 0.2, -4.5),
      new THREE.Vector3(-17.8, 0.2, 15.8),
    ],
    enemySpawns: [
      new THREE.Vector3(-17.5, 0, -9.5),
      new THREE.Vector3(17.5, 0, -13.5),
      new THREE.Vector3(16.5, 0, 12.5),
      new THREE.Vector3(-13.5, 0, 14.0),
    ],
    notePositions: [
      new THREE.Vector3(0.4, 1.25, 5.6),
      new THREE.Vector3(17.2, 0.4, -17.5),
    ],
  };
}

function buildNordicRpgWorld(pal) {
  const groundTex = makeStoneTexture("#1c2620", "#2d3b32", 18, 18);
  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(96, 96),
    new THREE.MeshStandardMaterial({ map: groundTex, roughness: 0.92 })
  );
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  scene.add(ground);

  const roadMat = new THREE.MeshStandardMaterial({ map: makeStoneTexture("#2a3239", "#414b54", 4, 18), roughness: 0.85 });
  const roadNS = new THREE.Mesh(new THREE.PlaneGeometry(5.5, 64), roadMat);
  roadNS.rotation.x = -Math.PI / 2;
  roadNS.position.y = 0.02;
  roadNS.receiveShadow = true;
  scene.add(roadNS);
  const roadEW = new THREE.Mesh(new THREE.PlaneGeometry(54, 4.8), roadMat);
  roadEW.rotation.x = -Math.PI / 2;
  roadEW.position.set(0, 0.025, 2);
  roadEW.receiveShadow = true;
  scene.add(roadEW);

  const woodMat = new THREE.MeshStandardMaterial({ map: makeWoodTexture("#3d2d20", "#241910"), roughness: 0.82 });
  const stoneMat = new THREE.MeshStandardMaterial({ map: makeStoneTexture("#3c464f", "#56636e", 4, 2), roughness: 0.88 });
  const roofMat = new THREE.MeshStandardMaterial({ color: "#2b2a26", roughness: 0.95 });
  const winMat = new THREE.MeshStandardMaterial({ color: "#ffbf66", emissive: "#ff9b30", emissiveIntensity: 2.6 });

  const houses = [
    { x: -13.5, z: 7.5, rot: 0.22 },
    { x: 14.0, z: 7.2, rot: -0.25 },
    { x: -14.5, z: -9.5, rot: 0.1 },
    { x: 14.5, z: -10.5, rot: -0.14 },
  ];
  for (const h of houses) {
    const grp = new THREE.Group();
    grp.position.set(h.x, 0, h.z);
    grp.rotation.y = h.rot;
    const base = new THREE.Mesh(new THREE.BoxGeometry(7.2, 1.0, 5.8), stoneMat);
    base.position.y = 0.5;
    base.castShadow = base.receiveShadow = true;
    const walls = new THREE.Mesh(new THREE.BoxGeometry(6.8, 3.0, 5.4), woodMat);
    walls.position.y = 2.5;
    walls.castShadow = walls.receiveShadow = true;
    const roof = new THREE.Mesh(new THREE.ConeGeometry(5.6, 2.8, 4), roofMat);
    roof.position.y = 5.3;
    roof.rotation.y = Math.PI / 4;
    roof.scale.set(1.05, 1.0, 0.85);
    roof.castShadow = true;
    grp.add(base, walls, roof);

    for (const wx of [-1.7, 1.7]) {
      const win = new THREE.Mesh(new THREE.BoxGeometry(0.95, 0.95, 0.14), winMat);
      win.position.set(wx, 2.6, 2.74);
      grp.add(win);
    }
    const porchLight = new THREE.PointLight(pal.luz_calida || "#ffae52", 14, 15, 1.5);
    porchLight.position.set(0, 2.9, 3.8);
    grp.add(porchLight);
    flickerLights.push({ light: porchLight, base: 14, phase: Math.random() * 10 });
    scene.add(grp);
    addCollider(h.x, h.z, 7.6, 6.2, 6);
  }

  addBoxMesh(12, 1.1, 0.25, -9, 0.55, 15, woodMat);
  addBoxMesh(12, 1.1, 0.25, 9, 0.55, 15, woodMat);
  addBoxMesh(1.6, 6.5, 1.6, -4.5, 3.25, -24, stoneMat);
  addBoxMesh(1.6, 6.5, 1.6, 4.5, 3.25, -24, stoneMat);
  addBoxMesh(11.2, 1.5, 2.0, 0, 6.8, -24, stoneMat, false);

  const trunkMat = new THREE.MeshStandardMaterial({ color: "#362417", roughness: 0.9 });
  const leafMat = new THREE.MeshStandardMaterial({ color: "#1a3428", roughness: 0.88 });
  const trees = [
    [-22, 18], [-25, 2], [-24, -18], [-15, -24], [15, -25], [24, -16],
    [25, 4], [22, 19], [-8, -31], [8, -32], [28, -4], [-28, -5],
  ];
  for (const [tx, tz] of trees) {
    const tgrp = new THREE.Group();
    tgrp.position.set(tx, 0, tz);
    const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.45, 2.6, 8), trunkMat);
    trunk.position.y = 1.3;
    const c1 = new THREE.Mesh(new THREE.ConeGeometry(2.4, 4.5, 8), leafMat);
    c1.position.y = 4.2;
    const c2 = new THREE.Mesh(new THREE.ConeGeometry(1.7, 3.8, 8), leafMat);
    c2.position.y = 6.6;
    c1.castShadow = c2.castShadow = true;
    tgrp.add(trunk, c1, c2);
    scene.add(tgrp);
    addCollider(tx, tz, 1.2, 1.2, 7);
  }

  monumentPos.set(0, 0, -2.5);
  const mon = cloneAssetOrFallback("monumento", 4.4, pal.acento || "#d8a84e");
  mon.position.copy(monumentPos);
  scene.add(mon);
  addCollider(monumentPos.x, monumentPos.z, 2.5, 2.5, 4.5);

  const shrineLight = new THREE.PointLight(pal.brillo || "#68d8ff", 22, 22, 1.4);
  shrineLight.position.set(0, 3.5, -2.5);
  scene.add(shrineLight);
  flickerLights.push({ light: shrineLight, base: 22, phase: 2.1 });

  playerState.pos.set(0, 0, 14.0);
  playerState.yaw = 0;

  return {
    relicPositions: [
      new THREE.Vector3(0, 0.2, -29.5),
      new THREE.Vector3(21.5, 0.2, -2.0),
      new THREE.Vector3(-21.5, 0.2, -1.5),
    ],
    enemySpawns: [
      new THREE.Vector3(-3.5, 0, -26.5),
      new THREE.Vector3(4.5, 0, -27.5),
      new THREE.Vector3(19.5, 0, -14.5),
      new THREE.Vector3(-19.5, 0, -15.5),
    ],
    notePositions: [
      new THREE.Vector3(-2.6, 0.5, -1.5),
    ],
  };
}

function makeParticleTexture(clima) {
  const cv = document.createElement("canvas");
  cv.width = cv.height = 64;
  const ctx = cv.getContext("2d");
  if (clima === "lluvia") {
    const grd = ctx.createLinearGradient(32, 4, 32, 60);
    grd.addColorStop(0, "rgba(180,220,245,0)");
    grd.addColorStop(0.5, "rgba(180,220,245,0.85)");
    grd.addColorStop(1, "rgba(180,220,245,0)");
    ctx.fillStyle = grd;
    ctx.fillRect(29, 4, 6, 56);
  } else {
    const grd = ctx.createRadialGradient(32, 32, 2, 32, 32, 28);
    grd.addColorStop(0, "rgba(255,255,255,1)");
    grd.addColorStop(0.45, "rgba(255,255,255,0.55)");
    grd.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = grd;
    ctx.fillRect(0, 0, 64, 64);
  }
  return new THREE.CanvasTexture(cv);
}

function buildParticles(clima) {
  if (clima === "despejado") return;
  const count = isBR() ? 260 : clima === "lluvia" ? 650 : 420;
  const spread = isBR() ? 90 : 44;
  const geo = new THREE.BufferGeometry();
  const pos = new Float32Array(count * 3);
  particleVel = [];
  for (let i = 0; i < count; i++) {
    pos[i * 3] = (Math.random() - 0.5) * spread;
    pos[i * 3 + 1] = Math.random() * 18 + 1.0;
    pos[i * 3 + 2] = (Math.random() - 0.5) * spread;
    particleVel.push(
      clima === "lluvia" ? -16 - Math.random() * 5
      : clima === "brasas" ? 1.4 + Math.random() * 1.4
      : -1.1 - Math.random() * 0.7
    );
  }
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  const color = clima === "brasas" ? 0xff8838 : clima === "lluvia" ? 0x9ec4dc : 0xeef8ff;
  const mat = new THREE.PointsMaterial({
    color,
    map: makeParticleTexture(clima),
    size: clima === "lluvia" ? 0.42 : isBR() ? 0.24 : 0.28,
    transparent: true,
    depthWrite: false,
    opacity: clima === "lluvia" ? 0.36 : isBR() ? 0.48 : 0.68,
  });
  particles = new THREE.Points(geo, mat);
  scene.add(particles);
}

function spawnLootCrate(title, x, z, items, onRoof = false) {
  const gy = onRoof ? getFloorY(x, z, 10) : terrainY(x, z);
  const grp = new THREE.Group();
  grp.position.set(x, gy, z);
  const mesh = cloneAssetOrFallback("caja_botin", 0.58, "#524636");
  grp.add(mesh);

  // Columna de humo verde brillante (exacto como las cajas de botín de PUBG Mobile f_7.jpg)
  const smokePuffs = [];
  const sMat = new THREE.MeshBasicMaterial({ color: "#3ef08e", transparent: true, opacity: 0.46, depthWrite: false });
  for (let i = 0; i < 4; i++) {
    const puff = new THREE.Mesh(new THREE.SphereGeometry(0.18 + i * 0.08, 8, 8), sMat);
    puff.position.set(0, 0.65 + i * 0.62, 0);
    grp.add(puff);
    smokePuffs.push(puff);
  }
  scene.add(grp);
  lootCrates.push({
    id: "crate-" + (lootCrates.length + 1),
    title,
    group: grp,
    smokePuffs,
    pos: grp.position.clone(),
    items: items.map((it) => ({ ...it })),
    opened: false,
  });
}

function buildScene() {
  const wrap = $("jg-canvas-wrap");
  wrap.replaceChildren();
  colliders = [];
  walkableSurfaces = [];
  buildingsMap = [];
  enemies = [];
  npcs = [];
  relics = [];
  loreNotes = [];
  pickups = [];
  projectiles = [];
  throwables = [];
  smokeClouds = [];
  lootCrates = [];
  flickerLights = [];
  particles = null;
  horse = null;
  portalRing = null;
  killFeed = [];
  aceUnlocked = false;

  const pal = gdd.paleta || {};
  renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = isBR() ? 1.18 : 1.12;
  wrap.appendChild(renderer.domElement);

  scene = new THREE.Scene();
  scene.background = new THREE.Color(pal.fondo || (isBR() ? "#68a8dc" : "#0a0f14"));
  scene.fog = new THREE.FogExp2(
    pal.niebla || (isBR() ? "#b4d2e8" : "#0e1720"),
    isBR() ? 0.0046 : gdd.genero === "survival_horror" ? 0.044 : 0.025
  );

  camera = new THREE.PerspectiveCamera(64, window.innerWidth / window.innerHeight, 0.1, isBR() ? 290 : 140);

  if (isBR()) {
    const hemi = new THREE.HemisphereLight("#dff2ff", "#5b6d42", 1.18);
    scene.add(hemi);
    const sun = new THREE.DirectionalLight("#fff6df", 2.15);
    sun.position.set(55, 78, 42);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.camera.near = 5;
    sun.shadow.camera.far = 200;
    const d = 72;
    sun.shadow.camera.left = -d;
    sun.shadow.camera.right = d;
    sun.shadow.camera.top = d;
    sun.shadow.camera.bottom = -d;
    scene.add(sun);
  } else {
    const hemi = new THREE.HemisphereLight(pal.luz_ambiente || "#557490", "#111418", gdd.genero === "survival_horror" ? 0.65 : 0.95);
    scene.add(hemi);
    const moon = new THREE.DirectionalLight("#a8c8e8", gdd.genero === "survival_horror" ? 0.55 : 1.05);
    moon.position.set(16, 28, 14);
    moon.castShadow = true;
    moon.shadow.mapSize.set(1024, 1024);
    moon.shadow.camera.near = 2;
    moon.shadow.camera.far = 75;
    const d = 32;
    moon.shadow.camera.left = -d;
    moon.shadow.camera.right = d;
    moon.shadow.camera.top = d;
    moon.shadow.camera.bottom = -d;
    scene.add(moon);
  }

  let layout;
  if (isBR()) layout = buildBattleRoyaleWorld(pal);
  else if (gdd.genero === "survival_horror" || gdd.genero === "accion_scifi") layout = buildHorrorHallWorld(pal);
  else layout = buildNordicRpgWorld(pal);

  buildParticles(gdd.clima || "lluvia");

  // Protagonista 3D (Blender GLB)
  playerGroup = new THREE.Group();
  playerGroup.position.copy(playerState.pos);
  playerMesh = cloneAssetOrFallback("protagonista", 1.75, pal.protagonista || "#c8323b");
  playerGroup.add(playerMesh);

  // Arma principal 3D (Blender GLB ACE32 en Battle Royale o espada/pistola)
  if (isBR() && glbCache.has("arma_principal")) {
    weaponMesh = cloneAssetOrFallback("arma_principal", 0.34, "#1e2430");
    weaponMesh.position.set(0.32, 1.18, -0.34);
  } else if (gdd.genero === "rpg_fantasia" || gdd.genero === "aventura_3d") {
    weaponMesh = new THREE.Mesh(
      new THREE.BoxGeometry(0.06, 0.95, 0.11),
      new THREE.MeshStandardMaterial({ color: "#b8c6d4", metalness: 0.88, roughness: 0.22 })
    );
    weaponMesh.position.set(0.36, 1.08, -0.35);
    weaponMesh.rotation.x = -0.65;
  } else {
    weaponMesh = new THREE.Mesh(
      new THREE.BoxGeometry(0.08, 0.14, 0.56),
      new THREE.MeshStandardMaterial({ color: "#222834", metalness: 0.82, roughness: 0.28 })
    );
    weaponMesh.position.set(0.32, 1.24, -0.40);
  }
  playerGroup.add(weaponMesh);

  flashlight = new THREE.SpotLight("#fff3dc", isBR() ? 0 : gdd.genero === "survival_horror" ? 36 : 14, 28, Math.PI / 5.5, 0.45, 1.3);
  flashlight.position.set(0, 1.45, -0.2);
  flashlight.castShadow = !isBR();
  flashlight.visible = !isBR();
  const flTarget = new THREE.Object3D();
  flTarget.position.set(0, 1.2, -10);
  playerGroup.add(flashlight, flTarget);
  flashlight.target = flTarget;

  muzzleLight = new THREE.PointLight("#ffcf70", 0, 11);
  muzzleLight.position.set(0.32, 1.25, -0.75);
  playerGroup.add(muzzleLight);
  scene.add(playerGroup);

  // NPCs interactivos IA (o Escuadra Aliada en Battle Royale)
  const npcList = Array.isArray(gdd.npcs) ? gdd.npcs : [];
  npcList.forEach((npcData, idx) => {
    const grp = new THREE.Group();
    const posArr = Array.isArray(npcData.pos) && npcData.pos.length === 3 ? npcData.pos : [-3.8 + idx * 3.8, 0, 2.8];
    const nx = Number(posArr[0]) || 0;
    const nz = Number(posArr[2]) || 0;
    grp.position.set(nx, terrainY(nx, nz), nz);
    const mesh = cloneAssetOrFallback("npc", 1.72, "#20a8dc");
    grp.add(mesh);

    const orb = new THREE.Mesh(
      new THREE.OctahedronGeometry(0.14, 0),
      new THREE.MeshStandardMaterial({ color: "#58f0c8", emissive: "#38d8b0", emissiveIntensity: 3.0 })
    );
    orb.position.y = 2.12;
    grp.add(orb);
    scene.add(grp);
    npcs.push({ data: npcData, group: grp, orb, hp: 100, maxHp: 100, fireCd: 0.6 + idx * 0.3, allyMode: isBR() });
  });

  // Reliquias / Suministros (en todos los modos)
  const relList = Array.isArray(gdd.reliquias) ? gdd.reliquias : [];
  relList.slice(0, 3).forEach((rData, idx) => {
    const pos = layout.relicPositions[idx] || new THREE.Vector3(-8 + idx * 8, 0.2, -10);
    const grp = new THREE.Group();
    grp.position.copy(pos);
    const mesh = cloneAssetOrFallback("arma_reliquia", 0.9, pal.acento || "#e6b84c");
    grp.add(mesh);
    const glow = new THREE.PointLight(pal.brillo || "#5be0c8", 8, 9, 1.5);
    glow.position.y = 0.85;
    grp.add(glow);
    scene.add(grp);
    relics.push({ data: rData, group: grp, collected: false, pos: pos.clone() });
  });

  // Notas de lore
  const notes = Array.isArray(gdd.notas_lore) ? gdd.notas_lore : [];
  notes.forEach((nData, idx) => {
    const pos = layout.notePositions[idx] || new THREE.Vector3(2.2, 0.6, 5.2);
    const grp = new THREE.Group();
    grp.position.copy(pos);
    const page = new THREE.Mesh(
      new THREE.BoxGeometry(0.45, 0.05, 0.34),
      new THREE.MeshStandardMaterial({ color: "#f2e6c8", emissive: "#d8b468", emissiveIntensity: 0.7 })
    );
    grp.add(page);
    scene.add(grp);
    loreNotes.push({ data: nData, group: grp, pos: pos.clone() });
  });

  // Enemigos 3D (Blender GLB)
  const botNames = [
    "MekanTM08", "SombraMX", "ViperArtico", "TigreNorte", "LoboTactico", "Kobra99",
    "DeltaFrio", "HalconRojo", "FenixZero", "RayoAzul", "Cazador77", "NorteX",
    "Fantasma", "AceroPRO", "Valkirio", "BravoSix", "Centurion", "AguilaMX",
  ];
  const nEnem = isBR() ? Math.min(18, layout.enemySpawns.length) : Math.max(2, Math.min(6, Number(gdd.enemigo_cantidad) || 4));
  for (let i = 0; i < nEnem; i++) {
    const sp = layout.enemySpawns[i % layout.enemySpawns.length].clone();
    const grp = new THREE.Group();
    grp.position.copy(sp);
    const mesh = cloneAssetOrFallback("enemigo", isBR() ? 1.78 : 1.95, pal.peligro || "#a83232");
    grp.add(mesh);
    scene.add(grp);
    enemies.push({
      id: "e-" + i,
      name: isBR() ? botNames[i % botNames.length] : (gdd.enemigo_nombre || "Enemigo"),
      group: grp,
      hp: 100,
      maxHp: 100,
      speed: isBR() ? 3.8 : gdd.genero === "survival_horror" ? 2.55 : 3.25,
      attackCd: 0,
      fireCd: 1.0 + Math.random() * 1.4,
      hitFlash: 0,
      home: sp.clone(),
      dead: false,
      patrolAng: i * 1.7,
    });
  }

  // Botiquines en modos clásicos
  if (!isBR()) {
    const pickupCoords = [[-6.5, 9.0], [6.5, 9.0], [0, -14.5]];
    for (const [px, pz] of pickupCoords) {
      const grp = new THREE.Group();
      grp.position.set(px, 0.35, pz);
      const mat = new THREE.MeshStandardMaterial({ color: "#42d878", emissive: "#1f9c4e", emissiveIntensity: 1.8 });
      const box = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.34, 0.42), mat);
      grp.add(box);
      scene.add(grp);
      pickups.push({ kind: "heal", group: grp, pos: grp.position.clone(), taken: false });
    }
  }
}

// ------------------------------------------------------------------ HUD, Minimapa y Helpers UI

function showSubtitle(text, ms = 5500) {
  const el = $("jg-subtitle-bar");
  if (!el) return;
  el.textContent = text;
  el.hidden = false;
  clearTimeout(subtitleTimer);
  subtitleTimer = setTimeout(() => { el.hidden = true; }, ms);
}

function showToast(text, ms = 3200) {
  const el = $("jg-toast");
  if (!el) return;
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, ms);
}

function pushKillFeed(killer, victim, weaponLabel, isPlayerKill = false) {
  killFeed.unshift({ text: `${killer}  [${weaponLabel}]  ${victim}`, isPlayer: isPlayerKill, ts: performance.now() });
  if (killFeed.length > 4) killFeed.length = 4;
  const wrap = $("jg-killfeed");
  if (!wrap) return;
  wrap.hidden = !isBR();
  wrap.replaceChildren();
  for (const item of killFeed) {
    const div = document.createElement("div");
    div.className = "jg-kf-item" + (item.isPlayer ? " is-player" : "");
    div.textContent = item.text;
    wrap.appendChild(div);
  }
}

function drawMinimap() {
  const cv = $("jg-minimap");
  if (!cv || !isBR()) return;
  const ctx = cv.getContext("2d");
  const W = cv.width;
  const H = cv.height;
  const scale = W / 180;
  const toX = (wx) => W * 0.5 + wx * scale;
  const toY = (wz) => H * 0.5 + wz * scale;

  // Fondo terreno + nieve norte + caminos
  ctx.fillStyle = "#3f5d38";
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = "rgba(218, 236, 248, 0.42)";
  ctx.fillRect(0, 0, W, H * 0.34);

  ctx.strokeStyle = "#8a8579";
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(toX(0), 6);
  ctx.lineTo(toX(0), H - 6);
  ctx.moveTo(6, toY(2));
  ctx.lineTo(W - 6, toY(2));
  ctx.stroke();

  // Edificios
  ctx.fillStyle = "#c86a3a";
  for (const b of buildingsMap) {
    ctx.fillRect(toX(b.x - b.w / 2), toY(b.z - b.d / 2), Math.max(4, b.w * scale), Math.max(4, b.d * scale));
  }

  // Círculo blanco (Zona Segura destino) y círculo azul (Tormenta actual)
  ctx.strokeStyle = "rgba(255,255,255,0.85)";
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.arc(toX(zoneState.center.x), toY(zoneState.center.z), zoneState.targetRadius * scale, 0, Math.PI * 2);
  ctx.stroke();

  ctx.strokeStyle = "#26a8ff";
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  ctx.arc(toX(zoneState.center.x), toY(zoneState.center.z), zoneState.radius * scale, 0, Math.PI * 2);
  ctx.stroke();

  // Portal azul
  ctx.fillStyle = "#48f0ff";
  ctx.beginPath();
  ctx.arc(toX(monumentPos.x), toY(monumentPos.z), 3.6, 0, Math.PI * 2);
  ctx.fill();

  // Caballo espectral
  if (horse && !playerState.mounted) {
    ctx.fillStyle = "#9cf8ff";
    ctx.fillRect(toX(horse.pos.x) - 2.5, toY(horse.pos.z) - 2.5, 5, 5);
  }

  // Cajas de botín
  ctx.fillStyle = "#42f090";
  for (const c of lootCrates) {
    if (c.items.length > 0) {
      ctx.fillRect(toX(c.pos.x) - 2, toY(c.pos.z) - 2, 4, 4);
    }
  }

  // Enemigos cercanos (radar de disparos/pasos < 55m)
  ctx.fillStyle = "#ff4a56";
  for (const e of enemies) {
    if (e.dead) continue;
    if (e.group.position.distanceTo(playerState.pos) < 58) {
      ctx.beginPath();
      ctx.arc(toX(e.group.position.x), toY(e.group.position.z), 2.5, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // Aliados de escuadra
  ctx.fillStyle = "#62e8ff";
  for (const n of npcs) {
    ctx.beginPath();
    ctx.arc(toX(n.group.position.x), toY(n.group.position.z), 3.0, 0, Math.PI * 2);
    ctx.fill();
  }

  // Jugador (flecha dorada con orientación)
  const px = toX(playerState.pos.x);
  const py = toY(playerState.pos.z);
  ctx.save();
  ctx.translate(px, py);
  ctx.rotate(-playerState.yaw);
  ctx.fillStyle = "#ffd64f";
  ctx.beginPath();
  ctx.moveTo(0, -6);
  ctx.lineTo(4.2, 4.5);
  ctx.lineTo(0, 2);
  ctx.lineTo(-4.2, 4.5);
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

function updateSquadPanel() {
  const panel = $("jg-squad-panel");
  if (!panel || !isBR()) return;
  const members = [
    { name: gdd?.protagonista?.nombre || "Morlet", hp: playerState.hp, maxHp: playerState.maxHp },
    ...npcs.slice(0, 3).map((n) => ({ name: n.data.nombre, hp: n.hp, maxHp: n.maxHp })),
  ];
  panel.replaceChildren();
  members.forEach((m, idx) => {
    const row = document.createElement("div");
    row.className = "jg-squad-row";
    row.dataset.idx = String(idx);
    const top = document.createElement("div");
    top.className = "jg-squad-name";
    const num = document.createElement("span");
    num.className = "jg-squad-num";
    num.textContent = String(idx + 1);
    const nm = document.createElement("span");
    nm.textContent = m.name;
    top.append(num, nm);
    const trk = document.createElement("div");
    trk.className = "jg-squad-hp-track";
    const fill = document.createElement("div");
    fill.className = "jg-squad-hp-fill";
    fill.style.width = Math.max(0, Math.min(100, (m.hp / m.maxHp) * 100)) + "%";
    trk.appendChild(fill);
    row.append(top, trk);
    panel.appendChild(row);
  });
}

function updateHud() {
  const br = isBR();
  const isHorror = gdd.hud_estilo === "horror_re";
  $("jg-quest-box").hidden = br;
  $("jg-br-top-left").hidden = !br;
  $("jg-hud-br").hidden = !br;
  $("jg-hud-horror").hidden = br || !isHorror;
  $("jg-hud-rpg").hidden = br || isHorror;
  $("jg-killfeed").hidden = !br;

  const hpPct = Math.max(0, Math.min(100, (playerState.hp / playerState.maxHp) * 100));
  const mpPct = Math.max(0, Math.min(100, (playerState.mp / playerState.maxMp) * 100));
  const spPct = Math.max(0, Math.min(100, (playerState.sp / playerState.maxSp) * 100));

  if (br) {
    const aliveEnemies = enemies.filter((e) => !e.dead).length;
    const aliveAllies = npcs.filter((n) => n.hp > 0).length;
    $("jg-br-alive").textContent = String(1 + aliveEnemies + aliveAllies);
    $("jg-br-kills").textContent = String(playerState.kills);
    const distZ = Math.hypot(playerState.pos.x - zoneState.center.x, playerState.pos.z - zoneState.center.z);
    const fuera = distZ > zoneState.radius;
    $("jg-zone-timer").textContent = `Zona ${zoneState.phase} · ${Math.max(0, Math.ceil(zoneState.timer))}s`;
    const zdEl = $("jg-zone-dist");
    zdEl.textContent = fuera ? `¡Fuera ${Math.round(distZ - zoneState.radius)}m!` : "Zona Segura";
    zdEl.classList.toggle("is-danger", fuera);

    $("jg-gear-helmet").textContent = `🪖 Niv.${playerState.helmetLv}`;
    $("jg-gear-vest").textContent = `🦺 Niv.${playerState.vestLv}`;
    $("jg-gear-bag").textContent = `🎒 Niv.${playerState.bagLv}`;
    const stLbl = playerState.mounted
      ? "🐴 Montado"
      : playerState.stance === "prone"
        ? "Tumbado"
        : playerState.stance === "crouch"
          ? "Agachado"
          : playerState.autoRun
            ? "Auto-correr"
            : "De pie";
    $("jg-stance-chip").textContent = playerState.peek !== 0 ? `${stLbl} · Peek` : stLbl;

    $("jg-cnt-medkit").textContent = String(playerState.medkits);
    $("jg-cnt-drink").textContent = String(playerState.drinks);
    $("jg-cnt-frag").textContent = String(playerState.frags);
    $("jg-cnt-smoke").textContent = String(playerState.smokes);

    const sc = SCOPES[playerState.scopeIdx];
    const xb = xboxState.activeInput;
    $("jg-btn-scope").textContent = `🎯 ${sc.label} [${xb ? "LB" : "M"}]`;
    const nearHorse = horse && !playerState.mounted && playerState.pos.distanceTo(horse.pos) < 5.5;
    const mBtn = $("jg-btn-mount");
    mBtn.hidden = !(nearHorse || playerState.mounted);
    mBtn.textContent = playerState.mounted ? `🐴 Salir [${xb ? "X" : "F"}]` : `🐴 Montar [${xb ? "X" : "F"}]`;

    const spEl = $("jg-speedo");
    spEl.hidden = !playerState.mounted;
    if (playerState.mounted && horse) {
      $("jg-speedo-val").textContent = String(Math.round(Math.abs(horse.speed) * 4.5));
      const spTxt = spEl.querySelector("span");
      if (spTxt) spTxt.textContent = xb ? "km/h · Caballo Espectral [X] Salir · [LS] Turbo" : "km/h · Caballo Espectral [F] Salir";
    }

    const hpFill = $("jg-br-hp-fill");
    hpFill.style.width = hpPct + "%";
    hpFill.classList.toggle("is-low", hpPct < 35);
    $("jg-br-boost-fill").style.width = Math.max(0, Math.min(100, playerState.boost)) + "%";

    const w0 = playerState.weapons[0];
    const w1 = playerState.weapons[1];
    $("jg-slot-1").dataset.active = playerState.weaponIdx === 0 ? "1" : "0";
    $("jg-slot-2").dataset.active = playerState.weaponIdx === 1 ? "1" : "0";
    $("jg-slot-1-name").textContent = w0.name;
    $("jg-slot-1-ammo").textContent = `${w0.ammo} / ${w0.reserve}`;
    $("jg-slot-2-name").textContent = w1.name;
    $("jg-slot-2-ammo").textContent = `${w1.ammo} / ${w1.reserve}`;

    updateSquadPanel();
    drawMinimap();
  } else {
    const collected = relics.filter((r) => r.collected).length;
    $("jg-quest-count").textContent = collected >= relics.length
      ? "¡Reliquias listas! Regresa al monumento central [E]"
      : `${collected} / ${relics.length} reliquias · ${playerState.kills} derrotados`;
    if (isHorror) {
      const ecg = $("jg-ecg-card");
      const est = hpPct > 60 ? "bien" : hpPct > 28 ? "precaucion" : "peligro";
      ecg.dataset.estado = est;
      $("jg-ecg-label").textContent = est === "bien" ? "BIEN" : est === "precaucion" ? "PRECAUCIÓN" : "PELIGRO";
      $("jg-ecg-fill").style.width = hpPct + "%";
      $("jg-ammo-val").textContent = `${playerState.ammo} / ${playerState.reserveAmmo}`;
      $("jg-tool-hint").textContent = `[F] Linterna: ${playerState.flashlightOn ? "ON" : "OFF"} · [R] Recargar / Curar (${playerState.potions})`;
    } else {
      $("jg-fill-hp").style.width = hpPct + "%";
      $("jg-fill-mp").style.width = mpPct + "%";
      $("jg-fill-sp").style.width = spPct + "%";
    }
  }

  // Botón e indicador IA Jugadora + Insignia Xbox Series X
  const aiBtn = $("jg-btn-ai");
  if (aiBtn) {
    aiBtn.setAttribute("aria-pressed", String(aiState.enabled));
    aiBtn.textContent = xboxState.activeInput ? "🤖 IA [View]" : "🤖 IA Juega [B]";
  }
  updateXboxBadge();
  const aiSt = $("jg-ai-status");
  if (aiSt) {
    aiSt.hidden = !aiState.enabled;
    if (aiState.enabled) aiSt.textContent = "🤖 " + (aiState.reason || aiState.action);
  }

  // Visor óptico real
  const scopeEl = $("jg-scope-overlay");
  if (scopeEl) {
    const showScope = br && playerState.aiming && !playerState.mounted && !lootOpen && !dialogOpen;
    scopeEl.hidden = !showScope;
    if (showScope) {
      const sc = SCOPES[playerState.scopeIdx];
      scopeEl.dataset.scope = sc.id;
      $("jg-scope-zoom-tag").textContent = sc.tag;
    }
  }

  // Brújula dinámica (grados estilo PUBG / iconos Skyrim)
  const strip = $("jg-compass-strip");
  strip.replaceChildren();
  const cardinals = br
    ? [
      { label: "N", ang: 0 }, { label: "30", ang: Math.PI / 6 }, { label: "NE", ang: Math.PI * 0.25 },
      { label: "60", ang: Math.PI / 3 }, { label: "E", ang: Math.PI * 0.5 }, { label: "120", ang: Math.PI * 2 / 3 },
      { label: "SE", ang: Math.PI * 0.75 }, { label: "150", ang: Math.PI * 5 / 6 }, { label: "S", ang: Math.PI },
      { label: "210", ang: -Math.PI * 5 / 6 }, { label: "SO", ang: -Math.PI * 0.75 }, { label: "240", ang: -Math.PI * 2 / 3 },
      { label: "O", ang: -Math.PI * 0.5 }, { label: "300", ang: -Math.PI / 3 }, { label: "NO", ang: -Math.PI * 0.25 },
      { label: "330", ang: -Math.PI / 6 },
    ]
    : [
      { label: "N", ang: 0 }, { label: "NE", ang: Math.PI * 0.25 }, { label: "E", ang: Math.PI * 0.5 },
      { label: "SE", ang: Math.PI * 0.75 }, { label: "S", ang: Math.PI }, { label: "SO", ang: -Math.PI * 0.75 },
      { label: "O", ang: -Math.PI * 0.5 }, { label: "NO", ang: -Math.PI * 0.25 },
    ];
  const marks = cardinals.map((c) => ({ ...c, cls: "" }));
  if (br) {
    const pAng = Math.atan2(monumentPos.x - playerState.pos.x, -(monumentPos.z - playerState.pos.z));
    marks.push({ label: "✦", ang: pAng, cls: "is-npc" });
  } else {
    for (const r of relics) {
      if (r.collected) continue;
      const ang = Math.atan2(r.pos.x - playerState.pos.x, -(r.pos.z - playerState.pos.z));
      marks.push({ label: "◆", ang, cls: "is-quest" });
    }
    for (const n of npcs) {
      const ang = Math.atan2(n.group.position.x - playerState.pos.x, -(n.group.position.z - playerState.pos.z));
      marks.push({ label: "●", ang, cls: "is-npc" });
    }
  }
  const heading = -playerState.yaw;
  for (const m of marks) {
    let diff = m.ang - heading;
    while (diff > Math.PI) diff -= Math.PI * 2;
    while (diff < -Math.PI) diff += Math.PI * 2;
    if (Math.abs(diff) > 1.35) continue;
    const pct = 50 + (diff / 1.35) * 48;
    const span = document.createElement("span");
    span.className = "jg-compass-mark " + m.cls;
    span.textContent = m.label;
    span.style.left = pct.toFixed(1) + "%";
    strip.appendChild(span);
  }
}

// ------------------------------------------------------------------ Interacciones, Botín, Montura, Granadas y Combate

function findNearestInteractable() {
  const p = playerState.pos;
  if (isBR()) {
    if (horse && !playerState.mounted && p.distanceTo(horse.pos) < 4.2) {
      return { kind: "horse", key: "F", target: horse, label: "Montar Caballo Espectral" };
    }
    for (const c of lootCrates) {
      if (c.items.length > 0 && p.distanceTo(c.pos) < 3.4) {
        return { kind: "crate", key: "E / Tab", target: c, label: `Saquear · ${c.title}` };
      }
    }
    if (p.distanceTo(monumentPos) < 4.2) {
      return { kind: "portal", key: "E", target: null, label: "Cruzar Portal Azul → Zona Segura" };
    }
  }
  for (const n of npcs) {
    if (p.distanceTo(n.group.position) < 3.4) {
      return { kind: "npc", key: "E / A", target: n, label: `Hablar · ${n.data.nombre}` };
    }
  }
  for (const r of relics) {
    if (!r.collected && p.distanceTo(r.pos) < 2.8) {
      return { kind: "relic", key: "E / A", target: r, label: `Recoger · ${r.data.nombre}` };
    }
  }
  for (const l of loreNotes) {
    if (p.distanceTo(l.pos) < 2.8) {
      return { kind: "note", key: "E / A", target: l, label: `Leer · ${l.data.titulo}` };
    }
  }
  if (!isBR() && relics.every((r) => r.collected) && p.distanceTo(monumentPos) < 4.5) {
    return { kind: "monument", key: "E / A", target: null, label: "Activar Monumento Central (Finalizar)" };
  }
  return null;
}

function toggleMountHorse() {
  if (!isBR() || !horse) return;
  if (playerState.mounted) {
    playerState.mounted = false;
    playerState.pos.set(horse.pos.x + 1.6, getFloorY(horse.pos.x + 1.6, horse.pos.z, horse.pos.y), horse.pos.z);
    horse.speed = 0;
    showToast("🐴 Bajaste del Caballo Espectral");
    updateHud();
    return;
  }
  if (playerState.pos.distanceTo(horse.pos) < 5.5) {
    playerState.mounted = true;
    playerState.stance = "stand";
    playerState.aiming = false;
    playerState.pos.copy(horse.pos);
    horse.yaw = playerState.yaw;
    playSfx("portal");
    showToast("🐴 ¡Montaste el Caballo Espectral! [W+Shift] Galopar hasta 88 km/h · [F] Salir");
    updateHud();
  }
}

function applyLootItem(item) {
  if (item.kind === "helmet") playerState.helmetLv = Math.max(playerState.helmetLv, item.lv || 2);
  else if (item.kind === "vest") playerState.vestLv = Math.max(playerState.vestLv, item.lv || 2);
  else if (item.kind === "bag") playerState.bagLv = Math.max(playerState.bagLv, item.lv || 2);
  else if (item.kind === "scope") playerState.scopeIdx = Math.max(playerState.scopeIdx, item.idx || 2);
  else if (item.kind === "medkit") playerState.medkits += item.qty || 1;
  else if (item.kind === "drink") playerState.drinks += item.qty || 1;
  else if (item.kind === "frag") playerState.frags += item.qty || 1;
  else if (item.kind === "smoke") playerState.smokes += item.qty || 1;
  else if (item.kind === "ammo") {
    playerState.weapons[0].reserve += item.qty || 60;
    playerState.weapons[1].reserve += Math.round((item.qty || 60) * 0.6);
  }
}

function renderLootModal() {
  const grid = $("jg-loot-grid");
  if (!grid || !activeLootCrate) return;
  $("jg-loot-title").textContent = activeLootCrate.title;
  grid.replaceChildren();
  if (!activeLootCrate.items.length) {
    const empty = document.createElement("p");
    empty.textContent = "Esta caja ya fue saqueada por completo.";
    grid.appendChild(empty);
    return;
  }
  activeLootCrate.items.forEach((item, idx) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "jg-loot-item";
    const st = document.createElement("strong");
    st.textContent = item.label;
    const sm = document.createElement("small");
    sm.textContent = item.sub || "Clic para recoger";
    b.append(st, sm);
    b.addEventListener("click", () => {
      applyLootItem(item);
      activeLootCrate.items.splice(idx, 1);
      playSfx("pickup");
      showToast("🎒 Equipado: " + item.label);
      if (!activeLootCrate.items.length) {
        activeLootCrate.smokePuffs.forEach((p) => { p.visible = false; });
        closeLootModal();
      } else {
        renderLootModal();
      }
      updateHud();
    });
    grid.appendChild(b);
  });
}

function openLootModal(crate) {
  if (!crate) return;
  activeLootCrate = crate;
  lootOpen = true;
  if (document.pointerLockElement) document.exitPointerLock();
  renderLootModal();
  $("jg-loot-modal").hidden = false;
}

function closeLootModal() {
  lootOpen = false;
  activeLootCrate = null;
  $("jg-loot-modal").hidden = true;
}

function lootAllFromCrate(crate) {
  if (!crate || !crate.items.length) return;
  const count = crate.items.length;
  for (const it of crate.items) applyLootItem(it);
  crate.items = [];
  crate.opened = true;
  crate.smokePuffs.forEach((p) => { p.visible = false; });
  playSfx("pickup");
  showToast(`🎒 Saqueaste ${count} objetos de ${crate.title}`);
  if (lootOpen) closeLootModal();
  updateHud();
}

function useMedkit() {
  if (!isBR()) return performReloadOrHeal();
  if (playerState.medkits <= 0) { showToast("Sin botiquines disponibles"); return; }
  if (playerState.hp >= playerState.maxHp) { showToast("Salud al 100%"); return; }
  playerState.medkits--;
  playerState.hp = Math.min(playerState.maxHp, playerState.hp + 65);
  playSfx("pickup");
  xboxRumble(0.25, 0.12, 80);
  showToast(`✚ Botiquín aplicado (+65 salud · quedan ${playerState.medkits})`);
  updateHud();
}

function useEnergyDrink() {
  if (!isBR()) return;
  if (playerState.drinks <= 0) { showToast("Sin bebidas energéticas"); return; }
  playerState.drinks--;
  playerState.boost = Math.min(100, playerState.boost + 42);
  playSfx("pickup");
  xboxRumble(0.22, 0.10, 75);
  showToast(`⚡ Bebida Energética (+42 Boost · regeneración y velocidad)`);
  updateHud();
}

function throwGrenade(kind) {
  if (!isBR()) return;
  if (kind === "frag") {
    if (playerState.frags <= 0) { showToast("Sin granadas frag"); return; }
    playerState.frags--;
  } else {
    if (playerState.smokes <= 0) { showToast("Sin granadas de humo"); return; }
    playerState.smokes--;
  }
  const dir = new THREE.Vector3(
    -Math.sin(playerState.yaw) * Math.cos(playerState.pitch),
    -Math.sin(playerState.pitch) + 0.34,
    -Math.cos(playerState.yaw) * Math.cos(playerState.pitch)
  ).normalize();
  const origin = playerState.pos.clone().add(new THREE.Vector3(0, 1.5, 0)).addScaledVector(dir, 0.7);
  const mesh = new THREE.Mesh(
    new THREE.SphereGeometry(0.14, 10, 10),
    new THREE.MeshStandardMaterial({
      color: kind === "frag" ? "#3b5234" : "#cfd8e3",
      emissive: kind === "frag" ? "#ff5a20" : "#80e8ff",
      emissiveIntensity: 1.4,
    })
  );
  mesh.position.copy(origin);
  scene.add(mesh);
  throwables.push({ kind, mesh, vel: dir.multiplyScalar(kind === "smoke" ? 13 : 20), fuse: kind === "smoke" ? 1.15 : 1.7 });
  showToast(kind === "frag" ? "💣 ¡Granada Frag lanzada!" : "💨 ¡Granada de Humo lanzada!");
  updateHud();
}

function spawnSmokeCloud(pos) {
  const grp = new THREE.Group();
  grp.position.copy(pos);
  const mat = new THREE.MeshStandardMaterial({ color: "#dce8ee", roughness: 1.0, transparent: true, opacity: 0.78, depthWrite: false });
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2;
    const sp = new THREE.Mesh(new THREE.SphereGeometry(1.5 + (i % 3) * 0.45, 10, 10), mat);
    sp.position.set(Math.cos(a) * 1.4, 1.0 + (i % 3) * 0.75, Math.sin(a) * 1.4);
    grp.add(sp);
  }
  grp.scale.setScalar(0.25);
  scene.add(grp);
  smokeClouds.push({ group: grp, pos: pos.clone(), radius: 5.2, life: 14.0, maxLife: 14.0 });
  playSfx("smoke");
}

function isPlayerInSmoke() {
  for (const s of smokeClouds) {
    if (playerState.pos.distanceTo(s.pos) < s.radius) return true;
  }
  return false;
}

function triggerInteract() {
  const inter = findNearestInteractable();
  if (!inter) return;
  if (inter.kind === "horse") { toggleMountHorse(); return; }
  if (inter.kind === "crate") { openLootModal(inter.target); return; }
  if (inter.kind === "portal") {
    playSfx("portal");
    xboxRumble(0.55, 0.35, 190);
    const tx = zoneState.center.x + (Math.random() - 0.5) * 10;
    const tz = zoneState.center.z + (Math.random() - 0.5) * 10;
    playerState.pos.set(tx, getFloorY(tx, tz, 4), tz);
    if (playerState.mounted && horse) horse.pos.copy(playerState.pos);
    showToast("🌀 ¡Cruzaste el Portal Azul directo hacia la Zona Segura!");
    updateHud();
    return;
  }
  if (inter.kind === "npc") { openNpcDialog(inter.target); return; }
  if (inter.kind === "relic") {
    inter.target.collected = true;
    inter.target.group.visible = false;
    playSfx("pickup");
    xboxRumble(0.32, 0.18, 110);
    if (isBR()) {
      playerState.helmetLv = 3;
      playerState.vestLv = 3;
      playerState.scopeIdx = 2;
      playerState.medkits += 2;
      showToast(`✨ Suministro aéreo: ${inter.target.data.nombre}`);
    } else {
      showToast(`✨ Obtuviste: ${inter.target.data.nombre}`);
    }
    updateHud();
    return;
  }
  if (inter.kind === "note") {
    noteOpen = true;
    if (document.pointerLockElement) document.exitPointerLock();
    $("jg-note-title").textContent = inter.target.data.titulo || "Documento";
    $("jg-note-body").textContent = inter.target.data.texto || "";
    $("jg-note-modal").hidden = false;
    return;
  }
  if (inter.kind === "monument") finishGame(true);
}

function spawnProjectile(colorHex, speed, dmg, fromPos = null, fromDir = null, fromEnemy = false, ownerName = "") {
  const dir = fromDir
    ? fromDir.clone().normalize()
    : new THREE.Vector3(
      -Math.sin(playerState.yaw) * Math.cos(playerState.pitch),
      -Math.sin(playerState.pitch),
      -Math.cos(playerState.yaw) * Math.cos(playerState.pitch)
    ).normalize();
  const eyeH = playerState.stance === "prone" ? 0.55 : playerState.stance === "crouch" ? 1.05 : 1.45;
  const origin = fromPos
    ? fromPos.clone()
    : playerState.pos.clone().add(new THREE.Vector3(0, eyeH, 0)).addScaledVector(dir, 0.8);
  const mesh = new THREE.Mesh(
    new THREE.SphereGeometry(isBR() ? 0.065 : gdd.genero === "rpg_fantasia" ? 0.18 : 0.08, 8, 8),
    new THREE.MeshStandardMaterial({ color: colorHex, emissive: colorHex, emissiveIntensity: 5.5 })
  );
  mesh.position.copy(origin);
  if (!isBR()) {
    mesh.add(new THREE.PointLight(colorHex, 10, 9));
  }
  scene.add(mesh);
  projectiles.push({ mesh, vel: dir.multiplyScalar(speed), life: isBR() ? 1.85 : 1.6, dmg, fromEnemy, ownerName });
}

function selectWeapon(idx) {
  if (!isBR()) return;
  playerState.weaponIdx = idx === 1 ? 1 : 0;
  const w = playerState.weapons[playerState.weaponIdx];
  showToast(`🔫 Equipaste ${w.name} (${w.ammo}/${w.reserve})`);
  updateHud();
}

function cycleScope() {
  if (!isBR()) return;
  playerState.scopeIdx = (playerState.scopeIdx + 1) % SCOPES.length;
  showToast(`🎯 Mira equipada: ${SCOPES[playerState.scopeIdx].label} (${SCOPES[playerState.scopeIdx].tag})`);
  updateHud();
}

function performPrimaryAttack() {
  if (playerState.attackCd > 0 || playerState.mounted) return;
  if (isBR()) {
    const w = playerState.weapons[playerState.weaponIdx];
    if (w.ammo <= 0) {
      performReloadOrHeal();
      return;
    }
    w.ammo--;
    playerState.attackCd = w.cd;
    muzzleLight.intensity = 22;
    playSfx(w.id === "uzi" ? "uzi" : "shoot");
    xboxRumble(w.id === "uzi" ? 0.34 : 0.52, w.id === "uzi" ? 0.16 : 0.32, w.id === "uzi" ? 45 : 70);
    // Dispersión mínima si apuntas o estás agachado/tumbado
    const spread = playerState.aiming ? 0.004 : playerState.stance === "prone" ? 0.01 : 0.022;
    const dir = new THREE.Vector3(
      -Math.sin(playerState.yaw) * Math.cos(playerState.pitch) + (Math.random() - 0.5) * spread,
      -Math.sin(playerState.pitch) + (Math.random() - 0.5) * spread,
      -Math.cos(playerState.yaw) * Math.cos(playerState.pitch) + (Math.random() - 0.5) * spread
    );
    spawnProjectile(w.color, w.speed, w.dmg, null, dir, false, gdd?.protagonista?.nombre || "Morlet");
    updateHud();
    return;
  }

  const isShooter = gdd.genero === "survival_horror" || gdd.genero === "accion_scifi";
  if (isShooter) {
    if (playerState.ammo <= 0) {
      showToast("Sin munición en el cargador — pulsa [R / X] para recargar");
      return;
    }
    playerState.ammo--;
    playerState.attackCd = 0.28;
    muzzleLight.intensity = 22;
    playSfx("shoot");
    xboxRumble(0.48, 0.36, 95);
    spawnProjectile(gdd.genero === "accion_scifi" ? "#38e8ff" : "#ffcf68", 44, 38);
    updateHud();
  } else {
    if (playerState.sp < 12) return;
    playerState.sp = Math.max(0, playerState.sp - 14);
    playerState.attackCd = 0.38;
    playSfx("slash");
    xboxRumble(0.38, 0.28, 90);
    if (weaponMesh) weaponMesh.rotation.x = -1.7;
    const fwd = new THREE.Vector3(-Math.sin(playerState.yaw), 0, -Math.cos(playerState.yaw));
    for (const e of enemies) {
      if (e.dead) continue;
      const toE = e.group.position.clone().sub(playerState.pos);
      if (toE.length() < 3.4 && toE.normalize().dot(fwd) > 0.25) {
        damageEnemy(e, 36, gdd?.protagonista?.nombre || "Héroe", "Espada");
      }
    }
    updateHud();
  }
}

function performSecondaryTool() {
  if (isBR()) {
    toggleMountHorse();
    return;
  }
  if (gdd.genero === "survival_horror" || gdd.genero === "accion_scifi") {
    playerState.flashlightOn = !playerState.flashlightOn;
    if (flashlight) flashlight.visible = playerState.flashlightOn;
    showToast(playerState.flashlightOn ? "🔦 Linterna encendida" : "🔦 Linterna apagada");
    updateHud();
  } else {
    if (playerState.mp < 24 || playerState.attackCd > 0) {
      showToast("Necesitas más Magia para lanzar el hechizo");
      return;
    }
    playerState.mp = Math.max(0, playerState.mp - 25);
    playerState.attackCd = 0.45;
    playSfx("spell");
    spawnProjectile("#ff7a2e", 26, 48);
    updateHud();
  }
}

function performReloadOrHeal() {
  if (isBR()) {
    const w = playerState.weapons[playerState.weaponIdx];
    if (w.ammo < w.magSize && w.reserve > 0) {
      const need = Math.min(w.magSize - w.ammo, w.reserve);
      w.ammo += need;
      w.reserve -= need;
      playSfx("pickup");
      showToast(`🔄 ${w.name} recargado (${w.ammo} / ${w.reserve})`);
      updateHud();
      return;
    }
    useMedkit();
    return;
  }
  const isShooter = gdd.genero === "survival_horror" || gdd.genero === "accion_scifi";
  if (isShooter && playerState.ammo < 12 && playerState.reserveAmmo > 0) {
    const need = Math.min(12 - playerState.ammo, playerState.reserveAmmo);
    playerState.ammo += need;
    playerState.reserveAmmo -= need;
    playSfx("pickup");
    showToast(`🔄 Recargado (${playerState.ammo} / ${playerState.reserveAmmo})`);
    updateHud();
    return;
  }
  if (playerState.potions > 0 && playerState.hp < playerState.maxHp) {
    playerState.potions--;
    playerState.hp = Math.min(playerState.maxHp, playerState.hp + 45);
    playSfx("pickup");
    showToast(`💚 Curado (+45 salud · quedan ${playerState.potions})`);
    updateHud();
  }
}

function damagePlayer(rawDmg, fromZone = false) {
  const reduction = isBR() ? (playerState.vestLv === 3 ? 0.5 : playerState.vestLv === 2 ? 0.68 : 0.85) : (playerState.blocking ? 0.35 : 1.0);
  const dmg = fromZone ? rawDmg : Math.max(2, Math.round(rawDmg * reduction));
  playerState.hp = Math.max(0, playerState.hp - dmg);
  playerState.lastHitTime = performance.now() * 0.001;
  dmgFlashTimer = 0.28;
  const fl = $("jg-damage-flash");
  if (fl) {
    fl.classList.toggle("is-zone", fromZone);
    fl.hidden = false;
  }
  if (!fromZone) {
    playSfx("hurt");
    xboxRumble(0.65, 0.85, 190);
  } else {
    xboxRumble(0.28, 0.20, 120);
  }
  if (playerState.hp <= 0) finishGame(false);
}

function damageEnemy(e, dmg, killerName = "", weaponLbl = "ACE32") {
  if (e.dead) return;
  e.hp -= dmg;
  e.hitFlash = 0.18;
  if (killerName === (gdd?.protagonista?.nombre || "Morlet") || !killerName) playSfx("hit");
  const knock = e.group.position.clone().sub(playerState.pos).setY(0).normalize();
  e.group.position.addScaledVector(knock, 0.35);
  if (e.hp <= 0) {
    e.dead = true;
    e.group.rotation.x = Math.PI / 2;
    e.group.position.y = terrainY(e.group.position.x, e.group.position.z) + 0.22;
    const isPlayerKill = !killerName || killerName === (gdd?.protagonista?.nombre || "Morlet");
    if (isPlayerKill) {
      playerState.kills++;
      playerState.reserveAmmo += 12;
      if (isBR()) {
        pushKillFeed(gdd?.protagonista?.nombre || "Morlet", e.name, weaponLbl, true);
        if (playerState.kills >= 3 && !aceUnlocked) {
          aceUnlocked = true;
          aceBannerTimer = 5.5;
          $("jg-ace-banner").hidden = false;
          playSfx("victory");
        }
      } else {
        showToast(`⚔️ ${e.name} derrotado (+botín)`);
      }
    } else if (isBR()) {
      pushKillFeed(killerName, e.name, weaponLbl, false);
    }

    // En Battle Royale, cada enemigo derrotado deja una Caja de Botín con humo verde!
    if (isBR()) {
      spawnLootCrate(`Caja de ${e.name}`, e.group.position.x + 0.5, e.group.position.z + 0.5, [
        { kind: "helmet", lv: Math.random() > 0.5 ? 3 : 2, label: "Casco Militar (Niv. 2-3)", sub: "Protección avanzada" },
        { kind: "vest", lv: Math.random() > 0.5 ? 3 : 2, label: "Chaleco Blindado (Niv. 2-3)", sub: "Reduce daño recibido" },
        { kind: "medkit", qty: 1, label: "Botiquín de Primeros Auxilios", sub: "+65 salud" },
        { kind: "drink", qty: 1, label: "Bebida Energética", sub: "+42 Boost" },
        { kind: "smoke", qty: 1, label: "Granada de Humo", sub: "Cobertura 3D" },
        { kind: "ammo", qty: 60, label: "Munición táctica x60", sub: "ACE32 / UZI" },
      ]);
      if (enemies.every((en) => en.dead)) {
        finishGame(true);
      }
    }
    updateHud();
  }
}

// ------------------------------------------------------------------ Piloto Automático IA Jugadora Táctica (en vivo [B])

function toggleAiPlayer(force = null) {
  aiState.enabled = force !== null ? Boolean(force) : !aiState.enabled;
  aiState.reason = aiState.enabled ? "Analizando terreno y enemigos…" : "";
  if (!aiState.enabled) {
    playerState.aiming = false;
    playerState.autoRun = false;
  } else {
    showToast("🤖 IA Jugadora de Matick ACTIVADA — jugando tácticamente en vivo ([B] para tomar control)");
  }
  updateHud();
}

function stepAiPlayer(dt, tSec) {
  if (!aiState.enabled) return null;
  aiState.strafeTimer -= dt;
  if (aiState.strafeTimer <= 0) {
    aiState.strafeDir = Math.random() > 0.5 ? 1 : -1;
    aiState.strafeTimer = 1.2 + Math.random() * 1.4;
  }

  let moveX = 0;
  let moveZ = 0;
  let sprint = false;
  const aimAt = (targetPos, leadY = 1.1) => {
    const dx = targetPos.x - playerState.pos.x;
    const dz = targetPos.z - playerState.pos.z;
    const dy = (targetPos.y + leadY) - (playerState.pos.y + 1.4);
    const desiredYaw = Math.atan2(-dx, -dz);
    let diff = desiredYaw - playerState.yaw;
    while (diff > Math.PI) diff -= Math.PI * 2;
    while (diff < -Math.PI) diff += Math.PI * 2;
    playerState.yaw += Math.max(-dt * 4.5, Math.min(dt * 4.5, diff));
    const horiz = Math.max(0.5, Math.hypot(dx, dz));
    const desiredPitch = Math.max(-0.45, Math.min(0.45, -Math.atan2(dy, horiz)));
    playerState.pitch += (desiredPitch - playerState.pitch) * Math.min(1, dt * 6);
    return Math.abs(diff);
  };

  // Buscar enemigo vivo más cercano
  let nearEnemy = null;
  let nearEnemyDist = 999;
  for (const e of enemies) {
    if (e.dead) continue;
    const d = playerState.pos.distanceTo(e.group.position);
    if (d < nearEnemyDist) { nearEnemyDist = d; nearEnemy = e; }
  }

  if (isBR()) {
    const underFire = (tSec - playerState.lastHitTime) < 3.5;
    const distZone = Math.hypot(playerState.pos.x - zoneState.center.x, playerState.pos.z - zoneState.center.z);
    const fueraZona = distZone > zoneState.radius * 0.90;
    const w = playerState.weapons[playerState.weaponIdx];

    // 1) Supervivencia crítica: humo + agacharse + botiquín
    if (playerState.hp < 56) {
      if (underFire && !isPlayerInSmoke() && playerState.smokes > 0 && !playerState.mounted) {
        aiState.reason = "Lanzando humo y cubriéndome";
        playerState.stance = "crouch";
        playerState.aiming = false;
        throwGrenade("smoke");
        return { mx: 0, mz: 0, sprint: false };
      }
      if (playerState.medkits > 0) {
        aiState.reason = "Aplicando botiquín en cobertura";
        playerState.stance = "crouch";
        playerState.aiming = false;
        useMedkit();
        return { mx: 0, mz: 0, sprint: false };
      }
    }

    // 2) Rotación a Zona Segura (usar Caballo Espectral o Portal Azul si está lejos)
    if (fueraZona) {
      playerState.aiming = false;
      playerState.stance = "stand";
      if (!playerState.mounted && horse && playerState.pos.distanceTo(horse.pos) < 16 && distZone > 34) {
        aiState.reason = "Subiendo al Caballo Espectral";
        aimAt(horse.pos, 0.8);
        moveZ = -1;
        sprint = true;
        if (playerState.pos.distanceTo(horse.pos) < 4.5) toggleMountHorse();
        return { mx: moveX, mz: moveZ, sprint };
      }
      aiState.reason = playerState.mounted ? "Galopando a Zona Segura" : "Rotando a Zona Segura";
      aimAt(zoneState.center, 0);
      moveZ = -1;
      sprint = true;
      return { mx: 0, mz: moveZ, sprint };
    }

    // 3) Combate táctico con mira óptica + ráfagas + strafe + frag
    if (nearEnemy && nearEnemyDist < 65) {
      if (playerState.mounted && nearEnemyDist < 34) toggleMountHorse();
      if (w.ammo <= 0) {
        aiState.reason = "Recargando " + w.name;
        playerState.stance = "crouch";
        playerState.aiming = false;
        performReloadOrHeal();
        return { mx: aiState.strafeDir * 0.7, mz: 0.4, sprint: false };
      }
      if (nearEnemyDist < 18 && playerState.weaponIdx !== 1 && playerState.weapons[1].ammo > 0) {
        playerState.weaponIdx = 1;
      } else if (nearEnemyDist >= 22 && playerState.weaponIdx !== 0 && playerState.weapons[0].ammo > 0) {
        playerState.weaponIdx = 0;
      }
      if (nearEnemyDist > 34) playerState.scopeIdx = 2; // Mira 6x
      else if (nearEnemyDist > 16) playerState.scopeIdx = 1; // Holo
      else playerState.scopeIdx = 0; // Punto Rojo

      const yawErr = aimAt(nearEnemy.group.position, 1.15);
      playerState.aiming = nearEnemyDist > 14 && !playerState.mounted;
      playerState.stance = nearEnemyDist > 24 ? "crouch" : "stand";
      aiState.reason = `Combate ${SCOPES[playerState.scopeIdx].label} · ${nearEnemy.name} (${Math.round(nearEnemyDist)}m)`;

      if (playerState.frags > 0 && nearEnemyDist > 16 && nearEnemyDist < 28 && Math.random() < 0.008) {
        throwGrenade("frag");
      }
      if (yawErr < 0.16) performPrimaryAttack();
      moveX = aiState.strafeDir * 0.72;
      moveZ = nearEnemyDist > 28 ? -0.55 : nearEnemyDist < 10 ? 0.5 : 0;
      return { mx: moveX, mz: moveZ, sprint: false };
    }

    // 4) Bebida energética si Boost bajo
    if (playerState.boost < 50 && playerState.drinks > 0 && !playerState.mounted) {
      aiState.reason = "Tomando bebida energética";
      useEnergyDrink();
    }

    // 5) Saquear caja de botín cercana con mejoras
    const needLoot = playerState.helmetLv < 3 || playerState.vestLv < 3 || playerState.medkits < 2;
    if (needLoot) {
      let nearCrate = null;
      let crateDist = 30;
      for (const c of lootCrates) {
        if (!c.items.length) continue;
        const d = playerState.pos.distanceTo(c.pos);
        if (d < crateDist) { crateDist = d; nearCrate = c; }
      }
      if (nearCrate) {
        playerState.aiming = false;
        aiState.reason = `Saqueando ${nearCrate.title} (${Math.round(crateDist)}m)`;
        aimAt(nearCrate.pos, 0.4);
        if (crateDist < 3.2) {
          lootAllFromCrate(nearCrate);
          return { mx: 0, mz: 0, sprint: false };
        }
        return { mx: 0, mz: -1, sprint: true };
      }
    }

    // 6) Patrullar hacia el centro / buscar rivales
    playerState.aiming = false;
    playerState.stance = "stand";
    const patrolTgt = nearEnemy ? nearEnemy.group.position : zoneState.center;
    aiState.reason = nearEnemy ? `Flanqueando a ${nearEnemy.name}` : "Patrullando terreno alto";
    aimAt(patrolTgt, 0.8);
    return { mx: 0, mz: -1, sprint: true };
  }

  // IA Jugadora para RE2 / Skyrim / Sci-Fi / Aventura
  if (playerState.hp < 50 && playerState.potions > 0) {
    aiState.reason = "Curando salud";
    performReloadOrHeal();
  }
  if (nearEnemy && nearEnemyDist < 15) {
    const err = aimAt(nearEnemy.group.position, 1.0);
    aiState.reason = `Combatiendo ${nearEnemy.name} (${Math.round(nearEnemyDist)}m)`;
    if (err < 0.22) performPrimaryAttack();
    return { mx: aiState.strafeDir * 0.55, mz: nearEnemyDist > 5 ? -0.6 : 0.4, sprint: false };
  }
  const nextRelic = relics.find((r) => !r.collected);
  const goal = nextRelic ? nextRelic.pos : monumentPos;
  aiState.reason = nextRelic ? `Buscando ${nextRelic.data.nombre}` : "Activando Monumento Central";
  aimAt(goal, 0.5);
  if (playerState.pos.distanceTo(goal) < 3.0) triggerInteract();
  return { mx: 0, mz: -1, sprint: true };
}

// ------------------------------------------------------------------ Diálogo en vivo con NPC IA

function getLiveNpcGameState() {
  const wCur = isBR() ? playerState.weapons?.[playerState.weaponIdx] : null;
  const distZona = Math.max(0, Math.round(playerState.pos.distanceTo(zoneState.center) - zoneState.radius));
  const aliveCount = enemies.filter((e) => !e.dead).length + npcs.filter((n) => n.allyMode && n.hp > 0).length + 1;
  return {
    genero: gdd?.genero || "",
    hp: Math.round(playerState.hp),
    arma: wCur ? `${wCur.name} (${SCOPES[playerState.scopeIdx]?.tag || "1x"})` : (gdd?.genero === "survival_horror" ? "Pistola táctica" : "Espada / Magia"),
    kills: playerState.kills || 0,
    vivos: aliveCount,
    zona_txt: distZona > 0 ? `fuera por ${distZona} m` : "dentro de la zona segura",
    montado: Boolean(playerState.mounted),
    clima: gdd?.clima || "despejado",
  };
}

function appendNpcBubble(role, text) {
  const log = $("jg-npc-log");
  const div = document.createElement("div");
  div.className = "jg-npc-msg " + (role === "user" ? "is-user" : "is-npc");
  div.textContent = text;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}

function setNpcMotorBadge(motorLabel, iaReal) {
  const el = $("jg-npc-motor");
  if (!el) return;
  if (iaReal === true) {
    el.dataset.ia = "1";
    el.textContent = "🧠 " + (motorLabel || "Matick IA");
  } else if (iaReal === false) {
    el.dataset.ia = "0";
    el.textContent = "⚠ " + (motorLabel || "Sin IA activa");
  } else {
    el.removeAttribute("data-ia");
    el.textContent = motorLabel || "Conectando Matick IA…";
  }
}

async function generateSpontaneousNpcLine(npcObj, customPrompt = "") {
  if (!npcObj || activeNpc !== npcObj) return;
  const nid = npcObj.data.id;
  const hist = npcHistories.get(nid) || [];
  const log = $("jg-npc-log");
  const placeholder = appendNpcBubble("assistant", "⏳ Generando frase nueva con Matick Studio LM IA…");
  setNpcMotorBadge("⏳ Conectando Matick IA…", null);
  const refreshBtn = $("jg-npc-refresh");
  if (refreshBtn) refreshBtn.disabled = true;

  try {
    const res = await apiJson("/v1/juegos-studio/npc", {
      juego_id: GAME_ID,
      npc_id: nid,
      es_saludo: true,
      mensaje: customPrompt || "El jugador acaba de acercarse a ti en la partida. Dales un saludo o comentario completamente nuevo acorde al momento actual.",
      historial: hist.slice(-8),
      reliquias_halladas: relics.filter((r) => r.collected).length,
      reliquias_total: relics.length,
      estado_juego: getLiveNpcGameState(),
      con_voz: !muted,
    });
    const resp = (res.respuesta || "").trim() || (npcObj.data.saludo || "Hola, compa. ¿Listo para seguir?");
    placeholder.textContent = resp;
    hist.push({ role: "assistant", content: resp });
    npcHistories.set(nid, hist);
    setNpcMotorBadge(res.motor || "Matick IA", Boolean(res.ia_real));
    log.scrollTop = log.scrollHeight;
    if (res.audio_b64) {
      playVoiceBase64(res.audio_b64, res.audio_mime, `${npcObj.data.nombre}: ${resp}`);
    } else if (hist.length <= 1 && npcObj.data.url_saludo && !res.ia_real) {
      playVoiceUrl(npcObj.data.url_saludo, `${npcObj.data.nombre}: ${resp}`);
    } else {
      showSubtitle(`${npcObj.data.nombre}: ${resp}`, 5000);
    }
  } catch (err) {
    const fallbackSaludo = npcObj.data.saludo || "Mantente alerta, la zona se está cerrando.";
    placeholder.textContent = fallbackSaludo;
    hist.push({ role: "assistant", content: fallbackSaludo });
    npcHistories.set(nid, hist);
    setNpcMotorBadge("⚠ Sin conexión IA (" + (err.message || "error") + ")", false);
  } finally {
    if (refreshBtn) refreshBtn.disabled = false;
  }
}

function openNpcDialog(npcObj) {
  activeNpc = npcObj;
  dialogOpen = true;
  if (document.pointerLockElement) document.exitPointerLock();
  $("jg-npc-name").textContent = npcObj.data.nombre;
  $("jg-npc-role").textContent = npcObj.data.rol || "Personaje IA";
  const log = $("jg-npc-log");
  log.replaceChildren();
  const hist = npcHistories.get(npcObj.data.id) || [];
  for (const m of hist) appendNpcBubble(m.role, m.content);

  const choices = $("jg-npc-choices");
  choices.replaceChildren();
  for (const opt of (npcObj.data.opciones || [])) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "jg-npc-choice";
    b.textContent = opt;
    b.addEventListener("click", () => sendNpcMessage(opt));
    choices.appendChild(b);
  }
  $("jg-npc-dialog").hidden = false;
  $("jg-npc-input").focus();

  if (!hist.length) {
    generateSpontaneousNpcLine(npcObj);
  } else {
    setNpcMotorBadge("Matick IA lista · Pulsa ✨ para otra frase", null);
  }
}

function closeNpcDialog() {
  dialogOpen = false;
  activeNpc = null;
  $("jg-npc-dialog").hidden = true;
}

async function sendNpcMessage(texto) {
  if (!activeNpc || !texto.trim()) return;
  const npcObj = activeNpc;
  const clean = texto.trim();
  const nid = npcObj.data.id;
  const hist = npcHistories.get(nid) || [];
  hist.push({ role: "user", content: clean });
  appendNpcBubble("user", clean);
  $("jg-npc-input").value = "";
  $("jg-npc-send").disabled = true;
  setNpcMotorBadge("⏳ Pensando con Matick IA…", null);

  try {
    const res = await apiJson("/v1/juegos-studio/npc", {
      juego_id: GAME_ID,
      npc_id: nid,
      mensaje: clean,
      historial: hist.slice(-8),
      reliquias_halladas: relics.filter((r) => r.collected).length,
      reliquias_total: relics.length,
      estado_juego: getLiveNpcGameState(),
      con_voz: !muted,
    });
    const resp = res.respuesta || "Mmm, interesante…";
    hist.push({ role: "assistant", content: resp });
    npcHistories.set(nid, hist);
    playerState.npcChats++;
    setNpcMotorBadge(res.motor || "Matick IA", Boolean(res.ia_real));
    appendNpcBubble("assistant", resp);
    if (res.audio_b64) {
      playVoiceBase64(res.audio_b64, res.audio_mime, `${npcObj.data.nombre}: ${resp}`);
    } else {
      showSubtitle(`${npcObj.data.nombre}: ${resp}`, 5000);
    }
  } catch (err) {
    setNpcMotorBadge("⚠ Error de conexión IA", false);
    appendNpcBubble("assistant", "No te escuché bien por el ruido (" + err.message + ").");
  } finally {
    $("jg-npc-send").disabled = false;
  }
}

function startMicForNpc() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    showToast("Dictado por micrófono no disponible en este navegador; escribe tu respuesta.");
    return;
  }
  const rec = new SR();
  rec.lang = "es-MX";
  rec.interimResults = false;
  $("jg-live-voice-tag").hidden = false;
  rec.onresult = (ev) => {
    const txt = ev.results?.[0]?.[0]?.transcript || "";
    $("jg-live-voice-tag").hidden = true;
    if (txt) sendNpcMessage(txt);
  };
  rec.onerror = () => { $("jg-live-voice-tag").hidden = true; };
  rec.onend = () => { $("jg-live-voice-tag").hidden = true; };
  rec.start();
}

// ------------------------------------------------------------------ Física, Gamepad y Bucle 3D

function collidesAt(nx, nz, curY = 0) {
  const lim = isBR() ? 86.0 : (gdd.genero === "survival_horror" || gdd.genero === "accion_scifi" ? 20.6 : 44.0);
  if (Math.abs(nx) > lim || Math.abs(nz) > lim) return true;
  for (const c of colliders) {
    if (curY >= c.maxY - 0.15) continue;
    if (nx > c.minX && nx < c.maxX && nz > c.minZ && nz < c.maxZ) return true;
  }
  return false;
}

// ------------------------------------------------------------------ Control Xbox Series X (100% Nativo)

function getXboxGamepad() {
  if (virtualGamepad && virtualGamepad.connected) return virtualGamepad;
  const pads = navigator.getGamepads ? Array.from(navigator.getGamepads()).filter((p) => p && p.connected) : [];
  if (!pads.length) return null;
  const xbox = pads.find((p) => /xbox|xinput|045e|wireless controller/i.test(p.id || "")) || pads.find((p) => p.mapping === "standard");
  return xbox || pads[0];
}

function updateXboxBadge() {
  const el = $("jg-xbox-badge");
  if (!el) return;
  const gp = getXboxGamepad();
  const conn = Boolean(gp);
  xboxState.connected = conn;
  el.dataset.connected = conn ? "1" : "0";
  el.textContent = conn ? (xboxState.activeInput ? "🎮 Xbox Series X" : "🎮 Xbox Listo") : "🎮 Xbox";
  el.title = conn
    ? `Control conectado: ${gp.id || "Xbox Series X"} (palancas, gatillos LT/RT, D-Pad y vibración activos)`
    : "Conecta tu Control de Xbox Series X por USB-C o Bluetooth y pulsa cualquier botón";
}

function xboxRumble(weak = 0.4, strong = 0.25, durationMs = 90) {
  if (!xboxState.activeInput && !xboxState.connected) return;
  const gp = getXboxGamepad();
  if (!gp) return;
  xboxState.rumblesCount++;
  try {
    if (gp.vibrationActuator && typeof gp.vibrationActuator.playEffect === "function") {
      gp.vibrationActuator.playEffect("dual-rumble", {
        startDelay: 0,
        duration: Math.max(20, Math.min(600, durationMs)),
        weakMagnitude: Math.max(0, Math.min(1, weak)),
        strongMagnitude: Math.max(0, Math.min(1, strong)),
      }).catch?.(() => {});
    } else if (gp.hapticActuators?.[0]?.pulse) {
      gp.hapticActuators[0].pulse(Math.max(weak, strong), durationMs);
    }
  } catch { /* sin motor háptico */ }
}

function applyRadialDeadzone(x, y, dz = 0.14) {
  const mag = Math.hypot(x, y);
  if (mag < dz) return { x: 0, y: 0, mag: 0 };
  const norm = Math.min(1, (mag - dz) / (1 - dz));
  const curved = Math.pow(norm, 1.45);
  return { x: (x / mag) * curved, y: (y / mag) * curved, mag: curved };
}

function readTrigger(gp, btnIdx, altAxisIdx = -1) {
  const b = gp.buttons?.[btnIdx];
  if (b) {
    if (typeof b.value === "number" && b.value > 0.05) return b.value;
    if (b.pressed) return 1.0;
  }
  if (altAxisIdx >= 0 && typeof gp.axes?.[altAxisIdx] === "number") {
    const raw = (gp.axes[altAxisIdx] + 1) * 0.5;
    if (raw > 0.12) return raw;
  }
  return 0;
}

function snapshotGamepadButtons(gp) {
  const cur = new Array(18).fill(false);
  for (let i = 0; i < 18; i++) {
    const b = gp.buttons?.[i];
    cur[i] = Boolean(b && (b.pressed || (typeof b.value === "number" && b.value > 0.45)));
  }
  const justPressed = cur.map((v, i) => v && !xboxState.prevBtns[i]);
  const justReleased = cur.map((v, i) => !v && xboxState.prevBtns[i]);
  xboxState.prevBtns = cur;
  return { cur, justPressed, justReleased };
}

function applyXboxAimAssist(dt) {
  if (!xboxState.activeInput || !playerState.aiming || playerState.mounted) return;
  let best = null;
  let bestAng = 0.19; // ~11 grados alrededor del retículo
  const fwd = new THREE.Vector3(
    -Math.sin(playerState.yaw) * Math.cos(playerState.pitch),
    -Math.sin(playerState.pitch),
    -Math.cos(playerState.yaw) * Math.cos(playerState.pitch)
  ).normalize();
  const eye = playerState.pos.clone().add(new THREE.Vector3(0, 1.45, 0));
  for (const e of enemies) {
    if (e.dead) continue;
    const tgt = e.group.position.clone().add(new THREE.Vector3(0, 1.12, 0));
    const toE = tgt.sub(eye);
    const dist = toE.length();
    if (dist < 1.2 || dist > 68) continue;
    const ang = fwd.angleTo(toE.clone().normalize());
    if (ang < bestAng) {
      bestAng = ang;
      best = { dx: toE.x, dy: toE.y, dz: toE.z, dist };
    }
  }
  if (!best) return;
  const desiredYaw = Math.atan2(-best.dx, -best.dz);
  let diffY = desiredYaw - playerState.yaw;
  while (diffY > Math.PI) diffY -= Math.PI * 2;
  while (diffY < -Math.PI) diffY += Math.PI * 2;
  const horiz = Math.max(0.5, Math.hypot(best.dx, best.dz));
  const desiredPitch = Math.max(-0.55, Math.min(0.65, -Math.atan2(best.dy, horiz)));
  const pull = Math.min(1, dt * 2.6);
  playerState.yaw += diffY * pull;
  playerState.pitch += (desiredPitch - playerState.pitch) * pull;
}

function getActiveOverlayMenu() {
  if (!$("jg-title-screen").hidden) {
    return {
      key: "title",
      items: Array.from(document.querySelectorAll("#jg-title-screen .jg-title-actions button:not(:disabled)")),
    };
  }
  if (!$("jg-loading-screen").hidden) {
    const btn = $("jg-btn-entrar-ahora");
    return { key: "loading", items: btn && !btn.hidden ? [btn] : [] };
  }
  if (lootOpen) {
    return {
      key: "loot",
      items: Array.from(document.querySelectorAll("#jg-loot-grid .jg-loot-item")),
    };
  }
  if (dialogOpen) {
    const choices = Array.from(document.querySelectorAll("#jg-npc-choices .jg-npc-choice"));
    return { key: "npc", items: choices.length ? choices : [$("jg-npc-mic"), $("jg-npc-close")].filter(Boolean) };
  }
  if (noteOpen) {
    return { key: "note", items: [$("jg-note-close")].filter(Boolean) };
  }
  if (paused || gameEnded) {
    return {
      key: "end",
      items: Array.from(document.querySelectorAll("#jg-end-overlay .jg-end-actions button:not([hidden])")),
    };
  }
  return null;
}

function clearGamepadFocus() {
  for (const el of document.querySelectorAll(".jg-gp-focus")) el.classList.remove("jg-gp-focus");
}

function applyOverlayMenuFocus(menu) {
  clearGamepadFocus();
  if (!menu || !menu.items.length || !xboxState.connected) return;
  xboxState.menuIdx = ((xboxState.menuIdx % menu.items.length) + menu.items.length) % menu.items.length;
  const el = menu.items[xboxState.menuIdx];
  if (el) {
    el.classList.add("jg-gp-focus");
    el.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }
}

function pollGamepadMenus(dt) {
  const gp = getXboxGamepad();
  updateXboxBadge();
  if (!gp) {
    clearGamepadFocus();
    return;
  }
  const menu = getActiveOverlayMenu();
  if (!menu) return;
  if (menu.key !== xboxState.lastOverlayKey) {
    xboxState.lastOverlayKey = menu.key;
    xboxState.menuIdx = 0;
  }
  const { cur, justPressed } = snapshotGamepadButtons(gp);
  const ls = applyRadialDeadzone(gp.axes?.[0] || 0, gp.axes?.[1] || 0, 0.25);
  const anyBtn = cur.some(Boolean) || ls.mag > 0.2;
  if (anyBtn) xboxState.activeInput = true;

  if (xboxState.navCd > 0) xboxState.navCd -= dt;
  let delta = 0;
  if (justPressed[14] || justPressed[12] || justPressed[4]) delta = -1;
  else if (justPressed[15] || justPressed[13] || justPressed[5]) delta = 1;
  else if (xboxState.navCd <= 0 && ls.mag > 0.45) {
    delta = (Math.abs(ls.x) > Math.abs(ls.y) ? ls.x : ls.y) > 0 ? 1 : -1;
    xboxState.navCd = 0.22;
  }
  if (delta !== 0 && menu.items.length) {
    xboxState.menuIdx = (xboxState.menuIdx + delta + menu.items.length) % menu.items.length;
    xboxRumble(0.12, 0.05, 30);
  }
  applyOverlayMenuFocus(menu);

  // A (0): confirmar botón / elegir opción NPC / recoger objeto de botín
  if (justPressed[0]) {
    const target = menu.items[xboxState.menuIdx];
    if (target) {
      xboxRumble(0.22, 0.12, 45);
      target.click();
    }
    return;
  }
  // Start/Menu (9): iniciar / entrar / reanudar
  if (justPressed[9]) {
    if (menu.key === "loading" && menu.items[0]) menu.items[0].click();
    else if (menu.key === "title" && menu.items[0]) menu.items[0].click();
    else if (menu.key === "end" && !gameEnded) togglePause(false);
    return;
  }
  // X (2): Recoger todo en Caja de Botín
  if (justPressed[2] && menu.key === "loot") {
    lootAllFromCrate(activeLootCrate);
    xboxRumble(0.28, 0.16, 70);
    return;
  }
  // Y (3): Controles en título / Micrófono en diálogo NPC
  if (justPressed[3]) {
    if (menu.key === "title") $("jg-btn-controles-toggle")?.click();
    else if (menu.key === "npc") startMicForNpc();
    return;
  }
  // View (8): Controles en título / Cerrar caja botín
  if (justPressed[8]) {
    if (menu.key === "title") $("jg-btn-controles-toggle")?.click();
    else if (menu.key === "loot") closeLootModal();
    return;
  }
  // B (1): Cerrar modal / diálogo / reanudar pausa
  if (justPressed[1]) {
    if (menu.key === "loot") closeLootModal();
    else if (menu.key === "npc") closeNpcDialog();
    else if (menu.key === "note") { noteOpen = false; $("jg-note-modal").hidden = true; }
    else if (menu.key === "end" && !gameEnded) togglePause(false);
    else if (menu.key === "title" && !$("jg-controls-box").hidden) $("jg-controls-box").hidden = true;
  }
}

function pollGamepad(dt) {
  const gp = getXboxGamepad();
  updateXboxBadge();
  if (!gp) {
    if (xboxState.aimWasGamepad) {
      playerState.aiming = false;
      playerState.blocking = false;
      xboxState.aimWasGamepad = false;
    }
    return { mx: 0, mz: 0, sprint: false, peek: 0 };
  }
  xboxState.lastOverlayKey = "";
  clearGamepadFocus();

  const { cur, justPressed, justReleased } = snapshotGamepadButtons(gp);
  const ls = applyRadialDeadzone(gp.axes?.[0] || 0, gp.axes?.[1] || 0, 0.14);
  const rs = applyRadialDeadzone(gp.axes?.[2] || 0, gp.axes?.[3] || 0, 0.14);
  const ltVal = readTrigger(gp, 6, 4);
  const rtVal = readTrigger(gp, 7, 5);
  const lt = ltVal > 0.15;
  const rt = rtVal > 0.15;

  if (ls.mag > 0.05 || rs.mag > 0.05 || lt || rt || cur.some(Boolean)) {
    xboxState.activeInput = true;
  }

  // Cámara con Palanca Derecha (RS) — sensibilidad reducida al apuntar con mira 6x / Holo
  const scopeSens = (isBR() && lt && !playerState.mounted)
    ? (SCOPES[playerState.scopeIdx].id === "6x" ? 0.24 : SCOPES[playerState.scopeIdx].id === "holo" ? 0.48 : 0.62)
    : 1.0;
  playerState.yaw -= rs.x * dt * 2.65 * scopeSens;
  playerState.pitch = Math.max(-0.55, Math.min(0.65, playerState.pitch + rs.y * dt * 1.95 * scopeSens));

  // Gatillo Izquierdo (LT): Apuntar / Bloquear + Aim Assist suave
  if (lt || xboxState.aimWasGamepad) {
    playerState.aiming = lt;
    playerState.blocking = lt;
    xboxState.aimWasGamepad = lt;
  }
  if (lt) applyXboxAimAssist(dt);

  // Gatillo Derecho (RT): Disparar / Atacar (automático continuo en BR!)
  if (rt) performPrimaryAttack();

  // Click Palanca Izquierda (LS / L3 · botón 10): Sprint y doble clic = Auto-correr
  if (justPressed[10]) {
    const nowMs = performance.now();
    if (nowMs - xboxState.lsClickLast < 380) {
      playerState.autoRun = !playerState.autoRun;
      showToast(playerState.autoRun ? "🏃 Auto-correr activado (LS x2)" : "Auto-correr desactivado");
      xboxState.lsClickLast = 0;
    } else {
      xboxState.sprintToggled = !xboxState.sprintToggled;
      xboxState.lsClickLast = nowMs;
    }
  }
  if (ls.mag < 0.12 && !playerState.autoRun) xboxState.sprintToggled = false;
  if (ls.y > 0.5 && playerState.autoRun) playerState.autoRun = false;

  // Click Palanca Derecha (RS / R3 · botón 11): Cambiar cámara 3ª ↔ 1ª Persona (PPP)
  if (justPressed[11]) toggleCameraMode();

  // Menú / Start (botón 9): Pausa
  if (justPressed[9]) togglePause();

  // View / Ventanas (botón 8): Abrir Caja de Botín cercana O activar/desactivar IA Jugadora en vivo
  if (justPressed[8]) {
    const nearCrate = isBR() && lootCrates.find((c) => c.items.length > 0 && playerState.pos.distanceTo(c.pos) < 5.0);
    if (nearCrate) openLootModal(nearCrate);
    else toggleAiPlayer();
  }

  // Botón A (0): Saltar (y si hay NPC/Reliquia/Nota/Monumento en modos clásicos también interactúa)
  if (justPressed[0]) {
    const inter = findNearestInteractable();
    if (!isBR() && inter) {
      triggerInteract();
    } else if (playerState.onGround && !playerState.mounted) {
      if (playerState.stance !== "stand") {
        playerState.stance = "stand";
      } else {
        playerState.velY = 7.6;
        playerState.onGround = false;
      }
    }
  }

  // Botón B (1): toque = Agacharse / levantarse; mantener ≥ 0.36 s = Tumbarse cuerpo a tierra (como PUBG Xbox!)
  if (cur[1] && !playerState.mounted) {
    xboxState.bHoldTime += dt;
    if (xboxState.bHoldTime >= 0.36 && !xboxState.bProneDone) {
      xboxState.bProneDone = true;
      playerState.stance = playerState.stance === "prone" ? "stand" : "prone";
      xboxRumble(0.18, 0.10, 45);
    }
  }
  if (justReleased[1]) {
    if (!xboxState.bProneDone && !playerState.mounted) {
      playerState.stance = playerState.stance === "crouch" ? "stand" : "crouch";
    }
    xboxState.bHoldTime = 0;
    xboxState.bProneDone = false;
  }

  // Botón X (2): Interactuar (Saquear / Montar o bajar Caballo / Portal / Hablar / Reliquia) O Recargar
  if (justPressed[2]) {
    if (playerState.mounted) {
      toggleMountHorse();
    } else if (findNearestInteractable()) {
      triggerInteract();
    } else {
      performReloadOrHeal();
    }
  }

  // Botón Y (3): Cambiar arma ACE32 ↔ UZI en BR; Linterna / Hechizo de Fuego en otros modos
  if (justPressed[3]) {
    if (isBR()) selectWeapon(playerState.weaponIdx === 0 ? 1 : 0);
    else performSecondaryTool();
  }

  // LB (4) y RB (5):
  // - Manteniendo LT (apuntando) en BR: LB = Peek Izquierda, RB = Peek Derecha!
  // - Sin LT en BR: LB = Cambiar Mira (Punto Rojo / Holo / 6x); RB toque = Granada Frag, mantener = Granada Humo
  let gpPeek = 0;
  if (isBR() && lt && !playerState.mounted) {
    if (cur[4]) gpPeek = -1;
    else if (cur[5]) gpPeek = 1;
  } else {
    if (justPressed[4]) {
      if (isBR()) cycleScope();
    }
    if (isBR()) {
      if (cur[5]) {
        xboxState.rbHoldTime += dt;
        if (xboxState.rbHoldTime >= 0.35 && !xboxState.rbSmokeDone) {
          xboxState.rbSmokeDone = true;
          throwGrenade("smoke");
        }
      }
      if (justReleased[5]) {
        if (!xboxState.rbSmokeDone) throwGrenade("frag");
        xboxState.rbHoldTime = 0;
        xboxState.rbSmokeDone = false;
      }
    } else if (justPressed[5]) {
      performSecondaryTool();
    }
  }

  // Cruceta D-Pad (12 ↑, 13 ↓, 14 ←, 15 →): Consumibles, Granadas y Mira rápida
  if (justPressed[12]) useMedkit();
  if (justPressed[13]) {
    if (isBR()) useEnergyDrink();
    else performSecondaryTool();
  }
  if (justPressed[14]) {
    if (isBR()) throwGrenade("smoke");
    else toggleCameraMode();
  }
  if (justPressed[15]) {
    if (isBR()) {
      if (lt) cycleScope();
      else throwGrenade("frag");
    } else {
      performReloadOrHeal();
    }
  }

  const sprintHeld = cur[10] || xboxState.sprintToggled || (!isBR() && cur[4]);
  return { mx: ls.x, mz: ls.y, sprint: sprintHeld, peek: gpPeek };
}

function toggleCameraMode() {
  cameraFirstPerson = !cameraFirstPerson;
  if (playerMesh) playerMesh.visible = !cameraFirstPerson;
  $("jg-btn-cam").textContent = cameraFirstPerson ? "👁 1ªP" : "👁 PPP";
}

function togglePause(forceState = null) {
  if (!started || gameEnded) return;
  paused = forceState !== null ? forceState : !paused;
  if (paused && document.pointerLockElement) document.exitPointerLock();
  $("jg-end-kicker").textContent = "PAUSA";
  $("jg-end-title").textContent = gdd.titulo || "En pausa";
  $("jg-end-body").textContent = "Haz clic en Reanudar para volver al mundo 3D.";
  $("jg-end-primary").hidden = false;
  $("jg-end-primary").textContent = "Reanudar";
  $("jg-end-overlay").hidden = !paused;
}

function finishGame(won) {
  gameEnded = true;
  paused = true;
  aiState.enabled = false;
  if (document.pointerLockElement) document.exitPointerLock();
  const elapsed = Math.max(1, Math.round((performance.now() - playerState.startTime) / 1000));
  $("jg-end-kicker").textContent = won ? (isBR() ? "VICTORIA BATTLE ROYALE #1" : "MISIÓN COMPLETADA") : "HAS CAÍDO";
  $("jg-end-title").textContent = won
    ? (isBR() ? "¡Ganador, ganador, pollo para cenar! 🏆" : "¡Victoria en " + (gdd.titulo || "el mundo 3D") + "!")
    : "Fin de la partida";
  $("jg-end-body").textContent = won
    ? `Supervivencia: ${elapsed} s · Eliminaciones: ${playerState.kills} · Conversaciones IA: ${playerState.npcChats}.`
    : `Eliminado tras ${elapsed} s · Eliminaciones logradas: ${playerState.kills}. ¡Inténtalo de nuevo o activa la IA [B]!`;
  $("jg-end-primary").hidden = true;
  $("jg-end-overlay").hidden = false;
  if (won) playSfx("victory");
}

let lastFrame = performance.now();
let fpsAcc = 0;
let fpsFrames = 0;

function animate(now) {
  requestAnimationFrame(animate);
  const dt = Math.min(0.05, (now - lastFrame) / 1000);
  lastFrame = now;

  fpsAcc += dt;
  fpsFrames++;
  if (fpsAcc >= 0.5) {
    $("jg-fps-chip").textContent = Math.round(fpsFrames / fpsAcc) + " FPS";
    fpsAcc = 0;
    fpsFrames = 0;
  }

  if (!renderer || !scene || !camera) return;

  const tSec = now * 0.001;
  for (const fl of flickerLights) {
    fl.light.intensity = fl.base + Math.sin(tSec * 7.5 + fl.phase) * 1.6 + Math.sin(tSec * 13.0 + fl.phase) * 0.8;
  }
  if (portalRing) {
    portalRing.rotation.z += dt * 1.6;
    portalRing.rotation.y = Math.sin(tSec * 1.2) * 0.25;
  }
  for (const r of relics) {
    if (!r.collected) {
      r.group.rotation.y += dt * 1.4;
      r.group.position.y = r.pos.y + Math.sin(tSec * 2.6) * 0.14;
    }
  }
  for (const c of lootCrates) {
    if (c.items.length > 0) {
      c.smokePuffs.forEach((pf, i) => {
        pf.position.y = 0.65 + ((tSec * 0.9 + i * 0.65) % 2.6);
        pf.scale.setScalar(0.8 + (pf.position.y / 3.2) * 0.7);
      });
    }
  }
  if (particles) {
    const arr = particles.geometry.attributes.position.array;
    const isEmbers = gdd.clima === "brasas";
    for (let i = 0; i < particleVel.length; i++) {
      arr[i * 3 + 1] += particleVel[i] * dt;
      if (!isEmbers && arr[i * 3 + 1] < 0.1) arr[i * 3 + 1] = isBR() ? 22 : 16;
      if (isEmbers && arr[i * 3 + 1] > 14) arr[i * 3 + 1] = 0.2;
    }
    particles.geometry.attributes.position.needsUpdate = true;
  }

  if (!started || paused || dialogOpen || noteOpen || lootOpen || gameEnded) {
    pollGamepadMenus(dt);
    if (!started) {
      const rCam = isBR() ? 28 : 14;
      const yCam = isBR() ? 11.5 : 6.2;
      camera.position.set(Math.sin(tSec * 0.16) * rCam, yCam, Math.cos(tSec * 0.16) * rCam);
      camera.lookAt(isBR() ? 0 : monumentPos.x, isBR() ? 2.5 : 2.2, isBR() ? -4 : monumentPos.z);
    }
    renderer.render(scene, camera);
    return;
  }

  // Temporizadores visuales
  if (aceBannerTimer > 0) {
    aceBannerTimer -= dt;
    if (aceBannerTimer <= 0) $("jg-ace-banner").hidden = true;
  }
  if (dmgFlashTimer > 0) {
    dmgFlashTimer -= dt;
    if (dmgFlashTimer <= 0) $("jg-damage-flash").hidden = true;
  }

  // Cooldowns y regeneración
  if (playerState.attackCd > 0) playerState.attackCd = Math.max(0, playerState.attackCd - dt);
  if (muzzleLight && muzzleLight.intensity > 0) muzzleLight.intensity = Math.max(0, muzzleLight.intensity - dt * 140);
  if (weaponMesh && (gdd.genero === "rpg_fantasia" || gdd.genero === "aventura_3d")) {
    weaponMesh.rotation.x += (-0.65 - weaponMesh.rotation.x) * Math.min(1, dt * 10);
  }
  playerState.mp = Math.min(playerState.maxMp, playerState.mp + dt * 5.5);
  if (isBR() && playerState.boost > 0) {
    playerState.boost = Math.max(0, playerState.boost - dt * 1.1);
    if (playerState.hp < playerState.maxHp) {
      playerState.hp = Math.min(playerState.maxHp, playerState.hp + dt * 2.2);
    }
  }
  if (mouseFireHeld && isBR() && !aiState.enabled) {
    performPrimaryAttack();
  }

  // Zona Azul que se cierra progresivamente
  if (isBR() && zoneState.wallMesh) {
    zoneState.timer = Math.max(0, zoneState.timer - dt);
    if (zoneState.radius > zoneState.targetRadius) {
      zoneState.radius = Math.max(zoneState.targetRadius, zoneState.radius - dt * 0.34);
      zoneState.wallMesh.scale.set(zoneState.radius, 1, zoneState.radius);
    } else if (zoneState.phase < 4) {
      zoneState.phase++;
      zoneState.targetRadius = Math.max(8, zoneState.targetRadius - 6);
      zoneState.timer = 75;
      showToast(`🔵 ¡Zona Segura Fase ${zoneState.phase} reduciéndose!`);
    }
    const dz = Math.hypot(playerState.pos.x - zoneState.center.x, playerState.pos.z - zoneState.center.z);
    if (dz > zoneState.radius) {
      zoneState.dmgTick += dt;
      if (zoneState.dmgTick >= 1.0) {
        zoneState.dmgTick = 0;
        damagePlayer(3 + zoneState.phase, true);
      }
    }
  }

  // Movimiento (IA Jugadora en vivo O Teclado + Control Xbox Series X)
  const aiMove = stepAiPlayer(dt, tSec);
  const gpMove = pollGamepad(dt);
  if (aiMove && (Math.hypot(gpMove.mx, gpMove.mz) > 0.35)) {
    // Si mueves las palancas del Xbox mientras está la IA, retomas el control suavemente o puedes apagar con View
  }
  let moveX = aiMove ? aiMove.mx : gpMove.mx;
  let moveZ = aiMove ? aiMove.mz : gpMove.mz;
  if (!aiMove) {
    if (keys.has("KeyW") || keys.has("ArrowUp") || playerState.autoRun) moveZ -= 1;
    if (keys.has("KeyS") || keys.has("ArrowDown")) moveZ += 1;
    if (keys.has("KeyA") || keys.has("ArrowLeft")) moveX -= 1;
    if (keys.has("KeyD") || keys.has("ArrowRight")) moveX += 1;
  }

  // Peek Q / E (PC) o LT + LB / RB (Xbox Series X)
  if (!aiMove && isBR() && !playerState.mounted) {
    const kbPeek = keys.has("KeyQ") ? -1 : keys.has("KeyE") && !findNearestInteractable() ? 1 : 0;
    playerState.peek = gpMove.peek || kbPeek;
  }

  const isMoving = Math.hypot(moveX, moveZ) > 0.08;
  const boostMult = isBR() && playerState.boost > 30 ? 1.12 : 1.0;
  const sprinting = (aiMove ? aiMove.sprint : (keys.has("ShiftLeft") || keys.has("ShiftRight") || gpMove.sprint || playerState.autoRun))
    && isMoving && (isBR() || playerState.sp > 5);
  if (!isBR()) {
    if (sprinting) playerState.sp = Math.max(0, playerState.sp - dt * 20);
    else playerState.sp = Math.min(playerState.maxSp, playerState.sp + dt * 14);
  }

  let baseSpeed = sprinting ? 8.6 : playerState.aiming ? 3.2 : 5.6;
  if (playerState.stance === "crouch") baseSpeed *= 0.62;
  if (playerState.stance === "prone") baseSpeed *= 0.36;
  if (playerState.mounted && horse) {
    const targetSpd = isMoving ? (sprinting ? 19.6 : 12.8) : 0;
    horse.speed += (targetSpd - horse.speed) * Math.min(1, dt * 4.5);
    baseSpeed = horse.speed;
  }
  const speed = baseSpeed * boostMult * dt;

  if (isMoving || (playerState.mounted && horse && horse.speed > 0.3)) {
    const len = Math.hypot(moveX, moveZ) || 1;
    const nxIn = moveX / len;
    const nzIn = moveZ / len;
    const sinY = Math.sin(playerState.yaw);
    const cosY = Math.cos(playerState.yaw);
    const dx = (nxIn * cosY + nzIn * sinY) * speed;
    const dz = (-nxIn * sinY + nzIn * cosY) * speed;
    if (!collidesAt(playerState.pos.x + dx, playerState.pos.z, playerState.pos.y)) playerState.pos.x += dx;
    if (!collidesAt(playerState.pos.x, playerState.pos.z + dz, playerState.pos.y)) playerState.pos.z += dz;

    playerState.bobPhase += dt * (playerState.mounted ? 16 : sprinting ? 12 : 8);
    playerState.stepTimer -= dt;
    if (playerState.stepTimer <= 0) {
      playSfx("step");
      playerState.stepTimer = playerState.mounted ? 0.22 : sprinting ? 0.30 : 0.44;
    }
  }

  // Gravedad, saltos y altura sobre terreno 3D / escaleras / techos terracota
  const floorY = getFloorY(playerState.pos.x, playerState.pos.z, playerState.pos.y);
  if (playerState.pos.y > floorY + 0.05 || playerState.velY > 0) {
    playerState.velY -= 19.5 * dt;
    playerState.pos.y += playerState.velY * dt;
    if (playerState.pos.y <= floorY) {
      playerState.pos.y = floorY;
      playerState.velY = 0;
      playerState.onGround = true;
    }
  } else {
    playerState.pos.y = floorY;
    playerState.velY = 0;
    playerState.onGround = true;
  }

  if (playerState.mounted && horse) {
    horse.pos.copy(playerState.pos);
    horse.yaw = playerState.yaw;
    horse.group.position.copy(horse.pos);
    horse.group.position.y += Math.abs(Math.sin(playerState.bobPhase)) * 0.11;
    horse.group.rotation.y = horse.yaw;
    playerGroup.position.set(horse.pos.x, horse.pos.y + 0.62, horse.pos.z);
  } else {
    playerGroup.position.copy(playerState.pos);
  }
  playerGroup.rotation.y = playerState.yaw;
  if (playerMesh) {
    const scaleY = playerState.stance === "prone" ? 0.42 : playerState.stance === "crouch" ? 0.72 : 1.0;
    playerMesh.scale.y += (scaleY - playerMesh.scale.y) * Math.min(1, dt * 10);
    playerMesh.position.y = isMoving && !playerState.mounted ? Math.abs(Math.sin(playerState.bobPhase)) * 0.07 : 0;
  }

  // Cámara con zoom real de Mira 6x / Holo / Punto Rojo + Peek lateral
  const targetFov = isBR() && playerState.aiming && !playerState.mounted ? SCOPES[playerState.scopeIdx].fov : 64;
  if (Math.abs(camera.fov - targetFov) > 0.25) {
    camera.fov += (targetFov - camera.fov) * Math.min(1, dt * 12);
    camera.updateProjectionMatrix();
  }
  $("jg-crosshair").classList.toggle("is-aiming", playerState.aiming);

  const eyeOffY = playerState.mounted ? 2.45 : playerState.stance === "prone" ? 0.62 : playerState.stance === "crouch" ? 1.18 : 1.66;
  const peekShift = playerState.peek * 0.55;
  if (cameraFirstPerson || (isBR() && playerState.aiming && !playerState.mounted && SCOPES[playerState.scopeIdx].id === "6x")) {
    const px = playerState.pos.x + Math.cos(playerState.yaw) * peekShift;
    const pz = playerState.pos.z - Math.sin(playerState.yaw) * peekShift;
    camera.position.set(px, playerState.pos.y + eyeOffY, pz);
    camera.lookAt(
      px - Math.sin(playerState.yaw) * Math.cos(playerState.pitch) * 10,
      playerState.pos.y + eyeOffY - Math.sin(playerState.pitch) * 10,
      pz - Math.cos(playerState.yaw) * Math.cos(playerState.pitch) * 10
    );
  } else {
    const distCam = playerState.mounted ? 5.2 : playerState.aiming ? 2.0 : (isBR() ? 4.2 : gdd.genero === "survival_horror" ? 3.4 : 4.6);
    const sideOff = (playerState.aiming ? 0.78 : isBR() ? 0.52 : gdd.genero === "survival_horror" ? 0.65 : 0.35) + peekShift;
    const camX = playerState.pos.x + Math.sin(playerState.yaw) * distCam + Math.cos(playerState.yaw) * sideOff;
    const camZ = playerState.pos.z + Math.cos(playerState.yaw) * distCam - Math.sin(playerState.yaw) * sideOff;
    const camY = Math.max(terrainY(camX, camZ) + 0.65, playerState.pos.y + eyeOffY + 0.35 + Math.sin(playerState.pitch) * 1.45);
    camera.position.lerp(new THREE.Vector3(camX, camY, camZ), Math.min(1, dt * 12));
    camera.lookAt(
      playerState.pos.x - Math.sin(playerState.yaw) * 6.0 + Math.cos(playerState.yaw) * (sideOff * 0.4),
      playerState.pos.y + eyeOffY - 0.15 - Math.sin(playerState.pitch) * 2.6,
      playerState.pos.z - Math.cos(playerState.yaw) * 6.0 - Math.sin(playerState.yaw) * (sideOff * 0.4)
    );
  }

  // Granadas (Frag y Humo 3D)
  for (let i = throwables.length - 1; i >= 0; i--) {
    const th = throwables[i];
    th.vel.y -= 16.5 * dt;
    th.mesh.position.addScaledVector(th.vel, dt);
    const fy = getFloorY(th.mesh.position.x, th.mesh.position.z, th.mesh.position.y);
    if (th.mesh.position.y < fy + 0.14) {
      th.mesh.position.y = fy + 0.14;
      th.vel.multiplyScalar(0.45);
      th.vel.y = Math.abs(th.vel.y) * 0.35;
    }
    th.fuse -= dt;
    if (th.fuse <= 0) {
      const p = th.mesh.position.clone();
      scene.remove(th.mesh);
      throwables.splice(i, 1);
      if (th.kind === "smoke") {
        spawnSmokeCloud(p);
      } else {
        playSfx("explode");
        xboxRumble(0.92, 1.0, 360);
        const flash = new THREE.PointLight("#ff8a24", 45, 22);
        flash.position.copy(p).add(new THREE.Vector3(0, 1.0, 0));
        scene.add(flash);
        setTimeout(() => scene.remove(flash), 240);
        for (const e of enemies) {
          if (e.dead) continue;
          const d = e.group.position.distanceTo(p);
          if (d < 8.5) damageEnemy(e, Math.round(115 * (1 - d / 9.5)), gdd?.protagonista?.nombre || "Morlet", "Granada Frag");
        }
      }
    }
  }

  // Nubes de humo 3D volumétricas
  for (let i = smokeClouds.length - 1; i >= 0; i--) {
    const sc = smokeClouds[i];
    sc.life -= dt;
    const grow = Math.min(1.0, (sc.maxLife - sc.life) * 0.9);
    const fade = Math.min(1.0, sc.life / 2.5);
    sc.group.scale.setScalar(0.35 + grow * 0.85);
    sc.group.rotation.y += dt * 0.2;
    sc.group.children.forEach((m) => { m.material.opacity = 0.72 * fade; });
    if (sc.life <= 0) {
      scene.remove(sc.group);
      smokeClouds.splice(i, 1);
    }
  }

  // Proyectiles
  for (let i = projectiles.length - 1; i >= 0; i--) {
    const pr = projectiles[i];
    pr.mesh.position.addScaledVector(pr.vel, dt);
    pr.life -= dt;
    let hit = pr.life <= 0 || pr.mesh.position.y < terrainY(pr.mesh.position.x, pr.mesh.position.z) - 0.1;
    if (!hit && collidesAt(pr.mesh.position.x, pr.mesh.position.z, pr.mesh.position.y)) hit = true;
    if (!hit) {
      if (pr.fromEnemy) {
        if (pr.mesh.position.distanceTo(playerState.pos.clone().add(new THREE.Vector3(0, 1.0, 0))) < 0.9) {
          damagePlayer(pr.dmg, false);
          hit = true;
        }
      } else {
        for (const e of enemies) {
          if (e.dead) continue;
          const center = e.group.position.clone().add(new THREE.Vector3(0, 1.0, 0));
          if (pr.mesh.position.distanceTo(center) < 1.1) {
            const wName = isBR() ? playerState.weapons[playerState.weaponIdx].name : "Ataque";
            damageEnemy(e, pr.dmg, pr.ownerName, wName);
            hit = true;
            break;
          }
        }
      }
    }
    if (hit) {
      scene.remove(pr.mesh);
      projectiles.splice(i, 1);
    }
  }

  // Escuadra Aliada IA (en Battle Royale te acompañan y disparan a rivales!)
  for (let idx = 0; idx < npcs.length; idx++) {
    const n = npcs[idx];
    n.orb.rotation.y += dt * 2.0;
    if (n.allyMode) {
      const targetSlot = new THREE.Vector3(
        playerState.pos.x + Math.cos(idx * 2.1) * 5.2,
        0,
        playerState.pos.z + Math.sin(idx * 2.1) * 5.2
      );
      const toSlot = targetSlot.clone().sub(n.group.position);
      toSlot.y = 0;
      if (toSlot.length() > 3.2) {
        const dir = toSlot.normalize();
        const nx = n.group.position.x + dir.x * 4.4 * dt;
        const nz = n.group.position.z + dir.z * 4.4 * dt;
        if (!collidesAt(nx, nz, n.group.position.y)) {
          n.group.position.set(nx, terrainY(nx, nz), nz);
          n.group.rotation.y = Math.atan2(dir.x, dir.z);
        }
      }
      n.fireCd -= dt;
      if (n.fireCd <= 0) {
        const tgt = enemies.find((e) => !e.dead && e.group.position.distanceTo(n.group.position) < 36);
        if (tgt) {
          n.fireCd = 1.15 + Math.random() * 0.7;
          const d = tgt.group.position.clone().sub(n.group.position);
          n.group.rotation.y = Math.atan2(d.x, d.z);
          spawnProjectile("#62f0ff", 62, 20, n.group.position.clone().add(new THREE.Vector3(0, 1.35, 0)), d.add(new THREE.Vector3(0, 0.9, 0)), false, n.data.nombre);
        }
      }
    } else if (playerGroup) {
      const toP = playerState.pos.clone().sub(n.group.position);
      if (toP.length() < 9) n.group.rotation.y = Math.atan2(toP.x, toP.z);
    }
  }

  // IA de Enemigos (en Battle Royale rotan a zona segura, disparan con trazadoras y pelean entre sí)
  const playerHidden = isBR() && isPlayerInSmoke();
  for (const e of enemies) {
    if (e.dead) continue;
    if (e.attackCd > 0) e.attackCd -= dt;
    if (e.fireCd > 0) e.fireCd -= dt;

    if (isBR()) {
      const distZ = Math.hypot(e.group.position.x - zoneState.center.x, e.group.position.z - zoneState.center.z);
      const toP = playerState.pos.clone().sub(e.group.position);
      const distP = toP.length();
      if (distZ > zoneState.radius * 0.92) {
        const toC = zoneState.center.clone().sub(e.group.position).setY(0).normalize();
        const nx = e.group.position.x + toC.x * e.speed * dt;
        const nz = e.group.position.z + toC.z * e.speed * dt;
        if (!collidesAt(nx, nz, e.group.position.y)) {
          e.group.position.set(nx, terrainY(nx, nz), nz);
          e.group.rotation.y = Math.atan2(toC.x, toC.z);
        }
      } else if (!playerHidden && distP < 42) {
        e.group.rotation.y = Math.atan2(toP.x, toP.z);
        if (distP > 14) {
          const dir = toP.clone().setY(0).normalize();
          const nx = e.group.position.x + dir.x * e.speed * 0.85 * dt;
          const nz = e.group.position.z + dir.z * e.speed * 0.85 * dt;
          if (!collidesAt(nx, nz, e.group.position.y)) e.group.position.set(nx, terrainY(nx, nz), nz);
        }
        if (e.fireCd <= 0) {
          e.fireCd = 1.05 + Math.random() * 0.85;
          const aim = toP.clone().add(new THREE.Vector3((Math.random() - 0.5) * 2.2, 0.9, (Math.random() - 0.5) * 2.2));
          spawnProjectile("#ff6b4a", 58, 9, e.group.position.clone().add(new THREE.Vector3(0, 1.35, 0)), aim, true, e.name);
        }
      } else {
        // Patrulla y combates ocasionales entre bots para darle vida al Kill Feed
        e.patrolAng += dt * 0.55;
        const nx = e.group.position.x + Math.sin(e.patrolAng) * e.speed * 0.5 * dt;
        const nz = e.group.position.z + Math.cos(e.patrolAng) * e.speed * 0.5 * dt;
        if (!collidesAt(nx, nz, e.group.position.y)) {
          e.group.position.set(nx, terrainY(nx, nz), nz);
          e.group.rotation.y = e.patrolAng;
        }
        if (e.fireCd <= 0) {
          const rival = enemies.find((o) => o !== e && !o.dead && o.group.position.distanceTo(e.group.position) < 28);
          if (rival) {
            e.fireCd = 1.8 + Math.random() * 1.4;
            damageEnemy(rival, 28, e.name, "M416");
          }
        }
      }
      continue;
    }

    const toP = playerState.pos.clone().sub(e.group.position);
    const dist = toP.length();
    if (dist < 14.5) {
      e.group.rotation.y = Math.atan2(toP.x, toP.z);
      if (dist > 1.75) {
        const dir = toP.normalize();
        const nx = e.group.position.x + dir.x * e.speed * dt;
        const nz = e.group.position.z + dir.z * e.speed * dt;
        if (!collidesAt(nx, nz)) { e.group.position.x = nx; e.group.position.z = nz; }
      } else if (e.attackCd <= 0) {
        e.attackCd = 1.35;
        damagePlayer(14, false);
        showToast(playerState.blocking ? "🛡 Bloqueaste el ataque" : `💥 ¡Te golpeó un ${e.name}!`);
        if (playerState.hp <= 0) break;
      }
    } else {
      e.patrolAng += dt * 0.45;
      e.group.rotation.y = e.patrolAng;
    }
  }

  // Pickups clásicos
  for (const pk of pickups) {
    if (pk.taken) continue;
    pk.group.rotation.y += dt * 1.8;
    if (playerState.pos.distanceTo(pk.pos) < 1.65) {
      pk.taken = true;
      pk.group.visible = false;
      playerState.potions++;
      playerState.reserveAmmo += 12;
      playSfx("pickup");
      showToast("✚ Recogiste suministros (+1 botiquín / +12 munición)");
    }
  }

  // Prompt de interacción (se adapta en vivo entre PC y Control Xbox Series X)
  const inter = findNearestInteractable();
  const promptEl = $("jg-interact-prompt");
  if (inter) {
    const xbKey = isBR() ? "X" : (inter.kind === "npc" || inter.kind === "relic" || inter.kind === "note" || inter.kind === "monument" ? "A / X" : "X");
    $("jg-interact-key").textContent = xboxState.activeInput ? xbKey : (inter.key || "E / X");
    $("jg-interact-label").textContent = inter.label;
    promptEl.hidden = false;
  } else {
    promptEl.hidden = true;
  }

  updateHud();
  renderer.render(scene, camera);
}

// ------------------------------------------------------------------ Inicio y Eventos

function bindEvents() {
  window.addEventListener("gamepadconnected", (ev) => {
    xboxState.connected = true;
    xboxState.activeInput = true;
    xboxState.name = ev.gamepad?.id || "Xbox Series X";
    updateXboxBadge();
    xboxRumble(0.35, 0.20, 110);
    showToast(`🎮 Control conectado: ${xboxState.name.slice(0, 42)}`, 4000);
  });
  window.addEventListener("gamepaddisconnected", () => {
    xboxState.connected = Boolean(getXboxGamepad());
    if (!xboxState.connected) xboxState.activeInput = false;
    updateXboxBadge();
    showToast("🎮 Control desconectado — usando teclado y mouse");
  });

  window.addEventListener("resize", () => {
    if (!renderer || !camera) return;
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
  });

  window.addEventListener("keydown", (ev) => {
    xboxState.activeInput = false;
    if (dialogOpen) {
      if (ev.key === "Escape") closeNpcDialog();
      return;
    }
    if (lootOpen) {
      if (ev.key === "Escape" || ev.code === "Tab") { ev.preventDefault(); closeLootModal(); }
      else if (ev.code === "KeyE") lootAllFromCrate(activeLootCrate);
      return;
    }
    if (noteOpen) {
      if (ev.key === "Escape" || ev.key === "e" || ev.key === "E") {
        noteOpen = false;
        $("jg-note-modal").hidden = true;
      }
      return;
    }
    keys.add(ev.code);
    if (!started) return;
    if (ev.code === "Escape" || ev.code === "KeyP") togglePause();
    else if (!paused && ev.code === "KeyB") toggleAiPlayer();
    else if (!paused && ev.code === "KeyE") triggerInteract();
    else if (!paused && ev.code === "Tab" && isBR()) {
      ev.preventDefault();
      const near = lootCrates.find((c) => c.items.length > 0 && playerState.pos.distanceTo(c.pos) < 5.0);
      if (near) openLootModal(near);
      else showToast("Acércate a una Caja de Botín con humo verde para saquearla");
    }
    else if (!paused && ev.code === "KeyF") performSecondaryTool();
    else if (!paused && ev.code === "KeyR") performReloadOrHeal();
    else if (!paused && ev.code === "KeyV") toggleCameraMode();
    else if (!paused && ev.code === "Digit1" && isBR()) selectWeapon(0);
    else if (!paused && ev.code === "Digit2" && isBR()) selectWeapon(1);
    else if (!paused && ev.code === "KeyM" && isBR()) cycleScope();
    else if (!paused && ev.code === "Digit5") useMedkit();
    else if (!paused && ev.code === "Digit6") useEnergyDrink();
    else if (!paused && ev.code === "KeyG") throwGrenade("frag");
    else if (!paused && ev.code === "KeyH") throwGrenade("smoke");
    else if (!paused && ev.code === "KeyC" && !playerState.mounted) {
      playerState.stance = playerState.stance === "crouch" ? "stand" : "crouch";
      updateHud();
    }
    else if (!paused && ev.code === "KeyZ" && !playerState.mounted) {
      playerState.stance = playerState.stance === "prone" ? "stand" : "prone";
      updateHud();
    }
    else if (!paused && ev.code === "Space" && playerState.onGround && !playerState.mounted) {
      playerState.stance = "stand";
      playerState.velY = 7.6;
      playerState.onGround = false;
    }
    else if (!paused && ev.code === "Equal") {
      playerState.autoRun = !playerState.autoRun;
      showToast(playerState.autoRun ? "🏃 Auto-correr activado" : "Auto-correr desactivado");
      updateHud();
    }
  });

  window.addEventListener("keyup", (ev) => keys.delete(ev.code));

  const wrap = $("jg-canvas-wrap");
  wrap.addEventListener("mousedown", (ev) => {
    xboxState.activeInput = false;
    if (!started || paused || dialogOpen || noteOpen || lootOpen) return;
    ensureAudioCtx();
    if (ev.button === 0) {
      mouseFireHeld = true;
      if (document.pointerLockElement !== renderer.domElement) {
        renderer.domElement.requestPointerLock?.();
      }
      performPrimaryAttack();
    } else if (ev.button === 2) {
      playerState.aiming = true;
      playerState.blocking = true;
      draggingLook = true;
      lastMouseX = ev.clientX;
      lastMouseY = ev.clientY;
      updateHud();
    }
  });
  window.addEventListener("mouseup", (ev) => {
    if (ev.button === 0) mouseFireHeld = false;
    if (ev.button === 2) {
      playerState.aiming = false;
      playerState.blocking = false;
      draggingLook = false;
      updateHud();
    }
  });
  wrap.addEventListener("contextmenu", (ev) => ev.preventDefault());
  window.addEventListener("mousemove", (ev) => {
    if (!started || paused || dialogOpen || noteOpen || lootOpen || aiState.enabled) return;
    const sens = playerState.aiming && isBR() && SCOPES[playerState.scopeIdx].id === "6x" ? 0.0012 : 0.0028;
    if (document.pointerLockElement === renderer.domElement) {
      playerState.yaw -= ev.movementX * sens;
      playerState.pitch = Math.max(-0.55, Math.min(0.65, playerState.pitch + ev.movementY * (sens * 0.8)));
    } else if (draggingLook) {
      playerState.yaw -= (ev.clientX - lastMouseX) * 0.005;
      playerState.pitch = Math.max(-0.55, Math.min(0.65, playerState.pitch + (ev.clientY - lastMouseY) * 0.004));
      lastMouseX = ev.clientX;
      lastMouseY = ev.clientY;
    }
  });

  $("jg-btn-controles-toggle").addEventListener("click", () => {
    const box = $("jg-controls-box");
    box.hidden = !box.hidden;
  });
  $("jg-btn-volver").addEventListener("click", () => {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage({ type: "matick-juego-cerrar" }, window.location.origin);
    } else {
      window.location.href = "/app";
    }
  });
  $("jg-btn-iniciar").addEventListener("click", startLoadingFlow);
  $("jg-btn-entrar-ahora").addEventListener("click", enterGameplay);
  $("jg-btn-ai").addEventListener("click", () => toggleAiPlayer());
  $("jg-btn-cam").addEventListener("click", toggleCameraMode);
  $("jg-btn-mute").addEventListener("click", () => {
    muted = !muted;
    $("jg-btn-mute").textContent = muted ? "🔇" : "🔊";
    if (bgmAudio) bgmAudio.volume = muted ? 0 : 0.30;
  });
  $("jg-btn-pausa").addEventListener("click", () => togglePause());

  // Botones HUD Battle Royale
  $("jg-slot-1")?.addEventListener("click", () => selectWeapon(0));
  $("jg-slot-2")?.addEventListener("click", () => selectWeapon(1));
  $("jg-btn-scope")?.addEventListener("click", cycleScope);
  $("jg-btn-mount")?.addEventListener("click", toggleMountHorse);
  $("jg-use-medkit")?.addEventListener("click", useMedkit);
  $("jg-use-drink")?.addEventListener("click", useEnergyDrink);
  $("jg-use-frag")?.addEventListener("click", () => throwGrenade("frag"));
  $("jg-use-smoke")?.addEventListener("click", () => throwGrenade("smoke"));
  $("jg-loot-all")?.addEventListener("click", () => lootAllFromCrate(activeLootCrate));
  $("jg-loot-close")?.addEventListener("click", closeLootModal);

  $("jg-npc-close").addEventListener("click", closeNpcDialog);
  $("jg-npc-refresh")?.addEventListener("click", () => {
    if (activeNpc) {
      generateSpontaneousNpcLine(
        activeNpc,
        "Dime una frase nueva, improvisada y totalmente distinta a las anteriores sobre la partida o un consejo táctico útil.",
      );
    }
  });
  $("jg-npc-mic").addEventListener("click", startMicForNpc);
  $("jg-npc-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    sendNpcMessage($("jg-npc-input").value);
  });

  $("jg-note-close").addEventListener("click", () => {
    noteOpen = false;
    $("jg-note-modal").hidden = true;
  });

  $("jg-end-primary").addEventListener("click", () => togglePause(false));
  $("jg-end-restart").addEventListener("click", () => window.location.reload());
  $("jg-end-exit").addEventListener("click", () => {
    paused = false;
    started = false;
    gameEnded = false;
    aiState.enabled = false;
    $("jg-end-overlay").hidden = true;
    $("jg-hud").hidden = true;
    $("jg-title-screen").hidden = false;
  });
}

async function startLoadingFlow() {
  ensureAudioCtx();
  $("jg-title-screen").hidden = true;
  $("jg-loading-screen").hidden = false;
  $("jg-story-text").textContent = gdd.sinopsis || gdd.subtitulo || "Preparando el mundo 3D…";

  const introUrl = gdd?.assets?.voces?.intro_narracion?.url || "";
  if (introUrl) playVoiceUrl(introUrl);

  await loadGameGlbs((pct) => {
    $("jg-load-pct").textContent = pct + "%";
    $("jg-load-bar").style.width = Math.max(8, pct) + "%";
  });

  buildScene();
  $("jg-load-pct").textContent = "100%";
  $("jg-load-bar").style.width = "100%";
  $("jg-btn-entrar-ahora").hidden = false;
}

function enterGameplay() {
  $("jg-loading-screen").hidden = true;
  $("jg-hud").hidden = false;
  $("jg-quest-text").textContent = gdd.mision_principal || "Explora el mundo y completa la misión.";
  started = true;
  paused = false;
  playerState.startTime = performance.now();
  if (gdd.camara === "first_person") toggleCameraMode();
  startBgm();
  const pLine = gdd?.assets?.voces?.protagonista_inicio;
  if (pLine?.url) {
    setTimeout(() => playVoiceUrl(pLine.url, `${gdd.protagonista?.nombre || "Protagonista"}: ${pLine.texto || ""}`), 500);
  }
  updateHud();
  showToast(
    xboxState.connected
      ? (isBR()
        ? "🎮 Xbox Series X activo: LS mover · RS cámara · LT mira · RT disparar · X interactuar/caballo · Y arma · View IA"
        : "🎮 Xbox Series X activo: LS mover · RS cámara · A/X interactuar · RT atacar · Y herramienta · Menu pausa")
      : (isBR()
        ? "[Clic Izq] Disparar · [Der] Mira · [M] 6x · [F] Caballo · [G/H] Granadas · [B] IA Juega"
        : "Clic izquierdo para controlar cámara · [E] Interactuar · [B] IA Juega · [Esc] Pausa"),
    5000
  );
}

// Utilidades de verificación (solo inspección / capturas de prueba)
window.__matickGameDebug = {
  toggleAi: (on) => toggleAiPlayer(on),
  openFirstCrate: () => { if (lootCrates[0]) openLootModal(lootCrates[0]); },
  closeCrate: () => closeLootModal(),
  mountHorse: () => {
    if (horse && !playerState.mounted) {
      playerState.pos.copy(horse.pos);
      toggleMountHorse();
    }
  },
  aimScope: (idx, on) => {
    playerState.scopeIdx = idx;
    playerState.aiming = Boolean(on);
    updateHud();
  },
  throwSmokeNow: () => throwGrenade("smoke"),
  setVirtualGamepad: (mock) => {
    virtualGamepad = mock || null;
    updateXboxBadge();
  },
  state: () => ({
    genero: gdd?.genero,
    glbs: glbCache.size,
    enemies: enemies.length,
    crates: lootCrates.length,
    aiEnabled: aiState.enabled,
    aiReason: aiState.reason,
    mounted: playerState.mounted,
    started,
    paused,
    lootOpen,
    dialogOpen,
    stance: playerState.stance,
    peek: playerState.peek,
    weaponIdx: playerState.weaponIdx,
    scopeId: SCOPES[playerState.scopeIdx]?.id,
    aiming: playerState.aiming,
    autoRun: playerState.autoRun,
    cameraFirstPerson,
    medkits: playerState.medkits,
    drinks: playerState.drinks,
    frags: playerState.frags,
    smokes: playerState.smokes,
    posX: Number(playerState.pos.x.toFixed(2)),
    posY: Number(playerState.pos.y.toFixed(2)),
    posZ: Number(playerState.pos.z.toFixed(2)),
    yaw: Number(playerState.yaw.toFixed(3)),
    xboxConnected: xboxState.connected,
    xboxActive: xboxState.activeInput,
    rumblesCount: xboxState.rumblesCount,
  }),
};

async function boot() {
  bindEvents();
  if (!GAME_ID) {
    $("jg-title-main").textContent = "SIN VIDEOJUEGO SELECCIONADO";
    $("jg-title-sub").textContent = "Abre o crea un videojuego 3D desde Matick Studio LM.";
    return;
  }
  try {
    gdd = await apiJson("/v1/juegos-studio/juego?id=" + encodeURIComponent(GAME_ID));
    document.title = (gdd.titulo || "Videojuego 3D") + " · Matick 3D Engine";
    $("jg-title-genre").textContent = (gdd.genero_nombre || "VIDEOJUEGO 3D").toUpperCase();
    $("jg-title-main").textContent = gdd.titulo || GAME_ID;
    $("jg-title-sub").textContent = gdd.subtitulo || "";

    const pipe = gdd.pipeline || {};
    const badges = [
      `🧊 ${pipe.modelos_3d_total || 0} modelos 3D Blender AAA`,
      `🎵 ${pipe.acestep_usado ? "Banda Sonora ACE-Step 1.5" : "Ambiente Sonoro 3D"}`,
      `🎙 ${pipe.voces_total || 0} voces en español`,
      `🧠 ${pipe.npcs_ia_total || 0} ${isBR() ? "Aliados Escuadra IA" : "NPCs IA"}`,
      `🤖 IA Jugadora en vivo [B / View]`,
      `🎮 Xbox Series X 100% + PC`,
    ];
    const bWrap = $("jg-title-badges");
    bWrap.replaceChildren();
    for (const b of badges) {
      const sp = document.createElement("span");
      sp.className = "jg-badge";
      sp.textContent = b;
      bWrap.appendChild(sp);
    }
    $("jg-btn-iniciar").disabled = false;
    buildScene();
    requestAnimationFrame(animate);
  } catch (err) {
    $("jg-title-main").textContent = "NO SE PUDO CARGAR EL JUEGO";
    $("jg-title-sub").textContent = String(err.message || err);
  }
}

boot();
