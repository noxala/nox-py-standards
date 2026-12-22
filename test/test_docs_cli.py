# test/test_docs_cli.py
from __future__ import annotations

from pathlib import Path
import subprocess
import tomllib

import pytest

from nox_python_standards.docs_cli import main

_NOX_TACH_POLICY = """\
[tool.nox-python-standards.docs]
include = ["AGENTS.md", "README.md", "docs/**/*.md", ".noxala/*.md"]
required = ["AGENTS.md"]

[[tool.nox-python-standards.docs.budgets]]
include = ["AGENTS.md"]
max-words = 450
"""


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }


def _configure_document_routes(root: Path, target: str, route: str) -> None:
    _write(root, "AGENTS.md", f"# Guide\n{route}\n")
    _write(
        root,
        "README.md",
        "# Package\n\n"
        "## Catalog\n\nDocument | Status\n--- | ---\n"
        f"{route} | Current\n\n"
        "## Tasks\n\nTask | Read\n--- | ---\n"
        f"Setup | {route}\n",
    )
    with (root / "pyproject.toml").open("a") as stream:
        stream.write(
            f'''
[[tool.nox-python-standards.docs.navigation]]
path = "AGENTS.md"
targets = ["{target}"]

[[tool.nox-python-standards.docs.catalogs]]
path = "README.md"
include = ["docs/GUIDE.md"]

[[tool.nox-python-standards.docs.catalogs.tables]]
section = "Catalog"
columns = ["Document", "Status"]
document-column = "Document"

[[tool.nox-python-standards.docs.routers]]
path = "README.md"
section = "Tasks"
columns = ["Task", "Read"]
link-columns = ["Read"]
'''
        )


@pytest.fixture
def docs_consumer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "pyproject.toml", _NOX_TACH_POLICY)
    _write(tmp_path, "AGENTS.md", "# Guide\n[Details](docs/GUIDE.md#details-1)\n")
    _write(tmp_path, "README.md", "# Package\n[Guide](AGENTS.md)\n")
    _write(tmp_path, "docs/GUIDE.md", "# Guide\n## Details\n## Details\n")
    _write(tmp_path, ".noxala/PYTHON_CONVENTIONS.md", "# Conventions\n")
    return tmp_path


def test_nox_tach_policy_runs_without_consumer_tools_or_imports(
    docs_consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(docs_consumer, "src/__init__.py", 'raise RuntimeError("do not import me")\n')
    # Keep Git accessible while making Ruff/Pyright unexecutable if invoked.
    directory = docs_consumer / "bin"
    directory.mkdir()
    for name in ("ruff", "pyright"):
        target = directory / name
        target.write_text("#!/bin/sh\nexit 99\n")
        target.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory) + ":/usr/bin:/bin:/usr/local/bin")
    before = _snapshot(docs_consumer)
    monkeypatch.chdir(docs_consumer / "docs")
    assert main([]) == 0
    assert main(["--root", str(docs_consumer)]) == 0
    assert _snapshot(docs_consumer) == before


def test_nox_tach_word_budget_boundary(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(docs_consumer, "AGENTS.md", "word " * 450)
    assert main([]) == 0
    _write(docs_consumer, "AGENTS.md", "word " * 451)
    before = _snapshot(docs_consumer)
    assert main([]) == 1
    assert "AGENTS.md is 451 words; limit is 450" in capsys.readouterr().err
    assert _snapshot(docs_consumer) == before


@pytest.mark.parametrize("path", ["docs/GUIDE.md", ".noxala/PYTHON_CONVENTIONS.md"])
def test_all_nox_tach_document_scopes_are_checked(
    docs_consumer: Path, path: str
) -> None:
    _write(docs_consumer, path, "# Guide\n[Missing](missing.md)\n")
    assert main([]) == 1


def test_byte_budget_counts_original_utf8_bytes(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with (docs_consumer / "pyproject.toml").open("a") as stream:
        stream.write("max-bytes = 4\n")
    _write(docs_consumer, "AGENTS.md", "éé")
    assert main([]) == 0
    _write(docs_consumer, "AGENTS.md", "ééé")
    assert main([]) == 1
    assert "AGENTS.md is 6 bytes; limit is 4" in capsys.readouterr().err


def test_external_urls_and_fenced_examples_are_not_fetched(docs_consumer: Path) -> None:
    _write(
        docs_consumer,
        "AGENTS.md",
        "# Guide\n[External](https://invalid.example/absent#missing)\n"
        "[Mail](mailto:person@example.invalid)\n[Site](/site/path)\n"
        "[Network](//invalid.example/path)\n"
        "```md\n[Example](missing.md)\n```\n"
        "~~~md\n[Example](also-missing.md)\n~~~\n",
    )
    assert main([]) == 0


def test_encoded_paths_reference_links_and_non_markdown_fragments(
    docs_consumer: Path,
) -> None:
    _write(docs_consumer, "docs/with space.md", "# Déjà vu <!-- heading note -->\n")
    _write(docs_consumer, "src/example.py", "VALUE = 1\n")
    _write(
        docs_consumer,
        "AGENTS.md",
        "# Guide\n[Space](docs/with%20space.md#d%C3%A9j%C3%A0-vu)\n"
        "[Code](src/example.py#L1)\n[Guide][Details]\n\n"
        '[Details]: docs/GUIDE.md#details-1 "Title"\n'
        "[details][]\n",
    )
    assert main([]) == 0


# Heading IDs verified with pandoc 3.1.11.1 (pandoc -f gfm -t html).
@pytest.mark.parametrize(
    ("guide", "rendered", "broken"),
    [
        ("## Install _tools_\n", "install-tools", "install-_tools_"),
        ("## [Sync][cmd]\n\n[cmd]: commands.md\n", "sync", "synccmd"),
        ("## Setup & usage\n", "setup--usage", "setup-usage"),
        (r"## \[CLI\][Sync](commands.md)", "clisync", "clisynccommandsmd"),
        (r"## \[CLI\][Sync][cmd]" "\n\n[cmd]: commands.md\n", "clisync", "clisynccmd"),
        (
            r"## [Sync][cmd\[1\]]" "\n\n" r"[cmd\[1\]]: commands.md" "\n",
            "sync",
            "synccmd1",
        ),
        ("## Use __`module`_`name`__", "use-module_name", "use-modulename_"),
        ("## _`user`__`id`_", "user__id", "userid"),
        ("## Run `one  two`", "run-one--two", "run-one-two"),
        ("## Setup    <!-- hidden -->    usage", "setup--usage", "setup-usage"),
        (
            "## <https://example.com/_docs_/>",
            "httpsexamplecom_docs_",
            "httpsexamplecomdocs",
        ),
        ("## <_docs_@example.com>", "_docs_examplecom", "docsexamplecom"),
    ],
)
@pytest.mark.parametrize("valid", [True, False], ids=["working", "broken"])
def test_heading_fragments_match_rendered_routes(
    docs_consumer: Path,
    capsys: pytest.CaptureFixture[str],
    guide: str,
    rendered: str,
    broken: str,
    valid: bool,
) -> None:
    target = f"docs/GUIDE.md#{rendered if valid else broken}"
    _write(docs_consumer, "docs/GUIDE.md", guide)
    _write(docs_consumer, "docs/commands.md", "# Commands\n")
    _configure_document_routes(docs_consumer, target, f"[Guide]({target})")
    before = _snapshot(docs_consumer)
    assert main([]) == (0 if valid else 1)
    if not valid:
        error = capsys.readouterr().err
        assert f"AGENTS.md has missing heading fragment: {target}" in error
        assert f"AGENTS.md requires a navigation link to {target}" in error
        assert "README.md section 'Catalog' table 1 row 1 column 'Document'" in error
        assert "README.md Tasks row 1 column 'Read' must contain" in error
    assert _snapshot(docs_consumer) == before


@pytest.mark.parametrize(("fragment", "status"), [("sync", 0), ("synccmd1", 1)])
def test_escaped_reference_in_excluded_document_still_sets_its_anchor(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str], fragment: str, status: int
) -> None:
    _write(
        docs_consumer,
        "pyproject.toml",
        _NOX_TACH_POLICY.replace(
            "required =", 'exclude = ["docs/GUIDE.md"]\nrequired ='
        ),
    )
    _write(
        docs_consumer,
        "docs/GUIDE.md",
        r"## [Sync][cmd\[1\]]" "\n\n" r"[cmd\[1\]]: commands.md" "\n",
    )
    _write(docs_consumer, "docs/commands.md", "# Commands\n")
    target = f"docs/GUIDE.md#{fragment}"
    _configure_document_routes(docs_consumer, target, f"[Guide]({target})")
    before = _snapshot(docs_consumer)
    assert main([]) == status
    if status:
        error = capsys.readouterr().err
        assert f"AGENTS.md has missing heading fragment: {target}" in error
        assert f"AGENTS.md requires a navigation link to {target}" in error
        assert "README.md section 'Catalog' table 1 row 1 column 'Document'" in error
        assert "README.md Tasks row 1 column 'Read' must contain" in error
    assert _snapshot(docs_consumer) == before


def test_external_autolinks_cannot_satisfy_local_routes(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = "docs/GUIDE.md#details"
    _configure_document_routes(
        docs_consumer, target, f"<https://example.invalid/?q=[Guide]({target})>"
    )
    before = _snapshot(docs_consumer)
    assert main([]) == 1
    error = capsys.readouterr().err
    assert f"AGENTS.md requires a navigation link to {target}" in error
    assert "README.md section 'Catalog' table 1 row 1 column 'Document'" in error
    assert "README.md Tasks row 1 column 'Read' must contain" in error
    assert _snapshot(docs_consumer) == before


@pytest.mark.parametrize("reference", [False, True], ids=["inline", "reference"])
def test_escaped_destination_resolves_in_all_document_routes(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str], reference: bool
) -> None:
    target = "docs/GUIDE.md#details-1"
    source = r"docs/GUIDE\.md\#details\-1"
    route = "[Guide][route]" if reference else f"[Guide]({source})"
    _configure_document_routes(docs_consumer, target, route)
    if reference:
        for path in ("AGENTS.md", "README.md"):
            with (docs_consumer / path).open("a", encoding="utf-8") as stream:
                stream.write(f"\n[route]: {source}\n")
    before = _snapshot(docs_consumer)
    assert main([]) == 0
    assert _snapshot(docs_consumer) == before

    (docs_consumer / "docs/GUIDE.md").unlink()
    before = _snapshot(docs_consumer)
    assert main([]) == 1
    error = capsys.readouterr().err
    assert f"AGENTS.md has broken link: {source}" in error
    assert "README.md section 'Catalog' table 1 row 1 column 'Document'" in error
    assert "README.md Tasks row 1 column 'Read' must contain" in error
    assert _snapshot(docs_consumer) == before


def test_toml_navigation_paths_do_not_use_markdown_escaping(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(docs_consumer, "AGENTS.md", r"[Guide](docs/GUIDE\.md#details)")
    assert main([]) == 0
    capsys.readouterr()
    config = docs_consumer / "pyproject.toml"
    with config.open("a", encoding="utf-8") as stream:
        stream.write(
            "\n[[tool.nox-python-standards.docs.navigation]]\n"
            'path = "AGENTS.md"\n'
            r"targets = ['docs/GUIDE\.md#details']"
            "\n"
        )
    assert main([]) == 1
    error = capsys.readouterr().err
    assert "invalid repository-relative path" in error
    assert repr(r"docs/GUIDE\.md") in error


@pytest.mark.parametrize(
    ("link", "path"),
    [
        ("![Missing](missing.png)", "missing.png"),
        ("![Missing](\n missing.png\n)", "missing.png"),
        ('[Missing](\n missing.md\n "Guide"\n)', "missing.md"),
    ],
)
def test_missing_local_destinations_are_reported(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str], link: str, path: str
) -> None:
    _write(docs_consumer, "README.md", f"# Package\n{link}\n")
    assert main([]) == 1
    assert f"README.md has broken link: {path}" in capsys.readouterr().err


def test_encoded_hash_preserves_filename_and_cannot_satisfy_heading(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = docs_consumer / "pyproject.toml"
    with config.open("a") as stream:
        stream.write(
            '\n[[tool.nox-python-standards.docs.navigation]]\npath = "AGENTS.md"\n'
            'targets = ["docs/GUIDE.md#details", "docs/with%23hash.md"]\n'
        )
    _write(docs_consumer, "docs/with#hash.md", "# Hash\n")
    _write(docs_consumer, "docs/GUIDE.md#details", "# Literal filename\n")
    guide = "# Guide\n[Heading](docs/GUIDE.md#details)\n[Hash](docs/with%23hash.md)\n"
    _write(docs_consumer, "AGENTS.md", guide)
    assert main([]) == 0
    capsys.readouterr()
    _write(
        docs_consumer,
        "AGENTS.md",
        guide.replace("GUIDE.md#details", "GUIDE.md%23details"),
    )
    assert main([]) == 1
    error = capsys.readouterr().err
    assert "requires a navigation link to docs/GUIDE.md#details" in error
    assert "broken link" not in error


@pytest.mark.parametrize(
    ("from_policy", "escape", "reason"),
    [
        (True, "%00", "contains a NUL byte"),
        (True, "%FF", "must encode UTF-8"),
        (False, "%00", "contains a NUL byte"),
        (False, "%FF", "must encode UTF-8"),
        (False, r"\%00", "contains a NUL byte"),
        (False, r"\%FF", "must encode UTF-8"),
    ],
)
def test_invalid_link_bytes_fail_without_a_traceback(
    docs_consumer: Path,
    capsys: pytest.CaptureFixture[str],
    from_policy: bool,
    escape: str,
    reason: str,
) -> None:
    destination = f"docs/{escape}.md"
    if from_policy:
        config = docs_consumer / "pyproject.toml"
        with config.open("a") as stream:
            stream.write(
                '\n[[tool.nox-python-standards.docs.navigation]]\npath = "AGENTS.md"\n'
                f'targets = ["{destination}"]\n'
            )
    else:
        _write(docs_consumer, "AGENTS.md", f"# Guide\n[Invalid]({destination})\n")
    before = _snapshot(docs_consumer)
    assert main([]) == 1
    error = capsys.readouterr().err
    assert repr(destination)[1:-1] in error
    assert reason in error
    assert "Traceback" not in error
    assert _snapshot(docs_consumer) == before


def test_parent_and_symlink_escapes_are_rejected(
    docs_consumer: Path,
    tmp_path_factory: pytest.TempPathFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "guide.md"
    outside.write_text("# Outside\n")
    (docs_consumer / "escape.md").symlink_to(outside)
    _write(docs_consumer, "AGENTS.md", "# Guide\n[Escape](escape.md)\n")
    assert main([]) == 1
    capsys.readouterr()
    for source, reason in (
        ("../outside.md", "links outside the repository"),
        (r"\.\.\/outside.md", "links outside the repository"),
        (r"\%2Foutside.md", "expected a relative path"),
    ):
        _write(docs_consumer, "AGENTS.md", f"# Guide\n[Escape]({source})\n")
        assert main([]) == 1
        assert reason in capsys.readouterr().err


@pytest.mark.parametrize("contents", ["[broken", "[tool.nox-python-standards]\n"])
def test_invalid_toml_or_missing_policy_fails_read_only(
    docs_consumer: Path, contents: str
) -> None:
    _write(docs_consumer, "pyproject.toml", contents)
    before = _snapshot(docs_consumer)
    assert main([]) == 1
    assert _snapshot(docs_consumer) == before


def test_missing_required_guide_and_empty_selection_fail(docs_consumer: Path) -> None:
    (docs_consumer / "AGENTS.md").unlink()
    assert main([]) == 1
    _write(
        docs_consumer,
        "pyproject.toml",
        '[tool.nox-python-standards.docs]\ninclude = ["absent/*.md"]\n',
    )
    assert main([]) == 1


def test_bad_explicit_root_is_actionable(docs_consumer: Path) -> None:
    assert main(["--root", str(docs_consumer / "docs")]) == 1


@pytest.mark.parametrize("command", ["nox-py-standards", "nox-docs-check"])
def test_version_does_not_need_consumer_policy(tmp_path: Path, command: str) -> None:
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(project.read_text())["project"]["version"]
    result = subprocess.run(
        [command, "--version"], cwd=tmp_path, text=True, capture_output=True, check=True
    )
    assert result.stdout == f"{expected}\n"
    assert result.stderr == ""


@pytest.mark.parametrize(
    ("route", "navigable"),
    [
        ("[Guide](AGENTS.md)", True),
        ('[Guide](\n AGENTS.md\n "Start here"\n)', True),
        ("![Guide](AGENTS.md)", False),
        ("| A | B |\n| --- | --- |\n| [Read | guide](AGENTS.md) |", False),
        ("[Guide][read\n\nfirst]\n\n[read first]: AGENTS.md", False),
        ("- [Guide\n- continued](AGENTS.md)", False),
        ("[Guide\n> continued](AGENTS.md)", False),
        ("- [Guide\n  continued](AGENTS.md)", True),
        ("> [Guide\n> continued](AGENTS.md)", True),
        ("| Task | Read |\n| --- | --- |\n| A | Pending | [Guide](AGENTS.md) |", False),
        (
            "> | Task | Read |\n> | --- | --- |\n"
            "> | A | Pending | [Guide](AGENTS.md) |",
            False,
        ),
        ("> - <!--\n>   - [Guide](AGENTS.md)\n>   -->", False),
    ],
)
def test_complete_compact_documentation_example(
    docs_consumer: Path,
    capsys: pytest.CaptureFixture[str],
    route: str,
    navigable: bool,
) -> None:
    policy = Path(__file__).resolve().parents[1] / "docs/examples/compact.toml"
    _write(docs_consumer, "pyproject.toml", policy.read_text())
    _write(docs_consumer, "README.md", f"# Package\n\n{route}\n")
    before = _snapshot(docs_consumer)
    assert main([]) == (0 if navigable else 1)
    if not navigable:
        assert (
            "README.md requires a navigation link to AGENTS.md"
            in capsys.readouterr().err
        )
    assert _snapshot(docs_consumer) == before


@pytest.mark.parametrize(
    ("example_target", "visible_target", "expected_status"),
    [("AGENTS.md", "missing.md", 1), ("missing.md", "AGENTS.md", 0)],
)
def test_compact_navigation_keeps_nested_fences_separate_from_sibling_links(
    docs_consumer: Path,
    capsys: pytest.CaptureFixture[str],
    example_target: str,
    visible_target: str,
    expected_status: int,
) -> None:
    policy = Path(__file__).resolve().parents[1] / "docs/examples/compact.toml"
    _write(docs_consumer, "pyproject.toml", policy.read_text())
    _write(
        docs_consumer,
        "README.md",
        f"# Package\n\n> - ```md\n>   [Example]({example_target})\n"
        f">   ```\n> - [Read next]({visible_target})\n",
    )
    assert main([]) == expected_status
    error = capsys.readouterr().err
    if expected_status:
        assert "README.md requires a navigation link to AGENTS.md" in error
        assert "README.md has broken link: missing.md" in error
    else:
        assert not error


@pytest.mark.parametrize(
    ("example_target", "visible_target", "expected_status"),
    [("AGENTS.md", "missing.md", 1), ("missing.md", "AGENTS.md", 0)],
)
def test_compact_navigation_at_numbered_list_after_inner_quote(
    docs_consumer: Path,
    capsys: pytest.CaptureFixture[str],
    example_target: str,
    visible_target: str,
    expected_status: int,
) -> None:
    policy = Path(__file__).resolve().parents[1] / "docs/examples/compact.toml"
    _write(docs_consumer, "pyproject.toml", policy.read_text())
    _write(
        docs_consumer,
        "README.md",
        f"# Package\n\n> > Intro\n> 2. ```md\n>    [Example]({example_target})\n"
        f">    ```\n> 3. [Read next]({visible_target})\n",
    )
    assert main([]) == expected_status
    error = capsys.readouterr().err
    if expected_status:
        assert "README.md requires a navigation link to AGENTS.md" in error
        assert "README.md has broken link: missing.md" in error
    else:
        assert not error


def test_compact_navigation_checks_numbered_list_after_table(
    docs_consumer: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    policy = Path(__file__).resolve().parents[1] / "docs/examples/compact.toml"
    _write(docs_consumer, "pyproject.toml", policy.read_text())
    _write(
        docs_consumer,
        "README.md",
        "# Package\n\nIntro\n| Doc |\n| --- |\n| [Guide](AGENTS.md) |\n"
        "2. API | [Broken](missing.md)\n",
    )
    assert main([]) == 1
    assert "README.md has broken link: missing.md" in capsys.readouterr().err
