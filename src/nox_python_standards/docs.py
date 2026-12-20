# src/nox_python_standards/docs.py
from __future__ import annotations

from pathlib import Path

from nox_python_standards.docs_config import (
    Catalog,
    CatalogTable,
    DocsConfiguration,
    Navigation,
    PathGroup,
    Router,
    Selection,
)
from nox_python_standards.markdown import (
    LocalLink,
    MarkdownLinks,
    heading_anchors,
    markdown_section,
    markdown_tables,
    metadata_value,
    repo_paths_from_code_tokens,
)
from nox_python_standards.repository import StandardsError, files, require_regular


class _Documents:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.paths = tuple(files(root))
        self._texts: dict[Path, str] = {}
        self._anchors: dict[Path, frozenset[str]] = {}
        self._links: dict[Path, MarkdownLinks] = {}
        self._routes: dict[Path, set[tuple[Path, str | None]]] = {}

    def text(self, relative: Path) -> str:
        if relative not in self._texts:
            self._texts[relative] = require_regular(self.root, relative).read_text(
                encoding="utf-8"
            )
        return self._texts[relative]

    def anchors(self, relative: Path) -> frozenset[str]:
        if relative not in self._anchors:
            self._anchors[relative] = heading_anchors(self.text(relative))
        return self._anchors[relative]

    def target(self, source: Path, path_text: str) -> Path:
        path = (
            (self.root / source.parent / path_text).resolve()
            if path_text
            else (self.root / source).resolve()
        )
        if not path.is_relative_to(self.root):
            raise StandardsError(f"{source}: path leaves repository: {path_text}")
        return path.relative_to(self.root)

    def links(self, source: Path) -> MarkdownLinks:
        if source not in self._links:
            self._links[source] = MarkdownLinks.create(self.text(source))
        return self._links[source]

    def document_links(
        self, source: Path, *, cell: str | None = None
    ) -> set[tuple[Path, str | None]]:
        if cell is not None:
            return self._document_targets(source, self.links(source).in_cell(cell))
        if source not in self._routes:
            self._routes[source] = self._document_targets(
                source, self.links(source).links
            )
        return self._routes[source]

    def _document_targets(
        self, source: Path, links: tuple[LocalLink, ...]
    ) -> set[tuple[Path, str | None]]:
        result: set[tuple[Path, str | None]] = set()
        for link in links:
            if link.is_image:
                continue
            try:
                target = self.target(source, link.path_text)
            except StandardsError:
                continue
            if target.suffix.lower() != ".md" or not (self.root / target).is_file():
                continue
            if link.fragment and link.fragment not in self.anchors(target):
                continue
            result.add((target, link.fragment))
        return result


def _check_links(documents: _Documents, source: Path) -> list[str]:
    parsed = documents.links(source)
    errors = [f"{source} has malformed link: {error}" for error in parsed.errors]
    for link in parsed.links:
        try:
            target = documents.target(source, link.path_text)
        except StandardsError:
            errors.append(f"{source} links outside the repository: {link.destination}")
            continue
        absolute = documents.root / target
        if not absolute.exists():
            errors.append(f"{source} has broken link: {link.destination}")
        elif (
            link.fragment
            and absolute.is_file()
            and target.suffix.lower() == ".md"
            and link.fragment not in documents.anchors(target)
        ):
            errors.append(f"{source} has missing heading fragment: {link.destination}")
    return errors


def _check_catalog(
    documents: _Documents,
    rule: Catalog,
    checked: set[Path],
    content_selection: Selection,
) -> list[str]:
    catalog = Path(rule.path)
    targets: set[Path] = set()
    errors: list[str] = []
    if rule.tables:
        for table_rule in rule.tables:
            table_targets, table_errors = _check_catalog_tables(
                documents, catalog, table_rule
            )
            targets.update(table_targets)
            errors.extend(table_errors)
    else:
        targets = {target for target, _ in documents.document_links(catalog)}
    selected = [path for path in documents.paths if rule.selection.matches(path)]
    indexed_paths: dict[Path, set[Path]] = {}
    if rule.require_content_check and not any(path != catalog for path in selected):
        errors.append(
            f"{catalog} catalog include patterns matched no files "
            "other than the catalog"
        )
    for path in selected:
        if (
            rule.require_content_check
            and path not in checked
            and not content_selection.is_excluded(path)
        ):
            errors.append(
                f"{path} selected by {catalog} has no content check; "
                "add it to docs.include or explicitly exempt it in docs.exclude"
            )
        if path == catalog or path in targets:
            continue
        index = path.parent / "README.md"
        if path != index and index in targets:
            if index not in indexed_paths:
                indexed_paths[index] = {
                    target for target, _ in documents.document_links(index)
                }
            if path in indexed_paths[index]:
                continue
        errors.append(
            f"{path} is not represented by {catalog} directly or through a "
            "cataloged subtree README.md"
        )
    return errors


def _check_catalog_tables(
    documents: _Documents, source: Path, rule: CatalogTable
) -> tuple[set[Path], list[str]]:
    text = documents.text(source)
    label = str(source)
    if rule.section is not None:
        label += f" section '{rule.section}'"
        section = markdown_section(text, rule.section)
        if section is None:
            return set(), [f"{source} is missing '## {rule.section}'"]
        tables = section.tables(expected_columns=rule.columns)
    else:
        tables = markdown_tables(text, expected_columns=rule.columns)
    if not tables:
        return set(), [
            f"{label} has no catalog tables; requires columns: "
            f"{', '.join(rule.columns)}"
        ]
    targets: set[Path] = set()
    errors: list[str] = []
    for number, table in enumerate(tables, start=1):
        table_label = f"{label} table {number}"
        columns_match = table.columns == rule.columns
        if not columns_match:
            errors.append(f"{table_label} requires columns: {', '.join(rule.columns)}")
        if table.rows is None:
            errors.append(
                f"{table_label} requires a delimiter row with at least three hyphens "
                "per column"
            )
        if table.rows is None or not columns_match:
            continue
        if not table.rows:
            errors.append(f"{table_label} has no document rows")
        for row, cells in enumerate(table.rows, start=1):
            row_label = f"{table_label} row {row}"
            if len(cells) != len(rule.columns):
                errors.append(f"{row_label} contains missing or extra cells")
                continue
            for column, cell in zip(rule.columns, cells, strict=True):
                cell_label = f"{row_label} column '{column}'"
                if column in rule.required_columns and not cell:
                    errors.append(f"{cell_label} must be nonempty")
                if column == rule.document_column:
                    links = documents.document_links(source, cell=cell)
                    if not links:
                        errors.append(
                            f"{cell_label} must contain a local Markdown document link"
                        )
                    targets.update(target for target, _fragment in links)
                if column in rule.path_columns:
                    errors.extend(_check_paths(documents.root, cell_label, cell))
                for name, choices in rule.accepted_values:
                    if column == name and cell not in choices:
                        errors.append(
                            f"{cell_label} has unsupported value {cell!r}; "
                            f"expected one of: {', '.join(choices)}"
                        )
    return targets, errors


def _check_navigation(documents: _Documents, rule: Navigation) -> list[str]:
    source = Path(rule.path)
    links = documents.document_links(source)
    paths = {target for target, _ in links}
    errors: list[str] = []
    for expected in rule.targets:
        path = documents.root / expected.path
        destination = expected.path + (
            f"#{expected.fragment}" if expected.fragment else ""
        )
        if not path.resolve().is_relative_to(documents.root) or not path.is_file():
            errors.append(
                f"{source} navigation target must be an existing local document: "
                f"{destination}"
            )
            continue
        target = path.resolve().relative_to(documents.root)
        if expected.fragment and expected.fragment not in documents.anchors(target):
            errors.append(
                f"{source} navigation target has missing heading fragment: "
                f"{destination}"
            )
        linked = (
            target in paths
            if expected.fragment is None
            else (target, expected.fragment) in links
        )
        if not linked:
            errors.append(f"{source} requires a navigation link to {destination}")
    return errors


def _check_paths(
    root: Path, source_label: str, text: str, *, required: bool = True
) -> list[str]:
    paths = repo_paths_from_code_tokens(text)
    errors: list[str] = []
    if required and not paths:
        errors.append(f"{source_label} must declare at least one repository path")
    for path in paths:
        absolute = (root / path).resolve()
        if not absolute.is_relative_to(root):
            errors.append(f"{source_label} references path outside repository: {path}")
        elif not absolute.exists():
            errors.append(f"{source_label} references missing path: {path}")
    return errors


def _check_path_groups(
    root: Path, source: Path, text: str, groups: tuple[PathGroup, ...]
) -> list[str]:
    errors: list[str] = []
    candidates: dict[str, set[Path]] = {}
    checked_scopes: set[tuple[str, str]] = set()
    for group in groups:
        if group.field is not None:
            scope, kind = group.field, "field"
            value = metadata_value(text, scope)
        else:
            assert group.section is not None
            scope, kind = group.section, "section"
            section = markdown_section(text, scope)
            value = section.text if section is not None else None
        label = f"{source} {kind} '{scope}' path group '{group.name}'"
        if value is None:
            errors.append(f"{label} is missing its metadata field or section")
            continue
        if (kind, scope) not in checked_scopes:
            errors.extend(_check_paths(root, label, value, required=False))
            checked_scopes.add((kind, scope))
        matches: set[Path] = set()
        for token in repo_paths_from_code_tokens(value):
            path = (root / token).resolve()
            if not path.is_relative_to(root):
                continue
            if not path.is_file() and not (group.directories and path.is_dir()):
                continue
            relative = path.relative_to(root)
            if group.selection.matches(relative):
                matches.add(relative)
        if not matches:
            kind_label = "file or directory" if group.directories else "file"
            errors.append(
                f"{label} must declare an existing {kind_label} matching: "
                f"{', '.join(group.selection.include)}"
            )
        else:
            candidates[group.name] = matches

    # Assign distinct paths even when consumer patterns overlap. Repeated spellings
    # or file::symbol references to the same resolved path are one entry point.
    owners: dict[Path, str] = {}

    def assign(name: str, seen: set[Path]) -> bool:
        for path in sorted(candidates[name]):
            if path in seen:
                continue
            seen.add(path)
            previous = owners.get(path)
            if previous is None or assign(previous, seen):
                owners[path] = name
                return True
        return False

    for name in candidates:
        if not assign(name, set()):
            errors.append(
                f"{source} path group '{name}' requires a distinct repository "
                "entry point; add another matching path so every group can be "
                "satisfied independently"
            )
    return errors


def _check_router(documents: _Documents, rule: Router) -> list[str]:
    source = Path(rule.path)
    label = f"{source} {rule.section}"
    section = markdown_section(documents.text(source), rule.section)
    if section is None:
        return [f"{source} is missing '## {rule.section}'"]
    tables = section.tables(expected_columns=rule.columns)
    expected_table = (
        f"requires a table header with columns {', '.join(rule.columns)} "
        "and a delimiter row with at least three hyphens per column"
    )
    errors: list[str] = []
    if not tables:
        errors.extend(
            [
                f"{label} {expected_table}",
                f"{label} has no task rows",
            ]
        )
    for number, table in enumerate(tables, start=1):
        table_label = f"{label} table {number}" if len(tables) > 1 else label
        if table.rows is None:
            errors.append(f"{table_label} {expected_table}")
            continue
        if not table.rows:
            errors.append(f"{table_label} has no task rows")
        if table.columns != rule.columns:
            errors.append(f"{table_label} requires columns: {', '.join(rule.columns)}")
            continue
        for row, cells in enumerate(table.rows, start=1):
            row_label = f"{table_label} row {row}"
            if len(cells) != len(rule.columns):
                errors.append(f"{row_label} contains missing or extra cells")
                continue
            for column, cell in zip(rule.columns, cells, strict=True):
                cell_label = f"{row_label} column '{column}'"
                if not cell:
                    errors.append(f"{cell_label} must be nonempty")
                    continue
                if column in rule.link_columns and not documents.document_links(
                    source, cell=cell
                ):
                    errors.append(
                        f"{cell_label} must contain a local Markdown document link"
                    )
                if column in rule.path_columns:
                    errors.extend(_check_paths(documents.root, cell_label, cell))
    # Router cells may contain prose and links without a literal source path.
    section_text = section.text
    if repo_paths_from_code_tokens(section_text):
        errors.extend(_check_paths(documents.root, label, section_text))
    return errors


def documentation_errors(
    root: Path, configuration: DocsConfiguration
) -> tuple[str, ...]:
    """Check repository data only; do not import consumer code or invoke its tools."""
    root = root.resolve()
    documents = _Documents(root)
    errors: list[str] = []
    for path in configuration.required:
        absolute = root / path
        if not absolute.resolve().is_relative_to(root):
            errors.append(f"Required path leaves repository: {path}")
        elif not absolute.exists():
            errors.append(f"Missing required path: {path}")
    selected = [
        path for path in documents.paths if configuration.documents.matches(path)
    ]
    if not selected:
        errors.append("Documentation include patterns matched no files")
    checked = set(selected)
    checked.update(Path(rule.path) for rule in configuration.catalogs)
    checked.update(Path(rule.path) for rule in configuration.routers)
    checked.update(Path(rule.path) for rule in configuration.navigation)
    for path in sorted(checked):
        errors.extend(_check_links(documents, path))
    for rule in configuration.budgets:
        matches = [path for path in documents.paths if rule.selection.matches(path)]
        if not matches:
            errors.append(
                f"Budget include patterns matched no files: {rule.selection.include}"
            )
        for path in matches:
            text = documents.text(path)
            for size, limit, unit in (
                (len((root / path).read_bytes()), rule.max_bytes, "bytes"),
                (len(text.split()), rule.max_words, "words"),
            ):
                if limit is not None and size > limit:
                    errors.append(
                        f"{path} is {size} {unit}; limit is {limit}. "
                        "Move detail into a focused guide or explicitly revise "
                        "the local budget."
                    )
    for catalog in configuration.catalogs:
        errors.extend(
            _check_catalog(documents, catalog, checked, configuration.documents)
        )
    for navigation in configuration.navigation:
        errors.extend(_check_navigation(documents, navigation))
    for metadata in configuration.metadata:
        matches = [path for path in documents.paths if metadata.selection.matches(path)]
        if not matches:
            errors.append(
                "Metadata include patterns matched no files: "
                f"{metadata.selection.include}"
            )
        for path in matches:
            text = documents.text(path)
            accepted = dict(metadata.accepted_values)
            for field in dict.fromkeys(
                (*metadata.fields, *metadata.path_fields, *accepted)
            ):
                value = metadata_value(text, field)
                if value is None:
                    errors.append(f"{path} is missing '- {field}: ...' metadata")
                else:
                    if field in metadata.path_fields:
                        errors.extend(_check_paths(root, f"{path} {field}", value))
                    if field in accepted and value not in accepted[field]:
                        errors.append(
                            f"{path} {field} has unsupported value {value!r}; "
                            "expected one of: "
                            f"{', '.join(accepted[field])}"
                        )
            for heading in metadata.path_sections:
                section = markdown_section(text, heading)
                if section is None:
                    errors.append(f"{path} is missing '## {heading}'")
                else:
                    errors.extend(_check_paths(root, f"{path} {heading}", section.text))
            errors.extend(_check_path_groups(root, path, text, metadata.path_groups))
    for router in configuration.routers:
        errors.extend(_check_router(documents, router))
    return tuple(errors)
