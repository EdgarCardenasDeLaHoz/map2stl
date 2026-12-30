"""``TerrainSession`` mixin: roof shape classification and height-model methods. Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import base64
import logging
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Union

import numpy as np
from PIL import Image

if TYPE_CHECKING:
    from ..terrain_session import TerrainSession

logger = logging.getLogger("app.session.terrain_session")


class _RoofMLMixin:
    """Methods of ``TerrainSession``: roof shape classification and height-model methods."""

    # ------------------------------------------------------------------ #
    # Roof shape classification (ROOF-2)                                    #
    # ------------------------------------------------------------------ #

    def classify_roof_shapes(
        self,
        satellite_rgb: np.ndarray | list[np.ndarray] | None = None,
        height_raster: np.ndarray | None = None,
        estimate_roof_heights: bool = False,
        overwrite: bool = False,
        acquisition_months: list[int] | None = None,
        acquisition_hours: list[int] | None = None,
        cnn_model: str | object | None = None,
        use_model: bool = True,
    ) -> TerrainSession:
        """Classify ``roof:shape`` (and optionally ``roof:height``) for buildings.

        Calls :func:`city2stl.roof_classifier.classify_roof_shapes` on
        ``self.city_data["buildings"]`` and updates the GeoJSON in-place.

        Only buildings without an existing ``roof:shape`` tag are updated
        unless *overwrite* is ``True``.

        Parameters
        ----------
        satellite_rgb : ndarray or list of ndarray, optional
            H×W×3 uint8 satellite image(s) aligned to the current bbox.
            Defaults to ``self.satellite`` (if already fetched).
            Pass a list of N images for multi-temporal pseudo-stereo analysis.
        height_raster : ndarray, optional
            H×W float32 DEM / nDSM aligned to the current bbox.  Defaults to
            ``self.building_heights.raster`` when available.
        estimate_roof_heights : bool
            If True, also fill ``roof:height`` from the elevation profile.
        overwrite : bool
            Replace existing ``roof:shape`` tags.  Default False.
        acquisition_months : list of int, optional
            Month (1–12) for each image in the temporal stack.
        acquisition_hours : list of int, optional
            Hour of day (0–23 local solar) for each image in the stack.
        cnn_model : str or RoofNet instance, optional
            Torchvision model name string or a ``RoofNet`` instance loaded
            via :meth:`load_roof_model`.  When ``None`` (default) the session
            uses a pre-loaded ``RoofNet`` if one was set via
            ``load_roof_model()``, otherwise the CNN step is skipped
            (there are no trained weights for a bare architecture name).
        use_model : bool
            Let the trained ``roof_shape_gbm`` checkpoint answer first,
            reading its own zoom-18 tiles per building instead of the
            city-wide image, which the 400-tile cap degrades to roughly a
            metre per pixel.  Default True; the hand-written signal cascade
            still covers whatever the model cannot measure, and the whole
            path is inert when the checkpoint is missing.

        Returns self for chaining.
        """
        if self.city_data is None:
            raise RuntimeError("Call fetch_cities() before classify_roof_shapes()")

        # ── Resolve satellite image ────────────────────────────────────
        # `self.satellite` holds a base64 PNG, which is what the server sends
        # and what the viewer wants back, but the classifier measures pixels
        # and needs an array. Decode here so no caller has to know that.
        if satellite_rgb is None:
            satellite_rgb = self.satellite_array()
        elif isinstance(satellite_rgb, str):
            satellite_rgb = self.satellite_array(satellite_rgb)
        elif isinstance(satellite_rgb, list):
            satellite_rgb = [self.satellite_array(s) if isinstance(s, str)
                             else s for s in satellite_rgb]
        if satellite_rgb is None:
            # The trained model reads its own per-building tiles, so it does
            # not need the city-wide image the signal cascade measures. Only
            # the cascade is blocked without one.
            from city2stl import roof_model as _roof_model

            if not (use_model and _roof_model.load() is not None):
                logger.warning("⚠️  No satellite image available — call fetch_satellite() first")
                return self

        # ── Resolve height raster ──────────────────────────────────────
        if height_raster is None:
            bh = getattr(self, "building_heights", None)
            if bh is not None:
                height_raster = getattr(bh, "raster", None)

        # ── Resolve CNN model ──────────────────────────────────────────
        if cnn_model is None:
            cnn_model = getattr(self, "_roof_model", None)

        # ── Build bbox tuple ───────────────────────────────────────────
        north = self.bbox["north"]
        south = self.bbox["south"]
        east = self.bbox["east"]
        west = self.bbox["west"]
        bbox = (north, south, east, west)

        from city2stl.roof_classifier import classify_roof_shapes as _classify

        result = _classify(
            self.city_data["buildings"],
            satellite_rgb,
            bbox,
            height_raster=height_raster,
            estimate_roof_heights=estimate_roof_heights,
            overwrite=overwrite,
            acquisition_months=acquisition_months,
            acquisition_hours=acquisition_hours,
            cnn_model=cnn_model,
            use_model=use_model,
        )

        self.city_data["buildings"] = result
        self._buildings_dirty = True
        stats = result.get("_stats", {})
        logger.info(f"Roof classification: {stats.get('classified', 0)}/{stats.get('total', 0)} classified "
                    f"({stats.get('unchanged', 0)} already tagged, {stats.get('skipped', 0)} skipped)")
        return self

    def satellite_array(self, b64: str | None = None) -> np.ndarray | None:
        """The satellite image as an H×W×3 uint8 array, or None if unfetched."""
        b64 = self.satellite if b64 is None else b64
        if b64 is None:
            return None
        img = Image.open(BytesIO(base64.b64decode(b64))).convert("RGB")
        return np.array(img, dtype=np.uint8)

    # ------------------------------------------------------------------ #
    # RoofNet checkpoint loading                                            #
    # ------------------------------------------------------------------ #

    def load_roof_model(self, checkpoint_path: str) -> TerrainSession:
        """Load a ``RoofNet`` checkpoint and register it for use in
        :meth:`classify_roof_shapes`.

        The checkpoint is expected to be a ``torch.save``'d ``RoofNet``
        instance (full model, not state_dict).  After loading the model is
        switched to evaluation mode and stored on ``self._roof_model``.

        Parameters
        ----------
        checkpoint_path : str or path-like
            Path to the ``.pt`` file produced by ``RoofNet.saveto()``.

        Returns self for chaining.
        """
        try:
            import torch
        except ImportError as exc:
            raise RuntimeError(
                "PyTorch is required to load a RoofNet checkpoint. "
                "Install it with: pip install torch"
            ) from exc

        model = torch.load(
            checkpoint_path, map_location="cpu", weights_only=False
        )
        model.eval()
        self._roof_model = model
        logger.info(f"RoofNet loaded: {checkpoint_path}")
        return self

    # ------------------------------------------------------------------ #
    # STL import + infill                                                   #
    # ------------------------------------------------------------------ #

    def predict_heights(
        self,
        model: str = "pretrained",
        checkpoint: Union[str, Path] | None = None,
        device: str = "cpu",
    ) -> TerrainSession:
        """Predict building heights from satellite imagery using a CNN.

        Requires ``self.satellite`` to be populated (call ``fetch_satellite()``
        first).  Uses OSM / Phase-1 heights in ``self.building_heights`` as
        calibration data when available.

        Parameters
        ----------
        model : str
            ``"pretrained"`` — Depth Anything V2 Small (HuggingFace, zero-shot,
            calibrated to metres using known OSM heights in the tile).
            ``"unet"``       — Trained U-Net checkpoint (see
            ``train_height_model()``).  Requires ``checkpoint`` path.
        checkpoint : str or Path, optional
            Path to a U-Net .pt checkpoint.  Defaults to
            ``models/height_unet.pt`` in the project root.
        device : str
            ``"cpu"`` or ``"cuda"``.

        After this call:
            ``self.predicted_heights`` : HeightResult with (H, W) float32
            raster in metres and per-pixel confidence.

        Returns self for chaining.
        """
        from city2stl.height.predict import predict as _predict

        if getattr(self, "satellite", None) is None:
            raise RuntimeError("Call fetch_satellite() before predict_heights().")

        # Decode satellite RGB
        import base64 as _b64
        sat_b64 = self.satellite.get("image_b64") or self.satellite.get("data")
        if sat_b64 is None:
            raise RuntimeError(
                "Satellite data not found in self.satellite.  "
                "Expected 'image_b64' or 'data' key."
            )
        sat_bytes = _b64.b64decode(sat_b64)
        sat_rgb = np.array(Image.open(BytesIO(sat_bytes)).convert("RGB"))

        # Known heights for calibration
        known_heights = None
        if getattr(self, "building_heights", None) is not None:
            known_heights = self.building_heights.raster

        north = self.bbox["north"]
        south = self.bbox["south"]
        east = self.bbox["east"]
        west = self.bbox["west"]
        bbox = (north, south, east, west)

        ckpt = Path(checkpoint) if checkpoint else None

        logger.info(f"Running height prediction (model={model!r})…")
        result = _predict(
            sat_rgb,
            known_heights,
            bbox,
            model=model,
            checkpoint=ckpt,
            device=device,
        )
        n_valid = int(np.sum(~np.isnan(result.raster)))
        total = result.raster.size
        logger.info(f"✓ Predicted heights: {n_valid}/{total} pixels  "
                    f"range=[{float(np.nanmin(result.raster)):.1f}, "
                    f"{float(np.nanmax(result.raster)):.1f}] m  "
                    f"source={result.source_name}")
        self.predicted_heights = result
        return self

    def train_height_model(
        self,
        cities: list | None = None,
        epochs: int = 50,
        batch_size: int = 8,
        lr: float = 1e-4,
        device: str = "cpu",
        output: Union[str, Path] | None = None,
        tiles_per_city: int = 100,
        providers: list | None = None,
    ) -> dict:
        """Collect training tiles and train the U-Net height predictor.

        Phase 2.2 of the ML height work (docs/history/ml-height/README.md).

        Parameters
        ----------
        cities : list of city names to collect tiles from.
            Available: ``"Barcelona"``, ``"Granada"``, ``"Cartagena"``.
            Defaults to ``["Barcelona"]``.
        epochs : number of training epochs (default 50).
        batch_size : mini-batch size (default 8).
        lr : learning rate (default 1e-4).
        device : ``"cpu"`` or ``"cuda"``.
        output : Path to save checkpoint.  Defaults to
            ``<project_root>/models/height_unet.pt``.
        tiles_per_city : max tiles to collect per city (default 100).
        providers : height provider names for tile collection.
            Defaults to ``["ndsm", "wsf3d", "google3d"]``.

        Returns
        -------
        dict with ``best_val_loss``, ``epochs_trained``, ``n_train``,
        ``n_val``, ``checkpoint``.
        """
        from app.server.core.city.height.train import collect_tiles
        from city2stl.height.train import (
            _DEFAULT_CITIES,
            TrainConfig,
        )
        from city2stl.height.train import (
            train as _train,
        )

        cities = cities or ["Barcelona"]
        providers = providers or ["ndsm", "wsf3d"]

        # Validate city names
        unknown = [c for c in cities if c not in _DEFAULT_CITIES]
        if unknown:
            raise ValueError(
                f"Unknown cities: {unknown}.  "
                f"Available: {list(_DEFAULT_CITIES)}"
            )

        project_root = Path(__file__).resolve().parents[3]
        from geo2stl import cache as _gc
        tile_dir = Path(_gc.CACHE_ROOT) / "height_tiles"
        default_output = project_root / "models" / "height_unet.pt"
        output_path = Path(output) if output else default_output

        logger.info(f"Collecting tiles for {cities} from providers {providers}…")
        tile_paths = collect_tiles(
            cities,
            tile_dir=tile_dir,
            providers=providers,
            tiles_per_city=tiles_per_city,
        )
        logger.info(f"Collected {len(tile_paths)} tiles total")

        if not tile_paths:
            raise RuntimeError(
                "No tiles collected.  Check provider availability or city coverage."
            )

        cfg = TrainConfig(
            epochs=epochs,
            batch_size=batch_size,
            lr=lr,
            device=device,
        )

        logger.info(f"Training U-Net ({cfg.epochs} epochs, device={device})…")
        result = _train(tile_paths, output_path, cfg)
        logger.info(f"✓ Training complete  best_val_loss={result['best_val_loss']:.4f}  "
                    f"checkpoint={result['checkpoint']}")
        return result
