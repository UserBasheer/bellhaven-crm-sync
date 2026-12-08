#!/usr/bin/env bash
# One command to set up, refresh the review queue, and open the review app (Mac / Linux).
#   ./run.sh            -> setup (first time only) + run pipeline + start app
#   ./run.sh --no-sync  -> just start the app (skip the pipeline run)
set -e
cd "$(dirname "$0")"

# 1. Virtual environment + dependencies (only the first time)
if [ ! -d .venv ]; then
  echo "Setting up Python environment (first run only)..."
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
PY=.venv/bin/python

# 2. Token: ask once, save to .env (git-ignored)
if [ -z "$CRM_TOKEN" ] && ! grep -q "^CRM_TOKEN=." .env 2>/dev/null; then
  read -r -p "Paste your CRM API token: " TOKEN
  echo "CRM_TOKEN=$TOKEN" >> .env
fi

# 3. Refresh the review queue (read-only against the CRM)
if [ "$1" != "--no-sync" ]; then
  $PY pipeline.py
fi

# 4. Start the review app and open the browser
( sleep 2; (open http://127.0.0.1:5000 || xdg-open http://127.0.0.1:5000) >/dev/null 2>&1 ) &
echo "Review app running at http://127.0.0.1:5000  (Ctrl+C to stop)"
$PY app.py
