#!/usr/bin/env python3
"""
CMEMS 底层导出（兼容旧格式）
==============================
底层现在是 15 层产物的最后一层，不再需要单独处理原始文件。
本命令只做一件事：从已有的 15 层产品里把底层抽成旧格式的 2D 文件
（`{var}_bottom` + `bottom_depth`），供还在读旧格式的 notebook 过渡使用。

生成这类文件更直接的方式是在处理时加开关：

    scs-pipeline cmems-regrid --legacy-bottom data/processed/SCS_bottom_2021-02.nc

用法:
    scs-pipeline cmems-bottom data/processed/SCS_cmems_no3_po4_si_2021-02.nc \
        -o data/processed/SCS_bottom_2021-02.nc
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from ..constants import COMPRESS_LEVEL
from .regrid import export_legacy_bottom


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scs-pipeline cmems-bottom",
        description="从 15 层 CMEMS 产物导出旧格式的 2D 底层文件",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  scs-pipeline cmems-bottom data/processed/SCS_cmems_no3_po4_si_2021-02.nc
  scs-pipeline cmems-bottom <产品> -o data/processed/SCS_bottom_2021-02.nc
        """,
    )
    parser.add_argument("product", help="15 层 CMEMS 产物路径")
    parser.add_argument("-o", "--output", default=None,
                        help="输出路径 (默认: 与产物同目录的 <名字>_bottom.nc)")
    parser.add_argument("--complevel", type=int, default=COMPRESS_LEVEL,
                        help=f"zlib 压缩级别 1–9 (默认: {COMPRESS_LEVEL})")
    parser.add_argument("--dry-run", action="store_true", help="仅打印参数")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if not os.path.isfile(args.product):
        print(f"[ERROR] 产物不存在: {args.product}")
        return 1

    output = args.output
    if output is None:
        stem, _ = os.path.splitext(args.product)
        output = f"{stem}_bottom.nc"

    print(f"  产物:   {args.product}")
    print(f"  输出:   {output}")
    if args.dry_run:
        print("  [DRY RUN] 跳过实际处理。")
        return 0

    export_legacy_bottom(args.product, output, complevel=args.complevel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
