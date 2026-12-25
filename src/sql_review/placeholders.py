"""Swap visible Python interpolation placeholders for parser-safe tokens and back.

``{start_date}`` or ``%(name)s`` are not SQL, so they are replaced with
identifier-like tokens (``__ph0__``) before parsing. Each token can stand in
for a value or an identifier. Any SQL text generated afterwards has the tokens
mapped back to the original placeholder text, so suggested SQL keeps them.
"""

from __future__ import annotations

from dataclasses import dataclass

from .extract import split_pyformat
from .models import ExtractedQuery, Segment

TOKEN = "__ph{}__"


@dataclass
class PreparedSQL:
    text: str
    tokens: dict[str, str]  # token -> original placeholder text

    def restore(self, sql: str) -> str:
        # Replace longer tokens first so __ph1__ never clobbers part of __ph10__.
        for token in sorted(self.tokens, key=len, reverse=True):
            sql = sql.replace(token, self.tokens[token])
        return sql


def prepare(query: ExtractedQuery) -> PreparedSQL:
    segments: list[Segment] = list(query.segments)
    # A plain literal executed with a bind-parameter argument uses DB-API
    # "pyformat" placeholders (%s / %(name)s); expose them for tokenization.
    if query.construction != "%-format" and any(site.has_params for site in query.call_sites):
        expanded: list[Segment] = []
        for seg in segments:
            expanded.extend(split_pyformat(seg.value) if seg.kind == "text" else [seg])
        segments = expanded

    parts: list[str] = []
    tokens: dict[str, str] = {}
    for seg in segments:
        if seg.kind == "placeholder":
            token = TOKEN.format(len(tokens))
            tokens[token] = seg.value
            parts.append(token)
        else:
            parts.append(seg.value)
    return PreparedSQL("".join(parts), tokens)
