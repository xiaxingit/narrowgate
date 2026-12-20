#!/bin/sh
cd "$(dirname "$0")"

# The OpenWatch Collector Chrome extension owns the logged-in browser context
# and sends sanitized snapshots to this localhost bridge. Do not launch a second profile.
exec python3 openwatch.py douyin bridge
