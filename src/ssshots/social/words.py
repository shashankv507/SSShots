"""AI caption options and hashtags for an Instagram post (PLAN_004 I2), written by the local AI director (Qwen3-VL).

The model sees the photo (a tour) or a sheet of up to six photos (a montage), and gets only known facts: the frames'
names from the export's plan and the tour's story. It must not name places, dates or numbers: the place line is
added by the kit from GPS or the user's pick, never by the model. Answers that still contain digits not in the facts
are dropped. The options are suggestions: the page shows them, the user picks or edits; nothing is applied by itself.
"""

from __future__ import annotations

import re
from pathlib import Path

from .post import MAX_TAGS, tag

GOALS = {"story": "what it was like to be there (makes people stay)",
         "detail": "points to one detail to look for (makes people save it)",
         "question": "ends with a real question to the viewer (makes people comment)"}
BANNED = ("wanderlust", "hidden gem", "breathtaking", "paradise", "journey", "unforgettable", "mesmerizing", "nestled")


def facts_from_plan(plan: dict | None, story: str = "") -> dict:
    """{subjects: frame names in the video, in order (no repeats), story: the tour's story}."""
    subjects: list[str] = []
    for it in (plan or {}).get("video_track", []):
        m = re.search(r"details \(([^)]*)\)", it.get("reason", ""))
        for s in (m.group(1).split(",") if m else []):
            s = s.strip()
            if s and s.lower() not in (x.lower() for x in subjects):
                subjects.append(s)
    return {"subjects": subjects[:12], "story": story.strip()}


def prompt(facts: dict, montage: bool) -> str:
    what = "a sheet of photos from a photowalk montage video" if montage else "a photo; the video glides over its details"
    lines = [f"You write Instagram captions for a photographer. You see {what}."]
    if facts["subjects"]:
        lines.append("Details the video shows, in order: " + "; ".join(facts["subjects"]) + ".")
    if facts["story"]:
        lines.append(f"The photographer's own note: {facts['story']}")
    lines += [
        "Rules: describe only what is visible or given above. Do NOT name or guess any place, city, region, country,"
        " building name, date, year, time or number: the location is added separately. Plain, warm, first person;"
        " short sentences; no clichés (" + ", ".join(BANNED) + "); no emojis; no hashtags in the captions.",
        "Write three captions, each 1 to 3 sentences, with a first sentence under 110 characters:",
        *[f'- "{k}": {v}' for k, v in GOALS.items()],
        "Then 3 to 5 hashtags about the subject and the photography style (no place names), lower case, no spaces.",
        'Answer with JSON only: {"story": "...", "detail": "...", "question": "...", "tags": ["#...", "..."]}',
    ]
    return "\n".join(lines)


def clean(answer, facts: dict) -> dict:
    """Keep only usable options: text, no digits unless given in the facts, no banned words; tags sanitised."""
    allowed = set(re.findall(r"\d+", " ".join([*facts["subjects"], facts["story"]])))
    options, dropped = [], []
    a = answer if isinstance(answer, dict) else {}
    for goal in GOALS:
        text = str(a.get(goal) or "").strip().strip('"').strip()
        text = re.sub(r"\s*#\w+", "", text).strip()  # hashtags belong in the tag list
        bad = [d for d in re.findall(r"\d+", text) if d not in allowed]
        if not text or bad or any(b in text.lower() for b in BANNED):
            if text:
                dropped.append(goal)
            continue
        options.append({"goal": goal, "text": text})
    tags: list[str] = []
    for t in a.get("tags") or []:
        t = tag(str(t)).lower()  # "#Stone carving" -> "#stonecarving"
        if t and len(t) > 2 and t not in tags:
            tags.append(t)
    return {"options": options, "tags": tags[:MAX_TAGS], "dropped": dropped}


def write(key: str, images: list[Path], facts: dict, montage: bool, progress=lambda m: None) -> dict:
    """Load the director (one GPU model at a time; it stays warm), ask once, clean the answer."""
    import time

    from PIL import Image

    from ..analyzers import director as dr
    from ..core.models import gpu_model

    if key not in dr.MODELS:
        raise ValueError(f"unknown director model '{key}'")
    t0 = time.perf_counter()
    progress(f"loading {dr.MODELS[key]['name']} (4-bit, ~30 s)")
    tiles = []
    for p in images[:6]:
        im = Image.open(p).convert("RGB")
        im.thumbnail((dr.LONG_SIDE, dr.LONG_SIDE) if len(images) == 1 else (480, 480))
        tiles.append(im)
    img = tiles[0] if len(tiles) == 1 else dr._sheet(tiles)
    with gpu_model(key, dr._loader(key), keep_warm=True) as (d, _):
        t1 = time.perf_counter()
        progress("writing captions…")
        raw = d.ask(img, prompt(facts, montage), max_new=420)
        d = None
    res = clean(dr.parse_json(raw), facts)
    if not res["options"]:
        progress("the answer had no usable caption: " + raw[:300].replace("\n", " "))
    res.update(model=key, load_s=round(t1 - t0, 1), think_s=round(time.perf_counter() - t1, 1), facts=facts)
    return res
