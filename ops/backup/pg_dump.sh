#!/usr/bin/env bash
# =============================================================================
# バックアップ（要件40）
#
#   ./ops/backup/pg_dump.sh [出力先ディレクトリ]
#
# PostgreSQL のダンプと file-store ボリューム（原本 GTFS ZIP / Export 成果物）を
# セットで取る。DB だけでは復元できない — Tier D のファイル（Flex 拡張等）は
# 原本 ZIP からしか Export できないため（設計書 D-15）。
#
# 取得物は GPG の公開鍵で暗号化し、復号して SHA-256 が一致したときだけ
# 平文を削除する。公開鍵の fingerprint は
#   /root/.gtfs-backup-gpg-recipient
# に 1 行で置く（BACKUP_GPG_RECIPIENT_FILE で変更可）。秘密鍵は復号・検証に
# だけ使い、バックアップ媒体とは別の安全な場所に保管すること。
# =============================================================================

set -euo pipefail

OUT_DIR="${1:-./backups}"
STAMP="$(date +%Y%m%d_%H%M%S)_$$"
PROJECT_NAME="${COMPOSE_PROJECT_NAME:-gtfs-server}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"

# --- 暗号化（GPG）------------------------------------------------------------
export GNUPGHOME="${GNUPGHOME:-/root/.gnupg}"
GPG_RECIPIENT_FILE="${BACKUP_GPG_RECIPIENT_FILE:-/root/.gtfs-backup-gpg-recipient}"
if [[ ! -s "$GPG_RECIPIENT_FILE" ]]; then
  echo "!! GPG recipient が未設定です: $GPG_RECIPIENT_FILE" >&2
  exit 1
fi
GPG_RECIPIENT="$(tr -d '[:space:]' < "$GPG_RECIPIENT_FILE")"
if ! gpg --batch --list-keys "$GPG_RECIPIENT" >/dev/null 2>&1; then
  echo "!! GPG 公開鍵が見つかりません: $GPG_RECIPIENT" >&2
  exit 1
fi

# 暗号化後に復号して SHA-256 を突き合わせ、一致したときだけ平文を消す。
# 途中で失敗した場合は平文を残す（バックアップを失わないため）。
encrypt_and_verify() {
  local src="$1" dst="$1.gpg" before after
  [[ -s "$src" ]] || { echo "!! 空ファイルのため暗号化を中止: $src" >&2; return 1; }
  before="$(sha256sum "$src" | awk '{print $1}')"
  gpg --batch --yes --no-tty --trust-model always \
      --recipient "$GPG_RECIPIENT" --output "$dst" --encrypt "$src"
  after="$(gpg --batch --quiet --no-tty --decrypt "$dst" | sha256sum | awk '{print $1}')"
  if [[ "$before" != "$after" ]]; then
    echo "!! GPG 復号検証に失敗: $src" >&2
    rm -f "$dst"
    return 1
  fi
  chmod 600 "$dst"
  rm -f "$src"
}

mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR"

# The backend process holds the same lock as API/Worker/CLI through both snapshots.
# New requests receive 503 while existing transactions drain (bounded wait).
coproc BACKUP_GATE { docker compose exec -T backend python -m app.ops.maintenance "${BACKUP_WAIT_SECONDS:-120}"; }
gate_pid=$BACKUP_GATE_PID
exec {gate_input}>&"${BACKUP_GATE[1]}"
exec {gate_output}<&"${BACKUP_GATE[0]}"
cleanup_gate() {
  exec {gate_input}>&- || true
  wait "$gate_pid" || true
}
trap cleanup_gate EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
IFS= read -r ready <&"$gate_output"
[[ "$ready" == READY ]] || { echo "Backup lock was not acquired" >&2; exit 1; }
# Close the original writer as well, so cleanup_gate sends EOF to the lock holder.
exec {BACKUP_GATE[1]}>&-


# --- PostgreSQL --------------------------------------------------------------
DUMP_FILE="$OUT_DIR/db_${STAMP}.dump"

echo "==> PostgreSQL をダンプ: $DUMP_FILE"
# -Fc（custom format）にすると pg_restore で並列復元・部分復元ができる
# 資格情報はホストの .env ではなくコンテナ内の環境変数から解決する
# （.env で POSTGRES_USER / POSTGRES_DB を独自名にしていても対象を間違えない）。
docker compose exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-privileges' \
  > "$DUMP_FILE"

# 空ファイルを「成功」と誤認しないようにする
if [[ ! -s "$DUMP_FILE" ]]; then
  echo "!! ダンプが空です。中止します。" >&2
  rm -f "$DUMP_FILE"
  exit 1
fi

# --- file-store --------------------------------------------------------------
STORE_FILE="$OUT_DIR/filestore_${STAMP}.tar.gz"
VOLUME="${PROJECT_NAME}_filestore"

echo "==> file-store をアーカイブ: $STORE_FILE"
docker run --rm \
  -v "${VOLUME}:/data:ro" \
  -v "$(cd "$OUT_DIR" && pwd):/backup" \
  alpine:3 \
  tar czf "/backup/$(basename "$STORE_FILE")" --exclude=.backup.lock --exclude=.backup-intent.lock --exclude=.backup-last-success -C /data .

# The holder must still be alive; interrupted snapshots never receive a manifest.
printf 'CHECK\n' >&"$gate_input"
IFS= read -r locked <&"$gate_output"
[[ "$locked" == LOCKED ]] || exit 1

# --- 暗号化 ------------------------------------------------------------------
# スナップショットが揃ったことを確認してから暗号化する。平文は復号検証が
# 通った時点で削除される。
echo "==> GPG で暗号化（公開鍵: $GPG_RECIPIENT）"
encrypt_and_verify "$DUMP_FILE"
DUMP_FILE="${DUMP_FILE}.gpg"
encrypt_and_verify "$STORE_FILE"
STORE_FILE="${STORE_FILE}.gpg"

# --- チェックサム ------------------------------------------------------------
# manifest は暗号化済みファイル（.gpg）のチェックサム。復元時に改ざん・
# 欠損を検出してから復号する。
( cd "$OUT_DIR" && sha256sum "$(basename "$DUMP_FILE")" "$(basename "$STORE_FILE")" \
    > "manifest_${STAMP}.sha256" )
chmod 600 "$OUT_DIR/manifest_${STAMP}.sha256"

# --- 外部への転送（任意）-----------------------------------------------------
# BACKUP_SAS_URL_FILE に Azure Blob コンテナの SAS URL（1行）を置くと、揃った
# 3 ファイルを転送する。SAS は「作成・書き込み・一覧」だけにし、削除権限を
# 渡さない（VPS が乗っ取られても外部の世代を消させない）。URL は秘密情報の
# ため、ログにも引数にも出さない（curl へは設定ファイル経由で渡す）。
UPLOAD_FAILED=0
if [[ -n "${BACKUP_SAS_URL_FILE:-}" ]]; then
  sas_url="$(tr -d '[:space:]' < "$BACKUP_SAS_URL_FILE")"
  container_url="${sas_url%%\?*}"
  sas_query="${sas_url#*\?}"
  if [[ "$container_url" == "$sas_url" || -z "$sas_query" ]]; then
    echo "!! BACKUP_SAS_URL_FILE に SAS（?以降）がありません。転送しません。" >&2
    UPLOAD_FAILED=1
  else
    for name in "$(basename "$DUMP_FILE")" "$(basename "$STORE_FILE")" "manifest_${STAMP}.sha256"; do
      echo "==> 外部へ転送: $name"
      if ! printf 'url = "%s/%s?%s"\n' "$container_url" "$name" "$sas_query" \
        | curl --config - --fail --silent --show-error --retry 3 \
            --request PUT --upload-file "$OUT_DIR/$name" \
            --header "x-ms-blob-type: BlockBlob" --header "x-ms-version: 2021-08-06"; then
        echo "!! 転送に失敗: $name（ローカルの世代は残っています）" >&2
        UPLOAD_FAILED=1
      fi
    done
  fi
fi

# --- 古い世代の削除 ----------------------------------------------------------
echo "==> ${RETENTION_DAYS} 日より古いバックアップを削除"
find "$OUT_DIR" -maxdepth 1 -type f \
  \( -name 'db_*.dump' -o -name 'db_*.dump.gpg' \
     -o -name 'filestore_*.tar.gz' -o -name 'filestore_*.tar.gz.gpg' \
     -o -name 'manifest_*.sha256' \) \
  -mtime "+${RETENTION_DAYS}" -print -delete

echo
echo "完了:"
ls -lh "$OUT_DIR" | grep "$STAMP"
echo
echo "復元手順（新規DB・新規ボリュームへ復元）:"
printf '  bash ops/backup/restore.sh %q %q\n' "$(cd "$OUT_DIR" && pwd)" "$STAMP"

# ローカルの世代は揃っていても、外部転送に失敗したら非ゼロで終える
# （cron の通知・監視で気づけるようにする）。
if [[ "$UPLOAD_FAILED" -ne 0 ]]; then
  echo "!! 外部への転送に失敗しました。" >&2
  exit 1
fi

# 成功の印（UNIX 秒）を file-store 直下に書く。`GET /api/health` が
# BACKUP_MAX_AGE_HOURS を超えて古いと degraded にし、外形監視が通知する。
# 外部転送まで成功したときだけここに来る（上で失敗なら exit 済み）。
docker run --rm -v "${VOLUME}:/data" alpine:3 \
  sh -c 'date +%s > /data/.backup-last-success.tmp && mv /data/.backup-last-success.tmp /data/.backup-last-success'
