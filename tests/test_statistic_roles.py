"""Statistical roles are optional on older versions of the shared dictionary."""

import pytest

from do2screen import grammar, trace_files


def test_imputed_value_reaches_later_formula(tmp_path, registry):
    path = tmp_path / "inputs.do"
    path.write_text("gen y = original\nimpute y x, generate(filled)\nreplace y = filled")
    result = trace_files([path], "y")
    if not registry.canonical_command("impute"):
        assert result.unresolved_blocks[0].reason == "unknown_command"
        return
    assert not result.unresolved_blocks
    first, middle, last = result.provenance_chunk.statements
    assert [s.range.start_line for s in (first, middle, last)] == [1, 2, 3]
    assert [e.variable for e in middle.effects] == ["filled"]
    assert [i.variable for i in middle.inputs] == ["y", "x"]
    assert any(i.variable == "filled" and i.status == "located" for i in last.inputs)


def test_weight_and_group_are_references(tmp_path, registry):
    path = tmp_path / "group.do"
    path.write_text("sepov amount [w=wt], p(limit) by (area)\n"
                    "ineqdeco amount [aw=wt], by(area)\n"
                    "xtile bucket = amount if area==1 [pweight=wt], nq(5)")
    result = trace_files([path], "area")
    if not registry.canonical_command("sepov"):
        assert result.unresolved_blocks
        return
    assert not result.unresolved_blocks
    assert not result.provenance_chunk.target_unresolved_mentions
    assert not result.provenance_chunk.statements
    assert {a.variable for a in result.attributed_ranges if a.kind == "created"} == {"bucket"}
    bucket = trace_files([path], "bucket").provenance_chunk.statements[0]
    assert [(i.variable, i.role) for i in bucket.inputs] == [
        ("amount", "formula"), ("wt", "formula"), ("area", "condition"),
    ]


def test_optional_variance_and_cutpoints_are_not_lost():
    shape = grammar.statistic_shape("y x [aw=wt], g(filled) v(err)", "imputation_output")
    assert shape.targets == ["filled", "err"]
    assert shape.sources == ["y", "x", "wt"]
    shape = grammar.statistic_shape("bins = y, cutpoints(edges)", "quantile_output")
    assert shape.sources == ["y", "edges"]
    shape = grammar.statistic_shape("y [w=wt], p(z) by(group)", "read_threshold_statistic")
    assert shape.sources == ["y", "wt", "z"]
    assert shape.group_sources == ["group"]


@pytest.mark.parametrize(("role", "text"), [
    ("imputation_output", "y, g(out)"),
    ("imputation_output", "y x, generate(out) regsample(x)"),
    ("imputation_output", "y x, g(out) gen(out2)"),
    ("imputation_output", "y x, g(out) v(out)"),
    ("imputation_output", "y x [pw=wt], g(z)"),
    ("imputation_output", "y x, g(y)"),
    ("imputation_output", "y x, g(`out')"),
    ("imputation_output", "y x, g(" + "a" * 33 + ")"),
    ("quantile_output", "bin = y [aw=a*b], nq(5)"),
    ("quantile_output", "bin = y, nq(1)"),
    ("quantile_output", "bin = y, nq(5) cutpoints(edges)"),
    ("read_threshold_statistic", "y [w=a], by(b)"),
    ("read_threshold_statistic", "y, p(z) gen(out)"),
    ("read_grouped_statistic", "y, by(b) by(c)"),
    ("read_grouped_statistic", "y, by(b) saving(file)"),
])
def test_ambiguous_forms_are_not_partial_matches(role, text):
    assert grammar.statistic_shape(text, role).kind in ("unsupported", "macro")


def test_collection_with_dynamic_settings_cannot_confirm_input(tmp_path):
    path = tmp_path / "load.do"
    path.write_text("datalib, country(`place') year(`period') clear")
    result = trace_files([path], "x")
    assert result.unresolved_blocks[0].reason in ("unknown_command", "macro_or_loop")
    assert not result.attributed_ranges
