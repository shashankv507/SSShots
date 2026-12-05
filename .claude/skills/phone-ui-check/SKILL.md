---
name: phone-ui-check
description: Check SSShots' web UI the way the user's phone sees it (an Android phone over Tailscale, signed in) with a headless browser, without changing the user's data. Use after changing anything in src/ssshots/ui/static or the phone/remote endpoints, or when asked for a screenshot of the phone view.
---

# Phone view check

## Setup

1. Start a test server on a scratch project (see the `ssshots-safe-run` skill): its own `--project-dir`, ports
   such as 8797 (laptop) / 8798 (phone), `--remote --no-browser`, `SSSHOTS_REMOTE_DIR=<scratch>/rstate`.
   Never test against the user's app on 8765/8766 unless only reading.
2. Python Playwright with Edge, phone-sized:

```python
from playwright.sync_api import sync_playwright
import os; os.environ["SSSHOTS_REMOTE_DIR"] = SCRATCH_RSTATE
from ssshots.ui.remote import RemoteStore
PHONE = dict(viewport={"width": 412, "height": 891}, device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme="dark")
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_context(**PHONE).new_page()
    pg.goto(f"{PHONE_URL}/login.html#t={RemoteStore().pair()}"); pg.wait_for_url(f"{PHONE_URL}/")   # sign in
```

3. Pointing at a real project (read-only)? Intercept writes so nothing is saved:

```python
pg.route("**/api/**", lambda r, q: r.fulfill(status=200, body="{}", content_type="application/json")
         if q.method in ("PUT", "POST", "DELETE") and "/login" not in q.url else r.continue_())
```

   (A `{}` reply can cause harmless "Cannot read properties of undefined" toasts in screenshots.)

## What to check

- Console errors (`pg.on("console", ...)` for type "error").
- The bottom bar (`#tabbar`: Videos, Library, Jobs, More) stays visible and nothing ends up behind it.
- Videos on the phone show "▶ Play" and download before playing (`phoneplay.js`); slow mobile data can be
  emulated with CDP `Network.emulateNetworkConditions` (latency 150 ms, 2 Mbit/s).
- Uploads: use small generated files; for resume tests a file above 8 MB (one piece) is needed.
- Web Share (`navigator.share`) doesn't exist in headless Edge: stub it in `add_init_script` and assert what
  would be shared (file names, types); real sharing can only be tried on the user's phone.

Save screenshots in the scratchpad (`<scratchpad>/phone/`) and send the useful ones with SendUserFile. Close the
browser and stop your own server PIDs afterwards.
