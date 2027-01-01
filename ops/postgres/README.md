# PostgreSQL のアプリロール（gtfs_app）

アプリ本体（backend / worker / rt-scheduler）は、DDL 権限を持たない DML のみのロール
（既定: `gtfs_app`）で DB に接続する。Migration だけが管理ロール（`POSTGRES_USER` /
`MIGRATION_DATABASE_URL`）を使う。

## 新規環境

`ops/postgres/init-app-role.sh` が PostgreSQL コンテナの初回初期化時に
`/docker-entrypoint-initdb.d/10-app-role.sh` として自動実行され、
`APP_DB_USER` / `APP_DB_PASSWORD` でロールを作成する。

`docker-compose.yml` では次の環境変数を渡している:

- `APP_DB_USER`（既定 `gtfs_app`）
- `APP_DB_PASSWORD`（既定 `change_me_in_production`、本番では必ず変更）
- アプリ用 `DATABASE_URL` は `gtfs_app` を使う
- `migrate` サービスだけに `MIGRATION_DATABASE_URL`（`POSTGRES_USER`）を渡す

## 既存環境（すでに PostgreSQL ボリュームが初期化済み）

初期化スクリプトは空のデータディレクトリでしか実行されないため、既存環境では
`gtfs_app` ロールが存在しない。`DATABASE_URL` を `gtfs_app` に切り替える前に、
同じスクリプトを手動で 1 回実行する（冪等なので再実行も安全）。

```bash
# .env の APP_DB_USER / APP_DB_PASSWORD を確認してから実行
docker compose exec -T postgres bash /docker-entrypoint-initdb.d/10-app-role.sh

# ロールと権限の確認（管理ロールで実行）
docker compose exec -T postgres psql -U "${POSTGRES_USER:-gtfs}" -d "${POSTGRES_DB:-gtfs}" -c '\du gtfs_app'

# アプリロールで接続できることの確認（パスワードは .env の APP_DB_PASSWORD）
docker compose exec -T -e PGPASSWORD="${APP_DB_PASSWORD:-}" postgres \
  psql -h 127.0.0.1 -U gtfs_app -d "${POSTGRES_DB:-gtfs}" -c 'SELECT 1'
```

スクリプトは次を行う:

1. `APP_DB_USER` が無ければ `LOGIN` ロールとして作成し、あればパスワードを更新
2. データベースへの `CONNECT`、`public` スキーマの `USAGE` を付与
3. 既存の全テーブルに `SELECT / INSERT / UPDATE / DELETE`、全シーケンスに `USAGE / SELECT` を付与
4. 現在の管理ロール（`POSTGRES_USER`）が今後 Migration で作るテーブル・シーケンスにも
   自動で同じ権限を付与（`ALTER DEFAULT PRIVILEGES`）

**注意:**

- Migration は `POSTGRES_USER` と同じロールで実行すること。別の管理ロールで
  Migration を実行する場合、そのロールに対する `ALTER DEFAULT PRIVILEGES` も必要になる。
- PostgreSQL のロールは `pg_dump --no-owner --no-privileges` には含まれない。
  バックアップから新しい環境へ復元した場合も、このスクリプトでアプリロールを作成する。
- 本番では `APP_DB_PASSWORD` にサンプル値を設定しないこと（`config.py` の本番検査でも拒否される）。
