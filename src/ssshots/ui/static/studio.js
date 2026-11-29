// Tour Studio (PLAN_002 UI-2): pick pan & zoom frames by hand on a deep-zoom photo, with AI assistance.
// Coordinates: frames/boxes are SOURCE display pixels (what the planner uses); OpenSeadragon works in
// MASTER pixels (the 6144 px render master the tiles are cut from). master = source / s, s = src_per_master.

/* global OpenSeadragon */
export function createStudio(h) {
  const { api, esc, toast, guard, submitJob, waitJob, state } = h;
  let S = null; // studio state for the open photo

  // ---------- entry ---------------------------------------------------------------------------------
  async function view(main, assetId) {
    if (S) leave();
    if (!assetId) return pickPhoto(main);
    const aspect = localStorage.getItem("ssshots.aspect") || "16:9";
    const info = await api(`/api/${state.slug}/tour/${assetId}?aspect=${encodeURIComponent(aspect)}`);
    S = { id: assetId, info, aspect, spec: structuredClone(info.spec), saved: JSON.stringify(info.spec), mtime: info.overrides_mtime,
          history: [], cur: JSON.stringify(info.spec), saving: false, saveError: null, conflict: null,
          checks: null, sugg: null, path: null, showAlt: false, showPath: true, sel: null, viewer: null, els: new Map(), timers: {} };
    main.innerHTML = layout(info);
    bindPanel(main);
    openViewer();
    renderPanel();
    refresh(true);
  }

  async function pickPhoto(main) {
    const assets = (await api(`/api/${state.slug}/assets`)).filter((a) => a.kind === "image" && a.verdict === "keep");
    main.innerHTML = `<h1>Detail tour</h1><p class="hint">A detail tour glides the camera across one photo (or several), stopping on the details.
      Pick a photo to start; you can also select several in the <a href="#/media">Library</a> (<em>Make a detail tour…</em>).</p>
      <div class="grid">${assets.map((a) => `<a class="card keep" href="#/tour/${esc(a.id)}"><img loading="lazy" alt="" src="/api/${state.slug}/thumb/${esc(a.id)}">
        <span class="meta"><span class="name">${esc(a.path)}</span><span class="muted">${a.width}×${a.height}</span></span></a>`).join("")
        || `<div class="empty">No kept photos yet: run Analyze first.</div>`}</div>`;
  }

  const tourSet = () => JSON.parse(localStorage.getItem(`ssshots.tour.${state.slug}`) || "[]");
  const saveTourSet = (ids) => localStorage.setItem(`ssshots.tour.${state.slug}`, JSON.stringify(ids));

  function layout(info) {
    const modes = { assist: ["Mine + AI", "Your frames, and the AI adds more"], manual: ["Only mine", "Exactly your frames"],
                    auto: ["AI picks all", "The AI chooses every frame"] };
    return `
    <div class="studio">
      <div class="studio-main">
        <div class="studio-bar">
          <strong class="studio-title">${esc(info.asset.path)}</strong>
          <button id="draw" class="primary" title="Drag on the photo to frame a detail (shortcut F)">＋ Draw frame</button>
          <button id="fit" title="Show the whole photo">Whole photo</button>
          <label class="row" style="gap:6px"><input type="checkbox" id="show-path" checked> camera path</label>
          <label class="row" style="gap:6px"><input type="checkbox" id="show-alt"> more AI ideas</label>
          <span class="row" style="margin-left:auto;gap:8px"><span class="save-state" id="dirty" aria-live="polite"></span>
            <button id="undo" class="small" disabled title="Undo (Ctrl+Z)">↶ Undo</button></span>
        </div>
        <div id="osd" class="osd" aria-label="Photo: scroll to zoom, drag to pan"></div>
        <div class="scrub panel">
          <button id="play" class="small" aria-label="Play the camera move">▶</button>
          <input type="range" id="scrub" min="0" max="0" value="0" aria-label="Position in the tour">
          <span class="mono" id="scrub-t">0.0 s</span>
          <span class="muted" id="duration"></span>
        </div>
        <div class="strip" id="strip" aria-label="Other photos"></div>
      </div>
      <aside class="studio-side">
        <div class="panel">
          <div id="conflict"></div>
          <h2 style="margin-top:0">Frames <span class="muted" id="frame-count"></span></h2>
          <p class="hint" id="mode-note" style="margin:0 0 8px"></p>
          <ol class="frames" id="frames"></ol>
          <div id="overlaps"></div>
          <h2>AI suggestions</h2>
          <div id="sugg"></div>
          <h2>What the camera sees</h2>
          <img id="preview" class="preview" alt="The video frame at the current position">
          <details class="settings">
            <summary>Tour settings</summary>
            <div class="field"><div class="small-note muted">Which frames</div>
              <div class="seg" role="radiogroup" aria-label="Which frames">${Object.entries(modes).map(([m, [label, tip]]) =>
                `<label title="${tip}"><input type="radio" name="mode" value="${m}"><span>${label}</span></label>`).join("")}</div></div>
            <div class="field"><div class="small-note muted">Order</div>
              <div class="seg" role="radiogroup" aria-label="Order">
                <label title="The order of your frame list"><input type="radio" name="order" value="keep"><span>My order</span></label>
                <label title="The shortest, smoothest camera path"><input type="radio" name="order" value="auto"><span>Best order</span></label></div></div>
            <div class="field"><label>Video shape <select id="aspect"><option value="16:9" ${S.aspect === "16:9" ? "selected" : ""}>Landscape 16:9</option>
              <option value="9:16" ${S.aspect === "9:16" ? "selected" : ""}>Portrait 9:16 (phone)</option></select></label></div>
            <div class="field"><label class="row" style="gap:6px"><input type="checkbox" id="in-tour"> Join with other photos into one tour</label>
              <p class="small-note muted" style="margin:2px 0 0">Numbered photos in the strip below play in that order.</p></div>
            <p class="small-note muted">Ending: ${esc(info.reveal_mode)} · saved automatically to <code>overrides.yaml</code>, so the command line uses your frames too.</p>
          </details>
          <div class="export-bar">
            <button id="do-preview" class="primary cta" title="Quick 540p video of the tour">▶ Make preview</button>
            <button id="do-render" title="Full-quality video">Export final</button>
            <span id="out-status" class="small-note"></span>
          </div>
        </div>
      </aside>
    </div>`;
  }

  // ---------- geometry ------------------------------------------------------------------------------
  const s = () => S.info.master.src_per_master;
  const A = () => (S.aspect === "9:16" ? 9 / 16 : 16 / 9);
  const toVp = (b) => S.viewer.viewport.imageToViewportRectangle(b[0] / s(), b[1] / s(), (b[2] - b[0]) / s(), (b[3] - b[1]) / s());
  const imgPt = (ev) => {
    const r = S.viewer.element.getBoundingClientRect();
    const p = S.viewer.viewport.viewerElementToImageCoordinates(new OpenSeadragon.Point(ev.clientX - r.left, ev.clientY - r.top));
    return { x: p.x * s(), y: p.y * s() }; // source px
  };
  const W = () => S.info.asset.width, H = () => S.info.asset.height;
  function clampBox(b) {
    let [x0, y0, x1, y1] = b; const w = x1 - x0, hh = y1 - y0;
    if (w > W()) { const k = W() / w; x1 = x0 + w * k; y1 = y0 + hh * k; }
    if (y1 - y0 > H()) { const k = H() / (y1 - y0); x1 = x0 + (x1 - x0) * k; y1 = y0 + (y1 - y0) * k; }
    const bw = x1 - x0, bh = y1 - y0;
    x0 = Math.min(Math.max(0, x0), W() - bw); y0 = Math.min(Math.max(0, y0), H() - bh);
    return [x0, y0, x0 + bw, y0 + bh].map((v) => Math.round(v));
  }
  function boxFrom(a, b) { // aspect-locked box from anchor a to pointer b
    let w = Math.max(Math.abs(b.x - a.x), Math.abs(b.y - a.y) * A()); const hh = w / A();
    const x0 = b.x >= a.x ? a.x : a.x - w, y0 = b.y >= a.y ? a.y : a.y - hh;
    return clampBox([x0, y0, x0 + w, y0 + hh]);
  }

  // ---------- viewer & overlays ----------------------------------------------------------------------
  function openViewer() {
    S.viewer = OpenSeadragon({
      element: document.getElementById("osd"), tileSources: `/api/${state.slug}/tiles/${S.id}.dzi`,
      showNavigationControl: false, showNavigator: true, navigatorPosition: "BOTTOM_RIGHT",
      maxZoomPixelRatio: 2, visibilityRatio: 1, constrainDuringPan: true, animationTime: 0.5,
      gestureSettingsMouse: { clickToZoom: false, dblClickToZoom: true },
    });
    S.viewer.addHandler("open", () => { drawOverlays(); drawPath(); });
    const layer = document.createElement("div");
    layer.className = "draw-layer"; layer.hidden = true;
    S.viewer.element.appendChild(layer);
    S.layer = layer;
    let start = null, temp = null;
    layer.addEventListener("pointerdown", (ev) => { start = imgPt(ev); layer.setPointerCapture(ev.pointerId); });
    layer.addEventListener("pointermove", (ev) => {
      if (!start) return;
      const b = boxFrom(start, imgPt(ev));
      if (!temp) { temp = document.createElement("div"); temp.className = "frame drawing"; S.viewer.addOverlay(temp, toVp(b)); }
      S.viewer.updateOverlay(temp, toVp(b));
      temp.dataset.box = JSON.stringify(b);
    });
    layer.addEventListener("pointerup", () => {
      if (temp) {
        const b = JSON.parse(temp.dataset.box); S.viewer.removeOverlay(temp); temp = null;
        if (b[2] - b[0] > 40) addFrame({ box: b });
      }
      start = null; setDraw(false);
    });
  }

  function setDraw(on) {
    S.layer.hidden = !on; S.viewer.setMouseNavEnabled(!on);
    document.getElementById("draw").setAttribute("aria-pressed", on);
  }

  function drawOverlays() {
    if (!S.viewer?.world.getItemCount()) return;
    for (const el of S.els.values()) S.viewer.removeOverlay(el);
    S.els.clear();
    const user = S.spec.mode === "auto" ? [] : S.spec.frames;
    user.forEach((f, i) => {
      const c = S.checks?.frames?.[i];
      const el = document.createElement("div");
      el.className = "frame" + (i === S.sel ? " sel" : "") + (c?.below_budget ? (f.keep_soft ? " soft-kept" : " soft") : "");
      el.innerHTML = `<span class="tag">${i + 1}${f.label ? " · " + esc(f.label) : ""}${c ? ` · ${c.zoom}×` : ""}</span>
        ${["nw", "ne", "sw", "se"].map((k) => `<i class="h ${k}" data-h="${k}"></i>`).join("")}`;
      S.viewer.addOverlay(el, toVp(f.box));
      S.els.set(`f${i}`, el);
      bindFrame(el, i);
    });
    const list = [...(S.sugg?.picks || []).map((b) => ({ ...b, kind: "pick" })),
                  ...(S.showAlt ? (S.sugg?.alternatives || []).map((b) => ({ ...b, kind: "alt" })) : [])];
    list.forEach((sg, j) => {
      const el = document.createElement("div");
      el.className = `sugg ${sg.kind}`;
      el.innerHTML = `<span class="tag">AI${sg.label ? " · " + esc(sg.label) : ""} ${sg.zoom}×
        <button class="mini" data-act="accept" title="Use this frame">✓</button><button class="mini" data-act="dismiss" title="Never suggest this again">✕</button></span>`;
      S.viewer.addOverlay(el, toVp(sg.box));
      S.els.set(`s${j}`, el);
      el.addEventListener("pointerdown", (ev) => { if (ev.target.closest("button")) ev.stopPropagation(); });  // buttons, not pans
      el.querySelector('[data-act="accept"]').addEventListener("click", (ev) => { ev.stopPropagation(); acceptSugg(sg); });
      el.querySelector('[data-act="dismiss"]').addEventListener("click", (ev) => { ev.stopPropagation(); dismissSugg(sg); });
    });
    drawPath();
  }

  function bindFrame(el, i) {
    el.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0) return;
      ev.stopPropagation(); ev.preventDefault();
      S.viewer.setMouseNavEnabled(false); el.setPointerCapture(ev.pointerId);
      select(i);
      const f = S.spec.frames[i], b0 = [...f.box], p0 = imgPt(ev), handle = ev.target.dataset.h;
      const anchor = handle ? { x: handle.includes("w") ? b0[2] : b0[0], y: handle.includes("n") ? b0[3] : b0[1] } : null;
      const move = (e) => {
        const p = imgPt(e);
        f.box = handle ? boxFrom(anchor, p) : clampBox([b0[0] + p.x - p0.x, b0[1] + p.y - p0.y, b0[2] + p.x - p0.x, b0[3] + p.y - p0.y]);
        S.viewer.updateOverlay(el, toVp(f.box));
      };
      const up = () => {
        el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up);
        S.viewer.setMouseNavEnabled(true); changed();
      };
      el.addEventListener("pointermove", move); el.addEventListener("pointerup", up);
    });
  }

  function drawPath() {
    if (S.pathEl) { S.viewer.removeOverlay(S.pathEl); S.pathEl = null; }
    if (!S.showPath || !S.path?.frames || !S.viewer?.world.getItemCount()) return;
    const mw = S.info.master.width, mh = S.info.master.height, k = s();
    const pts = S.path.frames.filter((_, i) => i % 3 === 0).map(([cx, cy]) => `${(cx / k).toFixed(1)},${(cy / k).toFixed(1)}`).join(" ");
    const t = +document.getElementById("scrub").value || 0;
    const [cx, cy, w] = S.path.frames[Math.min(t, S.path.frames.length - 1)];
    const vw = w / k, vh = vw / A();
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${mw} ${mh}`); svg.setAttribute("preserveAspectRatio", "none"); svg.classList.add("path-svg");
    svg.innerHTML = `<polyline points="${pts}" fill="none" stroke="#ffd34d" stroke-width="2.5" vector-effect="non-scaling-stroke" stroke-dasharray="6 5"/>
      <rect x="${cx / k - vw / 2}" y="${cy / k - vh / 2}" width="${vw}" height="${vh}" fill="none" stroke="#ffd34d" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
    S.viewer.addOverlay(svg, S.viewer.viewport.imageToViewportRectangle(0, 0, mw, mh));
    S.pathEl = svg;
  }

  // ---------- frame edits ----------------------------------------------------------------------------------
  function addFrame(f) {
    if (S.spec.mode === "auto") S.spec.mode = "assist";  // drawing a frame means you want it used
    S.spec.frames.push({ box: f.box, label: f.label || "", dwell_s: null, keep_soft: false });
    S.sel = S.spec.frames.length - 1; changed();
  }
  function acceptSugg(sg) { addFrame({ box: sg.box.map(Math.round), label: sg.label || "" }); }
  function dismissSugg(sg) { S.spec.dismissed.push(sg.box.map(Math.round)); changed(); }
  function select(i) { S.sel = i; document.querySelectorAll("#frames li").forEach((li, j) => li.classList.toggle("sel", j === i)); }
  function changed(fromUndo = false) {
    const now = JSON.stringify(S.spec);
    if (!fromUndo && now !== S.cur) { S.history.push(S.cur); if (S.history.length > 200) S.history.shift(); }
    S.cur = now;
    renderPanel(); drawOverlays();
    clearTimeout(S.timers.r); S.timers.r = setTimeout(() => refresh(false), 350);
    clearTimeout(S.timers.s); S.timers.s = setTimeout(() => save(), 700);  // autosave
  }
  function undo() {
    if (!S?.history.length) return;
    S.spec = JSON.parse(S.history.pop()); S.sel = null; changed(true);
  }
  // compare specs as the server stores them (it fills defaults), to tell "the file changed elsewhere" from "this photo changed"
  const norm = (sp) => JSON.stringify({ mode: sp.mode, order: sp.order,
    frames: (sp.frames || []).map((f) => ({ box: f.box.map(Math.round), label: f.label || "", dwell_s: f.dwell_s ?? null, keep_soft: !!f.keep_soft })),
    dismissed: (sp.dismissed || []).map((b) => b.map(Math.round)) });

  // ---------- server round-trips ------------------------------------------------------------------------------
  async function refresh(first) {
    const body = { aspect: S.aspect, spec: S.spec };
    try {
      const [checks, sugg, path] = await Promise.all([
        api(`/api/${state.slug}/tour/${S.id}/check`, { method: "POST", body: { aspect: S.aspect, frames: S.spec.frames } }),
        api(`/api/${state.slug}/tour/${S.id}/suggest`, { method: "POST", body }),
        api(`/api/${state.slug}/tour/${S.id}/path`, { method: "POST", body }),
      ]);
      S.checks = checks; S.sugg = sugg; S.path = path.error ? null : path; S.pathError = path.error;
      const sc = document.getElementById("scrub");
      if (S.path) { sc.max = S.path.frames.length - 1; if (first || +sc.value > +sc.max) sc.value = 0; }
      renderPanel(); drawOverlays(); showFrame();
    } catch (e) { toast(e.message, true); }
  }

  let frameReq = 0;
  function showFrame() {
    const sc = document.getElementById("scrub"), img = document.getElementById("preview");
    if (!S.path) { img.removeAttribute("src"); document.getElementById("scrub-t").textContent = "–"; return; }
    const i = Math.min(+sc.value, S.path.frames.length - 1), [cx, cy, w] = S.path.frames[i];
    document.getElementById("scrub-t").textContent = `${(i / S.path.fps).toFixed(1)} s`;
    const n = ++frameReq;
    const url = `/api/${state.slug}/tour/${S.id}/frame?cx=${cx}&cy=${cy}&w=${w}&aspect=${encodeURIComponent(S.aspect)}&mode=${S.path.reveal_mode}`;
    const probe = new Image();
    probe.onload = () => { if (n === frameReq) img.src = url; };
    probe.src = url;
    drawPath();
  }

  async function save(st = S) {
    if (!st) return false;
    clearTimeout(st.timers.s);
    const body = JSON.stringify(st.spec);
    if (body === st.saved && !st.conflict) { renderSaveState(st); return true; }
    st.saving = true; renderSaveState(st);
    try {
      const r = await api(`/api/${state.slug}/tour/${st.id}`, { method: "PUT", body: { spec: st.spec, mtime: st.mtime } });
      st.mtime = r.mtime; st.saved = body; st.saveError = null; st.conflict = null;
      return true;
    } catch (e) {
      if (e.status !== 409) { st.saveError = e.message; return false; }
      const fresh = await api(`/api/${state.slug}/tour/${st.id}?aspect=${encodeURIComponent(st.aspect)}`);
      if (norm(fresh.spec) === norm(JSON.parse(st.saved))) {  // something else in the file changed, not this photo: just save
        st.mtime = fresh.overrides_mtime; st.saving = false; return save(st);
      }
      st.conflict = fresh; renderConflict(); return false;
    } finally { st.saving = false; renderSaveState(st); }
  }

  function renderSaveState(st = S) {
    if (st !== S || !S) return;
    const el = document.getElementById("dirty"); if (!el) return;
    const pending = JSON.stringify(S.spec) !== S.saved;
    el.className = "save-state" + (S.conflict || S.saveError ? " error" : S.saving || pending ? " saving" : "");
    el.textContent = S.conflict ? "Not saved: see the panel" : S.saveError ? `Couldn't save: ${S.saveError}` : S.saving || pending ? "Saving…" : "✓ Saved";
    document.getElementById("undo").disabled = !S.history.length;
  }

  function renderConflict() {
    const el = document.getElementById("conflict"); if (!el) return;
    if (!S.conflict) { el.innerHTML = ""; return; }
    el.innerHTML = `<div class="conflict" role="alert"><strong>This photo's frames were changed somewhere else</strong>
      (for example by editing overrides.yaml by hand, or in another tab).
      <div class="row" style="margin-top:8px"><button class="primary" id="keep-mine">Keep my version</button><button id="take-theirs">Use the other version</button></div></div>`;
    el.querySelector("#keep-mine").addEventListener("click", () => { S.mtime = S.conflict.overrides_mtime; S.conflict = null; renderConflict(); save(); });
    el.querySelector("#take-theirs").addEventListener("click", () => { const id = S.id; S.conflict = null; S.saved = JSON.stringify(S.spec); view(document.getElementById("main"), id); });
  }

  async function run(kinds, btn) {
    if (!(await save())) return toast("Your frames couldn't be saved yet: see the message in the panel", true);
    const label = btn.textContent, out = document.getElementById("out-status");
    document.querySelectorAll(".export-bar button").forEach((b) => (b.disabled = true));
    btn.setAttribute("aria-busy", "true"); btn.textContent = kinds[0] === "render" ? "Exporting…" : "Making preview…";
    out.textContent = "";
    try { await runJobs(kinds, out); } finally {
      document.querySelectorAll(".export-bar button").forEach((b) => (b.disabled = false));
      btn.removeAttribute("aria-busy"); btn.textContent = label;
    }
  }

  async function runJobs(kinds, out) {
    const ids = tourSet();
    const photos = (ids.length && ids.includes(S.id) ? ids : [S.id]).map((id) => id.slice(0, 12));
    const set = { aspect: S.aspect };
    const profile = localStorage.getItem("ssshots.profile");  // the active Settings profile, plus this tour's shape
    const params = { stream: "detail_tour", photos, set, ...(profile ? { style: `config/styles/${profile}.yaml` } : {}) };
    let job = await waitJob((await submitJob("plan", params)).id);
    if (job.status !== "done") return;
    for (const kind of kinds) {
      job = await waitJob((await submitJob(kind, { stream: "detail_tour" })).id);
      if (job.status !== "done") return;
    }
    if (out?.isConnected) out.innerHTML = `${kinds[0] === "render" ? "Final video" : "Preview"} ready · <a href="#/outputs">Watch ▸</a>`;
    toast(`${kinds[0] === "render" ? "Final video" : "Preview"} ready: open Videos to watch it`);
  }

  // ---------- side panel ------------------------------------------------------------------------------------
  function bindPanel(main) {
    const q = (sel) => main.querySelector(sel);
    q("#draw").addEventListener("click", () => setDraw(S.layer.hidden));
    q("#fit").addEventListener("click", () => S.viewer.viewport.goHome());
    q("#show-path").addEventListener("change", (e) => { S.showPath = e.target.checked; drawPath(); });
    q("#show-alt").addEventListener("change", (e) => { S.showAlt = e.target.checked; drawOverlays(); });
    q("#aspect").addEventListener("change", (e) => { localStorage.setItem("ssshots.aspect", e.target.value); view(main, S.id); });
    main.querySelectorAll('input[name="mode"]').forEach((r) => r.addEventListener("change", () => { S.spec.mode = r.value; changed(); }));
    main.querySelectorAll('input[name="order"]').forEach((r) => r.addEventListener("change", () => { S.spec.order = r.value; changed(); }));
    q("#scrub").addEventListener("input", showFrame);
    let playing = null;
    S.stopPlay = () => { if (playing) clearInterval(playing); playing = null; };
    q("#play").addEventListener("click", (e) => {
      if (playing) { clearInterval(playing); playing = null; e.target.textContent = "▶"; return; }
      e.target.textContent = "❚❚";
      playing = setInterval(() => {
        const sc = q("#scrub"); const step = Math.max(1, Math.round((S.path?.fps || 30) / 6));
        if (+sc.value >= +sc.max) { clearInterval(playing); playing = null; e.target.textContent = "▶"; return; }
        sc.value = +sc.value + step; showFrame();
      }, 1000 / 6);
    });
    q("#undo").addEventListener("click", undo);
    q("#do-preview").addEventListener("click", guard((e) => run(["preview"], e.currentTarget)));
    q("#do-render").addEventListener("click", guard((e) => run(["render"], e.currentTarget)));
    q("#in-tour").addEventListener("change", (e) => {
      const ids = tourSet().filter((x) => x !== S.id);
      if (e.target.checked) ids.push(S.id);
      saveTourSet(ids); renderStrip();
    });
    q("#frames").addEventListener("click", onFrameListClick);
    q("#frames").addEventListener("change", onFrameListChange);
    let dragFrom = null;
    q("#frames").addEventListener("dragstart", (e) => { dragFrom = +e.target.closest("li")?.dataset.i; });
    q("#frames").addEventListener("dragover", (e) => e.preventDefault());
    q("#frames").addEventListener("drop", (e) => {
      e.preventDefault();
      const to = +e.target.closest("li")?.dataset.i;
      if (Number.isInteger(dragFrom) && Number.isInteger(to) && dragFrom !== to) move(dragFrom, to);
    });
    renderStrip();
  }

  function keys(e) {
    if (!S || !document.getElementById("osd") || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    if ((e.key === "f" || e.key === "F") && !e.ctrlKey && !e.metaKey) setDraw(S.layer.hidden);
    if (e.key === "Escape") setDraw(false);
    if ((e.ctrlKey || e.metaKey) && (e.key === "z" || e.key === "Z")) { e.preventDefault(); undo(); }
    if ((e.key === "Delete" || e.key === "Backspace") && S.sel != null) { S.spec.frames.splice(S.sel, 1); S.sel = null; changed(); }
  }

  function move(from, to) {
    const [f] = S.spec.frames.splice(from, 1); S.spec.frames.splice(to, 0, f);
    if (S.spec.order !== "keep") S.spec.order = "keep";  // reordering by hand means "use my order"
    S.sel = to; changed();
  }

  function onFrameListClick(e) {
    const li = e.target.closest("li[data-i]"); if (!li) return;
    const i = +li.dataset.i, f = S.spec.frames[i], act = e.target.dataset.act;
    if (act === "up" && i > 0) move(i, i - 1);
    else if (act === "down" && i < S.spec.frames.length - 1) move(i, i + 1);
    else if (act === "del") { S.spec.frames.splice(i, 1); S.sel = null; changed(); }
    else if (act === "fix" && S.checks?.frames?.[i]?.fix_box) { f.box = S.checks.frames[i].fix_box.map(Math.round); f.keep_soft = false; changed(); }
    else if (act === "go") { S.viewer.viewport.fitBounds(toVp(f.box)); select(i); }
    else if (!act && e.target.tagName !== "INPUT") select(i);
  }

  function onFrameListChange(e) {
    const li = e.target.closest("li[data-i]"); if (!li) return;
    const f = S.spec.frames[+li.dataset.i], k = e.target.dataset.k;
    if (k === "label") f.label = e.target.value.trim();
    if (k === "dwell") f.dwell_s = e.target.value ? Math.max(0.3, +e.target.value) : null;
    if (k === "keep_soft") f.keep_soft = e.target.checked;
    changed();
  }

  async function renderStrip() {
    const el = document.getElementById("strip"); if (!el) return;
    const photos = (await api(`/api/${state.slug}/assets`)).filter((a) => a.kind === "image" && a.verdict === "keep");
    const set = tourSet();
    document.getElementById("in-tour").checked = set.includes(S.id);
    el.innerHTML = photos.map((a) => `<a href="#/tour/${esc(a.id)}" class="${a.id === S.id ? "cur" : ""}" title="${esc(a.path)}">
      <img loading="lazy" alt="${esc(a.path)}" src="/api/${state.slug}/thumb/${esc(a.id)}">${set.includes(a.id) ? `<span class="in">${set.indexOf(a.id) + 1}</span>` : ""}</a>`).join("");
  }

  function renderPanel() {
    const root = document.querySelector(".studio-side"); if (!root) return;
    root.querySelectorAll('input[name="mode"]').forEach((r) => (r.checked = r.value === S.spec.mode));
    root.querySelectorAll('input[name="order"]').forEach((r) => (r.checked = r.value === S.spec.order));
    document.getElementById("mode-note").innerHTML = {
      auto: "The AI is choosing every frame. Draw a frame to choose some yourself.",
      assist: "Your frames always stay; the AI adds more to fill the tour. Change this in <em>Tour settings</em>.",
      manual: "Only your frames are used. Change this in <em>Tour settings</em>.",
    }[S.spec.mode];
    const n = S.spec.frames.length, budget = S.checks?.budget ?? S.info.tour.min_native_ratio;
    document.getElementById("frame-count").textContent = n ? `(${n})` : "";
    document.getElementById("frames").innerHTML = S.spec.frames.map((f, i) => {
      const c = S.checks?.frames?.[i];
      const badge = !c ? "" : c.below_budget
        ? `<span class="soft-note" title="${c.r_eff} photo pixels per video pixel; sharp needs ${budget}">⚠ ${f.keep_soft ? "Kept although soft" : "Will look soft"} at ${c.zoom}× zoom: the photo has less detail here than the video needs.</span>
           <span class="row" style="gap:8px">${c.fix_box ? `<button class="small" data-act="fix" title="Same centre, zoomed out just enough to be sharp">Widen until sharp</button>` : ""}
           <label class="small-note"><input type="checkbox" data-k="keep_soft" ${f.keep_soft ? "checked" : ""}> Keep anyway</label></span>`
        : `<span class="badge ok" title="${c.r_eff} photo pixels per video pixel (sharp needs ${budget})">Sharp · ${c.zoom}× zoom</span>`;
      return `<li data-i="${i}" draggable="true" class="${i === S.sel ? "sel" : ""}">
        <div class="row"><span class="num">${i + 1}</span>
          <input type="text" data-k="label" value="${esc(f.label || "")}" placeholder="name (optional)" aria-label="Frame ${i + 1} name">
          <input type="number" data-k="dwell" value="${f.dwell_s ?? ""}" placeholder="${S.info.tour.dwell_s}s" step="0.5" min="0.3" title="Seconds the camera rests here" aria-label="Frame ${i + 1} seconds">
          <button class="mini" data-act="go" title="Zoom to frame">⌖</button><button class="mini" data-act="up" title="Move up">↑</button>
          <button class="mini" data-act="down" title="Move down">↓</button><button class="mini" data-act="del" title="Delete">✕</button></div>
        <div class="row">${badge}</div></li>`;
    }).join("") || `<li class="muted">${S.spec.mode === "auto" ? "The AI picks the frames (dashed on the photo)." : "None of your own yet. Click <strong>＋ Draw frame</strong> (or press F) and drag on the photo, or keep an AI suggestion with ✓."}</li>`;
    document.getElementById("overlaps").innerHTML = (S.checks?.overlaps || []).map((o) =>
      `<p class="soft-note">Frames ${o.a + 1} and ${o.b + 1} mostly show the same area (${Math.round(100 * Math.max(o.iou, o.inside))}% overlap), so the camera will revisit it.</p>`).join("");
    const sg = S.sugg;
    document.getElementById("sugg").innerHTML = !sg ? "" : !sg.ai_ready
      ? `<p class="muted small-note">The AI hasn't looked at this photo yet (takes about half a minute).</p><button id="get-ai">Get AI suggestions</button>`
      : S.spec.mode === "manual" ? `<p class="muted small-note">Only your frames are used. Tick <strong>more AI ideas</strong> above the photo to see suggestions, and keep any with ✓.</p>`
      : `<p class="muted small-note">${sg.picks.length ? `The AI will add <strong>${sg.picks.length}</strong> frame(s), dashed on the photo. ✓ keeps one as yours; ✕ removes it.` : "The AI adds nothing: your frames fill the tour."}</p>
         <div class="row">${sg.picks.length ? `<button class="small" id="accept-all">Keep all ${sg.picks.length} as mine</button>` : ""}
         ${S.spec.dismissed.length ? `<button class="link small-note" id="undismiss">Bring back ${S.spec.dismissed.length} removed</button>` : ""}</div>`;
    document.getElementById("get-ai")?.addEventListener("click", guard(async () => {
      const job = await submitJob("suggest", { photos: [S.id.slice(0, 12)], set: { aspect: S.aspect } });
      const done = await waitJob(job.id);
      if (done.status === "done") refresh(false); else toast(done.error, true);
    }));
    document.getElementById("undismiss")?.addEventListener("click", () => { S.spec.dismissed = []; changed(); });
    document.getElementById("accept-all")?.addEventListener("click", () => {
      for (const p of sg.picks) S.spec.frames.push({ box: p.box.map(Math.round), label: p.label || "", dwell_s: null, keep_soft: false });
      if (S.spec.mode === "auto") S.spec.mode = "assist";
      changed();
    });
    renderSaveState();
    document.getElementById("duration").textContent = S.path ? `tour length ${S.path.duration_s.toFixed(1)} s` : S.pathError || "";
    document.getElementById("preview").title = S.path?.reason || "";
  }

  function leave() {
    if (S && (JSON.stringify(S.spec) !== S.saved) && !S.conflict) save(S);  // flush the autosave
    S?.stopPlay?.(); if (S?.viewer) S.viewer.destroy(); S = null;
  }
  document.addEventListener("keydown", keys);  // once per page; ignored unless the studio is open
  return { view, leave };
}
