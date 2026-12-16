import pytest

from do2screen import trace_files


def test_issue_5_example(tmp_path):
    source = """use "survey.dta", clear
gen y = x + 1
label variable y "Made-up label"
label define ylab 1 "One" 2 "Two"
label values y ylab
lab def ylab2 1 "Uno", replace
lab val y ylab2
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("utf-8"))
    result = trace_files([path], "y")
    assert result.provenance_chunk.target_unresolved_mentions == []
    assert [s.range.start_line for s in result.provenance_chunk.statements] == [2]
    assert [
        (b.range.start_line, b.reason) for b in result.unresolved_blocks if b.range.start_line > 1
    ] == [(4, "no_variable_attribution"), (6, "no_variable_attribution")]
    labelled = trace_files([path], "y", include_labels=True)
    assert [
        a.range.start_line
        for a in labelled.attributed_ranges
        if a.kind == "labelled" and a.variable == "y"
    ] == [3, 5, 7]
    assert [s.range.start_line for s in labelled.provenance_chunk.statements] == [2, 3, 5, 7]


@pytest.mark.parametrize("word", ["de", "def", "defi", "defin", "define"])
def test_label_definition_has_no_variable_mentions(tmp_path, word):
    path = tmp_path / "labels.do"
    path.write_text(f'la {word} y 1 "One"', encoding="utf-8")
    result = trace_files([path], "y", include_labels=True)
    assert result.unresolved_blocks[0].reason == "no_variable_attribution"
    assert not result.provenance_chunk.target_unresolved_mentions


@pytest.mark.parametrize(
    "word",
    ["var", "vari", "varia", "variab", "variabl", "variable", "val", "valu", "value", "values"],
)
def test_short_forms_match_the_full_label(tmp_path, word):
    path = tmp_path / "labels.do"
    args = 'y "Caption"' if word.startswith("var") else "y ylab"
    path.write_text(f"la {word} {args}", encoding="utf-8")
    result = trace_files([path], "y", include_labels=True)
    assert [(a.variable, a.kind) for a in result.attributed_ranges] == [("y", "labelled")]


def test_short_label_words_remain_variable_names_in_other_commands(tmp_path):
    path = tmp_path / "names.do"
    path.write_text("drop def val var", encoding="utf-8")
    result = trace_files([path], "def")
    assert [a.variable for a in result.attributed_ranges] == ["def", "val", "var"]


@pytest.mark.parametrize("word", ["l", "li", "lis", "list"])
def test_listing_label_names_does_not_use_or_redefine_variables(tmp_path, word):
    path = tmp_path / "labels.do"
    path.write_text(
        f'la def y 1 "Yes"\nla def été 1 "Summer"\nla {word} y été\ngen y = 1\nla val y y',
        encoding="utf-8",
    )
    result = trace_files([path], "y", include_labels=True)
    block = next(b for b in result.unresolved_blocks if b.range.start_line == 3)
    assert block.reason == "no_variable_attribution"
    chunk = result.provenance_chunk
    assert not chunk.target_unresolved_mentions
    assert [s.range.start_line for s in chunk.statements] == [4, 5]
    assert [d.range.start_line for d in chunk.value_labels[0].definitions] == [1]


def test_label_listing_with_unknown_options_stays_unresolved(tmp_path):
    path = tmp_path / "labels.do"
    path.write_text("label list y, unknown(x)")
    result = trace_files([path], "y")
    assert result.unresolved_blocks[0].reason == "unsupported_syntax"
