# 重构与决策记录 | History

> 记录"为什么是现在这个样子"。技术细节见 [architecture.md](architecture.md)，用法见 [USAGE.md](USAGE.md)。
> 重构前的代码在 git 标签 `pre-refactor`。

---

## 1. 时间线

**2026-12-01 — 结构重构（P0–P2）**

| 阶段 | 内容 |
|---|---|
| P0 | 打 `pre-refactor` 标签，存档 4 个脚本的 `--help`/`--dry-run` 作为行为基线 |
| P1 | 修正文档层数（16→**15**）、补 `scipy`/`numpy`/`pyyaml`、新增 `environment.yml`、清除失效绝对路径 |
| P2 | 5 个平铺脚本 `git mv` 进 `src/scs_pipeline/`；新增 `cli.py`/`settings.py`/`constants.py`；配置集中到 YAML；删除 `legacy/`、`look.py`、`config.py` |

**2026-12-02 — 数据正确性与 CMEMS 重写**

| 内容 |
|---|
| 修复 ROMS 垂向层序反转（产物 15 层里前 14 层是同一个底层值） |
| 新增 `scripts/check_roms_product.py`、`tests/test_depth_interp.py`、`scripts/preview_roms_product.py` |
| 用真实 2021-02 数据验证 CMEMS，重写分层：一次遍历产出 14 标准层 + 底层 |
| 删除 `step2_repair_time` 与 `step3_compress`，时间轴一开始就写对 |
| ROMS 产物补 `bottom_depth`；CMEMS 产物移入 `data/processed/cmems/` |

---

## 2. 关键决策

| ID | 决策 | 结论 |
|---|---|---|
| D1 | CMEMS 的 0 m 怎么来 | 用最浅两层线性外推（差异 < 0.5 m） |
| D2 | 底层在深度坐标里的标记 | `-99999`，与 ROMS 一致 |
| D3 | 缺失值是否统一 | 保持各自约定（CMEMS NaN / ROMS 1e37），两者都带 `_FillValue`，xarray 读进来都是 NaN |
| D4 | 底层水平插值 | 双线性，另给 `bottom_depth` 供下游按坡度掩码 |
| D5 | 是否保留独立 2D 底层文件 | 默认不生成，`--legacy-bottom` / `cmems-bottom` 按需导出 |
| D6 | 内存策略 | 逐时间步写，不整月驻留内存 |
| D7 | 目标网格多出的末端一列 | **保留**（882 列），线性外推填充 |

---

## 3. 踩过的坑

**① ROMS 垂向层序反转（最严重）**
`s_rho` 在文件里由深到浅递增（−0.9889 → −0.0111），而插值代码假定索引 0 是表层。
结果：第 0 层取到底层值，13 个插值层全部退化成同一个值，第 15 层反而是表层值。
`process_file` 现在读入后统一翻转，`tests/test_depth_interp.py` 锁住语义。

**② CMEMS 时间轴错位**
旧版用低层 API 追加时间步，却拿硬编码的 `2023-01-01` 当基准。对 2021 数据，第二天会被
解码成 **2019-03-06**。现在统一按 `days since 1970-01-01` 写数值，删除整个"时间修复"步骤。

**③ 目标经度网格多一列**
`np.arange(90, 134+0.05, 0.05)` 的末值是 134.05，超出源边界 0.05°，原来靠全局外推填充。
决策 D7 明确保留该列并做**有意的**线性外推。

**④ `fill_value="extrapolate"` 是全局开关**
它会同时作用于 depth / lon / lat，无法表达"0 m 外推、海底以下必须 NaN"。
现在外推只发生在两个明确位置：0 m 与目标网格的末端列。

**⑤ PowerShell 管道会卡住长任务**
`python -m scs_pipeline ... 2>&1 | Tee-Object -File x.log` 让子进程 27 分钟无输出、CPU 只走 11 秒。
改用重定向 `*> x.log` 或 `python -u`。

**⑥ `conda activate` 静默失败**
Windows 默认执行策略为 Restricted 时，`Conda.psm1` 加载被拒，激活不报错但 PATH 不变，
表现为"激活了却找不到 `scs-pipeline`"。需 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
并重开终端。

**⑦ `preview` 首次运行像卡死**
cartopy 要联网下载 Natural Earth 海岸线。离线场景改用 `scripts/preview_roms_product.py`。

**⑧ pytest 的 numpy ABI 警告**
`numpy.ndarray size changed` 来自 h5py 与 netCDF4 的 C 扩展导入顺序，不是本仓库代码。
实测不影响结果（20 GB 真实数据读写、数值误差 0 ~ 7e-10），忽略即可，不要设成 `-W error`。

---

## 4. 与最初计划的偏差

| 计划 | 实际 |
|---|---|
| argparse 上移到 `cli.py` | 每个模块保留自己的 parser，`cli.py` 只做分发 |
| 新增 `ncio.py` 统一写盘 | 未做；CMEMS 已直接压缩写盘，ROMS 用原子写，两者本就不同 |
| 新增 `log.py` | 未做，仍是 `print` |
| 产物文件重命名 | 未做，保持 `SCS_cmems_*.nc` 等原名，避免破坏下游 notebook |
| `docs/` 保留 6 份文档 | 收敛为 `USAGE` / `architecture` / `history` 三份 |

---

## 5. 未完成

| 项 | 说明 |
|---|---|
| CMEMS 与 ROMS 的合流对比 | 管线真正目标，尚未实现 |
| pH 月均与日均的对齐约定 | 对比阶段必须先定 |
| `bottom_depth` 口径统一 | ROMS 记海底面 `h`，CMEMS 记最深层中心；严格对比要用 z |
| P4 工程化 | pre-commit、CI、LICENSE |
