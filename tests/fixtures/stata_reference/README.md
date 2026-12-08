# Reference results from do2screen (Stata)

These five do-files are byte copies from the original [Stata test collection](https://github.com/randrescastaneda/do2screen/tree/8ac7de8c7e8e33d73c05ac0cca29861312fdc640/tests/examples). The accompanying license comes from the same project's published source.

For each request, `reference.json` records the line numbers in the Stata results frame, `_fr_do2screen`. The 14 requests were run with StataNow 19.5 and do2screen (Stata) 4.0 at revision `8ac7de8c7e8e33d73c05ac0cca29861312fdc640`. Each result also matched its saved output in the original project. The numbers for statements joined across lines are the numbers reported by the Stata package.

The JSON file records only the reference answers. Changes to do2screen-py cannot regenerate them.

Run the Python comparison with `python -m pytest -q tests/differential`. To verify the saved answers, set `DO2SCREEN_STATA_BIN` to your Stata executable and `DO2SCREEN_STATA_REFERENCE` to a checkout of the Stata revision above. Run the same command. The live check reads every example through do2screen (Stata) and compares every returned line with the saved answer.

Ten of the 14 requests match exactly. Two requests for `avg_score` place the same two loop lines in Python's unresolved blocks. For `total`, Stata also selects a comment. For `longvar`, Stata returns assembled-line numbers and Python returns original physical locations. The comparison checks the precise differences before marking these four cases as expected failures. Any additional discrepancy fails the test.
