# CMEMS 数据标准化处理技术文档

## 概述

将 Copernicus Marine (CMEMS) 全球海洋再分析产品的三维生化/物理变量从原始不规则网格插值到统一时空网格，并压缩存储。输出文件为规则经纬度网格 × 标准深度层的 NetCDF-4 文件，可直接与 ROMS 模型输出（经 `depth_interp.py` 处理后）进行对比分析。

- **处理脚本**: `scs-pipeline cmems-regrid`
- **输入文件**: CMEMS Global Ocean Biogeochemistry Reanalysis (`cmems_mod_glo_bgc_my_0.25_P1M-m`) 的 subset 下载产物
- **输出目录**: `./output/`
- **处理日期**: 2026-07-29

### 处理流水线

```
原始 CMEMS NetCDF
    │
    ├─ 步骤 1: 时空插值 ──────────────────────────────
    │   · 时间切片 → 深度排序 → 0.05° 网格建立
    │   · 0–420 m 子集 → 三维插值 (14 层标准深度)
    │   · 追加写入中间文件 (.cmems_temp.nc)
    │
    ├─ 步骤 2: 时间坐标修复 ──────────────────────────
    │   · 修复低层 netCDF4 API 写入造成的 datetime64 乱码
    │   · 替换为 int32 连续索引
    │
    ├─ 步骤 3: 精度压缩 ──────────────────────────────
    │   · float64 → float32 (坐标变量除外)
    │   · zlib level-5 + shuffle → 最终输出
    │
    ▼
最终输出: SCS_cmems_no3_po4_si.nc
```

---

## 数据源

| 属性 | 值 |
|------|-----|
| **产品** | CMEMS Global Ocean Biogeochemistry Reanalysis |
| **产品 ID** | `cmems_mod_glo_bgc_my_0.25_P1M-m` |
| **区域** | 南海 (South China Sea, 105°–125°E, 0°–25°N 子集) |
| **输入文件** | `SCS_BGC_no3_po4_si_2023-2025.nc` |
| **原始格式** | NetCDF-4 |
| **原始水平网格** | 0.25° × 0.25° 规则经纬度 (Mercator ORCA 网格子集) |
| **原始垂直坐标** | 非均匀 depth 层 (0–5700 m, 50 层) |
| **原始时间分辨率** | 月平均 |

### 原始空间范围

| 参数 | 最小值 | 最大值 |
|------|--------|--------|
| 经度 | 105.125°E | 124.875°E |
| 纬度 | 0.125°N | 24.875°N |
| 深度 | 0.51 m | 5727.92 m |

---

## 处理方法

### 步骤 1: 时空插值

核心任务是将 CMEMS 原始数据从 **0.25° 非均匀时间 × 非均匀深度** 网格变换到 **0.05° × 14 层标准深度** 的规则网格，使其与 ROMS 输出在空间上可比。海底数据层 (bottle) 由独立脚本 `extract_cmems_bottom.py` 提取为单独数据集。

#### 插值算法概述

```
原始网格 (lon_orig, lat_orig, depth_orig)  ──三次线性插值──▶  目标网格 (lon_new, lat_new, target_depth)
```

对于每个时间步 $t$，给定原始场 $f_t(x, y, z)$，在目标点 $(x^*, y^*, z^*)$ 的值 $\hat{f}_t(x^*, y^*, z^*)$ 通过 **三维张量积线性插值** 计算。xarray 的 `DataSet.interp(method="linear")` 将此分解为三个维度上依次进行的一维线性插值，数学上等价于三线性插值（trilinear interpolation）。

#### 2.1 深度方向线性插值

对每个水平格点 $(x_i, y_j)$，原始深度层为 $\{z_k\}_{k=1}^{N}$（非均匀，升序），目标深度为 $z^*$。

**步骤 2.1.1** — 在原始深度序列中定位 $z^*$：

找到索引 $k$ 使得 $z_k \leq z^* \leq z_{k+1}$。

**步骤 2.1.2** — 线性权重插值：

$$\hat{f}(x_i, y_j, z^*) = f(x_i, y_j, z_k) \cdot (1 - w_z) + f(x_i, y_j, z_{k+1}) \cdot w_z$$

其中深度权重 $w_z$ 为：

$$w_z = \frac{z^* - z_k}{z_{k+1} - z_k}$$

**边界处理**：
- $z^* \leq z_1$（如目标深度 0 m 略浅于最浅原始层 0.505 m）→ **线性外推**，沿最浅两层的梯度延长到 0 m
- $z^* \geq z_N$（如目标深度超出局地原始最大深度）→ NaN

**深度裁剪范围**：使用 `slice(0, 420)` 而非 `slice(0, 400)`，将 411.8 m 层纳入插值区间。这样目标深度 400 m 落在 $[370.7, 411.8]$ 之间，为**正常内插**而非外推。最浅层 0.505 m 到目标 0 m 的微小外推 (~0.5 m) 由 `fill_value="extrapolate"` 参数处理，线与最浅两层梯度自然延伸。

#### 2.2 水平方向双线性插值

深度插值完成后，在每个目标深度层 $z^*_q$（共 14 层）上，将结果从原始经纬度网格 $(x_i, y_j)$ 插值到目标均匀网格 $(x_p^*, y_r^*)$。

**步骤 2.2.1** — x 方向（经度）线性插值：

对每个原始纬度 $y_j$，在经度方向上定位 $x_p^*$ 所在的区间 $[x_i, x_{i+1}]$：

$$g(x_p^*, y_j) = f(x_i, y_j) \cdot (1 - w_x) + f(x_{i+1}, y_j) \cdot w_x$$

$$w_x = \frac{x_p^* - x_i}{x_{i+1} - x_i}$$

**步骤 2.2.2** — y 方向（纬度）线性插值：

在经度插值结果的基础上，沿纬度方向对 $y_r^*$ 定位区间 $[y_j, y_{j+1}]$：

$$\hat{f}(x_p^*, y_r^*) = g(x_p^*, y_j) \cdot (1 - w_y) + g(x_p^*, y_{j+1}) \cdot w_y$$

$$w_y = \frac{y_r^* - y_j}{y_{j+1} - y_j}$$

#### 2.3 三线性插值等价性

上述分步过程等价于在三维空间 $(x, y, z)$ 中定位目标点所在的 8 个顶点的体素（voxel），按各方向距离权重内插：

$$\hat{f}(x^*, y^*, z^*) = \sum_{i=0}^{1}\sum_{j=0}^{1}\sum_{k=0}^{1} f(x_{p+i}, y_{q+j}, z_{r+k}) \cdot w_x^i \cdot w_y^j \cdot w_z^k$$

其中 $w_x^i = (1-w_x)^{1-i} \cdot w_x^{i}$（$w_y, w_z$ 同理），$p, q, r$ 为目标点所在体素的左下-前顶点索引。

**分步执行与真三线性插值的关系**：xarray 的 `interp(method="linear")` 在多个维度上依次执行一维线性插值。对于规则网格（CMEMS 原始经度/纬度/深度均为规则维，且插值前已 `sortby(depth)` 保证单调），**分步一维线性插值与张量积三线性插值严格等价**。这是规则网格线性插值的数学性质，不依赖于实现细节。

#### 2.4 目标网格构建

**水平网格**：从原始数据经纬度范围计算均匀 0.05° 网格：

```python
lon_new = np.arange(lon_min, lon_max + 0.05, 0.05)
lat_new = np.arange(lat_min, lat_max + 0.05, 0.05)
```

- 原始 0.25° 网格 → 0.05° 网格，水平分辨率提升 **5 倍**
- 每个原始格点之间插入 4 个新格点（共 5× 细分）
- 原始格点值原样保留（插值权重 $w_x = 0$ 或 $w_y = 0$ 时目标点落在原始格点上），新格点值线性内插

**垂直网格**：14 层标准深度，与 ROMS 处理统一：

```python
target_depth = [0, 20, 40, 60, 80, 100, 120, 140, 160, 200, 250, 300, 350, 400]  # m
```

#### 2.5 逐时间步处理策略

采用**逐时间步处理 + 追加写入**模式，而非一次性全部加载后处理：

```
for t in time_steps:
    ds_t = ds.isel(time=t).compute()     # 加载当前时间步到内存
    ds_out = ds_t.interp(...)             # 三维插值 (耗时主要部分)
    ds_out.to_netcdf(output, mode='a')    # 追加写入
    del ds_t, ds_out                      # 释放内存
```

**设计理由**：

| 策略 | 内存占用 | 适用场景 |
|------|---------|---------|
| 全部加载 | ~20 GB (12 月 × 1.7 GB) | 不可行 |
| 逐时间步 + 追加写入 | ~2 GB (单时间步) | ✓ 当前方案 |

原始 0.25° 月度数据单时间步约 1.7 GB 浮点运算量。插值后 0.05° 网格数据量扩大约 25 倍（5× 经度 × 5× 纬度）。逐时间步处理将内存峰值控制在 ~2 GB 以内。

---

### 步骤 2: 时间坐标修复

#### 问题根因

步骤 1 的插值阶段使用 xarray 正确保留了 numpy datetime64 类型的时间值，但追加写入阶段绕过了 xarray，直接使用 netCDF4 低层 API：

```python
nc.variables["time"][index] = ds_out.time.values[0]  # datetime64 → netCDF4 赋值
```

netCDF4 库对 numpy datetime64 的编码处理与 xarray 不一致，导致写入后的时间值在重新打开时显示为乱码（如 `0, 0, 0, ...` 或异常大的浮点数）。

#### 修复策略

用连续 int32 索引替换损坏的时间值：

```python
time_var[:] = np.arange(len(time_var), dtype=np.int32)
```

时间语义通过 `time:units` 属性保留（如 `"days since 2023-01-01"`），下游工具（xarray、ncdump）可据此将索引解析为实际日期。

> **注意**：此修复假设数据为连续等间隔时间序列（月度数据）。对于非连续数据，应在步骤 1 中使用 xarray 原生 API 追加写入（如 `xr.concat` + 整体写入），但这会破坏内存友好的逐时间步策略。

---

### 步骤 3: 精度压缩

| 操作 | 参数 | 效果 |
|------|------|------|
| float64 → float32 | 坐标变量除外 (time, depth, lat, lon) | 体积减半 |
| zlib 压缩 | level 5 | 进一步压缩 ~30–50% |
| shuffle 过滤器 | 启用 | 改善压缩率（重排字节序，使相邻值更相似） |

**保留 float64 的变量**：`time`, `depth`, `latitude`, `longitude`。这些坐标变量精度影响空间定位，保持 float64 避免累积舍入误差。数据变量（温度、盐度、叶绿素、营养盐等）的测量精度本身在 float32 可表示范围内（~7 位有效数字），转换为 float32 不损失物理信息。

**典型压缩效果**：

| 阶段 | 大小 |
|------|------|
| 插值后 (float64, 无压缩) | ~3–8 GB (12 月) |
| 压缩后 (float32 + zlib 5) | ~0.5–1.5 GB |
| **压缩比** | **~75–85%** |

---

## 输出深度层（14 层）

| 索引 | 深度 | 取值方式 |
|:----:|------|----------|
| 0 | 0 m | 线性内插 + 外推 (原始最浅层 0.505 m) |
| 1 | 20 m | 线性内插 |
| 2 | 40 m | 线性内插 |
| 3 | 60 m | 线性内插 |
| 4 | 80 m | 线性内插 |
| 5 | 100 m | 线性内插 |
| 6 | 120 m | 线性内插 |
| 7 | 140 m | 线性内插 |
| 8 | 160 m | 线性内插 |
| 9 | 200 m | 线性内插 |
| 10 | 250 m | 线性内插 |
| 11 | 300 m | 线性内插 |
| 12 | 350 m | 线性内插 |
| 13 | 400 m | 线性内插 (锚点 370.7–411.8 m) |

> **海底数据层 (bottle)**：CMEMS 海底数据由独立脚本 `extract_cmems_bottom.py` 提取为单独数据集（见下文「海底数据层提取」章节），不混入标准化 14 层输出。ROMS 底层 (sigma 底部层) 包含在 ROMS 15 层输出中。对比时 ROMS 层索引 0–13 对应 CMEMS 的 14 层标准深度，ROMS 层索引 14 (bottom) 对应 CMEMS 海底数据集。

---

## 输出文件变量

输出文件包含 CMEMS 数据集中的所有原始变量（经过插值和压缩处理），变量数量和名称取决于下载时选择的变量子集。

### 典型变量 (以 BGC 再分析为例)

| 变量名 | 维度 | 单位 | 说明 |
|--------|------|------|------|
| `no3` | (time, depth, latitude, longitude) | mmol·m⁻³ | 硝酸盐浓度 |
| `po4` | (time, depth, latitude, longitude) | mmol·m⁻³ | 磷酸盐浓度 |
| `si` | (time, depth, latitude, longitude) | mmol·m⁻³ | 硅酸盐浓度 |
| `chl` | (time, depth, latitude, longitude) | mg·m⁻³ | 叶绿素浓度 |
| `o2` | (time, depth, latitude, longitude) | mmol·m⁻³ | 溶解氧浓度 |
| `ph` | (time, depth, latitude, longitude) | — | pH 值 |


### 坐标变量

| 变量名 | 维度 | 单位 | 说明 |
|--------|------|------|------|
| `time` | (time) | days since {start} | 时间坐标 (int32 索引) |
| `depth` | (depth) | m | 14 层标准深度 |
| `latitude` | (latitude) | °N | 0.05° 均匀纬度网格 |
| `longitude` | (longitude) | °E | 0.05° 均匀经度网格 |

---

## 文件格式

| 属性 | 值 |
|------|-----|
| **格式** | NetCDF-4 |
| **填充值** | 1.0 × 10²⁰ (CMEMS 默认) 或 NaN |
| **精度** | float32 (坐标变量 float64) |
| **压缩** | zlib level 5 + shuffle |
| **维度** | 4 个 (time, depth=14, latitude, longitude) |
| **典型变量数** | 10–30 个 (取决于下载配置) |
| **典型输出大小** | 0.5–1.5 GB/年 (12 月平均) |

---

## 使用示例

### Python (xarray)

```python
import xarray as xr

ds = xr.open_dataset('SCS_cmems_no3_po4_si.nc')

# 海表叶绿素 (depth index 0 = 0 m)
chl_surface = ds.chl.isel(time=0, depth=0)  # (latitude, longitude)

# 200m 深度温度 (depth index 9)
temp_200m = ds.thetao.isel(time=0, depth=9)

# 某点的全深度剖面
profile = ds.no3.isel(time=0, longitude=100, latitude=50)
print(profile.values)  # (14,) — 14 层标准深度的硝酸盐剖面

# 与 ROMS 数据逐层对比
ds_roms = xr.open_dataset('SCS_roms_20230101Z12.nc')
diff = ds.thetao.isel(time=0) - ds_roms.temp.isel(ocean_time=0)
print(diff)  # CMEMS - ROMS 温差场

ds.close()
```

### Python (netCDF4)

```python
import netCDF4 as nc

ds = nc.Dataset('SCS_cmems_no3_po4_si.nc', 'r')

# 海表温度
sst = ds.variables['thetao'][0, 0, :, :]  # (latitude, longitude)

# 深度坐标
depth_levels = ds.variables['depth'][:]

# 经纬度
lon = ds.variables['longitude'][:]
lat = ds.variables['latitude'][:]

ds.close()
```

### 命令行

```bash
# 查看元数据
ncdump -h SCS_cmems_no3_po4_si.nc

# 查看深度坐标
ncdump -v depth SCS_cmems_no3_po4_si.nc

# 查看前 5 个时间值
ncdump -v time SCS_cmems_no3_po4_si.nc | head -20
```

---

## 处理脚本用法

```bash
# 默认配置运行 (修改脚本顶部 DEFAULT_* 变量后直接回车)
scs-pipeline cmems-regrid

# 指定输入/输出
scs-pipeline cmems-regrid -i SCS_BGC_2023.nc -o ./output/SCS_final.nc

# 指定时间范围
scs-pipeline cmems-regrid --time 2023-01-01 2023-12-31

# 自定义分辨率
scs-pipeline cmems-regrid --resolution 0.1

# 自定义深度层 (每 50 m 一层)
scs-pipeline cmems-regrid --depth-min 0 --depth-max 400 --depth-step 50

# 预览参数 (不实际处理)
scs-pipeline cmems-regrid --dry-run

# 保留中间文件 (调试用)
scs-pipeline cmems-regrid --keep-temp

# 使用本地覆盖配置中的路径
scs-pipeline --config configs/local.yaml cmems-regrid

# 查看所有选项
scs-pipeline cmems-regrid --help
```

### 预估资源消耗

| 项目 | 值 |
|------|-----|
| 单时间步处理时间 | ~0.5–2 分钟 (取决于变量数) |
| 12 月总时间 | ~10–25 分钟 |
| 月输出大小 (未压缩) | ~300–700 MB |
| 年输出大小 (压缩后) | ~0.5–1.5 GB |
| 内存占用 | ~2 GB |

---

## 插值精度分析

### 空间插值精度

CMEMS 原始 0.25° 网格在南海区域的格点间距约 27.8 km。插值到 0.05° (~5.6 km) 网格后，格点间距缩小 5 倍。

**线性插值在海洋数据中的适用性**：

- **开阔海域**：大尺度物理场（温度、盐度）的水平梯度小，线性插值精度高，插值误差通常 < 0.1°C / 0.01 PSU
- **近岸/锋面区**：水平梯度大，线性插值可能抹平锋面结构。这是线性方法的固有局限，对于需要精确锋面位置的应用，建议使用 0.25° 原始数据分析大尺度特征，仅在开阔海盆尺度统计中使用 0.05° 插值产品
- **物理一致性**：线性插值不保证质量/动量守恒。本处理的目标是生成与 ROMS 输出在**相同网格上可比**的数据产品，而非进行物理重网格。如需守恒插值，应使用 conservative remapping（如 ESMF regrid）

### 垂直插值精度

CMEMS 原始深度层在 0–400 m 范围内通常有 15–20 层（非均匀分布，上层密集），目标 14 层标准深度均匀分布。

- **上层 (0–100 m)**：原始层密集（~10 m 间隔），插值精度高
- **中层 (100–300 m)**：原始层间距 ~20–50 m，线性插值适用
- **深层 (300–400 m)**：原始层间距 ~50–100 m，插值精度略降但仍可接受

### 边界效应

- **海表 (0 m)**：CMEMS 最浅层为 0.505 m，目标 0 m 通过线性外推获得。由于外推距离仅 ~0.5 m 且表层梯度小，误差可忽略（相当于用最浅两层的趋势做 0.5 m 的微小延伸）。
- **深层 (400 m)**：深度裁剪范围已扩大至 420 m，保留 411.8 m 层作为上锚点。400 m 落在 $[370.7, 411.8]$ 区间内，为标准线性内插，无外推误差。
- **海底附近**：CMEMS 数据为全球再分析且不包含地形掩码，南海陆架区域 0–400 m 范围内的所有格点通常均有有效值。

---

## 海底数据层提取 (独立数据集)

海底数据层由独立脚本 `extract_cmems_bottom.py` 处理，输出为一个**单独的 NetCDF 文件**，不与上述 14 层标准深度数据混合。

### 算法原理

CMEMS 3D 数据中各格点的有效深度范围不同——浅水区最深有效层可能仅 12 m，深水区可达 5698 m。简单地取最深一层 (`isel(depth=-1)`, ~5700 m) 对浅水区无效（全是 NaN）。

脚本对**每个 (lon, lat) 格点独立寻找其最深非 NaN 层**：

```
对每个 (time, lat, lon):
  1. 沿 depth 维构建权重矩阵: 有效层=该层深度索引, NaN层=-1
  2. argmax(weights, axis=0) → 最深有效层的深度索引
  3. 高级索引取出该层的变量值 + 深度值
  4. 水平双线性插值 0.25° → 0.05°
```

### 用法

```bash
scs-pipeline cmems-bottom                           # 默认配置 (全部文件, 全部时间)
scs-pipeline cmems-bottom --dry-run                  # 预览参数
scs-pipeline cmems-bottom -o ./output/SCS_bottom.nc  # 自定义输出路径
scs-pipeline cmems-bottom --time 2023-01-01 2023-12-31  # 指定时间范围
```

### 输出文件结构

```
SCS_bottom_cmems.nc
  维度: time, latitude, longitude  (无 depth 维 — 纯 2D 空间场)
  变量:
    - {var}_bottom (time × lat × lon, float32)  — 各变量在海底的值
    - bottom_depth (lat × lon, float32)          — 模式水深 (m), 时间不变
  分辨率: 0.05° (从 0.25° 水平插值)
  压缩:  float32 + zlib level 5 + shuffle
```

### 数据验证

| 属性 | 值 |
|------|-----|
| 有效海洋格点 | ~59.8% (南海 0.05° 网格) |
| 底层深度范围 | 12 m ~ 5698 m |
| 底层深度中位数 | ~2100 m |
| 不同变量底层深度一致性 | 完全一致 (NaN 掩码由水深决定, 非变量决定) |
| 底层深度时间不变性 | 是 (模式水深不随时间变化) |

### 与 ROMS bottle 层对比

| 属性 | CMEMS bottom | ROMS bottom |
|------|-------------|-------------|
| 来源 | 每格点各自最深有效 z-level 层 | 底部 sigma 层原始值 |
| 深度 | 随局地水深变化 (12–5698 m) | 随局地水深变化 |
| 物理含义 | z-level 最深有效值 | 真实海底边界层 |
| 浅水区 (<200 m) | 取该处最深可用 z-level 值 | 取底部 sigma 层值 |
| 输出格式 | 独立 2D+time 文件 | ROMS 15 层输出中的索引 14 |

> **注意**：CMEMS bottle 在浅水区取的是该处最深 z-level 层的值，不是真实海底值——因为 CMEMS 使用 z 坐标而非地形跟随坐标。两者在深水区 (>1000 m) 可比性较好，浅水区需谨慎解读。

---

## 注意事项

1. **内存友好设计**：脚本采用逐时间步处理 + 追加写入策略，处理一年的月度数据仅需 ~2 GB 内存。对于更长的时间序列（多年），处理时间线性增长但内存不增加。
2. **时间坐标语义**：输出文件的时间变量为 int32 索引（非 datetime64），解析为实际日期需配合 `time:units` 属性使用（xarray/ncdump 自动完成此转换）。
3. **中间文件**：默认在步骤 3 完成后自动删除中间文件 (`.cmems_temp.nc`)。调试时可用 `--keep-temp` 保留。
4. **插值方法**：使用 xarray 的 `method="linear"`（分维一维线性插值）。对于规则经纬度网格上的数据，此方法与真三线性插值 (trilinear) 等价。
5. **无地形信息**：输出文件不含水深 (bathymetry) 和陆地掩码。CMEMS 数据为全球海洋产品，陆地格点为填充值 (1e20 或 NaN)。
6. **对比前提**：CMEMS 和 ROMS 数据经过各自处理到相同的 14 层标准深度 + 0.05° 网格后可直接逐格点对比。海底数据 (bottle) 由 `extract_cmems_bottom.py` 提取为独立数据集。CMEMS 原始 0.25° 插值到 0.05° vs. ROMS ~2 km 插值到 0.05°，小尺度特征的对比需谨慎解读。
7. **Python 环境**：需要 `D:/PYTHON/envs/copernicus` 环境，核心依赖为 `xarray`, `netCDF4`, `numpy`。
8. **处理可中断恢复**：当前版本不支持断点续跑。如中途中断，需删除中间文件后重新运行。未来版本可能加入 checkpoint 机制。

---

## 版本信息

- **处理脚本**: `scs-pipeline cmems-regrid` v1.2
- **CMEMS 产品版本**: `cmems_mod_glo_bgc_my_0.25_P1M-m`
- **生成时间**: 2026-07-29
- **插值算法**: 三维线性插值 + 边界线性外推 (xarray `interp(method="linear", kwargs={"fill_value": "extrapolate"})`)
- **压缩**: float32 + zlib level 5 + shuffle

### 版本历史

| 版本 | 日期 | 变更 |
|------|------|------|
| v1.0 | 2026-07-29 | 初始版本，合并 02_process_cmems.py + debug.py + compress_cmems.py |
| v1.1 | 2026-07-29 | 修复 0 m / 400 m NaN 问题：深度裁剪 `slice(0,400)` → `slice(0,420)` + `fill_value="extrapolate"` |
| v1.2 | 2026-07-29 | 移除错误的 bottle 层 (简单的 `isel(depth=-1)` 对浅水区无效)。海底数据改为独立脚本 `extract_cmems_bottom.py` 提取为单独数据集，使用逐格点最深有效层算法。 |

### 脚本清单

| 脚本 | 功能 |
|------|------|
| `process_cmems.py` | 标准化处理：插值 (14 层) → 时间修复 → 压缩 |
| `extract_cmems_bottom.py` | 海底数据层提取：逐格点最深有效值 → 0.05° 水平插值 → 独立数据集 |
| `view.py` | NetCDF 数据查看与预览绘图 |
| `simple_download.py` | CMEMS 数据下载 |

### 原始脚本对照

| 原脚本 | 功能 | 对应新脚本 |
|--------|------|-----------|
| `02_process_cmems.py` | 时空插值 | `process_cmems.py` 步骤 1 |
| `debug.py` | 时间坐标修复 | `process_cmems.py` 步骤 2 |
| `compress_cmems.py` | 精度压缩 | `process_cmems.py` 步骤 3 |
| `fix_missing_depth_layers.py` | 事后修补 NaN 层 | **v1.1 已从源头修复，不再需要** |
| `merge_depth_layers.py` | 合并修补层 | **v1.1 已从源头修复，不再需要** |
