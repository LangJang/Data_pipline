#!/usr/bin/env python3
"""
ROMS Sigma-to-Z Depth Level Extractor
======================================
将 ROMS 日平均文件中的地形跟随 S 坐标三维变量插值到固定深度层。

Depth levels (15 levels):
    0        - 表层 (surface)    : 直接取顶部 sigma 层值
    20,40,60,80,100,120,140,160,
    200,250,300,350,400          : 线性插值到固定深度 (13 层)
    -99999   - 底层 (bottom)     : 直接取底部 sigma 层值 (flag value)

索引 0–13 与 CMEMS 的 14 层标准深度一一对应，索引 14 (bottom) 为 ROMS 独有。

Author: Generated for ROMS daily processing
Date: 2026-07-27
"""

import os
import time
import glob
import math
import argparse
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

import numpy as np
import netCDF4 as nc
import xarray as xr
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import distance_transform_edt

from ..constants import (
    COMPRESS_LEVEL,
    GRID_RESOLUTION,
    ROMS_DEPTH_VALUES,
    ROMS_FILL_VALUE,
)
from ..settings import Settings, get_settings

# ============================================================================
# Configuration
# ============================================================================

FILE_PATTERN = "roms_avg_*Z12.nc"
START_DATE = ""   # YYYYMMDD, 留空 "" = 全部
END_DATE   = ""  # YYYYMMDD, 留空 "" = 全部
# 输入/输出目录由 configs/default.yaml 提供 (roms.raw_dir / roms.out_dir)
# ---------------------------------------------------------------------------

# Vtransform=2 depth formula parameter (from file metadata)
HC = 100.0  # critical depth, will be read from file

# Target depth levels: 13 intermediate + surface + bottom = 15 (see constants.py)
TARGET_DEPTHS = [float(d) for d in ROMS_DEPTH_VALUES[1:-1]]
N_INTERP_DEPTHS = len(TARGET_DEPTHS)  # 13
N_TOTAL_DEPTHS = N_INTERP_DEPTHS + 2  # 15: surface + interp + bottom

OUTPUT_DEPTH_VALUES = ROMS_DEPTH_VALUES


# Variables with vertical dimension on s_rho (RHO points) or on specific grids
S_RHO_VARS = {
    'temp': {
        'dims': ('ocean_time', 's_rho', 'eta_rho', 'xi_rho'),
        'grid': 'rho',
        'long_name': 'potential temperature at depth levels',
        'units': 'Celsius',
    },
    'salt': {
        'dims': ('ocean_time', 's_rho', 'eta_rho', 'xi_rho'),
        'grid': 'rho',
        'long_name': 'salinity at depth levels',
        'units': '',
    },
}

S_RHO_U_VARS = {
    'u': {
        'dims': ('ocean_time', 's_rho', 'eta_u', 'xi_u'),
        'grid': 'u',
        'long_name': 'u-momentum component at depth levels',
        'units': 'meter second-1',
    },
}

S_RHO_V_VARS = {
    'v': {
        'dims': ('ocean_time', 's_rho', 'eta_v', 'xi_v'),
        'grid': 'v',
        'long_name': 'v-momentum component at depth levels',
        'units': 'meter second-1',
    },
}

S_W_VARS = {
    'w': {
        'dims': ('ocean_time', 's_w', 'eta_rho', 'xi_rho'),
        'grid': 'rho',  # horizontal grid is RHO, vertical is W
        'long_name': 'vertical momentum component at depth levels',
        'units': 'meter second-1',
    },
}

# All 3D variables to process: dict of var_name -> config
ALL_3D_VARS = {}
ALL_3D_VARS.update(S_RHO_VARS)
ALL_3D_VARS.update(S_RHO_U_VARS)
ALL_3D_VARS.update(S_RHO_V_VARS)
ALL_3D_VARS.update(S_W_VARS)

FILL_VALUE = ROMS_FILL_VALUE

#: Variables written to the tracer product when horizontal regridding is on.
TRACER_VARS = ("temp", "salt", "w")

#: Variables written to the separate flow product when horizontal regridding is on.
FLOW_VARS = ("u", "v")

#: Values at or above this magnitude are ROMS' 1e37 missing sentinel.
MISSING_THRESHOLD = np.float32(1.0e30)

# ============================================================================
# Horizontal regridding
# ============================================================================


@dataclass(frozen=True)
class RegridSpec:
    """Horizontal resampling settings for ROMS products."""

    resolution: float
    lon_range: Optional[Tuple[float, float]] = None
    lat_range: Optional[Tuple[float, float]] = None
    method: str = "bilinear"
    flow_product: bool = True
    min_valid_fraction: float = 0.5


def regrid_spec_from_settings(settings: Settings) -> Optional[RegridSpec]:
    """Return a :class:`RegridSpec` when ``roms.regrid`` is enabled."""
    if not bool(settings.get_in("roms.regrid", False)):
        return None

    lon_range = settings.get_in("grid.lon_range")
    lat_range = settings.get_in("grid.lat_range")
    return RegridSpec(
        resolution=float(settings.get_in("grid.resolution", GRID_RESOLUTION)),
        lon_range=tuple(float(v) for v in lon_range) if lon_range else None,
        lat_range=tuple(float(v) for v in lat_range) if lat_range else None,
        method=str(settings.get_in("roms.method", "bilinear")),
        flow_product=str(settings.get_in("roms.flow_product", "separate")) != "none",
        min_valid_fraction=float(
            settings.get_in("roms.min_valid_fraction", 0.5)
        ),
    )


def _axis_from_range(start, stop, resolution, name: str) -> np.ndarray:
    """Build a uniformly spaced axis that includes both endpoints."""
    start = float(start)
    stop = float(stop)
    resolution = float(resolution)
    if resolution <= 0:
        raise ValueError(f"{name} resolution must be positive, got {resolution}")
    if not stop > start:
        raise ValueError(f"{name} range must be increasing: {start}..{stop}")
    count = int(round((stop - start) / resolution)) + 1
    if count < 2:
        raise ValueError(
            f"{name} range {start}..{stop} is too small for resolution {resolution}"
        )
    return np.linspace(start, stop, count, dtype=np.float64)


def target_axes(lon_src, lat_src, spec: RegridSpec) -> Tuple[np.ndarray, np.ndarray]:
    """Return the regular latitude/longitude axes for the regridded products.

    An explicit ``grid.lon_range`` / ``grid.lat_range`` wins; otherwise the
    source extent is expanded to whole multiples of the target resolution.
    """
    lon_src = np.asarray(lon_src, dtype=np.float64)
    lat_src = np.asarray(lat_src, dtype=np.float64)

    if spec.lon_range is not None:
        lon = _axis_from_range(*spec.lon_range, spec.resolution, "longitude")
    else:
        lon = _axis_from_range(
            math.floor(lon_src.min() / spec.resolution) * spec.resolution,
            math.ceil(lon_src.max() / spec.resolution) * spec.resolution,
            spec.resolution,
            "longitude",
        )

    if spec.lat_range is not None:
        lat = _axis_from_range(*spec.lat_range, spec.resolution, "latitude")
    else:
        lat = _axis_from_range(
            math.floor(lat_src.min() / spec.resolution) * spec.resolution,
            math.ceil(lat_src.max() / spec.resolution) * spec.resolution,
            spec.resolution,
            "latitude",
        )
    return lon, lat


def flow_axes(lon: np.ndarray, lat: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Return the C-grid axes for u (lon midpoints) and v (lat midpoints)."""
    if len(lon) < 2 or len(lat) < 2:
        raise ValueError("target grid needs at least 2 points per axis")
    lon_u = 0.5 * (lon[:-1] + lon[1:])
    lat_v = 0.5 * (lat[:-1] + lat[1:])
    return lon_u, lat_v


def _separable_axes(lon2d, lat2d, name: str) -> Tuple[np.ndarray, np.ndarray]:
    """Extract 1D axes from a rectilinear ROMS lon/lat pair.

    ROMS stores these as 2D arrays, but the regional grid is separable:
    longitude depends only on xi and latitude only on eta.
    """
    lon2d = np.asarray(lon2d, dtype=np.float64)
    lat2d = np.asarray(lat2d, dtype=np.float64)
    if lon2d.ndim != 2 or lat2d.ndim != 2 or lon2d.shape != lat2d.shape:
        raise ValueError(f"{name}: lon/lat must have the same 2D shape")
    lon1d = lon2d[0, :].copy()
    lat1d = lat2d[:, 0].copy()
    if not np.allclose(lon2d, lon1d[np.newaxis, :], atol=1e-6):
        raise ValueError(f"{name}: longitude is not separable along xi")
    if not np.allclose(lat2d, lat1d[:, np.newaxis], atol=1e-6):
        raise ValueError(f"{name}: latitude is not separable along eta")
    if np.any(np.diff(lon1d) <= 0) or np.any(np.diff(lat1d) <= 0):
        raise ValueError(f"{name}: source axes must be strictly increasing")
    return lon1d, lat1d


def _valid_mask(data, mask=None) -> np.ndarray:
    """Finite, non-sentinel samples; optionally intersect with a ROMS mask."""
    valid = np.isfinite(data) & (np.abs(data) < MISSING_THRESHOLD)
    if mask is not None:
        valid &= np.asarray(mask) == 1
    return valid


def _nearest_fill(data: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Fill invalid cells from the nearest valid cell (bilinear stencil aid)."""
    if valid.all() or not valid.any():
        return data
    invalid = ~valid
    indices = distance_transform_edt(
        invalid, return_distances=False, return_indices=True
    )
    return data[tuple(indices)]


def bilinear_regrid(
    data,
    lon_src,
    lat_src,
    lon_dst,
    lat_dst,
    mask=None,
    min_valid_fraction: float = 0.5,
) -> np.ndarray:
    """Bilinearly resample a ``(lat, lon)`` field onto a regular target grid.

    Missing source samples (NaN or the ROMS 1e37 sentinel) are excluded from the
    valid fraction. A target cell is kept only when the interpolated valid
    fraction is at least ``min_valid_fraction``.
    """
    data = np.asarray(data, dtype=np.float32)
    lon_src = np.asarray(lon_src, dtype=np.float64)
    lat_src = np.asarray(lat_src, dtype=np.float64)
    lon_dst = np.asarray(lon_dst, dtype=np.float64)
    lat_dst = np.asarray(lat_dst, dtype=np.float64)

    if data.shape != (len(lat_src), len(lon_src)):
        raise ValueError(
            f"data shape {data.shape} does not match "
            f"(lat={len(lat_src)}, lon={len(lon_src)})"
        )

    valid = _valid_mask(data, mask)
    out = np.full((len(lat_dst), len(lon_dst)), np.nan, dtype=np.float32)
    if not valid.any():
        return out

    work = np.where(valid, data, np.nan)
    filled = _nearest_fill(work, valid)

    interpolator = RegularGridInterpolator(
        (lat_src, lon_src),
        filled,
        method="linear",
        bounds_error=False,
        fill_value=np.nan,
    )
    lon_grid, lat_grid = np.meshgrid(lon_dst, lat_dst)
    points = np.column_stack((lat_grid.ravel(), lon_grid.ravel()))
    values = interpolator(points).reshape(lat_grid.shape)

    if min_valid_fraction > 0:
        fraction_interpolator = RegularGridInterpolator(
            (lat_src, lon_src),
            valid.astype(np.float32),
            method="linear",
            bounds_error=False,
            fill_value=0.0,
        )
        fraction = fraction_interpolator(points).reshape(lat_grid.shape)
        values = np.where(fraction >= float(min_valid_fraction), values, np.nan)

    return values.astype(np.float32)


def regrid_levels(
    layers,
    lon_src,
    lat_src,
    lon_dst,
    lat_dst,
    mask,
    min_valid_fraction: float = 0.5,
) -> np.ndarray:
    """Apply :func:`bilinear_regrid` to every depth level of a 3D stack."""
    layers = np.asarray(layers, dtype=np.float32)
    out = np.full(
        (layers.shape[0], len(lat_dst), len(lon_dst)),
        np.nan,
        dtype=np.float32,
    )
    for level in range(layers.shape[0]):
        out[level] = bilinear_regrid(
            layers[level],
            lon_src,
            lat_src,
            lon_dst,
            lat_dst,
            mask=mask,
            min_valid_fraction=min_valid_fraction,
        )
    return out


def _valid_fraction(
    valid,
    lon_src,
    lat_src,
    lon_dst,
    lat_dst,
) -> np.ndarray:
    lon_grid, lat_grid = np.meshgrid(
        np.asarray(lon_dst, dtype=np.float64),
        np.asarray(lat_dst, dtype=np.float64),
    )
    points = np.column_stack((lat_grid.ravel(), lon_grid.ravel()))
    interpolator = RegularGridInterpolator(
        (np.asarray(lat_src, dtype=np.float64),
         np.asarray(lon_src, dtype=np.float64)),
        np.asarray(valid, dtype=np.float32),
        method="linear",
        bounds_error=False,
        fill_value=0.0,
    )
    return interpolator(points).reshape(lat_grid.shape)


def regrid_mask(
    mask,
    lon_src,
    lat_src,
    lon_dst,
    lat_dst,
    min_valid_fraction: float = 0.5,
) -> np.ndarray:
    """Resample a 0/1 mask by majority of the interpolated valid fraction."""
    fraction = _valid_fraction(
        np.asarray(mask) == 1, lon_src, lat_src, lon_dst, lat_dst
    )
    return (fraction >= float(min_valid_fraction)).astype(np.int8)


def regrid_static(
    data,
    mask,
    lon_src,
    lat_src,
    lon_dst,
    lat_dst,
    min_valid_fraction: float = 0.5,
) -> np.ndarray:
    """Resample a static 2D field such as ``h`` or ``bottom_depth``."""
    return bilinear_regrid(
        data,
        lon_src,
        lat_src,
        lon_dst,
        lat_dst,
        mask=mask,
        min_valid_fraction=min_valid_fraction,
    )


# ============================================================================
# Depth computation
# ============================================================================


def compute_depth_field(zeta, h, s, Cs, hc):
    """
    Compute 3D depth field on the given grid.

    Vtransform=2 formula:
        z(σ) = ζ + (ζ + h) * (hc*σ + h*Cs(σ)) / (hc + h)

    Parameters
    ----------
    zeta : ndarray (ny, nx)
        Free-surface elevation.
    h : ndarray (ny, nx)
        Bathymetry (positive down).
    s : ndarray (ns,)
        S-coordinate values.
    Cs : ndarray (ns,)
        S-coordinate stretching curve.
    hc : float
        Critical depth parameter.

    Returns
    -------
    z : ndarray (ns, ny, nx)
        Depth at each sigma layer (negative values, 0 at surface).
    """
    ns = len(s)
    ny, nx = h.shape

    # Broadcast: (ns, ny, nx)
    s_3d = s[:, np.newaxis, np.newaxis]  # (ns, 1, 1)
    Cs_3d = Cs[:, np.newaxis, np.newaxis]  # (ns, 1, 1)
    h_3d = h[np.newaxis, :, :]  # (1, ny, nx)
    zeta_3d = zeta[np.newaxis, :, :]  # (1, ny, nx)

    numerator = hc * s_3d + h_3d * Cs_3d
    denominator = hc + h_3d
    S = numerator / denominator

    z = zeta_3d + (zeta_3d + h_3d) * S
    return z.astype(np.float32)


def compute_h_uv(h):
    """
    Compute bathymetry at U and V points by averaging adjacent RHO points.

    Parameters
    ----------
    h : ndarray (eta_rho, xi_rho)
        Bathymetry at RHO points.

    Returns
    -------
    h_u : ndarray (eta_u, xi_u)
    h_v : ndarray (eta_v, xi_v)
    """
    h_u = 0.5 * (h[:, :-1] + h[:, 1:])  # (eta_rho, xi_rho-1) = (eta_u, xi_u)
    h_v = 0.5 * (h[:-1, :] + h[1:, :])  # (eta_rho-1, xi_rho) = (eta_v, xi_v)
    return h_u, h_v


def compute_zeta_uv(zeta):
    """Compute free-surface at U and V points."""
    zeta_u = 0.5 * (zeta[:, :-1] + zeta[:, 1:])
    zeta_v = 0.5 * (zeta[:-1, :] + zeta[1:, :])
    return zeta_u, zeta_v


# ============================================================================
# Vectorized interpolation
# ============================================================================


def interp_to_depth_levels(data_3d, z_3d, h_2d, mask_2d, fill_value=FILL_VALUE):
    """
    Vertically interpolate 3D sigma-coordinate field to fixed depth levels
    using vectorized numpy operations.

    Parameters
    ----------
    data_3d : ndarray (ns, ny, nx), float32
        Field values on sigma layers.
    z_3d : ndarray (ns, ny, nx), float32
        Depth at each sigma layer (negative values).
    h_2d : ndarray (ny, nx), float32
        Bathymetry (positive down).
    mask_2d : ndarray (ny, nx)
        Land-sea mask (1=water, 0=land).

    Returns
    -------
    result : ndarray (15, ny, nx), float32
        Field values at output depth levels.
    """
    ns, ny, nx = data_3d.shape
    n_out = N_TOTAL_DEPTHS  # 15

    # Output array, filled initially
    result = np.full((n_out, ny, nx), fill_value, dtype=np.float32)

    # Water mask
    water = (mask_2d == 1)

    # --- Layer 0: Surface (top sigma layer) ---
    result[0, :, :] = np.where(water, data_3d[0, :, :], fill_value)

    # --- Layer 15: Bottom (bottom sigma layer) ---
    result[-1, :, :] = np.where(water, data_3d[-1, :, :], fill_value)

    # --- Layers 1-14: Interpolated fixed depths ---
    for i_depth, target_m in enumerate(TARGET_DEPTHS):
        target_z = -target_m  # convert to negative depth (e.g., -20.0)
        out_idx = i_depth + 1  # output layer index

        # Valid points: water AND deep enough (h >= target depth)
        # h is positive down, so h >= target_m means water deep enough
        valid = water & (h_2d >= target_m)

        if not np.any(valid):
            continue

        # Find bracketing sigma layers for each horizontal point
        # z_3d is sorted surface→bottom (z=0 at surface, z=-h at bottom)
        # Target z is negative (e.g., -20). We need z_3d[k] <= target_z < z_3d[k-1]
        # "below" means the layer is at or below the target depth
        below = z_3d <= target_z  # (ns, ny, nx)

        # k_below: first (topmost) layer at or below target depth
        # argmax on boolean: first True occurrence
        k_below = np.argmax(below, axis=0).astype(np.int32)  # (ny, nx)

        # k_above: layer just above target depth
        k_above = np.maximum(k_below - 1, 0)  # (ny, nx)

        # Handle case where target is above all layers (shouldn't happen for valid points)
        # or below the deepest layer (shouldn't happen due to valid filter)
        # But k_below could be 0 for points where z[0] <= target_z already
        # (target shallower than top sigma layer — surface layer case)
        j_idx = np.arange(ny)[:, np.newaxis]  # (ny, 1)
        i_idx = np.arange(nx)[np.newaxis, :]  # (1, nx)

        z_below = z_3d[k_below, j_idx, i_idx]  # (ny, nx)
        z_above = z_3d[k_above, j_idx, i_idx]  # (ny, nx)

        data_below = data_3d[k_below, j_idx, i_idx]  # (ny, nx)
        data_above = data_3d[k_above, j_idx, i_idx]  # (ny, nx)

        # Interpolation weight
        dz = z_above - z_below  # positive (z_above > z_below, since above is shallower/more positive)
        # Avoid division by zero
        with np.errstate(divide='ignore', invalid='ignore'):
            weight = np.where(
                (valid) & (np.abs(dz) > 1e-10),
                (target_z - z_below) / dz,
                0.0,
            )

        # Linear interpolation: value = data_below + weight * (data_above - data_below)
        interp_val = data_below + weight * (data_above - data_below)

        # Mask invalid points
        interp_val = np.where(valid, interp_val, fill_value)

        # Handle points where k_above == k_below (same layer, use that layer value)
        same_layer = (k_above == k_below) & valid
        interp_val = np.where(same_layer, data_above, interp_val)

        result[out_idx, :, :] = interp_val

    return result


# ============================================================================
# File processing
# ============================================================================


def process_file(input_path, output_path):
    """Process a single ROMS average file."""
    t_start = time.time()

    with nc.Dataset(input_path, 'r') as src:
        # --- Read essential fields ---
        h = src.variables['h'][:].astype(np.float32)
        mask_rho = src.variables['mask_rho'][:].astype(np.int32)
        zeta = src.variables['zeta'][0, :, :].astype(np.float32)  # (eta_rho, xi_rho)
        Cs_r = src.variables['Cs_r'][:].astype(np.float32)
        Cs_w = src.variables['Cs_w'][:].astype(np.float32)
        s_rho = src.variables['s_rho'][:].astype(np.float32)
        s_w = src.variables['s_w'][:].astype(np.float32)
        hc = float(src.variables['hc'][:])

        # --- 统一垂向顺序为「表层在前」 ---
        # ROMS 文件里的 s_rho 是负数、由深到浅递增（-0.99 → -0.01），但
        # interp_to_depth_levels 假定 data_3d[0] 是表层、z_3d 由浅到深递减。
        # 若不翻转，第 0 层会取到底层值、所有插值层都退化成同一个值。
        # 翻转 s/Cs 的同时，下方每个 3D 变量也要同步翻转（data[::-1]）。
        flip_vertical = bool(s_rho[0] < s_rho[-1])
        if flip_vertical:
            s_rho = s_rho[::-1].copy()
            Cs_r = Cs_r[::-1].copy()
            s_w = s_w[::-1].copy()
            Cs_w = Cs_w[::-1].copy()

        # Read masks for U, V points
        mask_u = src.variables['mask_u'][:].astype(np.int32)
        mask_v = src.variables['mask_v'][:].astype(np.int32)

        # --- Compute 3D depth fields ---
        # RHO grid depth (for temp, salt)
        z_rho = compute_depth_field(zeta, h, s_rho, Cs_r, hc)  # (45, eta_rho, xi_rho)

        # W grid depth (for w on RHO horizontal grid but W vertical)
        z_w = compute_depth_field(zeta, h, s_w, Cs_w, hc)  # (46, eta_rho, xi_rho)

        # U/V grid depth
        h_u, h_v = compute_h_uv(h)
        zeta_u, zeta_v = compute_zeta_uv(zeta)
        z_u = compute_depth_field(zeta_u, h_u, s_rho, Cs_r, hc)  # (45, eta_u, xi_u)
        z_v = compute_depth_field(zeta_v, h_v, s_rho, Cs_r, hc)  # (45, eta_v, xi_v)

        # --- Create output file (atomic: write to temp, rename on success) ---
        tmp_path = output_path + '.tmp'
        dst = nc.Dataset(tmp_path, 'w', format='NETCDF3_64BIT_OFFSET')

        # Minimal global attributes
        for attr in ['file', 'format', 'Conventions', 'type', 'title',
                     'grd_file', 'git_url', 'git_rev', 'svn_url',
                     'NLM_TADV', 'NLM_LBC']:
            if attr in src.ncattrs():
                dst.setncattr(attr, src.getncattr(attr))
        dst.setncattr(
            'history',
            f'{datetime.now().strftime("%Y-%m-%d %H:%M:%S")} '
            f'sigma-to-z depth interpolation by depth_interp.py; '
            f'depth-level variables plus zeta retained',
        )
        dst.setncattr('depth_levels', 'surface, ' + ', '.join(
            [f'{d}m' for d in TARGET_DEPTHS]) + ', bottom')
        dst.setncattr('depth_interpolation', 'linear')
        dst.setncattr('note', 'Depth-level variables plus zeta are included. '
                      'For ubar, vbar, static grids and scalars, refer to the '
                      'original ROMS avg files.')

        # --- Create only necessary dimensions ---
        # Spatial dims needed by the 3D processed variables
        dim_map = {
            'ocean_time': None,  # unlimited
            'xi_rho': len(src.dimensions['xi_rho']),
            'eta_rho': len(src.dimensions['eta_rho']),
            'xi_u': len(src.dimensions['xi_u']),
            'eta_u': len(src.dimensions['eta_u']),
            'xi_v': len(src.dimensions['xi_v']),
            'eta_v': len(src.dimensions['eta_v']),
        }
        for dim_name, dim_size in dim_map.items():
            dst.createDimension(dim_name, dim_size)
        # New depth dimension (replaces s_rho/s_w)
        dst.createDimension('depth', N_TOTAL_DEPTHS)

        # --- Write depth coordinate variable ---
        depth_var = dst.createVariable('depth', 'f4', ('depth',))
        depth_var.long_name = 'target depth level'
        depth_var.units = 'meter'
        depth_var.positive = 'down'
        depth_var.flag_values = '-99999'
        depth_var.flag_meanings = 'bottom_layer_variable_depth'
        depth_var.comment = (
            'Depth levels: 0=surface (top sigma layer), '
            '20-400m=linearly interpolated, '
            '-99999=bottom (deepest sigma layer, depth varies spatially)'
        )
        depth_var[:] = OUTPUT_DEPTH_VALUES

        # --- Copy ocean_time ---
        ot = src.variables['ocean_time']
        dst_ot = dst.createVariable('ocean_time', ot.datatype, ('ocean_time',))
        for attr in ot.ncattrs():
            if attr != '_FillValue':
                try: dst_ot.setncattr(attr, ot.getncattr(attr))
                except Exception: pass
        dst_ot[:] = ot[:]

        # --- Copy free-surface zeta (2D, native RHO grid; first time record) ---
        if 'zeta' in src.variables:
            zsrc = src.variables['zeta']
            zvar = dst.createVariable(
                'zeta', 'f4', ('ocean_time', 'eta_rho', 'xi_rho'),
                fill_value=np.float32(ROMS_FILL_VALUE),
            )
            for attr in zsrc.ncattrs():
                if attr != '_FillValue':
                    try:
                        zvar.setncattr(attr, zsrc.getncattr(attr))
                    except Exception:
                        pass
            zvar.time = 'ocean_time'
            zvar[:] = zsrc[0:1, :, :]
            print(f'  zeta written (shape={zsrc[0:1, :, :].shape})')

        # --- Copy georeferencing variables (lon/lat + mask for spatial plotting) ---
        geo_vars = {
            'lon_rho':  ('eta_rho', 'xi_rho'),
            'lat_rho':  ('eta_rho', 'xi_rho'),
            'lon_u':    ('eta_u',   'xi_u'),
            'lat_u':    ('eta_u',   'xi_u'),
            'lon_v':    ('eta_v',   'xi_v'),
            'lat_v':    ('eta_v',   'xi_v'),
            'mask_rho': ('eta_rho', 'xi_rho'),
            'mask_u':   ('eta_u',   'xi_u'),
            'mask_v':   ('eta_v',   'xi_v'),
        }
        for gname, gdims in geo_vars.items():
            gv = src.variables[gname]
            dvar = dst.createVariable(gname, gv.datatype, gdims)
            for attr in gv.ncattrs():
                if attr != '_FillValue':
                    try: dvar.setncattr(attr, gv.getncattr(attr))
                    except Exception: pass
            dvar[:] = gv[:]

        # --- 底层水深（静态 2D，用于与 CMEMS 的 bottom_depth 对齐）---------
        # 第 15 层（底层）在 depth 坐标里只有 -99999 标记，真实水深由这里给出。
        # 陆地点（mask=0）写 NaN。
        bottom_fields = (
            ('bottom_depth',   h,   mask_rho, ('eta_rho', 'xi_rho')),
            ('bottom_depth_u', h_u, mask_u,   ('eta_u',   'xi_u')),
            ('bottom_depth_v', h_v, mask_v,   ('eta_v',   'xi_v')),
        )
        for name, h_field, mask_field, bdims in bottom_fields:
            bottom = np.where(mask_field == 1, h_field, np.nan).astype(np.float32)
            bvar = dst.createVariable(name, 'f4', bdims,
                                      fill_value=np.float32(np.nan))
            bvar.long_name = 'sea floor depth (bathymetry) at this grid point'
            bvar.units = 'meter'
            bvar.positive = 'down'
            bvar.comment = (
                'time-invariant. NaN over land. Note: the deepest sigma layer '
                'centre sits slightly above this value (z(s_rho_min) ~ -0.93*h).'
            )
            bvar[:] = bottom

        # --- Process 3D variables (only these are written) ---
        for var_name, var_cfg in ALL_3D_VARS.items():
            if var_name not in src.variables:
                print(f'  WARNING: {var_name} not found in file, skipping')
                continue

            print(f'  Processing {var_name}...', end=' ', flush=True)

            sv = src.variables[var_name]
            data = sv[0, :, :, :].astype(np.float32)  # (ns, ny, nx)
            if flip_vertical:
                data = data[::-1, :, :].copy()        # 与 s/Cs 的翻转保持一致

            grid = var_cfg['grid']
            if var_name == 'w':
                z_field = z_w
                h_field = h
                mask_field = mask_rho
            elif grid == 'rho':
                z_field = z_rho
                h_field = h
                mask_field = mask_rho
            elif grid == 'u':
                z_field = z_u
                h_field = h_u
                mask_field = mask_u
            elif grid == 'v':
                z_field = z_v
                h_field = h_v
                mask_field = mask_v
            else:
                raise ValueError(f'Unknown grid: {grid}')

            interp_data = interp_to_depth_levels(
                data, z_field, h_field, mask_field
            )  # (16, ny, nx)

            # Add ocean_time dimension back: (1, 16, ny, nx)
            interp_data = interp_data[np.newaxis, :, :, :]

            # Create output variable
            out_dims = ('ocean_time', 'depth') + var_cfg['dims'][2:]
            dst_var = dst.createVariable(
                var_name, 'f4', out_dims, fill_value=FILL_VALUE
            )
            dst_var.long_name = var_cfg['long_name']
            if var_cfg['units']:
                dst_var.units = var_cfg['units']
            dst_var.coordinates = sv.getncattr('coordinates') if hasattr(sv, 'coordinates') else ''
            dst_var.time = 'ocean_time'
            dst_var.grid = sv.getncattr('grid') if hasattr(sv, 'grid') else ''
            dst_var.location = sv.getncattr('location') if hasattr(sv, 'location') else ''
            dst_var.cell_methods = 'depth: linear_interpolation'
            dst_var.field = sv.getncattr('field') if hasattr(sv, 'field') else ''

            dst_var[:] = interp_data

            print(f'done (shape={interp_data.shape})')

        dst.close()

    # Atomically rename temp file to final output
    if os.path.exists(output_path):
        os.remove(output_path)
    os.rename(tmp_path, output_path)

    elapsed = time.time() - t_start
    fname = os.path.basename(input_path)
    print(f'  -> {fname} processed in {elapsed:.1f}s')


# ============================================================================
# Regridded products (tracer + flow)
# ============================================================================


def _read_ocean_time(src):
    var = src.variables["ocean_time"]
    values = np.asarray(var[:], dtype=np.float64)
    attrs = {name: var.getncattr(name) for name in var.ncattrs()
             if name != "_FillValue"}
    return values, attrs


def _float_encoding(names, complevel=COMPRESS_LEVEL):
    return {
        name: {
            "zlib": True,
            "complevel": int(complevel),
            "shuffle": True,
            "dtype": "float32",
            "_FillValue": np.float32(ROMS_FILL_VALUE),
        }
        for name in names
    }


def _depth_coord_attrs():
    return {
        "long_name": "target depth level",
        "units": "meter",
        "positive": "down",
        "flag_values": "-99999",
        "flag_meanings": "bottom_layer_variable_depth",
        "comment": (
            "Depth levels: 0=surface (top sigma layer), "
            "20-400m=linearly interpolated, "
            "-99999=bottom (deepest sigma layer, depth varies spatially)"
        ),
    }


def _target_attrs(spec: RegridSpec, source_path: str, product: str):
    return {
        "title": f"ROMS {product} product regridded to {spec.resolution:g} degrees",
        "source_file": os.path.basename(source_path),
        "regrid_method": spec.method,
        "target_resolution": f"{spec.resolution:g}",
        "target_lon_range": "%.6f,%.6f" % (spec.lon_range if spec.lon_range
                                           else (float("nan"), float("nan"))),
        "target_lat_range": "%.6f,%.6f" % (spec.lat_range if spec.lat_range
                                           else (float("nan"), float("nan"))),
        "history": (
            f'{datetime.now().strftime("%Y-%m-%d %H:%M:%S")} '
            "sigma-to-z depth interpolation + horizontal bilinear regridding"
        ),
    }


def _write_tracer(output_path, spec, tracer_data, lon, lat,
                  bottom_depth, mask, ocean_time, ot_attrs, source_path,
                  zeta=None):
    """Write the regular-grid tracer product (temp, salt, w, zeta)."""
    output_path = str(output_path)
    variables = {
        name: (("ocean_time", "depth", "latitude", "longitude"),
               np.asarray(array, dtype=np.float32)[np.newaxis, ...])
        for name, array in tracer_data.items()
    }
    ds = xr.Dataset(
        variables,
        coords={
            "ocean_time": ("ocean_time", ocean_time, ot_attrs),
            "depth": ("depth", ROMS_DEPTH_VALUES.astype(np.float32),
                      _depth_coord_attrs()),
            "latitude": ("latitude", np.asarray(lat, dtype=np.float64),
                         {"units": "degrees_north", "axis": "Y"}),
            "longitude": ("longitude", np.asarray(lon, dtype=np.float64),
                          {"units": "degrees_east", "axis": "X"}),
        },
    )
    ds["bottom_depth"] = (
        ("latitude", "longitude"),
        np.asarray(bottom_depth, dtype=np.float32),
        {"units": "meter", "positive": "down",
         "long_name": "bilinearly regridded sea floor depth"},
    )
    ds["mask_rho"] = (
        ("latitude", "longitude"),
        np.asarray(mask, dtype=np.int8),
        {"long_name": "regridded land-sea mask (1=water)"},
    )
    if zeta is not None:
        ds["zeta"] = (
            ("ocean_time", "latitude", "longitude"),
            np.asarray(zeta, dtype=np.float32)[np.newaxis, ...],
            {"long_name": "free-surface",
             "standard_name": "sea_surface_height_above_geopotential_datum",
             "units": "meter",
             "time": "ocean_time",
             "comment": "bilinearly regridded onto the tracer grid"},
        )
    ds.attrs = _target_attrs(spec, source_path, "tracer")

    float_names = list(tracer_data) + ["bottom_depth"]
    if zeta is not None:
        float_names.append("zeta")
    encoding = _float_encoding(float_names)
    encoding["ocean_time"] = {"dtype": "float64"}
    tmp = output_path + ".tmp"
    ds.to_netcdf(tmp, format="NETCDF4", engine="netcdf4",
                 unlimited_dims=["ocean_time"], encoding=encoding)
    ds.close()
    os.replace(tmp, output_path)
    return output_path


def _write_flow(output_path, spec, flow_data, lon_u, lat_v, lon, lat,
                bottom_depth_u, bottom_depth_v, mask_u, mask_v,
                ocean_time, ot_attrs, source_path):
    """Write the separate C-grid flow product (u, v)."""
    output_path = str(output_path)
    u = np.asarray(flow_data["u"], dtype=np.float32)
    v = np.asarray(flow_data["v"], dtype=np.float32)
    if u.ndim != 3 or v.ndim != 3:
        raise ValueError("flow arrays must be (depth, eta, xi)")

    ny, nx_u = u.shape[1], u.shape[2]
    ny_v, nx = v.shape[1], v.shape[2]
    lon = np.asarray(lon, dtype=np.float64)
    lat = np.asarray(lat, dtype=np.float64)
    lon_u = np.asarray(lon_u, dtype=np.float64)
    lat_v = np.asarray(lat_v, dtype=np.float64)

    ds = xr.Dataset(
        {
            "u": (("ocean_time", "depth", "eta", "xi_u"),
                  u[np.newaxis, ...]),
            "v": (("ocean_time", "depth", "eta_v", "xi"),
                  v[np.newaxis, ...]),
        },
        coords={
            "ocean_time": ("ocean_time", ocean_time, ot_attrs),
            "depth": ("depth", ROMS_DEPTH_VALUES.astype(np.float32),
                      _depth_coord_attrs()),
            "x_u": ("xi_u", np.arange(nx_u, dtype=np.int32),
                    {"long_name": "u-grid x index"}),
            "y": ("eta", np.arange(ny, dtype=np.int32),
                  {"long_name": "tracer-grid y index"}),
            "x": ("xi", np.arange(nx, dtype=np.int32),
                  {"long_name": "tracer-grid x index"}),
            "y_v": ("eta_v", np.arange(ny_v, dtype=np.int32),
                    {"long_name": "v-grid y index"}),
        },
    )
    ds["lon_u"] = (
        ("eta", "xi_u"),
        np.broadcast_to(lon_u[np.newaxis, :], (ny, nx_u)).astype(np.float64),
        {"units": "degrees_east", "long_name": "longitude of u points"},
    )
    ds["lat_u"] = (
        ("eta", "xi_u"),
        np.broadcast_to(lat[:, np.newaxis], (ny, nx_u)).astype(np.float64),
        {"units": "degrees_north", "long_name": "latitude of u points"},
    )
    ds["lon_v"] = (
        ("eta_v", "xi"),
        np.broadcast_to(lon[np.newaxis, :], (ny_v, nx)).astype(np.float64),
        {"units": "degrees_east", "long_name": "longitude of v points"},
    )
    ds["lat_v"] = (
        ("eta_v", "xi"),
        np.broadcast_to(lat_v[:, np.newaxis], (ny_v, nx)).astype(np.float64),
        {"units": "degrees_north", "long_name": "latitude of v points"},
    )
    ds["bottom_depth_u"] = (
        ("eta", "xi_u"), np.asarray(bottom_depth_u, dtype=np.float32),
        {"units": "meter", "positive": "down"},
    )
    ds["bottom_depth_v"] = (
        ("eta_v", "xi"), np.asarray(bottom_depth_v, dtype=np.float32),
        {"units": "meter", "positive": "down"},
    )
    ds["mask_u"] = (
        ("eta", "xi_u"), np.asarray(mask_u, dtype=np.int8),
        {"long_name": "regridded u-grid mask (1=water)"},
    )
    ds["mask_v"] = (
        ("eta_v", "xi"), np.asarray(mask_v, dtype=np.int8),
        {"long_name": "regridded v-grid mask (1=water)"},
    )
    ds["u"].attrs = {
        "long_name": "u-momentum component at depth levels",
        "units": "meter second-1",
        "grid": "u",
    }
    ds["v"].attrs = {
        "long_name": "v-momentum component at depth levels",
        "units": "meter second-1",
        "grid": "v",
    }
    ds.attrs = _target_attrs(spec, source_path, "flow")
    ds.attrs["grid_type"] = "arakawa-c staggered (u at xi_u, v at eta_v)"

    encoding = _float_encoding(["u", "v", "bottom_depth_u", "bottom_depth_v"])
    encoding["ocean_time"] = {"dtype": "float64"}
    for name in ("lon_u", "lat_u", "lon_v", "lat_v"):
        encoding[name] = {
            "zlib": True,
            "complevel": int(COMPRESS_LEVEL),
            "shuffle": True,
            "dtype": "float64",
        }
    tmp = output_path + ".tmp"
    ds.to_netcdf(tmp, format="NETCDF4", engine="netcdf4",
                 unlimited_dims=["ocean_time"], encoding=encoding)
    ds.close()
    os.replace(tmp, output_path)
    return output_path


def process_file_regrid(input_path, tracer_path, flow_path, spec: RegridSpec):
    """Process one ROMS file into a tracer product and a separate flow product."""
    t_start = time.time()

    with nc.Dataset(input_path, "r") as src:
        h = src.variables["h"][:].astype(np.float32)
        mask_rho = src.variables["mask_rho"][:].astype(np.int32)
        mask_u = src.variables["mask_u"][:].astype(np.int32)
        mask_v = src.variables["mask_v"][:].astype(np.int32)
        zeta = src.variables["zeta"][0, :, :].astype(np.float32)
        Cs_r = src.variables["Cs_r"][:].astype(np.float32)
        Cs_w = src.variables["Cs_w"][:].astype(np.float32)
        s_rho = src.variables["s_rho"][:].astype(np.float32)
        s_w = src.variables["s_w"][:].astype(np.float32)
        hc = float(src.variables["hc"][:])

        flip_vertical = bool(s_rho[0] < s_rho[-1])
        if flip_vertical:
            s_rho = s_rho[::-1].copy()
            Cs_r = Cs_r[::-1].copy()
            s_w = s_w[::-1].copy()
            Cs_w = Cs_w[::-1].copy()

        lon_rho, lat_rho = _separable_axes(
            src.variables["lon_rho"][:], src.variables["lat_rho"][:], "rho"
        )
        lon_u_src, lat_u_src = _separable_axes(
            src.variables["lon_u"][:], src.variables["lat_u"][:], "u"
        )
        lon_v_src, lat_v_src = _separable_axes(
            src.variables["lon_v"][:], src.variables["lat_v"][:], "v"
        )

        lon_t, lat_t = target_axes(lon_rho, lat_rho, spec)
        lon_u_t, lat_v_t = flow_axes(lon_t, lat_t)

        if not (lon_t[-1] >= lon_rho[0] and lon_t[0] <= lon_rho[-1]
                and lat_t[-1] >= lat_rho[0] and lat_t[0] <= lat_rho[-1]):
            raise ValueError("target grid does not overlap the ROMS source grid")

        z_rho = compute_depth_field(zeta, h, s_rho, Cs_r, hc)
        z_w = compute_depth_field(zeta, h, s_w, Cs_w, hc)
        h_u, h_v = compute_h_uv(h)
        zeta_u, zeta_v = compute_zeta_uv(zeta)
        z_u = compute_depth_field(zeta_u, h_u, s_rho, Cs_r, hc)
        z_v = compute_depth_field(zeta_v, h_v, s_rho, Cs_r, hc)

        bottom_t = regrid_static(
            h, mask_rho, lon_rho, lat_rho, lon_t, lat_t,
            spec.min_valid_fraction,
        )
        mask_t = regrid_mask(
            mask_rho, lon_rho, lat_rho, lon_t, lat_t,
            spec.min_valid_fraction,
        )
        print("  Regridding zeta...", end=" ", flush=True)
        zeta_t = regrid_static(
            zeta, mask_rho, lon_rho, lat_rho, lon_t, lat_t,
            spec.min_valid_fraction,
        )
        print(f"done {zeta_t.shape}")

        tracer_data = {}
        for var_name in TRACER_VARS:
            if var_name not in src.variables:
                print(f"  WARNING: {var_name} not found in file, skipping")
                continue
            sv = src.variables[var_name]
            data = sv[0, :, :, :].astype(np.float32)
            if flip_vertical:
                data = data[::-1, :, :].copy()
            print(f"  Regridding {var_name}...", end=" ", flush=True)
            layers = interp_to_depth_levels(
                data,
                z_w if var_name == "w" else z_rho,
                h,
                mask_rho,
            )
            tracer_data[var_name] = regrid_levels(
                layers, lon_rho, lat_rho, lon_t, lat_t, mask_rho,
                spec.min_valid_fraction,
            )
            print(f"done {tracer_data[var_name].shape}")

        flow_data = {}
        if flow_path is not None:
            bottom_u_t = regrid_static(
                h_u, mask_u, lon_u_src, lat_u_src, lon_u_t, lat_t,
                spec.min_valid_fraction,
            )
            bottom_v_t = regrid_static(
                h_v, mask_v, lon_v_src, lat_v_src, lon_t, lat_v_t,
                spec.min_valid_fraction,
            )
            mask_u_t = regrid_mask(
                mask_u, lon_u_src, lat_u_src, lon_u_t, lat_t,
                spec.min_valid_fraction,
            )
            mask_v_t = regrid_mask(
                mask_v, lon_v_src, lat_v_src, lon_t, lat_v_t,
                spec.min_valid_fraction,
            )

            for var_name in FLOW_VARS:
                if var_name not in src.variables:
                    print(f"  WARNING: {var_name} not found in file, skipping")
                    continue
                sv = src.variables[var_name]
                data = sv[0, :, :, :].astype(np.float32)
                if flip_vertical:
                    data = data[::-1, :, :].copy()
                print(f"  Regridding {var_name}...", end=" ", flush=True)
                if var_name == "u":
                    layers = interp_to_depth_levels(data, z_u, h_u, mask_u)
                    regridded = regrid_levels(
                        layers, lon_u_src, lat_u_src, lon_u_t, lat_t, mask_u,
                        spec.min_valid_fraction,
                    )
                else:
                    layers = interp_to_depth_levels(data, z_v, h_v, mask_v)
                    regridded = regrid_levels(
                        layers, lon_v_src, lat_v_src, lon_t, lat_v_t, mask_v,
                        spec.min_valid_fraction,
                    )
                flow_data[var_name] = regridded
                print(f"done {regridded.shape}")

        ocean_time, ot_attrs = _read_ocean_time(src)

        if not tracer_data:
            raise ValueError(f"{input_path}: no tracer variables found")
        _write_tracer(
            tracer_path, spec, tracer_data, lon_t, lat_t,
            bottom_t, mask_t, ocean_time, ot_attrs, input_path,
            zeta=zeta_t,
        )
        if flow_path is not None:
            if set(flow_data) != set(FLOW_VARS):
                missing = sorted(set(FLOW_VARS) - set(flow_data))
                raise ValueError(f"{input_path}: missing flow variables {missing}")
            _write_flow(
                flow_path, spec, flow_data, lon_u_t, lat_v_t, lon_t, lat_t,
                bottom_u_t, bottom_v_t, mask_u_t, mask_v_t,
                ocean_time, ot_attrs, input_path,
            )

    elapsed = time.time() - t_start
    fname = os.path.basename(input_path)
    outputs = [os.path.basename(tracer_path)]
    if flow_path is not None:
        outputs.append(os.path.basename(flow_path))
    print(f"  -> {fname} processed in {elapsed:.1f}s -> {', '.join(outputs)}")
    return {"tracer": tracer_path, "flow": flow_path}


# ============================================================================
# Main
# ============================================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='scs-pipeline roms-depth',
        description='ROMS sigma-to-z depth level extractor',
    )
    parser.add_argument(
        '--input-dir', '-i',
        default=None,
        help='Input directory containing ROMS avg files '
             '(default: config roms.raw_dir)',
    )
    parser.add_argument(
        '--output-dir', '-o',
        default=None,
        help='Output directory for processed files (default: config roms.out_dir)',
    )
    parser.add_argument(
        '--pattern', '-p',
        default=None,
        help=f'File glob pattern to match (default: {FILE_PATTERN})',
    )
    parser.add_argument(
        '--start-date',
        default=START_DATE or None,
        help='Start date YYYYMMDD (optional, for subset processing)',
    )
    parser.add_argument(
        '--end-date',
        default=END_DATE or None,
        help='End date YYYYMMDD (optional, for subset processing)',
    )
    parser.add_argument(
        '--dry-run', '-n',
        action='store_true',
        help='List files to process without executing',
    )
    parser.add_argument(
        '--overwrite',
        action='store_true',
        help='Overwrite existing output files',
    )
    return parser


def collect_files(input_dir, pattern=FILE_PATTERN, start_date=None, end_date=None):
    """返回目录下待处理的 ROMS 文件（已排序、已按日期过滤）。"""
    matched = sorted(glob.glob(os.path.join(input_dir, pattern)))
    if not (start_date or end_date):
        return matched

    selected = []
    for path in matched:
        date_str = os.path.basename(path).replace('roms_avg_', '').replace('Z12.nc', '')
        if start_date and date_str < str(start_date):
            continue
        if end_date and date_str > str(end_date):
            continue
        selected.append(path)
    return selected


def output_paths(input_path, output_dir, regrid: Optional[RegridSpec] = None):
    """Return the product path(s) for one ROMS input file."""
    fname = os.path.basename(input_path)
    if regrid is None:
        return {"native": os.path.join(output_dir, fname)}

    stem = os.path.splitext(fname)[0]
    tag = f"{regrid.resolution:g}deg"
    paths = {"tracer": os.path.join(output_dir, f"{stem}_{tag}.nc")}
    if regrid.flow_product:
        paths["flow"] = os.path.join(output_dir, f"{stem}_{tag}_flow.nc")
    return paths


def process_directory(input_dir, output_dir, pattern=FILE_PATTERN, start_date=None,
                      end_date=None, overwrite=False, dry_run=False,
                      regrid: Optional[RegridSpec] = None):
    """批量处理一个目录，返回统计字典。

    命令行（``scs-pipeline roms-depth``）和 Python 调用共用这一个入口。

    When ``regrid`` is given, each input produces a tracer product and (unless
    disabled) a separate flow product instead of the native single file.

    Returns
    -------
    dict
        ``{'total', 'done', 'skipped', 'failed', 'seconds'}``
    """
    files = collect_files(input_dir, pattern, start_date, end_date)

    if not files:
        print(f'ERROR: No files matching {os.path.join(input_dir, pattern)}')
        print(f'       input dir: {input_dir}')
        return {'total': 0, 'done': 0, 'skipped': 0, 'failed': 1, 'seconds': 0.0}

    print(f'Found {len(files)} files to process')
    print(f'Input:  {input_dir}')
    print(f'Output: {output_dir}')
    if regrid is not None:
        print(f'Mode:   horizontal regrid @ {regrid.resolution:g} deg '
              f'({regrid.method}), flow product: '
              f'{"separate" if regrid.flow_product else "none"}')

    os.makedirs(output_dir, exist_ok=True)

    if dry_run:
        print('\nDRY RUN — files that would be processed:')
        for path in files[:10]:
            paths = output_paths(path, output_dir, regrid)
            print(f'  {os.path.basename(path)}')
            for kind, target in paths.items():
                print(f'      -> {kind}: {os.path.basename(target)}')
        if len(files) > 10:
            print(f'  ... and {len(files) - 10} more')
        return {'total': len(files), 'done': 0, 'skipped': 0, 'failed': 0,
                'seconds': 0.0}

    n_total = len(files)
    n_processed = n_skipped = n_failed = 0
    t_total_start = time.time()

    for i, fpath in enumerate(files):
        fname = os.path.basename(fpath)
        paths = output_paths(fpath, output_dir, regrid)
        expected = [path for path in paths.values() if path is not None]

        if all(os.path.exists(path) for path in expected) and not overwrite:
            print(f'[{i+1}/{n_total}] {fname} — SKIPPED (output exists)')
            n_skipped += 1
            continue

        print(f'[{i+1}/{n_total}] {fname}')
        try:
            if regrid is None:
                process_file(fpath, paths["native"])
            else:
                process_file_regrid(
                    fpath, paths["tracer"], paths.get("flow"), regrid
                )
            n_processed += 1
        except Exception as exc:                       # noqa: BLE001
            print(f'  ERROR: {exc}')
            import traceback
            traceback.print_exc()
            n_failed += 1
            for out_path in expected:
                for partial in (out_path, out_path + '.tmp'):
                    if os.path.exists(partial):
                        try:
                            os.remove(partial)
                        except OSError:
                            pass

        if (i + 1) % 10 == 0:
            elapsed = time.time() - t_total_start
            rate = (i + 1) / elapsed * 3600 if elapsed > 0 else 0
            remaining = (n_total - i - 1) / rate if rate > 0 else 0
            print(f'\n--- Progress: {i+1}/{n_total} files '
                  f'(~{rate:.1f} files/hr, ETA {remaining:.1f} hrs) ---\n')

    t_total = time.time() - t_total_start
    print(f'\n{"=" * 60}')
    print('Processing complete!')
    print(f'  Total:   {n_total}')
    print(f'  Done:    {n_processed}')
    print(f'  Skipped: {n_skipped}')
    print(f'  Failed:  {n_failed}')
    print(f'  Time:    {t_total / 3600:.2f} hours ({t_total / 60:.1f} min)')
    return {'total': n_total, 'done': n_processed, 'skipped': n_skipped,
            'failed': n_failed, 'seconds': t_total}


def main(argv=None) -> int:
    settings = get_settings()
    args = build_parser().parse_args(argv)

    # -- 默认值（全部来自 configs/default.yaml） ---------------------------
    if args.input_dir is None:
        args.input_dir = str(settings.path('roms.raw_dir'))
    if args.output_dir is None:
        args.output_dir = str(settings.path('roms.out_dir'))
    if args.pattern is None:
        args.pattern = settings.get_in('roms.pattern', FILE_PATTERN)

    stats = process_directory(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        pattern=args.pattern,
        start_date=args.start_date,
        end_date=args.end_date,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        regrid=regrid_spec_from_settings(settings),
    )
    return 0 if stats['failed'] == 0 else 1


if __name__ == '__main__':
    main()
