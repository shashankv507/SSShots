---
version: 3
updated: 2026-12-02
source: requirements.md + user requirements 2026-11-29 (UI) + 2026-12-02 (remote control from a phone)
---
# Problem Statement (v3)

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

## Added in v2 (2026-11-29): user control alongside automation
The pipeline keeps running fully automatically, and a local UI adds:
- **Observability:** runs, stages, timings, cache use, GPU memory, every decision and its reason.
- **Configuration tuning by pipeline section** (quality, tour, montage, audio, output), whenever needed.
- **Pan & Zoom with user-chosen frames:** deep-zoom into a photo and choose several frames by hand; the rest of
  the pipeline (camera path, timing, reveal, render) runs on those frames.
  - Frame quality is the user's call: a frame below the sharpness budget is flagged with the fix offered, but the
    user may keep it as drawn when it matters to the story.
  - The default mode is AI-assisted: AI suggestions the user accepts or edits.
  - Frame order is the user's: keep and reorder the chosen frames, or switch to automatic ordering.

## Clarified since v2 (2026-11-30 to 2026-12-01, user)
- **AI proposes, the user decides:** nothing plays until the user adds it; suggestions don't change by themselves.
- **Directions:** what the AI looks for is text the user can choose, edit or add (kept on this computer, outside Git).
- Frames of **all sizes** belong in every search and lead up to the reveal.
- The reveal shows the **whole photo** in any video shape.
- One project yields **many videos**; every export is kept until the user deletes it.
- The UI follows the user's workflow, in plain language.

## Added in v3 (2026-12-02): remote control from a phone
- The laptop stays the only computer that computes (AI suggestions, previews, renders). A phone, from anywhere, makes
  every decision and edit through the same web UI in its browser, and downloads the finished videos.
- Access only through a private encrypted network (Tailscale), plus the app's own login: never the public internet,
  never an open router port. No photos, briefs or user data go anywhere but the user's own phone.
- A persistent job queue: work queued from the phone keeps running on the laptop with the phone closed.
- The phone's own photos and videos can be sent to the laptop to start or extend a project and queue jobs on them.
- Media suited to mobile data: tiles, small previews, proxies, resumable downloads.
- Out of scope for now: editing while the laptop is unreachable, rendering on the phone, a native app.
- Full requirements: the 2026-12-02 draft, summarised in PLAN_003.
