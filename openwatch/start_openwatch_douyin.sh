#!/bin/sh
cd "$(dirname "$0")"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"

# The OpenWatch Collector Chrome extension owns the logged-in browser context
# and sends sanitized snapshots to this localhost bridge. Do not launch a second profile.
PYTHON=.venv/bin/python3
[ -x "$PYTHON" ] || PYTHON=python3
exec "$PYTHON" openwatch.py douyin bridge
