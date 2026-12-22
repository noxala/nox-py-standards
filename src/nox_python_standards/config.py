# src/nox_python_standards/config.py
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from importlib import metadata, resources
import json
from pathlib import Path
import tomllib
from typing import cast

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import AoT, Array, InlineTable, String

from nox_python_standards.repository import (
    StandardsError,
    check_directory_names,
    files,
    regular_file_mode,
    replace_files,
    require_regular,
    scoped_files,
)

PROJECT = Path("pyproject.toml")
SNAPSHOT = Path(".noxala/PYTHON_CONVENTIONS.md")
_RESOURCE_ROOT = resources.files("nox_python_standards").joinpath("resources")
_LOCAL_EXAMPLES = {
    "private-test-rules": 'per-file-ignores = { "test/**/*.py" = ["SLF001"] }',
    "test-environments": (
        'executionEnvironments = [{ root = "test", reportPrivateUsage = "none" }]'
    ),
}


def resource(name: str) -> str:
    return _RESOURCE_ROOT.joinpath(name).read_text(encoding="utf-8")


def release_version() -> str:
    return metadata.version("nox-py-standards")


def policy() -> dict[str, object]:
    return cast(dict[str, object], json.loads(resource("policy.json")))


def ownership() -> dict[str, str]:
    return cast(dict[str, str], json.loads(resource("ownership.json")))


def table(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise StandardsError(f"{name}: expected a TOML table")
    return cast(dict[str, object], value)


def strings(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, str) for item in cast(list[object], value)
    )


def same(left: object, right: object) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        first = cast(dict[str, object], left)
        second = cast(dict[str, object], right)
        return first.keys() == second.keys() and all(
            same(value, second[key]) for key, value in first.items()
        )
    if isinstance(left, float):
        # TOML permits NaN, which does not compare equal to itself.
        return repr(left) == repr(right)
    if isinstance(left, list):
        a, b = cast(list[object], left), cast(list[object], right)
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return left == right


def local_valid(value: object, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str) and bool(value)
    if kind == "strings":
        return strings(value)
    if kind == "private-test-rules":
        return isinstance(value, dict) and all(
            key == "test/**/*.py" and same(rules, ["SLF001"])
            for key, rules in cast(dict[str, object], value).items()
        )
    if kind == "test-environments":
        return isinstance(value, list) and all(
            same(environment, {"root": "test", "reportPrivateUsage": "none"})
            for environment in cast(list[object], value)
        )
    raise StandardsError(f"Unknown installed ownership schema: {kind}")


def validate_boundary(tool: dict[str, object]) -> None:
    shared, local = policy(), ownership()
    keys = set(shared) | set(local)

    def visit(value: object, prefix: str) -> None:
        if prefix in shared:
            return  # Missing/wrong shared values are checked separately and repairable.
        if prefix in local:
            kind = local[prefix]
            if not local_valid(value, kind):
                expected = _LOCAL_EXAMPLES.get(kind, kind)
                raise StandardsError(
                    f"pyproject.toml: tool.{prefix}: invalid consumer value {value!r}. "
                    f"Expected {expected} (see installed ownership.json)"
                )
            return
        if not any(key.startswith(prefix + ".") for key in keys):
            raise StandardsError(
                f"pyproject.toml: tool.{prefix}: unclassified override"
            )
        for key, item in sorted(table(value, f"tool.{prefix}").items()):
            # TOML already expanded dotted keys. A remaining dot is literal.
            if "." in key:
                raise StandardsError(
                    f"pyproject.toml: tool.{prefix}.{json.dumps(key)}: "
                    "unclassified literal key. Use separate table and setting names."
                )
            visit(item, f"{prefix}.{key}")

    for name in ("ruff", "pyright"):
        if name in tool:
            visit(tool[name], name)


def shared_diagnostics(tool: dict[str, object]) -> list[str]:
    problems: list[str] = []
    for key, expected in sorted(policy().items()):
        actual: object = tool
        missing = False
        for part in key.split("."):
            current = table(actual, f"tool.{key}")
            if part not in current:
                missing = True
                break
            actual = current[part]
        if missing or not same(actual, expected):
            shown = "<missing>" if missing else repr(actual)
            problems.append(
                f"pyproject.toml: tool.{key}: expected {expected!r}; actual {shown}"
            )
    return problems


def _has_array_comments(array: Array) -> bool:
    # Compare the original TOML spelling. Counting a decoded \u0023 as a
    # literal hash could hide a real comment next to that string.
    quoted = sum(
        item.as_string().count("#") for item in array.value if isinstance(item, String)
    )
    return array.as_string().count("#") > quoted


def _set_shared(document: tomlkit.TOMLDocument, key: str, value: object) -> None:
    parts = ["tool", *key.split(".")]
    current = table(document, PROJECT.name)
    for index, part in enumerate(parts):
        if part not in current and isinstance(current, InlineTable):
            # TOMLKit can omit separators when adding fields to an inline table.
            name = ".".join(parts[:index])
            raise StandardsError(
                f"{PROJECT}: cannot add {part!r} to inline table {name}. "
                f"Expand it into [{name}] with one setting per line and retry."
            )
        if index == len(parts) - 1:
            old = current.get(part)
            if isinstance(old, Array) and _has_array_comments(old):
                raise StandardsError(
                    f"{PROJECT}: replacing tool.{key} could discard array comments. "
                    "Move comments above the setting and retry."
                )
            if isinstance(old, (dict, AoT)):
                raise StandardsError(
                    f"{PROJECT}: replace the table at tool.{key} with a value "
                    "before syncing."
                )
            current[part] = value
            return
        if part not in current:
            current[part] = tomlkit.table()
        current = table(current[part], f"tool.{key}")


def _source_path(root: Path, source: str) -> Path:
    candidate = Path(source)
    if not source.strip() or candidate.is_absolute() or ".." in candidate.parts:
        raise StandardsError(f"Invalid consumer source path: {source!r}")
    # A linked/app alias would never match the src/app paths in Git's inventory.
    path = root
    for part in candidate.parts:
        path /= part
        if path.is_symlink():
            raise StandardsError(
                f"Invalid consumer source path: {source!r}. "
                "Use the Git path without symlinks."
            )
    if not path.exists():
        raise StandardsError(f"Invalid consumer source path: {source!r}")
    return candidate


@dataclass(frozen=True, slots=True, kw_only=True)
class Configuration:
    """Settings and the Git inventory read for one worktree command."""

    root: Path
    text: str
    data: dict[str, object]
    tool: dict[str, object]
    sources: tuple[Path, ...]
    inventory: tuple[Path, ...]
    dependency_group: str

    @classmethod
    def read(cls, root: Path) -> Configuration:
        path = require_regular(root, PROJECT)
        text = path.read_text(encoding="utf-8", newline="")
        try:
            data = cast(dict[str, object], tomllib.loads(text))
        except tomllib.TOMLDecodeError as exc:
            raise StandardsError(f"pyproject.toml: malformed TOML: {exc}") from exc
        tool = table(data.get("tool", {}), "tool")
        settings = table(
            tool.get("nox-python-standards", {}), "tool.nox-python-standards"
        )
        if set(settings) - {"sources", "dependency-group", "ruff", "docs"}:
            raise StandardsError("Unclassified tool.nox-python-standards setting")
        source_values = settings.get("sources")
        if not strings(source_values) or not source_values:
            raise StandardsError(
                "tool.nox-python-standards.sources: expected nonempty paths"
            )
        sources = tuple(
            _source_path(root, source) for source in cast(list[str], source_values)
        )
        group = settings.get("dependency-group")
        if not isinstance(group, str) or not group:
            raise StandardsError(
                "tool.nox-python-standards.dependency-group is required"
            )
        validate_boundary(tool)
        result = cls(
            root=root,
            text=text,
            data=data,
            tool=tool,
            sources=sources,
            inventory=tuple(files(root)),
            dependency_group=group,
        )
        result.check_discovery()
        return result

    def check_discovery(self) -> None:
        for name in ("ruff.toml", ".ruff.toml", "pyrightconfig.json"):
            if (self.root / name).exists() or (self.root / name).is_symlink():
                raise StandardsError(f"Conflicting native configuration: {name}")
        python_files = scoped_files(
            self.root,
            self.sources,
            inventory=self.inventory,
            suffixes=(".py", ".pyi", ".ipynb"),
        )
        # Check ancestors too: an ignored config can still shadow a tracked source.
        directories = {parent for path in python_files for parent in path.parents}
        for directory in sorted(directories - {Path(".")}):
            for name in ("ruff.toml", ".ruff.toml", "pyproject.toml"):
                relative = directory / name
                path = self.root / relative
                if not path.exists() and not path.is_symlink():
                    continue
                require_regular(self.root, relative)
                if name == "pyproject.toml":
                    try:
                        nested = cast(
                            dict[str, object], tomllib.loads(path.read_text())
                        )
                    except tomllib.TOMLDecodeError as exc:
                        raise StandardsError(
                            f"Cannot inspect {relative}: {exc}"
                        ) from exc
                    if "ruff" not in table(nested.get("tool", {}), str(relative)):
                        continue
                raise StandardsError(
                    f"Conflicting nested Ruff configuration: {relative}"
                )

    def check(self) -> None:
        check_directory_names(self.root, self.inventory)
        problems = shared_diagnostics(self.tool)
        path = self.root / SNAPSHOT
        if (
            not path.is_file()
            or require_regular(self.root, SNAPSHOT).read_bytes()
            != resource("PYTHON_CONVENTIONS.md").encode()
        ):
            problems.append(
                f"{SNAPSHOT}: expected installed conventions; actual missing/drifted"
            )
        if problems:
            raise StandardsError(
                f"nox-py-standards {release_version()} in {self.root}:\n"
                + "\n".join(problems)
                + "\nReview drift, then explicitly run nox-py-standards sync."
            )

    def _repaired_text(self) -> str:
        # Compute the exact permitted result independently of the formatting library.
        expected = deepcopy(self.data)
        repairs: dict[str, object] = {}
        for key, value in policy().items():
            *parents, name = key.split(".")
            current = expected
            for part in ["tool", *parents]:
                current = table(current.setdefault(part, {}), f"tool.{key}")
            if not same(current.get(name), value):
                current[name] = value
                repairs[key] = value
        if not repairs:
            return self.text

        source = self.text.replace("\r\n", "\n")
        crlf = source != self.text
        if crlf and self.text.count("\r\n") != source.count("\n"):
            raise StandardsError(
                f"{PROJECT}: mixed line endings. Choose LF or CRLF before syncing."
            )
        guidance = (
            f"{PROJECT}: cannot safely repair this TOML layout. "
            "Write dotted keys in explicit sections. For example, move "
            "lint.select from [tool.ruff] to select under [tool.ruff.lint]. "
            "Expand inline tables and declare parent tables before children "
            "(for example, [tool.ruff] before [tool.ruff.lint])."
        )
        try:
            document = tomlkit.parse(source)
            if document.as_string() != source:
                raise StandardsError(guidance)
            for key, value in repairs.items():
                _set_shared(document, key, value)
            rendered = document.as_string()
            proposed = tomllib.loads(rendered)
        except (TOMLKitError, ValueError) as exc:
            raise StandardsError(f"{guidance} {exc}") from exc
        if not same(expected, proposed):
            raise StandardsError(guidance)
        return rendered.replace("\n", "\r\n") if crlf else rendered

    def sync(self) -> None:
        rendered = self._repaired_text()
        changes: dict[Path, tuple[bytes, int]] = {}
        for relative, contents in (
            (PROJECT, rendered.encode()),
            (SNAPSHOT, resource("PYTHON_CONVENTIONS.md").encode()),
        ):
            path = self.root / relative
            mode = regular_file_mode(self.root, relative)
            existing_bytes = path.read_bytes() if mode is not None else None
            if existing_bytes == contents:
                continue
            if relative == PROJECT and existing_bytes != self.text.encode():
                raise StandardsError(
                    f"{PROJECT} changed during sync. Review and retry."
                )
            changes[path] = (contents, mode if mode is not None else 0o644)
        replace_files(changes)
