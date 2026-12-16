"""Project-wide tracing over ordered inputs and unordered directories.

Project mode is deliberately separate from the legacy parser graph. Each
canonical physical source is parsed at most once and its immutable events are
replayed at every root/include occurrence. The replay stream carries execution
order; the persisted attribution and unresolved records remain one physical
inventory per source for coverage and the no-dropped-lines invariant.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase

from do2screen.ingest import IngestionSpec
from do2screen.models import (
    LabelDefinition,
    LineRange,
    ProjectDiagnostic,
    RangeAttribution,
    RowEvent,
    SourceProvenance,
    StatementInput,
    TraceResult,
    TraceSettings,
    UnresolvedBlock,
    UnresolvedMention,
    ValueLabel,
    VariableContext,
    VariableIdentity,
    VariableProvenanceChunk,
)
from do2screen.parser import ParsedEvent, ParsedFile, ParsedGraph, Parser
from do2screen.provenance import ProvenanceEvent, build_provenance_chunk
from do2screen.registry import RegistryAdapter
from do2screen.trace import _empty_source

_MAX_INCLUDE_DEPTH = 64


@dataclass(frozen=True)
class SourceOccurrence:
    """One execution occurrence of a cached physical source."""

    source: str
    root_order: int
    sequence: int
    caller_source: str | None = None
    caller_range: LineRange | None = None
    caller_sequence: int | None = None


@dataclass(frozen=True)
class ExecutionEvent:
    """One cached parser event replayed in an occurrence."""

    occurrence: SourceOccurrence
    event: ParsedEvent
    event_index: int = 0


@dataclass
class ProjectGraph:
    """Physical records, source occurrences, and project diagnostics."""

    root_path: str
    mode: str
    ordered: bool
    requested_files: tuple[str, ...] = field(default_factory=tuple)
    manifest_path: str | None = None
    files: dict[str, ParsedFile] = field(default_factory=dict)
    occurrences: list[SourceOccurrence] = field(default_factory=list)
    execution_events: list[ExecutionEvent] = field(default_factory=list)
    attributions: list[RangeAttribution] = field(default_factory=list)
    unresolved: list[UnresolvedBlock] = field(default_factory=list)
    diagnostics: list[ProjectDiagnostic] = field(default_factory=list)
    sources: list[SourceProvenance] = field(default_factory=list)
    file_order: dict[str, int] = field(default_factory=dict)
    persisted_sources: set[str] = field(default_factory=set)
    include_terminal_keys: set[tuple[str, int, int, int]] = field(default_factory=set)
    readable_roots: int = 0
    registry_version: str = "unknown"
    _sequence: int = 0

    @property
    def project_files(self) -> list[str]:
        """Return accepted inputs followed by newly reached canonical sources."""
        result: list[str] = []
        seen: set[str] = set()
        for path in self.requested_files:
            if path not in seen:
                seen.add(path)
                result.append(path)
        for path in self.file_order:
            if path not in seen:
                seen.add(path)
                result.append(path)
        return result


@dataclass
class DefinitionNode:
    """Occurrence-qualified definition context for one variable."""

    node_id: int
    variable: str
    source: str
    occurrence_sequence: int
    root_order: int
    first_creation_line: int | None = None
    lifecycle_ranges: list[LineRange] = field(default_factory=list)
    parent_names: list[str] = field(default_factory=list)
    parent_nodes: list[int | None] = field(default_factory=list)

    def add_parent(self, name: str, node_id: int | None) -> None:
        """Add a direct parent once, preserving first-reference order."""
        for existing_name, existing_id in zip(
            self.parent_names,
            self.parent_nodes,
        ):
            if existing_name == name and existing_id == node_id:
                return
        self.parent_names.append(name)
        self.parent_nodes.append(node_id)


@dataclass(frozen=True)
class ValueBinding:
    """A variable context and its last value-changing statement at this point."""

    context: DefinitionNode
    event_id: int
    label_event: int | None = None
    uncertain_spelling: bool = False


@dataclass
class ExternalColumns:
    """An input file can supply unknown columns until a later selection rules them out."""

    boundary: LineRange
    event_id: int
    allowed: frozenset[str] | None = None
    admits_new_rows: bool = True
    column_only: bool = False
    prefixes: tuple[str, ...] = ()
    removed: set[str] = field(default_factory=set)
    retained: list[tuple[str, ...]] = field(default_factory=list)

    def permits(self, name: str) -> bool:
        if name in self.removed:
            return False
        if self.allowed is not None and name not in self.allowed:
            if not name.startswith(self.prefixes):
                return False
        return all(
            any(fnmatchcase(name, pattern) for pattern in columns)
            for columns in self.retained
        )


@dataclass
class DataState:
    active: dict[str, ValueBinding] = field(default_factory=dict)
    columns_known: bool = False
    previously_read: set[str] = field(default_factory=set)
    boundary: LineRange | None = None
    external: list[ExternalColumns] = field(default_factory=list)
    target_label_event: int | None = None
    mentions: dict[str, list[UnresolvedMention]] = field(default_factory=dict)

    # A dataset operation can provide several plausible earlier value events.
    candidates: dict[str, tuple[int, ...]] = field(default_factory=dict)
    row_ids: list[int] = field(default_factory=list)
    saved_target: bool = False
    definitions: dict[str, list[LabelDefinition]] = field(default_factory=dict)
    labels: dict[str, ValueLabel] = field(default_factory=dict)

    def external_source(self, name: str) -> LineRange | None:
        return next((
            item.boundary for item in self.external if not item.column_only and item.permits(name)
        ), None)

    def column_only_sources(self, name: str) -> list[LineRange]:
        """Excluded rows can still leave an empty column in the result."""
        sources = []
        for item in self.external:
            if item.column_only and item.permits(name) and item.boundary not in sources:
                sources.append(item.boundary)
        return sources

    def origins(self, name: str) -> tuple[int, ...]:
        binding = self.active.get(name)
        if binding is not None:
            return (binding.event_id,)
        return self.candidates.get(name, ())

    def snapshot(self) -> DataState:
        return DataState(
            active=self.active.copy(),
            previously_read=self.previously_read.copy(),
            columns_known=self.columns_known,
            boundary=self.boundary,
            external=[
                replace(item, removed=item.removed.copy(), retained=item.retained.copy())
                for item in self.external
            ],
            target_label_event=self.target_label_event,
            mentions={name: locations.copy() for name, locations in self.mentions.items()},
            candidates=self.candidates.copy(),
            row_ids=self.row_ids.copy(),
            saved_target=self.saved_target,
            definitions=self.definitions.copy(),
            labels=self.labels.copy(),
        )


@dataclass(frozen=True)
class InputLink:
    input: StatementInput
    value_event: int | None
    label_event: int | None
    value_label: ValueLabel | None = None


@dataclass
class _LineageState:
    resolved_events: dict[int, ParsedEvent] = field(default_factory=dict)
    name_diagnostics: list[ProjectDiagnostic] = field(default_factory=list)
    target_labels: dict[int, ValueLabel] = field(default_factory=dict)
    row_ids: set[int] = field(default_factory=set)
    nodes: list[DefinitionNode] = field(default_factory=list)
    by_variable: dict[str, list[DefinitionNode]] = field(default_factory=dict)
    lifecycle_by_variable: dict[str, list[LineRange]] = field(default_factory=dict)
    lifecycle_event_ids_by_variable: dict[str, list[int]] = field(default_factory=dict)
    target_mentions: dict[str, list[UnresolvedMention]] = field(default_factory=dict)
    datasets: dict[int, DataState] = field(default_factory=dict)
    saved_datasets: dict[int, list[DataState]] = field(default_factory=dict)
    links: dict[tuple[int, str], list[InputLink]] = field(default_factory=dict)
    known_variables: set[str] = field(default_factory=set)
    unbound_references: list[tuple[SourceOccurrence, RangeAttribution]] = field(
        default_factory=list
    )
    cross_root_candidates: dict[tuple[int, str], list[str]] = field(default_factory=dict)
    unordered_cross_file_references: list[
        tuple[SourceOccurrence, RangeAttribution]
    ] = field(default_factory=list)


def trace_project(
    spec: IngestionSpec,
    variable: str,
    *,
    follow_parents: bool = True,
    include_labels: bool = False,
    registry: RegistryAdapter | None = None,
) -> TraceResult:
    """Trace *variable* through a normalized project input specification."""
    project = build_project_graph(
        spec,
        include_labels=include_labels,
        registry=registry,
    )
    return _build_project_result(
        project,
        variable,
        follow_parents=follow_parents,
        include_labels=include_labels,
    )


def build_project_graph(
    spec: IngestionSpec,
    *,
    include_labels: bool = False,
    registry: RegistryAdapter | None = None,
) -> ProjectGraph:
    """Build physical project records and the occurrence execution stream."""
    adapter = registry or RegistryAdapter()
    adapter.ensure_source_driver()
    parser = Parser(
        adapter,
        include_labels=include_labels,
        require_source_driver=True,
    )
    project = ProjectGraph(
        root_path=spec.directory or (spec.files[0] if spec.files else ""),
        mode=spec.mode,
        ordered=spec.ordered,
        requested_files=spec.files,
        registry_version=adapter.version(),
        manifest_path=spec.manifest_path,
        diagnostics=list(spec.diagnostics),
    )
    cache: dict[str, ParsedFile | OSError] = {}
    active: list[str] = []

    for root_order, root in enumerate(spec.files):
        canonical = _canonical(root)
        try:
            parsed = _get_cached_file(parser, cache, canonical)
        except OSError as exc:
            project.diagnostics.append(
                _root_diagnostic(spec, canonical, root_order, exc)
            )
            continue
        project.readable_roots += 1
        _register_file(project, parsed)
        _persist_file_records(project, parsed)
        _replay_occurrence(
            project,
            parser,
            cache,
            parsed,
            root_order=root_order,
            caller=None,
            active=active,
        )

    assert_project_records_complete(project)
    return project


def coverage_of_project(project: ProjectGraph) -> float:
    """Compute coverage over unique cached sources using ``(source, line)``."""
    executable: set[tuple[str, int]] = set()
    covered: set[tuple[str, int]] = set()
    for parsed in project.files.values():
        executable.update((parsed.path, line) for line in parsed.executable_lines)
    for attribution in project.attributions:
        covered.update(
            (attribution.range.source, line)
            for line in range(
                attribution.range.start_line,
                attribution.range.end_line + 1,
            )
        )
    if not executable:
        return 1.0
    return len(executable & covered) / len(executable)


def assert_project_records_complete(project: ProjectGraph) -> None:
    """Assert persisted terminal records partition every executable line."""
    for parsed in project.files.values():
        executable = set(parsed.executable_lines)
        attributed = {
            line
            for attribution in project.attributions
            if attribution.range.source == parsed.path
            for line in range(
                attribution.range.start_line,
                attribution.range.end_line + 1,
            )
        }
        unresolved = {
            line
            for block in project.unresolved
            if block.range.source == parsed.path
            for line in range(block.range.start_line, block.range.end_line + 1)
        }
        terminal = (attributed | unresolved) & executable
        if terminal != executable:
            raise AssertionError(
                f"{parsed.path}: project no-dropped-lines violated; "
                f"executable={sorted(executable)} terminal={sorted(terminal)}"
            )
        overlap = (attributed & unresolved) & executable
        if overlap:
            raise AssertionError(
                f"{parsed.path}: project terminal records overlap {sorted(overlap)}"
            )


def _get_cached_file(
    parser: Parser,
    cache: dict[str, ParsedFile | OSError],
    path: str,
) -> ParsedFile:
    """Parse *path* once, caching both successful parses and OS failures."""
    if path not in cache:
        try:
            cache[path] = parser.parse_file(path)
        except OSError as exc:
            cache[path] = exc
    result = cache[path]
    if isinstance(result, OSError):
        raise result
    return result


def _register_file(project: ProjectGraph, parsed: ParsedFile) -> None:
    """Register one canonical source and assign global provenance order."""
    canonical = _canonical(parsed.path)
    if canonical in project.files:
        return
    index = len(project.file_order)
    project.diagnostics.extend(parsed.diagnostics)
    project.files[canonical] = parsed
    project.file_order[canonical] = index
    project.sources.append(
        parsed.provenance.model_copy(
            update={"path": canonical, "traversal_index": index}
        )
    )


def _persist_file_records(project: ProjectGraph, parsed: ParsedFile) -> None:
    """Persist a physical source's records exactly once per project run."""
    canonical = _canonical(parsed.path)
    if canonical in project.persisted_sources:
        return
    project.persisted_sources.add(canonical)
    project.attributions.extend(parsed.attributions)
    project.unresolved.extend(parsed.unresolved)


def _replay_occurrence(
    project: ProjectGraph,
    parser: Parser,
    cache: dict[str, ParsedFile | OSError],
    parsed: ParsedFile,
    *,
    root_order: int,
    caller: tuple[str, LineRange] | None,
    caller_sequence: int | None = None,
    active: list[str],
) -> None:
    """Replay one source and recurse into includes at event call sites."""
    canonical = _canonical(parsed.path)
    if canonical in active:
        return
    project._sequence += 1
    occurrence = SourceOccurrence(
        source=canonical,
        root_order=root_order,
        sequence=project._sequence,
        caller_source=caller[0] if caller else None,
        caller_range=caller[1] if caller else None,
        caller_sequence=caller_sequence,
    )
    project.occurrences.append(occurrence)
    active.append(canonical)
    try:
        for event_index, event in enumerate(_ordered_events(parsed.events)):
            position = len(project.execution_events)
            execution = ExecutionEvent(occurrence, event, event_index)
            project.execution_events.append(execution)
            if event.kind != "include":
                continue
            resolved = _replay_include(
                project,
                parser,
                cache,
                parsed,
                event,
                root_order=root_order,
                caller_occurrence=occurrence,
                event_index=event_index,
                active=active,
            )
            if not resolved:
                project.execution_events[position] = replace(
                    execution, event=replace(event, dataset_action="invalidate_saved_paths")
                )
    finally:
        active.pop()


def _replay_include(
    project: ProjectGraph,
    parser: Parser,
    cache: dict[str, ParsedFile | OSError],
    parsed: ParsedFile,
    event: ParsedEvent,
    *,
    root_order: int,
    caller_occurrence: SourceOccurrence,
    event_index: int,
    active: list[str],
) -> bool:
    target = event.include_target or ""
    caller_range = event.range
    if not target or _contains_include_macro(target):
        _record_include_terminal(
            project,
            caller_range,
            target=target,
            reason="macro_or_missing",
            event_index=event_index,
        )
        return False

    child_path = _canonical(
        target
        if os.path.isabs(target)
        else os.path.join(os.path.dirname(parsed.path), target)
    )
    if child_path in active:
        _record_include_terminal(
            project,
            caller_range,
            target=target,
            reason="cycle",
            event_index=event_index,
        )
        return False
    if len(active) >= _MAX_INCLUDE_DEPTH:
        _record_include_terminal(
            project,
            caller_range,
            target=target,
            reason="depth_exceeded",
            event_index=event_index,
        )
        return False
    if project.mode == "directory" and project.root_path:
        if not _is_within(project.root_path, child_path):
            _record_include_terminal(
                project,
                caller_range,
                target=target,
                reason="outside_project",
                event_index=event_index,
            )
            return False

    try:
        child = _get_cached_file(parser, cache, child_path)
    except OSError as exc:
        _record_include_terminal(
            project,
            caller_range,
            target=target,
            reason="missing" if _is_missing_error(exc) else "unreadable",
            error=str(exc),
            event_index=event_index,
        )
        return False

    _register_file(project, child)
    _persist_file_records(project, child)
    _record_include_terminal(
        project,
        caller_range,
        target=target,
        reason="resolved",
        event_index=event_index,
    )
    _replay_occurrence(
        project,
        parser,
        cache,
        child,
        root_order=root_order,
        caller=(parsed.path, caller_range),
        caller_sequence=caller_occurrence.sequence,
        active=active,
    )
    return True


def _ordered_events(events: Iterable[ParsedEvent]) -> list[ParsedEvent]:
    """Return events in physical order while preserving same-range order."""
    return sorted(
        events,
        key=lambda event: (
            event.range.start_line, event.range.start_column or 1, event.range.end_line
        ),
    )


def _record_include_terminal(
    project: ProjectGraph,
    line_range: LineRange,
    *,
    target: str,
    reason: str,
    error: str | None = None,
    event_index: int,
) -> None:
    """Persist one include call's physical terminal disposition once."""
    key = (
        line_range.source,
        line_range.start_line,
        line_range.end_line,
        event_index,
    )
    if key in project.include_terminal_keys:
        return
    descriptor = {"target": target, "reason": reason}
    if error:
        descriptor["error"] = error
    context = {"include_calls": _encode_include_calls([descriptor])}
    if reason == "resolved":
        context.update(include=target, resolved="true")
    else:
        context.update(descriptor)
    project.unresolved.append(
        UnresolvedBlock(
            range=line_range,
            reason="no_variable_attribution" if reason == "resolved" else "unresolved_include",
            context=context,
        )
    )
    project.include_terminal_keys.add(key)


def legacy_derivation(
    graph: ParsedGraph,
    variable: str,
    follow_parents: bool,
) -> tuple[VariableProvenanceChunk, TraceSettings, list[LineRange]]:
    """Use the same time-bound links while preserving single-file include traversal."""
    project = ProjectGraph(root_path=graph.root_path, mode="legacy", ordered=True)
    sources = {_canonical(parsed.path): parsed for parsed in graph.files}

    def replay(parsed: ParsedFile) -> None:
        occurrence = SourceOccurrence(parsed.path, 0, len(project.occurrences) + 1)
        project.occurrences.append(occurrence)
        for index, event in enumerate(_ordered_events(parsed.events)):
            if event.kind == "include" and event.include_source is None:
                event = replace(event, dataset_action="invalidate_saved_paths")
            project.execution_events.append(ExecutionEvent(occurrence, event, index))
            if event.kind == "include" and event.include_source is not None:
                replay(sources[event.include_source])

    if graph.files:
        replay(graph.files[0])
    project.unresolved = graph.unresolved
    project.diagnostics = [item for parsed in graph.files for item in parsed.diagnostics]
    state = _build_lineage(project, variable, include_labels=graph.include_labels)
    settings = _settings(graph.registry_version, follow_parents, graph.include_labels)
    ranges = graph.lifecycle.get(variable, [])
    if any(item.spelled_as and item.kind == "modified"
           for event in state.resolved_events.values() for item in event.attributions):
        ranges = state.lifecycle_by_variable.get(variable, [])
    return _chunk(project, state, variable, settings), settings, ranges


def _chunk(
    project: ProjectGraph, state: _LineageState, variable: str, settings: TraceSettings
) -> VariableProvenanceChunk:
    ancestors, events, labels = _select_derivation(
        project, state, variable, settings.follow_parents
    )
    rows = []
    for event_id in sorted(state.row_ids):
        execution = project.execution_events[event_id]
        event = execution.event
        rows.append(RowEvent(
            range=event.range,
            kind=event.row_kind,
            occurrence_sequence=execution.occurrence.sequence if project.ordered else None,
            condition_inputs=[
                name for name, roles in event.input_roles.items() if "condition" in roles
            ],
        ))
    return build_provenance_chunk(
        variable,
        [variable, *ancestors],
        events,
        ordering="execution" if project.ordered else "per_source",
        include_labels=settings.include_labels,
        unresolved_blocks=project.unresolved,
        project_diagnostics=[*project.diagnostics, *state.name_diagnostics],
        target_mentions=state.target_mentions.get(variable, []),
        row_events=rows,
        value_labels=labels,
    )


def _build_project_result(
    project: ProjectGraph,
    variable: str,
    *,
    follow_parents: bool,
    include_labels: bool,
) -> TraceResult:
    state = _build_lineage(project, variable, include_labels=include_labels)
    settings = _settings(project.registry_version, follow_parents, include_labels)
    chunk = _chunk(project, state, variable, settings)
    first_source = _project_source(project)
    return TraceResult(
        variable=variable,
        ranges=list(state.lifecycle_by_variable.get(variable, [])),
        ancestors=chunk.lineage_variables[1:],
        attributed_ranges=list(project.attributions),
        unresolved_blocks=list(project.unresolved),
        coverage=coverage_of_project(project),
        sources=list(project.sources),
        source=first_source,
        input_mode=project.mode,
        project_files=project.project_files,
        variable_identities=_identities(state, project),
        settings=settings,
        manifest_path=project.manifest_path,
        project_diagnostics=list(chunk.project_diagnostics),
        provenance_chunk=chunk,
    )


def _settings(registry_version: str, follow_parents: bool, include_labels: bool) -> TraceSettings:
    from do2screen import __version__

    return TraceSettings(
        package_version=__version__,
        registry_version=registry_version,
        follow_parents=follow_parents,
        include_labels=include_labels,
    )


def _build_lineage(
    project: ProjectGraph,
    target: str,
    *,
    include_labels: bool,
) -> _LineageState:
    state = _LineageState()
    state.known_variables = {
        attribution.variable
        for execution in project.execution_events
        for attribution in execution.event.attributions
        if attribution.kind == "created"
    }
    if not project.ordered:
        state.cross_root_candidates = _build_cross_root_candidate_index(project)

    # Ordered roots share saved files. Unordered roots have independent file histories.
    files_by_scope: dict[int, dict[str, DataState]] = {}
    abbreviation_modes: dict[int, str] = {}
    readable_roots = {occurrence.root_order for occurrence in project.occurrences}
    last_root = -1
    for event_id, execution in enumerate(project.execution_events):
        event = execution.event
        scope = 0 if project.ordered else execution.occurrence.root_order
        dataset = state.datasets.setdefault(scope, DataState())
        if event.abbreviation_mode is not None:
            abbreviation_modes[scope] = event.abbreviation_mode
        root = execution.occurrence.root_order
        if project.ordered and root != last_root:
            if any(i not in readable_roots for i in range(last_root + 1, root)):
                files_by_scope.pop(scope, None)
            last_root = root
        action = event.dataset_action
        if action is None and event.unresolved and event.unresolved.reason in (
            "unknown_command", "macro_or_loop", "unresolved_include", "unterminated_structure",
            "unsupported_effect", "unsupported_syntax",
        ) and not event.range_columns:
            # Unmodeled code can overwrite a file outside the visible execution stream.
            action = "invalidate_saved_paths"
        if action:
            saved = state.saved_datasets.setdefault(scope, [])
            files = files_by_scope.setdefault(scope, {})
            file_ref = event.dataset_file
            path = file_ref.path if file_ref else None
            if action == "invalidate_saved_paths":
                files.clear()
                dataset.columns_known = False
            elif action == "save_data":
                if dataset.origins(target):
                    state.row_ids.update(dataset.row_ids)
                    dataset.saved_target = True
                if path is None:
                    files.clear()
                else:
                    files[path] = DataState(
                        candidates={
                            name: dataset.origins(name)
                            for name in dict.fromkeys((*dataset.active, *dataset.candidates))
                        },
                        definitions=dataset.definitions.copy(),
                        labels=dataset.labels.copy(),
                    )
            elif action in ("merge_data", "append_data"):
                dataset.columns_known = False
                if event.unresolved and event.unresolved.reason == "macro_or_loop":
                    files.clear()
                if file_ref is not None and not file_ref.includes_master_values:
                    # keep(using) discards master rows, but master-only
                    # variables remain present with missing values.
                    known = frozenset((*dataset.active, *dataset.candidates)) - file_ref.merge_keys
                    retained = [
                        replace(
                            item, boundary=event.range, event_id=event_id, column_only=True,
                            removed=item.removed.union(file_ref.merge_keys),
                        )
                        for item in dataset.external if not item.column_only
                    ]
                    retained.extend(item for item in dataset.external if item.column_only)
                    if known:
                        retained.append(ExternalColumns(
                            event.range, event_id, known, column_only=True
                        ))
                    dataset = DataState(boundary=event.range, external=retained)
                incoming_file = files.get(path)
                origins = incoming_file.candidates if incoming_file else {}
                if file_ref:
                    prefixes = ()
                    if file_ref.keepusing and abbreviation_modes.get(scope) != "off":
                        # Only selection tokens can abbreviate incoming names.
                        choices = file_ref.keepusing - file_ref.merge_keys - origins.keys()
                        prefixes = tuple(sorted(choices))
                    empty = not (file_ref.includes_matches or file_ref.includes_using_only)
                    selection = ExternalColumns(
                        event.range, event_id, file_ref.keepusing, file_ref.includes_using_only,
                        column_only=empty, prefixes=prefixes,
                        removed=set(file_ref.merge_keys) if empty else set(),
                    )
                    dataset.external.append(selection)
                    for name, incoming in origins.items():
                        if not selection.permits(name):
                            continue
                        if not file_ref.includes_using_only and (
                            not file_ref.includes_matches or dataset.origins(name)
                        ):
                            # On matched rows the master supplies any overlapping variable.
                            continue
                        candidates = (*dataset.origins(name), *incoming)
                        dataset.candidates[name] = tuple(dict.fromkeys(candidates))
                        dataset.active.pop(name, None)
            elif action == "preserve":
                saved.append(dataset.snapshot())
            elif action == "discard":
                if saved:
                    saved.pop()
            elif action == "restore_preserve" and saved:
                dataset = saved[-1].snapshot()
            elif action == "restore" and saved:
                dataset = saved.pop()
            else:
                dataset = files[path].snapshot() if path in files else DataState()
                dataset.columns_known = event.clears_columns
                dataset.boundary = event.range
                if action == "open_data":
                    dataset.external.append(ExternalColumns(event.range, event_id))
                if target in dataset.labels:
                    dataset.target_label_event = event_id
                    state.target_labels[event_id] = dataset.labels[target]
            if action in ("restore", "restore_preserve") and target in dataset.labels:
                if dataset.target_label_event is not None:
                    state.target_labels[dataset.target_label_event] = dataset.labels[target]
            state.datasets[scope] = dataset
        if not event.dataset_action and any(
            m.reference_role == "merge_key" for m in event.mentions
        ):
            # A simple merge with a dynamic path can bring in columns. Keep
            # the unresolved statement and never infer which file it opened.
            dataset.external.append(ExternalColumns(event.range, event_id))
            dataset.columns_known = False
        if event.row_kind:
            dataset.row_ids.append(event_id)
        if event.range_columns and "_all" not in event.range_columns:
            dataset.columns_known = False
            # Without column order we cannot prove that other variables survived.
            # Keep their sources as possibilities, including for captured creations.
            for name in list(dataset.active):
                if not any(fnmatchcase(name, pattern) for pattern in event.range_columns):
                    dataset.candidates[name] = dataset.origins(name)
                    del dataset.active[name]
        if event.keep_columns and "_all" not in event.keep_columns:
            for item in dataset.external:
                item.retained.append(event.keep_columns)
            literals = set(event.keep_columns)
            patterns = [word for word in literals if "*" in word or "?" in word]
            dataset.previously_read = {
                name for name in dataset.previously_read
                if name in literals or any(fnmatchcase(name, p) for p in patterns)
            }
            for inventory in (dataset.active, dataset.candidates, dataset.mentions, dataset.labels):
                for name in list(inventory):
                    if name not in literals and not any(fnmatchcase(name, p) for p in patterns):
                        del inventory[name]
        for position in event.mentions:
            mention = UnresolvedMention(
                range=event.range,
                occurrence_sequence=execution.occurrence.sequence if project.ordered else None,
                kind=position.kind,
                option_name=position.option_name,
                possible_effect=position.possible_effect,
                reference_role=position.reference_role,
                condition_inputs=list(position.conditions),
                body_range=event.loop_body if position.kind == "loop" else None,
            )
            dataset.mentions.setdefault(position.variable, []).append(mention)
            state.target_mentions.setdefault(position.variable, []).append(mention)
        if include_labels and (event.label_definition or event.label_drops):
            _define_labels(project, state, dataset, execution, target)
        if event.kind == "records" and event.attributions:
            event = _resolve_names(
                state, dataset, execution, abbreviation_modes.get(scope, "on")
            )
            if event is not execution.event:
                state.resolved_events[event_id] = event
            _apply_event(state, project, event_id, dataset, include_labels, event)
            dataset.previously_read.update(
                item.variable for item in event.attributions if item.kind == "referenced"
            )
            if not event.conditional_creation:
                dataset.previously_read.difference_update(event.renamed_from.values())
            for item in event.attributions:
                if item.kind == "dropped":
                    dataset.previously_read.discard(item.variable)
            if event.conditional_creation:
                dataset.columns_known = False
            attached = event.label_name and any(
                a.variable == target and a.kind == "labelled" for a in event.attributions
            )
            if target in dataset.labels and (attached or target in event.renamed_from):
                dataset.target_label_event = event_id
                state.target_labels[event_id] = dataset.labels[target]
            binding = dataset.active.get(target)
            if binding and binding.event_id == event_id:
                state.row_ids.update(dataset.row_ids)
                dataset.saved_target = False

    for dataset in state.datasets.values():
        if dataset.origins(target) and not dataset.saved_target:
            state.row_ids.update(dataset.row_ids)
    if project.mode == "legacy":
        return state
    if project.ordered:
        _add_ordered_diagnostics(project, state)
    else:
        _add_unordered_diagnostics(project, state)
    return state


def _define_labels(
    project: ProjectGraph,
    state: _LineageState,
    dataset: DataState,
    execution: ExecutionEvent,
    target: str,
) -> None:
    """Keep definitions local to this dataset, including edits after attachment."""
    event = execution.event
    if event.label_drops:
        if "_all" in event.label_drops:
            dataset.definitions.clear()
        else:
            for name in event.label_drops:
                dataset.definitions.pop(name, None)
    else:
        name = event.label_name
        assert name and event.label_definition
        occurrence = execution.occurrence.sequence if project.ordered else None
        definition = event.label_definition.model_copy(update={"occurrence_sequence": occurrence})
        earlier = dataset.definitions.get(name, []) if definition.mode in ("add", "modify") else []
        dataset.definitions[name] = [*earlier, definition]
    for variable, label in dataset.labels.items():
        definitions = dataset.definitions.get(label.name, [])
        if definitions == label.definitions:
            continue
        updated = label.model_copy(update={"definitions": definitions})
        dataset.labels[variable] = updated
        if variable == target and dataset.target_label_event is not None:
            state.target_labels[dataset.target_label_event] = updated


def _resolve_names(
    state: _LineageState, dataset: DataState, execution: ExecutionEvent, mode: str
) -> ParsedEvent:
    """Resolve uses against the names visible *before* an assignment.

    A loaded file can have an unseen exact match. In that case expose
    candidates, including changes that may apply to a longer name, without
    promoting any of them to a confirmed definition.
    """
    event = execution.event
    if mode == "off" or event.effect not in ("creates", "modifies") or event.renamed_from:
        return event
    candidates: dict[str, list[str]] = {}
    replacements: dict[str, str] = {}
    effects = {a.variable for a in event.attributions if a.kind == "modified"}
    for name in dict.fromkeys(
        a.variable for a in event.attributions if a.kind in ("modified", "referenced")
    ):
        binding = dataset.active.get(name)
        if (binding and not binding.uncertain_spelling) or name in dataset.candidates:
            continue
        matches = sorted({
            v for names in (dataset.active, dataset.candidates, dataset.previously_read)
            for v in names if v != name and v.startswith(name)
        })
        if not matches:
            continue
        certain = mode == "on" and dataset.columns_known
        if certain and len(matches) == 1 and matches[0] in dataset.active:
            replacements[name] = matches[0]
            continue
        candidates[name] = matches
        ambiguous = certain and len(matches) > 1
        state.name_diagnostics.append(ProjectDiagnostic(
            code="ambiguous_abbreviation" if ambiguous else "possible_abbreviation",
            source=event.range.source, variable=name, range=event.range,
            message=("Several columns match this abbreviation." if ambiguous else
                     "This spelling could be an exact name or a shortened name."),
            context={"candidates": " ".join(matches)},
        ))
        if name in effects:
            mention = UnresolvedMention(
                range=event.range, possible_effect="modified", abbreviated_name=name,
                abbreviation_candidates=matches,
                occurrence_sequence=execution.occurrence.sequence,
            )
            for longer in matches:
                dataset.mentions.setdefault(longer, []).append(mention)
                state.target_mentions.setdefault(longer, []).append(mention)
    if not candidates and not replacements:
        return event
    items = [
        a.model_copy(update={"variable": replacements[a.variable], "spelled_as": a.variable})
        if a.kind in ("referenced", "modified") and a.variable in replacements else a
        for a in event.attributions
    ]
    return replace(event, attributions=items, name_candidates=candidates)


def _input_link(
    project: ProjectGraph,
    dataset: DataState,
    name: str,
    role: str,
    *,
    unbound: bool = False,
    unordered: bool = False,
    spelled_as: str | None = None,
    abbreviation_candidates: list[str] | None = None,
) -> InputLink:
    binding = dataset.active.get(name)
    definition = project.execution_events[binding.event_id] if binding else None
    empty_columns = dataset.column_only_sources(name) if not binding else []
    boundary = dataset.external_source(name) or (None if empty_columns else dataset.boundary)
    # A located definition can still share a column with later incoming rows.
    # A matched-only merge leaves a known master column alone.
    boundaries = [
        item.boundary for item in dataset.external
        if not item.column_only and item.permits(name) and (
            binding is None or (item.event_id > binding.event_id and item.admits_new_rows)
        )
    ]
    status = "external"
    if definition is not None:
        status = "located"
    elif dataset.candidates.get(name):
        status = "external"
    elif unordered:
        status = "unordered"
    elif unbound and boundary is None:
        status = "unbound"
    possible = list(dataset.candidates.get(name, ()))
    for longer in abbreviation_candidates or ():
        for origin in dataset.origins(longer):
            if origin not in possible:
                possible.append(origin)
    return InputLink(
        StatementInput(
            variable=name,
            spelled_as=spelled_as,
            abbreviation_candidates=abbreviation_candidates or [],
            role=role,
            definition=definition.event.range if definition else None,
            candidate_definitions=[
                project.execution_events[i].event.range for i in possible
            ],
            definition_occurrence=(
                definition.occurrence.sequence if definition and project.ordered else None
            ),
            status=status,
            unresolved_mentions=dataset.mentions.get(name, []),
            dataset_boundary=boundary if definition is None else None,
            candidate_boundaries=boundaries if binding or len(boundaries) > 1 else [],
            column_only_boundaries=empty_columns,
        ),
        binding.event_id if binding else None,
        binding.label_event if binding else None,
        dataset.labels.get(name),
    )


def _apply_event(
    state: _LineageState,
    project: ProjectGraph,
    event_id: int,
    dataset: DataState,
    include_labels: bool,
    event: ParsedEvent,
) -> None:
    execution = project.execution_events[event_id]
    occurrence = execution.occurrence
    references = [item for item in event.attributions if item.kind == "referenced"]
    links: list[InputLink] = []
    for reference in references:
        name = reference.variable
        unbound = (
            not dataset.origins(name)
            and name in state.known_variables
            and not dataset.external_source(name)
            and not dataset.column_only_sources(name)
        )
        unordered = unbound and bool(state.cross_root_candidates.get((occurrence.root_order, name)))
        if unordered:
            state.unordered_cross_file_references.append((occurrence, reference))
        if unbound and dataset.boundary is None:
            state.unbound_references.append((occurrence, reference))
        for role in event.input_roles.get(reference.spelled_as or name, ["formula"]):
            links.append(
                _input_link(
                    project, dataset, name, role, unbound=unbound, unordered=unordered,
                    spelled_as=reference.spelled_as,
                    abbreviation_candidates=event.name_candidates.get(name),
                )
            )

    # Each pair reads the names as they stood before this statement, even in a swap.
    prior_bindings = {item.variable: dataset.active.get(item.variable) for item in references}
    renamed_labels = {
        new: dataset.labels[old].model_copy(update={"variable": new})
        for new, old in event.renamed_from.items() if old in dataset.labels
    }
    for new, old in event.renamed_from.items():
        if event.conditional_creation:
            # A captured rename may leave both names as they were. Keep the
            # old definition available, but do not assert it survived a move.
            if new not in dataset.active and old in dataset.active:
                dataset.candidates[old] = dataset.origins(old)
                del dataset.active[old]
            continue
        for item in dataset.external:
            item.removed.add(old)
        dataset.active.pop(old, None)
        dataset.candidates.pop(old, None)
        dataset.mentions.pop(old, None)
        dataset.labels.pop(old, None)
    for target in event.attributions:
        kind, name = target.kind, target.variable
        if kind == "referenced" or (kind == "labelled" and not include_labels):
            continue
        if kind == "labelled" and event.label_name:
            if event.label_name == ".":
                dataset.labels.pop(name, None)
            else:
                dataset.labels[name] = ValueLabel(
                    variable=name, name=event.label_name, range=target.range,
                    definitions=dataset.definitions.get(event.label_name, []),
                    occurrence_sequence=occurrence.sequence if project.ordered else None,
                )
        elif name in renamed_labels and not event.conditional_creation:
            dataset.labels[name] = renamed_labels[name]
        elif kind == "dropped" or (kind == "created" and not event.conditional_creation):
            dataset.labels.pop(name, None)
        state.lifecycle_by_variable.setdefault(name, []).append(target.range)
        state.lifecycle_event_ids_by_variable.setdefault(name, []).append(event_id)
        previous = dataset.active.get(name)
        if event.renamed_from:
            inputs = [
                link for link in links
                if link.input.role != "formula" or link.input.variable == event.renamed_from[name]
            ]
        else:
            inputs = list(links)
        if (
            kind == "modified"
            and event.reads_previous_value
            and not any(link.input.variable == name for link in inputs)
        ):
            inputs.append(_input_link(project, dataset, name, "previous_value"))
        if event.conditional_creation:
            if previous:
                # The attempted creation remains visible in the target history.
                # A known existing variable prevents the assignment from running.
                state.links[event_id, name] = [
                    _input_link(project, dataset, name, "previous_value")
                ]
                previous.context.lifecycle_ranges.append(target.range)
                continue
            if (dataset.origins(name) or dataset.external_source(name)
                    or dataset.column_only_sources(name)):
                inputs.append(_input_link(project, dataset, name, "previous_value"))
        state.links[event_id, name] = inputs
        if kind != "labelled":
            dataset.candidates.pop(name, None)

        node = previous.context if previous else None
        if kind == "created" or (kind == "modified" and node is None):
            node = DefinitionNode(
                node_id=len(state.nodes),
                variable=name,
                source=occurrence.source,
                occurrence_sequence=occurrence.sequence,
                root_order=occurrence.root_order,
                first_creation_line=target.range.start_line if kind == "created" else None,
            )
            state.nodes.append(node)
            state.by_variable.setdefault(name, []).append(node)
        if node is not None:
            node.lifecycle_ranges.append(target.range)
            for link in inputs:
                source = prior_bindings.get(link.input.variable)
                if link.input.variable != name:
                    node.add_parent(link.input.variable, source.context.node_id if source else None)
        if kind in ("created", "modified"):
            dataset.mentions.pop(name, None)
            dataset.active[name] = ValueBinding(
                node, event_id,
                uncertain_spelling=kind == "modified" and name in event.name_candidates,
            )
        elif kind == "labelled" and previous:
            dataset.active[name] = replace(previous, label_event=event_id)
        elif kind == "dropped":
            for item in dataset.external:
                item.removed.add(name)
            dataset.mentions.pop(name, None)
            dataset.active.pop(name, None)


def _add_ordered_diagnostics(
    project: ProjectGraph,
    state: _LineageState,
) -> None:
    seen: set[tuple[str, int, str]] = set()
    for occurrence, attribution in state.unbound_references:
        key = (
            attribution.range.source,
            attribution.range.start_line,
            attribution.variable,
        )
        if key in seen:
            continue
        seen.add(key)
        project.diagnostics.append(
            ProjectDiagnostic(
                code="unbound_reference",
                message="reference has no active preceding definition",
                source=attribution.range.source,
                variable=attribution.variable,
                range=attribution.range,
                context={
                    "reason": "no_active_definition",
                    "occurrence_sequence": str(occurrence.sequence),
                },
            )
        )


def _add_unordered_diagnostics(
    project: ProjectGraph,
    state: _LineageState,
) -> None:
    definitions = {
        variable: list(nodes)
        for variable, nodes in state.by_variable.items()
        if any(node.first_creation_line is not None for node in nodes)
    }
    seen_references: set[tuple[str, int, str, tuple[str, ...]]] = set()
    for occurrence, attribution in state.unordered_cross_file_references:
        candidates = _cross_root_candidates(
            project,
            occurrence,
            attribution,
            definitions,
        )
        key = (
            attribution.range.source,
            attribution.range.start_line,
            attribution.variable,
            tuple(candidates),
        )
        if key in seen_references:
            continue
        seen_references.add(key)
        project.diagnostics.append(
            ProjectDiagnostic(
                code="cross_file_unordered",
                message="cross-file reference has no declared execution order",
                source=attribution.range.source,
                variable=attribution.variable,
                candidate_sources=candidates,
                range=attribution.range,
                context={
                    "referencing_source": attribution.range.source,
                    "root_order": str(occurrence.root_order),
                },
            )
        )

    seen_unbound: set[tuple[str, int, str]] = set()
    for occurrence, attribution in state.unbound_references:
        if state.cross_root_candidates.get(
            (occurrence.root_order, attribution.variable)
        ):
            continue
        key = (
            attribution.range.source,
            attribution.range.start_line,
            attribution.variable,
        )
        if key in seen_unbound:
            continue
        seen_unbound.add(key)
        project.diagnostics.append(
            ProjectDiagnostic(
                code="unbound_reference",
                message="reference has no active definition in this source occurrence",
                source=attribution.range.source,
                variable=attribution.variable,
                range=attribution.range,
                context={
                    "reason": "no_active_definition",
                    "root_order": str(occurrence.root_order),
                },
            )
        )

    for variable, nodes in definitions.items():
        by_source: dict[str, list[DefinitionNode]] = {}
        by_root: dict[int, set[str]] = {}
        for node in nodes:
            if node.first_creation_line is None:
                continue
            by_source.setdefault(node.source, []).append(node)
            by_root.setdefault(node.root_order, set()).add(node.source)
        if len(by_root) < 2 or len(by_source) < 2:
            continue
        sources = sorted(by_source)
        for source in sources:
            first = min(
                by_source[source],
                key=lambda node: (
                    node.first_creation_line or 0,
                    node.node_id,
                ),
            )
            project.diagnostics.append(
                ProjectDiagnostic(
                    code="cross_file_unordered",
                    message="variable has definitions in multiple unordered sources",
                    source=source,
                    variable=variable,
                    candidate_sources=[candidate for candidate in sources if candidate != source],
                    range=first.lifecycle_ranges[0] if first.lifecycle_ranges else None,
                    context={"kind": "duplicate_definition"},
                )
            )


def _cross_root_candidates(
    project: ProjectGraph,
    occurrence: SourceOccurrence,
    attribution: RangeAttribution,
    definitions: dict[str, list[DefinitionNode]],
) -> list[str]:
    current_sources = {
        current.source
        for current in project.occurrences
        if current.root_order == occurrence.root_order
    }
    return sorted(
        {
            node.source
            for node in definitions.get(attribution.variable, [])
            if node.root_order != occurrence.root_order
            and node.source not in current_sources
            and node.source != attribution.range.source
        }
    )


def _build_cross_root_candidate_index(
    project: ProjectGraph,
) -> dict[tuple[int, str], list[str]]:
    definitions: dict[str, list[tuple[str, int]]] = {}
    for execution in project.execution_events:
        for attribution in execution.event.attributions:
            if attribution.kind == "created":
                definitions.setdefault(attribution.variable, []).append(
                    (
                        execution.occurrence.source,
                        execution.occurrence.root_order,
                    )
                )
    root_sources: dict[int, set[str]] = {}
    for occurrence in project.occurrences:
        root_sources.setdefault(occurrence.root_order, set()).add(occurrence.source)

    result: dict[tuple[int, str], list[str]] = {}
    for variable, candidates in definitions.items():
        for root_order, current_sources in root_sources.items():
            sources = sorted(
                {
                    source
                    for source, candidate_root in candidates
                    if candidate_root != root_order and source not in current_sources
                }
            )
            if sources:
                result[(root_order, variable)] = sources
    return result


def _select_derivation(
    project: ProjectGraph,
    state: _LineageState,
    variable: str,
    follow_parents: bool,
) -> tuple[list[str], list[ProvenanceEvent], list[ValueLabel]]:
    """Walk backward from every target event through time-bound value inputs."""
    ancestors: list[str] = []
    labels = []
    for label in state.target_labels.values():
        if label not in labels:
            labels.append(label)
    seen_names = {variable}
    selected: dict[int, set[str]] = {}
    roots = state.lifecycle_event_ids_by_variable.get(variable, [])
    # Keep first-reference, depth-first order without recursing on long do-files.
    pending = [(variable, event_id) for event_id in reversed(roots)]
    while pending:
        name, event_id = pending.pop()
        if name not in seen_names:
            seen_names.add(name)
            ancestors.append(name)
        if event_id is None or name in selected.get(event_id, set()):
            continue
        selected.setdefault(event_id, set()).add(name)
        if not follow_parents:
            continue
        for link in reversed(state.links.get((event_id, name), [])):
            if link.input.status == "unordered":
                continue
            if link.input.status == "unbound" and project.mode != "legacy":
                continue
            label = link.value_label
            if label and label.variable != variable and label not in labels:
                labels.append(label)
            if link.label_event is not None:
                selected.setdefault(link.label_event, set()).add(link.input.variable)
            pending.append((link.input.variable, link.value_event))

    return ancestors, _project_provenance_events(project, state, selected), labels


def _project_provenance_events(
    project: ProjectGraph,
    state: _LineageState,
    selected: dict[int, set[str]],
) -> list[ProvenanceEvent]:
    """Collect just the effects and input evidence reached by the backward walk."""
    events: list[tuple[int, ProvenanceEvent]] = []
    for event_id, execution in enumerate(project.execution_events):
        if event_id not in selected:
            continue
        event = state.resolved_events.get(event_id, execution.event)
        effects = tuple(
            item
            for item in event.attributions
            if item.variable in selected[event_id] and item.kind != "referenced"
        )
        inputs: list[StatementInput] = []
        for item in effects:
            for link in state.links.get((event_id, item.variable), []):
                # Multiple outputs can share an input. Preserve different
                # roles and definitions even when the variable name matches.
                if len(effects) == 1 or link.input not in inputs:
                    inputs.append(link.input)
        events.append(
            (
                event_id,
                ProvenanceEvent(
                    range=execution.event.range,
                    attributions=effects,
                    inputs=tuple(inputs),
                    statement_text=execution.event.statement_text,
                    conditional_creation=execution.event.conditional_creation,
                    renamed_from=execution.event.renamed_from,
                    occurrence_sequence=(
                        execution.occurrence.sequence if project.ordered else None
                    ),
                ),
            )
        )
    if not project.ordered:
        events.sort(
            key=lambda item: (
                item[1].range.source,
                item[1].range.start_line,
                item[1].range.end_line,
                item[0],
            )
        )
        physical: dict[tuple[str, int], list[ProvenanceEvent]] = {}
        for event_id, event in events:
            execution = project.execution_events[event_id]
            key = (execution.occurrence.source, execution.event_index)
            physical.setdefault(key, []).append(event)
        return [_directory_evidence(visits) for visits in physical.values()]
    return [event for _, event in events]


def _directory_evidence(visits: list[ProvenanceEvent]) -> ProvenanceEvent:
    """Report all possible origins when different roots visit the same statement."""
    if len(visits) == 1:
        return visits[0]
    effects = {}
    uses: dict[tuple[str, str], list[StatementInput]] = {}
    for visit in visits:
        for effect in visit.attributions:
            effects[effect.variable, effect.kind] = effect
        for evidence in visit.inputs or ():
            uses.setdefault((evidence.variable, evidence.role), []).append(evidence)
    merged = []
    for alternatives in uses.values():
        first = alternatives[0]
        mentions = []
        origins = []
        boundaries = []
        column_only = []
        names = []
        for alternative in alternatives:
            for name in alternative.abbreviation_candidates:
                if name not in names:
                    names.append(name)
            for location in alternative.column_only_boundaries:
                if location not in column_only:
                    column_only.append(location)
            for boundary in [alternative.dataset_boundary, *alternative.candidate_boundaries]:
                if boundary is not None and boundary not in boundaries:
                    boundaries.append(boundary)
            for mention in alternative.unresolved_mentions:
                if mention not in mentions:
                    mentions.append(mention)
            for origin in [alternative.definition, *alternative.candidate_definitions]:
                if origin is not None and origin not in origins:
                    origins.append(origin)
        if any(
            item.status != first.status
            or item.definition != first.definition
            or item.candidate_definitions != first.candidate_definitions
            or item.dataset_boundary != first.dataset_boundary
            or item.candidate_boundaries != first.candidate_boundaries
            or item.column_only_boundaries != first.column_only_boundaries
            or item.spelled_as != first.spelled_as
            or item.abbreviation_candidates != first.abbreviation_candidates
            for item in alternatives
        ):
            merged.append(
                StatementInput(
                    variable=first.variable,
                    role=first.role,
                    status="unordered",
                    candidate_definitions=origins,
                    candidate_boundaries=boundaries,
                    column_only_boundaries=column_only,
                    abbreviation_candidates=names,
                    unresolved_mentions=mentions,
                )
            )
        else:
            merged.append(first.model_copy(update={"unresolved_mentions": mentions}))
    return replace(visits[0], attributions=tuple(effects.values()), inputs=tuple(merged))


def _identities(
    state: _LineageState,
    project: ProjectGraph,
) -> list[VariableIdentity]:
    occurrences = {
        occurrence.sequence: occurrence
        for occurrence in project.occurrences
    }
    result: list[VariableIdentity] = []
    for variable, nodes in state.by_variable.items():
        contexts = [
            VariableContext(
                source=node.source,
                first_creation_line=node.first_creation_line,
                lifecycle_ranges=list(node.lifecycle_ranges),
                direct_parents=list(node.parent_names),
                occurrence_sequence=node.occurrence_sequence,
                caller_sequence=(
                    occurrences[node.occurrence_sequence].caller_sequence
                    if node.occurrence_sequence in occurrences
                    else None
                ),
                caller_source=(
                    occurrences[node.occurrence_sequence].caller_source
                    if node.occurrence_sequence in occurrences
                    else None
                ),
                caller_range=(
                    occurrences[node.occurrence_sequence].caller_range
                    if node.occurrence_sequence in occurrences
                    else None
                ),
            )
            for node in nodes
            if node.first_creation_line is not None
        ]
        if contexts:
            result.append(VariableIdentity(variable=variable, contexts=contexts))
    return result


def _project_source(project: ProjectGraph) -> SourceProvenance:
    if project.requested_files:
        first_requested = _canonical(project.requested_files[0])
        for source in project.sources:
            if source.path == first_requested:
                return source
        return _empty_source(first_requested)
    if project.sources:
        return project.sources[0]
    fallback = project.requested_files[0] if project.requested_files else project.root_path
    return _empty_source(_canonical(fallback) if fallback else fallback)


def _root_diagnostic(
    spec: IngestionSpec,
    path: str,
    root_order: int,
    error: OSError,
) -> ProjectDiagnostic:
    code = "unresolved_manifest_file" if spec.mode == "manifest" else (
        "missing_root" if _is_missing_error(error) else "unreadable_root"
    )
    return ProjectDiagnostic(
        code=code,
        source=path,
        manifest_path=spec.manifest_path,
        message=f"project input is missing or unreadable: {path}",
        context={
            "root_order": str(root_order),
            "error": str(error),
        },
    )


def _is_missing_error(error: OSError) -> bool:
    return getattr(error, "errno", None) in {errno.ENOENT, errno.ENOTDIR}


def _is_within(root: str, path: str) -> bool:
    try:
        return os.path.commonpath([_canonical(root), _canonical(path)]) == _canonical(root)
    except ValueError:
        return False


def _encode_include_calls(calls: list[dict[str, str]]) -> str:
    """Serialize same-line include outcomes deterministically in a context value."""
    return json.dumps(calls, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _contains_include_macro(text: str) -> bool:
    return "`" in text or "$" in text


def _canonical(path: str | os.PathLike[str]) -> str:
    return os.path.realpath(os.path.abspath(os.fspath(path)))


__all__ = [
    "DefinitionNode",
    "ExecutionEvent",
    "ProjectGraph",
    "SourceOccurrence",
    "assert_project_records_complete",
    "build_project_graph",
    "coverage_of_project",
    "trace_project",
]
