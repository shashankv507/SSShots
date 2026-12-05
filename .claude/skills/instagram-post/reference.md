# Instagram reference (checked 2026-12-05; re-check Meta's docs before relying on a limit)

Sources: Meta, "Publish Content using the Instagram Platform"
(https://developers.facebook.com/docs/instagram-platform/content-publishing/), the IG User media reference
(https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/media) and the
platform overview. App-side limits from news coverage (hashtag cap Dec 2025, 20-item carousels Aug 2024).

## Formats

| Post | Size | Notes |
|---|---|---|
| Reel | 1080x1920 (9:16) | MP4/MOV, H.264 or HEVC, AAC, 23-60 fps, 3 s-15 min, API max 300 MB, max 25 Mbps, max 1920 px wide. Over 3 min: not recommended to non-followers. |
| Feed image | 1080x1350 (4:5) best | API: JPEG only, max 8 MB, aspect 4:5 to 1.91:1, width 320-1440, sRGB. |
| Carousel | up to 20 items | Images and videos mixed (not Reels). All crop to the first item's aspect. One caption. |
| Story | 1080x1920 | API video 3-60 s, max 100 MB; no stickers (location, link, poll) through the API. |
| Profile grid | shows a 3:4 crop | Keep subjects centred in covers and first slides. |

Safe zone for text on a Reel: keep clear the top ~14%, bottom ~35% and ~6% at each side (caption, buttons).
Loudness: about -14 LUFS (SSShots `audio.target_lufs` default suits it).

## Caption

- Max 2200 characters; first ~125 shown before "more".
- Hashtags: the app now allows 5 per post (the API reference still says 30; use at most 5). Max 20 @mentions.
- `alt_text` (images only, 1000 chars) through the API.

## API publishing (summary)

- Accounts: Instagram professional (Creator or Business) only. Personal accounts can't publish via the API.
- Logins:
  - Instagram Login: `graph.instagram.com`, permissions `instagram_business_basic` +
    `instagram_business_content_publish`. No Facebook Page needed. Media must be at a public URL.
  - Facebook Login for Business: `graph.facebook.com`, account linked to a Facebook Page, permissions
    `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`. Allows resumable video upload to
    `rupload.facebook.com/ig-api-upload/<version>/<container_id>` from local bytes (no public URL for video).
- Own account only: Standard Access (the user has a role on their own app) - no App Review needed.
- Flow: `POST /<IG_ID>/media` (image_url | video_url + media_type=REELS | children for CAROUSEL, caption,
  location_id, cover_url or thumb_offset, share_to_feed, alt_text, user_tags, collaborators) -> poll the
  container's `status_code` until FINISHED -> `POST /<IG_ID>/media_publish` with `creation_id`.
- Containers expire after 24 h. Publishing limit: 100 posts per rolling 24 h (docs also mention 50/400 in places;
  check `GET /<IG_ID>/content_publishing_limit`).
- `location_id` = the ID of a Facebook Page that has location data; found with the Pages Search API (extra
  permission/feature; may need App Review). Invalid -> `INSTAGRAM_PLATFORM_API__INVALID_LOCATION_ID`.
- Music: no API for Instagram's music library. `audio_name` only renames original audio (once). Bake licensed
  music into the video, or add library music in the app.
- Public URL options for a laptop behind Tailscale: Tailscale Funnel for the one file for the minutes of the
  upload (outward-facing: ask the user), or a storage bucket they own. Never open the whole app to the internet.

## Location lookups

- EXIF GPS -> offline: a bundled GeoNames cities table gives city/region/country (no network).
- Online, only with consent: OpenStreetMap Nominatim reverse geocoding (max 1 request/s, a generic User-Agent
  naming the app, cache results) and Overpass for nearby named places (tourism=attraction|viewpoint|museum,
  historic=*, natural=peak|beach|waterfall) within ~300 m.
- No GPS: offer the places of other photos in the same folder (closest in time first) or let the user type it.
  No AI guessing of places (user's decision, 2026-12-05).
- In the app, the user types the suggested name into Instagram's location search and picks it.
