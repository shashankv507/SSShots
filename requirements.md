# Project Requirements — Automated Travel Photo & Video Pipeline

## 1. Goal
Build a **fully automated, locally runnable AI-assisted Photo & Video Editing Pipeline** that takes a raw folder of travel photos and video clips as input and generates one or more edited videos, each following a distinct **Idea Stream** (editing concept / storytelling style).

---

## 2. Core Principles & Constraints
- **Local-First Execution:** Must run locally on the current Windows laptop without paid cloud rendering or subscription video APIs.
- **Open-Source & Free Ecosystem:** Prefer mature open-source tools, local models, and free CLI/Python/Node libraries.
- **Folder-In → Multi-Stream-Out:** A single input folder should be analyzed once and reusable across multiple Idea Streams.
- **Deterministic & Reproducible:** Intermediate edit decisions should be inspectable and tweakable without re-running heavy AI inference.
- **Hardware-Aware:** Must stay within a **4 GB VRAM** GPU budget (sequential model loading, quantized small models, and proxy media during analysis).

---

## 3. Input & Output Requirements

### Inputs
- A folder containing mixed travel media:
  - **Images:** `.jpg`, `.jpeg`, `.png`, `.heic` (including high-res 12MP–50MP photos and portrait/landscape orientations).
  - **Videos:** `.mp4`, `.mov`, `.mkv` (mixed frame rates / VFR, 8-bit SDR and 10-bit HDR, portrait and landscape).
- Optional inputs:
  - Background music track(s) or audio URLs (for beat-synced montages).
  - Preset configuration (`style.yaml` / stream parameters: target duration, aspect ratio `16:9` or `9:16`, pacing, audio mode).

### Outputs
- Final rendered `.mp4` video(s) per selected Idea Stream (1080p default, 4K optional).
- Cached `media_index.json` (reusable scene, audio, visual, and metadata index).
- Editable `edit_plan.json` (timeline/storyboard checkpoint before full-quality render).
- Optional fast low-res preview render (`540p`) and a `render_report.txt` explaining kept/skipped clips.

---

## 4. Functional Requirements by Idea Stream

### Long-Term Example Idea Streams
1. **Details & Sounds:** A clip focusing on fine visual details/textures paired with rich ambient sounds captured in the videos (waves, street food sizzle, bells, footsteps, dialogue).
2. **Guided Detail Tour → Bigger Picture:** A video built from one or multiple detailed photos/videos that smoothly pans and zooms across interesting focal details before zooming out to reveal the full scene.
3. **Human Expressions:** A video highlighting candid human moments, smiles, laughter, surprise, and reactions.

### Initial MVP Streams (Phase 1 Focus)
- **Starter Idea #1 — Smart Mixed Montage:**
  - Combine photos and smooth, meaningful video segments from a folder into one cohesive video.
  - Perform automated quality checks (filter out pocket shots, severe blur, high-frequency shake, duplicates; trim record-start/stop shake).
  - Select meaningful sub-segments inside longer clips rather than dumping raw files.
  - Match relevant photos to neighboring/related video scenes.
  - Apply basic audio hygiene (crossfades, loudness normalization, optional music ducking) and subtle motion on still photos.

- **Starter Idea #2 — Zoom & Pan Detail Tour:**
  - Automatically identify multiple non-overlapping, visually interesting detail regions inside high-res photos (or steady video shots).
  - Enforce pixel-resolution budgets so zooms never degrade into blurry pixels.
  - Generate smooth, eased camera paths visiting details sequentially before pulling out to the full frame.

---

## 5. Non-Functional Requirements
- **Incremental Caching:** File-hash caching in `.cache/` so adding a few new photos/videos to a folder does not reprocess existing media.
- **Two-Stage Preview Loop:** Fast draft render (`540p`) before committing to full `1080p`/`4K` encode.
- **Graceful Handling of Mixed Media:** Automatic EXIF orientation handling, VFR-to-CFR normalization, HDR-to-SDR tonemapping, and aspect-ratio adaptation (no unintended black bars or stretched frames).
- **Traceability:** Clear logs showing why clips were trimmed or rejected (`blurry`, `too_shaky`, `duplicate`, `low_resolution`).
