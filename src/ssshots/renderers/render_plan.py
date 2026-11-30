"""Render an EditPlan: photo items (frame renderer) and video clips (FFmpeg segments).

Each item renders to a silent intermediate in the same format (resolution, fps, yuv420p, bt709);
items are then joined in one FFmpeg graph: `xfade` where the plan asks for a dissolve, `concat`
otherwise. The camera path is resolution-independent (source pixels), so the same plan renders a
540p preview or the full-size output.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from ..core.ffmpeg import BT709_SETPARAMS, FrameWriter, encoder_args, ffmpeg
from ..core.io import read_json
from ..core.schema import EditPlan, MediaIndex
from ..core.workspace import Workspace
from ..ingest.proxies import ensure_photo_master
from .camera import RHO, camera_frames
from .frames import PhotoFrameRenderer, RenderStats, render_photo_item
from .audio_mix import add_sound
from .segments import render_clip


@dataclass
class PlanRenderResult:
    output: Path
    width: int
    height: int
    seconds: float
    items: dict[str, RenderStats] = field(default_factory=dict)
    loudness: dict | None = None  # loudnorm first-pass measurement of the mix (None: no sound)


def load_plan(path: Path) -> EditPlan:
    return EditPlan.model_validate(read_json(path))


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def render_plan(ws: Workspace, plan: EditPlan, out: Path, *, height: int | None = None, quality: int = 18,
                clip_workers: int = 3, keep_parts: bool = False, progress=lambda m: None) -> PlanRenderResult:
    t0 = time.perf_counter()
    rho = float(plan.meta.params.get("rho", RHO))  # must match the planner, which speed-checked this path
    scale = (height / plan.meta.height) if height else 1.0
    out_w, out_h = _even(plan.meta.width * scale), _even(plan.meta.height * scale)
    aspect = plan.meta.width / plan.meta.height
    index = MediaIndex.model_validate(read_json(ws.assets_path)).by_id()
    cache = ws.cache()
    work = out.parent / f".{out.stem}_parts"
    work.mkdir(parents=True, exist_ok=True)
    result = PlanRenderResult(out, out_w, out_h, 0.0)
    parts = [work / f"{item.id}.mp4" for item in plan.video_track]

    # video clips: independent FFmpeg processes, run a few at a time
    clips = [(item, part) for item, part in zip(plan.video_track, parts) if item.kind == "clip"]
    if clips:
        progress(f"rendering {len(clips)} clip segment(s) at {out_w}x{out_h}")

        def clip_job(job: tuple) -> None:
            item, part = job
            asset = index[item.src]
            render_clip(asset, ws.input_dir / asset.path, item, out_w, out_h, plan.meta.fps, part, ws.cache_dir)
            result.items[item.id] = RenderStats(frames=item.dur_f)

        with ThreadPoolExecutor(max_workers=clip_workers) as pool:
            list(pool.map(clip_job, clips))

    # photos: frame renderer (already multi-threaded per item)
    for item, part in zip(plan.video_track, parts):
        if item.kind != "photo":
            continue
        asset = index[item.src]
        master = ensure_photo_master(cache, asset, ws.input_dir / asset.path)
        renderer = PhotoFrameRenderer(master, asset.width, asset.height, out_w, out_h,
                                      "blurfill" if item.framing == "blurfill" else "fill", item.fill_colour)
        cam = camera_frames(item.camera, item.dur_f, asset.width, asset.height, aspect, renderer.mode, rho)
        progress(f"rendering {item.id}: {item.dur_f} frames at {out_w}x{out_h}")
        with FrameWriter(part, out_w, out_h, plan.meta.fps, ws.cache_dir, quality=14, intermediate=True) as wr:
            result.items[item.id] = render_photo_item(renderer, cam, wr, mattes=item.mattes, dissolves=item.dissolves)

    if plan.audio_tracks:
        silent = work / "video_only.mp4"
        _assemble(ws, plan, parts, silent, quality)
        progress(f"mixing {len(plan.audio_tracks)} sound item(s)")

        def resolve(item):
            if item.role == "music":
                return Path(item.src)
            asset = index[item.src]
            return ws.input_dir / asset.path

        result.loudness = add_sound(plan, silent, out, resolve)
        silent.unlink(missing_ok=True)
    else:
        _assemble(ws, plan, parts, out, quality)
    if not keep_parts:
        for p in parts:
            p.unlink(missing_ok=True)
        work.rmdir()
    result.seconds = time.perf_counter() - t0
    return result


def _assemble(ws: Workspace, plan: EditPlan, parts: list[Path], out: Path, quality: int) -> None:
    fps = plan.meta.fps
    inputs: list[str | Path] = []
    for p in parts:
        inputs += ["-i", p]
    if len(parts) == 1:
        graph = f"[0:v]settb=1/{fps},setpts=N,{BT709_SETPARAMS}[v]"
    else:
        # Every segment and every join runs on a 1/fps timebase with pts = frame index. Two reasons:
        # xfade needs identical timebases on both inputs (concat emits AV_TIME_BASE, encoded segments
        # their muxer's, e.g. 1/15360); and in microseconds frame 276 of a 30 fps stream is 9199999 us,
        # just *before* an xfade offset of 9.2 s, so xfade kept one extra frame and the timeline drifted.
        tb = f"settb=1/{fps},setpts=N"
        chain = [f"[{i}:v]{tb}[n{i}]" for i in range(len(parts))]
        prev = "[n0]"
        for i, item in enumerate(plan.video_track[1:], start=1):
            tag = f"[x{i}]"
            tr = item.transition_in
            if tr.kind == "xfade" and tr.dur_f > 0:
                chain.append(f"{prev}[n{i}]xfade=transition=fade:duration={tr.dur_f / fps:.6f}:"
                             f"offset={item.start_f / fps:.6f},{tb}{tag}")
            else:
                chain.append(f"{prev}[n{i}]concat=n=2:v=1:a=0,{tb}{tag}")
            prev = tag
        graph = ";".join(chain) + f";{prev}{BT709_SETPARAMS}[v]"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part" + out.suffix)
    ffmpeg([*inputs, "-map", "[v]", "-an", *encoder_args(ws.cache_dir, quality=quality),
            "-movflags", "+faststart", tmp], filter_graph=graph)
    tmp.replace(out)


def write_render_report(plan: EditPlan, result: PlanRenderResult, path: Path) -> Path:
    """Plain-text account of what was rendered and why (requirements: render_report.txt)."""
    fps = plan.meta.fps
    budget = float(plan.meta.params.get("min_native_ratio", 1.0)) * (plan.meta.height / result.height)
    lines = [f"stream: {plan.meta.stream}", f"output: {result.output.name} ({result.width}x{result.height}, {fps} fps, "
             f"{plan.duration_f / fps:.1f} s)", f"rendered in {result.seconds:.1f} s", ""]
    if plan.audio_tracks:
        m = result.loudness
        lines.append(f"sound: {len(plan.audio_tracks)} item(s), mode {plan.meta.params.get('audio_mode', '?')}; "
                     + (f"mix measured {m['input_i']} LUFS -> normalised to {plan.meta.params.get('target_lufs')} LUFS"
                        if m else "silent mix"))
        if "music_bpm" in plan.meta.params:
            lines.append(f"music: {plan.meta.params['music_bpm']} bpm; {plan.meta.params.get('beat_snapped_cuts', 0)}"
                         f"/{plan.meta.params.get('cuts', 0)} cuts on the beat")
        lines.append("")
    for item in plan.video_track:
        st = result.items.get(item.id)
        lines.append(f"[{item.id}] {item.start_f / fps:6.1f}s +{item.dur_f / fps:5.1f}s  {item.reason}")
        if st and st.min_ratio != float("inf"):
            verdict = f"within budget >= {budget:.2f}" if st.min_ratio >= budget - 1e-6 else \
                f"BELOW budget {budget:.2f}: up to {budget / st.min_ratio:.2f}x softer than allowed"
            lines.append(f"    master px per output px: min {st.min_ratio:.2f}, max {st.max_ratio:.2f} ({verdict}); "
                         f"{st.frames} frames in {st.seconds:.1f} s")
    for a in plan.audio_tracks:
        lines.append(f"  ({a.id}) {a.role:5} {a.start_f / fps:6.1f}s +{a.dur_f / fps:5.1f}s  {a.reason}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
