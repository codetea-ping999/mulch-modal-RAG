#!/usr/bin/env bash
# Postgres コンテナの初回起動時に、rag スキーマのマイグレーションとサンプルDBを流す。
set -euo pipefail

for f in /mmrag/db/migrations/*.sql /mmrag/db/sample/*.sql; do
    echo "mmrag initdb: applying ${f}"
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$f"
done
