# test/test_config.py
from __future__ import annotations

from pathlib import Path
import stat
import subprocess

import pytest
import tomlkit

from nox_python_standards.cli import main
from nox_python_standards.config import SNAPSHOT, Configuration
from nox_python_standards.repository import StandardsError
from nox_python_standards.versions import release_pins

RUFF_VERSION = release_pins()["ruff"]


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
            f'required-version = "=={RUFF_VERSION}"',
            f'required-version = ">={RUFF_VERSION}"',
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


def _assert_blocked(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    diagnostic: str,
) -> None:
    before = snapshot(consumer)
    for command in ("check", "sync"):
        assert main([command]) == 1
        assert diagnostic in capsys.readouterr().err
        assert not version_tools.exists()
        assert snapshot(consumer) == before


@pytest.mark.parametrize(
    ("before", "after", "example"),
    [
        (
            '"test/**/*.py"',
            '"src/**/*.py"',
            'per-file-ignores = { "test/**/*.py" = ["SLF001"] }',
        ),
        (
            'root = "test"',
            'root = "src"',
            'executionEnvironments = [{ root = "test", reportPrivateUsage = "none" }]',
        ),
    ],
)
def test_private_access_diagnostics_show_supported_test_settings(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    before: str,
    after: str,
    example: str,
) -> None:
    replace(consumer, before, after)
    _assert_blocked(consumer, version_tools, capsys, example)


@pytest.mark.parametrize(
    ("directory", "filename", "tracked"),
    [
        ("app", "first.py", True),
        ("lib", "first.py", True),
        ("libs", "first.py", True),
        ("lib", "nested/types.pyi", False),
        ("libs", "nested/analysis.ipynb", False),
        ("app", "analysis.ipynb", True),
        ("app", ".py", False),
        ("app", ".pyi", False),
        ("app", ".ipynb", False),
    ],
)
def test_scoped_inputs_cannot_pick_up_an_ignored_ruff_config(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    directory: str,
    filename: str,
    tracked: bool,
) -> None:
    folder = consumer / "src" / directory
    source = folder / filename
    source.parent.mkdir(parents=True)
    source.touch()
    if tracked:
        subprocess.run(["git", "add", str(source)], cwd=consumer, check=True)
    (consumer / ".gitignore").write_text("ruff.toml\n")
    (folder / "ruff.toml").write_text(
        '[lint]\nselect = ["RUF015"]\nextend-safe-fixes = ["RUF015"]\n'
    )
    _assert_blocked(consumer, version_tools, capsys, f"src/{directory}/ruff.toml")


@pytest.mark.parametrize("alias", ["linked", "linked/app"])
def test_sources_require_real_paths_even_inside_the_worktree(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str], alias: str
) -> None:
    app = consumer / "src/app"
    app.mkdir()
    (app / "first.py").touch()
    config = app / "ruff.toml"
    config.touch()
    (consumer / "linked").symlink_to("src", target_is_directory=True)
    replace(consumer, 'sources = ["src"]', f'sources = ["{alias}"]')
    _assert_blocked(consumer, version_tools, capsys, repr(alias))

    replace(consumer, f'sources = ["{alias}"]', 'sources = ["src/app"]')
    _assert_blocked(consumer, version_tools, capsys, "src/app/ruff.toml")
    config.unlink()
    assert main(["sync"]) == 0
    assert main(["check"]) == 0


@pytest.mark.parametrize(
    ("declared", "recorded"),
    [("src/app", "src/App"), ("src/App/FIRST.py", "src/App/first.py")],
)
def test_case_alias_of_git_source_is_rejected_before_probes_or_repairs(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    declared: str,
    recorded: str,
) -> None:
    folder = consumer / "src/App"
    folder.mkdir()
    (folder / "first.py").touch()
    subprocess.run(["git", "config", "core.ignoreCase", "true"], check=True)
    subprocess.run(["git", "add", "src/App/first.py"], check=True)
    (consumer / ".gitignore").write_text("ruff.toml\n")
    (folder / "ruff.toml").touch()
    alias = consumer / declared
    if alias.exists():
        # A case-insensitive checkout accepts the alias without a rename.
        assert alias.samefile(consumer / recorded)
    else:
        # A case-only rename can leave the old spelling in the Git index.
        (consumer / recorded).rename(alias)
    assert subprocess.check_output(["git", "ls-files"]) == b"src/App/first.py\n"
    replace(consumer, 'sources = ["src"]', f'sources = ["{declared}"]')
    _assert_blocked(consumer, version_tools, capsys, f"{declared!r} differs from Git")
    replace(consumer, "line-length = 88", "line-length = 120")
    (consumer / SNAPSHOT).write_text("old")
    _assert_blocked(consumer, version_tools, capsys, repr(recorded))


def test_case_only_rename_below_source_cannot_hide_a_config(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run(["git", "config", "core.ignoreCase", "true"], check=True)
    folder = consumer / "src/App"
    folder.mkdir()
    (folder / "first.py").touch()
    subprocess.run(["git", "add", "src/App/first.py"], check=True)
    # Use two steps so the rename also changes the spelling on macOS.
    renamed = folder.rename(consumer / "src/tmp").rename(consumer / "src/app")
    (renamed / "ruff.toml").touch()
    (consumer / ".gitignore").write_text("ruff.toml\nsrc/OTHER/\n")
    other = consumer / "src/other"
    other.mkdir()
    (other / "ignored.py").touch()
    (other / "ruff.toml").touch()
    _assert_blocked(consumer, version_tools, capsys, "Conflicting nested Ruff")
    (renamed / "ruff.toml").unlink()
    assert main(["check"]) == 0


def test_distinct_case_sensitive_source_directories_stay_separate(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    upper = consumer / "src/App"
    lower = consumer / "src/app"
    upper.mkdir()
    if lower.exists():
        pytest.skip("Requires case-sensitive siblings")
    lower.mkdir()
    for directory in (upper, lower):
        (directory / "first.py").touch()
    subprocess.run(["git", "add", "src/App/first.py", "src/app/first.py"], check=True)
    (upper / "ruff.toml").touch()
    replace(consumer, 'sources = ["src"]', 'sources = ["src/app"]')
    Configuration.read(consumer).check()
    assert main(["sync"]) == 0
    replace(consumer, 'sources = ["src/app"]', 'sources = ["src/App"]')
    _assert_blocked(consumer, version_tools, capsys, "src/App/ruff.toml")


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize("filename", ["first", "first.custom"])
def test_explicit_files_use_ruff_discovery_regardless_of_extension(
    consumer: Path,
    version_tools: Path,
    capsys: pytest.CaptureFixture[str],
    tracked: bool,
    filename: str,
) -> None:
    folder = consumer / "src/app"
    folder.mkdir()
    script = folder / filename
    script.write_text("#!/usr/bin/env python3\n")
    if tracked:
        subprocess.run(["git", "add", str(script)], check=True)
    config = folder / "ruff.toml"
    config.touch()
    Configuration.read(consumer).check()
    replace(consumer, 'sources = ["src"]', f'sources = ["src", "src/app/{filename}"]')
    _assert_blocked(consumer, version_tools, capsys, "src/app/ruff.toml")
    config.unlink()
    assert main(["check"]) == 0


@pytest.mark.parametrize("source", ["", "   ", "../src", "/"])
def test_invalid_sources_do_not_expand_scope_or_permit_repairs(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str], source: str
) -> None:
    (consumer / "   ").mkdir()
    replace(consumer, 'sources = ["src"]', f'sources = ["{source}"]')
    (consumer / SNAPSHOT).write_text("old")
    _assert_blocked(consumer, version_tools, capsys, f"source path: {source!r}")


def test_explicit_repository_scope_includes_sources_outside_src(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = consumer / "other"
    other.mkdir()
    (other / "example.py").touch()
    (other / "ruff.toml").touch()
    Configuration.read(consumer).check()
    replace(consumer, 'sources = ["src"]', 'sources = ["."]')
    _assert_blocked(consumer, version_tools, capsys, "other/ruff.toml")


@pytest.mark.parametrize("key", ["lint.select", "lint.isort.known-first-party"])
def test_literal_dotted_keys_cannot_impersonate_shared_or_local_settings(
    consumer: Path, version_tools: Path, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    # The actual setting and the approved "test/**/*.py" glob are still present.
    replace(consumer, "[tool.ruff]", f'[tool.ruff]\n"{key}" = ["other"]')
    replace(consumer, "line-length = 88", "line-length = 120")
    (consumer / SNAPSHOT).write_text("old")
    _assert_blocked(consumer, version_tools, capsys, f'"{key}"')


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


def test_missing_shared_table_is_repairable(consumer: Path) -> None:
    document = tomlkit.parse((consumer / "pyproject.toml").read_text())
    del document["tool"]["ruff"]["format"]
    (consumer / "pyproject.toml").write_text(tomlkit.dumps(document))
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()


def test_conventions_drift_is_checked_and_repaired(consumer: Path) -> None:
    (consumer / SNAPSHOT).write_text("changed guidance")
    with pytest.raises(StandardsError, match="conventions"):
        Configuration.read(consumer).check()
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()


def test_sync_does_not_approve_ruff_or_require_executables(consumer: Path) -> None:
    replace(
        consumer,
        f'authorized_version = "v{RUFF_VERSION}"',
        'authorized_version = "v0.1.0"',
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


@pytest.mark.parametrize("snapshot_missing", [False, True])
def test_matching_crlf_config_skips_rendering(
    consumer: Path, monkeypatch: pytest.MonkeyPatch, snapshot_missing: bool
) -> None:
    project = consumer / "pyproject.toml"
    project.write_bytes(project.read_bytes().replace(b"\n", b"\r\n"))
    original = snapshot(consumer)
    inode = project.stat().st_ino
    if snapshot_missing:
        (consumer / SNAPSHOT).unlink()
        (consumer / SNAPSHOT.parent).rmdir()

    def unexpected_render(text: str) -> None:
        pytest.fail("A compliant TOML document must bypass rendering")

    monkeypatch.setattr(tomlkit, "parse", unexpected_render)
    assert main(["--root", str(consumer), "sync"]) == 0
    assert snapshot(consumer) == original
    assert project.stat().st_ino == inode


def test_repair_changes_only_drifted_values_and_preserves_modes(consumer: Path) -> None:
    project = consumer / "pyproject.toml"
    guide = consumer / SNAPSHOT
    (consumer / "uv.lock").write_bytes(b"# consumer-owned\r\nversion = 1\r\n")
    replace(
        consumer,
        f'authorized_version = "v{RUFF_VERSION}"',
        'authorized_version = "manual"',
    )
    replace(consumer, "line-length = 88", "line-length = 88  # team note")
    replace(consumer, 'select = ["A",', 'select = [\n    "A", # keep me\n')
    text = project.read_text() + (
        '\n[tool.nox-python-standards.docs]\ninclude = ["AGENTS.md"]\n'
        '[[tool.nox-python-standards.docs.navigation]]\npath = "AGENTS.md"\n'
        'targets = ["docs/guide.md#info"]\n'
        '\n[tool.unrelated]\npaths = { "app.py" = "src" } # local\nflag = true\n'
    )
    project.write_bytes(text.replace("\n", "\r\n").encode())
    project.chmod(0o640)
    guide.chmod(0o600)
    expected = snapshot(consumer)
    project.write_bytes(
        project.read_bytes()
        .replace(b"line-length = 88", b"line-length = 111")
        .replace(b'typeCheckingMode = "strict"', b'typeCheckingMode = "basic"')
    )
    guide.write_text("old conventions")
    before = (project.stat().st_ino, guide.stat().st_ino)
    Configuration.read(consumer).sync()
    assert snapshot(consumer) == expected
    assert stat.S_IMODE(project.stat().st_mode) == 0o640
    assert stat.S_IMODE(guide.stat().st_mode) == 0o600
    assert project.stat().st_ino != before[0]
    assert guide.stat().st_ino != before[1]
    installed = (project.stat().st_ino, guide.stat().st_ino)
    Configuration.read(consumer).sync()
    assert snapshot(consumer) == expected
    assert (project.stat().st_ino, guide.stat().st_ino) == installed


def test_missing_shared_keys_are_added_with_crlf(consumer: Path) -> None:
    project = consumer / "pyproject.toml"
    project.write_bytes(
        project.read_bytes().replace(b"fix = false\n", b"").replace(b"\n", b"\r\n")
    )
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()
    assert b"fix = false\r\n" in project.read_bytes()
    assert b"\n" not in project.read_bytes().replace(b"\r\n", b"")


@pytest.mark.parametrize(
    "imports",
    [
        '["import re  # noqa: F401"]',
        "['import re  # noqa: F401', 'import os  # keep']",
        '["""import re  # "quoted" reason"""]',
        "['''import re  # reason''']",
    ],
)
def test_quoted_hashes_allow_repair_and_preserve_trailing_comment(
    consumer: Path, imports: str
) -> None:
    setting = 'required-imports = ["from __future__ import annotations"]'
    replace(consumer, setting, setting + " # team note")
    expected = snapshot(consumer)
    replace(consumer, setting, f"required-imports = {imports}")
    subprocess.run(
        ["ruff", "check", "--show-settings", "src/example.py"],
        cwd=consumer,
        check=True,
        capture_output=True,
    )
    assert main(["--root", str(consumer), "sync"]) == 0
    Configuration.read(consumer).check()
    assert snapshot(consumer) == expected


@pytest.mark.parametrize("hash_mark", ["#", r"\u0023"])
def test_quoted_hash_cannot_hide_an_array_comment(
    consumer: Path, hash_mark: str
) -> None:
    replace(
        consumer,
        'required-imports = ["from __future__ import annotations"]',
        f'required-imports = ["import re  {hash_mark} noqa: F401", # team note\n]',
    )
    (consumer / SNAPSHOT).write_text("old")
    original = snapshot(consumer)
    with pytest.raises(StandardsError, match=r"required-imports.*array comments"):
        Configuration.read(consumer).sync()
    assert snapshot(consumer) == original


def test_commented_drifted_array_refuses_loss_before_either_write(
    consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    replace(consumer, 'select = ["A",', 'select = [\n "F", # required explanation\n')
    (consumer / SNAPSHOT).write_text("old")
    original = snapshot(consumer)
    assert main(["--root", str(consumer), "sync"]) == 1
    message = capsys.readouterr().err
    assert "tool.ruff.lint.select" in message
    assert "Move comments above" in message
    assert snapshot(consumer) == original


@pytest.mark.parametrize(
    "layout",
    [
        '[tool.ruff.lint]\nselect = ["E"] # keep\n'
        '[tool.ruff]\ntarget-version = "py314"\nline-length = 111\n',
        '[tool.ruff]\nformat = { quote-style = "single", indent-style = "space", '
        'line-ending = "lf", skip-magic-trailing-comma = false, '
        "docstring-code-format = true } # keep\n",
    ],
)
def test_repair_native_child_first_and_inline_tables(
    consumer: Path, layout: str
) -> None:
    project = consumer / "pyproject.toml"
    project.write_text(project.read_text().split("[tool.ruff]")[0] + layout)
    ruff = ["ruff", "check", "--show-settings", "src/example.py"]
    subprocess.run(ruff, cwd=consumer, check=True, capture_output=True)
    Configuration.read(consumer).sync()
    Configuration.read(consumer).check()
    assert "# keep" in project.read_text()
    subprocess.run(ruff, cwd=consumer, check=True, capture_output=True)


def test_extending_inline_table_explains_how_to_expand_it(
    consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = consumer / "pyproject.toml"
    project.write_text(
        project.read_text().split("[tool.ruff]")[0]
        + '[tool]\nruff = { line-length = 99, target-version = "py314" }\n'
    )
    subprocess.run(
        ["ruff", "check", "--show-settings", "src/example.py"],
        cwd=consumer,
        check=True,
        capture_output=True,
    )
    (consumer / SNAPSHOT).write_text("drift")
    original = snapshot(consumer)
    assert main(["--root", str(consumer), "sync"]) == 1
    error = capsys.readouterr().err
    assert "inline table tool.ruff" in error
    assert "Expand it into [tool.ruff]" in error
    assert snapshot(consumer) == original


def test_unsafe_dotted_key_repair_explains_how_to_retry(
    consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = consumer / "pyproject.toml"
    project.write_text(
        project.read_text().split("[tool.ruff]")[0]
        + '[tool.ruff]\nlint.select = ["E"] # keep\n'
    )
    ruff = ["ruff", "check", "--show-settings", "src/example.py"]
    subprocess.run(ruff, cwd=consumer, check=True, capture_output=True)
    (consumer / SNAPSHOT).write_text("drift")
    original = snapshot(consumer)
    assert main(["--root", str(consumer), "sync"]) == 1
    error = capsys.readouterr().err
    assert "lint.select" in error
    assert "select under [tool.ruff.lint]" in error
    assert snapshot(consumer) == original

    replace(consumer, "lint.select =", "[tool.ruff.lint]\nselect =")
    assert main(["--root", str(consumer), "sync"]) == 0
    Configuration.read(consumer).check()
    assert "# keep" in project.read_text()
    subprocess.run(ruff, cwd=consumer, check=True, capture_output=True)


def test_stale_configuration_cannot_overwrite_new_local_settings(
    consumer: Path,
) -> None:
    replace(consumer, "line-length = 88", "line-length = 100")
    configuration = Configuration.read(consumer)
    replace(consumer, 'target-version = "py314"', 'target-version = "py313"')
    original = snapshot(consumer)
    with pytest.raises(StandardsError, match="changed during sync"):
        configuration.sync()
    assert snapshot(consumer) == original


def test_mixed_endings_block_only_toml_repairs(consumer: Path) -> None:
    project = consumer / "pyproject.toml"
    project.write_bytes(project.read_bytes() + b"# local note\r\n")
    (consumer / SNAPSHOT).write_text("old")
    Configuration.read(consumer).sync()
    assert project.read_bytes().endswith(b"# local note\r\n")
    project.write_bytes(
        project.read_bytes().replace(b"line-length = 88", b"line-length = 99")
    )
    (consumer / SNAPSHOT).write_text("old")
    original = snapshot(consumer)
    with pytest.raises(StandardsError, match="mixed line endings"):
        Configuration.read(consumer).sync()
    assert snapshot(consumer) == original


def test_rejects_a_renderer_that_changes_a_local_value_type(
    consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replace(consumer, "line-length = 88", "line-length = 99")
    with (consumer / "pyproject.toml").open("a") as stream:
        stream.write("\n[tool.local]\nenabled = true\n")
    (consumer / SNAPSHOT).write_text("old")
    original = snapshot(consumer)
    render = tomlkit.TOMLDocument.as_string

    def lossy_render(document: tomlkit.TOMLDocument) -> str:
        text = render(document)
        if "line-length = 88" in text:
            return text.replace("enabled = true", "enabled = 1")
        return text

    monkeypatch.setattr(tomlkit.TOMLDocument, "as_string", lossy_render)
    with pytest.raises(StandardsError, match="cannot safely repair"):
        Configuration.read(consumer).sync()
    assert snapshot(consumer) == original
