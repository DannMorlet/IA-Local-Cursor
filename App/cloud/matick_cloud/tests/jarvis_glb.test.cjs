const assert = require("node:assert/strict");
const { test } = require("node:test");
const { parseGlb } = require("../web/jarvis-3d.js");

function makeTriangleGlb(nodes, sceneRoots, extraScenes = null) {
  const binary = Buffer.alloc(78);
  const positions = [0, 0, 0, 1, 0, 0, 0, 1, 0];
  const normals = [0, 0, 1, 0, 0, 1, 0, 0, 1];
  positions.forEach((value, index) => binary.writeFloatLE(value, index * 4));
  normals.forEach((value, index) => binary.writeFloatLE(value, 36 + index * 4));
  [0, 1, 2].forEach((value, index) => binary.writeUInt16LE(value, 72 + index * 2));

  const document = {
    asset: { version: "2.0" },
    scene: 0,
    scenes: extraScenes || [{ nodes: sceneRoots }],
    nodes,
    meshes: [{ primitives: [{ attributes: { POSITION: 0, NORMAL: 1 }, indices: 2, mode: 4 }] }],
    accessors: [
      { bufferView: 0, componentType: 5126, count: 3, type: "VEC3" },
      { bufferView: 1, componentType: 5126, count: 3, type: "VEC3" },
      { bufferView: 2, componentType: 5123, count: 3, type: "SCALAR" },
    ],
    bufferViews: [
      { buffer: 0, byteOffset: 0, byteLength: 36 },
      { buffer: 0, byteOffset: 36, byteLength: 36 },
      { buffer: 0, byteOffset: 72, byteLength: 6 },
    ],
    buffers: [{ byteLength: 78 }],
  };
  let json = Buffer.from(JSON.stringify(document), "utf8");
  const jsonPadded = Buffer.alloc((json.length + 3) & ~3, 0x20);
  json.copy(jsonPadded);
  const binPadded = Buffer.alloc((binary.length + 3) & ~3);
  binary.copy(binPadded);

  const total = 12 + 8 + jsonPadded.length + 8 + binPadded.length;
  const glb = Buffer.alloc(total);
  glb.writeUInt32LE(0x46546c67, 0);
  glb.writeUInt32LE(2, 4);
  glb.writeUInt32LE(total, 8);
  glb.writeUInt32LE(jsonPadded.length, 12);
  glb.writeUInt32LE(0x4e4f534a, 16);
  jsonPadded.copy(glb, 20);
  const binaryHeader = 20 + jsonPadded.length;
  glb.writeUInt32LE(binPadded.length, binaryHeader);
  glb.writeUInt32LE(0x004e4942, binaryHeader + 4);
  binPadded.copy(glb, binaryHeader + 8);
  return glb.buffer.slice(glb.byteOffset, glb.byteOffset + glb.byteLength);
}

test("applies parent and node transforms, including repeated mesh instances", () => {
  const buffer = makeTriangleGlb([
    { translation: [10, 0, 0], children: [1] },
    { mesh: 0, translation: [0, 2, 0], scale: [2, 1, 1] },
    { mesh: 0, translation: [-3, 0, 1] },
  ], [0, 2]);

  const parts = parseGlb(buffer);

  assert.equal(parts.length, 2);
  assert.deepEqual(Array.from(parts[0].pos), [10, 2, 0, 12, 2, 0, 10, 3, 0]);
  assert.deepEqual(Array.from(parts[1].pos), [-3, 0, 1, -2, 0, 1, -3, 1, 1]);
  assert.deepEqual(Array.from(parts[0].norm), [0, 0, 1, 0, 0, 1, 0, 0, 1]);
});
