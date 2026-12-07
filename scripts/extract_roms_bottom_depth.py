#!/usr/bin/env python3
"""Extract ROMS sea-floor depth from a raw 4 GB daily file.

The raw ROMS grid is stored as 2D ``lon_rho`` / ``lat_rho`` but is separable:
longitude depends only on ``xi`` and latitude only on ``eta``.  This script
therefore writes a normal latitude/longitude product without any horizontal
interpolation and without changing the float64 values of ``h``.

Default output variables:

    latitude(latitude)                  float64
    longitude(longitude)                float64
    h(latitude, longitude)              float64  raw ROMS bathymetry
    mask_rho(latitude, longitude)       int8
    bottom_depth(latitude, longitude)   float64  h on water, NaN on land

Optional: ``--include-sigma-bottom`` adds the depth of the deepest sigma-layer
centre (positive down).  That quantity uses ``zeta`` (float32 in the raw file),
so its precision is limited by zeta, not by ``h``.

Examples
--------
    python scripts/extract_roms_bottom_depth.py \
        -i E:/ROMS/2019/roms_avg_20190101Z12.nc

    python scripts/extract_roms_bottom_depth.py \
        -i E:/ROMS/2019/roms_avg_20190101Z12.nc \
        -o E:/ROMS/2019_processed/roms_bottom_20190101Z12.nc --verify

    # optional: sample onto the CMEMS 0.05 degree grid (nearest preserves
    # the original values; bilinear interpolates and does not)
    python scripts/extract_roms_bottom_depth.py \
        -i E:/ROMS/2019/roms_avg_20190101Z12.nc \
        --resolution 0.05 --lon-range 90 134 --lat-range 0 30.5 \
        --method nearest
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import netCDF4 as nc
import numpy as np

try:
    from scipy.interpolate import RegularGridInterpolator
except ImportError:  # bilinear is optional; nearest still works
    RegularGridInterpolator = None

COMPRESS_LEVEL = 5
FILL_VALUE = np.float64(np.nan)


# ---------------------------------------------------------------------------
# Reading and grid helpers
# ---------------------------------------------------------------------------


def _as_array(dataset: nc.Dataset, name: str) -> np.ndarray:
    """Read a variable as a plain ndarray, turning masked cells into NaN."""
    data = dataset.variables[name][:]
    if np.ma.isMaskedArray(data):
        data = data.filled(np.nan)
    return np.asarray(data)


def _separable_axes(lon2d, lat2d, atol: float = 1e-9):
    """Return 1D lon/lat axes, verifying the ROMS grid is separable."""
    lon2d = np.asarray(lon2d, dtype=np.float64)
    lat2d = np.asarray(lat2d, dtype=np.float64)
    if lon2d.shape != lat2d.shape or lon2d.ndim != 2:
        raise ValueError("lon_rho and lat_rho must be 2D with the same shape")

    lon1d = np.array(lon2d[0, :], dtype=np.float64)
    lat1d = np.array(lat2d[:, 0], dtype=np.float64)

    if not np.allclose(lon2d, lon1d[np.newaxis, :], rtol=0.0, atol=atol):
        raise ValueError(
            "ROM S longitude is not separable along xi; this script expects "
            "the regional rectilinear grid"
        )
    if not np.allclose(lat2d, lat1d[:, np.newaxis], rtol=0.0, atol=atol):
        raise ValueError(
            "ROMS latitude is not separable along eta; this script expects "
            "the regional rectilinear grid"
        )
    return lon1d, lat1d


def _normalize_axes(lon, lat, *fields):
    """Reverse descending axes (and matching fields) to strictly increasing."""
    lon = np.asarray(lon, dtype=np.float64)
    lat = np.asarray(lat, dtype=np.float64)
    out = list(fields)

    if lon.size > 1 and lon[0] > lon[-1]:
        lon = lon[::-1].copy()
        out = [f[:, ::-1].copy() for f in out]
    if lat.size > 1 and lat[0] > lat[-1]:
        lat = lat[::-1].copy()
        out = [f[::-1, :].copy() for f in out]

    if lon.size > 1 and np.any(np.diff(lon) <= 0):
        raise ValueError("longitude axis is not strictly monotonic")
    if lat.size > 1 and np.any(np.diff(lat) <= 0):
        raise ValueError("latitude axis is not strictly monotonic")
    return lon, lat, out


def _target_axis(source, resolution: float, explicit) -> np.ndarray:
    if resolution <= 0:
        raise ValueError("--resolution must be positive")
    if explicit is not None:
        start, stop = (float(v) for v in explicit)
    else:
        start = math.floor(float(source.min()) / resolution) * resolution
        stop = math.ceil(float(source.max()) / resolution) * resolution

    if stop <= start:
        raise ValueError(f"target range {start}..{stop} is empty")
    count = int(round((stop - start) / resolution)) + 1
    if count < 2:
        raise ValueError(
            f"target range {start}..{stop} is too small for {resolution}"
        )
    return np.linspace(start, stop, count, dtype=np.float64)


def _nearest_indices(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    return np.abs(source[np.newaxis, :] - target[:, np.newaxis]).argmin(axis=1)


def _nearest_regrid(data, lon_src, lat_src, lon_dst, lat_dst):
    """Nearest-neighbour sampling; values are unchanged source values."""
    ix = _nearest_indices(lon_src, lon_dst)
    iy = _nearest_indices(lat_src, lat_dst)
    out = np.array(data[np.ix_(iy, ix)], dtype=np.float64, copy=True)

    lon_outside = (lon_dst < lon_src.min()) | (lon_dst > lon_src.max())
    lat_outside = (lat_dst < lat_src.min()) | (lat_dst > lat_src.max())
    if lon_outside.any() or lat_outside.any():
        out[::, lon_outside] = np.nan
        out[lat_outside, ::] = np.nan
    return out


def _bilinear_regrid(data, lon_src, lat_src, lon_dst, lat_dst):
    """Bilinear interpolation; values are no longer the original samples."""
    if RegularGridInterpolator is None:
        raise RuntimeError(
            "bilinear interpolation requires scipy; install scipy or use "
            "--method nearest"
        )
    interp = RegularGridInterpolator(
        (np.asarray(lat_src, dtype=np.float64),
         np.asarray(lon_src, dtype=np.float64)),
        np.asarray(data, dtype=np.float64),
        method="linear",
        bounds_error=False,
        fill_value=np.nan,
    )
    lon_grid, lat_grid = np.meshgrid(
        np.asarray(lon_dst, dtype=np.float64),
        np.asarray(lat_dst, dtype=np.float64),
    )
    points = np.column_stack((lat_grid.ravel(), lon_grid.ravel()))
    return interp(points).reshape(lat_grid.shape).astype(np.float64)


def _bottom_sigma(h, zeta, s_rho, Cs_r, hc) -> np.ndarray:
    """Depth (positive down) of the deepest sigma-layer centre."""
    s_rho = np.asarray(s_rho, dtype=np.float64)
    Cs_r = np.asarray(Cs_r, dtype=np.float64)
    k = int(np.argmin(s_rho))
    s = float(s_rho[k])
    Cs = float(Cs_r[k])

    h = np.asarray(h, dtype=np.float64)
    zeta = np.asarray(zeta, dtype=np.float64)
    hc = float(hc)
    z = zeta + (zeta + h) * (hc * s + h * Cs) / (hc + h)
    return -z


# ---------------------------------------------------------------------------
# Writing and verification
# ---------------------------------------------------------------------------


def _compression_kwargs(enabled: bool) -> dict:
    if not enabled:
        return {}
    return {"zlib": True, "complevel": COMPRESS_LEVEL, "shuffle": True}


def _create_float64(dst, name, dims, compress: bool, fill: bool = False):
    kwargs = _compression_kwargs(compress)
    if fill:
        kwargs["fill_value"] = FILL_VALUE
    return dst.createVariable(name, "f8", dims, **kwargs)


def write_product(output_path, lon, lat, h, mask, bottom_depth,
                  compress: bool, source_path: str,
                  ocean_time=None, ot_attrs=None, bottom_sigma=None):
    """Write the product atomically (temp file + rename)."""
    tmp = str(output_path) + ".tmp"
    dst = nc.Dataset(tmp, "w", format="NETCDF4")
    try:
        dst.createDimension("latitude", len(lat))
        dst.createDimension("longitude", len(lon))
        include_time = bottom_sigma is not None
        if include_time:
            dst.createDimension("ocean_time", len(ocean_time))

        lat_var = dst.createVariable("latitude", "f8", ("latitude",))
        lat_var[:] = lat
        lat_var.units = "degrees_north"
        lat_var.axis = "Y"
        lat_var.long_name = "latitude of ROMS RHO-points"

        lon_var = dst.createVariable("longitude", "f8", ("longitude",))
        lon_var[:] = lon
        lon_var.units = "degrees_east"
        lon_var.axis = "X"
        lon_var.long_name = "longitude of ROMS RHO-points"

        h_var = _create_float64(
            dst, "h", ("latitude", "longitude"), compress, fill=True
        )
        h_var[:] = np.asarray(h, dtype=np.float64)
        h_var.units = "meter"
        h_var.positive = "down"
        h_var.long_name = "ROMS bathymetry h (sea floor, positive down)"
        h_var.comment = "raw values preserved in float64; land cells keep the model's bathymetry value"

        mask_var = dst.createVariable(
            "mask_rho", "i1", ("latitude", "longitude"),
            **_compression_kwargs(compress),
        )
        mask_var[:] = np.asarray(mask, dtype=np.int8)
        mask_var.long_name = "ROMS land-sea mask on RHO-points"
        mask_var.flag_values = np.array([0, 1], dtype="i1")
        mask_var.flag_meanings = "land water"

        bd_var = _create_float64(
            dst, "bottom_depth", ("latitude", "longitude"), compress, fill=True
        )
        bd_var[:] = np.asarray(bottom_depth, dtype=np.float64)
        bd_var.units = "meter"
        bd_var.positive = "down"
        bd_var.long_name = "sea floor depth (h), NaN over land"

        if include_time:
            ot_var = dst.createVariable("ocean_time", "f8", ("ocean_time",))
            ot_var[:] = np.asarray(ocean_time, dtype=np.float64)
            for key, value in (ot_attrs or {}).items():
                try:
                    ot_var.setncattr(key, value)
                except Exception:
                    pass

            bs_var = _create_float64(
                dst, "bottom_sigma",
                ("ocean_time", "latitude", "longitude"),
                compress, fill=True,
            )
            bs_var[:] = np.asarray(bottom_sigma, dtype=np.float64)
            bs_var.units = "meter"
            bs_var.positive = "down"
            bs_var.long_name = "depth of the deepest sigma-layer centre"
            bs_var.comment = (
                "computed from h, zeta, s_rho and Cs_r; zeta is float32 in the "
                "raw file, so this derived field is less precise than h"
            )

        dst.title = "ROMS sea-floor depth extracted from a raw daily file"
        dst.source_file = os.path.basename(source_path)
        dst.grid_type = "rectilinear latitude/longitude (separable ROMS RHO grid)"
        dst.original_precision = "float64 for h, longitude and latitude"
        dst.created = time.strftime("%Y-%m-%d %H:%M:%S")
        dst.note = (
            "No horizontal interpolation by default. longitude = lon_rho[0, :], "
            "latitude = lat_rho[:, 0]; h is written value-for-value."
        )
    finally:
        dst.close()

    os.replace(tmp, output_path)


def verify_product(output_path, lon, lat, h, mask, bottom_depth,
                   bottom_sigma=None) -> bool:
    """Read the product back and compare it exactly with the in-memory data."""
    checks = []
    with nc.Dataset(output_path) as ds:
        checks.append(("latitude", np.array_equal(_as_array(ds, "latitude"), lat)))
        checks.append(("longitude", np.array_equal(_as_array(ds, "longitude"), lon)))
        checks.append(("h", np.array_equal(
            _as_array(ds, "h"), np.asarray(h, dtype=np.float64),
            equal_nan=True)))
        checks.append(("mask_rho", np.array_equal(
            _as_array(ds, "mask_rho").astype(np.int8),
            np.asarray(mask, dtype=np.int8))))
        checks.append(("bottom_depth", np.array_equal(
            _as_array(ds, "bottom_depth"),
            np.asarray(bottom_depth, dtype=np.float64), equal_nan=True)))
        if bottom_sigma is not None:
            checks.append(("bottom_sigma", np.array_equal(
                _as_array(ds, "bottom_sigma"),
                np.asarray(bottom_sigma, dtype=np.float64), equal_nan=True)))

    for name, ok in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    return all(ok for _, ok in checks)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="extract_roms_bottom_depth.py",
        description=(
            "Extract ROMS bathymetry h from a raw daily file, preserve float64 "
            "values, and write a latitude/longitude NetCDF product."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/extract_roms_bottom_depth.py -i E:/ROMS/2019/roms_avg_20190101Z12.nc
  python scripts/extract_roms_bottom_depth.py -i <raw> -o <out> --verify
  python scripts/extract_roms_bottom_depth.py -i <raw> --include-sigma-bottom
  python scripts/extract_roms_bottom_depth.py -i <raw> \
      --resolution 0.05 --lon-range 90 134 --lat-range 0 30.5 --method nearest
        """,
    )
    parser.add_argument("-i", "--input", required=True, help="raw ROMS NetCDF file")
    parser.add_argument(
        "-o", "--output", default=None,
        help="output NetCDF (default: <input dir>/roms_bottom_<date>.nc)",
    )
    parser.add_argument(
        "--include-sigma-bottom", action="store_true",
        help="also write bottom_sigma, the deepest sigma-layer centre depth",
    )
    parser.add_argument(
        "--resolution", type=float, default=None,
        help="optional target grid spacing in degrees; default keeps native grid",
    )
    parser.add_argument(
        "--method", choices=("nearest", "bilinear"), default="nearest",
        help="resampling method when --resolution is given (default: nearest)",
    )
    parser.add_argument(
        "--lon-range", nargs=2, type=float, default=None, metavar=("MIN", "MAX"),
        help="explicit target longitude range (only with --resolution)",
    )
    parser.add_argument(
        "--lat-range", nargs=2, type=float, default=None, metavar=("MIN", "MAX"),
        help="explicit target latitude range (only with --resolution)",
    )
    parser.add_argument(
        "--no-compression", action="store_true",
        help="disable zlib compression (compression here is lossless)",
    )
    parser.add_argument(
        "--verify", action="store_true",
        help="read the product back and compare every value",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="print the plan without writing anything",
    )
    return parser


def _default_output(input_path: Path) -> Path:
    stem = input_path.stem
    prefix = "roms_avg_"
    if stem.startswith(prefix):
        stem = stem[len(prefix):]
    return input_path.parent / f"roms_bottom_{stem}.nc"


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.resolution is None and (args.lon_range or args.lat_range):
        print("[ERROR] --lon-range/--lat-range require --resolution")
        return 2

    input_path = Path(args.input)
    if not input_path.is_file():
        print(f"[ERROR] input file not found: {input_path}")
        return 1
    output_path = Path(args.output) if args.output else _default_output(input_path)

    t0 = time.time()
    with nc.Dataset(input_path) as src:
        required = {"h", "lon_rho", "lat_rho", "mask_rho"}
        missing = required - set(src.variables)
        if missing:
            print(f"[ERROR] missing variables: {sorted(missing)}")
            return 1

        h = _as_array(src, "h").astype(np.float64)
        lon2d = _as_array(src, "lon_rho")
        lat2d = _as_array(src, "lat_rho")
        mask = _as_array(src, "mask_rho")
        if h.shape != lon2d.shape or h.shape != lat2d.shape or h.shape != mask.shape:
            print("[ERROR] h/lon_rho/lat_rho/mask_rho shapes differ")
            return 1

        lon, lat = _separable_axes(lon2d, lat2d)
        lon, lat, (h, mask) = _normalize_axes(lon, lat, h, mask)
        lon_src = lon.copy()
        lat_src = lat.copy()
        mask = (mask == 1).astype(np.int8)

        bottom_sigma = None
        ocean_time = ot_attrs = None
        if args.include_sigma_bottom:
            zeta = _as_array(src, "zeta")
            if zeta.ndim == 3:
                zeta = zeta[0]
            if zeta.shape != h.shape:
                print("[ERROR] zeta shape does not match h")
                return 1
            # apply the same axis normalization as h/mask
            if lon2d[0, 0] > lon2d[0, -1]:
                zeta = zeta[:, ::-1]
            if lat2d[0, 0] > lat2d[-1, 0]:
                zeta = zeta[::-1, :]
            bottom_sigma = _bottom_sigma(
                h, zeta,
                _as_array(src, "s_rho"),
                _as_array(src, "Cs_r"),
                float(src.variables["hc"][:]),
            )
            ot = src.variables["ocean_time"]
            raw_time = np.asarray(ot[:], dtype=np.float64)[:1]
            ocean_time = raw_time
            ot_attrs = {k: ot.getncattr(k) for k in ot.ncattrs()
                        if k != "_FillValue"}

    bottom_depth = np.where(mask == 1, h, np.nan).astype(np.float64)

    resampled = args.resolution is not None
    if resampled:
        lon = _target_axis(lon_src, args.resolution, args.lon_range)
        lat = _target_axis(lat_src, args.resolution, args.lat_range)
        if args.method == "nearest":
            h = _nearest_regrid(h, lon_src, lat_src, lon, lat)
            mask = _nearest_regrid(mask, lon_src, lat_src, lon, lat)
        else:
            h = _bilinear_regrid(h, lon_src, lat_src, lon, lat)
            mask = _nearest_regrid(mask, lon_src, lat_src, lon, lat)
        mask = np.where(np.isfinite(mask), mask, 0).astype(np.int8)
        mask = (mask == 1).astype(np.int8)
        bottom_depth = np.where((mask == 1) & np.isfinite(h), h, np.nan)

        if bottom_sigma is not None:
            if args.method == "nearest":
                bottom_sigma = _nearest_regrid(
                    bottom_sigma, lon_src, lat_src, lon, lat)
            else:
                bottom_sigma = _bilinear_regrid(
                    bottom_sigma, lon_src, lat_src, lon, lat)

    if bottom_sigma is not None:
        bottom_sigma = np.where(
            (mask == 1) & np.isfinite(bottom_sigma), bottom_sigma, np.nan
        )[np.newaxis, :, :]

    if args.dry_run:
        print(f"input:  {input_path}")
        print(f"output: {output_path}")
        print(f"grid:   {len(lat)} latitude x {len(lon)} longitude")
        print(f"dtype:  float64 (h, longitude, latitude)")
        print(f"h range: {np.nanmin(h):.6f} .. {np.nanmax(h):.6f} m")
        print(f"water cells: {int(mask.sum())} / {mask.size}")
        if resampled:
            print(f"resampled: {args.method} @ {args.resolution:g} deg")
        if bottom_sigma is not None:
            print("bottom_sigma: included")
        return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_product(
        output_path, lon, lat, h, mask, bottom_depth,
        compress=not args.no_compression,
        source_path=str(input_path),
        ocean_time=ocean_time,
        ot_attrs=ot_attrs,
        bottom_sigma=bottom_sigma,
    )

    print(f"wrote: {output_path}")
    print(f"grid:  {len(lat)} latitude x {len(lon)} longitude")
    print(f"h:     {np.nanmin(h):.6f} .. {np.nanmax(h):.6f} m")
    print(f"water: {int(mask.sum())} / {mask.size}")
    if resampled:
        print(f"resampled: {args.method} @ {args.resolution:g} deg")
        if args.method == "bilinear":
            print("[WARN] bilinear values are interpolated, not original h samples")
    print(f"time:  {time.time() - t0:.1f}s")

    if args.verify:
        ok = verify_product(output_path, lon, lat, h, mask, bottom_depth,
                            bottom_sigma)
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
