#!/usr/bin/env python3
"""生成 ROMS 深度插值产物的预览图（不需要 cartopy，不联网）。

用法:
    python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
    python scripts/preview_roms_product.py <产物> --var salt --stride 4 -o out.png

输出: 与产物同目录的 <产物名>_preview.png
面板: 表层 / 200 m / 400 m 水平分布 + 最深水点的垂向剖面。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import netCDF4 as nc
import numpy as np

FILL = np.float32(1.0e37)
SURFACE, D200, D400 = 0, 9, 13   # 对应 depth = 0 / 200 / 400 m


def main() -> int:
    ap = argparse.ArgumentParser(description="ROMS 产物预览图")
    ap.add_argument("product", help="产物 NetCDF 路径")
    ap.add_argument("--var", default="temp", help="变量名（默认 temp）")
    ap.add_argument("--stride", type=int, default=4, help="抽稀步长（默认 4）")
    ap.add_argument("-o", "--output", default=None, help="输出 PNG 路径")
    args = ap.parse_args()

    path = Path(args.product)
    if not path.is_file():
        print(f"[ERROR] 文件不存在: {path}")
        return 1
    out = Path(args.output) if args.output else path.with_name(path.stem + "_preview.png")

    ds = nc.Dataset(path)
    if args.var not in ds.variables:
        print(f"[ERROR] 产物里没有变量 {args.var}")
        return 1

    var = ds.variables[args.var]
    depth = np.asarray(ds.variables["depth"][:], dtype=float)
    regridded = ("longitude" in ds.variables and "latitude" in ds.variables
                 and "lon_rho" not in ds.variables)
    if regridded:
        lon = np.asarray(ds.variables["longitude"][:], dtype=float)[:: args.stride]
        lat = np.asarray(ds.variables["latitude"][:], dtype=float)[:: args.stride]
        mask_full = np.asarray(ds.variables["mask_rho"][:])
        mask = mask_full[:: args.stride, :: args.stride]
    else:
        lon = np.asarray(ds.variables["lon_rho"][:], dtype=float)[:: args.stride, :: args.stride]
        lat = np.asarray(ds.variables["lat_rho"][:], dtype=float)[:: args.stride, :: args.stride]
        mask_full = np.asarray(ds.variables["mask_rho"][:])
        mask = mask_full[:: args.stride, :: args.stride]
    units = getattr(var, "units", "")

    surface_var = (var.ndim == 3 and var.dimensions[0] == "ocean_time"
                   and "depth" not in var.dimensions)
    if surface_var:
        data = np.asarray(var[0, :, :], dtype=np.float64)[:: args.stride, :: args.stride]
        bad = (mask == 0) | ~np.isfinite(data) | (np.abs(data) > 1e30)
        data = np.where(bad, np.nan, data)
        finite = data[np.isfinite(data)]
        vmax = max(float(np.percentile(np.abs(finite), 98)), 1e-6) if finite.size else 1.0

        fig, ax = plt.subplots(figsize=(8.5, 6.5))
        pm = ax.pcolormesh(lon, lat, data, shading="auto", cmap="RdBu_r",
                           vmin=-vmax, vmax=vmax, rasterized=True)
        ax.set_facecolor("0.75")
        ax.set_aspect("equal")
        ax.set_title(f"{path.name} — {args.var} [{units}]", fontsize=11)
        ax.set_xlabel("longitude")
        ax.set_ylabel("latitude")
        fig.colorbar(pm, ax=ax, shrink=0.85, pad=0.02)
        fig.subplots_adjust(left=0.08, right=0.98, top=0.93, bottom=0.08)
        fig.savefig(out, dpi=130)
        print(f"预览图已保存: {out}")
        ds.close()
        return 0

    def layer(idx):
        data = np.asarray(var[0, idx, :, :], dtype=np.float64)[:: args.stride, :: args.stride]
        bad = (mask == 0) | ~np.isfinite(data) | (np.abs(data) > 1e30)
        return np.where(bad, np.nan, data)

    fig, axes = plt.subplots(2, 2, figsize=(13.5, 10.5))
    fig.suptitle(f"{path.name} — {args.var} [{units}]", fontsize=13)

    for ax, idx, title in (
        (axes[0, 0], SURFACE, f"surface ({depth[SURFACE]:.0f} m)"),
        (axes[0, 1], D200, f"{depth[D200]:.0f} m"),
        (axes[1, 0], D400, f"{depth[D400]:.0f} m"),
    ):
        data = layer(idx)
        finite = data[np.isfinite(data)]
        if finite.size:
            vmin, vmax = np.percentile(finite, [2, 98])
        else:
            vmin, vmax = 0, 1
        pm = ax.pcolormesh(lon, lat, data, shading="auto", cmap="viridis",
                           vmin=vmin, vmax=vmax, rasterized=True)
        ax.set_facecolor("0.75")          # 陆地为灰色
        ax.set_aspect("equal")
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("longitude")
        ax.set_ylabel("latitude")
        fig.colorbar(pm, ax=ax, shrink=0.85, pad=0.02)

    # 垂向剖面：取最深的水点
    if regridded:
        bathy = np.asarray(ds.variables["bottom_depth"][:], dtype=float)
        lon_full = np.asarray(ds.variables["longitude"][:], dtype=float)
        lat_full = np.asarray(ds.variables["latitude"][:], dtype=float)
    elif "h" in ds.variables:
        bathy = np.asarray(ds.variables["h"][:], dtype=float)
        lon_full = None
        lat_full = None
    else:
        bathy = None
        lon_full = None
        lat_full = None

    if bathy is not None:
        deep = np.argwhere((mask_full == 1) & np.isfinite(bathy))
        j, i = deep[np.argmax(bathy[deep[:, 0], deep[:, 1]])]
    else:
        j, i = mask_full.shape[0] // 2, mask_full.shape[1] // 2

    profile = np.asarray(var[0, :, j, i], dtype=float)
    levels = np.arange(len(profile))
    ax = axes[1, 1]
    # 线性深度轴只画 0–400 m 的固定层；底层深度随地形变化，标注在标题里
    ax.plot(profile[:-1], depth[:-1], "o-", color="coral", ms=4, lw=1.4,
            label="fixed levels (linear interp)")
    ax.invert_yaxis()
    ax.grid(alpha=0.3)
    ax.set_xlabel(f"{args.var} [{units}]")
    ax.set_ylabel("depth (m)")
    try:
        if regridded:
            lon_v = float(lon_full[i])
            lat_v = float(lat_full[j])
        else:
            lon_v = float(ds.variables["lon_rho"][j, i])
            lat_v = float(ds.variables["lat_rho"][j, i])
        where = f"({lat_v:.1f}°N, {lon_v:.1f}°E)"
    except Exception:
        where = f"(eta={j}, xi={i})"
    ax.set_title(f"vertical profile @ {where}", fontsize=10)
    ax.legend(fontsize=8, loc="lower left")
    ax.text(
        0.98, 0.03,
        f"bottom sigma layer: {profile[-1]:.2f} {units}\n(depth varies with bathymetry)",
        transform=ax.transAxes, ha="right", va="bottom", fontsize=8,
        bbox=dict(boxstyle="round", fc="white", ec="0.7", alpha=0.9),
    )

    fig.subplots_adjust(left=0.06, right=0.98, top=0.93, bottom=0.07,
                        wspace=0.25, hspace=0.25)
    fig.savefig(out, dpi=130)
    print(f"预览图已保存: {out}")
    ds.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
