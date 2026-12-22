# tools/verify_distribution.py
from __future__ import annotations

from email.parser import BytesParser
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

import tomlkit

_REQUIRED_RESOURCES = {
    "policy.json",
    "ownership.json",
    "versions.json",
    "PYTHON_CONVENTIONS.md",
}


def run(arguments: list[str], *, cwd: Path, env: dict[str, str]) -> None:
    subprocess.run(arguments, cwd=cwd, env=env, check=True)


def expect_failure(
    arguments: list[str], *diagnostics: str, cwd: Path, env: dict[str, str]
) -> None:
    result = subprocess.run(
        arguments, cwd=cwd, env=env, text=True, capture_output=True, check=False
    )
    if result.returncode != 1 or any(d not in result.stderr for d in diagnostics):
        raise RuntimeError(f"Expected {diagnostics} from {arguments}, got {result}")


def snapshot(consumer: Path) -> dict[Path, bytes]:
    return {
        path: path.read_bytes()
        for path in consumer.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }


def verify_docs_cli(examples: Path, consumer: Path, env: dict[str, str]) -> None:
    # Neither standards configuration nor consumer Ruff/Pyright is installed here.
    consumer.mkdir()
    run(["git", "init", "--quiet"], cwd=consumer, env=env)
    cli = ["nox-docs-check"]
    config = consumer / "pyproject.toml"
    readme = consumer / "README.md"
    agents = consumer / "AGENTS.md"
    config.write_bytes((examples / "compact.toml").read_bytes())
    agents.write_text("# Guide\n")
    readme.write_text("# Project\n[Guide](AGENTS.md)\n")
    run(cli, cwd=consumer, env=env)
    readme.write_text("# Project\n![Guide](AGENTS.md)\n")
    expect_failure(
        cli, "requires a navigation link to AGENTS.md", cwd=consumer, env=env
    )

    config.write_bytes((examples / "progressive.toml").read_bytes())
    readme.write_text("# Project\n[Catalog](docs/README.md)\n")
    agents.write_text("# Guide\n[Architecture](ARCHITECTURE.md)\n")
    guide = consumer / "ARCHITECTURE.md"
    catalog_route = "docs/README.md#clidetails--module_name"
    catalog_label = r"guide\[1\]"
    guide.write_text(
        f"# Architecture\n[Details][{catalog_label}]\n\n"
        f"[{catalog_label}]: {catalog_route}\n"
        "`[Example](absent.md)`\n"
        "## Task router\n| Task | Read | Implementation authority |\n"
        "| --- | --- | --- |\n"
        f"| Example | [{catalog_label}][] | `application/example.py` |\n"
    )
    for path in ("application/example.py", "test/test_consumer.py"):
        (consumer / path).parent.mkdir()
        (consumer / path).write_text('raise RuntimeError("consumer imported")\n')
    workflow_path = "docs/workflows/GUIDE[1].md"
    workflow_route = r"workflows/GUIDE\[1\].md#code-and-tests"
    workflow = consumer / workflow_path
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "# Guide\n- Status: Current\n- Read when: Implementing\n"
        "- Authority: `application/example.py`\n## Code and tests\n"
        "- `application/example.py::handler`\n- `test/test_consumer.py::case`\n"
    )
    catalog = consumer / "docs/README.md"
    catalog.write_text(
        "# Catalog\n"
        r"## \[CLI\][Details](../ARCHITECTURE.md) & __`module`_`name`__"
        "\n"
        "| Document | Status | Read when | Authority |\n"
        "| --- | --- | --- | --- |\n"
        "| [guide][] | Current | Implementation | `application/example.py` |\n"
        f"\n[guide]: {workflow_route}\n"
    )
    before = snapshot(consumer)
    run(cli, cwd=consumer / "docs", env=env)
    if snapshot(consumer) != before:
        raise RuntimeError("Documentation check modified consumer files")
    # Also require an exact heading, beyond the example's document-level route.
    with config.open("a") as stream:
        stream.write(
            "\n[[tool.nox-python-standards.docs.navigation]]\n"
            f'path = "ARCHITECTURE.md"\ntargets = ["{catalog_route}"]\n'
        )
    before = snapshot(consumer)
    run([*cli, "--root", str(consumer)], cwd=consumer.parent, env=env)
    if snapshot(consumer) != before:
        raise RuntimeError("Documentation check modified consumer files")

    def reject(path: Path, invalid: str, *diagnostics: str) -> None:
        path.write_text(invalid)
        expected = snapshot(consumer)
        expect_failure(cli, *diagnostics, cwd=consumer, env=env)
        if snapshot(consumer) != expected:
            raise RuntimeError(f"Failed documentation check modified {path}")
        path.write_bytes(before[path])

    broken_route = "docs/README.md#clidetails--modulename_"
    reject(
        guide,
        guide.read_text().replace(catalog_route, broken_route),
        f"ARCHITECTURE.md has missing heading fragment: {broken_route}",
        "ARCHITECTURE.md Task router row 1 column 'Read' "
        "must contain a local Markdown document",
    )
    reject(
        guide,
        guide.read_text().replace(
            f"[{catalog_label}][]",
            f"<https://example.invalid/?q=[Guide]({catalog_route})>",
        ),
        "ARCHITECTURE.md Task router row 1 column 'Read' "
        "must contain a local Markdown document",
    )
    reject(
        workflow,
        workflow.read_text().replace("Status: Current", "Status: TBD"),
        f"{workflow_path} Status has unsupported value 'TBD'",
    )
    reject(
        workflow,
        workflow.read_text().replace(
            "test/test_consumer.py::case", "./application/example.py::other"
        ),
        "path group 'tests' must declare an existing file or directory matching:",
    )
    reject(
        catalog,
        f"# Catalog\n## Details\n[unused]: {workflow_route}\n",
        f"{workflow_path} is not represented",
    )
    missing_route = r"workflows/MISSING\[1\].md#code-and-tests"
    reject(
        catalog,
        catalog.read_text().replace(workflow_route, missing_route),
        f"docs/README.md has broken link: {missing_route}",
    )
    reject(
        catalog,
        catalog.read_text().replace("| Current |", "| TBD |"),
        "column 'Status' has unsupported value 'TBD'",
    )
    # Removing this one blank line moves the definition into the paragraph.
    # Both reference occurrences then render as text (GFM example 182).
    reject(
        guide,
        guide.read_text().replace(f"\n\n[{catalog_label}]:", f"\n[{catalog_label}]:"),
        f"ARCHITECTURE.md requires a navigation link to {catalog_route}",
        "ARCHITECTURE.md Task router row 1 column 'Read' "
        "must contain a local Markdown document",
    )
    reject(
        config,
        config.read_text().replace(', "docs/**/*.md"', "", 1),
        "has no content check",
    )
    guide.write_text("# Guide\n[Broken](absent.md)\n")
    expect_failure(
        ["python", "-m", "nox_python_standards.docs_cli"],
        "broken link: absent.md",
        cwd=consumer,
        env=env,
    )
    if guide.read_text() != "# Guide\n[Broken](absent.md)\n":
        raise RuntimeError("Failed documentation check modified guide")


def verify_metadata(archive: Path, version: str, data: bytes) -> None:
    metadata = BytesParser().parsebytes(data)
    if (
        metadata["Name"] != "nox-py-standards"
        or metadata["Version"] != version
        or metadata["License-Expression"] != "0BSD"
        or metadata.get_all("License-File") != ["LICENSE"]
    ):
        raise RuntimeError(
            f"{archive.name} must declare nox-py-standards {version} and 0BSD"
        )


def verify_wheel(root: Path, wheel: Path, version: str, builder: str) -> None:
    with zipfile.ZipFile(wheel) as archive:
        if not _REQUIRED_RESOURCES.issubset(
            Path(name).name for name in archive.namelist()
        ):
            raise RuntimeError("Wheel missing policy resources")
        dist_info = next(
            name.removesuffix("/METADATA")
            for name in archive.namelist()
            if name.endswith(".dist-info/METADATA")
        )
        verify_metadata(wheel, version, archive.read(f"{dist_info}/METADATA"))
        info = BytesParser().parsebytes(archive.read(f"{dist_info}/WHEEL"))
        if info["Generator"] != f"setuptools ({builder})":
            raise RuntimeError(f"{wheel.name} was built by {info['Generator']!r}")
        if (
            archive.read(f"{dist_info}/licenses/LICENSE")
            != (root / "LICENSE").read_bytes()
        ):
            raise RuntimeError(f"{wheel.name} license text differs from 0BSD")


def offline_environment(environment: Path) -> dict[str, str]:
    # Keep the developer's tools, caches, credentials and Python paths out of
    # CLI checks. Installation and dependency resolution use a separate environment.
    git, node = shutil.which("git"), shutil.which("node")
    if git is None or node is None:
        raise RuntimeError("Git and Node.js must be on PATH")
    binaries = environment / "bin"
    (binaries / "git").symlink_to(git)
    site = next(environment.glob("lib/python*/site-packages"))
    (site / "offline.pth").write_text("import _offline\n")
    (site / "_offline.py").write_text(
        "from pathlib import Path\nimport sys\n"
        "root = Path(sys.prefix).resolve()\n"
        "def audit(event, args):\n"
        "    if event == 'exec':\n"
        "        if args[0].co_filename.startswith('<'):\n"
        "            return\n"
        "        path = Path(args[0].co_filename).resolve()\n"
        "        if root in path.parents or root.parent not in path.parents:\n"
        "            return\n"
        "    elif not event.startswith(('socket.', 'sqlite3.connect')):\n"
        "        return\n"
        "    (root / 'blocked').write_text(event)\n"
        "    raise RuntimeError('Unexpected access: ' + event)\n"
        "sys.addaudithook(audit)\n"
        "(root / 'python-guard').touch()\n"
    )
    # The version probe deliberately strips NODE_OPTIONS. Load the guard
    # directly in the Node process so a swallowed request also fails the run.
    guard = environment / "offline.cjs"
    guard.write_text(
        "const fs = require('node:fs');\n"
        "const mark = file => fs.writeFileSync(__dirname + '/' + file, 'Node');\n"
        "const block = () => { mark('blocked'); process.exit(91); };\n"
        "require('node:net').Socket.prototype.connect = block;\n"
        "require('node:dns').lookup = block;\n"
        "mark('node-guard');\n"
    )
    launcher = binaries / "node"
    launcher.write_text(
        f'#!/bin/sh\nexec {shlex.join([node, "--require", str(guard)])} "$@"\n'
    )
    launcher.chmod(0o755)
    return {
        "HOME": str(environment),
        "PATH": str(binaries),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYRIGHT_PYTHON_USE_BUNDLED_PYRIGHT": "1",
        "PYRIGHT_PYTHON_GLOBAL_NODE": "1",
        "PYRIGHT_PYTHON_IGNORE_WARNINGS": "1",
        "RUFF_CACHE_DIR": str(environment / "ruff-cache"),
        "PIP_NO_INDEX": "1",
        "UV_OFFLINE": "1",
    }


def lock_example(
    source: Path, consumer: Path, wheel: Path, uv: str, env: dict[str, str]
) -> None:
    # Exercise the actual adoption snippet. Substitute only the private index
    # endpoint so PR checks never require a registry reader or a published build.
    readme = (source / "README.md").read_text()
    sample = readme.split("```toml\n", 1)[1].split("```", 1)[0]
    example = tomllib.loads(sample)
    settings = example["tool"]["uv"]
    package = tomllib.loads((source / "pyproject.toml").read_text())["project"]
    pin = f"nox-py-standards=={package['version']}"
    index = "https://us-central1-python.pkg.dev/prj-noxala-org-bootstrap-e7b2/noxala-org-python/simple/"
    if (
        settings["index"]
        != [
            {"name": "noxala", "url": index, "explicit": True, "authenticate": "always"}
        ]
        or settings["sources"] != {"nox-py-standards": {"index": "noxala"}}
        or pin not in example["dependency-groups"]["dev"]
        or example["project"]["requires-python"] != ">=3.14,<3.15"
        or settings["dependency-groups"]["dev"]["requires-python"]
        != package["requires-python"]
    ):
        raise RuntimeError(
            "Check the README consumer pin, Python ranges and private index"
        )
    simple = consumer.parent / "simple"
    project_index = simple / "nox-py-standards"
    project_index.mkdir(parents=True)
    (project_index / "index.html").write_text(
        f'<a href="{wheel.as_uri()}">{wheel.name}</a>'
    )
    sample = sample.replace(index, simple.as_uri() + "/")
    project = consumer / "pyproject.toml"
    broad = tomllib.loads(sample)
    del broad["tool"]["uv"]["dependency-groups"]
    project.write_text(tomlkit.dumps(broad))
    expect_failure([uv, "lock"], pin, "requires Python", cwd=consumer, env=env)
    project.write_text(sample, newline="\r\n")
    run([uv, "lock"], cwd=consumer, env=env)
    packages = tomllib.loads((consumer / "uv.lock").read_text())["package"]
    locked = next(p for p in packages if p["name"] == "nox-py-standards")
    if (
        locked["version"] != package["version"]
        or (consumer / locked["source"]["registry"]).resolve() != simple.resolve()
        or (consumer / locked["wheels"][0]["path"]).resolve() != wheel.resolve()
    ):
        raise RuntimeError(f"Consumer did not lock {wheel}")


def verify_standards(consumer: Path, env: dict[str, str]) -> Path:
    cli = "nox-py-standards"
    project = consumer / "pyproject.toml"
    lock = (consumer / "uv.lock").read_bytes()
    # A trailing space is part of this checkout name. A trimmed Git path
    # would silently sync a second, perfectly valid repository.
    sibling = consumer.parent / "consumer"
    shutil.copytree(consumer, sibling, ignore=shutil.ignore_patterns(".git"))
    run(["git", "init", "--quiet"], cwd=sibling, env=env)
    untouched = snapshot(sibling)
    nested = consumer / "src/ruff.toml"
    nested.write_text("line-length = 100\n")
    initial = snapshot(consumer)
    for command in ("sync", "check"):
        expect_failure(
            [cli, "--root", str(consumer / "src"), command],
            "--root must name the consumer Git root",
            cwd=consumer,
            env=env,
        )
        expect_failure(
            [cli, command],
            "Conflicting nested Ruff configuration: src/ruff.toml",
            cwd=consumer / "src",
            env=env,
        )
    if snapshot(consumer) != initial:
        raise RuntimeError("Rejected configuration modified the consumer")
    nested.unlink()

    run([cli, "sync"], cwd=consumer / "src", env=env)
    before = snapshot(consumer)
    original = tomllib.loads(initial[project].decode())
    synced = tomllib.loads(before[project].decode())
    for key in ("project", "dependency-groups"):
        if synced[key] != original[key]:
            raise RuntimeError(f"First sync changed {key}")
    for tool, settings in original["tool"].items():
        if not settings.items() <= synced["tool"][tool].items():
            raise RuntimeError(f"First sync changed local {tool} settings")
    if b"\n" in before[project].replace(b"\r\n", b""):
        raise RuntimeError("Installed sync changed CRLF line endings")
    if (
        before[consumer / "uv.lock"] != lock
        or not before[consumer / ".noxala/PYTHON_CONVENTIONS.md"]
    ):
        raise RuntimeError("Installed sync changed the lockfile or omitted conventions")
    run([cli, "--root", str(consumer), "sync"], cwd=consumer.parent, env=env)
    if snapshot(consumer) != before:
        raise RuntimeError("Second installed sync changed the consumer")
    expect_failure(
        [cli, "--root", str(consumer), "check"],
        f"Directory {consumer.resolve().as_posix()!r} "
        "has leading or trailing whitespace.",
        cwd=sibling,
        env=env,
    )
    if snapshot(consumer) != before or snapshot(sibling) != untouched:
        raise RuntimeError("Directory check modified the consumer or its neighbor")

    consumer = consumer.rename(consumer.with_name("checked-consumer"))
    project = consumer / "pyproject.toml"
    before = snapshot(consumer)
    expect_failure([cli, "check"], "Could not find 'ruff'", cwd=consumer, env=env)
    if snapshot(consumer) != before:
        raise RuntimeError("Missing-tool check modified the consumer")

    approval = original["tool"]["nox-python-standards"]["ruff"]["authorized_version"]
    project.write_bytes(before[project].replace(approval.encode(), b"v0.0.0"))
    stale = snapshot(consumer)
    run([cli, "sync"], cwd=consumer, env=env)
    expect_failure([cli, "check"], "Ruff approval v0.0.0", cwd=consumer, env=env)
    if snapshot(consumer) != stale or snapshot(sibling) != untouched:
        raise RuntimeError("Modified stale approval or a neighboring checkout")
    project.write_bytes(before[project])
    return consumer


def verify_installation(
    source: Path, case: Path, wheel: Path, uv: str, env: dict[str, str]
) -> None:
    package = tomllib.loads((source / "pyproject.toml").read_text())["project"]
    version = package["version"]
    dependencies = package["dependencies"]
    case.mkdir()
    environment = case / "environment"
    consumer = case / "consumer "
    examples = source / "docs/examples"
    install = {
        **env,
        "UV_PROJECT_ENVIRONMENT": str(environment),
        "UV_PYTHON": sys.executable,
    }
    run(["git", "init", "--quiet", str(consumer)], cwd=case, env=env)
    for name in ("src/example.py", "test/test_example.py"):
        path = consumer / name
        path.parent.mkdir()
        path.write_text(
            f"# {name}\nfrom __future__ import annotations\n\n"
            'raise RuntimeError("consumer imported")\n'
        )
    lock_example(source, consumer, wheel, uv, install)
    run([uv, "venv", "--python", sys.executable, str(environment)], cwd=case, env=env)
    run(
        [uv, "pip", "install", "--python", str(environment / "bin/python"), str(wheel)],
        cwd=case,
        env=env,
    )
    offline = offline_environment(environment)
    for command in ("nox-py-standards", "nox-docs-check"):
        result = subprocess.run(
            [command, "--version"],
            cwd=case,
            env=offline,
            text=True,
            capture_output=True,
            check=True,
        )
        if result.stdout != f"{version}\n" or result.stderr:
            raise RuntimeError(f"Incorrect installed version output: {result}")
    run(
        [
            "python",
            "-c",
            "from importlib import metadata, util\n"
            "from pathlib import Path\n"
            "import nox_python_standards as package\n"
            f"environment = Path({str(environment.resolve())!r})\n"
            "assert Path(package.__file__).resolve().is_relative_to(environment)\n"
            "assert util.find_spec('ruff') is None\n"
            "assert util.find_spec('pyright') is None\n"
            "assert util.find_spec('nox_python_standards.headers') is None\n"
            "assert util.find_spec('nox_python_standards.hooks') is None\n"
            f"dependencies = {dependencies!r}\n"
            "assert metadata.requires('nox-py-standards') == dependencies\n"
            "assert dependencies == ['tomlkit==' + metadata.version('tomlkit')]",
        ],
        cwd=consumer,
        env=offline,
    )
    verify_docs_cli(examples, case / "docs-consumer", offline)
    consumer = verify_standards(consumer, offline)

    before = snapshot(consumer)
    run([uv, "sync", "--locked"], cwd=consumer, env=install)
    run(["nox-py-standards", "check"], cwd=consumer, env=offline)
    run(
        ["python", "-m", "nox_python_standards", "check"],
        cwd=consumer / "src",
        env=offline,
    )
    if snapshot(consumer) != before:
        raise RuntimeError("Installed check modified the consumer")
    if not all(
        (environment / name).is_file() for name in ("python-guard", "node-guard")
    ):
        raise RuntimeError("Installed checks bypassed the isolation guards")
    run(["python", str(examples / "check_coverage.py")], cwd=consumer, env=offline)
    paths = ["--config", "pyproject.toml", "--force-exclude", "src", "test"]
    run(["ruff", "format", "--check", *paths], cwd=consumer, env=offline)
    run(["ruff", "check", *paths], cwd=consumer, env=offline)
    run(["pyright", "--project", "pyproject.toml"], cwd=consumer, env=offline)
    blocked = environment / "blocked"
    if blocked.exists():
        raise RuntimeError(
            f"Unexpected access during installed checks: {blocked.read_text()}"
        )
    sys.stdout.write(
        f"{wheel.parent.name}/{wheel.name} non-editable installation passed.\n"
    )


def verify(root: Path, temporary: Path) -> None:
    config = tomllib.loads((root / "pyproject.toml").read_text())
    # A wildcard can select a newer release during a clean wheel installation
    # even when the repository still uses its original locked version.
    packages = tomllib.loads((root / "uv.lock").read_text())["package"]
    versions = [p["version"] for p in packages if p["name"] == "tomlkit"]
    if len(versions) != 1:
        raise RuntimeError("Expected one tomlkit version in uv.lock")
    expected = f"tomlkit=={versions[0]}"
    if config["project"]["dependencies"] != [expected]:
        raise RuntimeError(f"Expected only {expected} as pinned in uv.lock")

    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv must be on PATH")
    env = os.environ.copy()
    for key in (
        "PYTHONPATH",
        "VIRTUAL_ENV",
        "UV_PROJECT",
        "UV_PROJECT_ENVIRONMENT",
        "UV_WORKING_DIRECTORY",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
    ):
        env.pop(key, None)
    # No dependency cache or sibling checkout may supply a missing package resource.
    env["UV_CACHE_DIR"] = str(temporary / "cache")
    # Use the release timestamp for both builds, even if the rebuild starts later.
    env["SOURCE_DATE_EPOCH"] = subprocess.check_output(
        ["git", "show", "-s", "--format=%ct", "HEAD"], cwd=root, text=True
    ).strip()
    version = config["project"]["version"]
    builder = next(
        (
            pin.removeprefix("setuptools==")
            for pin in config["build-system"]["requires"]
            if pin.startswith("setuptools==")
        ),
        None,
    )
    if not builder:
        raise RuntimeError("Pin the exact setuptools version in build-system.requires")
    artifacts = temporary / "artifacts"
    run([uv, "build", "--out-dir", str(artifacts)], cwd=root, env=env)
    sdist = next(artifacts.glob("*.tar.gz"))
    wheel = next(artifacts.glob("*.whl"))
    extracted = temporary / "extracted"
    with tarfile.open(sdist) as archive:
        if not _REQUIRED_RESOURCES.issubset(
            Path(member.name).name for member in archive.getmembers()
        ):
            raise RuntimeError("Sdist missing policy resources")
        documentation = {
            "docs/DOCUMENTATION_CHECKS.md",
            "docs/examples/check_coverage.py",
            "docs/examples/compact.toml",
            "docs/examples/progressive.toml",
        }
        if not documentation <= {
            member.name.partition("/")[2] for member in archive.getmembers()
        }:
            raise RuntimeError("Sdist missing documentation policy examples")
        archive.extractall(extracted, filter="data")
    source = next(extracted.iterdir())
    verify_metadata(sdist, version, (source / "PKG-INFO").read_bytes())
    if (source / "LICENSE").read_bytes() != (root / "LICENSE").read_bytes():
        raise RuntimeError("Sdist license text differs from 0BSD")
    rebuilt = temporary / "rebuilt"
    run(
        [uv, "build", "--wheel", "--out-dir", str(rebuilt)],
        cwd=source,
        env=env,
    )
    rebuilt_wheel = next(rebuilt.glob("*.whl"))
    if wheel.read_bytes() != rebuilt_wheel.read_bytes():
        raise RuntimeError("Rebuilding the wheel from the sdist changed its bytes")
    for index, distribution in enumerate((wheel, rebuilt_wheel)):
        verify_wheel(root, distribution, version, builder)
        verify_installation(source, temporary / f"case-{index}", distribution, uv, env)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="nox-standards-distribution-") as directory:
        verify(Path(__file__).resolve().parents[1], Path(directory))
