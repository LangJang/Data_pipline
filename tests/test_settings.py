"""Tests for configuration loading, path resolution and validation.

Deliberately dependency-free (no pytest fixtures) so the suite also runs with
``python tests/run.py`` when pytest is not installed.
"""

import itertools
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from scs_pipeline.settings import ConfigError, load_settings, project_root

_COUNTER = itertools.count()

VALID = """
grid:
  standard_depths: [0, 20, 40]
  resolution: 0.05
  compression:
    complevel: 5
cmems:
  raw_dir: data/raw/cmems
  processed_dir: data/processed
roms:
  raw_dir: data/raw/roms
  out_dir: data/processed/roms
"""


@contextmanager
def expect_error(exc=ConfigError):
    try:
        yield
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__} to be raised")


def _tmpdir() -> Path:
    # Scratch space inside the repo: works in sandboxed environments where the
    # OS temp directory is not writable. Ignored by git.
    scratch = Path(__file__).resolve().parents[1] / "tests" / "_scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    path = scratch / f"case-{os.getpid()}-{next(_COUNTER)}"
    path.mkdir(exist_ok=True)
    return path


def _write(tmpdir: Path, name: str, text: str) -> Path:
    path = tmpdir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_project_root_contains_pyproject():
    root = project_root()
    assert (root / "pyproject.toml").is_file()


def test_default_config_loads():
    settings = load_settings(use_local=False)
    assert settings.get_in("cmems.raw_dir") == "data/raw/cmems"
    assert settings.path("roms.out_dir").is_absolute()
    assert settings.path("roms.out_dir") == settings.root / "data/processed/roms"


def test_relative_paths_resolve_against_root_not_cwd():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID)
    settings = load_settings(config_path="cfg.yaml", root=tmp, use_local=False)
    assert settings.path("cmems.raw_dir") == tmp / "data/raw/cmems"


def test_absolute_paths_are_kept():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID.replace(
        "raw_dir: data/raw/roms", "raw_dir: D:/elsewhere/roms"))
    settings = load_settings(config_path="cfg.yaml", root=tmp, use_local=False)
    assert settings.path("roms.raw_dir") == Path("D:/elsewhere/roms")


def test_local_yaml_overrides_default():
    tmp = _tmpdir()
    _write(tmp, "configs/default.yaml", VALID)
    _write(tmp, "configs/local.yaml", "roms:\n  out_dir: E:/out\n")
    settings = load_settings(root=tmp)
    assert settings.path("roms.out_dir") == Path("E:/out")
    # untouched keys survive the merge
    assert settings.path("roms.raw_dir") == tmp / "data/raw/roms"


def test_case_config_overlays_default():
    """--config 只写差异，其余从 configs/default.yaml 继承。"""
    tmp = _tmpdir()
    _write(tmp, "configs/default.yaml", VALID)
    _write(tmp, "cases/a.yaml", "cmems:\n  raw_dir: data/other\n")
    settings = load_settings(config_path="cases/a.yaml", root=tmp, use_local=False)
    assert settings.path("cmems.raw_dir") == tmp / "data/other"      # 覆盖
    assert settings.path("roms.raw_dir") == tmp / "data/raw/roms"    # 继承


def test_local_yaml_wins_over_case_config():
    tmp = _tmpdir()
    _write(tmp, "configs/default.yaml", VALID)
    _write(tmp, "cases/a.yaml", "roms:\n  out_dir: E:/case\n")
    _write(tmp, "configs/local.yaml", "roms:\n  out_dir: F:/local\n")
    settings = load_settings(config_path="cases/a.yaml", root=tmp)
    assert settings.path("roms.out_dir") == Path("F:/local")


def test_missing_config_file_raises():
    tmp = _tmpdir()
    with expect_error():
        load_settings(config_path="nope.yaml", root=tmp, use_local=False)


def test_non_increasing_depths_raise():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID.replace("[0, 20, 40]", "[0, 40, 20]"))
    with expect_error():
        load_settings(config_path="cfg.yaml", root=tmp, use_local=False)


def test_bad_complevel_raises():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID.replace("complevel: 5", "complevel: 42"))
    with expect_error():
        load_settings(config_path="cfg.yaml", root=tmp, use_local=False)


def test_missing_section_raises():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID.replace("roms:\n", "roms_typo:\n"))
    with expect_error():
        load_settings(config_path="cfg.yaml", root=tmp, use_local=False)


def test_bad_roms_method_raises():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID + "  method: nearest\n")
    with expect_error():
        load_settings(config_path="cfg.yaml", root=tmp, use_local=False)


def test_bad_min_valid_fraction_raises():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID + "  min_valid_fraction: 1.5\n")
    with expect_error():
        load_settings(config_path="cfg.yaml", root=tmp, use_local=False)


def test_bad_lon_range_raises():
    tmp = _tmpdir()
    _write(tmp, "cfg.yaml", VALID.replace(
        "resolution: 0.05", "resolution: 0.05\n  lon_range: [90.0, 80.0]"))
    with expect_error():
        load_settings(config_path="cfg.yaml", root=tmp, use_local=False)
