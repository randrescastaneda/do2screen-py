"""End-to-end checks of the findings from the variable trace assessment."""

import json

import pytest

from do2screen import trace, trace_directory, trace_files, trace_manifest


@pytest.fixture(params=["file", "files", "directory", "manifest"])
def inspect_example(request, tmp_path):
    path = tmp_path / "example.do"

    def inspect(source, target="out"):
        path.write_text(source, encoding="utf-8")
        if request.param == "file":
            return trace(path, target)
        if request.param == "files":
            return trace_files([path], target)
        if request.param == "directory":
            return trace_directory(tmp_path, target)
        manifest = tmp_path / "project.json"
        manifest.write_text(json.dumps({"version": 1, "files": [path.name]}), encoding="utf-8")
        return trace_manifest(manifest, target)

    return inspect


def selected(result):
    return [s.range.start_line for s in result.provenance_chunk.statements]


def test_input_changed_later(inspect_example):
    result = inspect_example("gen x = a\ngen out = x\nreplace x = b\n")
    assert set(result.ancestors) == {"x", "a"}
    assert selected(result) == [1, 2]


def test_condition(inspect_example):
    result = inspect_example("gen eligible = age >= 18\ngen out = pay if eligible\n")
    assert set(result.ancestors) == {"pay", "eligible", "age"}
    assert selected(result) == [1, 2]


def test_group(inspect_example):
    result = inspect_example("gen group = unit\nbysort group: egen out = mean(pay)\n")
    assert set(result.ancestors) == {"group", "unit", "pay"}
    assert selected(result) == [1, 2]


def test_modified_input_dataset_variable(inspect_example):
    result = inspect_example("replace out = a + b\n")
    assert set(result.ancestors) == {"a", "b"}
    assert selected(result) == [1]


def test_kept_variable_remains_available(inspect_example):
    result = inspect_example("gen x = a\nkeep x\ngen out = x\n")
    assert set(result.ancestors) == {"a", "x"}
    assert all((a.variable, a.kind) != ("x", "dropped") for a in result.attributed_ranges)


def test_merge_result_name(inspect_example):
    result = inspect_example('merge 1:1 id using "extra", generate(out)\n')
    created = [a.variable for a in result.attributed_ranges if a.kind == "created"]
    assert created == ["out"]
    assert selected(result) == [1]


def test_shared_line_explains_uncertainty(inspect_example):
    result = inspect_example("#delimit ;\ngen out = a; mystery out;\n#delimit cr\n")
    problems = [b for b in result.unresolved_blocks if b.range.start_line <= 2 <= b.range.end_line]
    assert any("mystery" in b.model_dump_json() for b in problems)


def test_loading_data_breaks_old_links(inspect_example):
    result = inspect_example('gen x = oldraw\nuse "other.dta", clear\ngen out = x\n')
    assert "oldraw" not in result.ancestors
    assert selected(result) == [3]


def test_restoring_data_restores_earlier_definition(inspect_example):
    result = inspect_example("gen x = orig\npreserve\nreplace x = changed\nrestore\ngen out = x\n")
    assert set(result.ancestors) == {"x", "orig"}
    assert selected(result) == [1, 5]
