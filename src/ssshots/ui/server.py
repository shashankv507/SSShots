"""FastAPI app for the local UI (PLAN_002 UI-1). Listens on 127.0.0.1 only (see `ssshots ui`); with phone access on,
also on a second 127.0.0.1 port that Tailscale Serve publishes to the user's phone (PLAN_003, see `remote`).

Read side: the pipeline's own files (media index, windows/audio/rois, decision logs, run records,
plans, renders, cache entries). Write side: only overrides.yaml and labels.yaml (via `edits`), and
pipeline runs via the job queue (which go through `ssshots.ops`, like the CLI).
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from ..analyzers import audio_tags, photo_quality
from ..core.config import load_style
from ..core.decisions import read_decisions
from ..core.io import read_json
from ..core.overrides import load_overrides
from ..core.runs import list_runs
from ..core.schema import MediaIndex, MediaKind
from ..core.workspace import Workspace
from ..ingest import proxies
from . import edits, folders, remote, studio, tune, uistate, uploads
from ..social import post
from .jobs import FINISHED, KINDS, JobManager

STATIC = Path(__file__).parent / "static"
mimetypes.add_type("application/manifest+json", ".webmanifest")
STREAMS = ("detail_tour", "smart_montage")


class Registry:
    """Input folders known to the UI: given on the command line, added in the UI, or found under out/."""

    def __init__(self, project_dir: Path, inputs: list[Path], extra=None):
        """`extra`: a callable giving more project folders (those made from the phone), also before analysis."""
        self.project_dir = project_dir.resolve()
        self._explicit = [p.resolve() for p in inputs]
        self._extra = extra or (lambda: [])

    def all(self) -> dict[str, Workspace]:
        found: dict[str, Workspace] = {}
        for p in self._explicit:
            ws = Workspace(self.project_dir, p)
            found[ws.out_dir.name] = ws
        for p in self._extra():
            ws = Workspace(self.project_dir, p)
            found.setdefault(ws.out_dir.name, ws)
        for assets in sorted((self.project_dir / "out").glob("*/media_index/assets.json")):
            try:
                input_dir = Path(read_json(assets)["input_dir"])
            except Exception:  # noqa: BLE001 - skip unreadable/legacy indexes
                continue
            ws = Workspace(self.project_dir, input_dir)
            if ws.out_dir == assets.parent.parent:
                found.setdefault(ws.out_dir.name, ws)
        return found

    def add(self, path: Path) -> Workspace:
        path = path.resolve()
        if not path.is_dir():
            raise ValueError(f"not a folder: {path}")
        if path not in self._explicit:
            self._explicit.append(path)
        return Workspace(self.project_dir, path)

    def get(self, slug: str) -> Workspace:
        ws = self.all().get(slug)
        if ws is None:
            raise HTTPException(404, f"unknown input '{slug}'")
        return ws


def _index(ws: Workspace) -> MediaIndex | None:
    return MediaIndex.model_validate(read_json(ws.assets_path)) if ws.assets_path.exists() else None


def _json_or_none(p: Path):
    return read_json(p) if p.exists() else None


def _inside(base: Path, rel: str) -> Path:
    p = (base / rel).resolve()
    if base.resolve() not in p.parents and p != base.resolve():
        raise HTTPException(400, "path outside the output folder")
    if not p.is_file():
        raise HTTPException(404, "no such file")
    return p


def _set_cookie(response: Response, value: str) -> None:
    response.set_cookie(remote.COOKIE, value, max_age=remote.SESSION_DAYS * 86400, path="/", httponly=True, secure=True,
                        samesite="strict")


def _is_remote(request: Request) -> bool:
    return bool(getattr(request.state, "remote", True))  # (set by the guard; if it's missing, assume the stricter case)


def create_app(project_dir: Path, inputs: list[Path] | None = None, *, remote_port: int | None = None,
               store: remote.RemoteStore | None = None) -> FastAPI:
    """`remote_port`: the port Tailscale Serve forwards to (phone access on); None: phone access off."""
    store = store or remote.RemoteStore()

    def upload_root() -> Path:
        return Path(store.settings()["upload_root"])

    def phone_projects() -> list[Path]:
        root = upload_root()
        try:
            return sorted(d for d in root.iterdir() if d.is_dir() and not d.name.startswith("."))
        except OSError:
            return []

    reg = Registry(project_dir, inputs or [], extra=phone_projects)
    jobs = JobManager(reg.project_dir, reg.get)
    up = uploads.Uploads()
    app = FastAPI(title="SSShots", docs_url="/api/docs", redoc_url=None)
    app.state.registry, app.state.jobs, app.state.remote_store, app.state.remote_port = reg, jobs, store, remote_port

    def deny(status: int, msg: str) -> JSONResponse:
        return JSONResponse(status_code=status, content={"detail": msg})

    # --- the two locks' app side: allowed addresses, requests from SSShots' own page, the phone's login -----------
    @app.middleware("http")
    async def guard(request: Request, call_next):
        h = request.headers
        server = request.scope.get("server") or (None, None)
        is_remote = (remote_port is not None and server[1] == remote_port) or any(k in h for k in remote.PROXY_HEADERS)
        settings = store.settings() if is_remote else None
        allowed = set(remote.LOCAL_NAMES) | ({x.lower() for x in settings["hosts"]} if settings else set())
        if remote.hostname(h.get("host")) not in allowed:  # also stops web pages reaching the app by DNS rebinding
            return deny(400, "SSShots doesn't answer to this address")
        if request.method not in remote.SAFE_METHODS:  # changes only from SSShots' own page (no cross-site requests)
            origin = h.get("origin")
            if (h.get("x-ssshots") != "1" or h.get("sec-fetch-site") == "cross-site"
                    or (origin is not None and remote.hostname(urlsplit(origin).netloc) not in allowed)):
                return deny(403, "Refused: this request didn't come from SSShots' own page")
        request.state.remote = is_remote
        if not is_remote:
            return await call_next(request)
        if remote_port is None:
            return deny(403, "Phone access is off: start SSShots with  ssshots ui --remote")
        path = request.url.path
        logins = {x.lower() for x in settings["allowed_logins"]}
        if logins and h.get("tailscale-user-login", "").lower() not in logins:
            return deny(403, "This Tailscale account isn't allowed")
        if any(path == p or path.startswith(p + "/") for p in remote.LAPTOP_ONLY):
            return deny(403, "This can only be done on the laptop")
        refresh = None
        if path not in remote.OPEN_PATHS:
            ok, refreshed = store.check(request.cookies.get(remote.COOKIE))
            if not ok:
                return deny(401, "Sign in first") if path.startswith("/api/") else RedirectResponse("/login.html", 303)
            refresh = request.cookies.get(remote.COOKIE) if refreshed else None
        response = await call_next(request)
        if refresh:
            _set_cookie(response, refresh)
        return response

    @app.get("/api/session")
    def session(request: Request) -> dict:
        if not _is_remote(request):
            return {"remote": False, "signed_in": True}
        return {"remote": True, "signed_in": store.check(request.cookies.get(remote.COOKIE))[0]}

    @app.post("/api/login")
    def login(request: Request, body: dict = Body(...)):
        if not _is_remote(request):
            return {"signed_in": True}
        try:
            value = store.login(str(body.get("token") or ""), request.headers.get("user-agent", ""))
        except remote.TooManyAttempts as e:
            raise HTTPException(429, str(e), headers={"Retry-After": str(e.wait_s)}) from e
        except PermissionError as e:
            raise HTTPException(401, str(e)) from e
        r = JSONResponse({"signed_in": True})
        _set_cookie(r, value)
        return r

    @app.post("/api/logout")
    def logout(request: Request):
        store.logout(request.cookies.get(remote.COOKIE))
        r = JSONResponse({"signed_in": False})
        r.delete_cookie(remote.COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return r

    # --- phone access settings (laptop only: the guard refuses /api/remote to a phone) ---------------------------
    @app.get("/api/remote")
    def remote_info() -> dict:
        s = store.settings()
        return s | {"enabled": remote_port is not None, "port": remote_port, "sessions": store.sessions(),
                    "url": f"https://{s['hosts'][0]}/" if s["hosts"] else None}

    @app.post("/api/remote/pair")
    def remote_pair() -> dict:
        token, hosts = store.pair(), store.settings()["hosts"]
        url = f"https://{hosts[0]}/login.html#t={token}" if hosts else None
        return {"token": token, "url": url, "qr": remote.qr_svg(url or token)}

    @app.post("/api/remote/reset")
    def remote_reset() -> dict:
        store.reset()
        return {"signed_out": True}

    @app.delete("/api/remote/sessions/{session_id}")
    def remote_revoke(session_id: str) -> dict:
        if not store.revoke(session_id):
            raise HTTPException(404, "No such phone session")
        return {"signed_out": session_id}

    @app.put("/api/remote/{key}")
    def remote_set(key: str, body: dict = Body(...)) -> dict:
        values = [str(v) for v in body.get("values") or []]
        if key == "upload_root" and values and values[0].strip():
            p = Path(values[0].strip())
            if not p.is_absolute() or not (p.is_dir() or p.parent.is_dir()):
                raise HTTPException(400, f"Not a folder (or a new folder in an existing one): {p}")
        if key == "photo_roots":
            bad = [v for v in values if v.strip() and not Path(v.strip()).is_dir()]
            if bad:
                raise HTTPException(400, f"Not a folder: {bad[0]}")
        try:
            store.set(key, values)
        except ValueError as e:
            raise HTTPException(404, "unknown setting") from e
        return store.settings()

    def phone_paths_ok(request: Request, slug: str, params: dict) -> None:
        """A phone may only point jobs at files inside SSShots' own folders (no other files on the laptop)."""
        if not _is_remote(request):
            return
        ws = reg.get(slug) if slug else None
        here = [str(reg.project_dir)] + ([str(ws.input_dir)] if ws else [])
        sets = params.get("set") if isinstance(params.get("set"), dict) else {}
        checks = [(params.get("style"), [str(reg.project_dir / "config")]), (params.get("labels"), here),
                  (sets.get("music"), here)]
        for value, roots in checks:
            if value and not remote.inside(Path(str(value)) if Path(str(value)).is_absolute() else reg.project_dir / str(value), roots):
                raise HTTPException(403, "From the phone, only files inside the project can be used")

    # --- inputs, config, status -------------------------------------------------------------
    @app.get("/api/inputs")
    def inputs_list() -> list[dict]:
        out = []
        for slug, ws in reg.all().items():
            idx = _index(ws)
            runs = list_runs(ws.out_dir / "runs", limit=1)
            out.append({"slug": slug, "input_dir": str(ws.input_dir), "analyzed": idx is not None,
                        "assets": len(idx.assets) if idx else 0,
                        "kept": sum(a.verdict == "keep" for a in idx.assets) if idx else 0,
                        "last_run": runs[0] if runs else None,
                        "streams": [s for s in STREAMS if (ws.stream_dir(s) / "edit_plan.json").exists()]})
        return out

    @app.post("/api/inputs")
    def inputs_add(request: Request, path: str = Body(..., embed=True)) -> dict:
        s = store.settings()
        if _is_remote(request) and not remote.inside(Path(path), s["photo_roots"] + [s["upload_root"]]):
            raise HTTPException(403, "From the phone, only folders inside the photo folders chosen on the laptop can be added")
        try:
            ws = reg.add(Path(path))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"slug": ws.out_dir.name, "input_dir": str(ws.input_dir)}

    # --- photos and videos sent from the phone (R4; see uploads.py) ---------------------------------------------------
    def refused(e: uploads.Refused) -> HTTPException:
        return HTTPException(e.status, str(e))

    def upload_target(slug: str) -> Path:
        return uploads.Uploads.target(reg.get(slug).input_dir, upload_root())

    @app.get("/api/uploads")
    def uploads_info(slug: str = "") -> dict:
        """`own_folder`: the project's files go straight into its folder (made from the phone), not a `From phone` one."""
        own = bool(slug) and slug in reg.all() and upload_target(slug) == reg.get(slug).input_dir
        return {"root": str(upload_root()), "max_file": uploads.MAX_FILE, "chunk": 8 * 1024 * 1024,
                "accepted": sorted(uploads.ACCEPTED), "from_phone": uploads.FROM_PHONE, "own_folder": own}

    @app.post("/api/uploads/project")
    def uploads_project(name: str = Body("", embed=True)) -> dict:
        try:
            d = uploads.Uploads.new_project_dir(upload_root(), name)
        except uploads.Refused as e:
            raise refused(e) from e
        ws = reg.add(d)
        return {"slug": ws.out_dir.name, "input_dir": str(ws.input_dir)}

    @app.post("/api/{slug}/uploads")
    def upload_start(slug: str, body: dict = Body(...)) -> dict:
        target = upload_target(slug)
        try:
            return up.start(target, str(body.get("name") or ""), int(body.get("size") or 0), int(body.get("modified") or 0)) \
                | {"folder": str(target)}
        except uploads.Refused as e:
            raise refused(e) from e
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "name and size are needed") from e

    @app.put("/api/{slug}/uploads/{uid}")
    async def upload_chunk(slug: str, uid: str, request: Request, offset: int = Query(..., ge=0)):
        target = upload_target(slug)
        if not up.claim(uid):
            raise HTTPException(409, "This file is already being sent")
        try:
            m = up.meta(target, uid)
            if offset != m["received"]:  # (a chunk sent twice, or one lost): the page continues from here
                return JSONResponse(status_code=409, content={"detail": "continue from received", "received": m["received"]})
            part = up.partial_paths(target, uid)[0]
            room, n = min(m["size"] - offset, uploads.CHUNK_MAX), 0
            with open(part, "ab") as f:
                async for block in request.stream():
                    n += len(block)
                    if n > room:
                        f.truncate(offset)
                        raise HTTPException(413, "More data than the file's size")
                    f.write(block)
            received = offset + n
            if received < m["size"]:
                return {"received": received, "done": False}
            return {"received": received, "done": True} | await asyncio.to_thread(up.finish, target, uid)
        except uploads.Refused as e:
            raise refused(e) from e
        finally:
            up.release(uid)

    @app.post("/api/{slug}/uploads/finish")
    def uploads_finish(slug: str, body: dict = Body(...)) -> dict:
        """The phone's batch is done: report missing capture dates/locations, and check the new files (one analyze job)."""
        target = upload_target(slug)
        names = [uploads.clean_name(str(n)) for n in body.get("stored") or []]
        files = [target / n for n in names if (target / n).is_file()]
        info = uploads.capture_info(files)
        job = None
        if files or body.get("analyze"):
            waiting = [j for j in jobs.list(kind="analyze", status="queued") if j["slug"] == slug]
            job = waiting[0] if waiting else jobs.submit("analyze", slug, {}).public(compact=True)
        return {"job": job, "capture": info, "folder": str(target)}

    @app.get("/api/config")
    def config() -> dict:
        return load_style().model_dump(mode="json")

    @app.get("/api/capabilities")
    def capabilities() -> dict:
        return _json_or_none(reg.project_dir / ".cache" / "capabilities.json") or {}

    # --- media ----------------------------------------------------------------------------------
    @app.get("/api/{slug}/assets")
    def assets(slug: str) -> list[dict]:
        ws = reg.get(slug)
        idx = _index(ws)
        if idx is None:
            return []
        ov = load_overrides(ws.overrides_path)
        pins = {p.id_prefix for p in ov.pins()}
        out = []
        for a in sorted(idx.assets, key=lambda a: a.path.lower()):
            d = a.model_dump(mode="json", include={"id", "path", "kind", "verdict", "reasons", "width", "height",
                                                    "duration_s", "time_utc", "hdr", "is_vfr", "rotation"})
            d["banned"] = ov.is_banned(a) is not None
            d["pinned"] = any(a.id.startswith(p) for p in pins)
            out.append(d)
        return out

    @app.get("/api/{slug}/assets/{asset_id}")
    def asset_detail(slug: str, asset_id: str) -> dict:
        ws = reg.get(slug)
        idx = _index(ws)
        a = idx.by_id().get(asset_id) if idx else None
        if a is None:
            raise HTTPException(404, "unknown asset")
        cache = ws.cache()
        ov = load_overrides(ws.overrides_path)
        labels_path = ws.input_dir / "labels.yaml"
        label = None
        if labels_path.exists():
            from ..eval.quality import load_labels

            label = load_labels(labels_path).get(a.path.replace("\\", "/"))
        decisions = [d.model_dump() for p in sorted((ws.out_dir / "logs").glob("*.jsonl"))
                     for d in read_decisions(p) if d.subject.startswith(a.id)]
        return {
            "asset": a.model_dump(mode="json"),
            "photo_metrics": cache.get(a.id, photo_quality.ANALYZER, photo_quality.VERSION),
            "windows": _json_or_none(ws.index_dir / "windows" / f"{a.id}.json"),
            "audio": _json_or_none(ws.index_dir / "audio" / f"{a.id}.json"),
            "audio_tags": cache.get(a.id, audio_tags.ANALYZER, audio_tags.VERSION),
            "rois": _json_or_none(ws.index_dir / "rois" / f"{a.id}.json"),
            "decisions": decisions[:200],
            "label": label,
            "banned": ov.is_banned(a) is not None,
            "pinned": any(a.id.startswith(p.id_prefix) for p in ov.pins()),
        }

    @app.get("/api/{slug}/thumb/{asset_id}")
    def thumb(slug: str, asset_id: str):
        ws = reg.get(slug)
        idx = _index(ws)
        a = idx.by_id().get(asset_id) if idx else None
        if a is None:
            raise HTTPException(404, "unknown asset")
        if a.kind is MediaKind.image:
            p = proxies.thumb_path(ws.cache(), a.id)
        else:
            from ..report.contact_sheet import ensure_video_strip

            p = ensure_video_strip(ws.cache(), a)
        if p is None or not p.exists():
            raise HTTPException(404, "no preview yet: analyze first")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/{slug}/proxy/{asset_id}")
    def proxy(slug: str, asset_id: str):
        """1024 px photo or 960 px / 15 fps video preview copy (seekable)."""
        ws = reg.get(slug)
        idx = _index(ws)
        a = idx.by_id().get(asset_id) if idx else None
        if a is None:
            raise HTTPException(404, "unknown asset")
        cache = ws.cache()
        p = proxies.photo_proxy_path(cache, a.id) if a.kind is MediaKind.image else proxies.video_proxy_path(cache, a.id)
        if not p.exists():
            raise HTTPException(404, "no preview yet: analyze first")
        return FileResponse(p, media_type="image/jpeg" if a.kind is MediaKind.image else "video/mp4")

    # --- decisions, runs, outputs -------------------------------------------------------------------
    @app.get("/api/{slug}/decisions")
    def decisions(slug: str, stage: str | None = None, verdict: str | None = None, q: str | None = None,
                  offset: int = 0, limit: int = Query(200, le=2000)) -> dict:
        ws = reg.get(slug)
        idx = _index(ws)
        names = {a.id: a.path for a in idx.assets} if idx else {}
        rows = []
        for p in sorted((ws.out_dir / "logs").glob("*.jsonl")):
            for d in read_decisions(p):
                if stage and d.stage != stage or verdict and d.verdict != verdict:
                    continue
                row = d.model_dump() | {"log": p.stem, "path": names.get(d.subject.split("@")[0], "")}
                if q and q.lower() not in json.dumps(row).lower():
                    continue
                rows.append(row)
        stages = sorted({r["stage"] for r in rows}) if not stage else [stage]
        return {"total": len(rows), "rows": rows[offset:offset + limit], "stages": stages}

    @app.get("/api/{slug}/runs")
    def runs(slug: str) -> list[dict]:
        return list_runs(reg.get(slug).out_dir / "runs")

    @app.get("/api/{slug}/runs/{run_id}")
    def run_detail(slug: str, run_id: str) -> dict:
        p = _inside(reg.get(slug).out_dir / "runs", f"{run_id}.json")
        return read_json(p)

    @app.get("/api/{slug}/outputs")
    def outputs(slug: str) -> dict:
        ws = reg.get(slug)
        out: dict[str, Any] = {}
        for s in STREAMS:
            d = ws.stream_dir(s)
            if not d.exists():
                continue
            plan = _json_or_none(d / "edit_plan.json")
            out[s] = {
                "files": sorted(f.name for f in d.iterdir() if f.is_file() and not f.name.startswith(".")),
                "mtimes": {f.name: f.stat().st_mtime for f in d.iterdir() if f.is_file() and not f.name.startswith(".")},
                "plan": None if plan is None else {
                    "items": len(plan["video_track"]), "audio_items": len(plan.get("audio_tracks", [])),
                    "fps": plan["meta"]["fps"], "size": f"{plan['meta']['width']}x{plan['meta']['height']}",
                    "seconds": round(max((i["start_f"] + i["dur_f"] for i in plan["video_track"]), default=0)
                                     / plan["meta"]["fps"], 2),
                    "reasons": [{"id": i["id"], "reason": i["reason"]} for i in plan["video_track"]]},
            }
        return out

    @app.get("/api/{slug}/videos")
    def videos(slug: str) -> list[dict]:
        """One card per video for the home screen: what it is, how long, and whether it's up to date."""
        from ..ops import overrides_digest

        ws = reg.get(slug)
        idx = _index(ws)
        by = idx.by_id() if idx else {}
        ov = load_overrides(ws.overrides_path)
        runs = list_runs(ws.out_dir / "runs", 300)
        out = []
        for s in STREAMS:
            d = ws.stream_dir(s)
            plan_path = d / "edit_plan.json"
            card: dict[str, Any] = {"stream": s, "exists": plan_path.exists()}
            if not plan_path.exists():
                out.append(card)
                continue
            plan = read_json(plan_path)
            pm = plan_path.stat().st_mtime
            srcs = list(dict.fromkeys(i["src"] for i in plan["video_track"]))
            renders = {n: (d / f"{n}.mp4").stat().st_mtime for n in ("final", "preview") if (d / f"{n}.mp4").exists()}
            if s == "detail_tour":  # a tour of other photos isn't this one's video: it's in the exports
                for n in list(renders):
                    made = _json_or_none(d / f"{n}_plan.json")
                    if made and list(dict.fromkeys(i["src"] for i in made["video_track"])) != srcs:
                        del renders[n]
            last = next((r for r in runs if r.get("command") == f"plan-{s}" and r.get("status") == "ok"), None)
            digest = ((last or {}).get("summary") or {}).get("overrides_digest")
            # plans from before fingerprints can't tell; file times would raise false alarms (the file is shared)
            edits_pending = bool(digest) and digest != overrides_digest(ov, s)
            newest = max(renders.values(), default=0)
            if edits_pending:
                status, text = "edited", "Your latest changes aren't in the video yet"
            elif not renders or newest < pm:
                status, text = "stale", "Not previewed since the last change"
            elif "final" in renders and renders["final"] >= pm:
                status, text = "exported", "Exported · up to date"
            else:
                status, text = "previewed", "Preview up to date · not exported yet"
            watch = "final" if "final" in renders and renders["final"] >= renders.get("preview", 0) else "preview" if renders else None
            photos = [{"id": x, "path": by[x].path if x in by else x} for x in srcs] if s == "detail_tour" else []
            card |= {"title": "Montage" if s == "smart_montage" else "Detail tour",
                     "subtitle": (f"{len(srcs)} photos and clips · music" if any(t["role"] == "music" for t in plan.get("audio_tracks", []))
                                  else f"{len(srcs)} photos and clips") if s == "smart_montage"
                                 else ", ".join(p["path"] for p in photos[:3]) + (f" +{len(photos) - 3}" if len(photos) > 3 else ""),
                     "seconds": round(max((i["start_f"] + i["dur_f"] for i in plan["video_track"]), default=0) / plan["meta"]["fps"], 1),
                     "shots": len(plan["video_track"]), "size": f"{plan['meta']['width']}x{plan['meta']['height']}",
                     "thumb": srcs[0] if srcs else None, "photos": photos,
                     "status": status, "status_text": text, "planned": pm, "renders": renders,
                     "plan_settings": {"set": ((last or {}).get("settings") or {}).get("set") or {},
                                       "style": ((last or {}).get("settings") or {}).get("style_file"),
                                       "photos": ((last or {}).get("settings") or {}).get("photos") or []},
                     "watch": f"{s}/{watch}.mp4" if watch else None,
                     "edit": "#/edit/montage" if s == "smart_montage" else (f"#/edit/tour/{srcs[0]}" if srcs else "#/edit/tour")}
            out.append(card)
        return out

    @app.get("/api/{slug}/exports")
    def exports_list(slug: str) -> list[dict]:
        """Every final export of the trip, newest first."""
        from datetime import datetime as _dt

        from ..ops import exports as all_exports

        ws = reg.get(slug)
        idx = _index(ws)
        by = idx.by_id() if idx else {}
        out = []
        for e in all_exports(ws):
            plan = _json_or_none(e["plan"]) if e["plan"] else None
            track = plan["video_track"] if plan else []
            srcs = list(dict.fromkeys(i["src"] for i in track))
            tour = e["stream"] == "detail_tour"
            names = [by[x].path if x in by else x[:8] for x in srcs]
            stat = e["video"].stat()
            out.append({
                "id": e["id"], "stream": e["stream"], "title": "Detail tour" if tour else "Montage",
                "subtitle": ("" if not plan else ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "") if tour
                             else f"{len(srcs)} photos and clips"),
                "file": str(e["video"].relative_to(ws.out_dir)).replace("\\", "/"),
                "report": str(e["report"].relative_to(ws.out_dir)).replace("\\", "/") if e["report"] else None,
                "download": "_".join(["DetailTour" if tour else "Montage", *([Path(names[0]).stem] if tour and names else []), e["id"]]) + ".mp4",
                "exported": _dt.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"), "mb": round(stat.st_size / 1e6, 1),
                "seconds": round(max((i["start_f"] + i["dur_f"] for i in track), default=0) / plan["meta"]["fps"], 1) if plan else None,
                "size": f"{plan['meta']['width']}x{plan['meta']['height']}" if plan else None,
                "thumb": srcs[0] if srcs and srcs[0] in by else None, "photos": [x for x in srcs if x in by] if tour else []})
        return out

    @app.delete("/api/{slug}/exports/{stream}/{export_id}")
    def exports_delete(slug: str, stream: str, export_id: str) -> dict:
        from ..ops import delete_export

        if stream not in STREAMS or not re.fullmatch(r"\d{8}-\d{6}", export_id):
            raise HTTPException(400, "not an export")
        try:
            delete_export(reg.get(slug), stream, export_id)
        except PermissionError as e:
            raise HTTPException(409, "The video is open somewhere (a player or an export): close it and try again") from e
        return {"deleted": export_id}

    # --- Instagram post kit (PLAN_004 I1) -------------------------------------------------------------------
    def _export(slug: str, stream: str, export_id: str):
        from ..ops import exports as all_exports

        if stream not in STREAMS or not post.EXPORT_ID.fullmatch(export_id):
            raise HTTPException(400, "not an export")
        ws = reg.get(slug)
        e = next((e for e in all_exports(ws) if e["stream"] == stream and e["id"] == export_id), None)
        if e is None:
            raise HTTPException(404, "This video isn't in the exports any more")
        return ws, e

    @app.get("/api/{slug}/post/{stream}/{export_id}")
    def post_kit(slug: str, stream: str, export_id: str) -> dict:
        ws, e = _export(slug, stream, export_id)
        return post.kit(ws, e, _index(ws), load_overrides(ws.overrides_path))

    @app.put("/api/{slug}/post/{stream}/{export_id}")
    def post_save(slug: str, stream: str, export_id: str, body: dict = Body(...)) -> dict:
        ws, e = _export(slug, stream, export_id)
        try:
            d = post.clean_draft(body, post.probe(e["video"])["seconds"])
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        post.save_draft(ws.out_dir, stream, export_id, d)
        return d

    @app.post("/api/{slug}/post/{stream}/{export_id}/exact")
    async def post_exact(slug: str, stream: str, export_id: str, body: dict = Body(...)) -> dict:
        """Named places around a position, from OpenStreetMap: only when the user presses Find exact place."""
        from ..social import osm

        ws, _e = _export(slug, stream, export_id)
        try:
            lat, lon = float(body["lat"]), float(body["lon"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
        except (KeyError, TypeError, ValueError) as err:
            raise HTTPException(400, "lat, lon: a position") from err
        try:
            return await asyncio.to_thread(osm.exact, lat, lon, ws.cache_dir / "places")
        except osm.LookupError_ as err:
            raise HTTPException(502, str(err)) from err

    @app.post("/api/{slug}/post/{stream}/{export_id}/carousel")
    async def post_carousel(slug: str, stream: str, export_id: str) -> dict:
        """The tour's stops as 4:5 photos (plus the whole photo), for a carousel post."""
        from datetime import datetime as _dt

        from ..core.io import write_json
        from ..social import carousel

        ws, e = _export(slug, stream, export_id)
        if stream != "detail_tour" or not e["plan"]:
            raise HTTPException(400, "Carousel photos come from a detail tour export")
        idx = _index(ws)
        d = post.carousel_dir(ws.out_dir, stream, export_id)
        slides = await asyncio.to_thread(carousel.make, read_json(e["plan"]), idx.by_id() if idx else {},
                                         lambda a: studio.master_of(ws, a), d)
        rel = str(d.relative_to(ws.out_dir)).replace("\\", "/")
        out = {"slides": [s | {"file": f"{rel}/{s['file']}"} for s in slides], "made": _dt.now().isoformat(timespec="seconds")}
        write_json(d / "slides.json", out)
        return out

    def _music_meta(ws, stream: str, export_id: str) -> Path:
        return ws.out_dir / "instagram" / "music" / f"{stream}_{export_id}.json"

    @app.get("/api/{slug}/post/{stream}/{export_id}/music")
    async def post_music(slug: str, stream: str, export_id: str) -> dict:
        """The video's pace and the music shelf (best fits first), plus the music versions made so far."""
        from ..social import music

        ws, e = _export(slug, stream, export_id)
        info = await asyncio.to_thread(post.probe, e["video"])
        pace, per_min = music.pace_of_video(read_json(e["plan"]), info["seconds"]) if e["plan"] else ("steady", None)
        tracks = await asyncio.to_thread(music.shelf, reg.project_dir / "music", ws.cache(), pace, info["seconds"])
        meta = _music_meta(ws, stream, export_id)
        return {"pace": pace, "per_min": per_min, "seconds": info["seconds"], "tracks": tracks,
                "versions": read_json(meta) if meta.exists() else []}

    @app.post("/api/{slug}/post/{stream}/{export_id}/music")
    async def post_music_make(slug: str, stream: str, export_id: str, body: dict = Body(...)) -> dict:
        """Make a version of the video: {"silent": true} (for a track added in Instagram) or {"track": "<file in music/>"}."""
        from ..social import music

        ws, e = _export(slug, stream, export_id)
        info = await asyncio.to_thread(post.probe, e["video"])
        out_dir = ws.out_dir / "instagram" / "music"
        if body.get("silent"):
            out = music.version_path(out_dir, stream, export_id, "silent")
            await asyncio.to_thread(music.silent, e["video"], out)
            v = {"kind": "silent", "track": None, "credit": ""}
        else:
            name = str(body.get("track") or "")
            track = reg.project_dir / "music" / name
            if not name or Path(name).name != name or not track.is_file() or track.suffix.lower() not in music.AUDIO_EXTS:
                raise HTTPException(400, "track: a file in the music folder")
            lic = music.licences(reg.project_dir / "music" / "README.md").get(name)
            if not lic:
                raise HTTPException(409, f"{name} has no licence row in music/README.md: add one before using it in a post")
            f = await asyncio.to_thread(music.feel, track, ws.cache())
            out = music.version_path(out_dir, stream, export_id, name)
            await asyncio.to_thread(music.with_music, e["video"], track, out, info["seconds"], f["start_s"], bool(info["acodec"]))
            v = {"kind": "music", "track": name, "title": lic["title"], "credit": lic["credit"] if music.needs_credit(lic) else ""}
        v["file"] = str(out.relative_to(ws.out_dir)).replace("\\", "/")
        return music.add_version(ws.out_dir, stream, export_id, v)[-1]

    @app.get("/api/music/find")
    async def music_find(source: str = "incompetech", q: str = "", pace: str = "steady") -> dict:
        """Search a music source (only on the user's search; only CC BY / CC0 tracks)."""
        from ..social import music_get

        try:
            items = await asyncio.to_thread(music_get.search, source, q[:80], pace, reg.project_dir / ".cache" / "music_catalog")
        except music_get.SourceError as e:
            raise HTTPException(502, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"source": source, "items": items}

    @app.post("/api/music/get")
    async def music_get_track(body: dict = Body(...)) -> dict:
        """Download one track into music/ and record its licence (looked up again at the source, by id)."""
        from ..social import music, music_get

        mdir = reg.project_dir / "music"
        try:
            it = await asyncio.to_thread(music_get.lookup, str(body.get("source", "")), str(body.get("id", "")),
                                         reg.project_dir / ".cache" / "music_catalog")
            have = music.licences(mdir / "README.md")
            who = f'"{it["title"]}" by {it["creator"]}'.lower()  # the same form as the rows in music/README.md
            same = next((f for f, row in have.items() if row["title"].lower() == who), None)
            if same:
                raise HTTPException(409, f"Already in your music: {same}")
            return await asyncio.to_thread(music_get.download, it, mdir)
        except music_get.SourceError as e:
            raise HTTPException(502, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/music/file")
    def music_file(name: str):
        """A track from music/, to listen to before choosing it."""
        from ..social import music

        p = reg.project_dir / "music" / name
        if Path(name).name != name or not p.is_file() or p.suffix.lower() not in music.AUDIO_EXTS:
            raise HTTPException(404, "No such track")
        return FileResponse(p, media_type=mimetypes.guess_type(p.name)[0] or "audio/mpeg")

    @app.get("/api/{slug}/post/{stream}/{export_id}/cover")
    def post_cover(slug: str, stream: str, export_id: str, t: float = 0.0):
        _ws, e = _export(slug, stream, export_id)
        return Response(post.cover_jpeg(e["video"], t, post.probe(e["video"])["seconds"]), media_type="image/jpeg",
                        headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/{slug}/file")
    def out_file(slug: str, path: str):
        ws = reg.get(slug)
        p = _inside(ws.out_dir, path)
        types = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".txt": "text/plain; charset=utf-8", ".json": "application/json",
                 ".html": "text/html; charset=utf-8", ".jsonl": "text/plain; charset=utf-8"}
        return FileResponse(p, media_type=types.get(p.suffix, "application/octet-stream"))

    # --- edits (overrides / labels) -------------------------------------------------------------------
    @app.get("/api/{slug}/overrides")
    def overrides_get(slug: str) -> dict:
        return edits.read_text(reg.get(slug).overrides_path)

    @app.post("/api/{slug}/overrides/{key}")
    def overrides_set(slug: str, key: str, body: dict = Body(...)) -> dict:
        if key == "order":  # this generic route is registered first, so it hands order on
            return overrides_order(slug, body)
        if key not in ("ban", "pin"):
            raise HTTPException(400, "only ban and pin can be toggled here")
        ws = reg.get(slug)
        try:
            m = edits.set_list_member(ws.overrides_path, key, str(body["value"]), bool(body["present"]),
                                      body.get("mtime"))
        except edits.Conflict as e:
            raise HTTPException(409, str(e)) from e
        return {"mtime": m}

    @app.post("/api/{slug}/rotate/{asset_id}")
    def rotate_set(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        """Your turn for a photo (0/90/180/270 clockwise), or `turn: null` to go back to the automatic choice.
        The photo is stood upright at the next analysis (the UI starts one)."""
        ws = reg.get(slug)
        turn = body.get("turn")
        if turn is not None and turn not in (0, 90, 180, 270):
            raise HTTPException(400, "turn must be 0, 90, 180, 270 or null")
        try:
            m = edits.set_rotate(ws.overrides_path, asset_id, turn, body.get("mtime"))
        except edits.Conflict as e:
            raise HTTPException(409, str(e)) from e
        return {"mtime": m}

    @app.get("/api/{slug}/labels")
    def labels_get(slug: str) -> dict:
        return edits.read_text(reg.get(slug).input_dir / "labels.yaml")

    @app.post("/api/{slug}/labels")
    def labels_set(slug: str, body: dict = Body(...)) -> dict:
        ws = reg.get(slug)
        try:
            m = edits.set_label(ws.input_dir / "labels.yaml", body["path"], body.get("label"), body.get("mtime"))
        except edits.Conflict as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"mtime": m}

    # --- Timeline & render comparison (UI-4) -------------------------------------------------------------------
    @app.get("/api/{slug}/timeline/{stream}")
    def timeline(slug: str, stream: str) -> dict:
        import re as _re

        ws = reg.get(slug)
        if stream not in STREAMS:
            raise HTTPException(404, "unknown stream")
        plan_path = ws.stream_dir(stream) / "edit_plan.json"
        if not plan_path.exists():
            raise HTTPException(404, "no plan yet for this stream")
        plan = read_json(plan_path)
        idx = _index(ws)
        by = idx.by_id() if idx else {}
        ov = load_overrides(ws.overrides_path)
        fps = plan["meta"]["fps"]
        items = []
        for it in plan["video_track"]:
            a = by.get(it["src"])
            m = it.get("scores", {}).get("moment") or (int(g.group(1)) if (g := _re.search(r"moment (\d+)/", it["reason"])) else 1)
            pin_rules = [r for r in ov.pin if it["src"].startswith(r.split("@")[0])]
            ban_rule = ov.is_banned(a) if a else None
            items.append({**it, "path": a.path if a else it["src"], "asset_kind": a.kind.value if a else None,
                          "moment": m, "banned": bool(ban_rule), "ban_rules": [ban_rule] if ban_rule else [],
                          "pinned": bool(pin_rules), "pin_rules": pin_rules})
        beats: list[float] = []
        music = next((t for t in plan.get("audio_tracks", []) if t["role"] == "music"), None)
        if music and Path(music["src"]).exists():
            from ..analyzers.music import analyze_music

            mi, end = music["src_in_s"], music["dur_f"] / fps
            beats = [round(b - mi, 4) for b in analyze_music(Path(music["src"]), ws.cache())["beats"] if mi <= b <= mi + end]
        last = next((r for r in list_runs(ws.out_dir / "runs", 300)
                     if r.get("command") == f"plan-{stream}" and r.get("status") == "ok"), None)
        s = (last or {}).get("settings") or {}
        plan_settings = {"set": s.get("set") or {}, "style": s.get("style_file"), "photos": s.get("photos") or []}
        return {"meta": plan["meta"], "fps": fps, "plan_settings": plan_settings, "duration_f": max((i["start_f"] + i["dur_f"] for i in items), default=0),
                "items": items, "audio": plan.get("audio_tracks", []), "beats": beats,
                "plan_mtime": plan_path.stat().st_mtime, "order": ov.order,
                "overrides_mtime": edits.mtime(ws.overrides_path)}

    @app.get("/api/{slug}/renders/{stream}")
    def renders(slug: str, stream: str) -> list[dict]:
        from datetime import datetime as _dt

        ws = reg.get(slug)
        d = ws.stream_dir(stream)
        out = []
        cands = [(d / f"{n}.mp4", n, "current") for n in ("final", "preview")]
        cands += [(p, p.stem.split("_", 1)[1], "history") for p in sorted((d / "history").glob("*.mp4"), reverse=True)]
        for video, name, where in cands:
            if not video.exists():
                continue
            base = video.with_suffix("")
            plan = _json_or_none(Path(f"{base}_plan.json"))
            out.append({
                "file": str(video.relative_to(ws.out_dir)).replace("\\", "/"), "name": name, "where": where,
                "rendered": _dt.fromtimestamp(video.stat().st_mtime).isoformat(timespec="seconds"),
                "report": str(Path(f"{base}_report.txt").relative_to(ws.out_dir)).replace("\\", "/")
                if Path(f"{base}_report.txt").exists() else None,
                "plan": str(Path(f"{base}_plan.json").relative_to(ws.out_dir)).replace("\\", "/") if plan else None,
                "summary": None if plan is None else {
                    "shots": len(plan["video_track"]), "sound": len(plan.get("audio_tracks", [])),
                    "seconds": round(max((i["start_f"] + i["dur_f"] for i in plan["video_track"]), default=0)
                                     / plan["meta"]["fps"], 2), "size": f"{plan['meta']['width']}x{plan['meta']['height']}"},
            })
        return out

    def overrides_order(slug: str, body: dict = Body(...)) -> dict:
        ws = reg.get(slug)
        order = [str(o) for o in body.get("order") or []]
        if any(not re.fullmatch(r"[0-9a-f]{6,32}", o) for o in order):
            raise HTTPException(400, "order entries must be file id prefixes (6-32 hex characters)")
        try:
            return {"mtime": edits.set_order(ws.overrides_path, order, body.get("mtime"))}
        except edits.Conflict as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/directions")
    def directions() -> list[dict]:
        return edits.list_directions(reg.project_dir)

    @app.put("/api/directions/{name}")
    def direction_put(name: str, body: dict = Body(...)) -> dict:
        try:
            edits.save_direction(reg.project_dir, name, str(body.get("text", "")))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"saved": name}

    @app.delete("/api/directions/{name}")
    def direction_delete(name: str) -> dict:
        try:
            edits.delete_direction(reg.project_dir, name)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"deleted": name}

    @app.get("/api/director/models")
    def director_models() -> list[dict]:
        from ..analyzers import director as director_an

        return director_an.model_list()

    # --- Tune (UI-3) ------------------------------------------------------------------------------------------
    @app.get("/api/tune/schema")
    def tune_schema() -> dict:
        return tune.schema()

    @app.get("/api/tune/profiles")
    def tune_profiles() -> list[dict]:
        return tune.list_profiles(reg.project_dir)

    @app.get("/api/tune/profiles/{name}")
    def tune_profile(name: str) -> dict:
        try:
            return {"name": name, "values": tune.load_profile(reg.project_dir, name)}
        except tune.BadSettings as e:
            raise HTTPException(400, str(e)) from e

    @app.put("/api/tune/profiles/{name}")
    def tune_profile_save(request: Request, name: str, body: dict = Body(...)) -> dict:
        phone_paths_ok(request, "", {"set": {"music": (body.get("values") or {}).get("music")}})
        try:
            return tune.save_profile(reg.project_dir, name, body.get("values") or {})
        except tune.BadSettings as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/tune/profiles/{name}")
    def tune_profile_delete(name: str) -> dict:
        try:
            tune.delete_profile(reg.project_dir, name)
        except tune.BadSettings as e:
            raise HTTPException(400, str(e)) from e
        return {"deleted": name}

    @app.post("/api/tune/validate")
    def tune_validate(body: dict = Body(...)) -> dict:
        try:
            return {"changes": tune.changed(body.get("values") or {})}
        except tune.BadSettings as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/{slug}/tune/evaluate")
    def tune_evaluate(slug: str, body: dict = Body(...)) -> dict:
        try:
            return tune.evaluate(reg.get(slug), body.get("values") or {})
        except tune.BadSettings as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/{slug}/tune/sweep")
    def tune_sweep(slug: str, body: dict = Body(...)) -> dict:
        try:
            return tune.sweep(reg.get(slug), body.get("values") or {}, body["key"], float(body["lo"]),
                              float(body["hi"]), int(body.get("steps", 9)))
        except (tune.BadSettings, KeyError, ValueError) as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/music")
    def music() -> list[dict]:
        d = reg.project_dir / "music"
        exts = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
        return [{"name": p.name, "path": f"music/{p.name}"} for p in sorted(d.glob("*")) if p.suffix.lower() in exts]

    @app.get("/api/fs")
    def fs(path: str = "") -> dict:
        """Folder browser for picking input folders (this machine only; folders, not file contents)."""
        try:
            return folders.listing(path)
        except FileNotFoundError as e:
            raise HTTPException(404, "There's no such folder") from e
        except PermissionError as e:
            raise HTTPException(403, "Windows doesn't allow access to that folder") from e
        except OSError as e:
            raise HTTPException(404, "That folder can't be opened") from e

    @app.post("/api/fs/pick")
    def fs_pick(body: dict = Body(...)) -> dict:
        try:
            return {"path": folders.ask_windows(str(body.get("start") or ""))}
        except RuntimeError as e:
            raise HTTPException(500, str(e)) from e

    @app.post("/api/fs/pick/close")
    def fs_pick_close(body: dict = Body(...)) -> dict:
        folders.close_window()
        return {}

    # --- Tour Studio (UI-2) --------------------------------------------------------------------------------
    def _photo(slug: str, asset_id: str):
        ws = reg.get(slug)
        idx = _index(ws)
        a = idx.by_id().get(asset_id) if idx else None
        if a is None or a.kind is not MediaKind.image:
            raise HTTPException(404, "unknown photo")
        return ws, a

    @app.get("/api/{slug}/tour/{asset_id}")
    def tour_info(slug: str, asset_id: str, aspect: str | None = None) -> dict:
        ws, a = _photo(slug, asset_id)
        return studio.info(ws, a, aspect) | {"overrides_mtime": edits.mtime(ws.overrides_path)}

    @app.post("/api/{slug}/tour/{asset_id}/check")
    def tour_check(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        ws, a = _photo(slug, asset_id)
        try:
            return studio.check(ws, a, studio.frames_from(body.get("frames", [])), body.get("aspect"))
        except ValidationError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/{slug}/tour/{asset_id}/suggest")
    def tour_suggest(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        ws, a = _photo(slug, asset_id)
        try:
            return studio.suggest(ws, a, studio.validate_spec(body.get("spec", {})), body.get("aspect"))
        except ValidationError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/{slug}/tour/{asset_id}/more")
    def tour_more(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        ws, a = _photo(slug, asset_id)
        try:
            boxes = [[[float(v) for v in b] for b in body.get(k) or []] for k in ("have", "removed")]
            if any(len(b) != 4 for group in boxes for b in group):
                raise ValueError("boxes must be x0, y0, x1, y1")
            n = min(50, max(1, int(body.get("n", 5))))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        return studio.more(ws, a, body.get("aspect"), boxes[0], boxes[1], n)

    @app.post("/api/{slug}/tour/{asset_id}/path")
    def tour_path(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        ws, a = _photo(slug, asset_id)
        try:
            return studio.path(ws, a, studio.validate_spec(body.get("spec", {})), body.get("aspect"))
        except ValidationError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/frame-orders")
    def frame_orders() -> list[dict]:
        """The order strategies, for the editor's Order list (PLAN_005)."""
        from ..streams.frame_order import STRATEGIES

        return [{"key": k, "family": fam, "name": name} for k, (fam, name, _) in STRATEGIES.items()]

    @app.post("/api/{slug}/tour/{asset_id}/orders")
    def tour_orders(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        """Orders for the frames as they are now: the top 3 picks (key: null) or one strategy's order (PLAN_005).
        Pure geometry from the boxes: deterministic, fast, nothing saved."""
        from ..core.config import ASPECTS
        from ..streams import frame_order

        _ws, a = _photo(slug, asset_id)
        frames = body.get("frames")
        try:
            if not isinstance(frames, list) or not 1 <= len(frames) <= 40:
                raise ValueError
            boxes = [[float(v) for v in b] for b in frames]
            if any(len(b) != 4 or b[2] <= b[0] or b[3] <= b[1] for b in boxes):
                raise ValueError
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "frames: 1 to 40 boxes [x0, y0, x1, y1]") from e
        try:
            r = frame_order.match(boxes, a.width, a.height, ASPECTS.get(body.get("aspect"), 16 / 9), key=body.get("key") or None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        r.pop("descriptors", None)
        return r

    @app.get("/api/{slug}/tour/{asset_id}/frame")
    def tour_frame(slug: str, asset_id: str, cx: float, cy: float, w: float, aspect: str | None = None,
                   mode: str = "fill", thumb: bool = False, box: str | None = None, surround: str = "photo",
                   colour: str = "#000000", pad: str | None = None):
        ws, a = _photo(slug, asset_id)
        if w <= 0:
            raise HTTPException(400, "w must be > 0")
        try:
            bx = [float(v) for v in box.split(",")] if box else None
            if bx is not None and len(bx) != 4:
                raise ValueError
        except ValueError as e:
            raise HTTPException(400, "box must be x0,y0,x1,y1") from e
        if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in (colour, pad or colour)):
            raise HTTPException(400, "colour must look like #203040")
        return Response(studio.frame_jpeg(ws, a, cx, cy, w, aspect, mode, thumb, bx, surround, colour, pad), media_type="image/jpeg",
                        headers={"Cache-Control": "max-age=3600"})

    @app.put("/api/{slug}/tour/{asset_id}")
    def tour_save(slug: str, asset_id: str, body: dict = Body(...)) -> dict:
        ws, a = _photo(slug, asset_id)
        spec = body.get("spec")
        try:
            if spec is not None:
                spec = studio.validate_spec(spec).model_dump(mode="json")
            m = edits.set_tour_spec(ws.overrides_path, a.id, spec, body.get("mtime"))
        except edits.Conflict as e:
            raise HTTPException(409, str(e)) from e
        except ValidationError as e:
            raise HTTPException(400, str(e)) from e
        return {"mtime": m}

    @app.get("/api/{slug}/tiles/{asset_id}.dzi")
    def tiles_dzi(slug: str, asset_id: str):
        ws, a = _photo(slug, asset_id)
        w, h = studio.master_size(studio.master_of(ws, a))
        return Response(studio.dzi_xml(w, h), media_type="application/xml")

    @app.get("/api/{slug}/tiles/{asset_id}_files/{level}/{tile}")
    def tiles_tile(slug: str, asset_id: str, level: int, tile: str):
        ws, a = _photo(slug, asset_id)
        try:
            col, row = (int(v) for v in tile.removesuffix(".jpg").split("_"))
            data = studio.tile_jpeg(ws, a, level, col, row)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    # --- editor state kept on the laptop (PLAN_003 R3): the same suggestions, versions and tour on every device --------
    @app.get("/api/{slug}/uistate")
    def uistate_get(slug: str, keys: str = "", prefix: str = "") -> dict:
        try:
            return uistate.read(reg.get(slug), [k for k in keys.split(",") if k], prefix or None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.put("/api/{slug}/uistate/{key}")
    def uistate_put(slug: str, key: str, body: dict = Body(...)) -> dict:
        try:
            uistate.write(reg.get(slug), key, body.get("value"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"saved": key}

    # --- jobs -----------------------------------------------------------------------------------------------
    @app.post("/api/jobs")
    def job_submit(request: Request, body: dict = Body(...)) -> dict:
        kind, slug = body.get("kind"), body.get("slug", "")
        if kind != "doctor":
            reg.get(slug)
        phone_paths_ok(request, slug if kind != "doctor" else "", body.get("params") or {})
        try:
            return jobs.submit(kind, slug, body.get("params") or {}).public()
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/jobs/batch")
    def job_batch(request: Request, body: dict = Body(...)) -> list[dict]:
        """Several jobs in one step (e.g. suggestions for the photos ticked in the Library), queued one after another."""
        items = body.get("jobs")
        if not isinstance(items, list) or not items or len(items) > 200:
            raise HTTPException(400, "jobs: a list of 1 to 200 jobs")
        for i in items:
            if not isinstance(i, dict) or i.get("kind") not in KINDS:
                raise HTTPException(400, f"each job: {{kind, slug, params}}, with kind one of {', '.join(KINDS)}")
        for i in items:
            if i.get("kind") != "doctor":
                reg.get(i.get("slug", ""))
            phone_paths_ok(request, i.get("slug", "") if i.get("kind") != "doctor" else "", i.get("params") or {})
        try:
            return [j.public() for j in jobs.submit_many(items)]
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/jobs")
    def job_list(kind: str | None = None, photo: str | None = None, status: str | None = None) -> list[dict]:
        return jobs.list(kind=kind, photo=photo, status=status)

    @app.get("/api/jobs/stream")
    async def job_stream():
        """Server-sent events for the whole queue: every job at first ("all"), then the jobs that changed (about once a
        second while something runs), and a comment every 15 s so connections through proxies stay open."""
        async def stream():
            seen = jobs.version
            yield f"event: all\ndata: {json.dumps(jobs.list())}\n\n"
            quiet = 0.0
            while True:
                await asyncio.sleep(1.0)
                now = jobs.version
                if now != seen:
                    changed, seen, quiet = jobs.changed_since(seen), now, 0.0
                    yield f"data: {json.dumps(changed)}\n\n"
                else:
                    quiet += 1.0
                    if quiet >= 15:
                        quiet = 0.0
                        yield ": still here\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/jobs/{job_id}/cancel")
    def job_cancel(job_id: str) -> dict:
        try:
            return jobs.cancel(job_id).public()
        except KeyError as e:
            raise HTTPException(404, "unknown job") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/jobs/{job_id}/retry")
    def job_retry(job_id: str) -> dict:
        try:
            return jobs.retry(job_id).public()
        except KeyError as e:
            raise HTTPException(404, "unknown job") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/jobs/{job_id}")
    def job_get(job_id: str) -> dict:
        j = jobs.get(job_id)
        if j is None:
            raise HTTPException(404, "unknown job")
        return j.public(with_log=True)

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str):
        """Server-sent events: new log lines as they arrive, then a final status event."""
        j = jobs.get(job_id)
        if j is None:
            raise HTTPException(404, "unknown job")

        async def stream():
            sent = 0
            while True:
                while sent < len(j.log):
                    yield f"data: {json.dumps({'line': j.log[sent]})}\n\n"
                    sent += 1
                if j.status in FINISHED:
                    yield f"event: end\ndata: {json.dumps(j.public())}\n\n"
                    return
                await asyncio.sleep(0.3)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.exception_handler(FileNotFoundError)
    async def not_found(_, exc: FileNotFoundError):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    class Pages(StaticFiles):
        """The page and its scripts: browsers must check for a newer version instead of reusing an old copy."""

        async def get_response(self, path, scope):
            r = await super().get_response(path, scope)
            r.headers["Cache-Control"] = "no-cache"
            return r

    app.mount("/", Pages(directory=STATIC, html=True), name="static")
    return app
