#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
PYTEST_BIN="${PYTEST_BIN:-pytest}"
RUFF_BIN="${RUFF_BIN:-ruff}"

if [ -x ".venv/bin/python" ] && [ "${PYTHON_BIN}" = "python3" ]; then
  PYTHON_BIN=".venv/bin/python"
fi
if [ -x ".venv/bin/pytest" ] && [ "${PYTEST_BIN}" = "pytest" ]; then
  PYTEST_BIN=".venv/bin/pytest"
fi
if [ -x ".venv/bin/ruff" ] && [ "${RUFF_BIN}" = "ruff" ]; then
  RUFF_BIN=".venv/bin/ruff"
fi

echo "==> 1/6 Ruff lint"
"$RUFF_BIN" check app tests scripts

echo "==> 2/6 Pytest (64-pair state machine, 100-lead dedup/import, 50x5 concurrency, outbox/HMAC, vault/privacy, JWT/scope)"
"$PYTEST_BIN" -v --cov=app --cov-report=term-missing

echo "==> 3/6 Generate 100 synthetic leads & run independent SQL reconciliation (AC1)"
"$PYTHON_BIN" scripts/generate_leads_100.py
rm -f ./workbench_verify.db
DATABASE_URL="sqlite:///./workbench_verify.db" "$PYTHON_BIN" scripts/reconcile_sql.py \
  --database-url "sqlite:///./workbench_verify.db" \
  --bootstrap-local
rm -f ./workbench_verify.db ./workbench_verify.db-wal ./workbench_verify.db-shm

echo "==> 4/6 Audit Python & NPM production dependency licenses (zero GPL/AGPL/LGPL/MPL)"
if [ -f web/package-lock.json ]; then
  "$PYTHON_BIN" scripts/check_licenses.py --prod-from pyproject.toml --npm-lock web/package-lock.json --min-count 10
else
  "$PYTHON_BIN" scripts/check_licenses.py --prod-from pyproject.toml --min-count 10
fi

echo "==> 5/6 Export & validate OpenAPI 3.1 schema"
"$PYTHON_BIN" scripts/export_openapi.py

if [ -d web ] && [ -f web/package.json ] && [ "${SKIP_WEB_BUILD:-0}" != "1" ]; then
  echo "==> 6/6 Build PC React + Ant Design frontend"
  (cd web && npm run build)
fi

echo "==> ALL VERIFICATION CHECKS PASSED!"
