#!/usr/bin/env python3
"""检查 ROMS 深度插值产物是否正确。

用法:
    python scripts/check_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
    python scripts/check_roms_product.py <产物> --raw data/raw/roms/roms_avg_20210201Z12.nc
    python scripts/check_roms_product.py <产物> --window 48

检查项:
    1. 结构      维度 / depth 坐标 / 变量清单
    2. 坐标      与原始文件的 lon/lat/mask/h 是否一致
    3. 方向      产物第 0 层是否真的是表层、第 14 层是否真的是底层  ← 最容易错的一项
    4. 数值      各层与"独立重算的垂向插值"逐点对比
    5. 覆盖      陆地格点、浅水格点是否按 -99999 填充

退出码: 0 全部通过 / 1 有 FAIL
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import netCDF4 as nc
import numpy as np

FILL = np.float32(1.0e37)
TARGET_DEPTHS = np.array(
    [0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400],
    dtype=np.float64,
)

results: list[tuple[str, str, str]] = []   # (level, name, detail)


def record(ok, name: str, detail: str) -> None:
    """ok=True 通过, ok=False 失败, ok=None 仅提示。注意 numpy 布尔量。"""
    if ok is None:
        level = "WARN"
    else:
        level = "PASS" if bool(ok) else "FAIL"
    results.append((level, name, detail))
    print(f"[{level}] {name}: {detail}")


def roms_z(zeta, h, s, Cs, hc):
    """Vtransform=2, 与生产代码同一公式。s 与 Cs 保持文件里的原始顺序。"""
    s = s[:, None, None]
    Cs = Cs[:, None, None]
    h = h[None, :, :]
    zeta = zeta[None, :, :]
    return zeta + (zeta + h) * (hc * s + h * Cs) / (hc + h)


def main() -> int:
    ap = argparse.ArgumentParser(description="检查 ROMS 深度插值产物")
    ap.add_argument("product", help="产物 NetCDF 路径")
    ap.add_argument("--raw", default=None, help="原始 ROMS 文件（默认按同名从 data/raw/roms 找）")
    ap.add_argument("--var", default="temp", help="用于逐点对比的变量（默认 temp）")
    ap.add_argument("--window", type=int, default=40, help="抽样窗口边长（默认 40 格）")
    ap.add_argument("--tol", type=float, default=5e-3, help="插值对比容差（默认 5e-3）")
    args = ap.parse_args()

    product = Path(args.product)
    raw = Path(args.raw) if args.raw else Path("data/raw/roms") / product.name
    for p in (product, raw):
        if not p.is_file():
            print(f"[FAIL] 找不到文件: {p}")
            return 1

    print("=" * 70)
    print(f"  产物: {product}")
    print(f"  原始: {raw}")
    print("=" * 70)

    dst = nc.Dataset(product)
    src = nc.Dataset(raw)

    # ---------------- 1. 结构 ----------------
    n_depth = len(dst.dimensions.get("depth", ()))
    record(n_depth == 15, "结构/depth 维长度", f"{n_depth}（期望 15）")

    depth = np.asarray(dst.variables["depth"][:], dtype=np.float64)
    expected = np.concatenate([TARGET_DEPTHS, [-99999.0]])
    record(np.allclose(depth, expected), "结构/depth 坐标值",
           f"{np.array2string(depth, precision=0, max_line_width=200)}")

    need_vars = {"temp", "salt", "u", "v", "w", "lon_rho", "lat_rho", "mask_rho"}
    missing = need_vars - set(dst.variables)
    record(not missing, "结构/必需变量", "齐全" if not missing else f"缺 {sorted(missing)}")

    # ---------------- 2. 坐标与掩码 ----------------
    for name in ("lon_rho", "lat_rho", "mask_rho", "h"):
        if name not in src.variables or name not in dst.variables:
            continue
        a = np.asarray(dst.variables[name][:])
        b = np.asarray(src.variables[name][:])
        same = a.shape == b.shape and np.allclose(a, b, equal_nan=True)
        record(bool(same), f"坐标/{name}", "与原始一致" if same else "与原始不一致")

    # ---------------- 3. 方向（最关键） ----------------
    mask = np.asarray(dst.variables["mask_rho"][:])
    h = np.asarray(src.variables["h"][:], dtype=np.float64)
    wet_deep = np.argwhere((mask == 1) & (h > 1000))
    if len(wet_deep) == 0:
        record(False, "方向/选点", "找不到 >1000 m 的湿格点")
        return 1
    j, i = wet_deep[len(wet_deep) // 2]

    s_rho = np.asarray(src.variables["s_rho"][:], dtype=np.float64)
    Cs_r = np.asarray(src.variables["Cs_r"][:], dtype=np.float64)
    hc = float(src.variables["hc"][0])
    zeta = np.asarray(src.variables["zeta"][0, :, :], dtype=np.float64)

    if "zeta" in dst.variables:
        raw_z = float(zeta[j, i])
        out_z = float(np.asarray(dst.variables["zeta"][0, j, i]))
        ok = (np.isfinite(raw_z) and abs(raw_z) < 1e30
              and abs(raw_z - out_z) < 1e-6)
        record(ok, "数值/zeta", f"产物 {out_z:.6f} vs 原始 {raw_z:.6f}")
    else:
        record(None, "结构/变量 zeta", "缺失（旧产物；重新处理可生成）")

    prof_raw = np.asarray(src.variables[args.var][0, :, j, i], dtype=np.float64)
    z_col = roms_z(zeta, h, s_rho, Cs_r, hc)[:, j, i]

    shallow_val = prof_raw[int(np.argmax(z_col))]   # 最浅的 sigma 层
    deep_val = prof_raw[int(np.argmin(z_col))]      # 最深的 sigma 层

    prof = np.asarray(dst.variables[args.var][0, :, j, i], dtype=np.float64)
    print(f"       采样点 (eta,xi)=({j},{i})  h={h[j, i]:.0f} m  "
          f"原始最浅={shallow_val:.2f} 最深={deep_val:.2f}")
    print(f"       产物 level0={prof[0]:.2f}  level14={prof[14]:.2f}")

    record(abs(prof[0] - shallow_val) < 1e-2, "方向/第 0 层应为表层",
           f"产物 {prof[0]:.2f} vs 原始最浅 {shallow_val:.2f}")
    record(abs(prof[14] - deep_val) < 1e-2, "方向/第 14 层应为底层",
           f"产物 {prof[14]:.2f} vs 原始最深 {deep_val:.2f}")

    # ---------------- 4. 独立重算垂向插值 ----------------
    j0 = max(0, j - args.window // 2)
    i0 = max(0, i - args.window // 2)
    j1 = min(h.shape[0], j0 + args.window)
    i1 = min(h.shape[1], i0 + args.window)
    print(f"       插值抽查窗口: eta[{j0}:{j1}] xi[{i0}:{i1}]")

    win_raw = np.asarray(src.variables[args.var][0, :, j0:j1, i0:i1], dtype=np.float64)
    win_out = np.asarray(dst.variables[args.var][0, :, j0:j1, i0:i1], dtype=np.float64)
    win_h = h[j0:j1, i0:i1]
    win_mask = mask[j0:j1, i0:i1]
    win_zeta = zeta[j0:j1, i0:i1]
    win_z = roms_z(win_zeta, win_h, s_rho, Cs_r, hc)   # (ns, ny, nx) 由深到浅递增

    worst = 0.0
    worst_level = None
    compared = 0
    for idx, target in enumerate(TARGET_DEPTHS[1:], start=1):
        valid = (win_mask == 1) & (win_h >= target)
        if not np.any(valid):
            continue
        diff_max = 0.0
        for jj in range(win_raw.shape[1]):
            for ii in range(win_raw.shape[2]):
                if not valid[jj, ii]:
                    continue
                zc = win_z[:, jj, ii]
                if np.any(np.diff(zc) <= 0):
                    zc = np.sort(zc)
                    vc = win_raw[np.argsort(win_z[:, jj, ii]), jj, ii]
                else:
                    vc = win_raw[:, jj, ii]
                val = np.interp(-float(target), zc, vc)
                diff_max = max(diff_max, abs(val - win_out[idx, jj, ii]))
                compared += 1
        if diff_max > worst:
            worst, worst_level = diff_max, target

    record(worst <= args.tol, "数值/垂向插值抽查",
           f"最大绝对误差 {worst:.2e}（出现在 {worst_level} m，比较 {compared} 个点，容差 {args.tol:g}）")

    # ---------------- 5. 填充与覆盖 ----------------
    land = mask == 0
    if np.any(land):
        surf = np.asarray(dst.variables[args.var][0, 0, :, :], dtype=np.float64)
        land_filled = np.isclose(surf[land], FILL).mean()
        record(land_filled > 0.99, "覆盖/陆地格点已填充",
               f"{land_filled * 100:.1f}% 的陆地格点为 fill")

    shallow = (mask == 1) & (h < 20)
    if np.any(shallow):
        lvl20 = np.asarray(dst.variables[args.var][0, 1, :, :], dtype=np.float64)
        shallow_filled = np.isclose(lvl20[shallow], FILL).mean()
        record(shallow_filled > 0.99, "覆盖/浅水格点的 20 m 层应填充",
               f"{shallow_filled * 100:.1f}% 填充（h<20 m 的湿格点）")

    # ---------------- 汇总 ----------------
    fails = [r for r in results if r[0] == "FAIL"]
    warns = [r for r in results if r[0] == "WARN"]
    print("\n" + "=" * 70)
    print(f"  结果: {len(results) - len(fails) - len(warns)} PASS / "
          f"{len(warns)} WARN / {len(fails)} FAIL")
    if fails:
        print("  未通过:")
        for _, name, detail in fails:
            print(f"    - {name}: {detail}")
    print("=" * 70)

    dst.close()
    src.close()
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
