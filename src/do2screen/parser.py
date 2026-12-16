"""Parse one Stata source into physical ranges and structural events.

The parser owns lexical statement boundaries and generic variable grammar. The
registry supplies command vocabulary and effects. ``parse_graph`` retains the
legacy depth-first include behavior; project tracing uses ``parse_file`` to
obtain one immutable physical-source record and replays its events separately.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Any

from do2screen import grammar
from do2screen.models import (
    LabelDefinition,
    LineRange,
    ProjectDiagnostic,
    RangeAttribution,
    SourceProvenance,
    UnresolvedBlock,
)
from do2screen.registry import RegistryAdapter, RegistryIncompatibilityError
from do2screen.scanner import decode_source, scan
from do2screen.statements import BraceBlock, Statement, assemble

_Position = tuple[int, int]  # one-based physical line and column
_Claim = tuple[_Position, _Position, str, dict[str, str]]

_MAX_INCLUDE_DEPTH = 64
_UNSUPPORTED_EFFECTS = ("none", "restructures")


@dataclass
class ParsedEvent:
    """One immutable event in physical source order."""

    range: LineRange
    attributions: list[RangeAttribution] = field(default_factory=list)
    unresolved: UnresolvedBlock | None = None
    include_target: str | None = None
    kind: str = "records"
    command: str | None = None
    effect: str | None = None
    parent_variables: list[str] = field(default_factory=list)
    include_source: str | None = None
    input_roles: dict[str, list[str]] = field(default_factory=dict)
    statement_text: str | None = None
    dataset_action: str | None = None
    dataset_file: grammar.DatasetFile | None = None
    mentions: tuple[grammar.Mention, ...] = ()
    loop_body: LineRange | None = None
    keep_columns: tuple[str, ...] = ()
    range_columns: tuple[str, ...] = ()
    label_name: str | None = None
    label_definition: LabelDefinition | None = None
    label_drops: tuple[str, ...] = ()
    row_kind: str | None = None
    conditional_creation: bool = False
    reads_previous_value: bool = True
    renamed_from: dict[str, str] = field(default_factory=dict)
    abbreviation_mode: str | None = None
    clears_columns: bool = False
    name_candidates: dict[str, list[str]] = field(default_factory=dict)

    @property
    def mentioned_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(item.variable for item in self.mentions))


@dataclass
class ParsedFile:
    """All persisted records and replayable events for one physical source."""

    path: str
    provenance: SourceProvenance
    diagnostics: list[ProjectDiagnostic] = field(default_factory=list)
    attributions: list[RangeAttribution] = field(default_factory=list)
    lifecycle: dict[str, list[LineRange]] = field(default_factory=dict)
    parents: dict[str, list[str]] = field(default_factory=dict)
    unresolved: list[UnresolvedBlock] = field(default_factory=list)
    executable_lines: list[int] = field(default_factory=list)
    attributed_lines: set[int] = field(default_factory=set)
    unresolved_lines: set[int] = field(default_factory=set)
    source_lines: list[str] = field(default_factory=list)
    events: list[ParsedEvent] = field(default_factory=list)
    include_calls: list[tuple[Statement, str]] = field(default_factory=list)


@dataclass
class ParsedGraph:
    """Legacy merged graph for a root source and its includes."""

    root_path: str
    files: list[ParsedFile] = field(default_factory=list)
    attributions: list[RangeAttribution] = field(default_factory=list)
    lifecycle: dict[str, list[LineRange]] = field(default_factory=dict)
    parents: dict[str, list[str]] = field(default_factory=dict)
    unresolved: list[UnresolvedBlock] = field(default_factory=list)
    executable_lines: list[int] = field(default_factory=list)
    attributed_lines: set[int] = field(default_factory=set)
    unresolved_lines: set[int] = field(default_factory=set)
    block_comment_unterminated: bool = False
    registry_version: str = "unknown"
    include_labels: bool = False


class Parser:
    """Parse sources against a registry adapter."""

    def __init__(
        self,
        registry: RegistryAdapter,
        *,
        include_labels: bool = False,
        require_source_driver: bool = False,
    ) -> None:
        self.registry = registry
        self.include_labels = include_labels
        self.require_source_driver = require_source_driver
        self._active_paths: set[str] = set()

    def parse_graph(self, root_path: str | os.PathLike[str]) -> ParsedGraph:
        """Parse a root source and its legacy depth-first include graph."""
        self._active_paths = set()
        root = str(root_path)
        graph = ParsedGraph(
            root_path=root,
            include_labels=self.include_labels,
            registry_version=self.registry.version(),
        )
        self._parse_file_into(root, graph, traversal_index=0)
        graph.attributions = _flatten(graph.files, "attributions")
        graph.executable_lines = _flatten(graph.files, "executable_lines")
        graph.attributed_lines = {
            line
            for parsed in graph.files
            for line in parsed.attributed_lines
        }
        graph.unresolved_lines = {
            line
            for parsed in graph.files
            for line in parsed.unresolved_lines
        }
        for parsed in graph.files:
            for variable, ranges in parsed.lifecycle.items():
                graph.lifecycle.setdefault(variable, []).extend(ranges)
            for variable, parents in parsed.parents.items():
                for parent in parents:
                    if parent not in graph.parents.setdefault(variable, []):
                        graph.parents[variable].append(parent)
            graph.unresolved.extend(parsed.unresolved)
        return graph

    def parse_file(self, path: str | os.PathLike[str]) -> ParsedFile:
        """Parse one physical source without traversing include targets."""
        graph = ParsedGraph(root_path=str(path))
        self._active_paths = set()
        return self._parse_file_into(
            str(path), graph, traversal_index=0, recurse_includes=False
        )

    def _parse_file_into(
        self,
        path: str,
        graph: ParsedGraph,
        *,
        traversal_index: int,
        depth: int = 0,
        recurse_includes: bool = True,
    ) -> ParsedFile:
        decoded = decode_source(path)
        scanned = scan(decoded.text)
        statements, brace_blocks, _, used_delimit, unterminated_comment = assemble(
            scanned
        )
        norm_path = os.path.normpath(path)
        canonical = os.path.realpath(norm_path)
        self._active_paths.add(canonical)
        physical_lines = [line.text for line in scanned.lines]
        provenance = SourceProvenance(
            encoding=decoded.encoding,
            path=norm_path,
            line_count=len(physical_lines),
            used_delimit=used_delimit,
            traversal_index=traversal_index,
        )
        parsed = ParsedFile(
            path=norm_path,
            provenance=provenance,
            executable_lines=scanned.executable_line_numbers(),
            source_lines=physical_lines,
        )
        if decoded.encoding not in ("utf-8", "utf-8-sig"):
            message = f"Source decoded as {decoded.encoding}."
            if decoded.replaced:
                message += " Undecodable bytes were replaced with U+FFFD."
            parsed.diagnostics.append(
                ProjectDiagnostic(
                    source=norm_path,
                    code="source_encoding",
                    message=message,
                    context={
                        "encoding": decoded.encoding,
                        "bytes_replaced": "true" if decoded.replaced else "false",
                    },
                )
            )
        graph.files.append(parsed)

        last_line = max(len(physical_lines), 1)
        claims = self._structure_claims(
            statements,
            brace_blocks,
            unterminated_comment,
            (last_line, max(1, len(physical_lines[-1])) if physical_lines else 1),
        )
        if unterminated_comment is not None:
            graph.block_comment_unterminated = True
        covered = [(start, end) for start, end, _, _ in claims]
        for start, end, reason, context in claims:
            members = [s for s in statements if start <= (s.start_line, s.start_column) <= end]
            mentions = [item for s in members for item in self._mentions(s.code)]
            loop_body = None
            if reason == "macro_or_loop" and self.registry.available:
                linked = self._loop_mentions(statements, members)
                if linked:
                    mentions.extend(linked)
                    body = members[1]
                    loop_body = self._line_range(parsed, body.start_line, body.end_line, body)
            self._record_range_unresolved(
                parsed,
                start=start,
                end=end,
                reason=reason,
                context=context,
                mentions=tuple(dict.fromkeys(mentions)),
                loop_body=loop_body,
            )

        include_targets: list[tuple[Statement, str, ParsedEvent]] = []
        for index, statement in enumerate(statements):
            if _statement_overlaps(statement, covered):
                continue
            if statement.band == "directive":
                if any(
                    other is not statement
                    and other.band == "statement"
                    and other.start_line == statement.start_line
                    for other in statements
                ):
                    continue
                self._record_unresolved(
                    parsed,
                    statement,
                    "no_variable_attribution",
                    {"directive": statement.directive or ""},
                )
                continue
            self._classify_statement(parsed, statement, include_targets)
            event = parsed.events[-1]
            if (event.mentions and event.unresolved and not statement.brace_stack
                    and event.unresolved.reason == "no_variable_attribution"
                    and all(m.possible_effect == "read_only" for m in event.mentions)
                    and self._checked_list(statements, index)):
                event.mentions = tuple(
                    replace(m, reference_role="checked_list") for m in event.mentions
                )

        parsed.include_calls = [
            (statement, target) for statement, target, _ in include_targets
        ]
        if recurse_includes:
            self._traverse_includes(
                parsed,
                graph,
                include_targets,
                depth=depth,
            )
        else:
            self._active_paths.discard(canonical)

        _normalize_terminal_records(parsed)
        return parsed

    def _checked_list(self, statements: list[Statement], index: int) -> bool:
        """Recognize direct uses of a literal column list within this source only.

        A count must immediately follow the declaration. Require an indexed
        existence check and a plain selection. Any other use, including a
        reference inside a string or another loop, defeats this evidence.
        """
        declaration = statements[index]
        if index + 1 == len(statements) or '"' in declaration.uncommented:
            return False
        first, args = grammar.split_command(declaration.code)
        names = grammar.literal_list(args)
        if not first or len(names) < 2 or self.registry.command_role(first) != "local_macro":
            return False
        name = names[0]
        ref = f"`{name}'"
        count, tail = grammar.split_command(statements[index + 1].code)
        if not re.fullmatch(rf"[A-Za-z_]\w*\s*:\s*word\s+count\s+{ref}", tail):
            return False
        if (not count or not self.registry.canonical_command(count)
                or tail.partition(":")[0].strip() == name
                or '"' in statements[index + 1].uncommented):
            return False
        if self.registry.command_role(count) != "local_macro":
            return False
        checked = selected = False
        word = re.compile(rf"\b{re.escape(name)}\b")
        for use in statements[index + 2:]:
            text = use.uncommented
            token, args, groups, captured = self._split_command(use.code)
            command = self.registry.canonical_command(token) if token else None
            if command and self._call_is_include(command):
                return False
            # A loop may read a list indirectly by name. A quoted name may
            # also be passed to a program that obtains a local by name.
            if (any(marker in text for marker in ("``", "`=", f'"{name}"'))
                    or re.search(r"\bof\s+\S+\s+[`$]", text)):
                return False
            if ref not in text and not word.search(use.code):
                continue
            if not command or groups or '"' in text or text.count(ref) != 1:
                return False
            if self.registry.is_confirmation(command) and re.fullmatch(
                rf"var(?:iable)?\s+`:word\s+`[A-Za-z_]\w*'\s+of\s+{ref}'\s*,\s*exact", args
            ):
                checked = True
                continue
            role = self.registry.command_role(command)
            if (not captured and not use.brace_stack and args == ref
                    and role in ("keep_listed", "order_columns")):
                selected |= role == "keep_listed"
                continue
            return False
        return checked and selected

    def _mentions(self, code: str, raw: str = "") -> tuple[grammar.Mention, ...]:
        """Exclude command syntax and local declarations from variable positions."""
        if not self.registry.available:
            return grammar.literal_mentions(code)
        try:
            token, args, groups, _ = self._split_command(code)
            if not token:
                return grammar.literal_mentions(code)
            canonical = self.registry.canonical_command(token)
            if canonical:
                if self.registry.command_role(canonical) == "local_macro":
                    # The first argument declares the local itself.
                    return tuple(
                        replace(m, possible_effect="read_only")
                        for m in grammar.literal_mentions(args)
                    )
                if self.registry.is_confirmation(canonical) and args.startswith("variable "):
                    return grammar.literal_mentions(args)
                words = [item.text for item in grammar.tokenize(args)]
                if (self.registry.is_control_flow(token) and len(words) >= 3
                        and words[1] in ("in", "of") and words[-1] == "{"):
                    # The first name is a loop counter, not a column.
                    return grammar.literal_mentions(args) if words[1] == "in" else ()
            grouped = tuple(grammar.Mention(name, "varlist") for name in groups)
            mentions = grammar.literal_mentions(f"{token} {args}")
            if canonical and self.registry.command_role(canonical) == "merge" and raw:
                keys = grammar.unresolved_merge_keys(raw, token)
                mentions = tuple(
                    replace(m, reference_role="merge_key") if m.variable in keys else m
                    for m in mentions
                )
            if canonical and args.startswith("(") and self.registry.variable_effect(
                canonical
            ) == "restructures":
                targets = grammar.statistic_list_mentions(args)
                if targets:
                    mentions = targets + tuple(m for m in mentions if m.kind != "varlist")
            return grouped + mentions
        except RegistryIncompatibilityError:
            return grammar.literal_mentions(code)

    def _loop_mentions(
        self, statements: list[Statement], members: list[Statement]
    ) -> list[grammar.Mention]:
        """Link a simple list loop without expanding or executing its body."""
        if len(members) != 3 or members[-1].code != "}":
            return []
        header, body, _ = members
        words = [item.text for item in grammar.tokenize(header.code)]
        if (header.brace_stack or len(words) not in (5, 6) or words[-1] != "{"
                or not self.registry.is_control_flow(words[0]) or '"' in header.uncommented):
            return []
        if len(words) == 5 and words[2] == "in":
            list_reference = words[3]
        elif len(words) == 6 and words[2] == "of" and words[4].isidentifier():
            # The list type selects an existing local without expanding its name.
            kind = self.registry.canonical_command(words[3])
            if not kind or self.registry.command_role(kind) != "local_macro":
                return []
            list_reference = f"`{words[4]}'"
        else:
            return []
        # Only trust adjacent, unconditional declarations. Another instruction,
        # including a source call, could have replaced the local.
        index = statements.index(header)
        names = []
        for declaration in reversed(statements[:index]):
            token, arguments = grammar.split_command(declaration.code)
            command = self.registry.canonical_command(token) if token else None
            if not command or self.registry.command_role(command) != "local_macro":
                break
            parts = grammar.literal_list(arguments)
            if declaration.brace_stack or not parts or '"' in declaration.uncommented:
                break
            if list_reference == f"`{parts[0]}'":
                names = parts[1:]
                break
        if not names:
            return []
        token, args, _, _ = self._split_command(body.code)
        canonical = self.registry.canonical_command(token) if token else None
        if canonical is None:
            return []
        iterator = f"`{words[1]}'"
        arguments = grammar.tokenize(args)
        if not arguments:
            return []
        conditions = ()
        if (self.registry.variable_effect(canonical) == "modifies"
                and arguments[0].text == iterator):
            # Examine the assignment tail only. A composite target or any
            # other macro makes the effect indeterminate.
            if len(arguments) < 2 or arguments[1].text != "=":
                return []
            if any(grammar.is_macro(t.text) and t.text != iterator for t in arguments[2:]):
                return []
            effect = "modified"
            conditions = tuple(grammar.analyze(args).qualifier_sources)
        elif (self.registry.is_confirmation(canonical)
              and args.split() == ["variable", iterator]):
            effect = "read_only"
        else:
            return []
        return [
            grammar.Mention(name, "loop", possible_effect=effect, conditions=conditions)
            for name in names
        ]

    def _structure_claims(
        self,
        statements: list[Statement],
        brace_blocks: list[BraceBlock],
        unterminated_comment: int | None,
        last: _Position,
    ) -> list[_Claim]:
        # Adjacent statements may share either edge of a semicolon-delimited block.
        claims: list[_Claim] = []
        for block in brace_blocks:
            start = (block.start_line, block.start_column)
            if block.end_line is None or block.end_column is None:
                claims.append((start, last, "unterminated_structure", {"structure": "brace_block"}))
                continue
            end = (block.end_line, block.end_column)
            if any(
                start <= (s.start_line, s.start_column) <= end and self._contains_macro(s.code)
                for s in statements
            ):
                context = {"enclosing_block": f"{block.start_line}-{block.end_line}"}
                claims.append((start, end, "macro_or_loop", context))
        if unterminated_comment is not None:
            claims.append((
                (unterminated_comment, 1), last,
                "unterminated_structure", {"structure": "block_comment"},
            ))
        return _merge_claims(claims)

    def _traverse_includes(
        self,
        parsed: ParsedFile,
        graph: ParsedGraph,
        include_targets: list[tuple[Statement, str, ParsedEvent]],
        *,
        depth: int,
    ) -> None:
        base_dir = os.path.dirname(parsed.path)
        for statement, target, event in include_targets:
            if not target or self._contains_include_macro(target):
                self._record_unresolved(
                    parsed,
                    statement,
                    "unresolved_include",
                    {"target": target, "reason": "macro_or_missing"},
                )
                continue
            child_path = self._resolve_path(target, base_dir)
            child_canonical = os.path.realpath(child_path)
            if child_canonical in self._active_paths:
                self._record_unresolved(
                    parsed,
                    statement,
                    "unresolved_include",
                    {"target": target, "reason": "cycle_or_repeat"},
                )
                continue
            if not os.path.isfile(child_path):
                self._record_unresolved(
                    parsed,
                    statement,
                    "unresolved_include",
                    {"target": target, "reason": "missing"},
                )
                continue
            if depth >= _MAX_INCLUDE_DEPTH:
                self._record_unresolved(
                    parsed,
                    statement,
                    "unresolved_include",
                    {"target": target, "reason": "depth_exceeded"},
                )
                continue
            self._record_unresolved(
                parsed,
                statement,
                "no_variable_attribution",
                {"include": target, "resolved": "true"},
            )
            event.include_source = os.path.realpath(child_path)
            self._parse_file_into(
                child_path,
                graph,
                traversal_index=len(graph.files),
                depth=depth + 1,
            )

    def _classify_statement(
        self,
        parsed: ParsedFile,
        statement: Statement,
        include_targets: list[tuple[Statement, str, ParsedEvent]],
    ) -> None:
        if not self.registry.available:
            self._record_unresolved(
                parsed,
                statement,
                "unknown_command",
                {"registry": "unavailable", "registry_error": self.registry.describe_issue()},
            )
            return
        try:
            command_token, rest, groups, captured = self._split_command(statement.code)
            if command_token is None:
                self._record_unresolved(
                    parsed,
                    statement,
                    "macro_or_loop"
                    if self._contains_macro(statement.code)
                    else "unsupported_syntax",
                    {"reason": "unresolved_command_or_prefix"},
                )
                return
            canonical = self.registry.canonical_command(command_token)
        except RegistryIncompatibilityError as exc:
            self._record_unresolved(
                parsed,
                statement,
                "unknown_command",
                {"registry_error": str(exc)[:200]},
            )
            return
        if canonical is None:
            self._record_unresolved(
                parsed,
                statement,
                "unknown_command",
                {"token": command_token},
            )
            return

        if self._call_is_include(canonical):
            target = self._include_path(statement) or ""
            event = ParsedEvent(
                range=self._line_range(
                    parsed,
                    statement.start_line,
                    statement.end_line,
                    statement,
                ),
                include_target=target,
                kind="include",
            )
            include_targets.append((statement, target, event))
            parsed.events.append(event)
            return

        try:
            effect = self.registry.variable_effect(canonical)
            role = self.registry.command_role(canonical)
        except RegistryIncompatibilityError as exc:
            self._record_unresolved(
                parsed,
                statement,
                "unsupported_effect",
                {"registry_error": str(exc)[:200]},
            )
            return

        if role == "session_setting" and re.fullmatch(r"obs\s+[0-9]+", rest.strip()):
            self._record_unresolved(
                parsed, statement, "no_variable_attribution", {"command": canonical},
                mentions_variables=False,
            )
            return
        if role == "session_setting" and rest.split()[:1] == ["varabbrev"]:
            words = rest.split()
            mode = "unknown"
            if (len(words) == 2 and words[1] in ("on", "off")
                    and not captured and not statement.brace_stack):
                mode = words[1]
            self._record_unresolved(
                parsed, statement, "no_variable_attribution", {"command": canonical},
                mentions_variables=False, abbreviation_mode=mode,
            )
            return
        file_ref = (
            grammar.dataset_file(statement.uncommented, command_token, role) if role else None
        )
        action = _dataset_action(role, rest)
        if action == "save_data" and statement.brace_stack:
            # The enclosing block may never execute. Its save cannot establish a snapshot.
            action = "invalidate_saved_paths"
        if action is not None:
            self._record_unresolved(
                parsed,
                statement,
                "no_variable_attribution" if role == "drop_listed" else "unsupported_effect",
                {"command": canonical, "effect": effect},
                dataset_action=action,
                dataset_file=file_ref,
                clears_columns=(
                    action == "replace" and role in ("clear_data", "drop_listed")
                    and not captured and not statement.brace_stack
                    and self.registry.supports_session_settings()
                ),
            )
            return
        if file_ref and file_ref.legacy_keys:
            shape = grammar.Shape(
                "restructure", targets=["_merge"], sources=list(file_ref.legacy_keys)
            )
        elif role in grammar.STATISTIC_ROLES or role in grammar.OUTPUT_ROLES:
            # The scanner masks strings. A quoted argument must not disappear
            # and leave an apparently valid list of unquoted inputs.
            if '"' in statement.uncommented:
                shape = grammar.Shape("unsupported")
            else:
                shape = grammar.statistic_shape(rest, role)
                # The command validates both new names before creating either.
                # A captured failure can leave both names unchanged.
                if captured and len(shape.targets) > 1:
                    shape = grammar.Shape("unsupported")
        elif role == "sort_rows" and '"' in statement.uncommented:
            shape = grammar.Shape("unsupported")
        elif role in grammar.READ_ROLES:
            shape = grammar.read_shape(rest, role)
        elif effect == "labels":
            shape = grammar.label_shape(rest)
        else:
            shape = grammar.analyze(rest)
        row_kind = None
        dynamic_merge = role == "merge" and file_ref is not None and file_ref.path is None
        if role == "merge" and shape.kind == "restructure":
            file_ref = file_ref or grammar.merge_options(rest, shape.sources)
            if file_ref and file_ref.kept_rows:
                row_kind = f"{canonical} keep({' '.join(file_ref.kept_rows)})"
        if shape.has_macro or self._contains_macro(statement.code):
            self._record_unresolved(
                parsed,
                statement,
                "macro_or_loop",
                {"enclosing_block": "none"},
                row_kind=row_kind,
                dataset_action="merge_data" if dynamic_merge and not captured else None,
                dataset_file=file_ref if dynamic_merge and not captured else None,
            )
            return
        renamed_from = {}
        if role == "paired_rename" and effect == "renames" and not captured:
            # Quoted text is masked in rest. Reject it before checking list lengths.
            if '"' not in statement.uncommented:
                renamed_from = grammar.paired_rename(rest)
        if role == "user_written_unmodeled" or (role == "paired_rename" and not renamed_from):
            self._record_unresolved(
                parsed, statement, "unsupported_effect",
                {"command": canonical, "effect": effect, "origin": "user_written"},
            )
            return
        if role == "label_names" or (role == "local_macro" and shape.literal_varlist):
            self._record_unresolved(
                parsed, statement, "no_variable_attribution", {"command": canonical},
                mentions_variables=role == "local_macro",
            )
            return
        if role not in grammar.READ_ROLES and effect in _UNSUPPORTED_EFFECTS and not (
            effect == "restructures" and role == "merge" and shape.kind == "restructure"
        ):
            self._record_unresolved(
                parsed,
                statement,
                "unsupported_effect",
                {"command": canonical, "effect": effect},
            )
            return

        if effect == "renames" and not renamed_from:
            renamed_from = grammar.rename_pairs(rest)
        columns = grammar.keep_columns(rest) if role == "keep_listed" else ()
        ranges = grammar.range_columns(rest) if role == "keep_listed" and not columns else ()
        if ranges:
            # The listed names are retained. We cannot infer which other columns
            # survive, so leave the selection unresolved without pruning bindings.
            self._record_unresolved(
                parsed, statement, "unsupported_syntax",
                {"command": canonical, "reason": "unknown_column_order"},
                range_columns=ranges,
                mentions_variables=False,
            )
            return
        if columns:
            if captured and "_all" not in columns:
                # A missing column or unmatched pattern can cancel the whole selection.
                self._record_unresolved(
                    parsed, statement, "unsupported_syntax",
                    {"command": canonical, "reason": "conditional_column_selection"},
                    mentions_variables=False,
                )
                return
            literals = [
                name for name in columns if name != "_all" and "*" not in name and "?" not in name
            ]
            dispositions = ([], literals)
        elif renamed_from:
            dispositions = (_pairs(list(renamed_from), "created"), list(renamed_from.values()))
        else:
            dispositions = self._apply_effect(effect, shape, role)
        if dispositions is None:
            self._record_unresolved(
                parsed,
                statement,
                "unsupported_syntax",
                {"command": canonical, "effect": effect, "shape": shape.kind},
            )
            return
        targets, sources = dispositions
        if captured and (len(renamed_from) > 1 or (
            len(targets) > 1 and all(kind == "dropped" for _, kind in targets)
        )):
            # A missing source or a name collision can cancel the entire operation.
            self._record_unresolved(
                parsed, statement, "unsupported_syntax",
                {"command": canonical, "reason": "conditional_column_change"},
            )
            return
        input_roles: dict[str, list[str]] = {}
        for input_role, names in (
            ("formula", sources),
            ("condition", shape.qualifier_sources),
            ("group", groups + shape.group_sources),
        ):
            for name in names:
                roles = input_roles.setdefault(name, [])
                if input_role not in roles:
                    roles.append(input_role)
        if role in ("keep_listed", "drop_listed") and shape.restricted:
            qualifier = grammar.tokenize(rest)[0].text
            if qualifier in ("if", "in"):
                row_kind = f"{canonical} {qualifier}"
        if not targets and not input_roles:
            self._record_unresolved(
                parsed,
                statement,
                "no_variable_attribution",
                {"command": canonical},
                label_name=shape.label_name,
                label_drops=shape.label_drops,
                mentions_variables=not columns and shape.kind not in ("read", "label_definition"),
                keep_columns=columns,
                row_kind=row_kind,
                dataset_action="merge_data" if role == "merge" and file_ref else None,
                dataset_file=file_ref,
            )
            return
        self._apply_attribution(
            parsed,
            statement,
            targets,
            input_roles,
            dataset_file=file_ref,
            label_name=shape.label_name,
            keep_columns=columns,
            row_kind=row_kind,
            dataset_action="merge_data" if role == "merge" and file_ref else None,
            conditional_creation=captured and (effect == "creates" or bool(renamed_from)),
            renamed_from=renamed_from,
            reads_previous_value=shape.kind != "assignment" or shape.restricted,
            command=canonical,
            effect=effect,
        )

    def _apply_effect(
        self,
        effect: str,
        shape: grammar.Shape,
        role: str | None,
    ) -> tuple[list[tuple[str, str]], list[str]] | None:
        """Map a registry effect and a generic grammar shape to records."""
        if role in grammar.READ_ROLES:
            return ([], shape.sources) if shape.kind == "read" else None
        if effect == "creates":
            if shape.kind == "assignment":
                return _pairs(shape.targets, "created"), shape.sources
            if shape.kind == "gen_option":
                if self._option_has_effect(shape.option_name, "creates"):
                    return _pairs(shape.targets, "created"), shape.sources
                return None
            return None
        if effect == "modifies":
            if shape.kind == "assignment":
                return _pairs(shape.targets, "modified"), shape.sources
            if shape.kind == "mapping":
                if shape.generated_targets and self._option_has_effect(
                    shape.option_name, "creates"
                ):
                    return _pairs(shape.generated_targets, "created"), shape.targets
                return _pairs(shape.targets, "modified"), []
            if shape.kind == "varlist":
                return _pairs(shape.targets, "modified"), []
            return None
        if effect == "removes":
            if role == "keep_listed" and shape.literal_varlist:
                return [], shape.targets
            if role == "drop_listed":
                if shape.kind == "varlist" and shape.literal_varlist:
                    return _pairs(shape.targets, "dropped"), []
                if shape.kind == "none":
                    return [], []
            return None
        if effect == "labels":
            if shape.kind == "label" and shape.targets:
                return _pairs(shape.targets, "labelled"), shape.sources
            if shape.kind in ("label_definition", "read"):
                return ([], [])
            return None
        if effect == "restructures":
            if shape.kind == "restructure":
                return _pairs(shape.targets, "created"), shape.sources if shape.targets else []
            return None
        return None

    def _option_has_effect(self, option: str | None, effect: str) -> bool:
        """Resolve a structural option through the upstream registry."""
        if option is None:
            return False
        try:
            canonical = self.registry.canonical_command(option)
            return (
                canonical is not None
                and self.registry.variable_effect(canonical) == effect
            )
        except RegistryIncompatibilityError:
            return False

    def _apply_attribution(
        self,
        parsed: ParsedFile,
        statement: Statement,
        targets: list[tuple[str, str]],
        input_roles: dict[str, list[str]],
        *,
        label_name: str | None,
        row_kind: str | None,
        keep_columns: tuple[str, ...],
        conditional_creation: bool,
        renamed_from: dict[str, str],
        reads_previous_value: bool,
        dataset_action: str | None,
        dataset_file: grammar.DatasetFile | None,
        command: str,
        effect: str,
    ) -> None:
        line_range = self._line_range(
            parsed,
            statement.start_line,
            statement.end_line,
            statement,
        )
        event_attributions: list[RangeAttribution] = []
        for variable, kind in targets:
            attribution = RangeAttribution(
                range=line_range,
                variable=variable,
                kind=kind,
            )
            parsed.attributions.append(attribution)
            event_attributions.append(attribution)
            parsed.attributed_lines.update(
                range(statement.start_line, statement.end_line + 1)
            )
            if kind != "labelled" or self.include_labels:
                parsed.lifecycle.setdefault(variable, []).append(line_range)
            for source, roles in input_roles.items():
                if renamed_from and source != renamed_from[variable] and roles == ["formula"]:
                    continue
                if source not in parsed.parents.setdefault(variable, []):
                    parsed.parents[variable].append(source)
        for source in input_roles:
            attribution = RangeAttribution(
                range=line_range,
                variable=source,
                kind="referenced",
            )
            parsed.attributions.append(attribution)
            event_attributions.append(attribution)
            parsed.attributed_lines.update(
                range(statement.start_line, statement.end_line + 1)
            )
        parsed.events.append(
            ParsedEvent(
                range=line_range,
                attributions=event_attributions,
                kind="records",
                command=command,
                effect=effect,
                parent_variables=list(input_roles),
                input_roles=input_roles,
                statement_text=_statement_text(line_range),
                keep_columns=keep_columns,
                label_name=label_name,
                row_kind=row_kind,
                conditional_creation=conditional_creation,
                reads_previous_value=reads_previous_value,
                renamed_from=renamed_from,
                dataset_action=dataset_action,
                dataset_file=dataset_file,
            )
        )

    def _call_is_include(self, canonical: str) -> bool:
        if self.require_source_driver:
            return self.registry.is_include(canonical)
        try:
            return self.registry.is_include(canonical)
        except RegistryIncompatibilityError:
            return False

    def _include_path(self, statement: Statement) -> str | None:
        """Extract a quoted or unquoted include target from one statement."""
        text = statement.raw
        index = 0
        in_block_comment = False
        in_line_comment = False
        while index < len(text):
            if in_line_comment:
                break
            if in_block_comment:
                if text[index : index + 2] == "*/":
                    in_block_comment = False
                    index += 2
                else:
                    index += 1
                continue
            if text[index : index + 2] == "/*":
                in_block_comment = True
                index += 2
                continue
            if text[index : index + 2] == "//":
                in_line_comment = True
                break
            if text[index : index + 2] == '`"':
                close = text.find("\"'", index + 2)
                if close >= 0:
                    return text[index + 2 : close]
                return text[index + 2 :]
            if text[index] == '"':
                close = text.find('"', index + 1)
                if close >= 0:
                    return text[index + 1 : close]
                return text[index + 1 :]
            index += 1
        _, rest, _, _ = self._split_command(statement.code)
        if rest.strip():
            return rest.strip().split(None, 1)[0].rstrip(",")
        return None

    def _split_command(self, code: str) -> tuple[str | None, str, list[str], bool]:
        """Remove registry prefixes while retaining variables that define groups."""
        tokens = grammar.tokenize(code)
        groups: list[str] = []
        captured = False
        index = 0
        while index < len(tokens):
            token = tokens[index].text
            if token == ":":
                index += 1
                continue
            if not self.registry.is_prefix(token):
                break
            index += 1
            if self.registry.suppresses_errors(token):
                captured = True
            if self.registry.command_role(token) == "group_prefix":
                colon = next((i for i in range(index, len(tokens)) if tokens[i].text == ":"), None)
                if colon is None:
                    return None, "", [], False
                grouping_names = grammar.grouping_variables(tokens[index:colon])
                if grouping_names is None:
                    return None, "", [], False
                groups.extend(grouping_names)
                index = colon + 1
        if index >= len(tokens):
            return None, "", [], False
        return tokens[index].text, code[tokens[index].end :].lstrip(), groups, captured

    def _record_unresolved(
        self,
        parsed: ParsedFile,
        statement: Statement,
        reason: str,
        context: dict[str, str],
        *,
        dataset_action: str | None = None,
        mentions_variables: bool = True,
        label_name: str | None = None,
        label_drops: tuple[str, ...] = (),
        keep_columns: tuple[str, ...] = (),
        range_columns: tuple[str, ...] = (),
        row_kind: str | None = None,
        dataset_file: grammar.DatasetFile | None = None,
        abbreviation_mode: str | None = None,
        clears_columns: bool = False,
    ) -> None:
        line_range = self._line_range(
            parsed,
            statement.start_line,
            statement.end_line,
            statement,
        )
        block = UnresolvedBlock(
            range=line_range,
            reason=reason,  # type: ignore[arg-type]
            context=context,
            statement=_statement_text(line_range),
        )
        mentions = ()
        # A modeled import list limits the file evidence. It is not a second
        # unknown calculation. Retain literal keys in unresolved macro syntax.
        if (mentions_variables and (not dataset_action or reason == "macro_or_loop")
                and reason != "unresolved_include" and "include" not in context):
            mentions = self._mentions(statement.code, statement.uncommented)
        parsed.unresolved.append(block)
        parsed.unresolved_lines.update(
            range(statement.start_line, statement.end_line + 1)
        )
        parsed.events.append(
            ParsedEvent(
                range=line_range,
                unresolved=block,
                kind="unresolved",
                dataset_action=dataset_action,
                dataset_file=dataset_file,
                abbreviation_mode=abbreviation_mode,
                clears_columns=clears_columns,
                keep_columns=keep_columns,
                range_columns=range_columns,
                row_kind=row_kind,
                label_name=label_name,
                label_drops=label_drops,
                label_definition=(
                    _label_definition(statement, line_range) if label_name else None
                ),
                mentions=mentions,
                statement_text=_statement_text(line_range),
            )
        )

    def _record_range_unresolved(
        self,
        parsed: ParsedFile,
        *,
        start: _Position,
        end: _Position,
        reason: str,
        context: dict[str, str],
        statement: str | None = None,
        mentions: tuple[grammar.Mention, ...] = (),
        loop_body: LineRange | None = None,
    ) -> None:
        start_line, start_column = start
        end_line, end_column = end
        line_range = self._line_range(parsed, start_line, end_line).model_copy(
            update={"start_column": start_column, "end_column": end_column}
        )
        block = UnresolvedBlock(
            range=line_range,
            reason=reason,  # type: ignore[arg-type]
            context=context,
            statement=statement,
        )
        parsed.unresolved.append(block)
        parsed.unresolved_lines.update(range(start_line, end_line + 1))
        parsed.events.append(
            ParsedEvent(
                range=line_range,
                unresolved=block,
                kind="unresolved",
                mentions=mentions,
                loop_body=loop_body,
            )
        )

    def _line_range(
        self,
        parsed: ParsedFile,
        start_line: int,
        end_line: int,
        statement: Statement | None = None,
    ) -> LineRange:
        return LineRange(
            source=parsed.path,
            start_line=start_line,
            end_line=end_line,
            comment_start_line=(statement.comment_start_line if statement else None),
            comment_end_line=(statement.comment_end_line if statement else None),
            source_lines=_source_slice(parsed.source_lines, start_line, end_line),
            start_column=statement.start_column if statement else None,
            end_column=statement.end_column if statement else None,
        )

    @staticmethod
    def _contains_macro(text: str) -> bool:
        return any(character in text for character in ("`", "$", "'"))

    @staticmethod
    def _contains_include_macro(text: str) -> bool:
        return "`" in text or "$" in text

    @staticmethod
    def _resolve_path(target: str, base_dir: str) -> str:
        return target if os.path.isabs(target) else os.path.join(base_dir, target)


def _pairs(items: list[str], kind: str) -> list[tuple[str, str]]:
    return [(item, kind) for item in items]


def _label_definition(statement: Statement, location: LineRange) -> LabelDefinition:
    """Read literal code/text pairs using the scanner to exclude commented text."""
    mode, pairs = grammar.label_entries(statement.uncommented)
    return LabelDefinition(range=location, mode=mode, pairs=pairs)


def _dataset_action(role: str | None, rest: str) -> str | None:
    if role in ("save_data", "append_data", "invalidate_saved_paths"):
        return role
    if role == "drop_listed" and rest.strip() == "_all":
        return "replace"
    if role == "collection_loader" and grammar.collection_replaces_data(rest):
        return "open_data"
    if role == "replace_data":
        return "open_data"
    if role == "clear_data" and rest.strip() in ("", "all"):
        return "replace"
    if role == "preserve_data" and not rest.strip():
        return "preserve"
    if role == "restore_data":
        return {"": "restore", ", not": "discard", ", preserve": "restore_preserve"}.get(
            rest.replace(",", ", ").strip().replace("  ", " "), "replace"
        )
    return None


def _statement_text(line_range: LineRange) -> str:
    lines = line_range.source_lines.copy()
    if not lines:
        return ""
    if line_range.end_column is not None:
        lines[-1] = lines[-1][: line_range.end_column]
    if line_range.start_column is not None:
        lines[0] = lines[0][line_range.start_column - 1 :]
    return "\n".join(lines)


def _statement_overlaps(
    statement: Statement,
    intervals: list[tuple[_Position, _Position]],
) -> bool:
    return any(
        (statement.start_line, statement.start_column) <= end
        and (statement.end_line, statement.end_column) >= start
        for start, end in intervals
    )


def _merge_claims(
    claims: list[_Claim]
) -> list[_Claim]:
    merged: list[_Claim] = []
    for claim in sorted(claims, key=lambda value: (value[0], value[1])):
        if not merged or claim[0] > merged[-1][1]:
            merged.append(claim)
            continue
        start, end, reason, context = merged[-1]
        merged[-1] = (start, max(end, claim[1]), reason, context)
    return merged


def _source_slice(source_lines: list[str], start_line: int, end_line: int) -> list[str]:
    if start_line < 1 or end_line < start_line:
        return []
    return list(source_lines[start_line - 1 : end_line])


def _range_slice(line_range: LineRange, start_line: int, end_line: int) -> LineRange:
    offset = start_line - line_range.start_line
    return LineRange(
        source=line_range.source,
        start_line=start_line,
        end_line=end_line,
        comment_start_line=(
            line_range.comment_start_line if start_line == line_range.start_line else None
        ),
        comment_end_line=(
            line_range.comment_end_line if start_line == line_range.start_line else None
        ),
        start_column=line_range.start_column if start_line == line_range.start_line else None,
        end_column=line_range.end_column if end_line == line_range.end_line else None,
        source_lines=line_range.source_lines[offset : offset + end_line - start_line + 1],
    )


def _intervals(
    start_line: int,
    end_line: int,
    blocked: set[int],
) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    start: int | None = None
    for line in range(start_line, end_line + 1):
        if line in blocked:
            if start is not None:
                result.append((start, line - 1))
                start = None
        elif start is None:
            start = line
    if start is not None:
        result.append((start, end_line))
    return result


def _normalize_terminal_records(parsed: ParsedFile) -> None:
    """Give uncertain statements ownership of their physical lines in the inventory.

    Events retain the complete, column-qualified statements for tracing. Only
    the physical-line inventory is clipped when an independent statement on a
    shared line is uncertain. An include contributes a terminal block during
    traversal, which can occur later when a project replays this source.
    """
    parsed.unresolved_lines = {
        line
        for block in parsed.unresolved
        for line in range(block.range.start_line, block.range.end_line + 1)
    }
    uncertain_lines = parsed.unresolved_lines | {
        line
        for statement, _ in parsed.include_calls
        for line in range(statement.start_line, statement.end_line + 1)
    }
    if not uncertain_lines.intersection(parsed.attributed_lines):
        return

    inventory = []
    for attribution in parsed.attributions:
        location = attribution.range
        for start, end in _intervals(location.start_line, location.end_line, uncertain_lines):
            if start == location.start_line and end == location.end_line:
                inventory.append(attribution)
            else:
                inventory.append(
                    attribution.model_copy(update={"range": _range_slice(location, start, end)})
                )
    parsed.attributions = inventory
    parsed.attributed_lines.difference_update(uncertain_lines)


def _flatten(files: list[ParsedFile], attribute: str) -> list[Any]:
    result: list[Any] = []
    for parsed in files:
        result.extend(getattr(parsed, attribute))
    return result
