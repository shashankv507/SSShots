// Tune screen (PLAN_002 UI-3): every setting by pipeline section, live keep/reject effect for quality
// thresholds, sweeps against your labels, and profiles (style files in config/styles/).
export function createTune(h) {
  const { api, esc, toast, guard, submitJob, state } = h;
  const COST = { verdict: ["⚡ instant", "ok"], plan: ["🔁 re-plan", ""], analysis: ["🧠 re-analysis", "running"] };
  let T = null;

  async function view(main, sectionId) {
    if (T && document.getElementById("tune-form")) {  // tab switch: keep unsaved values
      T.section = sectionId || "quality"; renderForm(); renderLive(); if (T.section === "quality") evaluate(); return;
    }
    const [schema, profiles] = await Promise.all([api("/api/tune/schema"), api("/api/tune/profiles")]);
    const active = localStorage.getItem("ssshots.profile") || "";
    T = { schema, profiles, profile: active, values: {}, saved: "{}", section: sectionId || "quality", timers: {}, sweep: null, live: null };
    if (active) {
      try { T.values = (await api(`/api/tune/profiles/${encodeURIComponent(active)}`)).values; }
      catch { localStorage.removeItem("ssshots.profile"); T.profile = ""; }
    }
    T.saved = JSON.stringify(T.values);
    main.innerHTML = `
      <h1>Settings</h1>
      <div class="panel actions" id="prof-bar"></div>
      <div class="tune">
        <nav class="tabs" role="tablist" aria-label="Pipeline section">${schema.sections.map((s) =>
          `<a role="tab" href="#/tune/${esc(s.id)}" aria-selected="${s.id === T.section}">${esc(s.title)}</a>`).join("")}</nav>
        <div class="tune-form" id="tune-form"></div>
        <aside class="tune-live panel" id="tune-live"></aside>
      </div>`;
    renderBar(); renderForm(); renderLive(); if (T.section === "quality") evaluate();
  }

  const fields = () => T.schema.sections.flatMap((s) => s.fields);
  const field = (k) => fields().find((f) => f.key === k);
  const val = (k) => (k in T.values ? T.values[k] : field(k).default);
  const dirty = () => JSON.stringify(T.values) !== T.saved;
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  // ---------- profile bar ----------------------------------------------------------------------------
  function renderBar() {
    const n = Object.keys(T.values).length;
    document.getElementById("prof-bar").innerHTML = `
      <label>Profile <select id="prof"><option value="">(defaults)</option>${T.profiles.map((p) =>
        `<option value="${esc(p.name)}" ${p.name === T.profile ? "selected" : ""}>${esc(p.name)} (${p.changes})</option>`).join("")}</select></label>
      <button id="save" ${T.profile ? "" : "disabled"}>Save</button><button id="save-as">Save as…</button>
      <button id="del" ${T.profile ? "" : "disabled"}>Delete</button><button id="reset-all" ${n ? "" : "disabled"}>Reset all</button>
      <span class="muted">${n} setting(s) differ from the defaults${dirty() ? " · <strong>● unsaved</strong>" : ""}</span>
      <span class="muted" style="margin-left:auto">${T.profile && !dirty() ? `Jobs use profile <strong>${esc(T.profile)}</strong>` :
        n ? "Jobs started below use these settings" : "Jobs use the defaults"}</span>`;
    const q = (id) => document.getElementById(id);
    q("prof").addEventListener("change", guard(async (e) => {
      if (dirty() && !confirm("Discard unsaved setting changes?")) { e.target.value = T.profile; return; }
      T.profile = e.target.value;
      if (T.profile) localStorage.setItem("ssshots.profile", T.profile); else localStorage.removeItem("ssshots.profile");
      T.values = T.profile ? (await api(`/api/tune/profiles/${encodeURIComponent(T.profile)}`)).values : {};
      T.saved = JSON.stringify(T.values); changed(true);
    }));
    q("save").addEventListener("click", guard(() => saveAs(T.profile)));
    q("save-as").addEventListener("click", guard(async () => {
      const name = prompt("Profile name (letters, digits, - and _):", T.profile || "my-style");
      if (name) await saveAs(name.trim());
    }));
    q("del").addEventListener("click", guard(async () => {
      if (!confirm(`Delete profile "${T.profile}"? (config/styles/${T.profile}.yaml)`)) return;
      await api(`/api/tune/profiles/${encodeURIComponent(T.profile)}`, { method: "DELETE" });
      localStorage.removeItem("ssshots.profile"); T.profile = ""; T.values = {}; T.saved = "{}";
      T.profiles = await api("/api/tune/profiles"); changed(true); toast("Profile deleted");
    }));
    q("reset-all").addEventListener("click", () => { T.values = {}; changed(true); });
  }

  async function saveAs(name) {
    const r = await api(`/api/tune/profiles/${encodeURIComponent(name)}`, { method: "PUT", body: { values: T.values } });
    T.profile = r.name; localStorage.setItem("ssshots.profile", r.name);
    T.profiles = await api("/api/tune/profiles");
    T.values = (await api(`/api/tune/profiles/${encodeURIComponent(r.name)}`)).values;
    T.saved = JSON.stringify(T.values); renderBar(); renderForm();
    toast(`Saved ${r.path} (${r.changes} change(s)). Jobs now use it.`);
  }

  // ---------- form -------------------------------------------------------------------------------------
  function control(f) {
    const v = val(f.key), id = `f-${f.key.replace(/\./g, "_")}`;
    if (f.kind === "enum") return `<select id="${id}" data-k="${esc(f.key)}">${f.options.map((o) => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
    if (f.kind === "bool") return `<input type="checkbox" id="${id}" data-k="${esc(f.key)}" ${v ? "checked" : ""}>`;
    if ((f.kind === "int" || f.kind === "float") && f.lo != null) {
      return `<div class="slider"><input type="range" data-k="${esc(f.key)}" min="${f.lo}" max="${f.hi}" step="${f.step}" value="${v}" aria-label="${esc(f.key)}">
        <input type="number" id="${id}" data-k="${esc(f.key)}" step="${f.step}" value="${v}"></div>`;
    }
    if (f.key === "music") {
      return `<select id="${id}" data-k="music" data-music><option value="">(no music)</option></select>`;
    }
    const text = f.kind === "list" ? (v || []).join(", ") : f.kind === "dict" ? JSON.stringify(v) : (v ?? "");
    return `<input type="text" id="${id}" data-k="${esc(f.key)}" value="${esc(text)}" ${f.kind === "dict" ? 'class="mono"' : ""}>`;
  }

  function renderForm() {
    const sec = T.schema.sections.find((s) => s.id === T.section) || T.schema.sections[0];
    document.querySelectorAll(".tabs a").forEach((a) => a.setAttribute("aria-selected", a.getAttribute("href").endsWith("/" + sec.id)));
    const el = document.getElementById("tune-form");
    el.innerHTML = sec.fields.map((f) => {
      const [label, cls] = COST[f.cost];
      const isChanged = f.key in T.values;
      return `<div class="setting ${isChanged ? "changed" : ""}" data-row="${esc(f.key)}">
        <div class="setting-head"><label for="f-${esc(f.key.replace(/\./g, "_"))}"><code>${esc(f.key.split(".").pop())}</code></label>
          <span class="badge ${cls}" title="What changing this re-runs">${label}</span>
          ${isChanged ? `<button class="mini" data-reset="${esc(f.key)}" title="Back to default (${esc(JSON.stringify(f.default))})">reset</button>` : ""}
          <span class="muted small-note" style="margin-left:auto">default ${esc(JSON.stringify(f.default))}</span></div>
        ${control(f)}
        <p class="small-note">${esc(f.desc).replace(/`([^`]+)`/g, "<code>$1</code>")}</p>
        ${f.when ? `<p class="small-note muted">When to change: ${esc(f.when)}</p>` : ""}</div>`;
    }).join("");
    el.querySelectorAll("[data-k]").forEach((inp) => inp.addEventListener(inp.type === "range" ? "input" : "change", () => onInput(inp)));
    el.querySelectorAll("[data-reset]").forEach((b) => b.addEventListener("click", () => { delete T.values[b.dataset.reset]; changed(true); }));
    const music = el.querySelector("[data-music]");
    if (music) api("/api/music").then((list) => {
      const cur = val("music") || "";
      music.innerHTML = `<option value="">(no music)</option>` + list.map((m) => `<option value="${esc(m.path)}" ${m.path === cur ? "selected" : ""}>${esc(m.name)}</option>`).join("")
        + (cur && !list.some((m) => m.path === cur) ? `<option selected value="${esc(cur)}">${esc(cur)}</option>` : "");
    });
  }

  function parse(f, inp) {
    if (f.kind === "bool") return inp.checked;
    if (f.kind === "int") return Math.round(+inp.value);
    if (f.kind === "float") return +inp.value;
    if (f.kind === "list") return inp.value.split(",").map((s) => s.trim()).filter(Boolean);
    if (f.kind === "dict") return JSON.parse(inp.value);
    if (f.key === "music" || f.key === "trip_timezone") return inp.value.trim() || null;
    return inp.value;
  }

  function onInput(inp) {
    const f = field(inp.dataset.k);
    let v;
    try { v = parse(f, inp); } catch { return toast(`${f.key}: not valid JSON`, true); }
    const row = inp.closest(".setting");
    row.querySelectorAll(`[data-k="${f.key}"]`).forEach((o) => { if (o !== inp && o.type !== "checkbox") o.value = inp.value; });
    if (same(v, f.default)) delete T.values[f.key]; else T.values[f.key] = v;
    row.classList.toggle("changed", f.key in T.values);
    changed(inp.type !== "range");
  }

  function changed(rerenderForm) {
    renderBar();
    if (rerenderForm) renderForm();
    clearTimeout(T.timers.v);
    T.timers.v = setTimeout(guard(async () => {
      try { await api("/api/tune/validate", { method: "POST", body: { values: T.values } }); T.error = null; }
      catch (e) { T.error = e.message; }
      if (T.section === "quality") evaluate(); else renderLive();
    }), 250);
  }

  // ---------- live panel -------------------------------------------------------------------------------
  async function evaluate() {
    if (!state.slug) return renderLive();
    const n = ++T.evalN || (T.evalN = 1);
    try {
      const r = await api(`/api/${state.slug}/tune/evaluate`, { method: "POST", body: { values: T.values } });
      if (n === T.evalN) { T.live = r; T.error = null; renderLive(); }
    } catch (e) { T.error = e.message; renderLive(); }
  }

  function renderLive() {
    const el = document.getElementById("tune-live"); if (!el) return;
    const sec = T.section, L = T.live;
    const err = T.error ? `<p class="badge failed" role="alert">${esc(T.error)}</p>` : "";
    const apply = `<h2>Apply</h2><div class="row">
      ${sec === "quality" ? `<button id="ap-analyze" class="primary">Re-score with these settings</button>` : ""}
      <button id="ap-tour">Plan tour</button><button id="ap-mont">Plan montage</button></div>
      <p class="small-note muted">Runs as a job on <strong>${esc(state.slug || "–")}</strong> with ${T.profile && !dirty() ? `profile ${esc(T.profile)}` : "the settings shown"}.</p>`;
    if (sec !== "quality") {
      el.innerHTML = `${err}<h2>Effect</h2><p class="small-note">These settings take effect on the next plan (🔁); settings marked 🧠 also recompute some cached analysis once.
        Plan from here, then compare in <a href="#/outputs">Outputs</a>.</p>${apply}`;
      return bindApply(el);
    }
    const k = L ? `<div class="stats"><div class="stat"><b style="color:var(--keep)">${L.kept}</b><span>kept of ${L.total}</span></div>
        <div class="stat"><b>${L.by_kind.image.kept}/${L.by_kind.image.total}</b><span>photos</span></div>
        <div class="stat"><b>${L.by_kind.video.kept}/${L.by_kind.video.total}</b><span>videos</span></div>
        ${L.labels ? `<div class="stat"><b style="color:${L.labels.agreement >= 0.9 ? "var(--keep)" : "var(--reject)"}">${(100 * L.labels.agreement).toFixed(0)}%</b><span>agree with your labels</span></div>` : ""}</div>
        <p class="small-note">${Object.entries(L.rejected).map(([r, n]) => `${esc(r)} ${n}`).join(" · ") || "nothing rejected"}</p>
        <h2>Changes vs the current index (${L.flips.length})</h2>
        <ul class="flips">${L.flips.slice(0, 40).map((f) => `<li><a href="#/media/${esc(f.id)}">${esc(f.path)}</a>
          <span class="badge ${f.before}">${f.before}</span>→<span class="badge ${f.after}">${f.after}</span> <span class="muted">${esc((f.reasons || []).join(", "))}</span></li>`).join("")
          || `<li class="muted">No file changes verdict.</li>`}</ul>
        ${L.labels && L.labels.disagreements.length ? `<details><summary>${L.labels.disagreements.length} disagreement(s) with your labels</summary>
          <ul class="flips">${L.labels.disagreements.map(([p, want, got]) => `<li>${esc(p)}: you ${esc(want)}, pipeline ${esc(got)}</li>`).join("")}</ul></details>` : ""}`
      : `<p class="muted">Scoring…</p>`;
    const nums = T.schema.sections[0].fields.filter((f) => (f.kind === "float" || f.kind === "int") && f.lo != null);
    el.innerHTML = `${err}<h2>Effect (live, ${esc(state.slug || "no input")})</h2>${k}
      <h2>Sweep</h2><div class="row"><select id="sw-key">${nums.map((f) => `<option ${f.key === (T.sweep?.key || "quality.jitter_max") ? "selected" : ""}>${esc(f.key)}</option>`).join("")}</select>
        <button id="sw-run">Sweep</button></div><div id="sw-chart"></div>${apply}`;
    el.querySelector("#sw-run").addEventListener("click", guard(runSweep));
    if (T.sweep) drawSweep();
    bindApply(el);
  }

  function bindApply(el) {
    const params = () => (T.profile && !dirty() ? { style: `config/styles/${T.profile}.yaml` } : { set: T.values });
    el.querySelector("#ap-analyze")?.addEventListener("click", guard(() => submitJob("analyze", params())));
    el.querySelector("#ap-tour")?.addEventListener("click", guard(() => submitJob("plan", { ...params(), stream: "detail_tour" })));
    el.querySelector("#ap-mont")?.addEventListener("click", guard(() => submitJob("plan", { ...params(), stream: "smart_montage" })));
  }

  async function runSweep() {
    const key = document.getElementById("sw-key").value, f = field(key);
    document.getElementById("sw-chart").innerHTML = `<p class="muted">Sweeping ${esc(key)}…</p>`;
    const r = await api(`/api/${state.slug}/tune/sweep`, { method: "POST", body: { values: T.values, key, lo: f.lo, hi: f.hi, steps: 13 } });
    T.sweep = r; drawSweep();
  }

  function drawSweep() {
    const { key, points } = T.sweep, el = document.getElementById("sw-chart"); if (!el) return;
    const W = 340, H = 150, P = 34, xs = points.map((p) => p.value), x0 = Math.min(...xs), x1 = Math.max(...xs);
    const total = T.live?.total || Math.max(...points.map((p) => p.kept)) || 1;
    const hasLab = points.some((p) => p.agreement != null), cur = val(key);
    const kept = (p) => p.kept / total, agree = (p) => p.agreement;
    // zoom the y axis to the data: the differences that matter are usually a few percent
    const ys = points.flatMap((p) => (hasLab ? [kept(p), agree(p)] : [kept(p)]));
    const lo = Math.max(0, Math.min(...ys) - 0.03), hi = Math.min(1, Math.max(...ys) + 0.03);
    const X = (v) => P + ((v - x0) / Math.max(1e-9, x1 - x0)) * (W - P - 8);
    const Y = (r) => H - 18 - ((r - lo) / Math.max(1e-9, hi - lo)) * (H - 26);
    const line = (get, color) => `<path d="${points.map((p, i) => `${i ? "L" : "M"}${X(p.value).toFixed(1)},${Y(get(p)).toFixed(1)}`).join("")}" fill="none" stroke="${color}" stroke-width="2"/>`;
    const dots = (get, color) => points.map((p) => `<circle cx="${X(p.value)}" cy="${Y(get(p))}" r="5" fill="var(--panel)" stroke="${color}" data-v="${p.value}" style="cursor:pointer"><title>${esc(key)} = ${p.value}: kept ${p.kept}/${total}${p.agreement != null ? `, agreement ${(100 * p.agreement).toFixed(0)}%` : ""}</title></circle>`).join("");
    el.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Sweep of ${esc(key)}">
      <line x1="${X(cur)}" x2="${X(cur)}" y1="4" y2="${H - 18}" stroke="var(--muted)" stroke-dasharray="3 3"/>
      <text x="2" y="${Y(hi) + 4}">${Math.round(100 * hi)}%</text><text x="2" y="${Y(lo)}">${Math.round(100 * lo)}%</text>
      ${line(kept, "var(--keep)")}${hasLab ? line(agree, "var(--accent)") : ""}
      ${hasLab ? dots(agree, "var(--accent)") : dots(kept, "var(--keep)")}
      <text x="${P}" y="${H - 4}">${x0}</text><text x="${W - 8}" y="${H - 4}" text-anchor="end">${x1}</text></svg>
      <p class="small-note"><span style="color:var(--keep)">■</span> share kept${hasLab ? ` · <span style="color:var(--accent)">■</span> agreement with your labels` : ""}
        · dashed: current value · click a point to use it</p>`;
    el.querySelectorAll("circle[data-v]").forEach((c) => c.addEventListener("click", () => {
      const v = +c.dataset.v; if (same(v, field(key).default)) delete T.values[key]; else T.values[key] = v; changed(true);
    }));
  }

  return { view, leave: () => { T = null; } };
}
