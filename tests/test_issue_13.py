import pytest

from do2screen import trace_files
from do2screen.provenance import render_markdown


def test_literal_lists_link_checks_and_possible_changes(tmp_path):
    path = tmp_path / "loops.do"
    path.write_text("""use "people.dta", clear
gen y = x + 1
local check id y z
foreach v in `check' {
    confirm variable `v'
}
local setmiss y z
foreach v in `setmiss' {
    replace `v' = . if age < 5
}
gen out = y
""")
    result = trace_files([path], "y")
    mentions = result.provenance_chunk.target_unresolved_mentions
    assert [m.range.start_line for m in mentions] == [3, 4, 7, 8]
    check, change = mentions[1::2]
    assert check.possible_effect == "read_only"
    assert (change.range.end_line, change.body_range.start_line) == (10, 9)
    assert change.possible_effect == "modified"
    assert change.condition_inputs == ["age"]
    assert "possible modification" in render_markdown(result)
    assert [
        b.range.start_line for b in result.unresolved_blocks if b.reason == "macro_or_loop"
    ] == [
        4,
        8,
    ]
    final = trace_files([path], "out").provenance_chunk.statements[-1]
    assert final.inputs[0].unresolved_mentions == mentions


@pytest.mark.parametrize(
    "local", ["local l y\nlocal l z", "local l `other'", "local l y\ninclude a"]
)
def test_uncertain_or_replaced_lists_do_not_link_stale_names(tmp_path, local):
    path = tmp_path / "dynamic.do"
    path.write_text(f"{local}\nforeach v in `l' {{\nreplace `v' = 0\n}}")
    result = trace_files([path], "y")
    assert not any(m.kind == "loop" for m in result.provenance_chunk.target_unresolved_mentions)
    assert any(b.reason == "macro_or_loop" for b in result.unresolved_blocks)


def test_constructed_target_stays_unresolved(tmp_path):
    path = tmp_path / "dynamic.do"
    path.write_text("local l y\nforeach v in `l' {\nreplace pre`v' = 0\n}")
    result = trace_files([path], "prey")
    assert not result.provenance_chunk.target_unresolved_mentions
    assert not result.ranges


def test_self_reference_and_comment_do_not_hide_loop(tmp_path):
    path = tmp_path / "self.do"
    path.write_text("""local names y z // "comment"
foreach v in `names' {
    replace `v' = `v' + 1 if age < 5
}
""")
    _, change = trace_files([path], "y").provenance_chunk.target_unresolved_mentions
    assert change.possible_effect == "modified"
    assert change.condition_inputs == ["age"]


def test_declarations_and_confirmation_are_not_variable_changes(tmp_path):
    path = tmp_path / "check.do"
    path.write_text("""local names y z
foreach v in `names' {
    confirm variable `v'
}
cap mycmd x
gen out = y
""")
    for name in ("names", "v", "variable", "mycmd"):
        assert not trace_files([path], name).provenance_chunk.target_unresolved_mentions
    report = render_markdown(trace_files([path], "out"))
    assert "Read-only mentions" in report
    assert "may affect its value" not in report


def test_loop_opening_brace_can_touch_the_list(tmp_path):
    path = tmp_path / "compact.do"
    path.write_text("local cols x y\nforeach col in `cols'{\nreplace `col' = . if flag\n}")
    declaration, loop = trace_files([path], "y").provenance_chunk.target_unresolved_mentions
    assert declaration.range.start_line == 1
    assert loop.possible_effect == "modified"
    assert loop.condition_inputs == ["flag"]
    assert not trace_files([path], "col").provenance_chunk.target_unresolved_mentions


@pytest.mark.parametrize("specifier", ["global names", "varlist names", 'local "names"'])
def test_other_list_sources_do_not_use_local_values(tmp_path, specifier):
    path = tmp_path / "other.do"
    path.write_text(f"local names y z\nforeach v of {specifier} {{\nreplace `v' = 1\n}}")
    result = trace_files([path], "y")
    assert not any(m.kind == "loop" for m in result.provenance_chunk.target_unresolved_mentions)
    assert any(b.reason == "macro_or_loop" for b in result.unresolved_blocks)


def test_named_local_reads_the_last_adjacent_declaration(tmp_path):
    path = tmp_path / "named.do"
    path.write_text("""local names y
local names z
foreach v of local names{
    replace `v' = 0 if flag
}
gen out = z
""")
    result = trace_files([path], "out")
    (step,) = result.provenance_chunk.statements
    declaration, loop = step.inputs[0].unresolved_mentions
    assert declaration.range.start_line == 2
    assert loop.body_range.start_line == 4
    assert loop.possible_effect == "modified"
    assert loop.condition_inputs == ["flag"]
    old = trace_files([path], "y").provenance_chunk
    assert not any(m.kind == "loop" for m in old.target_unresolved_mentions)


def test_loop_boundary_on_shared_lines_keeps_independent_statements(tmp_path):
    path = tmp_path / "shared.do"
    path.write_text("""#delimit ;
local names y; foreach v of local names {;
replace `v' = 1;
}; gen out = y;
""")
    result = trace_files([path], "out")
    (step,) = result.provenance_chunk.statements
    assert step.range.start_line == 4
    declaration, loop = step.inputs[0].unresolved_mentions
    assert declaration.possible_effect == "read_only"
    assert loop.possible_effect == "modified"
    assert loop.body_range.start_line == 3
    assert (loop.range.start_line, loop.range.end_line) == (2, 4)
    assert loop.range.start_column > declaration.range.end_column
    assert step.range.start_column > loop.range.end_column
    assert not result.provenance_chunk.target_unresolved_mentions
