---
id: PLAN_003
created: 2026-12-02
status: OPEN (R5, R6 not started; runs alongside PLAN_004)
based_on: problem_statement v3
supersedes: PLAN_002
---
# Plan 003: Remote control of SSShots from a phone

## Status (2026-12-02)
| Phase | State |
|---|---|
| R0 Decisions | **Done** (2026-12-02): the user accepted all five recommendations; phone: Samsung Galaxy S25 Ultra (Android) |
| R1 Security | **Built** (2026-12-02): gate S met in tests and a browser run at phone size; checked over real Tailscale on 2026-12-02: the user set up Tailscale (access rule phone → laptop:443 only), Serve and pairing, and signed in from their S25 Ultra |
| R2 Job queue | **Built** (2026-12-02): gate Q met in tests (incl. a real render cancelled midway). The queue is the status drawer (top right, on every screen) rather than a separate page. One lane, by measurement: a CPU render beside the AI director made the director 3.4× slower (97 s instead of 28 s) and the render 18% slower, saving only 10 s in total |
| R3 Phone layout | **Built** (2026-12-02): gate P met in a browser at the S25 Ultra's size with real touch events, signed in through the phone port; editor state moved to the laptop. The tray sits right under the photo instead of sliding up. Opens and signs in on the user's own phone; a full editing session there is still to be tried |
| R4 Uploads from the phone | **Built** (2026-12-02): gate U met in tests (10) and in a browser at phone size (a dropped connection, leaving mid-file and continuing, a RAW file skipped, the same files again stored once, analysis queued and done). Waiting for the user's S25 Ultra: Android's picker (names, dates, location), a long 4K clip over mobile data |
| R5 Media and downloads | Not started |
| R6 Laptop operation, notifications | Not started |

## Objective
Control SSShots on the laptop from a phone, from anywhere (problem statement v3). The laptop does all the computing:
AI suggestions, previews and renders. The phone makes every decision and edit in the same web UI, and downloads the
finished videos. The phone can also send its own photos and videos to the laptop to start a new project or add to
one, and queue jobs on them. Access goes through two locks: a private network (Tailscale) and the app's own login.

## What Changed
PLAN_002 is built and was extended at the user's request (see its status table and `log.md`). The user now wants
to use the app away from the laptop. That changes the security model (until now the app trusted every request,
because only this computer could reach it), the job model (jobs live in memory and are lost on restart), and the
layout (built for a desktop screen). None of PLAN_002's work is undone.

## Where the app stands today (checked in the code, 2026-12-02)
These answer the requirements' "(verify)" items and show where the work is.

| Requirement | Today | Gap |
|---|---|---|
| R2 listen on 127.0.0.1 | **Already so** (`cli.py` `ui`, uvicorn `host="127.0.0.1"`) | If port 8765 is busy the app silently moves to 8766+; Tailscale Serve would then point at the wrong port |
| R3 login | None. Every request is trusted | All of R3 |
| R4 Host / CSRF | No Host check; `PUT`/`POST`/`DELETE` accept any origin | All of R4 (also protects the laptop today against DNS rebinding from a web page) |
| R5 Add folder | `/api/fs` lists **any folder on every drive**; `/api/fs/pick` opens Windows' folder window **on the laptop's screen**; `POST /api/inputs` accepts any path | Remote sessions must not use these as they are |
| R6 limits | `/api/{slug}/file` is confined to the project's output folder (`_inside`); directions and tune profiles write only inside the project's `config/` | `/api/docs` (API explorer) should be local only |
| R9 persistent queue | `ui/jobs.py`: one worker thread, jobs **in memory only**, ids restart at `j0001`, last 50 kept | Persistence, unique ids |
| R10 one GPU job at a time | One worker for everything, so GPU jobs never overlap (but neither do CPU jobs) | Optional CPU lane |
| R11 states, cancel, retry | `queued/running/done/failed`, log, start/end, error | No `cancelled`/`interrupted`, no cancel, no retry |
| R12 batch | One job per request | Batch endpoint and UI |
| R13 live status | Page polls `/api/jobs` every 2 s; one job's log streams by server-sent events | One event stream for the whole queue (cheaper on mobile data) |
| R14 never overwrite edits/exports | Jobs never write `overrides.yaml`; finals are copied to `history/` and never pruned; tour saves are guarded by an mtime conflict check (`edits.Conflict`) | A queued render uses the edits as they are **when it runs**, not when it was queued (see R2 design) |
| R16 finger editing | Frames are drawn and moved with pointer events (so touch partly works); handles are sized for a mouse | One-finger drag means both "draw" and "pan the photo"; handle size |
| R15 phone layout | Columns stack below 900-1200 px; no bottom navigation or slide-up tray | Real phone layout |
| R20 tiles | **Already so**: the photo is served as 512 px Deep Zoom tiles, cached for a day | None |
| R21 light previews | Previews are 540p, CRF 23, `+faststart` | A smaller phone version |
| R22 proxies | Clip proxies exist (15 fps, reduced size) | Check sizes on mobile data |
| R23 range requests | Videos are served with Starlette 1.10 `FileResponse` | Confirm Range/206 and caching in a test |
| R24 download/share | Exports list has play and delete | Download and share buttons |
| R30-R36 phone uploads | No upload at all: projects are folders on the laptop (`POST /api/inputs` takes a path). Inputs accepted: `.jpg .jpeg .png .heic .heif`, `.mp4 .mov .mkv`; analysis is incremental (only new files are processed); capture time comes from EXIF `DateTimeOriginal` | All of R4 |

## Approach
- **Keep one app.** No second server, no phone-only API. The phone uses the same pages and endpoints; work is done
  once, on the laptop (N2, N3).
- **Local or remote, decided per request.** Tailscale Serve forwards to 127.0.0.1, so the client address can't tell
  them apart. A request is *local* only when its Host is `127.0.0.1`/`localhost` **and** it carries none of the
  headers Serve adds (`Tailscale-User-Login`, `X-Forwarded-For`). Everything else is *remote*: it must log in and
  gets the remote limits. Anything able to send local requests already runs on the laptop, which is the trust level
  the app has today.
- **Remote mode is opt-in.** `ssshots ui --remote` (or `remote.enabled: true`) turns on the remote side: the allowed
  Tailscale host name, a fixed port (fail instead of moving to another port), the login. Without it the app behaves
  as now, plus the Host and CSRF checks, which are harmless locally.
- **Secrets outside the repo.** The login secret and sessions live in `%LOCALAPPDATA%\SSShots\remote.json` (only
  hashes), never in the project folder or Git.
- **Phone layout by CSS breakpoints and small JS changes**, not a separate page set, so laptop and phone stay in step.
- **Tests first for the locks** (N7): login, CSRF, Host, file limits and the queue get tests before the UI work.

## Phases

### R0 Decisions (the user)
Answer the five open questions at the end. The recommended answers are what the phases below assume.

### R1 Security (R1-R8, N1, N6)
- Middleware in `ui/server.py`, applied before every route:
  - **Host allowlist:** `127.0.0.1:<port>`, `localhost:<port>`, and the configured `<laptop>.<tailnet>.ts.net`.
    Anything else gets 400.
  - **CSRF:** every `POST`/`PUT`/`PATCH`/`DELETE` must carry an `Origin` matching the host (or, if a browser
    leaves it out, the custom header `X-SSShots: 1`, which the page's `api()` helper always sends and other sites
    can't send without a CORS preflight the app refuses). The session cookie is also `SameSite=Strict`.
  - **Login for remote requests:** a long random token (≥ 128 bits). The laptop shows it as a QR code
    (`ssshots remote pair`, or ⚙ on the laptop), the phone scans it once, and gets a cookie that is `Secure`,
    `HttpOnly`, `SameSite=Strict`, valid 30 days, renewed while used. Failed attempts: 5 per 15 minutes, then a
    wait. `ssshots remote reset` (or a button on the laptop) changes the token and ends every session: the way to
    cut off a lost phone. A page lists active sessions (device, last used) with *Sign out*.
  - **Remote limits:** remote sessions get 403 on `/api/fs`, `/api/fs/pick`, `/api/fs/pick/close` and `/api/docs`.
    `POST /api/inputs` from a remote session accepts only folders inside the configured `remote.photo_roots`
    (empty by default: then the phone works with existing projects only). The Add folder dialog shows those roots
    instead of the laptop's drives.
  - Deletes keep the confirmation the laptop has (R7); no new remote actions beyond SSShots' data (R6).
- `ssshots ui`: in remote mode a busy port is an error, not a silent move.
- **Setup guide** `docs/REMOTE.md`: Tailscale on both devices with 2FA, device approval, an access rule that lets only
  the phone reach only the app's port, key expiry, `tailscale serve --bg 8765`, pairing, losing the phone,
  firewall, BitLocker and screen locks, updates (section 6 of the requirements). Includes how to check that the app
  isn't reachable outside the tailnet.
- **Optional third check:** Serve tells the app which Tailscale account is calling (`Tailscale-User-Login`); the app
  can require it to be the user's own login (configured, not stored in the repo).
- **Gate S:** tests show: an unknown Host is refused; a cross-site `POST` is refused; a remote request without a
  session gets 401 on every API route but the login; the 6th wrong token waits; after a reset the old cookie fails;
  remote `/api/fs` is 403 and remote `POST /api/inputs` outside the roots is 400; local requests need no login and
  every existing test still passes. A manual check from the phone over Tailscale, and from a non-tailnet network
  (must not connect).

### R2 Job queue (R9-R14)
- Jobs stored in `out/_jobs/` (one JSON file per job, written atomically), ids from time plus a counter so they
  stay unique across restarts. History kept: the last 200 finished jobs, logs cut to their last 2,000 lines.
- On start: queued jobs resume in order; a job that was running when the app stopped becomes `interrupted`, with
  *Retry*.
- States: `queued, running, done, failed, cancelled, interrupted`. **Cancel** a queued job: removed from the queue.
  Cancel a running one: the `progress` callback raises `Cancelled` at the next step, and the ffmpeg encoder
  (`core/ffmpeg.py`, `Popen`) is terminated; the half-written file is discarded like any failed render, so no export
  or preview is replaced. **Retry** submits a copy with the same parameters.
- **Lanes:** a GPU lane (analyze, director, caption, suggest) runs one job at a time. Previews and renders encode on
  the CPU today (GPU encoding waits on a driver update), so they could use a second lane; first measure whether a
  render slows a director run on this laptop, and keep one lane if it does.
- **Edits frozen at queue time** (recommended, see Q5): a preview or render job copies the tour/montage edits it was
  queued with into its own record and plans from that copy, so later edits don't change a queued job. Needs
  `ops.plan` to accept the overrides as an argument instead of reading the file; the user's `overrides.yaml` is
  still never written by a job.
- **Batch:** `POST /api/jobs/batch` (e.g. *Suggest frames* for the photos ticked in the Library; *Render* several
  videos), one job per item, all visible in the queue.
- **Live:** one server-sent event stream `/api/jobs/stream` sends queue changes (new, state, progress); the page drops
  its 2 s polling. Phones reconnect when the browser wakes the page.
- A queue page reachable from every screen: what's running, what's next, done/failed with links to the result
  (suggestions tray, preview, exports list).
- **Gate Q:** tests: jobs survive a restart (queued resume, running becomes interrupted); cancel a queued and a
  running render leaves `final.mp4`, `history/` and `overrides.yaml` byte-identical (sha1 before and after); retry;
  batch of 3; at most one GPU job running at any time; a render queued before an edit renders the earlier edit.

### R3 Phone layout (R15-R19)
- Breakpoint at 600 px: one column, bottom navigation (Videos, Library, Queue, ⚙), touch targets ≥ 44 px, the
  suggestions tray as a bottom sheet that slides up, the settings tabs as a list.
- **Finger editing in the detail tour editor:** a *Draw* / *Move photo* switch, so one finger either draws a frame or
  pans, while two fingers always pinch-zoom (OpenSeadragon). Frame handles get a 44 px invisible grab area. Selected
  frame: *Fit to video shape*, *Delete* as buttons, not only keys.
- Reorder frames and suggestions with up/down buttons (drag on touch is error-prone in a scrolling list), plus drag
  where it works.
- Montage timeline: the lanes scroll sideways; pin, ban and reorder as buttons on the selected shot.
- **Move per-browser state to the laptop** (found in R2): the suggestions tray, the AI's versions, the detail tour's photo
  set and the chosen direction/model live in each browser's localStorage, so the phone and the laptop see different
  trays. They go into the project on the laptop (N2), with the same conflict check as `overrides.yaml`. (R2 already makes
  ideas from queued director jobs reach every device.)
- Same journey and plain language as the laptop (project, photo, suggestions, edit, preview, export).
- Optional: web app manifest and icons for *Add to home screen* (no offline editing, no caching of API data).
- **Gate P:** Playwright with Edge's phone emulation at the S25 Ultra's screen size (about 412 × 891 CSS pixels,
  and 384 wide for its smaller display-size setting; touch): the whole journey on a test project (open
  a photo, accept two suggestions, draw a frame, move and resize it, reorder, change video shape, queue a preview,
  play it, find the export, download it). Screenshots for the user, with their files untouched (writes intercepted,
  sha1 compared). Then the user tries it on their S25 Ultra, in Chrome
  (and Samsung Internet if they use it).

### R4 Uploads from the phone (new requirements R30-R36, added 2026-12-02)
The user wants to use the phone's own photos and videos for new jobs. They are copied to the laptop, which stays the
only place they're processed (N2, N3); nothing goes anywhere else (N6).
- **R30 Choose on the phone:** *New project from phone* and *Add from phone* (in a project) open Android's photo
  picker (`<input type="file" multiple accept="image/*,video/*">`), several items at once.
- **R31 Where they land:** a folder on the laptop per project, under `remote.upload_root` (default
  `%USERPROFILE%\Pictures\SSShots from phone\<project name>`). That root counts as an allowed photo root, so the
  phone can add it without any other laptop folder being open to it. An existing file is never overwritten: a name
  already taken with different content gets a suffix; the same content is skipped.
- **R32 Big files on mobile data:** S25 Ultra videos can be several GB (4K/8K, 10-bit HDR). Uploads go in chunks
  (8 MB) that resume where they stopped after a dropped connection or a reload; the page shows per-file and total
  progress and asks before starting on mobile data above a size the user sets (Chrome on Android reports the
  connection type). The page keeps the screen on while uploading (Screen Wake Lock), because Android stops a web
  page's uploads once it's in the background; leaving and coming back continues where it stopped.
- **R33 Checks on the laptop:** only for logged-in sessions; file names cleaned (no folders, no `..`, Windows'
  reserved names); only the accepted extensions, and the content must match (Pillow / ffprobe open it) before the
  file is kept; a size limit per file and a free-disk check before each upload (keep at least 10 GB free); partial
  files live in a separate `.partial` folder and are removed after 48 h.
- **R34 Then queue:** when an upload batch finishes, an *analyze* job for that project is queued automatically
  (incremental, so only the new files); from there the usual jobs (suggestions, previews, renders) can be queued,
  also in batch.
- **R35 Phone formats:** HEIC or JPEG photos (including Samsung's Ultra HDR JPEGs and motion photos, used as
  stills), HEVC or H.264 videos with 10-bit HDR10+ (already tone-mapped by the proxy step). Expert RAW (`.dng`) isn't
  an accepted input: skipped with a plain message. 8K clips work but take long to analyse; the page says so.
- **R36 Keep the capture time:** the order of a trip depends on EXIF dates. Check on the S25 Ultra that the files
  arrive byte-for-byte as on the phone (Android's picker can remove location and, for some apps, convert HEVC); if
  dates or location are lost, say so in the project and fall back to the file's own date.
- **Gate U:** tests: a 3-chunk upload interrupted after chunk 2 resumes and the file's sha1 matches; a name with
  `..\` lands inside the project folder; a `.exe` renamed `.jpg` is refused; an existing file isn't overwritten;
  the same file sent twice is stored once; a full disk is refused before writing; a non-logged-in upload gets 401;
  an analyze job is queued when the batch ends. Then on the user's S25 Ultra: a handful of photos and one long 4K
  clip over mobile data, interrupted once, analysed and toured.

### R5 Media and downloads (R20-R25, N4)
- Photo: tiles already; check the first view loads only a few tiles and thumbnails stay small.
- Previews: an extra phone version (360p, about 0.8 Mbit/s) made after each preview when remote mode is on, picked by
  the page on small screens; the laptop keeps 540p.
- Clip proxies: measure size per minute; if needed a smaller remote proxy.
- Range and caching: test `Range` → 206 on videos; `Cache-Control` and `ETag` for media that doesn't change
  (tiles, thumbnails, exports), `no-cache` for pages and data, as now.
- Exports list: *Download* (`Content-Disposition: attachment`, original file) and *Share* (Web Share API with the
  file where the phone supports it; otherwise download, then share from the phone's gallery).
- Optional (Q4): a smaller copy of each final (720p, about 4 Mbit/s) for quick sharing, made after the final render,
  kept and deleted with it.
- **Gate M:** on a throttled "4G" profile in Playwright (about 9 Mbit/s, 100 ms): pages under 3 s, the editor's first
  view under 5 s, a preview starts playing under 5 s; a download interrupted and resumed finishes intact (same sha1).

### R6 Laptop operation and notifications (R26-R29)
- **Auto-start:** a Task Scheduler task at logon, as the normal user (never administrator), made by
  `ssshots remote autostart on|off`. Starts the app with `--remote --no-browser`.
- **Stay awake:** while jobs are queued or running *and* the laptop is on mains power, ask Windows not to sleep
  (`SetThreadExecutionState` with `ES_SYSTEM_REQUIRED`, not `ES_DISPLAY_REQUIRED`, so the screen still locks).
  Released when the queue is empty. Documented: closing the lid still sleeps unless Windows' lid setting says
  otherwise when plugged in.
- **Status page** (also at `/api/status`, login required remotely): app version, remote mode, Tailscale name, queue
  running, GPU in use, last job, disk space. A log file of starts, logins (success/failure) and jobs.
- **Notifications (Q3, later):** Web Push needs a service worker and goes through the phone browser's push service
  (Google's or Apple's), encrypted end to end. The message would say only "Render finished" or "Suggestions ready",
  no photo names. Only if the user wants it.
- **Gate O:** after a reboot and login, the app is reachable from the phone without touching the laptop; a queued
  render finishes with the laptop left alone on mains power; the lock screen still appears.

## Assumptions
- Tailscale's free plan, Serve on Windows and HTTPS certificates for the tailnet name work on this laptop.
- The phone is a Samsung Galaxy S25 Ultra (Android). Chrome there supports pointer events, server-sent events, the
  Web Share API with files, Screen Wake Lock and the connection type; Samsung Internet is checked too.
- The laptop is plugged in and left on (lid open, or lid set not to sleep on mains) while used remotely.
- One user, one or two devices at a time. Simultaneous edits of the same photo from laptop and phone are caught by
  the existing conflict check, not merged.

## Risks
- **A mistake in the local/remote test would skip the login.** Mitigation: default to remote; tests for each header
  combination; the Host allowlist; Tailscale's access rules as the second lock.
- **Touch editing on OpenSeadragon** may fight the browser's own gestures. Mitigation: the Draw/Move switch,
  `touch-action` rules, testing on the user's phone early in R3.
- **Cancelling inside a running model** (the director) can only happen between steps, so a cancel may take seconds.
- **The laptop sleeping or losing its network** makes the app unreachable; the phone can only show "laptop
  unreachable". The status page and docs make this visible.
- **Frozen edits (Q5) need a change in `ops.plan`**, the same code the CLI uses; byte-identical plan tests guard it.
- **Mobile browsers pause background pages**: live updates stop until the page is opened again, then catch up.
- **Uploads over mobile data** are slow for long videos and stop while the browser is in the background.
  Mitigation: resumable chunks, the screen kept on, a warning before large uploads on mobile data.
- **Uploaded files are parsed by Pillow and ffmpeg** on the laptop. They come only from logged-in sessions (the
  user's own phone) and are checked before being kept.
- **Web Push** would send a small, encrypted message through Google's or Apple's servers (tension with N6), hence
  optional.

## Out of Scope
- Editing while the laptop is off or unreachable (offline bundles, sync, conflicts). The queue and edits keep
  plain files and job records, so this can be added later.
- Rendering on the phone; a native phone app; background upload while the browser is closed (would need a native
  app); automatic sync of the phone's gallery.
- Opening router ports or any public address; any cloud service except Tailscale's coordination (and, only if
  chosen, the phone's push service).
- Several users or accounts.

## Decisions (R0, 2026-12-02: the user accepted all five recommendations)
1. **Login on the laptop itself?** Recommended: only for remote requests; the laptop stays as it is today.
2. **Token or password, session length?** Recommended: a random token paired by QR code, sessions of 30 days renewed
   while used, a reset that ends all sessions.
3. **Notifications in the first version?** Recommended: no; the queue page and its live status first.
4. **A smaller shareable copy of each final?** Recommended: yes, optional, off by default.
5. **Remote Add folder, and queued edits.** Recommended: remote Add folder only inside the folders listed in
   `remote.photo_roots` (none by default, so existing projects only); and a queued preview or render keeps the edits
   it was queued with.
