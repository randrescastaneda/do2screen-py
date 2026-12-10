from do2screen import trace_files


def test_issue_9_example(tmp_path):
    source = """* educación
gen y = x + 1 // educación
"""
    path = tmp_path / "example.do"
    path.write_bytes(source.encode("cp1252"))
    result = trace_files([path], "y")
    assert result.source.encoding == "windows-1252"
    (step,) = result.provenance_chunk.statements
    assert step.range.source_lines == [source.splitlines()[1]]
    assert step.statement_text == source.splitlines()[1]
    assert step.range.comment_start_line == 1
    assert any(
        d.code == "source_encoding" and d.source == str(path) for d in result.project_diagnostics
    )


def test_utf8_and_a_literal_replacement_character_do_not_trigger_fallback(tmp_path, capsys):
    path = tmp_path / "utf8.do"
    path.write_text("gen y = 1 // educación �", encoding="utf-8-sig")
    result = trace_files([path], "y")
    assert result.source.encoding == "utf-8-sig"
    assert result.provenance_chunk.statements[0].statement_text.endswith("educación �")
    assert not result.project_diagnostics
    assert not capsys.readouterr().err


def test_fallback_is_reported_once_for_a_repeated_source(tmp_path):
    path = tmp_path / "legacy.do"
    path.write_bytes("gen y = 1 // €".encode("cp1252"))
    result = trace_files([path, path], "y")
    diagnostics = [d for d in result.project_diagnostics if d.code == "source_encoding"]
    assert len(diagnostics) == 1
    assert diagnostics[0].context == {"encoding": "windows-1252", "bytes_replaced": "false"}


def test_mixed_source_preserves_utf8_and_converts_single_bytes(tmp_path):
    path = tmp_path / "mixed.do"
    path.write_bytes("gen y = 1 // niño ".encode() + b"educaci\xf3n\n")
    result = trace_files([path], "y")
    (step,) = result.provenance_chunk.statements
    assert step.statement_text == "gen y = 1 // niño educación"
    assert result.source.encoding == "mixed-utf-8-windows-1252"
    (diagnostic,) = result.project_diagnostics
    assert diagnostic.context == {"encoding": result.source.encoding, "bytes_replaced": "false"}
