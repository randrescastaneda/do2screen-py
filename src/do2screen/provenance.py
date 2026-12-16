"""Projection and display helpers for variable provenance chunks.

This module consumes parser attributions and replay events. It deliberately
does not classify Stata commands or infer execution semantics.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import cast

from do2screen.models import (
    LifecycleKind,
    LineRange,
    ProjectDiagnostic,
    ProvenanceOrdering,
    ProvenanceStatement,
    RangeAttribution,
    RowEvent,
    StatementInput,
    TraceResult,
    UnresolvedBlock,
    UnresolvedMention,
    ValueLabel,
    VariableEffect,
    VariableProvenanceChunk,
)

_LIFECYCLE_KINDS = frozenset({"created", "modified", "dropped", "labelled"})


@dataclass(frozen=True)
class ProvenanceEvent:
    """One parser statement occurrence offered to the provenance projection."""

    range: LineRange
    attributions: tuple[RangeAttribution, ...]
    occurrence_sequence: int | None = None
    inputs: tuple[StatementInput, ...] | None = None
    statement_text: str | None = None
    conditional_creation: bool = False
    renamed_from: dict[str, str] = field(default_factory=dict)


def build_provenance_chunk(
    variable: str,
    lineage_variables: list[str],
    events: Iterable[ProvenanceEvent],
    *,
    ordering: ProvenanceOrdering,
    include_labels: bool,
    unresolved_blocks: Iterable[UnresolvedBlock],
    project_diagnostics: Iterable[ProjectDiagnostic],
    target_mentions: Iterable[UnresolvedMention] = (),
    row_events: Iterable[RowEvent] = (),
    value_labels: Iterable[ValueLabel] = (),
) -> VariableProvenanceChunk:
    """Build one deterministic chunk from already-selected parser events.

    Each input event represents one physical statement occurrence. Effects are
    deduplicated within that event, while separate same-range events remain
    separate because delimiter-separated statements can share a line range.
    """
    lineage_set = set(lineage_variables)
    statements: list[ProvenanceStatement] = []
    variables_with_ranges: set[str] = set()

    for event in events:
        effects: list[VariableEffect] = []
        seen_effects: set[tuple[str, str]] = set()
        for attribution in event.attributions:
            kind = attribution.kind
            if kind not in _LIFECYCLE_KINDS:
                continue
            if kind == "labelled" and not include_labels:
                continue
            if attribution.variable not in lineage_set:
                continue
            key = (attribution.variable, kind)
            if key in seen_effects:
                continue
            seen_effects.add(key)
            effects.append(
                VariableEffect(
                    variable=attribution.variable,
                    kind=cast(LifecycleKind, kind),
                    conditional=event.conditional_creation and kind == "created",
                    renamed_from=event.renamed_from.get(attribution.variable),
                    spelled_as=attribution.spelled_as,
                )
            )
            variables_with_ranges.add(attribution.variable)
        if effects:
            statements.append(
                ProvenanceStatement(
                    range=event.range,
                    effects=effects,
                    occurrence_sequence=event.occurrence_sequence,
                    inputs=list(event.inputs) if event.inputs is not None else None,
                    statement_text=event.statement_text,
                )
            )

    return VariableProvenanceChunk(
        variable=variable,
        lineage_variables=list(lineage_variables),
        ordering=ordering,
        statements=statements,
        text=_render_text(statements),
        lineage_variables_without_ranges=[
            name for name in lineage_variables if name not in variables_with_ranges
        ],
        unresolved_blocks=list(unresolved_blocks),
        project_diagnostics=list(project_diagnostics),
        target_unresolved_mentions=list(target_mentions),
        row_events=list(row_events),
        value_labels=list(value_labels),
    )


def _render_text(statements: Iterable[ProvenanceStatement]) -> str:
    """Render statements as marked, contiguous Stata source text."""
    groups: list[str] = []
    for statement in statements:
        line_range = statement.range
        range_text = _range_text(line_range)
        effects_text = ", ".join(
            f"{effect.variable}:{effect.kind}" for effect in statement.effects
        )
        header = f"* [{line_range.source}:{range_text} | {effects_text}"
        if statement.occurrence_sequence is not None:
            header += f" | occurrence:{statement.occurrence_sequence}"
        header += "]"
        groups.append("\n".join([header, *line_range.source_lines]))
    return "\n\n".join(groups)


def _range_text(line_range: LineRange) -> str:
    if line_range.start_line == line_range.end_line:
        return str(line_range.start_line)
    return f"{line_range.start_line}-{line_range.end_line}"


def _statement_code(statement: ProvenanceStatement) -> str:
    if statement.statement_text is not None:
        return statement.statement_text
    return "\n".join(statement.range.source_lines)


def _location(line_range: LineRange) -> str:
    location = _range_text_with_source(line_range)
    if line_range.start_column is not None:
        location += f" (column {line_range.start_column})"
    return _inline(location)


def _inline(text: str) -> str:
    # Markdown code spans need a longer delimiter than any run inside the text.
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    fence = _fence_for([text])
    return f"{fence} {text} {fence}" if "`" in text else f"`{text}`"


def _input_description(evidence: StatementInput) -> str:
    name = _inline(evidence.variable)
    if evidence.spelled_as:
        name += f" (written as {_inline(evidence.spelled_as)})"
    role = {
        "formula": "Formula",
        "condition": "Condition",
        "group": "Group",
        "previous_value": "Previous value",
    }[evidence.role]
    if evidence.definition is not None:
        source = "last confirmed at " + _location(evidence.definition)
        if evidence.definition_occurrence is not None:
            source += f" (occurrence {evidence.definition_occurrence})"
    elif evidence.status == "unordered":
        source = "definition depends on unknown file order"
    elif evidence.status == "unbound":
        source = "no active definition at this step"
    elif evidence.candidate_definitions:
        source = "which earlier value reached this step is uncertain"
    else:
        source = "definition not found in the supplied files"
    if evidence.candidate_boundaries:
        places = ", ".join(_location(item) for item in evidence.candidate_boundaries)
        source += f". Files brought in at {places} could supply values for some rows"
    elif evidence.dataset_boundary is not None:
        source += f" after the dataset changed at {_location(evidence.dataset_boundary)}"
    if evidence.candidate_definitions:
        source += ". Possible earlier definitions appear at " + ", ".join(
            _location(item) for item in evidence.candidate_definitions
        )
    if evidence.column_only_boundaries:
        places = ", ".join(_location(item) for item in evidence.column_only_boundaries)
        source += (
            f". The row selection at {places} may leave {name} present with only "
            "missing values. An empty column can prevent a later creation"
        )
    warning = ""
    if evidence.abbreviation_candidates:
        options = ", ".join(map(_inline, evidence.abbreviation_candidates))
        warning = f" Possible longer names include {options}. Check the exact column names."
    if evidence.unresolved_mentions:
        uncertain = [m for m in evidence.unresolved_mentions if m.possible_effect != "read_only"]
        if uncertain:
            places = ", ".join(_mention_location(item) for item in uncertain)
            warning += f" Unresolved code also names {name} at {places} and may affect its value."
        reads = [m for m in evidence.unresolved_mentions if m.possible_effect == "read_only"]
        if reads:
            places = ", ".join(_mention_location(item) for item in reads)
            warning += f" Read-only mentions of {name} at {places}."
    return f"- {role} input {name} — {source}.{warning}"


def _mention_location(mention: UnresolvedMention) -> str:
    location = _location(mention.range)
    if mention.abbreviated_name:
        location += f" (possible shortened name {_inline(mention.abbreviated_name)})"
    if mention.occurrence_sequence is not None:
        location += f" (occurrence {mention.occurrence_sequence})"
    if mention.kind:
        detail = _inline(mention.option_name) + " option" if mention.option_name else mention.kind
        location += f" ({detail})"
    if mention.reference_role == "merge_key":
        location += " (used to match rows across files, source uncertain)"
    elif mention.reference_role == "checked_list":
        location += " (name checked in a list, read only)"
    elif mention.possible_effect == "modified" and not mention.body_range:
        location += " (value may change)"
    if mention.body_range:
        action = "read only" if mention.possible_effect == "read_only" else "possible modification"
        location += f" — {action} at {_location(mention.body_range)}"
        if mention.condition_inputs:
            location += " conditioned on " + ", ".join(map(_inline, mention.condition_inputs))
    return location


def render_markdown(result: TraceResult) -> str:
    """Display the selected statements and the evidence for their inputs."""
    chunk = result.provenance_chunk or _legacy_chunk(result)
    lines = [f"# Derivation of {_inline(chunk.variable)}", ""]
    if result.provenance_chunk is None:
        lines.append(
            "This older record contains file history. Its original statement selection "
            "and execution order cannot be recovered."
        )
    elif chunk.ordering == "execution":
        lines.append("Statements are shown in source execution order.")
    if chunk.ordering == "per_source":
        lines.append("Statements are grouped by file. Global execution order is unknown.")
    if result.settings is not None and not result.settings.follow_parents:
        lines.append("Following input definitions was switched off.")
    if chunk.unresolved_blocks or chunk.project_diagnostics:
        lines.append(
            f"File-wide context includes {len(chunk.unresolved_blocks)} unresolved blocks "
            f"and {len(chunk.project_diagnostics)} project diagnostics. "
            "Their effect on this variable can be uncertain."
        )
    if chunk.target_unresolved_mentions:
        places = ", ".join(_mention_location(item) for item in chunk.target_unresolved_mentions)
        phrase = "explicitly names"
        if any(item.abbreviated_name for item in chunk.target_unresolved_mentions):
            phrase = "may refer to"
        lines.extend(
            ["", f"Unresolved code {phrase} {_inline(chunk.variable)} at {places}."]
        )
    lines.extend(["", "## Derivation steps", ""])
    if not chunk.statements:
        lines.append("No confirmed statement was found for this variable.")
    for statement in chunk.statements:
        effects = ", ".join(
            f"{_inline(effect.variable)} {effect.kind}" for effect in statement.effects
        )
        for effect in statement.effects:
            if effect.spelled_as:
                effects += f" (written as {_inline(effect.spelled_as)})"
        lines.extend([f"### {effects}", "", f"Source {_location(statement.range)}"])
        if statement.occurrence_sequence is not None:
            lines[-1] += f" (occurrence {statement.occurrence_sequence})"
        for effect in statement.effects:
            if not effect.conditional:
                continue
            name = _inline(effect.variable)
            if effect.renamed_from:
                source = _inline(effect.renamed_from)
                lines.extend([
                    "",
                    f"Rename is conditional. If {name} already exists, it keeps its values. "
                    f"Otherwise a successful rename moves {source} to {name}.",
                ])
                continue
            lines.extend([
                "",
                f"Creation is conditional. If {name} already exists, it keeps its values. "
                f"If it is absent and the instruction succeeds, the expression creates {name}. "
                "The source text alone does not show whether the instruction succeeded.",
            ])
        code = _statement_code(statement)
        if code:
            fence = _fence_for([code])
            lines.extend(["", f"{fence}stata", code, fence])
        if statement.inputs:
            lines.append("")
            lines.extend(_input_description(evidence) for evidence in statement.inputs)
        elif statement.inputs is None:
            lines.extend(["", "This saved step has no input information."])
        lines.append("")
    if chunk.value_labels:
        lines.extend(["", "## Value labels", ""])
        for label in chunk.value_labels:
            lines.append(
                f"- {_inline(label.variable)} uses {_inline(label.name)} "
                f"at {_location(label.range)}"
            )
            for definition in label.definitions:
                detail = f"  - {definition.mode} at {_location(definition.range)}"
                for code, text in definition.pairs.items():
                    detail += f" · {_inline(code)} = {_inline(text)}"
                lines.append(detail)
    if chunk.row_events:
        lines.extend(["", "## Row filters", ""])
        for row in chunk.row_events:
            detail = f"- {_inline(row.kind)} at {_location(row.range)}"
            if row.condition_inputs:
                detail += " using " + ", ".join(map(_inline, row.condition_inputs))
            lines.append(detail)
    lines.extend(["", "## File-wide context", ""])
    context_records = _context_markdown(chunk)
    if context_records:
        lines.extend(context_records)
    else:
        lines.append("No unresolved blocks or project diagnostics were recorded.")
    lines.extend(["", "Standalone Stata execution has not been assessed."])
    return "\n".join(lines)


def _legacy_chunk(result: TraceResult) -> VariableProvenanceChunk:
    """Project legacy fields into a best-effort display-only chunk."""
    lineage = [result.variable, *result.ancestors]
    events = [
        ProvenanceEvent(
            range=attribution.range,
            attributions=(attribution,),
        )
        for attribution in result.attributed_ranges
        if attribution.variable in lineage and attribution.kind != "referenced"
    ]
    return build_provenance_chunk(
        result.variable,
        lineage,
        sorted(events, key=lambda event: (event.range.source, event.range.start_line)),
        ordering="per_source",
        include_labels=True,
        unresolved_blocks=result.unresolved_blocks,
        project_diagnostics=result.project_diagnostics,
    )


def _context_markdown(chunk: VariableProvenanceChunk) -> list[str]:
    lines: list[str] = []
    for index, block in enumerate(chunk.unresolved_blocks, start=1):
        lines.extend(
            _record_markdown(
                f"Unresolved block {index}",
                [
                    ("Reason", block.reason),
                    ("Source range", _range_text_with_source(block.range)),
                    ("Context", _json_text(block.context)),
                    ("Statement", block.statement or "(none)"),
                    ("Source lines", "\n".join(block.range.source_lines)),
                ],
            )
        )
    offset = len(chunk.unresolved_blocks)
    for index, diagnostic in enumerate(chunk.project_diagnostics, start=1):
        details = [
            ("Code", diagnostic.code),
            ("Message", diagnostic.message or "(none)"),
            ("Source", diagnostic.source or "(none)"),
            ("Variable", diagnostic.variable or "(none)"),
            ("Candidate sources", _json_text(diagnostic.candidate_sources)),
            ("Context", _json_text(diagnostic.context)),
        ]
        if diagnostic.range is not None:
            details.insert(2, ("Source range", _range_text_with_source(diagnostic.range)))
        lines.extend(_record_markdown(f"Project diagnostic {offset + index}", details))
    return lines


def _record_markdown(title: str, details: list[tuple[str, str]]) -> list[str]:
    lines = [f"### {title}", ""]
    for label, value in details:
        if "\n" not in value:
            lines.append(f"{label}: {_escape_text(value)}")
            continue
        fence = _fence_for([value])
        lines.extend([f"{label}:", f"{fence}text", value, fence])
    lines.append("")
    return lines


def _range_text_with_source(line_range: LineRange) -> str:
    return f"{line_range.source}:{_range_text(line_range)}"


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _fence_for(values: Iterable[str]) -> str:
    longest = 0
    for value in values:
        current = 0
        for character in value:
            if character == "`":
                current += 1
                longest = max(longest, current)
            else:
                current = 0
    return "`" * max(3, longest + 1)


def _escape_text(value: str) -> str:
    """Escape inline Markdown hazards without changing multiline source blocks."""
    return value.replace("\\", "\\\\").replace("`", "\\`").replace("\r", "\\r").replace(
        "\n", "\\n"
    )


__all__ = [
    "ProvenanceEvent",
    "build_provenance_chunk",
    "render_markdown",
]
