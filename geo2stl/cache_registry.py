"""
geo2stl/cache_registry.py -- every disk cache, declared once.

Each row of ``CACHES`` names a cache, who owns it, how long entries live, how many are
kept, how it is pruned and whether a region clear may delete from it. The pruner, the
region clear and the status route read this table; ``geo2stl.cache.NAMESPACE_TTL`` is a
view derived from it. Dependency-free on purpose: no provider or app imports, so every
layer can import it cheaply.

``name`` may end in ``*`` for a family (``survey_usgs_3dep_ept_*``); ``spec_for`` matches
it by prefix, and an exact row always wins over a wildcard.
"""

from __future__ import annotations

from dataclasses import dataclass

_DAY = 86400

# prune rules
TTL_CAP = "ttl_cap"        # delete expired entries, then the oldest over max_entries
TTL_ONLY = "ttl_only"      # delete expired entries; no cap
ON_WRITE = "on_write"      # the owner trims on write; listed and sized, never pruned here
MANUAL = "manual"          # listed and sized; deleted only by an explicit clear

DEFAULT_MAX_ENTRIES = 200


@dataclass(frozen=True)
class CacheSpec:
    """One declared cache. ``location`` is relative to ``CACHE_ROOT`` (default: *name*);
    a value starting with ``~`` or ``$`` marks a folder outside the root (reported only)."""

    name: str
    owner: str
    kind: str                       # array | json | files | dir_tree | sqlite | tiles | uploads
    ttl_s: int | None = None
    max_entries: int | None = None
    prune: str = MANUAL
    bbox_clear: bool = False
    bbox_format: str | None = None  # "dict" | "wsen_list" when bbox_clear
    location: str | None = None
    description: str = ""

    @property
    def is_family(self) -> bool:
        return self.name.endswith("*")

    @property
    def outside_root(self) -> bool:
        return bool(self.location) and self.location[0] in "~$"


def _ttl(name, owner, kind, days, description, *, cap: int | None = DEFAULT_MAX_ENTRIES, prune=TTL_CAP,
         bbox_clear=False, bbox_format=None, location=None):
    return CacheSpec(name, owner, kind, days * _DAY, cap, prune, bbox_clear, bbox_format,
                     location, description)


def _manual(name, owner, kind, description, *, location=None):
    return CacheSpec(name, owner, kind, None, None, MANUAL, False, None, location, description)


CACHES: tuple[CacheSpec, ...] = (
    # -- terrain / DEM arrays (app routers, geo2stl) ----------------------------------------
    _ttl("dem", "app/server/routers/_terrain/dem.py", "array", 30, "Fetched DEM grids per bbox",
         bbox_clear=True, bbox_format="wsen_list"),
    _ttl("dem_handle", "app/server/core/dem/dem_store.py::NAMESPACE", "array", 7,
         "Grids behind a dem_id; never bbox-cleared", cap=None, prune=TTL_ONLY),
    _ttl("composite", "app/server/core/dem/composite.py", "array", 30,
         "City rasters tied to OSM data", bbox_clear=True, bbox_format="wsen_list"),
    _ttl("water", "app/server/routers/_terrain/layers.py", "array", 14, "Water masks",
         bbox_clear=True, bbox_format="wsen_list"),
    _ttl("satellite", "(no writer found)", "array", 14, "Satellite arrays (legacy)"),
    _ttl("shared_base", "geo2stl/dem.py::shared_base_grid", "array", 30,
         "Shared base elevation grids"),
    _ttl("hydrology", "app/server/routers/_terrain/hydrology.py", "array", 30,
         "River network"),
    _ttl("trails", "app/server/routers/_terrain/vector.py", "array", 7, "Trail rasters"),
    _ttl("osm", "app/server/core/city/city_data.py, geo2stl/cache.py::write_osm_cache", "json",
         7, "Compressed OSM GeoJSON per bbox", bbox_clear=True, bbox_format="dict"),
    _ttl("opentopo", "geo2stl/opentopo.py::CACHE_PATH", "files", 90, "Raw OpenTopography GeoTIFFs"),
    _ttl("copernicus_aws", "geo2stl/copernicus_aws.py", "files", 90, "Stitched Copernicus DEM grids"),
    _ttl("idee_mdt", "geo2stl/idee_mdt.py::CACHE_PATH", "files", 90, "IDEE MDT05 grids"),
    _ttl("trails_osm", "geo2stl/trails.py::TRAILS_CACHE_NAMESPACE", "json", 7,
         "Trail FeatureCollections"),
    _ttl("geocode", "geo2stl/geocode.py", "json", 30, "Nominatim search results"),
    _ttl("landmarks", "geo2stl/landmarks.py", "json", 7, "Notable OSM features near a bbox"),
    # decided 2026-12-30: formerly unpruned, now 30 d / 200
    _ttl("esa_lc", "app/server/routers/_terrain/layers.py", "array", 30, "ESA land cover"),
    _ttl("hydro_orders", "app/server/routers/_terrain/hydrology.py", "array", 30,
         "Stream-order grids"),
    _ttl("borders", "app/server/routers/_terrain/vector.py", "array", 30, "Border rasters"),
    _ttl("river_carve", "geo2stl/water_layers.py", "array", 30, "River carve stacks"),
    _ttl("mesh_import", "app/server/core/registration/mesh_import.py", "array", 30,
         "Imported mesh rasters"),
    # -- city model (city2stl) --------------------------------------------------------------
    _ttl("city_polygons", "city2stl/model_cache.py::NS_POLYGONS", "json", 30,
         "Layer polygons after print-scale simplification"),
    _ttl("city_solids", "city2stl/model_cache.py::NS_SOLIDS", "array", 30,
         "Finished per-layer union solids"),
    _ttl("city_terrain", "city2stl/model_cache.py::NS_TERRAIN", "array", 30,
         "Adaptive terrain TIN solids"),
    _ttl("city_models", "city2stl/citymodel/on_terrain.py", "array", 30,
         "Finished models for unchanged inputs"),
    _ttl("city_canopy", "city2stl/canopy.py::NS_CANOPY", "array", 30, "Finished canopy layers"),
    _ttl("city_onread", "app/server/core/city/city_data.py::ON_READ_NAMESPACE", "json", 30,
         "Survey fill applied on read"),
    # -- height providers (city2stl/height/providers) ---------------------------------------
    _ttl("ndsm", "city2stl/height/providers/ndsm.py", "array", 90, "nDSM heights"),
    _ttl("copernicus_bh", "city2stl/height/providers/copernicus.py", "array", 90,
         "Copernicus building heights"),
    _ttl("gba", "city2stl/height/providers/gba.py", "array", 90, "GBA building heights"),
    _ttl("open_buildings", "city2stl/height/providers/open_buildings.py", "array", 90,
         "Open Buildings heights"),
    _ttl("wsf3d", "city2stl/height/providers/wsf3d.py", "array", 90, "WSF3D heights"),
    _ttl("co_catastro", "city2stl/height/providers/co_catastro.py", "array", 90,
         "Colombian cadastre heights"),
    _ttl("ghsl", "city2stl/height/providers/ghsl.py", "array", 180, "GHSL heights"),
    _ttl("lidar_3dep", "city2stl/height/providers/lidar_3dep.py", "array", 180, "3DEP lidar heights"),
    _ttl("google3d", "city2stl/height/providers/google_3d.py", "array", 30,
         "Google 3D tiles heights"),
    _ttl("google_ob25d", "city2stl/height/providers/google_ob25d.py", "array", 365,
         "Open Buildings 2.5D heights"),
    # survey nDSM families: city2stl/height/providers/_survey.py::cached_ndsm (all 180 d)
    _ttl("survey_*", "city2stl/height/providers/_survey.py::cached_ndsm", "array", 180,
         "Survey nDSM grids (cnig_mdsn, cuzk_dmp_v2, ign_lidarhd, rediam_mdhn, usgs_3dep_copc)"),
    _ttl("survey_usgs_3dep_ept_*", "city2stl/height/providers/lidar_3dep_ept_laspy.py", "array",
         180, "USGS 3DEP EPT nDSM grids, one folder per project"),
    _ttl("align_terrain", "city2stl/registration/street_place.py::_TERRAIN_CACHE_NS", "array",
         365, "Street-place alignment DEM tiles"),
    # -- other policies ---------------------------------------------------------------------
    _ttl("osm_raster", "city2stl/osm_raster.py::_osm_cache_dir", "array", 90,
         "Rasterised OSM layers", cap=None, prune=TTL_ONLY),
    _ttl("ndsm_ept", "city2stl/height/providers/lidar_3dep_ept.py", "array", 90,
         "EPT nDSM grids", cap=None, prune=TTL_ONLY),
    CacheSpec("terrain_height", "app/server/core/export/terrain_height.py::_CACHE_NS", "json",
              None, 60, ON_WRITE, description="Terrain height lookups; the owner keeps the newest 60"),
    CacheSpec("mesh_imports", "app/server/core/registration/mesh_import.py", "uploads",
              7 * _DAY, None, TTL_ONLY, description="Uploaded mesh folders (also library_sessions)"),
    _manual("library_sessions", "app/server/core/storage/cache.py", "uploads",
            "Keyed scratch folders, pruned with the uploads"),
    _manual("reports", "app/server/core/storage/cache.py", "uploads", "Generated reports"),
    _manual("ee", "geo2stl/sat2stl.py::CACHE_DIR", "files",
            "Earth Engine downloads; DELETE /api/cache clears it"),
    _manual("usgs_ept", "city2stl/height/providers/lidar_3dep_ept_laspy.py", "files",
            "EPT project index (resources.geojson)"),
    _manual("net_usage.json", "geo2stl/net.py", "files", "Network usage counters"),
    _manual("roof_shapes.sqlite", "city2stl/roof_cache.py::db_path", "sqlite", "Roof shape lookups"),
    _manual("tiles", "geo2stl/imagery.py::default_tile_cache_dir", "tiles",
            "Imagery tiles per provider (or $MAP2STL_IMAGES)"),
    _manual("roof_tiles", "city2stl/roof_tiles.py::CACHE", "tiles", "Roof imagery tiles"),
    _manual("height_tiles", "app/session/_terrain_session/_roof_ml.py", "tiles",
            "Height-model imagery tiles"),
    _manual("natural_earth", "geo2stl/borders.py::_cache_dir", "dir_tree",
            "Natural Earth reference shapefiles"),
    _manual("hydrorivers", "geo2stl/hydrology.py::_cache_dir", "dir_tree", "HydroRIVERS reference data"),
    # outside CACHE_ROOT: reported, never pruned
    _manual("ob25d_home", "city2stl/height/providers/google_ob25d.py::cache_dir", "dir_tree",
            "Open Buildings 2.5D downloads", location="~/.cache/ob25d"),
    _manual("align_water_cache", "city2stl/registration/align_paths.py", "dir_tree",
            "Alignment tool water cache", location="$ALIGN_TOOL/data/water_cache"),
    _manual("align_street_place", "city2stl/registration/align_paths.py", "dir_tree",
            "Alignment tool street-place cache", location="$ALIGN_TOOL/cache/street_place"),
    CacheSpec("photo_label_tiles", "photo_label/paths.py::TILES_CACHE_DIR", "tiles", None, None,
              ON_WRITE, location="$PROJECT/runs/photo_label_tiles",
              description="Photo-label tiles; trimmed to 2 GB on write"),
)

_BY_NAME = {c.name: c for c in CACHES if not c.is_family}
_FAMILIES = sorted((c for c in CACHES if c.is_family), key=lambda c: -len(c.name))


def spec_for(namespace: str) -> CacheSpec | None:
    """The spec for *namespace*: an exact row, else the longest matching ``prefix*`` row."""
    hit = _BY_NAME.get(namespace)
    if hit is not None:
        return hit
    for fam in _FAMILIES:
        if namespace.startswith(fam.name[:-1]):
            return fam
    return None


def assert_declared(namespace: str) -> str:
    """Return *namespace*; raise ``KeyError`` if no spec declares it."""
    if spec_for(namespace) is None:
        raise KeyError(f"cache namespace {namespace!r} is not declared in geo2stl.cache_registry.CACHES")
    return namespace


def ttl_view() -> dict[str, int]:
    """``{namespace: ttl_s}`` for the concrete ``ttl_cap`` / ``ttl_only`` rows (no families)."""
    return {c.name: c.ttl_s for c in CACHES
            if not c.is_family and c.prune in (TTL_CAP, TTL_ONLY) and c.ttl_s is not None
            and c.kind != "uploads"}
