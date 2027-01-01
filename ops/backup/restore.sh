#!/usr/bin/env bash
# Restore into NEW isolated resources only. Never replaces the running database/volume.
set -euo pipefail
backup_dir="$(cd "${1:?backup directory required}" && pwd)"
stamp="${2:?backup stamp required}"
[[ "$stamp" =~ ^[0-9_]+$ ]] || exit 2
restore_db="${RESTORE_DB:-gtfs_restore}"
[[ "$restore_db" =~ ^[a-zA-Z_][a-zA-Z0-9_]*_restore$ ]] || exit 2
restore_volume="${RESTORE_VOLUME:-${COMPOSE_PROJECT_NAME:-gtfs-server}_restore_filestore}"
export GNUPGHOME="${GNUPGHOME:-/root/.gnupg}"

db_plain="$backup_dir/db_${stamp}.dump"
store_plain="$backup_dir/filestore_${stamp}.tar.gz"
work_dir="$(mktemp -d)"
chmod 700 "$work_dir"
cleanup() { rm -rf "$work_dir"; }
trap cleanup EXIT
db_file="$work_dir/db.dump"
store_file="$work_dir/filestore.tar.gz"

# manifest は .gpg ファイルのチェックサム。まず完全性を確認してから復号する。
(cd "$backup_dir" && sha256sum --check "manifest_${stamp}.sha256")

if [[ -f "${db_plain}.gpg" ]]; then
  gpg --batch --quiet --no-tty --decrypt "${db_plain}.gpg" > "$db_file"
elif [[ -f "$db_plain" ]]; then
  cp "$db_plain" "$db_file"   # 旧形式（平文）との互換
else
  echo "DB dump not found: ${db_plain}.gpg or $db_plain" >&2
  exit 1
fi

if [[ -f "${store_plain}.gpg" ]]; then
  gpg --batch --quiet --no-tty --decrypt "${store_plain}.gpg" > "$store_file"
elif [[ -f "$store_plain" ]]; then
  cp "$store_plain" "$store_file"
else
  echo "file-store archive not found: ${store_plain}.gpg or $store_plain" >&2
  exit 1
fi
chmod 600 "$db_file" "$store_file"

if docker volume inspect "$restore_volume" >/dev/null 2>&1; then
  echo "Restore volume already exists; choose a new RESTORE_VOLUME" >&2
  exit 1
fi
# createdb fails if the target already exists. Do not drop an existing database.
# DB の資格情報はコンテナ内の環境変数から解決する（ホストの .env に依存しない）。
docker compose exec -T postgres sh -c 'createdb -U "$POSTGRES_USER" "$1"' -- "$restore_db"
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$1" --exit-on-error --no-owner --no-privileges' -- "$restore_db" < "$db_file"
docker volume create "$restore_volume" >/dev/null
docker run --rm -v "$restore_volume:/data" -v "$work_dir:/backup:ro" alpine:3 tar xzf "/backup/filestore.tar.gz" -C /data
# --entrypoint で docker-entrypoint.sh（起動時の `alembic upgrade head`）を通さない。
# 通すと既定の DATABASE_URL = 本番 DB へ Migration を適用してしまい、
# 「本番に触れない復元試験」が本番を書き換える（ビルド済み・未デプロイの時点で特に危険）。
#
# verify_restore は復元先の新しい DB を読む。アプリ用の DML ロールには
# 新規 DB の権限が無いため、管理ロールの URL をこの one-shot にだけ渡す。
migration_url="${MIGRATION_DATABASE_URL:-}"
if [[ -z "$migration_url" && -f .env ]]; then
  migration_url="$(grep -m1 '^MIGRATION_DATABASE_URL=' .env | cut -d= -f2- || true)"
fi
extra_env=()
if [[ -n "$migration_url" ]]; then
  extra_env=(-e "MIGRATION_DATABASE_URL=$migration_url")
fi
docker compose run --rm --no-deps -T "${extra_env[@]}" --entrypoint python \
  -v "$restore_volume:/data/file-store:ro" backend -m app.ops.verify_restore "$restore_db"
echo "Restored and verified: $restore_db / $restore_volume"
