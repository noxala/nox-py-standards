# src/nox_python_standards/versions.py
from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
from typing import cast

from nox_python_standards.config import Configuration, resource, table
from nox_python_standards.repository import StandardsError

_VERSION = r"([0-9]+\.[0-9]+\.[0-9]+)"
_PROBE_TIMEOUT = 10
_RECOVERY = "Check PATH and reinstall the locked development dependencies."


def tool_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYRIGHT_PYTHON_FORCE_VERSION", None)
    environment.pop("PYRIGHT_PYTHON_PYLANCE_VERSION", None)
    # Relative imports, Node preloads and coverage output would be resolved
    # inside the consumer checkout when the probe runs from the Git root.
    environment.pop("PYTHONPATH", None)
    environment.pop("NODE_OPTIONS", None)
    environment.pop("NODE_V8_COVERAGE", None)
    environment.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "NODE_DISABLE_COMPILE_CACHE": "1",
            "PYRIGHT_PYTHON_USE_BUNDLED_PYRIGHT": "1",
            "PYRIGHT_PYTHON_GLOBAL_NODE": "1",
            "PYRIGHT_PYTHON_NODEJS_WHEEL": "0",
            "PYRIGHT_PYTHON_IGNORE_WARNINGS": "1",
            # Even if the bundle disappears after preflight, the launcher
            # cannot create its cache directory or reach npm under a device.
            "PYRIGHT_PYTHON_CACHE_DIR": os.devnull,
        }
    )
    return environment


def _probe_environment(root: Path) -> tuple[Path, dict[str, str]]:
    environment = tool_environment()
    # The launcher looks up Node again. Anchor "../bin" and empty PATH entries
    # before changing directories, keeping symlink/.. traversal intact.
    caller = Path.cwd()
    entries = [str(caller / entry) for entry in os.get_exec_path(environment)]
    if any(os.pathsep in entry for entry in entries):
        # An absolute path containing ':' would become two different entries.
        # Keep the original lookup directory for this version-only invocation.
        return caller, environment
    environment["PATH"] = os.pathsep.join(entries)
    return root, environment


def _venv_interpreter_name(prefix: Path, settings: str) -> str:
    # Both Python 3.14 builds record the same version. uv links bin/python
    # to python3.14 or python3.14t. venv --copies records the original path.
    python = prefix / "bin/python"
    if python.is_symlink():
        return python.resolve().name
    recorded = re.search(r"^executable[ \t]*=[ \t]*(.+)$", settings, re.MULTILINE)
    return Path(recorded.group(1)).name if recorded else python.name


def _require_pyright_runtime(executable: Path, path: str) -> None:
    if shutil.which("node", path=path) is None:
        raise StandardsError(
            f"{executable}: Node.js must be installed on PATH before checking Pyright"
        )
    # The selected launcher may use a different Python from this process.
    # venv records "version" and uv records "version_info". An older lib
    # directory can survive an upgrade in place.
    prefix = executable.resolve().parent.parent
    config = prefix / "pyvenv.cfg"
    if not config.is_file():
        return
    settings = config.read_text(encoding="utf-8")
    version = re.search(
        r"^version(?:_info)?[ \t]*=[ \t]*([0-9]+\.[0-9]+)\b",
        settings,
        re.MULTILINE,
    )
    if version is None:
        raise StandardsError(
            f"{executable}: cannot determine Python version from {config}. {_RECOVERY}"
        )
    library_name = f"python{version.group(1)}"
    if _venv_interpreter_name(prefix, settings) == f"{library_name}t":
        library_name += "t"
    library = prefix / "lib" / library_name
    bundle = library / "site-packages/pyright/dist/index.js"
    if not bundle.is_file():
        raise StandardsError(
            f"{executable}: missing bundled Pyright at {bundle}. {_RECOVERY}"
        )


def _probe_version(
    executable: Path, directory: Path, environment: dict[str, str]
) -> str:
    command = f"{executable} --version"
    try:
        with subprocess.Popen(
            [executable, "--version"],
            cwd=directory,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        ) as probe:
            try:
                output, errors = probe.communicate(timeout=_PROBE_TIMEOUT)
            except subprocess.TimeoutExpired as exc:
                # Pyright waits on a Node child. Stop both on timeout.
                with suppress(ProcessLookupError):
                    os.killpg(probe.pid, signal.SIGKILL)
                raise StandardsError(
                    f"{command} timed out after {_PROBE_TIMEOUT}s. {_RECOVERY}"
                ) from exc
    except OSError as exc:
        raise StandardsError(f"{command} failed: {exc}. {_RECOVERY}") from exc
    if probe.returncode:
        lines = (errors or output).strip().splitlines()
        detail = f": {lines[-1]}" if lines else ""
        raise StandardsError(
            f"{command} failed with exit status {probe.returncode}{detail}. {_RECOVERY}"
        )
    return output.strip()


def group_values(
    groups: dict[str, object],
    name: str,
    ancestors: frozenset[str] = frozenset(),
) -> list[object]:
    if name in ancestors:
        raise StandardsError(f"Cyclic dependency-group include: {name}")
    values = groups.get(name)
    if not isinstance(values, list):
        raise StandardsError(f"dependency-groups.{name} must be an array")
    flattened: list[object] = []
    for value in cast(list[object], values):
        if isinstance(value, str):
            flattened.append(value)
        else:
            include = table(value, f"dependency-groups.{name}")
            target = include.get("include-group")
            if set(include) != {"include-group"} or not isinstance(target, str):
                raise StandardsError(f"Invalid dependency-group include in {name}")
            flattened.extend(group_values(groups, target, ancestors | {name}))
    return flattened


def release_pins() -> dict[str, str]:
    """Supported tools are policy data, not package runtime dependencies."""
    return cast(dict[str, str], json.loads(resource("versions.json")))


def consumer_pin(dependencies: list[object], name: str) -> str:
    declarations = [
        dependency
        for dependency in dependencies
        if isinstance(dependency, str)
        and re.match(rf"^\s*{name}(?:\s|[<>=!~@;\[]|$)", dependency, re.IGNORECASE)
    ]
    if len(declarations) != 1:
        raise StandardsError(
            f"Development group must contain exactly one {name} dependency"
        )
    match = re.fullmatch(
        rf"\s*{name}\s*==\s*{_VERSION}\s*", declarations[0], re.IGNORECASE
    )
    if match is None:
        raise StandardsError(
            f"Development dependency must use exact '{name}==X.Y.Z' pin"
        )
    return match.group(1)


def check_versions(configuration: Configuration) -> None:
    groups = table(configuration.data.get("dependency-groups"), "dependency-groups")
    dependencies = group_values(groups, configuration.dependency_group)
    settings = table(configuration.tool["nox-python-standards"], "standards settings")
    approval = table(settings.get("ruff"), "tool.nox-python-standards.ruff")
    authorized = approval.get("authorized_version")
    if (
        set(approval) != {"authorized_version"}
        or not isinstance(authorized, str)
        or re.fullmatch(rf"v{_VERSION}", authorized) is None
    ):
        raise StandardsError("Ruff authorized_version must use the form 'vX.Y.Z'")
    supported = release_pins()
    for name, expected in supported.items():
        declared = consumer_pin(dependencies, name)
        if declared != expected or (name == "ruff" and authorized != f"v{expected}"):
            raise StandardsError(
                f"{name} version mismatch: standards {expected}, "
                f"dependency {declared}, Ruff approval {authorized}. "
                "Update dependencies deliberately; "
                "Ruff approval requires manual review."
            )
    directory, environment = _probe_environment(configuration.root)
    for name, expected in supported.items():
        located = shutil.which(name, path=environment["PATH"])
        if located is None:
            raise StandardsError(f"Could not find {name!r} on PATH. {_RECOVERY}")
        executable = Path(located).absolute()
        if name == "pyright":
            _require_pyright_runtime(executable, environment["PATH"])
        output = _probe_version(executable, directory, environment)
        actual = re.fullmatch(
            rf"{name}\s+{_VERSION}(?:[ \t].*)?", output, re.IGNORECASE
        )
        if actual is None or actual.group(1) != expected:
            raise StandardsError(
                f"{executable} --version mismatch: expected {expected}, "
                f"got {output!r}. {_RECOVERY}"
            )
