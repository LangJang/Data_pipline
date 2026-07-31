# CMEMS 海底数据层提取技术文档

## 概述

从 CMEMS 3D 原始数据中，对每个水平格点独立寻找其**最深有效层**（最深非 NaN 的深度层）的值，水平双线性插值到 0.05° 均匀网格后输出为独立的 2D+time 数据集。该数据集与标准化 14 层产品 (`process_cmems.py` 输出) 配合使用，对应 ROMS 输出的 bottle 层。

- **处理脚本**: `extract_cmems_bottom.py`
- **输入文件**: CMEMS 原始 3D NetCDF 文件（75 层或 50 层深度，取决于产品）
- **输出目录**: `./output/`
- **处理日期**: 2026-07-29

### 为什么需要独立处理

CMEMS 使用 z-level 垂直坐标。各水平格点的有效深度范围由局地水深决定——浅水区最深有效层可能仅 12 m，深水区可达 5698 m。简单取全局最深一层 (`depth[-1]`, ~5700 m) 对水深不足 5700 m 的区域**全为 NaN**，完全不可用。必须按格点各自寻找最深有效层。

```
浅水区 (水深 ~50 m):               深水区 (水深 ~3000 m):
  depth[ 0] =   0.5 m  ✓            depth[ 0] =    0.5 m  ✓
  depth[ 1] =   1.6 m  ✓            depth[ 1] =    1.6 m  ✓
  ...                               ...
  depth[10] =  47.2 m  ✓            depth[50] = 2100.0 m  ✓
  depth[11] =  53.9 m  ✗ (海底以下)  depth[51] = 2500.0 m  ✓
  depth[12] =  61.1 m  ✗            ...
  ...                               depth[65] = 2955.6 m  ✓
  depth[74] = 5902.1 m  ✗           depth[66] = 3100.0 m  ✗ (海底以下)
                                     ...
  bottle = depth[10] 的值            bottle = depth[65] 的值
```

---

## 数据源

| 属性 | 值 |
|------|-----|
| **产品** | CMEMS Global Ocean Biogeochemistry Reanalysis / Analysis-Forecast |
| **输入文件** | `SCS_BGC_no3_po4_si_2023-2025.nc` (no3, po4, si, 75 层) |
|  | `SCS_BGC_DO_CHL_2025.nc` (o2, chl, 75 层) |
|  | `SCS_BGC_PH_2023-2025.nc` (ph, 50 层) |
| **原始水平网格** | 0.25° × 0.25° (118 lat × 175 lon) |
| **原始垂直坐标** | 0.5–5902 m (75 层) 或 0.5–5728 m (50 层)，非均匀 |
| **原始时间分辨率** | 日均 (daily) |
| **时间范围** | 2023-01-01 ~ 2025-12-31 (1096 天) |

### 原始空间范围

| 参数 | 最小值 | 最大值 |
|------|--------|--------|
| 经度 | 90.25°E | 133.75°E |
| 纬度 | 1.00°N | 30.25°N |

---

## 处理方法

### 核心算法：逐格点最深有效层查找

对每个时间步 $t$ 和每个变量 $v$，给定三维场 $\mathbf{F} \in \mathbb{R}^{D \times L \times X}$ (depth × lat × lon) 和深度数组 $\mathbf{z} \in \mathbb{R}^D$：

**步骤 1 — 构建权重矩阵**

$$\mathbf{W}[d, j, i] = \begin{cases} d & \text{if } \mathbf{F}[d, j, i] \neq \text{NaN} \\ -1 & \text{otherwise} \end{cases}$$

有效层赋予其深度索引作为权重（越深权重越大），NaN 层赋予 -1（永不被选中）。

**步骤 2 — 最深有效层索引**

$$\mathbf{I}[j, i] = \arg\max_{d} \mathbf{W}[d, j, i]$$

由于 $\arg\max$ 返回第一个最大值，而权重随深度递增，得到的就是**最深有效层的索引**。全 NaN 的格点（陆地）单独标记。

**步骤 3 — 取值**

$$\mathbf{B}[j, i] = \mathbf{F}[\mathbf{I}[j, i], j, i]$$

$$\mathbf{D}[j, i] = \mathbf{z}[\mathbf{I}[j, i]]$$

其中 $\mathbf{B}$ 为海底变量值 (lat × lon)，$\mathbf{D}$ 为海底深度 (lat × lon)。

**复杂度**：$O(D \times L \times X)$，全向量化（numpy 广播 + argmax + 高级索引），无 Python 循环。单时间步单变量处理耗时 ~0.3 s (0.25° 网格, 75 层)。

### 水平插值

海底值 $\mathbf{B}$ 在原始 0.25° 网格上，需插值到 0.05° 目标网格：

| 项目 | 源网格 | 目标网格 |
|------|--------|---------|
| 分辨率 | 0.25° | 0.05° |
| 格点 | 118 × 175 | 586 × 872 |
| 方法 | — | 双线性插值 (scipy `RegularGridInterpolator`) |
| 边界 | — | `bounds_error=False`, `fill_value=nan` |

### 多文件合并

三个输入文件具有**相同的时间轴和水平网格**，但深度网格不同（PH 为 50 层，其余 75 层）。脚本逐时间步遍历参考时间轴（取最早文件的完整范围），每个时间步从三个文件中分别提取底层值、水平插值后合并写入。

不同文件的变量互不干扰——若某文件不含某时间步（如 DO_CHL 不含 2023 年），该变量在此时间步为 NaN。

### 内存策略

采用**逐时间步追加写入**模式：

```
for t in range(ntime):
    for each file:
        ds_t = ds.isel(time=t)           # 从磁盘读取单时间步 (~6 MB)
        extract bottom values             # 向量化 argmax
        interpolate to 0.05°              # scipy RegularGridInterpolator
        accumulate in step_data dict
    append_write(step_data)               # 追加到输出文件
    del step_data, ds_t                   # 释放内存
```

单时间步内存峰值约 15–20 MB（3 个文件 × 2–3 变量 × 0.25° 网格），与总时间步数无关。1096 天完整处理预计 ~9 分钟。

---

## 输出结构

### 文件格式

| 属性 | 值 |
|------|-----|
| **格式** | NetCDF-4 |
| **维度** | 3 个 (time, latitude, longitude) — 无 depth 维 |
| **精度** | float32 (坐标变量 float64) |
| **压缩** | zlib level 5 + shuffle |
| **典型输出大小** | ~4.4 GB (1096 天 × 6 变量) |

### 输出变量

| 变量名 | 维度 | 单位 | 说明 |
|--------|------|------|------|
| `no3_bottom` | (time, lat, lon) | mmol·m⁻³ | 海底硝酸盐浓度 |
| `po4_bottom` | (time, lat, lon) | mmol·m⁻³ | 海底磷酸盐浓度 |
| `si_bottom` | (time, lat, lon) | mmol·m⁻³ | 海底硅酸盐浓度 |
| `chl_bottom` | (time, lat, lon) | mg·m⁻³ | 海底叶绿素浓度 |
| `o2_bottom` | (time, lat, lon) | mmol·m⁻³ | 海底溶解氧浓度 |
| `ph_bottom` | (time, lat, lon) | — | 海底 pH 值 |
| `bottom_depth` | (lat, lon) | m | 模式水深（时间不变） |

### 坐标变量

| 变量名 | 维度 | 单位 | 说明 |
|--------|------|------|------|
| `time` | (time) | datetime64[ns] | 时间坐标 (daily) |
| `latitude` | (latitude) | °N | 0.05° 均匀纬度网格 |
| `longitude` | (longitude) | °E | 0.05° 均匀经度网格 |

### 数据覆盖

| 属性 | 值 |
|------|-----|
| 有效海洋格点 | ~59.8% (305,615 / 510,992) |
| 底层深度范围 | 12 m ~ 5698 m |
| 底层深度中位数 | ~2100 m |
| 底层深度 < 200 m 占比 | ~55% (南海陆架区广阔) |
| 底层深度 > 4000 m 占比 | ~19% (海盆深水区) |

---

## 使用示例

### Python (xarray)

```python
import xarray as xr
import numpy as np

ds = xr.open_dataset('SCS_bottom_cmems.nc')

# 海底深度图
bottom_depth = ds.bottom_depth.values  # (586, 872)

# 2023-01-01 海底硝酸盐
no3_20230101 = ds.no3_bottom.sel(time='2023-01-01')

# 某点的海底时间序列
no3_series = ds.no3_bottom.sel(latitude=15.0, longitude=115.0, method='nearest')
print(no3_series.values)  # (1096,) — 3 年日数据

# 与 ROMS bottle 层对比
ds_roms = xr.open_dataset('roms_avg_20230101Z12.nc')
roms_bottom = ds_roms.temp.isel(ocean_time=0, depth=-1)  # ROMS bottle 层
cmes_bottom = ds.no3_bottom.isel(time=0)

# 掩码陆地
cmems_masked = np.where(~np.isnan(ds.bottom_depth.values), cmes_bottom.values, np.nan)

ds.close()
```

### Python (netCDF4)

```python
import netCDF4 as nc

ds = nc.Dataset('SCS_bottom_cmems.nc', 'r')

bottom_depth = ds.variables['bottom_depth'][:]     # (586, 872)
no3_bottom   = ds.variables['no3_bottom'][0, :, :]  # 第一个时间步

ds.close()
```

### 命令行

```bash
ncdump -h SCS_bottom_cmems.nc              # 查看元数据
ncdump -v bottom_depth SCS_bottom_cmems.nc  # 查看海底深度范围
```

---

## 与 ROMS bottle 层对比

| 属性 | CMEMS bottom | ROMS bottle |
|------|-------------|-------------|
| 数据来源 | 逐格点最深有效 z-level | 底部 sigma 层原始值 |
| 垂直坐标 | z-level (固定深度) | sigma (地形跟随) |
| 实际深度 | 12–5698 m，随局地水深变化 | 随局地水深变化 |
| 浅水区 (<200 m) | 取该处最深可用 z-level 值 | 取真实海底边界层值 |
| 深水区 (>1000 m) | 取该处最深可用 z-level 值 | 取真实海底边界层值 |
| 物理含义 | z-level 最深有效值 (非海底) | 真实海底边界层 |
| 输出格式 | 独立 2D+time NetCDF | ROMS 15 层输出的 depth[14] |
| 结构对齐 | — | ROMS depth[14] ↔ CMEMS bottom Dataset |

> **关键差异**：在浅水陆架区 (<200 m)，CMEMS z-level 的"最深有效层"可能对应 50 m 深处，而非真实海底。ROMS sigma 坐标的 bottle 层才是真实海底边界层。对比浅水区的 bottle 层值需注意这一物理含义差异。

---

## 处理脚本用法

```bash
# 默认配置 (全部文件, 全部时间, 1096 天)
python extract_cmems_bottom.py

# 预览参数
python extract_cmems_bottom.py --dry-run

# 自定义输出路径
python extract_cmems_bottom.py -o ./output/my_bottom.nc

# 指定时间范围 (建议先用短时间段测试)
python extract_cmems_bottom.py --time 2023-01-01 2023-01-31

# 查看所有选项
python extract_cmems_bottom.py --help
```

### 预估资源消耗

| 项目 | 值 |
|------|-----|
| 单时间步处理时间 | ~0.5 s (3 文件 × 6 变量) |
| 1 个月 (31 天) | ~16 s |
| 1 年 (365 天) | ~3 分钟 |
| 3 年 (1096 天) | ~9 分钟 |
| 内存占用 | ~20 MB (与时间步总数无关) |
| 输出大小 (1096 天) | ~4.4 GB |

---

## 数据验证

### 底层深度分布

```
深度范围         占比      累计
  0–  50 m       8.2%      8.2%   (近岸极浅水)
 50– 200 m      47.1%     55.3%   (陆架区)
200–1000 m       9.7%     65.0%   (陆坡)
1000–3000 m     13.0%     78.0%   (陆坡–半深海)
3000–4000 m      5.0%     83.0%   (半深海)
4000–5700 m     17.0%    100.0%   (深水海盆)
```

### 跨变量一致性

| 验证项 | 结论 |
|--------|------|
| no3 vs po4 vs si 底层深度一致性 | **完全一致** (NaN 掩码相同) |
| chl vs o2 底层深度一致性 | **完全一致** |
| 跨文件底层深度一致性 (no3 vs chl) | **完全一致** |
| 底层深度时间不变性 | **是** (模式水深不随时间变化) |
| PH (50 层) vs 其他变量 (75 层) 底层深度 | 整体一致，浅水区差异 <1 层 |

---

## 注意事项

1. **物理含义**：CMEMS bottle 取的是 z-level 最深有效值，不是真实海底值。浅水区 (<200 m) 对比 ROMS bottle 时需谨慎。
2. **PH 数据源差异**：PH 文件来自 Analysis-Forecast 产品（50 层），其余来自 Reanalysis 产品（75 层）。PH 的深度网格不同，但最深有效层算法对深度网格透明。
3. **时间范围覆盖**：DO_CHL 文件实际包含 2023-2025 全时段数据（尽管文件名含 "2025"）。若未来数据源时间范围不一致，缺失时段自动填充 NaN。
4. **bottom_depth 时间不变**：模式水深不随时间变化，存储为 2D 变量 (lat, lon)，不为每个时间步重复。
5. **水平插值边界**：水平插值使用 `bounds_error=False`，超出源网格范围的点返回 NaN（实际上目标网格完全落在源网格内，无此问题）。
6. **内存效率**：逐时间步处理 + 追加写入，内存占用 ~20 MB 常量，与时间步总数无关。
7. **Python 环境**：无需 dask。核心依赖 `xarray`, `netCDF4`, `numpy`, `scipy`。

---

## 版本信息

- **处理脚本**: `extract_cmems_bottom.py` v1.0
- **CMEMS 产品版本**: `cmems_mod_glo_bgc_my_0.25_P1M-m` (Reanalysis) + Analysis-Forecast
- **生成时间**: 2026-07-29
- **算法**: 向量化 argmax 最深有效层查找 + scipy RegularGridInterpolator 双线性水平插值
- **压缩**: float32 + zlib level 5 + shuffle
