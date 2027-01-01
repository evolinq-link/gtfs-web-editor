# バックアップ（PostgreSQL + file-store）

`pg_dump.sh` は PostgreSQL のカスタム形式ダンプと file-store ボリュームを
取得し、**GPG の公開鍵で暗号化**してから保存・転送します。

## 前提

- 暗号化に使う公開鍵の fingerprint を 1 行で次に置く:
  - `/root/.gtfs-backup-gpg-recipient`（600 root）
  - 変更する場合は `BACKUP_GPG_RECIPIENT_FILE` で指定。
- 秘密鍵は復号・検証にだけ使う。**バックアップ媒体とは別の安全な場所**に
  保管する。紛失するとバックアップを復号できない。
- `gpg` が cron の PATH から実行できること。

## 実行

```bash
cd /opt/gtfs_web_editor
bash ops/backup/pg_dump.sh /var/backups/gtfs
```

出力（すべて 600 root、ディレクトリは 700 root）:

```text
db_<stamp>.dump.gpg
filestore_<stamp>.tar.gz.gpg
manifest_<stamp>.sha256   # 上記 .gpg の SHA-256
```

`BACKUP_SAS_URL_FILE` を指定すると、上記 3 ファイルを Azure Blob へ PUT する。
SAS は「作成・書き込み・一覧」のみを推奨（削除権限を渡さない）。

## 復元・復元試験

```bash
# 別名の DB / ボリュームへ復元する（稼働中は触らない）
bash ops/backup/restore.sh /var/backups/gtfs <stamp>

# 復元 + 行数・Migration・ファイル数の突き合わせ + 後片付け
bash ops/backup/drill.sh /var/backups/gtfs <stamp>
```

`restore.sh` は manifest を検証してから復号する。旧形式の平文バックアップも
読み込めるが、新規取得は常に `.gpg`。

`verify_restore` は復元先の新しい DB を読むため、アプリ用の DML ロールではなく
`.env` の `MIGRATION_DATABASE_URL`（管理ロール）を one-shot コンテナにだけ渡す。

## 平文バックアップからの移行

既存の平文ファイルは、復号検証を通したうえで `.gpg` に置き換え、
manifest を `.gpg` のチェックサムへ再生成する。ローカルの平文は削除する。

**Azure 上の既存オブジェクトは別途削除が必要。** SAS に削除権限がない場合、
ポータルまたは別の資格情報で旧 `db_*.dump` / `filestore_*.tar.gz` を削除し、
新しい `*.gpg` 世代だけを残す。削除までは、過去分が平文で残っている点に注意。

## テスト

```bash
cd /opt/gtfs_web_editor
python3 -m unittest ops.backup.test_backup -v
```

テストでは GPG をスタブ化し、暗号化の順序・検証・平文削除・manifest・
アップロードの失敗時の挙動を確認する。実際の GPG での復号は
`drill.sh` で確認する。
