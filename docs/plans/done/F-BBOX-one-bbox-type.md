# F-BBOX — One immutable bounding-box type

_Proposed 2026-12-30 from the design comparison. Status: done 2026-12-31 (steps 1-10); `ExportContext.bbox` stays a dict by decision._

Scope: a bounding box travels as four positional arguments, as a `{"north", ...}` dict, and as a 4-tuple whose order (north, south, east, west) or (west, south, east, north) is stated nowhere but in the unpacking line, so a swapped tuple produces a wrong map rather than an error. This plan adds one frozen `BBox` value type in `geo2stl/geo.py` and adopts it at the boundaries first (route → core, core → library), leaving hot library internals on positional NSEW arguments.

## Evidence

Counted 2026-12-30 over `app geo2stl city2stl tools`, tests excluded. Paths are post-[F-CORESPLIT](F-CORESPLIT-core-subpackages.md), [F-SPLITFILES](F-SPLITFILES-giant-modules.md) and [F-SKYLINEPKG](../active/F-SKYLINEPKG-skyline-own-package.md); resolve by symbol.

| Form | Sites | Examples |
|---|---|---|
| positional args | 100 `def`s with `north … south` params (30 start `north, south`) | `geo2stl/cache.py::make_cache_key`, `::osm_cache_key`, `geo2stl/dem.py::make_dem_payload` (takes `west, south, east, north`) |
| dict | 105 `["north"]` / `.get("north")` | `geo2stl/geo.py::bbox_size_m`, `::bbox_diagonal_km` (52 callers), `core/export/export/export_params.py`, `core/dem/dem_cache.py` |
| tuple | 51 `bbox[0]` / `bbox: tuple` | below |
| classes | 3 + 1 TS | `app/server/schemas.py::BoundingBox` (Pydantic, `_north_validator`), `app/server/core/validation.py::BboxQueryParams` (frozen dataclass, nullable), `skyline/region_types.py::RegionBBox` (name + NSEW), `vue/stores/types.ts::BBox` |

**Tuple order is mixed under one annotation.** `tuple[float, float, float, float]` means NSEW in `geo2stl/projections.py` (`north, south, east, west = bbox` at 5 sites, e.g. `::expected_aspect_ratio`, `::lcc_parameters`, `::projected_fraction`), `geo2stl/dem.py` (lines ~124, 407, 500, 656, 716), `core/city/city_data.py::_roof_key` / `::_classify_buildings` (built as `(north, south, east, west)`), `routers/composite.py` (~587), `core/storage/cache.py::_entry_bbox` (docstring NSEW) and `core/registration/photo_solve.py::_bbox` (returns `max(ys), min(ys), max(xs), min(xs)`). The same annotation means **WSEN** in `geo2stl/hydrology.py::filter_rivers_by_bbox` and the function at ~147 (`west, south, east, north = bbox`), `geo2stl/borders.py` (bounds), `routers/composite.py` (`bounds`), `app/session/viz.py` (imshow extent). Overall 159 NSEW unpack/build sites vs 58 WSEN. Shapely, GeoPandas and the JSON `"bbox": [west, south, east, north]` in `routers/_terrain/dem.py` and `_terrain/layers.py` are WSEN by convention and stay so on the wire.

**Cache keys:** `geo2stl/cache.py::make_cache_key` hashes `f"N{n:.4f}_S{s:.4f}_E{e:.4f}_W{w:.4f}"`; `::osm_cache_key` hashes `f"{n:.4f}_{s:.4f}_{e:.4f}_{w:.4f}_t…"`. Both strings must stay byte-identical, so no existing key moves.

## Decisions

- `@dataclass(frozen=True, slots=True) class BBox` with `north, south, east, west` (degrees). **Not iterable, not a tuple**: order is only ever chosen by name (`as_nsew()`, `as_wsen()`).
- Constructors: `from_dict(d)` (ignores extra keys), `from_nsew(n, s, e, w)`, `from_wsen(w, s, e, n)`, `coerce(x)` (accepts `BBox` or a NSEW-keyed dict; rejects bare tuples). Output: `to_dict()`, `as_nsew()`, `as_wsen()`, `size_m()`, `diagonal_km()`, `center`, and **two token methods** because two key formats exist and both must stay byte-identical: `cache_token()` (the `N{n:.4f}_S{s:.4f}_E{e:.4f}_W{w:.4f}` string `make_cache_key` builds today) and `osm_token()` (the `{n:.4f}_{s:.4f}_{e:.4f}_{w:.4f}` prefix `osm_cache_key` builds). Alternative: leave `osm_cache_key` positional and add only `cache_token()`; step 2 states which and pins every key the chosen wrapper touches.
- **Validation rule (stated, because the two existing validators differ):** `__post_init__` mirrors `schemas.py::BoundingBox` — latitude in [-90, 90], longitude in [-180, 180], `north > south` — and does **not** enforce `east > west`, which only `validation.py::validate_bbox` does. An antimeridian box (`east < west`) must still construct, so it reaches `geo2stl/frame.py::AntimeridianError`, which owns that case. The agent copies this rule, it does not invent new ones. `validate_bbox` keeps its extra `east > west` check at the route boundary, unchanged.
- **No `bbox` field on a `BoundingBox` subclass.** `BoundingBox.bbox` becomes a property (step 3); a subclass declaring a field of that name would shadow it. `MergeRequest` and the Critic request models carry a `bbox` field today, so they stay plain `BaseModel`s; the guard test (step 9) fails on a subclass with a `bbox` attribute.
- Tuple annotations that remain get a named alias, `NSEW` or `WSEN` (both `tuple[float, float, float, float]` in `geo2stl/geo.py`), so every tuple states its order.
- `bbox_size_m` / `bbox_diagonal_km` keep their names and accept `BBox | dict`.

## Steps

One agent per step. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root; new tests in `tests/test_geo2stl/` / `tests/test_server/` ([F-TESTLAYOUT](F-TESTLAYOUT-tests-mirror-packages.md)).

| # | Step | Files touched |
|---|---|---|
| 1 | **Type.** `BBox`, `NSEW`, `WSEN` in `geo2stl/geo.py`; `bbox_size_m`/`bbox_diagonal_km` accept both. Tests: round trips, validation parity with `schemas.py::BoundingBox` on a table of good and bad boxes (an antimeridian box constructs; `north <= south` raises), `cache_token()` equals the string inside `make_cache_key` and `osm_token()` the one inside `osm_cache_key` for 20 random boxes, not iterable | `geo2stl/geo.py`, `tests/test_geo2stl/test_bbox.py` (new) |
| 2 | **Cache-key pin.** `make_cache_key` gains a `make_cache_key_bbox(ns, bbox, extra)` wrapper using `cache_token()`; `osm_cache_key` gains one using `osm_token()` (or stays positional, per the decision above); positional signatures unchanged. Test pins five known keys (hex) per format, recorded before the change | `geo2stl/cache.py`, `tests/test_geo2stl/test_cache_keys_pinned.py` (new) |
| 3 | **Route boundary.** `schemas.py::BoundingBox.bbox` property → `BBox`; `validation.py::BboxQueryParams.to_bbox()`; `validate_bbox` unchanged in signature. Routes start passing `BBox` into core only where core already takes a dict (it coerces). OpenAPI snapshot ([F-APICONTRACT](../active/F-APICONTRACT-typed-api.md)) must not change | `app/server/schemas.py`, `app/server/core/validation.py`, `tests/test_server/test_validation*.py` |
| 4 | **Core DEM + export.** `core/dem/dem_cache.py`, `core/dem/dem_store.py`, `core/export/export/export_params.py::ExportContext` (bbox field typed `BBox`, `from_request` coerces), `core/export/export/frame_params.py::fetch_bbox` typed `NSEW` | those files, their tests |
| 5 | **Core city + storage.** `core/city/city_data.py` (`_roof_key`, `_classify_buildings`, `_add_imagery` typed `NSEW`, entry functions coerce), `core/storage/cache.py::_entry_bbox` → `BBox`, `core/registration/photo_solve.py::_bbox` → `BBox` | those files, their tests |
| 6 | **Library WSEN sites.** `geo2stl/hydrology.py` (two functions) and `geo2stl/borders.py` annotate `WSEN`; `routers/composite.py` `bounds` → `WSEN`; `geo2stl/projections.py` tuple annotations → `NSEW` (no runtime change, hot path). `geo2stl/dem.py::make_dem_payload` keeps its args | `geo2stl/hydrology.py`, `geo2stl/borders.py`, `geo2stl/projections.py` (+ split modules), `app/server/routers/composite.py` |
| 7 | **Wire WSEN.** `routers/_terrain/dem.py` and `_terrain/layers.py` build `"bbox"` with `bbox.as_wsen()`; JSON unchanged | those two routers, their route tests |
| 8 | **Skyline class.** `skyline/region_types.py::RegionBBox` gets `.bbox -> BBox`; no field change (skyline pickles/JSON keep NSEW keys) | `skyline/region_types.py`, one skyline test |
| 9 | **Guard.** Test greps `app geo2stl city2stl` for `tuple[float, float, float, float]` used as a bbox annotation without `NSEW`/`WSEN`; baseline 0 after steps 4–6 | `tests/test_bbox_conventions.py` (new; flat guard in `tests/`, listed in [F-TESTLAYOUT](F-TESTLAYOUT-tests-mirror-packages.md)'s root allow-list) |
| 10 | **Docs.** Bounding-box section in `docs/reference/overview.md` (orders, `BBox`, cache-key rule); `docs/INDEX.md` locator row | `docs/reference/overview.md`, `docs/INDEX.md` |

Client: after F-APICONTRACT step 7, `stores/types.ts::BBox` is the generated `BoundingBox` schema type; no separate step.

## Tests

- Step 1–2 tests run in every later step's touched set.
- Steps 3–8: each touched module's existing tests, plus the pinned-key test (no cache key moves).
- Main thread after the batch: full suite and one cached region opened in the app with no cache miss in the log.

## Risks

- **Cache invalidation by accident** (float formatting, rounding before `.4f`). The pinned-key tests (both formats) are the gate; the token methods never round before formatting.
- **Hot loops.** `BBox` construction costs a validation; library internals keep positional floats, and coercion happens once per request.
- **Monkeypatched names**: `geo2stl/dem.py` and `projections.py` re-export through their split modules (F-SPLITFILES rule); step 6 annotates in the defining module.
- **`BboxQueryParams` is nullable** (missing params become `None`); `to_bbox()` is called only after `validate_bbox` passes.

## Acceptance

- One `BBox` type; `BoundingBox`, `BboxQueryParams`, `RegionBBox` convert to it.
- No bare 4-float tuple annotation for a bbox in `app geo2stl city2stl` (guard test).
- Pinned cache keys unchanged; full suite green; JSON responses unchanged (OpenAPI snapshot and route tests).

## Outcome

Reference: [reference/overview.md](../../reference/overview.md#bounding-boxes). Step 8 added `RegionBBox.bbox`; step 9 is `tests/test_bbox_conventions.py` (baseline 0: step 6 and 9 annotated the remaining bbox/bounds/extents/view parameters in `app`, `geo2stl`, `city2stl`). Other unlabelled 4-float tuples (`geo2stl/frame.py::Frame.as_tuple`, CRS-space `bounds()` methods) are not geographic boxes and stay bare.
