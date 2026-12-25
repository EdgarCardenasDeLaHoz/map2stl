"""Landmark listing and overrides (city2stl/landmarks.py, F-LANDMARK §3/§5)."""

import math

import numpy as np
import pytest
import shapely
import trimesh
from rasterio.transform import Affine
from shapely.geometry import Polygon, box

from city2stl import landmarks as lm
from city2stl.city_model import build_city_model, build_on_terrain, choose_scale

BBOX = dict(north=37.1780, south=37.1740, east=-3.5960, west=-3.6010)   # ~445 x 445 m, flat; square DEM pixels at 150 x 150


def _rect(lon, lat, dlon, dlat):
    return {"type": "Polygon", "coordinates": [[[lon - dlon, lat - dlat], [lon + dlon, lat - dlat],
                                                 [lon + dlon, lat + dlat], [lon - dlon, lat + dlat],
                                                 [lon - dlon, lat - dlat]]]}


def _fc(*feats):
    return {"type": "FeatureCollection", "features": list(feats)}


C_LON, C_LAT = -3.5985, 37.1760
CATHEDRAL = {"geometry": _rect(C_LON, C_LAT, 0.0004, 0.0002),
             "properties": {"osm_id": "way/1", "name": "Catedral", "building": "cathedral",
                            "amenity": "place_of_worship", "height_m": 40.0,
                            "height_source": "osm_tag"}}
TOWER = {"geometry": _rect(C_LON + 0.0003, C_LAT, 0.00005, 0.00005),
         "properties": {"osm_id": "way/2", "building:part": "yes", "height_m": 57.0,
                        "roof:shape": "pyramidal"}}
NAVE = {"geometry": _rect(C_LON - 0.0001, C_LAT, 0.0002, 0.0001),
        "properties": {"osm_id": "way/3", "building:part": "yes", "height_m": 30.0,
                       "roof:shape": "gabled"}}
TOWNHALL = {"geometry": _rect(-3.6000, 37.1770, 0.0001, 0.0001),
            "properties": {"osm_id": "way/4", "amenity": "townhall", "height_m": 18.0}}
TALL = {"geometry": _rect(-3.5970, 37.1750, 0.0001, 0.0001),
        "properties": {"osm_id": "way/5", "building": "yes", "height_m": 25.0}}
SHORT = {"geometry": _rect(-3.5975, 37.1775, 0.0001, 0.0001),
         "properties": {"osm_id": "way/6", "building": "yes", "height_m": 6.0}}
BUILDINGS = _fc(CATHEDRAL, TOWER, NAVE, TOWNHALL, TALL, SHORT)


def _flat_scale(shape=(150, 150)):
    return choose_scale(BBOX, shape, 500.0, 500.0, mm_per_px=1.0, z_mode="true", base_mm=3.0)


def _build(buildings, overrides, layers=None, shape=(150, 150)):
    scale = _flat_scale(shape)
    z = scale.z_mm(np.full(shape, 500.0))
    return build_on_terrain(z, BBOX, scale, {"buildings": buildings, **(layers or {})},
                            layer_overrides={"buildings": {"max_slenderness": 0}},
                            landmark_overrides=overrides)


class TestListing:
    def test_categories_parts_and_tallest(self):
        items = lm.list_landmarks(BUILDINGS["features"], tallest_n=1)
        by_id = {i["osm_id"]: i for i in items}
        assert set(by_id) == {"way/1", "way/4", "way/5"}      # parts not listed; way/6 not tallest
        cat = by_id["way/1"]
        assert cat["category"] == "worship"
        assert cat["parts"] == 2
        assert cat["height_m"] == 57.0                        # tallest part
        assert cat["roof_shapes"] == ["flat", "gabled", "pyramidal"]
        assert by_id["way/4"]["category"] == "civic"
        assert by_id["way/5"]["category"] == "tallest"
        assert [i["category"] for i in items] == ["worship", "civic", "tallest"]
        assert cat["area_m2"] == pytest.approx(0.0008 * 0.0004 * 111_320**2
                                               * math.cos(math.radians(C_LAT)), rel=0.02)

    def test_idless_copy_from_another_layer_is_dropped(self):
        copy = {"geometry": CATHEDRAL["geometry"],
                "properties": {"name": "Catedral", "amenity": "place_of_worship", "height_m": 40}}
        items = lm.list_landmarks(BUILDINGS["features"] + [copy], tallest_n=0)
        assert [i["osm_id"] for i in items] == ["way/1", "way/4"]

    @pytest.mark.parametrize("tags,cat", [
        ({"historic": "castle"}, "historic"), ({"building": "palace"}, "historic"),
        ({"tourism": "museum"}, "attraction"), ({"building": "government"}, "civic"),
        ({"building": "mosque"}, "worship"), ({"building": "yes"}, None),
        ({"amenity": float("nan")}, None)])
    def test_category(self, tags, cat):
        assert lm.landmark_category(tags) == cat

    def test_landmark_features_takes_parts_inside(self):
        got = lm.landmark_features(BUILDINGS["features"], "way/1")
        assert [f["properties"]["osm_id"] for f in got] == ["way/1", "way/2", "way/3"]
        assert lm.landmark_features(BUILDINGS["features"], "way/99") == []


class TestFit:
    def test_rectangle_fit_matches_rotated_footprint(self):
        m = shapely.affinity.rotate(box(0, 0, 10, 4), 30, origin=(0, 0))
        xy = np.asarray(m.exterior.coords)[:-1]
        fp = shapely.affinity.rotate(box(100, 50, 160, 70), 70, origin="centroid")
        out, k = lm.fit_mesh_xy(xy, fp)
        placed = Polygon(out).convex_hull
        assert placed.intersection(fp).area / placed.union(fp).area > 0.999
        assert k == pytest.approx(math.sqrt(6 * 5))

    def test_asymmetric_mesh_picks_orientation_by_overlap(self):
        # An L-ish outline: the 180 deg flip overlaps an L footprint worse.
        l_mesh = np.array([[0, 0], [10, 0], [10, 2], [2, 2], [2, 6], [0, 6]], float)
        fp = Polygon([(0, 0), (20, 0), (20, 4), (4, 4), (4, 12), (0, 12)])
        out, _ = lm.fit_mesh_xy(l_mesh, fp)
        hull = Polygon(out)
        assert hull.intersection(fp).area / hull.union(fp).area > 0.95

    def test_manual_rotation_scale_offset(self):
        xy = np.array([[0, 0], [4, 0], [4, 2], [0, 2]], float)
        fp = box(0, 0, 8, 4)
        base, _ = lm.fit_mesh_xy(xy, fp)
        moved, k = lm.fit_mesh_xy(xy, fp, rotation_deg=90, scale=0.5, offset_mm=(1, 2))
        c = np.array([4.0, 2.0])
        expect = (np.array([[0, -1], [1, 0]]) @ ((base - c) * 0.5).T).T + c + [1, 2]
        np.testing.assert_allclose(moved, expect, atol=1e-9)
        assert k == pytest.approx(1.0)


class TestLoadMesh:
    def test_repairs_split_vertices(self, tmp_path):
        b = trimesh.creation.box((4, 2, 3))
        soup = trimesh.Trimesh(b.triangles.reshape(-1, 3), np.arange(36).reshape(-1, 3), process=False)
        p = tmp_path / "soup.stl"
        soup.export(p)
        m = lm.load_mesh(p)
        assert m.is_watertight and m.volume == pytest.approx(24.0)

    def test_rejects_non_manifold(self, tmp_path):
        # Three fins on one edge: no repair makes that a solid.
        v = np.array([[0, 0, 0], [0, 0, 1], [1, 0, 0], [-1, 0, 0], [0, 1, 0]], float)
        f = np.array([[0, 1, 2], [0, 1, 3], [0, 1, 4]])
        p = tmp_path / "fins.obj"
        trimesh.Trimesh(v, f, process=False).export(p)
        with pytest.raises(lm.LandmarkError, match="not a closed solid"):
            lm.load_mesh(p)

    def test_unreadable_file(self, tmp_path):
        p = tmp_path / "junk.stl"
        p.write_bytes(b"not a mesh")
        with pytest.raises(lm.LandmarkError):
            lm.load_mesh(p)


class TestMeshOverride:
    def _override(self, **spec):
        mesh = trimesh.creation.box((8.0, 4.0, 2.0))       # 8 x 4 units, 2 tall
        return {"way/1": lm.LandmarkOverride("way/1", "mesh", spec, mesh=mesh, source="mesh")}

    def test_replaces_outline_and_parts(self):
        model = _build(BUILDINGS, self._override())
        rep = model.report["landmarks"]["way/1"]
        assert rep["status"] == "applied" and rep["replaced_features"] == 3
        assert model.report["merged"]["watertight"]
        b = model.parts["buildings"]
        # Tallest thing left is the 25 m building (way/5); the 57 m tower is gone.
        mm_per_m = model.scale.z_mm_per_m
        assert b.bounds[1, 2] == pytest.approx(3.0 + 25.0 * mm_per_m, abs=0.05)

    def test_true_scale_height_follows_horizontal_fit(self):
        scale = _flat_scale()
        model = _build(_fc(CATHEDRAL), self._override())
        # Footprint 0.0008 deg lon x 0.0004 deg lat on an 8 x 4 unit mesh: the vertical
        # takes the geometric mean of the two horizontal stretches.
        m_per_unit = math.sqrt(0.0008 * 111_320 * math.cos(math.radians(C_LAT)) / 8
                               * 0.0004 * 111_320 / 4)
        expect = 3.0 + 2.0 * m_per_unit * scale.z_mm_per_m
        assert model.merged.bounds[1, 2] == pytest.approx(expect, rel=0.03)

    def test_vertical_fit_to_height(self):
        scale = _flat_scale()
        model = _build(_fc(CATHEDRAL), self._override(vertical="fit", height_m=30))
        assert model.merged.bounds[1, 2] == pytest.approx(3.0 + 30 * scale.z_mm_per_m, abs=0.1)

    def test_gltf_is_y_up(self):
        mesh = trimesh.creation.box((8.0, 6.0, 4.0))        # tall axis = y (6)
        ov = {"way/1": lm.LandmarkOverride("way/1", "mesh", {"format": "glb", "vertical": "fit",
                                                             "height_m": 20}, mesh=mesh)}
        scale = _flat_scale()
        model = _build(_fc(CATHEDRAL), ov)
        assert model.merged.bounds[1, 2] == pytest.approx(3.0 + 20 * scale.z_mm_per_m, abs=0.1)

    def test_drops_duplicate_in_churches_layer(self):
        churches = _fc({"geometry": CATHEDRAL["geometry"], "properties": {"height_m": 40}})
        model = _build(_fc(CATHEDRAL), self._override(), layers={"churches": churches})
        assert "churches" not in model.parts
        # The copy goes before the override sees it: city_model.drop_building_copies
        # drops church outlines the buildings layer already has.
        assert model.report["layers"]["churches"]["building_copies_dropped"] == 1

    def test_unknown_id_is_reported(self):
        model = _build(_fc(TALL), self._override())
        assert model.report["landmarks"]["way/1"]["status"] == "missing"


def _gable_ndsm(eave=20.0, ridge=30.0, res_deg=0.00001):
    """A gable along longitude over the cathedral footprint, ground (0) around it."""
    n, s, e, w = C_LAT + 0.0003, C_LAT - 0.0003, C_LON + 0.0005, C_LON - 0.0005
    h, wd = round((n - s) / res_deg), round((e - w) / res_deg)
    t = Affine((e - w) / wd, 0, w, 0, -(n - s) / h, n)
    cols, rows = np.meshgrid(np.arange(wd) + 0.5, np.arange(h) + 0.5)
    lon, lat = t * (cols, rows)
    inside = (np.abs(lon - C_LON) <= 0.0004) & (np.abs(lat - C_LAT) <= 0.0002)
    roof = ridge - (ridge - eave) * np.abs(lat - C_LAT) / 0.0002
    return np.where(inside, roof, 0.0).astype(np.float32), t


class TestNdsmOverride:
    def test_gable_from_ndsm(self):
        arr, t = _gable_ndsm()
        ov = {"way/1": lm.LandmarkOverride("way/1", "ndsm", {}, ndsm=arr, transform=t, source="x")}
        model = _build(BUILDINGS, ov)
        assert model.report["landmarks"]["way/1"]["status"] == "applied"
        assert model.report["merged"]["watertight"]
        zpm = model.scale.z_mm_per_m
        b = model.parts["buildings"]
        assert b.bounds[1, 2] == pytest.approx(3.0 + 30 * zpm, abs=0.3)
        # Clipped exactly to the footprint: no wider than it.
        fp = shapely.geometry.shape(CATHEDRAL["geometry"])
        from city2stl.city_model import Terrain
        terr = Terrain(np.zeros((150, 150)), BBOX, model.scale)
        x0, y0, x1, y1 = terr.project(np.array([fp]))[0].bounds
        cat = b.split(only_watertight=False)
        widest = max(cat, key=lambda m: m.extents[0])
        assert widest.bounds[0, 0] >= x0 - 0.02 and widest.bounds[1, 0] <= x1 + 0.02

    def test_low_coverage_falls_back_to_osm(self):
        arr, t = _gable_ndsm()
        arr[:] = np.nan
        arr[0, 0] = 5.0
        ov = {"way/1": lm.LandmarkOverride("way/1", "ndsm", {}, ndsm=arr, transform=t, source="x")}
        model = _build(BUILDINGS, ov)
        rep = model.report["landmarks"]["way/1"]
        assert rep["status"] == "failed" and "cover" in rep["reason"]
        # The OSM tower (57 m, pyramidal) is still there.
        assert model.parts["buildings"].bounds[1, 2] > 3.0 + 45 * model.scale.z_mm_per_m


class TestResolve:
    def test_kinds_and_errors(self, tmp_path):
        feats = BUILDINGS["features"]
        assert lm.resolve_overrides({"way/1": {"kind": "osm"}}, feats) == {}
        with pytest.raises(lm.LandmarkError, match="unknown override kind"):
            lm.resolve_overrides({"way/1": {"kind": "lego"}}, feats)
        with pytest.raises(lm.LandmarkError, match="way/99"):
            lm.resolve_overrides({"way/99": {"kind": "ndsm"}}, feats)
        with pytest.raises(lm.LandmarkError, match="upload_id"):
            lm.resolve_overrides({"way/1": {"kind": "mesh"}}, feats)

    def test_mesh_by_upload(self, tmp_path):
        p = tmp_path / "m.stl"
        trimesh.creation.box((2, 2, 2)).export(p)
        got = lm.resolve_overrides({"way/1": {"kind": "mesh", "upload_id": "u"}},
                                   BUILDINGS["features"], mesh_path=lambda uid: p)
        assert got["way/1"].mesh.is_watertight and got["way/1"].spec["format"] == "stl"

    def test_ndsm_fetch(self):
        arr, t = _gable_ndsm()
        calls = []

        def fetch(name, bbox, res):
            calls.append((name, bbox, res))
            return None if name == "empty" else (arr, t)

        got = lm.resolve_overrides({"way/1": {"kind": "ndsm", "provider": "p1", "resolution_m": 0.5}},
                                   BUILDINGS["features"], ndsm_fetch=fetch)
        assert got["way/1"].source == "p1" and calls[0][2] == 0.5
        n, s, e, w = calls[0][1]
        assert n > C_LAT + 0.0002 and w < C_LON - 0.0004          # footprint plus margin
        with pytest.raises(lm.LandmarkError, match="no data"):
            lm.resolve_overrides({"way/1": {"kind": "ndsm", "provider": "empty"}},
                                 BUILDINGS["features"], ndsm_fetch=fetch)


    def test_ndsm_auto_skips_non_building_sources(self, monkeypatch):
        """REDIAM (a vegetation model with interpolated building cells) is never picked by "auto"."""
        from city2stl.height.providers import survey
        monkeypatch.setattr(survey, "available_for_bbox", lambda bbox: [
            {"name": "rediam_mdhn", "available": True, "buildings": False},
            {"name": "cnig_mdsn", "available": True, "buildings": True}])
        arr, t = _gable_ndsm()
        calls = []

        def fetch(name, bbox, res):
            calls.append(name)
            return arr, t

        got = lm.resolve_overrides({"way/1": {"kind": "ndsm", "provider": "auto"}},
                                   BUILDINGS["features"], ndsm_fetch=fetch)
        assert calls == ["cnig_mdsn"] and got["way/1"].source == "cnig_mdsn"


def test_build_city_model_passes_overrides():
    mesh = trimesh.creation.box((8.0, 4.0, 2.0))
    ov = {"way/1": {"kind": "mesh", "mesh": mesh}}
    model = build_city_model(np.full((150, 150), 500.0), BBOX, {"buildings": _fc(CATHEDRAL)},
                             z_mode="true", landmark_overrides=ov)
    assert model.report["landmarks"]["way/1"]["status"] == "applied"


class TestHeightOverride:
    """kind "height": OSM geometry with its top moved to a known height (scale_heights)."""

    @staticmethod
    def _ov(oid, h, **spec):
        return {oid: {"kind": "height", "height_m": h, **spec}}

    def test_scales_outline_and_parts(self):
        # Tallest member is the 57 m pyramidal tower: x1.5 puts its apex at 85.5 m.
        model = _build(BUILDINGS, self._ov("way/1", 85.5, source="survey"))
        rep = model.report["landmarks"]["way/1"]
        assert rep == {"kind": "height", "source": "survey", "status": "applied", "height_m": 85.5,
                       "osm_height_m": 57.0, "scaled_features": 3}
        assert model.report["merged"]["watertight"]
        # Every height x1.5, so the built top (whatever the roof code makes of the
        # pyramid) rises x1.5 above the ground too.
        osm = _build(BUILDINGS, None)
        top = lambda m: m.parts["buildings"].bounds[1, 2] - 3.0   # noqa: E731
        assert top(model) == pytest.approx(1.5 * top(osm), rel=0.01)

    def test_lowers_a_building(self):
        feats = _fc(CATHEDRAL, TOWER, NAVE)
        model, osm = _build(feats, self._ov("way/1", 19.0)), _build(feats, None)
        top = lambda m: m.parts["buildings"].bounds[1, 2] - 3.0   # noqa: E731
        assert top(model) == pytest.approx(top(osm) / 3.0, rel=0.01)

    def test_flat_building_without_parts(self):
        model = _build(_fc(TALL, SHORT), self._ov("way/5", 45.0))
        assert model.report["landmarks"]["way/5"]["scaled_features"] == 1
        zpm = model.scale.z_mm_per_m
        assert model.parts["buildings"].bounds[1, 2] == pytest.approx(3.0 + 45.0 * zpm, abs=0.05)

    def test_towers_layer_copy_does_not_show_through(self):
        # The towers layer has no osm_id; its 100 m copy of the outline must not
        # stand above the overridden 60 m building.
        towers = _fc({"geometry": TALL["geometry"], "properties": {"height_m": 100.0}})
        model = _build(_fc(TALL), self._ov("way/5", 60.0), layers={"towers": towers})
        zpm = model.scale.z_mm_per_m
        assert model.merged.bounds[1, 2] == pytest.approx(3.0 + 60.0 * zpm, abs=0.05)

    def test_unknown_id_is_reported(self):
        model = _build(_fc(TALL), self._ov("way/1", 30.0))
        assert model.report["landmarks"]["way/1"]["status"] == "missing"

    def test_scale_heights_scales_base_and_roof(self):
        got = lm.scale_heights({"height_m": 20.0, "building:min_level": 2, "roof:height": "4 m",
                                "roof:shape": "gabled"}, 2.0)
        from city2stl.heights import METRES_PER_LEVEL
        assert got["height_m"] == 40.0 and got["roof:height"] == 8.0
        assert got["min_height"] == pytest.approx(2 * METRES_PER_LEVEL * 2.0)
        assert "building:min_level" not in got and got["height_source"] == "landmark"
        assert lm.scale_heights({}, 3.0)["height_m"] == lm.DEFAULT_HEIGHT_M * 3.0

    def test_resolve_validates(self):
        feats = BUILDINGS["features"]
        got = lm.resolve_overrides({"way/1": {"kind": "height", "height_m": "45", "source": "x"}}, feats)
        assert got["way/1"].height_m == 45.0 and got["way/1"].source == "x"
        assert got["way/1"].spec["height_m"] == 45.0
        for bad in (None, 0, -2, 1000, float("nan"), "tall"):
            with pytest.raises(lm.LandmarkError, match="way/1.*height_m"):
                lm.resolve_overrides({"way/1": {"kind": "height", "height_m": bad}}, feats)
        # A height override needs no data of its own: an id the city data lacks
        # is reported as missing at build time, not a failed build.
        got = lm.resolve_overrides({"way/99": {"kind": "height", "height_m": 30}}, feats)
        assert got["way/99"].height_m == 30.0

    def test_coerce(self):
        got = lm.coerce_overrides({"way/1": {"kind": "height", "height_m": 30}})
        assert got["way/1"].kind == "height" and got["way/1"].height_m == 30.0
        with pytest.raises(lm.LandmarkError):
            lm.coerce_overrides({"way/1": {"kind": "height", "height_m": 5000}})


class TestParts:
    """kind "parts" (F-LANDMARK §7): per-part tag patches keyed by the outline's osm_id."""

    @staticmethod
    def _spec(parts, **kw):
        return {"way/1": {"kind": "parts", "source": "test", "parts": parts, **kw}}

    def test_patch_applies_to_members_only(self):
        spec = self._spec({"way/2": {"height_m": 45, "min_height": 20, "roof:shape": "flat",
                                     "roof:height": 0}})
        before = [dict(f["properties"]) for f in BUILDINGS["features"]]
        model = _build(BUILDINGS, spec)
        assert [f["properties"] for f in BUILDINGS["features"]] == before    # input untouched
        rep = model.report["landmarks"]["way/1"]
        assert rep == {"kind": "parts", "source": "test", "status": "applied",
                       "matched": ["way/2"], "missing": [], "patched_features": 1}
        plan = lm.LandmarkPlan(lm.resolve_overrides(spec, BUILDINGS["features"]))
        assert plan.overrides["way/1"].kind == "parts"
        patched = lm.apply_parts_patch(TOWER["properties"], spec["way/1"]["parts"]["way/2"])
        assert patched["height_m"] == 45 and patched["min_height"] == 20
        assert patched["height_source"] == "landmark" and TOWER["properties"]["height_m"] == 57.0
        assert model.report["merged"]["watertight"]

    def test_min_height_lifts_the_base(self):
        # build_layer reads the base from the props key "min_height" (heights.min_height_from_tags).
        zpm = _build(_fc(TALL), None).scale.z_mm_per_m
        flat = _build(_fc(TALL), None).parts["buildings"].bounds[0, 2]
        spec = {"way/5": {"kind": "parts", "parts": {"way/5": {"min_height": 10, "height_m": 25}}}}
        lifted = _build(_fc(TALL), spec)
        assert lifted.report["landmarks"]["way/5"]["status"] == "applied"
        assert lifted.parts["buildings"].bounds[0, 2] == pytest.approx(3.0 + 10 * zpm, abs=0.1)
        assert lifted.parts["buildings"].bounds[0, 2] > flat + 5 * zpm
        assert lifted.parts["buildings"].bounds[1, 2] == pytest.approx(3.0 + 25 * zpm, abs=0.1)

    def test_missing_ids_are_reported(self):
        model = _build(BUILDINGS, self._spec({"way/2": {"height_m": 50}, "way/99": {"height_m": 5}}))
        rep = model.report["landmarks"]["way/1"]
        assert rep["matched"] == ["way/2"] and rep["missing"] == ["way/99"]
        none = _build(BUILDINGS, self._spec({"way/99": {"height_m": 5}}))
        assert none.report["landmarks"]["way/1"]["status"] == "missing"
        absent = _build(_fc(TALL), self._spec({"way/2": {"height_m": 5}}))
        assert absent.report["landmarks"]["way/1"]["status"] == "missing"

    @pytest.mark.parametrize("parts", [
        {}, None, {"way/2": {}}, {"way/2": {"colour": "red"}}, {"way/2": {"height_m": -1}},
        {"way/2": {"min_height": "high"}}, {"way/2": {"roof:height": float("nan")}},
        {"way/2": {"roof:shape": 3}}, {"way/2": {"height_m": True}},
        {"way/2": {"role": "nave"}}, {"way/2": {"height_m": 5, "role": 7}}])
    def test_bad_specs_rejected(self, parts):
        with pytest.raises(lm.LandmarkError):
            lm.resolve_overrides(self._spec(parts), BUILDINGS["features"])
        with pytest.raises(lm.LandmarkError):
            lm.coerce_overrides(self._spec(parts))

    def test_resolve_and_coerce_normalise(self):
        spec = self._spec({"way/2": {"height_m": "45", "roof:shape": " flat "}})
        got = lm.resolve_overrides(spec, BUILDINGS["features"])["way/1"]
        assert got.kind == "parts" and got.source == "test"
        assert got.spec["parts"]["way/2"] == {"height_m": 45.0, "roof:shape": "flat"}
        assert lm.coerce_overrides(spec)["way/1"].spec["parts"]["way/2"]["height_m"] == 45.0
        noted = self._spec({"way/2": {"height_m": 30, "role": "nave", "height_from": "survey"}})
        assert lm.coerce_overrides(noted)["way/1"].spec["parts"]["way/2"] == {"height_m": 30.0}

    def test_granada_cathedral_file_loads(self):
        files = lm.load_parts_files()
        assert len(files["way/124069145"]["parts"]) == 41
        assert files["way/438126631"]["parts"]["way/438126631"]["height_m"] == 57.0

    def test_file_loader_merges_and_stored_wins(self, tmp_path):
        import json
        doc = {"source": "survey", "licence": "CC0", "landmarks": {
            "way/1": {"kind": "parts", "parts": {"way/2": {"height_m": 50}}},
            "way/77": {"kind": "parts", "parts": {"way/78": {"height_m": 5}}}}}
        (tmp_path / "x_parts.json").write_text(json.dumps(doc), encoding="utf-8")
        (tmp_path / "other.json").write_text("{not read", encoding="utf-8")
        files = lm.load_parts_files(tmp_path)
        assert set(files) == {"way/1", "way/77"}
        assert files["way/1"]["source"] == "survey" and files["way/1"]["licence"] == "CC0"
        feats = BUILDINGS["features"]
        merged = lm.parts_file_overrides(feats, None, tmp_path)
        assert set(merged) == {"way/1"}               # way/77 is not in this city
        stored = {"way/1": {"kind": "height", "height_m": 60}}
        assert lm.parts_file_overrides(feats, stored, tmp_path)["way/1"]["kind"] == "height"
        assert lm.parts_file_overrides(feats, {"way/9": {"kind": "osm"}}, tmp_path).keys() \
            == {"way/1", "way/9"}
        model = _build(BUILDINGS, lm.resolve_overrides(merged, feats))
        assert model.report["landmarks"]["way/1"]["matched"] == ["way/2"]

    def test_bad_file_names_itself(self, tmp_path):
        (tmp_path / "bad_parts.json").write_text('{"landmarks": {"way/1": {"kind": "parts"}}}',
                                                 encoding="utf-8")
        with pytest.raises(lm.LandmarkError, match="bad_parts.json"):
            lm.load_parts_files(tmp_path)

    def test_validate_spec_server(self):
        from app.server.core.landmarks import validate_spec
        ok = validate_spec({"kind": "parts", "parts": {"way/2": {"height_m": "30"}}})
        assert ok["parts"]["way/2"]["height_m"] == 30.0 and ok["kind"] == "parts"
        for bad in ({"kind": "parts"}, {"kind": "parts", "parts": {}},
                    {"kind": "parts", "parts": {"way/2": {"zzz": 1}}},
                    {"kind": "parts", "parts": {"way/2": {"height_m": -3}}}):
            with pytest.raises(lm.LandmarkError):
                validate_spec(bad)
