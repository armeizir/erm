#!/usr/bin/env bash
set -euo pipefail
umask 077
PACKAGE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE="${1:---check}"
case "$MODE" in --check|--apply|--verify|--deactivate) ;; *) echo "Usage: bash install.sh --check|--apply|--verify|--deactivate" >&2; exit 2;; esac
if [[ ! -f manage.py ]]; then echo 'ERROR: Jalankan dari direktori yang berisi manage.py dengan virtualenv PRISMA aktif.' >&2; exit 2; fi
PYTHON="${PYTHON:-python}"
export AWARENESS_PACKAGE_DIR="$PACKAGE_DIR" AWARENESS_MODE="$MODE"
"$PYTHON" manage.py shell -c 'import os; from pathlib import Path; p=Path(os.environ["AWARENESS_PACKAGE_DIR"])/"seed_awareness.py"; exec(compile(p.read_text(encoding="utf-8"), str(p), "exec"), {"__name__":"__main__"})'
