"""
core/export/terrain_warmup.py -- build the full terrain solid in the background after a preview.

F-PREVIEWREUSE step 4. A plain preview computes the same heightfield the export will mesh;
building ``terrain_solid(..., cache=True)`` then (while the user looks at the preview) puts
it in the ``city_terrain`` cache, so the export hits it. One daemon worker, one pending slot:
a newer request replaces an older pending one, and :func:`cancel` (an export starting) drops
the pending one. A job already running cannot be interrupted; it only writes a cache entry.

Off by default under pytest (``PYTEST_CURRENT_TEST`` set) unless a test sets ``ENABLED``.
Nothing here is awaited by a request: :func:`submit` returns at once.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)

#: ``None`` = automatic (on, except while pytest runs); tests set True / False.
ENABLED: bool | None = None

_lock = threading.Lock()
_pending: Callable[[], None] | None = None
_worker: threading.Thread | None = None
_idle = threading.Event()
_idle.set()


def enabled() -> bool:
    if ENABLED is not None:
        return ENABLED
    return "PYTEST_CURRENT_TEST" not in os.environ


def submit(job: Callable[[], None]) -> bool:
    """Queue *job*, replacing any pending one. Returns False when warm-up is disabled."""
    global _pending, _worker
    if not enabled():
        return False
    with _lock:
        _pending = job
        _idle.clear()
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name="terrain-warmup", daemon=True)
            _worker.start()
    return True


def cancel() -> None:
    """Drop the pending job (an export is starting); a running one finishes on its own."""
    global _pending
    with _lock:
        _pending = None


def wait_idle(timeout: float = 30.0) -> bool:
    """Block until nothing is pending or running (tests)."""
    return _idle.wait(timeout)


def _run() -> None:
    global _pending, _worker
    while True:
        with _lock:
            job, _pending = _pending, None
            if job is None:
                _worker = None
                _idle.set()
                return
        try:
            job()
        except Exception:  # noqa: BLE001 reason: best-effort warm-up; the export builds the solid itself
            logger.debug("terrain warm-up failed", exc_info=True)
