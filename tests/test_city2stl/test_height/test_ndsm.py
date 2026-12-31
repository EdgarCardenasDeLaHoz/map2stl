"""Unit tests for the nDSM provider — no network calls."""

from unittest.mock import patch

import numpy as np

from city2stl.height import HeightResult
from city2stl.height.providers.ndsm import NDSM_CONFIDENCE, NDSMProvider

# ── Provider covers ──────────────────────────────────────────────

class TestNDSMCovers:
    def test_covers_barcelona(self):
        p = NDSMProvider()
        assert p.covers((41.5, 41.3, 2.3, 2.1))

    def test_covers_cartagena(self):
        p = NDSMProvider()
        assert p.covers((10.5, 10.3, -75.4, -75.6))

    def test_not_covers_arctic(self):
        p = NDSMProvider()
        assert not p.covers((85.0, 82.0, 10.0, 5.0))


# ── Provider fetch (mocked sources) ──────────────────────────────

BBOX = (41.5, 41.3, 2.3, 2.1)
_SRTM = "city2stl.height.providers.ndsm._fetch_srtm_opentopo"
_GRID = "geo2stl.copernicus_aws.fetch_copernicus_grid"


class TestNDSMFetch:
    @staticmethod
    def _grid(dsm_val: float):
        """Fake fetch_copernicus_grid: constant DSM on whatever shape is asked."""
        calls = []

        def fake(north, south, east, west, shape, bucket="30m"):
            calls.append((shape, bucket))
            return np.full(shape, dsm_val, dtype=np.float64)

        return fake, calls

    @patch("city2stl.height.providers.ndsm.read_height_result", return_value=None)
    @patch("city2stl.height.providers.ndsm.write_height_result")
    def test_basic_subtraction(self, mock_write, mock_read):
        """DSM=150m, DTM=130m -> nDSM=20m; DSM read on the DTM's shape, 30 m bucket."""
        fake, calls = self._grid(150.0)
        with patch(_SRTM, return_value=np.full((40, 40), 130.0, np.float32)), \
                patch(_GRID, fake):
            result = NDSMProvider().fetch_heights(BBOX, (50, 50))

        assert calls == [((40, 40), "30m")]
        assert isinstance(result, HeightResult)
        assert result.raster.shape == (50, 50)
        assert result.raster.dtype == np.float32
        assert result.source_name == "ndsm"
        np.testing.assert_allclose(result.raster, 20.0, atol=0.5)
        np.testing.assert_allclose(result.confidence, NDSM_CONFIDENCE)

    @patch("city2stl.height.providers.ndsm.read_height_result", return_value=None)
    @patch("city2stl.height.providers.ndsm.write_height_result")
    def test_ndsm_is_dsm_minus_dtm_per_pixel(self, mock_write, mock_read):
        dtm = np.linspace(100, 130, 36, dtype=np.float32).reshape(6, 6)

        def fake(north, south, east, west, shape, bucket="30m"):
            return dtm.astype(np.float64) + 12.0

        with patch(_SRTM, return_value=dtm), patch(_GRID, fake):
            result = NDSMProvider().fetch_heights(BBOX, (6, 6))
        assert result.raster.shape == (6, 6)
        np.testing.assert_allclose(result.raster, 12.0, atol=1e-3)

    @patch("city2stl.height.providers.ndsm.read_height_result", return_value=None)
    @patch("city2stl.height.providers.ndsm.write_height_result")
    def test_negative_clamped_to_zero(self, mock_write, mock_read):
        """DTM > DSM (artefact) -> clamped to 0, not negative."""
        fake, _ = self._grid(100.0)
        with patch(_SRTM, return_value=np.full((40, 40), 105.0, np.float32)), \
                patch(_GRID, fake):
            result = NDSMProvider().fetch_heights(BBOX, (20, 20))
        assert np.all(result.raster >= 0)

    @patch("city2stl.height.providers.ndsm.read_height_result", return_value=None)
    @patch("city2stl.height.providers.ndsm.write_height_result")
    def test_withheld_tile_uses_90m_fallback(self, mock_write, mock_read, tmp_path):
        """Armenia-type withheld 30 m tile: the shared reader falls back to 90 m and
        still hands back a DSM, so nDSM has data."""
        import geo2stl.copernicus_aws as aws

        asked = []

        def fake_read_block(lat0, lon0, bucket, bounds, shape):
            asked.append(bucket)
            return np.full(shape, 1300.0, np.float32)

        with patch(_SRTM, return_value=np.full((30, 30), 1280.0, np.float32)), \
                patch.object(aws, "_tile_exists", lambda lat0, lon0, bucket: bucket == "90m"), \
                patch.object(aws, "_read_block", fake_read_block), \
                patch.object(aws, "cache_dir", lambda: tmp_path):
            result = NDSMProvider().fetch_heights((40.3, 40.1, 44.6, 44.4), (10, 10))

        assert asked and set(asked) == {"90m"}
        np.testing.assert_allclose(result.raster, 20.0, atol=0.5)

    @patch("city2stl.height.providers.ndsm.read_height_result", return_value=None)
    @patch("city2stl.height.providers.ndsm.write_height_result")
    def test_no_dsm_returns_nan(self, mock_write, mock_read):
        """DSM all zero (no tiles) or failing -> all NaN."""
        def boom(*a, **k):
            raise RuntimeError("boom")

        for fake in (lambda n, s, e, w, shape, bucket="30m": np.zeros(shape), boom):
            with patch(_SRTM, return_value=np.full((40, 40), 100.0, np.float32)), \
                    patch(_GRID, fake):
                result = NDSMProvider().fetch_heights(BBOX, (20, 20))
            assert np.all(np.isnan(result.raster))

    @patch("city2stl.height.providers.ndsm.read_height_result", return_value=None)
    @patch("city2stl.height.providers.ndsm.write_height_result")
    def test_no_dtm_returns_nan_and_skips_dsm(self, mock_write, mock_read):
        """No SRTM -> empty result and the DSM is never fetched."""
        grid = patch(_GRID, side_effect=AssertionError("DSM must not be read"))
        with patch(_SRTM, return_value=None), grid:
            result = NDSMProvider().fetch_heights(BBOX, (20, 20))
        assert np.all(np.isnan(result.raster))
        mock_write.assert_not_called()

    @patch("city2stl.height.providers.ndsm.read_height_result")
    def test_cache_hit(self, mock_read):
        """Cached result is returned without downloading."""
        raster = np.full((30, 30), 15.0, dtype=np.float32)
        conf = np.full((30, 30), NDSM_CONFIDENCE, dtype=np.float32)
        mock_read.return_value = HeightResult(raster, conf, "ndsm", 30.0)
        result = NDSMProvider().fetch_heights(BBOX, (30, 30))
        assert result.raster.shape == (30, 30)
        np.testing.assert_allclose(result.raster, 15.0)
