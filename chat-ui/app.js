/* Local chat. Vanilla JS, no dependencies. Talks only to the server that delivered the page. */
(() => {
  "use strict";
  const PRESETS = window.CHAT_PRESETS;
  const { render, esc, splitThinking } = window.Markdown;
  const $ = (id) => document.getElementById(id);

  /* ---------------------------------------------------------------- storage */
  const KEY_SETTINGS = "localchat.settings.v2", KEY_CHATS = "localchat.chats.v2";
  const DEFAULTS = { temperature: 0.7, maxTokens: 2048, theme: "dark", presetId: PRESETS[0].id };
  const read = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
  function write(k, v) {
    try { localStorage.setItem(k, JSON.stringify(v)); }
    catch { notice("Browser storage is full. Delete old chats to keep saving."); }
  }
  const post = async (url, data) => {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
    const out = await res.json().catch(() => null);
    if (!res.ok) throw new Error(out?.error?.message || `Server error ${res.status}`);
    return out;
  };
  let settings = { ...DEFAULTS, ...read(KEY_SETTINGS, {}) };
  let chats = read(KEY_CHATS, []);
  if (!Array.isArray(chats)) chats = [];
  const saveChats = () => write(KEY_CHATS, chats.filter((c) => c.messages.length));

  /* ------------------------------------------------------------------ state
     A message: {role, content, think?, note?, warning?, sources?, error?, stats?}. Only role + content of messages
     without an error go back to the model: no reasoning, notes or error text. */
  let current = null;
  let live = null;     // {chat, msg, abort, node} while a reply is streaming
  let server = { state: "checking" };

  const preset = (id) => PRESETS.find((p) => p.id === id) || PRESETS[0];

  function openChat(chat) {
    current = chat;
    $("preset").value = preset(chat.presetId).id;
    drawSources();
    $("sidebar").classList.remove("open");
    drawSidebar(); drawMessages(); drawComposer();
  }
  function newChat() {
    let c = chats.find((x) => !x.messages.length);      // reuse an empty chat, do not pile them up
    if (!c) {
      c = { id: crypto.randomUUID(), title: "New chat", presetId: settings.presetId, messages: [] };
      chats.unshift(c);
    }
    c.presetId = settings.presetId;
    c.docs = c.web = false;
    openChat(c);
    $("input").focus();
  }
  function deleteChat(c) {
    if (!confirm(`Delete "${c.title}"?`)) return;
    if (live && live.chat === c) live.abort.abort();
    chats = chats.filter((x) => x !== c);
    saveChats();
    if (c !== current) return drawSidebar();
    if (chats.length) openChat(chats[0]); else newChat();
  }

  /* ---------------------------------------------------------------- drawing */
  function drawSidebar() {
    const box = $("chatList");
    box.replaceChildren(...chats.map((c) => {
      const row = document.createElement("div");
      row.className = "chat-item" + (c === current ? " active" : "");
      const open = document.createElement("button");
      open.type = "button"; open.className = "ci-title";
      open.textContent = (live && live.chat === c ? "● " : "") + c.title;
      open.onclick = () => openChat(c);
      const del = document.createElement("button");
      del.type = "button"; del.className = "ci-del"; del.textContent = "✕";
      del.setAttribute("aria-label", "Delete chat " + c.title);
      del.onclick = () => deleteChat(c);
      row.append(open, del);
      return row;
    }));
  }

  const IDEAS = [
    ["docs", "Ask my documents", "Reports, policies, notes, with sources", ""],
    ["triage", "Review a scan or log", "What matters first, and why", "Review this output and list what matters first:\n\n"],
    ["report", "Write a finding", "Impact, evidence and fix", "Write a finding from these notes:\n\n"],
    ["summarise", "Summarise a text", "Paste an article or notes", "Summarise this text:\n\n"],
  ];
  function drawWelcome() {
    const w = document.createElement("div");
    w.className = "welcome";
    w.innerHTML = "<h1>What can I help with?</h1><p>Runs on this laptop. Your messages stay on it.</p><div class='suggest'></div>";
    for (const [mode, title, sub, text] of IDEAS) {
      const b = document.createElement("button");
      b.type = "button";
      b.innerHTML = `<b>${esc(title)}</b><span>${esc(sub)}</span>`;
      b.onclick = () => {
        if (mode === "docs") { if (docs.length) { current.docs = true; drawSources(); $("input").focus(); } else showDocs(true); return; }
        setPreset(mode);
        const i = $("input");
        i.value = text; grow(); i.focus(); i.setSelectionRange(text.length, text.length);
      };
      w.lastElementChild.append(b);
    }
    $("messagesInner").replaceChildren(w);
  }

  function drawMessages() {
    if (live) live.node = null;
    if (!current.messages.length) return drawWelcome();
    $("messagesInner").replaceChildren(...current.messages.map(messageNode));
    scrollDown(true);
  }

  function messageNode(msg) {
    const n = document.createElement("div");
    n.className = "msg " + msg.role;
    n.innerHTML = `<div class="avatar" aria-hidden="true">${msg.role === "user" ? "Y" : "A"}</div><div class="body">
      <div class="who">${msg.role === "user" ? "You" : "Assistant"}</div>
      <details class="reasoning" hidden><summary>Reasoning</summary><div class="r-body"></div></details>
      <div class="content"></div><div class="progress" hidden></div><div class="warning" hidden></div>
      <details class="sources" hidden><summary></summary><ol></ol></details><div class="note" hidden></div><div class="msg-actions"></div></div>`;
    if (live && live.msg === msg) live.node = n;
    fill(n, msg);
    return n;
  }

  // Updates parts in place, so an opened "Reasoning" box stays open while text streams in.
  function fill(n, msg) {
    const isLive = !!live && live.msg === msg;
    const content = n.querySelector(".content");
    if (msg.role === "user") content.textContent = msg.content;
    else content.innerHTML = render(msg.content);
    if (msg.sources) linkCitations(content, msg.sources.length);
    const prog = n.querySelector(".progress");
    prog.hidden = !(isLive && (live.status || !msg.content));
    prog.textContent = isLive ? live.status || "Thinking" : "";
    const warn = n.querySelector(".warning");
    warn.hidden = !msg.warning;
    warn.textContent = msg.warning || "";
    const src = n.querySelector(".sources");
    src.hidden = !msg.sources;
    if (msg.sources && !src.dataset.done) { src.dataset.done = "1"; fillSources(src, msg.sources); }
    const r = n.querySelector(".reasoning");
    r.hidden = !msg.think;
    if (msg.think) r.querySelector(".r-body").textContent = msg.think;
    const note = n.querySelector(".note");
    note.hidden = !(msg.note || msg.error);
    note.classList.toggle("bad", !!msg.error);
    note.textContent = msg.error || msg.note || "";
    if (isLive) return;

    const actions = n.querySelector(".msg-actions");
    const add = (label, fn) => {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = label; b.onclick = () => fn(b);
      actions.append(b);
    };
    actions.replaceChildren();
    if (msg.content) add("copy", (b) => copy(b, msg.content));
    const list = current.messages, at = list.indexOf(msg);
    if (msg.role === "assistant" && at === list.length - 1) add(msg.error ? "try again" : "regenerate", regenerate);
    if (msg.role === "user" && at >= list.length - 2) add("edit", () => editLast(at));
    if (msg.stats) { const s = document.createElement("span"); s.textContent = msg.stats; actions.append(s); }
  }

  // Turn [1] and [1, 2] in the visible text into buttons that open the source.
  function linkCitations(root, count) {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), nodes = [];
    while (walk.nextNode()) if (!walk.currentNode.parentElement.closest("code, a")) nodes.push(walk.currentNode);
    for (const t of nodes) {
      if (!/\[\d+(\s*,\s*\d+)*\]/.test(t.data)) continue;
      const frag = document.createDocumentFragment();
      for (const part of t.data.split(/(\[\d+(?:\s*,\s*\d+)*\])/)) {
        if (!/^\[[\d\s,]+\]$/.test(part)) { frag.append(part); continue; }
        for (const num of part.match(/\d+/g)) {
          if (+num < 1 || +num > count) { frag.append(`[${num}]`); continue; }
          const b = document.createElement("button");
          b.type = "button"; b.className = "cite"; b.textContent = num; b.dataset.n = num;
          b.setAttribute("aria-label", "Open source " + num);
          frag.append(b);
        }
      }
      t.replaceWith(frag);
    }
  }
  function fillSources(box, list) {
    box.querySelector("summary").textContent = `${list.length} source${list.length === 1 ? "" : "s"}`;
    box.querySelector("ol").replaceChildren(...list.map((s) => {
      const li = document.createElement("li"), head = document.createElement("div"), text = document.createElement("p");
      li.dataset.n = s.n; head.className = "s-title";
      if (/^https?:\/\//.test(s.url || "")) {
        const a = document.createElement("a");
        a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer"; a.textContent = s.title;
        head.append(a, " " + new URL(s.url).hostname);
      } else head.textContent = `${s.title}, part ${s.part}`;
      text.textContent = s.text;
      li.append(head, text);
      return li;
    }));
  }

  function drawComposer() {
    const b = $("sendBtn");
    b.classList.toggle("stop", !!live);
    b.textContent = live ? "■" : "➤";
    b.title = live ? "Stop" : "Send";
    b.setAttribute("aria-label", b.title);
    $("preset").disabled = !!live && live.chat === current;
  }

  let stick = true;    // follow new text only while the user is at the bottom
  $("messages").addEventListener("scroll", () => {
    const m = $("messages");
    stick = m.scrollHeight - m.scrollTop - m.clientHeight < 60;
  });
  function scrollDown(force) {
    if (force) stick = true;
    if (stick) $("messages").scrollTop = $("messages").scrollHeight;
  }

  async function copy(btn, text) {
    const old = btn.textContent;
    try { await navigator.clipboard.writeText(text); btn.textContent = "copied"; }
    catch { btn.textContent = "copy failed"; }
    setTimeout(() => { btn.textContent = old; }, 1200);
  }
  $("messagesInner").addEventListener("click", (e) => {
    const cite = e.target.closest(".cite");
    if (cite) {
      const box = cite.closest(".body").querySelector(".sources"), li = box.querySelector(`li[data-n="${cite.dataset.n}"]`);
      box.open = true;
      box.querySelectorAll("li.hit").forEach((x) => x.classList.remove("hit"));
      li.classList.add("hit"); li.scrollIntoView({ block: "center" });
      return;
    }
    const b = e.target.closest(".cb-copy");
    if (b) copy(b, b.closest(".codeblock").querySelector("code").textContent);
  });

  let noticeTimer;
  function notice(text) {
    $("notice").textContent = text;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { $("notice").textContent = ""; }, 6000);
  }

  /* ---------------------------------------------------------------- sending */
  function send() {
    const text = $("input").value.trim();
    if (!text) return;
    if (live) return notice("Wait for the current reply, or press Stop.");
    current.messages.push({ role: "user", content: text });
    if (current.messages.length === 1) current.title = text.replace(/\s+/g, " ").slice(0, 40);
    $("input").value = ""; grow();
    reply(current);
  }
  function regenerate() {
    if (live) return;
    current.messages.pop();
    reply(current);
  }
  function editLast(at) {
    if (live) return;
    $("input").value = current.messages[at].content;
    current.messages.length = at;
    saveChats(); drawMessages(); grow(); $("input").focus();
  }

  function payload(chat) {
    const messages = [], sys = preset(chat.presetId).prompt;
    if (sys) messages.push({ role: "system", content: sys });
    for (const m of chat.messages) {
      if (m.role === "assistant" && (m.error || !m.content)) { messages.pop(); continue; }  // drop failed pair
      messages.push({ role: m.role, content: m.content });
    }
    return { messages, temperature: settings.temperature, max_tokens: settings.maxTokens, docs: !!chat.docs, web: !!chat.web };
  }

  async function reply(chat) {
    const body = payload(chat);
    const msg = { role: "assistant", content: "" };
    chat.messages.push(msg);
    chats = [chat, ...chats.filter((c) => c !== chat)];
    const run = live = { chat, msg, abort: new AbortController(), node: null, status: "" };
    saveChats(); drawSidebar(); drawMessages(); drawComposer();

    const t0 = performance.now();
    let raw = "", think = "", info = null, frame = 0;
    const update = () => {
      frame = 0;
      const part = splitThinking(raw);
      msg.content = part.body;
      msg.think = (think + part.think).trim() || undefined;
      if (run.node) { fill(run.node, msg); scrollDown(); }
    };
    const handle = (line) => {
      if (!line.startsWith("data:")) return;
      const ev = JSON.parse(line.slice(5));
      if (ev.error) throw new Error(ev.error);
      if (ev.status !== undefined) run.status = ev.status;
      if (ev.sources) msg.sources = ev.sources;
      if (ev.reset) raw = "";
      if (ev.think) think += ev.think;
      if (ev.delta) raw += ev.delta;
      if (ev.warning) msg.warning = (msg.warning ? msg.warning + " " : "") + ev.warning;
      if (ev.done) info = ev.done;
    };

    try {
      const r = await fetch("/api/chat", { method: "POST", signal: run.abort.signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) {
        const e = await r.json().catch(() => null);
        throw new Error(e?.error?.message || `Server error ${r.status}`);
      }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        buf += done ? dec.decode() : dec.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = done ? "" : lines.pop();
        lines.forEach((l) => handle(l.trim()));
        if (!frame) frame = requestAnimationFrame(update);   // at most one redraw per frame
        if (done) break;
      }
      if (!info) throw new Error("The connection closed before the reply was finished.");
      if (info.finish === "length") msg.note = "Stopped at the length limit. Raise it in Settings, or ask to continue.";
    } catch (err) {
      if (err.name === "AbortError") msg.note = "Stopped.";
      else msg.error = err instanceof TypeError ? "The chat server is not reachable. Run: llm chat" : err.message;
    }
    if (frame) cancelAnimationFrame(frame);
    update();
    if (!msg.content && !msg.error && !msg.note) msg.error = "The model returned an empty reply.";
    const secs = (performance.now() - t0) / 1000;
    if (info?.tokens) msg.stats = `${info.tokens} tokens · ${info.tps ? info.tps.toFixed(0) + " tok/s · " : ""}${secs.toFixed(1)}s`;
    live = null;
    if (run.node) fill(run.node, msg);
    saveChats(); drawSidebar(); drawComposer();
    if (chat === current) { drawEditButtons(); scrollDown(); }
    if (msg.error) checkStatus();
  }
  // The user message above a finished reply gets its "edit" button back.
  function drawEditButtons() {
    const nodes = $("messagesInner").children, list = current.messages;
    for (let i = Math.max(0, list.length - 4); i < list.length; i++) if (nodes[i]) fill(nodes[i], list[i]);
  }

  /* ----------------------------------------------------------------- status */
  async function checkStatus() {
    try { server = await (await fetch("/api/status")).json(); } catch { server = { state: "unreachable" }; }
    const ready = server.state === "ready";
    $("statusDot").className = "dot " + (ready ? "ok" : server.state === "loading" ? "wait" : "bad");
    $("statusText").textContent = ready ? `${server.model} · ${Math.round(server.context / 1024)}K`
      : server.state === "loading" ? "model is loading" : "model is not running";
    $("status").title = ready ? `Mode: ${server.mode}` : "Start it with: llm chat";
  }

  /* -------------------------------------------------------------- documents */
  let docs = [];
  function drawSources() {
    for (const k of ["docs", "web"]) $(k + "Toggle").setAttribute("aria-pressed", String(!!current[k]));
    $("docsToggle").textContent = docs.length ? `Documents (${docs.length})` : "Documents";
  }
  function drawDocs(list) {
    docs = list;
    $("docList").replaceChildren(...docs.map((d) => {
      const li = document.createElement("li"), name = document.createElement("span"), b = document.createElement("button");
      name.textContent = d.name; name.title = `${d.passages} passages`;
      b.type = "button"; b.className = "btn"; b.textContent = "Remove"; b.setAttribute("aria-label", "Remove " + d.name);
      b.onclick = async () => { try { drawDocs(await post("/api/docs/delete", { id: d.id })); } catch (e) { docMsg(e.message, true); } };
      li.append(name, b);
      return li;
    }));
    $("docEmpty").hidden = docs.length > 0;
    if (!docs.length) chats.forEach((c) => { c.docs = false; });
    if (current) drawSources();
  }
  const docMsg = (t, bad) => { $("docStatus").textContent = t; $("docStatus").classList.toggle("bad", !!bad); };
  const base64 = (file) => new Promise((ok, no) => {
    const r = new FileReader();
    r.onload = () => ok(r.result.slice(r.result.indexOf(",") + 1));
    r.onerror = () => no(new Error("The browser could not read this file."));
    r.readAsDataURL(file);
  });
  async function addFiles(files) {
    let added = 0;
    const failed = [];
    for (const f of files) {
      docMsg(`Reading ${f.name}`);
      try {
        if (f.size > 10 * 1024 * 1024) throw new Error("Files can be up to 10 MB.");
        drawDocs(await post("/api/docs", { name: f.name, data: await base64(f) }));
        added++;
      } catch (e) { failed.push(`${f.name}: ${e.message}`); }
    }
    if (added) { current.docs = true; drawSources(); saveChats(); }
    docMsg(failed.length ? failed.join(" ") : added ? "Ready. Documents is on for this chat." : "", failed.length > 0);
    $("docFile").value = "";
  }
  function showDocs(on) {
    $("docsModal").classList.toggle("show", on);
    if (on) { docMsg(""); $("docFile").focus(); } else $("input").focus();
  }

  /* --------------------------------------------------------------- controls */
  function setPreset(id) {
    current.presetId = settings.presetId = $("preset").value = id;
    write(KEY_SETTINGS, settings); saveChats();
  }
  function grow() {
    const i = $("input");
    i.style.height = "auto"; i.style.height = Math.min(i.scrollHeight, 220) + "px";
  }
  const applyTheme = () => document.documentElement.setAttribute("data-theme", settings.theme);
  const clamp = (v, lo, hi, d) => { const n = parseFloat(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; };

  function showSettings(on) {
    $("settingsModal").classList.toggle("show", on);
    if (!on) return $("input").focus();
    $("setTemp").value = settings.temperature;
    $("setMaxTokens").value = settings.maxTokens;
    $("setTemp").focus();
  }
  function saveSettings() {
    settings.temperature = clamp($("setTemp").value, 0, 2, DEFAULTS.temperature);
    settings.maxTokens = Math.round(clamp($("setMaxTokens").value, 64, 32768, DEFAULTS.maxTokens));
    write(KEY_SETTINGS, settings);
    showSettings(false);
  }

  $("preset").append(...PRESETS.map((p) => new Option(p.name, p.id)));
  $("preset").onchange = () => setPreset($("preset").value);
  $("newChat").onclick = newChat;
  $("sendBtn").onclick = () => (live ? live.abort.abort() : send());
  $("input").addEventListener("input", grow);
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  $("themeBtn").onclick = () => {
    settings.theme = settings.theme === "dark" ? "light" : "dark";
    write(KEY_SETTINGS, settings); applyTheme();
  };
  $("docsToggle").onclick = () => {
    if (!docs.length) return showDocs(true);
    current.docs = !current.docs; drawSources(); saveChats();
  };
  $("webToggle").onclick = () => { current.web = !current.web; drawSources(); saveChats(); };
  $("docsBtn").onclick = () => showDocs(true);
  $("docsClose").onclick = () => showDocs(false);
  $("docsModal").onclick = (e) => { if (e.target === $("docsModal")) showDocs(false); };
  $("docFile").onchange = () => addFiles([...$("docFile").files]);
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    if (e.dataTransfer.files.length) { showDocs(true); addFiles([...e.dataTransfer.files]); }
  });
  $("settingsBtn").onclick = () => showSettings(true);
  $("settingsCancel").onclick = () => showSettings(false);
  $("settingsSave").onclick = saveSettings;
  $("settingsModal").onclick = (e) => { if (e.target === $("settingsModal")) showSettings(false); };
  document.addEventListener("keydown", (e) => { if (e.key !== "Escape") return;
    if ($("settingsModal").classList.contains("show")) showSettings(false);
    if ($("docsModal").classList.contains("show")) showDocs(false);
  });
  $("burger").onclick = () => $("sidebar").classList.toggle("open");
  window.addEventListener("pagehide", saveChats);       // keep a half-finished reply

  applyTheme();
  for (const c of chats) {                              // reply interrupted by closing the tab
    const last = c.messages[c.messages.length - 1];
    if (last && last.role === "assistant" && !last.content && !last.error && !last.note) last.error = "Interrupted.";
  }
  newChat();
  fetch("/api/docs").then((r) => r.json()).then(drawDocs).catch(() => {});
  checkStatus();
  setInterval(checkStatus, 15000);
})();
