# Reliability of variable traces in do2screen-py

## Fixes and verification

The 1.0.0 changes passed all 36 checks that exercise these findings across the four public tracing functions. Version 0.1.0 passed one of those checks. For example, line 206 now appears as two distinct instructions, and the second step identifies `age` as the condition input. The report identifies earlier definitions where they are known. [Executable checks](../../tests/test_derivation_evidence.py)

I repeated the comparison against do2screen (Stata) 4.0. The number of exact line-set matches rose from 6 to 10 out of 14. The four differences involve two requests over the same unresolved loop, a comment selected by Stata, and the numbering of a file with continued statements. The comparison checks the precise differences. [Reference cases and reproduction instructions](../../tests/fixtures/stata_reference/README.md)

The full Python 3.12 run with live Stata enabled produced 516 passes and four expected differences. Python 3.10, 3.11 and 3.13 each passed 515 tests with the separate live check switched off. A fresh installation of the built package passed all 36 checks. Version 1.0.0 marks the change in how saved records count mixed lines. [Compatibility note](../../CHANGELOG.md)

## Original assessment of version 0.1.0

do2screen-py is useful for finding and inspecting source code. I would check the original do-file before using its output to document how a variable was derived. The package can omit a condition, attach an input that changed too late, or report the opposite of what a Stata command did. Each can happen with 100% coverage. Coverage measures how many executable lines the package associated with any variable.

The strongest part of the output is the link back to the evidence. It preserves the file name, line numbers, and original text. It can report code it could not interpret, and a fresh directory report tells the reader when the order of files is unknown. I would keep these features.

## Where a trace can give a wrong answer

| Priority | Reproduced with the installed command dictionary | Consequence and proposed change |
|---|---|---|
| First | With `gen x = a`, then `gen out = x`, then `replace x = b`, both single-file and ordered-file tracing list `b` as an ancestor of `out`. An ancestor is an input used directly or through another variable. | The third line runs after `out` has its value. Follow the version of each input visible at the line that uses it. Keep later changes available in a separate history. [Single-file selection](../../src/do2screen/trace.py#L99) · [Ordered-file selection](../../src/do2screen/project.py#L925) |
| First | With `gen eligible = age >= 18` and `gen out = pay if eligible`, both functions list only `pay`. Similarly, `bysort group: egen out = mean(pay)` loses `group` and its definition. | The reader loses who qualifies or which observations were averaged together. Show formula inputs, conditions and grouping variables with their roles. Follow the definitions of each. [Assignment rules](../../src/do2screen/grammar.py#L401) · [Prefix handling](../../src/do2screen/parser.py#L602) |
| First | For a file containing only `replace out = a + b`, `trace()` returns both inputs. The ordered list, directory, and manifest functions return an empty ancestor list. A manifest is a file listing do-files in order. All four show the replacement. None issues a warning about its inputs. | Variables often arrive in a dataset. A replacement has visible inputs even when the original creation is outside the files. Preserve those inputs and identify the unknown starting definition. [Project handling of replacements](../../src/do2screen/project.py#L684) |
| First | `keep out` marks `out` as dropped. In the package's example it marks all seven named variables as dropped. Separately, `merge 1:1 id using "extra", generate(joined)` credits the creation to `_merge` and gives `joined` no source line. | Both examples name the wrong effect or variable without warning. The command dictionary classifies `keep` as removing variables, which by itself cannot identify the removed names. Obtain the needed command information in the shared dictionary. When the effect cannot be established, report the statement as unresolved. [Example line](../../tests/fixtures/tricky_harmonization.do#L226) · [Removal handling](../../src/do2screen/parser.py#L471) · [Merge handling](../../src/do2screen/grammar.py#L354) · [Stata keep manual](https://www.stata.com/manuals/ddrop.pdf) · [Stata merge manual](https://www.stata.com/manuals/dmerge.pdf) |
| First | Under semicolon delimiters, putting `gen out = a; mystery out;` on one line removes the unknown command from the list of unresolved blocks. An unresolved block is code the package could not attribute reliably. The displayed excerpt includes both commands under the marker for creating `out`. | Give each statement its own position within the line. Keep the original full line for inspection, retain the unknown command, and keep the existing rule that each physical line is counted once. [Handling of shared lines](../../src/do2screen/parser.py#L800) · [Excerpt rendering](../../src/do2screen/provenance.py#L104) |
| High | With `gen x = oldraw`, then `use "other.dta", clear`, then `gen out = x`, both functions list `oldraw` as an ancestor. The data load appears separately among unresolved blocks. | Reading a new dataset breaks the evidence connecting the two uses of `x`. Show that uncertainty at the point of use. Apply the same check when earlier data are restored. [Project dependency handling](../../src/do2screen/project.py#L641) |

## What a reader sees today

In the package's own do-file, line 206 creates `age_group` and then changes it for observations with `age >= 15`. The command-line report says “Resolved ancestor variables: none.” It prints the whole line twice, once for each statement. The report takes 222 lines of Markdown, the text format used for the readable report. It includes 23 unresolved blocks from across the file. All that detail still leaves the reader to discover the decisive input by reading the code. [Example line](../../tests/fixtures/tricky_harmonization.do#L206) · [Current report wording](../../src/do2screen/provenance.py#L135)

There is also a problem for previously saved results. When the newer excerpt field is missing, the report always prints “execution order.” I reproduced this by loading a directory result without that field. The saved result still identified the input as a directory. Use that information, and say when the available record cannot establish order or recover the original selection. [Older-result rendering](../../src/do2screen/provenance.py#L176)

## A report I would use

For the same example, the first screen could read as follows. This is a proposed display.

> **How was `age_group` derived?**  
> **Line 206, first statement.** Set `age_group` to 1.  
> **Line 206, second statement.** Set `age_group` to 2 where `age >= 15`.  
> **Input used in the condition.** `age`.  
> **Other code to review.** 23 blocks in this file could not be fully interpreted. Their effect on this variable is undetermined.

Show the exact Stata statement alongside each step, with its file and line. A reader should be able to follow an input back to its own source or see “used here, definition not found in the supplied files.” Put uncertainty beside the step it affects. Keep unattributable warnings accessible under a separate file-wide heading. For an empty result, say “no confirmed statement found” and show any evidence that limits that conclusion.

Expose the same information as optional additions to `TraceResult`, the record that callers save. For each step, identify the input, its role, and the earlier statement that supplies it when known. Also record the package and command-dictionary versions and whether the user asked to follow inputs or show labels. This allows a reader to distinguish disabled tracing from a search that found no inputs. Preserve the existing fields and their meanings. [Current result fields](../../src/do2screen/models.py#L229)

## What the reference comparison established

I tested do2screen-py 0.1.0 at revision `60ae401`, with command dictionary 0.4.0. I ran do2screen (Stata) 4.0 in StataNow 19.5 at the exact revision named by the Python tests. I compared the line numbers that Stata returned with all the physical lines in the Python excerpt for the requested variable and its inputs. Labels and input-following settings matched for each comparison. All 14 live Stata results also agreed with the corresponding saved Stata examples. [Reference revision and examples](https://github.com/randrescastaneda/do2screen/tree/8ac7de8c7e8e33d73c05ac0cca29861312fdc640/tests)

| Outcome | Single-variable requests |
|---|---|
| Same selected line numbers (6) | `income` with input following off, `wages`, `edlev`, `wage_num`, `sex`, `circ` |
| Different selected line numbers (8) | `income`, `income` with labels, `hhincome`, `longvar`, `avg_score`, `avg_score` with labels, `total`, `simple` |

For `income`, Stata returned lines 9, 10, 13, 14, and 15. Python also selected line 30, where the author drops inputs after calculating income. The distinction between derivation and subsequent history accounts for that difference. Other differences need individual interpretation. For `longvar`, Stata reports numbers for assembled code while Python reports physical source lines. For `avg_score`, Stata selects lines inside a loop and Python reports uncertainty about the loop. The six matches describe this sample and cannot be used as an accuracy estimate. [Stata income result](https://github.com/randrescastaneda/do2screen/blob/8ac7de8c7e8e33d73c05ac0cca29861312fdc640/tests/golden/var_income.txt) · [Stata delimiter example](https://github.com/randrescastaneda/do2screen/blob/8ac7de8c7e8e33d73c05ac0cca29861312fdc640/tests/golden/var_longvar.txt)

The Python suite produced 401 passes, 6 skips, and 31 expected failures. Its live comparison currently runs the example do-file itself and has no step that exports selected lines from do2screen (Stata). The saved Python expectations were reconstructed by hand. Many tests use a second, handwritten command dictionary, which also conflicts with the project's rule that there be one vocabulary source. For example, the substitute recognizes `clonevar`, while the installed dictionary returned unknown. Command coverage belongs in the shared dictionary. [Live test](../../tests/differential/test_differential.py#L41) · [Origin of Python examples](../../tests/fixtures/stata_golden/README.md) · [Test dictionary](../../tests/mock_registry.py#L14)

## Order of work

1. Establish a repeatable comparison using the original Stata examples and the real command dictionary. Compare the full excerpt when input following is on. Check physical positions and statement text where the two packages number code differently. Keep differences visible until their causes are understood.
2. Correct false links, missing inputs, and lost uncertainty. Use the small examples above as acceptance cases across all four ways of requesting a trace.
3. Introduce the reader-facing report and optional saved fields. Use the original line text, mark what is uncertain, and keep the full history available for audit.
