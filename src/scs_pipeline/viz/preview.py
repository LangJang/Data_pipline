#!/usr/bin/env python3
"""
NetCDF 数据查看与预览绘图
=========================
快速查看下载的 Copernicus Marine NetCDF 文件结构，绘制预览图。

用法:
    scs-pipeline preview                                   # 配置中的默认文件
    scs-pipeline preview data/processed/SCS_cmems_no3_po4_si.nc
    scs-pipeline preview file.nc --plot                     # 信息 + 三合一预览图
    scs-pipeline preview file.nc --var chl --time 0 --depth 0 --plot
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import xarray as xr
import cartopy.crs as ccrs
import cartopy.feature as cfeature
import matplotlib.ticker as mticker

from ..settings import get_settings


# ======================================================================
# 默认值 — 来自 configs/default.yaml 的 viz 段，命令行参数可覆盖
# ======================================================================
DEFAULT_FILE = "data/processed/SCS_bottom_cmems.nc"
DEFAULT_VAR = None
DEFAULT_TIME = 0
DEFAULT_DEPTH = 0
DEFAULT_PLOT = True


# ======================================================================
# 1. 文件信息查看
# ======================================================================

def print_info(ds: xr.Dataset, filepath: str):
    """打印 NetCDF 文件的基本信息。"""
    print("\n" + "=" * 70)
    print(f"  文件: {Path(filepath).name}")
    print("=" * 70)

    # 维度概览
    print(f"\n维度:")
    for name, size in ds.sizes.items():
        coord = ds.coords.get(name)
        if coord is not None and len(coord) > 0:
            v0, v1 = coord.values[0], coord.values[-1]
            print(f"  {name:12s} = {size:6d}   ({v0} ~ {v1})")
        else:
            print(f"  {name:12s} = {size:6d}")

    # 时间维度详细列表
    if "time" in ds.coords:
        t = ds["time"].values
        if t.ndim == 0:  # 标量 — 只有一个时间点
            print(f"\n时间坐标 (单个):  {t}")
        elif len(t) > 0:
            n = len(t)
            print(f"\n时间坐标 (共 {n} 个):")
            if n <= 30:
                for i, v in enumerate(t):
                    print(f"  [{i:4d}]  {v}")
            else:
                for i in range(10):
                    print(f"  [{i:4d}]  {t[i]}")
                print(f"   ...   (省略 {n - 20} 个)")
                for i in range(n - 10, n):
                    print(f"  [{i:4d}]  {t[i]}")

    # 深度维度详细列表
    if "depth" in ds.coords:
        d = ds["depth"].values
        if d.ndim == 0:  # 标量 — 只有一个深度
            print(f"\n深度坐标 (单个):  {float(d):.1f} m")
        elif len(d) > 0:
            n = len(d)
            print(f"\n深度坐标 (共 {n} 层):")
            if n <= 30:
                for i, v in enumerate(d):
                    print(f"  [{i:4d}]  {float(v):.1f} m")
            else:
                for i in range(15):
                    print(f"  [{i:4d}]  {float(d[i]):.1f} m")
                print(f"   ...   (省略 {n - 30} 层)")
                for i in range(n - 15, n):
                    print(f"  [{i:4d}]  {float(d[i]):.1f} m")

    # 变量
    print(f"\n变量:")
    for vname in ds.data_vars:
        da = ds[vname]
        shape_str = " × ".join(str(s) for s in da.shape)
        unit = da.attrs.get("units", "")
        long = da.attrs.get("long_name", "")
        print(f"  {vname:12s}  ({shape_str})  [{unit}]  {long}")
        # 数值范围
        values = da.values
        if np.isfinite(values).any():
            vmin = float(np.nanmin(values))
            vmax = float(np.nanmax(values))
            print(f"  {'':12s}  range: {vmin:.4g} ~ {vmax:.4g}")

    # 全局属性 (精简)
    print(f"\n全局属性:")
    for key in ["title", "dataset", "source", "institution", "Conventions",
                "product_type", "time_coverage_start", "time_coverage_end"]:
        val = ds.attrs.get(key)
        if val:
            print(f"  {key}: {val}")

    size_gb = ds.nbytes / 1e9
    print(f"\n内存占用: {size_gb:.1f} GB")


# ======================================================================
# 2. 预览绘图
# ======================================================================

def plot_preview(
    ds: xr.Dataset,
    var_name: str,
    filepath: str,
    time_idx: int = 0,
    depth_idx: int = 0,
):
    """
    绘制一张包含 3 个子图的预览图:
      (a) 指定深度层的地图
      (b) 指定经纬度点的时间序列
      (c) 指定经纬度点的垂直剖面
    """
    if var_name not in ds.data_vars:
        available = list(ds.data_vars)
        print(f"\n变量 '{var_name}' 不存在。可选: {available}")
        return False

    da = ds[var_name]
    unit = da.attrs.get("units", "")
    long_name = da.attrs.get("long_name", var_name)
    fname = Path(filepath).name

    has_depth = "depth" in da.dims
    has_time = "time" in da.dims
    has_lat = "latitude" in da.dims
    has_lon = "longitude" in da.dims

    if not (has_lat and has_lon):
        print("数据没有经纬度坐标, 无法绘制地图。")
        return False

    # --- 选择中心点 ---
    lat = da["latitude"].values
    lon = da["longitude"].values
    c_lat = float(lat[len(lat) // 2])
    c_lon = float(lon[len(lon) // 2])

    fig, axes = plt.subplots(1, 3, figsize=(16, 5))
    fig.suptitle(f"{fname} — {var_name} [{unit}]\n{long_name}", fontsize=11, y=1.02)

    # --- (a) 地图: 指定时间 + 指定深度 ---
    ax0 = axes[0]
    slice_kwargs = {}
    if has_time and len(da["time"]) > time_idx:
        slice_kwargs["time"] = da["time"].values[time_idx]
    if has_depth and len(da["depth"]) > depth_idx:
        slice_kwargs["depth"] = da["depth"].values[depth_idx]

    da_2d = da.sel(**slice_kwargs, method="nearest")
    # 降到 2D
    for d in list(da_2d.dims):
        if d not in ("latitude", "longitude"):
            if len(da_2d[d]) > 0:
                da_2d = da_2d.isel({d: 0})
            else:
                da_2d = da_2d.squeeze(d, drop=True)

    # Cartopy 地图
    proj = ccrs.PlateCarree()
    ax0 = plt.subplot(1, 3, 1, projection=proj)
    ax0.add_feature(cfeature.LAND, facecolor="0.9", edgecolor="none")
    ax0.add_feature(cfeature.COASTLINE, linewidth=0.5)
    ax0.add_feature(cfeature.BORDERS, linewidth=0.3)

    vmin = float(np.nanpercentile(da_2d.values, 2))
    vmax = float(np.nanpercentile(da_2d.values, 98))
    im = ax0.pcolormesh(
        da_2d["longitude"], da_2d["latitude"], da_2d.values,
        cmap="Spectral_r", vmin=vmin, vmax=vmax, transform=proj,
    )
    ax0.set_xlim(da_2d["longitude"].values[0], da_2d["longitude"].values[-1])
    ax0.set_ylim(da_2d["latitude"].values[0], da_2d["latitude"].values[-1])
    ax0.gridlines(draw_labels=True, linewidth=0.3, color="gray", alpha=0.5)

    title_parts = []
    if has_time and "time" in slice_kwargs:
        title_parts.append(str(slice_kwargs["time"])[:10])
    if has_depth and "depth" in slice_kwargs:
        title_parts.append(f"depth={slice_kwargs['depth']:.1f}m")
    ax0.set_title("Map " + " | ".join(title_parts), fontsize=10)
    plt.colorbar(im, ax=ax0, label=unit, shrink=0.75)

    # --- (b) 时间序列: 定深度 + 定位置 ---
    ax1 = axes[1]
    if has_time:
        ts_kwargs = {}
        ts_kwargs["latitude"] = c_lat
        ts_kwargs["longitude"] = c_lon
        if has_depth and len(da["depth"]) > depth_idx:
            ts_kwargs["depth"] = da["depth"].values[depth_idx]
        da_ts = da.sel(**ts_kwargs, method="nearest")
        for d in list(da_ts.dims):
            if d != "time":
                if len(da_ts[d]) > 0:
                    da_ts = da_ts.isel({d: 0})
                else:
                    da_ts = da_ts.squeeze(d, drop=True)

        ax1.plot(da_ts["time"].values, da_ts.values, color="steelblue", linewidth=0.8)
        ax1.set_title(f"Time Series @ ({c_lat:.1f}°N, {c_lon:.1f}°E)", fontsize=10)
        ax1.set_xlabel("Time")
        ax1.set_ylabel(f"{var_name} [{unit}]")
        ax1.tick_params(axis="x", rotation=30)
        ax1.grid(True, alpha=0.3)
    else:
        ax1.text(0.5, 0.5, "no time dimension", ha="center", va="center", transform=ax1.transAxes)

    # --- (c) 垂直剖面: 定时间 + 定位置 ---
    ax2 = axes[2]
    if has_depth and len(da["depth"]) > 1:
        pf_kwargs = {}
        pf_kwargs["latitude"] = c_lat
        pf_kwargs["longitude"] = c_lon
        if has_time and len(da["time"]) > time_idx:
            pf_kwargs["time"] = da["time"].values[time_idx]
        da_pf = da.sel(**pf_kwargs, method="nearest")
        for d in list(da_pf.dims):
            if d != "depth":
                if len(da_pf[d]) > 0:
                    da_pf = da_pf.isel({d: 0})
                else:
                    da_pf = da_pf.squeeze(d, drop=True)

        ax2.plot(da_pf.values, da_pf["depth"].values, color="coral", linewidth=1.2)
        ax2.invert_yaxis()
        ax2.set_title(f"Profile @ ({c_lat:.1f}°N, {c_lon:.1f}°E)", fontsize=10)
        ax2.set_xlabel(f"{var_name} [{unit}]")
        ax2.set_ylabel("Depth (m)")
        ax2.grid(True, alpha=0.3)
    else:
        ax2.text(0.5, 0.5, "no depth dimension", ha="center", va="center", transform=ax2.transAxes)

    plt.tight_layout()

    # 保存
    out_name = f"{Path(filepath).stem}_{var_name}_preview.png"
    plt.savefig(out_name, dpi=150, bbox_inches="tight")
    plt.show()
    print(f"  → 图已保存: {out_name}")
    return True


# ======================================================================
# CLI
# ======================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scs-pipeline preview",
        description="NetCDF 数据查看与预览绘图",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  scs-pipeline preview
  scs-pipeline preview data/processed/SCS_cmems_no3_po4_si.nc
  scs-pipeline preview file.nc --plot
  scs-pipeline preview file.nc --var chl --time 0 --depth 0 --plot
        """,
    )
    parser.add_argument("files", nargs="*", help="NetCDF 文件路径 (不填则用 config 中的 viz.file)")
    parser.add_argument("--plot", action="store_true", default=None, help="绘制预览图")
    parser.add_argument("--var", default=None, help="要绘图的变量名 (默认取文件第一个变量)")
    parser.add_argument("--time", type=int, default=None, help="时间索引")
    parser.add_argument("--depth", type=int, default=None, help="深度索引")
    return parser


def main(argv=None) -> int:
    settings = get_settings()
    args = build_parser().parse_args(argv)

    # 无文件参数时使用配置中的默认值
    files = args.files if args.files else [str(settings.path("viz.file"))]
    plot = args.plot if args.plot is not None else bool(settings.get_in("viz.plot", DEFAULT_PLOT))
    var = args.var if args.var is not None else settings.get_in("viz.var")
    time_idx = args.time if args.time is not None else int(settings.get_in("viz.time", DEFAULT_TIME))
    depth_idx = args.depth if args.depth is not None else int(settings.get_in("viz.depth", DEFAULT_DEPTH))

    missing = 0
    for filepath in files:
        p = Path(filepath)
        if not p.exists():
            print(f"文件不存在: {filepath}")
            missing += 1
            continue

        ds = xr.open_dataset(filepath)
        print_info(ds, filepath)

        if plot:
            var_name = var
            if var_name is None:
                var_name = list(ds.data_vars)[0]
                print(f"\n未指定 --var, 使用第一个变量: {var_name}")

            if not plot_preview(ds, var_name, filepath, time_idx=time_idx, depth_idx=depth_idx):
                missing += 1

    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())

