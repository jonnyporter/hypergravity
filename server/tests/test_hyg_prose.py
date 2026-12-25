"""Tests for the streaming markdown writer."""

import pytest

from hypergravity_server.hyg.prose import Prose

BOLD_ON = "\x1b[1m"
BOLD_OFF = "\x1b[22m"
DIM_ON = "\x1b[2m"
DIM_OFF = "\x1b[22m"
CODE_ON = "\x1b[38;5;105m"
CODE_OFF = "\x1b[39m"


def render(text: str, width: int = 80, *, color: bool = True, step: int | None = None) -> str:
    """Feed text into Prose in chunks of size step and return the full output."""
    out: list[str] = []
    writer = Prose(out.append, width, color=color)
    if step is None:
        writer.feed(text)
    else:
        for i in range(0, len(text), step):
            writer.feed(text[i : i + step])
    writer.end()
    return "".join(out)


def test_word_streams_as_soon_as_space_arrives() -> None:
    """Each word is written as soon as the space after it arrives."""
    out: list[str] = []
    writer = Prose(out.append, 80, color=True)

    writer.feed("hello")
    assert "".join(out) == ""
    writer.feed(" ")
    assert "".join(out) == "hello"

    writer.feed("world")
    assert "".join(out) == "hello"
    writer.feed(" ")
    assert "".join(out) == "hello world"

    writer.feed("**bold**")
    assert "".join(out) == "hello world"
    writer.feed(" ")
    assert "".join(out) == f"hello world {BOLD_ON}bold{BOLD_OFF}"

    writer.feed("`code`")
    assert "".join(out) == f"hello world {BOLD_ON}bold{BOLD_OFF}"
    writer.feed(" ")
    assert "".join(out) == f"hello world {BOLD_ON}bold{BOLD_OFF} {CODE_ON}code{CODE_OFF}"

    writer.end()
    assert "".join(out) == f"hello world {BOLD_ON}bold{BOLD_OFF} {CODE_ON}code{CODE_OFF}\n"


def test_empty_leading_trailing_blank_lines_and_double_end() -> None:
    """Empty inputs write nothing, and non-empty inputs end with one newline."""
    assert render("") == ""
    assert render("\n\n\n") == ""
    assert render("   \n\t \n") == ""
    assert render("\n\n  \nhello") == "hello\n"
    assert render("hello\n\n\n") == "hello\n"

    out: list[str] = []
    writer = Prose(out.append, 40, color=True)
    writer.feed("done")
    writer.end()
    writer.end()
    assert "".join(out) == "done\n"


def test_blank_lines_collapse_outside_fence() -> None:
    """Several blank or whitespace-only lines in a row become one blank line."""
    assert render("first\n\n\n\nsecond\n") == "first\n\nsecond\n"
    assert render("first\n   \n\t\n  \nsecond") == "first\n\nsecond\n"


def test_no_trailing_spaces_outside_fence() -> None:
    """Trailing spaces are stripped on normal, heading, list, and table lines."""
    text = "hello   \n# title   \n- item   \n| a | b |   \n"
    expected = f"hello\n{BOLD_ON}title{BOLD_OFF}\n- item\n| a | b |\n"
    assert render(text, width=40, color=True) == expected
    assert render("-   \n", width=40, color=True) == "-\n"


def test_word_wrapping_and_long_words() -> None:
    """Whole words wrap at width and overlong words go intact on their own line."""
    assert render("one two three", width=7) == "one two\nthree\n"
    assert render("one two three", width=6) == "one\ntwo\nthree\n"
    assert render("superlongword", width=5) == "superlongword\n"
    assert render("hi superlongword ok", width=5) == "hi\nsuperlongword\nok\n"


def test_existing_indentation_kept() -> None:
    """Indented text keeps its indentation on wrapped lines."""
    assert render("    one two three", width=11) == "    one two\n    three\n"
    assert render("  alpha beta gamma", width=12) == "  alpha beta\n  gamma\n"


def test_list_hanging_indent() -> None:
    """Wrapped list items hang under the text of the item, including indented items."""
    assert render("- one two three", width=9) == "- one two\n  three\n"
    assert render("* one two three", width=9) == "* one two\n  three\n"
    assert render("1. one two three", width=10) == "1. one two\n   three\n"
    assert render("12. one two three", width=11) == "12. one two\n    three\n"
    assert render("  - one two three", width=11) == "  - one two\n    three\n"
    assert render("  * one two three", width=11) == "  * one two\n    three\n"
    assert render("  12. one two three", width=13) == "  12. one two\n      three\n"
    assert render("\t- one two three", width=17) == "\t- one two\n\t  three\n"
    # Overlong first word stays with its marker instead of leaving an orphan bullet.
    assert render("- superlongword next", width=8) == "- superlongword\n  next\n"
    # Non-list lines starting with digits or hyphens are not treated as lists.
    assert render("3.14 is pi", width=6) == "3.14\nis pi\n"
    assert render("-1 is low", width=5) == "-1 is\nlow\n"


def test_bold_and_code_with_color() -> None:
    """Bold and inline code are coloured without marks; other marks stay literal."""
    assert render("**bold**", color=True) == f"{BOLD_ON}bold{BOLD_OFF}\n"
    assert render("`code`", color=True) == f"{CODE_ON}code{CODE_OFF}\n"
    assert render("`a * b` and `**no**`", color=True) == (
        f"{CODE_ON}a * b{CODE_OFF} and {CODE_ON}**no**{CODE_OFF}\n"
    )
    assert render("``a ` b``", color=True) == f"{CODE_ON}a ` b{CODE_OFF}\n"
    assert render("a * b and 2 ** 3 and _under_ and *one*", color=True) == (
        "a * b and 2 ** 3 and _under_ and *one*\n"
    )
    assert render("**see `x * y` now**", color=True) == (
        f"{BOLD_ON}see {CODE_ON}x * y{CODE_OFF} now{BOLD_OFF}\n"
    )
    assert render("**`foo`**", color=True) == f"{BOLD_ON}{CODE_ON}foo{CODE_OFF}{BOLD_OFF}\n"
    assert render("**compute 2 ** 3**", color=True) == f"{BOLD_ON}compute 2 ** 3{BOLD_OFF}\n"
    assert render("***word***", color=True) == f"*{BOLD_ON}word{BOLD_OFF}*\n"
    assert render("**hello world**", width=8, color=True) == f"{BOLD_ON}hello\nworld{BOLD_OFF}\n"


def test_headings_with_color() -> None:
    """Headings of level 1 to 6 become bold without marks; other hashes stay literal."""
    assert render("# Title", color=True) == f"{BOLD_ON}Title{BOLD_OFF}\n"
    assert render("###### Deep", color=True) == f"{BOLD_ON}Deep{BOLD_OFF}\n"
    assert render("####### Seven", color=True) == "####### Seven\n"
    assert render("#nospace", color=True) == "#nospace\n"
    assert render("# Hello world", width=8, color=True) == f"{BOLD_ON}Hello\nworld{BOLD_OFF}\n"
    assert render("# Use `foo` here", color=True) == (
        f"{BOLD_ON}Use {CODE_ON}foo{CODE_OFF} here{BOLD_OFF}\n"
    )
    assert render("# A **bold** title", color=True) == f"{BOLD_ON}A bold title{BOLD_OFF}\n"


def test_color_false_keeps_all_marks() -> None:
    """With color=False all markdown marks stay intact and only wrapping applies."""
    text = "# Heading here\n\n- **bold** and `code` text\n\n```py\nx = 1\n```\n"
    out = render(text, width=16, color=False)
    assert "\x1b" not in out
    assert out == "# Heading here\n\n- **bold** and\n  `code` text\n\n```py\nx = 1\n```\n"


def test_unclosed_inline_marks_reset_at_line_end() -> None:
    """Unclosed bold or code ends at the end of the line or at end()."""
    assert render("**open bold\nplain", color=True) == f"{BOLD_ON}open bold{BOLD_OFF}\nplain\n"
    assert render("`open code\nplain", color=True) == f"{CODE_ON}open code{CODE_OFF}\nplain\n"
    assert render("**open bold ", color=True) == f"{BOLD_ON}open bold{BOLD_OFF}\n"
    assert render("`open code ", color=True) == f"{CODE_ON}open code{CODE_OFF}\n"


def test_fenced_code_blocks_and_streaming() -> None:
    """Fenced code dims fences, preserves body verbatim, and streams body chars."""
    text = "```python\n**raw** `raw`   \n\n\nvery long line that must never wrap\n```\n"
    expected = (
        f"{DIM_ON}```python{DIM_OFF}\n"
        "**raw** `raw`   \n"
        "\n"
        "\n"
        "very long line that must never wrap\n"
        f"{DIM_ON}```{DIM_OFF}\n"
    )
    assert render(text, width=10, color=True) == expected

    # Tilde fence with 3 leading spaces, not closed by backticks.
    tilde_text = "   ~~~\n```\nline\n   ~~~~\n"
    tilde_expected = f"{DIM_ON}   ~~~{DIM_OFF}\n```\nline\n{DIM_ON}   ~~~~{DIM_OFF}\n"
    assert render(tilde_text, width=10, color=True) == tilde_expected

    # Nested fence: 3 backticks do not close a 4-backtick fence.
    nested = "````md\n```py\nx = 1\n```\n````\n"
    nested_expected = (
        f"{DIM_ON}````md{DIM_OFF}\n```py\nx = 1\n```\n{DIM_ON}````{DIM_OFF}\n"
    )
    assert render(nested, width=10, color=True) == nested_expected

    # A fence line with trailing text inside a fence does not close it.
    not_close = "```\n```notclosing\n```\n"
    assert render(not_close, width=20, color=True) == (
        f"{DIM_ON}```{DIM_OFF}\n```notclosing\n{DIM_ON}```{DIM_OFF}\n"
    )

    # Four leading spaces before ``` is indented prose, not a fence.
    assert render("    ```code```\n", width=40, color=True) == (
        f"    {CODE_ON}code{CODE_OFF}\n"
    )

    # Unclosed fence at EOF still closes with one newline.
    assert render("```\nabc", width=10, color=True) == f"{DIM_ON}```{DIM_OFF}\nabc\n"

    # Characters inside fenced code stream immediately one by one.
    out: list[str] = []
    writer = Prose(out.append, 10, color=True)
    writer.feed("```\n")
    out.clear()
    writer.feed("a")
    assert "".join(out) == "a"
    writer.feed("b")
    assert "".join(out) == "ab"
    writer.feed("\n```")
    writer.end()
    assert "".join(out) == f"ab\n{DIM_ON}```{DIM_OFF}\n"


def test_tables_never_wrap() -> None:
    """Lines starting with | are never wrapped, keep internal spaces, and still style."""
    line = "| column one   | **column two** | `column three` |   \n"
    expected = (
        f"| column one   | {BOLD_ON}column two{BOLD_OFF} | {CODE_ON}column three{CODE_OFF} |\n"
    )
    assert render(line, width=10, color=True) == expected
    assert render(line, width=10, color=False) == (
        "| column one   | **column two** | `column three` |\n"
    )


def test_unicode_widths_and_escape_widths() -> None:
    """Wide chars are 2, combining marks are 0, and escape codes have zero width."""
    # Each CJK char has width 2: 3 chars = 6 columns.
    assert render("日本語 ab", width=6) == "日本語\nab\n"
    assert render("日本語 ab", width=9) == "日本語 ab\n"
    # Fullwidth Latin letters have width 2: 3 chars = 6 columns.
    assert render("ＡＢＣ x", width=7) == "ＡＢＣ\nx\n"
    assert render("ＡＢＣ x", width=8) == "ＡＢＣ x\n"
    # Combining acute accent has width 0: "cafe\u0301" has width 4.
    assert render("cafe\u0301 hi", width=7) == "cafe\u0301 hi\n"
    assert render("cafe\u0301 hi", width=6) == "cafe\u0301\nhi\n"
    # ANSI codes have zero width: "**hello** world" is 11 columns with color, 15 without.
    assert render("**hello** world", width=11, color=True) == (
        f"{BOLD_ON}hello{BOLD_OFF} world\n"
    )
    assert render("**hello** world", width=11, color=False) == "**hello**\nworld\n"


@pytest.mark.parametrize("color", [True, False])
def test_chunk_sizes_produce_identical_output(color: bool) -> None:
    """Feeding the same long markdown in pieces of 1, 2, 3, 7, and 1000 chars matches."""
    document = (
        "\n\n   \n"
        "# Streaming Markdown Guide\n\n\n"
        "Here is **bold text that wraps across lines** and `inline code with **marks**` "
        "plus 2 ** 3 and a * b and _plain_ words.   \n\n"
        "An **unclosed bold line\n"
        "And an `unclosed code line\n\n"
        "  Indented paragraph with 日本語 and cafe\u0301 and supercalifragilisticword "
        "to test wrapping.\n\n"
        "- First item with **bold** words that wrap cleanly under the text\n"
        "  * Nested star item with `code()` and more words to force a wrap\n"
        "  12. Numbered item with wide ＡＢＣ characters and extra words\n\n"
        "| Name   | Value       | Notes            |   \n"
        "| ------ | ----------- | ---------------- |\n"
        "| `foo`  | **42**      | never wraps here |\n\n"
        "```python\n"
        "def add(a, b):   \n"
        "\n"
        "\n"
        "    return a ** b  # keep **marks** and `ticks` and long lines intact\n"
        "```\n\n"
        "   ~~~~\n"
        "```\n"
        "still inside tilde fence\n"
        "   ~~~~~\n\n\n"
    )

    outputs = {
        step: render(document, width=28, color=color, step=step)
        for step in (1, 2, 3, 7, 1000)
    }
    baseline = outputs[1000]
    assert baseline
    for step, output in outputs.items():
        assert output == baseline, f"mismatch for piece size {step}"
