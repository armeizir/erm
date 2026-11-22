#!/usr/bin/env bash
# Source-only export of the committed tree (HEAD). git archive packs tracked files only, so data that is
# not in git (private_evidence/, private_*, media/, db.sqlite3, .env, backups) cannot end up in the ZIP
# (R1-N21 / C11). Uncommitted changes are not included: commit first.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUTPUT="${1:-$ROOT/riskproject_clean_${STAMP}.zip}"

# Fail closed if a sensitive artifact was ever committed. The check reads the committed tree itself (no
# unzip needed) and tells grep's three outcomes apart: a match or any error (a missing tool, a git
# failure) stops the export; only "no match" lets it through.
TREE="$(git -C "$ROOT" ls-tree -r --name-only HEAD)"
set +e
printf '%s\n' "$TREE" | grep -E '(^|/)(\.env|[^/]*\.(sqlite3|sqlite3\..*|dump|sql|sql\.gz))$' >/dev/null
rc=$?
set -e
case $rc in
  0) echo 'ERROR: sensitive data artifact detected in clean export.' >&2; exit 1 ;;
  1) ;;
  *) echo 'ERROR: could not check the export for sensitive files.' >&2; exit 1 ;;
esac

mkdir -p "$(dirname "$OUTPUT")"
rm -f "$OUTPUT"
git -C "$ROOT" archive --format=zip --prefix=riskproject/ -o "$OUTPUT" HEAD
echo "$OUTPUT"
