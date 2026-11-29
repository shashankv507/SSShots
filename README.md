# SSShots

A local, AI-assisted pipeline that turns a raw folder of travel photos and videos into edited videos, each
following an **Idea Stream**. It runs entirely on a Windows laptop with a 4 GB GPU, using open-source tools and
local models: no cloud, no subscriptions, no accounts.

**Streams available now:**
- **Zoom & Pan Detail Tour:** finds the interesting details in a high-resolution photo (including people and
  animals), glides between them without ever showing soft upscaled pixels, then pulls back to reveal the whole photo.
- **Smart Mixed Montage:** picks the best, most varied shots from photos and video clips across the whole trip.
  It skips shaky, blurry and pocket footage, cuts on the music's beat, keeps clip sound with J/L-cuts, dips the
  music under speech and ambient sound, and normalises loudness to −14 LUFS.

Every keep/reject decision has a written reason (contact sheet, decision logs, render reports). Edit decisions
are a plain JSON plan you can inspect or change before rendering.

## Quick start (Windows)

```powershell
winget install Gyan.FFmpeg astral-sh.uv OliverBetz.ExifTool yt-dlp.yt-dlp
uv sync --extra ml                 # Python 3.12 + CUDA PyTorch + models' libraries
uv run ssshots doctor              # check tools, codecs, GPU

uv run ssshots analyze samples     # index + quality filter -> out/samples-*/report/index.html
uv run ssshots plan samples --stream detail_tour
uv run ssshots render samples --stream detail_tour
uv run ssshots plan samples --stream smart_montage --set target_duration_s=60 --set music=music/carefree_kevin_macleod.mp3
uv run ssshots render samples --stream smart_montage
```

Model weights (~1.4 GB in total) download on first use.

## Documentation

| Document | Contents |
|---|---|
| [docs/USAGE.md](docs/USAGE.md) | Workflow, every command, output locations, contact sheet, tuning with labels, `overrides.yaml`, troubleshooting |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every setting: default, effect, when to change it |
| [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md) | System tools, Python packages, models (size, GPU memory, licence), storage, hardware |
| [config/default_style.yaml](config/default_style.yaml) | The settings themselves, commented |
| [docs/schema/](docs/schema/) | JSON Schemas of the media index and edit plan (`ssshots schema`) |
| [Current plan (PLAN_002: UI)](.project_cognition/implementation/plans/plan_002.md) · [MVP plan (PLAN_001)](.project_cognition/implementation/plans/plan_001.md) | Phases, gates, risks, status |
| [Architecture](.project_cognition/implementation/architecture.md) | Modules, data flow, design decisions |
| [Project log](.project_cognition/log.md) | What was built when, findings, bugs fixed |
| [requirements.md](requirements.md) | Original requirements |
| [current-analysis.md](current-analysis.md), [proposed-approach.md](proposed-approach.md) | Original pre-implementation analysis (historical) |
| [samples/README.md](samples/README.md), [music/README.md](music/README.md) | Test media to collect; music licences and credits |

## Status

The MVP pipeline (PLAN_001 Phases 0–5) is complete: 111 tests (`uv run pytest`). It has been validated on 30 real
33 MP photos with a CC BY music track.

Still open:
- Gate G1 needs your labels and some real phone clips, to validate the video half of the quality filter, clip
  sound and speech handling on real footage.
- GPU video encoding waits on an NVIDIA driver update (CPU encoding is used meanwhile).
- PLAN_002 (local UI): The local UI is built (`uv run ssshots ui`), opening on your Videos (a card per video with its status and next step); one editor layout for the Detail Tour (hand-picked pan & zoom frames as a slide strip, autosave, undo) and the Montage (timeline with always-include/exclude/reorder); a quality-checked Library with an inspector; Settings (live effect, profiles), activity and decision logs, render comparison and system checks sit under one menu.
