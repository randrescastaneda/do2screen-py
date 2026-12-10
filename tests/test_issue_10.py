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
