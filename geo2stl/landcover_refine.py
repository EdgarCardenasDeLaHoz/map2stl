"""geo2stl/landcover_refine.py — land cover finer than ESA WorldCover's 10 m cells.

ESA WorldCover is a 10 m class grid. On a terrain finer than that (Granada at
1000 px is 2.8 m per pixel) the nearest-upsampled grid shows 10 m stair steps
along every class boundary. Two refinements run on the class grid *after* it is
projected to the request's grid (``app/server/routers/_terrain/layers.py::get_terrain_esa_land_cover``):

1. :func:`refine_edges` — satellite-guided edges. Only pixels within about one
   ESA cell of a class boundary may change, and only to a class present in that
   neighbourhood: each takes the class whose local mean satellite colour (from
   that class's interior pixels nearby) is closest to its own colour. Interior
   pixels never change.
2. :func:`overlay_osm` — OpenStreetMap land-use polygons
   (:data:`OSM_LANDCOVER_TAGS`, mapped by :func:`osm_class`) drawn at the full
   grid resolution by :func:`rasterize_osm_landcover`, on top; ESA (refined)
   fills the gaps. A built-up polygon is a zoning area, so it leaves the trees and
   grass inside it alone (:data:`BUILTUP_KEEPS`).

ESA water (class 80) and no-data (0, the open sea) are frozen in both steps, so
land cover never disagrees with the water mask about where ESA water is; an OSM
water polygon may still mark a pond ESA missed. Library code: never imports ``app``.
"""

from __future__ import annotations

import numpy as np

#: ESA classes no refinement step changes: no-data / open sea (0) and water (80).
FROZEN_CLASSES = (0, 80)

#: Below this many output pixels per 10 m ESA cell the stair steps are invisible and
#: the edge refinement is skipped.
MIN_CELL_PX = 1.5

#: OSM tags fetched for land cover (Overpass, ``city2stl.fetch`` layer ``landcover``).
OSM_LANDCOVER_TAGS = {
    "landuse": ["forest", "grass", "meadow", "recreation_ground", "village_green",
                "farmland", "orchard", "vineyard", "allotments",
                "residential", "commercial", "industrial", "retail",
                "reservoir", "basin"],
    "natural": ["wood", "scrub", "heath", "grassland", "wetland", "water",
                "bare_rock", "sand", "beach", "scree"],
    "leisure": ["park", "garden", "nature_reserve"],
    "water": True,
}

# (key, value) -> ESA WorldCover class. Order inside _TAG_KEYS decides a polygon
# carrying two tags (landuse first: a park mapped landuse=grass + leisure=park is grass).
_TAG_CLASS = {
    ("landuse", "forest"): 10, ("natural", "wood"): 10,
    ("natural", "scrub"): 20, ("natural", "heath"): 20,
    ("landuse", "grass"): 30, ("landuse", "meadow"): 30,
    ("landuse", "recreation_ground"): 30, ("landuse", "village_green"): 30,
    ("natural", "grassland"): 30, ("leisure", "park"): 30, ("leisure", "garden"): 30,
    ("landuse", "farmland"): 40, ("landuse", "orchard"): 40,
    ("landuse", "vineyard"): 40, ("landuse", "allotments"): 40,
    ("landuse", "residential"): 50, ("landuse", "commercial"): 50,
    ("landuse", "industrial"): 50, ("landuse", "retail"): 50,
    ("natural", "bare_rock"): 60, ("natural", "sand"): 60,
    ("natural", "beach"): 60, ("natural", "scree"): 60,
    ("natural", "water"): 80, ("landuse", "reservoir"): 80, ("landuse", "basin"): 80,
    ("natural", "wetland"): 90,
}
_TAG_KEYS = ("landuse", "natural", "leisure", "water")


def osm_class(props: dict) -> int:
    """ESA class for an OSM feature's tags, or 0 when none maps.

    ``leisure=nature_reserve`` maps to nothing (it is a designation, not a cover);
    any ``water=*`` maps to water."""
    for key in _TAG_KEYS:
        val = props.get(key)
        if not val or not isinstance(val, str):
            continue
        if key == "water":
            return 80
        cls = _TAG_CLASS.get((key, val))
        if cls:
            return cls
    return 0


def rasterize_osm_landcover(fc: dict | None, north: float, south: float, east: float,
                            west: float, shape: tuple[int, int]) -> np.ndarray:
    """OSM land-use polygons as an ESA-class grid (0 = no polygon) on the plain
    lat/lon grid of *shape* over the box (row 0 = north), ready for
    ``geo2stl.projections.project_grid(categorical=True)``.

    Larger polygons are drawn first, so a park inside a residential area keeps its
    own class. Lines and points are ignored."""
    from rasterio.features import rasterize
    from rasterio.transform import from_bounds
    from shapely.geometry import shape as to_shape

    h, w = int(shape[0]), int(shape[1])
    out = np.zeros((h, w), dtype=np.uint8)
    feats = (fc or {}).get("features") or []
    items = []
    for f in feats:
        geom = f.get("geometry")
        if not geom or geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        cls = osm_class(f.get("properties") or {})
        if not cls:
            continue
        try:
            g = to_shape(geom)
        except Exception:  # noqa: BLE001 reason: a malformed feature geometry is skipped; the rest still refine
            continue
        if g.is_empty:
            continue
        items.append((g.area, g, cls))
    if not items:
        return out
    items.sort(key=lambda t: -t[0])
    transform = from_bounds(west, south, east, north, w, h)
    # rasterize burns in order, later shapes over earlier ones: small last.
    rasterize(((g, cls) for _a, g, cls in items), out=out, transform=transform,
              dtype=np.uint8)
    return out


#: ESA classes an OSM *built-up* polygon (``landuse=residential`` etc., a zoning area)
#: does not paint over: the garden trees and lawns inside it are real cover, and ESA
#: plus the satellite edges already place them (Granada, 2026-12-12).
BUILTUP_KEEPS = (10, 20, 30, 90, 95)


def overlay_osm(classes: np.ndarray, osm: np.ndarray,
                frozen: tuple[int, ...] = FROZEN_CLASSES) -> np.ndarray:
    """*classes* with every OSM-covered pixel (``osm > 0``) set to the OSM class,
    except pixels whose class is in *frozen*, and vegetation (:data:`BUILTUP_KEEPS`)
    under an OSM built-up (50) polygon."""
    if osm.shape != classes.shape:
        raise ValueError(f"OSM grid {osm.shape} != land cover grid {classes.shape}")
    out = classes.copy()
    take = (osm > 0) & ~np.isin(classes, frozen)
    take &= ~((osm == 50) & np.isin(classes, BUILTUP_KEEPS))
    out[take] = osm[take]
    return out


def refine_edges(classes: np.ndarray, rgb: np.ndarray, cell_px: float,
                 frozen: tuple[int, ...] = FROZEN_CLASSES,
                 stats_cells: int = 8) -> tuple[np.ndarray, dict]:
    """Move class boundaries of an upsampled class grid onto the satellite image's edges.

    *classes*: (H, W) integer class grid (ESA nearest-upsampled to the output grid).
    *rgb*: (H, W, 3) satellite image on the same grid. *cell_px*: output pixels per
    source cell (10 m / metres per pixel).

    A pixel is a candidate when a different class lies within ``r = ceil(cell_px)``
    pixels and its own class is not frozen. It takes, among the non-frozen classes
    present within ``r``, the one whose mean colour is closest to its (lightly
    smoothed) colour. The mean is over that class's interior pixels (no boundary
    within ``r``) in a window of *stats_cells* source cells; where the window holds
    none, the class's mean over the whole grid is used. A 3x3 majority vote over the
    candidates then removes single-pixel speckle. Returns ``(grid, stats)`` with
    ``stats = {"band_px", "changed_px", "skipped"}``.
    """
    from scipy import ndimage as ndi

    cls = np.asarray(classes)
    out = cls.astype(np.uint8, copy=True)
    stats = {"band_px": 0, "changed_px": 0, "skipped": None}
    if cls.ndim != 2 or rgb.shape[:2] != cls.shape:
        stats["skipped"] = f"satellite {rgb.shape[:2]} != land cover {cls.shape}"
        return out, stats
    if cell_px < MIN_CELL_PX:
        stats["skipped"] = f"{cell_px:.2f} px per ESA cell; nothing to refine"
        return out, stats

    r = int(np.ceil(cell_px))
    size = 2 * r + 1
    hi = ndi.maximum_filter(out, size=size, mode="nearest")
    lo = ndi.minimum_filter(out, size=size, mode="nearest")
    near_edge = hi != lo
    frozen_px = np.isin(out, frozen)
    band = near_edge & ~frozen_px
    stats["band_px"] = int(band.sum())
    if not band.any():
        return out, stats

    img = rgb[..., :3].astype(np.float32)
    smooth = np.stack([ndi.uniform_filter(img[..., c], size=3, mode="nearest")
                       for c in range(3)], axis=-1)

    # Local class means on a coarse grid (one cell per source cell) for speed: the
    # statistics window is several cells wide, so the coarse sampling loses nothing.
    f = max(1, int(round(cell_px)))
    H, W = out.shape
    Hc, Wc = -(-H // f), -(-W // f)

    def coarse_sum(a: np.ndarray) -> np.ndarray:
        pad = np.zeros((Hc * f, Wc * f), dtype=np.float32)
        pad[:H, :W] = a
        return pad.reshape(Hc, f, Wc, f).sum(axis=(1, 3))

    def up(a: np.ndarray) -> np.ndarray:
        return np.repeat(np.repeat(a, f, axis=0), f, axis=1)[:H, :W]

    win = max(3, int(stats_cells) | 1)
    interior = ~near_edge
    present = [int(k) for k in np.unique(out[near_edge])]
    candidates = [k for k in present if k not in frozen]
    best_d = np.full((H, W), np.inf, dtype=np.float32)
    best_k = out.copy()
    for k in candidates:
        is_k = out == k
        allowed = band & ndi.maximum_filter(is_k, size=size, mode="constant")
        if not allowed.any():
            continue
        src = interior & is_k
        if not src.any():
            src = is_k   # a class with no interior (thin strips): use all its pixels
        n = ndi.uniform_filter(coarse_sum(src.astype(np.float32)), size=win, mode="constant")
        glob = smooth[src].mean(axis=0)
        d = np.zeros((H, W), dtype=np.float32)
        nu = up(n)
        has = nu > 1e-6
        for c in range(3):
            s = ndi.uniform_filter(coarse_sum(np.where(src, smooth[..., c], 0.0)),
                                   size=win, mode="constant")
            mean_c = np.where(has, up(s) / np.maximum(nu, 1e-6), glob[c])
            d += (smooth[..., c] - mean_c) ** 2
        better = allowed & (d < best_d)
        best_d[better] = d[better]
        best_k[better] = k

    # 3x3 majority over the band's new labels (ties keep the pixel's own vote).
    votes_best = np.zeros((H, W), dtype=np.float32)
    voted = best_k.copy()
    for k in candidates:
        v = ndi.uniform_filter((best_k == k).astype(np.float32), size=3, mode="nearest")
        v = v + 1e-3 * (best_k == k)
        win_k = band & (v > votes_best)
        votes_best[win_k] = v[win_k]
        voted[win_k] = k
    out[band] = voted[band]
    stats["changed_px"] = int((out != cls).sum())
    return out, stats
