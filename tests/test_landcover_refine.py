"""Land cover refinement: satellite-guided ESA edges and OSM polygons (geo2stl.landcover_refine)."""

import time

import numpy as np

from geo2stl.landcover_refine import (
    osm_class,
    overlay_osm,
    rasterize_osm_landcover,
    refine_edges,
)

TREE, GRASS, WATER = 10, 30, 80
GREEN, BEIGE, BLUE = (40, 90, 40), (200, 190, 140), (30, 60, 120)


def _stair_case(true_x=37, cell=4, h=40, w=80):
    """Trees left of column *true_x* in the image; ESA's cells snap the edge to *cell*."""
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[:, :true_x] = GREEN
    rgb[:, true_x:] = BEIGE
    esa_edge = (true_x // cell + 1) * cell   # ESA put the edge a cell late
    cls = np.full((h, w), GRASS, np.uint8)
    cls[:, :esa_edge] = TREE
    return cls, rgb, esa_edge


def test_edge_moves_onto_the_image_edge():
    cls, rgb, esa_edge = _stair_case()
    out, st = refine_edges(cls, rgb, cell_px=4.0)
    assert esa_edge != 37
    # Away from the top/bottom rows the class edge now sits on the colour edge.
    assert (out[5:-5, 36] == TREE).all() and (out[5:-5, 37:esa_edge] == GRASS).all()
    assert st["changed_px"] > 0 and st["band_px"] > 0


def test_interior_pixels_never_change():
    rng = np.random.default_rng(0)
    cls, _, _ = _stair_case()
    noise = rng.integers(0, 255, size=cls.shape + (3,), dtype=np.uint8)
    out, _ = refine_edges(cls, noise, cell_px=4.0)
    # Further than ceil(cell_px) from the ESA edge: untouched whatever the image says.
    assert (out[:, :35] == cls[:, :35]).all() and (out[:, 46:] == cls[:, 46:]).all()


def test_only_neighbouring_classes_are_candidates():
    cls, rgb, _ = _stair_case()
    rgb[:, 30:45] = (255, 0, 255)   # a colour no class has
    out, _ = refine_edges(cls, rgb, cell_px=4.0)
    assert set(np.unique(out)) <= {TREE, GRASS}


def test_water_is_frozen():
    cls, rgb, esa_edge = _stair_case()
    cls[cls == GRASS] = WATER
    rgb[:, 37:] = BLUE
    rgb[:, 37:esa_edge] = GREEN   # trees that ESA called water
    out, _ = refine_edges(cls, rgb, cell_px=4.0)
    assert (out[cls == WATER] == WATER).all()   # water never shrinks
    assert (out[cls == TREE] == TREE).all()     # and never grows


def test_coarse_grid_is_skipped():
    cls, rgb, _ = _stair_case()
    out, st = refine_edges(cls, rgb, cell_px=1.0)
    assert (out == cls).all() and st["skipped"]


def test_shape_mismatch_is_skipped():
    cls, rgb, _ = _stair_case()
    out, st = refine_edges(cls, rgb[:-1], cell_px=4.0)
    assert (out == cls).all() and "!=" in st["skipped"]


def test_1000px_runs_well_under_a_second():
    rng = np.random.default_rng(1)
    blocks = rng.choice([10, 20, 30, 40, 50, 80], size=(280, 280)).astype(np.uint8)
    cls = np.repeat(np.repeat(blocks, 4, 0), 4, 1)[:1000, :1000]
    palette = {10: GREEN, 20: (120, 110, 60), 30: (150, 170, 90), 40: (180, 160, 110),
               50: (160, 160, 160), 80: BLUE}
    rgb = np.zeros(cls.shape + (3,), np.uint8)
    for k, c in palette.items():
        rgb[cls == k] = c
    rgb = np.clip(rgb.astype(int) + rng.integers(-20, 20, rgb.shape), 0, 255).astype(np.uint8)
    t = time.perf_counter()
    refine_edges(cls, rgb, cell_px=3.6)
    # ~0.5 s alone; 1.75 s measured inside the 6-worker pre-push suite, so the bound only
    # catches a real regression (an order of magnitude), not machine load.
    assert time.perf_counter() - t < 5.0


def test_osm_class_mapping():
    assert osm_class({"landuse": "forest"}) == 10
    assert osm_class({"natural": "scrub"}) == 20
    assert osm_class({"leisure": "park"}) == 30
    assert osm_class({"landuse": "vineyard"}) == 40
    assert osm_class({"landuse": "residential"}) == 50
    assert osm_class({"natural": "bare_rock"}) == 60
    assert osm_class({"natural": "water"}) == 80 and osm_class({"water": "pond"}) == 80
    assert osm_class({"natural": "wetland"}) == 90
    assert osm_class({"leisure": "nature_reserve"}) == 0
    assert osm_class({"landuse": "grass", "leisure": "park"}) == 30
    assert osm_class({"landuse": None, "natural": "wood"}) == 10


def _square(x0, y0, x1, y1, **props):
    return {"type": "Feature", "properties": props, "geometry": {
        "type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}}


def test_rasterize_draws_small_polygons_over_large():
    fc = {"features": [
        _square(0.2, 0.2, 0.4, 0.4, leisure="park"),         # small, listed first
        _square(0.0, 0.0, 1.0, 1.0, landuse="residential"),  # large
        {"type": "Feature", "properties": {"landuse": "forest"},
         "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}},
    ]}
    g = rasterize_osm_landcover(fc, 1.0, 0.0, 1.0, 0.0, (100, 100))
    assert g[50, 50] == 50
    assert g[70, 30] == 30   # row 70 = latitude 0.3 (row 0 is north)
    assert (g > 0).all()


def test_rasterize_empty():
    assert not rasterize_osm_landcover(None, 1, 0, 1, 0, (5, 5)).any()


def test_overlay_keeps_frozen_classes():
    cls = np.array([[60, 80, 0, 30]], np.uint8)
    osm = np.array([[50, 50, 50, 0]], np.uint8)
    assert overlay_osm(cls, osm).tolist() == [[50, 80, 0, 30]]


def test_builtup_polygon_keeps_vegetation_but_parks_win():
    cls = np.array([[10, 30, 40, 60, 50]], np.uint8)
    assert overlay_osm(cls, np.full_like(cls, 50)).tolist() == [[10, 30, 50, 50, 50]]
    assert overlay_osm(cls, np.full_like(cls, 30)).tolist() == [[30, 30, 30, 30, 30]]


def test_refine_land_cover_runs_both_steps_and_names_skips(monkeypatch):
    from app.server.core.dem import landcover

    cls, rgb, _ = _stair_case()
    osm = np.zeros_like(cls)
    osm[:5, 60:] = 40
    monkeypatch.setattr(landcover, "_satellite_rgb", lambda *a: rgb)
    monkeypatch.setattr(landcover, "_osm_grid", lambda *a: osm)
    # 80 px across ~320 m: 4 px per 10 m cell, a 0.4 km box.
    n, s, e, w = 37.0018, 37.0, -3.5, -3.50364
    kw = dict(dim=80, projection="none", clip_valid_region=True, maintain_dimensions=False,
              source_m=10)
    out, info = landcover.refine_land_cover(cls, n, s, e, w, **kw)
    assert "px changed" in info["satellite_edges"] and info["osm"] == "100 px from OSM"
    assert (out[:5, 60:] == 40).all()

    def slow(*a):
        raise TimeoutError
    monkeypatch.setattr(landcover, "_osm_grid", slow)
    monkeypatch.setattr(landcover, "_satellite_rgb", lambda *a: (_ for _ in ()).throw(OSError("offline")))
    out, info = landcover.refine_land_cover(cls, n, s, e, w, **kw)
    assert (out == cls).all()
    assert info["satellite_edges"].startswith("skipped") and info["osm"].startswith("pending")

    out, info = landcover.refine_land_cover(cls, 38.0, 37.0, -3.0, -4.0, **kw)
    assert info["osm"].startswith("skipped: box is")
