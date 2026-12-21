# test/test_repository.py
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest
from test_config import replace

from nox_python_standards import repository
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
        ("nox-docs-check", []),
    ):
        subprocess.run([command, *options, *args], cwd=cwd, check=True)
        assert _tree(sibling) == original
    assert (target / "pyproject.toml").read_text() == config
    assert (target / SNAPSHOT).read_bytes() == (consumer / SNAPSHOT).read_bytes()

    synced = _tree(target)
    result = subprocess.run(
        ["nox-py-standards", *options, "check"],
        cwd=cwd,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 1
    assert (
        f"Directory {target.resolve().as_posix()!r} has leading or trailing whitespace."
        in result.stderr
    )
    assert _tree(target) == synced
    assert _tree(sibling) == original
    assert not version_tools.exists()


def test_check_reports_each_directory_with_whitespace(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tracked = "src/ tracked"
    for name in (tracked, "guides /chapter\t", "notes\u00a0"):
        directory = consumer / name
        directory.mkdir(parents=True)
        (directory / "first.txt").touch()
        (directory / "second.txt").touch()
    subprocess.run(["git", "add", "--", tracked], cwd=consumer, check=True)

    original = _tree(consumer)
    assert main(["check"]) == 1
    error = capsys.readouterr().err
    for name in (tracked, "guides ", "guides /chapter\t", "notes\u00a0"):
        diagnostic = f"Directory {name!r} has leading or trailing whitespace."
        assert error.count(diagnostic) == 1
    assert _tree(consumer) == original
    assert not version_tools.exists()


@pytest.mark.parametrize("ignore_case", ["false", "true"])
def test_check_scans_git_inventory_once_per_invocation(
    consumer: Path,
    version_tools: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ignore_case: str,
) -> None:
    subprocess.run(
        ["git", "config", "core.ignoreCase", ignore_case], cwd=consumer, check=True
    )
    git = repository.git
    full_scans = 0

    def count_inventory_scans(root: Path, *arguments: str) -> bytes:
        nonlocal full_scans
        if {"ls-files", "--cached", "--others"} <= set(arguments):
            full_scans += 1
        return git(root, *arguments)

    monkeypatch.setattr(repository, "git", count_inventory_scans)
    assert main(["check"]) == 0
    assert full_scans == 1
    assert version_tools.exists()

    directory = consumer / "docs "
    directory.mkdir()
    (directory / "guide.md").touch()
    assert main(["check"]) == 1
    assert full_scans == 2
    diagnostic = "Directory 'docs ' has leading or trailing whitespace."
    assert diagnostic in capsys.readouterr().err


def test_directory_check_accepts_conventional_names_and_scopes_inventory(
    consumer: Path, version_tools: Path
) -> None:
    root = consumer / " parent " / "checkout"
    subprocess.run(["git", "init", "--quiet", root], check=True)
    for relative in (Path("pyproject.toml"), Path("src/example.py"), SNAPSHOT):
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((consumer / relative).read_bytes())
    (root / ".gitignore").write_text("/scratch/\n")
    for name in (
        ".github",
        "_static",
        "__tests__",
        "src_",
        "src.",
        "src-",
        "test data",
        "données",
        "scratch/ ignored ",
        "vendor/ vendored ",
    ):
        directory = root / name
        directory.mkdir(parents=True)
        (directory / " file ").touch()

    original = _tree(root)
    assert main(["--root", str(root), "check"]) == 0
    assert _tree(root) == original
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
    ("source", "variant"),
    [
        ("src/app", "src/App"),
        ("src/app/first.py", "src/app/FIRST.py"),
        ("src/app/first.py", "src/App/first.py"),
    ],
)
def test_separate_git_entries_can_share_a_target(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    source: str,
    variant: str,
) -> None:
    app = consumer / "src/app"
    app.mkdir()
    if (consumer / "src/App").exists():
        pytest.skip("Requires case-sensitive siblings")
    (app / "first.py").write_text("VALUE = 1\n")
    subprocess.run(["git", "add", "src/app/first.py"], check=True)
    selected, other = consumer / source, consumer / variant
    if selected.is_dir():
        other.symlink_to("app", target_is_directory=True)
    else:
        if other.parent != app:
            other.parent.mkdir()
            (other.parent / "ruff.toml").touch()
        other.hardlink_to(selected)
    assert selected.samefile(other)
    assert Path(variant) in files(consumer)
    replace(consumer, 'sources = ["src"]', f'sources = ["{source}"]')

    conflict = app / "ruff.toml"
    conflict.touch()
    for command in ("check", "sync"):
        assert main([command]) == 1
        assert "src/app/ruff.toml" in capsys.readouterr().err
    conflict.unlink()
    expected = _tree(consumer)
    replace(consumer, "line-length = 88", "line-length = 100")
    (consumer / SNAPSHOT).write_text("old")
    assert main(["sync"]) == 0
    assert _tree(consumer) == expected
    assert selected.samefile(other)
    assert not version_tools.exists()
    assert main(["check"]) == 0


@pytest.mark.parametrize(
    ("relative", "kind"),
    [
        (SNAPSHOT.parent, "file"),
        (SNAPSHOT.parent, "link"),
        (SNAPSHOT.parent, "dangling"),
        (SNAPSHOT, "directory"),
        (SNAPSHOT, "fifo"),
        (SNAPSHOT, "dangling"),
        (Path("pyproject.toml"), "link"),
        (Path("pyproject.toml"), "directory"),
    ],
)
def test_invalid_destination_leaves_checkout_intact(
    consumer: Path, relative: Path, kind: str, capsys: pytest.CaptureFixture[str]
) -> None:
    replace(consumer, "line-length = 88", "line-length = 120")
    (consumer / SNAPSHOT).write_text("old guidance")
    path = consumer / relative
    backup = path.rename(consumer / "backup")
    if kind == "file":
        path.write_text("occupied")
    elif kind == "directory":
        path.mkdir()
    elif kind == "fifo":
        os.mkfifo(path)
    else:
        path.symlink_to(backup if kind == "link" else consumer / "absent")

    original = _tree(consumer)
    assert main(["--root", str(consumer), "sync"]) == 1
    assert str(relative) in capsys.readouterr().err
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
