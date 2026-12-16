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


def test_column_range_keeps_explicit_names_without_guessing_order(tmp_path):
    path = tmp_path / "columns.do"
    path.write_text("gen middle = raw\nkeep id a-z key\ngen out = middle + key")
    result = trace_files([path], "out")
    (block,) = result.unresolved_blocks
    assert block.range.start_line == 2
    assert block.context["reason"] == "unknown_column_order"
    middle, key = result.provenance_chunk.statements[-1].inputs
    assert middle.definition is None
    assert [r.start_line for r in middle.candidate_definitions] == [1]
    assert not key.unresolved_mentions
    assert not trace_files([path], "a").provenance_chunk.target_unresolved_mentions


def test_invalid_column_range_does_not_hide_unknown_syntax(tmp_path):
    path = tmp_path / "columns.do"
    path.write_text("keep key a-b-c")
    result = trace_files([path], "key")
    assert result.provenance_chunk.target_unresolved_mentions


def test_range_may_allow_a_new_creation_while_keeping_endpoints(tmp_path):
    path = tmp_path / "selected.do"
    path.write_text("""clear
set obs 1
gen flag = 1
gen y = 1
gen z = 2
gen x = 123
keep flag y - z
cap gen x = flag
gen out = x + y + z
""")
    result = trace_files([path], "out")
    steps = {s.range.start_line: s for s in result.provenance_chunk.statements}
    formula, prior = steps[8].inputs
    assert formula.definition.start_line == 3
    assert prior.role == "previous_value"
    assert prior.definition is None
    assert [r.start_line for r in prior.candidate_definitions] == [6]
    assert [i.definition.start_line for i in steps[9].inputs] == [8, 4, 5]


def test_range_preserves_pattern_matches_and_previously_saved_data(tmp_path):
    path = tmp_path / "saved.do"
    path.write_text("""gen score1 = 1
gen a = 2
gen z = 3
save original.dta
keep score* a-z
gen copy = score1
use original.dta, clear
gen again = score1
""")
    copy = trace_files([path], "copy").provenance_chunk.statements[-1]
    assert copy.inputs[0].definition.start_line == 1
    again = trace_files([path], "again").provenance_chunk.statements[-1]
    assert [r.start_line for r in again.inputs[0].candidate_definitions] == [1]
