// Markdown seguro para los mensajes de Matick (chat y mascota). Primero escapa TODO el HTML;
// luego aplica formato: títulos, negritas, cursivas, código, bloques de código, listas, citas, tablas,
// líneas y enlaces http(s). Nunca ejecuta HTML que venga del modelo.
const esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");

function enLinea(t) {
  const codigos = [];
  t = t.replace(/`([^`\n]+)`/g, (_, c) => { codigos.push(c); return "\u0000" + (codigos.length - 1) + "\u0000"; });
  // Imágenes y enlaces internos de Matick (vista previa de Excel, abrir archivo): solo rutas /app/ propias.
  t = t.replace(/!\[([^\]\n]*)\]\((\/app\/[A-Za-z0-9._\/%-]+\.png)\)/g, (_, alt, url) => '<img class="md-img" src="' + url + '" alt="' + alt + '" loading="lazy">');
  t = t.replace(/\[([^\]\n]+)\]\((\/app\/[A-Za-z0-9._\/%-]+)\)/g, (_, txt, url) => '<a class="md-app" href="' + url + '" target="_blank">' + txt + "</a>");
  t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, txt, url) => '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + txt + "</a>");
  t = t.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, (_, pre, url) => pre + '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + url + "</a>");
  t = t.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
  t = t.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>").replace(/(^|[^_\w])_([^_\n]+)_(?!\w)/g, "$1<em>$2</em>");
  t = t.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  return t.replace(/\u0000(\d+)\u0000/g, (_, i) => "<code>" + codigos[+i] + "</code>");
}

export function markdownAHtml(fuente) {
  const lineas = esc(String(fuente || "")).replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let i = 0;
  while (i < lineas.length) {
    const l = lineas[i];
    const cerca = l.match(/^\s*```\s*([\w+-]*)\s*$/);
    if (cerca) {                                   // bloque de código
      const buf = []; i++;
      while (i < lineas.length && !/^\s*```\s*$/.test(lineas[i])) buf.push(lineas[i++]);
      i++;
      out.push('<pre class="md-code"' + (cerca[1] ? ' data-lang="' + cerca[1] + '"' : "") + "><code>" + buf.join("\n") + "</code></pre>");
      continue;
    }
    const h = l.match(/^(#{1,4})\s+(.+)$/);
    if (h) { out.push("<h" + (h[1].length + 2) + ' class="md-h">' + enLinea(h[2]) + "</h" + (h[1].length + 2) + ">"); i++; continue; }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(l)) { out.push('<hr class="md-hr">'); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lineas.length && /^\s*\|?\s*:?-{3,}/.test(lineas[i + 1])) {   // tabla
      const celdas = x => x.trim().replace(/^\||\|$/g, "").split("|").map(c => enLinea(c.trim()));
      const cab = celdas(l); i += 2;
      const filas = [];
      while (i < lineas.length && /^\s*\|.*\|\s*$/.test(lineas[i])) filas.push(celdas(lineas[i++]));
      out.push('<div class="md-tabla"><table><thead><tr>' + cab.map(c => "<th>" + c + "</th>").join("") + "</tr></thead><tbody>" +
        filas.map(f => "<tr>" + f.map(c => "<td>" + c + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>");
      continue;
    }
    if (/^\s*&gt;\s?/.test(l)) {                   // cita
      const buf = [];
      while (i < lineas.length && /^\s*&gt;\s?/.test(lineas[i])) buf.push(enLinea(lineas[i++].replace(/^\s*&gt;\s?/, "")));
      out.push('<blockquote class="md-cita">' + buf.join("<br>") + "</blockquote>");
      continue;
    }
    const li = l.match(/^\s*([-*+•]|\d+[.)])\s+(.+)$/);
    if (li) {                                      // listas (con viñeta o numeradas)
      const ordenada = /\d/.test(li[1]); const items = [];
      while (i < lineas.length) {
        const m = lineas[i].match(/^\s*([-*+•]|\d+[.)])\s+(.+)$/);
        if (!m || /\d/.test(m[1]) !== ordenada) break;
        const tarea = m[2].match(/^\[( |x|X)\]\s+(.*)$/);
        items.push(tarea ? '<li class="md-tarea"><span class="md-check' + (tarea[1] !== " " ? " hecho" : "") + '"></span>' + enLinea(tarea[2]) + "</li>" : "<li>" + enLinea(m[2]) + "</li>");
        i++;
      }
      out.push((ordenada ? "<ol" : "<ul") + ' class="md-lista">' + items.join("") + (ordenada ? "</ol>" : "</ul>"));
      continue;
    }
    if (!l.trim()) { i++; continue; }
    const buf = [];
    while (i < lineas.length && lineas[i].trim() && !/^(#{1,4}\s|\s*```|\s*([-*+•]|\d+[.)])\s|\s*&gt;)/.test(lineas[i]) && !/^\s*\|.*\|\s*$/.test(lineas[i])) buf.push(enLinea(lineas[i++]));
    out.push('<p class="md-p">' + buf.join("<br>") + "</p>");
  }
  return out.join("");
}

// Texto plano sin marcas (para el globo de escritorio de Mini-Clare y la voz).
export function markdownATexto(fuente) {
  return String(fuente || "").replace(/```[\s\S]*?```/g, " ").replace(/`([^`]+)`/g, "$1").replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1").replace(/(^|\s)[*_]([^*_\n]+)[*_]/g, "$1$2").replace(/^#{1,6}\s+/gm, "").replace(/^\s*>\s?/gm, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/^\s*[-*+]\s+/gm, "• ").replace(/\s+/g, " ").trim();
}
