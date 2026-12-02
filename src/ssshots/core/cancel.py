"""Cancelling a running job (PLAN_003 R2): a flag per thread, checked at safe points.

The job's thread runs inside `active(token)`. Progress messages, every frame written to the encoder and every external
tool (ffmpeg, ffprobe, exiftool) check the flag; a set flag raises `Cancelled` and stops the tool's process. Work inside a
model (the AI director thinking) can only stop at its next progress message.

`Cancelled` derives from BaseException, like KeyboardInterrupt, so the pipeline's broad `except Exception` handlers
(which skip one bad file and carry on) don't swallow it.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

_local = threading.local()


class Cancelled(BaseException):
    pass


class Token:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@contextmanager
def active(token: Token) -> Iterator[Token]:
    prev = getattr(_local, "token", None)
    _local.token = token
    try:
        yield token
    finally:
        _local.token = prev


def current() -> Token | None:
    return getattr(_local, "token", None)


def check() -> None:
    t = current()
    if t is not None and t.cancelled:
        raise Cancelled("cancelled")
