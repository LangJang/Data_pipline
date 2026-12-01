# SCS 数据管线 —— 现状梳理与结构优化计划

> 版本：v1（2026-12-01）
> 范围：**只做工程结构、文件组织、配置与文档的优化**。
> 明确不做：插值算法、并行/分块、数据格式（NetCDF→Zarr）、数值精度、时间轴修复逻辑本身。
> 文中所有结论都带 `文件:行号` 证据，可直接跳转核对。

---

## 执行状态（2026-12-01 更新）

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 基线 | ✅ 完成 | `pre-refactor` 标签；4 个脚本的 `--help`/`--dry-run` 输出已存档为基线 |
| P1 止血 | ✅ 完成 | **核实后纠正**：ROMS 实际是 **15 层**，README/TECHNICAL/CLAUDE/docstring 多算了一层（详见 §1.5 #1）；`environment.yml` 新增；`requirements.txt` 补 `scipy`/`numpy`/`pyyaml` |
| P2 结构迁移 | ✅ 完成 | 5 个脚本 `git mv` 进 `src/scs_pipeline/`；新增 `settings.py`/`constants.py`/`util.py`/`cli.py`/`tools.py`；`configs/default.yaml` + `local.example.yaml`；`data/{raw,interim,processed}`；`tests/`（18 项，全绿） |
| P3 去重与语义统一 | ⬜ 未开始 | 逐时间步追加写的合并、重跑语义、日志、manifest |
| P4 工程化收尾 | ⬜ 未开始 | pytest 插件、pre-commit、CI、LICENSE |

**与本文原计划的差异（已执行时调整）**

1. **argparse 没有上移到 `cli.py`**，而是每个模块保留自己的 parser（`build_parser()`），`cli.py` 只做分发。理由：改动面最小、单命令 `--help` 语义最清晰；将来要统一时再抽公共层。
2. **多了一个 `util.py`**（`elapsed`/`human_size`/`format_seconds`），原计划放在 `ncio.py`；`ncio.py` 留到 P3 与"追加写合并"一起做，避免空壳模块。
3. **`log.py` 未创建**：`print` → `log` 属于 P3 的语义统一，P2 不引入半成品。
4. **产物文件名保持不变**（`SCS_cmems_no3_po4_si.nc` 等），只改目录到 `data/processed/`，避免破坏下游 notebook；重命名留到 P5。
5. **`legacy/` 整体删除**（含 96% 重复的 `depth_interp.py`），git 历史与 `pre-refactor` 标签保留。

**实测更新（2026-12-01，合成数据跑通全链）**
- 用 12 层 × 17×17 的合成 CMEMS 文件跑完 `cmems-regrid` 三步：输出 14 层 × 82×81，压缩率 63%，耗时 1.0 s。
- 时间轴**实测解码正确**（`units = days since 2023-01-01`，值 0/1/2 → 2023-01-01/02/03）：`units` 是 step1 里 xarray 首次写盘时自动设成"距首个时间步"，step2 只改数值，两者配合等价。§2.2 中"units 可能未设置"一条据此修正——真正的风险只剩 `bottom.py` 硬编码的 `2023-01-01`。
- `preview` 首次运行会因 cartopy 在线下载 Natural Earth 海岸线而长时间无输出（已记入 CLAUDE.md 的 open issues）。

**真实数据验证发现并修复的 bug（2026-12-01，重要）**

用 5 天真实 ROMS 输出（`roms_avg_2021020xZ12.nc`，4.1 GB/天）跑 `roms-depth` 后发现产物**完全错误**：

- 真实文件的 `s_rho` 是 **由深到浅递增**（−0.9889 → −0.0111），即索引 0 是最深层；
  而 `interp_to_depth_levels` 假定 `data[0]` 是表层、`z` 由浅到深递减。
- 后果：`result[0]`（标注"表层"）取到的是底层值；13 个插值层因为 `argmax` 恒为 0、
  `k_above == k_below`，全部退化成同一个底层值；`result[-1]`（标注"底层"）反而是表层值。
  实测某点：15 层里前 14 层都是 1.22 °C，第 15 层是 27.75 °C——正好上下颠倒。
- 修复：`process_file` 读取后统一归一化为"表层在前"（`flip_vertical`，同时翻转
  `s_rho`/`Cs_r`/`s_w`/`Cs_w` 与每个 3D 变量的垂直轴）。修复后同一文件重跑，检查脚本
  11 项全 PASS，插值抽查最大误差 3.0e-06（float32 精度）。
- 该 bug 来自重构前的 legacy 代码，属"数据正确性"而非结构问题，因此不在原计划内；
  现已修复并加了回归测试 `tests/test_depth_interp.py` 与检查脚本
  `scripts/check_roms_product.py`。

---

## 0. 一句话结论

代码本身能跑（逻辑是自洽的），但这个仓库现在**不是"可复现的项目"，而是"一堆能跑的脚本 + 一份看起来像项目的文档"**：

| 维度 | 现状 | 问题 |
|---|---|---|
| 目录 | 根目录平铺 9 个活跃脚本 + 5 个 legacy | 4 类职责混在一层，无包、无入口 |
| 路径 | 6 处配置来源、3 种路径基准 | 换台机器/换目录就跑不起来 |
| 文档 | 6 份 Markdown 描述同一条管线 | 已有 3 处事实性错误（ROMS 层数、脚本名、环境路径） |
| 环境 | 文档写的 `D:/PYTHON/envs/copernicus` 在本机**不存在** | 连"照着 README 跑一遍"都做不到 |
| 质量保障 | 0 测试、0 日志、无产物清单 | 无法证明重构前后行为一致 |

---

## 1. 现状梳理（As-Is）

### 1.1 文件清册

**活跃脚本（1,933 行）**

| 文件 | 行数 | 角色 | 读写 | 执行方式 |
|---|---:|---|---|---|
| `simple_download.py` | 89 | CMEMS 下载 | 网络 → `./*.nc`（当前目录） | 改顶部常量后 `python` |
| `process_cmems.py` | 522 | CMEMS 三步处理 | 输入 → 中间 → 最终 | argparse + `config.py` 开关 |
| `extract_cmems_bottom.py` | 475 | CMEMS 底层提取 | 3 个输入 → 1 个输出 | argparse，输入目录锚定脚本位置 |
| `case_01_process_roms.py` | 506 | ROMS sigma→z | 目录批处理 | argparse，绝对路径 |
| `view.py` | 273 | 查看 + 三合一预览图 | 只读 + 出 png | argparse，CWD 相对 |
| `check_input.py` | 21 | 并排打印 ROMS/CMEMS 结构 | 只读 | **import 即执行**，无 `main()` |
| `find.py` | 10 | 探测 CMEMS 数据集变量 | 网络 | **import 即执行** |
| `look.py` | 10 | 快速 dump 一个文件 | 只读 | **import 即执行** |
| `config.py` | 27 | 5 个绝对路径 | — | 被 import |

**归档（860 行，`legacy/`）**：`02_process_cmems.py`、`compress_cmems.py`、`debug.py`、`debug2.py`、`depth_interp.py`。

> `legacy/depth_interp.py`（499 行）与 `case_01_process_roms.py`（506 行）**逐行 diff 只差 18 行**，约 96% 是同一份代码。这是仓库里最大的一块死代码。

**文档（6 份）**：`README.md`、`TECHNICAL.md`、`CLAUDE.md`、`docs/CMEMS_processing.md`、`docs/CMEMS_bottom_extraction.md`、`docs/ROMS_processing.md`。

### 1.2 数据血缘：两条链，终点没有汇合

```
CMEMS 原始 (0.25°, 50+ 层)
  └─ simple_download.py ──► SCS_BGC_*.nc              (落盘位置 = 当前工作目录)
       ├─ process_cmems.py
       │     step1 插值 ──► .cmems_temp.nc  (0.05° × 14 层)
       │     step2 时间修复 ──► 原地改写 time 变量
       │     step3 压缩  ──► SCS_cmems_*.nc  (float32 + zlib)
       │
       └─ extract_cmems_bottom.py ──► SCS_bottom_cmems.nc  (2D+time, 无 depth 维)

ROMS 原始 (sigma, Arakawa-C)
  └─ case_01_process_roms.py ──► roms_avg_*Z12.nc (15 层: 14 固定 + 1 底层)

        ┌─────────────────┴─────────────────┐
        │  14 层标准深度是唯一的"共同语言"   │
        └─────────────────┬─────────────────┘
                          ▼
                    对比分析 ……  ← 【不存在】
```

**关键发现：管线在"统一到 14 层"就结束了，README 承诺的"direct comparison"没有任何代码。** 仓库里没有一个脚本做 ROMS↔CMEMS 的层对层差值、统计或绘图。这是结构上最大的缺口——两头都造好了，中间的"合流"是人工在别处做的。

### 1.3 代码依赖：`config.py` 是个半废弃的中心

```
config.py ──► check_input.py ✓ (roms_file, pre_cmes_file)
          ├─► process_cmems.py ✓ 但仅 --config-input 显式开启
          ├─► view.py ✗ import 了，全文件一次都没用（view.py:26）
          └─► legacy/02_process_cmems.py ✓

case_01_process_roms.py ── 自带 INPUT_DIR/OUTPUT_DIR (:31-32)，不读 config
extract_cmems_bottom.py ── 自带 BASE_DIR/FILE_CONFIG (:43-50)，不读 config
simple_download.py      ── 参数写在模块顶层 (:21-38)，不读 config
```

也就是说：**`config.py` 只覆盖了 5 条路径里的 2 条真正生效的；其余脚本各自为政。** 文档（README:20、TECHNICAL.md:435-445）却把它描述成"所有输入/输出路径集中管理"。

### 1.4 路径基准：三种约定并存

| 基准 | 文件 | 后果 |
|---|---|---|
| 相对**当前工作目录** | `process_cmems.py:42-43`、`view.py:32`、`look.py:6` | 在 `docs/` 下执行就找不到文件 |
| 相对**脚本所在目录** | `extract_cmems_bottom.py:49-50` | 与上面互斥，同一批输入两个基准 |
| **硬编码绝对路径** | `config.py:27-33`、`case_01_process_roms.py:31-32` | 指向上一个项目目录 |

已实测：`config.py` 与 `case_01` 里的 `D:/ChatWithAI/...`、`D:/ROMS`、`E:/ROMS` **全部不存在**；仓库内也没有 `output/` 目录。

### 1.5 文档与代码的已知不一致（已核实）

| # | 文档说 | 代码是 | 证据 |
|---|---|---|---|
| 1 | ROMS 输出 **16 层**（表层 + 14 插值 + 底层） | **15 层**（0 m 表层 + 13 个插值层 + 底层）。`N_INTERP_DEPTHS = len([20…400]) = 13`，`N_TOTAL = 15` | `README.md:111,168`、`TECHNICAL.md:88,316,371`、`CLAUDE.md`、`case_01_process_roms.py:7,41,44`（正解见 `docs/ROMS_processing.md:64`） |
| 2 | CMEMS 处理器名为 `02_process_cmems.py` | 实际是 `process_cmems.py` | `CLAUDE.md`（Data source 1 节）vs 根目录 |
| 3 | "`python process_cmems.py` 使用 config.py 默认路径" | 默认走 argparse 的 CWD 相对路径，要加 `--config-input` 才用 config | `process_cmems.py:15` vs `:42-43`、`:513-516` |
| 4 | `view.py` 从 `config.py` 取默认路径 | 硬编码 `DEFAULT_FILE`，`config` 导入后未使用 | `view.py:26,32` |
| 5 | 依赖含 `scipy`、`pyyaml` | `requirements.txt` 两者都没有，但 `extract_cmems_bottom.py:36` import scipy | `requirements.txt` |
| 6 | 环境 `D:/PYTHON/envs/copernicus` | 本机不存在（conda 环境有 9 个，无 copernicus） | README:53、CLAUDE.md:9、`.vscode/settings.json:4` |
| 7 | `step2` 会把 time 的 `units` 设为 `days since {time_start}` | 代码只写了 `0..N-1` 索引，**没有设置 units** | `process_cmems.py:286-288` vs `:321-327` |

第 7 条不只是文档问题：**如果 units 确实没被设成起始日期，最终产物的时间轴解码出来是错的**（时间值成了 1970/1950 基准上的第 0..N 天）。这条属于"数据内部"，本阶段不修，但必须登记为待验证项（见 §2.2）。

### 1.6 重复与共用（结构债）

| 重复项 | 出现位置 | 说明 |
|---|---|---|
| 14 层深度常量 | `process_cmems.py:51`、`case_01_process_roms.py:42`、`legacy/02_process_cmems.py:17`、4 份文档 | 改一层要改 7 个地方 |
| `_elapsed()` / `human_size()` | `process_cmems.py:70,89`、`extract_cmems_bottom.py:60,70` | 逐字符相同 |
| **逐时间步"追加写入"** | `process_cmems.py:246-259`、`extract_cmems_bottom.py:496-514` | 同一套低层 netCDF4 技巧写了两遍，且第二份把参考日期硬编码成 `2023-01-01`（`:501`） |
| 压缩参数 | 两处 `COMPRESS_LEVEL = 5` | — |
| 原子写 | `case_01` 有 tmp+rename，另两个直接写最终路径 | 崩溃后留下半成品，两种语义 |

### 1.7 隐性契约（最容易踩坑的地方）

1. **文件名即接口**：`extract_cmems_bottom.py:43-47` 的 `FILE_CONFIG` 硬编码了三个输入文件名，而 `simple_download.py:38` 的输出名是另一个（`SCS_BGC_2020-2022.nc`）。下载参数与处理参数**没有任何共同来源**。
2. **时间轴口径**：`process_cmems` 写的是"索引+units"，`extract_cmems_bottom` 写的是"距 2023-01-01 的天数"，`case_01` 是逐文件独立文件。三个产物时间轴口径不同，合流时必须人工对齐。
3. **底层哨兵值**：ROMS 用 `-99999`（`case_01:47`），CMEMS 用 `NaN`（`extract:514`）。同一物理概念两种缺失表示。
4. **ROMS 输出 15 层、CMEMS 输出 14 层**：索引 0–13 一一对应，ROMS 的索引 14（底层）没有对应物——这个规则只写在文档里，代码里没有断言。

---

## 2. 问题分级

### S1 — 阻断级（现在这台机器上跑不起来）

| ID | 问题 | 影响 |
|---|---|---|
| S1-1 | 文档指定环境不存在，且无 `environment.yml` | 无法复现；新人 0% 成功率 |
| S1-2 | `config.py` / `case_01` 的绝对路径全部失效 | 默认参数直接 FileNotFound |
| S1-3 | `view.py:33` 默认变量 `temp`，但默认文件 `SCS_bottom_cmems.nc` 里只有 `*_bottom` 变量 | 裸运行 `python view.py` 直接 `sys.exit(1)`（`view.py:139-142`），默认配置自相矛盾 |
| S1-4 | 三种 CWD 基准混用 | 在任何非根目录执行都可能失败 |

### S2 — 结构级（本计划主要解决）

- 根目录平铺，职责混杂（下载/变换/提取/查看/一次性探针）
- 无 Python 包、无统一入口，`python xxx.py` 九个入口
- 配置 6 处来源、常量 3 处重复、工具函数 2 处重复、追加写逻辑 2 份
- 命名混乱：`case_01_`、`02_`、`pre_cmes_file`（少一个 m）、`debug2.py`
- 一个脚本两种执行语义（import 即执行 vs `main()`）
- 重跑语义不一致（跳过 / 覆盖 / 无保护）

### S3 — 维护级

- 文档 6 份、3 处事实错误、无单一真相源
- `requirements.txt` 缺 `scipy`；`numpy` 为隐式依赖
- legacy 96% 重复代码，仍被文档当作"历史参考"
- 无测试、无 CI、无日志、无产物清单（provenance）
- 无 LICENSE 文件（README 声明 MIT）

### 2.2 登记但本阶段不修（数据内部）

| 项 | 证据 | 建议 |
|---|---|---|
| time 的 `units` 可能未按文档设置，最终产物时间解码存疑 | `process_cmems.py:321-327` vs `:286-288` | **先用真实产物验证一次**；若确认为 bug，单独开一个"数据修复"任务 |
| `extract_cmems_bottom.py:501` 参考日期硬编码 `2023-01-01` | 换时间范围即错位 | 同上 |
| ROMS 底层用 `-99999` 而非 `_FillValue` | `case_01:47` | 与上一项一起评估，避免改一次动三处 |

---

## 3. 目标结构（To-Be）

### 3.1 目录树

```
Data_pipline/
├── pyproject.toml                  # 包元数据 + console_scripts 入口
├── environment.yml                 # ★ 重建 copernicus 环境（S1-1）
├── requirements.txt                # 保留，供 pip 用户
├── README.md                       # 唯一"上手"文档（含一张流程图）
│
├── configs/
│   ├── default.yaml                # ★ 唯一配置真相源
│   └── local.example.yaml          # 机器相关路径，复制为 local.yaml（git-ignored）
│
├── docs/
│   ├── architecture.md             # ← TECHNICAL.md（缩到"架构+数据流"）
│   ├── conventions.md              # ★ 深度层/坐标系/缺失值/时间轴/命名约定
│   ├── cmems.md                    # ← docs/CMEMS_processing.md
│   ├── cmems_bottom.md             # ← docs/CMEMS_bottom_extraction.md
│   ├── roms.md                     # ← docs/ROMS_processing.md（层数已正确，补索引/口径）
│   └── decisions/                  # 重构记录（本文件归档到这里）
│
├── src/scs_pipeline/
│   ├── __init__.py
│   ├── __main__.py                 # python -m scs_pipeline
│   ├── cli.py                      # 唯一的 argparse 所在
│   ├── settings.py                 # YAML 加载 + 路径解析 + 校验（取代 config.py）
│   ├── constants.py                # ★ STANDARD_DEPTHS / GRID_RES / COMPRESS / FILL
│   ├── ncio.py                     # ★ 追加写、time 编码、原子写、压缩（唯一实现）
│   ├── log.py                      # 统一 logger（取代 print）
│   ├── cmems/
│   │   ├── download.py             # ← simple_download.py
│   │   ├── regrid.py               # ← process_cmems.py（step1/2/3 原样搬入）
│   │   └── bottom.py               # ← extract_cmems_bottom.py
│   ├── roms/
│   │   └── depth.py                # ← case_01_process_roms.py（去掉 case_01）
│   └── viz/
│       └── preview.py              # ← view.py
│
├── tests/
│   ├── test_constants.py           # 14 层 / ROMS 15 层 / 哨兵值的契约测试
│   ├── test_settings.py            # 路径解析（相对项目根）、缺文件报错
│   └── test_cli_smoke.py           # 每个子命令 --help / --dry-run
│
├── data/                           # git-ignored，只有 .gitkeep
│   ├── raw/{cmems,roms}/
│   ├── interim/
│   └── processed/
│
└── legacy/                         # 只读归档 + 一份 README 说明"为什么还留着"
```

**关键点**

1. `src/` 布局 + 包名，使 `import scs_pipeline` 与执行位置无关 → 根除 S1-4。
2. `data/` 三个分区让"原始 / 中间 / 成品"在物理上分开，`.gitignore` 只需一条 `data/`。
3. `configs/default.yaml` + `local.yaml` 覆盖，机器相关路径不进版本库 → 根除 S1-2。
4. `docs/conventions.md` 成为 14 层、哨兵值、时间轴的**唯一真相源**，其他文档只能引用它。

### 3.2 旧 → 新 迁移映射

| 现文件 | 去向 | 变更类型 |
|---|---|---|
| `config.py` | `src/scs_pipeline/settings.py` + `configs/default.yaml` | 重写（薄） |
| `simple_download.py` | `src/scs_pipeline/cmems/download.py` | 参数外移，逻辑不动 |
| `process_cmems.py` | `src/scs_pipeline/cmems/regrid.py` + `cli.py` | 函数体原样搬，argparse 上移 |
| `extract_cmems_bottom.py` | `src/scs_pipeline/cmems/bottom.py` | `FILE_CONFIG` → YAML |
| `case_01_process_roms.py` | `src/scs_pipeline/roms/depth.py` | 改名，逻辑不动 |
| `view.py` | `src/scs_pipeline/viz/preview.py` | 去掉无用的 `import config` |
| `check_input.py` | `cli.py` 的 `inspect` 子命令 | 合并 |
| `find.py` | `cli.py` 的 `probe --dataset-id` | 合并 |
| `look.py` | **删除**（`view.py` 已覆盖） | 删除 |
| `legacy/depth_interp.py` | **删除**（96% 与 `roms/depth.py` 重复） | 删除，git 历史可回溯 |
| `legacy/{02_process_cmems,compress_cmems,debug,debug2}.py` | `legacy/` 保留 + README 说明 | 冻结 |
| `TECHNICAL.md` | `docs/architecture.md` | 拆分 + 修正 |
| `docs/CMEMS_processing.md` | `docs/cmems.md` | 删掉与 `conventions.md` 重复的层表 |
| `docs/ROMS_processing.md` | `docs/roms.md` | 保留（层数正确），补索引与哨兵值口径 |
| `CLAUDE.md` | 保留（工具受益），改为指向新结构 | 更新 |

### 3.3 配置单一真相源（示例）

```yaml
# configs/default.yaml
project:
  root: .                      # 相对项目根解析
  data_dir: data

grid:
  standard_depths: [0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400]
  resolution: 0.05
  compression: {complevel: 5, shuffle: true, dtype: float32}

cmems:
  raw_dir:    data/raw/cmems
  interim_dir: data/interim
  processed_dir: data/processed
  datasets:                    # 取代 extract_cmems_bottom.FILE_CONFIG
    SCS_BGC_no3_po4_si_2023-2025.nc: [no3, po4, si]
    SCS_BGC_DO_CHL_2025.nc:           [o2, chl]
    SCS_BGC_PH_2023-2025.nc:          [ph]
  time_range: ["2023-01-01", "2023-12-31"]

roms:
  raw_dir:  data/raw/roms
  out_dir:  data/processed/roms
  pattern:  "roms_avg_*Z12.nc"
```

解析规则（`settings.py` 里三条硬规则）：
1. 所有相对路径一律相对 **项目根**（由 `pyproject.toml` 位置确定），不相对 CWD。
2. `configs/local.yaml` 存在则深度覆盖 `default.yaml`。
3. 启动即校验：输入目录缺失、深度层非递增、压缩级别越界 → 立刻报错并给出修复提示。

### 3.4 需要固化的约定（写进 `docs/conventions.md`）

| 约定 | 值 |
|---|---|
| 标准深度层 | 14 层，`[0,20,…,400]`，CMEMS 与 ROMS 共用 |
| ROMS 额外层 | 索引 14 = 底层（哨兵 `-99999`）；固定层共 14 层（0 + 20…400） |
| CMEMS 缺失值 | `NaN`（bottom 产品同） |
| 时间轴 | ① 保留 source units 的连续时间；② 追加写必须读文件内 `units` 反推，禁止硬编码参考日期 |
| 产物命名 | `scs_<source>_<product>_<vars>_<YYYYMMDD>-<YYYYMMDD>_<res>deg_<nlev>.nc` |
| 产物清单 | 每次运行追加 `data/processed/manifest.jsonl`：输入文件、参数哈希、时间、行数、大小 |
| 重跑语义 | 统一 `--skip-existing`（默认）/`--overwrite`/`--resume`；写临时文件 + rename |

---

## 4. 分阶段实施计划

> 原则：**每一阶段单独可回滚、单独可验收**。P2 之前不改任何一行算法。

### P0 · 基线（0.5–1 h，零风险）

| 动作 | 产出 |
|---|---|
| `git tag pre-refactor` | 回滚锚点 |
| 建 `tests/test_cli_smoke.py`：跑 4 个脚本的 `--help` 和 `--dry-run`，把输出存成 golden 文本 | 行为快照 |
| 造 1 天 ROMS + 30 天 CMEMS 的小样本，跑通全链，记录产物 `sha256` 与 `xarray` 摘要 | 数值基线 |
| 记录当前环境的 `pip freeze`（若环境能建） | 环境基线 |

**验收**：`pre-refactor` 标签存在；小样本产物哈希入档。

### P1 · 止血：文档与配置对齐（0.5–1 h，零风险，可独立交付）

| 动作 |
|---|
| 修正 `README.md` / `TECHNICAL.md` / `CLAUDE.md` / `case_01` docstring 的 16 → **15 层** |
| 修正 `CLAUDE.md` 中 `02_process_cmems.py` → `process_cmems.py` |
| `requirements.txt` 补 `scipy`、`numpy`；新增 `environment.yml`，把 env 名与路径写对 |
| 文档里的失效绝对路径改为占位符 `<PROJECT_ROOT>/…` 并说明取代方法 |
| README 顶部加"当前状态"提示（哪些路径需先配置） |

**验收**：`grep -r "ChatWithAI\|D:/ROMS\|E:/ROMS" docs README.md CLAUDE.md` 无结果；`grep -rn "16 层\|16 fixed\|× 16" *.md docs` 无结果。

### P2 · 结构迁移（2–4 h，纯搬移）

| 动作 | 注意 |
|---|---|
| 建 `src/scs_pipeline/{cmems,roms,viz}`、`configs/`、`data/`、`tests/` | 用 `git mv`，保历史 |
| 5 个脚本搬入模块，**函数体逐字不动**，只改 import 与 `__file__` 相关行 | 便于 diff 审查 |
| 新增 `constants.py`、`ncio.py`、`settings.py`、`cli.py` | 先做"壳"，暂时仍调用旧函数 |
| 删除 `look.py`、`legacy/depth_interp.py` | 已在 git 历史中 |
| 更新 `README` 目录树 + 命令示例 | |

**验收**：P0 的 two 类基线**全部一致**——
- 干跑文本 diff 为空；
- 小样本产物 `xarray.testing.assert_allclose` 通过，且 `attrs`/`encoding` 关键字段一致。

**回滚**：`git reset --hard pre-refactor`（P2 内不做行为改动，回滚无损）。

### P3 · 去重与语义统一（2–3 h）

| 动作 |
|---|
| `constants.py`：14 层、分辨率、压缩、哨兵值、`-99999` 语义，全部单点定义；文档引用它 |
| `ncio.py`：合并两份"逐时间步追加写"，参考日期改为**从文件 `units` 反推**；统一原子写 |
| 三个处理器的重跑语义统一为 `--skip-existing`/`--overwrite`/`--resume` |
| `print` → `log.py`，输出带时间戳、级别、阶段编号 |
| 每次运行写 `manifest.jsonl`（输入、参数哈希、产物、耗时） |

**验收**：`grep -rn "TARGET_DEPTH\|COMPRESS_LEVEL = " src/` 只在 `constants.py` 命中；`grep -rn "2023-01-01" src/` 只在配置/示例命中。

### P4 · 工程化收尾（2–4 h，可延后）

- `pytest` 全绿 + `pre-commit`（ruff / black，行宽 100）
- `environment.yml` 锁版本，`README` 写明"3 条命令重建环境"
- CI（可选）：只在 PR 上跑 lint + 单测，不跑数据
- 补 `LICENSE`
- 归档本文件到 `docs/decisions/`

### P5 · 后续（不在本次范围）

- `Snakemake`/`DAG`：当 ROMS 目录变成"每天一个文件、跨年千个"时再上，现在不需要
- **补齐缺失的"合流"模块**：ROMS↔CMEMS 层对层对比、统计、出图（这才是项目真正的目标）
- 数据格式与并行（Zarr / dask）——属于你说的"数据内部"

---

## 5. 风险与对策

| 风险 | 概率 | 对策 |
|---|---|---|
| 搬文件导致外部 notebook / 脚本 import 失效 | 中 | 阶段 P2 保留 `scripts/*.py` 三行薄封装转发到模块，给一个版本周期 |
| `*.nc` 已被 gitignore，`git mv` 不涉及数据但**误删数据不可恢复** | 中 | 迁移前确认 `data/` 之外无 `.nc`；删除操作只针对 `.py` |
| 环境重建后 `copernicusmarine` 版本漂移，下载行为变化 | 中 | `environment.yml` 锁 `copernicusmarine` 主版本；P0 已记录 `pip freeze` |
| P3 改动追加写逻辑会触碰时间轴 | 高 | P3 的 `ncio.py` 必须在 P0 小样本上做逐值比对，不做"顺手修 bug" |
| 文档合并丢信息 | 低 | 合并前把旧文档 `git mv` 到 `docs/archive/`，不直接删 |

---

## 6. Top 5 —— 现在就能做（合计 < 1 h）

1. `git tag pre-refactor`（30 秒，先有回滚点）
2. 修 `README.md` / `TECHNICAL.md` / `CLAUDE.md` 的 16 → 15 层（1 分钟，收益最高的一处文档修正）
3. `requirements.txt` 补 `scipy`（1 分钟）
4. `view.py`：删掉未使用的 `import config`，把 `DEFAULT_VAR` 改成与默认文件匹配的 `no3_bottom`（2 分钟）
5. 把 `case_01_process_roms.py` 和 `config.py` 里失效的绝对路径改成 `data/raw/...` 相对路径（5 分钟，为 P2 铺路）

---

## 7. 需要你拍板的 4 件事

| ID | 决策 | 选项 | 我的建议 |
|---|---|---|---|
| D1 | 是否改成 `src/` 包 + 统一 CLI | A 完整包化 / B 仅目录整理保留脚本 | **A**。收益是根除路径问题、可测试；成本 2–4 h |
| D2 | 配置格式 | A `configs/*.yaml` / B 继续 `config.py` | **A**。但若你更习惯改 Python 常量，B 也可接受，只需保证"单一来源" |
| D3 | 原始数据放哪 | A 仓库内 `data/raw/` / B 继续外部盘 `D:\...` | **A**（外部盘用 `local.yaml` 指过去） |
| D4 | `legacy/` 怎么处理 | A 全删（git 留史）/ B 归档只读 | **A**。96% 重复的 `depth_interp.py` 没有参考价值 |

---

## 8. 本阶段明确不做

- 插值算法、外推策略、水平/垂直分辨率的任何改动
- 时间轴修复逻辑的修正（仅登记，见 §2.2）
- 并行化、分块、dask、Zarr
- 数据精度、压缩级别调整
- 任何 NetCDF 内容的改写或重跑
