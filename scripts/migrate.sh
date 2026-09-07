#!/usr/bin/env bash
#
# Migration runner.
#
# Applies each db/*.sql exactly once and records it in schema_migrations, so
# re-running is safe and only genuinely new files execute. That tracking table
# is what makes this work at all: 001-004 predate it and use plain CREATE
# TABLE, so a runner that simply replayed everything would die on "relation
# already exists" the second time it ran.
#
#   ./scripts/migrate.sh              apply pending migrations
#   ./scripts/migrate.sh --status     list what is applied and what is pending
#   ./scripts/migrate.sh --mark 001_schema.sql
#                                     record a file as applied WITHOUT running
#                                     it, for a database whose schema arrived
#                                     by another route (see README)
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env ]; then set -a; . ./.env; set +a; fi
DB_URL="${POSTGRES_URL:-$(sed -n '/^postgres:/,/^[a-z]/p' config.yaml | sed -n 's/.*url: *"\(.*\)".*/\1/p' | head -1)}"
[ -n "$DB_URL" ] || { echo "No database URL. Set POSTGRES_URL or postgres.url in config.yaml." >&2; exit 1; }

psql "$DB_URL" -v ON_ERROR_STOP=1 -q -c "
  CREATE TABLE IF NOT EXISTS schema_migrations (
    filename   TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
  );" >/dev/null

applied() { psql "$DB_URL" -tAc "SELECT 1 FROM schema_migrations WHERE filename='$1'" | grep -q 1; }

case "${1:-}" in
  --status)
    echo "Database: $DB_URL"
    for f in db/*.sql; do
      b=$(basename "$f")
      if applied "$b"; then echo "  applied  $b"; else echo "  PENDING  $b"; fi
    done
    exit 0 ;;
  --mark)
    [ -n "${2:-}" ] || { echo "usage: $0 --mark <filename.sql>" >&2; exit 1; }
    psql "$DB_URL" -v ON_ERROR_STOP=1 -q -c \
      "INSERT INTO schema_migrations(filename) VALUES ('$2') ON CONFLICT DO NOTHING;"
    echo "Marked $2 as applied (not executed)."
    exit 0 ;;
esac

echo "Database: $DB_URL"
for f in db/*.sql; do
  b=$(basename "$f")
  printf '  %-26s ' "$b"
  if applied "$b"; then echo "skip (already applied)"; continue; fi
  if out=$(psql "$DB_URL" -v ON_ERROR_STOP=1 -q -f "$f" 2>&1); then
    psql "$DB_URL" -q -c "INSERT INTO schema_migrations(filename) VALUES ('$b') ON CONFLICT DO NOTHING;"
    echo "applied"
  else
    echo "FAILED"; echo "$out" | tail -6; exit 1
  fi
done
echo "Done."
