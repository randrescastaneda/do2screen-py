"""Command-agnostic structural grammar and variable-token extraction.

The registry answers *what a word is* (command, prefix, effect). This module
answers *what the shape of the text is*: where a statement starts and ends is
already resolved by ``do2screen.statements``; here we extract, from the
code-only text of a statement, which variable tokens are affected (targets)
and which are input dependencies (sources), independent of the command name.

All string and comment content is already removed from ``code`` by the scanner
and statement assembler, so tokens inside strings never appear here. The
grammar implements the generic shapes described in the plan: assignment,
``gen(identifier)`` option, ordered varlist pairs, plain varlists, label
targets, and drop/remove varlists. It excludes numeric literals, function
names in call position, qualifiers (``if``/``in``), system names, and
factor/time-series prefixes, and it normalizes factor/time-series prefixes on
the variables it keeps.

No Stata command names live here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

# -- tokenization -----------------------------------------------------------

_SINGLE_SEPARATORS = set("(){}[],")
_OPERATORS = set("+-*/^")
_COMPARISON = set("=<>!&|~?:")


@dataclass(frozen=True)
class Token:
    """One lexical token of a statement's code-only text."""

    text: str
    start: int
    end: int


def tokenize(code: str) -> list[Token]:
    """Split code-only statement text into tokens.

    Runs of identifier characters (letters, digits, ``_``, ``#``, ``.``,
    ``$``, ``'``, backtick) form single tokens so factor/time-series prefixes
    (``i.var``, ``L.var``) and macro references (``v`x'``, ``$g``) stay whole.
    """
    tokens: list[Token] = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if ch.isspace():
            i += 1
            continue
        if ch in _SINGLE_SEPARATORS:
            tokens.append(Token(ch, i, i + 1))
            i += 1
            continue
        if ch in _OPERATORS:
            tokens.append(Token(ch, i, i + 1))
            i += 1
            continue
        if ch in _COMPARISON:
            two = code[i : i + 2]
            if two in ("==", "!=", "<=", ">=", "&&", "||"):
                tokens.append(Token(two, i, i + 2))
                i += 2
                continue
            tokens.append(Token(ch, i, i + 1))
            i += 1
            continue
        j = i
        while (
            j < n
            and code[j] not in _SINGLE_SEPARATORS
            and code[j] not in _OPERATORS
            and code[j] not in _COMPARISON
            and not code[j].isspace()
        ):
            j += 1
        tokens.append(Token(code[i:j], i, j))
        i = j
    return tokens


# -- token classification ---------------------------------------------------

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NUMERIC_RE = re.compile(
    r"^(?:[+-]?[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?|\.+)$"
)
_TIME_SERIES_RE = re.compile(r"^[LDSPFbsld][0-9]{0,2}\.")
_FACTOR_RE = re.compile(
    r"^(?:(?:ib|i|c|n|o|fp|s|fc|xi)(?:\([^)]*\)|[0-9]{0,3})?\.)"
)

# These are Stata system names rather than dataset variables. Other
# underscore-prefixed names, including ``_merge``, are valid variables.
_SYSTEM_NAMES = frozenset({"_n", "_N", "_all", "_pi", "_rc", "_b", "_se", "all"})

_OPERATOR_TEXT = set(_OPERATORS) | set("(){}[],#") | {
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
}


def is_numeric(token: str) -> bool:
    return bool(_NUMERIC_RE.match(token))


def is_macro(token: str) -> bool:
    """True when the token is or contains a macro reference."""
    return any(ch in token for ch in ("`", "$", "'"))


def _strip_time_series(token: str) -> str:
    while True:
        m = _TIME_SERIES_RE.match(token)
        if not m:
            return token
        token = token[m.end() :]


def _strip_factor(token: str) -> str:
    while True:
        m = _FACTOR_RE.match(token)
        if not m:
            return token
        token = token[m.end() :]


def normalize_vars(token: str) -> list[str]:
    """Return the underlying variable names of a token, or ``[]``.

    Strips time-series and factor-variable prefixes, splits ``#``
    interactions, and keeps only tokens that look like Stata variable names.
    """
    t = _strip_time_series(token)
    t = _strip_factor(t)
    results: list[str] = []
    for part in t.split("#"):
        p = _strip_time_series(part)
        p = _strip_factor(p)
        if _IDENT_RE.match(p) and p not in _SYSTEM_NAMES:
            results.append(p)
    return results


# -- shapes ---------------------------------------------------------------

@dataclass
class Shape:
    """Structural shape of a statement's code (after the command token).

    Attributes:
        kind: One of ``"assignment"``, ``"gen_option"``, ``"mapping"``,
            ``"label"``, ``"varlist"``, ``"macro"``, or ``"none"``.
        targets: Affected (output) variable tokens, normalized.
        sources: Input dependency variable tokens, normalized, first-seen order.
        generated_targets: Variable named by a single-variable option call,
            when the surrounding syntax also has a primary target.
        option_name: Structural option token, when one exists.
        qualifier_sources: Variables used in a top-level ``if``/``in``
            qualifier. They remain separate from expression sources so the
            legacy grammar contract does not turn qualifiers into parents.
        has_macro: True when any macro reference appears in the statement.
    """

    kind: str
    targets: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    generated_targets: list[str] = field(default_factory=list)
    option_name: str | None = None
    qualifier_sources: list[str] = field(default_factory=list)
    has_macro: bool = False
    group_sources: list[str] = field(default_factory=list)
    restricted: bool = False
    literal_varlist: bool = False
    label_name: str | None = None
    label_drops: tuple[str, ...] = ()


def rename_pairs(code: str) -> dict[str, str]:
    """Map each new literal name to its old name. Unknown forms return no pairs."""
    tokens = [token.text for token in tokenize(code)]
    if len(tokens) == 2:
        old, new = tokens[:1], tokens[1:]
    elif tokens[:1] == ["("] and tokens[-1:] == [")"] and ")" in tokens[1:-1]:
        end = tokens.index(")")
        if tokens[end + 1:end + 2] != ["("]:
            return {}
        old, new = tokens[1:end], tokens[end + 2:-1]
    else:
        return {}
    return _literal_pairs(old, new)


def paired_rename(code: str) -> dict[str, str]:
    """Match two explicit lists separated by one slash, in either direction."""
    parts = re.split(r"[/\\]", code)
    if len(parts) != 2:
        return {}
    return _literal_pairs(parts[0].split(), parts[1].split())


def _literal_pairs(old: list[str], new: list[str]) -> dict[str, str]:
    if not old or len(old) != len(new) or len(set(old)) != len(old) or len(set(new)) != len(new):
        return {}
    if any(
        len(name) > 32 or not _IDENT_RE.fullmatch(name) or name in _SYSTEM_NAMES
        for name in old + new
    ):
        return {}
    return dict(zip(new, old))


def _qualifier_start(tokens: list[Token]) -> int:
    """Index of the first top-level ``if``/``in`` qualifier, or len(tokens)."""
    paren = 0
    bracket = 0
    finish = len(tokens)
    for idx, tok in enumerate(tokens):
        if tok.text == "(":
            paren += 1
        elif tok.text == ")":
            paren = max(0, paren - 1)
        elif tok.text == "[":
            bracket += 1
        elif tok.text == "]":
            bracket = max(0, bracket - 1)
        if paren == 0 and bracket == 0 and tok.text in ("if", "in"):
            return idx
    return finish


def _top_level_assign(tokens: list[Token]) -> int:
    """Index of the top-level single ``=`` assignment operator, or -1."""
    paren = 0
    bracket = 0
    brace = 0
    for idx, tok in enumerate(tokens):
        if tok.text == "(":
            paren += 1
        elif tok.text == ")":
            paren = max(0, paren - 1)
        elif tok.text == "[":
            bracket += 1
        elif tok.text == "]":
            bracket = max(0, bracket - 1)
        elif tok.text == "{":
            brace += 1
        elif tok.text == "}":
            brace = max(0, brace - 1)
        if paren == 0 and bracket == 0 and brace == 0 and tok.text == "=":
            return idx
    return -1


def _variable_like_sequence(tokens: list[Token], stop: int) -> list[str]:
    """Variable-like tokens in ``tokens[:stop]``, in first-seen order.

    Excludes function names in call position (identifier followed by ``(``),
    numeric literals, system names (leading ``_``), and macro tokens.
    """
    seen: list[str] = []
    used: set[str] = set()
    for idx, tok in enumerate(tokens[:stop]):
        text = tok.text
        if text in _OPERATOR_TEXT or is_numeric(text) or text == ".":
            continue
        if idx + 1 < len(tokens) and tokens[idx + 1].text == "(":
            # Function name in call position -- not a variable reference.
            continue
        if is_macro(text):
            continue
        if text in _SYSTEM_NAMES:
            continue
        for var in normalize_vars(text):
            if var not in used:
                used.add(var)
                seen.append(var)
    return seen


@dataclass(frozen=True)
class Mention:
    variable: str
    kind: str
    option_name: str | None = None
    possible_effect: str | None = None
    conditions: tuple[str, ...] = ()
    reference_role: Literal["checked_list", "merge_key"] | None = None


def literal_list(code: str) -> list[str]:
    """Recognize a plain list of names, without evaluating any expressions."""
    words = code.split()
    if all(_IDENT_RE.fullmatch(word) and word not in _SYSTEM_NAMES for word in words):
        return words
    return []


def literal_mentions(code: str) -> tuple[Mention, ...]:
    """Locate literal names without inferring the effect of an unknown command."""
    args = tokenize(code)[1:]
    comma = _top_level_comma(args)
    qualifier = _qualifier_start(args[:comma])
    found = []
    weight_depth = 0
    depth = 0
    option = None
    for i, token in enumerate(args):
        word = token.text
        following = args[i + 1].text if i + 1 < len(args) else ""
        if i > comma:
            if word == "(":
                if not depth:
                    option = args[i - 1].text
                depth += 1
            elif word == ")":
                depth = max(0, depth - 1)
                if not depth:
                    option = None
            if not depth:
                continue
            kind = "option"
        elif word == "[" and (weight_depth or (i + 2 < comma and args[i + 2].text == "=")):
            weight_depth += 1
            continue
        elif word == "]" and weight_depth:
            weight_depth -= 1
            continue
        elif weight_depth:
            if following == "=":
                continue
            kind = "weight"
        elif i >= qualifier:
            if word in ("if", "in"):
                continue
            kind = "condition"
        else:
            kind = "varlist"
        if following != "(" and not is_macro(word):
            found.extend(Mention(name, kind, option) for name in normalize_vars(word))
    return tuple(dict.fromkeys(found))


def statistic_list_mentions(code: str) -> tuple[Mention, ...]:
    """Keep names between successive statistic specifiers as possible changes.

    In '(mean)x (sum)y', x is a column, not a call to x(sum). Never
    expand a wildcard into a guessed list of output columns.
    """
    body = code.partition(",")[0]
    groups = re.split(r"\([A-Za-z_]\w*\)", body)
    if len(groups) < 3 or groups[0].strip():
        return ()
    names = []
    for group in groups[1:]:
        columns = keep_columns(group)
        if not columns:
            return ()
        for name in columns:
            if _plain_name(name) and name not in names:
                names.append(name)
    return tuple(Mention(name, "varlist", possible_effect="modified") for name in names)


def keep_columns(code: str) -> tuple[str, ...]:
    """Accept only literal names and simple Stata column patterns."""
    words = code.split()
    if any(
        word in ("if", "in") or not re.fullmatch(r"[A-Za-z_*?][A-Za-z0-9_*?]*", word)
        for word in words
    ):
        return ()
    return tuple(words)


def range_columns(code: str) -> tuple[str, ...]:
    """Return guaranteed names and patterns in a list containing column ranges.

    Both endpoints survive, but the intervening names depend on dataset order.
    """
    if "-" not in code:
        return ()
    known = []
    for word in re.sub(r"\s*-\s*", "-", code).split():
        if "-" not in word:
            if not keep_columns(word):
                return ()
            known.append(word)
            continue
        ends = word.split("-")
        if len(ends) != 2 or any(
            not name.isidentifier() or name in ("if", "in", "_all") for name in ends
        ):
            return ()
        known.extend(ends)
    return tuple(known)


def _top_level_comma(tokens: list[Token]) -> int:
    """Return the first top-level comma, or ``len(tokens)``.

    Commas inside a function call or mapping belong to that expression. A
    top-level comma starts command options and therefore cannot be part of a
    plain variable list.
    """
    paren = 0
    bracket = 0
    brace = 0
    for idx, tok in enumerate(tokens):
        if tok.text == "(":
            paren += 1
        elif tok.text == ")":
            paren = max(0, paren - 1)
        elif tok.text == "[":
            bracket += 1
        elif tok.text == "]":
            bracket = max(0, bracket - 1)
        elif tok.text == "{":
            brace += 1
        elif tok.text == "}":
            brace = max(0, brace - 1)
        elif tok.text == "," and paren == 0 and bracket == 0 and brace == 0:
            return idx
    return len(tokens)


def _find_single_variable_option(
    tokens: list[Token],
) -> tuple[str | None, str | None, int]:
    """Locate a top-level option call containing one variable."""
    comma_index = _top_level_comma(tokens)
    if comma_index == len(tokens):
        return None, None, -1
    for idx in range(comma_index + 1, len(tokens) - 1):
        if tokens[idx + 1].text != "(":
            continue
        close = idx + 2
        depth = 1
        while close < len(tokens) and depth:
            if tokens[close].text == "(":
                depth += 1
            elif tokens[close].text == ")":
                depth -= 1
            close += 1
        if depth:
            return None, None, -1
        names = _variable_like_sequence(tokens[idx + 2 : close - 1], close - idx - 3)
        if len(names) == 1:
            return tokens[idx].text, names[0], comma_index
    return None, None, -1


def _mapping_shape(tokens: list[Token]) -> Shape | None:
    """Recognize a parenthesized mapping after a leading variable token."""
    if len(tokens) < 2 or tokens[1].text != "(":
        return None
    target = normalize_vars(tokens[0].text)
    if not target:
        return None
    option_name, generated, _ = _find_single_variable_option(tokens)
    return Shape(
        "mapping",
        targets=[target[0]],
        sources=[],
        generated_targets=[generated] if generated else [],
        option_name=option_name,
    )


def _restructure_shape(tokens: list[Token]) -> Shape | None:
    """Read literal match keys and the requested name of the merge-result variable."""
    comma = _top_level_comma(tokens)
    before_options = tokens[:comma]
    if len(before_options) < 5 or before_options[1].text != ":":
        return None
    if any(before_options[i].text not in ("1", "m") for i in (0, 2)):
        return None
    using = next((i for i, token in enumerate(before_options) if token.text == "using"), None)
    if using is None or using < 4:
        return None
    keys = before_options[3:using]
    if any(not _IDENT_RE.fullmatch(token.text) for token in keys):
        return None
    result = "_merge"
    options = tokens[comma + 1 :]
    index = 0
    while index < len(options):
        name = options[index].text
        index += 1
        args = []
        if index < len(options) and options[index].text == "(":
            start = index + 1
            depth = 1
            index += 1
            while index < len(options) and depth:
                depth += (options[index].text == "(") - (options[index].text == ")")
                index += 1
            if depth:
                return None
            args = options[start : index - 1]
        if len(name) >= 3 and "generate".startswith(name):
            if len(args) != 1 or not _IDENT_RE.fullmatch(args[0].text):
                return None
            result = args[0].text
        elif len(name) >= 5 and "nogenerate".startswith(name):
            result = ""
    return Shape(
        "restructure",
        targets=[result] if result else [],
        sources=[token.text for token in keys if token.text not in _SYSTEM_NAMES],
    )


STATISTIC_ROLES = {"read_grouped_statistic", "read_threshold_statistic"}
OUTPUT_ROLES = {"imputation_output", "quantile_output"}


def collection_replaces_data(code: str) -> bool:
    """Recognize an explicit fresh collection load without inferring its path."""
    tokens = tokenize(code)
    if not tokens or tokens[0].text != ",":
        return False
    flags = set()
    arguments = set()
    depth = 0
    for i, token in enumerate(tokens[1:], 1):
        word = token.text
        if word == "(":
            depth += 1
        elif word == ")":
            if not depth:
                return False
            depth -= 1
        elif not depth:
            if i + 1 < len(tokens) and tokens[i + 1].text == "(":
                arguments.add(word)
            else:
                flags.add(word)
    # Information, repository, append and merge operations are distinct.
    # Only the explicit clear form establishes a new external dataset here.
    return (not depth and flags - {"noppp"} == {"clear"}
            and any("country".startswith(a) for a in arguments if len(a) >= 4)
            and any("years".startswith(a) for a in arguments)
            and not any("repository".startswith(a) for a in arguments if len(a) >= 4))


def _plain_name(word: str) -> bool:
    return bool(_IDENT_RE.fullmatch(word) and len(word) <= 32
                and word not in _SYSTEM_NAMES and word not in ("if", "in"))


def statistic_shape(code: str, role: str) -> Shape:
    """Read simple statistical instructions with literal inputs and option arguments.

    A weight assignment is separate from the formula. Reject expressions, multiple
    weights and unknown options rather than losing a possible input or output.
    """
    words = [t.text for t in tokenize(code)]
    if any(is_macro(w) for w in words):
        return Shape("macro", has_macro=True)
    unknown = Shape("unsupported")
    comma = words.index(",") if "," in words else len(words)
    body, options = words[:comma], words[comma + 1:]
    if comma < len(words) and not options:
        return unknown
    weight = []
    if len(body) >= 5 and body[-5] == "[" and body[-3] == "=" and body[-1] == "]":
        allowed = ("aw", "fw", "aweight", "fweight")
        if role == "quantile_output":
            allowed += ("pw", "pweight")
        elif role in STATISTIC_ROLES:
            allowed += ("w", "pw", "pweight")
        if body[-4] not in allowed:
            return unknown
        if not _plain_name(body[-2]):
            return unknown
        weight = [body[-2]]
        body = body[:-5]
    conditions = []
    if "if" in body:
        index = body.index("if")
        condition, body = body[index + 1:], body[:index]
        if (len(condition) != 3 or not _plain_name(condition[0])
                or condition[1] not in ("==", "!=", "<", ">", "<=", ">=")
                or not is_numeric(condition[2])):
            return unknown
        conditions = [condition[0]]
    # Only single-argument options are supported. Never take just the first
    # one when another option could supply a second output or a grouping key.
    args = {}
    for i in range(0, len(options), 4):
        chunk = options[i:i + 4]
        if len(chunk) != 4 or chunk[1] != "(" or chunk[3] != ")" or chunk[0] in args:
            return unknown
        args[chunk[0]] = chunk[2]
    if role in OUTPUT_ROLES:
        return _statistic_output(role, body, args, weight, conditions)
    if role not in STATISTIC_ROLES or len(body) != 1 or not _plain_name(body[0]):
        return unknown
    groups = []
    if "by" in args:
        group = args.pop("by")
        if not _plain_name(group):
            return unknown
        groups.append(group)
    sources = body + weight
    if role == "read_threshold_statistic":
        threshold = args.pop("p", "")
        if _plain_name(threshold):
            sources.append(threshold)
        elif not is_numeric(threshold):
            return unknown
    if args:
        return unknown
    return Shape("read", sources=sources, qualifier_sources=conditions, group_sources=groups)


def _statistic_output(
    role: str, body: list[str], args: dict[str, str], weight: list[str], conditions: list[str]
) -> Shape:
    """Separate output options from quantile assignments with cutpoint inputs."""
    unknown = Shape("unsupported")
    if role == "imputation_output":
        if not 2 <= len(body) <= 31 or not all(map(_plain_name, body)):
            return unknown
        outputs = {}
        for option, name in args.items():
            if "generate".startswith(option):
                key = "value"
            elif "varp".startswith(option):
                key = "variance"
            else:
                return unknown
            if key in outputs or not _plain_name(name) or name in body + weight + conditions:
                return unknown
            outputs[key] = name
        if "value" not in outputs or len(set(outputs.values())) != len(outputs):
            return unknown
        return Shape("assignment", targets=list(outputs.values()), sources=body + weight,
                     qualifier_sources=conditions, restricted=bool(conditions))
    if role == "quantile_output":
        if (len(body) != 3 or body[1] != "=" or not _plain_name(body[0])
                or not _plain_name(body[2]) or len(args) > 1):
            return unknown
        sources = [body[2]] + weight
        for option, value in args.items():
            if "cutpoints".startswith(option) and _plain_name(value):
                sources.append(value)
            elif not ("nquantiles".startswith(option) and re.fullmatch(r"[0-9]{1,10}", value)
                      and int(value) >= 2):
                return unknown
        if body[0] in sources + conditions:
            return unknown
        return Shape("assignment", targets=[body[0]], sources=sources,
                     qualifier_sources=conditions, restricted=bool(conditions))
    return unknown


READ_ROLES = STATISTIC_ROLES | {
    "read_varlist", "read_expression", "read_levels", "duplicates_subcommand",
    "note_target", "display_format", "read_summary", "read_table", "order_columns",
    "sort_rows",
}


def read_shape(code: str, role: str) -> Shape:
    """Extract confirmed inputs, leaving commands with unmodeled options unresolved."""
    tokens = tokenize(code)
    if any(is_macro(token.text) for token in tokens):
        return Shape("macro", has_macro=True)
    if role == "sort_rows":
        body, comma, options = code.partition(",")
        names = literal_list(body)
        if not names or any(len(name) > 32 or name in ("if", "in") for name in names):
            return Shape("unsupported")
        if comma and options.strip() != "stable":
            return Shape("unsupported")
        return Shape("read", sources=names)
    if role == "display_format":
        names = format_variables(code)
        return Shape("read", sources=names) if names is not None else Shape("unsupported")
    if role == "note_target":
        colon = next((i for i, token in enumerate(tokens) if token.text == ":"), None)
        if colon is not None:
            if colon > 1:
                return Shape("unsupported")
            tokens = tokens[:colon]
        elif tokens and "list".startswith(tokens[0].text):
            tokens = tokens[1:]
        elif tokens:
            # Without an explicit list subcommand the first word can also be a note action.
            return Shape("unsupported")
        tokens = [t for t in tokens if t.text != "_dta"]
    if role == "duplicates_subcommand":
        if not tokens or not "report".startswith(tokens[0].text):
            return Shape("unsupported")
        tokens = tokens[1:]
    comma = _top_level_comma(tokens)
    options = [token.text for token in tokens[comma + 1:]]
    # Accept options with known argument roles. In particular, a tabulation
    # with generate() can create an unknown number of indicator variables.
    option_variables = []
    i = 0
    while i < len(options):
        if options[i] in ("missing", "detail", "row", "column", "cell", "nolabel", "clean",
                          "meanonly", "first", "last", "missok"):
            i += 1
        elif role == "read_summary" and "detail".startswith(options[i]):
            i += 1
        elif role == "read_table" and (
            "missing".startswith(options[i])
            or (len(options[i]) >= 3 and "nolabel".startswith(options[i]))
        ):
            i += 1
        elif (role == "order_columns"
              and ("after".startswith(options[i]) or "before".startswith(options[i]))
              and i + 3 < len(options) and options[i + 1] == "("
              and _IDENT_RE.fullmatch(options[i + 2]) and options[i + 3] == ")"):
            option_variables.append(options[i + 2])
            i += 4
        elif (role == "read_levels" and "local".startswith(options[i])
              and i + 3 < len(options) and options[i + 1] == "("
              and _IDENT_RE.fullmatch(options[i + 2]) and options[i + 3] == ")"):
            i += 4
        else:
            return Shape("unsupported")
    arguments = tokens[:comma]
    qualifier = _qualifier_start(arguments)
    body = arguments[:qualifier]
    if role != "read_expression" and any(
        not _IDENT_RE.fullmatch(t.text) or t.text in _SYSTEM_NAMES or t.text == "using"
        for t in body
    ):
        return Shape("unsupported")
    sources = _variable_like_sequence(body, len(body)) + option_variables
    conditions = []
    if qualifier < len(arguments) and arguments[qualifier].text == "if":
        condition = arguments[qualifier + 1:]
        conditions = _variable_like_sequence(condition, _qualifier_start(condition))
    return Shape("read", sources=sources, qualifier_sources=conditions)


def format_variables(code: str) -> list[str] | None:
    """Read literal names around the optional leading or trailing % format."""
    words = code.split()
    if words and words[0].startswith("%"):
        words = words[1:]
    elif words and words[-1].startswith("%"):
        words = words[:-1]
    if any(not _IDENT_RE.fullmatch(word) or word in _SYSTEM_NAMES for word in words):
        return None
    return list(dict.fromkeys(words))


@dataclass(frozen=True)
class DatasetFile:
    path: str | None
    keepusing: frozenset[str] | None = None
    includes_using_only: bool = True
    includes_matches: bool = True
    includes_master_values: bool = True
    kept_rows: tuple[str, ...] = ()
    legacy_keys: tuple[str, ...] = ()
    merge_keys: frozenset[str] = frozenset()


def _merge_file(path: str | None, options: str, keys: list[str]) -> DatasetFile | None:
    """Accept only options whose effect on the incoming columns and rows is known."""
    columns = None
    results = {"1", "2", "3"}
    kept_rows = ()
    keep_codes = {"master": "1", "masters": "1", "using": "2", "usings": "2",
                  "match": "3", "matches": "3", "matched": "3"}
    seen = set()
    while options:
        option = re.match(r"([a-z]+)(?:\(([^()]*)\))?(?=\s|$)", options)
        if option is None:
            return None
        name, argument = option.groups()
        words = argument.split() if argument else []
        if name in seen:
            return None
        seen.add(name)
        if name == "keepusing" and words and all(_IDENT_RE.fullmatch(w) for w in words):
            columns = None if "_all" in words else frozenset(keys + words)
        elif name == "keep" and words:
            kept_rows = tuple(words)
            results = {keep_codes.get(w, w) for w in words}
            if not results <= {"1", "2", "3"}:
                return None
        elif len(name) >= 5 and "nogenerate".startswith(name) and argument is None:
            pass
        elif len(name) >= 3 and "generate".startswith(name) and _IDENT_RE.fullmatch(argument or ""):
            pass
        else:
            return None
        options = options[option.end():].lstrip()
    return DatasetFile(
        path, kept_rows=kept_rows, keepusing=columns, merge_keys=frozenset(keys),
        includes_using_only="2" in results,
        includes_matches="3" in results, includes_master_values=bool(results & {"1", "3"}),
    )


def merge_options(code: str, keys: list[str]) -> DatasetFile | None:
    """Keep known row/column options even if the path cannot establish a file link."""
    tokens = tokenize(code)
    comma = _top_level_comma(tokens)
    if comma == len(tokens):
        return None
    return _merge_file(None, code[tokens[comma].end:].strip(), keys)


def _dynamic_input(raw: str, token: str, *, keyed: bool) -> re.Match[str] | None:
    """Recognize a single macro path without expanding it or assuming any options."""
    before = rf"\s*{re.escape(token)}\s+"
    if keyed:
        before += r"(?:(?:1|m):(?:1|m)\s+)?(?P<keys>(?:[A-Za-z_]\w*\s+)+)"
    path = r"""using\s+(?P<path>"[^"]+"|`[A-Za-z_]\w*')\s*"""
    match = re.fullmatch(before + path, raw)
    macro = r"`[A-Za-z_]\w*'|\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\})"
    return match if match and re.search(macro, match["path"]) else None


def unresolved_merge_keys(raw: str, token: str) -> tuple[str, ...]:
    """Recognize literal keys before one dynamic filename, without resolving the file."""
    match = _dynamic_input(raw, token, keyed=True)
    if not match:
        return ()
    keys = literal_list(match["keys"])
    if len(set(keys)) != len(keys) or any(
        not _plain_name(name) or name == "using" for name in keys
    ):
        return ()
    return tuple(keys)


def dataset_file(raw: str, token: str, role: str) -> DatasetFile | None:
    """Identify file and selection evidence without expanding a macro path."""
    path = r'(?:"(?P<quoted>[^"\x24\x60\x27]+)"|(?P<bare>[A-Za-z0-9_./:\\-]+))'
    if role == "merge":
        before = r"(?:1|m):(?:1|m)\s+(?P<keys>(?:[A-Za-z_]\w*\s+)+)using\s+"
        options = r"(?:\s*,\s*(?P<options>.*?))?"
    elif role == "append_data":
        before = r"using\s+"
        options = r"(?:\s*,\s*keep\((?P<columns>[^()]*)\))?"
    elif role == "replace_data":
        before, options = r"(?:using\s+)?", r"(?:\s*,\s*clear)?"
    elif role == "save_data":
        before, options = "", r"(?:\s*,\s*replace)?"
    else:
        return None
    pattern = rf"\s*{re.escape(token)}\s+{before}{path}{options}\s*(?://.*)?"
    match = re.fullmatch(pattern, raw)
    if not match and role in ("merge", "append_data"):
        # Match only one path. Quoted commas can belong to the filename.
        dynamic = r"""(?P<ref>"[^"]+"|`[A-Za-z_]\w*')"""
        match = re.fullmatch(rf"\s*{re.escape(token)}\s+{before}{dynamic}{options}\s*", raw)
        if match and not _dynamic_input(raw[:match.end("ref")], token, keyed=role == "merge"):
            return None
        if not match and role == "merge" and unresolved_merge_keys(raw, token):
            return DatasetFile(None)
    if not match and role == "merge":
        # Stata 10 accepts keys without a cardinality. Its options have
        # different meanings, so accept only a single file and no options.
        legacy = rf"\s*{re.escape(token)}\s+(?P<keys>(?:[A-Za-z_]\w*\s+)+)using\s+{path}\s*"
        match = re.fullmatch(legacy, raw)
        if match:
            keys = literal_list(match["keys"])
            if not keys or len(set(keys)) != len(keys) or any(
                len(key) > 32 or key in ("using", "if", "in") for key in keys
            ):
                return None
            return DatasetFile(match["quoted"] or match["bare"], legacy_keys=tuple(keys))
    if not match:
        return None
    filename = match.groupdict().get("quoted") or match.groupdict().get("bare")
    if role == "merge":
        return _merge_file(filename, match["options"] or "", match["keys"].split())
    if role == "append_data" and match["columns"] is not None:
        columns = match["columns"].split()
        if columns == ["_all"]:
            return DatasetFile(filename)
        if not columns or not all(_plain_name(word) and word != "_all" for word in columns):
            return None
        return DatasetFile(filename, keepusing=frozenset(columns))
    return DatasetFile(filename)


def label_shape(code: str) -> Shape:
    """Read label arguments after the registry has classified the command."""
    tokens = tokenize(code)
    if not tokens:
        return Shape("unsupported")
    word = tokens[0].text
    args = [token.text for token in tokens[1:_top_level_comma(tokens)]]
    if "list".startswith(word) and all(t.text.isidentifier() for t in tokens[1:]):
        # These names refer to label sets even when a column shares the name.
        return Shape("read")
    if word == "drop" and args and all(_IDENT_RE.fullmatch(arg) for arg in args):
        return Shape("label_definition", label_drops=tuple(args))
    if len(word) >= 2 and "define".startswith(word):
        name = args[0] if args and _IDENT_RE.fullmatch(args[0]) else None
        return Shape("label_definition", label_name=name)
    label_name = None
    if len(word) >= 3 and "variable".startswith(word) and len(args) == 1:
        names = args
    elif len(word) >= 3 and "values".startswith(word) and args:
        # A final label name (or dot) is not a dataset variable.
        if args[-1] != "." and not _IDENT_RE.fullmatch(args[-1]):
            return Shape("unsupported")
        names = args[:-1] if len(args) > 1 else args
        label_name = args[-1] if len(args) > 1 else "."
    else:
        return Shape("unsupported")
    if not all(_IDENT_RE.fullmatch(name) and name not in _SYSTEM_NAMES for name in names):
        return Shape("unsupported")
    return Shape("label", targets=names, label_name=label_name)


def grouping_variables(tokens: list[Token]) -> list[str] | None:
    """Read literal grouping and sort variables. Wildcard/range expansion needs data."""
    names = []
    for token in tokens[:_top_level_comma(tokens)]:
        if token.text in ("(", ")"):
            continue
        if not _IDENT_RE.fullmatch(token.text) or token.text in _SYSTEM_NAMES:
            return None
        if token.text not in names:
            names.append(token.text)
    return names or None


def analyze(code: str) -> Shape:
    """Separate inputs in the expression, condition and grouping option."""
    tokens = tokenize(code)
    comma = _top_level_comma(tokens)
    qualifier = _qualifier_start(tokens[:comma])
    end = comma
    if qualifier < comma and tokens[qualifier].text == "if":
        tail = tokens[qualifier + 1 : comma]
        end = qualifier + 1 + _qualifier_start(tail)
    body = list(tokens[:qualifier]) + tokens[comma:]
    shape = _analyze_body(body)
    shape.has_macro = any(is_macro(tok.text) for tok in tokens)
    shape.restricted = qualifier < comma
    if shape.restricted and tokens[qualifier].text == "if":
        condition = tokens[qualifier + 1 : end]
        shape.qualifier_sources = _variable_like_sequence(condition, len(condition))
        if shape.kind == "none" and not body:
            shape.kind = "varlist"
    depth = 0
    for i in range(comma + 1, len(tokens)):
        text = tokens[i].text
        if depth == 0 and text == "by" and i + 1 < len(tokens) and tokens[i + 1].text == "(":
            close = next(
                (j for j in range(i + 2, len(tokens)) if tokens[j].text == ")"), len(tokens)
            )
            groups = grouping_variables(tokens[i + 2 : close])
            if groups is None or close == len(tokens):
                return Shape("unsupported", targets=[], sources=[], has_macro=shape.has_macro)
            shape.group_sources = groups
        depth += (text == "(") - (text == ")")
    shape.literal_varlist = all(_IDENT_RE.fullmatch(t.text) for t in tokens[:qualifier])
    return shape


def _analyze_body(tokens: list[Token]) -> Shape:
    """Analyze a statement's code-only text (command token already removed).

    Never guesses: when no shape matches, returns ``kind="none"`` with no
    targets and no sources. Macro presence is reported separately so the parser
    can emit ``macro_or_loop`` unresolved blocks without expanding anything.
    """
    has_macro = any(is_macro(tok.text) for tok in tokens)

    # Assignment: LHS identifier before a top-level single ``=``.
    assign_idx = _top_level_assign(tokens)
    if assign_idx >= 0:
        targets: list[str] = []
        for back in range(assign_idx - 1, -1, -1):
            text = tokens[back].text
            if text in _OPERATOR_TEXT or is_numeric(text):
                break
            if is_macro(text) or text in _SYSTEM_NAMES:
                break
            names = normalize_vars(text)
            if names:
                targets = names
                break
        stop = _top_level_comma(tokens)
        rhs_count = max(0, stop - (assign_idx + 1))
        sources = _variable_like_sequence(tokens[assign_idx + 1 :], rhs_count)
        return Shape(
            "assignment",
            targets=targets,
            sources=sources,
            has_macro=has_macro,
        )

    mapping = _mapping_shape(tokens)
    if mapping is not None:
        mapping.has_macro = has_macro
        return mapping

    restructure = _restructure_shape(tokens)
    if restructure is not None:
        restructure.has_macro = has_macro
        return restructure

    # A single-variable option can name a generated output. The parser applies
    # this shape only where the registry effect permits a created target.
    option_name, gen_name, comma_index = _find_single_variable_option(tokens)
    if gen_name is not None:
        pre = tokens[:comma_index] if comma_index >= 0 else tokens
        sources = _variable_like_sequence(pre, len(pre))
        return Shape(
            "gen_option",
            targets=[gen_name],
            sources=sources,
            option_name=option_name,
            has_macro=has_macro,
        )

    # Qualifiers have already been separated from positional arguments.
    varlist = _variable_like_sequence(tokens, _top_level_comma(tokens))
    if varlist:
        return Shape("varlist", targets=varlist, sources=[], has_macro=has_macro)
    if has_macro:
        return Shape("macro", targets=[], sources=[], has_macro=True)
    return Shape("none", targets=[], sources=[], has_macro=False)


def split_command(code: str) -> tuple[str | None, str]:
    """Return ``(command_token, rest_code)`` for a statement's code-only text."""
    tokens = tokenize(code)
    if not tokens:
        return None, ""
    cmd = tokens[0].text
    rest = code[tokens[0].end :].lstrip()
    return cmd, rest


def is_label_code(word: str) -> bool:
    """Value labels use integer codes or a Stata missing value."""
    return bool(re.fullmatch(r"-?[0-9]+|\.[a-z]?", word))


def label_entries(text: str) -> tuple[str, dict[str, str]]:
    """Read literal pairs from a comment-free definition, leaving macro text unknown."""
    words = re.findall(r"""`".*?"'|"[^"]*"|,|[^\s,"]+""", text)
    mode = "define"
    if "," in words:
        comma = words.index(",")
        for option in words[comma + 1:]:
            if "add".startswith(option):
                mode = "add"
            elif option in ("modify", "replace"):
                mode = option
        words = words[:comma]
    pairs = {}
    index = next((i for i, word in enumerate(words) if is_label_code(word)), len(words))
    while index + 1 < len(words):
        code, value = words[index:index + 2]
        if not is_label_code(code):
            break
        if value.startswith('`"') and value.endswith('"\''):
            value = value[2:-2]
        elif value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        if not re.search(r"\$[a-zA-Z_{]|`", value):
            pairs[code] = value
        index += 2
    return mode, pairs
