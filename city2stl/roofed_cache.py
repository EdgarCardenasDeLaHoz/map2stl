"""Pitched-roof building solids: one row per building on disk, misses built in worker processes.

``city_model._roofed`` builds each non-flat building from its footprint, tags and heights with
no other input (no terrain object): about 7 ms a building, so Granada's 3,000 pitched roofs cost
21 s, single-threaded Python, on every build whose layer-level ``city_solids`` entry misses
(any change of terrain, scale or style). This module keeps each building's solids in
``<CACHE_ROOT>/roofed_solids.sqlite`` and builds the ones it has not seen in a process pool.

The key hashes :data:`VERSION`, a digest of the roof code (``roofs.py`` and ``_roofed``'s own
source, so an edit to either misses every row), the footprint, the tags, the heights and the
style. Only the finished building is stored; a building whose roof failed is stored as the flat
fallback ``_roofed`` returns, exactly as a rebuild would produce it. The cache never raises:
every failure is logged and treated as a miss. Rows built in worker processes differ from the in-process build by a few faces on a whole city
(Granada: 778,880 against 778,882): pickling drops shapely's precision-grid flag on the footprint,
and re-applying the grid made it worse (778,930), so it is left as is.

Switches: ``MAP2STL_ROOFED_CACHE=0`` skips the disk cache, ``MAP2STL_ROOF_WORKERS=<n>`` sets the
worker count (0 or 1 builds in this process). Default: ``min(4, cpu // 2)`` worker processes,
used only when at least :data:`PARALLEL_MIN` buildings miss (a worker costs ~3 s to start).
"""
from __future__ import annotations

import hashlib
import inspect
import io
import json
import logging
import os
import sqlite3
import zlib
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import numpy as np

import geo2stl.cache as _gc

logger = logging.getLogger(__name__)

#: Bump when what a row means changes.
VERSION = 1
#: Fewer misses than this are built in this process.
PARALLEL_MIN = 200
_SQL_CHUNK = 900
_code_digest_value: str | None = None


def db_path() -> Path:
    """The cache file, under ``geo2stl.cache.CACHE_ROOT`` (read at call time)."""
    return Path(_gc.CACHE_ROOT) / "roofed_solids.sqlite"


def _enabled() -> bool:
    return os.environ.get("MAP2STL_ROOFED_CACHE", "1") != "0"


def _workers() -> int:
    raw = os.environ.get("MAP2STL_ROOF_WORKERS")
    if raw is not None and raw.strip().isdigit():
        return int(raw)
    return min(4, max(1, (os.cpu_count() or 2) // 2))


def code_digest() -> str:
    """A hash of the code that decides the solids: ``roofs.py`` and ``city_model._roofed``."""
    global _code_digest_value
    if _code_digest_value is None:
        from city2stl import city_model, roofs
        h = hashlib.sha1()
        h.update(Path(roofs.__file__).read_bytes())
        h.update(inspect.getsource(city_model._roofed).encode())
        h.update(inspect.getsource(city_model._roof).encode())
        h.update(inspect.getsource(city_model._part_height_m).encode())
        _code_digest_value = h.hexdigest()[:16]
    return _code_digest_value


def job_key(job: tuple, style, z_per_m: float) -> str:
    """The cache key of one ``(poly, props, z_floor, hi, cap, base)`` job."""
    poly, props, z_floor, hi, cap, base = job
    blob = json.dumps([VERSION, code_digest(), poly.wkb_hex, props, float(z_floor), float(hi),
                       float(cap), float(base), float(z_per_m), asdict(style)],
                      sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha1(blob.encode()).hexdigest()


def _pack(meshes: list) -> bytes:
    arrays = {}
    for i, (v, f) in enumerate(meshes):
        arrays[f"v{i}"] = np.asarray(v)
        arrays[f"f{i}"] = np.asarray(f)
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return zlib.compress(buf.getvalue(), 1)


def _unpack(blob: bytes) -> list:
    with np.load(io.BytesIO(zlib.decompress(blob)), allow_pickle=False) as z:
        n = len(z.files) // 2
        return [(z[f"v{i}"], z[f"f{i}"]) for i in range(n)]


def _lookup(keys: list[str]) -> dict[str, list]:
    path = db_path()
    if not keys or not path.exists():
        return {}
    out: dict[str, list] = {}
    try:
        with closing(sqlite3.connect(path, timeout=10)) as con:
            for i in range(0, len(keys), _SQL_CHUNK):
                chunk = keys[i:i + _SQL_CHUNK]
                q = "SELECT key, blob FROM roofed WHERE key IN (" + ",".join("?" * len(chunk)) + ")"
                for key, blob in con.execute(q, chunk):
                    try:
                        out[key] = _unpack(blob)
                    except Exception:   # noqa: BLE001 - a damaged row is a miss
                        logger.warning("roofed cache: unreadable row %s", key)
    except sqlite3.Error as exc:
        logger.warning("roofed cache read failed (%s); building without it", exc)
    return out


def _store(rows: list[tuple[str, list]]) -> None:
    if not rows:
        return
    path = db_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE IF NOT EXISTS roofed (key TEXT PRIMARY KEY, blob BLOB NOT NULL)")
            con.executemany("INSERT OR REPLACE INTO roofed VALUES (?, ?)",
                            [(k, _pack(m)) for k, m in rows])
            con.commit()
    except (sqlite3.Error, OSError) as exc:
        logger.warning("roofed cache write failed (%s); results are not kept", exc)


def _build_one(job: tuple, style, z_per_m: float) -> list:
    from city2stl.city_model import _roofed
    poly, props, z_floor, hi, cap, base = job
    return _roofed(poly, props, z_floor, hi, z_per_m, style, cap, base)


def _build_in_subprocesses(jobs: list[tuple], style, z_per_m: float, workers: int) -> list[list]:
    """Build *jobs* in *workers* fresh ``python -m city2stl.roofed_cache`` processes.

    Plain subprocesses, not ``multiprocessing``: a spawned pool re-imports the caller's
    ``__main__``, and a script without an ``if __name__ == "__main__"`` guard then re-runs
    itself in every worker. Jobs go out and results come back as pickles in a temp folder
    (this process's own data, not a cache). Jobs are dealt round-robin so the slices cost
    about the same.
    """
    import pickle
    import shutil
    import subprocess
    import sys
    import tempfile

    n = min(workers, len(jobs))
    tmp = Path(tempfile.mkdtemp(prefix="roofed-"))
    try:
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
               "PYTHONIOENCODING": "utf-8"}
        flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)   # keep the UI responsive
        procs = []
        for w in range(n):
            src, dst = tmp / f"in{w}.pkl", tmp / f"out{w}.pkl"
            src.write_bytes(pickle.dumps((jobs[w::n], style, z_per_m), protocol=4))
            log = (tmp / f"log{w}.txt").open("wb")
            procs.append((subprocess.Popen(
                [sys.executable, "-m", "city2stl.roofed_cache", str(src), str(dst)],
                env=env, stdout=log, stderr=log, creationflags=flags), dst, log))
        parts = []
        for proc, dst, log in procs:
            rc = proc.wait()
            log.close()
            if rc != 0 or not dst.exists():
                raise RuntimeError(f"roof worker exited with {rc}")
            parts.append(pickle.loads(dst.read_bytes()))
        out: list = [None] * len(jobs)
        for w, part in enumerate(parts):
            out[w::n] = part
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _main(argv: list[str]) -> int:
    import pickle
    src, dst = argv
    with open(src, "rb") as f:
        jobs, style, z_per_m = pickle.load(f)   # written by the parent a moment ago
    results = [_build_one(j, style, z_per_m) for j in jobs]
    with open(dst, "wb") as f:
        pickle.dump(results, f, protocol=4)
    return 0


def _build_many(jobs: list[tuple], style, z_per_m: float) -> list[list]:
    workers = _workers()
    if workers > 1 and len(jobs) >= PARALLEL_MIN:
        try:
            return _build_in_subprocesses(jobs, style, z_per_m, workers)
        except Exception as exc:   # noqa: BLE001 - a broken worker must not fail the build
            logger.warning("roof workers failed (%s); building in this process", exc)
    return [_build_one(j, style, z_per_m) for j in jobs]


def roofed_many(jobs: list[tuple], style, z_per_m: float) -> list[list]:
    """``[city_model._roofed(...) for each job]``, in order, from the cache where it has them.

    Each job is ``(poly, props, z_floor, hi, cap, base)`` (the arguments of ``_roofed`` after
    ``z_per_m`` and ``style``, with ``cap`` already including ``base``).
    """
    if not jobs:
        return []
    if not _enabled():
        return _build_many(jobs, style, z_per_m)
    keys = [job_key(j, style, z_per_m) for j in jobs]
    have = _lookup(list(dict.fromkeys(keys)))
    miss = [i for i, k in enumerate(keys) if k not in have]
    logger.info("roofed solids: %d buildings, %d cached, %d to build", len(jobs),
                len(jobs) - len(miss), len(miss))
    if miss:
        # identical keys (twin footprints) are built once
        first: dict[str, int] = {}
        for i in miss:
            first.setdefault(keys[i], i)
        order = list(first.values())
        built = _build_many([jobs[i] for i in order], style, z_per_m)
        _store([(keys[i], m) for i, m in zip(order, built, strict=True)])
        for i, m in zip(order, built, strict=True):
            have[keys[i]] = m
    return [have[k] for k in keys]


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
