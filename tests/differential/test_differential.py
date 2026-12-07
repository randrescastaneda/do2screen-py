"""Compare the public variable report with the original do2screen (Stata) results."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from do2screen import trace

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "stata_reference"
CASES = json.loads((CORPUS / "reference.json").read_text(encoding="utf-8"))


def _case_name(case):
    suffix = "-labels" if case["include_labels"] else ""
    if not case["follow_parents"]:
        suffix += "-direct"
    return case["variable"] + suffix


@pytest.mark.parametrize("case", CASES, ids=_case_name)
def test_report_matches_stata(case):
    result = trace(
        CORPUS / case["source"],
        case["variable"],
        follow_parents=case["follow_parents"],
        include_labels=case["include_labels"],
    )
    chunk = result.provenance_chunk
    assert chunk is not None
    lines = {
        number
        for step in chunk.statements
        for number in range(step.range.start_line, step.range.end_line + 1)
    }
    expected = set(case["lines"])
    if lines == expected:
        return

    # Accept only the exact documented discrepancies as expected failures.
    # A new line appearing or disappearing on any case must still fail CI.
    if case["variable"] == "avg_score" and lines == expected - {11, 12}:
        assert any(
            b.reason == "macro_or_loop" and b.range.start_line <= 11 <= 12 <= b.range.end_line
            for b in result.unresolved_blocks
        )
        pytest.xfail("Stata selects loop lines 11–12; Python reports their unknown effects")
    if case["variable"] == "total" and lines == expected - {3}:
        source = (CORPUS / case["source"]).read_text(encoding="utf-8").splitlines()
        assert source[2].startswith("*")
        pytest.xfail("Stata selects comment line 3; Python limits the excerpt to statements")
    if case["variable"] == "longvar" and expected == {2, 4, 6}:
        physical = {12, 13, 20, 27, 32, 33, 35, 36, 37, 38, 40}
        assert lines == physical
        assert [(r.start_line, r.end_line) for r in result.ranges] == [(35, 38), (40, 40)]
        pytest.xfail("Stata numbers assembled statements; Python preserves physical lines")
    assert sorted(lines) == case["lines"]


def test_live_stata_reference(tmp_path):
    """Run only the tracer in Stata. Input files are read as text by that tracer."""
    stata = os.environ.get("DO2SCREEN_STATA_BIN")
    if not stata:
        pytest.skip("set DO2SCREEN_STATA_BIN to run the live Stata comparison")
    binary = shutil.which(stata)
    assert binary, f"Stata executable unavailable at {stata!r}"
    driver = ["set more off"]
    reference = os.environ.get("DO2SCREEN_STATA_REFERENCE")
    if reference:
        # Copy the approved reference ado files locally. This avoids quoting
        # arbitrary system paths inside the generated Stata program.
        ado = Path(reference)
        assert (ado / "do2screen.ado").is_file()
        (tmp_path / "reference").mkdir()
        for path in ado.glob("*.ado"):
            shutil.copyfile(path, tmp_path / "reference" / path.name)
        driver.append('adopath ++ "reference"')
    driver.append("which do2screen")
    for n, case in enumerate(CASES):
        source = case["source"]
        shutil.copyfile(CORPUS / source, tmp_path / source)
        options = [f"variables({case['variable']})"]
        if case["include_labels"]:
            options.append("labels")
        if not case["follow_parents"]:
            options.append("noprevious")
        driver.extend([
            "capture frame drop _fr_do2screen",
            f'do2screen using "{source}", {" ".join(options)}',
            "frame _fr_do2screen: quietly levelsof line, local(selected)",
            f'file open answer using "case{n}.txt", write text replace',
            'file write answer "`selected\'" _n',
            "file close answer",
        ])
    (tmp_path / "compare.do").write_text("\n".join(driver) + "\n", encoding="utf-8")
    subprocess.run([binary, "-b", "do", "compare.do"], cwd=tmp_path, check=True, timeout=240)
    for n, case in enumerate(CASES):
        answer = tmp_path / f"case{n}.txt"
        assert answer.exists(), (
            f"reference failed for {_case_name(case)}; see {tmp_path}/compare.log"
        )
        assert [int(token) for token in answer.read_text().split()] == case["lines"]
