# src/nox_python_standards/repository.py
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unicodedata


class StandardsError(RuntimeError):
    """An actionable configuration or tool contract failure."""


IGNORED_DIRS = frozenset(
    {
        ".eggs",
        ".git",
        ".mypy_cache",
        ".nox",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
        "node_modules",
        "site-packages",
        "third_party",
        "venv",
        "vendor",
    }
)


def git(root: Path, *arguments: str) -> bytes:
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), *arguments], stderr=subprocess.PIPE
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise StandardsError(f"Git failed in {root}: {arguments!r}") from exc


def project_root(explicit: Path | None) -> Path:
    location = Path.cwd() if explicit is None else explicit.resolve()
    # The last LF terminates Git's record. Even a preceding LF can be filename data.
    record = git(location, "rev-parse", "--show-toplevel")
    root = Path(os.fsdecode(record.removesuffix(b"\n"))).resolve()
    if explicit is not None and root != location:
        raise StandardsError("--root must name the consumer Git root")
    return root


def ignored(path: Path) -> bool:
    return any(
        part in IGNORED_DIRS or part.endswith((".egg-info", ".dist-info"))
        for part in path.parts[:-1]
    )


def _inventory_paths(output: bytes) -> set[Path]:
    paths = (Path(os.fsdecode(name)) for name in output.split(b"\0") if name)
    return {path for path in paths if not ignored(path)}


def files(root: Path) -> list[Path]:
    """Git supplies tracked and relevant untracked files without crawling vendors."""
    output = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted(_inventory_paths(output))


def check_directory_names(root: Path, inventory: tuple[Path, ...]) -> None:
    offenders = {
        directory
        for path in inventory
        for directory in path.parents
        if directory.name != directory.name.strip()
    }
    if root.name != root.name.strip():
        offenders.add(root)
    if offenders:
        raise StandardsError(
            "\n".join(
                f"Directory {path.as_posix()!r} has leading or trailing whitespace."
                for path in sorted(offenders)
            )
        )


def _spelling_key(name: str) -> str:
    return unicodedata.normalize("NFC", name.casefold())


def _check_variant(
    root: Path,
    name: str,
    recorded: str,
    *,
    ignore_case: bool,
    listings: dict[Path, set[str]],
) -> None:
    # At the first differing component, two listed names are separate entries
    # even if a symlink or hard link makes samefile() report one target.
    parent = Path(os.path.commonpath((name, recorded)))
    if parent not in listings:
        listings[parent] = set(os.listdir(root / parent))
    index = len(parent.parts)
    if {Path(name).parts[index], Path(recorded).parts[index]} <= listings[parent]:
        return

    try:
        if not (root / name).samefile(root / recorded):
            return  # Distinct case-sensitive siblings.
    except FileNotFoundError:
        # With ignoreCase a case-only rename can leave just the old path
        # in the index and hide the new one from untracked file discovery.
        if not ignore_case:
            return
    raise StandardsError(
        f"Consumer source {name!r} differs from Git spelling {recorded!r}. "
        "Align sources with the Git index, staging any case-only rename."
    )


def _check_source_spellings(
    root: Path,
    sources: tuple[Path, ...],
    inventory: tuple[Path, ...],
    *,
    ignore_case: bool,
) -> None:
    # Index only prefixes at configured depths. Many files may share one
    # directory, and many explicit sources may share the same depth.
    names = [source.as_posix() for source in sources if source.parts]
    depths = {len(source.parts) for source in sources if source.parts}
    spellings: dict[str, set[str]] = {_spelling_key(name): set() for name in names}
    for path in inventory:
        for depth in depths:
            if len(path.parts) < depth:
                continue
            prefix = "/".join(path.parts[:depth])
            variants = spellings.get(_spelling_key(prefix))
            if variants is not None:
                variants.add(prefix)
    listings: dict[Path, set[str]] = {}
    for name in names:
        for recorded in sorted(spellings[_spelling_key(name)] - {name}):
            _check_variant(
                root, name, recorded, ignore_case=ignore_case, listings=listings
            )


def _worktree_spellings(root: Path, inventory: tuple[Path, ...]) -> set[Path]:
    # A rename below a declared directory can also be hidden by ignoreCase.
    # An exact-case listing can change ignore patterns, so only supplement
    # names already in the normal inventory.
    output = git(
        root,
        "-c",
        "core.ignoreCase=false",
        "ls-files",
        "-z",
        "--others",
        "--exclude-standard",
    )
    candidates = _inventory_paths(output).difference(inventory)
    if not candidates:
        return set()
    known = {_spelling_key(path.as_posix()) for path in inventory}
    return {path for path in candidates if _spelling_key(path.as_posix()) in known}


def scoped_files(
    root: Path,
    sources: tuple[Path, ...],
    *,
    inventory: tuple[Path, ...],
    suffixes: tuple[str, ...],
) -> list[Path]:
    """Explicit Git files are inputs even when directory discovery skips them."""
    ignore_case = (
        git(root, "config", "--bool", "--default=false", "core.ignoreCase") == b"true\n"
    )
    _check_source_spellings(root, sources, inventory, ignore_case=ignore_case)
    if ignore_case:
        inventory += tuple(sorted(_worktree_spellings(root, inventory)))
    declared = set(sources)
    return [
        path
        for path in inventory
        if path in declared
        or (path.name.endswith(suffixes) and not declared.isdisjoint(path.parents))
    ]


def regular_file_mode(root: Path, relative: Path) -> int | None:
    """Return None for a missing file, rejecting links and invalid ancestors."""
    path = root
    destination = root / relative
    for part in relative.parts:
        path /= part
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(mode):
            raise StandardsError(f"Refusing symlink path: {relative}")
        if path == destination:
            if not stat.S_ISREG(mode):
                raise StandardsError(f"Expected regular file: {relative}")
            return stat.S_IMODE(mode)
        if not stat.S_ISDIR(mode):
            raise StandardsError(f"Expected directory {path} for {relative}")
    raise StandardsError(f"Expected regular file: {relative}")


def require_regular(root: Path, relative: Path) -> Path:
    if regular_file_mode(root, relative) is None:
        raise StandardsError(f"Expected regular file: {relative}")
    return root / relative


def replace_files(changes: dict[Path, tuple[bytes, int]]) -> None:
    """Finish all fallible staging before the first per-file atomic replacement."""
    with ExitStack() as cleanup:
        staged: dict[Path, Path] = {}
        for path, (contents, mode) in changes.items():
            try:
                path.parent.mkdir(exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    dir=path.parent, prefix=f".{path.name}.", delete=False
                ) as output:
                    temporary = Path(output.name)
                    cleanup.callback(temporary.unlink, missing_ok=True)
                    output.write(contents)
                    output.flush()
                    os.fchmod(output.fileno(), mode)
                staged[path] = temporary
            except OSError as exc:
                raise StandardsError(f"Cannot stage {path}: {exc}") from exc

        for path, temporary in staged.items():
            try:
                temporary.replace(path)
            except OSError as exc:
                raise StandardsError(
                    f"Cannot replace {path}: {exc}. Check the diff and retry sync."
                ) from exc
