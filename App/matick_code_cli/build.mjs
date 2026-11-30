#!/usr/bin/env node
/**
 * Compilador nativo cero-dependencias para Matick Code v2.0.
 * 1) Verifica sintaxis de todos los módulos src/*.js con `node --check`.
 * 2) Empaqueta todos los módulos CommonJS en un solo bundle `dist/matick-code.cjs`.
 * 3) Genera `dist/sea-config.json` con `useCodeCache: true` y assets reales embebidos.
 * 4) Construye el ejecutable nativo autocontenido `C:\IA\Matick Studio LM\Matick Code.exe`
 *    mediante `node --build-sea` (Node.js v26 SEA nativo).
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

const CLI_DIR = __dirname;
const RAIZ_MATICK = path.resolve(CLI_DIR, "..", "..");
const SRC_DIR = path.join(CLI_DIR, "src");
const ASSETS_DIR = path.join(CLI_DIR, "assets");
const DIST_DIR = path.join(CLI_DIR, "dist");
const BUNDLE_PATH = path.join(DIST_DIR, "matick-code.cjs");
const SEA_CFG_PATH = path.join(DIST_DIR, "sea-config.json");
const SALIDA_EXE = path.join(RAIZ_MATICK, "Matick Code.exe");

const NODE_BIN = fs.existsSync(path.join(RAIZ_MATICK, "runtime", "node", "node.exe"))
  ? path.join(RAIZ_MATICK, "runtime", "node", "node.exe")
  : process.execPath;

fs.mkdirSync(DIST_DIR, { recursive: true });

// 1. Validar sintaxis de cada archivo fuente
const archivos = fs.readdirSync(SRC_DIR).filter((f) => f.endsWith(".js")).sort();
console.log(`[1/4] Validando sintaxis de ${archivos.length} módulos fuente...`);
for (const archivo of archivos) {
  const full = path.join(SRC_DIR, archivo);
  const chk = spawnSync(NODE_BIN, ["--check", full], { encoding: "utf8" });
  if (chk.status !== 0) {
    console.error(`Error de sintaxis en ${archivo}:\n${chk.stderr || chk.stdout}`);
    process.exit(1);
  }
}
console.log("      ✓ Todos los módulos pasaron node --check.");

// 2. Empaquetar módulos en un único CJS autocontenido con cargador determinista
console.log("[2/4] Generando bundle único dist/matick-code.cjs...");
const bloques = [];
for (const archivo of archivos) {
  const clave = `./${archivo}`;
  const codigo = fs.readFileSync(path.join(SRC_DIR, archivo), "utf8");
  bloques.push(
    `  ${JSON.stringify(clave)}: function(module, exports, require, __filename, __dirname) {\n` +
    `${codigo}\n` +
    `  }`
  );
}

const bundle = `"use strict";
// Matick Code v2.0 — Bundle generado por build.mjs (${new Date().toISOString()})
const __nativeRequire = require;
const __path = __nativeRequire("node:path");
const __modulos = {
${bloques.join(",\n")}
};
const __cache = Object.create(null);

function __resolver(spec) {
  if (__modulos[spec]) return spec;
  if (__modulos[spec + ".js"]) return spec + ".js";
  return null;
}

function __req(spec) {
  if (spec.startsWith("./") || spec.startsWith("../")) {
    const norm = "./" + spec.replace(/^(\\.\\.?\\/)+/, "");
    const clave = __resolver(norm);
    if (!clave) throw new Error("Módulo interno no encontrado en el bundle: " + spec);
    if (__cache[clave]) return __cache[clave].exports;
    const mod = { exports: {} };
    __cache[clave] = mod;
    const fakeDir = __path.dirname(process.execPath);
    const fakeFile = __path.join(fakeDir, clave);
    __modulos[clave](mod, mod.exports, __req, fakeFile, fakeDir);
    return mod.exports;
  }
  return __nativeRequire(spec);
}

__req("./index.js");
`;

fs.writeFileSync(BUNDLE_PATH, bundle, "utf8");
const chkBundle = spawnSync(NODE_BIN, ["--check", BUNDLE_PATH], { encoding: "utf8" });
if (chkBundle.status !== 0) {
  console.error(`Error de sintaxis en el bundle:\n${chkBundle.stderr || chkBundle.stdout}`);
  process.exit(1);
}
console.log(`      ✓ Bundle listo (${(fs.statSync(BUNDLE_PATH).size / 1024).toFixed(1)} KB).`);

// 3. Configurar SEA con assets reales de Matick Code
console.log("[3/4] Preparando configuración Node 26 SEA...");
const assets = {};
if (fs.existsSync(ASSETS_DIR)) {
  for (const f of fs.readdirSync(ASSETS_DIR)) {
    const full = path.join(ASSETS_DIR, f);
    if (fs.statSync(full).isFile()) assets[f] = full;
  }
}
const libPyDir = path.join(RAIZ_MATICK, "App", "cloud", "matick_cloud", "matick_code_lib", "matickcode");
if (fs.existsSync(libPyDir)) {
  for (const f of fs.readdirSync(libPyDir)) {
    if (f.endsWith(".py")) {
      assets[`matickcode/${f}`] = path.join(libPyDir, f);
    }
  }
}

const seaConfig = {
  main: BUNDLE_PATH,
  output: SALIDA_EXE,
  disableExperimentalSEAWarning: true,
  useSnapshot: false,
  useCodeCache: true,
  assets,
};
fs.writeFileSync(SEA_CFG_PATH, JSON.stringify(seaConfig, null, 2) + "\n", "utf8");

// 4. Compilar el ejecutable nativo Matick Code.exe
console.log(`[4/4] Compilando ejecutable nativo: ${SALIDA_EXE}...`);
const buildRes = spawnSync(NODE_BIN, [`--build-sea=${SEA_CFG_PATH}`], { encoding: "utf8" });
if (buildRes.status !== 0) {
  console.error(`Falló --build-sea:\n${buildRes.stderr || buildRes.stdout}`);
  process.exit(1);
}

const stat = fs.statSync(SALIDA_EXE);
console.log(`      ✓ Compilado: ${SALIDA_EXE} (${(stat.size / (1024 * 1024)).toFixed(2)} MB)`);
