"""F-CUT: recipe build / load / embed (core/export/recipe.py) and POST /api/recipes/import."""

import base64
import json
import zipfile

import numpy as np
import pytest

from app.server.core.export.export_params import ExportContext
from app.server.core.export.recipe import (
    RECIPE_PATH_IN_3MF,
    build_recipe,
    embed_in_3mf,
    load_recipe,
    recipe_header,
)

REGION = {"north": 37.2, "south": 37.0, "east": -3.5, "west": -3.7}
CUT = {"id": "c1", "name": "Alhambra", "shape": {"type": "rect", "north": 37.15,
                                                 "south": 37.05, "east": -3.55, "west": -3.65}}


def _data(cut=True):
    h = w = 40
    d = {"dem_values": np.arange(h * w, dtype=float).tolist(), "height": h, "width": w,
         "bbox": REGION, "name": "Granada", "mm_per_pixel": 1.0, "model_height": 12}
    if cut:
        d["cut"] = CUT
    return d


def _recipe(cut=True):
    d = _data(cut)
    return build_recipe(d, ExportContext.from_request(d), "3mf", z_mm=9.0)


def test_build_fields():
    r = _recipe()
    assert r["schema"] == 1 and r["cut"]["name"] == "Alhambra"
    assert r["region"] == {"name": "Granada", "bbox": REGION}
    assert r["export"]["format"] == "3mf" and r["export"]["size_mm"][2] == 9.0
    assert "dem_values" not in r["settings"] and r["settings"]["model_height"] == 12
    assert _recipe(cut=False)["cut"] is None


def test_json_roundtrip_ignores_unknown_keys():
    r = _recipe()
    r["future"] = 1
    got = load_recipe(json.dumps(r).encode(), "x.json")
    assert "future" not in got and got["cut"] == r["cut"] and got["region"] == r["region"]


def test_3mf_roundtrip(tmp_path):
    from numpy2stl import write3MF
    path = str(tmp_path / "m.3mf")
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    f = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]])
    write3MF(path, {"m": (v, f)})
    r = _recipe()
    embed_in_3mf(path, r)
    with zipfile.ZipFile(path) as zf:
        assert zf.testzip() is None and "3D/3dmodel.model" in zf.namelist()
        assert 'Extension="json"' in zf.read("[Content_Types].xml").decode()
        assert RECIPE_PATH_IN_3MF in zf.namelist()
    assert load_recipe(open(path, "rb").read(), "m.3mf")["cut"] == r["cut"]
    embed_in_3mf(path, r)   # twice: still one entry
    with zipfile.ZipFile(path) as zf:
        assert zf.namelist().count(RECIPE_PATH_IN_3MF) == 1


def test_header_is_base64url_json():
    r = _recipe()
    raw = recipe_header(r)["X-Recipe"]
    assert json.loads(base64.urlsafe_b64decode(raw))["schema"] == 1


@pytest.mark.parametrize("payload,fn", [
    (b"not json", "a.json"), (b'{"schema": 2, "region": {}}', "a.json"),
    (b'{"schema": 1}', "a.json"), (b"PK\x03\x04junk", "a.3mf")])
def test_load_rejects(payload, fn):
    with pytest.raises(ValueError):
        load_recipe(payload, fn)


def test_import_route(client):
    good = json.dumps(_recipe()).encode()
    r = client.post("/api/recipes/import", files={"file": ("r.json", good)})
    assert r.status_code == 200 and r.json()["recipe"]["cut"]["id"] == "c1"
    bad = client.post("/api/recipes/import", files={"file": ("r.json", b'{"schema": 9}')})
    assert bad.status_code == 400 and "schema" in bad.json()["error"]


def test_sync_export_carries_recipe(client):
    r = client.post("/api/export/stl", json=_data())
    assert r.status_code == 200
    rec = json.loads(base64.urlsafe_b64decode(r.headers["X-Recipe"]))
    assert rec["cut"]["name"] == "Alhambra"
    assert "Granada_Alhambra" in r.headers["content-disposition"]
    assert "X-Recipe" in r.headers["access-control-expose-headers"]
    whole = client.post("/api/export/stl", json=_data(cut=False))
    def width_mm(resp):
        tri = np.frombuffer(resp.content[84:], dtype=np.dtype(
            [("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
        return float(tri["v"][..., 0].max() - tri["v"][..., 0].min())
    assert width_mm(r) < 0.7 * width_mm(whole)
    bad = client.post("/api/export/stl", json={**_data(), "cut": {**CUT, "shape": {
        **CUT["shape"], "north": 50.0}}})
    assert bad.status_code == 400
