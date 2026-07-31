"""
SCS Data Pipeline — Centralized File Paths
==========================================
所有输入/输出文件的绝对路径集中管理。如需修改，直接编辑下方变量即可。

被以下脚本引用:
    - check_input.py  (roms_file, pre_cmes_file)
    - process_cmems.py  (cmems_file, pre_cmes_file)
    - view.py  (import 整个模块)
    - legacy/02_process_cmems.py  (cmems_file)

注意: 路径使用 Windows 绝对路径格式。在 Linux 上使用时需要修改为对应路径。

ROMS files
----------
roms_file : ROMS 日平均 NetCDF 输入
output_file : ROMS 深度插值处理后输出路径

CMEMS files
-----------
cmems_file : CMEMS 下载的原始 NetCDF
pre_cmes_file : 时空插值后的中间产物 (0.05° × 14层)
final_cmes_file : 压缩后的最终输出 (float32 + zlib)
"""

# ===== ROMS 数据 =====
roms_file = r"D:/ChatWithAI/SCS_data/data/roms_avg_20230101Z12.nc"
output_file = r"D:/ChatWithAI/Downloading_CEMES/output/roms/SCS_roms_20230101Z12.nc"

# ===== CMEMS 数据 =====
cmems_file = r"D:/ChatWithAI\Downloading_CEMES\SCS_BGC_no3_po4_si_2023-2025.nc"
pre_cmes_file = r"D:/ChatWithAI/Downloading_CEMES/output/cmems_uniform.nc"
final_cmes_file = r"D:/ChatWithAI/Downloading_CEMES/output/SCS_cmems_no3_po4_si.nc"
