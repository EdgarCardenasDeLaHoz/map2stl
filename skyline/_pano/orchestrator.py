"""skyline._pano.orchestrator — extracted from pano_registration.py (A2 split)."""
from __future__ import annotations

import json
import logging
import math
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

import numpy as np

from city2stl.resources import free_gpu_cache
from geo2stl.geo import M_PER_DEG_LAT, m_per_deg_lon

from .._core.height import aggregate_building_heights
from .._core.segmentation import (
    _neural_sky_and_building_masks,
    clear_neural_cache,
    skyline_column_share,
)
from .._core.timing import _StepTimer
from .._core.types import BuildingRecord
from .._region_render._draw import _negative_seed_views
from ..config import current as _cfg
from ..region_data import _fetch_elevations
from ..region_types import SeedViewRegistration, SkylinePoint, StitchedPanoResult
from ..streetview_io import _meta_location, _streetview_image, _streetview_metadata
from .capture import _capture_pano_views
from .detect import (
    _build_and_detect_pano,
    _count_skyline_buildings,
    _register_views,
    _smooth_matches_across_views,
    _smooth_pano_matches_against_views,
)
from .elevated import (
    capture_sphere_pano,
    elevated_estimates,
    measure_elevated_seed,
)
from .heading import _recover_anchor_offset, _recover_pano_heading

logger = logging.getLogger(__name__)

#: Drone seeds captured at 30 deg in two pitch rows (``elevated.capture_sphere_pano``, 24
#: images per seed instead of 12) for ~2.5x the angular resolution. Opt-in (=1) until the
#: pixel thresholds of measure_footprints are scaled for it (2026-10-06: seed_1 got worse).
#: Headings of that capture: the spin headings (12 at 30 deg) unless set to a count N
#: (headings i x 360 / N). The truth-city spheres (San Juan, Fort Lauderdale, Honolulu, Sunny
#: Isles; 2026-10-10) are cached at 15 headings: a region run reuses them without a fetch with
#: SKYLINE_ELEVATED_HIRES_HEADINGS=15 (``capture_sphere_pano`` gives up on the first miss).

#: Pano screen, second measure (T35): a pano whose best view has a building meeting the sky in
#: at least this share of its columns passes even below the building-coverage cut. A far skyline
#: across water is a thin band: Boston's auto_270_1400m covers 4.3 % of the frame with a skyline
#: in every column, and Benidorm's view across the bay 5-16 % with one in half of them. The
#: rejected La Défense panos (no buildings) score 0-0.2 %, a tree-lined Madrid park 18 %.
SKYLINE_COLUMNS_PASS = 0.40


def _passes_pano_screen(coverage: float, column_share: float, cut: float) -> bool:
    """Keep a pano with enough building pixels, or with a skyline across enough columns."""
    return coverage >= cut or column_share >= SKYLINE_COLUMNS_PASS


def _seed_multiview_registration(
    seeds: list[SkylinePoint],
    buildings: list[BuildingRecord],
    api_key: str,
    spin_step_deg: float = 30.0,
    anchor_overrides: dict[str, float] | None = None,
    negative_seeds: set[str] | None = None,
    trace=None,
    max_plausible_height_m: float = 300.0,
    cross_view_state: dict | None = None,
    pano_recovery_state: dict | None = None,
    timer: _StepTimer | None = None,
    web_image_cache: dict[str, np.ndarray] | None = None,
    elevated_seeds: set[str] | None = None,
    elevated_state: dict | None = None,
) -> tuple[list[SeedViewRegistration], list[dict], list[StitchedPanoResult]]:
    """Capture a full 360° spin (every spin_step_deg) at each seed location.

    Each successful registration contributes height estimates to the aggregate.
    The original seed.heading from the URL is ignored on purpose — we want
    coverage of every direction from a seed, not a narrow fan.

    For seeds with a pano_id (parsed from the URL) we hit that exact pano so
    the captured image actually corresponds to where the user pointed.
    Without pano_id, we resolve the snapped pano via metadata once per seed
    and rebind lat/lon/pano_id so projections, mini-map, and the image all
    agree on a single camera position.

    F-CLEAN8: this function is now a thin orchestrator. The five named
    helpers implement each phase (``web_image_cache`` is consumed: an entry is dropped once its seed is done):
      _capture_pano_views        — Pass 1: fetch + pitch-correct spin views
      _recover_pano_heading      — F-SKY11.1 pano-coastline heading recovery
      _recover_anchor_offset     — joint IoU optimization across all views
      _register_views            — Pass 2: per-view registration + heights
      _build_and_detect_pano     — Pass 3: 360° pano stitch + matching

    Seeds in ``elevated_seeds`` (drone Photo Spheres, the site's ``elevated_seeds``) skip all
    of that: ``_pano/elevated.py`` measures every OSM footprint from the waterline-fitted camera
    (F-DET6), using ``elevated_state`` (OSM coastline, water, roads and green).
    """
    # ── Step 1: resolve every seed to a renderable pano position. ──────────
    # Cached to keep multi-run results reproducible (the Static API's
    # location-based snap returns different panos on different calls).
    _resolve_cache_path = (
        Path(__file__).parent / "runs" / "seed_resolution_cache.json"
    )
    _resolve_cache: dict = {}
    if _resolve_cache_path.exists():
        try:
            _resolve_cache = json.loads(
                _resolve_cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            _resolve_cache = {}

    def _cache_save() -> None:
        try:
            _resolve_cache_path.parent.mkdir(parents=True, exist_ok=True)
            _resolve_cache_path.write_text(
                json.dumps(_resolve_cache, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
            pass

    def _seed_cache_key(s: SkylinePoint) -> str:
        return f"{s.name}|{s.lat:.6f}|{s.lon:.6f}|{s.pano_id or ''}"

    resolved: list[tuple[SkylinePoint, float, bool]] = []
    _snap_m: dict[str, float] = {}       # F-DET A7: proposed position -> resolved pano, metres
    seed_elevs = _fetch_elevations([(s.lat, s.lon) for s in seeds])
    for seed, seed_elev in zip(seeds, seed_elevs, strict=False):
        bound: SkylinePoint | None = None
        cache_key = _seed_cache_key(seed)

        cached = _resolve_cache.get(cache_key)
        if cached is not None:
            try:
                cached_pano = cached.get("pano_id") or None
                cached_lat = float(cached["lat"])
                cached_lon = float(cached["lon"])
                probe = _streetview_image(
                    api_key, cached_lat, cached_lon, 0.0,
                    fov=seed.fov, pitch=seed.pitch,
                    pano_id=cached_pano, radius_m=50,
                    pano_only=cached_pano is not None,
                )
                if probe is not None:
                    bound = SkylinePoint(
                        name=seed.name, lat=cached_lat, lon=cached_lon,
                        heading=seed.heading, source=seed.source,
                        score=seed.score, fov=seed.fov,
                        pitch=seed.pitch, pano_id=cached_pano,
                    )
            except Exception:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
                pass

        if bound is None and seed.pano_id:
            probe = _streetview_image(
                api_key, seed.lat, seed.lon, 0.0,
                fov=seed.fov, pitch=seed.pitch,
                pano_id=seed.pano_id, radius_m=200, pano_only=True,
            )
            if probe is not None:
                bound = seed

        if bound is None:
            for r in (200, 500, 1500, 3000):
                try:
                    meta = _streetview_metadata(
                        api_key, seed.lat, seed.lon, 0.0,
                        fov=seed.fov, pitch=seed.pitch,
                        pano_id=None, radius_m=r,
                    )
                except Exception:  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
                    continue
                if str(meta.get("status")) != "OK":
                    continue
                snap = _meta_location(meta)
                snap_pano = str(meta.get("pano_id") or "") or None
                if snap is None:
                    continue
                probe = _streetview_image(
                    api_key, snap[0], snap[1], 0.0,
                    fov=seed.fov, pitch=seed.pitch,
                    pano_id=snap_pano, radius_m=50,
                )
                if probe is None:
                    continue
                bound = SkylinePoint(
                    name=seed.name, lat=snap[0], lon=snap[1],
                    heading=seed.heading, source=seed.source,
                    score=seed.score, fov=seed.fov,
                    pitch=seed.pitch, pano_id=snap_pano,
                )
                break

        if bound is not None and cache_key not in _resolve_cache:
            _resolve_cache[cache_key] = {
                "lat": float(bound.lat),
                "lon": float(bound.lon),
                "pano_id": bound.pano_id,
            }
            _cache_save()
        if bound is None:
            continue
        _snap_m[bound.name] = float(math.hypot(
            (bound.lat - seed.lat) * M_PER_DEG_LAT,
            (bound.lon - seed.lon) * m_per_deg_lon(seed.lat)))
        is_photosphere = (
            seed.pano_id is not None and bound.pano_id == seed.pano_id)
        resolved.append((bound, float(seed_elev), is_photosphere))

    # ── Step 2: per-seed orchestration via named helpers. ───────────────────
    spin_headings = tuple(float(h)
                          for h in np.arange(0.0, 360.0, spin_step_deg))
    view_rows: list[SeedViewRegistration] = []
    pano_results: list[StitchedPanoResult] = []
    all_estimates: list = []
    elevated: list = []          # ElevatedSeed per drone seed, fused after the loop

    def _buildings_near_seed(seed_lat: float, seed_lon: float, radius_m: float = 4500.0):
        mlat = M_PER_DEG_LAT
        mlon = m_per_deg_lon(seed_lat)
        rad_sq = radius_m * radius_m
        out: list[BuildingRecord] = []
        for b in buildings:
            dx = (b.centroid_lon - seed_lon) * mlon
            dy = (b.centroid_lat - seed_lat) * mlat
            if dx * dx + dy * dy <= rad_sq:
                out.append(b)
        return out

    def _phase(label: str):
        # Level-1 sub-step timer; no-op when no timer was supplied. Repeated
        # calls (once per seed) accumulate into a single summed row.
        return timer.timed(label, level=1) if timer is not None else nullcontext()

    # Per-region building-coverage baseline from the USER (manual) seeds —
    # they define what a "good skyline" looks like for THIS region. A
    # near-skyline region (Cartagena: towers fill the frame) has high
    # user-seed coverage; a far-skyline region (Chicago Loop: small
    # distant towers) has low user-seed coverage. So an auto-seed is
    # judged RELATIVE to that baseline, not an absolute %, which doesn't
    # transfer (Chicago's rich autos sit at the same 8-10% pixel coverage
    # as Cartagena's weak one). Populated as user seeds are processed.
    _user_seed_covs: list[float] = []

    def _best_building_coverage(views: list[dict]) -> tuple[float, float]:
        """Best building-pixel share and best skyline-column share over the views."""
        best = best_cols = 0.0
        for cv in views:
            _sm, _bm = _neural_sky_and_building_masks(cv["image"])
            if _bm is not None and _bm.size:
                best = max(best, float(_bm.mean()))
                if _sm is not None:
                    best_cols = max(best_cols, skyline_column_share(_sm, _bm))
        return best, best_cols

    # Track resolved pano_ids to skip duplicates. Multiple auto-proposed seeds
    # (or user seeds at similar positions) often snap to the same Street View
    # pano — processing the same 360° spin twice wastes compute and floods the
    # report with identical panos. Dedup by the RESOLVED pano_id, not the
    # seed's nominal location, because snapping is what causes the collision.
    _seen_pano_ids: set[str] = set()

    _web_done: str | None = None
    for _seed_i, (seed, seed_elev, is_photosphere) in enumerate(resolved):
        if timer is not None:
            timer.tick("panoramas", _seed_i, len(resolved))
        # T21: a web seed's image is read only by its own seed; free it once that seed is done
        if _web_done is not None and web_image_cache is not None:
            web_image_cache.pop(_web_done, None)
        _web_done = seed.name
        # A seed's views are fresh arrays, so the previous seed's label maps, masks and anchored
        # images in the SegFormer cache can never hit again: free them (0.3-0.7 GB, 2026-10-05).
        clear_neural_cache()
        free_gpu_cache()                        # and the card's cache (CLAUDE.md)
        if seed.pano_id and seed.pano_id in _seen_pano_ids:
            logger.info(f"[dedup] {seed.name}: pano_id={seed.pano_id!r} already "
                        "processed by an earlier seed — skipping duplicate")
            continue
        if seed.pano_id:
            _seen_pano_ids.add(seed.pano_id)

        seed_buildings = _buildings_near_seed(seed.lat, seed.lon)
        # Pass 1: fetch + pitch-correct all spin views.
        with _phase("capture pano views"):
            prefetch, effective_pitch, cached_views_for_seed = _capture_pano_views(
                seed, api_key, spin_headings, is_photosphere, timer=timer,
                web_image_cache=web_image_cache,
            )

        # Elevated (drone) seed: footprint-first measurement from the waterline-fitted camera
        # instead of the street-level chain below, which assumes a camera 1.7 m up. Runs before
        # the screens: they judge street views (F-DET1 dropped the good drone seed_4).
        if elevated_seeds and seed.name in elevated_seeds and elevated_state:
            with _phase("elevated seed (F-DET6 footprint-first)"):
                try:
                    _n_hi = _cfg().elevated_hires_headings
                    hi_headings = (tuple(i * 360.0 / _n_hi for i in range(_n_hi))
                                   if _n_hi > 0 else spin_headings)
                    hi = (capture_sphere_pano(seed, api_key, hi_headings, is_photosphere)
                          if _cfg().elevated_hires else None)
                    got = measure_elevated_seed(seed, prefetch, effective_pitch, spin_step_deg,
                                                seed_buildings, elevated_state, pano=hi)
                except Exception as exc:          # never lose the run to the new path  # noqa: BLE001 reason: optional model or diagnostic stage; the run continues without it
                    logger.warning(f"[elevated] {seed.name}: failed ({exc!r})")
                    got = None
            if got is not None:
                elevated.append(got)
                view_rows.extend(got.view_rows)
                pano_results.append(replace(got.pano_result, snap_m=_snap_m.get(seed.name)))
                continue
            logger.warning(f"[elevated] {seed.name}: no waterline fit; street-level path instead")

        if not cached_views_for_seed:
            continue

        # Batch every spin view through SegFormer in one (chunked) forward
        # pass up front. Each later per-view mask call (anchor IoU sweep,
        # registration, stitch) is then a cache hit on the same ndarray —
        # identical numerics, but the transformer's fixed per-call overhead
        # is paid once for the spin instead of 12×. No-op fallback to lazy
        # per-image inference if the model is unavailable.
        with _phase("SegFormer prefetch (batched spin)"):
            from .._core.segmentation import prefetch_label_maps as _prefetch  # noqa: PLC0415
            _prefetch([cv["image"] for cv in cached_views_for_seed])

        # Negative seed: a known-bad skyline. Skip all analysis (heading
        # recovery, anchor, registration, stitch) — just keep the captured
        # frames as labelled examples for future negative-mining.
        if negative_seeds and seed.name in negative_seeds:
            view_rows.extend(_negative_seed_views(seed, cached_views_for_seed))
            logger.warning(f"[negative_seed] {seed.name}: analysis skipped, "
                           f"{len(cached_views_for_seed)} frames kept as bad-skyline example")
            continue

        # PANO SCREEN — reject bad panos right after the cheap cached
        # SegFormer pass, BEFORE the ~30-40s recovery+anchor+register+
        # detect. A rejected pano is marked bad ("is_negative") and KEPT,
        # frames-only, as a labelled bad example for future training; it
        # is shown in the report but runs no further steps. Two gates:
        #   * HARD 5% floor on building coverage for EVERY pano (incl.
        #     URL/user seeds) — catches discovered seeds that face water /
        #     a blank wall (e.g. Toronto's auto-discovered vantages).
        #   * ADAPTIVE cut for auto-seeds, relative to the region's GOOD
        #     user-seed coverage (0.35× median) — absolute thresholds
        #     don't transfer (Chicago's rich far-skyline autos sit at the
        #     same 8-10% as Cartagena's weak near one), so judge per
        #     region. Only good user seeds feed the baseline.
        # A pano below the cut still passes when a building meets the sky
        # across SKYLINE_COLUMNS_PASS of its columns: a far skyline across
        # water is a thin band of the frame (T35).
        _best_cov, _best_cols = _best_building_coverage(cached_views_for_seed)
        _is_auto = seed.name.startswith("auto")
        _cut = 0.05  # hard floor, all panos
        if _is_auto and _user_seed_covs:
            _cut = max(0.05, 0.35 * float(np.median(_user_seed_covs)))
        logger.info(f"[pano_screen] {seed.name}: building coverage "
                    f"{_best_cov*100:.1f}% (reject < {_cut*100:.1f}%), skyline columns "
                    f"{_best_cols*100:.0f}% (pass >= {SKYLINE_COLUMNS_PASS*100:.0f}%)")
        if not _passes_pano_screen(_best_cov, _best_cols, _cut):
            logger.warning(f"[pano_screen] {seed.name}: BAD PANO — coverage "
                           f"{_best_cov*100:.1f}% < {_cut*100:.1f}% and skyline columns "
                           f"{_best_cols*100:.0f}% < {SKYLINE_COLUMNS_PASS*100:.0f}%; kept as bad "
                           f"example, no recovery/anchor/register/detect")
            view_rows.extend(_negative_seed_views(
                seed, cached_views_for_seed, reason=(
                    f"low building coverage {_best_cov*100:.0f}%")))
            continue
        if not _is_auto:
            _user_seed_covs.append(_best_cov)

        # F-DET1: building-count early-out.
        # Count buildings (pieces of the building mask's top edge, cut at
        # height steps; ``_count_skyline_buildings``) across the best 3 views
        # (SegFormer already batched above = cache hits, ~1 ms each). If the
        # total is below the threshold, the camera almost certainly isn't
        # facing a skyline — skip the 30–60 s recovery+anchor+register chain.
        # Counting connected components alone (before T26) read a continuous
        # city as one blob and dropped good far-skyline seeds.
        _FDET1_MIN_BUILDINGS = 6
        _top3_views = sorted(
            cached_views_for_seed,
            key=lambda _cv: _cv.get("sv_score", 0.0),
            reverse=True,
        )[:3]
        _total_buildings = 0
        for _cv3 in _top3_views:
            _, _bm3 = _neural_sky_and_building_masks(_cv3["image"])
            if _bm3 is not None:
                _total_buildings += _count_skyline_buildings(_bm3)
        logger.info(f"[F-DET1] {seed.name}: buildings (top-3 views) = {_total_buildings}")
        if _total_buildings < _FDET1_MIN_BUILDINGS:
            logger.warning(f"[F-DET1] {seed.name}: EARLY-OUT — "
                           f"{_total_buildings} buildings < {_FDET1_MIN_BUILDINGS}; "
                           "no skyline detected, kept as bad example")
            view_rows.extend(_negative_seed_views(
                seed, cached_views_for_seed,
                reason=f"low building detection ({_total_buildings} buildings)"))
            continue

        # Retrieve the effective pitch from the helper's output.
        effective_pitch = cached_views_for_seed[0]["cap"].viewpoint.pitch if cached_views_for_seed else seed.pitch

        # Pano-coastline heading recovery (F-SKY11.1 / F-SKY13 Phase C
        # + F-SKY18 pano vegetation).
        # Skip the expensive coastline/vegetation heading recovery when a
        # manual ``anchor_offsets_deg`` override exists for this seed: the
        # recovery's result would be DISCARDED by _recover_anchor_offset
        # (the override wins), so running it just burns the rejected-view
        # SegFormer + the 360° vegetation sweep for nothing. Recovery
        # diagnostics (IoU, projected coastline) are then unavailable for
        # those seeds — purely cosmetic.
        _has_manual_anchor = (anchor_overrides or {}).get(seed.name) is not None
        if _has_manual_anchor:
            (
                pano_recovered_offset, pano_recovered_peak,
                pano_recovered_sigma, pano_water_frac,
                pano_osm_iou, pano_osm_n_keypoints,
                pano_projected_coastline, pano_projected_vegetation,
            ) = (None, None, None, None, None, None, None, None)
            logger.info(f"[recover] {seed.name}: skipped heading recovery "
                        f"(manual anchor override present)")
        else:
            with _phase("recover pano heading (F-SKY11/13)"):
                (
                    pano_recovered_offset, pano_recovered_peak,
                    pano_recovered_sigma, pano_water_frac,
                    pano_osm_iou, pano_osm_n_keypoints,
                    pano_projected_coastline, pano_projected_vegetation,
                ) = _recover_pano_heading(
                    seed, prefetch, cached_views_for_seed,
                    effective_pitch, spin_step_deg, pano_recovery_state,
                    timer=timer,
                )

        # Joint anchor optimization across all views.
        with _phase("recover anchor offset (joint IoU)"):
            anchor_offset = _recover_anchor_offset(
                seed, cached_views_for_seed, seed_buildings,
                pano_recovered_offset, pano_recovered_peak, pano_recovered_sigma,
                pano_recovery_state, anchor_overrides,
                timer=timer,
            )

        # Pass 2: per-view registration + height extraction.
        with _phase("register views + heights"):
            seed_view_rows, seed_estimates = _register_views(
                seed, seed_elev, cached_views_for_seed, seed_buildings,
                anchor_offset, cross_view_state, negative_seeds,
                max_plausible_height_m,
                pano_osm_iou, pano_osm_n_keypoints, pano_projected_coastline,
                pano_recovered_offset, pano_recovered_peak,
                pano_recovered_sigma, pano_water_frac,
                trace=trace,
                timer=timer,
                pano_projected_vegetation=pano_projected_vegetation,
            )

        # Cross-view match smoothing (consistency vote): the per-view
        # matcher occasionally lands a single segment on a different
        # OSM building than the consensus across the seed's other views
        # see — the classic "5 views agree tower X is at this bearing,
        # one dissenter picks a neighbour". Promote popular candidates
        # from match_diagnostics where the current match was chosen by
        # only one view and a runner-up was chosen by ≥2 others.
        with _phase("cross-view match smoothing"):
            _smooth_matches_across_views(seed_view_rows)

        view_rows.extend(seed_view_rows)
        all_estimates.extend(seed_estimates)

        # Pass 3: stitched-pano detection (supplementary, non-fatal).
        is_negative_seed_for_pano = bool(negative_seeds and seed.name in negative_seeds)
        if not is_negative_seed_for_pano:
            with _phase("pano detection (stitch+depth+split+match)"):
                pano_result = _build_and_detect_pano(
                    seed, cached_views_for_seed, seed_buildings,
                    anchor_offset, spin_step_deg,
                    prefetch_views=prefetch,
                    timer=timer,
                    osm_green_features=(
                        pano_recovery_state.get("osm_green_features")
                        if pano_recovery_state else None),
                )
            if pano_result is not None:
                # Apply the same cross-view smoothing logic to the pano
                # matches. Build the per-view fid popularity from the
                # smoothed view rows and promote any pano match that
                # dissents from a popular per-view consensus. The pano
                # matcher operates on a stitched composite and has no
                # access to the per-view bearing-by-bearing consensus
                # by itself.
                _smooth_pano_matches_against_views(
                    pano_result, seed_view_rows)
                pano_results.append(replace(pano_result, snap_m=_snap_m.get(seed.name)))

    # F-SKY1 diagnostic summary: how many estimates carried a usable
    # floor-period reading, and the spread of the OSM-independent
    # inferred height. Confirms the facade-striation signal is live and
    # gives a feel for its reliability before it feeds the aggregate.
    if web_image_cache is not None:
        web_image_cache.clear()                 # T21: every web seed is done
    if _cfg().f_sky1 and all_estimates:
        fp = [e for e in all_estimates
              if getattr(e, "floor_period_px", None) is not None]
        if fp:
            import statistics as _stats  # noqa: PLC0415
            ih = [float(e.inferred_height_m) for e in fp
                  if getattr(e, "inferred_height_m", None) is not None]
            idm = [float(e.inferred_distance_m) for e in fp
                   if getattr(e, "inferred_distance_m", None) is not None]
            conf = [float(e.floor_confidence) for e in fp
                    if getattr(e, "floor_confidence", None) is not None]
            logger.info(f"[F-SKY1] floor-period hits: {len(fp)}/"
                        f"{len(all_estimates)} estimates"
                        + (f"; inferred_height med "
                           f"{_stats.median(ih):.0f}m" if ih else "")
                        + (f"; inferred_distance med "
                           f"{_stats.median(idm):.0f}m" if idm else "")
                        + (f"; confidence med {_stats.median(conf):.2f}"
                           if conf else ""))
        else:
            logger.info(f"[F-SKY1] floor-period hits: 0/{len(all_estimates)} "
                        f"estimates (no facade locked a period)")

    if elevated:
        # Across drone seeds the nearer, better-seen reading wins a disagreement
        # (footprint_detect.fuse_heights); only the kept readings reach the aggregate.
        est = elevated_estimates(elevated, satellite=(elevated_state or {}).get("satellite"))
        if elevated_state is not None:
            # F-SKY26 step 4: per-footprint floors / high_rise_seen for the publisher
            # (floor_bands.high_rise_height); the list itself carries only drone estimates
            elevated_state["floors"] = getattr(est, "floors", {})
        all_estimates.extend(est)

    agg = aggregate_building_heights(all_estimates) if all_estimates else []
    return view_rows, agg, pano_results


__all__ = [
    '_seed_multiview_registration',
]
