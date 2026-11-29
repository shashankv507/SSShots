# Configuration reference

Every tunable lives in [`config/default_style.yaml`](../config/default_style.yaml). Defaults are defined in code
(`src/ssshots/core/config.py`) and **must match** that file; `tests/test_docs.py` fails if a setting is missing
from either the YAML or this page, or if the YAML disagrees with the code.

## How settings are applied

Later layers win:

1. `config/default_style.yaml`
2. your own style file: `--style my_style.yaml` (only the keys you want to change; nested sections merge)
3. single keys on the command line: `--set tour.n_details=4 --set audio_mode=music` (dotted paths; values are YAML)

Unknown keys are **errors**, not silently ignored, so a typo can't quietly do nothing.

**What changing a setting costs:**
- **Quality thresholds** (`quality.*`) re-run only the keep/reject step from cached measurements: a second or two, no re-analysis.
- **Planning settings** (`tour.*`, `montage.*`, `audio.*`, top level) need a new `ssshots plan`, then a render.
- A few settings change cached analysis and recompute it once per file:
  - `aspect`, `tour.use_florence` and `tour.effective_retention` recompute detail candidates;
  - `trip_timezone` recomputes metadata.

Per-file hand edits (ban a file, force one in, fix a detail box, change a duration) don't go here. They go in
`out/<input>/overrides.yaml`; see [USAGE.md](USAGE.md#overridesyaml).

---

## Top level

| Key | Default | What it does | When to change |
|---|---|---|---|
| `aspect` | `"16:9"` | Output shape: `"16:9"` (landscape) or `"9:16"` (vertical, for Reels/Shorts). | Vertical social video. |
| `resolution` | `1080p` | Output size: `540p`, `1080p` or `4k`. Previews are always 540p. | 4K output (tours need ≥ 24 MP photos for 4K zooms). |
| `fps` | `30` | Output frame rate. | 60 for very smooth pans. |
| `target_duration_s` | `75` | Montage length in seconds (the planner lands within a fraction of a second). | Every montage. |
| `pacing` | `medium` | Average shot length: `calm` 3.5 s, `medium` 2.6 s, `energetic` 1.8 s. | Mood. |
| `audio_mode` | `mixed` | Montage sound: `sync` (clip sound only), `music` (music only), `mixed` (clip sound + ducked music). | Music-only edits, or no music. |
| `framing` | `blurfill` | How clips of another shape fit the frame: `blurfill` (blurred fill, no black bars), `smartcrop` (crop around the subject), `letterbox` (black bars). | Preference. |
| `music` | `null` | Path to a music track (relative to the project folder or absolute). See `music/README.md` for licences. | Montages with music. |
| `trip_timezone` | `null` | IANA time zone (e.g. `Asia/Kolkata`) for photos whose EXIF has no offset. | Cameras without offset tags; files from several countries. |
| `seed` | `0` | Recorded in plans for reproducibility (planning is deterministic). | Rarely. |

## `quality`: the keep/reject filter (Phase 2)

Measured on low-res proxies; sharpness numbers refer to those proxies (1024 px photos, 960 px video).
Tune against your own labels with `ssshots eval quality --sweep`.

| Key | Default | What it does | When to change |
|---|---|---|---|
| `min_photo_px` | `1000000` | Photos with fewer pixels are rejected (`low_resolution`). | Old/low-res cameras. |
| `photo_sharpness_min` | `60.0` | Minimum 90th-percentile tile sharpness: below is `blurry`. Measuring the *sharpest* tiles keeps shallow-depth-of-field shots. | Labels disagree on blur. |
| `photo_clip_max` | `0.35` | Max fraction of near-white / near-black pixels before `overexposed` / `underexposed`. | High-key or night photography. |
| `dup_phash_max_distance` | `6` | Perceptual-hash distance under which two photos taken close in time count as a burst; the sharpest is kept. | Real bursts slip through (first sample set: one burst at distance 12). |
| `dup_phash_strict_distance` | `3` | Same, for photos whose capture time is unreliable. | Rarely. |
| `dup_max_seconds` | `10.0` | Max time between burst photos. | Slow bursts. |
| `jitter_max` | `0.008` | Max camera shake (residual motion, fraction of the frame diagonal) before `too_shaky`. Intentional pans are not counted. | Labels say shaky clips are kept or fine clips rejected. |
| `jitter_sigma_s` | `0.5` | Smoothing that separates intended camera motion from shake. Larger treats slower wobble as shake too. | Rarely. |
| `min_tracking` | `0.5` | Share of a window's frames the camera-motion tracker must follow. Below it (fog, water, open sky) steadiness is unknown, so the window scores neutral (0.5) instead of "perfectly steady", and is marked `low_tracking`. | Rarely. |
| `sharpness_rel_min` | `0.45` | A video window blurrier than this fraction of its clip's median is `blurry` (catches focus hunting, motion blur). | Labels. |
| `video_sharpness_min` | `25.0` | Absolute sharpness floor for video (catches clips that are blurry throughout). | Labels. |
| `dark_luma_max` | `22.0` | Frames darker than this (0–255) count as dark. | Night footage. |
| `edge_density_min` | `0.004` | Frames with fewer edges count as featureless (pocket, lens cap). | Rarely. |
| `pocket_min_s` | `1.0` | Dark/featureless runs at least this long are `pocket`. | Rarely. |
| `shot_cut_threshold` | `0.4` | Colour-histogram change that counts as a scene cut inside one file (shake-proof). | Edited clips with soft cuts. |
| `cut_max_camera_speed` | `0.3` | A colour change only counts as a cut if the camera was nearly still on both sides (below this many frame diagonals per second). Fast pans onto different content (sky, ground) are not cuts. | Edited clips with cuts during motion. |
| `min_shot_s` | `0.5` | Minimum shot length between detected cuts. | Rarely. |
| `trim_min_s` | `0.3` | Always trim at least this much from each clip end (the record-button press). | Rarely. |
| `trim_max_s` | `1.2` | Trim at most this much while waiting for the camera to settle. | Rarely. |
| `trim_settle_s` | `0.4` | How long shake must stay low to count as settled. | Rarely. |
| `window_min_s` | `1.5` | Shortest usable video window (and shortest montage shot). | Faster cutting. |
| `window_max_s` | `5.0` | Longest candidate window. | Longer shots. |
| `window_step_s` | `0.5` | Spacing of candidate windows. | Rarely. |

## `tour`: Zoom & Pan Detail Tour (Phase 3)

| Key | Default | What it does | When to change |
|---|---|---|---|
| `n_details` | `3` | Details visited per photo (2–5). | Longer or shorter tours. |
| `max_photos` | `1` | Photos per tour when `--photo` isn't given; joined with crossfades. | Multi-photo tours. |
| `use_florence` | `true` | Use Florence-2 object detection for extra candidates (people, buildings…). | Off: faster, CPU-light tours. |
| `weights` | `{detail: 0.35, interest: 0.35, aesthetic: 0.2, saliency: 0.1}` | Mix of the four detail scores (each z-scored within the photo): fine texture, CLIP "interesting subject", LAION aesthetics, visual saliency. | Favour texture vs. subjects. |
| `detector_bonus` | `0.4` | Bonus for boxes around a detected object. | Detector picks feel too weak/strong. |
| `subject_bonus` | `1.0` | Larger bonus for people and animals (often the point of the photo). | Tours ignore or over-focus on people. |
| `subject_labels` | people/animal labels | Florence-2 labels that count as living subjects. | Add labels your photos produce. |
| `min_native_ratio` | `0.8` | Sharpness budget: each detail keeps at least 0.8 source pixels per output pixel after the effective-resolution factor. A 12 MP photo allows ~2.6× zoom at 1080p; 33 MP about 4×. | Lower (0.7) for more zoom at slight softness. |
| `effective_retention` | `0.8` | How the effective-resolution factor *k* is measured: the largest down/up-scale that keeps this share of the crop's detail. Soft or over-processed photos get k > 1 (less zoom). | Rarely. |
| `min_zoom` | `1.4` | A detail must be at least this much tighter than the full view, or it isn't a detail. | Rarely. |
| `max_iou` | `0.25` | Max overlap between details (intersection over union). | Allow closer details. |
| `max_overlap_small` | `0.4` | Max overlap measured against the smaller box, so one detail can't sit inside another. | Rarely. |
| `min_center_dist` | `0.12` | Minimum distance between detail centres (fraction of the diagonal). | Rarely. |
| `dwell_s` | `2.5` | Time on each detail. | Pacing. |
| `drift` | `0.06` | Slow push-in while dwelling (fraction of view width). | Stiller or livelier dwells. |
| `reveal_s` | `3.5` | Minimum length of the final pull-back to the whole photo. | Pacing. |
| `end_hold_s` | `1.2` | Hold on the whole photo at the end. | Pacing. |
| `establishing_s` | `0.0` | If > 0, open on the whole photo first for this long. | "Whole, then details" storytelling. |
| `move_rate` | `0.45` | Base speed of moves between details, before the limits below. | Pacing. |
| `max_pan_speed` | `0.15` | On-screen pan limit in view widths per second. Low values prevent judder on fine detail; moves between distant details can take 10–20 s at 0.15. | **Main pacing knob**: 0.25 is noticeably brisker. |
| `max_zoom_rate` | `0.5` | Zoom-speed limit (0.5 ≈ 1.65× per second). | Pacing. |
| `rho` | `1.2` | How far moves between distant details zoom out on the way (van Wijk–Nuij path; 1.42 is the paper's value). | Flatter (lower) or swoopier (higher) moves. |
| `reveal_mode` | `auto` | Final full view: `crop` (fill the frame, cropping the photo), `blurfill` (whole photo over a blurred background), `auto` (blurfill when a crop would hide too much, e.g. portrait photo in 16:9). | Preference. |
| `auto_crop_min_area` | `0.75` | In `auto`, crop only if the crop keeps this share of the photo. | Rarely. |
| `crossfade_s` | `0.8` | Dissolve between photos in a multi-photo tour. | Preference. |

## `montage`: Smart Mixed Montage (Phase 4)

| Key | Default | What it does | When to change |
|---|---|---|---|
| `max_photo_ratio` | `0.35` | Max share of shots that are photos while clips are available. With no clips (photo-only folders) this rule relaxes. | More or fewer photos. |
| `photo_duration_s` | `3.0` | Photo shot length at `medium` pacing (scaled by pacing and a varying rhythm). | Pacing. |
| `photo_drift` | `0.04` | Ken Burns zoom on photos (fraction of the view), toward the salient area; alternates in/out. | Stiller or livelier photos. |
| `mmr_lambda` | `0.7` | Quality vs. variety: 1.0 = best shots regardless of repetition; lower = more varied. | Repetitive or uneven selections. |
| `moment_gap_min` | `20` | Minutes between shots that start a new "moment" (each moment gets fair screen time; dissolves between moments). | Dense or sparse trips. |
| `moment_gps_m` | `500` | Metres between shots that start a new moment (when GPS exists). | Rarely. |
| `max_windows_per_clip` | `2` | Max pieces taken from one clip (at least 3 s apart). | Long clips. |
| `near_duplicate` | `0.95` | CLIP similarity at which two shots count as the same picture (only the better one is used). | Repeats slip through (lower) or distinct shots are dropped (higher). |
| `crossfade_s` | `0.4` | Dissolve length at moment changes; cuts inside a moment. | Preference. |

## `audio`: montage sound (Phase 5)

Levels in dB are relative; the final mix is normalised to `target_lufs` either way.

| Key | Default | What it does | When to change |
|---|---|---|---|
| `target_lufs` | `-14.0` | Integrated loudness of the final mix (EBU R128). −14 suits YouTube/Instagram; −16 for podcasts and Apple. | Platform. |
| `true_peak_db` | `-1.0` | Peak ceiling (a limiter enforces it). | Rarely. |
| `loudness_range` | `11.0` | Loudness-range target for normalisation. | Rarely. |
| `min_fade_ms` | `30` | Every sound piece fades in/out at least this long, so no cut clicks. | Never below ~10. |
| `jl_cut_s` | `0.5` | Within a moment, sound leads into the next shot (J-cut) or carries over the cut (L-cut), alternating. | Smoother (longer) or tighter joins. |
| `beat_snap_s` | `0.25` | Max shift of a clip cut to land on a beat. | More (looser shots) or less beat sync. |
| `photo_beat_snap_s` | `0.6` | Same for photo cuts (photos can stretch freely). | Rarely. |
| `photo_downbeat_snap_s` | `1.3` | How far a photo may stretch so a new moment starts on the bar. | Rarely. |
| `music_gain_mixed_db` | `-8.0` | Music level under clip sound in `mixed` mode (full level over photos). | Music too loud/soft against clips. |
| `duck_speech_db` | `-10.0` | Extra music dip while someone speaks. | Speech hard to hear. |
| `duck_ambience_db` | `-6.0` | Extra dip under interesting ambient sound (waves, bells, laughter…). | Preference. |
| `ambience_interest_min` | `0.1` | Ambient-sound score above which clip sound counts as "featured". | Rarely. |
| `dull_sync_gain_db` | `-6.0` | Clip sound with nothing interesting in it (wind, rustle) is turned down this much. | Rarely. |
| `duck_attack_ms` | `150` | Music starts dipping this early before the sound it makes room for. | Rarely. |
| `duck_release_ms` | `400` | Music recovers over this long afterwards. | Rarely. |
| `music_fade_in_s` | `0.5` | Music fade-in. | Preference. |
| `music_fade_out_s` | `2.5` | Music fade-out at the end. | Preference. |
| `speech_guard_s` | `0.1` | A cut must be at least this far outside any speech. | Rarely. |
| `speech_shift_s` | `0.4` | How far a clip may slide within its usable window to avoid cutting speech. | Rarely. |
