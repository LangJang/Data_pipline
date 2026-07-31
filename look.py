import xarray as xr
import numpy as np
import os


input_file = "output/SCS_bottom_cmems.nc"

print("Opening dataset...")

ds = xr.open_dataset(
    input_file,
    chunks={"time": 1}
)

print(ds)
