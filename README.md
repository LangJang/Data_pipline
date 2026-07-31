# SCS Oceanographic Data Pipeline

South China Sea (SCS) oceanographic data pipeline — downloads Copernicus Marine (CMEMS) biogeochemical/physical reanalysis data and processes ROMS model output into a unified depth-level framework for direct comparison.

**南海海洋数据处理管线** — 下载 Copernicus Marine (CMEMS) 生物地球化学/物理再分析数据，处理 ROMS 模型输出，将二者统一到标准深度层以便直接对比分析。

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![Conda](https://img.shields.io/badge/Conda-D:/PYTHON/envs/copernicus-green.svg)]()

---

## Directory Structure | 目录结构

```
Downloading_CEMES/
├── README.md                          # This file | 本文件
├── TECHNICAL.md                       # Technical documentation | 技术文档
├── CLAUDE.md                          # AI assistant instructions
├── requirements.txt                   # Python dependencies
├── config.py                          # Centralized file paths | 集中路径配置
│
├── downloader.py                      # CMEMS data downloader (config.yaml-based)
├── simple_download.py                 # Simplified CMEMS downloader
├── process_cmems.py                   # CMEMS unified processor (3-step pipeline)
├── extract_cmems_bottom.py            # CMEMS bottom-layer extractor
├── case_01_process_roms.py            # ROMS sigma→depth interpolator
├── view.py                            # NetCDF viewer with plotting
│
├── check_input.py                     # Compare ROMS vs CMEMS input structure
├── find.py                            # Explore CMEMS dataset variables
├── look.py                            # Quick dataset structure print
│
├── legacy/                            # Superseded scripts | 旧版脚本
│   ├── 02_process_cmems.py            #   → replaced by process_cmems.py
│   ├── compress_cmems.py              #   → replaced by process_cmems.py step 3
│   ├── debug.py                       #   → replaced by process_cmems.py step 2
│   ├── debug2.py                      #   → quick utility
│   └── depth_interp.py                #   → older ROMS processor
│
├── docs/                              # Detailed technical documents | 详细文档
│   ├── CMEMS_processing.md
│   ├── CMEMS_bottom_extraction.md
│   └── ROMS_processing.md
│
└── output/                            # Generated NetCDF files (git-ignored)
```

## Quick Start | 快速开始

### 1. Environment Setup | 环境配置

```bash
# Activate conda environment
conda activate D:/PYTHON/envs/copernicus

# Install dependencies
pip install -r requirements.txt
```

Core dependencies: `copernicusmarine`, `xarray`, `netCDF4`, `numpy`, `scipy`, `matplotlib`, `cartopy`, `pyyaml`, `tqdm`

### 2. Download CMEMS Data | 下载 CMEMS 数据

```bash
# Interactive mode
python downloader.py

# List available presets
python downloader.py --list

# Download with a specific preset
python downloader.py --preset core_env --region scs_north --time 2020-01-01 2020-12-31

# Dry-run to check parameters
python downloader.py --dry-run --preset fishery --region fishing_ground --time 2024-01-01 2024-06-30

# Simplified downloader — edit parameters inside the script, then run
python simple_download.py
python simple_download.py --dry
```

Requires `config.yaml` (not in repo) and CMEMS credentials via `CM_USERNAME`/`CM_PASSWORD` env vars or `copernicusmarine login`.

### 3. Process CMEMS Data | 处理 CMEMS 数据

```bash
# Default paths from config.py
python process_cmems.py

# Custom input/output
python process_cmems.py -i SCS_BGC_2023.nc -o ./output/SCS_final.nc

# Specific time range
python process_cmems.py --time 2023-01-01 2023-12-31

# Dry-run
python process_cmems.py --dry-run
```

Three steps run automatically: spatial-time interpolation → time-coordinate repair → precision compression.

### 4. Extract CMEMS Bottom Layer | 提取海底数据

```bash
python extract_cmems_bottom.py
python extract_cmems_bottom.py -o ./output/SCS_bottom.nc
python extract_cmems_bottom.py --time 2023-01-01 2023-12-31
```

### 5. Process ROMS Model Output | 处理 ROMS 输出

```bash
# Batch process all files in a directory
python case_01_process_roms.py -i E:\ROMS\daily\2023 -o D:\ROMS\daily\Depth_process

# Dry-run
python case_01_process_roms.py -i E:\ROMS\daily\2023 -o D:\ROMS\daily\Depth_process --dry-run

# Date range filter
python case_01_process_roms.py -i E:\ROMS\daily\2023 -o D:\ROMS\daily\Depth_process --start-date 20230101 --end-date 20230131
```

Converts ROMS sigma-coordinate output to 16 fixed-depth levels using the Vtransform=2 formula.

### 6. View Data | 查看数据

```bash
# Print file info
python view.py SCS_BGC_DO_CHL_2025.nc

# Info + 3-panel preview plot
python view.py SCS_BGC_DO_CHL_2025.nc --plot

# Specify variable, time, and depth
python view.py SCS_BGC_DO_CHL_2025.nc --var chl --time 0 --depth 0 --plot

# Batch view multiple files
python view.py output/*.nc --plot
```

## Data Pipeline Overview | 数据流程

```
┌─────────────────────────────────────────────────────────┐
│                    CMEMS Data Source                     │
│  Copernicus Marine Global Ocean Reanalysis               │
│  0.25° irregular grid, 50-75 depth levels                │
└──────────────────────┬──────────────────────────────────┘
                       │
          ┌────────────┴────────────┐
          ▼                         ▼
   downloader.py           simple_download.py
          │                         │
          └────────────┬────────────┘
                       ▼
              process_cmems.py
         ┌──────┼──────┼──────┐
         ▼      ▼      ▼      ▼
    Step 1  Step 2  Step 3   (legacy scripts in legacy/)
    Interp  Repair  Comprs
         │               │
         ▼               ▼
   0.05° × 14 depths    float32 + zlib
         │
         ├──────────────────────────┐
         ▼                          ▼
  extract_cmems_bottom.py    Standard 14-level
  (per-pixel deepest valid)  NetCDF product
         │                          │
         └──────────┬───────────────┘
                    ▼
┌─────────────────────────────────────────────────────────┐
│              ROMS Model Output                           │
│  Sigma-coordinate, Arakawa-C grid, 45 s-levels           │
└──────────────────────┬──────────────────────────────────┘
                       │
                       ▼
           case_01_process_roms.py
            (Vtransform=2 formula)
                       │
                       ▼
                16 fixed-depth levels
                (surface + 14 std + bottom)
                       │
                       ▼
┌─────────────────────────────────────────────────────────┐
│                  Unified Comparison                      │
│  14 standard depths: 0,20,40,60,80,100,120,140,160,     │
│                      200,250,300,350,400 m               │
└─────────────────────────────────────────────────────────┘
```

## Standard Depth Levels | 标准深度层

All processing targets the same 14-level grid (meters), shared between ROMS and CMEMS:

```
0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400
```

ROMS output additionally includes surface (top sigma layer, depth=0) and bottom (deepest sigma layer, flagged as -99999) levels.

## Coordinate Conventions | 坐标约定

| Aspect | CMEMS | ROMS |
|--------|-------|------|
| Horizontal grid | Regular 0.05° lat/lon | Arakawa-C staggered (RHO/U/V/W) |
| Vertical coordinate | z-level (depth in meters) | Sigma (terrain-following, Vtransform=2) |
| Depth range | 0–400 m (14 standard levels) | Variable (bathymetry-dependent) |
| Resolution | 0.05° after processing | ~2 km (1668×2340) |

## Documentation | 文档

- **[TECHNICAL.md](TECHNICAL.md)** — Comprehensive technical reference (architecture, algorithms, script reference)
- **[docs/CMEMS_processing.md](docs/CMEMS_processing.md)** — CMEMS processing pipeline details
- **[docs/CMEMS_bottom_extraction.md](docs/CMEMS_bottom_extraction.md)** — Bottom layer extraction algorithm
- **[docs/ROMS_processing.md](docs/ROMS_processing.md)** — ROMS sigma-to-Z depth interpolation
- **[CLAUDE.md](CLAUDE.md)** — AI coding assistant context (Claude Code)

## License

MIT
