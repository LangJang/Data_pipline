"""Tests for scripts/extract_roms_bottom_depth.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "extract_roms_bottom_depth.py"
_spec = importlib.util.spec_from_file_location("extract_roms_bottom_depth", SCRIPT)
extract = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(extract)


def _separable_grid():
    lon = np.array([90.0, 91.0, 92.0])
    lat = np.array([0.0, 1.0])
    lon2d = np.broadcast_to(lon[np.newaxis, :], (2, 3)).copy()
    lat2d = np.broadcast_to(lat[:, np.newaxis], (2, 3)).copy()
    return lon, lat, lon2d, lat2d


def test_separable_axes_extracts_1d_axes():
    lon, lat, lon2d, lat2d = _separable_grid()
    got_lon, got_lat = extract._separable_axes(lon2d, lat2d)
    np.testing.assert_array_equal(got_lon, lon)
    np.testing.assert_array_equal(got_lat, lat)


def test_separable_axes_rejects_curvilinear_grid():
    lon2d = np.array([[90.0, 91.0], [90.5, 91.5]])
    lat2d = np.array([[0.0, 0.0], [1.0, 1.0]])
    with pytest.raises(ValueError, match="not separable"):
        extract._separable_axes(lon2d, lat2d)


def test_normalize_axes_reverses_descending_grid():
    lon = np.array([2.0, 1.0, 0.0])
    lat = np.array([1.0, 0.0])
    data = np.arange(6, dtype=np.float64).reshape(2, 3)
    got_lon, got_lat, (got_data,) = extract._normalize_axes(lon, lat, data)

    np.testing.assert_array_equal(got_lon, [0.0, 1.0, 2.0])
    np.testing.assert_array_equal(got_lat, [0.0, 1.0])
    np.testing.assert_array_equal(got_data, data[::-1, ::-1])


def test_nearest_regrid_keeps_source_values_and_masks_outside():
    lon_src = np.array([0.0, 1.0, 2.0])
    lat_src = np.array([0.0, 1.0])
    data = np.arange(6, dtype=np.float64).reshape(2, 3)
    lon_dst = np.array([0.1, 1.9])
    lat_dst = np.array([0.2, 0.9])

    out = extract._nearest_regrid(data, lon_src, lat_src, lon_dst, lat_dst)
    np.testing.assert_array_equal(out, [[0.0, 2.0], [3.0, 5.0]])

    outside = extract._nearest_regrid(
        data, lon_src, lat_src, np.array([-1.0, 5.0]), np.array([0.5])
    )
    assert np.isnan(outside).all()


def test_bilinear_regrid_reproduces_a_linear_field():
    lon_src = np.linspace(0.0, 1.0, 4)
    lat_src = np.linspace(0.0, 1.0, 3)
    data = (2.0 * lat_src[:, None] + 3.0 * lon_src[None, :]).astype(np.float64)
    lon_dst = np.array([0.1, 0.6, 0.9])
    lat_dst = np.array([0.2, 0.8])

    out = extract._bilinear_regrid(data, lon_src, lat_src, lon_dst, lat_dst)
    expected = 2.0 * lat_dst[:, None] + 3.0 * lon_dst[None, :]
    np.testing.assert_allclose(out, expected, atol=1e-12)


def test_bottom_sigma_uses_the_deepest_sigma_layer():
    h = np.array([[1000.0]])
    zeta = np.array([[0.0]])
    s_rho = np.array([-0.99, -0.5, -0.01])
    Cs_r = np.array([-0.93, -0.5, -0.01])
    hc = 100.0

    out = extract._bottom_sigma(h, zeta, s_rho, Cs_r, hc)
    ratio = (hc * s_rho[0] + h * Cs_r[0]) / (hc + h)
    expected = -(zeta + (zeta + h) * ratio)
    np.testing.assert_allclose(out, expected)


def test_write_and_verify_roundtrip(tmp_path):
    lon = np.array([90.0, 90.05, 90.10])
    lat = np.array([0.0, 0.05])
    h = np.array([[10.0, 20.0, 30.0], [40.0, 50.0, 60.0]])
    mask = np.array([[0, 1, 1], [1, 1, 1]], dtype=np.int8)
    bottom = np.where(mask == 1, h, np.nan).astype(np.float64)

    path = tmp_path / "bottom.nc"
    extract.write_product(
        path, lon, lat, h, mask, bottom, compress=True, source_path="raw.nc"
    )

    assert extract.verify_product(path, lon, lat, h, mask, bottom)
