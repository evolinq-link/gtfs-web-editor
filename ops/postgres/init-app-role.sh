#!/usr/bin/env bash
# アプリ用の DML のみのロールを冪等に作成・更新する。
#
# 新規 PostgreSQL ボリュームでは、このファイルが
# /docker-entrypoint-initdb.d/10-app-role.sh として自動実行される。
# 既存ボリューム（すでに初期化済み）では自動実行されないため、.env の
# DATABASE_URL を切り替える前に手動で同じファイルを実行する:
#
#   docker compose exec -T postgres \
#     bash /docker-entrypoint-initdb.d/10-app-role.sh
#
# 資格情報はコンテナ内の環境変数（POSTGRES_USER / POSTGRES_DB /
# POSTGRES_PASSWORD / APP_DB_USER / APP_DB_PASSWORD）から解決する。
# 管理ロール（POSTGRES_USER）は Migration 専用（MIGRATION_DATABASE_URL）とし、
# アプリ本体（DATABASE_URL）はこのスクリプトで作る制限ロールを使う。
set -euo pipefail

: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
APP_DB_USER="${APP_DB_USER:-gtfs_app}"
APP_DB_PASSWORD="${APP_DB_PASSWORD:-${POSTGRES_PASSWORD:-gtfs}}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_user="$APP_DB_USER" \
  -v app_password="$APP_DB_PASSWORD" <<'EOSQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'app_user', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user') \gexec
SELECT format('ALTER ROLE %I LOGIN PASSWORD %L', :'app_user', :'app_password') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'app_user') \gexec
GRANT USAGE ON SCHEMA public TO :"app_user";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"app_user";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO :"app_user";
-- 以後 Migration が作るテーブル・シーケンスにも自動で付与する
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO :"app_user";
EOSQL
