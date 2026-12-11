"""escape_untrusted: the single escaping rule for terminal output (T1.6).

Every hostile character is built with chr(), so this file holds no raw control characters.
"""

import os
import unicodedata

import pytest

from projectfence.cli.text import one_line
from projectfence.system.text import UNSAFE_CATEGORIES, escape_untrusted

BS = chr(0x5C)  # backslash
ESC = chr(0x1B)
BEL = chr(0x07)
CR = chr(0x0D)
LF = chr(0x0A)
TAB = chr(0x09)
C1_CSI = chr(0x9B)
RLO = chr(0x202E)  # right-to-left override
ZWSP = chr(0x200B)  # zero-width space
BOM = chr(0xFEFF)
LS = chr(0x2028)  # line separator
PS = chr(0x2029)  # paragraph separator


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        (ESC + "[31mred" + ESC + "[0m", BS + "x1b[31mred" + BS + "x1b[0m"),
        (ESC + "[2J" + ESC + "[H", BS + "x1b[2J" + BS + "x1b[H"),
        (ESC + "]8;;http://x.invalid" + BEL + "y", BS + "x1b]8;;http://x.invalid" + BS + "x07y"),
        (C1_CSI + "2J", BS + "x9b2J"),
    ],
    ids=["color", "clear-screen", "hyperlink", "c1-csi"],
)
def test_ansi_sequences_are_shown_not_run(raw: str, shown: str) -> None:
    # Covers: FR-REV-007 (helper)
    assert escape_untrusted(raw) == shown


def test_a_carriage_return_cannot_overwrite_a_line() -> None:
    # Covers: FR-REV-007 (helper)
    assert escape_untrusted("+ harmless" + CR + "+ evil") == "+ harmless" + BS + "r+ evil"
    assert escape_untrusted("x" + CR + LF + "y", keep_newlines=True) == "x" + BS + "r" + LF + "y"


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        (chr(0x00), BS + "x00"),
        (chr(0x08), BS + "x08"),  # backspace
        (chr(0x0B), BS + "x0b"),  # vertical tab
        (chr(0x0C), BS + "x0c"),  # form feed
        (chr(0x7F), BS + "x7f"),  # delete
        (chr(0x85), BS + "x85"),  # C1 next line
        (RLO, BS + "u202e"),
        (ZWSP, BS + "u200b"),
        (BOM, BS + "ufeff"),
        (LS, BS + "u2028"),
        (PS, BS + "u2029"),
        (chr(0x0378), BS + "u0378"),  # unassigned
        (chr(0xE0001), BS + "U000e0001"),  # language tag, a format character
    ],
)
def test_other_control_and_format_characters_are_escaped(raw: str, shown: str) -> None:
    # Covers: FR-REV-007 (helper)
    assert escape_untrusted("a" + raw + "b") == "a" + shown + "b"


def test_bytes_that_are_not_utf8_never_reach_the_terminal_raw() -> None:
    # Covers: FR-REV-007 (helper)
    # A file name with the raw byte 0x9b (C1 CSI) decodes to a lone surrogate. Python's
    # surrogateescape handler would write the raw byte back to the terminal.
    name = os.fsdecode(b"report" + bytes([0x9B]) + b"2J.txt")
    shown = escape_untrusted(name)
    assert shown == "report" + BS + "udc9b2J.txt"
    assert shown.encode("utf-8", "surrogateescape").isascii()


def test_a_backslash_is_escaped_so_escapes_cannot_be_faked() -> None:
    # Covers: FR-REV-007 (helper)
    assert escape_untrusted(BS + "x1b") == BS + BS + "x1b"
    assert escape_untrusted(BS + "x1b") != escape_untrusted(ESC)


def test_newlines_and_tabs_are_kept_only_when_asked() -> None:
    # Covers: FR-REV-007 (helper)
    text = "a" + LF + "b" + TAB + "c"
    assert escape_untrusted(text) == "a" + BS + "nb" + BS + "tc"
    assert escape_untrusted(text, keep_newlines=True) == "a" + LF + "b" + BS + "tc"
    assert escape_untrusted(text, keep_tabs=True) == "a" + BS + "nb" + TAB + "c"
    both = escape_untrusted(text, keep_newlines=True, keep_tabs=True)
    assert both == text


def test_ordinary_text_is_unchanged() -> None:
    # Covers: FR-REV-007 (helper)
    text = "caf" + chr(0xE9) + " " + chr(0x65E5) + chr(0x672C) + " " + chr(0x1F642) + " a/b.txt"
    assert escape_untrusted(text) == text


def test_no_code_point_survives_unescaped() -> None:
    # Covers: FR-REV-007 (helper)
    everything = "".join(chr(code) for code in range(0x110000))
    shown = escape_untrusted(everything)
    assert not [ch for ch in shown if unicodedata.category(ch) in UNSAFE_CATEGORIES]
    assert shown.encode("utf-8", "surrogateescape")  # nothing left that cannot be written


def test_one_line_is_the_same_rule() -> None:
    # Covers: CLI_SPEC § 1 (untrusted text)
    text = ESC + "[1m" + LF + TAB + CR + RLO + BS + chr(0xDCFF)
    assert one_line(text) == escape_untrusted(text)
    assert LF not in one_line(text) and TAB not in one_line(text)


def test_a_diff_may_keep_backslashes_but_nothing_else() -> None:
    # Covers: FR-REV-007 (owner decision 2026-12-19, T5.2)
    assert escape_untrusted("a\\n\x1b\n", keep_backslash=True) == "a\\n\\x1b\\n"
