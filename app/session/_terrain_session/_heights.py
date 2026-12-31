"""``TerrainSession`` mixin: building height estimation. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
from typing import Self

import numpy as np

from city2stl.height import HeightResult, merge_height_rasters
from city2stl.height.providers.copernicus import CopernicusProvider
from city2stl.height.providers.ghsl import GHSLProvider
from city2stl.height.providers.lidar_3dep import LiDAR3DEPProvider
from city2stl.height.providers.ndsm import NDSMProvider
from city2stl.height.providers.open_buildings import OpenBuildingsProvider
from city2stl.height.providers.wsf3d import WSF3DProvider
from city2stl.heights import enhance_buildings_with_raster
from geo2stl.opentopo import get_api_key

logger = logging.getLogger("app.session.terrain_session")


class _HeightsMixin:
    """Methods of ``TerrainSession``: building height estimation."""

    # ── Building height estimation ────────────────────────────────────

    def fetch_building_heights(
        self,
        providers: list[str] | None = None,
    ) -> Self:
        """Fetch building heights from multiple data sources and merge.

        Runs locally (no server round-trip) — each provider downloads its
        own data and caches it under ``cache/<namespace>/``.

        Parameters
        ----------
        providers : list of provider names to query, in **ascending** priority.
            Defaults to ``["wsf3d", "google3d"]``.
            Available providers:
            ``"wsf3d"``          — DLR World Settlement Footprint 3D (~90 m, global)
            ``"ghsl"``           — JRC GHS-BUILT-H global (~100 m, global, Phase 1b)
            ``"open_buildings"`` — Google Open Buildings (~5 m, developing regions, Phase 1b)
            ``"ndsm"``           — GLO-30 minus SRTM (~30 m, 56°S–60°N)
            ``"copernicus"``     — Copernicus EU Building Height (~10 m, Europe only)
            ``"lidar_3dep"``     — USGS 3DEP LiDAR nDSM (~1 m, US only)
            ``"google3d"``       — Google Photorealistic 3D Tiles (~1 m, API key)

        After this call ``self.building_heights`` holds a ``HeightResult``
        with the merged raster.

        Returns self for chaining.
        """
        self._ensure_bbox()

        if providers is None:
            providers = ["wsf3d", "google3d"]

        from city2stl.height.providers.google_3d import (
            Google3DProvider,  # lazy: patched test_session_e2e.py
        )

        north = self.bbox["north"]
        south = self.bbox["south"]
        east = self.bbox["east"]
        west = self.bbox["west"]
        bbox = (north, south, east, west)

        # Target raster dimensions — match DEM if available, else default
        if self.dem is not None:
            dim_h, dim_w = self.dem["dimensions"]
        else:
            dim_side = self.settings["dem"]["dim"]
            dim_h = dim_w = dim_side
        dim = (dim_h, dim_w)

        # Build DEM array for DSM→height subtraction (google3d needs it)
        dem_arr = None
        if self.dem is not None:
            dem_arr = self._decode_grid_response(
                self.dem, "dem_values_b64", "dem_values", dim_h, dim_w)

        # Registry of available providers
        _registry = {
            "wsf3d": lambda: WSF3DProvider(),
            "ndsm": lambda: NDSMProvider(api_key=get_api_key()),
            "copernicus": lambda: CopernicusProvider(),
            "lidar_3dep": lambda: LiDAR3DEPProvider(api_key=get_api_key()),
            "ghsl": lambda: GHSLProvider(),
            "open_buildings": lambda: OpenBuildingsProvider(),
            "google3d": lambda: Google3DProvider(),
        }

        results: list[HeightResult] = []
        failures: list[str] = []
        for name in providers:
            factory = _registry.get(name)
            if factory is None:
                logger.warning(f"⚠️  Unknown height provider: {name}")
                continue
            provider = factory()
            if not provider.covers(bbox):
                logger.info(f"  {name}: no coverage for this bbox, skipping")
                continue
            logger.info(f"  {name}: fetching…")
            try:
                if name == "google3d" and dem_arr is not None:
                    hr = provider.fetch_heights(bbox, dim, dem=dem_arr)
                else:
                    hr = provider.fetch_heights(bbox, dim)
                n_valid = int(np.sum(~np.isnan(hr.raster)))
                total = hr.raster.size
                pct = 100 * n_valid / total if total else 0
                logger.info(f"✓ {n_valid}/{total} pixels ({pct:.0f}%)")
                results.append(hr)
            except Exception as exc:  # noqa: BLE001 reason: one failing provider is skipped; if every provider fails below, the failures are raised
                logger.warning(f"⚠️ {exc}")
                failures.append(f"{name}: {exc}")

        if results:
            merged = merge_height_rasters(results, target_shape=dim)
            n_valid = int(np.sum(~np.isnan(merged.raster)))
            total = merged.raster.size
            pct = 100 * n_valid / total if total else 0
            logger.info(f"✓ Merged building heights: {n_valid}/{total} pixels "
                        f"({pct:.0f}%) from {len(results)} source(s)")
            self.building_heights = merged
        elif failures:
            raise RuntimeError("every building height provider failed: " + "; ".join(failures))
        else:
            logger.warning("⚠️  No building height data available")
            self.building_heights = None

        return self

    def enrich_buildings_with_heights(
        self,
        providers: list[str] | None = None,
        source_name: str | None = None,
    ) -> Self:
        """Apply inferred building heights to the cached OSM building GeoJSON.

        Convenience wrapper that:
        1. Calls ``fetch_building_heights(providers)`` if not already done.
        2. Calls ``enhance_buildings_with_raster()`` on ``self.city_data["buildings"]``
           using the merged raster from ``self.building_heights``.
        3. Updates ``self.city_data["buildings"]`` in-place so downstream
           ``export_city_model()`` sees the enriched heights.

        Only buildings whose ``height_source`` is ``"default"`` are modified —
        those with an explicit OSM ``height`` or ``building:levels`` tag are left
        unchanged.

        Parameters
        ----------
        providers : passed to ``fetch_building_heights()`` when heights haven't
            been fetched yet.  Defaults to ``["wsf3d", "google3d"]``.
        source_name : label written to ``height_source`` for enhanced buildings.
            Defaults to the provider list joined by ``"+"`` (e.g. ``"wsf3d+google3d"``).

        Returns self for chaining.
        """
        if self.city_data is None:
            raise RuntimeError("Call fetch_cities() before enrich_buildings_with_heights()")

        # Fetch heights if not already available
        if getattr(self, "building_heights", None) is None:
            self.fetch_building_heights(providers)

        if self.building_heights is None:
            logger.warning("⚠️  No building heights available — skipping enrichment")
            return self


        north = self.bbox["north"]
        south = self.bbox["south"]
        east = self.bbox["east"]
        west = self.bbox["west"]
        bbox = (north, south, east, west)

        effective_source = source_name or (
            "+".join(providers) if providers else "height_raster"
        )

        result = enhance_buildings_with_raster(
            self.city_data["buildings"],
            self.building_heights.raster,
            bbox,
            confidence_raster=self.building_heights.confidence,
            source_name=effective_source,
        )
        self.city_data["buildings"] = result["buildings"]
        self._buildings_dirty = True
        stats = result["stats"]
        logger.info(f"Building enrichment: {stats['enhanced']}/{stats['total']} updated "
                    f"({stats['unchanged']} had OSM data, {stats['no_data']} no raster coverage)")
        return self
