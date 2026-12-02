const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const webDir = path.join(__dirname, '../web');
const html = require('node:fs').readFileSync(path.join(webDir, 'index.html'), 'utf8');
const navCss = require('node:fs').readFileSync(path.join(webDir, 'navegacion-principal.css'), 'utf8');
const server = require('node:fs').readFileSync(path.join(__dirname, '../server.py'), 'utf8');

test('el menú deja desplazarse por toda la navegación y muestra completos los nombres largos', () => {
  assert.match(navCss, /#side-tools-nav\s*\{[^}]*flex:\s*1\s+1\s+[^;]+;[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto;/s);
  const labelRules = navCss.match(/#side-tools-nav\s+\.nav\s*>\s*span\s*\{([^}]+)\}/s);
  assert.ok(labelRules, 'faltan estilos específicos para leer las etiquetas del menú');
  assert.match(labelRules[1], /white-space:\s*normal;/);
  assert.match(labelRules[1], /overflow-wrap:\s*anywhere;/);
});

test('Chat y Trabajo usan el espacio superior de la referencia', () => {
  assert.match(navCss, /#view-chat:not\(\.hidden\)\s*\{[^}]*padding-top:\s*12px;/s);
});

test('el cuadro de escritura de Inicio y Chat permanece centrado y limitado al área útil', () => {
  const centered = navCss.match(/body #view-workspace > \.home-center,\s*body #view-chat \.conversation,\s*body #view-chat \.composer\s*\{([^}]+)\}/s);
  assert.ok(centered, 'Inicio, conversación y cuadro de escritura deben compartir una columna centrada');
  assert.match(centered[1], /width:\s*min\(100%,\s*1120px\);/);
  assert.match(centered[1], /max-width:\s*1120px;/);
  assert.match(centered[1], /margin-inline:\s*auto;/);
});

test('los controles del cuadro de escritura se acomodan en varias filas sin encimarse', () => {
  const bottom = navCss.match(/body #view-chat \.composer-bottom\s*\{([^}]+)\}/s);
  const controls = navCss.match(/body #view-chat \.composer-controls\s*\{([^}]+)\}/s);
  assert.ok(bottom && controls, 'faltan reglas de distribución del compositor de Chat');
  assert.match(bottom[1], /flex-wrap:\s*wrap;/);
  assert.match(controls[1], /min-width:\s*0;/);
  assert.match(controls[1], /flex-wrap:\s*wrap;/);
  assert.match(controls[1], /gap:\s*8px;/);
});

test('en ventanas compactas se reserva el centro para escribir y se oculta el panel lateral derecho', () => {
  const compact = navCss.slice(navCss.lastIndexOf('@media (max-width: 1100px)'));
  assert.ok(compact, 'falta un acomodo para ventanas donde el panel central se comprime');
  assert.match(compact, /grid-template-columns:\s*53px 210px minmax\(0,\s*1fr\);/);
  assert.match(compact, /\.rightbar\s*\{\s*display:\s*none;/);
});

test('carga el controlador de Mini Clare y Mini Leon desde el servidor local', () => {
  assert.match(html, /mini_chats\.mjs\?v=\d{8}-[a-z0-9]+/);
  assert.ok(/["']\/app\/mini_chats\.mjs["']\s*:\s*\(\s*["']mini_chats\.mjs["']\s*,\s*["']text\/javascript; charset=utf-8["']\s*\)/.test(server), 'el servidor debe publicar el controlador de chats mini');
});

test('cada chat mini se puede plegar y desplegar, y ambos se pliegan al comenzar Trabajo', async () => {
  const { instalarControlesMiniChat } = await import(pathToFileURL(path.join(webDir, 'mini_chats.mjs')).href);
  class FakeClassList {
    values = new Set();
    toggle(name, force) {
      const enabled = force === undefined ? !this.values.has(name) : Boolean(force);
      if (enabled) this.values.add(name); else this.values.delete(name);
      return enabled;
    }
    contains(name) { return this.values.has(name); }
  }
  class FakeButton {
    dataset = {};
    attributes = {};
    listeners = {};
    className = '';
    type = '';
    textContent = '';
    setAttribute(name, value) { this.attributes[name] = String(value); }
    addEventListener(name, callback) { this.listeners[name] = callback; }
    click() { this.listeners.click?.({ preventDefault() {}, stopPropagation() {} }); }
  }
  class FakeIdentity {
    children = [];
    appendChild(child) { this.children.push(child); }
    querySelector(selector) {
      return selector.includes('data-mini-chat-toggle') ? this.children.find(child => child.dataset.miniChatToggle === 'true') || null : null;
    }
  }
  class FakeCard {
    constructor(name) { this.dataset = { mascota: name }; this.classList = new FakeClassList(); this.identity = new FakeIdentity(); }
    querySelector(selector) { return selector === '.mascota-presencia-identidad' ? this.identity : null; }
  }
  const cards = [new FakeCard('Mini Clare'), new FakeCard('Mini Leon')];
  const documentRef = {
    body: {},
    createElement: () => new FakeButton(),
    querySelectorAll: selector => selector === '.mascotas-presencia-pareja .mascota-presencia[data-mascota]' ? cards : []
  };
  class FakeMutationObserver { constructor(callback) { this.callback = callback; } observe() {} disconnect() {} }
  const listeners = {};
  const windowRef = { addEventListener(name, callback) { listeners[name] = callback; } };

  const controller = instalarControlesMiniChat({ documentRef, windowRef, MutationObserverRef: FakeMutationObserver });
  const buttons = cards.map(card => card.identity.children[0]);
  assert.equal(buttons.length, 2);
  buttons[0].click();
  assert.equal(cards[0].classList.contains('mini-chat-colapsado'), true);
  assert.equal(buttons[0].attributes['aria-expanded'], 'false');
  buttons[0].click();
  assert.equal(cards[0].classList.contains('mini-chat-colapsado'), false);

  listeners['matick:work-start']();
  assert.equal(cards.every(card => card.classList.contains('mini-chat-colapsado')), true);
  assert.equal(buttons.every(button => button.attributes['aria-expanded'] === 'false'), true);
  buttons[1].click();
  assert.equal(cards[1].classList.contains('mini-chat-colapsado'), false);
  controller.actualizar();
  assert.equal(cards[1].classList.contains('mini-chat-colapsado'), false, 'respeta la reapertura manual durante Trabajo');
  const nuevaTarjeta = new FakeCard('Mini Leon');
  cards.push(nuevaTarjeta);
  controller.actualizar();
  assert.equal(nuevaTarjeta.classList.contains('mini-chat-colapsado'), true, 'pliega también tarjetas nuevas durante Trabajo');
  controller.disconnect();
});

test('el compositor de Trabajo se centra dentro de su área visible real', () => {
  assert.match(html, /<section(?=[^>]*id="view-workspace")(?=[^>]*class="[^"]*homepage)[^>]*>/);
  const center = navCss.match(/body #view-workspace\s*>\s*\.home-center\s*\{([^}]+)\}/s);
  assert.ok(center, 'el centro debe apuntar a la vista real de Trabajo, no a un id inexistente');
  assert.match(center[1], /flex:\s*0 1 1120px;/);
  assert.match(center[1], /align-self:\s*center;/);
  assert.match(center[1], /align-self:\s*center;/);
  const composer = navCss.match(/body #view-workspace #home-form\s*\{([^}]+)\}/s);
  assert.ok(composer, 'el cuadro de Trabajo debe ocupar el ancho útil de su columna centrada');
  assert.match(composer[1], /width:\s*100%;/);
  assert.match(composer[1], /max-width:\s*100%;/);
});

test('en ventana compacta el panel flotante cede espacio al cuadro de escritura', () => {
  const compact = navCss.slice(navCss.lastIndexOf('@media (max-width: 1100px)'));
  assert.match(compact, /body\.v-compacto\s+\.shell\s*\{[^}]*grid-template-columns:[^;]*!important/s);
  assert.match(compact, /body\.v-compacto\s+\.rightbar\s*\{[^}]*display:\s*none\s*!important/s);
});

test('al abrir el panel derecho en ventana mediana, ocupa su propia columna y no tapa el compositor', () => {
  const compactPanel = navCss.match(/@media\s*\(min-width:\s*841px\)\s*and\s*\(max-width:\s*1230px\)\s*\{([\s\S]*)$/);
  assert.ok(compactPanel, 'falta el acomodo de paneles para ventanas medianas');
  assert.match(compactPanel[1], /body\.v-compacto\.v-panel\s+\.shell\s*\{[^}]*grid-template-columns:\s*53px\s+210px\s+minmax\(0,\s*1fr\)\s+minmax\(210px,\s*25vw\)/s);
  assert.match(compactPanel[1], /body\.v-compacto\.v-panel\s+\.rightbar\s*\{[^}]*position:\s*static[^}]*grid-column:\s*4/s);
  assert.match(compactPanel[1], /body\.v-compacto:not\(\.v-panel\)\s+\.rightbar\s*\{[^}]*display:\s*none/s);
});

test('las barras de herramientas bajan de fila y conservan espacio entre controles', () => {
  const bar = navCss.match(/body #view-workspace #home-form \.pro-bar,\s*body #view-chat #chat-form \.pro-bar\s*\{([^}]+)\}/s);
  const left = navCss.match(/body #view-workspace #home-form \.pro-left,\s*body #view-chat #chat-form \.pro-left\s*\{([^}]+)\}/s);
  const right = navCss.match(/body #view-workspace #home-form \.pro-right,\s*body #view-chat #chat-form \.pro-right\s*\{([^}]+)\}/s);
  assert.ok(bar && left && right, 'Trabajo y Chat deben compartir barras responsivas');
  assert.match(bar[1], /flex-wrap:\s*wrap;/);
  assert.match(left[1], /min-width:\s*0;/);
  assert.match(left[1], /overflow:\s*visible;/);
  assert.match(right[1], /flex-wrap:\s*wrap;/);
  assert.match(right[1], /white-space:\s*normal;/);
});

test('Trabajo coloca la insignia arriba y mantiene el editor centrado en todos los temas', () => {
  const workspace = navCss.match(/body #view-workspace\.homepage\s*\{([^}]+)\}/s);
  const badge = navCss.match(/body #view-workspace\s*>\s*\.morlet-view-badge\s*\{([^}]+)\}/s);
  assert.ok(workspace && badge, 'la vista debe tener una columna propia y la insignia centrada');
  assert.match(workspace[1], /flex-direction:\s*column;/);
  assert.match(workspace[1], /align-items:\s*center;/);
  assert.match(badge[1], /align-self:\s*center;/);
});
