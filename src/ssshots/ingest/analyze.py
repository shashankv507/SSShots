"""Phase 2 orchestrator: scan -> metadata -> proxies -> metrics -> verdicts -> media_index.

Expensive steps (metadata, proxies, per-frame/photo metrics, audio features) are cached by
content id. Verdicts are recomputed from cached metrics on every run, so changing thresholds
in the style file costs seconds, not a re-analysis.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from ..analyzers import audio_basic, orientation, photo_quality, video_quality
from ..core.config import StyleConfig
from ..core.io import write_json
from ..core.overrides import Overrides
from ..core.schema import Asset, MediaIndex, MediaKind
from ..core.workspace import Workspace
from . import metadata, proxies
from .scanner import scan


@dataclass
class AnalyzeResult:
    index: MediaIndex
    timings: dict[str, float] = field(default_factory=dict)
    computed: dict[str, int] = field(default_factory=dict)  # stage -> assets computed (cache misses)
    reasons: Counter = field(default_factory=Counter)

    @property
    def kept(self) -> int:
        return sum(a.verdict == "keep" for a in self.index.assets)


def _clear(a: Asset) -> Asset:
    return a.model_copy(update={"verdict": "keep", "reasons": []})


def _aspect(a: Asset) -> float:
    return (a.width / a.height) if a.width and a.height else 16 / 9


def _video_metrics_job(proxy: str):
    return video_quality.video_metrics(Path(proxy))


def analyze(ws: Workspace, style: StyleConfig, overrides: Overrides | None = None, *,
            workers: int | None = None, progress=lambda msg: None, write: bool = True) -> AnalyzeResult:
    """Run Phase 2. `write=False` computes verdicts without touching the index, windows, audio
    files or decision logs (used by threshold sweeps)."""
    workers = workers or max(1, min(8, (os.cpu_count() or 4) // 2))
    q = style.quality
    timings: dict[str, float] = {}
    computed: dict[str, int] = {}
    t = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal t
        now = time.perf_counter()
        timings[name] = round(now - t, 2)
        t = now

    scan_result = scan(ws, write=write)
    assets = [_clear(a) for a in scan_result.index.assets]
    cache = ws.cache()
    lap("scan")

    # 1. metadata ------------------------------------------------------------
    mparams = {"trip_timezone": style.trip_timezone}
    meta: dict[str, dict] = {}
    missing = []
    for a in assets:
        found = cache.get(a.id, metadata.ANALYZER, metadata.VERSION, mparams)
        if found is None:
            missing.append(a)
        else:
            meta[a.id] = found
    if missing:
        progress(f"metadata: {len(missing)} files")
        for aid, m in metadata.extract(missing, ws.input_dir, style.trip_timezone).items():
            cache.put(aid, metadata.ANALYZER, metadata.VERSION, mparams, m)
            meta[aid] = m
    computed["metadata"] = len(missing)
    assets = [metadata.apply(a, meta[a.id], proxies.PROXY_FPS) for a in assets]
    lap("metadata")

    # 1b. upright: the user's turn, else (photos without an orientation tag) the detector's ---------------
    overrides = overrides or Overrides()
    assets = _stand_upright(assets, ws, cache, overrides, q.auto_upright, progress)
    cache.turns = {a.id: a.turn for a in assets if a.turn}
    computed["orientation"] = sum(a.turn_source == "auto" for a in assets)
    lap("orientation")

    # 2. proxies ---------------------------------------------------------------
    need = [a for a in assets if not a.reasons and not _proxies_exist(cache, a)]
    if need:
        progress(f"proxies: {len(need)} files")
    errors = proxies.build_all(need, ws.input_dir, cache)
    computed["proxies"] = len(need)
    assets = [a.model_copy(update={"verdict": "reject", "reasons": ["proxy_failed"]}) if a.id in errors else a
              for a in assets]
    lap("proxies")

    # 3. photos ----------------------------------------------------------------
    photos = [a for a in assets if a.kind is MediaKind.image and not a.reasons]
    pmetrics: dict[str, dict] = {}
    misses = 0

    def photo_job(a: Asset) -> tuple[str, dict, bool]:
        val, hit = cache.get_or_compute(a.id, photo_quality.ANALYZER, photo_quality.VERSION, None,
                                        lambda: photo_quality.photo_metrics(proxies.photo_proxy_path(cache, a.id)))
        return a.id, val, hit

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for aid, val, hit in pool.map(photo_job, photos):
            pmetrics[aid] = val
            misses += not hit
    computed["photo_metrics"] = misses
    pverdicts = photo_quality.evaluate_photos(photos, pmetrics, q)
    lap("photo_quality")

    # 4. videos ----------------------------------------------------------------
    videos = [a for a in assets if a.kind is MediaKind.video and not a.reasons]
    vmetrics = {}
    todo = []
    for a in videos:
        arr = cache.get_array(a.id, video_quality.ANALYZER, video_quality.VERSION)
        if arr is None:
            todo.append(a)
        else:
            vmetrics[a.id] = arr
    if todo:
        progress(f"video metrics: {len(todo)} clips")
        with ProcessPoolExecutor(max_workers=min(workers, len(todo))) as pool:
            jobs = [str(proxies.video_proxy_path(cache, a.id)) for a in todo]
            for a, arr in zip(todo, pool.map(_video_metrics_job, jobs)):
                cache.put_array(a.id, video_quality.ANALYZER, video_quality.VERSION, None, arr)
                vmetrics[a.id] = arr
    computed["video_metrics"] = len(todo)
    vresults = {a.id: video_quality.evaluate_video(a.id, vmetrics[a.id], a.proxy_map, q, _aspect(a)) for a in videos}
    lap("video_quality")

    # 5. audio -----------------------------------------------------------------
    audio: dict[str, dict] = {}
    misses = 0
    for a in videos:
        wav = proxies.audio_proxy_path(cache, a.id)
        if not a.has_audio or not wav.exists():
            continue
        origin = float(meta[a.id].get("audio_origin_s", 0.0))
        val, hit = cache.get_or_compute(a.id, audio_basic.ANALYZER, audio_basic.VERSION, None,
                                        lambda wav=wav, origin=origin: audio_basic.audio_metrics(wav, origin))
        audio[a.id] = val
        misses += not hit
    computed["audio"] = misses
    lap("audio")

    # 6. verdicts, overrides, outputs -------------------------------------------
    final: list[Asset] = []
    windows_dir = ws.index_dir / "windows"
    audio_dir = ws.index_dir / "audio"
    with (ws.decision_log("quality") if write else _NullLog()) as log:
        for a in assets:
            if a.id in pverdicts:
                v = pverdicts[a.id]
                a = a.model_copy(update={"verdict": v.verdict, "reasons": v.reasons})
                metrics = {**v.scores, **({"burst_group": v.burst_group} if v.burst_group else {})}
                log.record("photo_quality", a.id, a.verdict, ",".join(a.reasons) or "ok", note=a.path, **metrics)
            elif a.id in vresults:
                r = vresults[a.id]
                if write:
                    write_json(windows_dir / f"{a.id}.json", r)
                a = a.model_copy(update={"verdict": r["verdict"], "reasons": r["reasons"]})
                log.record("video_quality", a.id, a.verdict, ",".join(a.reasons) or "ok", note=a.path,
                           trim=r["trim"], **r.get("summary", {}))
                for w in r["windows"]:
                    log.record("video_window", f"{a.id}@{w['t0']}-{w['t1']}", w["verdict"],
                               ",".join(w["reasons"]) or "ok", **w["scores"])
                if write and a.id in audio:
                    write_json(audio_dir / f"{a.id}.json", audio[a.id])
            else:
                log.record("ingest", a.id, a.verdict, ",".join(a.reasons) or "ok", note=a.path)
            if (rule := overrides.is_banned(a)) is not None:
                a = a.model_copy(update={"verdict": "reject", "reasons": [*a.reasons, f"override:ban:{rule}"]})
                log.record("override", a.id, "reject", "override:ban", note=rule)
            final.append(a)

    index = scan_result.index.model_copy(update={"assets": final})
    if write:
        write_json(ws.assets_path, index.model_dump(mode="json"))
    reasons = Counter(r.split(":")[0] for a in final for r in a.reasons)
    lap("write")
    return AnalyzeResult(index=index, timings=timings, computed=computed, reasons=reasons)


class _NullLog:
    def record(self, *args, **kwargs) -> None:
        pass

    def __enter__(self) -> _NullLog:
        return self

    def __exit__(self, *exc: object) -> None:
        pass


def _stand_upright(assets: list[Asset], ws: Workspace, cache, overrides: Overrides, auto: bool,
                   progress) -> list[Asset]:
    """Set each photo's turn: the user's (`rotate:`) wins; otherwise, for a file with no EXIF orientation tag,
    the upright detector's when it is confident. Width and height follow the turn."""
    stored = cache.unturned()  # which way is up is a fact about the file as stored
    out = []
    asked = 0
    for a in assets:
        if a.kind is not MediaKind.image or a.reasons:
            out.append(a)
            continue
        turn, source, conf = overrides.turn_for(a), "user", None
        if turn is None:
            turn, source = 0, None
            if auto:
                found = stored.get(a.id, orientation.ANALYZER, orientation.VERSION)
                if found is None and not orientation.has_orientation_tag(ws.input_dir / a.path):
                    if not asked:
                        progress("upright check: photos without an orientation tag")
                    asked += 1
                    found = orientation.detect_file(ws.input_dir / a.path)
                    if "error" not in found and not found.get("skipped"):
                        stored.put(a.id, orientation.ANALYZER, orientation.VERSION, None, found)
                if found and found.get("turn"):
                    turn, source, conf = int(found["turn"]), "auto", found.get("confidence")
        update: dict = {"turn": turn, "turn_source": source if turn or source == "user" else None,
                        "turn_confidence": conf}
        if turn in (90, 270) and a.width and a.height:
            update.update(width=a.height, height=a.width)
        out.append(a.model_copy(update=update))
    return out


def _proxies_exist(cache, a: Asset) -> bool:
    if a.kind is MediaKind.video:
        ok = proxies.video_proxy_path(cache, a.id).exists()
        return ok and (not a.has_audio or proxies.audio_proxy_path(cache, a.id).exists())
    return proxies.photo_proxy_path(cache, a.id).exists() and proxies.thumb_path(cache, a.id).exists()
