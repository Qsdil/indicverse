#!/usr/bin/env bash
# Write a backup of the database to the backups volume. Keep the last 14 backups.
# The backup does not have the uploaded files or the signing key. See README.md.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

docker compose exec -T db bash -euo pipefail -s <<'IN_CONTAINER'
umask 077
file="/backups/jnana-$(date -u +%Y%m%d-%H%M%S).dump"
trap 'rm -f "$file.part"' EXIT
pg_dump -U jg -d jnana -Fc -f "$file.part"
mv "$file.part" "$file"
echo "Wrote ${file##*/}."

# Delete the old backups. The pattern selects only the names that this script makes.
find /backups -maxdepth 1 -type f -regextype posix-extended \
  -regex '/backups/jnana-[0-9]{8}-[0-9]{6}\.dump' \
  | sort -r | tail -n +15 | xargs -r rm -v --
IN_CONTAINER
