"""Region-driven skyline screening and PDF report generation — the
orchestration layer of skyline. Calls into ``_core/`` for the
math; this module handles I/O, seed selection, multi-pass registration,
and rendering.

Entry point
-----------
``run_region_pdf_report(region_name, output_pdf, seed_urls, ...)``
is invoked by ``scripts/08_region_skyline_pdf.py``. It produces one
PDF that doubles as the primary debug artefact for inspection.

Flow per region
---------------
1. Load region bbox from the map2stl SQLite ``regions`` table.
2. Fetch OSM buildings + waterways via Overpass (cached if available).
3. Build ``BuildingRecord`` list with tagged heights, area, and DEM
   terrain elevation (open-meteo).
4. Resolve user-provided + auto-proposed seed locations:
   - ``parse_streetview_url`` parses the URL's pano_id / lat / lon /
     heading / pitch / FOV
   - ``_propose_standoff_locations`` adds 8 dirs × 3 standoff radii
     positions weighted toward water-adjacent placements
5. Screen each candidate with a 1-image probe + a sky/contour quality
   gate (``_screen_score_from_image``).
6. ``_seed_multiview_registration`` is the core per-seed loop:
   - Resolve pano (pano_id-bound or location-fallback)
   - Capture 12-view spin (every 30°), SegFormer mask each one
   - Joint optimize the pano-to-geographic offset across all 12 views
     (3° coarse + 0.5° fine, view-weighted by observed-building cols)
   - Per-view register with ±8° around the seed anchor
   - ``estimate_heights_from_registration`` per view
   - Stitch per-view masks for the 360° pano-level result
7. ``aggregate_building_heights`` (in ``_core/height.py``) groups by feature_id
   with outlier-seed downweighting.
8. ``_render_pdf`` writes the multi-page report.

Key state structures
--------------------
- ``RegionBBox``         — region polygon (N/S/E/W)
- ``SkylinePoint``       — candidate camera position + heading + source tag
- ``SeedViewRegistration`` — one frozen result per spin view (image overlay,
  registration metadata, matched-segment list, vertical band crop)
- ``StitchedPanoResult`` — one frozen result per seed for the pano pipeline

Hard dependencies beyond ``_core/``: ``requests`` (Street View Static API
+ Overpass + open-meteo elevations), ``matplotlib`` (PDF rendering),
``geo2stl.cache`` (OSM cache) and the map2stl regions SQLite table, read
by ``region_data`` without importing ``app``.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from pathlib import Path

from ._core.height import TAGGED_SOURCES, untagged_fallback, withhold_untagged_street_view
from ._core.tiers import selection_reason, tier_counts, tier_fields
from ._core.timing import _StepTimer
from ._core.types import BuildingRecord
from ._pano.orchestrator import _seed_multiview_registration
from ._region_render._pages import _load_known_heights, _render_pdf
from .config import current as _cfg
from .region_data import (
    _drop_buildings_in_water,
    _extract_high_rises,
    _load_osm_for_region,
    _load_region_bbox,
    _load_site_anchor_overrides,
    _load_site_elevated_seeds,
    _load_site_negative_seeds,
    _osm_to_building_records,
    load_site_seed_urls,
)
from .region_types import SkylinePoint
from .seed_selection import (
    _auto_replace_bad_seeds,
    _persisted_proposals,
    _propose_standoff_locations,
    _screen_locations,
)
from .streetview_io import _resolve_api_key, parse_streetview_url
from .survey_publish import summarize as summarize_survey
from .tier_display import tag_disagreements

logger = logging.getLogger(__name__)


#: ``heights.json`` layout version; 2 added ``tier_counts`` and per-row tiers (F-SKY26). Additive
#: since (still 2, 2026-10-09): ``selection_reason`` on every row, ``measured_m`` /
#: ``measured_methods`` / ``tag_disagrees`` on tagged rows a measurement disagrees with, and the
#: top-level ``tag_disagreements`` list. 3 (2026-10-09): tier ``verified_2`` is now ``corroborated``
#: (``tiers.upgrade_tiers`` maps schema 1-2 files on read).
HEIGHTS_SCHEMA_VERSION = 3

#: Row fields that look like accuracy but do not track error (Miami SV: seed disagreement vs
#: error corr 0.0; confidence vs error 0.02-0.16). Kept for readers; the reports show ``n_views``
#: and ``anchor_dev_m`` instead (plan item 10). Written to ``heights.json`` as ``diagnostic_fields``.
DIAGNOSTIC_FIELDS = {
    "mean_confidence": "diagnostic only, not an accuracy",
    "seed_disagreement_m": "diagnostic only, not an error bar",
    "seed_std_m": "diagnostic only, not an error bar",
}


def _drone_seen_rows(building_heights: list, building_records: list[BuildingRecord],
                     pano_results: list, elevated_seeds) -> list[dict]:
    """Rows for the untagged footprints a drone seed measured that got no estimate, to be
    appended to ``building_heights`` before ``withhold_untagged_street_view`` gives them the
    prior, like any untagged footprint a seed read.

    A drone reading reaches the aggregate only when it is trusted, not flagged by the
    tower-behind check (``elevated.tower_behind``) and not disputed in fusion; a footprint whose
    only reading was left out had no row at all, so it vanished from ``heights.json``
    (Cartagena v9, 2026-10-07: 41 footprints lost their only drone reading to the tower-behind
    check). The drone seeds that measured it are in ``drone_seen``; their heights are not used.
    ``pano_results``: the run's (an elevated seed's carries one segment per measured footprint).
    """
    seeds = set(elevated_seeds or ())
    if not seeds:
        return []
    have = {row.get("feature_id") for row in building_heights}
    by_id = {r.feature_id: r for r in building_records}
    seen: dict[str, set] = {}
    for pr in pano_results or ():
        if getattr(pr, "seed_name", None) not in seeds:
            continue
        for seg in getattr(pr, "matched_segments", None) or ():
            if seg.get("height_src") != "footprint":
                continue
            fid = (seg.get("matched_projection") or {}).get("feature_id")
            if fid:
                seen.setdefault(fid, set()).add(pr.seed_name)
    out = []
    for fid, by in sorted(seen.items()):
        rec = by_id.get(fid)
        if fid in have or rec is None or rec.height_source in TAGGED_SOURCES:
            continue
        out.append({"feature_id": fid, "name": rec.name, "n_views": 0,
                    "n_views_after_outlier_filter": 0, "n_view_outliers_dropped": 0,
                    "n_seeds": 0, "n_outlier_seeds": 0, "outlier_seeds": [],
                    "median_height_m": None, "weighted_height_m": None, "mad_m": None,
                    "mean_confidence": 0.0, "per_seed_median_m": {},
                    "seed_disagreement_m": None, "seed_std_m": None, "anchor_dev_m": None,
                    "f_sky1_height_m": None,
                    "f_sky1_n_views": 0, "depth_rescue_height_m": None, "views": [],
                    "effective_height_m": None, "effective_height_source": None,
                    "drone_seen": sorted(by)})
    return out


def _chain_fallbacks(*fallbacks):
    """One ``withhold_untagged_street_view`` fallback from several: the first that gives a
    height (``untagged_prior.fallback_for`` gives None for a record it was not built on). None
    when the first is None (the constant fallback), so the constant still applies to all."""
    if not fallbacks or fallbacks[0] is None:
        return None
    fbs = [f for f in fallbacks if f is not None]

    def fallback(rec):
        got = (None, None)
        for f in fbs:
            got = f(rec)
            if got[0] is not None:
                return got
        return got
    return fallback


def _fill_unread_heights(rows: list[dict]) -> None:
    """Give ``_drone_seen_rows`` rows their published height as median / weighted height (the
    report pages plot ``weighted_height_m``); drop the ones that got no height."""
    for row in list(rows):
        if "drone_seen" not in row or row.get("median_height_m") is not None:
            continue
        h = row.get("effective_height_m")
        if h is None:
            rows.remove(row)
        else:
            row["median_height_m"] = row["weighted_height_m"] = float(h)


def _write_heights_json(
    path: Path,
    *,
    region_name: str,
    bbox,
    building_heights: list,
    building_records: list[BuildingRecord],
    known_heights: list[dict] | None,
    satellite: dict | None = None,
    survey=None,
) -> None:
    """Dump the aggregated per-building heights next to the HTML report.

    ``satellite``: ``{feature_id: [SatReading]}`` (``satellite_fusion.load_region``): an
    unmeasured tagged row's readings, so one agreeing reading can verify its ``osm_tag``
    (``tiers.tag_witness``) and an agreeing pair can disagree with it (``tag_disagrees``).
    Unmeasured rows get their ``selection_reason`` here; ``tag_disagreements`` lists every
    tagged row whose measurement disagrees with its published tag (logged too).

    ``survey``: the run's ``survey_publish.SurveyOverlay`` (F-SKY26 2d), applied to the tag-only
    rows too (survey truth outranks the tag); the file's ``survey`` block counts the survey rows.

    The aggregation is the pipeline's actual answer, and it used to live only
    inside a rendered figure. Anything that wants to score the run — a vendor
    plate used as ground truth, a surveyed height list, a before/after
    comparison across a fix — needs it as data, so it is written here with the
    footprint metadata each row has to be joined against (centroid, area, OSM
    tag and its provenance).
    """
    # ``building_heights`` arrives already aggregated —
    # _seed_multiview_registration runs aggregate_building_heights before
    # returning it — so re-aggregating here raised AttributeError on the
    # dicts it hands back. Copy rather than mutate: the same list was already
    # passed to the HTML report.
    rows = [dict(row) for row in building_heights]
    by_id = {b.feature_id: b for b in building_records}
    for row in rows:
        rec = by_id.get(row["feature_id"])
        if rec is None:
            continue
        row["centroid_lat"] = rec.centroid_lat
        row["centroid_lon"] = rec.centroid_lon
        row["area_m2"] = rec.area_m2
        row["height_tag_m"] = rec.height_tag_m
        row["height_source"] = rec.height_source
        # The exterior ring, so a consumer can rasterize the footprint instead
        # of approximating it with a disc around the centroid. Only the rows
        # that got an estimate are written, so this stays a few hundred KB.
        try:
            ring = list(rec.geometry.exterior.coords)
            row["footprint_lonlat"] = [[round(x, 6), round(y, 6)]
                                       for x, y in ring]
        except Exception:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            row["footprint_lonlat"] = None
    # every OSM-tagged building, measured or not: its tag is the published height
    # (SKYLINE_PREFER_TAGS), so the data product is complete where the tags are. Cartagena
    # 2026-10-06: two published towers fell out once only trusted drone readings counted.
    # ``measured: False`` rows are not scored (benchmark.load_report).
    seen = {row["feature_id"] for row in rows}
    for rec in building_records:
        if rec.feature_id in seen or rec.height_source not in ("osm_tag", "osm_levels") \
                or not rec.height_tag_m or rec.geometry is None:
            continue
        try:
            ring = [[round(x, 6), round(y, 6)] for x, y in rec.geometry.exterior.coords]
        except Exception:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            continue
        sat_rs = (satellite or {}).get(rec.feature_id) or []
        sat_readings = []
        if sat_rs:
            from .satellite_fusion import tier_readings  # noqa: PLC0415
            sat_readings = tier_readings(sat_rs)
        tf = tier_fields(sat_readings, published_m=float(rec.height_tag_m),
                         tag_m=float(rec.height_tag_m), tag_source=rec.height_source)
        extra = ({"satellite": {r.method: [round(r.height_m, 1), round(r.conf, 2)]
                                for r in sat_rs}} if sat_rs else {})
        row = {"feature_id": rec.feature_id, "name": rec.name, "measured": False,
               "effective_height_m": float(rec.height_tag_m),
               "effective_height_source": rec.height_source, "n_views": 0,
               "n_seeds": 0, "per_seed_median_m": {},
               "centroid_lat": rec.centroid_lat, "centroid_lon": rec.centroid_lon,
               "area_m2": rec.area_m2, "height_tag_m": rec.height_tag_m,
               "height_source": rec.height_source, "footprint_lonlat": ring,
               **extra, **tf,
               "no_survey_height_m": float(rec.height_tag_m),
               "no_survey_source": rec.height_source, "no_survey_tier": tf["tier"]}
        row["selection_reason"] = selection_reason(row)
        if survey is not None:
            survey.apply(row)
        rows.append(row)
    # tagged rows whose measurement disagrees with the published tag (review item 6): the tag
    # stays published, both values are listed here and on the row (tier_display.tag_note)
    disagreements = tag_disagreements(rows)
    for d in disagreements:
        logger.info(f"[tiers] {d['name']} ({d['feature_id']}): measured {d['measured_m']:.0f} m "
                    f"({', '.join(d['measured_methods'])}) vs tag {d['tag_m']:.0f} m; tag published")

    doc = {
        # 2: rows carry verification tiers and the survey-blind answer (F-SKY26 2a/2c); 3: tier names
        "schema_version": HEIGHTS_SCHEMA_VERSION,
        "region": region_name,
        "bbox_nsew": [bbox.north, bbox.south, bbox.east, bbox.west],
        "n_building_records": len(building_records),
        "known_heights": known_heights or [],
        "tier_counts": tier_counts(rows),
        **({"survey": summarize_survey(rows)} if survey is not None else {}),
        "tag_disagreements": disagreements,
        "diagnostic_fields": DIAGNOSTIC_FIELDS,
        "buildings": rows,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        logger.info(f"[heights_json] {len(rows)} buildings -> {path}")
    except Exception as exc:      # diagnostics must never break a run  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
        logger.warning(f"[heights_json] failed: {exc}")


def run_region_pdf_report(
    region_name: str,
    output_pdf: Path,
    seed_urls: list[str] | None = None,
    explicit_api_key: str | None = None,
    *,
    trace=None,
    skip_pdf: bool = False,
    progress_cb=None,
) -> dict:
    """The region run, as before F-UNIFY Phase 2: a thin wrapper over
    :func:`skyline.service.run_region` (config from the site file and env) that
    returns its ``summary`` dict."""
    from .service import run_region  # noqa: PLC0415
    return run_region(
        region_name, output_pdf=output_pdf, seed_urls=seed_urls, api_key=explicit_api_key,
        trace=trace, skip_pdf=skip_pdf, progress_cb=progress_cb).summary


def _run_pipeline(
    region_name: str,
    output_pdf: Path,
    seed_urls: list[str] | None = None,
    explicit_api_key: str | None = None,
    *,
    bbox=None,
    trace=None,
    skip_pdf: bool = False,
    progress_cb=None,
) -> dict:
    """The region pipeline. Switches come from the active ``SkylineConfig``
    (``config.current()``, set by ``service.run_region``); ``bbox`` None loads the region's."""
    # Wall-clock timing per pipeline step, surfaced in the HTML report so
    # contributors can see where a run spends its time without re-instrumenting
    # by hand. ``timer`` accumulates sub-steps (level=1) across loop iterations
    # — e.g. the 5 per-seed registration phases summed over all seeds.
    # ``progress_cb(label, done, total)`` (see ``_StepTimer``) lets the app show progress and
    # stop the run at a step boundary by raising; None leaves the run exactly as it was.
    timer = _StepTimer(progress_cb)
    _timed = timer.timed

    cfg = _cfg()
    api_key = _resolve_api_key(explicit_api_key)
    if bbox is None:
        bbox = _load_region_bbox(region_name)
    with _timed("OSM fetch"):
        osm_data, osm_source = _load_osm_for_region(bbox)

    buildings = osm_data.get("buildings", {}).get("features") or []
    high_rises = _extract_high_rises(osm_data)
    building_records = _osm_to_building_records(osm_data)
    # F-SKY8: optionally enrich with Microsoft Buildings (satellite-derived)
    # polygons. Gated on per-site flag because the first run downloads
    # ~10–50 MB per quadkey tile; opt-in keeps default behaviour unchanged.
    if cfg.use_satellite_footprints:
        from .satellite_footprints import (
            fetch_microsoft_buildings_for_bbox,
            merge_satellite_into_osm,
        )
        with _timed("F-SKY8 satellite footprints (fetch + merge)"):
            sat_polys = fetch_microsoft_buildings_for_bbox(
                (bbox.south, bbox.west, bbox.north, bbox.east))
            building_records = merge_satellite_into_osm(
                building_records, sat_polys)
    # Drop building records whose centroid sits inside an OSM water polygon.
    # Catches both raw-OSM noise and (more commonly) Microsoft-satellite
    # footprints that hallucinate piers/marinas as building rectangles —
    # those would otherwise project into seed views and compete in the
    # matcher as plausible candidates.
    with _timed("Drop buildings in water"):
        building_records = _drop_buildings_in_water(building_records, osm_data)
    # Per-building terrain attach removed (2026-05-28): it was a per-centroid
    # open-meteo call (~1040 round-trips for 83k buildings → ~31 min/run) for
    # near-zero value — Cartagena's buildings sit ~at ground level. Records
    # keep terrain_elev_m=0.0 (the BuildingRecord default), so downstream
    # height math just drops the terrain correction. Seed camera elevations
    # are still fetched separately (small, ~11 points) where they matter.

    # F-SKY10: fetch the per-region satellite image once and stash it for
    # the per-view matcher closure. Failures degrade gracefully — the
    # matcher just runs without the cross-view rerank.
    cross_view_state: dict | None = None
    if cfg.use_cross_view_scoring:
        try:
            from .satellite_image import fetch_region_satellite
            with _timed("F-SKY10 cross-view satellite image"):
                sat_image, sat_project, sat_meta = fetch_region_satellite(
                    (bbox.south, bbox.west, bbox.north, bbox.east),
                    target_m_per_px=1.0,
                )
            logger.info(f"[cross_view] satellite image loaded: zoom={sat_meta['zoom']} "
                        f"shape={sat_meta['shape']} tiles={sat_meta['tiles_loaded']}/{sat_meta['tiles_total']}")
            cross_view_state = {
                "sat_image": sat_image,
                "sat_project": sat_project,
                "sat_meta": sat_meta,
            }
        except Exception as e:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            logger.warning(f"[cross_view] satellite image fetch failed: {e}")
            cross_view_state = None

    # F-SKY11.1 Path B: optionally precompute coastline keypoints once
    # per region. The per-seed pano recovery sweep uses these to seed the
    # joint anchor optimizer. Reuses cross_view_state's satellite image
    # when present to avoid a duplicate fetch.
    pano_recovery_state: dict | None = None
    if cfg.use_pano_coastline_recovery:
        _pano_precompute_t0 = time.perf_counter()
        try:
            # OSM coastline + water polygons — extracted at region scope
            # for both Phase B (verifier) and Phase C (primary).
            try:
                from .osm_water import (  # noqa: PLC0415
                    extract_coastline_features,
                    extract_green_features,
                    extract_water_features,
                )
                osm_coastline_features = extract_coastline_features(osm_data)
                osm_water_features = extract_water_features(osm_data)
                osm_green_features = extract_green_features(osm_data)
            except Exception as _e_osm_extract:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
                logger.warning(f"[pano_recovery] OSM extraction failed: {_e_osm_extract}")
                osm_coastline_features = []
                osm_water_features = []
                osm_green_features = []

            # F-SKY13 Phase C: skip the satellite HSV path entirely.
            # OSM is the trusted keypoint source; the satellite mask
            # provides no information we need when Phase C is on.
            if cfg.phase_c:
                if not osm_coastline_features:
                    logger.info("[pano_recovery] Phase C: no OSM coastline "
                                "for this region — recovery skipped")
                else:
                    pano_recovery_state = {
                        "primary_source": "osm",
                        # Satellite fields are None in Phase C; legacy
                        # code paths must read them via .get() and
                        # tolerate absence.
                        "sat_water": None,
                        "sat_project": None,
                        "water_frac": None,
                        "osm_coastline_features": osm_coastline_features,
                        "osm_water_features": osm_water_features,
                        "osm_green_features": osm_green_features,
                        "drive_anchor": bool(
                            cfg.drive_pano_recovery_anchor),
                    }
                    logger.info(f"[pano_recovery] Phase C ACTIVE  "
                                f"osm_coastline_features={len(osm_coastline_features)} "
                                "(OSM-primary, satellite HSV skipped)")
            else:
                # Legacy / Phase B path: satellite HSV drives recovery.
                from .coastline_registration import (
                    detect_sat_water_mask,
                )
                from .satellite_image import fetch_region_satellite
                if cross_view_state is not None:
                    sat_image = cross_view_state["sat_image"]
                    sat_project = cross_view_state["sat_project"]
                else:
                    sat_image, sat_project, _meta = fetch_region_satellite(
                        (bbox.south, bbox.west, bbox.north, bbox.east),
                        target_m_per_px=2.0,
                    )
                sat_water = detect_sat_water_mask(sat_image)
                water_frac = float(sat_water.mean())
                if water_frac < 0.02:
                    logger.info(f"[pano_recovery] region has <2% water "
                                f"({water_frac:.1%}) — coastline recovery skipped")
                else:
                    pano_recovery_state = {
                        "primary_source": "satellite",
                        "sat_water": sat_water,
                        "sat_project": sat_project,
                        "water_frac": water_frac,
                        "osm_coastline_features": osm_coastline_features,
                        "osm_water_features": osm_water_features,
                        "osm_green_features": osm_green_features,
                        "drive_anchor": bool(
                            cfg.drive_pano_recovery_anchor),
                    }
                    logger.info(f"[pano_recovery] region satellite water "
                                f"{water_frac:.1%} — keypoints will be computed "
                                "per-seed inside _seed_multiview_registration")
        except Exception as e:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            logger.warning(f"[pano_recovery] region precomputation failed: {e}")
            pano_recovery_state = None
        timer.record("F-SKY11/13 pano-recovery precompute",
                     time.perf_counter() - _pano_precompute_t0)

    merged_seed_urls = load_site_seed_urls(region_name)
    for extra in seed_urls or []:
        extra_text = str(extra).strip()
        if extra_text and extra_text not in merged_seed_urls:
            merged_seed_urls.append(extra_text)

    seeds: list[SkylinePoint] = []
    for idx, url in enumerate(merged_seed_urls):
        parsed = parse_streetview_url(url)
        if parsed is None:
            continue
        lat, lon, heading, fov, pitch, pano_id = parsed
        seeds.append(
            SkylinePoint(
                name=f"seed_{idx+1}",
                lat=lat,
                lon=lon,
                heading=heading,
                source="seed",
                score=1.0,
                fov=fov,
                pitch=pitch,
                pano_id=pano_id,
            )
        )

    # F-WEB1: fetch web skyline seeds (Flickr / Wikimedia) and append to the
    # user seeds list.  Returns empty when FLICKR_API_KEY is absent and
    # Wikimedia returns nothing.  Web seeds are single-image (no 360° spin).
    web_image_cache: dict = {}
    try:
        from .web_image_seed import web_skyline_seeds as _web_seeds  # noqa: PLC0415
        _bbox_center = (
            (bbox.north + bbox.south) * 0.5,
            (bbox.east + bbox.west) * 0.5,
        )
        if cfg.use_commons_photos:
            from .web_image_seed import commons_skyline_seeds  # noqa: PLC0415
            _web_out, web_image_cache = commons_skyline_seeds(
                city_name=region_name,
                bbox_nsew=(bbox.north, bbox.south, bbox.east, bbox.west),
                cache_dir=output_pdf.parent / output_pdf.stem / "web_images",
            )
        else:
            _web_out, web_image_cache = _web_seeds(
                city_name=region_name,
                max_images=3,
                cache_dir=output_pdf.parent / output_pdf.stem / "web_images",
                region_bbox_center=_bbox_center,
                bbox_nsew=(bbox.north, bbox.south, bbox.east, bbox.west),
            )
        if _web_out:
            logger.info(f"[web_seed] adding {len(_web_out)} web image seed(s) "
                        f"for {region_name!r}")
            seeds = list(seeds) + _web_out
    except Exception as _web_exc:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
        logger.warning(f"[web_seed] fetch failed: {_web_exc}")

    # Generate geometry-driven auto-proposals from OSM tall-building cluster.
    # These are screened via Street View but NOT fed into multiview registration
    # unless the user explicitly promotes them to seed_urls in the sites JSON.
    # Saved per region (and bbox) after the first run, so repeated runs look from the same places.
    auto_points = _persisted_proposals(
        region_name, lambda: _propose_standoff_locations(
            bbox, high_rises, osm_data,
            extra_centroids=[(b.centroid_lat, b.centroid_lon) for b in building_records
                             if b.height_source == "ms_buildings"]),
        bbox=bbox)

    # If no seeds were provided, use the top 3 auto-proposals as provisional
    # seeds so that cities without a sites/<region>.json still run end-to-end.
    if not seeds:
        provisional = auto_points[:3]
        seeds = [
            SkylinePoint(
                p.name, p.lat, p.lon, p.heading, "seed", 1.0, p.fov, p.pitch
            )
            for p in provisional
        ]
        # Remove from auto_points so they don't appear twice in screened.
        auto_points = auto_points[3:]

    # Screen seeds + auto-proposals together so the PDF map shows all candidates.
    all_points = seeds + auto_points
    with _timed("Screen locations (Street View)"):
        screened = _screen_locations(all_points, api_key)

    anchor_overrides = _load_site_anchor_overrides(region_name)
    negative_seeds = _load_site_negative_seeds(region_name)
    elevated_seeds = _load_site_elevated_seeds(region_name)

    # Auto-replace bad seeds: when a user-supplied seed snaps to a
    # location with no clear skyline (Street View "no buildings in any
    # direction"), swap it with the best-scoring auto-proposal nearby.
    # Skips seeds listed in ``negative_seeds`` (intentionally bad — we'd
    # waste a productive auto-proposal slot) and seeds with a manual
    # ``anchor_offsets_deg`` (the override is location-specific; swapping
    # would silently invalidate the user's calibration). Drone seeds (``elevated_seeds``) are
    # kept too: the screen judges street views.
    skip_replace = (set(negative_seeds or ()) | set((anchor_overrides or {}).keys())
                    | set(elevated_seeds))
    with _timed("Auto-replace bad seeds"):
        seeds, seed_substitutions = _auto_replace_bad_seeds(
            seeds, auto_points, screened, skip_names=skip_replace)
    if seed_substitutions:
        for orig, repl in seed_substitutions:
            logger.warning(f"[auto_seed] {orig.name} ({orig.lat:.5f},{orig.lon:.5f} "
                           f"hdg {orig.heading:.0f}deg) -> ({repl.lat:.5f},"
                           f"{repl.lon:.5f} hdg {repl.heading:.0f}deg) "
                           f"[auto-replaced; original seed failed screening]")

    # Run auto-proposed standoff locations through the full pipeline in
    # ADDITION to the user-supplied seeds (skipping any consumed by the
    # auto-replace pass above and anything that failed screening). This
    # multiplies coverage on sites where user seeds are sparse — Chicago
    # ships with only 2 user URLs but ~6 auto-proposals were previously
    # used only as a swap pool.
    used_auto_names = {repl.name for (_, repl) in seed_substitutions}
    screened_by_name = {
        str((row.get("point") or row.get("requested_point")).name): row
        for row in screened
        if (row.get("point") or row.get("requested_point")) is not None
    }
    additional_seeds: list[SkylinePoint] = []
    for ap in auto_points:
        if ap.name in used_auto_names:
            continue
        scr = screened_by_name.get(ap.name)
        if scr is None or scr.get("coverage") == "rejected":
            continue
        additional_seeds.append(ap)
    if additional_seeds:
        logger.info(f"[auto_seed] running {len(additional_seeds)} auto-proposals "
                    f"through pipeline in addition to {len(seeds)} user seeds")
        seeds = list(seeds) + additional_seeds

    max_plausible_height_m = cfg.max_plausible_height_m
    if anchor_overrides:
        logger.info(f"[anchor_overrides] {anchor_overrides}")
    if negative_seeds:
        logger.info(f"[negative_seeds] {sorted(negative_seeds)}")
    logger.info(f"[max_plausible_height_m] {max_plausible_height_m:.0f}")
    elevated_state = None
    if elevated_seeds:
        logger.info(f"[elevated_seeds] {sorted(elevated_seeds)}")
        from ._pano.elevated import ground_layers  # noqa: PLC0415
        with _timed("OSM ground layers (elevated seeds)"):
            elevated_state = ground_layers(osm_data, bbox, region_name)
    # F-SKY26 step 7: offline satellite readings (site flag use_satellite_heights); the run
    # only reads runs/satellite/<region>/readings.json
    satellite = None
    if cfg.use_satellite_heights:
        from .satellite_fusion import load_region  # noqa: PLC0415
        satellite = load_region(region_name, building_records) or None
        if satellite and elevated_state is not None:
            # raw readings: elevated_estimates makes the fusion readings and also uses the
            # low ones (dropped from fusion) for the tower-behind test (F-SKY26 step 6)
            elevated_state["satellite"] = satellite
    # 2026-10-10 (site flag use_cadastre_band): the cadastre's floor count bounds a single image
    # reading in place of the 2x rule; the cadastre never publishes a height
    cadastre_band = None
    if cfg.cadastre_band:
        from .cadastre_heights import load_band  # noqa: PLC0415
        cadastre_band = load_band(region_name, building_records) or None
    # T21: the screening thumbnails are read only by the PDF's screening page.
    if skip_pdf or not cfg.render_pdf:
        for _row in screened:
            if isinstance(_row, dict):
                _row["image"] = None
    with _timed("Multiview registration (per-seed)"):
        seed_views, building_heights, pano_results = _seed_multiview_registration(
            seeds, building_records, api_key,
            anchor_overrides=anchor_overrides,
            negative_seeds=negative_seeds,
            trace=trace,
            max_plausible_height_m=max_plausible_height_m,
            cross_view_state=cross_view_state,
            pano_recovery_state=pano_recovery_state,
            timer=timer,
            web_image_cache=web_image_cache or None,
            elevated_seeds=elevated_seeds,
            elevated_state=elevated_state,
        )
    # T28: untagged buildings get the fallback height; the Street View value stays in
    # each row (``street_view_m``) for the benchmark. SKYLINE_WITHHOLD_UNTAGGED=0 turns it off.
    # The fallback is the T41 height prior; its neighbours are the buildings the run
    # estimated, as in its training data. Drone seeds' trusted readings win over it.
    _est_ids = {row.get("feature_id") for row in building_heights}
    # footprints a drone seed measured but whose readings all were left out (tower behind,
    # untrusted, disputed) get a row too, so the prior publishes for them (F-SKY26, 2026-10-08)
    _unread = _drone_seen_rows(building_heights, building_records, pano_results, elevated_seeds)
    _est_recs = [r for r in building_records if r.feature_id in _est_ids]
    _fallback = untagged_fallback(_est_recs, region=region_name)
    if _unread:
        logger.info(f"[elevated] {len(_unread)} untagged footprint(s) measured by a drone seed "
                    f"with no usable reading: prior row added")
        building_heights.extend(_unread)
        # the prior predicts only the records it is given: the estimated ones keep their
        # neighbours (and values); the drone-seen ones get theirs from the wider set
        _ids = {row["feature_id"] for row in _unread}
        _fallback = _chain_fallbacks(_fallback, untagged_fallback(
            _est_recs + [r for r in building_records if r.feature_id in _ids], region=region_name))
    n_withheld = withhold_untagged_street_view(
        building_heights, building_records,
        fallback=_fallback,
        measured_seeds=set(elevated_seeds or ()), satellite=satellite,
        floors=(elevated_state or {}).get("floors"), cadastre_band=cadastre_band)
    _fill_unread_heights(building_heights)
    if n_withheld:
        logger.info(f"[withhold_untagged] {n_withheld} untagged building(s): Street View "
                    f"height withheld, fallback used")
    # F-SKY26 2d (site flag use_survey_heights): survey truth from the cached survey outranks the
    # tag and the image readings; the survey-blind answer stays in no_survey_* for the benchmark
    survey = None
    from . import survey_publish  # noqa: PLC0415
    survey_publish.set_active(None)
    if survey_publish.enabled():
        survey = survey_publish.build_overlay(
            region_name, building_heights, building_records, osm_data,
            drone_seeds=set(elevated_seeds or ()))
        if survey is not None:
            done = Counter(survey.apply(row) for row in building_heights)
            survey_publish.set_active(survey)
            logger.info(f"[survey_publish] measured rows: {done.get('survey', 0)} survey, "
                        f"{done.get('stale', 0)} survey (stale-flagged), "
                        f"{done.get('nested', 0)} nested (survey withheld)")

    # Load surveyed ground-truth heights from sites/<region>.json if present.
    known_heights = _load_known_heights(region_name, building_records)

    if not skip_pdf and cfg.render_pdf:
        with _timed("Render PDF"):
            _render_pdf(
                output_pdf,
                bbox,
                osm_source,
                osm_data,
                buildings_count=len(buildings),
                high_rise_count=len(high_rises),
                screened=screened,
                seed_views=seed_views,
                building_heights=building_heights,
                building_records=building_records,
                known_heights=known_heights or None,
                pano_results=pano_results,
                pano_only=cfg.pano_only_pdf,
            )

    # F-SKY15: parallel HTML diagnostic report. Default ON because the
    # cost is small (one PNG per seed via the existing minimap renderer);
    # set SKYLINE_CV_HTML_REPORT=0 to disable. Failures are swallowed
    # rather than allowed to break the PDF path — HTML is a diagnostic
    # tool, not the canonical output.
    if cfg.html_report:
        try:
            from .html_report import write_region_report  # noqa: PLC0415
            html_out_dir = output_pdf.parent / output_pdf.stem
            _html_t0 = time.perf_counter()
            write_region_report(
                html_out_dir,
                region_name=bbox.name,
                seed_views=seed_views,
                osm_data=osm_data,
                buildings_by_id={b.feature_id: b for b in building_records},
                building_heights=building_heights,
                step_timings=timer.rows,
                screened=screened,
                region_bbox=bbox,
                pano_results=pano_results,
            )
            logger.info(f"[timing] Render HTML: {time.perf_counter() - _html_t0:.2f}s")
        except Exception as _html_e:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            logger.warning(f"[F-SKY15] HTML report failed: {_html_e}")

    # Machine-readable heights. Until now the aggregated per-building result
    # existed only inside the rendered PDF and HTML, so any accuracy check —
    # against surveyed heights, against a registered vendor plate, against a
    # previous run — meant scraping a report. Written unconditionally because
    # it is a few hundred KB and every evaluation depends on it.
    if progress_cb is not None:
        progress_cb("Writing heights", None, None)
    _write_heights_json(
        output_pdf.parent / output_pdf.stem / "heights.json",
        region_name=bbox.name,
        bbox=bbox,
        building_heights=building_heights,
        building_records=building_records,
        known_heights=known_heights,
        satellite=satellite,
        survey=survey,
    )

    good = len([r for r in screened if r["coverage"] == "good"])
    medium = len([r for r in screened if r["coverage"] == "medium"])
    weak = len([r for r in screened if r["coverage"] == "weak"])
    return {
        "region": bbox.name,
        "output_pdf": str(output_pdf),
        "osm_source": osm_source,
        "seed_urls_used": len(merged_seed_urls),
        "auto_proposals": len(auto_points),
        "buildings": len(buildings),
        "high_rises": len(high_rises),
        "building_records": len(building_records),
        "locations_screened": len(screened),
        "seed_registration_views": len(seed_views),
        "seed_extracted_buildings": len(building_heights),
        "known_heights_loaded": len(known_heights),
        "coverage": {"good": good, "medium": medium, "weak": weak},
    }
