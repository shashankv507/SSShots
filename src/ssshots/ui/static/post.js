// Instagram post kit for one export (PLAN_004 I1): format check (and a 9:16 version), cover, place, caption,
// up to five hashtags, then Copy caption + Share to Instagram (phone) or Download. The draft is saved on the laptop
// (out/<project>/instagram/), so the phone and the laptop see the same one. Nothing is posted from here.

import { fetchVideo } from "./phoneplay.js";

const TAG = /^#[\p{L}\p{N}][\p{L}\p{N}_]{0,99}$/u;
const apart = (m) => (m < 90 ? `${m} min` : m < 2880 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`) + " apart";

export function createPost({ api, esc, toast, state, submitJob, waitJob, shared }) {
  let P = null;  // the open kit

  const tagOf = (text) => {
    const words = String(text).match(/[\p{L}\p{N}]+/gu) || [];
    return words.length ? "#" + words.map((w) => (w === w.toLowerCase() ? w[0].toUpperCase() + w.slice(1) : w)).join("") : "";
  };
  const version = () => P.versions.find((v) => v.file === P.video) || null;  // the chosen music version, if any
  const credit = () => version()?.credit || "";
  const postText = () => [P.caption.trim(), credit() ? `🎵 ${credit()}` : "", P.tags.join(" ")].filter(Boolean).join("\n\n");
  const videoFile = () => version()?.file || P.k.file;
  const videoName = () => P.k.download.replace(/\.mp4$/, version() ? `_${version().kind === "silent" ? "silent" : "music"}.mp4` : ".mp4");
  const file = (p) => `/api/${state.slug}/file?path=${encodeURIComponent(p)}`;

  async function view(main, stream, id) {
    const k = await api(`/api/${state.slug}/post/${stream}/${id}`);
    const d = k.draft || {};
    P = { k, stream, id, caption: d.caption ?? k.suggested.caption, tags: d.hashtags ?? k.suggested.hashtags,
          place: d.place ?? k.place, cover: d.cover_t ?? Math.min(1, k.info.seconds / 2), blob: null, timer: 0,
          ai: k.ai, slides: k.carousel?.slides || [], picked: null, files: null,
          versions: k.versions || [], video: d.video || "", shelf: null };
    const sec = k.info.seconds, mark = { ok: "✓", warn: "!", bad: "✗" };
    const canShare = !!(navigator.canShare && navigator.canShare({ files: [new File([""], "v.mp4", { type: "video/mp4" })] }));
    main.innerHTML = `<a class="crumb" href="#/videos">‹ Videos</a>
      <div class="page-head"><h1>Instagram post</h1><span class="muted">${esc(k.title)} · ${esc(k.info.width)}×${esc(k.info.height)} · ${esc(sec)} s</span></div>
      <div class="post-grid">
        <div class="post-media"><video controls preload="metadata" poster="/api/${state.slug}/post/${stream}/${id}/cover?t=${P.cover}" src="${file(k.file)}#t=${P.cover}"></video></div>
        <div class="post-side">
          <section class="post-sec"><h2>Format</h2>
            <ul class="checks">${k.check.items.map((c) => `<li class="${c.state}"><b>${mark[c.state]}</b> ${esc(c.text)}</li>`).join("")}</ul>
            ${k.check.verdict !== "reel" ? `<div class="row"><button class="primary" id="pk-916">Make a 9:16 version</button>
              ${stream === "detail_tour" && k.photos.length ? `<button id="pk-916-edit" title="Opens the tour editor in 9:16, so you can fit the frames first">Fit frames for 9:16 first</button>` : ""}</div>` : ""}
          </section>
          <section class="post-sec"><h2>Cover</h2>
            <div class="cover-row"><img id="pk-cover" alt="Cover" src="">
              <div><label>Moment <input id="pk-t" type="range" min="0" max="${sec}" step="0.1" value="${P.cover}"></label>
                <p class="muted small-note" id="pk-tv"></p>
                <a class="button" id="pk-cover-dl" download="cover.jpg" href="">Save cover</a>
                <p class="hint">Instagram: <em>Edit cover → Add from camera roll</em>, or pick the same moment there.</p></div></div>
          </section>
          <section class="post-sec"><h2>Place</h2>
            <input id="pk-place" type="text" maxlength="200" placeholder="Where was it? (e.g. Hampi, Karnataka)" value="${esc(P.place?.label || "")}">
            <p class="hint" id="pk-place-src"></p>
            ${k.nearby.length ? `<p class="hint">Places of other photos in this folder (pick one if it fits):</p>
              <div class="chips" id="pk-nearby">${k.nearby.map((n, i) => `<button type="button" class="chip add" data-near="${i}">${esc(n.label)}<span class="muted"> · ${n.minutes != null ? esc(apart(n.minutes)) : `${esc(n.files)} file${n.files === 1 ? "" : "s"}`}</span></button>`).join("")}</div>` : ""}
            <div class="row"><button type="button" id="pk-exact">Find exact place</button>
              <span class="hint">Sends only the position (not the photo) to OpenStreetMap.</span></div>
            <p class="hint" id="pk-exact-note" hidden></p>
            <div class="chips" id="pk-exact-list"></div>
            <p class="hint">In Instagram, tap <em>Add location</em> and pick it.</p>
          </section>
          <section class="post-sec"><h2>Caption</h2>
            <textarea id="pk-caption" rows="6" maxlength="${k.limits.caption}" placeholder="What should people know? The first line is what they see before “more”.">${esc(P.caption)}</textarea>
            <p class="muted small-note" id="pk-count"></p>
            <div class="row"><button type="button" id="pk-ai">✨ Suggest captions</button>
              <span class="hint">The AI director, on the laptop (about a minute). It doesn't name places or dates: the 📍 line stays yours.</span></div>
            <div id="pk-ai-out"></div>
          </section>
          <section class="post-sec"><h2>Hashtags <span class="muted" id="pk-tagn"></span></h2>
            <div class="chips" id="pk-tags"></div>
            <input id="pk-tag-add" type="text" placeholder="Add a hashtag and press Enter" autocapitalize="off">
            <div class="chips tag-sugg" id="pk-sugg"></div>
            <p class="hint">Instagram allows ${k.limits.tags}. Pick ones that describe this post: the place first.</p>
          </section>
          <section class="post-sec"><h2>Music</h2>
            <label class="hint">Video to post <select id="pk-ver"></select></label>
            <p class="hint" id="pk-ver-note"></p>
            <div class="music-ways">
              <div><b>A trending track, in Instagram</b>
                <p class="hint">Best for views. Post a silent copy, then tap the music note in Instagram and pick a track marked ↗.
                  ${k.info.acodec ? "(Instagram can also just turn this video's own sound down.)" : ""}</p>
                <button type="button" id="pk-silent">${k.info.acodec ? "Make a silent copy" : "Use the video as it is (no sound)"}</button></div>
              <div><b>A track that fits, from your music</b>
                <p class="hint">Matched to the video's pace; baked in at Instagram's loudness. Only tracks with a licence in
                  <code>music/README.md</code>; a credit the licence asks for goes into the caption.</p>
                ${stream === "detail_tour" ? `<div class="row"><button type="button" class="primary" id="pk-auto">✨ Pick a track and sync it</button>
                  <span class="hint">The best licensed track for this video's pace; the camera arrives at and leaves every detail on a beat (a new render, about a minute).</span></div>` : ""}
                <div class="row"><button type="button" id="pk-shelf">Suggest tracks</button>
                  <button type="button" id="pk-find-open">Find more music…</button></div>
                <div id="pk-find" hidden>
                  <div class="row"><select id="pk-src" aria-label="Where to search">
                      <option value="incompetech">Kevin MacLeod (incompetech)</option><option value="jamendo">Jamendo</option></select>
                    <input id="pk-q" type="text" maxlength="80" placeholder="mood or instrument: guitar, piano, happy…">
                    <button type="button" id="pk-go">Search</button></div>
                  <p class="hint">Only tracks free to use in videos: CC BY (the credit goes into your caption) or CC0. Searching
                    sends only the words you type; empty matches the video's pace. Some artists register their music for
                    copyright matching, so Instagram may still flag a track: if it does, pick another.</p>
                  <div id="pk-found"></div></div>
                <div id="pk-tracks"></div></div>
            </div>
          </section>
          ${stream === "detail_tour" ? `<section class="post-sec"><h2>Carousel <span class="muted">photos instead of the video</span></h2>
            <p class="hint">Each stop of the tour as a 4:5 photo, then the whole photo, in the video's order (up to 20).</p>
            <div class="row"><button type="button" id="pk-car">Make carousel photos</button></div>
            <div class="slides" id="pk-slides"></div>
            <div class="row" id="pk-car-act" hidden>
              ${canShare ? `<button type="button" class="primary" id="pk-car-share">Get photos ready</button>` : ""}
              <span class="hint" id="pk-car-n"></span></div>
          </section>` : ""}
          <section class="post-sec"><h2>Post it</h2>
            <div class="post-actions">
              <button id="pk-copy">Copy caption</button>
              ${canShare ? `<button class="primary" id="pk-share">Get video ready (${esc(k.info.mb)} MB)</button>` : ""}
              <a class="button ${canShare ? "" : "primary"}" id="pk-dl" href="${file(k.file)}" download="${esc(k.download)}">Download video</a>
            </div>
            <p class="hint">${canShare ? "Share to Instagram copies the caption first: paste it there." : "Copy the caption, download the video, then post it from the Instagram app."}</p>
            <p class="hint" id="pk-saved"></p>
          </section>
        </div>
      </div>`;
    window.scrollTo(0, 0);
    const q = (s) => main.querySelector(s);
    const coverUrl = () => `/api/${state.slug}/post/${stream}/${id}/cover?t=${P.cover}`;
    const showCover = () => { q("#pk-cover").src = coverUrl(); q("#pk-cover-dl").href = coverUrl(); q("#pk-tv").textContent = `${(+P.cover).toFixed(1)} s`; };
    const count = () => {
      const n = P.caption.length, first = P.caption.split("\n")[0];
      q("#pk-count").textContent = `${n} / ${k.limits.caption}${first.length > k.limits.hook ? ` · the first line is ${first.length} characters: people see ${k.limits.hook} before “more”` : ""}`;
    };
    const renderTags = () => {
      q("#pk-tagn").textContent = `${P.tags.length} / ${k.limits.tags}`;
      q("#pk-tags").innerHTML = P.tags.map((t, i) => `<span class="chip">${esc(t)} <button type="button" data-rm="${i}" aria-label="Remove ${esc(t)}">×</button></span>`).join("");
      const placeTags = (P.place?.label || "").replace(/^near /, "").split(",").map(tagOf);
      const sugg = [...new Set([...placeTags, ...(P.ai?.tags || []), ...k.suggested.hashtags])].filter((t) => t && !P.tags.some((x) => x.toLowerCase() === t.toLowerCase()));
      q("#pk-sugg").innerHTML = P.tags.length < k.limits.tags ? sugg.map((t) => `<button type="button" class="chip add" data-add="${esc(t)}">+ ${esc(t)}</button>`).join("") : "";
      q("#pk-tag-add").disabled = P.tags.length >= k.limits.tags;
    };
    const save = () => {
      clearTimeout(P.timer);
      const st = P;
      P.timer = setTimeout(async () => {
        try {
          await api(`/api/${state.slug}/post/${stream}/${id}`, { method: "PUT", body: { caption: st.caption, hashtags: st.tags, place: st.place, cover_t: st.cover, video: st.video } });
          if (P === st) q("#pk-saved").textContent = "Draft saved on the laptop";
        } catch (e) { toast(e.message, true); }
      }, 600);
    };
    const addTag = (raw) => {
      let t = raw.trim().replace(/\s+/g, "");
      if (!t) return;
      if (!t.startsWith("#")) t = "#" + t;
      if (!TAG.test(t)) return toast(`${t}: letters, digits and _ only`, true);
      if (P.tags.length >= k.limits.tags) return toast(`Instagram allows ${k.limits.tags} hashtags`, true);
      if (!P.tags.some((x) => x.toLowerCase() === t.toLowerCase())) P.tags.push(t);
      renderTags(); save();
    };
    showCover(); count(); renderTags();

    q("#pk-t").addEventListener("input", (e) => { P.cover = +e.target.value; q("#pk-tv").textContent = `${P.cover.toFixed(1)} s`; });
    q("#pk-t").addEventListener("change", () => { showCover(); const v = q(".post-media video"); if (v && v.src && !v.src.startsWith("blob:")) v.currentTime = P.cover; save(); });
    q("#pk-caption").addEventListener("input", (e) => { P.caption = e.target.value; count(); save(); });
    const placeSource = () => {
      const pl = P.place, what = stream === "detail_tour" ? "the photo" : "these photos and clips";
      q("#pk-place-src").textContent = !pl ? (k.nearby.length ? `No GPS in ${what}.` : `No GPS in ${what}, nor in the rest of the folder: type the place.`)
        : pl.source === "gps" ? `From the GPS of ${stream === "detail_tour" ? "the photo" : "the photos"}, found on this laptop (nothing sent anywhere).`
        : pl.source === "folder" ? `From ${pl.file} in this folder (its GPS)${pl.minutes != null ? `, taken ${apart(pl.minutes)}` : ""}.`
        : pl.source === "osm" ? "From OpenStreetMap." : "Typed by you.";
      q("#pk-exact").hidden = !(pl && pl.lat != null);  // needs a position: the photo's, or one picked from the folder
    };
    // one way in for every change of place: the field, the caption's 📍 line and the hashtag suggestions follow
    const setPlace = (pl, fromField = false) => {
      const old = P.place?.label || "", label = pl?.label || "";
      P.place = pl;
      if (!fromField) q("#pk-place").value = label;
      if (old && P.caption.includes(`📍 ${old}`)) P.caption = P.caption.replace(`📍 ${old}`, label ? `📍 ${label}` : "").trim();
      else if (label && !P.caption.includes("📍")) {
        const lines = P.caption.split("\n"), w = k.when && lines.findIndex((l) => l.trim() === k.when);
        if (k.when && w >= 0) { lines[w] = `📍 ${label} · ${k.when}`; P.caption = lines.join("\n"); }  // the month line becomes the place line
        else P.caption = [P.caption.trim(), `📍 ${label}`].filter(Boolean).join("\n\n");
      }
      q("#pk-caption").value = P.caption; count(); renderTags(); placeSource(); save();
    };
    placeSource();
    q("#pk-place").addEventListener("input", (e) => {
      const label = e.target.value.trim(), keep = P.place && P.place.lat != null ? { lat: P.place.lat, lon: P.place.lon } : {};
      setPlace(label ? { label, source: "typed", ...keep } : null, true);  // the position stays, for Find exact place
    });
    q("#pk-nearby")?.addEventListener("click", (e) => { const b = e.target.closest("[data-near]"); if (b) setPlace({ ...k.nearby[+b.dataset.near] }); });
    let found = [];
    q("#pk-exact").addEventListener("click", async (e) => {
      const btn = e.currentTarget, st = P;
      btn.disabled = true; btn.textContent = "Asking OpenStreetMap…";
      try {
        const r = await api(`/api/${state.slug}/post/${stream}/${id}/exact`, { method: "POST", body: { lat: st.place.lat, lon: st.place.lon } });
        if (P !== st) return;
        found = [...r.places, ...(r.area.label ? [{ ...r.area, lat: st.place.lat, lon: st.place.lon, m: null }] : [])];
        q("#pk-exact-list").innerHTML = found.length ? found.map((f, i) => `<button type="button" class="chip add" data-found="${i}">${esc(f.m == null ? f.label : f.name)}<span class="muted">${f.m == null ? " · the area" : ` · ${esc(f.m)} m${f.kind ? ` · ${esc(f.kind)}` : ""}`}</span></button>`).join("")
          : `<span class="hint">No named places within 300 m.</span>`;
        q("#pk-exact-note").hidden = !r.note; q("#pk-exact-note").textContent = r.note || "";
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; btn.textContent = "Find exact place";
    });
    q("#pk-exact-list").addEventListener("click", (e) => { const b = e.target.closest("[data-found]"); if (b) setPlace({ ...found[+b.dataset.found] }); });

    bindMusic(main, save);

    // ---- AI caption options (suggestions: "Use this" puts one in the caption, keeping the 📍 line) ----
    const GOAL = { story: "Story", detail: "A detail to look for", question: "A question" };
    const showAi = () => {
      const a = P.ai;
      q("#pk-ai-out").innerHTML = !a ? "" : !a.options.length ? `<p class="hint">The AI's answer had no usable caption${a.dropped?.length ? " (it named numbers or dates it wasn't given)" : ""}: try again.</p>`
        : a.options.map((o, i) => `<div class="ai-opt"><p><b>${esc(GOAL[o.goal] || o.goal)}</b> ${esc(o.text)}</p><button type="button" data-use="${i}">Use this</button></div>`).join("")
          + `<p class="hint">Suggestions by ${esc(a.model)}: read them before posting.${a.tags?.length ? " Its hashtags are among the suggestions below." : ""}</p>`;
    };
    showAi();
    q("#pk-ai-out").addEventListener("click", (e) => {
      const b = e.target.closest("[data-use]"); if (!b) return;
      const pin = P.caption.split("\n").find((l) => l.startsWith("📍"));
      P.caption = [P.ai.options[+b.dataset.use].text, pin].filter(Boolean).join("\n\n");
      q("#pk-caption").value = P.caption; count(); save();
    });
    q("#pk-ai").addEventListener("click", async (e) => {
      const btn = e.currentTarget, st = P;
      btn.disabled = true; btn.textContent = "Writing… (the AI director, about a minute)";
      try {
        const model = localStorage.getItem("ssshots.directorModel") || undefined;
        const job = await waitJob((await submitJob("post_words", { stream, export: id, ...(model ? { model } : {}) }, { profile: false })).id);
        if (job.status !== "done") throw new Error(job.error || "The AI couldn't write captions this time");
        const fresh = await api(`/api/${state.slug}/post/${stream}/${id}`);
        if (P !== st) return;
        P.ai = fresh.ai; showAi(); renderTags();
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; btn.textContent = "✨ Suggest captions";
    });

    // ---- carousel (tours): make, pick, share several photos at once ----
    const showSlides = () => {
      if (!q("#pk-slides")) return;
      P.picked = P.picked || P.slides.map(() => true);
      const v = Date.now();
      q("#pk-slides").innerHTML = P.slides.map((s, i) => `<label class="slide${s.soft ? " soft" : ""}">
          <img alt="Slide ${i + 1}" src="${file(s.file)}&v=${v}"><span class="n">${i + 1}${s.kind === "whole" ? " · whole" : ""}</span>
          ${s.soft ? `<span class="warn" title="Enlarged ${(1 / s.px).toFixed(1)}×: may look soft">! soft</span>` : ""}
          <input type="checkbox" data-pick="${i}" ${P.picked[i] ? "checked" : ""} aria-label="Use slide ${i + 1}">
          <a class="dl" href="${file(s.file)}" download="${esc(k.download.replace(/\.mp4$/, ""))}_${i + 1}.jpg" title="Save this photo">⬇</a></label>`).join("");
      const n = P.picked.filter(Boolean).length;
      q("#pk-car-act").hidden = !P.slides.length;
      q("#pk-car-n").textContent = `${n} of ${P.slides.length} chosen${n > 20 ? ": Instagram takes 20" : ""}`;
      q("#pk-car").textContent = P.slides.length ? "Make them again" : "Make carousel photos";
    };
    showSlides();
    q("#pk-car")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget, st = P;
      btn.disabled = true; btn.textContent = "Cutting photos…";
      try {
        const r = await api(`/api/${state.slug}/post/${stream}/${id}/carousel`, { method: "POST" });
        if (P !== st) return;
        P.slides = r.slides; P.picked = null; P.files = null;
        const sb = q("#pk-car-share"); if (sb) sb.textContent = "Get photos ready";
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; showSlides();
    });
    q("#pk-slides")?.addEventListener("change", (e) => {
      const c = e.target.closest("[data-pick]"); if (!c) return;
      P.picked[+c.dataset.pick] = c.checked; P.files = null;
      const sb = q("#pk-car-share"); if (sb) sb.textContent = "Get photos ready";
      showSlides();
    });
    q("#pk-car-share")?.addEventListener("click", async (e) => {  // two taps, like the video
      const btn = e.currentTarget, st = P;
      const chosen = P.slides.filter((_, i) => P.picked[i]);
      if (!chosen.length) return toast("Choose at least one photo", true);
      if (!P.files) {
        btn.disabled = true; btn.textContent = "Getting photos…";
        try {
          st.files = await Promise.all(chosen.slice(0, 20).map(async (s, i) => new File([await (await fetch(file(s.file))).blob()], `${k.download.replace(/\.mp4$/, "")}_${i + 1}.jpg`, { type: "image/jpeg" })));
          btn.textContent = "Share photos to Instagram";
        } catch (err) { btn.textContent = "Get photos ready (try again)"; toast(err.message, true); }
        btn.disabled = false;
        return;
      }
      try {
        const photosText = [P.caption.trim(), P.tags.join(" ")].filter(Boolean).join("\n\n");  // (no video track credit)
        await navigator.clipboard.writeText(photosText).catch(() => {});
        toast("Caption copied: paste it in Instagram");
        await navigator.share({ files: P.files });
      } catch (err) { if (err.name !== "AbortError") toast(`Couldn't share: ${err.message}. Save the photos instead (⬇).`, true); }
    });
    q("#pk-tags").addEventListener("click", (e) => { const b = e.target.closest("[data-rm]"); if (b) { P.tags.splice(+b.dataset.rm, 1); renderTags(); save(); } });
    q("#pk-sugg").addEventListener("click", (e) => { const b = e.target.closest("[data-add]"); if (b) addTag(b.dataset.add); });
    q("#pk-tag-add").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addTag(e.target.value); e.target.value = ""; } });
    q("#pk-copy").addEventListener("click", () => copy(postText()));
    q("#pk-share")?.addEventListener("click", (e) => share(e.currentTarget));
    q("#pk-916")?.addEventListener("click", (e) => remake(e.currentTarget));
    q("#pk-916-edit")?.addEventListener("click", () => {
      localStorage.setItem("ssshots.aspect", "9:16"); shared.set("tour_set", k.photos);
      location.hash = `#/edit/tour/${k.photos[0]}`;
    });
  }

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); }
    catch {  // older browsers / no permission: the textarea way
      const t = document.createElement("textarea"); t.value = text; document.body.append(t); t.select();
      document.execCommand("copy"); t.remove();
    }
    toast("Caption and hashtags copied: paste them in Instagram");
  }

  // ---- music: pick the version to post; make a silent copy or bake in a track ----
  function bindMusic(main, save) {
    const q = (s) => main.querySelector(s), { k, stream, id } = P;
    const label = (v) => v.kind === "silent" ? "Silent copy (add a track in Instagram)"
      : v.kind === "synced" ? `Synced to ${v.title || v.track}` : `With ${v.title || v.track}`;
    const showVersions = () => {
      q("#pk-ver").innerHTML = `<option value="">The export as it is${k.info.acodec ? " (its own sound)" : " (no sound)"}</option>`
        + P.versions.map((v) => `<option value="${esc(v.file)}" ${v.file === P.video ? "selected" : ""}>${esc(label(v))}</option>`).join("");
      const v = version();
      q("#pk-ver-note").textContent = !v ? (k.info.acodec ? "" : "No sound: add a track in Instagram (tap the music note).")
        : v.kind === "silent" ? "In Instagram, tap the music note and pick a track (trending ones are marked ↗)."
        : v.credit ? "The track's credit is added to the copied caption (its licence asks for it)." : "";
      const dl = q("#pk-dl"); if (dl) { dl.href = file(videoFile()); dl.download = videoName(); }
      const v2 = main.querySelector(".post-media video");
      if (v2 && !v2.src.startsWith("blob:")) v2.src = `${file(videoFile())}#t=${P.cover}`;
    };
    const choose = (f) => {
      P.video = f; P.blob = null;
      const sb = q("#pk-share"); if (sb) sb.textContent = `Get video ready`;
      showVersions(); save();
    };
    showVersions();
    q("#pk-ver").addEventListener("change", (e) => choose(e.target.value));
    const make = async (btn, body, busyText) => {
      const st = P, old = btn.textContent;
      btn.disabled = true; btn.textContent = busyText;
      try {
        const v = await api(`/api/${state.slug}/post/${stream}/${id}/music`, { method: "POST", body });
        if (P !== st) return;
        P.versions = [...P.versions.filter((x) => x.file !== v.file), v]; choose(v.file);
        toast(v.kind === "silent" ? "Silent copy ready: it's the video to post now" : `“${v.title || v.track}” is in the video now`);
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; btn.textContent = old;
    };
    q("#pk-silent").addEventListener("click", (e) => {
      if (!k.info.acodec) { choose(""); toast("The video has no sound: add a track in Instagram"); return; }
      make(e.currentTarget, { silent: true }, "Making it…");
    });
    q("#pk-shelf").addEventListener("click", async (e) => {
      const btn = e.currentTarget, st = P;
      btn.disabled = true; btn.textContent = "Listening to your tracks…";
      try {
        const r = await api(`/api/${state.slug}/post/${stream}/${id}/music`);
        if (P !== st) return;
        P.shelf = r;
        const usable = r.tracks.filter((x) => x.licence && !x.error);
        q("#pk-tracks").innerHTML = `<p class="hint">This video feels <b>${esc(r.pace)}</b>${r.per_min ? ` (${esc(r.per_min)} views a minute)` : ""}; best fits first.</p>`
          + (r.tracks.length ? r.tracks.map((x, i) => `<div class="track${x.licence && !x.error ? "" : " off"}">
              <div><b>${esc(x.licence?.title || x.name)}</b><span class="muted"> · ${esc(x.error || (x.why || []).join(" · "))}</span>
                ${x.licence ? `<span class="muted"> · ${esc(x.licence.licence)}</span>` : `<span class="warn-text"> · no licence in music/README.md: add one to use it</span>`}</div>
              <audio controls preload="none" src="/api/music/file?name=${encodeURIComponent(x.name)}"></audio>
              ${x.licence && !x.error ? `<div class="row"><button type="button" data-track="${i}">${i === r.tracks.indexOf(usable[0]) ? "Use the best fit" : "Use this"}</button>
                ${stream === "detail_tour" ? `<button type="button" data-sync="${i}" title="Re-times the tour so the camera moves on the beats (a new render)">Sync to this</button>` : ""}</div>` : ""}</div>`).join("")
            : `<p class="hint">No tracks yet. Put royalty-free tracks in the <code>music</code> folder and add each one's licence to <code>music/README.md</code>.</p>`);
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; btn.textContent = "Suggest tracks again";
    });
    // ---- find and download more music (incompetech, Jamendo) ----
    let found = [];
    const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
    q("#pk-find-open").addEventListener("click", () => { const f = q("#pk-find"); f.hidden = !f.hidden; if (!f.hidden) q("#pk-q").focus(); });
    const go = async () => {
      const btn = q("#pk-go"), src = q("#pk-src").value;
      btn.disabled = true; btn.textContent = "Searching…";
      try {
        const pace = P.shelf?.pace || "steady";
        const r = await api(`/api/music/find?source=${src}&pace=${pace}&q=${encodeURIComponent(q("#pk-q").value.trim())}`);
        found = r.items;
        q("#pk-found").innerHTML = found.length ? found.map((x, i) => `<div class="track">
            <div><b>${esc(x.title)}</b><span class="muted"> · ${esc(x.creator)} · ${x.bpm ? `${esc(x.bpm)} BPM · ` : ""}${mmss(x.seconds)}${x.tags.length ? ` · ${esc(x.tags.slice(0, 4).join(", "))}` : ""} · ${esc(x.licence)}</span></div>
            <audio controls preload="none" src="${esc(x.listen)}"></audio>
            <button type="button" data-get="${i}">Add to my music</button></div>`).join("")
          : `<p class="hint">Nothing found: try other words${src === "jamendo" ? " (Jamendo matches every word you type)" : ""}.</p>`;
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; btn.textContent = "Search";
    };
    q("#pk-go").addEventListener("click", go);
    q("#pk-q").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
    q("#pk-found").addEventListener("click", async (e) => {
      const b = e.target.closest("[data-get]"); if (!b) return;
      const x = found[+b.dataset.get];
      b.disabled = true; b.textContent = "Downloading…";
      try {
        const r = await api("/api/music/get", { method: "POST", body: { source: x.source, id: x.id } });
        b.textContent = "Added ✓";
        toast(`“${r.title}” is in your music, with its licence recorded`);
        q("#pk-shelf").click();  // show it among the suggestions
      } catch (err) { b.disabled = false; b.textContent = err.status === 409 ? "Already in your music" : "Add to my music"; toast(err.message, true); }
    });

    const syncTo = async (btn, track) => {  // a job: the render takes about a minute
      const st = P, old = btn.textContent;
      btn.disabled = true; btn.textContent = "Syncing… (a new render, about a minute)";
      try {
        const job = await waitJob((await submitJob("post_sync", { stream, export: id, ...(track ? { track } : {}) }, { profile: false })).id);
        if (job.status !== "done") throw new Error(job.error || "The sync didn't finish");
        const fresh = await api(`/api/${state.slug}/post/${stream}/${id}`);
        if (P !== st) return;
        P.versions = fresh.versions; const v = P.versions[P.versions.length - 1];
        choose(v.file);
        toast(`Synced to “${v.title || v.track}”: ${v.sync.on_beat} of ${v.sync.anchors} moments on a beat`);
      } catch (err) { toast(err.message, true); }
      btn.disabled = false; btn.textContent = old;
    };
    q("#pk-auto")?.addEventListener("click", (e) => syncTo(e.currentTarget, null));
    q("#pk-tracks").addEventListener("click", (e) => {
      const s = e.target.closest("[data-sync]"); if (s) { syncTo(s, P.shelf.tracks[+s.dataset.sync].name); return; }
      const b = e.target.closest("[data-track]"); if (!b) return;
      make(b, { track: P.shelf.tracks[+b.dataset.track].name }, "Adding it… (a few seconds)");
    });
  }

  // Two taps: the download can take a while, and the browser only lets a tap open the share sheet straight away.
  async function share(btn) {
    const st = P;
    if (!st.blob) {
      btn.disabled = true;
      try {
        st.blob = await fetchVideo(file(videoFile()), (got, total) => {
          btn.textContent = total ? `Getting video ${Math.floor((got / total) * 100)}%…` : `Getting video ${(got / 1e6).toFixed(1)} MB…`;
        });
        btn.textContent = "Share to Instagram";
      } catch (e) { btn.textContent = "Get video ready (try again)"; toast(e.message, true); }
      btn.disabled = false;
      return;
    }
    const f = new File([st.blob], videoName(), { type: "video/mp4" });
    try {
      await navigator.clipboard.writeText(postText()).catch(() => {});
      toast("Caption copied: paste it in Instagram");
      await navigator.share({ files: [f] });
    } catch (e) { if (e.name !== "AbortError") toast(`Couldn't share: ${e.message}. Use Download video instead.`, true); }
  }

  async function remake(btn) {
    const { k, stream } = P;
    const tour = stream === "detail_tour";
    if (!confirm(`Make a 9:16 version of this ${tour ? "tour" : "montage"}? It's planned and exported again (a few minutes) and becomes the ${tour ? "tour" : "montage"} in progress; this export stays. ${tour ? "Frames keep their shape, with your surround around them; to fit them to 9:16, use “Fit frames for 9:16 first”." : ""}`)) return;
    btn.disabled = true; btn.textContent = "Making the 9:16 version…";
    let params = { stream, set: { aspect: "9:16" } };
    if (tour) params.photos = k.photos.map((x) => x.slice(0, 12));
    else {
      const card = (await api(`/api/${state.slug}/videos`)).find((v) => v.stream === stream);
      const ps = card?.plan_settings || {};
      params = { stream, set: { ...(ps.set || {}), aspect: "9:16" }, ...(ps.style ? { style: ps.style } : {}) };
    }
    const before = new Set((await api(`/api/${state.slug}/exports`)).map((x) => `${x.stream}/${x.id}`));
    const j = await waitJob((await submitJob("plan", params, { profile: false })).id);
    const r = j.status === "done" ? await waitJob((await submitJob("render", { stream })).id) : j;
    if (r.status !== "done") { btn.disabled = false; btn.textContent = "Make a 9:16 version"; return; }
    const made = (await api(`/api/${state.slug}/exports`)).find((x) => x.stream === stream && !before.has(`${x.stream}/${x.id}`));
    toast("The 9:16 version is ready");
    if (made && location.hash.startsWith("#/post/")) location.hash = `#/post/${made.stream}/${made.id}`;
  }

  return { view };
}
