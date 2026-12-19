# nox-py-standards

Shared Noxala Python settings, checked against complete local `pyproject.toml`
files. Each repository owns its Makefile, hooks, CI and native tool commands.

From 0.4.2, the distribution is named `nox-py-standards`, matching its GitHub
repository and CLI. Published files use the `nox_py_standards` prefix. The Python
import namespace remains `nox_python_standards`, and configuration continues to
use `[tool.nox-python-standards]`. Replace the old dependency name when upgrading;
existing release tags and artifacts are not renamed or overwritten.

## Install and adopt

Use the Python/uv versions in [pyproject.toml](pyproject.toml), Git, and Node.js
on PATH for `check`.

Configure authenticated access to the private registry (see [publishing](#publishing)),
then add development dependencies with an exact version and the
[approved tool versions](src/nox_python_standards/resources/versions.json):

```toml
[dependency-groups]
dev = [
    "nox-py-standards==0.4.3",
    "ruff==0.15.14",
    "pyright==1.1.411",
]

[tool.nox-python-standards]
sources = ["."]
dependency-group = "dev"

[tool.nox-python-standards.ruff]
authorized_version = "v0.15.14"  # manual approval
```

Keep local path/exclusion/import settings. Lock and install dependencies, run
`uv run nox-py-standards sync`, then review and commit the config, lockfile and
`.noxala/PYTHON_CONVENTIONS.md`. Root agent instructions should require that
snapshot before Python edits and state repository-specific rules.

For upgrades, review the release, update pins/lockfile, install, and explicitly
sync. Ruff version changes require separate manual approval.

## Check and sync

- **`check`** verifies shared settings, ownership, conventions, config discovery,
  exact tool pins, manual Ruff approval and active tool versions. It is read-only;
  tool calls are limited to `--version` probes. Each probe has a ten-second timeout.
- **`sync`** adopts shared settings and conventions, preserving local settings,
  comments, dependency pins, lockfiles and approval. It needs no Ruff/Pyright
  installation. Invalid TOML, unclassified overrides and competing configs block
  writes. A second sync leaves both files byte-identical.

Run from any consumer subdirectory, or use `nox-py-standards --root /repo check`.
An explicit root must be the Git worktree root. Both commands and `nox-docs-check`
preserve the exact Git path, including trailing whitespace. Quote paths in the
shell. `python -m nox_python_standards` exposes the same commands. Neither command
installs dependencies. Repositories control their normal tool execution and
environment.

From 0.1: `config check/sync` becomes `check/sync`; other commands are removed.
`check` no longer runs source lint, formatting, headers, typing or tests.

### Offline version checks

Use the locked Python Pyright wheel in a standard Linux or macOS virtual
environment and install Node.js on PATH. The check uses the first Ruff, Pyright
and Node on the caller's PATH. For example, if `../bin` supplies Node when you
run from `src/`, the Pyright process still sees that same directory when it
starts at the Git root. The same rule applies with `--root`.

Suppose the project pins Pyright 1.1.411 but PATH selects 1.1.410. Even if
1.1.411 is cached, the check reports the installed launcher's version and
fails. The probe ignores forced version and Pylance overrides, suppresses
update checks and uses only the wheel's bundled JavaScript. Before startup,
it checks for Node and the bundle matching the selected launcher's Python
version and build. For example, free-threaded Python 3.14 needs the bundle
under `lib/python3.14t/`. A leftover bundle under `lib/python3.14/` or
`lib/python3.13/` cannot satisfy this check.
No npm installation, nodeenv setup or cache download is needed or attempted.
Fix PATH or reinstall the locked development tools before retrying.

This guarantee assumes the standard wheel launcher and a working Node
executable. Custom wrappers that install tools or change PATH are outside
the contract. The probe clears `PYTHONPATH`, `NODE_OPTIONS` and `NODE_V8_COVERAGE`
in its child processes. For example, running with `--root` cannot redirect a
relative Node preload or coverage directory into the checkout. Run native
Pyright separately to check types and verify which files it analyzes.

### What happens during sync

If only `.noxala/PYTHON_CONVENTIONS.md` has drifted, sync leaves the original
`pyproject.toml` bytes alone. For a TOML repair it keeps LF or CRLF endings and
checks the rendered values against the original document with only the shared
settings updated.

- Leave comments above a shared array or after its closing bracket. If a changed
  array has comments inside it, move them above the setting before retrying.
  A `#` inside a string such as `"import re  # noqa: F401"` is part of the value
  and does not block replacement.
- If sync cannot safely repair dotted keys, move them into explicit sections.
  For example, change `lint.select = ["E"]` under `[tool.ruff]` to `select = ["E"]`
  under `[tool.ruff.lint]` and retry.
- Sync can update existing inline fields. To add missing fields, expand an inline
  table such as `ruff = { target-version = "py314" }` under `[tool]` into a
  `[tool.ruff]` section with `target-version = "py314"` on its own line. If the
  editor cannot preserve a child-first layout, declare the parent first.
- A repair of a file with mixed LF and CRLF endings requires choosing one style
  first. A matching file needs no conversion.

For example, suppose both files have drifted and `.noxala` is read-only. Sync
checks both destinations and their parent directories, reads the existing files
and stages each change in its destination directory. If either file cannot be
validated, read, written to a temporary file or closed, both originals remain
intact. A matching snapshot only needs read access. Sync creates a missing
`.noxala` directory as needed and refuses symlinks and non-regular destinations.

Each replacement is atomic and keeps the existing file mode. The two replacements
are separate. If the second replacement fails after the first succeeds, review
the diff, resolve the error and rerun sync. Avoid concurrent edits during sync.

## Documentation checks

The same distribution also ships `nox-docs-check`, a separate read-only command
for documentation links, guidance budgets, catalogs, metadata, and task routers.
Repositories declare their own rules under `[tool.nox-python-standards.docs]`.
See [configuration and adoption](docs/DOCUMENTATION_CHECKS.md). It does not change
the `nox-py-standards check/sync` command contract or run consumer tools.
Complete [compact](docs/examples/compact.toml) and
[progressive-disclosure](docs/examples/progressive.toml) policy examples are tested
in CI; adapt them explicitly to the consuming repository.

Release 0.4.3 enables Ruff `PLC0415` (`import-outside-top-level`) in the shared
policy. Consumer adoption flags imports inside functions and other blocks.

## Explain design decisions with worked examples

State the rule, walk through a familiar example, then show the consequence that
explains why the rule exists. For a tool contract, identify who owns the decision,
what the command observes or changes, and what a contributor will see. Keep examples
that explain why two similar commands exist.

1. A maintainer upgrades a consumer to a release with a changed shared setting. Its
   checked-in configuration still has the old value.
2. CI runs `check`. It reports the drift and leaves the working tree intact.
3. The maintainer runs `sync` explicitly and reviews the resulting diff. Keeping
   detection separate from adoption makes the policy change visible in review.

[Check and sync](#check-and-sync)

## Native fix policy

Checked Ruff settings enforce its exact version and approve PT007 via
`extend-safe-fixes = ["PT007"]`. Other unsafe fixes remain disabled.

For a repository with one policy, pass the checked root configuration to both
the formatter and the linter. For example, a consumer targeting Python 3.14
with sources in `src` and `test` and vendored code under `src/vendor` keeps
these local settings alongside its pins, manual approval and shared settings.

```toml
[tool.nox-python-standards]
sources = ["src", "test"]
dependency-group = "dev"

[tool.ruff]
target-version = "py314"
extend-exclude = ["vendor"]
```

Set the target to the Python version the consumer supports so the formatter
and linter use it even without `requires-python`. Run from the Git root.

```make
ruff:
	uv run --locked nox-py-standards check
	uv run --locked ruff format --config pyproject.toml src test
	uv run --locked ruff check --config pyproject.toml --fix src test
	uv run --locked ruff format --config pyproject.toml src test
```

Suppose `src/lib/ruff.toml` promotes RUF015 to a safe fix. With automatic
discovery, Ruff can rewrite `list(xs)[0]` to `next(iter(xs))`, changing the
exception for empty input from `IndexError` to `StopIteration`. The standards
check blocks the recipe and names the conflict. Even if run separately, the
explicit root command reports RUF015 and leaves that expression alone. Remove
the conflicting configuration and repeat the recipe until stable. Review CLI
overrides and use the same configuration and paths in CI.

## Configuration ownership

| Authority | Owns |
| --- | --- |
| [policy.json](src/nox_python_standards/resources/policy.json) | Shared settings |
| [ownership.json](src/nox_python_standards/resources/ownership.json) | Local keys and types |
| [versions.json](src/nox_python_standards/resources/versions.json) | Exact Ruff/Pyright versions |

Shared values must match exactly, even when native defaults agree. Paths,
exclusions, import classification and approved test exceptions stay local; Tach
owns generated first-party lists. Unrelated tables are preserved.

Unclassified overrides, inheritance, root `ruff.toml`, `.ruff.toml` or
`pyrightconfig.json`, and nested Ruff configs affecting scoped Git sources fail.
Write `select` in `[tool.ruff.lint]`. Quoting the whole key as `"lint.select"`
under `[tool.ruff]` creates a single unknown name. Keep file globs such as
`"test/**/*.py"` quoted in the per-file table.

### Source scope

Declare existing, nonblank, Git-root-relative paths in `sources`. Use `"."`
for the whole checkout. Both commands reject symlinks anywhere in a configured
source path. If `linked` points to `src`, use `src/app` instead of `linked/app`.
Match the spelling in `git ls-files`. If Git records `src/App/first.py`, a
case-insensitive checkout can open `src/app` but the standards gate requires
`src/App`. Stage any intended case-only rename so Git records it too. On a
case-sensitive filesystem, separate directory entries stay independent even
when they share a target. For example, an unselected `src/App` symlink to
`src/app` leaves `sources = ["src/app"]` valid. Selecting the symlink itself
still fails. Two hard-linked files can also be selected by their own names.

Directory sources cover `.py`, `.pyi` and `.ipynb` files. Ruff also accepts
individual files such as the extensionless script `tools/rebuild`. List that
file explicitly in `sources` if you pass it directly to Ruff. For either form,
both commands check tracked and nonignored untracked files in the Git inventory.
They inspect each ancestor for `ruff.toml`, `.ruff.toml` or a
`pyproject.toml` with Ruff settings. Even a Git-ignored configuration can
change how Ruff treats a tracked file. Ordinary `lib` and `libs` directories
participate in both source discovery and documentation selection.

Keep native paths and exclusions aligned with the
[Git inventory](src/nox_python_standards/repository.py). It skips vendor,
virtual environment and build directories. Exclude those directories from
Ruff where needed and keep its inputs within `sources`. Inspect the files
with `uv run --locked ruff check --config pyproject.toml --show-files src test`.
The standards check does not evaluate Ruff's globs or verify native coverage.

Policy originated in [COMO](https://github.com/noxala/como/tree/da28acec147d114270ba4524f51a47a5afb2515e);
this package has no consumer dependency.

## CI and package development

Consumers run `uv run --locked nox-py-standards check` after locked installation,
before generators/fixes, and first in local pre-commit/pre-push hooks. Require
the gate unconditionally, then run repository checks. Never auto-sync in CI.

For code or packaging changes here:

```sh
uv sync --locked
uv run --locked nox-py-standards check
uv run --locked nox-docs-check
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked pyright --threads 4
uv run --locked pytest
uv run --locked python tools/verify_distribution.py
```

[CI](.github/workflows/ci.yml) runs on Linux/macOS. Distribution verification
checks the wheel and sdist metadata against `pyproject.toml`, verifies the wheel
generator matches the setuptools pin and requires a byte-identical wheel when
rebuilt from the sdist. It checks both commands' exact `--version` output in each
non-editable installation and exercises sync without tools and check with
missing/present tools.

Require `ci-gate` before merging. On pull requests it requires both quality jobs
and the [read-only release detector](.github/workflows/detect-release.yml).
The detector compares the base commit to the proposed merge. A change to the
description alone leaves its tag output empty. A version change selects the tag
for the proposed commit. Neither case can create tags, dispatch a workflow or
publish from the PR.

## Publishing

Licensed under [0BSD](LICENSE). Releases publish wheels and sdists to the private
Google Artifact Registry `noxala-org-python` in `us-central1`, project
`prj-noxala-org-bootstrap-e7b2`. No PyPI upload or stored publishing secret is used.

Before the first upload, extend and apply the organization
[registry access contract](https://github.com/noxala/gcp-infrastructure/blob/master/docs/PYTHON_PACKAGES.md)
to admit this repository's immutable numeric identity, caller
`noxala/nox-py-standards/.github/workflows/publish.yml`, and reusable publisher
`noxala/nox-py-standards/.github/workflows/publish-python.yml@refs/heads/master`.
The existing cloud policy admits only `nox-py-common`; these workflows alone do
not grant access. Local installation and consumer CI also need reviewed reader
access and a resolver-scoped private index; keep public dependencies on PyPI.

Merging a change to `[project].version` in `pyproject.toml` into `master`
automatically creates `v<version>` at that exact commit and starts the existing
release publisher. No separate release approval, personal token or stored key is
needed. Other metadata edits do not trigger a release. The publisher runs its full
checks before uploading to Artifact Registry. Each version-bump push is retained;
rerun its **Automatic package release** run to retry a failed dispatch. Existing
tags must resolve to the same commit and are never moved. Existing draft releases
fail for explicit reconciliation. An unchanged version creates no release.

### Test a release change

PRs and automatic releases use uv 0.13.6 and Python 3.14.10 with the locked
`release` dependency group. The [detector](tools/detect_release.py) reads Git
objects, so use committed changes for a local rehearsal. From a temporary clone,
update `project.version` and the installation example, run `uv lock`, commit
locally and run the [full checks](#ci-and-package-development). Leave test
expectations unchanged. These commands compare the two commits without publishing.

```sh
uv python install 3.14.10
uv run --locked --isolated --only-group release --python 3.14.10 \
  python tools/detect_release.py "$(git rev-parse HEAD^)" "$(git rev-parse HEAD)"
```

Expect `tag=v<version>` for a bump. Use a normalized Python package version.
A rename, invalid version or missing input fails the check.

### Publish and retry

For the actual release, merge the reviewed version, example and lockfile through
the required checks. [Release assets](.github/workflows/publish.yml)
calls the [private publisher](.github/workflows/publish-python.yml) from protected
`master`. It resolves the exact tagged commit, requires merged source and a matching
package name/version, reruns Linux/macOS quality checks, then builds distributions.
Only after validation does it authenticate through Google workload federation and
upload. It also attaches the wheel, sdist and `SHA256SUMS` to the GitHub release.

Future releases pin `setuptools==84.2.1` in `[build-system].requires`. uv builds
in isolation, so the development lockfile alone cannot fix the wheel generator.
A different generator can change the wheel digest even when the package code
is identical. When changing the builder, run the publisher's **Build wheel and
source distribution** step on Linux in two clean checkouts of the same commit
with the pinned uv and Python. Compare the wheel, normalized sdist and
`SHA256SUMS` byte for byte before merging. Older tags retain their own build
requirements.

The `v0.4.3` release assets are `nox_py_standards-0.4.3-py3-none-any.whl` and
`nox_py_standards-0.4.3.tar.gz`. For an existing tag of the renamed distribution, run
**Actions → Release assets → Run workflow** from `master` with that tag. Select
`registry-only` to retain existing GitHub assets, including immutable releases.
The rebuilt wheel must match any existing wheel asset. Source archive timestamps,
ownership and gzip metadata are normalized for reproducible retries. Matching
registry files are skipped; different bytes fail without overwriting anything.

Tags before 0.4.2 contain the old distribution name and are rejected by the renamed
publisher. Publish the new release instead of moving old tags or renaming old files.

Verify a successful live upload and authenticated consumer installs before making
the repository private or deleting existing PyPI releases. Existing consumers
and lockfiles must be migrated separately; this change does not update them.
