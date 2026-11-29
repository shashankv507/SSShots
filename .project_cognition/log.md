# Project Log

<!-- 2026-11-29T14:37:05+05:30 [planning] [new-plan] PLAN_001: Detailed execution plan for the automated travel photo & video pipeline, based on requirements.md, current-analysis.md, proposed-approach.md and the revised analysis -->
## 2026-11-29
- Created PLAN_001: detailed MVP execution plan (Detail Tour + Smart Montage) based on requirements.md, current-analysis.md, proposed-approach.md and the revised analysis
- No previous plan to supersede (first plan); initialized problem_statement v1 and architecture.md

<!-- 2026-11-29T15:10:00+05:30 [implementation] [phase-0] PLAN_001 Phase 0 complete -->
- Phase 0 done: installed FFmpeg 9.1 (Gyan full), uv, ExifTool 13.64, yt-dlp; Python 3.12 venv with core + ml deps (torch cu126, CUDA OK)
- `ssshots doctor`: 31 ok, 2 warnings, 0 failures; 2 pytest tests pass
- Finding: NVENC needs NVIDIA driver >= 610 (installed 576.57); pipeline falls back to libx264 via `.cache/capabilities.json`

<!-- 2026-11-29T16:05:00+05:30 [implementation] [phase-1] PLAN_001 Phase 1 complete -->
- Phase 1 done: cache, hashing/registry, config, timebase, schemas, overrides, decisions log, GPU model manager, ffmpeg wrapper, workspace, incremental `ssshots scan`, synthetic fixtures
- 21 tests pass (incl. real-CUDA VRAM test). Acceptance: rescan reads 0 files (0.05 s); adding 1 file reads exactly 1
- Findings: FFmpeg 9 removed `-filter_complex_script` (use `-/filter_complex <file>`) and ignores output `-color_*` flags (use `setparams`); YAML turns unquoted hex prefixes like `012345` into numbers, so overrides load with BaseLoader. Plan updated.

<!-- 2026-11-29T17:30:00+05:30 [implementation] [phase-2] PLAN_001 Phase 2 built; gate G1 open -->
- Phase 2 built: metadata, proxies, photo/video/audio analyzers, orchestrator, contact sheet, eval loop (`ssshots analyze | report | eval init | eval quality`)
- 55 tests pass. Synthetic set (18 files): every verdict correct; smooth pan kept (measured speed within 1% of truth), shake rejected, cut found at 3.0 s
- Findings: testsrc2 is unusable for motion tests (moving content, flat areas); fixtures rebuilt from a textured still with known crops. Per-pixel scene diff treated shake as cuts, so shot detection switched to HSV histograms and motion tracks are built per shot. ffmpeg drawbox `t` means thickness, not time.
- Gate G1 needs ~30 real files in samples/ (see samples/README.md)

<!-- 2026-11-29T19:40:00+05:30 [implementation] [phase-3] PLAN_001 Phase 3 built; G2 mostly met -->
- Phase 3 built: camera maths (eases, van Wijk-Nuij paths, clamping, speed stats), ROI candidates (multi-scale windows + spectral-residual saliency + Florence-2 boxes, CLIP interest + LAION aesthetic, effective-resolution factor), planner (budget, overlap, ordering, speed-limited camera), trilinear frame renderer, assembly with xfade, render report; CLI `plan | preview | render`
- 76 tests pass. 12 MP fixture: 3 details, max zoom 2.2x, min 0.94 source px/output px; 28 s tour renders at 1080p in 42 s (libx264), 540p preview 11.5 s
- Models: Florence-2-base 0.61 GB peak, CLIP ViT-B-32 + aesthetic 1.04 GB peak (no HF token needed)
- Findings: a 12 MP photo only allows ~2.6x zoom at 1080p (budget is real); k_eff must be checked for every candidate (top-N by detail density excluded the only usable large crops); a popping test must isolate the level switch (eps 1e-4), or zoom change masks it
- Defaults changed: max_pan_speed 0.25 view-widths/s (0.15 made moves ~13 s), rho 1.2, CLIP B-32
- G2 open item: visual judder check on a real high-res photo
