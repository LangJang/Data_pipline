#!/usr/bin/env python3
"""
Copernicus Marine Subset 下载工具
===================================
从 config.yaml 读取配置, 调用 Copernicus Marine Toolbox 的 subset API
按空间/时间/深度/变量范围下载 NetCDF 数据。

用法:
    python downloader.py                          # 交互式选择
    python downloader.py --preset core_env --region scs_north --time 2020-01-01 2020-12-31
    python downloader.py --list                   # 列出可用配置
    python downloader.py --dry-run --preset fishery --region scs_north --time 2024-01-01 2024-06-30
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import copernicusmarine as cm
import yaml

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)-7s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("cemes_dl")


# ---------------------------------------------------------------------------
# Config loader
# ---------------------------------------------------------------------------
def load_config(path: str = "config.yaml") -> Dict[str, Any]:
    """Load YAML config."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config not found: {p.resolve()}")
    with open(p, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ---------------------------------------------------------------------------
# Core download logic
# ---------------------------------------------------------------------------
class CopernicusDownloader:
    """封装 copernicusmarine.subset 的下载器。"""

    def __init__(self, config: Dict[str, Any], output_dir: str = "data/raw"):
        self.config = config
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._last_request = 0.0
        self._rate_limit = 2.0  # 请求间隔 (秒), 避免限流

    # ---- 认证 ----------------------------------------------------------
    def login(self) -> None:
        """登录 Copernicus Marine。优先使用环境变量 CM_USERNAME / CM_PASSWORD。
        如果都没有且没有缓存凭据, 抛出明确错误。
        """
        user = os.environ.get("CM_USERNAME")
        pwd = os.environ.get("CM_PASSWORD")

        if user and pwd:
            log.info("使用环境变量 CM_USERNAME / CM_PASSWORD 登录 ...")
            try:
                cm.login(username=user, password=pwd)
                log.info("登录成功。")
                return
            except Exception as exc:
                log.error("登录失败: %s", exc)
                raise

        # 尝试缓存凭据
        log.info("尝试使用缓存凭据...")
        try:
            cm.login()
            log.info("登录成功 (缓存凭据)。")
            return
        except Exception:
            pass

        # 没有凭据可用 — 给明确提示
        log.error(
            "未找到 Copernicus Marine 凭据。请选择以下方式之一:\n"
            "  1. 设置环境变量:\n"
            "     export CM_USERNAME='your_username'\n"
            "     export CM_PASSWORD='your_password'\n"
            "  2. 在交互式终端中运行:\n"
            "     python downloader.py --login\n"
            "  3. 直接运行 copernicusmarine login:\n"
            "     D:/PYTHON/envs/copernicus/python -m copernicusmarine login"
        )
        raise RuntimeError("Copernicus Marine 凭据缺失。")

    def interactive_login(self) -> None:
        """交互式登录 — 在终端中提示输入用户名和密码。"""
        print("\n" + "=" * 60)
        print("  Copernicus Marine 登录")
        print("  如果没有账号, 请在 https://data.marine.copernicus.eu/register 注册")
        print("=" * 60 + "\n")
        try:
            cm.login()
            print("\n✓ 登录成功, 凭据已缓存。\n")
        except Exception as exc:
            print(f"\n✗ 登录失败: {exc}\n")
            raise

    # ---- 列出配置 -------------------------------------------------------
    def list_all(self):
        """打印所有可用配置。"""
        print("\n=== 空间区域 ===")
        for key, r in self.config.get("regions", {}).items():
            print(f"  {key:25s}  {r['desc']}")
            print(f"    lon: {r['lon_min']} ~ {r['lon_max']}, lat: {r['lat_min']} ~ {r['lat_max']}")

        print("\n=== 数据集 ===")
        for key, ds in self.config.get("datasets", {}).items():
            print(f"  {key:25s}  {ds['desc']}")
            print(f"    变量: {', '.join(ds['variables'])}")

        print("\n=== 预设场景 ===")
        for key, preset in self.config.get("presets", {}).items():
            print(f"  {key:25s}  {preset['desc']}")
            for dl in preset["downloads"]:
                print(f"    {dl['dataset']}: {', '.join(dl['variables'])}")

    # ---- 单次下载 -------------------------------------------------------
    def download_one(
        self,
        dataset_key: str,
        variables: List[str],
        region_key: str,
        time_start: str,
        time_end: str,
        depth_min: Optional[float] = None,
        depth_max: Optional[float] = None,
        dry_run: bool = False,
        output_filename: Optional[str] = None,
    ) -> Optional[Path]:
        """
        下载单个数据集子集。

        Parameters
        ----------
        dataset_key : str
            config.yaml 中 datasets 下的键名。
        variables : List[str]
            要下载的变量列表。
        region_key : str
            config.yaml 中 regions 下的键名。
        time_start, time_end : str
            ISO 8601 时间范围。
        depth_min, depth_max : float, optional
            深度范围 (m)。不指定 = 全部深度。
        dry_run : bool
            仅打印不下载。
        output_filename : str, optional
            自定义输出文件名。

        Returns
        -------
        Path or None
        """
        ds_info = self.config["datasets"].get(dataset_key)
        if ds_info is None:
            available = list(self.config["datasets"].keys())
            raise KeyError(f"未知数据集 '{dataset_key}'。可选: {available}")

        region = self.config["regions"].get(region_key)
        if region is None:
            available = list(self.config["regions"].keys())
            raise KeyError(f"未知区域 '{region_key}'。可选: {available}")

        # 生成默认文件名
        if output_filename is None:
            safe_id = dataset_key.replace("/", "_")
            output_filename = (
                f"{safe_id}_{region_key}_"
                f"{time_start[:10]}_{time_end[:10]}.nc"
            )

        output_path = self.output_dir / output_filename

        if output_path.exists():
            log.info("文件已存在, 跳过: %s", output_path.name)
            return output_path

        # 构建 subset 参数
        kwargs: Dict[str, Any] = {
            "dataset_id": ds_info["dataset_id"],
            "variables": variables,
            "minimum_longitude": region["lon_min"],
            "maximum_longitude": region["lon_max"],
            "minimum_latitude": region["lat_min"],
            "maximum_latitude": region["lat_max"],
            "start_datetime": time_start,
            "end_datetime": time_end,
            "output_filename": str(output_path),
        }

        if depth_min is not None:
            kwargs["minimum_depth"] = depth_min
        if depth_max is not None:
            kwargs["maximum_depth"] = depth_max

        log.info("=" * 60)
        log.info("数据集:   %s (%s)", dataset_key, ds_info["desc"])
        log.info("区域:     %s (%s)", region_key, region["desc"])
        log.info("变量:     %s", ", ".join(variables))
        log.info("时间:     %s → %s", time_start, time_end)
        if depth_min is not None:
            log.info("深度:     %.0f → %.0f m", depth_min, depth_max)
        log.info("输出:     %s", output_path.name)
        log.info("=" * 60)

        if dry_run:
            log.info("[DRY RUN] 跳过实际下载。")
            return output_path

        # 速率限制
        elapsed = time.monotonic() - self._last_request
        if elapsed < self._rate_limit:
            time.sleep(self._rate_limit - elapsed)

        try:
            cm.subset(**kwargs)
            self._last_request = time.monotonic()

            # 文件大小
            size_mb = output_path.stat().st_size / (1024 * 1024)
            log.info("✓ 下载完成: %s (%.1f MB)", output_path.name, size_mb)
            return output_path

        except Exception as exc:
            log.error("✗ 下载失败: %s", exc)
            raise

    # ---- 按预设场景下载 --------------------------------------------------
    def download_preset(
        self,
        preset_key: str,
        region_key: str,
        time_start: str,
        time_end: str,
        depth_min: Optional[float] = None,
        depth_max: Optional[float] = None,
        dry_run: bool = False,
    ) -> List[Path]:
        """
        执行一个预设下载场景。

        例如 preset_key="core_env" 会依次下载物理、BGC、SST 三个数据集。
        """
        preset = self.config["presets"].get(preset_key)
        if preset is None:
            available = list(self.config["presets"].keys())
            raise KeyError(f"未知预设 '{preset_key}'。可选: {available}")

        log.info("\n%s", "█" * 60)
        log.info("█  预设场景: %s — %s", preset_key, preset["desc"])
        log.info("█  区域: %s, 时间: %s → %s", region_key, time_start, time_end)
        log.info("%s\n", "█" * 60)

        results = []
        for i, dl in enumerate(preset["downloads"], 1):
            log.info("[%d/%d] %s", i, len(preset["downloads"]), dl["dataset"])
            try:
                path = self.download_one(
                    dataset_key=dl["dataset"],
                    variables=dl["variables"],
                    region_key=region_key,
                    time_start=time_start,
                    time_end=time_end,
                    depth_min=depth_min,
                    depth_max=depth_max,
                    dry_run=dry_run,
                )
                if path:
                    results.append(path)
            except Exception as exc:
                log.error("[%d/%d] 失败, 继续下一个: %s", i, len(preset["downloads"]), exc)

        # 汇总
        log.info("\n%s", "=" * 60)
        log.info("完成。成功 %d / 共 %d 个下载。", len(results), len(preset["downloads"]))
        if results:
            log.info("输出目录: %s", self.output_dir.resolve())
            for p in results:
                log.info("  - %s", p.name)
        return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Copernicus Marine Subset 下载工具 — 南海生态环境数据库",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python downloader.py --list
  python downloader.py --preset core_env --region scs_north --time 2020-01-01 2020-12-31
  python downloader.py --preset fishery --region fishing_ground --time 2024-01-01 2024-06-30 --depth 0 300
  python downloader.py --dry-run --preset core_env --region scs_north --time 2025-01-01 2025-03-31
  python downloader.py --dataset bgc_reanalysis --vars chl o2 --region scs_north --time 2024-06-01 2024-08-31 --depth 0 200
        """,
    )

    parser.add_argument("--config", default="config.yaml", help="配置文件路径 (默认 config.yaml)")
    parser.add_argument("--output", default="data/raw", help="输出目录 (默认 data/raw)")

    # 操作模式
    parser.add_argument("--list", action="store_true", help="列出所有可用配置")
    parser.add_argument("--login", action="store_true", help="仅执行交互式登录, 保存凭据")
    parser.add_argument("--dry-run", action="store_true", help="仅打印不下载")

    # 下载参数
    parser.add_argument("--preset", help="预设场景名称 (core_env / fishery)")
    parser.add_argument("--dataset", help="数据集名称 (physics_reanalysis / sst_satellite / ...)")
    parser.add_argument("--vars", nargs="+", help="变量列表 (例如: thetao so chl o2)")
    parser.add_argument("--region", default="scs_north", help="区域名称 (默认 scs_north)")
    parser.add_argument("--time", nargs=2, metavar=("START", "END"),
                        default=["2020-01-01", "2020-12-31"],
                        help="时间范围 (默认 2020-01-01 2020-12-31)")
    parser.add_argument("--depth", nargs=2, type=float, metavar=("MIN", "MAX"),
                        help="深度范围 (m), 不指定 = 全部深度")

    args = parser.parse_args()

    cfg = load_config(args.config)
    dl = CopernicusDownloader(cfg, output_dir=args.output)

    # --list
    if args.list:
        dl.list_all()
        return

    # --login: 仅执行交互式登录并退出
    if args.login:
        log.info("进入交互式登录模式...")
        dl.interactive_login()
        return

    # 只有实际下载时才登录; dry-run 跳过
    if not args.dry_run:
        dl.login()
    else:
        log.info("[DRY RUN] 跳过登录。")

    # 模式1: 预设场景
    if args.preset:
        dl.download_preset(
            preset_key=args.preset,
            region_key=args.region,
            time_start=args.time[0],
            time_end=args.time[1],
            depth_min=args.depth[0] if args.depth else None,
            depth_max=args.depth[1] if args.depth else None,
            dry_run=args.dry_run,
        )
        return

    # 模式2: 单个数据集
    if args.dataset:
        if not args.vars:
            # 使用数据集的所有变量
            ds_info = cfg["datasets"].get(args.dataset, {})
            args.vars = ds_info.get("variables", [])
            if not args.vars:
                log.error("请用 --vars 指定要下载的变量。")
                sys.exit(1)

        dl.download_one(
            dataset_key=args.dataset,
            variables=args.vars,
            region_key=args.region,
            time_start=args.time[0],
            time_end=args.time[1],
            depth_min=args.depth[0] if args.depth else None,
            depth_max=args.depth[1] if args.depth else None,
            dry_run=args.dry_run,
        )
        return

    # 模式3: 交互式
    _interactive(dl, cfg)


def _interactive(dl: CopernicusDownloader, cfg: Dict[str, Any]):
    """简单的交互式菜单。"""
    print("\n" + "=" * 60)
    print("  Copernicus Marine 数据下载 — 交互模式")
    print("=" * 60)

    # 选择预设
    presets = list(cfg.get("presets", {}).keys())
    if presets:
        print("\n可用预设场景:")
        for i, key in enumerate(presets, 1):
            p = cfg["presets"][key]
            print(f"  [{i}] {key:20s} — {p['desc']}")
        print(f"  [0] 手动指定数据集")

        choice = input("\n选择 [0-{}]: ".format(len(presets))).strip()
        try:
            idx = int(choice)
        except ValueError:
            print("无效输入。")
            return

        if idx == 0:
            _interactive_single(dl, cfg)
            return
        elif 1 <= idx <= len(presets):
            preset_key = presets[idx - 1]
        else:
            print("无效选择。")
            return
    else:
        _interactive_single(dl, cfg)
        return

    # 选择区域
    regions = list(cfg.get("regions", {}).keys())
    print("\n可用区域:")
    for i, key in enumerate(regions, 1):
        r = cfg["regions"][key]
        print(f"  [{i}] {key:20s} — {r['desc']}")

    choice = input("\n选择区域 [1-{}]: ".format(len(regions))).strip()
    try:
        idx = int(choice)
        region_key = regions[idx - 1]
    except (ValueError, IndexError):
        print("无效选择。")
        return

    # 时间
    time_start = input("开始时间 [2020-01-01]: ").strip() or "2020-01-01"
    time_end = input("结束时间 [2020-12-31]: ").strip() or "2020-12-31"

    # 深度
    depth_str = input("深度范围 (m), 留空=全部 [0,300]: ").strip()
    depth_min = depth_max = None
    if depth_str:
        parts = depth_str.replace(",", " ").split()
        if len(parts) >= 2:
            depth_min, depth_max = float(parts[0]), float(parts[1])

    # 执行
    dl.download_preset(
        preset_key=preset_key,
        region_key=region_key,
        time_start=time_start,
        time_end=time_end,
        depth_min=depth_min,
        depth_max=depth_max,
    )


def _interactive_single(dl: CopernicusDownloader, cfg: Dict[str, Any]):
    """交互式: 手动指定单个数据集 + 变量。"""
    datasets = list(cfg.get("datasets", {}).keys())
    print("\n可用数据集:")
    for i, key in enumerate(datasets, 1):
        ds = cfg["datasets"][key]
        print(f"  [{i}] {key:25s} — {ds['desc']}")

    choice = input("\n选择数据集 [1-{}]: ".format(len(datasets))).strip()
    try:
        idx = int(choice)
        ds_key = datasets[idx - 1]
    except (ValueError, IndexError):
        print("无效选择。")
        return

    ds = cfg["datasets"][ds_key]
    print(f"\n可用变量: {', '.join(ds['variables'])}")
    vars_str = input("选择变量 (空格分隔, 回车=全部): ").strip()
    if vars_str:
        variables = vars_str.split()
    else:
        variables = ds["variables"]

    regions = list(cfg.get("regions", {}).keys())
    print("\n可用区域:")
    for i, key in enumerate(regions, 1):
        r = cfg["regions"][key]
        print(f"  [{i}] {key:20s} — {r['desc']}")
    choice = input("\n选择区域 [1-{}]: ".format(len(regions))).strip()
    try:
        region_key = regions[int(choice) - 1]
    except (ValueError, IndexError):
        print("无效选择。")
        return

    time_start = input("开始时间 [2020-01-01]: ").strip() or "2020-01-01"
    time_end = input("结束时间 [2020-12-31]: ").strip() or "2020-12-31"

    depth_str = input("深度范围 (m), 留空=全部: ").strip()
    depth_min = depth_max = None
    if depth_str:
        parts = depth_str.replace(",", " ").split()
        if len(parts) >= 2:
            depth_min, depth_max = float(parts[0]), float(parts[1])

    dl.download_one(
        dataset_key=ds_key,
        variables=variables,
        region_key=region_key,
        time_start=time_start,
        time_end=time_end,
        depth_min=depth_min,
        depth_max=depth_max,
    )


if __name__ == "__main__":
    main()
