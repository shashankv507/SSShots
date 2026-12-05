---
id: PLAN_005
created: 2026-12-05
status: ACTIVE
based_on: problem_statement v4
supersedes: none (separate from PLAN_004, whose I5 is deferred; PLAN_003 R5/R6 stay open)
---
# Plan 005: Deterministic frame order for detail tours

## Status (2026-12-05)
| Phase | State |
|---|---|
| O1 Features, strategies, path quality | **Built** (2026-12-05): `streams/frame_order.py`; 9 tests (each strategy, smooth path shortest and crossing-free incl. 14 frames, Q, determinism, shuffle-invariance over 12 shuffles x 4 layouts). Fixes on the way: centroid/axis in canonical order (orbit changed under shuffling); "against the main direction" scaled by elongation (a ring scored 79) |
| O2 Matcher (fits, ranking, merging, reasons, top 3) | **Built** (2026-12-05): `match()`; gate met: row -> sweep, ring -> orbit, nested -> zoom out, scatter -> smooth (and a spiral layout -> spiral), stable and shuffle-proof; 16 tests in all. Tuned: spiral fit also needs a real size spread (a scatter's +-17% sizes lined up with distance by chance); "your order matches" lists at most 2, one per suitable family |
| O3 Endpoint + editor Order list | **Built** (2026-12-05): endpoints, Order drop-down (Auto top 3, each strategy), Get orders on demand, cards with map, score and breakdown, Your order scored too (user request), tap = strip reordered and saved; tests: endpoints + a picked order is the next plan's order; phone-size run on a scratch copy (7 frames: your order 63 -> Smooth path 79). Found on the way: push-in rests weren't detected (carousel, music sync), fixed with `dwells()`; the e2e test now requires every frame's arrival and departure |
| O4 Docs, full suite | Not started |

## Objective
Give the user good, explainable orders for the frames of a detail tour. Several order strategies (zoom out, sweeps,
orbit, spiral, smooth path, coverage) are computed from frame size and position only, deterministically; a matcher
scores the current frames against every strategy and offers the best three with plain-language reasons; in the
editor the user picks one or keeps their own order.

## What Changed
Today a tour has two orders: `keep` (the user's) and `auto` (the shortest camera path, with a pull toward the
reveal). The user wants recognisable choreographies to choose from, explained, without giving up their own order or
changing existing renders.

## Requirements (user, 2026-12-05)
- The final reveal (whole photo) is not part of the frame list; the order covers only the chosen frames.
- Strategies (more can be added later): zoom out; sweep (sides, bottom-up, diagonals, main axis); orbit; spiral out;
  least-backtrack smooth path with no self-crossings; coverage-greedy.
- Fully deterministic, from frame size and position only: no randomness, stable tie-breaks; the same input gives the
  same order, and shuffling the input list changes no strategy's result.
- A matcher scores the current frame list against every strategy and offers the best few (top 3), each with a
  plain-language reason.
- Editor: an Order drop-down (Auto: top 3 picks by default, then each strategy), orders made on
  demand for the current frames; clicking one rearranges the tray so the next preview uses it. Compatible with
  `order: keep | auto`. Picking an order reorders
  `spec.frames` and sets `order: keep` (no new schema field). `auto` keeps today's behaviour.
- Tests: row -> sweep, ring -> orbit, nested -> zoom out, scatter -> smooth path ranked first; determinism (same input
  twice, shuffled input).

## Code facts (checked 2026-12-05)
- `streams/detail_tour.py`: `order_with_spec()` (keep: the user's frames in order, AI additions appended along the
  shortest path from the last one) and `order_details()` (auto: exhaustive van Wijk-Nuij shortest path up to 7
  frames, else nearest neighbour; the cost includes 0.5 x the hop to the reveal and a direction-flip term).
- `renderers/camera.py`: `vwn_length(a, b, rho)` on views `(cx, cy, w)` in source pixels.
- `core/overrides.py` `TourSpec`: `order: Literal["keep", "auto"] = "keep"`, `extra="forbid"` (so no new field: an
  older app would reject it).
- `static/studio.js`: radios `name="order"` "My order / Shortest path"; reordering by hand sets `order = "keep"`.

## Design

### 1. Frame features (normalised to the photo, W x H)
- Per frame: centre `c = (cx/W, cy/H)`; size `s = sqrt(w*h / (W*H))`; zoom `z = log s`; view `(cx, cy, vw)` with
  `vw = max(w, h * aspect)` (the camera width that shows the box), for travel.
- Travel between frames = `vwn_length` of their views (pan and zoom together, as the camera moves).
- Set descriptors:
  - size spread `z_max - z_min`; nesting = share of pairs where one box contains the other (>= 90% of the smaller
    box inside the larger);
  - elongation from PCA of the centres: `l1 / (l1 + l2)`, main-axis angle;
  - ring-ness: coefficient of variation of the distance to the centroid (low = ring) and angular coverage (360
    minus the largest angular gap);
  - spiral-ness: Spearman rank correlation between distance from the focus and size;
  - overlap (mean pairwise intersection over the smaller box) and clumping.

### 2. Strategies (pure functions: frames -> order of indices)
- `zoom_out`: size ascending; frames within ~10% of each other's size form a group, visited nearest-to-previous.
- `sweep_*`: sort by projection on a direction: `lr`, `rl`, `tb`, `bt`, four diagonals (`tl_br`, `br_tl`, `tr_bl`,
  `bl_tr`) and `axis` (PCA main axis; its sign is fixed so it starts at the end nearer the top-left). Ties:
  perpendicular coordinate, then size.
- `orbit_cw` / `orbit_ccw`: angle around the centroid, starting just after the largest angular gap (so the circle
  never wraps back on itself).
- `spiral_out`: focus = the smallest frame's centre (ties: nearest the centroid); rings by distance from the focus
  (ring width = max distance / ceil(n/4)); within a ring, clockwise angle continuing from the previous frame.
- `smooth`: exact open path (Held-Karp bitmask DP up to 12 frames; beyond that nearest neighbour from the outermost
  frame). Cost = travel + lambda * turning + mu * crossings, then 2-opt untangling in a fixed index order until no
  crossings remain or no move improves.
- `coverage`: the largest frame first, then the frame adding the most new photo area per unit of travel (area on a
  fixed 64 x 64 grid).
- Determinism everywhere: frames are first put in a canonical order (by box tuple), every sort key is rounded to
  1e-6 and ends with (box tuple, canonical index); loops run in canonical order; results are mapped back to the
  caller's indices. So shuffling the input can't change a result.

### 3. Path-quality score Q (0-100, the same for any order, the user's included)
From normalised costs of the order:
- `T` travel / shortest-path travel (>= 1); `X` self-crossings of the centre polyline (non-adjacent segments);
  `B` backtracking (turns sharper than 120 degrees, plus movement against the main direction); `K` mean turning
  angle / pi; `J` largest hop / photo diagonal; `Zc` zoom churn (sum of |dz| / size spread, minus the minimum).
- `Q = 100 * clip(1 - (wT*(T-1) + wX*X + wB*B + wK*K + wJ*J + wZ*Zc), 0, 1)`, weights in one table (`Q_WEIGHTS`),
  tuned by the layout tests. One or two frames: Q = 100.

### 4. Matcher (per strategy family)
- Fit `F` (0-1) from the descriptors: zoom_out <- nesting and size spread; sweep <- elongation (rising from ~0.75);
  orbit <- low radius CV and angular coverage of about 240 degrees or more; spiral <- spiral-ness of about 0.5 or
  more and radius spread; smooth <- a constant baseline (always a candidate); coverage <- size spread with low
  overlap.
- Each family offers its best variant (highest Q; ties: reading order, L->R before R->L, T->B before B->T).
- Rank by `score = 0.6 * F + 0.4 * Q / 100`; agreement with the user's current order (Kendall tau, 0-100%) is shown,
  not scored. Ties: fixed family priority (zoom_out, sweep, orbit, spiral, coverage, smooth).
- Strategies giving the same order are merged ("Left to right, also the smoothest path"). At most 3 options with
  score >= 0.35, plus "Your order" with its Q and "matches <strategy> (n%)" when the agreement is high.
- Reasons in plain words, e.g. "Your frames lie along a line: a left-to-right sweep never doubles back"; "The frames
  sit on a ring: the camera circles once"; "Each frame holds the last: zooming out builds to the reveal".

### 5. API
`POST /api/{slug}/tour/{id}/orders {frames, aspect}` -> `{current: {quality, matches}, options: [{key, name, reason,
order: [indices], quality, fit, agreement}]}`. Pure computation, no models, fast; works from the phone.

### 6. Editor (user, 2026-12-05)
- An **Order** drop-down replaces the My order / Shortest path radios. Entries: **Auto: top 3 picks** (the default),
  then every strategy by name (Zoom out, Sweep left to right, ... , Orbit, Spiral out, Smooth path, Coverage).
  Today's Shortest path (`order: auto`) leaves the menu (user: not used; their orders are their own). The export
  still reads `auto`, so a tour saved with it renders as before; the editor shows a note on such a tour (one today:
  samples, DSC06267), and clicking an order or dragging a frame switches it to `keep`.
- **Get orders** computes on demand for the frames as they are now; after the frames change (added, removed, moved,
  resized) the list is marked out of date until it's asked for again. Nothing is reordered by itself.
- Auto is the default selection; nothing moves until the user clicks an order.
- Auto lists the top 3 (name, plain-language reason, quality bar, a small numbered-dot diagram); a strategy shows its
  one order with its quality. **Clicking an order rearranges the frames in the tray** (`spec.frames` reordered,
  `order: keep`, saved), so **Update preview** afterwards renders that order. Dragging frames by hand still works
  and is "my order".
- Works at phone size (412 px).

## Phases and gates
- **O1** `streams/frame_order.py`: features, strategies, Q. Tests: each strategy on synthetic layouts; determinism;
  shuffle-invariance.
- **O2** Matcher: fits, ranking, merging, reasons, top 3. Gate: row -> sweep, ring -> orbit, nested -> zoom out,
  scatter -> smooth ranked first; stable output.
- **O3** Endpoint + editor panel; picking an order flows into the plan (`order: keep`) and the render; phone-size
  check (writes intercepted on a scratch copy).
- **O4** Docs (USAGE, architecture, plan status, log), full suite on the GPU.

## Assumptions
- Frame sets are small (typically 3-12; the exact smooth search is limited to 12).
- Frame boxes are in source pixels as stored in `overrides.yaml` (`tour.<id>.frames[].box`).

## Risks
- Fit thresholds may rank a borderline layout unexpectedly; the layout tests pin the intended behaviour, and the
  user always sees the reasons and their own order.
- AI additions (assist mode) aren't chosen frames: they keep following the user's order along the shortest path.

## Out of scope
- Changing `order: auto` (existing renders keep their order); orders that include the reveal; timing or music.
