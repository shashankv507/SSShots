// Detail tour editor: pick pan & zoom frames by hand on a deep-zoom photo, with AI assistance.
// Layout (shared editor shell): photo canvas in the middle, frames in play order along the bottom (like slides),
// the selected frame / photos / AI / settings on the right. Edits save automatically, with undo.
// Coordinates: frames/boxes are SOURCE display pixels (what the planner uses); OpenSeadragon works in
// MASTER pixels (the 6144 px render master the tiles are cut from). master = source / s, s = src_per_master.

/* global OpenSeadragon */
import { editShell, showStatus, busy } from "./edit.js";

export function createStudio(h) {
  const { api, esc, toast, guard, submitJob, waitJob, state, shared } = h;
  let S = null; // editor state for the open photo

  // kept on the laptop (shared.js), so every device sees the same tour, suggestions and versions
  const tourSet = () => shared.get("tour_set", []);
  const saveTourSet = (ids) => shared.set("tour_set", ids);
  const FORMATS = [["16:9", "16:9 · YouTube, landscape"], ["9:16", "9:16 · Reels, Shorts, TikTok"], ["1:1", "1:1 · Instagram square"],
                   ["4:5", "4:5 · Instagram portrait"], ["4:3", "4:3 · Classic"], ["3:2", "3:2 · Photo"], ["21:9", "21:9 · Cinematic"]];
  const ARRIVE = { push: ["Push in", "Arrive slightly wide and creep in while resting"], hold: ["Hold still", "Rest on the frame without moving"],
                   pull: ["Pull back", "Rest, slowly widening a little"] };
  const VERB = { push: "pushes in", hold: "holds still", pull: "pulls back" };

  // ---------- side panel tabs: what to show / this frame / how it moves -----------------------------------------
  const TABS = [["choose", "Choose", "What should the video show?"], ["frame", "Frame", "The selected frame"], ["video", "Video", "How the video moves"]];
  function showTab(id) {
    const side = document.getElementById("ed-side"); if (!side) return;
    localStorage.setItem("ssshots.tourTab", id);
    for (const [t] of TABS) {
      const b = side.querySelector(`#tab-${t}`), on = t === id;
      b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1;
      side.querySelector(`#pane-${t}`).hidden = !on;
    }
  }
  function bindTabs(side) {
    const bar = side.querySelector(".side-tabs");
    bar.addEventListener("click", (e) => { const b = e.target.closest("[data-tab]"); if (b) showTab(b.dataset.tab); });
    bar.addEventListener("keydown", (e) => {
      const k = TABS.findIndex(([t]) => t === document.activeElement?.dataset.tab);
      if (k < 0 || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
      const t = TABS[(k + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length][0];
      showTab(t); side.querySelector(`#tab-${t}`).focus();
    });
    const open = localStorage.getItem("ssshots.chooseTool") || "brief";
    side.querySelectorAll("details.tool").forEach((d) => {
      d.open = d.dataset.tool === open;
      d.addEventListener("toggle", () => { if (d.open) localStorage.setItem("ssshots.chooseTool", d.dataset.tool); });
    });
    showTab(S.spec.frames.length ? localStorage.getItem("ssshots.tourTab") || "choose" : "choose");
  }

  // ---------- entry ---------------------------------------------------------------------------------
  async function view(main, assetId) {
    if (S) leave();
    if (!assetId) { location.hash = "#/media/select"; return; }  // a tour starts by choosing photos
    const aspect = localStorage.getItem("ssshots.aspect") || "16:9";
    const [info] = await Promise.all([api(`/api/${state.slug}/tour/${assetId}?aspect=${encodeURIComponent(aspect)}`),
                                      shared.load({ keys: ["tour_set", "direction"], prefix: `photo.${assetId}.` })]);
    if (info.saved === undefined) throw new Error("The app was updated while it was running. Close it, start `ssshots ui` again, then reload this page.");
    S = { id: assetId, info, aspect, spec: structuredClone(info.spec), saved: JSON.stringify(info.spec), mtime: info.overrides_mtime,
          history: [], tray: loadTray(assetId), req: 0, saving: false, saveError: null, conflict: null,
          checks: null, checkOf: new Map(), path: null, showTray: true, showPath: true, sel: null, viewer: null, els: new Map(), timers: {} };
    S.cur = snap();
    await migrate();
    if (S?.id !== assetId) return;
    const set = tourSet();
    const joined = set.includes(assetId) && set.length > 1;
    main.innerHTML = editShell(esc, { title: "Detail tour", subtitle: `${info.asset.path}${joined ? ` · photo ${set.indexOf(assetId) + 1} of ${set.length}` : ""}` });
    document.getElementById("ed-tools").innerHTML = `<button id="undo" class="small" disabled title="Undo (Ctrl+Z)">↶ Undo</button>`;
    document.getElementById("ed-main").innerHTML = `
      <div class="studio-bar">
        <label class="fmt" title="The video's format: where it will be posted">
          <select id="aspect" aria-label="Video format">${FORMATS.map(([v, label]) => `<option value="${v}" ${aspect === v ? "selected" : ""}>${label}</option>`).join("")}</select></label>
        <button id="fit" class="small" title="Show the whole photo">Whole photo</button>
        <label class="row" style="gap:6px" title="Show the video frame on the photo; outside it is darkened"><input type="checkbox" id="show-vf"> viewfinder</label>
        <span class="tool-sep"></span>
        <button id="from-view" title="Zoom and pan until the viewfinder shows what you want, then make it a frame (shortcut V)">＋ Frame from view</button>
        <button id="draw" title="Drag on the photo to frame a detail of any shape (shortcut F)">＋ Draw frame</button>
        <label class="row" style="gap:6px"><input type="checkbox" id="show-path" checked> camera path</label>
        <label class="row" style="gap:6px"><input type="checkbox" id="show-tray" checked> suggestions</label>
      </div>
      <div id="osd" class="osd" aria-label="Photo: scroll or pinch to zoom, drag to pan"></div>
      <div class="frame-bar" id="frame-bar" hidden></div>
      <div class="scrub">
        <button id="play" class="small" aria-label="Play the camera move">▶</button>
        <input type="range" id="scrub" min="0" max="0" value="0" aria-label="Position in the tour">
        <span class="mono" id="scrub-t">0.0 s</span><span class="muted" id="duration"></span>
      </div>`;
    document.getElementById("ed-bottom").innerHTML = `<div class="strip-head"><strong>In the video</strong><span class="muted small-note" id="strip-note"></span></div>
      <div class="fstrip" id="fstrip" aria-label="Frames in the video, in play order"></div>
      <div id="tray-box" hidden><div class="strip-head"><strong>Suggestions</strong><span class="muted small-note" id="tray-note"></span>
        <span style="flex:1"></span><button class="link small-note" data-tray="all">Add all</button><button class="link small-note" data-tray="clear">Remove all</button></div>
        <div class="fstrip tray" id="tray" aria-label="Suggestions: not in the video until added"></div></div>`;
    const side = document.getElementById("ed-side");
    side.classList.add("tabbed");
    side.innerHTML = `
      <div class="side-tabs" role="tablist" aria-label="Detail tour">${TABS.map(([id, label, tip]) =>
        `<button role="tab" id="tab-${id}" data-tab="${id}" aria-controls="pane-${id}" title="${tip}">${label}</button>`).join("")}</div>
      <div id="conflict"></div>

      <div class="side-pane" id="pane-choose" role="tabpanel" aria-labelledby="tab-choose"><div id="director">
        <p class="small-note" id="dir-status" aria-live="polite" hidden></p>
        <div class="direction"><label for="dir-sel" class="field-label">Direction for the AI director</label>
          <div class="row nowrap"><select id="dir-sel"></select><button class="small" id="dir-new" title="Make a new direction, starting from this one">New…</button></div>
          <p class="small-note muted" id="dir-hint"></p></div>
        <details class="tool" name="choose-tool" data-tool="brief">
          <summary><strong>Make versions</strong><span>The AI finds frames in this direction and builds versions of the video</span></summary>
          <div class="tool-body">
            <button class="primary wide" id="dir-treat">Make versions</button>
            <p class="small-note muted center" id="treat-time"></p>
            <details class="more-opts" id="dir-edit"><summary>Edit this direction</summary>
              <textarea id="dir-text" rows="9" aria-label="Direction text" title="GOAL and CHOOSE guide the final selection; LOOK FOR, SKIP and REWARD guide the search. MY WORDS is only for you."></textarea>
              <label for="dir-search" class="field-label">Search</label>
              <select id="dir-search"><option value="parts">In parts: small details, at full resolution</option><option value="whole">Whole photo: composed frames</option></select>
              <label for="dir-order" class="field-label">Order</label>
              <select id="dir-order"><option value="hide">Hardest to guess first, reveal last</option><option value="best">Ranked, best first</option></select>
              <button class="link small-note" id="dir-del"></button>
            </details>
            <details class="more-opts"><summary>Options</summary>
              <label for="brief-photo" class="field-label">Extra for this photo</label>
              <textarea id="brief-photo" rows="2" placeholder="optional"></textarea>
              <label for="treat-n" class="field-label">Details per version <strong id="v-treat">6</strong></label>
              <input type="range" id="treat-n" min="2" max="12" step="1" value="6">
              <label class="check"><input type="checkbox" id="treat-mine" checked> Keep my frames in every version</label>
              <label class="check"><input type="checkbox" id="treat-again"> Search the photo again</label>
            </details>
            <div id="dir-story-box"></div>
          </div></details>
        <details class="tool" name="choose-tool" data-tool="find">
          <summary><strong>Find something</strong><span>Name a thing and get a frame on it</span></summary>
          <div class="tool-body"><div class="row nowrap"><input type="text" id="dir-find" aria-label="What to find" placeholder="the boat, people on the bridge…">
            <button class="primary" id="dir-find-go">Find</button></div></div></details>
        <details class="tool" name="choose-tool" data-tool="quick">
          <summary><strong>Suggest frames</strong><span>Ideas to add or ignore; nothing plays until you add it</span></summary>
          <div class="tool-body">
            <button class="primary wide" id="more-quick">Suggest 5 frames</button>
            <p class="small-note muted center" id="more-note">Close, medium and wide, from a quick scan</p>
            <button class="wide" id="dir-propose" title="A quick look at the shrunken photo. Names can be wrong: check the pictures.">Ask the AI director for 6 ideas, in this direction</button>
            <p class="small-note muted center">About 30 s, plus loading the first time</p>
            <button class="link small-note" id="bring-back" hidden></button>
          </div></details>
        <details class="more-opts model"><summary>AI model: <span id="dir-model-name"></span></summary>
          <select id="dir-model" aria-label="AI model"></select>
          <p class="small-note muted" id="dir-model-note"></p></details>
      </div></div>

      <div class="side-pane" id="pane-frame" role="tabpanel" aria-labelledby="tab-frame">
        <section id="selected"></section>
        <section id="framing"><h2>All frames</h2>
          <label class="check" title="Off: draw frames of any shape; the video shows each one whole"><input type="checkbox" id="lock"> Draw new frames in the video's shape</label>
          <div class="field-label">Around a frame of another shape</div>
          <div class="row nowrap"><div class="seg" role="radiogroup" aria-label="Around the frame">
            <label title="The rest of the photo (blurred only past its edges)"><input type="radio" name="surround" value="photo"><span>Photo</span></label>
            <label title="Blur everything outside the frame"><input type="radio" name="surround" value="blur"><span>Blur</span></label>
            <label title="Fill everything outside the frame with a colour"><input type="radio" name="surround" value="colour"><span>Colour</span></label></div>
            <input type="color" id="sur-colour" aria-label="Fill colour" title="Fill colour"></div>
        </section></div>

      <div class="side-pane" id="pane-video" role="tabpanel" aria-labelledby="tab-video">
        <section><h2>What the camera sees</h2><img id="preview" class="preview" alt="The video frame at the current position"></section>
        <section id="pace"><h2>Pace <span class="muted" id="pace-len"></span></h2>
          <label for="dwell" class="field-label">Seconds at each frame <strong id="v-dwell"></strong></label>
          <input type="range" id="dwell" min="0" max="8" step="0.1">
          <div class="field-label">At each frame</div>
          <div class="seg" role="radiogroup" aria-label="At each frame">${Object.entries(ARRIVE).map(([v, [label, tip]]) =>
            `<label title="${tip}"><input type="radio" name="arrive" value="${v}"><span>${label}</span></label>`).join("")}</div>
          <div class="field-label">Between frames</div>
          <div class="seg" role="radiogroup" aria-label="Between frames">
            <label title="Zoom out while travelling, then back in: shows where the next detail is"><input type="radio" name="moves" value="swoop"><span>Swoop</span></label>
            <label title="Move straight across, no zooming out"><input type="radio" name="moves" value="glide"><span>Glide</span></label>
            <label title="A short dissolve, no travel: nothing gives away where the frames are until the reveal"><input type="radio" name="moves" value="cut"><span>Cut</span></label></div>
          <label for="speed" class="field-label">Camera speed <strong id="v-speed"></strong></label>
          <input type="range" id="speed" min="0.25" max="8" step="0.05">
          <div class="range-ends"><span>slower</span><span>faster</span></div>
          <div class="field-label">At the end, show</div>
          <div class="row nowrap"><div class="seg" role="radiogroup" aria-label="At the end, show">
            <label title="All of the photo; blur fills the rest of the video"><input type="radio" name="reveal-fit" value="blur"><span>Whole + blur</span></label>
            <label title="All of the photo; a colour fills the rest of the video"><input type="radio" name="reveal-fit" value="colour"><span>Whole + colour</span></label>
            <label title="The video is filled; the photo's edges are cut off"><input type="radio" name="reveal-fit" value="crop"><span>Crop to fill</span></label></div>
            <input type="color" id="pad-colour" aria-label="Padding colour" title="Padding colour"></div>
          <label for="reveal" class="field-label">Final reveal <strong id="v-reveal"></strong></label>
          <input type="range" id="reveal" min="2" max="20" step="0.5">
          <button class="link small-note" id="pace-reset" hidden>Back to the default pace</button></section>
        <section id="order-sec"><h2>Order</h2>
          <p class="small-note muted">The frames play in the strip's order. Ask for ideas whenever the frames change; picking one rearranges the strip.</p>
          <p class="hint" id="order-legacy" hidden>This photo uses the shortest path, decided when exporting. Pick an order (or drag a frame) to use your own.</p>
          <div class="order-ask"><select id="order-by" aria-label="Order ideas"><option value="auto">Auto: top 3 picks</option></select>
            <button id="order-go">Get orders</button></div>
          <p class="small-note" id="order-note"></p>
          <div id="order-out"></div></section>
        <section id="photos"></section>
      </div>`;
    bindTabs(side);
    bind(main);
    openViewer();
    renderAll();
    renderPhotos();
    refresh(true);
    showStatus(api, state.slug, "detail_tour");
    mergeQueued(S).catch(() => {});
  }

  // what the AI director made in jobs this page didn't wait for (asked for many photos at once from the Library, or the
  // page was closed, reloaded or put to sleep while the job ran), from any device: ideas are added to the suggestions
  // once; versions are kept under the job's direction unless newer ones are there already
  const seenKey = (id) => `photo.${id}.seen`;
  const seenJobs = (id) => new Set(shared.get(seenKey(id), []));
  const markSeen = (id, jobId) => { const s = seenJobs(id); s.add(jobId); shared.set(seenKey(id), [...s].slice(-200)); };
  async function mergeQueued(st) {
    const seen = seenJobs(st.id);
    const jobs = (await api(`/api/jobs?kind=director&status=done&photo=${encodeURIComponent(st.id.slice(0, 12))}`))
      .filter((j) => ["propose", "treatment"].includes(j.params.action) && !seen.has(j.id));
    let k = 0, nv = 0, dirs = null;
    for (const j of jobs.reverse()) {  // oldest first
      if (st !== S) return;
      const full = await api(`/api/jobs/${j.id}`);
      if (j.params.action === "propose" && full.summary?.details) k += addToTray(full.summary.details.map((x, i) => ideaItem(x, i, st)), st);
      if (j.params.action === "treatment" && full.summary?.versions) {
        let dir = full.params.direction;  // (older jobs: the direction whose text was in the brief)
        if (!dir) { dirs = dirs || await api("/api/directions"); dir = dirs.find((d) => d.text?.trim() && (full.params.brief || "").includes(d.text.trim()))?.name; }
        const have = shared.get(versionsKey(st.id, dir || "Overlooked details"), null);
        if (!have?.at || new Date(have.at) < new Date(full.ended)) { saveVersions(st.id, full.summary.versions, full.params.model, dir, { aspect: full.params.aspect, at: full.ended }); nv++; }
      }
      markSeen(st.id, j.id);
    }
    if (st !== S) return;
    if (k) toast(`${k} new suggestion${k === 1 ? "" : "s"} from the AI's queued work`);
    if (nv) { renderStory(); toast("The AI's versions are ready (made while this page was away): see Make versions"); }
  }
  // a job finished while this editor is open (the page that started it may have been reloaded meanwhile)
  const jobDone = (job) => { if (S && job.kind === "director" && S.id.startsWith(String(job.params?.photo || "-"))) mergeQueued(S).catch(() => {}); };

  // ---------- geometry ------------------------------------------------------------------------------
  const s = () => S.info.master.src_per_master;
  const A = () => { const [w, h] = S.aspect.split(":").map(Number); return w / h; };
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
  const locked = () => localStorage.getItem("ssshots.lockShape") === "1";
  function boxFrom(a, b) { // box from anchor a to pointer b: any shape, or the video's shape when locked
    if (!locked()) {
      const x0 = Math.max(0, Math.min(a.x, b.x)), y0 = Math.max(0, Math.min(a.y, b.y));
      return [x0, y0, Math.min(W(), Math.max(a.x, b.x)), Math.min(H(), Math.max(a.y, b.y))].map(Math.round);
    }
    let w = Math.max(Math.abs(b.x - a.x), Math.abs(b.y - a.y) * A()); const hh = w / A();
    const x0 = b.x >= a.x ? a.x : a.x - w, y0 = b.y >= a.y ? a.y : a.y - hh;
    return clampBox([x0, y0, x0 + w, y0 + hh]);
  }
  // what the video shows at a frame: the smallest video-shaped view around it (+ the matte, for other shapes)
  function frameUrl(box, thumb = true) {
    const bw = box[2] - box[0], bh = box[3] - box[1], w = Math.max(bw, bh * A());
    const pad = needsPad(box), sur = S.spec.surround || "photo", free = Math.abs(bw / bh / A() - 1) > 0.02;
    return `/api/${state.slug}/tour/${S.id}/frame?cx=${(box[0] + box[2]) / 2}&cy=${(box[1] + box[3]) / 2}&w=${w}&aspect=${encodeURIComponent(S.aspect)}`
      + `${thumb ? "&thumb=1" : ""}&mode=${pad ? "blurfill" : "fill"}` + (pad && padColour() ? `&pad=${encodeURIComponent(padColour())}` : "")
      + (free && sur !== "photo" ? `&box=${box.map(Math.round).join(",")}&surround=${sur}&colour=${encodeURIComponent(S.spec.surround_colour || "#000000")}` : "");
  }
  const needsPad = (b) => Math.max(b[2] - b[0], (b[3] - b[1]) * A()) > Math.min(W(), H() * A()) + 1;
  const padColour = () => ((S.spec.reveal || S.spec.surround) === "colour" ? S.spec.surround_colour || "#000000" : null);
  const thumbUrl = (box) => frameUrl(box);
  function frameFromView() {
    let b;
    if (vfOn()) {  // exactly what the viewfinder shows
      const r = vfRect(), vp = S.viewer.viewport;
      const p0 = vp.viewerElementToImageCoordinates(new OpenSeadragon.Point(r.x, r.y));
      const p1 = vp.viewerElementToImageCoordinates(new OpenSeadragon.Point(r.x + r.w, r.y + r.h));
      b = [p0.x, p0.y, p1.x, p1.y].map((v) => v * s());
      // past the photo: the part of the photo in the viewfinder, all of it; the video pads what's missing (below)
    } else {
      const r = S.viewer.viewport.viewportToImageRectangle(S.viewer.viewport.getBounds(true));
      b = [r.x, r.y, r.x + r.width, r.y + r.height].map((v) => v * s());
    }
    b = [Math.max(0, b[0]), Math.max(0, b[1]), Math.min(W(), b[2]), Math.min(H(), b[3])];
    if (locked()) {  // the largest video-shaped box inside what you see, same centre
      const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2, w = Math.min(b[2] - b[0], (b[3] - b[1]) * A());
      b = clampBox([cx - w / 2, cy - w / A() / 2, cx + w / 2, cy + w / A() / 2]);
    }
    if (b[2] - b[0] < 40 || b[3] - b[1] < 40) return toast("Zoom in on something first", true);
    addFrame({ box: b.map(Math.round), ...((b[2] - b[0]) * (b[3] - b[1]) > 0.98 * W() * H() ? { label: "Whole photo" } : {}) });
    showTab("frame");
    toast(`Frame ${S.spec.frames.length} added from the view`);
  }

  // ---------- viewer & overlays ----------------------------------------------------------------------
  function openViewer() {
    fitOsdToPhone();
    S.viewer = OpenSeadragon({
      element: document.getElementById("osd"), tileSources: `/api/${state.slug}/tiles/${S.id}.dzi`,
      showNavigationControl: false, showNavigator: true, navigatorPosition: "BOTTOM_RIGHT",
      maxZoomPixelRatio: 2, minZoomImageRatio: 0.4, visibilityRatio: 1, constrainDuringPan: true, animationTime: 0.5,
      gestureSettingsMouse: { clickToZoom: false, dblClickToZoom: true },
    });
    S.viewer.addHandler("open", () => { showWhole(true); drawOverlays(); drawPath(); placeViewfinder(); });
    S.viewer.addHandler("resize", placeViewfinder);
    // a second finger while a frame is being moved: the frame goes back, and the two fingers zoom the photo
    S.viewer.element.addEventListener("pointerdown", (e) => {
      if (S.drag && e.pointerType === "touch" && e.pointerId !== S.drag.id) S.drag.cancel();
    }, true);
    const layer = document.createElement("div");
    layer.className = "draw-layer"; layer.hidden = true;
    S.viewer.element.appendChild(layer);
    S.layer = layer;
    let start = null, temp = null;
    const fingers = new Set();
    const stop = () => { if (temp) { S.viewer.removeOverlay(temp); temp = null; } start = null; fingers.clear(); setDraw(false); };
    layer.addEventListener("pointerdown", (ev) => {
      fingers.add(ev.pointerId);
      if (fingers.size > 1) { stop(); return toast("Drawing stopped: two fingers zoom the photo. Tap Draw frame to draw again."); }
      start = imgPt(ev); layer.setPointerCapture(ev.pointerId);
    });
    layer.addEventListener("pointercancel", stop);
    layer.addEventListener("pointermove", (ev) => {
      if (!start || !fingers.has(ev.pointerId)) return;
      const b = boxFrom(start, imgPt(ev));
      if (!temp) { temp = document.createElement("div"); temp.className = "frame drawing"; S.viewer.addOverlay(temp, toVp(b)); }
      S.viewer.updateOverlay(temp, toVp(b));
      temp.dataset.box = JSON.stringify(b);
    });
    layer.addEventListener("pointerup", (ev) => {
      if (!fingers.has(ev.pointerId)) return;
      fingers.clear();
      if (temp) {
        const b = JSON.parse(temp.dataset.box); S.viewer.removeOverlay(temp); temp = null;
        if (b[2] - b[0] > 40) { addFrame({ box: b }); showTab("frame"); }
      }
      start = null; setDraw(false);
    });
  }

  const vfOn = () => localStorage.getItem("ssshots.viewfinder") !== "0";
  function vfRect() {  // the viewfinder in viewer pixels: the video's shape, as large as fits with a margin
    const el = S.viewer.element, W0 = el.clientWidth, H0 = el.clientHeight, m = 0.06;
    let w = W0 * (1 - 2 * m), h = w / A();
    if (h > H0 * (1 - 2 * m)) { h = H0 * (1 - 2 * m); w = h * A(); }
    return { x: (W0 - w) / 2, y: (H0 - h) / 2, w, h };
  }
  // phones: the photo area takes the video's shape (a 16:9 video doesn't need a tall, mostly black area)
  function fitOsdToPhone() {
    const el = document.getElementById("osd");
    if (!el) return;
    if (!matchMedia("(max-width: 640px)").matches) { el.style.height = ""; return; }
    const h = Math.round(Math.min(window.innerHeight * 0.62, Math.max(260, (el.clientWidth / A()) * 1.14)));
    if (el.style.height !== `${h}px`) el.style.height = `${h}px`;
  }
  function placeViewfinder() {
    if (!S?.viewer) return;
    fitOsdToPhone();
    let vf = S.viewer.element.querySelector(".viewfinder");
    if (!vf) { vf = document.createElement("div"); vf.className = "viewfinder"; vf.innerHTML = `<span></span>`; S.viewer.element.appendChild(vf); }
    vf.hidden = !vfOn();
    const r = vfRect();
    Object.assign(vf.style, { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
    vf.querySelector("span").textContent = S.aspect;
  }
  // show a box (source px) so its video-shaped view fills the viewfinder
  const showWhole = (now) => (vfOn() ? fitToViewfinder([0, 0, W(), H()], now) : S.viewer.viewport.goHome(now));
  function fitToViewfinder(box, now = false) {
    const bw = box[2] - box[0], bh = box[3] - box[1], w = Math.max(bw, bh * A()), cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2;
    const r = vfRect(), el = S.viewer.element, kx = el.clientWidth / r.w, ky = el.clientHeight / r.h;
    const W2 = w * kx, H2 = (w / A()) * ky;
    S.viewer.viewport.fitBounds(toVp([cx - W2 / 2, cy - H2 / 2, cx + W2 / 2, cy + H2 / 2]), now);
  }

  function setDraw(on) {
    S.layer.hidden = !on; S.viewer.setMouseNavEnabled(!on);
    const b = document.getElementById("draw");
    b.setAttribute("aria-pressed", on);
    b.textContent = on ? (matchMedia("(pointer: coarse)").matches ? "Draw with one finger… (tap to stop)" : "Drag on the photo… (Esc to cancel)") : "＋ Draw frame";
  }

  function drawOverlays() {
    if (!S.viewer?.world.getItemCount()) return;
    for (const el of S.els.values()) S.viewer.removeOverlay(el);
    S.els.clear();
    const user = S.spec.frames;
    const order = user.map((_, i) => i).filter((i) => i !== S.sel);
    if (S.sel != null && S.sel < user.length) order.push(S.sel);  // the selected frame last: on top of the others
    for (const i of order) {
      const f = user[i], c = chk(f), sel = i === S.sel;
      const el = document.createElement("div");
      el.className = "frame" + (sel ? " sel" : " dim") + (c?.below_budget ? (f.keep_soft ? " soft-kept" : " soft") : "");
      el.innerHTML = `<span class="tag" title="${sel ? "" : "Click to select this frame"}">${i + 1}${f.label ? " · " + esc(f.label.length > 24 ? f.label.slice(0, 23) + "…" : f.label) : ""}${c ? ` · ${c.zoom}×` : ""}</span>
        ${sel ? ["nw", "ne", "sw", "se"].map((k) => `<i class="h ${k}" data-h="${k}"></i>`).join("") : ""}`;
      S.viewer.addOverlay(el, toVp(f.box));
      S.els.set(`f${i}`, el);
      if (sel) bindFrame(el, i);
      else el.querySelector(".tag").addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); select(i); });
    }
    if (S.showTray) for (const t of S.tray) {  // suggestions: faint outlines; pointing at a card lights its outline up
      const el = document.createElement("div");
      el.className = "sugg tray"; el.dataset.tray = t.id;
      S.viewer.addOverlay(el, toVp(t.box));
      S.els.set(`t${t.id}`, el);
    }
    drawPath();
  }

  function bindFrame(el, i) {
    // (only the selected frame is bound: pressing it must not select it again, which would redraw it mid-drag)
    el.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0 || S.drag) return;
      const touch = ev.pointerType === "touch";
      const gs = S.viewer.gestureSettingsTouch, was = { dragToPan: gs.dragToPan, flickEnabled: gs.flickEnabled };
      if (touch) Object.assign(gs, { dragToPan: false, flickEnabled: false });  // one finger moves the frame (the photo stays); two still pinch
      else { ev.stopPropagation(); ev.preventDefault(); S.viewer.setMouseNavEnabled(false); }
      el.setPointerCapture(ev.pointerId);
      const f = S.spec.frames[i], b0 = [...f.box], p0 = imgPt(ev), handle = ev.target.dataset.h;
      const anchor = handle ? { x: handle.includes("w") ? b0[2] : b0[0], y: handle.includes("n") ? b0[3] : b0[1] } : null;
      const move = (e) => {
        if (e.pointerId !== ev.pointerId) return;
        const p = imgPt(e);
        f.box = handle ? boxFrom(anchor, p) : clampBox([b0[0] + p.x - p0.x, b0[1] + p.y - p0.y, b0[2] + p.x - p0.x, b0[3] + p.y - p0.y]);
        S.viewer.updateOverlay(el, toVp(f.box));
      };
      const end = (keep) => {
        el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", cancel);
        S.drag = null;
        if (touch) setTimeout(() => Object.assign(gs, was));  // after the photo has seen this lift too: else it flicks
        else S.viewer.setMouseNavEnabled(true);
        if (keep) changed(); else { f.box = b0; S.viewer.updateOverlay(el, toVp(b0)); }
      };
      const up = (e) => { if (e.pointerId === ev.pointerId) end(true); };
      const cancel = (e) => { if (e.pointerId === ev.pointerId) end(false); };
      S.drag = { id: ev.pointerId, cancel: () => end(false) };
      el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", cancel);
    });
  }

  function drawPath() {
    if (S.pathEl) { S.viewer.removeOverlay(S.pathEl); S.pathEl = null; }
    if (!S.showPath || !S.path?.frames || !S.viewer?.world.getItemCount()) return;
    const mw = S.info.master.width, mh = S.info.master.height, k = s();
    // a cut is a jump: break the line there instead of drawing travel that doesn't happen
    const parts = [[]];
    S.path.frames.forEach(([cx, cy, vw0], i) => {
      const p0 = S.path.frames[i - 1];
      if (p0 && Math.hypot(cx - p0[0], cy - p0[1]) > 0.25 * vw0) parts.push([]);
      if (i % 3 === 0) parts[parts.length - 1].push(`${(cx / k).toFixed(1)},${(cy / k).toFixed(1)}`);
    });
    const t = +document.getElementById("scrub").value || 0;
    const [cx, cy, w] = S.path.frames[Math.min(t, S.path.frames.length - 1)];
    const vw = w / k, vh = vw / A();
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${mw} ${mh}`); svg.setAttribute("preserveAspectRatio", "none"); svg.classList.add("path-svg");
    svg.innerHTML = `${parts.map((pts) => `<polyline points="${pts.join(" ")}" fill="none" stroke="#ffd34d" stroke-width="2.5" vector-effect="non-scaling-stroke" stroke-dasharray="6 5"/>`).join("")}
      <rect x="${cx / k - vw / 2}" y="${cy / k - vh / 2}" width="${vw}" height="${vh}" fill="none" stroke="#ffd34d" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
    S.viewer.addOverlay(svg, S.viewer.viewport.imageToViewportRectangle(0, 0, mw, mh));
    S.pathEl = svg;
  }

  // ---------- the tray: suggestions, kept per photo in this browser; never in the video until added -------------
  // It changes only when the user asks for more, adds or removes: nothing refills or reorders it.
  const trayKey = (id) => `photo.${id}.tray`;
  const loadTray = (id) => structuredClone(shared.get(trayKey(id), []));
  const storeTray = (id, tray) => shared.set(trayKey(id), structuredClone(tray));
  const snap = () => JSON.stringify({ spec: S.spec, tray: S.tray });
  const iou = (a, b) => {
    const ix = Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])), iy = Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
    const u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy; return u > 0 ? ix * iy / u : 0;
  };
  let trayN = 0;
  const trayItem = (source, box, label, note, soft = false) => ({ id: `${Date.now().toString(36)}${trayN++}`, source, box: box.map(Math.round), label: label || "", note: note || "", soft });
  function addToTray(items, st = S) {  // returns how many were new (not in the video, the tray, or removed before)
    const tray = st === S ? S.tray : loadTray(st.id), have = [...st.spec.frames, ...tray].map((x) => x.box);
    const fresh = [];
    for (const it of items) {
      if ([...have, ...fresh.map((x) => x.box)].some((b) => iou(b, it.box) >= 0.45) || st.spec.dismissed.some((b) => iou(b, it.box) >= 0.5)) continue;
      fresh.push(it);
    }
    if (!fresh.length) return 0;
    if (st === S) { S.tray.push(...fresh); changed(); document.getElementById("tray")?.lastElementChild?.scrollIntoView({ inline: "end", block: "nearest" }); }
    else storeTray(st.id, [...tray, ...fresh]);
    return fresh.length;
  }
  const dwellText = (s) => (s > 0 ? `${s} s` : (S.spec.moves || "swoop") === "cut" ? "0 s (shortest dissolve)" : "0 s (passes through)");
  const asFrame = (t) => ({ dwell_s: null, keep_soft: !!t.soft, arrive: null, ...(t.frame || {}), box: t.box, label: t.label || "", note: t.note || "" });
  function trayAdd(id) {
    const t = S.tray.find((x) => x.id === id); if (!t) return;
    S.tray = S.tray.filter((x) => x !== t); S.spec.frames.push(asFrame(t)); S.sel = S.spec.frames.length - 1; changed();
  }
  function trayRemove(ids) {
    const gone = S.tray.filter((x) => ids.includes(x.id));
    S.tray = S.tray.filter((x) => !ids.includes(x.id));
    S.spec.dismissed.push(...gone.map((x) => x.box)); changed();
  }
  function takeOut(i) {  // out of the video, back to the suggestions: nothing is lost
    const [f] = S.spec.frames.splice(i, 1);
    S.tray.unshift({ ...trayItem("Yours", f.box, f.label, f.note, f.keep_soft), frame: { dwell_s: f.dwell_s ?? null, keep_soft: !!f.keep_soft, arrive: f.arrive ?? null } });
    S.sel = null; changed();
  }
  async function suggestMore(n = 5) {
    const st = S, b = document.getElementById("more-quick"), note = document.getElementById("more-note");
    b.disabled = true;
    try {
      const ask = () => api(`/api/${state.slug}/tour/${st.id}/more`, { method: "POST", body: { aspect: st.aspect, n,
        have: [...st.spec.frames, ...st.tray].map((x) => x.box), removed: st.spec.dismissed } });
      let r = await ask();
      if (!r.ai_ready) {
        note.textContent = "First look at this photo: about half a minute…";
        const job = await waitJob((await submitJob("suggest", { photos: [st.id.slice(0, 12)], set: { aspect: st.aspect } })).id);
        if (job.status !== "done") { note.textContent = `That didn't work: ${job.error}`; return; }
        r = await ask();
      }
      const k = addToTray(r.frames.map((c) => ({ ...trayItem(SIZE[c.band] || "Quick", c.box, c.caption || c.label, ""), unnamed: !c.caption })), st);
      if (st !== S) return;
      note.textContent = k ? `${k} added to the suggestions${r.left ? `; ${r.left} more to see` : "; that was the last of them"}` : "The scan has nothing more for this photo. Try the AI director, or draw your own.";
      nameTray();
    } finally { b.disabled = false; }
  }
  async function nameTray() {  // names for new suggestions, in the background (cached per photo)
    const st = S, todo = S.tray.filter((x) => x.unnamed);
    if (!todo.length || S.naming) return;
    st.naming = true;
    try {
      const job = st.usedDirector  // it's already loaded; Florence would push it off the GPU
        ? await waitJob((await submitJob("director", { photo: st.id.slice(0, 12), action: "name", model: dirModel(), frames: todo.map((x) => ({ box: x.box })) })).id)
        : await waitJob((await submitJob("caption", { photo: st.id.slice(0, 12), boxes: todo.map((x) => x.box) })).id);
      const r = job.summary || {};
      todo.forEach((t, i) => {
        const name = r.names?.[i] || r.captions?.[t.box.join(",")] || "";
        for (const x of [...st.tray.filter((y) => y.id === t.id), ...st.spec.frames.filter((f) => !f.label && f.box.join() === t.box.join())]) { if (name) x.label = name; delete x.unnamed; }
      });
      if (st === S) { const quiet = JSON.stringify(S.spec); S.cur = snap(); storeTray(S.id, S.tray); renderAll(); if (quiet !== S.saved) save(); } else storeTray(st.id, st.tray);
    } catch { /* unnamed suggestions are still usable */ } finally { st.naming = false; }
  }
  // Tours from before the tray let the AI add frames by itself: they move to the tray, and only the user's own frames play.
  async function migrate() {
    if (S.spec.mode === "manual" && S.info.saved) return;
    const st = S, old = structuredClone(S.spec), wasSaved = S.info.saved;
    let moved = [];
    if (wasSaved && S.info.ai_ready) {
      const r = await api(`/api/${state.slug}/tour/${st.id}/suggest`, { method: "POST", body: { aspect: st.aspect, spec: old } }).catch(() => null);
      if (r?.plays) moved = r.picks;
    }
    if (st !== S) return;
    S.spec.mode = "manual";
    for (const k of ["ai_frames", "ai_close", "director"]) delete S.spec[k];
    if (!S.tray.length) S.tray = moved.map((c) => ({ ...trayItem(c.source === "director" ? "Director" : "Quick", c.box, c.source === "director" ? c.label : c.caption || c.label, c.why || ""), unnamed: false }));
    S.cur = snap(); storeTray(S.id, S.tray);
    if (!wasSaved) { S.saved = JSON.stringify(S.spec); return; }  // a photo without a tour yet: nothing to write
    S.moved = moved.length;
    save();
  }

  // ---------- frame edits, undo, autosave -------------------------------------------------------------------
  function addFrame(f) {
    S.spec.frames.push({ box: f.box, label: f.label || "", dwell_s: null, keep_soft: false, arrive: null, note: f.note || "" });
    S.sel = S.spec.frames.length - 1; changed();
  }
  function select(i) {
    S.sel = i;
    if (i != null) showTab("frame");
    document.querySelectorAll("#fstrip .fcard[data-i]").forEach((c) => c.classList.toggle("sel", +c.dataset.i === i));
    drawOverlays();  // the selected frame gets the handles and goes on top
    renderSelected(); renderFrameBar();
  }
  function move(from, to) {
    const [f] = S.spec.frames.splice(from, 1); S.spec.frames.splice(to, 0, f);
    if (S.spec.order !== "keep") S.spec.order = "keep";  // reordering by hand means "use my order"
    S.sel = to; changed();
  }
  function remove(i) { S.spec.frames.splice(i, 1); S.sel = null; changed(); }

  function changed(fromUndo = false) {
    const now = snap();
    S.moved = 0;
    if (!fromUndo && now !== S.cur) { S.history.push(S.cur); if (S.history.length > 200) S.history.shift(); }
    S.cur = now; storeTray(S.id, S.tray);
    renderAll(); drawOverlays();
    clearTimeout(S.timers.r); S.timers.r = setTimeout(() => refresh(false), 350);
    clearTimeout(S.timers.s); S.timers.s = setTimeout(() => save(), 700);  // autosave
  }
  function undo() {
    if (!S?.history.length) return;
    ({ spec: S.spec, tray: S.tray } = JSON.parse(S.history.pop())); S.sel = null; changed(true);
  }
  // compare specs as the server stores them (it fills defaults), to tell "the file changed elsewhere" from "this photo changed"
  const norm = (sp) => JSON.stringify({ mode: sp.mode, order: sp.order, ai_frames: sp.ai_frames ?? null, ai_close: !!sp.ai_close, speed: sp.speed ?? 1,
    reveal_s: sp.reveal_s ?? null, reveal: sp.reveal || null, brief: sp.brief || "", director: sp.director || null, story: sp.story || "", story_model: sp.story_model || null,
    surround: sp.surround || "photo", surround_colour: (sp.surround_colour || "#000000").toLowerCase(),
    dwell_s: sp.dwell_s ?? null, arrive: sp.arrive || "push", moves: sp.moves || "swoop",
    frames: (sp.frames || []).map((f) => ({ box: f.box.map(Math.round), label: f.label || "", dwell_s: f.dwell_s ?? null, keep_soft: !!f.keep_soft, arrive: f.arrive || null, note: f.note || "" })),
    dismissed: (sp.dismissed || []).map((b) => b.map(Math.round)) });

  async function save(st = S) {
    if (!st) return false;
    clearTimeout(st.timers.s);
    const body = JSON.stringify(st.spec);
    if (body === st.saved && !st.conflict) { renderSaveState(st); return true; }
    st.saving = true; renderSaveState(st);
    try {
      const r = await api(`/api/${state.slug}/tour/${st.id}`, { method: "PUT", body: { spec: st.spec, mtime: st.mtime } });
      st.mtime = r.mtime; st.saved = body; st.saveError = null; st.conflict = null;
      if (st === S) showStatus(api, state.slug, "detail_tour");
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

  // ---------- server round-trips ------------------------------------------------------------------------------
  const chk = (f) => (f ? S.checkOf.get(f.box.join()) : null);
  const boxesKey = () => JSON.stringify(S.spec.frames.map((f) => f.box));
  async function refresh(first) {
    const st = S, n = ++S.req, key = boxesKey(), frames = structuredClone(S.spec.frames), body = { aspect: S.aspect, spec: S.spec };
    try {
      const [checks, path] = await Promise.all([
        api(`/api/${state.slug}/tour/${S.id}/check`, { method: "POST", body: { aspect: S.aspect, frames } }),
        frames.length ? api(`/api/${state.slug}/tour/${S.id}/path`, { method: "POST", body }) : { error: "nothing in the video yet" },
      ]);
      if (st !== S || n !== S.req) return;  // a newer edit is on its way: its answer counts, not this one
      S.checks = { ...checks, key }; S.checkOf = new Map(frames.map((f, i) => [f.box.join(), checks.frames[i]]));
      S.path = path.error ? null : path; S.pathError = path.error;
      const sc = document.getElementById("scrub");
      if (S.path) { sc.max = S.path.frames.length - 1; if (first || +sc.value > +sc.max) sc.value = 0; }
      renderAll(); drawOverlays(); showFrame();
    } catch (e) { toast(e.message, true); }
  }

  let frameReq = 0;
  function showFrame() {
    const sc = document.getElementById("scrub"), img = document.getElementById("preview");
    if (!S.path) { img.removeAttribute("src"); document.getElementById("scrub-t").textContent = "–"; return; }
    const i = Math.min(+sc.value, S.path.frames.length - 1), [cx, cy, w] = S.path.frames[i];
    document.getElementById("scrub-t").textContent = `${(i / S.path.fps).toFixed(1)} s`;
    const n = ++frameReq;
    const m = (S.path.mattes || []).find((mm) => mm.f0 <= i && i <= mm.f1 && Math.min((i - mm.f0) / mm.fade_f, (mm.f1 - i) / mm.fade_f) >= 0.5);
    const url = `/api/${state.slug}/tour/${S.id}/frame?cx=${cx}&cy=${cy}&w=${w}&aspect=${encodeURIComponent(S.aspect)}&mode=${S.path.reveal_mode}`
      + (S.path.pad_colour ? `&pad=${encodeURIComponent(S.path.pad_colour)}` : "")
      + (m ? `&box=${m.box.map(Math.round).join(",")}&surround=${m.style}&colour=${encodeURIComponent(m.colour)}` : "");
    const probe = new Image();
    probe.onload = () => { if (n === frameReq) img.src = url; };
    probe.src = url;
    drawPath();
  }

  // ---------- outputs ---------------------------------------------------------------------------------------
  async function run(kind, btn) {
    if (!(await save())) return toast("Your frames couldn't be saved yet: see the message in the panel", true);
    if (!S.spec.frames.length) return toast("Nothing is in the video yet: add or draw a frame first", true);
    const others = tourSet().includes(S.id) ? tourSet().filter((id) => id !== S.id) : [];
    const infos = await Promise.all(others.map((id) => api(`/api/${state.slug}/tour/${id}?aspect=${encodeURIComponent(S.aspect)}`)));
    const bare = infos.filter((x) => !x.spec.frames.length);
    if (bare.length && !confirm(`${bare.map((x) => x.asset.path).join(", ")}: no frames of yours yet. ${bare.some((x) => !x.saved) ? "The AI will choose frames for photos you haven't opened." : "They will be left out."} Continue?`)) return;
    await busy(btn, kind === "render" ? "Exporting…" : "Updating preview…", async () => {
      const ids = tourSet();
      const photos = (ids.length && ids.includes(S.id) ? ids : [S.id]).map((id) => id.slice(0, 12));
      const profile = localStorage.getItem("ssshots.profile");  // the active Settings profile, plus this tour's shape
      const params = { stream: "detail_tour", photos, set: { aspect: S.aspect }, ...(profile ? { style: `config/styles/${profile}.yaml` } : {}) };
      let job = await waitJob((await submitJob("plan", params)).id);
      if (job.status !== "done") return;
      job = await waitJob((await submitJob(kind, { stream: "detail_tour" })).id);
      if (job.status !== "done") return;
      toast(`${kind === "render" ? "Final video" : "Preview"} ready: ${kind === "render" ? "saved in Videos → Exports" : "watch it in Videos"}`);
      if (S) showStatus(api, state.slug, "detail_tour");
    });
  }

  // ---------- events ------------------------------------------------------------------------------------------
  function bind(main) {
    const q = (sel) => main.querySelector(sel);
    q("#draw").addEventListener("click", () => setDraw(S.layer.hidden));
    q("#fit").addEventListener("click", () => showWhole());
    q("#from-view").addEventListener("click", frameFromView);
    q("#show-vf").checked = vfOn();
    q("#show-vf").addEventListener("change", (e) => { localStorage.setItem("ssshots.viewfinder", e.target.checked ? "1" : "0"); placeViewfinder(); });
    q("#lock").checked = locked();
    q("#lock").addEventListener("change", (e) => localStorage.setItem("ssshots.lockShape", e.target.checked ? "1" : "0"));
    main.querySelectorAll('input[name="surround"]').forEach((r) => r.addEventListener("change", () => { S.spec.surround = r.value; changed(); }));
    main.querySelectorAll('input[name="reveal-fit"]').forEach((r) => r.addEventListener("change", () => { S.spec.reveal = r.value; changed(); }));
    q("#pad-colour").addEventListener("change", (e) => { S.spec.surround_colour = e.target.value; S.spec.reveal = "colour"; changed(); });
    q("#sur-colour").addEventListener("change", (e) => { S.spec.surround_colour = e.target.value; if ((S.spec.surround || "photo") === "photo") S.spec.surround = "colour"; changed(); });
    q("#show-path").addEventListener("change", (e) => { S.showPath = e.target.checked; drawPath(); });
    q("#show-tray").addEventListener("change", (e) => { S.showTray = e.target.checked; drawOverlays(); });
    q("#aspect").addEventListener("change", (e) => { localStorage.setItem("ssshots.aspect", e.target.value); view(main, S.id); });
    // pace & AI: sliders show their value while dragging, and apply when released
    const setSpec = (k, v, dflt) => { if (v === dflt) delete S.spec[k]; else S.spec[k] = v; changed(); };
    q("#speed").addEventListener("input", (e) => (q("#v-speed").textContent = `${(+e.target.value).toFixed(2)}×`));
    q("#speed").addEventListener("change", (e) => setSpec("speed", +e.target.value, 1));
    q("#dwell").addEventListener("input", (e) => (q("#v-dwell").textContent = dwellText(+e.target.value)));
    q("#dwell").addEventListener("change", (e) => setSpec("dwell_s", +e.target.value, null));
    q("#more-quick").addEventListener("click", guard(() => suggestMore()));
    q("#bring-back").addEventListener("click", () => {
      S.tray.push(...S.spec.dismissed.map((b) => ({ ...trayItem("Removed", b, ""), unnamed: true }))); S.spec.dismissed = []; changed(); nameTray();
    });
    main.querySelectorAll('input[name="arrive"]').forEach((r) => r.addEventListener("change", () => setSpec("arrive", r.value, "push")));
    main.querySelectorAll('input[name="moves"]').forEach((r) => r.addEventListener("change", () => setSpec("moves", r.value, "swoop")));
    q("#reveal").addEventListener("input", (e) => (q("#v-reveal").textContent = `${e.target.value} s`));
    q("#reveal").addEventListener("change", (e) => setSpec("reveal_s", +e.target.value, null));
    q("#pace-reset").addEventListener("click", () => { for (const k of ["speed", "dwell_s", "arrive", "moves", "reveal_s"]) delete S.spec[k]; changed(); });
    bindOrder(q);
    q("#scrub").addEventListener("input", () => { showTab("video"); showFrame(); });
    let playing = null;
    S.stopPlay = () => { if (playing) clearInterval(playing); playing = null; };
    q("#play").addEventListener("click", (e) => {
      if (playing) { clearInterval(playing); playing = null; e.target.textContent = "▶"; return; }
      e.target.textContent = "❚❚"; showTab("video");
      playing = setInterval(() => {
        const sc = q("#scrub"); const step = Math.max(1, Math.round((S.path?.fps || 30) / 6));
        if (+sc.value >= +sc.max) { clearInterval(playing); playing = null; e.target.textContent = "▶"; return; }
        sc.value = +sc.value + step; showFrame();
      }, 1000 / 6);
    });
    q("#undo").addEventListener("click", undo);
    setupDirector(q).catch((e) => toast(e.status === 404 ? "The app was updated while it was running: close it, start `ssshots ui` again and reload." : e.message, true));
    q("#ed-preview").addEventListener("click", guard((e) => run("preview", e.currentTarget)));
    q("#ed-export").addEventListener("click", guard((e) => run("render", e.currentTarget)));

    // the video's frames: select, drag to reorder, take out
    const strip = q("#fstrip");
    strip.addEventListener("click", (e) => {
      const start = e.target.dataset.start;
      if (start === "brief") { showTab("choose"); document.querySelector('details.tool[data-tool="brief"]').open = true; return; }
      if (start === "quick") { showTab("choose"); document.querySelector('details.tool[data-tool="quick"]').open = true; return guard(() => suggestMore())(); }
      if (start === "draw") return setDraw(true);
      const c = e.target.closest(".fcard"); if (!c) return;
      if (c.dataset.add !== undefined) return setDraw(true);
      const i = +c.dataset.i;
      if (e.target.dataset.act === "out") return takeOut(i);
      select(i); fitToViewfinder(S.spec.frames[i].box);
    });
    let dragFrom = null;
    strip.addEventListener("dragstart", (e) => { dragFrom = +e.target.closest(".fcard[data-i]")?.dataset.i; });
    strip.addEventListener("dragover", (e) => { if (e.target.closest(".fcard[data-i]")) e.preventDefault(); });
    strip.addEventListener("drop", (e) => {
      e.preventDefault();
      const to = +e.target.closest(".fcard[data-i]")?.dataset.i;
      if (Number.isInteger(dragFrom) && Number.isInteger(to) && dragFrom !== to) move(dragFrom, to);
    });

    const trayBox = q("#tray-box");
    trayBox.addEventListener("click", (e) => {
      const all = e.target.dataset.tray;
      if (all === "all") { S.spec.frames.push(...S.tray.map(asFrame)); S.tray = []; S.sel = null; return changed(); }
      if (all === "clear") return trayRemove(S.tray.map((t) => t.id));
      const c = e.target.closest(".fcard[data-t]"); if (!c) return;
      const act = e.target.dataset.act, t = S.tray.find((x) => x.id === c.dataset.t);
      if (act === "add") trayAdd(t.id); else if (act === "remove") trayRemove([t.id]); else fitToViewfinder(t.box);
    });
    for (const [ev, on] of [["mouseover", true], ["mouseout", false]]) trayBox.addEventListener(ev, (e) => {
      const c = e.target.closest(".fcard[data-t]"); if (c) S.els.get(`t${c.dataset.t}`)?.classList.toggle("hot", on);
    });

    // side panel and the bar under the photo: selected frame, AI, photos (delegated: these parts re-render)
    const side = q("#ed-side");
    const frameAct = guard(async (e) => {
      const act = e.target.closest("[data-act]")?.dataset.act; if (!act) return;
      const i = S.sel, f = S.spec.frames[i];
      if (act === "up" && i > 0) move(i, i - 1);
      else if (act === "down" && i < S.spec.frames.length - 1) move(i, i + 1);
      else if (act === "out") takeOut(i);
      else if (act === "del") remove(i);
      else if (act === "fix" && chk(f)?.fix_box) { f.box = chk(f).fix_box.map(Math.round); f.keep_soft = false; changed(); }
      else if (act === "go") fitToViewfinder(f.box);
      else if (act === "deselect") select(null);
      else if (act === "drop-photo") {
        saveTourSet(tourSet().filter((x) => x !== e.target.dataset.id)); renderPhotos();
      }
    });
    side.addEventListener("click", frameAct);
    q("#frame-bar").addEventListener("click", frameAct);
    side.addEventListener("change", (e) => {
      const k = e.target.dataset.k, f = S.spec.frames[S.sel]; if (!k || !f) return;
      if (k === "label") f.label = e.target.value.trim();
      if (k === "dwell") f.dwell_s = e.target.value ? Math.max(0, +e.target.value) : null;
      if (k === "keep_soft") f.keep_soft = e.target.checked;
      if (k === "arrive") f.arrive = e.target.value || null;
      changed();
    });
  }

  function keys(e) {
    if (!S || !document.getElementById("osd") || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    if ((e.key === "f" || e.key === "F") && !e.ctrlKey && !e.metaKey) setDraw(S.layer.hidden);
    if ((e.key === "v" || e.key === "V") && !e.ctrlKey && !e.metaKey) frameFromView();
    if (e.key === "Escape") setDraw(false);
    if ((e.ctrlKey || e.metaKey) && (e.key === "z" || e.key === "Z")) { e.preventDefault(); undo(); }
    if ((e.key === "Delete" || e.key === "Backspace") && S.sel != null) remove(S.sel);
  }

  // ---------- rendering ---------------------------------------------------------------------------------------
  function renderAll() {
    const root = document.getElementById("ed-side"); if (!root || !S) return;
    const sp = S.spec, tour = S.info.tour;
    const speed = sp.speed ?? 1, dwell = sp.dwell_s ?? tour.dwell_s;
    root.querySelector("#speed").value = speed; root.querySelector("#v-speed").textContent = `${speed.toFixed(2)}×`;
    root.querySelector("#dwell").value = dwell; root.querySelector("#v-dwell").textContent = dwellText(dwell);
    root.querySelectorAll('input[name="arrive"]').forEach((r) => (r.checked = r.value === (sp.arrive || "push")));
    root.querySelectorAll('input[name="surround"]').forEach((r) => (r.checked = r.value === (sp.surround || "photo")));
    root.querySelector("#sur-colour").value = root.querySelector("#pad-colour").value = sp.surround_colour || "#000000";
    const fit = sp.reveal || (tour.reveal_mode === "crop" ? "crop" : sp.surround === "colour" ? "colour" : "blur");
    root.querySelectorAll('input[name="reveal-fit"]').forEach((r) => (r.checked = r.value === fit));
    root.querySelectorAll('input[name="moves"]').forEach((r) => (r.checked = r.value === (sp.moves || "swoop")));
    root.querySelector("#pace-reset").hidden = !["speed", "dwell_s", "arrive", "moves", "reveal_s"].some((k) => sp[k] != null && sp[k] !== { speed: 1, arrive: "push", moves: "swoop" }[k]);
    const rev = sp.reveal_s ?? tour.reveal_s;
    root.querySelector("#reveal").value = rev; root.querySelector("#v-reveal").textContent = `${rev} s`;
    root.querySelector("#pace-len").textContent = S.path ? `· video ${S.path.duration_s.toFixed(1)} s` : "";
    renderOrder();
    if (S.sel != null && S.sel >= S.spec.frames.length) S.sel = null;
    renderStrip(); renderTray(); renderSelected(); renderFrameBar(); renderSaveState(); renderStory();
    document.getElementById("duration").textContent = S.path ? `tour length ${S.path.duration_s.toFixed(1)} s` : S.pathError || "";
    document.getElementById("preview").title = S.path?.reason || "";
  }

  // ---------- order ideas (PLAN_005): computed on demand from the frames' sizes and positions --------------------
  const boxKey = (b) => b.map((v) => Math.round(v)).join(",");
  const setKey = (frames) => frames.map((f) => boxKey(f.box)).sort().join("|");  // the frames, whatever their order
  let strategies = null;
  async function bindOrder(q) {
    q("#order-go").addEventListener("click", () => getOrders());
    q("#order-by").addEventListener("change", () => { if (S.orders) getOrders(); });
    q("#order-out").addEventListener("click", (e) => { const c = e.target.closest("[data-order]"); if (c && !c.disabled) useOrder(+c.dataset.order); });
    if (!strategies) strategies = await api("/api/frame-orders").catch(() => []);
    const sel = document.getElementById("order-by");
    if (sel && sel.options.length === 1) sel.insertAdjacentHTML("beforeend", strategies.map((s) => `<option value="${esc(s.key)}">${esc(s.name)}</option>`).join(""));
    if (S.orderBy) sel.value = S.orderBy;
  }
  async function getOrders() {
    const st = S, btn = document.getElementById("order-go"), by = document.getElementById("order-by").value;
    if (S.spec.frames.length < 2) { S.orders = null; renderOrder(); return toast("Add at least two frames to order", true); }
    S.orderBy = by; btn.disabled = true; btn.textContent = "Working…";
    try {
      const frames = S.spec.frames.map((f) => f.box);
      const r = await api(`/api/${state.slug}/tour/${S.id}/orders`, { method: "POST", body: { frames, aspect: S.aspect, key: by === "auto" ? null : by } });
      if (S !== st) return;
      S.orders = { res: r, boxes: frames, set: setKey(S.spec.frames), by };
    } catch (e) { toast(e.message, true); }
    btn.disabled = false; btn.textContent = "Get orders"; renderOrder();
  }
  function useOrder(k) {
    const o = S.orders?.res.options[k]; if (!o) return;
    const pool = [...S.spec.frames], picked = [];
    for (const i of o.order) {  // match by box, so a frame dragged since asking still lands in the right place
      const at = pool.findIndex((f) => boxKey(f.box) === boxKey(S.orders.boxes[i]));
      if (at < 0) return toast("The frames changed: Get orders again", true);
      picked.push(pool.splice(at, 1)[0]);
    }
    S.spec.frames = picked; S.spec.order = "keep"; S.sel = null;
    changed();
    toast(`${o.name}: the strip is in that order now. Update preview to see it.`);
    getOrders();  // show how the new order rates (it's yours now)
  }
  function diagram(order, boxes) {  // the photo's shape, numbered dots at the frames' centres, arrows between them
    const W = S.info.asset.width, H = S.info.asset.height, w = 104, h = Math.max(40, Math.round(w * H / W));
    const pts = order.map((i) => { const b = boxes[i]; return [((b[0] + b[2]) / 2) / W * w, ((b[1] + b[3]) / 2) / H * h]; });
    const line = pts.map((p) => p.map((v) => v.toFixed(1)).join(",")).join(" ");
    return `<svg class="odiag" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><rect x="0.5" y="0.5" width="${w - 1}" height="${h - 1}" rx="3"/>
      <defs><marker id="oarr" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L6,3 L0,6 z"/></marker></defs>
      <polyline points="${line}" marker-mid="url(#oarr)" marker-end="url(#oarr)"/>
      ${pts.map((p, n) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="5"/><text x="${p[0].toFixed(1)}" y="${(p[1] + 2.8).toFixed(1)}">${n + 1}</text>`).join("")}</svg>`;
  }
  // what a quality score is made of, in plain words (PLAN_005 section 3)
  function scoreWhy(p) {
    if (!p || p.q >= 100 && p.T <= 1.0001) return "nothing to improve";
    const bits = [];
    bits.push(p.X ? `crosses itself ${p.X}×` : "no crossings");
    bits.push(p.T <= 1.02 ? "shortest travel" : `${Math.round((p.T - 1) * 100)}% more travel than the shortest`);
    if (p.B > 0) bits.push("doubles back");
    if (p.J > 0.5) bits.push("one long jump");
    if (p.Zc > 0.25) bits.push("zooms in and out");
    return bits.join(" · ");
  }
  const scoreBar = (q) => `<span class="oq"><span class="obar"><i style="width:${Math.round(q)}%"></i></span> score ${Math.round(q)}</span>`;
  function renderOrder() {
    const out = document.getElementById("order-out"), note = document.getElementById("order-note"); if (!out) return;
    document.getElementById("order-legacy").hidden = S.spec.order !== "auto";
    if (!S.orders) { out.innerHTML = ""; note.textContent = S.spec.frames.length < 2 ? "Two or more frames can be ordered." : ""; return; }
    const stale = S.orders.set !== setKey(S.spec.frames), r = S.orders.res;
    const cur = r.current, m = cur.matches[0];
    note.textContent = stale ? "The frames changed since: Get orders again (the scores below are for the frames as they were)." :
      "Scores are 0 to 100: higher is a smoother camera path (short travel, no crossings, no doubling back).";
    // your order first, scored the same way, so it compares directly with the ideas
    const mine = `<div class="ocard mine${stale ? " stale" : ""}">${diagram(cur.order, S.orders.boxes)}
        <span class="obody"><b>Your order</b>${m ? `<span class="muted">Matches ${esc(m.name)} (${m.agreement}%)</span>` : ""}
          <span class="oreason">${esc(scoreWhy(cur.parts))}</span>${scoreBar(cur.quality)}</span></div>`;
    out.innerHTML = mine + (!r.options.length ? `<p class="hint">No strong pattern here: your own order, or Smooth path, is a good choice.</p>`
      : r.options.map((o, k) => `<button type="button" class="ocard" data-order="${k}" ${stale ? "disabled" : ""}>
          ${diagram(o.order, S.orders.boxes)}
          <span class="obody"><b>${esc(o.name)}</b>${o.also.length ? `<span class="muted">Also: ${esc(o.also.join(", "))}</span>` : ""}
            <span class="oreason">${esc(o.reason)}</span>
            <span class="owhy muted">${esc(scoreWhy(o.parts))}</span>
            ${scoreBar(o.quality)}${o.quality > cur.quality + 0.5 ? `<span class="obetter">+${Math.round(o.quality - cur.quality)} on yours</span>` : ""}
            <span class="ouse">${o.agreement >= 99 ? "In use (your order)" : "Use this order"}</span></span></button>`).join(""));
  }

  function renderStrip() {
    const el = document.getElementById("fstrip"); if (!el) return;
    document.getElementById("strip-note").textContent = !S.spec.frames.length ? "" : matchMedia("(pointer: coarse)").matches
      ? "plays in this order · tap to edit · ← → under the photo to reorder" : "plays in this order · click to edit · drag to reorder";
    if (!S.spec.frames.length) {
      el.innerHTML = `<div class="start"><span>Nothing in the video yet. Start with:</span><button data-start="brief">Make versions</button>
        <button data-start="quick">Suggest frames</button><button data-start="draw">Draw my own</button></div>`;
      return;
    }
    el.innerHTML = S.spec.frames.map((f, i) => {
      const c = chk(f);
      const flag = !c ? "" : c.below_budget ? (f.keep_soft ? `<span class="dot kept" title="Soft, kept anyway">●</span>` : `<span class="dot soft" title="Will look soft">⚠</span>`) : `<span class="dot ok" title="Sharp">●</span>`;
      return `<div class="fcard ${i === S.sel ? "sel" : ""}" data-i="${i}" draggable="true" title="Frame ${i + 1}${f.label ? ": " + esc(f.label) : ""}">
        <img alt="" loading="lazy" draggable="false" src="${thumbUrl(f.box)}"><span class="num">${i + 1}</span>${flag}
        <span class="cap"><span class="txt">${esc(f.label || (c ? `${c.zoom}× zoom` : ""))}</span><button class="mini" data-act="out" title="Take out of the video (back to the suggestions)" aria-label="Take frame ${i + 1} out of the video">✕</button></span></div>`;
    }).join("") + `<div class="fcard add" data-add title="Draw a new frame on the photo (F)"><span class="plus">＋</span><span class="cap">Draw frame</span></div>`;
  }

  function renderTray() {
    const box = document.getElementById("tray-box"), el = document.getElementById("tray"); if (!el) return;
    box.hidden = !S.tray.length;
    document.getElementById("tray-note").textContent = S.moved
      ? `${S.moved} frame(s) the AI used to add by itself are here now. They no longer play unless you add them.` : `${S.tray.length} · not in the video until you add them`;
    const bb = document.getElementById("bring-back"), gone = S.spec.dismissed.length;
    bb.hidden = !gone; bb.textContent = `Bring back ${gone} removed`;
    const html = S.tray.map((t) => `<div class="fcard sug" data-t="${t.id}" title="${esc(t.label)}${t.note ? "\n" + esc(t.note) : ""}">
      <img alt="" loading="lazy" src="${thumbUrl(t.box)}"><span class="num">${esc(t.source)}</span>
      <span class="cap"><span class="txt">${t.label ? esc(t.label) : t.unnamed ? `<span class="muted">naming…</span>` : "unnamed"}</span></span>
      <span class="acts"><button class="mini" data-act="add">＋ Add</button><button class="mini" data-act="remove" title="Remove this suggestion" aria-label="Remove this suggestion">✕</button></span></div>`).join("");
    if (el.dataset.html !== html) { el.dataset.html = html; el.innerHTML = html; }  // unchanged cards stay put under the pointer
  }

  function renderFrameBar() {  // the selected frame's main actions, right under the photo (shown on phones)
    const el = document.getElementById("frame-bar"); if (!el) return;
    const i = S.sel, f = S.spec.frames[i];
    el.hidden = f == null;
    if (f == null) return;
    const n = S.spec.frames.length, soft = chk(f)?.below_budget && !f.keep_soft && chk(f)?.fix_box;
    el.innerHTML = `<strong>Frame ${i + 1} of ${n}</strong>
      <button data-act="up" ${i ? "" : "disabled"} aria-label="Earlier">←</button><button data-act="down" ${i < n - 1 ? "" : "disabled"} aria-label="Later">→</button>
      ${soft ? `<button data-act="fix" title="Same centre, zoomed out just enough to be sharp">Make sharp</button>` : ""}
      <button data-act="out" title="Back to the suggestions">Take out</button><button data-act="del" class="danger">Delete</button>
      <button data-act="deselect" class="primary">Done</button>`;
  }

  function renderSelected() {
    const el = document.getElementById("selected"); if (!el) return;
    const i = S.sel, f = S.spec.frames[i];
    document.getElementById("tab-frame").textContent = f ? `Frame ${i + 1}` : "Frame";
    if (f == null) {
      const n = S.spec.frames.length, soft = S.spec.frames.filter((x) => chk(x)?.below_budget && !x.keep_soft).length;
      el.innerHTML = `<h2>No frame selected</h2>
        <p class="hint" style="margin:0 0 6px">${n ? "Click a frame in the strip below to change it." : "Draw one on the photo, or use the Choose tab."}</p>
        ${soft ? `<p class="soft-note">⚠ ${soft} frame(s) will look soft: click them to fix.</p>` : ""}
        ${(S.checks?.key === boxesKey() ? S.checks.overlaps : []).map((o) => `<p class="soft-note">Frames ${o.a + 1} and ${o.b + 1} mostly show the same area (${Math.round(100 * Math.max(o.iou, o.inside))}% overlap).</p>`).join("")}`;
      return;
    }
    const c = chk(f), budget = S.checks?.budget ?? S.info.tour.min_native_ratio;
    const sharp = !c ? "" : c.below_budget
      ? `<p class="soft-note" title="${c.r_eff} photo pixels per video pixel; sharp needs ${budget}">⚠ ${f.keep_soft ? "Kept although soft" : "Will look soft"} at ${c.zoom}× zoom: the photo has less detail here than the video needs.</p>
         <div class="row">${c.fix_box ? `<button class="small" data-act="fix" title="Same centre, zoomed out just enough to be sharp">Widen until sharp</button>` : ""}
         <label class="small-note"><input type="checkbox" data-k="keep_soft" ${f.keep_soft ? "checked" : ""}> Keep anyway</label></div>`
      : `<p><span class="badge ok" title="${c.r_eff} photo pixels per video pixel (sharp needs ${budget})">Sharp · ${c.zoom}× zoom</span></p>`;
    el.innerHTML = `<div class="row" style="justify-content:space-between"><h2 style="margin:0">Frame ${i + 1} of ${S.spec.frames.length}</h2>
        <button class="link small-note" data-act="deselect">done</button></div>
      <img class="sel-thumb" alt="" src="${thumbUrl(f.box)}">
      ${f.note ? `<p class="small-note">🎬 ${esc(f.note)}</p>` : ""}
      ${sharp}
      <div class="field"><label>Name <input type="text" data-k="label" value="${esc(f.label || "")}" placeholder="optional, shown in reports"></label></div>
      <div class="field"><label>Seconds here <input type="number" data-k="dwell" value="${f.dwell_s ?? ""}" placeholder="${S.spec.dwell_s ?? S.info.tour.dwell_s}" step="0.1" min="0" style="width:80px"></label></div>
      <div class="field"><label>Here the camera <select data-k="arrive">
        <option value="" ${f.arrive ? "" : "selected"}>${VERB[S.spec.arrive || "push"]} (tour setting)</option>
        ${Object.entries(VERB).map(([v, verb]) => `<option value="${v}" ${f.arrive === v ? "selected" : ""}>${verb}</option>`).join("")}</select></label></div>
      <div class="row"><button class="small" data-act="up" ${i ? "" : "disabled"}>← Earlier</button><button class="small" data-act="down" ${i < S.spec.frames.length - 1 ? "" : "disabled"}>Later →</button>
        <button class="small" data-act="go">Zoom to it</button></div>
      <div class="row" style="margin-top:8px"><button class="small" data-act="out" title="Back to the suggestions">Take out of the video</button><span style="flex:1"></span><button class="small danger" data-act="del">Delete</button></div>`;
  }

  async function renderPhotos() {
    const el = document.getElementById("photos"); if (!el) return;
    const set = tourSet(), joined = set.includes(S.id) && set.length > 1;
    const assets = joined ? await api(`/api/${state.slug}/assets`) : [];
    if (!S) return;
    const by = Object.fromEntries(assets.map((a) => [a.id, a]));
    el.innerHTML = `<h2>Photos in this tour</h2>
      ${joined ? `<div class="photo-list">${set.map((id, k) => `<div class="pcard ${id === S.id ? "cur" : ""}">
          <a href="#/edit/tour/${esc(id)}" title="${esc(by[id]?.path || id)}"><img alt="" src="/api/${state.slug}/thumb/${esc(id)}"><span class="num">${k + 1}</span></a>
          ${id === S.id ? "" : `<button class="mini" data-act="drop-photo" data-id="${esc(id)}" title="Leave this photo out of the tour">✕</button>`}</div>`).join("")}</div>
        <p class="small-note muted">They play in this order, joined with crossfades. Click one to edit its frames.</p>`
        : `<p class="small-note muted">Just this photo.</p>`}
      <a class="link small-note" href="#/media/select">${joined ? "Change photos…" : "Add more photos…"}</a>`;
  }

  // ---------- AI director --------------------------------------------------------------------------------------
  let MODELS = [];
  const dirModel = () => localStorage.getItem("ssshots.directorModel") || MODELS.find((m) => m.default)?.key || "qwen3-vl-4b";
  const modelName = (k) => MODELS.find((m) => m.key === k)?.name || k;
  // directions: named briefs; the text's SEARCH and ORDER lines are shown as choices
  let DIRS = [];
  const dirName = () => { const n = shared.get("direction") || localStorage.getItem("ssshots.direction"); return DIRS.some((d) => d.name === n) ? n : DIRS[0]?.name; };
  const setDir = (name) => { shared.set("direction", name); localStorage.setItem("ssshots.direction", name); };  // (the latter: for new projects)
  const dirNow = () => DIRS.find((d) => d.name === dirName());
  const dirPart = (t, k) => (t.match(new RegExp(`^\\s*${k}\\s*:\\s*(.*)$`, "im"))?.[1] || "").trim().toLowerCase();
  const dirBody = (t) => t.replace(/^\s*(SEARCH|ORDER)\s*:.*$/gim, "").trim();
  async function setupDirections(q) {
    const show = () => {
      const d = dirNow(); if (!d || !S) return;
      const whole = dirPart(d.text, "SEARCH").startsWith("whole"), best = dirPart(d.text, "ORDER").startsWith("best");
      q("#dir-sel").innerHTML = DIRS.map((x) => `<option ${x.name === d.name ? "selected" : ""}>${esc(x.name)}</option>`).join("");
      q("#dir-text").value = dirBody(d.text); q("#dir-search").value = whole ? "whole" : "parts"; q("#dir-order").value = best ? "best" : "hide";
      q("#dir-hint").textContent = `${whole ? "Composed frames from the whole photo" : "Overlooked details, searched in parts"} · ${best ? "ranked, best first" : "hardest to guess first"}`;
      q("#treat-time").textContent = `Close, medium and wide frames · ${whole ? "about 2" : "about 3"} minutes the first time`;
      const del = q("#dir-del"); del.hidden = !d.edited; del.textContent = d.built_in ? "Back to the original text" : "Delete this direction";
      renderStory();
    };
    const load = async () => { DIRS = await api("/api/directions"); show(); };
    const store = async (name, text) => {
      await api(`/api/directions/${encodeURIComponent(name)}`, { method: "PUT", body: { text } });
      setDir(name);
      await load();
    };
    const save = guard(async () => {
      const d = dirNow(), text = `${q("#dir-text").value.trim()}\n\nSEARCH: ${q("#dir-search").value}\nORDER: ${q("#dir-order").value}`;
      if (!q("#dir-text").value.trim()) { show(); return toast("A direction can't be empty", true); }
      await store(d.name, text); toast(`"${d.name}" saved`);
    });
    q("#dir-sel").addEventListener("change", (e) => { setDir(e.target.value); show(); });
    for (const id of ["#dir-text", "#dir-search", "#dir-order"]) q(id).addEventListener("change", save);
    q("#dir-new").addEventListener("click", guard(async () => {
      const name = prompt("Name of the new direction:")?.trim(); if (!name) return;
      if (DIRS.some((d) => d.name.toLowerCase() === name.toLowerCase())) return toast("That name is taken", true);
      await store(name, dirNow().text);
      document.querySelector('details.tool[data-tool="brief"]').open = true; q("#dir-edit").open = true; q("#dir-text").focus();
    }));
    q("#dir-del").addEventListener("click", guard(async () => {
      const d = dirNow();
      if (!confirm(d.built_in ? `Put "${d.name}" back to its original text? Your text is lost.` : `Delete "${d.name}"?`)) return;
      await api(`/api/directions/${encodeURIComponent(d.name)}`, { method: "DELETE" }); await load();
    }));
    await load();
  }
  async function setupDirector(q) {
    MODELS = await api("/api/director/models");
    const sel = q("#dir-model");
    sel.innerHTML = MODELS.map((m) => `<option value="${esc(m.key)}" ${m.key === dirModel() ? "selected" : ""}>${esc(m.name)} · ~${m.vram_gb} GB GPU${m.default ? " (recommended)" : ""}</option>`).join("");
    const note = () => {
      const m = MODELS.find((x) => x.key === sel.value);
      q("#dir-model-name").textContent = m.name;
      q("#dir-model-note").innerHTML = `Larger models take longer but give better results. ${esc(m.name)}: ${esc(m.note)}. Loading takes about 30 s the first time.${m.downloaded ? "" : ` <strong>Downloads ${m.download_gb} GB first.</strong>`}`;
    };
    sel.addEventListener("change", () => { localStorage.setItem("ssshots.directorModel", sel.value); note(); });
    note();
    q("#dir-propose").addEventListener("click", guard(() => directorRun("propose")));
    q("#dir-treat").addEventListener("click", guard(() => directorRun("treatment")));
    q("#treat-n").value = localStorage.getItem("ssshots.treatN") || 6; q("#v-treat").textContent = q("#treat-n").value;
    q("#treat-n").addEventListener("input", (e) => { q("#v-treat").textContent = e.target.value; localStorage.setItem("ssshots.treatN", e.target.value); });
    q("#treat-mine").checked = localStorage.getItem("ssshots.treatMine") !== "0";
    q("#treat-mine").addEventListener("change", (e) => localStorage.setItem("ssshots.treatMine", e.target.checked ? "1" : "0"));
    await setupDirections(q);
    q("#brief-photo").value = S.spec.brief || "";
    q("#brief-photo").addEventListener("change", (e) => { if (S) { S.spec.brief = e.target.value.trim(); changed(); } });
    q("#dir-find-go").addEventListener("click", guard(() => directorRun("find")));
    q("#dir-find").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); directorRun("find"); } });
  }

  // run a director job, showing its latest progress line while it works
  async function directorJob(params, status) {
    let job = await submitJob("director", params);
    while (job.status === "queued" || job.status === "running") {
      await new Promise((r) => setTimeout(r, 900));
      job = await api(`/api/jobs/${job.id}`);
      const line = job.log?.length ? String(job.log[job.log.length - 1]) : "";
      if (status.isConnected && line) status.textContent = line;
    }
    return job;
  }

  async function directorRun(action) {
    const st = S, model = dirModel(), status = document.getElementById("dir-status");
    const params = { photo: st.id.slice(0, 12), action, model };
    const direction = dirNow();
    if (action === "treatment" && direction) params.direction = direction.name;  // (so any page can keep the result)
    if (action !== "find") params.brief = [st.spec.brief || "", direction?.text || ""].map((x) => x.trim()).filter(Boolean).join("\n");
    if (action === "propose") params.n = 6;
    if (action === "find") {
      params.query = document.getElementById("dir-find").value.trim();
      if (!params.query) return toast("Type what to find, e.g. the boat", true);
    }
    if (action === "treatment") {
      params.n = +document.getElementById("treat-n").value;
      params.aspect = st.aspect;
      params.again = document.getElementById("treat-again").checked;
      if (document.getElementById("treat-mine").checked) params.frames = st.spec.frames.map((f) => ({ box: f.box, name: f.label || "" }));
    }
    const buttons = document.querySelectorAll("#director button.primary, #dir-propose");
    buttons.forEach((b) => (b.disabled = true));
    status.hidden = false; status.className = "small-note saving";
    status.textContent = `${modelName(model)} is starting…`;
    st.usedDirector = true;
    try {
      const job = await directorJob(params, status);
      if (["propose", "treatment"].includes(action)) markSeen(st.id, job.id);  // its results are kept below; not again from the queue
      if (st !== S && job.status === "done") {  // another photo is open now: keep the results for this one
        if (action === "treatment") saveVersions(st.id, job.summary.versions, model, direction?.name, { aspect: params.aspect, at: job.ended });
        if (action === "propose") addToTray(job.summary.details.map((x, i) => ideaItem(x, i, st)), st);
      }
      if (st !== S) return;
      if (job.status !== "done") { status.className = "small-note error"; status.textContent = `The director failed: ${job.error}`; return; }
      const r = job.summary, took = `${r.think_s} s${r.load_s > 1 ? ` + ${r.load_s} s loading` : ""}`;
      status.className = "small-note";
      if (action === "propose") {
        const k = addToTray(r.details.map((x, i) => ideaItem(x, i)));
        status.textContent = `${modelName(model)} had ${r.details.length} idea(s) in ${took}; ${k} new, added to the suggestions. Names come from a quick look, so check the pictures.`;
      } else if (action === "find") {
        const f = r.found[0];
        if (!f) { status.textContent = `${modelName(model)} didn't find "${params.query}" (${took}).`; return; }
        const box = versionFrame(f), note = f.agrees === false ? `you asked for "${params.query}"; up close it looks like ${f.seen || "something else"}` : "";
        const k = addToTray([trayItem("Found", box, f.seen || params.query, note, true)]);
        fitToViewfinder(box);
        status.textContent = (f.agrees === false ? `The closest match to "${params.query}" looks like ${f.seen ? `"${f.seen}"` : "something else"} up close: check it.` : `Found "${params.query}" in ${took}.`)
          + (k ? " It's in the suggestions." : " You already have it, or removed it before.");
      } else {
        saveVersions(S.id, r.versions, model, direction?.name, { aspect: params.aspect, at: job.ended });
        renderStory();
        status.textContent = r.versions.some((v) => v.frames.length)
          ? `${r.versions.length} version(s) from ${r.details.length} verified details, in ${took}.` : "No detail in this photo was clear and rewarding enough. Draw your own frames, or try another direction.";
      }
    } finally {
      buttons.forEach((b) => (b.disabled = false));
    }
  }

  // versions are kept per photo and direction on the laptop, so you can come back and compare, on any device
  const versionsKey = (id, dir) => `photo.${id}.versions.${dir || "Overlooked details"}`;
  // (`at`: when the job ended, so an older job's versions never replace newer ones)
  const saveVersions = (id, versions, model, dir, { aspect, at } = {}) => shared.set(versionsKey(id, dir), { versions, model, aspect: aspect || S?.aspect, at: at || new Date().toISOString() });
  const loadVersions = () => { const n = dirName(); return n ? shared.get(versionsKey(S.id, n), null) : null; };
  // an idea from the director: a composed frame (with its rank), or a subject to frame sharply
  const ideaItem = (x, i, st = S) => (x.compose ? trayItem(SIZE[x.band] || `#${i + 1}`, fitShape(x.box, x.band), x.name, x.why) : trayItem("Director", sharpFrame(x.box, st), x.name, x.why));
  const SIZE = { close: "Close", medium: "Medium", wide: "Wide" }, BANDS = { close: [0.08, 0.25], medium: [0.25, 0.5], wide: [0.5, 0.85] };
  function fitShape(b, band) {  // the video's shape around a composed frame, held to its size (as director.frame_for, tight)
    const fit = Math.min(W(), H() * A()), [lo, hi] = BANDS[band] || [0, 1];
    const w = Math.min(Math.max(Math.min(Math.max(b[2] - b[0], (b[3] - b[1]) * A()), fit), lo * fit), hi * fit), cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
    return clampBox([cx - w / 2, cy - w / A() / 2, cx + w / 2, cy + w / A() / 2]);
  }

  // the video-shaped frame around a detail (as director.frame_for), at the chosen closeness
  const closeW = () => +(localStorage.getItem("ssshots.close") || 480);
  function versionFrame(f) {
    if (f.mine) return f.box;
    if (f.compose) return fitShape(f.box, f.band);
    const [x0, y0, x1, y1] = f.box, w = Math.min(Math.max((x1 - x0) * 2, (y1 - y0) * 2 * A(), closeW()), W(), H() * A());
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    return clampBox([cx - w / 2, cy - w / A() / 2, cx + w / 2, cy + w / A() / 2]);
  }
  // a sharp, video-shaped frame around a subject the director pointed at
  function sharpFrame(b, st = S) {
    const w = Math.min(Math.max((b[2] - b[0]) * 1.15, (b[3] - b[1]) * 1.15 * A(), st.info.tour.min_native_ratio * st.info.output.width * st.info.master.src_per_master), W(), H() * A());
    const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
    return clampBox([cx - w / 2, cy - w / A() / 2, cx + w / 2, cy + w / A() / 2]);
  }
  const sameBox = (a, b) => a.every((v, i) => Math.abs(v - b[i]) < 2);
  const keptBy = (v) => S.spec.frames.filter((m) => v.frames.some((f) => (f.mine ? sameBox(f.box, m.box) : sameBox(versionFrame(f), m.box))));
  function applyVersion(v, model) {
    const mine = S.spec.frames, kept = keptBy(v), out = mine.filter((m) => !kept.includes(m));
    S.spec.frames = v.frames.map((f) => {
      const m = mine.find((x) => sameBox(f.mine ? f.box : versionFrame(f), x.box));
      return m ? { ...m, note: f.note || m.note || "" } : { box: versionFrame(f).map(Math.round), label: f.name, dwell_s: null, keep_soft: !f.mine && !f.compose, arrive: null, note: f.note || "" };
    });
    S.tray.unshift(...out.map((f) => ({ ...trayItem("Yours", f.box, f.label, f.note, f.keep_soft), frame: { dwell_s: f.dwell_s ?? null, keep_soft: !!f.keep_soft, arrive: f.arrive ?? null } })));
    // hiding the whole picture needs cuts and a long reveal; ranked frames keep the user's own pace
    Object.assign(S.spec, { mode: "manual", order: "keep", ...(v.order === "best" ? {} : { moves: "cut", arrive: "push", reveal_s: 8 }), story: `${v.title}: ${v.why}`, story_model: model });
    S.sel = null; changed();
    toast(`"${v.title}" is in the video${out.length ? `; ${out.length} of your frames went to the suggestions` : ""}. Undo goes back.`);
  }

  function renderStory() {
    const el = document.getElementById("dir-story-box"); if (!el) return;
    const sv = loadVersions(), list = (sv?.versions || []).filter((v) => v.frames.length);
    const used = (S.spec.story || "").split(":")[0];
    const key = JSON.stringify([sv, used, closeW(), S.aspect]);
    if (el.dataset.key === key) return;  // unchanged: keep opened reasons and scroll position
    el.dataset.key = key;
    const framed = list.some((v) => v.frames.some((f) => !f.mine && !f.compose));
    el.innerHTML = !list.length ? "" : `${!framed ? "" : `
      <label for="treat-close" class="field-label">How close <strong id="v-close">${closeW()} px wide</strong></label>
      <input type="range" id="treat-close" min="280" max="1400" step="20" value="${closeW()}" title="Applies to these versions; use one again to change the frames already in the video">
      <div class="range-ends"><span>more mystery, softer</span><span>sharper, gives away more</span></div>`}
      ${list.map((v, k) => `<article class="version ${v.title === used ? "used" : ""}">
        <header><strong>${esc(v.title)}</strong><button class="small" data-apply="${k}">${v.title === used ? "Use again" : "Use this"}</button></header>
        <div class="vstrip">${v.frames.map((f, n) => `<div class="vcell"><button class="vpic" data-v="${k}" data-n="${n}" title="${esc(f.name)}${f.mine ? " (yours)" : ""}${f.unsure ? "; its place in the ranking isn't steady" : ""}: show on the photo">
          <img alt="" loading="lazy" src="${thumbUrl(versionFrame(f))}"><span>${f.rank ? `#${f.rank}${f.unsure ? "?" : ""}` : `${n + 1}.`} ${f.band ? `<b>${f.band}</b> ` : ""}${esc(f.name)}</span></button>
          <button class="mini vadd" data-vadd="${k}" data-n="${n}" title="Add only this frame to the video" aria-label="Add ${esc(f.name)} to the video">＋</button></div>`).join("")}</div>
        <details class="more-opts"><summary>Why these</summary><p class="small-note">${esc(v.why)}</p>
          <ol>${v.frames.map((f) => `<li><strong>${esc(f.name)}</strong>${f.mine ? " (yours)" : ""}${f.note ? `: ${esc(f.note)}` : ""}</li>`).join("")}</ol></details>
      </article>`).join("")}`;
    el.querySelector("#treat-close")?.addEventListener("input", (e) => (el.querySelector("#v-close").textContent = `${e.target.value} px wide`));
    el.querySelector("#treat-close")?.addEventListener("change", (e) => { localStorage.setItem("ssshots.close", e.target.value); renderStory(); });
    el.querySelectorAll("[data-apply]").forEach((b) => b.addEventListener("click", () => {
      const v = list[+b.dataset.apply], lose = S.spec.frames.length - keptBy(v).length;
      if (lose && !b.dataset.armed) {  // say what it replaces before doing it
        const label = b.textContent; b.dataset.armed = "1"; b.textContent = `Replace ${lose} frame${lose > 1 ? "s" : ""}?`; b.classList.add("primary");
        setTimeout(() => { if (b.isConnected) { delete b.dataset.armed; b.textContent = label; b.classList.remove("primary"); } }, 4000);
        return;
      }
      applyVersion(v, sv.model);
    }));
    el.querySelectorAll("[data-vadd]").forEach((b) => b.addEventListener("click", () => {
      const f = list[+b.dataset.vadd].frames[+b.dataset.n], box = versionFrame(f).map(Math.round);
      if (S.spec.frames.some((x) => sameBox(x.box, box))) return toast("It's already in the video");
      S.spec.frames.push({ box, label: f.name, dwell_s: null, keep_soft: !f.compose, arrive: null, note: f.note || "" });
      S.sel = S.spec.frames.length - 1; changed();
    }));
    el.querySelectorAll(".vpic").forEach((b) => b.addEventListener("click", () => fitToViewfinder(versionFrame(list[+b.dataset.v].frames[+b.dataset.n]))));
  }

  function leave() {
    if (S && (JSON.stringify(S.spec) !== S.saved) && !S.conflict) save(S);  // flush the autosave
    S?.stopPlay?.(); if (S?.viewer) S.viewer.destroy(); S = null;
  }
  document.addEventListener("keydown", keys);  // once per page; ignored unless the editor is open
  return { view, leave, jobDone };
}
