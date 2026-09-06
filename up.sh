#!/usr/bin/env bash
#
# Think Tree — bring the whole stack up with one command.
#
#   ./up.sh              start everything
#   ./up.sh --stop       stop everything and exit
#   ./up.sh --status     show what is running, then exit
#   ./up.sh --logs       tail all service logs
#   ./up.sh --no-ui      skip the frontend (APIs only)
#   ./up.sh --rebuild    reinstall deps and re-run migrations first
#
# Starts, in dependency order:
#   Redis          :6379   sessions + LLM cache (Think Tree API), cache (NLP)
#   PostgreSQL     :5432   durable store for the NLP service
#   Think Tree API :8000   the Response Service
#   NLP Service    :8001   concept extraction (+ outbox consumer, recovery)
#   Frontend       :3000   Next.js, proxies /api/* to :8000
#
# Ctrl-C stops every process this script started.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

NLP_DIR="$ROOT/response-nlp-service"
LOG_DIR="$ROOT/.logs"
PID_DIR="$ROOT/.pids"
NLP_DB="response_nlp"

API_PORT=8000
NLP_PORT=8001
WEB_PORT=3000

START_UI=1
MODE="up"

for arg in "$@"; do
  case "$arg" in
    --stop)    MODE="stop" ;;
    --status)  MODE="status" ;;
    --logs)    MODE="logs" ;;
    --rebuild) MODE="rebuild" ;;
    --no-ui)   START_UI=0 ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

mkdir -p "$LOG_DIR" "$PID_DIR"

# --- output helpers ------------------------------------------------------
if [ -t 1 ]; then
  B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; D=$'\033[2m'; N=$'\033[0m'
else
  B=""; G=""; Y=""; R=""; D=""; N=""
fi
say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✓%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$*"; }
die()  { printf '  %s✗%s %s\n' "$R" "$N" "$*" >&2; exit 1; }
step() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }

port_busy() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

wait_for_http() {                       # wait_for_http <url> <label> [tries]
  local url="$1" label="$2" tries="${3:-60}"
  for _ in $(seq 1 "$tries"); do
    curl -fsS "$url" >/dev/null 2>&1 && { ok "$label is up"; return 0; }
    sleep 0.5
  done
  warn "$label did not answer at $url — see $LOG_DIR"
  return 1
}

# --- lifecycle -----------------------------------------------------------
stop_all() {
  step "Stopping services"
  for pidfile in "$PID_DIR"/*.pid; do
    [ -e "$pidfile" ] || continue
    local name pid
    name="$(basename "$pidfile" .pid)"
    pid="$(cat "$pidfile" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      # Kill the process group: uvicorn --reload and next dev both fork.
      kill -TERM -"$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
      ok "stopped $name (pid $pid)"
    fi
    rm -f "$pidfile"
  done
  say ""
  say "Redis and PostgreSQL were left running (brew services)."
  say "  brew services stop redis postgresql@16   ${D}# to stop them too${N}"
}

show_status() {
  step "Status"
  printf '  %-16s %-7s %s\n' SERVICE PORT STATE
  printf '  %-16s %-7s %s\n' ---------------- ------- -----
  local rows=(
    "Redis:6379:redis-cli ping"
    "PostgreSQL:5432:pg_isready -q"
    "ThinkTree API:$API_PORT:curl -fsS http://127.0.0.1:$API_PORT/api/v1/health"
    "NLP Service:$NLP_PORT:curl -fsS http://127.0.0.1:$NLP_PORT/health"
    "Frontend:$WEB_PORT:curl -fsS http://127.0.0.1:$WEB_PORT"
  )
  for row in "${rows[@]}"; do
    local name="${row%%:*}" rest="${row#*:}"
    local port="${rest%%:*}" probe="${rest#*:}"
    if eval "$probe" >/dev/null 2>&1; then
      printf '  %-16s %-7s %sup%s\n' "$name" "$port" "$G" "$N"
    else
      printf '  %-16s %-7s %sdown%s\n' "$name" "$port" "$R" "$N"
    fi
  done
}

case "$MODE" in
  stop)   stop_all; exit 0 ;;
  status) show_status; exit 0 ;;
  logs)   step "Tailing $LOG_DIR (Ctrl-C to stop)"; tail -n 40 -f "$LOG_DIR"/*.log; exit 0 ;;
esac

# ==========================================================================
# 1. Prerequisites
# ==========================================================================
step "Checking prerequisites"
for tool in python3 node npm psql redis-cli curl lsof; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool not found on PATH"
done
ok "python $(python3 -V 2>&1 | cut -d' ' -f2), node $(node -v)"

# ==========================================================================
# 2. Infrastructure
# ==========================================================================
step "Starting infrastructure"

if redis-cli ping >/dev/null 2>&1; then
  ok "Redis already running"
else
  brew services start redis >/dev/null 2>&1 || true
  for _ in $(seq 1 20); do redis-cli ping >/dev/null 2>&1 && break; sleep 0.5; done
  redis-cli ping >/dev/null 2>&1 && ok "Redis started" || die "Redis would not start"
fi

if pg_isready -q 2>/dev/null; then
  ok "PostgreSQL already running"
else
  brew services start postgresql@16 >/dev/null 2>&1 || true
  for _ in $(seq 1 30); do pg_isready -q 2>/dev/null && break; sleep 0.5; done
  pg_isready -q 2>/dev/null && ok "PostgreSQL started" || die "PostgreSQL would not start"
fi

if psql -lqt 2>/dev/null | cut -d'|' -f1 | grep -qw "$NLP_DB"; then
  ok "database '$NLP_DB' exists"
else
  createdb "$NLP_DB" && ok "created database '$NLP_DB'"
fi

# ==========================================================================
# 3. Dependencies
# ==========================================================================
step "Checking dependencies"

if [ ! -d "$ROOT/.venv" ] || [ "$MODE" = "rebuild" ]; then
  say "  installing Think Tree API dependencies…"
  [ -d "$ROOT/.venv" ] || python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt"
fi
ok "Think Tree API venv ready"

if [ ! -d "$NLP_DIR/.venv" ] || [ "$MODE" = "rebuild" ]; then
  say "  installing NLP service dependencies (includes the spaCy model)…"
  [ -d "$NLP_DIR/.venv" ] || python3 -m venv "$NLP_DIR/.venv"
  "$NLP_DIR/.venv/bin/pip" install -q -r "$NLP_DIR/requirements.txt"
fi
ok "NLP service venv ready"

if [ ! -f "$NLP_DIR/.env" ]; then
  cp "$NLP_DIR/.env.example" "$NLP_DIR/.env"
  # Homebrew PostgreSQL has no password and the role is the OS user.
  /usr/bin/sed -i '' \
    "s|^DATABASE_URL=.*|DATABASE_URL=postgresql+asyncpg://$(whoami)@localhost:5432/$NLP_DB|" \
    "$NLP_DIR/.env"

  # Inherit the parent app's Groq key. Without this the service silently falls
  # back to the mock provider, which approves ~97% of candidates — the concept
  # list fills with "Solid Understanding" and nobody notices the filter is off.
  GROQ_KEY="$(/usr/bin/sed -n 's|^GROQ_API_KEY=||p' "$ROOT/.env" 2>/dev/null | tr -d '"'"'"'\r' | head -1)"
  if [ -n "$GROQ_KEY" ]; then
    cat >> "$NLP_DIR/.env" <<EOF

# --- LLM (Groq, OpenAI-compatible) — inherited from the parent app ----------
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=$GROQ_KEY
LLM_MODEL=openai/gpt-oss-120b
LLM_FALLBACK_MODELS=openai/gpt-oss-20b,qwen/qwen3.8-27b
EOF
    ok "created response-nlp-service/.env (real LLM validation via Groq)"
  else
    warn "no GROQ_API_KEY in .env — NLP service will use the MOCK provider,"
    warn "  which approves nearly every candidate. Set LLM_* in $NLP_DIR/.env."
  fi
fi

# Catch the case where the .env already existed from an earlier run.
if grep -q '^LLM_PROVIDER=mock' "$NLP_DIR/.env" 2>/dev/null; then
  warn "NLP service is on the MOCK LLM provider — concept filtering is OFF."
  warn "  Set LLM_PROVIDER=openai and LLM_API_KEY in $NLP_DIR/.env."
fi

if [ "$START_UI" = "1" ] && { [ ! -d "$ROOT/frontend/node_modules" ] || [ "$MODE" = "rebuild" ]; }; then
  say "  installing frontend dependencies…"
  (cd "$ROOT/frontend" && npm install --silent)
fi
[ "$START_UI" = "1" ] && ok "frontend dependencies ready"

if [ ! -f "$ROOT/.env" ] || ! grep -q "GROQ_API_KEY=..*" "$ROOT/.env" 2>/dev/null; then
  warn "GROQ_API_KEY is not set in $ROOT/.env"
  warn "the Think Tree API will start but cannot generate responses"
fi

# ==========================================================================
# 4. Migrations
# ==========================================================================
step "Applying database migrations"
(cd "$NLP_DIR" && ./.venv/bin/alembic upgrade head >"$LOG_DIR/migrate.log" 2>&1) \
  || { tail -20 "$LOG_DIR/migrate.log"; die "migrations failed — see $LOG_DIR/migrate.log"; }
ok "schema at $(cd "$NLP_DIR" && ./.venv/bin/alembic current 2>/dev/null | grep -oE '^[0-9a-f]{12}' || echo head)"

# ==========================================================================
# 5. Services
# ==========================================================================
# setsid-equivalent: `set -m` puts each child in its own process group so
# stop_all can signal the whole tree, not just the parent.
set -m

start_service() {                       # start_service <name> <port> <dir> <cmd…>
  local name="$1" port="$2" dir="$3"; shift 3
  if port_busy "$port"; then
    warn "$name: port $port already in use — leaving the existing process alone"
    return 0
  fi
  ( cd "$dir" && exec "$@" ) >"$LOG_DIR/$name.log" 2>&1 &
  echo $! >"$PID_DIR/$name.pid"
  ok "$name starting (pid $!, log .logs/$name.log)"
}

step "Starting services"

start_service think-tree-api "$API_PORT" "$ROOT" \
  "$ROOT/.venv/bin/uvicorn" main:app --host 127.0.0.1 --port "$API_PORT"

start_service nlp-service "$NLP_PORT" "$NLP_DIR" \
  "$NLP_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port "$NLP_PORT"

if [ "$START_UI" = "1" ]; then
  start_service frontend "$WEB_PORT" "$ROOT/frontend" npm run dev
fi

# ==========================================================================
# 6. Readiness
# ==========================================================================
step "Waiting for services"
wait_for_http "http://127.0.0.1:$API_PORT/api/v1/health" "Think Tree API" || true
wait_for_http "http://127.0.0.1:$NLP_PORT/health"        "NLP service"    || true
[ "$START_UI" = "1" ] && { wait_for_http "http://127.0.0.1:$WEB_PORT" "Frontend" 120 || true; }

# The background workers are what make concept extraction automatic; if they
# did not start, the stack looks healthy but silently processes nothing.
if grep -q "outbox consumer running" "$LOG_DIR/nlp-service.log" 2>/dev/null; then
  ok "outbox consumer running"
else
  warn "outbox consumer did not report ready — check .logs/nlp-service.log"
fi
if grep -q "recovery sweeper running" "$LOG_DIR/nlp-service.log" 2>/dev/null; then
  ok "recovery sweeper running"
fi

# ==========================================================================
# 7. Summary
# ==========================================================================
cat <<EOF

${B}Think Tree is up${N}

  ${B}Open${N}          http://localhost:$WEB_PORT
  Think Tree API      http://localhost:$API_PORT/docs
  NLP service         http://localhost:$NLP_PORT/docs
  NLP metrics         http://localhost:$NLP_PORT/metrics
  NLP health          http://localhost:$NLP_PORT/health/ready

  ${D}Logs${N}          ./up.sh --logs      ${D}( or tail .logs/*.log )${N}
  ${D}Status${N}        ./up.sh --status
  ${D}Stop${N}          ./up.sh --stop      ${D}( or Ctrl-C )${N}

${D}Note: the two services do not share a database yet. The Think Tree API keeps
sessions in Redis; the NLP service reads generations from PostgreSQL. Until the
API writes generations there, concepts are extracted only for rows inserted into
'$NLP_DB' directly. See response-nlp-service/README.md.${N}

EOF

trap 'echo; stop_all' INT TERM
say "${D}Ctrl-C to stop everything.${N}"
wait
