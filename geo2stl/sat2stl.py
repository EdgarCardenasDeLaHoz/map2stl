"""
geo2stl/sat2stl.py — Satellite and water-mask imagery fetching.

Contains:
  - fetch_water_mask        — binary water mask from ESA/JRC + SRTM bathymetry
  - fetch_water_mask_images — raw image fetch (ESA, JRC, elevation); call via run_in_executor
  - fetch_sat_overlay       — Google Earth Engine satellite overlay
  - fetch_satellite_tiles   — ESRI World Imagery bbox JPEG (tiles via geo2stl.imagery)
  - initialize_earth_engine / fetch_bbox_image / get_aquatic_regions
                            — Earth Engine session and cached bbox image fetches

All functions are pure computation with no HTTP framework dependencies and
can be called from route handlers via asyncio.run_in_executor.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import time

import numpy as np

from geo2stl import cache as _geo_cache
from geo2stl import net
from geo2stl import settings as _settings
from geo2stl.geo import M_PER_DEG_LAT, bbox_size_m
from geo2stl.geo import m_per_deg_lon as _m_per_deg_lon
from geo2stl.perf import perf_step
from geo2stl.worldcover import fetch_worldcover

try:
    import joblib
except ImportError:
    joblib = None

logger = logging.getLogger(__name__)


def _mercator_to_plate_carree(img, north: float, south: float):
    """Resample a Web Mercator image to Plate Carree (equirectangular).

    In Web Mercator, pixel rows are spaced uniformly in Mercator-y, not in
    geographic latitude.  This function builds a row-mapping from uniform
    latitude spacing (Plate Carree) back to Mercator-y pixel positions and
    resamples using bilinear interpolation.

    Parameters
    ----------
    img : PIL.Image
        Cropped Mercator image covering *north* to *south*.
    north, south : float
        Geographic latitude bounds (degrees) of the image.

    Returns
    -------
    PIL.Image
        Same width, same height, resampled to uniform latitude spacing.
    """
    from PIL import Image
    cw, ch = img.size
    if ch < 2 or cw < 1:
        return img

    # Mercator-y for the bbox edges (used to normalise)
    def _lat_to_merc_y(lat):
        lat_r = math.radians(max(-85.05, min(85.05, lat)))
        return math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r))

    merc_north = _lat_to_merc_y(north)
    merc_south = _lat_to_merc_y(south)
    merc_span = merc_north - merc_south
    if abs(merc_span) < 1e-12:
        return img

    img_arr = np.array(img)  # (ch, cw, 3) uint8

    # For each output row (uniform lat), find the fractional source row (Mercator)
    out_lats = np.linspace(north, south, ch)  # row 0 = north
    merc_ys = np.array([_lat_to_merc_y(lat) for lat in out_lats])
    # Normalise to [0, ch-1] pixel range: merc_north -> row 0, merc_south -> row ch-1
    src_rows = (merc_north - merc_ys) / merc_span * (ch - 1)
    src_rows = np.clip(src_rows, 0, ch - 1)

    # Bilinear interpolation along the y-axis
    row_floor = np.floor(src_rows).astype(int)
    row_ceil = np.minimum(row_floor + 1, ch - 1)
    frac = (src_rows - row_floor).reshape(-1, 1)  # broadcast over width (and channels)
    if img_arr.ndim == 3:
        frac = frac[:, :, np.newaxis]

    result = (img_arr[row_floor] * (1.0 - frac) + img_arr[row_ceil] * frac)
    result = np.clip(result, 0, 255).astype(np.uint8)

    return Image.fromarray(result)


def fetch_satellite_tiles(north: float, south: float, east: float, west: float, dim: int = 600,
                          *, degree_grid: bool = False) -> str:
    """
    Stitch ESRI World Imagery tiles into a bbox-cropped JPEG and return it as base64.

    The zoom comes from ``geo2stl.imagery.choose_zoom(dim=...)``: the target
    ground resolution is the bbox diagonal over ``dim`` pixels, so a small region
    gets zoom 14-18 and a 1000 km region zoom 8-12, and at most 64 tiles per side
    are fetched. The Mercator crop is resampled to plate carrée (uniform latitude
    rows, row 0 = north) and resized so its longer side is ``dim``.

    The image keeps the ground's shape (square pixels in metres), unless
    ``degree_grid``: then it is sized like the DEM before projection (width : height =
    longitude span : latitude span, square pixels in degrees), the grid every other
    layer arrives on. The app's satellite endpoint asks for that, since it projects
    the image afterwards; projecting the ground-shaped image applied the cosine factor
    twice (Banff 600 x 235 vs the terrain's 600 x 376).

    Returns a base64-encoded JPEG string; raises RuntimeError if every tile fails.
    """
    import base64
    from io import BytesIO

    from PIL import Image

    from geo2stl.imagery import (  # lazy: patched geo2stl.imagery.fetch_rgb
        default_tile_cache_dir,
        fetch_rgb,
    )

    rgb, _meta = fetch_rgb({"north": north, "south": south, "east": east, "west": west},
                           dim=dim, timeout=8, cache_dir=default_tile_cache_dir())

    # De-project from Web Mercator to Plate Carree (equirectangular)
    # The cropped image has non-uniform latitude spacing per pixel row
    # (Mercator stretches high latitudes). Resample to uniform geographic
    # latitude spacing so that downstream map projections work correctly.
    crop = _mercator_to_plate_carree(Image.fromarray(rgb), north, south)

    cw, ch = crop.size
    if degree_grid:
        cw, ch = east - west, north - south
    if cw >= ch:
        out_w, out_h = dim, max(1, round(dim * ch / cw))
    else:
        out_w, out_h = max(1, round(dim * cw / ch)), dim
    crop = crop.resize((out_w, out_h), Image.BILINEAR)

    buf = BytesIO()
    crop.save(buf, format="JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode()


def fetch_water_mask_images(north, south, east, west, sat_scale, water_dataset):
    """Fetch ESA/JRC images and optional elevation for bathymetry. Call via run_in_executor.
    Returns (img, jrc_img_or_None, elevation_raw_or_None) at native sat_scale resolution.

    Raises the underlying exception (e.g. Earth Engine not authenticated)
    rather than swallowing it to a bare None — callers previously had no way
    to distinguish "EE isn't set up" from any other failure, so the route
    always reported a generic "Failed to fetch ESA land cover data" instead
    of the actionable auth message.
    """
    logger.info(f"fetch_water_mask_images: fetching ESA WorldCover layer "
                f"(bbox {abs(east-west):.1f}deg x {abs(north-south):.1f}deg, scale={sat_scale}m/px)")
    try:
        img = fetch_bbox_image(north, south, east, west,
                               scale=sat_scale, dataset="esa", use_cache=True)
    except Exception as e:
        logger.error(f"fetch_water_mask_images: ESA WorldCover layer failed "
                     f"(scale={sat_scale}m/px, bbox {abs(east-west):.1f}deg x {abs(north-south):.1f}deg): {e}")
        msg = str(e)
        if "authorize" in msg.lower() or "authenticate" in msg.lower():
            msg = ("Earth Engine is not authenticated on this server. Run "
                   "'earthengine authenticate' (see the \U0001f511 Keys panel) "
                   "to enable water mask / ESA land cover.")
        raise RuntimeError(msg) from e
    jrc_img = None
    if water_dataset == "jrc":
        logger.info(f"fetch_water_mask_images: fetching JRC Global Surface Water layer "
                    f"(scale={sat_scale}m/px)")
        try:
            jrc_img = fetch_bbox_image(north, south, east, west,
                                       scale=sat_scale, dataset="jrc", use_cache=True)
        except Exception as e:  # noqa: BLE001 reason: a failed JRC layer is logged and the result carries None for it (documented 'layer unavailable')
            logger.warning(
                f"fetch_water_mask_images: JRC layer failed (scale={sat_scale}m/px): {e}")
    elevation_raw = None
    try:
        from geo2stl.tiles import stitch_tiles_no_rasterio as _stitch  # lazy: optional geo2stl
        elevation_raw = _stitch((north, south, east, west))
    except Exception:  # noqa: BLE001 reason: optional elevation; the result carries None for it
        pass
    if img is not None and img.ndim == 3:
        img = img[:, :, 0]
    return img, jrc_img, elevation_raw


def esa_water(esa: np.ndarray) -> np.ndarray:
    """Open water in an ESA WorldCover class grid: class 80 plus class 0, its no-data.

    WorldCover maps land only, so its class-80 water covers just the coastal strip
    of the tiles that touch land; the open sea lies outside every tile and comes
    back as 0. Class 80 alone left a 20-40 px blue band along every coast with
    hollow seas (Europa, 2026-10-14). Same rule as
    :func:`geo2stl.hydrology.water_surface_mask` and :func:`geo2stl.dem.water_fraction_for_dem`.
    """
    esa = np.asarray(esa)
    return (esa == 80) | (esa == 0)


def fetch_water_mask(
    north: float, south: float, east: float, west: float,
    sat_scale: int, dataset: str
) -> tuple:
    """Fetch and build a binary water mask for a bounding box.

    Auto-scales *sat_scale* upward to satisfy both Earth Engine limits:
      - 50 MB request size limit (~2 bytes/px GeoTIFF -> ~25M pixel budget)
      - 32768px max grid dimension on either axis

    Returns:
        (water_mask, esa_img, sat_scale_used)
        - water_mask:   float32 (H x W), 0 = land, 1 = water
        - esa_img:      uint8 (H x W) ESA WorldCover class values
        - sat_scale_used: int, the (possibly auto-scaled) sat_scale actually used
    """
    import cv2 as _cv2

    bbox_w = abs(east - west)
    bbox_h = abs(north - south)
    mid_lat = (north + south) / 2.0
    m_per_deg_lon = _m_per_deg_lon(mid_lat)
    m_per_deg_lat = M_PER_DEG_LAT

    bbox_w_m = bbox_w * m_per_deg_lon
    bbox_h_m = bbox_h * m_per_deg_lat

    # Constraint 1: 50 MB request size -- GeoTIFF is ~2 bytes/px for uint8.
    # Keep pixel count <= 25M to stay within the 50 331 648-byte EE limit.
    _MAX_ESA_PX = 50_331_648 // 2
    est_px = (bbox_w_m / sat_scale) * (bbox_h_m / sat_scale)
    if est_px > _MAX_ESA_PX:
        sat_scale = max(sat_scale, int(
            math.ceil(math.sqrt(bbox_w_m * bbox_h_m / _MAX_ESA_PX))))
        logger.info(f"fetch_water_mask (ESA/water layer): pixel limit clamp -> sat_scale={sat_scale} "
                    f"(bbox {bbox_w:.1f}deg x {bbox_h:.1f}deg, est {est_px/1e6:.1f}M px)")

    # Constraint 2: 32768px max grid dimension on either axis.
    max_dim_px = 32768
    min_scale_w = math.ceil(bbox_w_m / max_dim_px)
    min_scale_h = math.ceil(bbox_h_m / max_dim_px)
    min_safe_dim = max(int(min_scale_w), int(min_scale_h), 1)
    if sat_scale < min_safe_dim:
        logger.info(f"fetch_water_mask (ESA/water layer): dimension limit clamp -> sat_scale={min_safe_dim} "
                    f"(was {sat_scale}, bbox {bbox_w:.1f}deg x {bbox_h:.1f}deg)")
        sat_scale = min_safe_dim

    img, jrc_img, elevation_raw = fetch_water_mask_images(
        north, south, east, west, sat_scale, dataset)

    if img is None:
        raise RuntimeError("Failed to fetch ESA land cover data")

    h, w = img.shape

    # Build water mask from selected dataset
    if dataset == "jrc" and jrc_img is not None:
        if jrc_img.ndim == 3:
            jrc_img = jrc_img[:, :, 0]
        if jrc_img.shape != (h, w):
            jrc_img = _cv2.resize(jrc_img.astype(np.float32), (w, h),
                                  interpolation=_cv2.INTER_LINEAR)
        water_mask = (jrc_img > 50).astype(np.float32)
    else:
        water_mask = esa_water(img).astype(np.float32)

    # SRTM bathymetry augmentation -- only for larger regions (> 30 km diagonal)
    # to avoid misclassifying low-lying coastal land at city scale.
    bbox_diag_km = math.sqrt(
        (bbox_h * m_per_deg_lat) ** 2 + (bbox_w * m_per_deg_lon) ** 2
    ) / 1000.0
    if elevation_raw is not None and elevation_raw.size > 0 and bbox_diag_km > 30:
        elev_r = _cv2.resize(elevation_raw.astype(np.float32), (w, h),
                             interpolation=_cv2.INTER_LINEAR)
        water_mask = np.maximum(water_mask, (elev_r < -2).astype(np.float32))

    return water_mask, img, sat_scale


def fetch_sat_overlay(north, south, east, west, dataset, width_px, height_px, dim):
    """Fetch + resize satellite overlay. Returns (values, w, h) or None.

    ``values`` is the resized grid as a 2-D numpy array (it was a flat list).
    """
    import cv2 as _cv2
    import numpy as _np

    target_dim = max(width_px, dim or width_px)
    sat_scale = max(30, calculate_scale_for_dimensions(north, south, east, west, target_dim))
    logger.info(f"fetch_sat_overlay ({dataset}): scale={sat_scale}m/px "
                f"(bbox {abs(east-west):.1f}deg x {abs(north-south):.1f}deg, target_dim={target_dim})")
    sat = fetch_bbox_image(north, south, east, west,
                           scale=sat_scale, dataset=dataset)
    if sat is None:
        return None
    sat_arr = _np.array(sat)
    if sat_arr.size == 0:
        return None
    sat_tw = max(width_px, dim or width_px)
    sat_th = max(height_px, dim or height_px)
    sat_arr = _cv2.resize(sat_arr, (sat_tw, sat_th),
                          interpolation=_cv2.INTER_LINEAR)
    return (sat_arr, sat_arr.shape[1], sat_arr.shape[0])


# ---------------------------------------------------------------------------
# Earth Engine-backed raster helpers (migrated from sat2stl.py)
# ---------------------------------------------------------------------------

# Under the shared cache root so $MAP2STL_CACHE moves it with everything else.
CACHE_DIR = _geo_cache.CACHE_ROOT / "ee"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

map_labels = [
    [10, 5],
    [20, 0],
    [30, 0],
    [40, 0],
    [50, 10],
    [60, 0],
    [70, 0],
    [80, -10],
    [90, -5],
]


_EE_FRESH_SESSION_S = 60   # a session initialised this recently is not retried on refusal
_EE_STATUS_TTL_S = 600  # a failed initialise is not retried for 10 minutes
_ee_status_cache: dict = {"ok": None, "error": None, "checked_at": 0.0}
_ee_init_lock = threading.Lock()   # concurrent callers share one initialise attempt

_EE_NO_CREDENTIALS_MSG = ("Earth Engine is not authenticated on this server. Run "
                          "'earthengine authenticate' (see the Keys panel).")


def earth_engine_credentials_present() -> bool:
    """Cheap, offline check that some Earth Engine credential source exists.

    ee.Initialize() with no credentials does not fail at once: it probes further
    sources (Google metadata server, application default credentials), which took
    about 22 s on a machine that was never authenticated (2026-12-23), once per
    region open. The sources checked: the ``earthengine authenticate`` token file,
    the ``EARTHENGINE_TOKEN`` and ``GOOGLE_APPLICATION_CREDENTIALS`` environment
    variables, and gcloud application default credentials. If the check itself
    errors, answer True and let ee.Initialize decide.
    """
    try:
        if os.environ.get("EARTHENGINE_TOKEN") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            return True
        try:
            from ee import oauth
            cred_path = oauth.get_credentials_path()
        except Exception:  # noqa: BLE001 reason: advisory check: fall back to the default credentials path
            cred_path = os.path.join(os.path.expanduser("~"), ".config", "earthengine", "credentials")
        if os.path.isfile(cred_path):
            return True
        appdata = os.environ.get("APPDATA")
        adc = [os.path.join(os.path.expanduser("~"), ".config", "gcloud",
                            "application_default_credentials.json")]
        if appdata:
            adc.append(os.path.join(appdata, "gcloud", "application_default_credentials.json"))
        return any(os.path.isfile(p) for p in adc)
    except Exception:  # noqa: BLE001 reason: advisory check: answer True and let ee.Initialize decide
        return True


def initialize_earth_engine():
    """Initialize Earth Engine lazily to avoid import-time hard dependency.

    ee.Initialize() does real network I/O even when it is about to fail (about
    22 s with no credentials, 2026-12-23). So: with no credential source on disk
    it fails at once without calling ee; a failure is remembered for
    _EE_STATUS_TTL_S (cleared by :func:`reset_earth_engine_status_cache` when the
    user authenticates); concurrent callers wait on one lock instead of each
    paying the attempt. A success is remembered for the process too:
    ee.Initialize() was measured at 6.7 s per call (2026-10-03).
    """
    def _remembered():
        if _ee_status_cache["ok"] is True:
            return True
        if (_ee_status_cache["ok"] is False
                and time.time() - _ee_status_cache["checked_at"] < _EE_STATUS_TTL_S):
            raise RuntimeError(_ee_status_cache["error"])
        return False

    if _remembered():
        return
    with _ee_init_lock:
        if _remembered():
            return
        if not earth_engine_credentials_present():
            _ee_status_cache.update(ok=False, error=_EE_NO_CREDENTIALS_MSG,
                                    checked_at=time.time())
            raise RuntimeError(_EE_NO_CREDENTIALS_MSG)
        net.check("https://earthengine.googleapis.com")  # offline switch: one check for every ee call
        try:
            import ee
            ee.Initialize()
            _ee_status_cache.update(ok=True, error=None, checked_at=time.time())
        except Exception as e:
            logger.error("Earth Engine initialization failed: %s", e)
            _ee_status_cache.update(ok=False, error=str(e), checked_at=time.time())
            raise


def reset_earth_engine_status_cache():
    """Clear the memoized EE status so the next call re-checks for real.

    Call this right after a fresh `ee.Authenticate()` completes (see
    app/server/routers/auth.py) — otherwise the negative result cached before
    authentication would keep reporting "not authenticated" for up to
    _EE_STATUS_TTL_S seconds even though credentials now exist.
    """
    _ee_status_cache.update(ok=None, error=None, checked_at=0.0)


def calculate_scale_for_dimensions(N, S, E, W, target_dim=500):
    """Calculate Earth Engine scale (m/px) for target output dimensions."""
    EE_MAX_PIXELS = 32768
    lat_center = (N + S) / 2
    lat_range = abs(N - S)
    lon_range = abs(E - W)

    height_meters = lat_range * M_PER_DEG_LAT
    width_meters = lon_range * _m_per_deg_lon(lat_center)

    max_meters = max(height_meters, width_meters)
    target_scale = max_meters / target_dim

    min_scale_for_height = height_meters / EE_MAX_PIXELS
    min_scale_for_width = width_meters / EE_MAX_PIXELS
    ee_limit_scale = max(min_scale_for_height, min_scale_for_width)

    scale = max(target_scale, ee_limit_scale)
    scale = max(10, min(10000, scale))
    return int(scale)


def _bbox_key(N, S, E, W) -> str:
    """Canonical text of a box: 14 and 14.0 (JSON vs query string) and float noise below
    1e-6 degree (0.1 m) give one key (still "14.0", so existing cache files keep their hash), so one box is one cache entry and one perf key."""
    return "_".join(str(round(float(v), 6) + 0.0) for v in (N, S, E, W))


def fetch_bbox_image(N, S, E, W, scale=None, dataset="copernicus", use_cache=True, target_dim=None):
    """Fetch Earth Engine raster for bbox and dataset."""
    if scale is None:
        if target_dim is not None:
            scale = calculate_scale_for_dimensions(N, S, E, W, target_dim)
        else:
            scale = calculate_scale_for_dimensions(N, S, E, W, 500)

    ee_max_bytes = 50_331_648
    bytes_per_px = 2
    ee_max_px = ee_max_bytes // bytes_per_px
    bbox_w_m, bbox_h_m = bbox_size_m({"north": N, "south": S, "east": E, "west": W})
    est_px = (bbox_w_m / scale) * (bbox_h_m / scale)

    if est_px > ee_max_px:
        min_scale = int(math.ceil(math.sqrt(bbox_w_m * bbox_h_m / ee_max_px)))
        logger.warning(
            "Requested scale=%s exceeds EE limit (~%.1fM px). Clamping to scale=%s.",
            scale,
            est_px / 1e6,
            min_scale,
        )
        scale = min_scale

    if _settings.current().test_mode:
        td = target_dim or 100
        if dataset in ("esa", "jrc"):
            return np.zeros((td, td), dtype=np.uint8)
        return np.zeros((td, td), dtype=np.int16)

    # floats, so 14 and 14.0 (JSON body vs query string) share one cache entry:
    # they were two keys and the same ESA image was fetched from Earth Engine twice.
    bbox_str = f"{_bbox_key(N, S, E, W)}_{scale}_{dataset}"
    cache_hash = hashlib.md5(bbox_str.encode()).hexdigest()
    cache_path = CACHE_DIR / f"{cache_hash}.jbl"
    meta_path = CACHE_DIR / f"{cache_hash}.meta"

    def cached():
        if not use_cache or joblib is None:
            return None
        if cache_path.exists() and meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
                if meta.get("scale", float("inf")) <= scale:
                    arr = joblib.load(cache_path)
                    if isinstance(arr, np.ndarray) and arr.size > 0:
                        return arr
            except Exception as e:  # noqa: BLE001 reason: a corrupt cache entry is logged and refetched
                logger.warning("EE cache read failed, refetching: %s", e)
        # A finer image of the same bbox and dataset serves this coarser request:
        # each Detail change on a large region used to re-download from EE.
        return _from_finer_cache(N, S, E, W, scale, dataset)

    arr = cached()
    if arr is not None:
        return arr
    # One download per image at a time: the water mask and the lakes layer asked
    # for the same ESA image together and both downloaded it (8.8 s + 8.5 s, perf
    # audit 2026-10-03). The second caller waits, then reads the disk cache.
    with _EE_GUARD:
        lock = _EE_LOCKS.setdefault(cache_hash, threading.Lock())
    with lock:
        arr = cached()
        if arr is not None:
            return arr
        if dataset == "esa":
            arr = _aws_worldcover(N, S, E, W, scale, use_cache, cache_path, meta_path)
            if arr is not None:
                return arr
        with perf_step("ee_download", key=bbox_str):
            return _ee_download(N, S, E, W, scale, dataset, use_cache, cache_path, meta_path)


_EE_GUARD = threading.Lock()
_EE_LOCKS: dict[str, threading.Lock] = {}   # one per image key; few distinct keys per session


def _aws_worldcover(N, S, E, W, scale, use_cache, cache_path, meta_path):
    """ESA WorldCover from the public AWS tiles (no sign-in), cached like an EE image.

    None on a network failure so the caller falls back to Earth Engine.
    """
    try:
        with perf_step("worldcover_aws", key=f"{_bbox_key(N, S, E, W)}_{scale}"):
            arr = fetch_worldcover(N, S, E, W, scale)
    except Exception as e:  # noqa: BLE001 reason: falls back to Earth Engine, logged
        logger.warning("WorldCover AWS read failed, falling back to Earth Engine: %s", e)
        return None
    if use_cache:
        _write_ee_cache(arr, N, S, E, W, scale, "esa", cache_path, meta_path)
    return arr


def _ee_download(N, S, E, W, scale, dataset, use_cache, cache_path, meta_path):
    """fetch_bbox_image after a disk-cache miss: download from Earth Engine and cache it."""
    from io import BytesIO

    from PIL import Image

    initialize_earth_engine()
    import ee

    crs = "EPSG:4326"
    region = ee.Geometry.Rectangle([W, S, E, N], proj=crs, geodesic=False)

    datasets = {
        "esa": ("ESA/WorldCover/v100/2020", "Map"),
        "jrc": ("JRC/GSW1_4/GlobalSurfaceWater", "occurrence"),
        "copernicus": ("COPERNICUS/DEM/GLO30", "DEM"),
        "nasadem": ("NASA/NASADEM_HGT/001", "elevation"),
        "usgs": ("USGS/3DEP/10m", "elevation"),
        "gebco": ("projects/sat-io/open-datasets/gebco/gebco_2023_grid", "elevation"),
    }
    if dataset not in datasets:
        raise ValueError(f"Dataset not recognized. Choose from: {list(datasets.keys())}")

    dataset_id, band = datasets[dataset]
    if dataset == "copernicus":
        img = ee.ImageCollection(dataset_id).mosaic().select(band)
    else:
        img = ee.Image(dataset_id).select(band)

    if dataset in ["esa", "jrc"]:
        image = img.toUint8().clip(region)
    else:
        image = img.toInt16().clip(region)

    thumb = {"scale": scale, "region": region, "format": "GEO_TIFF", "crs": crs}
    try:
        url = image.getThumbURL(thumb)
    except Exception as e:
        # A remembered-good session can still be refused ("Please authorize ...")
        # when its token refresh fails, while the Keys panel keeps reporting
        # "Authenticated" from the memoized success (2026-12-01, Breckenridge land
        # cover). Forget the session, initialise again and retry once.
        msg = str(e).lower()
        if "authoriz" not in msg and "authenticat" not in msg:
            raise
        if time.time() - _ee_status_cache["checked_at"] < _EE_FRESH_SESSION_S:
            # Initialised moments ago and still refused: a second attempt pays the
            # same token-refresh timeout again (the ~22 s on 2026-12-23) for nothing.
            _ee_status_cache.update(ok=False, error=str(e), checked_at=time.time())
            raise
        logger.warning("Earth Engine refused a remembered session; re-initialising: %s", e)
        reset_earth_engine_status_cache()
        ee.Reset()
        initialize_earth_engine()
        try:
            url = image.getThumbURL(thumb)
        except Exception as e2:
            # Still refused: make the Keys panel say so instead of "Authenticated".
            _ee_status_cache.update(ok=False, error=str(e2), checked_at=time.time())
            raise

    response = net.get(url, timeout=30)
    if response.status_code != 200:
        logger.error("Earth Engine request failed: status=%s", response.status_code)
        return None

    img_array = np.array(Image.open(BytesIO(response.content)))

    if use_cache:
        _write_ee_cache(img_array, N, S, E, W, scale, dataset, cache_path, meta_path)
    return img_array


def _write_ee_cache(img_array, N, S, E, W, scale, dataset, cache_path, meta_path) -> None:
    """Store one downloaded EE image and the metadata ``_from_finer_cache`` matches on."""
    if joblib is None:
        return
    try:
        joblib.dump(img_array, cache_path)
        meta = {
            "scale": scale,
            "bbox": {"N": N, "S": S, "E": E, "W": W},
            "dataset": dataset,
            "shape": list(img_array.shape),
            "timestamp": time.time(),
        }
        meta_path.write_text(json.dumps(meta))
    except Exception as e:  # noqa: BLE001 reason: best-effort cache write; a failed write only costs a refetch
        logger.warning("Failed to cache EE raster: %s", e)


#: Class-coded datasets: resampled by nearest neighbour so no invented class values.
_CATEGORICAL_DATASETS = frozenset({"esa"})


def _from_finer_cache(N, S, E, W, scale, dataset):
    """A cached image of this bbox and dataset at a finer scale, resampled to ``scale``,
    or None.

    The coarsest of the finer entries is used (least resampling). Continuous data
    (elevation, JRC occurrence) is area-averaged; ESA classes take the nearest pixel.
    The output shape follows the scale ratio, as EE would size a thumbnail at
    ``scale`` over the same region (to within a pixel at the edges).
    """
    bbox = tuple(float(v) for v in (N, S, E, W))
    best = None
    for meta_path in CACHE_DIR.glob("*.meta"):
        try:
            meta = json.loads(meta_path.read_text())
            b = meta.get("bbox") or {}
            src_scale = float(meta["scale"])
            if (meta.get("dataset") != dataset or src_scale >= scale
                    or tuple(float(b[k]) for k in ("N", "S", "E", "W")) != bbox):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        if best is None or src_scale > best[0]:
            best = (src_scale, meta_path.with_suffix(".jbl"))
    if best is None or not best[1].exists():
        return None
    src_scale, path = best
    try:
        src = joblib.load(path)
    except Exception as e:  # noqa: BLE001 reason: a corrupt finer-cache entry is logged and the image is refetched
        logger.warning("EE finer-cache read failed (%s): %s", path.name, e)
        return None
    if not isinstance(src, np.ndarray) or src.size == 0:
        return None
    out = _resample_to_scale(src, src_scale, scale, categorical=dataset in _CATEGORICAL_DATASETS)
    logger.info("EE %s at scale %s served from cached scale %s (%s -> %s)",
                dataset, scale, src_scale, src.shape[:2], out.shape[:2])
    return out


def _resample_to_scale(arr: np.ndarray, src_scale: float, scale: float,
                       *, categorical: bool) -> np.ndarray:
    """``arr`` (taken at ``src_scale`` m/px) as if taken at the coarser ``scale``."""
    import cv2

    ratio = src_scale / scale
    h = max(1, int(round(arr.shape[0] * ratio)))
    w = max(1, int(round(arr.shape[1] * ratio)))
    interp = cv2.INTER_NEAREST if categorical or arr.ndim == 3 else cv2.INTER_AREA
    out = cv2.resize(arr.astype(np.float32) if interp == cv2.INTER_AREA else arr,
                     (w, h), interpolation=interp)
    if out.ndim < arr.ndim:          # cv2 drops a trailing single channel
        out = out[..., None]
    if interp == cv2.INTER_AREA and np.issubdtype(arr.dtype, np.integer):
        out = np.rint(out)             # averaged classes/counts back to whole values
    return out.astype(arr.dtype)       # float data (elevation) keeps its fraction


def get_aquatic_regions(N, S, E, W, dataset="esa", scale=None, use_cache=True, target_dim=500):
    """Get aquatic regions from Earth Engine datasets."""
    img = fetch_bbox_image(N, S, E, W, scale=scale,
                           dataset=dataset, use_cache=use_cache, target_dim=target_dim)
    if img is None:
        return None

    if dataset == "esa":
        if img.ndim == 3:
            img[img[:, :, 1] == 0, 0] = 0
            img = img[:, :, 0]
        img = img.copy()
        img[img == 80] = 0

    return img


def map_label_elevation(img, im, size=500):
    """Map categorical labels to elevation offsets and blend with DEM."""
    from skimage import transform

    if img is None:
        return im * 0

    img_map = img * 0.0
    for x in map_labels:
        img_map[img == x[0]] = x[1]

    img_map2 = img_map * 1.0
    img_map2 = img_map2 + transform.resize(im, img_map2.shape, anti_aliasing=True)
    shape_out = img_map2.shape
    outsize = np.array(shape_out) / max(shape_out) * size
    img_map2 = transform.resize(img_map2, outsize, anti_aliasing=True)
    img_map2 = img_map2.round(0).clip(0.1)
    return img_map2
