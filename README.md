# SSShots

A local, AI-assisted pipeline that turns a raw folder of travel photos and videos into edited videos, each
following an **Idea Stream**. It runs entirely on a Windows laptop with a 4 GB GPU, using open-source tools and
local models: no cloud, no subscriptions, no accounts.

**Streams available now:**
- **Zoom & Pan Detail Tour:** finds close, medium and wide frames in a high-resolution photo, moves between them
  (swoop, glide or cut), then pulls back to reveal the whole photo, padded with blur where its shape differs from the
  video's. Choose the frames yourself, let the AI suggest them, or both; frames that would look soft are marked.
- **Smart Mixed Montage:** picks the best, most varied shots from photos and video clips across the whole trip.
  It steadies handheld clips (L1-optimal camera paths, the method behind YouTube's stabiliser), skips footage that
  stays shaky, blurry and pocket footage, cuts on the music's beat, keeps clip sound with J/L-cuts, dips the
  music under speech and ambient sound, and normalises loudness to −14 LUFS.

**A local web UI** (`uv run ssshots ui`) covers the whole journey: add a folder, check its photos and clips, edit tours and
montages, and export as many videos as you like. An optional **AI director** (a vision-language model on your GPU) looks
at a photo and proposes frames following a *direction* you choose or write. With `--remote`, your paired phone can
use the same pages from anywhere, through Tailscale, while the laptop does the work (in progress: [PLAN_003](.project_cognition/implementation/plans/plan_003.md)).

Every keep/reject decision has a written reason (contact sheet, decision logs, render reports). Edit decisions
are a plain JSON plan you can inspect or change before rendering.

## Quick start (Windows)

```powershell
winget install Gyan.FFmpeg astral-sh.uv OliverBetz.ExifTool yt-dlp.yt-dlp
uv sync --extra ml                 # Python 3.12 + CUDA PyTorch + models' libraries
uv run ssshots doctor              # check tools, codecs, GPU

uv run ssshots ui                  # everything in the browser, or step by step from the command line:
uv run ssshots analyze samples     # index + quality filter -> out/samples-*/report/index.html
uv run ssshots plan samples --stream detail_tour
uv run ssshots render samples --stream detail_tour
uv run ssshots plan samples --stream smart_montage --set target_duration_s=60 --set music=music/carefree_kevin_macleod.mp3
uv run ssshots render samples --stream smart_montage
```

Model weights (~1.4 GB in total) download on first use. The AI director's model (8.9 GB, or 4.3 GB for the smaller one)
downloads only when you first use it.

## Documentation

| Document | Contents |
|---|---|
| [docs/REMOTE.md](docs/REMOTE.md) | Using SSShots from your phone: Tailscale setup, pairing, what a phone may do, a lost phone |
| [docs/USAGE.md](docs/USAGE.md) | Workflow, every command, the UI (Videos, exports, editors, AI director), output locations, contact sheet, tuning with labels, `overrides.yaml`, troubleshooting |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every setting: default, effect, when to change it |
| [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md) | System tools, Python packages, models (size, GPU memory, licence), storage, hardware |
| [config/default_style.yaml](config/default_style.yaml) | The settings themselves, commented |
| [docs/schema/](docs/schema/) | JSON Schemas of the media index and edit plan (`ssshots schema`) |
| [Current plan (PLAN_003: phone remote control)](.project_cognition/implementation/plans/plan_003.md) · [UI plan (PLAN_002)](.project_cognition/implementation/plans/plan_002.md) · [MVP plan (PLAN_001)](.project_cognition/implementation/plans/plan_001.md) | Phases, gates, risks, status |
| [Architecture](.project_cognition/implementation/architecture.md) | Modules, data flow, design decisions |
| [Project log](.project_cognition/log.md) | What was built when, findings, bugs fixed |
| [requirements.md](requirements.md) | Original requirements |
| [current-analysis.md](current-analysis.md), [proposed-approach.md](proposed-approach.md) | Original pre-implementation analysis (historical) |
| [samples/README.md](samples/README.md), [music/README.md](music/README.md) | Test media to collect; music licences and credits |

## Status

The MVP pipeline (PLAN_001 Phases 0–5) and the local UI (PLAN_002) are built, and the UI has been extended since with the
AI director, directions, frame sizes, whole-photo framing and the exports list (see the
[project log](.project_cognition/log.md)). `uv run pytest` runs about 200 tests. The pipeline has been used on 30 real
33 MP photos with a CC BY music track.

Still open:
- Gate G1 needs your corrected labels, to validate the quality filter (its video half especially), clip sound and
  speech handling on real footage.
- The AI director's names, reasons and rankings are helpful but not reliable: check the frames yourself. Its quality has
  only been judged by eye, on a handful of photos.
- GPU video encoding waits on an NVIDIA driver update (≥ 610); the CPU encodes meanwhile.
