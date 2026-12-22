# test/test_markdown.py
from __future__ import annotations

import pytest

from nox_python_standards.markdown import (
    LocalLink,
    MarkdownLinks,
    heading_anchors,
    markdown_tables,
)


def markdown_links(text: str) -> tuple[tuple[LocalLink, ...], tuple[str, ...]]:
    parsed = MarkdownLinks.create(text)
    return parsed.links, parsed.errors


@pytest.mark.parametrize(
    "usage",
    [
        "[Guide](docs/GUIDE.md#details)",
        "[Guide][route]",
        "[route][]",
        "[Guide][ ROUTE ]",
        "[A `code` label][route]",
        "[A `code` label](docs/GUIDE.md#details)",
        "[A `multiline\ncode\nlabel`](docs/GUIDE.md#details)",
        "[A multiline\nlabel][route]",
        "[Guide][\nroute\n]",
        "[Guide](\n  docs/GUIDE.md#details\n)",
        "[Guide](\n  <docs/GUIDE.md#details>\n  'Title'\n)",
        "[Guide](<docs/GUIDE.md#details> 'Title')",
        '[Guide](docs/GUIDE.md#details "Title (example)")',
        "[Guide](docs/GUIDE.md#details (Title))",
    ],
)
def test_rendered_links_resolve_destinations(usage: str) -> None:
    links, errors = markdown_links(
        f'{usage}\n\n[route]: docs/GUIDE.md#details "Title"\n[unused]: absent.md\n'
    )
    assert not errors
    assert [link.destination for link in links] == ["docs/GUIDE.md#details"]
    assert links[0].path_text == "docs/GUIDE.md"
    assert links[0].fragment == "details"


@pytest.mark.parametrize("reference", [False, True], ids=["inline", "reference"])
@pytest.mark.parametrize("angle", [False, True], ids=["bare", "angle"])
@pytest.mark.parametrize(
    ("destination", "path", "fragment"),
    [
        ("guide[1].md", "guide[1].md", None),
        (r"guide\[1].md", "guide[1].md", None),
        (r"guide\[1\].md", "guide[1].md", None),
        ("guide%5B1%5D.md", "guide[1].md", None),
        (r"my\_guide.md", "my_guide.md", None),
        (r"guide\(draft\).md", "guide(draft).md", None),
        (r"guide\<draft\>.md", "guide<draft>.md", None),
        (r"guide\\_notes.md", r"guide\_notes.md", None),
        (r"guide\q.md", r"guide\q.md", None),
        (r"guide\é.md", r"guide\é.md", None),
        ("guide%5C_notes.md", r"guide\_notes.md", None),
        (r"guide\%23notes.md", "guide#notes.md", None),
        ("guide%2523notes.md", "guide%23notes.md", None),
        (r"guide.md\?mode=brief\#setup\_1", "guide.md", "setup_1"),
    ],
)
def test_link_destinations_resolve_escapes_once(
    destination: str, path: str, fragment: str | None, angle: bool, reference: bool
) -> None:
    target = f"<{destination}>" if angle else destination
    invocation = (
        f'[Read][route] [After](after.md)\n\n[route]: {target} "Title (note)"'
        if reference
        else f'[Read]({target} "Title (note)") [After](after.md)'
    )
    links, errors = markdown_links(invocation)
    assert not errors
    assert links == (
        LocalLink(destination=destination, path_text=path, fragment=fragment),
        LocalLink(destination="after.md", path_text="after.md", fragment=None),
    )


@pytest.mark.parametrize(
    "destination",
    [
        r"https\://example.invalid/guide\[1\].md",
        r"https\://example.invalid/guide_(draft)",
        r"\/site/guide.md",
    ],
)
def test_classification_uses_the_unescaped_destination(destination: str) -> None:
    assert markdown_links(f"[Read]({destination})") == ((), ())
    assert markdown_links(f"[Read][route]\n\n[route]: {destination}") == ((), ())


def test_image_destinations_use_the_same_escapes() -> None:
    destination = r"icons/guide\[1\].png"
    assert markdown_links(f"![Guide]({destination})") == (
        (
            LocalLink(
                destination=destination,
                path_text="icons/guide[1].png",
                is_image=True,
                fragment=None,
            ),
        ),
        (),
    )


@pytest.mark.parametrize(
    "text",
    [
        "[unused]: absent.md\n",
        "[unused]:\n",
        "`[Example](absent.md)`",
        "``[Example](absent.md) with ` inside``",
        "`multiline\n[Example](absent.md)\nspan`",
        "`[Example][ref]`\n[ref]: absent.md\n",
        "`[ref][]`\n[ref]: absent.md\n",
        "`[Example][undefined]`",
        "```md\n[Example](absent.md)\n```\n",
        "~~~md\n[Example][undefined]\n~~~\n",
        "````md\n```\n[Example](absent.md)\n````\n",
        "~~~md\n~~~ not a closing fence\n[Example](absent.md)\n~~~\n",
        "```md\n~~~\n[Example](absent.md)\n```\n",
        r"\[Example](absent.md)",
        r"\[Example][undefined]",
        "[Example\n\n](absent.md)",
        "[Guide][two\n\nlines]\n\n[two lines]: absent.md",
        "[Guide][two\n## Heading\nlines]\n\n[two ## Heading lines]: absent.md",
        "[Guide](\n\nabsent.md\n)",
        "[Example\n```\ncode\n```\n](absent.md)",
        "Prose <!-- [Example](absent.md) -->.",
        "<!--\n```\n[Example][undefined]\n-->\n",
        "<!--\n[ref]: absent.md\n-->\n",
        "[Outside](https://example.invalid/title_(example))",
    ],
)
def test_non_navigation_does_not_produce_links_or_errors(text: str) -> None:
    assert markdown_links(text) == ((), ())


def test_each_reference_occurrence_resolves_once_and_first_definition_wins() -> None:
    links, errors = markdown_links(
        "[First][route] and [route][]\n\n[route]: first.md\n[ROUTE]: second.md\n"
    )
    assert not errors
    assert [link.destination for link in links] == ["first.md", "first.md"]


def test_collapsed_reference_preserves_inline_code_in_its_label() -> None:
    links, errors = markdown_links("[Read `code`][]\n\n[Read `code`]: guide.md\n")
    assert not errors
    assert [link.destination for link in links] == ["guide.md"]


def test_escaped_reference_labels_keep_their_original_identity() -> None:
    links, errors = markdown_links(
        r"[Read][CMD\[1\]] and [cmd\[1\]][] and [Other][cmd..1..]"
        "\n\n"
        r'[cmd\[1\]]: guide.md#setup "Title [with brackets]"'
        "\n[cmd..1..]: other.md\n"
    )
    assert not errors
    assert [link.destination for link in links] == [
        "guide.md#setup",
        "guide.md#setup",
        "other.md",
    ]


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        ("<https://example.invalid/?q=[Guide](missing.md)>", []),
        ("<https://example.invalid/?q=[Guide][undefined]>[Next](next.md)", ["next.md"]),
        (
            '[Guide](<https://example.invalid/?q=[Guide](missing.md)> "Title (manual)")'
            "[Next](next.md)",
            ["next.md"],
        ),
        (r"\<https://example.invalid/?q=[Guide](guide.md)>", ["guide.md"]),
    ],
)
def test_external_autolinks_do_not_contribute_local_links(
    usage: str, expected: list[str]
) -> None:
    links, errors = markdown_links(usage)
    assert not errors
    assert [link.destination for link in links] == expected
    assert all(not link.is_image for link in links)


@pytest.mark.parametrize(
    "definition",
    ["`[ref]: guide.md`", "```\n[ref]: guide.md\n```", "<!--\n[ref]: guide.md\n-->"],
)
def test_definition_in_code_does_not_resolve_a_reference(definition: str) -> None:
    links, errors = markdown_links(f"[Guide][ref]\n\n{definition}\n")
    assert not links
    assert errors == ("undefined link reference: [ref]",)


def test_used_reference_with_invalid_destination_is_reported() -> None:
    links, errors = markdown_links("[Guide][ref]\n\n[ref]:\n")
    assert not links
    assert errors == ("reference [ref] has empty link destination",)


def test_external_reference_has_no_local_navigation() -> None:
    assert markdown_links("[Guide][ref]\n\n[ref]: https://example.invalid/\n") == (
        (),
        (),
    )


def test_reference_definition_cannot_interrupt_a_paragraph() -> None:
    parsed = MarkdownLinks.create("[Guide][ref]\n[ref]: guide.md\n")
    assert not parsed.links
    assert parsed.errors == ("undefined link reference: [ref]",)
    assert not parsed.in_cell("[Guide][ref]")


@pytest.mark.parametrize(
    "first",
    ["Prose\n[ref]: wrong.md", '[ref]: wrong.md "Title" with trailing text'],
)
def test_first_valid_definition_wins_after_heading(first: str) -> None:
    text = f"{first}\n## Routes\n[ref]: guide.md\n[REF]: later.md\n\n[Guide][ref]"
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


def test_code_delimiters_in_other_blocks_cannot_hide_a_reference_definition() -> None:
    links, errors = markdown_links(
        "[Guide][ref]\n\n`open\n## Heading\n[ref]: guide.md\nclose`"
    )
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


@pytest.mark.parametrize(
    "destination",
    [
        "guide.md title",
        'guide.md "unclosed',
        '<guide.md>"Title"',
        'guide.md "Title" extra',
    ],
)
def test_malformed_title_cannot_create_a_route(destination: str) -> None:
    for text in (f"[Guide]({destination})", f"[Guide][ref]\n\n[ref]: {destination}"):
        links, errors = markdown_links(text)
        assert not links
        assert len(errors) == 1
        assert "link title" in errors[0]


def test_comment_markers_in_code_do_not_hide_links() -> None:
    links, errors = markdown_links("`<!--` [Guide](guide.md) <!-- omitted -->")
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


def test_code_in_link_label_cannot_create_a_nested_link() -> None:
    links, errors = markdown_links("[`[Example](absent.md)`](guide.md)")
    assert not errors
    assert [link.destination for link in links] == ["guide.md"]


def test_unclosed_code_span_and_escaped_backtick_do_not_hide_links() -> None:
    links, errors = markdown_links(r"\` and `` [Guide](guide.md)")
    assert not errors
    assert [link.destination for link in links] == ["guide.md"]


def test_escaped_backslash_does_not_escape_a_link() -> None:
    links, errors = markdown_links(r"\\[Guide](guide.md)")
    assert not errors
    assert [link.destination for link in links] == ["guide.md"]


@pytest.mark.parametrize(
    "usage",
    [
        r"\[CLI\][Guide](guide.md)",
        r"\[CLI\][Guide][route]",
        r"[Guide \[CLI\]](guide.md)",
    ],
)
def test_escaped_brackets_preserve_links(usage: str) -> None:
    links, errors = markdown_links(usage + "\n\n[route]: guide.md")
    assert not errors
    assert [link.destination for link in links] == ["guide.md"]


def test_backticks_cannot_hide_navigation_in_another_paragraph() -> None:
    links, errors = markdown_links("`open\n\n[Guide](guide.md)\n\nclose`")
    assert not errors
    assert [link.destination for link in links] == ["guide.md"]


@pytest.mark.parametrize(
    "text",
    [
        "- [Guide\n- continued](guide.md)",
        "1. [Guide\n2. continued](guide.md)",
        "- [Guide\n    - continued](guide.md)",
        "- 1. [Guide\n  2. continued](guide.md)",
        "- [Guide\n-\n  continued](guide.md)",
        "[Guide\n> continued](guide.md)",
        "> [Guide\n> > continued](guide.md)",
        "> [Guide\n>\n> continued](guide.md)",
        "> Summary\n>\n[Guide\n> continued](guide.md)",
        "> # Summary\n[Guide\n> continued](guide.md)",
        "> ---\n[Guide\n> continued](guide.md)",
        "> - [Guide\n> - continued](guide.md)",
        "> - [Guide\n- continued](guide.md)",
        "> > [Guide\n> 2. continued](guide.md)",
        "- > [Guide\n> continued](guide.md)",
        "10. > 11. > [Guide\n    > 12. > continued](guide.md)",
        "> | Task | Read |\n> | --- | --- |\n> | A | Pending |\n"
        "[Guide\n> continued](guide.md)",
        "10. > - [Guide\n    > - continued](guide.md)",
    ],
)
def test_links_cannot_cross_list_items_or_blockquote_boundaries(text: str) -> None:
    assert markdown_links(text) == ((), ())


@pytest.mark.parametrize(
    "text",
    [
        "- [Guide\n  continued](guide.md)",
        "1. [Guide\n   continued](guide.md)",
        "- [Guide\ncontinued](guide.md)",
        "[Guide\n2. continued](guide.md)",
        "> -\n[Guide\n2. continued](guide.md)",
        "- [Guide\n    2. continued](guide.md)",
        "> [Guide\n> continued](guide.md)",
        "> [Guide\ncontinued](guide.md)",
        "> > [Guide\n> continued](guide.md)",
        "- > [Guide\n  > continued](guide.md)",
        "> [Guide](\n> guide.md\n> )",
        "10. > [Guide](\n    > guide.md\n    > )",
        "10. > 11. > [Guide](\n    >     > guide.md\n    >     > )",
        "- > > [Guide\n  > > continued](guide.md)",
        "- > [Guide\ncontinued](guide.md)",
        "> [Guide][first\n> steps]\n\n[first steps]: guide.md",
    ],
)
def test_wrapped_links_within_a_paragraph_still_resolve(text: str) -> None:
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


@pytest.mark.parametrize(
    "example",
    [
        "> ```md\n> - [Hidden](absent.md)\n> ```\n",
        "> ```md\n> > ```\n> - [Hidden](absent.md)\n> ```\n",
        "> ```md\n> - [Hidden](absent.md)\n",
        "> <!--\n> - [Hidden](absent.md)\n> -->\n",
    ],
)
def test_quoted_examples_hide_links_without_hiding_the_next_paragraph(
    example: str,
) -> None:
    links, errors = markdown_links(example + "[Guide](guide.md)")
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


@pytest.mark.parametrize(
    "text",
    [
        "> - ```md\n>   [Hidden](absent.md)\n>   ```\n> - [Guide](guide.md)",
        "- > ```md\n  > [Hidden](absent.md)\n  > ```\n- [Guide](guide.md)",
        "> - ```md\n>   > ```\n>   [Hidden](absent.md)\n>   ```\n> - [Guide](guide.md)",
        "> - ```md\n>   [Hidden](absent.md)\n> - [Guide](guide.md)",
        "- ```md\n  [Hidden](absent.md)\n[Guide](guide.md)",
        "> - <!--\n>   - [Hidden](absent.md)\n>   -->\n> - [Guide](guide.md)",
        "> - <!--\n>   [Hidden](absent.md)\n> - [Guide](guide.md)",
        "- > <!--\n  > [Hidden](absent.md)\n> [Guide](guide.md)",
    ],
)
def test_nested_examples_follow_the_enclosing_list_item_and_quote(text: str) -> None:
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


def test_link_fragments_resolve_references_in_the_full_document_context() -> None:
    parsed = MarkdownLinks.create("[route]: guide.md#details")
    links = parsed.in_cell("[Guide][route]")
    assert [link.destination for link in links] == ["guide.md#details"]


@pytest.mark.parametrize(
    "row", ["| [Label | text](absent.md) |", "| [Label][named | route] |"]
)
def test_links_cannot_span_table_cells(row: str) -> None:
    text = "| Task | Read |\n| --- | --- |\n" + row + "\n\n[named | route]: absent.md\n"
    assert markdown_links(text) == ((), ())


def test_incomplete_link_does_not_consume_the_next_paragraph() -> None:
    links, errors = markdown_links("[Incomplete](\n\n[Guide](guide.md)\n")
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]


@pytest.mark.parametrize("syntax", ["![Guide](guide.md)", "![Guide][route]"])
def test_images_are_distinguished_from_navigation(syntax: str) -> None:
    parsed = MarkdownLinks.create("[route]: guide.md")
    links = parsed.in_cell(syntax)
    assert links[0].is_image


def test_escaped_image_marker_preserves_a_normal_link() -> None:
    links, errors = markdown_links(r"\![Guide](guide.md)")
    assert not errors
    assert not links[0].is_image


def test_heading_markers_require_whitespace_in_the_original_line() -> None:
    assert heading_anchors(
        "##<!-- TODO --> Details\n## De<!-- heading note -->tails\n"
        "## Overview <!-- heading note -->\n"
    ) == {"details", "overview"}


# Heading IDs verified with pandoc 3.1.11.1 (pandoc -f gfm -t html).
@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("## python_tools", "python_tools"),
        ("## Install __python_tools__", "install-python_tools"),
        ("## Run _with `_tool_`_", "run-with-_tool_"),
        (r"## Install \_tools\_", "install-_tools_"),
        ("## Use _[python_tools](tools.md)_", "use-python_tools"),
        (
            "## Use [_Sync_ `python_tools`][ref]\n\n[ref]: sync.md",
            "use-sync-python_tools",
        ),
        ("## [Sync][cmd]\n\nNotes.\n[cmd]: commands.md", "synccmd"),
        ("## Setup    &    usage", "setup--usage"),
        ("## *_tools* usage_", "_tools-usage_"),
        ("## İstanbul", "i\u0307stanbul"),
    ],
)
def test_heading_anchors_keep_visible_text(heading: str, expected: str) -> None:
    assert heading_anchors(heading) == {expected}


def test_heading_can_pair_runs_with_lengths_divisible_by_three() -> None:
    assert heading_anchors("## Use ___`left`___`right`___") == {"use-leftright___"}


def test_heading_anchors_disambiguate_after_removing_markup() -> None:
    assert heading_anchors(
        "## Details-1\n## Details\n## _Details_\n"
        "```md\n## Hidden\n```\n<!--\n## Also hidden\n-->\n"
        "## [Details][ref]\n\n[ref]: guide.md\n"
    ) == {"details", "details-1", "details-2", "details-3"}


def test_categorized_pipe_tables_retain_cell_contents() -> None:
    tables = markdown_tables("""\
## First
| Doc | Authority |
| --- | :---: |
| [Guide](GUIDE.md) | `src/example.py` |

## Second
Doc | Status
:--- | ---:
[Plan][plan] | Planned (not implemented)
""")
    assert len(tables) == 2
    assert tables[0].columns == ("Doc", "Authority")
    assert tables[0].rows == (("[Guide](GUIDE.md)", "`src/example.py`"),)
    assert tables[1].rows == (("[Plan][plan]", "Planned (not implemented)"),)


@pytest.mark.parametrize(
    "text",
    [
        "| Doc | Status |\n| Guide | Current |\n",
        "| Doc | Status |\n| --- |\n",
        "| Doc | Status |\n| -- | --- |\n",
        "| Doc | Status |\n| --- | --- <!-- note --> |\n| Guide | Current |\n",
        "```md\n| Doc |\n| --- |\n| Guide |\n```",
        "`\n| Doc |\n| --- |\n| Guide |\n`",
    ],
)
def test_non_tables_and_code_examples_are_not_tables(text: str) -> None:
    assert markdown_tables(text) == ()


def test_pipe_table_empty_cells_and_malformed_rows_are_retained() -> None:
    tables = markdown_tables(
        "| Doc | Status |\n| --- | --- |\n| Guide | |\n| extra | cells | here |\n"
    )
    assert tables[0].rows == (("Guide", ""), ("extra", "cells", "here"))


@pytest.mark.parametrize(
    ("first", "continuation"),
    [("", ""), ("> ", "> "), ("- ", "  "), ("> - ", ">   "), ("- > ", "  > ")],
)
def test_table_link_extraction_uses_the_rendered_columns(
    first: str, continuation: str
) -> None:
    text = (
        f"{first}| Task | Read |\n{continuation}| --- | --- |\n"
        f"{continuation}| A | [Guide](guide.md) | [Hidden][undefined] |\n"
    )
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]
    assert markdown_tables(text)[0].rows == (
        ("A", "[Guide](guide.md)", "[Hidden][undefined]"),
    )


def test_short_delimiter_limits_navigation_to_rendered_cells() -> None:
    text = "> | Task | Read |\n> | - | -- |\n> | A | Pending | [Hidden][undefined] |"
    assert markdown_links(text) == ((), ())
    assert markdown_tables(text) == ()
    table = markdown_tables(text, expected_columns=("Task", "Read"))[0]
    assert table.rows is None


@pytest.mark.parametrize("intro", ["Intro", "Intro `code`", "Intro `unclosed"])
def test_table_after_prose_ends_before_numbered_list(intro: str) -> None:
    text = (
        f"{intro}\n| Doc |\n| --- |\n| [Guide](guide.md) |\n"
        "2. API | [Numbered](api.md)\n"
    )
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md", "api.md"]
    assert markdown_tables(text)[0].rows == (("[Guide](guide.md)",),)


def test_inline_code_table_example_keeps_the_numbered_text_in_the_example() -> None:
    text = (
        "Intro `first line\n| Doc |\n| --- |\n| [Hidden](hidden.md) |\n"
        "2. API | [Also hidden](absent.md)`\n\n[Guide](guide.md)\n"
    )
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md"]
    assert markdown_tables(text, expected_columns=("Doc",)) == ()


def test_table_after_prose_ends_before_a_numbered_fence() -> None:
    text = (
        "Intro\n| Doc |\n| --- |\n| [Guide](guide.md) |\n"
        "2. ```md\n   [Hidden](absent.md)\n   ```\n"
        "3. [Numbered](api.md)\n"
    )
    links, errors = markdown_links(text)
    assert not errors
    assert [link.path_text for link in links] == ["guide.md", "api.md"]
