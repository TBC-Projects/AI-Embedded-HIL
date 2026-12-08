#!/bin/sh
set -eu

# Resolve the dashboard relative to this script, even when launched from elsewhere.
cd "$(dirname "$0")/src/dashboard"

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "Install Node.js 22.14 or newer with npm, then run this script again." >&2
  exit 1
fi

if [ ! -x node_modules/.bin/vite ]; then
  npm ci
fi

exec npm run dev -- "$@"
