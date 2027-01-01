#!/bin/sh
# backend / worker / rt-scheduler の共通エントリポイント。
#
# 本番ではマイグレーションを one-shot の `migrate` サービスだけが実行する
# （superuser / DDL ロールの資格情報をアプリコンテナへ渡さないため）。
# 開発時など、明示的に有効化したときだけここでも実行する。
set -e

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
  python -m app.ops.migrate
fi

exec "$@"
