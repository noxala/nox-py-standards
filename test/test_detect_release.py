# test/test_detect_release.py
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

_DETECTOR = Path(__file__).resolve().parents[1] / "tools/detect_release.py"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], cwd=root, text=True).strip()


def _commit(
    root: Path, version: str, *, name: str = "nox-py-standards", description: str = ""
) -> str:
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = {version}\n'
        f'description = "{description}"\n'
    )
    _git(root, "add", "pyproject.toml")
    _git(
        root,
        "-c",
        "user.name=Tester",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--no-gpg-sign",
        "-m",
        "Update project metadata",
    )
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def before(tmp_path: Path) -> str:
    _git(tmp_path, "init", "--quiet")
    return _commit(tmp_path, '"1.2.3"')


def _detect(root: Path, before: str, after: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, str(_DETECTOR), before, after],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert _git(root, "tag", "--list") == ""
    assert _git(root, "status", "--porcelain") == ""
    return result


def test_metadata_change_produces_no_tag(tmp_path: Path, before: str) -> None:
    after = _commit(tmp_path, '"1.2.3"', description="Edited")
    result = _detect(tmp_path, before, after)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_bump_uses_exact_push_even_after_a_later_commit(
    tmp_path: Path, before: str
) -> None:
    after = _commit(tmp_path, '"1.2.4rc1"')
    _commit(tmp_path, '"1.2.4"')
    result = _detect(tmp_path, before, after)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "tag=v1.2.4rc1\n"


def test_missing_commit_cannot_be_treated_as_unchanged(
    tmp_path: Path, before: str
) -> None:
    result = _detect(tmp_path, before, "0" * 40)
    assert result.returncode != 0
    assert "Cannot read project metadata" in result.stderr
    assert result.stdout == ""


def test_rename_fails_even_without_a_bump(tmp_path: Path, before: str) -> None:
    after = _commit(tmp_path, '"1.2.3"', name="another-project")
    result = _detect(tmp_path, before, after)
    assert result.returncode != 0
    assert "renames" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize(
    "version", ['""', "123", '"bad"', '"1.2.4 dev"', '"1.2/4"', '"v1.2.4"']
)
def test_invalid_version_has_no_output(
    tmp_path: Path, before: str, version: str
) -> None:
    result = _detect(tmp_path, before, _commit(tmp_path, version))
    assert result.returncode != 0
    assert "package version" in result.stderr
    assert result.stdout == ""
