# test/test_config.py
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest
import tomlkit

from nox_python_standards.cli import main
from nox_python_standards.config import SNAPSHOT, Configuration
from nox_python_standards.docs_cli import main as docs_main
from nox_python_standards.repository import StandardsError


def replace(root: Path, before: str, after: str) -> None:
    path = root / "pyproject.toml"
    text = path.read_text()
    assert before in text
    path.write_text(text.replace(before, after))


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }


def test_check_and_sync_are_stable_and_preserve_local_values(consumer: Path) -> None:
    replace(consumer, "line-length = 88", "line-length = 88 # review comment")
    replace(
        consumer, 'select = ["A",', 'select = [\n    "A", # preserve rule explanation\n'
    )
    original = snapshot(consumer)
    Configuration.read(consumer).check()
    assert snapshot(consumer) == original
    Configuration.read(consumer).sync()
    Configuration.read(consumer).sync()
    assert snapshot(consumer) == original


@pytest.mark.parametrize(
    ("before", "after", "key"),
    [
        ("line-length = 88", "line-length = 100", "ruff.line-length"),
        ('quote-style = "double"', 'quote-style = "single"', "ruff.format.quote-style"),
        (
            "docstring-code-format = true",
            "docstring-code-format = 1",
            "docstring-code-format",
        ),
        (
            'typeCheckingMode = "strict"',
            'typeCheckingMode = "basic"',
            "typeCheckingMode",
        ),
        (
            'reportMissingImports = "error"',
            "reportMissingImports = false",
            "reportMissingImports",
        ),
        ("ignore = []\n", "", "ruff.lint.ignore"),
        ("unsafe-fixes = false", "unsafe-fixes = true", "ruff.unsafe-fixes"),
        (
            'extend-safe-fixes = ["PT007"]',
            'extend-safe-fixes = ["ALL"]',
            "ruff.lint.extend-safe-fixes",
        ),
        (
            'required-version = "==0.15.14"',
            'required-version = ">=0.15.14"',
            "ruff.required-version",
        ),
        ('"A", "B",', '"B", "A",', "ruff.lint.select"),
    ],
)
def test_drift_fails_read_only_and_explicit_sync_repairs(
    consumer: Path,
    before: str,
    after: str,
    key: str,
) -> None:
    replace(consumer, before, after)
    original = snapshot(consumer)
    with pytest.raises(StandardsError, match=key):
        Configuration.read(consumer).check()
    assert snapshot(consumer) == original
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()
    repaired = snapshot(consumer)
    Configuration.read(consumer).sync()
    assert snapshot(consumer) == repaired
    before_data = tomlkit.parse(original["pyproject.toml"].decode()).unwrap()
    after_data = tomlkit.parse(repaired["pyproject.toml"].decode()).unwrap()
    assert before_data["project"] == after_data["project"]
    assert before_data["dependency-groups"] == after_data["dependency-groups"]
    assert (
        before_data["tool"]["nox-python-standards"]
        == after_data["tool"]["nox-python-standards"]
    )
    assert before_data["tool"]["ruff"]["lint"]["isort"]["known-first-party"] == [
        "example"
    ]
    assert after_data["tool"]["ruff"]["lint"]["isort"]["known-first-party"] == [
        "example"
    ]
    assert (
        before_data["tool"]["pyright"]["executionEnvironments"]
        == after_data["tool"]["pyright"]["executionEnvironments"]
    )


@pytest.mark.parametrize(
    "extra",
    [
        "\n[tool.ruff.lint.extra]\nfoo = true\n",
        "\n[tool.ruff.lint.flake8-bugbear]\nextend-immutable-calls = []\n",
        '\n[tool.ruff.lint]\nextend-select = ["ALL"]\n',  # duplicate table is malformed
    ],
)
def test_unclassified_or_malformed_config_never_syncs(
    consumer: Path, extra: str
) -> None:
    with (consumer / "pyproject.toml").open("a") as output:
        output.write(extra)
    original = snapshot(consumer)
    with pytest.raises(StandardsError):
        Configuration.read(consumer).sync()
    assert snapshot(consumer) == original


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            "reportMissingTypeStubs = false",
            'reportMissingTypeStubs = false\nreportAny = "none"',
        ),
        ('target-version = "py314"', "target-version = 314"),
        ('"SLF001"', '"ALL"'),
        (
            'reportPrivateUsage = "none"',
            'reportPrivateUsage = "none", reportAny = "none"',
        ),
        ('root = "test"', 'root = "."'),
        ("line-length = 88", 'line-length = 88\nextend = "other.toml"'),
        ("line-length = 88", 'line-length = 88\n"lint.select" = ["F"]'),
        (
            'typeCheckingMode = "strict"',
            'typeCheckingMode = "strict"\nextends = "base.json"',
        ),
    ],
)
def test_ownership_whitelist_is_strict(consumer: Path, before: str, after: str) -> None:
    replace(consumer, before, after)
    original = snapshot(consumer)
    with pytest.raises(StandardsError):
        Configuration.read(consumer).sync()
    assert snapshot(consumer) == original


@pytest.mark.parametrize("name", ["ruff.toml", ".ruff.toml", "pyrightconfig.json"])
def test_competing_root_configuration(consumer: Path, name: str) -> None:
    (consumer / name).write_text("")
    with pytest.raises(StandardsError, match=name):
        Configuration.read(consumer)


@pytest.mark.parametrize("blank", ["", "   "])
def test_source_root_must_be_explicit(consumer: Path, blank: str) -> None:
    replace(consumer, 'sources = ["src"]', f'sources = ["{blank}"]')
    with pytest.raises(StandardsError, match="source path"):
        Configuration.read(consumer)
    replace(consumer, f'sources = ["{blank}"]', 'sources = ["."]')
    Configuration.read(consumer).check()


@pytest.mark.parametrize("name", ["ruff.toml", ".ruff.toml", "pyproject.toml"])
def test_nested_configuration_affecting_untracked_source_is_rejected(
    consumer: Path,
    name: str,
) -> None:
    path = consumer / "src" / name
    path.write_text(
        "[tool.ruff]\nline-length = 120\n" if name == "pyproject.toml" else ""
    )
    with pytest.raises(StandardsError, match=name):
        Configuration.read(consumer)
    path.unlink()
    outside = consumer / "fixtures"
    outside.mkdir()
    (outside / name).write_text(path.name)
    Configuration.read(consumer).check()


def test_ignored_vendor_configuration_is_not_traversed(consumer: Path) -> None:
    vendor = consumer / "src/vendor"
    vendor.mkdir()
    (vendor / "example.py").write_text("")
    (vendor / "ruff.toml").write_text("invalid TOML")
    Configuration.read(consumer).check()


def test_ignored_nested_config_still_cannot_shadow_source(consumer: Path) -> None:
    (consumer / ".gitignore").write_text("ruff.toml\n")
    (consumer / "src/ruff.toml").write_text("")
    with pytest.raises(StandardsError, match=r"src/ruff\.toml"):
        Configuration.read(consumer)


@pytest.mark.parametrize(
    ("source", "name", "expected"),
    [
        ("linked/app", "app/first.py", "linked/app"),
        ("linked", "app/first.py", "linked"),
        ("src", "app/first.py", "src/app/ruff.toml"),
        ("src", "lib/first.py", "src/lib/ruff.toml"),
        ("src", "libs/stub.pyi", "src/libs/ruff.toml"),
        ("src", "notes/test.ipynb", "src/notes/ruff.toml"),
    ],
)
def test_ruff_source_conflicts_stop_before_probes_or_repairs(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    source: str,
    name: str,
    expected: str,
) -> None:
    path = consumer / "src" / name
    path.parent.mkdir()
    path.write_text("")
    if path.suffix == ".py":
        subprocess.run(["git", "add", "--", str(path)], cwd=consumer, check=True)
    (consumer / ".gitignore").write_text("ruff.toml\n")
    (path.parent / "ruff.toml").write_text('[lint]\nextend-safe-fixes = ["RUF015"]\n')
    if source.startswith("linked"):
        (consumer / "linked").symlink_to("src", target_is_directory=True)
    replace(consumer, 'sources = ["src"]', f'sources = ["{source}"]')
    for command in ("check", "sync"):
        if command == "sync":
            replace(consumer, "line-length = 88", "line-length = 99")
        before = snapshot(consumer)
        assert main([command]) == 1
        assert expected in capsys.readouterr().err
        assert not version_tools.exists()
        assert snapshot(consumer) == before


def test_lib_guidance_is_in_the_shared_git_inventory(
    consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    guide = consumer / "src/lib/AGENTS.md"
    guide.parent.mkdir()
    guide.write_text("[Missing](missing.md)\n")
    subprocess.run(["git", "add", "--", str(guide)], cwd=consumer, check=True)
    with (consumer / "pyproject.toml").open("a") as stream:
        stream.write('\n[tool.nox-python-standards.docs]\ninclude = ["**/AGENTS.md"]\n')
    assert docs_main(["--root", str(consumer)]) == 1
    assert "src/lib/AGENTS.md has broken link" in capsys.readouterr().err


def test_missing_shared_table_is_repairable(consumer: Path) -> None:
    document = tomlkit.parse((consumer / "pyproject.toml").read_text())
    del document["tool"]["ruff"]["format"]
    (consumer / "pyproject.toml").write_text(tomlkit.dumps(document))
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()


def test_conventions_drift_is_checked_and_repaired(consumer: Path) -> None:
    config = consumer / "pyproject.toml"
    crlf = config.read_bytes().replace(b"\n", b"\r\n")
    config.write_bytes(crlf)
    original = config.stat()
    (consumer / SNAPSHOT).write_text("changed guidance")
    with pytest.raises(StandardsError, match="conventions"):
        Configuration.read(consumer).check()
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()
    assert config.read_bytes() == crlf
    assert config.stat().st_ino == original.st_ino


def test_sync_does_not_approve_ruff_or_require_executables(consumer: Path) -> None:
    replace(
        consumer, 'authorized_version = "v0.15.14"', 'authorized_version = "v0.1.0"'
    )
    replace(consumer, "line-length = 88", "line-length = 90")
    Configuration.read(consumer).sync()
    assert 'authorized_version = "v0.1.0"' in (consumer / "pyproject.toml").read_text()


def test_subdirectory_invocation_uses_git_root(
    consumer: Path, monkeypatch: pytest.MonkeyPatch, version_tools: Path
) -> None:
    monkeypatch.chdir(consumer / "src")
    assert main(["check"]) == 0
    assert main(["--root", str(consumer), "check"]) == 0
    assert main(["--root", str(consumer / "src"), "check"]) == 1


def test_symlink_snapshot_fails_before_writes(consumer: Path, tmp_path: Path) -> None:
    target = tmp_path / "outside.md"
    target.write_text("untouched")
    (consumer / SNAPSHOT).unlink()
    (consumer / SNAPSHOT).symlink_to(target)
    replace(consumer, "line-length = 88", "line-length = 99")
    original = (consumer / "pyproject.toml").read_bytes()
    with pytest.raises(StandardsError, match="symlink"):
        Configuration.read(consumer).sync()
    assert (consumer / "pyproject.toml").read_bytes() == original
    assert target.read_text() == "untouched"


@pytest.mark.parametrize("failure", ["unreadable", "unwritable", "non-directory"])
def test_snapshot_preparation_failure_leaves_both_files_untouched(
    consumer: Path, failure: str, capsys: pytest.CaptureFixture[str]
) -> None:
    replace(consumer, "line-length = 88", "line-length = 99")
    guide = consumer / SNAPSHOT
    guide.write_text("old conventions")
    if failure == "non-directory":
        guide.unlink()
        guide.parent.rmdir()
        guide.parent.write_text("local file")
    before = snapshot(consumer)
    restricted = guide if failure == "unreadable" else guide.parent
    mode = restricted.stat().st_mode
    try:
        if failure != "non-directory":
            restricted.chmod(0o000 if failure == "unreadable" else 0o555)
            if os.access(restricted, os.R_OK if failure == "unreadable" else os.W_OK):
                pytest.skip("This account bypasses file permissions")
        assert main(["--root", str(consumer), "sync"]) == 1
        assert ".noxala" in capsys.readouterr().err
    finally:
        restricted.chmod(mode)
    assert snapshot(consumer) == before


def test_sync_skips_a_matching_snapshot_in_a_read_only_directory(
    consumer: Path,
) -> None:
    config = consumer / "pyproject.toml"
    config.chmod(0o640)
    guide = consumer / SNAPSHOT
    original = guide.stat()
    replace(consumer, "line-length = 88", "line-length = 99")
    mode = guide.parent.stat().st_mode
    try:
        guide.parent.chmod(0o555)
        assert main(["--root", str(consumer), "sync"]) == 0
    finally:
        guide.parent.chmod(mode)
    assert guide.stat().st_ino == original.st_ino
    assert config.stat().st_mode & 0o777 == 0o640
    Configuration.read(consumer).check()


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("name", [" project ", "project\n"])
def test_commands_preserve_git_worktree_name(
    consumer: Path,
    version_tools: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    explicit: bool,
) -> None:
    parent = tmp_path_factory.mktemp("worktrees")
    other = shutil.copytree(consumer, parent / name.rstrip())
    intended = shutil.copytree(consumer, parent / name)
    replace(other, "line-length = 88", "line-length = 95")
    replace(intended, "line-length = 88", "line-length = 99")
    with (intended / "pyproject.toml").open("a") as stream:
        stream.write('\n[tool.nox-python-standards.docs]\ninclude = ["README.md"]\n')
    (intended / "README.md").write_text("# Guide\n")
    before = snapshot(other)
    monkeypatch.chdir(parent if explicit else intended / "src")
    options = ["--root", str(intended)] if explicit else []
    assert main([*options, "sync"]) == 0
    assert snapshot(other) == before
    assert "line-length = 88" in (intended / "pyproject.toml").read_text()
    assert main([*options, "check"]) == 0
    assert docs_main(options) == 0
    assert snapshot(other) == before
