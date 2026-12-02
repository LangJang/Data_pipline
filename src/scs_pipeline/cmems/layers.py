"""CMEMS 垂向分层：14 个固定深度 + 1 个底层，结构与 ROMS 产物一致。

规则（与 docs/DESIGN-cmems-layers.md §4.2 对应）:

R1  目标深度没有被两个有效层夹住（超出海底，或落在陆地列）→ NaN，绝不外推
R2  目标深度浅于最浅原始层（0 m < 0.506 m）→ 用最浅两层线性外推（唯一允许外推的位置）
R3  目标深度夹在两层之间 → 线性插值
R4  最后一个层位是"底层"：每个格点最深有效层的值，深度坐标记 BOTTOM_FLAG
R5  整根水柱无有效值（陆地）→ 全 NaN

原始数据实测特性（2021-02 SCS 子集）：每根水柱自 0.506 m 起连续有效到底，
最深层之下没有"空洞"，因此 R1 与"目标深度深于海底"等价。
"""

from __future__ import annotations

from typing import Tuple

import numpy as np

from ..constants import BOTTOM_FLAG

__all__ = ["BOTTOM_FLAG", "find_bottom", "interpolate_level", "vertical_layers"]


def find_bottom(cube: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """返回每个格点最深有效层的 (索引, 值)。全 NaN 的列索引为 -1、值为 NaN。

    Parameters
    ----------
    cube : ndarray (ndepth, ny, nx)
        垂向剖面数据，NaN 表示无数据。
    """
    ndepth = cube.shape[0]
    valid = np.isfinite(cube)
    any_valid = valid.any(axis=0)

    # 从底部往上找第一个有效层
    deepest = ndepth - 1 - np.argmax(valid[::-1], axis=0)
    deepest = np.where(any_valid, deepest, -1).astype(np.int64)

    index = np.clip(deepest, 0, ndepth - 1)
    jj, ii = np.meshgrid(np.arange(cube.shape[1]), np.arange(cube.shape[2]),
                         indexing="ij")
    values = cube[index, jj, ii].astype(np.float32)
    values = np.where(any_valid, values, np.float32(np.nan))
    return deepest, values


def interpolate_level(
    cube: np.ndarray,
    depth_src: np.ndarray,
    target: float,
) -> np.ndarray:
    """把一列深度层插值到单个目标深度，返回 (ny, nx)。"""
    ndepth = cube.shape[0]
    k = int(np.searchsorted(depth_src, target, side="left"))

    if k <= 0:
        # 目标比最浅层还浅：用前两层线性外推（R2）
        if ndepth < 2:
            return np.full(cube.shape[1:], np.nan, dtype=np.float32)
        z0, z1 = float(depth_src[0]), float(depth_src[1])
        v0, v1 = cube[0], cube[1]
    elif k >= ndepth:
        # 目标比最深层还深：没有可用的夹逼层（R1）
        return np.full(cube.shape[1:], np.nan, dtype=np.float32)
    else:
        z0, z1 = float(depth_src[k - 1]), float(depth_src[k])
        v0, v1 = cube[k - 1], cube[k]

    dz = z1 - z0
    if abs(dz) < 1e-12:
        return v0.astype(np.float32)

    w = (target - z0) / dz
    out = v0 + w * (v1 - v0)          # NaN 会自然传播（R1/R5）
    if w == 0.0:
        out = np.where(np.isfinite(v0), v0, out)
    return out.astype(np.float32)


def vertical_layers(
    cube: np.ndarray,
    depth_src: np.ndarray,
    targets,
) -> Tuple[np.ndarray, np.ndarray]:
    """把 (ndepth, ny, nx) 的原始剖面转成 (nfix+1, ny, nx) 的分层结果。

    Returns
    -------
    layers : ndarray (nfix + 1, ny, nx), float32
        前 nfix 层是 ``targets`` 对应的固定深度，最后一层是底层（R4）。
    bottom_depth : ndarray (ny, nx), float32
        每格点最深有效层的实际深度（米）；陆地/全 NaN 列为 NaN。
    """
    cube = np.asarray(cube)
    if cube.ndim != 3:
        raise ValueError(f"cube 应为 (ndepth, ny, nx)，实际 {cube.shape}")
    if cube.shape[0] != len(depth_src):
        raise ValueError(
            f"深度维不一致: cube {cube.shape[0]} vs depth_src {len(depth_src)}"
        )

    depth_src = np.asarray(depth_src, dtype=np.float64)
    if np.any(np.diff(depth_src) <= 0):
        raise ValueError("depth_src 必须严格递增")

    nfix = len(targets)
    layers = np.empty((nfix + 1, cube.shape[1], cube.shape[2]), dtype=np.float32)
    for i, target in enumerate(targets):
        layers[i] = interpolate_level(cube, depth_src, float(target))

    deepest, bottom_vals = find_bottom(cube)
    layers[nfix] = bottom_vals

    with np.errstate(invalid="ignore"):
        bottom_depth = np.where(
            deepest >= 0,
            depth_src[np.clip(deepest, 0, None)],
            np.nan,
        ).astype(np.float32)

    return layers, bottom_depth
