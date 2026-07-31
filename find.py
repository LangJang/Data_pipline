import copernicusmarine


ds = copernicusmarine.open_dataset(
    dataset_id=

    # 生物信息数据
    "cmems_mod_glo_bgc_my_0.25deg_P1D-m" 

    # 物理信息数据
    # "GLOBAL_ANALYSISFORECAST_PHY"
    # "cmems_mod_glo_bgc-car_anfc_0.25deg_P1D-m"
)


print(ds)