// Phone sign-in (PLAN_003 R1). A pairing link carries the code after "#t=", which never reaches the server's logs.
(() => {
  const msg = document.getElementById("msg");
  async function signIn(token) {
    msg.textContent = "Signing in…";
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json", "X-SSShots": "1" },
                                          body: JSON.stringify({ token }) });
    if (r.ok) { location.replace("/"); return; }
    let detail = r.statusText;
    try { detail = (await r.json()).detail || detail; } catch { /* not json */ }
    msg.textContent = detail;
  }
  document.getElementById("login-form").addEventListener("submit", (e) => {
    e.preventDefault(); signIn(document.getElementById("token").value.trim());
  });
  function fromLink() {  // a pairing link, opened fresh or while this page was already open
    const t = new URLSearchParams(location.hash.slice(1)).get("t");
    if (t) { history.replaceState(null, "", "/login.html"); signIn(t); }
    return !!t;
  }
  window.addEventListener("hashchange", fromLink);
  (async () => {
    if (fromLink()) return;
    if (location.hash) history.replaceState(null, "", "/login.html");  // (a page's address kept by the redirect here)
    try {  // opened from another app, the cookie isn't sent on the first page: check again from here
      const s = await (await fetch("/api/session")).json();
      if (s.signed_in) location.replace("/");
    } catch { /* stay here */ }
  })();
})();
