# docs/examples/check_coverage.py
"""Run from the consumer root. Choose real paths from each required source tree."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

SAMPLES = (Path("src/example.py"), Path("test/test_example.py"))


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
    selected = {Path(line).resolve() for line in listing.splitlines()}
    for path in SAMPLES:
        if path.resolve() not in selected:
            raise SystemExit(f"Ruff skipped {path}")

    # A dependency listing includes imports outside Pyright's selected roots.
    # Require a diagnostic at each path using the consumer's own include rules.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        shutil.copyfile("pyproject.toml", root / "pyproject.toml")
        for path in SAMPLES:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text('sample: int = "wrong type"\n')
        result = subprocess.run(
            ["pyright", "--outputjson"],
            cwd=root,
            text=True,
            stdout=subprocess.PIPE,
            check=False,
        )
        if result.returncode not in (0, 1):
            raise SystemExit(f"Pyright failed with exit code {result.returncode}")
        checked = {
            Path(item["file"]).resolve()
            for item in json.loads(result.stdout)["generalDiagnostics"]
            if item.get("rule") == "reportAssignmentType"
        }
        for path in SAMPLES:
            if root / path not in checked:
                raise SystemExit(f"Pyright skipped {path}")


if __name__ == "__main__":
    check_coverage()
