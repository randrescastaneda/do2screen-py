# Changes in do2screen-py

## 1.0.0 (unreleased)

Variable reports now link inputs to the definitions visible when each statement used them. Conditions and grouping variables contribute inputs. Changing or restoring the dataset changes which definitions can be used.

**Saved-record compatibility.** When confirmed and uncertain statements share a physical line, the line now belongs to `unresolved_blocks`. This changes the contents of `attributed_ranges` and the resulting file-wide coverage. To retrieve a confirmed statement on that line, read `provenance_chunk.statements` for the variable. Use `statement_text` for its exact source and `range.source_lines` for the full physical context. Records saved by 0.1.0 remain readable.

Markdown reports present each step and its inputs. New records save tracing options and both package versions. The tested command dictionary is version 0.5.0. [Installation instructions](docs/installation.md)
