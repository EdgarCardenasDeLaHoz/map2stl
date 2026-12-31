"""Hand-alignment of a plate pack: save/load, ECC refine and window re-fetch.

One implementation shared by the standalone drag-align tool (``tools/align_tool/server.py``)
and the web app's Plate align page (``app/server/core/registration/plate_align.py``). Moved here from the
tool's server unchanged except that the pack and ground-truth folders are read fresh from
:mod:`city2stl.registration.align_paths`, so tests and scratch servers can point them elsewhere.

Matrices are 2x3 affines STL px -> OSM px (the pipeline convention). No Google call is made:
the re-fetch uses Overpass (OSM) and ESRI World Imagery.
"""
from __future__ import annotations

import base64
import json
import logging
import math
import os
import re

import numpy as np
from numpy2stl.raster import building_edges
from numpy2stl.registration.align.metrics import tolerant_iou
from numpy2stl.registration.align.transform import apply_transform

from city2stl.registration.align_paths import data_dir, ground_truth_dir
from geo2stl.geo import M_PER_DEG_LAT, M_PER_DEG_LON_EQ, bbox_size_m

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# raster helpers
# --------------------------------------------------------------------------

def png_data_uri(img: np.ndarray) -> str:
    import cv2
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("PNG encode failed")
    return "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def norm_u8(hm: np.ndarray) -> np.ndarray:
    a = np.nan_to_num(np.asarray(hm, dtype=np.float64), nan=0.0)
    a = np.clip(a, 0, None)
    hi = np.percentile(a[a > 0], 99) if np.any(a > 0) else 1.0
    if hi <= 0:
        hi = 1.0
    return np.clip(a / hi * 255.0, 0, 255).astype(np.uint8)


_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _slug_dir(slug, base):
    """`base / slug`, after checking the request's slug is a plain name and the path stays inside `base`
    (ValueError otherwise: a slug goes into file paths, so no separators, dots or drive letters)."""
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise ValueError(f"bad city slug: {slug!r}")
    p = (base / slug).resolve()
    if base.resolve() not in p.parents:
        raise ValueError(f"bad city slug: {slug!r}")
    return p


def load_gray(slug: str, name: str) -> np.ndarray:
    """Load a per-city raster as float64, NaNs INTACT.

    Prefers the raw .npy heightmap (real metres) the exporter writes; falls
    back to the display PNG, which is percentile-normalized to 0..255.

    The NaNs matter: building_mask(source='osm') is literally
    ~np.isnan(heightmap), so NaN is the "no building here" sentinel. Filling
    it with 0.0 makes every OSM cell a building, the mask becomes a solid
    frame, and the edge signal disappears entirely -- which silently reduces
    every registration score to zero. Never fill before segmentation; the
    signal api_refine hands to OpenCV is the binary building_edges output,
    which carries no NaN, so no filling is needed downstream either.
    """
    npy = _slug_dir(slug, data_dir()) / f"{name}.npy"
    if npy.exists():
        return np.load(npy).astype(np.float64)
    import cv2
    png = _slug_dir(slug, data_dir()) / f"{name}.png"
    if not png.exists():
        raise FileNotFoundError(f"missing raster: {png}")
    img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise RuntimeError(f"could not decode {png}")
    return img.astype(np.float64)


def load_meta(slug: str) -> dict:
    p = _slug_dir(slug, data_dir()) / "meta.json"
    if not p.exists():
        raise FileNotFoundError(f"unknown city slug: {slug}")
    return json.loads(p.read_text())


# --------------------------------------------------------------------------
# geometry
# --------------------------------------------------------------------------

def _apply(M, x, y):
    return (M[0][0] * x + M[0][1] * y + M[0][2],
            M[1][0] * x + M[1][1] * y + M[1][2])


def stl_footprint_bbox(matrix, bbox_nsew, stl_shape, osm_shape):
    """Geographic bbox covered by the STL frame under the user's alignment.

    `matrix` is the tool's exported 2x3 affine mapping STL pixels -> OSM pixels
    (the pipeline convention). The four STL frame corners are pushed through it,
    the resulting OSM pixel coordinates are converted to lat/lon with the OSM
    raster's own bbox, and the axis-aligned hull is returned.
    """
    N, S, E, W = (float(v) for v in bbox_nsew)
    oh, ow = int(osm_shape[0]), int(osm_shape[1])
    sh, sw = int(stl_shape[0]), int(stl_shape[1])

    lats, lons = [], []
    for cx, cy in ((0, 0), (sw, 0), (sw, sh), (0, sh)):
        px, py = _apply(matrix, cx, cy)
        lons.append(W + (px / ow) * (E - W))
        lats.append(N - (py / oh) * (N - S))
    return max(lats), min(lats), max(lons), min(lons)


def square_bbox(north, south, east, west, margin, center=None):
    """Expand a bbox to a square in metres, scaled by `margin`, about its centre.

    `center` optionally overrides that centre with an explicit (lat, lon). The
    side length is still taken from the input bbox, so the window keeps the size
    the caller asked for and only moves. That is what makes it possible to jump
    to a completely different part of the city, which a footprint-derived centre
    can never do.
    """
    if center is not None:
        lat_c, lon_c = float(center[0]), float(center[1])
    else:
        lat_c = (north + south) / 2.0
        lon_c = (east + west) / 2.0
    coslat = max(math.cos(math.radians(lat_c)), 1e-6)
    h_m = abs(north - south) * M_PER_DEG_LAT
    w_m = abs(east - west) * M_PER_DEG_LON_EQ * coslat
    side_m = max(h_m, w_m) * float(margin)
    d_lat = (side_m / 2.0) / M_PER_DEG_LAT
    d_lon = (side_m / 2.0) / (M_PER_DEG_LON_EQ * coslat)
    return (lat_c + d_lat, lat_c - d_lat, lon_c + d_lon, lon_c - d_lon), side_m


def cell_size_m(north, south, east, west, resolution):
    dx, dy = bbox_size_m({"north": north, "south": south, "east": east, "west": west})
    return ((dx + dy) / 2.0) / float(resolution)


# --------------------------------------------------------------------------
# endpoint implementations
# --------------------------------------------------------------------------

def api_save(body: dict) -> dict:
    slug = str(body["slug"])
    payload = body.get("payload") or body
    ground_truth_dir().mkdir(parents=True, exist_ok=True)
    out = _slug_dir(slug, ground_truth_dir()).with_name(f"{slug}.json")
    tmp = out.with_name(f"{slug}.json.tmp{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2))
    os.replace(tmp, out)
    return {"ok": True, "path": str(out), "bytes": out.stat().st_size}


def api_load(body: dict) -> dict:
    """Read back a previously saved alignment, if one exists.

    Saving alone was not enough: the page rebuilt its state from the pipeline
    guess every time a city was selected, so hand-made alignments looked like
    they had never been written. This is the missing half of that round trip.
    A city that has never been saved is not an error -- it reports found=False
    and the caller falls back to the guess.
    """
    slug = str(body["slug"])
    path = _slug_dir(slug, ground_truth_dir()).with_name(f"{slug}.json")
    if not path.is_file():
        return {"ok": True, "found": False, "path": str(path)}
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        return {"ok": True, "found": False, "path": str(path), "error": f"unreadable: {exc}"}
    return {"ok": True, "found": True, "path": str(path), "payload": payload}


# Coarse-to-fine blur ladder. The blur width sets the capture range: a wide
# blur pulls a seed that is tens of pixels off, a narrow one sharpens a seed
# that is already close but diverges from far away. Each rung is seeded with
# the best transform found so far.
_BLUR_LADDER = ((31, 10.0), (15, 5.0), (5, 1.5))

# Guardrails. Refine is "snap what the user already lined up", so a result that
# wanders further than this is a divergence wearing a good correlation score,
# not a fine-tune.
_MAX_DRIFT_PX = 60.0
_MAX_SCALE_RATIO = 1.20
_MAX_ROT_DEG = 20.0

# A refine that moves the user's alignment must earn it. Segmentation and the
# tolerant IoU both jitter at the third decimal, so a 0.0655 -> 0.0658 "win" is
# noise; keeping it would silently nudge a hand-placed alignment for nothing.
_MIN_IOU_GAIN_ABS = 0.002
_MIN_IOU_GAIN_REL = 0.02


def invert_affine(M) -> np.ndarray:
    """Inverse of a 2x3 affine (cv2 convention), as float64. The one copy: the align tool's
    `eval_registration` imports it (its own `invert_affine` was the same vstack/inv/top-2x3)."""
    return np.linalg.inv(np.vstack([np.asarray(M, dtype=np.float64), [0, 0, 1.0]]))[:2, :3]


_invert2x3 = invert_affine      # the name the ECC helpers and tests use


def _ecc_once(t_img, s_img, seed_fwd, iters: int = 500):
    """One findTransformECC call in the pipeline's source->target convention.

    OpenCV's warpMatrix maps templateImage pixels to inputImage pixels. We pass
    templateImage=OSM target and inputImage=STL source, so the matrix ECC wants
    is target->source -- the inverse of the caller's matrix. Invert going in and
    coming back out. Getting this backwards is what made every previous refine
    diverge instantly.
    """
    import cv2
    warp = _invert2x3(seed_fwd).astype(np.float32).copy()
    cc, out = cv2.findTransformECC(
        templateImage=t_img, inputImage=s_img, warpMatrix=warp,
        # MOTION_EUCLIDEAN cannot express scale, and these seeds routinely carry
        # a scale far from 1.0, so it always diverges. Affine or nothing.
        motionType=cv2.MOTION_AFFINE,
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, iters, 1e-7),
        inputMask=None, gaussFiltSize=5,
    )
    return float(cc), _invert2x3(np.asarray(out, dtype=np.float64))


def api_refine(body: dict) -> dict:
    """Coarse-to-fine ECC refine seeded with the user's manual alignment.

    The input matrix is STL px -> OSM px (the pipeline convention). The refine
    runs the blur ladder, each rung seeded from the best result so far, and only
    keeps a rung whose tolerant edge-IoU actually beats the seed and which stays
    inside the drift guardrails. If nothing beats the seed the seed is returned
    unchanged and `improved` is false -- an honest "I could not do better" is
    more useful than a confident no-op.
    """
    import cv2

    slug = str(body["slug"])
    init = np.asarray(body["matrix"], dtype=np.float64)
    if init.shape != (2, 3):
        raise ValueError(f"matrix must be 2x3, got {init.shape}")

    source = load_gray(slug, "stl_heightmap")
    target = load_gray(slug, "osm_buildings")

    # allow_forced_split=False everywhere: letting segmentation change the mask
    # structure mid-search makes the score non-comparable between rungs.
    t_edge = building_edges(target, source="osm", allow_forced_split=False)
    s_edge = building_edges(source, source="stl", allow_forced_split=False)

    def score(M) -> float:
        aligned = apply_transform(source, M, output_shape=target.shape)
        a_edge = building_edges(aligned, source="stl", allow_forced_split=False)
        return float(tolerant_iou(a_edge, t_edge, tol_px=2))

    init_scale = math.hypot(init[0, 0], init[1, 0])
    init_rot = math.degrees(math.atan2(init[1, 0], init[0, 0]))

    def within_guardrails(M) -> str | None:
        drift = math.hypot(M[0, 2] - init[0, 2], M[1, 2] - init[1, 2])
        if drift > _MAX_DRIFT_PX:
            return f"drifted {drift:.0f}px"
        sc = math.hypot(M[0, 0], M[1, 0])
        if init_scale > 0 and not (1.0 / _MAX_SCALE_RATIO <= sc / init_scale <= _MAX_SCALE_RATIO):
            return f"scale {sc:.3f} vs seed {init_scale:.3f}"
        d_rot = abs((math.degrees(math.atan2(M[1, 0], M[0, 0])) - init_rot + 180.0) % 360.0 - 180.0)
        if d_rot > _MAX_ROT_DEG:
            return f"rotated {d_rot:.0f}deg"
        return None

    seed_iou = score(init)
    best_M, best_iou, best_cc = init, seed_iou, float("nan")
    seed_for_next = init
    trace = []

    for k, sigma in _BLUR_LADDER:
        t_img = cv2.GaussianBlur(t_edge.astype(np.float32), (k, k), sigma)
        s_img = cv2.GaussianBlur(s_edge.astype(np.float32), (k, k), sigma)
        try:
            cc, M = _ecc_once(t_img, s_img, seed_for_next)
        except cv2.error as exc:
            msg = str(exc).split("error: ")[-1].split(" in function")[0]
            trace.append(f"blur{k}: failed ({msg[:60]})")
            continue
        bad = within_guardrails(M)
        if bad is not None:
            trace.append(f"blur{k}: rejected, {bad}")
            continue
        iou = score(M)
        if iou > best_iou:
            trace.append(f"blur{k}: IoU {best_iou:.4f} -> {iou:.4f} (kept)")
            best_M, best_iou, best_cc = M, iou, cc
            seed_for_next = M
        else:
            trace.append(f"blur{k}: IoU {iou:.4f} <= {best_iou:.4f} (dropped)")

    # Intermediate rungs may be kept on any gain (they only seed the next rung),
    # but the answer handed back to the user has to clear the noise floor.
    min_gain = max(_MIN_IOU_GAIN_ABS, _MIN_IOU_GAIN_REL * seed_iou)
    improved = best_iou > seed_iou + min_gain
    if not improved and best_iou > seed_iou:
        trace.append(f"best gain {best_iou - seed_iou:.4f} < {min_gain:.4f} floor, keeping seed")
    if not improved:
        best_M, best_iou, best_cc = init, seed_iou, float("nan")

    M = np.asarray(best_M, dtype=np.float64)
    rot = float(math.degrees(math.atan2(M[1, 0], M[0, 0])))
    return {
        "ok": True,
        "matrix": M.tolist(),
        "scale": float(math.hypot(M[0, 0], M[1, 0])),
        "rot_deg": rot,
        "tx": float(M[0, 2]),
        "ty": float(M[1, 2]),
        "confidence": float(best_cc),
        "converged": bool(improved),
        "improved": bool(improved),
        "iou_before": float(seed_iou),
        "iou_after": float(best_iou),
        "signal": "building_edges",
        "motion": "affine",
        "delta_rot_deg": rot - init_rot,
        "delta_translation_px": float(math.hypot(M[0, 2] - init[0, 2], M[1, 2] - init[1, 2])),
        "trace": trace,
    }


def api_refetch(body: dict) -> dict:
    """Re-fetch OSM + satellite for the window the user's alignment implies.

    Fixes the wrong-region failure: the pipeline sizes the OSM window from the
    mesh Z range and centres it on the administrative centroid, so for most
    cities the correct match is not inside the fetched raster at all.

    After the refetch the new raster is a square `margin` times the STL
    footprint, centred on it, so the correct alignment is "OSM centred on the
    STL frame at scale = fit_scale" -- which is what the client resets to.
    """
    from city2stl.osm_raster import (  # lazy: patched city2stl.osm_raster.get_osm_building_heightmap
        get_osm_building_heightmap,
        get_osm_semantic_masks,
    )

    slug = str(body["slug"])
    meta = load_meta(slug)
    matrix = body["matrix"]
    bbox_in = body.get("bbox_nsew") or meta["osm_bbox_nsew"]
    stl_shape = body.get("stl_shape") or meta["stl_shape"]
    osm_shape = body.get("osm_shape") or meta["osm_shape"]
    margin = float(body.get("margin", 1.5))
    resolution = int(body.get("resolution", meta.get("resolution", 512)))

    center = body.get("center")
    if center is not None:
        center = (float(center[0]), float(center[1]))

    hull = stl_footprint_bbox(matrix, bbox_in, stl_shape, osm_shape)
    (N, S, E, W), side_m = square_bbox(*hull, margin=margin, center=center)

    osm = get_osm_building_heightmap((N, S, E, W), resolution=resolution)
    osm_hm = np.nan_to_num(np.asarray(osm["heightmap"], dtype=np.float64), nan=0.0)
    osm_u8 = norm_u8(osm_hm)

    unavailable: list[str] = []   # layers whose image below is a blank stand-in, not data
    try:
        sem = get_osm_semantic_masks((N, S, E, W), resolution=resolution)
        water = (np.asarray(sem["water"], dtype=bool) * 255).astype(np.uint8)
    except Exception as exc:  # semantic masks are optional  # noqa: BLE001 reason: semantic masks are optional; a blank mask is used and named in `unavailable`
        logger.warning("refetch: water mask failed: %s", exc)
        unavailable.append("osm_water")
        water = np.zeros_like(osm_u8)

    try:
        sat = fetch_sat((N, S, E, W), osm_u8.shape[:2])
    except Exception as exc:  # noqa: BLE001 reason: the satellite image is optional here; a blank image is used and named in `unavailable`
        logger.warning("refetch: satellite failed: %s", exc)
        unavailable.append("sat")
        sat = np.zeros((*osm_u8.shape[:2], 3), dtype=np.uint8)

    # OSM px -> STL px scale that makes the new raster line up with the STL frame
    fit_scale = margin * max(int(stl_shape[0]), int(stl_shape[1])) / float(resolution)

    return {
        "ok": True,
        "bbox_nsew": [N, S, E, W],
        "center": [(N + S) / 2.0, (E + W) / 2.0],
        "cell_size_m": cell_size_m(N, S, E, W, resolution),
        "side_m": side_m,
        "resolution": resolution,
        "margin": margin,
        "fit_scale": fit_scale,
        "osm_shape": list(osm_u8.shape[:2]),
        "buildings_px": int(np.count_nonzero(osm_hm > 0)),
        "unavailable": unavailable,
        "images": {
            "osm_buildings": png_data_uri(osm_u8),
            "osm_water": png_data_uri(water),
            "sat": png_data_uri(sat),
        },
    }


def fetch_sat(bbox_nsew, shape_hw):
    """ESRI World Imagery resampled onto the OSM pixel grid.

    fetch_satellite_tiles hands back a normal image with row 0 = north, while
    the OSM and STL rasters are row 0 = south (mesh_to_heightmap's convention).
    The trailing vertical flip is what puts them in the same frame; see
    export_align_data.fetch_sat, which must stay in step with this.
    """
    import cv2

    from geo2stl.sat2stl import (  # lazy: patched geo2stl.sat2stl.fetch_satellite_tiles
        fetch_satellite_tiles,
    )

    north, south, east, west = (float(v) for v in bbox_nsew)
    b64 = fetch_satellite_tiles(north, south, east, west, dim=max(shape_hw))
    raw = np.frombuffer(base64.b64decode(b64), dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("satellite JPEG decode failed")
    h, w = shape_hw
    img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(img[::-1])


def api_score(body: dict) -> dict:
    """Overlap (tolerant edge IoU) and mean edge gap for a placement of one pack.

    ``matrix`` is STL px -> OSM px. The gap is the mean distance in metres from each plate
    building-edge pixel to the nearest OSM building-edge pixel, so it reads as "how far off is
    the plate's outline from the map's".
    """
    import cv2

    slug = str(body["slug"])
    M = np.asarray(body["matrix"], dtype=np.float64)
    if M.shape != (2, 3):
        raise ValueError(f"matrix must be 2x3, got {M.shape}")
    source = load_gray(slug, "stl_heightmap")
    target = load_gray(slug, "osm_buildings")
    t_edge = building_edges(target, source="osm", allow_forced_split=False)
    aligned = apply_transform(source, M, output_shape=target.shape)
    a_edge = building_edges(aligned, source="stl", allow_forced_split=False)
    iou = float(tolerant_iou(a_edge, t_edge, tol_px=2))
    cell = float(load_meta(slug).get("cell_size_m") or 1.0)
    gap = None
    a_mask = np.asarray(a_edge, dtype=bool)
    t_mask = np.asarray(t_edge, dtype=bool)
    if a_mask.any() and t_mask.any():
        dist = cv2.distanceTransform((~t_mask).astype(np.uint8), cv2.DIST_L2, 3)
        gap = float(dist[a_mask].mean() * cell)
    return {"ok": True, "iou": iou, "edge_gap_m": gap, "cell_size_m": cell}
