# tools/detect_release.py
from __future__ import annotations

import re
import subprocess
import sys
import tomllib

from packaging.version import InvalidVersion, Version


def project_version(commit: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit("Expected a full Git commit SHA")
    try:
        content = subprocess.check_output(["git", "show", f"{commit}:pyproject.toml"])
        project = tomllib.loads(content.decode("utf-8"))["project"]
    except (subprocess.CalledProcessError, KeyError, ValueError) as exc:
        raise SystemExit(f"Cannot read project metadata at {commit}") from exc
    if project.get("name") != "nox-py-standards":
        raise SystemExit("Package renames require an explicit release change")
    version = project.get("version")
    if not isinstance(version, str):
        raise SystemExit("Missing or invalid package version")
    try:
        normalized = str(Version(version))
    except InvalidVersion as exc:
        raise SystemExit(f"Invalid package version: {version!r}") from exc
    if version != normalized:
        raise SystemExit(f"Use the normalized package version {normalized!r}")
    return version


def main(before: str, after: str) -> None:
    previous = project_version(before)
    current = project_version(after)
    if previous == current:
        sys.stderr.write("Package version unchanged; no release\n")
        return
    tag = f"v{current}"
    subprocess.run(["git", "check-ref-format", f"refs/tags/{tag}"], check=True)
    sys.stdout.write(f"tag={tag}\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
