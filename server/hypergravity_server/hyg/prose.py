"""Streaming markdown formatter for the terminal."""

from collections.abc import Callable
from enum import Enum, auto
import unicodedata

_BOLD_ON = "\x1b[1m"
_BOLD_OFF = "\x1b[22m"
_DIM_ON = "\x1b[2m"
_DIM_OFF = "\x1b[22m"
_CODE_ON = "\x1b[38;5;105m"
_CODE_OFF = "\x1b[39m"


class _Mode(Enum):
    """Current line parser state."""

    LINE_START = auto()
    LINE_BODY = auto()
    FENCE_OPEN = auto()
    FENCE_LINE_START = auto()
    FENCE_BODY = auto()


def _char_width(ch: str) -> int:
    """Return display width of a single non-control character."""
    if " " <= ch <= "~":
        return 1
    if unicodedata.category(ch) in ("Mn", "Me"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def _spaces_width(text: str, col: int) -> int:
    """Return display width of spaces and tabs starting at col."""
    cur = col
    for ch in text:
        if ch == "\t":
            cur += 8 - (cur % 8)
        else:
            cur += 1
    return cur - col


def _text_width(text: str, col: int = 0) -> int:
    """Return display width of plain text starting at col."""
    cur = col
    for ch in text:
        if ch == "\t":
            cur += 8 - (cur % 8)
        else:
            cur += _char_width(ch)
    return cur - col


def _split_leading_ws(text: str) -> tuple[str, str]:
    """Split leading spaces and tabs from the rest of text."""
    idx = 0
    length = len(text)
    while idx < length and text[idx] in (" ", "\t"):
        idx += 1
    return text[:idx], text[idx:]


def _is_ascii_digits(text: str) -> bool:
    """Return True when text is one or more ASCII digits."""
    return bool(text) and all("0" <= ch <= "9" for ch in text)


class Prose:
    """Writes markdown as it arrives."""

    def __init__(self, write: Callable[[str], None], width: int, *, color: bool) -> None:
        self._write: Callable[[str], None] = write
        self._width: int = width
        self._color: bool = color

        self._mode: _Mode = _Mode.LINE_START
        self._wrote_any: bool = False
        self._ended_with_nl: bool = False
        self._pending_blank: bool = False

        # Line-start prefix buffer.
        self._prefix: str = ""

        # Line-body wrapping and inline style state.
        self._line_prefix: str = ""
        self._hang_indent: str = ""
        self._col: int = 0
        self._line_started: bool = False
        self._has_word_on_line: bool = False
        self._in_list_marker_gap: bool = False
        self._is_table: bool = False
        self._pending_spaces: str = ""
        self._word_parts: list[str] = []
        self._word_width: int = 0

        self._heading_bold: bool = False
        self._inline_bold: bool = False
        self._in_code: bool = False
        self._code_ticks: int = 0
        self._style_bold: bool = False
        self._style_code: bool = False
        self._pending_stars: int = 0
        self._star_prev_ws: bool = True
        self._pending_ticks: int = 0
        self._prev_was_ws: bool = True

        # Fenced code state.
        self._fence_char: str = ""
        self._fence_len: int = 0
        self._fence_buf: str = ""
        self._fence_counting: bool = False
        self._fence_close_phase: int = 0
        self._fence_close_spaces: int = 0
        self._fence_close_ticks: int = 0

    def feed(self, piece: str) -> None:
        """Accept the next piece of markdown text."""
        for ch in piece:
            self._feed_char(ch)

    def end(self) -> None:
        """Flush held text, close open styles, and end with one newline if anything was written."""
        if self._mode is _Mode.LINE_START:
            leading_ws, rest = _split_leading_ws(self._prefix)
            self._prefix = ""
            if rest:
                self._enter_body(leading_ws, rest)
                self._finish_body_line()
        elif self._mode is _Mode.LINE_BODY:
            self._finish_body_line()
        elif self._mode is _Mode.FENCE_OPEN:
            self._emit_fence_line(self._fence_buf)
            self._fence_buf = ""
            self._reset_line()
        elif self._mode is _Mode.FENCE_LINE_START:
            if self._fence_close_ticks >= self._fence_len and self._fence_close_phase >= 1:
                self._emit_fence_line(self._fence_buf)
                self._fence_buf = ""
                self._reset_line()
            elif self._fence_buf:
                self._emit(self._fence_buf)
                self._fence_buf = ""
                self._mode = _Mode.FENCE_BODY
        elif self._mode is _Mode.FENCE_BODY:
            pass

        self._pending_blank = False
        if self._wrote_any and not self._ended_with_nl:
            self._emit("\n")

    def _emit(self, text: str) -> None:
        """Send non-empty output to the writer callback."""
        if not text:
            return
        self._write(text)
        self._wrote_any = True
        self._ended_with_nl = text.endswith("\n")

    def _flush_pending_blank(self) -> None:
        """Write a deferred blank line before the next block of output."""
        if self._pending_blank:
            self._emit("\n")
            self._pending_blank = False

    def _reset_line(self) -> None:
        """Reset all per-line state and return to line-start mode."""
        self._mode = _Mode.LINE_START
        self._prefix = ""
        self._line_prefix = ""
        self._hang_indent = ""
        self._col = 0
        self._line_started = False
        self._has_word_on_line = False
        self._in_list_marker_gap = False
        self._is_table = False
        self._pending_spaces = ""
        self._word_parts.clear()
        self._word_width = 0
        self._heading_bold = False
        self._inline_bold = False
        self._in_code = False
        self._code_ticks = 0
        self._style_bold = False
        self._style_code = False
        self._pending_stars = 0
        self._star_prev_ws = True
        self._pending_ticks = 0
        self._prev_was_ws = True

    def _reset_fence_line(self) -> None:
        """Reset per-line closing-fence detection state."""
        self._mode = _Mode.FENCE_LINE_START
        self._fence_buf = ""
        self._fence_close_phase = 0
        self._fence_close_spaces = 0
        self._fence_close_ticks = 0

    def _feed_char(self, ch: str) -> None:
        """Process one incoming character according to the current mode."""
        if self._mode is _Mode.LINE_START:
            self._feed_line_start(ch)
        elif self._mode is _Mode.LINE_BODY:
            self._feed_body(ch)
        elif self._mode is _Mode.FENCE_OPEN:
            self._feed_fence_open(ch)
        elif self._mode is _Mode.FENCE_LINE_START:
            self._feed_fence_line_start(ch)
        else:
            self._feed_fence_body(ch)

    def _feed_line_start(self, ch: str) -> None:
        """Buffer line-start syntax until the line kind is clear."""
        leading_ws, rest = _split_leading_ws(self._prefix)

        if not rest:
            if ch in (" ", "\t"):
                self._prefix += ch
                return
            if ch == "\n":
                self._prefix = ""
                if self._wrote_any:
                    self._pending_blank = True
                return
            if not leading_ws and ch == "|":
                self._prefix = ""
                self._enter_body("", "|", is_table=True)
                return
            if ch in ("`", "~") and len(leading_ws) <= 3 and "\t" not in leading_ws:
                self._prefix += ch
                return
            if not leading_ws and ch == "#":
                self._prefix += ch
                return
            if ch in ("-", "*") or ("0" <= ch <= "9"):
                self._prefix += ch
                return
            self._prefix = ""
            self._enter_body(leading_ws, ch)
            return

        first = rest[0]

        if first in ("`", "~"):
            if ch == first:
                self._prefix += ch
                if len(rest) + 1 == 3:
                    self._mode = _Mode.FENCE_OPEN
                    self._fence_char = first
                    self._fence_len = 3
                    self._fence_buf = self._prefix
                    self._fence_counting = True
                    self._prefix = ""
                return
            self._prefix = ""
            self._enter_body(leading_ws, rest + ch)
            return

        if first == "#":
            if ch == "#" and len(rest) < 6:
                self._prefix += ch
                return
            if ch == " ":
                self._prefix = ""
                if self._color:
                    self._enter_body("", "", heading_bold=True)
                else:
                    self._enter_body("", rest + " ")
                return
            self._prefix = ""
            self._enter_body("", rest + ch)
            return

        if rest in ("-", "*"):
            if ch == " ":
                self._prefix = ""
                self._start_list_item(leading_ws, rest)
                return
            self._prefix = ""
            self._enter_body(leading_ws, rest + ch)
            return

        if rest.endswith("."):
            if ch == " ":
                self._prefix = ""
                self._start_list_item(leading_ws, rest)
                return
            self._prefix = ""
            self._enter_body(leading_ws, rest + ch)
            return

        # Ordered list digits before the dot.
        if _is_ascii_digits(rest):
            if "0" <= ch <= "9" or ch == ".":
                self._prefix += ch
                return
            self._prefix = ""
            self._enter_body(leading_ws, rest + ch)
            return

        self._prefix = ""
        self._enter_body(leading_ws, rest + ch)

    def _start_list_item(self, leading_ws: str, marker: str) -> None:
        """Begin a list item line after its marker and space are confirmed."""
        self._mode = _Mode.LINE_BODY
        self._flush_pending_blank()
        text = leading_ws + marker
        self._emit(text)
        self._col = _text_width(text, 0)
        self._line_started = True
        self._has_word_on_line = False
        self._in_list_marker_gap = True
        self._pending_spaces = " "
        self._hang_indent = leading_ws + " " * (len(marker) + 1)
        self._prev_was_ws = True

    def _enter_body(
        self,
        leading_ws: str,
        replay: str,
        *,
        is_table: bool = False,
        heading_bold: bool = False,
    ) -> None:
        """Switch to line-body mode and replay buffered characters."""
        self._mode = _Mode.LINE_BODY
        self._line_prefix = leading_ws
        self._hang_indent = leading_ws
        self._is_table = is_table
        self._heading_bold = heading_bold
        self._prev_was_ws = True
        for ch in replay:
            self._feed_body(ch)

    def _emit_fence_line(self, line: str) -> None:
        """Write an opening or closing fence line, dim when color is enabled."""
        self._flush_pending_blank()
        cleaned = line.rstrip(" \t")
        if self._color:
            self._emit(f"{_DIM_ON}{cleaned}{_DIM_OFF}\n")
        else:
            self._emit(f"{cleaned}\n")

    def _feed_fence_open(self, ch: str) -> None:
        """Collect an opening fence line until its newline."""
        if ch == "\n":
            self._emit_fence_line(self._fence_buf)
            self._reset_fence_line()
            return
        if self._fence_counting and ch == self._fence_char:
            self._fence_len += 1
        else:
            self._fence_counting = False
        self._fence_buf += ch

    def _feed_fence_line_start(self, ch: str) -> None:
        """Check whether a line inside a fence is a closing fence."""
        if self._fence_close_phase == 0:
            if ch == " " and self._fence_close_spaces < 3:
                self._fence_buf += ch
                self._fence_close_spaces += 1
                return
            if ch == self._fence_char:
                self._fence_buf += ch
                self._fence_close_ticks = 1
                self._fence_close_phase = 1
                return
        elif self._fence_close_phase == 1:
            if ch == self._fence_char:
                self._fence_buf += ch
                self._fence_close_ticks += 1
                return
            if self._fence_close_ticks >= self._fence_len:
                if ch in (" ", "\t"):
                    self._fence_buf += ch
                    self._fence_close_phase = 2
                    return
                if ch == "\n":
                    self._emit_fence_line(self._fence_buf)
                    self._fence_buf = ""
                    self._reset_line()
                    return
        else:
            if ch in (" ", "\t"):
                self._fence_buf += ch
                return
            if ch == "\n":
                self._emit_fence_line(self._fence_buf)
                self._fence_buf = ""
                self._reset_line()
                return

        # Not a closing fence: flush held prefix and current char verbatim.
        self._emit(self._fence_buf + ch)
        if ch == "\n":
            self._reset_fence_line()
        else:
            self._fence_buf = ""
            self._mode = _Mode.FENCE_BODY

    def _feed_fence_body(self, ch: str) -> None:
        """Stream fenced code body characters verbatim."""
        self._emit(ch)
        if ch == "\n":
            self._reset_fence_line()

    def _feed_body(self, ch: str) -> None:
        """Process one character inside a normal, heading, list, or table line."""
        if ch == "\n":
            self._finish_body_line()
            return

        if not self._color:
            self._add_body_char(ch)
            return

        if self._pending_ticks > 0:
            if ch == "`":
                self._pending_ticks += 1
                return
            self._resolve_ticks(ch)

        if self._pending_stars > 0:
            if ch == "*":
                self._pending_stars += 1
                if self._inline_bold and not self._star_prev_ws and self._pending_stars == 2:
                    self._pending_stars = 0
                    self._inline_bold = False
                    self._sync_close_styles()
                return
            self._resolve_stars(ch)

        if ch == "`":
            self._in_list_marker_gap = False
            self._pending_ticks = 1
            return

        if not self._in_code and ch == "*":
            self._in_list_marker_gap = False
            self._pending_stars = 1
            self._star_prev_ws = self._prev_was_ws
            return

        self._add_body_char(ch)

    def _resolve_ticks(self, next_ch: str | None) -> None:
        """Resolve buffered backticks given the following character or line end."""
        count = self._pending_ticks
        self._pending_ticks = 0
        if self._in_code:
            if count == self._code_ticks:
                self._in_code = False
                self._code_ticks = 0
                self._prev_was_ws = False
                self._sync_close_styles()
            else:
                for _ in range(count):
                    self._add_visible_char("`")
        else:
            if next_ch is None:
                for _ in range(count):
                    self._add_visible_char("`")
            else:
                self._in_code = True
                self._code_ticks = count

    def _resolve_stars(self, next_ch: str | None) -> None:
        """Resolve buffered asterisks given the following character or line end."""
        count = self._pending_stars
        self._pending_stars = 0
        next_is_ws = next_ch is None or next_ch in (" ", "\t")

        if not self._inline_bold and count >= 2 and not next_is_ws:
            for _ in range(count - 2):
                self._add_visible_char("*")
            self._inline_bold = True
            return

        for _ in range(count):
            self._add_visible_char("*")

    def _add_body_char(self, ch: str) -> None:
        """Add a resolved body character to the current word or space buffer."""
        if ch in (" ", "\t"):
            if self._word_parts:
                self._flush_word()
            if self._heading_bold and not self._line_started and not self._in_code:
                self._prev_was_ws = True
                return
            if self._in_list_marker_gap:
                self._pending_spaces += ch
                self._hang_indent += ch
            else:
                self._pending_spaces += ch
            self._prev_was_ws = True
            return

        self._in_list_marker_gap = False
        self._add_visible_char(ch)

    def _add_visible_char(self, ch: str) -> None:
        """Append one visible character to the current word buffer."""
        self._sync_open_styles()
        self._word_parts.append(ch)
        self._word_width += _char_width(ch)
        self._prev_was_ws = False

    def _sync_open_styles(self) -> None:
        """Append ANSI opening codes for active styles not yet emitted."""
        if (self._heading_bold or self._inline_bold) and not self._style_bold:
            self._word_parts.append(_BOLD_ON)
            self._style_bold = True
        if self._in_code and not self._style_code:
            self._word_parts.append(_CODE_ON)
            self._style_code = True

    def _sync_close_styles(self) -> None:
        """Emit or append ANSI closing codes for styles that just ended."""
        want_bold = self._heading_bold or self._inline_bold
        close_seq = ""
        if self._style_code and not self._in_code:
            close_seq += _CODE_OFF
            self._style_code = False
        if self._style_bold and not want_bold:
            close_seq += _BOLD_OFF
            self._style_bold = False
        if not close_seq:
            return
        if self._word_parts:
            self._word_parts.append(close_seq)
        else:
            self._emit(close_seq)

    def _flush_word(self) -> None:
        """Write the buffered word, wrapping before it when needed."""
        word = "".join(self._word_parts)
        word_width = self._word_width
        self._word_parts.clear()
        self._word_width = 0

        if not self._line_started:
            self._flush_pending_blank()
            if self._line_prefix:
                self._emit(self._line_prefix)
                self._col = _text_width(self._line_prefix, 0)
                self._line_prefix = ""
            if self._pending_spaces:
                self._emit(self._pending_spaces)
                self._col += _spaces_width(self._pending_spaces, self._col)
                self._pending_spaces = ""
            self._emit(word)
            self._col += word_width
            self._line_started = True
            self._has_word_on_line = True
            return

        space_w = _spaces_width(self._pending_spaces, self._col)
        if (
            self._has_word_on_line
            and not self._is_table
            and self._col + space_w + word_width > self._width
        ):
            self._emit("\n" + self._hang_indent)
            self._col = _text_width(self._hang_indent, 0)
            self._pending_spaces = ""
            self._emit(word)
            self._col += word_width
            return

        if self._pending_spaces:
            self._emit(self._pending_spaces)
            self._col += space_w
            self._pending_spaces = ""
        self._emit(word)
        self._col += word_width
        self._has_word_on_line = True

    def _finish_body_line(self) -> None:
        """Flush the current body line, close all line styles, and reset."""
        if self._pending_ticks > 0:
            self._resolve_ticks(None)
        if self._pending_stars > 0:
            self._resolve_stars(None)
        if self._word_parts:
            self._flush_word()

        self._in_code = False
        self._code_ticks = 0
        self._inline_bold = False
        self._heading_bold = False
        self._sync_close_styles()
        self._pending_spaces = ""

        if self._line_started:
            self._emit("\n")
        elif self._wrote_any:
            self._pending_blank = True

        self._reset_line()
