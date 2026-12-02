"""Contract tests for the depth grids and sentinels in constants.py."""

import numpy as np

from scs_pipeline import constants as C


def test_standard_depths_are_the_14_shared_levels():
    expected = [0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400]
    assert C.STANDARD_DEPTHS.tolist() == expected
    assert C.STANDARD_DEPTHS.size == 14


def test_ro_roms_grid_is_15_levels_not_16():
    # surface (0 m) + 13 interpolated depths + bottom flag = 15
    assert C.N_ROMS_LEVELS == 15
    assert C.ROMS_INTERP_DEPTHS.size == 13
    assert C.ROMS_DEPTH_VALUES.size == C.N_ROMS_LEVELS


def test_roms_grid_layout():
    values = C.ROMS_DEPTH_VALUES
    assert values[0] == 0.0
    assert values[-1] == C.ROMS_BOTTOM_FLAG
    np.testing.assert_allclose(values[1:-1], C.STANDARD_DEPTHS[1:])
    # indices 0..13 must line up with the CMEMS standard levels
    np.testing.assert_allclose(values[:-1], C.STANDARD_DEPTHS)


def test_missing_value_conventions_are_declared():
    """两类产物用不同的缺失标记，但都必须带 _FillValue，xarray 读进来都是 NaN。"""
    assert np.isclose(float(C.ROMS_FILL_VALUE), 1.0e37, rtol=1e-6)
    assert float(C.BOTTOM_FLAG) == -99999.0
    assert np.isnan(C.CMEMS_FILL)
    # CMEMS 产物深度坐标 = 14 个标准层 + 底层标记
    assert C.CMEMS_DEPTH_VALUES.size == 15
    assert float(C.CMEMS_DEPTH_VALUES[-1]) == -99999.0
    assert np.allclose(C.CMEMS_DEPTH_VALUES[:-1], C.STANDARD_DEPTHS)


def test_constants_match_the_yaml_config():
    """configs/default.yaml must not drift from constants.py."""
    from scs_pipeline.settings import load_settings

    settings = load_settings(use_local=False)
    assert list(settings.get_in("grid.standard_depths")) == C.STANDARD_DEPTHS.tolist()
    assert float(settings.get_in("grid.resolution")) == C.GRID_RESOLUTION
    assert int(settings.get_in("grid.compression.complevel")) == C.COMPRESS_LEVEL
