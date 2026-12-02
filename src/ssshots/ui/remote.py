"""Phone access (PLAN_003 R1): who is calling, the phone's login, its sessions, and what a phone may do.

Two locks: Tailscale (a private network) and this login. `ssshots ui --remote` serves the same app on a second port,
on 127.0.0.1 only, for Tailscale Serve to publish; every request on that port is a phone request. Requests on the
laptop's own port are local only when they come from this computer's own browser: addressed to 127.0.0.1/localhost and
without the headers a proxy adds (if Serve is pointed at the wrong port, its requests still count as remote).

The pairing token and the sessions are kept outside the project (%LOCALAPPDATA%\\SSShots\\remote.json, or
$SSSHOTS_REMOTE_DIR), as SHA-256 hashes only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..core.io import atomic_write_text

COOKIE = "ssshots_session"
SESSION_DAYS = 30
REFRESH_S = 3600  # a session's expiry moves forward at most once an hour (fewer writes)
FAIL_LIMIT, FAIL_WINDOW_S = 5, 15 * 60  # wrong tokens allowed per window, then a wait
LOCAL_NAMES = frozenset({"127.0.0.1", "localhost", "::1"})
PROXY_HEADERS = ("tailscale-user-login", "tailscale-user-name", "x-forwarded-for", "x-forwarded-host", "forwarded")
OPEN_PATHS = frozenset({"/login.html", "/login.js", "/style.css", "/api/login", "/api/session",
                        "/manifest.webmanifest", "/icon-192.png", "/icon-512.png"})  # (browsers fetch these without the cookie)
LAPTOP_ONLY = ("/api/fs", "/api/remote", "/api/docs", "/openapi.json")  # prefixes refused to a phone
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def state_dir() -> Path:
    if os.environ.get("SSSHOTS_REMOTE_DIR"):
        return Path(os.environ["SSSHOTS_REMOTE_DIR"])
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SSShots"


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def hostname(host_header: str | None) -> str:
    """'name:port' or '[::1]:port' -> 'name' / '::1', lower case."""
    h = (host_header or "").strip().lower()
    if h.startswith("["):
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def device_name(user_agent: str) -> str:
    ua = user_agent or ""
    system = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                                  ("Mac OS", "Mac"), ("Linux", "Linux")) if k in ua), "Unknown device")
    browser = next((n for k, n in (("SamsungBrowser", "Samsung Internet"), ("Edg/", "Edge"), ("Firefox", "Firefox"),
                                   ("Chrome", "Chrome"), ("Safari", "Safari")) if k in ua), "browser")
    return f"{system} · {browser}"


def inside(path: Path, roots: list[str]) -> bool:
    try:
        p = path.resolve()
    except OSError:
        return False
    for r in roots:
        root = Path(r).resolve()
        if p == root or root in p.parents:
            return True
    return False


class TooManyAttempts(Exception):
    def __init__(self, wait_s: int):
        super().__init__(f"Too many wrong attempts: try again in {max(1, wait_s // 60)} min")
        self.wait_s = wait_s


class RemoteStore:
    """remote.json: the pairing token's hash, sessions (by hash of their cookie), and phone-access settings."""

    def __init__(self, path: Path | None = None):
        self.path = path or state_dir() / "remote.json"
        self._lock = threading.Lock()
        self._fails: list[float] = []

    # --- file -----------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            d = {}
        d.setdefault("sessions", {})
        d.setdefault("hosts", [])
        d.setdefault("photo_roots", [])
        d.setdefault("allowed_logins", [])
        d.setdefault("upload_root", "")
        return d

    def _save(self, d: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(d, indent=1))

    def settings(self) -> dict[str, Any]:
        d = self._load()
        from .uploads import default_root

        return {k: d[k] for k in ("hosts", "photo_roots", "allowed_logins")} | {
            "upload_root": d["upload_root"] or str(default_root()),
            "paired": bool(d.get("token_sha")), "token_created": d.get("token_created")}

    def set(self, key: str, values: list[str]) -> None:
        """`upload_root` takes one folder (none: the default); the others are lists."""
        if key not in ("hosts", "photo_roots", "allowed_logins", "upload_root"):
            raise ValueError(key)
        clean = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        with self._lock:
            d = self._load()
            d[key] = (clean[0] if clean else "") if key == "upload_root" else clean
            self._save(d)

    # --- pairing ----------------------------------------------------------------------------------
    def pair(self) -> str:
        """A new token (shown once). Phones already signed in stay signed in; the previous token stops working."""
        token = secrets.token_urlsafe(24)
        with self._lock:
            d = self._load()
            d["token_sha"], d["token_created"] = _sha(token), _iso(_now())
            self._save(d)
        return token

    def reset(self) -> None:
        """Sign every phone out and forget the token: nothing can sign in until a new pairing."""
        with self._lock:
            d = self._load()
            d.pop("token_sha", None)
            d.pop("token_created", None)
            d["sessions"] = {}
            self._save(d)

    # --- sessions ----------------------------------------------------------------------------------
    def login(self, token: str, user_agent: str = "") -> str:
        """The new session's cookie value. Raises TooManyAttempts, or PermissionError for a wrong token."""
        now = time.monotonic()
        with self._lock:
            self._fails = [t for t in self._fails if now - t < FAIL_WINDOW_S]
            if len(self._fails) >= FAIL_LIMIT:
                raise TooManyAttempts(int(FAIL_WINDOW_S - (now - self._fails[0])) + 1)
            d = self._load()
            good = d.get("token_sha")
            if not token or not good or not hmac.compare_digest(_sha(token), good):
                self._fails.append(now)
                raise PermissionError("That code isn't right")
            self._fails.clear()
            value = secrets.token_urlsafe(32)
            t = _now()
            d["sessions"][_sha(value)] = {"created": _iso(t), "last_used": _iso(t),
                                         "expires": _iso(t + timedelta(days=SESSION_DAYS)),
                                         "device": device_name(user_agent)}
            self._save(d)
        return value

    def check(self, value: str | None) -> tuple[bool, bool]:
        """(valid, refreshed): refreshed means the expiry moved forward, so the cookie should be sent again."""
        if not value:
            return False, False
        key = _sha(value)
        with self._lock:
            d = self._load()
            s = d["sessions"].get(key)
            if s is None:
                return False, False
            t = _now()
            if datetime.fromisoformat(s["expires"]) <= t:
                del d["sessions"][key]
                self._save(d)
                return False, False
            if (t - datetime.fromisoformat(s["last_used"])).total_seconds() < REFRESH_S:
                return True, False
            s["last_used"], s["expires"] = _iso(t), _iso(t + timedelta(days=SESSION_DAYS))
            self._save(d)
        return True, True

    def logout(self, value: str | None) -> None:
        if value:
            self.revoke(_sha(value)[:12])

    def sessions(self) -> list[dict]:
        d = self._load()
        t = _now()
        return [{"id": k[:12], **v} for k, v in d["sessions"].items() if datetime.fromisoformat(v["expires"]) > t]

    def revoke(self, session_id: str) -> bool:
        with self._lock:
            d = self._load()
            keys = [k for k in d["sessions"] if k[:12] == session_id]
            for k in keys:
                del d["sessions"][k]
            if keys:
                self._save(d)
        return bool(keys)


def tailscale_name() -> str | None:
    """This laptop's name in the tailnet (e.g. laptop.tail1234.ts.net), if Tailscale is installed and running."""
    exe = shutil.which("tailscale") or next(
        (str(p) for p in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe",)
         if p.exists()), None)
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=10, check=True).stdout
        return (json.loads(out).get("Self", {}).get("DNSName") or "").rstrip(".") or None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def qr_svg(text: str) -> str:
    import io

    import segno

    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=6, border=4, dark="#000", light="#fff", xmldecl=False,
                                     svgns=True, nl=False)
    return buf.getvalue().decode("utf-8")
