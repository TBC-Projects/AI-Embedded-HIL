#!/bin/sh
set -eu

cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi

requirements=src/orchestration/requirements.txt
installed=.venv/orchestration-requirements.txt
if ! cmp -s "$requirements" "$installed"; then
  .venv/bin/python -m pip install -r "$requirements"
  cp "$requirements" "$installed"
fi

exec .venv/bin/python -m uvicorn src.orchestration.main:app \
  --reload --host 127.0.0.1 --port 8000 "$@"
