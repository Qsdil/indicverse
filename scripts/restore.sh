#!/usr/bin/env bash
# Replace the data in the database with a backup from the backups volume.
#   scripts/restore.sh jnana-20261219-101500.dump
# If an error occurs before the change of the two names, the database keeps its old data.
# If only the deletion of the old database jnana_old fails, the restore is complete. The script
# then ends with an error. Delete jnana_old by hand: docker compose exec db dropdb -U jg jnana_old
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

if [[ $# -ne 1 || ! "$1" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]]; then
  echo "Give the name of one file in the backups volume: scripts/restore.sh FILE" >&2
  echo "To see the names: docker compose exec db ls /backups" >&2
  exit 2
fi
file="/backups/$1"

if ! docker compose exec -T db test -f "$file" </dev/null; then
  echo "The backups volume does not have the file $1, or the db service does not run." >&2
  exit 1
fi
if ! docker compose exec -T db pg_restore --list "$file" </dev/null >/dev/null; then
  echo "The file $1 is not a correct backup." >&2
  exit 1
fi

echo "This deletes the data in the database and writes the data of $1."
answer=""
read -r -p "Type restore to continue: " answer || true
if [[ "$answer" != "restore" ]]; then
  echo "Stopped. The database did not change." >&2
  exit 1
fi

# Start the two services again, also after an error.
trap 'docker compose start api worker' EXIT
docker compose stop api worker
# Restore into a new database. Then change the two names in one transaction.
# So no table of a newer version stays, and an error does not change the old data.
docker compose exec -T db bash -euo pipefail -s -- "$file" <<'IN_CONTAINER'
export PGUSER=jg PGOPTIONS="-c client_min_messages=warning"
delete_extra() {
  dropdb --if-exists jnana_restore
  dropdb --if-exists jnana_old
}
trap delete_extra EXIT
delete_extra
createdb -T template0 jnana_restore
pg_restore -d jnana_restore --single-transaction --exit-on-error "$1" </dev/null
psql -q -d postgres -v ON_ERROR_STOP=1 --single-transaction \
  -c "ALTER DATABASE jnana RENAME TO jnana_old" \
  -c "ALTER DATABASE jnana_restore RENAME TO jnana" </dev/null
IN_CONTAINER
echo "Restored $1."
echo "If you use the Neo4j copy, run: docker compose exec api python -m app.cli rebuild-graph"
