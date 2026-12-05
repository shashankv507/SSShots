---
name: instagram-post
description: Turn an SSShots export (detail tour / photowalk video, montage, or tour frames as stills) into an Instagram post - a Reel, a feed video, or a carousel - with an accurate place, a caption, 3-5 hashtags, music that is allowed, and the fastest way to get it posted (Meta's API when the account and app allow it, otherwise a phone share-sheet kit). Use when the user wants to post or prepare a post, write a caption or hashtags, tag a location, pick music, or build/change SSShots' Instagram features.
---

# Instagram post from SSShots

The goal: the user picks a photo or an export, and gets everything Instagram needs with the fewest taps.
Read `reference.md` (next to this file) for the exact specs and API facts before building or checking anything.

## What a post needs (and where it comes from)

| Piece | Source in SSShots | Rule |
|---|---|---|
| Video | an Export final (`out/<slug>/<stream>/history/`), rendered at the post's aspect | Reel = 9:16 1080x1920; feed video = 4:5 1080x1350. Set `aspect` before rendering; never crop a 16:9 export afterwards. |
| Stills (carousel) | the tour's frames (`overrides.yaml` -> `tour.<id>.frames[].box`) cut from the 6144 px photo master | JPEG, sRGB, 4:5 (1080x1350) for every slide; the first slide sets the crop for all. |
| Cover | a frame of the video or the best tour frame | Chosen before posting, can't be changed after. Keep the subject centred (grid shows a 3:4 crop). |
| Place | `assets.json` -> `gps` of the chosen photo; else places of other photos in the folder with GPS (closest in time), offered for the user to pick; else the user types it | No AI guessing of places (user's decision). Nothing is filled in without GPS or the user's pick. |
| Caption | the template (story, place, month) or the AI options (`post_words` job: story / detail / question, from the photo and frame names only) | Hook in the first 125 characters, plain voice, no invented facts; the model never writes the place line. Max 2200 characters. |
| Hashtags | the place (city, region, landmark) + the subject + the style (photowalk, travel photography) | 3-5, every one true to the post. Instagram now caps posts at 5. No 30-tag blocks, no #follow4follow. |
| Music | the kit's Music section: a silent copy for a trending track added in Instagram, or a track from `music/` matched to the video's pace and baked in (`social/music.py`), for tours synced so the camera moves on the beats (`social/sync.py`) | Only tracks with a row in `music/README.md`; CC BY credit goes into the caption automatically. The API cannot add Instagram-library music. |

## Rules that must hold

- **Never invent specifics**: a place, a date, a fact about the landmark, a number. Take them from EXIF/GPS, the
  user, or a lookup whose source is shown. If unknown, ask once or leave it out.
- **Location privacy**: sending GPS coordinates to an online service (OpenStreetMap Nominatim/Overpass, Google)
  shares where the user was. Do it only after the user has agreed (a setting, off until they turn it on). Offline
  lookups (a bundled city table) are fine without asking. Never send their email, name or project names along.
- **Home and private places**: a photo taken at or near home gets no location tag unless the user says so.
- **Music licences**: never download or bake in a commercial track. Royalty-free/CC tracks only, with their
  licence text kept in `music/README.md`. A copyrighted track in the video gets the Reel muted or blocked.
- **Posting is outward-facing**: nothing is published without the user pressing Publish (or confirming in chat)
  for that exact post. Show the final caption, place, cover and video first.
- **Secrets**: an Instagram/Meta access token lives outside Git (e.g. the remote.json folder or an env var),
  never in a committed file, a log, a job record, or a screenshot.
- **The user's files**: never overwrite `out/*/overrides.yaml` or existing exports; new outputs go to new files
  (e.g. `out/<slug>/instagram/<date>-<name>/`).

## The two ways to post

1. **Phone share kit (always works, no Meta setup)**: on the phone page, "Share to Instagram" calls the Web Share
   API with the video file (or the carousel JPEGs). Android's share sheet opens Instagram's composer with the
   media; the caption is copied to the clipboard first (Instagram ignores shared text), the user pastes it, picks
   the suggested place in Instagram's location search, optionally adds Instagram music, and posts. Needs HTTPS
   (Tailscale serve gives it) and Chrome on Android; check `navigator.canShare({files})` and fall back to
   Download + Copy caption.
2. **Direct publishing through Meta's Instagram API** (see `reference.md`): only for a professional (Creator or
   Business) account, with a Meta developer app the user owns (Standard Access is enough for their own account).
   The video must be at a public URL (Instagram Login) or uploaded with the resumable flow (Facebook Login with a
   Facebook Page). A location tag needs a Facebook Page ID of the place, which needs the Pages Search API; treat
   it as optional. Library music and Share-to-Feed tweaks beyond the documented parameters stay in the app.

## Workflow (chat or UI)

1. Which media: a Reel of a tour/montage, a feed video, or a carousel of tour frames? Which photo/export?
2. Check the format: right aspect and size, length 3 s-15 min (Reels over 3 min are not recommended to
   non-followers), H.264 + AAC, 30 fps, at most 300 MB for the API. Re-render at the right aspect if needed.
3. Place: read GPS; offline city/region; no GPS -> offer places of other photos in the folder; online landmark
   lookup only when the user presses for it; show the source; the user picks.
4. Caption: 2-3 options by goal (story, place, tip), hook first, then 3-5 hashtags, then a music credit if any.
5. Music: suggest a track from `music/` that fits the pace (or "add a calm acoustic track in Instagram"), and
   say which way it goes in.
6. Cover: suggest the frame; keep subject centred and text out of the top 14% / bottom 35%.
7. Post: share kit on the phone, or the API with the user's explicit go-ahead. Record what was posted (no token)
   in the project's instagram folder.

## Building it in SSShots

Follow the repo's standing rules (tests in two groups, phone checks at 412x891 with writes intercepted, docs/log
updates). Online lookups must be mockable in tests and off by default. Keep the post kit usable without any Meta
account.
