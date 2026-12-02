"""UI restructure: the Videos home knows whether each video is up to date, per video (overrides.yaml is shared)."""

from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from ssshots.ui.server import create_app


@pytest.fixture(scope="module")
def vapi(analyzed):
    ws, _, by = analyzed
    client = TestClient(create_app(ws.project_dir, [ws.input_dir]), base_url="http://127.0.0.1:8765", headers={"X-SSShots": "1"})
    backup = ws.overrides_path.read_text(encoding="utf-8") if ws.overrides_path.exists() else None
    yield client, ws, by, ws.out_dir.name
    if backup is None:
        ws.overrides_path.unlink(missing_ok=True)
    else:
        ws.overrides_path.write_text(backup, encoding="utf-8")


def _run(client, slug, kind, params):
    job = client.post("/api/jobs", json={"kind": kind, "slug": slug, "params": params}).json()
    t = time.time()
    while (j := client.get(f"/api/jobs/{job['id']}").json())["status"] not in ("done", "failed"):
        assert time.time() - t < 600
        time.sleep(0.3)
    assert j["status"] == "done", j.get("error")


def _cards(client, slug):
    return {v["stream"]: v for v in client.get(f"/api/{slug}/videos").json()}


def test_video_status_follows_only_the_edits_each_video_uses(vapi):
    client, ws, by, slug = vapi
    photo = next(a for a in by.values() if a.path == "detail_12mp.jpg")
    _run(client, slug, "plan", {"stream": "smart_montage", "set": {"target_duration_s": 20}})
    _run(client, slug, "plan", {"stream": "detail_tour", "photos": [photo.id[:12]]})
    c = _cards(client, slug)
    assert c["smart_montage"]["status"] == "stale" and c["smart_montage"]["edit"] == "#/edit/montage"
    assert c["smart_montage"]["plan_settings"]["set"] == {"target_duration_s": 20}  # cards re-plan with these
    assert c["detail_tour"]["photos"][0]["id"] == photo.id and c["detail_tour"]["edit"].endswith(photo.id)

    # a tour edit concerns only the tour; the montage stays as it was
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    spec = {"mode": "manual", "order": "keep", "frames": [{"box": [0, 0, 480, 270]}]}
    assert client.put(f"/api/{slug}/tour/{photo.id}", json={"spec": spec, "mtime": m}).status_code == 200
    c = _cards(client, slug)
    assert c["detail_tour"]["status"] == "edited" and c["smart_montage"]["status"] == "stale"

    # excluding a file concerns both videos
    m = client.get(f"/api/{slug}/overrides").json()["mtime"]
    other = next(a for a in by.values() if a.id != photo.id)
    client.post(f"/api/{slug}/overrides/ban", json={"value": other.id[:12], "present": True, "mtime": m})
    c = _cards(client, slug)
    assert c["smart_montage"]["status"] == "edited" and c["detail_tour"]["status"] == "edited"

    # re-planning takes the edits in; previewing brings the video up to date
    _run(client, slug, "plan", {"stream": "smart_montage", "set": {"target_duration_s": 20}})
    assert _cards(client, slug)["smart_montage"]["status"] == "stale"
    _run(client, slug, "preview", {"stream": "smart_montage"})
    c = _cards(client, slug)["smart_montage"]
    assert c["status"] == "previewed" and c["watch"] == "smart_montage/preview.mp4"


def test_frame_thumbnails_are_small(vapi):
    client, ws, by, slug = vapi
    photo = next(a for a in by.values() if a.kind.value == "image")
    q = {"cx": photo.width / 2, "cy": photo.height / 2, "w": photo.width / 2}
    big = Image.open(io.BytesIO(client.get(f"/api/{slug}/tour/{photo.id}/frame", params=q).content))
    small = Image.open(io.BytesIO(client.get(f"/api/{slug}/tour/{photo.id}/frame", params=q | {"thumb": True}).content))
    assert big.size == (960, 540) and max(small.size) <= 240
