# Changes in do2screen-py

## 1.2.0 (2026-12-16)

- Shortened variable names link to a unique match when the columns and settings are known. Reports preserve the spelling in the script and flag uncertain matches, including repeated changes through a short name (#19).
- A captured rename retains its possible source and any previous value at the destination. Captured multi-column renames and drops remain unresolved.
- Merges and appends distinguish possible value sources from columns retained with missing values. Reports include saved definitions, shortened column selections and alternatives when a filename depends on a macro.
- Tracing recognizes explicit rename pairs, statistical outputs, grouping and weight inputs, and simple loops over named lists. Sorting and label listings no longer imply changes to values. Ambiguous column ranges retain possible earlier definitions.
- Conditional creation preserves possible earlier values and their source files (#12).
- Unresolved mentions identify name positions and simple loops over literal local lists. Column selections retain known names matching wildcards (#14, #13).
- Variable reports list row filters separately from calculation inputs (#15).
- Label tracking links named value sets to their definitions, edits and literal code text (#17).
- Preceding block comments retain their full line range (#16).
- The new report fields are optional. Existing saved results remain readable. The tested command dictionary is available through the [installation guide](https://randrescastaneda.github.io/do2screen-py/installation/). Version 0.6.0 remains supported with fewer recognized roles.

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
