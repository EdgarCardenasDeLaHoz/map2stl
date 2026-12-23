"""``TerrainSession`` mixin: STL import, infill and run_all. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Union

import numpy as np

if TYPE_CHECKING:
    from ..terrain_session import TerrainSession

logger = logging.getLogger("app.session.terrain_session")


class _StlMixin:
    """Methods of ``TerrainSession``: STL import, infill and run_all."""

    # ------------------------------------------------------------------ #
    # STL import + infill                                                   #
    # ------------------------------------------------------------------ #

    def load_stl(
        self,
        path: Union[str, Path],
        bbox: dict | None = None,
        up_axis: str = "z",
        resolution_m: float = 5.0,
    ) -> TerrainSession:
        """Import an STL (or any trimesh-supported mesh) and rasterize to a heightmap.

        The mesh's XY extent is mapped to the geographic bbox so the result
        can be overlaid on terrain and city data.  No unit conversion is
        applied — the mesh Z values are stored as-is in ``self.stl_heightmap``.

        Parameters
        ----------
        path : str or Path
            Path to the mesh file (STL, OBJ, glTF, PLY, …).
        bbox : dict, optional
            Geographic extent ``{"north", "south", "east", "west"}``.
            Defaults to the currently selected region's bbox.
        up_axis : str
            Mesh axis that represents "up" (one of "x", "y", "z", "-x", "-y", "-z").
            Default "z".
        resolution_m : float
            Target grid resolution in metres per pixel (default 5 m).

        After this call:
            ``self.stl_heightmap`` : (H, W) float32 — height values in mesh units.
            ``self.stl_mask``      : (H, W) bool    — True where surface found.
        """
        from city2stl.height.stl_import import stl_to_heightmap

        target_bbox = bbox or self.bbox
        if not target_bbox:
            raise RuntimeError("Provide a bbox or call select() first.")

        logger.info(f"Loading STL: {path}")
        heightmap, mask = stl_to_heightmap(
            path,
            bbox=target_bbox,
            resolution_m=resolution_m,
            up_axis=up_axis,
        )
        n_valid = int(mask.sum())
        total = mask.size
        pct = 100 * n_valid / total if total else 0
        logger.info(f"✓ Imported {Path(path).name}: {heightmap.shape[1]}×{heightmap.shape[0]} px, "
                    f"{n_valid}/{total} surface pixels ({pct:.0f}%)  "
                    f"Z-range [{np.nanmin(heightmap):.2f}, {np.nanmax(heightmap):.2f}]")
        self.stl_heightmap: np.ndarray | None = heightmap
        self.stl_mask: np.ndarray | None = mask
        return self

    def preview_stl(self) -> None:
        """Display the imported STL heightmap as a matplotlib figure.

        Call ``load_stl()`` first.
        """
        if getattr(self, "stl_heightmap", None) is None:
            raise RuntimeError("Call load_stl() first.")

        hm = self.stl_heightmap
        mask = getattr(self, "stl_mask", None)
        h, w = hm.shape
        display_name = getattr(self, "region_name", "STL import") or "STL import"

        # Mask NaN for display
        display = np.where(mask, hm, np.nan) if mask is not None else hm
        vmin, vmax = float(np.nanmin(display)), float(np.nanmax(display))

        self._plot_geo_image(
            display,
            f"{display_name} — STL heightmap  {w}×{h} px  "
            f"Z=[{vmin:.2f}, {vmax:.2f}]",
            cmap="terrain",
            vmin=vmin,
            vmax=vmax,
        )

    def infill_heights(
        self,
        method: str = "idw",
        use_dem_baseline: bool = True,
    ) -> TerrainSession:
        """Fill NaN gaps in ``self.stl_heightmap`` using deterministic infill.

        Parameters
        ----------
        method : str
            ``"idw"``     — linear interpolation over a Delaunay triangulation
                            (smooth, recommended; see ``infill_idw``).
            ``"nearest"`` — Pure nearest-neighbour (fast, sharp boundaries).
        use_dem_baseline : bool
            If True and DEM is available, blend fill values toward the DEM
            surface far from known data (default True).

        After this call:
            ``self.infilled_heights`` : (H, W) float32 — complete heightmap,
            no NaN within the mask region.
        """
        if getattr(self, "stl_heightmap", None) is None:
            raise RuntimeError("Call load_stl() first.")

        from city2stl.height.infill import infill_idw, infill_nearest

        hm = self.stl_heightmap
        mask = getattr(self, "stl_mask", None)

        # Optionally get DEM array for blending
        dem_arr = None
        if use_dem_baseline and self.dem is not None:
            dim_h, dim_w = self.dem["dimensions"]
            dem_raw = self._decode_grid_response(
                self.dem, "dem_values_b64", "dem_values", dim_h, dim_w)

            # Resize DEM baseline to match STL heightmap if needed
            if dem_raw.shape != hm.shape:
                import cv2 as _cv2
                dem_arr = _cv2.resize(
                    dem_raw, (hm.shape[1], hm.shape[0]),
                    interpolation=_cv2.INTER_LINEAR
                )
            else:
                dem_arr = dem_raw

        logger.info(f"Infilling heights ({method})…")
        if method == "nearest":
            filled = infill_nearest(hm)
        else:
            filled = infill_idw(hm, mask=mask, dem_baseline=dem_arr)

        nan_before = int(np.isnan(hm).sum())
        nan_after = int(np.isnan(filled).sum())
        logger.info(f"✓ Infill complete: {nan_before} NaN → {nan_after} NaN  "
                    f"Z-range [{float(np.nanmin(filled)):.2f}, {float(np.nanmax(filled)):.2f}]")
        self.infilled_heights: np.ndarray | None = filled
        return self

    def run_all(self) -> TerrainSession:
        """Run the full pipeline: fetch_dem → export_puzzle → verify."""
        self.fetch_dem()
        self.show_dem()
        self.export_puzzle()
        self.verify()
        return self
