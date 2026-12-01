#!/usr/bin/env python3
"""检查 CMEMS 原始文件的内部结构（只看表头 + 表层切片，不会读整个文件）。

用法:
    python scripts/inspect_cmems_file.py data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc
    python scripts/inspect_cmems_file.py <文件> --var no3 --time 0 --depth 0
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import netCDF4 as nc
import numpy as np


def _stats(arr: np.ndarray) -> str:
    data = np.ma.masked_invalid(np.ma.asarray(arr, dtype="float64"))
    if data.count() == 0:
        return "全为缺失值"
    return (f"min={data.min():.4g} max={data.max():.4g} mean={data.mean():.4g} "
            f"有效={data.count()}/{data.size} ({100 * data.count() / data.size:.1f}%)")


def main() -> int:
    ap = argparse.ArgumentParser(description="CMEMS 原始文件结构检查")
    ap.add_argument("files", nargs="+", help="NetCDF 文件路径")
    ap.add_argument("--var", default=None, help="只看某个变量（默认全部）")
    ap.add_argument("--time", type=int, default=0, help="用于统计的时间索引")
    ap.add_argument("--depth", type=int, default=0, help="用于统计的深度索引")
    args = ap.parse_args()

    for path_str in args.files:
        path = Path(path_str)
        if not path.is_file():
            print(f"[跳过] 文件不存在: {path}")
            continue

        ds = nc.Dataset(path)
        print("=" * 78)
        print(f"文件: {path}")
        print(f"大小: {path.stat().st_size / 1024 ** 2:.1f} MB    格式: {ds.data_model}")
        print("=" * 78)

        # ---- 维度 ----
        print("\n[维度]")
        for name, dim in ds.dimensions.items():
            print(f"  {name:<12} {len(dim):>7}  {'(unlimited)' if dim.isunlimited() else ''}")

        # ---- 全局属性 ----
        keep = ("title", "source", "institution", "product_id", "dataset_id",
                "Conventions", "comment", "history", "references")
        attrs = {k: ds.getncattr(k) for k in keep if k in ds.ncattrs()}
        if attrs:
            print("\n[全局属性]")
            for k, v in attrs.items():
                text = str(v).replace("\n", " ")
                print(f"  {k:<12} {text[:110]}")

        # ---- 坐标 ----
        print("\n[坐标]")
        for name in ("time", "depth", "latitude", "longitude", "lat", "lon"):
            if name not in ds.variables:
                continue
            v = ds.variables[name]
            values = np.asarray(v[:], dtype="float64")
            flat = values.ravel()
            units = getattr(v, "units", "")
            if flat.size == 1:
                desc = f"{flat[0]:g}"
            elif flat.size > 1:
                step = np.diff(flat)
                step_txt = f"{step[0]:g}" if np.allclose(step, step[0]) else "非均匀"
                desc = f"{flat[0]:g} … {flat[-1]:g}  步长 {step_txt}"
            else:
                desc = "(空)"
            print(f"  {name:<12} {v.shape!s:<22} {desc:<38} [{units}]")
            if name == "time":
                first = nc.num2date(
                    values.ravel()[0], units, getattr(v, "calendar", "standard")
                )
                print(f"  {'':<12} 首个时间步: {first}")

        # ---- 数据变量 ----
        print("\n[数据变量]")
        for name, v in ds.variables.items():
            if name in ("time", "depth", "latitude", "longitude", "lat", "lon"):
                continue
            if args.var and name != args.var:
                continue
            dims = v.dimensions
            units = getattr(v, "units", "")
            fill = getattr(v, "_FillValue", getattr(v, "missing_value", None))
            print(f"  {name:<10} {str(v.shape):<28} {v.dtype}  [{units}]"
                  f"{'  _FillValue=' + str(fill) if fill is not None else ''}")
            if v.ndim == 4 and "time" in dims and "depth" in dims:
                t = min(args.time, v.shape[dims.index("time")] - 1)
                d = min(args.depth, v.shape[dims.index("depth")] - 1)
                slab = v[t, d, :, :]
                if fill is not None:
                    slab = np.ma.masked_values(slab, fill)
                print(f"  {'':<10} 表层切片 (t={t}, d={d}): {_stats(slab)}")

        ds.close()
        print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
