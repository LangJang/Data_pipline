#!/usr/bin/env python3
"""
CMEMS 数据统一处理
====================
将 CMEMS (Copernicus Marine) 原始 NetCDF 数据经过三步处理，输出可直接用于
对比分析的标准化 NetCDF 文件：

  步骤 1 — 时空插值：统一到 0.05° 水平网格 × 14 层标准深度 (0–400 m)
  步骤 2 — 时间坐标修复：修复步骤 1 中因低层 API 写入导致的时间坐标乱码
  步骤 3 — 精度压缩：float64 → float32 + zlib level-5 压缩

三步串联运行，一次调用完成全部处理。

用法:
    scs-pipeline cmems-regrid
    scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_2023.nc -o data/processed/SCS_final.nc
    scs-pipeline cmems-regrid --time 2023-01-01 2023-12-31
    scs-pipeline cmems-regrid --dry-run

原脚本对应关系 (重构前):
    02_process_cmems.py  →  步骤 1
    debug.py             →  步骤 2
    compress_cmems.py    →  步骤 3
"""

from __future__ import annotations

import argparse
import os
import time
from typing import List, Optional, Tuple

import netCDF4
import numpy as np
import xarray as xr

from ..constants import (
    COMPRESS_LEVEL,
    GRID_RESOLUTION,
    KEEP_FLOAT64_CMEMS,
    STANDARD_DEPTHS,
)
from ..settings import get_settings
from ..util import elapsed as _elapsed
from ..util import human_size

# ======================================================================
# 默认值 — 由 configs/default.yaml 提供，命令行参数可覆盖
# ======================================================================

TARGET_DEPTH = STANDARD_DEPTHS
TARGET_RESOLUTION = GRID_RESOLUTION
KEEP_FLOAT64 = KEEP_FLOAT64_CMEMS


# ======================================================================
# 工具函数
# ======================================================================

def find_coord(ds: xr.Dataset, candidates: List[str]) -> str:
    """从候选名称列表中自动识别数据集中的坐标变量名。"""
    for name in candidates:
        if name in ds.coords:
            return name
    raise ValueError(f"找不到坐标变量，候选: {candidates}")


# ======================================================================
# 步骤 1 — 时空插值
# ======================================================================

def step1_interpolate(
    input_path: str,
    temp_output: str,
    time_start: str,
    time_end: str,
    target_depth: np.ndarray = TARGET_DEPTH,
    resolution: float = TARGET_RESOLUTION,
    dry_run: bool = False,
) -> Tuple[int, int, int]:
    """
    将 CMEMS 原始数据插值到统一时空网格。

    处理流程:
        1. 打开数据集，按时间切片
        2. 自动识别 lon / lat / depth 坐标名
        3. 深度排序并裁剪到 0–420 m (保留 411.8 m 锚点)
        4. 建立 0.05° 均匀水平网格
        5. 逐时间步三维线性插值 (depth, lon, lat) + 外推
        6. 追加写入输出文件 (内存友好)

    Parameters
    ----------
    input_path : str
        CMEMS 原始 NetCDF 文件路径。
    temp_output : str
        步骤 1 输出路径 (中间文件)。
    time_start, time_end : str
        ISO 8601 时间范围 (如 "2023-01-01")。
    target_depth : np.ndarray
        目标深度层 (m), shape (N,).
    resolution : float
        目标水平分辨率 (度)。
    dry_run : bool
        仅打印参数，不实际处理。

    Returns
    -------
    (ntime, nlat, nlon) : 输出数据的 time × lat × lon 维度大小。
    """
    print("\n" + "=" * 65)
    print("  步骤 1/3 — 时空插值")
    print("=" * 65)

    # -- 参数打印 ---------------------------------------------------------
    print(f"  输入文件:     {input_path}")
    print(f"  中间输出:     {temp_output}")
    print(f"  时间范围:     {time_start} → {time_end}")
    print(f"  目标分辨率:   {resolution}°")
    print(f"  目标深度层:   {len(target_depth)} 层 ({target_depth[0]:.0f}–{target_depth[-1]:.0f} m)")

    if dry_run:
        print("\n  [DRY RUN] 跳过实际处理。")
        return 0, 0, 0

    # -- 打开数据集 -------------------------------------------------------
    print("\n  [1.1] 打开数据集...")
    t0 = time.time()

    ds = xr.open_dataset(input_path)
    ds = ds.sel(time=slice(time_start, time_end))
    print(f"        原始数据: {dict(ds.sizes)}")
    print(f"        耗时: {_elapsed(t0)}")

    # -- 自动识别坐标 -----------------------------------------------------
    print("\n  [1.2] 识别坐标变量...")

    lon_name   = find_coord(ds, ["longitude", "lon"])
    lat_name   = find_coord(ds, ["latitude", "lat"])
    depth_name = find_coord(ds, ["depth", "z"])

    print(f"        longitude = '{lon_name}'")
    print(f"        latitude  = '{lat_name}'")
    print(f"        depth     = '{depth_name}'")

    has_time = "time" in ds.dims
    ntime = ds.sizes["time"] if has_time else 1
    print(f"        时间步数: {ntime}")

    # -- 深度预处理 -------------------------------------------------------
    # 裁剪上限设为 420 m 而非 400 m，目的是保留 411.8 m 深度层作为插值锚点。
    # 否则 370.7 m 之后无层可用，400 m 目标深度外推后全为 NaN。
    print("\n  [1.3] 深度预处理 (排序 + 裁剪 0–420 m, 保留 411.8 m 锚点)...")

    ds = ds.sortby(depth_name)
    ds = ds.sel({depth_name: slice(0, 420)})

    ndepth_orig = ds.sizes[depth_name]
    print(f"        原始深度层: {ndepth_orig} → 目标深度层: {len(target_depth)}")

    # -- 建立目标水平网格 -------------------------------------------------
    print("\n  [1.4] 建立目标水平网格 (0.05°)...")

    lon_min = float(ds[lon_name].min())
    lon_max = float(ds[lon_name].max())
    lat_min = float(ds[lat_name].min())
    lat_max = float(ds[lat_name].max())

    lon_new = np.arange(lon_min, lon_max + resolution, resolution, dtype=np.float64)
    lat_new = np.arange(lat_min, lat_max + resolution, resolution, dtype=np.float64)

    print(f"        目标网格: {len(lat_new)} lat × {len(lon_new)} lon")
    print(f"        空间范围: lon [{lon_min:.2f}, {lon_max:.2f}], "
          f"lat [{lat_min:.2f}, {lat_max:.2f}]")

    # -- 删除旧中间文件 ---------------------------------------------------
    if os.path.exists(temp_output):
        os.remove(temp_output)

    # -- 逐时间步插值 + 追加写入 ------------------------------------------
    print(f"\n  [1.5] 逐时间步插值 (共 {ntime} 步)...")

    first = True

    for i in range(ntime):
        t_step = time.time()

        # 当前时间切片
        if has_time:
            ds_t = ds.isel(time=i)
        else:
            ds_t = ds

        # ------- 核心: 三维线性插值 -------
        # 三个维度上同时线性插值:
        #   - depth:  原始 0.5–411.8 m 层 → 目标 0–400 m 标准层
        #   - lon/lat: 原始 0.25° 网格 → 目标 0.05° 均匀网格
        # fill_value="extrapolate" 保证 0 m (略浅于最浅原始层 0.5 m)
        # 不出 NaN，而是沿线外推；400 m 落在 [370.7, 411.8] 区间内，正常内插。
        ds_out = ds_t.interp(
            {
                depth_name: target_depth,
                lon_name:   lon_new,
                lat_name:   lat_new,
            },
            method="linear",
            kwargs={"fill_value": "extrapolate"},
        )

        # 恢复 time 维度
        if has_time:
            time_value = ds.time.isel(time=i).values
            ds_out = ds_out.expand_dims(time=[time_value])

        # 写入 NetCDF
        if first:
            ds_out.to_netcdf(
                temp_output,
                format="NETCDF4",
                unlimited_dims=["time"] if has_time else None,
            )
            first = False
        else:
            with netCDF4.Dataset(temp_output, "a") as nc:
                if has_time:
                    idx = len(nc.dimensions["time"])
                    nc.variables["time"][idx] = ds_out.time.values[0]
                    for var in ds_out.data_vars:
                        nc.variables[var][idx, :, :, :] = ds_out[var].values

        print(f"        时间步 {i+1:4d}/{ntime}  耗时 {_elapsed(t_step)}")

        del ds_t, ds_out

    ds.close()
    print(f"        插值完成，总耗时 {_elapsed(t0)}")

    return ntime, len(lat_new), len(lon_new)


# ======================================================================
# 步骤 2 — 时间坐标修复
# ======================================================================

def step2_repair_time(temp_output: str, ntime: int, dry_run: bool = False) -> None:
    """
    修复步骤 1 中因低层 netCDF4 API 写入导致的 datetime64 坐标乱码。

    问题根因:
        步骤 1 使用 xarray 做插值 (保留正确的 datetime64 时间值)，但追加写
        入时绕过 xarray 直接用 netCDF4 低层 API (`nc.variables["time"][idx] = ...`)。
        netCDF4 的赋值操作对 numpy datetime64 类型的编码处理与 xarray 不一致，
        导致时间值损坏 (显示为乱码或异常值)。

    修复策略:
        用连续的 int32 索引 (0, 1, 2, ...) 替换时间值。

        units 属性不在这里设置——它由步骤 1 首次写盘时 xarray 自动写成
        "days since <首个时间步>"，所以 0..N-1 解码回来正好是原始日期。
        实测 (2026-12-01, 合成数据): units = "days since 2023-01-01"，
        时间轴解码为 2023-01-01/02/03，正确。

        成立前提是**逐日、连续、无缺测**的时间轴；若时间轴有跳跃或为
        次日均值，索引与日期的对应关系会失真。

    Parameters
    ----------
    temp_output : str
        步骤 1 输出文件路径 (原地修改)。
    ntime : int
        时间步总数。
    dry_run : bool
        仅打印参数，不实际处理。
    """
    print("\n" + "=" * 65)
    print("  步骤 2/3 — 时间坐标修复")
    print("=" * 65)

    print(f"  文件:     {temp_output}")
    print(f"  时间步数: {ntime}")
    print(f"  策略:     替换为 int32 索引 (0..{ntime - 1})")

    if dry_run:
        print("\n  [DRY RUN] 跳过实际处理。")
        return

    print("\n  [2.1] 修复时间坐标...")
    t0 = time.time()

    nc = netCDF4.Dataset(temp_output, "a")
    time_var = nc.variables["time"]

    # 保存修复前的值用于诊断
    before_sample = time_var[:min(5, len(time_var))].copy()
    print(f"        修复前 (前 5): {before_sample}")

    # 写入连续索引
    time_var[:] = np.arange(len(time_var), dtype=np.int32)

    after_sample = time_var[:min(5, len(time_var))]
    print(f"        修复后 (前 5): {after_sample}")

    nc.close()
    print(f"        修复完成，耗时 {_elapsed(t0)}")


# ======================================================================
# 步骤 3 — 精度压缩
# ======================================================================

def step3_compress(
    temp_output: str,
    final_output: str,
    keep_float64: set = KEEP_FLOAT64,
    complevel: int = COMPRESS_LEVEL,
    dry_run: bool = False,
) -> None:
    """
    将中间文件压缩为最终输出。

    处理内容:
        1. float64 数据变量 → float32 (坐标变量除外)
        2. zlib 压缩 (level 5) + shuffle 过滤器
        3. 写入最终 NetCDF4 文件

    Parameters
    ----------
    temp_output : str
        步骤 2 修复后的中间文件。
    final_output : str
        最终输出路径。
    keep_float64 : set
        保持 float64 的变量名集合。
    complevel : int
        zlib 压缩级别 (1–9)。
    dry_run : bool
        仅打印参数，不实际处理。
    """
    print("\n" + "=" * 65)
    print("  步骤 3/3 — 精度压缩")
    print("=" * 65)

    print(f"  输入:       {temp_output}")
    print(f"  输出:       {final_output}")
    print(f"  压缩级别:   zlib level {complevel} + shuffle")
    print(f"  float64→32: 是 (坐标变量: {', '.join(sorted(keep_float64))} 除外)")

    if dry_run:
        print("\n  [DRY RUN] 跳过实际处理。")
        return

    # -- 打开中间文件 -----------------------------------------------------
    print("\n  [3.1] 打开中间文件...")
    t0 = time.time()

    ds = xr.open_dataset(temp_output)
    print(f"        数据: {dict(ds.sizes)}")
    size_in = os.path.getsize(temp_output)
    print(f"        输入大小: {human_size(size_in)}")

    # -- float64 → float32 ------------------------------------------------
    print("\n  [3.2] 类型转换 float64 → float32...")

    converted = 0
    for var in ds.data_vars:
        if ds[var].dtype == np.float64 and var not in keep_float64:
            ds[var] = ds[var].astype(np.float32)
            converted += 1
            print(f"        {var}: float64 → float32")

    if converted == 0:
        print("        (无需转换)")
    else:
        print(f"        共转换 {converted} 个变量")

    # -- 编码设置 ---------------------------------------------------------
    print("\n  [3.3] 设置压缩编码...")

    encoding = {}
    for var in ds.variables:
        if var in ds.data_vars:
            encoding[var] = {
                "dtype": "float32",
                "zlib": True,
                "complevel": complevel,
                "shuffle": True,
            }
        else:
            encoding[var] = {
                "zlib": True,
                "complevel": complevel,
                "shuffle": True,
            }

    # -- 写入最终文件 -----------------------------------------------------
    print("\n  [3.4] 写入压缩文件...")

    if os.path.exists(final_output):
        os.remove(final_output)

    ds.to_netcdf(
        final_output,
        format="NETCDF4",
        engine="netcdf4",
        encoding=encoding,
    )

    ds.close()
    print(f"        写入完成，耗时 {_elapsed(t0)}")

    # -- 检查输出 ---------------------------------------------------------
    print("\n  [3.5] 输出验证...")

    ds_out = xr.open_dataset(final_output)
    print(f"        {ds_out}")

    size_out = os.path.getsize(final_output)
    ratio = (1 - size_out / size_in) * 100 if size_in > 0 else 0
    print(f"        最终大小: {human_size(size_out)}  (压缩率 {ratio:.1f}%)")

    ds_out.close()


# ======================================================================
# 主流程
# ======================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scs-pipeline cmems-regrid",
        description="CMEMS 数据统一处理 — 插值 → 时间修复 → 压缩，一次完成",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  scs-pipeline cmems-regrid
  scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_2023.nc -o data/processed/x.nc
  scs-pipeline cmems-regrid --time 2023-01-01 2023-12-31
  scs-pipeline cmems-regrid --dry-run
  scs-pipeline cmems-regrid --resolution 0.1
        """,
    )

    parser.add_argument(
        "-i", "--input",
        default=None,
        help="输入 NetCDF 文件路径 (默认: <cmems.raw_dir>/<download.output_filename>)",
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="最终输出路径 (默认: <cmems.processed_dir>/SCS_cmems_no3_po4_si.nc)",
    )
    parser.add_argument(
        "--time", nargs=2, metavar=("START", "END"),
        default=None,
        help="时间范围 ISO 8601 (默认: config 中的 cmems.time_range)",
    )
    parser.add_argument(
        "--resolution", type=float, default=None,
        help=f"目标水平分辨率，度 (默认: config 中的 grid.resolution)",
    )
    parser.add_argument(
        "--complevel", type=int, default=COMPRESS_LEVEL,
        help=f"zlib 压缩级别 1–9 (默认: {COMPRESS_LEVEL})",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="仅打印参数，不执行任何处理",
    )
    parser.add_argument(
        "--keep-temp", action="store_true",
        help="保留中间文件 (默认删除)",
    )

    # 深度参数
    parser.add_argument(
        "--depth-min", type=float, default=None,
        help="目标深度最小值 m (默认: 标准层最小值)",
    )
    parser.add_argument(
        "--depth-max", type=float, default=None,
        help="目标深度最大值 m (默认: 标准层最大值)",
    )
    parser.add_argument(
        "--depth-step", type=float, default=None,
        help="目标深度步长 m (默认: 自动使用标准 14 层)",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    settings = get_settings()
    args = build_parser().parse_args(argv)

    # -- 默认值（全部来自 configs/default.yaml） ---------------------------
    if args.input is None:
        args.input = str(
            settings.path("cmems.raw_dir")
            / settings.get_in("cmems.download.output_filename",
                              "SCS_BGC_no3_po4_si_2023-2025.nc")
        )
    if args.output is None:
        args.output = str(settings.path("cmems.processed_dir") / "SCS_cmems_no3_po4_si.nc")
    if args.time is None:
        args.time = list(settings.get_in("cmems.time_range", ["2023-01-01", "2023-12-31"]))
    if args.resolution is None:
        args.resolution = float(settings.get_in("grid.resolution", GRID_RESOLUTION))
    if args.depth_min is None:
        args.depth_min = float(STANDARD_DEPTHS.min())
    if args.depth_max is None:
        args.depth_max = float(STANDARD_DEPTHS.max())

    # -- 解析路径 ---------------------------------------------------------
    input_path = args.input
    final_output = args.output
    out_dir = os.path.dirname(os.path.abspath(final_output))
    os.makedirs(out_dir, exist_ok=True)
    temp_output = os.path.join(out_dir, ".cmems_temp.nc")

    # -- 解析深度 ---------------------------------------------------------
    if args.depth_step is not None:
        target_depth = np.arange(
            args.depth_min,
            args.depth_max + args.depth_step / 2,
            args.depth_step,
            dtype=np.float32,
        )
        print(f"[自定义深度] {len(target_depth)} 层: "
              f"{target_depth[0]:.0f}–{target_depth[-1]:.0f} m "
              f"(步长 {args.depth_step} m)")
    else:
        # 使用标准 14 层，但适配 min/max
        mask = (STANDARD_DEPTHS >= args.depth_min) & (STANDARD_DEPTHS <= args.depth_max)
        target_depth = STANDARD_DEPTHS[mask].copy()
        if len(target_depth) == 0:
            print("[ERROR] 深度范围与标准层无交集。")
            return 1
        print(f"[标准深度] {len(target_depth)} 层: "
              f"{target_depth[0]:.0f}–{target_depth[-1]:.0f} m")

    # -- 检查输入文件 -----------------------------------------------------
    if not args.dry_run and not os.path.exists(input_path):
        print(f"\n[ERROR] 输入文件不存在: {input_path}")
        return 1

    # -- 打印总览 ---------------------------------------------------------
    print("\n" + "█" * 65)
    print("█  CMEMS 数据统一处理管道")
    print("█" + " " * 53 + "█")
    print(f"█  输入:        {input_path}")
    print(f"█  最终输出:    {final_output}")
    print(f"█  中间文件:    {temp_output}")
    print(f"█  时间范围:    {args.time[0]} → {args.time[1]}")
    print(f"█  目标分辨率:  {args.resolution}°")
    print(f"█  目标深度:    {len(target_depth)} 层 "
          f"({target_depth[0]:.0f}–{target_depth[-1]:.0f} m)")
    print(f"█  zlib 级别:   {args.complevel}")
    if args.dry_run:
        print("█  *** DRY RUN 模式 — 不执行任何处理 ***")
    print("█" * 65)

    t_total = time.time()

    try:
        # ---- 步骤 1: 时空插值 -------------------------------------------
        ntime, nlat, nlon = step1_interpolate(
            input_path=input_path,
            temp_output=temp_output,
            time_start=args.time[0],
            time_end=args.time[1],
            target_depth=target_depth,
            resolution=args.resolution,
            dry_run=args.dry_run,
        )

        # ---- 步骤 2: 时间坐标修复 ---------------------------------------
        step2_repair_time(
            temp_output=temp_output,
            ntime=ntime,
            dry_run=args.dry_run,
        )

        # ---- 步骤 3: 精度压缩 -------------------------------------------
        step3_compress(
            temp_output=temp_output,
            final_output=final_output,
            complevel=args.complevel,
            dry_run=args.dry_run,
        )

    finally:
        # -- 清理中间文件 -------------------------------------------------
        if not args.dry_run and not args.keep_temp and os.path.exists(temp_output):
            os.remove(temp_output)
            print(f"\n  已删除中间文件: {temp_output}")

    # -- 完成 -------------------------------------------------------------
    print("\n" + "=" * 65)
    print(f"  全部完成! 总耗时 {_elapsed(t_total)}")
    print(f"  输出文件: {final_output}")
    if not args.dry_run and os.path.exists(final_output):
        print(f"  文件大小: {human_size(os.path.getsize(final_output))}")
    print("=" * 65 + "\n")
    return 0


if __name__ == "__main__":
    main()
