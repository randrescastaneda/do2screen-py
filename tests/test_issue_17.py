from do2screen import TraceResult, trace, trace_files
from do2screen.provenance import render_markdown


def test_definition_ranges_and_literal_codes(tmp_path):
    path = tmp_path / "labels.do"
    path.write_text("""use "people.dta", clear
gen y = x == 1
label define ylab 0 "No" 1 "Yes"
label values y ylab
lab def ylab 2 "Unsure", add
lab def ylab 1 "Confirmed", modify
""")
    result = trace_files([path], "y", include_labels=True)
    assert result.ancestors == ["x"]
    (label,) = result.provenance_chunk.value_labels
    assert (label.variable, label.name, label.range.start_line) == ("y", "ylab", 4)
    assert [(d.range.start_line, d.mode, d.pairs) for d in label.definitions] == [
        (3, "define", {"0": "No", "1": "Yes"}),
        (5, "add", {"2": "Unsure"}),
        (6, "modify", {"1": "Confirmed"}),
    ]
    assert "Confirmed" in render_markdown(result)
    assert TraceResult.model_validate_json(result.model_dump_json()) == result
    assert not trace_files([path], "y").provenance_chunk.value_labels


def test_inputs_take_labels_visible_at_use_even_after_value_change(tmp_path):
    path = tmp_path / "input.do"
    path.write_text("""gen a = raw
lab def flags -1 "Unknown" /// ignored 7 "Other"
    .a "Skipped" /* 5 "Ignored" */ 1 "A, B"
lab val a b flags
replace a = 0 if a == .
gen y = a
lab def flags 1 "Later", replace
""")
    result = trace(path, "y", include_labels=True)
    (label,) = result.provenance_chunk.value_labels
    assert label.variable == "a"
    (definition,) = label.definitions
    assert definition.pairs == {"-1": "Unknown", ".a": "Skipped", "1": "A, B"}
    assert definition.range.end_line == 3
    assert not trace(
        path, "y", include_labels=True, follow_parents=False
    ).provenance_chunk.value_labels


def test_definitions_do_not_cross_dataset_changes(tmp_path):
    first, second = tmp_path / "a.do", tmp_path / "b.do"
    first.write_text('lab def flags 1 "Previous"')
    second.write_text('use "other.dta"\nlab val y flags\nlab def flags 1 "Current"')
    (label,) = trace_files([first, second], "y", include_labels=True).provenance_chunk.value_labels
    assert [d.pairs for d in label.definitions] == [{"1": "Current"}]


def test_detaching_a_label_prevents_later_inputs_inheriting_it(tmp_path):
    path = tmp_path / "detach.do"
    path.write_text('lab def flags 1 "Yes"\nlab val x flags\nlab val x .\ngen y = x')
    assert not trace(path, "y", include_labels=True).provenance_chunk.value_labels


def test_restoring_data_restores_the_original_label_set(tmp_path):
    path = tmp_path / "restored.do"
    path.write_text("""lab def flags 1 "Original"
lab val y flags
preserve
lab def flags 1 "Temporary", modify
restore
lab def flags 2 "Extra", add
""")
    (label,) = trace(path, "y", include_labels=True).provenance_chunk.value_labels
    assert [d.pairs for d in label.definitions] == [{"1": "Original"}, {"2": "Extra"}]


def test_literal_text_across_comments_and_short_add(tmp_path):
    path = tmp_path / "literal.do"
    path.write_text("""#delimit ;
lab def flags 0 No 1 Yes // 8 "comment"
  2 /* note */ "Maybe";
lab def flags 3 "$5" 4 "Price $" 5 "$dynamic", a;
lab val y flags;
""")
    (label,) = trace(path, "y", include_labels=True).provenance_chunk.value_labels
    assert [(d.mode, d.pairs) for d in label.definitions] == [
        ("define", {"0": "No", "1": "Yes", "2": "Maybe"}),
        ("add", {"3": "$5", "4": "Price $"}),
    ]
