from do2screen import trace_files


def test_issue_7_example(tmp_path):
    source = """use "survey.dta", clear
gen y = x + 1
format y %4.0f
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("utf-8"))
    result = trace_files([path], "y")
    assert [s.range.start_line for s in result.provenance_chunk.statements] == [2]
    assert [(a.variable, a.kind) for a in result.attributed_ranges if a.range.start_line == 3] == [
        ("y", "referenced")
    ]
    assert result.provenance_chunk.target_unresolved_mentions == []


def test_format_first_with_several_variables_preserves_their_inputs(tmp_path):
    path = tmp_path / "format.do"
    path.write_text("gen y = x\nform %9.0g y x\ngen z = y\n")
    result = trace_files([path], "z")
    assert [(a.variable, a.kind) for a in result.attributed_ranges if a.range.start_line == 2] == [
        ("y", "referenced"),
        ("x", "referenced"),
    ]
    assert result.provenance_chunk.statements[-1].inputs[0].definition.start_line == 1
