# test/test_repository.py
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest
from test_config import replace

from nox_python_standards.cli import main
from nox_python_standards.config import SNAPSHOT, Configuration
from nox_python_standards.repository import files, project_root


def _tree(root: Path) -> dict[Path, tuple[int, bytes | str | None]]:
    result: dict[Path, tuple[int, bytes | str | None]] = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        mode = path.lstat().st_mode
        contents = None
        if stat.S_ISLNK(mode):
            contents = os.readlink(path)
        elif stat.S_ISREG(mode):
            contents = path.read_bytes()
        result[relative] = (mode, contents)
    return result


@pytest.mark.parametrize("name", ["project ", " project  ", "project\n"])
@pytest.mark.parametrize("explicit", [False, True])
def test_commands_use_exact_worktree(
    consumer: Path, version_tools: Path, name: str, explicit: bool
) -> None:
    target = consumer / name
    sibling = consumer / name.rstrip()
    config = (consumer / "pyproject.toml").read_text() + (
        '\n[tool.nox-python-standards.docs]\ninclude = ["AGENTS.md"]\n'
    )
    for root, length in ((target, 90), (sibling, 99)):
        subprocess.run(["git", "init", "--quiet", root], check=True)
        (root / "src").mkdir()
        (root / "pyproject.toml").write_text(
            config.replace("line-length = 88", f"line-length = {length}")
        )
    (target / "AGENTS.md").write_text("# Intended guide\n")
    (sibling / "AGENTS.md").write_text("[Missing](absent.md)\n")
    original = _tree(sibling)
    cwd = sibling if explicit else target / "src"
    options = ["--root", str(target)] if explicit else []
    for command, args in (
        ("nox-py-standards", ["sync"]),
        ("nox-py-standards", ["check"]),
        ("nox-docs-check", []),
    ):
        subprocess.run([command, *options, *args], cwd=cwd, check=True)
        assert _tree(sibling) == original
    assert (target / "pyproject.toml").read_text() == config
    assert (target / SNAPSHOT).read_bytes() == (consumer / SNAPSHOT).read_bytes()
    assert version_tools.exists()


@pytest.mark.skipif(sys.platform == "darwin", reason="Requires non-UTF-8 filenames")
def test_git_paths_round_trip_filesystem_bytes(tmp_path: Path) -> None:
    root = tmp_path / os.fsdecode(b"repo-\xff")
    subprocess.run(["git", "init", "--quiet", root], check=True)
    source = Path(os.fsdecode(b"file-\xfe.py"))
    (root / source).touch()
    assert project_root(root) == root.resolve()
    assert files(root) == [source]


@pytest.mark.parametrize(
    ("kind", "diagnostic"),
    [
        ("parent-file", ".noxala"),
        ("parent-link", "symlink"),
        ("missing-parent-link", "symlink"),
        ("snapshot-directory", str(SNAPSHOT)),
        ("snapshot-fifo", str(SNAPSHOT)),
        ("snapshot-link", "symlink"),
        ("project-link", "symlink"),
        ("project-directory", "pyproject.toml"),
    ],
)
def test_invalid_destination_leaves_checkout_intact(
    consumer: Path, kind: str, diagnostic: str, capsys: pytest.CaptureFixture[str]
) -> None:
    replace(consumer, "line-length = 88", "line-length = 120")
    snapshot = consumer / SNAPSHOT
    snapshot.write_text("old guidance")
    project = consumer / "pyproject.toml"
    if kind == "parent-file":
        snapshot.parent.rename(consumer / "backup")
        snapshot.parent.write_text("occupied")
    elif kind == "parent-link":
        backup = snapshot.parent.rename(consumer / "backup")
        snapshot.parent.symlink_to(backup)
    elif kind == "missing-parent-link":
        snapshot.parent.rename(consumer / "backup")
        snapshot.parent.symlink_to(consumer / "absent")
    elif kind == "snapshot-directory":
        snapshot.unlink()
        snapshot.mkdir()
    elif kind == "snapshot-fifo":
        snapshot.unlink()
        os.mkfifo(snapshot)
    elif kind == "snapshot-link":
        snapshot.unlink()
        snapshot.symlink_to(consumer / "absent")
    elif kind == "project-link":
        backup = project.rename(consumer / "backup")
        project.symlink_to(backup)
    else:
        project.rename(consumer / "backup")
        project.mkdir()
    original = _tree(consumer)
    assert main(["--root", str(consumer), "sync"]) == 1
    assert diagnostic in capsys.readouterr().err
    assert _tree(consumer) == original


@pytest.mark.skipif(os.geteuid() == 0, reason="Root bypasses filesystem permissions")
@pytest.mark.parametrize("case", ["unreadable", "unwritable", "matching"])
def test_snapshot_permissions(consumer: Path, case: str) -> None:
    project = consumer / "pyproject.toml"
    project.chmod(0o640)
    expected = _tree(consumer)
    replace(consumer, "line-length = 88", "line-length = 100")
    snapshot = consumer / SNAPSHOT
    if case != "matching":
        snapshot.write_text("old")
    original = _tree(consumer)
    inode = snapshot.stat().st_ino
    restricted = snapshot if case == "unreadable" else snapshot.parent
    previous = stat.S_IMODE(restricted.stat().st_mode)
    restricted.chmod(0 if case == "unreadable" else 0o555)
    try:
        mode = restricted.stat().st_mode
        result = subprocess.run(
            ["nox-py-standards", "sync"], cwd=consumer, text=True, capture_output=True
        )
        assert restricted.stat().st_mode == mode
    finally:
        restricted.chmod(previous)
    assert snapshot.stat().st_ino == inode
    if case == "matching":
        assert result.returncode == 0, result.stderr
        Configuration.read(consumer).check()
        assert _tree(consumer) == expected
    else:
        assert result.returncode == 1
        assert str(SNAPSHOT) in result.stderr
        assert _tree(consumer) == original


def test_late_staging_error_cleans_both_temporaries(
    consumer: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    replace(consumer, "line-length = 88", "line-length = 100")
    (consumer / SNAPSHOT).write_text("old")
    original = _tree(consumer)
    real_chmod = os.fchmod
    calls = 0

    def fail_second_chmod(descriptor: int, mode: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated failure after writing both files")
        real_chmod(descriptor, mode)

    monkeypatch.setattr(os, "fchmod", fail_second_chmod)
    assert main(["--root", str(consumer), "sync"]) == 1
    assert str(SNAPSHOT) in capsys.readouterr().err
    assert calls == 2
    assert _tree(consumer) == original
