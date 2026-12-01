"""Minimal test runner used when pytest is not installed.

    python tests/run.py

This is a fallback only -- ``python -m pytest`` is the supported entry point
(configuration lives in pyproject.toml).
"""

import importlib.util
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def main() -> int:
    total = 0
    failed = 0
    for test_file in sorted((ROOT / "tests").glob("test_*.py")):
        spec = importlib.util.spec_from_file_location(test_file.stem, test_file)
        module = importlib.util.module_from_spec(spec)
        sys.modules[test_file.stem] = module
        spec.loader.exec_module(module)

        for name in sorted(dir(module)):
            if not name.startswith("test_"):
                continue
            func = getattr(module, name)
            if not callable(func):
                continue
            total += 1
            try:
                func()
                print(f"ok    {test_file.name}::{name}")
            except Exception:
                failed += 1
                print(f"FAIL  {test_file.name}::{name}")
                traceback.print_exc()

    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
