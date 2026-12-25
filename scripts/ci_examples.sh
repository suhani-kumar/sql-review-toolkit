#!/usr/bin/env bash
# Run the documented example commands and assert their EXACT exit codes and key output.
#
# Exit codes: 0 report produced; 1 --fail-on threshold reached; 2 invalid input or arguments;
# 3 internal error. Checking the exact code (not just "non-zero") means a crash (3) or a usage
# error (2) cannot satisfy a check that expects findings (1), and vice versa. Each check also
# requires a marker in the output so the right condition produced the code.
#
# Usage: bash scripts/ci_examples.sh   (run from the repository root; set SQL_REVIEW to override)
set -uo pipefail

SQL_REVIEW="${SQL_REVIEW:-sql-review}"
REV=examples/revision
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
failures=0

# check NAME EXPECTED_EXIT EXPECTED_TEXT -- COMMAND...
check() {
  local name="$1" expected="$2" text="$3"
  shift 4
  "$@" >"$tmp/out" 2>"$tmp/err"
  local code=$?
  if [[ "$code" -ne "$expected" ]]; then
    echo "FAIL $name: exit $code, expected $expected"
    sed 's/^/    /' "$tmp/err" | head -20
    failures=$((failures + 1))
  elif ! grep -qF -- "$text" "$tmp/out" "$tmp/err"; then
    echo "FAIL $name: exit $code as expected, but output lacks: $text"
    failures=$((failures + 1))
  else
    echo "ok   $name (exit $code)"
  fi
}

# Single-file mode (documented in the README).
check "single file report" 0 "**Queries found:** 16" -- \
  "$SQL_REVIEW" examples/orders_app/reporting.py
check "single file --fail-on high" 1 "DELETE without WHERE" -- \
  "$SQL_REVIEW" examples/orders_app/reporting.py --fail-on high

# Comparison: clean revision succeeds even with a persisting HIGH finding.
check "clean comparison" 0 "0 introduced · 1 resolved · 3 persisting" -- \
  "$SQL_REVIEW" "$REV/after_clean.py" --baseline "$REV/before.py" --fail-on high

# Comparison: introduced HIGH finding fails. '--on-uncertain report' isolates the introduced
# finding from the example's comparison uncertainty, so only the introduced finding can cause exit 1.
check "introduced high fails" 1 '`implicit-cross-join` | HIGH' -- \
  "$SQL_REVIEW" "$REV/after.py" --baseline "$REV/before.py" --fail-on high --on-uncertain report
check "introduced high fails (default policy)" 1 "2 introduced" -- \
  "$SQL_REVIEW" "$REV/after.py" --baseline "$REV/before.py" --fail-on high

# Successful comparison without --fail-on returns 0 despite findings.
check "comparison without --fail-on" 0 "2 introduced" -- \
  "$SQL_REVIEW" "$REV/after.py" --baseline "$REV/before.py"

# Invalid input returns the documented error code 2.
check "missing baseline" 2 "does not exist" -- \
  "$SQL_REVIEW" "$REV/after.py" --baseline "$REV/does_not_exist.py"
check "non-Python baseline" 2 "is not a .py file" -- \
  "$SQL_REVIEW" "$REV/after.py" --baseline README.md
check "option misuse" 2 "requires --baseline" -- \
  "$SQL_REVIEW" "$REV/after.py" --similarity-threshold 0.9

if [[ "$failures" -ne 0 ]]; then
  echo "$failures example check(s) failed"
  exit 1
fi
echo "all example checks passed"
