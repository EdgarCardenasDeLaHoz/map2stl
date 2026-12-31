# F-DEFAULTS — Setting defaults owned by the server

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batches 4-5, steps 2-9; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: region setting defaults (DEM, projection, view, water, export, split, city, hydrology) are written out in at least four places that have already drifted apart, so the same region starts differently in the browser, the SDK and a bare API call. This plan moves them into one server module served by `GET /api/settings/default`, makes the SDK and the browser read it, and leaves the request parsers to fill gaps from the same module.

## Evidence

Line numbers drift; resolve each item by symbol.

### Copies of the grouped defaults

| Where | Read by |
|---|---|
| `app/server/routers/settings.py::_default_region_settings` | browser, via `GET /api/settings/default` (`app/client/static/js/modules/core/api.js` `settings.default`, merged in `app/client/static/js/modules/ui/presets.js::loadAndApplyRegionSettings`) |
| `app/session/_terrain_session/_constants.py::_DEFAULT_SETTINGS`, `::default_settings` | SDK (`app/session/terrain_session.py`, `app/session/_terrain_session/_regions.py`) |
| `app/client/static/js/modules/ui/presets.js::collectAllSettings` | browser: every field has a hard-coded fallback (`_int('paramDim', 600)`, `_flt('paramDepthScale', 0.5)`, ...) and the HTML inputs carry `value=` attributes |
| `app/server/core/dem/dem_cache.py::DEM_SETTING_DEFAULTS` | DEM cache key and `::normalize_dem_settings` (writer `routers/_terrain/dem.py`, reader `core/export/export_params.py`) |
| `app/server/core/export/export_params.py::ExportContext.from_request` | mesh export: `data.get("model_height", 20)`, `data.get("base_height", 5)`, `median_size` 3, `z_mode` "auto", `mm_per_pixel` 1.0 |
| `app/server/core/export/city_model_task.py::normalize_request` | city export: `model_height` 30.0 |

### Drift already present

| Key | Server route | SDK `_DEFAULT_SETTINGS` | Other |
|---|---|---|---|
| `dem.dim` | 600 | 800 | `DEM_SETTING_DEFAULTS` 600, client fallback 600 |
| `projection.projection` | `cosine` | `none` | client fallback `none` |
| `view.gridlines_show` / `gridlines_count` | true / 10 | false / 5 | client true / 10 |
| `export.model_height` / `base_height` | 30 / 10 | 30 / 10 | `export_params` fallback 20 / 5 |
| `export.mm_per_pixel`, `z_mode`, `median_size` | absent | 1.0, auto, 3 | read by `export_params` |
| `export.floor_val`, `puzzle_z` | present | absent | client reads both |
| `hydrology` | `width_scale` | `width_factor`, `scale_m`, `depression_m`, `order_exponent` | server hydrology route reads both names |
| `city.panorama_heights` | absent | auto | read by city routes |
| `city.roof_shapes`, `reference_landmarks`, `esa`, `cuts` groups | present | absent | |

### DEM source default

The logic lives once, in `geo2stl/dem.py::default_dem_source` (with `::regional_dem_source` for a box). It is called from four wrappers: `app/server/core/dem/dem_cache.py::default_source`, `app/server/routers/settings.py::_default_dem_source` (with the box), `app/server/routers/_terrain/layers.py` (the `/api/terrain/sources` handler, `default_source` field, passes an ignored `h5_available`), and `app/session/_terrain_session/_constants.py::default_settings`. Literal `"COP_AWS"` placeholders sit in `DEM_SETTING_DEFAULTS` and `_DEFAULT_SETTINGS`. The browser picks the form value, else `appState.defaultDemSource` (`app/client/static/js/modules/dem/dem-source.js::selectedDemSource`, filled by `dem-main.js` from `/api/terrain/sources`), which has no box, so it can differ from the box-aware default in `/api/settings/default`.

## Design

- New `app/defaults.py`: `REGION_DEFAULTS` (one static nested dict, the union of the keys above with the values decided in step 1) and `region_defaults(bbox=None, model_height=None) -> dict` (deep copy, `dem.dem_source` resolved by `geo2stl.dem.default_dem_source`). `dem_source` in the static dict is `None`.
- `GET /api/settings/default` returns `region_defaults(...)`; unchanged shape, plus any new keys.
- Request parsers read missing fields from `REGION_DEFAULTS` instead of literals.
- `DEM_SETTING_DEFAULTS` is built from `REGION_DEFAULTS["dem"]` and `["projection"]["maintain_dimensions"]`. Its values must not change, or every DEM cache key changes: a test pins them.
- SDK: `default_settings()` asks the server it is attached to (`GET /api/settings/default`, the session's `_base`); with no server reachable it imports `app.defaults.region_defaults` (same repo, already imports `geo2stl`). No dict in the SDK.
- Browser: keeps no defaults of its own. `collectAllSettings` fallbacks read from the last `/api/settings/default` payload (`appState.defaults`); `selectedDemSource` falls back to `appState.defaults.dem.dem_source` (box-aware) and `/api/terrain/sources` stops being the source of the default.

## Steps

| # | Step | Files touched |
|---|---|---|
| 1 | Decided 2026-12-30 (user): use the server route's values everywhere (`dim` 600, `cosine`, gridlines on / 10, 30 / 10 mm), add the SDK-only keys the server reads (`mm_per_pixel`, `z_mode`, `median_size`, `panorama_heights`, hydrology `order_exponent`), and one hydrology width name (`width_scale`, with `width_factor` accepted on read) | this plan only |
| 2 | Create `app/defaults.py` and its test; no callers yet | `app/defaults.py`, `tests/test_server/test_defaults.py` |
| 3 | `settings.py`: `_default_region_settings` and `_default_dem_source` delegate to `defaults.region_defaults` | `app/server/routers/settings.py`, its route test |
| 4 | `dem_cache.py`: build `DEM_SETTING_DEFAULTS` from `REGION_DEFAULTS`; `default_source` calls `region_defaults()`; pin test on the current values and one known cache key | `app/server/core/dem/dem_cache.py`, `tests/test_server/test_dem_backend_fixes.py` |
| 5 | `export_params.py::ExportContext.from_request` and `city_model_task.py::normalize_request` read their fallbacks from `REGION_DEFAULTS["export"]` (fixes 20 / 5 mm). Also change the `ExportContext` dataclass field defaults `model_height` / `base_height` (~line 193) from 20 / 5 to 30 / 10, and grep the tests that build `ExportContext(` directly (`tests/test_city2stl/test_vector_rivers.py`, `tests/test_geo2stl/test_water_layers.py`) for values that relied on 20 / 5 | `app/server/core/export/export_params.py`, `app/server/core/export/city_model_task.py`, their tests, `tests/test_city2stl/test_vector_rivers.py`, `tests/test_geo2stl/test_water_layers.py` |
| 6 | `/api/terrain/sources`: `default_source` from `region_defaults()`; drop the ignored `h5_available` argument | `app/server/routers/_terrain/layers.py` |
| 7 | SDK: delete `_DEFAULT_SETTINGS`; `default_settings()` gets the signature `(base=None, timeout=...)`, reads the server at `base`, else `region_defaults()`. Update `_base.py` docstring that cites `_DEFAULT_SETTINGS`. Runs after step 4 (same agent, sequential) | `app/session/_terrain_session/_constants.py`, `app/session/terrain_session.py`, `app/session/_terrain_session/_base.py`, `app/session/_terrain_session/_regions.py`, `tests/test_session/test_session_default_dem_source.py`, `tests/test_server/test_dem_backend_fixes.py` (imports `_DEFAULT_SETTINGS` ~line 270), `tests/test_session/test_session_e2e.py` (~line 731 compares `session.settings` with `default_settings()`) |
| 8 | Browser: store the defaults payload in `appState.defaults`; `collectAllSettings` and `selectedDemSource` fall back to it; remove literal fallbacks | `app/client/static/js/modules/ui/presets.js`, `app/client/static/js/modules/dem/dem-source.js`, `app/client/static/js/modules/dem/dem-main.js`; build the frontend |
| 9 | Docs: one line in the settings reference and `docs/INDEX.md` pointing at `app/defaults.py` | `docs/reference/` settings page, `docs/INDEX.md` |

Steps 2–7 run sequentially in one agent (step 4 before step 7, both touch `tests/test_server/test_dem_backend_fixes.py`). Step 8 (client) runs in its own later batch, before F-GLOBALS, and needs the frontend build plus e2e. F-SPLITFILES step 13 moves `default_dem_source` / `regional_dem_source`; it runs after this plan and retargets the patches. `app/defaults.py` is on F-CORESPLIT's allowed root list. Batch order: [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md); tests run with `~/.venvs/map2stl/Scripts/python -m pytest` from the worktree root.

## Tests

- `tests/test_server/test_defaults.py`: `region_defaults()` returns a deep copy; `dem_source` follows the key (patch `opentopo.get_api_key`) and the box (patch `regional_dem_source`).
- Parity test: the route payload equals `region_defaults()`; the SDK's `default_settings()` without a server equals it too.
- Cache-key pin: `dem_cache.cache_key` (or the function that builds the payload) for a fixed settings dict equals the value recorded before step 4.
- Export: a request with no `model_height` builds a 30 mm model.
- JS: a unit test for `selectedDemSource` with an empty form and `appState.defaults` set.

## Risks

- Changing the SDK's `dim` (800 to 600) and projection (`none` to `cosine`) changes output of existing SDK scripts that relied on them. Step 1 is the user's call; scripts can set the old values explicitly.
- `export_params` fallback 20 / 5 to 30 / 10 changes a bare API export without those fields. The browser always sends them, so only scripted callers notice.
- A DEM cache-key change would orphan the whole DEM cache; the pin test guards it.
- SDK sessions created before a server starts get the import fallback; both paths read the same module, so they match.

## Acceptance

- `grep` finds the literals `600`, `"cosine"`, `30.0` for these keys only in `app/defaults.py` (and its tests).
- `_DEFAULT_SETTINGS` no longer exists; the browser has no numeric fallbacks for these fields.
- A new region opened in the browser and in the SDK gets identical settings, including the box-aware DEM source.
