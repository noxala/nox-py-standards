# src/nox_python_standards/markdown.py
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from html import unescape
import re
from urllib.parse import unquote

_REFERENCE_DEFINITION_RE = re.compile(r" {0,3}\[([^\[\]\r\n]+)\]:[ \t]*(.*)")
_LINK_TITLE = (
    r"""(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|\((?:\\.|[^()\\\r\n])*\))"""
)
_LINK_TITLE_RE = re.compile(_LINK_TITLE)
_LINK_WHITESPACE = r"[ \t\r\n]"
_INLINE_DESTINATION = (
    rf"{_LINK_WHITESPACE}*(?:<[^<>\r\n]*>|[^)\s]+)"
    rf"(?:{_LINK_WHITESPACE}+{_LINK_TITLE})?{_LINK_WHITESPACE}*"
)
_LINK_RE = re.compile(
    rf"\[([^\[\]]*)\](?:\(({_INLINE_DESTINATION}|[^)\r\n]*)\)|\[([^\[\]]*)\])"
)
_EXTERNAL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_BLOCK_BOUNDARY_RE = re.compile(
    r" {0,3}(?:#{1,6}(?:[ \t].*)?|(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})"
)
_LIST_MARKER = r"(?:[-+*]|[0-9]{1,9}[.)])"
_LIST_PREFIX_RE = re.compile(rf"([ \t]*)({_LIST_MARKER})([ \t]+|$)")
_QUOTE_PREFIX_RE = re.compile(r"([ \t]*)>[ \t]?")
_TABLE_BLOCK_RE = re.compile(rf" {{0,3}}(?:>|{_LIST_MARKER}(?:[ \t]|$))")
_INLINE_EXAMPLE_RE = re.compile(r"`+|<!--")
_PARAGRAPH_BREAK_RE = re.compile(r"\n[ \t\r]*\n")
_BACKTICK_RE = re.compile(r"`([^`\n]+)`")
_ATX_HEADING_RE = re.compile(
    r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*$",
    re.MULTILINE,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalLink:
    destination: str
    path_text: str
    fragment: str | None
    is_image: bool = False


type _Destination = tuple[LocalLink | None, str | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkdownTable:
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...] | None


def _blank(text: str) -> str:
    """Hide syntax without joining lines or changing source offsets."""
    return re.sub(r"[^\r\n]", " ", text)


def _quote_content(
    line: str, *, item_indent: int = 0, limit: int | None = None
) -> tuple[int, str]:
    depth = 0
    offset = 0
    while (limit is None or depth < limit) and (
        marker := _QUOTE_PREFIX_RE.match(line, offset)
    ) is not None:
        indent = len(marker.group(1).expandtabs(4))
        if indent > item_indent + 3:
            break
        if indent > 3:
            item_indent = 0
        depth += 1
        offset = marker.end()
    return depth, line[offset:]


def _without_block_examples(text: str) -> str:
    rendered: list[str] = []
    fence: str | None = None
    comment = False
    example_depth: int | None = None
    for line in text.splitlines(keepends=True):
        depth, body = _quote_content(line, limit=example_depth)
        if example_depth is not None and depth < example_depth:
            fence = None
            comment = False
            example_depth = None
        stripped = body.lstrip(" \t").rstrip("\r\n")
        if fence is None and (comment or re.match(r" {0,3}<!--", body)):
            rendered.append(_blank(line))
            comment = "-->" not in body
            example_depth = depth if comment else None
            continue
        if fence is None:
            opening = re.fullmatch(r"(`{3,}|~{3,})(.*)", stripped)
            if opening is not None and not (
                opening.group(1).startswith("`") and "`" in opening.group(2)
            ):
                fence = opening.group(1)
                example_depth = depth
                rendered.append(_blank(line))
            else:
                rendered.append(line)
            continue
        rendered.append(_blank(line))
        if re.fullmatch(re.escape(fence[0]) + rf"{{{len(fence)},}}[ \t]*", stripped):
            fence = None
            example_depth = None
    return "".join(rendered)


def _is_escaped(text: str, index: int) -> bool:
    start = index
    while start > 0 and text[start - 1] == "\\":
        start -= 1
    return (index - start) % 2 == 1


def _without_inline_examples(text: str, *, keep_code: bool = False) -> str:
    rendered: list[str] = []
    cursor = 0
    while (opening := _INLINE_EXAMPLE_RE.search(text, cursor)) is not None:
        rendered.append(text[cursor : opening.start()])
        is_comment = opening.group() == "<!--"
        if is_comment:
            closer = re.compile("-->")
        else:
            closer = re.compile(rf"(?<!`)`{{{len(opening.group())}}}(?!`)")
        closing = closer.search(text, opening.end())
        if (
            _is_escaped(text, opening.start())
            or closing is None
            or _PARAGRAPH_BREAK_RE.search(text, opening.end(), closing.start())
        ):
            rendered.append(opening.group())
            cursor = opening.end()
            continue
        snippet = text[opening.start() : closing.end()]
        if not keep_code:
            rendered.append(_blank(snippet))
        elif not is_comment:
            rendered.append(snippet)
        cursor = closing.end()
    rendered.append(text[cursor:])
    return "".join(rendered)


def _normalize_reference_label(value: str) -> str:
    return " ".join(value.split()).casefold()


def _link_target(raw_destination: str) -> str:
    value = raw_destination.strip()
    if not value:
        raise ValueError("empty link destination")

    if value.startswith("<"):
        end = value.find(">")
        if end < 0:
            raise ValueError(f"unterminated angle-bracket link destination: {value}")
        target = value[1:end]
        title = value[end + 1 :]
        if "<" in target or "\n" in target:
            raise ValueError(f"invalid angle-bracket link destination: {target!r}")
        if title and not title[0].isspace():
            raise ValueError(f"link title must follow whitespace: {title!r}")
    else:
        parts = value.split(maxsplit=1)
        target = parts[0]
        title = parts[1] if len(parts) > 1 else ""
        if (
            any(character in target for character in "<>()")
            and not target.startswith("/")
            and _EXTERNAL_SCHEME_RE.match(target) is None
        ):
            raise ValueError(f"invalid link destination: {target!r}")

    if not target:
        raise ValueError("empty link destination")
    if title and _LINK_TITLE_RE.fullmatch(title.strip()) is None:
        raise ValueError(f"invalid link title: {title.strip()!r}")
    return target


def decode_link_component(value: str) -> str:
    try:
        decoded = unquote(value, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("percent escapes must encode UTF-8") from exc
    if "\x00" in decoded:
        raise ValueError("contains a NUL byte")
    return decoded


def _parse_link_destination(target: str) -> _Destination:
    if target.startswith("/") or _EXTERNAL_SCHEME_RE.match(target):
        return None, None

    path_and_query, separator, fragment = target.partition("#")
    path_text = path_and_query.split("?", maxsplit=1)[0]
    if not path_text and not separator:
        return None, f"invalid local link destination: {target}"
    try:
        path_text = decode_link_component(path_text)
        decoded_fragment = decode_link_component(fragment) if separator else None
    except ValueError as exc:
        return None, f"invalid local link destination {target!r}: {exc}"
    if path_text.startswith("/"):
        return (
            None,
            f"invalid local link destination {target!r}: expected a relative path",
        )

    return (
        LocalLink(
            destination=target,
            path_text=path_text,
            fragment=decoded_fragment,
        ),
        None,
    )


def _read_references(text: str) -> tuple[str, dict[str, _Destination]]:
    references: dict[str, _Destination] = {}
    malformed: dict[str, _Destination] = {}
    rendered: list[str] = []
    at_block_start = True
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        match = _REFERENCE_DEFINITION_RE.fullmatch(body) if at_block_start else None
        if match is not None:
            label = _normalize_reference_label(match.group(1))
            if label:
                try:
                    target = _link_target(match.group(2))
                except ValueError as exc:
                    malformed.setdefault(label, (None, str(exc)))
                else:
                    references.setdefault(label, _parse_link_destination(target))
                    rendered.append(_blank(line))
                    continue
        rendered.append(line)
        at_block_start = (
            not body.strip() or _BLOCK_BOUNDARY_RE.fullmatch(body) is not None
        )
    return "".join(rendered), malformed | references


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkdownLinks:
    links: tuple[LocalLink, ...]
    errors: tuple[str, ...]
    _references: dict[str, _Destination]

    @classmethod
    def create(cls, text: str) -> MarkdownLinks:
        """Read link occurrences and the definitions used by this document's cells."""
        content, references = _read_references(_without_block_examples(text))
        links: list[LocalLink] = []
        errors: list[str] = []
        for scope in _link_scopes(content):
            scope_links, scope_errors = _read_links(scope, references)
            links.extend(scope_links)
            errors.extend(scope_errors)
        return cls(links=tuple(links), errors=tuple(errors), _references=references)

    def in_cell(self, text: str) -> tuple[LocalLink, ...]:
        links, _ = _read_links(text, self._references)
        return links


def _read_links(
    text: str, references: dict[str, _Destination]
) -> tuple[tuple[LocalLink, ...], tuple[str, ...]]:
    visible = _without_inline_examples(text)
    links: list[LocalLink] = []
    errors: list[str] = []

    for match in _LINK_RE.finditer(visible):
        if _is_escaped(text, match.start()) or _PARAGRAPH_BREAK_RE.search(
            text, match.start(), match.end()
        ):
            continue
        prefix = ""
        if match.group(2) is not None:
            raw_destination = text[match.start(2) : match.end(2)]
            try:
                target = _link_target(raw_destination)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            link, error = _parse_link_destination(target)
        else:
            group = 3 if match.group(3) else 1
            label = text[match.start(group) : match.end(group)]
            destination = references.get(_normalize_reference_label(label))
            if destination is None:
                errors.append(f"undefined link reference: [{label}]")
                continue
            link, error = destination
            prefix = f"reference [{label}] has "
        if error is not None:
            errors.append(prefix + error)
        elif link is not None:
            if (
                match.start() > 0
                and visible[match.start() - 1] == "!"
                and not _is_escaped(visible, match.start() - 1)
            ):
                link = replace(link, is_image=True)
            links.append(link)

    return tuple(links), tuple(errors)


def _heading_slug(value: str) -> str:
    value = re.sub(r"[ \t]+#+[ \t]*$", "", value.strip())
    value = re.sub(r"`([^`]*)`", r"\1", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    value = unescape(value)
    slug_characters = [
        character.casefold()
        for character in value
        if character.isalnum() or character in {" ", "\t", "-", "_"}
    ]
    return re.sub(r"\s+", "-", "".join(slug_characters).strip())


def heading_anchors(text: str) -> frozenset[str]:
    anchors: set[str] = set()
    slug_counts: dict[str, int] = {}
    for match in _ATX_HEADING_RE.finditer(_without_block_examples(text)):
        content = _without_inline_examples(match.group(1), keep_code=True)
        slug = _heading_slug(content)
        if len(slug) == 0:
            continue
        count = slug_counts.get(slug, 0)
        slug_counts[slug] = count + 1
        anchors.add(slug if count == 0 else f"{slug}-{count}")
    return frozenset(anchors)


def metadata_value(text: str, label: str) -> str | None:
    lines = _without_block_examples(text).splitlines()
    prefix = f"- {label}:"
    for index, line in enumerate(lines):
        if not line.startswith(prefix):
            continue
        values = [line.removeprefix(prefix).strip()]
        for continuation in lines[index + 1 :]:
            if not continuation.startswith(("  ", "\t")):
                break
            values.append(continuation.strip())
        value = " ".join(part for part in values if len(part) > 0)
        return value if len(value) > 0 else None
    return None


def _path_from_code_token(token: str) -> str | None:
    value = token.strip().split("::", maxsplit=1)[0]
    if "/" not in value and not value.endswith((".py", ".md")):
        return None
    if any(character in value for character in "*{}[]"):
        return None
    return value


def repo_paths_from_code_tokens(text: str) -> tuple[str, ...]:
    # Section and field extraction already removed block examples. A cell can
    # start with a comment and still contain an inline code token after it.
    visible = _without_inline_examples(text, keep_code=True)
    paths = [
        relative_path
        for match in _BACKTICK_RE.finditer(visible)
        if (relative_path := _path_from_code_token(match.group(1))) is not None
    ]
    return tuple(paths)


def markdown_section(text: str, heading: str) -> str | None:
    clean_text = _without_block_examples(text)
    match = re.search(
        rf"^##[ \t]+{re.escape(heading)}[ \t]*$", clean_text, re.MULTILINE
    )
    if match is None:
        return None
    remainder = clean_text[match.end() :]
    next_heading = re.search(r"^#{1,2}[ \t]+", remainder, re.MULTILINE)
    return remainder if next_heading is None else remainder[: next_heading.start()]


def _pipe_cells(line: str) -> tuple[str, ...] | None:
    stripped = line.strip()
    if "|" not in stripped:
        return None
    return tuple(
        cell.strip() for cell in stripped.removeprefix("|").removesuffix("|").split("|")
    )


def _prose_boundary(line: str) -> bool:
    return (
        not line.strip() or _BLOCK_BOUNDARY_RE.fullmatch(line.rstrip("\r")) is not None
    )


def _table_boundary(line: str) -> bool:
    return _prose_boundary(line) or _TABLE_BLOCK_RE.match(line) is not None


def _list_content(
    line: str, *, item_indent: int, continuing: bool
) -> tuple[int, str] | None:
    match = _LIST_PREFIX_RE.match(line)
    if match is None:
        return None
    indent = len(match.group(1).expandtabs(4))
    if indent > item_indent + 3:
        return None
    marker = match.group(2)
    content = line[match.end() :]
    # A sibling can use any ordinal. Interrupting a paragraph to open a list
    # needs content and, for an ordered list, starts with 1.
    if continuing and indent >= item_indent:
        if not content or (marker[-1] in ".)" and int(marker[:-1]) != 1):
            return None
    marker_end = indent + len(marker)
    content_indent = len(line[: match.end()].expandtabs(4))
    if content_indent > marker_end + 4:
        return marker_end + 1, line[match.start(3) + 1 :]
    return max(content_indent, marker_end + 1), content


def _prose_blocks(text: str) -> Iterator[str]:
    """Yield inline text within each paragraph, keeping the original line breaks."""
    paragraph: list[str] = []
    quote_depth = 0
    item_indent = 0
    for line in text.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        depth, body = _quote_content(raw, item_indent=item_indent)
        enters_quote = depth > quote_depth
        if enters_quote or (not paragraph and depth < quote_depth):
            item_indent = 0
        standalone = _prose_boundary(body)
        item = None
        if not standalone:
            item = _list_content(
                body,
                item_indent=item_indent,
                continuing=bool(paragraph) and not enters_quote,
            )
        starts_container = enters_quote or item is not None
        if starts_container or standalone:
            item_indent = 0
        while item is not None:
            width, body = item
            item_indent += width
            inner_depth, body = _quote_content(body)
            depth += inner_depth
            standalone = _prose_boundary(body)
            item = (
                None
                if standalone
                else _list_content(body, item_indent=0, continuing=False)
            )

        if paragraph and (starts_container or standalone):
            yield "".join(paragraph)
            paragraph.clear()
        if not paragraph:
            quote_depth = depth
        content = body + line[len(raw) :]
        if standalone:
            yield content
        else:
            paragraph.append(content)
    if paragraph:
        yield "".join(paragraph)


def _table_spans(
    text: str,
    *,
    expected_columns: tuple[str, ...] | None = None,
) -> Iterator[tuple[int, int, MarkdownTable]]:
    lines = text.split("\n")
    visible = "".join(_without_inline_examples(block) for block in _prose_blocks(text))
    visible_lines = visible.split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        columns = _pipe_cells(line)
        # Visibility excludes example headers. Raw syntax defines the table shape.
        if columns is None or "|" not in visible_lines[index] or _table_boundary(line):
            index += 1
            continue
        separator = _pipe_cells(lines[index + 1]) if index + 1 < len(lines) else None
        if (
            separator is None
            or len(columns) != len(separator)
            or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator)
        ):
            if columns == expected_columns:
                yield index, index + 1, MarkdownTable(columns=columns, rows=None)
            index += 1
            continue
        start = index
        index += 2
        rows: list[tuple[str, ...]] = []
        while index < len(lines) and not _table_boundary(lines[index]):
            line = lines[index]
            rows.append(_pipe_cells(line) or (line.strip(),))
            index += 1
        yield start, index, MarkdownTable(columns=columns, rows=tuple(rows))


def _link_scopes(text: str) -> Iterator[str]:
    lines = text.split("\n")
    cursor = 0
    for start, end, table in _table_spans(text):
        yield from _prose_blocks("\n".join(lines[cursor:start]))
        yield from table.columns
        assert table.rows is not None
        for row in table.rows:
            yield from row[: len(table.columns)]
        cursor = end
    yield from _prose_blocks("\n".join(lines[cursor:]))


def markdown_tables(
    text: str, *, expected_columns: tuple[str, ...] | None = None
) -> tuple[MarkdownTable, ...]:
    """Read pipe tables and retain requested headers even without a delimiter."""
    clean = _without_block_examples(text)
    return tuple(
        table for _, _, table in _table_spans(clean, expected_columns=expected_columns)
    )
