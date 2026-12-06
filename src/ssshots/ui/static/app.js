// SSShots local UI (PLAN_002 UI-1): runs & decisions, media inspector, outputs, status, jobs.
// Plain ES module, no build step. All dynamic text goes through esc() before innerHTML.

import { createStudio } from "./studio.js";
import { createTune } from "./tune.js";
import { createTimeline } from "./timeline.js";
import { createShared } from "./shared.js";
import { createUpload } from "./upload.js";
import { enablePhonePlay } from "./phoneplay.js";
import { createPost } from "./post.js";

const $ = (sel, root = document) => root.querySelector(sel);
let shared, upload;  // editor state kept on the laptop (shared.js), made once api() exists; sending from the phone
const main = $("#main");
const state = { remote: false, slug: new URLSearchParams(location.search).get("input") || localStorage.getItem("ssshots.slug") || "", inputs: [], config: null, jobSel: null, es: null };

// ---------- helpers ----------------------------------------------------------------------------
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtS = (s) => (s == null ? "–" : s < 60 ? `${(+s).toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`);
const when = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "medium" }) : "–");

async function api(path, opts = {}) {
  // X-SSShots: the server accepts changes only from its own page (other sites can't send this header)
  const init = { ...opts, headers: { "Content-Type": "application/json", "X-SSShots": "1", ...(opts.headers || {}) } };
  if (init.body && typeof init.body !== "string") init.body = JSON.stringify(init.body);
  const res = await fetch(path, init);
  if (res.status === 401 && state.remote) { location.href = "/login.html"; throw new Error("Sign in first"); }
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* not json */ }
    const err = new Error(detail); err.status = res.status; throw err;
  }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res.text();
}

let toastTimer;
function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (isError ? " error" : ""); t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), isError ? 6000 : 2500);
}
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { console.error(e); toast(e.message, true); } };

function parseSets(text) {
  const out = {};
  for (const part of text.split(/[;\n]/).map((s) => s.trim()).filter(Boolean)) {
    const i = part.indexOf("=");
    if (i < 1) throw new Error(`setting "${part}" must look like key=value`);
    const raw = part.slice(i + 1).trim();
    out[part.slice(0, i).trim()] = raw === "true" ? true : raw === "false" ? false : raw !== "" && !isNaN(raw) ? Number(raw) : raw;
  }
  return out;
}

// ---------- inputs ---------------------------------------------------------------------------------
async function loadInputs() {
  state.inputs = await api("/api/inputs");
  if (!state.inputs.find((i) => i.slug === state.slug)) state.slug = state.inputs[0]?.slug || "";
  const sel = $("#input-select");
  // the folder's own name (with its parent when two have the same name); the full path when pointed at
  const parts = (i) => i.input_dir.split(/[\\/]/).filter(Boolean);
  const names = state.inputs.map((i) => parts(i).slice(-1)[0] || i.input_dir);
  sel.innerHTML = state.inputs.map((i, k) => {
    const twin = names.filter((n) => n === names[k]).length > 1, label = twin ? parts(i).slice(-2).join("/") : names[k];
    return `<option value="${esc(i.slug)}" title="${esc(i.input_dir)}" ${i.slug === state.slug ? "selected" : ""}>${esc(label)} (${i.assets})</option>`;
  }).join("")
    || `<option value="">no inputs yet: add a folder</option>`;
}
$("#input-select").addEventListener("change", (e) => { state.slug = e.target.value; localStorage.setItem("ssshots.slug", state.slug); route(); });
$("#add-input").addEventListener("click", guard(async () => {
  if (state.remote) return upload.open("new");  // the phone: its own photos and videos (laptop folders are the laptop's)
  const path = await pickFolder();
  if (!path) return;
  const r = await api("/api/inputs", { method: "POST", body: { path } });
  state.slug = r.slug; localStorage.setItem("ssshots.slug", r.slug);
  await loadInputs(); location.hash = "#/media"; route();  // next: check the new folder's photos
}));

async function pickFolder() {
  // resolves to a folder path, or null when cancelled
  return new Promise((resolve) => {
    const dlg = document.createElement("dialog");
    dlg.className = "picker"; dlg.setAttribute("aria-labelledby", "pick-title");
    dlg.innerHTML = `<h1 id="pick-title">Add a folder of photos and clips</h1>
      <p class="muted small-note">Subfolders are included. Your files are only read, never changed.</p>
      <div class="row"><button id="pick-win">Browse with Windows…</button><span class="muted small-note" id="pick-wait" aria-live="polite"></span></div>
      <form class="row nowrap" id="pick-go"><input type="text" id="pick-path" aria-label="Folder path" placeholder="or paste a folder path here" spellcheck="false" autocomplete="off">
        <button>Go</button></form>
      <div class="pick-body"><ul class="pick-places" aria-label="Places"></ul>
        <div class="pick-main"><nav class="crumbs" aria-label="Where you are"></nav>
          <input type="search" id="pick-filter" placeholder="Filter these folders" aria-label="Filter these folders">
          <ul class="dirs" aria-label="Folders"></ul></div></div>
      <p class="pick-sum" aria-live="polite"></p>
      <div class="row pick-foot"><button class="primary" id="pick">Add this folder</button><button id="cancel">Cancel</button></div>`;
    document.body.appendChild(dlg);
    const q = (x) => dlg.querySelector(x), el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; e.textContent = text; return e; };
    let cur = null, req = 0, waiting = false, done = false;
    const close = (v) => {
      if (done) return;
      done = true; dlg.close(); dlg.remove();
      if (waiting) api("/api/fs/pick/close", { method: "POST", body: {} }).catch(() => {});
      if (v) localStorage.setItem("ssshots.lastFolder", v);
      resolve(v);
    };
    const known = (p) => state.inputs.some((i) => i.input_dir.toLowerCase() === p.toLowerCase());
    const n = (c, more, one, many) => `${c.toLocaleString()}${more ? "+" : ""} ${c === 1 && !more ? one : many}`;
    const counted = (d) => (d.photos == null ? "" : [d.photos ? n(d.photos, d.more, "photo", "photos") : "", d.clips ? n(d.clips, d.more, "clip", "clips") : ""].filter(Boolean).join(" · ") || (d.more ? "" : "no photos"));
    const rows = () => {
      const f = q("#pick-filter").value.trim().toLowerCase(), list = cur.dirs.filter((d) => d.name.toLowerCase().includes(f));
      q(".dirs").replaceChildren(...list.map((d) => {
        const li = document.createElement("li"), b = el("button", "dir", "");
        b.append(el("span", "nm", `📁 ${d.name}`), el("span", "muted", known(d.path) ? "already added" : counted(d)));
        b.addEventListener("click", () => show(d.path)); li.append(b); return li;
      }));
      if (!list.length) q(".dirs").append(el("li", "muted empty-note", f ? "No folder here has that name." : "No subfolders here."));
    };
    const show = async (path, quiet = false) => {
      const mine = ++req;
      dlg.setAttribute("aria-busy", "true");
      try {
        const r = await api(`/api/fs?path=${encodeURIComponent(path)}`);
        if (mine !== req || done) return true;
        cur = r; q("#pick-path").value = r.path; q("#pick-filter").value = ""; q("#pick-filter").hidden = r.dirs.length < 8;
        q(".pick-places").replaceChildren(...(r.places || r.dirs).map((pl) => {
          const li = document.createElement("li"), b = el("button", pl.path === r.path ? "on" : "", pl.name); b.title = pl.path;
          b.addEventListener("click", () => show(pl.path)); li.append(b); return li;
        }));
        q(".crumbs").replaceChildren(...(r.crumbs || []).flatMap((c, i) => {
          const b = el("button", "link", c.name); b.addEventListener("click", () => show(c.path)); return i ? [el("span", "muted", "›"), b] : [b];
        }));
        rows(); q(".dirs").scrollTop = 0;
        const total = (r.photos || 0) + (r.clips || 0), sum = q(".pick-sum");
        sum.className = "pick-sum" + (r.path && (!total || r.more) ? " warn" : "");
        sum.textContent = !r.path ? "Pick a place to start." : known(r.path) ? "This folder is already added: adding it opens it."
          : !total ? (r.more ? "Still no photos or clips found here: this looks like a very large folder. Pick one inside it." : "No photos or clips here or in its subfolders.")
            : r.more ? `${counted(r)} found so far, in a very large folder: checking it all could take long. A folder inside it may be better.`
              : `${counted(r)}, including subfolders.`;
        q("#pick").disabled = !r.path || (!total && !r.more && !known(r.path));
        return true;
      } catch (e) { if (!quiet && mine === req) toast(e.message, true); return false; } finally { if (mine === req) dlg.removeAttribute("aria-busy"); }
    };
    q("#pick-go").addEventListener("submit", (e) => { e.preventDefault(); const v = q("#pick-path").value.trim(); if (v) show(v); });
    q("#pick-filter").addEventListener("input", rows);
    q("#pick-win").addEventListener("click", async () => {
      waiting = true; q("#pick-win").disabled = true; q("#pick-wait").textContent = "Choose in the Windows folder window on this computer…";
      try {
        const r = await api("/api/fs/pick", { method: "POST", body: { start: cur?.path || "" } });
        waiting = false;
        if (!done && r.path) await show(r.path);
      } catch (e) { if (!done) toast(e.message, true); } finally {
        waiting = false; q("#pick-win").disabled = false; q("#pick-wait").textContent = "";
      }
    });
    q("#pick").addEventListener("click", () => close(cur.path));
    q("#cancel").addEventListener("click", () => close(null));
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(null); });
    dlg.showModal();
    // start next to the last folder added, else in Pictures
    (async () => {
      const last = localStorage.getItem("ssshots.lastFolder");
      if (last && await show(last.replace(/[\\/][^\\/]+[\\/]?$/, "") + "\\", true)) return;
      const r = await api("/api/fs").catch(() => null);
      const first = r?.dirs.find((d) => /Pictures$/.test(d.name)) || r?.dirs[0];
      if (!first || !(await show(first.path, true))) show("");
    })();
  });
}

// ---------- jobs ------------------------------------------------------------------------------------
const JOB_NAMES = { analyze: "Checking photos & clips", plan: "Planning", preview: "Making preview", render: "Exporting final video",
  suggest: "Finding AI frames", caption: "Naming AI frames", director: "AI director at work", post_words: "Writing Instagram captions", post_sync: "Syncing the tour to music", eval: "Comparing with your labels", doctor: "System check" };
const jobName = (k) => JOB_NAMES[k] || k;
// photo/clip reasons in plain words (filters, badges)
const PLAIN = { all: "All", keep: "Kept", reject: "Rejected", image: "Photos", video: "Clips", banned: "Excluded", pinned: "Always included",
  blurry: "Blurry", too_shaky: "Too shaky", pocket: "Pocket / dark", duplicate_of: "Duplicate", low_resolution: "Low resolution",
  overexposed: "Too bright", underexposed: "Too dark", trimmed: "Trimmed" };
const plain = (k) => PLAIN[k] || k.replace(/_/g, " ");

const FINISHED = ["done", "failed", "cancelled", "interrupted"];
const ACTION_WORDS = { propose: "ideas for frames", treatment: "versions", find: "finding", name: "naming frames" };
const STATUS_WORDS = { queued: "waiting", running: "running", done: "done", failed: "failed", cancelled: "cancelled", interrupted: "interrupted" };
async function waitJob(id) {
  for (;;) {
    const j = await api(`/api/jobs/${id}`);
    if (FINISHED.includes(j.status)) return j;
    await new Promise((r) => setTimeout(r, 700));
  }
}
async function submitJob(kind, params = {}, { profile: useProfile = true } = {}) {
  const profile = useProfile && localStorage.getItem("ssshots.profile");
  if (profile && !params.style && !(params.set && Object.keys(params.set).length) && kind !== "doctor") {
    params = { ...params, style: `config/styles/${profile}.yaml` };
  }
  const job = await api("/api/jobs", { method: "POST", body: { kind, slug: state.slug, params } });
  toast(`${jobName(kind)}…`); state.jobSel = job.id; refreshJobs();
  return job;
}
function openDrawer(jobId) {
  $("#drawer").hidden = false; $("#job-pill").setAttribute("aria-expanded", "true");
  if (jobId) selectJob(jobId);
}
$("#job-pill").addEventListener("click", () => ($("#drawer").hidden ? openDrawer() : closeDrawer()));
$("#drawer-close").addEventListener("click", () => closeDrawer());
function closeDrawer() { $("#drawer").hidden = true; $("#job-pill").setAttribute("aria-expanded", "false"); }

let lastBusy = false;
const lastStatus = new Map();  // job id -> status last shown: a job that just finished tells the open editor
async function refreshJobs() { state.jobList = await api("/api/jobs"); renderJobs(); }
// the queue, live: every job once, then the ones that change (server-sent events; the browser reconnects by itself)
function connectJobs() {
  if (!window.EventSource) { setInterval(guard(refreshJobs), 2000); return; }
  const es = new EventSource("/api/jobs/stream");
  es.addEventListener("all", (ev) => { state.jobList = JSON.parse(ev.data); renderJobs(); });
  es.onmessage = (ev) => {
    const byId = new Map((state.jobList || []).map((j) => [j.id, j]));
    for (const j of JSON.parse(ev.data)) byId.set(j.id, j);
    state.jobList = [...byId.values()].sort((a, b) => (a.created < b.created ? 1 : a.created > b.created ? -1 : a.id < b.id ? 1 : -1));
    renderJobs();
  };
}
function renderJobs() {
  const jobs = state.jobList || [];
  const running = jobs.find((j) => j.status === "running") || jobs.find((j) => j.status === "queued");
  const pill = $("#job-pill");
  pill.className = "job-pill" + (running ? " running" : jobs[0]?.status === "failed" ? " failed" : "");
  $("#job-pill-text").textContent = running ? `${jobName(running.kind)}${running.status === "queued" ? " (waiting)" : "…"}`
    : jobs.length ? `${jobName(jobs[0].kind)}: ${jobs[0].status === "done" ? "done ✓" : jobs[0].status}` : "Idle";
  pill.title = "Background work: click for details and logs";
  $("#tab-jobs").className = pill.className.replace("job-pill", "");
  $("#tab-jobs-text").textContent = running ? (jobs.filter((j) => ["queued", "running"].includes(j.status)).length > 1
    ? `${jobs.filter((j) => ["queued", "running"].includes(j.status)).length} jobs` : "Working…") : "Jobs";
  const waiting = jobs.filter((j) => j.status === "queued").length;
  $("#job-list").innerHTML = (waiting > 1 ? `<li class="muted queue-note">${waiting} jobs waiting; they run one after another, also with this page closed.</li>` : "")
    + jobs.map((j) => `<li data-id="${esc(j.id)}" class="${j.id === state.jobSel ? "sel" : ""}">
      <span class="badge ${esc(j.status)}">${esc(STATUS_WORDS[j.status] || j.status)}</span> <strong>${esc(jobName(j.kind))}</strong>
      ${j.params?.stream ? `<span class="muted">${esc(j.params.stream)}</span>` : ""}${j.params?.action ? `<span class="muted">${esc(ACTION_WORDS[j.params.action] || j.params.action)}</span>` : ""}<br>
      <span class="muted">${when(j.created)}</span>
      ${["queued", "running"].includes(j.status) ? `<button class="ghost small" data-cancel="${esc(j.id)}">Cancel</button>` : ""}
      ${["failed", "cancelled", "interrupted"].includes(j.status) ? `<button class="ghost small" data-retry="${esc(j.id)}">Retry</button>` : ""}</li>`).join("")
    || `<li class="muted">No jobs yet</li>`;
  for (const j of jobs) {
    const was = lastStatus.get(j.id);
    if (was && was !== "done" && j.status === "done") studio?.jobDone?.(j);
    lastStatus.set(j.id, j.status);
  }
  if (lastBusy && !running) {  // a job just finished: refresh what's on screen ...
    loadInputs();
    if (jobs[0]?.status === "failed") toast(`${jobName(jobs[0].kind)} failed: ${jobs[0].error || "see details"} (click the status at top right for the log)`, true);
    // ... except the Tour Studio, whose unsaved frames a re-render would wipe (it refreshes its own data)
    if (!/^#\/(edit|tour|tune|timeline|compare)/.test(location.hash)) route();  // these screens hold their own state
  }
  lastBusy = !!running;
}
$("#job-list").addEventListener("click", guard(async (e) => {
  const c = e.target.closest("[data-cancel]"), r = e.target.closest("[data-retry]");
  if (c) {
    const j = (state.jobList || []).find((x) => x.id === c.dataset.cancel);
    if (j?.status === "running" && !confirm(`Stop "${jobName(j.kind)}"? What it has made so far is thrown away; your videos and edits stay as they are.`)) return;
    await api(`/api/jobs/${c.dataset.cancel}/cancel`, { method: "POST", body: {} }); toast("Cancelled"); return refreshJobs();
  }
  if (r) { const j = await api(`/api/jobs/${r.dataset.retry}/retry`, { method: "POST", body: {} }); toast("Queued again"); state.jobSel = j.id; return refreshJobs(); }
  const li = e.target.closest("li[data-id]"); if (li) selectJob(li.dataset.id);
}));
async function selectJob(id) {
  state.jobSel = id; state.es?.close();
  const log = $("#job-log");
  const job = await api(`/api/jobs/${id}`);
  log.textContent = job.log.join("\n");
  if (job.status === "queued" || job.status === "running") {
    let n = job.log.length;
    state.es = new EventSource(`/api/jobs/${id}/events`);
    state.es.onmessage = (ev) => {
      if (n-- > 0) return;  // skip lines already shown
      log.textContent += (log.textContent ? "\n" : "") + JSON.parse(ev.data).line; log.scrollTop = log.scrollHeight;
    };
    state.es.addEventListener("end", () => { state.es.close(); refreshJobs(); });
  }
  if (job.error) log.textContent += `\n\nERROR: ${job.error}`;
  log.scrollTop = log.scrollHeight; refreshJobs();
}
connectJobs();

// ---------- router -----------------------------------------------------------------------------------
let studio, tune, timeline, post;
const views = { videos: viewVideos, runs: viewRuns, media: viewMedia, decisions: viewDecisions, outputs: viewOutputs, status: viewStatus, phone: viewPhone,
                edit: (what, id) => (what === "tour" ? studio.view(main, id) : timeline.view(main, "smart_montage")),
                tour: (id) => studio.view(main, id), tune: (sec) => tune.view(main, sec),  // older links
                timeline: (st) => (st === "detail_tour" ? viewVideos() : timeline.view(main, "smart_montage")),
                compare: (st) => timeline.compare(main, st), post: (st, id) => post.view(main, st, id) };
async function route() {
  const [name, ...rest] = (location.hash.replace(/^#\//, "") || "videos").split("/");
  const ctx = name === "edit" ? rest[0] : name === "tour" ? "tour" : name === "timeline" ? "montage" : name;  // which editor, if any
  const section = ["edit", "tour", "timeline", "compare", "post"].includes(name) ? "videos" : name;
  document.querySelectorAll("#nav a, #more a, #tabbar a").forEach((a) => a.classList.toggle("active", a.dataset.view === section || a.dataset.view === name));
  $("#more").classList.toggle("active", !!document.querySelector("#more a.active")); $("#more").open = false;
  if (ctx !== "tour") studio?.leave();
  if (name !== "tune") tune?.leave();
  if (ctx !== "montage" && name !== "compare") timeline?.leave();
  document.body.classList.toggle("editing", ctx === "tour" || ctx === "montage");
  document.querySelector(".inspector")?.remove();
  if (!state.slug && name !== "status" && name !== "phone") {
    main.innerHTML = state.remote ? `<div class="next-step"><p><strong>Start with photos and videos from this phone.</strong> They're sent to the laptop,
      which checks them; then you can make videos from them.</p><button class="primary cta" id="first-folder">＋ Send from this phone</button></div>`
      : `<div class="next-step"><p><strong>Start with a trip folder.</strong> Pick the folder with your photos and clips;
      SSShots checks them and you can make videos from them.</p><button class="primary cta" id="first-folder">＋ Add folder</button></div>`;
    $("#first-folder").addEventListener("click", () => $("#add-input").click()); return;
  }
  try { await (views[name] || viewVideos)(...rest); } catch (e) { main.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", route);
document.addEventListener("click", (e) => { if (!e.target.closest("#more, #tab-more")) $("#more").open = false; });
// phones: a bar along the bottom (Videos, Library, Jobs, More) instead of the top bar's links
$("#tab-jobs").addEventListener("click", () => $("#job-pill").click());
$("#tab-more").addEventListener("click", () => { $("#more").open = !$("#more").open; });

// ---------- Runs -------------------------------------------------------------------------------------------
async function viewRuns(runId) {
  const runs = await api(`/api/${state.slug}/runs`);
  const sel = runId || runs[0]?.id;
  main.innerHTML = `
    <h1>Activity log</h1>
    <p class="hint">Every step that ran, from here or the command line. You can also run any single step here.</p>
    <div class="actions panel">
      <button data-job="analyze">Check photos & clips</button>
      <select id="stream" aria-label="Stream"><option value="detail_tour">Detail Tour</option><option value="smart_montage">Smart Montage</option></select>
      <button data-job="plan">Plan</button><button data-job="preview">Preview 540p</button><button data-job="render">Render</button>
      <button data-job="eval" title="Agreement with samples/labels.yaml">Evaluate labels</button>
      <select id="music" aria-label="Music for montages"><option value="">no music</option></select>
      <input type="text" id="sets" placeholder="extra settings, e.g. target_duration_s=60; aspect=9:16" aria-label="Extra settings">
      <span class="muted small-note">${localStorage.getItem("ssshots.profile") ? `profile: <a href="#/tune">${esc(localStorage.getItem("ssshots.profile"))}</a>` : `<a href="#/tune">defaults</a>`}</span>
    </div>
    <div class="split">
      <div class="panel" style="padding:0"><ul class="list" id="run-list">${runs.map((r) => `
        <li data-id="${esc(r.id)}" class="${r.id === sel ? "sel" : ""}">
          <div class="row"><span class="badge ${esc(r.status)}">${esc(r.status)}</span><strong>${esc(r.command)}</strong>
          <span class="muted" style="margin-left:auto">${fmtS(r.seconds)}</span></div>
          <span class="muted">${when(r.started)}</span></li>`).join("") || `<li class="muted">No runs recorded yet. Runs from the CLI and from here both appear.</li>`}
      </ul></div>
      <div id="run-detail"></div>
    </div>`;
  main.querySelectorAll("[data-job]").forEach((b) => b.addEventListener("click", guard(async () => {
    const kind = b.dataset.job, params = { set: parseSets($("#sets").value) };
    if ($("#music").value && kind === "plan") params.set.music = $("#music").value;
    if (["plan", "preview", "render"].includes(kind)) params.stream = $("#stream").value;
    await submitJob(kind, params);
  })));
  $("#run-list").addEventListener("click", (e) => { const li = e.target.closest("li[data-id]"); if (li) location.hash = `#/runs/${li.dataset.id}`; });
  api("/api/music").then((list) => { $("#music").innerHTML += list.map((m) => `<option value="${esc(m.path)}">${esc(m.name)}</option>`).join(""); });
  if (sel) await showRun(sel);
}
async function showRun(id) {
  const r = await api(`/api/${state.slug}/runs/${id}`);
  const max = Math.max(0.01, ...r.stages.map((s) => s.seconds || 0));
  const s = r.summary || {};
  $("#run-detail").innerHTML = `
    <div class="panel">
      <div class="row"><h1 style="margin:0">${esc(r.command)}</h1><span class="badge ${esc(r.status)}">${esc(r.status)}</span>
        <span class="muted">${when(r.started)} · ${fmtS(r.seconds)}</span></div>
      ${r.error ? `<pre class="report" style="color:var(--reject)">${esc(r.error)}</pre>` : ""}
      <h2>Stages</h2>
      <div class="bars"><span class="muted">stage</span><span></span><span class="muted">time</span><span class="muted">computed</span>
        ${r.stages.map((st) => `<span>${esc(st.name)}</span><div class="bar" style="width:${(100 * (st.seconds || 0)) / max}%"></div>
          <span class="num mono">${fmtS(st.seconds)}</span><span class="num mono">${st.computed ?? ""}</span>`).join("")}</div>
      ${r.models.length ? `<h2>GPU models</h2><table><tr><th>model</th><th>device</th><th class="num">peak memory</th><th class="num">time</th></tr>
        ${r.models.map((m) => `<tr><td>${esc(m.name)}</td><td>${esc(m.device)}</td><td class="num">${m.peak_gb.toFixed(2)} GB</td><td class="num">${fmtS(m.seconds)}</td></tr>`).join("")}</table>` : ""}
      <h2>Result</h2><dl class="kv">${Object.entries(s).filter(([k]) => k !== "reasons").map(([k, v]) =>
        `<dt>${esc(k)}</dt><dd class="mono">${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("")}</dl>
      ${s.reasons ? `<h2>Plan items</h2><ol class="mono" style="font-size:12px">${s.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>` : ""}
      <h2>Settings</h2><pre class="report">${esc(JSON.stringify(r.settings, null, 2))}</pre>
      <h2>Log</h2><pre class="report">${esc((r.log || []).join("\n") || "(no messages: everything came from cache)")}</pre>
    </div>`;
}

// ---------- Media -------------------------------------------------------------------------------------------
async function viewMedia(assetId) {
  const [assets, outs] = await Promise.all([api(`/api/${state.slug}/assets`), api(`/api/${state.slug}/outputs`).catch(() => ({}))]);
  const reasons = [...new Set(assets.flatMap((a) => a.reasons.map((r) => r.split(":")[0])))];
  const kept = assets.filter((a) => a.verdict === "keep"), photos = kept.filter((a) => a.kind === "image");
  const input = state.inputs.find((i) => i.slug === state.slug);
  const hasMontage = !!outs.smart_montage?.plan;
  main.innerHTML = `
    <div class="page-head"><h1>Library</h1>
      <span class="muted">${kept.length} of ${assets.length} kept · ${photos.length} photos, ${kept.length - photos.length} clips</span>
      <span class="spacer"></span>
      ${state.remote ? `<button id="from-phone" title="Send more photos and videos from this phone into this project">＋ From phone</button>` : ""}
      ${assets.length ? `<button id="sel-tour">Make a detail tour…</button>
        <button class="primary" id="mk-montage">${hasMontage ? "Open montage" : "Make a montage"}</button>` : ""}
    </div>
    ${!assets.length ? `<div class="next-step"><p><strong>Next: check the photos and clips${input ? ` in ${esc(input.input_dir)}` : ""}.</strong>
        SSShots measures sharpness, shake and exposure, finds duplicates and listens for speech. The first run takes a few minutes; later runs reuse the results.</p>
        <button class="primary cta" id="analyze-first">Check photos & clips</button></div>`
      : `<p class="hint">Click a file to see why it was kept or rejected. Rejected files are left out of videos unless you choose <em>Always include</em>.
         <button class="link" id="reanalyze" title="Run the quality check again, e.g. after adding files or changing settings">Check again</button></p>`}
    <div class="chips" role="toolbar" aria-label="Filter">
      ${["all", "keep", "reject", "image", "video", "banned", "pinned", ...reasons].map((f, i) =>
        `<button class="chip" data-f="${esc(f)}" aria-pressed="${i === 0}">${esc(plain(f))}</button>`).join("")}
      <input type="search" id="q" placeholder="filter by name" aria-label="Filter by name">
      <select id="sort" aria-label="Sort"><option value="time">capture time</option><option value="name">name</option><option value="kind">photos, then clips</option></select>
    </div>
    <div class="grid" id="grid">${assets.map((a) => `
      <button class="card ${esc(a.verdict)}" data-id="${esc(a.id)}" data-kind="${esc(a.kind)}" data-tags="${esc([a.verdict, a.kind, a.banned ? "banned" : "", a.pinned ? "pinned" : "", ...a.reasons.map((r) => r.split(":")[0])].join(" "))}" data-name="${esc(a.path.toLowerCase())}">
        <span class="pick" aria-hidden="true"></span>
        <img loading="lazy" alt="" src="/api/${state.slug}/thumb/${esc(a.id)}">
        <span class="meta"><span class="name">${esc(a.path)}</span>
          <span class="flags"><span class="badge ${esc(a.verdict)}">${esc(plain(a.verdict))}</span>${a.reasons.map((r) => `<span class="badge">${esc(plain(r.split(":")[0]))}</span>`).join("")}
          ${a.banned ? `<span class="badge failed">excluded</span>` : ""}${a.pinned ? `<span class="badge ok">always included</span>` : ""}</span>
          <span class="muted">${a.width ?? "?"}×${a.height ?? "?"}${a.duration_s ? ` · ${a.duration_s.toFixed(1)} s` : ""}${a.hdr && a.hdr !== "sdr" ? ` · ${esc(a.hdr.toUpperCase())}` : ""}</span>
        </span></button>`).join("")}</div>
    <div class="select-bar" id="select-bar" hidden><strong id="sel-n">0 photos</strong>
      <span class="muted small-note">Click kept photos in the order the tour should visit them, or to ask the AI about them.</span><span style="flex:1"></span>
      <button id="sel-cancel">Cancel</button><button id="sel-ai" disabled title="The AI director looks at each ticked photo, one after another, also with this page closed; the ideas wait in each photo's suggestions">Ask the AI for frames</button>
      <button class="primary" id="sel-go" disabled>Make the tour</button></div>`;
  const runAnalyze = guard(async (e) => {
    const b = e.currentTarget; b.setAttribute("aria-busy", "true"); b.disabled = true; b.textContent = "Checking…";
    const j = await waitJob((await submitJob("analyze")).id);
    if (j.status === "done") route();
  });
  $("#analyze-first")?.addEventListener("click", runAnalyze);
  $("#from-phone")?.addEventListener("click", guard(() => upload.open("add")));
  $("#reanalyze")?.addEventListener("click", runAnalyze);
  $("#mk-montage")?.addEventListener("click", guard(async (e) => {
    const b = e.currentTarget;
    if (!hasMontage) {
      b.disabled = true; b.setAttribute("aria-busy", "true"); b.textContent = "Planning montage…";
      const music = (await api("/api/music"))[0];
      const j = await waitJob((await submitJob("plan", { stream: "smart_montage", set: music ? { music: music.path } : {} })).id);
      if (j.status !== "done") { b.disabled = false; b.textContent = "Make a montage"; return; }
    }
    location.hash = "#/edit/montage";
  }));
  // selecting photos for a (multi-photo) detail tour, in click order
  let picked = [];
  const grid0 = $("#grid");
  const showPicked = () => {
    grid0.querySelectorAll(".card").forEach((c) => {
      const k = picked.indexOf(c.dataset.id); c.classList.toggle("picked", k >= 0);
      c.querySelector(".pick").textContent = k >= 0 ? k + 1 : "";
    });
    $("#sel-n").textContent = `${picked.length} photo${picked.length === 1 ? "" : "s"}`; $("#sel-go").disabled = $("#sel-ai").disabled = !picked.length;
  };
  const selecting = (on) => { main.classList.toggle("selecting", on); $("#select-bar").hidden = !on; $("#sel-tour") && ($("#sel-tour").hidden = on); if (!on) { picked = []; showPicked(); } };
  $("#sel-tour")?.addEventListener("click", () => selecting(!main.classList.contains("selecting")));
  if (assetId === "select") {  // from a video card or the tour editor: choose photos, starting from the current tour's
    const kept = new Set(photos.map((a) => a.id));
    await shared.load({ keys: ["tour_set"] });
    picked = shared.get("tour_set", []).filter((id) => kept.has(id));
    selecting(true); showPicked(); history.replaceState(null, "", "#/media");
  }
  $("#sel-cancel").addEventListener("click", () => selecting(false));
  $("#sel-ai").addEventListener("click", guard(async () => {  // one AI director job per photo, queued in one step
    const [dirs, models] = await Promise.all([api("/api/directions"), api("/api/director/models"), shared.load({ keys: ["direction"] })]);
    const name = shared.get("direction") || localStorage.getItem("ssshots.direction");
    const dir = dirs.find((d) => d.name === name) || dirs[0];
    const model = localStorage.getItem("ssshots.directorModel") || models.find((m) => m.default)?.key || "qwen3-vl-4b";
    const jobs = picked.map((id) => ({ kind: "director", slug: state.slug, params: { photo: id.slice(0, 12), action: "propose", model, n: 6, brief: dir?.text || "" } }));
    await api("/api/jobs/batch", { method: "POST", body: { jobs } });
    toast(`Queued for ${jobs.length} photo${jobs.length === 1 ? "" : "s"}${dir ? ` (direction: ${dir.name})` : ""}. The ideas appear in each photo's suggestions.`);
    selecting(false); refreshJobs();
  }));
  $("#sel-go").addEventListener("click", () => {
    shared.set("tour_set", picked);  // the Detail Tour's multi-photo set
    const first = picked[0]; selecting(false); location.hash = `#/edit/tour/${first}`;
  });
  let filter = "all";
  const grid = $("#grid"), sortBy = localStorage.getItem("ssshots.sort") || "time";
  $("#sort").value = sortBy;
  const byId = Object.fromEntries(assets.map((a) => [a.id, a]));
  const sort = () => {
    const how = $("#sort").value; localStorage.setItem("ssshots.sort", how);
    const key = (c) => { const a = byId[c.dataset.id]; return how === "name" ? a.path.toLowerCase() : how === "kind" ? a.kind + (a.time_utc || "") : (a.time_utc || "~") + a.path; };
    [...grid.querySelectorAll(".card")].sort((x, y) => key(x).localeCompare(key(y))).forEach((c) => grid.appendChild(c));
  };
  $("#sort").addEventListener("change", sort); sort();
  const apply = () => {
    const q = $("#q").value.toLowerCase();
    main.querySelectorAll(".card").forEach((c) => {
      c.hidden = !((filter === "all" || c.dataset.tags.split(" ").includes(filter)) && (!q || c.dataset.name.includes(q)));
    });
  };
  main.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.f; main.querySelectorAll(".chip").forEach((x) => x.setAttribute("aria-pressed", x === b)); apply();
  }));
  $("#q").addEventListener("input", apply);
  $("#grid").addEventListener("click", (e) => {
    const c = e.target.closest(".card"); if (!c) return;
    if (main.classList.contains("selecting")) {
      if (c.dataset.kind !== "image" || c.classList.contains("reject")) return toast("Only kept photos can go in a detail tour", true);
      const k = picked.indexOf(c.dataset.id); if (k >= 0) picked.splice(k, 1); else picked.push(c.dataset.id);
      return showPicked();
    }
    location.hash = `#/media/${c.dataset.id}`;
  });
  if (assetId && assetId !== "select") await openInspector(assetId);
}

async function openInspector(id) {
  const d = await api(`/api/${state.slug}/assets/${id}`);
  const a = d.asset, isVideo = a.kind === "video";
  document.querySelector(".inspector")?.remove();
  const el = document.createElement("aside");
  el.className = "inspector"; el.setAttribute("aria-label", `Inspector for ${a.path}`);
  const rois = (d.rois || []).slice(0, 12).map((r) => {
    const [x0, y0, x1, y1] = r.box;
    return `<div class="roi ${esc(r.verdict)}" style="left:${(100 * x0) / a.width}%;top:${(100 * y0) / a.height}%;width:${(100 * (x1 - x0)) / a.width}%;height:${(100 * (y1 - y0)) / a.height}%">
      ${r.verdict === "keep" ? `<span>${esc(r.label || "")} ${r.scores?.zoom ? r.scores.zoom + "×" : ""}</span>` : ""}</div>`;
  }).join("");
  el.innerHTML = `
    <button class="close ghost" aria-label="Close inspector">✕</button>
    <h1 style="word-break:break-all">${esc(a.path)}</h1>
    <div class="row" style="margin-bottom:10px"><span class="badge ${esc(a.verdict)}">${esc(plain(a.verdict))}</span>
      ${a.reasons.map((r) => `<span class="badge" title="${esc(r)}">${esc(plain(r.split(":")[0]))}</span>`).join("")}
      <span style="flex:1"></span>
      ${isVideo ? "" : `<a class="button primary" href="#/edit/tour/${esc(a.id)}" data-solo="${esc(a.id)}">Make a detail tour</a>`}</div>
    <div class="stage">${isVideo ? `<video controls preload="metadata" src="/api/${state.slug}/proxy/${esc(a.id)}#t=0.5"></video>`
      : `<span class="pic"><img alt="${esc(a.path)}" src="/api/${state.slug}/proxy/${esc(a.id)}">${rois}</span>`}</div>
    <h2>Your choices</h2>
    <div class="row">
      <button id="pin" class="toggle" aria-pressed="${d.pinned}" title="Always use this in montages, even if the quality check rejected it">${d.pinned ? "✓ Always included" : "Always include"}</button>
      <button id="ban" class="danger" aria-pressed="${d.banned}" title="Never use this file in any video">${d.banned ? "✕ Excluded" : "Exclude"}</button>
    </div>
    <div class="row" style="margin-top:8px">
      <label title="Your own verdict, used to measure and tune the quality check (Settings)">Your verdict <select id="label">${["", "keep", "reject", "reject:blurry", "reject:too_shaky", "reject:pocket", "reject:duplicate_of", "reject:low_resolution", "reject:overexposed", "reject:underexposed"]
        .map((v) => `<option value="${v}" ${v === (d.label || "") ? "selected" : ""}>${v || "(no label)"}</option>`).join("")}</select></label>
    </div>
    ${isVideo ? "" : `<div class="row" style="margin-top:8px">
      <span title="Photos stored sideways without an orientation tag are stood upright automatically; you can turn any photo">Upright:
        ${a.turn ? (a.turn_source === "auto" ? `turned ${a.turn === 270 ? "90° left" : a.turn === 90 ? "90° right" : "180°"} automatically` : `turned ${a.turn === 270 ? "90° left" : a.turn === 90 ? "90° right" : "180°"} by you`) : (a.turn_source === "user" ? "kept as stored, by you" : "as stored")}</span>
      <button id="rot-left" title="Turn 90° to the left">⟲</button><button id="rot-right" title="Turn 90° to the right">⟳</button>
      ${a.turn_source === "user" ? `<button id="rot-auto" class="ghost" title="Forget your turn and let SSShots decide">Automatic</button>` : ""}</div>`}
    <p class="muted" style="font-size:12px">Saved to <code>overrides.yaml</code> and <code>labels.yaml</code>; videos pick them up the next time they're made.</p>
    ${isVideo ? videoCharts(d) : photoFacts(d)}
    <h2>Metadata</h2>
    <dl class="kv">${[["id", a.id], ["size", `${a.width}×${a.height}`], ["rotation", a.rotation], ["upright turn", a.turn ? `${a.turn}° clockwise (${a.turn_source}${a.turn_confidence ? `, confidence ${a.turn_confidence}` : ""})` : null], ["duration", a.duration_s && fmtS(a.duration_s)],
      ["fps", a.fps], ["VFR", a.is_vfr], ["HDR", a.hdr], ["bit depth", a.bit_depth], ["audio", a.has_audio],
      ["captured (UTC)", a.time_utc], ["time source", `${a.time_source ?? ""} (confidence ${a.time_confidence ?? "?"})`],
      ["device", a.device_id], ["GPS", a.gps ? `${a.gps.lat.toFixed(5)}, ${a.gps.lon.toFixed(5)}` : null]]
      .filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    <h2>Decisions about this file (${d.decisions.length})</h2>
    <table><tr><th>stage</th><th>subject</th><th>verdict</th><th>reason</th></tr>
      ${d.decisions.slice(0, 60).map((x) => `<tr><td>${esc(x.stage)}</td><td class="mono">${esc(x.subject.includes("@") ? "@" + x.subject.split("@")[1] : "file")}</td>
        <td><span class="badge ${esc(x.verdict)}">${esc(x.verdict)}</span></td><td>${esc(x.reason)}</td></tr>`).join("")}</table>`;
  document.body.appendChild(el);
  const close = () => { el.remove(); if (location.hash.split("/").length > 2) history.replaceState(null, "", "#/media"); };
  el.querySelector(".close").addEventListener("click", close);
  el.querySelector("[data-solo]")?.addEventListener("click", async (e) => {  // a tour of just this photo, unless it's already in the tour
    e.preventDefault();
    const href = e.currentTarget.getAttribute("href");
    await shared.load({ keys: ["tour_set"] }).catch(() => {});
    if (!shared.get("tour_set", []).includes(a.id)) shared.set("tour_set", [a.id]);
    location.hash = href;
  });
  el.addEventListener("keydown", (e) => e.key === "Escape" && close());
  el.querySelector(".close").focus();
  const video = el.querySelector("video");
  if (video) el.querySelectorAll("svg.chart.seek").forEach((svg) => svg.addEventListener("click", (ev) => {
    // click a point on a chart: the preview jumps there (chart x is source seconds; the preview starts at 0)
    const r = svg.getBoundingClientRect(), d = svg.dataset, W = +d.w, pad = +d.pad;
    const fx = ((ev.clientX - r.left) / r.width) * W, t = +d.x0 + ((fx - pad) / (W - pad - 6)) * (+d.x1 - +d.x0);
    video.currentTime = Math.max(0, t - (a.proxy_map?.source_origin_s || 0)); video.play();
  }));

  $("#label", el).addEventListener("change", guard(async (e) => {
    const cur = await api(`/api/${state.slug}/labels`);
    await api(`/api/${state.slug}/labels`, { method: "POST", body: { path: a.path, label: e.target.value || null, mtime: cur.mtime } });
    toast(e.target.value ? `Labelled ${e.target.value}` : "Label removed");
  }));
  const rotate = (turn) => guard(async () => {  // save the turn, then re-check so the photo's copies are made upright
    const cur = await api(`/api/${state.slug}/overrides`);
    await api(`/api/${state.slug}/rotate/${a.id}`, { method: "POST", body: { turn, mtime: cur.mtime } });
    toast("Turning the photo…");
    const j = await waitJob((await submitJob("analyze")).id);
    if (j.status === "done") { route(); openInspector(id); }
  });
  const turned = (by) => ((a.turn || 0) + by + 360) % 360;
  $("#rot-left", el)?.addEventListener("click", rotate(turned(-90)));
  $("#rot-right", el)?.addEventListener("click", rotate(turned(90)));
  $("#rot-auto", el)?.addEventListener("click", rotate(null));
  for (const key of ["ban", "pin"]) {
    $(`#${key}`, el).addEventListener("click", guard(async (e) => {
      const on = e.target.getAttribute("aria-pressed") !== "true";
      const cur = await api(`/api/${state.slug}/overrides`);
      await api(`/api/${state.slug}/overrides/${key}`, { method: "POST", body: { value: a.id.slice(0, 12), present: on, mtime: cur.mtime } });
      toast(on ? (key === "ban" ? "Excluded from videos" : "Always included in montages") : "Undone");
      openInspector(id);
    }));
  }
}

function photoFacts(d) {
  const m = d.photo_metrics;
  return m ? `<h2>Quality</h2><dl class="kv"><dt>sharpness (p90 tile)</dt><dd>${m.sharp_p90.toFixed(1)} <span class="muted">(limit ${state.config.quality.photo_sharpness_min})</span></dd>
    <dt>clipped highlights / shadows</dt><dd>${(100 * m.clip_high).toFixed(2)}% / ${(100 * m.clip_low).toFixed(2)}%</dd>
    <dt>perceptual hash</dt><dd class="mono">${esc(m.phash)}</dd></dl>
    ${d.rois ? `<p class="muted" style="font-size:12px">Boxes on the photo: detail regions from the last tour plan (green = chosen).</p>` : ""}` : "";
}

// SVG line chart: series [{ys, color, label}], xs shared; bands [{x0,x1,color}]; hline {y,color,label}
function lineChart({ xs, series, bands = [], hlines = [], height = 90, ymax, unit = "" }) {
  const W = 700, H = height, pad = 26;
  const x0 = xs[0] ?? 0, x1 = xs[xs.length - 1] ?? 1;
  const top = ymax ?? Math.max(1e-9, ...series.flatMap((s) => s.ys), ...hlines.map((h) => h.y)) * 1.1;
  const X = (x) => pad + ((x - x0) / Math.max(1e-9, x1 - x0)) * (W - pad - 6);
  const Y = (y) => H - 14 - (Math.min(y, top) / top) * (H - 22);
  const path = (ys) => ys.map((y, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(y).toFixed(1)}`).join("");
  return `<svg class="chart seek" viewBox="0 0 ${W} ${H}" role="img" data-x0="${x0}" data-x1="${x1}" data-pad="${pad}" data-w="${W}">
    ${bands.map((b) => `<rect x="${X(b.x0)}" y="4" width="${Math.max(1, X(b.x1) - X(b.x0))}" height="${H - 18}" fill="${b.color}" opacity=".18"/>`).join("")}
    ${hlines.map((h) => `<line x1="${pad}" x2="${W - 6}" y1="${Y(h.y)}" y2="${Y(h.y)}" stroke="${h.color}" stroke-dasharray="4 3"/><text x="${W - 8}" y="${Y(h.y) - 3}" text-anchor="end">${esc(h.label)}</text>`).join("")}
    ${series.map((s) => `<path d="${path(s.ys)}" fill="none" stroke="${s.color}" stroke-width="1.6"/>`).join("")}
    <text x="2" y="12">${esc(series.map((s) => s.label).join(" · "))}${unit ? ` (${esc(unit)})` : ""}</text>
    <text x="${pad}" y="${H - 2}">${x0.toFixed(1)} s</text><text x="${W - 6}" y="${H - 2}" text-anchor="end">${x1.toFixed(1)} s</text>
  </svg>`;
}

function videoCharts(d) {
  const w = d.windows, q = state.config.quality;
  let html = "";
  if (w && w.cells?.length) {
    const xs = w.cells.map((c) => (c.t0 + c.t1) / 2);
    const colour = { trimmed: "var(--trim)", blurry: "var(--r-blurry)", too_shaky: "var(--r-shaky)", pocket: "var(--r-pocket)" };
    const bands = w.cells.filter((c) => c.reason).map((c) => ({ x0: c.t0, x1: c.t1, color: colour[c.reason] || "var(--warn)" }));
    const kept = w.windows.filter((x) => x.verdict === "keep").map((x) => ({ x0: x.t0, x1: x.t1, color: "var(--keep)" }));
    html += `<h2>Quality over time</h2>
      <p class="muted" style="font-size:12px">Shaded: problem cells (grey trimmed, orange blurry, red shaky, dark pocket). Dashed: current limits. ${w.shots.length} shot(s); trims ${w.trim[0]} s / ${w.trim[1]} s.</p>
      ${lineChart({ xs, series: [{ ys: w.cells.map((c) => c.jitter), color: "var(--r-shaky)", label: "shake" }], bands, hlines: [{ y: q.jitter_max, color: "var(--r-shaky)", label: "limit" }] })}
      ${lineChart({ xs, series: [{ ys: w.cells.map((c) => c.sharp), color: "var(--accent)", label: "sharpness" }], bands, hlines: [{ y: q.video_sharpness_min, color: "var(--r-blurry)", label: "floor" }] })}
      ${lineChart({ xs, series: [{ ys: w.cells.map(() => 0), color: "transparent", label: `kept windows (${kept.length})` }], bands: kept, height: 40, ymax: 1 })}`;
  }
  const au = d.audio;
  if (au && au.rms_db?.length) {
    const xs = au.rms_db.map((_, i) => au.origin_s + i / au.env_hz);
    const speech = (au.speech || []).map(([s0, s1]) => ({ x0: s0, x1: s1, color: "var(--accent)" }));
    const tags = (d.audio_tags?.per_second || []);
    const top = {};
    tags.forEach((s) => s.top.forEach(([n, p]) => (top[n] = Math.max(top[n] || 0, p))));
    html += `<h2>Sound</h2>
      ${lineChart({ xs, series: [{ ys: au.rms_db.map((v) => Math.max(0, v + 60)), color: "var(--keep)", label: "loudness (dB above -60)" }], bands: speech, height: 80, ymax: 60 })}
      <p class="muted" style="font-size:12px">Blue: speech (${(au.speech || []).length} segment(s)). Tags: ${Object.entries(top).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([n, p]) => `${esc(n)} ${(100 * p).toFixed(0)}%`).join(", ") || "none"}
      ${tags.length ? `· ambient interest ${(tags.reduce((s, t) => s + t.interest, 0) / tags.length).toFixed(2)}` : ""}</p>`;
  }
  return html;
}

// ---------- Videos (home) ----------------------------------------------------------------------------------
async function viewVideos() {
  const [cards, assets, exported] = await Promise.all([api(`/api/${state.slug}/videos`), api(`/api/${state.slug}/assets`),
    api(`/api/${state.slug}/exports`).catch(() => null)]);  // null: the running app is older than this page
  if (!assets.length) {
    main.innerHTML = `<h1>Your videos</h1><div class="next-step"><p><strong>First, check this trip's photos and clips.</strong>
      SSShots measures sharpness, shake and exposure, finds duplicates and listens for speech; then it can make videos from the best of them.</p>
      <a class="button primary cta" href="#/media">Go to Library</a></div>`;
    return;
  }
  const NEXT = { edited: "preview", stale: "preview", previewed: "render", exported: null };
  const card = (v) => {
    const isM = v.stream === "smart_montage";
    if (!v.exists) {
      return `<article class="vcard empty-card"><div class="vthumb placeholder">${isM ? "🎞" : "🔍"}</div><div class="vbody">
        <h2>${isM ? "Montage" : "Detail tour"}</h2>
        <p class="muted">${isM ? "The best moments of the whole trip, cut to music." : "The camera glides over one or more photos, stopping on the details."}</p>
        <div class="row">${isM ? `<button class="primary" data-make="montage">Make a montage</button>` : `<a class="button primary" href="#/media/select">Choose photos…</a>`}</div></div></article>`;
    }
    const next = NEXT[v.status];
    const src = v.watch ? `/api/${state.slug}/file?path=${encodeURIComponent(v.watch)}` : null;
    return `<article class="vcard" data-stream="${esc(v.stream)}">
      <div class="vthumb">${src ? `<video controls preload="none" poster="/api/${state.slug}/thumb/${esc(v.thumb)}" src="${src}"></video>`
        : `<img alt="" src="/api/${state.slug}/thumb/${esc(v.thumb)}"><span class="novideo">no video yet</span>`}</div>
      <div class="vbody">
        <h2>${esc(v.title)}</h2>
        <p class="muted">${esc(v.subtitle)}</p>
        <p class="small-note">${v.seconds} s · ${isM ? `${v.shots} shots` : `${v.photos.length} photo${v.photos.length === 1 ? "" : "s"}`} · ${esc(v.size.replace("x", "×"))}</p>
        <p class="vstatus ${esc(v.status)}">${esc(v.status_text)}</p>
        <div class="row">
          <a class="button ${next ? "" : "primary"}" href="${esc(v.edit)}" data-edit="${esc(v.stream)}">Edit</a>
          ${next === "preview" ? `<button class="primary" data-run="preview">▶ Update preview</button>` : ""}
          ${next === "render" || next === "preview" ? `<button class="${next === "render" ? "primary" : ""}" data-run="render">Export final</button>` : `<button data-run="render">Export again</button>`}
        </div>
        <p class="links">${isM ? "" : `<a href="#/media/select" title="Choose different photos for the tour">Change photos</a>`}
          <a href="#/compare/${esc(v.stream)}">Compare versions</a></p></div></article>`;
  };
  const file = (p) => `/api/${state.slug}/file?path=${encodeURIComponent(p)}`;
  const exportCard = (x, n) => `<article class="vcard export" data-n="${n}">
      <div class="vthumb"><video controls preload="${x.thumb ? "none" : "metadata"}" ${x.thumb ? `poster="/api/${state.slug}/thumb/${esc(x.thumb)}"` : ""} src="${file(x.file)}${x.thumb ? "" : "#t=1"}"></video></div>
      <div class="vbody"><h2>${esc(x.title)}</h2>${x.subtitle ? `<p class="muted">${esc(x.subtitle)}</p>` : ""}
        <p class="small-note">${x.seconds ? `${x.seconds} s · ` : ""}${x.size ? `${esc(x.size.replace("x", "×"))} · ` : ""}${x.mb} MB · ${when(x.exported)}</p>
        <div class="row"><a class="button primary" href="#/post/${esc(x.stream)}/${esc(x.id)}" title="Caption, place, hashtags, cover; then share to Instagram">Instagram</a>
          <a class="button" href="${file(x.file)}" download="${esc(x.download)}">Download</a>
          <button data-del-export>Delete</button></div>
        <p class="links">${x.photos.length ? `<a href="#/edit/tour/${esc(x.photos[0])}" data-again title="Opens these photos with their frames as they are now">Edit these photos</a>` : ""}
          ${x.report ? `<a href="${file(x.report)}" target="_blank" rel="noopener">Report</a>` : ""}</p></div></article>`;
  const library = exported === null ? `<p class="hint">Restart <code>ssshots ui</code> to see your exports here.</p>`
    : exported.length ? `<div class="vgrid exports">${exported.map(exportCard).join("")}</div>`
      : `<p class="hint">Nothing exported yet. <strong>Export final</strong> saves a video here.</p>`;
  main.innerHTML = `<div class="page-head"><h1>Your videos</h1><span class="muted where">${esc(state.inputs.find((i) => i.slug === state.slug)?.input_dir || "")}</span></div>
    <h2 class="vhead">In progress</h2>
    <div class="vgrid">${cards.map(card).join("")}</div>
    <p class="hint" style="margin-top:14px">Make as many videos as you like: choose other photos, or change the montage, and export again. Every export is kept below.
      Photos and clips are in the <a href="#/media">Library</a>.</p>
    <h2 class="vhead">Exports${exported?.length ? ` <span class="muted">${exported.length} · ${(exported.reduce((t, x) => t + x.mb, 0)).toFixed(0)} MB</span>` : ""}</h2>${library}`;
  main.querySelectorAll(".export [data-again]").forEach((a) => a.addEventListener("click", () => {
    shared.set("tour_set", exported[a.closest(".vcard").dataset.n].photos);
  }));
  main.querySelectorAll("[data-del-export]").forEach((b) => b.addEventListener("click", guard(async () => {
    const el = b.closest(".vcard"), x = exported[el.dataset.n];
    if (!confirm(`Delete this ${x.title.toLowerCase()}${x.subtitle ? ` (${x.subtitle})` : ""}, exported ${when(x.exported)}? The video file is removed for good. Your photos and frames stay.`)) return;
    const v = el.querySelector("video"); v.pause(); v.removeAttribute("src"); v.load();  // let go of the file first
    b.disabled = true;
    try { await api(`/api/${state.slug}/exports/${x.stream}/${x.id}`, { method: "DELETE" }); toast("Export deleted"); } finally { viewVideos(); }
  })));
  const byStream = Object.fromEntries(cards.map((v) => [v.stream, v]));
  main.querySelectorAll("[data-edit]").forEach((a) => a.addEventListener("click", () => {
    const v = byStream[a.dataset.edit];  // the tour editor works on the tour's photo set
    if (v.stream === "detail_tour" && v.photos.length) shared.set("tour_set", v.photos.map((ph) => ph.id));
  }));
  main.querySelector("[data-make]")?.addEventListener("click", guard(async (e) => {
    const b = e.currentTarget; b.disabled = true; b.textContent = "Planning montage…";
    const music = (await api("/api/music"))[0];
    const j = await waitJob((await submitJob("plan", { stream: "smart_montage", set: music ? { music: music.path } : {} })).id);
    if (j.status === "done") location.hash = "#/edit/montage"; else { b.disabled = false; b.textContent = "Make a montage"; }
  }));
  main.querySelectorAll("[data-run]").forEach((b) => b.addEventListener("click", guard(async () => {
    const v = byStream[b.closest(".vcard").dataset.stream], kind = b.dataset.run;
    main.querySelectorAll("[data-run]").forEach((x) => (x.disabled = true));
    b.setAttribute("aria-busy", "true"); b.textContent = kind === "render" ? "Exporting… (a few minutes)" : "Updating preview…";
    // same settings the video was made with, plus your latest edits
    const ps = v.plan_settings, params = { stream: v.stream, set: ps.set };
    if (ps.style) params.style = ps.style;
    if (ps.photos.length) params.photos = ps.photos;
    const j = await waitJob((await submitJob("plan", params, { profile: false })).id);
    if (j.status === "done") {
      const r = await waitJob((await submitJob(kind, { stream: v.stream })).id);
      if (r.status === "done") toast(kind === "render" ? "Exported: it's in Exports below" : "Preview updated");
    }
    if (location.hash === "#/videos" || location.hash === "" || location.hash === "#/") viewVideos();
  })));
}

// ---------- Decisions ----------------------------------------------------------------------------------------
async function viewDecisions() {
  main.innerHTML = `<h1>Decisions</h1>
    <div class="actions panel"><select id="stage" aria-label="Stage"><option value="">all stages</option></select>
      <select id="verdict" aria-label="Verdict"><option value="">all verdicts</option>${["keep", "reject", "select", "skip", "trim", "adjust"].map((v) => `<option>${v}</option>`).join("")}</select>
      <input type="search" id="dq" placeholder="search reason, file, metric…" aria-label="Search decisions"><span class="muted" id="dcount"></span></div>
    <div class="panel" style="padding:0;overflow:auto"><table id="dtable"></table></div>`;
  const load = guard(async () => {
    const params = new URLSearchParams({ stage: $("#stage").value, verdict: $("#verdict").value, q: $("#dq").value, limit: 500 });
    [...params.keys()].forEach((k) => !params.get(k) && params.delete(k));
    const r = await api(`/api/${state.slug}/decisions?${params}`);
    const stageSel = $("#stage");
    if (stageSel.options.length === 1) r.stages.forEach((s) => stageSel.add(new Option(s, s)));
    $("#dcount").textContent = `${r.total} decision(s)${r.total > r.rows.length ? `, showing ${r.rows.length}` : ""}`;
    $("#dtable").innerHTML = `<tr><th>stage</th><th>file</th><th>part</th><th>verdict</th><th>reason</th><th>metrics</th></tr>` +
      r.rows.map((x) => `<tr><td>${esc(x.stage)}</td><td>${x.path ? `<a href="#/media/${esc(x.subject.split("@")[0])}">${esc(x.path)}</a>` : esc(x.subject)}</td>
        <td class="mono">${esc(x.subject.includes("@") ? x.subject.split("@")[1] : "")}</td><td><span class="badge ${esc(x.verdict)}">${esc(x.verdict)}</span></td>
        <td>${esc(x.reason)}</td><td class="mono" style="font-size:11.5px">${esc(Object.entries(x.metrics).map(([k, v]) => `${k}=${typeof v === "number" ? +v.toFixed(4) : JSON.stringify(v)}`).join(" "))}</td></tr>`).join("");
  });
  ["stage", "verdict"].forEach((id) => $("#" + id).addEventListener("change", load));
  let t; $("#dq").addEventListener("input", () => { clearTimeout(t); t = setTimeout(load, 250); });
  await load();
}

// ---------- Outputs ------------------------------------------------------------------------------------------
async function viewOutputs() {
  const out = await api(`/api/${state.slug}/outputs`);
  const file = (stream, f) => `/api/${state.slug}/file?path=${encodeURIComponent(`${stream}/${f}`)}`;
  const blocks = await Promise.all(Object.entries(out).map(async ([stream, o]) => {
    // both renders are shown (Final and the 540p Preview), each with its own staleness check and report
    const vids = ["final.mp4", "preview.mp4"].filter((f) => o.files.includes(f));
    const panes = await Promise.all(vids.map(async (vid, k) => {
      const repName = vid.replace(".mp4", "_report.txt");
      const rep = o.files.includes(repName) ? await api(file(stream, repName)) : "";
      const stale = o.mtimes[vid] < (o.mtimes["edit_plan.json"] || 0);
      return `<div class="pane" data-pane="${esc(vid)}" ${k ? "hidden" : ""}>
        ${stale ? `<p class="badge running" role="alert">You've changed this video since this file was made: export or preview again to see the changes.</p>` : ""}
        <p class="muted small-note">rendered ${when(new Date(o.mtimes[vid] * 1000).toISOString())}</p>
        <video class="player" controls preload="metadata" src="${file(stream, vid)}#t=0.5"></video>
        ${rep ? `<h2>Render report</h2><pre class="report">${esc(rep)}</pre>` : ""}</div>`;
    }));
    const tabs = vids.length > 1 ? `<div class="seg" role="tablist" aria-label="Render">${vids.map((v, k) =>
      `<label><input type="radio" name="vid-${esc(stream)}" value="${esc(v)}" ${k ? "" : "checked"}><span>${v === "final.mp4" ? "Final" : "Preview 540p"}</span></label>`).join("")}</div>` : "";
    const title = { smart_montage: "Montage", detail_tour: "Detail tour" }[stream] || stream;
    const edit = stream === "smart_montage" ? "#/edit/montage" : "#/videos";
    const hasFinal = vids.includes("final.mp4"), finalStale = hasFinal && o.mtimes["final.mp4"] < (o.mtimes["edit_plan.json"] || 0);
    return `<div class="panel output" style="margin-bottom:16px"><div class="row"><h1 style="margin:0">${esc(title)}</h1>${tabs}
      <span style="flex:1"></span><a class="button" href="${edit}">Edit</a>
      ${o.plan ? `<button class="${!hasFinal || finalStale ? "primary" : ""}" data-export="${esc(stream)}">${hasFinal && !finalStale ? "Export again" : "Export final video"}</button>` : ""}</div>
      ${o.plan ? `<p class="muted">${o.plan.items} shots · ${o.plan.audio_items} sound item(s) · ${o.plan.seconds} s · ${esc(o.plan.size)}</p>` : ""}
      ${panes.join("") || `<p class="muted">Not rendered yet.</p>`}
      <details><summary class="muted small-note">Files</summary><div class="row" style="margin:8px 0">${o.files.map((f) => `<a href="${file(stream, f)}" target="_blank" rel="noopener">${esc(f)}</a>`).join(" · ")}</div></details></div>`;
  }));
  main.innerHTML = `<a class="crumb" href="#/videos">‹ Videos</a><h1>Files &amp; render reports</h1>${blocks.join("") || `<div class="next-step"><p><strong>No videos yet.</strong> Make one from the Library:
    a montage of the whole trip, or a detail tour of your favourite photos.</p><a class="button primary cta" href="#/media">Go to Library</a></div>`}`;
  main.querySelectorAll("[data-export]").forEach((b) => b.addEventListener("click", guard(async () => {
    b.disabled = true; b.setAttribute("aria-busy", "true"); b.textContent = "Exporting… (a few minutes)";
    const j = await waitJob((await submitJob("render", { stream: b.dataset.export })).id);
    if (j.status === "done") { toast("Final video ready"); viewOutputs(); } else { b.disabled = false; b.textContent = "Export final video"; }
  })));
  main.querySelectorAll(".output").forEach((box) => box.querySelectorAll('.seg input').forEach((r) => r.addEventListener("change", () => {
    box.querySelectorAll(".pane").forEach((p) => { p.hidden = p.dataset.pane !== r.value; p.querySelector("video")?.pause(); });
  })));
}

// ---------- Status -------------------------------------------------------------------------------------------
async function viewStatus() {
  const caps = await api("/api/capabilities");
  main.innerHTML = `<h1>Status</h1>
    <div class="panel"><div class="row"><strong>Machine checks</strong><button id="run-doctor">Run checks</button>
      <span class="muted">Encoder in use: <strong>${esc(caps.video_encoder || "unknown (run checks)")}</strong></span></div>
      <div id="checks" style="margin-top:10px"></div></div>
    <h2>Inputs</h2><div class="panel" style="padding:0"><table><tr><th>folder</th><th class="num">files</th><th class="num">kept</th><th>plans</th><th>last run</th></tr>
      ${state.inputs.map((i) => `<tr><td>${esc(i.input_dir)}</td><td class="num">${i.assets}</td><td class="num">${i.kept}</td><td>${esc(i.streams.join(", ") || "–")}</td>
        <td>${i.last_run ? `${esc(i.last_run.command)} · <span class="badge ${esc(i.last_run.status)}">${esc(i.last_run.status)}</span> · ${when(i.last_run.started)}` : "–"}</td></tr>`).join("")}</table></div>`;
  $("#run-doctor").addEventListener("click", guard(async () => {
    const job = await submitJob("doctor");
    const poll = setInterval(guard(async () => {
      const j = await api(`/api/jobs/${job.id}`);
      if (FINISHED.includes(j.status)) {
        clearInterval(poll);
        $("#checks").innerHTML = j.summary?.checks ? `<table><tr><th>check</th><th>status</th><th>detail</th><th>fix</th></tr>${j.summary.checks.map((c) =>
          `<tr><td>${esc(c.name)}</td><td><span class="badge ${esc(c.status)}">${esc(c.status)}</span></td><td>${esc(c.detail)}</td><td class="muted">${esc(c.fix)}</td></tr>`).join("")}</table>` : esc(j.error);
      }
    }), 1000);
  }));
}

// ---------- Phone access (laptop only) ---------------------------------------------------------------------------
async function viewPhone() {
  if (state.remote) { main.innerHTML = `<div class="empty">Phone access is set up on the laptop.</div>`; return; }
  const r = await api("/api/remote");
  const lines = (a) => esc(a.join("\n"));
  main.innerHTML = `<h1>Phone access</h1>
    <p class="muted">Use SSShots from your phone, anywhere, through your private Tailscale network. The laptop does all the work.
      Setup steps: <code>docs/REMOTE.md</code>.</p>
    <div class="panel"><p>${r.enabled ? `<span class="badge done">On</span> Tailscale forwards to port ${esc(r.port)}${r.url ? ` · phone address <strong>${esc(r.url)}</strong>` : ""}`
      : `<span class="badge">Off</span> Start SSShots with <code>uv run ssshots ui --remote</code> to let your phone in.`}</p>
      ${r.hosts.length ? "" : `<p class="warn">The laptop's Tailscale name isn't known yet: install Tailscale, or type it below.</p>`}
      <div class="row"><button class="primary" id="ph-pair">${r.paired ? "Pair another phone" : "Pair a phone"}</button>
        <span class="muted">${r.paired ? `Last code made ${esc(when(r.token_created))}. A new code replaces it; phones already in stay in.` : "Shows a code to scan with the phone's camera."}</span></div>
      <div id="ph-code"></div></div>
    <h2>Phones signed in</h2>
    <div class="panel">${r.sessions.length ? `<table><tr><th>device</th><th>signed in</th><th>last used</th><th></th></tr>${r.sessions.map((s) =>
      `<tr><td>${esc(s.device)}</td><td>${esc(when(s.created))}</td><td>${esc(when(s.last_used))}</td>
        <td><button class="ghost small" data-out="${esc(s.id)}">Sign out</button></td></tr>`).join("")}</table>` : `<p class="muted">None.</p>`}
      <p><button class="danger" id="ph-reset">Lost a phone? Sign out every phone</button> <span class="muted">Also cancels the pairing code.</span></p></div>
    <h2>Settings</h2>
    <div class="panel">
      <label class="block">Photo folders the phone may add as projects (one per line; empty: existing projects only)
        <textarea id="ph-roots" rows="3" spellcheck="false">${lines(r.photo_roots)}</textarea></label>
      <label class="block">Where photos and videos sent from the phone go (a folder per new project; empty: the default)
        <textarea id="ph-upload" rows="1" spellcheck="false">${esc(r.upload_root || "")}</textarea></label>
      <label class="block">This laptop's Tailscale name (found automatically when Tailscale runs)
        <textarea id="ph-hosts" rows="1" spellcheck="false" placeholder="laptop.tail1234.ts.net">${lines(r.hosts)}</textarea></label>
      <label class="block">Only these Tailscale accounts (optional, one per line)
        <textarea id="ph-logins" rows="1" spellcheck="false">${lines(r.allowed_logins)}</textarea></label>
      <button id="ph-save">Save settings</button></div>`;
  $("#ph-pair").addEventListener("click", guard(async () => {
    const p = await api("/api/remote/pair", { method: "POST", body: {} });
    $("#ph-code").innerHTML = `<div class="pair">${p.url ? `<div class="qr" aria-label="Pairing code">${p.qr}</div>` : ""}
      <p>${p.url ? "Scan this with the phone's camera (Tailscale must be on there), or open this link on the phone:"
        : "Type this code on the phone's sign-in page:"}</p>
      <p><code class="token">${esc(p.url || p.token)}</code></p>
      <p class="muted">Shown once. Anyone who has it and is in your Tailscale network can sign in, so don't share it.</p></div>`;
  }));
  main.querySelectorAll("[data-out]").forEach((b) => b.addEventListener("click", guard(async () => {
    await api(`/api/remote/sessions/${encodeURIComponent(b.dataset.out)}`, { method: "DELETE" }); toast("Signed out"); viewPhone();
  })));
  $("#ph-reset").addEventListener("click", guard(async () => {
    if (!confirm("Sign out every phone and cancel the pairing code? You'll need to pair again.")) return;
    await api("/api/remote/reset", { method: "POST", body: {} }); toast("Every phone signed out"); viewPhone();
  }));
  $("#ph-save").addEventListener("click", guard(async () => {
    const vals = (id) => $(id).value.split("\n").map((s) => s.trim()).filter(Boolean);
    for (const [key, id] of [["photo_roots", "#ph-roots"], ["upload_root", "#ph-upload"], ["hosts", "#ph-hosts"], ["allowed_logins", "#ph-logins"]])
      await api(`/api/remote/${key}`, { method: "PUT", body: { values: vals(id) } });
    toast("Saved"); viewPhone();
  }));
}

// ---------- start ----------------------------------------------------------------------------------------------
(async () => {
  shared = createShared(api, state);
  upload = createUpload({ api, esc, toast, state, loadInputs, route });
  try {
    state.remote = (await api("/api/session")).remote;
    document.body.classList.toggle("remote", state.remote);
    $("#phone-link").hidden = state.remote; $("#sign-out").hidden = !state.remote;
    if (state.remote) enablePhonePlay();  // videos: download first, then play (smooth on mobile data)
    if (state.remote) Object.assign($("#add-input"), { textContent: "＋ From phone", title: "Send photos and videos from this phone to the laptop" });
  } catch { /* older server */ }
  $("#sign-out").addEventListener("click", guard(async () => { await api("/api/logout", { method: "POST", body: {} }); location.href = "/login.html"; }));
  studio = createStudio({ api, esc, toast, guard, submitJob, waitJob, state, shared });
  tune = createTune({ api, esc, toast, guard, submitJob, state });
  timeline = createTimeline({ api, esc, toast, guard, submitJob, waitJob, state });
  post = createPost({ api, esc, toast, state, submitJob, waitJob, shared });
  try { state.config = await api("/api/config"); await loadInputs(); await refreshJobs(); } catch (e) { toast(e.message, true); }
  route();
})();
