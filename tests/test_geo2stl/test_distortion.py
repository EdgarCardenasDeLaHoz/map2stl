"""geo2stl/proj/distortion.py: known values, and the extent agrees with the raster code (F-PROJCOMPARE)."""

import numpy as np
import pytest

from geo2stl.proj.distortion import distortion
from geo2stl.projections import expected_aspect_ratio, project_coordinates, projected_shape

ALL = ['none', 'cosine', 'mercator', 'equal_area', 'equidistant', 'lambert',
       'sinusoidal', 'miller', 'gall', 'laea', 'lcc']
MEXICO = (34.0, 13.0, -84.0, -118.5)        # north, south, east, west


def test_mercator_area_at_60_degrees_is_four_times_true():
    d = distortion((60.01, 59.99, 10.01, 9.99), 'mercator')
    assert d.area_error_max == pytest.approx(3.0, abs=0.01)           # factor 4 = error 3
    assert d.scale_error_max == pytest.approx(1.0, abs=0.01)          # sec(60) = 2, conformal


def test_none_stretches_east_west_by_one_over_cos_lat():
    d = distortion((60.01, 59.99, 10.01, 9.99), 'none')
    assert d.scale_error_max == pytest.approx(1.0, abs=0.01)
    assert d.area_error_max == pytest.approx(1.0, abs=0.01)


@pytest.mark.parametrize('projection', ['lambert', 'equal_area', 'sinusoidal', 'laea'])
def test_equal_area_projections_have_no_area_error(projection):
    assert distortion(MEXICO, projection).area_error_max < 1e-3


@pytest.mark.parametrize('projection', ['mercator'])
def test_conformal_projections_have_equal_principal_scales(projection):
    # At a point the two principal scales agree, so scale error equals sqrt(area factor) - 1.
    d = distortion((46.01, 45.99, 10.01, 9.99), projection)
    assert (1 + d.area_error_max) ** 0.5 - 1 == pytest.approx(d.scale_error_max, rel=0.05)


def test_equal_area_has_less_scale_error_than_lambert_mid_latitude():
    box = (50.0, 40.0, 10.0, -10.0)
    assert distortion(box, 'equal_area').scale_error_max < distortion(box, 'lambert').scale_error_max


@pytest.mark.parametrize('projection', ALL)
def test_aspect_matches_the_raster_aspect(projection):
    assert distortion(MEXICO, projection).aspect == pytest.approx(
        expected_aspect_ratio(MEXICO, projection), rel=1e-3)


@pytest.mark.parametrize('projection', ALL)
def test_lcc_falls_back_when_the_box_straddles_the_equator(projection):
    box = (10.0, -10.0, 20.0, 0.0)
    d = distortion(box, projection)
    assert np.isfinite([d.scale_error_max, d.area_error_max, d.width, d.height]).all()


def test_equal_area_raster_is_area_preserving_and_distinct_from_lambert():
    dem = np.arange(40 * 60, dtype=float).reshape(40, 60)
    box = (50.0, 40.0, 10.0, -10.0)
    ea, meta = project_coordinates(dem, box, 'equal_area', maintain_dimensions=False, target_dim=300)
    lam, _ = project_coordinates(dem, box, 'lambert', maintain_dimensions=False, target_dim=300)
    assert ea.shape == tuple(projected_shape(box, 'equal_area', 300, False))
    assert ea.shape != lam.shape
    assert meta['standard_parallel'] == pytest.approx(45.0)


def test_equal_area_at_the_equator_is_lambert():
    dem = np.arange(40 * 60, dtype=float).reshape(40, 60)
    box = (5.0, -5.0, 10.0, -10.0)
    ea, _ = project_coordinates(dem, box, 'equal_area', maintain_dimensions=False, target_dim=200)
    lam, _ = project_coordinates(dem, box, 'lambert', maintain_dimensions=False, target_dim=200)
    assert ea.shape == lam.shape
    np.testing.assert_allclose(ea, lam, atol=1e-6)
