// Timeline (PLAN_002 UI-4): the montage's picture and sound lanes over the render, with pin/ban/reorder,
// and side-by-side render comparison. Edits go to overrides.yaml and take effect on the next plan.
export function createTimeline(h) {
  const { api, esc, toast, guard, submitJob, waitJob, state } = h;
  const STREAMS = { smart_montage: "Smart Montage", detail_tour: "Detail Tour" };
  let V = null;

  const hue = (m) => (m * 67) % 360;
  const secs = (f) => f / V.t.fps;

  async function view(main, stream = "smart_montage") {
    const [t, renders] = await Promise.all([
      api(`/api/${state.slug}/timeline/${stream}`).catch((e) => ({ error: e.message })),
      api(`/api/${state.slug}/renders/${stream}`),
    ]);
    V = { stream, t, renders, pps: +(localStorage.getItem("ssshots.pps") || 40), sel: null, pending: false };
    if (t.error) {
      main.innerHTML = `<h1>Montage</h1><div class="next-step"><p><strong>No montage yet.</strong> Make one from the Library: SSShots picks the best moments of the trip and cuts them to music.</p><a class="button primary cta" href="#/media">Go to Library</a></div>`;
      return bindStream(main);
    }
    const cur = renders.filter((r) => r.where === "current").sort((a, b) => b.rendered.localeCompare(a.rendered))[0];
    const stale = cur && new Date(cur.rendered).getTime() / 1000 < t.plan_mtime;
    main.innerHTML = `
      <div class="page-head"><h1>${stream === "smart_montage" ? "Montage" : "Detail tour timeline"}</h1>${streamPick(stream)}<span style="flex:1"></span>
        <a class="link" href="#/compare/${stream}">Compare with earlier versions</a>
        <a class="button" href="#/outputs">Export…</a></div>
      <div class="tl-top">
        <div>${cur ? `<video class="player" id="tl-video" controls preload="metadata" src="/api/${state.slug}/file?path=${encodeURIComponent(cur.file)}#t=0.1"></video>
          <p class="small-note muted">Playing ${esc(cur.name)}.mp4, rendered ${esc(cur.rendered.replace("T", " "))}.
          ${stale ? `<span class="badge running">The plan changed after this render: positions may not match.</span>` : ""}</p>`
          : `<div class="next-step"><p>No video yet. Make a preview to watch the plan below.</p></div>`}</div>
        <aside class="panel" id="tl-detail"><p class="muted">Click a shot to see why it's there and jump to it. You can always include it, or exclude the file.
          Drag shots to reorder them.</p></aside>
      </div>
      <div class="tl-bar panel">
        <label class="row" style="gap:6px">zoom <input type="range" id="tl-zoom" min="10" max="160" value="${V.pps}"></label>
        <span class="muted small-note">${t.items.length} shots · ${secs(t.duration_f).toFixed(1)} s · ${t.audio.length} sound items${t.beats.length ? ` · ${t.beats.length} beats` : ""}</span>
        <span id="tl-pending" class="badge running" hidden>Changes made: update the preview to see them</span>
        <span style="margin-left:auto" class="row">
          ${t.order.length ? `<button id="tl-unorder" class="link" title="Back to the order things happened">Reset order</button>` : ""}
          <span class="muted small-note" title="Re-plan uses the settings the current plan was made with">${esc(planSettingsText(t.plan_settings))}</span>
          <button id="tl-plan" class="link" title="Rebuild the plan only (fast), without making a new video">Update plan only</button><button id="tl-prev" class="primary cta">▶ Update preview</button></span>
      </div>
      <div class="timeline" id="tl"></div>`;
    bindStream(main); draw(); bind(main);
  }

  function planSettingsText(ps) {
    const parts = Object.entries(ps.set).map(([k, v]) => `${k}=${String(v).split("/").pop()}`);
    if (ps.style) parts.unshift(`style ${ps.style.split(/[\/]/).pop()}`);
    return parts.length ? `with ${parts.join(", ")}` : "with defaults";
  }

  function streamPick(stream) {
    return `<select id="tl-stream" aria-label="Stream">${Object.entries(STREAMS).map(([k, v]) => `<option value="${k}" ${k === stream ? "selected" : ""}>${v}</option>`).join("")}</select>`;
  }
  function bindStream(main) { main.querySelector("#tl-stream")?.addEventListener("change", (e) => (location.hash = `#/timeline/${e.target.value}`)); }

  // ---------- drawing ----------------------------------------------------------------------------------------------
  function draw() {
    const { t } = V, pps = V.pps, W = Math.ceil(secs(t.duration_f) * pps) + 40, X = (f) => secs(f) * pps;
    const ruler = [];
    const step = pps >= 60 ? 1 : pps >= 25 ? 2 : 5;
    for (let s = 0; s <= secs(t.duration_f); s += step) ruler.push(`<span class="tick" style="left:${s * pps}px">${s}s</span>`);
    const beats = t.beats.map((b) => `<i class="beat" style="left:${b * pps}px"></i>`).join("");
    const video = t.items.map((it, i) => {
      const xf = it.transition_in.kind === "xfade" ? X(it.transition_in.dur_f) : 0;
      return `<div class="clip ${it.kind} ${V.sel === i ? "sel" : ""} ${it.banned ? "banned" : ""}" draggable="true" data-i="${i}"
        style="left:${X(it.start_f)}px;width:${Math.max(6, X(it.dur_f) - 1)}px;--m:${hue(it.moment)};--xf:${xf}px"
        title="${esc(it.path)} · moment ${it.moment}${xf ? " · dissolve in" : ""}">
        <span class="thumb" style="background-image:url('/api/${state.slug}/thumb/${esc(it.src)}')"></span>
        <span class="lbl">${it.pinned ? "📌 " : ""}${esc(it.path.split(/[\\/]/).pop())}</span>${it.stabilize ? `<span class="ico" title="stabilised">≋</span>` : ""}</div>`;
    }).join("");
    const sync = t.audio.filter((a) => a.role === "sync").map((a) => {
      const kind = a.reason.includes("speech") ? "speech" : a.gain_db < 0 ? "dull" : "live";
      return `<div class="snd ${kind}" style="left:${X(a.start_f)}px;width:${Math.max(4, X(a.dur_f) - 1)}px" title="${esc(a.reason)} (${a.gain_db} dB)">
        <span class="lbl">${kind === "speech" ? "🗣" : kind === "dull" ? "~" : "♪"} ${esc(a.reason.replace("clip sound", "").replace(/[()]/g, "").trim())}</span></div>`;
    }).join("");
    const music = t.audio.find((a) => a.role === "music");
    let env = "";
    if (music) {
      const pts = (music.gain_env.length ? music.gain_env : [[0, 0], [t.duration_f, 0]])
        .map(([f, db]) => `${X(f).toFixed(1)},${(4 + (-db / 30) * 40).toFixed(1)}`).join(" ");
      env = `<div class="snd music" style="left:0;width:${X(music.dur_f)}px" title="${esc(music.reason)}"><span class="lbl">♫ music</span>
        <svg class="env" width="${X(music.dur_f)}" height="48"><polyline points="${pts}" fill="none" stroke="var(--accent)" stroke-width="2"/></svg></div>`;
    }
    document.getElementById("tl").innerHTML = `<div class="tl-inner" style="width:${W}px">
      <div class="lane ruler">${ruler.join("")}${beats}</div>
      <div class="lane vlane" aria-label="Picture">${video}</div>
      <div class="lane alane" aria-label="Clip sound">${sync || `<span class="muted small-note">no clip sound</span>`}</div>
      <div class="lane mlane" aria-label="Music">${env || `<span class="muted small-note">no music</span>`}</div>
      <i class="playhead" id="tl-head"></i></div>`;
  }

  // ---------- interaction ----------------------------------------------------------------------------------------------
  function bind(main) {
    const tl = main.querySelector("#tl"), video = main.querySelector("#tl-video");
    main.querySelector("#tl-zoom").addEventListener("input", (e) => { V.pps = +e.target.value; localStorage.setItem("ssshots.pps", V.pps); draw(); });
    tl.addEventListener("click", (e) => {
      const c = e.target.closest(".clip");
      if (c) return select(+c.dataset.i, true);
      const r = tl.querySelector(".tl-inner").getBoundingClientRect();  // click on empty lanes: seek there
      if (video) video.currentTime = Math.max(0, (e.clientX - r.left) / V.pps);
    });
    let from = null;
    tl.addEventListener("dragstart", (e) => { from = +e.target.closest(".clip")?.dataset.i; e.dataTransfer.effectAllowed = "move"; });
    tl.addEventListener("dragover", (e) => { if (e.target.closest(".clip")) e.preventDefault(); });
    tl.addEventListener("drop", guard(async (e) => {
      e.preventDefault();
      const to = +e.target.closest(".clip")?.dataset.i;
      if (!Number.isInteger(from) || !Number.isInteger(to) || from === to) return;
      const seq = V.t.items.map((it) => it.src);
      const [moved] = seq.splice(from, 1); seq.splice(to, 0, moved);
      const order = [...new Set(seq.map((s) => s.slice(0, 12)))];
      await api(`/api/${state.slug}/overrides/order`, { method: "POST", body: { order, mtime: V.t.overrides_mtime } })
        .then((r) => (V.t.overrides_mtime = r.mtime));
      const [it] = V.t.items.splice(from, 1); V.t.items.splice(to, 0, it);
      let f = 0; V.t.items.forEach((x) => { x.start_f = f; f += x.dur_f; });  // provisional layout until re-planned
      pending(); draw(); toast("New order saved: update the preview to see it");
    }));
    if (video) video.addEventListener("timeupdate", () => {
      const head = document.getElementById("tl-head"); if (head) head.style.left = `${video.currentTime * V.pps}px`;
    });
    main.querySelector("#tl-unorder")?.addEventListener("click", guard(async () => {
      const r = await api(`/api/${state.slug}/overrides/order`, { method: "POST", body: { order: [], mtime: V.t.overrides_mtime } });
      V.t.overrides_mtime = r.mtime; pending(); toast("Order reset: update the preview to see it");
    }));
    const replan = async (preview) => {
      const b = main.querySelector(preview ? "#tl-prev" : "#tl-plan");
      main.querySelectorAll("#tl-prev, #tl-plan").forEach((x) => (x.disabled = true));
      b.setAttribute("aria-busy", "true"); b.textContent = preview ? "Updating preview… (about a minute)" : "Updating plan…";
      try { await replanJobs(preview); } finally {
        if (b.isConnected) { main.querySelectorAll("#tl-prev, #tl-plan").forEach((x) => (x.disabled = false)); b.removeAttribute("aria-busy");
          b.textContent = preview ? "▶ Update preview" : "Update plan only"; }
      }
    };
    const replanJobs = async (preview) => {
      // re-plan with the settings this plan was made with (music, length, profile...), plus the new overrides
      const ps = V.t.plan_settings, params = { stream: V.stream, set: ps.set };
      if (ps.style) params.style = ps.style;
      if (ps.photos.length) params.photos = ps.photos;
      const j = await waitJob((await submitJob("plan", params, { profile: false })).id);
      if (j.status !== "done") return;
      if (preview) await waitJob((await submitJob("preview", { stream: V.stream })).id);
      view(main, V.stream);
    };
    main.querySelector("#tl-plan").addEventListener("click", guard(() => replan(false)));
    main.querySelector("#tl-prev").addEventListener("click", guard(() => replan(true)));
  }

  function pending() { V.pending = true; document.getElementById("tl-pending").hidden = false; }

  function select(i, seek) {
    V.sel = i; draw();
    const it = V.t.items[i], video = document.getElementById("tl-video");
    if (seek && video) video.currentTime = secs(it.start_f + (it.transition_in.dur_f || 0)) + 0.05;
    const s = it.scores || {}, id12 = it.src.slice(0, 12);
    const range = it.kind === "clip" ? `${it.src_in_s.toFixed(1)}–${(it.src_in_s + secs(it.dur_f)).toFixed(1)} s of the source` : "photo";
    document.getElementById("tl-detail").innerHTML = `
      <h2 style="margin-top:0">${esc(it.id)} · ${esc(it.path)}</h2>
      <p class="small-note">${esc(it.reason)}</p>
      <dl class="kv"><dt>timeline</dt><dd>${secs(it.start_f).toFixed(2)}–${secs(it.start_f + it.dur_f).toFixed(2)} s</dd>
        <dt>source</dt><dd>${esc(range)}</dd><dt>moment</dt><dd>${it.moment}</dd>
        <dt>framing</dt><dd>${esc(it.framing)}${it.stabilize ? " · stabilised" : ""}</dd>
        ${Object.entries(s).filter(([k]) => k !== "moment").map(([k, v]) => `<dt>${esc(k)}</dt><dd class="mono">${typeof v === "number" ? +v.toFixed(3) : esc(v)}</dd>`).join("")}</dl>
      <div class="row" style="margin-top:10px">
        <button id="d-pin" class="toggle" aria-pressed="${it.pinned}" title="${it.kind === "clip" ? "Always include this part of the clip" : "Always include this photo"}">${it.pinned ? "✓ Always included" : "Always include"}</button>
        <button id="d-ban" class="danger" aria-pressed="${it.banned}" title="Never use this file in any video">${it.banned ? "✕ Excluded" : "Exclude file"}</button>
        <a class="link" href="#/media/${esc(it.src)}">Open in Library</a>
        ${it.kind === "photo" ? `<a class="link" href="#/tour/${esc(it.src)}">Detail tour</a>` : ""}</div>
      <p class="small-note muted">Saved to overrides.yaml; shows up when you update the preview.</p>`;
    const toggle = (key, value, on) => guard(async () => {
      // turning off removes every rule that matches this file (a pin may carry a time range, a ban may be a pattern)
      const rules = on ? [value] : (key === "pin" ? it.pin_rules : it.ban_rules);
      for (const rule of rules) {
        const { mtime } = await api(`/api/${state.slug}/overrides`);
        await api(`/api/${state.slug}/overrides/${key}`, { method: "POST", body: { value: rule, present: on, mtime } });
      }
      if (key === "pin") { it.pinned = on; it.pin_rules = on ? [value] : []; } else { it.banned = on; it.ban_rules = on ? [value] : []; }
      V.t.overrides_mtime = (await api(`/api/${state.slug}/overrides`)).mtime;
      pending(); select(i, false);
      toast(`${key === "pin" ? (on ? "Always included" : "No longer always included") : on ? "Excluded" : "No longer excluded"}: update the preview to see it`);
    });
    const pinValue = it.kind === "clip" ? `${id12}@${it.src_in_s.toFixed(1)}-${(it.src_in_s + secs(it.dur_f)).toFixed(1)}` : id12;
    document.getElementById("d-pin").addEventListener("click", toggle("pin", pinValue, !it.pinned));
    document.getElementById("d-ban").addEventListener("click", toggle("ban", id12, !it.banned));
  }

  // ---------- compare -------------------------------------------------------------------------------------------------
  async function compare(main, stream = "smart_montage") {
    const renders = await api(`/api/${state.slug}/renders/${stream}`);
    const label = (r) => `${r.name} · ${r.rendered.replace("T", " ")}${r.where === "current" ? " (current)" : ""}`;
    main.innerHTML = `<div class="row"><h1 style="margin:0">Compare renders</h1>${streamPick(stream).replace('id="tl-stream"', 'id="cmp-stream"')}
        <a class="button" href="#/timeline/${stream}" style="margin-left:auto">Timeline</a></div>
      ${renders.length < 2 ? `<div class="empty">Need at least two renders. Each new render keeps the previous ${3} per name in history/.</div>` : `
      <div class="cmp">${["a", "b"].map((s, k) => `<div class="panel"><select id="sel-${s}">${renders.map((r, i) => `<option value="${i}" ${i === k ? "selected" : ""}>${esc(label(r))}</option>`).join("")}</select>
        <video class="player" id="v-${s}" preload="metadata" muted="${s === "b"}"></video><div id="sum-${s}" class="small-note"></div></div>`).join("")}</div>
      <div class="panel row"><button id="cmp-play" class="primary">▶ Play both</button><button id="cmp-pause">❚❚ Pause</button>
        <input type="range" id="cmp-seek" min="0" max="1000" value="0" style="flex:1" aria-label="Seek both">
        <label class="row" style="gap:6px"><input type="checkbox" id="cmp-sound-b"> sound from B</label></div>
      <div class="panel"><h2 style="margin-top:0">What changed</h2><div id="cmp-diff" class="small-note"></div></div>`}`;
    main.querySelector("#cmp-stream")?.addEventListener("change", (e) => (location.hash = `#/compare/${e.target.value}`));
    if (renders.length < 2) return;
    const va = main.querySelector("#v-a"), vb = main.querySelector("#v-b");
    const load = guard(async () => {
      const ra = renders[+main.querySelector("#sel-a").value], rb = renders[+main.querySelector("#sel-b").value];
      va.src = `/api/${state.slug}/file?path=${encodeURIComponent(ra.file)}#t=0.1`;
      vb.src = `/api/${state.slug}/file?path=${encodeURIComponent(rb.file)}#t=0.1`;
      const sum = (r) => r.summary ? `${r.summary.shots} shots · ${r.summary.sound} sound items · ${r.summary.seconds} s · ${esc(r.summary.size)}` : "no plan snapshot (rendered before snapshots existed)";
      main.querySelector("#sum-a").innerHTML = sum(ra); main.querySelector("#sum-b").innerHTML = sum(rb);
      main.querySelector("#cmp-diff").innerHTML = await diff(ra, rb);
    });
    main.querySelectorAll("#sel-a, #sel-b").forEach((s) => s.addEventListener("change", load));
    main.querySelector("#cmp-play").addEventListener("click", () => { vb.currentTime = va.currentTime; va.play(); vb.play(); });
    main.querySelector("#cmp-pause").addEventListener("click", () => { va.pause(); vb.pause(); });
    main.querySelector("#cmp-seek").addEventListener("input", (e) => {
      const f = +e.target.value / 1000; va.currentTime = f * (va.duration || 0); vb.currentTime = f * (vb.duration || 0);
    });
    main.querySelector("#cmp-sound-b").addEventListener("change", (e) => { va.muted = e.target.checked; vb.muted = !e.target.checked; });
    va.addEventListener("timeupdate", () => { if (!va.paused && Math.abs(vb.currentTime - va.currentTime) > 0.25) vb.currentTime = va.currentTime; });
    load();
  }

  async function diff(ra, rb) {
    if (!ra.plan || !rb.plan) return "Plan snapshots are needed for a shot-by-shot comparison (renders from now on have them).";
    const [pa, pb] = await Promise.all([ra.plan, rb.plan].map((p) => api(`/api/${state.slug}/file?path=${encodeURIComponent(p)}`)));
    const key = (i) => `${i.src}@${i.kind === "clip" ? i.src_in_s.toFixed(0) : "photo"}`;
    const ka = new Map(pa.video_track.map((i) => [key(i), i])), kb = new Map(pb.video_track.map((i) => [key(i), i]));
    const onlyA = [...ka.keys()].filter((k) => !kb.has(k)), onlyB = [...kb.keys()].filter((k) => !ka.has(k));
    const name = (i) => esc((i.reason.match(/(?:photo|clip) ([^·]+?)(?: \d|\s·)/) || [, i.src.slice(0, 8)])[1]);
    const moved = [...ka.keys()].filter((k) => kb.has(k) && pa.video_track.indexOf(ka.get(k)) !== pb.video_track.indexOf(kb.get(k))).length;
    return `<p>A: ${pa.video_track.length} shots · B: ${pb.video_track.length} shots · ${moved} shot(s) in a different position.</p>
      <p><strong>Only in A:</strong> ${onlyA.map((k) => name(ka.get(k))).join(", ") || "none"}</p>
      <p><strong>Only in B:</strong> ${onlyB.map((k) => name(kb.get(k))).join(", ") || "none"}</p>`;
  }

  return { view, compare, leave: () => { V = null; } };
}
