"use strict";

// ---------------------------------------------------------------- helpers
const $ = (s) => document.querySelector(s);
const api = async (path, opts = {}) => {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
  }
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = (typeof j.detail === "string" && j.detail) || j.error || msg; } catch (_) {}
    throw new Error(msg);
  }
  return r.json();
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let toastTimer;
function toast(msg, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), ms);
}
const fmtMin = (s) => {
  if (s == null) return "";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
};
// Distinct, readable ink colours for characters' lines.
const PALETTE = ["#9A3B2E", "#2F5F8A", "#6A4C93", "#276B4E", "#8A5416", "#7A3E6E", "#3D6B6B", "#8A5A2B", "#4A5D9A", "#6A5A18", "#A23E61", "#356E3A"];

// ------------------------------------------------------------------ state
const S = {
  view: "splash",
  book: null,        // book meta
  ci: 0,             // chapter shown
  chapter: null,     // chapter data
  pos: { ci: 0, bi: 0 },   // block being played
  playing: false,
  cast: null,
  voices: [],
  colors: {},
  castVersion: 0,
  startOffset: 0,
  rate: 1,
};
const A = [$("#audio-a"), $("#audio-b")];
let cur = 0; // index of the active <audio>
const preloaded = [null, null]; // key "ci:bi:v" each element holds

// ----------------------------------------------------------------- splash
// Shown each time the app opens. Launch app (or Enter) goes to the library.
// A book dropped here, or opened on the Desktop icon, skips past it.
async function showSplash() {
  S.view = "splash";
  $("#splash").hidden = false;
  $("#library").hidden = true;
  $("#reader").hidden = true;
  $("#player").hidden = true;
  $("#top").hidden = true;
  $("#launch-app").focus();
  try {
    const { books } = await api("/api/books");
    const going = books.find((b) => b.percent > 0);   // most recent first
    const drop = "You can also drop a PDF on this screen to start straight away.";
    let line = drop;
    if (books.length) {
      const count = books.length === 1 ? "1 book in your library" : `${books.length} books in your library`;
      const where = going ? ` Launch app to continue ${going.title} (${going.percent < 1 ? "just started" : `${Math.round(going.percent)}% heard`}).` : "";
      line = `${count}.${where} ${drop}`;
    }
    if (S.view === "splash") $("#splash-foot").textContent = line;
  } catch (_) {}
}
function leaveSplash() {
  $("#splash").hidden = true;
  $("#top").hidden = false;
}
$("#launch-app").addEventListener("click", () => showLibrary());

// "How it works": from the splash, or from the top bar at any time.
function openHow() {
  $("#how-launch").hidden = S.view !== "splash";
  $("#how").showModal();
  $("#how .how-body").scrollTop = 0;
}
$("#splash-how").addEventListener("click", openHow);
$("#open-how").addEventListener("click", openHow);
$("#how").addEventListener("close", () => {
  if ($("#how").returnValue === "launch" && S.view === "splash") showLibrary();
  else if (S.view === "splash") $("#splash-how").focus();
});

// ---------------------------------------------------------------- library
async function showLibrary() {
  pause();
  leaveSplash();
  S.view = "library";
  S.book = null;
  $("#library").hidden = false;
  $("#reader").hidden = true;
  $("#player").hidden = true;
  $("#top-title").textContent = "";
  await refreshLibrary();
}

async function refreshLibrary() {
  const data = await api("/api/books");
  const shelf = $("#shelf");
  $("#shelf-title").hidden = !data.books.length;
  shelf.innerHTML = data.books.map((b) => `
    <div class="book" data-id="${b.id}">
      <h3 data-open="${b.id}">${esc(b.title)}</h3>
      <div class="meta">${b.pages} pages · ${b.chapters} chapters · ${b.percent}% read${b.audio_mb ? ` · audio ${b.audio_mb} MB` : ""}</div>
      <div class="bar"><div class="bar-fill" style="width:${b.percent}%"></div></div>
      <div class="actions">
        <button class="primary" data-open="${b.id}">${b.percent > 0 ? "Continue" : "Start reading"}</button>
        ${b.audio_mb ? `<button class="ghost" data-del-audio="${b.id}" title="Free disk space; text and voices are kept">Delete audio</button>` : ""}
        <button class="ghost" data-remove="${b.id}">Remove</button>
      </div>
    </div>`).join("");
  const imp = $("#imports");
  imp.innerHTML = data.importing.map((j) => `
    <div class="import ${j.error ? "failed" : ""}">
      <strong>${esc(j.name || "PDF")}</strong> — ${esc(j.error || j.stage)}${j.total && !j.error ? ` · page ${j.done} of ${j.total}` : ""}
      ${j.error ? "" : `<div class="bar"><div class="bar-fill" style="width:${j.total ? (100 * j.done) / j.total : 5}%"></div></div>`}
    </div>`).join("");
}

$("#shelf").addEventListener("click", async (e) => {
  const t = e.target.closest("[data-open],[data-del-audio],[data-remove]");
  if (!t) return;
  if (t.dataset.open) return openBook(t.dataset.open);
  if (t.dataset.delAudio) {
    if (!confirm("Delete this book's rendered audio? The text, your place and the voices are kept; audio is made again when you listen.")) return;
    try { await api(`/api/books/${t.dataset.delAudio}/audio`, { method: "DELETE" }); toast("Audio deleted"); }
    catch (err) { toast(err.message); }
    refreshLibrary();
  }
  if (t.dataset.remove) {
    if (!confirm("Remove this book from Voz? Its audio and your place in it are deleted. The PDF itself is not touched.")) return;
    try { await api(`/api/books/${t.dataset.remove}`, { method: "DELETE" }); toast("Book removed"); }
    catch (err) { toast(err.message); }
    refreshLibrary();
  }
});

// --------------------------------------------------------------- uploads
async function uploadFile(file) {
  if (!file || !/\.pdf$/i.test(file.name)) { toast("That isn't a PDF."); return; }
  if (S.view !== "library") await showLibrary();
  const imp = $("#imports");
  const row = document.createElement("div");
  row.className = "import";
  row.innerHTML = `<strong>${esc(file.name)}</strong> — Copying… <div class="bar"><div class="bar-fill"></div></div>`;
  imp.prepend(row);
  const fd = new FormData();
  fd.append("file", file);
  const id = await new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/books");
    x.upload.onprogress = (ev) => { if (ev.lengthComputable) row.querySelector(".bar-fill").style.width = `${(100 * ev.loaded) / ev.total}%`; };
    x.onload = () => {
      try {
        const d = JSON.parse(x.responseText);
        x.status < 300 ? resolve(d.id) : reject(new Error(d.detail || "Upload failed"));
      } catch (err) { reject(err); }
    };
    x.onerror = () => reject(new Error("Upload failed"));
    x.send(fd);
  }).catch((err) => { row.classList.add("failed"); row.innerHTML = `<strong>${esc(file.name)}</strong> — ${esc(err.message)}`; return null; });
  if (id) waitForImport(id);
}

async function waitForImport(id) {
  for (;;) {
    let j;
    try { j = await api(`/api/books/${id}/import`); } catch (_) { j = { stage: "Ready" }; }
    if (S.view === "library") refreshLibrary();
    if (j.error) { toast(j.error, 8000); return; }
    if (j.stage === "Ready") return openBook(id, true);
    await new Promise((r) => setTimeout(r, 700));
  }
}

const dz = $("#drop-zone");
$("#file-input").addEventListener("change", (e) => { if (e.target.files[0]) uploadFile(e.target.files[0]); e.target.value = ""; });
let dragDepth = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("#drag-overlay").hidden = false; dz.classList.add("over"); });
window.addEventListener("dragleave", (e) => { e.preventDefault(); if (--dragDepth <= 0) { dragDepth = 0; $("#drag-overlay").hidden = true; dz.classList.remove("over"); } });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dragDepth = 0;
  $("#drag-overlay").hidden = true;
  dz.classList.remove("over");
  const files = [...(e.dataTransfer?.files || [])].filter((f) => /\.pdf$/i.test(f.name));
  if (!files.length) return toast("Drop a PDF file.");
  files.forEach(uploadFile);
});

// ------------------------------------------------------------------ book
async function openBook(id, fresh = false) {
  const meta = await api(`/api/books/${id}`);
  S.book = meta;
  S.view = "reader";
  leaveSplash();
  $("#library").hidden = true;
  $("#reader").hidden = false;
  $("#player").hidden = false;
  $("#top-title").textContent = meta.title;
  const p = meta.progress || { chapter: 0, block: 0 };
  S.pos = { ci: p.chapter || 0, bi: p.block || 0 };
  S.startOffset = p.offset || 0;
  S.rate = p.rate || 1;
  $("#speed").value = String(S.rate);
  renderChapterList();
  await loadCast();
  await showChapter(S.pos.ci, S.pos.bi);
  api(`/api/books/${id}/focus`, { json: { chapter: S.pos.ci, block: S.pos.bi } }).catch(() => {});
  if (meta.empty_pages > meta.pages / 10) toast(`${meta.empty_pages} pages have no text (pictures or scans) and are skipped.`, 6000);
  if (fresh) toast(`Ready: ${meta.chapters.length} chapters. Press play.`);
  updateWhere();
}

function renderChapterList() {
  const modes = S.cast?.chapter_modes || {};
  $("#chapters").innerHTML = S.book.chapters.map((c, i) => `
    <button data-ch="${i}" class="${i === S.ci ? "on" : ""}" title="${esc(c.title)}">${esc(c.title)}${modes[i] === "ai" ? '<span class="ai-tag" title="Speakers found by AI">●</span>' : ""}</button>`).join("");
}
$("#chapters").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ch]");
  if (!b) return;
  const ci = +b.dataset.ch;
  if (S.playing) playFrom(ci, 0);
  else { S.pos = { ci, bi: 0 }; S.startOffset = 0; showChapter(ci, 0); saveProgress(); updateWhere(); focusServer(); }
});

async function showChapter(ci, bi = 0) {
  const ch = await api(`/api/books/${S.book.id}/chapters/${ci}`);
  S.ci = ci;
  S.chapter = ch;
  document.querySelectorAll("#chapters button").forEach((b) => b.classList.toggle("on", +b.dataset.ch === ci));
  $("#chapters button.on")?.scrollIntoView({ block: "nearest" });
  const page = $("#page");
  const parts = [`<h1>${esc(ch.title)}</h1>`];
  for (const para of ch.paragraphs) {
    if (para[0]?.h) continue;
    parts.push("<p>" + para.map((s) => {
      if (s.q === null || s.q === undefined) return `<span class="s" data-b="${s.b}">${esc(s.t)}</span> `;
      const who = ch.speakers[s.q];
      const col = who ? colorFor(who) : "";
      return `<span class="s q" data-b="${s.b}" data-q="${s.q}" ${col ? `style="--qc:${col}"` : ""} title="${esc(who || "Narrator")}">${esc(s.t)}</span> `;
    }).join("") + "</p>");
  }
  if (ch.paragraphs.length <= 1) parts.push('<div class="empty">This chapter has no text.</div>');
  page.innerHTML = parts.join("");
  page.scrollTop = 0;
  highlight(bi, true);
}

function colorFor(name) {
  if (!(name in S.colors)) S.colors[name] = PALETTE[Object.keys(S.colors).length % PALETTE.length];
  return S.colors[name];
}

function highlight(bi, scroll) {
  const page = $("#page");
  page.querySelectorAll("span.now").forEach((el) => el.classList.remove("now"));
  if (S.pos.ci !== S.ci) return;
  const els = page.querySelectorAll(`span[data-b="${bi}"]`);
  els.forEach((el) => el.classList.add("now"));
  if (scroll && els[0]) {
    const r = els[0].getBoundingClientRect();
    const pr = page.getBoundingClientRect();
    if (r.top < pr.top + 60 || r.bottom > pr.bottom - 120) els[0].scrollIntoView({ block: "center", behavior: "smooth" });
  }
}

$("#page").addEventListener("click", (e) => {
  const s = e.target.closest("span.s");
  if (!s) return;
  playFrom(S.ci, +s.dataset.b);
});

// ---------------------------------------------------------------- player
const nblocks = (ci) => S.book.chapters[ci]?.nblocks || 0;
function nextPos(p) {
  if (p.bi + 1 < nblocks(p.ci)) return { ci: p.ci, bi: p.bi + 1 };
  for (let c = p.ci + 1; c < S.book.chapters.length; c++) if (nblocks(c)) return { ci: c, bi: 0 };
  return null;
}
function prevPos(p) {
  if (p.bi > 0) return { ci: p.ci, bi: p.bi - 1 };
  for (let c = p.ci - 1; c >= 0; c--) if (nblocks(c)) return { ci: c, bi: nblocks(c) - 1 };
  return null;
}
const keyOf = (p) => `${p.ci}:${p.bi}:${S.castVersion}`;
const urlOf = (p) => `/api/books/${S.book.id}/audio/${p.ci}/${p.bi}?v=${S.castVersion}`;

function load(el, idx, p) {
  const k = keyOf(p);
  if (preloaded[idx] !== k) {
    preloaded[idx] = k;
    el.src = urlOf(p);
    el.load();
  }
}

// Each request to play gets a ticket. Pause, or a newer request, cancels it, so audio
// that finishes loading after you pressed pause (or jumped again) never starts by itself.
let playTicket = 0;
async function playFrom(ci, bi, offset = 0) {
  if (!S.book) return;
  const ticket = ++playTicket;
  S.pos = { ci, bi };
  S.startOffset = offset;
  S.playing = true;
  if (ci !== S.ci) await showChapter(ci, bi);
  if (ticket !== playTicket || !S.playing) return;
  highlight(bi, true);
  updateWhere();
  focusServer();
  const el = A[cur];
  setWaiting(true);
  load(el, cur, S.pos);
  el.playbackRate = S.rate;
  const tryPlay = () => {
    if (ticket !== playTicket || !S.playing) return;   // paused or replaced meanwhile
    try { el.currentTime = S.startOffset || 0; } catch (_) {}
    S.startOffset = 0;
    el.play().catch(() => {});
  };
  if (el.readyState >= 2) tryPlay();
  else el.addEventListener("canplay", tryPlay, { once: true });
  preloadNext();
  setPlayIcon();
  saveProgress();
}

function preloadNext() {
  const n = nextPos(S.pos);
  if (n) load(A[1 - cur], 1 - cur, n);
}

function pause() {
  S.playing = false;
  playTicket++;
  A.forEach((a) => a.pause());
  setPlayIcon();
  setWaiting(false);
  if (S.book) saveProgress();
}

function setPlayIcon() { $("#play-icon").textContent = S.playing ? "❚❚" : "▶"; }
function setWaiting(w) { $("#play").classList.toggle("wait", w && S.playing); }

A.forEach((el, idx) => {
  el.addEventListener("playing", () => { if (idx === cur) setWaiting(false); });
  el.addEventListener("waiting", () => { if (idx === cur) setWaiting(true); });
  el.addEventListener("ended", () => {
    if (idx !== cur || !S.playing) return;
    const n = nextPos(S.pos);
    if (!n) { pause(); toast("The end."); return; }
    cur = 1 - cur;
    S.pos = n;
    if (n.ci !== S.ci) showChapter(n.ci, n.bi);
    highlight(n.bi, true);
    updateWhere();
    const next = A[cur];
    load(next, cur, n);
    next.playbackRate = S.rate;
    next.play().catch(() => {});
    if (next.readyState < 3) setWaiting(true);
    preloadNext();
    saveProgress();
    focusServer();
  });
  el.addEventListener("error", () => {
    if (idx !== cur || !S.playing) { preloaded[idx] = null; return; }
    // the server answered 503 (still rendering) or failed: try again
    preloaded[idx] = null;
    setTimeout(() => { if (S.playing) playFrom(S.pos.ci, S.pos.bi); }, 2500);
  });
});

$("#play").addEventListener("click", () => {
  if (S.playing) return pause();
  const el = A[cur];
  if (preloaded[cur] === keyOf(S.pos) && el.currentTime > 0 && !el.ended && el.readyState >= 2) {
    // resume where we paused
    S.playing = true;
    el.playbackRate = S.rate;
    el.play().catch(() => {});
    setPlayIcon();
    return;
  }
  playFrom(S.pos.ci, S.pos.bi, S.startOffset || 0);
});
$("#back").addEventListener("click", () => {
  const el = A[cur];
  if (S.playing && el.currentTime > 3) return playFrom(S.pos.ci, S.pos.bi);
  const p = prevPos(S.pos);
  if (p) S.playing ? playFrom(p.ci, p.bi) : moveTo(p);
});
$("#fwd").addEventListener("click", () => { const n = nextPos(S.pos); if (n) S.playing ? playFrom(n.ci, n.bi) : moveTo(n); });
$("#prev-chapter").addEventListener("click", () => {
  const ci = S.pos.bi > 1 ? S.pos.ci : Math.max(0, S.pos.ci - 1);
  S.playing ? playFrom(ci, 0) : moveTo({ ci, bi: 0 });
});
$("#next-chapter").addEventListener("click", () => {
  const ci = Math.min(S.book.chapters.length - 1, S.pos.ci + 1);
  S.playing ? playFrom(ci, 0) : moveTo({ ci, bi: 0 });
});
async function moveTo(p) {
  S.pos = p;
  S.startOffset = 0;
  if (p.ci !== S.ci) await showChapter(p.ci, p.bi);
  highlight(p.bi, true);
  updateWhere();
  saveProgress();
  focusServer();
}
$("#speed").addEventListener("change", (e) => {
  S.rate = +e.target.value;
  A.forEach((a) => (a.playbackRate = S.rate));
  saveProgress();
});
document.addEventListener("keydown", (e) => {
  if (S.view !== "reader" || e.target.closest("input,select,textarea,dialog")) return;
  if (e.code === "Space") { e.preventDefault(); $("#play").click(); }
  if (e.code === "ArrowRight") $("#fwd").click();
  if (e.code === "ArrowLeft") $("#back").click();
});

let lastFocus = "";
function focusServer() {
  if (!S.book) return;
  const k = `${S.book.id}:${S.pos.ci}:${S.pos.bi}`;
  if (k === lastFocus) return;
  lastFocus = k;
  api(`/api/books/${S.book.id}/focus`, { json: { chapter: S.pos.ci, block: S.pos.bi } }).catch(() => {});
}

let saveTimer = 0;
function saveProgress() {
  if (!S.book) return;
  const now = Date.now();
  if (now - saveTimer < 1500) return;
  saveTimer = now;
  const offset = preloaded[cur] === keyOf(S.pos) ? A[cur].currentTime || 0 : 0;
  api(`/api/books/${S.book.id}/progress`, { method: "PUT", json: { chapter: S.pos.ci, block: S.pos.bi, offset, rate: S.rate } }).catch(() => {});
}
setInterval(() => { if (S.playing) { saveTimer = 0; saveProgress(); } }, 5000);

function updateWhere() {
  if (!S.book) return;
  const ch = S.book.chapters[S.pos.ci];
  $("#where-title").textContent = ch ? ch.title : "";
  const total = S.book.chapters.reduce((a, c) => a + c.nblocks, 0) || 1;
  const done = S.book.chapters.slice(0, S.pos.ci).reduce((a, c) => a + c.nblocks, 0) + S.pos.bi;
  $("#bar-fill").style.width = `${(100 * done) / total}%`;
}

// ------------------------------------------------------------------ cast
function voiceOptions(selected) {
  const groups = { female: [], male: [] };
  for (const v of S.voices) groups[v.gender].push(v);
  const opt = (v) => `<option value="${v.id}" ${v.id === selected ? "selected" : ""}>${esc(v.label)} · ${v.accent} · ${esc(v.note)}</option>`;
  let extra = "";
  if (selected && selected.startsWith("blend:")) {
    const parts = selected.slice(6).split("+").map((id) => S.voices.find((v) => v.id === id)?.label || id);
    extra = `<option value="${selected}" selected>Blend: ${esc(parts.join(" + "))}</option>`;
  }
  return extra + `<optgroup label="Female voices">${groups.female.map(opt).join("")}</optgroup><optgroup label="Male voices">${groups.male.map(opt).join("")}</optgroup>`;
}

async function loadCast() {
  if (!S.voices.length) S.voices = (await api("/api/voices")).voices;
  const before = JSON.stringify(S.cast && [S.cast.narrator, S.cast.characters.map((c) => [c.name, c.voice])]);
  S.cast = await api(`/api/books/${S.book.id}/cast`);
  // colours go to characters in order of how much they speak, so the main
  // cast never shares one
  S.cast.characters.filter((c) => c.lines > 0).forEach((c) => colorFor(c.name));
  const after = JSON.stringify([S.cast.narrator, S.cast.characters.map((c) => [c.name, c.voice])]);
  renderCast();
  if (before !== "null" && before !== after) castChanged();
}

function renderCast() {
  const c = S.cast;
  $("#narrator-voice").innerHTML = voiceOptions(c.narrator);
  const list = c.characters.filter((x) => x.lines > 0);
  $("#chars-title").textContent = list.length ? `Characters (${list.length})` : "Characters";
  $("#cast-list").innerHTML = list.length ? list.map((ch) => `
    <div class="cast-row" data-name="${esc(ch.name)}">
      <div class="who"><span class="dot" style="background:${colorFor(ch.name)}"></span><strong title="${esc(ch.name)}">${esc(ch.name)}</strong>
        <select data-gender title="Gender" aria-label="${esc(ch.name)}: gender">${["female", "male", "unknown"].map((g) => `<option ${g === ch.gender ? "selected" : ""}>${g}</option>`).join("")}</select>
        <span class="lines">${ch.lines} lines</span></div>
      <div class="pick"><select data-voice aria-label="${esc(ch.name)}: voice">${voiceOptions(ch.voice)}</select><button class="play-sample" data-sample title="Hear this voice" aria-label="Hear ${esc(ch.name)}'s voice">▶</button></div>
    </div>`).join("") : '<div class="muted small">No spoken lines found yet.</div>';
  const ai = c.ai;
  let html = "";
  if (ai.running !== null && ai.running !== undefined) html += `<div><span class="spin"></span>Finding who speaks in chapter ${ai.running + 1}…</div>`;
  if (ai.queued.length) html += `<div>${ai.queued.length} more chapter${ai.queued.length > 1 ? "s" : ""} queued.</div>`;
  html += `<div>Speakers found by AI in <strong>${c.ai_chapters}</strong> of ${c.chapters_with_dialogue} chapters with dialogue; the rest are guessed from the text.</div>`;
  if (ai.error) html += `<div class="err">${esc(ai.error)}</div>`;
  if (!ai.ready) html += `<div>Choose an AI engine in <a href="#" data-settings>Settings</a> for better casting: a local model, Ollama Cloud, Codex or Claude Code.</div>`;
  else html += `<div class="btns"><button class="ghost" data-ai="chapter">Re-check this chapter</button><button class="ghost" data-ai="book">Whole book</button></div>`;
  $("#ai-box").innerHTML = html;
}

$("#cast").addEventListener("change", async (e) => {
  const row = e.target.closest(".cast-row");
  const body = {};
  if (e.target.id === "narrator-voice") body.narrator = e.target.value;
  else if (row && e.target.matches("[data-voice]")) body.characters = { [row.dataset.name]: { voice: e.target.value } };
  else if (row && e.target.matches("[data-gender]")) body.characters = { [row.dataset.name]: { gender: e.target.value } };
  else return;
  try {
    S.cast = await api(`/api/books/${S.book.id}/cast`, { method: "PUT", json: body });
    renderCast();
    castChanged();
    toast("Voice changed. Upcoming passages use it.");
  } catch (err) { toast(err.message); }
});

const sample = new Audio();
$("#cast").addEventListener("click", async (e) => {
  if (e.target.matches("[data-settings]")) { e.preventDefault(); openSettings(); return; }
  const ai = e.target.closest("[data-ai]");
  if (ai) {
    try {
      await api(`/api/books/${S.book.id}/cast/ai`, { json: { scope: ai.dataset.ai, chapter: S.ci } });
      toast(ai.dataset.ai === "book" ? "Finding characters in the whole book. This runs in the background." : "Checking this chapter's speakers…");
      loadCast();
    } catch (err) { toast(err.message); }
    return;
  }
  const btn = e.target.closest(".play-sample");
  if (!btn) return;
  const sel = btn.dataset.voiceFrom ? $("#" + btn.dataset.voiceFrom) : btn.closest(".pick").querySelector("select");
  sample.src = `/api/voices/${encodeURIComponent(sel.value)}/preview`;
  btn.textContent = "…";
  sample.play().catch(() => {}).finally(() => (btn.textContent = "▶"));
});

function castChanged() {
  // Upcoming audio was made with the old voices: drop the preloaded copy.
  S.castVersion++;
  preloaded[1 - cur] = null;
  if (S.playing) preloadNext();
  if (S.chapter) refreshSpeakers();
  renderChapterList();
}

async function refreshSpeakers() {
  const ch = await api(`/api/books/${S.book.id}/chapters/${S.ci}`);
  S.chapter.speakers = ch.speakers;
  document.querySelectorAll("#page span.q").forEach((el) => {
    const who = ch.speakers[el.dataset.q];
    el.title = who || "Narrator";
    if (who) el.style.setProperty("--qc", colorFor(who)); else el.style.removeProperty("--qc");
  });
}

// ---------------------------------------------------------------- status
async function poll() {
  try {
    const inbox = await api("/api/inbox");
    for (const id of inbox.open) waitForImport(id);
    if (S.view === "library") await refreshLibrary();
    if (S.view === "reader" && S.book) {
      const st = await api(`/api/books/${S.book.id}/ahead/${S.pos.ci}/${S.pos.bi}`);
      const ai = S.cast?.ai || {};
      if (ai.running != null || ai.queued?.length || (S.cast && ai.updated !== S.lastAiUpdate)) {
        S.lastAiUpdate = ai.updated;
        await loadCast();
      }
      let sub = `${st.ahead >= 12 ? "12+" : st.ahead} passage${st.ahead === 1 ? "" : "s"} ready ahead`;
      if (st.engine.speed_x) sub += ` · voices render at ${st.engine.speed_x}× real time`;
      if (st.engine.error) sub += ` · ${st.engine.error}`;
      const ex = await api(`/api/books/${S.book.id}/export`);
      if (ex.state === "rendering") sub = `Exporting: ${ex.done}/${ex.total} passages${ex.eta ? `, about ${fmtMin(ex.eta)} left` : ""} · ` + sub;
      if (ex.state === "joining") sub = "Exporting: joining the audiobook… · " + sub;
      $("#where-sub").textContent = `Chapter ${S.pos.ci + 1} of ${S.book.chapters.length} · passage ${S.pos.bi + 1} of ${nblocks(S.pos.ci)} · ` + sub;
      showExportState(ex);
    }
  } catch (_) {}
  setTimeout(poll, 2000);
}

// --------------------------------------------------------------- export
$("#export-btn").addEventListener("click", async () => {
  const total = S.book.chapters.reduce((a, c) => a + c.chars, 0);
  const hours = total / 15 / 3600;   // about 15 characters a second of speech
  $("#export-text").innerHTML = `Saves an <strong>.m4b audiobook</strong> with chapter marks to your Desktop. The whole book is about <strong>${hours.toFixed(1)} hours</strong> of listening; passages not played yet are made first, which on this Mac takes roughly a third of that time. You can keep listening meanwhile.`;
  showExportState(await api(`/api/books/${S.book.id}/export`));
  $("#export-dialog").showModal();
});
$("#export-book").addEventListener("click", async () => { try { showExportState(await api(`/api/books/${S.book.id}/export`, { json: {} })); } catch (err) { toast(err.message); } });
$("#export-chapter").addEventListener("click", async () => { try { showExportState(await api(`/api/books/${S.book.id}/export`, { json: { chapters: [S.ci] } })); } catch (err) { toast(err.message); } });
let exportPath = "";
function showExportState(ex) {
  const el = $("#export-state");
  const running = ex && (ex.state === "rendering" || ex.state === "joining");
  $("#export-book").disabled = $("#export-chapter").disabled = !!running;
  if (!ex || ex.state === "none") { el.textContent = ""; return; }
  const stop = ' <button type="button" class="ghost" id="export-cancel">Stop export</button>';
  if (ex.state === "rendering") el.innerHTML = esc(`Making audio: ${ex.done} of ${ex.total} passages${ex.eta ? ` — about ${fmtMin(ex.eta)} left` : ""}.`) + stop;
  else if (ex.state === "joining") el.textContent = "Joining into one audiobook…";
  else if (ex.state === "done") { exportPath = ex.path; el.innerHTML = `Saved: ${esc(ex.path)} <button type="button" class="ghost" id="reveal">Show in Finder</button>`; }
  else if (ex.state === "failed") el.textContent = `Export failed: ${ex.error}`;
  else if (ex.state === "cancelled") el.textContent = "Export stopped. Passages made so far are kept, so a new export picks up where this one stopped.";
  else el.textContent = ex.state;
}
$("#export-dialog").addEventListener("click", async (e) => {
  if (e.target.id === "reveal") api("/api/reveal", { json: { path: exportPath } }).catch((err) => toast(err.message));
  if (e.target.id === "export-cancel") {
    e.target.disabled = true;
    try {
      await api(`/api/books/${S.book.id}/export`, { method: "DELETE" });
      for (let i = 0; i < 20; i++) {
        const ex = await api(`/api/books/${S.book.id}/export`);
        if (ex.state !== "rendering") { showExportState(ex); break; }
        await new Promise((r) => setTimeout(r, 500));
      }
    } catch (err) { toast(err.message); }
  }
});

// -------------------------------------------------------------- settings
// One engine is chosen; each has its own fields. What is typed for an engine is
// kept while you switch between them, and saved together on Save.
const ENGINE_FIELDS = ["base_url", "model", "key", "path", "num_ctx"];
const MODEL_HINT = {
  "ollama-cloud": "glm-5.3",
  "ollama-local": "e.g. qwen3:8b",
  "openai-compatible": "the model's name on the server",
  "codex-cli": "blank: your Codex default",
  "claude-cli": "blank: your Claude Code default (e.g. sonnet)",
};
const ST = { settings: null, draft: {} };
const engineOf = (id) => ST.settings.engines.find((e) => e.id === id);
const currentEngine = () => $("#engine-select").value;

function keepTyped() {
  const id = ST.shown;
  if (!id || id === "off") return;
  const d = (ST.draft[id] = ST.draft[id] || {});
  for (const f of ENGINE_FIELDS) {
    const el = $(`#f-${f}`);
    if (el && !el.closest("[data-f]").hidden) d[f] = el.value;
  }
}

function showEngine(id) {
  keepTyped();
  ST.shown = id;
  const e = engineOf(id);
  const d = ST.draft[id] || {};
  $("#engine-where").textContent = e.where;
  for (const box of document.querySelectorAll("#engine-fields [data-f]")) {
    const f = box.dataset.f;
    box.hidden = f === "detect" ? !(e.local || e.kind === "cli") : !(f in e) && !(f === "key" && "has_key" in e);
  }
  for (const f of ENGINE_FIELDS) {
    const el = $(`#f-${f}`);
    if (f === "key") el.value = d.key || "";
    else el.value = f in d ? d[f] : (e[f] ?? "");
  }
  $("#f-model").placeholder = MODEL_HINT[id] || "";
  $("#f-path").placeholder = e.kind === "cli" ? "Found automatically" : "";
  $("#f-base_url").placeholder = e.base_url || "";
  if ("has_key" in e) {
    $("#key-state").textContent = e.has_key ? `A key is set (${e.key_hint})${e.key_from_env ? " from OLLAMA_API_KEY: remove it there" : ""}.` : (id === "ollama-cloud" ? "No key set." : "No key set (most local servers need none).");
    $("#remove-key").hidden = !e.has_key || e.key_from_env;
  }
  $("#test-key").hidden = id === "off";
  $("#detect-result").textContent = "";
  $("#test-result").textContent = "";
  if (e.local) listModels(true);
}

function typedFields(id) {
  keepTyped();
  const e = engineOf(id);
  const d = ST.draft[id] || {};
  const out = {};
  for (const f of ENGINE_FIELDS) {
    if (!(f in d)) continue;
    if (f === "key") { if (d.key.trim()) out.key = d.key.trim(); continue; }
    if (f === "num_ctx") { const n = parseInt(d[f], 10); if (!Number.isNaN(n) && n !== e.num_ctx) out.num_ctx = n; continue; }
    if (d[f].trim() !== String(e[f] ?? "")) out[f] = d[f].trim();
  }
  return out;
}

function engineBody() {
  const id = currentEngine();
  const body = { ai_engine: id };
  if (id !== "off") body.ai = { [id]: typedFields(id) };
  return body;
}

async function openSettings() {
  ST.settings = await api("/api/settings");
  ST.draft = {};
  ST.shown = null;
  $("#engine-select").innerHTML = ST.settings.engines.map((e) => `<option value="${esc(e.id)}">${esc(e.label)}</option>`).join("");
  $("#engine-select").value = ST.settings.ai_engine;
  $("#auto-ai").checked = ST.settings.auto_ai;
  showEngine(ST.settings.ai_engine);
  $("#settings").showModal();
}

async function listModels(quiet) {
  const id = currentEngine();
  try {
    const r = await api("/api/ai/models", { json: engineBody() });
    $("#model-list").innerHTML = r.models.map((m) => `<option value="${esc(m)}"></option>`).join("");
    if (!quiet) $("#detect-result").textContent = r.models.length ? `${r.models.length} model${r.models.length > 1 ? "s" : ""} on this server.` : "The server has no models yet.";
    if (r.models.length && !$("#f-model").value.trim() && currentEngine() === id) $("#f-model").value = r.models[0];
  } catch (err) {
    $("#model-list").innerHTML = "";
    if (!quiet) $("#detect-result").textContent = err.message;
  }
}

$("#engine-select").addEventListener("change", (e) => showEngine(e.target.value));
$("#f-base_url").addEventListener("change", () => listModels(false));
$("#open-settings").addEventListener("click", openSettings);

$("#detect-ai").addEventListener("click", async () => {
  const id = currentEngine();
  const e = engineOf(id);
  $("#detect-result").textContent = "Looking…";
  let r;
  try { r = await api("/api/ai/detect"); } catch (err) { $("#detect-result").textContent = err.message; return; }
  if (e.kind === "cli") {
    const c = r.clis.find((x) => x.engine === id);
    if (c && c.found) {
      $("#detect-result").textContent = `Found ${c.version || "it"} at ${c.path}.`;
      if (!$("#f-path").value.trim()) $("#f-path").placeholder = c.path;
    } else $("#detect-result").textContent = "Not found. Install it, or type its full path below.";
    return;
  }
  const found = r.servers.filter((x) => x.running && x.engine === id);
  if (!found.length) {
    $("#detect-result").textContent = id === "ollama-local"
      ? "Ollama is not running. Start it (ollama serve), then look again."
      : "No local server found. Start one (LM Studio, llama-server, Jan), or type its address.";
    return;
  }
  $("#detect-result").innerHTML = `<span class="found">${found.map((x, i) =>
    `<button type="button" class="ghost" data-use="${i}">Use ${esc(x.label)} · ${x.models.length} model${x.models.length === 1 ? "" : "s"}</button>`).join("")}</span>`;
  $("#detect-result").onclick = (ev) => {
    const b = ev.target.closest("[data-use]");
    if (!b) return;
    const x = found[+b.dataset.use];
    $("#f-base_url").value = x.base_url;
    $("#model-list").innerHTML = x.models.map((m) => `<option value="${esc(m)}"></option>`).join("");
    if (!$("#f-model").value.trim() && x.models.length) $("#f-model").value = x.models[0];
    $("#detect-result").textContent = `Using ${x.label}.`;
  };
});

$("#save-settings").addEventListener("click", async () => {
  const body = engineBody();
  body.auto_ai = $("#auto-ai").checked;
  try {
    ST.settings = await api("/api/settings", { method: "PUT", json: body });
  } catch (err) { $("#test-result").textContent = "✗ " + err.message; return; }
  $("#settings").close();
  toast(ST.settings.ready || ST.settings.ai_engine === "off" ? "Settings saved" : `Settings saved. ${ST.settings.problem}`);
  if (S.book) loadCast();
});
// Tests what is typed (nothing is saved until Save).
$("#test-key").addEventListener("click", async () => {
  $("#test-result").textContent = "Testing… (a CLI or a local model can take a minute)";
  try {
    const r = await api("/api/settings/test", { json: engineBody() });
    $("#test-result").textContent = `✓ ${r.engine} answered`;
  } catch (err) { $("#test-result").textContent = "✗ " + err.message; }
});
$("#remove-key").addEventListener("click", async () => {
  const id = currentEngine();
  if (!confirm("Remove the saved key? Until you add another, this engine can't be used.")) return;
  try {
    ST.settings = await api("/api/settings", { method: "PUT", json: { ai: { [id]: { key: "" } } } });
    if (ST.draft[id]) delete ST.draft[id].key;
    ST.shown = null;
    showEngine(id);
    $("#test-result").textContent = "Key removed.";
    if (S.book) loadCast();
  } catch (err) { $("#test-result").textContent = "✗ " + err.message; }
});

$("#go-library").addEventListener("click", showLibrary);

// ------------------------------------------------------------------ start
showSplash().then(poll);
