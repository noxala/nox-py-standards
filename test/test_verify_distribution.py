# test/test_verify_distribution.py
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.parametrize("pin", ["1.2.*", "1.2.4"])
def test_distribution_rejects_runtime_drift_before_build(
    tmp_path: Path, pin: str
) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    verifier = tools / "verify_distribution.py"
    shutil.copyfile(
        Path(__file__).resolve().parents[1] / "tools" / verifier.name, verifier
    )
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\ndependencies = ["tomlkit=={pin}"]\n'
    )
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "tomlkit"\nversion = "1.2.3"\n'
    )
    result = subprocess.run(
        [sys.executable, str(verifier)],
        cwd=tmp_path,
        env={**os.environ, "UV_OFFLINE": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "Expected only tomlkit==1.2.3 as pinned in uv.lock" in result.stderr
