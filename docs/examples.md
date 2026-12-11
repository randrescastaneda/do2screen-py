# Examples

Examples use test fixtures from the repository checkout. The fixtures are not
included in the installed distribution, so run these commands from a checkout
or replace the paths with your own Stata files. The Stata code is synthetic and
intentionally unpolished: it exercises parser behavior without containing any
confidential data.

---

## 1. Basic Variable Trace

Trace `income` through `sample.do`, which builds income from wage and transfer
components and then renames it.

**Stata code** (`tests/fixtures/sample.do`):

```stata
* Sample: build total income from wage and transfer components.
gen wages = 1200
gen transfers = 300
gen income = wages + transfers
rename income total_income
replace total_income = total_income * 1.05
label variable total_income "Total household income"
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/sample.do income
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/sample.do", "income")
    print(result.model_dump_json(indent=2))
    ```

**Result:**

- `ranges`: line 4 (where `income` is created by `gen income = wages + transfers`)
- `ancestors`: `["wages", "transfers"]` -- the two variables `income` depends on
- `coverage`: 1.0 -- every executable line is attributed to some variable
- The rename on line 5 appears in the audit inventory as an `income` reference and
  a `total_income` creation. Trace `total_income` to follow the renamed variable.
- `provenance_chunk` contains the selected target and ancestor lifecycle as one
  marked, contiguous source block. It is an audit slice, not a standalone
  executable Stata program.

### Request the human-readable provenance document

JSON is the CLI default. Add `--format markdown` to request the human-readable
document:

```sh
do2screen tests/fixtures/sample.do income --format markdown
```

The report shows three steps. The final step displays `gen income = wages + transfers` at line 4. It links `wages` to line 2 and `transfers` to line 3. The two links explain where each component came from. When the package cannot locate a definition in the supplied files, the report says so beside that input.

To save the document for a report, review, or downstream prompt:

```sh
do2screen tests/fixtures/sample.do income --format markdown \
  > income-provenance.md
```

!!! important
    This output is an audit slice, not a promise that the extracted lines can be
    run as a standalone do file. Dataset loading, macro definitions, control
    flow, restructuring, and user-written commands may still be required. The
    document says `Standalone Stata execution is not assessed` for this reason.

### Use the structured chunk from Python

Use `provenance_chunk` when another application needs stable fields rather than
rendered Markdown:

```python
from do2screen import trace

result = trace("tests/fixtures/sample.do", "income")
chunk = result.provenance_chunk
assert chunk is not None

print(chunk.lineage_variables)
# ['income', 'wages', 'transfers']

for statement in chunk.statements:
    effects = [(effect.variable, effect.kind) for effect in statement.effects]
    print(statement.range.source, statement.range.start_line, effects)

print(chunk.text)  # marked Stata source only, without the Markdown narrative
```

To produce exactly the CLI Markdown document in Python:

```python
from do2screen import trace
from do2screen.provenance import render_markdown

result = trace("tests/fixtures/sample.do", "income")
document = render_markdown(result)
```

`render_markdown()` is deterministic and performs no file, network, Stata, or
language-model calls. The structured `statements` are the rendering source of
truth.

---

## 2. Rename Chain Tracking

Trace `new_name` through `rename.do`, which creates `old_name`, modifies it,
renames it to `new_name`, then uses it.

**Stata code** (`tests/fixtures/rename.do`):

```stata
* Rename target and source bookkeeping.
gen old_name = 5
replace old_name = old_name + 1
rename old_name new_name
gen out = new_name * 2
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/rename.do new_name
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/rename.do", "new_name")
    print(result.ancestors)
    ```

**Result:**

- `ranges`: line 4 (the rename creates `new_name`)
- `ancestors`: `["old_name"]` -- the rename carries the old variable into the new
  name. The earlier `old_name` lifecycle lines remain under `old_name` in the
  audit inventory.

The rename is tracked through a generic dependency edge: `old_name` is the source
of the `new_name` definition, without rewriting earlier physical ranges.

For `rename (a b) (c d)`, the trace for `c` follows `a`, and the trace for
`d` follows `b`. The two pairs share one statement. Both read the old
names before either new name takes effect. Wildcards, ranges, and rename
options remain unresolved.

---

## 3. Include Graph Traversal

Trace `income` through `include_root.do`, which includes `inc/lib.do` and then
uses a variable defined there.

**Stata code** (`tests/fixtures/include_root.do`):

```stata
* Include chain: the child file supplies bonus, the root consumes it.
include "inc/lib.do"
gen income = bonus + 1
```

**Child file** (`tests/fixtures/inc/lib.do`):

```stata
* Child file included by include_root.do.
gen bonus = 100
replace bonus = bonus * 2
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/include_root.do income
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/include_root.do", "income")
    print(result.sources)
    ```

**Result:**

- `ranges`: line 3 of the root file (where `income` is created)
- `ancestors`: `["bonus"]` -- defined in the included file
- `sources`: two `SourceProvenance` entries, one per file, in traversal order
- `attributed_ranges` includes ranges from both files

The parser resolves the include path relative to the root file and attributes
code in `inc/lib.do` to its own source, not the root.

---

## 4. Handling Unresolved Blocks (Macros)

Trace `educat4` through `unres_macro.do`, which builds variable names from a
macro inside a `foreach` loop.

**Stata code** (`tests/fixtures/unres_macro.do`):

```stata
* Macro-built variable in an enclosing loop: the whole block is unresolved.
foreach x in 4 5 7 {
    gen educat`x' = 1
    replace educat`x' = educat`x' * 2
}
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/unres_macro.do educat4
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/unres_macro.do", "educat4")
    print(result.ranges)         # no confirmed statement for this name
    print(result.unresolved_blocks)
    ```

**Result:**

- `ranges`: `[]` -- the literal string `educat4` never appears; the macro
  `` `x' `` constructs it at runtime
- `unresolved_blocks`: one block with reason `macro_or_loop`, covering the
  entire `foreach` block
- `coverage`: 0.0 -- the executable lines are in an unresolved block and
  cannot be attributed

This is the correct behaviour: the parser reports what it could not resolve
rather than guessing or silently dropping the code.

The Markdown format keeps this uncertainty visibly separate from resolved code:

```sh
do2screen tests/fixtures/unres_macro.do educat4 --format markdown
```

Because no literal `educat4` lifecycle statement can be resolved, the document
states `No confirmed statement was found for this variable.` Under
`## File-wide context`, it then records the `macro_or_loop` reason,
source range, parser context, original statement, and source lines. An empty code
section therefore means "no resolved statement," not "the variable is proven
absent."

---

## 5. Prefix Commands

Trace `rank` through `prefixes.do`, which uses `bysort` as a command prefix.

**Stata code** (`tests/fixtures/prefixes.do`):

```stata
* Prefix commands wrap a creating command.
gen region = 1
bysort region: gen rank = 1
sort region
replace rank = rank + 1
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/prefixes.do rank
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/prefixes.do", "rank")
    print(result.ranges)
    ```

**Result:**

- `ranges`: line 3 (`gen rank = 1` with `bysort` prefix), line 5 (`replace rank`)
- The `bysort region:` prefix is stripped before classifying the inner statement
  as a `gen` (creates). The `sort` on line 4 does not affect a variable, so its
  `restructures` effect is reported as an `unsupported_effect` unresolved block
  rather than as a variable attribution.

---

## 6. Delimiter Switching

Trace `d1` through `delimit.do`, which switches between `#delimit cr` and
`#delimit ;` multiple times.

**Stata code** (`tests/fixtures/delimit.do`):

```stata
* Delimiter mode switching, including multiple switches.
gen d1 = 1
#delimit ;
gen d2 = 2;
replace d2 = d2 + 1;
#delimit cr
gen d3 = 3
#delimit ;
replace d3 = 4;
#delimit clear
gen d4 = d3 + 1
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/delimit.do d1
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/delimit.do", "d1")
    print(result.ranges)
    ```

**Result:**

- `ranges`: line 2 (`gen d1 = 1`)
- The `#delimit ;` blocks are parsed correctly: statements inside the block are
  terminated by `;` until `#delimit cr` or `#delimit clear` resets the mode
- The file enters semicolon mode twice and returns to carriage-return mode twice;
  the parser handles all transitions.

---

## 7. No-Follow-Parents Mode

Disable ancestor resolution to see only the traced variable's own ranges.

**Stata code** (`tests/fixtures/lineage.do`):

```stata
* Recursive lineage: primary <- adult <- person
gen person = 1
gen adult = person
gen primary = adult
replace primary = primary * 2
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/lineage.do primary --no-follow-parents
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/lineage.do", "primary", follow_parents=False)
    print(result.ancestors)  # []
    ```

**Result:**

- `ancestors`: `[]` -- ancestor resolution is disabled
- `ranges`: lines 4 and 5 (the `gen` and `replace` for `primary`)
- `attributed_ranges`: still contains the full audit inventory for all variables
  in the file

Use `--no-follow-parents` when you want the line ranges without the dependency
graph, for example when the downstream consumer only needs the source lines.

---

## 8. Label Tracking

Use `--labels` to include variable labels and value-label assignments.
Stata abbreviations such as `la var`, `lab val`, and `lab def` have the same
meaning as the full forms. A label definition names a label, so its line is
recorded under `no_variable_attribution` and creates no variable mention.

**Stata code** (`tests/fixtures/labels.do`):

```stata
* Label events: label variable (value labels attach a label name, not a
* data variable, so label value is excluded from this fixture).
gen income = 1
label variable income "Monthly income"
gen other = income * 2
```

=== "CLI"

    ```sh
    do2screen tests/fixtures/labels.do income --labels --format markdown
    ```

=== "Python"

    ```python
    from do2screen import trace

    result = trace("tests/fixtures/labels.do", "income", include_labels=True)
    print(result.ranges)
    ```

**Result:**

- `ranges`: line 3 (`gen income = 1`), line 4 (`label variable income`)
- Without `--labels`, the label event on line 4 is excluded from the traced
  ranges (but still present in `attributed_ranges` as a `labelled` kind)
- With `--labels`, the resolved lineage block includes a marker such as
  `income:labelled` followed by the exact `label variable` source line.

!!! note
    By default, label events are excluded from lifecycle ranges to match the
    behaviour of do2screen (Stata). Use `--labels` / `include_labels=True` when
    you need them.

---

## 9. Project Inputs

Project tracing accepts an explicitly ordered file list, a manifest V1 file, or
a directory corpus:

=== "Files"

    ```sh
    do2screen --variable income --files 01-clean.do 02-build.do \
      --format markdown
    ```

    ```python
    from do2screen import trace_files

    result = trace_files(["01-clean.do", "02-build.do"], "income")
    ```

=== "Manifest"

    ```json
    {"version": 1, "files": ["01-clean.do", "02-build.do"]}
    ```

    ```sh
    do2screen --variable income --manifest project.json --format markdown
    ```

    ```python
    from do2screen import trace_manifest

    result = trace_manifest("project.json", "income")
    ```

=== "Directory"

    ```sh
    do2screen --variable income --dir scripts --recursive --format markdown
    ```

    ```python
    from do2screen import trace_directory

    result = trace_directory("scripts", "income", recursive=True)
    ```

Explicit files and manifest entries define execution order. Directory discovery
is deterministic but unordered, so ambiguous cross-file ancestry is omitted and
reported as a `cross_file_unordered` item in `result.project_diagnostics`.
Missing inputs may also appear there on a successful partial result. A project
with no readable roots exits with code `1` and writes no success JSON.

For explicit files and manifests, `result.provenance_chunk.ordering` is
`"execution"`; repeated includes are represented by repeated statements with
distinct `occurrence_sequence` values. Directory results use `"per_source"` and
the Markdown output explicitly warns that no global execution sequence is known.
Lineage variables that have no resolved lifecycle range appear in
`lineage_variables_without_ranges` rather than being presented as complete.

### Repeated includes and occurrence markers

For ordered file lists and manifests, include bodies are replayed at each call
site. If the same child file runs twice, its selected statements appear twice in
the chunk with distinct markers such as `occurrence:2` and `occurrence:3`. This
represents execution occurrences without duplicating the physical source in
`sources` or `project_files`.

### Directory mode does not invent execution order

Directory discovery is lexical and deterministic, but it is not a declared
Stata execution sequence. Its Markdown document therefore says:

```text
Statements are grouped by file. Global execution order is unknown.
```

Statements remain ordered by source and physical line. Cross-file references
that require an unknown global order are omitted from resolved ancestors and
reported in `project_diagnostics`, which the Markdown renderer includes under
`## File-wide context`.

### Target or ancestor without a resolved lifecycle range

If a selected lineage variable is external, constructed dynamically, or
otherwise has no resolved lifecycle statement, its name appears in
`lineage_variables_without_ranges`. If the target itself has no selected
statement, the code section explicitly says:

```text
No confirmed statement was found for this variable.
```

Always inspect `unresolved_blocks` and `project_diagnostics` before interpreting
that result as evidence that the variable is absent.

Project tracing requires `stata-registry>=0.6.0` for command roles and source-file support. Until it is published on PyPI, install it separately from the
`stata-command-registry` source repository. The package does not execute Stata
or make network calls while tracing.
