# SSShots

Local, AI-assisted pipeline that turns a raw folder of travel photos and videos into edited videos,
each following an **Idea Stream** (e.g. Smart Mixed Montage, Zoom & Pan Detail Tour).
Runs entirely on a Windows laptop with a 4 GB VRAM GPU, using open-source tools and local models.

## Docs
- [requirements.md](requirements.md): goals, inputs/outputs, MVP streams
- [current-analysis.md](current-analysis.md) / [proposed-approach.md](proposed-approach.md): initial analysis
- [Execution plan (PLAN_001)](.project_cognition/implementation/plans/plan_001.md): phases, gates, risks
- [Architecture state](.project_cognition/implementation/architecture.md)

## Setup (Windows)
```powershell
winget install Gyan.FFmpeg astral-sh.uv OliverBetz.ExifTool yt-dlp.yt-dlp
uv sync --extra ml        # Python 3.12 venv + CUDA PyTorch
uv run ssshots doctor     # verify tools, codecs, filters, GPU
uv run pytest
```

## Status
MVP pipeline complete (Phases 0–5): `ssshots analyze` (quality filter + contact sheet), `ssshots eval` (labelled tuning), Detail Tour, and Smart Montage with beat-synced music, clip sound and loudness normalisation (`ssshots plan --stream detail_tour|smart_montage [--set music=music/<file>]`, then `preview` or `render`). Music credits: [music/README.md](music/README.md).
