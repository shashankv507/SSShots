---
active_plan: plan_002
updated: 2026-11-29
state: plan-002-ui-4-built
---
# Architecture: Current State

**Status:** PLAN_001 (MVP) built; PLAN_002 UI-1 (foundation: `ssshots ui`, jobs, run records, Runs/Media/Decisions/Outputs/Status) built; UI-1..UI-4 built (runs, media, Tour Studio, Tune, Timeline + render comparison). PLAN_002 complete pending user review.
`samples/` plus labels; **gate G2** needs a visual judder check of a tour of a real high-res photo.
Target design: `plans/plan_001.md`.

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
| `core/capabilities.py` | Probes encoders (real test encode), filters, HLG tonemap → `.cache/capabilities.json` |
| `core/ffmpeg.py` | `ffmpeg()` (filter graphs via `-/filter_complex <file>`), `ffprobe_json()`, `encoder_args()` (NVENC or libx264 from capabilities), `BT709_SETPARAMS` |
| `core/hashing.py` | Asset id = xxh3_128(size + first/last 4 MiB); `FileRegistry` (size, mtime_ns) fast path in `.cache/files.json` |
| `core/cache.py` | `AnalyzerCache`: `.cache/assets/<id[:2]>/<id>/<analyzer>@<ver>-<params8>.{json,npy}`, `get_or_compute`, `media_path` |
| `core/io.py` | Atomic writes |
| `core/config.py` | `StyleConfig` (strict pydantic) from `config/default_style.yaml` ← user style ← dotted overrides |
| `core/timebase.py` | Rational rates, frame↔second conversion, `ProxyMap` (proxy↔source time) |
| `core/schema.py` | `Asset`, `Window`, `ROI`, `MediaIndex`, `EditPlan` (`VideoItem`, `AudioItem`, `CameraKey`), JSON Schema export |
| `core/overrides.py` | `overrides.yaml` (ban/pin/roi/duration/order), parsed as strings so id prefixes are kept intact |
| `core/decisions.py` | `DecisionLog` JSONL per stage; `read_decisions` |
| `core/models.py` | `gpu_model()`: one model resident at a time, peak VRAM logged, 3.5 GB hard limit |
| `core/workspace.py` | Paths: shared `.cache/`, per-input `out/<slug>/` (media_index, logs, overrides, streams) |
| `ingest/scanner.py` | Discover → identify (parallel hashing) → incremental `assets.json`; duplicate-file and moved-file handling |
| `ingest/metadata.py` | Batched exiftool + ffprobe + PIL header: display dims/rotation, HDR, bit depth, VFR (packet spacing), audio, origins, device id, GPS, `time_utc` with source + confidence |
| `ingest/images.py` | HEIC registration, EXIF transpose, ICC → sRGB, fast JPEG draft decode |
| `ingest/proxies.py` | Video proxy (960 px, 15 fps CFR, HDR tonemapped, bt709), 16 kHz WAV, 1024 px photo proxy + thumb, on-demand 6144 px master |
| `analyzers/photo_quality.py` | Cached metrics (tile-p90 sharpness, clipping, pHash) → verdicts (low_resolution, blurry, over/underexposed, burst `duplicate_of`) |
| `analyzers/video_quality.py` | Cached per-frame matrix (luma, edges, sharpness, LK+affine camera motion, subject motion, HSV-histogram scene distance) → shots, trims, pocket runs, 0.5 s cells, scored windows, verdicts |
| `analyzers/audio_basic.py` | 10 Hz RMS envelope, transient peaks, Silero VAD speech segments |
| `ingest/analyze.py` | Orchestrator; `write=False` mode for sweeps |
| `report/contact_sheet.py` + template | Self-contained HTML: thumbnails, verdict, reason chips, per-clip timeline (cells, trims, cuts, kept windows), filters |
| `eval/quality.py` | labels.yaml init (pre-filled), agreement/confusion/reason accuracy, threshold sweeps |
| `analyzers/vision_models.py` | Florence-2-base (fp16) object boxes; CLIP ViT-B-32 + LAION aesthetic head; prompt lists |
| `analyzers/rois.py` | Detail candidates in output aspect (windows, saliency peaks, Florence boxes) scored by detail/saliency/interest/aesthetic + effective-resolution factor k; cached per photo + aspect |
| `renderers/camera.py` | Eases, `VWNPath` (van Wijk–Nuij), `sample`, `clamp_view`, `camera_frames`, `motion_stats` |
| `streams/detail_tour.py` | Photo choice, `select_details` (budget/overlap/zoom), `order_details` (shortest vWN path), `build_camera` (speed-limited), plan + `media_index/rois/<id>.json` |
| `renderers/frames.py` | `PhotoFrameRenderer`: trilinear pyramid, sub-pixel cubic warp, blurfill composite; threaded `render_photo_item` |
| `renderers/render_plan.py` | Per-item intermediates → one-graph assembly (xfade/concat) → output; `render_report` |
| `core/ffmpeg.py` `FrameWriter` | Raw BGR pipe → H.264 with explicit BT.709 RGB→YUV |
| `analyzers/embeddings.py` | CLIP embeddings: 1 per photo, 1 per second of video (window = mean of its samples); aesthetic + interest |
| `streams/smart_montage.py` | Candidates (kept windows + photos), clock offsets, moments, joint scoring, MMR selection with quotas and rules, ordering, items (photo drift, clip framing, stabilize flag) |
| `renderers/segments.py` | Clip → intermediate: accurate seek, HDR tonemap, CFR, two-pass vidstab, framing graph, exact frame count |
| `analyzers/music.py` | Track → beats (librosa, refined onto fine onsets), downbeat phase, tempo; cached by content id |
| `analyzers/audio_tags.py` | PANNs CNN14 per-second AudioSet tags → ambient `interest` (featured minus nuisance classes) |
| `streams/montage_audio.py` | `safe_span` (speech-safe cuts), `snap_to_beats`, `sync_items` (J/L-cuts, fades, dull-sound gain), `music_envelope` (ducking), `music_item` |
| `renderers/audio_mix.py` | Decode → gain/fades/envelope in numpy → sum → two-pass loudnorm + limiter → mux (video copied) |
| `ops.py` | Shared analyze / plan / render operations used by the CLI **and** UI jobs (one code path, one run record each) |
| `core/runs.py` | Run records `out/<input>/runs/<ts>-<command>.json`: stages, recompute counts, GPU models + peaks, summary, log, errors |
| `ui/server.py` | FastAPI app (127.0.0.1): inputs registry, assets/inspector, thumbs and seekable proxies, decisions, runs, outputs (stale-render check), guarded edits, jobs + SSE; path-traversal guard |
| `ui/jobs.py` | Single-worker job queue (keeps one GPU model at a time) over `ops`, live logs incl. pipeline warnings |
| `ui/edits.py` | Round-trip (comment-preserving) edits of `overrides.yaml` (ban/pin) and `labels.yaml`, mtime-guarded (409 on conflict), validated before write |
| `ui/static/` | No-build frontend (index.html, app.js, style.css): Runs, Media + inspector (SVG charts, ROI overlay), Decisions, Outputs, Status, Jobs drawer |
| `ui/studio.py` | Tour Studio: DZI tiles from the master, per-frame budget/overlap checks (planner's `user_frame`), AI suggestions from cached candidates (never runs a model inline), side-effect-free camera-path preview, single-frame renders |
| `ui/static/studio.js` + `vendor/openseadragon.min.js` | Studio frontend: deep zoom, aspect-locked draw/move/resize, suggestions accept/dismiss, frames list (labels, dwell, fix/keep-soft, reorder), mode/order, path overlay, scrub, photo strip |
| `core/overrides.py` `TourSpec` | `tour:` per photo: mode auto/assist/manual, order keep/auto, frames (box, dwell_s, label, keep_soft), dismissed; legacy `roi:` = manual |
| `core/config_meta.py` | Single source for every setting's description, "when to change", cost (verdict/plan/analysis) and slider range; Tune tabs |
| `docs_gen.py` | Generates docs/CONFIGURATION.md from the model + config_meta (`ssshots docs`); a test fails if stale |
| `ui/tune.py` | Tune backend: settings schema, profiles in config/styles/ (only non-default keys), live re-score via `analyze(write=False)` with flips vs index + label agreement, sweeps |
| `ui/static/tune.js` | Tune screen: sectioned forms with cost badges and reset, live effect, sweep chart, profiles; app.js also: folder picker, music dropdown, Media sort, chart click-to-seek |
| `ui/static/timeline.js` | Timeline: picture/clip-sound/music lanes with beats and playhead over the latest render; pin/ban/drag-reorder into overrides.yaml; re-plan with the last plan's settings; side-by-side render comparison with shot diff |
| `ops.archive_render` | Before each render: copies `<name>.mp4/_report.txt/_plan.json` to `history/` (newest 3 per name); the plan snapshot is written only after a successful render |
| `streams/smart_montage.apply_order` | `overrides.yaml order:` — listed files swap into each other's slots; the rest stays chronological |
| `cli.py` | `doctor`, `scan`, `analyze`, `report`, `eval init`, `eval quality`, `plan --stream detail_tour\|smart_montage`, `preview`, `render`, `schema` |
| `tests/fixtures/make.py` | Synthetic media cropped from a photo-like texture with known motion: steady, smooth pan, shake, blur, pocket, portrait, VFR, HLG, two shots, rotation metadata, burst, EXIF-rotated + dated, HEIC, 12 MP, tiny |

## Key design points (Phase 2)
- **Metrics are cached, verdicts are not.** Changing any `quality.*` threshold re-runs only the evaluation (sub-second), which is what makes sweeps cheap.
- **Shake vs pan:** camera trajectory (cumulative centre translation) smoothed with σ = 0.5 s; jitter = residual RMS. Tracks are built per shot so a cut never reads as motion.
- **Shot cuts** use histogram distance (shake-invariant) instead of PySceneDetect.

## Conventions
- Timeline = integer frames at plan fps. Source in/out = source seconds (µs-rounded), origin = first video PTS.
- Every verdict goes through `DecisionLog` (reports are generated from it).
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
