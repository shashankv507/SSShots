# Project Log

<!-- 2026-11-29T14:37:05+05:30 [planning] [new-plan] PLAN_001: Detailed execution plan for the automated travel photo & video pipeline, based on requirements.md, current-analysis.md, proposed-approach.md and the revised analysis -->
## 2026-11-29
- Created PLAN_001: detailed MVP execution plan (Detail Tour + Smart Montage) based on requirements.md, current-analysis.md, proposed-approach.md and the revised analysis
- No previous plan to supersede (first plan); initialized problem_statement v1 and architecture.md

<!-- 2026-11-29 (time not recorded) [implementation] [phase-0] PLAN_001 Phase 0 complete -->
- Phase 0 done: installed FFmpeg 9.1 (Gyan full), uv, ExifTool 13.64, yt-dlp; Python 3.12 venv with core + ml deps (torch cu126, CUDA OK)
- `ssshots doctor`: 31 ok, 2 warnings, 0 failures; 2 pytest tests pass
- Finding: NVENC needs NVIDIA driver >= 610 (installed 576.57); pipeline falls back to libx264 via `.cache/capabilities.json`

<!-- 2026-11-29 (time not recorded) [implementation] [phase-1] PLAN_001 Phase 1 complete -->
- Phase 1 done: cache, hashing/registry, config, timebase, schemas, overrides, decisions log, GPU model manager, ffmpeg wrapper, workspace, incremental `ssshots scan`, synthetic fixtures
- 21 tests pass (incl. real-CUDA VRAM test). Acceptance: rescan reads 0 files (0.05 s); adding 1 file reads exactly 1
- Findings: FFmpeg 9 removed `-filter_complex_script` (use `-/filter_complex <file>`) and ignores output `-color_*` flags (use `setparams`); YAML turns unquoted hex prefixes like `012345` into numbers, so overrides load with BaseLoader. Plan updated.

<!-- 2026-11-29 (time not recorded) [implementation] [phase-2] PLAN_001 Phase 2 built; gate G1 open -->
- Phase 2 built: metadata, proxies, photo/video/audio analyzers, orchestrator, contact sheet, eval loop (`ssshots analyze | report | eval init | eval quality`)
- 55 tests pass. Synthetic set (18 files): every verdict correct; smooth pan kept (measured speed within 1% of truth), shake rejected, cut found at 3.0 s
- Findings: testsrc2 is unusable for motion tests (moving content, flat areas); fixtures rebuilt from a textured still with known crops. Per-pixel scene diff treated shake as cuts, so shot detection switched to HSV histograms and motion tracks are built per shot. ffmpeg drawbox `t` means thickness, not time.
- Gate G1 needs ~30 real files in samples/ (see samples/README.md)

<!-- 2026-11-29 (time not recorded) [implementation] [phase-3] PLAN_001 Phase 3 built; G2 mostly met -->
- Phase 3 built: camera maths (eases, van Wijk-Nuij paths, clamping, speed stats), ROI candidates (multi-scale windows + spectral-residual saliency + Florence-2 boxes, CLIP interest + LAION aesthetic, effective-resolution factor), planner (budget, overlap, ordering, speed-limited camera), trilinear frame renderer, assembly with xfade, render report; CLI `plan | preview | render`
- 76 tests pass. 12 MP fixture: 3 details, max zoom 2.2x, min 0.94 source px/output px; 28 s tour renders at 1080p in 42 s (libx264), 540p preview 11.5 s
- Models: Florence-2-base 0.61 GB peak, CLIP ViT-B-32 + aesthetic 1.04 GB peak (no HF token needed)
- Findings: a 12 MP photo only allows ~2.6x zoom at 1080p (budget is real); k_eff must be checked for every candidate (top-N by detail density excluded the only usable large crops); a popping test must isolate the level switch (eps 1e-4), or zoom change masks it
- Defaults changed: max_pan_speed 0.25 view-widths/s (0.15 made moves ~13 s), rho 1.2, CLIP B-32
- G2 open item: visual judder check on a real high-res photo

<!-- 2026-11-29 (time not recorded) [validation] [samples] First real sample set: 30 Sony A7C II JPEGs (33 MP), no videos -->
- analyze: 30 photos in ~5 s; 29 keep, 1 blurry (DSC06572, sharp 10.6 vs 110-7000 others). Times exif+offset on all.
- Possible missed burst: DSC06203/06204 (1 s apart) at pHash distance 12 vs threshold 6; next-closest different scenes are 18 and minutes apart -> candidate for `quality.dup_phash_max_distance` ~12-14 once labels confirm.
- samples/labels.yaml written (pre-filled predictions); awaiting user corrections for G1.
- Detail Tour on real photos exposed four selection flaws, all fixed with tests:
  1. small detected subjects (a person, 5.6x) failed the budget and were dropped -> detector boxes now grow to the budget around the subject
  2. CLIP prompts lacked travel scenery (canal bridge scored low) -> added bridge/river/village/temple/people/boat/waterfall/bird (prompts v2)
  3. a detail nested inside another passed IoU (0.18) -> also reject on intersection/smaller-box >= 0.4
  4. the photo's real subject (person on rock) lost to foliage texture -> subject bonus 1.0 for people/animals, 0.4 other detections; and reveal_mode auto (whole photo + blurred background when a crop would hide >25%, e.g. portrait photo in 16:9)
- Result: DSC06179 tour = village -> houses/boulders -> person -> full reveal; 44.7 s, min 0.80 px/px, 1080p render 59 s. Pacing (10-20 s moves at 0.25 view-widths/s) needs the user's judgement.
- Also: duplicate candidates (saliency peaks clamped to one edge box) de-duplicated (rois v4).

<!-- 2026-11-29 (time not recorded) [implementation] [phase-4] PLAN_001 Phase 4 built (montage visuals) -->
- User feedback on the real Detail Tour: "a good first video, captures my intended idea". More user-control + AI requirements deferred until the pipeline is complete (after Phase 5).
- Phase 4 built: CLIP embeddings (1/s for video), per-device clock offsets, moments, joint scoring, MMR selection with moment quotas and photo/clip rules, chronological order, dissolves at moment changes, photo Ken Burns drift, clip segments (accurate seek, HDR tonemap, CFR, vidstab, fill/blurfill/smartcrop/letterbox), CLI `--stream smart_montage`
- 98 tests pass. Real samples: 60 s montage of 19/29 photos in 3 moments (hilltop, lake/waterfall, paddies); bursts dropped by CLIP similarity (06203~06204, 06318~06548); 1770/1770 frames; 1080p render 97 s
- Bugs found and fixed: xfade/concat timebase mismatch; microsecond rounding put frame 276 before a 9.2 s xfade offset (+1 frame drift) -> all joins on a 1/fps timebase with pts = frame index (regression test sweeps offsets); clock-offset window 2 h -> 15 h (time-zone mistakes); soft moment quota starved small moments; last photo overshot the target; photo-only folders stopped short (photo rules now relax when clips run out); stale skip reasons
- Synthetic textures are near-duplicates to CLIP (cos 0.93-0.99): selection is unit-tested with controlled embeddings; `montage.near_duplicate` is configurable

<!-- 2026-11-29 (time not recorded) [implementation] [phase-5] PLAN_001 Phase 5 built (montage audio); MVP pipeline complete -->
- Test music: "Carefree" by Kevin MacLeod (incompetech.com), CC BY 4.0, in music/ (git-ignored; licence + credit in music/README.md)
- Phase 5 built: music beats/downbeats (FFmpeg decode + librosa, refined onto 5.8 ms onsets), PANNs CNN14 ambient tags (audio interest), speech-safe spans, beat snapping (downbeats at moment changes), clip sound with alternating J/L-cuts, deterministic music ducking envelope, numpy mixer (equal-power fades, sample-accurate envelopes), two-pass loudnorm + limiter, mux; overrides.yaml pins honoured by the montage
- 111 tests. Real samples + music: 57.4 s, -14.0 LUFS, true peak -1.2 dBFS, audio = video = 57.400 s, 18/18 cuts on the beat (<= 0.44 frame)
- Bugs found and fixed: PANNs downloads via `wget` (absent on Windows) -> direct download; audio_mode variable shadowed by photo framing mode (would have dropped all clip sound); moment changes missed downbeats (photo downbeat reach 1.3 s; one of two still misses: needs lookahead); librosa beats ~1 frame late and drifting at 117 vs 120 bpm -> onset refinement (5 ms mean error); linear loudnorm let true peak reach -0.8 -> limiter
- Not yet validated on real clip sound/speech (samples are photos only)

<!-- 2026-11-29 (time not recorded) [docs] [update-docs] Documentation audit and completion -->
- Audit found: 13 tour settings missing from config/default_style.yaml; tour.max_pan_speed was 0.25 in code but 0.15 in the YAML (the YAML won, so all approved tours used 0.15). Kept 0.15 (the approved look) and aligned the code default.
- Added docs/USAGE.md (workflow, all commands, output layout, contact sheet, labels/tuning, overrides.yaml, music credit, troubleshooting), docs/CONFIGURATION.md (all 84 settings), docs/DEPENDENCIES.md (tools, packages with versions, models with size/VRAM/licence, storage, hardware); rewrote README as the entry point; marked current-analysis.md / proposed-approach.md as historical with the as-built differences; added a Status section to PLAN_001.
- tests/test_docs.py guards: every setting in the YAML with the code default, every setting in CONFIGURATION.md, every command in USAGE.md, every declared package in DEPENDENCIES.md (verified it fails on the old YAML).

<!-- 2026-11-29T17:26:54+05:30 [planning] [new-plan] PLAN_002: local web UI for observability, per-section config tuning and a Tour Studio for manually chosen pan & zoom frames (user decisions: soft frames are the user's call per frame; default mode AI-assisted; keep user frame order with reorder, or auto ordering) -->
## 2026-11-29
- Created PLAN_002: local UI (observability, section tuning, Tour Studio for user-chosen frames) on top of the unchanged automatic pipeline. User decisions: soft frames flagged with a fix offered but keepable as drawn; default mode AI-assisted; user order with reorder, or auto ordering.
- Superseded PLAN_001 (MVP Phases 0-5 built; G1 + real clips, NVENC driver, downbeat lookahead and Phase 6 carried over)
- Problem statement -> v2 (user control alongside automation)
- Corrected earlier log entries whose times had been invented: now marked "(time not recorded)"; only the 14:37:05 and 17:26:54 entries come from the system clock

<!-- 2026-11-29T17:45:07+05:30 [implementation] [ui-1] PLAN_002 UI-1 built (foundation) -->
- Built: ops.py (shared CLI/UI operations), core/runs.py (run records), ui/ (FastAPI server, single-worker job queue with SSE logs, comment-preserving mtime-guarded edits of overrides.yaml/labels.yaml, no-build frontend with Runs, Media + inspector, Decisions, Outputs, Status, Jobs); CLI `ssshots ui`; CLI analyze/plan/render now write run records via ops
- Gate U1 met: a plan made through the UI job queue is byte-identical to the CLI's (test); decisions browsable; UI writes only overrides/labels (plus pipeline outputs via jobs)
- 124 tests. Verified in a real browser (headless Edge) against samples/ and the synthetic set
- Bugs found and fixed while checking screenshots: [hidden] overridden by display:flex (drawer always visible, filters broken) -> global rule; ROI boxes misplaced on letterboxed portrait photos -> boxes positioned on an image-sized wrapper; Outputs showed a plan newer than its video -> stale-render warning; port 8765 held by another local Python program -> `ui` picks the next free port; deep links ?input=<slug>
- Doc guard (tests/test_docs.py) caught the undocumented `ui` command and 4 new packages; docs updated

<!-- 2026-11-29T18:04:02+05:30 [implementation] [ui-2] PLAN_002 UI-2 Tour Studio: work in progress -->
- Built: overrides `tour:` (TourSpec/TourFrame, legacy roi -> manual); planner modes auto/assist/manual, order keep/auto, per-frame dwell, user frames never dropped (below-budget flagged with fix_box); ops.suggest + "suggest" job; ui/studio.py (DZI tiles from master, check, suggest, path, single-frame render); studio API routes; save via comment-preserving edits; studio.js frontend (OpenSeadragon 5.0.1 vendored, BSD-3) with draw/move/resize, suggestions accept/dismiss, frames list, scrub preview, photo strip
- Verified: 124 existing tests pass; studio endpoints smoke-tested on DSC06179 (tiles, check flags a 7.8x frame soft, path 53.5 s, frame JPEG)
- NOT yet done: browser verification of studio.js, UI-2 tests (gate U2), docs (USAGE studio section, DEPENDENCIES OpenSeadragon)

<!-- 2026-11-29T19:30:13+05:30 [implementation] [ui-2] PLAN_002 UI-2 Tour Studio built; gate U2 met -->
- The user used the studio during the usage pause: 9 hand-drawn frames on DSC06103 saved and planned (4 below budget, kept as drawn), a suggest job for DSC06110, a render. Their overrides.yaml was left untouched by all checks.
- Gate U2 (tests/test_studio.py, 6 tests): my order followed exactly; soft frame kept and reported in plan and render report; auto order picks a different, shorter path; assist fills free slots and never re-suggests dismissed boxes; legacy roi replaced on save; bad/stale saves refused (400/409)
- Browser walk-through (Playwright driving installed Edge, ad hoc): draw (exact 16:9), move, corner resize, accept/dismiss, reorder (switches to My order), mode/order switches, scrub preview; console clean
- Bugs found and fixed: OpenSeadragon 5 overlay-wrapper divs (full-photo path overlay) swallowed clicks on handles and suggestion buttons -> wrappers click-through; API rejected fractional boxes (its own fix_box) -> rounded on input; manual mode showed no AI ideas -> alternatives from an assist pass; unlabelled frames reported as "user" -> "frame N"; favicon 404 -> inline icon
- 2026-11-29T19:34:07+05:30: fixed two UI bugs flagged in the user's review-report.md: a finishing job re-rendered the Tour Studio and wiped unsaved frames (now skipped for the studio; browser-verified), and the preview play timer outlived the studio. Note: review-report.md (user's file) was swept into commit e6bf6b9 by `git add -A` and pushed to the public repo; user informed, no history rewrite without their decision.

<!-- 2026-11-29T19:46:49+05:30 [hardening] [review] Hardening pass from the user's independent review (review-report.md, kept local) -->
- review-report.md removed from the repo (git rm --cached, now ignored; still present in commit e6bf6b9 history, no force-push without the user's decision)
- Assessed every finding against the code; confirmed by measurement that a perfectly smooth 0.1-0.2 diag/s pan read 2.5-5x over the shake limit at shot edges
- Fixed: (1) motion_tracks smooths velocity and integrates (exact for pans; shake measured identically with or without a pan); (2) windows the tracker can't follow score steady 0.5 + low_tracking (quality.min_tracking 0.5), summary counts them; (3) dissolve pre-roll stays inside the approved window (clip_source_start), else the transition becomes a cut; (4) blurfill warps with BORDER_REPLICATE (edge pixels 242 -> 255); (5) Outputs shows Final and Preview as tabs, each with its own staleness flag and report
- Regression tests for all five (fringe and pan tests verified to fail on the old code); 138 tests
- Deferred (assessed): N-input assembly re-encode (negligible quality cost; optimise for long montages), downbeat lookahead, music looping, faces/Whisper/VLM (backlog), UX items -> UI-3

<!-- 2026-11-29T20:12:35+05:30 [validation] [samples-video] First real phone footage: 15 Samsung Galaxy S25 Ultra clips (HLG HDR, 13 portrait) -->
- analyze 86 s (proxies 57 s for 15 HDR clips). HDR->SDR and rotation correct on all clips (visual check).
- Shake verdicts cross-checked with an independent phase-correlation estimate: agree (082238 0.0161 vs 0.0171 -> genuinely shaky; others match). Pan-edge fix holds on real footage.
- Fixed from real footage: (1) Samsung device id missing -> read SamsungModel/Author (samsung-sm-s938b); (2) Android videos timestamped at recording END -> start = CreateDate - duration, cross-checked with the YYYYMMDD_HHMMSS file name + AndroidTimeZone (all 15 within 3 s); (3) whip pan onto sky read as 2 shot cuts -> a colour change is a cut only if the camera was nearly still on both sides (quality.cut_max_camera_speed 0.3); (4) talking clips rated "dull" and turned down -6 dB -> never dull when VAD finds speech; (5) montage's last sound stopped on 1 frame -> fades out with the music
- Mixed montage (19 photos + clips, music, clip sound): 61.4 s, 1841/1841 frames, -14.5 LUFS, -1.2 dBTP, 15/21 cuts on the beat, speech-safe shift 1, music ducks to -18 dB under speech. 13/15 clips are portrait: a 9:16 montage suits this footage.
- samples/labels.yaml extended with the 15 clips (pre-filled); G1 still needs the user's corrections (agreement is trivially 100% until then)

<!-- 2026-11-29T20:22:51+05:30 [implementation] [ui-3] PLAN_002 UI-3 Tune built; gate U3 met -->
- Built: core/config_meta.py (single source of descriptions, costs, slider ranges for all 86 settings), docs_gen.py + `ssshots docs` (CONFIGURATION.md generated, Cost column; test fails if stale), ui/tune.py (schema, profiles in config/styles/, live re-score via analyze(write=False), sweeps), tune.js (sectioned forms, cost badges, reset, live effect with flips + label agreement, zoomed sweep chart, profiles), folder picker (/api/fs), music dropdown (/api/music), Media sort by capture time, chart click-to-seek, jobs use the active profile
- analyze(write=False) previously still re-ran a writing scan; scan now honours write=False (live re-scoring writes nothing)
- Gate U3 (tests/test_tune.py): threshold change re-scored in ~0.12 s on 45 files without writing; a saved profile gives a byte-identical plan from the UI job and from --style
- Browser walk-through: tabs keep unsaved values, live flips, sweep + click-to-apply, profile save/delete, picker, sort, music; console clean. Fixed: stat tiles unstyled, sweep chart squashed (now zoomed to the data)

<!-- 2026-11-29T20:35:54+05:30 [implementation] [ui-4] PLAN_002 UI-4 Timeline + render comparison built; PLAN_002 UI phases complete -->
- Built: timeline.js (picture / clip-sound / music lanes with beats, ducking curve, playhead; click to seek and inspect; pin/ban; drag to reorder), /timeline, /renders, overrides/order; compare view (two renders in sync, shot diff from plan snapshots)
- Planner: overrides.yaml `order:` was parsed since Phase 1 but ignored; now honoured (apply_order: listed files swap slots, rest chronological). Plan items record their moment.
- Render history: ops.archive_render copies the previous render + report + plan to history/ (3 per name); plan snapshot written only after a successful render
- Bugs found in browser walk-through: preview job summary held numpy.bool (job API 500); timeline Re-plan used defaults and dropped the plan's music/length -> now reuses the last plan run's settings (user's montage plan restored with its original settings); stateful screens no longer re-rendered by the job poller
- Tests: test_timeline.py (order swap, history retention, reorder end-to-end + 409/400, two previews compared); 149 passed

<!-- 2026-11-29T20:52:57+05:30 [implementation] [bugfix] UI saves always hit 409 (version stamp rounded by JavaScript) -->
- User report: Tour Studio Save -> "overrides.yaml changed outside the studio". Cause: edits.mtime returned st_mtime_ns (~1.8e18) as a JSON number; JavaScript doubles hold integers exactly only to 2^53, so the stamp came back rounded (…875900 -> …875840) and every guarded write (studio save, pin/ban, labels, order) was refused. Python tests kept ints exact, so they never saw it.
- Fix: stamps are strings end to end; regression test simulates the browser round trip. Verified in Edge against the real overrides.yaml (save 200, content unchanged).
- Also: stale UI servers of mine had survived (killed child PID only); now killed with /T.

<!-- 2026-11-29T21:05:39+05:30 [implementation] [ux-quick-wins] UI reorganised around the user's workflow after first hands-on feedback -->
- User feedback: flow "functional and mechanical", Media vs Tour Studio disconnected, buttons all alike with no order. Review agreed: UI mirrored pipeline internals. Quick wins done; the structural restructure (Videos home, shared Edit layout) is the proposed next step.
- Menu: Library (home) -> Detail Tour / Montage -> Videos; Settings, Activity log, Decision log, Compare videos, System check under one "Settings & diagnostics" menu. Button ranks: one primary (blue) per screen, outlined secondary, red Exclude, text links for rare actions.
- Library: next-step panel when nothing is checked; Make a montage (plans with the first music track, opens it); Make a detail tour... (click photos in visit order -> Detail Tour multi-photo set); plain filter/badge names. Inspector: Make a detail tour first, Always include / Exclude, Your verdict.
- Detail Tour: autosave (700 ms) with Saving/Saved state, Undo + Ctrl+Z; 409 from an unrelated change in overrides.yaml retries silently, a real conflict on this photo asks which version to keep; settings folded; sticky Make preview (primary) / Export final with progress and Watch link; plain sharpness wording; Keep all AI frames as mine; profile now applied to tour jobs (it was skipped).
- Montage: Update preview (primary, busy state), Update plan only, Always include / Exclude file, plain toasts. Videos: Edit + Export final per video, next-step when empty. Jobs: plain names in status pill, no drawer popping open, failures as a toast.
- Verified in Edge on the real library (overrides.yaml backed up and restored byte-identical); 150 tests pass.

<!-- 2026-11-29T21:36:31+05:30 [implementation] [ux-restructure] Videos home + shared editor layout for Detail tour and Montage -->
- Videos is home: one card per video (montage, detail tour) with player, length, status and the next step (Update preview / Export final, re-planned with the settings the video was made with), Compare versions, Change photos. Library becomes the place for photos and clips; editors live under #/edit/tour/<id> and #/edit/montage (old links still route).
- Status is per video: plans record a fingerprint of the overrides.yaml parts they read (montage: ban/pin/order/duration; tour: ban/tour/roi), so a tour-frame edit doesn't mark the montage as changed but an exclusion marks both. Plans made before fingerprints skip that check (file times gave false alarms).
- Shared editor shell (edit.js): header with back link, title, status, save state/undo, Export final + Update preview; canvas middle, details right, sequence bottom.
- Detail tour editor rewritten on the shell: frames in play order as a slide strip (rendered thumbnails via /frame?thumb=1, sharpness dot, drag to reorder, dashed AI cards with keep/dismiss, draw card); right panel edits the selected frame, AI, what the camera sees, photos in the tour (from the Library selection), folded settings.
- Montage editor on the same shell: video middle, shot details + "Made with" right, lanes bottom.
- Tests: test_videos.py (per-video status through tour edit, exclusion, re-plan, preview; small frame thumbnails); 152 passed. Browser walk-through on the real trip, read-only (overrides.yaml unchanged).

<!-- 2026-11-30T00:55:58+05:30 [implementation] [tour-controls] Detail tour: pace controls, push/hold/pull per frame, swoop/glide, uncapped AI suggestions with captions -->
- User asks: no forced zoom-in at frames in some cases; user-controlled transition speed to control video length; AI suggestion count as a slider; labels on suggestions; no hard cap.
- TourSpec gains ai_frames (no maximum), ai_close, speed (0.25-4), dwell_s, arrive (push|hold|pull), moves (swoop|glide); TourFrame gains arrive. All saved in overrides.yaml (defaults omitted), so the CLI honours them. Planner: spec_params scales move_rate/max_pan_speed/max_zoom_rate/reveal by speed; build_camera arrives/dwells per push/hold/pull; glide = smootherstep log-linear move instead of van Wijk-Nuij; ai_frames sets the AI target (assist: in addition to yours); ai_close relaxes max_iou/overlap/min_center_dist.
- Suggestions in manual mode are now shown for review (plays=false) instead of hidden; "available" = what the photo really has room for (computed by asking for 10,000), so the slider's max is the photo's room, not a constant.
- Captions: Florence-2 <CAPTION> per suggestion crop (new "caption" job + ops.caption, cached per photo/box in frame_captions v1); short_caption tidies them; editor names suggestions in the background and kept frames take the caption as their name. On DSC06110: 9 captions in 16 s incl. model load ("view of a small town with smoke coming out of it").
- Measured (DSC06110, 3 AI frames): 28.0 s default, 18.4 s at 2x, 47.4 s at 0.5x; room for 9 suggestions, 15 closer together.
- Incident: a browser check hit another server on port 8766 running old code (8766 was taken when mine started, so mine moved to 8767); its saves were refused (400) and overrides.yaml was restored byte-identical. Browser checks now use port 8790 and read the URL from the server's own startup line.
- Tests: test_tour_controls.py (7) + updated manual-mode studio tests; 159 passed.

<!-- 2026-11-30T01:10:09+05:30 [implementation] [free-frames] Detail tour: free-shape frames with blur/colour surround, frame from view, faster speeds -->
- User asks: frames of any shape (video format fixed; blur or fixed colour where needed), higher camera speed, mark the current zoomed view as a frame; and how to improve the AI (answered separately).
- Frames: user_frame keeps the drawn box (frame_box when its shape differs by >2%) and views it through the smallest output-aspect view containing it; needs_pad when that view exceeds the photo -> the tour renders padded (blurfill). TourSpec.surround photo|blur|colour + surround_colour. Plan schema: VideoItem.mattes (f0, f1, fade_f, box, style, colour) + fill_colour; build_camera reports rest spans; tour_item adds a matte per free frame (fade 0.4 s or a third of the rest) when surround is blur/colour.
- Renderer: matte_frame (blur of the frame itself, dimmed, or solid colour outside the frame rect, alpha-blended), matte_at (fade ramp, source->output rect), colour background for padded areas. Frame preview endpoint takes box/surround/colour so strip thumbnails and "what the camera sees" match the video.
- Editor: free drawing (lock to the video's shape optional, remembered), "+ Frame from view" (V) from the OpenSeadragon viewport, Frame shape section, speed slider to 8x (spec allows 10).
- Tests: free frames/mattes, matte compositing and fade, preview colour, speed limit, and an end-to-end render reading the red fill back from the video; 163 passed. Browser check on DSC06110 (port 8790); overrides.yaml restored.

<!-- 2026-11-30T02:28:26+05:30 [implementation] [ai-director] Video formats, viewfinder, one editable frame, AI director (Qwen3-VL 2B/4B) -->
- Formats: StyleConfig.aspect now 16:9, 9:16, 1:1, 4:5, 4:3, 3:2, 21:9 (resolution = short side: 1080p 4:5 = 1080x1350). Editor: format dropdown at the top left of the photo.
- Viewer: viewfinder (video-shaped, centred, outside darkened; #osd clips the mask), Frame from view captures the viewfinder, strip click / Zoom to it fit the frame into it; only the selected frame is bold with handles and on top, others faint and selectable by their tag.
- Feasibility (2026-11-30, RTX 3050 Ti 4 GB, transformers 5.24.1, bitsandbytes 0.50.2 nf4): Qwen3-VL-2B 1.8 GB, grounding accurate, open-ended picks loop without a repetition penalty and stay generic; Qwen3-VL-4B 3.2 GB peak, specific picks (red-roofed house, blue roof, smoke, black animal on the road). Load ~25-36 s, propose 6 ~30 s, find ~5 s, story ~15 s.
- analyzers/director.py: model registry (2B, 4B default), propose / find / story (set-of-marks) / name (set-of-marks naming); proposals cached per photo+model; TourSpec.director/story/story_model, TourFrame.note; tour.director_bonus (1.5, decays by rank). director_candidates shapes a video view around each subject, measured for k_eff, grown to budget like detector subjects; missing metrics now count as average (they counted as zero, burying director picks).
- core/models.gpu_model keep_warm: the director stays loaded between its actions; any other model's pass unloads it; gc before every load. Bugs found: a lingering reference kept the first model alive (second load spilled to 4.96 GB); Florence captioning evicted the warm director (now the director names suggestions when in use); studio._tour reported "AI ready" for photos never analysed.
- Deps: bitsandbytes, accelerate (pyproject/uv.lock; torch stays on the cu126 index). DEPENDENCIES lists both Qwen3-VL models (Apache 2.0).
- Tests: test_director.py (formats, parsing, proposals->pixels + dedupe, story completeness, keep-warm, director picks rank first, saving, model list, other formats in editor); 170 passed. Browser on DSC06110: propose 30.7 s + 35.2 s load, find 4.8 s, story 14.7 s (warm); overrides.yaml restored.

<!-- 2026-11-30T18:58:29+05:30 [implementation] [director-treatment] Brief-driven versions replace the AI story; correction of earlier director claims -->
- CORRECTION: the 2026-11-30 entry calling the 4B's picks accurate was wrong. Full-resolution crops of DSC06110: "black animal" is a motorbike, "thatched roof hut" a loaded truck, "people near canal edge" rubble, "red-roofed house" a grey-roofed brick works. Names came from a 1024 px photo and were not checked.
- User's idea: overlooked, possibly disconnected details first; the whole picture revealed last and not guessable from the start. The old fixed prompt (context first) did the opposite; story action removed.
- Director "treatment": explore (12 full-resolution tiles), verify (blind close look, re-pointed box, drops smudges/dull), guess test (what does this piece alone suggest; compared with the whole), versions From your brief / Hardest to guess / What the others left out. Cached per photo, model and brief. ~5-6 min first time on DSC06110, 12 s + load afterwards. Self-rated clarity was useless (called all 22 crops unclear) and is not used.
- Found on DSC06110 and confirmed by eye: people with a red umbrella, walking person, person at a drum, motorbike, loaded truck. Slips remain (an orange tank named "bucket on chair"; plain palm fronds rated rewarding).
- moves: cut (hold key + VideoItem.dissolves), reveal_s (exact), trip brief + per-photo brief, closeness slider (default 480 px: 900 px gave the picture away). Find: full-resolution fallback; a match counts only if the blind name agrees too.
- Checked: browser flow on DSC06110 and a 540p render to scratch (26 s); 175 tests. User's overrides.yaml restored; brief not written there.

<!-- 2026-11-30T19:13:06+05:30 [implementation] [tour-tabs] Detail tour side panel organised into Choose / Frame / Video tabs -->
- User: the panel had become confusing. One long scroll mixed frame, motion and three AI tools; now three tabs, AI tools as an accordion, compact version cards, rare choices under Options, model on one line. color-scheme set (dark scrollbars/sliders).
- Checked at 1431x735 dark (user's window): no overflow, tab switching, version apply/undo with saves intercepted, Find messages with a simulated job. 175 tests.
- Incident: a browser check ran the director while the user's own job used the GPU; theirs took 416 s instead of ~65 s (finished correctly). Check for a running ssshots UI before any GPU test.

<!-- 2026-11-30T19:18:43+05:30 [implementation] [default-brief] The director brief is prefilled for every trip -->
- config/my_brief.txt (gitignored) holds the user brief for every trip; "Only for this trip" saves it to that trip instead. Details per version and keep-my-frames are remembered. Browser check without GPU; director and docs tests pass.

<!-- 2026-11-30T19:21:26+05:30 [implementation] [brief-guidance] Brief split into parts, each sent only to the director step that can use it -->
- GOAL, LOOK FOR, SKIP, REWARD, CHOOSE, MY WORDS (parse_brief). REWARD replaces a fixed rating rule; search cache keyed on search parts only. User brief rewritten in config/my_brief.txt (local). Director/docs/UI tests pass without GPU; effect on real results NOT yet compared (user app held the GPU).

<!-- 2026-11-30T20:14:11+05:30 [implementation] [suggestion-tray] Detail tour: the strip is the video; suggestions live in a tray that never refills itself -->
- User: suggestions kept coming back and adding/removing felt out of sync. Reproduced: the list was a quota refilled after every keep/remove, AI frames played unasked, the slider changed meaning once moved.
- Now: strip = exactly what plays (mode manual); tray (per photo, browser) changes only on ask/add/remove; POST /tour/{id}/more continues a fixed order and never repeats; director, find and taken-out frames land in the tray; versions say what they replace; empty start offers three choices; Undo covers strip and tray.
- Also fixed: sharpness checks were matched by position (wrong frame after add/remove), slower replies could overwrite newer ones, version "mine" frames were matched by stale index.
- Migration on opening an old tour: own frames identical (6 tours, 37 frames checked with saves intercepted), AI frames to the tray, mode manual. CLI automatic tours unchanged.
- 177 tests; browser flow at 1431x735 with saves and AI jobs intercepted.

<!-- 2026-12-01T19:38:29+05:30 [implementation] [directions] AI director directions: named, editable prompts in one dropdown; Photographer's picks -->
- Directions (config/directions, gitignored; two built in) drive Make versions and Ask the AI director. SEARCH parts|whole and ORDER hide|best make the hard-coded rules part of the prompt. The user's brief was carried over byte for byte as Overlooked details; per-trip brief storage removed (unused).
- Picks: compose from whole photo + two overlapping halves, breathing room, repeats judged on the finished video-shaped frames, ranked by three shuffled side-by-side comparisons averaged with the CLIP aesthetic scorer (CPU).
- Real runs (4 photos): 5-10 frames each, all named correctly by eye; ~40-60 s think once searched. Ranking by the VLM alone is unstable (a frame moved up to 9 of 10 places between comparisons); blending fixed the orders that looked wrong, unsteady places are marked "?". Reasons sometimes criticise or describe another frame. The doubtful: n=4 photos, judged by one pair of eyes.
- User's app was closed with permission (no jobs running). 179 tests; interface check with model simulated.

<!-- 2026-12-01T19:44:13+05:30 [implementation] [cache-fix] Static pages sent with no-cache -->
- User could not find the new dropdown although the running app served it; pages had no cache rule, so a browser could keep an old script. UI tests pass.

<!-- 2026-12-01T21:12:48+05:30 [implementation] [frame-sizes] Every search covers close, medium and wide frames; versions run close to wide -->
- User: general logic, not per direction. Bands = share of the largest video-shaped view: close 8-25%, medium 25-50%, wide 50-85%. Applies to Make versions, Ask director, quick scan, automatic tours. Best last replaced by Close to wide; ranking is within a size.
- Tried first: asking the VLM for each size. It kept boxing objects (2 frames, no wide on DSC06267). Now its crop ideas plus a window grid chosen by CLIP aesthetic + interest; object search unchanged for close.
- Real runs, judged by eye: Picks on 4 photos (8-10 frames, all three sizes each), Overlooked on 2 (5 and 10 frames). Weak: same-place names repeat, some sky-heavy wide frames, criticising reasons, cut subjects. First search ~4 min measured (Picks); Overlooked first search not re-measured.
- select_details: nesting/nearness only count within a size (test_nested updated accordingly).
- Incident: closing the user's app with taskkill /T also closed Chrome (its child). Also: CUDA_VISIBLE_DEVICES= (empty) does not hide the GPU on Windows, so earlier "CPU" test runs used it; use -1.
- Full suite: 181 passed, 1 failed (the old nesting rule), 1 skipped; after updating that test the affected files pass (58). Full suite not rerun after.

<!-- 2026-12-01T21:40:38+05:30 [implementation] [exports] Every final export is kept and listed on the Videos page; 0 s per frame -->
- User: changing the tour photo replaced the exported tour. Now each successful final render gets its own copy in <stream>/history, never pruned; GET/DELETE /api/{slug}/exports; unfinished renders (no report as new as the video) are never listed or archived. The tour card no longer shows another photo's video.
- Seconds at each frame: minimum 0 (passes through); cuts keep 0.4 s to avoid flicker; 0 is saved (0 == False dropped it before).
- Not done: one working montage and one working tour per trip remain; an export can't restore its frames or montage plan.

<!-- 2026-12-01T22:37:00+05:30 [implementation] [faster-sizes] Director searches about 45-70% quicker at the same sizes -->
- Measured: Photographer's picks, first search, after loading: DSC06490 274 -> 102 s, DSC06318 334 -> 92 s, DSC06110 249 -> 139 s (before partly measured with other work running). Overlooked DSC06490 166 s (DSC06110 was 279 s). Ask director DSC06500 29-39 s (33 s before sizes). Quick scan 0.05 s.
- How: dropped the crop-ideas prompt (0-1 of 7 used); reuse the quick scan's scored windows, else fewer windows on a shrunken photo; name frames side by side in one look; reasons only in the first of three comparisons; no reasons in the subject search; scorer loaded once.
- Cost: fewer windows to choose from (18 vs 110 medium), so some medium frames are weaker (cut palms on DSC06318); names are less checked. First searches after this update rerun (cache keys changed).

<!-- 2026-12-01T22:54:24+05:30 [implementation] [whole-photo] The reveal shows the whole photo in every video shape -->
- User: every shape cut some of the photo. Default tour.reveal_mode auto -> blurfill (no bars within 1% of the shape); TourSpec.reveal blur|colour|crop (Video tab: At the end, show). Padding never appears halfway through a move. Padded frames don't change a crop ending.
- Editor: Whole photo fits inside the viewfinder (also on opening); Frame from view keeps all of the photo in it. Preview honours the padding colour.
- 195 tests pass, 1 skipped; checked in the browser on a 2:3 photo in 9:16. Finished MP4 not exported for this.

<!-- 2026-12-01T23:30:29+05:30 [implementation] [add-folder] New Add folder dialog -->
- Windows' own folder window (own process, topmost), pasted paths, places incl. OneDrive, breadcrumbs, filter, recursive photo/clip counts with a time limit. 196 tests pass, 1 skipped; dialog checked in a browser with the Windows window simulated; the real window checked separately (opens ~3 s, on top, closes).

<!-- 2026-12-01T23:47:41+05:30 [documentation] [update-docs] all project documentation -->
- Checked README, docs/, architecture, plan 002, problem statement, samples/music READMEs against code and machine; updated all but music/README. Regenerated CONFIGURATION.md and the JSON schemas (edit_plan was stale).
- New tests: committed schemas are current; every overrides.yaml tour key is documented. All document links checked.
- Not created: .project_cognition/docs/<feature>.md (docs/USAGE.md already holds that). Historical files (requirements, current-analysis, proposed-approach, plan 001) left as they are.

<!-- 2026-12-02T00:11:40+05:30 [implementation] [flow] 0 seconds per frame really flows through -->
- User saw a pause at 0 s: each move still eased to a stop (the earlier note that it passed through without stopping was wrong). Consecutive moves without rest are now one spline path (camera.flow), limited in speed and acceleration.
- Planned (not rendered) on 10 of the user's tours, glide and swoop: no stopped frames, all shorter than with 1 s rests; brief slow moments remain at sharp turn-backs (up to 4% of frames in one tour).
- The blur the user saw: 16:9 frames in a 4:5 video with surround: blur. Offered: refit frames when the format changes; not built.

<!-- 2026-12-02T16:06:19+05:30 [planning] [new-plan] PLAN_003: Remote control of SSShots from a phone (requirements draft 2026-12-02) -->
## 2026-12-02
- Created PLAN_003: remote control from a phone (Tailscale + app login, persistent job queue, phone layout, light media, laptop operation). Problem statement v3.
- Checked the draft's "(verify)" items in the code: the app already listens on 127.0.0.1 only and serves photos as tiles; there is no login, Host or CSRF check; Add folder browses every drive and opens a window on the laptop's screen; jobs live in memory only, with no cancel.
- Superseded PLAN_002 (built and extended; nothing undone). Five decisions wait on the user.

<!-- 2026-12-02T16:50:27+05:30 [planning] [plan-update] PLAN_003: decisions made, uploads from the phone added -->
- The user accepted all five recommendations (login only from the phone; QR token, 30-day sessions, reset; no notifications yet; optional small share copy; limited folders and edits kept with a queued job).
- New ask: queue jobs on the phone's own photos and videos. Added phase R4 (uploads, R30-R36): resumable chunked uploads into a per-project folder on the laptop, checks before keeping a file, an analyze job queued afterwards. Media and laptop operation become R5 and R6.
- Phone: Samsung Galaxy S25 Ultra (Android); browser tests at its screen size.

<!-- 2026-12-02T17:34:00+05:30 [implementation] [plan_003-R1] Phone sign-in and access checks -->
- Built PLAN_003 R1: `ssshots ui --remote` serves a second 127.0.0.1 port for Tailscale Serve; every request there (or carrying a proxy header) is a phone request. One middleware: Host allowlist, changes only from SSShots' own page (X-SSShots header, Origin, Sec-Fetch-Site), phone sign-in (QR pairing token, 30-day sliding sessions, 5 wrong codes per 15 min, sign out one or all), laptop-only folder browser and Phone access, phone paths limited to the project and chosen photo folders. Secrets as hashes in %LOCALAPPDATA%\SSShots\remote.json.
- Laptop UI: ⚙ → Phone access (pair, sessions, settings); phone: login page; `ssshots remote status|pair|reset|host|folders`. Guide: docs/REMOTE.md. New dependency: segno (QR).
- Tests: 17 in test_remote.py (gate S); existing UI tests now use the local address and the header. Full suite: 220 passed, 1 skipped. Browser run at the S25 Ultra's size: pairing link, wrong code, sign-out-all; the QR decodes to the link shown. Found and fixed: a pairing link didn't react when the login page was already open; the QR's margin was too thin to decode from a screenshot.
- Not yet checked over real Tailscale (not installed on the laptop yet).

<!-- 2026-12-02T19:25:51+05:30 [implementation] [plan_003-R2] Job queue on disk, cancel, retry, batches, live updates -->
- Built PLAN_003 R2: jobs kept in out/_jobs/ (queued ones carry on after a restart, running ones become interrupted), cancel (core/cancel.py: checked at progress messages, every encoded frame and every external tool, which is stopped), retry, batch endpoint, one live event stream for the queue (compact for mobile data). A queued plan uses the edits as they were when queued; a queued preview/render the plan as it was then (unless a plan for the same video is queued ahead).
- UI: Cancel/Retry in the status drawer; Library: tick photos, **Ask the AI for frames** queues the director for each; the tour editor adds finished queued ideas to the photo's suggestions once, on any device.
- Found: the suggestions tray, versions, tour photo set and direction live in each browser's storage, so phone and laptop would differ; moved into R3.
- Bugs found and fixed while testing: the request thread and the worker saved the same job file at once and Windows refused the replace (saves now take turns, with a short retry); a stopped background test left python running (memory note added).
- Measured (GPU, one of the user's photos copied to a scratch project): AI director alone 28 s, beside a CPU render 97 s; render 100 s alone, 118 s beside it. One lane kept.
- Tests: 18 queue tests (gate Q, incl. a real render cancelled midway: video, history and edits byte-identical, retry works), one more phone-access test; every test file passes on the GPU (about 240 tests, run file by file because memory was short).

<!-- 2026-12-02T20:02:26+05:30 [implementation] [plan_003-R3] Phone layout, finger editing, editor state on the laptop -->
- Built PLAN_003 R3. Editor state that must match on every device (each photo's tray, the AI's versions, the tour's photos, the direction, queued ideas already added) moved from browser storage to the laptop (ui/uistate.py + static/shared.js; old browser copies migrate once).
- Phone layout (≤ 640 px): bottom tab bar (Videos, Library, Jobs, More), one-column editors (photo, strip, details), the selected frame's bar under the photo, photo area in the video's shape, short project names, home-screen manifest and icons. Montage: Earlier / Later buttons for touch.
- Touch editing: one finger draws (a second cancels, to zoom), drags the selected frame or its large corner handles; two fingers zoom. Found and fixed: pressing the selected frame re-selected and redrew it, so dragging a frame never worked, with a mouse too (checked against the last commit: 0 px). After a touch drag, OpenSeadragon flicked the photo (settings restored before it saw the lift).
- Gate P in a browser at the S25 Ultra's size with real touch events, signed in through the phone port, on a scratch project: Library selection, a suggestion left on the laptop shows in the phone's tray, draw/move/resize/pinch, earlier, a second finger cancels drawing, autosave reaches the laptop, shape change, preview queued and played (27 s), export (26 s) listed; the laptop sees the same frames and tray. Not yet tried on the user's own phone.
- Tests: 4 for the laptop store, 1 for the home-screen files before sign-in. Full suite on the GPU: 245 passed.

<!-- 2026-12-02T21:40:01+05:30 [implementation] [working-on] PLAN_003: checked over real Tailscale -->
- PLAN_003 checked over real Tailscale: the user set up Tailscale on the laptop and their S25 Ultra, an access rule that
  lets only the phone reach laptop:443, Serve to 127.0.0.1:8766, and paired the phone; it opens and signs in. From the
  laptop, the Serve address redirected to the sign-in page (remote detected). REMOTE.md: full-path tip for `tailscale`.

<!-- 2026-12-02T22:19:00+05:30 [implementation] [working-on] PLAN_003 R4: uploads from the phone -->
- PLAN_003 R4 built: photos and videos sent from the phone (ui/uploads.py, static/upload.js). Resumable 8 MB pieces
  (id from target, name, size, phone date; offset checked, 409 gives where to continue), checks before keeping (name
  cleaned, extension + real content, 20 GB per file, 10 GB stays free), no overwrite (suffix), same content stored
  once, phone date kept as file date, one analyze job queued at the end, missing capture date/location reported.
  New projects: a folder each under upload_root (default Pictures/SSShots from phone; listed before analysis);
  a laptop project gets a From phone folder. Phone: + opens it (laptop + still picks a folder); Library: + From phone.
- Gate U: 10 tests; browser at 412 px: a dropped piece retried, leaving mid-file then continuing from 8 MB, RAW skipped
  with a reason, same bytes and dates, analysis done in 9 s, sending again stored nothing. Full suite on CPU (the
  user's app held the GPU): 254 passed, 1 skipped. Not yet: the user's own phone (picker names, dates, location; a
  long 4K clip on mobile data).

<!-- 2026-12-02T22:29:31+05:30 [implementation] [working-on] full suite on GPU; VRAM test made order-independent -->
- Full suite on the GPU (user closed their app for it): 255 passed (164 + 91). test_gpu_model_tracks_vram failed after
  any test file that analyses the fixtures (25 MB stays loaded; also at 4848937, so older than R4): it now checks that
  the memory returns to what it was before, not to zero.

<!-- 2026-12-02T22:48:08+05:30 [implementation] [debug] AI versions lost when the page didn't wait for the job -->
- Bug reported by the user: after Make versions from the phone, the finished job's versions never appeared. Cause: the
  versions were saved by the page that started the job, only if it was still open when the job ended (342 s; the
  phone reloaded/slept). Fix (studio.js): treatment jobs carry the direction name; mergeQueued also keeps finished
  treatment jobs' versions (direction from params, or from the brief for older jobs; never replacing newer ones: saved
  versions carry `at` = job end); app.js tells the open editor when a director job finishes. Checked on a scratch copy
  of the user's project at phone size: the 2 lost versions came back, once.

<!-- 2026-12-02T23:17:42+05:30 [implementation] [working-on] phones download videos before playing -->
- The user found previews lagging on the phone over mobile data. Measured: the preview is light (540p, 0.73 Mbit/s,
  faststart; ranges served) but Tailscale relays phone <-> laptop through DERP Mumbai (113-196 ms, no direct
  connection; no UPnP on the router). At the user's request, phones now download a video completely, then play it
  (static/phoneplay.js: every <video> pointing at the laptop gets a Play button, also players added later; a 1-byte
  range request checks the ETag so an unchanged video isn't downloaded again; 4 kept in memory). At 150 ms / 2 Mbit/s:
  the 11 MB final in 48 s, then played without stalls; again in 0.2 s. Laptop unchanged.

<!-- 2026-12-02T23:19:58+05:30 [implementation] [working-on] phone editors keep the bottom bar -->
- The user missed the bottom bar (Videos, Library, Jobs, More) in the editors on the phone: R3 hid it to give the
  photo room, but the editor page scrolls, so it cost nothing. It now stays; the editor's end got room above it
  (its content ran past the body's spacing). Checked at 412 px: bar shown, Videos active, Jobs opens, editor ends
  above the bar.

<!-- 2026-12-05T10:12:33+05:30 [planning] [working-on] project skills for the Instagram idea -->
## 2026-12-05
- New idea: post photowalk/tour exports to Instagram (place tag, hashtags, music), or at least a fast post kit.
- Researched: Meta's API publishes for professional accounts only; video needs a public URL (Instagram Login) or
  resumable upload (Facebook Login + Page); location_id is a Facebook Page ID (Pages Search API); no API for
  Instagram's music library; app caps hashtags at 5.
- Public skills checked (skills.sh): Instagram ones are scrapers or tied to paid posting services; not installed.
  find-skills installed at user level. Added project skills in .claude/skills: instagram-post (+ reference.md),
  ssshots-safe-run, phone-ui-check.

<!-- 2026-12-05T10:42:56+05:30 [planning] [new-plan] PLAN_004: Instagram posts from SSShots -->
- The user switched their account to Creator and asked for the plan and its execution. Created PLAN_004 (I0-I5): post
  kit, AI caption/hashtags/carousel, exact place on request, music (trending-ready + vibe match), publish via
  Meta's API. Problem statement v4. PLAN_003 stays open (R5/R6), its download part moves into I1.

<!-- 2026-12-05T11:00:18+05:30 [implementation] [working-on] PLAN_004 I1 Instagram post kit built -->
- I1 built: Instagram on every export opens a post kit (format check + "Make a 9:16 version", cover moment, place from
  GPS offline via reverse_geocoder's GeoNames table, caption template, up to 5 hashtags, Copy caption, Get video ready
  then Share to Instagram on the phone, Download). Drafts in out/<slug>/instagram/. Gate K: 6 tests; phone-size browser
  run (share called with the 91 MB file, caption on the clipboard, draft restored after reload, 9:16 jobs queued).
  A class clash (.sugg = the editor's suggestion boxes, pointer-events none) made hashtag chips untappable: renamed.
  Full suite on the GPU (user's go-ahead): 261 passed.

<!-- 2026-12-05T11:21:13+05:30 [implementation] [working-on] PLAN_004 I3 place: folder suggestions, exact place on request -->
- The user's chosen photo had no GPS: their Sony A7C II files carry none (no Creators' App location link), nor did
  the iPhone HEIC they sent. User decision: no AI guessing of places; offer the places of the folder's other photos
  with GPS (closest in time) to pick, or type it. Built that (places.suggestions, "nearby" in the kit) plus Find exact
  place (social/osm.py): Nominatim for the area + Photon for named places within 300 m, Overpass as fallback (its main
  server was at capacity and both mirrors broken today). Only a rounded position is sent, only on the button.
  Tests: 3 new (network mocked); phone-size run with the lookup intercepted (the samples' GPS is the user's real
  location, so it wasn't sent anywhere). Full suite on the GPU: 264 passed.

<!-- 2026-12-05T11:37:39+05:30 [implementation] [working-on] PLAN_004 I2 AI captions and carousel -->
- I2 built: "Suggest captions" queues a post_words job (the local director writes story/detail/question options and
  hashtag ideas from the photo or clip frames and the frames' names; options with numbers/dates it wasn't given are
  dropped; saved as instagram/<stream>_<id>.ai.json). "Use this" keeps the user's 📍 line; AI tags are suggestions.
  Carousel: the export plan's camera stops as 4:5 1080x1350 slides (85% of each frame kept, so wide subjects aren't
  cut) plus the whole photo; tick and share several photos. Real run: grounded captions, 9 s after a 35 s load.
  Tests: 6 new; phone-size run. Full suite on the GPU: 269 passed.

<!-- 2026-12-05T12:00:48+05:30 [implementation] [working-on] phone: post kit buttons no longer cover the page -->
- The user couldn't find Suggest captions or the Music note: the post kit's sticky Copy/Share/Download bar covered
  them. The bar is now a normal "Post it" section at the end. Also the end of every long page sat under the bottom
  tab bar on phones (body padding ignored when main overflows, as in the editors before): main now has the room.
  Checked at 412 px: caption tools, carousel, music and Post it uncovered; post, Videos and Library end above the bar.

<!-- 2026-12-05T12:10:57+05:30 [implementation] [working-on] PLAN_004 I4 music -->
- I4 built: the post kit's Music section. Trending: a silent copy (video copied, no sound) to add a track in
  Instagram. Vibe match: tracks in music/ rated against the video's pace (stops/shots per minute vs tempo and onset
  busyness), listen, bake in (video copied, track from its first downbeat, fades, -14 LUFS, own sound under it; 0.9 s,
  -14.1 LUFS measured). Only tracks with a music/README.md row; CC BY credit goes into the copied caption. The chosen
  version drives the player, Download and Share and is kept in the draft. Tests: 2 new (16 in test_post pass);
  phone-size run. The user's own Suggest captions job worked (3 options, none dropped).
- Full suite not completed this round: GPU busy with the user's warm director, and the CPU run was stopped by
  Claude Code for low memory (3.7 of 15.7 GB free) at ~60% of group 1, no failures up to there.

<!-- 2026-12-05T12:25:32+05:30 [implementation] [working-on] PLAN_004 I4 music download -->
- The user asked for the music download part too. Added Find more music in the post kit: incompetech's public
  catalogue (pieces.json, 1443 tracks with BPM and feel, CC BY 4.0) and Jamendo through Openverse (CC BY/CC0 only;
  NC, ND, SA left out; Pixabay and YouTube's library have no download API). Add to my music re-looks the track up
  at its source by id, checks the file, saves it under a new name and writes its licence row inside the README's
  table. Tests: 2 new (18 in test_post pass); phone-size run with real searches into the scratch project's music.
  Full suite not rerun (memory was short and the last run was stopped for it).

<!-- 2026-12-05T12:59:59+05:30 [implementation] [working-on] PLAN_004 I4 tours synced to music; end-to-end test -->
- With the user's permission closed their app (idle; its two processes only) to free the GPU. Full suite on the
  GPU: 275 passed (154 + 121).
- Built the sync the user asked for: social/sync.py + job post_sync re-time a tour so the camera arrives at and
  leaves every detail on a beat of the track picked for the video's pace, then render it with the music
  (-14 LUFS) as a "synced" version; "Pick a track and sync it" and "Sync to this" in the kit.
- New end-to-end test tests/test_e2e_post.py: one photo -> analysis -> 9:16 tour (AI frames) -> export -> track
  picked for the pace among three synthetic tracks -> synced (>= 80% of moves within a frame of a beat) -> 1080x1920
  H.264+AAC at -14 LUFS, offered in the kit. Passes (3 min).
- Real run on sample DSC06179 (scratch copy, 7 saved frames): calm pace -> "Screen Saver" -> 16/17 moments on a
  beat, max move 247 ms, 48.2 s, -14.0 LUFS. Fixed on the way: pace from busyness too (the first run took Carefree
  because sparse 120 BPM Screen Saver read "lively"; music_feel v2), a synced file named like the plain music
  version, and the start-beat chooser preferring starts where the track ran out of beats (unit test caught it).
  Group 2 rerun after the fixes: 121 passed.

<!-- 2026-12-05T13:02:06+05:30 [planning] [working-on] PLAN_004 I5 deferred -->
- The user deferred publishing via the Meta API: posting goes through the Share button. PLAN_004 I1-I4 built.

<!-- 2026-12-05T13:11:02+05:30 [verification] [working-on] share to Instagram confirmed on the phone -->
- The user confirmed Share to Instagram works on their S25 Ultra (the Web Share assumption in PLAN_004).

<!-- 2026-12-05T13:17:56+05:30 [planning] [new-plan] PLAN_005: deterministic frame order for detail tours -->
- The user gave the full design for deterministic frame orders (strategies, path-quality score, matcher, top 3,
  editor panel). Code facts checked. Created PLAN_005 (O1-O4), separate from PLAN_004 (I5 deferred).

<!-- 2026-12-05T13:28:41+05:30 [planning] [working-on] PLAN_005 editor design from the user -->
- UI per the user: an Order drop-down (Auto: top 3 picks, default; each strategy), orders on demand (Get orders), a
  click rearranges the tray so the next preview uses it. Shortest path (order: auto) removed from the menu (unused;
  one samples tour keeps it and renders as before until reordered).

<!-- 2026-12-05T13:35:10+05:30 [implementation] [working-on] PLAN_005 O1 -->
- O1 built: streams/frame_order.py (FrameSet: features, travel by vwn_length, 15 strategies in a table, path quality Q).
  9 tests pass. Held-Karp exact up to 12 frames (0.1 s for 12), nearest neighbour + 2-opt beyond.

<!-- 2026-12-05T13:37:08+05:30 [implementation] [working-on] PLAN_005 O2 -->
- O2 built: match() (descriptors, fits, best variant per family, 0.6 F + 0.4 Q, merging, reasons, top 3, your-order
  matches). Gate met; 16 tests pass.

<!-- 2026-12-05T14:03:28+05:30 [implementation] [working-on] PLAN_005 O3 order list in the editor -->
- O3 built per the user's UI: Order drop-down (Auto: top 3 picks, then each strategy), Get orders on demand, cards
  with an SVG map, plain reason, score + breakdown; Your order scored the same way (user's request mid-build); tap =
  strip reordered (matched by box), order keep, saved, so Update preview uses it. Endpoints /api/frame-orders and
  /api/{slug}/tour/{id}/orders. Reasons claim a line/ring only when the fit is >= 0.5.
- Found and fixed: rests with the default push-in weren't detected (only exact holds), so the carousel and the
  music sync missed them on push-in tours; social/carousel.dwells() now finds both. The e2e test now requires every
  frame's arrival and departure among the synced moments (it passed before without checking that).
- Tests: frame_order 18 (incl. endpoints and "the next plan follows a picked order"); e2e passes. Phone-size run on a
  scratch copy: your order 63 -> Smooth path 79. Full suite on the GPU (user's app stopped, idle): group 1 154 passed;
  group 2 stopped by Claude Code for low memory about halfway, no failures up to there.

<!-- 2026-12-05T14:12:22+05:30 [implementation] [working-on] Order moved to the Frame tab -->
- At the user's suggestion the Order section moved from the Video tab to the Frame tab (under All frames, next to
  the strip it rearranges). Checked at 412 px: shown on Frame, hidden on Video, Get orders works.

<!-- 2026-12-06T22:38:35+05:30 [planning] [new-plan] PLAN_006: video stabilisation (L1-optimal camera paths with crop constraint) + shake verdict judged after stabilisation -->
## 2026-12-06
- Created PLAN_006: all Cubbon Picnic phone clips were rejected as shaky (user labels: keep). Measured: fast shake
  low, rejections came from slow sway; vidstab on them helped 10-20%. User: stabilisation is a must, research better.
- PLAN_005 stays ACTIVE (O4 open); not superseded.

<!-- 2026-12-06T22:38:35+05:30 [implementation] [working-on] PLAN_006 S1-S5 -->
- Research: Gyroflow (needs gyro log), deep full-frame (too heavy), L1-optimal camera paths (chosen).
- Built analyzers/stabilize.py, renderers/stabilized.py; verdict on shake after stabilisation, sway scores only;
  config sway_sigma_s, sway_max, stabilize_max_crop; jitter_sigma_s 0.5 -> 0.15; VideoItem.stabilize_crop.
- Found on the way: the solver bought margin by zooming through the scale term (bounded to +-2%); a ladder of
  crops was slow (one solve with a framing-deviation cost instead); weights normalised to fps.
- Dry run (write=False): Cubbon 7/7 reject -> keep; samples 082238 reject -> keep. Renders checked visually.
- Tests: test_stabilize.py (9); shaky fixture now +-160/+-100 px (twice the crop margin). Full suite on the GPU
  (user allowed): 163 + 139 passed.

<!-- 2026-12-06T23:18:00+05:30 [implementation] [working-on] Sideways photos stood upright -->
- User: the last photo of the Cubbon montage (42569.jpg) was sideways. Cause: the file is stored sideways with no
  EXIF at all (forwarded), so there was nothing to apply. Face detection tried first and dropped (user: not reliable
  without people; it also "found" faces in foliage at wrong turns).
- Built: scene classifier tinylens/image-orientation-small (Apache-2.0, timm, CPU, no new dependency), only for
  untagged photos, 4-turn agreement, >= 0.85. Applied early (user's request): after metadata, before the copies
  (preview, thumb, master) are made; originals untouched. Turned copies cached apart (`<id>~t<turn>`). User control:
  `rotate:` in overrides.yaml, rotate buttons + Automatic in the photo panel (re-checks the folder).
- Checked: on tagged photos x4 turns, 10/196 single-shot answers wrong, all <= 0.83. Dry run: Cubbon 42569 turned
  270 (0.926), nothing else in Cubbon, Phone 2026-12-02 or samples. Tests: test_orientation.py (5, one with the real
  model); full suite 168 + 139 passed.
- The running app has the old code: its index parser forbids the new fields, so the user restarts it before analysing.
