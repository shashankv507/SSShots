"""Phone access (PLAN_003 R1, gate S): allowed addresses, requests only from SSShots' own page, the phone's login,
sessions, and what a phone may not do."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ssshots.ui import remote
from ssshots.ui.server import create_app

HOST = "laptop.tail1234.ts.net"
PORT = 8766
OWN = {"X-SSShots": "1"}


@pytest.fixture()
def setup(tmp_path):
    store = remote.RemoteStore(tmp_path / "state" / "remote.json")
    store.set("hosts", [HOST])
    app = create_app(tmp_path / "project", [], remote_port=PORT, store=store)
    local = TestClient(app, base_url="http://127.0.0.1:8765")
    phone = TestClient(app, base_url=f"https://{HOST}:{PORT}")  # as Tailscale Serve forwards it

    def sign_in() -> TestClient:
        token = store.pair()
        r = phone.post("/api/login", json={"token": token}, headers=OWN)
        assert r.status_code == 200, r.text
        return phone

    return store, app, local, phone, sign_in


def test_unknown_address_is_refused(setup):
    store, app, local, phone, _ = setup
    assert local.get("/api/inputs").status_code == 200
    assert local.get("/api/inputs", headers={"host": "evil.example:8765"}).status_code == 400  # DNS rebinding
    assert phone.get("/api/inputs", headers={"host": f"evil.example:{PORT}"}).status_code == 400


def test_changes_only_from_ssshots_own_page(setup):
    store, app, local, phone, _ = setup
    body = {"text": "look for doors"}
    assert local.put("/api/directions/doors", json=body).status_code == 403  # no X-SSShots: e.g. a plain form post
    assert local.put("/api/directions/doors", json=body, headers=OWN | {"origin": "https://evil.example"}).status_code == 403
    assert local.put("/api/directions/doors", json=body, headers=OWN | {"sec-fetch-site": "cross-site"}).status_code == 403
    assert local.put("/api/directions/doors", json=body, headers=OWN | {"origin": "http://127.0.0.1:8765"}).status_code == 200
    assert local.get("/api/directions").status_code == 200  # reading needs no header


def test_laptop_needs_no_login(setup):
    store, app, local, phone, _ = setup
    assert local.get("/api/session").json() == {"remote": False, "signed_in": True}
    assert local.get("/").status_code == 200


def test_phone_must_sign_in_everywhere(setup):
    store, app, local, phone, sign_in = setup
    paths = [r.path for r in app.routes if getattr(r, "methods", None) and "GET" in r.methods
             and r.path.startswith("/api/") and r.path not in remote.OPEN_PATHS]
    assert len(paths) > 30
    for p in paths:
        url = p.replace("{slug}", "x").replace("{asset_id}", "y").replace("{stream}", "detail_tour").replace(
            "{job_id}", "j1").replace("{run_id}", "r").replace("{name}", "n").replace("{level}", "1").replace("{tile}", "0_0.jpg")
        assert phone.get(url).status_code in (401, 403), url  # (403: laptop-only pages)
    assert phone.post("/api/jobs", json={"kind": "doctor"}, headers=OWN).status_code == 401
    r = phone.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login.html"
    assert phone.get("/login.html").status_code == 200 and phone.get("/login.js").status_code == 200
    assert phone.get("/api/session").json() == {"remote": True, "signed_in": False}
    sign_in()
    assert phone.get("/api/session").json() == {"remote": True, "signed_in": True}
    assert phone.get("/api/inputs").status_code == 200
    assert phone.get("/").status_code == 200


def test_session_cookie_is_locked_down(setup):
    store, app, local, phone, _ = setup
    r = phone.post("/api/login", json={"token": store.pair()}, headers=OWN)
    c = r.headers["set-cookie"].lower()
    for part in ("httponly", "secure", "samesite=strict", "max-age=2592000", "path=/"):
        assert part in c


def test_wrong_codes_then_a_wait(setup):
    store, app, local, phone, _ = setup
    token = store.pair()
    for _ in range(remote.FAIL_LIMIT):
        assert phone.post("/api/login", json={"token": "guess"}, headers=OWN).status_code == 401
    r = phone.post("/api/login", json={"token": token}, headers=OWN)  # even the right one must wait now
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


def test_reset_signs_every_phone_out(setup):
    store, app, local, phone, sign_in = setup
    sign_in()
    assert phone.get("/api/inputs").status_code == 200
    assert local.post("/api/remote/reset", json={}, headers=OWN).status_code == 200
    assert phone.get("/api/inputs").status_code == 401
    assert store.settings()["paired"] is False


def test_signing_out_one_phone(setup):
    store, app, local, phone, sign_in = setup
    sign_in()
    sessions = local.get("/api/remote").json()["sessions"]
    assert len(sessions) == 1 and sessions[0]["device"]
    assert local.delete(f"/api/remote/sessions/{sessions[0]['id']}", headers=OWN).status_code == 200
    assert phone.get("/api/inputs").status_code == 401


def test_new_pairing_code_keeps_phones_in(setup):
    store, app, local, phone, sign_in = setup
    sign_in()
    old = store.pair()
    store.pair()
    assert phone.get("/api/inputs").status_code == 200
    other = TestClient(app, base_url=f"https://{HOST}:{PORT}")
    assert other.post("/api/login", json={"token": old}, headers=OWN).status_code == 401


def test_sign_out(setup):
    store, app, local, phone, sign_in = setup
    sign_in()
    assert phone.post("/api/logout", json={}, headers=OWN).status_code == 200
    assert phone.get("/api/inputs").status_code == 401
    assert store.sessions() == []


def test_only_hashes_are_stored(setup):
    store, app, local, phone, sign_in = setup
    token = store.pair()
    r = phone.post("/api/login", json={"token": token}, headers=OWN)
    text = store.path.read_text(encoding="utf-8")
    assert token not in text and phone.cookies[remote.COOKIE] not in text


def test_phone_cannot_browse_the_laptop(setup, tmp_path):
    store, app, local, phone, sign_in = setup
    sign_in()
    for p in ("/api/fs", "/api/remote", "/api/docs", "/openapi.json"):
        assert phone.get(p).status_code == 403, p
    for p in ("/api/fs/pick", "/api/remote/pair", "/api/remote/reset"):
        assert phone.post(p, json={}, headers=OWN).status_code == 403, p
    photos = tmp_path / "Pictures" / "Trip"
    photos.mkdir(parents=True)
    other = tmp_path / "Private"
    other.mkdir()
    assert phone.post("/api/inputs", json={"path": str(photos)}, headers=OWN).status_code == 403  # no roots yet
    store.set("photo_roots", [str(tmp_path / "Pictures")])
    assert phone.post("/api/inputs", json={"path": str(photos)}, headers=OWN).status_code == 200
    assert phone.post("/api/inputs", json={"path": str(other)}, headers=OWN).status_code == 403
    assert phone.post("/api/inputs", json={"path": str(photos / ".." / ".." / "Private")}, headers=OWN).status_code == 403
    assert local.post("/api/inputs", json={"path": str(other)}, headers=OWN).status_code == 200  # the laptop can


def test_phone_jobs_use_only_project_files(setup, tmp_path):
    store, app, local, phone, sign_in = setup
    sign_in()
    submitted = []
    app.state.jobs.submit = lambda kind, slug, params: submitted.append(params) or type("J", (), {"public": lambda self: {}})()
    for params in ({"style": "C:/Windows/win.ini"}, {"style": "../../outside.yaml"}, {"set": {"music": "C:/Users/x/secret.mp3"}}):
        r = phone.post("/api/jobs", json={"kind": "doctor", "params": params}, headers=OWN)
        assert r.status_code == 403, params
    assert phone.post("/api/jobs", json={"kind": "doctor", "params": {"set": {"music": "music/a.mp3"}}}, headers=OWN).status_code == 200
    assert submitted == [{"set": {"music": "music/a.mp3"}}]  # only the allowed one reached the queue


def test_proxy_on_the_laptops_port_still_counts_as_a_phone(tmp_path):
    """If Tailscale Serve is pointed at the laptop's own port by mistake, its requests still need the login."""
    store = remote.RemoteStore(tmp_path / "remote.json")
    store.set("hosts", [HOST])
    on = TestClient(create_app(tmp_path, [], remote_port=PORT, store=store), base_url=f"https://{HOST}:8765")
    assert on.get("/api/inputs", headers={"x-forwarded-for": "100.1.2.3"}).status_code == 401
    off = TestClient(create_app(tmp_path, [], store=store), base_url="http://127.0.0.1:8765")
    r = off.get("/api/inputs", headers={"tailscale-user-login": "me@example.com"})
    assert r.status_code == 403 and "off" in r.json()["detail"]


def test_only_allowed_tailscale_accounts(setup):
    store, app, local, phone, sign_in = setup
    sign_in()
    store.set("allowed_logins", ["me@example.com"])
    assert phone.get("/api/inputs").status_code == 403
    assert phone.get("/api/inputs", headers={"tailscale-user-login": "me@example.com"}).status_code == 200


def test_pairing_link_and_qr(setup):
    store, app, local, phone, _ = setup
    r = local.post("/api/remote/pair", json={}, headers=OWN).json()
    assert r["url"] == f"https://{HOST}/login.html#t={r['token']}" and r["qr"].startswith("<svg")
    assert len(r["token"]) >= 32


def test_device_names():
    ua = ("Mozilla/5.0 (Linux; Android 15; SM-S938B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/28.0 "
          "Chrome/130.0.0.0 Mobile Safari/537.36")
    assert remote.device_name(ua) == "Android · Samsung Internet"
    assert remote.hostname("[::1]:8765") == "::1" and remote.hostname("Laptop.ts.net:443") == "laptop.ts.net"


def test_phone_batches_use_only_project_files(setup):
    store, app, local, phone, sign_in = setup
    sign_in()
    app.state.jobs.submit = lambda *a, **k: pytest.fail("nothing may be queued")
    r = phone.post("/api/jobs/batch", json={"jobs": [{"kind": "doctor"}, {"kind": "doctor", "params": {"style": "C:/x.yaml"}}]},
                   headers=OWN)
    assert r.status_code == 403


def test_home_screen_files_open_before_sign_in(setup):
    """Browsers fetch the web app manifest and its icons without the cookie: only these extra files are open."""
    store, app, local, phone, _ = setup
    r = phone.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    assert r.json()["start_url"] == "/" and r.json()["display"] == "standalone"
    for icon in ("/icon-192.png", "/icon-512.png"):
        r = phone.get(icon)
        assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert phone.get("/app.js", follow_redirects=False).status_code == 303 and phone.get("/index.html", follow_redirects=False).status_code == 303
