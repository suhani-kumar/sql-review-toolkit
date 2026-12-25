"""Command-line entry point: ``sql-review path/to/file.py [--baseline old.py]``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlglot.dialects.dialect import Dialect

from . import __version__
from .analyze import DEFAULT_DIALECT, analyze_source
from .compare import DEFAULT_SIMILARITY, UNCERTAINTY_POLICIES, compare_reports
from .compare_report import render_comparison_json, render_comparison_markdown
from .models import FileReport, Severity
from .report import render_json, render_markdown

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE, EXIT_INTERNAL = 0, 1, 2, 3


class _InputError(Exception):
    pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sql-review",
        description="Statically review SQL embedded in a Python file. Files are parsed, never executed.",
    )
    parser.add_argument("file", type=Path, help="Python file to analyze (the revised file when --baseline is given)")
    parser.add_argument("-o", "--output", type=Path, help="write the report to this path instead of stdout")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument(
        "--dialect", default=DEFAULT_DIALECT,
        help=f"sqlglot dialect used to parse SQL (default: {DEFAULT_DIALECT}; the only dialect the rules are tested on)",
    )
    parser.add_argument(
        "--fail-on", choices=("high", "medium", "low", "info"),
        help="exit with status 1 if any finding is at or above this severity, or if any query could not be "
        "analyzed. With --baseline: only newly introduced findings and new or newly unanalyzable queries count",
    )
    parser.add_argument(
        "--baseline", type=Path, metavar="PATH",
        help="earlier version of the file; report introduced, resolved, and persisting findings",
    )
    parser.add_argument(
        "--similarity-threshold", type=float, metavar="RATIO",
        help=f"with --baseline: minimum text similarity (0-1) for pairing edited queries that have no unique "
        f"function/variable match (default: {DEFAULT_SIMILARITY})",
    )
    parser.add_argument(
        "--on-uncertain", choices=UNCERTAINTY_POLICIES,
        help="with --baseline and --fail-on: 'fail' (default) also exits 1 for comparison uncertainty, i.e. "
        "ambiguous revised queries with a finding at or above the threshold and new or newly unanalyzable revised "
        "queries; 'report' lists them without affecting the exit status",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _analyze_file(path: Path, dialect: str) -> FileReport:
    if not path.is_file():
        raise _InputError(f"{path} does not exist or is not a file")
    if path.suffix != ".py":
        raise _InputError(f"{path} is not a .py file; SQL extraction requires Python source")
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _InputError(f"cannot read {path}: {exc}") from exc
    try:
        return analyze_source(source, str(path), dialect=dialect)
    except SyntaxError as exc:
        raise _InputError(f"{path} is not valid Python (line {exc.lineno}): {exc.msg}") from exc
    except ValueError as exc:  # e.g. unknown sqlglot dialect
        raise _InputError(str(exc)) from exc


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)  # argparse exits with status 2 on invalid arguments
    if args.similarity_threshold is not None:
        if args.baseline is None:
            parser.error("--similarity-threshold requires --baseline")
        if not 0.0 < args.similarity_threshold <= 1.0:
            parser.error("--similarity-threshold must be greater than 0 and at most 1")
    if args.on_uncertain is not None and (args.baseline is None or args.fail_on is None):
        parser.error("--on-uncertain requires --baseline and --fail-on")
    try:
        Dialect.get_or_raise(args.dialect)  # reject unknown dialects even when a file contains no SQL
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        return _run(args)
    except Exception as exc:  # never let a crash exit with 1, which means "findings at threshold"
        print(f"internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_INTERNAL


def _run(args: argparse.Namespace) -> int:

    try:
        baseline = _analyze_file(args.baseline, args.dialect) if args.baseline else None
        report = _analyze_file(args.file, args.dialect)
    except _InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    threshold = Severity(args.fail_on) if args.fail_on else None
    if baseline is not None:
        comparison = compare_reports(baseline, report, args.similarity_threshold or DEFAULT_SIMILARITY)
        render = render_comparison_json if args.format == "json" else render_comparison_markdown
        text = render(comparison)
        failing = threshold is not None and comparison.should_fail(threshold, args.on_uncertain or "fail")
    else:
        text = render_json(report) if args.format == "json" else render_markdown(report)
        failing = threshold is not None and (
            any(f.severity.rank >= threshold.rank for a in report.analyses for f in a.findings) or bool(report.unanalyzed)
        )

    if args.output:
        try:
            args.output.write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write {args.output}: {exc}", file=sys.stderr)
            return EXIT_USAGE
        print(f"Report written to {args.output}", file=sys.stderr)
    else:
        print(text)
    return EXIT_FINDINGS if failing else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
