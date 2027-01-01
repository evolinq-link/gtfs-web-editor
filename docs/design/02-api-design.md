# Phase 3 — REST API 設計

| | |
|---|---|
| ドキュメント | REST API 設計（エンドポイント / 権限 / Request / Response / Error） |
| 対象フェーズ | Phase 3 |
| 前提 | [01-architecture-and-database.md](01-architecture-and-database.md) の設計を確定済みとする |
| 状態 | レビュー待ち — 実装未着手 |
| 作成日 | 2026-08-09 |

---

## 1. 設計原則

### 1-1. リソースの指定は内部 PK で行う

**すべての GTFS リソースのパスは内部 PK（`BIGINT`）で指定する。** GTFS の文字列 ID はパスに使わない。

```
✅ GET  /api/datasets/12/trips/98765
❌ GET  /api/datasets/12/trips/1001_平日_07
```

理由は3つある。

| 理由 | 内容 |
|---|---|
| **GTFS ID は URL 安全でない** | 実データの `trip_id` には `/`、空白、`+`、日本語が現実に含まれる。二重エンコードの事故が起きやすく、Web サーバやプロキシの段階で壊れる |
| **重複しうる** | 壊れたフィードでは `(dataset_id, trip_id)` が重複する。ID では行を一意に指せず、要件12 の「ERROR があっても閲覧可能」が成立しない |
| **ID 自体が編集対象** | `trip_id` を編集するとリソースの URL が変わってしまう。PK なら ID 変更は単なる属性更新になる |

**GTFS ID からの逆引き**は専用の手段を用意する。

```
GET /api/datasets/12/resolve?table=trips&gtfs_id=1001_平日_07
→ 200 {"matches": [{"pk": 98765, "gtfs_id": "1001_平日_07"}]}
→ 200 {"matches": [...2件...]}   # 重複フィードでは複数返す（エラーにしない）
→ 404 {"error": {"code": "NOT_FOUND", ...}}
```

一覧のフィルタでも引ける（`GET /api/datasets/12/trips?trip_id=eq:1001_平日_07`）。Validation の結果は `entity_pk` を持つ（設計書 E-5）ので、エラー一覧から該当行への遷移は逆引きを経由しない。

### 1-2. パス構造

```
/api/auth/*                                認証
/api/users/*                               ユーザー管理（admin）
/api/projects/*                            Project
/api/datasets/*                            Dataset とその配下の GTFS リソース
/api/datasets/{ds}/<gtfs-resource>/*       GTFS テーブル
/api/datasets/{ds}/geo/*                   地図用ジオメトリ
/api/datasets/{ds}/jp/*                    GTFS-JP 旧版拡張
/api/routing/*                             経路探索（Dataset 非依存）
/api/realtime/*                            GTFS Realtime
/api/diff-sets/*                           差分
/api/jobs/*                                Background Job
/api/audit-logs/*                          監査ログ（admin）
/api/settings                              アプリ設定（admin）
/api/spec/*                                GTFS 仕様メタデータ
/api/health                                ヘルスチェック
```

**Dataset 配下のリソースは必ず `/api/datasets/{ds}/` を経由させる。** `/api/trips/{pk}` のような Dataset 非依存パスは作らない。Dataset を跨いだ誤操作を URL の構造で防ぎ、認可チェックを「Dataset への権限」1点に集約できる。

リソース名は**複数形・kebab-case**。GTFS のファイル名との対応を明示する。

| GTFS ファイル | リソース |
|---|---|
| `agency.txt` | `agency`（GTFS の慣例に従い単数のまま） |
| `stops.txt` | `stops` |
| `routes.txt` | `routes` |
| `trips.txt` | `trips` |
| `stop_times.txt` | `stop-times` |
| `calendar.txt` / `calendar_dates.txt` | `services` 配下（後述 6-5） |
| `shapes.txt` | `shapes` / `shapes/{pk}/points` |
| `frequencies.txt` | `frequencies` |
| `transfers.txt` | `transfers` |
| `fare_attributes.txt` | `fare-attributes` |
| `fare_rules.txt` | `fare-rules` |
| `translations.txt` | `translations`（+ 高水準 API `readings`） |
| `attributions.txt` | `attributions` |
| `pathways.txt` / `levels.txt` | `pathways` / `levels` |
| `feed_info.txt` | `feed-info` |

### 1-3. バージョニング

**URL にバージョンを埋めない。** `/api/v1/` は採らない。

10〜50人の組織内利用で、フロントとバックが同一リポジトリ・同一デプロイである以上、複数 API バージョンの同時提供は起こらない。必要になったら `Accept: application/vnd.gtfs-server.v2+json` で追加する余地を残す。OpenAPI の `info.version` にはアプリのバージョンを載せる。

### 1-4. 認証

設計書 I-1 の通り **HttpOnly Cookie セッション + CSRF トークン**。

| 項目 | 内容 |
|---|---|
| セッション Cookie | `gtfs_session`（HttpOnly, Secure, SameSite=Lax, Path=/） |
| CSRF Cookie | `gtfs_csrf`（HttpOnly なし。JS から読める） |
| CSRF ヘッダ | `X-CSRF-Token`。**状態変更メソッド（POST / PUT / PATCH / DELETE）で必須** |
| 追加検証 | `Origin` / `Sec-Fetch-Site` を検証 |
| セッション延長 | アクセス毎にスライディング延長（`expires_at` を更新）。上限は絶対有効期限で打ち切る |

CSRF トークン不一致・欠落は `403 CSRF_FAILED`。セッション無効・期限切れは `401 UNAUTHENTICATED`。

### 1-5. 認可

| Role | 権限 |
|---|---|
| `admin` | 全操作 + ユーザー管理 + Project/Dataset 作成削除 + 監査ログ + 設定変更 |
| `editor` | Dataset 閲覧・GTFS 編集・Import・Export・Diff 適用・Realtime Feed 管理 |
| `viewer` | 閲覧のみ |

実装は依存性 `require_role("editor")` に集約する。加えて Dataset の状態による拒否を統一的に挟む。

| 条件 | 挙動 |
|---|---|
| `datasets.status = 'importing'` | 編集系すべて `409 DATASET_BUSY` |
| `datasets.status = 'archived'` | 編集系すべて `409 DATASET_ARCHIVED` |
| `datasets.is_readonly = true` | 編集系すべて `409 DATASET_READONLY` |

権限不足は `403 FORBIDDEN`。**存在しない Dataset と権限のない Dataset を区別しない**必要はない（組織内利用で Dataset の存在自体は秘密でない）ため、存在しなければ `404 NOT_FOUND` を返す。

### 1-6. 一覧 API の共通規約

すべての一覧 API が同じクエリ構文を持つ。

```
GET /api/datasets/12/stops
      ?page=2&page_size=100
      &sort=-stop_name,stop_id
      &q=市役所
      &stop_name=contains:市役所
      &location_type=eq:0
      &fields=pk,stop_id,stop_name,stop_lat,stop_lon
```

| パラメータ | 意味 |
|---|---|
| `page` | 1 起点。既定 1 |
| `page_size` | 既定 50、**最大 200** |
| `sort` | カンマ区切り。`-` 降順。**許可列のホワイトリスト**（`/api/spec/tables` 由来）と照合 |
| `q` | 横断キーワード検索。テーブル毎に対象列を定義（例: stops は `stop_id` / `stop_name` / `stop_code`） |
| `<column>=<op>:<value>` | 列フィルタ。`op` は型ごとに許可されたものだけ |
| `fields` | 返す列の絞り込み。列表示切替（要件13）と転送量削減 |

**フィルタ演算子**

| 型 | 使える `op` |
|---|---|
| 文字列 | `eq` `ne` `contains` `starts` `ends` `in` `isnull` |
| 数値 / 日付 / GTFS 時刻 | `eq` `ne` `lt` `lte` `gt` `gte` `between` `in` `isnull` |
| 列挙 | `eq` `ne` `in` `isnull` |
| 真偽 | `eq` |

`in` と `between` の値はカンマ区切り（`route_type=in:3,700`、`start_date=between:20260401,20260930`）。値中のカンマは `\,` でエスケープする。

**レスポンス形**

```json
{
  "items": [ { "pk": 123, "stop_id": "23_1", "stop_name": "市役所前", "...": "..." } ],
  "page": 2,
  "page_size": 100,
  "total": 4821,
  "has_more": true,
  "sort": "-stop_name,stop_id"
}
```

**`total` は常に返せるとは限らない。** 数百万行の `stop_times` に対する絞り込み後の `COUNT(*)` は実用的な時間で終わらない。

| 状況 | `total` |
|---|---|
| フィルタなし | `datasets.row_counts` のキャッシュ値（設計書 E-3） |
| フィルタあり・行数が閾値以下 | 実測値 |
| フィルタあり・大規模テーブル | **`null`**。`has_more` のみ保証 |

フロントは `total === null` のときページ番号ジャンプ UI を出さず「次へ / 前へ」に切り替える。これを「実装の都合」ではなく**契約として明記**する。

**キーセットページング**（`stop-times` 等の巨大テーブル専用）

```
GET /api/datasets/12/stop-times?after=98765&page_size=200&sort=pk
→ {"items":[...], "next_cursor": 99012, "has_more": true, "total": null}
```

`page` とは併用できない（`400 INVALID_PAGINATION`）。深いオフセットが必要な UI を作らないための制約でもある。

### 1-7. 楽観的ロック

**更新系リクエストは対象の `version` を必須で送る**（設計書 D-1 原則5）。

```http
PATCH /api/datasets/12/stops/456
Content-Type: application/json
X-CSRF-Token: ...

{ "version": 3, "stop_name": "市役所前(北)" }
```

| 状況 | 応答 |
|---|---|
| `version` 一致 | `200` + 更新後のリソース（`version` は 4 になる） |
| `version` 不一致 | `409 VERSION_CONFLICT` + **現在のリソース全体**を `details.current` に含める |
| `version` 欠落 | `422 VALIDATION_ERROR` |

409 のレスポンスに現在値を載せるのは、フロントが「誰かが変えた値」を再取得なしに差分表示できるようにするため。

```json
{
  "error": {
    "code": "VERSION_CONFLICT",
    "message": "この停留所は他のユーザーによって更新されています。",
    "details": {
      "expected_version": 3,
      "current_version": 5,
      "current": { "pk": 456, "version": 5, "stop_name": "市役所前（北口）", "...": "..." }
    }
  }
}
```

`stop_times` の更新は**親 Trip の `version`** を送る（設計書 D-10）。`stop_times` 自体は `version` 列を持たない。

### 1-8. 削除と参照整合性

**削除は2段階を強制する。** 黙って関連データを消す経路を作らない（要件16）。

```
GET    /api/datasets/12/stops/456/references
→ 200 {
    "deletable": false,
    "references": [
      {"table": "stop_times", "count": 1284, "cascade_allowed": false},
      {"table": "transfers",  "count": 2,    "cascade_allowed": true},
      {"table": "pathways",   "count": 0,    "cascade_allowed": true}
    ]
  }

DELETE /api/datasets/12/stops/456?version=3
→ 409 REFERENCED  （被参照があり cascade 未指定）

DELETE /api/datasets/12/stops/456?version=3&cascade=transfers,pathways
→ 409 REFERENCED  （stop_times が残るため依然不可）

DELETE /api/datasets/12/stops/456?version=3&cascade=stop_times,transfers,pathways
→ 200 {"deleted": {...}, "cascaded": {"stop_times": 1284, "transfers": 2}}
```

| 設計上の判断 | 理由 |
|---|---|
| `cascade` は**テーブル名の明示列挙**。`cascade=true` は受け付けない | 「何が消えるか」を利用者が名指しした証跡が残る。`true` は「よく分からないが消えてよい」を許してしまう |
| `cascade_allowed: false` のテーブルがある | `stop_times` の大量削除は Trip の意味を壊すため、Stop 単位の cascade では許さない。Trip を消すか Stop を残すかの判断を求める |
| 削除も `version` を要求 | 表示後に他者が変更した行を消す事故を防ぐ |
| 削除件数が閾値超（既定 10,000 行） | `202` を返し Background Job にする |

`cascade` で消える行はすべて `audit_logs` に記録する。

### 1-9. GTFS 時刻・日付の表現

| 種別 | 送受信形式 | 備考 |
|---|---|---|
| GTFS 時刻 | **文字列 `"25:30:00"`** | DB は秒整数（設計書 D-1 原則3）。API は GTFS 表記を正とする |
| GTFS 時刻の入力許容 | `"7:05"` / `"07:05:00"` / `"25:30:00"` | 正規化して保存。応答は常に `H:MM:SS`（時は桁数可変） |
| GTFS 日付 | **文字列 `"20260401"`** | GTFS 表記のまま。ISO 8601 に変換しない |
| システム日時 | **ISO 8601 UTC `"2026-08-09T11:22:33Z"`** | `created_at` 等。表示タイムゾーンはフロントの責務 |
| 緯度経度 | `number` | 文字列にしない |

**GTFS 由来の値は GTFS の表記を保つ。** 時刻を秒整数で、日付を ISO 8601 で返す設計にすると、フロント・API・DB・CSV の 4 箇所で表現が違うことになり、24時間超時刻の扱いを誤る箇所が必ず生まれる。API 層では GTFS 表記を唯一の対外表現とし、変換は Service 層の 1 箇所に閉じる。

`arrival_time` の秒値が必要な処理（時刻シフトのプレビュー等）は専用エンドポイントが計算済みの値を返すため、フロントで秒変換する必要はない。

### 1-10. NULL と空文字

| 意味 | JSON |
|---|---|
| 値なし | `null` |
| GTFS 上の空文字 | `null`（設計書 G-2 の正規化規則に従う） |
| 未知列 | `extra_fields` オブジェクト内に文字列として保持 |

`extra_fields` は読み書き可能だが、**キーの追加は Export の列追加を意味する**ため、PATCH で未知のキーを渡した場合は `422 UNKNOWN_EXTRA_FIELD` とし、`POST /api/datasets/{ds}/files/{filename}/columns` で明示的に列を追加してからにする。列がいつの間にか増える事故を防ぐ。

### 1-11. 非同期ジョブの規約

時間のかかる操作は共通の形で返す。

```
POST /api/datasets/12/exports
→ 202 Accepted
   Location: /api/jobs/551
   {"job_id": 551, "type": "EXPORT", "status": "queued"}
```

対象操作: `IMPORT_ZIP` / `IMPORT_URL` / `IMPORT_REPOSITORY` / `EXPORT` / `VALIDATE` / `APPLY_DIFF` / `DATASET_DUPLICATE` / `DATASET_DELETE`（大規模時）/ `RECALC_SHAPE_GEOM` / `RT_POLL` / `RT_REMATCH` / `RT_PURGE` / 大量 cascade 削除

進捗はポーリング（設計書 B-5）。`GET /api/jobs/{id}` の推奨間隔を `Retry-After: 2` で示す。

### 1-12. エラー応答

**形式は要件38 に従い全エンドポイントで統一する。**

```json
{
  "error": {
    "code": "GTFS_VALIDATION_ERROR",
    "message": "利用者に見せる日本語のメッセージ",
    "details": [ { "field": "stop_lat", "code": "OUT_OF_RANGE", "message": "..." } ],
    "request_id": "01J2X9K7QF3M8Z"
  }
}
```

| 規則 | 内容 |
|---|---|
| `code` | 機械可読。SCREAMING_SNAKE_CASE。フロントの分岐はこれだけを見る |
| `message` | 利用者向け日本語。**Stack Trace・SQL・内部パスを含めない** |
| `details` | 配列（フィールド単位のエラー）またはオブジェクト（構造化情報）。用途はコード毎に固定 |
| `request_id` | 全応答の `X-Request-ID` ヘッダと同値。Backend ログと突合する（要件39） |

`422` のバリデーションエラーは FastAPI 既定の形式を使わず、上記へ変換するハンドラを入れる。

### 1-13. HTTP ステータスの使い分け

| コード | 用途 |
|---|---|
| 200 | 取得・更新成功 |
| 201 | 作成成功（`Location` ヘッダ付き） |
| 202 | 非同期ジョブ受理 |
| 204 | 削除・ログアウト等の応答本体なし |
| 400 | クエリ構文誤り（不正な `sort` 列、`page` と `after` の併用） |
| 401 | 未認証 |
| 403 | 権限不足 / CSRF 失敗 |
| 404 | 対象なし |
| 409 | 状態競合（`version` 不一致、被参照、Dataset ビジー） |
| 413 | アップロードサイズ超過 |
| 415 | Content-Type 不正 |
| 422 | 入力値バリデーション失敗 |
| 429 | レート制限 |
| 500 | 内部エラー（`message` は定型文。詳細はログのみ） |
| 502 / 504 | 外部サービス（経路探索エンジン・RT Feed）起因 |

---

## 2. 統一エラーコード一覧

| code | HTTP | 意味 |
|---|---|---|
| `UNAUTHENTICATED` | 401 | セッションなし・期限切れ |
| `INVALID_CREDENTIALS` | 401 | ログイン失敗（ユーザー名の存在有無を区別しない） |
| `ACCOUNT_LOCKED` | 401 | 連続失敗によるロック中 |
| `ACCOUNT_INACTIVE` | 401 | `is_active = false` |
| `FORBIDDEN` | 403 | 権限不足 |
| `CSRF_FAILED` | 403 | CSRF トークン不一致・欠落 |
| `NOT_FOUND` | 404 | 対象リソースなし |
| `VERSION_CONFLICT` | 409 | 楽観的ロック不一致（`details.current` に現在値） |
| `REFERENCED` | 409 | 被参照があり削除不可（`details.references`） |
| `DUPLICATE_GTFS_ID` | 409 | `UNIQUE(dataset_id, *_id)` 違反 |
| `DATASET_BUSY` | 409 | Import 等の実行中 |
| `DATASET_READONLY` | 409 | 読み取り専用 Dataset |
| `DATASET_ARCHIVED` | 409 | アーカイブ済み Dataset |
| `JOB_ALREADY_RUNNING` | 409 | 同種ジョブが実行中（Import はユーザー毎1件） |
| `VALIDATION_ERROR` | 422 | リクエストの入力値エラー（`details` はフィールド配列） |
| `INVALID_GTFS_TIME` | 422 | GTFS 時刻として解釈できない |
| `INVALID_GTFS_DATE` | 422 | `YYYYMMDD` として解釈できない |
| `NEGATIVE_TIME_RESULT` | 422 | 時刻シフトで負値になる（`details.violations`） |
| `UNKNOWN_EXTRA_FIELD` | 422 | 未宣言の `extra_fields` キー |
| `SHAPE_TOO_MANY_POINTS` | 422 | `shape.max_points` 超過 |
| `INVALID_PAGINATION` | 400 | `page` と `after` の併用等 |
| `INVALID_SORT_FIELD` | 400 | 許可列外のソート指定 |
| `INVALID_FILTER` | 400 | 許可外の演算子・列 |
| `UPLOAD_TOO_LARGE` | 413 | `GTFS_MAX_UPLOAD_SIZE` 超過 |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | ZIP でない |
| `ARCHIVE_UNSAFE` | 422 | ZIP Slip / Bomb / エントリ数超過（`details.reason`） |
| `URL_NOT_ALLOWED` | 422 | SSRF 検証で拒否（`details.reason`） |
| `DOWNLOAD_FAILED` | 502 | 取得失敗・タイムアウト |
| `GTFS_PARSE_ERROR` | 422 | CSV として解釈不能（`details.filename` / `line_number`） |
| `GTFS_VALIDATION_ERROR` | 409 | Export 前 Validation の ERROR で中止（`block_on_error = true` 時） |
| `ROUTING_NOT_CONFIGURED` | 409 | `routing.engine = none` または未構成 |
| `ROUTING_ENGINE_ERROR` | 502 | エンジンがエラー応答 |
| `ROUTING_NO_ROUTE` | 422 | 経路が見つからない |
| `ROUTING_TOO_MANY_WAYPOINTS` | 422 | `max_waypoints` 超過 |
| `PASSTHROUGH_UNAVAILABLE` | 409 | 原本 ZIP 削除済みで Tier D ファイルを Export できない |
| `DIFF_APPLY_FAILED` | 422 | Diff 適用で解決不能なエントリがある（`details.entries`） |
| `RATE_LIMITED` | 429 | レート制限（`Retry-After` 付き） |
| `RESET_TOKEN_INVALID` | 422 | パスワードリセットのトークンが不正・使用済み（`details[].code`） |
| `RESET_TOKEN_EXPIRED` | 422 | パスワードリセットのトークンが期限切れ（`details[].code`） |
| `SIGNUP_TOKEN_INVALID` | 422 | サインアップのトークンが不正・使用済み（`details[].code`） |
| `SIGNUP_TOKEN_EXPIRED` | 422 | サインアップのトークンが期限切れ（`details[].code`） |
| `MAIL_NOT_CONFIGURED` | 503 | SES 未設定でメール送信系の機能が使えない |
| `INVALID_MFA_CODE` | 401 | MFAコード（TOTP・復旧コードとも）が不正 |
| `MFA_CHALLENGE_INVALID` | 401 | `challenge_token` が不正・期限切れ・使用済み |
| `MFA_ALREADY_ENABLED` | 409 | 既にMFAが有効（設定の再開始は無効化してから） |
| `MFA_SETUP_NOT_STARTED` | 409 | `mfa/setup` を呼ばずに `mfa/confirm` を呼んだ |
| `INTERNAL_ERROR` | 500 | 内部エラー |

---

## 3. 認証・ユーザー

### 3-1. 認証

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| POST | `/api/auth/login` | 全員 | ログイン |
| POST | `/api/auth/logout` | 認証済 | ログアウト（現セッション失効） |
| GET | `/api/auth/me` | 認証済 | 自分の情報と権限 |
| POST | `/api/auth/password` | 認証済 | 自分のパスワード変更 |
| POST | `/api/auth/password-reset/request` | 全員（未ログイン可） | パスワードリセットをメールで要求 |
| POST | `/api/auth/password-reset/confirm` | 全員（未ログイン可） | メール内のトークンでパスワードを再設定 |
| POST | `/api/auth/signup/request` | 全員（未ログイン可） | オンラインサインアップをメールで要求 |
| POST | `/api/auth/signup/confirm` | 全員（未ログイン可） | メール内のトークンでアカウント作成 + 自動ログイン |
| POST | `/api/auth/login/mfa` | 全員（未ログイン可） | ログイン2段目（MFAコード） |
| POST | `/api/auth/mfa/setup` | 認証済 | MFA設定を開始（`otpauth://` URIを返す） |
| POST | `/api/auth/mfa/confirm` | 認証済 | MFAを有効化（復旧コードを返す） |
| POST | `/api/auth/mfa/disable` | 認証済 | MFAを無効化 |
| POST | `/api/auth/mfa/trust/revoke-all` | 認証済 | 「この端末を記憶する」をすべて解除 |

**POST /api/auth/login**

`username` にはユーザー名・メールアドレスのどちらを入れてもよい（ユーザー名一致を優先する。`app/repositories/user_repository.py::get_by_username_or_email`）。

MFAが無効なユーザーはこれまで通り即座にセッションが張られる。**MFAが有効なユーザーは、この時点ではセッションを発行しない**（`mfa_required: true` と `challenge_token` を返すだけ）。

```json
// Request
{ "username": "admin", "password": "..." }

// 200（MFA無し）
{
  "mfa_required": false,
  "user": { "id": 1, "username": "admin", "email": "...", "role": "admin", "is_active": true },
  "csrf_token": "..."
}
// Set-Cookie: gtfs_session=...; HttpOnly; Secure; SameSite=Lax
// Set-Cookie: gtfs_csrf=...; Secure; SameSite=Lax

// 200（MFA有り。セッションはまだ発行しない）
{
  "mfa_required": true,
  "challenge_token": "..."
}
```

Error: `401 INVALID_CREDENTIALS` / `401 ACCOUNT_LOCKED` / `401 ACCOUNT_INACTIVE` / `429 RATE_LIMITED`（IP + username で 5回/15分）

**POST /api/auth/login/mfa**: `{ "challenge_token": "...", "code": "...", "remember_device": false }` → `200`（`POST /api/auth/login` の MFA無し応答と同じ形。セッションを発行する）。`code` はTOTPの6桁、または未使用の復旧コードのどちらでも受け付ける。`challenge_token` は Redis に短時間（既定5分）だけ保持する一時トークンで、Postgresには残さない。誤ったコードでは `challenge_token` を消費しない（打ち間違いだけで最初からログインし直させない）。`remember_device: true` なら「この端末を記憶する」Cookie（`gtfs_mfa_trust`、HttpOnly、既定30日）も発行し、以後この端末からのログインはMFAを省略する（`POST /api/auth/login` がこのCookieを見る）。Error: `401 INVALID_MFA_CODE` / `401 MFA_CHALLENGE_INVALID` / `429 RATE_LIMITED`（user_id + IP で規定回数）

**POST /api/auth/mfa/setup** → `200 { "provisioning_uri": "otpauth://totp/..." }`。QRコードの描画はフロント側で行う。まだ有効化しない。Error: `409 MFA_ALREADY_ENABLED`

**POST /api/auth/mfa/confirm**: `{ "code": "..." }` → `200 { "recovery_codes": ["...", ...] }`。復旧コードは**この応答でしか平文が見えない**。Error: `401 INVALID_MFA_CODE` / `409 MFA_SETUP_NOT_STARTED`

**POST /api/auth/mfa/disable**: `{ "current_password": "..." }` → `204`。現在のパスワードでの再確認を要求する（`change_password` と同じ理由）。「この端末を記憶する」の登録もすべて失効させる。Error: `401 INVALID_CREDENTIALS`

**POST /api/auth/mfa/trust/revoke-all** → `200 { "revoked": N }`。記憶している端末をすべて失効させる（個別解除UIは無い。今回のスコープでは「全て解除」のみ）。今使っている端末の信頼Cookieも削除する。

**GET /api/auth/me** は権限判定に使える形を返す。フロントが Role 文字列を直接分岐しないようにする。

```json
{
  "user": {"id": 1, "username": "admin", "role": "admin"},
  "permissions": {
    "manage_users": true, "manage_projects": true, "edit_gtfs": true,
    "import": true, "export": true, "apply_diff": true,
    "manage_realtime": true, "view_audit": true, "manage_settings": true
  }
}
```

**POST /api/auth/password**: `{ "current_password": "...", "new_password": "..." }` → `204`。他の全セッションを失効させる。Error: `422 VALIDATION_ERROR`（最小長 12 等）/ `401 INVALID_CREDENTIALS`

**POST /api/auth/password-reset/request**: `{ "email": "..." }` → `200 { "message": "..." }`（**アカウントの存在有無に関わらず常に同一の応答**。メール列挙の防止）。存在する有効なアカウントには AWS SES 経由でリセットリンク付きメールを送る（`SES_*` 環境変数が未設定なら `503 MAIL_NOT_CONFIGURED`）。Error: `429 RATE_LIMITED`（メールアドレス + IP で 3回/60分）/ `503 MAIL_NOT_CONFIGURED`

**POST /api/auth/password-reset/confirm**: `{ "token": "...", "new_password": "..." }` → `200 { "revoked_sessions": N }`。全セッションを失効させる。トークンは 60分（既定）で失効し、1 回しか使えない。Error: `422 VALIDATION_ERROR`（`details[].code` が `RESET_TOKEN_INVALID` / `RESET_TOKEN_EXPIRED`、または弱いパスワード）

両エンドポイントとも未ログイン前提のため `/api/auth/login` と同様 CSRF の double-submit 検証を免除する（Origin / Sec-Fetch-Site の検証は課す）。

**POST /api/auth/signup/request**: `{ "email": "..." }` → `200 { "message": "..." }`（**既存アカウントの有無に関わらず常に同一の応答**。メール列挙の防止。`password-reset/request` と同じ哲学）。まだアカウントが無いメールアドレスにだけ、確認リンク付きメールを送る（`SES_*` 環境変数が未設定なら `503 MAIL_NOT_CONFIGURED`）。この時点では `User` を作らない（`signup_requests` にトークンだけを持つ）。Error: `429 RATE_LIMITED`（メールアドレス + IP で 3回/60分）/ `503 MAIL_NOT_CONFIGURED`

**POST /api/auth/signup/confirm**: `{ "token": "...", "username": "...", "password": "...", "organization_name": "..." }` → `200`（`POST /api/auth/login` の非MFA成功応答と同じ形。`user`/`csrf_token` を返しCookieも発行する＝そのまま自動ログイン）。`User`（`role: viewer`）・空の `Project`（`plan: free`、名前は入力された `organization_name`。他の `Project` と重複してもよく、衝突時は自動で連番を付ける）・`ProjectMember`（`role: owner`）をまとめて作る。トークンは 1440分＝24時間（既定）で失効し、1 回しか使えない。Error: `422 VALIDATION_ERROR`（`details[].code` が `SIGNUP_TOKEN_INVALID` / `SIGNUP_TOKEN_EXPIRED`、または弱いパスワード）/ `409 DUPLICATE_USERNAME` / `409 DUPLICATE_EMAIL`

両エンドポイントとも未ログイン前提のため `/api/auth/login` と同様 CSRF の double-submit 検証を免除する（Origin / Sec-Fetch-Site の検証は課す）。

### 3-2. ユーザー管理（admin のみ）

| Method | URL | 概要 |
|---|---|---|
| GET | `/api/users` | 一覧（1-6 の共通規約） |
| POST | `/api/users` | 作成 |
| GET | `/api/users/{id}` | 取得 |
| PATCH | `/api/users/{id}` | 更新（`role` / `email` / `is_active`） |
| DELETE | `/api/users/{id}` | **無効化**（物理削除しない） |
| POST | `/api/users/{id}/password` | パスワードリセット |
| GET | `/api/users/{id}/sessions` | セッション一覧 |
| DELETE | `/api/users/{id}/sessions` | 全セッション失効 |

`DELETE /api/users/{id}` は `is_active = false` にするだけで行は残す。`audit_logs.user_id` の参照を保ち「誰が操作したか」を失わないため（設計書 E-7）。応答は `204`、冪等。

最後の admin を無効化・降格しようとした場合は `409 FORBIDDEN`（`details.reason = "last_admin"`）。自分自身の Role 変更も同様に拒否する。

---

## 4. Project

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/projects` | viewer | 一覧 |
| POST | `/api/projects` | admin | 作成 |
| GET | `/api/projects/{id}` | viewer | 取得（Dataset 件数を含む） |
| PATCH | `/api/projects/{id}` | admin | 更新（`version` 必須） |
| DELETE | `/api/projects/{id}` | admin | 削除 |
| GET | `/api/projects/{id}/datasets` | viewer | 配下 Dataset 一覧 |

`DELETE /api/projects/{id}` は Dataset が1件でも残っていれば `409 REFERENCED`。Project 削除で Dataset を巻き込まない（設計書 E-3 で `ON DELETE RESTRICT`）。

---

## 5. Dataset

### 5-1. 基本

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets` | viewer | 一覧（`project_id` / `status` / `gtfs_jp_version` でフィルタ） |
| POST | `/api/datasets` | admin | 作成（空の器） |
| GET | `/api/datasets/{ds}` | viewer | 取得 |
| PATCH | `/api/datasets/{ds}` | editor | メタ更新（`name` / `description`） |
| DELETE | `/api/datasets/{ds}` | admin | 削除 |
| GET | `/api/datasets/{ds}/summary` | viewer | Dataset Detail 画面用の集約 |
| PATCH | `/api/datasets/{ds}/spec` | editor | 版・プロファイル・Export 対象の変更 |
| POST | `/api/datasets/{ds}/duplicate` | admin | 複製（非同期） |
| GET | `/api/datasets/{ds}/files` | viewer | `dataset_files` 一覧 |
| GET | `/api/datasets/{ds}/original` | viewer | 原本 ZIP ダウンロード |

**GET /api/datasets/{ds}/summary** — Dataset Detail 画面が1リクエストで描けるようにする。

```json
{
  "dataset": {
    "id": 12, "project_id": 3, "name": "2026年4月ダイヤ",
    "status": "ready", "is_readonly": false,
    "source_type": "upload", "original_filename": "gtfs_2026_04.zip",
    "original_file_size": 8123456, "original_available": true,
    "imported_at": "2026-04-01T02:11:00Z",
    "feed_start_date": "20260401", "feed_end_date": "20260930",
    "gtfs_jp_version": "jp_3", "validation_profile": "gtfs_jp_3",
    "export_target_spec": null,
    "has_passthrough_extensions": false,
    "version": 7,
    "created_by": {"id": 1, "username": "admin"},
    "updated_at": "2026-08-05T04:00:00Z"
  },
  "row_counts": {"agency": 1, "stops": 4821, "routes": 62, "trips": 3140, "stop_times": 1284022, "shapes": 88},
  "validation": {
    "latest_run_id": 91, "finished_at": "2026-08-05T04:02:11Z",
    "profile": "gtfs_jp_3",
    "error_count": 3, "warning_count": 214, "info_count": 12, "truncated": false
  },
  "latest_export": {"id": 44, "created_at": "2026-08-05T05:00:00Z", "target_spec": "gtfs_jp_4", "size": 7900112},
  "running_jobs": []
}
```

`original_available` は原本 ZIP がまだ存在するかで、`false` のとき Tier D ファイルを含む Export ができない（`PASSTHROUGH_UNAVAILABLE`）ことをフロントが事前に警告できる。

**PATCH /api/datasets/{ds}/spec** — 版混在の主たる制御（設計書 A-5-6）。

```json
// Request
{ "version": 7, "validation_profile": "gtfs_jp_4", "export_target_spec": "gtfs_jp_4" }

// 200
{ "...": "更新後の dataset", "revalidation_recommended": true }
```

`validation_profile` を変えても**自動で再 Validation はしない。** プロファイル変更は数百万行の再検証を意味するため、`revalidation_recommended: true` を返して利用者に実行判断を委ねる。旧版 → 第4.0版の移行作業（設計書 A-5-6）はこのフラグを見て「再検証」ボタンを出す流れになる。複雑な運賃のみのため `fare_attributes.txt` を必須としない `fare_attributes_exempt` も同じエンドポイントで変更でき、変更時は再検証を促す。

`gtfs_jp_version` の手動上書きも同エンドポイントで受ける（自動判定は推定であるため / 設計書 G-1）。

**DELETE /api/datasets/{ds}**

```
DELETE /api/datasets/12?version=7&delete_original=false
→ 202 {"job_id": 620}   # stop_times が大量のため非同期
→ 200 {"deleted": true} # 小規模なら同期
```

`delete_original` の既定は `app_settings.dataset.delete_original_zip_on_delete`（要件40）。`audit_logs` には `dataset_name_snapshot` 付きで記録し、Dataset 削除後も監査が読める（設計書 E-7）。

### 5-2. Import

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| POST | `/api/datasets/{ds}/import/upload` | editor | ZIP アップロード |
| POST | `/api/datasets/{ds}/import/url` | editor | URL から取得 |
| POST | `/api/datasets/{ds}/import/repository` | editor | Repository Adapter 経由 |
| GET | `/api/import/repositories` | viewer | 利用可能な Adapter 一覧 |

**POST /api/datasets/{ds}/import/upload**

`multipart/form-data`。`file`（必須）、`replace`（既定 true = 既存 GTFS を置き換える）。

```
→ 202 {"job_id": 601, "type": "IMPORT_ZIP", "status": "queued"}
```

| Error | 条件 |
|---|---|
| `413 UPLOAD_TOO_LARGE` | `Content-Length` または実測が上限超過。**受信途中でも中断する** |
| `415 UNSUPPORTED_MEDIA_TYPE` | 先頭バイトが `PK\x03\x04` でない |
| `409 JOB_ALREADY_RUNNING` | 同一ユーザーの Import が実行中 |
| `409 DATASET_BUSY` | この Dataset が `importing` |

ZIP の中身の危険性（Slip / Bomb）は展開時に判明するため、**Job の失敗**として `ARCHIVE_UNSAFE` を `jobs.error_code` に記録する。同期応答では返せない。

**POST /api/datasets/{ds}/import/url**

```json
{ "url": "https://example.jp/gtfs.zip", "replace": true }
```

SSRF 検証は**同期的に URL の形式・ホスト・DNS 解決結果を検査**し、問題があれば即 `422 URL_NOT_ALLOWED` を返す（`details.reason` に `private_ip` / `loopback` / `link_local` / `metadata_endpoint` / `scheme_not_allowed` / `dns_failed`）。実際のダウンロードは Job で行い、リダイレクト後の再検証もそこで行う（設計書 I-4）。

検証を同期で行うのは、明らかに不正な URL に対して「Job が失敗するのを待つ」体験を避けるため。

### 5-3. Export

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| POST | `/api/datasets/{ds}/exports` | editor | Export 開始 |
| GET | `/api/datasets/{ds}/exports` | viewer | 履歴 |
| GET | `/api/datasets/{ds}/exports/{ex}` | viewer | 詳細 |
| GET | `/api/datasets/{ds}/exports/{ex}/download` | viewer | ZIP ダウンロード |
| DELETE | `/api/datasets/{ds}/exports/{ex}` | editor | 成果物削除 |

**POST**

```json
{ "target_spec": "gtfs_jp_4", "skip_validation": false, "ignore_errors": false }
```

| フィールド | 意味 |
|---|---|
| `target_spec` | `gtfs_jp_4`（既定）/ `gtfs_jp_3` / `as_imported`（設計書 G-3） |
| `skip_validation` | Export 前 Validation を省略（大規模データの再出力用） |
| `ignore_errors` | `app_settings.export.block_on_error = true` の環境で、admin が明示的に無視する |

**設計どおり `202` + Job にした。** 実測（`skip_validation=true`）:

| 行数 | 所要 |
|---|---|
| 2,338 | 0.5 秒 |
| 10,659 | 0.5 秒 |
| 106,540 | **3.2 秒**（Job 全体では 4.8 秒） |

初版は参照を行ごとに引いており（N+1）、10 万行で **120 秒**かかっていた。G-3 の「JOIN で GTFS ID 復元」に従わなかったことが原因である。JOIN へ直して 37 倍速くなった — **設計から外れると性能が桁で変わる**実例として残す。

3 秒で終わる規模なら同期でも成立するが、100 万行級では HTTP の待ち時間に収まらない。**待ち方（進捗・キャンセル）を取り込みと同じ作法にする**ほうが画面も一貫するので、Job に寄せた。完了後 `jobs.result.export_id` から成果物を引く。

`ignore_errors` は **admin のみ**。editor が指定すれば `403`（禁止した環境で editor が自分で解除できては設定に意味が無い）。`export.block_on_error` が有効で ERROR があると `409 GTFS_VALIDATION_ERROR` になり、admin だけが `ignore_errors` で越えられる。

Export 応答（履歴・詳細）には `error_count` に加えて `compliance_status` と `compliant` を返す。`compliant` は `target_spec in (gtfs_jp_4, gtfs_jp_3, international)`・検証実行あり・ERROR 0・Tier D ファイル同梱なしのときだけ true。ERROR があれば `errors`、検証省略や Tier D ファイル同梱なら `unverified`、`as_imported` は `not_applicable` とする。

**GET .../download** は `StreamingResponse`。`Content-Disposition: attachment; filename="..."`、`Content-Length` と `X-Checksum-SHA256` を付ける。成果物が消えていれば `404 NOT_FOUND`。

Tier D ファイルを含む Dataset で原本 ZIP が削除済みの場合、Export Job は `PASSTHROUGH_UNAVAILABLE` で失敗する。`POST` の時点で判定できるので**同期的に `409` を返す**（Job を無駄に走らせない）。

### 5-4. Validation

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| POST | `/api/datasets/{ds}/validation/runs` | editor | 実行 |
| GET | `/api/datasets/{ds}/validation/runs` | viewer | 実行履歴 |
| GET | `/api/datasets/{ds}/validation/runs/{run}` | viewer | 実行の要約 |
| GET | `/api/datasets/{ds}/validation/runs/{run}/issues` | viewer | 指摘一覧 |
| GET | `/api/datasets/{ds}/validation/latest` | viewer | 最新実行のショートカット |
| GET | `/api/datasets/{ds}/validation/rules` | viewer | 適用ルール一覧（プロファイル説明用） |

**POST** `{ "profile": "gtfs_jp_4" }`（省略時は Dataset の設定）→ `202`

**GET .../issues** は一覧共通規約に加えて専用フィルタを持つ。

```
GET /api/datasets/12/validation/runs/91/issues
      ?severity=in:ERROR,WARNING
      &code=eq:JP_MISSING_STOP_NAME_READING
      &entity_table=eq:stops
      &page_size=100
```

```json
{
  "items": [{
    "id": 7781, "severity": "ERROR",
    "code": "JP_MISSING_STOP_NAME_READING",
    "message": "停留所名の読み仮名（ja-Hrkt）が設定されていません。",
    "entity_table": "stops", "entity_pk": 456, "entity_gtfs_id": "23_1",
    "filename": "translations.txt", "line_number": null, "column_name": null,
    "context": {"stop_name": "市役所前"},
    "link": {"resource": "/api/datasets/12/stops/456"}
  }],
  "page": 1, "page_size": 100, "total": 214, "has_more": true
}
```

`link.resource` を返すことで、**Validation 一覧から該当エンティティへ遷移する**要件42 をフロントの分岐なしで実現する。`entity_pk` が null の指摘（ファイル欠落等）では `link` も null。

`GET .../runs/{run}` は集計を返す。

```json
{
  "id": 91, "trigger": "manual", "profile": "gtfs_jp_3",
  "validator_version": "1.0.0", "external_validator": null,
  "started_at": "...", "finished_at": "...",
  "error_count": 3, "warning_count": 214, "info_count": 12,
  "truncated_codes": [{"code": "JP_MISSING_RECOMMENDED_READING", "stored": 1000, "total": 4213}],
  "by_code": [{"code": "JP_MISSING_STOP_NAME_READING", "severity": "ERROR", "count": 3}]
}
```

`truncated_codes` は保存上限（設計書 E-5）に達した code を明示する。**「214件」と表示しているものが実は打ち切られている、を隠さない。**

`GET .../validation/rules` はプロファイルが適用する全ルールを返す（`code` / `severity` / `title` / `description` / `spec_reference`）。移行作業のチェックリスト UI（設計書 A-5-6）でルールの意味を説明するために使う。

---

## 6. GTFS テーブル

### 6-1. 共通 CRUD 契約

以下のリソースは同一の契約に従う。

```
agency  stops  routes  trips  frequencies  transfers
fare-attributes  fare-rules  attributions  pathways  levels  feed-info
translations  services
```

| Method | URL | 権限 | 応答 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/{res}` | viewer | 一覧（1-6） |
| POST | `/api/datasets/{ds}/{res}` | editor | `201` + `Location` |
| GET | `/api/datasets/{ds}/{res}/{pk}` | viewer | `200` |
| PATCH | `/api/datasets/{ds}/{res}/{pk}` | editor | `200`（`version` 必須） |
| DELETE | `/api/datasets/{ds}/{res}/{pk}` | editor | `200` / `409`（1-8） |
| GET | `/api/datasets/{ds}/{res}/{pk}/references` | viewer | 被参照の集計 |

**リソース表現の共通形**（例: `stops`）

```json
{
  "pk": 456,
  "stop_id": "23_1",
  "stop_code": null,
  "stop_name": "市役所前",
  "stop_lat": 35.6812,
  "stop_lon": 139.7671,
  "zone_id": "Z01",
  "location_type": 0,
  "parent_station": { "pk": 400, "stop_id": "23", "stop_name": "市役所" },
  "level_id": null,
  "platform_code": "1",
  "extra_fields": {},
  "readings": { "stop_name": { "ja-Hrkt": "しやくしょまえ", "en": "Shiyakushomae" } },
  "version": 3,
  "created_at": "...", "updated_at": "...",
  "created_by": null, "updated_by": {"id": 2, "username": "editor1"}
}
```

**設計上の判断**

| 判断 | 内容 |
|---|---|
| 参照は**展開したオブジェクト**で返す | `parent_station_pk: 400` だけでは一覧に名前を出せず N+1 リクエストになる。`{pk, gtfs_id, 表示名}` の最小セットを埋め込む |
| 更新は **`_pk` サフィックスの値**で受ける | `PATCH {"parent_station_pk": 400}`。展開形をそのまま書き戻せる API は誤解を招く |
| GTFS ID も返す | Export される値であり、利用者が見る主キーでもある |
| `readings` を同梱 | GTFS-JP は読み仮名が必須で、一覧で常に必要（設計書 A-5-4）。別リクエストにすると全画面で N+1 になる |
| `extra_fields` は素通し | 未知列を失わない（要件6） |

**未解決参照の表現**（壊れたフィード）

```json
{ "pk": 98765, "trip_id": "T1", "route": null, "raw_route_id": "R_NOTEXIST", "...": "..." }
```

`route` が `null` かつ `raw_route_id` に値がある状態が「参照が壊れている」を意味する（設計書 D-1 原則2）。フロントはこれを検出して警告表示する。

### 6-2. stops

固有エンドポイント。

| Method | URL | 概要 |
|---|---|---|
| PATCH | `/api/datasets/{ds}/stops/{pk}/location` | 緯度経度のみの更新（地図ドラッグ用） |
| GET | `/api/datasets/{ds}/stops/{pk}/trips` | この Stop を通る Trip 一覧 |

**PATCH .../location** — `{ "version": 3, "stop_lat": 35.6813, "stop_lon": 139.7672 }` → `200`

地図上の Marker ドラッグ（要件19）で全属性を送らせないための専用エンドポイント。`geom` は生成列なので自動追従する（設計書 D-5）。`audit_logs` の `action` は `UPDATE`、`entity_type` は `stops`。

### 6-3. trips

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/trips/{pk}/stop-times` | viewer | この Trip の停車時刻（全行） |
| PUT | `/api/datasets/{ds}/trips/{pk}/stop-times` | editor | 全置換（並べ替え・一括） |
| PATCH | `/api/datasets/{ds}/trips/{pk}/stop-times/{stop_time_pk}` | editor | 停車 1 件の時刻編集＋後続シフトを一括保存（version 必須） |
| POST | `/api/datasets/{ds}/trips/{pk}/copy` | editor | **Trip 複製**（要件17） |
| POST | `/api/datasets/{ds}/trips/{pk}/time-shift` | editor | **時刻一括シフト**（要件18） |
| POST | `/api/datasets/{ds}/trips/{pk}/recalc-stop-dist` | editor | `stop_times.shape_dist_traveled` 再計算（要件23） |
| GET | `/api/datasets/{ds}/trips/{pk}/map` | viewer | 地図描画用の集約（6-8） |

**GET .../stop-times** は Trip 単位なので通常数十〜数百行。ページングせず全行返すが、**上限 5,000 行**を設け超過時は `has_more: true` とキーセットカーソルを返す（異常データで巨大化した Trip の保険）。

**POST .../copy**

```json
// Request
{
  "version": 4,
  "new_trip_id": null,
  "service_pk": null,
  "shape_pk": null,
  "copy_frequencies": true,
  "time_shift_minutes": 0
}

// 201
{
  "trip": { "pk": 99001, "trip_id": "T1_copy", "...": "..." },
  "copied": { "stop_times": 42, "frequencies": 2 },
  "id_generation": { "rule": "suffix_copy", "attempts": 1 }
}
```

| フィールド | 挙動 |
|---|---|
| `new_trip_id` | `null` なら自動生成（`{orig}_copy` → 衝突時 `_copy_2`, `_copy_3`…）。明示指定時に衝突すれば `409 DUPLICATE_GTFS_ID` |
| `service_pk` / `shape_pk` | `null` なら**元 Trip と共有**（要件17）。指定時はその参照へ差し替え |
| `copy_frequencies` | 元 Trip に `frequencies` があれば複製するか |
| `time_shift_minutes` | 複製と同時にシフト。「30分後の便を作る」を1操作で済ませる |

`id_generation.rule` を返すのは、採番規則を差し替え可能な Service にしている（設計書 H-5）ため、どの規則で採番されたかを利用者と監査に見せるため。

**POST .../time-shift**

```json
// Request
{ "version": 4, "delta_seconds": 1800, "include_frequencies": true, "dry_run": true }

// 200 (dry_run)
{
  "dry_run": true,
  "affected": { "stop_times": 42, "frequencies": 2 },
  "preview": [
    {"stop_sequence": 1, "stop_name": "駅前",
     "arrival_time": {"before": "23:50:00", "after": "24:20:00"},
     "departure_time": {"before": "23:50:00", "after": "24:20:00"}},
    {"stop_sequence": 2, "...": "..."}
  ],
  "warnings": [{"code": "CROSSES_MIDNIGHT", "message": "24:00 を超える時刻が発生します。"}]
}
```

| 判断 | 理由 |
|---|---|
| `delta_seconds` を基本とし `delta_minutes` も受ける | 要件18 は分単位だが、秒単位のずれを直したい実務がある。内部は秒（設計書 D-1 原則3） |
| `dry_run` を持つ | 24時間超時刻をまたぐシフトは結果が直感に反するため、確定前に見せる |
| 負値になる場合は**適用前に 422** | `CHECK >= 0` に到達させない。`details.violations` に該当 `stop_sequence` と結果値を列挙（設計書 H-5） |
| `include_frequencies` | `frequencies.start_time` / `end_time` も同期させるか |

`dry_run: false` で `200` + 適用結果。`audit_logs` には `TIME_SHIFT` として `delta` と対象行数を記録する。

**POST .../recalc-stop-dist**

```json
// Request
{ "version": 4, "dry_run": true }

// 200
{
  "dry_run": true,
  "algorithm": "project_on_shape_monotonic",
  "shape": {"pk": 88, "shape_id": "SHP008", "dist_unit": "m"},
  "affected_rows": 42,
  "preview": [{"stop_sequence": 1, "before": null, "after": 0.0}, {"stop_sequence": 2, "before": null, "after": 412.7}],
  "warnings": [{"code": "NON_MONOTONIC_CANDIDATE", "stop_sequence": 17,
                "message": "折返し区間のため投影位置が単調増加になりません。前の停留所より先の位置を採用しました。"}]
}
```

**既定は `dry_run: true` とし、明示的に `false` を送らないと書き換えない。** 要件23 が「初期版では不用意に `stop_times.shape_dist_traveled` を書き換えない」「アルゴリズムと影響範囲を明確化する」と求めているため、API の既定値でそれを担保する。`algorithm` と `affected_rows` を必ず返す。

### 6-4. stop-times

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/stop-times` | viewer | 横断一覧（**キーセットページング必須**） |
| GET | `/api/datasets/{ds}/stop-times/{pk}` | viewer | 単行 |
| POST | `/api/datasets/{ds}/trips/{tripPk}/stop-times` | editor | 行追加 |
| PATCH | `/api/datasets/{ds}/stop-times/{pk}` | editor | 単セル編集 |
| DELETE | `/api/datasets/{ds}/stop-times/{pk}` | editor | 行削除 |

**全件取得の API は存在しない。** `GET /api/datasets/{ds}/stop-times` は `page_size` 上限 200・キーセットページング必須で、`page` パラメータを受け付けない（`400 INVALID_PAGINATION`）。要件36 の禁止事項を**API の形で守れないようにする**。

`PATCH` は親 Trip の `version` を送る（追加・更新・削除とも必須）。

```json
{ "version": 4, "departure_time": "07:06:00", "pickup_type": 1 }
```

`PATCH /api/datasets/{ds}/trips/{pk}/stop-times/{stop_time_pk}` は停車 1 件の到着・出発と `shift_following` を受け取り、親 Trip をロックして version 照合・対象更新・後続シフト・監査ログを単一トランザクションで行う。`version` は 1 回だけ進み、`trip_version` / `shifted_stop_times` / `delta_seconds` を返す。元の到着・出発のどちらかが空欄の停車で `shift_following: true` を指定すると `422` で拒否する（空欄を 0 秒として扱わない）。`stop_times` の追加・更新・削除も同じく親 Trip の `version` を必須とし、成功時に親の version を 1 回進める。

`stop_sequence` の変更は行わせない（`422 VALIDATION_ERROR`）。並べ替えは `PUT /api/datasets/{ds}/trips/{pk}/stop-times` で全置換する。個別行の `stop_sequence` を動かすと `UNIQUE(trip_pk, stop_sequence)` と衝突し、中間状態を作らざるを得なくなる。

**PUT /api/datasets/{ds}/trips/{pk}/stop-times**（全置換）

```json
{
  "version": 4,
  "stop_times": [
    {"stop_pk": 456, "arrival_time": "07:05:00", "departure_time": "07:05:00", "timepoint": 1},
    {"stop_pk": 457, "arrival_time": "07:08:00", "departure_time": "07:08:00"}
  ]
}
```

`stop_sequence` は**配列の順序から 1 起点で自動採番**する。利用者に連番を手で管理させない。既存行は `stop_pk` + 順序で照合して可能な限り再利用し、`pk` を無駄に変えない（Audit と Diff の粒度を保つため）。

### 6-5. services / calendar / calendar-dates

`services` を ID の受け皿とする設計（設計書 D-7）を API にも反映する。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/services` | viewer | 一覧（`source` と運行日数を含む） |
| POST | `/api/datasets/{ds}/services` | editor | 作成（calendar / dates を同時指定可） |
| GET | `/api/datasets/{ds}/services/{pk}` | viewer | 取得（calendar と dates を同梱） |
| PATCH | `/api/datasets/{ds}/services/{pk}` | editor | `service_id` 変更 |
| DELETE | `/api/datasets/{ds}/services/{pk}` | editor | 削除（Trip 参照時は `409 REFERENCED`） |
| PUT | `/api/datasets/{ds}/services/{pk}/calendar` | editor | 曜日・期間の設定（作成も兼ねる） |
| DELETE | `/api/datasets/{ds}/services/{pk}/calendar` | editor | calendar 行のみ削除 |
| GET | `/api/datasets/{ds}/services/{pk}/calendar-dates` | viewer | 例外日一覧 |
| POST | `/api/datasets/{ds}/services/{pk}/calendar-dates` | editor | 例外日追加（**配列で一括可**） |
| DELETE | `/api/datasets/{ds}/services/{pk}/calendar-dates/{date}` | editor | 例外日削除 |
| GET | `/api/datasets/{ds}/services/{pk}/effective-dates` | viewer | **運行日の展開結果** |

**GET /api/datasets/{ds}/services/{pk}**

```json
{
  "pk": 77, "service_id": "平日", "source": "both",
  "calendar": {
    "monday": 1, "tuesday": 1, "wednesday": 1, "thursday": 1, "friday": 1,
    "saturday": 0, "sunday": 0,
    "start_date": "20260401", "end_date": "20260930"
  },
  "calendar_dates": [
    {"date": "20260429", "exception_type": 2},
    {"date": "20260502", "exception_type": 1}
  ],
  "trip_count": 1820,
  "version": 2
}
```

**GET .../effective-dates?from=20260401&to=20260430**

```json
{
  "from": "20260401", "to": "20260430",
  "dates": ["20260401", "20260402", "..."],
  "count": 20,
  "excluded": [{"date": "20260429", "reason": "calendar_dates_removed"}],
  "added": [{"date": "20260502", "reason": "calendar_dates_added"}]
}
```

`calendar` の曜日設定と `calendar_dates` の例外を**サーバ側で合成**して返す。この計算をフロントに置くと、Export・Validation・UI の 3 箇所に同じロジックが分散する。Calendar Editor（要件24）はこの結果をそのまま描く。

期間指定は必須で、最大 366 日（`422 VALIDATION_ERROR`）。

**POST .../calendar-dates** は配列を受ける。

```json
{ "version": 2, "dates": [{"date": "20260429", "exception_type": 2}, {"date": "20260503", "exception_type": 2}] }
```

祝日をまとめて除外する操作が実務の基本単位であり、1日1リクエストは非現実的なため。既存日と重複した場合は `exception_type` を上書きする（UPSERT）。

### 6-6. shapes

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/shapes` | viewer | 一覧（`point_count` / `total_distance_m` / `trip_count`） |
| POST | `/api/datasets/{ds}/shapes` | editor | Shape 作成（空 or 点列指定） |
| GET | `/api/datasets/{ds}/shapes/{pk}` | viewer | 取得（GeoJSON 同梱） |
| PATCH | `/api/datasets/{ds}/shapes/{pk}` | editor | `shape_id` / `dist_unit` 変更 |
| DELETE | `/api/datasets/{ds}/shapes/{pk}` | editor | 削除（Trip 参照時は `409 REFERENCED`） |
| GET | `/api/datasets/{ds}/shapes/{pk}/points` | viewer | 点列 |
| PUT | `/api/datasets/{ds}/shapes/{pk}/points` | editor | **点列の全置換**（要件20・21 の保存口） |
| POST | `/api/datasets/{ds}/shapes/{pk}/points` | editor | 点の挿入 |
| PATCH | `/api/datasets/{ds}/shapes/{pk}/points/{ppk}` | editor | 点の移動 |
| DELETE | `/api/datasets/{ds}/shapes/{pk}/points/{ppk}` | editor | 点の削除 |
| GET | `/api/datasets/{ds}/shapes/{pk}/usage` | viewer | **共有 Trip の一覧** |
| POST | `/api/datasets/{ds}/shapes/{pk}/recalc-dist` | editor | `shape_dist_traveled` 再計算 |

**GET .../usage** — Shape 編集の破壊範囲を事前に示す（設計書 H-2）。

```json
{
  "shape_pk": 88, "shape_id": "SHP008",
  "trip_count": 34,
  "trips": [{"pk": 98765, "trip_id": "T1", "route": {"pk": 5, "route_short_name": "15"}}],
  "routes": [{"pk": 5, "route_short_name": "15", "trip_count": 34}]
}
```

**PUT .../points**

```json
{
  "version": 6,
  "mode": "new_shape",
  "new_shape_id": null,
  "apply_to_trip_pk": 98765,
  "recalc_dist": true,
  "simplify_tolerance_m": null,
  "points": [
    {"lat": 35.6812, "lon": 139.7671},
    {"lat": 35.6820, "lon": 139.7680}
  ]
}
```

| フィールド | 挙動 |
|---|---|
| `mode` | `overwrite`（この Shape を共有する全 Trip に影響）/ `new_shape`（**既定**。新 Shape を作り指定 Trip のみ差し替え） |
| `new_shape_id` | `mode=new_shape` で `null` なら自動生成（`{shape_id}_2` 等） |
| `apply_to_trip_pk` | `mode=new_shape` で必須。どの Trip を新 Shape に向けるか |
| `recalc_dist` | `shapes.shape_dist_traveled` を再計算するか（要件23）。`stop_times` 側は**触らない** |
| `simplify_tolerance_m` | `null` なら `app_settings.shape.simplify_tolerance_m` |
| `points` | `shape_pt_sequence` は**配列順から自動採番**（要件20 の「sequence 自動再採番」） |

```json
// 200
{
  "shape": {"pk": 91, "shape_id": "SHP008_2", "point_count": 428, "total_distance_m": 5124.8, "dist_unit": "m"},
  "created_new_shape": true,
  "reassigned_trips": [98765],
  "affected_trip_count": 1,
  "simplification": {"input_points": 1102, "output_points": 428, "tolerance_m": 1.0},
  "warnings": []
}
```

Error: `422 SHAPE_TOO_MANY_POINTS`（`shape.max_points` 超過。簡略化の上限 10m でクランプしても収まらない場合は**簡略化ではなくエラー**にする / 設計書 H-3）、`409 VERSION_CONFLICT`

**既定を `new_shape` にする理由**: 1つの `shape_id` は複数 Trip から共有されるのが通常で、Trip Editor から素直に編集すると他の Trip を壊す。安全側を既定にし、`overwrite` は利用者が共有数（`usage`）を見て明示的に選ぶ操作にする。

**POST .../recalc-dist** — `{ "version": 6, "dist_unit": "m" }`。`shapes.dist_unit` が `unknown` の Shape では `dist_unit` が必須（設計書 H-4）。省略時は `422 VALIDATION_ERROR`（`details.reason = "unit_unknown"`）。

### 6-7. translations と readings

低水準（GTFS 構造そのまま）と高水準（読み仮名として扱う）の2階層を用意する。

**低水準** — `translations` は 6-1 の共通 CRUD に従う。`record_id` 方式と `field_value` 方式の排他制約（設計書 D-12）に反すると `422 VALIDATION_ERROR`。

**高水準** — 編集 UI が `translations.txt` の構造を知らずに読み仮名を扱えるようにする（設計書 A-5-4）。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/readings` | viewer | 複数レコードの読み仮名を一括取得 |
| PUT | `/api/datasets/{ds}/readings` | editor | 読み仮名の UPSERT |
| DELETE | `/api/datasets/{ds}/readings` | editor | 読み仮名の削除 |
| GET | `/api/datasets/{ds}/readings/missing` | viewer | **読み仮名が欠けているレコード一覧** |

**GET /api/datasets/{ds}/readings?table=stops&field=stop_name&record_pks=456,457&languages=ja-Hrkt,en**

```json
{
  "items": [
    {"table": "stops", "record_pk": 456, "record_id": "23_1", "field": "stop_name",
     "value": "市役所前",
     "translations": {
       "ja-Hrkt": {"text": "しやくしょまえ", "via": "record_id", "translation_pk": 1201},
       "en":      {"text": "Shiyakushomae", "via": "field_value", "translation_pk": 1202}
     }}
  ]
}
```

`via` が `record_id` / `field_value` のどちらで解決されたかを返す。両方存在する場合は `record_id` 方式が優先される仕様（設計書 A-5-4）なので、**「実際に適用される読み」がどちらに由来するかを利用者に見せる**必要がある。

**PUT /api/datasets/{ds}/readings**

```json
{
  "table": "stops", "record_pk": 456, "field": "stop_name",
  "language": "ja-Hrkt", "text": "しやくしょまえ",
  "method": "record_id"
}
```

`method` の既定は `record_id`（同名停留所に別の読みを付けられるため安全）。サーバは対応する `translations` 行を UPSERT する。`record_id` は `record_pk` から自動解決するので、利用者は GTFS ID を意識しない。

**GET /api/datasets/{ds}/readings/missing?language=ja-Hrkt**

```json
{
  "items": [
    {"table": "stops", "field": "stop_name", "record_pk": 991, "record_id": "45_2", "value": "中央病院",
     "severity": "ERROR"},
    {"table": "routes", "field": "route_long_name", "record_pk": 12, "record_id": "R12", "value": "市内循環線",
     "severity": "WARNING"}
  ],
  "total": 47,
  "by_severity": {"ERROR": 3, "WARNING": 44}
}
```

Validation 結果からも同じ情報は得られるが、**「読み仮名を埋める」という作業に特化した一覧**を別に持たせる。GTFS-JP 移行作業の中心的な作業画面になるため（設計書 A-5-6）、Validation の汎用一覧を経由させるより直接的である。

### 6-8. 地図用エンドポイント

一覧 API とは別に、地図描画専用の軽量エンドポイントを持つ。属性を削り、ジオメトリを主体にする。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/datasets/{ds}/geo/stops` | viewer | Stops（GeoJSON FeatureCollection） |
| GET | `/api/datasets/{ds}/geo/shapes` | viewer | Shapes（GeoJSON） |
| GET | `/api/datasets/{ds}/trips/{pk}/map` | viewer | Trip の地図描画一式 |
| GET | `/api/datasets/{ds}/routes/{pk}/map` | viewer | Route の地図描画一式 |

**GET /api/datasets/{ds}/geo/stops?bbox=139.70,35.67,139.78,35.70&zoom=14&limit=5000**

```json
{
  "type": "FeatureCollection",
  "features": [
    {"type": "Feature", "id": 456,
     "geometry": {"type": "Point", "coordinates": [139.7671, 35.6812]},
     "properties": {"stop_id": "23_1", "stop_name": "市役所前", "location_type": 0}}
  ],
  "truncated": false,
  "total_in_bbox": 812
}
```

| パラメータ | 挙動 |
|---|---|
| `bbox` | `minLon,minLat,maxLon,maxLat`。PostGIS の GIST インデックスを使う |
| `zoom` | サーバ側の間引き判断に使う（設計書 C-4 の性能対策 2） |
| `limit` | 既定 5,000、最大 20,000。超過時は `truncated: true` |
| `route_pk` / `trip_pk` | 特定 Route / Trip の停留所に絞る |

**`truncated` を必ず返す。** 間引きや打ち切りが起きたことを隠すと「地図に出ていないから存在しない」という誤解を生む。フロントは `truncated: true` のとき「表示件数を制限しています」を出す。

**GET /api/datasets/{ds}/trips/{pk}/map** — Trip Editor と地図が1リクエストで揃う（要件14）。

```json
{
  "trip": {"pk": 98765, "trip_id": "T1", "trip_headsign": "市民病院（市役所経由）",
           "direction_id": 0, "jp_pattern_id": "8",
           "route": {"pk": 5, "route_short_name": "15", "route_color": "0066CC"}},
  "shape": {
    "pk": 88, "shape_id": "SHP008",
    "geometry": {"type": "LineString", "coordinates": [[139.7671, 35.6812], "..."]},
    "point_count": 428, "trip_count": 34
  },
  "stops": [
    {"stop_sequence": 1, "stop_time_pk": 5501,
     "stop": {"pk": 456, "stop_id": "23_1", "stop_name": "市役所前",
              "readings": {"stop_name": {"ja-Hrkt": "しやくしょまえ"}}},
     "geometry": {"type": "Point", "coordinates": [139.7671, 35.6812]},
     "arrival_time": "07:05:00", "departure_time": "07:05:00", "timepoint": 1}
  ]
}
```

Shape を持たない Trip では `shape: null`。停留所数が上限（5,000）を超える異常データでは `stops_truncated: true` を付ける。

### 5-6. Dataset の複製

```
POST /api/datasets/12/copy
{"name": "R8.10.1改正", "depth": "network"}

→ 201 {"dataset": {…, "source_type": "copy", "copied_from_dataset_id": 12},
       "source_dataset_id": 12, "depth": "network",
       "copied_rows": {"stops": 70, "routes": 2, "shape_points": 519, …},
       "notes": ["原本 ZIP は引き継いでいません…", "Validation は実行していません…"]}
```

権限は `manage_datasets`（admin）。**Dataset の作成だから**である。

`depth` は累積の 3 段階（`agency` / `network` / `all`）。設計書 E-11 のとおり、任意の組み合わせは許さない。`copied_rows` は**実際に複製した件数**で、参照先を失う行を落とした場合はここに差が出る。`notes` には引き継がなかったものを必ず入れる。

同じ Project 内で名前が重複すれば 409 `DUPLICATE_DATASET_NAME`、取り込み中の Dataset は 409 `DATASET_BUSY`、GTFS ID が空の行が複数ある表があれば 422（pk の張り替え先が決まらないため）。

---

### 6-11. 新規行の初期値（ID と事業者情報）

手でフィードを作るときに `+ 新規` の入力欄へ置く初期値。

```
GET /api/datasets/12/new-row-defaults?table=stops
→ {"table": "stops", "values": {"stop_id": "13_01", "stop_code": "01"}}

GET /api/datasets/12/new-row-defaults?table=stops&parent_pk=456
→ {"table": "stops", "values": {"stop_id": "1_03", "stop_code": "03"}}

GET /api/datasets/12/new-row-defaults?table=agency
→ {"table": "agency", "values": {}}
```

**サーバで数える。** 画面は 1 ページ分しか持っていないので、表示中の行から最大値を求めると飛び番や重複を作る。ID の一意性は Dataset 全体の話であり、全体を見られる場所で決めるほかない。集計は 1 本の SQL で行う（`trips` は数万行になりうる / 要件36）。

**単一の値ではなく列名の辞書を返す。** 停留所で親を選ぶと `stop_id` と `stop_code` の 2 つが同時に決まる。

**「連番らしい ID」にしか提案しない。** 実データで確かめた失敗が根拠である。

| 既存の ID | 提案 | 理由 |
|---|---|---|
| `1` `2` `3` | `4` | 連番 |
| `R0001` `R0002` | `R0003` | ゼロ埋めを保つ（桁が崩れると表計算経由で別 ID になる） |
| `10_01` `11_01` | `12_01` + `stop_code=01` | 枝番フラット（実在の GTFS-JP データで多い形） |
| `7230001002032` | **なし** | 法人番号。+1 すると別法人の番号になる |
| `1平日・土日祝_10時00分_系統101002` | **なし** | 系統と時刻を埋め込んだ ID。末尾を進めても無意味 |
| `WEEKDAY` | **なし** | 意味のある ID を機械が延長しない |

線引きは**数字 6 桁以内・接頭辞 8 文字以内**。形だけでは連番と意味のある ID を区別できないため、桁数で割り切る。提案できない場合は `values` が空で、画面は欄を空のままにする。

`stop_code`（標柱の枝番）は **`01`〜`99` で停留所の中で一意**にする。次の値は 2 通りの数え方を合わせて決める。

- `parent_station` で辿れる子（親子 2 階層）
- **同じ停留所番号を持つ `stop_id`**（`10_%`。枝番フラットでは親の行が無く辿れない）

枝番は `stop_id` の末尾と `stop_code` の**両方**から読む。片方だけを見ると、枝番が `stop_code` にしか入っていない行と重複する。`99` を越えたら**提案しない**（黙って 3 桁にすると案内の桁が崩れる）。

基準に標柱（`location_type=0`）を選ばれた場合は、**停留所番号まで戻して**数える（`10_01` を基準に `10_03` を返し、`10_01_01` のような 3 階層を作らない）。`parent_station` が標柱を指すのは GTFS としては誤りだが、その誤りに合わせて誤りを 2 つにしない。

**`stop_code` は作成時にサーバが埋める**（`POST /stops` で空欄のとき / 設計書 D-16）。提案は入力欄の初期値でしかなく、**列を隠している人・API や CLI から作る人には届かない**。埋め方は上と同じ規則で、次の 3 段。

| 条件 | 入れる値 |
|---|---|
| `location_type=1`（停留所グループ） | **入れない**（グループは標柱ではない） |
| `stop_id` が `1_07` の形 | `07`。**利用者が決めた ID と食い違わせない**（次の空き番が 03 でも、案内される番号は ID に書いた番号） |
| 親が指定されている | その停留所の中の次の空き番 |
| どれにも当てはまらない | **入れない**。停留所番号の分からない標柱に `01` を与えると、存在しないグループの 1 本目を名乗らせる |

入力された値は書き換えない。更新（`PATCH`）でも埋めない（あとから黙って値が増えるほうが分かりにくい）。

`stops` の `parent_pk` は**親（停留所）を選んで標柱を作る**ときに与える。他のテーブルでは 422。既存データが親子 2 階層（親 `1` / 子 `1_01`）か枝番フラット（`10_01` のみ）かをサーバが見分け、**既にある形に合わせる**。

**事業者情報も同じ経路で配る**（設計書 E-10）。Project に保存した会社概要が `agency` / `feed_info` / `attributions` / `jp_agency_info` の列へ入る。入り口を 2 つにすると片方を忘れるため、「+ 新規 を押したときに埋まっている値」という 1 つの話として扱う。

```
GET /api/projects/3/agency-profile
→ {"project_id": 3, "configured": true, "agency_name": "富山市",
   "agency_id": "7230001002032", …, "version": 1}

PUT /api/projects/3/agency-profile   （作成兼更新。既にある場合は version 必須）
```

未設定でも `GET` は 200 を返し `configured: false` を立てる（画面が「未設定」を描けるようにするため）。**保存しても既存の Dataset の行は変わらない。**

`agency_id` は**空の表でも提案しない**（`NO_FIRST_ID_TABLES`）。日本では法人番号を使う慣行があり、`1` を置くと意味のない ID を勧めることになる。法人番号は事業者情報に入れておけばそちらが配られる。

このエンドポイントは固定パスなので、汎用の `/{ds}/{resource}` より先に登録する（`main.py`）。

### 6-9. GTFS-JP 旧版拡張

Tier C（設計書 D-14）。第4.0版データでは空になる。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| CRUD | `/api/datasets/{ds}/jp/agency-info` | viewer / editor | `agency_jp.txt` 相当（agency と 1:0..1） |
| CRUD | `/api/datasets/{ds}/jp/route-info` | viewer / editor | `routes_jp.txt` 相当（route と 1:0..1） |
| CRUD | `/api/datasets/{ds}/jp/offices` | viewer / editor | `office_jp.txt` 相当 |
| CRUD | `/api/datasets/{ds}/jp/patterns` | viewer / editor | `pattern_jp.txt` 相当 |
| GET | `/api/datasets/{ds}/jp/patterns/{pk}/trips` | viewer | この停車パターンの Trip 一覧 |

**中身は 6-1 の汎用テーブル API と同一である。** 一覧・単行・作成・更新・削除・被参照のいずれも同じ Service（`gtfs_write_service`）を通り、`version` 必須・Audit 記録・参照確認の規則がそのまま効く。旧版だからといって別実装を置くと、楽観ロックや Audit の抜けた経路が増える。ルータを分けているのは登録順のためだけで（`/{ds}/jp/offices` は `/{ds}/{resource}/{pk}` と同じセグメント数なので、汎用より後に登録すると `pk="offices"` と解釈されて 422 になる）、`main.py` は JP を先に登録する。

1:0..1 の 2 つ（`agency-info` / `route-info`）は**親の pk をそのまま主キーにする**。したがって:

- 作成は `POST` に親を指定する（`{"agency_id_pk": 12, ...}`）。応答の `pk` は親の pk と等しい
- 2 度目の作成は **409 `ROW_EXISTS`**（DB の主キー違反の文面は見せない）
- 更新で**対象の付け替えはできない**（422）。主キーが変わり、画面が持つ `pk` が黙って別の行を指すことになる。別の対象に移すなら「新しい行を作って元を消す」

当初は「ID を採番する余地がないので `POST` を持たず `PUT`（作成兼更新）にする」としていたが、**汎用の行編集 UI がすべての表で `POST` / `PATCH` を使う**ため、この 2 つだけ別の作法にすると画面側に分岐が生まれる。利用者から見た選択肢は増えない（親を選ぶことが「どの行を作るか」の指定である）。

`jp_parent_route_id` と `jp_pattern_id` は `routes` / `trips` の属性なので通常の PATCH で編集する。値の候補は補助エンドポイントで得る。

```
GET /api/datasets/12/routes/jp-parent-route-ids
→ {"items": [{"value": "1", "route_count": 8}, {"value": "2", "route_count": 5}]}

GET /api/datasets/12/trips/jp-pattern-ids
→ {"items": [{"value": "8", "trip_count": 34, "master": null}]}
```

`master` が `null` なのは `pattern_jp.txt` が廃止され ID だけが残る第4.0版の正常な状態を示す（設計書 D-9）。

### 6-10. 仕様メタデータ

汎用テーブル UI を駆動する。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/spec/profiles` | viewer | 利用可能なプロファイル一覧 |
| GET | `/api/spec/tables` | viewer | 全テーブルの列定義 |
| GET | `/api/spec/tables/{table}` | viewer | 単一テーブルの列定義 |

**GET /api/spec/tables/stops?profile=gtfs_jp_4**

```json
{
  "table": "stops",
  "gtfs_file": "stops.txt",
  "tier": "A",
  "file_requirement": "必須",
  "editable": true,
  "primary_gtfs_id": "stop_id",
  "keyword_search_columns": ["stop_id", "stop_name", "stop_code"],
  "columns": [
    {"name": "stop_id", "type": "string", "requirement": "必須",
     "editable": true, "sortable": true, "filterable": true,
     "filter_ops": ["eq","ne","contains","starts","ends","in"],
     "label": "停留所ID", "description": "..."},
    {"name": "stop_lat", "type": "number", "requirement": "必須",
     "min": -90, "max": 90, "editable": true, "sortable": true, "filterable": true,
     "filter_ops": ["eq","ne","lt","lte","gt","gte","between","isnull"], "label": "緯度"},
    {"name": "location_type", "type": "enum", "requirement": "必須",
     "values": [{"value": 0, "label": "停留所・のりば"}, {"value": 1, "label": "駅・ターミナル"}],
     "editable": true, "sortable": true, "filterable": true, "filter_ops": ["eq","ne","in"]},
    {"name": "stop_timezone", "type": "string", "requirement": "不要",
     "editable": true, "sortable": false, "filterable": false, "label": "タイムゾーン"}
  ],
  "reading_fields": [{"field": "stop_name", "reading_requirement": "必須"}]
}
```

**このエンドポイントを置く理由**は 2 つある。

1. **フロントにテーブル定義を二重管理させない。** 20 近い GTFS テーブルの列・型・ラベル・許可演算子をフロントに書くと、`gtfs/spec/` との乖離が必ず起きる。DataTable / フィルタ UI / 編集フォームをこの定義から生成する
2. **`requirement` がプロファイルに依存する。** 同じ `location_type` が `gtfs_jp_4` では「必須」、`international` では「任意」になる（設計書 A-5-5）。必須マークの表示をサーバの真実に従わせる

`sortable` / `filterable` は 1-6 のホワイトリストと同一の情報源を使う。**API が受け付ける操作と UI が提示する操作が定義上ずれない。**

---

## 7. 経路探索

Dataset に依存しないため `/api/routing/*` に置く。**すべて読み取り専用で、DB を変更しない**（要件22 / 設計書 H-2）。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/routing/capabilities` | viewer | エンジンの機能 |
| POST | `/api/routing/route` | editor | 経路探索（Preview） |
| POST | `/api/routing/match` | editor | マップマッチング |
| POST | `/api/datasets/{ds}/trips/{pk}/shape-candidate` | editor | Trip の停留所列から Shape 候補生成 |

**GET /api/routing/capabilities**

```json
{
  "engine": "valhalla",
  "configured": true,
  "costings": [{"value": "bus", "label": "バス"}, {"value": "auto", "label": "自動車"}],
  "default_costing": "bus",
  "supports_map_matching": true,
  "supports_exclusions": true,
  "max_waypoints": 50
}
```

`configured: false`（`routing.engine = none` または接続不能）のとき、フロントは経路生成 UI を無効表示する。手動 Shape 編集は影響を受けない（設計書 H-1）。

**POST /api/routing/route**

```json
// Request
{
  "waypoints": [
    {"lat": 35.6812, "lon": 139.7671, "type": "break"},
    {"lat": 35.6850, "lon": 139.7700, "type": "via"},
    {"lat": 35.6900, "lon": 139.7750, "type": "break"}
  ],
  "costing": "bus",
  "exclude_locations": [{"lat": 35.6870, "lon": 139.7720}],
  "simplify_tolerance_m": 1.0
}

// 200
{
  "geometry": {"type": "LineString", "coordinates": [[139.7671, 35.6812], "..."]},
  "distance_m": 2418.4,
  "duration_s": 412,
  "legs": [{"distance_m": 1180.2, "duration_s": 201}, {"distance_m": 1238.2, "duration_s": 211}],
  "point_count": 214,
  "simplification": {"input_points": 688, "output_points": 214, "tolerance_m": 1.0},
  "engine": {"name": "valhalla", "costing": "bus"},
  "warnings": []
}
```

| Error | 条件 |
|---|---|
| `409 ROUTING_NOT_CONFIGURED` | エンジン未構成 |
| `422 ROUTING_TOO_MANY_WAYPOINTS` | `max_waypoints` 超過 |
| `422 ROUTING_NO_ROUTE` | 経路なし（`details.between` に該当区間） |
| `502 ROUTING_ENGINE_ERROR` | エンジンのエラー（`details` に内部情報は含めない） |
| `504` | タイムアウト |
| `429 RATE_LIMITED` | ユーザー毎 30req/min |

**保存はしない。** レスポンスに `shape_pk` や保存済み ID は一切含まれない。保存は `PUT /api/datasets/{ds}/shapes/{pk}/points`（6-6）に `points` を渡す明示的な操作でのみ起こる。

**POST /api/datasets/{ds}/trips/{pk}/shape-candidate** — Trip の `stop_times` から停留所座標列を組み、そのまま経路探索する糖衣。

```json
// Request
{ "costing": "bus", "from_stop_sequence": 1, "to_stop_sequence": 12, "via": [], "simplify_tolerance_m": null }

// 200 — /api/routing/route と同じ形 + 使った停留所
{ "geometry": {...}, "distance_m": 8120.5, "waypoints_used": [{"stop_sequence": 1, "stop_pk": 456}, "..."], "...": "..." }
```

これも読み取り専用。「Trip を選び、区間を指定して経路を引き、Preview を見て保存する」（要件21 の操作手順）を最短手数にするための入口で、保存経路は増やさない。

---

## 8. Background Job

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/jobs` | viewer | 一覧（`dataset_id` / `type` / `status`） |
| GET | `/api/jobs/{id}` | viewer | 状態取得 |
| POST | `/api/jobs/{id}/cancel` | editor | キャンセル要求 |

**GET /api/jobs/{id}**

```json
{
  "id": 601, "type": "IMPORT_ZIP", "status": "running",
  "dataset_id": 12, "project_id": 3,
  "progress": 64, "step": "stop_times を投入中 (823,000 / 1,284,022 行)",
  "params": {"filename": "gtfs_2026_04.zip", "replace": true},
  "result": null,
  "error_code": null, "error_message": null,
  "queued_at": "...", "started_at": "...", "finished_at": null,
  "created_by": {"id": 2, "username": "editor1"}
}
```

`Retry-After: 2` を付けてポーリング間隔を示す。完了時は `result` に成果物の参照が入る。

```json
{
  "status": "completed",
  "result": {
    "validation_run_id": 91, "error_count": 3, "warning_count": 214,
    "row_counts": {"stops": 4821, "stop_times": 1284022},
    "gtfs_jp_version": "jp_3",
    "duration_s": 47.2
  }
}
```

失敗時は `error_code`（2章のコード）と利用者向け `error_message` のみ。**Stack Trace は入れない**（要件38）。`params` に認証情報を入れない（設計書 I-5）。

`POST /api/jobs/{id}/cancel` は協調的キャンセル。`queued` なら即 `canceled`、`running` ならフラグを立てて次のチェックポイントで停止する（`202`）。停止できない種別（COPY 中の COMMIT 等）では `409`。

---

## 9. 差分（Diff）

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/diff-sets` | viewer | 一覧 |
| POST | `/api/diff-sets` | editor | 作成（Dataset の編集履歴から生成） |
| GET | `/api/diff-sets/{id}` | viewer | 取得 |
| DELETE | `/api/diff-sets/{id}` | editor | 削除 |
| GET | `/api/diff-sets/{id}/entries` | viewer | エントリ一覧 |
| GET | `/api/diff-sets/{id}/export` | viewer | JSON ダウンロード |
| POST | `/api/diff-sets/import` | editor | JSON アップロード |
| POST | `/api/datasets/{ds}/diff-sets/{id}/dry-run` | editor | 適用の事前検査 |
| POST | `/api/datasets/{ds}/diff-sets/{id}/apply` | editor | 適用（非同期） |

**POST /api/diff-sets**

```json
{ "name": "2026年4月 経由変更", "source_dataset_id": 12, "from": "2026-04-01T00:00:00Z", "to": "2026-04-30T23:59:59Z", "tables": ["trips", "stop_times"] }
```

期間とテーブルを指定して `audit_logs` から差分を組み立てる。エントリの `record_key` は**GTFS 自然キー**（設計書 E-8）。

**GET /api/diff-sets/{id}/export** の形式は要件25 の例に従う。

```json
{
  "format_version": "1.0",
  "name": "2026年4月 経由変更",
  "source": {"dataset_name": "2026年4月ダイヤ", "gtfs_jp_version": "jp_3", "base_sha256": "..."},
  "entries": [
    {"seq": 1, "table": "trips", "operation": "UPDATE",
     "record_key": {"trip_id": "T1"},
     "before": {"trip_headsign": "市民病院"},
     "after": {"trip_headsign": "市民病院（市役所経由）"}},
    {"seq": 2, "table": "stop_times", "operation": "DELETE",
     "record_key": {"trip_id": "T1", "stop_sequence": 5},
     "before": {"stop_id": "23_1", "arrival_time": "07:12:00"}, "after": null}
  ]
}
```

**POST .../dry-run** は適用可否を返す。

```json
{
  "applicable": false,
  "summary": {"total": 128, "resolvable": 126, "unresolvable": 2},
  "unresolvable": [
    {"seq": 44, "table": "stop_times", "reason": "PARENT_NOT_FOUND",
     "record_key": {"trip_id": "T99", "stop_sequence": 3},
     "message": "trip_id 'T99' がこの Dataset に存在しません。"}
  ],
  "base_matches": false,
  "base_warning": "この差分は別の内容の Dataset に対して作られています。"
}
```

`POST .../apply` は `202`。適用後は**必ず Validation を実行する**（要件25）ので、`jobs.result` に `validation_run_id` が入る。`applicable: false` の差分を強制適用したい場合は `{"force": true}` を admin のみに許す。

---

## 10. GTFS Realtime

Static とは独立させる（設計書 F）。

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/realtime/feeds` | viewer | Feed 一覧 |
| POST | `/api/realtime/feeds` | editor | 登録 |
| GET | `/api/realtime/feeds/{id}` | viewer | 取得 |
| PATCH | `/api/realtime/feeds/{id}` | editor | 更新（`version` 必須） |
| DELETE | `/api/realtime/feeds/{id}` | editor | 削除 |
| POST | `/api/realtime/feeds/{id}/poll` | editor | 手動取得（非同期） |
| POST | `/api/realtime/feeds/{id}/rematch` | editor | Static 再照合（非同期） |
| GET | `/api/realtime/feeds/{id}/health` | viewer | 取得状況・照合率 |
| GET | `/api/realtime/feeds/{id}/snapshots` | viewer | スナップショット履歴 |
| GET | `/api/realtime/vehicles` | viewer | **最新の車両位置** |
| GET | `/api/realtime/trip-updates` | viewer | Trip Update |
| GET | `/api/realtime/alerts` | viewer | Alert |

**POST /api/realtime/feeds**

```json
{
  "name": "○○バス Vehicle Position",
  "feed_url": "https://example.jp/rt/vehicle.pb",
  "feed_kind": "vehicle_positions",
  "related_dataset_id": 12,
  "polling_interval_sec": 30,
  "enabled": true,
  "timezone": "Asia/Tokyo",
  "auth_header_name": "X-API-Key",
  "auth_secret_ref": "RT_FEED_1_KEY"
}
```

`auth_secret_ref` は**環境変数のキー名**であり、値そのものは受け取らず保存もしない（設計書 F-1）。値を送ろうとした場合は `422 VALIDATION_ERROR`。`feed_url` は Import と同じ SSRF 検証を通す（`422 URL_NOT_ALLOWED`）。

**Realtime データは編集できない**（要件33）。`realtime_*` の観測データに対する POST / PATCH / DELETE は提供しない。

**GET /api/realtime/vehicles?feed_id=1&bbox=...&match_status=in:matched,matched_by_descriptor**

`realtime_vehicle_latest`（設計書 F-1）を引くので、履歴量に関係なく応答が一定コストになる。

```json
{
  "type": "FeatureCollection",
  "features": [
    {"type": "Feature", "id": "1:V001",
     "geometry": {"type": "Point", "coordinates": [139.7671, 35.6812]},
     "properties": {
       "feed_id": 1, "vehicle_id": "V001", "vehicle_label": "1234",
       "bearing": 92.0, "speed": 8.3, "current_status": 2,
       "feed_timestamp": "2026-08-09T11:20:30Z",
       "trip_id": "T1", "route_id": "15",
       "match_status": "matched",
       "matched_trip": {"pk": 98765, "trip_id": "T1",
                        "route": {"pk": 5, "route_short_name": "15"}},
       "occupancy_status": null
     }}
  ],
  "as_of": "2026-08-09T11:20:35Z",
  "stale_threshold_s": 120
}
```

`match_status` を**必ず属性として返す**（設計書 F-2）。照合できない Entity は `unmatched_trip` / `added_trip` 等として正常に返り、エラーにしない（要件32）。フロントは色分けで区別する。

`as_of` と `stale_threshold_s` を返すのは、古い位置情報を「現在地」として描かせないため。

**GET /api/realtime/feeds/{id}/health** — Feed の健全性を1画面で見る。

```json
{
  "feed_id": 1, "enabled": true,
  "last_polled_at": "2026-08-09T11:20:30Z",
  "last_success_at": "2026-08-09T11:20:30Z",
  "consecutive_failures": 0,
  "last_error": null,
  "recent": {
    "window_minutes": 60, "poll_count": 120, "success_count": 119,
    "entity_count": 4210,
    "match_rate": 0.973,
    "by_match_status": {"matched": 4096, "matched_by_descriptor": 18, "unmatched_trip": 94, "added_trip": 2}
  },
  "related_dataset": {"id": 12, "name": "2026年4月ダイヤ", "feed_end_date": "20260930"}
}
```

`match_rate` を指標として出すのは、**照合率の低下がダイヤ改正の取り込み漏れのシグナル**になるため。`related_dataset.feed_end_date` を併記すると「Static の有効期間が切れている」ことに気付ける。

---

## 11. 監査ログと設定

| Method | URL | 権限 | 概要 |
|---|---|---|---|
| GET | `/api/audit-logs` | **admin** | 一覧 |
| GET | `/api/audit-logs/{id}` | **admin** | 取得（before / after 全体） |
| GET | `/api/audit-logs/export` | **admin** | CSV ダウンロード |
| GET | `/api/settings` | admin | 設定一覧 |
| PATCH | `/api/settings` | admin | 設定変更 |
| GET | `/api/health` | 全員 | ヘルスチェック |

**監査ログに書き込む API は存在しない。** 記録は Service 層が行い、HTTP からは読めるだけ（要件26）。DB ロールでも `audit_logs` の UPDATE / DELETE を許可しない（設計書 E-7）。

```
GET /api/audit-logs?dataset_id=12&action=in:DELETE,COPY_TRIP&user_id=eq:2
      &created_at=between:2026-08-01T00:00:00Z,2026-08-09T23:59:59Z
```

```json
{
  "items": [{
    "id": 88123, "action": "COPY_TRIP",
    "user": {"id": 2, "username": "editor1"},
    "dataset": {"id": 12, "name": "2026年4月ダイヤ"},
    "dataset_name_snapshot": "2026年4月ダイヤ",
    "entity_type": "trips", "entity_id": 99001, "entity_gtfs_id": "T1_copy",
    "summary": "Trip 'T1' を 'T1_copy' として複製（stop_times 42行）",
    "request_id": "01J2X9K7QF3M8Z",
    "created_at": "2026-08-05T03:10:00Z"
  }],
  "total": 412
}
```

一覧では `before_data` / `after_data` の全体を返さず `summary` のみとする。数百 KB の JSONB を一覧で返すと転送量が破綻するため。詳細は `GET /api/audit-logs/{id}` で取る。

**PATCH /api/settings**

```json
{ "export.target_spec": "gtfs_jp_4", "realtime.retention_days": 14 }
```

キーは設計書 E-9 の一覧。未知キーは `422 VALIDATION_ERROR`。変更は `audit_logs` に `action = PERMISSION_CHANGE` ではなく `UPDATE` / `entity_type = app_settings` で記録する。

**GET /api/health**

```json
{"status": "ok", "version": "0.1.0",
 "checks": {"database": "ok", "redis": "ok", "worker": "ok", "routing_engine": "not_configured"}}
```

`routing_engine` が `not_configured` でも `status: ok` とする。経路探索は任意機能であり、これが原因でヘルスチェックが落ちるとデプロイが不必要に失敗する。

---

## 12. 権限マトリクス

| エンドポイント群 | admin | editor | viewer |
|---|---|---|---|
| `POST /api/auth/login` `/logout` `/me` `/password` | ✅ | ✅ | ✅ |
| `/api/users/*` | ✅ | ✖ | ✖ |
| `GET /api/projects/*` | ✅ | ✅ | ✅ |
| `POST` `PATCH` `DELETE /api/projects/*` | ✅ | ✖ | ✖ |
| `GET /api/datasets/*`（閲覧全般） | ✅ | ✅ | ✅ |
| `POST /api/datasets` `DELETE /api/datasets/{ds}` `POST .../duplicate` | ✅ | ✖ | ✖ |
| `PATCH /api/datasets/{ds}` `.../spec` | ✅ | ✅ | ✖ |
| `POST /api/datasets/{ds}/import/*` | ✅ | ✅ | ✖ |
| `POST /api/datasets/{ds}/exports` | ✅ | ✅ | ✖ |
| `POST /api/datasets/{ds}/exports`（`ignore_errors: true`） | ✅ | ✖ | ✖ |
| `POST /api/datasets/{ds}/validation/runs` | ✅ | ✅ | ✖ |
| GTFS テーブル `POST` `PATCH` `PUT` `DELETE` | ✅ | ✅ | ✖ |
| `POST .../copy` `.../time-shift` `.../recalc-stop-dist` | ✅ | ✅ | ✖ |
| `PUT .../shapes/{pk}/points` `.../recalc-dist` | ✅ | ✅ | ✖ |
| `PUT` `DELETE /api/datasets/{ds}/readings` | ✅ | ✅ | ✖ |
| `/api/datasets/{ds}/jp/*`（更新系） | ✅ | ✅ | ✖ |
| `GET /api/routing/capabilities` | ✅ | ✅ | ✅ |
| `POST /api/routing/route` `/match` `.../shape-candidate` | ✅ | ✅ | ✖ |
| `GET /api/jobs/*` | ✅ | ✅ | ✅ |
| `POST /api/jobs/{id}/cancel` | ✅ | ✅ | ✖ |
| `/api/diff-sets/*`（更新系・適用） | ✅ | ✅ | ✖ |
| `POST .../apply`（`force: true`） | ✅ | ✖ | ✖ |
| `/api/realtime/feeds/*`（更新系） | ✅ | ✅ | ✖ |
| `GET /api/realtime/*` | ✅ | ✅ | ✅ |
| `/api/audit-logs/*` | ✅ | ✖ | ✖ |
| `GET` `PATCH /api/settings` | ✅ | ✖ | ✖ |
| `GET /api/spec/*` `/api/health` | ✅ | ✅ | ✅ |

`viewer` に経路探索を許さないのは、外部エンジンへのリクエストを発生させる操作であり閲覧ではないため。

**Permission Test の方針**（要件43）: このマトリクスを機械可読な表（`tests/permissions.yaml`）として持ち、全エンドポイント × 全 Role を自動生成でテストする。新規エンドポイントが表に無ければテストが失敗するようにし、認可漏れを構造的に検出する。

---

## 13. OpenAPI と型生成

| 項目 | 方針 |
|---|---|
| 提供 | `/api/openapi.json`、`/api/docs`（Swagger UI）、`/api/redoc` |
| 公開範囲 | 認証必須（組織内利用のため無認証公開はしない） |
| 型生成 | `openapi-typescript` で `frontend/src/api/schema.d.ts` を生成 |
| CI | 生成物の差分が残っていればビルド失敗（スキーマとフロント型の乖離を防ぐ） |
| `operationId` | `<resource>_<action>` で固定（`stops_list`, `trips_copy`）。生成コードの命名を安定させる |
| エラー応答 | 全エンドポイントに共通の `ErrorResponse` を宣言し、`code` を列挙型として出す |

`code` を OpenAPI の列挙型に出すことで、フロントのエラー分岐が文字列リテラルではなく型で守られる。

---

## 14. レート制限とサイズ上限

| 対象 | 制限 |
|---|---|
| ログイン | IP + username で 5回 / 15分 → `429` |
| パスワードリセット要求 | メールアドレス + IP で 3回 / 60分 → `429` |
| サインアップ要求 | メールアドレス + IP で 3回 / 60分 → `429` |
| MFAコード検証 | user_id + IP で 5回 / 5分（`challenge_token` の有効期限と同じ窓）→ `429` |
| Import 起動 | ユーザー毎 同時 1 件 → `409 JOB_ALREADY_RUNNING` |
| 経路探索 | ユーザー毎 30 req / 分 → `429` |
| 一般 API | ユーザー毎 600 req / 分（誤ったポーリング実装の保険） |
| `page_size` | 最大 200 |
| `geo/*` の `limit` | 既定 5,000 / 最大 20,000 |
| Trip の `stop_times` 一括取得 | 最大 5,000 行 |
| `PUT shapes/{pk}/points` の点数 | `shape.max_points`（既定 10,000） |
| `POST calendar-dates` の配列 | 最大 1,000 件 |
| Upload サイズ | `GTFS_MAX_UPLOAD_SIZE`（既定 512MB） |
| リクエスト body（JSON） | 10MB |

`429` には `Retry-After` を必ず付ける。

---

## 15. 要件との対応確認

| 要件 | 対応 |
|---|---|
| 13（Pagination / Sort / Filter / Search / 列切替） | 1-6 の共通規約 + `fields` + `/api/spec/tables` |
| 16（参照整合性・黙って消さない） | 1-8 の2段階削除 + `cascade` のテーブル明示列挙 |
| 17（Trip 複製） | `POST .../trips/{pk}/copy`（6-3） |
| 18（時刻シフト） | `POST .../time-shift` + `dry_run` + 負値の事前拒否（6-3） |
| 19（Stop 位置編集） | `PATCH .../stops/{pk}/location`（6-2） |
| 20（Shape 編集・sequence 自動再採番） | `PUT .../shapes/{pk}/points`（6-6） |
| 21 / 22（経路生成・Preview 必須） | 7章。保存経路は 6-6 のみ |
| 23（shape_dist_traveled） | `recalc-dist`（shapes）と `recalc-stop-dist`（既定 dry_run）を分離 |
| 24（Calendar 編集） | 6-5 + `effective-dates` |
| 25（差分） | 9章 |
| 26（監査ログ） | 11章。書き込み API なし |
| 32（Unmatched を正常扱い） | 10章の `match_status` |
| 33（Realtime は編集不可） | 更新系エンドポイントを提供しない |
| 34（楽観的ロック 409） | 1-7 |
| 36（stop_times 全件禁止） | 6-4。`page` を受け付けない |
| 37（Job Status） | 8章 |
| 38（統一エラー） | 1-12 / 2章 |
| 42（Validation → Entity 遷移） | 5-4 の `link.resource` |

---

## 16. 次のステップ

Phase 4（UI 設計）として以下を提示する。

- 画面一覧と遷移図
- Dataset Detail / GTFS Table / Map / Trip Editor / Shape Editor の詳細設計
- GTFS-JP 移行作業（読み仮名の一括入力、プロファイル切替と再検証）の画面フロー
- 保存・キャンセル・確認ダイアログ・Loading・Job 進捗の扱い（要件42）

未解決のまま進めて差し支えない項目は設計書 [01](01-architecture-and-database.md) の「未解決（暫定案で進行）」に記載済み。本 API 設計で新たに生じた確認事項はない。
