# 使用手册 | Usage

日常只需要记住四件事：**激活环境 → 把数据放进 `data/raw/` → 跑 `scs-pipeline <命令>` → 去 `data/processed/` 取结果**。

---

## 1. 准备

```bash
conda activate scs          # 环境已建好；没有则 conda create -n scs --clone base
scs-pipeline --help         # 确认命令列表
```

### 为什么 `scs-pipeline` 会提示“找不到命令”

`scs-pipeline` 不是 Python 自带的命令，而是 `pip install -e .` 在 **scs 环境**里生成的启动器
（实际文件是 `D:\python\conda\envs\scs\Scripts\scs-pipeline.exe`）。**只有激活了这个环境，
它才在 PATH 上**；在 base 环境或没激活任何环境时，系统自然找不到它。

三种确保能跑的方式，任选其一：

```powershell
# A. 先激活（推荐，之后就能一直用短命令）
conda activate scs
scs-pipeline roms-depth --dry-run

# B. 不激活，让 conda 代跑
conda run -n scs scs-pipeline roms-depth --dry-run

# C. 不激活，用解释器全路径（最保险，任何 shell、任何目录都能用）
D:\python\conda\envs\scs\python.exe -m scs_pipeline roms-depth --dry-run
```

如果连 `conda activate` 都报错，先初始化一次：`conda init powershell`（cmd 用 `conda init cmd.exe`），
然后重开终端。

### 激活后仍然“找不到命令”？先看执行策略

Windows 上 `conda activate` 依赖 `Conda.psm1`；如果 PowerShell 的执行策略是默认的 `Restricted`，
这个模块加载会被拒绝，**激活会静默失败**——不报错，但 PATH 没变，`scs-pipeline` 自然找不到。
判断方法（激活后执行）：

```powershell
$env:CONDA_DEFAULT_ENV      # 应为 scs；为空说明激活没生效
Get-ExecutionPolicy -List   # 全部 Undefined/Restricted 就是这个问题
```

一次性修好（不需要管理员权限，可随时用 `Set-ExecutionPolicy -Scope CurrentUser Undefined` 还原）：

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

重开终端 → `conda activate scs`（提示符出现 `(scs)`）→ `scs-pipeline --help` 就正常了。

不想改策略的话，用上面 B 或 C 两种方式即可，完全不需要激活。

**数据放哪里**（路径相对项目根，和你在哪个目录执行无关）：

```
data/raw/roms/      ROMS 日均文件   roms_avg_YYYYMMDDZ12.nc
data/raw/cmems/     CMEMS 原始文件  SCS_BGC_*.nc
data/processed/     所有产物
data/interim/       中间文件（默认会自动删除）
```

---

## 2. 三条主命令

### `roms-depth` — ROMS sigma 坐标 → 15 层深度

| 项 | 说明 |
|---|---|
| 输入 | `data/raw/roms/` 下所有匹配 `roms_avg_*Z12.nc` 的文件 |
| 输出 | `data/processed/roms/同名文件`，含 temp/salt/u/v/w，`depth` 维 15 层 |
| 耗时 | 单个 4.1 GB 文件约 **4–7 分钟**，产物 **1.35 GB** |
| 重跑 | 已存在的产物默认 **跳过**，要重算加 `--overwrite` |

```bash
# 处理目录里全部文件
scs-pipeline roms-depth

# 只处理某几天
scs-pipeline roms-depth --start-date 20210201 --end-date 20210205

# 先看会处理哪些文件，不动数据
scs-pipeline roms-depth --dry-run

# 自定义目录
scs-pipeline roms-depth -i E:\ROMS\daily\2021 -o D:\ROMS\depth
```

### `cmems-regrid` — CMEMS 分层到 14 个标准深度 + 底层

| 项 | 说明 |
|---|---|
| 输入 | 默认 `<cmems.raw_dir>/<cmems.download.output_filename>` |
| 输出 | 15 层产品：`depth = [0,20,…,400,-99999]`，外加 2D `bottom_depth` |
| 内部 | 一次遍历同时算 14 个固定层和底层；带 zlib 压缩直接写盘 |

```bash
scs-pipeline cmems-regrid                      # 用配置里的默认路径/时间
scs-pipeline cmems-regrid --dry-run            # 只打印参数
scs-pipeline cmems-regrid -i data/raw/cmems/SCS_BGC_2023.nc -o data/processed/x.nc
scs-pipeline cmems-regrid --time 2023-01-01 2023-06-30
scs-pipeline cmems-regrid --resolution 0.1 --complevel 4
scs-pipeline cmems-regrid --legacy-bottom data/processed/SCS_bottom.nc   # 额外导出旧格式
```

第 15 层（索引 14）就是每个格点的最深有效层，深度坐标记为 `-99999`，与 ROMS 产物一致；
坡底真实深度写在 `bottom_depth(latitude, longitude)` 里。

### `cmems-bottom` — 从 15 层产物导出旧格式 2D 底层文件

```bash
scs-pipeline cmems-bottom data/processed/SCS_cmems_no3_po4_si_2021-02.nc
scs-pipeline cmems-bottom <产品> -o data/processed/SCS_bottom_2021-02.nc
```

只有在还在读 `{var}_bottom` 的旧 notebook 里才需要；新代码直接用 15 层产物的最后一层。

### `download` / `probe` — 需要 `copernicusmarine`

```bash
scs-pipeline download --dry                    # 只预览参数
scs-pipeline download                          # 按 configs/default.yaml 下载
scs-pipeline probe --dataset-id cmems_mod_glo_bgc_my_0.25deg_P1D-m   # 看数据集有哪些变量
```

未安装时先 `pip install -e ".[download]"`。

### 下载前须知的变量分布

同一个 BGC 再分析产品里，变量按时间分辨率分在不同数据集：

| 数据集 | 分辨率 | 变量 |
|---|---|---|
| `cmems_mod_glo_bgc_my_0.25deg_P1D-m` | 日 | chl, no3, nppv, o2, po4, si |
| `cmems_mod_glo_bgc_my_0.25deg_P1M-m` | 月 | chl, fe, no3, nppv, o2, **ph**, phyc, po4, si, spco2 |

**`ph` 只有月平均产品提供**，日平均里没有。所以 `SCS_BGC_PH_*.nc` 必然是月分辨率，
下载时要用 `--dataset-id cmems_mod_glo_bgc_my_0.25deg_P1M-m`。


---

## 3. 看结果

```bash
# 文件结构（维度、变量、坐标）
scs-pipeline inspect data/processed/roms/roms_avg_20210201Z12.nc

# CMEMS 原始文件：更详细的表头 + 表层统计（只读表头，很快）
python scripts/inspect_cmems_file.py data/raw/cmems/SCS_BGC_no3_po4_si_2021-02.nc

# 交互式三合一预览（需要 cartopy 海岸线，首次运行会联网下载！）
scs-pipeline preview data/processed/SCS_cmems_no3_po4_si.nc --var no3 --plot

# ROMS 产物：静态四面板预览（纯 matplotlib，不联网）★推荐
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc

# ROMS 产物：正确性检查（结构/坐标/层序/独立重算/填充）
python scripts/check_roms_product.py data/processed/roms/roms_avg_20210201Z12.nc
```

`check_roms_product.py` 任何一项 FAIL 时退出码为 1，适合放进批处理里当闸门。
`preview_roms_product.py` 会在产物旁生成 `<产物名>_preview.png`。

---

## 4. 配置

所有默认值在 `configs/default.yaml`（路径、14 个标准深度、分辨率、压缩级别、数据集清单、
默认时间范围）。**本机专属路径**写进 `configs/local.yaml`，它会覆盖默认值：

```bash
copy configs\local.example.yaml configs\local.yaml
```

```yaml
# configs/local.yaml 示例
roms:
  raw_dir: E:/ROMS/daily/2021
  out_dir: D:/ROMS/depth
```

临时换一份配置：

```bash
scs-pipeline --config configs/my_case.yaml roms-depth
```
（`--config` 必须写在命令**前面**。）

---

## 5. 常见情况

| 情况 | 做法 |
|---|---|
| 想重算已有产物 | 加 `--overwrite`（`roms-depth`） |
| 处理到一半中断 | 直接重跑，已完成的会被跳过 |
| 换了机器/目录 | 改 `configs/local.yaml`，或设 `SCS_PIPELINE_ROOT` |
| 长任务看不到输出 | 别用 `2>&1 \| Tee-Object`，用 `python -u ... *> run.log` |
| `preview` 卡住 | 它在联网下载 cartopy 海岸线；改用 `scripts/preview_roms_product.py` |
| 跑测试 | `pytest`（或 `python tests/run.py`） |

---

## 6. 一次典型的一天

```bash
conda activate scs

# 1. 新的一天 ROMS 文件放进 data/raw/roms/
scs-pipeline roms-depth --dry-run                 # 确认会处理它
scs-pipeline roms-depth --start-date 20210206 --end-date 20210206

# 2. 检查 + 出图
python scripts/check_roms_product.py data/processed/roms/roms_avg_20210206Z12.nc
python scripts/preview_roms_product.py data/processed/roms/roms_avg_20210206Z12.nc
```
