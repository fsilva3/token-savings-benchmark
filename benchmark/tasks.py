"""Task discovery, materialization, and pytest evaluation."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TASKS_DIR = REPO_ROOT / "tasks"
FIXTURES_DIR = REPO_ROOT / "fixtures"


@dataclass
class Task:
    id: str
    kind: str  # "from_scratch" | "feature" | "bug_fix"
    fixture: str | None
    test_command: str
    description: str
    task_dir: Path

    @property
    def extra_tests_dir(self) -> Path | None:
        d = self.task_dir / "extra_tests"
        return d if d.exists() else None

    @property
    def seed_script(self) -> Path | None:
        s = self.task_dir / "seed.py"
        return s if s.exists() else None


def load_task(task_dir: Path) -> Task:
    meta = json.loads((task_dir / "task.json").read_text())
    desc = (task_dir / meta["description_file"]).read_text()
    return Task(
        id=meta["id"],
        kind=meta["kind"],
        fixture=meta.get("fixture"),
        test_command=meta["test_command"],
        description=desc,
        task_dir=task_dir,
    )


def discover_tasks() -> list[Task]:
    out: list[Task] = []
    for p in sorted(TASKS_DIR.iterdir()):
        if p.is_dir() and (p / "task.json").exists():
            out.append(load_task(p))
    return out


_IGNORE_NAMES = ("__pycache__", ".pytest_cache", ".graph.db")


def _copy_tree_clean(src: Path, dest: Path) -> None:
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*_IGNORE_NAMES))


def materialize_workdir(task: Task, workdir: Path) -> None:
    """Populate workdir with the task's starting state (fixture + extra tests + seed bug)."""
    workdir.mkdir(parents=True, exist_ok=True)
    if task.fixture is not None:
        src = FIXTURES_DIR / task.fixture
        if not src.exists():
            raise FileNotFoundError(f"fixture not found: {src}")
        # Copy contents (not the dir itself) so workdir holds app/, tests/, conftest.py at top
        for entry in src.iterdir():
            if entry.name in _IGNORE_NAMES:
                continue
            dest = workdir / entry.name
            if entry.is_dir():
                _copy_tree_clean(entry, dest)
            else:
                shutil.copy2(entry, dest)

    # For from-scratch tasks, the task's own tests/ dir is the acceptance suite
    task_tests = task.task_dir / "tests"
    if task_tests.exists():
        target = workdir / "tests"
        target.mkdir(parents=True, exist_ok=True)
        for entry in task_tests.iterdir():
            if entry.name in _IGNORE_NAMES:
                continue
            if entry.is_dir():
                _copy_tree_clean(entry, target / entry.name)
            else:
                shutil.copy2(entry, target / entry.name)

    # Drop in extra tests (added on top of fixture for feature/bug-fix tasks)
    if task.extra_tests_dir:
        target = workdir / "tests"
        target.mkdir(parents=True, exist_ok=True)
        for f in task.extra_tests_dir.iterdir():
            if f.name in _IGNORE_NAMES:
                continue
            shutil.copy2(f, target / f.name)

    # Apply seed (introduces a bug, etc.)
    if task.seed_script:
        spec = importlib.util.spec_from_file_location("_seed", task.seed_script)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        mod.seed(workdir)


def run_tests(task: Task, workdir: Path, timeout: int = 120) -> tuple[bool, str]:
    """Run the task's test command in workdir. Returns (passed, combined_output)."""
    proc = subprocess.run(
        ["bash", "-lc", task.test_command],
        cwd=workdir,
        capture_output=True,
        timeout=timeout,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    return proc.returncode == 0, out + "\n" + err
