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


def test_output_options_and_destructive_subcommands_stay_uncertain(tmp_path):
    path = tmp_path / "variants.do"
    path.write_text("tab y, gen(flag)\nduplicates drop y, force\nduplicates tag y, gen(flag)\n")
    result = trace_files([path], "y")
    assert [b.range.start_line for b in result.unresolved_blocks] == [1, 2, 3]
    assert not result.attributed_ranges


def test_notes_text_and_option_names_do_not_become_variables(tmp_path):
    path = tmp_path / "notes.do"
    path.write_text("note y: a note about x\nlevelsof y, local(saved)\nduplicates r y\n")
    result = trace_files([path], "y")
    assert [(a.variable, a.kind) for a in result.attributed_ranges] == [("y", "referenced")] * 3
    assert not result.unresolved_blocks


def test_short_options_and_column_position(tmp_path):
    path = tmp_path / "options.do"
    path.write_text("sum y, d\ntab y, m\ntab y, mi nol\norder y, after(x)\n")
    result = trace_files([path], "y")
    assert result.unresolved_blocks == []
    assert [(a.range.start_line, a.variable) for a in result.attributed_ranges] == [
        (1, "y"),
        (2, "y"),
        (3, "y"),
        (4, "y"),
        (4, "x"),
    ]
