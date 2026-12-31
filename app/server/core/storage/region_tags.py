"""
core/storage/region_tags.py — region tags (stored as JSON arrays) and ski-area detection.

Tags live in the ``regions`` table (``tags``, ``tags_auto``, ``tags_removed``).
``detect_ski`` walks every saved region of at most ``SKI_DETECT_MAX_DIAGONAL_KM``,
sequentially, and tags those holding at least ``SKI_MIN_PISTES`` OSM pistes: first
from the cached trails answer (``geo2stl.trails``), else one Overpass count query.
A tag the user removed (``tags_removed``) is never re-added. One worker thread at a
time, a ``JobRegistry`` job (``/api/jobs/{id}`` finds and cancels it).
"""

from __future__ import annotations

import json
import logging
import math

from app.server.core import jobs as _jobs
from app.server.core.storage import db as _db
from city2stl.city_model import trail_kind
from geo2stl.cache import read_json_cache
from geo2stl.trails import TRAILS_CACHE_NAMESPACE, trails_cache_key

logger = logging.getLogger(__name__)

SKI_DETECT_MAX_DIAGONAL_KM = 50.0
SKI_MIN_PISTES = 3
SKI_TAG = "ski"

_registry = _jobs.JobRegistry("ski-detect", ttl=900)


# ---------------------------------------------------------------------------
# Tag lists
# ---------------------------------------------------------------------------

def normalize_tags(values) -> list[str]:
    """Strip, lowercase, dedupe (order kept) and drop empty entries."""
    out: list[str] = []
    for v in values or []:
        t = str(v).strip().lower()
        if t and t not in out:
            out.append(t)
    return out


def parse_tags(raw) -> list[str]:
    """A stored JSON array (or None / bad text) as a normalised list."""
    if isinstance(raw, list):
        return normalize_tags(raw)
    try:
        v = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return normalize_tags(v) if isinstance(v, list) else []


def resolve_tags(current: tuple[list, list, list], tags, tags_auto, tags_removed):
    """``(tags, tags_auto, tags_removed)`` after applying the given values.

    ``current`` is the stored triple; a ``None`` argument keeps that part. The result
    is normalised and ``tags_auto`` is clipped to ``tags``.
    """
    t = normalize_tags(current[0] if tags is None else tags)
    a = normalize_tags(current[1] if tags_auto is None else tags_auto)
    r = normalize_tags(current[2] if tags_removed is None else tags_removed)
    return t, [x for x in a if x in t], r


def dump_tags(values: list[str]) -> str:
    return json.dumps(values)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def diagonal_km(north: float, south: float, east: float, west: float) -> float:
    """Bbox diagonal in km (equirectangular, at the mid latitude)."""
    lat = math.radians((north + south) / 2)
    dy = (north - south) * 111.32
    dx = (east - west) * 111.32 * math.cos(lat)
    return math.hypot(dx, dy)


def _cached_has_ski(row) -> bool:
    """True when the cached trails answer for this bbox holds a ski feature."""

    key = trails_cache_key(row["north"], row["south"], row["east"], row["west"])
    cached = read_json_cache(TRAILS_CACHE_NAMESPACE, key)
    if not isinstance(cached, dict):
        return False
    for fc in cached.values():
        for f in (fc or {}).get("features", []):
            props = f.get("properties") or {}
            if trail_kind(props) == "ski" or any(str(k).startswith("piste:") for k in props):
                return True
    return False


def _count_pistes(row) -> int:
    """Number of piste ways and relations in the bbox (one Overpass count query)."""
    from geo2stl.osm import overpass_query  # lazy: patched test_registration_init.py

    bb = f"({row['south']},{row['west']},{row['north']},{row['east']})"
    q = (f'[out:json][timeout:60];(way["piste:type"]{bb};'
         f'relation["piste:type"]{bb};);out count;')
    elements = overpass_query(q, timeout_s=60)
    for el in elements or []:
        t = el.get("tags") or {}
        if "total" in t:
            return int(t["total"])
        return sum(int(t.get(k, 0) or 0) for k in ("ways", "relations"))
    return 0


def _save_ski(name: str) -> None:
    with _db.get_db() as conn:
        r = conn.execute("SELECT tags, tags_auto FROM regions WHERE name=?", (name,)).fetchone()
        if r is None:
            return
        tags = parse_tags(r["tags"])
        auto = parse_tags(r["tags_auto"])
        if SKI_TAG not in tags:
            tags.append(SKI_TAG)
        if SKI_TAG not in auto:
            auto.append(SKI_TAG)
        conn.execute("UPDATE regions SET tags=?, tags_auto=? WHERE name=?",
                     (dump_tags(tags), dump_tags(auto), name))
        conn.commit()


def _run(job: _jobs.Job) -> None:
    counts = {"checked": 0, "total": 0, "found": 0, "skipped": 0}
    job.result = counts
    _db.init_db()
    with _db.get_db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT name, north, south, east, west, tags, tags_removed FROM regions "
            "ORDER BY name").fetchall()]
    eligible = []
    for r in rows:
        too_big = diagonal_km(r["north"], r["south"], r["east"], r["west"]) > SKI_DETECT_MAX_DIAGONAL_KM
        if too_big or SKI_TAG in parse_tags(r["tags_removed"]):
            counts["skipped"] += 1
        else:
            eligible.append(r)
    counts["total"] = len(eligible)
    for r in eligible:
        job.check_cancel()
        job.update(counts["checked"] * 100 // counts["total"], f"Checking {r['name']}")
        try:
            if SKI_TAG in parse_tags(r["tags"]):
                counts["found"] += 1
            elif _cached_has_ski(r):
                _save_ski(r["name"])
                counts["found"] += 1
            elif _count_pistes(r) >= SKI_MIN_PISTES:
                _save_ski(r["name"])
                counts["found"] += 1
        except Exception as e:  # one bad region must not stop the run  # noqa: BLE001 reason: one bad region must not stop the run; the cause is shown in the job message
            logger.warning("ski detection failed for %r: %s", r["name"], e)
            job.update(job.progress, f"{r['name']}: {e}")
        counts["checked"] += 1
    job.update(100, job.message)
    msg = job.message
    if msg.startswith("Checking") or not counts["total"]:
        msg = f"Checked {counts['checked']} regions, {counts['found']} ski"
    job.finish("done", msg)


def start_detect_ski() -> str:
    """Start the detection thread (or return the id of the one already running)."""
    job = _registry.start(lambda tid: _jobs.Job(task_id=tid, message="Starting"),
                          _run, join_identical={})
    return job.task_id


def get_status(task_id: str) -> dict | None:
    job = _registry.get(task_id)
    if job is None:
        return None
    c = job.result or {}
    snap = job.snapshot()
    return {"task_id": job.task_id, "status": job.status, "progress": job.progress,
            "checked": c.get("checked", 0), "total": c.get("total", 0),
            "found": c.get("found", 0), "skipped": c.get("skipped", 0),
            "message": job.message, "error": job.error, "alive": snap["alive"]}
