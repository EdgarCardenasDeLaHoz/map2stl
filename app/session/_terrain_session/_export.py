"""``TerrainSession`` mixin: export, cache and city-model methods. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from app.api_models.export import ExportStarted, ExportStatus

from ._constants import (
    _MAP2STL_DIR,
)

if TYPE_CHECKING:
    from ..terrain_session import TerrainSession

logger = logging.getLogger("app.session.terrain_session")


class _ExportMixin:
    """Methods of ``TerrainSession``: export, cache and city-model methods."""

    def _mesh_export_body(self, fmt: str, name: str | None = None) -> dict:
        """The /api/export/start body every mesh export shares: the loaded DEM
        handle plus the terrain-stage settings (scale, base, sea-level cap,
        smoothing, label, contours), in the server's field names."""
        e = self.settings["export"]
        body = {k: e[k] for k in ("model_height", "base_height", "exaggeration", "mm_per_pixel",
                                  "z_mode", "median_size", "sea_level_cap", "engrave_label",
                                  "contours", "contour_interval", "contour_style") if k in e}
        return {
            **body,
            "format": fmt,
            "dem_id": self.dem["dem_id"],
            "bbox": self.bbox,
            "name": name or self.region_name or "terrain",
            "label_text": e.get("label_text") or self.region_name or "terrain",
        }

    def export_puzzle(self, timeout: float = 1800.0) -> TerrainSession:
        """Export the terrain as interlocking jigsaw pieces; saves the zip to output/.

        The zip holds one OBJ per piece and a 3MF of all pieces (the server's
        ``puzzle`` export task). Pieces follow settings['split'] and the export
        settings (scale, height, base). Requires fetch_dem().
        """
        self._require_attribute("dem", "export_puzzle")
        sp = self.settings["split"]
        body = {
            **self._mesh_export_body("puzzle"),
            "split_cols": sp["split_cols"], "split_rows": sp["split_rows"],
            "knob_width_mm": sp["knob_width_mm"], "knob_depth_mm": sp["knob_depth_mm"],
            "clearance_mm": sp["clearance_mm"],
            "corner_radius_mm": sp["corner_radius_mm"], "knob_shape": sp["knob_shape"],
            "chamfer_mm": sp["chamfer_mm"],
        }
        logger.info(f"Cutting {sp['split_cols']}x{sp['split_rows']} jigsaw puzzle…")
        task_id = self._api_request("post", "/api/export/start", json=body, model=ExportStarted)["task_id"]
        deadline = time.time() + timeout
        while (st := self._api_request("get", f"/api/export/status/{task_id}", model=ExportStatus))["status"] == "running":
            if time.time() > deadline:
                raise TimeoutError(f"Puzzle not finished after {timeout:.0f} s")
            time.sleep(1.0)
        if st["status"] != "complete":
            raise RuntimeError(f"Puzzle export failed: {st.get('message')}")
        r = self._api_request_raw("get", f"/api/export/download/{task_id}", timeout=600)
        r.raise_for_status()
        output_dir = _MAP2STL_DIR / "output"
        output_dir.mkdir(exist_ok=True)
        self.puzzle_path = output_dir / f"{body['name']}_puzzle.zip"
        self.puzzle_path.write_bytes(r.content)
        logger.info(f"Saved: {self.puzzle_path}  ({len(r.content) / 1024:.1f} KB)")
        return self

    def verify(self) -> list[dict]:
        """Mesh health of every piece in the last export_puzzle() zip, printed as a table."""
        import io
        import zipfile

        import trimesh

        if self.puzzle_path is None:
            raise RuntimeError("Call export_puzzle() first")
        rows = []
        with zipfile.ZipFile(self.puzzle_path) as zf:
            for name in sorted(n for n in zf.namelist() if n.endswith(".obj")):
                m = trimesh.load(io.BytesIO(zf.read(name)), file_type="obj", force="mesh")
                rows.append({"name": Path(name).stem, "faces": len(m.faces),
                             "watertight": bool(m.is_watertight),
                             "winding_consistent": bool(m.is_winding_consistent),
                             "volume_mm3": round(float(m.volume), 1),
                             "z_min": round(float(m.bounds[0][2]), 3)})
        for r in rows:
            flags = "watertight" if r["watertight"] else "HOLES"
            flags += "" if r["winding_consistent"] else " WINDING!"
            flags += "" if abs(r["z_min"]) < 1e-3 else f" FLOAT(z_min={r['z_min']})"
            print(f"  {r['name']:<40} f={r['faces']:>7}  vol={r['volume_mm3']:>10}  {flags}")  # noqa: T201 - the table is verify()'s display
        return rows

    def cache_status(self) -> dict:
        """GET /api/cache — return cache stats (file count, size, recent files)."""
        data = self._api_request("get", "/api/cache", timeout=10)
        logger.info(f"Cache: {data['total_cached_files']} files, {data['total_size_mb']:.1f} MB")
        return data

    def clear_cache(self) -> dict:
        """DELETE /api/cache — clear all cached files from the server disk cache."""
        data = self._api_request("delete", "/api/cache", timeout=30)
        total = sum(c.get("files_deleted", 0) for c in data.get("cleared", []))
        logger.info(f"Cache cleared: {total} files deleted")
        return data

    def composite_city_raster(self, width: int | None = None,
                              height: int | None = None) -> TerrainSession:
        """POST /api/composite/city-raster — rasterize OSM city data from disk cache.

        Faster than fetch_cities() + cities/raster because it reads the OSM cache
        directly and returns separate normalized arrays per layer (buildings, roads,
        waterways, walls) for client-side weight application.

        Requires fetch_cities() to have been called first (populates the OSM disk cache).
        Result stored on self.city_raster.

        width/height default to settings['dem']['dim'] if not specified.
        Projection is applied server-side when settings['projection']['projection'] != 'none'.
        """
        if not self.bbox:
            raise RuntimeError("Call select() before composite_city_raster()")
        if self.city_data is None:
            msg = (
                "Skipping composite_city_raster() — no city data "
                "(bbox too large or fetch_cities() not called).")
            logger.info(msg)
            return self
        dim = self.settings["dem"]["dim"]
        proj = self.settings["projection"]
        payload = {
            **self.bbox,
            "width":      width or dim,
            "height":     height or dim,
            "projection": proj["projection"],
            "clip_valid_region": proj["clip_valid_region"],
            "panorama_heights":  self.settings["city"].get("panorama_heights", "auto"),
        }
        self.city_raster = self._api_request(
            "post", "/api/composite/city-raster", json=payload, timeout=60
        )
        proj_label = f" (projected: {proj['projection']})" if proj["projection"] != "none" else ""
        logger.info(f"City raster: {self.city_raster['width']}×{self.city_raster['height']} px, "
                    f"layers: buildings, roads, waterways, walls{proj_label}")
        return self

    def check_city_cache(self) -> bool:
        """GET /api/cities/cached — check whether OSM data is already cached for the bbox.

        Returns True if a cache entry exists, False otherwise.
        """
        self._require_attribute("bbox", "check_city_cache")
        c = self.settings["city"]
        params = {
            **self.bbox,
            "simplify_tolerance": c["simplify_tolerance"],
            "min_area":           c["min_area"],
        }
        data = self._api_request(
            "get", "/api/cities/cached", params=params, timeout=10
        )
        cached = data.get("cached", False)
        logger.info(f"City cache: {'hit ✓' if cached else 'miss'}")
        return cached

    def rasterize_city(self) -> TerrainSession:
        """POST /api/cities/raster — burn OSM features onto a height-delta grid.

        Unlike composite_city_raster() which returns separate per-layer arrays,
        this produces a single merged height map compatible with merge_dem().
        Result stored on self.city_raster.
        """
        self._require_attribute("bbox", "rasterize_city")
        if self.city_data is None:
            logger.info("Skipping rasterize_city() — call fetch_cities() first.")
            return self
        c = self.settings["city"]
        proj = self.settings["projection"]
        payload = {
            **self.bbox,
            "dim":                c.get("dim", self.settings["dem"]["dim"]),
            # The server burns the GeoJSON it is sent; it does not read the OSM cache.
            "buildings":          self.city_data.get("buildings") or {},
            "roads":              self.city_data.get("roads") or {},
            "waterways":          self.city_data.get("waterways") or {},
            "building_scale":     c["building_scale"],
            "road_depression_m":  c["road_depression_m"],
            "water_depression_m": c["water_depression_m"],
            "projection":         proj["projection"],
            "clip_valid_region":  proj["clip_valid_region"],
        }
        self.city_raster = self._api_request(
            "post", "/api/cities/raster", json=payload, timeout=60
        )
        w, h = self.city_raster["width"], self.city_raster["height"]
        vmin = self.city_raster.get("vmin", 0)
        vmax = self.city_raster.get("vmax", 0)
        logger.info(f"City raster: {w}×{h} px, elevation range [{vmin:.1f}, {vmax:.1f}] m")
        return self

    def export_city_model(
        self,
        name: str | None = None,
        *,
        z_mode: str = "auto",
        exaggeration: float = 1.0,
        median_size: int = 3,
        layers: dict | None = None,
        puzzle: dict | None = None,
        classify_roofs: bool = False,
        estimate_roof_heights: bool = True,
        timeout: float = 1800.0,
    ) -> bytes:
        """Build the vector city model on the server and return the .zip bytes.

        The zip holds the merged watertight STL, a 3MF with one part per layer,
        ``report.json`` and, when *puzzle* is given, one OBJ per jigsaw piece.
        Terrain and every enabled OSM layer share one scale (see
        city2stl/city_model.py): ``mm_per_pixel`` from the export settings, and
        *z_mode* ``"auto"`` (true scale x *exaggeration* under 20 km diagonal,
        fit to ``model_height`` above), ``"true"`` or ``"fit"``.

        Parameters
        ----------
        layers : dict, optional
            Per-layer overrides, e.g. ``{"roads": {"enabled": False},
            "buildings": {"height_scale": 2}, "waterways": {"offset_mm": 1.5}}``.
        puzzle : dict, optional
            ``{"piece_mm": 200}`` (grid chosen so pieces fit) or
            ``{"cols": 3, "rows": 2}``; plus ``knob_width_mm``,
            ``knob_depth_mm``, ``clearance_mm``.
        classify_roofs : bool
            Fill missing ``roof:shape`` tags from the satellite image first (see
            classify_roof_shapes); the edited buildings are sent with the request
            because the server's OSM cache has no record of them.
        timeout : float
            Seconds to wait for the build (dense cities take minutes).
        """
        self._require_attribute("dem", "export_city_model")
        if classify_roofs:
            if self.city_data is None:
                raise RuntimeError("Call fetch_cities() before classify_roofs=True")
            self.classify_roof_shapes(estimate_roof_heights=estimate_roof_heights)
        body = {
            **self._mesh_export_body("city", name or self.region_name or "city"),
            "z_mode": z_mode,
            "exaggeration": exaggeration,
            "median_size": median_size,
            "layers": layers or {},
            # The OSM cache entry fetch_cities() used, so the build reuses it.
            "simplify_tolerance": self.settings["city"]["simplify_tolerance"],
            "min_area": self.settings["city"]["min_area"],
            "panorama_heights": self.settings["city"].get("panorama_heights", "auto"),
        }
        if puzzle:
            body["puzzle"] = puzzle
        if self._buildings_dirty and self.city_data is not None:
            body["layer_data"] = {"buildings": self.city_data["buildings"]}
            logger.info("Sending locally modified building tags with the export")

        logger.info(f"Building city model for {body['name']}…")
        task_id = self._api_request("post", "/api/export/start", json=body, model=ExportStarted)["task_id"]
        deadline = time.time() + timeout
        while True:
            st = self._api_request("get", f"/api/export/status/{task_id}", model=ExportStatus)
            if st["status"] != "running":
                break
            if time.time() > deadline:
                raise TimeoutError(f"City model not finished after {timeout:.0f} s")
            time.sleep(1.0)
        if st["status"] != "complete":
            raise RuntimeError(f"City model failed: {st.get('message')}")
        r = self._api_request_raw("get", f"/api/export/download/{task_id}", timeout=600)
        r.raise_for_status()
        logger.info(f"✓ City model built ({len(r.content):,} bytes zip)")
        return r.content
