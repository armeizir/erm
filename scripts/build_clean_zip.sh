#!/usr/bin/env bash
# Source-only export of the committed tree (HEAD). git archive packs tracked files only, so data that is
# not in git (private_evidence/, private_*, media/, db.sqlite3, .env, backups) cannot end up in the ZIP
# (R1-N21 / C11). Uncommitted changes are not included: commit first.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUTPUT="${1:-$ROOT/riskproject_clean_${STAMP}.zip}"

mkdir -p "$(dirname "$OUTPUT")"
rm -f "$OUTPUT"
git -C "$ROOT" archive --format=zip --prefix=riskproject/ -o "$OUTPUT" HEAD

# Fail closed if a sensitive artifact was ever committed. grep reads the whole listing (no -q): an early
# exit would SIGPIPE unzip, and under pipefail the check would then pass silently.
if unzip -Z1 "$OUTPUT" | grep -E '(^|/)(\.env|[^/]*\.(sqlite3|sqlite3\..*|dump|sql|sql\.gz))$' >/dev/null; then
  rm -f "$OUTPUT"
  echo 'ERROR: sensitive data artifact detected in clean export.' >&2
  exit 1
fi
echo "$OUTPUT"
