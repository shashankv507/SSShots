"""Command-line entry point."""

from __future__ import annotations

from pathlib import Path

import typer

app = typer.Typer(help="Local AI-assisted travel photo & video pipeline.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """SSShots pipeline."""


@app.command()
def doctor(project_dir: Path = typer.Option(Path.cwd(), help="Project root (holds .cache/).")) -> None:
    """Check tools, codecs, filters, GPU and Python packages."""
    from .doctor import run_doctor

    raise typer.Exit(run_doctor(project_dir))


if __name__ == "__main__":
    app()
