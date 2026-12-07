# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

South China Sea oceanographic data pipeline. It downloads Copernicus Marine (CMEMS)
biogeochemical reanalysis and converts ROMS model output into **structurally identical
15-level products**: 14 shared standard depths (`0, 20, …, 400 m`) plus one bottom level.
The whole point is that index 0–13 of both products line up point for point; index 14 is
the per-column bottom value, flagged `-99999` in the `depth` coordinate on both sides.
The actual CMEMS↔ROMS comparison is **not implemented yet**.

Everything ships as one importable package (`src/scs_pipeline`) with one CLI. Helper
scripts that recompute / verify products live in `scripts/`; there are no loose scripts
in the repository root.

## Commands

```bash
conda env create -f environment.yml   # reproducible env named "scs"
conda activate scs
pip install -e ".[download]"          # [download] adds copernicusmarine
```

On this machine the `scs` env is at `C:\Users\13410\.conda\envs\scs\python.exe`
(`environment.yml` is the source of truth; docs/USAGE.md still hardcodes older
`D:\python\...` paths). If the shell is not activated, prefix commands with
`conda run -n scs`.

```bash
scs-pipeline --help                       # command list
scs-pipeline <command> --help             # command options
python -m scs_pipeline <command>          # same entry point without the console script

pytest                                    # full suite (52 tests)
pytest tests/test_depth_interp.py -q      # one file
pytest tests/test_depth_interp.py::test_linear_profile_interpolates_exactly -q
python tests/run.py                       # fallback runner without pytest
```

| Command | Module | Purpose |
|---------|--------|---------|
| `download` | `cmems/download.py` | CMEMS subset download (`--dry` to preview) |
| `cmems-regrid` | `cmems/regrid.py` | raw CMEMS → 14 standard depths + bottom, 0.05° |
| `cmems-bottom` | `cmems/bottom.py` | export legacy 2D bottom file from an existing 15-level product |
| `roms-depth` | `roms/depth.py` | ROMS sigma → 15 fixed depth levels (optional horizontal regrid) |
| `preview` | `viz/preview.py` | info + 3-panel plot (first run downloads cartopy data) |
| `inspect` / `probe` | `tools.py` | dump file structure / explore a CMEMS dataset |

The global `--config PATH` must come **before** the command name:
`scs-pipeline --config configs/2020-2025.yaml cmems-regrid`.

`scripts/run_pipeline.py` is the second entry point: it imports the processors directly
and runs stages `roms`, `cmems`, `legacy-bottom`, `check`. Its `--cmems-all` flag iterates
every input listed in `cmems.datasets`, deriving output names
`SCS_BGC_x.nc` → `SCS_cmems_x.nc`.

## Configuration

- `configs/default.yaml` is the checked-in source of truth.
- Merge order (later wins): `default.yaml` → `--config FILE` → `configs/local.yaml`.
  `--config` files may contain only the diffs; `local.yaml` is git-ignored and always wins.
- Relative paths resolve against the **project root** (the directory containing
  `pyproject.toml`), never the current working directory.
- `settings.load_settings()` validates strictly increasing depths, positive resolution,
  and complevel 1–9. Modules call `get_settings()` inside `main()`, so importing a module
  never reads configuration or files.
- There is currently a machine-local `configs/local.yaml` that redirects `cmems.*`
  and `roms.*` paths. Do not assume the CLI is using the repo's `data/` directories
  without checking it. Tests deliberately call `load_settings(use_local=False)` to
  pin the defaults.
- ROMS horizontal regridding is opt-in: `roms.regrid: true` plus `grid.resolution`.
  Optional `grid.lon_range` / `grid.lat_range` pin the target domain; when omitted
  the source extent is expanded to whole multiples of the resolution. Other keys:
  `roms.method` (`bilinear`), `roms.flow_product` (`separate`/`none`), and
  `roms.min_valid_fraction` (default 0.5).

## Data layout

```
data/raw/cmems/        raw CMEMS files
data/raw/roms/         ROMS daily files (roms_avg_YYYYMMDDZ12.nc)
data/interim/          leftovers from the old two-step CMEMS writer; unused now
data/processed/cmems/  CMEMS 15-level products
data/processed/roms/   ROMS 15-level products
```

## Pipeline architecture

### Shared contract (`constants.py`)

`STANDARD_DEPTHS` (14 levels) is defined once and must match
`configs/default.yaml:grid.standard_depths` (enforced by `tests/test_constants.py`).
`ROMS_DEPTH_VALUES` and `CMEMS_DEPTH_VALUES` both have 15 entries, the last being
`BOTTOM_FLAG = -99999`. `bottom_depth` is a separate 2D field, **not** the depth
coordinate. Missing values: CMEMS stores NaN, ROMS stores `1e37`; both carry
`_FillValue`, so xarray reads both as NaN, but raw netCDF4 readers must mask themselves.

### CMEMS path (`cmems/regrid.py` + `cmems/layers.py`)

Processed one time step at a time. Per step, for each 4D variable
(`time, depth, latitude, longitude` — variables with any other dims are silently skipped):

1. `layers.vertical_layers` converts the raw `(ndepth, ny, nx)` cube to 15 layers:
   - R1: target not bracketed by two valid levels → NaN, **never extrapolate below the
     deepest valid level**;
   - R2: surface (0 m) shallower than the first raw level → linear extrapolation from
     the two shallowest levels (the only allowed extrapolation);
   - R3: otherwise linear interpolation;
   - R4: the last layer is the value of each column's deepest valid level;
   - R5: an all-NaN column stays all NaN.
   It also returns `bottom_depth` = depth of that deepest valid level.
2. xarray `.interp` resamples horizontally to `grid.resolution` (default 0.05°). This
   horizontal interpolation uses `fill_value="extrapolate"`, so the extra final
   longitude column beyond the source range is filled deliberately.
3. The first time step is written with xarray (zlib + shuffle + float32 encoding);
   remaining steps are appended through netCDF4. `bottom_depth` is written once and
   assumed time-invariant (the CMEMS mask is static).

`cmems-bottom` does not reprocess raw data; it only extracts the last layer into the
legacy `{var}_bottom` 2D format via `regrid.export_legacy_bottom`.

### ROMS path (`roms/depth.py`)

One daily file per output. Only the **first `ocean_time` index** is processed, and only
the whitelisted 3D variables `temp`, `salt`, `u`, `v`, `w`. Each variable is interpolated
on its own Arakawa-C grid:

- depths come from `z = ζ + (ζ + h)·(hc·σ + h·Cs)/(hc + h)` (Vtransform=2);
- `temp`/`salt` on RHO, `u` on U, `v` on V, `w` on `s_w` but the RHO horizontal grid;
- `h`/`ζ` at U/V points are averages of adjacent RHO points;
- output levels: 0 m = top sigma layer, 20–400 m = linear interpolation, index 14 =
  bottom sigma layer;
- `bottom_depth(_u/_v)` stores bathymetry `h` (NaN on land), **not** the deepest sigma
  layer's depth. The level-14 value actually sits near `z(s_rho_min) ≈ -0.93·h`.

**Critical:** real files store `s_rho` bottom→top (`-0.99 … -0.01`), while
`interp_to_depth_levels` assumes `data[0]` is the surface. `process_file` normalizes with
`flip_vertical` (`s_rho[::-1]`, `Cs[::-1]`, and `data[::-1]` for every variable). Never
remove that flip — skipping it collapses every interpolated level to the bottom value
(this shipped once). Output is written atomically to `<name>.tmp` then renamed.

**Optional horizontal regrid** (`roms.regrid: true`). The ROMS lon/lat arrays are
rectilinear despite being 2D: `lon_rho[0, :]` and `lat_rho[:, 0]` are the axes, and
`_separable_axes` enforces that. Each input then produces two files instead of one:

- `<stem>_<res>deg.nc` — tracer product: `temp/salt/w` on regular
  `(ocean_time, depth, latitude, longitude)`, 2D `zeta(ocean_time, latitude,
  longitude)`, plus `bottom_depth` and `mask_rho`. The native product also carries
  `zeta(ocean_time, eta_rho, xi_rho)`.
- `<stem>_<res>deg_flow.nc` — flow product: `u` on `(eta, xi_u)` and `v` on
  `(eta_v, xi)`, i.e. target C-grid faces. Coordinates are index axes
  `x_u/y/x/y_v`; 2D `lon_u/lat_u/lon_v/lat_v` are auxiliary variables. This keeps
  u/v staggered instead of moving them to cell centres.

Target axes come from `grid.lon_range`/`grid.lat_range` (inclusive endpoints) or,
when absent, from the source extent aligned to `grid.resolution`. Resampling is
bilinear with a valid-fraction mask: missing/sentinel samples are nearest-filled
only to keep coastal stencils usable, and a target cell is kept only when its
interpolated valid fraction reaches `roms.min_valid_fraction`.
`w` and `zeta` stay in the tracer file because their horizontal location is the
RHO centre; `zeta` has no depth dimension. The flow file is skipped when
`roms.flow_product: none`.

## Verifying products

```bash
# native ROMS product
python scripts/check_roms_product.py  data/processed/roms/roms_avg_20210201Z12.nc

# horizontally regridded products (tracer + flow)
python scripts/check_roms_regridded_product.py \
    data/processed/roms/roms_avg_20210201Z12_0.05deg.nc \
    --flow   data/processed/roms/roms_avg_20210201Z12_0.05deg_flow.nc \
    --native data/processed/roms/roms_avg_20210201Z12.nc

python scripts/check_cmems_product.py data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc \
       --raw data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc
```

The ROMS checker independently recomputes vertical interpolation and verifies layer
direction; the regridded checker verifies product structure and compares sampled
points against a fresh bilinear interpolation of the native product (exit code 1 on
any FAIL). `scripts/preview_roms_product.py` handles both native and 1D-lat/lon
regridded tracer files (matplotlib only, no network). `scripts/inspect_cmems_file.py`
is a fast header/slice dump for new downloads.

`scripts/extract_roms_bottom_depth.py` is a standalone extractor for a raw ROMS
daily file: it writes `h`/`mask_rho`/`bottom_depth` on a 1D lat/lon grid without
horizontal interpolation, preserving `h` in float64. Optional flags:
`--include-sigma-bottom`, `--resolution` + `--method nearest|bilinear`,
`--no-compression`, `--verify`.

## Tests

`test_constants.py` keeps YAML and `constants.py` in sync; `test_depth_interp.py` pins
the ROMS surface-first vertical semantics and exact linear interpolation;
`test_cmems_layers.py` pins rules R1–R5; `test_settings.py` covers merge order and path
resolution; `test_roms_regrid.py` pins target axes, bilinear interpolation, sentinel
handling and output naming; `test_roms_bottom_extract.py` covers the standalone
bottom-depth extractor; `test_cli_smoke.py` checks command routing and `--help`.

## Performance (measured on this machine, 2026-12)

| Task | Scale | Time | Output |
|---|---|---|---|
| `roms-depth` (native) | 1 file, 4.1 GB, 5 vars | 4–7 min | 1.35 GB |
| `roms-depth` (`roms.regrid`, 0.05°) | 1 file, 3.9 GB, 5 vars | ~1.7 min | 33 MB + 29 MB |
| `cmems-regrid` | 28 days × 3 vars | 2.2 min | 798 MB |
| `cmems-regrid` | 28 days × 2 vars | 1.1 min | 497 MB |

Do **not** pipe long jobs through PowerShell (`... 2>&1 | Tee-Object`): the child stalls
with no output. Redirect with `*> run.log` or use `python -u`.

## Known issues / gotchas

1. `preview` downloads cartopy coastline data on first use; for offline use run
   `scripts/preview_roms_product.py`.
2. `ph` exists only in the monthly CMEMS product (`..._P1M-m`), while the other
   variables are daily; aligning them is still open.
3. CMEMS↔ROMS comparison itself is not implemented yet.
4. ROMS output keeps only one time index per input daily file and drops all non-3D
   fields (surface elevation, transports, static grids).
5. `cmems-regrid`'s default output name is always `SCS_cmems_no3_po4_si.nc` regardless
   of the input file; use `-o`, `--cmems-all`, or `run_pipeline.py` for multiple inputs.

Design history and decisions: `docs/history.md`. Technical reference:
`docs/architecture.md`. Usage: `docs/USAGE.md`. The pre-refactor tree is the git tag
`pre-refactor`.
