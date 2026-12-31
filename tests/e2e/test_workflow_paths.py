"""E2E coverage for workflow paths the other files skip: region persistence, DEM source
switching, 3MF and puzzle downloads, recipe import and the city size gate.

Everything runs against the hermetic server of conftest.py (seeded temp database, no network).
The DEM comes from MAP2STL_TEST_MODE's deterministic gradient.
"""

from __future__ import annotations

import json

from app.server.core.export.recipe import SCHEMA

from .test_export_pipeline import _open_extrude_export_subtab, _select_region_and_load_dem


def _wait_ready(page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function(
        "() => !!window.appState && typeof window.selectCoordinate === 'function'", timeout=10_000)
    page.locator("span.coordinate-item-name").first.wait_for(state="visible", timeout=10_000)


def test_created_region_and_settings_survive_reload(strict_page, live_server_url):
    """Create a region and save settings through the API; after a reload the region is listed
    in the sidebar and its settings come back unchanged."""
    page = strict_page
    name = "E2E Persist Probe"
    body = {"name": name, "label": "E2E", "north": 10.5, "south": 10.0, "east": 20.5, "west": 20.0}
    assert page.request.post(f"{live_server_url}/api/regions", data=body).status == 201
    settings = {"dem": {"dim": 321, "dem_source": "COP_AWS"}, "view": {"colormap": "viridis"}}
    assert page.request.put(f"{live_server_url}/api/regions/{name}/settings", data=settings).ok

    _wait_ready(page, live_server_url)
    names = page.evaluate("() => (window.getCoordinatesData?.()||[]).map(r => r.name)")
    assert name in names, "region missing from the sidebar list after reload"
    saved = page.request.get(f"{live_server_url}/api/regions/{name}/settings").json()["settings"]
    assert saved["dem"]["dim"] == 321 and saved["view"]["colormap"] == "viridis"

    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => (window.getCoordinatesData?.()||[]).length > 0", timeout=10_000)
    assert page.evaluate(
        "(n) => (window.getCoordinatesData?.()||[]).some(r => r.name === n)", name)
    assert page.request.get(f"{live_server_url}/api/regions/{name}/settings").json()["settings"] == saved


def test_dem_source_dropdown_lists_copernicus_and_switch_requests_it(
        strict_page, live_server_url_testmode):
    """The Source dropdown offers the free Copernicus DEM, and reloading terrain after choosing
    it asks the server for dem_source=COP_AWS."""
    page = strict_page
    _select_region_and_load_dem(page, live_server_url_testmode)
    select = page.locator("#paramDemSource")  # lives in a collapsed panel: drive it by script
    labels = select.locator("option").all_inner_texts()
    assert "Copernicus DEM 30/90 m (free, no key)" in labels, labels

    # Any other enabled source (test mode has no key, so the OpenTopography ones are disabled).
    other = next(v for v in select.locator("option:not([disabled])").evaluate_all(
        "els => els.map(e => e.value)") if v and v != "COP_AWS")
    pick = """(v) => { const s = document.getElementById('paramDemSource'); s.value = v;
                       s.dispatchEvent(new Event('change', { bubbles: true })); }"""
    page.evaluate(pick, other)  # start elsewhere so the switch is a real change
    page.evaluate(pick, "COP_AWS")
    with page.expect_request(
            lambda r: "/api/terrain/dem" in r.url and "dem_source=COP_AWS" in r.url,
            timeout=20_000):
        page.get_by_role("button", name="Reload terrain").click()


def test_extrude_tab_exports_3mf(strict_page, live_server_url_testmode, tmp_path):
    """The Extrude tab's Download button (3MF is the default format) yields a non-empty file."""
    page = strict_page
    _select_region_and_load_dem(page, live_server_url_testmode)
    _open_extrude_export_subtab(page)
    # A region may open with "Split into pieces" on, which turns the button into a puzzle zip.
    page.get_by_role("radio", name="Pieces", exact=True).click()
    page.get_by_role("switch", name="Split into pieces").uncheck()
    page.get_by_role("radio", name="Model", exact=True).click()
    page.get_by_role("radio", name="3MF", exact=True).click()
    with page.expect_download(timeout=60_000) as dl_info:
        page.locator("#modelDownloadBtn").click()
    download = dl_info.value
    assert download.suggested_filename.lower().endswith(".3mf"), download.suggested_filename
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    assert saved.stat().st_size > 0, "3MF export produced an empty file"


def test_split_into_pieces_downloads_a_puzzle_zip(strict_page, live_server_url_testmode):
    """Pieces view: switching 'Split into pieces' on turns the Download button into the
    puzzle zip, and the download is a non-empty archive."""
    page = strict_page
    _select_region_and_load_dem(page, live_server_url_testmode)
    _open_extrude_export_subtab(page)
    page.get_by_role("radio", name="Pieces", exact=True).click()
    page.get_by_role("switch", name="Split into pieces").check()
    btn = page.locator("#modelDownloadBtn")
    btn.wait_for(state="visible", timeout=10_000)
    assert "puzzle" in btn.inner_text().lower(), btn.inner_text()
    with page.expect_download(timeout=120_000) as dl_info:
        btn.click()
    download = dl_info.value
    path = download.path()
    assert path is not None and path.stat().st_size > 0, "puzzle export produced an empty file"
    with open(path, "rb") as fh:
        assert fh.read(2) == b"PK", "puzzle download is not a zip archive"


def test_recreate_from_export_creates_region_and_opens_extrude(
        strict_page, live_server_url, tmp_path):
    """'Recreate from export...' reads a recipe .json, shows what it will apply, and 'Open in
    Extrude' creates the missing region, selects it and applies the recipe settings."""
    page = strict_page
    name = "E2E Recipe Region"
    recipe = {
        "schema": SCHEMA, "app": "map2stl",
        "region": {"name": name, "bbox": {"north": 55.5, "south": 55.0, "east": 12.5, "west": 12.0}},
        "cut": None, "settings": {"dem": {"dim": 222}}, "export": {},
    }
    f = tmp_path / "recipe.json"
    f.write_text(json.dumps(recipe), encoding="utf-8")

    _wait_ready(page, live_server_url)
    page.locator("#tabExtrude").click()
    page.locator("#recipeImportBtn").wait_for(state="visible", timeout=10_000)
    page.locator("input[type=file][accept*='.3mf']").set_input_files(str(f))
    dialog = page.get_by_role("dialog", name="Recreate from export")
    dialog.wait_for(state="visible", timeout=10_000)
    assert name in dialog.inner_text()
    dialog.get_by_role("button", name="Open in Extrude").click()
    dialog.wait_for(state="hidden", timeout=15_000)

    page.wait_for_function(
        "(n) => window.appState?.selectedRegion?.name === n", arg=name, timeout=15_000)
    names = page.evaluate("() => (window.getCoordinatesData?.()||[]).map(r => r.name)")
    assert name in names


def test_city_build_size_gate_and_clean_cancel(strict_page, live_server_url):
    """A real city build needs Overpass (network), so it is not started here. What runs
    offline: the server refuses a region over the size limit with a clear 4xx error, and
    cancelling or polling an unknown task answers 404 instead of crashing."""
    page = strict_page
    page.goto(live_server_url, wait_until="domcontentloaded")
    big = {"north": 41.0, "south": 40.0, "east": -104.0, "west": -105.0, "layers": ["buildings"]}
    resp = page.request.post(f"{live_server_url}/api/cities/start", data=big)
    assert 400 <= resp.status < 500, resp.status
    assert "error" in resp.json() or "detail" in resp.json()
    for verb, path in (("post", "cancel"), ("get", "status"), ("get", "result")):
        r = getattr(page.request, verb)(f"{live_server_url}/api/cities/{path}/does-not-exist")
        assert r.status == 404, (path, r.status)
