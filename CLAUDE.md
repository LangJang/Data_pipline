# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

South China Sea (SCS) oceanographic data pipeline — downloads Copernicus Marine (CMEMS) biogeochemical/physical reanalysis data and processes ROMS model output, unifying both to common depth levels for comparison. Inputs are large NetCDF files (GB-scale). Outputs go to `data/processed/`.

The project is a Python package with one CLI; there are no loose scripts in the repository root.

## Python environment

```bash
conda env create -f environment.yml
conda activate scs
pip install -e .
```

Core dependencies: `xarray`, `netCDF4`, `numpy`, `scipy`, `pyyaml`, `matplotlib`, `cartopy`, `tqdm`; `copernicusmarine` only for `download` / `probe` (`pip install -e ".[download]"`).

> The environment path once documented here (`D:/PYTHON/envs/copernicus`) no longer exists; `environment.yml` replaces it.
>
> On **this** machine the `scs` env was created with
> `conda create -n scs --clone base` + `pip install scipy pyyaml pytest` +
> `pip install -e .` (2026-12-01), because `base` already carried the heavy
> stack (xarray, netCDF4, matplotlib, cartopy). Interpreter:
> `D:\python\conda\envs\scs\python.exe`.

## Commands

```bash
scs-pipeline --help                 # list commands
scs-pipeline <command> --help       # command-specific options
python -m scs_pipeline <command>    # equivalent module form
```

| Command | Module | Purpose |
|---------|--------|---------|
| `download` | `src/scs_pipeline/cmems/download.py` | CMEMS subset download |
| `cmems-regrid` | `src/scs_pipeline/cmems/regrid.py` | interp to 0.05° × 14 depths → repair time → compress |
| `cmems-bottom` | `src/scs_pipeline/cmems/bottom.py` | per-pixel deepest valid layer → 2D+time product |
| `roms-depth` | `src/scs_pipeline/roms/depth.py` | ROMS sigma → fixed depth levels |
| `preview` | `src/scs_pipeline/viz/preview.py` | file info + 3-panel preview plot |
| `inspect` / `probe` | `src/scs_pipeline/tools.py` | file structure dump / CMEMS dataset exploration |

All commands accept `--dry-run` (or `--dry` for `download`) except `preview`.
The global `--config PATH` must precede the command name.

## Configuration

- `configs/default.yaml` is the single source of truth for paths and knobs.
- `configs/local.yaml` (git-ignored) deep-merges on top; start from `configs/local.example.yaml`.
- Every relative path resolves against the **project root** (the directory holding `pyproject.toml`), never against the current working directory. `settings.project_root()` honours the `SCS_PIPELINE_ROOT` env var.
- `settings.load_settings()` validates the merged config (monotonic depths, positive resolution, complevel 1–9) and raises `ConfigError` with an actionable message.
- Modules read defaults via `settings.get_settings()` inside `main()`, so importing a module never reads files.

## Data layout

```
data/raw/cmems/      raw CMEMS downloads
data/raw/roms/       ROMS daily files (roms_avg_*Z12.nc)
data/interim/        intermediate products
data/processed/      final products
```

Product filenames are unchanged from the pre-refactor pipeline (e.g. `SCS_cmems_no3_po4_si.nc`, `SCS_bottom_cmems.nc`, `roms_avg_*Z12.nc`) so existing notebooks keep working.

## Conventions (see `src/scs_pipeline/constants.py`)

- **14 standard depths** `[0, 20, …, 400]` m are shared by CMEMS and ROMS. Defined once as `constants.STANDARD_DEPTHS`; `configs/default.yaml` must match it (enforced by `tests/test_constants.py`).
- **ROMS output has 15 levels**, not 16: 0 m surface + 13 interpolated depths + 1 bottom layer (`depth = -99999`). Indices 0–13 align with CMEMS; index 14 is ROMS-only.
- **Missing values**: CMEMS products use `NaN`; ROMS arrays use `float32(1e37)` and the `-99999` depth flag.
- **ROMS geometry**: sigma (terrain-following) on Arakawa-C; RHO/U/V/W grids each interpolate on their own horizontal grid. Depth comes from `zeta`, `h`, `s`, `Cs`, `hc` via Vtransform=2: `z = ζ + (ζ + h) * (hc·σ + h·Cs(σ)) / (hc + h)`.
- **ROMS vertical order**: in the real files `s_rho` runs **bottom → top** (−0.99 → −0.01), but `interp_to_depth_levels` assumes `data[0]` is the surface layer and `z` decreasing. `process_file` normalizes with `flip_vertical` (`s_rho[::-1]` + `data[::-1]`). **Do not remove that flip** — without it every interpolated level collapses to the bottom value and level 0 becomes the deepest layer (this actually happened; see `docs/PLAN-refactor.md`).

## Tests

```bash
pytest                   # supported entry point (config in pyproject.toml)
python tests/run.py      # fallback runner when pytest is unavailable
```

`tests/test_constants.py` is the contract test for depth grids and for `configs/default.yaml` staying in sync with `constants.py`. `tests/test_depth_interp.py` pins the vertical-interpolation semantics on a synthetic linear profile.

## Verifying a ROMS product

```bash
python scripts/check_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
```

Checks structure, coordinates, **layer orientation**, an independent re-interpolation over a sampled window (tolerance 5e-3), and fill coverage. Exit code 1 on any FAIL. Run it after every change to `roms/depth.py`.

```bash
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
```

Writes `<product>_preview.png` next to the product (surface / 200 m / 400 m maps +
a centre-point profile). Pure matplotlib — no cartopy, no network.

## Performance (measured on this machine, 2026-12-01)

- **ROMS**, one daily file (4.1 GB, 1668×2340×45, 5 variables) → 15 depth levels:
  **6.6 min**, **1.35 GB** output, peak RSS ≈ 4.6 GB. Five files ≈ 33 min / 6.8 GB.
- **CMEMS regrid** on a small synthetic file: ~1 s end to end.

Gotcha: do not pipe a long-running job through PowerShell
(`python -m scs_pipeline ... 2>&1 | Tee-Object -File x.log`). Python block-buffers
stdout on a pipe and the pipeline stalled the child for 27 min with no output.
Redirect instead (`... *> x.log`) or run `python -u`.

## Open issues (data-internal — tracked, deliberately not fixed yet)

1. `cmems/regrid.py` `step2_repair_time` — **measured 2026-12-01**: the time axis
   decodes correctly. xarray sets `units = "days since <first timestep>"` on the
   first write, so replacing the values with `0..N-1` is consistent. This holds
   only for a daily, continuous, gap-free axis.
2. `cmems/bottom.py` appends time steps from a hard-coded reference date
   (`2023-01-01`). The first write's units come from xarray (first timestep), so
   the appended values only line up when the data really starts on 2023-01-01.
   This is the one place where a different time range corrupts the axis.
3. Two different write strategies coexist (ROMS uses atomic tmp+rename; CMEMS
   appends in place). Unifying them is planned.
4. `preview` needs network on first use: cartopy downloads Natural Earth
   coastline/land shapefiles and looks hung on a slow link. Pre-seed
   `cartopy.config["data_dir"]` on offline machines.

Migration history and the remaining plan are in `docs/PLAN-refactor.md`; the pre-refactor tree is the git tag `pre-refactor`.
