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


@pytest.mark.parametrize(
    "operation",
    [
        "foreach v of local vars {\n replace y = `v'\n save p.dta, replace\n}",
        "if flag {\n replace y = 2\n save p.dta, replace\n}",
        'do "unavailable.do"',
        "unrecognized_tool y",
        "shell cp other.dta p.dta",
    ],
)
@pytest.mark.parametrize("reader", ["single", "project"])
def test_unobserved_writes_invalidate_saved_file(tmp_path, operation, reader):
    from do2screen import trace

    path = tmp_path / "example.do"
    path.write_text(f"gen y = 1\nsave p.dta\n{operation}\nuse p.dta\ngen z = y")
    result = trace(path, "z") if reader == "single" else trace_files([path], "z")
    (value,) = result.provenance_chunk.statements[-1].inputs
    assert value.status == "external"
    assert value.candidate_definitions == []


def test_resolved_include_preserves_a_saved_file(tmp_path):
    child = tmp_path / "child.do"
    child.write_text("gen other = 1")
    path = tmp_path / "example.do"
    path.write_text('gen y = 1\nsave p.dta\ndo "child.do"\nuse p.dta\ngen z = y')
    (value,) = trace_files([path], "z").provenance_chunk.statements[-1].inputs
    assert [r.start_line for r in value.candidate_definitions] == [1]


@pytest.mark.parametrize(
    "options, expected",
    [
        ("keep(match)", [1]),
        ("keep(master)", []),
        ("keepusing(y) keep(match) nogen", [1]),
        ("keepusing(w)", []),
        ("keepusing(y*)", []),
    ],
)
def test_merge_filters_saved_file_candidates(tmp_path, options, expected):
    path = tmp_path / "filtered.do"
    path.write_text(
        "gen y = 1\nsave p.dta\nuse base.dta, clear\n"
        f"merge 1:1 id using p.dta, {options}\ngen z = y"
    )
    (value,) = trace_files([path], "z").provenance_chunk.statements[-1].inputs
    assert [r.start_line for r in value.candidate_definitions] == expected


def test_unreadable_ordered_root_discards_saved_links(tmp_path):
    first, missing, last = [tmp_path / f"{n}.do" for n in range(3)]
    first.write_text("gen y = 1\nsave p.dta")
    last.write_text("use p.dta\ngen z = y")
    result = trace_files([first, missing, last], "z")
    assert result.provenance_chunk.statements[-1].inputs[0].candidate_definitions == []


def test_matched_rows_keep_the_master_definition(tmp_path):
    path = tmp_path / "matched.do"
    path.write_text(
        "gen y = 1\nsave p.dta\nuse base.dta, clear\ngen y = 2\n"
        "merge 1:1 id using p.dta, keep(match)\ngen z = y"
    )
    (value,) = trace_files([path], "z").provenance_chunk.statements[-1].inputs
    assert value.definition.start_line == 4
    assert not value.candidate_definitions


def test_using_only_rows_take_the_incoming_definition(tmp_path):
    path = tmp_path / "using.do"
    path.write_text(
        "gen y = 1\nsave p.dta\nuse base.dta, clear\ngen y = 2\n"
        "merge 1:1 id using p.dta, keep(using)\ngen z = y"
    )
    (value,) = trace_files([path], "z").provenance_chunk.statements[-1].inputs
    assert [r.start_line for r in value.candidate_definitions] == [1]


def test_legacy_merge_links_literal_file_and_uses_each_key(tmp_path):
    path = tmp_path / "legacy.do"
    path.write_text("""gen x = raw
save "old file.dta"
use other.dta, clear
merge id wave using "old file.dta"
gen out = x
""")
    result = trace_files([path], "out")
    value = result.provenance_chunk.statements[-1].inputs[0]
    assert [c.start_line for c in value.candidate_definitions] == [1]
    assert [(a.variable, a.kind) for a in result.attributed_ranges if a.range.start_line == 4] == [
        ("_merge", "created"), ("id", "referenced"), ("wave", "referenced"),
    ]
    assert not trace_files([path], "wave").provenance_chunk.target_unresolved_mentions


@pytest.mark.parametrize("args", [
    'id using "one.dta" "two.dta"', 'id using "$folder/other.dta"',
    'id using old.dta, keep(x)', 'id using old.dta, _merge(check)',
    'id* using old.dta', 'id id using old.dta', 'id using',
])
def test_uncertain_legacy_merge_stays_unresolved(tmp_path, args):
    path = tmp_path / "uncertain.do"
    path.write_text(f"merge {args}")
    result = trace_files([path], "id")
    assert not result.attributed_ranges
    assert len(result.unresolved_blocks) == 1
