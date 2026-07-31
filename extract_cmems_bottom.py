#!/usr/bin/env python3
"""
CMEMS 海底数据层提取
=====================
从 CMEMS 3D 原始数据中，按格点找到各自最深有效层的值，水平插值到 0.05°
网格后输出为独立的 2D+time 数据集（无 depth 维）。

与 ROMS 的 bottle 层对应：ROMS bottle 为底部 sigma 层原始值，CMEMS bottle
为各格点的最深非 NaN 层值——实际深度随局地水深变化（12 m ~ 5698 m）。

用法:
    python extract_cmems_bottom.py                      # 默认配置
    python extract_cmems_bottom.py --dry-run            # 预览参数
    python extract_cmems_bottom.py -o ./output/SCS_bottom.nc
    python extract_cmems_bottom.py --time 2023-01-01 2023-12-31  # 时间范围

输出:
    SCS_bottom_cmems.nc
      维度: time, latitude, longitude (无 depth 维)
      变量: {var}_bottom (time × lat × lon, float32)
            bottom_depth   (lat × lon, float32) — 模式水深 (m)
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import netCDF4
import numpy as np
import xarray as xr
from scipy.interpolate import RegularGridInterpolator

# ======================================================================
# 默认配置
# ======================================================================

# 输入文件 → 变量列表  (顺序: 第一个文件用于定义目标网格和 bottom_depth)
FILE_CONFIG: Dict[str, List[str]] = {
    "SCS_BGC_no3_po4_si_2023-2025.nc": ["no3", "po4", "si"],
    "SCS_BGC_DO_CHL_2025.nc":           ["o2", "chl"],
    "SCS_BGC_PH_2023-2025.nc":          ["ph"],
}

BASE_DIR = Path(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUTPUT = str(BASE_DIR / "output" / "SCS_bottom_cmems.nc")
TARGET_RESOLUTION = 0.05
COMPRESS_LEVEL = 5
KEEP_FLOAT64 = {"latitude", "longitude"}


# ======================================================================
# 工具函数
# ======================================================================

def _elapsed(t0: float) -> str:
    dt = time.time() - t0
    if dt < 60:
        return f"{dt:.1f}s"
    elif dt < 3600:
        return f"{dt / 60:.1f}min"
    else:
        return f"{dt / 3600:.1f}h"


def human_size(nbytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if nbytes < 1024:
            return f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:.1f} TB"


def _format_seconds(secs: float) -> str:
    """将纯秒数转为可读时间字符串 (不同于 _elapsed, 这是纯时长, 不减去当前时间)。"""
    if secs < 60:
        return f"{secs:.0f}s"
    elif secs < 3600:
        return f"{secs / 60:.0f}min"
    else:
        return f"{secs / 3600:.1f}h"


# ======================================================================
# 核心算法：逐格点找最深有效层
# ======================================================================

def find_deepest_valid(
    values_3d: np.ndarray,
    depth_1d: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    对 3D 场 (depth, lat, lon)，找到每个水平格点上最深非 NaN 值及其深度。

    算法 (向量化):
        1. 构建权重矩阵: 有效层=深度索引, NaN=-1
        2. argmax(weights, axis=0) → 最深有效层索引
        3. 高级索引取值

    Parameters
    ----------
    values_3d : np.ndarray, shape (depth, lat, lon)
    depth_1d : np.ndarray, shape (depth,)

    Returns
    -------
    bottom_vals : np.ndarray, shape (lat, lon), float32
    bottom_deps : np.ndarray, shape (lat, lon), float32
    """
    nd, nl, nx = values_3d.shape

    valid = ~np.isnan(values_3d)
    weights = np.broadcast_to(
        np.arange(nd, dtype=np.float32)[:, None, None],
        values_3d.shape,
    ).copy()
    weights[~valid] = -1.0

    deepest_idx = np.argmax(weights, axis=0).astype(np.int32)
    all_nan = ~valid.any(axis=0)
    deepest_idx[all_nan] = 0

    j_grid, i_grid = np.ogrid[:nl, :nx]
    bottom_vals = values_3d[deepest_idx, j_grid, i_grid].astype(np.float32)
    bottom_deps = depth_1d[deepest_idx].astype(np.float32)

    bottom_vals[all_nan] = np.nan
    bottom_deps[all_nan] = np.nan

    return bottom_vals, bottom_deps


# ======================================================================
# 水平插值 (scipy RegularGridInterpolator)
# ======================================================================

def interpolate_horizontal(
    values_2d: np.ndarray,
    src_lon: np.ndarray,
    src_lat: np.ndarray,
    tgt_lon: np.ndarray,
    tgt_lat: np.ndarray,
) -> np.ndarray:
    """
    双线性水平插值，src (src_lat × src_lon) → tgt (tgt_lat × tgt_lon)。
    """
    interp = RegularGridInterpolator(
        (src_lat, src_lon),
        values_2d,
        method="linear",
        bounds_error=False,
        fill_value=np.nan,
    )
    tgt_lon2d, tgt_lat2d = np.meshgrid(tgt_lon, tgt_lat)
    pts = np.column_stack((tgt_lat2d.ravel(), tgt_lon2d.ravel()))
    return interp(pts).reshape(tgt_lat2d.shape).astype(np.float32)


def build_target_grid(
    src_lon: np.ndarray,
    src_lat: np.ndarray,
    resolution: float,
) -> Tuple[np.ndarray, np.ndarray]:
    """从源网格范围构建目标均匀网格。"""
    lon_new = np.arange(
        float(src_lon.min()),
        float(src_lon.max()) + resolution,
        resolution,
        dtype=np.float64,
    )
    lat_new = np.arange(
        float(src_lat.min()),
        float(src_lat.max()) + resolution,
        resolution,
        dtype=np.float64,
    )
    return lon_new, lat_new


# ======================================================================
# 主流程
# ======================================================================

def main():
    parser = argparse.ArgumentParser(
        description="CMEMS 海底数据层提取 — 每个格点最深有效值 → 0.05° 水平插值",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python extract_cmems_bottom.py
  python extract_cmems_bottom.py --dry-run
  python extract_cmems_bottom.py -o ./output/SCS_bottom.nc
  python extract_cmems_bottom.py --time 2023-01-01 2023-12-31
        """,
    )
    parser.add_argument(
        "-o", "--output", default=DEFAULT_OUTPUT,
        help=f"输出文件路径 (默认: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--time", nargs=2, metavar=("START", "END"),
        default=None,
        help="时间范围 ISO 8601 (默认: 全部)",
    )
    parser.add_argument(
        "--resolution", type=float, default=TARGET_RESOLUTION,
        help=f"目标水平分辨率 (默认: {TARGET_RESOLUTION})",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="仅打印参数，不执行处理",
    )
    args = parser.parse_args()

    # -- 验证输入文件 -----------------------------------------------------
    file_map: Dict[str, List[str]] = {}
    for fname, vars_ in FILE_CONFIG.items():
        fpath = BASE_DIR / fname
        if fpath.exists():
            file_map[str(fpath)] = vars_
        else:
            print(f"[WARN] 跳过不存在的文件: {fpath}")

    if not file_map:
        print("[ERROR] 没有找到任何输入文件。")
        sys.exit(1)

    # -- 打印总览 ---------------------------------------------------------
    print("█" * 60)
    print("█  CMEMS 海底数据层提取 (逐时间步追加写入)")
    print("█" + " " * 36 + "█")
    print(f"█  输出:      {args.output}")
    print(f"█  分辨率:    {args.resolution}°")
    for fpath, vars_ in file_map.items():
        print(f"█  来源:      {Path(fpath).name}")
        print(f"█    变量:    {', '.join(vars_)}")
    if args.time:
        print(f"█  时间范围:  {args.time[0]} → {args.time[1]}")
    if args.dry_run:
        print("█  *** DRY RUN ***")
    print("█" * 60)

    if args.dry_run:
        print("\n[DRY RUN] 完成。")
        return

    # ==================================================================
    # Phase 1: 打开所有源文件，收集元数据
    # ==================================================================
    print("\n" + "=" * 60)
    print("  Phase 1: 打开源文件，收集元数据")
    print("=" * 60)

    datasets: Dict[str, xr.Dataset] = {}
    depth_arrays: Dict[str, np.ndarray] = {}
    file_vars: Dict[str, List[str]] = {}
    src_lons: Dict[str, np.ndarray] = {}
    src_lats: Dict[str, np.ndarray] = {}
    time_maps: Dict[str, np.ndarray] = {}  # file → reference time indices

    # 用第一个文件定义参考时间轴
    first_fpath = list(file_map.keys())[0]

    for fpath, vars_ in file_map.items():
        fname = Path(fpath).name
        print(f"\n  打开: {fname}")
        ds = xr.open_dataset(fpath)
        ds = ds.sortby("depth")

        if args.time:
            ds = ds.sel(time=slice(args.time[0], args.time[1]))

        datasets[fpath] = ds
        depth_arrays[fpath] = ds.depth.values.astype(np.float64)
        file_vars[fpath] = [v for v in vars_ if v in ds.data_vars]
        src_lons[fpath] = ds.longitude.values.astype(np.float64)
        src_lats[fpath] = ds.latitude.values.astype(np.float64)

        print(f"    时间步: {ds.sizes['time']}")
        print(f"    深度层: {ds.sizes['depth']} "
              f"({float(ds.depth.min()):.1f}–{float(ds.depth.max()):.0f} m)")
        print(f"    网格:   {ds.sizes['latitude']} lat × {ds.sizes['longitude']} lon")
        print(f"    变量:   {', '.join(file_vars[fpath])}")

    # 确定参考时间轴 (取第一个文件的时间)
    ref_ds = datasets[first_fpath]
    ref_time = ref_ds.time.values
    ntime = len(ref_time)
    print(f"\n  参考时间轴: {ntime} 步")
    print(f"    {str(ref_time[0])[:10]} → {str(ref_time[-1])[:10]}")

    # 建立每个文件的时间 → 参考时间索引映射
    for fpath in file_map:
        file_t = datasets[fpath].time.values
        # 查找每个参考时间在文件时间中的位置
        # 由于所有文件的时间轴与参考一致，使用简单的 datetime 比较
        indices = np.full(ntime, -1, dtype=np.int32)
        ref_dt = ref_time.astype("datetime64[D]")
        file_dt = file_t.astype("datetime64[D]")
        for t in range(ntime):
            match = np.where(file_dt == ref_dt[t])[0]
            if len(match) > 0:
                indices[t] = match[0]
        time_maps[fpath] = indices

    # ==================================================================
    # Phase 2: 建立目标水平网格 + 计算 bottom_depth
    # ==================================================================
    print("\n" + "=" * 60)
    print("  Phase 2: 目标网格 + bottom_depth")
    print("=" * 60)

    tgt_lon, tgt_lat = build_target_grid(
        src_lons[first_fpath], src_lats[first_fpath], args.resolution,
    )
    print(f"  目标网格: {len(tgt_lat)} lat × {len(tgt_lon)} lon")

    # bottom_depth: 从第一个文件的第一个时间步计算，一次即可
    # (已验证时间不变 + 跨变量一致)
    print(f"\n  计算 bottom_depth (模式水深)...")
    sample = ref_ds[file_vars[first_fpath][0]].isel(time=0).values
    _, bottom_depth_005 = find_deepest_valid(sample, depth_arrays[first_fpath])
    bottom_depth_005 = interpolate_horizontal(
        bottom_depth_005,
        src_lons[first_fpath], src_lats[first_fpath],
        tgt_lon, tgt_lat,
    )
    n_valid = (~np.isnan(bottom_depth_005)).sum()
    print(f"  有效格点: {n_valid} / {bottom_depth_005.size} "
          f"({100*n_valid/bottom_depth_005.size:.1f}%)")
    print(f"  深度范围: {np.nanmin(bottom_depth_005):.0f}–"
          f"{np.nanmax(bottom_depth_005):.0f} m")

    # ==================================================================
    # Phase 3: 收集所有输出变量名 + 建立坐标
    # ==================================================================
    print("\n" + "=" * 60)
    print("  Phase 3: 准备输出结构")
    print("=" * 60)

    all_out_vars: List[str] = []
    for fpath, vars_ in file_vars.items():
        for v in vars_:
            out_name = f"{v}_bottom"
            if out_name not in all_out_vars:
                all_out_vars.append(out_name)
    print(f"  输出变量 ({len(all_out_vars)}): {', '.join(all_out_vars)}")

    # 删除旧输出文件
    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    if os.path.exists(args.output):
        os.remove(args.output)

    # ==================================================================
    # Phase 4: 逐时间步处理 + 追加写入
    # ==================================================================
    print("\n" + "=" * 60)
    print(f"  Phase 4: 逐时间步处理 (共 {ntime} 步)")
    print("=" * 60)

    t_phase = time.time()
    first = True
    nlat_tgt, nlon_tgt = len(tgt_lat), len(tgt_lon)

    for t in range(ntime):
        t_step = time.time()
        date_str = str(ref_time[t])[:10]

        # 本时间步的变量收集  {var_name: 2D_array_at_005deg}
        step_data: Dict[str, np.ndarray] = {}

        for fpath, vars_ in file_vars.items():
            file_t_idx = time_maps[fpath][t]
            if file_t_idx < 0:
                continue  # 此文件不含本时间步

            ds = datasets[fpath]
            depth_arr = depth_arrays[fpath]
            src_lon = src_lons[fpath]
            src_lat = src_lats[fpath]

            # 加载当前时间步
            ds_t = ds.isel(time=file_t_idx)

            for var in vars_:
                out_name = f"{var}_bottom"

                # 提取底层值 (0.25°)
                values_3d = ds_t[var].values
                bot_vals_025, _ = find_deepest_valid(values_3d, depth_arr)

                # 水平插值 (0.25° → 0.05°)
                bot_vals_005 = interpolate_horizontal(
                    bot_vals_025, src_lon, src_lat, tgt_lon, tgt_lat,
                )

                step_data[out_name] = bot_vals_005

            del ds_t

        # ---- 写入当前时间步 -------------------------------------------
        if first:
            # 创建输出文件 (xarray)
            ds_init = xr.Dataset()

            # 坐标
            ds_init["time"] = xr.DataArray(
                [ref_time[t]], dims="time",
                attrs={"axis": "T"},
            )
            ds_init["latitude"] = xr.DataArray(
                tgt_lat, dims="latitude",
                attrs={"units": "degrees_north", "long_name": "Latitude"},
            )
            ds_init["longitude"] = xr.DataArray(
                tgt_lon, dims="longitude",
                attrs={"units": "degrees_east", "long_name": "Longitude"},
            )

            # bottom_depth (2D, 时间不变 — 只写一次，追加时不重复)
            ds_init["bottom_depth"] = xr.DataArray(
                bottom_depth_005,
                dims=("latitude", "longitude"),
                attrs={
                    "units": "m",
                    "long_name": "Seafloor depth (model bathymetry)",
                    "description": "Deepest valid CMEMS depth at each grid point",
                },
            )

            # 各变量
            for out_name in all_out_vars:
                data_3d = step_data.get(out_name)
                if data_3d is not None:
                    ds_init[out_name] = xr.DataArray(
                        data_3d[np.newaxis, :, :],
                        dims=("time", "latitude", "longitude"),
                        attrs={
                            "long_name": f"Bottom value of {out_name.replace('_bottom','')}",
                            "description": (
                                "Value at deepest valid CMEMS depth layer"
                            ),
                        },
                    )

            # 全局属性
            ds_init.attrs["title"] = "CMEMS Bottom Layer"
            ds_init.attrs["method"] = (
                "For each (time, lon, lat): find deepest non-NaN depth layer "
                "via vectorized argmax, then bilinear horizontal interpolation "
                "0.25° → 0.05°."
            )
            ds_init.attrs["source"] = ", ".join(
                Path(f).name for f in file_map
            )
            ds_init.attrs["created"] = time.strftime("%Y-%m-%d %H:%M:%S")
            ds_init.attrs["note"] = (
                "Variables absent for certain time ranges are NaN. "
                "bottom_depth is time-invariant (2D lat×lon field)."
            )

            # 编码
            encoding = {}
            for vn in ds_init.variables:
                if vn in ds_init.data_vars:
                    dtype = "float64" if vn in KEEP_FLOAT64 else "float32"
                    encoding[vn] = {
                        "dtype": dtype,
                        "zlib": True,
                        "complevel": COMPRESS_LEVEL,
                        "shuffle": True,
                    }
                else:
                    encoding[vn] = {
                        "zlib": True,
                        "complevel": COMPRESS_LEVEL,
                        "shuffle": True,
                    }

            ds_init.to_netcdf(
                args.output,
                format="NETCDF4",
                engine="netcdf4",
                unlimited_dims=["time"],
                encoding=encoding,
            )
            first = False

        else:
            # 追加写入 (netCDF4 低层 API)
            with netCDF4.Dataset(args.output, "a") as nc:
                idx = len(nc.dimensions["time"])

                # time: 将 datetime64 转为 "days since" 数值
                # xarray 初次写入时自动编码为此格式，追加时须匹配
                ref_date = np.datetime64("2023-01-01T00:00:00")
                days_since = int(
                    (ref_time[t] - ref_date) / np.timedelta64(1, "D")
                )
                nc.variables["time"][idx] = days_since

                # bottom_depth 是 2D 时间不变的，不追加

                # 各变量
                for out_name in all_out_vars:
                    if out_name in step_data:
                        nc.variables[out_name][idx, :, :] = step_data[out_name]
                    else:
                        nc.variables[out_name][idx, :, :] = np.nan

        # ---- 进度 ----
        elapsed_step = time.time() - t_step
        elapsed_total = time.time() - t_phase
        avg_per_step = elapsed_total / (t + 1)
        eta = avg_per_step * (ntime - t - 1)

        if (t + 1) % 30 == 0 or t == 0:
            print(f"  [{date_str}] {t+1:4d}/{ntime}  "
                  f"本步 {elapsed_step:.1f}s  "
                  f"平均 {avg_per_step:.1f}s  "
                  f"预计剩余 {_format_seconds(eta)}")

    # ==================================================================
    # Phase 5: 清理 + 验证
    # ==================================================================
    print(f"\n  Phase 4 完成, 耗时 {_elapsed(t_phase)}")

    # 关闭所有源文件
    for ds in datasets.values():
        ds.close()

    print("\n" + "=" * 60)
    print("  Phase 5: 验证输出")
    print("=" * 60)

    ds_out = xr.open_dataset(args.output)
    print(f"  {ds_out}")

    size_out = os.path.getsize(args.output)
    print(f"\n  文件大小: {human_size(size_out)}")

    # 快速检查
    for vname in all_out_vars:
        if vname in ds_out.data_vars:
            n_valid_any = (~np.isnan(ds_out[vname].values)).sum()
            n_total = ds_out[vname].size
            print(f"  {vname}: {n_valid_any}/{n_total} 有效 "
                  f"({100*n_valid_any/n_total:.1f}%)")

    ds_out.close()

    print(f"\n{'=' * 60}")
    print(f"  全部完成!")
    print(f"  输出: {args.output}")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
