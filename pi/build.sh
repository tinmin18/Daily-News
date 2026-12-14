#!/bin/bash
# Build the current edition on the Pi. Run by cron (see pi/setup.sh).
set -e
REPO="$HOME/daily-news"
SITE="$HOME/morning-report-site"
cd "$REPO"
git pull --ff-only -q || echo "git pull failed; building with the code already here"
echo "=== $(date) ==="
python3 newsroom/build_paper.py --profile newsroom/paper.toml --out "$SITE"
