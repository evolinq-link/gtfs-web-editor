#!/usr/bin/env bash
# 復元試験（四半期に 1 回・Migration を含むリリースの前。README「バックアップ」）。
#
#   bash ops/backup/drill.sh <バックアップのディレクトリ> <STAMP>
#
# restore.sh で **別名の DB・ボリューム** へ復元して検証し、稼働中の DB・ボリュームと
# 行数・Migration・ファイル数を突き合わせてから、試験用の DB とボリュームを消す。
# 稼働中の DB とボリュームには書き込まない。出力をそのまま記録に残す。
set -euo pipefail
cd "$(dirname "$0")/../.."
BACKUP_DIR="${1:?backup directory required}"
STAMP="${2:?backup stamp required}"
TAG="drill$(date +%Y%m%d%H%M)"
RESTORE_DB="gtfs_${TAG}_restore"
export RESTORE_DB
RESTORE_VOLUME="gtfs-server_${TAG}_restore_filestore"
export RESTORE_VOLUME
PROJECT_NAME="${COMPOSE_PROJECT_NAME:-gtfs-server}"
LIVE_VOLUME="${PROJECT_NAME}_filestore"
if ! docker volume inspect "$LIVE_VOLUME" >/dev/null 2>&1; then
  LIVE_VOLUME="$(docker volume ls --format '{{.Name}}' | grep -E '_filestore$' | grep -v restore | head -1 || true)"
fi
PGD="$(docker compose exec -T postgres sh -c 'printf %s "$POSTGRES_DB"')"
if [[ -z "$PGD" ]]; then
  echo "!! 稼働中の DB 名をコンテナから取得できませんでした" >&2
  exit 1
fi

cleanup() {
  local rc=$?
  trap - EXIT
  set +e
  echo "== 後片付け（試験用の DB とボリュームだけを消す）"
  local cleanup_rc=0
  docker compose exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" "$1"' -- "$RESTORE_DB" \
    && echo "dropped ${RESTORE_DB}" || cleanup_rc=1
  docker volume rm "$RESTORE_VOLUME" >/dev/null \
    && echo "removed ${RESTORE_VOLUME}" || cleanup_rc=1
  if [[ "$rc" -eq 0 && "$cleanup_rc" -ne 0 ]]; then
    echo "!! 後片付けに失敗しました" >&2
    rc=1
  fi
  exit "$rc"
}
trap cleanup EXIT

echo "== 対象: backup ${STAMP} -> DB ${RESTORE_DB} / volume ${RESTORE_VOLUME}"
echo "== 実行: $(date -Is) / commit $(git rev-parse --short HEAD)"
start=$(date +%s)
if ! bash ops/backup/restore.sh "$BACKUP_DIR" "$STAMP"; then
  echo "!! restore.sh に失敗しました" >&2
  exit 1
fi
echo "== restore.sh exit=0 ($(( $(date +%s) - start )) 秒)"

# 資格情報はコンテナ内の環境変数から解決する
q() {
  docker compose exec -T postgres sh -c \
    'psql -U "$POSTGRES_USER" -d "$1" -At -c "$2"' -- "$1" "$2"
}
SQL="select 'datasets', count(*) from datasets union all select 'stops', count(*) from stops
     union all select 'stop_times', count(*) from stop_times union all select 'trips', count(*) from trips
     union all select 'users', count(*) from users union all select 'audit_logs', count(*) from audit_logs
     union all select 'files_referenced', count(*) from (select original_file_path from datasets where original_file_path is not null
       union select file_path from exports where file_path is not null) f"
echo "== 行数の突き合わせ（左: 復元、右: 稼働中。稼働中はバックアップ後の更新ぶん増えうる）"
if ! paste -d'|' <(q "$RESTORE_DB" "$SQL") <(q "$PGD" "$SQL" | cut -d'|' -f2); then
  echo "!! 行数の突き合わせに失敗しました" >&2
  exit 1
fi
echo "== Migration: 復元 $(q "$RESTORE_DB" 'select version_num from alembic_version') / 稼働中 $(q "$PGD" 'select version_num from alembic_version')"
echo "== ファイル数（復元ボリューム / 稼働中ボリューム ${LIVE_VOLUME}）"
echo "   稼働中にはバックアップの制御ファイル（.backup.lock・.backup-intent.lock・.backup-last-success）が"
echo "   余分にある。これらはバックアップに含めない（pg_dump.sh）"
docker run --rm -v "${RESTORE_VOLUME}:/data:ro" alpine:3 sh -c 'find /data -type f | wc -l'
if [[ -n "$LIVE_VOLUME" ]]; then
  docker run --rm -v "${LIVE_VOLUME}:/data:ro" alpine:3 sh -c 'find /data -type f | wc -l'
fi
