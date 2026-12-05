// Phones: download a video completely, then play it from the phone (smooth even through Tailscale's relay on mobile
// data, where streaming stalls). Every <video> that points at the laptop (previews, finals, exports, clips) gets a
// "▶ Play" button instead of streaming; the editors' players, added later, too. A video already downloaded is reused
// while it's unchanged on the laptop (checked with a 1-byte request: its ETag).

const LAPTOP = /^\/api\/[^/]+\/(file\?|proxy\/)/;
const KEEP = 4;  // downloaded videos kept in memory
const cache = new Map();  // url -> {etag, blobUrl}
const mb = (n) => (n / 1e6).toFixed(n < 1e7 ? 1 : 0);

function forget() {
  while (cache.size > KEEP) {
    const [url, c] = cache.entries().next().value;
    if ([...document.querySelectorAll("video")].some((v) => v.src === c.blobUrl)) { cache.delete(url); cache.set(url, c); return; }  // (still on screen)
    URL.revokeObjectURL(c.blobUrl); cache.delete(url);
  }
}

async function download(url, onProgress, isWanted) {
  const head = await fetch(url, { headers: { Range: "bytes=0-0" } });
  const etag = head.headers.get("etag") || head.headers.get("last-modified") || "";
  const total = +(head.headers.get("content-range") || "").split("/")[1] || 0;
  const have = cache.get(url);
  if (have && have.etag === etag && etag) { cache.delete(url); cache.set(url, have); return have.blobUrl; }
  const ctl = new AbortController();
  const res = await fetch(url, { signal: ctl.signal });
  if (!res.ok) throw new Error(res.status === 401 ? "Sign in first" : `Couldn't download the video (${res.status})`);
  const reader = res.body.getReader(), parts = [];
  let got = 0;
  for (;;) {
    if (!isWanted()) { ctl.abort(); throw new Error("left"); }
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value); got += value.length; onProgress(got, total);
  }
  const blobUrl = URL.createObjectURL(new Blob(parts, { type: res.headers.get("content-type") || "video/mp4" }));
  if (have) URL.revokeObjectURL(have.blobUrl);
  cache.delete(url); cache.set(url, { etag, blobUrl }); forget();
  return blobUrl;
}

// The whole video as a Blob (for sharing it to another app), reusing a copy already downloaded for playing.
export async function fetchVideo(url, onProgress = () => {}) {
  const blobUrl = await download(url, onProgress, () => true);
  return (await fetch(blobUrl)).blob();
}

function adopt(video) {
  const raw = video.getAttribute("src") || "";
  if (!LAPTOP.test(raw) || video.dataset.dl === "on") return;
  const [url, frag] = raw.split("#");
  const start = +(frag || "").replace(/^t=/, "") || 0;
  video.dataset.dl = "on";
  video.removeAttribute("src"); video.load();  // (stops any streaming already started)
  video.controls = false;
  let wrap = video.parentElement;
  if (!wrap?.classList.contains("dlwrap")) {
    wrap = document.createElement("span"); wrap.className = "dlwrap";
    video.replaceWith(wrap); wrap.append(video);
  }
  wrap.querySelector(".dlplay")?.remove();
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "dlplay"; btn.textContent = "▶ Play";
  btn.title = "Downloads the whole video to this phone, then plays it (smooth on mobile data)";
  wrap.append(btn);
  btn.addEventListener("click", async (e) => {
    e.preventDefault(); e.stopPropagation();
    if (btn.disabled) return;
    btn.disabled = true; btn.textContent = "Checking…";
    try {
      const blobUrl = await download(url, (got, total) => {
        btn.textContent = total ? `Downloading ${Math.floor((got / total) * 100)}% of ${mb(total)} MB` : `Downloading ${mb(got)} MB…`;
      }, () => video.isConnected);
      video.dataset.dl = "done"; video.src = blobUrl; video.controls = true;
      if (start) video.currentTime = start;
      btn.remove();
      video.play().catch(() => {});
    } catch (err) {
      if (err.message === "Sign in first") { location.href = "/login.html"; return; }
      if (err.message !== "left") { btn.disabled = false; btn.textContent = "▶ Play (download failed: tap to try again)"; }
    }
  });
}

export function enablePhonePlay(root = document.body) {
  root.querySelectorAll("video").forEach(adopt);
  new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.type === "attributes" && m.target.tagName === "VIDEO") { if (m.target.dataset.dl !== "done" || LAPTOP.test(m.target.getAttribute("src") || "")) { m.target.dataset.dl = ""; adopt(m.target); } continue; }
      for (const n of m.addedNodes) {
        if (n.nodeType !== 1) continue;
        if (n.tagName === "VIDEO") adopt(n); else n.querySelectorAll?.("video").forEach(adopt);
      }
    }
  }).observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ["src"] });
}
