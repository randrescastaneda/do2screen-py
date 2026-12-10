import pytest

from do2screen import trace_files


def test_issue_10_example(tmp_path):
    source = """use "household.dta", clear
gen y = x + 1
save "part1.dta", replace
use "other.dta", clear
merge 1:1 id using "part1.dta"
replace y = 0 if z == 1
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("utf-8"))
    result = trace_files([path], "y")
    step = result.provenance_chunk.statements[-1]
    (value,) = [i for i in step.inputs if i.role == "previous_value"]
    origins = [value.definition] if value.definition else value.candidate_definitions
    assert [(r.source, r.start_line) for r in origins] == [(str(path), 2)]


@pytest.mark.parametrize(
    "reload",
    [
        'use "part1.dta", clear',
        'merge 1:1 id using "part1.dta"',
        'append using "part1.dta"',
    ],
)
def test_saved_inputs_across_ordered_files(tmp_path, reload):
    first = tmp_path / "first.do"
    second = tmp_path / "second.do"
    first.write_text('gen y = x + 1\nsave "part1.dta", replace\n')
    second.write_text(f'use "other.dta", clear\n{reload}\ngen z = y\n')
    result = trace_files([first, second], "z")
    (value,) = result.provenance_chunk.statements[-1].inputs
    origins = [value.definition] if value.definition else value.candidate_definitions
    assert [(r.source, r.start_line) for r in origins] == [(str(first), 1)]


@pytest.mark.parametrize("filename", ["different.dta", "$folder/part1.dta"])
def test_different_or_unknown_paths_do_not_link(tmp_path, filename):
    path = tmp_path / "source.do"
    path.write_text(
        'gen y = 1\nsave "part1.dta", replace\nuse "other.dta", clear\n'
        f'merge 1:1 id using "{filename}"\ngen z = y\n'
    )
    result = trace_files([path], "z")
    (value,) = result.provenance_chunk.statements[-1].inputs
    assert value.status == "external"
    assert not value.candidate_definitions
    assert value.definition is None


def test_later_save_replaces_earlier_candidates(tmp_path):
    path = tmp_path / "saved.do"
    path.write_text(
        "gen y = 1\nsave part.dta\nreplace y = x\nsave part.dta, replace\n"
        "use part.dta, clear\ngen z = y\n"
    )
    result = trace_files([path], "z")
    (value,) = result.provenance_chunk.statements[-1].inputs
    assert [r.start_line for r in value.candidate_definitions] == [3]


@pytest.mark.parametrize("intervening", ['cd "elsewhere"', 'save "$destination", replace'])
def test_uncertain_file_identity_discards_saved_links(tmp_path, intervening):
    path = tmp_path / "saved.do"
    path.write_text(f"gen y = 1\nsave part.dta\n{intervening}\nuse part.dta, clear\ngen z = y")
    (value,) = trace_files([path], "z").provenance_chunk.statements[-1].inputs
    assert value.status == "external"
    assert not value.candidate_definitions


def test_append_does_not_certify_one_side_of_a_shared_variable(tmp_path):
    path = tmp_path / "shared.do"
    path.write_text(
        "gen y = 1\nsave part.dta\nuse base.dta, clear\ngen y = 2\nappend using part.dta\ngen z = y"
    )
    (value,) = trace_files([path], "z").provenance_chunk.statements[-1].inputs
    assert value.definition is None
    assert {r.start_line for r in value.candidate_definitions} == {1, 4}
