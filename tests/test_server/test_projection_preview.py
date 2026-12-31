"""GET /api/terrain/projection-preview: Edit's cached DEM in every projection (F-PROJCOMPARE)."""

import io

import numpy as np
import pytest
from PIL import Image

from app.defaults import region_defaults
from app.server.core.dem import projection_preview as pp
from app.server.core.dem.dem_cache import dem_cache_key
from app.server.core.storage.cache import write_array_cache

BOX = {"north": 34.0, "south": 13.0, "east": -84.0, "west": -118.5}
ALL = ["none", "cosine", "mercator", "equal_area", "equidistant", "lambert",
       "sinusoidal", "miller", "gall", "laea", "lcc"]
URL = "/api/terrain/projection-preview"


@pytest.fixture
def region(client):
    assert client.post("/api/regions", json={"name": "Mex", **BOX}).status_code == 201
    pp.clear_cache()
    return "Mex"


def _cache_dem(current="laea", maintain=None):
    d = region_defaults()
    key = dem_cache_key(BOX["north"], BOX["south"], BOX["east"], BOX["west"],
                        {**d["dem"], "projection": current,
                         "maintain_dimensions": d["projection"]["maintain_dimensions"] if maintain is None else maintain})
    yy, xx = np.mgrid[0:120, 0:180]
    dem = (1500 * np.exp(-(((xx - 90) / 30) ** 2 + ((yy - 60) / 25) ** 2)) - 200).astype(np.float32)
    write_array_cache("dem", key, {"dem": dem}, {})
    return key


def _set_projection(client, region, projection):
    r = client.put(f"/api/regions/{region}/settings", json={"projection": {"projection": projection}})
    assert r.status_code == 200


def test_unknown_region_is_404(client):
    assert client.get(URL, params={"region": "nope", "projection": "laea"}).status_code == 404


def test_region_without_cached_dem_is_409_and_nothing_is_fetched(client, region, monkeypatch):
    import geo2stl.dem as dem_mod
    monkeypatch.setattr(dem_mod, "fetch_dem", lambda *a, **k: pytest.fail("the preview must not fetch"))
    r = client.get(URL, params={"region": region, "projection": "laea"})
    assert r.status_code == 409
    assert "Edit" in r.json()["error"]


def test_unknown_projection_is_422(client, region):
    _cache_dem()
    assert client.get(URL, params={"region": region, "projection": "bogus"}).status_code == 422


def test_width_is_bounded(client, region):
    assert client.get(URL, params={"region": region, "projection": "laea", "width": 5}).status_code == 422


@pytest.mark.parametrize("projection", ALL)
def test_every_projection_renders_a_png_with_numbers(client, region, projection):
    _set_projection(client, region, "laea")
    _cache_dem("laea")
    r = client.get(URL, params={"region": region, "projection": projection, "width": 200})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(r.content))
    assert img.mode == "RGBA" and max(img.size) == 200
    aspect = float(r.headers["x-aspect"])
    assert img.size[0] / img.size[1] == pytest.approx(aspect, rel=0.02)
    for h in ("x-scale-error-max", "x-area-error-max", "x-print-width-mm", "x-print-height-mm"):
        assert float(r.headers[h]) >= 0
    assert r.headers["cache-control"] == "private, max-age=300"
    assert r.headers["etag"].startswith('"')


def test_print_sizes_share_one_scale(client, region):
    _set_projection(client, region, "laea")
    _cache_dem("laea")
    out = {p: client.get(URL, params={"region": region, "projection": p, "width": 200}) for p in ("laea", "mercator")}
    cur = out["laea"].headers
    # The current projection prints at the region's export width (cols x mm_per_pixel).
    d = region_defaults()
    from geo2stl.projections import projected_shape
    cols = projected_shape((34.0, 13.0, -84.0, -118.5), "laea", d["dem"]["dim"], False)[1]
    assert float(cur["x-print-width-mm"]) == pytest.approx(cols * d["export"]["mm_per_pixel"], rel=1e-3)
    # Same mm per unit of projected extent: width / height tracks the aspect for both.
    for r in out.values():
        w, h = float(r.headers["x-print-width-mm"]), float(r.headers["x-print-height-mm"])
        assert w / h == pytest.approx(float(r.headers["x-aspect"]), rel=1e-2)


def test_equal_area_has_no_area_error_and_mercator_does(client, region):
    _cache_dem("cosine")
    ea = client.get(URL, params={"region": region, "projection": "equal_area", "width": 120})
    mer = client.get(URL, params={"region": region, "projection": "mercator", "width": 120})
    assert float(ea.headers["x-area-error-max"]) < 1e-3
    assert float(mer.headers["x-area-error-max"]) > 0.3


def test_etag_gives_304_and_changes_with_projection_and_width(client, region):
    _cache_dem("cosine")
    a = client.get(URL, params={"region": region, "projection": "laea", "width": 120})
    again = client.get(URL, params={"region": region, "projection": "laea", "width": 120},
                       headers={"If-None-Match": a.headers["etag"]})
    assert again.status_code == 304
    b = client.get(URL, params={"region": region, "projection": "lcc", "width": 120})
    c = client.get(URL, params={"region": region, "projection": "laea", "width": 130})
    assert len({a.headers["etag"], b.headers["etag"], c.headers["etag"]}) == 3


def test_renders_are_cached_in_memory(client, region, monkeypatch):
    _cache_dem("cosine")
    calls = []
    real = pp.project_coordinates
    monkeypatch.setattr(pp, "project_coordinates", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    for _ in range(2):
        assert client.get(URL, params={"region": region, "projection": "gall", "width": 100}).status_code == 200
    assert len(calls) == 1


def test_current_print_width_follows_the_saved_model_size(client, region):
    """Export width is cols x export.mm_per_pixel; a saved 0.25 mm/px prints a quarter as wide."""
    from geo2stl.projections import projected_shape
    assert client.put(f"/api/regions/{region}/settings", json={
        "projection": {"projection": "laea"}, "export": {"mm_per_pixel": 0.25}}).status_code == 200
    _cache_dem("laea")
    pp.clear_cache()
    r = client.get(URL, params={"region": region, "projection": "laea", "width": 200})
    cols = projected_shape((34.0, 13.0, -84.0, -118.5), "laea", region_defaults()["dem"]["dim"], False)[1]
    assert float(r.headers["x-print-width-mm"]) == pytest.approx(cols * 0.25, rel=1e-3)


@pytest.mark.parametrize("maintain", [True, False])
def test_saved_maintain_dimensions_reaches_shape_and_render(client, region, monkeypatch, maintain):
    """The region's saved flag sizes the current projection and is passed to the render."""
    from geo2stl.projections import projected_shape
    r = client.put(f"/api/regions/{region}/settings",
                   json={"projection": {"projection": "mercator", "maintain_dimensions": maintain}})
    assert r.status_code == 200
    _cache_dem("mercator", maintain)
    seen = {}
    real = pp.render_preview

    def spy(*args, **kw):
        seen["args"] = args
        return real(*args, **kw)

    import app.server.routers._terrain.projection_preview as route
    monkeypatch.setattr(route, "render_preview", spy)
    out = client.get(URL, params={"region": region, "projection": "mercator", "width": 120})
    assert out.status_code == 200
    d = region_defaults()
    cols = projected_shape((34.0, 13.0, -84.0, -118.5), "mercator", d["dem"]["dim"], maintain)[1]
    assert seen["args"][4] == pytest.approx(cols * d["export"]["mm_per_pixel"])
    assert seen["args"][-1] is maintain
