# SSShots — Independent Project, Model & UI Review Report

**Date:** 2026-11-29  
**Scope:** Independent code, model-stack, pipeline, and UI/UX review of `c:\Dev\SSShots` (`PLAN_001` Phases 0–5 + `PLAN_002` UI-1 & UI-2 WIP).  
**Intended Use:** Actionable handoff for bug fixes (P0/P1) and architecture/UI/model improvements (P2+).

---

## 1. Executive Summary

SSShots is a well-architected, deterministic, cache-backed local editing pipeline that solves real multimedia engineering problems rather than wrapping brittle shell scripts.

### Key Architectural Strengths
- **Right-sized rendering pivot (`src/ssshots/renderers/frames.py`, `camera.py`, `core/ffmpeg.py`):** Replacing headless Chromium frame capture with `PhotoFrameRenderer` (trilinear mipmap pyramid + float-precision bicubic `cv2.warpAffine` + van Wijk–Nuij `VWNPath` camera curves) piped into FFmpeg via `FrameWriter` (`BT709_SETPARAMS`) eliminates `zoompan` stair-stepping, mip popping, and Chromium memory crashes.
- **Strict 4 GB VRAM safety (`src/ssshots/core/models.py`):** `gpu_model()` enforces one resident GPU model at a time (`VRAM_WARN_BYTES = 3.0 GB`, `VRAM_LIMIT_BYTES = 3.5 GB`) with explicit `gc.collect()` + `torch.cuda.empty_cache()` cleanup and peak VRAM telemetry.
- **Threshold-independent metric caching (`analyzers/video_quality.py`, `photo_quality.py`):** Raw per-frame/per-photo measurements are cached in `.cache/assets/` while verdicts and thresholds evaluate in sub-second passes—ideal for sweeps and live UI tuning.
- **Frame-exact timeline & audio mixing (`renderers/render_plan.py`, `streams/montage_audio.py`, `renderers/audio_mix.py`):** Enforcing `settb=1/{fps},setpts=N` across all `xfade`/`concat` joins prevents microsecond timestamp drift; mixing at 48 kHz in NumPy with equal-power fades + two-pass `loudnorm` + `alimiter` ensures zero cut clicks and `-14 LUFS` compliance.
- **Unified CLI/UI core (`ops.py`, `ui/edits.py`, `ui/studio.py`):** CLI and UI share `ops.py` (guaranteeing byte-identical plans), YAML edits preserve comments via `ruamel.yaml` with `mtime_ns` conflict checks (`409`), and Tour Studio serves DZI tiles from the exact `6144 px` render master.

### Verification Scope Note
- In the sandboxed environment, running `.venv\Scripts\python.exe -m pytest -q` passed **71 pure-unit tests**; **53 fixture-setup tests errored** at the session-scoped `analyzed` fixture (`tests/conftest.py`) with `OSError: [WinError 623]` when spawning external `ExifTool\exiftool.exe` outside the workspace sandbox. All pipeline findings below are from direct source inspection plus those 71 passing unit tests; full-suite execution (`uv run pytest`) and real phone video validation (**Gate G1**) remain to be run in an unsandboxed user shell.

---

## 2. Pipeline & Core Bugs / Edge Cases to Fix (Actionable Backlog)

### P0 / High-Impact Correctness Issues

1. **`smart_montage.py` — `xfade` head-pull ignores `win0` and source boundary (`src/ssshots/streams/smart_montage.py#L418-L440`)**
   - **Current behavior:** When `moment_change` creates a dissolve (`tr.kind == "xfade"`), `n += tr.dur_f` and clip `src_in_s` shifts earlier:
     ```python
     src_in_s = round(max(0.0, c.t0 - (tr.dur_f / fps if tr.kind == "xfade" else 0)), 3)
     ```
   - **Problem:**
     1. It never clamps against `c.win0` (the start of the quality-approved window), so a dissolve can pull in trimmed record-start shake or blurry frames before `win0`.
     2. If `c.t0 < tr.dur_f / fps`, `max(0.0, ...)` clamps `src_in_s` to `0.0` while `n` stays expanded by `tr.dur_f`, causing the clip to read past `c.t1` (possibly past `win1` or hitting `tpad` freeze-cloning at EOF).
   - **Suggested fix:** Check available pre-roll `(c.t0 - c.win0) >= tr.dur_f / fps` (or pull forward only within `[c.win0, c.win1]`, shifting `t1` / adjusting `dur_f` or falling back to a hard cut if a clip lacks safe pre-roll).

2. **`video_quality.py` — Failed optical flow scores as `steady = 1.0` (`src/ssshots/analyzers/video_quality.py#L69-L88`, `#L142-L150`, `#L235`)**
   - **Current behavior:** When `goodFeaturesToTrack` finds `< 15` corners or LK flow / `estimateAffinePartial2D` fails (fog, water, night sky, severe motion blur), `dx = dy = 0.0` and `motion_ok = 0.0`. `motion_tracks()` integrates `0.0`, producing `jitter = 0.0` and `steady = 1.0`.
   - **Problem:** Severely blurred or featureless panning shots avoid `too_shaky` and receive maximum steadiness score (`1.0`).
   - **Suggested fix:** Track `motion_ok_frac` inside `_window_stats()`. If `motion_ok_frac < 0.5` and `edges` is low (or during motion), do not award `steady = 1.0` (either fall back `steady` to neutral/penalized or flag `low_tracking` unless the frame is confirmed sharp and static).

3. **`video_quality.py` — `gaussian_filter1d(..., mode="nearest")` distorts shot boundaries (`src/ssshots/analyzers/video_quality.py#L118-L125`)**
   - **Current behavior:** Cumulative camera position `x, y = np.cumsum(dx), np.cumsum(dy)` is smoothed with `gaussian_filter1d(..., sigma, mode="nearest")`.
   - **Problem:** Clamping cumulative *position* flat outside `[0, len)` bends the smoothed curve away from a steady pan slope at the first/last `~0.5 s` of a shot, inflating residual `jitter` at shot boundaries and causing `settle()` to over-trim genuine panning shots.
   - **Suggested fix:** Linearly detrend `(x, y)` (subtract the linear endpoint slope or mean velocity) before `gaussian_filter1d(..., mode="nearest")`, then add the linear trend back—preserving constant-velocity pans cleanly at both ends.

### P1 / Performance, Quality & Consistency Issues

4. **`render_plan.py` — `_assemble()` re-encodes all segments in one N-input graph (`src/ssshots/renderers/render_plan.py#L109-L138`)**
   - **Problem:** `_assemble()` opens all `N` intermediate `.mp4` files simultaneously as `-i` inputs in a single chained `xfade`/`concat` filtergraph and re-encodes every frame again. On longer montages (e.g., 50–80 items at 1080p/4K, especially on CPU `libx264` while NVIDIA driver `< 610`), memory usage and render time grow unnecessarily and hard-cut segments take a double lossy encode.
   - **Suggested fix:** Group contiguous `cut` runs with FFmpeg's concat demuxer (`-c copy`) when intermediate codecs/timebases match, and only run filtergraph re-encoding on `xfade` boundaries (or assemble in chunked trees), optionally using faster intermediates (`-preset ultrafast` / lossless).

5. **`frames.py` — `blurfill` border mode in `_warp()` (`src/ssshots/renderers/frames.py#L72`)**
   - **Problem:** `border = cv2.BORDER_REFLECT101 if self.mode == "fill" else cv2.BORDER_CONSTANT` uses black `(0,0,0)` outside the image during `INTER_CUBIC` resampling in `blurfill` mode, which can introduce subtle dark edge-bleed near the exact border before `_composite` crops inward with `ceil`/`floor`.
   - **Suggested fix:** Use `cv2.BORDER_REPLICATE` for `blurfill` (still cropped by `_composite`, without black bicubic ringing).

6. **`smart_montage.py` — Silent `time_utc is None` drop & `montage_audio.py` tail/downbeat limits**
   - `smart_montage.py#L320`: Assets with `time_utc is None` are silently skipped without a `DecisionLog` entry. Log an explicit skip reason if encountered.
   - `montage_audio.py#L59-L96`: Greedy left-to-right `snap_to_beats()` misses moment-change downbeats when the immediately preceding shot cannot absorb `photo_downbeat_snap_s`; add a 2–3 shot lookahead slack distributor.
   - `montage_audio.py#L190-L196`: `music_item` stops early if the track is shorter than the montage (`· shorter than the montage`); consider an optional beat-matched loop/crossfade option.

7. **Pending `PLAN_002` UI-2 Completion & Validation**
   - Per `.project_cognition/log.md`, `studio.js` still needs real-browser verification, UI-2 tests (**Gate U2**), and `docs/` sync (`USAGE.md` Studio section + `DEPENDENCIES.md` OpenSeadragon 5.0.1 entry for `tests/test_docs.py`).

---

## 3. Model & Algorithm Stack Analysis (4 GB VRAM Budget)

### A. Current Models & Algorithms Inventory

| Component | Model / Algorithm | Source / Identifier | Peak VRAM / Compute | Role in Pipeline | Assessment & Limitations |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Object / Detail Detection** | **Florence-2-base** (`fp16`) | `florence-community/Florence-2-base` (`transformers` native) | **0.61 GB VRAM** (~0.46 GB download) | `<OD>` on 1536 px work image + 2×2 tiles (`rois.py`) | Great zero-token local detector; occasionally mislabels dark-clad people (e.g., `"penguin"` workaround in `default_style.yaml`) and lacks expression/face landmarks. |
| **Semantic Interest & Deduplication** | **CLIP ViT-B-32** (OpenAI) | `ViT-B-32` / `openai` via `open_clip_torch` | **1.04 GB VRAM** (shared w/ aesthetic head) | ROI interest (`POSITIVE`/`NEGATIVE` prompts), montage photo/1-fps video embeddings, clock-offset matching, MMR diversity | Fast & solid for scene similarity and burst dedup; relies on prompt engineering (`PROMPTS_VERSION = 2`) and misses fine face/emotion cues. |
| **Aesthetic Scoring** | **LAION Aesthetic Predictor v1** | `sa_0_4_vit_b_32_linear.pth` (linear head on CLIP B-32) | (included in 1.04 GB CLIP pass) | Scores photo crops (`detail_tour`) and montage frames (`smart_montage`) | Very fast linear head (reasons for choosing ViT-B-32 over B-16); best treated as a tie-breaker alongside sharpness/subject rules. |
| **Ambient Audio Tagging** | **PANNs CNN14** (AudioSet 527 classes) | `Cnn14_mAP=0.431.pth` (Zenodo 3987831) | **0.61 GB VRAM** (~0.33 GB download) | Per-second `interest = max(FEATURED) - max(NUISANCE)` on 16→32 kHz audio | Solves Whisper's non-speech blind spot (waves, bells, laughter, sizzling food vs wind/hum). Needs real phone video testing (Gate G1). |
| **Speech Detection** | **Silero VAD** | `silero-vad` (bundled TorchScript) | **CPU** (negligible) | Speech start/end segments for cut protection (`safe_span`) & music ducking (`-10 dB`) | Accurate and lightweight for VAD, **but** lacks transcription/word timestamps (cannot generate captions or avoid cutting inside fast phrasing without padding). |
| **Music Beat Tracking** | **librosa** beat + 5.8 ms onset refinement | `librosa.beat.beat_track` + `onset_strength(hop=128)` | **CPU** | Tempo, beats, 4/4 bar phase downbeats | Onset refinement (`±70 ms` snap) nicely fixes librosa's 23 ms frame drift. Assumes 4/4 time signature (`beats[phase::4]`). |
| **Video Motion / Shot Cuts** | **OpenCV LK Flow + Partial Affine RANSAC + HSV Histogram** | `goodFeaturesToTrack` + `calcOpticalFlowPyrLK` + `estimateAffinePartial2D` | **CPU** (480 px / 160 px) | Shot detection, pan vs jitter decomposition, subject motion | Shake-invariant shot cuts and pan/jitter split work well; vulnerable when `< 15` corners exist (`motion_ok = 0`). |
| **Detail Saliency & Sharpness** | **Spectral Residual Saliency + Effective Res Factor `k_eff`** | Hou & Zhang (2007) FFT + Laplacian energy retention | **CPU** | Detail candidate search + anti-upscale pixel budget | `k_eff` measurement against the `6144 px` master is a standout safeguard against soft AI/phone-processed crops. |
| **Video Encoding** | `libx264` (fallback) / `h264_nvenc` (blocked) | FFmpeg 9.1 Gyan full build | **CPU** (`driver 576.57 < 610`) | Intermediates & final `.mp4` | Updating NVIDIA driver `>= 610` unlocks `h264_nvenc` immediately via `capabilities.json` re-probe. |

### B. Recommended Model & Capability Additions (Within 4 GB VRAM)

All additions below fit cleanly inside `gpu_model()` (`<= 3.5 GB` sequential limit) and unlock the remaining project streams:

1. **Face Detection + Expression Scoring (Unlocks Idea #3 *Human Expressions* & Fixes `smartcrop`)**
   - **Models:** **MediaPipe Face Landmarker** (CPU) or **InsightFace (`buffalo_sc` / `buffalo_l` ONNX)** + **HSEmotion / EmotiEffLib** (`~0.3–0.5 GB` VRAM).
   - **Why:**
     - Currently `smartcrop` (`_clip_salient_point` in `smart_montage.py#L484-L500`) uses spectral-residual saliency, which often locks onto bright signs/sky and crops off people's heads in portrait→landscape conversions. Face-centered `smartcrop` fixes this immediately.
     - Replaces Florence-2's unreliable `"penguin"`-style person misclassifications in `detail_tour` and powers an `expression` score (`happy`, `surprise`, eye-openness, gaze) for **Idea Stream #3**.

2. **Local Speech Transcription (`faster-whisper` `small` INT8)**
   - **VRAM:** `~1.0–1.5 GB` (CTranslate2 INT8).
   - **Why:** Complements Silero VAD with actual word-level timestamps (`word_timestamps=True`) for tighter speech-safe cuts, optional burned-in travel captions/SRT export, and semantic keyword matching in **Idea Stream #1 (*Details & Sounds*)**.

3. **Optional Local VLM Captioner (`Qwen2.5-VL-3B` Q4 via Ollama or `Florence-2` `<MORE_DETAILED_CAPTION>`)**
   - **Why:** Can tag clip/photo summaries once in `media_index` so future thematic Idea Streams (e.g., *"food & markets"*, *"architecture"*) can query scenes cleanly without keeping a VLM permanently loaded alongside CLIP/PANNs.

---

## 4. UI / UX Review & Design Recommendations

Reviewed files: `src/ssshots/ui/static/{index.html, style.css, app.js, studio.js}` and `src/ssshots/ui/{server.py, jobs.py, edits.py, studio.py}`.

### A. Concrete UI Bugs & Usability Friction Found

1. **Global 2-second job poll destroys active UI state (`app.js#L96`, `#L117`)**
   - `if (lastBusy && !running) { route(); loadInputs(); }` re-renders `<main>` whenever any background job completes. If the user is actively drawing frames in Tour Studio (`#/tour/...`) or inspecting an asset (`#/media/...`), `route()` destroys `S.viewer` / closes the inspector and wipes unsaved work or scroll position.
   - **Fix:** Refresh only the relevant view cleanly (or update status pills/badges in place), and **never** tear down `#/tour` while dirty (`S.saved !== JSON.stringify(S.spec)`).

2. **`#play` interval leak in Tour Studio (`studio.js#L298-L307`, `#L422`)**
   - `playing` is trapped in `bindPanel()`'s local closure and is never cleared inside `leave()`. Switching tabs while scrub-playback is running leaks the interval.
   - **Fix:** Store the timer on `S.timers.play` and clear it in `leave()`.

3. **Unfriendly raw inputs (`app.js#L57`, `#L144`)**
   - `+ Folder` relies on browser `window.prompt()` for full Windows paths.
   - `Runs` exposes tuning via a raw semicolon string box (`target_duration_s=60; music=...`).
   - `Media` sorts alphabetically (`server.py#L136`), losing chronological trip flow/moments and requiring opening each card's drawer to Ban/Pin/Label.

4. **Tour Studio split attention & label overlap (`studio.js#L57-L86`, `style.css#L129-L173`)**
   - The scrub preview `<img>` sits low in the `380 px` right sidebar while the user stares at the left OpenSeadragon canvas.
   - When `showAlt` + `picks` + user frames + `path-svg` are active together, `.tag` labels above boxes overlap and obscure photo details.

5. **`Outputs` hides `preview.mp4` once `final.mp4` exists & lacks shot navigation (`app.js#L362-L369`)**
   - `["final.mp4", "preview.mp4"].find(...)` shows only one file, and `plan.reasons` aren't interactively linked to the `<video>` timeline.

---

### B. Sleek, Modern Creator-Tool Upgrades (Zero-Build Friendly)

All improvements below preserve the existing vanilla ES-module + FastAPI architecture (no bundler needed):

1. **Creator-Neutral Dark Workspace + Theme Switcher**
   - Default to a calibrated neutral dark-slate palette (`#101113` background, `#17191c` panels, `1px solid rgba(255,255,255,0.08)` borders, crisp tabular numbers) with an explicit `Auto / Dark / Light` toggle in `.top`. Neutral dark surfaces make photo luminance, contrast, and `blurfill` framing far easier to judge than `#f5f4f1` light paper.

2. **Replace the `Runs` Action Bar With a 3-Step Pipeline Rail**
   - Show a compact sticky stepper per input folder:
     `1. Analyze (29/30 kept)` → `2. Plan (Detail Tour | Smart Montage)` → `3. Preview / Render`
   - Surface **stale indicators** directly on Step 2/3 when `overrides.yaml`, style settings, or `edit_plan.json` changed after the last run, plus a **Folder Picker modal** (backed by a safe local directory-browse API) and a **Music track dropdown** scanning `music/`.

3. **Interactive Observability (Click-to-Seek Everything)**
   - **Media Video Charts (`app.js#L289-L331`):** Make `lineChart()` SVGs **click-to-seek** (`video.currentTime = t`) with a moving vertical playhead synced to `video.ontimeupdate`. Clicking a red `too_shaky` spike or blue `speech` band jumps straight to that frame.
   - **Outputs Multi-Lane Timeline (bridges into `PLAN_002` UI-4):** Render a horizontal timeline synced under the `<video>` player—Video lane (blocks colored by moment + `xfade` overlaps + `stabilize` icons) and Audio lane (J/L-cuts, speech spans, music ducking curve). Clicking any block seeks the video to `start_f / fps` and shows its full `reason` + metrics. Add a **Preview vs Final** toggle and **Compare Runs** diff view.
   - **Media Grid Grouping & Batch Triage:** Add sorting (`Capture Time`, `Sharpness`, `Duration`, `Path`), optional **Moment dividers**, hover quick-actions (`Pin`, `Ban`, `Tour`), and Shift-click batch triage.

4. **Tour Studio Polish (`UI-2`)**
   - **Spotlight Dim Mask:** Slightly dim the photo outside the active/hovered/scrubbed frame so framing and balance read immediately.
   - **Overlay Visibility & Viewport Preview:** Add a clean overlay toggle (`User / AI / Path`), a **Split / Corner PiP** toggle for the live scrub preview so eyes stay on the canvas, inline job progress on `Get AI suggestions` / `Plan` / `Render` buttons, and a subtle keyboard-shortcut bar (`F` draw, `Space` play/pause, `←/→` frame step, `1–9` jump, `Del` delete).

5. **Visual `Tune` View (`UI-3`) With Live Cached Feedback**
   - Generate sectioned forms (`Quality`, `Detail Tour`, `Smart Montage`, `Audio`) directly from Pydantic field metadata with sliders, reset buttons, and cost badges (`Instant verdict`, `Re-plan`, `Re-analyze`).
   - Pair quality sliders with a fast `/evaluate` endpoint over cached metrics so users see live `kept/rejected` count deltas and flipped files (`< 200 ms`) before saving a style profile.

---

## 5. Suggested Execution Split

- **Track A — Bug Fixes & Gate Closure (Claude Code):**
  1. Fix `smart_montage.py` `xfade` `win0` / EOF head-pull bounds (`#L439`).
  2. Fix `video_quality.py` `motion_ok_frac` handling (`#L69-L88`, `#L235`) and linear detrending in `motion_tracks` (`#L122`).
  3. Fix `frames.py` `BORDER_REPLICATE` for `blurfill` (`#L72`) and optimize `_assemble()` hard-cut concat (`render_plan.py#L109`).
  4. Fix `app.js` `refreshJobs` destructive `route()` reload (`#L96`) and `studio.js` `#play` interval cleanup in `leave()` (`#L422`).
  5. Finish UI-2 browser verification, Gate U2 tests, and `docs/` sync (`test_docs.py`).
- **Track B — High-Value Improvements:**
  1. Validate **Gate G1** on 15–20 real phone video clips (VFR, HLG HDR, handheld shake, speech, ambient sound) and update NVIDIA driver `>= 610` for `h264_nvenc`.
  2. Add face/expression detection (`MediaPipe` / `InsightFace` + `HSEmotion`) for face-safe `smartcrop` + Idea #3, and `faster-whisper` (`small` INT8) for Idea #1 + captions.
  3. Build the sleek UI upgrades (`UI-3 Tune` live thresholds, click-to-seek charts, `Outputs` multi-lane timeline, and dark-first creator polish).
