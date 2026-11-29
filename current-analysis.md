> **Historical document (written before implementation, 2026-11-29).** Kept for context; parts are superseded.
> Current design: [PLAN_001](.project_cognition/implementation/plans/plan_001.md) and [architecture](.project_cognition/implementation/architecture.md).
> Main differences as built: Hyperframes is not used (photo motion is rendered by a Python sub-pixel renderer);
> CLIP ViT-B-32 replaces B-16/SigLIP; scene cuts use colour histograms instead of PySceneDetect; Whisper and the LLM
> planner are deferred; NVENC needs NVIDIA driver >= 610, so libx264 is used meanwhile. Setup and usage: [README](README.md).

# Current Environment, Tooling & Challenge Analysis

## 1. Local Machine Audit (`c:\Dev\SSShots`)

| Resource / Tool | Observed State | Notes & Implications |
| :--- | :--- | :--- |
| **Workspace** | `c:\Dev\SSShots` (empty) | Clean starting point for pipeline scaffolding. |
| **GPU** | **NVIDIA GeForce RTX 3050 Ti Laptop GPU (4096 MiB / 4 GB VRAM)** | Key bottleneck for local AI. Models must be quantized (`< 2.5–3.0 GB` VRAM) and loaded **sequentially** (analyze audio → unload → analyze vision → unload → render). Supports `h264_nvenc` hardware encoding. |
| **CPU** | Intel x64, 20 logical processors (`Family 6 Model 154`) | Well suited for parallel `ffprobe`, proxy creation, OpenCV frame scoring, and headless Chromium rendering. |
| **Node.js** | `v24.16.0` | Meets **Hyperframes** requirement (`Node >= 22`). |
| **Python** | `3.13.11` | Global install is bleeding-edge; several Windows ML/vision wheels (`mediapipe`, `insightface`, `onnxruntime-gpu`) lag on 3.13. Recommend a dedicated **Python 3.11 or 3.12** `.venv` via `uv`. `torch` is not currently installed globally. |
| **Ollama** | Installed (`ollama.exe`) | Available for local VLM/LLM inference (service status & pulled models should be verified in a normal user terminal). |
| **Git** | Installed (`git.exe`) | Available. |
| **Missing on PATH** | `ffmpeg`, `ffprobe`, `yt-dlp`, `whisper` | Need to be installed before running the pipeline. |

---

## 2. Review of the `Hyperframes + FFmpeg + Whisper + yt-dlp` Stack

The recommended 4-tool stack is strong for **media processing and rendering**, but incomplete on its own for an automated editing workflow:

| Tool | Actual Role | Strengths | Gaps / Caveats |
| :--- | :--- | :--- | :--- |
| **Hyperframes** (`heygen-com/hyperframes`) | HTML/CSS/GSAP-to-MP4 deterministic renderer (headless Chrome + FFmpeg) | Ideal for **Starter Idea #2**: silky sub-pixel Ken Burns pan/zoom curves, easing, title overlays, split-screen photo collages, and agent-authorable compositions (`npx skills add heygen-com/hyperframes`). | Frame-by-frame Chromium capture is slower than FFmpeg for 40+ raw video cuts; large raw photos (24MP+) must be pre-scaled (~4K–5K max) to avoid Chromium texture limits/OOM; `<video>` tags in HTML need careful `data-start`/`data-duration`/audio attributes. |
| **FFmpeg / FFprobe** | Core media inspector, transcoder, cutter, audio mixer | Fast native trimming, `h264_nvenc` GPU encoding, `vidstab` stabilization, `loudnorm`, `acrossfade`, `sidechaincompress` ducking, HDR→SDR tonemapping. | FFmpeg's built-in `zoompan` filter jitters on slow pans unless pre-upscaled heavily—Hyperframes/GSAP handles complex photo tours much more cleanly. |
| **Whisper** (`faster-whisper`) | Local speech-to-text with timestamps | Accurate transcription of dialogue, tour guides, or narration (`small` INT8 fits easily in ~1–1.5 GB VRAM). | **Speech only.** Produces empty output or hallucinations on ambient travel sounds (waves, sizzling food, bells, footsteps, laughter). Needs non-speech audio classification alongside it. |
| **`yt-dlp`** | Media/audio downloader | Useful if pulling royalty-free/CC background music, ambient SFX, or reference clips from URLs. | Not used for local camera folders directly; respect copyright if publishing outputs. |

### Biggest Missing Capability
None of those 4 tools provide **visual selection or editorial understanding**—nothing inspects a folder of 200 photos and 40 clips to score blur/shake, find interesting sub-clips, detect smiles, or compute bounding boxes `[x1, y1, x2, y2]` for photo zoom targets.

---

## 3. Practical Technical Challenges (Even for Starter Ideas #1 & #2)

### Challenges in Starter Idea #1 (Smart Mixed Montage)
1. **Mixed Camera Formats:** Phone footage mixes 9:16 & 16:9 orientations, Variable Frame Rate (VFR) video, HEIC photos, and 10-bit HDR (HLG/Dolby Vision). Without upfront normalization (CFR conversion, Rec.709 tonemapping, EXIF auto-rotate, intentional portrait framing), exports suffer audio drift, washed-out colors, and ugly black bars.
2. **"Smooth" vs. "Meaningful":** Handheld record-start/stop shake ruins the first/last `0.4–0.8s` of clips; a single shake threshold discards good pans while keeping steady shots of the ground. Clips must be split into candidate windows and scored across **blur + residual jitter + motion/action + audio/face interest**.
3. **Photo-to-Video Matching:** Filename sorting breaks across multiple devices. Clustering by **EXIF time + GPS** plus **CLIP/SigLIP visual similarity** is needed so photos pair naturally with clips from the same moment/place.
4. **Audio Pops & Static Photos:** Hard cuts create clicks and abrupt volume jumps; completely frozen photos break video momentum. Short audio crossfades, J/L-cuts, loudness normalization, and subtle `3–6%` photo drift are essential.

### Challenges in Starter Idea #2 (Zoom/Pan Detail Tour → Bigger Picture)
1. **Pixel Resolution Ceiling:** Zooming `4×` into a 12MP photo (`4000×3000`) for a 1080p render drops below native 1080p resolution (`1000×750` crop); zooming deeply into 1080p video turns blocky. Must enforce a strict pixel-budget ceiling per asset.
2. **Selecting Useful Non-Overlapping Details:** Generic detectors tag boring objects (`chair`, `wall`), and VLMs can hallucinate bounding boxes or overlap regions. Needs combined grounding + edge/contrast density checks, IoU deduplication (`< 0.25`), edge clamping, and a monotonic spatial path (so the camera doesn't ping-pong).
3. **Cinematic Easing vs. Motion Sickness:** Linear pans or abrupt stops feel robotic; animating CSS `transform-origin` with `scale` causes curved arc drift. Camera interpolation should run in viewport coordinates `(cx, cy, view_width)` with continuous micro-drift during pauses and an exponential ease-out reveal.
4. **Video Zoom-Outs Are Harder Than Photos:** Moving subjects leave a fixed crop box within 1 second, and scrubbing `<video>` inside headless Chrome is heavy. Video pan/zoom works best on locked/slow shots or via tracked crops rendered natively in FFmpeg.
5. **Memory Limits in Headless Chrome:** Loading multiple raw 24MP–50MP photos simultaneously in DOM risks Chromium OOM on a 4 GB VRAM machine; pre-scale working assets and render per-scene compositions before FFmpeg assembly.
