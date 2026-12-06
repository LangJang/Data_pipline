"""Configuration loading, path resolution and validation.

One YAML file (``configs/default.yaml``) is the single source of truth for every
path and knob in the pipeline. ``configs/local.yaml`` -- git-ignored -- is
deep-merged on top of it for machine-specific paths.

Resolution rules, applied everywhere without exception:

1. Every relative path in the config is resolved against the **project root**
   (the directory holding ``pyproject.toml``), never against the current
   working directory.
2. ``configs/local.yaml`` overrides ``configs/default.yaml`` key by key.
3. ``SCS_PIPELINE_ROOT`` overrides project-root detection and ``SCS_CONFIG``
   overrides the config path; a ``--config`` command line flag wins over both.
"""

from __future__ import annotations

import copy
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

#: Config file looked up relative to the project root when none is given.
DEFAULT_CONFIG = "configs/default.yaml"

#: Machine-specific override file, merged on top of the default config.
LOCAL_CONFIG = "configs/local.yaml"

#: Environment variable pointing at an alternative project root.
ROOT_ENV = "SCS_PIPELINE_ROOT"

#: Environment variable pointing at an alternative config file.
CONFIG_ENV = "SCS_CONFIG"


class ConfigError(RuntimeError):
    """Raised when the configuration is missing, unreadable or invalid."""


# ---------------------------------------------------------------------------
# Project root
# ---------------------------------------------------------------------------

def project_root() -> Path:
    """Return the project root, i.e. the directory containing pyproject.toml."""
    env = os.environ.get(ROOT_ENV)
    if env:
        root = Path(env).expanduser().resolve()
        if not root.is_dir():
            raise ConfigError(f"{ROOT_ENV}={env!r} is not a directory")
        return root

    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent

    return Path.cwd()


# ---------------------------------------------------------------------------
# Deep merge
# ---------------------------------------------------------------------------

def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict:
    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


# ---------------------------------------------------------------------------
# Settings object
# ---------------------------------------------------------------------------

class Settings(Mapping):
    """Read-only, path-aware view over the merged configuration."""

    def __init__(self, data: Mapping[str, Any], root: Path, source: Path):
        self._data = copy.deepcopy(dict(data))
        self.root = Path(root)
        self.source = Path(source)

    # -- mapping protocol ---------------------------------------------------
    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        return f"Settings(root={self.root}, source={self.source})"

    # -- accessors ----------------------------------------------------------
    def section(self, name: str) -> dict:
        """Return a top-level section, raising :class:`ConfigError` if absent."""
        value = self._data.get(name)
        if not isinstance(value, dict):
            raise ConfigError(
                f"missing config section '{name}' in {self.source}"
            )
        return value

    def get_in(self, dotted: str, default: Any = None) -> Any:
        """Return a nested value addressed as ``'cmems.download.time_start'``."""
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, Mapping) or part not in node:
                return default
            node = node[part]
        return node

    def resolve(self, value: str | os.PathLike) -> Path:
        """Resolve ``value`` against the project root (absolute paths kept)."""
        path = Path(value).expanduser()
        return path if path.is_absolute() else (self.root / path)

    def path(self, dotted: str) -> Path:
        """Resolve a config value that must denote a path."""
        value = self.get_in(dotted)
        if value is None:
            raise ConfigError(
                f"missing path config '{dotted}' in {self.source}"
            )
        if not isinstance(value, (str, os.PathLike)):
            raise ConfigError(
                f"config '{dotted}' should be a path, got {value!r}"
            )
        return self.resolve(value)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate(data: Mapping[str, Any], source: Path) -> None:
    """Raise :class:`ConfigError` if the merged config cannot be used."""

    def fail(msg: str) -> None:
        raise ConfigError(f"{source}: {msg}")

    grid = data.get("grid")
    if not isinstance(grid, Mapping):
        fail("missing 'grid' section")

    depths = grid.get("standard_depths")
    if not isinstance(depths, list) or not depths:
        fail("'grid.standard_depths' must be a non-empty list")
    try:
        numeric = [float(d) for d in depths]
    except (TypeError, ValueError):
        fail("'grid.standard_depths' must contain numbers")
    if any(b <= a for a, b in zip(numeric, numeric[1:])):
        fail("'grid.standard_depths' must be strictly increasing")
    if numeric[0] < 0:
        fail("'grid.standard_depths' must be non-negative (positive down)")

    resolution = grid.get("resolution")
    if not isinstance(resolution, (int, float)) or resolution <= 0:
        fail("'grid.resolution' must be a positive number")

    complevel = (grid.get("compression") or {}).get("complevel", 5)
    if not isinstance(complevel, int) or not 1 <= complevel <= 9:
        fail("'grid.compression.complevel' must be an integer in 1..9")

    # Optional explicit target domain for horizontal regridding. When omitted,
    # ROMS derives the target axes from the source grid, aligned to resolution.
    for key, lower, upper in (("lon_range", -360.0, 360.0),
                              ("lat_range", -90.0, 90.0)):
        value = grid.get(key)
        if value is None:
            continue
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            fail(f"'grid.{key}' must be a two-element list")
        try:
            first, second = (float(v) for v in value)
        except (TypeError, ValueError):
            fail(f"'grid.{key}' must contain numbers")
        if not lower <= first < second <= upper:
            fail(f"'grid.{key}' must satisfy {lower} <= min < max <= {upper}")

    for section in ("cmems", "roms"):
        if not isinstance(data.get(section), Mapping):
            fail(f"missing '{section}' section")

    datasets = data["cmems"].get("datasets")
    if datasets is not None and not isinstance(datasets, Mapping):
        fail("'cmems.datasets' must map filename -> list of variables")

    roms = data["roms"]
    regrid = roms.get("regrid", False)
    if not isinstance(regrid, bool):
        fail("'roms.regrid' must be a boolean")
    method = roms.get("method", "bilinear")
    if method not in ("bilinear", "linear"):
        fail("'roms.method' must be 'bilinear'")
    flow_product = roms.get("flow_product", "separate")
    if flow_product not in ("separate", "none"):
        fail("'roms.flow_product' must be 'separate' or 'none'")
    min_valid = roms.get("min_valid_fraction", 0.5)
    if not isinstance(min_valid, (int, float)) or not 0.0 <= float(min_valid) <= 1.0:
        fail("'roms.min_valid_fraction' must be a number in 0..1")


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, Mapping):
        raise ConfigError(f"{path}: top level must be a mapping")
    return dict(data)


def load_settings(
    config_path: str | os.PathLike | None = None,
    root: str | os.PathLike | None = None,
    use_local: bool = True,
) -> Settings:
    """Load, merge and validate the configuration.

    叠加顺序（后者覆盖前者）::

        configs/default.yaml  →  --config 指定的文件  →  configs/local.yaml

    ``--config`` 因此可以只写与默认值不同的部分，用来区分不同测试/算例，
    而机器相关的路径仍然放在 ``local.yaml`` 里并且优先级最高。
    """
    root_path = Path(root) if root is not None else project_root()

    if config_path is None:
        config_path = os.environ.get(CONFIG_ENV) or DEFAULT_CONFIG
    path = Path(config_path)
    if not path.is_absolute():
        path = root_path / path
    if not path.is_file():
        raise ConfigError(
            f"config file not found: {path}\n"
            f"hint: copy configs/local.example.yaml to configs/local.yaml "
            f"and adjust the paths"
        )

    default_path = root_path / DEFAULT_CONFIG
    if default_path.is_file() and default_path.resolve() != path.resolve():
        data = _deep_merge(_read_yaml(default_path), _read_yaml(path))
    else:
        data = _read_yaml(path)

    if use_local:
        local = root_path / LOCAL_CONFIG
        if local.is_file() and local.resolve() != path.resolve():
            data = _deep_merge(data, _read_yaml(local))

    validate(data, path)
    return Settings(data, root_path, path)


# ---------------------------------------------------------------------------
# Process-wide singleton used by the CLI
# ---------------------------------------------------------------------------

_CACHED: Settings | None = None


def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first use."""
    global _CACHED
    if _CACHED is None:
        _CACHED = load_settings()
    return _CACHED


def set_settings(settings: Settings | None) -> None:
    """Replace (or clear) the process-wide settings."""
    global _CACHED
    _CACHED = settings


def load_from_cli(config_path: str | os.PathLike | None) -> Settings:
    """Load settings honouring an optional ``--config`` value and cache them."""
    settings = load_settings(config_path) if config_path else load_settings()
    set_settings(settings)
    return settings
