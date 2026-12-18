# src/nox_python_standards/repository.py
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import stat
import subprocess
import tempfile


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
        "lib",
        "libs",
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


def files(root: Path) -> list[Path]:
    """Git supplies tracked and relevant untracked files without crawling vendors."""
    output = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths = (Path(os.fsdecode(name)) for name in output.split(b"\0") if name)
    return sorted({path for path in paths if not ignored(path)})


def in_scope(path: Path, sources: tuple[Path, ...]) -> bool:
    return any(path == source or source in path.parents for source in sources)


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
