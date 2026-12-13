#!/usr/bin/env bash
# Nightly Postgres backup into the object store (installed as a cron job by
# deploy.sh). Chats, memories and RAG vectors are all in Postgres.
#
#   run now:   sudo bash /opt/app/deploy/backup.sh
#   list:      sudo docker compose -f docker-compose.prod.yml run --rm --no-deps \
#                --entrypoint rclone storage-init ls s3:pushkal-backups/db
#   restore:   see docs/DEPLOY.md
set -euo pipefail
cd "$(dirname "$0")"
compose=(docker compose -f docker-compose.prod.yml)
rclone=("${compose[@]}" run --rm -T --no-deps --entrypoint rclone storage-init)
name="db/assistant-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"

"${compose[@]}" exec -T db pg_dump -U assistant --no-owner --clean --if-exists assistant |
  gzip -9 | "${rclone[@]}" rcat "s3:pushkal-backups/$name"
echo "$(date -u +%FT%TZ) backup written: $name"

"${rclone[@]}" delete --min-age 7d "s3:pushkal-backups/db"   # keep a week
