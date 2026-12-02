const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const htmlPath = process.env.MATICK_INDEX_HTML || path.join(__dirname, '../web/index.html');
const webAssetDir = process.env.MATICK_WEB_ASSET_DIR || path.dirname(htmlPath);
const serverPath = process.env.MATICK_SERVER_PY || path.join(__dirname, '../server.py');
const html = fs.readFileSync(htmlPath, 'utf8');
const navCss = fs.readFileSync(path.join(path.dirname(htmlPath), 'navegacion-principal.css'), 'utf8');
const server = fs.readFileSync(serverPath, 'utf8');
const capture = (pattern, message) => {
  const found = html.match(pattern);
  assert.ok(found, message);
  return found[1];
};

test('deja Chat y Trabajo como los únicos modos en el menú izquierdo', () => {
  const sidebar = capture(/<aside class="sidebar">([\s\S]*?)<\/aside>/, 'falta la barra lateral');
  const modes = capture(/<div class="mode-switch"[^>]*>([\s\S]*?)<\/div>/, 'falta el selector Chat/Trabajo');
  assert.ok(sidebar.includes('class="mode-switch"'), 'Chat y Trabajo deben vivir en la barra lateral');
  assert.deepEqual([...modes.matchAll(/class="mode-tab"/g)].length, 2);
  assert.match(modes, /data-view="chat"/);
  assert.match(modes, /data-view="workspace"/);
  assert.doesNotMatch(modes, /externos|webview|nube/i);
});

test('pone API, Nube IA y Vista web en los accesos del lado izquierdo', () => {
  const shortcuts = capture(/<nav id="left-shortcuts-nav"[^>]*>([\s\S]*?)<\/nav>/, 'faltan los accesos principales izquierdos');
  assert.match(shortcuts, /data-view="externos"[^>]*>[\s\S]*?<span[^>]*>\s*API<\/span>/);
  assert.match(shortcuts, /id="nube-nav"[^>]*data-externo=/);
  assert.match(shortcuts, /Nube IA/);
  assert.match(shortcuts, /data-view="webview"/);
  assert.match(shortcuts, /Vista web/);
  const toolbar = capture(/<header class="toolbar">([\s\S]*?)<\/header>/, 'falta la barra superior');
  assert.doesNotMatch(toolbar, /mode-switch|api-monitor-open|nube-matick|webview-tab/);
});

test('conserva el monitor en la vista API y evita duplicar accesos', () => {
  const apiView = capture(/<section class="view[^>]*id="view-externos"[^>]*>([\s\S]*?)<\/section>/, 'falta la vista API');
  assert.match(apiView, /id="api-monitor-open"/);
  assert.equal((html.match(/id="nube-nav"/g) || []).length, 1);
  assert.equal((html.match(/id="api-monitor-open"/g) || []).length, 1);
});

test('mantiene accesibles los modos y accesos laterales en ventanas angostas', () => {
  assert.match(html, /navegacion-principal\.css\?v=\d+/);
  assert.match(navCss, /@media\s*\(max-width:\s*840px\)[\s\S]*?\.sidebar\s*\{\s*display:\s*flex;/);
  assert.match(navCss, /@media\s*\(max-width:\s*520px\)[\s\S]*?grid-template-columns:\s*38px 138px minmax\(0,\s*1fr\)/);
});

test('publica el CSS de navegación en la carpeta que sirve la app', () => {
  const stylesheet = html.match(/href="\/app\/navegacion-principal\.css(?:\?[^\"]*)?"/);
  assert.ok(stylesheet, 'el HTML debe enlazar el CSS de navegación');
  const servedCssPath = path.join(webAssetDir, 'navegacion-principal.css');
  assert.ok(fs.existsSync(servedCssPath), `falta el CSS servido por Matick: ${servedCssPath}`);
  assert.match(fs.readFileSync(servedCssPath, 'utf8'), /\.nav-nube\s*\{\s*display:\s*flex\s*!important;/);
});

test('incluye el CSS nuevo en la lista de recursos que entrega el servidor local', () => {
  const assetRoute = server.match(/["']\/app\/navegacion-principal\.css["']\s*:\s*\(\s*["']navegacion-principal\.css["']\s*,\s*["']text\/css; charset=utf-8["']\s*\)/);
  assert.ok(assetRoute, 'el servidor local debe publicar navegacion-principal.css');
});
