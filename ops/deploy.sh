#!/usr/bin/env bash
# =============================================================================
# 本番デプロイ（README「本番デプロイ」）
#
#   bash ops/deploy.sh [--skip-pull]
#
#   1. 事前確認   想定ブランチ・作業ツリーがクリーンであること
#   2. バックアップ ops/backup/pg_dump.sh（失敗したら何も変えずに中止）
#   3. 取得       git pull --ff-only（--skip-pull なら取得済みのコードをそのまま使う）
#   4. 起動       APP_COMMIT=<HEAD> で build --pull（土台イメージも最新に）→ up -d --wait
#   5. 確認       /api/health が status=ok かつ commit=<HEAD>
#
# **自動ロールバックはしない。** Migration を含むデプロイでは、コードだけ
# 戻しても DB は新しいスキーマのまま残る。失敗時は直前のコミットと
# バックアップの世代を表示し、判断を人に委ねる。
# =============================================================================

set -euo pipefail

cd "$(dirname "$0")/.."

SKIP_PULL=0
if [[ "${1:-}" == "--skip-pull" ]]; then
  SKIP_PULL=1
elif [[ -n "${1:-}" ]]; then
  echo "使い方: bash ops/deploy.sh [--skip-pull]" >&2
  exit 2
fi

BRANCH="${DEPLOY_BRANCH:-main}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/gtfs}"
SAS_FILE="${BACKUP_SAS_URL_FILE:-/root/.gtfs-backup-sas}"
app_port="$(sed -n 's/^APP_PORT=//p' .env 2>/dev/null | tail -1)"
HEALTH_URL="${DEPLOY_HEALTH_URL:-http://127.0.0.1:${app_port:-8080}/api/health}"

die() {
  echo "!! $*" >&2
  exit 1
}

# **使う compose ファイルを常に明示する。** COMPOSE_FILE（環境変数または .env）が
# あればその全ファイルを使う。本番には Redis のパスワードなどを足すサーバー固有の
# ファイルがあり、外すとアプリが Redis に接続できなくなる。未設定なら既定の 2 つを
# 使い、本番オーバーレイを含まない指定は拒否する（開発用ターゲットを起動しない）。
compose_file_list="${COMPOSE_FILE:-$(sed -n 's/^COMPOSE_FILE=//p' .env 2>/dev/null | tail -1 | tr -d "\"'\r")}"
compose_file_list="${compose_file_list:-docker-compose.yml:docker-compose.prod.yml}"
IFS=: read -r -a compose_paths <<<"$compose_file_list"
COMPOSE_FILES=()
has_prod_overlay=0
for compose_file in "${compose_paths[@]}"; do
  [[ -f "$compose_file" ]] || die "compose ファイルが見つかりません: $compose_file"
  [[ "${compose_file##*/}" != "docker-compose.prod.yml" ]] || has_prod_overlay=1
  COMPOSE_FILES+=(-f "$compose_file")
done
[[ "$has_prod_overlay" -eq 1 ]] \
  || die "COMPOSE_FILE に docker-compose.prod.yml が含まれていません: $compose_file_list"
compose() {
  docker compose "${COMPOSE_FILES[@]}" "$@"
}

# --- 1. 事前確認 -------------------------------------------------------------
branch="$(git rev-parse --abbrev-ref HEAD)"
[[ "$branch" == "$BRANCH" ]] || die "ブランチが $branch です（想定: $BRANCH）。"
[[ -z "$(git status --porcelain)" ]] || die "作業ツリーに未コミットの変更があります。"

# 「直前」は git の HEAD ではなく、実際に動いているコミットを正とする
# （--skip-pull では pull 済みのため HEAD は既に新しい側を指している）。
deployed="$(curl -fsS "$HEALTH_URL" 2>/dev/null | sed -n 's/.*"commit":"\([0-9a-f]\{7,40\}\)".*/\1/p' || true)"
if [[ -n "$deployed" ]] && git cat-file -e "${deployed}^{commit}" 2>/dev/null; then
  previous="$(git rev-parse "$deployed")"
else
  previous="$(git rev-parse HEAD)"
  echo "   （稼働中のコミットが不明なため、直前を git の HEAD とみなします）"
fi

# --- 2. バックアップ ---------------------------------------------------------
echo "==> デプロイ前バックアップ（$BACKUP_DIR）"
if [[ -r "$SAS_FILE" ]]; then
  BACKUP_SAS_URL_FILE="$SAS_FILE" bash ops/backup/pg_dump.sh "$BACKUP_DIR" \
    || die "バックアップに失敗したため中止しました（何も変更していません）。"
else
  echo "   （$SAS_FILE が無いため外部転送はしません）"
  bash ops/backup/pg_dump.sh "$BACKUP_DIR" \
    || die "バックアップに失敗したため中止しました（何も変更していません）。"
fi
backup="$(ls -1t "$BACKUP_DIR"/manifest_*.sha256 2>/dev/null | head -1)"

# --- 3. 取得 -----------------------------------------------------------------
if [[ "$SKIP_PULL" -eq 0 ]]; then
  echo "==> git pull --ff-only"
  git pull --ff-only || die "git pull に失敗しました（何も変更していません）。"
fi
target="$(git rev-parse HEAD)"
echo "==> デプロイ: ${previous:0:7} -> ${target:0:7}"

migrations="$(git diff --name-only "$previous" "$target" -- backend/migrations/versions)"
if [[ -n "$migrations" ]]; then
  echo "   このデプロイには Migration が含まれます（起動時に自動適用）:"
  printf '     %s\n' $migrations
fi

rollback_hint() {
  echo >&2
  echo "ロールバックの材料:" >&2
  echo "  直前のコミット : $previous" >&2
  echo "  バックアップ   : ${backup:-（見つかりません）}" >&2
  echo "  コードを戻す   : git checkout --detach $previous && APP_COMMIT=$previous docker compose ${COMPOSE_FILES[*]} build && APP_COMMIT=$previous docker compose ${COMPOSE_FILES[*]} up -d --wait" >&2
  if [[ -n "$migrations" ]]; then
    echo "  ※ Migration を含むため、DB はコードを戻しても戻りません。上のバックアップを" >&2
    echo "     ops/backup/restore.sh で検証したうえで、復元するかを判断してください。" >&2
  fi
}

# --- 4. ビルド・起動 ---------------------------------------------------------
# --pull で土台のイメージ（python / node / golang / alpine）を毎回取り直す。キャッシュの
# ままだと土台が古い版に固定され、OS ライブラリのセキュリティ修正が入らない。
# `up --pull` にしないのは、postgres / redis のイメージまで更新しないため。
# ビルドを先に分けるので、ビルドが失敗しても稼働中のコンテナには触れない。
echo "==> docker compose build --pull"
if ! APP_COMMIT="$target" compose build --pull; then
  rollback_hint
  die "ビルドに失敗しました（稼働中のコンテナは変更していません）。"
fi

echo "==> docker compose up -d --wait"
if ! APP_COMMIT="$target" compose up -d --wait --wait-timeout 300; then
  rollback_hint
  die "コンテナが healthy になりませんでした。"
fi

# --- 5. 確認 -----------------------------------------------------------------
echo "==> 動作確認: $HEALTH_URL"
body="$(curl -fsS --retry 5 --retry-delay 3 --retry-all-errors "$HEALTH_URL" || true)"
echo "   $body"
if ! grep -q '"status":"ok"' <<<"$body" || ! grep -q "\"commit\":\"$target\"" <<<"$body"; then
  rollback_hint
  die "ヘルスチェックが status=ok / commit=${target:0:7} になりませんでした。"
fi

echo
echo "完了: ${target:0:7} を本番に反映しました。"
