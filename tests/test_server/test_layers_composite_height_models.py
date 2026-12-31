"""Payloads of ``/api/layers/mesh/*``, ``/api/composite/*`` and ``/api/height/*`` fit their models
(F-APICONTRACT 9d). ``extra="allow"`` stays: the tests check no field is missing from a model."""

from __future__ import annotations

import numpy as np
import pytest
from test_mesh_import import _BBOX, _HTTP_RES_M, _box_stl_bytes, _redirect_cache  # noqa: F401  (fixtures)

from app.api_models import composite as cm
from app.api_models import height as hm
from app.api_models import layers as lm
from app.server.routers import height as height_router
from city2stl.height import HeightResult


def test_mesh_upload_heightmap_register_delete_payloads(client, _box_stl_bytes):  # noqa: F811
    up = client.post("/api/layers/mesh/upload",
                     files={"file": ("box.stl", _box_stl_bytes, "application/octet-stream")}).json()
    assert not lm.MeshUploaded.model_validate(up).model_extra
    uid = up["upload_id"]
    hm_body = client.post(f"/api/layers/mesh/{uid}/heightmap",
                          json={**_BBOX, "resolution_m": _HTTP_RES_M, "up_axis": "z", "infill": "none"}).json()
    assert not lm.MeshHeightmap.model_validate(hm_body).model_extra
    h, w = hm_body["dimensions"]
    pairs = {"point_pairs": [{"ref_x": 0, "ref_y": 0, "mesh_x": 0, "mesh_y": 0},
                             {"ref_x": 100, "ref_y": 0, "mesh_x": w, "mesh_y": 0},
                             {"ref_x": 0, "ref_y": 100, "mesh_x": 0, "mesh_y": h}],
             "ref_width": 100, "ref_height": 100, "mesh_width": w, "mesh_height": h}
    reg = client.post(f"/api/layers/mesh/{uid}/register", json=pairs).json()
    assert not lm.MeshRegistered.model_validate(reg).model_extra
    assert not lm.MeshDeleted.model_validate(client.delete(f"/api/layers/mesh/{uid}").json()).model_extra


def test_mesh_library_without_a_folder_is_configured_false(client, monkeypatch):
    from app.server.core.registration import mesh_import

    def none():
        raise mesh_import.MeshImportError("no library")

    monkeypatch.setattr(mesh_import, "list_library", none)
    lib = lm.MeshLibrary.model_validate(client.get("/api/layers/mesh/library").json())
    assert lib.configured is False and lib.note == "no library" and lib.cities == []


def test_mesh_library_listing_and_auto_register_models():
    lib = lm.MeshLibrary.model_validate({"cities": [{"city": "A", "files": [
        {"rel_path": "A/x.stl", "filename": "x.stl", "size_bytes": 5, "location": None}]}], "configured": True})
    assert lib.cities[0].files[0].filename == "x.stl"
    failed = lm.MeshAutoRegistered.model_validate({
        "status": "geocode_failed", "city_name": None, "bbox": None, "confidence": None,
        "footprint_iou": None, "rmse_m": None, "scores": None, "report_url": None, "report_dir": None})
    assert not failed.model_extra


def test_composite_city_raster_payload(client):
    r = client.post("/api/composite/city-raster", json={
        "north": 39.960, "south": 39.950, "east": -75.140, "west": -75.170, "width": 8, "height": 8}).json()
    assert not cm.CompositeCityRaster.model_validate(r).model_extra


def test_dem_merge_payload_and_errors(client):
    bbox = {"north": 39.96, "south": 39.95, "east": -75.14, "west": -75.17}
    layer = {"source": "local", "blend_mode": "base", "weight": 1.0, "label": "base"}
    r = client.post("/api/composite/dem-merge", json={"bbox": bbox, "dim": 64, "layers": [layer]})
    assert r.status_code == 200
    assert not cm.DemMerge.model_validate(r.json()).model_extra
    empty = client.post("/api/composite/dem-merge", json={"bbox": bbox, "dim": 64, "layers": []})
    assert empty.status_code == 422 and empty.json() == {"error": "At least one layer required"}


def test_height_payloads(client, monkeypatch):
    box = {"north": 37.19, "south": 37.16, "east": -3.58, "west": -3.63}
    src = client.post("/api/height/sources", json=box).json()
    assert not hm.HeightSourcesResponse.model_validate(src).model_extra

    class Provider:
        name = "fake"

        def fetch_heights(self, bbox, dim):
            return HeightResult(raster=np.full(dim, 12.0, dtype=np.float32),
                                confidence=np.full(dim, 0.5, dtype=np.float32),
                                source_name="fake", resolution_m=10.0)

    monkeypatch.setattr(height_router, "select_providers", lambda bbox, names: ([Provider()], []))
    r = client.post("/api/height/fetch", json={**box, "width": 8, "height": 8}).json()
    parsed = hm.HeightFetch.model_validate(r)
    assert not parsed.model_extra and not parsed.stats.model_extra
    assert list(r) == list(hm.HeightFetch.model_fields)           # same key order as before
    assert parsed.stats.providers_used == ["fake"]


@pytest.mark.parametrize("path, status, op", [
    ("/api/layers/mesh/upload", "413", "post"),
    ("/api/composite/dem-merge", "422", "post"),
    ("/api/height/fetch", "502", "post"),
])
def test_schema_declares_error_responses(client, path, status, op):
    assert status in client.get("/openapi.json").json()["paths"][path][op]["responses"]
