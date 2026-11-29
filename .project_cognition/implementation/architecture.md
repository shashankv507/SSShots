---
active_plan: plan_001
updated: 2026-11-29
state: phase-0-complete
---
# Architecture: Current State

**Status:** Phase 0 complete (2026-11-29). Target design: `plans/plan_001.md`.

## What exists
- `pyproject.toml`: uv project `ssshots`, Python 3.12, core deps plus `ml` extra (torch cu126 index).
- `src/ssshots/core/tools.py`: binary lookup (PATH + winget dirs), UTF-8 subprocess runner.
- `src/ssshots/core/capabilities.py`: probes encoders (real test encode), filters, HDR tonemap; saved to `.cache/capabilities.json` with the chosen `video_encoder`.
- `src/ssshots/doctor.py` + `cli.py`: `ssshots doctor`.

## Machine facts (verified)
- FFmpeg 9.1 Gyan full build; all required filters plus libplacebo; HLG→SDR chain works.
- **NVENC unusable:** driver 576.57 < 610 required by this FFmpeg build. Renders use `libx264` until the driver is updated.
- torch 2.14.1+cu126 with CUDA available; 3.9 GB VRAM free.

## Target shape (from PLAN_001)
```text
raw folder ─▶ scan/ingest ─▶ analyzers (CPU first, GPU models one at a time) ─▶ media_index/
                                                                        │
                         style.yaml + overrides.yaml ─▶ stream planners ─▶ edit_plan.json
                                                                        │
                          frame renderer (photos) + FFmpeg segments (video) ─▶ concat ─▶ single audio mix ─▶ .mp4
```

## Key decisions (candidates for ADRs)
1. Main renderer: Python sub-pixel frame generator piped into FFmpeg. Hyperframes is optional, for overlays only.
2. Cache key: `(content_hash, analyzer, analyzer_version, params_hash)`.
3. The generated plan is disposable. Hand edits live in `overrides.yaml`, which the planner applies last.
4. Video segments are rendered silent; all audio is mixed once from the plan's audio tracks.
5. Whisper and the LLM planner are deferred past the MVP. Speech detection uses Silero VAD.
