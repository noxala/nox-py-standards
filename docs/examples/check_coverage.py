# docs/examples/check_coverage.py
"""Run from the consumer root. Choose real paths from each required source tree."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

SAMPLES = (Path("src/example.py"), Path("test/test_example.py"))
_ENVIRONMENT_MARKERS = ("pyvenv.cfg", "bin/activate", "Scripts/activate", "conda-meta")


def _stage_samples(root: Path) -> None:
    shutil.copyfile("pyproject.toml", root / "pyproject.toml")
    for path in SAMPLES:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text('sample: int = "wrong type"\n')

    # Pyright can skip an entire directory based on marker presence alone.
    # Reproduce that context without copying environment contents or running
    # activation scripts. Pyright still decides which directories to exclude.
    for parent in {directory for path in SAMPLES for directory in path.parents}:
        for name in _ENVIRONMENT_MARKERS:
            marker = parent / name
            if marker.exists():
                target = root / marker
                target.parent.mkdir(parents=True, exist_ok=True)
                if marker.is_dir():
                    target.mkdir(exist_ok=True)
                else:
                    target.touch()


def check_coverage() -> None:
    for path in SAMPLES:
        if path.is_absolute() or ".." in path.parts:
            raise SystemExit(f"Use a repository-relative sample path for {path}")
        if not path.is_file():
            raise SystemExit(f"Missing coverage sample {path}")

    listing = subprocess.check_output(
        [
            "ruff",
            "check",
            "--config",
            "pyproject.toml",
            "--force-exclude",
            "--show-files",
            "src",
            "test",
        ],
        text=True,
    )
    # Ruff applies per-file rules to the path it selected. A symlink under
    # test/ can have different lint exceptions from its target under src/.
    selected = {os.path.abspath(line) for line in listing.splitlines()}
    for path in SAMPLES:
        if os.path.abspath(path) not in selected:
            raise SystemExit(f"Ruff skipped {path}")

    # A dependency listing includes imports outside Pyright's selected roots.
    # Require a diagnostic at each path using the consumer's own include rules.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        _stage_samples(root)
        # Keep relative PATH entries (including Node) anchored at the checkout.
        result = subprocess.run(
            ["pyright", "--project", str(root / "pyproject.toml"), "--outputjson"],
            text=True,
            stdout=subprocess.PIPE,
            check=False,
        )
        if result.returncode not in (0, 1):
            raise SystemExit(f"Pyright failed with exit code {result.returncode}")
        checked = {
            Path(item["file"])
            for item in json.loads(result.stdout)["generalDiagnostics"]
            if item.get("rule") == "reportAssignmentType"
        }
        for path in SAMPLES:
            if root / path not in checked:
                raise SystemExit(f"Pyright skipped {path}")


if __name__ == "__main__":
    check_coverage()
