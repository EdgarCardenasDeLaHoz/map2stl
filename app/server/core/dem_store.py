"""DEM handles: an opaque id for the exact grid /api/terrain/dem returned.

Export used to find the DEM by re-deriving its disk-cache key from settings the
client sent a second time. Any disagreement about a field, a default or a
coercion made the lookup miss, and the user got "Missing DEM data" long after
the mistake (it happened twice). With a handle the server keeps the grid the
user is looking at, after projection and clipping, and export asks for it by
id: nothing is re-derived, so nothing can disagree.

Grids stay in memory up to MEMORY_LIMIT, then spill to .npy under the cache
root (disk I/O happens outside the store lock); a spill file is deleted when its
handle is dropped, and leftovers from earlier runs are removed at import;
handles expire after TTL_SECONDS. Handles do not survive a restart; an
unknown id raises DemGone, which the server maps to 410 "reload the DEM".
See docs/plans/active/F-FE1-vue-consolidation.md.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np

from app.server.core.cache import CACHE_ROOT

logger = logging.getLogger(__name__)

TTL_SECONDS = 60 * 60
MEMORY_LIMIT = 8
STORE_DIR = CACHE_ROOT / "dem_handles"


class DemGone(LookupError):
    """A dem_id that never existed, expired, or was lost to a server restart."""

    def __init__(self, dem_id: str):
        super().__init__(f"DEM {dem_id} is no longer available; reload the DEM and try again")
        self.dem_id = dem_id


@dataclass
class _Entry:
    dem_id: str
    bbox: dict
    created_at: float = field(default_factory=time.time)
    array: np.ndarray | None = None   # None once spilled to disk
    spilling: bool = False            # a thread is writing .npy right now (array still valid)
    dropped: bool = False             # removed from the store; its file must not outlive it
    # Serialises file I/O for this handle: a get() of a spilled grid waits for an
    # in-flight spill to finish writing before it reads the file.
    io_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @property
    def path(self):
        return STORE_DIR / f"{self.dem_id}.npy"


def purge_spill_dir() -> None:
    """Remove spill files left by earlier runs (handles do not survive a restart)."""
    try:
        for f in STORE_DIR.glob("*.npy"):
            f.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not clear stale DEM spill files in %s: %s", STORE_DIR, exc)


class DemStore:
    """Thread-safe id -> grid store: LRU resident set, disk spill, TTL sweep.

    The lock guards the table only; np.save / np.load run outside it.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    def put(self, grid: np.ndarray, bbox: dict) -> str:
        """Store a grid. May write spill files: call from a thread in async code."""
        entry = _Entry(uuid.uuid4().hex[:16], dict(bbox), array=np.asarray(grid, dtype=np.float32))
        with self._lock:
            self._entries[entry.dem_id] = entry
            dead = self._sweep_locked()
            victims = self._pick_victims_locked()
        self._finish_drops(dead)
        self._spill(victims)
        return entry.dem_id

    def get(self, dem_id: str) -> tuple[np.ndarray, dict]:
        """Return (grid, bbox) for a handle, reloading a spilled grid. Raises DemGone."""
        with self._lock:
            entry = self._entries.get(dem_id)
            if entry is None or time.time() - entry.created_at > TTL_SECONDS:
                dead = self._drop_locked(dem_id)
                expired = True
            else:
                expired = False
                dead = None
                self._entries.move_to_end(dem_id)
                array = entry.array
        if expired:
            self._finish_drops([dead] if dead else [])
            raise DemGone(dem_id)
        if array is not None:
            return array, entry.bbox
        # Spilled: read the file outside the store lock. io_lock makes us wait for a
        # spill still writing it (array is only cleared after the write completes).
        with entry.io_lock:
            if entry.array is not None:       # another reader reloaded it first
                return entry.array, entry.bbox
            try:
                array = np.load(entry.path)
            except OSError:
                logger.warning("DEM handle %s spilled but %s is unreadable", dem_id, entry.path)
                with self._lock:
                    dead = self._drop_locked(dem_id)
                self._finish_drops([dead] if dead else [])
                raise DemGone(dem_id) from None
        with self._lock:
            if entry.dropped:
                raise DemGone(dem_id)
            entry.array = array
            victims = self._pick_victims_locked()
        self._spill(victims)
        return array, entry.bbox

    def _pick_victims_locked(self) -> list[_Entry]:
        """Choose the least-recent resident entries beyond the limit and mark them."""
        resident = [e for e in self._entries.values() if e.array is not None and not e.spilling]
        victims = resident[: max(0, len(resident) - MEMORY_LIMIT)]
        for e in victims:
            e.spilling = True
        return victims

    def _spill(self, victims: list[_Entry]) -> None:
        """Write victims to disk (no store lock held), then release their arrays."""
        for entry in victims:
            saved = False
            with entry.io_lock:
                try:
                    STORE_DIR.mkdir(parents=True, exist_ok=True)
                    np.save(entry.path, entry.array)
                    saved = True
                except OSError as exc:
                    # Keeping it resident beats losing a DEM an export may be about to use.
                    logger.warning("Could not spill DEM handle %s: %s", entry.dem_id, exc)
                with self._lock:
                    entry.spilling = False
                    if saved and not entry.dropped:
                        entry.array = None
                    dropped = entry.dropped
            if dropped:      # dropped while we were writing: do not leave the file behind
                entry.path.unlink(missing_ok=True)

    def _sweep_locked(self) -> list[_Entry]:
        cutoff = time.time() - TTL_SECONDS
        dead = [self._drop_locked(k) for k, e in list(self._entries.items()) if e.created_at < cutoff]
        return [d for d in dead if d is not None]

    def _drop_locked(self, dem_id: str) -> _Entry | None:
        """Remove from the table; the caller deletes the file via _finish_drops."""
        entry = self._entries.pop(dem_id, None)
        if entry is not None:
            entry.dropped = True
        return entry

    def _finish_drops(self, dead: list[_Entry]) -> None:
        for entry in dead:
            if not entry.spilling:           # an in-flight spill deletes its own file
                try:
                    entry.path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not delete DEM spill file %s: %s", entry.path, exc)


dem_store = DemStore()
