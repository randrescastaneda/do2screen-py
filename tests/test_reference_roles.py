"""Keep uncertainty visible while distinguishing how a name is used."""

import pytest

from do2screen import trace_files


def _trace(tmp_path, source, name="x"):
    path = tmp_path / "reference.do"
    path.write_text(source)
    return trace_files([path], name)


_CHECK = """local cols id x y
local n : word count `cols'
forvalues i=1/`n' {
    capture confirm var `:word `i' of `cols'', exact
    if _rc {
        display "check cols"
    }
}
keep `cols'
order `cols'
"""


def test_checked_column_list_keeps_original_evidence(tmp_path):
    report = _trace(tmp_path, _CHECK)
    mention, = report.provenance_chunk.target_unresolved_mentions
    assert mention.reference_role == "checked_list"
    assert mention.possible_effect == "read_only"
    assert sorted(b.range.start_line for b in report.unresolved_blocks) == [1, 2, 3, 9, 10]
    assert not report.provenance_chunk.statements


@pytest.mark.parametrize("extra", [
    "replace `cols' = 1",
    "foreach v of local cols {\n replace `v' = .\n}",
    'local copied "`cols\'"',
    "local cols a b",
    "include other.do",
    "do nested.do",
    "drop `cols'",
    "keep if `cols'",
    "local alias ``which''",
])
def test_checked_list_rejects_other_uses(tmp_path, extra):
    report = _trace(tmp_path, _CHECK + extra)
    first = report.provenance_chunk.target_unresolved_mentions[0]
    assert first.reference_role is None


def test_count_and_selection_do_not_prove_checked_list(tmp_path):
    report = _trace(tmp_path, "local cols x y\nlocal n : word count `cols'\nkeep `cols'")
    assert report.provenance_chunk.target_unresolved_mentions[0].reference_role is None


@pytest.mark.parametrize("file", ['"`folder\'/wave.dta"', '"$root/wave.dta"', "`temp'"])
def test_dynamic_merge_keys_are_not_confirmed_sources(tmp_path, file):
    report = _trace(tmp_path, f"merge id x using {file}")
    mention, = report.provenance_chunk.target_unresolved_mentions
    assert mention.reference_role == "merge_key"
    assert mention.possible_effect is None
    assert report.unresolved_blocks and not report.attributed_ranges


@pytest.mark.parametrize("args", [
    "x using `temp', update", "x x using `temp'", "x using `a' `b'", "x using bad.dta, keep(z)",
    "x using `temp', _merge(x)", "x y* using `temp'",
])
def test_uncertain_key_syntax_gets_no_new_claim(tmp_path, args):
    report = _trace(tmp_path, f"merge {args}")
    mentions = report.provenance_chunk.target_unresolved_mentions
    assert mentions and all(m.reference_role is None for m in mentions)


def test_names_between_statistics_are_not_function_calls(tmp_path):
    source = "collapse (sum)v* (mean)x (mean)y (mean)z, by(id)"
    report = _trace(tmp_path, source)
    mention, = report.provenance_chunk.target_unresolved_mentions
    assert mention.possible_effect == "modified"
    assert not report.attributed_ranges
    assert not _trace(tmp_path, source, "mean").provenance_chunk.target_unresolved_mentions
    option, = _trace(tmp_path, source, "id").provenance_chunk.target_unresolved_mentions
    assert option.option_name == "by" and option.possible_effect is None


def test_indirect_list_use_prevents_reference_only_conclusion(tmp_path):
    source = 'local other "cols"\n' + _CHECK + """foreach item of local `other' {
        replace `item' = .
    }"""
    first = _trace(tmp_path, source).provenance_chunk.target_unresolved_mentions[0]
    assert first.reference_role is None


def test_quoted_lookup_of_local_is_not_a_checked_list(tmp_path):
    source = _CHECK + 'mata: st_local("cols")'
    first = _trace(tmp_path, source).provenance_chunk.target_unresolved_mentions[0]
    assert first.reference_role is None


def test_apostrophe_in_filename_does_not_imply_expansion(tmp_path):
    report = _trace(tmp_path, """merge x using "Bill's file.dta" """)
    assert all(m.reference_role is None
               for m in report.provenance_chunk.target_unresolved_mentions)


@pytest.mark.parametrize("suffix", ["", ", by(id) cw"])
def test_multiple_statistics_with_other_options(tmp_path, suffix):
    report = _trace(tmp_path, "collapse (mean)x (sum)y" + suffix)
    mention, = report.provenance_chunk.target_unresolved_mentions
    assert mention.possible_effect == "modified"
