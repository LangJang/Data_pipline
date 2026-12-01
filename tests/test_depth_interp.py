"""ROMS 垂向插值的语义测试（不依赖真实数据文件）。

约定（见 roms/depth.py::interp_to_depth_levels）：
    data_3d[0] 是表层，data_3d[-1] 是底层；z_3d 由浅到深递减。
这里用一条已知的线性层结验证：T(z) = 25 + 0.01 z。
"""

import numpy as np

from scs_pipeline.roms.depth import (
    N_INTERP_DEPTHS,
    N_TOTAL_DEPTHS,
    TARGET_DEPTHS,
    compute_depth_field,
    interp_to_depth_levels,
)

NS = 40
DEPTH = 1000.0


def _grid():
    """构造一个深海单点的单层水平网格（2×2，全部为水）。"""
    ny = nx = 2
    h = np.full((ny, nx), DEPTH, dtype=np.float32)
    zeta = np.zeros((ny, nx), dtype=np.float32)
    mask = np.ones((ny, nx), dtype=np.int32)
    hc = 100.0
    # 表层在前：s 从 -0.01 递减到 -0.99
    s = -np.linspace(0.01, 0.99, NS, dtype=np.float32)
    Cs = s.copy()
    return h, zeta, mask, hc, s, Cs


def test_depth_field_is_surface_first():
    h, zeta, _, hc, s, Cs = _grid()
    z = compute_depth_field(zeta, h, s, Cs, hc)
    assert z.shape == (NS, 2, 2)
    # 表层在前 → z 由浅（接近 0）到深（-DEPTH）递减
    assert np.all(np.diff(z[:, 0, 0]) < 0), "z 必须按表层→底层递减"
    assert abs(float(z[0, 0, 0])) < abs(float(z[-1, 0, 0]))


def test_linear_profile_interpolates_exactly():
    h, zeta, mask, hc, s, Cs = _grid()
    z = compute_depth_field(zeta, h, s, Cs, hc)
    temp = (25.0 + 0.01 * z).astype(np.float32)

    out = interp_to_depth_levels(temp, z, h, mask)
    assert out.shape == (N_TOTAL_DEPTHS, 2, 2)

    # 表层 = 顶部 sigma 层；底层 = 底部 sigma 层
    assert np.allclose(out[0], temp[0], atol=1e-4)
    assert np.allclose(out[-1], temp[-1], atol=1e-4)

    # 13 个插值层：T(z) 线性 → 精确还原 25 - 0.01*d
    # 注意 TARGET_DEPTHS 本身就是 13 个插值深度（不含 0 m 表层）
    for idx, target in enumerate(TARGET_DEPTHS, start=1):
        expected = 25.0 - 0.01 * float(target)
        assert np.allclose(out[idx], expected, atol=2e-3), (
            f"{target} m: {out[idx, 0, 0]} != {expected}"
        )
    assert N_INTERP_DEPTHS == 13
