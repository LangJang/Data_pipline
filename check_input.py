import xarray as xr
import config

roms_file = config.roms_file
cmems_file = config.pre_cmes_file


print("="*60)
print("ROMS")
print("="*60)

roms = xr.open_dataset(
    roms_file
)

print(roms)

print("\nVariables:")
print(list(roms.variables))


print("\n\nCMEMS")
print("="*60)

cmems = xr.open_dataset(
    cmems_file
)

print(cmems)

print("\nVariables:")
print(list(cmems.variables))