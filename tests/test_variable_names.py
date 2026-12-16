"""Existing columns may accept short names. New names are always literal."""

import pytest

from do2screen import trace, trace_files
from do2screen.provenance import render_markdown


def _run(folder, code, target="out", single=False):
    f = folder / "names.do"
    f.write_text(code)
    return trace(f, target) if single else trace_files([f], target)


@pytest.mark.parametrize("single", [True, False])
def test_open_file_allows_hidden_exact_name_and_reports_both_targets(tmp_path, single):
    code = """use people.dta, clear
gen n_levels = raw
replace n_lev = 0 if raw == 9
gen out = n_levels
"""
    result = _run(tmp_path, code, "n_levels", single)
    assert [r.start_line for r in result.ranges] == [2]
    mention, = result.provenance_chunk.target_unresolved_mentions
    assert mention.range.start_line == 3
    assert mention.abbreviated_name == "n_lev"
    assert mention.abbreviation_candidates == ["n_levels"]
    assert "possible shortened name" in render_markdown(result)
    downstream = _run(tmp_path, code, single=single)
    link, = downstream.provenance_chunk.statements[-1].inputs
    assert link.unresolved_mentions == [mention]


@pytest.mark.parametrize("use", ["gen out = n_lev", "gen out = 1 if n_lev == 20"])
def test_unknown_input_columns_do_not_prove_a_prefix_match(tmp_path, use):
    result = _run(tmp_path, f"use in.dta\ngen n_levels = raw\n{use}")
    link, = result.provenance_chunk.statements[-1].inputs
    assert link.variable == "n_lev" and link.status == "external"
    assert link.abbreviation_candidates == ["n_levels"]
    assert [r.start_line for r in link.candidate_definitions] == [2]
    assert "Possible longer names include `n_levels`" in render_markdown(result)


def test_read_only_candidates_reset_after_a_load_and_restore_with_data(tmp_path):
    code = """use first.dta
gen a = long_name
preserve
use second.dta, clear
gen other = long_n
restore
gen out = long_n
"""
    assert not _run(tmp_path, code, "other").provenance_chunk.statements[-1].inputs[
        0
    ].abbreviation_candidates
    link, = _run(tmp_path, code).provenance_chunk.statements[-1].inputs
    assert link.abbreviation_candidates == ["long_name"]
    assert not link.candidate_definitions


def test_exact_and_new_names_always_win(tmp_path):
    code = "clear\ngen long_name = 1\ngen long_n = 2\ngen out = long_n"
    result = _run(tmp_path, code)
    link, = result.provenance_chunk.statements[-1].inputs
    assert link.definition.start_line == 3
    assert not link.spelled_as and not link.abbreviation_candidates
    assert result.ancestors == ["long_n"]


@pytest.mark.parametrize("single", [True, False])
def test_abbreviated_change_and_condition_when_columns_are_known(tmp_path, registry, single):
    code = """clear
set obs 1
gen n_levels = 20
replace n_lev = 9 if n_lev == 20
gen out = n_levels
"""
    result = _run(tmp_path, code, "n_levels", single)
    if not registry.supports_session_settings():
        assert result.provenance_chunk.target_unresolved_mentions
        return
    assert [r.start_line for r in result.ranges] == [3, 4]
    change = result.provenance_chunk.statements[-1]
    assert change.effects[0].spelled_as == "n_lev"
    link, = change.inputs
    assert (link.variable, link.spelled_as, link.role) == ("n_levels", "n_lev", "condition")
    assert link.definition.start_line == 3 and not result.ancestors
    downstream = _run(tmp_path, code, single=single)
    assert downstream.provenance_chunk.statements[-1].inputs[0].definition.start_line == 4
    assert "written as `n_lev`" in render_markdown(downstream)


def test_ambiguous_names_are_never_picked_by_order(tmp_path, registry):
    result = _run(tmp_path, "clear\ngen area_z=1\ngen area_a=2\ngen out=area_")
    link, = result.provenance_chunk.statements[-1].inputs
    assert link.abbreviation_candidates == ["area_a", "area_z"] and link.definition is None
    if registry.supports_session_settings():
        assert any(d.code == "ambiguous_abbreviation" for d in result.project_diagnostics)


def test_setting_is_session_wide_and_includes_do_not_reset_it(tmp_path, registry):
    (tmp_path / "part.do").write_text("clear\ngen long_name = 1\ngen out = long_n")
    code = 'set varabbrev off\ninclude "part.do"\nset varabbrev on\ninclude "part.do"'
    result = _run(tmp_path, code)
    first, last = [s.inputs[0] for s in result.provenance_chunk.statements
                   if s.effects[0].variable == "out"]
    assert first.definition is None
    if registry.supports_session_settings():
        assert not first.abbreviation_candidates
        assert last.definition.start_line == 2 and last.spelled_as == "long_n"
    else:
        assert last.definition is None


def test_repeated_uncertain_changes_do_not_prove_an_exact_name(tmp_path):
    code = """use sample.dta, clear
gen long_name = 1
replace long_n = 3
replace long_n = 4
gen out = long_name
"""
    result = _run(tmp_path, code, "long_name")
    notes = result.provenance_chunk.target_unresolved_mentions
    assert [n.range.start_line for n in notes] == [3, 4]
    link, = _run(tmp_path, code).provenance_chunk.statements[-1].inputs
    assert link.unresolved_mentions == notes
    exact = _run(tmp_path, code + "gen long_n = 6\nreplace long_n = 7", "long_name")
    assert exact.provenance_chunk.target_unresolved_mentions == notes


def test_rename_removes_the_old_spelling_from_candidates(tmp_path, registry):
    code = "clear\nset obs 1\ngen long_name=1\nrename long_name long_new\ngen out=long_n"
    result = _run(tmp_path, code)
    link, = result.provenance_chunk.statements[-1].inputs
    if registry.supports_session_settings():
        assert link.variable == "long_new" and link.definition.start_line == 4
    else:
        assert link.abbreviation_candidates == ["long_new"]


@pytest.mark.parametrize("operation", [
    "capture drop long_n missing_var",
    "capture rename long_n long_name",
])
def test_failed_change_to_names_cannot_prove_a_shortening(tmp_path, operation):
    code = f"clear\nset obs 1\ngen long_name=1\ngen long_n=2\n{operation}\ngen out=long_n"
    result = _run(tmp_path, code)
    if "missing_var" in operation:
        assert any(b.range.start_line == 5 for b in result.unresolved_blocks)
    else:
        attempted = _run(tmp_path, code, "long_name")
        step = attempted.provenance_chunk.statements[-1]
        assert step.effects[0].conditional and step.effects[0].renamed_from == "long_n"
        assert step.inputs[0].definition.start_line == 3
        assert "Rename is conditional" in render_markdown(attempted)
    link, = result.provenance_chunk.statements[-1].inputs
    assert link.variable == "long_n" and link.definition.start_line == 4


@pytest.mark.parametrize("single", [True, False])
def test_conditional_rename_keeps_both_possible_inputs(tmp_path, single):
    code = "use sample.dta, clear\ncap rename original out"
    result = _run(tmp_path, code, single=single)
    step, = result.provenance_chunk.statements
    effect, = step.effects
    assert effect.conditional and effect.renamed_from == "original"
    assert [(i.variable, i.role, i.status, i.dataset_boundary.start_line) for i in step.inputs] == [
        ("original", "formula", "external", 1),
        ("out", "previous_value", "external", 1),
    ]
    assert "Rename is conditional" in render_markdown(result)


def test_conditional_rename_retains_the_earlier_calculation(tmp_path):
    code = "use file.dta\ngen original = raw\ncap rename original out\ngen check = original"
    last = _run(tmp_path, code).provenance_chunk.statements[-1]
    assert last.inputs[0].definition.start_line == 2
    assert last.inputs[1].variable == "out" and last.inputs[1].role == "previous_value"
    prior, = _run(tmp_path, code, "check").provenance_chunk.statements[-1].inputs
    assert prior.definition is None and [r.start_line for r in prior.candidate_definitions] == [2]
