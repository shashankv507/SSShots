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


@app.command()
def schema(out_dir: Path = typer.Option(Path("docs/schema"), help="Where to write JSON Schema files.")) -> None:
    """Export JSON Schemas for media_index and edit_plan."""
    from .core.schema import export_json_schemas

    for p in export_json_schemas(out_dir):
        console.print(f"wrote {p}")


if __name__ == "__main__":
    app()
