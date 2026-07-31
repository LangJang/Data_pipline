# Technical Documentation — SCS Oceanographic Data Pipeline

> 南海海洋数据处理管线 — 技术文档

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Data Sources](#2-data-sources)
3. [CMEMS Processing Pipeline](#3-cmems-processing-pipeline)
4. [ROMS Processing Pipeline](#4-roms-processing-pipeline)
5. [Bottom Layer Extraction](#5-bottom-layer-extraction)
6. [Standard Depth Levels](#6-standard-depth-levels)
7. [Coordinate Conventions](#7-coordinate-conventions)
8. [Output Data Products](#8-output-data-products)
9. [Script Reference](#9-script-reference)
10. [Configuration](#10-configuration)

---

## 1. Architecture Overview

The pipeline ingests two independent oceanographic data sources and projects both onto a common depth-level framework, enabling direct comparison between reanalysis products and regional model output.

```
                         ┌──────────────────────┐
                         │   Copernicus Marine   │
                         │   (CMEMS) Reanalysis  │
                         │   0.25° × 50-75 lev   │
                         └──────────┬───────────┘
                                    │
                    ┌───────────────┼───────────────┐
                    ▼                               ▼
            downloader.py                   simple_download.py
           (config.yaml)                   (inline params)
                    │                               │
                    └───────────────┬───────────────┘
                                    │
                                    ▼
                           process_cmems.py
                    ┌──────────┼──────────┐
                    ▼          ▼          ▼
               Step 1      Step 2     Step 3
               Spatial      Time      Float64→32
               Interp.     Repair     + zlib
                    │                    │
                    ▼                    ▼
              cmems_uniform.nc    cmems_final.nc
              (0.05° × 14 lev)   (compressed)
                    │
                    ├──────────────────────┐
                    ▼                      ▼
          extract_cmems_bottom.py    Standard 14-level
          (per-pixel deepest valid)  product
                    │                      │
                    └──────────┬───────────┘
                               ▼
                    ┌──────────────────────┐
                    │  Unified Comparison   │
                    │  14 standard depths   │
                    │  0–400 m              │
                    └──────────────────────┘
                               ▲
                    ┌──────────┴───────────┐
                    │                      │
           case_01_process_roms.py         │
           (Vtransform=2)                  │
                    │                      │
                    │                      │
           ┌────────┴────────┐             │
           │   ROMS Model     │             │
           │   45 sigma levels│             │
           │   Arakawa-C grid │             │
           │   1668 × 2340    │             │
           └─────────────────┘             │
                                           │
                              Standard 14-level grid
                              [0,20,40,60,80,100,120,
                               140,160,200,250,300,350,400] m
```

### Processing Summary

| Step | Source | Script | Input | Output | Grid |
|------|--------|--------|-------|--------|------|
| Download | CMEMS | `downloader.py` | CMEMS API | `.nc` subset | 0.25° × variable depths |
| Interpolate | CMEMS | `process_cmems.py` step 1 | Raw `.nc` | `cmems_uniform.nc` | 0.05° × 14 depths |
| Compress | CMEMS | `process_cmems.py` step 3 | Uniform `.nc` | Final `.nc` | 0.05° × 14 depths |
| Bottom extract | CMEMS | `extract_cmems_bottom.py` | Raw `.nc` | `SCS_bottom_cmems.nc` | 0.05° × 2D (no depth) |
| Depth interp | ROMS | `case_01_process_roms.py` | ROMS avg `.nc` | Depth-interpolated `.nc` | Native × 16 depths |

---

## 2. Data Sources

### 2.1 CMEMS (Copernicus Marine)

| Attribute | Value |
|-----------|-------|
| **Product** | `cmems_mod_glo_bgc_my_0.25deg_P1D-m` (daily) / `P1M-m` (monthly) |
| **Provider** | Copernicus Marine Service (CMEMS) |
| **Variables** | chl (chlorophyll), o2 (dissolved oxygen), no3 (nitrate), po4 (phosphate), si (silicate), ph (pH), temperature, salinity |
| **Native horizontal** | 0.25° × 0.25° regular lat/lon |
| **Native vertical** | 50–75 z-levels (0.5–5700 m, non-uniform) |
| **Temporal resolution** | Daily or monthly |
| **Format** | NetCDF-4 |
| **Access** | `copernicusmarine` Python API (requires credentials) |

### 2.2 ROMS (Regional Ocean Modeling System)

| Attribute | Value |
|-----------|-------|
| **Model** | ROMS/TOMS Version 4.2 |
| **Domain** | South China Sea (90.12°–133.78°E, 0.80°–30.38°N) |
| **Horizontal grid** | 1668 × 2340 (eta_rho × xi_rho), ~2 km |
| **Grid type** | Arakawa-C staggered (RHO, U, V, W grids) |
| **Vertical coordinate** | 45 sigma (terrain-following) levels + 46 W-points |
| **Bathymetry range** | 5 m – 10,081 m |
| **Input files** | `roms_avg_YYYYMMDDZ12.nc` (daily averages) |
| **Format** | NetCDF-3, 64-bit offset |

---

## 3. CMEMS Processing Pipeline

### 3.1 Data Download (`downloader.py`)

Downloads subsets from CMEMS using a YAML-based configuration system.

**Architecture:**
- Reads `config.yaml` which defines datasets, variable groups, regions, and presets
- Uses `copernicusmarine.subset()` API for spatial/temporal/variable subsetting
- Supports interactive mode, CLI presets, and dry-run

**Usage:**
```bash
python downloader.py --list                              # List available configs
python downloader.py --preset core_env --region scs_north --time 2020-01-01 2020-12-31
python downloader.py --dry-run --preset fishery --depth 0 300
```

**Simplified alternative** (`simple_download.py`): Edit parameters directly in the script, no config file needed.

### 3.2 Unified Processing (`process_cmems.py`)

Three steps run sequentially in a single invocation:

#### Step 1 — Spatial and Vertical Interpolation

Transforms CMEMS data from 0.25° irregular depth grid to 0.05° × 14 standard depth levels.

**Algorithm:**
1. **Time slicing** — extract the requested time range
2. **Depth sorting** — ensure depth coordinates are ascending
3. **Target grid construction** — create uniform 0.05° lat/lon mesh covering the data extent
4. **Depth subset** — clip to 0–420 m (with margin above the 400 m target)
5. **Trilinear interpolation** — `xarray.DataArray.interp(method="linear")` over (lon, lat, depth) simultaneously
6. **Append writing** — process one time step at a time, append to output (memory-efficient)

**Interpolation formula (trilinear):**

For a target point $(x^*, y^*, z^*)$ in the unit cube formed by grid points $(x_i, y_j, z_k)$ through $(x_{i+1}, y_{j+1}, z_{k+1})$:

$$f(x^*, y^*, z^*) = \sum_{a=0}^{1} \sum_{b=0}^{1} \sum_{c=0}^{1} f(x_{i+a}, y_{j+b}, z_{k+c}) \cdot w_x^a \cdot w_y^b \cdot w_z^c$$

where $w_x = \frac{x^* - x_i}{x_{i+1} - x_i}$, $w_x^0 = 1 - w_x$, $w_x^1 = w_x$, and similarly for $y$, $z$.

#### Step 2 — Time Coordinate Repair

The low-level netCDF4 library write path can corrupt datetime64 time coordinates. This step replaces them with sequential int32 indices, preserving temporal order.

#### Step 3 — Precision Compression

- `float64 → float32` for all data variables (coordinate variables: time/depth/lat/lon preserved as-is)
- **zlib level-5 compression** with **shuffle filter** enabled
- Typical compression ratio: 2–3× for biogeochemical fields

### 3.3 Legacy Scripts (in `legacy/`)

These were the original standalone implementations, now unified in `process_cmems.py`:

| Legacy Script | Function | Superseded By |
|---------------|----------|---------------|
| `02_process_cmems.py` | Spatial + vertical interpolation | `process_cmems.py` step 1 |
| `debug.py` | Time coordinate repair | `process_cmems.py` step 2 |
| `compress_cmems.py` | Precision compression | `process_cmems.py` step 3 |
| `debug2.py` | Quick dataset structure dump | `view.py` |

---

## 4. ROMS Processing Pipeline

### 4.1 Sigma-to-Z Depth Interpolation (`case_01_process_roms.py`)

Converts ROMS terrain-following sigma-coordinate output to fixed-depth levels.

**Algorithm — Vtransform=2 Depth Formula:**

$$z(\sigma) = \zeta + (\zeta + h) \cdot \frac{h_c \cdot \sigma + h \cdot C_s(\sigma)}{h_c + h}$$

Where:
- $z$ — actual depth (negative, with 0 at sea surface)
- $\zeta$ — free surface height (zeta), time-varying
- $h$ — local bathymetry (static)
- $h_c = 100 \text{ m}$ — critical depth parameter
- $\sigma$ — sigma-coordinate value (s_rho or s_w)
- $C_s(\sigma)$ — stretching curve (Cs_r for rho-points, Cs_w for w-points)

**Arakawa-C Grid Handling:**

ROMS uses a staggered Arakawa-C grid where variables are defined at different spatial locations:

| Grid | Variables | Dimensions | Depth Computation |
|------|-----------|------------|-------------------|
| RHO | temp, salt, zeta | `eta_rho × xi_rho` | Direct — $h$ and $\zeta$ defined at RHO points |
| U | u (zonal velocity) | `eta_u × xi_u` | $h_u$ averaged from adjacent RHO: $h_u(j,i) = \frac{h(j,i) + h(j,i+1)}{2}$ |
| V | v (meridional velocity) | `eta_v × xi_v` | $h_v$ averaged from adjacent RHO: $h_v(j,i) = \frac{h(j,i) + h(j+1,i)}{2}$ |
| W | w (vertical velocity) | `eta_rho × xi_rho` | At W-points vertically |

**Interpolation Method:**
- **Surface (0 m):** Direct value from top sigma layer (bit-identical to original)
- **Intermediate fixed depths (20–400 m):** Linear interpolation between bracketing sigma layers
- **Bottom (-99999 flag):** Direct value from deepest sigma layer
- **Invalid points** (depth > bathymetry, land): Fill value = `1e37`

**Output depth levels (16):**

| Index | Depth | Source |
|:-----:|-------|--------|
| 0 | 0 m | Top sigma layer (raw) |
| 1–14 | 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400 m | Linear interpolation |
| 15 | -99999 | Bottom sigma layer (raw, flag value) |

**Batch Processing:**
- CLI interface with argument parsing
- Dry-run mode for parameter verification
- Date range filtering (`--start-date` / `--end-date`)
- Atomic writes via temp file + rename to prevent partial output

---

## 5. Bottom Layer Extraction

### 5.1 CMEMS Bottom Extraction (`extract_cmems_bottom.py`)

CMEMS uses z-level vertical coordinates. A key challenge: each horizontal grid point has a different deepest valid depth layer — shallow areas (~12 m) vs deep basins (~5700 m). Simply taking `depth[-1]` fails because deep layers are NaN over shallow topography.

**Algorithm — Per-Pixel Deepest Valid Layer:**

For each time step $t$ and variable $v$, given field $\mathbf{F} \in \mathbb{R}^{D \times L \times X}$ and depth array $\mathbf{z} \in \mathbb{R}^D$:

**Step 1** — Build weight matrix:
$$\mathbf{W}[d, j, i] = \begin{cases} d & \text{if } \mathbf{F}[d, j, i] \neq \text{NaN} \\ -1 & \text{otherwise} \end{cases}$$

**Step 2** — Find deepest valid index:
$$\mathbf{I}[j, i] = \arg\max_d \mathbf{W}[d, j, i]$$

Since $\arg\max$ returns the first maximum and weights increase with depth, $\mathbf{I}$ gives the deepest valid layer. All-NaN columns (land) are separately flagged.

**Step 3** — Extract values:
$$\mathbf{B}[j, i] = \mathbf{F}[\mathbf{I}[j, i], j, i]$$
$$\mathbf{D}[j, i] = \mathbf{z}[\mathbf{I}[j, i]]$$

Where $\mathbf{B}$ = bottom variable values (lat × lon), $\mathbf{D}$ = bottom depth at each point.

**Step 4** — Horizontal interpolation to 0.05° uniform grid via scipy `RegularGridInterpolator` (bilinear).

**Complexity:** $O(D \times L \times X)$ per time step, fully vectorized (numpy broadcast + argmax + advanced indexing). ~0.3 s per time step per variable at 0.25° × 75 layers.

**Output:** 2D+time dataset with no depth dimension — each variable has shape `(time, lat, lon)` as `{var}_bottom`, plus `bottom_depth(lat, lon)` recording actual extraction depth.

### 5.2 ROMS Bottom Layer

ROMS bottle layer is directly extracted from the deepest sigma layer (depth = -99999 flag in the 16-level output from `case_01_process_roms.py`). No separate search algorithm needed — sigma coordinates guarantee valid data at the bottommost layer for wet points.

---

## 6. Standard Depth Levels

The 14-level standard depth grid is the **interoperability standard** between ROMS and CMEMS data:

```
Level:   0   1   2   3   4    5    6    7    8    9   10   11   12   13
Depth:   0  20  40  60  80  100  120  140  160  200  250  300  350  400  (meters)
```

| Layer | Depth | Typical Oceanographic Features |
|:-----:|:-----:|--------------------------------|
| 0 | 0 m | Sea surface — mixed layer top |
| 1 | 20 m | Upper euphotic zone |
| 2 | 40 m | Euphotic zone base (clear water) |
| 3 | 60 m | Thermocline (tropical) |
| 4 | 80 m | — |
| 5 | 100 m | Approximate mixed layer depth (winter) |
| 6 | 120 m | — |
| 7 | 140 m | — |
| 8 | 160 m | — |
| 9 | 200 m | Upper mesopelagic |
| 10 | 250 m | — |
| 11 | 300 m | Mesopelagic |
| 12 | 350 m | — |
| 13 | 400 m | Approximate euphotic zone base (clearest ocean) |

---

## 7. Coordinate Conventions

### 7.1 Horizontal Coordinates

| Aspect | CMEMS | ROMS |
|--------|-------|------|
| Coordinate type | Geographic (lat/lon) | Curvilinear (Arakawa-C) |
| Resolution | 0.05° after regridding | ~2 km (1668×2340) |
| Domain | Subset of global grid | Custom regional grid |
| Staggering | None (collocated) | RHO, U, V, W grids |

### 7.2 Vertical Coordinates

| Aspect | CMEMS | ROMS |
|--------|-------|------|
| Coordinate type | z-level (geopotential) | Sigma (terrain-following) |
| Depth convention | Positive downward | Negative (below MSL) after transform |
| Levels (raw) | 50–75 (non-uniform, 0.5–5700 m) | 45 (s_rho) + 46 (s_w) |
| Levels (processed) | 14 standard (0–400 m) | 16 (surface + 14 std + bottom) |
| Bottom layer | Per-pixel deepest valid z-level | Deepest sigma layer (flag: -99999) |

### 7.3 Arakawa-C Grid (ROMS)

```
       xi_rho →                    xi_u →
  ┌───────┬───────┬───         ┌───────┬───────┬───
  │   ρ   │   ρ   │           │   u   │   u   │
  │   ·   │   ·   │           │   ·   │   ·   │
  ├───v───┼───v───┼───         ├───v───┼───v───┼───
  │   ρ   │   ρ   │           │   u   │   u   │
  │   ·   │   ·   │           │   ·   │   ·   │
  ├───────┼───────┼───         ├───────┼───────┼───

  RHO-grid (eta_rho × xi_rho)  U-grid (eta_u × xi_u)
  temp, salt, zeta              u-velocity
```

---

## 8. Output Data Products

### 8.1 CMEMS Standard Product

**File:** `SCS_cmems_{variables}.nc` (e.g., `SCS_cmems_no3_po4_si.nc`)

| Dimension | Size | Description |
|-----------|------|-------------|
| time | variable | Daily or monthly time steps |
| depth | 14 | Standard depth levels (0–400 m) |
| latitude | ~500 | 0.05° resolution |
| longitude | ~400 | 0.05° resolution |

Data type: float32, zlib level-5 compression with shuffle.

### 8.2 CMEMS Bottom Product

**File:** `SCS_bottom_cmems.nc`

| Dimension | Size | Description |
|-----------|------|-------------|
| time | variable | Time steps |
| latitude | ~500 | 0.05° resolution |
| longitude | ~400 | 0.05° resolution |

Variables: `{var}_bottom(time, lat, lon)`, `bottom_depth(lat, lon)`. No depth dimension.

### 8.3 ROMS Depth-Interpolated Product

**File:** Per-input-file output (batch processing)

| Dimension | Size | Description |
|-----------|------|-------------|
| ocean_time | 1 | Single day |
| depth | 16 | Surface + 14 standard + bottom (-99999) |
| eta_rho | 1668 | Native ROMS grid |
| xi_rho | 2340 | Native ROMS grid |

### 8.4 Intermediate Files

| File | Stage | Description |
|------|-------|-------------|
| `cmems_uniform.nc` | CMEMS step 1 output | 0.05° × 14 depths, float64, uncompressed |
| `.cmems_temp.nc` | CMEMS step 1 temp | Append-mode temporary file |

---

## 9. Script Reference

### Active Scripts

| Script | Type | Description |
|--------|------|-------------|
| `downloader.py` | Data acquisition | CMEMS data downloader with config.yaml preset system |
| `simple_download.py` | Data acquisition | Simplified downloader with inline parameters |
| `process_cmems.py` | Processing | Unified 3-step CMEMS processor (interpolate → repair → compress) |
| `extract_cmems_bottom.py` | Processing | CMEMS per-pixel deepest valid layer extractor |
| `case_01_process_roms.py` | Processing | ROMS sigma→depth batch interpolator (Vtransform=2) |
| `view.py` | Visualization | NetCDF file info + 3-panel preview plots (map, time series, profile) |
| `check_input.py` | Utility | Compare ROMS vs CMEMS input file structures side-by-side |
| `find.py` | Utility | Explore CMEMS dataset variables via copernicusmarine API |
| `look.py` | Utility | Quick xarray dataset structure dump |
| `config.py` | Configuration | Centralized absolute paths for input/output files |

### Visualization (`view.py`)

Three-panel preview plot:
1. **(a) Map** — horizontal slice at selected time and depth with cartopy coastline
2. **(b) Time Series** — variable evolution at central grid point
3. **(c) Vertical Profile** — depth profile at central grid point

```bash
python view.py SCS_BGC_DO_CHL_2025.nc --var chl --time 0 --depth 0 --plot
```

---

## 10. Configuration

### Environment

```bash
conda activate D:/PYTHON/envs/copernicus
pip install -r requirements.txt
```

### Dependencies

```
copernicusmarine >= 2.0.0   # CMEMS API client
xarray >= 2023.0            # NetCDF data handling
netCDF4 >= 1.6.0            # NetCDF file I/O
numpy                       # Array computation
scipy                       # Interpolation
matplotlib >= 3.7.0         # Plotting
cartopy >= 0.21.0           # Map projections
pyyaml >= 6.0               # Config file parsing
tqdm >= 4.66.0              # Progress bars
```

### File Paths (`config.py`)

All input/output paths are centralized in `config.py`. Key variables:

```python
roms_file       # ROMS input file path
output_file     # ROMS processed output path
cmems_file      # CMEMS raw input file path
pre_cmes_file   # CMEMS intermediate (0.05° × 14 depths)
final_cmes_file # CMEMS final compressed output
```

### CMEMS Credentials

Authentication via environment variables or cached login:
```bash
export CM_USERNAME="your_username"
export CM_PASSWORD="your_password"
# OR
copernicusmarine login
```

### Download Configuration (`config.yaml`)

Not included in repository. Defines:
- Dataset IDs and variable groups
- Geographic regions (bounding boxes)
- Download presets combining datasets + regions + depth ranges

---

## References

- [CMEMS Global Biogeochemistry Reanalysis](https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_BGC_001_029/)
- [ROMS Documentation](https://www.myroms.org/)
- [Arakawa C-Grid](https://en.wikipedia.org/wiki/Arakawa_grids)
- [ROMS Vtransform](https://www.myroms.org/wiki/Vertical_S-coordinate)
