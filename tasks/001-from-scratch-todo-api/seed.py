"""For from-scratch task: copy conftest.py and tests/test_baseline.py from the
fixture into the workdir so the spec (tests + harness) is present from turn 1,
without any of the implementation.
"""

import shutil
from pathlib import Path


def seed(workdir: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    fixture = repo_root / "fixtures" / "fastapi_app"

    shutil.copy2(fixture / "conftest.py", workdir / "conftest.py")
    tests_dir = workdir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fixture / "tests" / "test_baseline.py",
                 tests_dir / "test_baseline.py")
