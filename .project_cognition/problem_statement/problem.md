---
version: 1
updated: 2026-11-29
source: requirements.md
---
# Problem Statement (v1)

Build a fully automated, locally runnable pipeline that takes a raw folder of travel photos and
video clips and produces one or more edited videos, each following a distinct **Idea Stream**.

## Hard constraints
- Runs locally on a Windows laptop (RTX 3050 Ti, **4 GB VRAM**, 20 logical CPUs). No paid cloud or subscription APIs.
- Open-source / free tools and local models only.
- Analyze the folder once; reuse the analysis across streams.
- Edit decisions are inspectable and tweakable without re-running AI inference.
- Incremental: adding files reprocesses only the new files.

## Inputs
Images `.jpg/.jpeg/.png/.heic` (12–50 MP, any orientation); videos `.mp4/.mov/.mkv` (VFR, 8-bit SDR
and 10-bit HDR, any orientation); optional music; optional `style.yaml`.

## Outputs
Final `.mp4` per stream (1080p default, 4K optional), `media_index`, `edit_plan.json`, 540p preview,
and a render report explaining kept/skipped media.

## MVP streams
1. **Smart Mixed Montage**: quality-filtered, meaningful sub-segments plus matched photos, with audio hygiene.
2. **Zoom & Pan Detail Tour**: non-overlapping detail regions toured within a pixel budget, ending in a reveal.

Later streams: Details & Sounds, Human Expressions.

Full detail: `requirements.md`.
