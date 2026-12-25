import json
from pathlib import Path

import pytest

from sql_review.cli import main

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "orders_app" / "reporting.py"


def test_example_report_markdown(capsys):
    assert main([str(EXAMPLE)]) == 0
    out = capsys.readouterr().out
    assert "**Queries found:** 16 (13 analyzed, 3 not fully analyzed)" in out
    assert "| 1 | ACTIVE_ACCOUNTS_SQL (line 12) |" in out
    assert "line 30 (`cursor.execute`), line 35 (`cursor.execute`)" in out
    assert "NOT ANALYZED — dynamic SQL" in out
    assert "NOT ANALYZED — unsupported syntax" in out
    assert "### Suggested SQL (not applied)" in out
    assert "## Analysis limitations" in out


def test_example_report_json(capsys):
    assert main([str(EXAMPLE), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    by_fn = {a["query"]["function"] or a["query"]["variable"]: a for a in data["analyses"]}
    assert by_fn["purge_cancelled"]["classification"] == "mutating"
    assert by_fn["orders_by_day"]["query"]["sql"].strip().endswith("'{run_date}'")
    assert by_fn["call_procedure"]["status"] == "unsupported_syntax"


def test_fail_on_threshold(capsys):
    assert main([str(EXAMPLE), "--fail-on", "high"]) == 1


def test_fail_on_counts_unanalyzed_queries(tmp_path, capsys):
    clean = tmp_path / "clean.py"
    clean.write_text('Q = "SELECT id FROM t WHERE id = 1"\n')
    assert main([str(clean), "--fail-on", "high"]) == 0
    dynamic = tmp_path / "dyn.py"
    dynamic.write_text("def f(cur, sql):\n    cur.execute(sql)\n")
    assert main([str(dynamic), "--fail-on", "high"]) == 1


def test_no_sql_found(tmp_path, capsys):
    empty = tmp_path / "plain.py"
    empty.write_text("x = 1\n")
    assert main([str(empty)]) == 0
    assert "No SQL was found" in capsys.readouterr().out


def test_rejects_non_python_and_invalid_python(tmp_path, capsys):
    txt = tmp_path / "q.sql"
    txt.write_text("SELECT 1")
    assert main([str(txt)]) == 2
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(:\n")
    assert main([str(bad)]) == 2
    assert main([str(tmp_path / "missing.py")]) == 2


def test_output_file(tmp_path, capsys):
    out = tmp_path / "report.md"
    assert main([str(EXAMPLE), "-o", str(out)]) == 0
    assert out.read_text().startswith("# SQL Review Report")


# Regression coverage for error paths that previously had no test.

def test_input_processing_failures_exit_2(tmp_path, capsys):
    good = tmp_path / "ok.py"
    good.write_text("x = 1\n")
    latin = tmp_path / "latin.py"
    latin.write_bytes(b'Q = "\xff\xfe"\n')
    assert main([str(latin)]) == 2  # not UTF-8
    assert main([str(tmp_path)]) == 2  # a directory
    assert main([str(good), "--dialect", "nosuch"]) == 2
    assert main([str(tmp_path / "missing.py"), "--baseline", str(good)]) == 2  # missing revised file
    assert main([str(good), "-o", str(tmp_path / "no" / "such" / "dir.md")]) == 2  # unwritable output
    assert "error:" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["x.py", "--format", "xml"], ["x.py", "--fail-on", "critical"]])
def test_invalid_arguments_exit_2(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2


def test_internal_error_exits_3_not_1(monkeypatch, tmp_path, capsys):
    """An unexpected crash must not be mistaken for '--fail-on threshold reached' (exit 1)."""
    good = tmp_path / "ok.py"
    good.write_text("x = 1\n")

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated bug")

    monkeypatch.setattr("sql_review.cli.compare_reports", boom)
    assert main([str(good), "--baseline", str(good), "--fail-on", "high"]) == 3
    assert "internal error: RuntimeError: simulated bug" in capsys.readouterr().err
