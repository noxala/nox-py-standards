# test/test_versions.py
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from test_config import RUFF_VERSION, replace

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

_ROOT = Path(__file__).resolve().parents[1]
_COVERAGE = str(_ROOT / "docs/examples/check_coverage.py")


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
            consumer,
            f'authorized_version = "v{RUFF_VERSION}"',
            'authorized_version = "v0.1.0"',
        )
    elif change == "dependency":
        replace(consumer, f'"ruff=={RUFF_VERSION}"', f'"ruff>={RUFF_VERSION}"')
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
    executable.write_text(
        f"#!{sys.executable}\nimport sys\nsys.stderr.write('broken executable')\n"
        "raise SystemExit(7)\n"
    )
    executable.chmod(0o755)
    assert main(["--root", str(consumer), "check"]) == 1
    error = capsys.readouterr().err
    assert f"{executable} --version failed with exit status 7" in error
    assert "broken executable" in error
    assert "locked development dependencies" in error


def test_sync_preserves_pins_and_approval_without_tool_probes(
    consumer: Path, version_tools: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replace(consumer, f'"ruff=={RUFF_VERSION}"', '"ruff==0.1.0"')
    replace(
        consumer,
        f'authorized_version = "v{RUFF_VERSION}"',
        'authorized_version = "v0.1.0"',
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
        ["ruff>=1.2.3"],
        ["ruff==1.2.3", "ruff==1.2.3"],
        ["ruff @ https://example.test/tool.whl"],
        ["ruff[extra]==1.2.3"],
        ["ruff==1.2.3; python_version > '3'"],
    ],
)
def test_invalid_consumer_pins_are_rejected(dependencies: list[object]) -> None:
    with pytest.raises(StandardsError):
        consumer_pin(dependencies, "ruff")


def test_included_groups_cannot_hide_tool_duplicates() -> None:
    groups: dict[str, object] = {
        "dev": ["ruff==1.2.3", {"include-group": "other"}],
        "other": ["ruff==1.2.3"],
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
    monkeypatch.setenv("NODE_OPTIONS", "--require=./preload.cjs")
    monkeypatch.setenv("NODE_V8_COVERAGE", "coverage")
    monkeypatch.setenv("PATH", "bin" + os.pathsep + os.environ["PATH"])
    before = os.environ.copy()
    assert main(["check"]) == 0
    assert os.environ == before


@pytest.mark.parametrize("copied", [False, True], ids=["uv", "venv-copies"])
@pytest.mark.parametrize(
    ("selected", "other"),
    [("python3.14t", "python3.14"), ("python3.14", "python3.14t")],
)
def test_pyright_requires_the_selected_interpreters_bundle(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    copied: bool,
    selected: str,
    other: str,
) -> None:
    # Exercise both layouts even on CI hosts with only one Python build.
    source = consumer / "base interpreter" / selected
    source.parent.mkdir()
    source.touch()
    python = consumer / "bin/python"
    if copied:
        python.touch()
        settings = f"version = 3.14.10\nexecutable = {source}\n"
    else:
        python.symlink_to(source)
        settings = "version_info = 3.14.10\n"
    (consumer / "pyvenv.cfg").write_text(settings)

    entry = Path("site-packages/pyright/dist/index.js")
    leftover = consumer / "lib" / other
    (leftover / entry).parent.mkdir(parents=True)
    (leftover / entry).touch()
    active = consumer / "lib" / selected
    assert main(["check"]) == 1
    assert f"missing bundled Pyright at {active / entry}" in capsys.readouterr().err
    assert version_tools.read_text().splitlines() == ["ruff --version"]

    leftover.rename(active)
    assert main(["check"]) == 0
    assert version_tools.read_text().splitlines()[-1] == "pyright --version"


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


def native(root: Path, tool: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [tool, *arguments],
        cwd=root,
        env=tool_environment(),
        text=True,
        capture_output=True,
        check=False,
    )


def test_native_ruff_reads_checked_local_configuration(consumer: Path) -> None:
    lint = native(consumer, "ruff", "check", "--show-settings", "src/example.py")
    assert lint.returncode == 0, lint.stderr
    assert str(consumer / "pyproject.toml") in lint.stdout
    assert "line_length = 88" in lint.stdout


@pytest.fixture
def coverage_consumer(consumer: Path) -> Path:
    (consumer / "test").mkdir()
    (consumer / "test/test_example.py").write_text(
        "from __future__ import annotations\n\nVALUE = 1\n"
    )
    replace(consumer, 'sources = ["src"]', 'sources = ["src", "test"]')
    replace(consumer, 'include = ["src"]', 'include = ["src", "test"]')
    return consumer


@pytest.mark.parametrize(
    ("included", "excluded", "diagnostic"),
    [
        (["src", "test"], [], None),
        (["srrc"], [], "Pyright skipped src/example.py"),
        (["test"], [], "Pyright skipped src/example.py"),
        (["src"], [], "Pyright skipped test/test_example.py"),
        (["src", "test"], ["src"], "Ruff skipped src/example.py"),
        (["src", "test"], ["test"], "Ruff skipped test/test_example.py"),
        (["src", "test"], ["src", "test"], "Ruff skipped src/example.py"),
    ],
)
def test_consumer_ci_checks_native_source_and_test_coverage(
    coverage_consumer: Path,
    included: list[str],
    excluded: list[str],
    diagnostic: str | None,
) -> None:
    consumer = coverage_consumer
    (consumer / "test/test_example.py").write_text(
        "from example import VALUE\nassert VALUE == 1\n"
    )
    replace(consumer, 'include = ["src", "test"]', f"include = {json.dumps(included)}")
    replace(consumer, "extend-exclude = []", f"extend-exclude = {json.dumps(excluded)}")
    result = native(consumer, sys.executable, _COVERAGE)
    if diagnostic is None:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 1
        assert diagnostic in result.stderr


def test_consumer_ci_ignores_parent_pyright_config(
    coverage_consumer: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = tmp_path_factory.mktemp("parent")
    project = shutil.copytree(coverage_consumer, parent / "checkout").resolve()
    (project / "src/example.py").write_text('value: int = "broken"\n')
    (parent / "pyrightconfig.json").write_text('{"include":["checkout/test"]}')
    # Both the real checkout and the temporary probe inherit this parent.
    monkeypatch.setenv("TMPDIR", str(parent))
    probe = native(project, sys.executable, _COVERAGE)
    assert probe.returncode == 0, probe.stderr

    # Run the final Pyright command as documented, using the installed tools.
    guide = (
        (_ROOT / "README.md").read_text().split("### Verify consumer coverage in CI")[1]
    )
    recipe = guide.split("```sh\n", 1)[1].split("```", 1)[0]
    prefix = "uv run --locked pyright"
    command = next(line for line in recipe.splitlines() if line.startswith(prefix))
    arguments = command.removeprefix(prefix).split()
    result = native(project, "pyright", *arguments, "--outputjson")
    assert result.returncode == 1, result.stderr
    errors = json.loads(result.stdout)["generalDiagnostics"]
    assert any(
        item["rule"] == "reportAssignmentType"
        and Path(item["file"]) == project / "src/example.py"
        for item in errors
    )


@pytest.mark.parametrize(
    "marker",
    ["src/pyvenv.cfg", "src/bin/activate", "src/Scripts/activate", "test/conda-meta"],
)
def test_consumer_ci_detects_pyright_environment_exclusions(
    coverage_consumer: Path, marker: str
) -> None:
    path = coverage_consumer / marker
    if path.name == "conda-meta":
        path.mkdir()
    else:
        path.parent.mkdir(exist_ok=True)
        path.write_text("marker\n")
    sample = "test/test_example.py" if marker.startswith("test/") else "src/example.py"
    result = native(coverage_consumer, sys.executable, _COVERAGE)
    assert result.returncode == 1
    assert f"Pyright skipped {sample}" in result.stderr


def test_consumer_ci_respects_explicit_file_inside_marked_directory(
    coverage_consumer: Path,
) -> None:
    (coverage_consumer / "src/pyvenv.cfg").touch()
    replace(
        coverage_consumer,
        'include = ["src", "test"]',
        'include = ["src/example.py", "test"]',
    )
    # Pyright still checks a named file even if it would skip the directory.
    result = native(coverage_consumer, sys.executable, _COVERAGE)
    assert result.returncode == 0, result.stderr


def test_consumer_ci_rejects_test_alias_for_excluded_source(
    coverage_consumer: Path,
) -> None:
    consumer = coverage_consumer
    (consumer / "src/example.py").write_text(
        "from __future__ import annotations\n\n\nclass Example:\n    _value = 1\n\n\n"
        "value = Example._value\n"
    )
    (consumer / "test/alias.py").symlink_to("../src/example.py")
    args = ("check", "--config", "pyproject.toml", "--force-exclude", "src", "test")
    assert "SLF001" in native(consumer, "ruff", *args).stdout
    replace(consumer, "extend-exclude = []", 'extend-exclude = ["src"]')
    assert native(consumer, "ruff", *args).returncode == 0
    result = native(consumer, sys.executable, _COVERAGE)
    assert result.returncode == 1
    assert "Ruff skipped src/example.py" in result.stderr


def test_consumer_ci_keeps_relative_node_on_path(coverage_consumer: Path) -> None:
    tools = coverage_consumer / "tools"
    tools.mkdir()
    node_bin = coverage_consumer / "node-bin"
    node_bin.mkdir()
    for name in ("ruff", "pyright", "node"):
        installed = shutil.which(name)
        assert installed is not None
        directory = node_bin if name == "node" else tools
        (directory / name).symlink_to(installed)
    # Intercept python -m nodeenv if Pyright loses track of the relative entry.
    (tools / "nodeenv.py").write_text(
        "from pathlib import Path\nPath(__file__).with_name('attempted').touch()\n"
        "raise SystemExit(67)\n"
    )
    env = tool_environment() | {
        "PATH": os.pathsep.join((str(tools), node_bin.name)),
        "PYTHONPATH": str(tools),
        "PYRIGHT_PYTHON_ENV_DIR": str(tools / "empty"),
    }
    result = subprocess.run(
        [sys.executable, _COVERAGE],
        cwd=coverage_consumer,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert not (tools / "attempted").exists()
    assert result.returncode == 0, result.stderr


def _type_errors(root: Path) -> set[tuple[Path, str]]:
    typed = native(root, "pyright", "--outputjson")
    assert typed.returncode == 1, typed.stderr
    report = json.loads(typed.stdout)
    assert report["summary"]["filesAnalyzed"] == 3
    assert all(item["severity"] == "error" for item in report["generalDiagnostics"])
    return {
        (Path(item["file"]).resolve(), item["rule"])
        for item in report["generalDiagnostics"]
    }


def test_synced_pyright_is_strict_with_private_access_only_in_tests(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", "--quiet", tmp_path], check=True)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.nox-python-standards]\nsources = ["src", "test"]\n'
        'dependency-group = "dev"\n'
        '[tool.pyright]\ninclude = ["src", "test"]\nextraPaths = ["src"]\n'
        'executionEnvironments = [{ root = "test", reportPrivateUsage = "none" }]\n'
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "test").mkdir()
    (tmp_path / "src/service.py").write_text(
        "class Service:\n    def _amount(self) -> int:\n        return 1\n"
    )
    production = tmp_path.resolve() / "src/use.py"
    test = tmp_path.resolve() / "test/test_use.py"
    for path in (production, test):
        path.write_text(
            "import math\nfrom service import Service\n\n"
            "amount: str = Service()._amount()\n"
        )
    subprocess.run(["nox-py-standards", "sync"], cwd=tmp_path, check=True)

    # Assignment errors prove both paths were analyzed even in basic mode.
    common = {(path, "reportAssignmentType") for path in (production, test)}
    assert _type_errors(tmp_path) == common | {
        (production, "reportUnusedImport"),
        (test, "reportUnusedImport"),
        (production, "reportPrivateUsage"),
    }
    replace(tmp_path, 'typeCheckingMode = "strict"', 'typeCheckingMode = "basic"')
    assert _type_errors(tmp_path) == common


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
    config = ("--config", "pyproject.toml", "--force-exclude")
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
    replace(
        consumer,
        f'required-version = "=={RUFF_VERSION}"',
        'required-version = "==0.1.0"',
    )
    source = consumer / "src/example.py"
    original = b"x=undefined_name\n"
    source.write_bytes(original)
    for arguments in (("format", "src"), ("check", "--fix", "src")):
        result = native(consumer, "ruff", *arguments)
        assert result.returncode != 0
        assert "Required version" in result.stderr
        assert source.read_bytes() == original
