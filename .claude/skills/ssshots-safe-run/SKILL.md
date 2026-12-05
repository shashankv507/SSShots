---
name: ssshots-safe-run
description: Run SSShots' tests or pipeline commands (analyze, plan, preview, render, ui) on this Windows laptop without disturbing the user's running app, GPU, files or browser. Use before running pytest, any `ssshots` command, or stopping a process in this repo.
---

# Running SSShots safely

The laptop has a 4 GB RTX 3050 Ti and limited RAM, and the user often has the SSShots app running (ports 8765/8766)
plus Chrome. Most mistakes here hurt the user's own session, so check first.

## Shell setup (Bash)

```bash
cd /c/Dev/SSShots
export PATH="$LOCALAPPDATA/Microsoft/WinGet/Links:$PATH" PYTHONIOENCODING=utf-8
uv run --no-sync ...        # never let uv re-sync the environment
```

Timestamps for logs come from `date -Iseconds`, not guesses.

## 1. Is the user's app busy?

```bash
curl -s http://127.0.0.1:8765/api/jobs?status=running; curl -s http://127.0.0.1:8765/api/jobs?status=queued
```

- A job running or queued: don't use the GPU. Run CPU-only tests (`CUDA_VISIBLE_DEVICES=-1`) or wait.
- App open but idle: GPU tests are OK only if the user agreed to it, or they asked you to close the app (check it
  has no running jobs first, close only its own PID).

## 2. Tests: two foreground groups (memory is tight)

```bash
G1="tests/test_core.py tests/test_director.py tests/test_phase2.py tests/test_phase3.py tests/test_phase4.py tests/test_phase5.py tests/test_scan_and_fixtures.py tests/test_videos.py tests/test_timeline.py tests/test_docs.py tests/test_doctor.py"
G2=$(ls tests/test_*.py | grep -vxF -f <(tr ' ' '\n' <<<"$G1"))   # every other test file
uv run --no-sync pytest -q $G1
uv run --no-sync pytest -q $G2
```

Add `CUDA_VISIBLE_DEVICES=-1` when the GPU is
not yours. Tests set `SSSHOTS_REMOTE_DIR` and `SSSHOTS_UPLOAD_ROOT` in `tests/conftest.py`; never point them at the
user's real folders. Report failures with their output; don't call a run green that wasn't.

## 3. Pipeline commands and the user's projects

- Prefer scratch copies (in the scratchpad) of a project's input folder and `out/<slug>/` for experiments.
- Never overwrite `out/*/overrides.yaml`, exports, `final.mp4`/`history/`, or anything in the user's photo folders.
- A test server for browser checks: its own `--project-dir` (scratch), its own ports (e.g. 8797/8798),
  `--no-browser`, and `SSSHOTS_REMOTE_DIR` pointing at a scratch folder.

## 4. Stopping processes

- Stop only PIDs you started. Never `taskkill /T` (it closes the user's Chrome) and never kill by image name.
- After TaskStop on a background task, leftover `uv`/`python`/`pytest` children keep running: find them by the
  port they own (`Get-NetTCPConnection -LocalPort <port>`) and their parent chain, or by a scratch-folder path that
  appears only in their command line.
- Never match process command lines with a word that also appears in your own shell command (it matches and
  kills your own shell).

## 5. After a change

Update `.project_cognition/log.md` and `.state`, the active plan's status, `architecture.md`, `docs/USAGE.md` (and
`docs/REMOTE.md` for phone features). Settings changes: `uv run --no-sync ssshots docs`; schema changes:
`uv run --no-sync ssshots schema`. Commit only your own files by name (or `git add -u`), never `git add -A`; no
force-push. Keep private data (`config/my_brief.txt`, `config/directions/`, tokens, the user's email or
Tailscale name) out of commits; docs use placeholders like `laptop.tail1234.ts.net`.
