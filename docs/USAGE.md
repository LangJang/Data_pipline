# 使用手册 | Usage

本文件是这条管线的完整操作说明：怎么装、每个命令干什么、产物长什么样、出了问题怎么查。

---

## 0. 三分钟上手

```powershell
conda activate scs                                  # 激活环境（没建过见 §1）
cd D:\python\SCS_\Data_pipline

scs-pipeline --version                              # 确认可用 → 0.1.0
scs-pipeline --help                                 # 看命令列表

scs-pipeline roms-depth --dry-run                   # 先看会处理哪些 ROMS 文件
scs-pipeline roms-depth                             # 真正处理
```

产物在 `data/processed/`。存疑时先跑 `--dry-run`，它只打印参数、不动数据。

---

## 1. 环境与安装

### 1.1 环境在哪

```
D:\python\conda\envs\scs\python.exe
```

没有的话：

```powershell
conda create -n scs --clone base
D:\python\conda\envs\scs\python.exe -m pip install scipy pyyaml pytest
D:\python\conda\envs\scs\python.exe -m pip install -e "D:\python\SCS_\Data_pipline"
```

### 1.2 三种调用方式（任一即可）

| 方式 | 命令 | 前提 |
|---|---|---|
| A | `conda activate scs` 然后 `scs-pipeline ...` | 需要终端里出现 `(scs)` |
| B | `conda run -n scs scs-pipeline ...` | 不需要激活 |
| C | `D:\python\conda\envs\scs\python.exe -m scs_pipeline ...` | 不需要激活，最保险 |

`scs-pipeline` 不是 Python 自带命令，而是 `pip install -e .` 生成在
`D:\python\conda\envs\scs\Scripts\` 里的启动器，**只有激活环境后才在 PATH 上**。
如果激活了仍然“找不到命令”，见 §8.1。

### 1.3 自检

```powershell
scs-pipeline --version        # scs-pipeline 0.1.0
pytest -q                     # 31 passed
```

---

## 2. 目录与文件

```
data/raw/roms/        ROMS 日均文件，命名 roms_avg_YYYYMMDDZ12.nc
data/raw/cmems/       CMEMS 原始文件
data/interim/         中间文件（当前流程不再需要）
data/processed/roms/  ROMS 产物
data/processed/cmems/ CMEMS 产物
```

两类产物各占一个子目录，命名前缀区分：ROMS 沿用原始文件名，CMEMS 用 `SCS_cmems_<变量>_<时间段>.nc`。

路径一律相对**项目根**（有 `pyproject.toml` 的目录），跟你在哪个目录执行无关。
`data/` 已被 git 忽略。

---

## 3. 命令参考

所有命令都支持 `--help`。通用规则：

- `--dry-run`（`download` 用 `--dry`）：只打印，不动数据；
- 全局 `--config` **必须写在命令前面**：`scs-pipeline --config configs/x.yaml cmems-regrid`；
- 退出码 0 = 成功，1 = 有检查失败或输入缺失，2 = 命令/配置错误。

### 3.1 `download` — 下载 CMEMS 子集

| 项 | 说明 |
|---|---|
| 输入 | 网络 + `configs/default.yaml` 的 `cmems.download` 段 |
| 输出 | `data/raw/cmems/<output_filename>` |
| 需要 | `pip install -e ".[download]"` + 一次 `copernicusmarine login` |

| 参数 | 作用 |
|---|---|
| `--dataset-id` | 数据集 ID（默认取配置） |
| `--variables ...` | 变量列表，如 `no3 po4 si` |
| `--time START END` | 时间范围 |
| `--lon MIN MAX` / `--lat MIN MAX` | 空间范围 |
| `-o PATH` | 输出文件名 |
| `--dry` | 只打印参数 |

```powershell
scs-pipeline download --dry                    # 预览
scs-pipeline download                          # 按配置下载
scs-pipeline --config configs/2021-02.yaml download
```

> **变量分布**：日产品 `cmems_mod_glo_bgc_my_0.25deg_P1D-m` 只有 chl/no3/nppv/o2/po4/si；
> `ph` **只有月产品** `..._P1M-m` 才有。所以要单独下载一次：
> ```powershell
> scs-pipeline download --dataset-id cmems_mod_glo_bgc_my_0.25deg_P1M-m `
>     --variables ph --time 2021-02-01 2021-02-28 -o data/raw/cmems/SCS_BGC_PH_2021-02.nc
> ```

### 3.2 `cmems-regrid` — CMEMS 分层（14 标准层 + 底层）

| 项 | 说明 |
|---|---|
| 输入 | 一个 CMEMS 原始文件（`(time, depth, lat, lon)` 四维变量） |
| 输出 | 15 层产品 + `bottom_depth`，带 zlib 压缩 |
| 耗时 | 28 天 × 3 变量约 **2.2 分钟**，产物约 800 MB |

| 参数 | 默认 | 作用 |
|---|---|---|
| `-i/--input` | 配置里的原始文件 | 输入路径 |
| `-o/--output` | `data/processed/cmems/SCS_cmems_no3_po4_si.nc` | 输出路径 |
| `--time START END` | `cmems.time_range` | 时间范围 |
| `--resolution` | `grid.resolution`(0.05) | 目标水平分辨率 |
| `--complevel` | 5 | zlib 级别 1–9 |
| `--depth-min` / `--depth-max` | 0 / 400 | 只保留该范围内的标准层 |
| `--legacy-bottom PATH` | 无 | 额外导出旧格式 2D 底层文件 |
| `--dry-run` | 关 | 只打印 |

```powershell
scs-pipeline cmems-regrid --dry-run
scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc `
    -o data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc --time 2021-02-01 2021-02-28
scs-pipeline cmems-regrid -i <原始> -o <产物> --depth-max 200      # 只要 0–200 m
```

### 3.3 `cmems-bottom` — 从 15 层产物导出旧格式 2D 文件

底层**已经**在 15 层产物的第 15 层里，这个命令只是给还在读 `{var}_bottom` 的旧 notebook 用。

```powershell
scs-pipeline cmems-bottom data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc
scs-pipeline cmems-bottom <产物> -o data/processed/cmems/SCS_bottom_2021-02.nc
```

| 参数 | 说明 |
|---|---|
| `product` | 15 层产物路径（位置参数） |
| `-o` | 输出，默认同目录 `<名字>_bottom.nc` |
| `--complevel` | zlib 级别 |

### 3.4 `roms-depth` — ROMS sigma 坐标 → 15 层深度

| 项 | 说明 |
|---|---|
| 输入 | 目录下所有 `roms_avg_*Z12.nc`（每个 4.1 GB） |
| 输出 | `data/processed/roms/同名文件`，约 1.35 GB |
| 耗时 | 单个文件 **4–7 分钟**，峰值内存约 4.6 GB |
| 重跑 | 已存在的产物默认**跳过** |

| 参数 | 默认 | 作用 |
|---|---|---|
| `-i/--input-dir` | `roms.raw_dir` | 输入目录 |
| `-o/--output-dir` | `roms.out_dir` | 输出目录 |
| `-p/--pattern` | `roms_avg_*Z12.nc` | 文件匹配式 |
| `--start-date` / `--end-date` | 全部 | `YYYYMMDD` 日期过滤 |
| `--dry-run/-n` | 关 | 只列出文件 |
| `--overwrite` | 关 | 覆盖已有产物 |

```powershell
scs-pipeline roms-depth --dry-run
scs-pipeline roms-depth
scs-pipeline roms-depth --start-date 20210201 --end-date 20210205
scs-pipeline roms-depth --overwrite --start-date 20210201 --end-date 20210201
```

#### 水平重采样（可选）

在 YAML 里打开 `roms.regrid`，产物会从 1 个原生文件变成 2 个规则网格文件：

```yaml
grid:
  resolution: 0.05
  lon_range: [90.0, 134.0]   # 与 CMEMS 0.05° 产物逐点对齐
  lat_range: [0.0, 30.5]

roms:
  regrid: true
  method: bilinear
  flow_product: separate
  min_valid_fraction: 0.5
```

输出：

| 文件 | 内容 | 水平结构 |
|---|---|---|
| `<名字>_0.05deg.nc` | `temp/salt/w`、`zeta`、`bottom_depth`、`mask_rho` | 1D `latitude × longitude` |
| `<名字>_0.05deg_flow.nc` | `u/v`、`bottom_depth_u/v`、`mask_u/v` | C 网格：u 在 `(eta, xi_u)`，v 在 `(eta_v, xi)`，坐标是 `x/y` 索引，附 2D `lon_u/lat_u/lon_v/lat_v` |

`w` 放在 tracer 里，因为它的水平位置是 RHO 单元中心。`flow_product: none` 时只生成 tracer 文件。`roms.regrid: false` 时保持原来的单文件原生网格。

双线性重采样会做有效面积掩码：源数据中的陆地、海底以下和 `1e37` 缺测不参与插值；目标格子的有效比例低于 `min_valid_fraction` 时输出缺测。

### 3.5 `preview` — 交互式三合一预览

给单个文件出「地图 + 时间序列 + 垂向剖面」三联图。**首次运行会联网**下载 cartopy 海岸线，
网络差时像卡死；纯离线请用 §5.3 的静态预览脚本。

```powershell
scs-pipeline preview data/processed/cmems/SCS_cmems_PH_2021-02.nc --var ph --plot
scs-pipeline preview <文件> --var chl --time 0 --depth 3 --plot
```

### 3.6 `inspect` / `probe` — 探查

```powershell
scs-pipeline inspect data/raw/cmems/SCS_BGC_PH_2021-02.nc   # 打印结构
scs-pipeline inspect                                         # 用配置里的默认输入
scs-pipeline probe --dataset-id cmems_mod_glo_bgc_my_0.25deg_P1D-m   # 联网看变量
```

### 3.7 用 Python 调用（不走命令行）

`scripts/run_pipeline.py` 把参数和流程写在一个可编辑的 `.py` 里，适合批处理、调试和改造：

```powershell
python scripts/run_pipeline.py                                   # ROMS + CMEMS
python scripts/run_pipeline.py --stages roms --dry-run
python scripts/run_pipeline.py --stages cmems --config configs/2021-02.yaml --cmems-all
python scripts/run_pipeline.py --stages roms --start-date 20210201 --end-date 20210205
python scripts/run_pipeline.py --stages check --checks data/processed/cmems/SCS_cmems_PH_2021-02.nc
```

| 参数 | 作用 |
|---|---|
| `--stages` | `roms` / `cmems` / `legacy-bottom` / `check`，逗号分隔；`all` 全跑 |
| `--config` | 算例配置（语义同命令行的 `--config`） |
| `--dry-run` | 只打印，不动数据 |
| `--overwrite` | ROMS 覆盖已有产物 |
| `--start-date` / `--end-date` | ROMS 日期过滤 `YYYYMMDD` |
| `--cmems-all` | 把 `cmems.datasets` 里列的输入全部处理一遍，产物名自动由 `SCS_BGC_x.nc` → `SCS_cmems_x.nc` |
| `--cmems-input` / `--cmems-output` / `--cmems-time` | 单个 CMEMS 文件的输入、输出、时间范围 |
| `--checks` | check 阶段要检查的产物路径（可多个） |

也可以在别的脚本里 import 里面的函数：

```python
import sys; sys.path.insert(0, "scripts")
from run_pipeline import run_roms, run_cmems
from scs_pipeline.settings import load_settings

settings = load_settings("configs/2021-02.yaml")
run_roms(settings, start_date="20210201", end_date="20210201")   # 返回统计 dict
run_cmems(settings, time_range=["2021-02-01", "2021-02-28"])
```

---

## 4. 产物结构

### 4.1 两种产物对照

| | ROMS | CMEMS |
|---|---|---|
| 深度维 | 15 | 15 |
| 固定层 | `0, 20, …, 400` | 同左 |
| 第 15 层 | 最深 sigma 层（值） | 每格点最深有效层（值） |
| 深度坐标第 15 个值 | `-99999`（标记） | `-99999`（标记） |
| **底层真实深度** | `bottom_depth` / `bottom_depth_u` / `bottom_depth_v`（= 地形 `h`，陆地 NaN） | `bottom_depth(lat, lon)`（= 最深有效层的中心深度） |
| **海面高度** | `zeta(ocean_time, eta_rho, xi_rho)`；重采样后在 tracer 里为 `(ocean_time, latitude, longitude)` | 无 |
| 缺失值 | `1e37`（带 `_FillValue`，xarray 读进来是 NaN） | NaN |
| 水平网格（原生） | 1668×2340 可分离矩形网格（存为 2D） | 0.05° 规则网格，611×882 |
| 水平网格（`roms.regrid`） | tracer：`latitude × longitude`；flow：u `(eta, xi_u)`、v `(eta_v, xi)` | 同左 |
| 时间分辨率 | 1 天/文件 | 日（pH 为月） |

> 两侧的 `bottom_depth` 含义略有差别：ROMS 存的是**海底面**（`h`），CMEMS 存的是**最深层中心**
> 的深度。ROMS 第 15 层的值其实在 z(s_rho_min) ≈ −0.93·h 处，比 `bottom_depth` 略浅；做严格
> 位置对比时用 z 而不是 h。详见 §9。

### 4.2 字段清单

**ROMS 原生产物**：`depth(15)`、`ocean_time`、`temp/salt/u/v/w (15, eta, xi)`、
`zeta(ocean_time, eta_rho, xi_rho)`、`lon_rho/lat_rho/lon_u/lat_u/lon_v/lat_v`、
`mask_rho/mask_u/mask_v`、`bottom_depth(eta_rho, xi_rho)`、`bottom_depth_u`、`bottom_depth_v`。

**ROMS 重采样 tracer 产物**：`depth(15)`、`ocean_time`、`latitude/longitude`（1D）、
`temp/salt/w (ocean_time, depth, latitude, longitude)`、
`zeta (ocean_time, latitude, longitude)`、`bottom_depth`、`mask_rho`。

**ROMS 重采样 flow 产物**：`depth(15)`、`ocean_time`、`x_u/y/x/y_v`（索引坐标）、
`u(ocean_time, depth, eta, xi_u)`、`v(ocean_time, depth, eta_v, xi)`、
`lon_u/lat_u/lon_v/lat_v`（2D 辅助）、`bottom_depth_u/v`、`mask_u/v`。

**CMEMS 产物**：`depth(15)`、`time`、`latitude(611)`、`longitude(882)`、
`{var}(time, depth, lat, lon)`、`bottom_depth(lat, lon)`。

### 4.3 用 xarray 读

```python
import xarray as xr

ds = xr.open_dataset("data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc")

ds.no3.isel(time=0, depth=0)        # 表层
ds.no3.isel(time=0).sel(depth=200)  # 200 m
ds.no3.isel(time=0, depth=-1)       # 底层（值）
ds.bottom_depth                     # 底层真实深度
ds.no3.isel(time=0, longitude=440, latitude=300).plot()   # 一根剖面
```

判断"底层"统一用 `depth == -99999`，两类产物规则相同。ROMS 的缺失值虽以 `1e37` 存储，
但带 `_FillValue`，xarray 读取时自动变成 NaN，两者写法一致。

---

## 5. 校验与预览脚本

### 5.1 `scripts/check_roms_product.py`

```powershell
python scripts/check_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
```

检查结构、坐标一致性、**层序方向**（最容易错）、抽样窗口的独立重算（容差 5e-3）、填充覆盖。
任何 FAIL 退出码为 1。

### 5.2 `scripts/check_cmems_product.py`

```powershell
python scripts/check_cmems_product.py data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc `
    --raw data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc
```

检查结构、时间轴、与原始文件的独立重算（容差 1e-4）、浅水区超出海底必须为 NaN。

### 5.3 `scripts/check_roms_regridded_product.py`

```powershell
python scripts/check_roms_regridded_product.py `
    data/processed/roms/roms_avg_20210201Z12_0.05deg.nc `
    --flow   data/processed/roms/roms_avg_20210201Z12_0.05deg_flow.nc `
    --native data/processed/roms/roms_avg_20210201Z12.nc
```

检查 tracer/flow 的维度、1D 经纬度、C 网格形状，并把抽样点与原生网格上的独立双线性插值对比。
`--native` 是可选的数值参考；没有它时只做结构检查。

### 5.4 `scripts/preview_roms_product.py`

```powershell
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12_0.05deg.nc
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12_0.05deg.nc --var zeta
```

纯 matplotlib，不联网，输出同目录 `<名字>_preview.png`
（表层 / 200 m / 400 m 分布 + 中心点剖面 + 底层值标注）。原生和 1D 经纬度的重采样 tracer 产物都支持；
`--var zeta` 会画 2D 海面高度（没有 depth 维）。

### 5.5 `scripts/extract_roms_bottom_depth.py`

从原始 ROMS 日文件（约 4 GB）里只读取 `h/lon_rho/lat_rho/mask_rho`，输出按经纬度索引的海底深度文件，`h` 保持 float64、不做水平插值：

```powershell
python scripts/extract_roms_bottom_depth.py `
    -i E:\ROMS\2019\roms_avg_20190101Z12.nc `
    -o E:\ROMS\2019_processed\roms_bottom_20190101Z12.nc --verify
```

输出变量：

| 变量 | 含义 |
|---|---|
| `latitude` / `longitude` | 1D 坐标，来自 `lat_rho[:, 0]` / `lon_rho[0, :]` |
| `h` | 原始海底地形，float64，逐值保留 |
| `mask_rho` | 0/1 陆地-海洋掩码 |
| `bottom_depth` | `h` 在湿点上的值，陆地为 NaN |
| `bottom_sigma`（可选） | 最深 sigma 层中心深度，`--include-sigma-bottom` |

可选参数：

| 参数 | 作用 |
|---|---|
| `--include-sigma-bottom` | 额外输出 `bottom_sigma`（注意它依赖 float32 的 `zeta`） |
| `--resolution RES` | 可选重采样到指定经纬度分辨率；默认不插值 |
| `--method nearest\|bilinear` | 重采样方法；`nearest` 保持源值，`bilinear` 会改变数值 |
| `--lon-range MIN MAX` / `--lat-range MIN MAX` | 显式目标范围，配合 `--resolution` |
| `--no-compression` | 关闭 zlib（压缩本身无损） |
| `--verify` | 写完后读回逐值比较 |
| `--dry-run` | 只打印计划 |

### 5.6 `scripts/inspect_cmems_file.py`

```powershell
python scripts/inspect_cmems_file.py data/raw/cmems/SCS_BGC_PH_2021-02.nc
```

只读表头和一层切片，秒级给出维度、坐标范围、变量单位、表层统计。新下载的文件先过一遍这个。

---

## 6. 常见工作流

### 6.1 处理新的一天 ROMS

```powershell
# 1. 文件放进 data/raw/roms/roms_avg_YYYYMMDDZ12.nc
scs-pipeline roms-depth --dry-run                       # 确认它被识别
scs-pipeline roms-depth --start-date 20210206 --end-date 20210206

# 2A. 原生模式（roms.regrid: false）：单文件
python scripts/check_roms_product.py data/processed/roms/roms_avg_20210206Z12.nc
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210206Z12.nc

# 2B. 重采样模式（roms.regrid: true）：两个文件
python scripts/check_roms_regridded_product.py `
    data/processed/roms/roms_avg_20210206Z12_0.05deg.nc `
    --flow   data/processed/roms/roms_avg_20210206Z12_0.05deg_flow.nc `
    --native data/processed/roms/roms_avg_20210206Z12.nc
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210206Z12_0.05deg.nc
```

> `check_roms_product.py` 只接受**原生**产物；重采样产物用
> `check_roms_regridded_product.py`。后者默认不找 `data/raw/roms`，数值对比参考是
> `--native` 指定的原生产物。

### 6.2 处理新的一个月 CMEMS

```powershell
# 1. 改 configs/2021-02.yaml 里的时间与文件名（或新建一份算例配置）
scs-pipeline --config configs/2021-02.yaml download --dry
scs-pipeline --config configs/2021-02.yaml download

# 2. 先看结构
python scripts/inspect_cmems_file.py data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc

# 3. 分层
scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc `
    -o data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc --time 2021-02-01 2021-02-28

# 4. 校验
python scripts/check_cmems_product.py data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc `
    --raw data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc
```

### 6.3 重跑

| 命令 | 已有产物时 | 强制重算 |
|---|---|---|
| `roms-depth` | 跳过 | `--overwrite` |
| `cmems-regrid` | 直接覆盖 | 默认就是覆盖 |
| `cmems-bottom` | 直接覆盖 | 默认就是覆盖 |

---

## 7. 配置

三个层级的叠加顺序（后者覆盖前者）：

```
configs/default.yaml  →  --config 指定的文件  →  configs/local.yaml
```

- `default.yaml`：全部默认值，进版本库；
- `--config`：算例配置，只写差异（如 `configs/2021-02.yaml`）；
- `local.yaml`：本机路径，git 忽略，优先级最高（从 `local.example.yaml` 复制）。

常改的几项：

```yaml
grid:
  resolution: 0.05            # 目标水平分辨率
cmems:
  time_range: ["2021-02-01", "2021-02-28"]
  download:
    variables: [no3, po4, si]
    output_filename: SCS_BGC_no3_po4_si_2021-02.nc
roms:
  raw_dir: E:/ROMS/daily/2021
  out_dir: D:/ROMS/depth
```

---

## 8. 排错

### 8.1 激活了还是"找不到 scs-pipeline"

两个独立原因，依次排查：

```powershell
$env:CONDA_DEFAULT_ENV      # 应该是 scs；为空说明激活没生效
Get-ExecutionPolicy -List   # CurrentUser 应为 RemoteSigned
```

- 执行策略受限时 `conda activate` 会**静默失败**（不报错，但 PATH 不变）：
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`，然后**重开终端**；
- 策略和提示符都正常但命令仍找不到，直接用 §1.2 的 B / C 方式。

### 8.2 长任务没有任何输出

不要用 `2>&1 | Tee-Object`，PowerShell 会把子进程卡住。用重定向：

```powershell
scs-pipeline roms-depth *> run.log
python -u -m scs_pipeline roms-depth *> run.log
```

### 8.3 `preview` 卡住

它在联网下载 cartopy 海岸线数据。改用 `scripts/preview_roms_product.py`（不联网）。

### 8.4 下载报"未找到凭据"

只需要一次：

```powershell
D:\python\conda\envs\scs\Scripts\copernicusmarine.exe login
D:\python\conda\envs\scs\Scripts\copernicusmarine.exe login --check-credentials-valid
```

或者设 `CM_USERNAME` / `CM_PASSWORD` 环境变量。

### 8.5 退出码含义

| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 检查脚本有 FAIL / 输入文件缺失 / 没有匹配文件 |
| 2 | 未知命令、配置文件缺失或校验不通过 |

---

## 9. 已知约定与限制

| 事项 | 现状 |
|---|---|
| **`bottom_depth` 的口径** | ROMS 写的是海底面 `h`（陆地 NaN），CMEMS 写的是最深层**中心**深度。ROMS 第 15 层的值位于 z(s_rho_min) ≈ −0.93·h，比 `h` 浅一点；严格位置对比请用 z，而不是 `h` |
| 缺失值 | ROMS 存 `1e37`、CMEMS 存 NaN，但都带 `_FillValue`；**用 xarray 读都是 NaN**，直接用 netCDF4 要自己 mask |
| pH 时间分辨率 | 只有月均产品；其他变量是日均，合流对比时要约定处理方式 |
| 时间轴 | 两侧都已是真实日期，`days since` 单位，xarray 自动解码 |
| 底层水平插值 | 双线性；陡坡附近会混合相邻格点，可用 `bottom_depth` 做坡度掩码 |
| 目标网格末端 | 经度方向多出 0.05°（882 列，源最大 134.0），该列由线性外推填充 |
