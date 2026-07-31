import xarray as xr
import numpy as np
import os


# ==========================
# 文件
# ==========================

input_file = "./output/cmems_uniform.nc"

output_file = "./output/SCS_cmems_no3_po4_si.nc"


# ==========================
# 打开数据
# ==========================

print("Opening dataset...")

ds = xr.open_dataset(
    input_file,
    chunks={"time": 1}
)

print(ds)


# ==========================
# float64 -> float32
# ==========================

keep_float64 = [
    "time",
    "depth",
    "latitude",
    "longitude"
]


print("\nConvert float64 -> float32")

for var in ds.data_vars:

    if (
        ds[var].dtype == np.float64
        and var not in keep_float64
    ):

        print(
            f"{var}: float64 -> float32"
        )

        ds[var] = ds[var].astype(
            np.float32
        )


# ==========================
# 压缩设置
# ==========================

encoding = {}


for var in ds.variables:

    # 数据变量压缩
    if var in ds.data_vars:

        encoding[var] = {

            "dtype": "float32",

            "zlib": True,

            "complevel": 5,

            "shuffle": True
        }


    # 坐标变量保持
    else:

        encoding[var] = {
            "zlib": True,
            "complevel": 5,
            "shuffle": True
        }



# ==========================
# 写入
# ==========================

print("\nWriting compressed file...")


if os.path.exists(output_file):

    os.remove(output_file)


ds.to_netcdf(
    output_file,
    format="NETCDF4",
    engine="netcdf4",
    encoding=encoding
)


print("\nFinished")


# ==========================
# 检查
# ==========================

ds_out = xr.open_dataset(
    output_file
)

print(ds_out)


size = (
    os.path.getsize(output_file)
    /
    1024**3
)

print(
    f"\nOutput size: {size:.2f} GB"
)