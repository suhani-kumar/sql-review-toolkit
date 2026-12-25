"""Deterministic rules applied to a parsed SQL statement.

Each rule reports what it saw (evidence), why it can matter, and what context
would change the conclusion. Rules never claim facts about table sizes,
indexes, clustering, or execution plans: none of that is visible in a Python file.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from sqlglot import exp
from sqlglot.optimizer.scope import ScopeType, traverse_scope
from sqlglot.tokens import Token, TokenType

from .models import Confidence, Finding, Severity

RuleFn = Callable[["RuleContext"], Iterator[Finding]]


class RuleContext:
    def __init__(self, statement: exp.Expression, tokens: list[Token], dialect: str, render: Callable[[exp.Expression], str]):
        self.statement = statement
        self.tokens = tokens
        self.dialect = dialect
        self.render = render  # expression -> SQL text with placeholders restored
        self.cte_names = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}


# ---------------------------------------------------------------- utilities


def conjuncts(condition: exp.Expression | None) -> list[exp.Expression]:
    """Split a condition on top-level AND (parentheses around an AND are unwrapped)."""
    if condition is None:
        return []
    if isinstance(condition, exp.Paren) and isinstance(condition.this, exp.And):
        return conjuncts(condition.this)
    if isinstance(condition, exp.And):
        return conjuncts(condition.this) + conjuncts(condition.expression)
    return [condition]


def source_name(node: exp.Expression) -> str:
    return (node.alias_or_name or "").lower()


def select_sources(select: exp.Select) -> tuple[list[exp.Expression], list[exp.Join]]:
    from_ = select.args.get("from_") or select.args.get("from")
    base = [from_.this] if from_ is not None else []
    return base, list(select.args.get("joins") or [])


def own_columns(node: exp.Expression) -> list[exp.Column]:
    """Columns in ``node`` excluding those inside nested subqueries."""
    result = []
    for col in node.find_all(exp.Column):
        parent = col.parent
        nested = False
        while parent is not None and parent is not node:
            if isinstance(parent, (exp.Subquery, exp.Select)):
                nested = True
                break
            parent = parent.parent
        if not nested:
            result.append(col)
    return result


def link_status(predicates: list[exp.Expression], target: str, others: set[str]) -> tuple[bool | None, list[exp.Expression]]:
    """Whether ``predicates`` relate ``target`` to any of ``others``.

    Returns (True, linking predicates), (False, []) when every column is
    qualified and none links, or (None, []) when unqualified columns make the
    answer undeterminable without a schema.
    """
    linking = []
    unqualified = False
    for pred in predicates:
        tables = set()
        for col in own_columns(pred):
            if col.table:
                tables.add(col.table.lower())
            else:
                unqualified = True
        if target in tables and tables & others:
            linking.append(pred)
    if linking:
        return True, linking
    return (None if unqualified else False), []


def is_join_marked(select: exp.Select) -> bool:
    """Snowflake/Oracle ``(+)`` outer-join markers turn a comma join into an outer join."""
    return any(col.args.get("join_mark") for col in select.find_all(exp.Column))


def explicit_cross_keyword(join: exp.Join, tokens: list[Token]) -> bool:
    """True if the SQL text spells ``CROSS JOIN`` for this join.

    sqlglot represents both ``a CROSS JOIN b`` and ``a JOIN b`` (no ON) as
    kind=CROSS, so the original tokens are consulted to tell them apart.
    """
    start = None
    for ident in join.this.find_all(exp.Identifier):
        pos = ident.meta.get("start")
        if pos is not None and (start is None or pos < start):
            start = pos
    if start is None:
        return False
    join_token_index = None
    for i, tok in enumerate(tokens):
        if tok.start >= start:
            break
        if tok.token_type == TokenType.JOIN:
            join_token_index = i
    if join_token_index is None or join_token_index == 0:
        return False
    return tokens[join_token_index - 1].token_type == TokenType.CROSS


def at_most_one_row(node: exp.Expression, cte_bodies: dict[str, exp.Expression]) -> bool:
    """Conservative structural check: aggregate without GROUP BY, LIMIT 1, or a one-row VALUES."""
    if isinstance(node, exp.Table) and node.name.lower() in cte_bodies:
        node = cte_bodies[node.name.lower()]
    if isinstance(node, exp.Subquery):
        node = node.this
    if isinstance(node, exp.Values):
        return len(node.expressions) == 1
    if isinstance(node, exp.Select):
        limit = node.args.get("limit")
        if limit is not None and limit.expression is not None and limit.expression.sql() == "1":
            return True
        if not node.args.get("group") and node.expressions and all(
            isinstance(e.unalias(), exp.AggFunc) for e in node.expressions
        ):
            return True
    return False


# -------------------------------------------------------------------- rules


def rule_select_star(ctx: RuleContext) -> Iterator[Finding]:
    for select in ctx.statement.find_all(exp.Select):
        stars = [
            p for p in select.expressions
            if isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))
        ]
        if not stars:
            continue
        if select.find_ancestor(exp.Exists):
            continue  # EXISTS ignores the projection; SELECT * there is idiomatic
        base, joins = select_sources(select)
        sources = base + [j.this for j in joins]
        names = ", ".join(f"`{ctx.render(s)}`" for s in sources) or "no FROM clause"
        evidence = f"A SELECT reading from {names} projects `{', '.join(ctx.render(s) for s in stars)}`."
        star_subject = ",".join(sorted(source_name(s) for s in sources))
        bounded = sources and all(
            (isinstance(s, exp.Table) and s.name.lower() in ctx.cte_names) or isinstance(s, exp.Subquery)
            for s in sources
        )
        if bounded:
            yield Finding(
                "select-star",
                "SELECT * over CTE or derived table",
                Severity.INFO,
                Confidence.HIGH,
                evidence,
                "The star reads from CTEs/derived tables defined in this statement, so the returned columns are "
                "bounded by those inner projections rather than by a base table's full schema.",
                "Usually fine. List columns explicitly if the consumer depends on a stable column order.",
                context="Often intentional as the final step of a CTE pipeline.",
                subject=star_subject,
            )
            continue
        in_insert = select.find_ancestor(exp.Insert) is not None
        yield Finding(
            "select-star",
            "SELECT * reads every column",
            Severity.MEDIUM,
            Confidence.HIGH,
            evidence,
            "All columns of the source are returned, including any the caller does not use. On columnar engines "
            "such as Snowflake the cost grows with the number of columns scanned, and the result shape changes "
            "whenever the table schema changes."
            + (" Inside INSERT ... SELECT, column order coupling between the two tables is a correctness risk." if in_insert else ""),
            "Replace `*` with the columns the caller needs. The required column list cannot be determined "
            "from this file, so no rewrite is suggested.",
            context="Table width and which columns the Python code reads afterwards are not known statically.",
            subject=star_subject,
        )


def rule_joins(ctx: RuleContext) -> Iterator[Finding]:
    cte_bodies = {cte.alias_or_name.lower(): cte.this for cte in ctx.statement.find_all(exp.CTE)}
    where_cache: dict[int, list[exp.Expression]] = {}
    for select in ctx.statement.find_all(exp.Select):
        base, joins = select_sources(select)
        seen = {source_name(b) for b in base}
        for join in joins:
            name = source_name(join.this)
            kind, side, method = join.kind, join.side, join.method
            on, using = join.args.get("on"), join.args.get("using")
            rendered = ctx.render(join)
            if method:  # NATURAL / ASOF etc. carry their own matching semantics
                seen.add(name)
                continue
            if kind == "CROSS" and on is None and not using:
                if explicit_cross_keyword(join, ctx.tokens):
                    single = at_most_one_row(join.this, cte_bodies)
                    yield Finding(
                        "explicit-cross-join",
                        "Explicit CROSS JOIN",
                        Severity.INFO if single else Severity.LOW,
                        Confidence.HIGH,
                        f"`{rendered}`" + (" — the joined relation is structurally at most one row." if single else "."),
                        "A CROSS JOIN returns every combination of rows. The keyword states that this is deliberate.",
                        "Keep it if a Cartesian product is intended; otherwise use an INNER JOIN with a predicate.",
                        context="Commonly intentional: attaching a one-row parameter/aggregate CTE, or building a "
                        "grid such as dates × entities. Output size is the product of both inputs' row counts.",
                        subject=name,
                    )
                else:
                    yield Finding(
                        "join-without-predicate",
                        "JOIN without ON or USING",
                        Severity.HIGH,
                        Confidence.HIGH,
                        f"`{rendered}` has no join condition.",
                        "The parser treats a JOIN with no condition as a cross join. Depending on the engine this "
                        "is either rejected or returns every combination of rows, which is rarely what a bare JOIN intends.",
                        "Add the intended ON condition, or write CROSS JOIN if a Cartesian product is intended.",
                        subject=name,
                    )
                seen.add(name)
                continue
            if not kind and not side and on is None and not using:  # comma join (kind is '' in sqlglot 30)
                preds = where_cache.setdefault(id(select), conjuncts((select.args.get("where") or exp.Where()).this))
                status, linking = link_status(preds, name, seen)
                if is_join_marked(select):
                    status = True  # (+) outer-join syntax; the predicate exists in WHERE
                if status is True:
                    yield Finding(
                        "implicit-join-syntax",
                        "Comma join with predicate in WHERE",
                        Severity.LOW,
                        Confidence.HIGH,
                        f"`{name}` is joined with a comma; WHERE links it via "
                        + ", ".join(f"`{ctx.render(p)}`" for p in linking) + ".",
                        "This is an inner join written in implicit syntax. Results are correct as written, but the "
                        "join condition is easy to lose when the WHERE clause is edited, which would silently "
                        "turn it into a Cartesian product.",
                        "Use explicit `JOIN ... ON` syntax.",
                        subject=name,
                    )
                elif status is False:
                    yield Finding(
                        "implicit-cross-join",
                        "Comma join with no linking predicate (Cartesian product)",
                        Severity.HIGH,
                        Confidence.HIGH,
                        f"`{name}` is joined with a comma and no WHERE predicate references both `{name}` and "
                        f"another source ({', '.join(sorted(seen))}).",
                        "Every row of one side is paired with every row of the other. All columns in WHERE are "
                        "qualified, so no hidden link through an unqualified column is possible.",
                        "Add the join predicate, or write CROSS JOIN explicitly if the product is intended.",
                        subject=name,
                    )
                else:
                    yield Finding(
                        "implicit-cross-join",
                        "Comma join whose linking predicate could not be confirmed",
                        Severity.MEDIUM,
                        Confidence.LOW,
                        f"`{name}` is joined with a comma; WHERE contains unqualified columns, so it is unclear "
                        "whether any predicate links it to the other sources.",
                        "If no predicate relates the tables, the result is a Cartesian product.",
                        "Qualify columns with table aliases and use explicit `JOIN ... ON` syntax.",
                        context="Resolving unqualified columns requires the table schemas.",
                        subject=name,
                    )
                seen.add(name)
                continue
            if on is not None:
                status, _ = link_status(conjuncts(on), name, seen)
                if status is False:
                    yield Finding(
                        "join-predicate-not-linking",
                        "Join condition does not relate the joined tables",
                        Severity.HIGH if not own_columns(on) else Severity.MEDIUM,
                        Confidence.HIGH,
                        f"`{rendered}`: no condition compares a column of `{name}` with a column of "
                        f"{', '.join(sorted(seen))}.",
                        "A join whose ON clause only filters one side (or is constant, such as `ON TRUE` / `ON 1 = 1`) "
                        "pairs each row with every qualifying row of the other side.",
                        "Add a condition relating the two tables, or use CROSS JOIN if the product is intended.",
                        subject=name,
                    )
            seen.add(name)


_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.In, exp.Like, exp.ILike)
_NOT_WRAPPERS = (exp.Connector, exp.Predicate, exp.Binary, exp.Subquery, exp.AggFunc, exp.Window)


def _filtered_side_wrappers(cmp: exp.Expression) -> tuple[exp.Expression | None, list[exp.Expression]]:
    left = cmp.this
    if isinstance(cmp, exp.Between):
        others = [cmp.args.get("low"), cmp.args.get("high")]
    elif isinstance(cmp, exp.In):
        others = list(cmp.expressions) + ([cmp.args["query"]] if cmp.args.get("query") else [])
    else:
        others = [cmp.expression]
    return left, [o for o in others if o is not None]


def rule_function_on_filtered_column(ctx: RuleContext) -> Iterator[Finding]:
    seen: set[int] = set()
    for where in ctx.statement.find_all(exp.Where):
        for cmp in where.find_all(*_COMPARISONS):
            if id(cmp) in seen:
                continue
            seen.add(id(cmp))
            sides = [_filtered_side_wrappers(cmp)]
            if not isinstance(cmp, (exp.Between, exp.In)):
                sides.append((cmp.expression, [cmp.this]))  # constant on the left: '2024' = DATE(ts)
            for side, others in sides:
                if side is None or not isinstance(side, (exp.Func, exp.Cast)) or isinstance(side, _NOT_WRAPPERS):
                    continue
                if not side.find(exp.Column) or any(o.find(exp.Column) for o in others):
                    continue  # column-to-column comparisons are join-like, not filters
                columns = sorted({ctx.render(c) for c in side.find_all(exp.Column)})
                func_name = side.name if isinstance(side, exp.Anonymous) else side.key
                func_subject = f"{func_name.lower()}:" + ",".join(
                    sorted({f"{c.table}.{c.name}".lower() for c in side.find_all(exp.Column)})
                )
                yield Finding(
                    "function-on-filter-column",
                    "Function applied to a filtered column",
                    Severity.MEDIUM,
                    Confidence.MEDIUM,
                    f"`{ctx.render(cmp)}` wraps {', '.join(f'`{c}`' for c in columns)} in "
                    f"`{ctx.render(side)}` (expression shown as normalized by the parser).",
                    "The filter compares a computed value instead of the stored column. Depending on the engine "
                    "this can limit index use or, on Snowflake, micro-partition pruning, so more data may be read.",
                    "Where semantics allow, compare the raw column to a range, e.g. `ts >= '2024-01-01' AND ts < "
                    "'2024-01-02'` instead of `DATE(ts) = '2024-01-01'`. Check data types, time zones, NULL "
                    "handling, and collation before changing it; no automatic rewrite is suggested.",
                    context="Whether pruning or index use is actually affected depends on table size, clustering, "
                    "and the engine's optimizer, none of which is visible here.",
                    subject=func_subject,
                )
                break


def rule_missing_where(ctx: RuleContext) -> Iterator[Finding]:
    stmt = ctx.statement
    if isinstance(stmt, (exp.Update, exp.Delete)):
        if stmt.args.get("where") is None:
            target = ctx.render(stmt.this) if stmt.this is not None else "the target table"
            yield Finding(
                "unfiltered-mutation",
                f"{type(stmt).__name__.upper()} without WHERE affects every row",
                Severity.HIGH,
                Confidence.HIGH,
                f"`{type(stmt).__name__.upper()}` on `{target}` has no WHERE clause.",
                "Every row of the target table is modified or removed.",
                "Confirm this is intended. If it is a full refresh, consider making that explicit (e.g. TRUNCATE "
                "or a documented comment); otherwise add the intended filter.",
                context="May be intentional for staging-table resets or full reloads.",
            )
        return
    select = stmt if isinstance(stmt, exp.Select) else None
    if select is None:
        return
    base, joins = select_sources(select)
    reads_base_table = any(isinstance(s, exp.Table) and s.name.lower() not in ctx.cte_names for s in base)
    has_modifier = any(select.args.get(k) for k in ("where", "limit", "group", "qualify", "having"))
    aggregates = any(e.find(exp.AggFunc) for e in select.expressions)
    if reads_base_table and not has_modifier and not aggregates and not joins:
        table = ", ".join(ctx.render(s) for s in base)
        yield Finding(
            "no-where-clause",
            "Query reads a table without a filter",
            Severity.INFO,
            Confidence.LOW,
            f"The outer SELECT reads `{table}` with no WHERE, LIMIT, GROUP BY, or QUALIFY.",
            "All rows are returned. That is correct for small lookup tables, full exports, or when the caller "
            "needs every row, and expensive when the table is large.",
            "If only a subset is needed, filter in SQL rather than in Python.",
            context="Context-dependent: table size and the caller's intent are not visible in the source file.",
        )


def rule_correlated_subquery(ctx: RuleContext) -> Iterator[Finding]:
    for scope in traverse_scope(ctx.statement):
        if scope.scope_type != ScopeType.SUBQUERY:
            continue
        inner = {name.lower() for name in scope.sources}
        correlated = [c for c in scope.external_columns if c.table and c.table.lower() not in inner]
        if not correlated:
            continue
        subquery = scope.expression
        in_select_list = subquery.find_ancestor(exp.Select, exp.Where) is not None and isinstance(
            subquery.find_ancestor(exp.Select, exp.Where), exp.Select
        )
        in_exists = subquery.find_ancestor(exp.Exists) is not None
        refs = ", ".join(sorted({f"`{ctx.render(c)}`" for c in correlated}))
        refs_subject = ",".join(sorted({f"{c.table}.{c.name}".lower() for c in correlated}))
        if in_exists:
            explanation = (
                "A correlated EXISTS / NOT EXISTS is the idiomatic semi-join form; optimizers commonly execute it "
                "as a join."
            )
            recommendation = "No change needed unless profiling shows a problem."
        elif in_select_list:
            explanation = (
                "A scalar subquery in the SELECT list is logically evaluated per outer row. Many optimizers "
                "decorrelate it, but support varies (Snowflake restricts some correlated forms)."
            )
            recommendation = (
                "Consider a LEFT JOIN to a pre-aggregated CTE. Not rewritten automatically: equivalence requires "
                "the subquery to return at most one row per key, and COUNT-style aggregates return 0 instead of "
                "NULL for missing keys only in the subquery form."
            )
        else:
            explanation = "The subquery references the outer query, so it is logically evaluated per outer row."
            recommendation = "Consider expressing it as a join or EXISTS if profiling shows a problem."
        yield Finding(
            "correlated-subquery",
            "Correlated subquery",
            Severity.LOW if in_select_list else Severity.INFO,
            Confidence.HIGH,
            f"`{ctx.render(subquery)[:160]}` references outer column(s) {refs}.",
            explanation,
            recommendation,
            context="Context-dependent: actual cost depends on the optimizer and execution plan.",
            subject=refs_subject,
        )


RULES: list[RuleFn] = [
    rule_select_star,
    rule_joins,
    rule_function_on_filtered_column,
    rule_missing_where,
    rule_correlated_subquery,
]
