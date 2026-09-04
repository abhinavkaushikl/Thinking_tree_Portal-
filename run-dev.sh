#!/bin/bash
# Think Tree — run the API and the web app together.
#
#   ./run-dev.sh          both servers, web on :3000, API on :8000
#
# The web app proxies /api/* to the API, so you only ever open :3000.
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

if ! redis-cli ping > /dev/null 2>&1; then
  echo "Redis is not running. Start it with:"
  echo "  brew services start redis"
  echo "  OR  docker compose up redis -d"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi

if [ ! -d "frontend/node_modules" ]; then
  echo "Installing web dependencies..."
  (cd frontend && npm install)
fi

# Both children die with this script.
cleanup() { kill 0 2>/dev/null; }
trap cleanup EXIT INT TERM

echo "API  → http://localhost:8000/docs"
echo "Web  → http://localhost:3000"
echo ""

.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 --reload &
(cd frontend && npm run dev) &

wait
