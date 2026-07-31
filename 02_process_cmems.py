import xarray as xr
import numpy as np
import os
import netCDF4
from time import time
import config

# ======================================================
# 参数
# ======================================================

input_file = config.cmems_file
output_file = "./output/cmems_uniform.nc"
os.makedirs("./output", exist_ok=True)

# 目标深度
target_depth = np.array(
    [
        0,
        20,
        40,
        60,
        80,
        100,
        120,
        140,
        160,
        200,
        250,
        300,
        350,
        400
    ],
    dtype=np.float32
)

# 目标空间分辨率
resolution = 0.05

# ======================================================
# 读取
# ======================================================

print("\n[1/6] Open dataset")

t0 = time()

ds = xr.open_dataset(
    input_file,
    chunks={"time": 1}
)

ds = ds.sel(
    time=slice(
        "2023-01-01",
        "2023-12-31"
    )
)

print(ds)

# ======================================================
# 自动识别坐标
# ======================================================

print("\n[2/6] Detect coordinates")


def find_coord(ds, names):
    for n in names:
        if n in ds.coords:
            return n
    raise ValueError(
        f"Cannot find coordinate from {names}"
    )


lon_name = find_coord(
    ds,
    [
        "longitude",
        "lon"
    ]
)

lat_name = find_coord(
    ds,
    [
        "latitude",
        "lat"
    ]
)

depth_name = find_coord(
    ds,
    [
        "depth",
        "z"
    ]
)

print(
    "longitude:",
    lon_name
)

print(
    "latitude:",
    lat_name
)

print(
    "depth:",
    depth_name
)

# ======================================================
# 深度处理
# ======================================================

print("\n[3/6] Prepare depth")

# 保证深度递增
ds = ds.sortby(depth_name)

# 400m以内
ds = ds.sel(
    {
        depth_name:
        slice(
            0,
            400
        )
    }
)

has_time = "time" in ds.dims

if has_time:
    ntime = ds.sizes["time"]
else:
    ntime = 1

print(
    "Dataset size:",
    dict(ds.sizes)
)

print(
    "time steps:",
    ntime
)

# ======================================================
# 建立目标网格
# ======================================================

print("\n[4/6] Create target grid")

lon_new = np.arange(
    float(ds[lon_name].min()),
    float(ds[lon_name].max()) + resolution,
    resolution
)

lat_new = np.arange(
    float(ds[lat_name].min()),
    float(ds[lat_name].max()) + resolution,
    resolution
)

print(
    f"Target grid:"
    f" {len(lat_new)} lat × {len(lon_new)} lon"
)

# ======================================================
# 删除旧文件
# ======================================================

if os.path.exists(output_file):
    os.remove(output_file)

# ======================================================
# 时间循环处理
# ======================================================

print("\n[5/6] Processing")

first = True

for i in range(ntime):

    t_start = time()

    print(
        f"\nTime {i+1}/{ntime}"
    )

    # --------------------------
    # 当前时间
    # --------------------------

    if has_time:
        ds_t = ds.isel(
            time=i
        )
    else:
        ds_t = ds

    # 加载当前时间
    ds_t = ds_t.compute()

    # --------------------------
    # 三维插值
    # --------------------------

    ds_out = ds_t.interp(
        {
            depth_name:
                target_depth,
            lon_name:
                lon_new,
            lat_name:
                lat_new
        },
        method="linear"
    )

    # 恢复time维
    if has_time:

        time_value = (
            ds.time.isel(time=i)
            .values
        )

        ds_out = ds_out.expand_dims(
            time=[
                time_value
            ]
        )

    # ==================================================
    # 写入
    # ==================================================

    if first:

        print(
            "Create netCDF"
        )

        ds_out.to_netcdf(
            output_file,
            format="NETCDF4",
            unlimited_dims=[
                "time"
            ]
            if has_time else None
        )

        first = False

    else:

        print(
            "Append"
        )

        with netCDF4.Dataset(
            output_file,
            "a"
        ) as nc:

            if has_time:

                index = (
                    len(
                        nc.dimensions["time"]
                    )
                )

                # 写time
                nc.variables["time"][index] = (
                    ds_out.time.values[0]
                )

                # 写变量
                for var in ds_out.data_vars:

                    nc.variables[var][index, :, :, :] = (
                        ds_out[var].values
                    )

    print(
        f"Finished {i+1}, "
        f"time={time()-t_start:.2f}s"
    )

    del ds_t
    del ds_out

# ======================================================
# 检查输出
# ======================================================

print("\n[6/6] Check output")

ds_final = xr.open_dataset(
    output_file
)

print(ds_final)

print("\nFinished successfully")
