#!/usr/bin/env python3
"""
简单的 Copernicus Marine 数据下载脚本
======================================
只需在下方填写参数，然后运行即可。

用法:
    python simple_download.py          # 下载
    python simple_download.py --dry    # 仅预览，不下载
"""

import os
import sys
import copernicusmarine as cm

# ===========================================================================
#  ↓↓↓ 在这里填写你的下载参数 ↓↓↓
# ===========================================================================

# --- 数据集 ID（在 Copernicus Marine 网站上找到）---
DATASET_ID = "cmems_mod_glo_bgc_my_0.25deg_P1D-m"   # 示例：全球 BGC 再分析

# --- 变量名列表 ---
VARIABLES = ["chl", "o2", "no3", "po4", "si"]

# --- 时间范围 ---
TIME_START = "2020-01-01"
TIME_END   = "2022-12-31"

# --- 空间范围 ---
LON_MIN, LON_MAX = 90.0, 134.0   # 南海经度
LAT_MIN, LAT_MAX =   0,  30.5   # 南海纬度

# --- 深度范围（米），不需要的话设为 None ---
DEPTH_MIN, DEPTH_MAX = None, None   # 或者都改成 None 下载全部深度

# --- 输出文件名（留空 = 自动生成）---
OUTPUT_FILENAME = "SCS_BGC_2020-2022.nc"   # 例如 "SCS_BGC_2023.nc"

# ===========================================================================
#  ↑↑↑ 参数填写结束 ↑↑↑
# ===========================================================================


def main():
    dry_run = "--dry" in sys.argv

    # 自动生成文件名
    output = OUTPUT_FILENAME
    if not output:
        safe_id = DATASET_ID.replace("/", "_")
        output = f"{safe_id}_{TIME_START[:7]}_{TIME_END[:7]}.nc"

    # 构建参数
    kwargs = {
        "dataset_id": DATASET_ID,
        "variables": VARIABLES,
        "start_datetime": TIME_START,
        "end_datetime": TIME_END,
        "minimum_longitude": LON_MIN,
        "maximum_longitude": LON_MAX,
        "minimum_latitude": LAT_MIN,
        "maximum_latitude": LAT_MAX,
        "output_filename": output,
    }
    if DEPTH_MIN is not None:
        kwargs["minimum_depth"] = DEPTH_MIN
    if DEPTH_MAX is not None:
        kwargs["maximum_depth"] = DEPTH_MAX

    # 打印预览
    print("=" * 55)
    print("  Copernicus Marine 数据下载")
    print("=" * 55)
    print(f"  数据集: {DATASET_ID}")
    print(f"  变量:   {', '.join(VARIABLES)}")
    print(f"  时间:   {TIME_START} → {TIME_END}")
    print(f"  经度:   {LON_MIN} ~ {LON_MAX}")
    print(f"  纬度:   {LAT_MIN} ~ {LAT_MAX}")
    if DEPTH_MIN is not None:
        print(f"  深度:   {DEPTH_MIN} ~ {DEPTH_MAX} m")
    else:
        print(f"  深度:   全部")
    print(f"  输出:   {output}")
    print("=" * 55)

    if dry_run:
        print("[DRY RUN] 跳过下载。")
        return

    # 登录
    user = os.environ.get("CM_USERNAME")
    pwd  = os.environ.get("CM_PASSWORD")
    if user and pwd:
        cm.login(username=user, password=pwd)
    else:
        cm.login()

    # 下载
    print("\n开始下载...")
    cm.subset(**kwargs)

    # 结果
    import pathlib
    size_mb = pathlib.Path(output).stat().st_size / (1024 * 1024)
    print(f"\n✓ 下载完成: {output} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
