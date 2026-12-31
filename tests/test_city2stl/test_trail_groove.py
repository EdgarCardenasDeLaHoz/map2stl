"""Trails cut into the terrain (``layers.trails.mode = "engraved"``): a constant-depth groove,
no canopy over it, the Layers-view split of the terrain, and the cache key."""

from __future__ import annotations

import numpy as np
import pytest
import shapely
from test_canopy import BBOX, _dem, _fetch, _scale, world  # noqa: F401  (world is a fixture)

from city2stl import canopy as cn
from city2stl import model_cache as mc
from city2stl.city_model import (
    LayerStyle,
    Terrain,
    build_on_terrain,
    viewer_parts,
    welded_watertight,
)

DEPTH = 0.6
CUT = {"trails": {"enabled": True, "mode": "engraved", "offset_mm": DEPTH}}


def _line(tr, r0, c0, r1, c1, **props):
    pts = [[tr.c + tr.a * c, tr.f + tr.e * r] for r, c in ((r0, c0), (r1, c1))]
    return {"type": "Feature", "properties": props,
            "geometry": {"type": "LineString", "coordinates": pts}}


def _fc(*feats):
    return {"type": "FeatureCollection", "features": list(feats)}


def _build(world, overrides, trees=False, water=False):
    tr = world["tr"]
    layers = {"trails": _fc(_line(tr, 70, 5, 70, 300, highway="path"))}   # crosses tree block A
    if water:
        layers["waterways"] = _fc(_line(tr, 250, 5, 250, 300, waterway="stream", width="12"))
    canopy = None
    if trees:
        canopy = cn.canopy_layer(BBOX, world["buildings"], world["green"], _scale(),
                                 fetch=_fetch(world))
        overrides = {**overrides, "trees": {"enabled": True}}
    sc = _scale()
    z = np.asarray(sc.z_mm(_dem()), float)
    return build_on_terrain(z, BBOX, sc, layers, layer_overrides=overrides, canopy=canopy,
                            cache=False), Terrain(z, BBOX, sc)


@pytest.fixture(scope="module")
def cut(world):
    return _build(world, CUT, water=True)


def test_groove_is_depth_below_terrain_and_watertight(cut):
    model, terrain = cut
    parts = viewer_parts(model)
    tf = parts["trails"]
    tri = tf.vertices[tf.faces]
    nz = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 2]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    floor = (nz / np.maximum(area, 1e-12)) > 0.9
    assert floor.sum() >= 2
    c = tri.mean(1)
    below = terrain.sample(c[floor, 0], c[floor, 1]) - c[floor, 2]
    assert np.allclose(below, DEPTH, atol=0.08)
    assert welded_watertight(model.merged)
    assert welded_watertight(model.parts["terrain"])
    assert "trails" not in model.parts       # the printed model keeps one terrain body


def test_viewer_parts_split_terrain_without_losing_faces(cut):
    model, _ = cut
    parts = viewer_parts(model)
    assert {"trails", "water"} <= set(parts)
    total = sum(len(parts[k].faces) for k in ("terrain", "trails", "water"))
    assert total == len(model.parts["terrain"].faces)
    assert len(parts["terrain"].faces) < len(model.parts["terrain"].faces)


def test_viewer_parts_unchanged_without_cuts(world):
    model, _ = _build(world, {"trails": {"enabled": True}})
    assert set(viewer_parts(model)) == set(model.parts)


def test_canopy_is_cleared_over_the_groove(world):
    cut_model, terrain = _build(world, CUT, trees=True)
    raised, _ = _build(world, {"trails": {"enabled": False}}, trees=True)
    x0, y0, x1, y1 = shapely.union_all(cut_model.cut_sources["trails"]()).bounds
    xs = np.linspace(x0, x1, 200)
    ys = np.full_like(xs, 0.5 * (y0 + y1))
    zs = terrain.sample(xs, ys) + 1.0           # a millimetre above the ground, in the crowns

    def hits(mesh):
        return int(mesh.contains(np.column_stack([xs, ys, zs])).sum())

    assert hits(raised.parts["trees"]) > 0      # the trail does cross a stand of trees
    assert hits(cut_model.parts["trees"]) == 0
    assert cut_model.parts["trees"].volume < raised.parts["trees"].volume


def test_cache_key_follows_mode_and_depth(world):
    model, terrain = _build(world, CUT)
    feats = world and _fc(_line(world["tr"], 70, 5, 70, 300, highway="path"))["features"]
    keys = set()
    for style in (LayerStyle("raised", offset_mm=0.3, line_width_m=3.0),
                  LayerStyle("engraved", offset_mm=0.6, line_width_m=3.0),
                  LayerStyle("engraved", offset_mm=1.2, line_width_m=3.0)):
        pk = mc.polygons_key("trails", mc.digest(feats), terrain.bbox, terrain.scale,
                             terrain.z.shape, style, {})
        keys.add(mc.solid_key(pk, style, mc.digest(terrain.z), None))
    assert len(keys) == 3
