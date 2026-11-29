// Shared editor shell for every video (Detail tour, Montage): one header with the way back, what the video is,
// whether it's up to date, and the two output actions; the canvas in the middle; the details on the right; the
// sequence (frames or shots) along the bottom.

export function editShell(esc, { title, subtitle = "" }) {
  return `
  <div class="editor">
    <header class="ed-head">
      <a class="crumb" href="#/videos" title="All videos">‹ Videos</a>
      <h1>${esc(title)}</h1><span class="muted ed-sub">${esc(subtitle)}</span>
      <span class="vstatus" id="ed-status" hidden></span>
      <span class="spacer"></span>
      <span class="save-state" id="dirty" aria-live="polite"></span>
      <span class="row" id="ed-tools" style="gap:6px"></span>
      <button id="ed-export" title="Full-quality video">Export final</button>
      <button id="ed-preview" class="primary cta" title="Quick 540p video with your latest changes">▶ Update preview</button>
    </header>
    <section class="ed-main" id="ed-main"></section>
    <aside class="ed-side panel" id="ed-side"></aside>
    <section class="ed-bottom" id="ed-bottom"></section>
  </div>`;
}

// Show the video's status (from /videos) in the header.
export async function showStatus(api, slug, stream) {
  const el = document.getElementById("ed-status");
  if (!el) return null;
  const card = (await api(`/api/${slug}/videos`)).find((v) => v.stream === stream);
  if (!card?.exists) { el.hidden = true; return card; }
  el.className = `vstatus ${card.status}`; el.textContent = card.status_text; el.hidden = false;
  return card;
}

// Run `fn` with `btn` showing progress; every output button is disabled meanwhile.
export async function busy(btn, text, fn) {
  const label = btn.textContent, all = document.querySelectorAll("#ed-preview, #ed-export");
  all.forEach((b) => (b.disabled = true));
  btn.setAttribute("aria-busy", "true"); btn.textContent = text;
  try { return await fn(); } finally {
    if (btn.isConnected) { all.forEach((b) => (b.disabled = false)); btn.removeAttribute("aria-busy"); btn.textContent = label; }
  }
}
