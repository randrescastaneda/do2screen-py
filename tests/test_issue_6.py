import pytest

from do2screen import trace_files


def test_issue_6_example(tmp_path):
    source = """use "survey.dta", clear
gen a = 1
gen b = 2
rename (a b) (c d)
gen e = c + d
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("utf-8"))
    result = trace_files([path], "c")
    steps = result.provenance_chunk.statements
    assert [s.range.start_line for s in steps] == [2, 4]
    assert result.ancestors == ["a"]
    assert result.provenance_chunk.target_unresolved_mentions == []
    assert [(i.variable, i.definition.start_line) for i in steps[-1].inputs] == [("a", 2)]
    other = trace_files([path], "d")
    assert other.ancestors == ["b"]
    assert [s.range.start_line for s in other.provenance_chunk.statements] == [3, 4]
    combined = trace_files([path], "e")
    assert set(combined.ancestors) == {"a", "b", "c", "d"}

    renames = [s for s in combined.provenance_chunk.statements if s.range.start_line == 4]
    assert len(renames) == 1
    assert [(i.variable, i.definition.start_line) for i in renames[0].inputs] == [
        ("a", 2),
        ("b", 3),
    ]


def test_swapping_names_reads_both_old_values_before_renaming(tmp_path):
    path = tmp_path / "swap.do"
    path.write_text("gen a = 1\ngen b = 2\nren (a b) (b a)\ngen y = a + b\n")
    result = trace_files([path], "y")
    rename, final = result.provenance_chunk.statements[-2:]
    assert [(i.variable, i.definition.start_line) for i in rename.inputs] == [("a", 1), ("b", 2)]
    assert [(i.variable, i.definition.start_line) for i in final.inputs] == [("a", 3), ("b", 3)]


@pytest.mark.parametrize("arguments", ["(*_old) (*_new)", "*, lower", "(a b) (c)", "(a a) (c d)"])
def test_indeterminate_pairs_remain_unresolved(tmp_path, arguments):
    path = tmp_path / "names.do"
    path.write_text(f"rename {arguments}\n")
    result = trace_files([path], "c")
    assert not result.attributed_ranges
    assert [b.reason for b in result.unresolved_blocks] == ["unsupported_syntax"]
