#!/usr/bin/env python3
"""用 Python 直接跑这条管线（命令行之外的第二入口）。

命令行等价物：
    scs-pipeline roms-depth
    scs-pipeline cmems-regrid

这个文件的价值在于：参数和流程都写在一个可编辑的 .py 里，方便嵌进批处理、
在调试器里单步、或者按自己的需要改顺序。下面每个 ``run_*`` 函数都可以单独 import 使用。

用法::

    python scripts/run_pipeline.py                                  # 用默认配置跑 ROMS + CMEMS
    python scripts/run_pipeline.py --stages roms                    # 只跑 ROMS
    python scripts/run_pipeline.py --stages cmems --config configs/2021-02.yaml
    python scripts/run_pipeline.py --stages roms --dry-run          # 空跑，不动数据
    python scripts/run_pipeline.py --stages check                   # 只跑产物检查

作为库使用::

    import sys; sys.path.insert(0, "scripts")
    from run_pipeline import run_roms, run_cmems
    from scs_pipeline.settings import load_settings

    settings = load_settings("configs/2021-02.yaml")
    run_roms(settings, start_date="20210201", end_date="20210201")
    run_cmems(settings)
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from scs_pipeline.cmems.regrid import export_legacy_bottom, interpolate_cmems  # noqa: E402
from scs_pipeline.roms.depth import (  # noqa: E402
    process_directory,
    regrid_spec_from_settings,
)
from scs_pipeline.settings import get_settings, load_settings, set_settings  # noqa: E402

STAGES = ("roms", "cmems", "legacy-bottom", "check")


# ----------------------------------------------------------------------
# 各阶段
# ----------------------------------------------------------------------

def run_roms(settings, *, input_dir=None, output_dir=None, start_date=None,
             end_date=None, overwrite=False, dry_run=False):
    """ROMS: sigma 坐标 → 15 层固定深度。"""
    print("\n" + "=" * 66)
    print("  [ROMS] sigma → 固定深度层")
    print("=" * 66)
    return process_directory(
        input_dir=str(input_dir or settings.path("roms.raw_dir")),
        output_dir=str(output_dir or settings.path("roms.out_dir")),
        pattern=settings.get_in("roms.pattern", "roms_avg_*Z12.nc"),
        start_date=start_date,
        end_date=end_date,
        overwrite=overwrite,
        dry_run=dry_run,
        regrid=regrid_spec_from_settings(settings),
    )


def run_cmems(settings, *, input_path=None, output_path=None, time_range=None,
              dry_run=False):
    """CMEMS: 原始文件 → 14 标准层 + 底层。"""
    print("\n" + "=" * 66)
    print("  [CMEMS] 分层到 14 个标准深度 + 底层")
    print("=" * 66)

    input_path = Path(input_path) if input_path else (
        settings.path("cmems.raw_dir")
        / settings.get_in("cmems.download.output_filename",
                          "SCS_BGC_no3_po4_si_2023-2025.nc")
    )
    output_path = Path(output_path) if output_path else (
        settings.path("cmems.processed_dir") / "SCS_cmems_no3_po4_si.nc"
    )
    if not output_path.is_absolute():
        output_path = settings.resolve(output_path)
    time_range = time_range or settings.get_in("cmems.time_range",
                                               ["2023-01-01", "2023-12-31"])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not dry_run and output_path.exists():
        output_path.unlink()

    ntime, nlat, nlon = interpolate_cmems(
        input_path=str(input_path),
        output_path=str(output_path),
        time_start=time_range[0],
        time_end=time_range[1],
        resolution=float(settings.get_in("grid.resolution", 0.05)),
        dry_run=dry_run,
    )
    return {"output": str(output_path), "ntime": ntime,
            "shape": (nlat, nlon)}


def run_cmems_all(settings, *, time_range=None, dry_run=False):
    """把 ``cmems.datasets`` 里列出的每个原始文件都处理一遍。

    产物名由输入名推导：``SCS_BGC_xxx.nc`` → ``SCS_cmems_xxx.nc``。
    """
    raw_dir = settings.path("cmems.raw_dir")
    processed_dir = settings.path("cmems.processed_dir")
    datasets = settings.get_in("cmems.datasets") or {}

    results = []
    for name in datasets:
        src = raw_dir / name
        if not src.is_file():
            print(f"  [WARN] 跳过不存在的输入: {src}")
            continue
        out_name = ("SCS_cmems_" + name[len("SCS_BGC_"):]
                    if name.startswith("SCS_BGC_") else f"SCS_cmems_{name}")
        results.append(run_cmems(
            settings,
            input_path=src,
            output_path=processed_dir / out_name,
            time_range=time_range,
            dry_run=dry_run,
        ))
    if not results:
        print("  [ERROR] cmems.datasets 里没有找到任何可用输入")
    return results


def run_legacy_bottom(product, output=None):
    """从 15 层产物导出旧格式 2D 底层文件。"""
    product = Path(product)
    output = Path(output) if output else product.with_name(product.stem + "_bottom.nc")
    export_legacy_bottom(str(product), str(output))
    return {"output": str(output)}


def run_checks(product, raw=None):
    """调用两个检查脚本，返回各自的退出码。"""
    product = Path(product)
    script = ROOT / "scripts" / ("check_roms_product.py"
                                 if "roms" in product.name else "check_cmems_product.py")
    cmd = [sys.executable, str(script), str(product)]
    if raw is not None:
        cmd += ["--raw", str(raw)]
    print("\n" + "=" * 66)
    print(f"  [CHECK] {' '.join(cmd)}")
    print("=" * 66)
    return {"returncode": subprocess.call(cmd)}


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="用 Python 跑 SCS 管线（命令行之外的第二入口）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="stages: " + ", ".join(STAGES),
    )
    parser.add_argument("--config", default=None,
                        help="配置文件（默认 configs/default.yaml，可只写差异）")
    parser.add_argument("--stages", default="roms,cmems",
                        help="要跑的阶段，逗号分隔（默认 roms,cmems；all = 全部）")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不动数据")
    parser.add_argument("--overwrite", action="store_true",
                        help="ROMS 阶段覆盖已有产物")
    parser.add_argument("--start-date", default=None, help="ROMS 起始 YYYYMMDD")
    parser.add_argument("--end-date", default=None, help="ROMS 结束 YYYYMMDD")
    parser.add_argument("--cmems-input", default=None, help="CMEMS 原始文件")
    parser.add_argument("--cmems-output", default=None, help="CMEMS 产物路径")
    parser.add_argument("--cmems-all", action="store_true",
                        help="处理 cmems.datasets 里列出的全部原始文件")
    parser.add_argument("--cmems-time", nargs=2, default=None, metavar=("START", "END"),
                        help="CMEMS 时间范围")
    parser.add_argument("--checks", nargs="*", default=None,
                        help="check 阶段要检查的产物路径（可多个）")
    return parser


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)

    if args.config:
        set_settings(load_settings(args.config))
    settings = get_settings()

    stages = list(STAGES) if args.stages.strip() == "all" else [
        s.strip() for s in args.stages.split(",") if s.strip()]
    unknown = [s for s in stages if s not in STAGES]
    if unknown:
        print(f"[ERROR] 未知阶段: {unknown}，可选 {STAGES}")
        return 2

    failed = 0
    cmems_output = args.cmems_output

    if "roms" in stages:
        stats = run_roms(settings, start_date=args.start_date,
                         end_date=args.end_date, overwrite=args.overwrite,
                         dry_run=args.dry_run)
        failed += stats["failed"]

    if "cmems" in stages:
        if args.cmems_all:
            results = run_cmems_all(settings, time_range=args.cmems_time,
                                    dry_run=args.dry_run)
            cmems_output = results[-1]["output"] if results else None
        else:
            result = run_cmems(settings, input_path=args.cmems_input,
                               output_path=args.cmems_output,
                               time_range=args.cmems_time, dry_run=args.dry_run)
            cmems_output = result["output"]

    if "legacy-bottom" in stages:
        if not cmems_output:
            cmems_output = str(settings.path("cmems.processed_dir")
                               / "SCS_cmems_no3_po4_si.nc")
        run_legacy_bottom(cmems_output)

    if "check" in stages and not args.dry_run:
        targets = args.checks or [cmems_output] if cmems_output else args.checks
        for target in targets or []:
            failed += run_checks(target)["returncode"]

    print("\n" + "=" * 66)
    print(f"  完成（失败项 {failed}）")
    print("=" * 66)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
