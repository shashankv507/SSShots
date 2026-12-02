---
id: PLAN_002
created: 2026-11-29
status: SUPERSEDED
based_on: problem_statement v2
supersedes: PLAN_001
---
# Plan 002: Local UI for observability, section tuning and a Tour Studio for user-chosen frames

## Status (2026-11-29)
| Phase | State |
|---|---|
| UI-1 Foundation | **Built**: gate U1 met (UI plan byte-identical to CLI plan) |
| UI-2 Tour Studio | **Built**: gate U2 met (hand-picked frames incl. one kept soft, my order then auto order, render reports the soft frame; tests + browser walk-through) |
| UI-3 Tune | **Built**: gate U3 met (threshold change re-scored in ~0.12 s with nothing written; saved profile gives a byte-identical plan via --style) |
| UI-4 Montage + Renders | **Built**: timeline lanes, pin/ban/reorder (order override now honoured by the planner), re-plan with the plan's own settings, render history (3 per name) + side-by-side comparison with shot diff |

**Built after the plan, at the user's request** (details in `log.md`, use in `docs/USAGE.md`):
- UI reorganised by journey: Videos (in progress + every export), Library, two editors with one layout, ⚙ for the rest;
  the plan's Runs/Media/Tour Studio/Tune are now Activity log/Library/Detail tour editor/Settings.
- Detail tour: frames of any shape with blur/colour around, seven video formats, viewfinder, pace controls (swoop, glide,
  cut; 0 s per frame), close/medium/wide frames, whole-photo reveal, suggestions tray instead of assist mode.
- AI director (Qwen3-VL) with editable directions, versions, ranking and find.
- Exports kept and deletable one by one; new Add folder dialog.
- uPlot wasn't needed (charts are inline SVG).

## Objective
Add an optional local UI on top of the fully automatic pipeline (problem statement v2):
1. **Observe:** runs, stages, timings, cache use, GPU memory, every decision and its reason, renders and reports.
2. **Tune:** settings by pipeline section (quality, tour, montage, audio, output), with each change's cost visible
   and live feedback where it is cheap.
3. **Tour Studio:** deep-zoom into a photo, choose several frames by hand (AI-assisted by default), order them
   yourself or automatically, and let the rest of the pipeline (camera path, timing, reveal, render) run on them.

The CLI stays complete and automatic. The UI calls the same pipeline functions and writes only files the pipeline
already honours (`overrides.yaml`, style files, `labels.yaml`), so UI choices and CLI runs always agree.

## What Changed
PLAN_001 (MVP, Phases 0–5) is built and was validated on real photos. The user then set the next requirement:
user control alongside automation, specifically observability, per-section tuning and manual frame selection for
Pan & Zoom. PLAN_001's remaining work carries over here (see "Carried over").

**User decisions (2026-11-29):**
1. **Soft frames are the user's call.** A frame below the sharpness budget is flagged, with "widen to the sharpest
   allowed zoom" offered, but the user may **keep it as drawn** when it matters to the story. Thresholds may also
   need tuning, so the budget itself is adjustable in the UI.
2. **Default mode: AI-assisted.** AI suggestions appear for the user to accept, edit or dismiss; the user's frames
   always stay. Auto and Manual modes are also available.
3. **Order:** keep the frames in the user's order with drag-to-reorder, **or** switch to automatic ordering
   (shortest camera path).

## Approach
- **App:** `uv run ssshots ui` starts FastAPI + uvicorn on `127.0.0.1:8765` (localhost only) and opens the browser.
  The frontend is plain JavaScript modules with no build step, plus vendored OpenSeadragon (BSD-3) for deep zoom and
  uPlot (MIT) for charts.
- **Jobs:** one background worker runs analyze / plan / preview / render / eval, pushing progress to the browser
  (server-sent events). A single worker keeps the "one model on the GPU at a time" rule.
- **Single source of truth for settings:** descriptions and a cost class
  (`verdict` = instant, `plan` = re-plan, `analysis` = re-analyse) move into the pydantic config fields.
  `docs/CONFIGURATION.md` is generated from them, and the doc tests keep it in sync.
- **Manual frames in `overrides.yaml`**, so they survive re-planning and work from the CLI too:
  ```yaml
  tour:
    "4c3027ce":                 # photo id prefix
      mode: assist              # auto | assist | manual   (default: assist)
      order: keep               # keep (user order) | auto (shortest path)
      frames:
        - {box: [1646, 611, 3400, 1597], dwell_s: 3.0, label: village}
        - {box: [459, 4958, 3570, 6708], label: person, keep_soft: true}   # user accepted it below the budget
      dismissed: [[3500, 1750, 5250, 2736]]   # AI suggestions the user rejected (not shown again)
  ```
  The old `roi:` entries are read as manual frames, so existing overrides keep working.
- **Planner semantics:**
  - **manual:** exactly the user's frames.
  - **assist:** the user's frames plus AI details filling any free slots up to `n_details`, avoiding overlap with
    user frames and dismissed boxes.
  - **auto:** today's behaviour.
  - User frames are never dropped. A soft frame is widened automatically only when `keep_soft` is false and the user
    pressed "fix" in the UI; the plan records `r_eff` and a `below_budget` flag, and the render report states it.
  - With `order: keep` the planner skips its own ordering.
- **Instant feedback without rendering:** a frame-check endpoint (shape, budget with `k_eff`, overlap), a
  single-frame endpoint (the real renderer at 540p, ~50 ms), and camera-path geometry for the overlay.
- **Run records:** `out/<input>/runs/<timestamp>.json` with stages, timings, cache hits/misses, model peaks and
  errors, written by the CLI and the UI alike.

## Phases
1. **UI-1 Foundation (~3 days):** `ssshots ui`; job runner with live progress; run records from the CLI and jobs;
   **Runs** screen (stages, timings, cache, GPU, decision browser, doctor status); **Media** screen (interactive
   contact sheet, asset inspector with metadata, quality curves, audio tags, detail candidates; actions: label, ban,
   pin, open in Tour Studio).
   *Gate U1:* a full analyze + plan + render driven from the UI matches the CLI output byte-for-byte in its plan;
   decisions from logs are browsable; the UI only ever writes overrides, style or labels files.
2. **UI-2 Tour Studio (~4 days):** deep zoom from image tiles cut from the master; aspect-locked frame drawing,
   move, resize, delete, label, dwell; drag-to-reorder list with an **order: keep | auto** switch; **modes
   Auto / Assist (default) / Manual** with AI suggestions as dashed, scored boxes (accept / dismiss); live budget and
   overlap badges with **"widen to sharpest allowed" or "keep as drawn"** per frame; camera-path overlay; scrub
   preview; Plan / 540p preview / Render buttons; multi-photo strip; planner support for the `tour:` overrides block.
   *Gate U2:* on DSC06179 and DSC06205 the user builds a tour from hand-picked frames (including one deliberately
   kept below budget), reorders them, switches to auto order, and renders. The render follows the chosen frames
   exactly and reports the below-budget frame.
3. **UI-3 Tune (~2.5 days):** per-section setting forms generated from the config model, with defaults, values,
   descriptions and cost badges; live keep/reject counts and label agreement while dragging quality thresholds;
   sweep charts; profiles (named style files) with a diff against the defaults; CONFIGURATION.md generated.
   *Gate U3:* changing a quality threshold updates counts in under 2 s without re-analysis; a saved profile
   reproduces the same plan from the CLI with `--style`.
4. **UI-4 Montage + Renders (~3 days):** timeline (shots by moment, dissolves, beat ticks; sound lanes with J/L-cuts
   and the ducking curve; reasons on hover; pin, ban, reorder); render player, report and side-by-side comparison.
   *Gate U4:* pinning or banning from the timeline re-plans and the change shows in the next render.

**Carried over from PLAN_001:**
- Gate G1: labels in `samples/labels.yaml` plus real phone clips, to validate the video quality filter, clip sound
  and speech on real footage.
- NVENC waits on NVIDIA driver ≥ 610.
- Moment changes landing on downbeats would need lookahead.
- Phase 6 extras (OTIO export, overlays, Whisper, streams 3–4) come after this plan.

## Assumptions
- Browser use on the same machine (Edge or Chrome); no remote access or accounts.
- 6144 px masters are detailed enough for frame picking (33 MP sources are downscaled ~12% in width); tiles come from
  the master, so what you pick is what renders.
- FastAPI/uvicorn, OpenSeadragon and uPlot work offline once installed or vendored.
- One job at a time is acceptable (GPU constraint); the UI stays responsive while a job runs.

## Risks
| Risk | Mitigation |
|---|---|
| UI and CLI drift apart (two code paths) | UI calls the same functions; run records and plans compared in gate U1; no logic in the frontend except geometry |
| Concurrent edits to `overrides.yaml` (UI + hand edits) | Save checks the file's modification time and asks before overwriting; YAML stays human-editable |
| Frame-check numbers differ from what renders | The check endpoint uses the planner's own budget function and the renderer's master; covered by tests |
| Deep-zoom tiles cost disk/time on many photos | Tiles generated on demand and cached per content id; only opened photos are tiled |
| Frontend complexity without a framework | Small modules per screen; geometry helpers unit-tested in Python where they mirror planner rules |
| Scope creep into a full NLE | Montage editing limited to pin/ban/reorder in UI-4; deeper editing via OTIO export later |

## Out of Scope
- Remote/multi-user access, authentication, cloud hosting.
- A general video editor (trimming clips frame by frame, keyframing arbitrary effects, titles).
- Mobile/touch-optimised layouts (desktop browser first).
- Manual frame selection inside video clips (photos only in this plan).
- New idea streams, OTIO export, Whisper captions (stay in the backlog).
