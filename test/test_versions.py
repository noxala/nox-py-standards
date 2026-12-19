# test/test_versions.py
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from test_config import replace

from nox_python_standards import versions
from nox_python_standards.cli import main
from nox_python_standards.config import Configuration, policy
from nox_python_standards.repository import StandardsError
from nox_python_standards.versions import (
    consumer_pin,
    group_values,
    release_pins,
    tool_environment,
)


def test_check_only_probes_versions_and_never_repairs_source(
    consumer: Path, version_tools: Path
) -> None:
    source = consumer / "src/example.py"
    original = b"x=undefined_name\n"
    source.write_bytes(original)
    config = (consumer / "pyproject.toml").read_bytes()
    assert main(["check"]) == 0
    assert version_tools.read_text().splitlines() == [
        "ruff --version",
        "pyright --version",
    ]
    assert source.read_bytes() == original
    assert (consumer / "pyproject.toml").read_bytes() == config


@pytest.mark.parametrize(
    "change", ["approval", "dependency", "ruff", "pyright", "config"]
)
def test_check_rejects_drift_and_wrong_versions(
    consumer: Path,
    version_tools: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    if change == "approval":
        replace(
            consumer, 'authorized_version = "v0.15.14"', 'authorized_version = "v0.1.0"'
        )
    elif change == "dependency":
        replace(consumer, '"ruff==0.15.14"', '"ruff>=0.15.14"')
    elif change == "config":
        replace(consumer, "line-length = 88", "line-length = 99")
    else:
        monkeypatch.setenv(f"FAKE_{change.upper()}_VERSION", "1.2.3")
    before = (consumer / "pyproject.toml").read_bytes()
    assert main(["check"]) == 1
    assert (consumer / "pyproject.toml").read_bytes() == before
    if change in {"approval", "dependency", "config"}:
        assert not version_tools.exists()


def test_missing_or_broken_tool_is_reported(
    consumer: Path,
    version_tools: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    git = shutil.which("git")
    assert git is not None
    (consumer / "bin/git").symlink_to(git)
    monkeypatch.setenv("PATH", str(consumer / "bin"))
    (consumer / "bin/ruff").unlink()
    assert main(["--root", str(consumer), "check"]) == 1
    assert "Could not find 'ruff'" in capsys.readouterr().err
    executable = consumer / "bin/ruff"
    executable.write_text(f"#!{sys.executable}\nraise SystemExit(7)\n")
    executable.chmod(0o755)
    assert main(["--root", str(consumer), "check"]) == 1
    assert "ruff --version failed" in capsys.readouterr().err


def test_sync_preserves_pins_and_approval_without_tool_probes(
    consumer: Path, version_tools: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replace(consumer, '"ruff==0.15.14"', '"ruff==0.1.0"')
    replace(
        consumer, 'authorized_version = "v0.15.14"', 'authorized_version = "v0.1.0"'
    )
    replace(consumer, "line-length = 88", "line-length = 99")
    # Keep Git available for repository discovery, but remove both tool executables.
    for name in ("ruff", "pyright"):
        (consumer / "bin" / name).unlink()
    assert main(["sync"]) == 0
    text = (consumer / "pyproject.toml").read_text()
    assert '"ruff==0.1.0"' in text
    assert 'authorized_version = "v0.1.0"' in text
    Configuration.read(consumer).check()
    assert not version_tools.exists()
    assert main(["check"]) == 1


@pytest.mark.parametrize(
    "dependencies",
    [
        [],
        ["ruff>=0.15.14"],
        ["ruff==0.15.14", "ruff==0.15.14"],
        ["ruff @ https://example.test/tool.whl"],
        ["ruff[extra]==0.15.14"],
        ["ruff==0.15.14; python_version > '3'"],
    ],
)
def test_invalid_consumer_pins_are_rejected(dependencies: list[object]) -> None:
    with pytest.raises(StandardsError):
        consumer_pin(dependencies, "ruff")


def test_included_groups_cannot_hide_tool_duplicates() -> None:
    groups: dict[str, object] = {
        "dev": ["ruff==0.15.14", {"include-group": "other"}],
        "other": ["ruff==0.15.14"],
    }
    with pytest.raises(StandardsError, match="exactly one"):
        consumer_pin(group_values(groups, "dev"), "ruff")
    with pytest.raises(StandardsError, match="Cyclic"):
        group_values({"dev": [{"include-group": "dev"}]}, "dev")


def test_probe_overrides_are_confined_to_child(
    consumer: Path, version_tools: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYRIGHT_PYTHON_FORCE_VERSION", "latest")
    monkeypatch.setenv("PYRIGHT_PYTHON_PYLANCE_VERSION", "latest")
    monkeypatch.setenv("PATH", "bin" + os.pathsep + os.environ["PATH"])
    before = os.environ.copy()
    assert main(["check"]) == 0
    assert os.environ == before


@pytest.mark.parametrize("name", ["ruff", "pyright"])
def test_stalled_probe_reports_executable_and_recovery(
    consumer: Path,
    version_tools: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    executable = consumer / "bin" / name
    executable.write_text("#!/bin/sh\nsleep 60\n")
    monkeypatch.setattr(versions, "_PROBE_TIMEOUT", 1)
    assert main(["check"]) == 1
    message = capsys.readouterr().err
    assert f"{executable} --version timed out" in message
    assert "locked development dependencies" in message
    assert "Traceback" not in message
    if name == "ruff":
        assert not version_tools.exists()


def test_missing_node_stops_real_pyright_before_nodeenv(
    consumer: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    binaries = consumer / "bin"
    binaries.mkdir()
    for name in ("git", "ruff", "pyright"):
        executable = shutil.which(name)
        assert executable is not None
        (binaries / name).symlink_to(executable)
    cache = consumer / "empty-cache"
    cache.mkdir()
    bootstrap = consumer / "bootstrap"
    bootstrap.mkdir()
    launched = consumer / "pyright-launched"
    installer = consumer / "installer-attempt"
    # Observe the real launcher, but stop nodeenv before any installer can run.
    (bootstrap / "sitecustomize.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        f"Path({str(launched)!r}).write_text('Pyright launched')\n"
        "def audit(event, arguments):\n"
        "    if event == 'subprocess.Popen':\n"
        f"        Path({str(installer)!r}).write_text(repr(arguments[1]))\n"
        "        raise RuntimeError('Installer subprocess blocked by test')\n"
        "sys.addaudithook(audit)\n"
    )
    monkeypatch.setenv("PATH", str(binaries))
    monkeypatch.setenv("PYTHONPATH", str(bootstrap))
    monkeypatch.setenv("PYRIGHT_PYTHON_CACHE_DIR", str(cache))
    monkeypatch.setenv("PYRIGHT_PYTHON_ENV_DIR", str(cache / "nodeenv"))
    assert shutil.which("node") is None
    assert main(["--root", str(consumer), "check"]) == 1
    assert not installer.exists(), installer.read_text()
    assert not launched.exists()
    assert list(cache.iterdir()) == []
    assert "Node.js must be installed on PATH" in capsys.readouterr().err


def test_ruff_runtime_requirement_matches_version_policy() -> None:
    assert policy()["ruff.required-version"] == f"=={release_pins()['ruff']}"


@pytest.mark.parametrize(
    "arguments",
    [
        ["config", "check"],
        ["config", "sync"],
        ["ruff", "fix"],
        ["headers", "fix"],
        ["hooks", "check"],
        ["versions"],
        ["fix"],
        ["typecheck"],
    ],
)
def test_removed_commands_are_rejected(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(arguments)
    assert error.value.code == 2


def test_module_entry_uses_consumer_root(consumer: Path, version_tools: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "nox_python_standards", "check"],
        cwd=consumer / "src",
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_subdirectory_version_probe_preserves_relative_path_lookup(
    consumer: Path, version_tools: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(consumer / "src")
    monkeypatch.setenv("PATH", "../bin" + os.pathsep + os.environ["PATH"])
    assert main(["check"]) == 0


def native(root: Path, tool: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [tool, *arguments],
        cwd=root,
        env=tool_environment(),
        text=True,
        capture_output=True,
        check=False,
    )


def test_native_tools_read_checked_local_configuration(consumer: Path) -> None:
    lint = native(consumer, "ruff", "check", "--show-settings", "src/example.py")
    assert lint.returncode == 0, lint.stderr
    assert str(consumer / "pyproject.toml") in lint.stdout
    assert "line_length = 88" in lint.stdout
    (consumer / "src/example.py").write_text("x: int = 'bad'\n")
    typed = native(consumer, "pyright", "--outputjson")
    assert typed.returncode == 1, typed.stderr
    assert '"filesAnalyzed": 1' in typed.stdout
    assert '"rule": "reportAssignmentType"' in typed.stdout


def test_synced_consumer_enforces_module_imports_with_root_recipe(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.nox-python-standards]\nsources = ["src", "test"]\n'
        'dependency-group = "dev"\n'
        '[tool.ruff]\ntarget-version = "py314"\nextend-exclude = ["vendor"]\n'
    )
    (tmp_path / "src/vendor").mkdir(parents=True)
    (tmp_path / "test").mkdir()
    vendor = tmp_path / "src/vendor/skip.py"
    vendor.write_bytes(b"skip=undefined_name\n")
    source = tmp_path / "src/example.py"
    source.write_text(
        "def root(x: int) -> int:\n    import math\n    return math.isqrt(x)\n"
    )
    test = tmp_path / "test/test_example.py"
    test.write_text("VALUE='example'\n")
    # Adopt from scratch so weakening both the policy and this repo still fails.
    subprocess.run(["nox-py-standards", "sync"], cwd=tmp_path, check=True)
    config = ("--config", "pyproject.toml")
    paths = ("src", "test")
    settings = native(
        tmp_path, "ruff", "check", *config, "--show-settings", str(source)
    )
    assert settings.returncode == 0, settings.stderr
    assert "linter.unresolved_target_version = 3.14" in settings.stdout
    assert "formatter.unresolved_target_version = 3.14" in settings.stdout

    formatted = native(tmp_path, "ruff", "format", *config, *paths)
    assert formatted.returncode == 0, formatted.stderr
    assert test.read_text() == 'VALUE = "example"\n'
    fixed = native(tmp_path, "ruff", "check", *config, "--fix", *paths)
    assert fixed.returncode == 1, fixed.stdout + fixed.stderr
    assert "PLC0415" in fixed.stdout
    assert "src/example.py" in fixed.stdout
    assert test.read_text().startswith("from __future__ import annotations\n")
    assert vendor.read_bytes() == b"skip=undefined_name\n"


@pytest.mark.parametrize(
    "target", ["src/app", "src/lib", "src/libs", "linked/app", "src/app/first"]
)
def test_root_config_prevents_nested_unsafe_fix(consumer: Path, target: str) -> None:
    (consumer / "linked").symlink_to("src", target_is_directory=True)
    path = consumer / target
    source = path if path.name == "first" else path / "first.py"
    source.parent.mkdir()
    (source.parent / "ruff.toml").write_text(
        '[lint]\nselect = ["RUF015"]\nextend-safe-fixes = ["RUF015"]\n'
    )
    original = (
        b"#!/usr/bin/env python3\nfrom __future__ import annotations\n\n\n"
        b"def first(xs: list[int]) -> int:\n    return list(xs)[0]\n"
    )
    source.write_bytes(original)
    discovered = native(consumer, "ruff", "check", "--fix", target)
    assert discovered.returncode == 0, discovered.stderr
    assert b"return next(iter(xs))" in source.read_bytes()

    source.write_bytes(original)
    explicit = native(
        consumer, "ruff", "check", "--config", "pyproject.toml", "--fix", target
    )
    assert explicit.returncode == 1, explicit.stdout + explicit.stderr
    assert "RUF015" in explicit.stdout
    assert source.read_bytes() == original


def test_native_ruff_discovers_notebook_only_directory(consumer: Path) -> None:
    notebook = consumer / "src/lib/analysis.ipynb"
    notebook.parent.mkdir()
    notebook.touch()
    listing = native(consumer, "ruff", "check", "--show-files", "src")
    assert listing.returncode == 0, listing.stderr
    assert str(notebook) in listing.stdout.splitlines()


def test_native_fix_approves_pt007_only_and_remains_idempotent(consumer: Path) -> None:
    source = consumer / "src/test_values.py"
    source.write_text(
        "from __future__ import annotations\nimport pytest\n\n"
        '@pytest.mark.parametrize("value", (1, 2))\n'
        "def test_value(value: int) -> None:\n    assert value > 0\n"
    )
    assert native(consumer, "ruff", "check", "--fix", "src").returncode == 0
    repaired = source.read_bytes()
    assert b'parametrize("value", [1, 2])' in repaired
    assert native(consumer, "ruff", "check", "--fix", "src").returncode == 0
    assert source.read_bytes() == repaired
    # RUF015's next(iter(...)) conversion changes empty-input behavior: keep it unsafe.
    source.write_text(
        "from __future__ import annotations\n\n\n"
        "def first(xs: list[int]) -> int:\n    return list(xs)[0]\n"
    )
    original = source.read_bytes()
    unsafe = native(consumer, "ruff", "check", "--fix", "src")
    assert unsafe.returncode == 1
    assert "RUF015" in unsafe.stdout
    assert source.read_bytes() == original
    source.write_text("from __future__ import annotations\n\nx = missing_name\n")
    assert native(consumer, "ruff", "check", "--fix", "src").returncode == 1


def test_native_ruff_version_requirement_blocks_edits(consumer: Path) -> None:
    replace(consumer, 'required-version = "==0.15.14"', 'required-version = "==0.1.0"')
    source = consumer / "src/example.py"
    original = b"x=undefined_name\n"
    source.write_bytes(original)
    for arguments in (("format", "src"), ("check", "--fix", "src")):
        result = native(consumer, "ruff", *arguments)
        assert result.returncode != 0
        assert "Required version" in result.stderr
        assert source.read_bytes() == original
