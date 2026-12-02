# CLAUDE.md

Guidance for AI coding assistants working in this repository.

## Project overview

South China Sea oceanographic data pipeline. Downloads Copernicus Marine (CMEMS) biogeochemical
reanalysis and converts ROMS model output, producing **structurally identical 15-level products**
(14 standard depths + 1 bottom level) so the two can be compared grid point by grid point.

Everything lives in one Python package with one CLI — there are no loose scripts in the root.

## Environment

```bash
conda env create -f environment.yml     # 或用现成的 scs 环境
conda activate scs
pip install -e ".[download]"
```

`copernicusmarine` is only needed by `download` / `probe`.
On this machine the env is `D:\python\conda\envs\scs\python.exe` (cloned from base on 2026-12-01).

## Commands

```bash
scs-pipeline --help                 # list commands
scs-pipeline <command> --help       # command options
python -m scs_pipeline <command>    # same, without the console script
```

| Command | Module | Purpose |
|---------|--------|---------|
| `download` | `cmems/download.py` | CMEMS subset download |
| `cmems-regrid` | `cmems/regrid.py` | raw CMEMS → 14 standard depths + bottom, 0.05° |
| `cmems-bottom` | `cmems/bottom.py` | export legacy 2D bottom file from a 15-level product |
| `roms-depth` | `roms/depth.py` | ROMS sigma → 15 fixed depth levels |
| `preview` | `viz/preview.py` | info + 3-panel plot (needs cartopy data) |
| `inspect` / `probe` | `tools.py` | dump file structure / explore a CMEMS dataset |

The global `--config PATH` must precede the command name.
`scripts/run_pipeline.py` is the programmatic driver for ROMS/CMEMS/export/check stages.

## Configuration

- `configs/default.yaml` is the single source of truth. Layering (later wins):
  `default.yaml` → `--config FILE` → `configs/local.yaml`.
- Relative paths resolve against the **project root** (the dir with `pyproject.toml`),
  never the current working directory.
- `settings.load_settings()` validates: strictly increasing depths, positive resolution,
  complevel 1–9.
- Modules read settings via `get_settings()` inside `main()`, so importing never reads files.

## Data layout

```
data/raw/cmems/       raw CMEMS files
data/raw/roms/        ROMS daily files (roms_avg_YYYYMMDDZ12.nc)
data/processed/cmems/ CMEMS 15-level products
data/processed/roms/  ROMS 15-level products
```

## Conventions (see `src/scs_pipeline/constants.py`)

- **14 standard depths** `[0, 20, …, 400]` m, shared by both sources, defined once as
  `constants.STANDARD_DEPTHS`; `configs/default.yaml` must match (enforced by tests).
- **15 levels total**: indices 0–13 are the standard depths, index 14 is the bottom layer,
  flagged `-99999` in the depth coordinate on both sides.
- **Bottom depth** is a separate 2D field `bottom_depth`. ROMS stores the sea floor `h`;
  CMEMS stores the centre depth of the deepest valid level. The ROMS level-14 *value* sits at
  `z(s_rho_min) ≈ -0.93·h`.
- **Missing values**: CMEMS stores NaN, ROMS stores `1e37`; both carry `_FillValue`, so
  **xarray reads both as NaN**. Raw netCDF4 readers must mask themselves.
- **ROMS vertical order**: `s_rho` runs bottom → top (−0.99 → −0.01) in the real files, while
  `interp_to_depth_levels` assumes `data[0]` is the surface. `process_file` normalizes with
  `flip_vertical` (`s_rho[::-1]` + `data[::-1]`). **Never remove that flip** — without it every
  interpolated level collapses to the bottom value (this actually shipped once).
- **ROMS geometry**: Arakawa-C; RHO/U/V/W grids each interpolate on their own grid.
  Vtransform=2: `z = ζ + (ζ + h)·(hc·σ + h·Cs(σ))/(hc + h)`.

## Tests

```bash
pytest                  # 31 tests
python tests/run.py     # fallback when pytest is unavailable
```

`test_constants.py` keeps YAML and `constants.py` in sync; `test_depth_interp.py` pins the
ROMS vertical semantics; `test_cmems_layers.py` pins the CMEMS layering rules R1–R5.

## Verifying products

```bash
python scripts/check_roms_product.py  data/processed/roms/roms_avg_20210201Z12.nc
python scripts/check_cmems_product.py data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc \
       --raw data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc
```

Both recompute the expected values from the raw file and compare; exit code 1 on FAIL.
`scripts/preview_roms_product.py` renders a 4-panel figure (matplotlib only, no network).

## Performance (measured on this machine, 2026-12)

| Task | Scale | Time | Output |
|---|---|---|---|
| `roms-depth` | 1 file, 4.1 GB, 5 vars | 4–7 min | 1.35 GB |
| `cmems-regrid` | 28 days × 3 vars | 2.2 min | 798 MB |
| `cmems-regrid` | 28 days × 2 vars | 1.1 min | 497 MB |

Do **not** pipe long jobs through PowerShell (`... 2>&1 | Tee-Object`): the child stalls with no
output. Redirect with `*> run.log` or use `python -u`.

## Known issues

1. `preview` downloads cartopy coastline data on first use; offline use
   `scripts/preview_roms_product.py`.
2. Missing-value conventions differ (NaN vs 1e37) but xarray normalises both.
3. `ph` exists only in the monthly CMEMS product; aligning it with daily fields is still open.
4. CMEMS↔ROMS comparison itself is not implemented yet.

Design history and decisions: `docs/history.md`. Technical reference: `docs/architecture.md`.
Usage: `docs/USAGE.md`. The pre-refactor tree is the git tag `pre-refactor`.
