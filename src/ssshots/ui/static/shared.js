// Editor state kept on the laptop (PLAN_003 R3): the suggestions tray, the AI's versions, the tour's photos and the
// chosen direction, so the phone and the laptop see the same. Loaded when a screen opens, then read from memory here;
// changes are saved to the laptop shortly after (a value changed but not saved yet is never replaced by a load).
// Values this browser kept before (localStorage) are copied to the laptop the first time.

export function createShared(api, state) {
  const cache = new Map(), timers = new Map(), pending = new Set();
  let slugNow = null;

  const legacyKeys = (slug, key) => {  // where this browser kept a value before
    if (key === "tour_set") return [`ssshots.tour.${slug}`];
    if (key === "direction") return [`ssshots.direction.${slug}`, "ssshots.direction"];
    const m = key.match(/^photo\.([0-9a-f]+)\.(tray|seen|versions)(?:\.(.+))?$/);
    if (!m) return [];
    const [, id, what, dir] = m;
    if (what === "tray") return [`ssshots.tray.${slug}.${id}`];
    if (what === "seen") return [`ssshots.trayJobs.${slug}.${id}`];
    return [`ssshots.versions.${slug}.${id}.${dir}`, ...(dir === "Overlooked details" ? [`ssshots.versions.${slug}.${id}`] : [])];
  };
  const fromBrowser = (slug, key) => {
    for (const k of legacyKeys(slug, key)) {
      const raw = localStorage.getItem(k);
      if (raw == null) continue;
      try { return key === "direction" ? raw : JSON.parse(raw); } catch { return raw; }
    }
    return undefined;
  };
  const browserVersions = (slug, id) =>  // every direction's versions of a photo this browser kept
    Object.keys(localStorage).filter((k) => k.startsWith(`ssshots.versions.${slug}.${id}.`))
      .map((k) => `photo.${id}.versions.${k.slice(`ssshots.versions.${slug}.${id}.`.length)}`);

  async function load({ keys = [], prefix = "" } = {}) {
    switchTo();
    const slug = state.slug;
    const qs = new URLSearchParams();
    if (keys.length) qs.set("keys", keys.join(","));
    if (prefix) qs.set("prefix", prefix);
    const got = await api(`/api/${slug}/uistate?${qs}`);
    if (slug !== state.slug) return;
    for (const [k, v] of Object.entries(got)) if (!pending.has(k)) cache.set(k, v);
    const want = [...keys];
    if (prefix) {
      const id = prefix.split(".")[1];
      want.push(`photo.${id}.tray`, `photo.${id}.seen`, ...browserVersions(slug, id), `photo.${id}.versions.Overlooked details`);
    }
    for (const k of new Set(want)) {  // not on the laptop yet: this browser's own copy, if it has one, moves there
      if (k in got || pending.has(k)) continue;
      const v = fromBrowser(slug, k);
      if (v !== undefined) set(k, v);
    }
  }
  function switchTo() {  // another project: forget the last one's values (saves still due go to their own project)
    if (slugNow !== state.slug) { cache.clear(); pending.clear(); slugNow = state.slug; }
  }
  const get = (key, dflt) => (switchTo(), cache.has(key) ? cache.get(key) : dflt);
  const tkey = (slug, key) => `${slug}\n${key}`;
  function set(key, value) {
    switchTo();
    cache.set(key, value); pending.add(key);
    const slug = state.slug, t = tkey(slug, key);
    clearTimeout(timers.get(t)?.timer);
    timers.set(t, { slug, key, value, timer: setTimeout(() => save(t), 400) });
  }
  async function save(t) {
    const w = timers.get(t); if (!w) return;
    clearTimeout(w.timer); timers.delete(t);
    try {
      await api(`/api/${w.slug}/uistate/${encodeURIComponent(w.key)}`, { method: "PUT", body: { value: w.value } });
      if (!timers.has(t) && w.slug === slugNow) pending.delete(w.key);
    } catch (e) {  // offline for a moment: try again, unless it was changed meanwhile (refused: give up)
      if (e.status && e.status < 500) { if (!timers.has(t) && w.slug === slugNow) pending.delete(w.key); return; }
      if (!timers.has(t)) timers.set(t, { ...w, timer: setTimeout(() => save(t), 3000) });
    }
  }
  async function flush() { await Promise.all([...timers.keys()].map(save)); }
  window.addEventListener("pagehide", () => { flush(); });
  return { load, get, set, flush };
}
