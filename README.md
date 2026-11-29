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
Phases 0–2 built: `ssshots analyze` (metadata, proxies, quality filter, contact sheet) and `ssshots eval` (labelled tuning). Gate G1 waits on real samples, see [samples/README.md](samples/README.md).
