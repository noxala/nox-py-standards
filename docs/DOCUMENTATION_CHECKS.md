# Documentation checks

`nox-docs-check` is a separate, read-only command shipped in the
`nox-py-standards` distribution. The `nox-py-standards` command exposes
only `check` and `sync`. Repositories own their Makefiles, hooks, CI, and generated
architecture reports.

Complete policy fragments are available for a [compact repository](examples/compact.toml)
and a [progressive-disclosure layout](examples/progressive.toml) like COMO's. Tests
exercise these exact files, including weakened navigation, catalog, workflow, and
root-link cases. They are included with the source distribution. Copy the docs
policy into the consuming `pyproject.toml` and adapt its paths, columns, full status
values, budgets, and entry-point patterns. These examples are documentation;
installation and `sync` do not adopt them automatically.

## Adoption

Pin a published standards release and configure checks in the consumer's
`pyproject.toml`:

```toml
[tool.nox-python-standards.docs]
include = ["**/AGENTS.md", "README.md", "docs/**/*.md", ".noxala/*.md"]
exclude = ["docs/generated/**"]
required = ["AGENTS.md", "README.md"]

[[tool.nox-python-standards.docs.budgets]]
include = ["AGENTS.md"]
max-words = 450
```

Run `uv run --locked nox-docs-check` from any consumer subdirectory, or pass
`--root /absolute/repo` to select its Git root. `python -m
nox_python_standards.docs_cli` exposes the same command; `--version` reports the
installed standards release. Exit status is zero on success and one for invalid
configuration, missing files, or documentation failures. Argument errors use
argparse's exit status two.

The command reads repository files and Git's file inventory. It does not import
consumer modules, probe Ruff/Pyright, run generators, fetch URLs, install tools, or
modify files. `nox-py-standards sync` preserves local documentation policy and does
not adopt documentation rules automatically. Add the command to the repository's
existing `docs-check` target and unconditional CI checks.

## File selection and links

`include` is required and nonempty; `exclude` defaults to empty. Patterns use
repository-relative, case-sensitive pathlib glob matching: `*` matches within one
path component, while `**` spans zero or more components. `**/AGENTS.md` therefore
includes the root guide and scoped guides. Git supplies tracked and nonignored
untracked files; standard build, virtual-environment, and vendor directories are
excluded by the shared [repository inventory](../src/nox_python_standards/repository.py).
An empty document selection fails. Missing tracked documents also fail.

Each selected document is checked for local links, missing targets, paths leaving
the repository, and Markdown heading fragments. Supported navigation syntax is
`[Guide](guide.md#details)`, `[Guide][route]`, and `[route][]`, with single-line
reference definitions such as `[route]: guide.md#details "Optional title"`. Start
a definition at the beginning of a document, after a blank line or an ATX heading
such as `## Routes`, or immediately after another definition. For example, leave
a blank line between `[Guide][route]` and its definition so the definition can
resolve both the paragraph link and any references in table cells.

Labels may span lines within a paragraph, including inside a list item or
blockquote, and contain inline code. Reference labels ignore case and normalize
whitespace. A label can use escaped brackets, as in `[Sync][cmd\[1\]]` with
`[cmd\[1\]]: commands.md`. A table link stays within its cell, including in tables
inside lists or blockquotes. Navigation uses the columns declared by the header.
Configured catalog and router rules check each row's full width.
For an inline link, whitespace around the destination and before its closing
parenthesis may include line breaks within the same paragraph. The first valid
reference definition wins. An unused definition contributes no route and its
target is ignored. A used undefined reference reports `undefined link reference`.
An invalid destination reports a malformed link. A single-line title in single
quotes, double quotes, or parentheses needs whitespace after the destination.
Local image destinations are checked for broken links.

Backtick code spans (including multiline spans), backtick or tilde fenced blocks,
HTML comments, and escaped opening brackets cannot supply reading routes.
Fence closers must use the opening character, at least its run length, and no
trailing text. A fence or block comment inside a list item or blockquote ends
when that item or quote ends. For example, a link in the next quoted list item
is checked as prose even when the previous item's code fence has no closer.
Code examples and unused definitions cannot satisfy catalog coverage.
If an older policy relied on a definition alone, add `[Guide][route]` or an inline
link in the catalog or its cataloged subtree README.

Heading anchors use the visible text of an ATX heading. For example,
`## Setup & _usage_` renders as “Setup & usage” and a reader reaches it with
`[Setup](guide.md#setup--usage)`. The spaces on either side of the ampersand
produce two hyphens. A heading such as `## [Sync][command]` uses `#sync` when
`[command]` resolves to a reference definition. Literal underscores in headings
such as `## python_tools` stay in the fragment. Repeated anchors get unique
suffixes such as `#details-1`.

Escaped brackets are literal text. For example, `## \[CLI\][Sync](cmd.md)` uses
`#clisync`. Spaces inside code spans stay distinct, so `` ## Run `one  two` ``
uses `#run-one--two`. Spaces on either side of an inline comment also remain
separate. Literal underscores in angle-bracket autolinks remain part of the
heading text.

Link destinations accept backslash escapes for ASCII punctuation. For example,
`[Read](guide\[1\].md)` links to `guide[1].md`. The checker resolves these
escapes before separating the path, query, and fragment. A `\#` still starts
a fragment, so use `guide%23details.md` to link to a filename containing a hash.
Markdown escapes apply only to links in documents. TOML navigation targets use
TOML syntax. Paths and fragments are split before percent decoding. Percent escapes
must encode UTF-8 without a NUL byte. External schemes, network URLs, and site-root
URLs are skipped. Brackets and parentheses inside external angle-bracket
autolinks are part of the URL. Heading fragments are checked on Markdown targets.

Use top-level single-line reference definitions, fenced examples, ATX headings,
and explicit Markdown links for guidance routes. Shortcut references (`[route]`),
nested bracket labels, unescaped parentheses inside bare local destinations,
multiline definitions, definitions in lists or block quotes, indented code blocks,
and HTML navigation are outside the supported subset.

`required` lists literal files or directories that must exist within the repository.
Configuration paths cannot be absolute or contain `..`. Read documents must be
regular files without symlink components. All policy tables reject unknown keys.
Configured catalog, router, and navigation source documents always receive link
validation, even outside `include` or inside `exclude`. Their own links define
the policy's reading routes. Other documents retain the explicit file selection.

## Budgets

Each `budgets` rule has its own nonempty `include`, optional `exclude`, and at least
one positive integer limit: `max-bytes` or `max-words`. Both may be set. Limits apply
to the complete original file, including code examples; word counts use whitespace
splitting. A byte budget measures UTF-8 file bytes. Every budget rule must select at
least one file. Top-level exclusions affect link checking only, so budget selection
remains explicit.

## Required navigation

```toml
[[tool.nox-python-standards.docs.navigation]]
path = "AGENTS.md"
targets = ["ARCHITECTURE.md#task-router", "docs/README.md"]
```

Each optional rule requires a rendered local link from `path` to every configured
target. Both settings use repository-root-relative paths; actual Markdown link
destinations still resolve relative to the source document. Targets must name
existing `.md` files. Percent-encoded paths/fragments are decoded. A configured
fragment requires that exact heading route; omitting it accepts a link to the
document or any valid heading in it. Missing targets or headings fail even if the
required route has not yet been written.

Inline, explicit-reference, and collapsed-reference links count. External links,
images, code examples, unused reference definitions, and prose routes do not.
For example, deleting a route reports `AGENTS.md requires a navigation link to
ARCHITECTURE.md#task-router`. Checking a route verifies target existence and its
heading, but full target-body validation still depends on content selection.
Empty target lists and malformed paths fail configuration validation.

## Catalogs

```toml
[[tool.nox-python-standards.docs.catalogs]]
path = "docs/README.md"
include = ["docs/**/*.md", "*.md"]
exclude = ["AGENTS.md", "README.md", "ARCHITECTURE.md", "docs/generated/**"]
require-content-check = true  # optional; default false
```

Every selected document except the catalog itself needs a local Markdown link
from `path` or from a sibling `README.md` linked directly by the catalog.
An image cannot index a document, including in a subtree README. Catalog rules
use their own selection, independent of top-level exclusions. Historical ADR bodies
can therefore remain cataloged while their old links are excluded from content checks.
The catalog must exist; this rule does not generate or repair it.

With `require-content-check = true`, every catalog-selected document must receive
link validation or match a top-level `docs.exclude` pattern. This detects maintained
guides omitted from `docs.include`. The diagnostic names the document and catalog
and asks for inclusion or an explicit exemption. Catalog rules with this option
must select at least one member besides the catalog itself. Catalog discovery and
content validation remain independent: excluding an ADR body from content checking
does not remove its discovery requirement.

For a COMO-style policy, start with broader root coverage and explicit historical
exclusions, then add the catalog, navigation, and router rules shown here:

```toml
[tool.nox-python-standards.docs]
include = ["**/AGENTS.md", "*.md", "docs/**/*.md", ".noxala/*.md"]
exclude = ["docs/generated/**", "docs/adr/[0-9]*.md"]
required = ["AGENTS.md", "README.md", "ARCHITECTURE.md", "docs/README.md"]
```

The immediate consumer fix for a cataloged `CONTRIBUTING.md` is adding `*.md` to
top-level content selection. Its broken links are then checked. The coverage option
prevents future root guides from falling through the same gap; it does not silently
change consumer selections. Generated-report freshness stays consumer-owned.

### Catalog tables

Table semantics are optional. Add one or more `catalogs.tables` rules to a catalog
that needs document-selection metadata:

```toml
[[tool.nox-python-standards.docs.catalogs.tables]]
columns = ["Document", "Status", "Read when", "Authority"]
document-column = "Document"
path-columns = ["Authority"]  # optional

[tool.nox-python-standards.docs.catalogs.tables.accepted-values]
Status = [
    "Current",
    "Planned (not implemented)",
    "Generated (projection only)",
    "Decision history",
]
```

Each rule checks every pipe table in its scope. Omitting `section` checks all
tables in the catalog, including tables under different category headings. Setting
`section = "Architecture"` limits a rule to that exact level-two section, including
its subsections. Use separate section rules when categories have different columns
or source-path requirements. For example, current architecture entries may require
source paths while a decision-history table uses a prose authority description.
All configured sections must exist and contain at least one table.

Tables must have the exact configured header and at least one document row.
`required-columns` defaults to every configured column; set it explicitly to permit
empty optional cells. An empty list permits empty cells except where document-link,
path, or accepted-value rules independently require content. `document-column`
always requires a real local Markdown document link in each row. Link destinations
resolve from the catalog, and reference definitions may live elsewhere in it.
Images, directories, source-file links, code examples, and prose do not substitute.

Optional `path-columns` require existing repository paths in backticks in every
named cell, using the metadata path conventions below. Files and directories are
accepted, and `file.py::symbol` resolves at file level. `accepted-values` maps any
configured column to its accepted full cell values, after trimming outer whitespace.
Matching is case- and formatting-sensitive. Qualifiers are preserved: `Planned`
does not match `Planned (not implemented)`. Status vocabulary and all column names
belong to the consumer; the checker supplies no default status meanings.

With table rules enabled, catalog discovery uses links in the document columns of
the checked tables. A selected member cannot bypass metadata by moving its link
into an ordinary list or another cell. Indirection through a cataloged subtree
README still works; table rules apply to that README only if it has its own catalog
rule. Without `tables`, a simple link-list catalog retains its original behavior.

Missing columns, empty required cells, absent document links, invalid paths, and
unsupported values identify the catalog, optional section, table, row, and column
where applicable. Table and row numbers start at 1 within the rule's scope. Missing
tables and empty tables fail explicitly. Unknown or duplicate column references,
empty table-rule arrays, and malformed accepted-value settings fail configuration
validation. A header and its delimiter row each need a pipe. Configured table
rules require at least three hyphens per delimiter cell, with optional alignment
colons. Link discovery follows rendered tables with shorter delimiters as well.
Catalog and router rules check every rendered table in scope. For example, if
a second table uses `Task | See` above `-- | --` when the rule requires
`Task | Read`, the checker reports both the expected columns and the minimum
delimiter length. A matching header also triggers a diagnostic when its
delimiter is missing or malformed.
Outer pipes are optional for multi-column lines. A body line without a pipe has
one cell. A numbered list after a rendered table starts a separate block.
Leave a blank line between a table and surrounding prose to make its boundary
clear. Cells are single-line. Pipes inside cells, including escaped
pipes and pipes in code spans, are outside the supported table subset. Fenced,
commented, and inline-code table examples cannot supply rows.

## Metadata and source paths

```toml
[[tool.nox-python-standards.docs.metadata]]
include = ["docs/workflows/**/*.md"]
exclude = ["**/README.md"]
fields = ["Status", "Read when", "Authority"]
path-fields = ["Authority"]
path-sections = ["Code and tests"]
```

Each selected document must contain nonempty `- Label: value` entries for `fields`.
Indented continuation lines belong to the value. `path-fields` additionally require
at least one existing repository path in inline backticks. `path-sections` require
an exact level-two heading and at least one existing path in its section.
Paths resolve from the repository root, not the document directory. Tokens such as
`test/example.py::test_case` resolve to the file; wildcard/template tokens are
skipped. Recognized path tokens contain `/` or end in `.py`/`.md`; use `./Makefile`
or `./assets` for other root files or directories. Fenced examples do not satisfy
metadata or sections. Every metadata rule must select at least one document.

### Workflow status and path groups

Metadata rules can additionally require accepted values and independently required
implementation/test entry points. Both extensions are optional:

```toml
[[tool.nox-python-standards.docs.metadata]]
include = ["docs/workflows/**/*.md"]
exclude = ["**/README.md"]
fields = ["Status", "Read when"]
accepted-values = { Status = ["Current", "Planned (not implemented)"] }

[[tool.nox-python-standards.docs.metadata.path-groups]]
name = "implementation"
section = "Code and tests"
include = ["application/**/*.py"]
directories = false  # default: file entry points only

[[tool.nox-python-standards.docs.metadata.path-groups]]
name = "tests"
section = "Code and tests"
include = ["test", "test/**"]
directories = true  # accept file or directory entry points
```

`accepted-values` maps consumer-owned metadata labels to nonempty lists of accepted
full values. Those labels become required even if absent from `fields`. Matching is
case-sensitive and preserves qualifiers, using the normal metadata continuation-line
joining described above. For example, `TBD` and `Planned` both fail the illustrated
status rule. There is no built-in workflow status vocabulary.

Each named `path-groups` rule requires at least one existing path from its own scope
that matches its nonempty `include` and optional `exclude` patterns. Choose exactly
one source: `section` names an exact level-two section, while `field` names a metadata
label such as `Authority`. Paths elsewhere in the document cannot satisfy the group.
All recognized paths declared in a group's scope must exist and stay within the
repository, including paths outside the group's patterns. Code fences and template
tokens do not supply entry points. These rules use the same repository-root path,
inline-code, and `file.py::symbol` conventions as the simpler path checks.

Patterns match resolved repository-relative paths; `./` spellings, symlink aliases,
and multiple symbol references to one resolved path remain one entry point. Every
group within a metadata rule needs a distinct entry point. Repeating an implementation
path cannot replace a missing test path. Overlapping patterns are supported when
distinct paths can satisfy every group. Classification belongs to the consumer's
patterns; the checker does not discover tests, judge their adequacy, or inspect symbols.

`directories` defaults to `false`. Setting it to `true` permits an existing directory
as an entry point; its resolved path must itself match the patterns. The checker does
not expand it into descendant files. For example, declaring `test/` needs a `test`
pattern as well as `test/**` for descendants. No project-specific source or test
directory names are embedded in the engine.

Missing scopes, missing matches, and conflicts over one shared entry point identify
the document and group; missing-match diagnostics also include the field/section and
patterns. Add a matching path in that scope, adjust the consumer's patterns, or opt
into directory entry points when appropriate. Group names must be unique within
their metadata rule. Empty group arrays, malformed value sets, unknown settings,
invalid patterns, and non-boolean directory options fail configuration validation.
Without these extensions, existing metadata/path rules keep their original behavior.

## Task routers

```toml
[[tool.nox-python-standards.docs.routers]]
path = "ARCHITECTURE.md"
section = "Task router"
columns = ["Task", "Read", "Implementation authority"]
link-columns = ["Read"]  # optional
path-columns = ["Implementation authority"]  # optional
```

The document and exact level-two section must exist. The router uses the same pipe
table syntax as catalogs. Every table in the section must have the declared
header, a delimiter row, and at least one task row with the expected number of
nonempty cells. Use a blank line or a heading between tables. For example, a task
row written as `B | Pending` after a valid two-column row is still checked.
If a later table starts with the configured header and omits its delimiter row,
the checker reports the missing delimiter on that table.
Repository path tokens in that section must exist. Optional `link-columns` require
at least one local link to an existing `.md` document in each named cell on every
task row. Images, directories, source-file links, prose, and code tokens cannot
substitute. Reference links can use definitions elsewhere in the document. Linked
fragments must exist.

Optional `path-columns` independently require repository paths in backticks in
each named cell. Existing files and directories are accepted; `file.py::symbol`
resolves at file level. All declared paths must exist, including paths in other
columns. A link or path in another cell cannot satisfy a column's requirement.
Diagnostics identify the source, section, task row (starting at 1), and column.
When a section has multiple tables, diagnostics also give the table number.
Configured column names must be distinct members of `columns`; explicitly empty
column lists fail. Omitting both options retains the compact shape-only policy.
Router documents always receive link validation. The pipe-table format does not
support escaped pipes inside cells.

## Ownership and verification

The shared engine owns parsing and validation. Consumers own paths, budgets,
exclusions, catalog scope, metadata labels, and router columns. No consumer profile
is embedded in the package. The engine originated in
[COMO's guidance checker](https://github.com/noxala/como/blob/241b42243cae60e7a577f2f7d3592b1044f75ed9/tools/check_repository_guidance.py),
with tests covering its richer policy and nox-tach's compact guide policy.

This package checks its own documentation in CI. Tests cover configurable rules,
failure diagnostics, configuration validation, read-only behavior, and both installed
wheel forms; consumers retain only their invocation and any truly local generators.

## Upgrading an existing policy

Follow the [locked installation steps](../README.md#install-and-adopt), then
run `uv run --locked nox-docs-check` with the consumer's existing policy.
Resolve any newly reported failures before adding optional rules.

- Replace images, code examples and unused reference definitions with navigable
  links where a route is required. Separate definitions from preceding paragraphs.
- Check every table in a configured section. Repair headers, short delimiters
  and extra cells. Move required links into visible columns.
- Repair broken links in configured catalog, router and navigation sources,
  including sources outside general content selection. Historical documents
  can remain indexed with their bodies excluded.
