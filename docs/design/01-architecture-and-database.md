# GTFS 管理・閲覧・編集 Web システム — Phase 1 / Phase 2 設計

| | |
|---|---|
| ドキュメント | 全体アーキテクチャ設計 + データベース設計 |
| 対象フェーズ | Phase 1（Architecture）/ Phase 2（Database Design） |
| 状態 | レビュー待ち — 実装未着手 |
| 前提 | PostgreSQL 16 + PostGIS 3.4 / Python 3.12 / Node 20 |
| 準拠仕様 | **公共交通運行情報標準データ仕様（GTFS-JP）第 4.0 版**（令和8年3月19日・国土交通省総合政策局）+ GTFS 国際標準 |
| 作成日 | 2026-08-09（改訂 3: 版混在前提の確定 / Flex を原本保持のみへ降格） |

このドキュメントは実装コードを含まない。

**確定事項**

| 論点 | 決定 |
|---|---|
| Q1 GTFS-JP | **一級対応。** GTFS-JP 第 4.0 版を正とし、JP 拡張フィールドを正規化カラムとして持つ。旧版（初版〜第3版）データも Import できる（A-5） |
| Q3 編集対象 | **Import した Dataset を直接編集する。** 原本は手元／リポジトリにあるため、編集前の Dataset 自動複製は行わない |
| Q6 経路探索 | **OSRM 固定をやめ、`RoutingAdapter` による engine 非依存設計に変更。** 既定実装を Valhalla（bus costing 対応）とし、OSRM / GraphHopper も差し替え可能（H-1） |
| Q11 データの版 | **混在。** Parser は全版の和集合を受け入れ、**Validation と Export だけを Dataset 単位のプロファイルで切り替える**（A-5-6） |
| Q2 Flex | **Tier D（原本保持のみ）へ降格。** 専用テーブルを作らず、`stop_times` の Flex 列は `extra_fields` に退避して Round Trip のみ保証する（D-13） |

---

## A. 要件整理

### A-1. スコープの3層構造

要件を「GTFS Static の器」「編集ワークフロー」「Realtime 観測」の3層に分けて整理する。この分割はそのままモジュール境界・DB スキーマ境界になる。

| 層 | 責務 | ライフサイクル |
|---|---|---|
| **L1: Static Store** | GTFS Static を正規化して保持し、忠実に書き戻す | Dataset 単位。Import で生成、Export で外部化 |
| **L2: Editing Workflow** | 参照整合性を守りながら編集・複製・時刻シフト・Shape 生成 | ユーザー操作単位。Audit Log と Diff を残す |
| **L3: Realtime Observation** | 外部 RT Feed を定期取得・保存・Static へ関連付け | 時系列。保持期間経過で自動削除 |

L1 と L3 は**テーブルもモジュールも完全に分離**する（要件31）。L3 は L1 を参照するが、L1 は L3 を知らない。

### A-2. 機能要件の整理

**L1 / Static Store**

| # | 機能 | 要点 |
|---|---|---|
| F-01 | ZIP Upload Import | ストリーミング受信、サイズ上限、ZIP Slip / Bomb 対策 |
| F-02 | URL Import | SSRF 対策（DNS 解決後 IP 検証、リダイレクト再検証） |
| F-03 | Repository Import | Adapter インタフェースのみ用意。具体実装は将来 |
| F-04 | GTFS Parser | UTF-8 / BOM / CRLF / quoted / 空文字 / 24時間超時刻 |
| F-05 | 正規化 DB 格納 | GTFS-JP 4.0 の 17 ファイル（Tier A/B）+ JP 旧版拡張 4 ファイル。Fares V2 11 ファイルは条件付き（J-4）。Flex とフェリー拡張は原本保持。未知列は `extra_fields` JSONB |
| F-06 | Validation | ERROR / WARNING / INFO。**GTFS-JP の必須区分に基づくプロファイル**（A-5-5）。結果を DB 保存、Web 参照 |
| F-07 | Export | GTFS Static ZIP。列名・列順・ファイル集合を復元 |
| F-08 | Round Trip | Import → Export で意味的同等を自動テストで保証 |
| F-09 | 閲覧 | 全主要テーブルに Server-side Pagination / Sort / Filter / Search |
| F-10 | 地図表示 | Stops / Shapes / Route / Trip |

**L2 / Editing Workflow**

| # | 機能 | 要点 |
|---|---|---|
| F-11 | セル編集 | 8テーブル。楽観的ロックで 409 Conflict |
| F-12 | 参照整合性 | 削除時に被参照を検出。禁止 or 明示的 Cascade をユーザー選択 |
| F-13 | Trip 複製 | stop_times も複製。trip_id 自動生成（`_copy`, `_copy_2`, …） |
| F-14 | 時刻一括シフト | ±N 分。arrival / departure 両方。24:00 超も維持 |
| F-15 | Stop 位置編集 | 地図上で選択・緯度経度変更。将来 Marker Drag |
| F-16 | Shape 編集 | Point 追加 / 削除 / 移動 / sequence 自動再採番 |
| F-17 | 道路沿い Shape 生成 | `RoutingAdapter` 経由（engine 非依存）。**必ず Preview を経て保存** |
| F-18 | shape_dist_traveled | shapes 側は再計算可。stop_times 側は初期版で自動更新しない |
| F-19 | Calendar 編集 | calendar / calendar_dates。service 追加削除、例外日 |
| F-20 | Diff Export / Import | Dataset / Table / Record 粒度の INSERT / UPDATE / DELETE |
| F-21 | Audit Log | 編集不可。CREATE〜APPLY_DIFF の10種 |
| F-35 | **読み仮名・翻訳編集** | GTFS-JP は translations.txt 必須・stop_name の読み仮名（`ja-Hrkt`）必須。各テーブルの編集画面に読み仮名列を持たせる（A-5-4） |
| F-36 | **旧版 GTFS-JP の取り込み** | 初版〜第3版の JP 拡張ファイルを読み、第4.0版として Export できる（A-5-3） |

**L3 / Realtime Observation**

| # | 機能 | 要点 |
|---|---|---|
| F-22 | Feed 登録 | name / url / related_dataset / polling_interval / enabled |
| F-23 | 定期取得 | HTTP リクエスト経路から分離。Feed 毎に間隔可変 |
| F-24 | Protobuf Parse | TripUpdate / VehiclePosition / Alert |
| F-25 | 保存 + 保持期間 | 専用テーブル。保持日数は設定値（デフォルト7日、ハードコード禁止） |
| F-26 | Static 関連付け | trip_id / route_id / stop_id。不一致は Unmatched として正常扱い |
| F-27 | 地図可視化 | Vehicle / TripUpdate / Alert |

**横断**

| # | 機能 | 要点 |
|---|---|---|
| F-28 | 認証 | Username / Password + Session or JWT。安全な Password Hash |
| F-29 | 認可 | admin / editor / viewer |
| F-30 | Project / Dataset 管理 | 2階層。Dataset 単位で全 GTFS を分離 |
| F-31 | Background Job | queued / running / completed / failed + 進捗 |
| F-32 | 統一エラー形式 | `{"error": {"code", "message", "details"}}` |
| F-33 | 構造化ログ | Request ID / User ID。秘密情報のマスク |
| F-34 | Backup | PG dump 可能な構成 + 元 ZIP 保存 |

### A-3. 非機能要件

| 項目 | 目標 |
|---|---|
| 同時利用者 | 10〜50人（組織内） |
| stop_times 規模 | 1 Dataset あたり数百万行 |
| Dataset 数 | 数十〜数百 |
| Import 所要 | 100万行 stop_times で 60秒以内（COPY 前提） |
| 一覧 API 応答 | p95 < 300ms（ページサイズ 100、Index 前提） |
| 地図描画 | Stops 5,000点で操作可能（Canvas renderer + clustering） |
| 同時編集 | リアルタイム共同編集なし。楽観的ロックで衝突検知 |

### A-4. 初期版で「やらないこと」

明示的に MVP 外とする。設計は将来の追加を妨げないこと。

- Git 型の Branch / Merge（Diff の表現と適用のみ実装）
- リアルタイム共同編集（CRDT / OT）
- Realtime Feed 自体の手動編集（要件33）
- **Flex 拡張の正規化格納**（原本を保持して Round Trip のみ保証する。A-5-1 の Tier D）
- **Fares V2 拡張の GUI 編集**（格納と Round Trip は行う。Tier C）
- **GBFS**（第4.0版仕様書 第3部。自転車シェアは本システムの対象外）
- **フェリー・旅客船拡張**（`payload.txt` / `ships.txt` 等。Tier D として原本保持のみ）
- 外部 GTFS Validator（MobilityData canonical validator）との連携（Adapter 枠のみ用意）
- SaaS マルチテナント（Project は分離単位だがテナント境界ではない）

### A-5. GTFS-JP 準拠方針

**準拠する仕様**: 公共交通運行情報標準データ仕様（GTFS-JP）**第 4.0 版**（令和8年3月19日、国土交通省総合政策局）。GTFS Schedule 日本標準仕様書（第1部）を Static の正とし、GTFS Realtime 日本標準仕様書（第2部）を Realtime の正とする。

#### A-5-0. 版の扱い

| 版 | 時期 | 本システムの扱い |
|---|---|---|
| 初版 / 第2版 | 2017 / 2019-03 | **Import 可。** `agency_jp.txt` / `routes_jp.txt` / `office_jp.txt` を読む。Export は第4.0版形式へ正規化 |
| 第3版 | 2021-03 | **Import 可。** `pattern_jp.txt` を読む。Export は第4.0版形式 |
| **第4.0版** | 2026-03 | **Import / Export の既定** |

第4.0版で起きた変化のうち、**設計に直接影響するもの**:

1. **Fares V2 拡張（11ファイル）と Flex 拡張（4ファイル）が仕様の一部になった。** いずれも区分は任意だが、「GTFS-JP 対応」を名乗るなら格納と Round Trip の対象にせざるを得ない
2. **JP 独自ファイル `agency_jp.txt` / `office_jp.txt` / `pattern_jp.txt` は本体仕様から外れ「参考（第3版の仕様）」に移った。** 仕様書は「今後これらを作成する必要はない」としつつ、データに含めてよいとしている。`routes_jp.txt` は第3版で `pattern_jp.txt` に統合され消滅した
3. **ただし `jp_pattern_id` は `trips.txt` のフィールドとして本体仕様に残った**（バスロケーションシステムで使われているため）。`pattern_jp.txt` は廃止だが ID だけは生き続ける
4. **`translations.txt` が必須。** 駅・停留所名の読み仮名（`ja-Hrkt`）の設定が必須
5. **`fare_attributes.txt` が必須**（国際標準では任意）。無償サービスのみのデータセットでも設定する
6. **`shapes.txt` が条件付必須。** フリー乗降（`continuous_pickup` / `continuous_drop_off`）を設定したルート・便がある場合は必須
7. `networks.txt` / `route_networks.txt` は **条件付禁止**（`routes.txt` に `network_id` がある場合は作成してはならない）
8. `stops.txt` の `location_type` が **必須**、`zone_id` が **条件付必須**（国際標準では両方任意）

**`jp_parent_route_id` の意味が版によって異なる点に注意が必要である。** 第2版までと第3版以降で「路線をまとめた方面」を指すのか「経由違いをまとめた路線」を指すのかが変わっており、仕様書自身が補足で新旧の対応表を示している。同じ列名で意味が違うため、**Dataset に取り込み元の版を記録し（`datasets.gtfs_jp_version`）、版が第2版以前のデータで `jp_parent_route_id` が使われている場合は Validation で INFO を出して利用者に解釈の差を通知する。** 値を自動変換してはいけない（要件51-4）。

#### A-5-1. ファイル対応階層

全 32 ファイル + JP 旧版 4 ファイルを、**対応の深さ**で 4 段階に分ける。「Tier」は実装コストと DB 正規化の深さを表し、Round Trip はどの Tier でも保証する。

| Tier | 意味 | Round Trip | 閲覧 | GUI 編集 |
|---|---|---|---|---|
| **A** | 正規化テーブル + 型付きカラム | ✅ | ✅ | ✅ |
| **B** | 正規化テーブル | ✅ | ✅ | ✅ |
| **C** | 正規化テーブル（薄い型付け） | ✅ | ✅（表のみ） | ✅（表のみ / D-14） |
| **D** | 原本ファイルをそのまま保持 | ✅ | ✖ | ✖ |

GUI 編集の可否は**Tier ではなく登録簿（`TableInfo.row_editable`）で決める**。列が spec で型付けされていれば汎用の行編集がそのまま使えるためで、実際に旧版 JP 拡張（Tier C）も編集できる（D-14）。専用画面を持つ `shape_points` だけが `false` である。

**Tier A — GTFS-JP 中核（15ファイル）**

| ファイル | GTFS-JP 4.0 区分 | 備考 |
|---|---|---|
| `feed_info.txt` | 必須 | `feed_start_date` / `feed_end_date` / `feed_version` が JP では必須 |
| `agency.txt` | 必須 | `agency_id` / `agency_lang` が JP では必須 |
| `stops.txt` | 必須 | `location_type` 必須、`zone_id` 条件付必須 |
| `routes.txt` | 必須 | `agency_id` 必須。JP 拡張 `jp_parent_route_id` |
| `trips.txt` | 必須 | JP 拡張 `jp_trip_desc` / `jp_trip_desc_symbol` / `jp_pattern_id` / `jp_office_id` |
| `stop_times.txt` | 必須 | |
| `calendar.txt` | 条件付必須 | `calendar_dates.txt` のみで運行日を表す場合は不要 |
| `calendar_dates.txt` | 条件付必須 | 曜日運行に例外がある場合は必須 |
| `fare_attributes.txt` | **必須** | 国際標準は任意。無償でも設定 |
| `fare_rules.txt` | 条件付必須 | 均一運賃以外は必須 |
| `translations.txt` | **必須** | 読み仮名必須（A-5-4） |
| `shapes.txt` | 条件付必須 | フリー乗降ルートがある場合は必須 |
| `attributions.txt` | 推奨 | `is_producer` / `is_operator` / `is_authority` が JP では条件付必須 |
| `transfers.txt` | 推奨 | |
| `frequencies.txt` | 任意 | |

**Tier B — Pathways 拡張（2ファイル）**

| ファイル | 区分 | 備考 |
|---|---|---|
| `pathways.txt` | 任意 | JP では「自ら管理する経路のみ」作成する前提 |
| `levels.txt` | 条件付必須 | `pathways.txt` にエレベーターがある場合は必須 |

**Tier C — Fares V2 拡張（11ファイル）**

| ファイル | 区分 |
|---|---|
| `timeframes.txt` / `rider_categories.txt` / `fare_media.txt` / `fare_products.txt` / `fare_leg_rules.txt` / `fare_leg_join_rules.txt` / `fare_transfer_rules.txt` / `areas.txt` / `stop_areas.txt` | 任意 |
| `networks.txt` / `route_networks.txt` | **条件付禁止**（`routes.txt` に `network_id` がある場合は禁止） |

Fares V1（`fare_attributes` / `fare_rules`）と Fares V2 は仕様上**完全に独立**しており相互に関連付けられない。DB でも両者を結び付けるカラムを作らない。

日本のバス運賃は Fares V1 で表現されており（`fare_attributes.txt` が必須、Fares V2 は任意）、仕様書自身が「Google 乗換案内など主要な経路検索サービスは Fares V2 に対応していない」と記している。**実装は手元データに Fares V2 が現存するかを確認してから着手する**（J-4 のファイル出現調査）。現存しなければ Tier D と同じ原本保持で足りる。

**Tier D — 原本保持のみ**

| 対象 | 扱い |
|---|---|
| **Flex 拡張**（`location_groups.txt` / `location_group_stops.txt` / `booking_rules.txt` / `locations.geojson`） | `dataset_files` に記録し、**原本 ZIP から Export へ同梱**。専用テーブルを作らない（D-13） |
| フェリー・旅客船拡張（`payload.txt` / `ships.txt` / `payload_fare_attributes.txt` / `payload_fare_rules.txt`） | 同上 |
| 未知ファイル全般 | 同上 |

#### A-5-2. JP 拡張フィールド（正規化カラムとして持つ）

| ファイル | フィールド | 区分 | 本システムでの扱い |
|---|---|---|---|
| `routes.txt` | `jp_parent_route_id` | 任意（JP 拡張） | 正規化カラム `TEXT`。**内部 FK にしない**（親 route の実体テーブルがなく、版により意味が異なるため）。同一 Dataset 内の値一覧を UI で候補表示する |
| `trips.txt` | `jp_pattern_id` | 任意（**本体仕様**） | 正規化カラム `TEXT` + `jp_patterns` への nullable FK（旧版データで `pattern_jp.txt` があった場合のみ解決） |
| `trips.txt` | `jp_trip_desc` | 任意（JP 拡張） | 正規化カラム `TEXT`。運行・運休の注記（例「学校休業日には運休します。」） |
| `trips.txt` | `jp_trip_desc_symbol` | 任意（JP 拡張） | 正規化カラム `TEXT`。時刻表記号（例「▲」） |
| `trips.txt` | `jp_office_id` | 任意（参考・第3版） | 正規化カラム + `jp_offices` への nullable FK |
| `routes.txt` | `cemv_support` | 任意（国際・第4.0版で追加） | 非接触 EMV 対応可否。列挙型 |
| `trips.txt` | `cars_allowed` | 任意（国際・第4.0版で追加） | 自動車搭載可否。フェリー用途 |

#### A-5-3. 旧版 JP 拡張ファイルの取り込み

第4.0版では作成不要になったが、**手元のデータが旧版である可能性が高いため Import は必ず対応する。**

| 旧版ファイル | 版 | 格納先テーブル | Export 既定 |
|---|---|---|---|
| `agency_jp.txt` | 初版〜第3版 | `jp_agency_info`（`agency` と 1:0..1。`agency_official_name` / `agency_zip_number` / `agency_address` / `agency_president_pos` / `agency_president_name`） | 出力しない（設定で旧版互換出力可） |
| `office_jp.txt` | 初版〜第3版 | `jp_offices`（`office_id` / `office_name` / `office_url` / `office_phone`） | 同上 |
| `routes_jp.txt` | 初版〜第2版 | `jp_route_info`（`route_update_date` / `origin_stop` / `via_stop` / `destination_stop`、route と 1:0..1） | 同上 |
| `pattern_jp.txt` | 第3版 | `jp_patterns`（`jp_pattern_id` / `route_update_date` / `origin_stop` / `via_stop` / `destination_stop`） | 同上 |

**Export の方針**: 既定は第4.0版形式（旧版 JP ファイルを出力しない）。ただし `export.target_spec` 設定で `gtfs_jp_4`（既定）/ `gtfs_jp_3` / `as_imported` を選べる。`as_imported` は取り込み元の版の形で書き戻すモードで、Round Trip Test はこのモードで判定する（要件28 を満たすため）。

第4.0版では `office_jp.txt` の情報は `attributions.txt` で表現できるとされているが、**自動移行は行わない。** 営業所名を attribution の organization に流し込むのは意味の変換であり、元に戻せなくなる（要件51-4）。移行は利用者が明示的に指示したときだけ行う機能として将来検討する。

#### A-5-4. 読み仮名・翻訳（translations.txt）

GTFS-JP では `translations.txt` が必須、かつ**駅・停留所・港名の読み仮名（`language = ja-Hrkt`）が必須**である。50音検索に使われるため実務上も重要度が高い。

仕様は2つの指定方式を認めており、**両方に対応する**。

| 方式 | 指定 | 特徴 |
|---|---|---|
| `record_id` 方式 | 対象レコードの主キーを指定 | 同名の停留所に異なる読みを付けられる。`stop_times` のみ `record_sub_id`（= `stop_sequence`）を併用 |
| `field_value` 方式 | 元の文字列そのものを指定 | 完全一致した全レコードに適用。同名・同読みをまとめられる |

同一対象に両方が存在する場合は `record_id` 方式が優先される — この優先順位を解決するロジックを `translation_service` に持たせ、UI では「実際に適用される読み」を表示する。

DB 設計上の判断: `translations` は GTFS 側が汎用参照（`table_name` + `field_name` + `record_id`）であり、**内部 FK に解決しない**（D-12）。代わりに `(dataset_id, table_name, record_id)` に Index を張り、各エンティティの編集画面から読み仮名を引けるようにする。編集 UI では stops / routes / trips の一覧に「読み仮名」列を出し、裏で `translations` 行を UPSERT する（利用者に translations.txt の構造を意識させない）。

#### A-5-5. Validation プロファイル

GTFS-JP は国際標準より必須区分が厳しい。仕様書（参考3）の差分表を**そのまま Validation ルールとして実装する。**

区分 → Severity の対応:

| 区分 | 欠落・違反時の Severity |
|---|---|
| 必須 | ERROR |
| 条件付必須（条件成立時） | ERROR |
| 推奨 | WARNING |
| 条件付禁止（条件成立時に存在） | ERROR |
| 不要（存在する） | INFO |
| 任意 | チェックなし |

**ファイル区分の JP 差分**

| ファイル | GTFS-JP | 国際標準 |
|---|---|---|
| `feed_info.txt` | 必須 | 条件付必須 |
| `stops.txt` | 必須 | 条件付必須 |
| `fare_attributes.txt` | 必須 | 任意 |
| `fare_rules.txt` | 条件付必須 | 任意 |
| `translations.txt` | 必須 | 任意 |
| `shapes.txt` | 条件付必須 | 任意 |
| `transfers.txt` | 推奨 | 任意 |
| `attributions.txt` | 推奨 | 任意 |

**フィールド区分の JP 差分（全29項目）**

| ファイル | フィールド | GTFS-JP | 国際標準 |
|---|---|---|---|
| `feed_info.txt` | `default_lang` | 不要 | 任意 |
| `feed_info.txt` | `feed_start_date` | 必須 | 推奨 |
| `feed_info.txt` | `feed_end_date` | 必須 | 推奨 |
| `feed_info.txt` | `feed_version` | 必須 | 推奨 |
| `feed_info.txt` | `feed_contact_email` | 推奨 | 任意 |
| `feed_info.txt` | `feed_contact_url` | 推奨 | 任意 |
| `agency.txt` | `agency_id` | 必須 | 条件付必須 |
| `agency.txt` | `agency_lang` | 必須 | 任意 |
| `agency.txt` | `agency_phone` | 推奨 | 任意 |
| `agency.txt` | `agency_fare_url` | 推奨 | 任意 |
| `agency.txt` | `agency_email` | 推奨 | 任意 |
| `stops.txt` | `stop_name` | 必須 | 条件付必須 |
| `stops.txt` | `tts_stop_name` | 不要 | 任意 |
| `stops.txt` | `stop_lat` | 必須 | 条件付必須 |
| `stops.txt` | `stop_lon` | 必須 | 条件付必須 |
| `stops.txt` | `zone_id` | 条件付必須 | 任意 |
| `stops.txt` | `location_type` | 必須 | 任意 |
| `stops.txt` | `stop_timezone` | 不要 | 任意 |
| `stops.txt` | `platform_code` | 推奨 | 任意 |
| `routes.txt` | `agency_id` | 必須 | 条件付必須 |
| `routes.txt` | `route_color` | 推奨 | 任意 |
| `routes.txt` | `route_text_color` | 推奨 | 任意 |
| `trips.txt` | `trip_headsign` | 推奨 | 任意 |
| `trips.txt` | `direction_id` | 推奨 | 任意 |
| `stop_times.txt` | `stop_headsign` | 推奨 | 任意 |
| `stop_times.txt` | `timepoint` | 推奨 | 任意 |
| `attributions.txt` | `is_producer` | 条件付必須 | 任意 |
| `attributions.txt` | `is_operator` | 条件付必須 | 任意 |
| `attributions.txt` | `is_authority` | 条件付必須 | 任意 |

**JP 固有の追加ルール**（区分表に現れないもの）

| code | Severity | 内容 |
|---|---|---|
| `JP_MISSING_STOP_NAME_READING` | ERROR | `stops.stop_name` に `ja-Hrkt` の translations が存在しない |
| `JP_MISSING_RECOMMENDED_READING` | WARNING | 読み仮名推奨フィールド（agency_name / route_long_name / trip_headsign 等）の `ja-Hrkt` 欠落 |
| `JP_MISSING_ENGLISH_TRANSLATION` | WARNING | `en` の翻訳が存在しない |
| `JP_SHAPES_REQUIRED_FOR_CONTINUOUS` | ERROR | フリー乗降が設定されたルート・便があるのに `shapes.txt` がない |
| `JP_NETWORKS_PROHIBITED` | ERROR | `routes.network_id` があるのに `networks.txt` / `route_networks.txt` が存在する |
| `JP_LEVELS_REQUIRED_FOR_ELEVATOR` | ERROR | `pathways` にエレベーターがあるのに `levels.txt` がない |
| `JP_FARE_RULES_REQUIRED` | ERROR | 均一運賃でないのに `fare_rules.txt` がない |
| `JP_PARENT_ROUTE_ID_SEMANTICS` | INFO | 第2版以前のデータで `jp_parent_route_id` が使われている（意味が第3版以降と異なる） |
| `JP_DEPRECATED_EXTENSION_FILE` | INFO | `agency_jp.txt` / `routes_jp.txt` / `office_jp.txt` / `pattern_jp.txt` が含まれている（第4.0版では不要） |
| `JP_UNNECESSARY_FIELD` | INFO | `default_lang` / `tts_stop_name` / `stop_timezone` が設定されている（JP では不要） |
| `FLEX_NOT_VALIDATED` | WARNING | Flex 拡張ファイルを含む（Tier D のため参照整合性を検査していない。D-13） |

プロファイルは `validation.profile` 設定で `gtfs_jp_4`（既定）/ `gtfs_jp_3` / `international` を切り替える。国際標準のフィードを扱う場合に JP 固有 ERROR で埋もれないようにするためで、Dataset 単位でも上書きできる（`datasets.validation_profile`）。

#### A-5-6. 版が混在する前提での設計

**手元データは複数の版が混在する。** これは「どの版に対応するか」ではなく「版をどこで扱うか」の問題であり、レイヤの切り方で解く。

| 層 | 版への依存 | 理由 |
|---|---|---|
| **Parser** | **依存しない。** 全版で定義された全ファイル・全列の**和集合**を受け入れる | 第2版のフィードに第4.0版の列が混ざっていても読めるべき。「この版では未定義だから捨てる」は要件6 に反する |
| **DB スキーマ** | **依存しない。** 単一スキーマ。旧版専用テーブル（D-14）は第4.0版データでは空になるだけ | 版ごとにスキーマを分けると Dataset 横断の機能が全部壊れる |
| **Validation** | **依存する。** Dataset 単位のプロファイル | 版によって必須区分が違う。第2版データに第4.0版の必須を適用すると ERROR で埋まる |
| **Export** | **依存する。** Dataset 単位の `target_spec` | 版変換の出口はここだけ |

したがって**版に依存する分岐はプロジェクト全体で 2 箇所（Validation と Export）に閉じる。** Parser・Repository・Service・UI は版を知らない。

**Dataset 単位の設定が主、グローバル設定は既定値にすぎない。** 版が混在するなら `app_settings.validation.profile` は「新規 Import 時の初期値」としてしか機能しない。実際の制御は以下で行う。

| 列 | 決め方 |
|---|---|
| `datasets.gtfs_jp_version` | Import 時に自動判定（G-1）。Dataset Detail 画面で手動上書き可 |
| `datasets.validation_profile` | 既定は `gtfs_jp_version` から導出（`jp_1`/`jp_2`/`jp_3` → `gtfs_jp_3`、`jp_4` → `gtfs_jp_4`、`international` → `international`）。UI で変更可 |
| `datasets.export_target_spec` | 既定 NULL（= `app_settings` の `gtfs_jp_4`）。「第4.0版へ移行する」が既定動作になる |

**この組み合わせが「旧版データを第4.0版へ移行する」ワークフローそのものになる。** 第2版のフィードを Import すると、まず `gtfs_jp_3` プロファイルで Validation され既存データの問題だけが出る。プロファイルを `gtfs_jp_4` に切り替えると、第4.0版で新たに必須になった項目（`translations` の読み仮名、`fare_attributes`、`location_type` 等）が ERROR として並ぶ。それを UI で潰していけば、`gtfs_jp_4` で Export できる状態になる。**Validation エラー一覧が移行作業のチェックリストとして機能する**設計であり、これは版混在という制約から出てきた副産物ではなく、意図した使い方として Phase 4（UI 設計）で画面に落とす。

---

## B. Architecture

### B-1. コンテナ構成

```mermaid
graph TB
  subgraph client["Browser"]
    SPA["React SPA<br/>Vite / TS / Tailwind / Leaflet"]
  end

  subgraph edge["Reverse Proxy (Caddy)"]
    RP["TLS / static配信 / /api リバースプロキシ"]
  end

  subgraph app["Application"]
    API["backend<br/>FastAPI + Uvicorn<br/>同期API・ストリーミングExport"]
    WK["worker<br/>Celery<br/>Import / Export / Validation / Diff / Shape"]
    SCH["rt-scheduler<br/>APScheduler<br/>Feed毎の可変間隔でenqueue"]
  end

  subgraph data["Data"]
    PG[("postgres 16<br/>+ PostGIS 3.4")]
    RD[("redis<br/>Broker + Result + Cache")]
    FS[["file-store volume<br/>原本ZIP / Export成果物"]]
  end

  subgraph ext["External"]
    ROUTE["Routing Engine<br/>Valhalla / OSRM / GraphHopper<br/>（self-hosted 前提・差替可）"]
    GTFSSRC["GTFS ZIP URL"]
    RTSRC["GTFS-RT Feed (protobuf)"]
    TILE["Map Tile Server"]
  end

  SPA -->|HTTPS| RP
  RP --> API
  SPA -.->|タイル取得| TILE
  API --> PG
  API --> RD
  API --> FS
  API -->|enqueue| RD
  RD -->|consume| WK
  WK --> PG
  WK --> FS
  SCH -->|enqueue| RD
  WK -->|Routing| ROUTE
  WK -->|download| GTFSSRC
  WK -->|fetch pb| RTSRC
```

**なぜ API と Worker を分けるか。** Import（数百万行の COPY）、Export（ZIP 生成）、RT ポーリングはいずれも秒〜分オーダーで、HTTP リクエストのライフサイクルに載せるとタイムアウト・ワーカー枯渇・リトライ不能を招く。要件30・37 の要請でもある。

**なぜ rt-scheduler を独立させるか。** Celery Beat は静的なスケジュール定義に向くが、本システムは `realtime_feeds.polling_interval_sec` を Feed 毎に DB で可変管理する（要件29）。DB を参照して動的にジョブを積む小さな常駐プロセスの方が単純で、Feed の追加・無効化が即時に反映される。

### B-2. Backend レイヤ構成

要件51-7 の Router → Service → Repository → Database を厳格に守る。

```mermaid
graph LR
  R["api/routers/<br/>HTTP境界のみ<br/>認可・スキーマ変換"]
  S["services/<br/>ビジネスロジック<br/>トランザクション境界"]
  P["repositories/<br/>クエリのみ<br/>SQLAlchemy / COPY"]
  D[("DB")]
  G["gtfs/<br/>parser / writer<br/>validator / spec"]
  I["integrations/<br/>routing / http_fetcher<br/>archive / storage"]

  R --> S
  S --> P
  P --> D
  S --> G
  S --> I
```

**各レイヤの禁止事項**（レビュー時のチェックリストとして機能させる）

| レイヤ | やること | やってはいけないこと |
|---|---|---|
| `routers/` | リクエスト検証、認可判定、Service 呼び出し、レスポンス整形 | SQL、ドメイン計算、複数 Service を跨ぐ手続き |
| `services/` | ドメインロジック、トランザクション開始/終了、Audit Log 記録 | `Request` / `Response` への依存、生 SQL 文字列の組み立て |
| `repositories/` | SELECT / INSERT / UPDATE / COPY、ページング、集約クエリ | 業務判断、他 Repository の呼び出し、commit |
| `gtfs/` | CSV ⇄ ドメインモデル変換、Validation ルール | DB セッションへの依存 |
| `integrations/` | 外部 HTTP、プロトコル差異の吸収 | ドメイン知識 |

`gtfs/` が DB を知らないことが重要で、これにより Parser / Validator の単体テストが DB 不要になる（要件43・51-13）。

### B-3. Directory 構成

```
gtfs-server/
├── docker-compose.yml               # 開発既定。これだけで起動する
├── docker-compose.prod.yml          # 本番オーバーレイ（-f で重ねる）
├── .env.example
├── README.md
├── docs/
│   └── design/
│       └── 01-architecture-and-database.md   ← 本書
├── backend/
│   ├── pyproject.toml
│   ├── Dockerfile
│   ├── alembic.ini
│   ├── migrations/versions/
│   ├── app/
│   │   ├── main.py                  # FastAPI app factory
│   │   ├── config.py                # Pydantic Settings（.env）
│   │   ├── db.py                    # Engine / Session
│   │   ├── deps.py                  # 認証・権限・Dataset解決の依存性
│   │   ├── errors.py                # 例外階層 + 統一ハンドラ
│   │   ├── logging.py               # 構造化ログ / RequestID / マスキング
│   │   ├── api/
│   │   │   ├── routers/
│   │   │   │   ├── auth.py  users.py  projects.py  datasets.py
│   │   │   │   ├── gtfs_agency.py  gtfs_routes.py  gtfs_stops.py
│   │   │   │   ├── gtfs_trips.py  gtfs_stop_times.py  gtfs_shapes.py
│   │   │   │   ├── gtfs_calendar.py  gtfs_misc.py
│   │   │   │   ├── validation.py  export.py  diff.py  jobs.py
│   │   │   │   ├── audit.py  realtime.py  routing.py  geo.py
│   │   │   │   ├── gtfs_translations.py  gtfs_fares.py  gtfs_jp.py
│   │   │   └── schemas/              # Pydantic Request/Response
│   │   ├── models/                   # SQLAlchemy 2.x DeclarativeBase
│   │   │   ├── base.py  user.py  project.py  dataset.py
│   │   │   ├── gtfs/                 # GTFS 各テーブル
│   │   │   ├── audit.py  validation.py  job.py  diff.py
│   │   │   └── realtime.py
│   │   ├── repositories/
│   │   ├── services/
│   │   │   ├── auth_service.py  project_service.py  dataset_service.py
│   │   │   ├── import_service.py  export_service.py
│   │   │   ├── validation_service.py
│   │   │   ├── trip_service.py       # Copy / TimeShift
│   │   │   ├── shape_service.py      # Point編集 / dist再計算 / 簡略化
│   │   │   ├── routing_service.py    # RoutingAdapter 呼び出し → Shape 候補
│   │   │   ├── translation_service.py # 読み仮名/翻訳の解決とUPSERT
│   │   │   ├── integrity_service.py  # 被参照検出 / Cascade
│   │   │   ├── diff_service.py  audit_service.py
│   │   │   ├── id_generator.py       # trip_id 等の採番ルール（差替可能）
│   │   │   └── realtime_service.py
│   │   ├── gtfs/
│   │   │   ├── spec/
│   │   │   │   ├── registry.py       # ファイル/列定義（単一の真実）
│   │   │   │   ├── gtfs_jp_4.py      # GTFS-JP 4.0 の必須区分
│   │   │   │   ├── gtfs_jp_3.py      # 旧版（JP拡張ファイル込み）
│   │   │   │   └── international.py  # GTFS 国際標準
│   │   │   ├── csv_reader.py         # BOM / 改行 / quote / NULL相当
│   │   │   ├── gtfs_time.py          # "25:30:00" ⇄ seconds
│   │   │   ├── parser.py             # ストリーミング行イテレータ
│   │   │   ├── writer.py             # 行 → CSV（列順復元）
│   │   │   ├── validators/           # ルール1本1ファイル（jp_*.py 含む）
│   │   │   └── realtime/             # protobuf parse + 正規化
│   │   ├── integrations/
│   │   │   ├── http_fetcher.py       # SSRF安全なダウンローダ
│   │   │   ├── archive.py            # 安全な ZIP 展開 / 生成
│   │   │   ├── routing/              # RoutingAdapter (protocol) + impl
│   │   │   │   ├── base.py           # DTO + capability 定義
│   │   │   │   ├── valhalla.py  osrm.py  graphhopper.py  fake.py
│   │   │   ├── storage/              # file-store 抽象（local / S3互換）
│   │   │   └── feed_registry/        # 公共GTFS Repository Adapter
│   │   ├── jobs/                     # Celery app + task定義（薄い）
│   │   ├── scheduler/                # RT 取得スケジューラ（常駐プロセス）
│   │   └── seed/
│   └── tests/
│       ├── unit/  api/  integration/
│       └── fixtures/gtfs/mini_feed/  # 手書きの最小フィード
├── frontend/
│   ├── package.json  vite.config.ts  Dockerfile
│   ├── Caddyfile                     # 本番の静的配信 + /api プロキシ
│   └── src/
│       ├── main.tsx  App.tsx  router.tsx
│       ├── api/                      # 生成型 + fetch ラッパ
│       ├── features/
│       │   ├── auth/  projects/  datasets/
│       │   ├── tables/               # 汎用 GTFS テーブル基盤
│       │   ├── map/                  # Leaflet レイヤ群
│       │   ├── trip-editor/  shape-editor/  calendar-editor/
│       │   ├── validation/  realtime/  audit/  jobs/
│       ├── components/               # 汎用 UI（Button, Dialog, DataTable…）
│       ├── hooks/  lib/  types/
└── ops/
    └── backup/pg_dump.sh
```

**実装での差異（M0 時点）**

| 設計 | 実装 | 理由 |
|---|---|---|
| `docker-compose.override.yml`（開発用） | `docker-compose.yml` 自体を開発既定にし、本番を `docker-compose.prod.yml` として `-f` で重ねる | `docker compose up --build` だけで起動する受入条件を、暗黙の override 読み込みに依存せず満たす |
| `ops/caddy/Caddyfile` + 独立 caddy コンテナ | `frontend/Caddyfile` + frontend イメージの prod stage に同梱 | 静的成果物を 2 コンテナで共有する必要がなくなる。build context 外は `COPY` できないため配置も frontend 側が自然 |

`gtfs/spec/` を**唯一の仕様定義**とし、Parser / Writer / Validator / Export 列順 / API スキーマがすべてここを参照する。GTFS 仕様変更時の修正箇所を1箇所に閉じる（要件6の「将来の任意ファイル・任意カラム対応」への備え）。

プロファイル（`gtfs_jp_4` / `gtfs_jp_3` / `international`）は**同じ列定義に対して必須区分だけを差し替える**構造にする。GTFS-JP は国際標準の列を再定義しているのではなく区分を厳しくしているだけなので、列定義を版ごとに複製すると必ず乖離する。

### B-4. Data Flow 概観

```mermaid
graph TB
  U["User"]

  subgraph "Import"
    ZIP["ZIP / URL"] --> SAFE["安全化<br/>サイズ・パス・SSRF検証"]
    SAFE --> PARSE["ストリーミングParse"]
    PARSE --> STG["staging へ COPY<br/>(GTFS text ID のまま)"]
    STG --> RESOLVE["参照解決<br/>text ID → internal PK"]
    RESOLVE --> VAL1["Validation"]
    VAL1 --> READY["dataset.status 決定"]
  end

  subgraph "Edit"
    READY --> VIEW["閲覧 / 地図"]
    VIEW --> EDIT["編集 / TripCopy<br/>TimeShift / Shape / 経路生成"]
    EDIT --> AUDIT["audit_logs"]
    EDIT --> DIFFREC["diff_entries"]
  end

  subgraph "Export"
    EDIT --> VAL2["Export前 Validation"]
    VAL2 --> CSV["CSV生成<br/>列順・ファイル集合を復元"]
    CSV --> OUT["GTFS ZIP"]
    OUT -.->|Round Trip Test| ZIP
  end

  U --> ZIP
  OUT --> U

  subgraph "Realtime（独立）"
    RTF["realtime_feeds"] --> POLL["定期取得"]
    POLL --> PB["protobuf parse"]
    PB --> MATCH["Static照合<br/>matched / unmatched"]
    MATCH --> RTDB[("realtime_* tables")]
    RTDB --> RTMAP["地図表示"]
    RTDB --> PURGE["保持期間経過で削除"]
  end

  READY -.->|参照のみ| MATCH
```

### B-5. Background Job の構成

すべての非同期処理を単一の `jobs` テーブルで観測可能にする（要件37）。

```mermaid
sequenceDiagram
  participant C as Client
  participant A as FastAPI
  participant D as Postgres
  participant R as Redis
  participant W as Celery Worker

  C->>A: POST /api/datasets/{id}/import
  A->>D: INSERT jobs (status=queued)
  A->>R: enqueue task(job_id)
  A-->>C: 202 Accepted {job_id}
  W->>R: consume
  W->>D: UPDATE jobs status=running
  loop 進捗
    W->>D: UPDATE jobs progress/step
  end
  C->>A: GET /api/jobs/{job_id}（ポーリング 1〜2秒）
  A->>D: SELECT
  A-->>C: {status, progress, step, result_ref}
  W->>D: UPDATE jobs status=completed
```

**Job 種別**: `IMPORT_ZIP` / `IMPORT_URL` / `EXPORT` / `VALIDATE` / `APPLY_DIFF` / `GENERATE_SHAPE_BULK` / `RT_POLL` / `RT_PURGE` / `RECALC_SHAPE_GEOM`

進捗通知は初期版は**ポーリング**とする。SSE / WebSocket は不要な複雑さを持ち込むため、必要性が確認できた段階で `GET /api/jobs/{id}/stream` を追加する。

### B-6. Static / Realtime の分離方法

| 観点 | Static | Realtime |
|---|---|---|
| スキーマ | `gtfs_*` 相当（テーブル名は素の GTFS 名） | `realtime_*` プレフィクス |
| 生存期間 | Dataset 削除まで永続 | `REALTIME_RETENTION_DAYS` で自動削除 |
| 書き込み主体 | Import / ユーザー編集 | Poller のみ（ユーザー編集不可） |
| 参照方向 | Realtime を知らない | `related_dataset_id` で Static を参照 |
| FK | 内部 FK で厳格 | **Static への FK は張らない**（後述） |
| モジュール | `services/`, `gtfs/` | `services/realtime_service.py`, `gtfs/realtime/` |

Realtime → Static へ**物理 FK を張らない**のは意図的な設計判断である。RT Feed は Static に存在しない trip_id を送ってくることが日常的にあり（ダイヤ改正のタイムラグ、ADDED trip 等）、FK 制約は取り込み自体を失敗させてしまう。要件32 の「関連付けできない Entity があってもシステムエラーにしない」を満たすため、**関連付けは解決済み PK の nullable 列 + `match_status` 列**で表現する。

---

## C. Technology Decision

### C-1. FastAPI

| 理由 | 詳細 |
|---|---|
| Pydantic 統合 | GTFS の型変換（"25:30:00" → int、空文字 → NULL）を宣言的に書ける。要件51-11 の「型定義を明確にする」に直結 |
| OpenAPI 自動生成 | 要件35。フロントの型を `openapi-typescript` で生成し、API とフロントの型ズレを構造的に防げる |
| StreamingResponse | Export ZIP・CSV を**メモリに載せずに**返せる。数百万行 stop_times を扱う本システムでは必須級 |
| async | URL Import・経路探索・RT Feed 取得という I/O 待ちが多いワークロードに合う |
| Python エコシステム | `gtfs-realtime-bindings`、Shapely / GeoPandas、psycopg3 の COPY が揃っている |

Django を採用しない理由: 本システムの中核は「GTFS 仕様に忠実な独自スキーマ」であり、Django Admin / ORM の規約が利点にならない。むしろ複合ユニーク + JSONB + PostGIS + COPY を細かく制御したい。

### C-2. PostgreSQL + PostGIS

| 理由 | 詳細 |
|---|---|
| `COPY FROM STDIN` | Import 性能の要。psycopg3 で数百万行を秒単位で投入できる。INSERT 逐次では桁違いに遅い |
| JSONB | `extra_fields` による未知列保持（要件6）。GIN Index で検索も可能 |
| 部分/複合 Index | `UNIQUE(dataset_id, trip_id)` 等、Dataset 単位の一意性を DB で保証（要件7） |
| PostGIS | Stop の空間検索（Bbox 内の Stops → 地図表示）、`ST_Length(geography)` による測地距離、`ST_LineLocatePoint` による Stop の Shape 上位置算出 |
| 生成列 | `geom` を `GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lon,lat),4326)) STORED` にでき、緯度経度と幾何の**乖離が構造的に起こらない** |
| 同時実行 | MVCC。10〜50人の同時編集で書き込みロック競合が実用上問題にならない |
| 運用 | `pg_dump` / PITR という確立した手段（要件40） |

SQLite を使わない理由（要件で明示済みだが根拠を記す）: 書き込みが単一ライタに直列化されるため複数ユーザー編集に向かない、PostGIS 相当の空間演算がない、`COPY` がない、JSONB 相当のインデックスが弱い。

### C-3. React + TypeScript + Vite

| 理由 | 詳細 |
|---|---|
| 状態の局所性 | 「巨大テーブルの1セル編集」「地図上の Shape Point ドラッグ」は複雑なローカル状態を持つ。宣言的な再描画が有効 |
| TanStack Table | Server-side Pagination / Sort / Filter を前提とした Headless 設計。要件13・36 と噛み合う（全件を State に持たない設計を強制できる） |
| TanStack Query | サーバー状態のキャッシュ・無効化を宣言的に書ける。編集後の関連テーブル再取得を取りこぼしにくい |
| Vite | 起動と HMR が速く、Docker 上の開発体験を損なわない |
| 型生成 | OpenAPI → TS 型生成でフロント/バック間の契約を機械化 |

### C-4. Leaflet + React Leaflet

| 理由 | 詳細 |
|---|---|
| 編集操作の実装容易性 | Marker の `draggable` + `dragend`、Polyline の頂点操作が素直。要件19・20（Point 追加/削除/移動）の実装コストが低い |
| 依存の軽さ | WebGL 不要。社内利用の多様な端末で動く |
| ラスタタイル | 自治体・国土地理院タイル等の既存ラスタタイルをそのまま使える（日本の公共交通用途で実用的） |
| 実績 | `Leaflet.markercluster`、Canvas renderer（`preferCanvas`）で数千点規模に対応済み |

**トレードオフの明示**: Stops が 1〜2万点を超える、または Shape を数百本同時描画する要件が出た場合、Leaflet の DOM ベース描画は限界に達する。対策の順序を先に決めておく:

1. `preferCanvas: true` + `L.canvas()` renderer（DOM を使わない）
2. Bbox + ズームレベルによるサーバ側間引き（`GET /api/datasets/{id}/geo/stops?bbox=&zoom=`）
3. Shape は簡略化済みジオメトリをズーム別に返す（`ST_SimplifyPreserveTopology`）
4. それでも足りなければ MapLibre GL + ベクタタイル（`ST_AsMVT`）へ移行

地図レイヤは `features/map/layers/` に隔離し、4 に移行してもアプリ本体を書き換えずに済む構造にする。

### C-5. その他の採用判断

| 対象 | 採用 | 理由 |
|---|---|---|
| Job Queue | **Celery + Redis** | 成熟度と運用情報の多さ。`jobs` テーブルを自前で持つので Celery の Result Backend に依存しすぎない |
| RT スケジューラ | **APScheduler 常駐プロセス** | Feed 毎の可変間隔を DB から読む必要があり、Celery Beat の静的定義より適する |
| Password Hash | **Argon2id**（`argon2-cffi`） | 現行の推奨。bcrypt の 72 byte 制限も回避 |
| DB Driver | **psycopg 3** | `cursor.copy()` による COPY、SQLAlchemy 2.x 公式サポート |
| Migration | **Alembic** | 要件51-12。PostGIS 型は `geoalchemy2` の Alembic 連携を使う |
| 経路探索エンジン | **Valhalla**（既定実装） | `bus` costing とマップマッチングを持つ。詳細な比較と選定理由は H-1 |
| Reverse Proxy | **Caddy** | 自動 TLS、設定が短い。既存 `gtfs-wig` と揃う |
| CSV 処理 | **標準 `csv` + psycopg COPY** | pandas は Import 本体では使わない（要件3・36）。Round Trip テストの比較や Shape 解析等の限定用途に留める |

---

## D. GTFS Static Database Design

### D-1. 設計原則

**原則1: 内部 PK と GTFS ID を分離する。**

すべての GTFS テーブルに `pk BIGINT GENERATED ALWAYS AS IDENTITY` を持たせ、これを PK / FK に使う。GTFS の文字列 ID（`trip_id` 等）は `TEXT` 列として保持し、`UNIQUE(dataset_id, <gtfs_id>)` で Dataset 内一意性を保証する（要件7）。

理由:
- 文字列 ID を FK にすると `stop_times`（数百万行）の Index サイズと JOIN コストが大きい
- GTFS ID をユーザーが変更したとき、複合 FK の連鎖更新が必要になる（内部 PK なら ID 列の UPDATE 1回で済む）
- 不正フィードで ID が重複していても、内部 PK があれば行を一意に指せる（＝壊れた Dataset でも閲覧可能／要件12）

**原則2: 参照は内部 FK を正とし、未解決参照は `raw_*_id` に退避する。**

Import は2フェーズで行う。

| フェーズ | 内容 |
|---|---|
| Phase A | 全ファイルを GTFS text ID のまま staging テーブルへ COPY |
| Phase B | 親テーブルの `(dataset_id, gtfs_id) → pk` を辞書化し、子テーブルの内部 FK を一括 UPDATE で解決 |

解決できた行は FK が入り、`raw_*_id` は NULL。解決できなかった行は FK が NULL、`raw_*_id` に元の文字列が残り、Validation ERROR が1件立つ。

これにより:
- **Export は FK 経由の JOIN から ID を取得する**ので、ID 変更時の二重管理が起きない
- 参照が壊れた行も**失わずに保持**でき、読み取り専用で内容を確認できる（要件12）
- FK 制約自体は有効なまま（NULL は許容されるため）で、DB レベルの整合も担保される

`raw_*_id` は「壊れたフィードの記録」であり、正常な Dataset ではすべて NULL になる。

**原則3: GTFS 時刻は秒に正規化する。**

`arrival_time` / `departure_time` / `frequencies.start_time` 等は `INTEGER`（`seconds_since_midnight`）で保持する。`25:30:00` は `91800`。`TIME` 型は 24:00:00 以降を表現できないため使用しない（要件11）。

Export では `H:MM:SS`（時は桁数可変、`ceil` なし）に戻す。`7:05` のような秒省略入力は `07:05:00` に正規化される — これは意味を保存する正規化であり、要件28 の「意味的に同等」の範囲内として扱う（Round Trip Test も正規化後比較で判定する）。

**原則4: 列順・ファイル集合・未知列を復元可能にする。**

- 未知列 → 各テーブルの `extra_fields JSONB`
- 元の列順・存在したファイル → `dataset_files` テーブル（E-4）

**原則5: 楽観的ロック列を全編集対象テーブルに持たせる。**

`version INTEGER NOT NULL DEFAULT 1` を持ち、UPDATE は必ず `WHERE pk = :pk AND version = :version` で行い、`RETURNING` が 0 行なら 409 Conflict を返す（要件34）。`updated_at` の等値比較は timestamp 精度・タイムゾーン変換で誤判定しうるため、明示的な整数版数を採用する。

### D-2. ER 図（Static 中核）

```mermaid
erDiagram
  datasets ||--o{ agency : ""
  datasets ||--o{ stops : ""
  datasets ||--o{ routes : ""
  datasets ||--o{ services : ""
  datasets ||--o{ shapes : ""
  datasets ||--o{ trips : ""
  datasets ||--o{ feed_info : ""

  agency ||--o{ routes : "agency_pk"
  routes ||--o{ trips : "route_pk"
  services ||--o{ trips : "service_pk"
  services ||--o| calendar : "1:0..1"
  services ||--o{ calendar_dates : ""
  shapes ||--o{ shape_points : "shape_pk"
  shapes ||--o{ trips : "shape_pk (nullable)"
  trips ||--o{ stop_times : "trip_pk"
  stops ||--o{ stop_times : "stop_pk"
  stops ||--o{ stops : "parent_station_pk"
  trips ||--o{ frequencies : ""
  stops ||--o{ transfers : "from/to"
  levels ||--o{ stops : "level_pk"
  stops ||--o{ pathways : "from/to"
  datasets ||--o{ translations : ""
  datasets ||--o{ fare_attributes : ""
  fare_attributes ||--o{ fare_rules : ""
  agency ||--o| jp_agency_info : "1:0..1"
  jp_offices ||--o{ trips : "jp_office_pk"
  jp_patterns ||--o{ trips : "jp_pattern_pk (旧版のみ)"
  routes ||--o| jp_route_info : "1:0..1 (第2版以前)"
```

`jp_*` テーブルは Tier C（D-14）であり、第4.0版のデータを取り込んだ場合は空になる。`translations` は `table_name` + `record_id` による汎用参照のため、他テーブルとの関連線を引いていない（D-12）。Fares V2 / Flex（D-13）はこの図から省いている。

### D-3. 共通列

全 GTFS テーブルが持つ列。以下の表では省略する。

| 列 | 型 | 制約 | 説明 |
|---|---|---|---|
| `pk` | BIGINT | PK, IDENTITY | 内部 PK |
| `dataset_id` | BIGINT | NOT NULL, FK → `datasets.id` ON DELETE CASCADE | Dataset 分離 |
| `extra_fields` | JSONB | NOT NULL DEFAULT `'{}'` | 未知列の保持 |
| `version` | INTEGER | NOT NULL DEFAULT 1 | 楽観的ロック |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| `updated_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() | トリガで自動更新 |
| `created_by` | BIGINT | NULL, FK → `users.id` | Import 生成行は NULL |
| `updated_by` | BIGINT | NULL, FK → `users.id` | |

> `shape_points` と `stop_times` は行数が桁違いに多いため、この共通列セットを**適用しない**。詳細は D-8 / D-11 の注記を参照。

### D-4. agency

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `agency_id` | TEXT | NULL | GTFS 上は単一事業者時に省略可 |
| `agency_name` | TEXT | NOT NULL | |
| `agency_url` | TEXT | NOT NULL | |
| `agency_timezone` | TEXT | NOT NULL | IANA TZ 名。Validation で存在確認 |
| `agency_lang` | TEXT | NULL | |
| `agency_phone` | TEXT | NULL | |
| `agency_fare_url` | TEXT | NULL | |
| `agency_email` | TEXT | NULL | |

**制約 / Index**

```
CONSTRAINT uq_agency_dataset_id UNIQUE NULLS NOT DISTINCT (dataset_id, agency_id)
INDEX ix_agency_dataset (dataset_id)
```

`NULLS NOT DISTINCT`（PG15+）により、`agency_id` 省略行が Dataset 内に2行以上入ることを防ぐ。省略が許されるのは agency が1件のときのみなので、これは仕様に沿った制約である。

### D-5. stops

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `stop_id` | TEXT | NOT NULL | |
| `stop_code` | TEXT | NULL | |
| `stop_name` | TEXT | NULL | location_type 0/1/2 では必須（Validation で検査） |
| `tts_stop_name` | TEXT | NULL | |
| `stop_desc` | TEXT | NULL | |
| `stop_lat` | DOUBLE PRECISION | NULL, CHECK `BETWEEN -90 AND 90` | |
| `stop_lon` | DOUBLE PRECISION | NULL, CHECK `BETWEEN -180 AND 180` | |
| `geom` | geometry(Point,4326) | **GENERATED ALWAYS AS** `ST_SetSRID(ST_MakePoint(stop_lon, stop_lat), 4326)` **STORED** | lat/lon が NULL なら NULL |
| `zone_id` | TEXT | NULL | 運賃ゾーン。実体テーブルなし（FK なし）。**JP: 条件付必須** |
| `stop_url` | TEXT | NULL | |
| `location_type` | SMALLINT | NOT NULL DEFAULT 0, CHECK `IN (0,1,2,3,4)` | **JP: 必須**（国際標準は任意）。欠落時に既定値 0 を入れるが、元フィードに列がなかったことは `dataset_files` で判別できる |
| `parent_station_pk` | BIGINT | NULL, FK → `stops.pk` ON DELETE RESTRICT | 自己参照 |
| `raw_parent_station` | TEXT | NULL | 未解決時のみ |
| `stop_timezone` | TEXT | NULL | |
| `wheelchair_boarding` | SMALLINT | NULL, CHECK `IN (0,1,2)` | |
| `level_pk` | BIGINT | NULL, FK → `levels.pk` ON DELETE SET NULL | |
| `raw_level_id` | TEXT | NULL | |
| `platform_code` | TEXT | NULL | |

**制約 / Index**

```
UNIQUE (dataset_id, stop_id)
INDEX ix_stops_geom            USING GIST (geom)
INDEX ix_stops_dataset_name    (dataset_id, stop_name)
INDEX ix_stops_name_trgm       USING GIN (stop_name gin_trgm_ops)   -- キーワード検索
INDEX ix_stops_parent          (parent_station_pk) WHERE parent_station_pk IS NOT NULL
```

`geom` を生成列にすることで、緯度経度を編集すれば幾何が自動追従する。アプリ側に同期漏れの余地がない（要件8・19）。

`tts_stop_name` と `stop_timezone` は GTFS-JP では**不要**（読み仮名は `translations.txt` で表現するため）だが、列は保持する。値が入っていれば `JP_UNNECESSARY_FIELD`（INFO）を出すのみで、破棄はしない（要件6）。

### D-6. routes

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `route_id` | TEXT | NOT NULL | |
| `agency_pk` | BIGINT | NULL, FK → `agency.pk` ON DELETE RESTRICT | agency 1件時は省略可 |
| `raw_agency_id` | TEXT | NULL | |
| `route_short_name` | TEXT | NULL | short / long のどちらか必須（Validation） |
| `route_long_name` | TEXT | NULL | |
| `route_desc` | TEXT | NULL | |
| `route_type` | INTEGER | NOT NULL | 拡張 route_type（1xxx）があるため CHECK は緩く、Validation で警告 |
| `route_url` | TEXT | NULL | |
| `route_color` | TEXT | NULL, CHECK `~ '^[0-9A-Fa-f]{6}$'` | |
| `route_text_color` | TEXT | NULL, 同上 | |
| `route_sort_order` | INTEGER | NULL | |
| `continuous_pickup` | SMALLINT | NULL, CHECK `IN (0,1,2,3)` | 0/2/3 のとき `shapes.txt` が必須（JP Validation） |
| `continuous_drop_off` | SMALLINT | NULL, CHECK `IN (0,1,2,3)` | 同上 |
| `network_id` | TEXT | NULL | 値があると `networks.txt` は条件付禁止 |
| `cemv_support` | SMALLINT | NULL | 非接触 EMV 対応可否（第4.0版で追加） |
| **`jp_parent_route_id`** | TEXT | NULL | **JP 拡張。** FK にしない（A-5-2） |

**制約 / Index**

```
UNIQUE (dataset_id, route_id)
INDEX ix_routes_dataset_sort (dataset_id, route_sort_order NULLS LAST, route_short_name)
INDEX ix_routes_agency       (agency_pk)
INDEX ix_routes_jp_parent    (dataset_id, jp_parent_route_id) WHERE jp_parent_route_id IS NOT NULL
```

JP では `agency_id` が必須（国際標準では条件付必須）なので、`agency_pk` は正常な GTFS-JP フィードでは常に埋まる。ただし列定義上は nullable のままとし、欠落は Validation ERROR として報告する — 壊れたフィードを読み込めなくしないため（D-1 原則2）。

### D-7. services / calendar / calendar_dates

**設計上の重要判断**: GTFS には `service_id` の実体を定義するファイルが存在せず、`calendar.txt` にのみ現れる service、`calendar_dates.txt` にのみ現れる service、両方に現れる service がいずれも正当である。そこで **`services` を ID の受け皿（identity anchor）として新設**する。

これにより:
- `UNIQUE(dataset_id, service_id)`（要件7）を素直に表現できる
- `trips.service_pk` の FK 先が単一に定まる
- 「calendar / calendar_dates 不整合」（要件12）を「`services` にあるが calendar も calendar_dates も持たない行」として1本のクエリで検出できる
- Export 時に「calendar.txt に書く service」「calendar_dates.txt に書く service」を判別できる

#### services

| 列 | 型 | 制約 |
|---|---|---|
| `service_id` | TEXT | NOT NULL |
| `source` | TEXT | NOT NULL, CHECK `IN ('calendar','calendar_dates','both')` — Export 判断用（Import 時に決定、編集で更新） |

```
UNIQUE (dataset_id, service_id)
```

#### calendar（services と 1:0..1）

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `service_pk` | BIGINT | **PK**, FK → `services.pk` ON DELETE CASCADE | 1:1 を PK で強制 |
| `dataset_id` | BIGINT | NOT NULL, FK | 冗長だが Dataset 単位クエリ用に保持 |
| `monday` … `sunday` | SMALLINT | 各 NOT NULL, CHECK `IN (0,1)` | 7列 |
| `start_date` | DATE | NOT NULL | |
| `end_date` | DATE | NOT NULL, CHECK `end_date >= start_date` | |

GTFS の `YYYYMMDD` は `DATE` 型で保持する。時刻と異なり 24時間超のような特殊性がなく、日付演算（feed 期間の算出、カレンダー UI）で DATE の恩恵が大きい。Export で `to_char(d, 'YYYYMMDD')` に戻す。

#### calendar_dates

| 列 | 型 | 制約 |
|---|---|---|
| `service_pk` | BIGINT | NOT NULL, FK → `services.pk` ON DELETE CASCADE |
| `date` | DATE | NOT NULL |
| `exception_type` | SMALLINT | NOT NULL, CHECK `IN (1,2)` |

```
UNIQUE (service_pk, date)
INDEX ix_caldates_dataset_date (dataset_id, date)
```

### D-8. shapes / shape_points

GTFS には shape のヘッダファイルがないが、`shape_id` を一意に指せる実体が必要（`trips.shape_pk` の FK 先、Shape 編集の対象、キャッシュ幾何の置き場）なため **`shapes` を新設**する。Export では `shapes` × `shape_points` を JOIN して `shapes.txt` を生成する（要件8「Export 時に正式な shapes.txt に戻せること」）。

#### shapes

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `shape_id` | TEXT | NOT NULL | |
| `geom` | geometry(LineString,4326) | NULL | **表示高速化用キャッシュ**。正は `shape_points` |
| `geom_simplified` | geometry(LineString,4326) | NULL | 広域表示用（tolerance は設定値） |
| `point_count` | INTEGER | NOT NULL DEFAULT 0 | キャッシュ |
| `total_distance_m` | DOUBLE PRECISION | NULL | `ST_Length(geom::geography)` |
| `geom_stale` | BOOLEAN | NOT NULL DEFAULT true | Point 編集で true。再生成で false |
| `dist_unit` | TEXT | NULL, CHECK `IN ('m','km','mi','ft','unknown')` | 元フィードの `shape_dist_traveled` 単位推定。要件23 の一貫性維持用 |

```
UNIQUE (dataset_id, shape_id)
INDEX ix_shapes_geom USING GIST (geom)
```

`geom` は**派生データであり真実ではない**。`shape_points` の編集後は `geom_stale = true` を立て、参照時 or Job で再生成する。生成列にしない理由は、集約（多数行 → 1 LineString）を生成列で表現できないため。

#### shape_points

行数が多い（数十万〜数百万）ため列を最小化する。`extra_fields` / `version` / 監査列を持たない — Shape の編集は「点集合の一括置換」が単位であり、点1行ごとの版管理は不要で、Audit は `shapes` 単位で記録すれば足りる。

| 列 | 型 | 制約 |
|---|---|---|
| `pk` | BIGINT | PK, IDENTITY |
| `shape_pk` | BIGINT | NOT NULL, FK → `shapes.pk` ON DELETE CASCADE |
| `shape_pt_sequence` | INTEGER | NOT NULL, CHECK `>= 0` |
| `shape_pt_lat` | DOUBLE PRECISION | NOT NULL, CHECK `BETWEEN -90 AND 90` |
| `shape_pt_lon` | DOUBLE PRECISION | NOT NULL, CHECK `BETWEEN -180 AND 180` |
| `shape_dist_traveled` | DOUBLE PRECISION | NULL, CHECK `>= 0` |
| `extra_fields` | JSONB | NOT NULL DEFAULT `'{}'` |

```
UNIQUE (shape_pk, shape_pt_sequence)        -- 要件7 の shape_pt_sequence 重複防止
INDEX ix_shape_points_shape_seq (shape_pk, shape_pt_sequence)  -- 上記 UNIQUE で兼用
```

`dataset_id` を持たないのは、`shape_pk` 経由で一意に定まり、かつ最大級のテーブルで 8 byte × 行数を節約できるため。Dataset 単位の削除は `shapes` の CASCADE で伝播する。Dataset 横断クエリが必要な場面は Export のみで、そこでは常に `shapes` と JOIN する。

**sequence 再採番**（要件20）: 編集 API は連続整数（0,1,2,…）で正規化して保存する。GTFS は非連続を許すが、編集後は連続に揃える方が UI・挿入処理が単純になる。元フィードの非連続 sequence は Import 時はそのまま保持し、**その Shape を編集した時点で**再採番する（無編集 Shape の Round Trip を壊さない）。

### D-9. trips

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `trip_id` | TEXT | NOT NULL | |
| `route_pk` | BIGINT | NULL, FK → `routes.pk` ON DELETE RESTRICT | 正常フィードでは NOT NULL 相当 |
| `raw_route_id` | TEXT | NULL | |
| `service_pk` | BIGINT | NULL, FK → `services.pk` ON DELETE RESTRICT | |
| `raw_service_id` | TEXT | NULL | |
| `shape_pk` | BIGINT | NULL, FK → `shapes.pk` ON DELETE RESTRICT | GTFS でも任意 |
| `raw_shape_id` | TEXT | NULL | |
| `trip_headsign` | TEXT | NULL | |
| `trip_short_name` | TEXT | NULL | |
| `direction_id` | SMALLINT | NULL, CHECK `IN (0,1)` | |
| `block_id` | TEXT | NULL | |
| `wheelchair_accessible` | SMALLINT | NULL, CHECK `IN (0,1,2)` | |
| `bikes_allowed` | SMALLINT | NULL, CHECK `IN (0,1,2)` | |
| `cars_allowed` | SMALLINT | NULL, CHECK `IN (0,1,2)` | 第4.0版で追加（フェリー用途） |
| **`jp_pattern_id`** | TEXT | NULL | **JP 拡張（本体仕様）。** 停車パターン ID。バスロケ連携で使われる |
| `jp_pattern_pk` | BIGINT | NULL, FK → `jp_patterns.pk` ON DELETE SET NULL | 旧版 `pattern_jp.txt` があった場合のみ解決 |
| **`jp_trip_desc`** | TEXT | NULL | **JP 拡張。** 便の注記（例「学校休業日には運休します。」） |
| **`jp_trip_desc_symbol`** | TEXT | NULL | **JP 拡張。** 時刻表記号（例「▲」） |
| **`jp_office_id`** | TEXT | NULL | **JP 拡張（参考）。** 担当営業所 ID |
| `jp_office_pk` | BIGINT | NULL, FK → `jp_offices.pk` ON DELETE SET NULL | |

**制約 / Index**

```
UNIQUE (dataset_id, trip_id)
INDEX ix_trips_route            (route_pk)
INDEX ix_trips_service          (service_pk)
INDEX ix_trips_shape            (shape_pk) WHERE shape_pk IS NOT NULL
INDEX ix_trips_route_dir        (route_pk, direction_id)
INDEX ix_trips_dataset_block    (dataset_id, block_id) WHERE block_id IS NOT NULL
INDEX ix_trips_jp_pattern       (dataset_id, jp_pattern_id) WHERE jp_pattern_id IS NOT NULL
INDEX ix_trips_jp_office        (jp_office_pk) WHERE jp_office_pk IS NOT NULL
```

`jp_pattern_id` は **TEXT 列を正**とし、`jp_pattern_pk` は補助である。第4.0版では `pattern_jp.txt`（マスタ）が廃止されて ID だけが残るため、マスタ行が存在しないのが正常な状態になる。FK を正にすると第4.0版データを取り込めない。

`jp_pattern_id` は「往路・復路・経由違い・途中始発／止まり」を区別する実務上重要なキーで、UI では**停車パターンによる Trip の絞り込み**に使う（Trip 一覧が数千件になる路線で有効）。

`ON DELETE RESTRICT` を選ぶのは要件16 の中核である。Route を削除しようとしたとき DB が拒否し、Service 層が「この Route は N 件の Trip から参照されています」と返す。黙って CASCADE しない設計を**DB レベルで担保**する。ユーザーが明示的に Cascade を選んだ場合のみ、Service が依存順に DELETE を発行する。

### D-10. stop_times

**本システムで最大のテーブル。** 設計はここに最も注意を払う。

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `pk` | BIGINT | PK, IDENTITY | 単一セル編集の対象指定に必要 |
| `trip_pk` | BIGINT | NOT NULL, FK → `trips.pk` ON DELETE CASCADE | |
| `stop_sequence` | INTEGER | NOT NULL, CHECK `>= 0` | |
| `stop_pk` | BIGINT | NULL, FK → `stops.pk` ON DELETE RESTRICT | |
| `raw_stop_id` | TEXT | NULL | 未解決時のみ |
| `arrival_time` | INTEGER | NULL, CHECK `>= 0` | seconds since noon-minus-12h |
| `departure_time` | INTEGER | NULL, CHECK `>= 0` | |
| `stop_headsign` | TEXT | NULL | |
| `pickup_type` | SMALLINT | NULL, CHECK `IN (0,1,2,3)` | |
| `drop_off_type` | SMALLINT | NULL, CHECK `IN (0,1,2,3)` | |
| `continuous_pickup` | SMALLINT | NULL, CHECK `IN (0,1,2,3)` | |
| `continuous_drop_off` | SMALLINT | NULL, CHECK `IN (0,1,2,3)` | |
| `shape_dist_traveled` | DOUBLE PRECISION | NULL, CHECK `>= 0` | 初期版では自動更新しない（要件23） |
| `timepoint` | SMALLINT | NULL, CHECK `IN (0,1)` | |
| `extra_fields` | JSONB | NOT NULL DEFAULT `'{}'` | |

**制約 / Index**

```
UNIQUE (trip_pk, stop_sequence)     -- 要件12 の stop_sequence 重複検出
INDEX ix_stop_times_trip_seq (trip_pk, stop_sequence)   -- 上記 UNIQUE で兼用
INDEX ix_stop_times_stop     (stop_pk)                  -- Stop 削除時の被参照検出・発着時刻検索
```

**行幅を削る判断**（要件36 を意識した設計）

| 削るもの | 理由 |
|---|---|
| `dataset_id` | `trip_pk` から一意。Export / 一覧はすべて `trips` と JOIN する。300万行で約 24MB 節約 |
| `version` | セル編集の楽観ロックは**親 Trip の `version`** で行う。stop_times の編集は常に Trip 単位の文脈を持つため、粒度を Trip に上げる方が UX 上も正しい（時刻シフトのような複数行操作が1版数で守れる） |
| `created_at` / `updated_at` / `created_by` / `updated_by` | 監査は `audit_logs` に Trip 単位で残す。300万行 × 4列は無視できない |

**将来のパーティショニング**: `PARTITION BY LIST (dataset_id)` は魅力的（Dataset 削除が `DROP PARTITION` で即完了、Dataset 内クエリで自動 pruning）だが、`dataset_id` 列を持つ必要が生じ、PG のパーティションキーは PK に含まれる必要がある。**MVP では採用しない。** Dataset 数が3桁に達し削除性能が問題化した段階で、Milestone 9 の課題として再評価する。

### D-11. feed_info

| 列 | 型 | 制約 |
|---|---|---|
| `feed_publisher_name` | TEXT | NOT NULL |
| `feed_publisher_url` | TEXT | NOT NULL |
| `feed_lang` | TEXT | NOT NULL |
| `default_lang` | TEXT | NULL |
| `feed_start_date` | DATE | NULL |
| `feed_end_date` | DATE | NULL |
| `feed_version` | TEXT | NULL |
| `feed_contact_email` | TEXT | NULL |
| `feed_contact_url` | TEXT | NULL |

```
INDEX ix_feed_info_dataset (dataset_id)
```

通常1行だが、複数行のフィードも存在するため UNIQUE は張らず、Validation で WARNING とする。`datasets.feed_start_date` / `feed_end_date` はここと `calendar` から Import 時に導出する。

### D-12. Tier A の残りと Tier B（Pathways）

| テーブル | 主な列 | 制約 / 備考 |
|---|---|---|
| `fare_attributes` | `fare_id`, `price` NUMERIC(12,4), `currency_type`, `payment_method`, `transfers` SMALLINT NULL, `agency_pk`, `transfer_duration` | **JP: 必須。** `UNIQUE(dataset_id, fare_id)`。`price` は丸め誤差を避け NUMERIC |
| `fare_rules` | `fare_pk`, `route_pk`, `origin_id`, `destination_id`, `contains_id` | **JP: 条件付必須。** zone は実体がないので TEXT のまま |
| `attributions` | `attribution_id`, `agency_pk`, `route_pk`, `trip_pk`, `organization_name` NOT NULL, `is_producer`, `is_operator`, `is_authority`, `attribution_url/email/phone` | **JP: 推奨**、3つの `is_*` は条件付必須。`CHECK (is_producer=1 OR is_operator=1 OR is_authority=1)` |
| `frequencies` | `trip_pk`(FK RESTRICT), `start_time` INT, `end_time` INT, `headway_secs` INT CHECK>0, `exact_times` SMALLINT | `UNIQUE(trip_pk, start_time)`。時刻は秒正規化 |
| `transfers` | `from_stop_pk`, `to_stop_pk`, `from_route_pk`, `to_route_pk`, `from_trip_pk`, `to_trip_pk`（全 nullable FK）, `transfer_type` SMALLINT NOT NULL, `min_transfer_time` INT | **JP: 推奨。** 全 FK が任意なため UNIQUE は張れない。Validation で重複検出 |
| `translations` | `table_name`, `field_name`, `language`, `translation`, `record_id`, `record_sub_id`, `field_value` | **JP: 必須。** 下記参照 |
| `pathways` | `pathway_id`, `from_stop_pk`, `to_stop_pk`, `pathway_mode` SMALLINT, `is_bidirectional` SMALLINT, `length`, `traversal_time`, `stair_count`, `max_slope`, `min_width`, `signposted_as`, `reversed_signposted_as` | `UNIQUE(dataset_id, pathway_id)` |
| `levels` | `level_id` TEXT, `level_index` DOUBLE PRECISION NOT NULL, `level_name` TEXT | `UNIQUE(dataset_id, level_id)`。`pathway_mode=5`（エレベーター）があれば必須 |

#### translations（GTFS-JP で必須のため設計を明示）

| 列 | 型 | 制約 |
|---|---|---|
| `pk` | BIGINT | PK, IDENTITY |
| `dataset_id` | BIGINT | NOT NULL, FK ON DELETE CASCADE |
| `table_name` | TEXT | NOT NULL |
| `field_name` | TEXT | NOT NULL |
| `language` | TEXT | NOT NULL — `ja-Hrkt` / `en` 等 |
| `translation` | TEXT | NOT NULL |
| `record_id` | TEXT | NULL |
| `record_sub_id` | TEXT | NULL — `stop_times` の `stop_sequence` のみ |
| `field_value` | TEXT | NULL |

```
CHECK ((record_id IS NOT NULL) <> (field_value IS NOT NULL))   -- 排他（仕様通り）
UNIQUE NULLS NOT DISTINCT (dataset_id, table_name, field_name, language, record_id, record_sub_id, field_value)
INDEX ix_translations_lookup (dataset_id, table_name, record_id, field_name, language)
INDEX ix_translations_value  (dataset_id, table_name, field_name, language, field_value)
```

**内部 FK に解決しない。** `table_name` + `record_id` は GTFS 側の汎用参照であり、参照先テーブルが実行時に決まる。ポリモーフィック FK を張ると Migration も削除連鎖も破綻する。代わりに Index 2本（`record_id` 方式用と `field_value` 方式用）を張り、参照の妥当性は Validation で検査する。

`record_id` 方式と `field_value` 方式が同一対象に併存する場合は `record_id` 方式が優先される（A-5-4）。この解決を `translation_service.resolve(table, record, field, lang)` の一箇所に閉じ、Viewer / Editor / Export すべてがこれを通す。

### D-13. Tier C（Fares V2）と Flex の扱い

#### Flex 拡張 — 専用テーブルを作らない

**Flex は Tier D（原本保持のみ）とする。** データを失わないことだけを保証し、正規化・閲覧・編集は行わない。

| 対象 | 扱い |
|---|---|
| `location_groups.txt` / `location_group_stops.txt` / `booking_rules.txt` / `locations.geojson` | `dataset_files` に `present=true, recognized=false` で記録。**原本 ZIP から Export へ同梱**（D-15） |
| `stop_times.txt` の Flex 列（`location_group_id` / `location_id` / `start_pickup_drop_off_window` / `end_pickup_drop_off_window` / `pickup_booking_rule_id` / `drop_off_booking_rule_id`） | 既知ファイルの未知列として **`stop_times.extra_fields` JSONB** に格納。Export で元の位置へ戻る |

**この判断で得られるもの**

改訂 2 で計画していた `stop_times_flex` テーブル（`stop_times` の行幅を守るための分離テーブル）が**不要になる。** Flex を正規化するには `stop_times` に 6 列を足す必要があり、日本のバスフィードの大多数がそれを使わないため別テーブルへ分ける設計にしていた。Flex を Tier D にすればテーブルも JOIN も消え、`stop_times` は D-10 の最小構成のまま維持される。最大級のテーブルに触らずに済むのが最大の利点である。

Flex 用テーブル 3 つ + `flex_locations`（GeoJSON パース）も不要になり、Tier C の実装対象が 15 テーブルから 11 テーブルへ減る。

**この判断で失うもの（正直に記録する）**

| 影響 | 内容 |
|---|---|
| Flex 参照の整合性を検査しない | `stop_times.extra_fields` の `booking_rule_id` が `booking_rules.txt` に存在するかを検証しない。Validation は WARNING（`FLEX_NOT_VALIDATED`）を1件出して「このフィードには検査対象外の拡張が含まれる」と明示する |
| 編集で不整合を作りうる | Flex を参照する `stop_times` 行を削除すると、原本 ZIP から同梱される Flex ファイルが宛先のない参照を持つ Export になりうる。`datasets.has_passthrough_extensions = true` の Dataset では、**Export 時に「検査対象外の拡張ファイルを含む」警告を必須表示**する |
| 原本 ZIP に依存する | Flex ファイルの Export は原本 ZIP の存在が前提。原本を削除した Dataset では Flex ファイルを出力できない（D-15 と同じ制約） |

Flex を含むフィードを扱う必要が実際に生じたら、Tier C（正規化）へ昇格させる。そのとき必要になるのは上記の 4 テーブルと `stop_times_flex` の追加のみで、既存スキーマの変更を伴わない — **昇格が加算で済むように境界を切っている。**

#### Fares V2（11ファイル）

| テーブル | 主キー / 一意性 | 主な FK |
|---|---|---|
| `timeframes` | `UNIQUE(dataset_id, timeframe_group_id, start_time, end_time, service_pk)` | `service_pk` |
| `rider_categories` | `UNIQUE(dataset_id, rider_category_id)` | — |
| `fare_media` | `UNIQUE(dataset_id, fare_media_id)` | — |
| `fare_products` | `UNIQUE NULLS NOT DISTINCT(dataset_id, fare_product_id, rider_category_pk, fare_media_pk)` | `rider_categories`, `fare_media` |
| `fare_leg_rules` | `UNIQUE NULLS NOT DISTINCT(dataset_id, network_id, from_area_id, to_area_id, from_timeframe_group_id, to_timeframe_group_id, fare_product_id)` | `areas`, `fare_products` |
| `fare_leg_join_rules` | `UNIQUE(dataset_id, from_network_id, to_network_id, from_stop_id, to_stop_id)` | — |
| `fare_transfer_rules` | `UNIQUE NULLS NOT DISTINCT(dataset_id, from_leg_group_id, to_leg_group_id, fare_transfer_type, transfer_count)` | `fare_products` |
| `areas` | `UNIQUE(dataset_id, area_id)` | — |
| `stop_areas` | `UNIQUE(dataset_id, area_pk, stop_pk)` | `areas`, `stops` |
| `networks` | `UNIQUE(dataset_id, network_id)` | — |
| `route_networks` | `UNIQUE(dataset_id, route_pk)` | `networks`, `routes` |

Fares V2 は「空文字」と「列の欠落」が意味を持つ（ワイルドカード的な一致条件）ため、**NULL と空文字を区別する必要がある稀なケース**である。`fare_leg_rules` 等では `NULL`（列なし＝任意一致）と空文字を区別できるよう、対象列に `is_<col>_empty BOOLEAN` を持たせず、代わりに `dataset_files.header_columns` に列の有無を記録して Export で再現する。値そのものは NULL 統一で扱う。

**着手条件**: 手元データに Fares V2 が現存するかを M3 の時点で調査し（J-4）、**現存しなければ Flex と同じ Tier D（原本保持のみ）に落とす。** 11 テーブルは Fares V2 が実在する場合にのみ見合うコストで、机上の網羅性のために書くべき量ではない。

### D-14. Tier C（GTFS-JP 旧版拡張テーブル）

Import 互換のために保持する（A-5-3）。第4.0版の Export では既定で出力しない。

| テーブル | 由来 | 列 | 一意性 |
|---|---|---|---|
| `jp_agency_info` | `agency_jp.txt` | `agency_pk` (PK, FK CASCADE), `agency_official_name`, `agency_zip_number`, `agency_address`, `agency_president_pos`, `agency_president_name` | `agency_pk` が PK（1:0..1） |
| `jp_offices` | `office_jp.txt` | `office_id`, `office_name`, `office_url`, `office_phone` | `UNIQUE(dataset_id, office_id)` |
| `jp_route_info` | `routes_jp.txt`（初版〜第2版） | `route_pk` (PK, FK CASCADE), `route_update_date` DATE, `origin_stop`, `via_stop`, `destination_stop` | `route_pk` が PK |
| `jp_patterns` | `pattern_jp.txt`（第3版） | `jp_pattern_id`, `route_update_date` DATE, `origin_stop`, `via_stop`, `destination_stop` | `UNIQUE(dataset_id, jp_pattern_id)` |

`origin_stop` / `via_stop` / `destination_stop` は**停留所名の文字列**であり `stop_id` ではない（仕様上「起点名」「経過地名」「終点名」）。`stops` への FK は張らない。

**閲覧だけでなく編集・追加も提供する。** 当初は「Tier C は薄い型付けなので編集を提供しない」としていたが、実際には列は spec で型付けされており（`agency_jp.txt` の 6 列すべてに `FieldSpec` がある）、汎用の行編集がそのまま使える。逆に閲覧専用にすると 2 つの困りごとが残る。

1. 旧版で出力する運用（`export_target_spec = gtfs_jp_3`）では、これらの行を**手で作る手段が無い**
2. 旧版を取り込んだ Dataset で、誤りを含む行を直せない

したがって編集可否は Tier ではなく登録簿の `row_editable` で決める（`shape_points` のように専用画面を持つものだけ `false`）。画面には「第4.0版の出力には含まれない」旨を必ず添える — 作ったのに Export に出ないという食い違いを、利用者に発見させないため。

### D-15. 未知ファイル・未知列の扱い（要件6）

| 対象 | 扱い |
|---|---|
| 既知ファイルの未知列 | 各テーブルの `extra_fields JSONB` に格納。`dataset_files.unknown_columns` に列名と位置を記録し、Export で元の位置へ戻す |
| 未知ファイル | `dataset_files` に `present=true, recognized=false` として記録し、**ファイル本体は原本 ZIP 内に保持**。Export でそのまま同梱する |
| Flex 拡張 | 上記の未知ファイルとして扱う（D-13）。将来 Tier C へ昇格可能 |
| フェリー・旅客船拡張 | 同上 |

未知ファイルのために汎用の行テーブルを作らないのは、閲覧も編集もできない汎用テーブルは保守コストだけを生むためである。原本 ZIP を保持している限りデータは失われない（`app_settings.dataset.delete_original_zip_on_delete` を既定 false にしている理由の一つ）。

**原本 ZIP への依存を明示する。** Tier D のファイルは DB に実体を持たないため、Export はそれらを原本 ZIP から読む。したがって以下の 2 点を UI と Validation で明示する。

1. `datasets.has_passthrough_extensions = true` の Dataset は、Export 時に「検査・編集の対象外のファイルを含む」旨を必ず表示する
2. 原本 ZIP を削除した Dataset では Tier D のファイルを Export できない。削除操作の確認ダイアログでこの帰結を提示する（黙って失われる経路を作らない）

---

## E. Application Database Design

### E-10. project_agency_profiles（事業者情報）

**繰り返し入力を減らすための表であり、フィードのデータではない。**

同じ会社の情報を 1 つのフィードの中で最大 4 回打つことになる。

| 値 | 現れる場所 |
|---|---|
| 事業者名 | `agency.agency_name` / `feed_info.feed_publisher_name` / `attributions.organization_name` / `jp_agency_info.agency_official_name` |
| URL | `agency.agency_url` / `feed_info.feed_publisher_url` / `attributions.attribution_url` |
| 電話・メール | `agency.agency_phone` `agency_email` / `attributions.attribution_phone` `attribution_email` |
| 法人番号 | `agency.agency_id`（日本の慣行。**機械では採番できない**） |
| 住所・郵便番号・代表者 | `jp_agency_info`（旧版） |

ダイヤ改正で Dataset を作り直せば、また同じ回数打つ。Project は既に「事業者・案件」の単位なので、そこに 1 度入れて配る。

| 列 | 型 | 制約 |
|---|---|---|
| `project_id` | BIGINT | **PK**, FK → projects CASCADE（1:0..1 を主キーで強制する） |
| `agency_id` `agency_name` `agency_url` `agency_phone` `agency_email` `agency_fare_url` | TEXT | すべて NULL 可 |
| `publisher_name` `publisher_url` | TEXT | 空なら事業者の値を使う（自治体が公開する場合に分ける） |
| `official_name` `zip_number` `address` `president_pos` `president_name` | TEXT | 旧版 `agency_jp.txt` 用 |

**フィードのデータと繋がない（種であって参照ではない）。** ここを直したときに既存の Dataset の行が変わると、公開済みのフィードが黙って書き換わる。値の真実は各 Dataset の行にあり、この表は**新規行の初期値**として読まれるだけである（API 設計 6-11）。この非対称を画面にも明記する。

権限は読みが viewer、保存が **editor 以上**（`edit_gtfs`）。Project の作成・削除（admin）とは別にしているのは、GTFS を入力する人が使う値だからである。

---

### E-11. Dataset の複製

**ダイヤ改正のたびに全部を打ち直させない。** 改正で変わるのは時刻と一部の便であり、事業者・停留所・路線はほとんど変わらない。前回の Dataset をひな形にできれば、打ち直す量が桁で減る（E-10 の事業者情報より効果が大きい）。

範囲は**累積の 3 段階**にする。

| 段階 | 含めるもの |
|---|---|
| `agency` | `agency` / `feed_info` / `attributions` / `jp_agency_info` |
| `network` | + `levels` / `stops` / `pathways` / `routes` / `shapes` / `shape_points` / `jp_*` |
| `all` | + `services` / `calendar` / `calendar_dates` / `trips` / `stop_times` / `frequencies` / `transfers` / 運賃 / `translations` |

**任意の組み合わせを許さない。** `trips` は `routes` と `services` を要求する。飛び番の選択を許すと参照切れの Dataset を作れてしまうので、段階を累積にして構造上あり得なくする。

#### pk の張り替えは SQL の JOIN で行う

行をアプリへ運んで辞書で対応づけない（`stop_times` は数万行 / 要件36）。**GTFS ID が Dataset 内で一意**であることを使えば、SQL の中で「元の親 → 同じ GTFS ID を持つ新しい親」を引ける。文は登録簿（`TableInfo`）から組み立てる — 22 テーブル分を手で書くと、列を 1 つ足したときに複製だけが取り残される。

3 つの例外が要る。

1. **自分自身への参照**（`stops.parent_station`）は同じ `INSERT ... SELECT` では引けない（まだ入れていない行を指す）。NULL で入れ、直後に `UPDATE` で繋ぐ。繋がなければ親子 2 階層が失われる
2. **`dataset_id` を持たない表**（`stop_times` / `shape_points` / D-10）は親を辿って絞り込む
3. **生成列**（`stops.geom` / D-5）は INSERT に含めない。緯度経度から作り直される

#### 参照先を失う行は複製しない

段階を絞ったとき、便を指す `attributions` を「便の指定なし」に化けさせてコピーすると、**フィード全体に効く権利表記に意味が変わる**。参照を張り替えられない行は複製せず、件数（応答の `copied_rows`）に出す。

#### 「ファイルがある」の判定を台帳だけに頼らない

複製と手で作った Dataset には `dataset_files`（取り込み台帳）の行が無い。台帳だけを見ると、データが揃っているのに**必須ファイルが全部欠けている**ことになる（実データで 8 件の ERROR が出た）。

**Export が書くものが「ある」ファイル**である。したがって Validation は `present_files` を「台帳にあるファイル ∪ 行があるテーブルのファイル」とする。行の有無は `EXISTS` で見る（`stop_times` の `COUNT(*)` は打たない / 要件36）。

この帰結として、「ファイルが無い」を試すには**台帳の行とデータの両方**を消す必要がある。

#### 引き継がないもの

| もの | 理由 |
|---|---|
| 原本 ZIP（`original_file_*` / `dataset_files`） | 複製の原本は「取り込んだファイル」ではない。Tier D（原本 ZIP にしか無いファイル / D-15）は複製に含められないので、応答で明示する |
| Validation の結果 | データが同じでも、実行していないものを「済み」に見せない |
| 監査ログ | 複製は新しい行の作成であり、元の履歴を持ち込まない |

版・プロファイル・出力する版は引き継ぐ（同じ事業者の次の改正だから）。出自は `datasets.copied_from_dataset_id` に持ち、元を消しても複製は残る（SET NULL）。

---

### E-1. users

| 列 | 型 | 制約 |
|---|---|---|
| `id` | BIGINT | PK, IDENTITY |
| `username` | TEXT | NOT NULL, UNIQUE（`lower(username)` の式 UNIQUE） |
| `email` | TEXT | NOT NULL, UNIQUE（同様に式 UNIQUE） |
| `password_hash` | TEXT | NOT NULL — Argon2id |
| `role` | TEXT | NOT NULL, CHECK `IN ('admin','editor','viewer')` |
| `is_active` | BOOLEAN | NOT NULL DEFAULT true |
| `last_login_at` | TIMESTAMPTZ | NULL |
| `failed_login_count` | SMALLINT | NOT NULL DEFAULT 0 |
| `locked_until` | TIMESTAMPTZ | NULL |
| `created_at` / `updated_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() |

Role を enum 型ではなく CHECK 付き TEXT にするのは、PG の enum への値追加が Migration で扱いにくいため（将来 `operator` 等を追加する余地を残す）。

### E-2. user_sessions

Cookie セッション方式（I-1 で採用理由を述べる）のための実体。

| 列 | 型 | 制約 |
|---|---|---|
| `id` | UUID | PK DEFAULT `gen_random_uuid()` |
| `user_id` | BIGINT | NOT NULL, FK → `users.id` ON DELETE CASCADE |
| `token_hash` | TEXT | NOT NULL, UNIQUE — Cookie 値の SHA-256。**平文は保存しない** |
| `expires_at` | TIMESTAMPTZ | NOT NULL |
| `revoked_at` | TIMESTAMPTZ | NULL |
| `user_agent` | TEXT | NULL |
| `ip_address` | INET | NULL |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() |

```
INDEX ix_sessions_user (user_id)
INDEX ix_sessions_expiry (expires_at) WHERE revoked_at IS NULL
```

### E-3. projects / datasets

#### projects

| 列 | 型 | 制約 |
|---|---|---|
| `id` | BIGINT | PK, IDENTITY |
| `name` | TEXT | NOT NULL, UNIQUE |
| `description` | TEXT | NULL |
| `created_by` | BIGINT | NULL, FK → `users.id` ON DELETE SET NULL |
| `created_at` / `updated_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() |

#### datasets

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `id` | BIGINT | PK, IDENTITY | |
| `project_id` | BIGINT | NOT NULL, FK → `projects.id` ON DELETE RESTRICT | Project 削除は Dataset ごと消さない |
| `name` | TEXT | NOT NULL | `UNIQUE(project_id, name)` |
| `description` | TEXT | NULL | |
| `source_type` | TEXT | NOT NULL, CHECK `IN ('upload','url','repository','copy')` | `copy` は他 Dataset の複製（E-11） |
| `copied_from_dataset_id` | BIGINT | FK → datasets SET NULL | 複製元。元を消しても複製は残る |
| `source_url` | TEXT | NULL | |
| `source_repository_id` | TEXT | NULL | Repository Adapter 用 |
| `status` | TEXT | NOT NULL, CHECK `IN ('created','importing','ready','validation_error','editing','archived','import_failed')` | |
| `imported_at` | TIMESTAMPTZ | NULL | |
| `feed_start_date` | DATE | NULL | Import 時に導出 |
| `feed_end_date` | DATE | NULL | |
| `original_filename` | TEXT | NULL | |
| `original_file_path` | TEXT | NULL | file-store 内の相対パス |
| `original_file_size` | BIGINT | NULL | |
| `original_file_sha256` | TEXT | NULL | 同一フィード再取得の検出に使う |
| `is_readonly` | BOOLEAN | NOT NULL DEFAULT false | ERROR ありでも閲覧可にするためのフラグ（要件12） |
| `gtfs_jp_version` | TEXT | NULL, CHECK `IN ('jp_1','jp_2','jp_3','jp_4','international','unknown')` | **Import 時に判定した取り込み元の版**（A-5-0）。`jp_parent_route_id` の意味解釈と Round Trip の基準になる |
| `validation_profile` | TEXT | NULL, CHECK `IN ('gtfs_jp_4','gtfs_jp_3','international')` | 版混在のため**これが主たる制御**（A-5-6）。NULL なら `gtfs_jp_version` から導出 |
| `export_target_spec` | TEXT | NULL, CHECK `IN ('gtfs_jp_4','gtfs_jp_3','as_imported')` | NULL なら `app_settings.export.target_spec` に従う |
| `has_passthrough_extensions` | BOOLEAN | NOT NULL DEFAULT false | Tier D のファイル（Flex 等）を含むか。Export 警告と Validation の `FLEX_NOT_VALIDATED` の根拠（D-13） |
| `latest_validation_run_id` | BIGINT | NULL, FK → `validation_runs.id` ON DELETE SET NULL | |
| `row_counts` | JSONB | NOT NULL DEFAULT `'{}'` | テーブル別行数キャッシュ（一覧の総件数表示用） |
| `version` | INTEGER | NOT NULL DEFAULT 1 | |
| `created_by` / `updated_by` | BIGINT | NULL, FK → `users.id` | |
| `created_at` / `updated_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

```
UNIQUE (project_id, name)
INDEX ix_datasets_project_status (project_id, status)
```

**status 遷移**

```mermaid
stateDiagram-v2
  [*] --> created
  created --> importing: Import 開始
  importing --> ready: ERROR なし
  importing --> validation_error: ERROR あり（閲覧可・編集は要件次第）
  importing --> import_failed: Parse不能 / 安全性違反
  ready --> editing: 最初の編集
  validation_error --> editing: 修正編集
  editing --> ready: 再Validation で ERROR 0
  editing --> validation_error: 再Validation で ERROR あり
  ready --> archived
  validation_error --> archived
  archived --> ready: 復帰
  import_failed --> [*]: 削除
```

`row_counts` をキャッシュするのは、`stop_times` の `COUNT(*)` が数百万行で数百 ms〜秒かかり、ページネーション UI の総件数表示で毎回実行できないためである。編集で増減した分は Service が差分更新し、Validation 実行時に正確な値へ再同期する。

### E-4. dataset_files

**Round Trip（要件28）の鍵となるテーブル。** Import 時の「どのファイルが存在し、各ファイルの列がどの順で並んでいたか」を記録し、Export で復元する。

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `id` | BIGINT | PK, IDENTITY | |
| `dataset_id` | BIGINT | NOT NULL, FK ON DELETE CASCADE | |
| `filename` | TEXT | NOT NULL | `stops.txt` 等 |
| `present` | BOOLEAN | NOT NULL | 元 ZIP に存在したか |
| `recognized` | BOOLEAN | NOT NULL | `gtfs/spec/` に定義があるか |
| `header_columns` | TEXT[] | NOT NULL DEFAULT `'{}'` | **元の列順そのまま** |
| `unknown_columns` | TEXT[] | NOT NULL DEFAULT `'{}'` | `extra_fields` に入った列 |
| `row_count` | INTEGER | NULL | |
| `byte_size` | BIGINT | NULL | |
| `encoding` | TEXT | NULL | `utf-8` / `utf-8-sig` / 検出結果 |
| `newline` | TEXT | NULL | `LF` / `CRLF` |
| `sha256` | TEXT | NULL | |

```
UNIQUE (dataset_id, filename)
```

Export ロジック: `header_columns` を基準に列を並べ、`gtfs/spec/` の既知列は正規化列から、`unknown_columns` は `extra_fields` から値を取る。編集で新設された列や、元フィードにない必須列は末尾に追加する。

### E-5. validation_runs / validation_issues

| 列 | 型 | 制約 |
|---|---|---|
**validation_runs**| | |
| `id` | BIGINT | PK, IDENTITY |
| `dataset_id` | BIGINT | NOT NULL, FK ON DELETE CASCADE |
| `trigger` | TEXT | NOT NULL, CHECK `IN ('import','manual','pre_export','pre_diff_apply')` |
| `job_id` | BIGINT | NULL, FK → `jobs.id` ON DELETE SET NULL |
| `started_at` / `finished_at` | TIMESTAMPTZ | |
| `error_count` / `warning_count` / `info_count` | INTEGER | NOT NULL DEFAULT 0 |
| `validator_version` | TEXT | NOT NULL | ルールセット版。過去結果の解釈に必要 |
| `external_validator` | TEXT | NULL | 将来の外部 Validator 名（要件12） |
| `created_by` | BIGINT | NULL, FK → `users.id` |

| 列 | 型 | 制約 |
|---|---|---|
**validation_issues**| | |
| `id` | BIGINT | PK, IDENTITY |
| `run_id` | BIGINT | NOT NULL, FK → `validation_runs.id` ON DELETE CASCADE |
| `dataset_id` | BIGINT | NOT NULL, FK ON DELETE CASCADE |
| `severity` | TEXT | NOT NULL, CHECK `IN ('ERROR','WARNING','INFO')` |
| `code` | TEXT | NOT NULL | 例: `MISSING_REQUIRED_FILE`, `UNRESOLVED_ROUTE_ID` |
| `message` | TEXT | NOT NULL | |
| `entity_table` | TEXT | NULL | `trips` 等 |
| `entity_pk` | BIGINT | NULL | **要件42 の「該当 Entity へ移動」を支える** |
| `entity_gtfs_id` | TEXT | NULL | |
| `filename` | TEXT | NULL | |
| `line_number` | INTEGER | NULL | Import 由来の場合 |
| `column_name` | TEXT | NULL | |
| `context` | JSONB | NOT NULL DEFAULT `'{}'` | 追加情報 |

```
INDEX ix_issues_run_sev (run_id, severity)
INDEX ix_issues_entity  (dataset_id, entity_table, entity_pk)
```

`entity_pk` を持つことで Validation 一覧から該当行の編集画面へ直接遷移できる。ID 文字列だけでは壊れたフィード（ID 重複）で行を特定できない。

**同一 code の大量発生対策**: 1 run × 1 code あたりの保存上限（既定 1,000件）を設け、超過分は保存せず `validation_runs` に truncated フラグと総数を記録する。数百万行の全行に同じ ERROR が立つフィードで DB を溢れさせない。

### E-6. jobs

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `id` | BIGINT | PK, IDENTITY | |
| `type` | TEXT | NOT NULL | B-5 の Job 種別 |
| `status` | TEXT | NOT NULL, CHECK `IN ('queued','running','completed','failed','canceled')` | |
| `dataset_id` | BIGINT | NULL, FK ON DELETE CASCADE | |
| `project_id` | BIGINT | NULL, FK ON DELETE CASCADE | |
| `params` | JSONB | NOT NULL DEFAULT `'{}'` | **秘密情報を入れない**（I-5） |
| `progress` | SMALLINT | NOT NULL DEFAULT 0, CHECK `BETWEEN 0 AND 100` | |
| `step` | TEXT | NULL | 「stop_times を投入中 (1,240,000 行)」等 |
| `result` | JSONB | NULL | 生成物参照・件数など |
| `error_code` | TEXT | NULL | 統一エラーコード |
| `error_message` | TEXT | NULL | **ユーザー向け文言のみ。Stack Trace を入れない**（要件38） |
| `celery_task_id` | TEXT | NULL | |
| `queued_at` / `started_at` / `finished_at` | TIMESTAMPTZ | | |
| `created_by` | BIGINT | NULL, FK → `users.id` | |

```
INDEX ix_jobs_dataset_created (dataset_id, queued_at DESC)
INDEX ix_jobs_status (status) WHERE status IN ('queued','running')
```

### E-7. audit_logs

要件26。**通常ユーザーが編集できない**ことを DB レベルで担保する。

| 列 | 型 | 制約 |
|---|---|---|
| `id` | BIGINT | PK, IDENTITY |
| `user_id` | BIGINT | NULL, FK → `users.id` ON DELETE SET NULL |
| `dataset_id` | BIGINT | NULL, FK → `datasets.id` **ON DELETE SET NULL** |
| `project_id` | BIGINT | NULL, FK ON DELETE SET NULL |
| `action` | TEXT | NOT NULL, CHECK `IN ('CREATE','UPDATE','DELETE','IMPORT','EXPORT','COPY_TRIP','TIME_SHIFT','GENERATE_SHAPE','APPLY_DIFF','LOGIN','PERMISSION_CHANGE')` |
| `entity_type` | TEXT | NULL |
| `entity_id` | BIGINT | NULL |
| `entity_gtfs_id` | TEXT | NULL |
| `before_data` | JSONB | NULL |
| `after_data` | JSONB | NULL |
| `request_id` | TEXT | NULL | アプリログとの突合 |
| `ip_address` | INET | NULL |
| `created_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() |

```
INDEX ix_audit_dataset_created (dataset_id, created_at DESC)
INDEX ix_audit_user_created    (user_id, created_at DESC)
INDEX ix_audit_entity          (entity_type, entity_id)
```

**Dataset 削除時に `SET NULL`**（CASCADE ではない）にするのが要点である。「誰がいつ Dataset を削除したか」の記録が Dataset 削除で消えては監査の意味がない。そのため `dataset_name_snapshot TEXT` も持ち、削除後も対象名が読める。

**改変防止**: アプリ用 DB ロールに `audit_logs` の UPDATE / DELETE 権限を与えず、INSERT / SELECT のみ許可する。保持期間経過分の削除は別の管理ロール（バッチ用）で行う。

**大量化対策**: 一括編集で行数が伸びるため、`created_at` による月次 RANGE パーティションを Milestone 9 で導入予定とする（MVP は単一テーブル）。

### E-8. diff_sets / diff_entries

要件25。Dataset / Table / Record の3粒度を表現する。

| 列 | 型 | 制約 |
|---|---|---|
**diff_sets**| | |
| `id` | BIGINT | PK, IDENTITY |
| `name` | TEXT | NOT NULL |
| `description` | TEXT | NULL |
| `source_dataset_id` | BIGINT | NULL, FK ON DELETE SET NULL |
| `base_dataset_sha256` | TEXT | NULL | 適用前の妥当性確認用 |
| `status` | TEXT | NOT NULL, CHECK `IN ('open','exported','applied','failed')` |
| `entry_count` | INTEGER | NOT NULL DEFAULT 0 |
| `format_version` | TEXT | NOT NULL DEFAULT `'1.0'` |
| `created_by` / `created_at` / `updated_at` | | |

| 列 | 型 | 制約 |
|---|---|---|
**diff_entries**| | |
| `id` | BIGINT | PK, IDENTITY |
| `diff_set_id` | BIGINT | NOT NULL, FK ON DELETE CASCADE |
| `seq` | INTEGER | NOT NULL — 適用順 |
| `table_name` | TEXT | NOT NULL |
| `operation` | TEXT | NOT NULL, CHECK `IN ('INSERT','UPDATE','DELETE')` |
| `record_key` | JSONB | NOT NULL | **GTFS の自然キー**（例: `{"trip_id":"T1"}`, `{"trip_id":"T1","stop_sequence":3}`） |
| `before_data` | JSONB | NULL |
| `after_data` | JSONB | NULL |
| `applied_at` | TIMESTAMPTZ | NULL |
| `apply_error` | TEXT | NULL |

```
UNIQUE (diff_set_id, seq)
INDEX ix_diff_entries_table (diff_set_id, table_name)
```

**`record_key` を内部 PK ではなく GTFS 自然キーで持つ**のが重要な判断である。Diff は別 Dataset・別インスタンスへ適用されうる（要件25「JSON として Export / Import できる構造」）ため、内部 PK では意味を持たない。適用時に自然キーから内部 PK を解決し、解決不能なら該当 entry を失敗として記録する。適用後は必ず Validation を実行する（要件25 末尾）。

### E-9. app_settings

要件31・40 の「ハードコードしない」「設定可能にする」に対応。`.env` を既定値、DB を実行時上書きとする2段構成。

| 列 | 型 | 制約 |
|---|---|---|
| `key` | TEXT | PK |
| `value` | JSONB | NOT NULL |
| `description` | TEXT | NULL |
| `updated_by` | BIGINT | NULL, FK → `users.id` |
| `updated_at` | TIMESTAMPTZ | NOT NULL DEFAULT now() |

初期キー:

| key | 既定 | 意味 |
|---|---|---|
| `export.block_on_error` | `false` | ERROR 時に Export を禁止するか（要件12） |
| `export.target_spec` | `"gtfs_jp_4"` | 出力する仕様の版。`gtfs_jp_3` / `as_imported` も選べる（A-5-3） |
| `validation.profile` | `"gtfs_jp_4"` | Validation プロファイル（A-5-5） |
| `validation.max_issues_per_code` | `1000` | E-5 の上限 |
| `realtime.retention_days` | `7` | RT 履歴保持日数（要件31） |
| `realtime.store_raw_payload` | `false` | 生 protobuf を保存するか |
| `dataset.delete_original_zip_on_delete` | `false` | Dataset 削除時に原本 ZIP を即削除するか（要件40） |
| `shape.simplify_tolerance_m` | `1.0` | 経路探索結果の簡略化許容誤差 |
| `shape.max_points` | `10000` | 1 Shape の点数上限 |
| `routing.engine` | `"valhalla"` | `valhalla` / `osrm` / `graphhopper` / `none`（H-1） |
| `routing.costing` | `"bus"` | エンジン側のプロファイル名。`none` 以外で必須 |

### E-10. Application 側 ER 図

```mermaid
erDiagram
  users ||--o{ user_sessions : ""
  users ||--o{ projects : "created_by"
  users ||--o{ audit_logs : ""
  projects ||--o{ datasets : ""
  datasets ||--o{ dataset_files : ""
  datasets ||--o{ validation_runs : ""
  validation_runs ||--o{ validation_issues : ""
  datasets ||--o{ jobs : ""
  datasets ||--o{ audit_logs : "SET NULL"
  datasets ||--o{ diff_sets : "source"
  diff_sets ||--o{ diff_entries : ""
  datasets ||--o{ realtime_feeds : "related_dataset"
  realtime_feeds ||--o{ realtime_snapshots : ""
  realtime_snapshots ||--o{ realtime_trip_updates : ""
  realtime_snapshots ||--o{ realtime_stop_time_updates : ""
  realtime_snapshots ||--o{ realtime_vehicle_positions : ""
  realtime_snapshots ||--o{ realtime_alerts : ""
```

---

## F. GTFS Realtime Architecture

### F-1. テーブル設計

#### realtime_feeds

| 列 | 型 | 制約 | 備考 |
|---|---|---|---|
| `id` | BIGINT | PK, IDENTITY | |
| `name` | TEXT | NOT NULL, UNIQUE | |
| `feed_url` | TEXT | NOT NULL | |
| `feed_kind` | TEXT | NOT NULL, CHECK `IN ('trip_updates','vehicle_positions','alerts','combined')` | 1 URL に複数種別が混在する実装があるため `combined` を用意 |
| `related_dataset_id` | BIGINT | NULL, FK → `datasets.id` ON DELETE SET NULL | 照合先 |
| `polling_interval_sec` | INTEGER | NOT NULL DEFAULT 30, CHECK `BETWEEN 5 AND 86400` | |
| `enabled` | BOOLEAN | NOT NULL DEFAULT true | |
| `auth_header_name` | TEXT | NULL | API キーを要求する Feed 用 |
| `auth_secret_ref` | TEXT | NULL | **値そのものは保存しない。**環境変数キー名のみ |
| `timezone` | TEXT | NOT NULL DEFAULT `'Asia/Tokyo'` | `start_date` 解釈用 |
| `last_polled_at` | TIMESTAMPTZ | NULL | |
| `last_success_at` | TIMESTAMPTZ | NULL | |
| `last_error` | TEXT | NULL | |
| `consecutive_failures` | INTEGER | NOT NULL DEFAULT 0 | 指数バックオフ用 |
| `version` | INTEGER | NOT NULL DEFAULT 1 | |

#### realtime_snapshots

1回の取得＝1スナップショット。

| 列 | 型 | 制約 |
|---|---|---|
| `id` | BIGINT | PK, IDENTITY |
| `feed_id` | BIGINT | NOT NULL, FK ON DELETE CASCADE |
| `fetched_at` | TIMESTAMPTZ | NOT NULL |
| `header_timestamp` | TIMESTAMPTZ | NULL — feed header の timestamp |
| `gtfs_realtime_version` | TEXT | NULL |
| `incrementality` | SMALLINT | NULL |
| `http_status` | SMALLINT | NULL |
| `byte_size` | INTEGER | NULL |
| `payload_sha256` | TEXT | NULL |
| `entity_count` | INTEGER | NOT NULL DEFAULT 0 |
| `matched_count` / `unmatched_count` | INTEGER | NOT NULL DEFAULT 0 |
| `raw_payload_path` | TEXT | NULL — `store_raw_payload` が true のときのみ |
| `parse_error` | TEXT | NULL |

```
INDEX ix_rt_snapshots_feed_time (feed_id, fetched_at DESC)
INDEX ix_rt_snapshots_purge (fetched_at)
```

`payload_sha256` が直前と一致する場合は**エンティティを保存せずスナップショットのみ記録**する。更新のない Feed を 30秒毎に取得しても DB が線形に膨らまない。

#### realtime_trip_updates / realtime_stop_time_updates

| 列（trip_updates） | 型 | 備考 |
|---|---|---|
| `id` | BIGINT PK | |
| `snapshot_id` | BIGINT NOT NULL FK CASCADE | |
| `feed_id` | BIGINT NOT NULL | 検索用の非正規化 |
| `entity_id` | TEXT | pb の entity.id |
| `trip_id` | TEXT NULL | descriptor 生値 |
| `route_id` | TEXT NULL | |
| `direction_id` | SMALLINT NULL | |
| `start_date` | DATE NULL | |
| `start_time` | INTEGER NULL | 秒正規化 |
| `schedule_relationship` | SMALLINT NULL | |
| `vehicle_id` / `vehicle_label` | TEXT NULL | |
| `feed_timestamp` | TIMESTAMPTZ NULL | |
| `delay_sec` | INTEGER NULL | |
| **`matched_trip_pk`** | BIGINT NULL FK → `trips.pk` **ON DELETE SET NULL** | |
| **`matched_route_pk`** | BIGINT NULL FK → `routes.pk` ON DELETE SET NULL | |
| **`match_status`** | TEXT NOT NULL CHECK `IN ('matched','matched_by_descriptor','unmatched_trip','ambiguous','no_dataset','added_trip')` | |
| `extra` | JSONB | 標準化しきれないフィールド |

`realtime_stop_time_updates` は `trip_update_id` に紐づく子行で、`stop_sequence`, `stop_id`, `matched_stop_pk`, `arrival_time`(TIMESTAMPTZ), `arrival_delay`, `departure_time`, `departure_delay`, `schedule_relationship`, `match_status` を持つ。

#### realtime_vehicle_positions

`snapshot_id`, `feed_id`, `entity_id`, `vehicle_id`, `vehicle_label`, `license_plate`, trip descriptor 群, `lat`, `lon`, **`geom geometry(Point,4326) GENERATED`**, `bearing`, `odometer`, `speed`, `current_stop_sequence`, `current_status`, `congestion_level`, `occupancy_status`, `feed_timestamp`, `matched_trip_pk`, `matched_route_pk`, `matched_stop_pk`, `match_status`。

```
INDEX ix_rt_vp_snapshot (snapshot_id)
INDEX ix_rt_vp_geom USING GIST (geom)
INDEX ix_rt_vp_feed_time (feed_id, feed_timestamp DESC)
INDEX ix_rt_vp_trip (matched_trip_pk) WHERE matched_trip_pk IS NOT NULL
```

#### realtime_alerts

`snapshot_id`, `feed_id`, `entity_id`, `cause`, `effect`, `header_text` JSONB（言語別）, `description_text` JSONB, `tts_header_text`, `url` JSONB, `severity_level`, `active_periods` JSONB（開始終了の配列）, `informed_entities` JSONB（生の informed_entity 群）, および解決済み参照の子テーブル `realtime_alert_targets`（`alert_id`, `target_kind`, raw ids, `matched_*_pk`, `match_status`）。

Alert は「1件が複数の trip / route / stop に影響する」ため、多対多を子テーブルで表現しないと「この Stop に関わる Alert」を引けない。

#### realtime_vehicle_latest

地図表示用の最新状態テーブル（1 vehicle 1行、UPSERT）。

```
PRIMARY KEY (feed_id, vehicle_key)
```

履歴テーブルを `DISTINCT ON` で毎回舐めると、7日分蓄積後に地図の初期描画が遅くなる。最新状態を別テーブルに持つことで `GET /api/realtime/vehicles?bbox=` が常に一定コストになる。

### F-2. Static との関連付けアルゴリズム

```mermaid
flowchart TD
  A["RT Entity"] --> B{"feed.related_dataset_id<br/>あり?"}
  B -->|なし| NO["match_status = no_dataset"]
  B -->|あり| C{"trip_id で<br/>trips に一致?"}
  C -->|1件| M1["matched<br/>matched_trip_pk 設定"]
  C -->|複数| AMB["ambiguous<br/>最初の1件を採用しWARNログ"]
  C -->|0件| D{"schedule_relationship<br/>= ADDED?"}
  D -->|Yes| ADD["added_trip<br/>（正常な未登録便）"]
  D -->|No| E{"route_id + direction_id<br/>+ start_time で推定可?"}
  E -->|1件| M2["matched_by_descriptor"]
  E -->|それ以外| UN["unmatched_trip"]

  M1 --> S["stop_id → stops 照合<br/>（独立に実施）"]
  M2 --> S
  UN --> S
  ADD --> S
```

**重要な性質**: どの分岐も**例外を投げず**、`match_status` という第一級のデータとして記録する（要件32）。UI は `match_status` でフィルタでき、「照合率」を Feed の健全性指標として表示できる。

`matched_*_pk` を FK かつ `ON DELETE SET NULL` にする意図: Static の Trip が削除されたら関連は自動的に切れるが、RT の観測記録自体は「trip_id はこう来ていた」という事実として残る。

**照合の実行タイミング**: 取り込み時（同期的に1回）。Dataset が後から差し替わった場合の再照合は `POST /api/realtime/feeds/{id}/rematch` で明示的に行う。取得ごとに全履歴を再照合するのは非現実的。

### F-3. 保持期間の運用

`RT_PURGE` Job を1日1回実行し、`realtime_snapshots.fetched_at < now() - app_settings['realtime.retention_days']` を削除する。子テーブルは FK CASCADE で連動する。`raw_payload_path` があればファイルも削除する。

削除量が大きくなるため、1回あたりの削除上限（既定 50,000 スナップショット）を設けてバッチ分割し、長時間ロックを避ける。

---

## G. Import / Export Flow

### G-1. Import シーケンス

```mermaid
sequenceDiagram
  autonumber
  participant U as User
  participant A as FastAPI
  participant F as file-store
  participant W as Worker
  participant D as Postgres

  U->>A: POST /datasets/{id}/import (multipart)
  A->>A: 権限確認 / Content-Length 検証
  A->>F: ストリーミング保存（上限超過で即中断）
  A->>A: ZIP magic (PK\x03\x04) 検査
  A->>D: dataset.status=importing / jobs INSERT
  A-->>U: 202 {job_id}

  W->>F: ZIP を開く
  W->>W: 各エントリ検証（パス/種別/展開サイズ/圧縮比/件数）
  W->>D: dataset_files 記録（present/header/encoding/newline）
  W->>W: 仕様版の判定（JP拡張ファイル/列の有無から jp_1..jp_4 を推定）
  W->>D: dataset.gtfs_jp_version

  Note over W,D: Phase A — text ID のまま投入
  loop 依存順: agency→stops→routes→services→shapes→trips→stop_times<br/>→fares→translations→pathways→JP拡張→(FaresV2)
    W->>W: CSV ストリーミング読み（BOM/quote/NULL相当/時刻正規化）
    W->>D: COPY FROM STDIN → staging_*
  end
  W->>D: Tier D ファイル（Flex 等）は dataset_files に記録のみ<br/>has_passthrough_extensions = true

  Note over W,D: Phase B — 参照解決
  W->>D: 親の (dataset_id, gtfs_id)→pk を一時表に構築
  W->>D: INSERT ... SELECT で本表へ（FK 解決 / 未解決は raw_* に退避）
  W->>D: shapes.geom 生成 / point_count / total_distance
  W->>D: row_counts 更新

  Note over W,D: Validation
  W->>D: validation_runs / validation_issues
  W->>D: dataset.status = ready | validation_error
  W->>D: audit_logs (IMPORT)
  W->>D: jobs status=completed
```

**staging テーブルを使う理由。** COPY は制約違反で全体が失敗する。GTFS の実フィードには重複 ID・不正値が日常的に含まれるため、制約の緩い staging（全列 TEXT）へまず投入し、そこから本表へ `INSERT ... SELECT` する。これにより:

- 不正行を**行単位で**除外・記録できる（1行の不正で Import 全体が失敗しない）
- 参照解決を SQL の集合演算で一括実行できる（Python ループで数百万回引くより桁違いに速い）
- 「壊れたフィードも読み取り専用で確認可能」（要件12）を実現できる

staging はセッション一時表（`CREATE TEMP TABLE`）ではなく `UNLOGGED TABLE` を Job 単位の名前で作り、完了時に DROP する（Worker のコネクション再利用に依存しないため）。

**仕様版の判定ロジック**（`datasets.gtfs_jp_version`）

| 判定 | 条件 |
|---|---|
| `jp_1` / `jp_2` | `routes_jp.txt` が存在する |
| `jp_3` | `pattern_jp.txt` が存在する、または `jp_pattern_id` 列が `trips.txt` にあり `routes_jp.txt` がない |
| `jp_4` | JP 拡張ファイルがなく、`translations.txt` + `fare_attributes.txt` が存在する |
| `international` | `translations.txt` も `fare_attributes.txt` もなく、JP 拡張列も一切ない |
| `unknown` | 上記で決まらない |

判定は**推定であり断定ではない**ため、Dataset Detail 画面で表示し、利用者が手動で上書きできるようにする。判定結果は Validation プロファイルの既定値と `jp_parent_route_id` の解釈警告（`JP_PARENT_ROUTE_ID_SEMANTICS`）にのみ影響し、データそのものの変換には使わない。

### G-2. GTFS 値の正規化規則

| 入力 | 内部表現 | Export 出力 |
|---|---|---|
| `""`（空文字） | NULL | `""` |
| `"  "`（空白のみ） | NULL（trim 後空） | `""` |
| `"25:30:00"` | `91800` | `"25:30:00"` |
| `"7:05"` | `25500` | `"07:05:00"` |
| `"20260401"` | `DATE '2026-04-01'` | `"20260401"` |
| `"0"` / `"1"` | SMALLINT | `"0"` / `"1"` |
| BOM 付き先頭列名 | BOM 除去後の列名 | BOM なし |
| CRLF | LF（内部） | **CRLF**（GTFS 推奨に合わせる） |
| 未知列 `foo` | `extra_fields->>'foo'` | 元の位置に `foo` |

`arrival_time` が空で `departure_time` のみある等の片側欠落はそのまま保持する（勝手に補完しない — 要件51-4）。

### G-3. Export シーケンス

```mermaid
sequenceDiagram
  autonumber
  participant U as User
  participant A as FastAPI
  participant W as Worker
  participant D as Postgres
  participant F as file-store

  U->>A: POST /datasets/{id}/export
  A->>D: jobs INSERT (type=EXPORT)
  A-->>U: 202 {job_id}

  W->>D: Validation 実行（trigger=pre_export）
  alt ERROR あり かつ export.block_on_error = true
    W->>D: jobs failed (code=GTFS_VALIDATION_ERROR)
  else
    W->>W: export_target_spec を決定（gtfs_jp_4 / gtfs_jp_3 / as_imported）
    W->>F: ZipFile を一時ファイルへオープン
    loop 出力対象ファイル（target_spec と dataset_files から決定）
      W->>D: サーバサイドカーソルで SELECT（JOIN で GTFS ID 復元）
      W->>F: 行を逐次 CSV 書き出し（列順は header_columns）
    end
    W->>F: 未知の recognized=false ファイルを原本 ZIP からコピー
    W->>F: 成果物を確定（sha256 記録）
    W->>D: jobs completed {export_path, sha256, size}
    W->>D: audit_logs (EXPORT)
  end
  U->>A: GET /jobs/{id} → GET /datasets/{id}/exports/{export_id}/download
  A-->>U: StreamingResponse (ZIP)
```

**ERROR があっても既定では Export する**（`export.block_on_error = false`）。ただしレスポンスと UI に警告を明示し、`jobs.result` に ERROR 件数を残す。「壊れているが手元で直したい」という実運用を塞がないためで、禁止したい組織は設定で切り替えられる（要件12）。

**出力対象ファイルの決定**

| `target_spec` | JP 旧版拡張ファイル | Fares V2 / Flex | 用途 |
|---|---|---|---|
| `gtfs_jp_4`（既定） | 出力しない | データがあれば出力 | 提出用・第4.0版準拠 |
| `gtfs_jp_3` | 出力する | 出力しない | 第3版のまま運用している連携先へ渡す場合 |
| `as_imported` | 取り込み時にあったものを出力 | 同左 | **Round Trip Test の判定モード** |

`gtfs_jp_4` で出力する際、旧版データ由来の `jp_agency_info` / `jp_offices` / `jp_route_info` / `jp_patterns` は**破棄されるのではなく DB に残り続ける**。`target_spec` を変えれば再度出力できる。DB を情報の器、Export をその射影として扱うことで、版の選択が非可逆にならない。

### G-4. Round Trip Test の判定方法

要件28 の「意味的に同等」を機械判定可能な定義に落とす。

```
normalize(feed) = {
  ファイル集合（空ファイルは無視）
  各ファイル: 列名の集合
  各ファイル: 行を GTFS 自然キーでソートした列挙
  各値: G-2 の正規化規則を適用
}
assert normalize(original) == normalize(exported)
```

差異を許容する項目（テストで明示的に除外し、理由をコード内に記す）:

| 項目 | 理由 |
|---|---|
| 行順 | GTFS は行順に意味を持たない（`stop_sequence` が順序を担う） |
| 列順 | `dataset_files` で復元するが、判定は集合比較 |
| 時刻の桁揃え | `7:05` → `07:05:00` は同一時刻 |
| 数値の表記 | `1.0` / `1` / `1.00` は同値。float 比較は相対誤差 1e-9 |
| 空文字 vs 列自体の欠落 | 意味は同じ「値なし」 |
| **原本の完全重複行** | DB の一意制約で 1 行になる（`translations` に実例。同じ翻訳を 2 行持っても情報は増えない）。実フィードで 2,474 行 → 2,473 行を確認 |
| BOM / 改行 | 意味を持たない |

**Round Trip は `target_spec = as_imported` で判定する。** 既定の `gtfs_jp_4` は旧版 JP ファイルを意図的に落とすため、第2版データの Round Trip は原理的に一致しない。「版を変換する Export」と「同一性を保つ Export」を別モードとして分けることで、要件28 の要求と GTFS-JP 4.0 への正規化を両立させる。

テストフィード:

| fixture | 目的 |
|---|---|
| `mini_feed_jp4/` | 第4.0版準拠の最小フィード。24時間超時刻・未知列・BOM・CRLF・parent_station・shape・`translations`(ja-Hrkt/en) を含む |
| `mini_feed_jp2/` | 第2版形式（`agency_jp.txt` / `routes_jp.txt` / `office_jp.txt` + `jp_parent_route_id`） |
| `mini_feed_jp3/` | 第3版形式（`pattern_jp.txt` + `jp_pattern_id`） |
| `mini_feed_passthrough/` | Flex 3 CSV + `locations.geojson` + `stop_times.txt` に Flex 列を含む。**Tier D の通過保証**（原本同梱と `extra_fields` 往復）を検証する |
| 実フィード（複数版） | 手元の実データ。**版が混在するため jp_2 / jp_3 / jp_4 それぞれ 1 本以上**。サイズの大きいものは CI スキップ可能なマーカー付き |

Tier D の Round Trip テストは Tier A/B と判定基準が異なる。**原本のバイト列がそのまま Export に現れること**（同梱）と、`stop_times.txt` の Flex 列が元の位置・元の値で復元されることを検査する。正規化していないので値の意味比較は行わない。

---

## H. Shape / 経路探索 Architecture

### H-1. 経路探索エンジンの抽象化（Q6 の回答）

**OSRM 固定をやめ、`RoutingAdapter` を境界とする engine 非依存設計に変更する。** 要件21・22 が求めているのは「Stop 間の道路沿い形状を得ること」と「一般車ルーティングがバス専用道・構内道路で不適切になる問題への対処」であり、OSRM である必要はない。

```
RoutingAdapter (Protocol)
  route(waypoints, costing, options) -> RouteResult
  match(coordinates, costing)        -> MatchResult    # GPS/既存形状の道路スナップ
  nearest(coordinate, costing)       -> NearestResult
  capabilities()                     -> Capabilities

  ├── ValhallaAdapter      # 既定
  ├── OSRMAdapter          # 軽量・開発用／既存 OSRM がある場合
  ├── GraphHopperAdapter   # custom model で細かく重み付けしたい場合
  └── FakeAdapter          # テスト用（固定 geometry。外部依存なしでテスト可）
```

`RouteResult` は「座標列（lon, lat）+ 総距離 + 総所要 + 区間毎の距離 + 警告」の正規化済み DTO とし、`routing_service.py` は各エンジンの JSON 形を一切知らない（要件51-8）。

#### エンジン比較

| | Valhalla | OSRM | GraphHopper | pgRouting |
|---|---|---|---|---|
| バス用プロファイル | **`bus` costing を標準搭載** | 標準は car のみ（profile を Lua で自作） | custom model（JSON）で表現可 | 自前でコスト関数を書く |
| マップマッチング | ✅ `trace_route` | ✅ `/match` | ✅ | ✖ |
| Via Point | ✅ | ✅ | ✅ | ✅ |
| 特定道路の除外 | ✅ `exclude_locations` / `exclude_polygons` | ✖（グラフ再構築が必要） | ✅ custom model | ✅ |
| 応答速度 | 中 | **最速** | 中 | 遅い |
| 構築・運用 | タイル生成が必要。Docker 1 コンテナ | **最も簡単** | JVM。ヒープ 8GB〜 | PostGIS 内で完結（別サービス不要） |
| 日本データでの実用性 | Geofabrik の Japan 抽出でタイル生成可 | 同様 | 同様 | osm2pgrouting のインポートが重い |

#### 選定: 既定を Valhalla とする

理由は要件22 に直結している。

1. **`bus` costing が標準にある。** OSM の `psv` / `bus=yes` / `access=private` を考慮するため、一般車ルーティングよりバス経路として妥当な結果が出やすい。要件22 が挙げる「バス専用道路・構内道路で一般車 Routing 結果が不適切になる」問題を、エンジン選択の段階で軽減できる
2. **マップマッチング（`trace_route`）がある。** 「既に手で引いてある Shape を道路に沿わせ直す」「走行 GPS ログから Shape を作る」という、実務で頻出するのに要件に書かれていない操作を後から足せる
3. **特定区間の除外ができる。** Preview を見て「この道は通らない」と分かったとき、Via Point を打つ以外に `exclude_locations` という手段が取れる
4. **単一 Docker コンテナで自己完結する。** タイル生成は初回のみで、都道府県単位の OSM 抽出なら小さなサーバでも現実的

**OSRM も第一級の実装として残す。** 応答が最速で構築が最も簡単なため、開発時の既定や、既に社内に OSRM がある場合の選択肢として意味がある。`routing.engine` 設定で切り替える。

**`routing.engine = "none"` を明示的にサポートする。** エンジン未構成でも Shape の手動編集（要件20）は完全に機能すべきで、経路生成 UI だけを「未構成」として無効表示する。公開 API を黙って叩く実装は行わない。

#### capability による UI 制御

エンジンごとに機能差があるため、`GET /api/routing/capabilities` が以下を返し、フロントはこれを見てボタンの出し入れを行う。エンジンを差し替えても UI 側の分岐を書き換えずに済む。

```
{
  "engine": "valhalla",
  "configured": true,
  "costings": ["bus", "auto", "pedestrian"],
  "supports_map_matching": true,
  "supports_exclusions": true,
  "max_waypoints": 50
}
```

### H-2. Shape 生成フロー

```mermaid
sequenceDiagram
  autonumber
  participant U as User (Shape Editor)
  participant A as FastAPI
  participant R as routing_service
  participant O as RoutingAdapter
  participant S as shape_service
  participant D as Postgres

  U->>A: Trip / Shape を選択
  A->>D: stop_times → stops の座標列を取得
  A-->>U: Stops + 現在の Shape を地図表示

  U->>A: POST /routing/route {waypoints:[A, via..., B], costing}
  A->>R: route()
  R->>O: HTTP（timeout / retry / waypoint数上限）
  O-->>R: geometry (polyline6)
  R->>R: 座標列へ展開 → 簡略化(tolerance) → 点数上限チェック
  R-->>A: RouteCandidate {geojson, distance_m, duration_s, point_count}
  A-->>U: **200（DB 書き込みなし）**

  Note over U: Preview 必須（要件22）
  U->>U: 目視確認 / Via 追加 / 再ルーティング / 手動編集

  U->>A: PUT /datasets/{id}/shapes/{shape_id}/points<br/>{points, mode, recalc_dist, version}
  A->>S: replace_points()
  S->>D: 共有 Trip 数を確認
  alt 他 Trip と共有 かつ mode=new_shape
    S->>D: 新 shapes 行を作成し、対象 Trip のみ差し替え
  else mode=overwrite
    S->>D: 既存 shape_points を全置換
  end
  S->>D: sequence 再採番 / geom 再生成 / dist 再計算
  S->>D: audit_logs (GENERATE_SHAPE)
  A-->>U: 200 {shape_id, point_count, total_distance_m, shared_trip_count}
```

**「Preview は必ず DB を触らない」**を API 設計レベルで保証する（要件22）。`POST /api/routing/route` は読み取り専用エンドポイントで、Shape の保存は別の明示的な PUT でのみ起こる。これにより「経路探索の結果が無条件に確定する」経路がコード上存在しない。

**Shape 共有の警告**（要件16 の精神を Shape に適用）。1つの `shape_id` は複数 Trip から共有されるのが通常であり、Trip Editor から Shape を編集すると他の Trip にも波及する。API は `shared_trip_count` を返し、UI は 2以上なら確認ダイアログで `overwrite`（全 Trip に影響）と `new_shape`（この Trip 専用に複製）を選ばせる。既定は `new_shape`。

### H-3. 簡略化の方針

| 項目 | 方針 |
|---|---|
| アルゴリズム | Shapely の `simplify(tolerance, preserve_topology=True)`（Douglas-Peucker） |
| 許容誤差 | `shape.simplify_tolerance_m`（既定 1.0m）。度ではなくメートルで指定し、内部で緯度に応じた度へ換算する。Valhalla / OSRM は polyline6 で返すため元の解像度は十分細かい |
| 上限 | `shape.max_points`（既定 10,000）。超える場合は tolerance を段階的に上げ、経緯をレスポンスの `warnings` に含める |
| 保護 | 「過度な簡略化で道路形状を壊さない」（要件21）ため、tolerance の上限を 10m でクランプし、それでも点数上限に収まらない場合は**簡略化ではなくエラー**を返す（黙って形を崩さない） |

### H-4. shape_dist_traveled（要件23）

| 対象 | 方針 |
|---|---|
| `shapes.shape_dist_traveled` | **再計算する。** 累積測地距離 = `ST_Length(ST_MakeLine(点0..点i)::geography)`。単位は `shapes.dist_unit` に従う。元フィードが km だった Shape は km で書き戻し、GTFS 内の一貫性を保つ |
| 単位の推定 | Import 時に「最終点の値 ÷ 測地距離(m)」の比が 1 付近なら `m`、0.001 付近なら `km`、0.000621 付近なら `mi`、判定不能なら `unknown` として記録。`unknown` の Shape は再計算時にユーザーへ単位を選択させる |
| `stop_times.shape_dist_traveled` | **初期版では自動更新しない**（要件23）。既存値をそのまま保持する |
| 明示的な再計算 | `POST /datasets/{id}/trips/{trip_id}/recalc-stop-dist` を別エンドポイントとして用意。アルゴリズム（`ST_LineLocatePoint` で各 Stop を Shape 上に投影 → 単調増加を強制 → 累積距離）と「この Trip の N 行を書き換える」影響範囲を実行前にレスポンスで提示し、確認後に適用する |

Stop の Shape への投影は、ループ路線・折返しで**同一地点が複数回現れる**ため単純な最近傍では誤る。`stop_sequence` 順に「前の Stop の位置より先」という制約付きで探索する（単調性の強制）。この制約を明文化しておくことが要件23 の「アルゴリズムと影響範囲を明確化する」への回答である。

### H-5. Trip 複製 / 時刻シフトのロジック

**Trip Copy**（要件17）

```
1. version 検証（楽観ロック）
2. id_generator.next_trip_id(dataset_id, original_trip_id)
     → "{orig}_copy" → 衝突時 "_copy_2", "_copy_3", … （DB の UNIQUE で最終担保）
3. trips を1行 INSERT（route_pk / service_pk / shape_pk は共有）
4. stop_times を INSERT ... SELECT で一括複製（数百行でも1文）
5. frequencies があれば複製するか確認（既定: 複製する）
6. audit_logs (COPY_TRIP)
```

`id_generator.py` を独立 Service にし、ルール（接尾辞、連番、ゼロ埋め、日付付与など）を差し替え可能にする（要件17 末尾）。

**Time Shift**（要件18）

```
UPDATE stop_times
   SET arrival_time   = arrival_time   + :delta_sec,
       departure_time = departure_time + :delta_sec
 WHERE trip_pk = :trip_pk
```

- 秒整数なので 24:00 超は自然に維持される（`23:50 + 20min = 24:10` → `86400+600`）
- NULL は NULL のまま（`NULL + n = NULL`）
- 負シフトで負値になる場合は**適用前に検査して 422 で拒否**する（`CHECK >= 0` に到達させない。エラーメッセージに該当 stop_sequence を含める）
- `frequencies.start_time` / `end_time` も同 Trip にあれば併せてシフトするか確認する
- Trip 単位で1トランザクション。`trips.version` をインクリメントし、Audit に before/after のサマリ（対象行数・delta）を記録する

---

## I. Security

### I-1. 認証・セッション

**採用: HttpOnly Cookie セッション（不透明トークン + DB 実体）+ CSRF トークン。**

| 選択肢 | 評価 |
|---|---|
| localStorage の JWT | XSS 1件で恒久的にトークンを奪われる。失効もできない。**採用しない** |
| HttpOnly Cookie の JWT | XSS 耐性はあるが、失効に別途ブロックリストが必要 |
| **HttpOnly Cookie + DB セッション** | **採用。** JS から読めず、`user_sessions.revoked_at` で即時失効でき、管理画面から他端末をログアウトさせられる |

Cookie 属性: `HttpOnly; Secure; SameSite=Lax; Path=/`。`SameSite=Lax` は GET のクロスサイト送信を許すため、**状態変更は必ず POST/PUT/PATCH/DELETE**とし、加えて CSRF 対策を併用する。

**CSRF**: double-submit cookie 方式。ログイン時に `csrf_token`（`HttpOnly` なし）を発行し、変更系リクエストは `X-CSRF-Token` ヘッダに同値を付ける。サーバはヘッダと Cookie の一致を検証する。加えて `Origin` / `Sec-Fetch-Site` ヘッダを検証する。

DB には Cookie 値の**SHA-256 のみ**保存する（DB 漏洩でセッションを乗っ取られない）。

**パスワード**: Argon2id（`time_cost=3, memory_cost=64MiB, parallelism=4` を初期値、環境に応じて調整）。最小長 12 文字。ログイン失敗 5回で 15分ロック（`failed_login_count` / `locked_until`）。ユーザー名の存在有無を応答時間・メッセージで区別しない。

### I-2. 認可

| 操作 | admin | editor | viewer |
|---|---|---|---|
| ユーザー管理 | ✅ | ❌ | ❌ |
| Project 作成 / 削除 | ✅ | ❌ | ❌ |
| Dataset 作成 / 削除 | ✅ | ❌ | ❌ |
| Import | ✅ | ✅ | ❌ |
| Export | ✅ | ✅ | ❌ |
| GTFS 編集 | ✅ | ✅ | ❌ |
| Diff 適用 | ✅ | ✅ | ❌ |
| Realtime Feed 登録 / 編集 | ✅ | ✅ | ❌ |
| 閲覧全般 | ✅ | ✅ | ✅ |
| Audit Log 閲覧 | ✅ | ❌ | ❌ |
| app_settings 変更 | ✅ | ❌ | ❌ |

実装は FastAPI の依存性 `require_role("editor")` として1箇所に集約し、Router では宣言のみ行う。**権限チェックの単体テストを要件43 の Permission Test として全エンドポイントに対して自動生成的に書く**（新規エンドポイントの認可漏れを検出できる）。

Dataset が `is_readonly` または `status='archived'` の場合、editor でも編集系を 409 で拒否する。

### I-3. Upload（ZIP）対策

| 攻撃 | 対策 |
|---|---|
| ZIP Slip | 各エントリ名を検証: 絶対パス禁止、`..` セグメント禁止、ドライブレター禁止、NUL 禁止。展開先は使わず**`zipfile` からストリームで直接読む**（そもそもファイルシステムへ展開しない） |
| ZIP Bomb | 展開後合計サイズ上限（`GTFS_MAX_EXTRACTED_SIZE`、既定 2GB）、1エントリの圧縮比上限（既定 200:1）、エントリ数上限（`GTFS_MAX_ENTRIES`、既定 200）。**読み出しながら累積を監視**し超過で即中断（ヘッダの申告サイズを信用しない） |
| Upload サイズ | `GTFS_MAX_UPLOAD_SIZE`（既定 512MB）。`Content-Length` を先に検査し、さらに受信バイト数を実測して上限で切る |
| ネスト ZIP | GTFS に不要なので、ZIP 内の ZIP は展開しない（未知ファイルとして扱う） |
| 非通常エントリ | ディレクトリ以外の非ファイルエントリ（シンボリックリンク相当の外部属性）を拒否 |
| Content-Type 詐称 | `Content-Type` を信用せず、先頭バイトの `PK\x03\x04` と `zipfile.is_zipfile()` で判定 |
| 文字化けエントリ名 | エントリ名は UTF-8 / CP437 の両方で解釈を試み、GTFS ファイル名（ASCII）に一致するものを採用 |

**「展開しない」設計が本質的な対策である。** ZIP Slip はファイルシステムへ書き出すから起こるので、`zipfile.open(entry)` のストリームを CSV パーサへ直結し、一時ディレクトリへの展開工程自体を作らない。

### I-4. URL Import（SSRF）対策

```mermaid
flowchart TD
  A["URL 入力"] --> B{"scheme が http/https?"}
  B -->|No| X["拒否"]
  B -->|Yes| C{"ホストが拒否リスト?<br/>localhost / *.local / metadata.google.internal"}
  C -->|Yes| X
  C -->|No| D["DNS 解決（A/AAAA 全件）"]
  D --> E{"全 IP が公開レンジ?<br/>loopback/private/link-local/CGNAT<br/>169.254.169.254 / fd00::/8 を除外"}
  E -->|No| X
  E -->|Yes| F["解決済み IP へ接続<br/>Host ヘッダをピン留め<br/>（DNS Rebinding 対策）"]
  F --> G{"3xx?"}
  G -->|Yes| H{"リダイレクト回数 < 3?"}
  H -->|Yes| A
  H -->|No| X
  G -->|No| I["ストリーミング受信<br/>累積サイズ上限 / connect+read timeout"]
  I --> J["ZIP magic 検査 → I-3 の ZIP 検証へ"]
```

追加の措置:

- 拒否レンジは IPv4 / IPv6 の両方を明示列挙（`127.0.0.0/8`, `10/8`, `172.16/12`, `192.168/16`, `169.254/16`, `100.64/10`, `0.0.0.0/8`, `::1`, `fe80::/10`, `fc00::/7`, IPv4-mapped IPv6）
- タイムアウト: connect 5s / read 30s / 全体 `GTFS_DOWNLOAD_TIMEOUT`（既定 300s）
- ダウンロードサイズ上限は Upload と同じ値
- `Location` ヘッダの相対 URL も同じ検証パイプラインに戻す
- 検証をバイパスできる「内部専用モード」（社内 GTFS サーバを許可したい場合）は `GTFS_ALLOWED_PRIVATE_HOSTS` の**明示的な allowlist** のみで実現し、レンジ全開放のフラグは用意しない

### I-5. その他

| 項目 | 対策 |
|---|---|
| SQL Injection | SQLAlchemy のパラメータバインドを必須。動的 ORDER BY / フィルタ列は**許可列のホワイトリスト**（`gtfs/spec/` 由来）と照合してから組み立てる。文字列連結による WHERE 生成を禁止（レビュー観点） |
| XSS | React の既定エスケープに依拠。`dangerouslySetInnerHTML` を ESLint で禁止。GTFS の `stop_url` / `route_url` / Alert の `url` は**リンク化前に scheme を http/https に制限**（`javascript:` を弾く） |
| CSRF | I-1 のとおり double-submit + Origin 検証 |
| CORS | 同一オリジン配信（Caddy が SPA と `/api` を同一ホストで出す）を既定とし、`CORS_ALLOW_ORIGINS` は開発時のみ。`allow_credentials=True` と `allow_origins=["*"]` の併用は禁止 |
| Rate Limit | ログイン（IP + username で 5回/15分）、Import 起動（ユーザー毎 同時1件）、経路探索プロキシ（ユーザー毎 30req/min）に適用。Redis のカウンタで実装 |
| ログの秘密情報 | ロガーのフィルタで `Authorization` / `Cookie` / `X-CSRF-Token` / `password` / `token` / `secret` キーをマスク。`jobs.params` にも認証情報を入れず、`auth_secret_ref` のように**参照名のみ**保持（要件39） |
| エラー応答 | 統一形式（要件38）。`details` にはユーザーが対処可能な情報のみ。Stack Trace は Backend ログにのみ出し、`request_id` で突合する |
| ファイルパス | `original_file_path` / `raw_payload_path` は file-store ルート配下の相対パスのみ許可し、正規化後にルート配下か検証（Path Traversal 対策） |
| 依存関係 | `pip-audit` / `npm audit` を CI に入れる |
| Docker | 非 root ユーザーで実行、Postgres はホストにポート公開しない（開発 override でのみ公開） |

---

## J. Development Roadmap

### J-1. Milestone 一覧

| M | 名称 | 主要成果物 | 完了条件 | 依存 |
|---|---|---|---|---|
| **M0** | 足場 | docker-compose（postgres/redis/backend/frontend/worker/scheduler）、`.env.example`、Alembic 初期化、CI（lint / test）、README 初版 | `docker compose up --build` で全コンテナが healthy、`/api/health` が 200 | — |
| **M1** | 認証と土台 | users / user_sessions / projects、Argon2、Cookie セッション、CSRF、権限依存性、統一エラー、構造化ログ、Seed（admin + Sample Project） | ログイン→Project 作成→viewer で 403 を確認。Permission Test が green | M0 |
| **M2** | Static スキーマ | Tier A/B の全テーブル + `dataset_files` + JP 拡張カラム + JP 旧版テーブル（D-14）の Migration、SQLAlchemy モデル、`gtfs/spec/`（3プロファイル） | `alembic upgrade head` が空 DB / 既存 DB 双方で通る。モデル ↔ Migration の差分検査テストが green | M1 |
| **M3** | Import + JP Validation | 安全 ZIP 読み、SSRF 安全 fetch、Parser、版判定、staging + COPY、参照解決、**GTFS-JP 4.0 Validation プロファイル**、jobs、Audit(IMPORT) | `mini_feed_jp4` / `jp3` / `jp2` と実フィードを Import 成功。A-5-5 の全ルールにテストがある。100万行 stop_times が 60秒以内。攻撃 ZIP を全て拒否 | M2 |
| **M4** | 閲覧 API + Viewer | 一覧 API（Pagination / Sort / Filter / Search）、geo API（bbox）、React SPA 基盤、DataTable、Dataset Detail（**版表示**）、Validation 画面、Job 表示 | Route 一覧 → Trip 一覧 → stop_times がページングで表示。stop_times 全件取得 API が存在しないことをテストで保証 | M3 |
| **M5** | 地図 | Leaflet レイヤ（Stops / Shapes / Route / Trip）、Popup、Canvas renderer、clustering | Route 選択で Stops + Shape 表示。5,000 Stops で操作可能 | M4 |
| **M6** | 編集 + 読み仮名 | セル編集 API（楽観ロック 409）、参照整合性チェック + Cascade 選択、Trip Copy、Time Shift、Calendar 編集、Stop 位置編集、**translations（読み仮名/英訳）編集**、Audit | 参照されている Stop の削除が拒否される。Trip 複製で stop_times が複製される。25:30 を跨ぐシフトが正しい。停留所名の読み仮名を一覧から編集でき、`ja-Hrkt` の ERROR が解消する。同時編集で 409 | M4 |
| **M7** | Shape Editor + 経路探索 | shape_points 編集 API、sequence 再採番、geom 再生成、`RoutingAdapter`（Valhalla / OSRM / Fake）、capabilities API、Preview → 保存、簡略化、dist 再計算、Shape 共有警告 | Stop A→B を Valhalla の `bus` costing で結び Preview し保存できる。`routing.engine=none` でも手動 Shape 編集が完全に動く。Fake Adapter で単体テストが DB / 外部なしに通る | M5, M6 |
| **M8** | Export + Round Trip | CSV Writer（列順復元）、`target_spec` 3モード、ZIP 生成、pre_export Validation、ダウンロード、Round Trip Test | `as_imported` で jp2 / jp3 / jp4 の3フィクスチャが Round Trip 一致。`gtfs_jp_4` 出力が第4.0版の必須区分を満たす。未知列・未知ファイルが保持される | M3, M6 |
| **M8.5** | Tier C 格納（**条件付き**） | Fares V2（11テーブル）の Parser・Writer・閲覧（表のみ） | `mini_feed_fares2` が Round Trip 一致 | M8 + J-4 の調査で Fares V2 が現存した場合のみ着手 |
| **M9** | Realtime | realtime_* スキーマ、rt-scheduler、protobuf parse、照合、purge Job、地図 Vehicle レイヤ、Feed 管理 UI | Feed 登録 → 自動取得 → Vehicle が地図に出る。存在しない trip_id が unmatched として記録されエラーにならない | M5, M2 |
| **M10** | Diff | diff_sets / diff_entries、記録、JSON Export / Import、適用 + Validation | 編集を Diff として書き出し、同一フィードの別 Dataset へ適用できる | M6, M8 |
| **M11** | 品質 | Audit Log 画面、テスト網羅、性能チューニング（EXPLAIN 検証）、Backup スクリプト、Rate Limit、監視、README 完成、E2E | **初回リリースの受入条件（J-2: 要件49 の 1〜20 と追加条件 A-1〜A-5）がテストで確かめられ、条件ごとの対応表がある。** カバレッジ目標達成。21〜25 は M9 の完了条件とする | 全て（M9 を除く） |

### J-2. 受入条件とリリースの範囲

要件49 の 25項目は **M8 完了時点で 1〜20、M9 完了時点で 21〜25** が満たされる。

**初回リリースは「GTFS Static の編集ツール」とする（2026-10-08 改訂）。** 当初は M9（Realtime）までを
MVP としていたが、Static の作成・編集・検証・出力の需要が先にあり、本番も Static だけで Beta 運用して
いる。そこで範囲を次のように分ける。

| リリース | 範囲 | 受入条件 |
|---|---|---|
| **初回（GTFS Static 編集ツール）** | M0〜M8、M10、M11（M8.5 は条件付きのため含めない。Fares V2 のファイルは原本のまま保持して出力する） | 要件49 の **1〜20** と追加条件 **A-1〜A-5**。条件ごとに、それを確かめるテスト（backend の統合テスト・Playwright の E2E）を対応表で示す。テストで確かめられない条件だけ E2E を足す |
| **次段階（Realtime）** | M9 | 要件49 の **21〜25**（M9 の完了条件） |

初回リリースでは `rt-scheduler` は Job の回収と有効期限の警告メールだけを行い、GTFS-RT は取得しない。

ただし GTFS-JP 一級対応により、MVP に**追加された受入条件**がある。

| # | 追加受入条件 | Milestone |
|---|---|---|
| A-1 | 手元の実 GTFS-JP データ（版を問わない）を Import でき、版が正しく判定される | M3 |
| A-2 | GTFS-JP の必須区分に基づく ERROR / WARNING が出る（国際標準基準では見逃す項目を検出する） | M3 |
| A-3 | 停留所名の読み仮名を GUI で編集でき、`ja-Hrkt` 欠落の ERROR を解消できる | M6 |
| A-4 | `jp_pattern_id` / `jp_trip_desc` / `jp_trip_desc_symbol` を閲覧・編集でき、Export に反映される | M6, M8 |
| A-5 | 第4.0版形式で Export したデータが、第4.0版の必須ファイル・必須フィールドを満たす | M8 |

```mermaid
gantt
  dateFormat YYYY-MM-DD
  axisFormat %m/%d
  title Milestone 依存関係（相対順序。日付は目安）
  section 基盤
  M0 足場            :m0, 2026-08-11, 5d
  M1 認証            :m1, after m0, 7d
  M2 Staticスキーマ  :m2, after m1, 5d
  section Static中核
  M3 Import          :m3, after m2, 12d
  M4 閲覧            :m4, after m3, 10d
  M5 地図            :m5, after m4, 7d
  section 編集
  M6 編集            :m6, after m4, 12d
  M7 Shape+経路探索   :m7, after m6, 10d
  M8 Export          :m8, after m6, 8d
  section 完成
  M9 Realtime        :m9, after m5, 12d
  M85 TierC格納       :m85, after m8, 6d
  M10 Diff           :m10, after m8, 8d
  M11 品質           :m11, after m9, 10d
```

M5（地図）と M6（編集）は M4 完了後に並行可能。M8（Export）と M7（Shape）も M6 後に並行できる。

### J-3. 各 Milestone のテスト（要件43 の割り当て）

| M | 追加するテスト |
|---|---|
| M1 | Auth 単体、Permission Test（全エンドポイント） |
| M2 | Migration 往復、モデル ↔ Migration 差分 |
| M3 | Parser 単体（BOM / CRLF / quote / 空文字 / 24h超）、GTFS 時刻変換、ZIP 攻撃、SSRF 拒否、**Validation ルール単体（A-5-5 の全 code を1件ずつ）**、**版判定**、Import 統合 |
| M4 | 一覧 API（ページング境界 / ソート列ホワイトリスト）、主要 Component |
| M5 | 地図レイヤ Component、geo API の bbox |
| M6 | Trip Copy、Time Shift（24h超 / 負値拒否 / NULL）、参照整合性、楽観ロック 409、**translations の record_id / field_value 優先順位** |
| M7 | Shape Point 編集、sequence 再採番、dist 再計算、**FakeAdapter による Routing Service**、capabilities による UI 分岐 |
| M8 | Writer 単体、Export 統合、**Round Trip Test（jp2 / jp3 / jp4 × `as_imported`）**、Tier D 通過保証、第4.0版必須区分の充足検査 |
| M8.5 | Fares V2 の Parser・Writer・Round Trip（着手する場合のみ） |
| M9 | Realtime Parser（pb fixture）、照合ロジック（matched / unmatched / ambiguous / added）、purge。**受入条件 21〜25 の E2E** |
| M10 | Diff 記録・Export・適用 |
| M11 | E2E（Playwright。初回リリースの受入条件 1〜20・A-1〜A-5 のうち、統合テストで確かめられないものを通す）。受入条件とテストの対応表 |

### J-4. ファイル出現調査（M3 の最初にやること）

任意ファイルの対応階層（A-5-1）は、**手元データに何が実在するかで決めるべきで、仕様書の網羅性で決めるべきではない。** M3 の着手時に、手元の全 GTFS ZIP を対象に「どのファイルがどの Dataset に存在するか」を集計する。実装は Import の副産物として自然に得られる（`dataset_files` を集計するだけ）ので、専用のコードはほぼ不要である。

この調査で決めるもの:

| 判断 | 現存する場合 | 現存しない場合 |
|---|---|---|
| Fares V2（11ファイル） | M8.5 として Tier C 実装 | Tier D（原本保持）に降格し M8.5 を削除 |
| Flex（4ファイル） | Tier C 昇格を検討（D-13 の「昇格は加算で済む」） | Tier D のまま |
| `pathways` / `levels` | Tier B のまま（閲覧まで） | 実装を後回し |
| フェリー拡張 | Tier C 昇格を検討 | Tier D のまま |
| 版の分布 | プロファイル既定値と fixture の優先順位を決める | — |

調査結果は本設計書に追記し、Tier 表を更新する。**「仕様にあるから作る」ではなく「データにあるから作る」**を判断基準にする。

---

## 設計判断の記録

### 回答済み

| # | 論点 | 決定 | 反映先 |
|---|---|---|---|
| **Q1** | GTFS-JP 拡張への対応 | **一級対応。** 第4.0版を正とし、JP 拡張フィールドを正規化カラムに。旧版（初版〜第3版）の JP 拡張ファイルも Import 対応 | A-5, D-6, D-9, D-14 |
| **Q3** | 編集の対象 | **直接編集。** 原本は手元／リポジトリにあるため編集前の自動複製はしない。Audit Log と Diff で追跡 | E-7, E-8 |
| **Q6** | 経路探索エンジン | **engine 非依存化。** `RoutingAdapter` を境界とし、既定実装は Valhalla（`bus` costing）。OSRM / GraphHopper / none も選択可 | C-5, H-1 |
| **Q11** | 手元データの版 | **混在。** Parser は版に依存せず全版の和集合を受け入れ、版依存の分岐は Validation と Export の 2 箇所のみ。制御は Dataset 単位 | A-5-6, G-1 |
| **Q2** | Flex の対応の深さ | **Tier D（原本保持のみ）へ降格。** 専用テーブルを作らず `stop_times.extra_fields` + 原本 ZIP 同梱で Round Trip のみ保証。`stop_times_flex` が不要になった | D-13, D-15 |

Q3 の帰結として、**原本 ZIP の保持を「あると便利」から「復元の最後の砦」に格上げしない**方針を明記する。原本は利用者の手元にあるため、`dataset.delete_original_zip_on_delete` の既定値は false のままとするが（要件40）、システムの正しさが原本 ZIP の存在に依存する設計にはしない。未知ファイルの Export 同梱（D-15）だけは原本 ZIP を必要とするため、**原本 ZIP を削除した Dataset では未知ファイルを Export できない**ことを UI で明示する。

### 未解決（暫定案で進行）

| # | 論点 | 選択肢 | 暫定 |
|---|---|---|---|
| **Q2b** | **Fares V2 の対応の深さ。** Flex は Tier D に落としたが、Fares V2 は別ファイル群 | (a) J-4 の調査で現存すれば Tier C、なければ Tier D / (b) 無条件で Tier C | **(a)**。仕様書自身が「主要な経路検索サービスは Fares V2 に非対応」「任意」としており、11テーブルは実在確認後に見合うコスト |
| **Q4** | ERROR がある Dataset の編集可否 | (a) 編集可 / (b) 読み取り専用に固定 | **(a)**。参照が壊れた行を直せる方が実用的 |
| **Q5** | 地図タイルの提供元。OSM 公式タイルは本番利用不可 | 国土地理院 / MIERUNE / 自前 tileserver 等 | 開発は OSM、本番は**国土地理院タイル**を既定にし `VITE_TILE_URL` で差し替え可能に |
| **Q7** | 原本 ZIP / Export 成果物の保存先 | (a) ローカル Docker volume / (b) S3 互換（MinIO） | **(a)**。`integrations/storage/` で抽象化し (b) へ切替可能に |
| **Q8** | UI 言語 | (a) 日本語のみ / (b) 日本語 + 英語 | **(a)** で開始。文言を定数化して (b) に備える |
| **Q9** | タイムゾーン | Asia/Tokyo 固定 / agency_timezone 準拠 | DB は TIMESTAMPTZ（UTC）、表示は Asia/Tokyo 既定。GTFS 時刻は日付を持たない秒値のまま扱う |
| **Q10** | 既存 `gtfs-wig` との関係 | (a) 完全に独立 / (b) 本システムの Export を gtfs-wig が取り込む / (c) DB 共有 | **(a)** で設計。(b) は Export ZIP を介して自然に成立する。(c) は結合が強すぎる |
| **Q12** | **経路探索エンジンの運用形態。** Valhalla はタイル生成が必要 | (a) 全国タイル / (b) 対象都道府県のみ / (c) 既存の社内エンジンがある | **(b)**。Geofabrik の都道府県抽出でタイルを作る。`docker compose` に Profile として含め、既定では起動しない（初回構築が重いため） |
| **Q13** | **`office_jp.txt` → `attributions.txt` 移行。** 第4.0版は attributions で表現できるとしている | (a) 移行しない / (b) 明示指示で移行する機能を作る | **(a)**。意味の変換であり非可逆になる（要件51-4）。必要なら M11 以降で (b) |

---

## 次のステップ

設計フェーズは完了している。

| Phase | ドキュメント |
|---|---|
| Phase 1 / 2（アーキテクチャ・DB） | 本書 |
| Phase 3（API 設計） | [02-api-design.md](02-api-design.md) |
| Phase 4（UI 設計） | [03-ui-design.md](03-ui-design.md) |
| Phase 5（実装計画） | 本書 J 章 + [03](03-ui-design.md) の 22 章 |

残る Q は設計の分岐にならず、Q2b は J-4 の調査結果で自動的に決まる。実装（Phase 6 = M0 足場）に着手できる状態にある。
