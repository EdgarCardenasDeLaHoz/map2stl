"""
core/city/height/train -- Server-side training orchestration.

Pure training code lives in city2stl.height.train.  Tile collection lives in
city2stl.height.tiles; this module keeps the training CLI.

Usage (standalone):
  python -m app.server.core.city.height.train \
      --cities Barcelona Granada \
      --epochs 50 \
      --output models/height_unet.pt

Usage (session):
  s.train_height_model(cities=["Barcelona"], epochs=50)
"""

from __future__ import annotations

import logging
from pathlib import Path

from city2stl.height.tiles import collect_tiles
from city2stl.height.train import TrainConfig, train

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    """Collect tiles and train the height U-Net (the ``python -m`` entry point)."""
    import argparse

    ap = argparse.ArgumentParser(description="Train U-Net height predictor")
    ap.add_argument("--cities", nargs="+", default=["Barcelona"])
    ap.add_argument("--epochs", type=int, default=50)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--tile-dir", type=Path, default=Path("cache/height_tiles"))
    ap.add_argument(
        "--output", type=Path,
        default=Path(__file__).resolve().parents[6] / "models" / "height_unet.pt"
    )
    ap.add_argument("--tiles-per-city", type=int, default=100)
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    print(f"Collecting tiles for: {args.cities}")
    paths = collect_tiles(
        args.cities,
        tile_dir=args.tile_dir,
        tiles_per_city=args.tiles_per_city,
    )
    print(f"Collected {len(paths)} tiles -> training")

    cfg = TrainConfig(
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        device=args.device,
    )
    result = train(paths, args.output, cfg)
    print(
        f"Training complete.  Best val loss: {result['best_val_loss']:.4f}  "
        f"Checkpoint: {result['checkpoint']}"
    )


if __name__ == "__main__":
    main()
