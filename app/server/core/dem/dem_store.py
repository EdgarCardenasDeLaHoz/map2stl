"""DEM handles: an opaque id for the exact grid /api/terrain/dem returned.

Export used to find the DEM by re-deriving its disk-cache key from settings the
client sent a second time. Any disagreement about a field, a default or a
coercion made the lookup miss, and the user got "Missing DEM data" long after
the mistake (it happened twice). With a handle the server keeps the grid the
user is looking at, after projection and clipping, and export asks for it by
id: nothing is re-derived, so nothing can disagree.

Each handle is written through to the disk array cache (namespace ``dem_handle``:
an uncompressed ``.npz`` plus its ``.json`` sidecar holding the bbox and the
settings that made the grid) and read back on a miss, so a handle survives a
restart and is visible to other workers sharing the cache root. The in-memory
layer is an LRU of MEMORY_LIMIT grids; eviction just drops the array, because the
disk copy is the source of truth. Handles expire with the namespace TTL
(``geo2stl.cache_registry`` row ``dem_handle``, pruned at startup). An unknown,
expired or unreadable id raises DemGone, which the server maps to 410 "reload
the DEM". See docs/plans/done/F-DEMSTORE-persistent-dem-handles.md.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from app.server.core.storage.cache import read_array_cache, write_array_cache
from geo2stl.cache_registry import spec_for
from geo2stl.errors import GoneError
from geo2stl.geo import BBox

logger = logging.getLogger(__name__)

NAMESPACE = "dem_handle"
TTL_SECONDS = spec_for(NAMESPACE).ttl_s
MEMORY_LIMIT = 8
FORMAT_VERSION = 1
_ID_RE = re.compile(r"^[0-9a-f]{16}$")   # ids become file names: nothing else is looked up


class DemGone(LookupError, GoneError):
    """A dem_id that never existed, expired, or whose cache entry is gone."""

    http_status = 410

    def __init__(self, dem_id: str):
        super().__init__(f"DEM {dem_id} is no longer available; reload the DEM and try again")
        self.dem_id = dem_id


@dataclass
class _Entry:
    array: np.ndarray
    bbox: dict
    cached_at: float


class DemStore:
    """Thread-safe id -> grid store: write-through to disk, LRU memory, read-through.

    The lock guards the table only; cache reads and writes run outside it.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    def put(self, grid: np.ndarray, bbox: BBox | dict, meta: dict | None = None) -> str:
        """Store a grid and write it to the cache. Does disk I/O: call from a thread.

        *meta* (source, projection, clip, dim, ... and ``dem_cache_key``) is kept in
        the sidecar as provenance. A failed write is logged and the handle still
        works from memory until it is evicted.
        """
        array = np.asarray(grid, dtype=np.float32)
        box = (bbox.to_dict() if isinstance(bbox, BBox)
               else {k: bbox[k] for k in ("north", "south", "east", "west")})
        dem_id = uuid.uuid4().hex[:16]
        entry = _Entry(array, box, time.time())
        self._remember(dem_id, entry)
        sidecar = dict(meta or {})
        sidecar.update(bbox=box, shape=list(array.shape), format=FORMAT_VERSION)
        write_array_cache(NAMESPACE, dem_id, {"dem": array}, sidecar,
                          keep_dtype=True, compress=False)
        return dem_id

    def get(self, dem_id: str) -> tuple[np.ndarray, dict]:
        """Return (grid, bbox) for a handle, reading the cache on a miss. Raises DemGone."""
        if not _ID_RE.match(dem_id or ""):
            raise DemGone(dem_id)
        with self._lock:
            entry = self._entries.get(dem_id)
            if entry is not None and time.time() - entry.cached_at > TTL_SECONDS:
                del self._entries[dem_id]
                entry = None
            if entry is not None:
                self._entries.move_to_end(dem_id)
                return entry.array, entry.bbox
        entry = self._load(dem_id)
        if entry is None:
            raise DemGone(dem_id)
        self._remember(dem_id, entry)
        return entry.array, entry.bbox

    def _load(self, dem_id: str) -> _Entry | None:
        hit = read_array_cache(NAMESPACE, dem_id)      # None if missing, stale or unreadable
        if hit is None:
            return None
        arrays, meta = hit
        box = meta.get("bbox")
        try:
            bbox = {k: float(box[k]) for k in ("north", "south", "east", "west")}
        except (KeyError, TypeError, ValueError):
            logger.warning("DEM handle %s has no usable bbox in its sidecar", dem_id)
            return None
        array = arrays.get("dem")
        if array is None or array.ndim != 2:
            logger.warning("DEM handle %s has no 2-D 'dem' array", dem_id)
            return None
        return _Entry(np.asarray(array, dtype=np.float32), bbox, float(meta.get("_cached_at", 0)))

    def _remember(self, dem_id: str, entry: _Entry) -> None:
        with self._lock:
            self._entries[dem_id] = entry
            self._entries.move_to_end(dem_id)
            while len(self._entries) > MEMORY_LIMIT:
                self._entries.popitem(last=False)      # the disk copy remains


dem_store = DemStore()
