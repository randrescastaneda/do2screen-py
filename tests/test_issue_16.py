import pytest

from do2screen import trace_files


@pytest.mark.parametrize(
    "comment, expected",
    [
        ("/* Codes\n   1 = yes, 2 = no\n*/", (2, 4)),
        ("* Overview\n/* Codes\n\n   1 = yes */\n// Details", (2, 6)),
        ("/* Codes\n   1 = yes */\n", (None, None)),
        ("gen x = 1 /* Inline\n   still inline\n*/", (None, None)),
        ("/* Previous */\ngen x = 1\n/* Current */", (4, 4)),
    ],
)
def test_complete_preceding_comment_only(tmp_path, comment, expected):
    path = tmp_path / "comments.do"
    path.write_text(f'use "in.dta", clear\n{comment}\ngen y = x == 1')
    result = trace_files([path], "y")
    (location,) = result.ranges
    assert (location.comment_start_line, location.comment_end_line) == expected
    assert location.source_lines == ["gen y = x == 1"]


def test_new_inline_block_does_not_reuse_earlier_opening(tmp_path):
    path = tmp_path / "adjacent.do"
    path.write_text("/* First\n*/ replace x = 2 /* Second\n*/\nreplace y = 4")
    (location,) = trace_files([path], "y").ranges
    assert location.comment_start_line is None
