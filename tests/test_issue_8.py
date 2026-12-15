from do2screen import trace_files


def test_issue_8_example(tmp_path, registry):
    source = r"""use "survey.dta", clear
gen y = x + 1
numlabel ylab, mask(#.) add
labmask y, values(x)
renvars y \ z
local keepvars id y x
keep `keepvars'
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("utf-8"))
    result = trace_files([path], "y")
    blocks = {b.range.start_line: b for b in result.unresolved_blocks}
    assert blocks[6].reason == "no_variable_attribution"
    assert blocks[7].reason == "macro_or_loop"
    # numlabel ships with Stata and operates on label names.
    assert blocks[3].reason == "no_variable_attribution"
    unsupported = [4, 5]
    if registry.command_role("renvars") == "paired_rename":
        assert 5 not in blocks
        assert trace_files([path], "z").ancestors == ["y", "x"]
        unsupported = [4]
    mentions = result.provenance_chunk.target_unresolved_mentions
    assert [m.range.start_line for m in mentions] == [*unsupported, 6]
    for line in unsupported:
        assert blocks[line].reason == "unsupported_effect"
        assert blocks[line].context["origin"] == "user_written"


def test_local_list_preserves_a_target_mention_for_later_loop(tmp_path):
    path = tmp_path / "macro.do"
    path.write_text("local tozero y\nforeach v of local tozero {\n replace `v' = 0\n}")
    result = trace_files([path], "y")
    assert {b.range.start_line: b.reason for b in result.unresolved_blocks} == {
        1: "no_variable_attribution",
        2: "macro_or_loop",
    }
    declaration, loop = result.provenance_chunk.target_unresolved_mentions
    assert declaration.range.start_line == 1
    assert declaration.possible_effect == "read_only"
    assert (loop.range.start_line, loop.range.end_line) == (2, 4)
    assert loop.possible_effect == "modified"
    assert not result.ranges
