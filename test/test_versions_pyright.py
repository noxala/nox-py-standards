# test/test_versions_pyright.py
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sysconfig
import venv

import pytest
from test_repository import _tree

from nox_python_standards.versions import release_pins


def _installed(name: str) -> Path:
    executable = shutil.which(name)
    assert executable is not None
    return Path(executable).absolute()


def _package(launcher: Path) -> Path:
    return next(launcher.glob("lib/python*/site-packages/pyright"))


def _wrapper(script: Path, *command: Path | str) -> None:
    script.write_text(f'#!/bin/sh\nexec {shlex.join(map(str, command))} "$@"\n')
    script.chmod(0o755)


@pytest.fixture
def launcher(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # Use the installed console script and Python package in a disposable venv.
    # No package resolver, downloads or changes to the developer's installation.
    root = tmp_path_factory.mktemp("launcher")
    venv.EnvBuilder(symlinks=True).create(root)
    site = next(root.glob("lib/python*/site-packages"))
    installed = Path(sysconfig.get_path("purelib"))
    # A system sitecustomize.py can take precedence over the venv's copy.
    (site / "dependencies.pth").write_text(f"{installed}\nimport _nox_probe_guard\n")
    shutil.copytree(
        installed / "pyright",
        site / "pyright",
        ignore=shutil.ignore_patterns("__pycache__", "dist"),
    )
    (site / "pyright/dist").symlink_to(installed / "pyright/dist")
    binaries = root / "bin"
    for name in ("git", "ruff"):
        (binaries / name).symlink_to(_installed(name))
    _wrapper(binaries / "pyright", binaries / "python", _installed("pyright"))
    (root / "cache").mkdir()
    (root / "offline.cjs").write_text(
        "const block = () => {\n"
        "  require('node:fs').writeFileSync(__dirname + '/blocked', 'Node network');\n"
        "  process.exit(91);\n"
        "};\n"
        "require('node:net').Socket.prototype.connect = block;\n"
        "require('node:dns').lookup = block;\n"
        "require('node:fs').writeFileSync(__dirname + '/guarded', 'ready');\n"
    )
    # Load the network guard independently of the caller's NODE_OPTIONS.
    _wrapper(binaries / "node", _installed("node"), "--require", root / "offline.cjs")
    # Block npm, python -m nodeenv and Python network access even if an
    # upstream lookup swallows the error. Record the actual Node invocation.
    (site / "_nox_probe_guard.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "root = Path(sys.prefix)\n"
        "(root / 'started').write_text(repr(sys.argv[1:]))\n"
        "def audit(event, args):\n"
        "    if event == 'subprocess.Popen':\n"
        "        cmd = args[1]\n"
        "        if Path(cmd[0]).name == 'node' and cmd[2:] == ['--version']:\n"
        "            (root / 'bundle').write_text(cmd[1])\n"
        "            return\n"
        "    elif not event.startswith('socket.'):\n"
        "        return\n"
        "    (root / 'blocked').write_text(event + repr(args[:2]))\n"
        "    raise RuntimeError('Unexpected subprocess or network access')\n"
        "sys.addaudithook(audit)\n"
    )
    return root


def _check(
    consumer: Path, launcher: Path, *, cwd: Path, path: str, explicit: bool = False
) -> subprocess.CompletedProcess[str]:
    cache = launcher / "cache"
    before = _tree(consumer), _tree(cache)
    result = subprocess.run(
        [
            _installed("nox-py-standards"),
            *(["--root", consumer] if explicit else []),
            "check",
        ],
        env={
            **os.environ,
            "PATH": path,
            "PYTHONPATH": str(consumer / "src"),
            "PYRIGHT_PYTHON_CACHE_DIR": str(cache),
            "PYRIGHT_PYTHON_ENV_DIR": str(cache / "nodeenv"),
            "PYRIGHT_PYTHON_FORCE_VERSION": "latest",
            "PYRIGHT_PYTHON_PYLANCE_VERSION": "latest",
            "PYRIGHT_PYTHON_USE_BUNDLED_PYRIGHT": "0",
            "PYRIGHT_PYTHON_GLOBAL_NODE": "0",
            "PYRIGHT_PYTHON_IGNORE_WARNINGS": "0",
            "PYRIGHT_PYTHON_DEBUG": "1",
            "NODE_COMPILE_CACHE": str(cache / "node"),
        },
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    blocked = launcher / "blocked"
    assert not blocked.exists(), blocked.read_text()
    if (launcher / "bundle").exists():
        assert (launcher / "guarded").exists()
    assert (_tree(consumer), _tree(cache)) == before
    assert "Traceback" not in result.stderr
    return result


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("NODE_V8_COVERAGE", "coverage"),
        ("NODE_OPTIONS", "--require=./preload.cjs"),
    ],
)
def test_node_probe_ignores_coverage_and_preloads(
    consumer: Path,
    launcher: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    value: str,
) -> None:
    for directory in (launcher, consumer):
        (directory / "preload.cjs").write_text(
            "require('node:fs').writeFileSync(__dirname + '/executed', 'ran');\n"
        )
    monkeypatch.setenv(setting, value)
    result = _check(consumer, launcher, cwd=launcher, path="bin", explicit=True)
    assert result.returncode == 0, result.stderr
    assert (launcher / "bundle").exists()
    assert not (launcher / "executed").exists()
    assert not (launcher / "coverage").exists()


@pytest.mark.parametrize(
    "location", ["absolute", "nested", "outside", "empty", "separator", "ordered"]
)
def test_installed_launcher_finds_callers_node(
    consumer: Path, launcher: Path, location: str
) -> None:
    binaries = launcher / "bin"
    (consumer / "src/pyright.py").write_text(
        "raise RuntimeError('consumer imported')\n"
    )
    if location == "ordered":
        # Resolving link/.. lexically would land in consumer, skipping the
        # real Node in launcher/bin and selecting the wrong one instead.
        (launcher / "subdir").mkdir()
        (consumer / "link").symlink_to(launcher / "subdir")
        (consumer / "wrong").mkdir()
        wrong = consumer / "wrong/node"
        wrong.write_text("#!/bin/sh\nexit 19\n")
        wrong.chmod(0o755)
    else:
        (consumer / "bin").symlink_to(binaries)
    if location == "separator":
        (consumer / "src/a:b").mkdir()
    cwd, path = {
        "absolute": (consumer, str(binaries)),
        "nested": (consumer / "src", "../bin"),
        "outside": (launcher, "bin"),
        "empty": (binaries, ":missing"),
        "separator": (consumer / "src/a:b", "../../bin"),
        "ordered": (consumer / "src", "../link/../bin:../wrong"),
    }[location]
    result = _check(
        consumer,
        launcher,
        cwd=cwd,
        path=path,
        explicit=location in {"outside", "empty"},
    )
    assert result.returncode == 0, result.stderr
    assert (launcher / "started").read_text() == "['--version']"
    assert (
        Path((launcher / "bundle").read_text()) == _package(launcher) / "dist/index.js"
    )


@pytest.mark.parametrize("populated", [False, True])
def test_stale_launcher_cannot_use_pinned_cache(
    consumer: Path, launcher: Path, populated: bool
) -> None:
    package = _package(launcher)
    expected = release_pins()["pyright"]
    if populated:
        cached = launcher / "cache/pyright-python" / expected / "node_modules/pyright"
        cached.parent.mkdir(parents=True)
        cached.symlink_to((package / "dist").resolve())
    # Keep the real Python version selection logic, simulating a stale release
    # with its own version and a tiny JavaScript entry point.
    (package / "_version.py").write_text(
        "__version__ = __pyright_version__ = '0.1.0'\n"
    )
    bundle = package / "dist"
    bundle.unlink()
    bundle.mkdir()
    (bundle / "index.js").write_text("console.log('pyright 0.1.0')\n")
    path = os.pathsep.join([str(launcher / "bin"), str(_installed("pyright").parent)])
    result = _check(consumer, launcher, cwd=consumer, path=path)
    assert result.returncode == 1
    assert str(launcher / "bin/pyright") in result.stderr
    assert expected in result.stderr
    assert "pyright 0.1.0" in result.stderr
    assert "locked development dependencies" in result.stderr
    assert Path((launcher / "bundle").read_text()) == bundle / "index.js"


@pytest.mark.parametrize(
    ("missing", "diagnostic"),
    [
        ("node", "Node.js must be installed on PATH"),
        ("pyright", "Could not find 'pyright'"),
        ("bundle", "missing bundled Pyright"),
    ],
)
def test_missing_prerequisite_prevents_python_launcher_startup(
    consumer: Path, launcher: Path, missing: str, diagnostic: str
) -> None:
    if missing == "bundle":
        (_package(launcher) / "dist").unlink()
    else:
        (launcher / "bin" / missing).unlink()
    result = _check(consumer, launcher, cwd=consumer, path=str(launcher / "bin"))
    assert result.returncode == 1
    assert diagnostic in result.stderr
    assert not (launcher / "started").exists()


def test_leftover_python_bundle_cannot_satisfy_preflight(
    consumer: Path, launcher: Path
) -> None:
    bundle = _package(launcher) / "dist"
    leftover = launcher / "lib/python3.13/site-packages/pyright/dist"
    leftover.parent.mkdir(parents=True)
    bundle.rename(leftover)
    result = _check(consumer, launcher, cwd=consumer, path=str(launcher / "bin"))
    assert result.returncode == 1
    assert "missing bundled Pyright" in result.stderr
    assert str(bundle / "index.js") in result.stderr
    assert not (launcher / "started").exists()


def test_unknown_launcher_python_version_fails_before_startup(
    consumer: Path, launcher: Path
) -> None:
    config = launcher / "pyvenv.cfg"
    config.write_text("version_info = unknown\n")
    result = _check(consumer, launcher, cwd=consumer, path=str(launcher / "bin"))
    assert result.returncode == 1
    assert f"cannot determine Python version from {config}" in result.stderr
    assert not (launcher / "started").exists()


def test_bundle_lost_after_preflight_cannot_start_installation(
    consumer: Path, launcher: Path
) -> None:
    package = _package(launcher)
    # Simulate the bundle disappearing between preflight and Python startup.
    with (package.parent / "_nox_probe_guard.py").open("a") as hook:
        hook.write(f"Path({str(package / 'dist')!r}).unlink()\n")
    result = _check(consumer, launcher, cwd=consumer, path=str(launcher / "bin"))
    assert result.returncode == 1
    assert (launcher / "started").exists()
    assert not (launcher / "bundle").exists()
    assert "locked development dependencies" in result.stderr
