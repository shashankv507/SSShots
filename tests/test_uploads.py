"""Photos and videos sent from the phone (PLAN_003 R4, gate U): resumable chunks, checks, no overwrites, then analysis."""

from __future__ import annotations

import functools
import hashlib
from collections import namedtuple
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ssshots.ui import remote, server, uploads
from ssshots.ui.jobs import JobManager

HOST = "laptop.tail1234.ts.net"
PORT = 8766
OWN = {"X-SSShots": "1"}


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "JobManager", functools.partial(JobManager, start=False))  # queue only, run nothing
    store = remote.RemoteStore(tmp_path / "state" / "remote.json")
    store.set("hosts", [HOST])
    store.set("upload_root", [str(tmp_path / "From phone")])
    app = server.create_app(tmp_path / "project", [], remote_port=PORT, store=store)
    phone = TestClient(app, base_url=f"https://{HOST}:{PORT}")
    phone.post("/api/login", json={"token": store.pair()}, headers=OWN).raise_for_status()
    S = namedtuple("S", "app phone store root")
    return S(app, phone, store, tmp_path / "From phone")


def new_project(s, name="Goa trip") -> str:
    r = s.phone.post("/api/uploads/project", json={"name": name}, headers=OWN)
    assert r.status_code == 200, r.text
    return r.json()["slug"]


def send(s, slug, data: bytes, name: str, *, chunk: int = 1 << 20, stop_after: int | None = None, modified=0) -> dict:
    r = s.phone.post(f"/api/{slug}/uploads", json={"name": name, "size": len(data), "modified": modified}, headers=OWN)
    assert r.status_code == 200, r.text
    uid, off, sent, res = r.json()["id"], r.json()["received"], 0, {}
    while off < len(data):
        if stop_after is not None and sent == stop_after:
            return {"stopped_at": off, "id": uid}
        r = s.phone.put(f"/api/{slug}/uploads/{uid}?offset={off}", content=data[off:off + chunk],
                        headers=OWN | {"Content-Type": "application/octet-stream"})
        assert r.status_code == 200, r.text
        res, off, sent = r.json(), r.json()["received"], sent + 1
    return res


def photo(media_dir: Path) -> bytes:
    return next(p for p in sorted(media_dir.rglob("*.jpg"))).read_bytes()


def test_interrupted_upload_resumes_and_matches(setup, media_dir):
    data = photo(media_dir)
    chunk = len(data) // 3 + 1  # three chunks
    slug = new_project(setup)
    first = send(setup, slug, data, "IMG_1.jpg", chunk=chunk, stop_after=2)
    assert first["stopped_at"] == 2 * chunk
    # the page reloads: the same file announced again continues at what the laptop has
    again = setup.phone.post(f"/api/{slug}/uploads", json={"name": "IMG_1.jpg", "size": len(data)}, headers=OWN).json()
    assert again["id"] == first["id"] and again["received"] == 2 * chunk
    # a chunk sent twice (the reply was lost) is refused with where to continue
    r = setup.phone.put(f"/api/{slug}/uploads/{first['id']}?offset=0", content=data[:chunk], headers=OWN)
    assert r.status_code == 409 and r.json()["received"] == 2 * chunk
    res = send(setup, slug, data, "IMG_1.jpg", chunk=chunk)
    assert res["done"] and res["status"] == "stored"
    kept = setup.root / "Goa trip" / "IMG_1.jpg"
    assert hashlib.sha1(kept.read_bytes()).hexdigest() == hashlib.sha1(data).hexdigest() == res["sha1"]
    assert not (setup.root / "Goa trip" / uploads.PARTIAL_DIR).exists()


def test_names_are_cleaned_and_stay_inside(setup, media_dir):
    slug = new_project(setup)
    for name, kept in [("..\\..\\evil.jpg", "evil.jpg"), ("../x/../../y.jpg", "y.jpg"), ("CON.jpg", "_CON.jpg"),
                       (".hidden.jpg", "hidden.jpg")]:
        res = send(setup, slug, photo(media_dir) + bytes(len(name)), name)  # (different bytes each: no duplicate)
        assert res["status"] == "stored" and res["name"] == kept and (setup.root / "Goa trip" / kept).is_file()
    assert {p.name for p in setup.root.parent.iterdir()} <= {"From phone", "project", "state"}
    assert [p.name for p in setup.root.iterdir()] == ["Goa trip"]


def test_wrong_content_and_kinds_are_refused(setup, media_dir):
    slug = new_project(setup)
    res = send(setup, slug, b"MZ\x90\x00" + b"\x00" * 5000, "holiday.jpg")  # a program renamed .jpg
    assert res["status"] == "refused" and not (setup.root / "Goa trip" / "holiday.jpg").exists()
    r = setup.phone.post(f"/api/{slug}/uploads", json={"name": "setup.exe", "size": 10}, headers=OWN)
    assert r.status_code == 415
    r = setup.phone.post(f"/api/{slug}/uploads", json={"name": "RAW_1.dng", "size": 10}, headers=OWN)
    assert r.status_code == 415 and "RAW" in r.json()["detail"]
    r = setup.phone.post(f"/api/{slug}/uploads", json={"name": "big.mp4", "size": uploads.MAX_FILE + 1}, headers=OWN)
    assert r.status_code == 400


def test_nothing_is_overwritten_and_duplicates_are_skipped(setup, media_dir):
    slug = new_project(setup)
    a = photo(media_dir)
    b = next(p for p in sorted(media_dir.rglob("*.jpg"))[1:]).read_bytes()
    assert send(setup, slug, a, "IMG.jpg")["name"] == "IMG.jpg"
    assert send(setup, slug, a, "IMG.jpg")["status"] == "duplicate"  # same file twice: stored once
    assert send(setup, slug, a, "other name.jpg") == {"received": len(a), "done": True, "status": "duplicate",
                                                       "name": "IMG.jpg"}
    res = send(setup, slug, b, "IMG.jpg")  # same name, different photo: kept alongside
    assert res["status"] == "stored" and res["name"] == "IMG (2).jpg"
    folder = setup.root / "Goa trip"
    assert (folder / "IMG.jpg").read_bytes() == a and (folder / "IMG (2).jpg").read_bytes() == b


def test_laptop_project_gets_a_from_phone_folder(setup, media_copy, media_dir):
    before = {p: p.read_bytes() for p in media_copy.rglob("*") if p.is_file()}
    setup.store.set("photo_roots", [str(media_copy.parent)])
    slug = setup.phone.post("/api/inputs", json={"path": str(media_copy)}, headers=OWN).json()["slug"]
    res = send(setup, slug, photo(media_dir), "IMG.jpg")
    assert res["status"] == "stored" and (media_copy / uploads.FROM_PHONE / "IMG.jpg").is_file()
    assert all(p.read_bytes() == b for p, b in before.items())  # the user's own files untouched


def test_full_disk_is_refused_before_writing(setup, media_dir, monkeypatch):
    slug = new_project(setup)
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(uploads.shutil, "disk_usage", lambda p: Usage(100, 100, uploads.KEEP_FREE + 10))
    r = setup.phone.post(f"/api/{slug}/uploads", json={"name": "clip.mp4", "size": 100}, headers=OWN)
    assert r.status_code == 507 and "space" in r.json()["detail"]
    assert not (setup.root / "Goa trip" / uploads.PARTIAL_DIR).exists()


def test_needs_sign_in(setup, media_dir):
    slug = new_project(setup)
    stranger = TestClient(setup.app, base_url=f"https://{HOST}:{PORT}")
    assert stranger.post("/api/uploads/project", json={"name": "x"}, headers=OWN).status_code == 401
    assert stranger.post(f"/api/{slug}/uploads", json={"name": "a.jpg", "size": 5}, headers=OWN).status_code == 401
    assert stranger.put(f"/api/{slug}/uploads/{'0' * 32}?offset=0", content=b"x", headers=OWN).status_code == 401
    assert setup.phone.put(f"/api/{slug}/uploads/{'0' * 32}?offset=0", content=b"x").status_code == 403  # not own page


def test_batch_end_queues_one_analysis(setup, media_dir):
    slug = new_project(setup)
    res = send(setup, slug, photo(media_dir), "IMG.jpg", modified=1_700_000_000_000)
    assert (setup.root / "Goa trip" / "IMG.jpg").stat().st_mtime == pytest.approx(1_700_000_000, abs=2)
    r = setup.phone.post(f"/api/{slug}/uploads/finish", json={"stored": [res["name"]]}, headers=OWN).json()
    assert r["job"]["kind"] == "analyze" and r["job"]["slug"] == slug and r["job"]["status"] == "queued"
    assert set(r["capture"]) <= {"IMG.jpg"}
    again = setup.phone.post(f"/api/{slug}/uploads/finish", json={"stored": [res["name"]]}, headers=OWN).json()
    assert again["job"]["id"] == r["job"]["id"]  # still waiting: not queued twice
    assert slug in [i["slug"] for i in setup.phone.get("/api/inputs").json()]  # listed before any analysis


def test_video_is_checked_and_kept(setup, media_dir):
    slug = new_project(setup)
    clip = next(p for p in sorted(media_dir.rglob("*.mp4")))
    res = send(setup, slug, clip.read_bytes(), clip.name, chunk=300_000)
    assert res["status"] == "stored" and (setup.root / "Goa trip" / clip.name).read_bytes() == clip.read_bytes()
    assert send(setup, slug, bytes(5000), "fake.mp4")["status"] == "refused"


def test_clean_name():
    assert uploads.clean_name("a/b\\c:d?.jpg") == "c_d_.jpg"
    assert uploads.clean_name("lpt1") == "_lpt1"
    assert uploads.clean_name("...") == "upload"
    assert len(uploads.clean_name("x" * 400 + ".jpg")) == 150 and uploads.clean_name("x" * 400 + ".jpg").endswith(".jpg")
