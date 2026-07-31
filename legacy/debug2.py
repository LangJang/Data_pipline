import xarray as xr

file = "./output/cmems_uniform.nc"

ds = xr.open_dataset(file)

print(ds)

print("\nTime:")
print(ds.time.values[:5])

print("\nDepth:")
print(ds.depth.values)

print("\nVariables:")
print(list(ds.data_vars))

import os

size = os.path.getsize(
    "./output/cmems_uniform.nc"
)

print(size/1024/1024/1024,"GB")