# samples/

Put your real test media here: about 30 files, copied (not moved) from your phone or camera.
Everything in this folder except this README and `labels.yaml` is git-ignored, so your photos are never committed.

## What to include (gate G1 needs this variety)
| # | What | Why |
|---|---|---|
| 1 | iPhone HEIC photos (3–5) | HEIC decode, Display P3 colour, EXIF time zones |
| 2 | iPhone HDR video (`.MOV`, recorded with HDR on) | HLG/Dolby Vision → SDR tone mapping |
| 3 | Android video (`.mp4`) | different metadata tags, often variable frame rate |
| 4 | A portrait (vertical) video | rotation metadata and 9:16 framing |
| 5 | A clip that starts or ends in your pocket / pointing at the ground | pocket detection |
| 6 | A slow intentional pan (landscape, street) | must be **kept** |
| 7 | A shaky walking clip | **stabilised** and kept if that steadies it; otherwise rejected or trimmed |
| 8 | A burst of 5+ near-identical photos | duplicate grouping |
| 9 | One genuinely blurry photo | blur filter |
| 10 | One detail-rich photo of 24 MP or more (carvings, market, architecture) | Phase 3 detail tour |
| 11 | Clips/photos of the same place from two devices | clock-offset correction (Phase 4) |

## Workflow
```powershell
uv run ssshots analyze samples           # index + contact sheet (out/samples-*/report/index.html)
uv run ssshots eval init samples         # writes samples/labels.yaml pre-filled with predictions
# edit samples/labels.yaml (or set "Your verdict" in the UI's Library): fix every verdict you disagree with (keep | reject | reject:<reason>)
uv run ssshots eval quality samples      # agreement; G1 passes at >= 90%
uv run ssshots eval quality samples --sweep quality.jitter_max=0.004:0.016:0.002
```
