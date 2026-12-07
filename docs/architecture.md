# 技术参考 | Architecture

> 怎么用见 [USAGE.md](USAGE.md)。本文只讲"数据怎么变成产物"：数据源、算法、产物结构、精度与资源。
> 重构过程与踩过的坑见 [history.md](history.md)。

---

## 1. 数据源

### 1.1 CMEMS（Copernicus Marine）

产品 `GLOBAL_MULTIYEAR_BGC_001_029`（Global Ocean Biogeochemistry Hindcast），0.25° 再分析。
变量按时间分辨率分在不同数据集：

| 数据集 | 分辨率 | 变量 |
|---|---|---|
| `cmems_mod_glo_bgc_my_0.25deg_P1D-m` | 日 | chl, no3, nppv, o2, po4, si |
| `cmems_mod_glo_bgc_my_0.25deg_P1M-m` | 月 | chl, fe, no3, nppv, o2, **ph**, phyc, po4, si, spco2 |
| `cmems_mod_glo_bgc_my_0.25deg_static` | 静态 | deptho, mask, e3t … |

**`ph` 只有月平均产品**，这是它必须单独成文件的原因。

南海子集（2021-02 实测）：

| 项 | 值 |
|---|---|
| 空间 | lon 90–134、lat 0–30.5，0.25°（177 × 123） |
| 深度 | 75 层，0.506 – 5902 m，非均匀（表层密、深层疏） |
| 时间 | 日均 28 步（月产品 1 步） |
| 结构 | 每根水柱自 0.506 m **连续有效到底**，无断档 |
| 最深有效层 | 11.8 – 5698 m（中位 2101 m）；29.5% 的格点浅于 400 m |
| 有效掩码 | **不随时间变化**（t=0 与 t=27 完全一致） |
| 缺失标记 | `_FillValue = 9.96921e+36` |

### 1.2 ROMS

| 项 | 值 |
|---|---|
| 文件 | `roms_avg_YYYYMMDDZ12.nc`，单个约 4.1 GB |
| 水平网格 | Arakawa-C，RHO 1668 × 2340；U/V 各差一格 |
| 垂向 | `s_rho` 45 层、`s_w` 46 层，`hc = 100 m`，`Vtransform = 2` |
| 三维变量 | temp, salt（RHO）、u（U）、v（V）、w（W 垂向 / RHO 水平） |
| 层序 | **`s_rho` 由深到浅递增**：−0.9889 → −0.0111（索引 0 是最深层） |

---

## 2. ROMS 处理

### 2.1 深度公式（Vtransform = 2）

$$z(\sigma) = \zeta + (\zeta + h) \cdot \frac{h_c \cdot \sigma + h \cdot C_s(\sigma)}{h_c + h}$$

$z$ 为负值（0 为海面），$\zeta$ 自由海面，$h$ 局地水深，$C_s$ 拉伸曲线（`Cs_r` / `Cs_w`）。
RHO/U/V/W 四种网格各用各自的 $h$、$\zeta$ 和 $\sigma$ 计算。

### 2.2 层序归一化（关键）

`interp_to_depth_levels` 假定 `data[0]` 是**表层**、`z` 由浅到深递减。而真实文件正好相反，
所以 `process_file` 读入后统一翻转：

```python
flip_vertical = bool(s_rho[0] < s_rho[-1])   # 真实文件为 True
if flip_vertical:
    s_rho, Cs_r = s_rho[::-1], Cs_r[::-1]
    # 每个 3D 变量读入后同样 data[::-1]
```

**不翻转的后果**（曾经真实发生）：第 0 层取到底层值；13 个插值层因 `argmax` 恒为 0、
`k_above == k_below` 全部退化成同一个底层值；第 15 层反而是表层值。

### 2.3 插值规则

| 层 | 规则 |
|---|---|
| 索引 0（0 m） | 直接取最浅 sigma 层原始值 |
| 索引 1–13（20–400 m） | 线性插值：找出夹住目标深度的两层，按权重插值 |
| 索引 14（底层） | 直接取最深 sigma 层原始值 |
| 水深不足目标深度 | 填 `1e37` |
| 陆地格点 | 填 `1e37` |

### 2.4 U/V/W 网格

文件不含 `h_u` / `h_v`，由相邻 RHO 点取平均：

$$h_u(j,i) = \frac{h(j,i)+h(j,i+1)}{2}, \qquad h_v(j,i) = \frac{h(j,i)+h(j+1,i)}{2}$$

$\zeta$ 同理。`w` 的垂向是 `s_w`（46 层），水平仍在 RHO 网格。

### 2.5 输出

原生模式：15 个层位 + 2D `zeta(ocean_time, eta_rho, xi_rho)` + 静态的
`bottom_depth` / `bottom_depth_u` / `bottom_depth_v`（= $h$，陆地 NaN），
另带 `lon/lat/mask` 的 rho/u/v 三套坐标。写盘走"临时文件 + 改名"，中途失败不会留下半成品。

### 2.5.1 水平重采样（`roms.regrid: true`）

ROMS 的 `lon_rho/lat_rho` 虽然是二维数组，但区域网格是可分离的：
`lon_rho[0, :]` 只随 `xi` 变，`lat_rho[:, 0]` 只随 `eta` 变。`_separable_axes` 会验证这一点，
然后按 `grid.lon_range` / `grid.lat_range`（含端点）生成规则目标轴；没有显式范围时，
把源范围向外扩到 `resolution` 的整数倍。

每个输入文件产出两个产物：

| 产物 | 变量 | 水平结构 |
|---|---|---|
| `<stem>_<res>deg.nc` | `temp/salt/w`、`zeta`、`bottom_depth`、`mask_rho` | `latitude × longitude` |
| `<stem>_<res>deg_flow.nc` | `u/v`、`bottom_depth_u/v`、`mask_u/v` | u 在 `(eta, xi_u)`，v 在 `(eta_v, xi)`；`x/y` 索引坐标 + 2D 辅助 `lon_u/lat_u/lon_v/lat_v` |

水平插值用双线性。源数据中的陆地、海底以下和 `1e37` 缺测先标记为无效；为了让近岸目标格子仍能使用，
无效点用最近有效点填充，但目标格子的有效面积比例低于 `roms.min_valid_fraction` 时仍输出缺测。
`w` 和 `zeta` 留在 tracer 产物，因为它们的水平位置是 RHO 中心；`zeta` 没有 depth 维，
写成 `(ocean_time, latitude, longitude)`。flow 产物只放需要 C 网格交错语义的 `u/v`。

### 2.6 底层深度的口径

`bottom_depth` 记录的是**海底面** $h$。而第 15 层的**数值**位于最深 sigma 层中心
$z(s_{\rho,\min}) \approx -0.93\,h$（$h=1000$ m 时相差约 66 m）。
CMEMS 的 `bottom_depth` 记录的是**最深层中心**。做位置敏感分析时要用 $z$ 而非 $h$。

如果需要单独从原始 4 GB 日文件导出海底深度，`scripts/extract_roms_bottom_depth.py`
会保持 `h` 的 float64 精度，利用可分离网格写成 1D 经纬度产品，并可选输出
`bottom_sigma = -z(s_{\rho,\min})`。

---

## 3. CMEMS 处理

### 3.1 分层规则

| 编号 | 情形 | 规则 |
|---|---|---|
| R1 | 目标深度没有被两个有效层夹住（超出海底 / 陆地列） | NaN，**绝不外推** |
| R2 | 目标深度浅于最浅原始层（0 m < 0.506 m） | 用最浅两层线性外推（唯一允许外推的位置） |
| R3 | 目标深度夹在两层之间 | 线性插值 |
| R4 | 第 15 层（底层） | 每格点**最深有效层**的值；深度坐标记 `-99999` |
| R5 | 整根水柱无有效值 | 15 层全 NaN |

因为实测水柱是"连续有效到底"，R1 与"目标深于海底"等价。

### 3.2 处理顺序

先垂直、后水平：

```
读取 (75, lat, lon)
  → 逐列找最深有效层（bottom 值 + bottom_depth）
  → 按 R1–R3 算 14 个固定层
  → 拼成 15 层，水平双线性插值到 0.05°
  → 压缩写入该时间步
```

比"三维一次性插值"省内存，也让底层能走同样的水平插值。

### 3.3 目标网格

0.05°，`latitude` 611 点（0 – 30.5），`longitude` **882 点**（90 – 134.05）。
最后一列 134.05 超出源范围 0.05°，按决策保留，由水平线性外推填充。

### 3.4 时间轴

输出统一写成 CF 数值 + 显式单位：

```
time.units = "days since 1970-01-01 00:00:00"
time.calendar = "standard"
```

每个时间步按同一单位换算后写入，xarray 读取时自动解码为 datetime64。
旧版"低层 API 追加 + 事后修复索引"的两步走已删除。

### 3.5 写盘

第一步用 xarray 建文件（带 zlib + shuffle + float32 编码），其后各步用 netCDF4 追加。
不再产生中间文件，也不再有独立的压缩步骤。

---

## 4. 产物结构

### 4.1 两类对照

| | ROMS | CMEMS |
|---|---|---|
| 深度维 | 15 | 15 |
| 固定层 | `0, 20, …, 400` | 同左 |
| 第 15 层 | 最深 sigma 层 | 每格点最深有效层 |
| 深度坐标第 15 个值 | `-99999` | `-99999` |
| 底层深度 | `bottom_depth`（海底面 $h$） | `bottom_depth`（最深层中心） |
| 缺失值 | `1e37`（带 `_FillValue`） | NaN |
| 水平网格（原生） | 1668×2340 可分离矩形网格（存为 2D） | 0.05° 规则网格 611×882 |
| 水平网格（重采样） | tracer：`latitude × longitude`；flow：u `(eta, xi_u)`、v `(eta_v, xi)` | 同左 |
| 时间 | 1 天/文件 | 日（pH 为月） |

### 4.2 字段

**ROMS 原生**：`depth(15)`、`ocean_time`、`temp/salt/u/v/w`、三套 `lon/lat/mask`、
`bottom_depth(_u/_v)`。

**ROMS 重采样 tracer**：`depth(15)`、`ocean_time`、1D `latitude/longitude`、
`temp/salt/w`、`zeta`、`bottom_depth`、`mask_rho`。

**ROMS 重采样 flow**：`depth(15)`、`ocean_time`、索引坐标 `x_u/y/x/y_v`、
`u/v`、2D `lon_u/lat_u/lon_v/lat_v`、`bottom_depth_u/v`、`mask_u/v`。

**CMEMS**：`depth(15)`、`time`、`latitude`、`longitude`、`{var}`、`bottom_depth`。

### 4.3 读取

```python
import xarray as xr
ds = xr.open_dataset("data/processed/cmems/SCS_cmems_no3_po4_si_2021-02.nc")
ds.no3.isel(time=0, depth=0)        # 表层
ds.no3.isel(time=0).sel(depth=200)  # 200 m
ds.no3.isel(time=0, depth=-1)       # 底层
ds.bottom_depth                     # 底层深度
```

两类产物都带正确的 `_FillValue`，**用 xarray 读都是 NaN**；直接用 netCDF4 需要自己 mask
（ROMS 是 1e37，CMEMS 是 NaN）。

---

## 5. 精度与边界效应

**空间**：0.25° → 0.05° 是纯几何线性插值，不增加信息。开阔海盆尺度梯度小，误差小；
近岸与锋面会被抹平，需要精确锋面位置时应回到 0.25° 原始数据。
线性插值不保证质量/动量守恒，本管线的目的是"生成同网格可比产品"，不是物理重网格化；
若需守恒插值应改用 conservative remapping。

**垂向**：0–100 m 原始层密集（~10 m 间隔），插值精度高；100–300 m 间隔 20–40 m；
300 m 以下间隔 50–100 m，精度略降。400 m 落在 [370.7, 411.8] 区间内，是正常内插而非外推。

**边界**：0 m 由 0.506 m 处外推约 0.5 m，表层梯度小，误差可忽略；
海底以下不产生任何外推值（R1）。

**水平插值**：底层值在陡坡附近会混合相邻格点，可用 `bottom_depth` 做坡度掩码。

---

## 6. 实测资源（本机，2026-12）

| 任务 | 规模 | 耗时 | 产物 |
|---|---|---|---|
| ROMS `roms-depth` | 1 个日文件 4.1 GB，5 变量 | 4–7 min | 1.35 GB，峰值内存 ~4.6 GB |
| CMEMS `cmems-regrid` | 28 天 × 3 变量 | 2.2 min | 798 MB |
| CMEMS `cmems-regrid` | 28 天 × 2 变量 | 1.1 min | 497 MB |
| CMEMS `cmems-regrid` | 1 月 × 1 变量（pH） | 2.4 s | 7 MB |
| CMEMS `download` | 28 天，5 变量 | ~15 min | 872 MB |

---

## 7. 代码地图

| 模块 | 职责 |
|---|---|
| `cli.py` | 命令分发（`scs-pipeline <cmd>`），按需延迟导入 |
| `settings.py` | YAML 加载（default → `--config` → local）、路径解析、校验 |
| `constants.py` | 深度层、网格分辨率、压缩级别、哨兵值的唯一来源 |
| `util.py` | 控制台格式化 |
| `cmems/download.py` | CMEMS 子集下载 |
| `cmems/layers.py` | 纯函数：`vertical_layers` / `interpolate_level` / `find_bottom` |
| `cmems/regrid.py` | 15 层产品生成 + 旧格式导出 |
| `cmems/bottom.py` | 从 15 层产物导出旧格式 2D 文件 |
| `roms/depth.py` | sigma → 固定深度层；可选水平双线性重采样（tracer + flow 两产物） |
| `viz/preview.py` | 三合一预览 |
| `tools.py` | `inspect` / `probe` |

路径一律相对项目根（含 `pyproject.toml` 的目录），与当前工作目录无关。
