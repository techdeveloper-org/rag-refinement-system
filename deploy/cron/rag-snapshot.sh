#!/bin/sh
# Nightly backup: Qdrant snapshot + PostgreSQL logical dump, 14-day retention.
# Run from cron (see deploy/terraform/cloud-init.yaml.tpl). Restore steps are in
# docs/saas/RUNBOOK.md; the drill that proves them is scripts/backup_restore_drill.py.
set -eu

BACKUP_DIR=${BACKUP_DIR:-/var/backups/rag}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
RETENTION_DAYS=${RETENTION_DAYS:-14}
mkdir -p "$BACKUP_DIR"

# 1. Qdrant snapshot (vectors can be rebuilt, but a snapshot is far faster).
curl -fsS -X POST "http://127.0.0.1:6333/collections/rag_chunks/snapshots" > "$BACKUP_DIR/qdrant-$STAMP.json"

# 2. PostgreSQL logical dump. PITR is provided by the managed database; this is the
#    portable copy that survives losing the database service itself.
docker compose -f /opt/rag/docker-compose.yml -f /opt/rag/docker-compose.saas.yml \
  exec -T postgres pg_dump -U "${POSTGRES_USER:-rag}" "${POSTGRES_DB:-rag}" \
  | gzip > "$BACKUP_DIR/rag-$STAMP.sql.gz"

find "$BACKUP_DIR" -type f -mtime "+$RETENTION_DAYS" -delete
echo "backup complete: $BACKUP_DIR ($STAMP)"
