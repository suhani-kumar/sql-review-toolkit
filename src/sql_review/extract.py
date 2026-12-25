"""Locate SQL embedded in a Python file using the standard-library ``ast`` module.

The input file is parsed, never imported or executed. Extraction is
deliberately conservative: when a query cannot be reconstructed from literal
text (for example, it is assembled from a function parameter or extended with
``+=``), it is reported as *dynamic* instead of being guessed.
"""

from __future__ import annotations

import ast
import re
import string
from dataclasses import dataclass

from .models import CallSite, ExtractedQuery, Segment

# Call names whose first argument (or SQL keyword argument) is treated as SQL.
# ``query`` is intentionally excluded: ``DataFrame.query`` takes pandas expressions.
EXECUTION_CALLS = {
    "execute",
    "executemany",
    "executescript",
    "read_sql",
    "read_sql_query",
    "sql",
    "text",
}
SQL_KEYWORD_ARGS = ("sql", "query", "statement", "sql_query")
# Wrappers that may sit between an execution call and the SQL string.
WRAPPER_CALLS = {"text"}

_LEADING_NOISE = re.compile(r"^(\s+|--[^\n]*\n?|/\*.*?\*/|\()*", re.S)
_STATEMENT_START = re.compile(
    r"(SELECT|WITH|INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|COPY)\b", re.I
)
_SECOND_KEYWORD = re.compile(
    r"\b(FROM|INTO|SET|TABLE|VIEW|AS|VALUES|USING|SELECT|SCHEMA)\b", re.I
)
_PYFORMAT = re.compile(r"%\(\w+\)s|%[sd]")


class _Unresolvable(Exception):
    """Raised when a string expression cannot be reconstructed statically."""


def looks_like_sql(text: str) -> bool:
    """Heuristic for string literals that are not passed directly to an execution call."""
    body = _LEADING_NOISE.sub("", text, count=1)
    match = _STATEMENT_START.match(body)
    if not match:
        return False
    return bool(_SECOND_KEYWORD.search(body, match.end()))


@dataclass
class _Assignment:
    name: str
    line: int
    value: ast.expr


class _Context:
    """Parent links, scopes, and assignments for one parsed module."""

    def __init__(self, tree: ast.Module):
        self.tree = tree
        self.parents: dict[int, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self.parents[id(child)] = node
        self.docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        }
        # scope id -> name -> assignments in source order
        self.assignments: dict[int, dict[str, list[_Assignment]]] = {}
        self.augmented: dict[int, dict[str, list[int]]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                self._record(node, node.targets[0].id, node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
                self._record(node, node.target.id, node.value)
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                scope = id(self.scope_of(node))
                self.augmented.setdefault(scope, {}).setdefault(node.target.id, []).append(node.lineno)
        for by_name in self.assignments.values():
            for items in by_name.values():
                items.sort(key=lambda a: a.line)

    def _record(self, node: ast.stmt, name: str, value: ast.expr) -> None:
        scope = id(self.scope_of(node))
        self.assignments.setdefault(scope, {}).setdefault(name, []).append(
            _Assignment(name, node.lineno, value)
        )

    def parent(self, node: ast.AST) -> ast.AST | None:
        return self.parents.get(id(node))

    def scope_of(self, node: ast.AST) -> ast.AST:
        current = self.parent(node)
        while current is not None and not isinstance(
            current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
        ):
            current = self.parent(current)
        return current if current is not None else self.tree

    def function_name(self, node: ast.AST) -> str | None:
        names = []
        current = self.parent(node)
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(current.name)
            current = self.parent(current)
        return ".".join(reversed(names)) or None

    def resolve_name(self, name: str, at: ast.AST) -> tuple[_Assignment | None, list[str]]:
        """Find the assignment a name refers to at ``at``, searching enclosing scopes."""
        notes: list[str] = []
        line = getattr(at, "lineno", 0)
        scope: ast.AST | None = self.scope_of(at)
        while scope is not None:
            candidates = self.assignments.get(id(scope), {}).get(name, [])
            if candidates:
                earlier = [a for a in candidates if a.line <= line] or candidates
                chosen = earlier[-1] if scope is self.scope_of(at) else candidates[-1]
                if len(candidates) > 1:
                    notes.append(
                        f"`{name}` is assigned {len(candidates)} times in this scope; "
                        f"resolved to the assignment on line {chosen.line}. "
                        "Branch-dependent selection is not evaluated."
                    )
                return chosen, notes
            if isinstance(scope, ast.ClassDef):
                # Class attributes are not visible as bare names inside methods.
                scope = self.parent(scope)
                continue
            scope = None if scope is self.tree else self._enclosing_scope(scope)
        return None, notes

    def _enclosing_scope(self, scope: ast.AST) -> ast.AST:
        current = self.parent(scope)
        while current is not None and not isinstance(
            current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
        ):
            current = self.parent(current)
        return current if current is not None else self.tree


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):
        return call.func.id
    return None


def _sql_argument(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    for kw in call.keywords:
        if kw.arg in SQL_KEYWORD_ARGS:
            return kw.value
    return None


def _has_params(call: ast.Call) -> bool:
    return len(call.args) > 1 or any(kw.arg in ("params", "parameters", "args") for kw in call.keywords)


def _is_stringish(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return _is_stringish(node.left) or (isinstance(node.op, ast.Add) and _is_stringish(node.right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)
    return False


def _format_placeholder(expr: str, conversion: int | str | None, spec: str | None) -> str:
    text = expr
    if conversion not in (None, -1, ""):
        text += "!" + (chr(conversion) if isinstance(conversion, int) else conversion)
    if spec:
        text += ":" + spec
    return "{" + text + "}"


class _Renderer:
    """Turns a string-building expression into text and placeholder segments."""

    def __init__(self, ctx: _Context, at: ast.AST):
        self.ctx = ctx
        self.at = at
        self.notes: list[str] = []
        self.kinds: list[str] = []

    def render(self, node: ast.expr) -> list[Segment]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            self.kinds.append("literal")
            return [Segment("text", node.value)]
        if isinstance(node, ast.JoinedStr):
            self.kinds.append("f-string")
            return self._render_fstring(node)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            self.kinds.append("concatenation")
            return self.render(node.left) + self.render(node.right)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            if isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
                self.kinds.append("%-format")
                return split_pyformat(node.left.value)
            raise _Unresolvable("`%` formatting applied to a non-literal template")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
            template = node.func.value
            if isinstance(template, ast.Constant) and isinstance(template.value, str):
                self.kinds.append("str.format")
                return _split_format_template(template.value)
            raise _Unresolvable("`.format()` called on a non-literal template")
        if isinstance(node, ast.Name):
            assignment, notes = self.ctx.resolve_name(node.id, self.at)
            if assignment is None or not _is_stringish(assignment.value) and not isinstance(assignment.value, ast.Name):
                raise _Unresolvable(f"`{node.id}` is not bound to a string literal visible in this file")
            self.notes.extend(notes)
            return self.render(assignment.value)
        raise _Unresolvable(f"`{_unparse(node)}` cannot be evaluated statically")

    def _render_fstring(self, node: ast.JoinedStr) -> list[Segment]:
        segments: list[Segment] = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                segments.append(Segment("text", value.value))
            elif isinstance(value, ast.FormattedValue):
                spec = None
                if value.format_spec is not None:
                    spec = "".join(s.value for s in self._render_fstring(value.format_spec))
                segments.append(
                    Segment("placeholder", _format_placeholder(_unparse(value.value), value.conversion, spec))
                )
            else:  # e.g. t-string interpolations in newer Python versions
                raise _Unresolvable("unsupported f-string component")
        return segments

    @property
    def construction(self) -> str:
        for kind in ("concatenation", "f-string", "str.format", "%-format"):
            if kind in self.kinds:
                return kind
        return "literal"


def split_pyformat(template: str) -> list[Segment]:
    """Split a ``%``-style template into text and placeholder segments (``%%`` is an escape)."""
    segments: list[Segment] = []
    pos = 0
    pattern = re.compile(r"%%|%\(\w+\)[sd]|%[sd]")
    for match in pattern.finditer(template):
        if match.start() > pos:
            segments.append(Segment("text", template[pos : match.start()]))
        if match.group() == "%%":
            segments.append(Segment("text", "%"))
        else:
            segments.append(Segment("placeholder", match.group()))
        pos = match.end()
    if pos < len(template):
        segments.append(Segment("text", template[pos:]))
    return segments


def _split_format_template(template: str) -> list[Segment]:
    segments: list[Segment] = []
    for literal, field, spec, conversion in string.Formatter().parse(template):
        if literal:
            segments.append(Segment("text", literal))
        if field is not None:
            segments.append(Segment("placeholder", _format_placeholder(field, conversion, spec)))
    return segments


def _unparse(node: ast.AST) -> str:
    return ast.unparse(node)


def _visible_text(node: ast.expr) -> str:
    """Literal text inside an expression, used to recognise partially dynamic SQL."""
    parts: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            parts.append(child.value)
    return " ".join(parts)


class Extractor:
    def __init__(self, source: str, filename: str = "<input>"):
        self.tree = ast.parse(source, filename=filename)
        self.ctx = _Context(self.tree)
        self.queries: dict[int, ExtractedQuery] = {}  # keyed by id() of the origin AST node
        self.consumed: set[int] = set()

    def run(self) -> list[ExtractedQuery]:
        self._collect_execution_calls()
        self._collect_assignments()
        self._collect_remaining_literals()
        return sorted(self.queries.values(), key=lambda q: (q.line, q.end_line))

    # -- passes ---------------------------------------------------------------

    def _collect_execution_calls(self) -> None:
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call) or _call_name(node) not in EXECUTION_CALLS:
                continue
            parent = self.ctx.parent(node)
            if (
                _call_name(node) in WRAPPER_CALLS
                and isinstance(parent, ast.Call)
                and _call_name(parent) in EXECUTION_CALLS
            ):
                continue  # handled by the outer execution call
            arg = _sql_argument(node)
            if arg is None:
                continue
            site = CallSite(node.lineno, _unparse(node.func), _has_params(node))
            if isinstance(arg, ast.Call) and _call_name(arg) in WRAPPER_CALLS:
                site.call = f"{site.call}({_unparse(arg.func)}(...))"
                arg = _sql_argument(arg)
                if arg is None:
                    continue
            self._register_argument(arg, node, site)

    def _register_argument(self, arg: ast.expr, call: ast.Call, site: CallSite) -> None:
        if isinstance(arg, ast.Name):
            assignment, notes = self.ctx.resolve_name(arg.id, call)
            if assignment is None:
                self._add_dynamic(
                    arg,
                    variable=arg.id,
                    reason=f"`{arg.id}` has no assignment visible in this file (for example, a function parameter "
                    "or an imported name); its SQL is decided at runtime",
                    site=site,
                )
                return
            query = self._query_for(assignment.value, variable=arg.id, at=call)
            query.notes.extend(n for n in notes if n not in query.notes)
            self._check_augmented(query, arg.id, assignment)
            query.call_sites.append(site)
            return
        if _is_stringish(arg):
            self._query_for(arg, variable=None, at=call).call_sites.append(site)
            return
        class_attr = self._resolve_class_attribute(arg, call)
        if class_attr is not None:
            query = self._query_for(class_attr.value, variable=class_attr.name, at=call)
            query.call_sites.append(site)
            return
        self._add_dynamic(arg, variable=None, reason=f"`{_unparse(arg)}` is not a string literal", site=site)

    def _resolve_class_attribute(self, arg: ast.expr, call: ast.Call) -> _Assignment | None:
        """Resolve ``self.NAME`` / ``cls.NAME`` to a single class-body assignment in the enclosing class."""
        if not (isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name) and arg.value.id in ("self", "cls")):
            return None
        current = self.ctx.parent(call)
        while current is not None and not isinstance(current, ast.ClassDef):
            current = self.ctx.parent(current)
        if current is None:
            return None
        candidates = self.ctx.assignments.get(id(current), {}).get(arg.attr, [])
        # Instance attributes assigned in methods (self.X = ...) could override it; only trust a unique class constant.
        overridden = any(
            isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and node.attr == arg.attr
            for node in ast.walk(current)
        )
        return candidates[0] if len(candidates) == 1 and not overridden else None

    def _collect_assignments(self) -> None:
        for by_name in self.ctx.assignments.values():
            for name, items in by_name.items():
                for assignment in items:
                    value = assignment.value
                    if id(value) in self.queries or not _is_stringish(value):
                        continue
                    if not looks_like_sql(_visible_text(value)):
                        continue
                    query = self._query_for(value, variable=name, at=value)
                    self._check_augmented(query, name, assignment)

    def _collect_remaining_literals(self) -> None:
        for node in ast.walk(self.tree):
            if id(node) in self.consumed or id(node) in self.ctx.docstrings:
                continue
            if not isinstance(node, ast.expr) or not _is_stringish(node):
                continue
            parent = self.ctx.parent(node)
            if isinstance(parent, ast.expr) and _is_stringish(parent):
                continue  # only consider the outermost string-building expression
            if looks_like_sql(_visible_text(node)):
                self._query_for(node, variable=None, at=node)
            self._consume(node)

    # -- helpers --------------------------------------------------------------

    def _consume(self, node: ast.AST) -> None:
        for child in ast.walk(node):
            self.consumed.add(id(child))

    def _query_for(self, origin: ast.expr, variable: str | None, at: ast.AST) -> ExtractedQuery:
        existing = self.queries.get(id(origin))
        if existing is not None:
            if variable and not existing.variable:
                existing.variable = variable
            return existing
        renderer = _Renderer(self.ctx, origin)
        try:
            segments = renderer.render(origin)
            query = ExtractedQuery(
                line=origin.lineno,
                end_line=origin.end_lineno or origin.lineno,
                function=self.ctx.function_name(origin),
                variable=variable,
                construction=renderer.construction,
                segments=_merge_text(segments),
                notes=list(dict.fromkeys(renderer.notes)),
            )
        except _Unresolvable as exc:
            query = ExtractedQuery(
                line=origin.lineno,
                end_line=origin.end_lineno or origin.lineno,
                function=self.ctx.function_name(origin),
                variable=variable,
                construction="dynamic",
                dynamic_reason=str(exc),
                source_fragment=_unparse(origin),
            )
        self.queries[id(origin)] = query
        self._consume(origin)
        return query

    def _add_dynamic(self, node: ast.expr, variable: str | None, reason: str, site: CallSite) -> None:
        query = ExtractedQuery(
            line=node.lineno,
            end_line=node.end_lineno or node.lineno,
            function=self.ctx.function_name(node),
            variable=variable,
            construction="dynamic",
            dynamic_reason=reason,
            source_fragment=_unparse(node),
            call_sites=[site],
        )
        self.queries[id(node)] = query
        self._consume(node)

    def _check_augmented(self, query: ExtractedQuery, name: str, assignment: _Assignment) -> None:
        """A variable later extended with ``+=`` cannot be analyzed from its first assignment alone."""
        scope = id(self.ctx.scope_of(assignment.value))
        lines = [ln for ln in self.ctx.augmented.get(scope, {}).get(name, []) if ln > assignment.line]
        if lines and not query.is_dynamic:
            query.dynamic_reason = (
                f"`{name}` is extended with `+=` on line(s) {', '.join(map(str, lines))}; "
                "the final SQL depends on runtime control flow"
            )
            query.source_fragment = query.sql
            query.construction = "dynamic"


def _merge_text(segments: list[Segment]) -> list[Segment]:
    merged: list[Segment] = []
    for seg in segments:
        if merged and seg.kind == "text" and merged[-1].kind == "text":
            merged[-1] = Segment("text", merged[-1].value + seg.value)
        else:
            merged.append(seg)
    return merged


def extract_queries(source: str, filename: str = "<input>") -> list[ExtractedQuery]:
    """Return the SQL queries found in Python ``source`` without executing it."""
    return Extractor(source, filename).run()
