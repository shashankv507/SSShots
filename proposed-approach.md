> **Historical document (written before implementation, 2026-11-29).** Kept for context; parts are superseded.
> Current design: [PLAN_001](.project_cognition/implementation/plans/plan_001.md) and [architecture](.project_cognition/implementation/architecture.md).
> Main differences as built: Hyperframes is not used (photo motion is rendered by a Python sub-pixel renderer);
> CLIP ViT-B-32 replaces B-16/SigLIP; scene cuts use colour histograms instead of PySceneDetect; Whisper and the LLM
> planner are deferred; NVENC needs NVIDIA driver >= 610, so libx264 is used meanwhile. Setup and usage: [README](README.md).

# Proposed Approach & Pipeline Architecture

## 1. Design Strategy: Analyze Once, Edit Many Streams
Instead of coupling AI analysis directly to video rendering, split the workflow into **four decoupled stages** connected by two lightweight JSON contracts (`media_index.json` and `edit_plan.json`):

```text
raw_trip_folder/  ──▶  [1. Ingest & Normalize]  ──▶  proxies + normalized media + .cache/
                              │
                              ▼
                       [2. AI Analyzers (Sequential, <3GB VRAM)]
                              │
                              ▼
                       media_index.json  (Cached once per folder)
                              │
         ┌────────────────────┼────────────────────┐
         ▼                    ▼                    ▼
  Stream #1:           Stream #2:           Stream #3:
  Smart Montage        Detail Zoom Tour     Human Expressions
  (edit_plan.json)     (edit_plan.json)     (edit_plan.json)
         │                    │                    │
         ▼                    ▼                    ▼
  FFmpeg (+NVENC)      Hyperframes (GSAP)   FFmpeg + Hyperframes
```

### Why This Solves Key Pain Points
- **4 GB VRAM Safe:** Audio models, vision models, and encoding never fight for VRAM at the same time.
- **Fast Iteration:** Preview (`540p`) and tweak `edit_plan.json` (drop a clip, adjust a zoom target, change duration) without re-running Whisper or vision inference.
- **Extensible Idea Streams:** Every new video concept is just a small Python planner that reads `media_index.json` and emits an `edit_plan.json`.

---

## 2. Recommended Open-Source Stack (Sized for RTX 3050 Ti 4 GB)

### Core Infrastructure
- **Python 3.11/3.12 (`uv` `.venv`):** Main orchestrator, metadata indexing, scoring, and planners.
- **FFmpeg + FFprobe (`Gyan.FFmpeg`):** Metadata extraction, VFR→CFR normalization, HDR→SDR tonemapping, `vidstab` stabilization, `h264_nvenc` rendering, `loudnorm`, and audio mixing.
- **Node.js `v24` + Hyperframes (`heygen-com/hyperframes`):** HTML/GSAP camera engine for smooth photo tours, collages, typography, and stylized overlays.
- **yt-dlp (optional):** Downloading Creative Commons / royalty-free music beds or SFX if needed.

### Local AI Models (Run Sequentially on 4 GB VRAM)
| Task | Recommended Tool / Model | Approximate VRAM |
| :--- | :--- | :--- |
| **Scene cuts & quality** | `PySceneDetect` + OpenCV (Laplacian blur, optical-flow jitter, `imagehash` dedup) | CPU only |
| **Speech & timestamps** | `faster-whisper` (`small` INT8) | ~1.0–1.5 GB |
| **Non-speech sounds & beats** | `panns_inference` / `YAMNet` / `CLAP` + `librosa` beat tracking | ~0.3–0.6 GB |
| **Visual matching (photo ↔ clip)** | `open_clip` / `SigLIP` (`ViT-B-16`) | ~0.4 GB |
| **Detail ROI detection (Idea #2)** | `Florence-2-base` *or* `Qwen2.5-VL-3B` (4-bit via Ollama) + OpenCV saliency/edge density | ~0.8–3.0 GB |
| **Faces & expressions (Idea #3)** | `MediaPipe Face Landmarker` / `InsightFace` + `HSEmotion` | ~0.3–0.5 GB |
| **Editorial planner (optional)** | Local LLM via Ollama (`qwen2.5:3b` / `qwen2.5:7b-instruct` Q4) or rule-based + agent | ~2.5–4.0 GB |

---

## 3. Pipeline Stages in Detail

### Stage 1 — Ingest, Cache & Normalization (`1_ingest.py`)
1. Walk `trip_input/` and hash files `(size, mtime, sha256)` into `.cache/`.
2. Extract EXIF / `ffprobe` metadata (timestamp, GPS, resolution, orientation, FPS, HDR/color space).
3. Deduplicate burst photos via perceptual hashing (`imagehash`).
4. Build lightweight `540p` proxies and `16kHz mono .wav` audio files for fast AI analysis.
5. Detect shot boundaries (`PySceneDetect`), trim `0.5s` handheld start/end shake margins, and score blur & camera jitter per sub-window.

### Stage 2 — Modular AI Tagging (`2_analyze_audio.py`, `3_analyze_vision.py`)
- **Audio pass:** Run `faster-whisper` + non-speech audio event tagging + RMS loudness / transient peaks; if a music track is supplied, extract beat timestamps via `librosa`.
- **Vision pass:**
  - Compute CLIP/SigLIP embeddings on photos and video keyframes.
  - Run face/expression scoring where people appear.
  - For high-res photos, extract 3–5 non-overlapping ROI bounding boxes `[x1, y1, x2, y2]` filtered by edge/contrast density and pixel-budget constraints.
- Write unified **`media_index.json`**.

### Stage 3 — Idea Stream Planners (`streams/*.py`)
Each stream takes `media_index.json` + `style.yaml` and produces **`edit_plan.json`**:
- **Starter Stream #1 (`smart_montage.py`):**
  - Clusters media chronologically by time/GPS stops.
  - Selects highest-scoring steady `1.8s–4.5s` video segments, pairs visually matching photos (via CLIP similarity) to fill narrative gaps, snaps transitions to audio/music beats, and schedules J/L-cut audio overlaps + subtle `4%` photo drift.
- **Starter Stream #2 (`detail_tour.py`):**
  - Picks high-res photos (or steady establishing shots) with strong pixel-scale headroom (`max_safe_scale >= 1.8`).
  - Orders 3–4 detail ROIs along a smooth spatial path (minimizing back-and-forth jumps), clamps safe margins, and outputs GSAP camera keyframes ending in a slow eased zoom-out to `scale = 1.0`.

### Stage 4 — Dual Renderer (`renderers/`)
- **Fast Draft Mode (`--preview`):** Renders `540p` in seconds so you can inspect pacing and adjust `edit_plan.json`.
- **FFmpeg Renderer (`ffmpeg_builder.py`):** Handles video cutting, portrait blurred-bg / smart-crop framing, `vidstab` on borderline clips, `loudnorm`, `acrossfade`, `sidechaincompress` audio ducking, and `h264_nvenc` export.
- **Hyperframes Renderer (`hyperframes_gen.py`):** Generates an HTML/CSS/GSAP composition from `edit_plan.json` (using pre-scaled `3840px–4800px` photo assets), validates with `npx hyperframes lint`, and renders via `npx hyperframes render`.

---

## 4. Proposed Repository Structure (`c:\Dev\SSShots`)

```text
c:\Dev\SSShots\
├── requirements.md
├── current-analysis.md
├── proposed-approach.md
├── config/
│   └── default_style.yaml        # Target resolution, fps, pacing, audio mode
├── src/
│   ├── ingest/
│   │   ├── media_scanner.py      # EXIF, ffprobe, burst dedup, file-hash cache
│   │   └── video_quality.py      # PySceneDetect, blur & jitter scoring
│   ├── analyzers/
│   │   ├── audio_analyzer.py     # faster-whisper, non-speech events, librosa beats
│   │   └── vision_analyzer.py    # CLIP embeddings, ROI detection, face/expression
│   ├── streams/
│   │   ├── smart_montage.py      # Starter Idea #1 planner -> edit_plan.json
│   │   └── detail_tour.py        # Starter Idea #2 planner -> edit_plan.json
│   └── renderers/
│       ├── ffmpeg_renderer.py    # Native cuts, HDR->SDR, audio mix, NVENC
│       └── hyperframes_gen.py    # HTML/GSAP composition generator & render wrapper
└── cli.py                        # Single entry point: analyze / plan / preview / render
```

---

## 5. Recommended Implementation Roadmap

1. **Phase 0 — Environment Setup:**
   - Install `ffmpeg`, `yt-dlp`, and `uv`; create a Python `3.11` or `3.12` `.venv` with CUDA PyTorch.
   - Verify Ollama models (`ollama list`) and test `npx hyperframes doctor`.
2. **Phase 1 — Ingest & Quality Filter MVP:**
   - Build `media_scanner.py` + `video_quality.py` + `media_index.json` cache on a small folder of 5–10 sample travel photos & clips.
3. **Phase 2 — Starter Idea #2 (Hyperframes Photo Detail Tour):**
   - Build ROI detector + camera path solver + Hyperframes GSAP template. Fastest way to get an impressive, tangible output on 1–3 detailed photos.
4. **Phase 3 — Starter Idea #1 (Smart Mixed Montage):**
   - Add CLIP photo-video matching, audio crossfades/ducking, beat snapping, and `540p` preview → `1080p` NVENC export.
5. **Phase 4 — Expand Idea Streams:**
   - Layer in **Details & Sounds** (non-speech audio tags) and **Human Expressions** (smile/reaction peak extraction) using the same `media_index.json` foundation.
