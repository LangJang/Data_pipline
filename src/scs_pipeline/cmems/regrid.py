#!/usr/bin/env python3
"""
CMEMS 数据统一处理
====================
把 CMEMS 原始 NetCDF 重采样成与 ROMS 产物同构的 15 层产品：

    depth = [0, 20, 40, …, 400, -99999]     # 14 个标准层 + 1 个底层
    {var}(time, depth, latitude, longitude) # 每个变量 15 层
    bottom_depth(latitude, longitude)       # 每格点最深有效层的实际深度

与旧版的区别（旧版见 git 历史 `pre-refactor`）：

* 底层（每个格点最深有效层）在同一次遍历里产出，不再需要单独的 `cmems-bottom`；
* 0 m 只用最浅两层线性外推，海底以下绝不外推（旧版是全局 `fill_value="extrapolate"`）；
* 时间坐标从一开始就按 CF `days since 1970-01-01` 写对，不再有"时间修复"步骤；
* 直接带 zlib 压缩写盘，不再先写中间文件再压缩。

用法:
    scs-pipeline cmems-regrid
    scs-pipeline cmems-regrid --dry-run
    scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc \
        -o data/processed/SCS_cmems_no3_po4_si_2021-02.nc --time 2021-02-01 2021-02-28
    scs-pipeline cmems-regrid --legacy-bottom data/processed/SCS_bottom_2021-02.nc
"""

from __future__ import annotations

import argparse
import os
import time
from typing import List, Optional

import netCDF4
import numpy as np
import xarray as xr

from ..constants import (
    BOTTOM_FLAG,
    COMPRESS_LEVEL,
    GRID_RESOLUTION,
    STANDARD_DEPTHS,
)
from ..settings import get_settings
from ..util import elapsed as _elapsed
from ..util import human_size
from .layers import vertical_layers

#: 输出时间坐标的单位（CF 约定，xarray 读取时会自动解码为 datetime64）
OUTPUT_TIME_UNITS = "days since 1970-01-01 00:00:00"
_EPOCH = np.datetime64("1970-01-01T00:00:00")

# ======================================================================
# 工具函数
# ======================================================================

def find_coord(ds: xr.Dataset, candidates: List[str]) -> str:
    """从候选名称列表中自动识别数据集中的坐标变量名。"""
    for name in candidates:
        if name in ds.coords:
            return name
    raise ValueError(f"找不到坐标变量，候选: {candidates}")


def _to_output_days(timestamps) -> np.ndarray:
    """datetime64 → 距 1970-01-01 的天数（float64）。"""
    values = np.asarray(timestamps, dtype="datetime64[s]")
    return (values - _EPOCH.astype("datetime64[s]")) / np.timedelta64(86400, "s")


def _pick_variables(ds: xr.Dataset, depth_name: str, lat_name: str,
                    lon_name: str) -> List[str]:
    """挑出所有 (time, depth, latitude, longitude) 四维数据变量。"""
    wanted = {"time", depth_name, lat_name, lon_name}
    picked = []
    for name, var in ds.data_vars.items():
        if set(var.dims) == wanted:
            picked.append(name)
    return picked


# ======================================================================
# 主处理
# ======================================================================

def interpolate_cmems(
    input_path: str,
    output_path: str,
    time_start: str,
    time_end: str,
    targets: np.ndarray = STANDARD_DEPTHS,
    resolution: float = GRID_RESOLUTION,
    complevel: int = COMPRESS_LEVEL,
    dry_run: bool = False,
):
    """把 CMEMS 原始文件处理成 15 层产品，返回 (ntime, nlat, nlon)。"""
    print("\n" + "=" * 65)
    print("  CMEMS 分层处理（14 个标准层 + 底层）")
    print("=" * 65)
    print(f"  输入文件:     {input_path}")
    print(f"  输出文件:     {output_path}")
    print(f"  时间范围:     {time_start} → {time_end}")
    print(f"  目标分辨率:   {resolution}°")
    print(f"  固定深度层:   {len(targets)} 层 "
          f"({targets[0]:.0f}–{targets[-1]:.0f} m) + 底层")

    if dry_run:
        print("\n  [DRY RUN] 跳过实际处理。")
        return 0, 0, 0

    ds = xr.open_dataset(input_path)
    ds = ds.sel(time=slice(time_start, time_end))

    lon_name = find_coord(ds, ["longitude", "lon"])
    lat_name = find_coord(ds, ["latitude", "lat"])
    depth_name = find_coord(ds, ["depth", "z"])

    ds = ds.sortby(depth_name)
    depth_src = np.asarray(ds[depth_name].values, dtype=np.float64)
    lat_src = np.asarray(ds[lat_name].values, dtype=np.float64)
    lon_src = np.asarray(ds[lon_name].values, dtype=np.float64)

    variables = _pick_variables(ds, depth_name, lat_name, lon_name)
    if not variables:
        raise ValueError(
            f"{input_path} 里没有 (time, {depth_name}, {lat_name}, {lon_name}) 的四维变量"
        )

    ntime = ds.sizes.get("time", 1)
    print(f"\n  原始维度:     {dict(ds.sizes)}")
    print(f"  变量:         {', '.join(variables)}")
    print(f"  原始深度层:   {len(depth_src)} 层 "
          f"({depth_src[0]:.2f}–{depth_src[-1]:.1f} m)")

    # 目标水平网格：保留末端多出的一列，用线性外推填（D7 决定）
    lon_new = np.arange(lon_src.min(), lon_src.max() + resolution, resolution)
    lat_new = np.arange(lat_src.min(), lat_src.max() + resolution, resolution)
    print(f"  目标网格:     {len(lat_new)} lat × {len(lon_new)} lon")

    depth_out = np.concatenate([targets, [BOTTOM_FLAG]]).astype(np.float32)
    t0 = time.time()
    bottom_ref = None

    for i in range(ntime):
        step_start = time.time()
        arrays = {}
        bdepth = None

        for name in variables:
            cube = np.asarray(
                ds[name].isel(time=i).transpose(depth_name, lat_name, lon_name).values,
                dtype=np.float32,
            )
            layers, column_bottom = vertical_layers(cube, depth_src, targets)

            da = xr.DataArray(
                layers,
                dims=("depth", "latitude", "longitude"),
                coords={"depth": depth_out, "latitude": lat_src, "longitude": lon_src},
            )
            regridded = da.interp(
                latitude=lat_new, longitude=lon_new,
                kwargs={"fill_value": "extrapolate"},   # 仅水平方向外推（D7）
            )
            arrays[name] = regridded.astype(np.float32).values

            if bdepth is None:
                bdepth = xr.DataArray(
                    column_bottom,
                    dims=("latitude", "longitude"),
                    coords={"latitude": lat_src, "longitude": lon_src},
                ).interp(
                    latitude=lat_new, longitude=lon_new,
                    kwargs={"fill_value": "extrapolate"},
                ).astype(np.float32).values

        days = float(_to_output_days(ds.time.isel(time=i).values))
        ds_step = xr.Dataset(
            {name: (("time", "depth", "latitude", "longitude"), arr[None])
             for name, arr in arrays.items()},
            coords={
                "time": ("time", [days], {"units": OUTPUT_TIME_UNITS,
                                          "calendar": "standard", "axis": "T"}),
                "depth": ("depth", depth_out),
                "latitude": ("latitude", lat_new),
                "longitude": ("longitude", lon_new),
            },
        )

        if i == 0:
            bottom_ref = bdepth
            ds_step["bottom_depth"] = (
                ("latitude", "longitude"), bdepth,
                {"units": "m",
                 "long_name": "sea floor depth of the deepest valid model level",
                 "comment": "time-invariant: the CMEMS land/sea mask is static"},
            )
            encoding = {name: {"zlib": True, "complevel": complevel,
                               "shuffle": True, "dtype": "float32"}
                        for name in variables}
            encoding["bottom_depth"] = {"zlib": True, "complevel": complevel,
                                        "shuffle": True, "dtype": "float32"}
            encoding["time"] = {"dtype": "float64"}
            ds_step.attrs = {
                "title": "CMEMS depth-level product (14 standard levels + bottom)",
                "source_file": os.path.basename(input_path),
                "depth_levels": "0,20,40,60,80,100,120,140,160,200,250,300,350,400,-99999(bottom)",
                "depth_interpolation": "linear; no extrapolation below the deepest valid level",
                "surface": "0 m extrapolated from the two shallowest levels",
                "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            ds_step.to_netcdf(output_path, format="NETCDF4", engine="netcdf4",
                              unlimited_dims=["time"], encoding=encoding)
        else:
            with netCDF4.Dataset(output_path, "a") as handle:
                idx = len(handle.dimensions["time"])
                handle.variables["time"][idx] = days
                for name, arr in arrays.items():
                    handle.variables[name][idx, :, :, :] = arr
                if bottom_ref is not None and not np.allclose(
                        bdepth, bottom_ref, equal_nan=True, atol=1e-3):
                    print("        [WARN] 底层深度与本文件第一步不一致（掩码可能随时间变化）")

        print(f"        时间步 {i + 1:4d}/{ntime}  耗时 {_elapsed(step_start)}")

    ds.close()
    print(f"\n  处理完成，总耗时 {_elapsed(t0)}")
    if os.path.exists(output_path):
        print(f"  输出大小: {human_size(os.path.getsize(output_path))}")
    return ntime, len(lat_new), len(lon_new)


# ======================================================================
# 兼容：从 15 层产物导出旧的 2D 底层文件
# ======================================================================

def export_legacy_bottom(product_path: str, bottom_path: str,
                         complevel: int = COMPRESS_LEVEL) -> str:
    """把 15 层产物的最后一层抽成旧格式的 2D 文件（`{var}_bottom`）。"""
    src = netCDF4.Dataset(product_path)
    try:
        depth = np.asarray(src.variables["depth"][:])
        bottom_index = int(np.argmin(depth))          # -99999 一定是最小值
        names = [n for n in src.variables
                 if src.variables[n].dimensions
                 == ("time", "depth", "latitude", "longitude")]

        dst = netCDF4.Dataset(bottom_path, "w", format="NETCDF4")
        try:
            for dim in ("time", "latitude", "longitude"):
                src_dim = src.dimensions[dim]
                dst.createDimension(dim, None if dim == "time" else len(src_dim))
            dst.setncattr("title", "CMEMS bottom layer (legacy 2D format)")
            dst.setncattr("source_file", os.path.basename(product_path))
            dst.setncattr("note", "extracted from the 15-level product, depth index "
                                   f"{bottom_index}")

            for coord in ("time", "latitude", "longitude"):
                sv = src.variables[coord]
                dv = dst.createVariable(coord, sv.datatype, sv.dimensions)
                for attr in sv.ncattrs():
                    if attr != "_FillValue":
                        dv.setncattr(attr, sv.getncattr(attr))
                dv[:] = sv[:]

            bd = src.variables.get("bottom_depth")
            if bd is not None:
                out = dst.createVariable("bottom_depth", "f4", bd.dimensions,
                                         zlib=True, complevel=complevel)
                out.setncattr("units", "m")
                out[:] = bd[:]

            for name in names:
                data = src.variables[name][:, bottom_index, :, :]
                out = dst.createVariable(f"{name}_bottom", "f4",
                                         ("time", "latitude", "longitude"),
                                         zlib=True, complevel=complevel,
                                         fill_value=np.nan)
                out.setncattr("long_name", f"bottom value of {name}")
                out[:] = data
        finally:
            dst.close()
    finally:
        src.close()

    print(f"  已导出旧格式底层文件: {bottom_path}")
    return bottom_path


# ======================================================================
# CLI
# ======================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scs-pipeline cmems-regrid",
        description="CMEMS 分层处理 — 14 个标准深度 + 底层，一次完成",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  scs-pipeline cmems-regrid
  scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_2021-02.nc -o data/processed/x.nc
  scs-pipeline cmems-regrid --time 2021-02-01 2021-02-28
  scs-pipeline cmems-regrid --dry-run
  scs-pipeline cmems-regrid --legacy-bottom data/processed/SCS_bottom_2021-02.nc
        """,
    )
    parser.add_argument("-i", "--input", default=None,
                        help="输入 NetCDF (默认: <cmems.raw_dir>/<download.output_filename>)")
    parser.add_argument("-o", "--output", default=None,
                        help="输出路径 (默认: <cmems.processed_dir>/SCS_cmems_no3_po4_si.nc)")
    parser.add_argument("--time", nargs=2, metavar=("START", "END"), default=None,
                        help="时间范围 ISO 8601 (默认: config 中的 cmems.time_range)")
    parser.add_argument("--resolution", type=float, default=None,
                        help="目标水平分辨率，度 (默认: config 中的 grid.resolution)")
    parser.add_argument("--complevel", type=int, default=COMPRESS_LEVEL,
                        help=f"zlib 压缩级别 1–9 (默认: {COMPRESS_LEVEL})")
    parser.add_argument("--depth-min", type=float, default=None,
                        help="标准深度最小值 m (默认: 全部)")
    parser.add_argument("--depth-max", type=float, default=None,
                        help="标准深度最大值 m (默认: 全部)")
    parser.add_argument("--legacy-bottom", default=None, metavar="PATH",
                        help="额外导出旧格式的 2D 底层文件")
    parser.add_argument("--dry-run", action="store_true", help="仅打印参数")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    settings = get_settings()
    args = build_parser().parse_args(argv)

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

    depth_min = float(STANDARD_DEPTHS.min()) if args.depth_min is None else args.depth_min
    depth_max = float(STANDARD_DEPTHS.max()) if args.depth_max is None else args.depth_max
    mask = (STANDARD_DEPTHS >= depth_min) & (STANDARD_DEPTHS <= depth_max)
    targets = STANDARD_DEPTHS[mask]
    if targets.size == 0:
        print("[ERROR] 深度范围与标准层无交集。")
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)

    if not args.dry_run and not os.path.exists(args.input):
        print(f"[ERROR] 输入文件不存在: {args.input}")
        return 1

    print("\n" + "█" * 65)
    print("█  CMEMS 分层处理")
    print("█" + " " * 53 + "█")
    print(f"█  输入:        {args.input}")
    print(f"█  输出:        {args.output}")
    print(f"█  时间范围:    {args.time[0]} → {args.time[1]}")
    print(f"█  目标分辨率:  {args.resolution}°")
    print(f"█  深度层:      {targets.size} 个标准层 + 底层 = {targets.size + 1} 层")
    print(f"█  zlib 级别:   {args.complevel}")
    if args.dry_run:
        print("█  *** DRY RUN 模式 — 不执行任何处理 ***")
    print("█" * 65)

    if not args.dry_run and os.path.exists(args.output):
        os.remove(args.output)

    interpolate_cmems(
        input_path=args.input,
        output_path=args.output,
        time_start=args.time[0],
        time_end=args.time[1],
        targets=targets,
        resolution=args.resolution,
        complevel=args.complevel,
        dry_run=args.dry_run,
    )

    if args.legacy_bottom and not args.dry_run:
        export_legacy_bottom(args.output, args.legacy_bottom, complevel=args.complevel)

    print("\n" + "=" * 65)
    print(f"  完成: {args.output}")
    print("=" * 65 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
