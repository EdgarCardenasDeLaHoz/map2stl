"""Export task: terrain stage + OSM layers -> city model zip (STL, 3MF, puzzle, report).

The DEM and every terrain setting are resolved exactly as for the other mesh
exports (``ExportContext`` + ``export.mesh_terrain_stage``): composite spec, edited
values or ``dem_id``; median filter, sea-level cap, vertical scale, label and
contours. The layers are then built on that heightfield (``build_on_terrain``).

Request (``POST /api/export/start`` with ``format="city"``)::

    dem_id | dem_values | composite_layers    the terrain, as for any export
    name            base file name
    mm_per_pixel    horizontal scale (default 1: one DEM pixel = 1 mm)
    z_mode          "auto" | "true" | "fit"   exaggeration, model_height, base_height
    median_size     DEM median filter (default 3; 0/1 = off)
    vector_rivers   "auto" (default) | true | false: the composite's rivers cut as vector
                    solids, with vector_rivers_min_depth_mm (export.mesh_terrain_stage)
    layers          {layer: {enabled, mode, offset_mm, height_scale, line_width_m, ...}}
                    (trails are off unless enabled here, except that where the box holds OSM
                    downhill ski runs they turn on by themselves, unless the request sets
                    layers.trails.enabled either way: wants_ski_trails; only then fetched;
                    builtup, the OSM landuse area fill under the buildings, is off unless
                    enabled here, except that on models finer than 1:5000 it turns on by
                    itself unless the request sets layers.builtup.enabled either way:
                    city_data.builtup_for_scale; report.json "builtup" has enabled, auto,
                    features;
                    trees, the lidar canopy, only with {"trees": {"enabled": true,
                    "preview"?: bool}}, off where no survey covers the box: wants_trees)
    layer_data      {layer: FeatureCollection} to use instead of the cached OSM layer
                    (merged onto the server's: a feature still on a fallback height keeps
                    the survey height the server measured, city_data.merge_layer_data)
    simplify_tolerance, min_area, detail
                    the Cities panel settings the OSM layers were loaded with, so the
                    build reads that exact cache entry instead of refetching (and the
                    panel's height overrides match its features). Defaults 3 m / 5 m² /
                    "full" = the panel defaults; "coarse" raises min_area as
                    /api/cities does. See city_osm_params().
    coarse_buildings  "print" (default) | "large": with detail "coarse", the smallest building is
                    the footprint that prints 1 mm wide at the model's scale (city_data.
                    coarse_min_area; its own mm_per_m replaces a request's), "large" the
                    fixed 1200 m2. report.json "coarse_buildings" holds min_area_m2
    roof_shapes     "auto" (default) | "off" (a bool also works: true = auto): classify the
                    roof shape of untagged buildings (city_data.with_roof_shapes, on read,
                    after the survey fill; never overwrites an OSM roof:shape). "off" is
                    the output without the classifier, byte for byte. report.json
                    "roof_shapes" holds the stats (classified, by_shape, reason)
                    "auto" is skipped on models finer than 1:5000, where a house is too
                    small to show a roof (city_data.roof_shapes_for_scale); reason says so
    level_ground    bool, default true (F-PLINTH): each building stands on a level pad at its
                    lowest ground (city_model.level_pads), so its top is pad + height and
                    the wall is true on every side; false: the old seating (top from the
                    highest ground, buried skirt). report.json "level_ground" counts pads
    landmark_overrides  {osm_id: {kind: "mesh"|"ndsm"|"height"|"parts"|"osm", ...}} buildings replaced by
                    an uploaded mesh or a surveyed nDSM solid, or rescaled to a known
                    height, or per-part tag patches ("parts"; data/landmarks/*_parts.json
                    files are merged under these, the request wins) (city2stl.landmarks;
                    resolved before the build, a bad mesh / no survey data fails the
                    task with the reason; report.json "landmarks" says what applied)
    reference_landmarks  bool, default false: swap the Alhambra's buildings for the stored
                    reference raster (city2stl.landmarks.reference_landmarks; no effect
                    outside its bbox; a landmark_overrides entry on the same id wins).
                    report.json "landmarks_reference" holds the stats
    panorama_heights  Street View heights: "auto" (default; the newest skyline report of
                    each region covering the bbox, plus the photo-solve readings), "off",
                    or a report name / list ("Cartagena_v19_extras", a folder or a
                    heights.json path). Corroborated + single (+ photo) rows replace the
                    default / raster heights of the footprints they overlap (never a tag,
                    landmark, survey or user height; city_data.with_panorama_heights, the
                    preview's own call). A named report that does not exist fails the task.
                    report.json "panorama_heights" counts reports, rows, applied, skipped
    puzzle          {piece_mm | cols+rows | col_edges_mm+row_edges_mm, knob_width_mm,
                     knob_depth_mm, knob_shape, clearance_mm, corner_radius_mm, method, engrave,
                     layout, bed_mm}   (app/server/core/export/puzzle.py)
    bed_mm          [w, h] print bed, for the report's ``check`` block
    preview_only    bool, default false: the Extrude viewer's background build. Builds the model
                    and writes only the viewer's ``.parts`` file (``GET /api/export/model-parts``):
                    no STL / 3MF zip, no puzzle cut, no report.json; the task completes with no
                    download (``/api/export/download`` answers 404). The model cache is still
                    written, so the real export afterwards is a cache hit. Progress runs
                    30-75 % layer by layer; a cancel (``POST /api/jobs/{id}/cancel``) stops
                    the build between layers.

report.json carries the build report plus ``puzzle`` (grid, method, timings) and
``check`` (size vs bed, faces, watertight, widened/clamped, filament and print
time estimates - app/server/core/export/preflight.py).

See city2stl/city_model.py and docs/plans/active/F-CITYMODEL-vector-city-model.md.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import zipfile

import numpy as np
from numpy2stl import write3MF
from numpy2stl.io import write_parts_file

from app.defaults import REGION_DEFAULTS
from app.server.core.city.city_data import (
    CITY_MIN_AREA_M2,
    CityAreaTooLarge,
    builtup_for_scale,
    check_city_area,
    coarse_min_area,
    get_city_layers,
    merge_layer_data,
    roof_shapes_for_scale,
    with_panorama_heights,
)
from app.server.core.city.landmarks import resolve as resolve_landmarks
from app.server.core.export.export import mesh_terrain_stage
from app.server.core.export.export_params import ExportContext
from app.server.core.export.export_tasks import ExportTask, new_pieces_path
from app.server.core.export.preflight import build_check
from app.server.core.export.puzzle import Heightfield, cut_to_zip
from app.server.core.export.recipe import build_recipe, embed_in_3mf, recipe_bytes
from city2stl.canopy import canopy_layer
from city2stl.city_model import (
    build_on_terrain,
    filter_trail_kinds,
    is_downhill_piste,
    resolve_layers,
    viewer_parts,
)
from city2stl.fetch import FetchCancelled
from city2stl.landmarks import (
    LandmarkError,
    merge_reference_overrides,
    parts_file_overrides,
    reference_landmarks,
)
from city2stl.panorama_heights import heights_mode as panorama_mode
from geo2stl.cache import read_json_cache
from geo2stl.geo import GeoGrid
from geo2stl.trails import TRAILS_CACHE_NAMESPACE, OsmTrailsLayer, trails_cache_key

logger = logging.getLogger(__name__)

OSM_LAYERS = ["buildings", "roads", "waterways", "walls", "towers", "churches",
              "fortifications", "green", "railways", "builtup"]


# Cities panel defaults (FetchLayersSection.vue #citySimplifyTolerance / #cityMinArea,
# city-overlay.js fallbacks). A build used to read the OSM cache at 0.5 m / 5 m²
# whatever the panel loaded, so the first build refetched every layer.
CITY_SIMPLIFY_TOLERANCE_M = 3.0


def _non_negative(value, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) and v >= 0 else default


def city_osm_params(data: dict) -> tuple[float, float]:
    """``(simplify_tolerance, min_area)`` of the OSM cache entry a city build reads.

    The request's values (the Cities panel's, as loaded), else the panel defaults.
    ``detail="coarse"`` raises min_area like ``/api/cities`` does (to the footprint that
    prints 1 mm wide at the request's ``mm_per_m``, or 1200 m^2 with
    ``coarse_buildings: "large"`` / no scale: ``city_data.coarse_min_area``), so the key
    matches the entry a coarse load wrote.
    """
    tol = _non_negative(data.get("simplify_tolerance"), CITY_SIMPLIFY_TOLERANCE_M)
    min_area = _non_negative(data.get("min_area"), CITY_MIN_AREA_M2)
    if data.get("detail") == "coarse":
        min_area = max(min_area, coarse_min_area(data.get("mm_per_m"),
                                                 data.get("coarse_buildings")))
    return tol, min_area


def osm_bbox_for_cut(p: ExportContext, names: list[str], tol: float, min_area: float) -> dict:
    """The bbox the OSM layers are read for: the build's bbox, or - for a cut whose layers
    no cache entry can serve - the whole region's (features are clipped to the terrain)."""
    if p.cut is None or not p.region_bbox:
        return p.bbox
    from app.server.core.city.city_data import (
        lookup_city_layers,  # lazy: patched test_city_data_cache.py
    )
    b = p.bbox
    try:
        got, status = lookup_city_layers(b["north"], b["south"], b["east"], b["west"],
                                         names, tol, min_area)
    except Exception as exc:  # noqa: BLE001 reason: advisory lookup; the region-wide layers are the correct, wider fallback
        logger.warning("Cut cache lookup failed, using the region's layers: %s", exc)
        return p.region_bbox
    ok = status in ("exact", "derived") and all(n in got for n in names)
    return b if ok else p.region_bbox


def _trails(bbox: dict, cached_only: bool = False) -> dict | None:
    """Ski + hiking trails for the bbox as one FeatureCollection (OSM, cached 7 days
    by ``geo2stl.trails``). ``cached_only``: None instead of a fetch on a miss."""

    box = (bbox["north"], bbox["south"], bbox["east"], bbox["west"])
    if cached_only:
        got = read_json_cache(TRAILS_CACHE_NAMESPACE, trails_cache_key(*box))
        if not isinstance(got, dict):
            return None
    else:
        got = OsmTrailsLayer().fetch(*box)
    feats = [f for fc in got.values() for f in (fc or {}).get("features", [])]
    return {"type": "FeatureCollection", "features": feats}


def _stl_bytes(mesh) -> bytes:
    return mesh.export(file_type="stl")


def normalize_request(data: dict) -> dict:
    """The city defaults (fit height 30 mm) applied."""
    data = {"model_height": REGION_DEFAULTS["export"]["model_height"], "level_ground": True,
            **data}
    return data


def wants_trees(data: dict) -> bool:
    """The lidar canopy (``city2stl.canopy``) is opt-in: only ``layers.trees.enabled: true``
    builds it (the ``trees`` style is enabled by default, so a plain request must not)."""
    t = (data.get("layers") or {}).get("trees")
    return isinstance(t, dict) and t.get("enabled") is True


MOUNTAIN_RELIEF_M = 300.0   # relief below which a box is not checked for ski runs


def has_downhill_pistes(trails: dict | None) -> bool:
    """Whether a trails FeatureCollection holds a downhill run (``is_downhill_piste``)."""
    return any(is_downhill_piste(f.get("properties") or {})
               for f in (trails or {}).get("features") or [])


def wants_ski_trails(data: dict, bbox: dict, dem_values) -> bool:
    """F-PISTES: the trails layer turns on by itself where the box holds OSM downhill runs.

    An explicit ``layers.trails.enabled`` (true or false) always wins, so the user's Off
    stays off. Otherwise the trails cache is read first; on a miss the fetch (one Overpass
    call, then cached 7 days, shared with the Cities panel's trails) is made only when the
    DEM's relief is at least ``MOUNTAIN_RELIEF_M``, so a flat city build never queries
    for trails. Boxes over the size guard are left alone.
    """
    t = (data.get("layers") or {}).get("trails")
    if isinstance(t, dict) and "enabled" in t:
        return False
    kinds = t.get("kinds") if isinstance(t, dict) else None
    if isinstance(kinds, dict) and kinds.get("ski") is False:
        return False   # Ski switched off: runs are not a reason to turn trails on
    try:
        check_city_area(bbox["north"], bbox["south"], bbox["east"], bbox["west"],
                        ["trails"], bool(data.get("allow_large_city")))
        trails = _trails(bbox, cached_only=True)
        if trails is None:
            z = np.asarray(dem_values, dtype=float)
            z = z[np.isfinite(z) & (z > -1000)]
            if not z.size or float(z.max() - z.min()) < MOUNTAIN_RELIEF_M:
                return False
            trails = _trails(bbox)
    except CityAreaTooLarge:
        return False
    except Exception as exc:   # an Overpass failure must not fail the build  # noqa: BLE001 reason: advisory check; an Overpass outage must not fail the build
        logger.warning("Ski-run check skipped: %s", exc)
        return False
    if isinstance(kinds, dict) and trails:
        trails = {**trails, "features": filter_trail_kinds(trails.get("features") or [], kinds)}
    return has_downhill_pistes(trails)


def _write_viewer_file(model, task: ExportTask) -> None:
    """The model's parts for the Extrude viewer, recorded on the task so the sweep deletes it."""
    fd, viewer_path = tempfile.mkstemp(suffix=".parts")
    os.close(fd)
    task.viewer_path = viewer_path
    write_parts_file(viewer_parts(model), viewer_path)


def run_city_model(data: dict, task: ExportTask) -> None:
    data = normalize_request(data)
    name = data.get("name") or "city"
    task.update(2, "Loading DEM...")
    p = ExportContext.from_request(data)
    if not p.dem_values or not p.height or not p.width:
        task.fail("Missing DEM data")
        return
    if not p.bbox:
        task.fail("The city model needs the region's bbox (dem_id or bbox)")
        return
    bbox = p.bbox
    if p.cut is not None:
        name = p.name   # <Region>_<Cut>
    # Horizontal scale of the model: roof shapes, the built-up area and the coarse
    # building cutoff follow it.
    mm_per_m = p.mm_per_pixel / GeoGrid(bbox, (p.height, p.width)).m_per_px
    data = {**data, "mm_per_m": mm_per_m}

    if wants_ski_trails(data, p.region_bbox or bbox, p.dem_values):   # F-PISTES: runs on by default
        layers_req = data.get("layers") or {}
        data = {**data, "layers": {**layers_req, "trails": {
            **(layers_req.get("trails") or {}), "enabled": True}}}
    builtup_auto = builtup_for_scale(data.get("layers"), mm_per_m)
    if builtup_auto:   # finer than 1:5000 and not set by the request: area fill on
        layers_req = data.get("layers") or {}
        data = {**data, "layers": {**layers_req, "builtup": {
            **(layers_req.get("builtup") or {}), "enabled": True}}}
    styles = resolve_layers(data.get("layers"))
    enabled = [n for n, s in styles.items() if s.enabled]
    # Size guard (F-REGION): no city layers, trails included, on boxes > 25 km
    # diagonal unless the request sets allow_large_city.
    allow_large = bool(data.get("allow_large_city"))
    try:
        check_city_area(bbox["north"], bbox["south"], bbox["east"], bbox["west"],
                        [n for n in enabled if n in OSM_LAYERS or n == "trails"], allow_large)
    except CityAreaTooLarge as exc:
        task.fail(str(exc))
        return
    task.update(5, "Loading OSM layers...")
    tol, min_area = city_osm_params(data)
    trees = wants_trees(data)
    names = [n for n in enabled if n in OSM_LAYERS]
    if trees:   # the canopy mask needs the buildings (kept off) and green (kept in)
        names += [n for n in ("buildings", "green") if n not in names]
    # Roof shapes only where a house prints big enough to show one (ROOF_MIN_MM_PER_M).
    roof_mode, roof_off_reason = roof_shapes_for_scale(data.get("roof_shapes"), mm_per_m)
    # F-CUT: OSM layers for the cut come from a cache entry that covers it (the cut's own,
    # or one derived from the region's); with none, the region's entry is read and the
    # build clips the features to the cut. Never a fetch the region export would not make.
    osm_box = osm_bbox_for_cut(p, names, tol, min_area)

    def load_osm(wanted):
        return get_city_layers(osm_box["north"], osm_box["south"], osm_box["east"],
                               osm_box["west"], wanted, tol, min_area, allow_large=allow_large,
                               roof_shapes=roof_mode,
                               roof_progress=lambda d, t: task.update(
                                   5, f"Classifying roofs {d:,} of {t:,}..."),
                               panorama_heights="off")   # applied below, after the client's edits

    try:
        osm = load_osm(names)
    except Exception as exc:
        if not (builtup_auto and "builtup" in names):
            raise
        # The area fill is an extra the user did not ask for: an Overpass outage on its
        # first fetch must not fail a model whose other layers are cached.
        logger.warning("Built-up area skipped: %s", exc)
        names = [n for n in names if n != "builtup"]
        osm = load_osm(names)
    layers = {n: osm[n] for n in enabled if isinstance(osm.get(n), dict)}
    # Layers the caller edited locally (e.g. SDK roof classification, height overrides)
    # replace the cached OSM copy, which has no record of those edits; the survey
    # heights the server filled are merged back in (city_data.merge_layer_data).
    layers = merge_layer_data(layers, data.get("layer_data"), enabled)
    # Street View / photo heights: the same call the preview's read makes
    # (city_data.with_panorama_heights), after the client's edits so a user height wins
    # and a stale client copy of them is stripped and reapplied.
    panorama_report = None
    if isinstance(layers.get("buildings"), dict):
        mode = panorama_mode(data.get("panorama_heights"))
        if mode != "off":
            task.update(18, "Applying Street View heights...")
        applied = with_panorama_heights(layers, bbox["north"], bbox["south"], bbox["east"],
                                        bbox["west"], mode)
        panorama_report = applied.pop("panorama_heights", None)
        layers = applied
        if isinstance(mode, list) and panorama_report and panorama_report.get("error"):
            task.fail(f"Panorama heights: {panorama_report['error']}")
            return
    trail_context = None
    if "trails" in enabled:   # optional layer: fetched only when the request enables it
        task.update(20, "Loading trails...")
        try:
            layers["trails"] = _trails(p.region_bbox or bbox)   # cut: the region's cached trails
            kinds = ((data.get("layers") or {}).get("trails") or {}).get("kinds")
            if layers["trails"] and isinstance(kinds, dict):
                # The Trails Display switches (Ski / Hiking / Area fill) pick what is built.
                layers["trails"] = {**layers["trails"], "features": filter_trail_kinds(
                    layers["trails"]["features"], kinds)}
        except Exception as exc:  # noqa: BLE001 reason: job boundary; the failure is reported through task.fail
            logger.warning("Trails failed: %s", exc)
            task.fail(f"Trails: {exc}")
            return
        # Where the town is, for filter_trails, even with buildings / roads not built.
        trail_context = {n: osm[n] for n in ("buildings", "roads") if isinstance(osm.get(n), dict)}

    landmark_overrides = {}
    override_specs = data.get("landmark_overrides") or {}
    if "buildings" in layers:
        # data/landmarks/*_parts.json patches apply where their outline is in the city data;
        # a request's (or region's) override for the same osm_id wins.
        try:
            override_specs = parts_file_overrides(layers["buildings"].get("features") or [],
                                                  override_specs)
        except LandmarkError as exc:
            task.fail(str(exc))
            return
    if override_specs and "buildings" in layers:
        task.update(22, "Loading landmark overrides...")
        try:
            landmark_overrides = resolve_landmarks(override_specs, layers["buildings"])
        except LandmarkError as exc:
            task.fail(str(exc))
            return
    ref_stats = None
    replaced_heights: list[str] = []
    if data.get("reference_landmarks") and "buildings" in layers:
        ref, ref_stats = reference_landmarks(bbox, enabled=True)
        # The reference model wins over a height-only override; any other kind still wins.
        landmark_overrides, replaced_heights = merge_reference_overrides(ref, landmark_overrides)

    task.update(25, "Terrain stage...")
    # Vector rivers (p.vector_rivers) come back as a "rivers" layer to cut.
    field, river_layers = mesh_terrain_stage(p, data)
    layers = {**layers, **river_layers}
    canopy = None
    if trees:
        task.update(28, "Loading tree canopy...")
        canopy = canopy_layer(bbox, osm.get("buildings"), osm.get("green"), field.scale,
                              preview=bool(data["layers"]["trees"].get("preview")))
    task.update(30, "Building model...")
    if task.cancel_event.is_set():
        return

    def build_progress(frac: float, message: str) -> None:
        # Between layers: stop a cancelled build (a superseded preview), else report 30-75 %.
        if task.cancel_event.is_set():
            raise FetchCancelled("City build cancelled")
        task.update(30 + int(45 * frac), message)

    try:
        model = build_on_terrain(field.z_mm, bbox, field.scale, layers,
                                 layer_overrides=data.get("layers"),
                                 landmark_overrides=landmark_overrides,
                                 trail_context=trail_context, canopy=canopy,
                                 level_ground=bool(data.get("level_ground", True)),
                                 progress=build_progress)
    except FetchCancelled:
        task.finish("cancelled", "Cancelled")
        return
    report = dict(model.report)
    if osm.get("survey_fill"):
        report["survey_fill"] = osm["survey_fill"]
    if osm.get("roof_shapes"):
        report["roof_shapes"] = osm["roof_shapes"]
    elif roof_off_reason:
        report["roof_shapes"] = {"classified": 0, "reason": roof_off_reason}
    report["builtup"] = {"enabled": bool(styles["builtup"].enabled), "auto": builtup_auto,
                         "features": len((layers.get("builtup") or {}).get("features") or [])}
    if data.get("detail") == "coarse":
        report["coarse_buildings"] = {"min_area_m2": min_area, "mm_per_m": round(mm_per_m, 5),
                                      "mode": str(data.get("coarse_buildings") or "print")}
    if ref_stats is not None:
        report["landmarks_reference"] = ref_stats
    for oid in replaced_heights:
        entry = (report.get("landmarks") or {}).get(oid)
        if isinstance(entry, dict):
            report["landmarks"][oid] = {**entry, "note": "replaced stored height override"}
    if panorama_report is not None:
        report["panorama_heights"] = panorama_report
    if p.composite_error:
        report["composite_error"] = p.composite_error
    if p.vector_rivers_report is not None:
        report["vector_rivers"] = p.vector_rivers_report
    elif p.vector_rivers_note:
        report["vector_rivers"] = {"note": p.vector_rivers_note}

    if data.get("preview_only"):
        # The viewer reads only the parts file: skip the STL / 3MF zip and the puzzle cut.
        task.update(75, "Writing the viewer file...")
        _write_viewer_file(model, task)
        task.progress = 100
        task.finish("complete", "Complete")
        return

    recipe = build_recipe(data, p, "city", z_mm=float(model.merged.bounds[1][2]))
    fd, zip_path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            zf.writestr(f"{name}.json", recipe_bytes(recipe))
            task.update(75, "Writing STL...")
            zf.writestr(f"{name}.stl", _stl_bytes(model.merged))
            task.update(82, "Writing 3MF...")
            fd, tmp3mf = tempfile.mkstemp(suffix=".3mf")
            os.close(fd)
            try:
                write3MF(tmp3mf, {f"{name}_{k}": (m.vertices, m.faces) for k, m in model.parts.items()})
                embed_in_3mf(tmp3mf, recipe)
                zf.write(tmp3mf, f"{name}.3mf", compress_type=zipfile.ZIP_STORED)   # already a zip
            finally:
                os.unlink(tmp3mf)
            if data.get("puzzle"):
                # With no layer solids the model is the terrain block: cut it the fast
                # way, straight from the heightfield, unless the request says otherwise.
                # Cut layers (water, engraved, vector rivers) make no part of their own
                # but are not in the heightfield either, so they need the boolean path.
                cuts = any(rep.get("mode") in ("engraved", "water") and rep.get("solids")
                           for rep in report["layers"].values())
                hf = (Heightfield(field.z_mm, p.mm_per_pixel, report["tolerances_mm"]["terrain"])
                      if set(model.parts) == {"terrain"} and not cuts else None)
                report["puzzle"] = cut_to_zip(model.merged, data["puzzle"], name, zf,
                                              progress=task.update, heightfield=hf,
                                              pieces_path=new_pieces_path(task))
                task.piece_info = report["puzzle"].pop("piece_info", [])
            report["check"] = build_check(report, model.merged, data, report.get("puzzle"))
            zf.writestr("report.json", json.dumps(report, indent=2))
        _write_viewer_file(model, task)
    except BaseException:
        # Not yet recorded on the task, so the sweep would never delete it.
        try:
            os.unlink(zip_path)
        except OSError:
            pass
        raise
    task.complete(zip_path, f"{name}_city.zip",
                  {"X-City-Report": json.dumps(report["merged"]),
                   "Access-Control-Expose-Headers": "X-City-Report"})
