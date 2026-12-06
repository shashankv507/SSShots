# Dependencies

Everything is free and runs locally. Versions are those verified on the development machine (Windows 11,
RTX 3050 Ti Laptop 4 GB, 20 threads); `uv.lock` pins the exact Python package set.

## System tools

| Tool | Version verified | Install | Used for | Required |
|---|---|---|---|---|
| FFmpeg / FFprobe (Gyan **full** build) | 9.1 | `winget install Gyan.FFmpeg` | Probing, preview copies, HDR→SDR (`zscale`, `tonemap`), encoding, assembly (`xfade`), loudness (`loudnorm`) | Yes. The "essentials" build lacks `zscale`. (Stabilisation is SSShots' own, with OpenCV and SciPy.) |
| ExifTool | 13.64 | `winget install OliverBetz.ExifTool` | Capture time and time zone, device, GPS, orientation (batched) | Yes |
| uv | 0.13.10 | `winget install astral-sh.uv` | Python 3.12 environment and packages | Yes |
| yt-dlp | 2026.11.23 | `winget install yt-dlp.yt-dlp` | Optional: downloading licensed music | No |
| NVIDIA driver | ≥ 610 for NVENC (installed: 576.57) | NVIDIA app / nvidia.com | GPU video encoding. Below 610, renders use libx264 on the CPU automatically. CUDA (for models) works on the installed driver. | No |

**FFmpeg 9 notes** (handled in code; listed here for anyone extending it):
- `-filter_complex_script` was removed: graphs are passed as files with `-/filter_complex <file>`.
- Output-side `-color_primaries` / `-color_trc` are ignored: colour tags are set with the `setparams` filter.

`ssshots doctor` checks all of the above.

## Python packages

Python **3.12** (via `uv python install 3.12`). Install: `uv sync --extra ml`.

### Core (`dependencies`)

| Package | Version | Used for |
|---|---|---|
| numpy | 2.5.5 | Arrays everywhere; the audio mixer |
| opencv-python | 5.1.0.95 | Sharpness, optical flow / camera motion, warps in the photo renderer, saliency maps |
| pillow | 13.0.0 | Image decoding, EXIF orientation, colour management (ICC → sRGB) |
| pillow-heif | 1.9.0 | HEIC/HEIF photos |
| imagehash | 4.3.2 | Perceptual hashes for burst/duplicate grouping |
| xxhash | 4.1.0 | Fast content ids (asset identity, cache keys) |
| scipy | 1.18.1 | Smoothing (camera trajectories), audio envelope filters |
| pydantic | 2.14.4 | Data contracts (media index, edit plan) and strict settings |
| pyyaml | 6.0.4 | Style files, overrides, labels |
| typer | 0.29.3 | Command-line interface |
| rich | 15.0.0 | Terminal tables and output |
| jinja2 | 3.1.6 | HTML contact sheet |
| fastapi | 0.165.0 | Local UI: web API (`ssshots ui`) |
| uvicorn | 0.55.0 | Local UI: web server (127.0.0.1 only) |
| segno | 1.6.6 | Phone access: the pairing QR code (pure Python, BSD) |
| ruamel-yaml | 0.19.1 | Local UI: edits `overrides.yaml` / `labels.yaml` without losing your comments |
| bitsandbytes | 0.50.2 | Loads the AI director's model in 4 bits so it fits the 4 GB GPU |
| accelerate | 1.16.0 | Places the 4-bit model on the GPU while loading |
| reverse_geocoder | 1.5.1 | Instagram post kit: the nearest town to a photo's GPS, offline. Only its bundled GeoNames table (places of 1000+ people) is used (LGPL-2.1; data CC BY 4.0, geonames.org). Country names: `social/countries.py`, from GeoNames too |

### AI/audio (`ml` extra)

| Package | Version | Used for |
|---|---|---|
| torch (CUDA 12.6 build) | 2.14.1+cu126 | Runs every model, on the GPU when available |
| open_clip_torch | 4.2.2 | CLIP ViT-B-32: "interesting" and aesthetic scores, embeddings for variety and pairing |
| transformers | 5.24.1 | Florence-2 object detection and captions; Qwen3-VL (AI director); native classes, no remote code |
| silero-vad | 6.3 | Speech detection (cut protection, music ducking) |
| librosa | 1.0.1 | Beat tracking, onsets, resampling |
| panns_inference | 0.1.1 | Ambient sound tagging (PANNs CNN14); pulls in torchlibrosa 0.1.0 |

### Development (`dev` group)

| Package | Version | Used for |
|---|---|---|
| pytest | 9.2.0 | Test suite (`uv run pytest`) |
| httpx | 0.29.0 | Test client for the UI's API |

The UI's browser code is plain JavaScript shipped in `src/ssshots/ui/static/`, with no Node.js build step and no
downloads at run time. One third-party library is vendored there:

| Library | Version | Used for | Licence |
|---|---|---|---|
| OpenSeadragon | 5.0.1 | Deep zoom in the Detail tour editor | BSD-3-Clause (`ui/static/vendor/OPENSEADRAGON-LICENSE.txt`) |

Browser checks during development drove the installed Edge with Playwright, run ad hoc
(`uv run --with playwright ...`). It is not a project dependency.

The **Browse with Windows…** button uses Tk, which comes with Python (no extra package).

Installed transitively and worth knowing: torchvision 0.29.2 (with torch), torchlibrosa 0.1.0 (with panns_inference).

## Models

Downloaded automatically on first use. No accounts or tokens are needed.

| Model | Purpose | Source | Download | GPU memory (peak, measured) | Stored in | Licence |
|---|---|---|---|---|---|---|
| Florence-2-base | Object boxes for tour details (people, buildings…) | Hugging Face `florence-community/Florence-2-base` | ~0.46 GB | 0.61 GB (fp16) | `~/.cache/huggingface` | MIT |
| CLIP ViT-B-32 (OpenAI weights) | Interest + aesthetic scoring, embeddings | Hugging Face `timm/vit_base_patch32_clip_224.openai` (via open_clip) | ~0.6 GB | 1.04 GB (with the aesthetic head) | `~/.cache/huggingface` | MIT |
| LAION aesthetic predictor v1 (ViT-B/32 linear head) | Aesthetic score | GitHub `LAION-AI/aesthetic-predictor` | 3 KB | (part of CLIP) | `.cache/models/` | MIT |
| tinylens image-orientation-small (DINOv2 ViT-S/14) | Stands up photos stored sideways without an orientation tag | Hugging Face `tinylens/image-orientation-small` (via timm) | 87 MB | none (CPU) | `~/.cache/huggingface` | Apache 2.0 |
| Qwen3-VL-4B-Instruct (AI director, default) | Detail tour: proposes frames, finds what you ask for, searches a photo following a direction, names and ranks frames, makes versions | Hugging Face `Qwen/Qwen3-VL-4B-Instruct` | 8.9 GB | 3.3 GB (4-bit) | `~/.cache/huggingface` | Apache 2.0 |
| Qwen3-VL-2B-Instruct (AI director, faster) | Same, lighter: simpler picks, repeats itself more | Hugging Face `Qwen/Qwen3-VL-2B-Instruct` | 4.3 GB | 1.8 GB (4-bit) | `~/.cache/huggingface` | Apache 2.0 |
| Silero VAD | Speech segments | bundled in the `silero-vad` package | (none) | CPU | package | MIT |
| PANNs CNN14 (`Cnn14_mAP=0.431.pth`) + AudioSet labels | Ambient sound tags | Zenodo record 3987831; Google AudioSet CSV | ~0.33 GB | 0.61 GB | `~/panns_data` | Code MIT; AudioSet ontology CC BY 4.0 |

Models load **one at a time** (enforced by `core/models.py`, hard limit 3.5 GB), so the 4 GB card is never shared.
The AI director is kept loaded between its own actions (loading takes ~30 s); any other model's step unloads it first.
Its models download only when you first use it from the Detail tour editor.
`panns_inference` normally downloads with `wget`, which Windows lacks; SSShots downloads both files itself.

Why CLIP **B-32** rather than B-16: LAION publishes its aesthetic head only for B-32 (and L-14).

## Media licences

| Asset | Licence | Obligation |
|---|---|---|
| `music/carefree_kevin_macleod.mp3`: "Carefree" by Kevin MacLeod | CC BY 4.0 | Credit line in published videos (see `music/README.md`) |
| Your photos/videos in `samples/` | Yours | Never committed (git-ignored) |

## Storage

| Location | Typical size | Notes |
|---|---|---|
| `.cache/` | ~600 MB for 45 files + test media | Preview copies, ~10 MB photo masters (6144 px JPEG q97), measurements. Safe to delete. |
| `out/` | ~25–90 MB per export | Renders and reports. Exports are kept until you delete them. |
| Model caches | ~1.4 GB, plus 8.9 GB (4B) and/or 4.3 GB (2B) for the AI director | Shared across projects. |

## Hardware assumptions

- 4 GB NVIDIA GPU, models loaded one at a time: the analysis models peak at ≤ 1.04 GB each, the AI director at 3.3 GB, so
  close other programs that use the GPU while it works. The analysis also runs on the CPU, slower; the AI director isn't
  practical there.
- Rendering uses the CPU encoder until the NVIDIA driver is updated (see above). Measured: a 60 s 1080p montage of
  33 MP photos renders in ~90 s; a 45 s detail tour in ~60 s.

## Online services (only when you ask)

| Service | When | What is sent |
|---|---|---|
| incompetech (`incompetech.com`: its catalogue, cached a week, and the track you add); Openverse (`api.openverse.org`) for Jamendo tracks | **Find more music…** / **Add to my music** in the Instagram post kit | The words you search for; then the chosen track is downloaded. |
| OpenStreetMap Nominatim (`nominatim.openstreetmap.org`) and Photon (`photon.komoot.io`); Overpass if Photon fails | **Find exact place** in the Instagram post kit | Only a position rounded to ~10 m. Answers are cached in `.cache/places/`. Map data © OpenStreetMap contributors (ODbL). |
