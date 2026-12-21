#!/bin/sh
# Offline validation for a trusted Linux checkout. No installation or publication.
set -eu
cd "$(dirname "$0")/.."
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
test -x /usr/bin/bwrap
test -x /usr/bin/prlimit
"${PYTHON:-python3}" -B - <<'PY'
import sys
from importlib.metadata import version
from pathlib import Path

if sys.version_info[:2] != (3, 11):
    raise SystemExit('expected Python 3.11')
for requirement in Path('requirements.txt').read_text().splitlines():
    name, expected = requirement.split('==')
    if version(name) != expected:
        raise SystemExit(f'expected {requirement}')
PY
ruff check .
ruff format --check .
./data-gen test
