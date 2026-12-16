# Changes in do2screen-py

## Unreleased

- Repeated changes through short names remain visible. Renamed columns lose their old spelling. A captured rename retains its possible source and any previous value at the destination. Captured multi-column renames and drops remain unresolved.
- File combinations now account for shortened column selections and `_all`. The columns used to match rows retain their values when only one side survives.

- Calculation reports retain abbreviated variable spellings and flag competing names. A unique name can be linked when the column names are known and the registry identifies the abbreviation setting (#19).

- A merge can keep an empty column even when it discards its rows. The optional `StatementInput.column_only_boundaries` records this possibility separately from value sources. Appends respect literal `keep()` column lists.

- Input reports show possible saved definitions and explain both outcomes of conditional creation.
- The optional `StatementInput.candidate_boundaries` lists file operations that could contribute values to the same column. Simple merges and appends with dynamic paths can bring back a dropped column without claiming an exact file match.

- Conditional creation preserves possible earlier values and their source files (#12).
- Unresolved mentions identify name positions and simple loops over literal local lists. Column selections retain known names matching wildcards (#14, #13).
- Variable reports list row filters separately from calculation inputs (#15).
- Label tracking links named value sets to their definitions, edits and literal code text (#17).
- Preceding block comments retain their full line range (#16).

## 1.1.0 (2026-12-11)

- Read-only commands and display formats now count as references. Their lines can raise coverage and reduce unresolved counts. Short label forms follow the same rules as full forms. Group renames retain the corresponding input for each output.
- Literal local lists remain visible as possible variable mentions. Known community commands with unmodeled behavior carry `context.origin = "user_written"`.
- A saved dataset can contribute `candidate_definitions` even when an input is marked `external`. Consumers following these inputs should check the candidates. Unobserved writes invalidate remembered saves.
- The optional `SourceProvenance.encoding` field records how source text was read. Single-file and project results carry `source_encoding` diagnostics for Windows-1252 and mixed files. The reader also warns on standard error. Older saved results still load.
- Tracing with an installed dictionary requires version 0.6.0 or newer and the command roles used by this tracer. Incompatible installations raise a registry error.

## 1.0.0

Variable reports now link inputs to the definitions visible when each statement used them. Conditions and grouping variables contribute inputs. Changing or restoring the dataset changes which definitions can be used.

**Saved-record compatibility.** When confirmed and uncertain statements share a physical line, the line now belongs to `unresolved_blocks`. This changes the contents of `attributed_ranges` and the resulting file-wide coverage. To retrieve a confirmed statement on that line, read `provenance_chunk.statements` for the variable. Use `statement_text` for its exact source and `range.source_lines` for the full physical context. Records saved by 0.1.0 remain readable.

Markdown reports present each step and its inputs. New records save tracing options and both package versions. The tested command dictionary is version 0.5.0. [Installation instructions](docs/installation.md)
