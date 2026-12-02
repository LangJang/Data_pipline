"""Numerical constants shared by every processor.

This module is the single source of truth for the depth grids, grid resolution,
compression settings and missing-value sentinels. Nothing else in the package
should redefine them -- import from here.

Depth conventions (see docs/architecture.md):

* CMEMS products carry the 14 :data:`STANDARD_DEPTHS` levels (0-400 m).
* ROMS products carry the same 14 fixed levels **plus** one bottom level, i.e.
  15 levels in total.
* Both flag the bottom level with :data:`BOTTOM_FLAG` (-99999) in the depth
  coordinate; the real bottom depth is a separate ``bottom_depth`` field.
"""

from __future__ import annotations

import numpy as np

# ---------------------------------------------------------------------------
# Depth grids
# ---------------------------------------------------------------------------

#: 14 standard depths (metres, positive down) shared by CMEMS and ROMS.
STANDARD_DEPTHS = np.array(
    [0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400],
    dtype=np.float32,
)

#: The 13 interpolated ROMS depths (everything except the 0 m surface level).
ROMS_INTERP_DEPTHS = STANDARD_DEPTHS[1:].copy()

#: Depth-coordinate value used to flag the bottom layer (ROMS and CMEMS alike).
BOTTOM_FLAG = np.float32(-99999.0)

#: 兼容旧名（仅 ROMS 侧使用）
ROMS_BOTTOM_FLAG = BOTTOM_FLAG

#: ROMS output depth coordinate: surface (0 m) + 13 interpolated + bottom.
ROMS_DEPTH_VALUES = np.concatenate(
    ([np.float32(0.0)], ROMS_INTERP_DEPTHS, [BOTTOM_FLAG])
)

#: CMEMS 输出深度坐标：14 个标准层 + 底层
CMEMS_DEPTH_VALUES = np.concatenate((STANDARD_DEPTHS, [BOTTOM_FLAG]))

#: Number of vertical levels in a ROMS product (15, not 16).
N_ROMS_LEVELS = int(ROMS_DEPTH_VALUES.size)

# ---------------------------------------------------------------------------
# Horizontal grid and storage
# ---------------------------------------------------------------------------

#: Target horizontal resolution in degrees.
GRID_RESOLUTION = 0.05

#: zlib level used by every writer.
COMPRESS_LEVEL = 5

#: Coordinate variables that must stay float64 when data is cast to float32.
KEEP_FLOAT64_CMEMS = {"time", "depth", "latitude", "longitude", "lat", "lon"}
KEEP_FLOAT64_BOTTOM = {"latitude", "longitude"}

# ---------------------------------------------------------------------------
# Missing values
# ---------------------------------------------------------------------------

#: CMEMS products mark missing cells with NaN.
CMEMS_FILL = np.float32(np.nan)

#: ROMS writes a large positive sentinel into its float32 output arrays.
ROMS_FILL_VALUE = np.float32(1.0e37)
