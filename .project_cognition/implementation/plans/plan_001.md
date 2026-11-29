---
id: PLAN_001
created: 2026-11-29
status: SUPERSEDED
based_on: problem_statement v1
supersedes: none
---
# Plan 001: Local travel-media pipeline, MVP execution (Detail Tour + Smart Montage)

## Status (2026-11-29)
| Phase | State | Gate |
|---|---|---|
| 0 Environment | Done | `doctor`: all required checks pass; NVENC needs driver >= 610 (libx264 used meanwhile) |
| 1 Foundations | Done | Met: re-scan reads 0 files; adding 1 file reads 1 |
| 2 Ingest + quality | Built | **G1 open**: needs the user's labels (`samples/labels.yaml`) and real video clips |
| 3 Detail Tour | Built | **G2 met on real photos** (user: "captures my intended idea"); pacing is a user preference (`tour.max_pan_speed`) |
| 4 Montage visuals | Built | G3 met on real photos (60 s, 3 moments, frame-exact); real clips untested |
| 5 Montage audio | Built | G4: -14.0 LUFS, -1.2 dBTP, 18/18 cuts on the beat with music; real clip sound/speech untested |
| 6 Extras | Not started | Next: the user's deferred "user control + AI" requirements, then OTIO export / overlays / Whisper / streams 3-4 |

**Deviations from this plan as written** (details in `log.md`):
- Shot cuts use HSV-histogram distance, not PySceneDetect.
- CLIP ViT-B-32, not B-16 (the LAION aesthetic head exists for B-32).
- Photo masters are q97 4:4:4 JPEG, not PNG.
- Smart crop is a static per-shot crop.
- FFmpeg 9: graphs go via `-/filter_complex`, colour tags via `setparams`.
- `tour.max_pan_speed` stays 0.15, the value the approved tours used.
- Added beyond the plan:
  - growing small detected subjects to the pixel budget, subject/detector bonuses and an automatic reveal mode;
  - photo-rule relaxation for photo-only folders and montage pins;
  - beat refinement onto onsets and a limiter after loudnorm;
  - docs in `docs/` (USAGE, CONFIGURATION, DEPENDENCIES) guarded by `tests/test_docs.py`.

## Objective
Deliver the two MVP Idea Streams from `problem.md` (**Zoom & Pan Detail Tour** and **Smart Mixed
Montage**) as one CLI-driven local pipeline on the RTX 3050 Ti (4 GB VRAM) laptop. The pipeline must be
incremental, cached, explainable (every keep/reject has a reason) and re-plannable without re-running
inference. It is the foundation that later streams (Details & Sounds, Human Expressions) plug into.

## What Changed
This is the first plan. It is based on `proposed-approach.md`, with these revisions from review:
- **Renderer:** the main path is a Python sub-pixel frame generator piped into FFmpeg. Hyperframes moves to an optional overlay layer.
- **Camera maths:** camera paths are interpolated in log-zoom space, with van Wijk–Nuij pan/zoom for distant targets and a pan-speed limit.
- **Pixel budget:** based on measured real detail (effective resolution), not raw pixel count, and calculated per detail region.
- **Deferred:** Whisper and the LLM planner are out of the MVP. Speech detection uses Silero VAD.
- **Selection:** clips are chosen by optimization (window scoring + MMR diversity + duration budget), not thresholds alone.
- **Added:**
  - cache keys that include analyzer version and parameters
  - `overrides.yaml` for hand edits
  - a single-pass audio mix
  - per-device clock and timezone correction
  - an HTML contact sheet with a labeled evaluation loop
  - OpenTimelineIO export (post-MVP)

## Approach
Four stages connected by versioned data contracts:

1. **Ingest:** scan the folder, read metadata, hash files, make proxies, apply CPU quality metrics.
2. **Analyze:** run model passes one at a time inside a VRAM-guarded model manager.
3. **Plan:** each stream is a deterministic planner: `(index, style, overrides, seed) → edit_plan.json`.
4. **Render:** a single render path. Photos go through the frame generator, video segments through FFmpeg, both into a common
   silent intermediate format. The segments are then joined, audio is mixed once, and loudness is normalized.

Build order puts the cheapest convincing output first: foundations → ingest and quality (with tuning loop) → Detail Tour
→ Montage visuals → Montage audio → extras. Each phase ends at an acceptance gate checked against a real sample folder.

---

## Phases

### Phase 0: Environment and toolchain (≈0.5 day)
**Goal:** one command proves the machine can run everything.

| # | Task | Detail |
|---|---|---|
| 0.1 | System tools | `winget install Gyan.FFmpeg` (full build: zimg, libplacebo, vidstab, nvenc), `winget install astral-sh.uv`, `winget install OliverBetz.ExifTool`. Optional: `yt-dlp`. |
| 0.2 | Python env | `uv python install 3.12`; `uv init --package ssshots`; `uv venv --python 3.12`. Install CUDA PyTorch from the official cu12x index. |
| 0.3 | Core deps | `numpy opencv-python pillow pillow-heif imagehash xxhash scenedetect pydantic pyyaml typer rich jinja2 pytest` |
| 0.4 | Model deps (lazy) | `open_clip_torch transformers` (Florence-2), `silero-vad`, `librosa`, `panns_inference` |
| 0.5 | `ssshots doctor` | Checks: ffmpeg/ffprobe/exiftool versions; `h264_nvenc`, `hevc_nvenc` encoders; `zscale`, `tonemap`, `libplacebo`, `vidstabdetect`, `loudnorm`, `sidechaincompress`, `xfade` filters; `torch.cuda.is_available()` and free VRAM; `pillow_heif` decodes a sample; Windows long-path setting; free disk space for `.cache/`. |

**Accept:** `ssshots doctor` prints all green (or names exactly which optional feature is unavailable).

---

### Phase 1: Foundations (≈1.5 days)
**Goal:** skeleton, contracts, cache and logging, so every later phase only adds analyzers, planners or renderers.

**Repository layout**
```text
SSShots/
├── pyproject.toml
├── config/default_style.yaml
├── samples/                     # personal fixture folder (git-ignored media) + labels.yaml
├── src/ssshots/
│   ├── cli.py                   # typer: doctor|scan|analyze|plan|preview|render|report|eval|export
│   ├── core/
│   │   ├── config.py            # StyleConfig (pydantic) from style.yaml + CLI overrides
│   │   ├── schema.py            # Asset, Window, ROI, EditPlan… (pydantic, schema_version)
│   │   ├── cache.py             # content hashing + analyzer-versioned store
│   │   ├── timebase.py          # rational time, frames↔seconds, proxy↔source mapping
│   │   ├── decisions.py         # decisions.jsonl writer (asset, stage, verdict, reason, metrics)
│   │   ├── models.py            # GPU model manager (one model at a time, VRAM logging)
│   │   └── ffmpeg.py            # subprocess wrapper, filter graphs from file, errors
│   ├── ingest/                  # Phase 2
│   ├── analyzers/               # Phases 2–5
│   ├── streams/                 # detail_tour.py, smart_montage.py
│   ├── renderers/               # frames.py, segments.py, assemble.py, audio_mix.py
│   └── report/                  # contact sheet + render_report templates
└── tests/                       # unit tests on synthetic media + planner snapshot tests
```

| # | Task | Detail |
|---|---|---|
| 1.1 | Content hashing | Fast path: `(size, mtime_ns)` lookup in `.cache/files.json`. On a miss, compute `xxh3_128(size ‖ first 4 MB ‖ last 4 MB)` as the asset id. Store the path→id map so renamed or moved files hit the cache. |
| 1.2 | Analyzer cache | Layout: `.cache/assets/<id[:2]>/<id>/<analyzer>@<version>-<params8>.json` (`.npy` for arrays). Decorator: `@cached(analyzer="video_quality", version=3, params=cfg.quality)`. Changing a threshold invalidates only that analyzer's results. |
| 1.3 | Schemas | `schema.py` with `schema_version`. `ssshots schema` exports JSON Schema to `docs/schema/`. The `media_index/` layout: `assets.json` (small), `windows/<id>.json`, `rois/<id>.json`, `embeddings.npy` + `embeddings_index.json`. |
| 1.4 | EditPlan model | `meta{stream, style_hash, index_version, seed, fps}`. `video_track[]`: `{id, src, in_f, out_f, kind: clip/photo, framing, camera_keyframes?, transition, reason, scores}`. `audio_tracks[]`: `{role: sync/music/sfx, src, in_f, out_f, gain_env[], fade_in, fade_out}`. All times are integer frames at `meta.fps`. |
| 1.5 | Overrides | `overrides.yaml`: `ban: [glob/id]`, `pin: [id@t0-t1]`, `roi: {id: [[x1,y1,x2,y2]…]}`, `duration: {item_id: s}`, `order: […]`. The planner applies them last and records `reason: override`. |
| 1.6 | Decisions log | Every stage appends to `out/<run>/decisions.jsonl`; the reports are generated from it. |
| 1.7 | Model manager | A `with gpu_model("florence2-base") as m:` context loads, runs and unloads (`del` + `torch.cuda.empty_cache()`), records `max_memory_allocated`, and warns above 3.0 GB. Falls back to CPU when CUDA is unavailable. |
| 1.8 | Synthetic test media | `tests/fixtures/make.py` generates the following with ffmpeg (nothing large is committed): `testsrc2` steady; shake injected by per-frame random `crop` offsets; blur via `gblur`; VFR via `setpts` jitter; dark "pocket" clip; portrait 1080×1920; HLG-tagged 10-bit clip; burst of near-duplicate JPEGs. |

**Accept:** `pytest` is green. The second `ssshots scan samples/` completes in under 5 s with 0 new work. Adding one file → exactly 1 asset processed.

---

### Phase 2: Ingest, normalization and quality filter (≈4 days)
**Goal:** a trustworthy `media_index/` and a contact sheet whose keep/reject decisions you agree with.

| # | Task | Detail |
|---|---|---|
| 2.1 | Metadata scan | One batched `exiftool -json -n -G` call for all files, plus `ffprobe -show_streams -show_format` per video, run in parallel (pool of 8). Derive: display dims after rotation (`displaymatrix` / EXIF Orientation), `is_vfr` (`avg_frame_rate` ≠ `r_frame_rate`, or variance in a PTS-delta sample), `hdr` (`color_transfer` ∈ {`arib-std-b67`, `smpte2084`}), bit depth, `device_id` (Make+Model+serial if present), GPS. |
| 2.2 | Time normalization | Photos: `DateTimeOriginal` + `OffsetTimeOriginal`, falling back to the configured trip timezone. Videos: QuickTime `CreationDate` (has an offset) before `creation_time` (UTC). Store `time_utc`, `time_source` and `confidence`. Device clock-offset correction comes in Phase 4. |
| 2.3 | Photo proxies | Decode with EXIF transpose (pillow-heif for HEIC) and convert to sRGB. Write an analysis proxy (1024 px long side) and, lazily, a render master (≤6144 px long side, Lanczos). Write a thumbnail for the report. |
| 2.4 | Video proxies | Analysis proxy: long side 960, CFR 15 fps, HDR tonemapped to SDR (`zscale→tonemap=hable→bt709`), source PTS origin kept; store the `proxy_t ↔ source_t` mapping in the asset record. Audio: 16 kHz mono WAV. At most 3–4 concurrent ffmpeg jobs; NVDEC decode where available. |
| 2.5 | Photo quality | Sharpness: 90th-percentile tile Laplacian variance on an 8×8 grid, so shallow depth-of-field shots pass. Exposure: percentage of clipped highlights and shadows. Burst/duplicate groups: pHash Hamming ≤ 6 **and** taken within 10 s; keep the best by sharpness (later aesthetics) and reject the rest with `reason: duplicate_of:<id>`. Below `min_photo_px`: `reason: low_resolution`. |
| 2.6 | Shot detection | HSV-histogram (Bhattacharyya) distance computed in the same decode pass as the motion metrics; it ignores camera shake and pans. *(Changed from PySceneDetect: its per-pixel signal flagged every shaky frame as a cut, and it needed a second decode.)* |
| 2.7 | Camera motion | Per proxy frame: track features (`goodFeaturesToTrack` + LK flow) → `estimateAffinePartial2D` → `(dx, dy, dθ, ds)`. Accumulate the trajectory; smooth it with a Gaussian of σ ≈ 0.5 s to get the **intended motion**. **Jitter** = RMS of the residual, normalized by the frame diagonal. Also store intended pan speed. |
| 2.8 | Per-frame quality | Sharpness (Laplacian variance relative to the clip median, plus an absolute floor), brightness mean and std, edge density. **Pocket/ground shot**: very low brightness or edge density for more than 1 s, or an extreme tilt-down plus motion blur. |
| 2.9 | Start/stop trim | In the first and last 1.2 s, trim to the first and last frames where jitter < threshold (minimum trim 0.3 s, maximum 1.2 s). Log `trimmed_start: 0.6s (jitter)`. |
| 2.10 | Candidate windows | Within each shot, slide windows of 1.5–5.0 s in 0.5 s steps. Per window: `sharp`, `jitter`, `pan_speed`, `motion_energy`, `exposure_ok`. Reject windows with `too_shaky`, `blurry`, `pocket` or `too_dark`; keep the rest as candidates for the planners. |
| 2.11 | Audio basics (CPU) | RMS envelope (10 Hz), transient peaks, Silero VAD speech segments. Stored per asset. |
| 2.12 | Contact sheet | `ssshots report` → `out/report/index.html`: grid of assets and windows (keyframe thumbnails), green kept / red rejected, reason chips, score bars, filter by reason, sort by score. Self-contained static HTML. |
| 2.13 | Evaluation loop | `samples/labels.yaml` (asset or window → `keep/reject[:reason]`). `ssshots eval quality` prints a confusion matrix per reason and an optional `--sweep jitter_max=0.004:0.012:0.001` to tune thresholds into `default_style.yaml`. |

**Sample folder required before this phase ends** (`samples/`, about 30 real files): iPhone HEIC; iPhone HLG HDR `.mov`; an Android `.mp4`; one portrait clip; one VFR clip; one pocket/ground clip; one intentional smooth pan; one genuinely shaky walk; one burst of 5; one blurry photo; one 24 MP+ detail-rich photo (architecture, market, carving); clips from 2 devices at the same place.

**Accept (gate G1):** ≥90% agreement with `labels.yaml` on keep/reject; no intentional pan rejected as shaky; full scan + analysis of 30 files < 3 min; rerun < 5 s.

---

### Phase 3: Starter Idea #2, Detail Tour (≈5 days)
**Goal:** a judder-free, never-pixelated 1080p tour across 3–4 details of a photo, ending in a reveal.

| # | Task | Detail |
|---|---|---|
| 3.1 | Candidate regions (GPU, one model) | Florence-2-base, fp16, about 1 GB: `<OD>` + `<DENSE_REGION_CAPTION>` on the 2048 px master plus a 2×2 tiled pass for small details. CPU add-ons: OpenCV fine-grained saliency → connected components → boxes; a grid fallback over the high-detail tiles. Merge all candidates. |
| 3.2 | Shape normalization | Expand each box to the **output aspect** (16:9 or 9:16) with a 15% margin and clamp it to the image. Boxes that cannot fit are shrunk or dropped. |
| 3.3 | Scoring | `detail` = high-frequency energy of the crop at native scale; `effective_res` = energy kept after downscaling to output size and back, which catches phone over-processing; `aesthetic` = LAION aesthetic head on the CLIP embedding of the crop; `interest` = CLIP similarity to positive prompts (e.g. "intricate carving", "food close-up", "textured fabric", "hand-painted sign") minus negatives ("plain wall", "empty sky", "floor", "blurry"). The weighted sum goes in `config`. |
| 3.4 | Pixel budget | Require `crop_px_w ≥ out_w × min_native_ratio` (default 0.8) **and** `effective_res ≥ τ`. Store `max_safe_scale` per region and reject failures with `reason: low_resolution`. A photo needs at least 2 valid regions to be tour-eligible. |
| 3.5 | Selection | Greedy by score, accepting a region only if IoU < 0.25 with every chosen one and the centre distance > 0.15 × image diagonal. Keep `n_details` (default 3, maximum 5). |
| 3.6 | Ordering | Brute-force all permutations (≤120): minimize total path length + λ × number of direction reversals + a penalty if the last detail is far from the image centre (so the reveal is pleasant). |
| 3.7 | Camera path | State `(cx, cy, w)` in source pixels, with `z = log w` interpolated. Segments: optional 0.8 s establishing shot (config) → push in to D1 → dwell (2.0–3.0 s with 1–2% micro-drift in scale and position) → move to D2 … → **reveal** to the full frame (or best output-aspect frame) with exponential ease-out over 3–4 s. Moves between distant details follow the van Wijk–Nuij ρ-path (zoom out while panning); near ones use eased log-lerp (smootherstep). |
| 3.8 | Motion limits | After building the path, sample every frame: screen-space velocity ≤ `max_pan_speed` (default 0.15 screen widths/s) and zoom rate ≤ `max_zoom_rate`. Stretch any offending segment and re-check. |
| 3.9 | Frame renderer *(built: trilinear pyramid blend; verified no pop at level switches; masters stored as q97 4:4:4 JPEG, not PNG)* | `renderers/frames.py`: per frame, build the affine from `(cx, cy, w)`, pick the image-pyramid level so the remaining downscale is 1–2× (prevents aliasing and shimmer), and `cv2.warpAffine(..., INTER_CUBIC)` at float precision. Frames are generated in a process pool with ordered reassembly and piped as `rawvideo bgr24` → `h264_nvenc -preset p6 -tune hq -rc vbr -cq 19 -pix_fmt yuv420p` with bt709 tags. Default 30 fps (60 fps optional). |
| 3.10 | Aspect modes | When a landscape photo goes into 9:16: `reveal_mode: crop` (end on the best 9:16 frame) or `blurfill` (full photo over a blurred, darkened fill). Config default is `crop`. |
| 3.11 | Planner + CLI | `streams/detail_tour.py` writes an `edit_plan.json` with `camera_keyframes`. Commands: `ssshots plan --stream detail_tour --input samples/ [--photos id…]`, `ssshots preview` (540p, frame step 2), `ssshots render` (1080p/4K). Also supports a multi-photo tour (several photos joined with crossfades). |
| 3.12 | Overrides | `roi:` pins exact boxes; `duration:` changes dwell. Re-planning applies them in seconds, without inference. |
| 3.13 | Tests | Unit: the path solver respects the speed limit; IoU constraint; pixel budget never violated (assert over every rendered frame's source/output scale). Snapshot: the plan is byte-identical for a fixed seed. |

**Accept (gate G2):** for 3 sample photos, tours render with no visible judder or shimmer at 1080p30 (frame-stepped review); measured max upscale ≤ 1/0.8; a 20 s 1080p tour renders in < 60 s; preview in < 10 s.
**Fallback decision at G2:** if aliasing or judder can't be solved in the Python renderer within 1 extra day, render tours with Hyperframes/GSAP from the same `camera_keyframes` (the plan contract is unchanged).

---

### Phase 4: Starter Idea #1, Smart Montage visuals (≈5 days)
**Goal:** a coherent, chronological montage of the best windows and matching photos, with correct framing and colour.

| # | Task | Detail |
|---|---|---|
| 4.1 | Embeddings (GPU, one model) | open_clip ViT-B-32 (changed from B-16 in Phase 3: LAION publishes its aesthetic head for B-32) on photo proxies and window mid-frames, giving `embeddings.npy`; LAION aesthetic head → `aesthetic` per item. |
| 4.2 | Device clock correction | For cross-device pairs with CLIP cosine > 0.9 and a time difference < 2 h: a per-device median offset, accepted if MAD < 60 s and n ≥ 3. Apply it to `time_utc` and log `clock_offset: +3h02m (n=7)`. |
| 4.3 | Moments | Split the timeline into moments when the time gap > 20 min or the GPS jump > 500 m (both in config). |
| 4.4 | Selection | Duration budget = `target_duration`. Allocate to moments ∝ √(candidate count × mean score). Within a moment, run greedy **MMR** (λ = 0.7) over clip windows and photos using `score = w·[sharp, steady, aesthetic, motion, audio_interest]`. Constraints: photo share ≤ `max_photo_ratio`; ≤ 2 photos in a row; no two windows from one clip closer than 3 s; at most N windows per clip. Final order is chronological. |
| 4.5 | Photo pairing | Place photos next to the clip in the same moment that has the highest CLIP similarity (filling a narrative gap between clips). |
| 4.6 | Pacing | Presets `calm/medium/energetic` give a mean shot length (e.g. 3.5/2.6/1.8 s) and clip-length clamps of 1.5–4.5 s. Photos get 2.5–3.5 s with a subtle **3–6% drift** using the Phase 3 camera engine, aimed towards the most salient region. |
| 4.7 | Framing *(built: smartcrop is a static per-shot crop on the mean saliency centroid; tracked crop deferred)* | Portrait source into 16:9: `blurfill` (default) or `smartcrop`. Landscape into 9:16: `smartcrop`, following a saliency or face centroid smoothed with a 1 s Gaussian so the crop never jerks. Never stretch; only add bars if `framing: letterbox` is set explicitly. |
| 4.8 | Segment renderer | `renderers/segments.py`: per clip, run ffmpeg from the **original** with accurate seek (`-ss` after `-i` for short windows, or before `-i` with keyframe snapping verified). HDR chain: `zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p` (libplacebo when available). Then `fps=30` CFR → framing → optional two-pass `vidstab` for borderline-jitter windows → **intermediate spec**: output resolution, 30 fps, yuv420p, bt709, silent, `h264_nvenc -cq 16 -g 15`. |
| 4.9 | Assembly | `renderers/assemble.py`: build one filter-graph file (`-/filter_complex`) with `concat` for hard cuts and `xfade` (0.3–0.5 s) where the plan asks for a dissolve (moment changes). Output a silent master video. |
| 4.10 | Planner + CLI | `streams/smart_montage.py`; `ssshots plan --stream smart_montage`; `ssshots preview`/`render`; `render_report.txt` generated from `decisions.jsonl`, listing every selected item and why, plus the top rejected candidates and why they lost. |
| 4.11 | Tests | Snapshot plan determinism; chronology invariant; duration within ±5% of target; no item violates the framing rules (render metadata check: output dims constant, no padding unless `letterbox`). |

**Accept (gate G3):** a 60–90 s montage from the 30-file sample with no black bars or stretching, HDR clips matching SDR clips in brightness and colour by eye, chronological order, no near-duplicates, and a report that explains every choice; 540p preview < 30 s.

---

### Phase 5: Montage audio (≈3 days)
**Goal:** clean, click-free, level-consistent sound, with optional beat-synced music.

| # | Task | Detail |
|---|---|---|
| 5.1 | Speech-safe cuts | Nudge window in/out points (±0.4 s of slack) out of VAD speech segments; if that's impossible, choose a different window. |
| 5.2 | Sync-audio track | Per clip, take source audio with a minimum fade of 20–40 ms at each end (prevents clicks), plus **J/L-cut** leads and tails of 0.3–0.8 s when neighbouring clips belong to the same moment. Photos: room tone from the neighbouring clip at −12 dB, or silence under the music. |
| 5.3 | Audio tags | PANNs CNN14 (about 0.3 GB, GPU or CPU) at 1 s resolution → `audio_tags` per window; `audio_interest` feeds back into the Phase 4 score (waves, bells, sizzle, laughter rank up; wind and handling noise rank down). |
| 5.4 | Music (optional) | `style.music: path` (or `yt-dlp` into `music/` with a license note in the report). `librosa.beat.beat_track` + onset strength → beats and an estimated downbeat. Snap cut points to the nearest beat within ±0.25 s, using window slack; put moment changes on downbeats. Fit or trim the music to length with a 2 s fade-out. |
| 5.5 | Ducking | Build a deterministic **gain envelope** from VAD and high-interest ambient segments (music −10 dB under speech, −6 dB under featured ambience, 150 ms attack, 400 ms release). It is stored in `audio_tracks[].gain_env`, so it can be inspected and overridden. |
| 5.6 | Mix | `renderers/audio_mix.py`: one ffmpeg graph: `atrim/adelay/afade/volume(envelope)` per item → `amix` per bus → buses mixed → `loudnorm` **two-pass** (I = −14 LUFS, TP = −1 dBTP, LRA = 11), then muxed with the silent video by stream copy. |
| 5.7 | Tests | Click detector (max sample-to-sample jump at every cut is under a threshold); measured integrated loudness within ±1 LU of target; no VAD segment is cut inside its span; beat-snap error ≤ 1 frame where snapping was applied. |

**Accept (gate G4):** a full montage with music sounds clean on headphones at every cut, loudness is −14 ± 1 LUFS, and speech is never chopped mid-word on the sample.

---

### Phase 6: Polish and extensibility (open-ended; pick by value)
1. **OpenTimelineIO export** (`ssshots export --otio/--fcpxml`) to finish in DaVinci Resolve or Kdenlive.
2. **Hyperframes overlay layer:** titles, location cards and collages rendered with alpha (ProRes 4444 / VP9 alpha) and composited in `assemble.py`.
3. **4K output path** (pixel budget recalculated for 3840 width; fall back automatically to 1080p per item when the budget fails).
4. **Whisper** (`faster-whisper small int8`) for captions and as an input to dialogue-led streams.
5. **Stream 3: Details & Sounds.** Planner over `audio_tags` × close-up windows (Phase 3 region scoring reused on video frames).
6. **Stream 4: Human Expressions.** MediaPipe Face Landmarker + HSEmotion peaks → reaction windows.
7. Steady-video detail tours (locked-off shots only, crops rendered natively in FFmpeg).

---

## Cross-cutting practices
- **Determinism:** fixed seeds; model names and versions recorded in `meta`; no wall-clock time inside plans; a plan diff is human-readable.
- **VRAM discipline:** exactly one model resident at a time; the peak is logged per pass; the run fails fast with a clear message if the projected peak exceeds 3.5 GB.
- **Windows:** `pathlib` everywhere; always pass filter graphs from a file (`-/filter_complex <file>`; FFmpeg 9 removed `-filter_complex_script`); set colour tags with the `setparams` filter (FFmpeg 9 ignores output `-color_*` flags); quote paths; UTF-8 for subprocess I/O; test Unicode and space-containing filenames.
- **Performance targets (30-file sample):** ingest + CPU analysis < 3 min; GPU passes < 2 min total; 540p preview < 30 s; 1080p 90 s montage < 3 min.
- **Definition of done per phase:** gate criteria met, `pytest` green, `decisions.jsonl` covers every new verdict, `default_style.yaml` documents new parameters.
- **ADRs to record** (via `/new-adr`): renderer choice; cache keying; overrides layer; single-pass audio mix; Whisper and LLM deferral.

## Timeline (focused-effort estimate)
| Phase | Effort | Cumulative | Output you can see |
|---|---|---|---|
| 0 Env | 0.5 d | 0.5 d | `doctor` all green |
| 1 Foundations | 1.5 d | 2 d | cached scans, schemas |
| 2 Ingest + quality | 4 d | 6 d | **contact sheet** (G1) |
| 3 Detail Tour | 5 d | 11 d | **first real video** (G2) |
| 4 Montage visuals | 5 d | 16 d | silent montage (G3) |
| 5 Montage audio | 3 d | 19 d | **finished montage** (G4) |
| 6 Extras | open | n/a | n/a |

## Assumptions
- About 30 representative real files (the list in Phase 2) are available before G1.
- The Gyan full FFmpeg build exposes `h264_nvenc`, `zscale`, `tonemap`, `vidstab`; the NVIDIA driver supports NVENC/NVDEC on the 3050 Ti.
- CUDA PyTorch wheels for Python 3.12 install cleanly on this machine.
- Florence-2-base, open_clip ViT-B-16, PANNs CNN14 and Silero VAD each run under 1.5 GB VRAM (fp16 where applicable).
- 1080p30 output is the main target; 4K is best-effort.
- Enough free disk space for `.cache/` (budget about 15% of the input size for proxies and masters).

## Risks
| Risk | Impact | Mitigation |
|---|---|---|
| Proxy↔source time mapping errors | Every cut lands wrong | Keep the source PTS origin in proxies; unit test round-trip mapping on VFR fixtures; render-time frame check of 3 random cuts against proxy thumbnails. |
| Thresholds don't generalize | Good footage rejected or junk kept | Relative (per-clip) metrics + absolute floors; the G1 labeled evaluation loop; all thresholds in config. |
| Detail regions are sharp but boring | Tours feel random | Combined CLIP interest + aesthetic scoring; `roi:` overrides; review 10+ photos at G2 and adjust the prompt lists. |
| Aliasing or judder in the Python renderer | Tour looks cheap | Pyramid prefiltering, speed limits, 60 fps option; Hyperframes fallback at G2. |
| HDR tone-mapping mismatch (Dolby Vision 8.4 metadata) | Washed-out or dim clips | Treat DV 8.4 as HLG; libplacebo path when present; side-by-side frame check in the contact sheet. |
| Windows tooling friction (wheels, long paths, codecs) | Days lost on setup | Python 3.12 pinned via uv; `doctor` checks up front; avoid mediapipe/insightface until Phase 6. |
| Scope creep into later streams | MVP never ships | Phase 6 items are strictly after G4. |

## Out of Scope
- Cloud rendering, paid APIs, LLM-driven editorial planning, generative video or upscaling models.
- Whisper transcription and captions (Phase 6, after the MVP).
- Streams 3 and 4 implementation (only the data hooks: `audio_tags`, region scoring reused later).
- GUI or web editor (editing happens through `edit_plan.json`, `overrides.yaml` and OTIO export).
- RAW/DNG photos, 360° or multi-cam sync, live photos as motion.
- Publishing or distribution, and music licensing beyond a license note in the report.
