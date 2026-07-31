# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

South China Sea (SCS) oceanographic data pipeline — downloads Copernicus Marine (CMEMS) biogeochemical/physical reanalysis data and processes ROMS model output, unifying both to common depth levels for comparison. Inputs are large NetCDF files (GB-scale), outputs are depth-interpolated NetCDF files in `./output/`.

## Python environment

```
D:/PYTHON/envs/copernicus
```

All scripts expect this conda environment. Core dependencies: `copernicusmarine`, `xarray`, `netCDF4`, `numpy`, `scipy`, `matplotlib`, `cartopy`, `pyyaml`, `tqdm`.

## Data processing pipeline

### Data source 1: CMEMS (Copernicus Marine)

```
downloader.py                          # Download from CMEMS API
  → 02_process_cmems.py                # Regrid to 0.05° + interpolate to standard depths
    → compress_cmems.py                # float64→float32 + zlib compression → final output
```

**Downloader** (`downloader.py`): Requires `config.yaml` (not in repo — defines datasets, regions, presets). Auth via env vars `CM_USERNAME`/`CM_PASSWORD` or cached `copernicusmarine login`. Run `python downloader.py --list` to see available configs.

```
python downloader.py --preset core_env --region scs_north --time 2020-01-01 2020-12-31
python downloader.py --dry-run --preset fishery --region fishing_ground --time 2024-01-01 2024-06-30 --depth 0 300
```

**CMEMS processor** (`02_process_cmems.py`): Reads a raw CMEMS NetCDF, selects a time slice, then:
- Sorts depth ascending, clips to 0-400m
- Regrids to uniform 0.05° lat/lon resolution (linear interpolation)
- Interpolates to 14 standard depth levels: 0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400m
- Writes one time step at a time, appending to output (memory-efficient for large datasets)
- Input/output paths are in `config.py` (`cmems_file` → `pre_cmes_file`)

**Compressor** (`compress_cmems.py`): Reads `./output/cmems_uniform.nc`, converts data variables to float32 (except time/depth/lat/lon), applies zlib level-5 compression with shuffle filter. Output path also in `config.py`.

### Data source 2: ROMS model output

ROMS sigma-coordinate → fixed-depth interpolation using the Vtransform=2 formula:
```
z(σ) = ζ + (ζ + h) * (hc·σ + h·Cs(σ)) / (hc + h)
```

**case_01_process_roms.py**:
```
python case_01_process_roms.py -i E:\ROMS\daily\2023 -o D:\ROMS\daily\Depth_process
python case_01_process_roms.py -i E:\ROMS\daily\2023 -o D:\ROMS\daily\Depth_process --dry-run
python case_01_process_roms.py -i E:\ROMS\daily\2023 -o D:\ROMS\daily\Depth_process --start-date 20230101 --end-date 20230131
```
Vectorized numpy approach with CLI batch mode. Processes `roms_avg_*Z12.nc` files. Handles temp/salt (RHO grid), u/v velocity (U/V grids), and w (W vertical grid) — each on their own Arakawa-C staggered grid. Output depth dimension has 16 levels: surface (top sigma layer), 14 interpolated fixed depths (20-400m), and bottom (deepest sigma layer, flagged as -99999). Atomic writes via temp file + rename.

### Viewing data

```
python view.py SCS_BGC_DO_CHL_2025.nc              # Print file info (dims, coords, variables)
python view.py SCS_BGC_DO_CHL_2025.nc --plot       # Info + 3-panel preview plot
python view.py SCS_BGC_DO_CHL_2025.nc --var chl --time 0 --depth 0 --plot
```
The 3-panel preview shows: (a) map at selected time+depth, (b) time series at central point, (c) vertical profile at central point. Saved as `{filename}_{var}_preview.png`. Path defaults can be changed in `view.py`'s `DEFAULT_*` module-level variables (imports paths from `config.py`).

## Coordinate conventions

- **ROMS**: Sigma (terrain-following) vertical coordinate on Arakawa-C grid. Horizontal coords are `eta_rho × xi_rho` (RHO), `eta_u × xi_u` (U), `eta_v × xi_v` (V). Depth computed per-pixel from bathymetry `h` and free surface `zeta`.
- **CMEMS**: Regular lat/lon grid with standard depth levels. After processing: 0.05° resolution, 14 standard depths (0-400m).
- Common reference depth levels: 0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400 m.

## Utility scripts

- `check_input.py` — prints structure of ROMS and CMEMS input files side by side
- `find.py` — opens a CMEMS dataset via `copernicusmarine.open_dataset()` to explore available variables
- `debug.py` — repairs broken time coordinate in `./output/cmems_uniform.nc` (replaces with sequential int32 index)
- `debug2.py` — quick dump of `cmems_uniform.nc` structure, time values, depth values, and file size
- `config.py` — centralized absolute paths for all input/output files (not a general config; just 5 path constants)

## Common depth levels

All processing targets the same 14-level depth grid: `[0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400]` meters. This is the interoperability standard between ROMS and CMEMS data in this project.
