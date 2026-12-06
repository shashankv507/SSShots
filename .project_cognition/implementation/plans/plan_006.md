---
id: PLAN_006
created: 2026-12-06
status: ACTIVE
based_on: problem_statement v4
supersedes: none (runs alongside PLAN_005, whose O4 is open; PLAN_003 R5/R6 and PLAN_004 I5 stay as they are)
---
# Plan 006: Video stabilisation, and shake judged after it

## Status (2026-12-06)
| Phase | State |
|---|---|
| S1 Research and choice | **Done**: L1-optimal camera paths (below) |
| S2 Stabiliser (`analyzers/stabilize.py`) | **Built**: 9 unit tests (shake removed with the window inside the frame, pans kept, steady/pan/invisible shake left alone, portrait margins, off switch, pixel warp, verdict after stabilisation, sway never rejects) |
| S3 Shake verdict after stabilisation (`video_quality.py`, config) | **Built**: Cubbon Picnic 7/7 clips reject -> keep (the user labelled them keep); samples: 082238 (shaky walk) reject -> keep, all others unchanged |
| S4 Renderer (`renderers/stabilized.py`, `segments.py`), montage hand-off | **Built**: rendered shake 42497 0.0049 -> 0.0017, 42501 0.0082 -> 0.0039, 42495 0.0076 -> 0.0034, 082238 0.0035 -> 0.0014; no borders, no colour shift; render about 1.7x slower for a stabilised shot |
| S5 Docs, tests, full suite | **Done**: USAGE (Shaky clips and stabilisation), CONFIGURATION, DEPENDENCIES (vidstab no longer needed), README, samples/README; shaky fixture beyond the crop margin; full suite on the GPU: 163 + 139 passed |

## Objective
The user's phone clips (Cubbon Picnic) were all rejected as shaky though the user labelled them keep. Make handheld
clips usable: stabilise them, and reject only what stays shaky in the video.

## What Changed
Measured on Cubbon Picnic: the fast shake was already 2-10x under the limit (the phone's own stabilisation); the
rejections came from slower sway (following children, 0.3-1.5 s), which the old check (Gaussian 0.5 s residual)
counted as shake. The old renderer stabilised (vidstab) only clips that had passed, so the rejected ones never got
there; vidstab on them cut the measured wobble by only 10-20%.

## Research (S1)
- Gyroflow (gyro data): best results, but needs a gyro log recorded with the clip and in-phone stabilisation off. Not
  available for ordinary/forwarded phone files.
- Deep full-frame methods (DIFRINT, VS3R 2026, TranStable 2025): heavy, research code, beyond a 4 GB GPU.
- **L1-optimal camera paths** (Grundmann, Kwatra, Essa, CVPR 2011; YouTube's stabiliser; Apple's Cinematic-L1 is a
  refinement): a linear program on the tracked motion; L1 on the path's 1st/2nd/3rd differences gives still,
  constant-speed and eased segments; hard constraints keep the crop window inside the frame (no borders). Chosen.

## Approach
- Model: similarity (shift, roll, scale) per frame from the existing LK + RANSAC tracker; B_t (window -> frame) per
  frame; residual F_{t+1} B_{t+1} - B_t is linear in B; weights 10/1/100 (normalised to 15 fps); scale pinned to
  +-2% (without it the solver zooms past the crop to buy margin), roll +-0.1.
- One solve per shot at the maximum crop (`quality.stabilize_max_crop`, 0.12) with a cost for moving the window
  away from the original framing; the crop used is what the path needs (rounded up to 0.5%). Accepted only if it
  cuts (shake + sway/4) by 15% and there is something visible (> 0.001); otherwise the clip is left untouched.
- Verdict: shake = residual at 0.15 s (`jitter_sigma_s`) of the *stabilised* motion, limit `jitter_max` 0.008
  (unchanged value). Sway = residual at 0.5 s (`sway_sigma_s`): lowers `steady` (half at `sway_max` 0.04), never
  rejects. A stabilised clip scores x(1 - crop/2).
- Render: same planner on the rendered frames at output fps, max crop from the item (`stabilize_crop`).

## Assumptions
- Phone clips carry their shake mostly as translation and roll; rolling-shutter wobble (jello) is not modelled.
- Asset width/height are display-oriented (they are: rotation swaps them in `ingest/metadata.py`).

## Risks
- Large subjects filling the frame can pull the camera-motion estimate (RANSAC follows the largest consistent
  motion); the stabiliser would then steady the subject, not the scene.
- Portrait clips have little sideways margin; big sideways sway stays (documented).
- The shake limit has no labelled truly-unwatchable phone clip yet; the synthetic shaky fixture (twice the crop
  margin) is still rejected.

## Out of Scope
- Gyro-based stabilisation (Gyroflow), rolling-shutter correction, full-frame (inpainted) stabilisation.
- A disk cache for stabiliser plans (in-process cache only; analysis of 15 clips takes about 7 s).
