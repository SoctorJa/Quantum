#!/usr/bin/env bash
# Non-interactive daily run using the project venv. Exit code 0 on success.
set -euo pipefail
cd "$(dirname "$0")"
exec ./venv/bin/python -m daily.run "$@"
