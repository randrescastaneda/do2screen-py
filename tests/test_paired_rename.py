"""Literal list pairs need an explicit role from the installed command dictionary."""

import pytest

from do2screen import grammar, trace_files


@pytest.mark.parametrize("sep", ["/", "\\"])
def test_pair_order_and_no_spaces(sep):
    assert grammar.paired_rename(f"alpha beta{sep}beta alpha") == {
        "beta": "alpha", "alpha": "beta",
    }


@pytest.mark.parametrize("arguments", [
    "/ a b", "a b / x", "a a / x y", "a b / x x", "a b / x y, test",
    "a b / x y, display", "a b / x y / p q", "a* / b", "a-z / z", "a b / x `v'",
    "a b, lower", "a b", "(a b) (x y)", "_all / x", "a / _all",
])
def test_uncertain_pairs_stay_unknown(arguments):
    assert not grammar.paired_rename(arguments)


def test_community_rename_uses_only_its_own_source(tmp_path, registry):
    path = tmp_path / "pairs.do"
    path.write_text("gen a = 1\ngen b = 2\nrenvars a b ///\n / x y\ngen out = y")
    report = trace_files([path], "out")
    if registry.command_role("renvars") == "user_written_unmodeled":
        assert report.unresolved_blocks[0].context["origin"] == "user_written"
        assert report.ancestors == ["y"]
        return
    assert not report.unresolved_blocks
    assert report.ancestors == ["y", "b"]
    assert report.provenance_chunk.statements[1].effects[0].renamed_from == "b"
    assert [s.range.start_line for s in report.provenance_chunk.statements] == [2, 3, 5]


def test_preview_and_captured_rename_are_unconfirmed(tmp_path):
    path = tmp_path / "guarded.do"
    path.write_text("renvars a b / x y, test\ncap renvars a b / x y")
    report = trace_files([path], "y")
    assert not report.attributed_ranges
    mentions = report.provenance_chunk.target_unresolved_mentions
    assert [m.range.start_line for m in mentions] == [1, 2]


def test_sort_only_reads_named_columns(tmp_path, registry):
    path = tmp_path / "ordered.do"
    path.write_text("sort id t, stable\nsort id, unknown(t)\ngen out = id")
    report = trace_files([path], "id")
    mentions = report.provenance_chunk.target_unresolved_mentions
    if registry.command_role("sort") != "sort_rows":
        assert [m.range.start_line for m in mentions] == [1, 2]
        return
    assert [m.range.start_line for m in mentions] == [2]
    assert [(a.variable, a.kind) for a in report.attributed_ranges if a.range.start_line == 1] == [
        ("id", "referenced"), ("t", "referenced"),
    ]
    assert not report.ranges


@pytest.mark.parametrize("command", [
    "renvars a b / x " + "y" * 33,
    "renvars a " + "b" * 33 + " / x y",
    'sort "a" b', 'sort b, stable "x"', "sort b " + "c" * 33,
])
def test_invalid_arguments_do_not_establish_a_partial_result(tmp_path, command):
    path = tmp_path / "invalid.do"
    path.write_text(command)
    result = trace_files([path], "b")
    assert not result.attributed_ranges
    assert len(result.unresolved_blocks) == 1
