from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fixtures.make import make_all  # noqa: E402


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
