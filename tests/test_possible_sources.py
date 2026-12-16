"""Test which files could supply a column without opening data or expanding macros."""

import pytest

from do2screen import StatementInput, trace_files
from do2screen.provenance import render_markdown


def _trace(tmp_path, code, name="out"):
    script = tmp_path / "example.do"
    script.write_text(code)
    return trace_files([script], name)


def _input(result):
    link, = result.provenance_chunk.statements[-1].inputs
    return link


def test_report_keeps_both_saved_definitions_and_loads(tmp_path):
    result = _trace(tmp_path, """gen x = first
save "one.dta"
use other.dta, clear
gen x = second
save "two.dta"
use "one.dta", clear
append using "two.dta"
cap gen x = .
""", "x")
    link = _input(result)
    assert link.definition is None and link.status == "external"
    assert [r.start_line for r in link.candidate_definitions] == [1, 4]
    assert [r.start_line for r in link.candidate_boundaries] == [6, 7]
    assert link.dataset_boundary.start_line == 6
    report = render_markdown(result)
    assert "If `x` already exists" in report and "absent and the instruction succeeds" in report
    assert "Possible earlier definitions" in report
    assert "Previous value input `x` — definition not found" not in report
    for line in (1, 4, 6, 7):
        assert f"example.do:{line}" in report


@pytest.mark.parametrize("join", [
    "append using other.dta",
    "merge 1:1 id using other.dta",
    "merge id using `tmp'",
])
def test_located_source_can_have_additional_rows(tmp_path, join):
    result = _trace(tmp_path, f"use base.dta\ngen x = first\n{join}\ngen out = x")
    link = _input(result)
    assert link.definition.start_line == 2
    assert [r.start_line for r in link.candidate_boundaries] == [3]
    assert "could supply values for some rows" in render_markdown(result)


@pytest.mark.parametrize("join", [
    "merge 1:1 id using other.dta, keep(match)",
    "merge 1:1 id using other.dta, keep(master)",
    "merge 1:1 id using other.dta, keepusing(w)",
    "preserve\nappend using other.dta\nrestore",
])
def test_excluded_inputs_do_not_compete_with_a_known_source(tmp_path, join):
    result = _trace(tmp_path, f"use base.dta\ngen x = first\n{join}\ngen out = x")
    link = _input(result)
    assert link.definition.start_line == 2 and not link.candidate_boundaries


def test_dynamic_merge_can_reintroduce_a_column_but_never_identifies_the_file(tmp_path):
    code = "use base.dta\ndrop x\nmerge id using `tmp'\ncap gen x = ."
    result = _trace(tmp_path, code, "x")
    link = _input(result)
    assert link.dataset_boundary.start_line == 3 and link.status == "external"
    assert not link.candidate_definitions and not link.candidate_boundaries
    assert any(b.range.start_line == 3 for b in result.unresolved_blocks)
    assert "used to match rows" in render_markdown(_trace(tmp_path, code, "id"))


def test_multiple_sources_respect_column_selection_and_fresh_load(tmp_path):
    start = "use base.dta\nappend using alt.dta\nkeep id x\n"
    start += "merge 1:1 id using last.dta, keepusing(y)\n"
    x = _input(_trace(tmp_path, start + "gen out = x"))
    y = _input(_trace(tmp_path, start + "gen out = y"))
    assert [r.start_line for r in x.candidate_boundaries] == [1, 2]
    assert y.dataset_boundary.start_line == 4 and not y.candidate_boundaries
    reset = _input(_trace(tmp_path, start + "use new.dta, clear\ngen out = x"))
    assert reset.dataset_boundary.start_line == 5 and not reset.candidate_boundaries


def test_previous_records_without_multiple_loads_still_work():
    old = StatementInput.model_validate(dict(variable="x", role="formula", status="external"))
    assert old.candidate_boundaries == []


@pytest.mark.parametrize("operation", [
    "append using `tmp'",
    'append using "$folder/alt.dta"',
    "merge 1:1 id using `tmp'",
    'merge 1:m id using "$folder/alt.dta"',
])
def test_dynamic_inputs_are_possible_after_a_drop(tmp_path, operation):
    result = _trace(tmp_path, f"use one.dta\ndrop x\n{operation}\ncap gen x = .", "x")
    link = _input(result)
    assert link.status == "external" and link.dataset_boundary.start_line == 3
    assert not link.candidate_definitions


def test_repeated_include_shows_loads_from_every_root(tmp_path):
    from do2screen import trace_directory

    for name in ("a", "b"):
        (tmp_path / f"{name}.do").write_text(f'use {name}.dta\ninclude "lib.do"')
    (tmp_path / "lib.do").write_text("gen out = x")
    result = trace_directory(tmp_path, "out")
    link = _input(result)
    assert link.status == "unordered"
    assert [r.source for r in link.candidate_boundaries] == [
        str((tmp_path / f"{name}.do").resolve()) for name in ("a", "b")
    ]


@pytest.mark.parametrize("path", ["other.dta", "`other'", '"$root/other.dta"'])
@pytest.mark.parametrize("keep", ["x", "y"])
def test_append_selection_controls_possible_previous_value(tmp_path, path, keep):
    result = _trace(
        tmp_path, f"use base.dta\ndrop x\nappend using {path}, keep({keep})\ncap gen x=7", "x"
    )
    if keep == "x":
        link = _input(result)
        assert link.dataset_boundary.start_line == 3
        assert not link.column_only_boundaries
    else:
        assert result.provenance_chunk.statements[-1].inputs == []


@pytest.mark.parametrize("path", ["other.dta", "`other'", '"$root/other.dta"'])
@pytest.mark.parametrize("keep", ["master", "using", "match"])
def test_possible_empty_column_is_separate_from_possible_values(tmp_path, path, keep):
    start = "use base.dta\ndrop x\n"
    join = f"merge 1:1 id using {path}, keep({keep}) keepusing(x)"
    result = _trace(tmp_path, start + join + "\ncap gen x = 77", "x")
    link = _input(result)
    assert link.status == "external" and not link.candidate_definitions
    if keep == "master":
        assert link.dataset_boundary is None
        assert [b.start_line for b in link.column_only_boundaries] == [3]
        assert "present with only missing values" in render_markdown(result)
    else:
        assert link.dataset_boundary.start_line == 3
        assert not link.column_only_boundaries


def test_keep_using_retains_master_column_without_master_values(tmp_path):
    result = _trace(tmp_path, """gen x = 1
merge 1:1 id using other.dta, keep(using) keepusing(y)
cap gen x = 77
""", "x")
    link = _input(result)
    assert not link.candidate_definitions and link.definition is None
    assert not link.dataset_boundary and not link.candidate_boundaries
    assert [r.start_line for r in link.column_only_boundaries] == [2]


def test_reading_a_retained_empty_column_is_not_an_unbound_input(tmp_path):
    result = _trace(tmp_path, """gen x = 1
merge 1:1 id using other.dta, keep(using) keepusing(y)
gen out = x
""")
    link = _input(result)
    assert link.status == "external" and link.definition is None
    assert [r.start_line for r in link.column_only_boundaries] == [2]


@pytest.mark.parametrize("after", ["drop x", "keep id", "clear", "restore"])
def test_empty_columns_respect_later_removal(tmp_path, after):
    result = _trace(tmp_path, f"""use base.dta
drop x
preserve
merge 1:1 id using other.dta, keep(master)
{after}
cap gen x = 77
""", "x")
    assert result.provenance_chunk.statements[-1].inputs == []


def test_append_selection_never_links_unselected_saved_columns(tmp_path):
    code = """gen x = first
gen y = second
save part.dta
use base.dta, clear
append using part.dta, keep(y)
gen out = x + y
"""
    result = _trace(tmp_path, code)
    x, y = result.provenance_chunk.statements[-1].inputs
    assert not x.candidate_definitions and not x.candidate_boundaries
    assert [r.start_line for r in y.candidate_definitions] == [2]
    assert [r.start_line for r in y.candidate_boundaries] == [4, 5]


def test_modeled_import_selection_is_not_an_unknown_change(tmp_path):
    source = """use base.dta
merge 1:1 id using "$root/part.dta", keepusing(x) nogen
gen out = x
"""
    result = _trace(tmp_path, source, "x")
    assert not result.provenance_chunk.target_unresolved_mentions
    assert any(b.range.start_line == 2 for b in result.unresolved_blocks)
    link = _input(_trace(tmp_path, source))
    assert [b.start_line for b in link.candidate_boundaries] == [1, 2]
    assert not link.unresolved_mentions


@pytest.mark.parametrize("join", [
    "merge 1:1 id using other.dta, keepusing(_all)",
    "merge 1:1 id using other.dta, keepusing(xlo)",
    "append using other.dta, keep(xlo)",
    "append using other.dta, keep(_all)",
])
def test_selection_may_bring_back_full_incoming_name(tmp_path, join):
    code = f"""gen xlong=42
save other.dta
use base.dta, clear
drop xlong
{join}
cap gen xlong=77"""
    link = _input(_trace(tmp_path, code, "xlong"))
    assert link.dataset_boundary.start_line == 5
    assert [r.start_line for r in link.candidate_definitions] == [1]
    assert link.status == "external"


def test_selection_prefix_excludes_keys_and_respects_disabled_shortening(tmp_path, registry):
    code = """use base.dta
drop id_detail xlong
set varabbrev off
merge 1:1 id using other.dta, keepusing(xlo)
cap gen id_detail=7
cap gen xlong=77"""
    assert not _trace(tmp_path, code, "id_detail").provenance_chunk.statements[-1].inputs
    if registry.supports_session_settings():
        assert not _trace(tmp_path, code, "xlong").provenance_chunk.statements[-1].inputs


def test_matching_short_selection_can_leave_a_column_without_values(tmp_path):
    code = """use base.dta
drop xlong
merge 1:1 id using other.dta, keepusing(xlo) keep(master)
cap gen xlong=77"""
    link = _input(_trace(tmp_path, code, "xlong"))
    assert link.dataset_boundary is None
    assert [r.start_line for r in link.column_only_boundaries] == [3]


@pytest.mark.parametrize("side", ["master", "using"])
def test_surviving_side_supplies_the_merge_key(tmp_path, side):
    result = _trace(
        tmp_path, f"use base.dta\nmerge 1:1 id using alt.dta, keep({side}) nogen\ngen out=id"
    )
    link = _input(result)
    assert not link.column_only_boundaries
    assert link.dataset_boundary.start_line == (1 if side == "master" else 2)


def test_saved_exact_selection_wins_over_a_longer_name(tmp_path):
    code = """gen xlo=1
gen xlong=2
save other.dta
use base.dta, clear
drop xlong
append using other.dta, keep(xlo)
cap gen xlong=77"""
    assert not _trace(tmp_path, code, "xlong").provenance_chunk.statements[-1].inputs
