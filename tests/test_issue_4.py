from do2screen import trace_files


def test_issue_4_example(tmp_path):
    source = """use "survey.dta", clear
gen y = x + 1
tab y
tabulate y x, missing
summarize y
list y in 1/5
assert y >= 0
levelsof y, local(levels)
order y x
duplicates report y
isid id
count if y == 1
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("utf-8"))
    result = trace_files([path], "y")
    assert [s.range.start_line for s in result.provenance_chunk.statements] == [2]
    assert result.provenance_chunk.target_unresolved_mentions == []
    assert {b.range.start_line for b in result.unresolved_blocks} == {1}
    expected = {
        3: {"y"},
        4: {"x", "y"},
        5: {"y"},
        6: {"y"},
        7: {"y"},
        8: {"y"},
        9: {"y", "x"},
        10: {"y"},
        11: {"id"},
        12: {"y"},
    }
    for line, names in expected.items():
        assert {
            (a.variable, a.kind) for a in result.attributed_ranges if a.range.start_line == line
        } == {(name, "referenced") for name in names}
