#!/usr/bin/env bash
# Run all the backend tests in two parallel parts, then examine the coverage of the two parts.
# The script fails if a part fails, or if the coverage is less than fail_under in pyproject.toml.
#
# Start the database first: docker compose -f docker-compose.test.yml up -d --wait
# Each part has its own database. The script makes the second database if it is not there.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../backend" || exit 1

url_a="${JG_TEST_DATABASE_URL:-postgresql+psycopg://jg:jg@localhost:5433/jg_test}"
# Put the suffix before a query part, for example ?sslmode=disable (m120).
base="${url_a%%\?*}"
url_b="${base}_b${url_a#"$base"}"
name_b="${base##*/}_b"

# Part B has the files and the folders in this list. Each other test file goes to part A, so no
# test is lost. The list gives the two parts almost the same time. Change it if one part becomes slow.
part_b=" tests/quote/test_match.py tests/quote/test_parts.py tests/search tests/ocr tests/texts tests/testing tests/intake "

a=()
b=()
while IFS= read -r file; do
  if [[ "$part_b" == *" $file "* || "$part_b" == *" ${file%/*} "* ]]; then b+=("$file"); else a+=("$file"); fi
done < <(find tests \( -name 'test_*.py' -o -name '*_test.py' \) | sort)

uv run python - "$url_a" "$name_b" <<'PY' || exit 1
import sys

import psycopg
from psycopg import sql

url, name = sys.argv[1].replace("+psycopg", "", 1), sys.argv[2]
with psycopg.connect(url, autocommit=True) as connection:
    row = connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    if row is None:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
PY

work="$(mktemp -d)"
trap 'jobs -p | xargs -r kill 2>/dev/null; rm -rf "$work"' EXIT

run_part() { # <name> <database URL> <test files>
  local name="$1" url="$2"
  shift 2
  # The limit applies to the two parts together, so a part alone has no limit.
  # With exec, a stop of the script also stops pytest.
  exec env JG_TEST_DATABASE_URL="$url" COVERAGE_FILE="$work/$name.coverage" \
    uv run pytest -q -p no:cacheprovider --durations=10 \
    --cov --cov-report= --cov-fail-under=0 "$@" >"$work/$name.log" 2>&1
}

run_part a "$url_a" "${a[@]}" &
pid_a=$!
run_part b "$url_b" "${b[@]}" &
pid_b=$!
wait "$pid_a"
status_a=$?
wait "$pid_b"
status_b=$?

for name in a b; do
  echo "== Part $name"
  cat "$work/$name.log"
done

export COVERAGE_FILE="$work/all.coverage"
uv run coverage combine -q "$work/a.coverage" "$work/b.coverage" && uv run coverage report
status_coverage=$?

echo "Exit codes: part a $status_a, part b $status_b, coverage $status_coverage"
((status_a == 0 && status_b == 0 && status_coverage == 0))
