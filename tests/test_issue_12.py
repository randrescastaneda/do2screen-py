import pytest

from do2screen import trace, trace_files
from do2screen.provenance import render_markdown


@pytest.mark.parametrize(
    "creation",
    [
        "capture generate y = .",
        "cap gen y = .",
        "capt gen y = .",
        "qui cap gen y = .",
        "cap noisily gen y = .",
    ],
)
def test_existing_column_can_survive_creation(tmp_path, creation):
    path = tmp_path / "conditional.do"
    path.write_text(f'use "in.dta", clear\n{creation}\nreplace y = 0 if y == .\ngen z = y')
    result = trace_files([path], "z")
    creation, change, final = result.provenance_chunk.statements
    assert creation.effects[0].conditional
    assert not final.effects[0].conditional
    (prior,) = creation.inputs
    assert (prior.variable, prior.role, prior.status) == ("y", "previous_value", "external")
    assert prior.dataset_boundary.start_line == 1
    assert change.inputs[0].definition == creation.range
    assert "Creation is conditional" in render_markdown(result)


def test_prior_definition_and_saved_candidate_are_preserved(tmp_path):
    path = tmp_path / "saved.do"
    path.write_text('gen y = x\nsave "in.dta"\nuse "in.dta", clear\ncap gen y = .\ncap gen y = 3')
    first, second, third = trace(path, "y").provenance_chunk.statements
    assert second.inputs[0].candidate_definitions == [first.range]
    assert third.inputs[0].definition == second.range


def test_quiet_creation_and_cleared_data_have_no_prior_input(tmp_path):
    path = tmp_path / "clear.do"
    path.write_text('use "in.dta"\nqui gen y = 1\nclear\ncap gen y = 1')
    quiet, cleared = trace(path, "y").provenance_chunk.statements
    assert not quiet.effects[0].conditional
    assert quiet.inputs == cleared.inputs == []


@pytest.mark.parametrize("removal", ["drop y", "keep x v*", "rename y x"])
def test_explicitly_removed_column_cannot_supply_a_prior_value(tmp_path, removal):
    path = tmp_path / "removed.do"
    path.write_text(f'use "in.dta"\n{removal}\ncap gen y = .')
    assert trace(path, "y").provenance_chunk.statements[-1].inputs == []
