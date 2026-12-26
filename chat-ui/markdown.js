/* Small Markdown renderer. Model output is untrusted: everything is escaped (quotes included)
   before any tag is added, and only http(s) links are turned into anchors. */
(function (root) {
  "use strict";
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const KEYWORDS = new Set(("function def return if else elif for while import from class const let var async await " +
    "new try except catch finally with as in of not and or is None null true false True False public private static " +
    "void int string bool echo print func type struct range defer switch case break continue select where").split(" "));
  const HASH = /^(py|python|sh|bash|shell|zsh|powershell|ps1|yaml|yml|toml|ruby|rb|r|dockerfile|make|)$/i;

  // One pass over the raw text. Running one regex after another would re-match the
  // class="..." attributes inserted by the previous step.
  function highlight(code, lang) {
    const hash = HASH.test(lang || "") || lang === "text";
    const re = new RegExp(
      "(" + (hash ? "(?<![^\\s])#[^\\n]*" : "\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?(?:\\*\\/|$)") + ")" +
      "|(\"(?:[^\"\\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\\n]|\\\\.)*'|`(?:[^`\\\\]|\\\\.)*`)" +
      "|(\\b\\d+(?:\\.\\d+)?\\b)|([A-Za-z_]\\w*)", "g");
    let out = "", last = 0, m;
    while ((m = re.exec(code))) {
      const cls = m[1] ? "tok-com" : m[2] ? "tok-str" : m[3] ? "tok-num" : KEYWORDS.has(m[4]) ? "tok-key" : "";
      out += esc(code.slice(last, m.index)) + (cls ? `<span class="${cls}">${esc(m[0])}</span>` : esc(m[0]));
      last = re.lastIndex;
    }
    return out + esc(code.slice(last));
  }

  const emphasis = (s) => s
    .replace(/\*\*([^\n]+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^\s*][^*\n]*?)\*(?![*\w])/g, "$1<em>$2</em>");

  function inline(src) {
    const held = [];
    const hold = (html) => `\u0000${held.push(html) - 1}\u0000`;
    const link = (url, label) => hold(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`);
    let s = src.replace(/\u0000/g, "")
      .replace(/(`+)([\s\S]+?)\1(?!`)/g, (_, t, c) => hold(`<code class="inline">${esc(c.trim())}</code>`))
      .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => link(url, emphasis(esc(label))))
      .replace(/https?:\/\/[^\s<>"'\u0000]*[^\s<>"'\u0000.,;:!?)\]*]/g, (url) => link(url, esc(url)));
    s = emphasis(esc(s)).replace(/\n/g, "<br>");
    // a held link label may itself contain held code
    for (let i = 0; i < 3 && s.includes("\u0000"); i++) s = s.replace(/\u0000(\d+)\u0000/g, (_, n) => held[+n]);
    return s;
  }

  const codeBlock = (code, lang) =>
    `<div class="codeblock"><div class="cb-head"><span>${esc(lang || "text")}</span>` +
    `<button type="button" class="cb-copy">copy</button></div><pre><code>${highlight(code, lang)}</code></pre></div>`;

  const FENCE = /^\s*(`{3,}|~{3,})\s*([\w+#.-]*)[^`]*$/;
  const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  const HR = /^\s*([-*_])(\s*\1){2,}\s*$/;
  const HEAD = /^(#{1,6})\s+(.*?)\s*#*$/;
  const SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
  const isTable = (a, b) => a.includes("|") && b !== undefined && b.includes("-") && b.includes("|") && SEP.test(b);
  const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));

  function list(lines, i) {
    const first = ITEM.exec(lines[i]), indent = first[1].length, ordered = /\d/.test(first[2]);
    const items = [];
    while (i < lines.length) {
      const m = ITEM.exec(lines[i]);
      if (m && !HR.test(lines[i]) && m[1].length <= indent + 1) {
        if (m[1].length < indent || /\d/.test(m[2]) !== ordered) break;
        items.push([m[3]]); i++;
      } else if (!lines[i].trim()) {
        // a blank line continues the list only if more of the list follows
        const next = lines[i + 1];
        const nm = next && ITEM.exec(next);
        const more = next && (/^\s/.test(next) && next.trim() ? next.search(/\S/) > indent
          : nm && nm[1].length === indent && /\d/.test(nm[2]) === ordered);
        if (!more) break;
        items[items.length - 1].push(""); i++;
      } else if (lines[i].search(/\S/) > indent) {
        items[items.length - 1].push(lines[i]); i++;
      } else break;
    }
    const start = ordered ? parseInt(first[2], 10) : 1;
    const html = items.map((it) => {
      const rest = it.slice(1);
      const pad = Math.min(...rest.filter((l) => l.trim()).map((l) => l.search(/\S/)), 99);
      const inner = blocks([it[0]].concat(rest.map((l) => l.slice(pad))));
      return `<li>${inner.replace(/^<p>([\s\S]*?)<\/p>/, "$1")}</li>`;
    }).join("");
    return [ordered ? `<ol${start !== 1 ? ` start="${start}"` : ""}>${html}</ol>` : `<ul>${html}</ul>`, i];
  }

  function blocks(lines) {
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const l = lines[i];
      let m;
      if (!l.trim()) { i++; continue; }
      if ((m = FENCE.exec(l))) {
        const code = [], close = new RegExp("^\\s*" + m[1][0] + "{" + m[1].length + ",}\\s*$");
        for (i++; i < lines.length && !close.test(lines[i]); i++) code.push(lines[i]);
        i++;                                   // an unclosed fence is normal while streaming
        out.push(codeBlock(code.join("\n"), m[2]));
      } else if ((m = HEAD.exec(l))) {
        const n = Math.min(m[1].length, 3);
        out.push(`<h${n}>${inline(m[2])}</h${n}>`); i++;
      } else if (HR.test(l)) { out.push("<hr>"); i++; }
      else if (/^\s*>/.test(l)) {
        const q = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
        out.push(`<blockquote>${blocks(q)}</blockquote>`);
      } else if (isTable(l, lines[i + 1])) {
        const head = cells(l), rows = [];
        for (i += 2; i < lines.length && lines[i].includes("|") && lines[i].trim(); i++) rows.push(cells(lines[i]));
        out.push("<table><thead><tr>" + head.map((c) => `<th>${c}</th>`).join("") + "</tr></thead><tbody>" +
          rows.map((r) => "<tr>" + r.map((c) => `<td>${c}</td>`).join("") + "</tr>").join("") + "</tbody></table>");
      } else if (ITEM.test(l)) {
        const [html, next] = list(lines, i);
        out.push(html); i = next;
      } else {
        const p = [l.trim()];
        for (i++; i < lines.length; i++) {
          const n = lines[i];
          if (!n.trim() || FENCE.test(n) || HEAD.test(n) || HR.test(n) || /^\s*>/.test(n) || ITEM.test(n) ||
              isTable(n, lines[i + 1])) break;
          p.push(n.trim());
        }
        out.push(`<p>${inline(p.join("\n"))}</p>`);
      }
    }
    return out.join("\n");
  }

  const render = (src) => blocks(String(src).replace(/\r\n?/g, "\n").replace(/\t/g, "    ").split("\n"));

  // Some models write <think>...</think> in the reply instead of using the reasoning field.
  function splitThinking(text) {
    let think = "";
    const body = text.replace(/<think>([\s\S]*?)(?:<\/think>|$)/gi, (_, t) => { think += t; return ""; });
    return { think: think.trim(), body: body.trimStart() };
  }

  const api = { render, inline, highlight, esc, splitThinking };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Markdown = api;
})(typeof window !== "undefined" ? window : globalThis);
