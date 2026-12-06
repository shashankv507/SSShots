from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
# the upright detector (an 87 MB model) stays off in tests unless a test turns it on (test_orientation.py)
os.environ.setdefault("SSSHOTS_UPRIGHT_MODEL", "off")

from fixtures.make import make_all  # noqa: E402

from ssshots.core.config import load_style  # noqa: E402
from ssshots.core.workspace import Workspace  # noqa: E402
from ssshots.ingest.analyze import analyze  # noqa: E402



@pytest.fixture(autouse=True)
def _remote_state(tmp_path_factory, monkeypatch):
    """Phone-access state (tokens, sessions) and phone uploads go to temporary folders, never the user's own."""
    monkeypatch.setenv("SSSHOTS_REMOTE_DIR", str(tmp_path_factory.mktemp("remote")))
    monkeypatch.setenv("SSSHOTS_UPLOAD_ROOT", str(tmp_path_factory.mktemp("from_phone")))


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory) -> Path:
    """Read-only synthetic media folder, built once per test session."""
    return make_all(tmp_path_factory.mktemp("media"))


@pytest.fixture
def media_copy(media_dir, tmp_path) -> Path:
    """A private, mutable copy of the synthetic media folder."""
    dst = tmp_path / "trip"
    shutil.copytree(media_dir, dst)
    return dst


@pytest.fixture(scope="session")
def analyzed(media_dir: Path, tmp_path_factory):
    """(workspace, AnalyzeResult, {path: Asset}) for the synthetic media, analyzed once per session."""
    ws = Workspace(tmp_path_factory.mktemp("project"), media_dir)
    result = analyze(ws, load_style())
    return ws, result, {a.path: a for a in result.index.assets}
