---
active_plan: plan_006
updated: 2026-12-06
state: plan-002-built-and-extended
---
# Architecture: Current State

**Status:** PLAN_001 (MVP) and PLAN_002 (UI-1..UI-4) are built, then extended at the user's request: workflow-based UI,
tour controls, video formats, AI director, directions, frame sizes, whole-photo framing, exports, folder dialog.
**Now:** PLAN_004, Instagram posts (I1 post kit, I3 place, I2 AI captions and carousel, I4 music built; I5 publishing deferred: posting via the phone's Share button). **Also open:** PLAN_003, remote control from a phone, with uploads from the phone (R1 phone sign-in, R2 job queue, R3 phone layout, R4 uploads from the phone built; R5 light media and downloads next). **Also:** PLAN_006, video stabilisation (built 2026-12-06). **Open:** gate G1 (the user's labels). Gate G2 was met on real photos. User guide: `docs/USAGE.md`.

## Key design points (AI director, directions, frame sizes)
- **One approach, many directions.** A direction is a text file of parts; `parse_brief` gives each step only its own parts.
  SEARCH (parts|whole) and ORDER (hide|best) switch between the two search and ordering methods.
- **The model's word is checked.** Details are named again from a blind full-resolution close-up and re-pointed; a guess
  test measures what each gives away. Its self-rated clarity and 1–5 ratings proved useless.
- **The model can't search by size** (it boxes objects whatever it's asked), so close frames come from its search and
  medium/wide ones from windows picked by the CLIP aesthetic + interest scorer (reusing the quick scan's scores).
  Bands are shares of the largest video-shaped view: close 8–25%, medium 25–50%, wide 50–85% (`director.BANDS`).
- **Ranking** is within a size: three shuffled side-by-side comparisons averaged (one comparison moved a frame up to 9 of
  10 places), half the weight to the aesthetic scorer; `unsure` marks disagreement.
- **Searches are cached** by photo, model and only the direction parts that shape them (`search_key`); medium/wide by photo,
  model and aspect. Change the cache key's number when a search changes.
- The director is kept warm between its own actions; any other model's pass unloads it first.

## Key design points (Detail Tour framing and the editor)
- The strip is exactly what plays (`mode: manual`); suggestions live in a tray in the browser and never play by themselves.
- The reveal shows the whole photo by default (`blurfill`); padding appears only where a frame or the reveal asks for it
  (`camera_frames` caps the view halfway through a move). The whole photo is held still at the end.
- A frame may have any shape; the camera uses the smallest video-shaped view that contains it, padded if necessary.
- Nesting and nearness rules count only between frames of one size; automatic tours take sizes in turn, close to wide.
- Moves with no rest between them are one flowing path (`camera.flow`, stored as a key per frame): at rest only at its ends,
  exact on every frame, limited in speed and acceleration.
- With cuts each frame stays at least 0.4 s (`MIN_CUT_REST_S`), so 0 seconds per frame never flickers.

## Key design points (phone access, PLAN_003 R1)
- `ssshots ui --remote` serves the same app on two 127.0.0.1 ports; Tailscale Serve forwards only to the second.
  **Every request on that port is a phone request**, and so is any request carrying a proxy header (`Tailscale-User-*`,
  `X-Forwarded-*`, `Forwarded`) on either port, so Serve pointed at the wrong port still meets the login.
- One middleware (`server.guard`): Host allowlist (127.0.0.1/localhost, plus the Tailscale name for phone requests);
  changes (`POST/PUT/PATCH/DELETE`) need `X-SSShots: 1` (sent by `api()`), no cross-site `Sec-Fetch-Site`, and a
  matching `Origin` when present; phone requests need a session cookie (`HttpOnly`, `Secure`, `SameSite=Strict`) except
  for the login page; `/api/fs*`, `/api/remote*`, `/api/docs`, `/openapi.json` are laptop only.
- Phone limits on paths: `POST /api/inputs` only inside `photo_roots`; job `style`/`labels`/`set.music` and saved
  profiles' `music` only inside the project (`phone_paths_ok`).
- Ports are fixed in remote mode (no silent move to a free port).

## Key design points (phone layout, PLAN_003 R3)
- Editor state that must be the same on every device lives on the laptop: `ui/uistate.py` (whitelisted keys
  `tour_set`, `direction`, `photo.<id>.{tray,seen,versions.<direction>}`, one JSON file each in `out/<folder>/ui_state/`)
  and `static/shared.js` (loaded when a screen opens, read synchronously from memory, saved 400 ms after a change; a load
  never replaces a value not saved yet; browser localStorage copies are migrated once). Display preferences stay local.
- One CSS breakpoint (640 px): bottom tab bar, editors as one column (photo, strip, side panel), the selected frame's
  bar under the photo (`#frame-bar`), photo area sized to the video's shape (`fitOsdToPhone`).
- Touch: `.draw-layer` has `touch-action: none`; a second finger cancels drawing. Dragging the selected frame by touch
  turns OpenSeadragon's `dragToPan`/`flickEnabled` off for that finger (restored after the lift has reached OSD, else it
  flicks); a second finger anywhere puts the frame back and lets OSD pinch. Handles get a 44 px grab area on coarse
  pointers. Fixed on the way: pressing the selected frame re-selected it, which redrew it and lost every drag (mouse too).
- Web app manifest and icons are open before sign-in (browsers fetch them without the cookie).

## Key design points (frame order, PLAN_005)
- `streams/frame_order.py`: `FrameSet` (canonical order by box, centres/sizes over the photo's longer side, travel =
  `vwn_length` of the views showing the boxes), 15 strategies in `STRATEGIES` (key -> family, name, function), path
  quality `quality()` (Q from T travel/shortest, X crossings, B sharp turns + against-the-line moves scaled by
  elongation, K turning, J largest hop, Zc zoom churn; `Q_WEIGHTS`), `match()` (descriptors -> fits per family, each
  family's best variant by Q, score 0.6 F + 0.4 Q/100, same orders merged, >= 0.35, top 3, reasons that claim a
  pattern only when its fit >= 0.5, the user's order scored with its parts and up to 2 matches). Smooth = Held-Karp
  (<= 12 frames) or nearest neighbour, then 2-opt on travel + 0.15 turning + 2 per crossing.
- `GET /api/frame-orders`, `POST /api/{slug}/tour/{id}/orders {frames, aspect, key}`; editor (Frame tab, under All frames;
  moved there from the Video tab at the user's request): Order drop-down (Auto: top 3 picks, each strategy), Get orders (on demand; stale when the frame set changes), cards with an SVG map, score
  bar and breakdown, Your order first; tapping one reorders `spec.frames` matched by box, `order: keep`, saved.
- Rests are found by `social/carousel.dwells()` (same centre, reached linearly: holds and push-ins); the carousel and
  the music sync share it (before, only exact holds counted, so push-in tours had no stops to sync or cut).

## Key design points (Instagram post kit, PLAN_004 I1)
- `social/post.py` + `social/places.py` + `static/post.js`; endpoints `GET/PUT /api/{slug}/post/{stream}/{export_id}` and
  `.../cover?t=` (one frame, FFmpeg). The kit: ffprobe of the export -> `checks()` (shape via `ASPECTS` within 2%,
  3 s-15 min, >3 min warn, 1080 short side, 23-60 fps, H.264/AAC, 300 MB API limit) with verdict reel/feed/wide.
- Place: `places.nearest()` = k-d tree on unit vectors over `reverse_geocoder`'s rg_cities1000.csv (loaded once, ~1 s),
  country names from `social/countries.py`; "near" past 2 km, no town past 25 km. Tours use the first photo with GPS,
  montages the most common place. Month only when `time_confidence >= 0.5`.
- Caption template = tour story + "📍 place · Month YYYY"; hashtags = place parts + #photowalk #travelphotography, max 5
  (Instagram's app limit since Dec 2025). Drafts in `out/<slug>/instagram/<stream>_<id>.json`, validated
  (`clean_draft`: 2200 chars, 5 tags, tag syntax); the page autosaves (600 ms) and never touches overrides.yaml.
- Share: two taps (download via `phoneplay.fetchVideo`, reusing a played copy; then `navigator.share({files})`, since
  the share sheet needs a fresh tap); the caption goes to the clipboard first (Instagram ignores shared text).
- 9:16 version: the page queues plan (`photos`, `set.aspect=9:16`; montage: its last plan settings) + render, then opens
  the new export's kit. "Fit frames for 9:16 first" sets the editor's format and tour set.

## Key design points (music, PLAN_004 I4)
- `social/music.py`; `GET/POST /api/{slug}/post/{stream}/{id}/music`, `GET /api/music/file` (listen). Licences from
  `music/README.md`'s table (file in backticks; CC BY or a credit cell = credit needed); tracks without a row are
  listed but refused (409).
- Feel per track (cached `music_feel`): tempo and first downbeat from `analyzers/music.py`, busyness = librosa onsets
  per second over 120 s; pace calm (<3 onsets/s, or <90 BPM and <4), lively (>=135 BPM, or >5.8 onsets/s at
  >=105 BPM), else steady (`music_feel` v2; v1 used tempo alone and called sparse 120 BPM "Screen Saver" lively). Video pace = tour stops or montage shots per minute (<10 calm, >24 lively). Score = tempo gap to the
  pace's typical tempo (half/double time allowed) + pace mismatch + shorter-than-video.
- Versions: silent = `-c:v copy -an`; with music = video copied, track from its first downbeat (<15 s), afade in
  0.4 s / out 2 s, loudnorm -14 LUFS TP -1.5, the video's own sound at 0.35 under it (amix). Measured 0.9 s for a
  16.5 s tour, -14.1 LUFS. Listed in `instagram/music/<stream>_<id>.json`; the draft keeps the chosen `video`.
- The chosen version drives the page's player, Download and Share; its credit goes into the copied caption (not the
  carousel's).
- `social/sync.py` + job `post_sync` (`ops.post_sync`, tours only): anchors = every hold's edges + item edges from the
  export plan; each snaps to the nearest beat within half a beat, keeping order and >= 50% of every gap; frames
  between anchors map piecewise-linearly (camera keys, mattes f0/f1, dissolves f, dur_f). The music start is the one
  of the first 8 downbeats with the least total shift, an anchor left off a beat costing a full beat. The track goes
  into the plan's `audio_tracks` (role music, absolute path, fades 0.4/2 s, `audio_mode=music`) and `render_plan`
  renders to `instagram/music/<stream>_<id>__<track>_synced.mp4` (+ `_plan.json`); listed as a `synced` version.
- `social/music_get.py` (`GET /api/music/find`, `POST /api/music/get`): incompetech `pieces.json` (cached 7 days;
  pace -> feel words + BPM range; dark moods only when searched; nearest 3 min first) and Openverse audio with
  `source=jamendo&license=by,cc0&length=medium,long` (single words: Openverse matches all words). Get re-looks the
  track up at the source by id (licence/credit never from the page), refuses a title already in the README (409),
  downloads (<= 60 MB, FFprobe: audio, 20 s-15 min) to a new name and inserts the row inside the README's table.

## Key design points (AI captions and carousel, PLAN_004 I2)
- `social/words.py` + job kind `post_words` (`ops.post_words`): facts = frame names parsed from the export plan's
  reasons + the tour story; image = the tour photo's master (1024 px) or a numbered sheet of up to 6 photos/clip frames
  (clips: an FFmpeg frame from the middle of the part used). One `Director.ask` (Qwen3-VL, stays warm), JSON
  {story, detail, question, tags}; `clean()` drops options with digits not in the facts or banned clichés, strips
  hashtags from the text, sanitises tags (max 5). Saved to `instagram/<stream>_<id>.ai.json` (shown on the next visit
  even if the page that asked is gone). Measured: 35 s load + 9 s writing on the 3050 Ti.
- `social/carousel.py` (`POST .../carousel`, tours only): stops = consecutive equal camera keys of the export plan
  (reveal-wide windows skipped); each becomes a 4:5 box of the window's area around its centre, at least 85% of its
  width/height, clamped inside the photo; cut from the master, 1080x1350, q92; then the whole photo on a blurred
  copy. `slides.json` kept; soft = < 0.8 master px per output px. Max 20.
- Page: AI options with "Use this" (keeps the 📍 line); AI tags join the suggestion chips; carousel grid with
  tick boxes; share = two taps (fetch the chosen JPEGs, then `navigator.share({files})`).

## Key design points (place, PLAN_004 I3)
- No GPS in the export's photos: `places.suggestions()` groups the folder's other assets with GPS by offline place name,
  closest capture time first (only trusted times count), returned as `nearby`; the page offers them, never auto-fills
  (user, 2026-12-05: no AI place guesses).
- `social/osm.py` (`POST /api/{slug}/post/{stream}/{id}/exact`, only on the button): Nominatim reverse (zoom 16, the
  area) + Photon reverse (limit 15, radius 0.3 km, named places; roads, shops, most amenities dropped); Overpass (two
  servers) only if Photon fails; position rounded to 4 decimals; one request per second; generic User-Agent; cached
  in `.cache/places/`. Overpass's main server was at capacity and its mirrors broken on 2026-12-05, hence Photon first.
- Drafts keep the place's lat/lon/file/minutes so Find exact place still works after a reload.

## Key design points (uploads from the phone, PLAN_003 R4)
- `ui/uploads.py` + `static/upload.js`. Protocol: `POST /api/{slug}/uploads` {name, size, modified} gives an id derived
  from (target folder, name, size, phone date), so announcing the same file again after a reload or restart returns
  how much the laptop has; `PUT /api/{slug}/uploads/{id}?offset=N` appends one piece (<= 16 MB; a wrong offset gets
  409 with `received`); the last piece checks and keeps the file; `POST /api/{slug}/uploads/finish` queues one analyze
  job (not twice while one waits) and reports missing capture dates/locations (exiftool).
- Kept only after checks: cleaned name (last part, no reserved/hidden names), accepted extension and real content
  (Pillow verify / ffprobe video stream), size limit and free disk (10 GB stays free), same content in the folder =
  not stored again (sha1 over same-size files), taken name = ` (n)` suffix; `os.utime` to the phone's date.
- Where: `upload_root` (remote.json, default `Pictures/SSShots from phone`) holds one folder per project made from the
  phone; such folders are listed as projects even before analysis (`Registry` extra) and count as allowed photo roots.
  A laptop project gets `<input>/From phone/`. Pieces: `<target>/.ssshots-partial/` (hidden: the scanner skips it),
  removed after 2 days.
- The page sends one file at a time, keeps a screen wake lock while sending, retries with backoff after a network error
  (re-asking the offset), and asks before a large send on mobile data (`navigator.connection.type`).

## Key design points (job queue, PLAN_003 R2)
- `ui/jobs.py`: one worker thread (so one GPU model at a time); each job is a JSON record in `out/_jobs/` (atomic writes:
  on every state change, and at most every 2 s for log lines; logs capped to 2,000 lines; 200 finished jobs kept). On
  start, queued jobs resume in order, running ones become `interrupted`. Ids: `j<date>-<time>-<n>`.
- Cancel: `core/cancel.py` (a thread-local token; `Cancelled` derives from BaseException so skip-this-file handlers
  don't swallow it), checked by job progress messages, `FrameWriter.write` and `tools.run` (Popen polled every 0.25 s,
  killed on cancel). Renders write to `.part` files and swap at the end, so a cancelled render replaces nothing.
- Frozen inputs: a plan job copies `overrides.yaml` at submit (`Workspace.overrides_file`), a preview/render job copies
  `edit_plan.json` (`ops.render(plan_path=)`) unless a plan job for the same video is still queued ahead. Copies are
  deleted when the job ends; retry takes fresh copies.
- Live: `GET /api/jobs/stream` (SSE) sends every job, then changed jobs about once a second, compact (no results, small
  params only). Batch: `POST /api/jobs/batch`. The tour editor adds ideas from finished director `propose` jobs for the
  photo once (job ids remembered per photo), so a batch from the Library reaches the suggestions on any device.

## Key design points (exports)
- ffmpeg writes `final.mp4` in place, so a render counts as complete only when its report is at least as new as the video.
- Each complete final gets its own copy in `history/` right away and is never pruned; previews keep 3. Export id = timestamp
  of the video; deleting an export also removes `final.mp4` when it's the same one, so it can't come back.

## Key design points (Phase 5)
- Sound is planned, not improvised: every clip-sound piece and the music (with its gain envelope) are AudioItems in
  edit_plan.json, so they can be inspected and overridden; the mixer only executes the plan.
- Mixing happens in numpy at 48 kHz (sample-accurate fades and envelopes); FFmpeg normalises loudness once.
- Cut frames come from cumulative snapped times, so frame rounding never drifts a cut off its beat.

## Key design points (Phase 4)
- Assembly runs every segment and join on a 1/fps timebase with pts = frame index: frame-exact timelines
  (required for Phase 5 audio). Clip segments are padded (`tpad`) and cut with `-frames:v` to exact length.
- Selection value = λ·quality − (1−λ)·3·max-similarity − moment over-quota penalty; hard rules: near-duplicate,
  photo share, ≤2 photos in a row (both relax when clips run out), ≤2 windows per clip ≥3 s apart.

## Key design points (Phase 3)
- Camera state is (cx, cy, w) in source display px: plans are resolution-independent; preview = same plan at 540p.
- The planner samples each segment exactly as the renderer will (`camera_frames`) and stretches it until pan
  speed and zoom rate are within limits; `rho` and `min_native_ratio` travel in `plan.meta.params`.
- Pixel budget per detail: `box_w × master/src ÷ k_eff ÷ out_w ≥ min_native_ratio` (0.8).

## What exists
| Module | Role |
|---|---|
| `core/tools.py` | Binary lookup (PATH + winget dirs), UTF-8 subprocess runner |
| `doctor.py` | Machine checks (tools, codecs, GPU, packages, disk) for `ssshots doctor` and the UI's System check |
| `core/capabilities.py` | Probes encoders (real test encode), filters, HLG tonemap → `.cache/capabilities.json` |
| `core/ffmpeg.py` | `ffmpeg()` (filter graphs via `-/filter_complex <file>`), `ffprobe_json()`, `encoder_args()` (NVENC or libx264 from capabilities), `BT709_SETPARAMS` |
| `core/hashing.py` | Asset id = xxh3_128(size + first/last 4 MiB); `FileRegistry` (size, mtime_ns) fast path in `.cache/files.json` |
| `core/cache.py` | `AnalyzerCache`: `.cache/assets/<id[:2]>/<id>/<analyzer>@<ver>-<params8>.{json,npy}`, `get_or_compute`, `media_path` |
| `core/io.py` | Atomic writes |
| `core/config.py` | `StyleConfig` (strict pydantic) from `config/default_style.yaml` ← user style ← dotted overrides |
| `core/timebase.py` | Rational rates, frame↔second conversion, `ProxyMap` (proxy↔source time) |
| `core/schema.py` | `Asset`, `Window`, `ROI`, `MediaIndex`, `EditPlan` (`VideoItem`, `AudioItem`, `CameraKey`), JSON Schema export |
| `core/overrides.py` | `overrides.yaml` (ban/pin/order/tour/roi/duration), parsed as strings so id prefixes are kept intact |
| `core/decisions.py` | `DecisionLog` JSONL per stage; `read_decisions` |
| `core/models.py` | `gpu_model()`: one model resident at a time, peak VRAM logged, 3.5 GB hard limit; `keep_warm` leaves the AI director loaded until another model's pass |
| `analyzers/director.py` | AI director (Qwen3-VL 4B/2B, 4-bit): directions (`parse_brief`, `search_key`), `explore` + `verify` (parts), `compose` (whole), `wider` (medium/wide windows), `name_scenes`, `rank_frames`, `treatments` (versions), `propose`, `find`, `name_boxes` |
| `core/workspace.py` | Paths: shared `.cache/`, per-input `out/<slug>/` (media_index, logs, overrides, streams) |
| `ingest/scanner.py` | Discover → identify (parallel hashing) → incremental `assets.json`; duplicate-file and moved-file handling |
| `ingest/metadata.py` | Batched exiftool + ffprobe + PIL header: display dims/rotation, HDR, bit depth, VFR (packet spacing), audio, origins, device id, GPS, `time_utc` with source + confidence |
| `ingest/images.py` | HEIC registration, EXIF transpose, ICC → sRGB, fast JPEG draft decode |
| `ingest/proxies.py` | Video proxy (960 px, 15 fps CFR, HDR tonemapped, bt709), 16 kHz WAV, 1024 px photo proxy + thumb, on-demand 6144 px master |
| `analyzers/photo_quality.py` | Cached metrics (tile-p90 sharpness, clipping, pHash) → verdicts (low_resolution, blurry, over/underexposed, burst `duplicate_of`) |
| `analyzers/video_quality.py` | Cached per-frame matrix (luma, edges, sharpness, LK+affine camera motion, subject motion, HSV-histogram scene distance) → shots, each shot stabilised first (PLAN_006), shake (0.15 s, rejects) and sway (0.5 s, scores only), trims, pocket runs, 0.5 s cells, scored windows, verdicts |
| `analyzers/audio_basic.py` | 10 Hz RMS envelope, transient peaks, Silero VAD speech segments |
| `ingest/analyze.py` | Orchestrator; `write=False` mode for sweeps |
| `report/contact_sheet.py` + template | Self-contained HTML: thumbnails, verdict, reason chips, per-clip timeline (cells, trims, cuts, kept windows), filters |
| `eval/quality.py` | labels.yaml init (pre-filled), agreement/confusion/reason accuracy, threshold sweeps |
| `analyzers/vision_models.py` | Florence-2-base (fp16) object boxes; CLIP ViT-B-32 + LAION aesthetic head; prompt lists |
| `analyzers/rois.py` | Detail candidates in output aspect (windows, saliency peaks, Florence boxes) scored by detail/saliency/interest/aesthetic + effective-resolution factor k; cached per photo + aspect |
| `renderers/camera.py` | Eases, `VWNPath` (van Wijk–Nuij), `sample`, `clamp_view`, `camera_frames`, `motion_stats` |
| `streams/detail_tour.py` | Photo choice, `user_frame` (any shape, sharpness), `select_details` (budget/overlap/zoom, sizes in turn), `order_details` (shortest vWN path), `build_camera` (speed-limited; push/hold/pull, swoop/glide/cut), reveal mode and padding, mattes and dissolves, plan + `media_index/rois/<id>.json` |
| `renderers/frames.py` | `PhotoFrameRenderer`: trilinear pyramid, sub-pixel cubic warp, blur or colour composite past the photo's edges, mattes around free-shape frames, dissolves at cuts; threaded `render_photo_item` |
| `renderers/render_plan.py` | Per-item intermediates → one-graph assembly (xfade/concat) → output; `render_report` |
| `core/ffmpeg.py` `FrameWriter` | Raw BGR pipe → H.264 with explicit BT.709 RGB→YUV |
| `analyzers/embeddings.py` | CLIP embeddings: 1 per photo, 1 per second of video (window = mean of its samples); aesthetic + interest |
| `streams/smart_montage.py` | Candidates (kept windows + photos), clock offsets, moments, joint scoring, MMR selection with quotas and rules, ordering, items (photo drift, clip framing, stabilize flag) |
| `renderers/segments.py` | Clip → intermediate: accurate seek, HDR tonemap, CFR, optional stabilisation, framing graph, exact frame count |
| `analyzers/orientation.py` | Upright detection for photos with no EXIF orientation tag: `tinylens/image-orientation-small` (timm, CPU), asked at 4 turns, applied only at >= 0.85; `ingest/analyze._stand_upright` decides (user `rotate:` wins) right after metadata; `AnalyzerCache` keys a turned photo's copies as `<id>~t<turn>`; `open_display_rgb(turn=)` |
| `analyzers/stabilize.py` | PLAN_006: L1-optimal camera paths (Grundmann et al. 2011), similarity model, crop-corner constraints, framing-deviation cost; `plan` = one HiGHS LP per shot, needed crop read off the path, accepted only on a clear gain; `pixel_warp` |
| `renderers/stabilized.py` | PLAN_006: pass 1 grey frames → motion → `stabilize.plan`; pass 2 planar YUV444 decode → warpAffine per plane → piped into the encoder (no colour conversion, no temp file) |
| `analyzers/music.py` | Track → beats (librosa, refined onto fine onsets), downbeat phase, tempo; cached by content id |
| `analyzers/audio_tags.py` | PANNs CNN14 per-second AudioSet tags → ambient `interest` (featured minus nuisance classes) |
| `streams/montage_audio.py` | `safe_span` (speech-safe cuts), `snap_to_beats`, `sync_items` (J/L-cuts, fades, dull-sound gain), `music_envelope` (ducking), `music_item` |
| `renderers/audio_mix.py` | Decode → gain/fades/envelope in numpy → sum → two-pass loudnorm + limiter → mux (video copied) |
| `ops.py` | Shared analyze / plan / render / suggest / caption / director operations, and the exports list (`exports`, `delete_export`), used by the CLI **and** UI jobs (one code path, one run record each) |
| `core/runs.py` | Run records `out/<input>/runs/<ts>-<command>.json`: stages, recompute counts, GPU models + peaks, summary, log, errors |
| `ui/server.py` | FastAPI app (127.0.0.1): inputs registry, assets/inspector, thumbs and seekable proxies, decisions, runs, videos, exports, outputs (stale-render check), directions, folder browser, guarded edits, jobs + SSE; path-traversal guard; pages sent with `no-cache` |
| `core/cancel.py` | Cancelling a running job: thread-local token, `Cancelled` (BaseException), `check()` |
| `ui/uistate.py` | Editor state kept on the laptop for every device (tray, versions, tour photos, direction) |
| `streams/frame_order.py` | Deterministic frame orders for tours: strategies, path quality, the matcher (PLAN_005) |
| `ui/uploads.py` | Photos and videos sent from the phone: resumable pieces, checks, no overwrites, duplicates skipped, capture-date report |
| `social/post.py`, `social/places.py`, `social/osm.py`, `social/words.py`, `social/carousel.py`, `social/music.py`, `social/music_get.py`, `social/sync.py` | Instagram post kit: format checks, offline place from GPS, folder place suggestions, OpenStreetMap exact place (on request), caption/hashtag suggestions, AI caption options, carousel photos, music versions, finding and downloading licensed music, drafts, cover frame |
| `ui/remote.py` | Phone access (PLAN_003 R1): `RemoteStore` (pairing token and sessions as SHA-256 hashes in `%LOCALAPPDATA%\SSShots\remote.json`, 30-day sliding sessions, 5 wrong codes per 15 min), device names, `tailscale_name()`, pairing QR (segno) |
| `ui/folders.py` | Add folder: places, listing with time-limited recursive photo/clip counts, Windows' folder window (Tk in its own process) |
| `ui/jobs.py` | Single-worker job queue (keeps one GPU model at a time) over `ops`, live logs incl. pipeline warnings |
| `ui/edits.py` | Round-trip (comment-preserving) edits of `overrides.yaml` (ban/pin/order/tour) and `labels.yaml`, guarded by a version stamp (409 on conflict), validated before write; directions in `config/directions/` (built-ins restorable) |
| `ui/static/` | No-build frontend (index.html, app.js, style.css): Videos with exports, Library + inspector (SVG charts, ROI overlay), folder dialog; under ⚙ Activity log, Decision log, Files, System check; jobs drawer |
| `ui/static/edit.js` | What the two editors share (header, status) |
| `ui/studio.py` | Tour Studio: DZI tiles from the master, per-frame budget/overlap checks (planner's `user_frame`), AI suggestions from cached candidates (`more`: sizes take turns; never runs a model inline), side-effect-free camera-path preview, single-frame renders |
| `ui/static/studio.js` + `vendor/openseadragon.min.js` | Detail tour editor: deep zoom, viewfinder, free-shape or locked frames, strip + suggestions tray, undo/autosave, tabs Choose (direction, versions, find, suggest) / Frame / Video (pace, ending, order, photos), path overlay, scrub |
| `core/overrides.py` `TourSpec` | `tour:` per photo: mode auto/assist/manual, order keep/auto, frames (box, dwell_s, label, keep_soft, arrive, note), pace (speed, dwell_s, arrive, moves, reveal_s), ending (`reveal`), surround + colour, brief, story, dismissed; legacy `roi:` = manual |
| `core/config_meta.py` | Single source for every setting's description, "when to change", cost (verdict/plan/analysis) and slider range; Tune tabs |
| `docs_gen.py` | Generates docs/CONFIGURATION.md from the model + config_meta (`ssshots docs`); a test fails if stale |
| `ui/tune.py` | Tune backend: settings schema, profiles in config/styles/ (only non-default keys), live re-score via `analyze(write=False)` with flips vs index + label agreement, sweeps |
| `ui/static/tune.js` | Tune screen: sectioned forms with cost badges and reset, live effect, sweep chart, profiles; app.js also: folder picker, music dropdown, Media sort, chart click-to-seek |
| `ui/static/timeline.js` | Timeline: picture/clip-sound/music lanes with beats and playhead over the latest render; pin/ban/drag-reorder into overrides.yaml; re-plan with the last plan's settings; side-by-side render comparison with shot diff |
| `ops.archive_render` | Before each render: copies `<name>.mp4/_report.txt/_plan.json` to `history/` (newest 3 per name; every `final` is kept, and copied right after a successful render too); the plan snapshot is written only after a successful render |
| `streams/smart_montage.apply_order` | `overrides.yaml order:` — listed files swap into each other's slots; the rest stays chronological |
| `cli.py` | `doctor`, `scan`, `analyze`, `report`, `eval init`, `eval quality`, `plan --stream detail_tour\|smart_montage`, `preview`, `render`, `ui`, `docs`, `schema` |
| `tests/fixtures/make.py` | Synthetic media cropped from a photo-like texture with known motion: steady, smooth pan, shake, blur, pocket, portrait, VFR, HLG, two shots, rotation metadata, burst, EXIF-rotated + dated, HEIC, 12 MP, tiny |

## Key design points (Phase 2)
- **Metrics are cached, verdicts are not.** Changing any `quality.*` threshold re-runs only the evaluation (sub-second), which is what makes sweeps cheap.
- **Shake vs pan:** camera trajectory (cumulative centre translation) smoothed with σ = 0.5 s; jitter = residual RMS. Tracks are built per shot so a cut never reads as motion.
- **Shot cuts** use histogram distance (shake-invariant) instead of PySceneDetect.

## Conventions
- Older names in code comments: Tour Studio = Detail tour editor, Tune = Settings, Media = Library, Runs = Activity log.
- Timeline = integer frames at plan fps. Source in/out = source seconds (µs-rounded), origin = first video PTS.
- Every verdict goes through `DecisionLog` (reports are generated from it).
- Tests off the GPU need `CUDA_VISIBLE_DEVICES=-1` (an empty value doesn't hide it on Windows).
- SDR video chains end with `BT709_SETPARAMS`; FFmpeg 9 ignores output `-color_*` flags.

## Machine facts (verified)
- FFmpeg 9.1 Gyan full build; all required filters plus libplacebo; HLG→SDR chain works.
- **NVENC unusable:** driver 576.57 < 610 required. Renders use `libx264` until the driver is updated.
- torch 2.14.1+cu126 with CUDA available; 3.9 GB VRAM free.

## Target shape (from PLAN_001)
```text
raw folder ─▶ scan/ingest ─▶ analyzers (CPU first, GPU models one at a time) ─▶ media_index/
                                                                        │
                         style.yaml + overrides.yaml ─▶ stream planners ─▶ edit_plan.json
                                                                        │
                          frame renderer (photos) + FFmpeg segments (video) ─▶ concat ─▶ single audio mix ─▶ .mp4
```
