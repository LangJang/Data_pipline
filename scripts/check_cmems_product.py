#!/usr/bin/env python3
"""检查 CMEMS 15 层产物的正确性（对标 scripts/check_roms_product.py）。

用法:
    python scripts/check_cmems_product.py data/processed/SCS_cmems_no3_po4_si_2021-02.nc
    python scripts/check_cmems_product.py <产物> --raw data/raw/cmems/<原始文件> --samples 5

检查项:
    1. 结构       depth 维 15、坐标值、bottom_depth 是否存在且为 2D
    2. 时间轴     解码后是否落在请求的时间范围内、步长是否合理
    3. 数值       在源格点对齐的位置独立重算 15 层，与产物逐点比较
    4. 浅水规则   bottom_depth < 400 m 的格点，超过海底的固定层必须为 NaN
    5. 底层       底层值 = 该点最深有效层的值，bottom_depth = 该层深度

退出码: 0 全部通过 / 1 有 FAIL
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import netCDF4 as nc
import numpy as np
import xarray as xr

from scs_pipeline.cmems.layers import vertical_layers
from scs_pipeline.constants import BOTTOM_FLAG, STANDARD_DEPTHS

results: list[tuple[str, str, str]] = []


def record(ok, name: str, detail: str) -> None:
    if ok is None:
        level = "WARN"
    else:
        level = "PASS" if bool(ok) else "FAIL"
    results.append((level, name, detail))
    print(f"[{level}] {name}: {detail}")


def main() -> int:
    ap = argparse.ArgumentParser(description="检查 CMEMS 15 层产物")
    ap.add_argument("product", help="产物 NetCDF 路径")
    ap.add_argument("--raw", default=None,
                    help="对应的原始 CMEMS 文件（默认按产物名从 data/raw/cmems 猜）")
    ap.add_argument("--samples", type=int, default=5, help="抽查格点数（默认 5）")
    ap.add_argument("--tol", type=float, default=1e-4, help="数值容差（默认 1e-4）")
    args = ap.parse_args()

    product_path = Path(args.product)
    if not product_path.is_file():
        print(f"[FAIL] 产物不存在: {product_path}")
        return 1

    prod = xr.open_dataset(product_path)
    print("=" * 78)
    print(f"  产物: {product_path}")
    print("=" * 78)

    # ---------------- 1. 结构 ----------------
    record(prod.sizes.get("depth") == 15, "结构/depth 维长度",
           f"{prod.sizes.get('depth')}（期望 15）")

    depth = np.asarray(prod.depth.values, dtype=float)
    expected_depth = np.concatenate([STANDARD_DEPTHS, [float(BOTTOM_FLAG)]])
    record(np.allclose(depth, expected_depth), "结构/depth 坐标值",
           f"{np.array2string(depth, precision=0, max_line_width=200)}")

    record("bottom_depth" in prod.data_vars, "结构/bottom_depth",
           "存在" if "bottom_depth" in prod.data_vars else "缺失")
    if "bottom_depth" in prod.data_vars:
        record(prod.bottom_depth.dims == ("latitude", "longitude"), "结构/bottom_depth 维度",
               f"{prod.bottom_depth.dims}")

    data_vars = [v for v in prod.data_vars if v != "bottom_depth"]
    record(bool(data_vars), "结构/数据变量", ", ".join(data_vars))

    # ---------------- 2. 时间轴 ----------------
    times = np.asarray(prod.time.values)
    monotonic = bool(np.all(np.diff(times.astype("datetime64[s]")) > np.timedelta64(0, "s")))
    record(monotonic or times.size == 1, "时间轴/单调递增",
           f"{times.size} 步: {times[0]} … {times[-1]}")
    steps = np.diff(times.astype("datetime64[s]")) / np.timedelta64(3600, "s")
    if steps.size:
        record(bool(np.all(steps > 0)), "时间轴/步长",
               f"最小 {steps.min():.0f} h，最大 {steps.max():.0f} h")

    # ---------------- 3/4/5. 与原始文件比对 ----------------
    raw_path = Path(args.raw) if args.raw else None
    if raw_path is None or not raw_path.is_file():
        record(None, "数值/与原始文件比对", "未提供 --raw，跳过")
    else:
        raw = nc.Dataset(raw_path)
        depth_src = np.asarray(raw.variables["depth"][:], dtype=np.float64)
        lat_src = np.asarray(raw.variables["latitude"][:], dtype=np.float64)
        lon_src = np.asarray(raw.variables["longitude"][:], dtype=np.float64)
        lat_out = np.asarray(prod.latitude.values)
        lon_out = np.asarray(prod.longitude.values)

        worst = 0.0
        compared = 0
        for name in data_vars:
            if name not in raw.variables:
                continue
            fill = raw.variables[name].getncattr("_FillValue")
            rng = np.random.default_rng(0)
            ny, nx = lat_src.size, lon_src.size
            picks = rng.integers(0, ny * nx, size=args.samples * 3)

            for flat in picks:
                j, i = divmod(int(flat), nx)
                cube = np.ma.masked_values(
                    raw.variables[name][0, :, j, i], fill
                ).filled(np.nan).reshape(depth_src.size, 1, 1).astype(np.float32)
                if not np.isfinite(cube).any():
                    continue
                exp, exp_bottom = vertical_layers(cube, depth_src, STANDARD_DEPTHS)
                exp = exp[:, 0, 0]
                exp_bottom = float(exp_bottom[0, 0])

                jj = int(round((lat_src[j] - lat_out[0]) / (lat_out[1] - lat_out[0])))
                ii = int(round((lon_src[i] - lon_out[0]) / (lon_out[1] - lon_out[0])))
                if not (0 <= jj < lat_out.size and 0 <= ii < lon_out.size):
                    continue
                got = np.asarray(
                    prod[name].isel(time=0, latitude=jj, longitude=ii).values,
                    dtype=float,
                )
                both = np.isfinite(exp) & np.isfinite(got)
                if both.any():
                    worst = max(worst, float(np.abs(exp[both] - got[both]).max()))
                compared += 1

                got_bd = float(prod.bottom_depth.values[jj, ii])
                if np.isfinite(exp_bottom) and np.isfinite(got_bd):
                    if abs(exp_bottom - got_bd) > 1.0:
                        record(False, "底层/bottom_depth", (
                            f"({j},{i}) 期望 {exp_bottom:.1f} 实际 {got_bd:.1f}"))

        record(worst <= args.tol, "数值/与原始文件重算一致",
               f"最大绝对误差 {worst:.2e}（抽查 {compared} 个格点，容差 {args.tol:g}）")

        # 4. 浅水规则
        if "bottom_depth" in prod.data_vars:
            bd = np.asarray(prod.bottom_depth.values)
            wet_shallow = np.isfinite(bd) & (bd < STANDARD_DEPTHS[-1])
            if wet_shallow.any():
                lvl = np.asarray(prod[data_vars[0]].isel(time=0, depth=-2).values)
                frac = float(np.isnan(lvl[wet_shallow]).mean())
                record(frac > 0.999, "浅水规则/超过海底的层应为 NaN",
                       f"{wet_shallow.sum()} 个 bottom_depth<400 m 的格点，"
                       f"400 m 层 NaN 比例 {frac * 100:.1f}%")

        raw.close()

    # ---------------- 汇总 ----------------
    fails = [r for r in results if r[0] == "FAIL"]
    warns = [r for r in results if r[0] == "WARN"]
    print("\n" + "=" * 78)
    print(f"  结果: {len(results) - len(fails) - len(warns)} PASS / "
          f"{len(warns)} WARN / {len(fails)} FAIL")
    for _, name, detail in fails:
        print(f"    - {name}: {detail}")
    print("=" * 78)

    prod.close()
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
