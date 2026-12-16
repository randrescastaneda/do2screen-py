# Output & Response Formats

The Python API returns a frozen Pydantic v2 `TraceResult`. The `do2screen` CLI
writes either that model as one JSON document or a human-readable Markdown
provenance document to stdout and communicates the outcome through its exit
code.

## Choosing an Output

JSON is the default and is the stable choice for applications, databases, and
automated pipelines:

```sh
do2screen path/to/source.do income
do2screen path/to/source.do income --format json --indent 2
```

Markdown is intended for human review, reports, issue discussions, and
downstream prompts where the resolved code and uncertainty should be visible:

```sh
do2screen path/to/source.do income --format markdown
do2screen path/to/source.do income --format markdown > income-provenance.md
```

`--indent` only affects JSON. Both formats are deterministic projections of the
same `TraceResult`; selecting Markdown does not rerun or reinterpret the parser.

In Python, consume `result.provenance_chunk` for structured integration. Use
`render_markdown(result)` when the application needs the same document produced
by the CLI:

```python
from do2screen import trace
from do2screen.provenance import render_markdown

result = trace("path/to/source.do", "income")
chunk = result.provenance_chunk
document = render_markdown(result)
```

---

## TraceResult

The top-level result of tracing one variable through one source graph.

| Field | Type | Description |
|---|---|---|
| `variable` | `str` | The traced target variable |
| `ranges` | `list[LineRange]` | Lifecycle ranges of the target across all sources |
| `ancestors` | `list[str]` | Recursively resolved ancestors (empty when `follow_parents=False`) |
| `attributed_ranges` | `list[RangeAttribution]` | Physical ranges attributed to variables across the files |
| `unresolved_blocks` | `list[UnresolvedBlock]` | Regions that could not be attributed |
| `coverage` | `float` | Fraction of executable lines covered by at least one attribution |
| `sources` | `list[SourceProvenance]` | Provenance of every traversed source, in traversal order |
| `source` | `SourceProvenance` | Provenance of the root source (the first requested source in project mode) |
| `input_mode` | `"files" \| "directory" \| "manifest" \| None` | Project input mode; `None` for legacy `trace()` |
| `project_files` | `list[str]` | Canonical accepted inputs and sources reached by includes |
| `variable_identities` | `list[VariableIdentity]` | Occurrence-qualified definition contexts |
| `manifest_path` | `str \| None` | Canonical manifest path for manifest input |
| `project_diagnostics` | `list[ProjectDiagnostic]` | Non-terminal project uncertainty and input facts |
| `provenance_chunk` | `VariableProvenanceChunk \| None` | Target-focused auditable lineage slice; defaulted for old persisted JSON |
| `settings` | `TraceSettings \| None` | Versions of the package and registry, plus `follow_parents` and `include_labels` used for this result |

A physical line that includes any unresolved statement belongs to the unresolved
inventory. A confirmed statement sharing that line remains available at its
exact position in the variable's `ranges` and `provenance_chunk.statements` when
selected. This keeps line counts and statement-level evidence consistent.

---

## LineRange

An inclusive range of physical source lines.

| Field | Type | Description |
|---|---|---|
| `source` | `str` | Path of the source file |
| `start_line` | `int` | First physical line (1-based, inclusive) |
| `end_line` | `int` | Last physical line (1-based, inclusive) |
| `start_column` | `int \| None` | First character of the statement on its first line, counted from 1 |
| `end_column` | `int \| None` | Last character of the statement on its last line, counted from 1 |
| `comment_start_line` | `int \| None` | First line of a preceding full-line comment |
| `comment_end_line` | `int \| None` | Last line of that preceding comment |
| `source_lines` | `list[str]` | Decoded physical lines from `start_line` through `end_line`, without terminators |

When a statement is preceded by a contiguous block of full-line comments, the
comment range is included so the consumer can display the comments alongside the
code. A full-line `/* ... */` comment includes its opening, closing, and all
interior lines, even blank ones. A blank line after the comment breaks the link.

`source_lines` is inclusive and ordered, so its length is
`end_line - start_line + 1`. A leading UTF-8 byte-order mark is removed. All valid UTF-8
sequences are preserved. The reader decodes individual invalid bytes with
Windows-1252. A `source_encoding` diagnostic identifies legacy or mixed
text, reports any replacement characters introduced for unreadable bytes,
and accompanies the warning written to standard error.

---

## RangeAttribution

One attributed executable statement tied to one variable.

| Field | Type | Description |
|---|---|---|
| `range` | `LineRange` | Physical line range of the statement |
| `variable` | `str` | The variable the statement affects or references |
| `kind` | `Kind` | Lifecycle or dependency kind |

### Kind

The kind of attribution recorded for a range:

| Value | Meaning |
|---|---|
| `created` | The variable is created (e.g. `gen x = ...`) |
| `modified` | The variable is modified in place (e.g. `replace x = ...`) |
| `dropped` | The variable is removed (e.g. `drop x`) |
| `labelled` | The variable receives a label (e.g. `label variable x "..."`) |
| `referenced` | The variable is referenced in an expression but not affected; this is a dependency attribution, not a lifecycle event |

A read-only statement with literal variable names can produce `referenced`
records. For example, `tab y` and `count if y == 1` reference `y`. A
tabulation that generates new variables and an unmodeled subcommand or option
remain unresolved. A read with no concrete variable to attribute is recorded
under `no_variable_attribution`.

A literal `format y %4.0f` records a reference to `y` and preserves the line
that supplied its value. The format can precede or follow the variable list.

---

## VariableTrace

Everything the tracer learned about one variable.

| Field | Type | Description |
|---|---|---|
| `variable` | `str` | The variable name |
| `ranges` | `list[LineRange]` | Lifecycle line ranges in source order |
| `parents` | `list[str]` | Direct dependency variables in first-reference order |
| `ancestors` | `list[str]` | Recursively resolved ancestors |

---

## UnresolvedBlock

A region of recognized-but-unattributed code, reported explicitly rather than
silently dropped.

| Field | Type | Description |
|---|---|---|
| `range` | `LineRange` | Physical line range of the unresolved region |
| `reason` | `UnresolvedReason` | Why the code could not be attributed |
| `context` | `dict[str, str]` | Additional parser facts (e.g. include target path) |
| `statement` | `str \| None` | Raw text of the statement, when available |

A literal `local name words` defines a macro and receives
`no_variable_attribution`. Names in the list remain possible variable mentions for a later macro or loop.
The same no-variable reason applies to `numlabel`, which ships with Stata
and operates on value-label names. For known community commands whose
arguments are unmodeled, such as `labmask` and `renvars`, the block records
`unsupported_effect` and `context.origin = "user_written"`.

### Unresolved Reasons

| Reason | Description |
|---|---|
| `macro_or_loop` | Variable name is constructed from a macro or loop index |
| `unknown_command` | The registry does not recognise the command (e.g. user-written ado) |
| `unsupported_effect` | The command's `variable_effect` is not modelled (e.g. `restructure`) |
| `unsupported_syntax` | The command is known but the specific syntax variant is not handled |
| `unresolved_include` | An `include` directive's target path could not be resolved |
| `no_variable_attribution` | The statement is syntactically valid but cannot be tied to a variable |
| `unterminated_structure` | A brace structure or block comment is not closed before end of file |

---

## SourceProvenance

Provenance metadata for one traversed source file.

| Field | Type | Description |
|---|---|---|
| `path` | `str` | Normalized filesystem path |
| `line_count` | `int` | Number of physical lines |
| `used_delimit` | `bool` | True when the source uses `#delimit ;` anywhere |
| `traversal_index` | `int` | Ordered index of first physical-source registration (0 = first registered source) |
| `encoding` | `str \| None` | Encoding used to read this file. Older saved results can omit it. |

## Project Metadata

`VariableIdentity` groups occurrence-qualified definition contexts for one
variable. Each `VariableContext` records its canonical source, first creation
line, lifecycle ranges, direct parents, and caller provenance when reached
through an include.

`ProjectDiagnostic` is separate from `UnresolvedBlock`. It may have no range
and never changes the terminal parser partition. Typical codes include
`missing_root`, `unresolved_manifest_file`, `empty_directory`,
`cross_file_unordered`, and `unbound_reference`.

All added `TraceResult` project fields are defaulted, so legacy JSON without
them remains valid. Legacy `trace()` results use `input_mode: null`, an empty
`project_files` list, no variable identities, no manifest path, and an empty
`project_diagnostics` list.

## VariableProvenanceChunk

The chunk is one human-auditable lineage slice for the requested target. It is
not a standalone executable Stata program: dataset loading, macros, control
flow, restructuring, and user-written commands may still be required.

Every tracing entry point populates the field, including empty and partial
results. The field remains optional in the Pydantic model solely so old persisted
JSON created before this feature continues to validate.

| Field | Type | Description |
|---|---|---|
| `variable` | `str` | Requested target variable |
| `lineage_variables` | `list[str]` | Target followed by resolved ancestors in deterministic order |
| `ordering` | `"execution" \| "per_source"` | Whether statements have an execution sequence or only source-local order |
| `statements` | `list[ProvenanceStatement]` | Selected lifecycle statements, one per physical execution occurrence |
| `text` | `str` | Deterministic marked Stata source block for display |
| `lineage_variables_without_ranges` | `list[str]` | Selected lineage variables without a resolved lifecycle statement |
| `target_unresolved_mentions` | `list[UnresolvedMention]` | Unresolved code naming the target directly or through a simple literal list loop |
| `row_events` | `list[RowEvent]` | Restrictions on the observations in the target dataset |
| `value_labels` | `list[ValueLabel]` | Label sets attached to the target and its inputs when labels are requested |
| `standalone_execution` | `"not_assessed"` | Explicitly records that executable completeness is not assessed |
| `unresolved_blocks` | `list[UnresolvedBlock]` | All parser uncertainty records from the traversed result |
| `project_diagnostics` | `list[ProjectDiagnostic]` | All project uncertainty and input facts from the traversed result |

`ProvenanceStatement` contains a `range`, one or more `VariableEffect` records,
and an optional `occurrence_sequence`. Effects are limited to `created`,
`modified`, `dropped`, and `labelled`; dependency-only `referenced` records are
never emitted as statements. A physical statement with multiple selected effects
appears once with all effects preserved. `text` marks each group with a Stata
comment such as `* [file.do:38 | wages:created | occurrence:1]` and joins groups
with one blank line while preserving `LineRange.source_lines` exactly. On a line
with multiple commands this compatibility field can contain neighboring commands.
Use `statement_text` for the exact selected command. It includes a semicolon
delimiter when present.

Each current statement has an `inputs` list. An empty list means the step has
no recorded variable inputs. A null list means an older result did not keep
that information. Each input has a variable name and one role.

| Role | What the input supplies |
|---|---|
| `formula` | A value used by the statement |
| `condition` | A condition that selects observations |
| `group` | The group within which a calculation runs |
| `previous_value` | The value retained where a conditional or partial change does not apply |

The input's `definition` identifies the last confirmed value-changing statement
visible when the input was read. In ordered inputs, `definition_occurrence`
identifies which visit to the file supplied that value. The `status` is
`located` when the source is known, `external` when the value could come from
outside the supplied code, `unbound` when a known name has no active definition,
or `unordered` when a possible definition is in another unordered file. If several roots visit the
same statement with different active values, `candidate_definitions` lists the
source locations observed in those visits.

When a literal `save` is followed by a plain `use`, `merge ... using`, or
`append using` of the same filename, `candidate_definitions` can also point
to values present at the save. These links describe possible inputs. The
tracer does not inspect the data to decide which observations supplied them.
Paths are matched as written in execution order. Separate directory roots
have independent saved-file histories. Literal `keepusing()` lists restrict the imported columns. `keep()` restricts
which rows can supply values. If only matched rows contribute, a variable
already known in the master keeps its master definition. With unmatched using
rows, both files can still supply a possible definition. Macro paths, wildcard
selections, and unmodeled options do not supply saved-file links. Unobserved
code that could write a dataset clears the remembered saves in that execution order.
`dataset_boundary` locates the change of dataset when it limits a link.
Check `candidate_boundaries` as well. When several file operations could
supply an external column, this list includes the original load and the
additional operations. For a located definition it lists later operations
that could contribute rows from other files. If different directory roots
reach the same statement, it can list the different loads seen on those
visits. Older records default to an empty list. An empty list cannot rule
out sources in unsupported code.

For example, after `use first.dta` and `append using second.dta`, a later
`capture generate x = .` can depend on either file. A simple merge or append
with a macro in the filename may introduce a column even after a drop.
The tracer can point to that instruction without identifying the file.
The Markdown report lists these possible sources and saved definitions.
To distinguish the outcomes, check which columns were present immediately
before the attempted creation. A column containing only missing values
could already have been present.

Row and column selection have different effects. For example, after
`merge 1:1 id using second.dta, keep(master)`, a column unique to the
second file may still exist, with missing values in every retained row.
It can prevent a later `capture generate` from creating a replacement.
`column_only_boundaries` lists these possible sources of column names.
They supply no observed values from the excluded rows. The same applies
to columns unique to the first file with `keep(using)`. The merge keys
retain the surviving rows' values.

In an append's `keep()` or a merge's `keepusing()`, `_all` allows all
columns. A selection like `keep(score)` can admit `score_total` when
short names are allowed and the incoming file has no known exact `score`.
These checks do not resolve wildcards or dynamic column lists.

`unresolved_mentions` identifies earlier unresolved code that explicitly names
the input and may affect its value. An absence of such mentions does not rule
out code with dynamically constructed names.

For `trace()`, explicit file lists, and manifests, statements are selected from
the available call-site execution stream. Explicit file lists and manifests
replay repeated includes, so source statements can repeat with distinct
occurrence values. Legacy `trace()` preserves its existing repeat/cycle terminal
behavior and does not replay a source after its first traversal. Directory chunks
use `per_source` ordering, retain deterministic source-local line order, and
explicitly state that no global execution sequence is known.

### Shortened variable names

In a calculation, an exact name wins. After an explicit clear, a unique
shortening of a known column can be resolved when the tracer can still
account for all column names. The full name appears in the calculation
and `spelled_as` preserves the shorter text on an input or changed
variable. Physical attributions retain the original spelling. For example,
in `replace total_s = 1 if total_s == 0`, both uses can refer to
`total_score`. A new name on the left of a creation stays literal.

An opened file may already contain an exact `total_s`. In that case the
input keeps its spelling, `abbreviation_candidates` lists possible longer
names, and `candidate_definitions` can point to earlier calculations.
A possible change through a short name appears among the longer name's
unresolved mentions. Repeated changes through the same spelling remain
possible until the name is established. A rename removes the earlier
spelling from consideration. Captured multi-column renames and drops can fail as a whole, so the
tracer reports those instructions as unresolved.
The tracer never opens data to decide the question.
With multiple known matches, check the `ambiguous_abbreviation` diagnostic.

The dictionary's `session_setting` role lets the tracer follow literal
`set varabbrev off` and `set varabbrev on` instructions across files.
Without this role, shortening can produce warnings but cannot establish
a link. The check covers calculation inputs and modification targets.
It does not expand arbitrary variable lists, rename patterns or macros.

### Conditional creation and uncertain mentions

A creation under `capture` has `effect.conditional = True`. For example, after
`use "in.dta"`, `cap gen y = .` may leave an existing `y` untouched. Look for
a `previous_value` input. Its `dataset_boundary` points to the load when the
column could have come from the file. A known earlier definition or a saved
candidate is retained when available. When the name already has an active
definition, later uses still point to it. The conditional attempt remains
visible when tracing the name itself. No data are opened to test existence.

A single `capture rename old new` is also conditional. Its effect retains
`renamed_from`. An existing `new` prevents the move. If the incoming columns
are unknown, check both the source `old` and the possible previous value of
`new`. The original column may still exist after a failed rename.

Each unresolved mention can carry a `kind`. A name may occur in the variable
list (`varlist`), a `condition`, a `weight`, or an `option`. In `order(id y)`,
the mention of `y` has `option_name="order"`. The same name may have several
positions. These positions describe the text. They do not establish the
effect of a user-written command.

A column selection such as `keep id v1* y` references the literal names and
retains known columns matching the patterns. A list containing only patterns
still has a `no_variable_attribution` record to account for its source line.
The tracer never enumerates the columns of an external dataset. Under
`capture`, a missing name can cancel a selection. The tracer reports
`conditional_column_selection` and preserves the possible earlier values.

A simple loop can have a `loop` mention with `body_range`, `possible_effect`,
and `condition_inputs`. For example, given the following code, the mention
for `y` covers lines 2–4, points to line 3 and lists `age` as a condition.

```stata
local checks y z
foreach v in `checks' {
    replace `v' = . if age < 5
}
```

The list must be plain names in an immediately preceding group of local
declarations. The loop must have a single assignment to the iterator or a
variable check. A check is marked `read_only`. A possible modification stays
in `macro_or_loop` and is excluded from confirmed changes. Computed lists,
nested loops, and constructed names remain unresolved.

### Row filters and value labels

`row_events` records each restriction's `range`, `kind`, `condition_inputs`,
and file occurrence. It covers `keep` and `drop` with `if` or `in`, plus
supported merges with a literal `keep()` option. A file path can be unknown
while the filter is still visible. Filters are collected at
target creation, modification and save, or from the final unsaved dataset.
Restoring a preserved dataset also restores its filter history. The filter
variables do not become calculation inputs simply because they select rows.

With `include_labels=True`, each entry in `value_labels` gives the `variable`,
label set `name`, assignment `range`, and `definitions`. Each definition
has its own source range, editing mode and literal `pairs`. Codes are strings
so that values such as `.a` survive. Read definitions in order. A replacement
starts a new set, while `add` and `modify` retain the earlier evidence.
Inputs carry the definitions visible at their use. Renames keep an attached
set, and a known save and reload restore the saved definitions. Dropping a
definition can leave its name attached with no known pairs. Literal text may
be a single word or a quoted string. A definition with no
attachment still appears in the file inventory. Label names never become
calculation inputs. The tracer does not evaluate macros in label text or
read label definitions from data files.

Older saved results load with empty filter and label lists. A missing mention
kind means its position was not recorded.

### Selection semantics

The chunk is a projection over existing parser records; it does not parse Stata
again and does not add command vocabulary.

- `lineage_variables` is `[target, *resolved_ancestors]`, preserving the same
  deterministic ancestor order as `TraceResult.ancestors`.
- Only lifecycle effects are selected. A dependency-only `referenced`
  attribution can establish ancestry but does not become a source statement by
  itself.
- The target's lifecycle statements are included, followed by lifecycle
  statements for the input definitions reachable at each use. A later replacement
  or drop of an input does not explain its earlier value.
- In ordered project modes, occurrence-qualified definition edges prevent an
  older, superseded same-name definition from leaking into the chunk.
- `--no-follow-parents` / `follow_parents=False` makes `lineage_variables`
  contain only the target and excludes ancestor lifecycle statements.
- Label statements are selected only with `--labels` /
  `include_labels=True`. They remain present in the complete
  physical inventory whenever their lines are attributed.
- One physical statement occurrence appears once, even if it has several
  selected effects. All selected effects are retained in `effects` and in the
  marker comment.

### Ordering and execution occurrences

`ordering` describes what the chunk can honestly claim:

| Value | Inputs | Guarantee |
|---|---|---|
| `execution` | `trace()`, explicit file lists, manifests | Statements follow the available call-site execution stream |
| `per_source` | Directory discovery | Statements are deterministic within each physical source; no cross-file execution sequence is claimed |

An ordered `ProvenanceStatement.occurrence_sequence` identifies the source
execution occurrence. All statements from the first root occurrence commonly
have `occurrence_sequence: 1`; an included child receives another sequence. In
explicit file-list and manifest modes, a child that executes again repeats with a
different sequence. `occurrence_sequence` is `null` in `per_source` chunks
because directory order is not execution order.

The number is an occurrence identifier, not a statement counter. Use
`range.source`, `range.start_line`, and `range.end_line` to locate the physical
statement.

### Marked source text

`text` is a convenience rendering of `statements`. Each statement group has:

1. A generated, valid Stata comment with source range, selected effects, and the
   occurrence identifier when known.
2. The exact decoded physical lines from `LineRange.source_lines`.
3. One blank line before the next group.

For example:

```stata
* [data/clean.do:38 | wages:created | occurrence:1]
gen wages = 1200

* [data/clean.do:42 | income:created | occurrence:1]
gen income = wages + transfers
```

Consumers that need paths, effects, or ranges should read `statements` rather
than parse marker comments. The comments are display metadata, not a secondary
machine-readable protocol.

### Missing ranges and uncertainty

`lineage_variables_without_ranges` prevents a partial lineage from looking
complete. It can contain:

- A target that has no resolved lifecycle statement.
- An external or unbound ancestor referenced by a selected definition.
- A name whose lifecycle is inside unresolved macro or control-flow code.

An empty `statements` list and empty `text` do not prove that the variable is
absent. Always evaluate these fields together:

- `lineage_variables_without_ranges`
- `unresolved_blocks`
- `project_diagnostics`

The chunk copies all top-level unresolved blocks and project diagnostics without
filtering. This intentionally provides conservative potential replication
context: a downstream user can see uncertainty even when it is not tied to one
selected lineage statement.

### Standalone execution limitation

`standalone_execution` is always `"not_assessed"`. do2screen-py reports source
structure; it does not execute Stata or prove that a slice has all runtime
prerequisites. Common omitted prerequisites include:

- Dataset loading and data state established before the selected lines.
- Local/global macros and loop values.
- Control-flow conditions.
- Dataset restructuring effects.
- User-written ado commands.
- External files whose paths cannot be resolved.

Treat `text` as an auditable code excerpt, not as a generated standalone do file.

### Markdown document layout

`--format markdown` and `render_markdown()` produce these sections:

1. The target name and the available ordering information.
2. A summary of file-wide uncertainty, including any unresolved statements that explicitly name the target.
3. A derivation step for each selected statement, with its effects, exact Stata code, file, line, and input roles. Each input points to its last confirmed definition when known.
4. Value labels and row filters when present.
5. File-wide context with the full unresolved blocks and project diagnostics.

Reports from older records identify missing input information. If the record
has no saved excerpt, the report can show matching source history by file.
It cannot recover the original selection or execution order.

### Edge-case behavior

| Case | Result |
|---|---|
| Target not found | Target appears in `lineage_variables_without_ranges`; code section is explicitly empty |
| Macro-built variable | No guessed range; unresolved block is shown under replication context |
| Unresolved include | Resolved code remains visible; include failure and source lines remain explicit |
| Label event | Excluded by default; included as `labelled` only when label tracking is enabled |
| Same physical statement has several effects | One statement with all selected effects |
| Multiline or `#delimit ;` statement | Original physical `source_lines` and inclusive range are preserved |
| Repeated include in files/manifest mode | Statement repeats with a distinct occurrence identifier |
| Repeated include in legacy `trace()` | Existing non-replay behavior is preserved; repeat terminal remains reported |
| Include cycle | Traversal terminates; terminal cycle/repeat uncertainty remains reported |
| Directory input | `per_source` ordering, no occurrence identifiers, explicit no-global-order warning |
| Superseded same-name ancestor | Ordered selection follows the reachable occurrence-qualified definition only |
| Old persisted JSON without `provenance_chunk` | Still validates; rendering derives a best-effort display from legacy fields |

For ordered project inputs, definitions are occurrence-qualified and references
bind to the latest active preceding definition. A drop deactivates that
definition; a later creation starts a new context. Include bodies are replayed
at each call site, so repeated includes produce repeated lifecycle occurrences
without duplicating the physical source inventory. Directory ordering is never
used as execution order. In ordered modes, `source` is the first requested root;
in directory mode, it is the first canonical discovery input even when that
input cannot be read. This provenance field does not establish semantic order.

---

## Coverage

Coverage is the fraction of executable physical lines covered by at least one
attributed range, across all traversed sources.

```
coverage = covered_executable_lines / executable_lines
```

Key details:

- Coverage is keyed by `(source, line)` pairs, not bare line numbers. This
  prevents a fully-attributed child file from masking unattributed lines in the
  root.
- When a source has no executable lines at all (e.g. a file with only comments),
  coverage is the sentinel value `1.0`.

---

## Representative JSON Example

The following legacy result shows the contract and representative audit records;
additional `attributed_ranges` records, including dependency references, may be
present in a real result. `source_lines` is included on every displayed
`LineRange`.

```json
{
  "variable": "income",
  "ranges": [
    {
      "source": "data/clean.do",
      "start_line": 42,
      "end_line": 42,
      "comment_start_line": 40,
      "comment_end_line": 41,
      "source_lines": ["gen income = wages + transfers"]
    }
  ],
  "ancestors": ["wages", "transfers"],
  "attributed_ranges": [
    {
      "range": {
        "source": "data/clean.do",
        "start_line": 38,
        "end_line": 38,
        "comment_start_line": null,
        "comment_end_line": null,
        "source_lines": ["gen wages = 1200"]
      },
      "variable": "wages",
      "kind": "created"
    },
    {
      "range": {
        "source": "data/clean.do",
        "start_line": 39,
        "end_line": 39,
        "comment_start_line": null,
        "comment_end_line": null,
        "source_lines": ["gen transfers = 300"]
      },
      "variable": "transfers",
      "kind": "created"
    },
    {
      "range": {
        "source": "data/clean.do",
        "start_line": 42,
        "end_line": 42,
        "comment_start_line": null,
        "comment_end_line": null,
        "source_lines": ["gen income = wages + transfers"]
      },
      "variable": "income",
      "kind": "created"
    },
    {
      "range": {
        "source": "data/clean.do",
        "start_line": 45,
        "end_line": 45,
        "comment_start_line": null,
        "comment_end_line": null,
        "source_lines": ["replace income = income * 1.05"]
      },
      "variable": "income",
      "kind": "modified"
    }
  ],
  "unresolved_blocks": [],
  "coverage": 1.0,
  "sources": [
    {
      "path": "data/clean.do",
      "line_count": 60,
      "used_delimit": false,
      "traversal_index": 0
    }
  ],
  "source": {
    "path": "data/clean.do",
    "line_count": 60,
    "used_delimit": false,
    "traversal_index": 0
  },
  "input_mode": null,
  "project_files": [],
  "variable_identities": [],
  "manifest_path": null,
  "project_diagnostics": [],
  "provenance_chunk": {
    "variable": "income",
    "lineage_variables": ["income", "wages", "transfers"],
    "ordering": "execution",
    "statements": [
      {
        "range": {
          "source": "data/clean.do",
          "start_line": 38,
          "end_line": 38,
          "comment_start_line": null,
          "comment_end_line": null,
          "source_lines": ["gen wages = 1200"]
        },
        "effects": [{"variable": "wages", "kind": "created"}],
        "occurrence_sequence": 1
      },
      {
        "range": {
          "source": "data/clean.do",
          "start_line": 39,
          "end_line": 39,
          "comment_start_line": null,
          "comment_end_line": null,
          "source_lines": ["gen transfers = 300"]
        },
        "effects": [{"variable": "transfers", "kind": "created"}],
        "occurrence_sequence": 1
      },
      {
        "range": {
          "source": "data/clean.do",
          "start_line": 42,
          "end_line": 42,
          "comment_start_line": null,
          "comment_end_line": null,
          "source_lines": ["gen income = wages + transfers"]
        },
        "effects": [{"variable": "income", "kind": "created"}],
        "occurrence_sequence": 1
      },
      {
        "range": {
          "source": "data/clean.do",
          "start_line": 45,
          "end_line": 45,
          "comment_start_line": null,
          "comment_end_line": null,
          "source_lines": ["replace income = income * 1.05"]
        },
        "effects": [{"variable": "income", "kind": "modified"}],
        "occurrence_sequence": 1
      }
    ],
    "text": "* [data/clean.do:38 | wages:created | occurrence:1]\ngen wages = 1200\n\n* [data/clean.do:39 | transfers:created | occurrence:1]\ngen transfers = 300\n\n* [data/clean.do:42 | income:created | occurrence:1]\ngen income = wages + transfers\n\n* [data/clean.do:45 | income:modified | occurrence:1]\nreplace income = income * 1.05",
    "lineage_variables_without_ranges": [],
    "standalone_execution": "not_assessed",
    "unresolved_blocks": [],
    "project_diagnostics": []
  }
}
```

## Representative Markdown Example

For a current result from `tests/fixtures/sample.do`, the step creating `income`
appears as follows.

````markdown
### `income` created

Source `tests/fixtures/sample.do:4 (column 1)` (occurrence 1)

```stata
gen income = wages + transfers
```

- Formula input `wages` — last confirmed at `tests/fixtures/sample.do:2 (column 1)` (occurrence 1).
- Formula input `transfers` — last confirmed at `tests/fixtures/sample.do:3 (column 1)` (occurrence 1).
````

---

## CLI Exit Codes

| Code | Meaning |
|---|---|
| `0` | Complete or partial result; one JSON or Markdown document is written to stdout |
| `1` | Unreadable legacy input, registry incompatibility, or project with no readable roots; message on stderr and no success document |
| `2` | Invalid invocation or manifest schema; usage message on stderr |

Project input diagnostics are serialized in `project_diagnostics` on successful
JSON partial results and rendered under file-wide context in
Markdown. They are not emitted as stderr errors. Parser terminal uncertainty
remains in `unresolved_blocks` and is likewise rendered in Markdown.

An unresolved mention can also carry an optional `reference_role`. This
describes the role of the name in the source. The unresolved instruction
and the original mention remain available.

- `checked_list` records a literal local list followed by a word count, an
  indexed variable check and a column selection. The check covers direct
  uses in the same source file. It cannot establish which names exist at
  runtime, how a caller uses a local, or whether a check succeeded.
- `merge_key` identifies a literal key before a single dynamic filename in
  an older merge. The file and the source of any incoming rows remain
  unknown. This role does not mean that a merge preserves every value.

A name between statistic specifiers such as `(mean)x (mean)y` can be
reported as a possible modification. A grouping name in `by(id)` remains
a separate option argument. Neither constitutes a confirmed calculation.
