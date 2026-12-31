"""A tag named like an osmnx element field must not replace the OSM id (Cartagena, 2026-12-24)."""
import copy

import pytest
from shapely.geometry import box

from geo2stl import osm

features = pytest.importorskip("osmnx.features")


def _answer():
    """Two buildings from one import, both tagged id=440, plus their four corner nodes each."""
    els = []
    for k, (way, x) in enumerate(((1583827244, 0.0), (1583827245, 0.002))):
        ids = [100 + 4 * k + i for i in range(4)]
        for nid, (dx, dy) in zip(ids, ((0, 0), (0.001, 0), (0.001, 0.001), (0, 0.001)), strict=True):
            els.append({"type": "node", "id": nid, "lon": x + dx, "lat": dy})
        els.append({"type": "way", "id": way, "nodes": [*ids, ids[0]],
                    "tags": {"building": "residential", "height": "35", "id": "440"}})
    return els


def test_tag_id_moves_aside():
    els = osm.keep_element_fields(copy.deepcopy(_answer()))
    tags = [e["tags"] for e in els if e["type"] == "way"]
    assert all("id" not in t and t["tag:id"] == "440" for t in tags)


def test_osmnx_keeps_the_osm_ids():
    osm._protect_element_fields()
    gdf = features._create_gdf(iter([{"elements": _answer()}]), box(-1, -1, 1, 1),
                               {"building": True})
    assert set(gdf.index) == {("way", 1583827244), ("way", 1583827245)}
    assert list(gdf["tag:id"]) == ["440", "440"]


def test_protect_is_installed_once():
    osm._protect_element_fields()
    wrapped = features._process_features
    osm._protect_element_fields()
    assert features._process_features is wrapped
