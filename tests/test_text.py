from __future__ import annotations

import pytest

from threatmap.core.text import html_blocks, html_to_text, sentences, text_hash, truncate


def test_html_to_text_separates_blocks_and_nbsp() -> None:
    html = "<p>Level&nbsp;2.</p><p>Some <b>areas</b></p>"
    assert html_to_text(html) == "Level 2. Some areas"


def test_html_blocks() -> None:
    assert html_blocks("<h2>Sicherheit</h2><p>Text <i>a</i></p><ul><li>x</li></ul>") == [
        "Sicherheit",
        "Text a",
        "x",
    ]


def test_text_hash_ignores_whitespace_and_case() -> None:
    assert text_hash("Do  not\ntravel") == text_hash("do not travel")
    assert text_hash("do not travel") != text_hash("do travel")


def test_sentences() -> None:
    assert sentences("A b. C d!  E") == ["A b.", "C d!", "E"]
    assert sentences("   ") == []


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("short", 10, "short"),
        ("one two three four", 10, "one two…"),
        ("abcdefghijklmnop", 6, "abcde…"),
        ("a, b, c, d", 5, "a, b…"),
    ],
)
def test_truncate(text: str, limit: int, expected: str) -> None:
    result = truncate(text, limit)
    assert result == expected
    assert len(result) <= limit


def test_truncate_rejects_tiny_limit() -> None:
    with pytest.raises(ValueError):
        truncate("abc", 1)
