"""Terrain jigsaw puzzle export (app/server/core/export/export.generate_puzzle + core/export/puzzle.py)."""

import io
import json
import os
import zipfile

import numpy as np
import pytest
import trimesh

from app.server.core.export.export import generate_puzzle
from app.server.core.export.export_tasks import ExportTask
from app.server.core.export.puzzle import (
    CHAMFER_MM,
    CORNER_RADIUS_MM,
    DEFAULT_CLEARANCE_MM,
    FIT_TEST_CLEARANCES_MM,
    cut_pieces,
    fit_test_mesh,
    knob_size,
    piece_limit,
    plan_grid,
    tabs_per_edge,
)


def _make_dem_data(height=50, width=60, peak=500.0):
    """A simple hill DEM."""
    y = np.linspace(0, 1, height)
    x = np.linspace(0, 1, width)
    xx, yy = np.meshgrid(x, y)
    dem = peak * np.exp(-((xx - 0.5) ** 2 + (yy - 0.5) ** 2) / 0.1)
    return dem.ravel().tolist(), height, width


def _puzzle_request(cols=2, rows=2, height=60, width=60, **overrides):
    values, h, w = _make_dem_data(height, width)
    req = {
        "dem_values": values, "height": h, "width": w,
        "model_height": 20, "base_height": 5, "exaggeration": 1.0,
        "sea_level_cap": False, "name": "test_terrain",
        "split_cols": cols, "split_rows": rows,
    }
    req.update(overrides)
    return req


def _run(data):
    task = ExportTask(task_id="t")
    generate_puzzle(data, task)
    return task


class TestPlanGrid:
    def test_explicit_grid(self):
        assert plan_grid(400, 300, {"cols": 3, "rows": 2}) == (3, 2)

    def test_pieces_fit_the_bed(self):
        # cells leave room for a 10 mm tab: 190 mm cells
        assert plan_grid(796, 574, {"piece_mm": 200}) == (5, 4)

    def test_axis_that_fits_the_limit_is_not_cut(self):
        # user 2026-12-13: 210 mm fits a 215 mm limit, so one piece (no tab) on that axis
        assert plan_grid(210, 210, {"piece_mm": 215}) == (1, 1)
        assert plan_grid(215, 216, {"piece_mm": 215}) == (1, 2)
        assert plan_grid(210, 600, {"piece_mm": 215}) == (1, 3)

    def test_600_mm_model_on_the_default_bed_is_3x3_with_15_mm_tabs(self):
        # 220 mm bed less 5 mm: 215 mm pieces, tab included
        assert piece_limit({}) == 215.0
        assert plan_grid(600, 600, {}) == (3, 3)
        edges = np.linspace(0.0, 600.0, 4)
        w, d = knob_size(edges, edges, {"knob_shape": "notched", "clearance_mm": 0.45})
        assert d == pytest.approx(15.0)              # not the 30 mm a 200 mm cell would get
        assert w == pytest.approx(50.0)              # two tabs: 58.2 allowed, capped at 100 / 2
        assert tabs_per_edge(edges, edges, {}) == 2

    def test_tab_never_goes_under_10_mm_and_legacy_keeps_its_depth(self):
        edges = np.linspace(0.0, 410.0, 3)              # 205 mm cells: 10 mm of room
        assert knob_size(edges, edges, {"knob_shape": "dovetail"})[1] == pytest.approx(10.0)
        edges = np.linspace(0.0, 420.0, 3)              # 210 mm: 5 mm of room, floor 10
        assert knob_size(edges, edges, {"knob_shape": "dovetail"})[1] == pytest.approx(10.0)
        assert knob_size(edges, edges, {"knob_shape": "legacy"})[1] == 10.0
        # a cell already over the limit gets no fit cap, only the 15 mm automatic cap
        big = np.linspace(0.0, 500.0, 3)
        assert knob_size(big, big, {"knob_shape": "dovetail"})[1] == pytest.approx(15.0)
        # a typed depth may go deeper than the automatic cap
        assert knob_size(big, big, {"knob_shape": "dovetail", "knob_depth_mm": 25})[1] == 25.0


class TestGeneratePuzzle:
    def test_2x2_zip_has_watertight_pieces_and_3mf(self):
        task = _run(_puzzle_request(cols=2, rows=2))
        assert task.status == "complete", task.message
        assert task.headers["X-Piece-Count"] == "4"
        with zipfile.ZipFile(task.result_path) as zf:
            objs = [n for n in zf.namelist() if n.endswith(".obj")]
            assert len(objs) == 4
            assert "test_terrain_puzzle.3mf" in zf.namelist()
            pieces = [trimesh.load(io.BytesIO(zf.read(n)), file_type="obj", force="mesh")
                      for n in objs]
        assert all(p.is_watertight for p in pieces)
        os.unlink(task.result_path)

    def test_pieces_conserve_the_model(self):
        """Pieces add up to the whole terrain apart from the clearance gaps."""
        from app.server.core.export.export import _prepare_export_mesh
        from app.server.core.export.export_params import _parse_export_params

        data = _puzzle_request(cols=3, rows=2, height=60, width=90, clearance_mm=0.0,
                               corner_radius_mm=0.0, chamfer_mm=0.0, engrave_ids=False)
        whole = _prepare_export_mesh(_parse_export_params(data), data)
        task = _run(data)
        assert task.status == "complete", task.message
        with zipfile.ZipFile(task.result_path) as zf:
            vol = sum(trimesh.load(io.BytesIO(zf.read(n)), file_type="obj", force="mesh").volume
                      for n in zf.namelist() if n.endswith(".obj"))
        assert vol == pytest.approx(whole.volume, rel=1e-3)
        os.unlink(task.result_path)

    def test_too_many_pieces_fails(self):
        task = _run(_puzzle_request(cols=9, rows=8))
        assert task.status == "error"
        assert "64" in task.message

    def test_missing_dem_fails(self):
        data = _puzzle_request()
        data["dem_values"] = []
        assert _run(data).status == "error"

    def test_progress_updates(self):
        log = []
        task = ExportTask(task_id="t")
        original = task.update
        task.update = lambda pct, msg: (log.append(pct), original(pct, msg))
        generate_puzzle(_puzzle_request(), task)
        assert task.status == "complete"
        assert len(log) >= 3 and max(log) >= 80
        os.unlink(task.result_path)


class TestPuzzleRouter:
    # Export threads started here are drained by the autouse fixture in conftest.

    def test_puzzle_endpoint_returns_task_id(self, client):
        resp = client.post("/api/export/puzzle", json=_puzzle_request())
        assert resp.status_code == 200
        assert len(resp.json()["task_id"]) == 12

    def test_puzzle_via_start_endpoint(self, client):
        data = {**_puzzle_request(), "format": "puzzle"}
        resp = client.post("/api/export/start", json=data)
        assert resp.status_code == 200
        assert "task_id" in resp.json()


class TestPrintability:
    """FDM fit defaults: 0.45 mm clearance, 0.5 mm corner radius, 0.4 mm bottom chamfer."""

    def test_defaults_reach_the_cut(self):
        from app.server.core.export.export import puzzle_spec
        from app.server.core.export.puzzle import Heightfield

        z = np.full((61, 91), 6.0)
        hf = Heightfield(z_mm=z, mm_per_px=1.0, max_error=0.05)
        pieces, info = cut_pieces(puzzle_spec({"split_cols": 3, "split_rows": 2,
                                               "engrave_ids": False}), heightfield=hf)
        assert (info["clearance_mm"], info["corner_radius_mm"], info["chamfer_mm"]) == (
            DEFAULT_CLEARANCE_MM, CORNER_RADIUS_MM, CHAMFER_MM)
        assert info["volume"]["open_pieces"] == []
        for v, _ in pieces.values():   # the bevel pulls the bottom ring in by the chamfer
            v = np.asarray(v)
            bottom, mid = v[v[:, 2] < 1e-6], v[np.abs(v[:, 2] - CHAMFER_MM) < 1e-6]
            assert len(mid) and bottom[:, 0].min() > mid[:, 0].min() + CHAMFER_MM / 2

    def test_april_recipe_reaches_the_spec(self):
        """Region split group (classic knob, 0.3 clearance, no radius, no bevel) maps through."""
        from app.server.core.export.export import puzzle_spec

        spec = puzzle_spec({"split_cols": 3, "split_rows": 2, "knob_shape": "classic",
                            "clearance_mm": 0.3, "corner_radius_mm": 0.0, "chamfer_mm": 0.0})
        assert (spec["knob_shape"], spec["clearance_mm"],
                spec["corner_radius_mm"], spec["chamfer_mm"]) == ("classic", 0.3, 0.0, 0.0)

    def test_split_settings_defaults_match_the_cut(self):
        import inspect

        from app.server.core import defaults as r
        from app.session.terrain_session import TerrainSession  # noqa: F401
        src = inspect.getsource(r)
        assert '"knob_shape": "notched"' in src and '"chamfer_mm": 0.4' in src

    def test_zero_turns_them_off(self):
        from app.server.core.export.puzzle import Heightfield

        hf = Heightfield(z_mm=np.full((61, 91), 6.0), mm_per_px=1.0, max_error=0.05)
        pieces, _ = cut_pieces({"cols": 3, "rows": 2, "engrave": False, "clearance_mm": 0,
                                "corner_radius_mm": 0, "chamfer_mm": 0}, heightfield=hf)
        total = sum(trimesh.Trimesh(v, f).volume for v, f in pieces.values())
        assert total == pytest.approx(90 * 60 * 6.0, rel=1e-6)

    def test_notched_tab_spans_most_of_the_edge(self):
        edges = np.array([0.0, 100.0, 200.0])
        w, d = knob_size(edges, edges, {"knob_shape": "notched", "clearance_mm": 0.3})
        assert (round(w, 6), d) == (58.8, 15.0)
        w, d = knob_size(edges, edges, {"knob_shape": "dovetail"})
        assert (w, d) == (30.0, 15.0)
        # notched is the default
        assert knob_size(edges, edges, {}) == knob_size(edges, edges, {"knob_shape": "notched"})

    def test_legacy_defaults_to_the_april_2026_notch(self):
        edges = np.array([0.0, 200.0, 400.0])
        # make_puzzle_model(b=200, m=50, base_n=10): edge - 2 * 50 wide, 10 mm deep
        assert knob_size(edges, edges, {"knob_shape": "legacy"}) == (100.0, 10.0)
        # knob_width_mm is ignored; the margin and depth are honoured, depth capped
        assert knob_size(edges, edges, {"knob_shape": "legacy", "knob_width_mm": 80,
                                        "knob_margin_mm": 60, "knob_depth_mm": 12}) == (80.0, 12.0)
        assert knob_size(edges, edges, {"knob_shape": "legacy", "knob_depth_mm": 90})[1] == 30.0
        # a slot under 10 mm falls back to margin = piece / 4
        small = np.array([0.0, 100.0, 200.0])
        assert knob_size(small, small, {"knob_shape": "legacy"}) == (50.0, 10.0)

    def test_legacy_cut_leaves_only_the_tab_clearance(self):
        from app.server.core.export.puzzle import Heightfield

        # columns 200 mm, rows 180 mm (z_mm rows are y)
        hf = Heightfield(z_mm=np.full((361, 401), 6.0), mm_per_px=1.0, max_error=0.05)
        pieces, info = cut_pieces({"cols": 2, "rows": 2, "engrave": False, "knob_shape": "legacy",
                                   "clearance_mm": 0.4, "corner_radius_mm": 0,
                                   "chamfer_mm": 0}, heightfield=hf)
        assert (info["knob_shape"], info["knob_width_mm"], info["knob_depth_mm"]) ==             ("legacy", 80.0, 10.0)
        assert len(pieces) == 4
        total = sum(trimesh.Trimesh(v, f).volume for v, f in pieces.values())
        # 4 tabs, each 0.4 mm narrower on both sides than its 10 mm deep slot
        assert total == pytest.approx((400 * 360 - 4 * 2 * 0.4 * 10) * 6.0, rel=1e-6)

    @pytest.mark.parametrize("shape", ["dovetail", "classic", "rectangular", "notched",
                                       "legacy"])
    def test_fit_test_coupon_is_one_closed_joint_per_clearance(self, shape):
        mesh = fit_test_mesh({"knob_shape": shape})
        bodies = mesh.split(only_watertight=True)
        assert len(bodies) == 2 * len(FIT_TEST_CLEARANCES_MM)
        assert mesh.extents[0] < 220 and mesh.extents[1] < 220     # one Ender bed

    def test_fit_test_endpoint_returns_an_stl(self, client):
        r = client.post("/api/export/fit-test", json={"knob_shape": "notched"})
        assert r.status_code == 200
        mesh = trimesh.load(io.BytesIO(r.content), file_type="stl")
        assert len(mesh.split(only_watertight=True)) == 2 * len(FIT_TEST_CLEARANCES_MM)


def test_volume_check_reports_kept_fraction_and_open_pieces():
    from app.server.core.export.puzzle import Heightfield, volume_check

    box = trimesh.creation.box(extents=(10.0, 10.0, 2.0))
    half = trimesh.creation.box(extents=(5.0, 10.0, 2.0))
    ok = volume_check({"a": (half.vertices, half.faces), "b": (half.vertices, half.faces)},
                      mesh=box)
    assert ok["kept"] == pytest.approx(1.0) and ok["open_pieces"] == []
    holed = volume_check({"a": (half.vertices, half.faces[:-1])}, mesh=box)
    assert holed["open_pieces"] == ["a"] and holed["kept"] < 0.99
    hf = Heightfield(np.full((11, 11), 2.0), 1.0, 0.01)   # 10 x 10 mm, 2 mm tall
    assert volume_check({"a": (box.vertices, box.faces)}, heightfield=hf)["kept"] == pytest.approx(1.0)


class TestTabsPerEdge:
    def test_cell_size_decides_notched(self):
        edges = np.linspace(0, 240, 3)                       # 120 mm cells
        assert tabs_per_edge(edges, edges, {}) == 2
        narrow = np.linspace(0, 238, 3)                      # 119 mm
        assert tabs_per_edge(narrow, edges, {}) == 1

    def test_100_mm_cells_stay_single(self):
        edges = np.linspace(0, 200, 3)
        assert tabs_per_edge(edges, edges, {}) == 1
        assert knob_size(edges, edges, {"clearance_mm": 0.45})[0] == pytest.approx(
            0.9 * 100 - 2 * 15 - 1.8)

    def test_override_and_other_shapes(self):
        edges = np.linspace(0, 200, 3)
        assert tabs_per_edge(edges, edges, {"tabs_per_edge": 3}) == 3
        assert tabs_per_edge(edges, edges, {"tabs_per_edge": 9}) == 4
        big = np.linspace(0, 600, 4)
        assert tabs_per_edge(big, big, {"tabs_per_edge": 1}) == 1
        for shape in ("dovetail", "classic", "rectangular", "legacy"):
            assert tabs_per_edge(big, big, {"knob_shape": shape, "tabs_per_edge": 3}) == 1
            assert tabs_per_edge(big, big, {"knob_shape": shape}) == 1

    def test_cut_conserves_volume_with_two_tabs(self):
        from app.server.core.export.puzzle import Heightfield

        z = 5.0 + np.add.outer(np.sin(np.arange(161) / 17.0), np.cos(np.arange(161) / 13.0))
        hf = Heightfield(z_mm=z, mm_per_px=1.0, max_error=0.05)    # 160 x 160 mm
        spec = {"cols": 2, "rows": 2, "clearance_mm": 0.0, "corner_radius_mm": 0.0,
                "chamfer_mm": 0.0, "engrave": False, "tabs_per_edge": 2,
                "knob_width_mm": 20.0, "knob_depth_mm": 10.0}
        pieces, info = cut_pieces(spec, heightfield=hf)
        assert info["tabs_per_edge"] == 2
        assert len(pieces) == 4
        assert info["volume"]["kept"] == pytest.approx(1.0, rel=1e-3)
        assert not info["volume"]["open_pieces"]


class TestTwoTabsBooleanPath:
    """Two tabs per edge on the boolean path (finished city meshes with buildings)."""

    @staticmethod
    def _model():
        m = trimesh.creation.box(extents=(260.0, 260.0, 10.0))
        m.apply_translation(-m.bounds[0])
        return m

    @staticmethod
    def _cut(n):
        spec = {"cols": 2, "rows": 2, "method": "boolean", "tabs_per_edge": n,
                "engrave": False}
        return cut_pieces(spec, mesh=TestTwoTabsBooleanPath._model())

    @staticmethod
    def _tongues(piece, axis):
        """Tongues of a piece beyond the 130 mm cell line along ``axis`` (0 = x, 1 = y)."""
        import shapely

        v, f = piece
        sec = trimesh.Trimesh(v, f).section(plane_origin=[0, 0, 5.0], plane_normal=[0, 0, 1])
        poly = shapely.Polygon(sec.discrete[0][:, :2])
        lo = [-1e3, -1e3]
        hi = [1e3, 1e3]
        lo[axis] = 133.0
        return len(shapely.get_parts(poly.intersection(shapely.box(*lo, *hi))))

    def test_two_tongues_per_edge_and_volume_kept(self):
        pieces, info = self._cut(2)
        assert info["method"] == "boolean" and info["tabs_per_edge"] == 2
        assert len(pieces) == 4
        assert all(trimesh.Trimesh(v, f).is_watertight for v, f in pieces.values())
        assert not info["volume"]["open_pieces"]
        assert info["volume"]["kept"] == pytest.approx(1.0, abs=0.01)   # clearance + chamfer
        total = sum(trimesh.Trimesh(v, f).volume for v, f in pieces.values())
        assert total == pytest.approx(info["volume"]["pieces_mm3"], rel=1e-6)
        # r0c0 is the corner piece: two tongues out of its +x edge and two out of its +y edge
        assert self._tongues(pieces["r0c0"], 0) == 2
        assert self._tongues(pieces["r0c0"], 1) == 2
        b = trimesh.Trimesh(*pieces["r0c0"]).bounds
        assert b[1][0] > 130.0 + 0.5 * info["knob_depth_mm"]       # tongue depth shows

    def test_outline_differs_from_one_tab(self):
        p1, i1 = self._cut(1)
        p2, i2 = self._cut(2)
        assert (i1["tabs_per_edge"], i2["tabs_per_edge"]) == (1, 2)
        assert self._tongues(p1["r0c0"], 0) == 1
        v1 = trimesh.Trimesh(*p1["r0c0"]).volume
        v2 = trimesh.Trimesh(*p2["r0c0"]).volume
        assert abs(v1 - v2) > 1000.0                               # different footprint


def test_recipe_keeps_tabs_per_edge():
    """The recipe stores the request's settings verbatim, nested puzzle spec included."""
    from app.server.core.export.export_params import ExportContext
    from app.server.core.export.recipe import build_recipe, recipe_bytes

    data = _puzzle_request(puzzle={"cols": 2, "rows": 2, "tabs_per_edge": 2}, tabs_per_edge=2)
    ctx = ExportContext.from_request(data)
    recipe = json.loads(recipe_bytes(build_recipe(data, ctx, "puzzle")))
    assert recipe["settings"]["puzzle"]["tabs_per_edge"] == 2
    assert recipe["settings"]["tabs_per_edge"] == 2


def test_flat_tabs_per_edge_reaches_the_puzzle_spec():
    from app.server.core.export.export import puzzle_spec
    assert puzzle_spec({"knob_shape": "notched", "tabs_per_edge": 1})["tabs_per_edge"] == 1


def test_uncut_axis_does_not_limit_the_tab_depth():
    import numpy as np

    from app.server.core.export.puzzle import fit_depth
    spec = {"piece_mm": 215}
    # 210 mm uncut in x, two 200 mm cells in y: room comes from y only (15 mm)
    assert fit_depth(np.array([0.0, 210.0]), np.array([0.0, 200.0, 400.0]), spec) == 15.0
    assert fit_depth(np.array([0.0, 210.0]), np.array([0.0, 200.0]), spec) == float("inf")
