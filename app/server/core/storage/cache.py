"""
core/storage/cache.py — App-side cache policy for map2stl.

The storage primitives (``CACHE_ROOT``, key helpers, array and OSM cache
read/write) live in ``geo2stl.cache`` so the libraries can use them without
importing the app. This module keeps what only the server needs: a fast array
cache writer (zlib level 1 instead of ``np.savez_compressed``'s level 6, plus an
off-event-loop ``write_array_cache_async``), pruning by TTL / entry count, the
whole-cache clear behind the inspector, and the one-time migration of legacy
plain-JSON OSM files at startup.

The fast writer produces an ordinary ``.npz`` (a zip of ``.npy`` members), so
``read_array_cache`` (``np.load``) reads both its files and the level-6 files
the older code wrote; no cache entry is invalidated.

``CACHE_ROOT`` is forwarded live from ``geo2stl.cache`` (see ``__getattr__``),
so patching ``geo2stl.cache.CACHE_ROOT`` redirects this module too.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

import geo2stl.cache as _gc

# Re-exported for app code; libraries import geo2stl.cache.
from geo2stl.cache import (  # noqa: F401
    NAMESPACE_TTL,
    make_cache_key,
    osm_cache_key,
    read_array_cache,
    read_osm_cache,
    write_osm_cache,
)
from geo2stl.cache_registry import (
    CACHES,
    DEFAULT_MAX_ENTRIES,
    MANUAL,
    ON_WRITE,
    CacheSpec,
    spec_for,
)
from geo2stl.geo import NSEW, BBox

logger = logging.getLogger(__name__)

# Fallback for a namespace no spec declares; declared ones take TTL, cap and prune rule
# from ``geo2stl.cache_registry.CACHES`` (``max_entries=None`` there means uncapped).
MAX_ENTRIES_PER_NAMESPACE = DEFAULT_MAX_ENTRIES
_UNDECLARED_TTL_S = 7 * 86400

# zlib level for array cache writes. Level 1 on a 1360x1600 float32 DEM: 0.22 s and
# 4.82 MB, against np.savez_compressed's level 6 at 1.14 s and 4.68 MB. ``None``
# stores the members uncompressed (15 ms write, 14 ms read, but 1.9x the disk, and
# masks that deflate 50x would stay full size).
ARRAY_CACHE_ZLIB_LEVEL: int | None = 1

# A lone .npz / .json half, or a .tmp file, younger than this may be a write in
# progress (the .npz lands before its sidecar), so prune leaves it alone.
ORPHAN_GRACE_SECONDS = 600


def __getattr__(name: str):
    if name == "CACHE_ROOT":
        return _gc.CACHE_ROOT
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ---------------------------------------------------------------------------
# Array cache writes
# ---------------------------------------------------------------------------

def _savez_fast(f, arrays: dict[str, np.ndarray],
                level: int | None = ARRAY_CACHE_ZLIB_LEVEL) -> None:
    """Write *arrays* to file object *f* in ``np.savez`` layout at zlib *level*.

    Same zip-of-``.npy`` members as ``np.savez_compressed``, so ``np.load`` reads
    it unchanged; only the deflate level differs. ``level=None`` stores them.
    """
    compression = zipfile.ZIP_STORED if level is None else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(f, mode="w", compression=compression,
                         compresslevel=level, allowZip64=True) as zf:
        for name, arr in arrays.items():
            with zf.open(f"{name}.npy", "w", force_zip64=True) as member:
                np.lib.format.write_array(member, np.asanyarray(arr), allow_pickle=False)


def write_array_cache(namespace: str, key: str,
                      arrays: dict[str, np.ndarray],
                      metadata: dict[str, Any] | None = None,
                      keep_dtype: bool = False,
                      compress: bool = True) -> None:
    """``geo2stl.cache.write_array_cache`` with the fast zlib-level-1 writer.

    ``compress=False`` stores the members uncompressed (``np.save`` speed; used by
    the ``dem_handle`` namespace, written on the request path).

    Same files and layout (``{key}.npz`` then its ``{key}.json`` sidecar, both
    atomic, sidecar last), same float32 downcast unless ``keep_dtype``. Errors are
    logged and the partial entry removed, never raised.
    """
    d = _gc.array_dir(namespace)
    npz_path = d / f"{key}.npz"
    json_path = d / f"{key}.json"
    try:
        save_dict = {k: (np.asarray(v) if keep_dtype else np.asarray(v).astype(np.float32))
                     for k, v in arrays.items()}
        kw = {} if compress else {"level": None}
        _gc.atomic_write(npz_path, lambda f: _savez_fast(f, save_dict, **kw))
        meta = dict(metadata or {})
        meta["_cached_at"] = time.time()
        _gc.atomic_write(json_path, lambda f: f.write(json.dumps(meta).encode()))
        logger.debug(f"Array cache written: {namespace}/{key} "
                     f"({npz_path.stat().st_size // 1024} KB)")
    except Exception as e:  # noqa: BLE001 reason: best-effort cache write; a failed write is cleaned up and logged, the caller keeps its data
        logger.warning(f"write_array_cache failed ({namespace}/{key}): {e}")
        for p in (npz_path, json_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                logger.debug('Could not delete cache file', exc_info=True)


async def write_array_cache_async(namespace: str, key: str,
                                  arrays: dict[str, np.ndarray],
                                  metadata: dict[str, Any] | None = None,
                                  keep_dtype: bool = False) -> None:
    """Run :func:`write_array_cache` in a worker thread, off the event loop.

    Never raises (the sync writer logs failures). Await it, or wrap it in
    ``asyncio.create_task`` to return first; in that case the caller must not
    mutate *arrays* afterwards, since the thread reads them later.
    """
    await asyncio.to_thread(write_array_cache, namespace, key, arrays,
                            metadata, keep_dtype)


# ---------------------------------------------------------------------------
# Pruning
# ---------------------------------------------------------------------------

def _entry_stem(name: str) -> str:
    """Cache key of a file: everything before the first dot.

    ``k.npz`` + ``k.json`` (array entry), ``k.json.gz`` (+ ``k.params.json`` in
    osm), ``k.tif`` (opentopo) and ``k.npz.<pid>.<tid>.tmp`` all map to ``k``.
    """
    return name.split(".", 1)[0]


def _is_orphan(stem: str, names: set[str]) -> bool:
    """True if the files of one entry are an incomplete half.

    An ``.npz`` without its ``.json`` sidecar (``read_array_cache`` treats it as
    stale forever), or only sidecars (``.json`` / ``.params.json``) with no payload.
    """
    if f"{stem}.npz" in names and f"{stem}.json" not in names:
        return True
    sidecars = {f"{stem}.json", f"{stem}.params.json"}
    return names <= sidecars


def prune_cache(namespace: str, ttl_seconds: int | None = None,
                max_entries: int | None = None,
                max_bytes: int | None = None,
                dry_run: bool = False) -> int | dict[str, int]:
    """Delete stale, orphaned or excess entries from ``CACHE_ROOT/namespace``.

    Files are grouped into entries by key (:func:`_entry_stem`), and an entry's
    files are always deleted together. In order:

    1. ``.tmp`` files and orphan halves (:func:`_is_orphan`) older than
       ``ORPHAN_GRACE_SECONDS``;
    2. entries whose newest file is older than the TTL (*ttl_seconds*, else
       the namespace's registry spec, else 7 days);
    3. oldest entries until at most *max_entries* (else the spec's cap; a spec with no
       cap keeps everything) remain and, when *max_bytes* is given, their total size is at most *max_bytes*.

    Only plain files directly inside the namespace directory are touched.
    Returns the number of files deleted. With *dry_run* nothing is deleted and
    the return is instead ``{"orphan": n, "ttl": n, "count_cap": n, "bytes": b}``:
    the files (and their total size) each reason would remove.
    """
    d = _gc.CACHE_ROOT / namespace
    if not d.is_dir():
        return {"orphan": 0, "ttl": 0, "count_cap": 0, "bytes": 0} if dry_run else 0

    spec = spec_for(namespace)
    ttl = ttl_seconds
    if ttl is None:
        ttl = spec.ttl_s if spec is not None and spec.ttl_s is not None else _UNDECLARED_TTL_S
    if max_entries is None:
        max_entries = ((spec.max_entries if spec.max_entries is not None else 1 << 60)
                       if spec is not None else MAX_ENTRIES_PER_NAMESPACE)
    now = time.time()
    deleted = 0
    by_reason = {"orphan": 0, "ttl": 0, "count_cap": 0, "bytes": 0}

    def _unlink(paths, reason: str, sizes: dict[Path, int]) -> None:
        nonlocal deleted
        for p in paths:
            if dry_run:
                by_reason[reason] += 1
                by_reason["bytes"] += sizes.get(p, 0)
                continue
            try:
                p.unlink()
                deleted += 1
            except FileNotFoundError:
                pass
            except OSError:
                logger.debug('Could not delete cache file during prune', exc_info=True)

    # Group files by key, recording (mtime, size) once per file.
    groups: dict[str, list[tuple[Path, float, int]]] = {}
    for f in d.iterdir():
        try:
            if not f.is_file():
                continue
            st = f.stat()
        except OSError:
            continue
        if f.name.endswith(".tmp"):
            if now - st.st_mtime > ORPHAN_GRACE_SECONDS:
                _unlink([f], "orphan", {f: st.st_size})
            continue
        groups.setdefault(_entry_stem(f.name), []).append((f, st.st_mtime, st.st_size))

    surviving: list[tuple[float, int, list[Path]]] = []
    for stem, items in groups.items():
        paths = [p for p, _, _ in items]
        newest = max(m for _, m, _ in items)
        age = now - newest
        sizes = {p: s for p, _, s in items}
        if age > ttl:
            _unlink(paths, "ttl", sizes)
        elif (age > ORPHAN_GRACE_SECONDS
              and _is_orphan(stem, {p.name for p in paths})):
            _unlink(paths, "orphan", sizes)
        else:
            surviving.append((newest, sum(sizes.values()), paths))

    # Over a cap: evict whole entries, oldest first.
    surviving.sort(key=lambda e: e[0])
    total = sum(e[1] for e in surviving)
    n = len(surviving)
    for _, size, paths in surviving:
        if n <= max_entries and (max_bytes is None or total <= max_bytes):
            break
        _unlink(paths, "count_cap", {})
        if dry_run:
            by_reason["bytes"] += size
        n -= 1
        total -= size

    if dry_run:
        return by_reason
    if deleted:
        logger.info(f"prune_cache({namespace}): deleted {deleted} files")
    return deleted


def _tree_bytes(path: Path) -> int:
    """Total size of a file, or of every file under a folder (0 when missing)."""
    try:
        if path.is_file():
            return path.stat().st_size
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    except OSError:
        return 0


def _spec_dirs(spec: CacheSpec) -> list[tuple[str, Path | None]]:
    """``(namespace, folder)`` pairs a spec covers under ``CACHE_ROOT``.

    A family expands to the directories whose name resolves to *it* (so an exact row or a
    longer family keeps its own folders). An outside-root spec resolves only ``~`` paths;
    other markers (``$ALIGN_TOOL``) give ``None``.
    """
    if spec.outside_root:
        loc = spec.location or ""
        return [(spec.name, Path(loc).expanduser() if loc.startswith("~") else None)]
    if spec.is_family:
        root = _gc.CACHE_ROOT
        if not root.is_dir():
            return []
        return [(d.name, d) for d in sorted(root.iterdir())
                if d.is_dir() and spec_for(d.name) is spec]
    return [(spec.name, _gc.CACHE_ROOT / (spec.location or spec.name))]


def prune_all_caches(dry_run: bool = False) -> dict[str, Any]:
    """Prune every cache declared in ``geo2stl.cache_registry.CACHES``.

    Returns ``{namespace: deleted_count}``. ``ttl_cap`` / ``ttl_only`` rows go through
    :func:`prune_cache` (wildcard rows expand to the folders on disk) and the uploads row
    through :func:`prune_upload_dirs`. ``manual`` and ``on_write`` rows are never deleted.

    With *dry_run* nothing is deleted and each value is the by-reason split (``orphan``,
    ``ttl``, ``count_cap``, ``bytes``); ``manual`` / ``on_write`` rows report
    ``{"policy": ..., "bytes": size}`` (sized by walking the tree, which is why that only
    happens here and never in the startup prune), and the uploads row reports
    ``{"ttl": n, "bytes": 0}``.
    """
    results: dict[str, Any] = {}
    for spec in CACHES:
        if spec.prune in (MANUAL, ON_WRITE):
            if spec.name == "library_sessions":
                continue                  # pruned with the uploads row (its sub-folders)
            for ns, path in _spec_dirs(spec):
                results[ns] = ({"orphan": 0, "ttl": 0, "count_cap": 0,
                                "bytes": _tree_bytes(path) if path is not None else 0,
                                "policy": spec.prune} if dry_run else 0)
        elif spec.kind == "uploads":
            results[spec.name] = prune_upload_dirs(dry_run=dry_run)
        else:
            for ns, _ in _spec_dirs(spec):
                results[ns] = prune_cache(ns, dry_run=dry_run)
    return results


def cache_inventory() -> list[dict[str, Any]]:
    """One row per (namespace, folder) the registry covers, for ``GET /api/cache``.

    Each row: ``name``, ``spec``, ``owner``, ``description``, ``kind``, ``policy``,
    ``ttl_days``, ``max_entries``, ``bbox_clear``, ``outside_root``, ``entries`` (distinct
    keys for a flat folder, files for a tree), ``bytes``, ``oldest_age_s`` and
    ``newest_age_s`` (None when empty). Walks every file, so call it off the event loop.
    """
    now = time.time()
    rows: list[dict[str, Any]] = []
    for spec in CACHES:
        for ns, path in _spec_dirs(spec):
            files: list[Path] = []
            if path is not None and path.is_dir():
                try:
                    files = [f for f in path.rglob("*") if f.is_file()]
                except OSError:
                    files = []
            elif path is not None and path.is_file():
                files = [path]
            size = 0
            mtimes: list[float] = []
            for f in files:
                try:
                    st = f.stat()
                except OSError:
                    continue
                size += st.st_size
                mtimes.append(st.st_mtime)
            flat = path is not None and path.is_dir() and all(f.parent == path for f in files)
            entries = (len({_entry_stem(f.name) for f in files if not f.name.endswith(".tmp")})
                       if flat else len(files))
            rows.append({
                "name": ns, "spec": spec.name, "owner": spec.owner,
                "description": spec.description, "kind": spec.kind, "policy": spec.prune,
                "ttl_days": None if spec.ttl_s is None else round(spec.ttl_s / 86400, 2),
                "max_entries": spec.max_entries, "bbox_clear": spec.bbox_clear,
                "outside_root": spec.outside_root, "entries": entries, "bytes": size,
                "oldest_age_s": round(now - min(mtimes), 1) if mtimes else None,
                "newest_age_s": round(now - max(mtimes), 1) if mtimes else None,
            })
    return rows


def _entry_bbox(paths: list[Path]) -> BBox | None:
    """``(north, south, east, west)`` recorded for one cache entry, or None.

    Reads the ``{key}.params.json`` sidecar (osm) or the ``{key}.json`` metadata
    sidecar (array entries) and accepts ``north/south/east/west`` at top level or
    under ``bbox`` (``bbox_format="dict"``), or ``bbox`` as a ``[west, south, east,
    north]`` list (``"wsen_list"``). Entries that record no bbox (their key is an opaque
    hash) give None, and so does an all-zero box: bbox-less test-mode writers store
    ``[0, 0, 0, 0]``, which would match nothing or everything near the origin.
    """
    for p in paths:
        if not (p.name.endswith(".params.json") or p.name.endswith(".json")):
            continue
        try:
            meta = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        raw = meta.get("bbox")
        try:
            if isinstance(raw, (list, tuple)):
                w, s_, e, n = (float(v) for v in raw)        # wsen_list
                out = (n, s_, e, w)
            else:
                box = raw if isinstance(raw, dict) else meta
                out = (float(box["north"]), float(box["south"]),
                       float(box["east"]), float(box["west"]))
        except (KeyError, TypeError, ValueError):
            continue
        if not any(out):
            return None
        try:
            return BBox(*out)
        except ValueError:     # an inverted or out-of-range record is no usable box
            continue
    return None


def _bbox_intersects(a: NSEW, b: NSEW) -> bool:
    """Whether two ``(north, south, east, west)`` boxes overlap (touching counts)."""
    n1, s1, e1, w1 = a
    n2, s2, e2, w2 = b
    return (min(n1, n2) >= max(s1, s2)) and (min(e1, e2) >= max(w1, w2))


def clear_bbox_cache(north: float, south: float,
                     east: float, west: float) -> dict[str, Any]:
    """Delete cached entries whose recorded bbox intersects the given one.

    Cache keys are MD5 hashes, so the bbox is read from each entry's sidecar
    (:func:`_entry_bbox`: osm ``.params.json``, array ``.json`` metadata) for the
    registry specs with ``bbox_clear``. Entries that record no bbox are left alone and counted as skipped; ``.tmp`` files are
    never touched. Blocking: call from a worker thread.

    Returns ``{"deleted": {namespace: files}, "skipped_no_bbox": {namespace: files}}``.
    """
    target: NSEW = (north, south, east, west)
    deleted: dict[str, int] = {}
    skipped: dict[str, int] = {}

    # Only specs declared bbox_clear; dem_handle stays out (an open region's dem_id must
    # keep working).
    for ns in [c.name for c in CACHES if c.bbox_clear and not c.is_family]:
        d = _gc.CACHE_ROOT / ns
        if not d.is_dir():
            continue
        groups: dict[str, list[Path]] = {}
        for f in d.iterdir():
            if f.name.endswith(".tmp") or not f.is_file():
                continue
            groups.setdefault(_entry_stem(f.name), []).append(f)
        n_del = n_skip = 0
        for paths in groups.values():
            box = _entry_bbox(paths)
            if box is None:
                n_skip += len(paths)
            elif _bbox_intersects(box.as_nsew(), target):
                for f in paths:
                    try:
                        f.unlink()
                        n_del += 1
                    except FileNotFoundError:
                        pass
                    except OSError:
                        logger.debug('Could not delete cache file during clear', exc_info=True)
        if n_del:
            deleted[ns] = n_del
        if n_skip:
            skipped[ns] = n_skip

    if deleted:
        logger.info(f"clear_bbox_cache: deleted {deleted}")
    return {"deleted": deleted, "skipped_no_bbox": skipped}


UPLOAD_NAMESPACE = "mesh_imports"


def prune_upload_dirs(root: Path | None = None, ttl_seconds: int | None = None,
                      dry_run: bool = False) -> int | dict[str, int]:
    """Delete upload directories under *root* (default ``CACHE_ROOT/mesh_imports``)
    whose newest file is older than the TTL (the ``mesh_imports`` registry spec,
    else 7 days). Whole directories go, like entries in :func:`prune_cache`.
    ``library_sessions`` (keyed scratch, not uploads) is pruned by the same age rule.
    Returns the number of directories removed; with *dry_run* it deletes nothing
    and returns ``{"ttl": n, "bytes": 0}`` (the directories that would go).
    """
    import shutil
    base = root if root is not None else _gc.CACHE_ROOT / UPLOAD_NAMESPACE
    if not base.is_dir():
        return {"ttl": 0, "bytes": 0} if dry_run else 0
    spec = spec_for(UPLOAD_NAMESPACE)
    ttl = ttl_seconds if ttl_seconds is not None else (
        spec.ttl_s if spec is not None and spec.ttl_s is not None else _UNDECLARED_TTL_S)
    now = time.time()

    def _newest(d: Path) -> float:
        newest = 0.0
        try:
            newest = d.stat().st_mtime
            for f in d.rglob("*"):
                try:
                    newest = max(newest, f.stat().st_mtime)
                except OSError:
                    pass
        except OSError:
            pass
        return newest

    dirs: list[Path] = []
    for d in base.iterdir():
        if not d.is_dir():
            continue
        if d.name == "library_sessions":
            dirs.extend(c for c in d.iterdir() if c.is_dir())
        else:
            dirs.append(d)
    removed = 0
    for d in dirs:
        if now - _newest(d) > ttl:
            if dry_run:
                removed += 1
                continue
            try:
                shutil.rmtree(d)
                removed += 1
            except OSError:
                logger.debug('Could not delete upload dir during prune', exc_info=True)
    if dry_run:
        return {"ttl": removed, "bytes": 0}
    if removed:
        logger.info(f"prune_upload_dirs: removed {removed} directories")
    return removed
