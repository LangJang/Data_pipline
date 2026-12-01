"""Ad-hoc inspection helpers that used to be ``check_input.py`` / ``find.py``."""

from __future__ import annotations

import argparse
import glob
import sys
from pathlib import Path

import xarray as xr

from .settings import get_settings


def _dump(path: Path) -> None:
    print("=" * 60)
    print(f"FILE: {path}")
    print("=" * 60)
    with xr.open_dataset(path) as ds:
        print(ds)
        print("\nVariables:")
        print(list(ds.variables))
    print()


def _default_files(settings) -> list[Path]:
    """Pick the first ROMS file and the first configured CMEMS file."""
    files: list[Path] = []

    roms_dir = settings.path("roms.raw_dir")
    pattern = settings.get_in("roms.pattern", "roms_avg_*Z12.nc")
    roms_hits = sorted(glob.glob(str(roms_dir / pattern)))
    if roms_hits:
        files.append(Path(roms_hits[0]))

    cmems_dir = settings.path("cmems.raw_dir")
    for name in (settings.get_in("cmems.datasets") or {}):
        candidate = cmems_dir / name
        if candidate.exists():
            files.append(candidate)
            break

    return files


def inspect_main(argv=None) -> int:
    """Print the structure of ROMS and/or CMEMS NetCDF files side by side."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="scs-pipeline inspect",
        description="打印 NetCDF 文件结构（默认取配置中的 ROMS / CMEMS 输入）",
        epilog="示例: scs-pipeline inspect data/raw/cmems/SCS_BGC_2023.nc",
    )
    parser.add_argument("files", nargs="*", help="NetCDF 文件路径 (不填则用配置默认值)")
    args = parser.parse_args(argv)

    files = [Path(f) for f in args.files] or _default_files(settings)
    if not files:
        print("[ERROR] 没有可检查的文件。传入路径，或先配置 data/raw/。")
        return 1

    missing = 0
    for path in files:
        if not path.is_absolute():
            path = settings.resolve(path)
        if not path.is_file():
            print(f"[WARN] 文件不存在: {path}")
            missing += 1
            continue
        _dump(path)

    return 1 if missing else 0


def probe_main(argv=None) -> int:
    """Open a CMEMS dataset through the Copernicus Marine API and print it."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="scs-pipeline probe",
        description="通过 Copernicus Marine API 探查数据集变量",
    )
    parser.add_argument(
        "--dataset-id", default=None,
        help="CMEMS 数据集 ID (默认: config 中的 cmems.download.dataset_id)",
    )
    args = parser.parse_args(argv)

    dataset_id = args.dataset_id or settings.get_in("cmems.download.dataset_id")
    if not dataset_id:
        print("[ERROR] 未指定 --dataset-id，配置里也没有。")
        return 1

    try:
        import copernicusmarine
    except ImportError:
        print("[ERROR] 缺少 copernicusmarine，请先 pip install 'scs-pipeline[download]'。")
        return 1

    ds = copernicusmarine.open_dataset(dataset_id=dataset_id)
    print(f"dataset_id: {dataset_id}")
    print(ds)
    return 0


if __name__ == "__main__":
    sys.exit(inspect_main())
