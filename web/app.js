"use strict";
// Library side of the app: home, shows, movies, show pages, queue, settings. The player lives in player.js.
const view = document.getElementById("view");
const api = async (url, opts) => {
  const r = await fetch(url, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(data.error || r.statusText); e.code = r.status; e.data = data; throw e; }
  return data;
};
const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

const ICON = {
  play: '<svg viewBox="0 0 24 24"><path d="M7 4v16l13-8z"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6z"/></svg>',
  back: '<svg viewBox="0 0 24 24"><path d="M15.4 5.4 14 4l-8 8 8 8 1.4-1.4L8.8 12z"/></svg>',
  retry: '<svg viewBox="0 0 24 24"><path d="M12 5V2L7 6l5 4V7a5 5 0 1 1-5 5H5a7 7 0 1 0 7-7z"/></svg>',
};

let studies = [], lib = null, libError = null, queue = [];
let pollTimer = null, renderToken = 0;

const pct = (p) => (p && p.d ? Math.min(1, p.t / p.d) : 0);
const epLabel = (s) => (s.kind === "movie" ? (s.year || "Movie") : `S${String(s.season).padStart(2, "0")}E${String(s.episode).padStart(2, "0")}`);
const mins = (sec) => (sec ? `${Math.round(sec / 60)} min` : "");

async function loadStudies() { studies = await api("/api/episodes"); await Player.progress.load(); }
async function loadLibrary(force) {
  if (lib && !force) return lib;
  try { lib = await api("/api/library"); libError = null; } catch (e) { lib = null; libError = e; }
  return lib;
}
async function loadQueue() { try { queue = await api("/api/queue"); } catch { queue = []; } updateBadge(); return queue; }
function updateBadge() {
  const n = queue.filter((j) => j.status === "queued" || j.status === "running").length;
  const b = document.getElementById("queue-badge");
  b.textContent = n; b.classList.toggle("hidden", !n);
}

// ------------------------------------------------------------------ pieces
const art = (src, label, cls = "") => src
  ? `<img src="${src}${src.includes("?") ? "&" : "?"}w=${cls === "wide" ? 640 : 360}" loading="lazy" alt="">`
  : `<div class="noart">${esc(label || "")}</div>`;

function posterCard(it) {
  return `<a class="poster" href="#/show/${it.id}"><div class="art">${art(it.poster, it.name)}
    ${it.ready ? `<span class="chip">${it.ready} ready</span>` : ""}</div>
    <div class="name">${esc(it.name.replace(/\s*\(\d{4}\)$/, ""))}</div><div class="sub">${esc(it.year || "")}</div></a>`;
}

function studyCard(s, sub) {
  const p = Player.progress.get(s.id);
  const img = s.jellyfin_id ? `/img/${s.jellyfin_id}/Primary` : null;
  return `<a class="wide" href="#/play/${s.id}"><div class="art">${art(img, s.show, "wide")}
      <div class="playglyph">${ICON.play}</div>${p ? `<div class="bar"><i style="width:${pct(p) * 100}%"></i></div>` : ""}</div>
    <div class="t1">${esc(s.kind === "movie" ? s.title : s.show)}</div>
    <div class="t2">${esc(sub || (s.kind === "movie" ? "" : `${epLabel(s)} · ${s.title}`))}</div></a>`;
}

// "Continue": per show, the episode in progress, else the next unfinished ready one after what you've watched.
function continueList() {
  const byShow = {};
  for (const s of studies) (byShow[s.show] ||= []).push(s);
  const out = [];
  for (const eps of Object.values(byShow)) {
    eps.sort((a, b) => (a.season - b.season) || (a.episode - b.episode));
    const prog = eps.map((s) => Player.progress.get(s.id));
    const last = Math.max(0, ...prog.map((p) => (p ? p.at : 0)));
    const inProg = eps.find((s, i) => !s.played && prog[i] && pct(prog[i]) > 0.02 && pct(prog[i]) < 0.92);
    let pick = inProg, sub = null;
    if (!pick) {
      let lastDone = -1;
      prog.forEach((p, i) => { if ((p && pct(p) >= 0.92) || eps[i].played) lastDone = i; });
      pick = eps.slice(lastDone + 1).find((s) => s.available);
      if (pick && lastDone >= 0) sub = `Up next · ${epLabel(pick)} · ${pick.title}`;
    }
    if (pick) out.push({ s: pick, sub, at: last });
  }
  return out.sort((a, b) => b.at - a.at);
}

// ------------------------------------------------------------------ views
async function home(token) {
  view.innerHTML = `<div class="page"><h1>Home</h1><div class="skeleton" style="height:180px"></div></div>`;
  await Promise.all([loadStudies(), loadLibrary()]);
  if (token !== renderToken) return;
  const cont = continueList();
  let h = `<div class="page"><h1>Home</h1>`;
  if (!lib) h += connectBanner();
  h += `<h2>Continue</h2>`;
  h += cont.length ? `<div class="row">${cont.map((c) => studyCard(c.s, c.sub)).join("")}</div>`
    : `<div class="empty">Nothing ready yet. Open a show and choose <b>Make study track</b> on an episode.</div>`;
  if (lib) {
    const withReady = lib.items.filter((i) => i.ready);
    if (withReady.length) h += `<h2>Ready to study</h2><div class="grid">${withReady.map(posterCard).join("")}</div>`;
    const rest = lib.items.filter((i) => !i.ready);
    h += `<h2>Japanese in your library <a class="more" href="#/shows">All shows ›</a></h2>
      <div class="grid">${rest.slice(0, 18).map(posterCard).join("")}</div>`;
  } else if (studies.length) {
    h += `<h2>Ready to study</h2><div class="row">${studies.filter((s) => s.available).map((s) => studyCard(s)).join("")}</div>`;
  }
  view.innerHTML = h + "</div>";
}

function connectBanner() {
  const why = libError && libError.code !== 409 ? `<div class="muted">${esc(libError.message)}</div>` : "";
  return `<div class="banner"><div><b>Connect Jellyfin</b> to browse your shows and movies here.${why}</div>
    <a class="btn primary" href="#/settings">Connect</a></div>`;
}

async function grid(kind, token) {
  const title = kind === "Movie" ? "Movies" : "Shows";
  view.innerHTML = `<div class="page"><h1>${title}</h1><div class="grid">${'<div class="skeleton" style="aspect-ratio:2/3"></div>'.repeat(12)}</div></div>`;
  await Promise.all([loadStudies(), loadLibrary()]);
  if (token !== renderToken) return;
  if (!lib) { view.innerHTML = `<div class="page"><h1>${title}</h1>${connectBanner()}</div>`; return; }
  const items = lib.items.filter((i) => i.type === (kind === "Movie" ? "Movie" : "Series"));
  view.innerHTML = `<div class="page"><h1>${title} <span class="muted" style="font-size:15px;font-weight:500">with Japanese audio · ${items.length}</span></h1>
    ${items.length ? `<div class="grid">${items.map(posterCard).join("")}</div>` : `<div class="empty">None found.</div>`}</div>`;
}

let showState = { id: null, season: null, data: null };

async function showPage(id, token, quiet) {
  if (!quiet) view.innerHTML = `<div class="hero"><div class="bg skeleton"></div></div><div class="page"><div class="skeleton" style="height:300px"></div></div>`;
  let d;
  try { [d] = await Promise.all([api(`/api/show/${id}`), loadStudies(), loadQueue()]); }
  catch (e) { if (token === renderToken) view.innerHTML = `<div class="page">${e.code === 409 ? connectBanner() : `<div class="empty">${esc(e.message)}</div>`}</div>`; return; }
  if (token !== renderToken) return;
  if (showState.id !== id) showState = { id, season: null };
  showState.data = d;
  const scroll = view.scrollTop;
  const seasons = d.seasons || [{ id: "movie", name: "", episodes: d.episodes }];
  if (!showState.season || !seasons.some((s) => s.id === showState.season)) {
    // open the season with the next thing to watch
    const next = seasons.find((s) => s.episodes.some((e) => e.study && pct(Player.progress.get(e.study)) < 0.92)) ||
      seasons.find((s) => s.index > 0) || seasons[0];
    showState.season = next.id;
  }
  const season = seasons.find((s) => s.id === showState.season);
  const todo = season.episodes.filter((e) => e.jp && !e.study && !e.job);
  const nextUp = seasons.flatMap((s) => s.episodes).find((e) => e.study && pct(Player.progress.get(e.study)) < 0.92);
  const bg = d.backdrop ? `style="background-image:url('${d.backdrop}&w=1600')"` : "";
  let h = `<a class="btn ghost back-link" href="javascript:history.back()">${ICON.back}Back</a>
    <div class="hero"><div class="bg" ${bg}></div><div class="inner">
      ${d.poster ? `<img src="${d.poster}&w=300" alt="">` : ""}
      <div><h1>${esc(d.name.replace(/\s*\(\d{4}\)$/, ""))}</h1>
        <div class="meta">${esc(d.year || "")}${d.seasons ? ` · ${d.seasons.filter((s) => s.index > 0).length || d.seasons.length} seasons` : ""}</div>
        <div class="ov">${esc(d.overview)}</div>
        <div class="actions">
          ${nextUp ? `<a class="btn primary" href="#/play/${nextUp.study}">${ICON.play}${d.type === "Movie" ? "Study" : `Study E${nextUp.index}`}</a>` : ""}
          ${todo.length > 1 ? `<button class="btn" data-make="${todo.map((e) => e.id).join(",")}">${ICON.plus}Make study tracks for ${esc(season.name || "this season")} (${todo.length})</button>` : ""}
        </div></div></div></div><div class="page" style="padding-top:8px">`;
  if (d.seasons && seasons.length > 1) {
    h += `<div class="tabs">${seasons.map((s) => `<button data-season="${s.id}" class="${s.id === showState.season ? "on" : ""}">${esc(s.name)}</button>`).join("")}</div>`;
  }
  h += season.episodes.map((e) => epRow(e, d)).join("");
  view.innerHTML = h + "</div>";
  if (quiet) view.scrollTop = scroll;
  const active = seasons.some((s) => s.episodes.some((e) => e.job && (e.job.status === "queued" || e.job.status === "running")));
  schedulePoll(active ? () => showPage(id, renderToken, true) : null, 3000);
}

function epRow(e, d) {
  const p = e.study ? Player.progress.get(e.study) : null;
  const title = d.type === "Movie" ? d.name : `<span class="n">${e.index ?? ""}.</span>${esc(e.name)}`;
  let state;
  if (e.study) state = `<div class="status"><span class="lbl"><span class="dot ok"></span>Ready</span>
      ${p && pct(p) > 0.02 ? `<span>${pct(p) >= 0.92 ? "Watched" : `${Math.round(pct(p) * 100)}% watched`}</span>` : ""}</div>`;
  else if (e.job && e.job.status === "running") state = `<div class="status"><span class="lbl"><span class="dot run"></span>${esc(e.job.stage)}</span>
      <div class="pbar"><i style="width:${e.job.progress}%"></i></div></div>`;
  else if (e.job && e.job.status === "queued") state = `<div class="status"><span class="lbl"><span class="dot"></span>Queued</span></div>`;
  else if (e.job && e.job.status === "failed") state = `<div class="status"><span class="lbl"><span class="dot bad"></span>Failed</span>
      <button class="btn" data-make="${e.id}">${ICON.retry}Try again</button></div>`;
  else if (!e.jp) state = `<div class="status"><span>No Japanese audio</span></div>`;
  else state = `<button class="btn" data-make="${e.id}">${ICON.plus}Make study track</button>`;
  return `<div class="ep-row${e.study ? " ready" : ""}" ${e.study ? `data-play="${e.study}"` : ""}>
    <div class="art">${art(e.thumb, "", "wide")}${e.study ? `<div class="playglyph">${ICON.play}</div>` : ""}
      ${p ? `<div class="bar"><i style="width:${pct(p) * 100}%"></i></div>` : ""}</div>
    <div><div class="t1">${title}${e.played ? `<span class="watched">✓ watched</span>` : ""}</div>
      <div class="t2">${esc(mins(e.runtime))}</div><div class="ov">${esc(e.overview)}</div></div>
    <div class="state">${state}</div></div>`;
}

async function queuePage(token, quiet) {
  await loadQueue();
  if (token !== renderToken) return;
  const active = queue.filter((j) => j.status === "queued" || j.status === "running");
  const done = queue.filter((j) => !(j.status === "queued" || j.status === "running"));
  const row = (j) => `<div class="job"><div><div class="t1">${esc(j.title)}</div>
      <div class="t2">${j.status === "done" ? "Ready to study" : j.status === "failed" ? "Failed" : j.status === "queued" ? "Waiting" : esc(j.stage)}</div>
      ${j.error ? `<div class="err">${esc(j.error)}</div>` : ""}</div>
    <div>${j.status === "running" ? `<div class="pbar"><i style="width:${j.progress}%"></i></div>` : ""}</div>
    <div>${j.status === "done" && j.item_id ? `<a class="btn" href="#/show/${showIdFor(j)}">Open</a>` : ""}
      ${j.status !== "done" ? `<button class="btn ghost" data-remove="${j.id}">${j.status === "running" ? "Cancel" : "Remove"}</button>` : ""}</div></div>`;
  view.innerHTML = `<div class="page"><h1>Queue</h1>
    <p class="muted" style="margin-top:-12px">Each episode takes about 10 minutes. You can close the window; processing keeps going.</p>
    ${active.length ? active.map(row).join("") : `<div class="empty">Nothing processing.</div>`}
    ${done.length ? `<h2>Finished <button class="btn ghost" data-clear>Clear</button></h2>${done.map(row).join("")}` : ""}</div>`;
  schedulePoll(active.length ? () => queuePage(renderToken, true) : null, 2500);
}
const showKey = (n) => (n || "").replace(/\s*\(\d{4}\)$/, "").toLowerCase().replace(/[^0-9a-z]+/g, "");
const showIdFor = (j) => (lib && lib.items.find((i) => showKey(i.name) === showKey(j.show))?.id) || "";

async function settingsPage(token) {
  const s = await api("/api/settings");
  if (token !== renderToken) return;
  view.innerHTML = `<div class="page"><h1>Settings</h1>
    <h2 style="margin-top:0">Jellyfin</h2>
    <div class="form">
      <label>Server address<input id="jf-url" value="${esc(s.url)}" spellcheck="false"></label>
      <label>API key<input id="jf-key" type="password" placeholder="${s.has_key ? "saved (paste it again to change the server address, or a new one to replace it)" : "paste the key here"}" spellcheck="false"></label>
      <label>User <span class="muted" style="font-weight:400">(whose watched status to show; blank = the admin)</span><input id="jf-user" value="${esc(s.user)}" spellcheck="false"></label>
      <div><button class="btn primary" id="jf-save">Save and test</button> <span id="jf-msg" class="msg"></span></div>
      <div class="note"><b>Making an API key</b><ol><li>Open Jellyfin (localhost:8096) → Dashboard → API Keys.</li>
        <li>Press <b>+</b>, name it “Kikitori”, copy the key, paste it above.</li></ol>
        The key is stored only on this Mac (~/.config/kikitori/jellyfin.json).</div>
    </div></div>`;
  document.getElementById("jf-save").onclick = async () => {
    const msg = document.getElementById("jf-msg");
    msg.className = "msg"; msg.textContent = "Connecting…";
    try {
      const r = await post("/api/settings", { url: document.getElementById("jf-url").value, api_key: document.getElementById("jf-key").value,
        user: document.getElementById("jf-user").value });
      msg.className = "msg ok"; msg.textContent = `Connected to ${r.server} (Jellyfin ${r.version})`;
      lib = null; loadLibrary(true);
    } catch (e) {
      msg.className = "msg bad"; msg.textContent = e.message;
      if (e.data && e.data.need_key) document.getElementById("jf-key").focus();
    }
  };
}

// ------------------------------------------------------------------ actions
view.addEventListener("click", async (ev) => {
  const t = ev.target.closest("[data-make],[data-play],[data-season],[data-remove],[data-clear]");
  if (!t) return;
  if (t.dataset.make) {
    ev.stopPropagation();
    t.disabled = true;
    try { await post("/api/queue", { item_ids: t.dataset.make.split(",") }); } catch (e) { alert(e.message); }
    await loadQueue();
    if (showState.id) showPage(showState.id, renderToken, true);
  } else if (t.dataset.play) location.hash = `#/play/${t.dataset.play}`;
  else if (t.dataset.season) { showState.season = t.dataset.season; showPage(showState.id, renderToken, true); }
  else if (t.dataset.remove) { await api(`/api/queue/${t.dataset.remove}`, { method: "DELETE" }); queuePage(renderToken, true); }
  else if (t.hasAttribute("data-clear")) { await post("/api/queue/clear"); queuePage(renderToken, true); }
});

function schedulePoll(fn, ms) {
  clearTimeout(pollTimer);
  if (fn) pollTimer = setTimeout(fn, ms);
}

// ------------------------------------------------------------------ routing
function route() {
  let h = location.hash.replace(/^#\/?/, "");
  if (/^[a-z0-9-]+-s\d+e\d+$/.test(h)) h = `play/${h}`;  // old links
  const [name, arg] = h.split("/");
  const token = ++renderToken;
  schedulePoll(null);
  if (name === "play" && arg) {
    document.body.classList.add("playing");
    Player.open(arg);
    return;
  }
  if (Player.isOpen()) Player.close();
  document.body.classList.remove("playing");
  document.title = "Kikitori";
  document.querySelectorAll("#sidebar [data-nav]").forEach((a) =>
    a.classList.toggle("active", a.dataset.nav === (name === "show" ? (lib?.items.find((i) => i.id === arg)?.type === "Movie" ? "movies" : "shows") : name || "home")));
  view.scrollTop = 0;
  if (name === "shows") grid("Series", token);
  else if (name === "movies") grid("Movie", token);
  else if (name === "show" && arg) showPage(arg, token);
  else if (name === "queue") queuePage(token);
  else if (name === "settings") settingsPage(token);
  else home(token);
}
window.addEventListener("hashchange", route);
setInterval(loadQueue, 5000);
loadQueue();
route();
