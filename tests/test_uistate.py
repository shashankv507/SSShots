"""Editor state kept on the laptop (PLAN_003 R3): the same tray, versions and tour on every device."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ssshots.core.workspace import Workspace
from ssshots.ui import uistate
from ssshots.ui.server import create_app

PHOTO = "8b16310ce510aa"


@pytest.fixture()
def client(tmp_path):
    trip = tmp_path / "trip"
    trip.mkdir()
    ws = Workspace(tmp_path / "project", trip)
    c = TestClient(create_app(ws.project_dir, [trip]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    return c, ws, ws.out_dir.name


def test_saved_on_the_laptop_and_read_back(client):
    c, ws, slug = client
    tray = [{"id": "a1", "box": [1, 2, 3, 4], "label": "door"}]
    for key, value in ((f"photo.{PHOTO}.tray", tray), ("tour_set", [PHOTO]), ("direction", "Overlooked details"),
                       (f"photo.{PHOTO}.versions.Overlooked details", {"versions": [], "model": "m"}),
                       (f"photo.{PHOTO}.versions.Mood & light (2)", {"versions": [1]})):
        assert c.put(f"/api/{slug}/uistate/{key}", json={"value": value}).status_code == 200, key
    got = c.get(f"/api/{slug}/uistate", params={"keys": "tour_set,direction", "prefix": f"photo.{PHOTO}."}).json()
    assert got["tour_set"] == [PHOTO] and got["direction"] == "Overlooked details"
    assert got[f"photo.{PHOTO}.tray"] == tray and got[f"photo.{PHOTO}.versions.Mood & light (2)"] == {"versions": [1]}
    assert (ws.out_dir / "ui_state" / f"photo.{PHOTO}.tray.json").exists()
    other = c.get(f"/api/{slug}/uistate", params={"prefix": "photo.abcdef."}).json()
    assert other == {}  # another photo's items aren't included


def test_only_known_items(client):
    c, ws, slug = client
    for key in ("../../evil", "photo.xyz.tray", "photo..tray", "settings", "photo.abcdef.tray.json", "CON",
                f"photo.{PHOTO}.versions.", f"photo.{PHOTO}.versions.a/b", f"photo.{PHOTO}.versions.x" + "y" * 60):
        assert c.put(f"/api/{slug}/uistate/{key}", json={"value": 1}).status_code in (400, 404, 405), key
    assert c.get(f"/api/{slug}/uistate", params={"prefix": "../"}).status_code == 400
    assert c.get(f"/api/{slug}/uistate", params={"keys": "nope"}).status_code == 400
    assert not (ws.out_dir / "ui_state").exists() or not [p for p in (ws.out_dir / "ui_state").iterdir() if "evil" in p.name]


def test_size_limit(client, monkeypatch):
    c, ws, slug = client
    monkeypatch.setattr(uistate, "MAX_BYTES", 100)
    assert c.put(f"/api/{slug}/uistate/tour_set", json={"value": ["x" * 200]}).status_code == 400


def test_changes_need_ssshots_own_page(client):
    c, ws, slug = client
    plain = TestClient(c.app, base_url="http://127.0.0.1:8765")
    assert plain.put(f"/api/{slug}/uistate/tour_set", json={"value": []}).status_code == 403
