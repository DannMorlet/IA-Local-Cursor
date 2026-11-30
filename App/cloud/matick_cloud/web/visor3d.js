// Visor 3D interactivo local (glTF 2.0 .glb + WebGL) y tarjetas de estudio para Matick Studio LM.
// 100% autocontenido (sin CDN ni estilos inline), compatible con la CSP de Matick.

const CARPETA_RX = /^\/app\/(blender|freecad)\/([a-z0-9][a-z0-9._-]{0,120})\/([A-Za-z0-9._-]{1,140})$/i;

// ----------------------------------------------------------------------------- Álgebra lineal 4x4 y cuaterniones
function m4Ident() {
  const m = new Float32Array(16);
  m[0] = m[5] = m[10] = m[15] = 1;
  return m;
}

function m4Mul(a, b) {
  const out = new Float32Array(16);
  for (let c = 0; c < 4; c++) {
    for (let r = 0; r < 4; r++) {
      out[c * 4 + r] =
        a[0 * 4 + r] * b[c * 4 + 0] +
        a[1 * 4 + r] * b[c * 4 + 1] +
        a[2 * 4 + r] * b[c * 4 + 2] +
        a[3 * 4 + r] * b[c * 4 + 3];
    }
  }
  return out;
}

function m4TRS(t, r, s) {
  const [x, y, z, w] = r || [0, 0, 0, 1];
  const [sx, sy, sz] = s || [1, 1, 1];
  const [tx, ty, tz] = t || [0, 0, 0];
  const x2 = x + x, y2 = y + y, z2 = z + z;
  const xx = x * x2, xy = x * y2, xz = x * z2;
  const yy = y * y2, yz = y * z2, zz = z * z2;
  const wx = w * x2, wy = w * y2, wz = w * z2;
  const m = new Float32Array(16);
  m[0] = (1 - (yy + zz)) * sx;
  m[1] = (xy + wz) * sx;
  m[2] = (xz - wy) * sx;
  m[4] = (xy - wz) * sy;
  m[5] = (1 - (xx + zz)) * sy;
  m[6] = (yz + wx) * sy;
  m[8] = (xz + wy) * sz;
  m[9] = (yz - wx) * sz;
  m[10] = (1 - (xx + yy)) * sz;
  m[12] = tx;
  m[13] = ty;
  m[14] = tz;
  m[15] = 1;
  return m;
}

function m4Perspective(fovyRad, aspect, near, far) {
  const f = 1 / Math.tan(fovyRad / 2);
  const nf = 1 / (near - far);
  const m = new Float32Array(16);
  m[0] = f / Math.max(aspect, 0.01);
  m[5] = f;
  m[10] = (far + near) * nf;
  m[11] = -1;
  m[14] = 2 * far * near * nf;
  return m;
}

function m4LookAt(eye, target, up) {
  let fx = target[0] - eye[0], fy = target[1] - eye[1], fz = target[2] - eye[2];
  let fl = Math.hypot(fx, fy, fz) || 1;
  fx /= fl; fy /= fl; fz /= fl;
  let sx = fy * up[2] - fz * up[1];
  let sy = fz * up[0] - fx * up[2];
  let sz = fx * up[1] - fy * up[0];
  let sl = Math.hypot(sx, sy, sz) || 1;
  sx /= sl; sy /= sl; sz /= sl;
  const ux = sy * fz - sz * fy;
  const uy = sz * fx - sx * fz;
  const uz = sx * fy - sy * fx;
  const m = new Float32Array(16);
  m[0] = sx; m[4] = sy; m[8] = sz;
  m[1] = ux; m[5] = uy; m[9] = uz;
  m[2] = -fx; m[6] = -fy; m[10] = -fz;
  m[12] = -(sx * eye[0] + sy * eye[1] + sz * eye[2]);
  m[13] = -(ux * eye[0] + uy * eye[1] + uz * eye[2]);
  m[14] = fx * eye[0] + fy * eye[1] + fz * eye[2];
  m[15] = 1;
  return m;
}

// ----------------------------------------------------------------------------- Parser GLB (glTF 2.0)
function parseGlb(buffer) {
  const dv = new DataView(buffer);
  if (dv.byteLength < 20 || dv.getUint32(0, true) !== 0x46546c67) {
    throw new Error("El archivo no es un GLB válido.");
  }
  const version = dv.getUint32(4, true);
  if (version !== 2) throw new Error("Solo se soporta glTF 2.0.");
  let offset = 12;
  let gltf = null;
  let bin = null;
  while (offset + 8 <= dv.byteLength) {
    const chunkLen = dv.getUint32(offset, true);
    const chunkType = dv.getUint32(offset + 4, true);
    const start = offset + 8;
    const end = Math.min(dv.byteLength, start + chunkLen);
    if (chunkType === 0x4e4f534a) {
      const txt = new TextDecoder("utf-8").decode(new Uint8Array(buffer, start, end - start));
      gltf = JSON.parse(txt);
    } else if (chunkType === 0x004e4942) {
      bin = new DataView(buffer, start, end - start);
    }
    offset = start + ((chunkLen + 3) & ~3);
  }
  if (!gltf || !bin) throw new Error("GLB sin chunks JSON/BIN.");

  const compSize = { 5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4 };
  const numComps = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT4: 16 };

  function readAccessor(idx) {
    const acc = gltf.accessors[idx];
    const bv = gltf.bufferViews[acc.bufferView || 0];
    const cType = acc.componentType;
    const k = numComps[acc.type] || 1;
    const size = compSize[cType] || 4;
    const stride = bv.byteStride || (k * size);
    const base = (bv.byteOffset || 0) + (acc.byteOffset || 0);
    const count = acc.count || 0;
    const norm = Boolean(acc.normalized);
    const out = cType === 5125 ? new Uint32Array(count * k) : new Float32Array(count * k);
    for (let i = 0; i < count; i++) {
      const row = base + i * stride;
      for (let c = 0; c < k; c++) {
        const p = row + c * size;
        let v = 0;
        if (cType === 5126) v = bin.getFloat32(p, true);
        else if (cType === 5125) v = bin.getUint32(p, true);
        else if (cType === 5123) { v = bin.getUint16(p, true); if (norm) v /= 65535; }
        else if (cType === 5122) { v = bin.getInt16(p, true); if (norm) v = Math.max(-1, v / 32767); }
        else if (cType === 5121) { v = bin.getUint8(p); if (norm) v /= 255; }
        else if (cType === 5120) { v = bin.getInt8(p); if (norm) v = Math.max(-1, v / 127); }
        out[i * k + c] = v;
      }
    }
    return { data: out, count, k, componentType: cType };
  }

  const primitives = [];
  let minX = Infinity, minY = Infinity, minZ = Infinity;
  let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;

  function visitNode(nodeIdx, parentMat) {
    const node = gltf.nodes?.[nodeIdx];
    if (!node) return;
    let local;
    if (Array.isArray(node.matrix) && node.matrix.length === 16) {
      local = new Float32Array(node.matrix);
    } else {
      local = m4TRS(node.translation, node.rotation, node.scale);
    }
    const world = m4Mul(parentMat, local);

    if (typeof node.mesh === "number" && gltf.meshes?.[node.mesh]) {
      const mesh = gltf.meshes[node.mesh];
      // Matriz normal = submatriz 3x3 inversa transpuesta
      const a00 = world[0], a01 = world[4], a02 = world[8];
      const a10 = world[1], a11 = world[5], a12 = world[9];
      const a20 = world[2], a21 = world[6], a22 = world[10];
      const det = a00 * (a11 * a22 - a12 * a21) - a01 * (a10 * a22 - a12 * a20) + a02 * (a10 * a21 - a11 * a20);
      const invDet = Math.abs(det) > 1e-12 ? 1 / det : 1;
      const nMat = [
        (a11 * a22 - a12 * a21) * invDet, (a12 * a20 - a10 * a22) * invDet, (a10 * a21 - a11 * a20) * invDet,
        (a02 * a21 - a01 * a22) * invDet, (a00 * a22 - a02 * a20) * invDet, (a01 * a20 - a00 * a21) * invDet,
        (a01 * a12 - a02 * a11) * invDet, (a02 * a10 - a00 * a12) * invDet, (a00 * a11 - a01 * a10) * invDet,
      ];

      for (const prim of mesh.primitives || []) {
        if (prim.mode !== undefined && prim.mode !== 4) continue; // solo TRIANGLES
        const posIdx = prim.attributes?.POSITION;
        if (typeof posIdx !== "number") continue;
        const posAcc = readAccessor(posIdx);
        const rawPos = posAcc.data;
        const nVerts = posAcc.count;
        const pos = new Float32Array(nVerts * 3);
        for (let i = 0; i < nVerts; i++) {
          const x = rawPos[i * 3], y = rawPos[i * 3 + 1], z = rawPos[i * 3 + 2];
          const wx = world[0] * x + world[4] * y + world[8] * z + world[12];
          const wy = world[1] * x + world[5] * y + world[9] * z + world[13];
          const wz = world[2] * x + world[6] * y + world[10] * z + world[14];
          pos[i * 3] = wx; pos[i * 3 + 1] = wy; pos[i * 3 + 2] = wz;
          if (wx < minX) minX = wx; if (wy < minY) minY = wy; if (wz < minZ) minZ = wz;
          if (wx > maxX) maxX = wx; if (wy > maxY) maxY = wy; if (wz > maxZ) maxZ = wz;
        }

        let indices;
        if (typeof prim.indices === "number") {
          const idxAcc = readAccessor(prim.indices);
          if (idxAcc.data instanceof Uint32Array) indices = idxAcc.data;
          else {
            indices = new Uint32Array(idxAcc.count);
            for (let i = 0; i < idxAcc.count; i++) indices[i] = idxAcc.data[i];
          }
        } else {
          indices = new Uint32Array(nVerts);
          for (let i = 0; i < nVerts; i++) indices[i] = i;
        }

        const norm = new Float32Array(nVerts * 3);
        if (typeof prim.attributes?.NORMAL === "number") {
          const normAcc = readAccessor(prim.attributes.NORMAL);
          const rawN = normAcc.data;
          for (let i = 0; i < nVerts; i++) {
            const nx = rawN[i * 3], ny = rawN[i * 3 + 1], nz = rawN[i * 3 + 2];
            let rx = nMat[0] * nx + nMat[1] * ny + nMat[2] * nz;
            let ry = nMat[3] * nx + nMat[4] * ny + nMat[5] * nz;
            let rz = nMat[6] * nx + nMat[7] * ny + nMat[8] * nz;
            const len = Math.hypot(rx, ry, rz) || 1;
            norm[i * 3] = rx / len; norm[i * 3 + 1] = ry / len; norm[i * 3 + 2] = rz / len;
          }
        } else {
          for (let i = 0; i + 2 < indices.length; i += 3) {
            const ia = indices[i] * 3, ib = indices[i + 1] * 3, ic = indices[i + 2] * 3;
            const abx = pos[ib] - pos[ia], aby = pos[ib + 1] - pos[ia + 1], abz = pos[ib + 2] - pos[ia + 2];
            const acx = pos[ic] - pos[ia], acy = pos[ic + 1] - pos[ia + 1], acz = pos[ic + 2] - pos[ia + 2];
            const fnx = aby * acz - abz * acy, fny = abz * acx - abx * acz, fnz = abx * acy - aby * acx;
            for (const k of [ia, ib, ic]) { norm[k] += fnx; norm[k + 1] += fny; norm[k + 2] += fnz; }
          }
          for (let i = 0; i < nVerts; i++) {
            const o = i * 3;
            const len = Math.hypot(norm[o], norm[o + 1], norm[o + 2]) || 1;
            norm[o] /= len; norm[o + 1] /= len; norm[o + 2] /= len;
          }
        }

        const matDef = typeof prim.material === "number" ? gltf.materials?.[prim.material] : null;
        const pbr = matDef?.pbrMetallicRoughness || {};
        const bc = Array.isArray(pbr.baseColorFactor) ? pbr.baseColorFactor : [0.78, 0.81, 0.85, 1];
        const metallic = typeof pbr.metallicFactor === "number" ? pbr.metallicFactor : 0.25;
        const roughness = typeof pbr.roughnessFactor === "number" ? pbr.roughnessFactor : 0.45;
        const emissive = Array.isArray(matDef?.emissiveFactor) ? matDef.emissiveFactor : [0, 0, 0];

        primitives.push({
          pos, norm, indices,
          color: [bc[0] ?? 0.8, bc[1] ?? 0.8, bc[2] ?? 0.8, bc[3] ?? 1],
          metallic, roughness,
          emissive: [emissive[0] ?? 0, emissive[1] ?? 0, emissive[2] ?? 0],
        });
      }
    }

    for (const child of node.children || []) visitNode(child, world);
  }

  const sceneIdx = typeof gltf.scene === "number" ? gltf.scene : 0;
  const rootNodes = gltf.scenes?.[sceneIdx]?.nodes || (gltf.nodes?.length ? [0] : []);
  const ident = m4Ident();
  for (const r of rootNodes) visitNode(r, ident);

  if (!primitives.length || !Number.isFinite(minX)) {
    throw new Error("El archivo GLB no contiene mallas 3D.");
  }

  const cx = (minX + maxX) * 0.5;
  const cy = (minY + maxY) * 0.5;
  const cz = (minZ + maxZ) * 0.5;
  const span = Math.max(maxX - minX, maxY - minY, maxZ - minZ, 1e-4);
  const scale = 2.0 / span;

  for (const pr of primitives) {
    for (let i = 0; i < pr.pos.length; i += 3) {
      pr.pos[i] = (pr.pos[i] - cx) * scale;
      pr.pos[i + 1] = (pr.pos[i + 1] - cy) * scale;
      pr.pos[i + 2] = (pr.pos[i + 2] - cz) * scale;
    }
  }

  return {
    primitives,
    floorY: (minY - cy) * scale - 0.008,
    triCount: primitives.reduce((s, p) => s + Math.floor(p.indices.length / 3), 0),
  };
}

// ----------------------------------------------------------------------------- Shaders WebGL
const VS_SRC = `
attribute vec3 aPos;
attribute vec3 aNorm;
uniform mat4 uProj;
uniform mat4 uView;
varying vec3 vNorm;
varying vec3 vWorld;
void main() {
  vWorld = aPos;
  vNorm = normalize(aNorm);
  gl_Position = uProj * uView * vec4(aPos, 1.0);
}`;

const FS_SRC = `
precision mediump float;
varying vec3 vNorm;
varying vec3 vWorld;
uniform vec3 uEye;
uniform vec4 uBase;
uniform float uMetal;
uniform float uRough;
uniform vec3 uEmissive;
uniform float uWire;
void main() {
  if (uWire > 0.5) {
    gl_FragColor = vec4(0.16, 0.55, 0.92, 0.72);
    return;
  }
  vec3 N = normalize(vNorm);
  if (!gl_FrontFacing) N = -N;
  vec3 V = normalize(uEye - vWorld);

  vec3 L1 = normalize(vec3(-0.65, 0.85, 0.75));
  vec3 L2 = normalize(vec3(0.85, 0.35, 0.45));
  vec3 L3 = normalize(vec3(0.15, 0.65, -0.95));

  float diff1 = max(dot(N, L1), 0.0);
  float diff2 = max(dot(N, L2), 0.0);
  float diff3 = max(dot(N, L3), 0.0);

  vec3 H1 = normalize(L1 + V);
  vec3 H2 = normalize(L2 + V);
  float shin = mix(96.0, 8.0, clamp(uRough, 0.04, 1.0));
  float spec1 = pow(max(dot(N, H1), 0.0), shin);
  float spec2 = pow(max(dot(N, H2), 0.0), shin * 0.6);

  vec3 R = reflect(-V, N);
  float hemi = 0.5 + 0.5 * N.y;
  float envSky = clamp(R.y * 0.5 + 0.5, 0.0, 1.0);
  vec3 envCol = mix(vec3(0.16, 0.17, 0.20), vec3(0.86, 0.90, 0.96), pow(envSky, 1.5));

  vec3 albedo = uBase.rgb;
  vec3 diffColor = albedo * (1.0 - 0.82 * uMetal);
  vec3 specTint = mix(vec3(0.045), albedo, uMetal);

  vec3 ambient = mix(vec3(0.22, 0.21, 0.22), vec3(0.42, 0.45, 0.50), hemi) * mix(albedo, envCol, uMetal * 0.55);
  vec3 col = ambient
    + diffColor * (diff1 * vec3(1.02, 0.98, 0.93) * 0.92 + diff2 * vec3(0.76, 0.84, 0.98) * 0.42 + diff3 * 0.35)
    + specTint * (spec1 * 1.15 + spec2 * 0.45 + envCol * (0.28 + 0.48 * uMetal) * (1.0 - 0.65 * uRough))
    + uEmissive;

  // Tone mapping suave + sRGB
  col = col / (vec3(1.0) + col * 0.35);
  col = pow(clamp(col, 0.0, 1.0), vec3(1.0 / 2.2));
  gl_FragColor = vec4(col, uBase.a);
}`;

const VS_GRID = `
attribute vec3 aPos;
uniform mat4 uProj;
uniform mat4 uView;
void main() {
  gl_Position = uProj * uView * vec4(aPos, 1.0);
}`;

const FS_GRID = `
precision mediump float;
uniform vec4 uColor;
void main() {
  gl_FragColor = uColor;
}`;

function compileShader(gl, type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(s);
    gl.deleteShader(s);
    throw new Error("Shader error: " + log);
  }
  return s;
}

function createProgram(gl, vsSrc, fsSrc) {
  const p = gl.createProgram();
  const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc);
  gl.attachShader(p, vs);
  gl.attachShader(p, fs);
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
    throw new Error("Program link error: " + gl.getProgramInfoLog(p));
  }
  return p;
}

// ----------------------------------------------------------------------------- Controlador WebGL Orbital
function montarVisorWebGL(canvas, escenaGlb) {
  const gl = canvas.getContext("webgl2", { antialias: true, alpha: true, preserveDrawingBuffer: true })
    || canvas.getContext("webgl", { antialias: true, alpha: true, preserveDrawingBuffer: true });
  if (!gl) throw new Error("WebGL no está disponible en este visor.");

  const isWebGL2 = typeof WebGL2RenderingContext !== "undefined" && gl instanceof WebGL2RenderingContext;
  const extUint = isWebGL2 ? true : Boolean(gl.getExtension("OES_element_index_uint"));
  const indexType = extUint ? gl.UNSIGNED_INT : gl.UNSIGNED_SHORT;

  const prog = createProgram(gl, VS_SRC, FS_SRC);
  const gProg = createProgram(gl, VS_GRID, FS_GRID);

  const loc = {
    aPos: gl.getAttribLocation(prog, "aPos"),
    aNorm: gl.getAttribLocation(prog, "aNorm"),
    uProj: gl.getUniformLocation(prog, "uProj"),
    uView: gl.getUniformLocation(prog, "uView"),
    uEye: gl.getUniformLocation(prog, "uEye"),
    uBase: gl.getUniformLocation(prog, "uBase"),
    uMetal: gl.getUniformLocation(prog, "uMetal"),
    uRough: gl.getUniformLocation(prog, "uRough"),
    uEmissive: gl.getUniformLocation(prog, "uEmissive"),
    uWire: gl.getUniformLocation(prog, "uWire"),
  };

  const gLoc = {
    aPos: gl.getAttribLocation(gProg, "aPos"),
    uProj: gl.getUniformLocation(gProg, "uProj"),
    uView: gl.getUniformLocation(gProg, "uView"),
    uColor: gl.getUniformLocation(gProg, "uColor"),
  };

  // Subir buffers de cada primitiva
  const draws = [];
  for (const pr of escenaGlb.primitives) {
    const vboPos = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vboPos);
    gl.bufferData(gl.ARRAY_BUFFER, pr.pos, gl.STATIC_DRAW);

    const vboNorm = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vboNorm);
    gl.bufferData(gl.ARRAY_BUFFER, pr.norm, gl.STATIC_DRAW);

    let idxArray = pr.indices;
    if (!extUint && pr.pos.length / 3 <= 65535) {
      idxArray = new Uint16Array(pr.indices);
    }
    const ibo = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, idxArray, gl.STATIC_DRAW);

    // Wireframe opcional (se crea bajo demanda para ahorrar memoria si es gigante)
    let wireIbo = null;
    let wireCount = 0;
    const triTotal = Math.floor(idxArray.length / 3);
    if (triTotal <= 60000) {
      const wArr = extUint ? new Uint32Array(triTotal * 6) : new Uint16Array(triTotal * 6);
      for (let i = 0; i < triTotal; i++) {
        const a = idxArray[i * 3], b = idxArray[i * 3 + 1], c = idxArray[i * 3 + 2];
        const o = i * 6;
        wArr[o] = a; wArr[o + 1] = b;
        wArr[o + 2] = b; wArr[o + 3] = c;
        wArr[o + 4] = c; wArr[o + 5] = a;
      }
      wireIbo = gl.createBuffer();
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, wireIbo);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, wArr, gl.STATIC_DRAW);
      wireCount = wArr.length;
    }

    draws.push({
      vboPos, vboNorm, ibo, count: idxArray.length, wireIbo, wireCount,
      color: pr.color, metallic: pr.metallic, roughness: pr.roughness, emissive: pr.emissive,
    });
  }

  // Rejilla sutil debajo del modelo
  const gVerts = [];
  const yG = escenaGlb.floorY;
  const gSteps = 10, gRad = 1.65;
  for (let i = -gSteps; i <= gSteps; i++) {
    const k = (i / gSteps) * gRad;
    gVerts.push(-gRad, yG, k, gRad, yG, k);
    gVerts.push(k, yG, -gRad, k, yG, gRad);
  }
  const gBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, gBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(gVerts), gl.STATIC_DRAW);
  const gCount = gVerts.length / 3;

  const cam = { yaw: -0.72, pitch: 0.34, dist: 3.6, target: [0, 0, 0] };
  let autoRotate = true;
  let wireframe = false;
  let visible = true;
  let dragging = null;
  let lastT = performance.now();
  let rafId = 0;

  function resize() {
    const r = canvas.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(2, Math.round(r.width * dpr));
    const h = Math.max(2, Math.round(r.height * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
  }

  function renderFrame(now, forceFirst = false) {
    if (!forceFirst) rafId = 0;
    if (!canvas.isConnected) return;
    if (!forceFirst && (!visible || document.hidden)) return;
    const dt = Math.min(0.1, (now - lastT) / 1000);
    lastT = now;
    if (autoRotate && !dragging) cam.yaw += dt * 0.42;

    resize();
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

    const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
    const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
    const eye = [
      cam.target[0] + cam.dist * cp * sy,
      cam.target[1] + cam.dist * sp,
      cam.target[2] + cam.dist * cp * cy,
    ];
    const proj = m4Perspective(Math.PI / 4.2, canvas.width / Math.max(1, canvas.height), 0.03, 50);
    const view = m4LookAt(eye, cam.target, [0, 1, 0]);

    // Dibujar rejilla
    gl.useProgram(gProg);
    gl.uniformMatrix4fv(gLoc.uProj, false, proj);
    gl.uniformMatrix4fv(gLoc.uView, false, view);
    const dark = document.body?.dataset?.theme === "dark" || document.documentElement.dataset.theme === "dark";
    gl.uniform4f(gLoc.uColor, dark ? 0.55 : 0.42, dark ? 0.60 : 0.46, dark ? 0.68 : 0.52, dark ? 0.24 : 0.20);
    gl.bindBuffer(gl.ARRAY_BUFFER, gBuf);
    gl.enableVertexAttribArray(gLoc.aPos);
    gl.vertexAttribPointer(gLoc.aPos, 3, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.LINES, 0, gCount);
    gl.disableVertexAttribArray(gLoc.aPos);

    // Dibujar sólido del modelo
    gl.useProgram(prog);
    gl.uniformMatrix4fv(loc.uProj, false, proj);
    gl.uniformMatrix4fv(loc.uView, false, view);
    gl.uniform3f(loc.uEye, eye[0], eye[1], eye[2]);
    gl.uniform1f(loc.uWire, 0.0);

    for (const d of draws) {
      gl.bindBuffer(gl.ARRAY_BUFFER, d.vboPos);
      gl.enableVertexAttribArray(loc.aPos);
      gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, 0, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, d.vboNorm);
      gl.enableVertexAttribArray(loc.aNorm);
      gl.vertexAttribPointer(loc.aNorm, 3, gl.FLOAT, false, 0, 0);

      gl.uniform4f(loc.uBase, d.color[0], d.color[1], d.color[2], d.color[3]);
      gl.uniform1f(loc.uMetal, d.metallic);
      gl.uniform1f(loc.uRough, d.roughness);
      gl.uniform3f(loc.uEmissive, d.emissive[0], d.emissive[1], d.emissive[2]);

      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, d.ibo);
      gl.drawElements(gl.TRIANGLES, d.count, indexType, 0);

      if (wireframe && d.wireIbo) {
        gl.uniform1f(loc.uWire, 1.0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, d.wireIbo);
        gl.drawElements(gl.LINES, d.wireCount, indexType, 0);
        gl.uniform1f(loc.uWire, 0.0);
      }
    }
    gl.disableVertexAttribArray(loc.aPos);
    gl.disableVertexAttribArray(loc.aNorm);

    if (autoRotate || dragging) schedule();
  }

  function schedule() {
    if (!rafId && visible && !document.hidden && canvas.isConnected) {
      lastT = performance.now();
      rafId = requestAnimationFrame(renderFrame);
    }
  }

  function redrawOnce() {
    if (!rafId) rafId = requestAnimationFrame(renderFrame);
  }

  // Controles de puntero
  canvas.addEventListener("contextmenu", e => e.preventDefault());
  canvas.addEventListener("pointerdown", e => {
    dragging = { id: e.pointerId, x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey };
    autoRotate = false;
    onAutoChange?.(false);
    canvas.setPointerCapture(e.pointerId);
    schedule();
  });
  canvas.addEventListener("pointermove", e => {
    if (!dragging || dragging.id !== e.pointerId) return;
    const dx = e.clientX - dragging.x, dy = e.clientY - dragging.y;
    dragging.x = e.clientX; dragging.y = e.clientY;
    if (dragging.pan) {
      const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
      const k = cam.dist * 0.0018;
      cam.target[0] -= dx * cy * k;
      cam.target[2] += dx * sy * k;
      cam.target[1] += dy * k;
    } else {
      cam.yaw -= dx * 0.009;
      cam.pitch = Math.max(-1.35, Math.min(1.45, cam.pitch + dy * 0.009));
    }
    redrawOnce();
  });
  function stopDrag(e) {
    if (dragging && dragging.id === e.pointerId) dragging = null;
  }
  canvas.addEventListener("pointerup", stopDrag);
  canvas.addEventListener("pointercancel", stopDrag);
  canvas.addEventListener("wheel", e => {
    e.preventDefault();
    cam.dist = Math.max(0.85, Math.min(11.0, cam.dist * (e.deltaY > 0 ? 1.12 : 0.89)));
    redrawOnce();
  }, { passive: false });
  canvas.addEventListener("dblclick", () => resetCam());

  function resetCam() {
    cam.yaw = -0.72; cam.pitch = 0.34; cam.dist = 3.6; cam.target = [0, 0, 0];
    redrawOnce();
  }

  let onAutoChange = null;
  const io = new IntersectionObserver(entries => {
    const e = entries[0];
    if (!e) return;
    if (e.boundingClientRect && (e.boundingClientRect.width > 0 || e.boundingClientRect.height > 0)) {
      visible = Boolean(e.isIntersecting);
    } else {
      visible = true;
    }
    if (visible) { schedule(); redrawOnce(); }
  }, { threshold: 0.0 });
  io.observe(canvas);

  const ro = new ResizeObserver(() => { resize(); renderFrame(performance.now(), true); });
  ro.observe(canvas);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && visible) schedule(); });

  renderFrame(performance.now(), true);
  schedule();

  return {
    setAutoRotate(v) { autoRotate = Boolean(v); if (autoRotate) schedule(); return autoRotate; },
    getAutoRotate() { return autoRotate; },
    setWireframe(v) { wireframe = Boolean(v); redrawOnce(); return wireframe; },
    getWireframe() { return wireframe; },
    resetCam,
    setOnAutoChange(fn) { onAutoChange = fn; },
    destroy() {
      if (rafId) cancelAnimationFrame(rafId);
      io.disconnect();
      ro.disconnect();
    },
  };
}

// ----------------------------------------------------------------------------- UI: Tarjeta 3D y Modal
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = String(text);
  return n;
}

async function fetchJsonSafe(url) {
  try {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) return null;
    return await r.json();
  } catch {
    return null;
  }
}

async function dispararAccionBlender(url, estadoEl) {
  if (estadoEl) estadoEl.textContent = "Abriendo…";
  try {
    const r = await fetch(url, { headers: { Accept: "application/json" } });
    const d = await r.json().catch(() => ({}));
    if (estadoEl) estadoEl.textContent = d.mensaje || (r.ok ? "Listo." : "No se pudo abrir.");
  } catch (err) {
    if (estadoEl) estadoEl.textContent = "Error: " + err.message;
  }
}

function crearVisorEnContenedor(stage, glbUrl, onFallback, accionesExtra = {}) {
  const wrap = el("div", "m3d-canvas-wrap");
  const canvas = el("canvas", "m3d-canvas");
  const loadBadge = el("div", "m3d-loading", "Cargando modelo 3D interactivo…");
  const controls = el("div", "m3d-hud");
  const hint = el("span", "m3d-hint", "Arrastra para girar · Rueda zoom · Shift+arrastra paneo");

  const bAuto = el("button", "m3d-chip-btn active", "↻ Giro"); bAuto.type = "button";
  const bWire = el("button", "m3d-chip-btn", "⊞ Malla"); bWire.type = "button";
  const bReset = el("button", "m3d-chip-btn", "◎ Centrar"); bReset.type = "button";
  controls.append(bAuto, bWire, bReset);
  if (accionesExtra.onExpand) {
    const bExp = el("button", "m3d-chip-btn", "⛶ Ampliar"); bExp.type = "button";
    bExp.addEventListener("click", accionesExtra.onExpand);
    controls.append(bExp);
  }
  wrap.append(canvas, loadBadge, controls, hint);
  stage.append(wrap);

  let ctrl = null;
  fetch(glbUrl + (glbUrl.includes("?") ? "&" : "?") + "inline=1", { cache: "no-store" })
    .then(r => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.arrayBuffer();
    })
    .then(buf => {
      const escena = parseGlb(buf);
      ctrl = montarVisorWebGL(canvas, escena);
      loadBadge.remove();
      ctrl.setOnAutoChange(v => bAuto.classList.toggle("active", v));
      bAuto.addEventListener("click", () => bAuto.classList.toggle("active", ctrl.setAutoRotate(!ctrl.getAutoRotate())));
      bWire.addEventListener("click", () => bWire.classList.toggle("active", ctrl.setWireframe(!ctrl.getWireframe())));
      bReset.addEventListener("click", () => ctrl.resetCam());
      accionesExtra.onReady?.(escena);
    })
    .catch(() => {
      wrap.remove();
      onFallback?.();
    });
  return () => ctrl?.destroy();
}

export function abrirModalVisor3D(proyecto) {
  let dlg = document.getElementById("m3d-modal");
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "m3d-modal";
    dlg.className = "m3d-modal";
    document.body.append(dlg);
  }
  dlg.replaceChildren();
  const box = el("div", "m3d-modal-box");
  const head = el("div", "m3d-modal-head");
  const title = el("strong", "", proyecto.titulo || "Modelo 3D");
  const closeBtn = el("button", "m3d-close-btn", "✕");
  closeBtn.type = "button";
  closeBtn.setAttribute("aria-label", "Cerrar visor 3D");
  head.append(title, closeBtn);

  const esFreeCAD = proyecto.programa === "freecad" || proyecto._prefijo === "freecad";
  const pref = esFreeCAD ? "/app/freecad" : "/app/blender";
  const stage = el("div", "m3d-modal-stage");
  const statusEl = el("small", "m3d-action-status");
  const foot = el("div", "m3d-actions");
  const bAbrir = el("button", "m3d-btn m3d-btn-primary", esFreeCAD ? "📐 Abrir en FreeCAD" : "🟠 Abrir en Blender");
  bAbrir.type = "button";
  bAbrir.addEventListener("click", () => dispararAccionBlender(`${pref}/abrir/${proyecto.carpeta}`, statusEl));
  const bCarpeta = el("button", "m3d-btn", "📁 Carpeta");
  bCarpeta.type = "button";
  bCarpeta.addEventListener("click", () => dispararAccionBlender(`${pref}/carpeta/${proyecto.carpeta}`, statusEl));
  foot.append(bAbrir, bCarpeta);
  if (proyecto.glb) {
    const aGlb = el("a", "m3d-btn", "⬇ GLB");
    aGlb.href = `${pref}/${proyecto.carpeta}/${proyecto.glb}`;
    aGlb.target = "_blank";
    foot.append(aGlb);
  }
  if (proyecto.stl) {
    const aStl = el("a", "m3d-btn", "⬇ STL (mm)");
    aStl.href = `${pref}/${proyecto.carpeta}/${proyecto.stl}`;
    aStl.target = "_blank";
    foot.append(aStl);
  }
  if (proyecto.blend) {
    const aBlend = el("a", "m3d-btn", "⬇ .blend");
    aBlend.href = `${pref}/${proyecto.carpeta}/${proyecto.blend}`;
    aBlend.target = "_blank";
    foot.append(aBlend);
  }
  if (proyecto.fcstd) {
    const aFc = el("a", "m3d-btn", "⬇ .FCStd");
    aFc.href = `${pref}/${proyecto.carpeta}/${proyecto.fcstd}`;
    aFc.target = "_blank";
    foot.append(aFc);
  }
  if (proyecto.step) {
    const aStep = el("a", "m3d-btn", "⬇ STEP");
    aStep.href = `${pref}/${proyecto.carpeta}/${proyecto.step}`;
    aStep.target = "_blank";
    foot.append(aStep);
  }
  foot.append(statusEl);
  box.append(head, stage, foot);
  dlg.append(box);

  let destroy = null;
  const cerrar = () => { destroy?.(); dlg.close(); };
  closeBtn.addEventListener("click", cerrar);
  dlg.addEventListener("close", () => destroy?.(), { once: true });

  if (proyecto.glb) {
    destroy = crearVisorEnContenedor(stage, `${pref}/${proyecto.carpeta}/${proyecto.glb}`, () => {
      if (proyecto.vista) {
        const img = el("img", "m3d-render-img");
        img.src = `${pref}/${proyecto.carpeta}/${proyecto.vista}`;
        img.alt = proyecto.titulo || "Vista previa";
        stage.append(img);
      }
    });
  } else if (proyecto.vista) {
    const img = el("img", "m3d-render-img");
    img.src = `${pref}/${proyecto.carpeta}/${proyecto.vista}`;
    img.alt = proyecto.titulo || "Vista previa";
    stage.append(img);
  }
  dlg.showModal();
}

function construirTarjetaChat(meta) {
  const esFreeCAD = meta.programa === "freecad" || meta._prefijo === "freecad";
  const pref = esFreeCAD ? "/app/freecad" : "/app/blender";
  const card = el("section", "m3d-card");
  card.dataset.carpeta = meta.carpeta;

  const head = el("div", "m3d-head");
  const titleBox = el("div", "m3d-title-box");
  const title = el("strong", "m3d-title", meta.titulo || (esFreeCAD ? "Modelo CAD en FreeCAD" : "Modelo 3D en Blender"));
  const badges = el("div", "m3d-badges");
  const addBadge = txt => { if (txt) badges.append(el("span", "m3d-badge", txt)); };
  if (esFreeCAD) {
    addBadge("CAD · FreeCAD " + (meta.freecad_version || "1.1.4"));
  } else {
    addBadge((meta.modo || "3d").toUpperCase() + (meta.blender_version ? " · Blender " + meta.blender_version.split(" ")[0] : ""));
  }
  if (meta.pipeline === "2-pasadas") addBadge("2 Pasadas");
  if (meta.objetos) addBadge(meta.objetos + (esFreeCAD ? " piezas" : " objetos"));
  if (meta.vertices) addBadge(Number(meta.vertices).toLocaleString("es-MX") + " vértices");
  if (meta.bbox_mm && meta.bbox_mm.x && meta.bbox_mm.y && meta.bbox_mm.z) {
    addBadge(`${Number(meta.bbox_mm.x).toFixed(0)} × ${Number(meta.bbox_mm.y).toFixed(0)} × ${Number(meta.bbox_mm.z).toFixed(0)} mm`);
  } else if (Array.isArray(meta.dimensiones) && meta.dimensiones.length >= 3 && meta.modo !== "2d") {
    addBadge(meta.dimensiones.slice(0, 3).map(v => Number(v).toFixed(2)).join(" × ") + " m");
  }
  titleBox.append(title, badges);

  const tabs = el("div", "m3d-tabs");
  const tiene3d = Boolean(meta.glb) && meta.modo !== "2d";
  const bTab3d = el("button", "m3d-tab" + (tiene3d ? " active" : ""), "🧊 3D Interactivo");
  bTab3d.type = "button";
  if (!tiene3d) bTab3d.classList.add("hidden");
  const bTabHd = el("button", "m3d-tab" + (!tiene3d ? " active" : ""), "📷 Render HD");
  bTabHd.type = "button";
  tabs.append(bTab3d, bTabHd);
  head.append(titleBox, tabs);

  const stage = el("div", "m3d-stage");
  const panel3d = el("div", "m3d-panel" + (tiene3d ? "" : " hidden"));
  const panelHd = el("div", "m3d-panel m3d-hd-panel" + (tiene3d ? " hidden" : ""));

  const vistas = (Array.isArray(meta.vistas) && meta.vistas.length ? meta.vistas.slice() : (meta.vista ? [meta.vista] : []));
  if (meta.pasada1?.hoja_referencia && !vistas.includes(meta.pasada1.hoja_referencia)) {
    vistas.push(meta.pasada1.hoja_referencia);
  }
  const nombresVista = {
    "vista-previa.png": "3/4 Hero",
    "vista-frontal.png": "Frontal",
    "vista-lateral.png": "Lateral",
    "vista-trasera.png": "Trasera",
    "pasada1-hoja-referencia.png": "Ref. Pasada 1",
  };
  const img = el("img", "m3d-render-img");
  img.alt = "Vista previa de " + (meta.titulo || "modelo");
  if (vistas.length) img.src = `${pref}/${meta.carpeta}/${vistas[0]}`;
  panelHd.append(img);

  if (vistas.length > 1) {
    const barV = el("div", "m3d-angles");
    vistas.forEach((v, idx) => {
      const b = el("button", "m3d-chip-btn" + (idx === 0 ? " active" : ""), nombresVista[v] || v);
      b.type = "button";
      b.addEventListener("click", () => {
        barV.querySelectorAll(".m3d-chip-btn").forEach(x => x.classList.remove("active"));
        b.classList.add("active");
        img.src = `${pref}/${meta.carpeta}/${v}`;
      });
      barV.append(b);
    });
    panelHd.append(barV);
  }

  const activarModo = modo3d => {
    panel3d.classList.toggle("hidden", !modo3d);
    panelHd.classList.toggle("hidden", modo3d);
    bTab3d.classList.toggle("active", modo3d);
    bTabHd.classList.toggle("active", !modo3d);
  };
  bTab3d.addEventListener("click", () => activarModo(true));
  bTabHd.addEventListener("click", () => activarModo(false));

  if (tiene3d) {
    crearVisorEnContenedor(
      panel3d,
      `${pref}/${meta.carpeta}/${meta.glb}`,
      () => { bTab3d.classList.add("hidden"); activarModo(false); },
      { onExpand: () => abrirModalVisor3D(meta) }
    );
  }
  stage.append(panel3d, panelHd);

  const actions = el("div", "m3d-actions");
  const statusEl = el("small", "m3d-action-status");
  const bAbrir = el("button", "m3d-btn m3d-btn-primary", esFreeCAD ? "📐 Abrir en FreeCAD" : "🟠 Abrir en Blender");
  bAbrir.type = "button";
  bAbrir.addEventListener("click", () => dispararAccionBlender(`${pref}/abrir/${meta.carpeta}`, statusEl));

  const bCarpeta = el("button", "m3d-btn", "📁 Carpeta");
  bCarpeta.type = "button";
  bCarpeta.addEventListener("click", () => dispararAccionBlender(`${pref}/carpeta/${meta.carpeta}`, statusEl));
  actions.append(bAbrir, bCarpeta);

  if (meta.glb) {
    const aGlb = el("a", "m3d-btn", "⬇ GLB");
    aGlb.href = `${pref}/${meta.carpeta}/${meta.glb}`;
    aGlb.target = "_blank";
    actions.append(aGlb);
  }
  if (meta.stl) {
    const aStl = el("a", "m3d-btn", "⬇ STL");
    aStl.href = `${pref}/${meta.carpeta}/${meta.stl}`;
    aStl.target = "_blank";
    actions.append(aStl);
  }
  if (meta.blend) {
    const aBlend = el("a", "m3d-btn", "⬇ .blend");
    aBlend.href = `${pref}/${meta.carpeta}/${meta.blend}`;
    aBlend.target = "_blank";
    actions.append(aBlend);
  }
  if (meta.fcstd) {
    const aFc = el("a", "m3d-btn", "⬇ .FCStd");
    aFc.href = `${pref}/${meta.carpeta}/${meta.fcstd}`;
    aFc.target = "_blank";
    actions.append(aFc);
  }
  if (meta.step) {
    const aStep = el("a", "m3d-btn", "⬇ STEP");
    aStep.href = `${pref}/${meta.carpeta}/${meta.step}`;
    aStep.target = "_blank";
    actions.append(aStep);
  }

  let codeBox = null;
  if (meta.script) {
    const bScript = el("button", "m3d-btn", "{ } Script");
    bScript.type = "button";
    bScript.addEventListener("click", async () => {
      if (!codeBox) {
        codeBox = el("pre", "m3d-code-box hidden");
        const codeEl = el("code", "", `Cargando ${meta.script}…`);
        codeBox.append(codeEl);
        card.append(codeBox);
        try {
          const r = await fetch(`${pref}/${meta.carpeta}/${meta.script}`, { cache: "no-store" });
          codeEl.textContent = r.ok ? await r.text() : "No se pudo leer el script.";
        } catch {
          codeEl.textContent = "Error al leer el script.";
        }
      }
      const abierto = codeBox.classList.toggle("hidden");
      bScript.classList.toggle("active", !abierto);
    });
    actions.append(bScript);
  }
  actions.append(statusEl);
  card.append(head, stage, actions);
  return card;
}

export async function mejorarTarjetas3D(container) {
  if (!container || container.dataset.matick3dDone === "1") return;
  const candidatos = new Map();

  for (const img of container.querySelectorAll('img[src^="/app/blender/"], img[src^="/app/freecad/"]')) {
    const m = img.getAttribute("src")?.match(CARPETA_RX);
    if (m) {
      const clave = `${m[1]}:${m[2]}`;
      candidatos.set(clave, { ...(candidatos.get(clave) || {}), _prefijo: m[1], programa: m[1], carpeta: m[2], vista: m[3], imgNode: img });
    }
  }
  for (const a of container.querySelectorAll('a[href^="/app/blender/"], a[href^="/app/freecad/"]')) {
    const href = a.getAttribute("href") || "";
    const m = href.match(CARPETA_RX);
    if (!m || m[2] === "abrir" || m[2] === "carpeta") continue;
    const clave = `${m[1]}:${m[2]}`;
    const entry = candidatos.get(clave) || { _prefijo: m[1], programa: m[1], carpeta: m[2] };
    const low = m[3].toLowerCase();
    if (low.endsWith(".glb")) entry.glb = m[3];
    if (low.endsWith(".stl")) entry.stl = m[3];
    if (low.endsWith(".blend")) entry.blend = m[3];
    if (low.endsWith(".fcstd")) entry.fcstd = m[3];
    if (low.endsWith(".step") || low.endsWith(".stp")) entry.step = m[3];
    entry.linkNodes = entry.linkNodes || [];
    entry.linkNodes.push(a);
    candidatos.set(clave, entry);
  }
  if (!candidatos.size) return;
  container.dataset.matick3dDone = "1";

  for (const base of candidatos.values()) {
    const pref = base._prefijo === "freecad" ? "/app/freecad" : "/app/blender";
    const metaRemota = await fetchJsonSafe(`${pref}/${base.carpeta}/meta.json`);
    const meta = metaRemota && typeof metaRemota === "object"
      ? { ...base, ...metaRemota, _prefijo: base._prefijo, programa: metaRemota.programa || base._prefijo, carpeta: base.carpeta }
      : { ...base, modo: base.glb ? "3d" : "2d", titulo: base.carpeta.replace(/-\d{8}-\d{6}$/, "").replace(/-/g, " ") };

    const card = construirTarjetaChat(meta);
    const pImg = base.imgNode?.closest("p");
    if (pImg) {
      pImg.replaceWith(card);
    } else if (base.imgNode) {
      base.imgNode.replaceWith(card);
    } else {
      container.prepend(card);
    }
    const pLinks = base.linkNodes?.[0]?.closest("p");
    if (pLinks && pLinks.querySelectorAll('a[href^="/app/blender/"], a[href^="/app/freecad/"]').length >= 2) {
      pLinks.remove();
    }
  }
}
