#!/usr/bin/env bash
# Bronze history cannot be re-downloaded (the APIs only serve today's version), so back it up off the
# Docker volume. The object store and the Iceberg catalog that points into it are copied together;
# run it while no DAG is running so the two match.
#   ./backup.sh                      -> backups/<timestamp>/{iceberg_catalog.sql,s3/}
#   ./backup.sh restore backups/<ts> -> into an EMPTY stack (after `docker compose down -v && docker compose up -d`)
set -euo pipefail
cd "$(dirname "$0")"

if [ "${1:-}" = "restore" ]; then
  src="${2:?usage: ./backup.sh restore backups/<timestamp>}"
  docker compose exec -T postgres psql -q -U lake -d iceberg_catalog < "$src/iceberg_catalog.sql"
  docker compose exec -T airflow python -c "from pipeline.lake import restore; restore('/opt/project/$src/s3')"
  echo "Restored from $src"
  exit 0
fi

dest="backups/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$dest"
docker compose exec -T postgres pg_dump -U lake -d iceberg_catalog > "$dest/iceberg_catalog.sql"
docker compose exec -T airflow python -c "from pipeline.lake import backup; backup('/opt/project/$dest/s3')"
echo "Backup written to $dest ($(du -sh "$dest" | cut -f1)). Copy it off this machine (cloud drive, USB)."
