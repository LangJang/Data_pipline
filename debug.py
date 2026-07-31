import netCDF4
import numpy as np

file = "./output/cmems_uniform.nc"

nc = netCDF4.Dataset(file, "a")

time_var = nc.variables["time"]

print("Before:")
print(time_var[:10])
print(time_var.units)

# 假设你的数据是每日连续时间
time_var[:] = np.arange(len(time_var), dtype=np.int32)

print("After:")
print(time_var[:10])

nc.close()

print("time repaired")