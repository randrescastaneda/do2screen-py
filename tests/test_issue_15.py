import pytest

from do2screen import trace, trace_directory, trace_files
from do2screen.provenance import render_markdown


@pytest.mark.parametrize("option", ["", " nogen"])
def test_filters_are_separate_from_value_inputs(tmp_path, option):
    path = tmp_path / "filters.do"
    path.write_text(f"""use "people.dta", clear
keep if resp == 1
drop if dup == 1
merge m:1 hh using "hh.dta", keep(match){option}
gen y = x + 1
save "out.dta", replace
""")
    for result in (trace(path, "y"), trace_files([path], "y")):
        assert result.ancestors == ["x"]
        assert [s.range.start_line for s in result.provenance_chunk.statements] == [5]
        assert [
            (r.range.start_line, r.kind, r.condition_inputs)
            for r in result.provenance_chunk.row_events
        ] == [(2, "keep if", ["resp"]), (3, "drop if", ["dup"]), (4, "merge keep(match)", [])]
        assert "## Row filters" in render_markdown(result)


def test_only_filters_for_the_built_and_saved_data(tmp_path):
    path = tmp_path / "scope.do"
    path.write_text("""drop if earlier
use "in.dta"
keep id x
gen y = x
preserve
drop if scratch
restore
drop if excluded
save "out.dta"
drop if later
use "unrelated.dta"
keep if other
""")
    (row,) = trace_files([path], "y").provenance_chunk.row_events
    assert row.condition_inputs == ["excluded"]


def test_unordered_files_and_ordinary_merge_do_not_supply_filters(tmp_path):
    (tmp_path / "a.do").write_text("drop if elsewhere")
    (tmp_path / "b.do").write_text("merge 1:1 id using data.dta\ngen y = x\nkeep in 1/10")
    (row,) = trace_directory(tmp_path, "y").provenance_chunk.row_events
    assert row.kind == "keep in"
    assert row.occurrence_sequence is None


@pytest.mark.parametrize(
    "command",
    [
        "quietly merge m:1 id using b.dta, keep(match)",
        'merge m:1 id using "$dir/b.dta", keep(match)',
        "merge m:1 id using b.dta, keep(match) /* note */",
        "merge m:1 id using `path', keep(match)",
    ],
)
def test_filter_does_not_need_a_known_file_link(tmp_path, command):
    path = tmp_path / "options.do"
    path.write_text(f"{command}\ngen y = x")
    (row,) = trace(path, "y").provenance_chunk.row_events
    assert row.kind == "merge keep(match)"


@pytest.mark.parametrize("save", ["", "save b.dta"])
def test_reloaded_target_keeps_later_filters(tmp_path, save):
    path = tmp_path / "reloaded.do"
    path.write_text(f"gen y=x\nsave a.dta\nuse a.dta, clear\nkeep if a\n{save}")
    (row,) = trace(path, "y").provenance_chunk.row_events
    assert row.condition_inputs == ["a"]
