from do2screen import trace_files
from do2screen.provenance import render_markdown


def test_unknown_command_positions_and_column_retention(tmp_path):
    path = tmp_path / "mentions.do"
    path.write_text("""gen y = x + 1
mycmd inc [w=wt] if inc > 0, n(10) order(id hh y) g(q)
keep id hh v1* y x
gen out = y
""")
    result = trace_files([path], "y")
    (mention,) = result.provenance_chunk.target_unresolved_mentions
    assert (mention.range.start_line, mention.kind, mention.option_name) == (2, "option", "order")
    assert [b.reason for b in result.unresolved_blocks] == ["unknown_command"]
    assert "order" in render_markdown(result)
    assert [a.variable for a in result.attributed_ranges if a.range.start_line == 3] == [
        "id",
        "hh",
        "y",
        "x",
    ]
    assert [
        m.kind for m in trace_files([path], "inc").provenance_chunk.target_unresolved_mentions
    ] == [
        "varlist",
        "condition",
    ]
    weight = trace_files([path], "wt").provenance_chunk.target_unresolved_mentions
    assert weight[0].kind == "weight"
    step = trace_files([path], "out").provenance_chunk.statements[-1]
    assert step.inputs[0].unresolved_mentions == [mention]


def test_patterns_filter_known_names_without_creating_variables(tmp_path):
    path = tmp_path / "patterns.do"
    path.write_text("gen v11 = a\ngen v2 = b\ngen t3 = c\nkeep v1* t?\ngen out = v11 + v2 + t3")
    result = trace_files([path], "out")
    inputs = result.provenance_chunk.statements[-1].inputs
    assert [i.status for i in inputs] == ["located", "unbound", "located"]
    assert not result.provenance_chunk.target_unresolved_mentions
    assert not any(a.variable in ("v1", "t") for a in result.attributed_ranges)


def test_masked_and_nested_option_arguments(tmp_path):
    path = tmp_path / "options.do"
    path.write_text('custom x if inlist(x, 1, 2), opt(max(y, z)) text("y") // y')
    (mention,) = trace_files([path], "y").provenance_chunk.target_unresolved_mentions
    assert mention.option_name == "opt"


def test_failed_captured_selection_does_not_erase_definition(tmp_path):
    path = tmp_path / "captured.do"
    path.write_text("gen y = a\ncap keep z*\nkeep _all\ngen out = y")
    result = trace_files([path], "out")
    assert result.provenance_chunk.statements[-1].inputs[0].definition.start_line == 1
    assert result.unresolved_blocks[0].context["reason"] == "conditional_column_selection"
    assert all(a.variable != "_all" for a in result.attributed_ranges)


def test_nested_index_does_not_end_weight(tmp_path):
    path = tmp_path / "weights.do"
    path.write_text("mycmd x if z == 1 [pw=wt[_n]+adjustment], order(y)")
    (mention,) = trace_files([path], "adjustment").provenance_chunk.target_unresolved_mentions
    assert mention.kind == "weight"
