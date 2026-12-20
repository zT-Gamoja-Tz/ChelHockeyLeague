#!/usr/bin/env bash
# One-step site update: build -> check data -> render-test the site -> publish data.json.
# Usage: scripts/update.sh <season-workbook.xlsx>
# Nothing is written to data.json unless every check passes.
set -euo pipefail
cd "$(dirname "$0")/.."
XLSX="${1:?usage: scripts/update.sh <workbook.xlsx>}"
mkdir -p build
python3 scripts/build_data.py "$XLSX" data/admin.json build/data.json
python3 scripts/validate.py "$XLSX" build/data.json data/admin.json
STAGE="$(mktemp -d)"
cp -r index.html rules.json logos "$STAGE"/ && cp build/data.json "$STAGE"/data.json
python3 scripts/smoke_test.py "$STAGE"
rm -rf "$STAGE"
cp build/data.json data.json
echo "PASSED: data.json updated. Commit and push to publish."
