#!/usr/bin/env python3
"""检查水平重采样后的 ROMS 产物。

用法:
    python scripts/check_roms_regridded_product.py \
        data/processed/roms/roms_avg_20210201Z12_0.05deg.nc \
        --flow data/processed/roms/roms_avg_20210201Z12_0.05deg_flow.nc \
        --native data/processed/roms/roms_avg_20210201Z12.nc

检查项:
    1. tracer 结构      维度 / depth 坐标 / 1D 经纬度坐标
    2. flow 结构         C 网格维度 / u、v 形状 / 辅助经纬度
    3. 数值             抽样点与原生产物上的独立双线性插值对比

``--native`` 是数值对比的参考。原生产物本身由 ``check_roms_product.py``
验证；本脚本只检查“水平重采样”这一步是否和独立插值一致。

退出码: 0 全部通过 / 1 有 FAIL
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import xarray as xr
from scipy.interpolate import RegularGridInterpolator

EXPECTED_DEPTHS = np.array(
    [0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400, -99999],
    dtype=np.float32,
)

results: list[tuple[str, str, str]] = []


def record(ok, name: str, detail: str) -> None:
    level = "WARN" if ok is None else ("PASS" if bool(ok) else "FAIL")
    results.append((level, name, detail))
    print(f"[{level}] {name}: {detail}")


def _axes(lon2d: np.ndarray, lat2d: np.ndarray):
    lon = np.asarray(lon2d)[0, :].astype(np.float64)
    lat = np.asarray(lat2d)[:, 0].astype(np.float64)
    return lon, lat


def _sample_points(ds: xr.Dataset, mask: np.ndarray, count: int):
    wet = np.argwhere(mask == 1)
    if len(wet) == 0:
        return []
    step = max(1, len(wet) // count)
    chosen = wet[::step][:count]
    lat = ds["latitude"].values
    lon = ds["longitude"].values
    return [(int(j), int(i), float(lat[j]), float(lon[i]))
            for j, i in chosen]


def _bilinear_reference(native: xr.Dataset, var: str, level: int,
                        tlat: float, tlon: float, grid: str = "rho"):
    lon2d = native[f"lon_{grid}"].values
    lat2d = native[f"lat_{grid}"].values
    lon1, lat1 = _axes(lon2d, lat2d)
    field = native[var].values[0, level, :, :].astype(np.float64)
    field = np.where(np.abs(field) > 1e30, np.nan, field)
    jj = int(np.searchsorted(lat1, tlat) - 1)
    ii = int(np.searchsorted(lon1, tlon) - 1)
    jj = max(0, min(jj, len(lat1) - 2))
    ii = max(0, min(ii, len(lon1) - 2))
    if not np.isfinite(field[jj:jj + 2, ii:ii + 2]).all():
        return None
    interp = RegularGridInterpolator(
        (lat1, lon1), field, method="linear",
        bounds_error=False, fill_value=np.nan,
    )
    return float(interp([[tlat, tlon]])[0])


def _bilinear_reference_2d(native: xr.Dataset, var: str,
                           tlat: float, tlon: float, grid: str = "rho"):
    """Same as above but for a 2D field such as zeta (time, eta, xi)."""
    lon2d = native[f"lon_{grid}"].values
    lat2d = native[f"lat_{grid}"].values
    lon1, lat1 = _axes(lon2d, lat2d)
    field = native[var].values[0, :, :].astype(np.float64)
    field = np.where(np.abs(field) > 1e30, np.nan, field)
    jj = int(np.searchsorted(lat1, tlat) - 1)
    ii = int(np.searchsorted(lon1, tlon) - 1)
    jj = max(0, min(jj, len(lat1) - 2))
    ii = max(0, min(ii, len(lon1) - 2))
    if not np.isfinite(field[jj:jj + 2, ii:ii + 2]).all():
        return None
    interp = RegularGridInterpolator(
        (lat1, lon1), field, method="linear",
        bounds_error=False, fill_value=np.nan,
    )
    return float(interp([[tlat, tlon]])[0])


def main() -> int:
    ap = argparse.ArgumentParser(description="检查 ROMS 水平重采样产物")
    ap.add_argument("tracer", help="tracer 产物路径")
    ap.add_argument("--flow", default=None, help="flow 产物路径")
    ap.add_argument("--native", default=None,
                    help="原生 ROMS 产物，用于数值交叉检查")
    ap.add_argument("--var", default="temp", help="数值检查使用的变量")
    ap.add_argument("--samples", type=int, default=5, help="抽样点数量")
    ap.add_argument("--tol", type=float, default=5e-4, help="数值容差")
    args = ap.parse_args()

    tracer_path = Path(args.tracer)
    if not tracer_path.is_file():
        print(f"[FAIL] 产物不存在: {tracer_path}")
        return 1

    tracer = xr.open_dataset(tracer_path)
    print("=" * 78)
    print(f"  tracer: {tracer_path}")
    print("=" * 78)

    # ---------------- tracer 结构 ----------------
    dims = set(tracer.dims)
    record({"ocean_time", "depth", "latitude", "longitude"} <= dims,
           "tracer/维度", f"{dict(tracer.sizes)}")
    depth = tracer["depth"].values.astype(np.float64)
    record(np.allclose(depth, EXPECTED_DEPTHS), "tracer/depth 坐标",
           np.array2string(depth, precision=0, max_line_width=200))
    lat = tracer["latitude"].values
    lon = tracer["longitude"].values
    record(lat.ndim == 1 and lon.ndim == 1, "tracer/经纬度为一维",
           f"lat={lat.shape}, lon={lon.shape}")
    record(np.all(np.diff(lat) > 0) and np.all(np.diff(lon) > 0),
           "tracer/经纬度递增", f"dlat={np.diff(lat)[:2]}, dlon={np.diff(lon)[:2]}")
    for name in ("temp", "salt", "w"):
        record(name in tracer.data_vars, f"tracer/变量 {name}",
               "存在" if name in tracer.data_vars else "缺失")
    if "zeta" in tracer.data_vars:
        record(True, "tracer/变量 zeta", "存在")
        record(tracer["zeta"].dims == ("ocean_time", "latitude", "longitude"),
               "tracer/zeta 维度", str(tracer["zeta"].dims))
    else:
        record(None, "tracer/变量 zeta", "缺失（旧产物；重新处理可生成）")
    record(tracer["bottom_depth"].dims == ("latitude", "longitude"),
           "tracer/bottom_depth 维度", str(tracer["bottom_depth"].dims))
    record(tracer["mask_rho"].dims == ("latitude", "longitude"),
           "tracer/mask_rho 维度", str(tracer["mask_rho"].dims))

    mask = tracer["mask_rho"].values

    # ---------------- flow 结构 ----------------
    flow = None
    if args.flow:
        flow_path = Path(args.flow)
        if not flow_path.is_file():
            record(False, "flow/文件", f"不存在: {flow_path}")
        else:
            flow = xr.open_dataset(flow_path)
            print("\n" + "=" * 78)
            print(f"  flow: {flow_path}")
            print("=" * 78)
            fdims = set(flow.dims)
            record({"ocean_time", "depth", "eta", "xi_u", "eta_v", "xi"} <= fdims,
                   "flow/维度", f"{dict(flow.sizes)}")
            record(flow.sizes.get("eta") == len(lat),
                   "flow/eta 与 tracer 纬度一致",
                   f"{flow.sizes.get('eta')} vs {len(lat)}")
            record(flow.sizes.get("xi") == len(lon),
                   "flow/xi 与 tracer 经度一致",
                   f"{flow.sizes.get('xi')} vs {len(lon)}")
            record(flow.sizes.get("xi_u") == len(lon) - 1,
                   "flow/xi_u = 经度点数 - 1",
                   f"{flow.sizes.get('xi_u')} vs {len(lon) - 1}")
            record(flow.sizes.get("eta_v") == len(lat) - 1,
                   "flow/eta_v = 纬度点数 - 1",
                   f"{flow.sizes.get('eta_v')} vs {len(lat) - 1}")
            record(flow["u"].dims == ("ocean_time", "depth", "eta", "xi_u"),
                   "flow/u 维度", str(flow["u"].dims))
            record(flow["v"].dims == ("ocean_time", "depth", "eta_v", "xi"),
                   "flow/v 维度", str(flow["v"].dims))
            record(flow["lon_u"].dims == ("eta", "xi_u"),
                   "flow/lon_u 维度", str(flow["lon_u"].dims))
            record(flow["lon_v"].dims == ("eta_v", "xi"),
                   "flow/lon_v 维度", str(flow["lon_v"].dims))

    # ---------------- 数值交叉检查 ----------------
    if not args.native:
        record(None, "数值/交叉检查", "未提供 --native，跳过")
    else:
        native_path = Path(args.native)
        if not native_path.is_file():
            record(False, "数值/原生参考", f"不存在: {native_path}")
        else:
            native = xr.open_dataset(native_path)
            points = _sample_points(tracer, mask, args.samples)
            worst = 0.0
            compared = 0
            for j, i, tlat, tlon in points:
                for level in (0, 9, 13):
                    ref = _bilinear_reference(
                        native, args.var, level, tlat, tlon, "rho")
                    if ref is None or not np.isfinite(ref):
                        continue
                    got = float(tracer[args.var].values[0, level, j, i])
                    if not np.isfinite(got):
                        continue
                    worst = max(worst, abs(ref - got))
                    compared += 1
            record(compared > 0 and worst <= args.tol,
                   f"数值/tracer {args.var}",
                   f"{compared} 个点，最大误差 {worst:.2e}，容差 {args.tol:g}")

            if "zeta" in tracer.data_vars and "zeta" in native.variables:
                z_worst = 0.0
                z_n = 0
                for j, i, tlat, tlon in points:
                    ref_z = _bilinear_reference_2d(
                        native, "zeta", tlat, tlon, "rho")
                    if ref_z is None or not np.isfinite(ref_z):
                        continue
                    got_z = float(tracer["zeta"].values[0, j, i])
                    if np.isfinite(got_z):
                        z_worst = max(z_worst, abs(ref_z - got_z))
                        z_n += 1
                record(z_n > 0 and z_worst <= 1e-3, "数值/tracer zeta",
                       f"{z_n} 个点，最大误差 {z_worst:.2e}" if z_n else "无有效点")

            if flow is not None:
                u_worst = v_worst = 0.0
                u_n = v_n = 0
                for j, i, tlat, tlon in points:
                    # u lives on lon midpoints: compare at the actual target
                    # u-point coordinates, not at the tracer point.
                    ju = int(np.argmin(np.abs(flow["lat_u"].values[:, 0] - tlat)))
                    iu = int(np.argmin(np.abs(flow["lon_u"].values[0, :] - tlon)))
                    u_lat = float(flow["lat_u"].values[ju, iu])
                    u_lon = float(flow["lon_u"].values[ju, iu])
                    ref_u = _bilinear_reference(native, "u", 0, u_lat, u_lon, "u")
                    if ref_u is not None and np.isfinite(ref_u):
                        got_u = float(flow["u"].values[0, 0, ju, iu])
                        if np.isfinite(got_u):
                            u_worst = max(u_worst, abs(ref_u - got_u))
                            u_n += 1

                    jv = int(np.argmin(np.abs(flow["lat_v"].values[:, 0] - tlat)))
                    iv = int(np.argmin(np.abs(flow["lon_v"].values[0, :] - tlon)))
                    v_lat = float(flow["lat_v"].values[jv, iv])
                    v_lon = float(flow["lon_v"].values[jv, iv])
                    ref_v = _bilinear_reference(native, "v", 0, v_lat, v_lon, "v")
                    if ref_v is not None and np.isfinite(ref_v):
                        got_v = float(flow["v"].values[0, 0, jv, iv])
                        if np.isfinite(got_v):
                            v_worst = max(v_worst, abs(ref_v - got_v))
                            v_n += 1
                record(u_n > 0 and u_worst <= 1e-3, "数值/flow u",
                       f"{u_n} 个点，最大误差 {u_worst:.2e}" if u_n else "无有效点")
                record(v_n > 0 and v_worst <= 1e-3, "数值/flow v",
                       f"{v_n} 个点，最大误差 {v_worst:.2e}" if v_n else "无有效点")

            native.close()

    tracer.close()
    if flow is not None:
        flow.close()

    n_fail = sum(1 for level, _, _ in results if level == "FAIL")
    print("\n" + "=" * 78)
    print(f"  结果: {sum(1 for l,_,_ in results if l=='PASS')} PASS / "
          f"{sum(1 for l,_,_ in results if l=='WARN')} WARN / {n_fail} FAIL")
    print("=" * 78)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
