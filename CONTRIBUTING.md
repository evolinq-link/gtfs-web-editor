# 開発への参加

## 開発環境

開発環境の起動手順と必要なものは [README.md](README.md) を参照してください。
Docker が使える環境なら、リポジトリ直下で `cp .env.example .env` のあとに
`docker compose up --build` を実行すると一式が起動します。

## 変更を出す前に

CI（[.github/workflows/ci.yml](.github/workflows/ci.yml)）と同じ検査を通してください。
ローカルでは次の順に実行できます。

```bash
# backend（docker compose で起動済みの場合）
docker compose exec backend ruff check .
docker compose exec backend ruff format --check .
docker compose exec backend mypy app
docker compose exec backend pytest

# frontend
docker compose exec frontend npm run typecheck
docker compose exec frontend npm run lint
docker compose exec frontend npm test
docker compose exec frontend npm run build

# 運用スクリプトと第三者ライセンス（コンテナではなく、リポジトリ直下で実行する。Python 3.12 以上）
python -m unittest -v ops/backup/test_backup.py ops/test_deploy.py ops/licenses/test_licenses.py

# ライセンス一覧（backend の本番依存と frontend の npm ci が必要）
python ops/licenses/generate_third_party_notices.py --check
```

`THIRD_PARTY_NOTICES.md` と `frontend/public/manual/third-party-licenses.md` は
`ops/licenses/generate_third_party_notices.py` で生成します。手で編集せず、依存を変えたら
再生成して差分を含めてください。新しい依存を追加するときは、ライセンスが
`ops/licenses/generate_third_party_notices.py` の許可リストに合うことを確認してください。

CI では全履歴を `gitleaks` で検査します。秘密情報をコミットしないでください。

## テストの方針

- バグ修正には、そのバグを再現するテストを追加してください。新しい機能には、正常系に加えて
  異常系・境界値を確認するテストを追加してください。
- backend のテストは `backend/tests/`、frontend の単体テストは `frontend/src/**/*.test.{ts,tsx}` に置きます。
- PostgreSQL や Redis が必要なテストは、接続できない環境では自動的に skip されます。
  DB を使うテストでは、本番のデータベースや実在の GTFS データを使わず、テスト用のデータを作ってください。
- 画面の変更は、既存の単体テスト・E2E を壊さないことを確認してください。

## データと秘密情報

**実在の利用者データや、公開されていない GTFS フィードを、テスト・Issue・PR に添付しないでください。**
テストには生成した架空のデータを使ってください。個人名、メールアドレス、API キー、認証情報も
コミットしないでください。

## 貢献のライセンス

このプロジェクトは [Apache License 2.0](LICENSE) で提供されています。プルリクエストやパッチとして
送られた貢献は、Apache License 2.0 の第 5 条に基づき、同じ条件で取り込みます。
別途の Contributor License Agreement（CLA）は求めません。

セキュリティの問題は、公開の Issue ではなく [SECURITY.md](SECURITY.md) の方法で報告してください。
