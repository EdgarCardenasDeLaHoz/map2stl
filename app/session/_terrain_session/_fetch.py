"""``TerrainSession`` mixin: layer fetch and show methods. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import base64
import logging
from io import BytesIO
from typing import TYPE_CHECKING

import matplotlib.patches as mpatches
import numpy as np
import requests
from PIL import Image

from app.api_models.terrain import DemResponse
from geo2stl.geo import bbox_diagonal_km, bbox_size_m

from ._constants import (
    _CITY_LAYER_COLORS,
    _ESA_CLASS_LABELS,
)

if TYPE_CHECKING:
    from ..terrain_session import TerrainSession

logger = logging.getLogger("app.session.terrain_session")


class _FetchMixin:
    """Methods of ``TerrainSession``: layer fetch and show methods."""

    def fetch_dem(self) -> TerrainSession:
        """POST /api/terrain/dem — fetch and store the processed DEM.

        Request parameters come primarily from settings['dem'] plus
        settings['projection'] and water.dataset.
        """
        self._ensure_available_for_fetch("DEM")
        payload = {
            **self.bbox,
            **self.settings["dem"],
            **self.settings["projection"],
            "water_dataset": self.settings["water"]["dataset"],
        }
        self.dem = self._api_request(
            "post", "/api/terrain/dem", params=payload, timeout=120, model=DemResponse)
        d = self.dem
        logger.info(f"min={d['min_elevation']:.1f} m  max={d['max_elevation']:.1f} m  "
                    f"mean={d['mean_elevation']:.1f} m  shape={d['dimensions']}")
        return self

    def show_dem(self) -> None:
        """Display the DEM as a matplotlib figure.

        Elevation values are converted from metres to pixels using the
        geographic scale of the bbox: metres-per-pixel = bbox extent in metres
        / dim. Dividing elevation (m) by metres-per-pixel gives a z value in
        pixels, so profile heights in viz.plot_data are correctly proportioned
        relative to the image dimensions.
        """
        self._require_attribute("dem", "fetch_dem")

        from app.session.viz import plot_data  # lazy: startup app.session.viz
        H, W = self.dem["dimensions"]
        grid = self._decode_grid_response(self.dem, "dem_values_b64", "dem_values", H, W)

        # Compute metres-per-pixel from the bbox geographic extent.
        lon_span_m, lat_span_m = bbox_size_m(self.bbox)
        m_per_px = max(lat_span_m, lon_span_m) / self.dem_settings["dim"]

        if m_per_px > 0:
            grid = grid / m_per_px

        plot_data(grid, name=self.region_name, bbox=self._get_extent(),
                  colormap=self.view_settings["colormap"])

    def show_water_mask(self) -> None:
        """Display the binary water mask as a matplotlib figure.

        Call fetch_water_mask() first.
        """
        self._require_attribute("water_mask", "fetch_water_mask")
        h, w = self.water_mask["water_mask_dimensions"]
        mask = np.array(
            self.water_mask["water_mask_values"], dtype=np.float32).reshape(h, w)
        pct = self.water_mask.get("water_percentage", 0)
        self._plot_geo_image(
            mask,
            f"{self.region_name} — Water mask ({pct:.1f}% water)  {w}x{h} px",
            cmap="Blues", vmin=0, vmax=1)

    def show_esa_landcover(self) -> None:
        """Display the ESA WorldCover land-cover classification raster with semantic colors.

        Call fetch_esa_landcover() first (or fetch_water_mask(), which also populates
        self.esa_landcover since both come from the same endpoint).
        """
        self._require_attribute("esa_landcover", "fetch_esa_landcover")
        h, w = self.esa_landcover["esa_dimensions"]
        esa_raw = np.array(
            self.esa_landcover["esa_values"], dtype=np.float32).reshape(h, w)
        rgb = self._colorize_esa(esa_raw)
        present = sorted({int(v) for v in np.unique(
            esa_raw) if int(v) in _ESA_CLASS_LABELS})
        patches = [
            mpatches.Patch(color=np.array(
                _ESA_CLASS_LABELS[c][1]) / 255.0, label=_ESA_CLASS_LABELS[c][0])
            for c in present
        ]
        self._plot_geo_image(
            rgb,
            f"{self.region_name} — ESA land-cover  {w}×{h} px",
            legend_handles=patches if patches else None,
            figsize=(9, 8))

    def show_satellite(self) -> None:
        """Display the satellite imagery as a matplotlib figure.

        Call fetch_satellite() first.
        """
        self._require_attribute("satellite", "fetch_satellite")
        img_bytes = base64.b64decode(self.satellite)
        img = Image.open(BytesIO(img_bytes))
        self._plot_geo_image(img, f"{self.region_name} — Satellite")

    def show_city(self) -> None:
        """Display the city raster layers as a single composite RGB image.

        Layers are blended over a dark background using fixed semantic colours:
          waterways → blue, roads → light grey, walls → purple, buildings → red/orange.
        Call fetch_cities() then composite_city_raster() first.
        """
        if self.city_raster is None:
            msg = (
                "No city raster available — "
                "skipping show_city() (bbox too large or fetch_cities() not called).")
            logger.info(msg)
            return

        h = self.city_raster["height"]
        w = self.city_raster["width"]
        composite = np.zeros((h, w, 3), dtype=np.float32)
        legend_patches = []

        for lname, color in _CITY_LAYER_COLORS.items():
            if lname not in self.city_raster:
                continue
            mask = np.array(
                self.city_raster[lname], dtype=np.float32).reshape(h, w)
            alpha = np.clip(mask, 0, 1)[:, :, np.newaxis]
            layer_rgb = np.array(color, dtype=np.float32)[
                np.newaxis, np.newaxis, :]
            composite = composite * (1 - alpha) + layer_rgb * alpha
            legend_patches.append(
                mpatches.Patch(color=tuple(c / 255 for c in color), label=lname.capitalize()))

        self._plot_geo_image(
            (composite / 255.0).clip(0, 1),
            f"{self.region_name} — City layers",
            legend_handles=legend_patches if legend_patches else None,
            figsize=(7, 7))

    def _fetch_water_endpoint(self) -> dict:
        """Call /api/terrain/water-mask and return the raw response dict.

        Shared by fetch_water_mask() and fetch_esa_landcover(). Second call
        hits the server-side cache so both methods can be called cheaply.

        The server computes sat_scale from dim and bbox geometry, then reports
        back the actual scale used in the response as ``resolution_m``.
        """
        dim = self.settings["water"]["dim"]
        params = {**self.bbox, "dim": dim,
                  "dataset": self.settings["water"]["dataset"]}
        return self._api_request(
            "get", "/api/terrain/water-mask", params=params, timeout=120
        )

    def fetch_water_mask(self, max_display_dim: int = 1000) -> TerrainSession:
        """GET /api/terrain/water-mask — fetch binary water mask (0 = land, 1 = water).

        Result stored on self.water_mask. Also populates self.esa_landcover since
        both come from the same endpoint (second call is free from cache).
        Configure via settings['water'] (dim, dataset).

        Parameters
        ----------
        max_display_dim : int
            Cap the stored array's longer axis to this many pixels (default 1000).
            The server may return very high-res masks for large regions; this keeps
            memory and display time reasonable.
        """
        self._require_attribute("bbox", "fetch_water_mask")
        logger.info("Fetching water mask…")
        data = self._fetch_water_endpoint()

        pct = data.get("water_percentage", 0.0)

        # ── Binary mask ──────────────────────────────────────────────────
        h, w = data["water_mask_dimensions"]
        mask_arr = self._decode_grid_response(
            data, "water_mask_values_b64", "water_mask_values", h, w)

        if self.settings["projection"]["projection"] != "none":
            mask_arr = self._apply_projection(mask_arr)
            logger.info(f"  → projected to {mask_arr.shape[1]}×{mask_arr.shape[0]} px")

        mask_arr = self._rescale_layer(mask_arr, max_display_dim)
        h, w = mask_arr.shape

        self.water_mask = {
            "water_mask_values":     mask_arr.ravel().tolist(),
            "water_mask_dimensions": [h, w],
            "water_pixels":          data.get("water_pixels", 0),
            "total_pixels":          data.get("total_pixels", 0),
            "water_percentage":      pct,
            "from_cache":            data.get("from_cache", False),
        }

        # ── ESA land-cover (stash raw; rescaled on fetch_esa_landcover) ─
        esa_h, esa_w = data["esa_dimensions"]
        esa_raw = self._decode_grid_response(
            data, "esa_values_b64", "esa_values", esa_h, esa_w)
        self.esa_landcover = {
            "esa_values":     esa_raw.ravel().tolist(),
            "esa_dimensions": [esa_h, esa_w],
            "from_cache":     data.get("from_cache", False),
            "_rescaled":      False,
        }

        self._log_grid_info("Water coverage", w, h, f"{pct:.1f}%")
        return self

    def fetch_esa_landcover(self, max_display_dim: int = 1000) -> TerrainSession:
        """GET /api/terrain/water-mask — fetch ESA WorldCover land-cover class raster.

        Returns raw ESA class values (10=tree cover, 20=shrub, 30=grass, 40=crop,
        50=built-up, 60=bare, 70=snow, 80=water, 90=wetland, 95=mangrove, 100=moss).
        Result stored on self.esa_landcover.

        If fetch_water_mask() was already called the raw data is already cached on
        self.esa_landcover — this method just applies projection + rescaling.
        Configure via settings['water'] (dim, dataset).

        Parameters
        ----------
        max_display_dim : int
            Cap the stored array's longer axis to this many pixels (default 1000).
        """
        self._require_attribute("bbox", "fetch_esa_landcover")

        if self.esa_landcover is None:
            logger.info("Fetching ESA land-cover…")
            data = self._fetch_water_endpoint()
            esa_h, esa_w = data["esa_dimensions"]
            esa_raw = self._decode_grid_response(
                data, "esa_values_b64", "esa_values", esa_h, esa_w)
            self.esa_landcover = {
                "esa_values":     esa_raw.ravel().tolist(),
                "esa_dimensions": [esa_h, esa_w],
                "from_cache":     data.get("from_cache", False),
                "_rescaled":      False,
            }
            # Also populate water_mask if not yet done
            if self.water_mask is None:
                h0, w0 = data["water_mask_dimensions"]
                m0 = self._decode_grid_response(
                    data, "water_mask_values_b64", "water_mask_values", h0, w0)
                m0 = self._rescale_layer(m0, max_display_dim)
                h0, w0 = m0.shape
                self.water_mask = {
                    "water_mask_values":     m0.ravel().tolist(),
                    "water_mask_dimensions": [h0, w0],
                    "water_pixels":          data.get("water_pixels", 0),
                    "total_pixels":          data.get("total_pixels", 0),
                    "water_percentage":      data.get("water_percentage", 0.0),
                    "from_cache":            data.get("from_cache", False),
                }

        # Apply projection + rescale if not yet done
        if not self.esa_landcover.get("_rescaled", False):
            h, w = self.esa_landcover["esa_dimensions"]
            esa_arr = self._prepare_array_response(
                self.esa_landcover["esa_values"], h, w)

            if self.settings["projection"]["projection"] != "none":
                esa_arr = self._apply_projection(esa_arr)
                logger.info(f"  → projected to {esa_arr.shape[1]}×{esa_arr.shape[0]} px")

            esa_arr = self._rescale_layer(
                esa_arr, max_display_dim, categorical=True)
            h, w = esa_arr.shape
            self.esa_landcover["esa_values"] = esa_arr.ravel().tolist()
            self.esa_landcover["esa_dimensions"] = [h, w]
            self.esa_landcover["_rescaled"] = True

        h, w = self.esa_landcover["esa_dimensions"]
        self._log_grid_info("ESA land-cover", w, h)
        return self

    def fetch_satellite(self) -> TerrainSession:
        """Fetch base64-encoded JPEG satellite image for bbox.

        GET /api/terrain/satellite fetches the image and stores it on
        self.satellite as a base64 string. Uses settings['satellite']['dim'] for
        resolution and settings['projection'] for optional alignment with the DEM.
        """
        self._require_attribute("bbox", "fetch_satellite")
        params = {**self.bbox, "dim": self.settings["satellite"]["dim"]}
        logger.info("Fetching satellite image…")
        data = self._api_request(
            "get", "/api/terrain/satellite", params=params, timeout=300
        )
        self.satellite = data["image"]
        logger.info(f"Satellite image received ({len(self.satellite) // 1024} KB base64)")

        # Apply projection per-channel so satellite aligns with the projected DEM
        if self.settings["projection"]["projection"] != "none":
            img_bytes = base64.b64decode(self.satellite)
            img = np.array(Image.open(BytesIO(img_bytes)).convert(
                "RGB"), dtype=np.float32)
            # Project each RGB channel independently
            projected = self._project_rgb_channels(img)
            buf = BytesIO()
            Image.fromarray(projected).save(buf, format="JPEG", quality=85)
            self.satellite = base64.b64encode(buf.getvalue()).decode()
            logger.info(f"  → projected to {projected.shape[1]}×{projected.shape[0]} px "
                        f"({len(self.satellite) // 1024} KB)")

        return self

    def merge_dem(self, layers: list) -> TerrainSession:
        """POST /api/composite/dem-merge — composite multiple elevation/mask layers into one DEM.

        Each layer is a dict matching MergeLayerSpec:
          {
            "source":     "local" | "h5_local" | "SRTMGL1" | ...,
            "dim":        300,
            "blend_mode": "base" | "replace" | "blend" | "rivers" | "max" | "min",
            "weight":     1.0,
            "processing": {   # all optional
              "smooth_sigma": 0.0,
              "sharpen": False,
              "clip_min": None, "clip_max": None,
              "normalize": False, "invert": False,
              "extract_rivers": False, "river_max_width_px": 8,
            },
            "label": None,
          }

        Result is stored as self.dem (same shape as fetch_dem() output) so it can
        be used directly with export_puzzle() and show_dem().
        """
        if not self.bbox:
            raise RuntimeError("Call select() before merge_dem()")
        payload = {
            "bbox":   self.bbox,
            "dim":    self.settings["dem"]["dim"],
            "layers": layers,
        }
        logger.info(f"Merging {len(layers)} DEM layer(s)…")
        self.dem = self._api_request(
            "post", "/api/composite/dem-merge", json=payload, timeout=300
        )
        d = self.dem
        logger.info(f"min={d['min_elevation']:.1f} m  max={d['max_elevation']:.1f} m  "
                    f"mean={d['mean_elevation']:.1f} m  shape={d['dimensions']}  "
                    f"layers={d.get('layer_count', len(layers))}")
        return self

    def fetch_cities(self) -> TerrainSession:
        """POST /api/cities — fetch OSM building/road/waterway data for bbox.

        Result stored on self.city_data. Configure via settings['city'].
        OSM data is only available for small regions (≤15 km diagonal).
        """
        self._require_attribute("bbox", "fetch_cities")

        # Pre-check bbox size to provide better error message
        diag_km = bbox_diagonal_km(self.bbox)

        if diag_km > 15:
            msg1 = f"⚠️  OSM city data requires bbox ≤15 km diagonal (current: {diag_km:.1f} km)"
            msg2 = f"   Current region: {diag_km:.0f} km × {diag_km:.0f} km (too large)"
            logger.info(msg1)
            logger.info(msg2)
            logger.info("   💡 Tip: Select a city-scale region or draw a smaller bounding box")
            self.city_data = None
            return self

        payload = {
            **self.bbox,
            "layers":             self.settings["city"]["layers"],
            "simplify_tolerance": self.settings["city"]["simplify_tolerance"],
            "min_area":           self.settings["city"]["min_area"],
            "panorama_heights":   self.settings["city"].get("panorama_heights", "auto"),
        }
        logger.info(f"Fetching OSM city data (bbox: {diag_km:.1f} km diagonal)…")
        try:
            r = self._api_request_raw(
                "post", "/api/cities", json=payload, timeout=120
            )

            # Handle oversized bbox (422) or other errors gracefully
            if r.status_code == 422:
                try:
                    error_msg = r.json().get("error", r.text)
                except Exception:
                    error_msg = "Bounding box too large"
                logger.warning(f"⚠️  {error_msg}")
                logger.info("   💡 Use a smaller region (≤10 km diagonal for best results)")
                self.city_data = None
                return self
            elif r.status_code == 400:
                try:
                    error_msg = r.json().get("error", r.text)
                except Exception:
                    error_msg = r.text
                logger.warning(f"⚠️  Invalid request: {error_msg}")
                self.city_data = None
                return self

            r.raise_for_status()
            self.city_data = r.json()
            self._buildings_dirty = False
            n_buildings = len(self.city_data.get(
                "buildings", {}).get("features", []))
            n_roads = len(self.city_data.get("roads", {}).get("features", []))
            n_waterways = len(self.city_data.get(
                "waterways", {}).get("features", []))
            logger.info(f"✓ Fetched {n_buildings} buildings, {n_roads} roads, {n_waterways} waterways")
        except requests.exceptions.RequestException as e:
            logger.warning(f"⚠️  Network error: {e}")
            logger.info(f"   Make sure the server is running on {self._base}")
            self.city_data = None

        return self

    def fetch_hydrology(self, max_display_dim: int = 1000) -> TerrainSession:
        """GET /api/terrain/hydrology — fetch river hydrology as a depression grid.

        Source is controlled by ``settings['hydrology']['source']``:

        * ``'natural_earth'`` — global Natural Earth dataset (3 tiers, no download).
          Uses ``scale_m`` (10 / 50 / 110).
        * ``'hydrorivers'`` — HydroRIVERS ~500 m detail. Regional shapefiles are
          downloaded on first use (~30–100 MB each) and cached permanently under
          ``cache/hydrorivers/``.  Uses ``min_order`` and ``order_exponent``.

        Parameters
        ----------
        max_display_dim : int
            Cap the stored array's longer axis (default 1000).

        Returns
        -------
        self
        """
        self._ensure_available_for_fetch("hydrology")

        hydr = self.settings["hydrology"]
        source = hydr.get("source", "hydrorivers")
        depression_m = hydr.get("depression_m", -5.0)
        scale_m = hydr.get("scale_m", 10)
        min_order = hydr.get("min_order", 3)
        order_exponent = hydr.get("order_exponent", 1.5)
        width_factor = hydr.get("width_factor", 1.0)

        import time as _time

        if source == "hydrorivers":
            logger.info(f"Fetching HydroRIVERS hydrology "
                        f"(min_order={min_order}, depression={depression_m} m)...")
            logger.info("  First call per region: downloads shapefile (~200 MB) + builds parquet")
            logger.info("  Subsequent calls: parquet bbox read (<1 sec) + rasterize")
        else:
            logger.info(f"Fetching Natural Earth hydrology (scale_m={scale_m})...")

        params = {
            "north":          self.bbox["north"],
            "south":          self.bbox["south"],
            "east":           self.bbox["east"],
            "west":           self.bbox["west"],
            "dim":            self.settings["dem"]["dim"],
            "source":         source,
            "depression_m":   depression_m,
            "scale_m":        scale_m,
            "min_order":      min_order,
            "order_exponent": order_exponent,
            "width_factor":   width_factor,
        }

        t0 = _time.perf_counter()
        try:
            resp = self._api_request(
                "get", "/api/terrain/hydrology", params=params, timeout=600)
        except Exception as e:
            dt = _time.perf_counter() - t0
            logger.warning(f"  Hydrology API request failed after {dt:.1f}s: {e}")
            self.hydrology = None
            return self
        dt_api = _time.perf_counter() - t0
        logger.info(f"  API response in {dt_api:.1f}s")

        if "error" in resp:
            logger.warning(f"  {resp['error']}")
            self.hydrology = None
            return self

        feature_count = resp.get("feature_count", 0)
        if feature_count == 0:
            logger.info("  No rivers found in region")
            self.hydrology = None
            return self

        logger.info(f"  {feature_count} river features found")

        t_post = _time.perf_counter()
        h, w = resp["river_grid_dimensions"]
        river_grid = self._decode_grid_response(
            resp, "river_grid_values_b64", "river_grid_values", h, w)
        river_grid = self._rescale_layer(river_grid, max_display_dim)

        # Match DEM dimensions exactly if already fetched
        if self.dem and "dimensions" in self.dem:
            dem_h, dem_w = self.dem["dimensions"]
            try:
                from scipy.ndimage import zoom
                z_h = dem_h / river_grid.shape[0]
                z_w = dem_w / river_grid.shape[1]
                river_grid = zoom(river_grid, (z_h, z_w), order=1)
                logger.info(f"  Resized hydrology to match DEM: {dem_w}x{dem_h}")
            except ImportError:
                logger.warning("  Warning: scipy not available, skipping DEM dimension match")

        h, w = river_grid.shape
        self.hydrology = {
            "river_grid_values":      river_grid.ravel().tolist(),
            "river_grid_dimensions":  [h, w],
            "feature_count":          feature_count,
            "source":                 resp.get("source", source),
            "depression_m":           depression_m,
        }

        dt_post = _time.perf_counter() - t_post
        dt_total = _time.perf_counter() - t0
        logger.info(f"  Post-processing: {dt_post:.1f}s (prepare array + rescale)")
        logger.info(f"  Hydrology complete: {w}x{h} px, {dt_total:.1f}s total "
                    f"(API={dt_api:.1f}s, post={dt_post:.1f}s)")
        return self

    def show_hydrology(self) -> None:
        """Display the river/hydrology grid as a matplotlib figure.

        Call fetch_hydrology() first.
        """
        self._require_attribute("hydrology", "fetch_hydrology")
        h, w = self.hydrology["river_grid_dimensions"]
        river_grid = np.array(self.hydrology["river_grid_values"],
                              dtype=np.float32).reshape(h, w)
        src = self.hydrology.get("source", "natural_earth")
        src_label = "HydroRIVERS" if src == "hydrorivers" else "Natural Earth"
        self._plot_geo_image(
            river_grid,
            f"{self.region_name} — {src_label} hydrology  {w}×{h} px",
            cmap="Blues_r",
            vmin=self.hydrology["depression_m"],
            vmax=0)
