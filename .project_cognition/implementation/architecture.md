---
active_plan: plan_001
updated: 2026-11-29
state: phase-1-complete
---
# Architecture: Current State

**Status:** Phases 0–1 complete (2026-11-29). Next: Phase 2 (ingest, normalization, quality). Target design: `plans/plan_001.md`.

## What exists
| Module | Role |
|---|---|
| `core/tools.py` | Binary lookup (PATH + winget dirs), UTF-8 subprocess runner |
| `core/capabilities.py` | Probes encoders (real test encode), filters, HLG tonemap → `.cache/capabilities.json` |
| `core/ffmpeg.py` | `ffmpeg()` (filter graphs via `-/filter_complex <file>`), `ffprobe_json()`, `encoder_args()` (NVENC or libx264 from capabilities), `BT709_SETPARAMS` |
| `core/hashing.py` | Asset id = xxh3_128(size + first/last 4 MiB); `FileRegistry` (size, mtime_ns) fast path in `.cache/files.json` |
| `core/cache.py` | `AnalyzerCache`: `.cache/assets/<id[:2]>/<id>/<analyzer>@<ver>-<params8>.{json,npy}`, `get_or_compute`, `media_path` |
| `core/io.py` | Atomic writes |
| `core/config.py` | `StyleConfig` (strict pydantic) from `config/default_style.yaml` ← user style ← dotted overrides |
| `core/timebase.py` | Rational rates, frame↔second conversion, `ProxyMap` (proxy↔source time) |
| `core/schema.py` | `Asset`, `Window`, `ROI`, `MediaIndex`, `EditPlan` (`VideoItem`, `AudioItem`, `CameraKey`), JSON Schema export |
| `core/overrides.py` | `overrides.yaml` (ban/pin/roi/duration/order), parsed as strings so id prefixes are kept intact |
| `core/decisions.py` | `DecisionLog` JSONL per stage; `read_decisions` |
| `core/models.py` | `gpu_model()`: one model resident at a time, peak VRAM logged, 3.5 GB hard limit |
| `core/workspace.py` | Paths: shared `.cache/`, per-input `out/<slug>/` (media_index, logs, overrides, streams) |
| `ingest/scanner.py` | Discover → identify (parallel hashing) → incremental `assets.json`; duplicate-file and moved-file handling |
| `cli.py` | `ssshots doctor`, `scan`, `schema` |
| `tests/fixtures/make.py` | Synthetic media: steady, shaky, blurry, dark/pocket, portrait, VFR, HLG HDR, 12 MP detail, burst, EXIF-rotated, HEIC, tiny PNG |

## Conventions
- Timeline = integer frames at plan fps. Source in/out = source seconds (µs-rounded), origin = first video PTS.
- Every verdict goes through `DecisionLog` (reports are generated from it).
- SDR video chains end with `BT709_SETPARAMS`; FFmpeg 9 ignores output `-color_*` flags.

## Machine facts (verified)
- FFmpeg 9.1 Gyan full build; all required filters plus libplacebo; HLG→SDR chain works.
- **NVENC unusable:** driver 576.57 < 610 required. Renders use `libx264` until the driver is updated.
- torch 2.14.1+cu126 with CUDA available; 3.9 GB VRAM free.

## Target shape (from PLAN_001)
```text
raw folder ─▶ scan/ingest ─▶ analyzers (CPU first, GPU models one at a time) ─▶ media_index/
                                                                        │
                         style.yaml + overrides.yaml ─▶ stream planners ─▶ edit_plan.json
                                                                        │
                          frame renderer (photos) + FFmpeg segments (video) ─▶ concat ─▶ single audio mix ─▶ .mp4
```
