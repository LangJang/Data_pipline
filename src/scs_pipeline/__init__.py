"""SCS oceanographic data pipeline.

One package for the whole workflow:

    download  CMEMS subset via the Copernicus Marine API
    regrid    CMEMS 0.25° → 0.05° × 14 standard depths, time-repair, compress
    bottom    CMEMS per-pixel deepest valid layer → 2D+time product
    depth     ROMS sigma-coordinates → fixed depth levels
    preview   NetCDF inspection and quick-look plots

Run as ``python -m scs_pipeline <command> --help``.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
