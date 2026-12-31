# app, geo2stl, city2stl and numpy2stl are installed packages (pip install -e,
# see scripts/setup-venv.ps1), so no sys.path bootstrap is needed here.
import logging
import mimetypes as _mimetypes
import os
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse as _FileResponse
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import geo2stl.cache as _gc
from app.api_models.errors import Problem, ValidationProblem
from app.server import settings as _settings
from app.server.core.errors import ProblemDetailsMiddleware, install_error_handlers
from app.server.core.storage.cache import prune_all_caches
from app.server.routers.auth import router as _auth_router
from app.server.routers.benchmark import router as _benchmark_router
from app.server.routers.cache import router as _cache_router
from app.server.routers.cities import router as _cities_router
from app.server.routers.composite import router as _composite_router
from app.server.routers.diagnostics import router as _diagnostics_router
from app.server.routers.export import router as _export_router
from app.server.routers.geocode import router as _geocode_router
from app.server.routers.guides import guide_path as _guide_path
from app.server.routers.guides import router as _guides_router
from app.server.routers.height import router as _height_router
from app.server.routers.jobs import router as _jobs_router
from app.server.routers.layers import router as _layers_router
from app.server.routers.photo import router as _photo_router
from app.server.routers.plate import router as _plate_router
from app.server.routers.print import router as _print_router
from app.server.routers.recipes import router as _recipes_router
from app.server.routers.regions import router as _regions_router
from app.server.routers.registration import router as _registration_router
from app.server.routers.reports import router as _reports_router
from app.server.routers.settings import router as _settings_router
from app.server.routers.skyline import router as _skyline_router
from app.server.routers.terrain import router as _terrain_router
from app.server.routers.usage import router as _usage_router
from geo2stl.perf import perf_step

# Configure logging to write to a file — use an absolute path so the log
# file never lands inside a directory watched by uvicorn's auto-reloader.
# Under MAP2STL_TEST_MODE (set by tests/conftest.py) skip the file handler so
# importing the app in tests neither writes server.log nor holds it open.
log_file = str(Path(__file__).parent.parent.parent / "server.log")
_log_handlers: list[logging.Handler] = [logging.StreamHandler()]  # console
if not _settings.current().test_mode:
    _log_handlers.append(RotatingFileHandler(
        log_file, maxBytes=5*1024*1024, backupCount=3))  # file with rotation
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=_log_handlers,
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifespan (replaces deprecated @app.on_event("startup"))
# ---------------------------------------------------------------------------


def _remove_old_dem_spill_dir() -> None:
    """Delete the ``dem_handles`` spill folder of the pre-persistence DemStore.

    Handles now live in the ``dem_handle`` cache namespace; the old folder is dead
    weight. Like every startup deletion it runs only with ``MAP2STL_CACHE_PRUNE`` set.
    """
    if (_settings.current().cache_prune or "").strip() in ("", "0"):
        return
    import shutil

    old = Path(_gc.CACHE_ROOT) / "dem_handles"
    if old.is_dir():
        shutil.rmtree(old, ignore_errors=True)
        logger.info("Removed old DEM spill folder %s", old)


@asynccontextmanager
async def _lifespan(app):
    """FastAPI lifespan: run startup tasks, then yield control to the server."""
    import asyncio
    loop = asyncio.get_running_loop()
    # Cache maintenance
    def _startup_cache_maintenance():
        if (_settings.current().no_cache_maintenance or "").strip() not in ("", "0"):
            logger.info("Startup cache maintenance skipped (MAP2STL_NO_CACHE_MAINTENANCE)")
            return
        if (_settings.current().cache_prune or "").strip().lower() not in ("1", "true"):
            logger.info("Startup cache prune skipped (set MAP2STL_CACHE_PRUNE=1 to enable)")
        else:
            logger.info("Startup cache prune enabled (MAP2STL_CACHE_PRUNE)")
            try:
                _remove_old_dem_spill_dir()
                counts = prune_all_caches()
                if any(v > 0 for v in counts.values()):
                    logger.info(f"Startup cache prune: {counts}")
            except Exception as e:  # noqa: BLE001 reason: startup maintenance is best effort and never blocks the server; logged
                logger.warning(
                    f"Startup cache maintenance failed (non-fatal): {e}")
        try:
            from app.server.core.onedrive_check import (
                log_onedrive_problems,  # lazy: optional app.server.core.onedrive_check
            )
            log_onedrive_problems(Path(__file__).resolve().parents[2])
        except Exception as e:  # noqa: BLE001 reason: the OneDrive check is advisory and never blocks the server; logged
            logger.warning(f"Startup OneDrive check failed (non-fatal): {e}")
    loop.run_in_executor(None, _startup_cache_maintenance)
    yield  # server runs here


# ---------------------------------------------------------------------------
# OpenAPI metadata — populates Swagger UI (/docs) and ReDoc (/redoc)
# ---------------------------------------------------------------------------
_API_DESCRIPTION = """\
# 3D Maps — Terrain-to-3D Pipeline API

**map2stl** is a terrain-to-3D pipeline with three main surfaces:

- **FastAPI backend** (`app/server/`) — this API
- **Browser client** (`app/client/`) — interactive web UI
- **Python SDK** (`app/session/terrain_session.py`) — notebook-driven workflows

## Workflow

1. **Select or save** a geographic region (bounding box).
2. **Fetch terrain** (DEM) and optional overlays (water mask, ESA land cover, satellite, city/OSM, hydrology).
3. **Inspect or merge** layers with projection alignment.
4. **Export** STL, OBJ, or 3MF assets for 3D printing.

## Architecture

### Data Flow

```
Region (bbox) → Fetch layers (Plate Carrée) → Rasterize → Project → Client render
```

All raster layers follow a uniform projection pipeline:
1. Fetch raw data in **Plate Carrée** (WGS84 / EPSG:4326)
2. Rasterize to a 2D grid using the layer-specific engine
3. Apply map projection via `project_coordinates()` from `geo2stl`
4. Return the projected grid to the client

### Projections

Supported projections: `none` (Plate Carrée), `cosine`, `mercator`, \
`equidistant`, `lambert`, `sinusoidal`, `miller`, `gall`, `laea` (Lambert azimuthal equal-area), `lcc` (Lambert conformal conic).

- **Continuous data** (DEM, water mask, hydrology): bilinear interpolation, `fill_value=NaN`
- **Categorical data** (ESA land cover class IDs): nearest-neighbour interpolation, `fill_value=0`
- **`clip_valid_region`** strips projection padding (all-NaN border rows/columns)

### Caching

Server-side disk cache stores fetched/projected arrays as `.npz` files:
- Namespaces: `dem/`, `water/`, `satellite/`, `osm/`, `opentopo/`
- Cache keys: MD5 of `namespace:bbox:extra_params`
- Cache can be cleared per-region or globally

### SDK / Notebooks

The Python SDK (`TerrainSession`) wraps every API endpoint for use in Jupyter notebooks.
See `notebooks/API_Terrain.ipynb` for the end-to-end workflow.

## Access and versioning

- **No access control.** The API has no authentication or authorisation and is meant for a single user on localhost; there is no security scheme. (`/api/auth/*` manages credentials for external services, not access to this API.)
- **Version.** `info.version` is bumped on a breaking schema change. The frozen schema is `tests/fixtures/openapi.json` (regenerate with `python scripts/dump_openapi.py`).

---

*For full project documentation, visit `/project-docs/`. \
For Python API reference, visit `/api-reference/`.*
"""

_OPENAPI_TAGS = [
    {"name": "photo", "description": "Photo labelling, camera solving and building-height capture per region."},
    {"name": "plate", "description": "Printed plates: listing, scoring, refinement and refetch."},
    {"name": "benchmark", "description": "Scoring the height model against benchmark regions."},
    {"name": "skyline", "description": "Skyline estimation runs and their saved reports."},
    {"name": "usage", "description": "Client usage log and provider request budgets."},
    {"name": "jobs", "description": "Background job status, cancellation and progress events."},
    {
        "name": "terrain",
        "description": (
            "Digital Elevation Model (DEM) fetching, water masks, ESA land cover, "
            "satellite imagery, hydrology, layer merging, and export previews. "
            "All raster endpoints accept `projection` and `clip_valid_region` parameters "
            "for server-side map projection."
        ),
    },
    {
        "name": "regions",
        "description": (
            "CRUD operations for saved geographic regions (bounding boxes). "
            "Each region can store rendering/export settings as a JSON blob."
        ),
    },
    {
        "name": "cities",
        "description": (
            "OpenStreetMap building, road, and waterway data. Includes raw GeoJSON "
            "fetching, rasterization to height-map grids, and 3MF export with "
            "extruded building prisms."
        ),
    },
    {
        "name": "export",
        "description": (
            "Generate downloadable 3D model files (STL, OBJ, 3MF) from DEM data. "
            "Includes cross-section exports and Three.js preview meshes."
        ),
    },
    {
        "name": "cache",
        "description": (
            "Server-side disk cache management. Check status, clear by region "
            "or globally. Namespaces: dem, water, satellite, osm, opentopo."
        ),
    },
    {
        "name": "settings",
        "description": (
            "Application configuration: available map projections, colormaps "
            "for DEM rendering, and elevation/land-cover dataset metadata."
        ),
    },
    {
        "name": "composite",
        "description": (
            "Composite DEM operations: rasterize OSM features to height-delta "
            "grids using PIL for blending with the primary DEM."
        ),
    },
    {
        "name": "layers",
        "description": (
            "STL/OBJ mesh import as a registered layer: upload, convert to a "
            "geo-referenced heightmap, and fit a manual point-pair affine "
            "registration against the current DEM/city view."
        ),
    },
]

# FastAPI initialization
app = FastAPI(
    title="3D Maps — map2stl API",
    version="1.0.0",
    description=_API_DESCRIPTION,
    openapi_tags=_OPENAPI_TAGS,
    lifespan=_lifespan,
    responses={422: {"model": ValidationProblem}, 500: {"model": Problem}},
)

# Compress JSON responses. The DEM payload is base64-encoded float32 elevation
# (measured: 1.9 MB for a 600x600 grid) and compresses well; STL/3MF downloads
# are already binary and are streamed as FileResponse, which GZipMiddleware
# leaves alone below the size threshold it applies per response.
# Level 1, not Starlette's default 9: compression runs on the event loop, and at level 9
# the 10.6 MB hydrology payload took 0.5-1 s, holding every other response behind it
# (borders, hydrology and dem-merge all ended together). Level 1 takes ~50 ms; the body
# grows from 0.29 to 0.43 MB, which does not matter on localhost.
app.add_middleware(ProblemDetailsMiddleware)   # inside gzip: it must see the body uncompressed
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=1)


@app.middleware("http")
async def _perf_request(request: Request, call_next):
    """``perf`` line per API request (method, path, query, status, seconds).

    Read with the step lines by claude/scripts/perf_audit.py; the usage log is
    left out (it fires on every click).
    """
    path = request.url.path
    if not path.startswith("/api/") or path == "/api/usage":
        return await call_next(request)
    with perf_step("request", method=request.method, path=path,
                   query=str(request.url.query)) as info:
        response = await call_next(request)
        info["status"] = response.status_code
    return response


install_error_handlers(app)

# Template path using absolute path
templates_path = os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "..", "client", "templates")
logger.info(f"Templates path: {templates_path}")
templates = Jinja2Templates(directory=templates_path)

# ---------------------------------------------------------------------------
# Mount built documentation sites (MkDocs + Sphinx) if they exist
# ---------------------------------------------------------------------------
_map2stl_root = os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "..", "..")
_docs_site_path = os.path.join(_map2stl_root, "docs_site")
_sphinx_site_path = os.path.join(_map2stl_root, "sphinx_site")

if os.path.isdir(_docs_site_path):
    app.mount("/project-docs", StaticFiles(directory=_docs_site_path,
              html=True), name="project-docs")
    logger.info(f"Mounted /project-docs -> {_docs_site_path}")
else:
    logger.info(
        "MkDocs site not built yet -- run 'mkdocs build' in map2stl/ to enable /project-docs")

if os.path.isdir(_sphinx_site_path):
    app.mount("/api-reference", StaticFiles(directory=_sphinx_site_path,
              html=True), name="api-reference")
    logger.info(f"Mounted /api-reference -> {_sphinx_site_path}")
else:
    logger.info(
        "Sphinx site not built yet -- run 'sphinx-build sphinx/ sphinx_site/' in map2stl/ to enable /api-reference")

# Mount static files (JS/CSS)
# Serve via a custom route so we can add no-cache headers for .js/.css

static_path = os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "..", "client", "static")

# Vite build output — checked as fallback when file not found in static_path.
# Maps /static/js/vue-main.js → dist/js/vue-main.js etc.
dist_path = os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "..", "..", "dist")

# dist/ is gitignored, so a fresh clone has no vue-main.js and the whole Vue
# half of the UI 404s — the page renders blank with nothing but a console
# error to explain it. Say so at startup instead.
if not os.path.isfile(os.path.join(dist_path, "js", "vue-main.js")):
    logger.error(
        "Vue bundle missing (%s). The UI will render blank. "
        "Run 'npm install && npm run build' in map2stl/ to build it.",
        os.path.normpath(os.path.join(dist_path, "js", "vue-main.js")),
    )


@app.get("/static/{file_path:path}", include_in_schema=False)
async def serve_static(file_path: str):
    from fastapi import HTTPException

    def _inside(root: str) -> str | None:
        # realpath + commonpath: an encoded "..%2F" reaches here decoded and
        # would otherwise serve any file the process can read (config.json).
        root = os.path.realpath(root)
        path = os.path.realpath(os.path.join(root, file_path))
        if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
            return None
        return path

    # Fallback: Vite dist/ for built bundles (e.g. vue-main.js)
    full_path = _inside(static_path) or _inside(dist_path)
    if full_path is None:
        raise HTTPException(status_code=404)
    mime, _ = _mimetypes.guess_type(full_path)
    headers = {}
    if full_path.endswith((".js", ".css")):
        headers["Cache-Control"] = "no-store"
    return _FileResponse(full_path, media_type=mime or "application/octet-stream", headers=headers)

if not os.path.isdir(static_path):
    logger.warning(f"Static path not found: {static_path}")

# ---------------------------------------------------------------------------
# Routers (backend refactor step 6)
# ---------------------------------------------------------------------------
app.include_router(_auth_router)
app.include_router(_regions_router)
app.include_router(_terrain_router)
app.include_router(_cities_router)
app.include_router(_export_router)
app.include_router(_cache_router)
app.include_router(_settings_router)
app.include_router(_composite_router)
app.include_router(_height_router)
app.include_router(_diagnostics_router)
app.include_router(_layers_router)
app.include_router(_reports_router)
app.include_router(_guides_router)
app.include_router(_registration_router)
app.include_router(_geocode_router)
app.include_router(_usage_router)
app.include_router(_jobs_router)
app.include_router(_benchmark_router)
app.include_router(_skyline_router)
app.include_router(_photo_router)
app.include_router(_plate_router)
app.include_router(_print_router)
app.include_router(_recipes_router)
logger.info(
    "Routers loaded: regions, terrain, cities, export, cache, settings, composite, height, "
    "diagnostics, layers, reports, guides, registration")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/reports", response_class=HTMLResponse, include_in_schema=False)
async def reports_page(request: Request):
    """Browser for the skyline pipeline's rendered reports; data comes from
    /api/reports/index in app/server/routers/reports.py."""
    return templates.TemplateResponse("reports.html", {"request": request})


@app.get("/guides", response_class=HTMLResponse, include_in_schema=False)
async def guides_page(request: Request):
    """Step-by-step SOPs (docs/guides/*.md) rendered in the app; data comes from
    /api/guides in app/server/routers/guides.py. Deep link: /guides#<slug>/<anchor>."""
    return templates.TemplateResponse(request, "guides.html")


@app.get("/guides/{slug}", response_class=HTMLResponse, include_in_schema=False)
async def guides_page_for(request: Request, slug: str):
    """The Guides page opening ``slug`` first (404 for an unknown guide)."""
    _guide_path(slug)
    return templates.TemplateResponse(request, "guides.html")


if __name__ == "__main__":
    # Run the server when script is executed directly
    logger.info("Starting 3D Maps Globe Selector server...")
    port = int(os.environ.get('UI_PORT', '9000'))
    logger.info(f"Open http://127.0.0.1:{port} in your browser")
    uvicorn.run(app, host="127.0.0.1", port=port)
