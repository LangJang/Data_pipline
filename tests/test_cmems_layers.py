"""CMEMS 分层模块的单元测试（不依赖真实数据文件）。

用一条已知的线性层结 T(z) = 25 - 0.01·z 验证 14 个固定层 + 1 个底层的取值规则。
"""

import numpy as np

from scs_pipeline.cmems.layers import (
    BOTTOM_FLAG,
    find_bottom,
    interpolate_level,
    vertical_layers,
)
from scs_pipeline.constants import STANDARD_DEPTHS

DEPTH_SRC = np.array(
    [0.5, 1.5, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 400.0, 1000.0],
    dtype=np.float64,
)
TARGETS = STANDARD_DEPTHS[1:]          # 20 … 400，共 13 层


def _profile(nx=3, ny=2):
    z = np.broadcast_to(DEPTH_SRC[:, None, None], (DEPTH_SRC.size, ny, nx))
    return (25.0 - 0.01 * z).astype(np.float32)


def test_deep_column_exact_linear_profile():
    cube = _profile()
    layers, bottom_depth = vertical_layers(cube, DEPTH_SRC, TARGETS)

    assert layers.shape == (TARGETS.size + 1, 2, 3)
    for i, target in enumerate(TARGETS):
        expected = 25.0 - 0.01 * float(target)
        assert np.allclose(layers[i], expected, atol=1e-3), f"{target} m 偏差过大"

    assert np.allclose(bottom_depth, 1000.0)
    assert np.allclose(layers[-1], 25.0 - 0.01 * 1000.0, atol=1e-3)


def test_surface_extrapolates_from_top_two_levels():
    cube = _profile()
    surface = interpolate_level(cube, DEPTH_SRC, 0.0)
    # 0 m 在最浅层 (0.5 m) 之上，按最浅两层线性外推 → 恰好 25.0
    assert np.allclose(surface, 25.0, atol=1e-4)


def test_shallow_column_masks_below_seafloor():
    cube = _profile()
    cube[7:, :, :] = np.nan            # 海底在 100 m：200 m 及更深无数据
    layers, bottom_depth = vertical_layers(cube, DEPTH_SRC, TARGETS)

    assert np.allclose(bottom_depth, 100.0)
    assert np.allclose(layers[-1], 25.0 - 0.01 * 100.0, atol=1e-3)

    for i, target in enumerate(TARGETS):
        if target <= 100:
            assert np.all(np.isfinite(layers[i])), f"{target} m 应该有值"
        else:
            assert np.all(np.isnan(layers[i])), f"{target} m 应该为 NaN"


def test_no_extrapolation_below_last_valid_level():
    """目标深度落在"最后一层有效层"与"其下第一个 NaN 层"之间时必须为 NaN。"""
    cube = _profile()
    cube[7:, :, :] = np.nan            # 最深有效层 = 100 m
    # 120 m 需要 100 m 与 200 m 两点夹逼，200 m 是 NaN
    value = interpolate_level(cube, DEPTH_SRC, 120.0)
    assert np.all(np.isnan(value))


def test_land_column_all_nan():
    cube = np.full((DEPTH_SRC.size, 2, 2), np.nan, dtype=np.float32)
    layers, bottom_depth = vertical_layers(cube, DEPTH_SRC, TARGETS)
    assert np.all(np.isnan(layers))
    assert np.all(np.isnan(bottom_depth))


def test_find_bottom_returns_deepest_valid_index():
    cube = _profile(nx=1, ny=1)
    cube[7:, 0, 0] = np.nan            # 200 m 及更深无数据 → 最深有效层是 100 m
    index, value = find_bottom(cube)
    assert index[0, 0] == 6
    assert np.isclose(value[0, 0], 25.0 - 0.01 * 100.0, atol=1e-3)


def test_bottom_flag_matches_roms():
    assert float(BOTTOM_FLAG) == -99999.0


def test_requires_increasing_depth():
    cube = _profile()
    bad = DEPTH_SRC[::-1].copy()
    try:
        vertical_layers(cube, bad, TARGETS)
    except ValueError:
        return
    raise AssertionError("深度非递增时应抛 ValueError")
