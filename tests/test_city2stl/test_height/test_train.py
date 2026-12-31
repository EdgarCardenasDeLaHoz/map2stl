"""Tests for core/city/height/train.py — U-Net height model training pipeline.

Uses synthetic small datasets and mocks to avoid GPU or real provider calls.
All torch-dependent tests are auto-skipped when torch is not installed.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _make_npz(path: Path, tile_size: int = 8) -> Path:
    """Write a minimal synthetic tile .npz file."""
    rng = np.random.default_rng(42)
    rgb = rng.random((3, tile_size, tile_size), dtype="float32")
    height = rng.uniform(5.0, 30.0, (1, tile_size, tile_size)).astype("float32")
    np.savez_compressed(path, rgb=rgb.astype(np.float32), height=height.astype(np.float32))
    return path


def _make_tiles(tmp_path: Path, n: int = 10, tile_size: int = 8) -> list[Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    return [_make_npz(tmp_path / f"tile_{i:03d}.npz", tile_size) for i in range(n)]


def _torch_available() -> bool:
    try:
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


_skip_without_torch = pytest.mark.skipif(not _torch_available(), reason="torch not installed")


def torch_required(test):
    """Opt-in ``ml`` test (run with ``-m ml``); still skips cleanly without torch."""
    return pytest.mark.ml(_skip_without_torch(test))


# ──────────────────────────────────────────────────────────────────────────────
# gradient_loss
# ──────────────────────────────────────────────────────────────────────────────

class TestGradientLoss:
    @torch_required
    def test_perfect_prediction_gives_zero_gradient_loss(self):
        import torch

        from city2stl.height.train import gradient_loss

        t = torch.ones(2, 1, 16, 16)
        loss = gradient_loss(t, t)
        assert float(loss.item()) == pytest.approx(0.0, abs=1e-6)

    @torch_required
    def test_loss_positive_for_different_tensors(self):
        import torch

        from city2stl.height.train import gradient_loss

        torch.manual_seed(0)
        pred = torch.rand(2, 1, 16, 16)
        target = torch.rand(2, 1, 16, 16)
        loss = gradient_loss(pred, target)
        assert float(loss.item()) > 0.0

    @torch_required
    def test_loss_is_scalar(self):
        import torch

        from city2stl.height.train import gradient_loss

        pred = torch.zeros(1, 1, 8, 8)
        target = torch.ones(1, 1, 8, 8)
        loss = gradient_loss(pred, target)
        assert loss.ndim == 0


# ──────────────────────────────────────────────────────────────────────────────
# combined_loss
# ──────────────────────────────────────────────────────────────────────────────

class TestCombinedLoss:
    @torch_required
    def test_combined_loss_zero_for_perfect_prediction(self):
        import torch

        from city2stl.height.train import combined_loss

        t = torch.full((2, 1, 8, 8), 10.0)
        loss = combined_loss(t, t)
        assert float(loss.item()) == pytest.approx(0.0, abs=1e-5)

    @torch_required
    def test_combined_loss_larger_than_l1_alone(self):
        """With grad_weight > 0 and different tensors, combined > pure L1."""
        import torch
        import torch.nn.functional as F

        from city2stl.height.train import combined_loss

        torch.manual_seed(0)
        pred = torch.rand(1, 1, 8, 8)
        target = torch.rand(1, 1, 8, 8)
        l1_only = F.l1_loss(pred, target).item()
        combined = combined_loss(pred, target, grad_weight=0.5).item()
        assert combined >= l1_only


# ──────────────────────────────────────────────────────────────────────────────
# TileDataset
# ──────────────────────────────────────────────────────────────────────────────

class TestTileDataset:
    @torch_required
    def test_length(self, tmp_path):
        from city2stl.height.train import TileDataset

        paths = _make_tiles(tmp_path, n=5)
        ds = TileDataset(paths, augment=False)
        assert len(ds) == 5

    @torch_required
    def test_getitem_shapes(self, tmp_path):
        from city2stl.height.train import TileDataset

        tile_size = 8
        paths = _make_tiles(tmp_path, n=2, tile_size=tile_size)
        ds = TileDataset(paths, augment=False)
        rgb, height = ds[0]
        assert rgb.shape == (3, tile_size, tile_size)
        assert height.shape == (1, tile_size, tile_size)

    @torch_required
    def test_getitem_dtype_float32(self, tmp_path):
        import torch

        from city2stl.height.train import TileDataset

        paths = _make_tiles(tmp_path, n=1)
        ds = TileDataset(paths, augment=False)
        rgb, height = ds[0]
        assert rgb.dtype == torch.float32
        assert height.dtype == torch.float32

    @torch_required
    def test_augmentation_changes_output(self, tmp_path):
        """Augmentation should sometimes change the tensor values."""
        import torch

        from city2stl.height.train import TileDataset

        paths = _make_tiles(tmp_path, n=1, tile_size=8)
        ds_no_aug = TileDataset(paths, augment=False)
        ds_aug = TileDataset(paths, augment=True)

        base_rgb, _ = ds_no_aug[0]

        # Try many samples; at least one should differ.  TileDataset draws from
        # the global np.random state (no rng parameter), so seed right before use.
        np.random.seed(99)  # fix to a seed where flip fires
        diffs = []
        for _ in range(20):
            aug_rgb, _ = ds_aug[0]
            diffs.append(not torch.allclose(base_rgb, aug_rgb))

        # With 20 tries and p(no flip)=0.25, P(all same) < 0.003
        assert any(diffs), "Augmentation never changed the tile in 20 tries"


# ──────────────────────────────────────────────────────────────────────────────
# train() — smoke test with tiny synthetic data
# ──────────────────────────────────────────────────────────────────────────────

class TestTrainSmoke:
    """Train for 1 epoch with tiny data; no real encoder required."""

    @torch_required
    def test_one_epoch_completes_and_saves_checkpoint(self, tmp_path):
        import torch
        import torch.nn as nn

        import city2stl.height.predict as _pm
        from city2stl.height.train import TrainConfig, train

        # Use a trivially small model so we don't need EfficientNet
        class _TinyUNet(nn.Module):
            def __init__(self):
                super().__init__()
                self.conv = nn.Conv2d(3, 1, 1)

            def forward(self, x):
                return torch.relu(self.conv(x))

        paths = _make_tiles(tmp_path / "tiles", n=6, tile_size=8)
        ckpt = tmp_path / "model.pt"
        cfg = TrainConfig(epochs=1, batch_size=2, device="cpu", seed=0)

        with patch.object(_pm, "_build_unet", return_value=_TinyUNet()):
            result = train(paths, ckpt, cfg)

        assert ckpt.exists(), "Checkpoint file should be saved"
        assert "best_val_loss" in result
        assert result["epochs_trained"] == 1
        assert result["n_train"] + result["n_val"] == 6

    @torch_required
    def test_empty_tile_paths_raises(self, tmp_path):
        from city2stl.height.train import TrainConfig, train

        ckpt = tmp_path / "model.pt"
        cfg = TrainConfig(epochs=1, batch_size=2)
        with pytest.raises(ValueError, match="No tile paths"):
            train([], ckpt, cfg)


# ──────────────────────────────────────────────────────────────────────────────
# Checkpoint save / load round-trip
# ──────────────────────────────────────────────────────────────────────────────

class TestCheckpointRoundtrip:
    @torch_required
    def test_saved_checkpoint_loadable_by_predict(self, tmp_path):
        """Checkpoint saved by train() can be loaded by _unet_inference."""
        import torch
        import torch.nn as nn

        import city2stl.height.predict as _pm
        from city2stl.height.train import TrainConfig, train

        class _TinyUNet(nn.Module):
            def __init__(self):
                super().__init__()
                self.conv = nn.Conv2d(3, 1, 1)

            def forward(self, x):
                return torch.relu(self.conv(x))

        paths = _make_tiles(tmp_path / "tiles", n=4, tile_size=8)
        ckpt = tmp_path / "model.pt"
        cfg = TrainConfig(epochs=1, batch_size=2, device="cpu", seed=1)

        with patch.object(_pm, "_build_unet", return_value=_TinyUNet()):
            train(paths, ckpt, cfg)

        # Load and check keys
        state = torch.load(ckpt, weights_only=False, map_location="cpu")
        assert "model_state_dict" in state
        assert "epoch" in state
        assert "val_loss" in state

    @torch_required
    def test_checkpoint_state_dict_loadable_into_model(self, tmp_path):
        """State dict from saved checkpoint loads without errors."""
        import torch
        import torch.nn as nn

        import city2stl.height.predict as _pm
        from city2stl.height.train import TrainConfig, train

        class _TinyUNet(nn.Module):
            def __init__(self):
                super().__init__()
                self.conv = nn.Conv2d(3, 1, 1)

            def forward(self, x):
                return torch.relu(self.conv(x))

        paths = _make_tiles(tmp_path / "tiles", n=4, tile_size=8)
        ckpt = tmp_path / "model.pt"
        cfg = TrainConfig(epochs=1, batch_size=2, device="cpu", seed=2)

        with patch.object(_pm, "_build_unet", return_value=_TinyUNet()):
            train(paths, ckpt, cfg)

        model2 = _TinyUNet()
        state = torch.load(ckpt, weights_only=False, map_location="cpu")
        model2.load_state_dict(state["model_state_dict"])  # should not raise


# ──────────────────────────────────────────────────────────────────────────────
# collect_tiles — mock providers
# ──────────────────────────────────────────────────────────────────────────────

class TestCollectTiles:
    def test_unknown_city_is_skipped(self, tmp_path, caplog):
        from city2stl.height.tiles import collect_tiles

        tile_dir = tmp_path / "tiles"
        with caplog.at_level("WARNING", logger="city2stl.height.tiles"):
            result = collect_tiles(["UnknownCityXYZ"], tile_dir=tile_dir)
        assert result == []
        assert tile_dir.is_dir()            # created even when nothing is collected
        assert list(tile_dir.iterdir()) == []
        assert "Unknown city 'UnknownCityXYZ'" in caplog.text

    @pytest.mark.integration  # fetches Copernicus / DLR tiles (~40 s)
    def test_returns_list(self, tmp_path):
        """At minimum, the function returns a list (may be empty without network)."""
        from city2stl.height.tiles import collect_tiles

        result = collect_tiles(["Barcelona"], tile_dir=tmp_path, tiles_per_city=1)
        assert isinstance(result, list)


def test_terrain_session_import_pulls_no_server_modules():
    import subprocess
    import sys

    code = (
        "import sys, app.session.terrain_session; "
        "bad = sorted(m for m in sys.modules if m == 'app.server' or m.startswith('app.server.')); "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
