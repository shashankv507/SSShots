"""Command-line entry point."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

app = typer.Typer(help="Local AI-assisted travel photo & video pipeline.", no_args_is_help=True)
console = Console()

ProjectDir = typer.Option(Path.cwd(), "--project-dir", help="Project root (holds .cache/ and out/).")


@app.callback()
def main() -> None:
    """SSShots pipeline."""


@app.command()
def doctor(project_dir: Path = ProjectDir) -> None:
    """Check tools, codecs, filters, GPU and Python packages."""
    from .doctor import run_doctor

    raise typer.Exit(run_doctor(project_dir))


@app.command()
def scan(input_dir: Path = typer.Argument(..., exists=True, file_okay=False, help="Folder of photos/videos."),
         project_dir: Path = ProjectDir) -> None:
    """Discover and identify media; update the media index incrementally."""
    from .core.workspace import Workspace
    from .ingest.scanner import scan as run_scan

    ws = Workspace(project_dir, input_dir)
    r = run_scan(ws)
    kinds: dict[str, int] = {}
    for a in r.index.assets:
        kinds[a.kind.value] = kinds.get(a.kind.value, 0) + 1
    console.print(f"[bold]{len(r.index.assets)} assets[/] ({', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))})"
                  f" from {r.discovered} files in {r.seconds:.2f}s")
    console.print(f"  read {r.hashed} files, {len(r.new)} new, {len(r.removed)} removed, "
                  f"{r.duplicates} duplicate copies skipped")
    console.print(f"  index: {ws.assets_path}")


StyleOpt = typer.Option(None, "--style", help="Style YAML merged over config/default_style.yaml.")
SetOpt = typer.Option([], "--set", help="Override one style key, e.g. --set quality.jitter_max=0.01")


def _style(style: Path | None, sets: list[str]):
    import yaml

    from .core.config import load_style

    overrides = {}
    for s in sets:
        key, _, value = s.partition("=")
        overrides[key.strip()] = yaml.safe_load(value)
    return load_style(style, overrides)


@app.command()
def analyze(input_dir: Path = typer.Argument(..., exists=True, file_okay=False),
            project_dir: Path = ProjectDir, style: Path | None = StyleOpt, set_: list[str] = SetOpt,
            report: bool = typer.Option(True, help="Write the HTML contact sheet afterwards.")) -> None:
    """Scan, extract metadata, build proxies, score quality and write the media index."""
    from .core.overrides import load_overrides
    from .core.workspace import Workspace
    from .ingest.analyze import analyze as run_analyze

    ws = Workspace(project_dir, input_dir)
    r = run_analyze(ws, _style(style, set_), load_overrides(ws.overrides_path), progress=console.print)
    total = len(r.index.assets)
    console.print(f"[bold]{r.kept}/{total} assets kept[/]; rejected: "
                  + (", ".join(f"{k} {v}" for k, v in r.reasons.most_common()) or "none"))
    console.print("  computed: " + ", ".join(f"{k} {v}" for k, v in r.computed.items()))
    console.print("  seconds:  " + ", ".join(f"{k} {v}" for k, v in r.timings.items()))
    console.print(f"  index: {ws.assets_path}")
    if report:
        from .report.contact_sheet import write_contact_sheet

        console.print(f"  report: {write_contact_sheet(ws)}")


@app.command()
def report(input_dir: Path = typer.Argument(..., exists=True, file_okay=False), project_dir: Path = ProjectDir) -> None:
    """Rebuild the HTML contact sheet from the current media index."""
    from .core.workspace import Workspace
    from .report.contact_sheet import write_contact_sheet

    console.print(f"report: {write_contact_sheet(Workspace(project_dir, input_dir))}")


eval_app = typer.Typer(help="Evaluate the quality filter against your own labels (gate G1).", no_args_is_help=True)
app.add_typer(eval_app, name="eval")
LabelsOpt = typer.Option(None, "--labels", help="Labels YAML (default: <input>/labels.yaml).")


def _load_index(ws):
    from .core.io import read_json
    from .core.schema import MediaIndex

    if not ws.assets_path.exists():
        console.print("[red]no media index yet: run `ssshots analyze` first[/]")
        raise typer.Exit(1)
    return MediaIndex.model_validate(read_json(ws.assets_path))


@eval_app.command("init")
def eval_init(input_dir: Path = typer.Argument(..., exists=True, file_okay=False), project_dir: Path = ProjectDir,
              labels: Path | None = LabelsOpt) -> None:
    """Write labels.yaml pre-filled with current predictions (existing labels are kept)."""
    from .core.workspace import Workspace
    from .eval.quality import init_labels

    ws = Workspace(project_dir, input_dir)
    path, added = init_labels(_load_index(ws), labels or ws.input_dir / "labels.yaml")
    console.print(f"{path}: added {added} entries. Correct the verdicts you disagree with, then run "
                  f"`ssshots eval quality`.")


@eval_app.command("quality")
def eval_quality(input_dir: Path = typer.Argument(..., exists=True, file_okay=False), project_dir: Path = ProjectDir,
                 labels: Path | None = LabelsOpt, style: Path | None = StyleOpt, set_: list[str] = SetOpt,
                 sweep: list[str] = typer.Option([], "--sweep", help="key=lo:hi:step, e.g. quality.jitter_max=0.004:0.012:0.001"),
                 target: float = typer.Option(0.90, help="Gate G1 agreement target.")) -> None:
    """Compare keep/reject verdicts with labels; optionally sweep thresholds."""
    from rich.table import Table

    from .core.overrides import load_overrides
    from .core.workspace import Workspace
    from .eval import quality as ev

    ws = Workspace(project_dir, input_dir)
    lab = ev.load_labels(labels or ws.input_dir / "labels.yaml")
    st = _style(style, set_)
    rep = ev.evaluate(_load_index(ws), lab)
    colour = "green" if rep.agreement >= target else "red"
    console.print(f"[bold {colour}]agreement {rep.agreement:.1%}[/] ({rep.agree}/{rep.labelled}); target {target:.0%}"
                  f" · false keeps {rep.false_keeps} · false rejects {rep.false_rejects}"
                  + (f" · reasons right {rep.reason_agree}/{rep.reason_checked}" if rep.reason_checked else ""))
    if rep.missing:
        console.print(f"[yellow]{len(rep.missing)} labelled files not in the index[/]: {', '.join(rep.missing[:5])}")
    if rep.disagreements:
        t = Table(title="Disagreements")
        for col in ("file", "your label", "pipeline"):
            t.add_column(col)
        for row in rep.disagreements:
            t.add_row(*row)
        console.print(t)
    for spec in sweep:
        key, values = ev.parse_sweep(spec)
        t = Table(title=f"Sweep {key}")
        for col in ("value", "agreement", "false keeps", "false rejects"):
            t.add_column(col, justify="right")
        results = ev.sweep(ws, st, lab, key, values, load_overrides(ws.overrides_path))
        best = max(results, key=lambda r: (r[1].agreement, -r[1].false_keeps))
        for v, r in results:
            mark = " ◀ best" if (v, r) == best else ""
            t.add_row(f"{v:g}", f"{r.agreement:.1%}{mark}", str(r.false_keeps), str(r.false_rejects))
        console.print(t)
        console.print(f"set it with: --set {key}={best[0]:g}  (or edit config/default_style.yaml)")


STREAMS = ("detail_tour", "smart_montage")
StreamOpt = typer.Option("detail_tour", "--stream", help=f"Idea stream: {', '.join(STREAMS)}")


@app.command()
def plan(input_dir: Path = typer.Argument(..., exists=True, file_okay=False), project_dir: Path = ProjectDir,
         stream: str = StreamOpt, style: Path | None = StyleOpt, set_: list[str] = SetOpt,
         photo: list[str] = typer.Option([], "--photo", help="Photo(s) to tour (file name, path or id prefix).")) -> None:
    """Build edit_plan.json for a stream from the media index (no rendering)."""
    from .core.overrides import load_overrides
    from .core.workspace import Workspace
    from .streams.detail_tour import plan_detail_tour
    from .streams.smart_montage import plan_smart_montage

    if stream not in STREAMS:
        raise typer.BadParameter(f"unknown stream '{stream}'; choose from {', '.join(STREAMS)}")
    ws = Workspace(project_dir, input_dir)
    _load_index(ws)
    st, ov = _style(style, set_), load_overrides(ws.overrides_path)
    if stream == "detail_tour":
        p = plan_detail_tour(ws, st, ov, photos=photo or None, progress=console.print)
    else:
        if photo:
            raise typer.BadParameter("--photo applies to detail_tour; use overrides.yaml pin/ban for montages")
        p = plan_smart_montage(ws, st, ov, progress=console.print)
    console.print(f"[bold]{stream}[/]: {len(p.video_track)} item(s), {p.duration_f / p.meta.fps:.1f} s "
                  f"at {p.meta.width}x{p.meta.height}")
    for item in p.video_track:
        console.print(f"  {item.id}: {item.reason}")
    console.print(f"  plan: {ws.stream_dir(stream) / 'edit_plan.json'}")


def _render(input_dir: Path, project_dir: Path, stream: str, name: str, height: int | None, quality: int) -> None:
    from .core.workspace import Workspace
    from .renderers.render_plan import load_plan, render_plan, write_render_report

    ws = Workspace(project_dir, input_dir)
    plan_path = ws.stream_dir(stream) / "edit_plan.json"
    if not plan_path.exists():
        console.print(f"[red]no plan yet: run `ssshots plan {input_dir} --stream {stream}` first[/]")
        raise typer.Exit(1)
    p = load_plan(plan_path)
    out = ws.stream_dir(stream) / f"{name}.mp4"
    r = render_plan(ws, p, out, height=height, quality=quality, progress=console.print)
    report = write_render_report(p, r, ws.stream_dir(stream) / f"{name}_report.txt")
    worst = min((s.min_ratio for s in r.items.values()), default=1.0)
    budget = float(p.meta.params.get("min_native_ratio", 1.0)) * p.meta.height / r.height
    flag = "within budget" if worst >= budget - 1e-6 else "[yellow]below budget: rendering larger than planned[/]"
    console.print(f"[bold]{out}[/] ({r.width}x{r.height}) in {r.seconds:.1f}s; "
                  f"min master px per output px {worst:.2f} ({flag})")
    console.print(f"  report: {report}")


@app.command()
def preview(input_dir: Path = typer.Argument(..., exists=True, file_okay=False), project_dir: Path = ProjectDir,
            stream: str = StreamOpt) -> None:
    """Fast 540p render of the current plan."""
    _render(input_dir, project_dir, stream, "preview", 540, 23)


@app.command()
def render(input_dir: Path = typer.Argument(..., exists=True, file_okay=False), project_dir: Path = ProjectDir,
           stream: str = StreamOpt, quality: int = typer.Option(18, help="CRF/CQ: lower is better quality.")) -> None:
    """Full-resolution render of the current plan."""
    _render(input_dir, project_dir, stream, "final", None, quality)


@app.command()
def schema(out_dir: Path = typer.Option(Path("docs/schema"), help="Where to write JSON Schema files.")) -> None:
    """Export JSON Schemas for media_index and edit_plan."""
    from .core.schema import export_json_schemas

    for p in export_json_schemas(out_dir):
        console.print(f"wrote {p}")


if __name__ == "__main__":
    app()
