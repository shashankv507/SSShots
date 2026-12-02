// Photos and videos sent from the phone to the laptop (PLAN_003 R4). One file at a time, in 8 MB pieces; a dropped
// connection carries on by itself, and choosing the same files again after leaving the page continues where it stopped
// (the laptop keeps what it already has). The screen stays on while sending (Android stops a page in the background).

const MIME_EXT = { "image/jpeg": ".jpg", "image/png": ".png", "image/heic": ".heic", "image/heif": ".heif",
  "video/mp4": ".mp4", "video/quicktime": ".mov", "video/x-matroska": ".mkv" };
const gb = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function createUpload({ api, esc, toast, state, loadInputs, route }) {
  async function open(mode = "new") {
    const info = await api(`/api/uploads${state.slug ? `?slug=${encodeURIComponent(state.slug)}` : ""}`);
    const project = state.inputs.find((i) => i.slug === state.slug);
    const projName = project ? project.input_dir.split(/[\\/]/).filter(Boolean).pop() : "";
    const today = new Date().toISOString().slice(0, 10);
    const dlg = document.createElement("dialog");
    dlg.className = "upload"; dlg.setAttribute("aria-labelledby", "up-title");
    dlg.innerHTML = `<h1 id="up-title">Send photos and videos to the laptop</h1>
      <fieldset class="up-where"><legend class="muted">Into</legend>
        <label><input type="radio" name="up-where" value="new" ${mode === "new" || !project ? "checked" : ""}> a new project
          <input type="text" id="up-name" aria-label="New project's name" value="Phone ${today}" maxlength="80" autocomplete="off"></label>
        ${project ? `<label><input type="radio" name="up-where" value="add" ${mode === "add" ? "checked" : ""}> ${esc(projName)}
          ${info.own_folder ? "" : `<span class="muted small-note">(into a "${esc(info.from_phone)}" folder inside it; the files already there stay as they are)</span>`}</label>` : ""}
      </fieldset>
      <label class="filebtn"><input type="file" id="up-files" multiple accept="image/*,video/*"><span>Choose photos and videos</span></label>
      <p class="up-sum" aria-live="polite"></p>
      <ul class="up-list" aria-label="Files"></ul>
      <details class="up-opts"><summary>Mobile data</summary>
        <label>Ask before sending more than <input type="number" id="up-limit" min="0" step="100" inputmode="numeric"> MB on mobile data</label></details>
      <p class="muted small-note up-note">Keep this page open while sending: the screen stays on. A dropped connection carries on by itself.
        If you leave the page, come back and choose the same files again: it continues where it stopped.</p>
      <div class="row up-foot"><button class="primary" id="up-go" disabled>Send</button><button id="up-close">Cancel</button></div>`;
    document.body.appendChild(dlg);
    const q = (s) => dlg.querySelector(s);
    const limit = q("#up-limit");
    limit.value = localStorage.getItem("ssshots.mobileLimitMB") || "500";
    limit.addEventListener("change", () => localStorage.setItem("ssshots.mobileLimitMB", String(Math.max(0, +limit.value || 0))));
    let items = [], sending = false, stopped = false, lock = null, summary = "", made = null, arrived = false;
    const finished = (i) => ["stored", "duplicate", "refused"].includes(i.result?.status);
    const accepted = new Set(info.accepted);
    const close = () => {
      if (sending && !confirm("Stop sending? What has arrived is kept; choose the same files again later to continue.")) return;
      stopped = true; releaseLock(); window.removeEventListener("beforeunload", warn); document.removeEventListener("visibilitychange", relock);
      dlg.close(); dlg.remove();
    };
    const warn = (e) => { if (sending) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", warn);
    const relock = () => { if (sending && document.visibilityState === "visible") takeLock(); };
    document.addEventListener("visibilitychange", relock);
    async function takeLock() { try { lock = await navigator.wakeLock?.request("screen"); } catch { /* not allowed: fine */ } }
    function releaseLock() { lock?.release?.().catch(() => {}); lock = null; }

    q("#up-close").addEventListener("click", close);
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
    q("#up-name").addEventListener("focus", () => { const r = q('input[value="new"]'); if (r) r.checked = true; });

    const nameOf = (f) => {
      let n = f.name || "file";
      if (!/\.[A-Za-z0-9]{2,5}$/.test(n) && MIME_EXT[f.type]) n += MIME_EXT[f.type];
      return n;
    };
    const extOf = (n) => (n.match(/\.[^.]+$/)?.[0] || "").toLowerCase();
    const why = (n) => extOf(n) === ".dng" ? "RAW (.dng) isn't supported: send the JPEG or HEIC" : `${extOf(n) || "this kind of file"} can't be used`;
    function render() {
      const ok = items.filter((i) => !i.skip), total = ok.reduce((a, i) => a + i.file.size, 0);
      const done = ok.reduce((a, i) => a + i.sent, 0);
      const doneN = ok.filter((i) => i.result).length;
      if (summary && !sending) q(".up-sum").innerHTML = summary;
      else q(".up-sum").textContent = !items.length ? "" : sending
        ? `Sending ${Math.min(doneN + 1, ok.length)} of ${ok.length} · ${gb(done)} of ${gb(total)}`
        : `${ok.length} file${ok.length === 1 ? "" : "s"}, ${gb(total)}${items.length > ok.length ? ` · ${items.length - ok.length} can't be used` : ""}`
          + (ok.some((i) => i.file.size > 1e9) ? " · big videos take a while to send and to check" : "");
      q(".up-list").innerHTML = items.map((i, k) => `<li data-k="${k}" class="${i.skip || i.error ? "bad" : ""}">
        <span class="nm">${esc(i.name)}</span><span class="muted">${gb(i.file.size)}</span>
        ${i.skip ? `<span class="muted small-note">${esc(i.skip)}</span>`
          : `<progress max="${i.file.size}" value="${i.sent}"></progress><span class="st small-note">${esc(i.status || "")}</span>`}</li>`).join("");
      q("#up-go").disabled = sending || !ok.length || ok.every(finished);
    }
    q("#up-files").addEventListener("change", (e) => {
      summary = ""; q("#up-go").hidden = false;
      items = [...e.target.files].map((file) => {
        const name = nameOf(file);
        return { file, name, sent: 0, status: "", skip: accepted.has(extOf(name)) ? null : why(name) };
      });
      render();
    });

    async function sendOne(slug, it) {
      const start = async () => api(`/api/${slug}/uploads`, { method: "POST", body: { name: it.name, size: it.file.size, modified: it.file.lastModified || 0 } });
      let s;
      try { s = await start(); } catch (e) {
        if (!e.status) throw e;  // (network: handled by the caller's retry)
        it.error = e.message; it.status = e.message; return { status: "refused", stop: e.status === 507, reason: e.message };
      }
      let off = s.received, fails = 0;
      it.sent = off; it.status = off ? "continuing…" : "sending…"; render();
      while (!stopped) {
        try {
          const res = await fetch(`/api/${slug}/uploads/${s.id}?offset=${off}`, { method: "PUT", body: it.file.slice(off, off + info.chunk),
            headers: { "X-SSShots": "1", "Content-Type": "application/octet-stream" } });
          if (res.status === 401 && state.remote) { location.href = "/login.html"; throw new Error("Sign in first"); }
          const j = await res.json().catch(() => ({}));
          if (res.status === 409) { if (j.received != null) off = j.received; else await sleep(2000); continue; }
          if (res.status === 404) { s = await start(); off = s.received; continue; }  // (the laptop finished it, or a restart lost it)
          if (!res.ok) { if (res.status >= 500 && res.status !== 507) throw new Error(j.detail || res.statusText); it.error = j.detail || res.statusText; it.status = it.error; return { status: "refused", reason: it.error, stop: res.status === 507 }; }
          fails = 0; off = j.received; it.sent = off;
          if (j.done) { it.status = j.status === "stored" ? "✓ on the laptop" : j.status === "duplicate" ? "✓ already there" : `not kept: ${j.reason}`; if (j.status === "refused") it.error = j.reason; return j; }
          it.status = "sending…"; render();
        } catch (e) {
          if (e.message === "Sign in first") throw e;
          if (++fails > 40) { it.error = "connection lost"; it.status = "connection lost: send again to continue"; return { status: "failed" }; }
          it.status = `connection lost, trying again (${fails})…`; render();
          await sleep(Math.min(30000, 1500 * 2 ** Math.min(fails, 5)));
          try { s = await start(); off = s.received; } catch { /* still offline: next round */ }
        }
      }
      return { status: "stopped" };
    }

    q("#up-go").addEventListener("click", async () => {
      const todo = items.filter((i) => !i.skip && !finished(i));
      todo.forEach((i) => { i.error = null; i.result = null; });
      const total = todo.reduce((a, i) => a + i.file.size - i.sent, 0), conn = navigator.connection;
      const max = (+localStorage.getItem("ssshots.mobileLimitMB") || 500) * 1e6;
      if (conn?.type === "cellular" && total > max && !confirm(`You're on mobile data. Send ${gb(total)}?`)) return;
      const where = dlg.querySelector('input[name="up-where"]:checked')?.value || "new";
      sending = true; render(); takeLock();
      q("#up-close").textContent = "Stop";
      let slug = state.slug;
      try {
        if (made) slug = made;  // (sending again after a lost connection: same project)
        else if (where === "new" || !slug) {
          slug = made = (await api("/api/uploads/project", { method: "POST", body: { name: q("#up-name").value.trim() } })).slug;
        }
        q(".up-where").disabled = true;
        state.slug = slug; localStorage.setItem("ssshots.slug", slug);
        for (const it of todo) {
          if (stopped) break;
          const r = await sendOne(slug, it);
          it.result = r; render();
          if (r.stop) { toast(r.reason, true); break; }
        }
        const stored = items.filter((i) => i.result?.status === "stored").map((i) => i.result.name);
        const anyIn = items.some((i) => ["stored", "duplicate"].includes(i.result?.status));
        arrived = arrived || anyIn;
        if (stopped) return;
        const fin = await api(`/api/${slug}/uploads/finish`, { method: "POST", body: { stored } });  // (nothing new: no check needed)
        const cap = Object.values(fin.capture || {});
        const noDate = cap.filter((c) => !c.date).length, noPlace = cap.filter((c) => !c.place).length;
        const n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
        const dup = items.filter((i) => i.result?.status === "duplicate").length, bad = items.filter((i) => i.error || i.skip).length;
        summary = `<strong>${stored.length ? `${n(stored.length, "file")} arrived` : "Nothing new arrived"}</strong>`
          + (dup ? ` · ${n(dup, "file")} already there` : "") + (bad ? ` · ${n(bad, "file")} not sent (see below)` : "")
          + (fin.job ? `<br>SSShots is checking them now (Jobs shows it); then they're in the Library.` : "")
          + (noDate ? `<br><span class="warn">${n(noDate, "file")} arrived without the camera's date: placed by the file's date instead.</span>` : "")
          + (noPlace && noPlace < cap.length ? `<br><span class="muted">${n(noPlace, "file")} without a location.</span>` : "")
          + (noPlace && noPlace === cap.length && cap.length ? `<br><span class="muted">No location arrived with these (the phone may have removed it).</span>` : "");
        const again = items.some((i) => !i.skip && !finished(i));
        q("#up-go").hidden = !again; q("#up-go").textContent = "Send the rest";
        await loadInputs();
      } catch (e) { toast(e.message, true); } finally {
        sending = false; releaseLock(); render();
        if (!stopped) q("#up-close").textContent = arrived ? "Done" : "Close";
      }
    });
    q("#up-close").addEventListener("click", () => { if (!document.body.contains(dlg) && arrived) { location.hash = "#/media"; route(); } });
    dlg.showModal();
  }
  return { open };
}
