# src/nox_python_standards/markdown.py
from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from html import unescape
import re
from string import punctuation
from unicodedata import category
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
_MARKDOWN_ESCAPE_RE = re.compile(rf"\\([{re.escape(punctuation)}])")
_EXTERNAL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_BLOCK_BOUNDARY_RE = re.compile(
    r" {0,3}(?:#{1,6}(?:[ \t].*)?|(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})"
)
_LIST_MARKER = r"(?:[-+*]|[0-9]{1,9}[.)])"
_LIST_PREFIX_RE = re.compile(rf"([ \t]*)({_LIST_MARKER})([ \t]+|$)")
_QUOTE_PREFIX_RE = re.compile(r"([ \t]*)>[ \t]?")
_FENCE_RE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_COMMENT_START_RE = re.compile(r" {0,3}<!--")
_COMMENT_END_RE = re.compile("-->")
_INLINE_EXAMPLE_RE = re.compile(r"`+|<!--")
_AUTOLINK_DOMAIN_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_AUTOLINK_URI = r"[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\x00-\x20\x7f<>]*"
_AUTOLINK_EMAIL = (
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    rf"{_AUTOLINK_DOMAIN_LABEL}(?:\.{_AUTOLINK_DOMAIN_LABEL})*"
)
_INLINE_LITERAL_RE = re.compile(
    rf"{_INLINE_EXAMPLE_RE.pattern}|<(?:{_AUTOLINK_URI}|{_AUTOLINK_EMAIL})>"
)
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


def _visible_source(lines: Iterable[_BlockLine]) -> str:
    return "".join(
        line.source if line.body is not None else _blank(line.source) for line in lines
    )


def _without_block_examples(text: str) -> str:
    return _visible_source(_block_lines(text))


def _is_escaped(text: str, index: int) -> bool:
    start = index
    while start > 0 and text[start - 1] == "\\":
        start -= 1
    return (index - start) % 2 == 1


def _inline_spans(
    text: str, openings: re.Pattern[str] = _INLINE_EXAMPLE_RE
) -> Iterator[tuple[int, int, str]]:
    cursor = 0
    while (opening := openings.search(text, cursor)) is not None:
        marker = opening.group()
        autolink = marker.startswith("<") and marker != "<!--"
        if _is_escaped(text, opening.start()):
            cursor = opening.start() + 1 if autolink else opening.end()
            continue
        if autolink:
            yield opening.start(), opening.end(), "<"
            cursor = opening.end()
            continue
        if marker == "<!--":
            closer = _COMMENT_END_RE
        else:
            closer = re.compile(rf"(?<!`)`{{{len(marker)}}}(?!`)")
        closing = closer.search(text, opening.end())
        if closing is None or _PARAGRAPH_BREAK_RE.search(
            text, opening.end(), closing.start()
        ):
            cursor = opening.end()
            continue
        yield opening.start(), closing.end(), marker
        cursor = closing.end()


def _without_inline_examples(
    text: str,
    *,
    keep_code: bool = False,
    openings: re.Pattern[str] = _INLINE_EXAMPLE_RE,
) -> str:
    rendered: list[str] = []
    cursor = 0
    for start, end, marker in _inline_spans(text, openings):
        rendered.append(text[cursor:start])
        snippet = text[start:end]
        if marker == "<":
            # Keep the angle destination shape when this URL is a link target.
            rendered.append("<" + "." * (end - start - 2) + ">")
        elif not keep_code:
            rendered.append(_blank(snippet))
        elif marker != "<!--":
            rendered.append(snippet)
        cursor = end
    rendered.append(text[cursor:])
    return "".join(rendered)


def _mask_escaped_punctuation(text: str) -> str:
    """Hide escaped delimiters without moving label or destination offsets."""
    return _MARKDOWN_ESCAPE_RE.sub("..", text)


def _unescape_punctuation(text: str) -> str:
    return _MARKDOWN_ESCAPE_RE.sub(r"\1", text)


def _normalize_reference_label(value: str) -> str:
    return " ".join(value.split()).casefold()


def _link_target(raw_destination: str) -> tuple[str, bool]:
    value = raw_destination.strip()
    if not value:
        raise ValueError("empty link destination")

    syntax = _mask_escaped_punctuation(value)
    bare_delimiters = False
    if value.startswith("<"):
        end = syntax.find(">")
        if end < 0:
            raise ValueError(f"unterminated angle-bracket link destination: {value}")
        target = value[1:end]
        title = value[end + 1 :]
        if "<" in syntax[1:end] or "\n" in target:
            raise ValueError(f"invalid angle-bracket link destination: {target!r}")
        if title and not title[0].isspace():
            raise ValueError(f"link title must follow whitespace: {title!r}")
    else:
        parts = value.split(maxsplit=1)
        target = parts[0]
        title = parts[1] if len(parts) > 1 else ""
        target_syntax = syntax[: len(target)]
        bare_delimiters = any(character in target_syntax for character in "<>()")

    if not target:
        raise ValueError("empty link destination")
    if title and _LINK_TITLE_RE.fullmatch(title.strip()) is None:
        raise ValueError(f"invalid link title: {title.strip()!r}")
    return target, bare_delimiters


def decode_link_component(value: str) -> str:
    try:
        decoded = unquote(value, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("percent escapes must encode UTF-8") from exc
    if "\x00" in decoded:
        raise ValueError("contains a NUL byte")
    return decoded


def _parse_link_destination(raw_destination: str) -> _Destination:
    raw_target, bare_delimiters = _link_target(raw_destination)
    target = _unescape_punctuation(raw_target)
    # Resolve Markdown escapes before interpreting URL separators. Decode
    # percent escapes only after splitting, so %23 can name a file with a hash.
    if target.startswith("/") or _EXTERNAL_SCHEME_RE.match(target):
        return None, None
    if bare_delimiters:
        raise ValueError(f"invalid link destination: {raw_target!r}")

    path_and_query, separator, fragment = target.partition("#")
    path_text = path_and_query.split("?", maxsplit=1)[0]
    if not path_text and not separator:
        return None, f"invalid local link destination: {raw_target}"
    try:
        path_text = decode_link_component(path_text)
        decoded_fragment = decode_link_component(fragment) if separator else None
    except ValueError as exc:
        return None, f"invalid local link destination {raw_target!r}: {exc}"
    if path_text.startswith("/"):
        return (
            None,
            f"invalid local link destination {raw_target!r}: expected a relative path",
        )

    return (
        LocalLink(
            destination=raw_target,
            path_text=path_text,
            fragment=decoded_fragment,
        ),
        None,
    )


def _read_references(
    lines: list[_BlockLine],
) -> tuple[list[_BlockLine], dict[str, _Destination]]:
    references: dict[str, _Destination] = {}
    malformed: dict[str, _Destination] = {}
    rendered: list[_BlockLine] = []
    at_block_start = True
    for line in lines:
        body = line.body or ""
        if at_block_start and not line.nested:
            match = _REFERENCE_DEFINITION_RE.fullmatch(_mask_escaped_punctuation(body))
            if match is not None:
                label = _normalize_reference_label(body[match.start(1) : match.end(1)])
                if label:
                    try:
                        destination = _parse_link_destination(
                            body[match.start(2) : match.end(2)]
                        )
                    except ValueError as exc:
                        malformed.setdefault(label, (None, str(exc)))
                    else:
                        references.setdefault(label, destination)
                        rendered.append(replace(line, body=None))
                        continue
        rendered.append(line)
        at_block_start = _prose_boundary(body) or line.nested
    return rendered, malformed | references


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkdownLinks:
    links: tuple[LocalLink, ...]
    errors: tuple[str, ...]
    _references: dict[str, _Destination]

    @classmethod
    def create(cls, text: str) -> MarkdownLinks:
        """Read link occurrences and the definitions used by this document's cells."""
        content, references = _read_references(list(_block_lines(text)))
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


def _reference_label(text: str, match: re.Match[str]) -> str:
    group = 3 if match.group(3) else 1
    return text[match.start(group) : match.end(group)]


def _link_matches(visible: str) -> Iterator[re.Match[str]]:
    return _LINK_RE.finditer(_mask_escaped_punctuation(visible))


def _read_links(
    text: str, references: dict[str, _Destination]
) -> tuple[tuple[LocalLink, ...], tuple[str, ...]]:
    visible = _without_inline_examples(text, openings=_INLINE_LITERAL_RE)
    links: list[LocalLink] = []
    errors: list[str] = []

    for match in _link_matches(visible):
        if _PARAGRAPH_BREAK_RE.search(text, match.start(), match.end()):
            continue
        prefix = ""
        if match.group(2) is not None:
            raw_destination = text[match.start(2) : match.end(2)]
            try:
                link, error = _parse_link_destination(raw_destination)
            except ValueError as exc:
                errors.append(str(exc))
                continue
        else:
            label = _reference_label(text, match)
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


def _heading_links(
    text: str, syntax: str, references: dict[str, _Destination]
) -> Iterator[tuple[int, int, str]]:
    for match in _link_matches(syntax):
        if match.group(2) is None:
            reference = references.get(
                _normalize_reference_label(_reference_label(text, match))
            )
            if reference is None or reference[1] is not None:
                continue
        else:
            try:
                _parse_link_destination(text[match.start(2) : match.end(2)])
            except ValueError:
                continue
        yield (
            match.start(),
            match.end(),
            _heading_text(text[match.start(1) : match.end(1)], references),
        )


def _markdown_punctuation(character: str) -> bool:
    return character in punctuation or category(character).startswith(("P", "S"))


@dataclass(frozen=True, slots=True, kw_only=True)
class _EmphasisOpener:
    start: int
    end: int
    length: int
    can_close: bool


def _matching_emphasis_opener(
    openers: list[_EmphasisOpener],
    *,
    closer_length: int,
    closer_can_open: bool,
    after: int,
) -> int | None:
    for index in range(len(openers) - 1, -1, -1):
        opener = openers[index]
        if opener.start <= after:
            break
        # GFM tests the original run lengths, including any markers already used.
        if (
            (opener.can_close or closer_can_open)
            and (opener.length + closer_length) % 3 == 0
            and closer_length % 3 != 0
        ):
            continue
        return index
    return None


def _heading_emphasis(text: str) -> Iterator[tuple[int, int, str]]:
    # Asterisks matter here because a closed span can contain an unmatched
    # underscore. For example, *_word* tail_ retains both underscores.
    openers: dict[str, list[_EmphasisOpener]] = {"_": [], "*": []}
    rejected_through: dict[tuple[str, bool, int], int] = {}
    for run in re.finditer(r"_+|\*+", text):
        start, end = run.span()
        marker = text[start]
        if _is_escaped(text, start):
            start += 1
        if start == end:
            continue
        before = text[start - 1] if start else " "
        after = text[end : end + 1] or " "
        before_punctuation = _markdown_punctuation(before)
        after_punctuation = _markdown_punctuation(after)
        opens = not after.isspace() and (
            not after_punctuation or before.isspace() or before_punctuation
        )
        closes = not before.isspace() and (
            not before_punctuation or after.isspace() or after_punctuation
        )
        may_open = opens and (marker == "*" or not closes or before_punctuation)
        may_close = closes and (marker == "*" or not opens or after_punctuation)
        length = end - start
        same = openers[marker]
        other = openers["*" if marker == "_" else "_"]
        if may_close:
            key = (marker, may_open, length % 3)
            after_rejected = rejected_through.get(key, -1)
            while start < end and same:
                index = _matching_emphasis_opener(
                    same,
                    closer_length=length,
                    closer_can_open=may_open,
                    after=after_rejected,
                )
                if index is None:
                    # A later closer with the same flanking and remainder cannot
                    # pair with these earlier runs either.
                    rejected_through[key] = max(after_rejected, same[-1].start)
                    break
                opener = same[index]
                del same[index:]
                while other and other[-1].start > opener.start:
                    other.pop()
                used = min(end - start, opener.end - opener.start)
                yield opener.end - used, opener.end, ""
                yield start, start + used, ""
                if opener.end - used > opener.start:
                    same.append(replace(opener, end=opener.end - used))
                start += used
        if start < end and may_open:
            same.append(
                _EmphasisOpener(
                    start=start, end=end, length=length, can_close=may_close
                )
            )


def _heading_text(text: str, references: dict[str, _Destination]) -> str:
    replacements: list[tuple[int, int, str]] = []
    # Punctuation keeps delimiter boundaries around code, autolinks and comments.
    syntax = list(text)
    for start, end, marker in _inline_spans(text, _INLINE_LITERAL_RE):
        literal = (
            "" if marker == "<!--" else text[start + len(marker) : end - len(marker)]
        )
        if literal.startswith(" ") and literal.endswith(" ") and literal.strip(" "):
            literal = literal[1:-1]
        replacements.append((start, end, literal))
        syntax[start:end] = "!" * (end - start)
    for start, end, label in _heading_links(text, "".join(syntax), references):
        replacements.append((start, end, label))
        syntax[start:end] = "!" * (end - start)
    replacements.extend(_heading_emphasis("".join(syntax)))

    # Normalize each plain text span before joining. Code keeps its spaces and
    # a hidden comment can leave a space on each side in the visible heading.
    parts: list[str] = []
    cursor = 0
    for start, end, visible in sorted(replacements):
        if start < cursor:
            continue  # A link's label was rendered as a separate span.
        parts.extend((re.sub(r"\s+", " ", unescape(text[cursor:start])), visible))
        cursor = end
    parts.append(re.sub(r"\s+", " ", unescape(text[cursor:])))
    return "".join(parts)


def _heading_slug(value: str, references: dict[str, _Destination]) -> str:
    heading = re.sub(r"[ \t]+#+[ \t]*$", "", value.strip())
    words = _heading_text(heading, references).strip()
    slug = "".join(
        character for character in words if character.isalnum() or character in " -_"
    )
    return slug.lower().replace(" ", "-")


def heading_anchors(text: str) -> frozenset[str]:
    lines, references = _read_references(list(_block_lines(text)))
    anchors: set[str] = set()
    next_suffix: dict[str, int] = {}
    for match in _ATX_HEADING_RE.finditer(_visible_source(lines)):
        base = _heading_slug(match.group(1), references)
        if not base:
            continue
        suffix = next_suffix.get(base, 0)
        slug = f"{base}-{suffix}" if suffix else base
        while slug in anchors:
            suffix += 1
            slug = f"{base}-{suffix}"
        next_suffix[base] = suffix + 1
        anchors.add(slug)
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


@dataclass(frozen=True, slots=True, kw_only=True)
class MarkdownSection:
    _lines: list[_BlockLine]

    @property
    def text(self) -> str:
        return _visible_source(self._lines)

    def tables(
        self, *, expected_columns: tuple[str, ...] | None = None
    ) -> tuple[MarkdownTable, ...]:
        return tuple(
            table
            for _, _, table in _table_spans(
                self._lines, expected_columns=expected_columns
            )
        )


def markdown_section(text: str, heading: str) -> MarkdownSection | None:
    lines = list(_block_lines(text))
    start_heading = re.compile(rf"##[ \t]+{re.escape(heading)}[ \t]*")
    start = None
    for index, line in enumerate(lines):
        if line.body is None or line.nested:
            continue
        raw = line.source.rstrip("\r\n")
        if start is None:
            if start_heading.fullmatch(raw):
                start = index + 1
        elif re.match(r"^#{1,2}[ \t]+", raw):
            return MarkdownSection(_lines=lines[start:index])
    return MarkdownSection(_lines=lines[start:]) if start is not None else None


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


type _Container = int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _BlockLine:
    source: str
    body: str | None
    scope: int
    nested: bool
    continues_paragraph: bool = False
    lazy: bool = False
    table_delimiter: bool = False


def _quote_body(line: str) -> str | None:
    marker = _QUOTE_PREFIX_RE.match(line)
    if marker is None or len(marker.group(1).expandtabs(4)) > 3:
        return None
    return line[marker.end() :]


def _remove_indent(line: str, columns: int) -> str | None:
    width = 0
    for index, character in enumerate(line):
        if character == " ":
            width += 1
        elif character == "\t":
            width += 4 - width % 4
        else:
            return None
        if width >= columns:
            return " " * (width - columns) + line[index + 1 :]
    return ""


def _continue_containers(text: str, containers: list[_Container]) -> tuple[int, str]:
    for index, indent in enumerate(containers):
        body = _quote_body(text) if indent is None else _remove_indent(text, indent)
        if body is None:
            return index, text
        text = body
    return len(containers), text


def _start_container(line: str, *, interrupting: bool) -> tuple[_Container, str] | None:
    quote = _quote_body(line)
    if quote is not None:
        return None, quote
    match = _LIST_PREFIX_RE.match(line)
    if match is None or _prose_boundary(line):
        return None
    indent = len(match.group(1).expandtabs(4))
    if indent > 3:
        return None
    marker = match.group(2)
    body = line[match.end() :]
    if interrupting and (not body or (marker[-1] in ".)" and int(marker[:-1]) != 1)):
        return None
    marker_end = indent + len(marker)
    content_indent = len(line[: match.end()].expandtabs(4))
    if content_indent > marker_end + 4:
        return marker_end + 1, line[match.start(3) + 1 :]
    return max(content_indent, marker_end + 1), body


def _example_closer(body: str) -> re.Pattern[str] | None:
    if _COMMENT_START_RE.match(body):
        return _COMMENT_END_RE
    opening = _FENCE_RE.fullmatch(body)
    if opening is None:
        return None
    fence, info = opening.groups()
    if fence.startswith("`") and "`" in info:
        return None
    return re.compile(r"^ {0,3}" + re.escape(fence[0]) + rf"{{{len(fence)},}}[ \t]*$")


def _table_delimiter(columns: tuple[str, ...], body: str, *, minimum: int) -> bool:
    separator = _pipe_cells(body)
    return (
        separator is not None
        and len(columns) == len(separator)
        and all(re.fullmatch(rf":?-{{{minimum},}}:?", cell) for cell in separator)
    )


def _following_paragraph_lines(
    sources: list[str], start: int, containers: list[_Container]
) -> Iterator[str]:
    for index in range(start, len(sources)):
        matched, body = _continue_containers(sources[index].rstrip("\r\n"), containers)
        if (
            _prose_boundary(body)
            or _example_closer(body) is not None
            or _start_container(body, interrupting=matched == len(containers))
            is not None
        ):
            return
        yield body


def _block_lines(text: str) -> Iterator[_BlockLine]:
    """Track each quote and list item before interpreting the content of a line."""
    # None represents a block quote. List items require their content indentation
    # on later lines, in order from the outermost container to the innermost.
    containers: list[_Container] = []
    scope = 0
    paragraph: list[str] = []
    paragraph_has_inline_examples = False
    visible_paragraph: list[str] | None = None
    table = False
    example: re.Pattern[str] | None = None
    previous: _BlockLine | None = None
    sources = text.splitlines(keepends=True)
    for index, source in enumerate(sources):
        raw = source.rstrip("\r\n")
        matched, body = _continue_containers(raw, containers)
        leaving = matched < len(containers)
        if example is not None and not leaving:
            if example.search(body):
                example = None
            yield _BlockLine(
                source=source, body=None, scope=scope, nested=bool(containers)
            )
            continue
        example = None
        current = _start_container(body, interrupting=bool(paragraph) and not leaving)
        closer = _example_closer(body)
        lazy = (
            leaving
            and bool(paragraph)
            and current is None
            and closer is None
            and not _prose_boundary(body)
        )
        if not lazy and (leaving or current is not None):
            del containers[matched:]
            while current is not None:
                container, body = current
                containers.append(container)
                current = _start_container(body, interrupting=False)
            scope += 1
            paragraph.clear()
            table = False
            closer = _example_closer(body)

        hidden = closer is not None or (
            not paragraph and body.strip() != "" and _remove_indent(body, 4) is not None
        )
        if closer is not None:
            if closer is not _COMMENT_END_RE or not closer.search(body):
                example = closer
        if hidden or _prose_boundary(body):
            paragraph.clear()
            table = False
            line = _BlockLine(
                source=source,
                body=None if hidden else body,
                scope=scope,
                nested=bool(containers),
            )
        else:
            if not paragraph:
                paragraph_has_inline_examples = False
                visible_paragraph = None
            delimiter = False
            if (
                paragraph
                and not lazy
                and previous is not None
                and not previous.lazy
                and previous.body is not None
                and (columns := _pipe_cells(previous.body)) is not None
            ):
                delimiter = _table_delimiter(columns, body, minimum=1)
                if delimiter and paragraph_has_inline_examples:
                    # An apparent header can be inside an inline example that
                    # closes later in the same paragraph.
                    if visible_paragraph is None:
                        tail = _following_paragraph_lines(
                            sources, index + 1, containers
                        )
                        visible_paragraph = _without_inline_examples(
                            "\n".join([*paragraph, body, *tail])
                        ).split("\n")
                    delimiter = "|" in visible_paragraph[len(paragraph) - 1]
            line = _BlockLine(
                source=source,
                body=body,
                scope=scope,
                nested=bool(containers),
                continues_paragraph=bool(paragraph) and not delimiter,
                lazy=lazy,
                table_delimiter=delimiter,
            )
            table = table or delimiter
            # Table rows must explicitly continue their quote or list item.
            if table:
                paragraph.clear()
            else:
                paragraph.append(body)
                paragraph_has_inline_examples = (
                    paragraph_has_inline_examples
                    or _INLINE_EXAMPLE_RE.search(body) is not None
                )
        yield line
        previous = line


def _prose_blocks(lines: list[_BlockLine]) -> Iterator[str]:
    paragraph: list[str] = []
    for line in lines:
        if paragraph and not line.continues_paragraph:
            yield "\n".join(paragraph)
            paragraph.clear()
        paragraph.append(line.body or "")
    if paragraph:
        yield "\n".join(paragraph)


def _table_spans(
    lines: list[_BlockLine],
    *,
    expected_columns: tuple[str, ...] | None = None,
    minimum: int = 3,
) -> Iterator[tuple[int, int, MarkdownTable]]:
    visible_lines = (
        "\n".join(
            _without_inline_examples(block) for block in _prose_blocks(lines)
        ).split("\n")
        if expected_columns is not None
        else []
    )
    index = 0
    while index < len(lines):
        line = lines[index]
        columns = _pipe_cells(line.body or "")
        if columns is None or line.lazy or _prose_boundary(line.body or ""):
            index += 1
            continue
        following = lines[index + 1] if index + 1 < len(lines) else None
        if (
            following is None
            or following.scope != line.scope
            or not following.table_delimiter
        ):
            if columns == expected_columns and "|" in visible_lines[index]:
                yield index, index + 1, MarkdownTable(columns=columns, rows=None)
            index += 1
            continue
        start = index
        index += 2
        rows: list[tuple[str, ...]] = []
        while index < len(lines):
            row = lines[index]
            body = row.body or ""
            if row.scope != line.scope or row.lazy or _prose_boundary(body):
                break
            rows.append(_pipe_cells(body) or (body.strip(),))
            index += 1
        if minimum == 1 or _table_delimiter(
            columns, following.body or "", minimum=minimum
        ):
            yield start, index, MarkdownTable(columns=columns, rows=tuple(rows))
        elif expected_columns is not None:
            yield start, index, MarkdownTable(columns=columns, rows=None)


def _link_scopes(lines: list[_BlockLine]) -> Iterator[str]:
    cursor = 0
    for start, end, table in _table_spans(lines, minimum=1):
        yield from _prose_blocks(lines[cursor:start])
        yield from table.columns
        assert table.rows is not None
        for row in table.rows:
            yield from row[: len(table.columns)]
        cursor = end
    yield from _prose_blocks(lines[cursor:])


def markdown_tables(
    text: str, *, expected_columns: tuple[str, ...] | None = None
) -> tuple[MarkdownTable, ...]:
    """Read pipe tables and retain requested headers even without a delimiter."""
    return MarkdownSection(_lines=list(_block_lines(text))).tables(
        expected_columns=expected_columns
    )
