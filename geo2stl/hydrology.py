"""geo2stl/hydrology.py — Hydrology data fetching and rasterization.

Provides Natural Earth rivers, lakes, and coastlines for multi-scale hydrology rendering,
and HydroRIVERS-based high-detail regional river rasterization.
Includes adaptive buffering to prevent thin-feature aliasing during downsampling.

Source choice (do not re-litigate — see docs/reference/layer-system.md "Hydrology Layer"):
HydroRIVERS is the default. It (1) buffers thin features to ≥1 pixel before rasterization
so tributaries survive downsampling, and (2) carries Strahler order so depression depth
scales with river size. Natural Earth has neither and is only a fallback for regions
HydroRIVERS does not cover or before the regional shapefile has been downloaded.
"""

from __future__ import annotations

import io
import json
import logging
import os
import threading
import zipfile
from pathlib import Path

import numpy as np
from numpy2stl.raster import burn_polygons

from geo2stl import cache as _gc
from geo2stl import net
from geo2stl.errors import UnavailableError
from geo2stl.geo import M_PER_DEG_LAT, M_PER_DEG_LON_EQ, WSEN
from geo2stl.perf import perf_step

logger = logging.getLogger(__name__)


class HydrologyLayerBase:
    """Base interface for hydrology providers."""

    name: str = "hydrology-provider"

    def fetch_and_rasterize(
        self,
        north,
        south,
        east,
        west,
        dim,
        scale_m,
        depression_m,
        min_order=3,
        order_exponent=1.5,
    ):
        raise NotImplementedError()


def fetch_natural_earth_rivers(scale_m: int = 10) -> dict | None:
    """
    Fetch Natural Earth rivers dataset as GeoJSON.

    Args:
        scale_m: 10, 50, or 110 (1:10M, 1:50M, 1:110M)

    Returns:
        Dict with 'type'='FeatureCollection' and 'features' list, or None if failed
    """
    try:
        import geopandas as gpd  # noqa: F401
    except ImportError:
        logger.warning(
            "geopandas not installed for hydrology fetch")
        return None

    url = f"https://naciscdn.org/naturalearth/{scale_m}m/physical/ne_{scale_m}m_rivers_lake_centerlines.zip"

    try:
        logger.info(f"Fetching Natural Earth {scale_m}m rivers from {url}")
        resp = net.get(url, timeout=30)
        resp.raise_for_status()

        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            shp_files = [f for f in z.namelist() if f.endswith('.shp')]
            if not shp_files:
                logger.warning("No .shp file in Natural Earth archive")
                return None

            import os
            import tempfile
            with tempfile.TemporaryDirectory() as tmpdir:
                z.extractall(tmpdir)
                shp_path = os.path.join(tmpdir, shp_files[0])
                gdf = gpd.read_file(shp_path)

                # Convert to GeoJSON
                geojson = json.loads(gdf.to_json())
                logger.info(
                    f"Fetched {len(gdf)} river features from Natural Earth")
                return geojson

    except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.error(f"Natural Earth rivers fetch failed: {e}")
        return None


def filter_rivers_by_bbox(geojson: dict, bbox: WSEN) -> dict:
    """
    Filter GeoJSON features to a bounding box.

    Args:
        geojson: GeoJSON FeatureCollection
        bbox: (west, south, east, north)

    Returns:
        Filtered GeoJSON FeatureCollection
    """
    west, south, east, north = bbox

    filtered_features = []
    for feature in geojson.get('features', []):
        coords = feature.get('geometry', {}).get('coordinates')
        if not coords:
            continue

        # Simple bounds check for LineString coordinates
        try:
            if feature['geometry']['type'] == 'LineString':
                lons = [c[0] for c in coords]
                lats = [c[1] for c in coords]
                if (max(lons) >= west and min(lons) <= east and
                        max(lats) >= south and min(lats) <= north):
                    filtered_features.append(feature)
            elif feature['geometry']['type'] == 'MultiLineString':
                for line_coords in coords:
                    lons = [c[0] for c in line_coords]
                    lats = [c[1] for c in line_coords]
                    if (max(lons) >= west and min(lons) <= east and
                            max(lats) >= south and min(lats) <= north):
                        filtered_features.append(feature)
                        break
        except (KeyError, TypeError):
            continue

    return {
        'type': 'FeatureCollection',
        'features': filtered_features
    }


def rasterize_rivers_with_buffering(
    geojson: dict,
    bbox: WSEN,
    dim: int,
    depression_m: float = -3.0,
) -> np.ndarray:
    """
    Rasterize river geometries with adaptive buffering to prevent aliasing.

    Args:
        geojson: GeoJSON FeatureCollection with LineString/MultiLineString features
        bbox: (west, south, east, north)
        dim: Output grid resolution (pixels per side)
        depression_m: Elevation depression for rivers (negative = downward)

    Returns:
        Float32 array of shape (dim, dim) with river elevation values
    """
    try:
        from shapely.geometry import shape
    except ImportError:
        logger.warning("shapely not installed for hydrology rasterization")
        return np.zeros((dim, dim), dtype=np.float32)

    west, south, east, north = bbox

    # Calculate pixel size in metres (approximate)
    pixel_size_lon_m = (east - west) * M_PER_DEG_LON_EQ / dim
    pixel_size_lat_m = (north - south) * M_PER_DEG_LAT / dim
    pixel_size_m = (pixel_size_lon_m + pixel_size_lat_m) / 2.0

    # Rivers must be at least 2 pixels wide to avoid aliasing
    min_buffer_m = pixel_size_m * 2

    logger.info(
        f"Rasterizing rivers: pixel size {pixel_size_m:.0f} m, min buffer {min_buffer_m:.0f} m")

    # Convert to degrees for buffering (approximate; best approach is UTM reprojection)
    min_buffer_deg = min_buffer_m / M_PER_DEG_LAT

    shapes = []
    for feature in geojson.get('features', []):
        try:
            geom = shape(feature['geometry'])

            if geom.geom_type in ('LineString', 'MultiLineString'):
                # Buffer to ensure minimum width
                shapes.append(geom.buffer(min_buffer_deg))
        except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
            logger.debug(f"Skipping river feature: {e}")
            continue

    if not shapes:
        logger.warning("No river features to rasterize")
        return np.zeros((dim, dim), dtype=np.float32)

    # Every river carries the same depression, so overlaps simply keep it ("set").
    try:
        river_grid = burn_polygons(shapes, (dim, dim), bounds=(west, south, east, north),
                                   values=depression_m, mode="set", dtype=np.float32)

        logger.info(
            f"Rasterized {len(shapes)} river features to {dim}x{dim} grid")
        return river_grid
    except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.error(f"Rasterization failed: {e}")
        return np.zeros((dim, dim), dtype=np.float32)


class NaturalEarthHydrologyLayer(HydrologyLayerBase):
    """Natural Earth provider for global medium/coarse river coverage."""

    name = "natural_earth"

    def fetch_and_rasterize(
        self,
        north,
        south,
        east,
        west,
        dim,
        scale_m,
        depression_m,
        min_order=3,
        order_exponent=1.5,
    ):
        geojson = fetch_natural_earth_rivers(scale_m=scale_m)
        if geojson is None:
            logger.warning("Natural Earth hydrology fetch failed")
            return None

        bbox_tuple = (west, south, east, north)
        geojson_filtered = filter_rivers_by_bbox(geojson, bbox_tuple)
        n_features = len(geojson_filtered.get("features", []))
        if n_features == 0:
            logger.info("No Natural Earth rivers found in region")
            return None

        river_grid = rasterize_rivers_with_buffering(
            geojson_filtered, bbox_tuple, dim, depression_m=depression_m
        )
        return {
            "river_grid": river_grid,
            "feature_count": n_features,
            "source": self.name,
        }


# ---------------------------------------------------------------------------
# HydroRIVERS support (merged from hydrorivers.py)
# ---------------------------------------------------------------------------

# Cache root resolved from this file's location — no server dependency.
# geo2stl/hydrology.py → geo2stl/ → map2stl/
_MAP2STL_ROOT = Path(__file__).parent.parent


def _collinear_point_reduction(coords: list, tolerance: float = 1e-4) -> list:
    """
    Remove collinear points from a coordinate list.

    A point is collinear if it lies on the line between its neighbors.
    This significantly reduces geometry complexity without losing visual detail.

    Parameters
    ----------
    coords : list of (x, y) tuples
        LineString coordinates
    tolerance : float
        Numerical tolerance for collinearity check (default 1e-4, ~11 m at equator)

    Returns
    -------
    list
        Simplified coordinates with collinear points removed
    """
    if len(coords) <= 2:
        return coords

    simplified = [coords[0]]

    for i in range(1, len(coords) - 1):
        p0 = coords[i - 1]
        p1 = coords[i]
        p2 = coords[i + 1]

        # Cross product to determine collinearity; ≈ 0 means collinear.
        cross = (p1[0] - p0[0]) * (p2[1] - p0[1]) - \
            (p1[1] - p0[1]) * (p2[0] - p0[0])

        if abs(cross) > tolerance:
            simplified.append(p1)

    simplified.append(coords[-1])
    return simplified


def _simplify_geometry(geom):
    """Simplify a Shapely geometry by removing collinear points.

    Parameters
    ----------
    geom : shapely.geometry
        LineString or MultiLineString

    Returns
    -------
    shapely.geometry
        Simplified geometry
    """
    try:
        from shapely.geometry import LineString, MultiLineString
    except ImportError:
        return geom

    if geom.geom_type == "LineString":
        simplified_coords = _collinear_point_reduction(list(geom.coords))
        return LineString(simplified_coords) if len(simplified_coords) >= 2 else geom

    elif geom.geom_type == "MultiLineString":
        simplified_lines = []
        for line in geom.geoms:
            simplified_coords = _collinear_point_reduction(list(line.coords))
            if len(simplified_coords) >= 2:
                simplified_lines.append(LineString(simplified_coords))
        return MultiLineString(simplified_lines) if simplified_lines else geom

    return geom


# ---------------------------------------------------------------------------
# HydroRIVERS regional download URLs (public S3, no auth required)
# Standard resolution shapefiles (~500 m); compressed sizes given for info.
# ---------------------------------------------------------------------------

_REGION_URLS: dict[str, str] = {
    "af": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_af_shp.zip",   # Africa
    "ar": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_ar_shp.zip",   # Arctic
    "as": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_as_shp.zip",   # Asia
    "au": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_au_shp.zip",   # Australia
    "eu": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_eu_shp.zip",   # Europe
    # North America
    "na": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_na_shp.zip",
    # South America
    "sa": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_sa_shp.zip",
    "si": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_si_shp.zip",   # Siberia
}

# Coarse region bounding boxes: (west, south, east, north)
# Note: HydroRIVERS regions overlap by design; pyogrio bbox parameter clips at read time.
_REGION_BBOX: dict[str, WSEN] = {
    "af": (-20,  -35,  55,  38),
    "ar": (-180,  60, 180,  90),
    "as": (57,  -5, 180,  60),
    "au": (112, -48, 180,  -5),
    "eu": (-25,   35,  65,  72),
    "na": (-170, -10, -35,  85),
    "sa": (-82,  -56, -28,  15),
    "si": (50,  47, 180,  75),
}


def _regions_for_bbox(west: float, south: float, east: float, north: float) -> list[str]:
    """Return HydroRIVERS region codes that intersect the given bbox."""
    needed = [
        code for code, (rw, rs, re, rn) in _REGION_BBOX.items()
        if west < re and east > rw and south < rn and north > rs
    ]
    if not needed:
        logger.warning(
            "No HydroRIVERS region found for bbox (%.1f,%.1f,%.1f,%.1f). "
            "This may indicate an unsupported region.", west, south, east, north)
    return needed


def _cache_dir() -> Path:
    """Return (and create) the local HydroRIVERS cache directory."""
    d = Path(_gc.CACHE_ROOT) / "hydrorivers"
    d.mkdir(parents=True, exist_ok=True)
    return d


# Strahler order threshold for the order 3+ tiers.
_ORDER3PLUS_THRESHOLD = 3

#: Version of the on-disk HydroRIVERS data (v2 files: lean, spatially sorted, plus a
#: merged continent tier). Part of the downstream raster cache keys.
HYDRO_DATA_VERSION = 2

#: Rows per parquet row group in the v2 files; small groups let a bbox read skip most of a region.
_ROW_GROUP_ROWS = 20_000

#: The merged tier is read when the output pixel is at least this many metres: its
#: simplify tolerance (0.01 deg, ~1.1 km) is then at most half a pixel, so it is invisible.
_MERGED_MIN_PX_M = 2500.0
_MERGE_SIMPLIFY_DEG = 0.01

_V2_COLUMNS = ["ORD_STRA", "DIS_AV_CMS", "geometry"]

#: tier -> file name suffix. "old" is the pre-v2 full parquet, only a build source.
_TIER_SUFFIX = {"old": "", "full": "_v2", "o3": "_v2_o3", "merged": "_v2_merged"}

_BUILD_LOCKS: dict[str, threading.Lock] = {}
_BUILD_LOCKS_GUARD = threading.Lock()


def grid_pixel_m(north: float, south: float, east: float, west: float, dim: int) -> float:
    """Ground size in metres of one pixel of a *dim* x *dim* grid over the bbox (the finer axis)."""
    import math
    mid = math.radians((north + south) / 2.0)
    px_lat = abs(north - south) / max(int(dim), 1) * M_PER_DEG_LAT
    px_lon = abs(east - west) / max(int(dim), 1) * M_PER_DEG_LON_EQ * max(math.cos(mid), 0.01)
    return float(min(px_lat, px_lon))


def _region_parquet_path(region: str, tier: str = "full") -> Path:
    """Path of a region's parquet for *tier* ("old", "full", "o3", "merged")."""
    return _cache_dir() / f"HydroRIVERS_v10_{region}{_TIER_SUFFIX[tier]}.parquet"


def _parquet_is_valid(pq: Path) -> bool:
    """Return True if *pq* exists and contains at least one row."""
    if not pq.exists():
        return False
    try:
        import pyarrow.parquet as _pq_mod
        meta = _pq_mod.read_metadata(str(pq))
        if meta.num_rows > 0:
            logger.debug("HydroRIVERS parquet valid: %s (%.1f MB, %d rows)",
                         pq.name, pq.stat().st_size / 1e6, meta.num_rows)
            return True
    except Exception as exc:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.warning("HydroRIVERS parquet invalid (%s): %s", pq.name, exc)
    try:
        pq.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        pass
    return False


def _cell_order(geoms) -> np.ndarray:
    """Row order that groups geometries by 1 degree cell of their bbox centre, cells in Z order.

    Neighbouring cells land in neighbouring rows, so a bbox read touches few row groups.
    """
    import shapely
    b = shapely.bounds(np.asarray(geoms, dtype=object))
    cx = np.nan_to_num((b[:, 0] + b[:, 2]) / 2.0)
    cy = np.nan_to_num((b[:, 1] + b[:, 3]) / 2.0)
    ix = np.clip(np.floor(cx + 180.0), 0, 511).astype(np.int64)
    iy = np.clip(np.floor(cy + 90.0), 0, 511).astype(np.int64)
    z = np.zeros(len(ix), dtype=np.int64)
    for bit in range(9):
        z |= ((ix >> bit) & 1) << (2 * bit)
        z |= ((iy >> bit) & 1) << (2 * bit + 1)
    return np.argsort(z, kind="stable")


def _lean_sorted(gdf):
    """The columns downstream uses (ORD_STRA int8, DIS_AV_CMS float32, geometry), cell-sorted."""
    import geopandas as gpd
    out = gpd.GeoDataFrame({
        "ORD_STRA": gdf["ORD_STRA"].fillna(0).to_numpy().astype(np.int8),
        "DIS_AV_CMS": gdf["DIS_AV_CMS"].fillna(0).to_numpy().astype(np.float32),
        "geometry": gdf.geometry.values,
    }, geometry="geometry", crs="EPSG:4326")
    return out.iloc[_cell_order(out.geometry.values)].reset_index(drop=True)


def _write_v2(gdf, dest: Path) -> None:
    """Write *gdf* (already lean and sorted) to *dest* through a temp file and os.replace."""
    tmp = dest.with_name(dest.name + f".tmp{os.getpid()}_{threading.get_ident()}")
    try:
        gdf.to_parquet(tmp, compression="zstd", row_group_size=_ROW_GROUP_ROWS,
                       write_covering_bbox=True, index=False)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _merge_reaches(o3):
    """Continent tier: reaches of one Strahler order and one power-of-2 discharge bin,
    line-merged, exploded to LineStrings and simplified to 0.01 degrees.

    Each line keeps its ORD_STRA and the median DIS_AV_CMS of its bin's reaches.
    """
    import geopandas as gpd
    import shapely

    order = o3["ORD_STRA"].to_numpy().astype(np.int16)
    q = o3["DIS_AV_CMS"].to_numpy().astype(np.float64)
    bins = np.floor(np.log2(np.maximum(q, 1e-3))).astype(np.int64)
    geoms = np.asarray(o3.geometry.values, dtype=object)
    codes = order.astype(np.int64) * 1000 + (bins + 500)
    out_g, out_o, out_q = [], [], []
    for code in np.unique(codes):
        idx = np.nonzero(codes == code)[0]
        merged = shapely.line_merge(shapely.union_all(geoms[idx]))
        parts = shapely.get_parts(merged)
        parts = parts[~shapely.is_empty(parts)]
        parts = parts[shapely.get_type_id(parts) == 1]          # LineString
        parts = shapely.simplify(parts, _MERGE_SIMPLIFY_DEG)
        parts = parts[~shapely.is_empty(parts)]
        out_g.extend(parts)
        out_o.extend([int(order[idx[0]])] * len(parts))
        out_q.extend([float(np.median(q[idx]))] * len(parts))
    gdf = gpd.GeoDataFrame({"ORD_STRA": np.asarray(out_o, dtype=np.int8),
                            "DIS_AV_CMS": np.asarray(out_q, dtype=np.float32),
                            "geometry": out_g}, geometry="geometry", crs="EPSG:4326")
    return _lean_sorted(gdf)


def _download_zip(region: str, dest: Path) -> bool:
    """Stream the region's zip to *dest* (never into memory). False on failure."""
    url = _REGION_URLS.get(region)
    if not url:
        logger.error("No HydroRIVERS URL for region '%s'", region)
        return False
    logger.info("Downloading HydroRIVERS region '%s' from %s ...", region, url)
    try:
        resp = net.get(url, timeout=120, stream=True)
        resp.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                if chunk:
                    fh.write(chunk)
        return dest.stat().st_size > 0
    except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.error("HydroRIVERS download failed for region '%s': %s", region, e)
        return False


def _read_source_from_zip(zip_path: Path):
    """The reaches of the shapefile inside *zip_path*, read in place, collinear points removed."""
    import geopandas as gpd
    with zipfile.ZipFile(zip_path) as z:
        shps = [n for n in z.namelist() if n.lower().endswith(".shp")]
    if not shps:
        raise OSError("no .shp in archive")
    gdf = gpd.read_file(f"/vsizip/{zip_path.as_posix()}/{shps[0]}", engine="pyogrio",
                        columns=["ORD_STRA", "DIS_AV_CMS"])
    gdf["geometry"] = gdf["geometry"].apply(_simplify_geometry)
    return gdf


def _load_region_source(region: str):
    """Full-detail reaches for *region*: the pre-v2 parquet if present, else the download."""
    import geopandas as gpd
    old = _region_parquet_path(region, "old")
    if _parquet_is_valid(old):
        return gpd.read_parquet(old, columns=_V2_COLUMNS)
    tmp_zip = _cache_dir() / f"HydroRIVERS_v10_{region}.tmp{os.getpid()}.zip"   # GDAL needs the .zip ending
    try:
        if not _download_zip(region, tmp_zip):
            return None
        return _read_source_from_zip(tmp_zip)
    finally:
        tmp_zip.unlink(missing_ok=True)


def _ensure_region_parquet(region: str, tier: str = "full") -> Path | None:
    """Return the v2 parquet for *region* and *tier*, building all three tiers when missing.

    The source is the pre-v2 full parquet when it exists (no download), else the
    region zip, streamed to a temp file and read in place (no shapefile is kept).
    Returns None when the files cannot be built.
    """
    want = _region_parquet_path(region, tier)
    if _parquet_is_valid(want):
        return want
    with _BUILD_LOCKS_GUARD:
        lock = _BUILD_LOCKS.setdefault(region, threading.Lock())
    with lock:
        if _parquet_is_valid(want):
            return want
        try:
            src = _load_region_source(region)
            if src is None or len(src) == 0:
                logger.warning("HydroRIVERS '%s': no source data", region)
                return None
            logger.info("HydroRIVERS '%s': building v2 parquets (%d reaches)...", region, len(src))
            full = _lean_sorted(src)
            o3 = full[full["ORD_STRA"] >= _ORDER3PLUS_THRESHOLD].reset_index(drop=True)
            _write_v2(full, _region_parquet_path(region, "full"))
            if len(o3):
                _write_v2(o3, _region_parquet_path(region, "o3"))
                _write_v2(_merge_reaches(o3), _region_parquet_path(region, "merged"))
            return want if _parquet_is_valid(want) else None
        except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
            logger.error("HydroRIVERS '%s': parquet build failed: %s", region, e)
            return None


#: Last few HydroRIVERS bbox reads (before the order filter). Opening Colombia read
#: the same 126k reaches six times (composite, water mask, hydrology overlay), 3-30 s each.
_RIVERS_MEMO: dict = {}
_RIVERS_MEMO_MAX = 3
_RIVERS_LOCK = threading.Lock()


class HydroRiversUnavailable(RuntimeError, UnavailableError):
    """A HydroRIVERS region could not be built or read: a failure, not "no rivers"."""
    http_status = 503


def _read_region_parquets(regions, west, south, east, north, tier, _time):
    """Concatenated bbox reads of the regions' v2 parquet files for *tier*
    ("full", "o3" or "merged"), or None when empty.

    Raises :class:`HydroRiversUnavailable` when a region's parquet cannot be built
    or read. Returning None there made a broken install (pyarrow 26 against
    numpy 1.26) look like a box without rivers, and every cache froze that
    (Europa, 2026-10-14); raised, the composite skips the layer and retries.
    """
    import geopandas as gpd

    gdfs = []
    failed = []
    for region in regions:
        pq = _ensure_region_parquet(region, tier)
        if pq is None:
            failed.append(region)
            continue
        try:
            t_read = _time.perf_counter()
            gdf = gpd.read_parquet(pq, bbox=(west, south, east, north), columns=_V2_COLUMNS)
            dt_read = _time.perf_counter() - t_read
            if len(gdf):
                gdfs.append(gdf)
                logger.info("  %s: %d features (%s parquet bbox read, %.2fs, %.1f MB)",
                            region, len(gdf), tier, dt_read, pq.stat().st_size / 1e6)
        except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
            logger.error(
                "HydroRIVERS parquet read failed for '%s': %s", region, e)
            failed.append(region)

    if failed:
        raise HydroRiversUnavailable(
            f"HydroRIVERS region(s) {', '.join(failed)} unavailable (see the server log)")
    if not gdfs:
        return None

    import pandas as pd
    return pd.concat(gdfs, ignore_index=True)


def fetch_hydrorivers(
    north: float, south: float, east: float, west: float,
    min_order: int = 3,
    min_depth_m: float = 0.0,
    depth_scale: float = 1.0,
    px_m: float | None = None,
):
    """Fetch HydroRIVERS features intersecting the bbox as a GeoDataFrame.

    Uses a tiered cache:
    1. Per-region v2 GeoParquet files (lean columns, cell-sorted, small row groups,
       bbox covering): full, order 3+ and a merged continent tier, built once from the
       old full parquet or the downloaded zip (no shapefile is kept)
    2. Bbox-filtered reads of the tier the request needs (see *px_m*)
    3. In-memory Strahler order filter — no I/O for parameter changes
    4. The last few bbox reads kept in memory (_RIVERS_MEMO) — one region open
       reads the same box from several endpoints

    Args:
        north/south/east/west: bounding box in WGS-84 degrees
        min_order: minimum Strahler order (1=all, 3=medium+, 5=major only).
        min_depth_m: drop reaches whose carve depth (``river_size_m`` depth x
            *depth_scale*) is under this many metres
            (:func:`geo2stl.water_layers.drop_shallow_reaches`); 0 keeps every reach.
            Vector rivers pass the depth that prints at their minimum print depth.
        depth_scale: the river layer's depth scale, for *min_depth_m*.
        px_m: ground size of one output pixel in metres, when known. With
            ``min_order >= 3`` and ``px_m >= 2500`` the merged continent tier is read
            (lines merged per order and discharge bin, simplified to 0.01 deg ~ 1.1 km,
            at most half a pixel, so it is invisible); None keeps the per-reach data.

    Returns:
        GeoDataFrame with columns ``ORD_STRA``, ``DIS_AV_CMS``, ``geometry``, or
        None on failure.  Returned directly (no GeoJSON serialization) so the
        rasterizer can operate on shapely geometries without a round-trip.
    """
    try:
        import geopandas  # noqa: F401 - availability check; the read is in _read_region_parquets
    except ImportError:
        logger.error("geopandas not installed; cannot read HydroRIVERS")
        return None

    import time as _time
    t0 = _time.perf_counter()

    regions = _regions_for_bbox(west, south, east, north)
    logger.info("HydroRIVERS bbox (%.2f,%.2f,%.2f,%.2f) regions=%s, min_order=%d",
                west, south, east, north, regions, min_order)

    if min_order < _ORDER3PLUS_THRESHOLD:
        tier = "full"
    elif px_m is not None and px_m >= _MERGED_MIN_PX_M:
        tier = "merged"
    else:
        tier = "o3"

    memo_key = (round(west, 6), round(south, 6), round(east, 6), round(north, 6), tier)
    with _RIVERS_LOCK:
        hit = _RIVERS_MEMO.get(memo_key)
    if hit is not None:
        combined = hit
        logger.info("HydroRIVERS: %d features from memory", len(combined))
    else:
        with perf_step("hydrorivers_read", key=list(memo_key)):
            combined = _read_region_parquets(regions, west, south, east, north, tier, _time)
        if combined is None:
            logger.info("HydroRIVERS: no features found in bbox")
            return None
        with _RIVERS_LOCK:
            _RIVERS_MEMO[memo_key] = combined
            while len(_RIVERS_MEMO) > _RIVERS_MEMO_MAX:
                _RIVERS_MEMO.pop(next(iter(_RIVERS_MEMO)))
    combined = combined.copy(deep=False)   # callers may add columns; the memo stays as read

    effective_min_order = max(1, min_order)
    if "ORD_STRA" in combined.columns and min_order > 1:
        combined = combined[combined["ORD_STRA"]
                            >= min_order].reset_index(drop=True)

    # No automatic thinning: the caller's min_order is honoured (2026-09-30). The
    # Amazon at order 3 is 315,707 reaches; burning them all takes ~1 min since
    # water_layers / rasterize_hydrorivers were vectorised, where the old cap
    # (order 3 -> 5 above 180k reaches) silently dropped two thirds of the rivers.
    logger.info("HydroRIVERS: %d features after order-%d+ filter",
                len(combined), effective_min_order)

    if min_depth_m > 0:
        from geo2stl.water_layers import (  # lazy: cycle geo2stl.hydrology|geo2stl.water_layers
            drop_shallow_reaches,
        )
        n_before = len(combined)
        combined = drop_shallow_reaches(combined, min_depth_m, depth_scale)
        logger.info("HydroRIVERS: %d of %d reaches at least %.2f m deep",
                    len(combined), n_before, min_depth_m)

    if len(combined) == 0:
        return None

    dt_total = _time.perf_counter() - t0
    logger.info("HydroRIVERS fetch total: %.2fs (%d features, no JSON round-trip)",
                dt_total, len(combined))
    return combined


def rasterize_hydrorivers_orders(
    gdf,
    north: float, south: float, east: float, west: float,
    dim: int,
    width_factor: float = 1.0,
) -> np.ndarray:
    """Rasterize HydroRIVERS reaches to a (dim×dim) uint8 grid of the highest
    Strahler order per pixel (0 = no river); depths come from :func:`order_depth_grid`.

    Args:
        gdf: GeoDataFrame with ``geometry`` and ``ORD_STRA`` columns
        width_factor: multiplier on per-line buffer width (default 1.0).

    Notes:
        - Vectorised simplify + buffer (shapely 2); reaches under ~1.5 px wide are
          burnt as lines, which ``all_touched`` paints at least one pixel wide.
        - Kept separate from the depth so a new min order / depth / exponent is a
          lookup on a cached order grid (``/api/terrain/hydrology``), and the
          grid also drives the "colour by order" view.
    """
    import time as _time
    t0 = _time.perf_counter()

    pixel_deg = (north - south) / dim
    min_buf_deg = pixel_deg * 0.6 * \
        float(width_factor)  # ≥1 px wide × user factor

    if gdf is None or len(gdf) == 0:
        logger.info("rasterize_hydrorivers: empty input")
        return np.zeros((dim, dim), dtype=np.uint8)

    n = len(gdf)
    logger.info("rasterize_hydrorivers: %d features, dim=%d, pixel_deg=%.5f, width_factor=%.2f",
                n, dim, pixel_deg, width_factor)

    # Vectorized prep — simplify all geometries, then per-row buffer based on order.
    t_prep = _time.perf_counter()
    if "ORD_STRA" in gdf.columns:
        order_arr = gdf["ORD_STRA"].clip(
            lower=1, upper=9).astype(int).to_numpy()
    else:
        order_arr = np.ones(n, dtype=int)
    # Buffer width: same formula as the legacy code (max(min_buf, min_buf * order / 3)).
    buffers = np.maximum(min_buf_deg, min_buf_deg * order_arr / 3.0)
    geoms = gdf.geometry.simplify(pixel_deg, preserve_topology=False)
    # A buffer under about a pixel wide burns the same cells as the line itself
    # with all_touched, so only wider rivers are buffered: buffering every reach
    # took 99 s for 88,799 Amazon reaches (buffered polygons have many vertices).
    import shapely

    wide = (2 * buffers > 1.5 * pixel_deg)
    arr = geoms.to_numpy().copy()
    if wide.any():
        arr[wide] = shapely.buffer(arr[wide], buffers[wide], quad_segs=2)
    keep = ~shapely.is_empty(arr)
    buffered = arr[keep]
    order_arr = order_arr[keep]
    wide = wide[keep]
    dt_prep = _time.perf_counter() - t_prep
    logger.info("  vectorized simplify+buffer: %.2fs, %d shapes",
                dt_prep, len(buffered))

    t_rast = _time.perf_counter()
    try:
        orders = _burn_orders(buffered, order_arr, wide, dim, (west, south, east, north))
    except Exception as e:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.warning("HydroRIVERS rasterize: %s", e)
        orders = np.zeros((dim, dim), dtype=np.uint8)
    dt_rast = _time.perf_counter() - t_rast
    dt_total = _time.perf_counter() - t0
    logger.info("rasterize_hydrorivers done: %d river pixels at %dx%d, "
                "total=%.2fs (prep=%.2fs, rasterize=%.2fs)",
                int(np.count_nonzero(orders)), dim, dim, dt_total, dt_prep, dt_rast)
    return orders


def _burn_orders(shapes, order_arr, wide, dim: int, bounds) -> np.ndarray:
    """(dim, dim) uint8 grid of the highest order per pixel, in one rasterize pass.

    Shapes are drawn in ascending order (stable), so a higher order overwrites a
    lower one: the same grid as one burn per order (``all_touched``, row 0 north).
    The buffer width rises with the order, so the *wide* (buffered polygon) reaches
    are exactly the highest orders and drawing the lines first, then the polygons,
    keeps that order. Each group is converted to GeoJSON on its own: polygons take
    numpy2stl's ragged-array path, which a mixed list falls off (a single mixed
    ``burn_polygons`` was 2.23 s against 1.85 s for the per-order passes on 89k
    Colombia reaches at dim 2048; this is 1.65 s).
    """
    import shapely
    idx = np.argsort(order_arr, kind="stable")
    idx = idx[shapely.is_geometry(shapes[idx])]          # burn_polygons skipped None too
    shapes, order_arr, wide = shapes[idx], order_arr[idx], wide[idx]
    try:
        from affine import Affine
        from numpy2stl.raster.burn import as_geojson_pairs  # lazy: optional numpy2stl
        from rasterio.features import rasterize
    except ImportError:
        return burn_polygons(list(shapes), (dim, dim), bounds=bounds,
                             values=order_arr.astype(np.float64), mode="max",
                             all_touched=True, dtype=np.uint8)
    if not len(shapes):
        return np.zeros((dim, dim), dtype=np.uint8)
    pairs = []
    for group in (~wide, wide):
        pairs += as_geojson_pairs(list(zip(shapes[group], order_arr[group].tolist(), strict=True)))
    west, south, east, north = (float(v) for v in bounds)
    aff = Affine((east - west) / dim, 0.0, west, 0.0, -(north - south) / dim, north)
    return rasterize(pairs, out_shape=(dim, dim), transform=aff, fill=0,
                     all_touched=True, dtype=np.uint8)


def order_depth_grid(orders: np.ndarray, depression_base: float = -5.0,
                     order_exponent: float = 1.5, min_order: int = 1) -> np.ndarray:
    """Depression grid from a Strahler-order grid (0 = no river).

    ``depth = depression_base * (order / 9) ** order_exponent`` for orders at or
    above *min_order*: order 9 (Amazon) gets the full depth, order 1 almost none.
    The depth rises with the order, so the per-pixel highest order is also the
    deepest carve - the same grid the old per-order minimum produced. Changing
    *min_order*, the depth or the exponent is a lookup, not a re-rasterisation.
    """
    o = np.asarray(orders)
    lut = np.zeros(256, dtype=np.float32)
    k = np.arange(1, 256)
    lut[1:] = np.where(k >= max(1, int(min_order)),
                       float(depression_base) * (np.minimum(k, 9) / 9.0) ** float(order_exponent), 0.0)
    return lut[o.astype(np.uint8)]


def rasterize_hydrorivers(
    gdf,
    north: float, south: float, east: float, west: float,
    dim: int,
    depression_base: float = -5.0,
    order_exponent: float = 1.5,
    width_factor: float = 1.0,
) -> np.ndarray:
    """Rasterize a HydroRIVERS GeoDataFrame to a (dim×dim) float32 depression grid.

    :func:`rasterize_hydrorivers_orders` then :func:`order_depth_grid`:
    ``depth = depression_base * (order / 9) ** order_exponent``, 0 off-river.
    """
    return order_depth_grid(
        rasterize_hydrorivers_orders(gdf, north, south, east, west, dim, width_factor),
        depression_base, order_exponent)


class HydroRiversHydrologyLayer(HydrologyLayerBase):
    """HydroRIVERS provider for high-detail regional river data."""

    name = "hydrorivers"

    def fetch_and_rasterize(
        self,
        north,
        south,
        east,
        west,
        dim,
        scale_m,
        depression_m,
        min_order=3,
        order_exponent=1.5,
        width_factor=1.0,
    ):
        gdf = fetch_hydrorivers(north, south, east, west, min_order=min_order)
        if gdf is None:
            logger.info("HydroRIVERS: no features in region")
            return None

        n_features = len(gdf)
        orders = rasterize_hydrorivers_orders(gdf, north, south, east, west, dim,
                                              width_factor=width_factor)
        counts = gdf["ORD_STRA"].clip(lower=1, upper=10).astype(int).value_counts()
        return {
            "river_grid": order_depth_grid(orders, depression_m, order_exponent, min_order),
            "order_grid": orders,
            "order_counts": {int(k): int(v) for k, v in counts.items()},
            "feature_count": n_features,
            "source": self.name,
        }


class HydrologyService:
    """Hydrology orchestrator choosing the requested provider."""

    name = "hydrology"

    def __init__(self):
        self.providers = {
            "natural_earth": NaturalEarthHydrologyLayer(),
            "hydrorivers": HydroRiversHydrologyLayer(),
        }

    def fetch_and_rasterize(
        self,
        north,
        south,
        east,
        west,
        dim,
        scale_m,
        depression_m,
        source="natural_earth",
        min_order=3,
        order_exponent=1.5,
        width_factor=1.0,
    ):
        provider = self.providers.get(
            source) or self.providers["natural_earth"]
        # Natural Earth provider doesn't accept width_factor; pass only when supported.
        kwargs = dict(
            min_order=min_order, order_exponent=order_exponent,
        )
        if isinstance(provider, HydroRiversHydrologyLayer):
            kwargs["width_factor"] = width_factor
        return provider.fetch_and_rasterize(
            north, south, east, west, dim, scale_m, depression_m, **kwargs,
        )


HYDROLOGY_LAYER = HydrologyService()


def water_surface_mask(north, south, east, west, shape,
                       fetch_dim: int | None = None) -> np.ndarray | None:
    """Open water on a (rows, cols) grid over the bbox: sea and lakes, for the
    union with the river lines (row 0 north). None when no source is available.

    ``fetch_dim`` is the longest side to sample ESA at. Callers pass the water
    layer's shared source size (``routers/_terrain/_common.py::_layer_source_dim``) so
    every projection, and the water-mask route, read one Earth Engine image
    instead of one per projection shape. Without it the scale follows ``shape``.

    Union of
      * ESA WorldCover permanent water (class 80) and its no-data (0), which is
        where the ocean lies - WorldCover maps land only;
      * the sea of the local elevation store (GEBCO, ``config.json``
        ``ocean_root``): cells at or below 0 m connected to the bbox edge
        (:func:`geo2stl.water_layers.ocean_mask`).
    Either source may be missing (Earth Engine not set up, no local store).
    """
    import cv2 as _cv2

    from geo2stl.water_layers import (  # lazy: cycle geo2stl.hydrology|geo2stl.water_layers
        ocean_mask,
    )

    h, w = int(shape[0]), int(shape[1])
    masks = []
    try:
        from geo2stl.geo import bbox_size_m  # lazy: optional geo2stl
        from geo2stl.sat2stl import fetch_water_mask  # lazy: optional geo2stl

        wm, ht = bbox_size_m({"north": north, "south": south, "east": east, "west": west})
        if fetch_dim:
            # ceil, as the water-mask route does, so both land on the same scale
            scale = max(30, int(np.ceil(max(wm, ht) / fetch_dim)))
        else:
            scale = max(30, int(max(wm / w, ht / h)))
        _, esa, _ = fetch_water_mask(north, south, east, west, scale, "esa")
        if esa is not None and esa.size:
            esa_water = ((esa == 80) | (esa == 0)).astype(np.uint8)
            masks.append(_cv2.resize(esa_water, (w, h), interpolation=_cv2.INTER_NEAREST) > 0)
    except Exception as exc:   # Earth Engine missing / not authenticated / offline  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.warning("water_surface_mask: ESA water unavailable (%s)", exc)
    try:
        from geo2stl.tiles import stitch_tiles_no_rasterio  # lazy: optional geo2stl

        elev = stitch_tiles_no_rasterio((north, south, east, west))
        if elev is not None and np.size(elev):
            sea = ocean_mask(np.asarray(elev, dtype=np.float64)).astype(np.uint8)
            masks.append(_cv2.resize(sea, (w, h), interpolation=_cv2.INTER_NEAREST) > 0)
    except Exception as exc:  # noqa: BLE001 reason: unreviewed (F-ERRORS)
        logger.warning("water_surface_mask: local elevation store unavailable (%s)", exc)
    if not masks:
        return None
    return np.logical_or.reduce(masks)


def union_water_surface(river_grid: np.ndarray, water: np.ndarray | None,
                        depression_m: float) -> np.ndarray:
    """Rivers plus open water at the full depression depth (the deeper wins).

    HydroRIVERS has no sea or lake surfaces: subtracting rivers alone leaves the
    sea at its old level while every coastal river cuts a notch into the shore -
    a ring of notches around the coastline. With the water surface lowered by
    the same depth as the largest rivers, rivers run into it without a step.
    """
    if water is None or not np.any(water):
        return river_grid
    depth = np.float32(min(float(depression_m), 0.0))
    return np.where(water, np.minimum(river_grid, depth), river_grid).astype(river_grid.dtype)


def fetch_and_rasterize_hydrology(
    north, south, east, west, dim, scale_m, depression_m,
    source="natural_earth", min_order=3, order_exponent=1.5,
    width_factor=1.0, water_surface=True,
):
    """Fetch rivers and rasterize to a depression grid. Sync — call via run_in_executor.

    source='natural_earth': Natural Earth dataset (global, 3 tiers, coarse)
    source='hydrorivers':   HydroRIVERS dataset (regional shapefiles, ~500 m detail,
                            downloaded on first use and cached permanently)

    With *water_surface* (default) the grid is the union of the rivers and the
    open water (sea, lakes) of :func:`water_surface_mask`, so the sea is lowered
    with the rivers instead of leaving a ring of river mouths along the coast.

    Returns dict with keys ``river_grid``, ``feature_count``, ``source``,
    ``water_surface`` (bool: open water was merged) or None if no features
    were found.
    """
    import time as _time

    t0 = _time.perf_counter()
    try:
        result = HYDROLOGY_LAYER.fetch_and_rasterize(
            north,
            south,
            east,
            west,
            dim,
            scale_m,
            depression_m,
            source=source,
            min_order=min_order,
            order_exponent=order_exponent,
            width_factor=width_factor,
        )
        if result is None:
            if not water_surface:
                return None
            # No river reaches here, but the sea / lakes still belong in the layer.
            result = {"river_grid": np.zeros((dim, dim), dtype=np.float32),
                      "feature_count": 0, "source": source}
        result["water_surface"] = False
        if water_surface:
            water = water_surface_mask(north, south, east, west, result["river_grid"].shape)
            if water is not None:
                result["river_grid"] = union_water_surface(result["river_grid"], water,
                                                           depression_m)
                result["water_surface"] = True
            elif result["feature_count"] == 0:
                return None

        dt_total = _time.perf_counter() - t0
        logger.info(
            "Hydrology total: %.2fs, %s features via %s",
            dt_total,
            result.get("feature_count", 0),
            result.get("source", source),
        )
        return result

    except Exception as e:
        logger.error(f"Hydrology fetch/rasterize failed: {e}", exc_info=True)
        return None


def merge_rivers_with_dem(dem: np.ndarray, rivers: np.ndarray) -> np.ndarray:
    """Carve a river depression grid into a DEM.

    ``rivers`` holds depths relative to the ground (negative, 0 off-river; see
    :func:`rasterize_hydrorivers`), so they are added to the DEM. Taking the
    minimum of the two, as this once did, set every river cell above sea level
    to the absolute depth (-5 m) instead of 5 m below its own terrain.
    """
    return (dem + np.minimum(rivers, 0.0)).astype(dem.dtype, copy=False)
