"""
routers/regions.py — /api/regions/* CRUD endpoints.

Extracted from location_picker.py (backend refactor, step 6).
Step 12: reads/writes SQLite via core/storage/db.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.api_models import regions as m
from app.api_models.errors import Problem
from app.defaults import region_defaults
from app.server.core.city.landmarks import (
    delete_region_override,
    load_region_overrides,
    save_region_override,
)
from app.server.core.responses import locate
from app.server.core.storage.db import get_db, init_db
from app.server.core.storage.printed_models import printed_report
from app.server.core.storage.region_tags import (
    dump_tags,
    get_status,
    parse_tags,
    resolve_tags,
    start_detect_ski,
)
from app.server.core.validation import model_to_dict
from city2stl.landmarks import LandmarkError, load_parts_files
from geo2stl.dem_registry import DEM_SOURCES
from geo2stl.errors import InputError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["regions"])

# Bodies of the error statuses the routes return (``{"error": message}``).
_ERR = {"model": Problem}
# ``response_model_exclude_unset``: a field the route did not return is never added as a default.
_MODEL: dict[str, Any] = {"response_model_exclude_unset": True}


# ---------------------------------------------------------------------------
# Schema imports
# ---------------------------------------------------------------------------
from app.server.schemas import RegionCreate, RegionParameters  # noqa: E402

# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------

#: What a region route's database work can raise: sqlite, the file under it, a stored JSON blob.
_DB_ERRORS = (sqlite3.Error, OSError, ValueError)

_TAG_FIELDS = ("tags", "tags_auto", "tags_removed")
_PARAM_FIELDS = ("dim", "depth_scale", "water_scale",
                 "height", "base", "subtract_water", "sat_scale")
# Every regions column except the `name` key (copied as-is by a rename).
_REGION_COLUMNS = ("label", "description", "notes", "north", "south", "east", "west",
                   *_PARAM_FIELDS, "tags", "tags_auto", "tags_removed")


def _row_to_region(row) -> dict:
    """Convert a sqlite3.Row (from regions table) to the API region dict."""
    r = dict(row)
    params = {k: r.pop(k) for k in _PARAM_FIELDS if k in r}
    # subtract_water is stored as INTEGER 0/1
    if "subtract_water" in params:
        params["subtract_water"] = bool(params["subtract_water"])
    r["parameters"] = params
    for k in _TAG_FIELDS:
        r[k] = parse_tags(r.get(k))
    return r


def _ensure_db() -> None:
    """Create the database schema on first use."""
    init_db()


def _bbox_iou(a: dict, b: dict) -> float:
    """Intersection-over-union of two {north,south,east,west} bboxes.

    Plain planar IoU on lat/lon degrees — fine for the small, roughly
    similar-latitude bboxes this is used to compare (candidate cities),
    not a precise geodesic area calculation.
    """
    ix0, iy0 = max(a["west"], b["west"]), max(a["south"], b["south"])
    ix1, iy1 = min(a["east"], b["east"]), min(a["north"], b["north"])
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    area_a = max(0.0, a["east"] - a["west"]) * max(0.0, a["north"] - a["south"])
    area_b = max(0.0, b["east"] - b["west"]) * max(0.0, b["north"] - b["south"])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def find_overlapping_region(bbox: dict, min_iou: float = 0.5) -> dict | None:
    """Return the saved region with the highest bbox IoU against `bbox`, if
    it clears `min_iou`; otherwise None. Used by F-MESHIMPORT auto-register
    to reuse an existing region rather than creating a near-duplicate.
    """
    _ensure_db()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT name, label, description, north, south, east, west FROM regions"
        ).fetchall()
    best_name, best_iou = None, 0.0
    for row in rows:
        r = dict(row)
        iou = _bbox_iou(bbox, r)
        if iou > best_iou:
            best_name, best_iou = r["name"], iou
    if best_name is not None and best_iou >= min_iou:
        return {"name": best_name, "iou": best_iou}
    return None


def _unique_region_name(base_name: str) -> str:
    """Return base_name, or base_name suffixed with " (2)", " (3)", ... if
    base_name already exists (regions.name is a primary key; POST /api/regions
    silently overwrites on collision, which auto-register should never do to
    an existing, possibly-customised region)."""
    _ensure_db()
    with get_db() as conn:
        existing = {r["name"] for r in conn.execute("SELECT name FROM regions").fetchall()}
    if base_name not in existing:
        return base_name
    i = 2
    while f"{base_name} ({i})" in existing:
        i += 1
    return f"{base_name} ({i})"


def find_or_create_region_for_bbox(
    bbox: dict, label_hint: str, min_iou: float = 0.5,
) -> dict:
    """Reuse a saved region whose bbox overlaps `bbox` by >= min_iou, else
    create a new one named after `label_hint` (de-duplicated if needed).

    Returns {"name": str, "created": bool, "iou": float|None}.
    """
    match = find_overlapping_region(bbox, min_iou=min_iou)
    if match is not None:
        return {"name": match["name"], "created": False, "iou": match["iou"]}

    name = _unique_region_name(label_hint.strip() or "Untitled region")
    _ensure_db()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO regions (name, label, description, north, south, east, west) "
            "VALUES (?,?,?,?,?,?,?)",
            (name, label_hint, "Created by F-MESHIMPORT auto-register",
             bbox["north"], bbox["south"], bbox["east"], bbox["west"]),
        )
        conn.commit()
    logger.info(f"auto-register: created new region {name!r} for bbox {bbox}")
    return {"name": name, "created": True, "iou": None}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/api/regions", response_model=m.RegionList, responses={500: _ERR}, **_MODEL)
async def list_regions():
    """Return all saved geographic regions."""
    try:
        _ensure_db()
        with get_db() as conn:
            rows = conn.execute(
                "SELECT name, label, description, north, south, east, west, "
                "dim, depth_scale, water_scale, height, base, subtract_water, sat_scale, notes, "
                "tags, tags_auto, tags_removed "
                "FROM regions ORDER BY name"
            ).fetchall()
        regions = [_row_to_region(r) for r in rows]
        return {"regions": regions}
    except _DB_ERRORS as e:
        logger.error(f"Error reading regions: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


@router.get("/api/regions/printed", response_model=m.PrintedModels, responses={500: _ERR}, **_MODEL)
async def printed_regions():
    """Regions that have a printed model file (``core/storage/printed_models.py``); scans in a thread."""
    try:
        _ensure_db()
        with get_db() as conn:
            names = [r[0] for r in conn.execute("SELECT name FROM regions").fetchall()]
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, printed_report, names)
    except Exception as e:  # noqa: BLE001 reason: route boundary, a scan of user files can fail any way; answers 500 with the message
        logger.error(f"Error scanning printed models: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


@router.post("/api/regions/detect-ski", response_model=m.DetectSkiStarted, status_code=202, **_MODEL)
async def detect_ski(response: Response):
    """Start (or join) the background ski-area detection; ``{"task_id"}``."""
    task_id = start_detect_ski()
    locate(response, task_id)
    return {"task_id": task_id}


@router.get("/api/regions/detect-ski/status/{task_id}", response_model=m.DetectSkiStatus, deprecated=True,
            responses={404: _ERR}, **_MODEL)
async def detect_ski_status(task_id: str):
    """Progress of a detection run (``region_tags.get_status``); 404 for an unknown id."""
    st = get_status(task_id)
    if st is None:
        return JSONResponse(content={"error": "Unknown task"}, status_code=404)
    return st


@router.post("/api/regions", status_code=201, response_model=m.RegionSaved, responses={400: _ERR, 500: _ERR}, **_MODEL)
async def create_region(region: RegionCreate, response: Response):
    """Save a new geographic region."""
    try:
        _ensure_db()
        params = region.parameters or RegionParameters()
        new_tags = resolve_tags(([], [], []), region.tags, region.tags_auto, region.tags_removed)
        with get_db() as conn:
            # An upsert, not INSERT OR REPLACE: REPLACE deletes the old row
            # first, and with foreign keys on that cascade-deleted the
            # region's saved settings every time a region was re-saved.
            conn.execute(
                "INSERT INTO regions "
                "(name, label, description, north, south, east, west, "
                " dim, depth_scale, water_scale, height, base, subtract_water, sat_scale, "
                " tags, tags_auto, tags_removed) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET "
                "label=excluded.label, description=excluded.description, "
                "north=excluded.north, south=excluded.south, "
                "east=excluded.east, west=excluded.west, "
                "dim=excluded.dim, depth_scale=excluded.depth_scale, "
                "water_scale=excluded.water_scale, height=excluded.height, "
                "base=excluded.base, subtract_water=excluded.subtract_water, "
                "sat_scale=excluded.sat_scale, tags=excluded.tags, "
                "tags_auto=excluded.tags_auto, tags_removed=excluded.tags_removed",
                (
                    region.name, region.label, region.description,
                    region.north, region.south, region.east, region.west,
                    params.dim, params.depth_scale, params.water_scale,
                    params.height, params.base,
                    int(params.subtract_water), params.sat_scale,
                    *map(dump_tags, new_tags),
                ),
            )
            conn.commit()
        payload = model_to_dict(region)
        payload.update(zip(_TAG_FIELDS, new_tags, strict=True))
        if payload.get("parameters") is None:
            payload["parameters"] = model_to_dict(RegionParameters())
        response.headers["Location"] = f"/api/regions/{quote(region.name, safe='')}"
        return payload
    except sqlite3.IntegrityError as e:
        return JSONResponse(content={"error": str(e)}, status_code=400)
    except _DB_ERRORS as e:
        logger.error(f"Error creating region: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


def _rename_region_rows(conn: sqlite3.Connection, old: str, new: str) -> None:
    """Rename region ``old`` to ``new`` together with its settings and landmark rows.

    The child tables reference ``regions(name)`` with no ON UPDATE action, so an
    in-place ``UPDATE regions SET name`` fails the foreign-key check while children
    exist. Instead: copy the row under the new name, repoint the children, then
    delete the old row (its ON DELETE CASCADE then has nothing left to remove).
    Runs inside the caller's transaction.
    """
    cols = ", ".join(_REGION_COLUMNS)
    conn.execute(
        f"INSERT INTO regions (name, {cols}) SELECT ?, {cols} FROM regions WHERE name=?",
        (new, old))
    conn.execute("UPDATE region_settings SET region_name=? WHERE region_name=?", (new, old))
    conn.execute("UPDATE region_landmarks SET region_name=? WHERE region_name=?", (new, old))
    conn.execute("DELETE FROM regions WHERE name=?", (old,))


@router.put("/api/regions/{region}", response_model=m.RegionSaved, responses={400: _ERR, 404: _ERR, 409: _ERR, 500: _ERR}, **_MODEL)
async def update_region(region: str, body: RegionCreate):
    """Update an existing saved region by name.

    A body ``name`` different from the path renames the region; its saved
    settings and landmark overrides move with it. 404 if ``name`` is unknown,
    409 if the new name is already taken.
    """
    try:
        _ensure_db()
        params = body.parameters
        new_name = body.name.strip()
        if not new_name:
            return JSONResponse(content={"error": "Region name must not be blank"}, status_code=400)
        with get_db() as conn:
            if not conn.execute("SELECT 1 FROM regions WHERE name=?", (region,)).fetchone():
                return JSONResponse(content={"error": f"Region '{region}' not found"}, status_code=404)
            if new_name != region:
                if conn.execute("SELECT 1 FROM regions WHERE name=?", (new_name,)).fetchone():
                    return JSONResponse(
                        content={"error": f"A region named '{new_name}' already exists"},
                        status_code=409)
                _rename_region_rows(conn, region, new_name)
                region = new_name
            cur_row = conn.execute(
                "SELECT tags, tags_auto, tags_removed FROM regions WHERE name=?", (region,)).fetchone()
            new_tags = resolve_tags(
                tuple(parse_tags(cur_row[k]) for k in _TAG_FIELDS),
                body.tags, body.tags_auto, body.tags_removed)
            conn.execute("UPDATE regions SET tags=?, tags_auto=?, tags_removed=? WHERE name=?",
                         (*map(dump_tags, new_tags), region))
            if params is None:
                # A rename or bbox edit sends no parameters. Writing the
                # RegionParameters defaults here reset the region's stored
                # values on every such edit; leave them alone instead.
                cur = conn.execute(
                    "UPDATE regions SET "
                    "label=?, description=?, north=?, south=?, east=?, west=? "
                    "WHERE name=?",
                    (body.label, body.description,
                     body.north, body.south, body.east, body.west,
                     region),
                )
            else:
                cur = conn.execute(
                    "UPDATE regions SET "
                    "label=?, description=?, north=?, south=?, east=?, west=?, "
                    "dim=?, depth_scale=?, water_scale=?, height=?, base=?, subtract_water=?, sat_scale=? "
                    "WHERE name=?",
                    (
                        body.label, body.description,
                        body.north, body.south, body.east, body.west,
                        params.dim, params.depth_scale, params.water_scale,
                        params.height, params.base,
                        int(params.subtract_water), params.sat_scale,
                        region,
                    ),
                )
            if cur.rowcount == 0:
                return JSONResponse(content={"error": f"Region '{region}' not found"}, status_code=404)
            conn.commit()
        payload = model_to_dict(body)
        payload["name"] = region
        payload.update(zip(_TAG_FIELDS, new_tags, strict=True))
        return payload
    except _DB_ERRORS as e:
        logger.error(f"Error updating region: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


_MAX_NOTES = 20000


@router.get("/api/regions/{region}/notes", response_model=m.RegionNotes, responses={404: _ERR}, **_MODEL)
async def get_region_notes(region: str):
    """The free-text notes kept with a region (empty string when none)."""
    _ensure_db()
    with get_db() as conn:
        row = conn.execute("SELECT notes FROM regions WHERE name=?", (region,)).fetchone()
    if row is None:
        return JSONResponse(content={"error": f"Region '{region}' not found"}, status_code=404)
    return {"name": region, "notes": row["notes"] or ""}


@router.put("/api/regions/{region}/notes", response_model=m.RegionNotesSaved, responses={400: _ERR, 404: _ERR, 413: _ERR}, **_MODEL)
async def save_region_notes(region: str, request: Request):
    """Replace a region's notes. Body: ``{"notes": "text"}``."""
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse(content={"error": "Body must be JSON"}, status_code=400)
    notes = payload.get("notes") if isinstance(payload, dict) else None
    if not isinstance(notes, str):
        return JSONResponse(content={"error": "Body must be {\"notes\": string}"}, status_code=400)
    if len(notes) > _MAX_NOTES:
        return JSONResponse(content={"error": f"Notes are limited to {_MAX_NOTES} characters"},
                            status_code=413)
    _ensure_db()
    with get_db() as conn:
        cur = conn.execute("UPDATE regions SET notes=? WHERE name=?", (notes, region))
        conn.commit()
    if cur.rowcount == 0:
        return JSONResponse(content={"error": f"Region '{region}' not found"}, status_code=404)
    return {"status": "saved", "name": region, "notes": notes}


@router.delete("/api/regions/{region}", status_code=204, response_class=Response,
               responses={404: _ERR, 500: _ERR})
async def delete_region(region: str):
    """Delete a saved region by name. ON DELETE CASCADE removes its settings."""
    try:
        _ensure_db()
        with get_db() as conn:
            cur = conn.execute("DELETE FROM regions WHERE name=?", (region,))
            conn.commit()
            if cur.rowcount == 0:
                return JSONResponse(content={"error": f"Region '{region}' not found"}, status_code=404)
        return Response(status_code=204)
    except _DB_ERRORS as e:
        logger.error(f"Error deleting region: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


def _replace_stale_dem_source(settings: dict) -> str | None:
    """Swap a stored ``dem_source`` that is no longer registered for the default source, in
    *settings* (the response only; the stored value stays until the user saves). Returns a
    note naming the replaced id, or None."""
    group = settings.get("dem") if isinstance(settings.get("dem"), dict) else settings
    stale = group.get("dem_source")
    if not stale or stale in DEM_SOURCES:
        return None
    default = region_defaults()["dem"]["dem_source"]
    group["dem_source"] = default
    return f"The saved DEM source {stale!r} no longer exists; using {default} instead."


@router.get("/api/regions/{region}/settings", response_model=m.RegionSettings, responses={500: _ERR}, **_MODEL)
async def get_region_settings(region: str):
    """Fetch saved panel settings for a region. Returns empty settings if none saved yet."""
    try:
        _ensure_db()
        with get_db() as conn:
            row = conn.execute(
                "SELECT settings_json FROM region_settings WHERE region_name=?", (
                    region,)
            ).fetchone()
        if row is None:
            return {"name": region, "settings": {}}
        settings = json.loads(row["settings_json"] or "{}")
        content = {"name": region, "settings": settings}
        note = _replace_stale_dem_source(settings)
        if note:
            content["note"] = note
        return content
    except _DB_ERRORS as e:
        logger.error(f"Error fetching region settings: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


@router.put("/api/regions/{region}/settings", response_model=m.RegionSettingsSaved, responses={400: _ERR, 500: _ERR}, **_MODEL)
async def save_region_settings_route(region: str, request: Request):
    """Save or update all panel settings for a region.

    Accepts a free-form JSON body — either the grouped structure
    (dem, projection, view, water, satellite, city, export, split, hydrology)
    or the legacy flat structure.  The blob is stored verbatim.
    """
    try:
        _ensure_db()
        try:
            payload = await request.json()
        except ValueError as exc:
            raise InputError("Body must be JSON") from exc
        if not isinstance(payload, dict):
            return JSONResponse(content={"error": "Body must be a JSON object"}, status_code=400)
        settings_json = json.dumps(payload)
        with get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO region_settings (region_name, settings_json) VALUES (?,?)",
                (region, settings_json),
            )
            conn.commit()
        logger.info(
            f"Settings saved for region '{region}' ({len(payload)} top-level keys)")
        return {"status": "saved", "name": region, "settings": payload}
    except _DB_ERRORS as e:
        logger.error(f"Error saving region settings: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


# ---------------------------------------------------------------------------
# Landmark overrides (F-LANDMARK §3), one row per (region, OSM id)
# ---------------------------------------------------------------------------

@router.get("/api/regions/{region}/landmarks", response_model=m.LandmarkList, responses={500: _ERR}, **_MODEL)
async def get_region_landmarks(region: str):
    """``{"name", "overrides": {osm_id: spec}}`` stored for the region."""
    try:
        return {"name": region, "overrides": load_region_overrides(region)}
    except sqlite3.Error as e:
        logger.error(f"Error reading landmark overrides: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)


@router.get("/api/regions/{region}/landmark-parts", response_model=m.LandmarkPartPatches, responses={500: _ERR}, **_MODEL)
async def get_region_landmark_parts(region: str):
    """``{"name", "patches": {part osm_id: props patch}}``: the per-part tag patches the finished
    model applies (``data/landmarks/*_parts.json`` under the region's stored overrides, a stored
    spec winning its outline as in ``city2stl.landmarks.parts_file_overrides``), so the Extrude
    quick view can draw the same part heights."""
    try:
        specs = {**load_parts_files(), **load_region_overrides(region)}
    except (LandmarkError, sqlite3.Error) as e:
        logger.error(f"Error reading landmark part patches: {e}")
        return JSONResponse(content={"error": str(e)}, status_code=500)
    patches: dict[str, dict] = {}
    for spec in specs.values():
        if isinstance(spec, dict) and spec.get("kind") == "parts":
            patches.update(spec.get("parts") or {})
    return {"name": region, "patches": patches}


@router.put("/api/regions/{region}/landmarks/{osm_id:path}", response_model=m.LandmarkSaved, responses={400: _ERR, 404: _ERR}, **_MODEL)
async def save_region_landmark(region: str, osm_id: str, request: Request):
    """Store one override: body ``{"kind": "osm"|"mesh"|"ndsm"|"height", ...}`` (city2stl.landmarks)."""
    try:
        spec = await request.json()
        spec = save_region_override(region, osm_id, spec)
    except LandmarkError as e:
        return JSONResponse(content={"error": str(e)}, status_code=400)
    except KeyError:
        return JSONResponse(content={"error": f"Region '{region}' not found"}, status_code=404)
    except (ValueError, sqlite3.Error) as e:
        return JSONResponse(content={"error": str(e)}, status_code=400)
    return {"status": "saved", "name": region, "osm_id": osm_id, "override": spec}


@router.delete("/api/regions/{region}/landmarks/{osm_id:path}", status_code=204, response_class=Response,
               responses={404: _ERR})
async def delete_region_landmark(region: str, osm_id: str):
    """Remove one stored override (the building goes back to its OSM tags)."""
    if not delete_region_override(region, osm_id):
        return JSONResponse(content={"error": f"No override for {osm_id} in '{region}'"}, status_code=404)
    return Response(status_code=204)
