# Using SSShots

All commands run from the project folder with `uv run ssshots <command>`. Every command takes `--help`.

## The workflow

```text
analyze  ──▶  (look at the contact sheet, optionally label + tune)  ──▶  plan  ──▶  preview  ──▶  render
```

```powershell
uv run ssshots analyze samples                                    # 1. index, quality filter, contact sheet
uv run ssshots plan samples --stream detail_tour                  # 2a. a zoom & pan tour of the best photo
uv run ssshots plan samples --stream smart_montage `
    --set target_duration_s=60 --set music=music/carefree_kevin_macleod.mp3   # 2b. a montage with music
uv run ssshots preview samples --stream smart_montage             # 3. fast 540p check
uv run ssshots render samples --stream smart_montage              # 4. full quality + report
```

Everything is cached by file content. Re-running is cheap, and adding files only processes the new ones.
Planning never re-runs AI models whose results are cached, and rendering never re-plans.

## Commands

| Command | What it does | Main options |
|---|---|---|
| `doctor` | Checks FFmpeg (encoders, filters, HDR conversion), ExifTool, GPU/CUDA, Python packages, disk. Saves `.cache/capabilities.json`, which picks the video encoder (NVENC if the driver allows, else libx264). | `--project-dir` |
| `scan <folder>` | Finds and identifies media (no analysis). Usually you run `analyze` instead. | `--project-dir` |
| `analyze <folder>` | Scan → metadata → preview copies → quality measurements → keep/reject verdicts → media index → contact sheet. | `--style`, `--set`, `--no-report` |
| `report <folder>` | Rebuilds the contact sheet from the current index. | |
| `eval init <folder>` | Writes `<folder>/labels.yaml` pre-filled with current verdicts (keeps existing labels). | `--labels` |
| `eval quality <folder>` | Agreement between verdicts and your labels; lists disagreements; `--sweep` tries a range of a threshold. | `--labels`, `--sweep key=lo:hi:step`, `--target`, `--style`, `--set` |
| `plan <folder>` | Builds `edit_plan.json` for a stream. Runs (and caches) the AI models it needs. | `--stream detail_tour\|smart_montage`, `--photo` (tours), `--style`, `--set` |
| `preview <folder>` | Renders the current plan at 540p. | `--stream` |
| `render <folder>` | Renders the current plan at full resolution and writes the render report. | `--stream`, `--quality` (CRF/CQ, lower = better, default 18) |
| `schema` | Exports JSON Schemas of the media index and edit plan to `docs/schema/`. | `--out-dir` |
| `docs` | Regenerates `docs/CONFIGURATION.md` from the settings model and their descriptions (`src/ssshots/core/config_meta.py`). | `--out` |
| `ui` | Starts the local web UI (see [The UI](#the-ui)) and opens the browser. | `--input <folder>` (repeatable), `--port` (default 8765; the next free port is used if busy), `--no-browser`, `--remote` (phone access, see [REMOTE.md](REMOTE.md)), `--remote-port` (default `--port` + 1) |
| `remote status` | Phone access: what it's set to, and which phones are signed in. | |
| `remote pair` | A new pairing code, as a QR code to scan with the phone ([REMOTE.md](REMOTE.md)). | |
| `remote reset` | Signs every phone out and cancels the pairing code (a lost phone). | |
| `remote host <name>` | Sets the laptop's Tailscale name (normally found automatically). | |
| `remote folders [<folder>...]` | The photo folders a phone may add as projects (none: existing projects only). | |

Global option on most commands: `--project-dir` (where `.cache/` and `out/` live; default: current folder).
Settings: `--style my_style.yaml` and `--set key=value`; see [CONFIGURATION.md](CONFIGURATION.md).

## The UI

```powershell
uv run ssshots ui                      # http://127.0.0.1:8765 (localhost only); Ctrl+C to stop
uv run ssshots ui --input D:\Trips\Goa  # also show a folder that hasn't been analysed yet
uv run ssshots ui --remote             # also let your paired phone in, through Tailscale
```

**From your phone:** with `--remote`, Tailscale and a one-time pairing (**⚙ → Phone access**), your phone opens the same
pages from anywhere while the laptop does the work. Setup and safety: [REMOTE.md](REMOTE.md). Requests that change
something are accepted only from SSShots' own page, and only at its own addresses (`127.0.0.1`, `localhost`, and the
laptop's Tailscale name with phone access on).

**On a phone** (any screen up to 640 px wide) the pages take one column: the project and **＋** (send from the phone,
below) at the top, **Videos · Library · Jobs · More** along the bottom. In the editors the photo or video comes first, then the
frames (or shots), then the details. In the detail tour editor:
- the photo area takes the video's shape; one finger moves the photo, two fingers zoom;
- **＋ Draw frame**, then draw with one finger (a second finger stops drawing, so you can zoom instead);
- tap a frame (on the photo or in the strip) to select it: drag it with one finger, or its corners (large handles) to
  resize; a bar under the photo has **← →** (earlier, later), **Make sharp**, **Take out**, **Delete** and **Done**;
- in the montage editor, **← Earlier** and **Later →** in a shot's details reorder it (dragging works with a mouse).
Add the page to the phone's home screen to open it like an app (no offline use).

**Videos on the phone** are downloaded completely before they play (**▶ Play** shows the progress), so they play
smoothly even on mobile data, where Tailscale often relays the connection and streaming would stall. A video already
downloaded plays at once while it's unchanged on the laptop. On the laptop, videos stream as before.

**Photos and videos from the phone:** **＋ From phone** (top bar, or the Library) opens the phone's picker; choose
several at once and send them **into a new project** (a folder per project under *Pictures/SSShots from phone* on the
laptop, changeable under **Phone access → Settings**) or **into the open project** (a laptop project gets a
`From phone` folder inside its own folder; the files already there aren't touched). Files go in 8 MB pieces, one file
at a time, with progress; a dropped connection carries on by itself, and if you leave the page, choosing the same files
again continues where it stopped. The screen stays on while sending (Android pauses a page in the background). On
mobile data the page asks first above a size you set (500 MB to start with). The laptop checks each file before keeping
it (a real photo or video, enough free space, at most 20 GB a file, 10 GB always left free), never overwrites (a name
already taken gets ` (2)`), and stores a file it already has only once. RAW (`.dng`) isn't accepted: send the JPEG or
HEIC. When the batch ends, *Check photos & clips* is queued for the new files, and the page says if any arrived
without the camera's date (they're placed by the file's date, which is kept from the phone) or without a location.

**Kept on the laptop, the same on every device:** each photo's suggestions, the AI's versions, the detail tour's
photos, the chosen direction, and which queued AI ideas were already added (`out/<folder>/ui_state/`). What this
browser kept before is copied there the first time. Display choices (the format shown, open tabs, viewfinder, sort,
zoom, model) stay per device.

It's an optional layer: the pipeline stays fully automatic and the CLI keeps working. UI jobs run the same code as
the CLI and write the same plans, renders and run records. Your choices go to `overrides.yaml` and `labels.yaml` (keeping
your comments), settings profiles to `config/styles/` and directions to `config/directions/`. Your photos and clips are
only read. After updating SSShots, restart it and reload the page. If a file changed somewhere else, it never silently overwrites your hand edits for the same photo.

The UI opens on **Videos**: *In progress* has a card for the montage and the detail tour you're working on, each saying
whether it's up to date; *Exports* below lists every finished video. **Edit** opens the video's editor; **Library** holds the photos and clips. Tools for tuning and
checking the pipeline are under **⚙ Settings & diagnostics**. Each screen has one highlighted (blue) button: the
usual next step.

Both editors share one layout:
- **Header:** the way back to Videos, what the video is, and its status. **▶ Update preview** and **Export final**
  are on the right.
- **Middle:** the photo or the video.
- **Right:** details of whatever you selected.
- **Bottom:** the sequence (the tour's frames, or the montage's timeline).

**Status** on cards and in editor headers:
- **Your latest changes aren't in the video yet:** you edited something this video uses.
- **Not previewed since the last change.**
- **Preview up to date · not exported yet.**
- **Exported · up to date.**

Edits only count for the videos they affect. For example, tour frames don't mark the montage as changed, but
excluding a file marks both.

| Screen | What it shows / does |
|---|---|
| **Videos** (home) | **Exports:** every finished video; see [Exports](#exports). **In progress:** a card for the montage and one for the detail tour: player, length, status, **Edit**, the next step (**▶ Update preview** or **Export final**; both keep the settings the video was made with), **Compare versions**, and for the tour **Change photos**. A video not made yet offers **Make a montage** / **Choose photos…**. |
| **Library** | Every photo and clip with its verdict and reasons. Filter by Kept, Rejected, Photos, Clips, a reason, or name; sort by capture time. With no files checked yet, it offers **Check photos & clips** (the analysis). **Make a montage** plans one (with the first track in `music/`) and opens it; **Make a detail tour…** lets you click photos in the order to visit them, then opens the tour editor; with photos ticked, **Ask the AI for frames** queues the AI director for each of them (with your current direction and model), and the ideas wait in each photo's suggestions the next time you open it, on any device. Click a file for the inspector: preview, quality curves against the limits, sound, metadata, every decision about it, and your choices: **Always include**, **Exclude**, and **Your verdict** (a label for tuning). |
| **Detail tour editor** | Frame the details of a photo by hand, with AI help; see [Detail Tour](#detail-tour). |
| **Montage editor** | The montage as picture, clip-sound and music lanes under its video: always include, exclude, reorder. See [Montage timeline](#montage-timeline). |
| ⚙ **Settings** | Every setting by pipeline section, with live effect and profiles; see [Settings](#settings). |
| ⚙ **Activity log** | Every run from the CLI or the UI: per-stage timings, files recomputed vs. cached, GPU models with peak memory, settings, log and errors. Buttons run any single step (check, plan, preview, render, evaluate labels) with extra `key=value` settings. |
| ⚙ **Decision log** | Every keep/reject/select/skip decision from `logs/*.jsonl`, filterable by stage and verdict, searchable by file, reason or metric. |
| ⚙ **Compare videos** | Two renders side by side; see [Montage timeline](#montage-timeline). |
| ⚙ **Files & render reports** | Every output file of the videos in progress, and the render reports. |
| ⚙ **System check** | Machine checks (`doctor`) on demand, the encoder in use, and all known folders. |
| **Status** (top right) | What's running ("Making preview…"); click for the queue and live logs, updated live. Jobs run one at a time (one model on the GPU), in the order queued, and keep running with the page closed. **Cancel** a waiting or running job (a running one stops at its next step; nothing it made replaces your videos or edits); **Retry** a failed, cancelled or interrupted one. The queue survives restarting SSShots: waiting jobs carry on, and a job that was running is marked *interrupted*. A queued plan uses your edits as they were when you queued it, and a queued preview or export the plan as it was then (or the plan from a planning job queued just before it). |

### Montage timeline

Open it with **Edit** on the montage card. The plan is laid out under the latest video:

- **Lanes:**
  - **Picture:** one block per shot, coloured by moment; a white fade marks a dissolve, ≋ marks stabilisation.
  - **Clip sound:** 🗣 speech, ♪ live sound, ~ sound kept quietly under the music, with J/L-cuts.
  - **Music:** the music's volume curve, which dips under speech.
  - **Ruler:** music beats are marked on the ruler.
- **Navigation:** the red playhead follows the video. Click a shot to jump there and see why it was chosen, with
  its scores. Click an empty lane to seek.
- **Editing** (in the panel on the right, after clicking a shot):
  - **Always include:** for a clip, this part of the clip.
  - **Exclude file:** never use it in any video.
  - **Drag a shot** onto another to reorder. This writes `order:` in `overrides.yaml`: the files you moved take
    each other's places and everything else stays in time order. **Reset order** goes back to chronological order.
- **▶ Update preview** keeps the settings the montage was made with (music, length, profile; shown under
  **Made with**), so only your edits change. **Export final** does the same at full quality.
- **Compare versions:** all exports and the previous 3 previews are in `out/<input>/<stream>/history/`, each with
  the plan that made it.
  - Pick any two and play them in sync, with one seek bar and sound from either side.
  - The comparison lists the shots only in A, only in B, and those that moved.
  - Renders made before this feature have no plan snapshot, so they can be watched but not diffed shot by shot.

### Exports

Every **Export final** is kept as its own video on the *Videos* page until you delete it, so one trip can have many detail
tours (of one or several photos) and many montages.

- **Download** saves a copy, **Report** opens the render report.
- **Delete** removes the video file for good (not to the Recycle Bin); your photos and frames stay.
- **Edit these photos** (tours) reopens the photos with their frames **as they are now**, which may differ from the export.
  An old montage can't be reopened for editing.
- Only one tour and one montage are in progress at a time: choosing other photos replaces the tour in progress, but not
  its exports or the frames saved with each photo.
- An export that failed or is still running isn't listed. The newest export of each kind is stored twice (as
  `final.mp4` and in `history/`).

### Instagram posts

**Instagram** on an export opens its post kit. Nothing is posted from SSShots yet: the kit gets everything ready so
posting takes a few taps in Instagram.

- **Format** checks the video against Instagram's limits (shape, length 3 s-15 min, size, frame rate). Instagram posts
  videos as Reels, so a 16:9 video shows small with wide bars: **Make a 9:16 version** plans and exports the same
  photos (or montage) again in 9:16, and opens the new export's kit. For a tour, **Fit frames for 9:16 first** opens
  the editor in 9:16 so you can reshape the frames before exporting.
- **Cover**: slide to the moment you want, then **Save cover** (in Instagram: *Edit cover → Add from camera roll*).
- **Place**: from the photo's GPS, looked up on the laptop (nothing is sent anywhere): the nearest town, region and
  country ("near ..." when the nearest named place is over 2 km away). No GPS in the photo (a camera without GPS):
  the places of other photos and clips in the same folder that have GPS are offered, closest in time first (with how
  far apart they were taken); tap one if it fits, or type the place. Nothing is filled in by guessing.
  **Find exact place** (once a position is known, from the photo or a place you picked) asks OpenStreetMap for named
  places within 300 m (temples, sights, viewpoints, parks, beaches...): only the position is sent, never the photo,
  and only when you press it. Tap one to use it. In Instagram, tap *Add location* and pick the same place.
  Tip for Sony cameras: turn on *Location Information Link* in Sony's Creators' App, and new photos get the phone's
  position.
- **Caption**: starts with the tour's story (if you chose one), the place and the month. The first line is what people
  see before "more" (about 125 characters). **✨ Suggest captions** asks the AI director (on the laptop, about a minute,
  a job in the queue) for three options: a story, a detail to look for, a question. It sees the photo (a montage: up
  to six photos or clip frames) and the frames' names, and is told not to name places, dates or numbers; options that
  still contain numbers it wasn't given are dropped. **Use this** puts one in the caption and keeps your 📍 line. Its
  hashtag ideas join the suggestions (you pick them). The options are kept with the draft.
- **Hashtags**: up to 5 (Instagram's limit): the place first, then #photowalk and #travelphotography. Tap a suggestion
  to add it, × to remove one, or type your own.
- **Copy caption** copies the caption with the hashtags. On the phone, **Get video ready** downloads the video, then
  **Share to Instagram** opens Android's share sheet (choose Instagram, then *Reel*): the caption is already copied,
  so paste it. **Download video** works everywhere.
- **Carousel** (tours): **Make carousel photos** cuts every stop of the tour, in the video's order, as a 4:5 photo
  (1080×1350, from the full-resolution photo), then the whole photo on a blurred background, up to 20. "! soft" marks
  a slide that had to be enlarged. Untick the ones you don't want; on the phone **Get photos ready** then **Share
  photos to Instagram** shares them together (the caption is copied first); ⬇ saves one photo.
- **Music**, chosen per post (**Video to post** picks which version Post it shares and downloads):
  - *A trending track, in Instagram* (best for views): **Make a silent copy** (a video with its own sound; a tour has
    none), then in Instagram tap the music note and pick a track marked ↗. Instagram can also turn a video's own
    sound down. No program can see Instagram's trending list, so the pick is yours.
  - **✨ Pick a track and sync it** (tours): takes the best licensed track for the video's pace and re-times the tour so
    the camera arrives at and leaves every detail on a beat (each moment moves at most half a beat; the moves keep
    their shape), then renders it with the track at -14 LUFS (about a minute, a job). **Sync to this** on a track
    does the same with that track. The result is a new version of the video, not a new export.
  - *A track that fits, from your music*: **Suggest tracks** rates the tracks in `music/` against the video's pace
    (how often it changes view against each track's tempo and busyness); listen with ▶, then **Use this** bakes it in
    (seconds: the video isn't re-encoded; the track starts on its first downbeat, fades, at -14 LUFS like Instagram).
    A video's own sound stays under the music. Only tracks with a row in `music/README.md` can be used, and when the
    licence asks for a credit (CC BY), it's added to the copied caption.
  - **Find more music…** searches Kevin MacLeod's catalogue (incompetech: tempo and feel per track) or Jamendo, with
    your words or, left empty, the video's pace; listen, then **Add to my music** downloads it into `music/` and
    writes its licence row in `music/README.md` for you. Only tracks free to use in videos are offered: CC BY (credit
    in the caption) or CC0; non-commercial (NC), no-derivatives (ND) and share-alike (SA) tracks are left out. Only
    the words you type are sent. Some artists register their tracks for copyright matching, so Instagram may still
    flag one: pick another if it does.
  - You can also add tracks yourself: put the file in `music/` and add its row (file, title, source, licence,
    required credit) to `music/README.md`.

The draft (caption, hashtags, place, cover moment) is saved on the laptop in `out/<folder>-<hash>/instagram/`, so the
phone and the laptop see the same one. Your edits (`overrides.yaml`) and exports are never changed by it.

### Settings

Every setting, grouped as **Quality filter, Detail Tour, Smart Montage, Montage sound, Output & general**.

- **Controls:** each setting has the right control (slider with a number box, list, checkbox or text), its default,
  a description, a "when to change" hint and a **reset** button.
- **Cost badge** on every setting:
  - **⚡ instant:** re-scores keep/reject from cached measurements.
  - **🔁 re-plan:** needs a new plan.
  - **🧠 re-analysis:** recomputes some cached analysis once.
- **Live effect** (Quality filter): as you change a threshold, the panel shows within a fraction of a second:
  - how many files are kept (photos and videos);
  - agreement with your `labels.yaml`;
  - exactly which files would change verdict, each linked to the Library inspector.

  Nothing is written until you apply.
- **Sweep:** pick a threshold and press **Sweep**. The chart shows the share of files kept, and agreement with your
  labels, across its range; click a point to use that value.
- **Profiles:** **Save as…** stores the settings that differ from the defaults as `config/styles/<name>.yaml`.
  Choosing a profile makes every job (Library, Detail Tour, Montage, Activity log) use it, and the same file works from the CLI:
  `uv run ssshots plan samples --style config/styles/<name>.yaml`.
- **Apply:** **Re-score with these settings** runs Analyze (fast: measurements are cached); **Plan tour** and
  **Plan montage** plan with the settings shown.

Other conveniences:
- **＋ Add folder:** **Browse with Windows…** opens the usual Windows folder window (on the computer running SSShots), or
  paste a path, or use the shortcuts (Pictures, Videos, Desktop, drives, …). Folders show how many photos and clips are in
  them, subfolders included, since all of those are added.
- **Activity log** has a music dropdown (tracks in `music/`).
- **Library** sorts by capture time, which follows the trip.
- Clicking a chart in the inspector jumps the video preview to that moment.

### Detail Tour

Open it with **Edit** on the detail tour card, **Make a detail tour** on a photo in the Library inspector, or by
selecting several photos in the Library (**Make a detail tour…**, or **Change photos** on the card).

The panel on the right has three tabs:
- **Choose** (what should the video show?): the AI director's *Direction*, then *Make versions*, *Find something* and *Suggest frames*, one open at a
  time. The AI model is at the bottom.
- **Frame:** the selected frame, and the shape of new frames. Selecting or drawing a frame opens it.
- **Video** (how does it move?): what the camera sees, pace, reveal, order and the tour's photos. Playing opens it.

- **Frames in play order** run along the bottom like slides: each shows what the camera sees there, its number and
  a sharpness dot (● sharp, ⚠ soft). Click one to edit it on the right (name, seconds, sharpness fix, earlier /
  later, delete); drag to reorder. The last card draws a new frame.

- **Everything saves automatically** to the photo's `tour:` entry in `overrides.yaml`; the top right shows
  *Saving…* / *✓ Saved*. **↶ Undo** (or **Ctrl+Z**) steps back through your edits. If the photo's frames were also
  changed somewhere else (a hand edit, another tab), a message asks which version to keep; changes to other photos
  in the file never interrupt you.
- **Video format** (top left of the photo): 16:9 YouTube/landscape, 9:16 Reels/Shorts/TikTok, 1:1 Instagram square,
  4:5 Instagram portrait, 4:3, 3:2 or 21:9. The resolution is the short side, e.g. 1080p 4:5 is 1080×1350. The
  `aspect` setting does the same for the command line and the montage.
- **Viewfinder** (on by default): the video's frame, centred on the photo, with everything outside it darkened. Zoom
  and pan until it shows what you want, then **＋ Frame from view** (or **V**) makes exactly that a frame.
  Clicking a frame in the strip, or **Zoom to it**, fits that frame into the viewfinder.
- **Zoom and pan** with the mouse wheel and drag, as in a map (the photo streams in tiles cut from the same master
  the renderer uses). **Whole photo** shows all of it (inside the viewfinder, when that's on).
- **Selecting frames:** only the selected frame is drawn bold, with resize handles, on top of the others. The
  others are faint outlines; click a frame's number tag on the photo, or its card in the strip, to select it.
- **Draw a frame:** **＋ Draw frame** (or **F**), then drag. Frames can have **any shape**: the camera frames each
  one with the smallest video-shaped view that shows it whole. Tick **Draw new frames in the video's shape** for
  video-shaped frames instead. Drag a frame to move it, drag a corner to resize, **Delete** removes the selected one.
- **＋ Frame from view** with the viewfinder off uses everything you see. With *Draw new frames in the video's shape* on,
  it becomes the largest video-shaped frame inside the view.
- **Around a frame that doesn't match the video's shape** (*Frame* tab):
  - **Photo** (default): the rest of the photo around it. Only if the view runs past the photo's edges (e.g. a
    full-height tower in a landscape video) is that part filled with a blur of the photo.
  - **Blur:** everything outside the frame is blurred and dimmed while the camera rests there. It fades in on
    arrival and out before moving on.
  - **Colour:** the same, filled with a colour you pick. It's also used past the photo's edges, unless *At the end, show*
    says otherwise, and it's the same colour as the ending's.

  The strip thumbnails and *What the camera sees* show the result.
- **The whole photo as a frame:** **Whole photo** fits all of it in the viewfinder; **＋ Frame from view** then makes a frame
  of it, padded in the video. A frame keeps everything of the photo that's in the viewfinder.
- **Sharpness** on every frame: **Sharp · 2.2× zoom**, or **⚠ Will look soft at 7.8× zoom**. For a soft frame, choose
  **Widen until sharp** (same centre, zoomed out just enough) or **Keep anyway**. Soft frames are never dropped
  silently: the plan and render report mark them.
- **Pace** (*Video* tab), shown with the resulting video length:
  - **Camera speed** (0.25×–8×): how fast the camera travels between frames; faster means a shorter video.
  - **Seconds at each frame:** how long it rests on each one. A frame can set its own under *Seconds here*. At 0 the camera
    flows through without stopping (no push-in or pull-back, and nothing is blurred around a frame of another shape); with **Cut** each frame still stays 0.4 s, so it doesn't flicker.
  - **At each frame:** **Push in** (the default: arrive slightly wide and creep in), **Hold still**, or **Pull
    back**. A frame can differ: select it, then *Here the camera…*.
  - **Between frames:** **Swoop** (zoom out while travelling, then back in, which shows where the next detail is) or
    **Glide** (a straight move, no zooming out) or **Cut** (a half-second dissolve with no travel, so nothing gives
    away where the frames are until the reveal; at 0 seconds per frame the dissolves are shorter).
  - **At the end, show:** **Whole + blur** (the default: all of the photo, blur where its shape differs from the
    video's), **Whole + colour**, or **Crop to fill** (no padding, but the photo's edges are cut off). The whole photo is
    held still at the end. Moves between frames never show padding.
  - **Final reveal:** exactly how long the zoom-out to the whole photo takes; a longer one also rests longer at the end.
  - **Back to the default pace** undoes all of these.
- **In the video** (the strip) holds exactly what plays, in order. **✕** takes a frame out and puts it back in the
  suggestions; **Delete** (*Frame* tab) removes it for good.
- **Frame sizes:** every search looks for **close** (up to a quarter of the largest view in the video's shape),
  **medium** (up to half) and **wide** (up to 85%) frames, whatever the direction. Every version, and every tour made
  automatically, includes each size that was found and runs close to wide into the reveal. A close frame and the wide
  one around it can both be in. Sizes share the number of frames you ask for, so ask for at least three.
  The quick scan's close frames stop where they'd turn soft, so a lower-resolution photo may have none.
- **Suggestions** (the tray below it) never play until you add them, and the tray only changes when you act:
  - **＋ Add** moves a card into the video, **✕** removes that one card, and nothing takes its place. Click a card to see
    it on the photo. Each card says where it came from: its size (*Close*, *Medium*, *Wide*), *Director*, *Found*, *Yours* (taken out) or *Removed*.
  - **Suggest 5 frames** (*Choose → Suggest frames*) adds the next best ones of a quick scan, the sizes taking turns (the first time a photo is
    scanned takes about half a minute; scanning first also makes the director's searches quicker). It never repeats what you have or removed, and says when there are no more.
    **Ask the AI director** and **Find** put their results here too. **Bring back removed** restores removed cards.
  - The tray is kept per photo in this browser; **Undo** covers it.
  - Tours from before this: your own frames are unchanged. Frames the AI used to add by itself move to the tray and no
    longer play. Tours made on the command line for photos you haven't opened still choose frames automatically.
- **🎬 AI director:** a vision-language model (Qwen3-VL, running on your GPU in 4 bits) that looks at the photo as a
  person would.
  - **Model:** *Qwen3-VL 4B* (recommended; about 3.2 GB of GPU memory, more specific picks) or *Qwen3-VL 2B*
    (about 1.8 GB, simpler picks, repeats itself more). Larger models take longer but give better results.
  - **Timing:** loading takes about 30 s the first time. Later director actions reuse the loaded model, until
    another AI step needs the GPU. A model not yet downloaded is fetched on first use (8.9 or 4.3 GB).
  - **Ask the AI director** (*Suggest frames*): it proposes frames of all three sizes following the direction, each with a
    name (about 30–40 s once loaded). They go to the suggestions; hover a close frame's card for its reason.
  - **Find…:** type what you want ("the boat", "people on the bridge"); it's added as a frame, named by what you
    typed. Small things need a search of the full-resolution parts (15–30 s once loaded). It looks again up close and says so when the match looks like something else.
  - **Direction** (top of *Choose*): what the director looks for. It drives *Make versions* and *Ask the AI director*
    (not *Find*), and is remembered per trip in this browser. Two come built in: *Overlooked details* (small things, searched in parts at full
    resolution, hardest to guess first) and *Photographer's picks* (composed frames from the whole photo, ranked).
    **New…** copies the current one under a new name; **Edit this direction** changes its text, how it searches and how
    it orders. They are text files in `config/directions`, outside Git, with one part per line start: `GOAL:`,
    `LOOK FOR:`, `SKIP:`, `REWARD:`, `CHOOSE:`, `MY WORDS:` (only for you), `SEARCH:` (`parts` or `whole`) and `ORDER:`
    (`hide` or `best`). LOOK FOR and SKIP guide the search, REWARD the rating, GOAL and CHOOSE the selection. Changing
    GOAL or CHOOSE of a direction that searches in parts doesn't need a new search. Medium and wide frames are looked for
    the same way whatever the direction says.
  - **Make versions** with *ORDER: best* compares the finished frames of each size side by side three times (reasons come from the first), adds
    an aesthetic scorer, and ranks them (#1, #2, …; the best of each size first): *Close to wide* and *Best first*. A **?** marks a place that wasn't steady. With *ORDER: hide*:

    1. searches the photo in 12 full-resolution parts for things people would overlook;
    2. looks at each one again up close, without being told its first name, and drops smudges and dull things;
    3. tests what each gives away: shown only that piece, what does it think the whole photo is?
    4. adds medium and wide frames, picked across the photo by the aesthetic and interest scorer (these aren't tested);
    5. makes up to three versions: *Fits your direction*, *Hardest to guess*, *What the others left out*. Each
       runs close to wide, the least telling first within a size, the whole photo last.

    Each version shows its frames; click one to see it on the photo, and *Why these* for the reasons. **How close**
    (details only) trades mystery against sharpness. **Use this** puts it in the video; with *ORDER: hide* that also sets
    Cut moves and an 8 s reveal, with *ORDER: best* it keeps your pace. **Undo** goes back. Your own frames stay in every version unless you untick that. The first
    search of a photo takes about 2 to 3 minutes plus loading; later ones reuse it, for the same direction and model (and,
    for medium and wide frames, the same video format). *Options → Search the photo again* starts over. Versions are kept in
    this browser.
  - **Check the frames yourself.** Names can be wrong, most often from *Ask the AI director*, and frames of the same place
    get similar names. Some reasons criticise their own frame, some wide frames are mostly sky, and a subject can be cut
    off. Trust the top few ranks more than the rest.
- **Watch without rendering:** the yellow line is the camera path; the slider (or ▶) shows the real video frame at
  any moment under *What the camera sees*, and the tour length updates as you edit.
- **Other choices:**
  - **Order** (*Frame* tab, under All frames): the frames play in the strip's order (drag them, or ← → on a phone). For ideas, choose in the Order list
    **Auto: top 3 picks** (the default) or one strategy (Zoom out, Sweep left to right / right to left / top to bottom /
    bottom to top / diagonally / along the frames' line, Orbit clockwise / anticlockwise, Spiral out, Smooth path,
    Coverage) and press **Get orders**. Each idea shows a small numbered map of the order, why it suits your frames,
    and a **score** (0-100: higher is a smoother camera path: short travel, no crossings, no doubling back), with what
    the score is made of. **Your order** is scored the same way at the top, so you can compare. Tapping an idea
    rearranges the strip (it becomes your order), so **Update preview** shows it. Orders come from the frames' sizes
    and positions only: the same frames always give the same orders. After you add, remove, move or resize frames,
    press **Get orders** again. (A tour saved with the old *Shortest path* setting keeps rendering that way until you
    pick an order or drag a frame.)
- **Photos in this tour** (*Video* tab): the tour's photos in play order, joined with crossfades. Click one to edit
  its frames, ✕ leaves it out, **Add more photos…** / **Change photos…** goes to the Library.
- **▶ Update preview** makes a quick 540p video; **Export final** the full-quality one. Both say when they're ready.

## Where things are

```text
<project>/
├── .cache/                         shared, content-addressed (safe to delete: everything is rebuilt)
│   ├── files.json                  path -> content id (fast re-scans)
│   ├── capabilities.json           what this machine's FFmpeg/GPU can do (from `doctor`)
│   ├── models/                     small model files (LAION aesthetic head)
│   └── assets/<id[:2]>/<id>/       per file: metadata, measurements, embeddings, preview copies, 6144 px photo master
├── out/<folder>-<hash>/ui_state/   the editors' suggestions, versions, tour photos, direction (shared by every device)
├── out/<folder>-<hash>/instagram/  Instagram post drafts per export (caption, hashtags, place, cover moment), the AI's
│                                   caption options (*.ai.json), carousel photos (carousel/) and music versions (music/)
├── Pictures/SSShots from phone/    projects made from photos and videos sent from the phone (one folder each)
├── out/_jobs/                      the UI's job queue: one record per job (the last 200 finished are kept)
└── out/<folder>-<hash>/            one per input folder
    ├── media_index/
    │   ├── assets.json             every file: metadata, verdict, reasons
    │   ├── windows/<id>.json       per video: shots, trims, scored windows, 0.5 s quality cells
    │   ├── audio/<id>.json         per video: loudness envelope, transients, speech segments
    │   └── rois/<id>.json          per toured photo: chosen and rejected detail boxes with scores
    ├── logs/<stage>.jsonl          every decision with its reason (quality, montage selection, ...)
    ├── report/index.html           contact sheet
    ├── runs/<time>-<command>.json  every run: stages, timings, models, settings, log
    ├── overrides.yaml              your choices (the UI writes it, or create it yourself; see below)
    └── detail_tour/ | smart_montage/
        ├── edit_plan.json          the edit: every shot, camera move and sound piece; editable
        ├── preview.mp4, preview_report.txt, preview_plan.json    (the plan that made it)
        ├── final.mp4, final_report.txt, final_plan.json
        └── history/                every export, and the previous 3 previews, each with its report and plan
config/
├── default_style.yaml              the settings
├── styles/<name>.yaml              your profiles
└── directions/<name>.txt           your AI director directions (outside Git)
```

Model weights download on first use to `~/.cache/huggingface` (Florence-2, CLIP, the AI director) and `~/panns_data` (PANNs);
see [DEPENDENCIES.md](DEPENDENCIES.md).

## Reading the contact sheet

- Green border: kept. Red border: rejected, with a reason tag (`blurry`, `too shaky`, `pocket / dark`, `duplicate of …`, `low resolution`, …).
- Videos show a timeline bar of 0.5 s cells:
  - green: usable;
  - grey: trimmed start/stop;
  - orange: blurry;
  - red: shaky (judged after stabilisation: shake the stabiliser removes doesn't count);
  - dark: pocket.

  Tick marks show scene cuts; brackets under the bar show the kept windows. Hover a cell for its numbers.
- Filter chips at the top show one reason or kind at a time.

## Sideways photos

Cameras record which way is up in an EXIF *Orientation* tag, and SSShots follows it. Photos forwarded through chat
apps (or saved by some editors) lose that tag, and one stored sideways then looks sideways everywhere.

- **Automatic:** for a photo *without* an orientation tag, a scene classifier (sky, ground, trees, buildings, text,
  people; not just faces) checks which way is up, asked four times with the photo turned each way. Only a confident,
  consistent answer turns the photo. Tagged photos are never second-guessed.
- **Early:** the turn is decided right after the file is read, before SSShots makes its copies (preview, thumbnail,
  full-size master), so every check, tour and montage sees the photo upright. Your original file is never changed.
- **Your call:** the photo's panel says *turned … automatically*; ⟲ / ⟳ turn it yourself (saved as `rotate:` in
  `overrides.yaml`, and the photo is re-checked), **Automatic** forgets your turn. Videos made before pick up the
  turn when they are planned again (**Update preview**). Frames you drew on a photo before turning it are not
  turned with it: draw them again.
- `quality.auto_upright: false` turns the automatic check off. The model (`tinylens/image-orientation-small`, 87 MB,
  Apache-2.0) downloads to `~/.cache/huggingface` the first time a photo without a tag is checked.

## Shaky clips and stabilisation

Handheld clips are steadied before they are judged, the way they will look in the video:

- **The stabiliser** works out the camera's path (the same motion tracker as the quality check), then finds a new,
  smooth path for a slightly cropped window: still, steady-pan and eased segments, never a wobble (L1-optimal camera
  paths, Grundmann et al. 2011, the method behind YouTube's stabiliser). The window never leaves the frame, so there
  are no black or smeared edges. It crops at most `quality.stabilize_max_crop` (12%, a 1.14x zoom) and only as much as
  pays off; clips that are steady already, or that it can't clearly improve, are left untouched.
- **Shake** is the fast wobble left *after* stabilisation (`quality.jitter_max`). Only shake makes a clip `too shaky`.
- **Sway** is slower movement: following people, a wandering hand. It is how phone videos are filmed, so it never
  rejects a clip; it lowers the clip's steadiness score so steadier shots are picked first (`quality.sway_max`).
- In a portrait clip there is little room sideways, so big sideways sway stays; the shake inside it is still removed.
- In the montage, a stabilised shot shows ≋ in the timeline. Stabilising adds about 70% to that shot's render time.
- Set `quality.stabilize_max_crop: 0` to turn it off; clips are then judged as filmed.

## Tuning the quality filter (gate G1)

1. `uv run ssshots eval init samples`: creates `samples/labels.yaml` with one line per file, pre-filled.
2. Edit only the lines you disagree with: `keep`, `reject`, or `reject:<reason>` (blurry, too_shaky, pocket, duplicate_of, low_resolution, too_short, overexposed, underexposed).
3. `uv run ssshots eval quality samples`: shows agreement (target ≥ 90%) and the disagreements.
4. `uv run ssshots eval quality samples --sweep quality.jitter_max=0.004:0.016:0.002`: tries each value in seconds, using cached measurements. Put the best value in your style file or `config/default_style.yaml`.

## Editing the result

You have three levels of control, from lightest to heaviest:

1. **Settings** (`--set`, style files): change how plans are made; see [CONFIGURATION.md](CONFIGURATION.md).
2. **`overrides.yaml`**: per-file decisions that survive re-planning (below).
3. **`edit_plan.json`**: edit the plan directly (shot order, durations, camera keys, sound gains), then `render`.
   Re-running `plan` overwrites it, so make durable changes in `overrides.yaml` instead.

### overrides.yaml

`out/<folder>-<hash>/overrides.yaml` is written by the UI, or create it yourself. It's read by `analyze` (bans) and `plan`.

```yaml
ban: ["*IMG_0042*", "3fa9c1"]        # path globs or content-id prefixes (>= 6 hex characters): never use
pin: ["3fa9c1@12.5-16.0", "b77e02"]   # montage: always include (a clip range, or a whole file/photo)
rotate: {ab40cd: 270}                 # turn a photo clockwise to stand it upright (0 = keep as stored)
order: ["b77e02", "3fa9c1"]            # montage: these files swap into each other's places in this sequence (Timeline drag)
tour:                                 # Detail Tour choices per photo (the UI writes these for you)
  "4c3027cef26f":
    mode: manual                      # auto | assist (default: AI frames fill up) | manual (only your frames; what the UI saves)
    order: keep                       # keep (your order) | auto (shortest camera path)
    ai_frames: 8                      # auto/assist: how many AI frames (no fixed maximum); default: tour.n_details
    ai_close: true                    # let suggestions sit closer together (more fit)
    speed: 1.5                        # camera speed factor, 0.25-10 (2 = twice as fast: a shorter video)
    dwell_s: 2.0                      # seconds at each frame (default: tour.dwell_s); 0 passes through
    arrive: hold                      # at each frame: push (default) | hold | pull
    moves: glide                      # between frames: swoop (default) | glide | cut
    reveal_s: 8                       # seconds of the final zoom-out (default: tour.reveal_s)
    reveal: blur                      # the ending: blur | colour (whole photo, padded) | crop; default: tour.reveal_mode
    brief: "..."                      # this photo's addition to the chosen direction
    surround: blur                    # around frames of another shape: photo (default) | blur | colour
    surround_colour: "#203040"        # the fill for surround: colour and reveal: colour
    director: qwen3-vl-4b             # auto/assist: also use this AI director's cached proposals (set by hand)
    story: "Hardest to guess: ..."    # the director's version in use (shown in the editor, not in the video)
    story_model: qwen3-vl-4b          # which director model made it
    frames:                           # source pixels x1, y1, x2, y2
      - {box: [1646, 611, 3400, 1597], label: village, dwell_s: 3.0, arrive: push}   # a frame may override arrive
      - {box: [459, 4958, 3570, 6708], label: person, keep_soft: true, note: "why it's here"}   # kept although below the budget
    dismissed: [[3500, 1750, 5250, 2736]]   # AI suggestions never to use again
roi:                                  # older form, still read as manual frames
  "9d02ee": [[1200, 800, 2400, 1475]]
duration:
  tour-0: 50                          # tour: stretch item to this many seconds (only slower, never past limits)
```

Content ids are shown on the contact sheet (the short code under each file name) and in `assets.json`.
Quote id prefixes that are all digits (e.g. `"012345"`); the parser keeps them as text either way.

## Music

Put tracks in `music/` (git-ignored) and record their licence in `music/README.md`. The included test track is
"Carefree" by Kevin MacLeod (CC BY 4.0). **Credit it in the description of any video you publish:**

> "Carefree" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 License, http://creativecommons.org/licenses/by/4.0/

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `doctor`: `enc:h264_nvenc WARN driver too old: needs >= 610` | The FFmpeg 9 build needs NVIDIA driver ≥ 610. Renders use the CPU encoder (libx264) automatically. Update the driver to get GPU encoding; nothing else changes. |
| `no photo has 2+ detail regions within the pixel budget` | The photo is too low-resolution for the output size. Use a higher-resolution photo, `--set resolution=540p`, or `--set tour.min_native_ratio=0.7`. |
| Tour moves feel slow | `--set tour.max_pan_speed=0.25` (and/or `tour.dwell_s`), re-plan, re-render. |
| A new button or screen is missing, or saving fails after an update | Restart `ssshots ui` and press Ctrl+F5: the page is newer than the running app. |
| The AI director is very slow, or `VRAM` errors | Another program is using the GPU, or a second SSShots is open. Close it; the 4 GB card holds one director model. |
| **Browse with Windows…** does nothing visible | The window opens on the computer running SSShots. Use the list, or paste the path. |
| A montage repeats near-identical shots | Lower `montage.near_duplicate` (e.g. 0.92). |
| Montage shorter than the target | Not enough usable material. Check rejections on the contact sheet; lower quality thresholds. |
| `music file not found` | `music=` paths are relative to the project folder (`music/<file>`), or absolute. |
| First `plan` is slow | One-time model downloads (Florence-2 ~0.5 GB, CLIP ~0.6 GB, PANNs ~0.33 GB). Later runs use the cache. |
| Out of disk | Delete exports you don't need (*Videos* page), `.cache/` (rebuilt on demand), or old `out/<folder>-*` folders (they hold your `overrides.yaml` and exports). |
