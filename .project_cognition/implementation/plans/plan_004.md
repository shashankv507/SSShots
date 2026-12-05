---
id: PLAN_004
created: 2026-12-05
status: ACTIVE
based_on: problem_statement v4
supersedes: none (runs alongside PLAN_003, whose R5/R6 stay open)
---
# Plan 004: Instagram posts from SSShots

## Status (2026-12-05)
| Phase | State |
|---|---|
| I0 Decisions | **Done** (2026-12-05): Creator account; exact place only on request; music both ways, chosen per post |
| I1 Post kit | **Built** (2026-12-05): gate K met in tests (6) and a phone-size browser run (open from Videos, place, 5-tag cap, autosaved draft restored after reload, Get video ready then Share with the 91 MB file and the caption on the clipboard, 9:16 version queues plan+render). Confirmed on the user's S25 Ultra (2026-12-05): Share to Instagram works |
| I3 Place: folder suggestions, exact place on request | **Built** (2026-12-05, moved before I2 at the user's request): gate L met in tests (3 new: suggestions, parsing/cache with the network mocked, endpoint incl. 502) and a phone-size run (folder pick, Find exact place intercepted, pick, reload). Live check on a public landmark: Photon found Vijaya Vitthala Temple at 24 m, Stone Chariot at 51 m |
| I2 AI caption, hashtags, carousel | **Built** (2026-12-05): gate C met in tests (6 new: answer checks, job saves its answer, montage clip frames, carousel geometry and endpoint) and a phone-size run (options, Use this keeps the 📍 line, AI tags as suggestions, 6 slides 1080x1350 with one soft mark, untick, share 5 photos, all kept after reload). Real run on the 3050 Ti: three grounded captions, no place named, 9 s after a 35 s load |
| I4 Music: trending-ready and vibe match | **Built** (2026-12-05): gate M met in tests (2 new: licences/pace/score; versions endpoint: unlicensed refused, music version at -14 LUFS ±1.5, silent copy, draft keeps the choice, names checked) and a phone-size run (suggest, unlicensed refused, bake in, share the music version with the credit in the caption, kept after reload). Tours synced to the beat (`social/sync.py`, job `post_sync`): the camera arrives at and leaves every detail on a beat; end-to-end test `tests/test_e2e_post.py` (one photo -> 9:16 tour -> track picked for the pace -> synced -> video with music at -14 LUFS). Added at the user's request: finding and downloading music (incompetech catalogue, Jamendo via Openverse; CC BY/CC0 only; licence rows written automatically), 2 more tests and a phone-size run with real searches |
| I5 Publish from SSShots (Meta API) | **Deferred** (user, 2026-12-05): posting goes through the phone's Share button; revisit later |

## Objective
Problem statement v4: a finished video (or a tour's frames as photos) becomes an Instagram post with the least
hassle (right format, cover, place, caption, 3-5 hashtags, music), posted straight from SSShots when the API allows,
otherwise through a kit on the phone that leaves only a few taps in Instagram.

## What Changed
The user wants to publish what SSShots makes. PLAN_003 (phone control) is mostly built: the phone signs in over
Tailscale, edits, queues jobs, uploads and plays videos. R5 (light media, downloads) and R6 (laptop operation) are
not started; the share kit needs downloads to the phone, so that part of R5 moves here (I1). PLAN_003 stays open.

## Facts this plan rests on (checked 2026-12-05; `.claude/skills/instagram-post/reference.md`)
- Meta's API publishes for professional accounts only (the user switched to Creator). Own account: Standard Access,
  no App Review. Instagram Login (`graph.instagram.com`) needs media at a **public URL**; Facebook Login (account
  linked to a Facebook Page) allows a resumable upload of local video bytes. 100 API posts per 24 h.
- Reels: 9:16 1080x1920, H.264/AAC, 3 s-15 min, API max 300 MB. Feed: 4:5 1080x1350. Carousel: up to 20 items,
  all cropped to the first's shape. Caption max 2200 characters; the app now allows 5 hashtags.
- `location_id` = a Facebook Page ID of the place (Pages Search API, extra approval): optional; in the kit the user
  picks the place in Instagram's own location search, with our suggested name.
- No API for Instagram's music library: trending audio is added in the app; vibe-matched music must be licensed and
  baked into the video.
- What exists: exports with size/length (`/api/{slug}/exports`), the tour editor's Video format (9:16, 4:5, ...),
  plan+render jobs through the queue (`/api/jobs/batch`), photo GPS in `assets.json`, the AI director (local VLM),
  montage music with beat detection (`analyzers/music.py`), phone download-before-play (`phoneplay.js`).

## Approach
- **One post per export**: a post draft lives next to the project's outputs (`out/<slug>/instagram/`), never in
  `overrides.yaml`; drafts survive reloads and work from laptop and phone alike.
- **Kit first, API last**: every phase leaves a usable kit; publishing (I5) only adds a button.
- **Local by default**: city from an offline table (GeoNames via `reverse_geocoder`'s data), captions from the
  local director. Online only on request: OpenStreetMap (I3), Instagram (I5).
- **Nothing invented**: places come from GPS or the user; guesses are labelled; captions use only known facts.

## Phases

### I1 Post kit (no Meta account needed)
- Videos page: every export gets **Instagram**, opening the kit (`#/post/<stream>/<id>`).
- Format check against Reels/feed limits (shape, length, size, fps, codec) in plain words. A 16:9 export offers
  **Make a 9:16 version** (queues plan + render of the same photos with `aspect=9:16`; a new export appears).
- **Cover**: pick a moment of the video (slider), see the frame; downloadable as JPEG.
- **Place**: city, region, country from the photo's GPS, offline; editable; "no location" option.
- **Caption and hashtags** (template, no AI yet): the tour's story if the user chose one, the place and month;
  up to 5 hashtags from the place plus photowalk/travel tags, as editable chips (a sixth can't be added).
- **Get it posted**: Copy caption; on the phone **Get video ready** (downloads it, reusing phoneplay's copy) then
  **Share to Instagram** (Web Share with the file; caption already on the clipboard); Download video and cover.
- Drafts saved per export (`out/<slug>/instagram/<stream>_<id>.json`).
- Gate K: tests for the check, place lookup, drafts, cover, 9:16 version jobs; a phone-size browser run: share is
  called with the right file and the caption is on the clipboard (stubbed), drafts survive reload; nothing written
  to `overrides.yaml` or exports.

### I2 AI caption, hashtags, carousel
- Director action `post`: 3 captions by goal (story, place, tip), hook within 125 characters, from the photo, its
  frames' labels, the direction/story, the place and date only; plus 3-5 hashtag suggestions. A queued GPU job.
- Carousel: the tour's frames as 4:5 1080x1350 JPEGs cut from the 6144 px master (plus the whole photo), ordered
  as in the tour; shared as several files.
- Gate C: captions never contain places/dates not given; hashtags <= 5; carousel slides are exact crops.

### I3 Place: folder suggestions, exact place on request
- **No GPS in the photo** (user, 2026-12-05: no AI guessing of places): the kit suggests the places of other photos
  and clips in the same folder that have GPS (offline names), closest in time first; the user picks one or types
  the place. Nothing is filled in by itself.
- **Find exact place** (off until pressed, per photo): Nominatim reverse + Overpass nearby named places (attractions,
  viewpoints, historic, peaks, beaches) within ~300 m of the photo's or the picked position; the user picks one;
  results cached; generic User-Agent; at most 1 request/s; only the position is sent, never the photo.
- Place feeds the caption and hashtags. Gate L: network mocked in tests; nothing sent without the button.

### I4 Music
- **Trending-ready**: a version without music (ambient sound only, or silent) so a track added in Instagram doesn't
  clash; the kit says how long a track it needs.
- **Vibe match**: a music shelf from `music/` (licence per track; Pixabay Music and CC-BY sources), tracks tagged
  by tempo and mood (beat analysis exists; mood from audio tags); 2-3 suggestions per video; tours get music with
  cuts/dwells eased onto beats; CC-BY credit added to the caption.
- Gate M: both versions render; credit present for CC-BY tracks; no track without a licence entry.

### I5 Publish from SSShots
- Setup page: the user's own Meta app (Instagram Login, Creator account), token stored outside Git (remote.json's
  folder), refreshed before its 60 days run out. Connection test shows the account name.
- Publish: container -> wait until FINISHED -> publish, with the caption, cover (`cover_url`/`thumb_offset`),
  `share_to_feed`; the video reaches Meta through a public URL only for the minutes of the upload (Tailscale Funnel
  for that one file, asked each time) or, if the user links a Facebook Page, the resumable upload. Location id
  optional (pasted once per place, remembered). Always a final confirm showing exactly what goes out.
- Gate P: a dry run against a mocked Graph API in tests; one real post on the user's account with their go-ahead.

## Assumptions
- Chrome on the user's Android phone shares video files to Instagram through Web Share (secure context via
  Tailscale Serve). Checked on their phone in I1.
- Most of the user's photos carry GPS (phone photos do; some camera files don't).
- The director (Qwen3-VL on 4 GB) writes usable short captions.

## Risks
- Instagram may change limits (hashtags, lengths) or the API; the reference file records dates and sources.
- Web Share of large files may fail on some phones: fallback is Download + open Instagram.
- Tailscale Funnel briefly exposes one file publicly (I5); mitigated by a one-file path, a random name, and closing
  it right after Meta fetched it; the user chooses each time.
- Music licences: Pixabay tracks are sometimes claimed by Content ID; keep the licence and source per track.

## Out of Scope
- Scraping Instagram, trending-audio lists, follower analytics, scheduling services, paid APIs.
- Posting to other networks (could reuse the kit later).
