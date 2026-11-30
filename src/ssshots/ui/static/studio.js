// Detail tour editor: pick pan & zoom frames by hand on a deep-zoom photo, with AI assistance.
// Layout (shared editor shell): photo canvas in the middle, frames in play order along the bottom (like slides),
// the selected frame / photos / AI / settings on the right. Edits save automatically, with undo.
// Coordinates: frames/boxes are SOURCE display pixels (what the planner uses); OpenSeadragon works in
// MASTER pixels (the 6144 px render master the tiles are cut from). master = source / s, s = src_per_master.

/* global OpenSeadragon */
import { editShell, showStatus, busy } from "./edit.js";

export function createStudio(h) {
  const { api, esc, toast, guard, submitJob, waitJob, state } = h;
  let S = null; // editor state for the open photo

  const tourKey = () => `ssshots.tour.${state.slug}`;
  const tourSet = () => JSON.parse(localStorage.getItem(tourKey()) || "[]");
  const saveTourSet = (ids) => localStorage.setItem(tourKey(), JSON.stringify(ids));
  const FORMATS = [["16:9", "16:9 · YouTube, landscape"], ["9:16", "9:16 · Reels, Shorts, TikTok"], ["1:1", "1:1 · Instagram square"],
                   ["4:5", "4:5 · Instagram portrait"], ["4:3", "4:3 · Classic"], ["3:2", "3:2 · Photo"], ["21:9", "21:9 · Cinematic"]];
  const ARRIVE = { push: ["Push in", "Arrive slightly wide and creep in while resting"], hold: ["Hold still", "Rest on the frame without moving"],
                   pull: ["Pull back", "Rest, slowly widening a little"] };
  const VERB = { push: "pushes in", hold: "holds still", pull: "pulls back" };

  // ---------- entry ---------------------------------------------------------------------------------
  async function view(main, assetId) {
    if (S) leave();
    if (!assetId) { location.hash = "#/media/select"; return; }  // a tour starts by choosing photos
    const aspect = localStorage.getItem("ssshots.aspect") || "16:9";
    const info = await api(`/api/${state.slug}/tour/${assetId}?aspect=${encodeURIComponent(aspect)}`);
    S = { id: assetId, info, aspect, spec: structuredClone(info.spec), saved: JSON.stringify(info.spec), mtime: info.overrides_mtime,
          history: [], cur: JSON.stringify(info.spec), saving: false, saveError: null, conflict: null,
          checks: null, sugg: null, path: null, showAlt: false, showPath: true, sel: null, viewer: null, els: new Map(), timers: {} };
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
        <label class="row" style="gap:6px"><input type="checkbox" id="show-alt"> more AI ideas</label>
      </div>
      <div id="osd" class="osd" aria-label="Photo: scroll to zoom, drag to pan"></div>
      <div class="scrub">
        <button id="play" class="small" aria-label="Play the camera move">▶</button>
        <input type="range" id="scrub" min="0" max="0" value="0" aria-label="Position in the tour">
        <span class="mono" id="scrub-t">0.0 s</span><span class="muted" id="duration"></span>
      </div>`;
    document.getElementById("ed-bottom").innerHTML = `<div class="strip-head"><strong>Frames in play order</strong>
        <span class="muted small-note">Click to edit · drag to reorder · dashed = added by the AI</span></div>
      <div class="fstrip" id="fstrip" aria-label="Frames in play order"></div>`;
    document.getElementById("ed-side").innerHTML = `
      <div id="conflict"></div>
      <section id="selected"></section>
      <section id="framing"><h2>Frame shape</h2>
        <label class="row small-note" style="gap:6px" title="Off: draw frames of any shape; the video shows each one whole">
          <input type="checkbox" id="lock"> Lock new frames to the video's shape</label>
        <div class="field"><div class="small-note muted">Around a frame that doesn't match the video's shape</div>
          <div class="row" style="gap:8px"><div class="seg" role="radiogroup" aria-label="Around the frame">
            <label title="Show the rest of the photo around it (blurred only past the photo's edges)"><input type="radio" name="surround" value="photo"><span>Photo</span></label>
            <label title="Blur everything outside the frame while the camera rests on it"><input type="radio" name="surround" value="blur"><span>Blur</span></label>
            <label title="Fill everything outside the frame with a colour"><input type="radio" name="surround" value="colour"><span>Colour</span></label></div>
            <input type="color" id="sur-colour" aria-label="Fill colour" title="Fill colour"></div></div>
      </section>
      <section id="pace"><h2>Pace <span class="muted" id="pace-len"></span></h2>
        <div class="field"><label for="speed">Camera speed <strong id="v-speed"></strong></label>
          <input type="range" id="speed" min="0.25" max="8" step="0.05" aria-describedby="speed-note">
          <div class="small-note muted range-ends" id="speed-note"><span>slower, longer video</span><span>faster, shorter</span></div></div>
        <div class="field"><label for="dwell">Seconds at each frame <strong id="v-dwell"></strong></label>
          <input type="range" id="dwell" min="0.5" max="8" step="0.5"></div>
        <div class="field"><div class="small-note muted">At each frame</div>
          <div class="seg" role="radiogroup" aria-label="At each frame">${Object.entries(ARRIVE).map(([v, [label, tip]]) =>
            `<label title="${tip}"><input type="radio" name="arrive" value="${v}"><span>${label}</span></label>`).join("")}</div></div>
        <div class="field"><div class="small-note muted">Between frames</div>
          <div class="seg" role="radiogroup" aria-label="Between frames">
            <label title="Zoom out while travelling, then back in: shows where the next detail is"><input type="radio" name="moves" value="swoop"><span>Swoop</span></label>
            <label title="Move straight across, no zooming out"><input type="radio" name="moves" value="glide"><span>Glide</span></label>
            <label title="A short dissolve, no travel: nothing gives away where the frames are until the reveal"><input type="radio" name="moves" value="cut"><span>Cut</span></label></div></div>
        <div class="field"><label for="reveal">Final reveal <strong id="v-reveal"></strong></label>
          <input type="range" id="reveal" min="2" max="20" step="0.5"></div>
        <button class="link small-note" id="pace-reset" hidden>Back to the default pace</button>
      </section>
      <section id="sugg-box"><h2>AI suggestions</h2>
        <div class="field"><label for="ai-n">Suggest <strong id="v-ai"></strong> frames <span class="muted small-note" id="ai-room"></span></label>
          <input type="range" id="ai-n" min="0" max="10" step="1"></div>
        <label class="row small-note" style="gap:6px" title="Let suggestions sit nearer each other and overlap more, so more of them fit">
          <input type="checkbox" id="ai-close"> Allow suggestions closer together</label>
        <label class="row small-note" style="gap:6px" title="Off: suggestions are only shown, for you to keep or remove; the video uses only the frames you kept">
          <input type="checkbox" id="ai-plays"> Play suggestions I haven't kept yet</label>
        <div id="sugg"></div></section>
      <section id="director"><h2>🎬 AI director</h2>
        <p class="small-note muted" style="margin:0 0 6px">A vision-language model that looks at the photo like a person: it proposes named details
          and finds what you ask for. From your brief it searches the photo at full resolution for overlooked details, checks each one up close,
          and makes versions of the video that keep the whole picture hidden until the end.</p>
        <div class="field"><label for="brief-trip" class="small-note">Your brief (all photos of this trip)</label>
          <textarea id="brief-trip" rows="5" style="width:100%" placeholder="What should this video do to the viewer? What matters, what to avoid, how should it end?"></textarea></div>
        <div class="field"><label for="brief-photo" class="small-note">Extra for this photo (optional)</label>
          <textarea id="brief-photo" rows="2" style="width:100%"></textarea></div>
        <div class="field"><label for="treat-n" class="small-note">Details per version <strong id="v-treat">6</strong></label>
          <input type="range" id="treat-n" min="2" max="12" step="1" value="6"></div>
        <div class="field"><label for="treat-close" class="small-note">How close <strong id="v-close"></strong></label>
          <input type="range" id="treat-close" min="280" max="1400" step="20">
          <div class="small-note muted range-ends"><span>closer: more mystery, softer</span><span>wider: sharper, gives more away</span></div></div>
        <label class="row small-note" style="gap:6px"><input type="checkbox" id="treat-mine" checked> Keep my frames in every version</label>
        <label class="row small-note" style="gap:6px"><input type="checkbox" id="treat-again"> Search the photo again</label>
        <button class="primary" id="dir-treat" style="margin:6px 0" title="Searches the photo (about 6 minutes the first time, then cached for the same brief)">Make versions from my brief</button>
        <p class="small-note muted" style="margin:0 0 6px">About 6 minutes the first time for a photo and brief.</p>
        <div class="field"><label for="dir-model" class="small-note muted">Model</label>
          <select id="dir-model" style="width:100%"></select>
          <p class="small-note muted" id="dir-model-note" style="margin:4px 0 0"></p></div>
        <div class="row" style="gap:6px">
          <button class="small" id="dir-propose" title="The director proposes the photo's most interesting details; they join the suggestions (🎬)">Suggest details</button></div>
        <div class="row" style="gap:6px;margin-top:6px"><input type="text" id="dir-find" placeholder="Find… e.g. the boat, people on the bridge" style="flex:1;min-width:0">
          <button class="small" id="dir-find-go">Find</button></div>
        <p class="small-note" id="dir-status" aria-live="polite" style="margin:6px 0 0"></p>
        <div id="dir-story-box"></div>
      </section>
      <section><h2>What the camera sees</h2><img id="preview" class="preview" alt="The video frame at the current position"></section>
      <section id="photos"></section>
      <details class="settings">
        <summary>Tour settings</summary>
        <div class="field"><label class="row" style="gap:6px"><input type="checkbox" id="ai-all"> Let the AI choose every frame (ignores yours)</label></div>
        <div class="field"><div class="small-note muted">Order</div>
          <div class="seg" role="radiogroup" aria-label="Order">
            <label title="The order of the frame strip"><input type="radio" name="order" value="keep"><span>My order</span></label>
            <label title="The shortest, smoothest camera path"><input type="radio" name="order" value="auto"><span>Best order</span></label></div></div>
        <p class="small-note muted">Ending: ${esc(info.reveal_mode)} · saved automatically to <code>overrides.yaml</code>, so the command line uses your frames too.</p>
      </details>`;
    bind(main);
    openViewer();
    renderAll();
    renderPhotos();
    refresh(true);
    showStatus(api, state.slug, "detail_tour");
  }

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
    const pad = w > Math.min(W(), H() * A()) + 1, sur = S.spec.surround || "photo", free = Math.abs(bw / bh / A() - 1) > 0.02;
    return `/api/${state.slug}/tour/${S.id}/frame?cx=${(box[0] + box[2]) / 2}&cy=${(box[1] + box[3]) / 2}&w=${w}&aspect=${encodeURIComponent(S.aspect)}`
      + `${thumb ? "&thumb=1" : ""}&mode=${pad ? "blurfill" : "fill"}`
      + (free && sur !== "photo" ? `&box=${box.map(Math.round).join(",")}&surround=${sur}&colour=${encodeURIComponent(S.spec.surround_colour || "#000000")}` : "");
  }
  const thumbUrl = (box) => frameUrl(box);
  function frameFromView() {
    let b;
    if (vfOn()) {  // exactly what the viewfinder shows
      const r = vfRect(), vp = S.viewer.viewport;
      const p0 = vp.viewerElementToImageCoordinates(new OpenSeadragon.Point(r.x, r.y));
      const p1 = vp.viewerElementToImageCoordinates(new OpenSeadragon.Point(r.x + r.w, r.y + r.h));
      b = [p0.x, p0.y, p1.x, p1.y].map((v) => v * s());
      if (b[0] < 0 || b[1] < 0 || b[2] > W() || b[3] > H()) {  // past the photo: keep the video's shape, inside the photo
        const w = Math.min(b[2] - b[0], W(), H() * A());
        b = clampBox([(b[0] + b[2]) / 2 - w / 2, (b[1] + b[3]) / 2 - w / A() / 2, (b[0] + b[2]) / 2 + w / 2, (b[1] + b[3]) / 2 + w / A() / 2]);
      }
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
    addFrame({ box: b.map(Math.round) });
    toast(`Frame ${S.spec.frames.length} added from the view`);
  }

  // ---------- viewer & overlays ----------------------------------------------------------------------
  function openViewer() {
    S.viewer = OpenSeadragon({
      element: document.getElementById("osd"), tileSources: `/api/${state.slug}/tiles/${S.id}.dzi`,
      showNavigationControl: false, showNavigator: true, navigatorPosition: "BOTTOM_RIGHT",
      maxZoomPixelRatio: 2, visibilityRatio: 1, constrainDuringPan: true, animationTime: 0.5,
      gestureSettingsMouse: { clickToZoom: false, dblClickToZoom: true },
    });
    S.viewer.addHandler("open", () => { drawOverlays(); drawPath(); placeViewfinder(); });
    S.viewer.addHandler("resize", placeViewfinder);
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

  const vfOn = () => localStorage.getItem("ssshots.viewfinder") !== "0";
  function vfRect() {  // the viewfinder in viewer pixels: the video's shape, as large as fits with a margin
    const el = S.viewer.element, W0 = el.clientWidth, H0 = el.clientHeight, m = 0.06;
    let w = W0 * (1 - 2 * m), h = w / A();
    if (h > H0 * (1 - 2 * m)) { h = H0 * (1 - 2 * m); w = h * A(); }
    return { x: (W0 - w) / 2, y: (H0 - h) / 2, w, h };
  }
  function placeViewfinder() {
    if (!S?.viewer) return;
    let vf = S.viewer.element.querySelector(".viewfinder");
    if (!vf) { vf = document.createElement("div"); vf.className = "viewfinder"; vf.innerHTML = `<span></span>`; S.viewer.element.appendChild(vf); }
    vf.hidden = !vfOn();
    const r = vfRect();
    Object.assign(vf.style, { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
    vf.querySelector("span").textContent = S.aspect;
  }
  // show a box (source px) so its video-shaped view fills the viewfinder
  function fitToViewfinder(box) {
    const bw = box[2] - box[0], bh = box[3] - box[1], w = Math.max(bw, bh * A()), cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2;
    const r = vfRect(), el = S.viewer.element, kx = el.clientWidth / r.w, ky = el.clientHeight / r.h;
    const W2 = w * kx, H2 = (w / A()) * ky;
    S.viewer.viewport.fitBounds(toVp([cx - W2 / 2, cy - H2 / 2, cx + W2 / 2, cy + H2 / 2]));
  }

  function setDraw(on) {
    S.layer.hidden = !on; S.viewer.setMouseNavEnabled(!on);
    const b = document.getElementById("draw");
    b.setAttribute("aria-pressed", on); b.textContent = on ? "Drag on the photo… (Esc to cancel)" : "＋ Draw frame";
  }

  function drawOverlays() {
    if (!S.viewer?.world.getItemCount()) return;
    for (const el of S.els.values()) S.viewer.removeOverlay(el);
    S.els.clear();
    const user = S.spec.mode === "auto" ? [] : S.spec.frames;
    const order = user.map((_, i) => i).filter((i) => i !== S.sel);
    if (S.sel != null && S.sel < user.length) order.push(S.sel);  // the selected frame last: on top of the others
    for (const i of order) {
      const f = user[i], c = S.checks?.frames?.[i], sel = i === S.sel;
      const el = document.createElement("div");
      el.className = "frame" + (sel ? " sel" : " dim") + (c?.below_budget ? (f.keep_soft ? " soft-kept" : " soft") : "");
      el.innerHTML = `<span class="tag" title="${sel ? "" : "Click to select this frame"}">${i + 1}${f.label ? " · " + esc(f.label.length > 24 ? f.label.slice(0, 23) + "…" : f.label) : ""}${c ? ` · ${c.zoom}×` : ""}</span>
        ${sel ? ["nw", "ne", "sw", "se"].map((k) => `<i class="h ${k}" data-h="${k}"></i>`).join("") : ""}`;
      S.viewer.addOverlay(el, toVp(f.box));
      S.els.set(`f${i}`, el);
      if (sel) bindFrame(el, i);
      else el.querySelector(".tag").addEventListener("pointerdown", (ev) => { ev.stopPropagation(); ev.preventDefault(); select(i); });
    }
    const list = [...(S.sugg?.picks || []).map((b) => ({ ...b, kind: "pick" })),
                  ...(S.showAlt ? (S.sugg?.alternatives || []).map((b) => ({ ...b, kind: "alt" })) : [])];
    list.forEach((sg, j) => {
      const el = document.createElement("div");
      el.className = `sugg ${sg.kind}`;
      const nm = sgName(sg);
      el.innerHTML = `<span class="tag" title="${esc(nm)}">AI${nm ? " · " + esc(nm.length > 28 ? nm.slice(0, 27) + "…" : nm) : ""} ${sg.zoom}×
        <button class="mini" data-act="accept" title="Keep as my frame">✓</button><button class="mini" data-act="dismiss" title="Never suggest this again">✕</button></span>`;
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

  // ---------- frame edits, undo, autosave -------------------------------------------------------------------
  function addFrame(f) {
    if (S.spec.mode === "auto") S.spec.mode = "assist";  // drawing a frame means you want it used
    S.spec.frames.push({ box: f.box, label: f.label || "", dwell_s: null, keep_soft: false, arrive: null, note: f.note || "" });
    S.sel = S.spec.frames.length - 1; changed();
  }
  const sgName = (sg) => (sg.source === "director" ? sg.label || sg.caption : sg.caption || sg.label) || "";
  function acceptSugg(sg) { addFrame({ box: sg.box.map(Math.round), label: sgName(sg), note: sg.why || "" }); }
  function dismissSugg(sg) { S.spec.dismissed.push(sg.box.map(Math.round)); changed(); }
  function select(i) {
    S.sel = i;
    document.querySelectorAll("#fstrip .fcard[data-i]").forEach((c) => c.classList.toggle("sel", +c.dataset.i === i));
    drawOverlays();  // the selected frame gets the handles and goes on top
    renderSelected();
  }
  function move(from, to) {
    const [f] = S.spec.frames.splice(from, 1); S.spec.frames.splice(to, 0, f);
    if (S.spec.order !== "keep") S.spec.order = "keep";  // reordering by hand means "use my order"
    S.sel = to; changed();
  }
  function remove(i) { S.spec.frames.splice(i, 1); S.sel = null; changed(); }

  function changed(fromUndo = false) {
    const now = JSON.stringify(S.spec);
    if (!fromUndo && now !== S.cur) { S.history.push(S.cur); if (S.history.length > 200) S.history.shift(); }
    S.cur = now;
    renderAll(); drawOverlays();
    clearTimeout(S.timers.r); S.timers.r = setTimeout(() => refresh(false), 350);
    clearTimeout(S.timers.s); S.timers.s = setTimeout(() => save(), 700);  // autosave
  }
  function undo() {
    if (!S?.history.length) return;
    S.spec = JSON.parse(S.history.pop()); S.sel = null; changed(true);
  }
  // compare specs as the server stores them (it fills defaults), to tell "the file changed elsewhere" from "this photo changed"
  const norm = (sp) => JSON.stringify({ mode: sp.mode, order: sp.order, ai_frames: sp.ai_frames ?? null, ai_close: !!sp.ai_close, speed: sp.speed ?? 1,
    reveal_s: sp.reveal_s ?? null, brief: sp.brief || "", director: sp.director || null, story: sp.story || "", story_model: sp.story_model || null,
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
  async function refresh(first) {
    const body = { aspect: S.aspect, spec: S.spec };
    try {
      const [checks, sugg, path] = await Promise.all([
        api(`/api/${state.slug}/tour/${S.id}/check`, { method: "POST", body: { aspect: S.aspect, frames: S.spec.frames } }),
        api(`/api/${state.slug}/tour/${S.id}/suggest`, { method: "POST", body }),
        api(`/api/${state.slug}/tour/${S.id}/path`, { method: "POST", body }),
      ]);
      if (!S) return;
      S.checks = checks; S.sugg = sugg; S.path = path.error ? null : path; S.pathError = path.error;
      const sc = document.getElementById("scrub");
      if (S.path) { sc.max = S.path.frames.length - 1; if (first || +sc.value > +sc.max) sc.value = 0; }
      renderAll(); drawOverlays(); showFrame();
      nameSuggestions();
    } catch (e) { toast(e.message, true); }
  }

  async function nameSuggestions() {
    const todo = S?.sugg?.uncaptioned || [];
    if (!todo.length || S.naming) return;
    const st = S; st.naming = true;
    try {
      // with the AI director in use, it names them too: it's already loaded (Florence would push it off the GPU)
      const job = st.spec.director
        ? await waitJob((await submitJob("director", { photo: st.id.slice(0, 12), action: "name", model: st.spec.director, frames: todo.map((b) => ({ box: b })) })).id)
        : await waitJob((await submitJob("caption", { photo: st.id.slice(0, 12), boxes: todo })).id);
      if (job.status === "done" && st === S) refresh(false);
    } finally { st.naming = false; }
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
      + (m ? `&box=${m.box.map(Math.round).join(",")}&surround=${m.style}&colour=${encodeURIComponent(m.colour)}` : "");
    const probe = new Image();
    probe.onload = () => { if (n === frameReq) img.src = url; };
    probe.src = url;
    drawPath();
  }

  // ---------- outputs ---------------------------------------------------------------------------------------
  async function run(kind, btn) {
    if (!(await save())) return toast("Your frames couldn't be saved yet: see the message in the panel", true);
    await busy(btn, kind === "render" ? "Exporting…" : "Updating preview…", async () => {
      const ids = tourSet();
      const photos = (ids.length && ids.includes(S.id) ? ids : [S.id]).map((id) => id.slice(0, 12));
      const profile = localStorage.getItem("ssshots.profile");  // the active Settings profile, plus this tour's shape
      const params = { stream: "detail_tour", photos, set: { aspect: S.aspect }, ...(profile ? { style: `config/styles/${profile}.yaml` } : {}) };
      let job = await waitJob((await submitJob("plan", params)).id);
      if (job.status !== "done") return;
      job = await waitJob((await submitJob(kind, { stream: "detail_tour" })).id);
      if (job.status !== "done") return;
      toast(`${kind === "render" ? "Final video" : "Preview"} ready: watch it in Videos`);
      if (S) showStatus(api, state.slug, "detail_tour");
    });
  }

  // ---------- events ------------------------------------------------------------------------------------------
  function bind(main) {
    const q = (sel) => main.querySelector(sel);
    q("#draw").addEventListener("click", () => setDraw(S.layer.hidden));
    q("#fit").addEventListener("click", () => S.viewer.viewport.goHome());
    q("#from-view").addEventListener("click", frameFromView);
    q("#show-vf").checked = vfOn();
    q("#show-vf").addEventListener("change", (e) => { localStorage.setItem("ssshots.viewfinder", e.target.checked ? "1" : "0"); placeViewfinder(); });
    q("#lock").checked = locked();
    q("#lock").addEventListener("change", (e) => localStorage.setItem("ssshots.lockShape", e.target.checked ? "1" : "0"));
    main.querySelectorAll('input[name="surround"]').forEach((r) => r.addEventListener("change", () => { S.spec.surround = r.value; changed(); }));
    q("#sur-colour").addEventListener("change", (e) => { S.spec.surround_colour = e.target.value; if ((S.spec.surround || "photo") === "photo") S.spec.surround = "colour"; changed(); });
    q("#show-path").addEventListener("change", (e) => { S.showPath = e.target.checked; drawPath(); });
    q("#show-alt").addEventListener("change", (e) => { S.showAlt = e.target.checked; drawOverlays(); });
    q("#aspect").addEventListener("change", (e) => { localStorage.setItem("ssshots.aspect", e.target.value); view(main, S.id); });
    // pace & AI: sliders show their value while dragging, and apply when released
    const setSpec = (k, v, dflt) => { if (v === dflt) delete S.spec[k]; else S.spec[k] = v; changed(); };
    q("#speed").addEventListener("input", (e) => (q("#v-speed").textContent = `${(+e.target.value).toFixed(2)}×`));
    q("#speed").addEventListener("change", (e) => setSpec("speed", +e.target.value, 1));
    q("#dwell").addEventListener("input", (e) => (q("#v-dwell").textContent = `${e.target.value} s`));
    q("#dwell").addEventListener("change", (e) => setSpec("dwell_s", +e.target.value, null));
    q("#ai-n").addEventListener("input", (e) => (q("#v-ai").textContent = e.target.value));
    q("#ai-n").addEventListener("change", (e) => setSpec("ai_frames", +e.target.value, null));
    main.querySelectorAll('input[name="arrive"]').forEach((r) => r.addEventListener("change", () => setSpec("arrive", r.value, "push")));
    main.querySelectorAll('input[name="moves"]').forEach((r) => r.addEventListener("change", () => setSpec("moves", r.value, "swoop")));
    q("#reveal").addEventListener("input", (e) => (q("#v-reveal").textContent = `${e.target.value} s`));
    q("#reveal").addEventListener("change", (e) => setSpec("reveal_s", +e.target.value, null));
    q("#pace-reset").addEventListener("click", () => { for (const k of ["speed", "dwell_s", "arrive", "moves", "reveal_s"]) delete S.spec[k]; changed(); });
    q("#ai-plays").addEventListener("change", (e) => { S.spec.mode = e.target.checked ? "assist" : "manual"; changed(); });
    q("#ai-close").addEventListener("change", (e) => setSpec("ai_close", e.target.checked, false));
    q("#ai-all").addEventListener("change", (e) => { S.spec.mode = e.target.checked ? "auto" : "assist"; changed(); });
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
    setupDirector(q);
    q("#ed-preview").addEventListener("click", guard((e) => run("preview", e.currentTarget)));
    q("#ed-export").addEventListener("click", guard((e) => run("render", e.currentTarget)));

    // frame strip: select, drag to reorder, AI cards
    const strip = q("#fstrip");
    strip.addEventListener("click", (e) => {
      const c = e.target.closest(".fcard"); if (!c) return;
      if (c.dataset.add !== undefined) return setDraw(true);
      if (c.dataset.s !== undefined) {
        const sg = S.sugg.picks[+c.dataset.s];
        if (e.target.dataset.act === "dismiss") dismissSugg(sg); else acceptSugg(sg);
        return;
      }
      const i = +c.dataset.i; select(i); fitToViewfinder(S.spec.frames[i].box);
    });
    let dragFrom = null;
    strip.addEventListener("dragstart", (e) => { dragFrom = +e.target.closest(".fcard[data-i]")?.dataset.i; });
    strip.addEventListener("dragover", (e) => { if (e.target.closest(".fcard[data-i]")) e.preventDefault(); });
    strip.addEventListener("drop", (e) => {
      e.preventDefault();
      const to = +e.target.closest(".fcard[data-i]")?.dataset.i;
      if (Number.isInteger(dragFrom) && Number.isInteger(to) && dragFrom !== to) move(dragFrom, to);
    });

    // side panel: selected frame, AI, photos (delegated: these parts re-render)
    const side = q("#ed-side");
    side.addEventListener("click", guard(async (e) => {
      const act = e.target.dataset.act; if (!act) return;
      const i = S.sel, f = S.spec.frames[i];
      if (act === "up" && i > 0) move(i, i - 1);
      else if (act === "down" && i < S.spec.frames.length - 1) move(i, i + 1);
      else if (act === "del") remove(i);
      else if (act === "fix" && S.checks?.frames?.[i]?.fix_box) { f.box = S.checks.frames[i].fix_box.map(Math.round); f.keep_soft = false; changed(); }
      else if (act === "go") fitToViewfinder(f.box);
      else if (act === "deselect") select(null);
      else if (act === "accept-all") {
        for (const p of S.sugg.picks) S.spec.frames.push({ box: p.box.map(Math.round), label: sgName(p), dwell_s: null, keep_soft: false, arrive: null });
        if (S.spec.mode === "auto") S.spec.mode = "assist";
        changed();
      } else if (act === "undismiss") { S.spec.dismissed = []; changed(); }
      else if (act === "get-ai") {
        e.target.disabled = true; e.target.textContent = "The AI is looking… (about half a minute)";
        const done = await waitJob((await submitJob("suggest", { photos: [S.id.slice(0, 12)], set: { aspect: S.aspect } })).id);
        if (done.status === "done" && S) refresh(false);
      } else if (act === "drop-photo") {
        saveTourSet(tourSet().filter((x) => x !== e.target.dataset.id)); renderPhotos();
      }
    }));
    side.addEventListener("change", (e) => {
      const k = e.target.dataset.k, f = S.spec.frames[S.sel]; if (!k || !f) return;
      if (k === "label") f.label = e.target.value.trim();
      if (k === "dwell") f.dwell_s = e.target.value ? Math.max(0.3, +e.target.value) : null;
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
    root.querySelector("#dwell").value = dwell; root.querySelector("#v-dwell").textContent = `${dwell} s`;
    root.querySelectorAll('input[name="arrive"]').forEach((r) => (r.checked = r.value === (sp.arrive || "push")));
    root.querySelectorAll('input[name="surround"]').forEach((r) => (r.checked = r.value === (sp.surround || "photo")));
    root.querySelector("#sur-colour").value = sp.surround_colour || "#000000";
    root.querySelectorAll('input[name="moves"]').forEach((r) => (r.checked = r.value === (sp.moves || "swoop")));
    root.querySelector("#pace-reset").hidden = !["speed", "dwell_s", "arrive", "moves", "reveal_s"].some((k) => sp[k] != null && sp[k] !== { speed: 1, arrive: "push", moves: "swoop" }[k]);
    const rev = sp.reveal_s ?? tour.reveal_s;
    root.querySelector("#reveal").value = rev; root.querySelector("#v-reveal").textContent = `${rev} s`;
    root.querySelector("#pace-len").textContent = S.path ? `· video ${S.path.duration_s.toFixed(1)} s` : "";
    const asked = sp.ai_frames ?? S.sugg?.asked ?? 0, room = S.sugg?.available ?? 0;
    root.querySelector("#ai-n").max = Math.max(1, room, asked);  // no fixed cap: as many as the photo has room for
    root.querySelector("#ai-n").value = asked; root.querySelector("#v-ai").textContent = asked;
    root.querySelector("#ai-room").textContent = S.sugg?.ai_ready ? `(room for ${room})` : "";
    root.querySelector("#ai-close").checked = !!sp.ai_close;
    root.querySelector("#ai-plays").checked = sp.mode !== "manual"; root.querySelector("#ai-plays").disabled = sp.mode === "auto";
    root.querySelector("#ai-all").checked = sp.mode === "auto";
    root.querySelectorAll('input[name="order"]').forEach((r) => (r.checked = r.value === S.spec.order));
    if (S.sel != null && S.sel >= S.spec.frames.length) S.sel = null;
    renderStrip(); renderSelected(); renderSugg(); renderSaveState(); renderStory();
    document.getElementById("duration").textContent = S.path ? `tour length ${S.path.duration_s.toFixed(1)} s` : S.pathError || "";
    document.getElementById("preview").title = S.path?.reason || "";
  }

  function renderStrip() {
    const el = document.getElementById("fstrip"); if (!el) return;
    const user = S.spec.mode === "auto" ? [] : S.spec.frames;
    const cards = user.map((f, i) => {
      const c = S.checks?.frames?.[i];
      const flag = !c ? "" : c.below_budget ? (f.keep_soft ? `<span class="dot kept" title="Soft, kept anyway">●</span>` : `<span class="dot soft" title="Will look soft">⚠</span>`) : `<span class="dot ok" title="Sharp">●</span>`;
      return `<div class="fcard ${i === S.sel ? "sel" : ""}" data-i="${i}" draggable="true" title="Frame ${i + 1}${f.label ? ": " + esc(f.label) : ""}">
        <img alt="" loading="lazy" draggable="false" src="${thumbUrl(f.box)}"><span class="num">${i + 1}</span>${flag}
        <span class="cap">${esc(f.label || (c ? `${c.zoom}× zoom` : ""))}</span></div>`;
    });
    const plays = S.sugg?.plays !== false;
    const ai = (S.sugg?.picks || []).map((sg, j) => `<div class="fcard ai ${plays ? "" : "idea"} ${sg.source === "director" ? "director" : ""}" data-s="${j}" title="${sg.why ? esc(sg.why) + "\n" : ""}${plays ? "Suggested by the AI and in the video unless you remove it" : "Suggested by the AI; not in the video unless you keep it"}: click to keep it as yours">
        <img alt="" loading="lazy" draggable="false" src="${thumbUrl(sg.box)}"><span class="num">${sg.source === "director" ? "🎬" : "AI"}</span>
        <span class="name" title="${esc(sgName(sg))}">${sgName(sg) ? esc(sgName(sg)) : `<span class="muted">naming…</span>`}</span>
        <span class="cap"><button class="mini" data-act="keep" title="Keep as my frame">✓ keep</button><button class="mini" data-act="dismiss" title="Never suggest this again">✕</button></span></div>`);
    el.innerHTML = [...cards, ...ai, `<div class="fcard add" data-add title="Draw a new frame on the photo (F)"><span class="plus">＋</span><span class="cap">Draw frame</span></div>`].join("");
  }

  function renderSelected() {
    const el = document.getElementById("selected"); if (!el) return;
    const i = S.sel, f = S.spec.frames[i];
    if (f == null) {
      const n = S.spec.frames.length, soft = (S.checks?.frames || []).filter((c, k) => c.below_budget && !S.spec.frames[k]?.keep_soft).length;
      el.innerHTML = `<h2 style="margin-top:0">Frames ${n ? `<span class="muted">(${n} yours)</span>` : ""}</h2>
        <p class="hint" style="margin:0 0 6px">${{
          auto: "The AI is choosing every frame. Draw a frame to choose some yourself.",
          assist: "Your frames always stay; the AI adds more to fill the tour.",
          manual: "Only your frames are used.",
        }[S.spec.mode]} Click a frame in the strip below to change it.</p>
        ${soft ? `<p class="soft-note">⚠ ${soft} frame(s) will look soft: click them to fix.</p>` : ""}
        ${(S.checks?.overlaps || []).map((o) => `<p class="soft-note">Frames ${o.a + 1} and ${o.b + 1} mostly show the same area (${Math.round(100 * Math.max(o.iou, o.inside))}% overlap).</p>`).join("")}`;
      return;
    }
    const c = S.checks?.frames?.[i], budget = S.checks?.budget ?? S.info.tour.min_native_ratio;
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
      <div class="field"><label>Seconds here <input type="number" data-k="dwell" value="${f.dwell_s ?? ""}" placeholder="${S.spec.dwell_s ?? S.info.tour.dwell_s}" step="0.5" min="0.3" style="width:80px"></label></div>
      <div class="field"><label>Here the camera <select data-k="arrive">
        <option value="" ${f.arrive ? "" : "selected"}>${VERB[S.spec.arrive || "push"]} (tour setting)</option>
        ${Object.entries(VERB).map(([v, verb]) => `<option value="${v}" ${f.arrive === v ? "selected" : ""}>${verb}</option>`).join("")}</select></label></div>
      <div class="row"><button class="small" data-act="up" ${i ? "" : "disabled"}>← Earlier</button><button class="small" data-act="down" ${i < S.spec.frames.length - 1 ? "" : "disabled"}>Later →</button>
        <button class="small" data-act="go">Zoom to it</button><span style="flex:1"></span><button class="small danger" data-act="del">Delete</button></div>`;
  }

  function renderSugg() {
    const el = document.getElementById("sugg"); if (!el) return;
    const sg = S.sugg;
    el.innerHTML = !sg ? "" : !sg.ai_ready
      ? `<p class="muted small-note">The AI hasn't looked at this photo yet.</p><button data-act="get-ai">Get AI suggestions</button>`
      : `<p class="muted small-note">${sg.picks.length
            ? `<strong>${sg.picks.length}</strong> suggestion(s), dashed in the strip and on the photo${sg.plays ? " (they play in the video)" : " (only shown: the video uses the frames you keep)"}. ✓ keeps one as yours; ✕ removes it for good.`
            : sg.asked ? "No more suggestions fit: try fewer frames of your own, or bring back removed ones." : "Move the slider to get suggestions."}
          ${sg.asked > sg.picks.length && sg.picks.length ? ` This photo has room for ${sg.available} well-spaced, sharp suggestions.` : ""}</p>
         <div class="row">${sg.picks.length ? `<button class="small" data-act="accept-all">Keep all ${sg.picks.length} as mine</button>` : ""}
         ${S.spec.dismissed.length ? `<button class="link small-note" data-act="undismiss">Bring back ${S.spec.dismissed.length} removed</button>` : ""}</div>`;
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
  async function setupDirector(q) {
    MODELS = await api("/api/director/models");
    const sel = q("#dir-model");
    sel.innerHTML = MODELS.map((m) => `<option value="${esc(m.key)}" ${m.key === dirModel() ? "selected" : ""}>${esc(m.name)} · ~${m.vram_gb} GB GPU${m.default ? " (recommended)" : ""}</option>`).join("");
    const note = () => {
      const m = MODELS.find((x) => x.key === sel.value);
      q("#dir-model-note").innerHTML = `${esc(m.note)}. Larger models take longer but give better results. The first action loads the model
        (about 30 s); later ones reuse it until another AI step needs the GPU.${m.downloaded ? "" : ` <strong>Downloads ${m.download_gb} GB first.</strong>`}`;
    };
    sel.addEventListener("change", () => { localStorage.setItem("ssshots.directorModel", sel.value); note(); });
    note();
    q("#dir-propose").addEventListener("click", guard(() => directorRun("propose")));
    q("#dir-treat").addEventListener("click", guard(() => directorRun("treatment")));
    const closeness = () => { q("#v-close").textContent = `${closeW()} px wide`; };
    q("#treat-close").value = closeW(); closeness();
    q("#treat-close").addEventListener("input", (e) => { localStorage.setItem("ssshots.close", e.target.value); closeness(); });
    q("#treat-close").addEventListener("change", renderStory);
    q("#treat-n").addEventListener("input", (e) => (q("#v-treat").textContent = e.target.value));
    const brief = await api(`/api/${state.slug}/brief`);
    q("#brief-trip").value = brief.brief;
    q("#brief-trip").addEventListener("change", guard(async (e) => {
      const { mtime } = await api(`/api/${state.slug}/brief`);
      const r = await api(`/api/${state.slug}/brief`, { method: "PUT", body: { brief: e.target.value, mtime } });
      if (S) { await save(); S.mtime = (await api(`/api/${state.slug}/brief`)).mtime || r.mtime; toast("Brief saved"); }
    }));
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
    if (action === "propose") params.n = Math.max(5, st.spec.ai_frames ?? 6);
    if (action === "find") {
      params.query = document.getElementById("dir-find").value.trim();
      if (!params.query) return toast("Type what to find, e.g. the boat", true);
    }
    if (action === "treatment") {
      params.brief = [document.getElementById("brief-trip").value, st.spec.brief || ""].map((x) => x.trim()).filter(Boolean).join("\n");
      params.n = +document.getElementById("treat-n").value;
      params.aspect = st.aspect;
      params.again = document.getElementById("treat-again").checked;
      if (document.getElementById("treat-mine").checked) params.frames = st.spec.frames.map((f, i) => ({ box: f.box, name: f.label || "", mine_index: i }));
    }
    const buttons = document.querySelectorAll("#director button");
    buttons.forEach((b) => (b.disabled = true));
    status.className = "small-note saving";
    status.textContent = `${modelName(model)} is starting…`;
    try {
      const job = await directorJob(params, status);
      if (st !== S) { if (action === "treatment" && job.status === "done") saveVersions(st.id, job.summary.versions, model); return; }
      if (job.status !== "done") { status.className = "small-note error"; status.textContent = `The director failed: ${job.error}`; return; }
      const r = job.summary, took = `${r.think_s} s${r.load_s > 1 ? ` + ${r.load_s} s loading` : ""}`;
      status.className = "small-note";
      if (action === "propose") {
        S.spec.director = model;
        if (S.spec.ai_frames == null || S.spec.ai_frames < r.details.length) S.spec.ai_frames = r.details.length;
        changed();
        status.textContent = `${modelName(model)} proposed ${r.details.length} detail(s) in ${took}. They're marked 🎬 in the strip. These names come from a quick look, so check them.`;
      } else if (action === "find") {
        const f = r.found[0];
        if (!f) { status.textContent = `${modelName(model)} didn't find "${params.query}" (${took}).`; return; }
        addFrame({ box: f.box.map(Math.round), label: f.seen || params.query, note: f.agrees === false ? `you asked for "${params.query}"; up close it looks like ${f.seen || "something else"}` : "" });
        fitToViewfinder(f.box);
        status.textContent = f.agrees === false ? `The closest match to "${params.query}" looks like ${f.seen ? `"${f.seen}"` : "something else"} up close: check it.` : `Found "${params.query}" in ${took}: added as frame ${S.spec.frames.length}.`;
      } else {
        saveVersions(S.id, r.versions, model);
        renderStory();
        status.textContent = r.versions.some((v) => v.frames.length)
          ? `${r.versions.length} version(s) from ${r.details.length} verified details, in ${took}.` : "No detail in this photo was clear and rewarding enough. Draw your own frames, or change the brief.";
      }
    } finally {
      buttons.forEach((b) => (b.disabled = false));
    }
  }

  // versions are kept per photo in this browser, so you can come back and compare
  const versionsKey = (id) => `ssshots.versions.${state.slug}.${id}`;
  const saveVersions = (id, versions, model) => localStorage.setItem(versionsKey(id), JSON.stringify({ versions, model, aspect: S?.aspect }));
  const loadVersions = () => { try { return JSON.parse(localStorage.getItem(versionsKey(S.id)) || "null"); } catch { return null; } };

  // the video-shaped frame around a detail (as director.frame_for), at the chosen closeness
  const closeW = () => +(localStorage.getItem("ssshots.close") || 480);
  function versionFrame(f) {
    if (f.mine) return f.box;
    const [x0, y0, x1, y1] = f.box, w = Math.min(Math.max((x1 - x0) * 2, (y1 - y0) * 2 * A(), closeW()), W(), H() * A());
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    return clampBox([cx - w / 2, cy - w / A() / 2, cx + w / 2, cy + w / A() / 2]);
  }
  function applyVersion(v, model) {
    const mine = S.spec.frames;
    S.spec.frames = v.frames.map((f) => (f.mine && mine[f.mine_index]
      ? { ...mine[f.mine_index], note: f.note || mine[f.mine_index].note || "" }
      : { box: versionFrame(f), label: f.name, dwell_s: null, keep_soft: true, arrive: null, note: f.note || "" }));
    Object.assign(S.spec, { mode: "manual", order: "keep", moves: "cut", arrive: "push", reveal_s: 8, story: `${v.title}: ${v.why}`, story_model: model });
    S.sel = null; changed();
    toast(`"${v.title}" applied: press ▶ under the photo to watch it, Undo to go back`);
  }

  function renderStory() {
    const el = document.getElementById("dir-story-box"); if (!el) return;
    const sv = loadVersions(), sp = S.spec;
    el.innerHTML = (sp.story ? `<div class="story"><div class="small-note muted">In use (${esc(modelName(sp.story_model))})</div><p>${esc(sp.story)}</p></div>` : "")
      + (sv?.versions || []).filter((v) => v.frames.length).map((v, k) => `<div class="story"><strong>${esc(v.title)}</strong>
        <div class="small-note muted">${esc(v.why)}</div>
        <ol>${v.frames.map((f) => `<li title="${f.certainty ? `${esc(f.certainty)}; first glance called it “${esc(f.first_name || "")}”` : ""}"><img class="vthumb-s" alt="" loading="lazy" src="${thumbUrl(versionFrame(f))}">
          <strong>${esc(f.name)}</strong>${f.mine ? " (yours)" : ""}${f.note ? ` · ${esc(f.note)}` : ""}</li>`).join("")}<li><em>then the whole photo</em></li></ol>
        <button class="small" data-apply="${k}">Use this version</button></div>`).join("");
    const list = (sv?.versions || []).filter((v) => v.frames.length);
    el.querySelectorAll("[data-apply]").forEach((b) => b.addEventListener("click", () => applyVersion(list[+b.dataset.apply], sv.model)));
  }

  function leave() {
    if (S && (JSON.stringify(S.spec) !== S.saved) && !S.conflict) save(S);  // flush the autosave
    S?.stopPlay?.(); if (S?.viewer) S.viewer.destroy(); S = null;
  }
  document.addEventListener("keydown", keys);  // once per page; ignored unless the editor is open
  return { view, leave };
}
