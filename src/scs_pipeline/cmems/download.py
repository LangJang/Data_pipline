#!/usr/bin/env python3
"""
CMEMS 数据下载
==============
从 Copernicus Marine 下载指定数据集的空间/时间子集。

所有参数默认取自 ``configs/default.yaml`` 的 ``cmems.download`` 段，
命令行参数可临时覆盖。输出落到 ``cmems.raw_dir``。

用法:
    scs-pipeline download                 # 按配置下载
    scs-pipeline download --dry           # 仅预览参数，不下载
    scs-pipeline download --time 2023-01-01 2023-03-31

认证: 环境变量 CM_USERNAME / CM_PASSWORD，或事先执行 copernicusmarine login。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ..settings import get_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scs-pipeline download",
        description="从 Copernicus Marine 下载数据集子集",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  scs-pipeline download
  scs-pipeline download --dry
  scs-pipeline download --time 2023-01-01 2023-12-31
  scs-pipeline download --dataset-id cmems_mod_glo_bgc_my_0.25deg_P1D-m
        """,
    )
    parser.add_argument("--dataset-id", default=None, help="CMEMS 数据集 ID")
    parser.add_argument("--variables", nargs="+", default=None, help="变量名列表")
    parser.add_argument(
        "--time", nargs=2, metavar=("START", "END"), default=None,
        help="时间范围 ISO 8601",
    )
    parser.add_argument(
        "--lon", nargs=2, type=float, metavar=("MIN", "MAX"), default=None,
        help="经度范围",
    )
    parser.add_argument(
        "--lat", nargs=2, type=float, metavar=("MIN", "MAX"), default=None,
        help="纬度范围",
    )
    parser.add_argument(
        "-o", "--output", default=None,
        help="输出文件路径 (默认: <cmems.raw_dir>/<download.output_filename>)",
    )
    parser.add_argument("--dry", action="store_true", help="仅预览，不下载")
    return parser


def main(argv=None) -> int:
    settings = get_settings()
    args = build_parser().parse_args(argv)

    cfg = settings.section("cmems").get("download", {}) or {}

    dataset_id = args.dataset_id or cfg.get("dataset_id")
    variables = args.variables or cfg.get("variables") or []
    time_start, time_end = (
        args.time if args.time
        else [cfg.get("time_start"), cfg.get("time_end")]
    )
    lon_min, lon_max = args.lon if args.lon else [cfg.get("lon_min"), cfg.get("lon_max")]
    lat_min, lat_max = args.lat if args.lat else [cfg.get("lat_min"), cfg.get("lat_max")]
    depth_min, depth_max = cfg.get("depth_min"), cfg.get("depth_max")

    if not dataset_id or not variables:
        print("[ERROR] 未配置 dataset_id 或 variables（见 configs/default.yaml）。")
        return 1

    if args.output:
        output = Path(args.output)
        if not output.is_absolute():
            output = settings.resolve(output)
    else:
        filename = cfg.get("output_filename") or f"{dataset_id.replace('/', '_')}.nc"
        output = settings.path("cmems.raw_dir") / filename

    print("=" * 55)
    print("  Copernicus Marine 数据下载")
    print("=" * 55)
    print(f"  数据集: {dataset_id}")
    print(f"  变量:   {', '.join(variables)}")
    print(f"  时间:   {time_start} → {time_end}")
    print(f"  经度:   {lon_min} ~ {lon_max}")
    print(f"  纬度:   {lat_min} ~ {lat_max}")
    print(f"  深度:   {depth_min} ~ {depth_max}" if depth_min is not None else "  深度:   全部")
    print(f"  输出:   {output}")
    print("=" * 55)

    if args.dry:
        print("[DRY RUN] 跳过下载。")
        return 0

    try:
        import copernicusmarine as cm
    except ImportError:
        print("[ERROR] 缺少 copernicusmarine，请先 pip install 'scs-pipeline[download]'。")
        return 1

    output.parent.mkdir(parents=True, exist_ok=True)

    kwargs = {
        "dataset_id": dataset_id,
        "variables": variables,
        "start_datetime": time_start,
        "end_datetime": time_end,
        "minimum_longitude": lon_min,
        "maximum_longitude": lon_max,
        "minimum_latitude": lat_min,
        "maximum_latitude": lat_max,
        "output_filename": str(output),
    }
    if depth_min is not None:
        kwargs["minimum_depth"] = depth_min
    if depth_max is not None:
        kwargs["maximum_depth"] = depth_max

    # 登录：只有显式给了环境变量才调用 login()，否则沿用 copernicusmarine
    # 自己的凭据文件（~/.copernicusmarine），避免在非交互环境下弹输入框。
    user = os.environ.get("CM_USERNAME")
    pwd = os.environ.get("CM_PASSWORD")
    if user and pwd:
        cm.login(username=user, password=pwd)
    elif not (Path.home() / ".copernicusmarine").is_dir():
        print("[ERROR] 未找到凭据：请先执行一次")
        print(r"        D:\python\conda\envs\scs\Scripts\copernicusmarine.exe login")
        print("        或设置环境变量 CM_USERNAME / CM_PASSWORD。")
        return 1

    print("\n开始下载...")
    cm.subset(**kwargs)

    size_mb = output.stat().st_size / (1024 * 1024)
    print(f"\n✓ 下载完成: {output} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
