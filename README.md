# SCS Oceanographic Data Pipeline

South China Sea (SCS) oceanographic data pipeline — downloads Copernicus Marine (CMEMS) biogeochemical/physical reanalysis data and processes ROMS model output into a unified depth-level framework for direct comparison.

**南海海洋数据处理管线** — 下载 Copernicus Marine (CMEMS) 生物地球化学/物理再分析数据，处理 ROMS 模型输出，将二者统一到标准深度层以便直接对比分析。

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Conda](https://img.shields.io/badge/Conda-scs-green.svg)](environment.yml)

---

## 目录结构 | Directory Structure

```
Data_pipline/
├── pyproject.toml                  # 包元数据、依赖、console entry point
├── environment.yml                 # 可复现的 conda 环境（推荐）
├── requirements.txt                # pip 依赖（不含 copernicusmarine）
├── README.md
│
├── configs/
│   ├── default.yaml                # ★ 唯一配置真相源（路径/深度/压缩/数据集）
│   └── local.example.yaml          # 机器相关路径示例 → 复制为 local.yaml（git-ignored）
│
├── src/scs_pipeline/               # 唯一的 Python 包
│   ├── cli.py                      # 命令分发：scs-pipeline <command>
│   ├── settings.py                 # YAML 加载 / 路径解析 / 校验
│   ├── constants.py                # 深度层、哨兵值、压缩参数的唯一定义
│   ├── util.py                     # 控制台格式化小工具
│   ├── tools.py                    # inspect / probe 子命令
│   ├── cmems/
│   │   ├── download.py             # CMEMS 子集下载
│   │   ├── regrid.py               # 插值 → 时间修复 → 压缩
│   │   └── bottom.py               # 底层提取（逐格点最深有效层）
│   ├── roms/
│   │   └── depth.py                # sigma 坐标 → 固定深度层
│   └── viz/
│       └── preview.py              # 文件信息 + 三合一预览图
│
├── tests/                          # pytest 兼容；无 pytest 时 python tests/run.py
│   ├── test_constants.py           # 深度层契约（14 / 15 / 哨兵值）
│   ├── test_settings.py            # 路径解析、配置合并、校验报错
│   └── test_cli_smoke.py           # 每个子命令的 --help 与分发
│
├── data/                           # git-ignored（首次运行自动创建）
│   ├── raw/{cmems,roms}/           # 原始输入
│   ├── interim/                    # 中间产物
│   └── processed/                  # 最终产品
│
└── docs/
    ├── architecture.md             # 架构与技术参考（原 TECHNICAL.md）
    ├── CMEMS_processing.md
    ├── CMEMS_bottom_extraction.md
    ├── ROMS_processing.md
    └── PLAN-refactor.md            # 本次重构的现状梳理与计划
```

> `legacy/` 中的旧脚本已在 `pre-refactor` 标签留存于 git 历史中，工作区不再保留。

## 快速开始 | Quick Start

### 1. 环境 | Environment

```bash
conda env create -f environment.yml
conda activate scs
pip install -e .                 # 安装 scs-pipeline 命令
```

或使用已有环境：`pip install -e .`（核心依赖见 `pyproject.toml`）。

### 2. 配置 | Configure

默认配置在 `configs/default.yaml`（路径相对于项目根，与当前工作目录无关）。
机器相关路径（如外部盘）写到 `configs/local.yaml`：

```bash
copy configs\local.example.yaml configs\local.yaml
```

### 3. 运行 | Run

```bash
scs-pipeline --help                        # 命令列表
scs-pipeline <command> --help              # 每个命令的参数

# 下载 CMEMS 子集
scs-pipeline download
scs-pipeline download --dry                # 只看参数

# CMEMS: 0.05° × 14 层 → 时间修复 → 压缩
scs-pipeline cmems-regrid
scs-pipeline cmems-regrid --time 2023-01-01 2023-12-31
scs-pipeline cmems-regrid --dry-run

# CMEMS 底层（2D + time，无 depth 维）
scs-pipeline cmems-bottom

# ROMS: sigma → 固定深度层（15 层）
scs-pipeline roms-depth
scs-pipeline roms-depth -i data/raw/roms -o data/processed/roms --start-date 20230101

# 查看 / 出图
scs-pipeline preview data/processed/SCS_cmems_no3_po4_si.nc --plot

# 检查文件结构 / 探查数据集
scs-pipeline inspect
scs-pipeline probe --dataset-id cmems_mod_glo_bgc_my_0.25deg_P1D-m
```

也可以用模块方式调用：`python -m scs_pipeline cmems-regrid --dry-run`。
全局 `--config` 必须写在命令之前：`scs-pipeline --config configs/local.yaml cmems-bottom`。

## 数据流程 | Data Pipeline

```
CMEMS 原始 (0.25°, 50+ 层)
  └─ download ──► data/raw/cmems/*.nc
       ├─ cmems-regrid ──► data/processed/SCS_cmems_*.nc   (0.05° × 14 层)
       └─ cmems-bottom ──► data/processed/SCS_bottom_cmems.nc (2D + time)

ROMS 原始 (sigma, Arakawa-C)
  └─ roms-depth ──► data/processed/roms/*.nc               (15 层)

        ┌─────────────────┴─────────────────┐
        │  14 层标准深度是唯一的"共同语言"   │
        └─────────────────┬─────────────────┘
                          ▼
                    对比分析（尚未实现）
```

## 标准深度层 | Standard Depth Levels

CMEMS 与 ROMS 共用的 14 层网格（米）：

```
0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400
```

- **CMEMS 产品**：恰好这 14 层。
- **ROMS 产品**：同样 14 层（0 m 取顶部 sigma 层）**再加 1 个底层**（最深 sigma 层，深度坐标标记为 `-99999`），共 **15 层**。索引 0–13 与 CMEMS 一一对应，索引 14 为 ROMS 独有。

## 坐标约定 | Coordinate Conventions

| Aspect | CMEMS | ROMS |
|--------|-------|------|
| Horizontal grid | Regular 0.05° lat/lon | Arakawa-C staggered (RHO/U/V/W) |
| Vertical coordinate | z-level (depth in meters) | Sigma (terrain-following, Vtransform=2) |
| Depth range | 0–400 m (14 standard levels) | Variable (bathymetry-dependent) |
| Resolution | 0.05° after processing | ~2 km (1668×2340) |

## 测试 | Tests

```bash
pytest                    # 推荐
python tests/run.py       # 没装 pytest 时的后备运行器
```

## 校验产物 | Verify a product

```bash
python scripts/check_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
```

检查维度/深度坐标、与原始文件的坐标一致性、**层序方向**、独立重算的垂向插值误差、填充覆盖；
任何一项 FAIL 时退出码为 1。改过 `roms/depth.py` 后都应跑一遍。

出预览图（纯 matplotlib，不联网、不依赖 cartopy）：

```bash
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
```

生成同目录 `<产物名>_preview.png`：表层 / 200 m / 400 m 水平分布 + 中心点的垂向剖面。

## 文档 | Documentation

- **[docs/USAGE.md](docs/USAGE.md)** — 使用手册：命令、参数、目录约定、常见情况
- **[docs/PLAN-refactor.md](docs/PLAN-refactor.md)** — 现状梳理、问题清单与重构计划
- **[docs/architecture.md](docs/architecture.md)** — 架构与技术参考
- **[docs/CMEMS_processing.md](docs/CMEMS_processing.md)** — CMEMS 处理细节
- **[docs/CMEMS_bottom_extraction.md](docs/CMEMS_bottom_extraction.md)** — 底层提取算法
- **[docs/ROMS_processing.md](docs/ROMS_processing.md)** — ROMS sigma → z 插值
- **[CLAUDE.md](CLAUDE.md)** — AI 助手上下文

## License

MIT
