"""Unit tests for the ROMS horizontal regridding helpers.

These tests use tiny synthetic rectilinear grids and do not touch real ROMS
files. They pin the target-grid construction, bilinear interpolation and the
masked-validity behaviour used by ``roms/depth.py``.
"""

import os

import numpy as np
import pytest
import xarray as xr

from scs_pipeline.roms.depth import (
    RegridSpec,
    _separable_axes,
    _write_tracer,
    bilinear_regrid,
    flow_axes,
    output_paths,
    regrid_levels,
    target_axes,
)


def test_target_axes_include_explicit_endpoints():
    spec = RegridSpec(resolution=0.05, lon_range=(90.0, 134.0),
                      lat_range=(0.0, 30.5))
    lon, lat = target_axes([90.1, 133.7], [0.8, 30.3], spec)

    assert lon.size == 881
    assert lat.size == 611
    assert lon[0] == pytest.approx(90.0)
    assert lon[-1] == pytest.approx(134.0)
    assert lat[0] == pytest.approx(0.0)
    assert lat[-1] == pytest.approx(30.5)
    assert np.allclose(np.diff(lon), 0.05)


def test_target_axes_derive_from_source_aligned_to_resolution():
    spec = RegridSpec(resolution=0.5)
    lon, lat = target_axes([90.12, 133.78], [0.80, 30.38], spec)

    assert lon[0] == pytest.approx(90.0)
    assert lon[-1] == pytest.approx(134.0)
    assert lat[0] == pytest.approx(0.5)
    assert lat[-1] == pytest.approx(30.5)
    assert np.allclose(np.diff(lon), 0.5)


def test_flow_axes_are_cell_midpoints():
    lon = np.array([90.0, 90.05, 90.10])
    lat = np.array([0.0, 0.05, 0.10, 0.15])
    lon_u, lat_v = flow_axes(lon, lat)

    assert lon_u.shape == (2,)
    assert lat_v.shape == (3,)
    assert np.allclose(lon_u, [90.025, 90.075])
    assert np.allclose(lat_v, [0.025, 0.075, 0.125])


def test_bilinear_preserves_a_constant_field():
    lon_src = np.linspace(0.0, 1.0, 5)
    lat_src = np.linspace(0.0, 1.0, 3)
    data = np.full((3, 5), 7.5, dtype=np.float32)
    lon_dst = np.array([0.1, 0.35, 0.8])
    lat_dst = np.array([0.05, 0.5, 0.95])

    out = bilinear_regrid(
        data, lon_src, lat_src, lon_dst, lat_dst,
        mask=np.ones_like(data), min_valid_fraction=0.5,
    )

    assert out.shape == (3, 3)
    np.testing.assert_allclose(out, 7.5, atol=1e-5)


def test_bilinear_reproduces_a_linear_field():
    lon_src = np.linspace(0.0, 1.0, 5)
    lat_src = np.linspace(0.0, 1.0, 3)
    data = (10.0 + 2.0 * lat_src[:, None] + 3.0 * lon_src[None, :]).astype(
        np.float32
    )
    lon_dst = np.array([0.1, 0.35, 0.8])
    lat_dst = np.array([0.05, 0.5, 0.95])

    out = bilinear_regrid(
        data, lon_src, lat_src, lon_dst, lat_dst,
        mask=np.ones_like(data), min_valid_fraction=0.5,
    )
    expected = 10.0 + 2.0 * lat_dst[:, None] + 3.0 * lon_dst[None, :]

    np.testing.assert_allclose(out, expected, atol=1e-4)


def test_mask_fraction_drops_cells_with_too_few_valid_corners():
    lon_src = np.array([0.0, 1.0])
    lat_src = np.array([0.0, 1.0])
    data = np.array([[1.0, 1.0], [1.0, np.nan]], dtype=np.float32)
    lon_dst = np.array([0.5])
    lat_dst = np.array([0.5])

    kept = bilinear_regrid(
        data, lon_src, lat_src, lon_dst, lat_dst,
        mask=np.ones((2, 2)), min_valid_fraction=0.5,
    )
    dropped = bilinear_regrid(
        data, lon_src, lat_src, lon_dst, lat_dst,
        mask=np.ones((2, 2)), min_valid_fraction=0.8,
    )

    np.testing.assert_allclose(kept, 1.0, atol=1e-6)
    assert np.isnan(dropped).all()


def test_roms_sentinel_is_treated_as_missing():
    lon_src = np.array([0.0, 1.0])
    lat_src = np.array([0.0, 1.0])
    data = np.array([[1.0, 1.0], [1.0, 1.0e37]], dtype=np.float32)

    out = bilinear_regrid(
        data, lon_src, lat_src, np.array([0.5]), np.array([0.5]),
        mask=np.ones((2, 2)), min_valid_fraction=0.5,
    )

    np.testing.assert_allclose(out, 1.0, atol=1e-6)


def test_regrid_levels_keeps_the_depth_dimension():
    lon_src = np.linspace(0.0, 1.0, 4)
    lat_src = np.linspace(0.0, 1.0, 3)
    layers = np.ones((2, 3, 4), dtype=np.float32)
    lon_dst = np.array([0.2, 0.6])
    lat_dst = np.array([0.2, 0.6])

    out = regrid_levels(
        layers, lon_src, lat_src, lon_dst, lat_dst,
        np.ones((3, 4)), min_valid_fraction=0.5,
    )

    assert out.shape == (2, 2, 2)
    np.testing.assert_allclose(out, 1.0)


def test_separable_axes_rejects_curvilinear_longitude():
    lon = np.array([[0.0, 1.0], [0.5, 1.5]])
    lat = np.array([[0.0, 0.0], [1.0, 1.0]])

    with pytest.raises(ValueError, match="separable"):
        _separable_axes(lon, lat, "rho")


def test_output_paths_native_and_regridded():
    native = output_paths("roms_avg_20210201Z12.nc", "out", None)
    assert native == {"native": os.path.join("out", "roms_avg_20210201Z12.nc")}

    spec = RegridSpec(resolution=0.05, lon_range=(90.0, 134.0),
                      lat_range=(0.0, 30.5))
    products = output_paths("roms_avg_20210201Z12.nc", "out", spec)
    assert products["tracer"] == os.path.join(
        "out", "roms_avg_20210201Z12_0.05deg.nc")
    assert products["flow"] == os.path.join(
        "out", "roms_avg_20210201Z12_0.05deg_flow.nc")


def test_write_tracer_includes_zeta(tmp_path):
    spec = RegridSpec(resolution=0.05, lon_range=(90.0, 90.05),
                      lat_range=(0.0, 0.05))
    lon = np.array([90.0, 90.05])
    lat = np.array([0.0, 0.05])
    tracer_data = {"temp": np.ones((15, 2, 2), dtype=np.float32)}
    bottom = np.zeros((2, 2), dtype=np.float32)
    mask = np.ones((2, 2), dtype=np.int8)
    zeta = np.array([[0.1, 0.2], [0.3, 0.4]], dtype=np.float32)

    path = tmp_path / "tracer.nc"
    _write_tracer(
        path, spec, tracer_data, lon, lat, bottom, mask,
        np.array([0.0]), {"units": "days since 2000-01-01"},
        "raw.nc", zeta=zeta,
    )

    ds = xr.open_dataset(path)
    assert ds["zeta"].dims == ("ocean_time", "latitude", "longitude")
    np.testing.assert_allclose(ds["zeta"].values[0], zeta)
    ds.close()
