"""Command line entry point.

    python -m scs_pipeline <command> [options]
    scs-pipeline <command> [options]

The global ``--config`` flag must come before the command::

    scs-pipeline --config configs/local.yaml cmems-regrid --dry-run

Each command owns its own argument parser and is imported lazily, so a command
only pays for the heavy dependencies it actually needs.
"""

from __future__ import annotations

import argparse
import importlib
import sys

from . import __version__
from .settings import ConfigError, load_from_cli

#: command -> (one-line description, module implementing ``main()``)
COMMANDS: dict[str, tuple[str, str]] = {
    "download": ("下载 CMEMS 子集", "scs_pipeline.cmems.download"),
    "cmems-regrid": ("CMEMS 插值到 0.05° × 14 层 → 时间修复 → 压缩", "scs_pipeline.cmems.regrid"),
    "cmems-bottom": ("提取 CMEMS 底层 (逐格点最深有效层)", "scs_pipeline.cmems.bottom"),
    "roms-depth": ("ROMS sigma 坐标 → 固定深度层", "scs_pipeline.roms.depth"),
    "preview": ("查看 NetCDF 信息并绘制预览图", "scs_pipeline.viz.preview"),
    "inspect": ("打印输入文件结构", "scs_pipeline.tools"),
    "probe": ("探查 CMEMS 数据集变量", "scs_pipeline.tools"),
}

#: commands implemented by a differently named function in their module
_ENTRY_NAMES = {"inspect": "inspect_main", "probe": "probe_main"}


def _build_parser() -> argparse.ArgumentParser:
    width = max(len(name) for name in COMMANDS)
    listing = "\n".join(
        f"  {name:<{width}}  {desc}" for name, (desc, _) in COMMANDS.items()
    )
    parser = argparse.ArgumentParser(
        prog="scs-pipeline",
        description="South China Sea oceanographic data pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"commands:\n{listing}\n\n"
               f"run 'scs-pipeline <command> --help' for command-specific options",
    )
    parser.add_argument("--config", metavar="PATH",
                        help="配置文件 (默认: configs/default.yaml)")
    parser.add_argument("--version", action="version",
                        version=f"scs-pipeline {__version__}")
    parser.add_argument("command", nargs="?", metavar="command",
                        help=", ".join(COMMANDS))
    parser.add_argument("args", nargs=argparse.REMAINDER,
                        help=argparse.SUPPRESS)
    return parser


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 2

    if args.command not in COMMANDS:
        print(f"unknown command: {args.command}\n", file=sys.stderr)
        parser.print_help(sys.stderr)
        return 2

    try:
        load_from_cli(args.config)
    except ConfigError as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 2

    _, module_path = COMMANDS[args.command]
    module = importlib.import_module(module_path)
    entry = getattr(module, _ENTRY_NAMES.get(args.command, "main"))

    result = entry(args.args)
    return 0 if result is None else int(result)


def run() -> None:  # pragma: no cover - console_scripts shim
    raise SystemExit(main())
