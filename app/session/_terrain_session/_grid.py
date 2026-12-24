"""``TerrainSession`` mixin: grid decoding, projection and colouring helpers. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING

import numpy as np

from ._constants import (
    _ESA_CLASS_COLORS,
)

if TYPE_CHECKING:
    pass

logger = logging.getLogger("app.session.terrain_session")


class _GridMixin:
    """Methods of ``TerrainSession``: grid decoding, projection and colouring helpers."""

    # ------------------------------------------------------------------ #
    # Pipeline steps                                                        #
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # Layer helpers                                                         #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _rescale_layer(arr: np.ndarray, max_dim: int,
                       categorical: bool = False) -> np.ndarray:
        """Downscale *arr* so its longer axis ≤ max_dim (no-op if already smaller).

        Parameters
        ----------
        categorical : bool
            Use nearest-neighbour interpolation instead of area averaging.
            Must be True for integer class-label arrays (e.g. ESA land-cover)
            so that class IDs are not blended into non-existent intermediate values.
        """
        import cv2 as _cv2
        h, w = arr.shape[:2]
        longest = max(h, w)
        if longest <= max_dim:
            return arr
        scale = max_dim / longest
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        interp = _cv2.INTER_NEAREST if categorical else _cv2.INTER_AREA
        if arr.ndim == 2:
            return _cv2.resize(arr.astype(np.float32), (new_w, new_h),
                               interpolation=interp).astype(arr.dtype)
        # RGB / multi-channel
        return _cv2.resize(arr, (new_w, new_h), interpolation=interp)

    @staticmethod
    def _colorize_esa(arr: np.ndarray) -> np.ndarray:
        """Map ESA WorldCover class values to semantic RGB colors.

        ESA classes:
          10 = Tree cover        → forest green
          20 = Shrubland         → olive green
          30 = Grassland         → light green
          40 = Cropland          → yellow-green
          50 = Built-up          → grey
          60 = Bare/sparse veg   → tan/brown
          70 = Snow/ice          → white
          80 = Permanent water   → bright blue
          90 = Herbaceous wetland→ teal
          95 = Mangroves         → dark green
         100 = Moss/lichen       → pale green
           0 = No data/ocean     → dark blue

        Returns shape (H, W, 3) uint8.
        """
        h, w = arr.shape
        out = np.zeros((h, w, 3), dtype=np.uint8)
        for cls, rgb in _ESA_CLASS_COLORS.items():
            mask = (arr == cls)
            if mask.any():
                out[mask] = rgb
        # Any unmapped class → purple as a flag
        mapped = np.zeros((h, w), dtype=bool)
        for cls in _ESA_CLASS_COLORS:
            mapped |= (arr == cls)
        out[~mapped] = (180, 0, 180)
        return out

    def _apply_projection(self, arr: np.ndarray) -> np.ndarray:
        """Project a 2-D array to match the already-projected DEM shape.

        project_coordinates() is designed for the DEM grid and clips NaN columns
        at the projected boundary.  Applying it directly to water/ESA rasters
        (which have different input shapes) produces empty outputs.

        Instead we resize the layer to the DEM's projected shape using
        nearest-neighbour (for categorical arrays) or bilinear interpolation.
        This keeps all layers pixel-aligned with the DEM without running
        each one through the full projection pipeline.

        Returns the array unchanged when projection is 'none' or DEM not yet fetched.
        """
        proj = self.settings["projection"]["projection"]
        if proj == "none":
            return arr
        if self.dem is None:
            # DEM not fetched yet — can't determine target shape; return as-is
            return arr
        import cv2 as _cv2
        target_h, target_w = self.dem["dimensions"]
        if arr.shape == (target_h, target_w):
            return arr
        # Categorical (integer class labels) → nearest-neighbour to preserve IDs.
        # Continuous (float masks, elevation) → area/linear interpolation.
        # quick heuristic: few unique values = categorical
        unique = np.unique(arr[:10, :10])
        is_categorical = len(unique) <= 20 and np.all(arr == arr.astype(int))
        interp = _cv2.INTER_NEAREST if is_categorical else _cv2.INTER_LINEAR
        return _cv2.resize(arr.astype(np.float32), (target_w, target_h),
                           interpolation=interp)

    def _ensure_available_for_fetch(self, name: str) -> None:
        """Standardized check for fetch_* methods: bbox exists, settings valid."""
        self._ensure_bbox()
        self._validate_settings()
        logger.info(f"Fetching {name}…")

    def _prepare_array_response(
        self, values: list, h: int, w: int, dtype=np.float32
    ) -> np.ndarray:
        """Reshape flat array to (h, w) grid."""
        return np.array(values, dtype=dtype).reshape(h, w)

    @staticmethod
    def _decode_b64_grid(b64_str: str, h: int, w: int, dtype: str = "float32") -> np.ndarray:
        """Decode a base64 grid to an (h, w) float32 array.

        ``dtype`` is the response's ``<name>_dtype`` field: ``"uint8"`` grids
        (land-cover classes, water masks) map 255 back to NaN.
        """
        raw = base64.b64decode(b64_str)
        if dtype == "uint8":
            u8 = np.frombuffer(raw, dtype=np.uint8)
            out = u8.astype(np.float32)
            out[u8 == 255] = np.nan
            return out.reshape(h, w)
        return np.frombuffer(raw, dtype=np.float32).reshape(h, w)

    def _decode_grid_response(
        self, data: dict, b64_key: str, arr_key: str, h: int, w: int
    ) -> np.ndarray:
        """Decode a grid from a server response, preferring b64 over plain array."""
        if b64_key in data:
            dtype = data.get(b64_key.replace("_values_b64", "_dtype"), "float32")
            return self._decode_b64_grid(data[b64_key], h, w, dtype)
        return self._prepare_array_response(data[arr_key], h, w)

    def _project_rgb_channels(self, img: np.ndarray) -> np.ndarray:
        """Apply projection to each RGB channel independently, then stack.

        Parameters
        ----------
        img : np.ndarray
            RGB image (H, W, 3) in float32

        Returns
        -------
        np.ndarray
            Projected RGB image with NaN→black conversion
        """
        r_ch = self._apply_projection(img[:, :, 0])
        g_ch = self._apply_projection(img[:, :, 1])
        b_ch = self._apply_projection(img[:, :, 2])
        projected = np.stack([r_ch, g_ch, b_ch], axis=2)
        # NaN fills from projection → black (0)
        return np.nan_to_num(projected, nan=0.0).clip(0, 255).astype(np.uint8)

    def _log_grid_info(self, name: str, w: int, h: int, extra: str = "") -> None:
        """Log standardized grid dimension info."""
        msg = f"{name}: {w}×{h} px"
        if extra:
            msg += f"  {extra}"
        logger.info(msg)
