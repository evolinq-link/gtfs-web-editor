# gtfs-server

GTFS データ（現在のリリースは GTFS Static）をブラウザから管理・閲覧・編集・検証・エクスポートする Web システム。

**現在のリリースは「GTFS Static の編集ツール」**（作成・取り込み・編集・検証・出力）。GTFS Realtime（M9）は次の段階で対応する（[設計書 J-2](docs/design/01-architecture-and-database.md)）。

**準拠仕様**: 公共交通運行情報標準データ仕様（GTFS-JP）第 4.0 版（令和8年3月19日・国土交通省総合政策局）+ GTFS 国際標準。GTFS-JP 初版〜第3版のデータも取り込める。

### GTFS-JP 第4.0版の対応範囲

- **GTFS Static（基本17ファイル）**: 基本15ファイル + Pathways 2ファイルを正規化して、閲覧・編集・検証・Export できます。GTFS-JP 旧版4ファイル（`agency_jp` など）も Import と旧版出力に対応します。
- **Fares V2（11ファイル）と Flex（4ファイル + `stop_times` の Flex 列）**: 仕様上は任意です。本システムでは原本 ZIP からそのまま出力する Tier D 扱いで、正規化・編集・参照整合性の検証は行いません。含まれる Dataset の Export は「未検証」になります。
- **GTFS Realtime（第2部）**: 未対応です（M9）。
- **GBFS（第3部）**: 対象外です。
- **出力の準拠判定**: Validation ERROR が残る出力は準拠ではありません。既定では壊れたフィードを手元で直せるよう出力を許可しますが、Export の履歴・API に `compliance_status`（`compliant` / `errors` / `unverified` / `not_applicable`）と `compliant` を返します。ERROR での出力を禁止する環境は `EXPORT_BLOCK_ON_ERROR=true` を設定します。

---

## 実装状況

設計は完了している（[docs/design/](docs/design/)）。実装は Milestone 単位で進める。

| Milestone | 内容 | 状態 |
|---|---|---|
| **M0** | 足場（Docker / 設定 / ログ / エラー / Alembic / CI） | ✅ 完了 |
| **M1** | 認証・Project・権限・Seed・ログイン画面 | ✅ 完了 |
| **M2** | GTFS Static スキーマ（Tier A/B/C + JP 拡張）・仕様レジストリ | ✅ 完了 |
| **M3** | Import（ZIP / URL / CLI）・Parser・GTFS-JP Validation | ✅ 完了 |
| **M4** | 閲覧 API + Viewer（汎用テーブル画面 / Validation / Job / Import 画面 / Project 詳細） | ✅ 完了 |
| **M5** | 地図（Stops / Shape / Route / Trip・Canvas 描画・クラスタリング） | ✅ 完了 |
| **M6** | 編集・Trip 複製・時刻シフト・読み仮名・Calendar・Audit | ✅ 完了 |
| **M7** | Shape Editor + 経路探索（RoutingAdapter / GraphHopper。API キーは利用者ごと） | ✅ 完了 |
| **M8** | Export + Round Trip Test | ✅ 完了（ZIP 出力・Job・履歴・詳細・ダウンロード・Round Trip 判定・未知ファイルの引き継ぎ・`block_on_error`） |
| M9 | GTFS Realtime | 次段階（初回リリース「GTFS Static 編集ツール」の範囲外。受入条件 21〜25 はここで満たす / 設計書 J-2） |
| **M10** | 差分（Diff） | ✅ 完了（Project 内の2 Dataset 比較・テーブル別の追加/削除/変更件数・`trips`/`stop_times` の詳細パネル） |
| **M11** | 品質（テスト・監視・E2E） | 🚧 進行中（済: テスト網羅〔backend 1,408件・カバレッジ下限 86%・frontend 単体 66件〕・Backup と失敗の通知・Rate Limit・外形監視・E2E〔煙テスト・役割別の見え方・「一から作る」・監査ログ・表編集回帰・モバイル幅 全28件〕・本番イメージの脆弱性検査・取り込みの原子性と中止・監査ログ画面・性能（EXPLAIN）検証。残: 初回リリースの受入条件〔要件49 の 1〜20・追加条件 A-1〜A-5〕とテストの対応表、および不足分の E2E） |

Milestone の詳細と受入条件は [docs/design/01-architecture-and-database.md](docs/design/01-architecture-and-database.md) の J 章にある。

受入条件は [docs/requirements/acceptance-criteria.md](docs/requirements/acceptance-criteria.md) にある。

**いま動くもの**（画面ごとの使い方は、アプリの「マニュアル」〔`frontend/public/manual/`〕にある）:

- **入口とアカウント** … トップページ → ログイン（MFA〔TOTP〕・端末の記憶・reCAPTCHA は任意）。メール確認つきのオンラインサインアップとパスワードの再設定（どちらもメール送信の設定が要る）。管理者によるユーザー管理。表示言語は日本語 / 英語
- **Project / Dataset** … ウィザード（プロジェクト → Dataset → 取り込み → 結果）・Dataset の複製（ダイヤ改正のひな形）・削除・事業者情報（新規作成の初期値）・メンバーと権限
- **取り込みと出力** … ZIP のドラッグ＆ドロップ / URL / **GTFS データリポジトリ**、API / CLI。取り込みは**全部入るか、何も変わらないか**のどちらかで、途中で中止もできる。出力は版を選んで ZIP に
- **閲覧と編集** … 24 テーブルの表（ページング・並び替え・絞り込み〔URL に残るので「戻る」で消えない〕・列選択・CSV）・地図（停留所 / Shape / Route / Trip、ドラッグで位置変更）・Trip Editor（複製・時刻シフト）・**Shape Editor**・運行日（祝日の一括設定）・運賃（均一 / ゾーン / 対キロ）・読み仮名・GTFS 作成の手順一覧
- **確認と配布** … Validation（指摘から直す画面へ直行）・改正差分（2 つの Dataset の比較）・バス停時刻表とマイ時刻表（PDF / Excel）・処理（Job）の一覧
- **運用** … 有効期限が近い Dataset の**警告メール**・`/api/health` による外形監視（キューの滞留・バックアップの失敗も検知）・バックアップと復元試験・デプロイスクリプト

すべての書き込みは監査ログに残る。経路探索エンジンは**任意**で、未構成でも手動編集はすべて使える。

検証済み事項:

| 項目 | 結果 |
|---|---|
| 性能（停車時刻 100 万行・停留所 3 万件の Dataset × 2） | 画面の主要 API 17 本中 16 本が 0.35 秒以下（中央値）。索引の不足 2 件を直した |
| `docker compose up --build --wait` | 6 サービスすべて healthy |
| `GET /api/health` | `status: ok` / database・redis・worker・job_queue が `ok`、backup・routing_engine が `not_configured`（開発既定） |
| `alembic upgrade head` / `downgrade base` / 再適用 | 空 DB・既存 DB の双方で成功（冪等）。現在 0028 まで |
| `alembic check` | 差分なし |
| `ruff check` / `ruff format --check` / `mypy app`（strict, 193 files） | いずれもエラー 0 |
| `pytest` | **1,408 passed**（1 skipped、性能テスト 1 件は既定で除外）・カバレッジ下限は 86% |
| frontend `typecheck` / `lint` / `test` / `build` | いずれも成功。単体テスト 66 件。地図と Shape Editor は遅延読み込みの別チャンク（本体のチャンクが 500KB を超える警告は残っている） |
| 運行日カレンダー（実フィードで実測） | 62 日ぶんの合成（各日の運行日と路線）を1 回の応答で 32ms。日ごとに問い合わせない（60 往復を作らない） |
| 地図（6,000 停留所のデータで実測） | bbox 絞り込み 46ms / 20KB、上限 5,000 で `truncated` を報告、座標未設定 12 件をサイドバーに表示 |
| Shape の簡略化 | 実フィードで 9,602 点 → 5,267 点（広域表示の転送量 296KB → 177KB） |
| 編集（楽観ロック） | 古い `version` での更新は 409 VERSION_CONFLICT + 現在値を返す |
| `shape_points` の行編集 | 409 USE_SHAPE_EDITOR（Shape Editor へ誘導）。Shape Editor 経由の保存では geom・簡略化・全長が一致することを実データで確認 |
| 削除の安全性 | 参照されている停留所は 409 REFERENCED。`cascade=stop_times` でも拒否（要件16） |
| まとめて削除 | 選択した行を**1 行ずつ順に送り、失敗しても止めない**。参照されている行は 409 で残り、どの行がなぜ残ったかを GTFS ID で一覧に出す（要件16） |
| Dataset の削除 | 取り込み済み（stop_times / shape_points を含む）でも 204。配下を子から親の順に消す。監査ログは残り、原本 ZIP は既定で残す |
| 監査ログ | CREATE / UPDATE / DELETE と読み仮名編集をすべて記録（before / after 付き）。ユーザー・Project・Dataset の作成と設定変更・削除、管理者によるパスワード再設定と強制ログアウト、GIS 分析レイヤの取り込みと表示設定、MFA の有効化・無効化、信頼済み端末の解除、パスワードの変更・再設定、経路探索キーの変更も秘密の値を残さずに記録 |
| 「直したのに指摘が消えない」を作らない | `MISSING_RECOMMENDED_COLUMN` と `EMPTY_FILE` は**取り込み時の台帳ではなく DB を見る**。Export は値を持つ列・行があるファイルを書き出すので、画面で値を入れたら（行を足したら）指摘が消える。実データで確認: feed_info の 2 件と calendar_dates の空ファイル警告が消え、本当に空の transfers だけ残った |
| 読み仮名（実フィード 1,527 件の欠落） | 画面と同じ経路で設定 → 残り 1,526 件。Validation の件数と一致 |
| 同名の一括設定 | 同じ名称が複数あるとき、確定時に「まとめて設定しますか」と尋ねる。まとめると `translations.txt` の**名称に対する 1 行**（field_value 方式）で全件に効く。個別設定済みの件数を添えて伝える（record_id 方式が優先されるため、そこは変わらない） |
| Trip 複製 | 停車 36 件を複製・`_copy` を自動採番・運行日と形状は元と共有 |
| 時刻シフト | dry_run で前後を提示 → 適用。24:50/25:00/25:30 の便を +60 分 → 25:50/26:00/26:30 |
| 停車時刻の行編集（Trip Editor） | 到着・出発をその場で編集。25:30:00 も入力できる。**出発が到着より前の行は 422 で拒否**（画面とサーバの両方で検証） |
| NAT64（DNS64）環境の URL 取り込み | `64:ff9b::<公開 IPv4>` を通し、`64:ff9b::7f00:1`（127.0.0.1）等は拒否 |
| 負の時刻になるシフト | 適用前に 422（該当 stop_sequence を列挙） |
| 運行日の編集 | 曜日・期間・例外日の一括登録。`effective-dates` に即反映 |
| 停留所の位置更新 | 地図上のドラッグ → **下書き**（Undo/Redo 可）→ まとめて保存。1 件が競合しても他は保存され、失敗分は下書きに残る。`geom` が自動追従 |
| Shape の点列編集（既定 `new_shape`） | 22 便が共有する形状で 1 便だけ差し替え。他 21 便と元の 259 点は変わらない |
| Shape の上書き保存 | `mode=overwrite` を明示したときだけ。応答に `affected_trips` を返す |
| 経路探索 → Preview → 保存 | 停留所 36 点から経路生成（281 点 → 簡略化 31 点）→ 保存で `geom` / `geom_simplified` / 全長を再生成 |
| 経路探索の応答 | 保存用 ID を含まない（`shape_pk` なし）。**探索だけでは DB が変わらない**（要件22） |
| `shape_dist_traveled` の再計算 | 既定 `dry_run`。算出方法（`cumulative_geodesic`）・単位・影響行数・前後の値を返す（要件23） |
| 経路探索が未構成のとき | `configured: false` を返し、生成 UI だけ無効化。手動編集は 200 |
| 閲覧 API（実フィード 172 ルート / 36,853 停車時刻） | Route → Trip → stop_times をページングで辿れる |
| `stop-times?page=2` | **422 INVALID_PAGINATION**（全件取得の API を作らない / 要件36） |
| 参照列の絞り込み | `route_id=eq:R1`（GTFS ID）と `route_id_pk=eq:158`（内部 pk）の両形式 |
| 親テーブルへの参照（`stop_times.trip_id` / `shape_points.shape_id` / `calendar_dates.service_id`） | 展開形で返し、GTFS ID で絞り込める。実フィードで便 1 本 36 行を 60ms |
| 地図 API | bbox 絞り込み・`truncated` 報告・Trip / Route の 1 リクエスト取得 |
| 運行日の展開 | 曜日 × 期間 − 除外 + 追加をサーバ側で合成（最大 366 日） |
| ウィザード（プロジェクト作成 → Dataset 作成 → 取り込み → 結果） | 通しで成功。Dataset 名の重複は 409 DUPLICATE_DATASET_NAME |
| **ゼロから 1 路線を作る**（事業者 → 運行日 → 停留所 → 路線 → 便 → 停車時刻） | 空の Dataset から通しで作成成功。参照は `<列名>_pk` で指定し、`services.source` は自動設定。GTFS ID の文字列で FK を壊す入力は 422 |
| 画面からの取り込み（Dataset 作成 → multipart アップロード → Job 追跡 → 結果表示） | 通しで成功。版 `jp_4`（判定理由つき）・12 ファイル・ERROR 0 を画面と同じ経路で確認 |
| 取り込みの拒否 | 非 ZIP は 415 UNSUPPORTED_MEDIA_TYPE、私設 IP の URL は 422 URL_NOT_ALLOWED |
| **GTFS データリポジトリからの取り込み**（実 API / 上市町営バス） | カタログ 548 フィードを検索 → 選択 → 取り込み成功（13 ファイル / 5,617 行 / ERROR 0）。署名付き URL の 302 も通る |
| リポジトリの検索性能 | 富山県 26 件の絞り込みが 47ms（カタログはキャッシュ） |
| リポジトリが使えないとき | `available: false` と理由を返し、アップロードと URL 取り込みは 200 のまま |
| **実フィードの取り込み**（富山地鉄バス R8.4.1 / 106,540 行） | 成功。6.9 秒 / ERROR 0 / WARNING 1,533（読み仮名の推奨欠落が主） |
| **実フィードの取り込み**（まいどはやバス / 2,299 行） | 成功。0.5 秒 / ERROR 0 / WARNING 49 |
| 版の自動判定 | 上記 2 フィードとも `jp_4` と判定（判定理由つき） |
| **stop_times 100万行の取り込み** | **48.9 秒**（20,440 行/秒）。受入条件 60 秒以内を満たす |
| 攻撃 ZIP（Slip 4 種 / Bomb 3 種 / NUL / 非 ZIP） | すべて拒否 |
| SSRF（loopback / 私設 / link-local / CGNAT / metadata / IPv4-mapped / 複数 A / 非 http） | すべて拒否 |
| GTFS-JP 固有ルール（設計書 A-5-5・第4.0版の値の規則） | 20 コードすべてにテストあり。区分（ファイル §8.2・列 参考3(2) の 29 項目）は第4.0版と、第3版の区分は国交省の v3 差分資料の表と一致。版ごとに区分を持つ（第3版のデータを第4.0版の基準で検査しない）。条件付必須の例外（Flex のみの `stops.txt`・複雑な運賃のみの `fare_attributes.txt`）も扱う |
| 外部 GTFS Validator（MobilityData v9.0.1） | CI で `mini_feed_jp4` と `mini_feed_jp3` を GTFS-JP 4.0 形式に Export した ZIP を検証し、ERROR 0 を確認する |
| 本番構成のビルドと `caddy validate` | 成功 |
| セッション Cookie | `gtfs_session` は HttpOnly、`gtfs_csrf` は JS から読める（設計通り） |
| 権限フラグ | admin 11/11、editor 6/11、viewer 0/11 |
| 受入条件（admin ログイン → Project 作成 → viewer で 403） | 満たす |
| スキーマ | 33 テーブル / 主キー 28 列すべて `GENERATED ALWAYS AS IDENTITY` |
| `stops.geom` | 生成列（緯度経度から自動生成。直接 UPDATE は DB が拒否） |
| 参照整合性 | `trips.route_pk` / `stop_times.stop_pk` 等が `ON DELETE RESTRICT`（要件16） |
| 索引 | GIST 2（geom）/ GIN 1（stop_name の trgm）/ 部分索引 8 |
| 仕様レジストリ | 22 ファイル・180 列 / 3 プロファイル（JP 第4.0版・第3版・国際標準） |

---

## 必要環境

| 項目 | 要件 |
|---|---|
| Docker | Docker Engine 24 以上 / Docker Compose v2.24 以上 |
| メモリ | 4GB 以上（PostgreSQL + PostGIS を含むため） |
| ディスク | 10GB 以上（原本 ZIP と Export 成果物を保持する） |

ホストに Python / Node を入れる必要はない。すべてコンテナ内で動く。

コンテナを使わず直接動かす場合は Python 3.12 以上と Node 22 以上、PostgreSQL 16 + PostGIS 3.4 が必要。

---

## セットアップ

### 1. `.env` を作る

```bash
cp .env.example .env
```

**本番では最低限これらを変更する。**

| 変数 | 理由 |
|---|---|
| `POSTGRES_PASSWORD` | 既定値のまま公開してはいけない。空・`gtfs`・`change_me` で始まるパスワードは本番で拒否される |
| `DATABASE_URL` | 上のパスワードに合わせる。本番ではパスワードが空・`gtfs`・`change_me` で始まる URL を拒否する |
| `SESSION_SECRET` | `openssl rand -hex 32` で生成する。`dev_only` / `change_me` で始まる値と 32 文字未満は本番で起動を拒否する |
| `MFA_ENCRYPTION_KEY` | `openssl rand -hex 32` で生成する。TOTP シークレットの暗号化に使う。`dev_only` / `change_me` で始まる値、32 文字未満、`SESSION_SECRET` と同じ値は本番で起動を拒否する |
| `APP_ENV=production` | ログを JSON にし、設定の検査を厳しくする |

**本番の検査は `APP_ENV=production` のときだけ働く。** そのため、`APP_ENV` を設定し忘れると
サンプルの秘密値でも起動してしまう。検査のエラーには変数名だけを出し、値や接続 URL は出さない。
development と test ではサンプル値のまま起動できる（CI は `.env.example` の値をそのまま使う）。

**任意の機能は、設定したときだけ有効になる。** 未設定でもアプリは動く（その機能が使えないだけ）。

| 機能 | 変数 | 未設定のとき |
|---|---|---|
| メール送信（サインアップ・パスワード再設定・期限切れ警告） | `SES_SMTP_HOST` / `SES_SMTP_USERNAME` / `SES_SMTP_PASSWORD` / `SES_FROM_ADDRESS`（AWS SES の SMTP 認証情報）と `PUBLIC_BASE_URL`（メール内リンクの絶対 URL） | サインアップとパスワード再設定の要求は 503 `MAIL_NOT_CONFIGURED`。警告メールは送らない。管理者によるパスワード再設定は使える |
| reCAPTCHA v2（ログイン・サインアップ・パスワード再設定） | `VITE_RECAPTCHA_SITE_KEY`（公開）と `RECAPTCHA_SECRET_KEY`（非公開）の両方 | チェックボックスを出さない。Google 側の障害時は検証を省いて通す |
| 有効期限の警告メール | `FEED_EXPIRY_WARNING_DAYS`（既定 30 日前から）/ `FEED_EXPIRY_CHECK_HOUR`（既定 9 時に確認） | 既定値で動く（メール送信の設定が要る） |
| キュー滞留の検知 | `JOB_QUEUE_STALL_MINUTES`（既定 30 分） | 既定値で動く |
| バックアップ失敗の検知 | `BACKUP_MAX_AGE_HOURS`（本番は 26 を推奨） | `0` で無効（`/api/health` の `backup` が `not_configured`） |
| 経路探索 | `ROUTING_ENGINE=graphhopper`（API キーは各利用者が画面で登録） | 経路生成のボタンだけ無効。手動の形状編集は使える |
| 運営会社へのリンク | `VITE_SHOW_COMPANY_LINKS=false` | 既定は `true`（表示）。`false` でクレジット・会社サイトへのリンク・トップページの会社案内を隠す。著作権と第三者ライセンスの表示は残る |
| 不具合・要望の登録 | `VITE_FEEDBACK_FORM_URL`（EvoLiNQ サイトの専用フォーム URL）/ `VITE_FEEDBACK_ISSUE_URL`（GitHub Issue の作成ページ URL） | フォームは既定で専用フォーム（`https://www.evolinq.link/gtfs-feedback`）、GitHub Issue は既定でリポジトリの Issue 作成ページ（`https://github.com/evolinq-link/gtfs-web-editor/issues/new/choose`）を使う。`VITE_SHOW_COMPANY_LINKS=false` のときフォームだけ非表示 |

**`.env` に足しただけでは効かない変数がある。** backend 系のコンテナへ渡す変数は `docker-compose.yml` の `x-backend-env` に列挙したものだけである。新しい設定を足すときは両方に書く。

### 2. 起動

```bash
docker compose up --build
```

初回は PostGIS イメージの取得とビルドで数分かかる。全サービスが healthy になったら:

| URL | 内容 |
|---|---|
| http://localhost:5173 | フロントエンド（Vite 開発サーバ） |
| http://localhost:8000/api/health | ヘルスチェック |
| http://localhost:8000/api/docs | OpenAPI（Swagger UI） |
| http://localhost:8000/api/redoc | OpenAPI（ReDoc） |

状態の確認:

```bash
docker compose ps
curl -s http://localhost:8000/api/health
```

```json
{"status":"ok","version":"0.1.0","commit":"unknown","app_env":"development",
 "checks":{"database":"ok","redis":"ok","worker":"ok","job_queue":"ok",
           "backup":"not_configured","routing_engine":"not_configured"}}
```

| 項目 | 見ているもの | `error` のとき `status` |
|---|---|---|
| `database` / `redis` / `worker` | 接続と Celery Worker の応答 | `degraded` |
| `job_queue` | `queued` のまま `JOB_QUEUE_STALL_MINUTES` を超えた Job が無いか（Worker が止まっている兆候） | `degraded` |
| `backup` | 最後に成功したバックアップが `BACKUP_MAX_AGE_HOURS` 以内か | `degraded` |
| `routing_engine` | 経路探索エンジン（任意機能） | **`ok` のまま**（未構成・障害でデプロイを止めない） |

`commit` はビルド時に渡したコミット（`ops/deploy.sh` が `APP_COMMIT` を渡す）。開発では `unknown` になる。

`backup` と `routing_engine` が `not_configured` になるのは正常である。経路探索は任意機能で、未構成でも Shape の手動編集はすべて動く。

**PostgreSQL と Redis はホストへポートを公開していない**（設計書 I-5）。開発機に既存の PostgreSQL が動いていると 5432 が衝突して起動に失敗するため、そもそも公開しない設計にしている。psql は `docker compose exec` から使う。

GUI クライアント（DBeaver / pgAdmin 等）から繋ぎたい場合だけオーバーレイを重ねる。

```bash
docker compose -f docker-compose.yml -f docker-compose.ports.yml up -d
# → PostgreSQL 127.0.0.1:55432 / Redis 127.0.0.1:56379
#   POSTGRES_HOST_PORT / REDIS_HOST_PORT で変更できる
```

### 3. データベースマイグレーション

```bash
docker compose exec backend alembic upgrade head
```

現在のリビジョン確認と履歴:

```bash
docker compose exec backend alembic current
docker compose exec backend alembic history
```

M2 以降、モデルを追加したらマイグレーションを生成する:

```bash
docker compose exec backend alembic revision --autogenerate -m "add gtfs static tables"
```

**生成された内容は必ず目で確認する。** autogenerate は部分インデックスや CHECK 制約、生成列を取りこぼすことがある。

モデルと Migration がずれていないかの確認（CI でも実行する）:

```bash
docker compose exec backend alembic check
```

**新しいモデルは必ず [backend/app/models/\_\_init\_\_.py](backend/app/models/__init__.py) へ追加する。** autogenerate はそこで import されたモデルしか見ないため、忘れると Migration が生成されず `alembic check` も差分を検出しない（metadata に存在しないため）。

PostGIS の geometry 列を含む Migration は `geoalchemy2` の `render_item` を通して生成される（`migrations/env.py`）。これが無いと生成物が `geoalchemy2` を参照するのに import 文を出力せず、実行時に `NameError` になる。

`postgis_tiger_geocoder` 拡張が `edges` / `featnames` など数十のテーブルを同じ DB に作るため、`migrations/env.py` は**モデルで宣言していない既存テーブルを常に無視する**設定にしている。列挙による除外リストは拡張が増えると破綻し、更新漏れが「Migration に巨大な drop_table が混入する」形で現れるため採らなかった。副作用として、モデルからテーブルを削除したケースは検出できない。テーブル削除は手で Migration を書く。

### 4. 初期 Admin ユーザーの作成

```bash
# パスワードを自動生成して表示する（推奨。この場でしか表示されない）
docker compose exec backend python -m app.seed.create_admin \
  --username admin --email admin@example.jp --generate-password

# 対話入力
docker compose exec -it backend python -m app.seed.create_admin \
  --username admin --email admin@example.jp

# 自動化（CI 等）。シェル履歴に残らない
docker compose exec -e GTFS_ADMIN_PASSWORD=... backend \
  python -m app.seed.create_admin --username admin --email admin@example.jp
```

`--password` も受け付けるが、シェル履歴に残るため非推奨である。既存ユーザーを admin へ昇格させる場合は `--promote-existing` を付ける。

### 5. 開発用データの投入（任意）

```bash
docker compose exec backend python -m app.seed.sample
```

サンプル Project 2 件と、`editor1` / `viewer1`（いずれもパスワード `devpassword1234`）を作る。冪等なので何度実行してもよい。**開発専用**であり、`APP_ENV=production` では DB に触れずに標準エラーへ理由を出して終了コード 1 で止まる。回避用のオプションはない。`app.seed.e2e` も同じく本番では実行できない。

これで http://localhost:5173 からログインできる。

---

## 開発

ソースは bind mount されており、保存すると反映される。

| 対象 | 挙動 |
|---|---|
| `backend/app/**` | uvicorn の `--reload` で自動再起動 |
| `frontend/src/**` | Vite の HMR で即時反映 |
| Celery タスク（`worker`） | **自動再起動しない。** `docker compose restart worker` |
| `rt-scheduler` | 同様に `docker compose restart rt-scheduler` |

依存を追加したときは再ビルドが必要:

```bash
docker compose up --build backend worker rt-scheduler   # Python の依存
docker compose up --build frontend                      # npm の依存
```

### ログを見る

```bash
docker compose logs -f backend
docker compose logs -f worker rt-scheduler
```

開発中は `LOG_FORMAT=console`（既定）で人間が読める形式になる。本番は `json`。

### DB へ入る

```bash
docker compose exec postgres psql -U gtfs -d gtfs
```

---

## テスト

### Backend

```bash
docker compose exec backend pytest

# 性能テスト（既定では実行しない。stop_times 100万行を取り込んで 60 秒以内を確かめる）
docker compose exec backend pytest -m perf -s

# カバレッジ
docker compose exec backend pytest --cov=app --cov-report=term-missing

# Lint / 型チェック
docker compose exec backend ruff check .
docker compose exec backend ruff format --check .
docker compose exec backend mypy app
```

DB を使うテストは **`gtfs_test`（`DATABASE_URL` の DB 名 + `_test`）を自動で作り、Migration を適用**する。本番用の DB は触らない。1 テスト 1 トランザクションで必ずロールバックするため、テーブルの作り直しがなく速い。

PostgreSQL へ到達できない環境では、DB を使うテストが**自動で skip** される。環境変数で明示させる方式にすると、CI で付け忘れたときに「テストが通った」ように見えてしまうため、到達性で判断している。

**Permission Test**（要件43）は [backend/tests/permissions.yaml](backend/tests/permissions.yaml) を仕様として全エンドポイント × 全 Role を検証する。**新しいエンドポイントを追加して表に追記しないとテストが失敗する**ので、認可の付け忘れが構造的に検出される。

GTFS のテスト用フィード（第4.0版 / 第3版 / 第2版 / 国際標準 / 壊れたフィード / Shift_JIS）は生成物である。作り直すには次を実行する。

```bash
docker compose exec backend python tests/fixtures/build_fixtures.py
```

### Frontend

```bash
docker compose exec frontend npm run typecheck
docker compose exec frontend npm run lint
docker compose exec frontend npm run build
cd frontend && npm test          # 単体テスト（Vitest + Testing Library）
```

**単体テスト**は `src/**/*.test.{ts,tsx}` に置く（`vitest.config.ts`）。本体と同じ
`tsconfig.app.json` で型検査されるので、`vitest` の関数は明示的に import する。
純粋な関数（絞り込みの URL・権限の理由・指摘からのリンクなど）と、権限で押せなくなる
ボタンのような小さな部品を対象にしている。

**E2E**（`frontend/e2e/`、Playwright）は起動済みのスタックに対して走らせる。役割ごとの
見え方を確かめるテストは、`app.seed.e2e` が作る利用者とデータを使う。

```bash
# 役割別の利用者（e2e-admin / e2e-owner / e2e-editor / e2e-viewer）と取り込み済み Dataset。冪等
docker compose exec -e E2E_PASSWORD=<12 文字以上> backend python -m app.seed.e2e

# ホストにブラウザと日本語フォントを入れずに、Playwright の公式イメージで走らせる
docker run --rm --network host -e E2E_ROLE_PASSWORD=<同じパスワード> \
  -v "$PWD/frontend:/work" -w /work mcr.microsoft.com/playwright:v1.62.1-noble npx playwright test
```

`E2E_ROLE_PASSWORD` が無いと役割別のテストは skip する。煙テスト（`smoke.spec.ts`）は
`E2E_USERNAME` / `E2E_PASSWORD` の管理者で動く。テストは同じ Project に書き込むので、
**1 ワーカーで順に流す**（`playwright.config.ts`）。reCAPTCHA を設定した環境ではログインできないため、
手元で流すときは `VITE_RECAPTCHA_SITE_KEY` と `RECAPTCHA_SECRET_KEY` を空にして起動する。

### CI

GitHub Actions（`.github/workflows/ci.yml`）が `main` への push と PR で以下を実行する。
実行環境は `ubuntu-24.04` に固定している。

- backend: ruff（lint / format）、mypy、Alembic の上り下り・冪等性・`alembic check`、
  pytest（**カバレッジ 86% 未満で失敗**）、運用スクリプト（`ops/backup/test_backup.py`・`ops/test_deploy.py`）
- frontend: TypeScript、ESLint、単体テスト（Vitest）、build
- compose: `docker compose up --wait` が healthy になり、Seed 後に**ブラウザと同じ経路（Vite の `/api` プロキシ）で認証・CSRF・権限が期待どおり動くこと**、
  続けて `app.seed.e2e` の後に Playwright の E2E（ログイン → 一覧 → 詳細 → ログアウト、役割ごとの見え方、
  ユーザー管理、仕様の版、監査ログ、**空の Dataset から作って品質チェック ERROR 0 で出力するまで**）
- licenses: `THIRD_PARTY_NOTICES.md` を再生成して差分が無いことと、依存のライセンスが許可リストに合うことを確認する
- gitleaks: 全履歴を調べる（誤検知は対象と理由を絞って `.gitleaks.toml` で除外する）
- image_scan: 本番用イメージ（backend / frontend）を `--pull` でビルドし、Trivy で調べる。**修正版のある Critical があれば失敗**、修正版の無い High 以上は一覧に出すだけ。イメージに `LICENSE`・`NOTICE`・`THIRD_PARTY_NOTICES.md` と IPA フォントのライセンス文書が入っていることも確認する

依存パッケージの版は `backend/constraints.txt`（本番で動作実績のある版）で固定し、
Docker イメージと CI の両方がこれを使う。

---

## GTFS の取り込み

取り込みは **3 つの経路**がある。どれも同じ Service を通るので結果は同じになる。

### 1. 画面から（ウィザード）

ダッシュボードの「**+ 新規 GTFS**」（`/new`）から、4 ステップで最後まで進める。

1. **プロジェクト** … 既存から選ぶ / 新しく作る（1 件も無ければ作成のみ）
2. **Dataset** … ダイヤ改正 1 版ぶんの箱（同じプロジェクト内で名前は重複不可）
3. **取り込み元** … ZIP をドロップ / URL / GTFS データリポジトリの検索。上限も表示
4. **取り込みと結果** … 進行状況（%とステップ）→ **版の判定・行数・Validation の
   件数**を見てから Validation か Dataset へ進む

**器は②の時点で作る。** 取り込みは非同期なので「完了まで何も作らない」方式に
すると Job の完了を待つ画面から離れられなくなる。途中でやめても Dataset は残り、
後から取り込み直せる。

既に取り込んだ Dataset へ入れ直すときは、サイドバーの「取り込み」から
取り込み画面（S-12）を開く。こちらには「既存の GTFS データを置き換える」の
選択があり、選んだ場合は**画面で行った編集も消える**ため確認ダイアログが出る。

**取り込みは全部入るか、何も変わらないかのどちらかである。** 途中で失敗しても、
「中止」で止めても、置き換え前のデータと原本 ZIP がそのまま残る（途中まで入った
状態にはならない）。中止は協調的で、Worker が次の区切りで気づいて止まる。


### 2. API（ZIP のアップロード）

```bash
# Dataset の器を作る（admin）
curl -X POST http://127.0.0.1:8000/api/datasets \
  -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"project_id": 1, "name": "2026春ダイヤ"}'

# ZIP を投げる（editor 以上）。202 で job_id が返る
curl -X POST http://127.0.0.1:8000/api/datasets/1/import/upload \
  -b cookies.txt -H "X-CSRF-Token: $CSRF" \
  -F file=@gtfs.zip -F replace=true

# 進行状況をポーリングする（Retry-After ヘッダで間隔を指示する）
curl http://127.0.0.1:8000/api/jobs/1 -b cookies.txt
```

取り込みは Celery Worker が非同期で行う。**同期では返さない**（ZIP の危険性は展開時に判明し、数百万行の取り込みは HTTP のタイムアウトに収まらないため）。

### 3. API（URL の指定）

```bash
curl -X POST http://127.0.0.1:8000/api/datasets/1/import/url \
  -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"url": "https://example.jp/gtfs.zip"}'
```

URL の検証（SSRF 対策）は**受付時に同期で**行う。明らかに不正な URL に対して「Job が失敗するのを待つ」体験を避けるため。社内サーバを許可する場合は `.env` の `GTFS_ALLOWED_PRIVATE_HOSTS` にホスト名を列挙する（レンジ開放の設定は用意していない）。

### 祝日の取得について

運行日エディタの「祝日をまとめて設定」は、**実行時に外部から祝日表を取得する**。
既定の出どころは内閣府「国民の祝日について」の CSV（Shift_JIS / 1955 年〜翌年）で、
`.env` の `JP_HOLIDAY_CSV_URL` で差し替えられる。取得は URL 取り込みと同じ
SSRF 対策済みの経路を通り、**URL は設定でのみ与える**（利用者に指定させると
SSRF の入口になる）。取得結果は `JP_HOLIDAY_CACHE_HOURS`（既定 24 時間）だけ
覚えておく。

**取得できないときに「祝日 0 件」として扱わない。** 503 `HOLIDAY_SOURCE_UNAVAILABLE`
を返し、画面は理由と「1 日ずつ手で入れられる」ことを出す。0 件として通すと、
運休のはずの日が運行のまま出力される。閉じた環境では例外日を手で入れるか、
社内に置いた同形式の CSV を `JP_HOLIDAY_CSV_URL` に指定する。

### 4. API（GTFS データリポジトリ）

[GTFS データリポジトリ](https://gtfs-data.jp/)（gtfs-data.jp）の公開カタログから
事業者のフィードを選んで取り込む。**API キーは不要**。

```bash
# 使えるリポジトリと状態
curl http://127.0.0.1:8000/api/import/repositories -b cookies.txt

# 事業者名・都道府県で検索（viewer でも可）
curl 'http://127.0.0.1:8000/api/import/repositories/gtfs_data_jp/feeds?q=富山&pref_id=16'   -b cookies.txt

# 取り込む（**URL は送らない**。organization_id / feed_id で指定する）
curl -X POST http://127.0.0.1:8000/api/datasets/1/import/repository   -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json'   -d '{"organization_id": "kamiichitown", "feed_id": "kamiichi", "replace": true}'
```

設計上の判断を 3 つ記録しておく。

- **ダウンロード URL を画面へ返さない。** `file_url` は S3 の署名付き URL へ
  リダイレクトし、署名には期限がある。加えて、画面から任意の URL を取り込み
  経路へ差し込ませないため、サーバが取り込み直前に `organization_id` /
  `feed_id` から解決する（解決した URL も SSRF 検証を通す）
- **カタログは全件取得してこちら側で絞り込む。** 相手の API はクエリ
  パラメータを無視して常に全件（約 800KB / 550 フィード）を返すため。
  既定 1 時間キャッシュする（`FEED_REGISTRY_CACHE_TTL`）
- **有効期間が過ぎた版は既定で出さない。** 古いダイヤを誤って取り込む事故を
  防ぐ。`include_expired=true` で出すときは「期限切れ」と明示する

閉じたネットワークでは `FEED_REGISTRY_ENABLED=false` で無効化する。無効でも
ZIP のアップロードと URL 取り込みは影響を受けない。

### 5. 前回の Dataset をひな形にする（ダイヤ改正）

プロジェクト詳細の Dataset 一覧から「**複製**」。改正で変わるのは時刻と一部の便で、
事業者・停留所・路線はほとんど変わらないので、打ち直す量が桁で減る。

| 範囲 | 引き継ぐもの |
|---|---|
| 事業者情報だけ | `agency` / `feed_info` / `attributions` / `jp_agency_info` |
| ＋ 停留所・路線 | + 停留所・路線・形状（**既定**。便と時刻はこれから作る） |
| ＋ 便・時刻（全部） | + 便・停車時刻・運行日・運賃・読み仮名 |

範囲は**累積**で、任意の組み合わせは選べない（便は路線と運行日を要求するため、
飛び番を許すと参照切れの Dataset を作れてしまう）。

**原本 ZIP と Validation の結果は引き継がない。** 複製の原本は「取り込んだ
ファイル」ではないし、実行していない検査を「済み」に見せない（複製後に
Validation を実行する）。版とプロファイルの設定は引き継ぐ。出自は Dataset に
残り（`copied_from_dataset_id`）、元を消しても複製は残る。

実測: 富山市のフィード（2,342 行 / `stop_times` 1,548 行）の全複製が **0.6 秒**。
pk の張り替えを SQL の JOIN で行うため、行数が増えても取り回しは変わらない。
複製した Dataset を再検証して **ERROR 0 件（元と同じ）** を確認している。

**ファイルの有無は取り込み台帳だけで判断しない。** 複製と手で作った Dataset には
台帳（`dataset_files`）が無いので、台帳だけを見ると必須ファイルが全部欠けている
ことになる（実際に 8 件の ERROR が出た）。**Export が書くものが「ある」ファイル**
なので、行があるテーブルも「ある」と数える。

### 6. 取り込まずに手で作る（ゼロから）

取り込む GTFS が無い場合は、各テーブルの表の「**+ 新規**」から作る。
**参照先が先に無いと行を作れない**ので、順序は次のとおり。

| 順 | テーブル | 補足 |
|---|---|---|
| ① | `agency` | GTFS-JP 4 では `agency_lang` も必須 |
| ② | `services` | 運行日 ID だけを作る（`source` は自動）。曜日と期間は **Calendar Editor** で入れる |
| ③ | `stops` | 座標は表に数値入力、または地図から移動 |
| ④ | `routes` | 事業者を選択式で指定 |
| ⑤ | `trips` | ルートと運行日を選択式で指定 |
| ⑥ | `stop_times` | **Trip Editor** から停車列を作る（表からの行追加ではなく置換 API） |

旧版（第3版まで）で出力する場合は、これに `jp_agency_info` / `jp_offices` /
`jp_patterns` を足す。第4.0版で出力するなら作らなくてよい。

**事業者情報は Project に 1 度入れれば済む。** プロジェクト詳細の「事業者情報」に
会社概要（事業者名・URL・電話・メール・法人番号・正式名称・住所・代表者）を入れて
おくと、`agency` / `feed_info` / `attributions` / `jp_agency_info` の「+ 新規」に
初期値として入る（同じ会社名を 1 つのフィードで最大 4 回打つことになるため）。
**既にある Dataset の行は変わらない** — 種であって参照ではないので、会社概要を
直しても公開済みのフィードは書き換わらない。

**ID は「次の番号」を入れた状態で開く。** サーバが既存の ID を見て決める
（画面は 1 ページ分しか持っていないため、表示中の行から数えると飛び番と重複が
出る）。上書きは自由で、自動で入れたことは編集中の案内に出す。

| 既存の ID | 初期値 |
|---|---|
| `1` `2` `3` | `4` |
| `R0001` `R0002` | `R0003`（ゼロ埋めを保つ） |
| `10_01` `11_01`（標柱の枝番） | `12_01` と `stop_code=01` |
| 法人番号 `7230001002032` | **空欄**（+1 すると別法人の番号になる。`agency_id` は空の表でも提案しない — 事業者情報から配る） |
| `1平日・土日祝_10時00分_系統101002` | **空欄**（意味のある ID を機械が延長しない） |
| `WEEKDAY` | **空欄** |

停留所は**親（停留所）を選ぶと標柱の枝番**に切り替わる。`parent_station` に
「駅前」を選ぶと `stop_id` の初期値が `1_01`、`stop_code` が `01` になり、
続けて作ると `02`、`03` と進む。**枝番は停留所の中で一意な `01`〜`99`** で、
`stop_id` の末尾と `stop_code` の両方から数える（片方だけを見ると重複する）。
`99` を越えたら提案しない。親を選び直せば提案も変わるが、**自分で打ち直した欄は
上書きしない**。

`stop_id` を手で打った場合も、**打った ID から枝番を読んで `stop_code` に入れる**
（`1_07` → `07`）。保存してから値が増えて驚かないようにするためで、規則は下の
作成時の補完と同じである。

**`stop_code` は空欄なら作成時にサーバが埋める。** 画面の初期値は列を表示して
いる人にしか届かず、API や CLI から作った行が空欄のまま残ると、あとから 1 件ずつ
埋め直すことになる。`stop_id` が `1_07` なら `07`（**ID に書いた番号を優先**。
次の空き番が `03` でも案内される番号は `07` である）、ID から読めなければ親の中の
次の空き番。停留所グループ（`location_type=1`）と、親も枝番も無い行には入れない。

参照列は**選択式**（内部 pk を暗記させない）。必須列は入力欄に「必須」と出し、
サーバが返した不足列は該当の入力欄へ赤字で戻す。

日本のフィードで値が実質決まっている列は、spec に**候補と初期値**を持たせている。

| 列 | 候補 | 初期値 |
|---|---|---|
| `agency.agency_timezone` | Asia/Tokyo | **Asia/Tokyo** |
| `agency.agency_lang` / `feed_info.feed_lang` | ja / en | **ja** |
| `stops.stop_timezone` | Asia/Tokyo | なし（空欄は「事業者のゾーンに従う」の意味） |
| `feed_info.default_lang` | ja / en | なし（GTFS-JP 4 では「不要」の区分） |
| `translations.language` | ja-Hrkt / en / ja | なし（読みと英訳のどちらの行にもなる） |

**`enum_values`（列挙）とは別の仕組み**にしている。仕様上は IANA の全ゾーンや
任意の言語コードが正当なので、**値を制限してはいけない**。候補付きの入力欄
（`datalist`）にして、候補外も打てるようにしている。

**次に何を作ればよいかは Validation が示す。** 手で作った直後は
`MISSING_REQUIRED_FILE` が並ぶので、それを潰していけば提出できる形になる。

### 7. CLI（手元のファイルから）

Worker と Redis を使わず、その場で取り込む。初期投入や障害時の切り分けに使う。

```bash
docker compose exec backend python -m app.seed.import_gtfs \
  --project "事業者A" --dataset "2026春ダイヤ" --create-project /data/gtfs.zip

# 検証プロファイルを明示する（既定は取り込み元の版から自動判定）
docker compose exec backend python -m app.seed.import_gtfs \
  --project "事業者A" --dataset "旧ダイヤ" --profile gtfs_jp_3 /data/old.zip
```

指定したファイルは移動されない（一時領域へ複製してから渡す）。リポジトリ内の原本を指しても消えない。

### 取り込みの挙動

| 項目 | 挙動 |
|---|---|
| 仕様の版 | ファイル構成と列構成から推定し、`gtfs_jp_version` に記録する。**推定であって断定ではない**ため、Dataset の設定から上書きできる |
| 未知の列 | 破棄せず `extra_fields`（JSONB）へ退避し、元の列順を `dataset_files` に記録する（要件6・28） |
| 未知のファイル | Tier D として記録し、原本 ZIP から Export へ素通しする |
| 24 時間超の時刻 | `25:30:00` → 91800 秒として保持する。SQL の TIME 型は使わない（要件11） |
| Shift_JIS | CP932 として読み、WARNING を出す。判定が外れた場合はもう一方の候補でも復号を試みる |
| 壊れた行 | 行単位で指摘として記録し、読めるところまで読む。1 行でファイル全体を失わない（要件12） |
| 参照の解決失敗 | 行を捨てず `raw_*_id` に元の値を残して ERROR にする。**取り込めなかったデータを黙って消さない** |
| ERROR がある場合 | 閲覧・編集はできる。Export の前に修正する運用（要件12） |
| 原本 ZIP | 保管して SHA-256 を記録する（要件40）。Tier D の Export に必要 |
| 失敗・中止 | 1 トランザクションで確定するため、旧データ・旧原本が残る。進捗だけは別の接続で即時に見せる |
| 有効期間 | `feed_info` の期間（無ければ `calendar` / `calendar_dates` の最小〜最大）。取り込み後に画面で直しても追従する |

### 検証（Validation）

取り込みの直後に自動で走る。あとから再実行もできる（**原本 ZIP は読み直さず、DB と `dataset_files` から検証する**）。

```bash
# 再検証
curl -X POST http://127.0.0.1:8000/api/datasets/1/validation/runs -b cookies.txt -H "X-CSRF-Token: $CSRF"

# 適用されるルールの一覧（プロファイルごとに違う）
curl http://127.0.0.1:8000/api/datasets/1/validation/rules -b cookies.txt
```

プロファイルは `gtfs_jp_4` / `gtfs_jp_3` / `international` の 3 つ。**国際標準プロファイルでは JP 固有ルールを適用しない**（適用すると国際標準のフィードが JP 固有 ERROR で埋もれる）。

`gtfs_jp_4` では、GTFS-JP 第4.0版の条件付必須の例外として、固定乗降場を持たないデマンド型交通（Flex ファイルがあり `stops` が無い）では `stops.txt` を必須にせず、Dataset の設定にある「複雑な運賃のみ」を選んだ場合は `fare_attributes.txt` を必須にしません。逆に、Fares V2・Flex・未知ファイルの内容そのものは検証しない（`FLEX_NOT_VALIDATED` / `PASSTHROUGH_FILE_PRESENT`）ため、それらを含む出力は準拠判定が「未検証」になります。

---

## 取り込んだデータを見る

ブラウザ（http://127.0.0.1:5173）でダッシュボード → Dataset を選ぶ。

| 画面 | できること |
|---|---|
| 新規 GTFS（ウィザード） | プロジェクト → Dataset → 取り込み元 → 結果 を 1 本の流れで |
| プロジェクト詳細 | その事業者・案件の Dataset 一覧と「+ 新規 Dataset」（ウィザードへ）・**事業者情報**（会社概要。新規作成の初期値になる） |
| Dataset 概要 | 状態・有効期間・原本の保持状況・判定した版・品質チェックの件数・テーブル別の行数・ファイル構成。**運行日カレンダー**（1 か月ずつ前後へ送る。各日にその日走る路線を出す。**路線で絞れる**（その路線が走る日だけを運行として塗り、便数を出す）。運行日 ID を選べば日をクリックしてラジオで運行(1)/運休(2)を切り替え・例外の取り消しも可） |
| 出力 | 版を選んで ZIP を作りダウンロード。履歴（SHA-256 付き）から再取得も削除も |
| 取り込み | ZIP のドラッグ＆ドロップ / URL 指定 / **GTFS データリポジトリの検索**（事業者名・都道府県・期限切れの扱い・ライセンス表示）・上限の表示・全置換の確認・進行状況・完了サマリ（版の判定と Validation 件数） |
| テーブル | **24 テーブルすべてを扱う**（GTFS-JP 旧版の 4 ファイルを含む）。`stops` を編集できる画面では専用の表形式直接編集（セル入力・Enter で行確定・Excel 範囲貼り付け・新規行追加・差分のまとめて反映）に切り替わる。その他の表は共通画面。サイドバーは役割で 7 組に畳める（現在位置の組は必ず開く）。`shape_points` だけはメニューに出さず、**shapes の行から 1 形状に絞って**開く（書けない表であり、絞らない一覧は全形状の点が並ぶだけ）。並び替え・絞り込み・キーワード検索（**絞り込みと検索語は URL に残す**ので、別の画面から「戻る」で帰っても消えない）・列の表示切替（Dataset × テーブル単位で保存）・行の追加・編集・削除（**チェックボックスで複数選択してまとめて削除**）・表示中の CSV 書き出し |
| 地図 | 停留所と Shape を表示範囲（bbox）ぶんだけ取得。停留所は絞り込み中も登録済みをすべて標柱単位で表示し、マウスオーバーで名称と stop_id を出す。Route / Trip を選ぶと形状を対象だけに絞る。停留所の Popup に ID・名称・読み仮名・順序・時刻。**停留所の位置はドラッグで直せる**（要件19） |
| Shape Editor | 形状の点列を地図上で編集（下書き + Undo/Redo）。共有便数の表示・簡略化・経路探索からの生成・距離の再計算。**登録済みの停留所を地図かリストボックスから選んで新しい便を保存**（同じ停留所の連続追加は不可、停車順はドラッグで並び替え・選択解除可、時刻は保存後に便編集で入力） |
| 運賃 | **方式ごとの入力**（UI 設計 13章）。いまの設定がどの方式に見えるかを先に出し、**均一運賃**は金額・支払い・乗換・適用範囲（全便 / 選んだ路線）を 1 つの操作で設定する。確定前に「消える運賃・作り直す規則」を名指しで見せる（要件16）。**ゾーン制**は路線ごとに閉じる — 5 路線が停留所を共有し同名の上り下りのりばがある状況で「全路線で矛盾しないゾーンの塗り分け」を人に保たせるのは無理なので、**既定はゾーンを人に管理させない**（停留所ごとに自動生成し、`route_id` 付きの規則として書く。乗れる組＝停車順で先→後のペアだけを作る）。入力は**紙の運賃表をそのまま貼り付け**（Excel の範囲コピー→ TSV。見出しは同額の停留所グループ、単位10円、三角形、全角数字・カンマ・結合セルに対応。読めなかったものは黙って捨てず名指しで警告）。取り込んだ表は路線ごとに保存し、次に開いても同じ 14×14 の形で直せる。手入力の三角表（少数ゾーンの運用向け）には一括入力（全マス／行単位）を用意し、**路線を選んでいればその路線に絞って**編集できる（複数路線がそれぞれ独自のゾーンを作ると Dataset 全体では上限〔40〕を超えて表が出せなくなることがあるが、路線ごとに絞ればその路線ぶんだけで上限を判定できる。書き込みもその路線の規則だけに閉じる）。確認は内部値ではなく**運賃で見せる**（「黒部宇奈月温泉駅 → 寺坪 200円」）。路線の「乗れる組」のうち運賃が引けない組の数を出す。ゾーンの改名は運賃規則も直し、削除は使われていると 409 `ZONE_IN_USE` で断る。ゾーンが停留所コードのときは停留所名で表示する。**対キロ制**は距離帯（「この距離まで何円」）の表で入れる（1 停留所 = 1 ゾーンを機械が管理し、距離は Shape 上の乗車距離、無ければ停留所間の直線距離で近似する）。路線に絞ったときのゾーンの並びは**順路通り**（停車順で最初に現れた順。アルファベット順では紙の運賃表と対応が取れない） |
| 品質チェック（Validation） | code ごとに集約 → 選ぶと該当する指摘の一覧。**指摘から直す画面へ直接飛べる**（行が分かる指摘は `?f=pk:eq:` で 1 行に絞る。重複の指摘は GTFS ID で絞って 2 行を並べる。読み仮名は専用画面、`feed_info` は設定画面へ）。**再チェックボタン**は Job を追い、終わってから件数を読み直す。打ち切りが起きた code は件数とともに明示 |
| 運行日エディタ | 曜日設定と例外日。**祝日をまとめて設定**できる — 期間を指定して「平日ダイヤは運休(2)・休日ダイヤは追加運行(1)」を 1 回で入れる（年末年始 12/29〜1/3 は任意）。当てる前に入る日と名前を一覧で見せる |
| 処理（Job） | 取り込み・検証・出力の進行状況（最新 50 件）。実行中だけ 3 秒ごとに更新し、完了時に関係するキャッシュを捨てる。取り込みの中止は取り込み画面の「中止」から |
| GTFS 作成 | 空の Dataset から作る順（事業者 → 運行日 → 停留所 → 路線 → 便 → 停車時刻 …）を 1 画面に並べ、済んだ項目にチェックを付ける |
| 改正差分 | 同じプロジェクトの 2 つの Dataset を自然キーで突き合わせ、テーブル別の追加・削除・変更を出す |
| バス停時刻表 / マイ時刻表 | 停留所を選ぶと系統・方向・運行日パターンごとの時刻表（時 \| 分）。PDF / Excel に出せる。マイ時刻表は複数の停留所・系統を 1 部にまとめる |
| 読み仮名 | 停留所名・路線名などの読み（`translations.txt`）を一覧で入れる。まとめて設定するダイアログあり |

**画面を移ったら先頭から見せる。** React Router は遷移でスクロール位置を動かさないため、長い表を下まで見た状態でサイドバーから別の画面を選ぶと、見出しも操作欄も画面外にある状態で表示される。`#` 付きのリンクと戻る / 進む（`POP`）は**利用者が位置を指定している**ので動かさない。クエリだけの変化（ページ送り・絞り込み・並び替え）でも動かさない。

**表の挙動で意図的に分けている点**

- `stop_times` / `shape_points` は行数が多いため、ページ番号ではなく**カーソル**（‹ ›）で送る。1 便ずつ見る場合は `trips` から便を選ぶ導線に誘導する
- 絞り込み後の総件数が返らない場合（大規模テーブル）は、ページ番号ジャンプを出さず「‹ ›」だけにする。件数を偽らないため
- **`shapes` の一覧に「利用路線」と「使用便数」を出す。** `SHP0001` を見ても何の経路か分からないため、代表の路線名（複数なら「ほかN路線」）と便数を添える。`stops` にも「使用便数」を出す（`stops` の表形式直接編集画面では編集用の列だけを出し、集計列は出さない）。集計値なので絞り込みは提供しない。並び替えは `stops` の使用便数と `shapes` の利用路線だけ（相関サブクエリ）
- **列挙の選択肢は値を先に置く**（`3. バス`）。`<select>` は先頭からの一致で絞り込むので、ラベルが先だと `バス` と打つ必要があり **IME では `<select>` に入力できない**。値が先なら `3` の 1 打で選べる。読むための一覧表示は逆に名前を主にする（`バス (3)`）
- **色は選択ダイアログで入れる。** `route_color` / `route_text_color` は色見本をクリックして選ぶ（`E60012` を読んで色は想像できない）。**16 進数の欄も残している**（デザイン規定の色番号を貼り付けるため）。GTFS は `#` なし・大文字で保存する。空欄は「GTFS の既定色」（路線色=白 / 文字色=黒）という意味なので、勝手に埋めず「空に」で戻せる。一覧でも色見本を出す
- **既定で出す列に「親」を入れる。** `stops` は 必須列 → `parent_station` → 残り の順に先頭 8 列を出す。親を選べないと標柱の枝番も `stop_code` の自動採番も働かず、**親子の構造を作る入口が画面から消える**
- **ID の重複は入力欄に赤字で返す。** `DUPLICATE_GTFS_ID` はトーストだけだと消えたあとに「どの欄が悪いのか」が画面に残らない
- **参照列は名前を主に出す。** `1_01` では停留所が分からないので「富山駅前」を出し、ID は小さく添える（どちらも失わない）。ただし `trips.trip_headsign` のように**その行を言い表さない表示名**（同じ路線の全便が同じ値）を持つテーブルは GTFS ID を主にする。判断は登録簿の `display_is_name` が持つ
- **GTFS-JP 旧版の 4 ファイル（`jp_agency_info` / `jp_offices` / `jp_patterns` / `jp_route_info`）も編集できる。** 第4.0版では作成不要だが、旧版で出力する運用では手で作る必要があり、旧版を取り込んだ Dataset の誤りも直せなければならない。画面には**第4.0版の出力には含まれない**旨を出す（作ったのに Export に無いという食い違いを利用者に発見させない）。`jp_agency_info` / `jp_route_info` は親 1 件につき 1 行で、二重作成は「その行は既にあります」、対象の付け替えは拒否する（主キーが変わるため、作り直しに誘導する）
- **緯度・経度は地図から選べる。** 緯度の欄に「地図から選ぶ」が出る。クリックかドラッグで位置を決めると入力欄に戻り（小数 6 桁）、書き込みは「この内容で反映」か Enter で行う。周辺の停留所を灰色で参考表示し、現在値からの移動距離も出す（`36.695123` と `36.965123` の違いは数字を読んでも気付けない）。初期表示は **現在値 → 親に選んだ停留所 → 前回選んだ位置（縮尺も） → Dataset 全体 → 日本全体** の順で、続けて停留所を作る間に同じ拡大操作を繰り返させない
- **`shape_points` は表から編集できない。** 1 点だけ書き換えても `shapes.geom`・簡略化ジオメトリ・全長が追従せず、地図が古い線を描いたままになる。点列は Shape Editor（`PUT /shapes/{pk}/points`）が扱い、保存のたびに派生データを作り直す。表では閲覧と CSV 書き出しだけを提供する
- **CSV は GTFS ID を書く。** 画面は名前を主に出すが、CSV はデータなので他のツールと突き合わせられる値でなければならない
- **参照列の絞り込みは選択式**にする（`stop_times` を便で絞るのに `trip_id` を暗記させない）。参照先を名前で検索して選ぶ。全件を並べないのは便や停留所が数千件になるためで、先頭 20 件だけ出す
- 参照が壊れた行は空欄にせず **`⚠ R_NOTEXIST (未解決)`** と出す。値を失っていないことが分かるようにする
- 読み仮名が必要な列（GTFS-JP）は、未設定なら**セル内に「読み未設定」**を出す。必須（停留所名）と推奨で色を変える
- 必須マーク（`*`）はサーバの必須区分に従う。同じ列が `gtfs_jp_4` では必須、`international` では任意になるため

### 出力（ZIP でダウンロード）

サイドバーの「出力」から、編集した内容を ZIP にまとめる。

| 出力する版 | 引き継ぐもの |
|---|---|
| **GTFS-JP 第4.0版**（既定） | 旧版だけのファイル（`agency_jp` 等）と、第4.0版で本文から外れた `trips.jp_office_id` は出さない |
| GTFS-JP 第3版 | 旧版のファイルも出す |
| GTFS Schedule（国際標準） | 国際標準プロファイルで出力前検査を行い、GTFS-JP 固有の列とファイルを除く |
| 取り込んだ構成のまま | 原本と同じファイル構成（差分の確認向け。**Round Trip の判定モード**） |

**取り込んだものを失わない**（要件28）。

- 列順は原本に合わせる（`dataset_files.header_columns` から復元）
- 仕様に無い列を元の位置へ戻す（`extra_fields`）
- 解決できなかった参照は退避した原本の値を書く（空欄にしない）
- 24 時間超の時刻を保つ（`25:30:00`）。`7:05` は `07:05:00` として出す
- CRLF・UTF-8（BOM なし）・必要なときだけ引用
- **原本に無かった列は、値があるときだけ足す**（空欄だけの列を増やさない）

**ERROR があっても出力する。** 「壊れているが手元で直したい」を塞がないためで、
件数は履歴に残る。出力前に検査を実行し（省略可）、結果の `error_count` に出す。
このときの検査は出力先の版に合わせたプロファイル（`gtfs_jp_4` / `gtfs_jp_3` / `international`）で行い、`as_imported` だけは Dataset のプロファイルを使う。
**ERROR がある出力は準拠出力ではない。** 履歴・API は `compliance_status`（`compliant` / `errors` / `unverified` / `not_applicable`）と `compliant` を返し、`skip_validation` や Tier D ファイルの同梱で検証していない出力は `unverified` になる。
禁止したい組織は `EXPORT_BLOCK_ON_ERROR=true` にすると 409 で止まり、**admin だけが**
`ignore_errors` で越えられる。

**出力は Job で走る**（`202` → 進捗表示 → 完了でダウンロード）。10 万行が 3 秒で
終わるが、100 万行級では HTTP の待ち時間に収まらないため、待ち方を取り込みと
同じ作法に揃えている。未知ファイル（Flex 等）は原本 ZIP から写す。原本が無ければ
**始める前に** 409 で断る。

履歴には ファイル名・SHA-256・ファイル数・行数 を残す（提出物との突き合わせ用）。
成果物を削除しても履歴の行は残る。ダウンロードは `X-Checksum-SHA256` を付けて返す。

実測（検査を省いた場合）:

| Dataset | 行数 | 所要 | ZIP |
|---|---|---|---|
| 富山市 | 2,338 | 0.5 秒 | 20KB |
| 6000停留所 | 10,659 | 0.5 秒 | 59KB |
| R8.4.1ダイヤ改正 | **106,540** | **3.2 秒** | 718KB |

10 万行のフィードで**原本と 11 ファイル一致**を確認している（差は原本の完全重複行が
DB の一意制約で 1 行になる分のみ / 設計書 G-4）。

### 表示言語（日本語・英語）

ヘッダーの言語切替で変わる。選択は端末ごとに覚え、`<html lang>` も合わせる。

| 何 | どう訳すか |
|---|---|
| 画面の語（メニュー・ボタン・説明） | 辞書（`src/i18n/ja.ts` / `en.ts`）。**`ja` が原本で、キーを足して英語を忘れると型エラー**になる |
| テーブル名・列名・列挙値 | **サーバが訳す**（`/api/spec/tables?lang=en`）。画面に写すと spec と乖離する |
| 訳の無い列 | GTFS の識別子を出す（`stop_name`）。日本語を英語 UI に混ぜない |
| 列挙値 | 英語を用意（`3` → `Bus`）。値から意味が読めないため |

**まだ日本語のままの箇所がある。** 今回入れたのは土台・ナビゲーション・メニュー・
共通部品・仕様ラベルで、各画面の本文とサーバのエラー文・検査メッセージは順に
置き換える（混ざっていても画面は壊れない）。

### 地図

タイルは環境変数で差し替える（**OSM の公式タイルは本番利用できない** / 設計書 Q5）。

| 変数 | 既定 |
|---|---|
| `VITE_TILE_URL` | 開発は OpenStreetMap、**本番ビルドは国土地理院タイル** |
| `VITE_TILE_ATTRIBUTION` | 出典表記。**利用条件なので消さないこと** |
| `VITE_TILE_MAX_ZOOM` | 18 |

Vite は `VITE_*` を**ビルド時に埋め込む**ため、本番では compose の build args
（`docker-compose.prod.yml`）から渡す。実行時の environment では効かない。

**注意**: `.env` に `VITE_TILE_URL` が書かれていると本番ビルドもその値を使う。
`.env.example` の既定は開発向けの OSM なので、**本番では必ず書き換える**
（消して未設定にすれば Dockerfile の既定＝国土地理院タイルになる）。

大量の停留所を扱うための設計（設計書 C-4）:

- 表示範囲（bbox）が変わったら取り直す。**全件を持たない**
- `L.circleMarker` を **Canvas renderer** に載せる（DOM ノードを作らない）
- ズーム 13 以下かつ 200 点超では**クラスタリング**する
- Shape は取り込み時に**簡略化ジオメトリ**を作り、広域表示ではそちらを使う
  （実フィードで 9,602 点 → 5,267 点）
- 上限で打ち切ったら地図下に警告を出す。**隠さない**
- **座標が無い停留所はサイドバーに件数を出す。** 地図しか見ていないと
  「存在しない」と誤解されるため

**停留所の位置を地図で直す**（要件19）:

1. 停留所を**そのままドラッグ**する（メニューを開く必要はない）。
   3px 動かすまではクリック扱いなので、Popup を開くだけの操作では動かない
2. 動かした分は**下書きに溜まる**。元の位置を白い丸と点線で示し、
   `Ctrl+Z` / やり直し / すべて破棄ができる（Shape Editor と同じ方式）
3. 「保存」で**まとめて 1 回だけ確認**する。対象一覧と移動距離を見て確定する

遠くへ移すときは Popup の「離れた場所へ移す」から移動先をクリックでも指定できる。
表からは `stops` 行の **✥** で、その停留所を掴んだ状態の地図が開く。

保存は 1 件ずつ順に送る（停留所ごとに `version` があり、楽観ロックを効かせたまま
一括で書く API を作っていない）。**1 件が競合しても残りは保存し**、失敗した分だけ
下書きに残して理由を画面に出す。

ドラッグできるのは動かしている 1 点だけである。全点を実マーカー（DOM 要素）に
すると数千点で操作できなくなるため、選んだ 1 点だけを実マーカーに差し替えている
（Shape Editor の頂点編集と同じ手口）。中止は `Esc`。保存すると `geom` が
自動追従する（生成列）。

### Shape の編集（S-08 / 要件20・21・23）

形状の線は `/datasets/{ds}/shapes/{pk}` で直せる（表の 🗺、Trip Editor の
「形状を編集」、`trips.shape_id` のリンクから入れる）。

| 操作 | 内容 |
|---|---|
| 選択・移動 | 頂点をクリックして選び、白いハンドルをドラッグ（または地図をクリック） |
| 末尾に追加 / 途中に挿入 / 削除 | 挿入はクリック位置に最も近い**線分**の後ろへ入れる |
| 逆順 | 始点と終点を入れ替える（折り返し便の形状を作るとき）。距離は落とす |
| 簡略化 | 許容誤差（m）を指定して Douglas-Peucker で間引く。**何点になったかを出す** |
| 取り消し / やり直し | `Ctrl+Z` / `Ctrl+Shift+Z`。50 手ぶん |

**保存するまでサーバへ送らない。** 地図上の操作は下書きに積むだけで、
`PUT /api/datasets/{ds}/shapes/{pk}/points` を明示的に呼んだときにだけ保存される。

保存方法の既定が肝心である（API 設計 6-6）。

- **`mode=new_shape`（既定）** … 新しい形状を作り、**選んだ 1 便だけ**を差し替える。
  `shape_id` は省略すると `SHP0001_2` のように自動採番する
- `mode=overwrite` … この形状を使う**全便**の経路が変わる。明示的に選び、
  影響する便数への同意にチェックを入れたときだけ実行できる。応答は
  `affected_trips` を返す

1 便を直したつもりで 34 便の経路が変わる事故を防ぐための既定である。
画面上部には「この形状は N 便で共有されています」を常に出す。

`shape_dist_traveled` の再計算は**別操作**で、**既定は試算のみ**（要件23）。
算出方法（`cumulative_geodesic` = 測地距離の累積）・単位・影響行数・前後の値を
返してから、`dry_run: false` で確定する。単位は取り込み時に推定した
`shapes.dist_unit` に合わせる（元フィードが km なら km で書き戻す）。

### 経路探索（要件21・22 / 設計書 H-1・C-5）

停留所どうしを道路に沿って結ぶ機能。**既定では無効**で、
`GET /api/routing/capabilities` が `configured: false` を返す。
このとき画面は経路生成のボタンだけを無効表示し、**手動での形状編集は
まったく影響を受けない**。

| エンドポイント | 役割 |
|---|---|
| `GET /api/routing/capabilities` | 使えるか・costing の一覧・経由地の上限 |
| `POST /api/datasets/{ds}/routing/route` | 経由地を結ぶ（Preview） |
| `POST /api/datasets/{ds}/routing/match` | 与えた点列を道路へ吸着（マップマッチング） |
| `POST /api/datasets/{ds}/trips/{pk}/shape-candidate` | 便の停留所列から候補を生成 |

**どれも DB を変更しない。** 応答に保存用の ID を含めていないのは、
「Preview を見てから明示的に保存する」手順を API の形で守るためである。

**対応エンジンは GraphHopper（ホスト型 API）だけ**である。ダウンロードやタイル生成は要らない。

1. `.env` を `ROUTING_ENGINE=graphhopper` にして `docker compose restart backend worker`
2. **API キーは `.env` に書かない。** 利用者ごとに、ユーザーメニューの「経路探索エンジン設定」
   （`/account/routing`）から各自の GraphHopper API キー（https://www.graphhopper.com/ で取得）を
   登録する。1 つの鍵を全員で共有すると、無料枠とレート制限を奪い合うため
3. 自前ホストの GraphHopper 互換 API を使うときだけ `ROUTING_BASE_URL` を設定する

ホスト型 API には**停留所・形状の座標が外部（GraphHopper 社）へ送られる**（設計書 I-5）。

Valhalla の Adapter（`app/integrations/routing/valhalla.py`）と compose の `valhalla` サービス
（profile `routing`）は残しているが、**いまはアプリから選べない**（`RoutingEngine` 型が許さない）。
再び使うには `app/config.py` の型へ `"valhalla"` を戻す。

`ROUTING_ENGINE=fake` は座標を直線で補間するだけの試験用実装で、
画面の動作確認や DB 不要のテストに使う。道路形状に従わないため
`APP_ENV=production` では起動時に拒否される。

### 画面の作法（レビュー指摘の反映）

**保存のタイミングは 3 種類ある。** 画面ごとに理由があるので統一していないが、
どの画面でも同じ言い方で明示する（`components/SaveModeNotice.tsx`）。

| 型 | 画面 | 表示 | 理由 |
|---|---|---|---|
| 下書き | 地図（停留所の位置）・Shape Editor | 保存するまでサーバへ書き込みません | 1 点ごとに確認させると 20 点で 20 回になる |
| 行 | 表の行編集・停車時刻 | 行ごとに保存します | 到着 ≦ 出発など列どうしの整合があり、途中の状態を保存できない |
| セル | 読み仮名 | 入力ごとに保存します | 数百件を一括保存にすると離脱時に全部消える |

**権限が無い操作は消さずに無効化し、理由を出す**（`lib/permissionReason.ts`）。
消すと「この製品にその機能は無い」と受け取られ、権限を依頼するという発想に
たどり着かない。例外はナビゲーションの管理者専用項目（ユーザー管理）で、
権限の無い人に並べても行き先が増えるだけなので非表示にする。

**用語は概念語を日本語、識別子と画面名を原文にする。** 便（`trips`）・
形状（`shapes`）・取り込み（Import）・処理（Job）は日本語で書き、テーブル名・
列名・`Dataset`・画面名（Shape Editor など）は英語のまま残す。

**取得の失敗を 0 件と同じ見た目にしない**（`components/QueryError.tsx`）。
地図で「点が無い」ことと「取得できていない」ことが区別できないと、
「地図に無いから存在しない」という誤解につながる。再試行と Request ID を添える。

### 有効期限の警告メール

`rt-scheduler` が毎日 `FEED_EXPIRY_CHECK_HOUR` 時（既定 9 時）に、有効期間の終了日
（`feed_end_date`）まで `FEED_EXPIRY_WARNING_DAYS` 日（既定 30 日）を切った Dataset を探し、
そのプロジェクトの owner / editor へメールを送る（システム管理者であっても、そのプロジェクトのメンバーでなければ送らない）。

- **同じ終了日については 1 回だけ**送る（`datasets.expiry_warning_sent_for_date`）。期間を延ばせば、新しい終了日について改めて対象になる
- 送信に失敗した分は翌日もう一度試す
- メール送信（`SES_*`）が未設定なら何もしない

### 安全対策（要件10・設計書 I-3 / I-4）

- ZIP Slip / ZIP Bomb 対策（**展開せず**ストリームで読む、圧縮比・エントリ数・展開後サイズの上限、読み出しながらの累積監視）
- Content-Type を信用せず**先頭バイト**で ZIP を判定する
- SSRF 対策（DNS 解決後の全 IP 検証、リダイレクトごとの再検証、解決済み IP への接続と Host ピン留め）
- アップロードサイズは申告値を信用せず**受信しながら実測**で監視する（上限は `.env`）

---

## 本番デプロイ

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

開発既定との差分:

- ソースの bind mount とホットリロードを外す
- frontend は Vite 開発サーバではなく Caddy で静的配信し、`/api` を backend へプロキシする（同一オリジンになるため CORS 不要）
- PostgreSQL / Redis / backend のホストポート公開をやめ、Caddy だけを公開する

`SITE_ADDRESS` に独自ドメインを設定すると Caddy が自動で TLS 証明書を取得する。

```bash
SITE_ADDRESS=gtfs.example.jp HTTPS_PORT=443 \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

### 既存環境の更新（コード更新時の再デプロイ）

`ops/deploy.sh` を使う（VPS の作業ツリーで実行）。

```bash
bash ops/deploy.sh               # pull から行う
bash ops/deploy.sh --skip-pull   # 手で pull 済みのコードをデプロイする
```

1. 想定ブランチ（既定 `main`）・作業ツリーがクリーンであることを確認
2. デプロイ前のバックアップ（`ops/backup/pg_dump.sh`、`/root/.gtfs-backup-sas` があれば外部転送も）。失敗したら何も変えずに中止
3. `git pull --ff-only`（`--skip-pull` なら省略）。含まれる Migration を表示
4. `APP_COMMIT=<HEAD>` を渡して `docker compose build --pull`（土台のイメージも毎回最新に取り直し、OS ライブラリのセキュリティ修正を取り込む）→ `docker compose up -d --wait`。ビルドが失敗したら稼働中のコンテナには触れずに止まる
5. `/api/health` が `"status":"ok"` かつ `"commit":"<HEAD>"` であることを確認

失敗したら、直前に動いていたコミット（`/api/health` の `commit` から取得）とバックアップの世代を表示して止まる。**自動ロールバックはしない**（Migration を含む場合、コードだけ戻しても DB は戻らないため）。

`APP_COMMIT` を渡さずに手で `up -d --build` すると `/api/health` の `commit` は `unknown` になる。どのコミットが本番で動いているか分からなくなるので、手での起動は避ける。

- コード変更を反映するには `restart` ではなく **`up -d --build`** を使うこと。`restart` はイメージを再ビルドしないため、変更が反映されないまま古いコードで動き続ける。
- マイグレーションは本番構成で `RUN_MIGRATIONS=0` とし、one-shot の `migrate` サービス（`backend/app/ops/migrate.py`）が `alembic upgrade head` を実行する。backend / worker / rt-scheduler は `migrate` の正常終了を待って起動するため、手動で実行する必要はない。管理ロールの `MIGRATION_DATABASE_URL` は `migrate` コンテナにだけ渡し、アプリ本体は DML のみのロール（`DATABASE_URL`）を使う。適用状況は `docker compose logs migrate` の `migration up to date` 等で確認できる。
- 既存の PostgreSQL ボリュームには `gtfs_app` ロールがまだ無い。`DATABASE_URL` を `gtfs_app` に切り替える前に、`docker compose exec -T postgres bash /docker-entrypoint-initdb.d/10-app-role.sh` を 1 回実行する（冪等）。詳細は [ops/postgres/README.md](ops/postgres/README.md) を参照。
- `.env` の値だけを変更した場合（イメージの再ビルドは不要）は、対象サービスだけ `up -d <service>` でよい。

**`-f` の指定漏れ対策**: 毎回 `-f docker-compose.yml -f docker-compose.prod.yml` と書く代わりに、本番の `.env` に次の1行を加えておくと、`docker compose up -d` のような素のコマンドでも常に本番オーバーレイが適用される（`-f` を付け忘れたまま起動すると、開発既定の `watchmedo`/ホットリロード構成のまま動こうとして起動に失敗する）。

```
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
```

サーバー固有の設定ファイルがあれば、`:` で区切って後ろに足す。`ops/deploy.sh` もこの指定どおりのファイルを使う。

### VPS + nginx（入口）でのデプロイ

VPS で他のサイトも nginx で運用しているなど、**nginx を「入口」（TLS 終端 +
リバースプロキシ）にしたい場合**の構成。Caddy は引き続き静的配信・SPA
フォールバック・/api プロキシ・セキュリティヘッダを担当し、ループバック
のみに公開する（`docker-compose.prod.yml` の `frontend.ports` 参照）。
nginx はその手前で TLS 終端と 1 ホップの中継だけを行う。

```
ブラウザ --TLS--> nginx(ホスト, 80/443) --平文HTTP--> Caddy(127.0.0.1:APP_PORT) --> backend
```

1. **DNS** を VPS の IP に向ける（A / AAAA レコード）。
2. `.env` に `APP_PORT`（既定 8080）と `TRUSTED_PROXIES` を設定する
   （`.env.example` の「本番デプロイ」節にある手順で、Docker Compose の
   ブリッジネットワークの CIDR を確認してから入れる）。
3. `SITE_ADDRESS` は設定しない（既定の `:80` のまま）。Caddy 自身に自動 TLS
   を取りに行かせると、nginx と 443 を奪い合う。
4. アプリを起動する:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```
5. [ops/nginx/gtfs-server.conf.example](ops/nginx/gtfs-server.conf.example) を
   参考に nginx の server block を用意し、`certbot --nginx -d <ドメイン>` で
   証明書を取得する（他サイトと同じ手順でよい）。

### 監視と通知

外からの監視とサーバー内の監視を**両方**使う。サーバーごと止まると、サーバー内の監視も止まる。

**外形監視（UptimeRobot 等）**: `GET /api/health` を 5 分おきに見る。Worker・Redis・
バックアップなどの異常では **HTTP 200 のまま** `"status":"degraded"` を返すので、
ステータスコードではなく「`"status":"ok"` が含まれないとき」に通知するキーワード監視にする。

#### サーバー内の監視

[ops/monitor/check_host.py](ops/monitor/check_host.py) が、外形監視では分からないものを調べてメールで知らせる。

| 項目 | 知らせる条件 | 対処 |
|---|---|---|
| ディスク | 使用率 85% 以上 | `docker system df` と `/var/backups/gtfs` を見て、不要なものを消す |
| API ワーカー | 直近 60 分に異常終了があった | `docker stats` で上限に達していないかを見る（下の「メモリの上限」）。達していれば `BACKEND_MEMORY_LIMIT` を増やすか `BACKEND_WORKERS` を減らす |
| TLS 証明書 | 残り 14 日未満、または検証に失敗 | `certbot renew --dry-run` で更新できない理由を調べる |
| バックアップ転送用の SAS | 残り 30 日未満 | 再発行してファイルを差し替える（下の「バックアップ」） |

異常の発生時・24 時間続くごと・復旧時に送る。項目を確認できない状態が 3 回続いたときも知らせる。
送信できなかったときは、次の実行でもう一度送る。

1. `.env` に `MONITOR_ALERT_TO`（カンマ区切りで複数可）を設定する。送信には `SES_*` を使う。
2. 動作と送信を確かめる。
   ```bash
   python3 ops/monitor/check_host.py --dry-run     # 今の状態を表示する（送信しない）
   python3 ops/monitor/check_host.py --test-mail   # 確認用のメールを送る
   ```
3. root の crontab に登録する。
   ```cron
   */5 * * * * cd /opt/gtfs_web_editor && flock -n /run/gtfs-monitor.lock python3 ops/monitor/check_host.py >> /var/log/gtfs-monitor.log 2>&1
   ```

### メモリの上限

本番の各コンテナには上限がある（[docker-compose.prod.yml](docker-compose.prod.yml)）。1 つが膨らんでも、
同じサーバーの他のサービスは止まらない。値は `.env` で変えられる（`.env.example` の `*_MEMORY_LIMIT`）。

- **Worker が上限を超えたとき**: 処理中の Job は数分以内に `WORKER_LOST` で失敗になる。自動では再実行しない。
  大きなフィードで起きるなら `WORKER_MEMORY_LIMIT` を増やす。
- **backend はスワップを使わない**: 使われていないワーカーが追い出されると、応答が遅れて強制終了されるため。

### バックアップ

`ops/backup/pg_dump.sh` を使う。DB と `filestore` ボリュームを**同じ保守ロックの
内側で**取得し、両方が揃ったときだけ `manifest_*.sha256` を書く（手で `pg_dump`
と `tar` を別々に取ると、間に入った取り込みで DB とファイルが食い違う）。

原本 GTFS ZIP は `filestore` ボリュームにある。Tier D のファイル（Flex 拡張など）は原本 ZIP からしか Export できないため、DB だけでなくこのボリュームもバックアップ対象に含める。

```bash
bash ops/backup/pg_dump.sh /var/backups/gtfs
```

**外部への転送（推奨）**: Azure Blob のコンテナに対する SAS URL（権限は作成・
書き込み・一覧のみ。削除は付けない）を root だけが読めるファイルに置き、
`BACKUP_SAS_URL_FILE` で渡す。揃った世代だけを転送し、転送に失敗すると
ローカルの世代を残したまま非ゼロで終了する。

```bash
install -m 600 /dev/null /root/.gtfs-backup-sas   # 中身は SAS URL を1行
```

**SAS には有効期限がある。** 期限を過ぎると転送だけが失敗する（ローカルの世代は
残り、スクリプトは非ゼロで終わる）ので、期限前に再発行して上のファイルを差し替える。
SAS に削除権限を与えないため、転送先のコンテナには古い世代を自動で消す
ライフサイクル規則（例: 90 日経過で削除）を設定しておく。

**失敗に気づく**: 外部転送まで成功すると、file-store 直下の `.backup-last-success` に
完了時刻が書かれる。本番の `.env` で `BACKUP_MAX_AGE_HOURS=26` にすると、最後の成功から
26 時間を超えたとき `GET /api/health` が `"backup":"error"`（全体は degraded）になり、
`"status":"ok"` を見る外形監視（UptimeRobot 等）がそのまま通知する。

**定期実行（cron）**: VPS の root の crontab に登録する。

```cron
30 3 * * * cd /opt/gtfs_web_editor && BACKUP_SAS_URL_FILE=/root/.gtfs-backup-sas bash ops/backup/pg_dump.sh /var/backups/gtfs >> /var/log/gtfs-backup.log 2>&1
```

**復元の試験**: 本番の DB とボリュームには触れず、`*_restore` という別の DB・
ボリュームへ復元して整合を確かめる（`app/ops/verify_restore.py`）。少なくとも
四半期に1回、また Migration を含むリリースの前に行う。

```bash
bash ops/backup/drill.sh /var/backups/gtfs <STAMP>   # 復元・検証・稼働中との突き合わせ・後片付け
bash ops/backup/restore.sh /var/backups/gtfs <STAMP> # 復元と検証だけ（試験用の DB・ボリュームを残す）
```

---

## 構成

```
gtfs-server/
├── docker-compose.yml          # 開発既定。これだけで起動する
├── docker-compose.prod.yml     # 本番オーバーレイ（ログの上限・APP_COMMIT も）
├── docker-compose.ports.yml    # DB / Redis をホストへ出すときだけ重ねる
├── .env.example
├── LICENSE  NOTICE             # Apache License 2.0
├── THIRD_PARTY_NOTICES.md      # 第三者のライセンスと著作権表示（生成物）
├── .github/workflows/ci.yml    # CI（GitHub Actions）
├── ops/
│   ├── perf/                   # 性能検証のフィード生成と API 計測
│   ├── deploy.sh               # 本番の更新（バックアップ → build → health 確認）
│   ├── backup/                 # pg_dump.sh（バックアップ・外部転送）/ restore.sh（復元試験）
│   └── nginx/                  # 入口の nginx 設定例
├── backend/                    # FastAPI / Celery / rt-scheduler（同一イメージ）
│   ├── constraints.txt         # 依存の版の固定（本番で動作実績のある版）
│   ├── app/
│   │   ├── main.py  config.py  db.py  logging.py  errors.py
│   │   ├── api/
│   │   │   ├── deps.py         # 認証・権限の依存性（判定はここだけ）
│   │   │   ├── routers/        # HTTP 境界のみ
│   │   │   └── schemas/        # Request / Response
│   │   ├── services/           # ビジネスロジック（取り込み・出力・Job・期限切れ警告 …）
│   │   ├── repositories/       # クエリのみ
│   │   ├── security/           # Argon2 / セッション / CSRF / MFA / 権限定義
│   │   ├── models/             # SQLAlchemy（feed_period.py: 有効期間の自動追従）
│   │   ├── gtfs/
│   │   │   ├── spec/           # GTFS 仕様レジストリ（唯一の真実）
│   │   │   ├── loader/         # COPY による取り込み（plan.py に方針を書いた）
│   │   │   ├── validation/     # 構造 / 論理 / GTFS-JP 固有ルール
│   │   │   ├── csv_reader.py   # BOM / CP932 / quoted / 未知列
│   │   │   ├── gtfs_time.py    # 24 時間超の時刻（秒で保持）
│   │   │   └── version_detect.py  # 仕様版の推定
│   │   ├── integrations/       # archive（安全な ZIP）/ http_fetcher（SSRF 対策）/ storage
│   │   │   ├── routing/        # 経路探索の抽象化（GraphHopper / Fake / 未構成）
│   │   │   ├── feed_registry/  # GTFS データリポジトリ（gtfs-data.jp）
│   │   │   ├── email/          # メール送信（AWS SES）
│   │   │   ├── recaptcha/      # reCAPTCHA v2 の検証
│   │   │   └── reinfolib/      # 不動産情報ライブラリ（GIS レイヤの取得元）
│   │   ├── jobs/               # Celery
│   │   ├── scheduler/          # rt-scheduler（Job の回収・期限切れ警告。GTFS-RT は M9）
│   │   ├── ops/                # 起動時の Migration / 復元の検証 / ファイル掃除
│   │   └── seed/               # 初期 admin / 開発データ / CLI 取り込み
│   ├── migrations/             # Alembic
│   └── tests/
│       └── permissions.yaml    # 権限マトリクス（仕様かつテスト入力）
├── frontend/                   # React / TypeScript / Vite / Tailwind
│   ├── public/manual/          # オンラインマニュアル（Markdown と画像。ここが正本）
│   ├── e2e/                    # Playwright の E2E
│   ├── src/
│   │   ├── api/                # client.ts（CSRF 付与・エラー変換）
│   │   ├── i18n/               # 画面の語（ja.ts が原本 / en.ts）
│   │   ├── lib/
│   │   │   ├── errors.ts       # エラーコード → 表示の唯一の対応表
│   │   │   ├── queryKeys.ts    # クエリキー（Dataset を先頭に置く）
│   │   │   └── tableSettings.ts # 列選択の保存（Dataset × テーブル単位）
│   │   ├── components/         # AppShell / Toast / ConfirmDialog / Recaptcha
│   │   └── features/           # 画面ごと
│   │       ├── landing/  auth/  manual/  dashboard/  projects/  users/
│   │       ├── datasets/       # 概要（S-04）/ 複製・削除 / GTFS 作成 / 改正差分
│   │       ├── tables/         # 汎用テーブル画面（S-05）。24 表を 1 実装で
│   │       ├── imports/  exports/  validation/  jobs/
│   │       ├── map/  shapes/  trips/  services/   # 地図 / Shape Editor / Trip Editor / 運行日
│   │       └── fares/  readings/  timetable/      # 運賃 / 読み仮名 / 時刻表
│   └── Caddyfile               # 本番の静的配信 + /api プロキシ
└── docs/
    ├── design/                 # 設計書
    └── reviews/                # レビューと是正の記録
```

Backend は `Router → Service → Repository → Database` の順を守る（要件51-7）。Router に SQL やドメイン計算を書かない。

サービス構成（設計書 B-1）:

| サービス | 役割 |
|---|---|
| `postgres` | PostgreSQL 16 + PostGIS 3.4 |
| `redis` | Celery broker / キャッシュ |
| `backend` | FastAPI（HTTP API） |
| `worker` | Celery（Import / Export / Validation / Diff / RT 取得） |
| `rt-scheduler` | 定期処理。期限切れの Job の回収（Worker が落ちたときの再実行）と、有効期限の警告メール。GTFS-RT の取得は M9 で足す |
| `frontend` | 開発は Vite、本番は Caddy |
| `valhalla` | 経路探索（profile `routing`。**いまはアプリから選べない**ため起動しなくてよい） |

設計書との差異を 3 点記録しておく。

1. 設計書 B-3 は `docker-compose.override.yml`（開発用）を挙げているが、実装では **`docker-compose.yml` 自体を開発既定**にし、本番を `docker-compose.prod.yml` として重ねる。`docker compose up --build` だけで起動する受入条件を、暗黙の override に依存せず満たすため
2. Caddy を独立コンテナにせず **frontend イメージの prod stage に同梱**した。静的成果物を 2 コンテナで共有する必要がなくなり、配信とプロキシの設定が `frontend/Caddyfile` 1 ファイルに収まる
3. 設計書 G-1 は取り込みに**staging テーブル**を挟む案だったが、実装では **Python 側で ID を解決して本テーブルへ直接 COPY** する。理由は [backend/app/gtfs/loader/plan.py](backend/app/gtfs/loader/plan.py) に書いた（staging を挟むと同じデータを 2 回書くことになり、`stop_times` の数百万行ではその 1 往復が支配的になる）

---

## 設計ドキュメント

| # | 内容 |
|---|---|
| [00](docs/design/README.md) | 索引・確定済みの設計判断 |
| [01](docs/design/01-architecture-and-database.md) | アーキテクチャ / 技術選定 / GTFS-JP 準拠方針 / DB 設計 / Import・Export / Shape・経路探索 / セキュリティ / ロードマップ |
| [02](docs/design/02-api-design.md) | REST API（エンドポイント / 権限 / Request / Response / エラーコード） |
| [03](docs/design/03-ui-design.md) | 画面一覧 / 遷移 / 主要画面の詳細 / 状態管理方針 |

---

## トラブルシューティング

| 症状 | 対処 |
|---|---|
| `backend` が unhealthy のまま | `docker compose logs backend`。`DATABASE_URL` のホスト名が `postgres`（compose のサービス名）になっているか確認する |
| `worker` が unhealthy | `docker compose logs worker`。Redis に到達できているか確認する。`REDIS_URL` のホスト名は `redis` |
| `/api/health` の `worker` が `error` | Worker が起動していない。`docker compose up worker` |
| `/api/health` の `job_queue` が `error` | `queued` のまま `JOB_QUEUE_STALL_MINUTES` を超えた Job がある。Worker が動いているか（`docker compose logs worker`）、Redis に届いているかを見る。backend のログに対象の `job_id` が出る |
| `/api/health` の `backup` が `error` | 最後に成功したバックアップが `BACKUP_MAX_AGE_HOURS` より古い。`/var/log/gtfs-backup.log` を見る。外部転送の SAS の期限切れが多い（再発行してファイルを差し替える） |
| `/api/health` の `redis` が `error` | Redis が止まっている。`docker compose up -d redis`。Job の受付は 503 になる（受け付けたまま放置しない） |
| サインアップ・パスワード再設定が 503 `MAIL_NOT_CONFIGURED` | メール送信（`SES_*` の 4 つ）が未設定。設定して backend を作り直す（`up -d backend`） |
| ログイン画面の reCAPTCHA に「サポートされているドメインのリストに含まれていません」 | サイトキーにそのドメイン（開発なら `localhost`）が登録されていない。開発では `VITE_RECAPTCHA_SITE_KEY` と `RECAPTCHA_SECRET_KEY` を空にする |
| `.env` に書いた設定が効かない | `docker-compose.yml` の `x-backend-env` に無い変数はコンテナへ渡らない。足してから `up -d` |
| 期限切れ警告のメールが届かない | メール送信の設定、宛先（プロジェクトの owner / editor）、`rt-scheduler` のログ（`feed expiry`）を確認する。同じ終了日については 1 回しか送らない |
| `frontend` から API が 404 | `VITE_API_PROXY_TARGET` が `http://backend:8000` になっているか確認する（コンテナ内からは `localhost` では届かない） |
| 起動時に `SESSION_SECRET` のエラー | `APP_ENV=production` では既定値を拒否する。`openssl rand -hex 32` で生成する |
| `address already in use` で起動失敗 | ホストの 8000 / 5173 が使用中。`.env` の `BACKEND_PORT` / `FRONTEND_PORT` を変える。PostgreSQL / Redis は既定で公開していないので衝突しない |
| `docker compose up --wait` の失敗を見落とす | パイプで繋ぐと終了コードが隠れる。`docker compose up --wait \| tail` ではなく、まず `--wait` 単体で実行して終了コードを見る |
| ファイル変更が反映されない | Windows / WSL2 では bind mount の監視が届かないことがある。`docker compose restart backend` |
| コードを直したのに **Worker の挙動が変わらない** | Celery はリロードしない。`docker compose restart worker`。取り込みは Worker が実行するため、`backend` だけ再起動しても古いコードで動き続ける |
| 取り込みが `GTFS_PARSE_ERROR` で失敗する | Job の `error_message` にファイル名が入っている。文字コード（UTF-8 / CP932 以外）か、CSV として壊れている。`docker compose logs worker` に詳細が出る |
| 取り込み直後だけ一覧が遅い | 統計の取り直しに失敗している可能性がある（`vacuum after import failed` のログ）。`docker compose exec postgres psql -U gtfs -d gtfs -c "VACUUM (ANALYZE) stop_times"` |
| 大量取り込みが遅い | `.env` の `POSTGRES_SHARED_BUFFERS` / `POSTGRES_MAX_WAL_SIZE` を上げる。取り込みを繰り返した後は死んだ行が溜まるため `VACUUM (ANALYZE)` も効く |
| 取り込み画面の「リポジトリ」が選べない | `FEED_REGISTRY_ENABLED=false` になっているか、カタログに接続できていない。`GET /api/import/repositories` の `reason` に理由が入る |
| リポジトリの検索が遅い / タイムアウトする | 初回はカタログ全件（約 800KB）を取得する。以降は `FEED_REGISTRY_CACHE_TTL`（既定 1 時間）キャッシュする。外部へ出られない環境では `FEED_REGISTRY_ENABLED=false` にする |
| リポジトリからの取り込みだけ失敗する | 署名付き URL の期限切れが疑われる。取り込みは URL を取り込み直前に解決するので、時間をおいて再実行すれば直る。`docker compose logs worker` に `gtfs download failed` が出る |
| 画面の「経路探索」が使えない表示になる | 既定では未構成である。`ROUTING_ENGINE=graphhopper` にして `docker compose restart backend worker`、利用者が「経路探索エンジン設定」で API キーを登録する。`GET /api/routing/capabilities` の `reason` に理由が入る |
| 経路探索が 502 / 504 | エンジンに到達できていない（API キーの誤り・無料枠の超過を含む）。詳細はログにのみ出す（内部 URL を API に載せない） |
| Shape を保存したのに他の便まで変わった | `mode=overwrite` で保存している。1 便だけ直すときは既定の `new_shape`（新しい形状を作って対象便だけ差し替える）を使う |
| Shape Editor の「保存」が押せない | 変更が無い / 点が 2 未満 / 権限が無い / Dataset が読み取り専用 / 点が多すぎて全体を読み込めていない（この場合は一部保存で残りを失うため意図的に禁じている） |
| URL 取り込みが「内部ネットワークのアドレス」で拒否される | **修正済み**。IPv6 only / DNS64 環境では名前解決が NAT64（`64:ff9b::<IPv4>`）を返し、Python 3.12 がこれを `is_reserved` とするため弾かれていた。埋め込まれた IPv4 を展開して判定する |
| `stop_times` の便の列が「—」になる / 便で絞ると 500 | **修正済み**（`tables.parent_reference`）。従属テーブルが親を `parent_attr` で指しており参照として扱われていなかった |
| Dataset を削除すると 500 になる | **修正済み**（`repositories/gtfs_purge.py`）。兄弟テーブル間の `ON DELETE RESTRICT` が同じ文の中で先に検査されるため、`datasets` の CASCADE 任せでは消せなかった |
| 行の追加で「作成」が押せなくなる | **修正済み**。原因は 2 つ。(1) 既定の列表示は 8 列までなので、`calendar` のように必須列が 10 ある表では`start_date` / `end_date` が隠れ、入力欄が無い列に「必須です」が付いていた → **追加を始めるときに足りない必須列を表示へ加える**。(2) サーバの指摘でボタンを止めていたため、欄が無い列を指されると消す手段が無かった → **止めるのは入力の誤り（形式・桁）だけ**にし、欄に出せない指摘はトーストで出す |
| 参照列を編集すると `#10` と出る | **修正済み**。内部 pk である。選び直すまで表示名を持っていなかったため、行が指している先の表示名を渡すようにした（`calendar` の運行日 ID・`trips` の路線などすべて） |
| 運行日 ID の欄に `{"pk":10,…}` と出る | **修正済み**。spec がその列を参照だと言っていなかった。参照先の表は registry の `Reference`（実際の FK）から決める |
| 直したのに画面の結果が変わらない（検査・取り込み・出力） | **worker は Celery なので、uvicorn と違ってコードを読み直さない。** 開発用の compose では `watchmedo auto-restart` で自動再起動するようにした（`watchdog` を dev 依存に追加）。古い compose を使っている場合は`docker compose restart worker` |
| `alembic upgrade head` が失敗 | PostGIS が有効か確認する: `docker compose exec postgres psql -U gtfs -d gtfs -c "SELECT postgis_version()"` |

問題を報告するときは `X-Request-ID` レスポンスヘッダの値を添えてほしい。ログと突合できる。

---

## 保守とサポート

このソフトウェアは**無保証**で提供されます。Apache License 2.0 の定めるところにより、
明示・黙示を問わず、商品性、特定目的への適合性、権利侵害の非侵害性を含むいかなる保証も行いません。

保守とサポートの対象は、`main` ブランチの最新のコードだけです。個別の利用環境に対する導入支援、
過去の版のバックポート、データの復旧は保証しません。利用者自身の責任で、バックアップと検証を行ってください。
セキュリティの問題は [SECURITY.md](SECURITY.md)、開発への参加は [CONTRIBUTING.md](CONTRIBUTING.md) を参照してください。

## 商標とロゴ

株式会社EvoLiNQ の社名、ロゴ、製品名は、Apache License 2.0 の許諾に含まれません（同ライセンス第 6 条）。
これらを利用する場合は、別途の許諾が必要です。

## 外部サービス

地図タイル（地理院タイル）、OpenStreetMap、経路探索（GraphHopper）、不動産情報ライブラリ、
reCAPTCHA（Google）、GTFS データリポジトリ（gtfs-data.jp）などは、それぞれ提供者の規約と
利用条件に従って利用されます。利用者は、自分の用途で各サービスの条件を確認し、必要に応じて
API キーや設定を用意してください。本プロジェクトは各サービスの可用性や条件を保証しません。

---

## ライセンス

[Apache License 2.0](LICENSE)。著作権者は株式会社EvoLiNQ（[NOTICE](NOTICE)）。

画面のバンドルに含まれる npm パッケージ、backend 本番イメージの Python パッケージ、IPAex ゴシックの
ライセンスと著作権表示は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) にまとめています。
この一覧は `ops/licenses/generate_third_party_notices.py` で生成し、CI で最新の状態か検査しています。
アプリのフッターとマニュアル（`/manual?doc=licenses`）からも開けます。
