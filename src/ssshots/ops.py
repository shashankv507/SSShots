"""Pipeline operations shared by the CLI and the UI job runner: one code path, one run record each.

Each op loads overrides itself (so UI edits and hand edits are always honoured), records stages,
model use and a summary to `out/<input>/runs/`, and returns its result plus the record's path.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .core.config import StyleConfig
from .core.overrides import load_overrides
from .core.runs import recorded
from .core.workspace import Workspace

STREAMS = ("detail_tour", "smart_montage")


@dataclass
class OpResult:
    value: Any
    run: Path
    summary: dict


def _settings(style: StyleConfig, sets: dict | None, style_path: Path | None) -> dict:
    return {"style_file": str(style_path) if style_path else None, "set": sets or {}, "style_hash": style.hash()}


def overrides_digest(ov, stream: str) -> str:
    """Fingerprint of the parts of overrides.yaml a stream's plan reads, so the UI can tell "your edits aren't in this
    video yet" without being fooled by edits that only concern the other stream (the file is shared)."""
    import hashlib
    import json

    keys = ("ban", "pin", "order", "duration") if stream == "smart_montage" else ("ban", "tour", "roi")
    data = ov.model_dump(mode="json", include=set(keys))
    return hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def runs_dir(ws: Workspace) -> Path:
    return ws.out_dir / "runs"


def analyze(ws: Workspace, style: StyleConfig, *, sets: dict | None = None, style_path: Path | None = None,
            report: bool = True, progress=lambda m: None) -> OpResult:
    from .ingest.analyze import analyze as run_analyze

    with recorded(runs_dir(ws), "analyze", ws.input_dir, _settings(style, sets, style_path), progress) as rec:
        r = run_analyze(ws, style, load_overrides(ws.overrides_path), progress=rec.log)
        rec.add_stages(r.timings, r.computed)
        report_path = None
        if report:
            from .report.contact_sheet import write_contact_sheet

            with rec.stage("report"):
                report_path = write_contact_sheet(ws)
        summary = {"assets": len(r.index.assets), "kept": r.kept, "rejected": dict(r.reasons.most_common()),
                   "computed": r.computed, "report": str(report_path) if report_path else None}
        rec.data["summary"] = summary
    return OpResult(r, rec.path, summary)


def plan(ws: Workspace, stream: str, style: StyleConfig, *, photos: list[str] | None = None, sets: dict | None = None,
         style_path: Path | None = None, progress=lambda m: None) -> OpResult:
    if stream not in STREAMS:
        raise ValueError(f"unknown stream '{stream}'; choose from {', '.join(STREAMS)}")
    settings = _settings(style, sets, style_path) | {"stream": stream, "photos": photos or []}
    with recorded(runs_dir(ws), f"plan-{stream}", ws.input_dir, settings, progress) as rec:
        ov = load_overrides(ws.overrides_path)
        with rec.stage(f"plan {stream}"):
            if stream == "detail_tour":
                from .streams.detail_tour import plan_detail_tour

                p = plan_detail_tour(ws, style, ov, photos=photos or None, progress=rec.log)
            else:
                if photos:
                    raise ValueError("photos apply to detail_tour; use overrides.yaml pin/ban for montages")
                from .streams.smart_montage import plan_smart_montage

                p = plan_smart_montage(ws, style, ov, progress=rec.log)
        summary = {"stream": stream, "items": len(p.video_track), "audio_items": len(p.audio_tracks),
                   "seconds": round(p.duration_f / p.meta.fps, 2), "size": f"{p.meta.width}x{p.meta.height}",
                   "plan": str(ws.stream_dir(stream) / "edit_plan.json"),
                   "reasons": [i.reason for i in p.video_track][:50],
                   "overrides_digest": overrides_digest(ov, stream)}
        rec.data["summary"] = summary
    return OpResult(p, rec.path, summary)


def suggest(ws: Workspace, style: StyleConfig, photos: list[str], *, progress=lambda m: None) -> OpResult:
    """Compute (and cache) AI detail candidates for photos, for the Tour Studio's suggestions."""
    from .analyzers import rois as roi_an
    from .core.io import read_json
    from .core.schema import MediaIndex
    from .ingest.proxies import ensure_photo_master
    from .streams.detail_tour import _match

    index = MediaIndex.model_validate(read_json(ws.assets_path))
    chosen = _match(index, photos)
    out_w, out_h = style.output_size()
    with recorded(runs_dir(ws), "suggest", ws.input_dir, {"photos": photos, "aspect": style.aspect}, progress) as rec:
        cache = ws.cache()
        with rec.stage("masters"):
            pairs = [(a, ensure_photo_master(cache, a, ws.input_dir / a.path)) for a in chosen]
        with rec.stage("detail candidates") as st:
            res = roi_an.compute_candidates(pairs, cache, out_w / out_h, use_florence=style.tour.use_florence,
                                            retention=style.tour.effective_retention, progress=rec.log)
            st["computed"] = len(pairs)
        summary = {"photos": [a.path for a in chosen], "candidates": {a.path: len(res.get(a.id, [])) for a in chosen}}
        rec.data["summary"] = summary
    return OpResult(res, rec.path, summary)


def caption(ws: Workspace, photo: str, boxes: list, *, progress=lambda m: None) -> OpResult:
    """Name the AI's suggested frames of a photo with short captions (cached), for the Detail tour editor."""
    from .analyzers import rois as roi_an
    from .core.io import read_json
    from .core.schema import MediaIndex
    from .ingest.proxies import ensure_photo_master
    from .streams.detail_tour import _match

    index = MediaIndex.model_validate(read_json(ws.assets_path))
    (a,) = _match(index, [photo])
    with recorded(runs_dir(ws), "caption", ws.input_dir, {"photo": a.path, "boxes": len(boxes)}, progress) as rec:
        with rec.stage("captions") as st:
            master = ensure_photo_master(ws.cache(), a, ws.input_dir / a.path)
            res = roi_an.caption_boxes(a, master, boxes, ws.cache(), progress=rec.log)
            st["computed"] = len(boxes)
        summary = {"photo": a.path, "captions": res}
        rec.data["summary"] = summary
    return OpResult(res, rec.path, summary)


def director(ws: Workspace, photo: str, action: str, *, model: str | None = None, n: int = 6, query: str = "",
             frames: list[dict] | None = None, brief: str = "", again: bool = False, aspect: float = 16 / 9,
             progress=lambda m: None) -> OpResult:
    """AI director (vision-language model) for one photo: propose details, find something, or make a treatment."""
    from .analyzers import director as director_an
    from .core.io import read_json
    from .core.schema import MediaIndex
    from .ingest.proxies import ensure_photo_master
    from .streams.detail_tour import _match

    index = MediaIndex.model_validate(read_json(ws.assets_path))
    (a,) = _match(index, [photo])
    model = model or director_an.DEFAULT_MODEL
    settings = {"photo": a.path, "action": action, "model": model, "n": n, "query": query, "frames": len(frames or []), "brief": brief}
    with recorded(runs_dir(ws), "director", ws.input_dir, settings, progress) as rec:
        with rec.stage(f"director {action}") as st:
            master = ensure_photo_master(ws.cache(), a, ws.input_dir / a.path)
            res = director_an.run(model, action, a, master, ws.cache(), n=n, query=query, frames=frames, brief=brief, again=again,
                                   aspect=aspect, progress=rec.log)
            st["computed"] = 1
        rec.data["summary"] = res
    return OpResult(res, rec.path, res)


def post_words(ws: Workspace, stream: str, export_id: str, *, model: str | None = None,
               progress=lambda m: None) -> OpResult:
    """AI caption options and hashtags for an export's Instagram post (PLAN_004 I2). Saved next to the draft
    (`out/<slug>/instagram/<stream>_<id>.ai.json`), so they're there even if the page that asked is gone."""
    import tempfile
    from datetime import datetime

    from .analyzers import director as director_an
    from .core.ffmpeg import ffmpeg
    from .core.io import read_json, write_json
    from .core.schema import MediaIndex
    from .ingest.proxies import ensure_photo_master
    from .social import words
    from .social.post import ai_path

    e = next((e for e in exports(ws) if e["stream"] == stream and e["id"] == export_id), None)
    if e is None:
        raise ValueError("This video isn't in the exports any more")
    if not e["plan"]:
        raise ValueError("This older export didn't keep its plan, so SSShots can't tell what's in it: export it again")
    plan = read_json(e["plan"])
    by = MediaIndex.model_validate(read_json(ws.assets_path)).by_id()
    first: dict[str, dict] = {}
    for i in plan["video_track"]:  # each file once, at its first use, in the video's order
        if i["src"] in by:
            first.setdefault(i["src"], i)
    items = list(first.values())
    if not items:
        raise ValueError("There's nothing in this video to write about")
    tour = stream == "detail_tour"
    spec = load_overrides(ws.overrides_path).tour_for(by[items[0]["src"]]) if tour else None
    facts = words.facts_from_plan(plan, spec.story if spec else "")
    shown = items[:1] if tour else items[:: max(1, len(items) // 6)][:6]
    model = model or director_an.DEFAULT_MODEL
    with recorded(runs_dir(ws), "post-words", ws.input_dir, {"export": f"{stream}/{export_id}", "model": model}, progress) as rec,             tempfile.TemporaryDirectory() as tmp:
        with rec.stage("captions") as st:
            pics = []
            for n, it in enumerate(shown):  # photos: their master; clips: a frame from the middle of the part used
                a = by[it["src"]]
                if a.kind == "image":
                    pics.append(ensure_photo_master(ws.cache(), a, ws.input_dir / a.path))
                else:
                    at = float(it.get("src_in_s", 0)) + it["dur_f"] / plan["meta"]["fps"] / 2
                    pics.append(Path(tmp) / f"clip{n}.jpg")
                    ffmpeg(["-ss", f"{at:.2f}", "-i", ws.input_dir / a.path, "-frames:v", "1", "-vf", "scale=960:-2", "-q:v", "3", pics[-1]])
            res = words.write(model, pics, facts, not tour, progress=rec.log)
            st["computed"] = 1
        res["at"] = datetime.now().isoformat(timespec="seconds")
        out = ai_path(ws.out_dir, stream, export_id)
        out.parent.mkdir(parents=True, exist_ok=True)
        write_json(out, res)
        summary = {"options": len(res["options"]), "tags": res["tags"], "dropped": res["dropped"], "model": model}
        rec.data["summary"] = summary
    return OpResult(res, rec.path, summary)


def post_sync(ws: Workspace, stream: str, export_id: str, *, track: str | None = None,
              progress=lambda m: None) -> OpResult:
    """A detail tour export synced to music (PLAN_004 I4): the best licensed track in music/ for the video's pace
    (or `track`), the camera arriving at and leaving every detail on a beat, rendered with the track mixed in at
    -14 LUFS. Written to `out/<slug>/instagram/music/` and listed as a music version of the export (not an export)."""
    from .analyzers.music import analyze_music
    from .core.io import read_json, write_json
    from .core.schema import EditPlan
    from .renderers.render_plan import render_plan
    from .social import music, post, sync

    if stream != "detail_tour":
        raise ValueError("Syncing to music is for detail tours (a montage is cut to its music when it's planned)")
    e = next((e for e in exports(ws) if e["stream"] == stream and e["id"] == export_id), None)
    if e is None or not e["plan"]:
        raise ValueError("This export isn't there any more, or didn't keep its plan: export it again")
    plan = read_json(e["plan"])
    if plan.get("audio_tracks"):
        raise ValueError("This video already has sound")
    mdir = ws.project_dir / "music"
    seconds = post.probe(e["video"])["seconds"]
    pace, per_min = music.pace_of_video(plan, seconds)
    with recorded(runs_dir(ws), "post-sync", ws.input_dir, {"export": f"{stream}/{export_id}", "track": track}, progress) as rec:
        with rec.stage("choose music"):
            shelf = [t for t in music.shelf(mdir, ws.cache(), pace, seconds) if t["licence"] and "error" not in t]
            pick = next((t for t in shelf if t["name"] == track), None) if track else (shelf[0] if shelf else None)
            if pick is None:
                raise ValueError(f"{track} isn't a licensed track in music/" if track else
                                 "No licensed tracks in music/: add some (Find more music) first")
            rec.log(f"video pace {pace} ({per_min} views a minute): {pick['name']} ({pick['bpm']} BPM, {pick['pace']})")
        with rec.stage("sync"):
            synced, rep = sync.sync(plan, (mdir / pick["name"]).resolve(), analyze_music(mdir / pick["name"], ws.cache()))
            p = EditPlan.model_validate(synced)  # the same checks as any plan
            rec.log(f"{rep['on_beat']}/{rep['anchors']} moments on a beat; moved at most {rep['max_shift_ms']} ms; "
                    f"{rep['seconds_before']} s -> {rep['seconds_after']} s")
        out = music.version_path(ws.out_dir / "instagram" / "music", stream, export_id, f"{Path(pick['name']).stem}_synced")
        with rec.stage("render"):
            render_plan(ws, p, out, quality=18, progress=rec.log)
        write_json(out.with_name(out.stem + "_plan.json"), synced)
        v = {"kind": "synced", "track": pick["name"], "title": pick["licence"]["title"], "credit": pick.get("credit", ""),
             "file": str(out.relative_to(ws.out_dir)).replace("\\", "/"), "pace": pace, "sync": rep}
        music.add_version(ws.out_dir, stream, export_id, v)
        summary = {"track": pick["name"], "pace": pace, "on_beat": f"{rep['on_beat']}/{rep['anchors']}",
                   "max_shift_ms": rep["max_shift_ms"], "seconds": rep["seconds_after"], "file": v["file"]}
        rec.data["summary"] = summary
    return OpResult(v, rec.path, summary)


HISTORY_KEEP = 3  # previews and other working renders; final exports are kept until the user deletes them


def _stamp(video: Path) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(video.stat().st_mtime).strftime("%Y%m%d-%H%M%S")


def _complete(video: Path) -> bool:
    """A render is complete once its report is written: ffmpeg writes the video in place, so one that is still running
    or that failed has no report as new as the video."""
    report = video.with_name(f"{video.stem}_report.txt")
    return video.exists() and report.exists() and report.stat().st_mtime >= video.stat().st_mtime - 1


def exports(ws: Workspace) -> list[dict]:
    """Every finished final export, newest first: {id, stream, video, plan, report} (plan/report may be missing)."""
    out: dict[tuple[str, str], Path] = {}
    for stream in ("detail_tour", "smart_montage"):
        d = ws.stream_dir(stream)
        for v in (d / "history").glob("*_final.mp4"):
            out[stream, v.name.removesuffix("_final.mp4")] = v
        if _complete(d / "final.mp4"):  # exported before every export got its own copy
            out.setdefault((stream, _stamp(d / "final.mp4")), d / "final.mp4")
    rows = []
    for (stream, stamp), v in out.items():
        side = {k: v.with_name(f"{v.stem}_{k}{ext}") for k, ext in (("plan", ".json"), ("report", ".txt"))}
        rows.append({"id": stamp, "stream": stream, "video": v, **{k: p if p.exists() else None for k, p in side.items()}})
    return sorted(rows, key=lambda r: (r["id"], r["stream"]), reverse=True)


def delete_export(ws: Workspace, stream: str, export_id: str) -> None:
    """Delete one export (video, plan, report) for good; the working video too when it's the same one."""
    if not any(e["stream"] == stream and e["id"] == export_id for e in exports(ws)):
        raise FileNotFoundError("no such export")
    d = ws.stream_dir(stream)
    bases = [d / "history" / f"{export_id}_final"]
    if (d / "final.mp4").exists() and _stamp(d / "final.mp4") == export_id:
        bases.append(d / "final")
    for base in bases:  # the video first: if it's in use, nothing has been deleted yet
        for suffix in (".mp4", "_plan.json", "_report.txt"):
            Path(f"{base}{suffix}").unlink(missing_ok=True)


def archive_render(stream_dir: Path, name: str, keep: int = HISTORY_KEEP) -> Path | None:
    """Copy the current `<name>.mp4` (+ its report and plan) to `history/<timestamp>_<name>*` so renders can be
    compared (a copy, so a failed render still leaves the current video in place). The newest `keep` per name are
    kept, except `final`: exports are never removed. Returns the archived video path, if there was one."""
    import shutil

    video = stream_dir / f"{name}.mp4"
    if not _complete(video):
        return None
    hist = stream_dir / "history"
    hist.mkdir(exist_ok=True)
    stamp = _stamp(video)
    moved = None
    for suffix in (".mp4", "_report.txt", "_plan.json"):
        src = stream_dir / f"{name}{suffix}"
        if src.exists():
            dst = hist / f"{stamp}_{name}{suffix}"
            shutil.copy2(src, dst)
            moved = moved or dst
    if name == "final":
        return moved
    olds = sorted(hist.glob(f"*_{name}.mp4"), reverse=True)[keep:]
    for old in olds:
        prefix = old.name.removesuffix(".mp4")
        for f in hist.glob(f"{prefix}*"):
            f.unlink(missing_ok=True)
    return moved


def render(ws: Workspace, stream: str, *, name: str = "final", height: int | None = None, quality: int = 18,
           plan_path: Path | None = None, progress=lambda m: None) -> OpResult:
    """`plan_path`: a frozen copy of the plan to render (a queued job renders the plan it was queued with)."""
    from .renderers.render_plan import load_plan, render_plan, write_render_report

    plan_path = plan_path or ws.stream_dir(stream) / "edit_plan.json"
    if not plan_path.exists():
        raise FileNotFoundError(f"no plan yet for {stream}: plan it first")
    settings = {"stream": stream, "name": name, "height": height, "quality": quality}
    with recorded(runs_dir(ws), f"render-{stream}", ws.input_dir, settings, progress) as rec:
        p = load_plan(plan_path)
        out = ws.stream_dir(stream) / f"{name}.mp4"
        archive_render(ws.stream_dir(stream), name)
        plan_text = plan_path.read_text(encoding="utf-8")  # snapshot now: the plan may be re-planned meanwhile
        with rec.stage(f"render {name}"):
            r = render_plan(ws, p, out, height=height, quality=quality, progress=rec.log)
        # only after success, so a failed render never leaves a snapshot that doesn't match the video
        (ws.stream_dir(stream) / f"{name}_plan.json").write_text(plan_text, encoding="utf-8")
        report = write_render_report(p, r, ws.stream_dir(stream) / f"{name}_report.txt")
        if name == "final":
            archive_render(ws.stream_dir(stream), name)  # its own copy from now on, whatever is exported next
        worst = min((s.min_ratio for s in r.items.values()), default=float("inf"))
        budget = float(p.meta.params.get("min_native_ratio", 1.0)) * p.meta.height / r.height
        summary = {"stream": stream, "output": str(out), "report": str(report), "size": f"{r.width}x{r.height}",
                   "render_seconds": round(r.seconds, 1), "video_seconds": round(p.duration_f / p.meta.fps, 2),
                   "min_px_per_px": None if worst == float("inf") else round(float(worst), 3),
                   "within_budget": bool(worst >= budget - 1e-6),
                   "loudness_measured": (r.loudness or {}).get("input_i")}
        rec.data["summary"] = summary
    return OpResult(r, rec.path, summary)
